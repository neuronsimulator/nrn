"""myneuron — Python interface to NEURON via the C API and ctypes.

Provides the NEURON singleton (n/h), Section, and dynamic class dispatch.
"""
import builtins
import contextlib
import ctypes
import numbers
import operator
import pkgutil
import sys
import traceback
import types

from . import _coreneuron, _rvp_hook
from ._docs import top_level_doc as _top_level_doc
from .api import (
    _N_MEMB_FUNC,
    _nrn_kschan_symbol_changes,
    HOC_LOCK,
    in_dll,
    _as_double,
    _callback_traceback,
    _decode_hoc_string,
    _user_tb,
    _is_hoc_number,
    _CFUNCTYPE_KEEPALIVE,
    hoc_call_depth,
    hoc_locked,
    symbol_array_dims,
    _C_INTS,
    _C_INT_0,
    _ERR_BUFS,
    _ERR_BUF_SIZE_C,
    _LAST_CB_CACHE,
    _HOC_DEPTH,
    _AFTER_HOC,
    _run_after_hoc,
    NRN_RUNNING,
    PROVIDER_HOOKS,
    _METHODS_CALL_FUNC_OFFSET,
    _METHODS_HOC_NRNPYTHON_OFFSET,
    _METHODS_MPI_ALLTOALL_TYPE_OFFSET,
    _METHODS_OPAQUE_OBJ2PYOBJ_OFFSET,
    _METHODS_PRAXIS_EFUN_OFFSET,
    TYPES,
    _at_top_level,
    _call_at_top_level,
    _hoc_thisobject,
    _check_nrn_error,
    _ensure_topology,
    _install_methods_slot,
    _nrn_allsec,
    _nrn_cas,
    _nrn_distance,
    _nrn_double_pop,
    _nrn_double_push,
    _nrn_function_call,
    _nrn_gargstr,
    _nrn_getarg,
    _nrn_is_object_arg,
    _nrn_is_str_arg,
    _nrn_hoc_call,
    _nrn_hoc_ret,
    _nrn_nseg_get,
    _nrn_object_pop,
    _nrn_register_function,
    _nrn_secname,
    _nrn_section_length_get,
    _nrn_section_push,
    _nrn_section_Ra_get,
    _nrn_section_rallbranch_get,
    _nrn_sectionlist_iterator_free,
    _nrn_sectionlist_iterator_new,
    _nrn_sectionlist_iterator_next,
    _nrn_section_is_active,
    _nrn_sectionlist_to_array,
    _nrn_str_pop0,
    _nrn_symbol,
    _nrn_symbol_dataptr,
    _nrn_symbol_is_array,
    _nrn_symbol_object_get,
    _nrn_symbol_str_get,
    _nrn_symbol_subtype,
    _nrn_symbol_type,
    _structure_change_cnt,
    _top_level_symbol,
    install_stdout_redirect,
    _nrn_objgetarg,
    _nrn_class_name,
    _unwrap_pythonobject,
    _nrn_object_ref,
    _py_pyobj_to_hoc_cfunctype,
    libnrniv,
)
from .nrnref import (
    NrnDoubleRef,
    NrnRef,
    NrnObjectPropertyRef,
    NrnObjectRef,
    NrnRangeVarRef,
    NrnStrRef,
    NrnTopStrRef,
    NrnVarRef,
    _array_index,
    _flat_index,
    _get_libc,
    _windows_c_runtime,
    numpy_element_ref,  # noqa: F401  (public: myneuron.numpy_element_ref)
    refuse_pickle,
    NrnArrayPropertyRef,
    NrnDoubleArrayElementRef,
    NrnVectorElementRef,
    _double_array_data,
)
from .object import (
    List,
    Object,
    SectionList,
    Vector,
    _HOC_STRING_ESCAPES,
    _TemplateSectionArray,
    _resolve_template_section,
)
from .sections import (
    KSCHAN_SEEN,
    forget_stale_symbols,
    PYTHON_SECTIONS,
    Section,
    _section_for,
    Segment,
)
from .utils import (
    _name_error,
    READ_ONLY_FUNCTIONS,
    TEMPLATE_CONVERTERS,
    _HocFunction,
    _NO_SEC,
    _check_sec_kwarg,
    _is_python_object_arg,
    _pop_pushed_section,
    _PythonObjectArg,
    _Singleton,
    _wrap_owned_object,
    forget_class,
    hoc_class,
    list_functions,
    _check_segment_arg,
    _segment_beside,
    _drop_return_slot,
    _return_slot_pop,
)
from .mechanism import (
    NAMES_SEEN,
    Mechanism,
    density_mechanism,
    expose_mechanism_names,
)
from . import utils as _utils

# Slot that _mn_capture_cas writes cas() into; object._resolve_template_section
# and object._steer_sectionref read it back. Module-global because a C callback cannot capture closure state.
_template_section_capture = ctypes.c_void_p(0)


def _reg_hoc_func(name_bytes, fn):
    """Register a no-arg C callback as a type-280 HOC function and keep it alive."""
    cb = ctypes.CFUNCTYPE(None)(fn)
    # Keep-alive: NEURON stores only the raw pointer, so the trampoline must
    # not be garbage-collected.
    _CFUNCTYPE_KEEPALIVE.append(cb)
    _nrn_register_function(ctypes.cast(cb, ctypes.c_void_p), name_bytes, 280)
    return cb


def _reg_methods_slot(offset, sig, fn):
    """Wrap *fn* as a CFUNCTYPE(*sig), keep it alive (as _reg_hoc_func), and
    install it into the methods slot at *offset*."""
    cb = ctypes.CFUNCTYPE(*sig)(fn)
    _CFUNCTYPE_KEEPALIVE.append(cb)
    _install_methods_slot(offset, cb)
    return cb


def _register_template_section_callback():
    """Register `_mn_capture_cas()`, which stores cas() in _template_section_capture.

    The brace-capture mechanism that uses it is described in
    object._resolve_template_section.
    """

    def _capture_cas():
        _template_section_capture.value = _nrn_cas() or 0
        # Registered as 280: the dispatcher expects hoc_ret, then a pushed double.
        _nrn_hoc_ret()
        _nrn_double_push(0.0)

    _reg_hoc_func(b"_mn_capture_cas", _capture_cas)


_register_template_section_callback()

# Cache of dynamically created NEURON classes (name → class).
# List and Vector are pre-registered so they use hand-coded subclasses.
_dynamic_classes = {"List": List, "Vector": Vector, "SectionList": SectionList}

# Set when a Python callback (e.g. an FInitializeHandler) raises inside the HOC
# frame. The exception cannot unwind through the ctypes trampoline (C++ frame;
# SIGSEGV), so the trampoline stashes it here and the dispatch chokepoints
# re-raise it after the HOC call (finitialize / run / continuerun) returns.
# Otherwise the simulation would continue on half-initialized state and give a
# plausible but wrong trace. Until then the callbacks run no more Python, which
# NEURON's HOC error would have prevented.
_pending_callback_exc = None
# hoc_call_depth() when it was stashed: only a call at that depth or an outer
# one raises it.
_pending_callback_depth = 0

# stoprun before a failed fit_praxis evaluation set it (see _register_praxis_efun).
_stoprun = in_dll(ctypes.c_int, libnrniv, "stoprun")
_praxis_saved_stoprun = [None]


def _print_exception(exc):
    """Print *exc* as PyErr_Print does: from the user's frame; a broken sys.stderr raises nothing."""
    try:
        traceback.print_exception(type(exc), exc, _user_tb(exc))
    except Exception:  # a broken sys.stderr: the hook's own fallback text
        sys.__excepthook__(type(exc), exc, exc.__traceback__)


def _stash_callback_exc(exc):
    """Stash *exc* for _raise_pending_callback_exc. The first writer wins.

    With no call from Python to raise it (HOC run by a wrapper's __del__, or by
    core itself) it is only printed: stashed, it would stay for good and stop
    every later callback.
    """
    global _pending_callback_exc, _pending_callback_depth
    if not hoc_call_depth():
        _print_exception(exc)
    elif _pending_callback_exc is None:
        _pending_callback_exc = exc
        _pending_callback_depth = hoc_call_depth()


def _stash_hoc_error(message, exc):
    """Stash the HOC error NEURON raises when a callback fails with *exc*."""
    error = RuntimeError(f"hocobj_call error: hoc_execerror: {message}")
    _stash_callback_exc(error)


def _stash_hoc_error_printed(message, exc):
    """_stash_hoc_error for a failure core would have printed as a HOC error."""
    _stash_hoc_error(message, exc)
    with contextlib.suppress(Exception):  # sys.stderr may be broken
        print("NEURON: " + message, file=sys.stderr)


def _raise_pending_callback_exc():
    """Re-raise (once) any exception stashed by a HOC-frame Python callback.

    Called at the dispatch chokepoints after a HOC call returns, so a failed
    FInitializeHandler or py2n_component read surfaces like real NEURON's
    hoc_execerror. Callers must pop the HOC return/sentinel slot first, or the
    operand stack leaks one slot per failed call.
    """
    global _pending_callback_exc
    if _pending_callback_exc is not None and hoc_call_depth() > _pending_callback_depth:
        # A call made from inside a callback after an outer call's callback
        # failed (rxd's initializer calls back into HOC during finitialize)
        # leaves the error for that outer call, as NEURON's HOC error
        # unwinds to it.
        return
    if _praxis_saved_stoprun[0] is not None:
        _stoprun.value = _praxis_saved_stoprun[0]
        _praxis_saved_stoprun[0] = None
    if _pending_callback_exc is not None:
        exc = _pending_callback_exc
        _pending_callback_exc = None
        try:
            raise exc
        finally:
            del exc  # its traceback holds this frame: a cycle until a gc


def _drop_caught_callback_exc():
    """After n.execute1(): it caught the HOC error of a callback that failed in
    its call, as NEURON's execute1 does, so the exception that callback left is
    printed, as NEURON printed it, and not raised; True then. Not one stashed
    by an outer call's callback (at a lower depth), and not a SystemExit or a
    KeyboardInterrupt, which the call raises."""
    global _pending_callback_exc
    exc = _pending_callback_exc
    if isinstance(exc, Exception) and _pending_callback_depth >= hoc_call_depth():
        _pending_callback_exc = None
        _print_exception(exc)
        return True
    return False


def _callback_failed(exc, hoc_error, other=_print_exception):
    """Handle *exc* from a Python callback core called, as nrnpy_p2h.cpp does.

    An Exception is a HOC error of the call that ran the callback. A ctypes
    callback cannot raise one; hoc_error(exc) stashes what that call raises. A
    SystemExit exits from inside NEURON's PyErr_Print; here the call raises it
    when it returns. Anything else, such as a KeyboardInterrupt, is printed and
    the call goes on, or goes to other(exc).
    """
    if isinstance(exc, SystemExit):
        if PROVIDER_HOOKS:
            from ._hooks import exit_if_systemexit

            exit_if_systemexit(exc)
        _stash_callback_exc(exc)
    elif isinstance(exc, Exception):
        hoc_error(exc)
    else:
        other(exc)


def _register_nrnpython_callback():
    """Register `nrnpython()` as a HOC function that executes Python code.

    In real NEURON, `nrnpython("code")` goes through
    `neuron::python::methods.hoc_nrnpython`, which libnrnpython.so fills with a
    `PyRun_SimpleString` handler. Without libnrnpython or an `import neuron`
    side effect that pointer stays NULL and `nrnpython(...)` is a no-op.

    This handler is registered on every import. `nrn_register_function` ->
    `hoc_install` always emallocs a new symbol in hoc_top_level_symlist
    (symbol.cpp:77) and does not overwrite an existing entry. Ours wins because
    `hoc_lookup` checks hoc_top_level_symlist before hoc_built_in_symlist
    (symbol.cpp:63-75), so our type-280 (FUN_BLTIN) entry shadows the
    libnrnpython one even after `import neuron`. Same pattern as nrnmatlab
    (MATLAB/neuron_api.cpp:495-526). It also fills methods.hoc_nrnpython when
    empty so `nrnpython()` works at template scope.

    Semantics matched against real NEURON:
      * single string argument, executed in `__main__` (matches
        `PyRun_SimpleString`),
      * returns 1.0 on success, 0.0 on error (matches
        `(PyRun_SimpleString == 0)`),
      * Python exceptions are printed to stderr but do not propagate
        into the HOC frame,
      * except SystemExit, on which PyRun_SimpleString's PyErr_Print exits:
        the HOC call that ran nrnpython() raises it when it returns.
    """

    def _nrnpython_callback():
        status = 0.0
        try:
            if _pending_callback_exc is None:
                raw = _nrn_gargstr(1)
                code = raw.decode("utf-8") if isinstance(raw, bytes) else raw
                ns = sys.modules["__main__"].__dict__
                # Like NEURON's nrnpython_real (HocTopContextManager): the code
                # runs at HOC top level even when called from a template.
                _call_at_top_level(exec, (compile(code, "<string>", "exec"), ns))
                status = 1.0
        except BaseException as exc:
            _callback_failed(exc, _print_exception)
        finally:
            # hoc_ret before pushing the return slot (oc/code.cpp order); the
            # reverse leaves the pushed value as the return slot. Skipping
            # them crashes the process.
            _nrn_hoc_ret()
            _nrn_double_push(status)

    cb = _reg_hoc_func(b"nrnpython", _nrnpython_callback)
    _install_methods_slot(_METHODS_HOC_NRNPYTHON_OFFSET, cb)


