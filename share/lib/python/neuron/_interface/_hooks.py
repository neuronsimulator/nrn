"""The hooks HOC uses for Python values: locations, sections, Vector, arithmetic, pickles.

They were libnrnpython's (nrnpy_hoc.cpp, nrnpy_nrn.cpp). Imported only when
api.PROVIDER_HOOKS says the core has no libnrnpython to fill them. A failure
calls nrn_callback_failed, and core raises it as a HOC error when the hook has
returned (nrnpy_hooks.h).
"""
import collections.abc
import contextlib
import ctypes
import pickle
import sys
import threading
import traceback

from . import api
from .api import HOC_LOCK, _at_top_level, libnrniv

# Without libnrnpython these binds are skipped (api.PROVIDER_HOOKS is false).
# The module still imports (tests import every module); register() is not
# called there.
if api.PROVIDER_HOOKS:
    _nrn_callback_failed = api._bind("nrn_callback_failed", None, ctypes.c_char_p)
    _nrn_pickle_append = api._bind(
        "nrn_pickle_append", None, ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t
    )
    # approach A-104: mangled C++ names. nrn_vector_data and nrn_vector_capacity
    # would replace _vector_vec and _vector_capacity if the hook argument is an
    # Object* (not checked here). No public equivalent is known for the others.
    _temp_objptr = api._bind(
        "_Z15hoc_temp_objptrP6Object", ctypes.c_void_p, ctypes.c_void_p
    )
    _lvappendsec = api._bind(
        "_Z19lvappendsec_and_refPvP7Section", None, ctypes.c_void_p, ctypes.c_void_p
    )
    _vector_resize = api._bind(
        "_Z13vector_resizePvi", None, ctypes.c_void_p, ctypes.c_int
    )
    _vector_vec = api._bind(
        "_Z10vector_vecPv", ctypes.POINTER(ctypes.c_double), ctypes.c_void_p
    )
    _vector_capacity = api._bind("_Z15vector_capacityPv", ctypes.c_int, ctypes.c_void_p)


def exit_if_systemexit(exc):
    """SystemExit with no Python call to raise it in: exit now, as PyErr_Print does."""
    if not isinstance(exc, SystemExit) or api.hoc_call_depth():
        return
    code = exc.code
    if code is None:
        status = 0
    elif isinstance(code, int):
        status = code & 0xFF
    else:
        print(code, file=sys.stderr)
        status = 1
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except Exception:
            pass
    ctypes.pythonapi.Py_Exit(status)


def fail(message):
    _nrn_callback_failed(str(message).encode("utf-8", "replace")[:100000])


def failed(exc, message, raw=False):
    """The callback raised *exc*: make it the HOC error of the call that ran it.

    NEURON turns any Exception (a KeyboardInterrupt too, as Vector.apply does)
    into a RuntimeError carrying the HOC error text; only SystemExit is raised as is.
    A caller whose released-core path stashes *exc* itself passes raw=True.
    """
    exit_if_systemexit(exc)
    if raw or isinstance(exc, SystemExit):
        if api.hoc_call_depth():
            api._PACKAGE._stash_callback_exc(exc)
        fail(message)
    else:
        failed_as_error(message)


def failed_as_error(message):
    """The HOC error *message*, whatever the callback raised (Vector.apply's SystemExit too)."""
    if api.hoc_call_depth():
        api._PACKAGE._stash_hoc_error(message, None)
    fail(message)


class _Error(Exception):
    pass


def _payload(obj, message):
    if not obj:
        raise _Error(message)
    try:
        return api._unwrap_pythonobject(obj)
    except TypeError:
        raise _Error(message) from None


def _temp_object(value):
    obj = api._py_pyobj_to_hoc_cfunctype(value, take_ref=False)
    return _temp_objptr(obj)


# approach A-62: each hook's address is written to a named nrnpy_* global. A
# public hook registry (A-63) would replace these raw writes. A signature change
# in the core is not seen by ctypes.
def _hook(restype, *argtypes, name=None):
    def install(function):
        function = _at_top_level(function)

        def callback(*args):
            try:
                return function(*args)
            except _Error as exc:
                fail(exc)
            except BaseException as exc:
                traceback.print_exception(exc)
                failed(exc, f"{type(exc).__name__}: {exc}")
            return None if restype in (None, ctypes.c_void_p) else 0

        callback = ctypes.CFUNCTYPE(restype, *argtypes)(callback)
        api._CFUNCTYPE_KEEPALIVE.append(callback)
        if name:
            api.in_dll(ctypes.c_void_p, libnrniv, name).value = ctypes.cast(
                callback, ctypes.c_void_p
            ).value
        return callback

    return install


