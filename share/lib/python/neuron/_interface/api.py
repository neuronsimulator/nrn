"""ctypes bindings to libnrniv for NEURON 9+."""
import collections as _collections
import contextlib
import ctypes
import ctypes.util
import functools
import glob
import importlib.util
import math
import operator
import os
import site
import sys
import threading
import traceback
import warnings
from pathlib import Path

from . import _check

# The package, for what it defines after its submodules load (n, the model
# epoch, the callback stash): read as _PACKAGE.<name> at call time, which costs
# a fraction of a function-level import. Never copy a name another module rebinds.
_PACKAGE = sys.modules[__package__]

_LIBNRNIV_ENV = "NRN_LIBNRNIV"
_LIBMODLREG_ENV = "NRN_LIBMODLREG"

# Imported as neuron._interface, this package lives inside NEURON's own Python
# package: it must use that build's libraries (never another installed
# neuron) and reproduce the startup the legacy PyInit_hoc performed.
_VENDORED = __package__ != "myneuron"
# Python-visible module of HOC classes. neuron.hoc.Vector.__module__ is "hoc".
HOC_CLASS_MODULE = "hoc" if _VENDORED else "myneuron"
NRN_CLASS_MODULE = "nrn" if _VENDORED else "myneuron"  # nrn.Section, nrn.Segment
_HERE = Path(__file__).resolve().parent
_LIBNRNIV_NAMES = ("libnrniv.so", "libnrniv.dylib", "nrniv.dll", "libnrniv.dll")


def _vendored_lib_dirs():
    # Wheel: neuron/.data/lib, on Windows .data/bin. Build tree and CMake install:
    # <prefix>/lib/python/neuron/_interface -> <prefix>/lib. Windows: <prefix>/bin.
    parents = list(_HERE.parents)  # a shallow --target install has only three
    return [
        parents[0] / ".data" / "lib",
        parents[0] / ".data" / "bin",
        parents[2],
        *(prefix / "bin" for prefix in parents[3:4]),
    ]


def _iter_existing(paths):
    for p in paths:
        if not p:
            continue
        try:
            path = Path(p)
        except TypeError:
            continue
        if path.exists():
            yield str(path)


def _neuron_pkg_path():
    """Locate the neuron package directory without executing its __init__.

    `importlib.util.find_spec("neuron")` returns the spec without
    running `neuron/__init__.py`. That matters because eager
    `import neuron`: (a) calls `nrn_init` a second time after myneuron
    has already called it, which segfaults; and (b) loads
    libnrnpython.so and populates `neuron::python::methods`, papering
    over standalone-mode bugs we'd rather see fail loudly. The spec
    lookup is the equivalent of real NEURON's `nrn_dll()` filesystem-
    walk strategy (share/lib/python/neuron/__init__.py:584) without
    needing the `hoc` extension or `n.neuronhome()` to be live.
    """
    if _VENDORED:
        return _HERE.parent

    try:
        spec = importlib.util.find_spec("neuron")
    except (ImportError, ValueError):
        return None
    if spec is None or not spec.submodule_search_locations:
        return None
    return Path(next(iter(spec.submodule_search_locations))).resolve()


def _ensure_neuronhome():
    """Set NEURONHOME from the neuron wheel layout if not already set.

    Mirrors neuron/__init__.py:135-137. libnrniv reads NEURONHOME at
    init time to find stdrun.hoc and the standard HOC library. Without
    this, `load_file("stdrun.hoc")` fails, which breaks nearly every
    model that uses `run()` or `finitialize()` via stdrun. Set only as a
    default; an existing value (system NEURON, custom install) wins.
    """
    if os.environ.get("NEURONHOME") or os.environ.get("HOC_LIBRARY_PATH"):
        return
    base = _neuron_pkg_path()
    if base is None:
        return
    nrn_share = base / ".data" / "share" / "nrn"
    if nrn_share.is_dir():
        os.environ["NEURONHOME"] = str(nrn_share)


def _nrniv_candidates_from_neuron_wheel(own_only=False):
    # NEURON's manylinux/macOS wheels ship libnrniv inside
    # site-packages/neuron/.data/lib/ (auditwheel layout); older wheels
    # put it directly in site-packages/neuron/. Both are valid sources
    # because we still want users who only `pip install neuron` (not a
    # system NEURON build) to work out of the box.
    if _VENDORED:
        return [d / name for d in _vendored_lib_dirs() for name in _LIBNRNIV_NAMES]
    base = _neuron_pkg_path()
    candidates = []
    if base is not None:
        for libdir in (base / ".data" / "lib", base):
            for name in _LIBNRNIV_NAMES:
                candidates.append(libdir / name)
    # Fallback locations: find_spec("neuron") may resolve to a shim package
    # that has no `.data/`.
    if not own_only:
        candidates.extend(_extra_libnrniv_candidates())
    return candidates


def _extra_libnrniv_candidates():
    """Fallback search paths for libnrniv when the wheel layout misses.

    Looks (in order):
    1. The wheel layout under every site-packages dir on sys.path
       (covers the case where `find_spec("neuron")` resolves to a
       shim package rather than the pip-installed wheel).
    2. `importlib.metadata.distribution('neuron')` files — the wheel
       metadata survives even when ``__init__.py`` is replaced.
    3. Common system install prefixes used by source builds.
    """
    out = []
    site_dirs = []
    try:
        site_dirs.extend(site.getsitepackages())
    except (AttributeError, OSError):
        pass
    try:
        user_sp = site.getusersitepackages()
        if isinstance(user_sp, str):
            site_dirs.append(user_sp)
    except (AttributeError, OSError):
        pass
    for sp in site_dirs:
        if isinstance(sp, str):
            out.extend(
                Path(sp) / "neuron" / ".data" / "lib" / n for n in _LIBNRNIV_NAMES
            )

    try:
        import importlib.metadata as md

        dist = md.distribution("neuron")
        for f in dist.files or []:
            if "libnrniv" in str(f):
                p = Path(str(dist.locate_file(f)))
                if p not in out:
                    out.append(p)
    except Exception:
        pass

    for prefix in ("/usr/local", "/opt/nrn", os.path.expanduser("~/.local")):
        for name in ("libnrniv.so", "libnrniv.dylib"):
            out.append(Path(prefix) / "lib" / name)
    return out


_ensure_neuronhome()


def _load_cdll_or_raise(*, label, envvar, candidates, mode=None, loader=ctypes.CDLL):
    """Load a shared library.

    Tries ``$envvar``, then ``candidates``, then ``ctypes.util.find_library``.
    Raises ImportError listing the paths tried. ``loader`` is ``ctypes.CDLL``
    or ``ctypes.PyDLL``; libnrniv needs PyDLL (see the comment above its load).
    """
    open_lib = loader if mode is None else (lambda p: loader(p, mode=mode))
    tried = []
    env_path = os.environ.get(envvar)
    if env_path:
        # An override that does not load is an error, not a reason to take
        # another library.
        try:
            return open_lib(env_path)
        except OSError as exc:
            raise ImportError(f"{envvar}={env_path!r} could not be loaded: {exc}")

    for p in _iter_existing(candidates):
        tried.append(p)
        try:
            return open_lib(p)
        except OSError:
            continue

    # As a last resort try find_library (often returns a soname)
    libname = ctypes.util.find_library(label)
    if libname:
        tried.append(libname)
        try:
            return open_lib(libname)
        except OSError:
            pass

    tried_msg = "\n".join(f"- {t}" for t in tried) if tried else "- (no candidates)"
    raise ImportError(
        f"Could not load {label}.\n"
        f"Set {envvar} to an absolute path to the library file.\n"
        f"Tried:\n{tried_msg}"
    )


_repo_root = Path(__file__).resolve().parents[1]
_local_lib_dir = _repo_root / "lib"
_bundled_lib_dir = Path(__file__).resolve().parent / "_native"

# libnrniv leaves modl_reg to the program. RTLD_GLOBAL: libnrniv finds it. On
# Windows nrniv.dll does not import it, so the wheel's stub DLL is not loaded.
_rtld_global = getattr(ctypes, "RTLD_GLOBAL", None)
libmodlreg = (
    None
    if sys.platform == "win32"
    else _load_cdll_or_raise(
        label="modlreg",
        envvar=_LIBMODLREG_ENV,
        candidates=(
            [
                d / f"libnrn_modlreg_stub{suffix}"
                for d in _vendored_lib_dirs()
                for suffix in (".so", ".dylib")
            ]
            if _VENDORED
            else [
                *sorted(_bundled_lib_dir.glob("libmodlreg*.so")),
                *sorted(_bundled_lib_dir.glob("libmodlreg*.dylib")),
                _local_lib_dir / "libmodlreg.so",
                _local_lib_dir / "libmodlreg.dylib",
            ]
        ),
        mode=_rtld_global,
    )
)

# libnrniv must load as PyDLL so the GIL stays held around every call. HOC
# calls such as nrn_load_dll reach libnrnpython's nrnpy_reg_mech, which calls
# PyDict_GetItemString without taking the GIL. Every mod file with USEION
# (ion_reg -> register_mech) takes this path; CDLL = process crash:
#   nrnoc/init.cpp:737            register_mech -> nrnpy_reg_mech_p_(mechtype)
#   nrnpython/nrnpy_nrn.cpp:3092  nrnpy_reg_mech_p_ = nrnpy_reg_mech
#   nrnpython/nrnpy_nrn.cpp:3125  nrnpy_reg_mech -> PyDict_GetItemString
#
# On macOS, RTLD_GLOBAL, as the legacy module gets it there (dlopen's default).
# With RTLD_LOCAL a mechanism library from nrnivmodl binds its own weak copy of
# typeid(Point_process*), and on x86_64 macOS net_send and every other
# Point_process handle conversion threw "cannot be converted to
# data_handle<Point_process>" (gap-76). Not on Linux: libnrniv carries its own
# readline and termcap symbols, and a global libnrniv made Python's readline
# bind to them (write_history_file segfaulted). Linux's libstdc++ compares
# type_info by name, so the separate copy does no harm there, and headless
# legacy NEURON keeps libnrniv local too.
def _libnrniv_dlopen_mode(platform=sys.platform):
    return _rtld_global if platform == "darwin" else None


libnrniv = _load_cdll_or_raise(
    label="nrniv",
    envvar=_LIBNRNIV_ENV,
    candidates=_nrniv_candidates_from_neuron_wheel(),
    mode=_libnrniv_dlopen_mode(),
    loader=ctypes.PyDLL,
)


_own_nrniv = {
    str(path.resolve()) for path in _nrniv_candidates_from_neuron_wheel(own_only=True)
}
if str(Path(libnrniv._name).resolve()) not in _own_nrniv:
    warnings.warn(
        f"loaded libnrniv from {libnrniv._name!r}, not from the neuron package "
        f"({_LIBNRNIV_ENV} or a fallback search); it must be the core this "
        "release pins",
        RuntimeWarning,
        stacklevel=2,
    )


def _bind(name, restype, *argtypes):
    """Return libnrniv's function *name* with its C signature set."""
    function = getattr(libnrniv, name)
    function.argtypes = list(argtypes)
    function.restype = restype
    return function


def _bind_opt(name, restype, *argtypes):
    """Like _bind, returning None if libnrniv does not export *name*."""
    try:
        return _bind(name, restype, *argtypes)
    except AttributeError:
        return None


def in_dll(ctype, library, name):
    """ctype.in_dll(library, name). Use this: on Windows it finds C++ globals too."""
    return ctype.in_dll(library, name)


# MSVC exports a C++ global only under its decorated name (?nrn_main_launch@@3HA),
# which GetProcAddress does not find by the C name, and all but
# structure_change_cnt of the variables myneuron reads are C++ globals. The
# export table pairs the decorated names with offsets from the module's base
# address, which is its handle.
@functools.cache
def _exported_variables(handle):
    from . import _pe_exports  # Windows only

    return _pe_exports.variables(handle)


def _in_dll_windows(ctype, library, name):
    rva = _exported_variables(library._handle).get(name)
    if rva is None:
        raise ValueError(f"{library._name} exports no variable {name!r}")
    return ctype.from_address(library._handle + rva)


# The same table holds the C++ functions, which GetProcAddress does not find by
# their Linux name either. PYFUNCTYPE, as libnrniv is a PyDLL: the GIL stays held.
@functools.cache
def _exported_functions(handle):
    from . import _pe_exports  # Windows only

    return _pe_exports.functions(handle)


def _bind_windows(name, restype, *argtypes):
    from . import _pe_exports  # Windows only

    if name not in _pe_exports.MSVC_FUNCTIONS:  # extern "C": its own name
        return _bind_c(name, restype, *argtypes)
    rva = _exported_functions(libnrniv._handle).get(name)
    if rva is None:
        raise AttributeError(f"{libnrniv._name} exports no function {name!r}")
    return ctypes.PYFUNCTYPE(restype, *argtypes)(libnrniv._handle + rva)


if sys.platform == "win32":
    in_dll = _in_dll_windows
    _bind_c, _bind = _bind, _bind_windows


_REQUIRED_NIGHTLY_API = (
    "nrn_segment_node_index",
    "nrn_object_new_wrap",
    "nrn_object_new_nothrow",
    "nrn_symbol_object_get",
    "nrn_symbol_object_set",
    "nrn_symbol_str_get",
    "nrn_symbol_str_set",
    "nrn_object_ptr_push",
    "nrn_section_parent",
    "nrn_section_trueparent",
    "nrn_section_child",
    "nrn_section_sibling",
    "nrn_setpointer_pop",
    "nrn_pp_setpointer_pop",
    "nrn_symbol_pop",
    "nrn_sectionlist_to_array",
    # The dev114 baseline includes nrn#3857's ndim-aware nrn_int_pop. This
    # adjacent public capability rejects older cores BEFORE installing callbacks;
    # a late callback gate cannot safely drain their incompatible ndim marker.
    "nrn_property_data_handle_is_valid",
    "nrn_segment_nmodlrandom_get",
    "nrn_pntproc_nmodlrandom_get",
)
_missing_nightly_api = [
    name for name in _REQUIRED_NIGHTLY_API if not hasattr(libnrniv, name)
]
if _missing_nightly_api:
    raise ImportError(
        (
            f"{libnrniv._name!r} lacks the C API this interface needs"
            if _VENDORED
            else "myneuron requires neuron-nightly with the completed NEURON C API. "
            "Install or upgrade it with `pip install --upgrade neuron-nightly`. "
            f"Loaded {libnrniv._name!r}"
        )
        + f"; missing symbols: {', '.join(_missing_nightly_api)}"
    )

# Error buffer for nothrow C API calls
_ERR_BUF_SIZE = 1024
# The size and the small argument counts as objects of the argument types,
# which ctypes passes without converting them.
_ERR_BUF_SIZE_C = ctypes.c_size_t(_ERR_BUF_SIZE)
_C_INTS = tuple(ctypes.c_int(i) for i in range(16))
_C_INT_0 = _C_INTS[0]
# _ERR_BUF() is create_string_buffer(_ERR_BUF_SIZE) without the function call.
_ERR_BUF = ctypes.c_char * _ERR_BUF_SIZE