if not NRN_RUNNING:  # else the launcher's nrnpython()
    _register_nrnpython_callback()


def _hoc_arg_to_python(i):
    """Argument i of the HOC call in progress as a Python value."""
    if _nrn_is_object_arg(i):
        obj = _nrn_objgetarg(i)[0]
        if obj and _nrn_class_name(obj) == b"PythonObject":
            return _unwrap_pythonobject(obj)
        if not obj:
            return None
        _nrn_object_ref(obj)  # the wrapper releases its own reference
        return _wrap_owned_object(obj)
    if _nrn_is_str_arg(i):
        return _nrn_gargstr(i).decode("utf-8")
    return _nrn_getarg(i)[0]


_ALLTOALL_NAMES = (
    "",
    "py_alltoall",
    "py_allgather",
    "py_gather",
    "py_broadcast",
    "py_scatter",
)


def _register_mpi_alltoall_type():
    """ParallelContext's py_alltoall family, for a single process.

    Core asserts methods.mpi_alltoall_type is set (ocbbs.cpp). With one rank
    NEURON's implementation (nrnpy_p2h.cpp py_alltoall_type) only repackages
    its argument; this does the same. Calls from Python do not get here:
    parallel.py handles them, on any number of ranks.
    type: 1 alltoall, 2 allgather, 3 gather, 4 broadcast, 5 scatter.
    """

    def _alltoall_type(size, type_):
        try:
            if PROVIDER_HOOKS:  # any rank count, through parallel.py
                from .parallel import _collective

                name = _ALLTOALL_NAMES[type_]
                result = _collective(
                    n.ParallelContext(), name, _hoc_arg_to_python(1), size
                )
                return _py_pyobj_to_hoc_cfunctype(result, take_ref=False)
            if type_ in (1, 5):
                source = _hoc_arg_to_python(1)
                # NEURON's hoc_execerror, which the call that ran this raises
                if not isinstance(source, list):
                    _stash_hoc_error("Argument must be a Python list", None)
                    return None
                if list.__len__(source) != 1:  # PyList_Size, as NEURON
                    which = "py_alltoall" if type_ == 1 else "py_scatter"
                    _stash_hoc_error(f"{which} list size must be nhost", None)
                    return None
                if type_ == 1:
                    return _nrn_objgetarg(1)[0]  # the argument itself, as NEURON
                result = source[0]
            else:
                value = _hoc_arg_to_python(1)
                result = value if type_ == 4 else [value]
            return _py_pyobj_to_hoc_cfunctype(result, take_ref=False)
        except BaseException as exc:
            if PROVIDER_HOOKS:
                from ._hooks import failed

                failed(exc, str(exc), raw=True)
            else:
                _stash_callback_exc(exc)
            return None

    _reg_methods_slot(
        _METHODS_MPI_ALLTOALL_TYPE_OFFSET,
        (ctypes.c_void_p, ctypes.c_int, ctypes.c_int),
        _alltoall_type,
    )


_register_mpi_alltoall_type()


def _praxis_failed(exc):
    """NEURON's praxis_efun on an Exception: print it, then a HOC error."""
    with contextlib.suppress(Exception):  # sys.stderr may be broken
        print(_callback_traceback(exc), file=sys.stderr)
    _stash_hoc_error_printed("Call of Python Callable failed in praxis_efun", exc)


def _register_praxis_efun():
    """h.fit_praxis with a Python callable as the function to minimize.

    Core asserts methods.praxis_efun is set (hocprax.cpp). NEURON's version
    (nrnpy_p2h.cpp) calls efun(vec) and raises a HOC error if it fails. A
    ctypes callback cannot raise into core, so the error is stashed, the
    evaluation returns 1e9 (NEURON's fallback value) and stoprun makes
    praxis return; the error is raised when fit_praxis returns. As NEURON's,
    a KeyboardInterrupt is printed and only scores the point 1e9.
    """

    def _praxis_efun_inner(callable_obj, vec_obj):
        if _pending_callback_exc is None:
            try:
                efun = _unwrap_pythonobject(callable_obj)
                _nrn_object_ref(vec_obj)  # the wrapper releases its own reference
                result = efun(_wrap_owned_object(vec_obj))
            except BaseException as exc:
                _callback_failed(exc, _praxis_failed, _print_exception)
                if not isinstance(exc, (Exception, SystemExit)):
                    return 1e9
            else:
                try:
                    return float(result)
                except Exception as exc:
                    _stash_callback_exc(exc)  # raised as is, as NEURON does
        # praxis returns as soon as it sees stoprun; a constant 1e9 alone
        # never converges. _raise_pending_callback_exc restores it.
        if _praxis_saved_stoprun[0] is None:
            _praxis_saved_stoprun[0] = _stoprun.value
        _stoprun.value = 1
        return 1e9

    def _praxis_efun(callable_obj, vec_obj):
        if _hoc_thisobject.value:
            return _call_at_top_level(_praxis_efun_inner, (callable_obj, vec_obj))
        global _MODEL_EPOCH
        _MODEL_EPOCH += 1
        if _nrn_kschan_symbol_changes() != KSCHAN_SEEN[0]:
            forget_stale_symbols()
        return _praxis_efun_inner(callable_obj, vec_obj)

    _reg_methods_slot(
        _METHODS_PRAXIS_EFUN_OFFSET,
        (ctypes.c_double, ctypes.c_void_p, ctypes.c_void_p),
        _praxis_efun,
    )


_register_praxis_efun()


def _register_opaque_obj2pyobj():
    """The PyObject* a PythonObject wraps, borrowed; NULL for anything else.

    BBSaveState uses it to key a Python cell's sections. NEURON's version
    (nrnpy_p2h.cpp) asserts the object is a PythonObject; a ctypes callback
    returns NULL instead, which core reports as a section not associated with
    a Python cell.
    """

    def _opaque_obj2pyobj(obj):
        try:
            if obj and _nrn_class_name(obj) == b"PythonObject":
                return id(_unwrap_pythonobject(obj))
        except BaseException:
            pass
        return None

    _reg_methods_slot(
        _METHODS_OPAQUE_OBJ2PYOBJ_OFFSET,
        (ctypes.c_void_p, ctypes.c_void_p),
        _opaque_obj2pyobj,
    )


_register_opaque_obj2pyobj()


def _register_call_func():
    """methods.call_func: call a PythonObject with `narg` values from the stack.

    HocCommand::func_call uses it, e.g. RangeVarPlot(python_callable, ...)
    for each point. As NEURON's (nrnpy_p2h.cpp func_call): with `*err` 0 on
    entry a failure is only reported through `*err` (the point does not
    exist); otherwise it is a HOC error ("func_call failed"), which a ctypes
    callback cannot raise: it is stashed and raised when the HOC call returns,
    and, as NEURON's error stops the call, the function is not called again
    until then.
    """
    from .api import (
        _decode_hoc_string,
        _nrn_double_ptr_pop,
        _nrn_int_pop,
        _nrn_stack_type,
        _nrn_str_pop0,
        _object_pop_safe,
        _owned_hoc_object_to_python,
    )

    def _pop_value():
        stack_type = _nrn_stack_type()
        if stack_type == 1:
            return _decode_hoc_string(_nrn_str_pop0())
        if stack_type == 2:
            pointer = _nrn_double_ptr_pop()
            return float(pointer[0]) if pointer else 0.0
        if stack_type in (4, 5):
            return _owned_hoc_object_to_python(_object_pop_safe())
        if stack_type == 6:
            return _nrn_int_pop()
        return _nrn_double_pop()

    def _failed(exc):
        _print_exception(exc)
        _stash_hoc_error("func_call failed", exc)

    def _call_func(func_obj, narg, perr):
        quiet = bool(perr) and perr[0] == 0
        try:
            args = [_pop_value() for _ in range(narg)]
            args.reverse()
            if _pending_callback_exc is not None:
                # After the stack pops: they keep the frame balanced.
                if perr:
                    perr[0] = 1
                return 0.0
            result = _unwrap_pythonobject(func_obj)(*args)
            # The float check first: isinstance with an ABC costs ~250 ns.
            real = result.__class__ is float or isinstance(result, numbers.Real)
            value = float(result) if real else 0.0
            if perr:
                perr[0] = 0
            return value
        except BaseException as exc:
            if perr:
                perr[0] = 1
            if not quiet:
                # NEURON's HOC error follows any failure here, a
                # KeyboardInterrupt too; only SystemExit is different.
                _callback_failed(exc, _failed, _failed)
            return 0.0

    _reg_methods_slot(
        _METHODS_CALL_FUNC_OFFSET,
        (ctypes.c_double, ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(ctypes.c_int)),
        _at_top_level(_call_func),
    )
    return _pop_value


_pop_callback_value = _register_call_func()


def _load_char_allocator():
    """operator new[] and delete[]: the core releases these buffers with delete[].

    nrniv.dll does not re-export them: MSVC's are malloc and free, MinGW's are
    in libstdc++. Without them only the features that need a buffer report an
    error.
    """
    # The core's own mangled operator new[]/delete[] (approach A-104). A public
    # core allocator would replace them; none is known.
    names = "_Znam", "_ZdaPv"
    try:
        if sys.platform != "win32":
            lib = libnrniv
        elif _windows_c_runtime(libnrniv._name) == "msvcrt":
            lib = ctypes.CDLL("libstdc++-6.dll")
        else:
            lib, names = _get_libc(), ("malloc", "free")
        new, delete = (getattr(lib, name) for name in names)
    except (AttributeError, OSError):
        return None, None
    new.restype = ctypes.c_void_p
    new.argtypes = [ctypes.c_size_t]
    delete.restype = None
    delete.argtypes = [ctypes.c_void_p]
    return new, delete


_new_chars, _delete_chars = _load_char_allocator()


def _gui_uses_item(target, key):
    """NEURON's (obj, key) GUI variable: an item of a sequence or mapping.

    A HOC object has __getitem__ too, but its names are attributes.
    """
    if isinstance(target, (Object, NEURON)) and isinstance(key, str):
        return False
    return hasattr(type(target), "__getitem__")