_gui_waits = {}


def _gui_wait(waiting):
    """Core calls this with 1 before this thread waits for the GUI thread to do
    some work, and with 0 after. The GUI thread takes HOC_LOCK to get to it, so
    the HOC call that waits gives the lock up meanwhile."""
    thread = threading.get_ident()
    if waiting:
        if HOC_LOCK._is_owned():
            _gui_waits[thread] = HOC_LOCK._release_save()
    elif thread in _gui_waits:
        HOC_LOCK._acquire_restore(_gui_waits.pop(thread))


def _vector_source(source):
    """What libnrnpython reads from *source*: a sequence by its length, else an iterator.

    Reading by iteration instead never returns for a ctypes pointer, which
    indexes without end.
    """
    if isinstance(source, (list, tuple)) or isinstance(
        source, collections.abc.Iterator
    ):
        return source
    if not api._PySequence_Check(source):
        raise _Error(
            "PythonObject[0]  does not support the Python Sequence or Iterator protocol"
        )
    try:
        return [source[i] for i in range(len(source))]
    except Exception as exc:
        raise _Error(f"Vector[0] constructor: {type(exc).__name__}: {exc}") from None


void_p, int_, double = ctypes.c_void_p, ctypes.c_int, ctypes.c_double


def register():
    from .sections import Section, Segment, _section_for

    def locate(segment, psec, px):
        if not api._nrn_section_is_active(segment.sec._sec):
            raise _Error("nrn.Segment associated with deleted internal Section")
        px[0] = segment.x
        psec[0] = segment.sec._sec

    ptrs = (ctypes.POINTER(void_p), ctypes.POINTER(double))

    @_hook(None, void_p, *ptrs, name="nrnpy_o2loc_p_")
    def o2loc(obj, psec, px):
        segment = _payload(obj, "not a Python nrn.Segment")
        if not isinstance(segment, Segment):
            raise _Error("not a Python nrn.Segment")
        locate(segment, psec, px)

    @_hook(None, void_p, *ptrs, name="nrnpy_o2loc2_p_")
    def o2loc2(obj, psec, px):
        message = "not a Python nrn.Segment, rxd.node, or other with a segment property"
        value = _payload(obj, message)
        if not isinstance(value, Segment):
            if isinstance(value, list):
                if len(value) != 1:
                    raise _Error("If a list is supplied, it must be of length 1")
                value = value[0]
            value = getattr(value, "segment", None)
            if not isinstance(value, Segment):
                raise _Error(message)
        locate(value, psec, px)

    @_hook(void_p, void_p, name="nrnpy_o2sec_p_")
    def o2sec(obj):
        section = _payload(obj, "not a Python nrn.Section")
        if not isinstance(section, Section):
            raise _Error("not a Python nrn.Section")
        ptr = section._sec
        return getattr(ptr, "value", ptr)

    @_hook(int_, void_p, name="nrnpy_ob_is_seg")
    def ob_is_seg(obj):
        return (
            bool(obj)
            and api._nrn_class_name(obj) == b"PythonObject"
            and isinstance(api._unwrap_pythonobject(obj), Segment)
        )

    @_hook(void_p, void_p, double, name="nrnpy_seg_from_sec_x")
    def seg_from_sec_x(sec, x):  # the caller drops the reference
        return api._py_pyobj_to_hoc_cfunctype(_section_for(sec)(x))

    @_hook(None, void_p, void_p, name="nrnpy_sectionlist_helper_")
    def sectionlist_helper(items, obj):
        for section in _payload(obj, "argument must be a Python iterable"):
            if not isinstance(section, Section):
                raise _Error("iterable must contain only Section objects")
            _lvappendsec(items, section._sec)

    @_hook(void_p, void_p, name="nrnpy_vec_from_python_p_")
    def vec_from_python(vec):
        from .object import _vector_values

        obj = api._nrn_objgetarg(1)[0]
        values = _vector_values(_vector_source(_payload(obj, "not a PythonObject")))
        _vector_resize(vec, len(values))
        data = _vector_vec(vec)
        for i, value in enumerate(values):
            data[i] = value
        return vec

    @_hook(void_p, void_p, name="nrnpy_vec_to_python_p_")
    def vec_to_python(vec):
        return _temp_object(_vector_vec(vec)[: _vector_capacity(vec)])

    @_hook(void_p, int_, ctypes.POINTER(double), name="nrnpy_vec_as_numpy_helper_")
    def vec_as_numpy(size, data):
        import numpy

        return _temp_object(numpy.ctypeslib.as_array(data, (size,)))

    def call_method(obj, method, argument):
        if not obj or api._nrn_class_name(obj) != b"PythonObject":
            return 0
        method = getattr(api._unwrap_pythonobject(obj), method.decode(), None)
        if not callable(method):
            return 0
        try:
            result = method(argument())
        except Exception:
            return 0  # as nrnpy_hoc.cpp: HOC then looks for its own method
        if api._PyNumber_Check(result):
            api._nrn_double_push(float(result))
        else:
            made = api._py_pyobj_to_hoc_cfunctype(result)
            api._nrn_object_push(made)
            api._nrn_object_unref(made)
        return 1

    @_hook(int_, void_p, ctypes.c_char_p, void_p, name="nrnpy_call_obj_method")
    def call_obj_method(obj, method, other):
        def argument():
            if not other:
                return None
            if api._nrn_class_name(other) == b"PythonObject":
                return api._unwrap_pythonobject(other)
            api._nrn_object_ref(other)
            return api._owned_hoc_object_to_python(other)

        return call_method(obj, method, argument)

    @_hook(int_, void_p, ctypes.c_char_p, double, name="nrnpy_call_obj_method_double")
    def call_obj_method_double(obj, method, value):
        return call_method(
            obj, method, lambda: int(value) if value == value // 1 else value
        )

    _pop_callback_value = api._PACKAGE._pop_callback_value

    def append(sink, value):
        data = pickle.dumps(value)
        _nrn_pickle_append(sink, data, len(data))
        return True

    @_hook(ctypes.c_bool, void_p, void_p)
    def dumps(obj, sink):
        if obj and api._nrn_class_name(obj) == b"PythonObject":
            return append(sink, api._unwrap_pythonobject(obj))
        return False

    @_hook(void_p, void_p, ctypes.c_size_t)
    def loads(data, size):
        return api._py_pyobj_to_hoc_cfunctype(
            pickle.loads(ctypes.string_at(data, size))
        )

    @_hook(ctypes.c_bool, void_p, ctypes.c_size_t, int_, void_p)
    def call(data, size, narg, sink):
        args = [_pop_callback_value() for _ in range(narg)]
        args.reverse()
        return append(sink, pickle.loads(ctypes.string_at(data, size))(*args))

    libnrniv.nrn_pickle_hooks_set(
        *(ctypes.cast(f, void_p) for f in (dumps, loads, call))
    )

    # Windows: core releases the GIL while the GUI thread does the work (ivocwin.cpp).
    # approach A-62: fixed offsets into the methods table (216, 224). A reordered
    # core struct shifts them without an error.
    for offset, name in ((216, "PyEval_RestoreThread"), (224, "PyEval_SaveThread")):
        api._install_methods_slot(offset, getattr(ctypes.pythonapi, name))
    callback = ctypes.CFUNCTYPE(None, int_)(_gui_wait)
    with contextlib.suppress(ValueError):  # only Windows with InterViews has it
        slot = api.in_dll(void_p, libnrniv, "nrnpy_gui_wait")
        slot.value = ctypes.cast(callback, void_p).value
        api._CFUNCTYPE_KEEPALIVE.append(callback)

    # MUSIC's EventInputPort.index2target (neuronmusic/nrnmusic.cpp) asserts these
    # two and calls them from Python, outside HOC: no failed-callback check
    # follows, so a failure prints its traceback and gives NULL or False. Not
    # None: ctypes returns None from a py_object callback without a reference,
    # and on 3.11 the caller's release would take one from None.
    from .object import Object
    from .utils import _wrap_owned_object

    def po2ho(value):  # a new reference, as nrnpy_po2ho returns
        try:
            if value is None:
                return None
            if isinstance(value, Object):
                api._nrn_object_ref(value._obj)
                return getattr(value._obj, "value", value._obj)
            return api._py_pyobj_to_hoc_cfunctype(value)
        except BaseException as exc:
            traceback.print_exception(exc)
            return None

    def ho2po(obj):  # a new reference: Cython owns index2target's result
        try:
            if not obj:
                return False
            api._nrn_object_ref(obj)  # hoc_new_object's NetCon is at refcount 0
            return _wrap_owned_object(obj)
        except BaseException as exc:
            traceback.print_exception(exc)
            return False

    for offset, restype, argtype, function in (
        (api._METHODS_HO2PO_OFFSET, ctypes.py_object, void_p, ho2po),
        (api._METHODS_PO2HO_OFFSET, void_p, ctypes.py_object, po2ho),
    ):
        callback = ctypes.CFUNCTYPE(restype, argtype)(function)
        api._CFUNCTYPE_KEEPALIVE.append(callback)
        api._install_methods_slot(offset, callback)