class _ErrBufs(dict):
    """(buf, addressof(buf)), the error buffer of a HOC call, by call depth
    (_HOC_DEPTH), made on first use: making one costs ~0.1 us a call, and the
    address passes to a c_void_p argument without c_char_p's conversion. No
    two calls in flight share one. A call a callback makes is deeper than the
    call that ran the callback, and no other thread calls until HOC_LOCK is
    free, with the depth back at 0."""

    def __missing__(self, depth):
        buf = _ERR_BUF()
        pair = self[depth] = (buf, ctypes.addressof(buf))
        return pair


_ERR_BUFS = _ErrBufs()


class _ObjResBufs(dict):
    """(Object(), addressof(buf)) out-parameter boxes by HOC call depth."""

    def __missing__(self, depth):
        buf = Object()
        pair = self[depth] = (buf, ctypes.addressof(buf))
        return pair


_OBJ_RES_BUFS = _ObjResBufs()

# 1-entry cache (func_obj_ptr, py_callable) for hot C->Python callbacks
# (Vector.apply, NetCon.record, FInitializeHandler). Only populated for
# _PY2NRN_REGISTRY-owned PythonObjects and cleared on any PythonObject
# destruction so pointer reuse cannot return a stale callable.
_LAST_CB_CACHE = [0, None, 0]  # Object*, callable, the last Object* missed


def _check_nrn_error(ret, err_buf):
    """Raise the pending Python cause, otherwise the nothrow C API error."""
    if ret != 0:
        # Callers have already rolled back arguments restored by nothrow.
        # Public component hooks abort in core, without a return slot to pop.

        _PACKAGE._raise_pending_callback_exc()
        msg = err_buf.value.decode("utf-8", errors="replace")
        raise RuntimeError(
            f"hocobj_call error: {msg}" if msg else "hocobj_call error (no message)"
        )


#
# initialize NEURON
#
# argv:
#   "-nogui"    Opt-in via NRN_NOGUI=1. Real NEURON's PyInit_hoc never
#               passes it, and it forces Graph.view_count() to 0 even on a
#               live display. The test suite opts in so PlotShape/plotting
#               tests are order-independent without a DISPLAY. See
#               docs/ARCHITECTURE.md#nrn_init.
#   "-nopython" Passed when the methods table is already populated (avoids a
#               duplicate class2oc("PythonObject", ...)) and for Option B
#               (libnrniv registers its stub PythonObject before myneuron
#               installs callbacks). Only NRN_USE_CFUNCTYPE=0 drops it,
#               so libnrnpython can populate the methods table.

_methods_populated = False
try:
    _methods_sym = in_dll(ctypes.c_void_p, libnrniv, "_ZN6neuron6python7methodsE")
    _methods_first_ptr = (ctypes.c_void_p * 1).from_address(
        ctypes.addressof(_methods_sym)
    )[0]
    _methods_populated = _methods_first_ptr is not None
except ValueError:
    pass


def _python_version_code():
    # libnrniv's nrnpy.cpp:259-262 encodes the Python version the same
    # way neuron's PyInit_hoc does (inithoc.cpp:356-360): minor < 10
    # uses MAJOR*10+MINOR, minor >= 10 uses MAJOR*100+MINOR. The encoded
    # value drives `libnrnpython<MAJOR>.<MINOR>.so` selection.

    major, minor = sys.version_info[:2]
    return major * 100 + minor if minor >= 10 else major * 10 + minor


def _libnrnpython_present_next_to_libnrniv():
    lib_dir = os.path.dirname(libnrniv._name or "")
    if not lib_dir:
        return False
    for pat in ("libnrnpython*.so", "libnrnpython*.dylib"):
        if glob.glob(os.path.join(lib_dir, pat)):
            return True
    return False


# --- Methods-table population strategy ----------------------------
# Three ways to fill neuron::python::methods (Options A/B/C are defined here;
# tests and docs/KNOWN_GAPS.md use these letters):
#
#   A. Already populated: keep the existing pointers (`import neuron` ran
#      first, or libnrnpython auto-loaded in a prior process).
#   B. CFUNCTYPE (default when methods is empty): libnrnpython is not loaded.
#      With `-nopython`, libnrniv's nrnpython_reg() (src/nrniv/nrnpy.cpp:253)
#      registers the stub `class2oc("PythonObject", stub_cons, stub_destruct,
#      ...)`. After `nrn_init` we look up the stub symbol, set
#      `nrnpy_pyobj_sym_`, and install Python-implemented function pointers
#      into `methods` via `ctypes.CFUNCTYPE`.
#   C. libnrnpython load (opt-out via `NRN_USE_CFUNCTYPE=0`): drop
#      `-nopython`, pre-set `nrn_is_python_extension`, and let libnrniv's
#      `nrnpython_reg -> load_nrnpython -> nrnpython_reg_real` chain populate
#      all 29 pointers from libnrnpython's C++ code.
#
# In B, _install_cfunctype_methods replaces the stub template's no-op
# destructor with a registry cleanup callback. A and C must never use ctypes
# payloads: their C++ destructor requires `new Py2Nrn`.
_use_cfunctype = os.environ.get("NRN_USE_CFUNCTYPE", "1") != "0"
_libnrnpython_available = _libnrnpython_present_next_to_libnrniv()

# C only when CFUNCTYPE is disabled and a libnrnpython sibling exists.
_use_libnrnpython_load = (
    not _methods_populated and not _use_cfunctype and _libnrnpython_available
)

# See the argv notes above.
_pass_nogui = os.environ.get("NRN_NOGUI", "0") == "1"
_extra_argv = []
if _pass_nogui:
    _extra_argv.append(b"-nogui")

if _use_libnrnpython_load:
    try:
        _ipe = in_dll(ctypes.c_int, libnrniv, "nrn_is_python_extension")
        if _ipe.value == 0:
            _ipe.value = _python_version_code()
    except ValueError:
        pass
    _nopython_argv = []
else:
    # A and B pass -nopython.
    _nopython_argv = [b"-nopython"]

if _VENDORED:
    from ._startup import startup_options

    _startup_argv = [arg.encode() for arg in startup_options()]
else:
    _startup_argv = []
_argv_list = [b"NEURON"] + _startup_argv + _extra_argv + _nopython_argv
_argc = len(_argv_list)
argv = (ctypes.c_char_p * (_argc + 1))()
for _i, _s in enumerate(_argv_list):
    argv[_i] = _s
argv[_argc] = None

nrn_init = _bind(
    "nrn_init", ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_char_p)
)

# gui.py starts its event loop only when nrnversion(9) is "2" (launched from
# Python). NEURON's Python module sets nrn_main_launch to 2 before starting
# NEURON (inithoc.cpp); nrniv sets 1. Set it only if nothing has, and before
# nrnversion caches its answer.
_main_launch = in_dll(ctypes.c_int, libnrniv, "nrn_main_launch")
if _main_launch.value == 0:
    _main_launch.value = 2

# The 11-24 core has no libnrnpython: nothing else fills the hooks HOC uses for
# Python values (_hooks.py). It exports nrn_callback_failed and nrn_pickle_hooks_set.
PROVIDER_HOOKS = hasattr(libnrniv, "nrn_callback_failed") and hasattr(
    libnrniv, "nrn_pickle_hooks_set"
)
# nrniv, special and any C host have called ivocmain: NEURON is running, and its
# launcher (nrnpy_launch.cpp) started this Python. Released cores set the
# pointer in neuron's own nrn_init, so only this core's answer means it.
NRN_RUNNING = PROVIDER_HOOKS and bool(
    in_dll(ctypes.c_void_p, libnrniv, "nrn_global_argv").value
)

ret = 0 if NRN_RUNNING else nrn_init(_argc, argv)
if ret:
    raise RuntimeError("nrn_init failed with return code %d" % ret)


# --- Option B: CFUNCTYPE methods table ----------------------------
#
# Private layouts we depend on. tests/regression/test_cfunctype_methods_layout.py
# asserts these against NEURON 9 at runtime; if a NEURON bump shifts them,
# update the constants and re-run it:
#   Object.u offset           : 8     (oc/hocdec.h:173)
#   Py2Nrn.po_ offset         : 8     (nrnpython/nrnpy_p2h.cpp:27)
#   sizeof(Py2Nrn)            : 16
#   impl_ptrs.hoccommand_exec : field 11 -> byte offset 88
#                               (nrniv/nrnpy.h:25-54)
#   impl_ptrs.pysame          : field 25 -> byte offset 200
#   Object.ctemplate          : offset 16  (oc/hocdec.h:173)
#   cTemplate.sym             : offset 0   (oc/hocdec.h:146)
_OBJECT_U_OFFSET = 8
_OBJECT_CTEMPLATE_OFFSET = 16
_SYMBOL_U_OFFSET = 16
_CTEMPLATE_DESTRUCTOR_OFFSET = 80
_PY2NRN_PO_OFFSET = 8
_PY2NRN_SIZEOF = 16
_METHODS_HOCCOMMAND_EXEC_OFFSET = 88
# hpoasgn: HOC writing a Python object's component (`$o1.x = v`). Field 15 of
# impl_ptrs (nrn/src/nrniv/nrnpy.h). The struct is a flat array of 8-byte
# function pointers, so offset = field_index * 8 = 120.
_METHODS_HPOASGN_OFFSET = 120
_METHODS_PYSAME_OFFSET = 200
# py2n_component: HOC reading a Python object's component (`x = pyobj.attr`).
# Field 26, right after pysame (field 25 = 200). A probe at offset 208 fires
# from hoc_object_component with nindex=0/isfunc=0 for `$o1.x`; 216 leaves the
# live slot NULL and SIGSEGVs.
_METHODS_PY2N_COMPONENT_OFFSET = 208

# HocTopContextManager's five globals. Python method calls can re-enter HOC;
# while called from a template, the nested dispatch must temporarily see the
# top-level object data and symbol table or it dereferences the outer template
# context and can segfault. Keep this exact save/set/restore sequence aligned
# with nrnpython/hoccontext.h until a public context API replaces it.
_hoc_thisobject = in_dll(ctypes.c_void_p, libnrniv, "hoc_thisobject")
_hoc_objectdata = in_dll(ctypes.c_void_p, libnrniv, "hoc_objectdata")
_hoc_symlist = in_dll(ctypes.c_void_p, libnrniv, "hoc_symlist")
_hoc_top_level_data = in_dll(ctypes.c_void_p, libnrniv, "hoc_top_level_data")
_hoc_top_level_symlist = in_dll(ctypes.c_void_p, libnrniv, "hoc_top_level_symlist")


# The model epoch rule for Python that core calls. Read-only calls leave the
# epoch alone (utils.READ_ONLY_*), so a callback can start in a model that HOC
# edited inside the same call, with the epoch unmoved since the caches filled.
# Every entry bumps the epoch before it runs user code:
#  - through _call_at_top_level: nrnpython, the PythonObject component hooks
#    (read, call, index, write), and, wrapped by _at_top_level, praxis, call_func
#    (RangeVarPlot callable), the GUI methods and SaveState;
#  - directly: hoccommand_exec, Vector.apply's call_func, _mn_pyjob, the
#    RangeVarPlot converter, a custom stdout sink and the PythonObject
#    destructor (a __del__ is user code).
# Not entries, because they run no user code: pysame, opaque_obj2pyobj,
# alltoall_type, the section owner hooks (a name stored at creation) and
# _mn_capture_cas. A new entry does one of the above. Under NEURON's own Python
# module (import neuron first) its callbacks are the entries and cannot bump.
def _call_at_top_level(target, args):
    """Call with HOC temporarily switched to its top-level context.

    HOC_LOCK is held while switched. A template context may be another
    thread's, in Python code its method runs; switching under it would restore
    the context after the method has returned.
    """
    _PACKAGE._bump_model_epoch()
    if not _hoc_thisobject.value:
        return target(*args)
    with HOC_LOCK:
        saved_object = _hoc_thisobject.value
        if not saved_object:  # the other thread's method returned
            return target(*args)
        saved_data = _hoc_objectdata.value
        saved_symlist = _hoc_symlist.value
        try:
            # hoc_thisobject is cleared last and restored first: while it is
            # NULL, another thread's unlocked lookup uses hoc_symlist.
            _hoc_objectdata.value = _hoc_top_level_data.value
            _hoc_symlist.value = _hoc_top_level_symlist.value
            _hoc_thisobject.value = None
            return target(*args)
        finally:
            _hoc_thisobject.value = saved_object
            _hoc_objectdata.value = saved_data
            _hoc_symlist.value = saved_symlist


def _at_top_level(hook):
    """``hook``, run whole with HOC at its top level: for a hook core calls.

    Python code that HOC runs from a template method must run at the top
    level, as NEURON's nrnpy_pyCallObject does. Otherwise a name the template
    also has is its member (``n.x`` reads the member's slot of the top-level
    data), and a Section created there reallocates the template object's data
    as the top level's. Converting the hook's HOC arguments runs there too.
    A hook core calls per element or per event checks _hoc_thisobject and
    wraps only the user call instead: these two calls cost Vector.apply ~10%.
    """

    def at_top_level(*args):
        return _call_at_top_level(hook, args)

    return at_top_level


def _top_level_symbol(name):
    """The symbol ``n.<name>`` names (bytes ``name``), even from a template method.

    nrn_symbol is hoc_lookup, which searches a running template's symbols
    first, and nrn_symbol_dataptr indexes the top-level data with any NOTUSER
    symbol's index: a member's would read or write another variable. At the
    top level this is one pointer read more than nrn_symbol (n.t reads).
    """
    if not _hoc_thisobject.value:
        return _nrn_symbol(name)
    return _call_at_top_level(_nrn_symbol, (name,))


# hoc_nrnpython (field 13, after hoccommand_exec_strret at 96): the builtin
# nrnpython() calls it. Inside a template HOC resolves the builtin rather than
# a top-level registration (ModelView's `nrnpython("import neuron")`).
_METHODS_HOC_NRNPYTHON_OFFSET = 104

# mpi_alltoall_type (field 18): ParallelContext.py_alltoall, py_allgather,
# py_gather, py_broadcast and py_scatter call it and assert it is set.
_METHODS_MPI_ALLTOALL_TYPE_OFFSET = 144

# praxis_efun (field 24): h.fit_praxis(python_callable, vec) asserts it is set.
_METHODS_PRAXIS_EFUN_OFFSET = 192

# call_func (field 1): HocCommand::func_call for a Python callable, e.g. a
# RangeVarPlot of a Python function; it fails without the slot.
_METHODS_CALL_FUNC_OFFSET = 8
# The entries InterViews reaches for Python actions and (obj, name) variables:
# a Python action on a MechanismStandard panel, SectionBrowser or Graph tool,
# and xvalue/xvarlabel of a Python attribute. Fields 0, 3-5, 6, 10 and 12.
_METHODS_CALLABLE_WITH_ARGS_OFFSET = 0
_METHODS_CALL_PYTHON_WITH_SECTION_OFFSET = 24
_METHODS_CMDTOOL_OFFSET = 32
_METHODS_GUIGETSTR_OFFSET = 40
_METHODS_GUIGETVAL_OFFSET = 48
_METHODS_GUISETVAL_OFFSET = 80
_METHODS_HOCCOMMAND_EXEC_STRRET_OFFSET = 96
# Fields 14 and 22: MUSIC's index2target converts through them.
_METHODS_HO2PO_OFFSET = 112
# Field 17. hoc_final_exit finalizes Python through it when it is set.
_METHODS_INTERPRETER_START_OFFSET = 136
_METHODS_PO2HO_OFFSET = 176