def _register_gui_methods():
    """The methods entries InterViews calls for Python actions and variables.

    Each mirrors its function in nrnpy_p2h.cpp. Where NEURON raises a HOC error
    the failure is stashed and raised when the HOC call returns, because a
    ctypes callback cannot raise one. An action run from the event loop has no
    such call, so its traceback is also printed here.
    """
    from . import api
    from .utils import _new_python_object

    if not api._cfunctype_methods_installed:
        return

    _pythonobject_payload_ptr = api._pythonobject_payload_ptr

    def payload(obj):
        return ctypes.cast(_pythonobject_payload_ptr(obj), ctypes.py_object).value

    def failed(message, exc):
        _print_exception(exc)
        _stash_hoc_error(message, exc)

    def action_failed(message, exc):
        _callback_failed(exc, lambda exc: failed(message, exc))

    def call_action(obj):
        action = payload(obj)
        if isinstance(action, tuple):  # (callable, args), as hoccommand_exec
            args = action[1] if isinstance(action[1], tuple) else (action[1],)
            return action[0](*args)
        return action()

    def gui_get(obj):
        target, key = payload(obj)
        return target[key] if _gui_uses_item(target, key) else getattr(target, key)

    def callable_with_args(obj, narg):
        try:
            args = [_pop_callback_value() for _ in range(narg)]
            args.reverse()
            return _new_python_object((payload(obj), tuple(args)))
        except BaseException as exc:
            failed("callable_with_args failed", exc)
            return None

    def call_python_with_section(obj, sec_ptr):
        try:
            payload(obj)(_section_for(sec_ptr))
        except BaseException as exc:
            action_failed("Call of Python Callable failed", exc)

    def cmdtool(obj, event, x, y, key):
        try:
            payload(obj)(event, x, y, key)
        except BaseException as exc:
            action_failed("Python Callback failed", exc)

    def guigetstr(obj, chars):
        try:
            target, name = payload(obj)
            text = getattr(target, name).encode("ascii")
            if chars[0] and ctypes.string_at(chars[0]) == text:
                return 0
            fresh = _new_chars(len(text) + 1)
            ctypes.memmove(fresh, text + b"\0", len(text) + 1)
            if chars[0]:
                _delete_chars(chars[0])
            chars[0] = fresh
            return 1
        except BaseException as exc:
            failed("Python GUI get str failed", exc)
            if not chars[0] and _new_chars:  # the HocVarLabel constructor reads it
                chars[0] = _new_chars(1)
                ctypes.memset(chars[0], 0, 1)
            return 0

    def guigetval(obj):
        try:
            value = gui_get(obj)
            if isinstance(value, (str, bytes)):  # float() would parse them
                raise TypeError(f"must be real number, not {type(value).__name__}")
            return float(value)
        except BaseException as exc:
            failed("Python GUI get failed", exc)
            return 0.0

    def guisetval(obj, value):
        try:
            target, key = payload(obj)
            if _gui_uses_item(target, key):
                target[key] = value
            else:
                setattr(target, key, value)
        except BaseException as exc:
            failed("Python GUI set failed", exc)

    def hoccommand_exec_strret(obj, buffer, size):
        try:
            text = str(call_action(obj)).encode("ascii", "replace")[: size - 1]
            ctypes.memmove(buffer, text + b"\0", len(text) + 1)
            return 1
        except BaseException as exc:
            action_failed("Python Callback failed", exc)
            return 0

    void_p = ctypes.c_void_p
    double = ctypes.c_double
    int_ = ctypes.c_int
    chars_p = ctypes.POINTER(void_p)
    for offset, signature, function in (
        (
            api._METHODS_CALLABLE_WITH_ARGS_OFFSET,
            (void_p, void_p, int_),
            callable_with_args,
        ),
        (
            api._METHODS_CALL_PYTHON_WITH_SECTION_OFFSET,
            (None, void_p, void_p),
            call_python_with_section,
        ),
        (
            api._METHODS_CMDTOOL_OFFSET,
            (None, void_p, int_, double, double, int_),
            cmdtool,
        ),
        (api._METHODS_GUIGETSTR_OFFSET, (int_, void_p, chars_p), guigetstr),
        (api._METHODS_GUIGETVAL_OFFSET, (double, void_p), guigetval),
        (api._METHODS_GUISETVAL_OFFSET, (None, void_p, double), guisetval),
        (
            api._METHODS_HOCCOMMAND_EXEC_STRRET_OFFSET,
            (int_, void_p, void_p, int_),
            hoccommand_exec_strret,
        ),
    ):
        _reg_methods_slot(offset, signature, _at_top_level(function))


_register_gui_methods()


def _exit_registrar():
    """A function that adds a C function to the process's exit handlers, or None."""
    try:
        # Windows has no global handle
        libc = _get_libc() if sys.platform == "win32" else ctypes.CDLL(None)
    except OSError:
        return None
    for name, register in (
        (
            "__cxa_atexit",
            lambda f, fn: f(fn, None, None),
        ),  # glibc does not export atexit
        ("atexit", lambda f, fn: f(fn)),
        ("_crt_atexit", lambda f, fn: f(fn)),  # the Universal CRT's
    ):
        function = getattr(libc, name, None)
        if function is not None:
            function.restype = ctypes.c_int
            function.argtypes = [ctypes.c_void_p] * (3 if name == "__cxa_atexit" else 1)
            return lambda fn: register(function, fn)
    return None


def _register_python_finalize():
    """h.quit() finalizes Python when Python launched NEURON, as inithoc.cpp does.

    hoc_quit calls this pointer after NEURON's own shutdown and then exit(). A
    ctypes callback cannot finalize Python, which it must return to, so on the
    main thread it makes Py_Finalize an exit handler: exit() runs it with the
    GIL held (libnrniv is a PyDLL) and never returns. As NEURON, another thread
    does not finalize: Python would wait for that thread. NEURON's Python module
    sets this pointer first if it is loaded.
    """
    import threading

    from . import api

    try:
        slot = in_dll(ctypes.c_void_p, libnrniv, "p_nrnpython_finalize")
    except ValueError:
        return
    register = _exit_registrar()
    if register is None or slot.value:
        return
    # Set under nrniv -python, where hoc_final_exit has already finalized Python
    # and a callback here could not run. The methods table is a mangled global
    # read at byte offsets (approach A-62); a named hook registry (approach A-63,
    # planned) would replace both.
    methods = in_dll(ctypes.c_void_p, libnrniv, "_ZN6neuron6python7methodsE")
    interpreter_start = ctypes.c_void_p.from_address(
        ctypes.addressof(methods) + api._METHODS_INTERPRETER_START_OFFSET
    )
    if interpreter_start.value:
        return

    @ctypes.CFUNCTYPE(None)
    def finalize_at_exit():
        if threading.current_thread() is threading.main_thread():
            register(ctypes.cast(ctypes.pythonapi.Py_Finalize, ctypes.c_void_p).value)

    api._CFUNCTYPE_KEEPALIVE.append(finalize_at_exit)
    slot.value = ctypes.cast(finalize_at_exit, ctypes.c_void_p).value


_register_python_finalize()


_savestate_callbacks = []  # the core keeps only raw pointers


def set_savestate_callbacks(store, restore, replace=False):
    """Register the Python state SaveState keeps, for packages such as neuron.rxd.

    ``store()`` returns a bytes-like object and ``restore(bytearray)`` receives
    it back. As nrnpy_store_savestate_ and nrnpy_restore_savestate_ in
    nrnpy_hoc.cpp, except that a failure is raised when the SaveState call
    returns, not from inside it. Returns False, changing nothing, if NEURON's
    Python module already registered its own, unless ``replace`` is true.
    """
    store_slot = in_dll(ctypes.c_void_p, libnrniv, "nrnpy_store_savestate")
    restore_slot = in_dll(ctypes.c_void_p, libnrniv, "nrnpy_restore_savestate")
    if not replace and (store_slot.value or restore_slot.value):
        return False

    @ctypes.CFUNCTYPE(
        None,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_uint64),
    )
    @_at_top_level
    def store_state(data, size):
        try:
            state = bytes(store())
            fresh = _new_chars(len(state))
        except BaseException as exc:
            size[0] = 0
            _stash_hoc_error("SaveState: Data store failure.", exc)
            return
        ctypes.memmove(fresh, state, len(state))
        if data[0]:
            _delete_chars(data[0])
        data[0] = fresh
        size[0] = len(state)

    @ctypes.CFUNCTYPE(None, ctypes.c_int64, ctypes.c_void_p)
    @_at_top_level
    def restore_state(size, data):
        try:
            restore(bytearray(ctypes.string_at(data, size)))
        except BaseException as exc:
            _stash_hoc_error("SaveState: Data restore failure.", exc)

    _savestate_callbacks.append((store_state, restore_state))
    store_slot.value = ctypes.cast(store_state, ctypes.c_void_p).value
    restore_slot.value = ctypes.cast(restore_state, ctypes.c_void_p).value
    return True


def _apply_result(result, x):
    """nrnpy_call_func_ on a result that is not a float: PyNumber_Check, then
    PyFloat_AsDouble. A failure is stashed and the element left as it was."""
    kind = type(result)
    if not (
        kind is int
        or kind is bool
        or isinstance(result, complex)
        or any(hasattr(kind, a) for a in ("__float__", "__int__", "__index__"))
    ):
        _stash_hoc_error_printed("Expected a numeric result from Python function", None)
        return x
    try:
        return float(result)
    except BaseException as exc:  # an int too large, or a __float__ that raises
        _stash_hoc_error_printed("Failed to convert result to float", exc)
        return x


def _register_vector_apply_callable():
    """Vector.apply(python_callable): core calls nrnpy_call_func per element.

    The Python module sets that exported pointer (nrnpy_hoc.cpp); without it
    apply rejects a callable. NEURON's version raises a HOC error when the
    call fails. A callback cannot, so the first error is stashed, the
    remaining elements are left unchanged without calling Python again, and
    the error is raised when apply returns: an Exception itself, anything else
    (KeyboardInterrupt, SystemExit) as NEURON's HOC error. A pointer someone
    else set is left alone.
    """
    try:
        slot = in_dll(ctypes.c_void_p, libnrniv, "nrnpy_call_func")
    except ValueError:
        return
    if slot.value:
        return

    def _call_func(func_obj, x, _cache=_LAST_CB_CACHE):
        if _pending_callback_exc is not None:
            return x
        try:
            if func_obj and func_obj == _cache[0]:
                func = _cache[1]
            else:
                func = _unwrap_pythonobject(func_obj)
            # At the top level, as NEURON's h.<name> looks names up. Checked
            # here because this runs per element: an unconditional
            # _call_at_top_level costs apply ~2%.
            if _hoc_thisobject.value:
                result = _call_at_top_level(func, (x,))
            else:
                # Not _bump_model_epoch's symbol check (gap-94): the loop runs no
                # HOC between elements, and an h() the callback makes bumps.
                global _MODEL_EPOCH  # _bump_model_epoch's body, a call per element
                _MODEL_EPOCH += 1  # a callback entry: see api._call_at_top_level
                result = func(x)
                if result.__class__ is float:  # the usual result
                    return result
            return _apply_result(result, x)
        except BaseException as exc:
            # nrnpy_call_func_ clears the error: nothing is printed.
            if PROVIDER_HOOKS:
                from ._hooks import failed_as_error

                failed_as_error("Python function call raised exception")
            else:
                _stash_hoc_error_printed("Python function call raised exception", exc)
            return x

    global _mn_call_func_cb
    _mn_call_func_cb = ctypes.CFUNCTYPE(
        ctypes.c_double, ctypes.c_void_p, ctypes.c_double
    )(_call_func)
    slot.value = ctypes.cast(_mn_call_func_cb, ctypes.c_void_p).value


_register_vector_apply_callable()

_coreneuron.register(libnrniv)
_rvp_hook.register(libnrniv)


def _register_pc_pyjob():
    """``_mn_pyjob(payload)``: the HOC function a Python callable job runs as.

    See myneuron/parallel.py. A failing job stashes its error, which is raised
    when the pc.working() call that ran it returns.
    """

    def _pyjob():
        from .parallel import run_job

        _bump_model_epoch()  # a callback entry: see api._call_at_top_level
        try:
            token = run_job(_nrn_gargstr(1).decode("ascii"))
        except BaseException as exc:
            _stash_callback_exc(exc)
            token = 0.0
        _nrn_hoc_ret()
        _nrn_double_push(token)

    _reg_hoc_func(b"_mn_pyjob", _pyjob)


_register_pc_pyjob()


# Names of the per-name HOC helpers already defined for top-level objrefs
# (array element reads and writes, scalar writes), so each is defined once.
_OBJECTVAR_TRAMPOLINES = set()


def _read_hoc_objectvar(neuron_singleton, name):
    """Return the Object bound to the top-level objref ``name``, or None if nil.

    A scalar objref is read with nrn_symbol_object_get, as NEURON reads it, so
    no HOC statement runs: hoc_ac_, which HOC code uses as a scratch variable,
    keeps its value. HOC is switched to its top level for the lookup, so a call
    made while a template method runs finds the top-level objref and not a
    template member with the same name.
    """
    return _call_at_top_level(_read_top_level_objectvar, (neuron_singleton, name))


def _read_top_level_objectvar(neuron_singleton, name):
    sym = _nrn_symbol(name.encode("utf-8"))
    if not sym:
        raise AttributeError(f"objref '{name}' not found.")
    if _nrn_symbol_is_array(sym):
        # `objref g[N]`: subscriptable proxy like real NEURON's HocObject
        # array (g[i], len(), iteration); nil elements read as None.
        return _ObjrefArray(
            neuron_singleton,
            name,
            symbol_array_dims(sym),
        )
    obj = _nrn_symbol_object_get(sym)
    if not obj:
        return None  # a nil objref, as `h.x is None` in NEURON
    _nrn_object_ref(obj)  # borrowed; the wrapper releases its own reference
    return _wrap_owned_object(obj)


def _objref_trampolines(n, name, ndim):
    """Per-name, per-rank HOC helpers to read, test and write ``name[i]...``."""
    subs = "".join(f"[${k + 1}]" for k in range(ndim))
    write_subs = "".join(f"[${k + 2}]" for k in range(ndim))
    grab = f"_mn_objgrabidx{ndim}_{name}"
    ident = f"_mn_objididx{ndim}_{name}"
    put = f"_mn_setobjidx{ndim}_{name}"
    nil = f"_mn_setobjidxnil{ndim}_{name}"
    if grab not in _OBJECTVAR_TRAMPOLINES:
        n("objref _mn_nilref")  # a persistent nil objref
        n(f"obfunc {grab}() {{ return {name}{subs} }}")
        n(f"func {ident}() {{ return object_id({name}{subs}) }}")
        n(f"proc {put}() {{ {name}{write_subs} = $o1 }}")
        n(f"proc {nil}() {{ {name}{subs} = _mn_nilref }}")
        _OBJECTVAR_TRAMPOLINES.add(grab)
        n._top_level = list_functions()
    return grab, ident, put, nil


class _ObjrefArray:
    """Subscriptable proxy for a top-level HOC ``objref name[N]...`` array.

    Mirrors NEURON's array HocObject: ``n.name[i]``, ``n.name[i][j]`` for more
    dimensions, ``len()`` and iteration. Nil elements read as None. Elements
    take HOC objects, None, or any Python value (stored as a PythonObject and
    read back as the value); a row of a multi-dimensional array is not
    assignable.
    """

    __slots__ = ("_n", "_name", "_dims", "_prefix")

    __reduce_ex__ = refuse_pickle

    def __init__(self, neuron_singleton, name, dims, prefix=()):
        self._n = neuron_singleton
        self._name = name
        self._dims = tuple(dims)
        self._prefix = tuple(prefix)

    def _check_shape(self):
        # The name can be redeclared (`objref po` after `objref po[3]`); NEURON
        # then rejects the old array object.
        sym = _top_level_symbol(self._name.encode("utf-8"))
        if not sym or not _nrn_symbol_is_array(sym):
            raise TypeError(f"'{self._name}' is no longer an array")
        dims = symbol_array_dims(sym)
        if dims != self._dims:
            raise TypeError(f"'{self._name}' was redeclared with dimensions {dims}")

    def _index(self, idx):
        self._check_shape()
        size = self._dims[len(self._prefix)]
        i = _array_index(idx, size, "objref array indices must be integers, not {}")
        if i is None:
            raise IndexError(f"index {idx} out of range [0, {size}) for {self._name}")
        return i

    def _is_row(self):
        return len(self._prefix) + 1 < len(self._dims)

    def __getitem__(self, idx):
        if isinstance(idx, slice):
            return [self[i] for i in range(*idx.indices(len(self)))]
        idx = self._index(idx)
        indices = self._prefix + (idx,)
        if self._is_row():
            return _ObjrefArray(self._n, self._name, self._dims, indices)
        grab, ident, _, _ = _objref_trampolines(self._n, self._name, len(self._dims))
        if getattr(self._n, ident)(*indices) == 0.0:
            return None
        return getattr(self._n, grab)(*indices)

    def __setitem__(self, idx, value):
        idx = self._index(idx)
        if self._is_row():
            raise TypeError(
                f"'{self._name}' has {len(self._dims)} dimensions; assign an element"
            )

        indices = self._prefix + (idx,)
        _, _, put, nil = _objref_trampolines(self._n, self._name, len(self._dims))
        if value is None or isinstance(value, NrnRef):  # see __setattr__
            getattr(self._n, nil)(*indices)
            return
        if not isinstance(value, Object):
            value = _PythonObjectArg(value)
        getattr(self._n, put)(value, *indices)

    def __len__(self):
        self._check_shape()
        return self._dims[len(self._prefix)]

    def __bool__(self):
        self._check_shape()
        return True

    def __iter__(self):
        for i in range(len(self)):
            yield self[i]


class _DoubleArray:
    """Subscriptable proxy for a top-level HOC ``double name[N]...`` array.

    Mirrors NEURON's array HocObject: ``n.a[i]``, ``n.a[i][j]`` for more
    dimensions, ``len()`` and iteration; a row of a multi-dimensional array
    is not assignable. With ``ref`` it is ``n._ref_a``, whose elements are
    pointers (NrnDoubleArrayElementRef). Elements are read and written in the
    array's row-major storage through nrn_symbol_dataptr.
    """

    __slots__ = ("_name", "_dims", "_prefix", "_ref")

    __reduce_ex__ = refuse_pickle

    def __init__(self, name, dims, prefix=(), ref=False):
        self._name = name
        self._dims = tuple(dims)
        self._prefix = tuple(prefix)
        self._ref = ref

    def _key(self):
        return (self._name, self._prefix, self._ref)

    def __eq__(self, other):
        """NEURON's: the same array and row, not the values (gap-115)."""
        if not isinstance(other, _DoubleArray):
            return NotImplemented
        return self._key() == other._key()

    def __hash__(self):
        return hash(self._key())

    def _index(self, idx):
        size = self._dims[len(self._prefix)]
        i = _array_index(idx, size, "indices must be integers, not {}")
        if i is None:
            raise IndexError(self._name)
        return i

    def _is_row(self):
        return len(self._prefix) + 1 < len(self._dims)

    def __getitem__(self, idx):
        if isinstance(idx, slice):
            return [self[i] for i in range(*idx.indices(len(self)))]
        indices = self._prefix + (self._index(idx),)
        if self._is_row():
            return _DoubleArray(self._name, self._dims, indices, self._ref)
        flat = _flat_index(indices, self._dims)
        if self._ref:
            return NrnDoubleArrayElementRef(self._name, self._dims, flat)
        return _double_array_data(self._name, self._dims)[flat]

    def __setitem__(self, idx, value):
        indices = self._prefix + (self._index(idx),)
        if self._is_row():
            raise TypeError("Wrong number of subscripts")
        if self._ref:
            self[idx][0] = value
            return
        _double_array_data(self._name, self._dims)[
            _flat_index(indices, self._dims)
        ] = _as_double(value)

    def __len__(self):
        return self._dims[len(self._prefix)]

    def __iter__(self):
        for i in range(len(self)):
            yield self[i]

    def __repr__(self):
        if self._ref:
            return f"<incomplete pointer to hoc array {self._name}>"
        return self._name + "".join(f"[{i}]" for i in self._prefix) + "[?]"


def _double_array(name, ref=False):
    """A _DoubleArray for top-level VAR ``name``, or None if it is a scalar."""
    sym = _top_level_symbol(name.encode("utf-8"))
    if not sym or not _nrn_symbol_is_array(sym):
        return None
    return _DoubleArray(name, symbol_array_dims(sym), ref=ref)


# Delimit the captured strdef value in HOC `print` output. Assumed not to
# collide with any plausible model output.
_STR_BEGIN = "\x01_mn_str_begin_\x01"
_STR_END = "\x01_mn_str_end_\x01"
_DISTANCE_MISSING = builtins.object()


def _distance_location(arg):
    """A distance() location as NEURON's o2loc2 reads it (nrnpy_nrn.cpp).

    An object with a ``segment`` (an rxd node), or a one-element list of one
    (an rxd NodeList), gives that Segment. Anything else is passed on, for
    HOC's distance to accept or reject in NEURON's order.
    """
    if arg is _DISTANCE_MISSING or isinstance(arg, (numbers.Number, Segment)):
        return arg
    item = arg[0] if isinstance(arg, list) and len(arg) == 1 else arg
    segment = getattr(item, "segment", None)
    return segment if isinstance(segment, Segment) else arg


def _capture_hoc_string(action):
    """Run *action* while capturing one sentinel-delimited HOC string."""
    captured = []

    def sink(stream, msg):
        captured.append(msg)

    # The sink is the process's: another thread's HOC output or capture while
    # it is installed would land here or take this one (gap-72).
    with HOC_LOCK:
        install_stdout_redirect(sink=sink)
        try:
            action()
        finally:
            install_stdout_redirect()  # restore default sink

    text = "".join(captured)
    try:
        # The value sits exactly between the sentinels: HOC's `print a, b, c`
        # inserts no separator and the newline follows the END sentinel. Do NOT
        # .strip(): it would remove the value's own leading/trailing whitespace.
        return text.split(_STR_BEGIN, 1)[1].rsplit(_STR_END, 1)[0]
    except IndexError:
        return ""


# Model-mutation epoch. Bumped on raw HOC commands (`n(cmd)`), top-level and
# object FuncWrapper dispatch, and direct C mutation paths such as
# `Section.insert()`. Python-side invalidation only clears the wrapper that made
# a change, but HOC-side changes and alias wrappers of the same native Section
# need a shared signal. The Section inserted-mech cache, Mechanism validity and
# the allsec pointer cache compare this epoch and rebuild when it moves.
# structure_change_cnt is not sufficient: it does not bump on insert, and some
# interior deletes evade the cheap head-link check. Over-invalidation (a
# harmless `n("print x")` also bumps) is intentional; classify commands only if
# it ever matters.
_MODEL_EPOCH = 0


def _model_epoch():
    return _MODEL_EPOCH


def _bump_model_epoch():
    global _MODEL_EPOCH
    _MODEL_EPOCH += 1
    # gap-94: a KSChan made since import can rename or free the symbols the
    # by-name caches keep. Checked here, once per HOC call, not per access.
    if _nrn_kschan_symbol_changes() != KSCHAN_SEEN[0]:
        forget_stale_symbols()
    if _N_MEMB_FUNC.value != NAMES_SEEN[0]:  # gap-66
        expose_mechanism_names()


def _allsec_head_links():
    """Cheap freshness probe for the C section_list.

    Returns the (next, prev) pointers of the list sentinel from
    ``nrn_allsec()`` plus the ``element`` pointer of the nodes they point to.
    ``hoc_Item`` layout on 64-bit: element @0, next @8, prev @16, itemtype @24
    (nrn/src/oc/hoclist.h:34). An append or remove at either end changes
    ``next`` or ``prev``.

    The element pointers are needed because NEURON's hoc_Item allocator reuses
    freed nodes from a pool, so one hoc_Item address can wrap a different
    Section*. Two extra ``from_address`` reads (~200 ns total) make the
    fingerprint alias-resistant and still cheap enough for every ``allsec()``.

    Limit: it does not cover the whole list. Deleting or reordering strictly
    interior sections may go unnoticed until ``finitialize`` (or anything that
    bumps ``structure_change_cnt``).
    """
    head = _nrn_allsec()
    addr = ctypes.cast(head, ctypes.c_void_p).value or 0
    if not addr:
        return (0, 0, 0, 0)
    nxt = ctypes.c_void_p.from_address(addr + 8).value or 0
    prv = ctypes.c_void_p.from_address(addr + 16).value or 0
    # Empty list: sentinel.next == sentinel itself; no element to read.
    nxt_elem = (
        ctypes.c_void_p.from_address(nxt).value or 0 if nxt and nxt != addr else 0
    )
    prv_elem = (
        ctypes.c_void_p.from_address(prv).value or 0 if prv and prv != addr else 0
    )
    return (nxt, prv, nxt_elem, prv_elem)


def _kept_wrappers(old_ptrs, old_wrappers, ptrs):
    """allsec()'s wrapper list for the gathered *ptrs*: the wrappers made for
    the last gather (*old_ptrs*, *old_wrappers*), for the sections still in
    the model, and None for the rest.

    A wrapper holds its section (Section._from_ptr), so a pointer in both
    gathers is still that section. A cold allsec() then makes and references
    only new sections' wrappers. On 300 HOC sections (2026-11-19), a cold
    allsec() took about 150 ns per section with this, 940 re-making every
    wrapper and 620 before wrappers held their section.
    """
    # any() is a None test: a wrapper is a plain Section, which defines no
    # __bool__ or __len__. A list of Python sections only has no wrappers.
    if not old_wrappers or not any(old_wrappers):
        return [None] * len(ptrs)
    # Most regathers find the same sections (the epoch moved, nothing else).
    if old_ptrs == ptrs:
        return old_wrappers
    return list(map(dict(zip(old_ptrs, old_wrappers)).get, ptrs))