# opaque_obj2pyobj (field 20): BBSaveState maps a Python cell's PythonObject
# to the PyObject* it wraps, to group a cell's sections (gap-69).
_METHODS_OPAQUE_OBJ2PYOBJ_OFFSET = 160


def _install_methods_slot(offset, callback):
    """Fill one empty methods-table slot; a native provider's stays untouched."""
    try:
        methods = in_dll(ctypes.c_void_p, libnrniv, "_ZN6neuron6python7methodsE")
    except ValueError:
        return False
    slot = ctypes.c_void_p.from_address(ctypes.addressof(methods) + offset)
    if slot.value:
        return False
    slot.value = ctypes.cast(callback, ctypes.c_void_p).value
    return True


# --- Method-return typing (int / bool vs float) ---
# A built-in class method declared to return an int or bool sets the global
# hoc_return_type_code just before returning (HocReturnType in oc/code.h:
# 0 = floating, 1 = integer, 2 = boolean). nrnpy_hoc.cpp's fcall/component reads
# it after a bound-object method call and pops int()/bool() accordingly; Object
# .method_func (object.py) mirrors that. The hint is only meaningful for
# built-in classes (ctemplate->id <= hoc_max_builtin_class_id): a user template
# method whose body invokes such a built-in would otherwise leave a stale hint,
# so the read is gated on it. Both symbols export unmangled from libnrniv
# (verified via nm -D); a public accessor would remove even this global read.
_hoc_return_type_code = in_dll(ctypes.c_int, libnrniv, "hoc_return_type_code")
_hoc_max_builtin_class_id = in_dll(ctypes.c_int, libnrniv, "hoc_max_builtin_class_id")
_CTEMPLATE_ID_OFFSET = 56  # cTemplate.id (oc/hocdec.h:156); Object.ctemplate at +16


def _object_is_builtin_class(obj_int):
    """True if a raw HOC obj*'s class is a built-in (registered before any user
    template). Only built-in class methods set hoc_return_type_code, so the type
    hint is trusted only for these (mirrors nrnpy_hoc.cpp:541). Called only when
    a hint actually fired, so the extra struct reads stay off the common path."""
    ctemplate = ctypes.c_void_p.from_address(obj_int + _OBJECT_CTEMPLATE_OFFSET).value
    class_id = ctypes.c_int.from_address(ctemplate + _CTEMPLATE_ID_OFFSET).value
    return class_id <= _hoc_max_builtin_class_id.value


class _Py2Nrn(ctypes.Structure):
    # Mirrors `struct Py2Nrn` in nrnpython/nrnpy_p2h.cpp:27. Layout:
    #   int type_      // 4 bytes + 4 padding
    #   PyObject* po_  // 8 bytes, total = 16
    # Option B keeps this ctypes allocation in _PY2NRN_REGISTRY; its template
    # destructor removes the entry.
    _fields_ = [
        ("type_", ctypes.c_int),
        ("_pad", ctypes.c_int),
        ("po_", ctypes.c_void_p),
    ]


# Module-level keepalive: every CFUNCTYPE callback must outlive the HOC core.
# PythonObject payloads are instead owned by the keyed registry until the
# matching stub-template destructor removes them.
_CFUNCTYPE_KEEPALIVE = []
_PY2NRN_REGISTRY = {}
_cfunctype_methods_installed = False
_public_component_hooks_installed = False
_component_error = ctypes.create_string_buffer(1024)


def _component_error_pointer(exc, message=None):
    # Core copies this message after ctypes returns; temporary bytes would die
    # too early. Even a broken exception __str__ must not escape CFUNCTYPE.
    try:
        message = (message or str(exc)).encode("utf-8", errors="replace")
        message = message[:1023].decode("utf-8", errors="ignore").encode("utf-8")
    except BaseException:
        message = b"Python component callback failed"
    _component_error.value = message or b"Python component callback failed"
    return ctypes.addressof(_component_error)


# Present since dev115 (pinned: dev121); absent on dev114, which falls back to
# the legacy methods-table slots. Native providers keep their own hooks and
# ownership.
# nrn#3889 (NEURON 9.1): every dimension of an array symbol. Optional; without
# it objref arrays are treated as one-dimensional.
_nrn_symbol_array_dims = _bind_opt(
    "nrn_symbol_array_dims",
    ctypes.c_int,
    ctypes.c_void_p,
    ctypes.POINTER(ctypes.c_int),
    ctypes.c_int,
)

# nrn#3900 (pending): a pointer to one element of an object's array property,
# with every index (Matrix.x takes two). Optional; without it an element of
# Matrix.x cannot be passed as a pointer.
_nrn_property_element_ptr = _bind_opt(
    "nrn_property_element_ptr",
    ctypes.c_int,
    ctypes.c_void_p,
    ctypes.c_char_p,
    ctypes.POINTER(ctypes.c_int),
    ctypes.c_int,
    ctypes.POINTER(ctypes.POINTER(ctypes.c_double)),
    ctypes.c_char_p,
    ctypes.c_size_t,
)

# nrn#3888 (pending): the Object bound to an objref member of a HOC template
# object, public or not, as NEURON's Python module reads it (borrowed; NULL
# when nil or not an objref member). Optional; without it members are read
# through HOC, which allows only public ones.
_nrn_property_object_get = _bind_opt(
    "nrn_property_object_get", ctypes.c_void_p, ctypes.c_void_p, ctypes.c_char_p
)

_Dims8 = ctypes.c_int * 8


def symbol_array_dims(sym):
    """All dimensions of array symbol ``sym``, outermost first; only the first
    on a core without nrn_symbol_array_dims."""
    if _nrn_symbol_array_dims is not None:
        dims = _Dims8()
        ndim = _nrn_symbol_array_dims(sym, dims, 8)
        if ndim > 0:
            return tuple(dims[: min(ndim, 8)])
    return (int(_nrn_symbol_array_length(sym)),)


_nrn_template_set_component_hooks = _bind_opt(
    "nrn_template_set_component_hooks",
    ctypes.c_bool,
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.c_char_p,
    ctypes.c_size_t,
)


def _pythonobject_payload_ptr(obj):
    """Borrow the pinned Py2Nrn payload pointer; caller verifies the HOC class."""
    if not obj:
        return None
    this_ptr = ctypes.c_void_p.from_address(obj + _OBJECT_U_OFFSET).value
    # Native Py2Nrn (src/nrnpython/nrnpy_p2h.cpp:27, dev114) and our ctypes
    # payload share this pinned layout, including on providers A/C.
    # nrnpy_hoc2pyobject (:77-89) maps NULL po_ to __main__; the standalone
    # stub instead has a NULL this_pointer. Neither denotes a dead payload.
    return (
        ctypes.c_void_p.from_address(this_ptr + _PY2NRN_PO_OFFSET).value
        if this_ptr
        else None
    )


# The memory readers the per-callback paths use: bound once, a from_address
# call costs about half as much as the attribute walk to it.
_pointer_at = ctypes.c_void_p.from_address
_pyobject_at = ctypes.py_object.from_address


def _unwrap_pythonobject(obj):
    """Return the Python payload borrowed from a live PythonObject."""
    if not obj:
        return None
    # A registry key is the address of the _Py2Nrn buffer its own entry holds,
    # and only _py_pyobj_to_hoc_cfunctype wraps a payload in an Object: a hit
    # is one of our PythonObjects, without the class check. The registry is
    # empty with a native provider (A, C); a miss takes the checked path.
    if _PY2NRN_REGISTRY:
        entry = _PY2NRN_REGISTRY.get(_pointer_at(obj + _OBJECT_U_OFFSET).value)
        if entry is not None:
            _LAST_CB_CACHE[0] = obj
            _LAST_CB_CACHE[1] = entry[1]
            return entry[1]
    if _nrn_class_name(obj) != b"PythonObject":
        raise TypeError("expected a HOC PythonObject")
    this_ptr = _pointer_at(obj + _OBJECT_U_OFFSET).value
    if this_ptr:
        try:
            # The payload slot read as a PyObject*, without a cast.
            return _pyobject_at(this_ptr + _PY2NRN_PO_OFFSET).value
        except ValueError:  # a NULL payload
            pass
    return sys.modules["__main__"]


def _owned_pythonobject_to_python(obj):
    """Consume an owned PythonObject reference with either active provider."""
    try:
        return _unwrap_pythonobject(obj)
    finally:
        if obj:
            _nrn_object_unref(obj)


def _owned_hoc_object_to_python(obj):
    # Component RHS/arguments and public object returns must share ownership
    # cleanup, especially when PythonObject conversion raises.

    return _PACKAGE.utils._wrap_owned_object(obj)


# Private prototypes (not ctypes.pythonapi's shared ones). PySequence_Check
# tells a numpy scalar, which is indexable, from an array; no Python-level
# test does.
_PyNumber_Check = ctypes.PYFUNCTYPE(ctypes.c_int, ctypes.py_object)(
    ("PyNumber_Check", ctypes.pythonapi)
)
_PySequence_Check = ctypes.PYFUNCTYPE(ctypes.c_int, ctypes.py_object)(
    ("PySequence_Check", ctypes.pythonapi)
)
_Py_TPFLAGS_HEAPTYPE = 1 << 9


def _is_hoc_number(value):
    """Whether HOC takes *value* as a number, as NEURON's nrnpy_numbercheck.

    That is what PyNumber_Check accepts, unless it is a sequence or float()
    fails: a numpy scalar (numpy.bool_ too) or a Decimal is a number; complex,
    a numpy array (even 0-d), str and None are not. On a released core nor is
    an instance of a class defined in Python: NEURON 9.0 rejects every type
    with a sequence methods table, which each such class has. NEURON master,
    which the core without libnrnpython goes with, asks PySequence_Check
    instead, which accepts one that has __float__ (a Fraction too).
    """
    if not PROVIDER_HOOKS and type(value).__flags__ & _Py_TPFLAGS_HEAPTYPE:
        return False
    if not _PyNumber_Check(value) or _PySequence_Check(value):
        return False
    try:
        float(value)
    except Exception:
        return False
    return True


# Bounded rotating keepalive for strings pushed back to HOC from a Python
# component read. The pushed char** must stay valid until HOC consumes
# it (within the same expression). Mirrors real NEURON's hoc_temp_charptr,
# which hands out slots from a small rotating pool; a bounded ring keeps the
# buffers alive across the immediate read without growing without bound.
_PY2N_STR_POOL = _collections.deque(maxlen=64)


_OWN_DIR = os.path.dirname(os.path.abspath(__file__)) + os.sep


def _is_own_file(filename):
    return os.path.abspath(filename).startswith(_OWN_DIR)


def _user_tb(exc):
    """The traceback of *exc* from the first frame outside the interface."""
    tb = exc.__traceback__
    while tb is not None and _is_own_file(tb.tb_frame.f_code.co_filename):
        tb = tb.tb_next
    return tb


def _callback_traceback(exc):
    """NEURON's neuron.format_exception text of *exc*.

    NEURON's traceback starts at the user's callable, as its C++ caller has
    no Python frame; the interface's own frames at the start are left out.
    """
    return "".join(traceback.format_exception(type(exc), exc, _user_tb(exc)))


def _hoccommand_exec_failed(exc):
    """NEURON's hoccommand_exec on an Exception: print it, then a HOC error.

    NEURON prints the same text and raises the error in the call that ran the
    command (finitialize for an FInitializeHandler); it is raised there.
    """

    message = "Python Callback failed [hoccommand_exec]:\n" + _callback_traceback(exc)
    if PROVIDER_HOOKS:
        from ._hooks import failed

        failed(exc, message)
        return
    _PACKAGE._stash_hoc_error(message, exc)
    with contextlib.suppress(Exception):  # sys.stderr may be broken
        print("NEURON: " + message, end="", file=sys.stderr)