def hclass(cls):
    """Return *cls* unchanged (source-level parity shim).

    Real NEURON needs ``class Sub(neuron.hclass(h.IClamp))`` because
    ``h.IClamp`` is a HocObject proxy, not a class. In myneuron ``n.IClamp`` is
    the dynamic class itself (``_HocClassMeta`` in object.py), so this shim
    only lets the same code run under both:

        # works in both real NEURON and myneuron
        class MyCell(n.hclass(n.IClamp)):
            pass
    """
    return cls


class _AllSecIterator:
    """What n.allsec() returns: an iterator with a __len__ that raises, as
    NEURON's "hoc all section iterator". rxd.Region(n.allsec()) relies on
    hasattr(secs, "__len__") to take it as a collection of sections.

    As NEURON's, each iteration starts over: rxd.Region iterates it once to
    check the sections and again to build its SectionList."""

    __slots__ = ("_items", "_source")

    __reduce_ex__ = refuse_pickle

    def __init__(self, source):
        self._source = source
        self._items = source()

    def __iter__(self):
        return self._source()  # a fresh generator: no per-item overhead

    def __next__(self):
        return next(self._items)

    def __len__(self):
        raise TypeError("hoc all section iterator() has no len()")

    def __bool__(self):
        return True  # as NEURON's; truth would otherwise call __len__

    def __repr__(self):
        return "<all section iterator next>"  # NEURON's repr


# This interface's own HOC names (trampolines, probe template), not for dir().
_HIDDEN = (
    "_mn_capture_cas",
    "_mn_pyjob",
    "_mn_type_probe_",
    "_MNTypeProbe",
    "_MnNil",
    "_mn_nilref",
    "_mn_setobj_",
    "_mn_objgrabidx",
    "_mn_objididx",
    "_mn_setobjidx",
    "_mn_rv_",
    "_mn_steer_",
    "_mn_ptr_",
    "_mn_alias",
    "_mn_insert_",
    "_mn_set_nseg",
    "_mn_ret_",
)


def _top_level_getattribute(self, name):
    """``h.__getattribute__(name)`` and ``type(h).__getattribute__(h, name)``.

    NEURON's HocObject answers HOC names in its C getattro, so the explicit
    call finds them (ModelDB 182129 calls ``neuron.h.__getattribute__(name)``).
    Here those names live in ``__getattr__``, which an explicit call skips.
    The call is reached without touching ordinary ``h.X`` access: the instance
    carries it in its own ``__dict__`` and ``_TopLevelMeta`` answers the type
    form, so the type's MRO has no ``__getattribute__`` entry (gap-66).
    """
    if not isinstance(name, str):
        raise TypeError(
            "attribute name must be a string (Note: <class 'TypeError'>: "
            "Neither Unicode or PyBytes)"
        )
    return getattr(self, name)


# Read through class properties (see _STATIC_GLOBALS), but values of the
# instance: the class itself has no such attribute, as in NEURON.
_STATIC_GLOBAL_NAMES = frozenset(("t", "dt", "celsius", "secondorder", "stoprun"))


class _TopLevelMeta(_Singleton):
    def __getattribute__(cls, name):
        if name == "__getattribute__":
            return _top_level_getattribute
        if name in _STATIC_GLOBAL_NAMES:
            raise AttributeError(
                f"type object {cls.__name__!r} has no attribute {name!r}"
            )
        return super().__getattribute__(name)


def _no_delete(self, name):
    raise AttributeError(f"{type(self).__name__!r} object has no attribute {name!r}")


def _top_level_function(name, _type):
    """What ``n.<name>(...)`` runs for the HOC function *name* of type code
    *_type* (one of NEURON._function_types). What depends only on the two is
    decided here, once, not in each call."""
    is_bltin = _type == TYPES.BLTIN
    # Any call may change model structure (delete_section, insert, user procs,
    # HOC an event runs inside fadvance, which no Python entry sees), so it
    # bumps the epoch as NEURON.__call__ does. This also catches a warm
    # allsec() after n.delete_section(sec=s), which may not move the head-link
    # fingerprint. Not a math built-in or a call in utils.READ_ONLY_FUNCTIONS.
    bumps = not is_bltin and name not in READ_ONLY_FUNCTIONS
    # A failed math built-in has popped its argument, except on a core that
    # reads it in place (nrn 6f7f23beb), which PROVIDER_HOOKS marks: it keeps
    # it for _pop_args.
    bltin_pops = is_bltin and not PROVIDER_HOOKS
    # A PROCEDURE's result is the sentinel 0.0 hoc_procret pushes
    # (oc/code.cpp:1540, "will be popped immediately"). The HOC parser pops it
    # for statements; API-level calls must pop it here. Otherwise every
    # continuerun/run/step/advance leaks a slot and the 1000-deep operand stack
    # (hoc_nstack, oc/code.cpp:422) overflows after ~1000 calls. Covered by
    # tests/stress/. Legacy returns the popped 0.0.
    pops_double = _type not in (TYPES.STRINGFUNC, TYPES.OBJECTFUNC, TYPES.OBFUNCTION)
    converted = TEMPLATE_CONVERTERS.get(name)
    # execute1 returns 0 when its statement fails. Catching at any depth through
    # nrn_function_call_nothrow was tried and abandoned (approach A-19): it turns
    # off the MPI abort for the call. A public catch-at-any-depth call replaces it.
    catches = name == "execute1"
    # The symbol each call would look up, looked up once: at the top level the
    # answer never changes. Core never frees a function's symbol in the
    # top-level or built-in table (hoc_free_list runs on parser, template and
    # private tables only; KSChan frees range variables), a redefined proc or
    # func keeps its symbol (hoc_define, oc/code.cpp), and a name is in the
    # top-level table once, before the built-ins (hoc_lookup, oc/symbol.cpp;
    # nrn_register_function appends a second one). A template may have a
    # member of the name (even `proc fadvance()`), but the Python HOC runs
    # from a template's method runs at the top level too
    # (api._call_at_top_level).
    symbol = _top_level_symbol(name.encode("utf-8"))
    # A call with no arguments and no sec= of a function with a double result:
    # nothing to check, push or roll back, so the path below is cut to that.
    bare = pops_double and not is_bltin and not catches
    # HOC can define its own procs and funcs again as another kind, and a held
    # n.<name> then has to pop another kind of result: a wrong pop aborts. The
    # kind is read right before the call, after any Python an argument runs.
    redefinable = _type in (TYPES.FUNCTION, TYPES.PROCEDURE, TYPES.OBFUNCTION)
    objects = (TYPES.OBJECTFUNC, TYPES.OBFUNCTION)

    def nrn_func(*args, sec=_NO_SEC, **kwargs):
        if (
            bare
            and not args
            and sec is _NO_SEC
            and not kwargs
            and not (redefinable and _nrn_symbol_type(symbol) == TYPES.OBFUNCTION)
        ):
            with HOC_LOCK:
                depth = _HOC_DEPTH[0]  # as below
                try:
                    _HOC_DEPTH[0] = depth + 1
                    err, err_ptr = _ERR_BUFS[depth + 1]
                    err[0] = b"\x01"  # the call clears it
                    try:
                        ret = _nrn_function_call(
                            symbol, _C_INT_0, err_ptr, _ERR_BUF_SIZE_C
                        )
                        if bumps:
                            _bump_model_epoch()
                        if ret:
                            failed, err = err, None  # no result
                            _check_nrn_error(ret, failed)
                        err = None
                        result = _nrn_double_pop()
                        if (
                            _pending_callback_exc is not None
                            or _praxis_saved_stoprun[0] is not None
                        ):
                            _raise_pending_callback_exc()
                        return result
                    except BaseException:
                        _drop_return_slot(err, _nrn_double_pop)
                        raise
                finally:
                    _HOC_DEPTH[0] = depth
                    if _AFTER_HOC and not depth:  # gap-107
                        _run_after_hoc()
        if kwargs:
            raise RuntimeError("invalid keyword argument")  # checked first, as NEURON
        if sec is _NO_SEC:
            sec = None
        elif sec is None:
            raise TypeError("sec is not a Section")
        # hoc_locked, inline: its frame cost ~0.2 us a call.
        with HOC_LOCK:
            # Set inside the try and restored from a local: an exception a
            # trace function raises at the try line (pdb's quit) leaks nothing.
            depth = _HOC_DEPTH[0]
            try:
                _HOC_DEPTH[0] = depth + 1
                if is_bltin:
                    if len(args) != 1:
                        raise RuntimeError(
                            "hocobj_call error: hoc_execerror: must be one "
                            f"argument for {name}"
                        )
                    # Only a number is sure to be off the stack when a BLTIN
                    # raises; see the rollback below.
                    arg = args[0]
                    if not isinstance(arg, (int, float)) and not _is_hoc_number(arg):
                        raise RuntimeError(
                            f"hocobj_call error: hoc_execerror: {name} takes "
                            f"a number, not {type(arg).__name__}"
                        )
                if sec is not None:
                    for arg in args:  # a loop: a generator costs ~0.4 us
                        if isinstance(arg, Segment):
                            raise ValueError(
                                "Cannot specify both 'sec' and a Segment argument."
                            )
                    # Liveness check before any push; see utils._push_args.
                    _check_sec_kwarg(sec)
                err, err_ptr = _ERR_BUFS[depth + 1]
                # Recorded before each push; see object._construct_hoc_object.
                pushed = [0]
                pushed_sec = None
                narg = len(args)
                kind = _type
                err[0] = b"\x01"  # the call clears it
                try:
                    if args:
                        temp_strs, seg_sec = _utils._push_args(args, pushed)
                        if sec is None:
                            sec = seg_sec
                    if sec is not None:
                        pushed_sec = [sec._sec]
                        _nrn_section_push(pushed_sec[0])
                    if bltin_pops:
                        # It pops its argument even when it fails. Nothing that
                        # can take an interrupt (a C call) comes after this.
                        pushed[0] = 0
                    if redefinable:
                        kind = _nrn_symbol_type(symbol)
                    ret = _nrn_function_call(
                        symbol,
                        _C_INTS[narg] if narg < 16 else narg,
                        err_ptr,
                        _ERR_BUF_SIZE_C,
                    )
                    if bumps:
                        _bump_model_epoch()
                    if converted is not None and narg > converted:
                        forget_class(str(args[converted]))
                    if ret:
                        if not bltin_pops:
                            # Nothrow restores the stack to after the arg push;
                            # release those slots (gap-56). A BLTIN that pops
                            # its argument (released cores) leaves nothing.
                            _utils._pop_args(pushed)
                        failed, err = err, None  # no result
                        _check_nrn_error(ret, failed)
                    # Each branch marks the result popped right before its raw
                    # pop: on Python 3.10 a taken jump can take an interrupt,
                    # and a Python pop wrapper's entry can too (gap-84).
                    if kind in objects:
                        # OBJECTFUNC (296) = C built-in obfunc, OBFUNCTION
                        # (284) = HOC `obfunc`: the result is on the object stack.
                        err = None
                        result = _wrap_owned_object(_nrn_object_pop())
                    elif kind == TYPES.STRINGFUNC:
                        err = None
                        result = _decode_hoc_string(_nrn_str_pop0())
                    else:  # a PROCEDURE's sentinel too; see above
                        err = None
                        result = _nrn_double_pop()
                    # After the pop above; see _raise_pending_callback_exc.
                    if catches and _drop_caught_callback_exc():
                        # Failed, also where the core ran the statement on
                        # (a callback a released core does not stop at).
                        result = 0.0
                    if (
                        _pending_callback_exc is not None
                        or _praxis_saved_stoprun[0] is not None
                    ):
                        _raise_pending_callback_exc()
                    return result
                except BaseException:
                    _drop_return_slot(err, _return_slot_pop(kind), pushed)
                    raise
                finally:
                    if pushed_sec:
                        try:
                            _pop_pushed_section(pushed_sec)
                        finally:
                            if pushed_sec:  # interrupted before the pop
                                _pop_pushed_section(pushed_sec)
            finally:
                _HOC_DEPTH[0] = depth
                if _AFTER_HOC and not depth:  # gap-107
                    _run_after_hoc()

    return nrn_func