def _install_cfunctype_methods():
    """Option B: populate the methods table with CFUNCTYPE callbacks.

    Installs the stub template's destructor, hoccommand_exec (offset 88),
    pysame (offset 200) and the PythonObject component read/write hooks
    (public nrn_template_set_component_hooks on dev115; legacy slots 208/120
    on dev114). No-op if hoccommand_exec is already set (Option A or C).
    """
    global _cfunctype_methods_installed, _public_component_hooks_installed
    public_components = _nrn_template_set_component_hooks is not None

    if not _use_cfunctype:
        return

    # If methods.hoccommand_exec is already set by another path, leave it.
    try:
        _methods_sym2 = in_dll(ctypes.c_void_p, libnrniv, "_ZN6neuron6python7methodsE")
    except ValueError:
        return
    _methods_addr = ctypes.addressof(_methods_sym2)
    _hcx_slot = ctypes.c_void_p.from_address(
        _methods_addr + _METHODS_HOCCOMMAND_EXEC_OFFSET
    )
    if _hcx_slot.value:
        return  # already populated

    # Wire the stub PythonObject template into nrnpy_pyobj_sym_ so
    # nrn_object_new_wrap(sym, payload) works later. Public `nrn_symbol` is
    # hoc_lookup (neuronapi.cpp); it is bound locally for bootstrap ordering.
    try:
        _sym_lookup = _bind("nrn_symbol", ctypes.c_void_p, ctypes.c_char_p)
        _sym = _sym_lookup(b"PythonObject")
    except (AttributeError, OSError):
        _sym = None
    if not _sym:
        return  # No PythonObject template — falls back to "TypeError" at push time.
    try:
        _pyobj_sym = in_dll(ctypes.c_void_p, libnrniv, "nrnpy_pyobj_sym_")
        _pyobj_sym.value = _sym
    except ValueError:
        return
    global _pyobj_sym_var
    _pyobj_sym_var = _pyobj_sym

    # The stub template's destructor is a no-op. Replace it so the ctypes-owned
    # Py2Nrn payload and its Python object are released when the HOC object's
    # refcount reaches zero. Only done after the methods table was verified
    # empty; A and C keep libnrnpython's C++ destructor.
    _PYOBJECT_DESTRUCTOR_T = ctypes.CFUNCTYPE(None, ctypes.c_void_p)

    @_PYOBJECT_DESTRUCTOR_T
    def _py_pythonobject_destructor(payload):
        _LAST_CB_CACHE[0] = 0
        _LAST_CB_CACHE[1] = None
        entry = _PY2NRN_REGISTRY.pop(payload, None)
        if entry is not None:
            _PACKAGE._bump_model_epoch()
            entry[0].po_ = None

    _CFUNCTYPE_KEEPALIVE.append(_py_pythonobject_destructor)
    _ctemplate = ctypes.c_void_p.from_address(_sym + _SYMBOL_U_OFFSET).value
    if not _ctemplate:
        return
    _destructor_slot = ctypes.c_void_p.from_address(
        _ctemplate + _CTEMPLATE_DESTRUCTOR_OFFSET
    )
    _destructor_slot.value = ctypes.cast(
        _py_pythonobject_destructor, ctypes.c_void_p
    ).value

    _HOCCOMMAND_EXEC_T = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p)
    package = sys.modules[__package__]

    @_HOCCOMMAND_EXEC_T
    def _py_hoccommand_exec(obj_ptr, _cache=_LAST_CB_CACHE):
        # Called by NEURON's C core when an Object wrapping a Python
        # callable needs to fire. Read Object->u.this_pointer at
        # offset 8 (oc/hocdec.h:173 layout), cast to Py2Nrn*, recover
        # the registry-owned PyObject*, and call it. Return 1
        # on success so cvodeobj.cpp:511 doesn't `hoc_execerror`.
        if not obj_ptr or package._pending_callback_exc is not None:
            return 0
        try:
            if obj_ptr == _cache[0]:
                callback = _cache[1]
            else:
                # Inside the handler: an interrupt is raised as each read returns.
                this_ptr = _pointer_at(obj_ptr + _OBJECT_U_OFFSET).value
                if not this_ptr:
                    return 0
                try:
                    # The payload slot read as a PyObject*, without a cast.
                    callback = _pyobject_at(this_ptr + _PY2NRN_PO_OFFSET).value
                except ValueError:  # a NULL payload
                    return 0
                # Cache on the second miss in a row from one Object: handlers
                # that take turns (FInitializeHandlers) never hit. Only what
                # the registry holds for this payload now: a finalizer that
                # ran at a call above can have freed the PythonObject and
                # made another at the same addresses.
                if obj_ptr != _cache[2]:
                    _cache[2] = obj_ptr
                else:
                    entry = _PY2NRN_REGISTRY.get(this_ptr)
                    if entry is not None and entry[1] is callback:
                        _cache[0] = obj_ptr
                        _cache[1] = callback
            # Same dispatch as NEURON's hoccommand_exec_help1: a
            # (callable, args) tuple calls callable(*args), with a non-tuple
            # args value passed as the single argument.
            if isinstance(callback, tuple):
                args = callback[1] if isinstance(callback[1], tuple) else (callback[1],)
                func = callback[0]
            else:
                func, args = callback, ()
            # At the top level, as NEURON's nrnpy_pyCallObject. Checked here
            # because this runs per event: an unconditional
            # _call_at_top_level costs NetCon.record ~2%.
            if _hoc_thisobject.value:
                _call_at_top_level(func, args)
            else:
                _PACKAGE._bump_model_epoch()
                func(*args)
            return 1
        except BaseException as exc:
            # The core reports the failure from the return value; an
            # exception must not cross ctypes. A KeyboardInterrupt is only
            # printed: the core decides (extra_scatter_gather raises).
            package._callback_failed(exc, _hoccommand_exec_failed)
            return 0

    _CFUNCTYPE_KEEPALIVE.append(_py_hoccommand_exec)
    _hcx_slot.value = ctypes.cast(_py_hoccommand_exec, ctypes.c_void_p).value
    # Legacy mod files (test/rxd/beforestep_py.mod, nrntest) call the global
    # nrnpy_hoccommand_exec, which NEURON copies from methods.hoccommand_exec
    # when it registers its Python module (nrnpy.cpp); NULL, they jump to 0.
    try:
        _legacy_hcx = in_dll(ctypes.c_void_p, libnrniv, "nrnpy_hoccommand_exec")
    except ValueError:
        _legacy_hcx = None
    if _legacy_hcx is not None and not _legacy_hcx.value:
        _legacy_hcx.value = _hcx_slot.value

    # methods.pysame: needed by cvodeobj.cpp:540's
    # extra_scatter_gather_remove. Without it, removing a callback
    # dereferences a NULL function pointer. Mirrors `pysame` in
    # nrnpython/nrnpy_p2h.cpp:69 -- ho_eq_po composition collapsed
    # to: same PythonObject template AND same PyObject* handle.
    _PYSAME_T = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
    _nrnpy_sym_addr = in_dll(ctypes.c_void_p, libnrniv, "nrnpy_pyobj_sym_").value

    @_PYSAME_T
    def _py_pysame(o1, o2):
        if not o1 or not o2:
            return 0
        try:
            ct1 = ctypes.c_void_p.from_address(o1 + _OBJECT_CTEMPLATE_OFFSET).value
            ct2 = ctypes.c_void_p.from_address(o2 + _OBJECT_CTEMPLATE_OFFSET).value
            if not ct1 or not ct2:
                return 0
            # cTemplate.sym is at offset 0.
            sym1 = ctypes.c_void_p.from_address(ct1).value
            sym2 = ctypes.c_void_p.from_address(ct2).value
            if sym1 != _nrnpy_sym_addr or sym2 != _nrnpy_sym_addr:
                return 0
            po1 = _pythonobject_payload_ptr(o1)
            po2 = _pythonobject_payload_ptr(o2)
            return 1 if (po1 and po1 == po2) else 0
        except BaseException:
            return 0

    _CFUNCTYPE_KEEPALIVE.append(_py_pysame)
    _pysame_slot = ctypes.c_void_p.from_address(_methods_addr + _METHODS_PYSAME_OFFSET)
    _pysame_slot.value = ctypes.cast(_py_pysame, ctypes.c_void_p).value

    # Public neuronapi stack kinds. On dev114 and dev115, querying the kind of a
    # dimension marker throws. Consume known markers with nrn_int_pop, never stack_type.
    _STACK_IS_STR = 1
    _STACK_IS_VAR = 2
    _STACK_IS_NUM = 3
    _STACK_IS_OBJVAR = 4
    _STACK_IS_OBJTMP = 5
    _STACK_IS_INT = 6

    def _pop_hoc_python_value(*, discard=False, on_pop):
        stack_type = _nrn_stack_type()
        if stack_type == _STACK_IS_STR:
            value = _nrn_str_pop0()
        elif stack_type == _STACK_IS_VAR:
            value = _nrn_double_ptr_pop()
        elif stack_type == _STACK_IS_NUM:
            value = _nrn_double_pop()
        elif stack_type in (_STACK_IS_OBJVAR, _STACK_IS_OBJTMP):
            value = _object_pop_safe()
        elif stack_type == _STACK_IS_INT:
            value = _nrn_int_pop()
        else:
            raise TypeError(f"unsupported HOC argument stack type {stack_type}")
        # Advance frame accounting only after a pop succeeds, but BEFORE
        # converting an owned object or dereferencing a possibly null pointer.
        on_pop()
        if stack_type == _STACK_IS_STR:
            return None if discard else _decode_hoc_string(value)
        if stack_type == _STACK_IS_VAR:
            if not value:
                raise ReferenceError("HOC argument points to invalid storage")
            return float(value[0])
        if stack_type in (_STACK_IS_OBJVAR, _STACK_IS_OBJTMP):
            if discard:
                if value:
                    _nrn_object_unref(value)
                return None
            return _owned_hoc_object_to_python(value)
        return value

    import builtins as _builtins

    _builtins_dict = _builtins.__dict__
    _func_types = (type(lambda: None), type(_builtins.len))
    _unset = object()

    def _push_py2n_result(result):
        """Push exactly one Python result using py2n_component semantics."""

        r_type = type(result)
        if r_type is float or r_type is int or r_type is bool:
            _nrn_double_push(float(result))
        elif result is None:
            # nrnpy_po2ho(None) is a nil HOC Object, not numeric zero. The
            # distinction is observable in objref versus numeric contexts.
            _nrn_object_push(None)
        elif r_type not in _func_types and isinstance(result, (int, float)):
            _nrn_double_push(float(result))
        elif r_type not in _func_types and isinstance(result, (str, bytes)):
            encoded = result.encode("utf-8") if isinstance(result, str) else result
            c_buf = ctypes.c_char_p(encoded)
            _PY2N_STR_POOL.append(c_buf)
            _nrn_str_push(ctypes.pointer(c_buf))
        elif r_type not in _func_types and isinstance(result, _PACKAGE.object.Object):
            _nrn_object_push(result._obj)
        elif r_type not in _func_types and _is_hoc_number(result):
            # A numpy scalar or a Decimal: a number in NEURON's py2n_component.
            _nrn_double_push(float(result))
        else:
            obj_ptr = _py_pyobj_to_hoc_cfunctype(result, take_ref=False)
            if obj_ptr is not None:
                try:
                    _nrn_object_push(obj_ptr)
                except BaseException:
                    _nrn_object_ref(obj_ptr)
                    _nrn_object_unref(obj_ptr)
                    raise
                return
            po2ho = _ensure_pyobj_to_hoc()
            obj_ptr = po2ho(result) if po2ho is not None else None
            if not obj_ptr:
                raise TypeError(f"cannot return Python {r_type.__name__} to HOC")
            try:
                _nrn_object_push(obj_ptr)
            finally:
                # Transfer the creator-owned reference to the HOC temp stack.
                _nrn_object_unref(obj_ptr)

    _call_python_component = _call_at_top_level

    def _python_component_target(py_obj, name, has_payload):
        # The top-level PythonObject (no payload) evaluates the name in
        # __main__'s namespace like NEURON's py2n_component (PyRun_String),
        # so builtins such as `list` resolve too. Otherwise `._` is the
        # payload itself.
        if not has_payload:
            main_ns = vars(sys.modules["__main__"])
            val = main_ns.get(name, _unset)
            if val is not _unset:
                return val
            # eval would use __main__'s own __builtins__; only the real ones
            # (or none, which eval fills in) may take the shortcut.
            b = main_ns.get("__builtins__", _builtins)
            if b is _builtins or b is _builtins_dict:
                val = _builtins_dict.get(name, _unset)
                if val is not _unset:
                    return val
            try:
                return eval(name, main_ns)
            except NameError:
                raise AttributeError(
                    f"module '__main__' has no attribute {name!r}"
                ) from None
        if name == "_":
            return py_obj
        return getattr(py_obj, name)

    def _check_component_dimensions(ndim):
        if ndim != 1:
            raise RuntimeError(
                f"{ndim} dimensional python objects can't be accessed from hoc "
                "with var._[i1][i2]... syntax. Must use var._[i1]._[i2]... "
                "hoc syntax."
            )

    # Component read hook (legacy methods.py2n_component at offset 208):
    # HOC reading a Python object's component, `x = pyobj.attr`. A NULL legacy
    # slot SIGSEGVs inside hoc_object_component. Method arguments are popped by
    # public stack type and reversed into source order. For indexed reads,
    # nindex says a dimension marker precedes the indices; nrn_int_pop
    # consumes it.
    # Error contract: public hooks return an error pointer so core aborts
    # before another HOC statement executes, and dispatch rolls back restored
    # arguments before raising the stashed Python exception. The dev114
    # fallback instead drains the frame and pushes a placeholder.
    _PY2N_COMPONENT_T = ctypes.CFUNCTYPE(
        ctypes.c_void_p if public_components else None,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_int,
    )

    @_PY2N_COMPONENT_T
    def _py_py2n_component(ho, sym, nindex, isfunc):
        failed = None  # NEURON's HOC error text for the step that runs Python
        object_popped = False
        remaining = None
        marker_pending = bool(nindex and not isfunc)

        try:
            if not ho:
                raise TypeError("component target is not a live PythonObject")
            if nindex:
                rem = [nindex]
                remaining = rem

                def argument_popped(r=rem):
                    r[0] -= 1

                if marker_pending:
                    ndim = _nrn_int_pop()
                    marker_pending = False
                args = []
                numeric_index = False
                while rem[0]:
                    if not isfunc and rem[0] == 1:
                        numeric_index = _nrn_stack_type() == _STACK_IS_NUM
                    args.append(_pop_hoc_python_value(on_pop=argument_popped))
                args.reverse()
            else:
                args = ()
                numeric_index = False
            this_ptr = _pointer_at(ho + _OBJECT_U_OFFSET).value
            if this_ptr:
                entry = _PY2NRN_REGISTRY.get(this_ptr) if _PY2NRN_REGISTRY else None
                if entry is not None:
                    py_obj = entry[1]
                    has_payload = True
                else:
                    if _nrn_class_name(ho) != b"PythonObject":
                        raise TypeError("expected a HOC PythonObject")
                    try:
                        py_obj = _pyobject_at(this_ptr + _PY2NRN_PO_OFFSET).value
                        has_payload = True
                    except ValueError:
                        py_obj = sys.modules["__main__"]
                        has_payload = False
            else:
                py_obj = sys.modules["__main__"]
                has_payload = False
            raw_name = _nrn_symbol_name(sym)
            name = raw_name.decode("utf-8") if isinstance(raw_name, bytes) else raw_name
            if nindex and not isfunc:
                if ndim != nindex:
                    raise RuntimeError(
                        "PythonObject dimension marker disagrees with frame"
                    )
                _check_component_dimensions(ndim)
            # Attribute getters can re-enter HOC too, before __getitem__ or
            # a method starts. They need the same template-context boundary.
            failed = "No attribute: " + name
            target = _call_python_component(
                _python_component_target, (py_obj, name, has_payload)
            )
            failed = None
            if isfunc:
                failed = "PyObject method call failed: " + name
                result = _call_python_component(target, args)
                failed = None
            elif nindex:
                # Native HOC numeric subscripts truncate toward zero, not
                # Python's usual rejection of float sequence indices. Its
                # double-to-C-long cast has no portable out-of-range result;
                # reject those inputs instead of reproducing undefined behavior.
                key = int(args[0]) if numeric_index else args[0]
                if numeric_index:
                    limit = 1 << (ctypes.sizeof(ctypes.c_long) * 8 - 1)
                    if not -limit <= key < limit:
                        raise OverflowError(
                            "HOC read index is outside the C long range"
                        )
                result = _call_python_component(operator.getitem, (target, key))
            else:
                result = target

            _pop_looked_at_object()
            object_popped = True
            _push_py2n_result(result)
        except BaseException as exc:
            if PROVIDER_HOOKS:
                from ._hooks import exit_if_systemexit

                exit_if_systemexit(exc)
            _PACKAGE._stash_callback_exc(exc)
            if public_components:
                # Return across ctypes first; core unwinds the interrupted
                # frame. No placeholder or subsequent HOC statement executes.
                # The frame may be only partly consumed; OcJump restores it.
                return _component_error_pointer(exc, failed)
            try:
                if marker_pending:
                    _nrn_int_pop()
                rem = remaining if remaining is not None else [nindex]
                if rem[0]:

                    def drain_popped(r=rem):
                        r[0] -= 1

                    while rem[0]:
                        # Cleanup must not repeat a failing object conversion.
                        _pop_hoc_python_value(discard=True, on_pop=drain_popped)
                if not object_popped:
                    _pop_looked_at_object()
            except BaseException:
                pass
            # A failed best-effort drain must not skip the required return slot.
            try:
                _nrn_double_push(0.0)
            except BaseException:
                pass

    _CFUNCTYPE_KEEPALIVE.append(_py_py2n_component)

    # Assignment hook (legacy methods.hpoasgn at offset 120): HOC writing a
    # Python object's component, `$o1.x = v`. Called from hoc_object_asgn when
    # the left-hand side is a PythonObject. Operand stack on entry, top to
    # bottom: the RHS value, the PythonObject `o`, the attribute-name Symbol,
    # and nindex (0 for `.x`, 1 for a `._[i]` subscript). When indexed, a
    # dimension marker and the indices follow (pushed by hoc_object_component
    # under `isfunc & 2`). Pop in exactly that order, as the real hpoasgn in
    # nrnpy_p2h.cpp does, to keep the stack balanced; then setattr (or
    # __setitem__ with a truncated numeric index) on the live object.
    # Error contract: same as the read hook above.
    # HPOASGN_RHS_* are the possible `type_` values: parse.hpp
    # (NUMBER/STRING/OBJECTVAR) and hocdec.h (OBJECTTMP=8).
    _HPOASGN_RHS_NUMBER = 259
    _HPOASGN_RHS_STRING = 260
    _HPOASGN_RHS_OBJECTVAR = 324
    _HPOASGN_RHS_OBJECTTMP = 8
    _HPOASGN_T = (
        ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p)
        if public_components
        else ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_int)
    )

    @_HPOASGN_T
    def _py_hpoasgn(o, type_=None):
        rhs_obj = None
        target_obj = None
        remaining_indices = 0

        def index_popped():
            nonlocal remaining_indices
            remaining_indices -= 1

        try:
            if public_components:
                type_ = {
                    _STACK_IS_NUM: _HPOASGN_RHS_NUMBER,
                    _STACK_IS_STR: _HPOASGN_RHS_STRING,
                    _STACK_IS_OBJVAR: _HPOASGN_RHS_OBJECTVAR,
                    _STACK_IS_OBJTMP: _HPOASGN_RHS_OBJECTTMP,
                }.get(_nrn_stack_type())
            # Pop all fixed entries before converting values or calling user
            # code. A conversion/setter exception must not strand metadata.
            if type_ == _HPOASGN_RHS_NUMBER:
                value = _nrn_double_pop()
            elif type_ == _HPOASGN_RHS_STRING:
                value = _nrn_str_pop0()
            elif type_ in (_HPOASGN_RHS_OBJECTVAR, _HPOASGN_RHS_OBJECTTMP):
                rhs_obj = _object_pop_safe()
                value = None  # converted after the fixed metadata is drained
            else:
                raise TypeError(
                    f"unsupported PythonObject assignment stack type {type_}"
                )

            target_obj = _object_pop_safe()
            sym = _symbol_pop()
            nindex = _nrn_int_pop()

            if nindex:
                ndim = _nrn_int_pop()
                remaining_indices = nindex
                # Native assignment expects numbers. Check before popping so
                # an object key cannot throw C++ across the callback boundary.
                numeric_index = _nrn_stack_type() == _STACK_IS_NUM
                indices = []
                while remaining_indices:
                    indices.append(_pop_hoc_python_value(on_pop=index_popped))
                if ndim != nindex:
                    raise RuntimeError(
                        "PythonObject dimension marker disagrees with frame"
                    )
                _check_component_dimensions(ndim)
                if not numeric_index:
                    raise TypeError(
                        "HOC PythonObject assignment requires a numeric index"
                    )
                # Only one dimension is accepted, so no reversal is needed.
                # Unlike reads, native writes use PyLong_FromDouble, not C long.
                key = int(indices[0])
            if target_obj != o:
                raise RuntimeError("hpoasgn target stack entry did not match")

            py_obj = _unwrap_pythonobject(target_obj)
            raw_name = _nrn_symbol_name(sym)
            name = raw_name.decode("utf-8") if isinstance(raw_name, bytes) else raw_name
            if type_ in (_HPOASGN_RHS_OBJECTVAR, _HPOASGN_RHS_OBJECTTMP):
                owned_rhs = rhs_obj
                rhs_obj = None
                value = _owned_hoc_object_to_python(owned_rhs)
            elif type_ == _HPOASGN_RHS_STRING:
                value = _decode_hoc_string(value)
            if nindex:
                target = _call_python_component(
                    _python_component_target,
                    (py_obj, name, bool(_pythonobject_payload_ptr(target_obj))),
                )
                _call_python_component(operator.setitem, (target, key, value))
            else:
                _call_python_component(setattr, (py_obj, name, value))
        except BaseException as exc:
            _PACKAGE._stash_callback_exc(exc)
            if public_components:
                return _component_error_pointer(exc)
            try:
                while remaining_indices:
                    _pop_hoc_python_value(discard=True, on_pop=index_popped)
            except BaseException:
                pass
        finally:
            if rhs_obj:
                _nrn_object_unref(rhs_obj)
            if target_obj:
                _nrn_object_unref(target_obj)

    _CFUNCTYPE_KEEPALIVE.append(_py_hpoasgn)
    if public_components:
        error = _ERR_BUF()
        if not _nrn_template_set_component_hooks(
            _sym,
            ctypes.cast(_py_py2n_component, ctypes.c_void_p),
            ctypes.cast(_py_hpoasgn, ctypes.c_void_p),
            error,
            len(error),
        ):
            raise ImportError(
                f"PythonObject component registration failed: {error.value!r}"
            )
        _public_component_hooks_installed = True
    else:
        # dev114 compatibility only: newer cores never touch these slots.
        ctypes.c_void_p.from_address(
            _methods_addr + _METHODS_PY2N_COMPONENT_OFFSET
        ).value = ctypes.cast(_py_py2n_component, ctypes.c_void_p).value
        ctypes.c_void_p.from_address(
            _methods_addr + _METHODS_HPOASGN_OFFSET
        ).value = ctypes.cast(_py_hpoasgn, ctypes.c_void_p).value

    _cfunctype_methods_installed = True

    # TODO(gap-41): retire the remaining private host-context/payload layouts.
    # Component reentry currently mirrors
    # HocTopContextManager via its exported globals; a public context boundary
    # in NEURON is still the version-safe long-term fix.


def _pop_looked_at_object():
    """Pop the PythonObject that hoc_obj_look_inside_stack left on the stack.

    py2n_component receives an object the interpreter peeked, not popped, and
    must consume it before pushing the component's value (real NEURON uses
    hoc_pop_defer()). The public pop returns an owned reference, so the
    discard helper releases it immediately.
    """
    try:
        _discard_object_stack_value()
    except BaseException:
        pass


_pyobj_sym_var = None
_install_cfunctype_methods()


def _py_pyobj_to_hoc_cfunctype(py_callable, take_ref=True):
    """Wrap a Python value as a new HOC Object* (Option B only).

    Allocates a Py2Nrn, keeps the value in the payload registry, and passes
    both to `nrn_object_new_wrap`; the object's `u.this_pointer` is the
    payload. Mirrors `nrnpy_pyobject_in_obj` (nrnpython/nrnpy_p2h.cpp:91).
    Returns None under Option A so callers use native nrnpy_po2ho, whose C++
    destructor matches its own payloads.
    """
    if not _cfunctype_methods_installed:
        return None
    sym_var = _pyobj_sym_var
    if sym_var is None:
        return None
    _pyobj_sym_value = sym_var.value
    if not _pyobj_sym_value:
        return None

    py2nrn = _Py2Nrn()
    py2nrn.type_ = 1  # mirror nrnpy_pyobject_in_obj setting type_=1
    # The address of the PyObject as seen by C is id(py_callable).
    py2nrn.po_ = id(py_callable)

    # The registry owns both the ctypes payload and one strong Python reference.
    # The Option-B destructor removes this exact entry at HOC object zero-ref.
    payload = ctypes.addressof(py2nrn)
    _PY2NRN_REGISTRY[payload] = (py2nrn, py_callable)

    obj = _nrn_object_new_wrap(_pyobj_sym_value, payload)
    if not obj:
        _PY2NRN_REGISTRY.pop(payload, None)
        raise RuntimeError("failed to create HOC PythonObject wrapper")
    if not take_ref:
        # Refcount 0, for a hook whose caller takes ownership through
        # hoc_temp_objptr (NEURON's own hooks return po2ho's object after
        # --refcount).
        return obj
    # nrn_object_new_wrap returns the object at refcount 0; take one ref before
    # storing it (matches nrnpy_pyobject_in_obj's hoc_obj_ref(on)). Uses the
    # public `nrn_object_ref` (bound at module level) in place of the
    # C++-mangled `_Z11hoc_obj_refP6Object`.
    try:
        _nrn_object_ref(obj)
    except BaseException:
        _PY2NRN_REGISTRY.pop(payload, None)
        raise
    return obj


# nrn_stdout_redirect installs a callback that NEURON invokes for every
# printf / hoc print. Signature: int (*)(int stream, char* msg) where
# stream is 1 for stdout, 2 for stderr.
#
# The callback reference MUST be kept alive in module scope. If Python
# collects it, NEURON calls a dangling pointer and segfaults.
_STDOUT_CB_TYPE = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_int, ctypes.c_char_p)

_nrn_stdout_redirect = _bind("nrn_stdout_redirect", None, _STDOUT_CB_TYPE)

_stdout_callback_ref = None  # keep-alive for the active callback


def _default_stdout_sink(stream, msg):
    try:
        text = msg.decode("utf-8", errors="replace") if msg else ""
    except Exception:
        return 0
    target = sys.stderr if stream == 2 else sys.stdout
    try:
        target.write(text)
        target.flush()
    except Exception:
        pass
    return 0


def install_stdout_redirect(sink=None):
    """Route NEURON's printf/print output through a Python callable.

    sink(stream:int, msg:str) is called for every chunk; stream is 1 for
    stdout, 2 for stderr. Defaults to writing to sys.stdout / sys.stderr.
    Passing None restores the default sink. Calling again replaces the
    previous callback.
    """
    global _stdout_callback_ref

    if sink is None:
        py_sink = _default_stdout_sink
    else:

        def py_sink(stream, msg):
            try:
                _PACKAGE._bump_model_epoch()
                text = msg.decode("utf-8", errors="replace") if msg else ""
                sink(int(stream), text)
            except Exception:
                pass
            return 0

    _stdout_callback_ref = _STDOUT_CB_TYPE(py_sink)
    _nrn_stdout_redirect(_stdout_callback_ref)


# Install the default sink at import time so HOC output participates in
# normal Python stdout (Jupyter, captured-output testing, etc.).
install_stdout_redirect()

# --- C API bindings (ctypes signatures for libnrniv functions) ---
#
# Aliases for opaque C types
Section = ctypes.c_void_p
Symlist = ctypes.c_void_p
Symbol = ctypes.c_void_p
Object = ctypes.c_void_p
SymbolTableIterator = ctypes.c_void_p
SectionListIterator = ctypes.c_void_p
nrn_Item = ctypes.c_void_p
ShapePlotInterface = ctypes.c_void_p

_nrn_section_new = _bind("nrn_section_new", Section, ctypes.c_char_p)

# Sections owned by an interface's objects, as NEURON's Python module makes its
# own (gap-69). Optional: the pinned core lacks them (nrn#3917); without them
# myneuron's sections are free-standing HOC sections (nrn_section_new).
SECTION_OWNER_NAME_T = ctypes.CFUNCTYPE(ctypes.c_void_p, Section)
SECTION_OWNER_CELL_T = ctypes.CFUNCTYPE(ctypes.c_void_p, Section)
SECTION_OWNER_CELL_EQUALS_T = ctypes.CFUNCTYPE(ctypes.c_int, Section, ctypes.c_void_p)
_nrn_section_owner_hooks_set = _bind_opt(
    "nrn_section_owner_hooks_set",
    ctypes.c_bool,
    SECTION_OWNER_NAME_T,
    SECTION_OWNER_CELL_T,
    SECTION_OWNER_CELL_EQUALS_T,
    ctypes.c_char_p,
    ctypes.c_size_t,
)
_nrn_section_new_owned = _bind_opt("nrn_section_new_owned", Section, ctypes.c_void_p)
_nrn_section_owned_release = _bind_opt("nrn_section_owned_release", None, Section)
if None in (
    _nrn_section_owner_hooks_set,
    _nrn_section_new_owned,
    _nrn_section_owned_release,
):
    _nrn_section_owner_hooks_set = None

_nrn_hoc_call_raw = _bind("nrn_hoc_call", ctypes.c_int, ctypes.c_char_p)

# TODO(gap-61): retire this private OcJump entry when a public raw-HOC call
# catches errors at any depth. nrn_hoc_call (hoc_oc) catches only at the top
# level, so an error in n() called from a Python callback that HOC runs would
# unwind through the callback (tests/regression/test_nested_hoc_error.py).
# Its bool result is opposite the C API.
_hoc_valid_stmt = _bind_opt(
    "_Z14hoc_valid_stmtPKcP6Object", ctypes.c_bool, ctypes.c_char_p, ctypes.c_void_p
)


# NEURON's lookup of a StringFunctions alias on an object (getsym in
# nrnpy_hoc.cpp): the alias symbol, or NULL. It runs no HOC, so an object that
# has no alias of a name is known so without parsing anything. Not in the
# public C API; bound by its exported mangled name (on Windows its MSVC name,
# _pe_exports.MSVC_FUNCTIONS). None where the core does not export it, and the
# caller then asks HOC.
# TODO(gap-86): replace with a public lookup (a neuronapi.h function answering
# whether an object has an alias of a name), which needs no mangled name.
_ivoc_alias_lookup = _bind_opt(
    "_Z17ivoc_alias_lookupPKcP6Object",
    ctypes.c_void_p,
    ctypes.c_char_p,
    ctypes.c_void_p,
)


# One lock for every multi-step HOC interaction. A call from Python is several
# C calls (push the arguments, call, pop the result) on NEURON's single
# interpreter stack and parser buffer, and the GIL can switch threads between
# them; NEURON's own module makes each call one C call under the GIL. The GUI
# event thread (doNotify every 0.1 s) and any user thread would otherwise pop
# another thread's values or overwrite its statement mid-parse (gap-72).
# Reentrant: HOC calls back into Python, which calls HOC again.
HOC_LOCK = threading.RLock()


# Nesting of hoc_locked calls: 1 in a call from user code, more in a call a
# Python callback makes from inside HOC. Changed only under HOC_LOCK. A list,
# so nrn_func (__init__.py) counts in it as hoc_locked does, without its frame.
_HOC_DEPTH = [0]


def hoc_call_depth():
    return _HOC_DEPTH[0]


def in_hoc_call():
    """True in a callback core makes on this thread."""
    return _HOC_DEPTH[0] and HOC_LOCK._is_owned()


# HOC work of a finalizer that ran inside a HOC call, (func, arg) pairs. A gc
# pass can run there, in a callback after it returned its value to HOC or
# between pushes and their call, and HOC calls made then unbalance HOC's
# stacks (gap-107). They run when the outermost call returns: every place
# that restores _HOC_DEPTH to 0 drains them.
_AFTER_HOC = []


def after_hoc_call(func, arg):
    _AFTER_HOC.append((func, arg))


_AFTER_HOC_RUNNING = [False]


def _run_after_hoc():
    # Not again from inside: a queued deletion's own HOC calls set the depth
    # back to 0 before its pop_section(), and each nested drain would hold one
    # more section-stack slot (200 queued sections overflowed NSECSTACK).
    if _AFTER_HOC_RUNNING[0]:
        return
    if sys.is_finalizing():  # a dead thread may hold HOC_LOCK
        _AFTER_HOC.clear()
        return
    _AFTER_HOC_RUNNING[0] = True
    error = None
    try:
        while _AFTER_HOC:
            func, arg = _AFTER_HOC.pop()
            try:
                func(arg)
            except BaseException as exc:  # the others still run, on Ctrl-C too
                error = error or exc
    finally:
        _AFTER_HOC_RUNNING[0] = False
    if error is not None and not isinstance(error, Exception):
        raise error  # an Exception is dropped, as a finalizer's error would be