# What NEURON.__init__ sets on the instance; see NEURON.__setattr__.
_INTERNAL_ATTRS = frozenset(
    (
        "Section",
        "hclass",
        "_func_cache",
        "_nrn_hoc_call",
        "_top_level",
        "_function_types",
        "_allsec_ptrs",
        "_allsec_wrappers",
        "_allsec_count",
        "_allsec_version",
    )
)


class NEURON(metaclass=_TopLevelMeta):
    # h.__doc__ is neuron.doc's text for the top-level HocObject.
    __doc__ = property(lambda self: _top_level_doc())
    # The default pickled the instance dict; loading it raised RecursionError.
    __reduce_ex__ = refuse_pickle
    # Built-in non-redefinable HOC classes bound on the class so n.Vector(...)
    # skips NEURON.__getattr__ while n.Vector = x still goes through __setattr__.
    Vector = Vector
    SectionList = SectionList

    def __init__(self):
        # name -> (type code, nrn_func) of a top-level function; see __getattr__.
        self._func_cache = {}
        self._nrn_hoc_call = _nrn_hoc_call
        # Instance entry, not a class one: gap-66 (a class entry slows every
        # h.X). A bound method, as ``h.__getattribute__`` is in NEURON.
        # Set through object.__setattr__, not ``self.__dict__[...]``: reading
        # __dict__ materialises it and can cost every later self.X read.
        builtins.object.__setattr__(
            self, "__getattribute__", types.MethodType(_top_level_getattribute, self)
        )
        self._top_level = list_functions()
        # Placeholder; _rebuild_function_types() fills it after template-scoped
        # type-code discovery (PROCEDURE and FUNCTION codes come from there).
        self._function_types = frozenset()
        self.Section = Section
        # Identity shim for ``n.hclass(n.IClamp)``; see hclass() above.
        self.hclass = hclass
        # allsec() cache; freshness rules are in NEURON.allsec.
        # `_allsec_ptrs` is a list of raw section pointer ints, not a ctypes
        # c_void_p array: a list is faster to index and much faster to iterate
        # (a ctypes array boxes a fresh int on every step). A ctypes array
        # would cut storage to ~1/4 (~14 KiB at 500 sections), which is
        # negligible next to the warm-hit iteration cost. See
        # ALLSEC_WARM_RATIO_VS_REAL in benchmarks/python/canonical_constants.py.
        # `_allsec_wrappers` is a parallel list of lazily built Section
        # wrappers, so later iterations skip `_from_ptr`; a regather keeps
        # those of sections still in the model (_kept_wrappers).
        self._allsec_ptrs = None
        self._allsec_wrappers = None
        self._allsec_count = 0
        self._allsec_version = None

    def _rebuild_function_types(self):
        """Repopulate the function-type set from the now-complete TYPES."""
        self._function_types = frozenset(
            t
            for t in (
                TYPES.BLTIN,
                TYPES.FUNCTION,
                TYPES.PROCEDURE,
                TYPES.FUN_BLTIN,
                TYPES.STRINGFUNC,
                TYPES.OBJECTFUNC,
                TYPES.OBFUNCTION,
            )
            if t is not None
        )

    def __dir__(self):
        # HOC symbols plus Python-side helpers. _Singleton's metaclass does not
        # expose these via dict(type(self)), so list them explicitly.
        # A fresh scan: HOC defined after import (load_file, h('x = 1')) is
        # listed, as in NEURON. A rare call, so the walk costs nothing hot.
        self._top_level = list_functions()
        names = {name for name in self._top_level if not name.startswith(_HIDDEN)}
        names.update(
            name
            for name in type(self).__dict__
            if not name.startswith("_") and name not in ("Section",)
        )
        names.update(
            [
                "Section",
                "ref",
                "cas",
                "allsec",
                "hclass",
                "allsec_names",
                "allsec_data",
            ]
        )
        names.update(name for name in dir(type(self)) if name.startswith("__"))
        return sorted(names)

    def __getattr__(self, name):
        # Top-level fork of NEURON's dispatch (the component fork is
        # Object.__getattr__). Real NEURON's type-code switch is
        # nrnpython/nrnpy_hoc.cpp:1302-1407. Covered here:
        #   263 (VAR, subtype 2) — global doubles (t, dt, celsius)
        #   264/270/271/280 — callable functions/procedures (_HocFunction)
        #   284/296 — OBFUNCTION / OBJECTFUNC, return wrapped Object
        #   295 — string-returning function
        #   311 — density mechanism (DensityMechanism)
        #   324 (OBJECTVAR) — bound Object, read with nrn_symbol_object_get
        #   325 — HOC class (returned as the dynamic subclass of Object;
        #         subclassable and indexable via _HocClassMeta)
        # RANGEOBJ is segment/object scoped and runtime-probed after a
        # RANDOM-bearing MOD is loaded; see gap-22.

        # A function's call depends on its name and type code alone (see
        # _top_level_function), so it is kept: building one costs more than
        # the lookup it follows. A changed type code rebuilds it.
        cached = self._func_cache.get(name)
        if cached is not None:
            info = self._top_level.get(name)
            if info is not None and info[0] == cached[0]:
                # A new wrapper each time, as NEURON's (h.sin is not h.sin);
                # only the closure it calls is kept.
                return _HocFunction(cached[1], name)

        # Two passes: the cached _top_level, then a fresh list_functions() scan
        # for HOC symbols defined after import.
        for _ in (0, 1):
            if name.startswith("_ref_"):
                base_name = name[5:]
                if base_name in self._top_level:
                    _type, _subtype = self._top_level[base_name]
                    if _type == TYPES.VAR and _subtype in (0, 2):
                        array = _double_array(base_name, ref=True)
                        if array is not None:
                            return array
                        return NrnVarRef(base_name)
                    if _type == TYPES.STRING:
                        return NrnTopStrRef(base_name)
                    if _type == TYPES.VAR and _subtype == 1:
                        # NEURON returns the integer itself, not a pointer.
                        return getattr(self, base_name)
                    if _type == TYPES.VAR and _subtype == TYPES.USERPROPERTY:
                        # L, nseg, Ra, rallbranch; all four since nrn#4040.
                        raise TypeError("Cannot be a reference")
                    if _type == TYPES.RANGEVAR:
                        raise TypeError(
                            f"Cannot access {name} (NEURON type {_type}) directly."
                        )
                    if _type != TYPES.VAR:
                        raise TypeError(
                            f"Hoc pointer error, {base_name} is not a hoc "
                            "variable or range variable or strdef"
                        )
            else:
                if name in self._top_level:
                    _type, _subtype = self._top_level[name]
                    if _type == TYPES.VAR and _subtype in (1, 2):
                        # subtype 2 = USERDOUBLE (clamp_resist), subtype 1 =
                        # USERINT (diam_changed); t, dt, ... are properties.
                        return _user_var(name).value
                    if _type == TYPES.VAR and _subtype == TYPES.USERPROPERTY:
                        # L, nseg, Ra, rallbranch read the accessed section's
                        # value. With none accessed, real NEURON raises
                        # TypeError; cas() raises the same, so route through it.
                        return getattr(self._cas_wrapper(), name)
                    if _type == TYPES.VAR and _subtype == 0:
                        # NOTUSER (hocdec.h:82): runtime-created HOC scalar
                        # (`n('newvar = 42')`), stored in
                        # `hoc_top_level_data[sym->u.oboff].pval`, not at
                        # `sym->u.pval`; nrn_symbol_dataptr knows (nrn#3815).
                        sym0 = _top_level_symbol(name.encode("utf-8"))
                        if _nrn_symbol_is_array(sym0):
                            return _double_array(name)
                        return _nrn_symbol_dataptr(sym0)[0]

                    elif _type in self._function_types:
                        nrn_func = _top_level_function(name, _type)
                        self._func_cache[name] = (_type, nrn_func)
                        return _HocFunction(nrn_func, name)
                    elif _type == TYPES.TEMPLATE:
                        # Return the dynamic class: callable (``n.IClamp(seg)``
                        # runs Object.__init__'s construction path), indexable
                        # (``n.IClamp[0]`` via _HocClassMeta.__getitem__) and
                        # subclassable without neuron.hclass.
                        return hoc_class(name)

                    elif _type == TYPES.MECHANISM:
                        return density_mechanism(name)

                    elif _type == TYPES.OBJECTVAR:
                        # Real NEURON (nrnpy_hoc.cpp:1346-1357) uses the
                        # OBJECTVAR bytecode opcode, which ctypes cannot
                        # invoke. Read with nrn_symbol_object_get instead; only
                        # array elements use the obfunc trampolines (approach
                        # A-102).
                        return _read_hoc_objectvar(self, name)

                    elif _type == TYPES.STRING:
                        # Not readable via _nrn_symbol_dataptr in NEURON 9
                        # (data_handle).
                        value = _nrn_symbol_str_get(
                            _top_level_symbol(name.encode("utf-8"))
                        )
                        return "" if value is None else value.decode("utf-8", "replace")

                    elif _type == TYPES.SECTION:
                        # `create soma` (scalar) or `create dend[N]` (array).
                        # Uses the brace capture of template sections with no
                        # owner prefix; see object._resolve_template_section.

                        sym = _top_level_symbol(name.encode("utf-8"))
                        if not sym:
                            raise AttributeError(f"Section '{name}' not found.")
                        if _nrn_symbol_is_array(sym):
                            return _TemplateSectionArray(None, name)
                        return _resolve_template_section(None, name, idx=None)

            # A miss in both top-level tables needs no full enumeration.
            # Keep discovery of new symbols and table precedence unchanged.
            # Only ordinary strings can use this shortcut (C truncates at NUL).
            if _:
                break
            if type(name) is str and name.isascii() and "\0" not in name:
                key = name[5:] if name.startswith("_ref_") else name
                if key not in self._top_level and not _top_level_symbol(key.encode()):
                    break
            self._top_level = list_functions()

        # h is NEURON's HocObject; the second object n keeps its own type name.
        tname = "hoc.HocObject" if type(self) is NEURON else type(self).__name__
        raise _name_error(
            AttributeError,
            name,
            f"'{tname}' object has no attribute '{name}'",
        )

    def __setattr__(self, name, value):
        cell = _STATIC_GLOBALS.get(name)
        if cell is not None:  # t, dt, ...; ctypes converts with NEURON's errors
            cell.value = _as_c_int(value) if type(cell) is ctypes.c_int else value
            return
        # Internal state is a real attribute. Every other name, one that starts
        # with an underscore too, is a top-level HOC variable and is written to
        # HOC, as in real NEURON, rather than shadowed by a Python attribute
        # (`n.s = "x"` must set the strdef).
        if name in _INTERNAL_ATTRS or name.startswith("__"):
            super().__setattr__(name, value)
            return

        if name in self.__dict__:
            # A name n holds as a Python attribute stays one when HOC declares
            # it later, as in NEURON.
            super().__setattr__(name, value)
            return

        info = self._top_level.get(name)
        if info is None:
            # The var may have been declared after the cache was built;
            # refresh once (mirrors the two-pass lookup in __getattr__).
            self._top_level = list_functions()
            info = self._top_level.get(name)
        if info is None:
            return self._set_undeclared(name, value)

        _type, _subtype = info

        # Built-in double and int globals: a write to their C variable.
        if _type == TYPES.VAR and _subtype in (1, 2):
            cell = _user_var(name)
            cell.value = _as_c_int(value) if type(cell) is ctypes.c_int else value
            return

        # Section-level property (L, nseg, Ra, rallbranch): write the accessed
        # section's value; cas() raises TypeError if none. Must precede the
        # generic VAR branch, which would assign a non-existent scalar via HOC.
        if _type == TYPES.VAR and _subtype == TYPES.USERPROPERTY:
            setattr(self._cas_wrapper(), name, value)
            return

        # Runtime double scalar (subtype 0, `n('x = ...')`).
        if _type == TYPES.VAR:
            sym0 = _top_level_symbol(name.encode("utf-8"))
            if _nrn_symbol_is_array(sym0):
                # `double a[4]`: NEURON assigns elements only (h.a[i] = x).
                raise TypeError("Wrong number of subscripts")
            _nrn_symbol_dataptr(sym0)[0] = _as_double(value)
            return

        # Top-level strdef: assign through HOC with the literal escaped.
        if _type == TYPES.STRING:
            if not isinstance(value, (str, bytes)):
                raise TypeError(
                    f"'{name}' is a HOC string (strdef); cannot assign a "
                    f"{type(value).__name__}."
                )
            s = value.decode("utf-8") if isinstance(value, bytes) else value
            if "\x00" in s:
                # A NUL ends the C string mid-literal, leaving an unterminated
                # quote; the assignment would fail silently and the strdef read
                # back empty. Reject like real NEURON.
                raise ValueError("embedded null character")
            self('%s = "%s"' % (name, s.translate(_HOC_STRING_ESCAPES)))
            return

        # Top-level objref: assign through a per-name proc trampoline
        # (`proc _mn_setobj_<name>() { <name> = $o1 }`) with the object pushed.
        # None re-nils it. Generated HOC: nrn_symbol_object_set is the public
        # candidate (approach A-102); check Python payload mapping and NULL
        # ownership before a swap.
        if _type == TYPES.OBJECTVAR:
            _sym = _top_level_symbol(name.encode("utf-8"))
            if _sym and _nrn_symbol_is_array(_sym):
                # An objref array needs an index (n.g[i] = obj, via
                # _ObjrefArray). A scalar assign would write element 0
                # (n.g = obj) or collapse the whole array (n.g = None). Real
                # NEURON rejects it with a dimensionality error.
                raise IndexError(
                    f"'{name}' is an object array; assign an element "
                    f"(n.{name}[i] = ...), not the whole array"
                )
            # A reference is not a HOC object; NEURON leaves the objref nil.
            # Assigned, not `objref name`: that frees the storage of the objref,
            # which HOC may be using (name.method() calls Python).
            if value is None or isinstance(value, NrnRef):
                if "_mn_nilref" not in self._top_level:
                    self("objref _mn_nilref")
                    self._top_level = list_functions()
                self("%s = _mn_nilref" % name)
                return
            if not isinstance(value, Object):
                # HOC must see the same object as Python (notably movie_timer).
                # An explicit object argument keeps numeric/string payloads from
                # becoming HOC scalars; _push_args owns conversion and rollback.
                value = _PythonObjectArg(value)
            fn = "_mn_setobj_%s" % name
            if fn not in _OBJECTVAR_TRAMPOLINES:
                self("proc %s() { %s = $o1 }" % (fn, name))
                _OBJECTVAR_TRAMPOLINES.add(fn)
                self._top_level = list_functions()
            getattr(self, fn)(value)
            return

        # The entry may be older than the name's declaration.
        self._top_level = list_functions()
        if self._top_level.get(name) != info:
            setattr(self, name, value)
            return
        # Functions, mechanisms, templates, sections: not assignable.
        raise TypeError("not assignable")  # NEURON's text

    # NEURON's h == n, and their hashes agree.
    def __eq__(self, other):
        return isinstance(other, NEURON)

    def __hash__(self):
        return hash(NEURON)

    def _set_undeclared(self, name, value):
        # h raises, as NEURON's does, rather than shadow the name with a Python
        # attribute; n overrides this.
        raise _name_error(
            LookupError, name, f"'{name}' is not a defined hoc variable name."
        )

    def __repr__(self):
        return "<TopLevelHocInterpreter>"  # NEURON's name for h

    def ref(self, value):
        """Return a fresh anonymous reference cell, like real NEURON's ``h.ref(x)``.

        ``n.ref(3.0)`` returns a settable double cell, ``n.ref('')`` /
        ``n.ref('s')`` a settable string cell. The returned object is indexed
        with ``[0]`` and can be passed to a HOC function expecting a pointer
        (``$&1``) or string (``$s1``) argument, which may write through it
        (gap-37). Other values create an object cell: ``n.ref({})`` retains
        the dictionary's identity and supports HOC ``$o1`` writeback. As in
        real NEURON, ``h.ref('t')`` is the string ``'t'``, not a reference to
        the global ``t``.

        For a pointer to an existing global use ``n._ref_t`` (double-valued
        globals only); range variables use ``seg._ref_v`` and object properties
        ``ic._ref_amp``.
        """
        # bool is an int subclass; real NEURON treats h.ref(True) as a number.
        if isinstance(value, (int, float)) or not _is_python_object_arg(value):
            return NrnDoubleRef(float(value))
        if isinstance(value, (str, bytes)):
            if isinstance(value, str) and not value.isascii():
                raise TypeError("string arg must have only ascii characters")
            return NrnStrRef(value)
        return NrnObjectRef(value)

    def setpointer(self, source_ref, pointer_name, target):
        """Assign a numeric NEURON reference to an NMODL POINTER target."""

        usage = (
            "setpointer(_ref_hocvar, 'POINTER_name', point_process or " "nrn.Mechanism)"
        )
        numeric_refs = (
            NrnArrayPropertyRef,
            NrnObjectPropertyRef,
            NrnRangeVarRef,
            NrnVarRef,
            NrnVectorElementRef,
        )
        if not isinstance(source_ref, numeric_refs):
            raise TypeError(usage)
        if not isinstance(pointer_name, str) or not pointer_name.isascii():
            raise TypeError(usage)

        if isinstance(target, Object):
            target._check_located()
        elif isinstance(target, Mechanism):
            target._check_valid()  # also uninserted since (nrn#4009)
        else:
            raise TypeError(usage)

        try:
            target._assign_pointer(pointer_name, source_ref)
        except (NameError, RuntimeError):
            raise TypeError(usage) from None
        return None

    @hoc_locked
    def __call__(self, cmd, *, sec=_NO_SEC, raise_on_error=False, _no_epoch_bump=False):
        # Returns True on success, False on a HOC execution error. Like real
        # NEURON's h(), HOC errors print to stderr and do not raise: ModelDB
        # init.hoc files trigger warnings real NEURON swallows.
        # raise_on_error=True raises RuntimeError. See docs/ARCHITECTURE.md
        # "Deliberate departures from h() behavior".

        if not isinstance(cmd, str):
            got = "None" if cmd is None else type(cmd).__name__
            raise TypeError(f"argument 1 must be str, not {got}")
        pushed_sec = None
        if sec is not _NO_SEC:
            _check_sec_kwarg(sec)  # Before pushing it; None is refused.
        try:
            if sec is not _NO_SEC:
                pushed_sec = [sec._sec]
                _nrn_section_push(pushed_sec[0])
            cmd = cmd.encode("utf-8")
            ret = self._nrn_hoc_call(cmd)
            # See _MODEL_EPOCH. Bump even on failure: the command may have
            # partly mutated. _no_epoch_bump is internal, for fixed-shape
            # commands that cannot change topology or mechanisms (the seg.diam
            # write); bumping there would invalidate allsec() caches on every
            # write (216 us vs 21 us over 300 sections).
            # Measurements: benchmarks/README.md#historical-implementation-measurements.
            if not _no_epoch_bump:
                _bump_model_epoch()
            # A Python callback that failed inside the statement is a HOC
            # error of the statement, as in NEURON: h() prints it and returns
            # False (NEURON's test_pycallobject), and raise_on_error raises it.
            try:
                _raise_pending_callback_exc()
            except Exception as exc:
                if raise_on_error:
                    raise
                traceback.print_exception(exc)
                return False
            if ret != 0 and raise_on_error:
                raise RuntimeError(f"HOC execution failed: {cmd!r}")
            return ret == 0
        finally:
            if pushed_sec:
                try:
                    _pop_pushed_section(pushed_sec)
                finally:
                    if pushed_sec:  # interrupted before the pop
                        _pop_pushed_section(pushed_sec)

    def _cas_ptr(self):
        # Not between another thread's section push and pop (gap-72).
        with HOC_LOCK:
            sec_ptr = _nrn_cas()
        if not sec_ptr:
            raise TypeError("Section access unspecified")
        return sec_ptr

    def cas(self):
        """Return the currently accessed Section.

        Matches real NEURON's `h.cas()`: raises ``TypeError`` if no
        section is on the access stack
        (``nrn/src/nrnpython/nrnpy_nrn.cpp:2967-2978``).
        """
        return _section_for(self._cas_ptr())

    def _cas_wrapper(self):
        """The accessed section as a plain wrapper, for the interface's own
        reads and writes: a Section subclass's attributes, properties and
        __setattr__ can't change them (NEURON does these in C)."""
        return Section._from_ptr(self._cas_ptr())

    @hoc_locked
    def distance(
        self,
        arg1=_DISTANCE_MISSING,
        arg2=_DISTANCE_MISSING,
        *,
        sec=_DISTANCE_MISSING,
        **kwargs,
    ):
        """Path distance between two locations on the section tree.

        Supports four call shapes:

            n.distance(seg1, seg2)      -> distance between two segments
            n.distance(0, seg)          -> set origin (legacy)
            n.distance(seg)             -> distance from current origin
            n.distance(x, sec=sec)      -> location in an explicit section

        A location may also be anything with a ``segment``, such as an rxd
        node, or a one-element list of one (an rxd NodeList), as in NEURON.

        The two-segment form calls nrn_distance directly because _push_args
        overwrites seg_sec and would lose the first segment's section.
        """

        if kwargs:
            raise RuntimeError("invalid keyword argument")
        arg1 = _distance_location(arg1)
        arg2 = _distance_location(arg2)
        explicit_sec = sec is not _DISTANCE_MISSING
        if explicit_sec:
            _check_sec_kwarg(sec)

        if isinstance(arg1, Segment):
            arg2 = _segment_beside(arg2, sec if explicit_sec else None)
        if (
            arg1 is not _DISTANCE_MISSING
            and arg2 is not _DISTANCE_MISSING
            and isinstance(arg1, Segment)
            and isinstance(arg2, Segment)
        ):
            # The direct nrn_distance path skips HOC dispatch's deleted-section
            # checks: a segment of a section deleted through HOC would
            # dereference freed nodes and SIGABRT. Raise NEURON's HOC error.
            _check_segment_arg(arg1)
            _check_segment_arg(arg2)
            # Its topol_distance sets the tree up at any x (solve.cpp:180):
            # node_exact does at one of a section's two ends.
            try:
                for end in (0.0, 1.0):
                    _ensure_topology(arg1.sec._sec, end)
            except RuntimeError as exc:
                # NEURON's h.distance is a HOC call, whose errors hocobj_call
                # prefixes.
                raise RuntimeError(f"hocobj_call error: {exc}") from None
            return float(_nrn_distance(arg1.sec._sec, arg1.x, arg2.sec._sec, arg2.x))

        # Legacy shapes call the HOC `distance` function directly, avoiding a
        # second __getattr__ lookup on a hot path.
        args = tuple(arg for arg in (arg1, arg2) if arg is not _DISTANCE_MISSING)
        sym = _nrn_symbol(b"distance")
        if not sym:
            raise RuntimeError("HOC 'distance' symbol not found")
        # Recorded before each push; see object._construct_hoc_object.
        pushed = [0]
        pushed_sec = None
        narg = len(args)
        err, err_ptr = _ERR_BUFS[_HOC_DEPTH[0]]
        err[0] = b"\x01"  # the call clears it
        try:
            temp_strs, seg_sec = _utils._push_args(args, pushed)
            call_sec = (
                seg_sec if seg_sec is not None else (sec if explicit_sec else None)
            )
            if call_sec is not None:
                pushed_sec = [call_sec._sec]
                _nrn_section_push(pushed_sec[0])
            ret = _nrn_function_call(
                sym, _C_INTS[narg] if narg < 16 else narg, err_ptr, _ERR_BUF_SIZE_C
            )
            if ret:
                # Release the arg slots nothrow left on the stack (gap-56).
                _utils._pop_args(pushed)
                failed, err = err, None
                _check_nrn_error(ret, failed)
            err = None
            return _nrn_double_pop()
        except BaseException:
            _drop_return_slot(err, _nrn_double_pop, pushed)
            raise
        finally:
            if pushed_sec:
                try:
                    _pop_pushed_section(pushed_sec)
                finally:
                    if pushed_sec:  # interrupted before the pop
                        _pop_pushed_section(pushed_sec)

    def _gather_section_ptrs(self):
        """Return (list-of-Section-pointers, count) for every live section.

        Runs only on a cache miss. ``nrn_sectionlist_to_array`` (nrn#3834)
        snapshots the list in two FFI crossings (count, then fill). The
        c_void_p restype already yields Python ints. The list-vs-array reason
        is in NEURON.__init__.
        """
        items = _nrn_allsec()
        total = _nrn_sectionlist_to_array(items, None, 0)
        if total <= 0:
            return [], 0
        buf = (ctypes.c_void_p * total)()
        # Under the held GIL (PyDLL), nothing mutates the list between calls.
        got = _nrn_sectionlist_to_array(items, buf, total)
        count = min(got, total)
        return [buf[i] for i in range(count)], count

    def allsec(self):
        """Iterate over all sections currently in the model.

        Yields non-owning Section wrappers. A cached list of section pointers
        is reused while the topology is stable and regathered when it changes.

        Freshness is checked at the start of each iteration with the
        (head-link, ``structure_change_cnt``, model epoch) tuple:
          * head-link probes the section_list sentinel's (next, prev)
            pointers — catches every append and every removal at either
            end of the C list, including the empty ↔ non-empty transition.
          * ``structure_change_cnt`` catches ``finitialize()`` and other
            global topology rebuilds.
          * the model epoch catches HOC/Python mutation paths that do not
            move the C-list endpoints or bump ``structure_change_cnt``.

        ``structure_change_cnt`` is also re-read at every yield to catch a
        rebuild mid-iteration (see the in-loop comment). A section deleted
        during the loop (by the loop, by HOC, or by the garbage collector
        freeing a Python section or a template object) is left out: once the
        model epoch moves, each pointer is checked before it is handed out.

        Known limit of the cheap probe: strictly-interior native reordering
        that also skips the model epoch may not invalidate. ``finitialize``
        resets the cache.
        """
        return _AllSecIterator(self._allsec_items)

    def _refresh_allsec_cache(self, version):
        new_ptrs, count = self._gather_section_ptrs()
        self._allsec_wrappers = _kept_wrappers(
            self._allsec_ptrs, self._allsec_wrappers, new_ptrs
        )
        self._allsec_ptrs = new_ptrs
        self._allsec_count = count
        self._allsec_version = version
        return new_ptrs, count

    def _allsec_items(self):
        _from_ptr = Section._from_ptr
        # The weak references themselves: PYTHON_SECTIONS.get costs 170 ns here.
        owner_refs = PYTHON_SECTIONS.data

        link = _allsec_head_links()
        # The private counter, not the public nrn_section_change_counter
        # (api._section_changes). Swap once that counter is checked to move on
        # every change this probe must see (approach A-34).
        sc = _structure_change_cnt.value
        # The epoch covers interior deletions the head-link probe misses,
        # e.g. n("delete_section()") and n.delete_section(sec=s).
        version = (link, sc, _model_epoch())

        if self._allsec_ptrs is None or self._allsec_version != version:
            self._refresh_allsec_cache(version)
        ptrs = self._allsec_ptrs
        wrappers = self._allsec_wrappers
        count = self._allsec_count
        # Once the epoch moves during the loop (the loop deleted a section, or
        # the garbage collector freed a Python section or a template object),
        # a later pointer may be a deleted section's, so it is checked before
        # it is handed out. NEURON's own iterator reads the freed list item
        # there and can crash. A loop that changes nothing pays one comparison.
        epoch = self._allsec_version[2]
        handed_out = None  # set at the first mid-loop regather

        idx = 0
        while idx < count:
            new_sc = _structure_change_cnt.value
            if new_sc != sc:
                # Topology rebuilt mid-iteration: regather, then go on with the
                # sections not handed out yet, in the new order. Resuming by
                # position skipped a live section once an earlier one had been
                # deleted, and this also hands out sections the loop created.
                done = set(ptrs[:idx])
                handed_out = done if handed_out is None else handed_out | done
                new_link = _allsec_head_links()
                # Before gathering, as at the top: a section the garbage
                # collector frees during the gather then moves the epoch past it.
                new_epoch = _model_epoch()
                all_ptrs, _ = self._refresh_allsec_cache((new_link, new_sc, new_epoch))
                ptrs = [p for p in all_ptrs if p not in handed_out]
                count = len(ptrs)
                # This loop's own: its positions are not the cache's.
                wrappers = [None] * count
                sc = new_sc
                epoch = new_epoch
                idx = 0
                if not count:
                    break

            if _MODEL_EPOCH != epoch and not _nrn_section_is_active(ptrs[idx]):
                idx += 1
                continue

            # A Python section's own object, as NEURON gives: a wrapper would
            # not keep a section that is otherwise garbage alive for the loop.
            owner_ref = owner_refs.get(ptrs[idx])
            w = owner_ref() if owner_ref is not None else None
            if w is None:
                w = wrappers[idx]
                if w is None:
                    # A HOC call still running may have deleted it without
                    # moving the epoch; its struct must not be referenced.
                    if not _nrn_section_is_active(ptrs[idx]):
                        idx += 1
                        continue
                    w = _from_ptr(ptrs[idx])
                    wrappers[idx] = w
            yield w
            idx += 1

    # --- allsec_names, allsec_data ---
    # Bulk accessors that return raw values and skip Section wrappers, so the
    # allsec() cache does not apply. Opt-in fast paths for analysis loops.

    def allsec_names(self):
        """Return a list of section names without constructing wrappers.

        Same result as ``[s.name() for s in n.allsec()]``, but faster: it calls
        ``nrn_secname`` once per section pointer and creates no Section objects.
        """
        iterator = _nrn_sectionlist_iterator_new(_nrn_allsec())
        out = []
        push = out.append
        try:
            while True:
                ptr = _nrn_sectionlist_iterator_next(iterator)
                if not ptr:
                    break
                raw = _nrn_secname(ptr).decode("utf-8")
                # Strip the "_pysec." prefix nrn_secname adds, as Section.name() does.
                push(raw[7:] if raw.startswith("_pysec.") else raw)
        finally:
            _nrn_sectionlist_iterator_free(iterator)
        return out

    def allsec_data(self, *names):
        """Bulk-fetch one or more section properties without wrappers.

        ``n.allsec_data('L')`` returns ``[L0, L1, ...]``; with multiple
        names ``n.allsec_data('L', 'nseg')`` returns a list of tuples.
        Skips Section construction, so it beats the list-comprehension form and
        real NEURON's equivalent, which also builds a wrapper per step.

        Supported names: ``L``, ``Ra``, ``nseg``, ``rallbranch``, ``name``.
        Other names raise ``ValueError``.
        """
        if not names:
            raise ValueError("allsec_data() requires at least one property name")

        prop_table = {
            "L": (_nrn_section_length_get, float),
            "Ra": (_nrn_section_Ra_get, float),
            "nseg": (_nrn_nseg_get, int),
            "rallbranch": (_nrn_section_rallbranch_get, float),
        }

        def _name_get(p):
            raw = _nrn_secname(p).decode("utf-8")
            return raw[7:] if raw.startswith("_pysec.") else raw

        getters = []
        for nm in names:
            if nm == "name":
                getters.append((_name_get, str))
            elif nm in prop_table:
                getters.append(prop_table[nm])
            else:
                raise ValueError(
                    f"allsec_data: unknown property {nm!r}. Known: "
                    "L, Ra, nseg, rallbranch, name"
                )

        single = len(getters) == 1
        out = []
        push = out.append
        iterator = _nrn_sectionlist_iterator_new(_nrn_allsec())
        try:
            if single:
                fn, cast = getters[0]
                while True:
                    ptr = _nrn_sectionlist_iterator_next(iterator)
                    if not ptr:
                        break
                    push(cast(fn(ptr)))
            else:
                while True:
                    ptr = _nrn_sectionlist_iterator_next(iterator)
                    if not ptr:
                        break
                    push(tuple(cast(fn(ptr)) for fn, cast in getters))
        finally:
            _nrn_sectionlist_iterator_free(iterator)
        return out