def hoc_locked(func):
    """Run ``func`` holding HOC_LOCK."""

    def locked(*args, **kwargs):
        with HOC_LOCK:
            depth = _HOC_DEPTH[0]  # restored, not decremented; see nrn_func
            try:
                _HOC_DEPTH[0] = depth + 1
                return func(*args, **kwargs)
            finally:
                _HOC_DEPTH[0] = depth
                if _AFTER_HOC and not depth:
                    _run_after_hoc()

    locked.__name__ = func.__name__
    locked.__qualname__ = func.__qualname__
    locked.__doc__ = func.__doc__
    locked.__wrapped__ = func
    return locked


@hoc_locked
def _nrn_hoc_call(cmd):
    if _hoc_valid_stmt is not None:
        return 0 if _hoc_valid_stmt(cmd, None) else 1
    return _nrn_hoc_call_raw(cmd)


_nrn_double_push = _bind("nrn_double_push", None, ctypes.c_double)

_nrn_global_symbol_table = _bind("nrn_global_symbol_table", Symlist)

_nrn_top_level_symbol_table = _bind("nrn_top_level_symbol_table", Symlist)

# --- Symbol table iterators ---
_nrn_symbol_table_iterator_new = _bind(
    "nrn_symbol_table_iterator_new", SymbolTableIterator, Symlist
)

_nrn_symbol_table_iterator_free = _bind(
    "nrn_symbol_table_iterator_free", None, SymbolTableIterator
)

_nrn_symbol_table_iterator_next = _bind(
    "nrn_symbol_table_iterator_next", Symbol, SymbolTableIterator
)

_nrn_symbol_table_iterator_done = _bind(
    "nrn_symbol_table_iterator_done", ctypes.c_int, SymbolTableIterator
)

_nrn_sectionlist_iterator_new = _bind(
    "nrn_sectionlist_iterator_new", SectionListIterator, nrn_Item
)

_nrn_sectionlist_iterator_free = _bind(
    "nrn_sectionlist_iterator_free", None, SectionListIterator
)

_nrn_sectionlist_iterator_next = _bind(
    "nrn_sectionlist_iterator_next", Section, SectionListIterator
)

_nrn_sectionlist_iterator_done = _bind(
    "nrn_sectionlist_iterator_done", ctypes.c_int, SectionListIterator
)

# --- Symbol metadata ---
_nrn_symbol = _bind("nrn_symbol", Symbol, ctypes.c_char_p)

_nrn_symbol_type = _bind("nrn_symbol_type", ctypes.c_int, Symbol)

_nrn_symbol_subtype = _bind("nrn_symbol_subtype", ctypes.c_int, Symbol)

# NEURON's count of mechanism types: it rises with every registered mechanism.
try:
    _N_MEMB_FUNC = in_dll(ctypes.c_int, libnrniv, "n_memb_func")
except ValueError:  # not exported: callers list mechanisms every time
    _N_MEMB_FUNC = None

_nrn_symbol_name = _bind("nrn_symbol_name", ctypes.c_char_p, Symbol)

# The Object a top-level objref holds, borrowed (no reference taken); NULL when
# the objref is nil or the symbol is not a top-level objref.
_nrn_symbol_object_get = _bind("nrn_symbol_object_get", Object, Symbol)

# A top-level strdef's value; NULL if the symbol is not a strdef.
_nrn_symbol_str_get = _bind("nrn_symbol_str_get", ctypes.c_char_p, Symbol)

_nrn_register_function = _bind(
    "nrn_register_function", None, ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int
)

_nrn_gargstr = _bind("nrn_gargstr", ctypes.c_char_p, ctypes.c_int)
_nrn_objgetarg = _bind("nrn_objgetarg", ctypes.POINTER(Object), ctypes.c_int)
_nrn_is_object_arg = _bind("nrn_is_object_arg", ctypes.c_bool, ctypes.c_int)
_nrn_is_str_arg = _bind("nrn_is_str_arg", ctypes.c_bool, ctypes.c_int)

# --- Stack operations (push / pop / HOC call) ---
# Read a double argument from the HOC operand stack inside a
# C-registered function callback. Returned pointer is owned by NEURON.
_nrn_getarg = _bind("nrn_getarg", ctypes.POINTER(ctypes.c_double), ctypes.c_int)

_nrn_hoc_ret = _bind("nrn_hoc_ret", None)

_nrn_function_call = _bind(
    "nrn_function_call_nothrow",
    ctypes.c_int,
    Symbol,
    ctypes.c_int,
    ctypes.c_void_p,
    ctypes.c_size_t,
)

_nrn_double_pop = _bind("nrn_double_pop", ctypes.c_double)

# --- Object API ---
_nrn_object_new_nothrow = _bind(
    "nrn_object_new_nothrow",
    ctypes.c_int,
    Symbol,
    ctypes.c_int,
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.c_size_t,
)


def _nrn_object_new(sym, narg, result=None, err=None):
    """Construct a HOC object without allowing C++ exceptions across ctypes.

    A caller that must release the object when an interrupt arrives as this
    returns passes the ``Object`` out-parameter and reads it afterwards. A
    caller holding HOC_LOCK passes its call depth's error buffer: the buffer
    of its _ERR_BUFS entry, not the (buffer, address) pair.
    """
    result = Object() if result is None else result
    err = _ERR_BUF() if err is None else err
    rc = _nrn_object_new_nothrow(
        sym,
        _C_INTS[narg] if narg < 16 else narg,
        ctypes.addressof(result),
        ctypes.addressof(err),
        _ERR_BUF_SIZE_C,
    )
    if rc:
        msg = err.value.decode("utf-8", errors="replace")
        raise RuntimeError(
            f"hocobj_call error: {msg}" if msg else "HOC object construction failed"
        )
    return result.value


_nrn_object_new_wrap = _bind("nrn_object_new_wrap", Object, Symbol, ctypes.c_void_p)

_nrn_object_ref = _bind("nrn_object_ref", None, Object)

_nrn_object_unref = _bind("nrn_object_unref", None, Object)

_nrn_symbol_table = _bind("nrn_symbol_table", Symlist, Symbol)

_nrn_class_name = _bind("nrn_class_name", ctypes.c_char_p, Object)

_nrn_method_symbol = _bind("nrn_method_symbol", Symbol, Object, ctypes.c_char_p)
_nrn_symbol_dataptr = _bind(
    "nrn_symbol_dataptr", ctypes.POINTER(ctypes.c_double), Symbol
)

# Smallest address treated as a real pointer from nrn_symbol_dataptr. For a
# NOTUSER runtime scalar (`n('x = 42')`) the storage is
# hoc_top_level_data[sym->u.oboff].pval. With nrn#3815 the call returns that
# address; older builds return the raw sym->u.oboff (a small symbol-table
# index, always below this threshold) as a pointer, and dereferencing it
# segfaults. The subtype-0 paths in __init__.py test against this to choose
# direct dereference or the hoc_ac_ trampoline / HOC-assign fallback.
_MIN_VALID_DATAPTR = 0x10000

_nrn_method_call = _bind(
    "nrn_method_call_nothrow",
    ctypes.c_int,
    Object,
    Symbol,
    ctypes.c_int,
    ctypes.c_void_p,
    ctypes.c_size_t,
)

# HOC defers one object unref when popping an OBJECTTMP (hoc_pop_defer).
# Real NEURON flushes it after every function/method call and when a wrapper
# is released (nrnpy_hoc.cpp:264, :847). Without the flush the deferred object
# outlives its owner: a NetCon destroyed after its source double-frees in
# PreSyn::~PreSyn. Not in the public C API; bound by its exported mangled
# name, a no-op if the core does not export it.
try:
    _hoc_unref_defer = _bind("_Z15hoc_unref_deferv", None)
except AttributeError:

    def _hoc_unref_defer():
        pass


_nrn_vector_data = _bind("nrn_vector_data", ctypes.POINTER(ctypes.c_double), Object)
# Despite the name, returns the Vector's size (vector_capacity, ivocvect.cpp).
_nrn_vector_capacity = _bind("nrn_vector_capacity", ctypes.c_int, Object)

_nrn_section_pop = _bind("nrn_section_pop", None)

# nrn_str_pop() returns char** owned by NEURON; _nrn_str_pop() decodes it to str.
_nrn_str_pop0 = _bind("nrn_str_pop", ctypes.POINTER(ctypes.c_char_p))


def _decode_hoc_string(p):
    """Decode after frame accounting; invalid UTF-8 can raise after a raw pop."""
    if not p:
        return ""
    s = p.contents.value
    if s is None:
        return ""
    return s.decode("utf-8")


def _nrn_str_pop():
    """Return a Python string from _nrn_str_pop0() result."""
    return _decode_hoc_string(_nrn_str_pop0())


_nrn_object_pop = _bind("nrn_object_pop", Object)
_nrn_stack_type = _bind("nrn_stack_type", ctypes.c_int)
_nrn_symbol_pop = _bind("nrn_symbol_pop", Symbol)
# Pops an object value: an owned Object* or None for nil.
_object_pop_safe = _nrn_object_pop
_symbol_pop = _nrn_symbol_pop


def _discard_object_stack_value():
    """Consume one object stack entry without retaining its object."""
    obj = _object_pop_safe()
    if obj:
        _nrn_object_unref(obj)


_nrn_int_pop = _bind("nrn_int_pop", ctypes.c_int)


_nrn_str_push = _bind("nrn_str_push", None, ctypes.POINTER(ctypes.c_char_p))

_nrn_object_push = _bind("nrn_object_push", None, Object)

_nrn_object_ptr_push = _bind("nrn_object_ptr_push", None, ctypes.POINTER(Object))


def _object_ptr_push(obj_ref, count):
    count[0] += 1  # see NrnRef._push
    _nrn_object_ptr_push(obj_ref)


# --- Python callable -> HOC PythonObject (lazy) ----------------------------
# Real NEURON converts a Python callable to a HOC `Object*` of class
# "PythonObject" via `nrnpy_po2ho` (src/nrnpython/nrnpy_hoc.cpp:598), which
# lives in libnrnpython.cpython-3.X.so (mangled symbol
# `_Z11nrnpy_po2hoP7_object`), not libnrniv. It is safe to call only after
# `nrnpython_reg_real` has run inside libnrnpython: that registration
# installs the "PythonObject" template and fills `neuron::python::methods`
# so `hoccommand_exec` can call back into the wrapped callable. `import
# neuron` does that registration (the bootstrap-order rule in CLAUDE.md).
# Standalone myneuron (no neuron loaded) normally never reaches this path: the
# default CFUNCTYPE provider wraps values itself (_py_pyobj_to_hoc_cfunctype).
# It is the fallback when that provider is not installed. If libnrnpython or
# the symbol cannot be found, this returns None and callers raise TypeError.

_pyobj_to_hoc_object = None  # populated lazily by _ensure_pyobj_to_hoc()


def _ensure_pyobj_to_hoc():
    """Return a ctypes-bound ``nrnpy_po2ho(PyObject*) -> Object*`` or None.

    The native allocator of the active provider: in libnrniv itself when
    Python is linked in (NRN_ENABLE_PYTHON_DYNAMIC=OFF; nrniv -python and
    source builds), else in the libnrnpython next to it (wheels). Returns None
    if neither has it.

    Side effect: if nrnpy_pyobj_sym_ is unset, sets it to the stub PythonObject
    symbol (needed when -nopython ran without loading libnrnpython).
    """
    global _pyobj_to_hoc_object
    if _pyobj_to_hoc_object is not None:
        return _pyobj_to_hoc_object

    sym_name = "_Z11nrnpy_po2hoP7_object"  # nrnpy_po2ho(PyObject*)
    lib = libnrniv if hasattr(libnrniv, sym_name) else _load_sibling_libnrnpython()
    if lib is None:
        return None

    # Under -nopython the stub PythonObject is registered but
    # nrnpy_pyobj_sym_ (normally set by nrnpython_reg_real) stays unset.
    # Calling nrnpython_reg_real here would fail with "PythonObject already
    # being used as a name", so assign the stub symbol ourselves. That is
    # enough for nrnpy_pyobject_in_obj to allocate PythonObject Objects; the
    # stub's p_cons is not called on this path (only HOC's
    # `new PythonObject()` calls it).
    try:
        pyobj_sym = in_dll(ctypes.c_void_p, libnrniv, "nrnpy_pyobj_sym_")
    except ValueError:
        pyobj_sym = None
    if pyobj_sym is not None and not pyobj_sym.value:
        # Same local nrn_symbol binding as in _install_cfunctype_methods.
        try:
            _sym_lookup = _bind("nrn_symbol", ctypes.c_void_p, ctypes.c_char_p)
            sym = _sym_lookup(b"PythonObject")
        except (AttributeError, OSError):
            sym = None
        if sym:
            pyobj_sym.value = sym

    try:
        fn = getattr(lib, sym_name)
    except AttributeError:
        return None
    fn.argtypes = [ctypes.py_object]
    fn.restype = Object
    _pyobj_to_hoc_object = fn
    return fn


def _load_sibling_libnrnpython():
    """The libnrnpython next to libnrniv (the neuron wheel layout), or None."""
    lib_dir = os.path.dirname(libnrniv._name or "")
    for pattern in ("libnrnpython*.so", "libnrnpython*.dylib"):
        matches = sorted(glob.glob(os.path.join(lib_dir, pattern)))
        if matches:
            try:
                # RTLD_GLOBAL so libnrnpython sees libnrniv's already-loaded
                # symbols (hoc_obj_ref, nrnpy_pyobj_sym_, etc.) without re-dlopen.
                return ctypes.PyDLL(matches[0], mode=ctypes.RTLD_GLOBAL)
            except OSError:
                return None
    return None


_nrn_double_ptr_push = _bind(
    "nrn_double_ptr_push", None, ctypes.POINTER(ctypes.c_double)
)

_nrn_allsec = _bind("nrn_allsec", nrn_Item)

_nrn_sectionlist_data = _bind("nrn_sectionlist_data", nrn_Item, Object)

# Batched section-list gather (nrn#3834). Call with buf=NULL, maxlen=0 to
# obtain the total live count, then again with a caller-owned buffer.
_nrn_sectionlist_to_array = _bind(
    "nrn_sectionlist_to_array",
    ctypes.c_int,
    nrn_Item,
    ctypes.POINTER(ctypes.c_void_p),
    ctypes.c_int,
)

# --- Section API ---
_nrn_section_push = _bind("nrn_section_push", None, Section)

_nrn_mechanism_insert = _bind("nrn_mechanism_insert", None, Section, Symbol)

_nrn_rangevar_get = _bind(
    "nrn_rangevar_get", ctypes.c_double, Symbol, Section, ctypes.c_double
)

_nrn_section_connect = _bind(
    "nrn_section_connect", None, Section, ctypes.c_double, Section, ctypes.c_double
)