def _user_var(name):
    """The C variable of the USERDOUBLE or USERINT top-level variable *name*: a
    c_double or c_int at the address its symbol holds now."""
    sym = _top_level_symbol(name.encode("utf-8"))
    if not sym:
        raise AttributeError(f"Variable '{name}' not found.")
    ptr = ctypes.cast(_nrn_symbol_dataptr(sym), ctypes.c_void_p).value
    if not ptr:
        raise AttributeError(f"Could not get data pointer for '{name}'.")
    int_ = _nrn_symbol_subtype(sym) == TYPES.USERINT
    return (ctypes.c_int if int_ else ctypes.c_double).from_address(ptr)


_C_LONG_MAX = 2 ** (8 * ctypes.sizeof(ctypes.c_long) - 1) - 1


def _as_c_int(value):
    """*value* for an int global, with NEURON's errors: it parses the value as
    PyArg_Parse "i" does (PyLong_AsLong, then the C int range), so a float, a
    str or a Decimal is a TypeError and nothing is written."""
    value = operator.index(value)
    if not -_C_LONG_MAX - 1 <= value <= _C_LONG_MAX:
        raise OverflowError("Python int too large to convert to C long")
    if value > 2147483647:
        raise OverflowError("signed integer is greater than maximum")
    if value < -2147483648:
        raise OverflowError("signed integer is less than minimum")
    return value