_nrn_section_length_set = _bind(
    "nrn_section_length_set", None, Section, ctypes.c_double
)

# False under pt3dconst(1). NEURON's Section.L setter asks, nrn_section_length_set
# does not. Not in the public C API.
_can_change_morph = _bind("_Z16can_change_morphP7Section", ctypes.c_int, Section)

_nrn_section_length_get = _bind("nrn_section_length_get", ctypes.c_double, Section)

_nrn_secname = _bind("nrn_secname", ctypes.c_char_p, Section)

_nrn_nseg_get = _bind("nrn_nseg_get", ctypes.c_int, Section)

_nrn_nseg_set = _bind("nrn_nseg_set", None, Section, ctypes.c_int)

_nrn_section_diam_set = _bind(
    "nrn_segment_diam_set", None, Section, ctypes.c_double, ctypes.c_double
)

_nrn_section_diam_get = _bind(
    "nrn_segment_diam_get", ctypes.c_double, Section, ctypes.c_double
)

_nrn_segment_node_index = _bind(
    "nrn_segment_node_index", ctypes.c_int, Section, ctypes.c_double
)

# A node's mechanisms in the order of its property list, the order NEURON's
# `for mech in seg` follows. Optional: the pinned core lacks it; without it a
# segment yields its mechanisms in registration order.
_nrn_segment_mechanisms = _bind_opt(
    "nrn_segment_mechanisms",
    ctypes.c_int,
    Section,
    ctypes.c_double,
    ctypes.POINTER(Symbol),
    ctypes.c_int,
)

# Section-tree accessors (nrn#3835). Each returns a Section* or NULL.
_nrn_section_parent = _bind("nrn_section_parent", Section, Section)
_nrn_section_child = _bind("nrn_section_child", Section, Section)
_nrn_section_sibling = _bind("nrn_section_sibling", Section, Section)

_nrn_property_get = _bind("nrn_property_get", ctypes.c_double, Object, ctypes.c_char_p)

_nrn_property_array_get = _bind(
    "nrn_property_array_get", ctypes.c_double, Object, ctypes.c_char_p, ctypes.c_int
)

_nrn_property_set = _bind(
    "nrn_property_set", None, Object, ctypes.c_char_p, ctypes.c_double
)

_nrn_property_array_set = _bind(
    "nrn_property_array_set",
    None,
    Object,
    ctypes.c_char_p,
    ctypes.c_int,
    ctypes.c_double,
)

_nrn_property_data_handle_is_valid = _bind(
    "nrn_property_data_handle_is_valid",
    ctypes.c_bool,
    Object,
    ctypes.c_char_p,
    ctypes.c_int,
)


def _property_get_checked(obj, name):
    value = _nrn_property_get(obj, name)
    # Invalid point-process handles and valid NaN values share the C sentinel.
    # Probe validity only for NaN so ordinary property reads need one crossing.
    if math.isnan(value) and not _nrn_property_data_handle_is_valid(obj, name, 0):
        raise ValueError("Invalid data_handle")
    return value


def _property_array_get_checked(obj, name, index):
    value = _nrn_property_array_get(obj, name, index)
    if math.isnan(value) and not _nrn_property_data_handle_is_valid(obj, name, index):
        raise ValueError("Invalid data_handle")
    return value


def _not_a_number(error_type, text):
    """The error for a value that is no number: NEURON raises ValueError("bad
    value") for a range variable, and TypeError with Python's text for a
    point-process property, so the caller picks the type."""
    return error_type(f"bad value: {text}" if error_type is ValueError else text)


def _refused_double(exc, error_type):
    """_not_a_number for a value ctypes refused as a double argument."""
    return _not_a_number(error_type, exc.args[0].rpartition(": ")[2])


def _as_double(value):
    """``value`` as a double; a str, None or other non-number is a TypeError
    ("must be real number, not str"), as for a NEURON global."""
    return ctypes.c_double(value).value


def _to_double(value, error_type):
    """``value`` as a double, any failure reported by _not_a_number.

    Conversion can run user code (``__float__``) that deletes the section or
    uninserts the mechanism the write is about to use. Callers convert before
    their liveness checks, and skip this call for a plain float or int, which
    cannot run any.
    """
    try:
        return ctypes.c_double(value).value
    except Exception as exc:
        raise _not_a_number(error_type, str(exc)) from None


def _property_set_checked(obj, name, value):
    # Writes have no NaN sentinel to gate on, so the validity probe runs on
    # every write. Real NEURON raises AttributeError("POINTER is NULL") for
    # an attribute write through an unset/opaque POINTER; a silent write-
    # through corrupts the invalid handle's target.
    if not _nrn_property_data_handle_is_valid(obj, name, 0):
        raise AttributeError("POINTER is NULL")
    try:
        _nrn_property_set(obj, name, value)
    except ctypes.ArgumentError as exc:
        raise _refused_double(exc, TypeError) from None


def _property_array_set_checked(obj, name, index, value):
    if not _nrn_property_data_handle_is_valid(obj, name, index):
        raise AttributeError("POINTER is NULL")
    try:
        _nrn_property_array_set(obj, name, index, value)
    except ctypes.ArgumentError as exc:
        raise _refused_double(exc, TypeError) from None


def _ref_property_set_checked(obj, name, value):
    # The h.ref()/._ref_ path mirrors real's ValueError instead of the
    # attribute path's AttributeError.
    if not _nrn_property_data_handle_is_valid(obj, name, 0):
        raise ValueError("Invalid data_handle")
    _nrn_property_set(obj, name, value)


def _ref_property_array_set_checked(obj, name, index, value):
    if not _nrn_property_data_handle_is_valid(obj, name, index):
        raise ValueError("Invalid data_handle")
    _nrn_property_array_set(obj, name, index, value)


def _property_push_checked(obj, name, count):
    # Pushing an invalid handle hands downstream consumers (Vector.record)
    # a pointer that SIGSEGVs at finitialize; refuse it like real refuses
    # the record argument. *count*: see NrnRef._push.
    if not _nrn_property_data_handle_is_valid(obj, name, 0):
        raise ValueError("Invalid data_handle")
    count[0] += 1
    _nrn_property_push(obj, name)


def _property_array_push_checked(obj, name, index, count):
    if not _nrn_property_data_handle_is_valid(obj, name, index):
        raise ValueError("Invalid data_handle")
    count[0] += 1
    _nrn_property_array_push(obj, name, index)


_nrn_section_is_active = _bind("nrn_section_is_active", ctypes.c_bool, Section)

_nrn_rangevar_set = _bind(
    "nrn_rangevar_set", None, Symbol, Section, ctypes.c_double, ctypes.c_double
)

# Push a pointer to element `index` of a range variable array (nrn#3905,
# merged after the pinned core). nrn_rangevar_push reads the index from the HOC
# stack behind an array-dimension marker the C API cannot push, and throws
# without it. Optional; without it an element reference cannot be passed as a
# pointer.
# The text NEURON prints for a reference, e.g.
# data_handle<double>{Node::field::Voltage row=0/2 val=-65} (gap-65). Optional:
# merged after the pinned core.
_nrn_rangevar_handle_str = _bind_opt(
    "nrn_rangevar_handle_str",
    ctypes.c_int,
    Symbol,
    Section,
    ctypes.c_double,
    ctypes.c_int,
    ctypes.c_char_p,
    ctypes.c_size_t,
)

_nrn_rangevar_push_nothrow = _bind_opt(
    "nrn_rangevar_push_nothrow",
    ctypes.c_int,
    Symbol,
    Section,
    ctypes.c_double,
    ctypes.c_int,
    ctypes.c_char_p,
    ctypes.c_size_t,
)

# Both return one owned Object* reference, or NULL for a non-live RANDOM member.
_nrn_segment_nmodlrandom_get = _bind(
    "nrn_segment_nmodlrandom_get", Object, Section, ctypes.c_double, Symbol
)

_nrn_pntproc_nmodlrandom_get = _bind(
    "nrn_pntproc_nmodlrandom_get", Object, Object, Symbol
)

# PlotShape accessors; see plotting._PlotShapePlot._get_plot_data.
_nrn_get_plotshape_interface = _bind(
    "nrn_get_plotshape_interface", ShapePlotInterface, Object
)

_nrn_symbol_is_array = _bind("nrn_symbol_is_array", ctypes.c_bool, Symbol)

_nrn_get_plotshape_section_list = _bind(
    "nrn_get_plotshape_section_list", Object, ShapePlotInterface
)

_nrn_get_plotshape_varname = _bind(
    "nrn_get_plotshape_varname", ctypes.c_char_p, ShapePlotInterface
)

_nrn_get_plotshape_low = _bind(
    "nrn_get_plotshape_low", ctypes.c_float, ShapePlotInterface
)

_nrn_get_plotshape_high = _bind(
    "nrn_get_plotshape_high", ctypes.c_float, ShapePlotInterface
)

_nrn_symbol_array_length = _bind("nrn_symbol_array_length", ctypes.c_int, Symbol)

# --- Ra, rallbranch, ref/unref, distance ---
_nrn_section_Ra_get = _bind("nrn_section_Ra_get", ctypes.c_double, Section)

_nrn_section_Ra_set = _bind("nrn_section_Ra_set", None, Section, ctypes.c_double)

_nrn_section_rallbranch_get = _bind(
    "nrn_section_rallbranch_get", ctypes.c_double, Section
)

_nrn_section_rallbranch_set = _bind(
    "nrn_section_rallbranch_set", None, Section, ctypes.c_double
)

_nrn_rangevar_push = _bind("nrn_rangevar_push", None, Symbol, Section, ctypes.c_double)

_nrn_setpointer_pop = _bind(
    "nrn_setpointer_pop",
    ctypes.c_int,
    Symbol,
    Section,
    ctypes.c_double,
    ctypes.c_char_p,
    ctypes.c_size_t,
)

_nrn_pp_setpointer_pop = _bind(
    "nrn_pp_setpointer_pop",
    ctypes.c_int,
    Object,
    ctypes.c_char_p,
    ctypes.c_char_p,
    ctypes.c_size_t,
)

_nrn_property_push = _bind("nrn_property_push", None, Object, ctypes.c_char_p)

_nrn_property_array_push = _bind(
    "nrn_property_array_push", None, Object, ctypes.c_char_p, ctypes.c_int
)

_nrn_double_ptr_pop = _bind("nrn_double_ptr_pop", ctypes.POINTER(ctypes.c_double))
# The same pop as an address: an int is not tracked by the garbage collector, so
# a loop of pops runs no gc pass between its nodes (a pointer object does).
# (Indexing makes a second function object; getattr returns the cached one.)
_nrn_double_ptr_pop_address = libnrniv["nrn_double_ptr_pop"]
_nrn_double_ptr_pop_address.argtypes = []
_nrn_double_ptr_pop_address.restype = ctypes.c_void_p

_nrn_section_ref = _bind("nrn_section_ref", None, Section)

_nrn_section_unref = _bind("nrn_section_unref", None, Section)

_nrn_cas = _bind("nrn_cas", Section)

# Reserved: nrn_prop_exists (check whether an Object has a given property)
# is bound but not currently used in myneuron.
_nrn_prop_exists = _bind("nrn_prop_exists", ctypes.c_bool, Object)

_nrn_distance = _bind(
    "nrn_distance", ctypes.c_double, Section, ctypes.c_double, Section, ctypes.c_double
)


# ---------------------------------------------------------------------------
# C-side staleness counters
#
# NEURON globals that change when topology or geometry changes:
#   diam_changed         cabcode.cpp:55   dirty flag; set on nseg/diam/L
#                                         mutation, cleared at finitialize
#   structure_change_cnt treeset.cpp:66   bumped when NEURON recomputes
#                                         structure (typically at finitialize)
#
# (diam_changed, structure_change_cnt) is the staleness signal for cached
# pointers: if it differs between cache time and read time, the pointer may
# be stale. It catches changes from any source (HOC, real NEURON, models that
# call nrn_section_new directly), not just myneuron's setters.
_diam_changed = in_dll(ctypes.c_int, libnrniv, "diam_changed")
_structure_change_cnt = in_dll(ctypes.c_int, libnrniv, "structure_change_cnt")

# WHY ctypes .value: ~94 ns/read vs numpy ~106 ns at 5M reads, and no numpy
# dependency on the hot path. Measurements:
# benchmarks/README.md#historical-implementation-measurements.


def get_topology_version():
    """Return an opaque tuple that changes when topology/diam changes.

    Suitable for staleness checks on cached range-variable pointers.
    Compare two return values with `==` / `!=`; do not interpret the
    components.
    """
    return (_diam_changed.value, _structure_change_cnt.value)


# Set when a section is created, deleted, connected or disconnected, or its
# nseg changes (cabcode.cpp:51); cleared by setup_topology. A section loop
# keeps it set, because setup_topology raises before clearing it.
_tree_changed = in_dll(ctypes.c_int, libnrniv, "tree_changed")


def _ensure_topology(sec_ptr, x):
    """Run the tree setup that a raw C call at sec(x) would run, nothrow.

    node_exact (cabcode.cpp:1800-1824) runs setup_topology when
    tree_changed is set and x is the section's 0 end after its orientation.
    On a section loop setup_topology raises "A loop exists involving
    section ..." (section_order, solve.cpp:766-773) or "... connection will
    form loop" (nrn_parent_info, cabcode.cpp:1603-1608): a C++ throw, which
    aborts the process when it crosses ctypes. HOC this_node(x)
    (cabcode.cpp:2135) makes the same node_exact call through the nothrow
    function API, so here it is RuntimeError with NEURON's message. The loop
    keeps tree_changed set, and every later access raises again, as in
    NEURON.

    Call it before a raw C call that resolves an end of the section. A
    deleted section is left to the caller's liveness check. With no setup
    pending it is one int read.
    """
    if not _tree_changed.value or not _nrn_section_is_active(sec_ptr):
        return
    sym = _nrn_symbol(b"this_node")
    err = _ERR_BUF()
    with HOC_LOCK:
        _nrn_section_push(sec_ptr)
        try:
            _nrn_double_push(x)
            ret = _nrn_function_call(sym, 1, err, _ERR_BUF_SIZE)
            # The return value, or after a failure the argument the nothrow
            # call put back on the stack (gap-56).
            _nrn_double_pop()
        finally:
            _nrn_section_pop()
    if ret:
        raise RuntimeError(err.value.decode("utf-8", errors="replace"))


# ---------------------------------------------------------------------------
# Type code discovery
#
# parse.ypp's token values (VAR=263, FUNCTION=270, ...) are parser internals;
# neuronapi.cpp:236: "types are in parse.hpp and are not the same between
# versions, so we really should wrap." So the codes are read at import time
# from symbols whose kind is known:
#   t           → VAR             (global double)
#   sin         → BLTIN           (math built-in)
#   finitialize → FUN_BLTIN       (function returning double)
#   secname     → STRINGFUNC      (function returning string)
#   hh          → MECHANISM       (density mechanism)
#   IClamp      → TEMPLATE        (HOC class)
#   v           → RANGEVAR        (range variable on segment)
#
# Template-scoped codes (SECTION, OBFUNCTION) are discovered after
# NEURON is initialized by spinning up a probe template.