# Globals that core keeps in C variables of static storage, whose address never
# moves: file-scope `double t, dt, ...`, `double celsius` and `int secondorder`
# in nrnoc/init.cpp, and `int stoprun` in nrnoc/fadvance.cpp. Their HOC symbols
# point there (hoc_register_var in oc/hocusr.cpp, and the table generated into
# hocusr.h); HOC refuses to declare the names again. n.t is that `t`, which a
# fixed step sets from nrn_threads[0]._t (nrn_fixed_step); it is not a
# thread's _t. n.<name> reads one through a property; __setattr__ writes it.
_STATIC_GLOBALS = {}
for _name in _STATIC_GLOBAL_NAMES:
    _cell = _STATIC_GLOBALS[_name] = _user_var(_name)
    setattr(
        NEURON,
        _name,
        property(
            lambda self, cell=_cell: cell.value,
            None,
            lambda self, name=_name: _no_delete(self, name),
        ),
    )
del _name, _cell


class _NEURON_INTERFACE(NEURON):
    # NEURON's ``n``: a second top-level object, as ``neuron.n`` is there. Its
    # repr differs, and an undeclared name is stored as a plain Python attribute
    # of n (not a HOC variable, not visible through h). It has h's __doc__;
    # NEURON's n has its own text.
    __doc__ = NEURON.__dict__["__doc__"]

    def _set_undeclared(self, name, value):
        super(NEURON, self).__setattr__(name, value)

    def __repr__(self):
        return "<TopLevelNEURONInterface>"


# _n is the package's own reference: a user can rebind n or h (n = something).
n = _NEURON_INTERFACE()
h = _n = NEURON()


# ── Module initialization sequence ──
# discover() ran at api.py import for top-level codes. This fills in the codes
# that need a live HOC session (PROCEDURE, SECTION, OBFUNCTION, METHOD_OBFUNC,
# METHOD_STRFUNC, via a probe template and classes).
TYPES.discover_template_scoped(h)
h._rebuild_function_types()
n._rebuild_function_types()
TYPES.probe_section_ref()
expose_mechanism_names()
TYPES.validate()

if PROVIDER_HOOKS:
    from . import _hooks

    _hooks.register()


_SUBMODULES = []  # this package's submodule names, filled on first use


def __getattr__(name):
    """``myneuron.<HOC class>``, which is how pickle finds a HOC class.

    Standalone, a HOC class's ``__module__`` names this package (in NEURON it
    is ``hoc``, whose facade finds the class). Python calls this only for a
    name the package does not have, so a HOC class named like one of the
    package's globals or submodules never replaces it (and cannot be pickled
    by name). A submodule not imported yet is not a HOC class either: ``from
    . import plotting`` must import it.
    """
    if not name.startswith("__"):
        if not _SUBMODULES:
            _SUBMODULES.extend(module.name for module in pkgutil.iter_modules(__path__))
        sym = None if name in _SUBMODULES else _nrn_symbol(name.encode("utf-8"))
        if sym and _nrn_symbol_type(sym) == TYPES.TEMPLATE:
            value = getattr(n, name)
            if isinstance(value, type):
                return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