class TypeCodes:
    """Type codes discovered at runtime by probing known symbols.

    Dispatch compares against ``TYPES.VAR`` etc., never integer literals, so a
    NEURON that renumbers its token enum does not break it.
    """

    __slots__ = (
        # Top-level codes
        "STRING",  # top-level strdef (260) — also object STRDEF members
        "VAR",  # global double (t, dt, celsius); also USERPROPERTY (L, nseg)
        "BLTIN",  # math built-in (sin, cos, exp)
        "FUNCTION",  # HOC func/method returning double (270); distinct from FUN_BLTIN (280)
        "FUN_BLTIN",  # C-registered function returning double (finitialize, x3d)
        "PROCEDURE",  # HOC PROC
        "STRINGFUNC",  # function returning string (secname)
        "OBJECTFUNC",  # built-in function returning object (object_pushed)
        "OBJECTVAR",  # top-level objref (324) — `objref foo`
        "MECHANISM",  # density mechanism (hh, pas)
        "TEMPLATE",  # HOC class (IClamp, Vector)
        "RANGEVAR",  # range variable on segment (v, gnabar_hh)
        "RANGEOBJ",  # NMODL RANDOM range object (runtime-probed after MOD load)
        # Template / method codes
        "SECTION",  # template public section (cell.soma)
        "OBFUNCTION",  # template method returning object (HOC obfunc)
        "METHOD_OBFUNC",  # C-side method returning object (Vector.c, List.object)
        "METHOD_STRFUNC",  # method returning string (Vector.label)
        "METHOD_SECTIONREF",  # method returning Section (SectionRef.sec/parent/root)
        # Subtypes of VAR (hocdec.h:83-90 #defines, probed via known symbols)
        "USERINT",  # int scalar VAR (stoprun, hoc_ac_)
        "USERDOUBLE",  # double scalar VAR (t, dt, celsius)
        "USERPROPERTY",  # section-level property (L, nseg, Ra)
        "USERFLOAT",  # float scalar VAR — declared in hocdec.h:86 but not
        # known to be probable from a stock symbol table;
        # left None unless discovery succeeds.
        # Subtype of TEMPLATE (hocdec.h CPLUSOBJECT): a class implemented in
        # C++, built in or from a MOD file (Vector, List, IClamp, ExpSyn).
        # A HOC template has subtype 0.
        "CPLUSOBJECT",
        "_RAW",  # debug: full discovered map
    )

    def __init__(self):
        for name in self.__slots__:
            object.__setattr__(self, name, None)
        object.__setattr__(self, "_RAW", {})

    def _set(self, attr, value):
        code = int(value)
        object.__setattr__(self, attr, code)
        self._RAW[attr] = code

    def discover(self):
        """Probe known top-level symbols to populate type codes."""
        # FUNCTION (270) is probed via Vector.size in discover_template_scoped.
        probes = {
            "VAR": b"t",
            "BLTIN": b"sin",
            "FUN_BLTIN": b"finitialize",
            "STRINGFUNC": b"secname",
            "OBJECTFUNC": b"object_pushed",  # built-in obfunc returning Object
            "MECHANISM": b"hh",
            "TEMPLATE": b"IClamp",
            "RANGEVAR": b"v",
        }
        for attr, sym_name in probes.items():
            sym = _nrn_symbol(sym_name)
            if sym:
                self._set(attr, _nrn_symbol_type(sym))

        # VAR subtypes (hocdec.h:83-90). Stable across NEURON versions
        # but probed so we never embed the integer literal in dispatch
        # code. Expected: USERINT=1, USERDOUBLE=2, USERPROPERTY=3.
        # USERFLOAT (4) has no obvious stock probe and is left None.
        subtype_probes = {
            "USERINT": b"stoprun",  # int stop flag
            "USERDOUBLE": b"t",  # double simulation time
            "USERPROPERTY": b"nseg",  # section-level property
            "CPLUSOBJECT": b"Vector",  # a C++ class
        }
        for attr, sym_name in subtype_probes.items():
            sym = _nrn_symbol(sym_name)
            if sym:
                self._set(attr, _nrn_symbol_subtype(sym))

    def discover_template_scoped(self, hoc_exec):
        """Discover template-scoped and method-level codes.

        Also discovers top-level codes that need an active HOC session
        (PROCEDURE — no built-in matches at startup until stdrun loads).

        ``hoc_exec`` is a callable that runs a HOC string (e.g. ``n``).
        """
        # TODO(gap-46): _mn_type_probe_proc, _mn_type_probe_str, and
        # _MNTypeProbe are permanently visible in the HOC namespace after this
        # runs. No C API exists to delete HOC symbols, so they leak into the
        # global symbol table (harmless, but shows up in a full name dump).

        # PROCEDURE code. The body must stay empty: `local x` would leave a
        # global `x` that broke user code naming something x (SectionRef.rename).
        hoc_exec("proc _mn_type_probe_proc() { }")
        # STRING (260): define a throwaway strdef to probe.
        hoc_exec("strdef _mn_type_probe_str")
        for attr, sym_name in (
            ("PROCEDURE", b"_mn_type_probe_proc"),
            # OBJECTVAR (324): `hoc_obj_` is a built-in objref always present.
            ("OBJECTVAR", b"hoc_obj_"),
            ("STRING", b"_mn_type_probe_str"),
        ):
            sym = _nrn_symbol(sym_name)
            if sym:
                self._set(attr, _nrn_symbol_type(sym))

        # SECTION follows the `create` keyword (parse.ypp: %token SECTIONKEYWORD
        # SECTION). No symbol has this type until a section exists, and a section
        # would mark the model changed: `import neuron` can follow finitialize (a
        # HOC run through CoreNEURON: "internal structures ... are out of date").
        self._set("SECTION", int(_nrn_symbol_type(_nrn_symbol(b"create"))) + 1)

        # Obfunc method, read from the template's symbol table.
        if not _nrn_symbol(b"_MNTypeProbe"):  # a re-import: HOC keeps it
            hoc_exec(
                "begintemplate _MNTypeProbe\n"
                "public get_obj\n"
                "obfunc get_obj() { return new Vector(1) }\n"
                "endtemplate _MNTypeProbe\n"
            )
        self._record_class_member(b"_MNTypeProbe", b"get_obj", "OBFUNCTION")

        # Probe method-level codes via known built-in classes.
        # Vector.size  → HOC FUNCTION code (270), shared with top-level
        #                user-defined `func` and template `func` methods.
        # Vector.c     → C-side method returning object   (329)
        # Vector.label → method returning string          (330)
        vec_sym = _nrn_symbol(b"Vector")
        vec_obj = _nrn_object_new(vec_sym, 0) if vec_sym else None
        if vec_obj:
            try:
                for member, attr in (
                    (b"size", "FUNCTION"),
                    (b"c", "METHOD_OBFUNC"),
                    (b"label", "METHOD_STRFUNC"),
                ):
                    msym = _nrn_method_symbol(vec_obj, member)
                    if msym:
                        self._set(attr, _nrn_symbol_type(msym))
            finally:
                try:
                    _nrn_object_unref(vec_obj)
                except Exception:
                    pass

    def _record_class_member(self, class_name, member, attr):
        """Record the type of a class's member, found without an instance."""
        iterator = _nrn_symbol_table_iterator_new(
            _nrn_symbol_table(_nrn_symbol(class_name))
        )
        try:
            while not _nrn_symbol_table_iterator_done(iterator):
                sym = _nrn_symbol_table_iterator_next(iterator)
                if _nrn_symbol_name(sym) == member:
                    self._set(attr, _nrn_symbol_type(sym))
                    break
        finally:
            _nrn_symbol_table_iterator_free(iterator)

    def probe_section_ref(self):
        """Probe METHOD_SECTIONREF. A SectionRef instance would need a section."""
        self._record_class_member(b"SectionRef", b"sec", "METHOD_SECTIONREF")

    def record_rangeobj(self, code):
        """Record RANGEOBJ after a public wrapper validates a live symbol.

        Stock NEURON has no RANGEOBJ symbol before a RANDOM-bearing MOD file is
        loaded, so import-time probing is impossible. The fail-closed public
        wrappers validate the symbol first; only then is its runtime type code
        safe to cache here.
        """
        code = int(code)
        current = self.RANGEOBJ
        if current is not None and current != code:
            raise RuntimeError(f"RANGEOBJ type code changed from {current} to {code}")
        self._set("RANGEOBJ", code)

    # Names that are allowed to stay None after discovery (documented).
    # USERFLOAT (hocdec.h:86) has no obvious stock-symbol probe; no
    # dispatch path currently depends on it.
    _OPTIONAL = frozenset({"_RAW", "USERFLOAT", "RANGEOBJ"})

    def validate(self):
        """Return True if every required type code was discovered."""
        missing = [
            n
            for n in self.__slots__
            if n not in self._OPTIONAL and getattr(self, n) is None
        ]
        if missing:
            warnings.warn(
                "myneuron: could not discover type codes for: "
                + ", ".join(missing)
                + ". Some dispatch paths may not work."
            )
            return False
        return True

    def __repr__(self):
        pairs = [(n, getattr(self, n)) for n in self.__slots__ if n != "_RAW"]
        return "TypeCodes(" + ", ".join(f"{n}={v}" for n, v in pairs) + ")"


# Global singleton, populated by discover() at module import time below.
TYPES = TypeCodes()
TYPES.discover()
# Top-level codes are discovered here. Template-scoped ones are filled by
# __init__.py after the singleton exists; TYPES.SECTION etc. are None until then.


# --- Range-variable access in one call ---
# nrn_rangevar_get_or_nan (nrn#3969) reads a scalar range variable and
# returns NaN, never throwing, for a deleted section, a mechanism absent at x,
# an unset or opaque POINTER or i_membrane_ without fast_imem.
# nrn_rangevar_set_nothrow writes it, with the same bookkeeping as
# nrn_rangevar_set (rangevar_written), and returns nonzero for the same cases
# (neuronapi.cpp). Neither is in the pinned dev121 core: None there.
_i, _d, _p = ctypes.c_int, ctypes.c_double, ctypes.c_char_p
_nrn_rangevar_get_or_nan = _bind_opt("nrn_rangevar_get_or_nan", _d, Symbol, Section, _d)
_nrn_rangevar_set_nothrow = _bind_opt(
    "nrn_rangevar_set_nothrow", _i, Symbol, Section, _d, _i, _d, _p, ctypes.c_size_t
)
if _nrn_rangevar_get_or_nan is None or _nrn_rangevar_set_nothrow is None:
    _nrn_rangevar_get_or_nan = _nrn_rangevar_set_nothrow = None


# A private prototype: setting argtypes on ctypes.pythonapi's shared entry
# would change it for every other library in the process.
# Py_ssize_t length; flags 0x100 = PyBUF_READ, 0x200 = PyBUF_WRITE.
_MEMVIEW_FROM_MEMORY = ctypes.PYFUNCTYPE(
    ctypes.py_object, ctypes.c_void_p, ctypes.c_ssize_t, ctypes.c_int
)(("PyMemoryView_FromMemory", ctypes.pythonapi))
_C_DOUBLE_FROM_ADDR = ctypes.c_double.from_address

# nrn_section_change_counter gives the address of the core's count of section
# deletions and nseg changes. A section found active when the count read N is
# still active, with the same nseg, while it reads N; read through the
# address, the count costs no call. None on a core without it (dev121).
if hasattr(libnrniv, "nrn_section_change_counter"):
    _section_changes_addr = _bind("nrn_section_change_counter", ctypes.c_void_p)()
    _section_changes = ctypes.c_size_t.from_address(_section_changes_addr)
    _section_changes_mv = _MEMVIEW_FROM_MEMORY(
        _section_changes_addr, ctypes.sizeof(ctypes.c_size_t), 0x100
    ).cast("N")
else:
    _section_changes = _section_changes_mv = None

# nrn_vector_change_counter(vec) gives the address of a count the Vector keeps:
# it goes up when the size changes or the data may have moved. While it reads
# N, the data pointer and size taken after reading N stay valid. The address
# lives as long as the Vector, which a wrapper keeps alive. None on a core
# without it (dev121).
_nrn_vector_change_counter = _bind_opt(
    "nrn_vector_change_counter", ctypes.c_void_p, Object
)


def _vector_changes_view(obj):
    """A read-only size_t view of the Vector *obj*'s change count."""
    return _MEMVIEW_FROM_MEMORY(
        _nrn_vector_change_counter(obj), ctypes.sizeof(ctypes.c_size_t), 0x100
    ).cast("N")


# nrn_data_change_counter gives the address of the core's monotonic count of
# SoA storage moves/erasures, section deletions, nseg changes and KSChan symbol
# edits. Paired with nrn_rangevar_ptr_or_null (interior side-effect-free SoA
# range-variable pointers only), a double* captured after reading N stays valid
# while the count holds at N. None on a core without both (dev121).
_nrn_rangevar_ptr_or_null = _bind_opt(
    "nrn_rangevar_ptr_or_null", ctypes.c_void_p, Symbol, Section, _d
)
# Only with the one-call accessors too: the cached paths fall back to them
# for the values that have no address to keep (i_membrane_, extracellular).
if (
    hasattr(libnrniv, "nrn_data_change_counter")
    and _nrn_rangevar_ptr_or_null is not None
    and _nrn_rangevar_get_or_nan is not None
):
    _data_changes_addr = _bind("nrn_data_change_counter", ctypes.c_void_p)()
    _data_changes = ctypes.c_size_t.from_address(_data_changes_addr)
    _data_changes_mv = _MEMVIEW_FROM_MEMORY(
        _data_changes_addr, ctypes.sizeof(ctypes.c_size_t), 0x100
    ).cast("N")
else:
    _data_changes = _data_changes_mv = _nrn_rangevar_ptr_or_null = None

# Bulk interior-segment read/write for psection() and Section rangevar broadcast.
_nrn_rangevar_set_all = _bind_opt(
    "nrn_rangevar_set_all", _i, Symbol, Section, _d, _p, ctypes.c_size_t
)

# MYNEURON_NO_DIRECT_POINTERS=1 turns the counter-gated pointer caches off, so
# a test can compare them with the checked paths on the same core.
if os.environ.get("MYNEURON_NO_DIRECT_POINTERS"):
    _data_changes = _data_changes_mv = _nrn_rangevar_ptr_or_null = None
    _nrn_vector_change_counter = None

# MYNEURON_CHECK_POINTERS=1 checks every read and write through a kept address
# against NEURON's checked call (_check.py). The Vector side is in object.py.
if _check.ENABLED and _nrn_rangevar_ptr_or_null is not None:
    _nrn_rangevar_ptr_or_null, _C_DOUBLE_FROM_ADDR = _check.rangevar_hooks(
        _nrn_rangevar_ptr_or_null, _nrn_rangevar_get_or_nan
    )

# The write's constant arguments, as objects of the argument types, which
# ctypes passes fastest (about 150 ns less a call). No error buffer: on a
# failure the caller's checked path raises NEURON's error, and the core takes
# NULL (about 30 ns less than a buffer it clears on every call).
_RV_INDEX = ctypes.c_int(0)
_RV_ERR, _RV_ERR_SIZE = None, ctypes.c_size_t(0)
