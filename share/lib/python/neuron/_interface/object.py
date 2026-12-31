"""Object, List, Vector wrappers — dynamic class system, refcounting, method dispatch."""
import array
import collections.abc
import contextlib
import ctypes
import functools
import numbers
import operator
import os
import sys
import types
import warnings

from ._docs import _ClassDoc, help_doc
from .api import (
    PROVIDER_HOOKS,
    _as_double,
    _to_double,
    _nrn_symbol_subtype,
    _VENDORED,
    HOC_CLASS_MODULE,
    HOC_LOCK,
    _PySequence_Check,
    in_dll,
    libnrniv,
    hoc_locked,
    _C_INTS,
    _ERR_BUF,
    _ERR_BUFS,
    _ERR_BUF_SIZE,
    _ERR_BUF_SIZE_C,
    _OBJ_RES_BUFS,
    _HOC_DEPTH,
    _AFTER_HOC,
    _run_after_hoc,
    TYPES,
    _check_nrn_error,
    _hoc_return_type_code,
    _hoc_unref_defer,
    _ivoc_alias_lookup,
    _nrn_double_pop,
    _nrn_double_push,
    _nrn_hoc_call,
    _nrn_method_call,
    _nrn_method_symbol,
    _nrn_object_new_nothrow,
    _nrn_object_ref,
    _nrn_pp_setpointer_pop,
    _nrn_prop_exists,
    _nrn_property_get,
    _nrn_property_object_get,
    _nrn_property_set,
    _nrn_section_is_active,
    _nrn_section_push,
    _nrn_section_ref,
    _nrn_section_unref,
    _nrn_sectionlist_data,
    _nrn_sectionlist_iterator_free,
    _nrn_sectionlist_iterator_new,
    _nrn_sectionlist_iterator_next,
    _nrn_sectionlist_to_array,
    _nrn_symbol_array_length,
    _nrn_symbol_is_array,
    _nrn_symbol_name,
    _nrn_vector_capacity,
    _nrn_vector_data,
    _nrn_vector_data_address,
    _nrn_vector_change_counter as _VEC_CHANGES,
    _vector_changes_view,
    _MEMVIEW_FROM_MEMORY,
    _object_is_builtin_class,
    _nrn_property_array_get,
    _nrn_property_array_set,
    _nrn_property_data_handle_is_valid,
    _property_array_get_checked,
    _property_array_set_checked,
    _property_get_checked,
    _property_set_checked,
    _ref_property_array_set_checked,
    _top_level_symbol,
    _nrn_object_new,
    _PACKAGE,
    symbol_array_dims,
)
from . import api as _api
from . import _check
from .nrnref import (
    NrnArrayPropertyRef,
    NrnHocTemplateStrRef,
    NrnHocTemplateVarRef,
    NrnObjectPropertyRef,
    NrnRef,
    NrnMatrixElementRef,
    NrnVectorElementRef,
    _require_pointer_source,
    refuse_pickle,
    _array_index,
    _subscripts,
)
from .utils import (
    _HocFunction,
    _is_python_object_arg,
    _NO_SEC,
    _check_sec_kwarg,
    _check_segment_arg,
    _segment_beside,
    _name_error,
    _wrap_owned_object,
    FuncWrapper,
    HocName,
    READ_ONLY_METHODS,
    _drop_return_slot,
    _pop_pushed_section,
    _return_slot_pop,
    _try_wrap_point_nmodlrandom,
    class_symbol,
    is_located_point_process_class,
    _BUILTINS_NON_PP,
    _IS_POINT_PROCESS,
    is_point_process_class,
    list_functions,
    list_methods,
    prefer_python_names,
    python_names,
    _PythonObjectArg,
)
from . import utils as _utils
from . import _release


# ---------------------------------------------------------------------------
# Metaclass — _HocClassMeta
# ---------------------------------------------------------------------------


class _HocClassMeta(type):
    """Metaclass for HOC-wrapper classes.

    Provides ``Cls[i]`` indexing into the live HOC List of instances of
    the class: ``n.IClamp[0]`` is the first IClamp in the model,
    ``n.IClamp[-1]`` the most recent.

    This is a metaclass, not a proxy around the class, so ``n.IClamp``
    itself is the dynamic class: callable via ``type.__call__`` ->
    ``Object.__init__`` and subclassable in plain Python
    (``class MyIClamp(n.IClamp): ...``) without ``neuron.hclass()``.
    """

    def __new__(mcls, name, bases, namespace, **kwargs):
        hoc_name = namespace.get("_hoc_class_name")
        if hoc_name:
            namespace["__doc__"] = _ClassDoc(hoc_name, namespace.get("__doc__"))
        return super().__new__(mcls, name, bases, namespace, **kwargs)

    def __dir__(cls):
        # Without the HocNames; tab completion asks for it. Section, Segment and
        # Mechanism cannot: a metaclass there refuses class C(Section, ABC).
        return sorted(python_names(cls))

    @property
    def __doc__(cls):
        # pydoc uses object.__getattribute__ on classes, bypassing the class's
        # own descriptor lookup. A metaclass property serves that path too.
        doc = vars(cls).get("__doc__")
        return doc.__get__(None, cls) if isinstance(doc, _ClassDoc) else doc

    @__doc__.setter
    def __doc__(cls, value):
        # Bypass this property's setter while updating the actual class dict,
        # so an explicit override is also visible on instances.
        type.__dict__["__doc__"].__set__(cls, value)

    def __getitem__(cls, index):
        # Base Object has no HOC counterpart, so it is not indexable.
        # NEURON.__getattr__ sets _hoc_class_name on dynamic classes; List,
        # Vector and SectionList set it explicitly.
        class_name = getattr(cls, "_hoc_class_name", None)
        if class_name is None:
            raise TypeError(
                f"class {cls.__name__!r} cannot be indexed — no HOC class bound"
            )

        # List(name) is allocation-ordered, not object_id-ordered. A negative
        # index sorts by object_id; a positive index matches object_id, like
        # real NEURON's h.IClamp[i].
        n = _PACKAGE._n
        lst = n.List(class_name)
        count = int(lst.count())
        if count == 0:
            raise IndexError(f"{class_name}[{index}]: no instances exist")
        if index < 0:
            ids = []
            for i in range(count):
                obj = lst.object(i)
                ids.append((int(n.object_id(obj, 1)), i))
            ids.sort()
            if -index > len(ids):
                raise IndexError(f"{class_name}[{index}] out of range")
            _, list_idx = ids[index]
            return lst.object(list_idx)
        # O(n) scan — object_ids are not contiguous positions.
        for i in range(count):
            obj = lst.object(i)
            if int(n.object_id(obj, 1)) == index:
                return obj
        raise IndexError(f"{class_name}[{index}] not found")


def _sectionlist_members(arg):
    """The Sections of a SectionList(iterable) argument, checked as NEURON does
    before the list exists. A HOC Object is not a Python iterable to NEURON."""

    if (
        isinstance(arg, (Object, str, bytes))
        or arg is None
        or not isinstance(arg, collections.abc.Iterable)
    ):
        raise RuntimeError("hoc_execerror: argument must be a Python iterable")
    members = list(arg)
    if not all(isinstance(member, _PACKAGE.sections.Section) for member in members):
        raise RuntimeError("hoc_execerror: iterable must contain only Section objects")
    return members


_TEMPLATE_SYMBOLS = {}  # class name -> its Symbol*, of a class made once


def _construct_hoc_object(wrapper, class_name, args, sec=None):
    """Create the HOC object backing a user-side construction call, and make
    it *wrapper*'s ``_obj`` before the caller releases HOC_LOCK.

    Returns ``(obj_ptr, post_init)``; call ``post_init``, unless None, with the
    initialized wrapper. Some classes take Python idioms that do not match the
    HOC constructor, such as Vector(iterable) and SectionList(iterable). Their
    args are rewritten here and the rest is finished by ``post_init``. All
    other args pass straight through.

    Called from ``Object._construct`` for direct construction
    (``n.IClamp(seg)``, ``MyIClamp(seg)``). ``Object._wrap`` does not use it.
    """

    # Vector(), Vector(n) and Vector(n, x) for an exact int n and an exact int
    # or float x: no rewrite and no check below applies, and a built-in
    # class's symbol is never renamed.
    plain = (
        class_name == "Vector"
        and sec is None
        and len(args) < 3
        and (not args or args[0].__class__ is int)
        and (len(args) < 2 or args[1].__class__ is float or args[1].__class__ is int)
    )
    initing_to_list_arg = None
    initing_sectionlist = None
    rvp_ends = ()
    args_for_push = args

    if class_name == "RangeVarPlot" and len(args) > 1:
        # RangeVarPlot(expr, seg0, seg1): core reads each end as an x on the
        # accessed section, or a segment object through a hook only NEURON's
        # module installs. One section push cannot carry two ends, so set them
        # with begin()/end() after construction, as HOC code does.

        if len(args) == 3:
            expr, a, b = args
            if isinstance(a, _PACKAGE.sections.Segment):
                args = (expr, a, _segment_beside(b, sec))
            elif isinstance(b, _PACKAGE.sections.Segment):
                args = (expr, _segment_beside(a, sec), b)
            args_for_push = args
        if all(isinstance(a, _PACKAGE.sections.Segment) for a in args[1:3]):
            rvp_ends = tuple(args[1:3])
            for seg in rvp_ends:
                _check_segment_arg(seg)
            args_for_push = args[:1]
            args = args_for_push
    if class_name == "SectionRef":
        # SectionRef(sec) reads its Section through nrn_secarg too.
        args, sec = _section_arg_as_sec(args, sec)
        args_for_push = args
    if (
        class_name == "Vector"
        and len(args) == 1
        and type(args[0]) not in (int, float)
        and isinstance(args[0], collections.abc.Iterable)
        and not isinstance(args[0], str)
    ):
        # n.Vector([1, 2, 3]) → HOC Vector(3), then one copy into its data.
        initing_to_list_arg = _vector_values(args[0])
        args_for_push = (len(initing_to_list_arg),)
    elif (
        class_name == "Vector"
        and len(args) == 1
        and type(args[0]) not in (int, float)
        and _unreadable_vector_source(args[0])
    ):
        # Core reads a PythonObject argument through nrnpy_vec_from_python, a
        # hook only NEURON's module installs; without it core says "Python not
        # available". Give NEURON's error instead.
        raise RuntimeError(
            f"hoc_execerror: {type(args[0]).__name__} does not support the "
            "Python Sequence or Iterator protocol"
        )
    elif class_name == "SectionList" and args:
        # n.SectionList([s1, s2]) → empty HOC SectionList + later append().
        initing_sectionlist = _sectionlist_members(args[0])
        args_for_push = ()

    # Check liveness before any push: a section deleted through HOC (e.g.
    # n.IClamp(dead_seg)) makes nrn_object_new SIGABRT. This guards sec=;
    # a point process's location is checked by _check_location_arg, any
    # other Segment arg's section in utils._push_args.
    if sec is not None:
        _check_sec_kwarg(sec)
    if args_for_push and not plain and is_located_point_process_class(class_name):
        _check_location_arg(args_for_push[0])
    # Pushes are recorded before they happen, in *pushed* ([count, rollback],
    # see utils._push_args) and *pushed_sec*, because an interrupt can land
    # after any call returns, including a push or _push_args itself (gap-84).
    pushed = [0]
    pushed_sec = None
    result = ctypes.c_void_p()
    is_template = True  # an unknown class may run HOC too
    try:
        use_sec = sec
        if args_for_push:
            temp_strs, seg_sec = _utils._push_args(args_for_push, pushed)
            # A Segment's section wins over sec=, as it is pushed last.
            if seg_sec is not None:
                use_sec = seg_sec
        if use_sec is not None:
            pushed_sec = [use_sec._sec]
            _nrn_section_push(pushed_sec[0])
        # A template is never redefined or freed (hoc_begintemplate), so its
        # symbol is kept once found. A KSChan point process's is renamed in
        # place (ks.name()), and a new KSChan can take the old name: once one
        # has done so (sections.KSCHAN_SEEN, gap-94) the name is checked: a
        # class that now has the name wins, and with none the kept symbol is
        # the class this one was made from (a class held across the rename
        # builds the renamed channel, as NEURON's does).
        sym = _TEMPLATE_SYMBOLS.get(class_name)
        if not sym:
            sym = class_symbol(class_name)
        elif (
            not plain
            and _PACKAGE.sections.KSCHAN_SEEN[0]
            and _nrn_symbol_name(sym) != class_name.encode("utf-8")
        ):
            sym = class_symbol(class_name) or sym
        if not sym:
            raise LookupError(f"no HOC class named {class_name!r}")
        # Asked before the object exists: the first ask for a class runs HOC,
        # and an exception (a KeyboardInterrupt) after nrn_object_new would
        # leave the object with no owner.
        is_template = not plain and _is_hoc_template(class_name)
        _TEMPLATE_SYMBOLS[class_name] = sym
        _nrn_object_new(sym, len(args_for_push), result, _ERR_BUFS[_HOC_DEPTH[0]][0])
        # The wrapper owns it from here, and releases it in __del__: an
        # interrupt from now on, or as the caller leaves the lock, leaks nothing.
        object.__setattr__(wrapper, "_obj", result.value)
    except BaseException:
        if result.value:
            # An interrupt after the core took the arguments and returned the
            # object: release the object, unless the wrapper took it. Popping
            # the arguments would throw.
            try:
                owner = object.__getattribute__(wrapper, "_obj")
            except AttributeError:  # a new wrapper's slot is not set yet
                owner = None
            if owner != result.value:
                _api._nrn_object_unref(result.value)
        elif pushed[0]:
            # Not called yet, or nrn_object_new_nothrow failed and restored
            # the args. Pop them or repeated failures hit "Stack too deep"
            # (gap-56); again if an interrupt stops the first pass.
            try:
                _utils._pop_args(pushed)
            finally:
                if pushed[0]:
                    _utils._pop_args(pushed)

        _PACKAGE._raise_pending_callback_exc()
        raise
    finally:
        if pushed_sec:
            try:
                _pop_pushed_section(pushed_sec)
            finally:
                if pushed_sec:  # interrupted before the pop
                    _pop_pushed_section(pushed_sec)
        if is_template:
            # A template's init() is HOC: it can uninsert mechanisms or delete
            # sections, so the caches the epoch guards (allsec, Mechanism
            # wrappers) must check again. Only a class's first construction
            # moved it before (gap-68).

            _PACKAGE._bump_model_epoch()

    if initing_to_list_arg is None and initing_sectionlist is None and not rvp_ends:
        return result.value, None  # nothing to finish

    def post_init(wrapper):
        if initing_to_list_arg is not None:
            _copy_into_vector(wrapper, initing_to_list_arg)
        if initing_sectionlist is not None:
            for s in initing_sectionlist:
                wrapper.append(sec=s)
        for method, seg in zip(("begin", "end"), rvp_ends):
            getattr(wrapper, method)(seg.x, sec=seg.sec)

    return result.value, post_init


# (class name, member name) -> _MethodPlan of a callable member (Object.__getattr__).
_METHOD_PLANS = {}


class _MethodPlan:
    """What a call of a HOC method needs that does not change per object or per
    call. Valid while *methods*, the class's cached member table, is the one it
    was made from (utils.forget_class replaces it)."""

    def __init__(self, obj, methods, name, original_name, type_, scalar):
        cls = obj._class_name
        self.methods = methods
        self.type = type_
        self.name = name
        self.encoded = name.encode("utf-8")
        self.scalar = scalar  # a double property, not an array or a method
        # The member's Symbol*: a template cannot be redefined or freed
        # (hoc_begintemplate refuses, hoc_oop.cpp), so its symbol table and
        # the symbols in it stay for the life of the process.
        self.sym = _nrn_method_symbol(obj._obj, self.encoded)
        self.qualified = f"{cls}.{original_name}"
        self.doc = f"NEURON object method: {self.qualified}()"
        self.doc_key = f"{cls}.{name}"
        self.bumps = name not in READ_ONLY_METHODS.get(cls, ())
        self.special = _special_method(cls, name)
        # Built-in classes cannot be redefined, so asked once per class.
        self.builtin = type_ == TYPES.FUNCTION and _object_is_builtin_class(obj._obj)
        self.bound_cls = _VectorMethod if cls == "Vector" else _BoundMethod
        self.pc_python = False
        if cls == "ParallelContext":
            from .parallel import PYTHON_METHODS

            self.pc_python = name in PYTHON_METHODS


def _special_method(cls, name):
    """What method_func does for a method that takes more than pushed
    arguments, or None: decided once per plan, not per call."""
    if cls == "Vector" and name == "size":
        return "size"
    if name in _PC_RAW_ARG_METHODS and cls == "ParallelContext":
        # NEURON's py_allgather/py_gather/py_broadcast read the raw Python
        # argument, so 5 stays an int; pass it as a PythonObject instead of a
        # HOC double.
        return "python_arg"
    if name in _SECTION_ARG_METHODS.get(cls, ()):
        return "section_arg"
    if name == "loc" and is_located_point_process_class(cls):
        return "loc"
    # Python sections cannot be unnamed or renamed: core refuses for
    # Python-owned sections (secref.cpp), which myneuron's are not in core
    # until sections get a public owner (nrn fix 3).
    return "rename" if cls == "SectionRef" and name in ("unname", "rename") else None


def _remember_plan(obj, methods, asked, name, original_name, type_, scalar=False):
    """The _MethodPlan of the member *asked* for, found in *methods* as *name*,
    kept for the next access when it is a double property or a method of a known
    kind (a type code not yet known, such as a point process's RANDOM before
    RANGEOBJ is, always takes the full path)."""
    plan = _MethodPlan(obj, methods, name, original_name, type_, scalar)
    call_types = (
        TYPES.FUNCTION,
        TYPES.PROCEDURE,
        TYPES.METHOD_OBFUNC,
        TYPES.OBFUNCTION,
        TYPES.METHOD_STRFUNC,
    )
    # Not a KSChan's per-object Mapping, nor a property named _x: __setattr__
    # keeps underscore names for itself, read first or not.
    if type(methods) is dict and (
        (scalar and not asked.startswith("_")) or type_ in call_types
    ):
        _METHOD_PLANS[obj._class_name, asked] = plan
    return plan


def _get_scalar(self, plan):
    self._check_located()
    if plan.type == TYPES.VAR:
        return _read_hoc_template_var(self, plan.name)
    return _property_get_checked(self._obj, plan.encoded)


def _set_scalar(self, plan, val):
    if type(val) is not float and type(val) is not int:
        # User code in the conversion may delete the section: convert, then
        # check.
        val = _to_double(val, TypeError)
    self._check_located()
    if plan.type == TYPES.VAR:
        _write_hoc_template_var(self, plan.name, val)
    else:
        _property_set_checked(self._obj, plan.encoded, val)


def method_func(bound, /, *args, sec=_NO_SEC, **kwargs):
    if kwargs:
        raise RuntimeError("invalid keyword argument")  # as FuncWrapper.__call__
    if sec is _NO_SEC:
        sec = None
    elif sec is None:
        raise TypeError("sec is not a Section")
    self, plan = bound._self, bound._plan
    # v_size and vector_capacity both read Vect::size(), even with spare
    # buffer space. Like Vector.__len__, this single read has no HOC state.
    # Leave arguments, return hints and pending work to normal dispatch.
    if (
        plan.special == "size"
        and not args
        and sec is None
        and not _hoc_return_type_code.value
        and _PACKAGE._pending_callback_exc is None
        and _PACKAGE._praxis_saved_stoprun[0] is None
        and not _AFTER_HOC
    ):
        return _nrn_vector_capacity(self._obj)
    # hoc_locked, inline: its frame cost ~0.2 us a call.
    with HOC_LOCK:
        depth = _HOC_DEPTH[0]  # set and restored as in nrn_func
        try:
            _HOC_DEPTH[0] = depth + 1
            type_ = plan.type
            special = plan.special
            if special is not None:
                if special == "rename":
                    try:
                        ref_sec = _steer_sectionref(self, "sec")
                    except RuntimeError:
                        ref_sec = None

                    if (
                        ref_sec is not None
                        and ref_sec._sec in _PACKAGE.sections.PYTHON_SECTIONS
                    ):
                        return 0.0
                elif special == "python_arg" and args:
                    args = (_PythonObjectArg(args[0]),) + args[1:]
                elif special == "section_arg":
                    args, sec = _section_arg_as_sec(args, sec, plan.name == "remove")
            obj = self._obj
            # Liveness check before pushing (see utils._push_args).
            if sec is not None:
                _check_sec_kwarg(sec)
            if special == "loc" and args:
                _check_location_arg(args[0])
            # Recorded before each push; see _construct_hoc_object.
            pushed = [0]
            pushed_sec = None
            narg = len(args)
            # One buffer per HOC call depth, shared with top-level calls
            # (api._ERR_BUFS); this call is one level deeper than any in flight.
            _err_buf, _err_ptr = _ERR_BUFS[depth + 1]
            _err_buf[0] = b"\x01"  # the call clears it
            try:
                # No arguments: nothing to push, and pushed stays [0].
                use_sec = sec
                if args:
                    temp_strs, seg_sec = _utils._push_args(args, pushed)
                    if seg_sec is not None:
                        use_sec = seg_sec
                if use_sec is not None:
                    pushed_sec = [use_sec._sec]
                    _nrn_section_push(pushed_sec[0])
                # Reset the return-type hint so an earlier call's value cannot leak in
                # (real NEURON's fcall does too).
                _hoc_return_type_code.value = 0
                ret = _nrn_method_call(
                    obj,
                    plan.sym,
                    _C_INTS[narg] if narg < 16 else narg,
                    _err_ptr,
                    _ERR_BUF_SIZE_C,
                )

                if plan.bumps:  # not utils.READ_ONLY_METHODS
                    _PACKAGE._bump_model_epoch()
                if ret:
                    # A failed nothrow call restores the args (gap-56).
                    _utils._pop_args(pushed)
                    failed, _err_buf = _err_buf, None  # no result
                    _check_nrn_error(ret, failed)
                # Each branch marks the result popped right before its raw pop: on
                # Python 3.10 a taken jump can take an interrupt, and a Python pop
                # wrapper's entry can too.
                if type_ == TYPES.FUNCTION:
                    _err_buf = None
                    val = _nrn_double_pop()
                    # A built-in method returning int/bool set the hint. Trust it only
                    # for built-in classes; then reset.
                    code = _hoc_return_type_code.value
                    result = val
                    if code:
                        _hoc_return_type_code.value = 0
                        if plan.builtin:
                            if code == 1:
                                result = int(val)
                            elif code == 2:
                                result = bool(val)
                elif type_ == TYPES.METHOD_OBFUNC or type_ == TYPES.OBFUNCTION:
                    _err_buf = None
                    result = _wrap_owned_object(_api._nrn_object_pop())
                elif type_ == TYPES.METHOD_STRFUNC:
                    _err_buf = None
                    result = _api._decode_hoc_string(_api._nrn_str_pop0())
                elif type_ == TYPES.PROCEDURE:
                    # A template proc: hoc_call_ob_proc drops its 0.0 sentinel
                    # (hoc_nopop) and NEURON returns 0.0.
                    _err_buf = None
                    result = 0.0
                else:
                    _err_buf = None
                    warnings.warn(f"Ignoring unknown return type {type_}")
                    result = None
                # Raise a callback's pending exception here (e.g. a raising
                # FInitializeHandler fired by finitialize()), after popping the return
                # value, or failed callbacks leak operand-stack slots.
                if (
                    _PACKAGE._pending_callback_exc is not None
                    or _PACKAGE._praxis_saved_stoprun[0] is not None
                ):
                    _PACKAGE._raise_pending_callback_exc()
                return result
            except BaseException:
                # A template proc leaves no result: core drops its sentinel.
                _drop_return_slot(
                    _err_buf,
                    None if type_ == TYPES.PROCEDURE else _return_slot_pop(type_),
                    pushed,
                )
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


# The callable ``obj.name``: method_func is its __call__, so a call runs no
# functools.partial or FuncWrapper.__call__ frame in front of it.
class _BoundMethod(FuncWrapper):
    __slots__ = ("_self", "_plan")
    # A class body sets __doc__ itself; keep FuncWrapper's help-text property.
    __doc__ = FuncWrapper.__dict__["__doc__"]
    # inspect.signature's answer stays FuncWrapper's (and NEURON's).
    __signature__ = _HocFunction.__signature__
    __call__ = method_func


# A Vector's uncalled method. NEURON's is a HocObject of the Vector, so
# np.asarray(v.size) reads the Vector's data.
class _VectorMethod(_BoundMethod):
    __slots__ = ()
    __doc__ = FuncWrapper.__dict__["__doc__"]

    @property
    def __array_interface__(self):
        return self._self.__array_interface__


def _bound_method(self, plan):
    """Bind a fresh callable without caching a reference to its owner."""
    bound = object.__new__(plan.bound_cls)
    bound._self = self
    bound._plan = plan
    bound._name = plan.qualified
    bound._doc = bound._key = None
    bound._doc_key = plan.doc_key
    bound._fallback_doc = plan.doc
    if plan.pc_python:
        from .parallel import python_method

        return FuncWrapper(
            python_method(self, plan.name, bound),
            plan.qualified,
            plan.doc,
            doc_key=plan.doc_key,
        )
    return bound


# ---------------------------------------------------------------------------
# Base wrapper class
# ---------------------------------------------------------------------------


def _instance_hname(self):
    idx = int(_PACKAGE._n.object_id(self, 1))
    return f"{self._class_name}[{idx}]"


def _member_hides_helper(instance, name):
    """True if HOC member *name* of *instance* hides the Python helper of that
    name (same, hname, hocobjptr, baseattr, ref).

    NEURON looks an attribute of a template or point-process object up in HOC
    first, so a template's `public same` is that member. A Python subclass
    instance's attribute is looked up on its Python type first
    (hocobj_getattro), where NEURON's helpers are; ref is not one of them.
    """
    try:
        methods = object.__getattribute__(instance, "_methods")
    except AttributeError:
        return False
    if name not in methods:
        return False
    return name == "ref" or "_hoc_class_name" in type(instance).__dict__


class _Helper:
    """A Python helper method of Object that a HOC member of the same name
    hides (_member_hides_helper)."""

    def __init__(self, func):
        functools.update_wrapper(self, func)
        self._func = func

    def __get__(self, instance, owner=None):
        if instance is None:
            return self._func
        name = self._func.__name__
        if _member_hides_helper(instance, name):
            return Object.__getattr__(instance, name)
        return types.MethodType(self._func, instance)


class _Hname:
    """``obj.hname()`` is ``"A[0]"``. On a template or point-process class,
    ``A.hname()`` is ``"A()"``: those classes are HocObject instances in NEURON
    (neuron.hclass names its class from it). Built-in C++ classes are Python
    types there, so ``Vector.hname()`` stays an unbound method.
    """

    def __get__(self, instance, owner):
        if instance is not None:
            if _member_hides_helper(instance, "hname"):
                return Object.__getattr__(instance, "hname")
            return types.MethodType(_instance_hname, instance)
        from ._facades import _is_python_type

        name = getattr(owner, "_hoc_class_name", None)
        if name is None or _is_python_type(None, owner):
            return _instance_hname
        return lambda: f"{name}()"


# Under nrniv -python the legacy module still makes its own HocObjects for HOC
# objects it hands to Python (a HOC call of a Python method passes them as
# arguments). _facades.install sets this to that type so they compare equal to
# this interface's wrappers of the same HOC object, as two legacy wrappers do.
_LEGACY_OBJECT_TYPE = None

# HOC class name -> whether freeing an instance can delete sections (user
# templates can, built-in classes cannot). Filled by Object.__del__.
_MAY_OWN_SECTIONS = {}
# Class name -> True if it is a HOC template, False if a C++ class (built in
# or from a MOD file, including one loaded later with nrn_load_dll).
_IS_HOC_TEMPLATE = {}


def _is_hoc_template(class_name):
    """True unless *class_name* is a C++ class (Vector, List, IClamp, ExpSyn).

    A HOC template's init() and its destruction run HOC code, which can
    remove mechanisms or delete sections. Decided by the class symbol's
    subtype; the class-id test (_object_is_builtin_class) counts a MOD class
    loaded after startup as a template.
    """
    known = _IS_HOC_TEMPLATE.get(class_name)
    if known is None:
        sym = class_symbol(class_name) if class_name else None
        if not sym:
            return True  # unknown class: assume it may
        known = int(_nrn_symbol_subtype(sym)) != TYPES.CPLUSOBJECT
        _IS_HOC_TEMPLATE[class_name] = known
    return known


def _may_own_sections(class_name):
    """True if freeing an object of *class_name* can delete sections: a HOC
    template, or a List, which can hold the last reference to template
    cells."""
    return class_name == "List" or _is_hoc_template(class_name)


def _other_hoc_pointer(other):
    """The HOC object address of a wrapper from either module, or None."""
    if isinstance(other, Object):
        return other._obj
    if _LEGACY_OBJECT_TYPE is not None and isinstance(other, _LEGACY_OBJECT_TYPE):
        try:
            return other.hocobjptr()
        except Exception:  # h, references and other non-objects
            return None
    return None


def _defined_in(namespaces, name):
    """Whether a Python subclass of a HOC class, or a mixin, has its own *name*:
    an assignment then goes there, as in NEURON. An empty slot does not count."""
    for names in namespaces:
        if name in names:
            return not isinstance(names[name], (HocName, types.MemberDescriptorType))
    return False


def _object_order(obj, other, compare):
    # NEURON's hocobj_richcmp: wrappers order by HOC object address, and
    # any other object by its own address; a reference is incomparable.
    if isinstance(other, (NrnRef, _utils.FuncWrapper)):
        raise TypeError("this comparison is undefined")
    pointer = _other_hoc_pointer(other)
    return compare(obj._obj or 0, id(other) if pointer is None else pointer)


class _UndefinedHocName(LookupError, AttributeError):
    """Assignment of a name that is not a member of a template or
    point-process object.

    NEURON raises LookupError ("'x' is not a defined hoc variable name."), and
    neuron.Wrapper.__setattr__ relies on it to keep such a name on the
    wrapper. It is also an AttributeError, which this interface raised before.
    """


def _unknown_name_error(obj, name):
    """What NEURON raises for ``obj.name = value`` when *name* is not a member.

    The built-in classes NEURON exposes as Python types (Vector, NetCon, ...)
    take the assignment through Python's generic setattr, which raises
    AttributeError; template and point-process objects are plain HocObjects
    there, which raise LookupError.
    """
    from ._facades import _is_python_type

    if _is_python_type(None, type(obj)):
        message = (
            f"'{HOC_CLASS_MODULE}.{obj._class_name}' object has no attribute '{name}'"
        )
        return _name_error(AttributeError, name, message)
    return _name_error(
        _UndefinedHocName, name, f"'{name}' is not a defined hoc variable name."
    )


def _object_may_own(obj, class_name):
    """Whether freeing *obj* can delete sections, which allsec() would not
    otherwise notice. A built-in class (Vector, IClamp, ...) owns none, and
    moving the model epoch for every one would make each allsec() regather.
    Decided per class, before the unref (it reads the object's template)."""
    may_own = _MAY_OWN_SECTIONS.get(class_name)
    if may_own is None:
        if class_name is None:
            may_own = not _object_is_builtin_class(obj)
        else:
            may_own = _may_own_sections(class_name)
            _MAY_OWN_SECTIONS[class_name] = may_own
    return may_own


def _release_hoc_object(arg):
    """Drop an Object wrapper's reference: (obj, whether it may own sections)."""
    obj, may_own = arg
    _api._nrn_object_unref(obj)
    # _hoc_unref_defer: prompt deletion, as when NEURON releases a
    # HocObject wrapper (api.py has the reason).
    _hoc_unref_defer()
    if may_own:
        _PACKAGE._bump_model_epoch()


def _keep_object(wrapper):
    obj = object.__getattribute__(wrapper, "_obj")
    class_name = object.__getattribute__(wrapper, "_class_name")
    _release.keep(wrapper, _release_hoc_object, (obj, _object_may_own(obj, class_name)))


class Object(metaclass=_HocClassMeta):
    """Wraps a HOC object (template instance) — IClamp, Vector, NetCon, etc.

    ``n.<ClassName>`` returns a dynamic subclass minted on first access.
    Construct by calling it (``n.IClamp(soma(0.5))``); Python subclassing
    works (``class MyClamp(n.IClamp): ...``). Attribute access goes to HOC
    template members via ``__getattr__`` / ``__setattr__``.
    """

    # __weakref__: allows weakref.ref(vector) etc.
    # _section_cache is lazy; declared here so the slot descriptor exists
    # before any read.
    __slots__ = (
        "_obj",
        "_class_name",
        "_methods",
        "_section_cache",
        "__nrn_aux",  # PlotShape var or Vector (count view, count, data view, size); write-guarded
        "_nrn_guard",  # unset unless a token releases this wrapper (_release)
        "__weakref__",
    )

    # Set on dynamic subclasses by NEURON.__getattr__; the hand-coded
    # subclasses below set it explicitly. Drives both metaclass indexing
    # (``cls[i]``) and the user-construction path in __init__.
    _hoc_class_name = None
    # In a user's subclass: the __dict__ of each class that is not a HOC class.
    _user_namespaces = ()

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        cls._user_namespaces = tuple(
            vars(base)
            for base in cls.__mro__
            if base is not object and "_hoc_class_name" not in vars(base)
        )
        prefer_python_names(cls)

    def __init__(self, *args, sec=_NO_SEC):
        # User construction only: _hoc_class_name names the template and
        # _construct_hoc_object pushes the args. Code holding a raw HOC obj*
        # wraps it with _wrap. A ctypes.c_void_p argument is a Python object
        # here, as in NEURON; reading it as an obj* segfaulted.
        class_name = type(self)._hoc_class_name
        if class_name is None:
            raise TypeError(
                f"{type(self).__name__} has no bound HOC class — "
                "instantiate via n.<ClassName>(...) or subclass a "
                "class returned by n.<ClassName>."
            )
        if sec is _NO_SEC:
            sec = None
        elif sec is None:
            raise TypeError("sec is not a Section")
        self._construct(class_name, args, sec)

    def _construct(self, class_name, args, sec=None):
        """Make the HOC object of class *class_name* for this wrapper."""
        # hoc_locked, inline. The wrapper owns the object before any step
        # below can fail, as _wrap does: a partly built wrapper releases it in
        # __del__.
        with HOC_LOCK:
            depth = _HOC_DEPTH[0]  # set and restored as in nrn_func
            try:
                _HOC_DEPTH[0] = depth + 1
                obj, post_init = _construct_hoc_object(self, class_name, args, sec)
            finally:
                _HOC_DEPTH[0] = depth
                if _AFTER_HOC and not depth:  # gap-107
                    _run_after_hoc()
        self._init_from_ptr(obj)
        if type(self).__del__ is not _OBJECT_DEL:  # need not call ours
            _keep_object(self)
        if post_init is not None:
            post_init(self)

    @classmethod
    def _wrap(cls, obj):
        """Wrap an existing HOC obj* without the user construction path.

        For internal callers that hold a raw pointer. Bypasses any
        user-defined __init__ on a subclass.
        """
        instance = cls.__new__(cls)
        # Establish ownership before initialization can fail. A partially
        # initialized wrapper then releases the caller-provided ref in __del__.
        object.__setattr__(instance, "_obj", obj)
        instance._init_from_ptr(obj)
        if cls.__del__ is not _OBJECT_DEL:  # need not call ours
            _keep_object(instance)
        return instance

    def _init_from_ptr(self, obj):
        """Populate all slots from an existing HOC obj*.

        Called by both ``__init__`` (user path) and ``_wrap`` (internal path).
        Takes ownership of the caller's reference (nrn_object_new returns
        refcount 1; likewise nrn_object_pop). The caller must not call
        nrn_object_ref, which would double-ref and leak the C object;
        ``__del__`` calls nrn_object_unref.
        """

        # Set slots through bound descriptors so Object.__setattr__ (HOC
        # property checks) is bypassed without object.__setattr__ name lookup.
        _SET_OBJ(self, obj)
        # The class's own name where it is fixed: the wrapper's class was
        # picked by the object's name (_wrap_owned_object) or made the object
        # (__init__). A point process (a KSChan's can be renamed) or a class not
        # yet scanned reads the object's.
        name = type(self)._hoc_class_name
        if name is None or _IS_POINT_PROCESS.get(name) is not False:
            name = _api._nrn_class_name(obj).decode("utf-8")
        _SET_CLS_NAME(self, name)
        methods = (
            _BUILTIN_METHODS.get(name) if list_methods is _REAL_LIST_METHODS else None
        )
        if methods is None:
            methods = list_methods(self)
            if list_methods is _REAL_LIST_METHODS and name in _BUILTINS_NON_PP:
                _BUILTIN_METHODS[name] = methods
        _SET_METHODS(self, methods)
        # Pre-set lazy slots so reads do not fall into __getattr__.
        _SET_SEC_CACHE(self, None)
        _SET_AUX(self, _STALE_AUX)

    def __del__(self, _finalizing=sys.is_finalizing):
        # Reference ownership: see _init_from_ptr.
        # During interpreter teardown meta_path/modules can be None, and
        # importing from .api would crash; a daemon thread stopped there may
        # hold HOC_LOCK. A default argument outlives the module's globals.
        if _finalizing():
            return
        # The guard above covers the common case; libnrniv may still be torn
        # down in pathological atexit orders.
        # A partially initialised Object may have unset slots, which raise
        # AttributeError.
        try:
            obj = self._obj
        except AttributeError:
            obj = None
        if obj is None:
            return
        if type(self).__del__ is not _OBJECT_DEL and _release.has_token(self):
            return  # a subclass __del__ called this; the token releases
        try:
            class_name = self._class_name
        except AttributeError:
            class_name = None
        may_own = _MAY_OWN_SECTIONS.get(class_name)
        if may_own is None:
            may_own = _object_may_own(obj, class_name)
        if _release.IN_GC[0]:  # later finalizers of the pass may use this
            _release.defer(self, _release_hoc_object, (obj, may_own))
            return
        # _release_hoc_object, inline: nothing runs before the unref
        _api._nrn_object_unref(obj)
        _hoc_unref_defer()  # prompt deletion (api.py has the reason)
        if may_own:
            _PACKAGE._bump_model_epoch()

    hname = _Hname()

    @_Helper
    def baseattr(self, name):
        """Look up *name* on the HOC side, ignoring Python-level overrides.

        Real NEURON's `HocObject.baseattr(name)` is literally
        `hocobj_getattr(self, name)` (nrnpy_hoc.cpp:1410-1416). It bypasses
        a Python subclass that shadows a HOC attribute with a property,
        descriptor or instance `__dict__` entry. HOC dispatch lives in
        `Object.__getattr__`, which Python only calls when normal lookup
        misses, so this calls it directly. It uses `Object.__getattr__`, not
        `type(self).__getattr__`, so subclasses can override `__getattr__`
        for non-HOC reasons.
        """
        if type(self).__dictoffset__:
            # A subclass instance usually stores the result (self.bp =
            # self.baseattr("p")). Bind it to a plain wrapper of the same HOC
            # object, as NEURON's result refers to the HOC object only:
            # bound to self it would be a reference cycle, and the object
            # would outlive its last Python reference until a collection.
            _nrn_object_ref(self._obj)
            return Object.__getattr__(_wrap_owned_object(self._obj), name)
        return Object.__getattr__(self, name)

    def __repr__(self):
        return _instance_hname(self)

    def __str__(self):
        return _instance_hname(self)

    @_Helper
    def same(self, other):
        """Return True if *other* wraps the same underlying HOC object."""
        pointer = _other_hoc_pointer(other)
        return pointer is not None and self._obj == pointer

    def __eq__(self, other):
        # Wrappers of the same HOC object compare equal, as in real NEURON's
        # tp_richcompare (a Vector round-tripped through a List is a new
        # wrapper). NotImplemented for non-Object lets Python try the other
        # side's __eq__, then fall back to False.
        pointer = _other_hoc_pointer(other)
        if pointer is None:
            return NotImplemented
        return self._obj == pointer

    def __ne__(self, other):
        result = self.__eq__(other)
        if result is NotImplemented:
            return result
        return not result

    def __hash__(self):
        # Must stay consistent with __eq__: same pointer => same hash.
        return hash(self._obj) if self._obj else 0

    def __lt__(self, other):
        return _object_order(self, other, operator.lt)

    def __le__(self, other):
        return _object_order(self, other, operator.le)

    def __gt__(self, other):
        return _object_order(self, other, operator.gt)

    def __ge__(self, other):
        return _object_order(self, other, operator.ge)

    def __copy__(self):
        """Reject copying HOC objects other than Vector.

        Real NEURON only exposes Python's copy protocol for Vector.  Letting
        ``copy.copy`` fall back to the wrapper's slots would duplicate the
        owned native pointer without taking a native reference, so the two
        wrappers would race to unref the same object.
        """
        raise TypeError("HocObject: Only Vector instance can be pickled")

    def __deepcopy__(self, memo):
        """Reject deepcopy for HOC objects other than Vector."""
        raise TypeError("HocObject: Only Vector instance can be pickled")

    def __reduce_ex__(self, protocol):
        """Reject pickling HOC objects other than Vector.

        The default would pickle the wrapper's slots, the native pointer
        among them, and the copy would unref an object it holds no
        reference to. A subclass that defines __reduce__ says how to rebuild
        itself, as neuron.HocBaseObject subclasses do.
        """
        if type(self).__reduce__ is not object.__reduce__:
            return self.__reduce__()
        raise TypeError("HocObject: Only Vector instance can be pickled")

    @property
    def _plotshape_var(self):
        if self._class_name != "PlotShape":
            return None
        val = self.__nrn_aux
        return None if val is _STALE_AUX else val

    @_plotshape_var.setter
    def _plotshape_var(self, val):
        if self._class_name != "PlotShape":
            raise AttributeError("'_plotshape_var' is only valid on PlotShape")
        _SET_AUX(self, _STALE_AUX if val is None else val)

    def _plotshape_variable(self, *args):
        """PlotShape.variable: a string goes to HOC, a Python object stays here."""
        if args and not isinstance(args[0], (str, int, float, Object, type(None))):
            self._plotshape_var = args[0]
            return 1.0
        self._plotshape_var = None
        return self._hoc_variable(*args)

    @_Helper
    def hocobjptr(self):
        """Return the raw C pointer to the underlying HOC object as an int."""
        return int(self._obj) if self._obj is not None else 0

    @_Helper
    def ref(self, name, idx=None):
        """Reference to variable member *name*, or to element *idx* of an
        array member (``obj.ref("amp", idx=0)``), as ``obj._ref_<name>``. A
        HOC member named ref (``VBox.ref(obj)``) hides it."""
        return self._property_ref(name, idx=idx)

    def _property_ref(self, name, idx=None):
        """``obj._ref_<name>``, or element *idx* of array member *name*.

        Only a double, a strdef or a StringFunctions alias has a reference,
        as in NEURON. The property-pointer functions would read any other
        name (a func, an objref, a name that is not a member) as a double and
        segfault.
        """
        methods = self._methods
        if name == "delay" and "del" in methods:
            name = "del"  # Python keyword; NEURON's getsym maps it the same way
        member = methods.get(name)
        if member is None:
            # A StringFunctions alias resolves through HOC (see _alias_ref).
            alias = _alias_ref(self, name) if idx is None else None
            if alias is not None:
                return alias
            raise AttributeError(
                f"'{self._class_name}' object has no property or alias "
                f"'{name}' to reference"
            )
        _type = member[0]
        if _type == TYPES.STRING:
            if idx is not None:
                raise TypeError(f"strdef '{name}' does not take an index")
            return NrnHocTemplateStrRef(self, name)
        if _type not in (TYPES.VAR, TYPES.RANGEVAR):
            raise TypeError(
                f"Hoc pointer error, {name} is not a hoc variable or range "
                "variable or strdef"
            )
        if idx is not None:
            idx = operator.index(idx)  # kept by the reference; can run Python
        self._check_located()
        name_encoded = name.encode("utf-8")
        sym = _nrn_method_symbol(self._obj, name_encoded)
        is_array = _nrn_symbol_is_array(sym)
        if not is_array and idx is not None:
            raise TypeError(f"scalar property '{name}' does not take an index")
        if is_array:
            rows = None
            if self._class_name == "Matrix" and name == "x":
                rows = _MatrixX(self, ref=True)
            elif _type == TYPES.VAR and len(symbol_array_dims(sym)) > 1:
                rows = _MemberArray(self, name, symbol_array_dims(sym), ref=True)
            if rows is not None:
                return rows if idx is None else rows[idx]
            if idx is None:
                # obj._ref_<array>: [i] gives element i, as NEURON's array pointer.
                return NrnArrayPropertyRef(self, name, self._array_size(name, sym))
            if self._class_name == "Vector" and name == "x":
                return NrnVectorElementRef(self, idx)
            size = self._array_size(name, sym)
            if not 0 <= idx < size:
                raise IndexError(f"index {idx} out of range [0, {size}) for {name}")
        if _type == TYPES.VAR:
            return NrnHocTemplateVarRef(self, name, idx=idx)
        return NrnObjectPropertyRef(self, name_encoded, idx)

    def _array_size(self, name, sym):
        """Length of array member *name* (symbol *sym*) of this object.

        The symbol keeps the length last set for it. A Vector's x has the
        Vector's size, and a NetCon's weight one element per NET_RECEIVE
        argument of its target (wcnt()), which differ between objects.
        """
        if self._class_name == "Vector" and name == "x":
            return int(_nrn_vector_capacity(self._obj))
        if self._class_name == "NetCon" and name == "weight":
            return int(self.wcnt())
        return int(_nrn_symbol_array_length(sym))

    def _template_section_entry(self, name):
        """The kept lookup of template section (or section array) *name*.

        NEURON reads the section with component() (nrnpy_hoc.cpp), which the
        C API lacks, so a lookup costs a HOC parse and its result is kept. A
        proc of the template can run `create` again (morphology loaders,
        Import3d's instantiate()), which deletes the sections and makes new
        ones; the kept section (for an array, its first element) is then no
        longer in the model, and the lookup runs again.
        """
        cache = self._section_cache
        if cache is None:
            cache = {}
            object.__setattr__(self, "_section_cache", cache)
        entry = cache.get(name)
        if entry is not None and entry.alive():
            return entry
        sym = _nrn_method_symbol(self._obj, name.encode("utf-8"))
        if _nrn_symbol_is_array(sym):
            # `create dend[N]`: subscriptable proxy (real NEURON returns a
            # HocObject array).
            entry = _SectionArrayEntry(self, name, sym)
        else:
            entry = _SectionEntry(_resolve_template_section(self, name, idx=None))
        cache[name] = entry
        return entry

    def __dir__(self):
        # `del` is a valid HOC field name (IClamp.del, AlphaSynapse.del)
        # but a Python keyword; expose it as `delay` in dir() and dispatch.
        methods = set(self._methods)
        if _api._nrn_symbol_is_public is not None and self._obj:
            methods = {name for name in methods if self._is_public(name)}
        if "del" in methods:
            methods.discard("del")
            methods.add("delay")
        # A template's own name is in its symbol list, and NEURON has no ref.
        methods.discard(self._class_name)
        # Include the Python-side helpers (hname, same, hocobjptr) and
        # subclass (Vector, List, SectionList) entries.
        for klass in type(self).__mro__:
            if klass is object:
                continue
            for name, value in klass.__dict__.items():
                # ref is this interface's helper, but a subclass may define it.
                if (
                    not name.startswith("_")
                    and (klass is not Object or name != "ref")
                    and value.__class__ is not HocName
                ):
                    methods.add(name)
        methods.update(name for name in dir(type(self)) if name.startswith("__"))
        return sorted(methods)

    def _is_public(self, name):
        """Whether *name*, a HOC member, is one NEURON's dir() lists."""
        sym = _nrn_method_symbol(self._obj, name.encode("utf-8"))
        return _api._nrn_symbol_is_public(sym)

    def _get_segment(self):
        """The Segment this point process is in, or None if it is in none."""

        n = _PACKAGE._n
        with HOC_LOCK:  # from has_loc to the pop of get_loc's push (gap-72)
            if not self.has_loc():
                return None
            x = self.get_loc()  # also makes the section the accessed one
            try:
                sec = n.cas()
            finally:
                n.pop_section()
        return _segment_of(sec, x)

    def _netcon_seg(self, loc_method):
        """NetCon.preseg()/postseg(): the Segment from preloc()/postloc().

        Core builds these through a hook only NEURON's own Python module
        installs (nrnpy_seg_from_sec_x); without it they return nil.
        """

        n = _PACKAGE._n
        with HOC_LOCK:  # from preloc's push to the pop (gap-72)
            x = self.__getattr__(loc_method)()
            if x == -1:  # no source/target section; nothing was pushed
                return None
            try:
                sec = n.cas()
            finally:
                n.pop_section()
        if x < 0:  # source is not a voltage
            return None
        return _segment_of(sec, x)

    def _check_located(self):
        """Raise TypeError, as NEURON does, before reading, writing or taking
        a reference to a variable of a point process that is in no section.

        Never placed (h.IClamp()), or its section was deleted: the property
        functions throw "point process not located in a section" through
        ctypes, which aborts. Core is asked each time, as loc() and deletion
        move it without this wrapper. Methods such as get_segment() and
        has_loc() still work. An ARTIFICIAL_CELL is in no section but has data.
        """
        name = self._class_name
        known = _IS_POINT_PROCESS.get(name)
        if known is None:
            known = is_point_process_class(name)
        if known and not _nrn_prop_exists(self._obj):
            raise TypeError("No value")

    def _assign_pointer(self, member, src_ref):
        """Wire this object's NMODL POINTER ``member`` to the address referenced
        by ``src_ref`` (an NrnRef), implementing ``obj._ref_PTR = src._ref_X``.

        The public ``nrn_pp_setpointer_pop`` API addresses the point process
        directly and consumes exactly one source handle.
        """
        _require_pointer_source(src_ref)
        member_encoded = member.encode("utf-8")
        err = _ERR_BUF()
        with HOC_LOCK:  # the pop must take this push (gap-72)
            src_ref._push()
            rc = _nrn_pp_setpointer_pop(self._obj, member_encoded, err, _ERR_BUF_SIZE)
        if rc:
            msg = err.value.decode("utf-8", errors="replace")
            raise RuntimeError(msg or f"setpointer {member} failed")

    def __setattr__(self, name, val):
        # A double property already resolved for this class (_MethodPlan).
        try:
            methods = self._methods
            plan = _METHOD_PLANS.get((self._class_name, name))
            hit = plan is not None and plan.scalar and plan.methods is methods
            if not hit:  # a subclass's __getattr__ answers for an unset slot
                methods = object.__getattribute__(self, "_methods")
        except AttributeError:  # not initialised yet
            methods, hit = (), False
        own = self._user_namespaces
        if own and (name == "delay" or name in methods):
            if _defined_in(own, name):
                object.__setattr__(self, name, val)
                return
        if hit:
            _set_scalar(self, plan, val)
            return
        # POINTER assignment: obj._ref_PTR = src._ref_X wires an NMODL POINTER.
        # Must come before the generic underscore short-circuit below.
        if name.startswith("_ref_"):
            if isinstance(val, NrnRef):
                self._check_located()
                self._assign_pointer(name[5:], val)
                return
            member = name[5:]
            if member in methods:
                sym = _nrn_method_symbol(self._obj, member.encode("utf-8"))
                if (
                    sym
                    and int(_nrn_symbol_subtype(sym)) == _PACKAGE.sections._NRNPOINTER
                ):
                    raise ValueError("must be a hoc pointer")
                raise AttributeError(
                    " For assignment, only POINTER var can have a _ref_ prefix"
                )
        # Underscore names are internal bookkeeping, never HOC properties.
        if name.startswith("_"):
            if name == "_Object__nrn_aux":
                raise AttributeError(
                    f"'{type(self).__name__}' object attribute '{name}' is read-only"
                )
            super().__setattr__(name, val)
            return
        # `delay` → `del` alias — see __dir__ comment above.
        actual_name = name
        if name == "delay" and name not in methods and "del" in methods:
            actual_name = "del"

        # Resolve the alias first. Otherwise a cold subclass puts delay in
        # its Python dict and the current starts at the old HOC time.
        if type(self).__dictoffset__:  # also when a base class added the __dict__
            if actual_name not in methods:
                object.__setattr__(self, name, val)
                return

        # Allow setting scalar object properties (RANGEVAR or VAR doubles).
        # A user HOC template's VAR lives in its object dataspace, not behind
        # the C++ property `steer` callback used by nrn_property_set.
        if actual_name in methods:
            _type, _ = methods[actual_name]

            if _type == TYPES.STRING:
                _write_hoc_template_string(self, actual_name, val)
                return
            if _type == TYPES.OBJECTVAR:
                _write_object_member(self, actual_name, val)
                return
            if _type in (TYPES.RANGEVAR, TYPES.VAR):
                name_encoded = actual_name.encode("utf-8")
                sym = _nrn_method_symbol(self._obj, name_encoded)
                if not _nrn_symbol_is_array(sym):
                    plan = _remember_plan(
                        self, methods, name, actual_name, name, _type, True
                    )
                    _set_scalar(self, plan, val)
                    return
                if len(symbol_array_dims(sym)) > 1:
                    raise TypeError(f"'{name}' requires subscript for assignment")
                # Array property: a sequence of the right length sets each
                # element (same as the MATLAB interface).
                self._check_located()
                size = self._array_size(actual_name, sym)
                try:
                    seq = list(val)
                except TypeError:
                    raise TypeError(
                        f"Array property '{name}' (length {size}) requires a sequence, "
                        f"got {type(val).__name__}"
                    ) from None
                if len(seq) != size:
                    raise ValueError(
                        f"Array property '{name}' has length {size}; "
                        f"got {len(seq)} values"
                    )
                seq = [_to_double(v, TypeError) for v in seq]
                self._check_located()
                for i, v in enumerate(seq):
                    if _type == TYPES.VAR:
                        _write_hoc_template_var(self, actual_name, v, idx=i)
                    else:
                        _property_array_set_checked(self._obj, name_encoded, i, v)
                return
            if TYPES.RANGEOBJ is None or _type == TYPES.RANGEOBJ:
                sym = _nrn_method_symbol(self._obj, actual_name.encode("utf-8"))
                wrapped = _try_wrap_point_nmodlrandom(self._obj, sym, _type)
                if wrapped is not None:
                    raise TypeError(
                        f"NMODL RANDOM variable '{actual_name}' is not assignable"
                    )
        # StringFunctions alias write (obj.aliasname = v) — see __getattr__.
        if _write_object_alias(self, name, val):
            return
        if actual_name in methods:
            raise TypeError("not assignable")  # NEURON's text for a method
        raise _unknown_name_error(self, name)

    def __delattr__(self, name):
        if name == "_Object__nrn_aux":
            raise AttributeError(
                f"'{type(self).__name__}' object attribute '{name}' is read-only"
            )
        super().__delattr__(name)

    def __getattr__(self, name):
        # _methods is unset if a subclass __init__ skipped super().__init__().
        # Bail here, or the unset-slot AttributeError re-enters __getattr__
        # and recurses.
        try:
            methods = object.__getattribute__(self, "_methods")
        except AttributeError:
            raise AttributeError(name) from None
        # A member already resolved for this class: built again only if the
        # class's method table was (_MethodPlan).
        asked = name
        plan = _METHOD_PLANS.get((self._class_name, name))
        if plan is not None and plan.methods is methods:
            return _get_scalar(self, plan) if plan.scalar else _bound_method(self, plan)
        if name.startswith("_ref_"):
            return self._property_ref(name[5:])
        # NEURON's Python module adds get_segment() to every point process
        # that can be located (not an ARTIFICIAL_CELL). Ahead of the method
        # table: with NEURON's module loaded first, the table holds its native
        # get_segment, which returns NEURON's own Segment type.
        if name == "get_segment" and is_located_point_process_class(self._class_name):
            return self._get_segment
        if self._class_name == "NetCon":
            if name == "weight":
                return ArrayProperty(self, name, None, "NetCon.weight", True)
            if name in _NETCON_SEG_METHODS:
                return functools.partial(self._netcon_seg, _NETCON_SEG_METHODS[name])
        # .plot() on RangeVarPlot / PlotShape — not a HOC method
        if name == "plot":
            if self._class_name == "RangeVarPlot":
                from .plotting import _RangeVarPlot

                return _RangeVarPlot(self)
            elif self._class_name == "PlotShape":
                from .plotting import _PlotShapePlot

                _PACKAGE._n.define_shape()
                return _PlotShapePlot(self)
        # PlotShape.variable also takes a Python object. Core keeps one only
        # through nrnpy_get_pyobj, which needs NEURON's Python module.
        if self._class_name == "PlotShape":
            if name == "variable":
                return self._plotshape_variable
            if name == "_hoc_variable":
                name = "variable"
        # `delay` → `del` alias — see __dir__ comment above.
        original_name = name
        if name not in self._methods and name == "delay" and "del" in self._methods:
            name = "del"
        if name in self._methods:
            _type, _ = self._methods[name]
            qualified_name = f"{self._class_name}.{original_name}"

            # RANGEOBJ not yet discovered (a point-process-only MOD may be the
            # first RANGEOBJ seen, with no density symbol to learn the code
            # from): probe via the fail-closed adapter (see
            # api.TypeCodes.record_rangeobj). Free once RANGEOBJ is known.
            # Only a point process can have such a member, so every other
            # class (Vector, NetCon, a template) skips the probe: it was a
            # symbol lookup and a C call on each of its method accesses.
            if TYPES.RANGEOBJ is None and is_point_process_class(self._class_name):
                sym = _nrn_method_symbol(self._obj, name.encode("utf-8"))
                wrapped = _try_wrap_point_nmodlrandom(self._obj, sym, _type)
                if wrapped is not None:
                    return wrapped

            # --- type SECTION: template public section (cell.soma, cell.dend[i]) ---
            if _type == TYPES.SECTION:
                return self._template_section_entry(name).value(self, name)

            # --- type OBJECTVAR: template objref member (cell.all) ---
            if _type == TYPES.OBJECTVAR:
                return _object_member(self, name)

            # --- type STRING: user-template strdef member (obj.label) ---
            if _type == TYPES.STRING:
                return _read_hoc_template_string(self, name)

            # --- type RANGEVAR / VAR: scalar or array property (amp, tau1) ---
            if _type in (TYPES.RANGEVAR, TYPES.VAR):
                self._check_located()
                name_encoded = name.encode("utf-8")
                sym = _nrn_method_symbol(self._obj, name_encoded)
                if not _nrn_symbol_is_array(sym):
                    return _get_scalar(
                        self,
                        _remember_plan(
                            self, methods, asked, name, original_name, _type, True
                        ),
                    )
                else:
                    return _array_property(self, name, sym, _type, qualified_name)

            if TYPES.RANGEOBJ is not None and _type == TYPES.RANGEOBJ:
                sym = _nrn_method_symbol(self._obj, name.encode("utf-8"))
                wrapped = _try_wrap_point_nmodlrandom(self._obj, sym, _type)
                if wrapped is not None:
                    return wrapped

            elif _type == TYPES.METHOD_SECTIONREF:
                # NEURON: sr.sec/parent/root/trueparent are Sections, sr.child is
                # an array. A missing parent is an AttributeError (nrn#3992).
                if name == "child":
                    return _SectionRefChildren(self)
                try:
                    # Asked first: steering to a missing parent prints an error.
                    if (
                        name.endswith("parent")
                        and not self.__getattr__(f"has_{name}")()
                    ):
                        owner = _steer_sectionref(self, "sec")
                        raise AttributeError(f"SectionRef has no parent for {owner}")
                    section = _steer_sectionref(self, name)
                except RuntimeError:
                    section = None  # HOC: the section was deleted
                if section is None:
                    raise TypeError("No value")
                return section

            # --- all other callable types: FUNCTION, METHOD_OBFUNC/OBFUNCTION,
            #     METHOD_STRFUNC ---
            else:
                return _bound_method(
                    self,
                    _remember_plan(self, methods, asked, name, original_name, _type),
                )
        # StringFunctions alias (obj.aliasname): not in the class symbol
        # table. Resolve via a HOC trampoline, since the native property
        # accessors SIGSEGV on a non-member name.
        if _has_alias(self, name):
            try:
                return _read_object_alias(self, name)
            except AttributeError:
                pass
        raise _name_error(
            AttributeError,
            name,
            f"'{self._class_name}' object has no attribute '{name}'",
        )


_OBJECT_DEL = Object.__del__
_release.hide(Object)
_SET_OBJ = Object._obj.__set__
_SET_CLS_NAME = Object._class_name.__set__
_SET_METHODS = Object._methods.__set__
_SET_SEC_CACHE = Object._section_cache.__set__
_SET_AUX = Object._Object__nrn_aux.__set__
# Immutable built-in HOC classes' method tables never change at runtime.
_REAL_LIST_METHODS = list_methods
_BUILTIN_METHODS = {}
_EMPTY_DOUBLE_VIEW = memoryview(array.array("d"))
# A Vector's cache entry: (view of its change count, the count when taken,
# writable view of its data, size). The sentinels' count view reads 0 and their
# recorded counts are negative, so they never match and take the refresh path.
_ZERO_COUNT = memoryview(bytes(ctypes.sizeof(ctypes.c_size_t))).cast("N")
_STALE_AUX = (_ZERO_COUNT, -1, _EMPTY_DOUBLE_VIEW, 0)
_VEC_SEEN_ONCE = (_ZERO_COUNT, -2, _EMPTY_DOUBLE_VIEW, 0)


def _refresh_vec_view(vec):
    """Capture (count view, count, writable double view, size) in vec's slot.

    The Vector's change count is read before the size and the data, and checked
    after: a resize between the reads retries instead of keeping a mismatched
    view and size.
    """
    obj = vec._obj
    counts = vec._Object__nrn_aux[0]
    if counts is _ZERO_COUNT:
        counts = _vector_changes_view(obj)
    while True:
        seen = counts[0]
        size = _nrn_vector_capacity(obj)
        if size == 0:
            entry = (counts, seen, _EMPTY_DOUBLE_VIEW, 0)
        else:
            mv = _MEMVIEW_FROM_MEMORY(_nrn_vector_data(obj), size * 8, 0x200).cast("d")
            entry = (counts, seen, mv, size)
        if counts[0] == seen:
            _SET_AUX(vec, entry)
            return entry


# approach A-37: nrn_vector_change_counter (nrn#3979, open PR, not in the pin)
# is optional; the counter-gated path needs it.
if _check.ENABLED and _VEC_CHANGES is not None:
    _refresh_vec_view = _check.vector_refresh(
        _refresh_vec_view,
        lambda vec: vec._Object__nrn_aux,
        _SET_AUX,
        _nrn_vector_data,
        _nrn_vector_capacity,
    )


# Members of a HOC template object (begintemplate), public or not: NEURON's
# Python interface reaches every member, and HOC's `$o1.name` only public ones.
# nrn_property_get/set/array_get/array_set read a template's doubles from the
# object's data, public or not (nrn#3888, required on the pin). Strdefs have no
# C API, and an element of more than one dimension needs the object's own
# dimensions (gap-86). Those take a statement run in the object's own scope,
# `execute(stmt, obj)`, which reaches every member. approach A-102: the value
# crosses in hoc_ac_, a private scratch variable. A public accessor for strings
# and multi-dimensional members would replace both (approach A-102).
_HOC_AC = in_dll(ctypes.c_double, libnrniv, "hoc_ac_")


_EXECUTE = None  # n.execute, the HOC built-in, looked up once


@hoc_locked
@contextlib.contextmanager
def _no_mpi_abort():
    """Keep a HOC error that is expected here from aborting MPI. The error is
    printed: silencing fd 2 would also lose what other threads write."""
    with HOC_LOCK:
        saved = _mpiabort_on_error.value
        _mpiabort_on_error.value = 0
        try:
            yield
        finally:
            _mpiabort_on_error.value = saved


def _in_object_scope(owner, statement, value=None, element=None):
    """Run HOC *statement* in the scope of template object *owner* and return
    the value it left in hoc_ac_. *value*, if given, is in hoc_ac_ while it
    runs. hoc_ac_ is restored afterwards. The statement goes to HOC as UTF-8
    bytes; a str argument would have to be ASCII, and a strdef need not be.

    *element* names the array member the statement subscripts: a subscript past
    the object's own dimensions (the symbol's can differ) is an IndexError.
    """
    global _EXECUTE
    if _EXECUTE is None:
        _EXECUTE = _PACKAGE._n.execute
    saved = _HOC_AC.value
    try:
        if value is not None:
            _HOC_AC.value = value
        if element is None:
            _EXECUTE(statement.encode("utf-8"), owner)
        else:
            try:
                with _no_mpi_abort():
                    _EXECUTE(statement.encode("utf-8"), owner)
            except RuntimeError as exc:
                # Not one from HOC that the assignment ran (unref of the old
                # value, a callback).
                if f" of {element} out of range" not in str(exc):
                    raise
                raise IndexError(f"{owner._class_name}.{element}") from None
        return _HOC_AC.value
    finally:
        _HOC_AC.value = saved


def _member_expr(name, idx):
    return name + "".join(f"[{int(i)}]" for i in _subscripts(idx))


def _read_hoc_template_var(owner, name, idx=None):
    """Value of double member *name* (element *idx* of an array) of *owner*,
    a HOC template object or a C++ class instance (VAR members).

    The array accessors take a position in the object's storage, the subscript
    when there is one; with more it depends on the object's own dimensions,
    which only HOC's subscripting applies."""
    indices = _subscripts(idx)
    if not indices:
        return _nrn_property_get(owner._obj, name.encode("utf-8"))
    if len(indices) == 1:
        return _property_array_get_checked(owner._obj, name.encode("utf-8"), indices[0])
    return _in_object_scope(owner, f"hoc_ac_ = {_member_expr(name, idx)}", element=name)


def _write_hoc_template_var(owner, name, value, idx=None):
    value = _as_double(value)
    indices = _subscripts(idx)
    if not indices:
        _nrn_property_set(owner._obj, name.encode("utf-8"), value)
    elif len(indices) == 1:
        _ref_property_array_set_checked(
            owner._obj, name.encode("utf-8"), indices[0], value
        )
    else:
        _in_object_scope(
            owner, f"{_member_expr(name, idx)} = hoc_ac_", value, element=name
        )


# HOC's lexer reads a backslash and one of b, f, n, r, t in a string literal as
# that control character, and a backslash and any other character as the
# character; a raw newline ends the literal with an error.
def _escape_hoc_string(value):
    # Escape the input backslashes first. str.replace works in bulk even for
    # Unicode and multi-character replacements.
    return (
        str.replace(value, "\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
        .replace("\b", "\\b")
        .replace("\f", "\\f")
    )


def _read_hoc_template_string(owner, name):
    """Value of strdef member *name* of HOC template object *owner*, printed
    between the sentinels that _capture_hoc_string looks for."""
    statement = f'print "{_PACKAGE._STR_BEGIN}", {name}, "{_PACKAGE._STR_END}"'
    return _PACKAGE._capture_hoc_string(lambda: _in_object_scope(owner, statement))


def _write_hoc_template_string(owner, name, value):
    if not isinstance(value, str):
        raise TypeError(f"argument must be str, not {type(value).__name__}")
    if "\x00" in value:
        raise ValueError("embedded null character")
    literal = _escape_hoc_string(value)
    _in_object_scope(owner, f'{name} = "{literal}"')


# StringFunctions alias support (obj.aliasname, obj.aliasname = v,
# obj._ref_aliasname). `StringFunctions().alias(obj, name, ref)` stores the
# alias in the object's runtime alias table, not the class symbol table, so
# nrn_property_get/set/push dereference garbage and SIGSEGV. HOC trampolines
# (`$o1.<name>`) consult the alias table as the interpreter does. One get/set
# pair per alias name serves every object (the proc takes $o1). Only a name
# NEURON's own lookup finds on the object gets trampolines (see _has_alias): a
# name that is not an alias runs no HOC.
_OBJECT_ALIAS_TRAMPOLINES = set()


def _has_alias(obj, name):
    """Whether *obj* has StringFunctions alias *name*. A plain identifier only:
    anything else is no alias, and no HOC trampoline is made for it. Where the
    core does not export the lookup, any identifier may be one, and the
    trampoline finds out."""
    if not name.isidentifier() or name.startswith("_"):
        return False
    return _ivoc_alias_lookup is None or bool(
        _ivoc_alias_lookup(name.encode("utf-8"), obj._obj)
    )


def _ensure_alias_trampolines(name):
    if name not in _OBJECT_ALIAS_TRAMPOLINES:
        n = _PACKAGE._n
        n(f"func _mn_aliasget_{name}() {{ return $o1.{name} }}")
        n(f"proc _mn_aliasset_{name}() {{ $o1.{name} = $2 }}")
        n(f"obfunc _mn_aliasobj_{name}() {{ return $o1.{name} }}")
        _OBJECT_ALIAS_TRAMPOLINES.add(name)


def _segment_of(sec, x):
    """sec(x) through the base Section: NEURON builds the segment for
    get_segment(), preseg() and postseg() in C, so a subclass's __call__
    must not replace it."""

    return _PACKAGE.sections.Section.__call__(sec, x)


# NetCon.preseg/postseg rebuilt from the location methods (Object._netcon_seg).
_NETCON_SEG_METHODS = {"preseg": "preloc", "postseg": "postloc"}

_PC_RAW_ARG_METHODS = frozenset({"py_allgather", "py_gather", "py_broadcast"})

# Core reads a positional Section in these through nrn_secarg, which unwraps it
# with a hook that only NEURON's own Python module installs (nrnpy_o2sec_p_);
# without it, nrn_secarg silently uses the currently accessed section instead.
# Passing the Section as the accessed section (sec=) is what nrn_secarg then
# reads. approach A-63: a public hook registry could install that hook, and the
# move would then not be needed.
_SECTION_ARG_METHODS = {
    "SectionList": frozenset(
        {"append", "children", "contains", "remove", "subtree", "wholetree"}
    ),
}


def _section_arg_as_sec(args, sec, allow_object=False):
    """``(args, sec)`` with a lone Section argument moved to ``sec``.

    Any other lone argument is an error, as in NEURON, except a HOC object
    where ``allow_object`` (``SectionList.remove(other_list)``).
    """

    if len(args) != 1:
        return args, sec
    arg = args[0]
    if isinstance(arg, _PACKAGE.sections.Section):
        return (), arg
    if allow_object and isinstance(arg, Object):
        return args, sec
    raise RuntimeError("hoc_execerror: not a Python nrn.Section")


_o2loc_hook = in_dll(ctypes.c_void_p, libnrniv, "nrnpy_o2loc_p_")


def _check_location_arg(arg):
    """Raise NEURON's error for a point-process location core cannot read.

    Core reads an object in a location argument (nrn_seg_or_x_arg) through
    nrnpy_o2loc_p_, a hook only NEURON's own Python module installs. Without
    it core asserts and the process aborts; a hook has no way to report an
    error either, as raising would throw through ctypes. A Segment never
    reaches it (_push_args sends its x and pushes its section), so reject
    everything else _push_args would send as an object, as NEURON's o2loc
    does. Core checks numbers itself; it rejects strings and refs as NEURON
    does. Where NEURON's module is loaded its hook is installed and reads
    the arguments itself, so they are left alone.
    """
    if _o2loc_hook.value and not PROVIDER_HOOKS:
        return

    if isinstance(arg, _PACKAGE.sections.Segment):
        if not _nrn_section_is_active(arg.sec._sec):
            raise RuntimeError(
                "hoc_execerror: nrn.Segment associated with deleted internal Section"
            )
    elif (
        arg is None
        or isinstance(arg, Object)
        or (
            not isinstance(arg, (int, float, str, bytes, NrnRef))
            and _is_python_object_arg(arg)
        )
    ):
        raise RuntimeError("hoc_execerror: not a Python nrn.Segment")


_mpiabort_on_error = in_dll(ctypes.c_int, libnrniv, "nrn_mpiabort_on_error_")


# approach A-19: nrn_hoc_call (no error buffer) prints the HOC error, so the
# expected misses are silenced here. A public call that catches HOC errors at
# any depth would replace it.
class _SuppressCStderr:
    """Keep the HOC error of an expected miss quiet for the wrapped call only.

    NEURON prints "'<name>' not a public member" to fd 2 on a benign alias
    miss even though the error is caught, and on more than one rank a HOC error
    aborts MPI. alias_list would avoid the probe but needs the String template,
    so probe and suppress both.

    fd 2 and nrn_mpiabort_on_error_ belong to the process, and dup2 releases
    the GIL. HOC_LOCK is held from enter to exit, and only the outermost of
    nested uses saves and restores them; otherwise two threads' saves and
    restores interleave and leave fd 2 on /dev/null and the flag 0 (gap-72).
    """

    __slots__ = ()

    def __enter__(self):
        global _stderr_quiet_depth, _stderr_quiet_saved
        HOC_LOCK.acquire()
        if _stderr_quiet_depth == 0:
            try:
                saved = os.dup(2)
                devnull = os.open(os.devnull, os.O_WRONLY)
                os.dup2(devnull, 2)
                os.close(devnull)
            except BaseException:
                HOC_LOCK.release()
                raise
            _stderr_quiet_saved = (saved, _mpiabort_on_error.value)
            _mpiabort_on_error.value = 0
        _stderr_quiet_depth += 1
        return self

    def __exit__(self, *exc):
        global _stderr_quiet_depth
        _stderr_quiet_depth -= 1
        try:
            if _stderr_quiet_depth == 0:
                saved, abort_on_error = _stderr_quiet_saved
                _mpiabort_on_error.value = abort_on_error
                os.dup2(saved, 2)
                os.close(saved)
        finally:
            HOC_LOCK.release()
        return False


# _SuppressCStderr nesting depth, and fd 2's copy and nrn_mpiabort_on_error_
# as the outermost level found them. Read and written under HOC_LOCK.
_stderr_quiet_depth = 0
_stderr_quiet_saved = None


def _read_object_alias(obj, name):
    """Return the value of StringFunctions alias *name* on *obj*; raise
    AttributeError if *obj* has no such alias (the HOC '... not a public member'
    error, surfaced as RuntimeError by the dispatch)."""

    if not _has_alias(obj, name):
        raise AttributeError(name)
    _ensure_alias_trampolines(name)
    n = _PACKAGE._n
    try:
        with _SuppressCStderr():
            return getattr(n, f"_mn_aliasget_{name}")(obj)
    except RuntimeError:
        pass
    # An object alias (sf.alias(obj, name, someobj)) only reads in an
    # object context.
    try:
        with _SuppressCStderr():
            return getattr(n, f"_mn_aliasobj_{name}")(obj)
    except RuntimeError:
        raise AttributeError(name) from None


def _write_object_alias(obj, name, value):
    """Write *value* to StringFunctions alias *name* on *obj*. Returns True if
    written, False if *obj* has no such alias (or *value* isn't numeric)."""

    if not _has_alias(obj, name):
        return False
    _ensure_alias_trampolines(name)
    try:
        fv = float(value)
    except (TypeError, ValueError):
        return False
    try:
        with _SuppressCStderr():
            getattr(_PACKAGE._n, f"_mn_aliasset_{name}")(obj, fv)
        return True
    except RuntimeError:
        return False


class _AliasRef:
    """``obj._ref_<alias>`` for a StringFunctions alias; ``[0]`` reads and
    writes through the alias trampolines (see the block comment above).
    Holds the object alive; an alias ref is lightweight."""

    __slots__ = ("_obj", "_name")

    def __init__(self, obj, name):
        self._obj = obj
        self._name = name

    def __getitem__(self, idx):
        if idx != 0:
            raise IndexError("Only index 0 is supported")
        return _read_object_alias(self._obj, self._name)

    def __setitem__(self, idx, value):
        if idx != 0:
            raise IndexError("Only index 0 is supported")
        if not _write_object_alias(self._obj, self._name, value):
            raise AttributeError(f"no alias '{self._name}' on {self._obj._class_name}")

    def __repr__(self):
        return f"<AliasRef to {self._obj._class_name}.{self._name}>"


def _alias_ref(obj, name):
    """Return an _AliasRef if *name* is a StringFunctions alias on *obj*, else
    None (confirmed by probing the read trampoline)."""
    try:
        _read_object_alias(obj, name)
    except AttributeError:
        return None
    return _AliasRef(obj, name)


# ---------------------------------------------------------------------------
# Container subclasses — List, Vector, SectionList
# ---------------------------------------------------------------------------


class List(Object):
    """A HOC ``List`` — ordered, indexable container of HOC objects.

    Create with ``n.List()``. Supports ``len(lst)``, ``lst[i]``, and any
    HOC ``List`` method (``append``, ``remove``, ``count``, ``object``,
    etc.) via attribute dispatch.
    """

    __slots__ = ()
    __module__ = HOC_CLASS_MODULE
    _hoc_class_name = "List"

    def __bool__(self):
        return int(self.count()) > 0

    def __len__(self):
        return int(self.count())

    def __getitem__(self, i):
        # Resolve an index that can run Python before asking HOC for the size.
        if type(i) is not int and hasattr(type(i), "__index__"):
            i = operator.index(i)
        size = len(self)
        if i < 0:
            i += size
        if i < 0 or i >= size:
            raise IndexError("List index out of range")
        return self.object(i)


def _double_buffer(obj):
    """A memoryview of *obj* if it is a one-dimensional buffer of doubles (a
    numpy array, an array.array), else None."""
    try:
        view = memoryview(obj)
    except (TypeError, ValueError, BufferError):
        return None
    return view if view.ndim == 1 and view.format in ("d", "<d") else None


def _numpy_doubles(seq):
    """A detached array of doubles for a plain 1-D real numpy array.

    Numpy can drop the GIL during a cast. Leave views (a Vector's own
    as_numpy(), for example) on their existing path. Keep the scalar
    conversion rules of subclasses, object arrays and wider floats.
    """
    np = sys.modules.get("numpy")
    if (
        type(seq) is not getattr(np, "ndarray", None)
        or seq.size < 64  # small arrays cost more to cast than to iterate
        or seq.ndim != 1
        or not seq.flags.owndata
        or seq.dtype.kind not in "biuf"
        or seq.itemsize > 8
    ):
        return None
    if seq.dtype.kind == "f" and seq.itemsize < 8:
        # As in scalar conversion, a signaling NaN is data even under
        # numpy.seterr(invalid="raise").
        with np.errstate(invalid="ignore"):
            seq = seq.astype("d", order="C")
    else:
        # frombytes below detaches an already contiguous double array.
        seq = seq.astype("d", order="C", copy=False)
    values = array.array("d")
    values.frombytes(memoryview(seq).cast("B"))
    return values


def _vector_values(seq):
    """Return *seq* as an array of doubles, with NEURON's error for a non-number."""
    if isinstance(seq, (list, tuple)):
        values = seq
    elif (view := _double_buffer(seq)) is not None:
        values = array.array("d")
        # cast needs contiguous items; a stride (a[::2]) takes one more copy.
        values.frombytes(view.cast("B") if view.c_contiguous else view.tobytes())
        return values
    elif (values := _numpy_doubles(seq)) is not None:
        return values
    elif isinstance(seq, collections.abc.Iterator) and _PySequence_Check(seq):
        values = [seq[i] for i in range(len(seq))]
    else:
        values = list(seq)
    try:
        return array.array("d", values)
    except TypeError:
        # A size-1 array item, as the rows of an (n, 1) array, is a number to
        # NEURON, which reads the array's doubles.
        values = [v.item() if getattr(v, "size", 0) == 1 else v for v in values]
        for i, value in enumerate(values):
            try:
                float(value)
            except (TypeError, ValueError):
                raise RuntimeError(f"item {i} is not a valid number") from None
        return array.array("d", values)


def _unreadable_vector_source(value):
    """True if n.Vector(value) would hand HOC a new PythonObject that Python
    can neither iterate nor index, such as object() or a ctypes scalar."""
    if value is None or isinstance(value, (Object, NrnRef)):
        return False
    if not _is_python_object_arg(value):
        return False
    try:
        iter(value)
    except TypeError:
        return True
    return False


# ctypes.memmove normally drops the GIL. Keep it for the duration of the
# copy, while the destination or source borrows a Vector's storage.
_copy_bytes = ctypes.cast(
    ctypes.memmove,
    ctypes.PYFUNCTYPE(
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t
    ),
)


def _copy_into_vector(vec, values, *, interrupted=False):
    """Copy an array of doubles into a Vector already sized to hold it."""
    if not values:
        return
    address, count = values.buffer_info()
    # A resize can run deferred Python before returning to from_python. A
    # later append leaves room for the prefix. Never write past a shrink
    # or replace an iterator's original exception with the size error.
    obj = vec._obj
    if _nrn_vector_capacity(obj) < count:
        if interrupted:
            return
        raise RuntimeError("Vector changed size before the copy")
    _copy_bytes(_nrn_vector_data_address(obj), address, count * values.itemsize)


class _VectorXAccessor:
    """Proxy for ``v.x[i]``, delegating to the Vector. Without it ``v.x`` would
    reach HOC dispatch and return a float."""

    __slots__ = ("_vec",)

    def __init__(self, vec):
        self._vec = vec

    def __getitem__(self, i):
        return self._vec[i]

    def __setitem__(self, i, val):
        self._vec[i] = val

    def __len__(self):
        return len(self._vec)

    def __iter__(self):
        return iter(self._vec)

    def __repr__(self):
        return f"<Vector.x ({len(self._vec)} elements)>"


def _pkl(arg):
    """Unpickling a Vector starts from an empty one (NEURON's neuron._pkl).

    Standalone pickles name this function. Inside NEURON they name
    neuron._pkl, but this one still loads the pickles that named it."""

    return _PACKAGE._n.Vector(0)


def _int_slice(s):
    """*s* with int bounds. A bound's __index__ can run Python and resize a
    Vector, so it runs before the size is read."""
    start, stop, step = s.start, s.stop, s.step
    if (
        (start is None or type(start) is int)
        and (stop is None or type(stop) is int)
        and (step is None or type(step) is int)
    ):
        return s  # the usual slice: nothing to run
    try:
        return slice(
            *[None if b is None else operator.index(b) for b in (start, stop, step)]
        )
    except TypeError:
        raise TypeError(
            "slice indices must be integers or None or have an __index__ method"
        ) from None


def _vector_slice_get(vec, i):
    """Return a new Vector holding a copy of slice *i*, as NEURON's new_vect."""
    obj = vec._obj
    i = _int_slice(i)
    size = _nrn_vector_capacity(obj)
    start, stop, step = i.indices(size)
    count = len(range(start, stop, step))
    result = Vector(count)
    if not count:
        return result
    # Construction can run deferred Python work. Do not copy with bounds
    # computed before a resize, even if the Vector kept its allocation.
    if _nrn_vector_capacity(obj) != size or _nrn_vector_capacity(result._obj) != count:
        raise RuntimeError("Vector changed size during slicing")
    if step != 1 and count >= 1024 and type(vec) is Vector:
        # The extra HOC calls pay off only for long strided reads (A-119).
        # Vector.copy checks the source bounds and uses inclusive endpoints.
        # Its loop increments a signed int once after the final element.
        last = start + (count - 1) * step
        lo, hi = (last, start) if step < 0 else (start, last)
        if hi + abs(step) <= 2**31 - 1:
            Object.__getattr__(result, "copy")(vec, 0, lo, hi, 1, abs(step))
            if step < 0:
                Object.__getattr__(result, "reverse")()
            return result
    if step == 1:
        _copy_bytes(
            _nrn_vector_data_address(result._obj),
            _nrn_vector_data_address(obj) + 8 * start,
            8 * count,
        )
    else:
        values = array.array("d", _nrn_vector_data(obj)[start:stop:step])
        _copy_into_vector(result, values)
    return result


def _vector_slice_set(vec, i, val):
    """Assign sequence *val* to slice *i* of *vec*."""
    vals = None
    if type(val) is not list and type(val) is not tuple:
        vals = _numpy_doubles(val)
    if vals is None:
        vals = array.array("d", val)
    i = _int_slice(i)
    obj = vec._obj
    indices = range(*i.indices(_nrn_vector_capacity(obj)))
    if len(vals) != len(indices):
        raise IndexError(
            f"attempt to assign sequence of size {len(vals)} "
            f"to extended slice of size {len(indices)}"
        )
    data = _nrn_vector_data(obj)
    for idx, v in zip(indices, vals):
        data[idx] = v


class Vector(Object):
    """A HOC ``Vector`` — dynamic array of doubles with 100+ HOC methods.

    Create with ``n.Vector()``, ``n.Vector(size)``, or ``n.Vector([1, 2, 3])``.
    Supports indexing (``v[0]``, ``v[-1]``), slicing, iteration, ``len()``,
    and any HOC ``Vector`` method (``max``, ``min``, ``sum``, ``mean``,
    ``sort``, ``record``, ``dot``, etc.) via attribute dispatch.
    """

    __slots__ = ()
    __module__ = HOC_CLASS_MODULE
    _hoc_class_name = "Vector"

    def __init__(self, *args, sec=_NO_SEC):
        narg = len(args)
        if (
            sec is _NO_SEC
            and type(self) is Vector
            and narg <= 2
            and (narg == 0 or args[0].__class__ is int)
            and (narg < 2 or args[1].__class__ is float or args[1].__class__ is int)
        ):
            sym = _TEMPLATE_SYMBOLS.get("Vector")
            if sym is None:
                sym = class_symbol("Vector")
                if sym:
                    _TEMPLATE_SYMBOLS["Vector"] = sym
            if sym:
                if narg == 1:
                    v0 = float(args[0])
                elif narg == 2:
                    v0 = float(args[0])
                    v1 = float(args[1])
                with HOC_LOCK:
                    depth = _HOC_DEPTH[0]
                    res_box, res_ptr = _OBJ_RES_BUFS[depth + 1]
                    err_buf, err_ptr = _ERR_BUFS[depth + 1]
                    res_box.value = None
                    pushed = 0
                    try:
                        _HOC_DEPTH[0] = depth + 1
                        if narg >= 1:
                            pushed = 1
                            _nrn_double_push(v0)
                            if narg == 2:
                                pushed = 2
                                _nrn_double_push(v1)
                        rc = _nrn_object_new_nothrow(
                            sym, _C_INTS[narg], res_ptr, err_ptr, _ERR_BUF_SIZE_C
                        )
                        if rc:
                            while pushed > 0:
                                pushed -= 1
                                _nrn_double_pop()
                            msg = err_buf.value.decode("utf-8", errors="replace")
                            raise RuntimeError(
                                f"hocobj_call error: {msg}"
                                if msg
                                else "HOC object construction failed"
                            )
                        pushed = 0  # the call took them
                        obj = res_box.value
                        _SET_OBJ(self, obj)
                    except BaseException:
                        if res_box.value:
                            try:
                                owner = object.__getattribute__(self, "_obj")
                            except AttributeError:
                                owner = None
                            if owner != res_box.value:
                                _api._nrn_object_unref(res_box.value)
                        else:
                            try:
                                while pushed > 0:
                                    pushed -= 1
                                    _nrn_double_pop()
                            finally:
                                while pushed > 0:  # an interrupt stopped the pops
                                    pushed -= 1
                                    _nrn_double_pop()
                        raise
                    finally:
                        res_box.value = None
                        _HOC_DEPTH[0] = depth
                        if _AFTER_HOC and not depth:
                            _run_after_hoc()
                _SET_CLS_NAME(self, "Vector")
                methods = (
                    _BUILTIN_METHODS.get("Vector")
                    if list_methods is _REAL_LIST_METHODS
                    else None
                )
                if methods is None:
                    methods = list_methods(self)
                    if list_methods is _REAL_LIST_METHODS:
                        _BUILTIN_METHODS["Vector"] = methods
                _SET_METHODS(self, methods)
                _SET_SEC_CACHE(self, None)
                _SET_AUX(self, _STALE_AUX)
                return
        super().__init__(*args, sec=sec)

    def __copy__(self):
        """Return an independent native Vector, matching ``Vector.c()``."""
        return self.c()

    def __deepcopy__(self, memo):
        """Return an independent native Vector and memoize the wrapper."""
        copied = self.c()
        memo[id(self)] = copied
        return copied

    def __reduce_ex__(self, protocol):
        """Pickle as NEURON's hocpickle_reduce: a new Vector, then the state
        (version 1, the double 2.0 as an endianness sentinel, size, raw data).

        Inside NEURON the pickle names neuron._pkl, as NEURON's own Vector
        pickles do, so legacy NEURON and this interface load each other's."""
        data = array.array("d", self.to_python())
        sentinel = array.array("d", [2.0]).tobytes()
        rebuild = sys.modules["neuron"]._pkl if _VENDORED else _pkl
        return (rebuild, (0,), (1, sentinel, len(data), data.tobytes()))

    def __setstate__(self, state):
        version, sentinel, size, raw = state
        if not isinstance(raw, bytes) or not isinstance(sentinel, bytes):
            raise TypeError("pickle not returning string")
        if len(sentinel) != 8:
            raise ValueError("endian_data size is not sizeof(double)")
        if len(raw) != size * 8:
            raise ValueError("buffer size does not match array size")
        data = array.array("d")
        data.frombytes(raw)
        check = array.array("d")
        check.frombytes(sentinel)
        if check[0] != 2.0:  # written with the other byte order
            data.byteswap()
        self.from_python(data)

    @property
    def x(self):
        return _VectorXAccessor(self)

    # Element access reads and writes the data pointer directly. With
    # nrn_vector_change_counter (nrn#3979, open PR), a counter-gated memoryview in
    # the write-guarded __nrn_aux slot serves indexing, len() and iteration with
    # no C call while the storage is unchanged. Without it, every access asks the
    # core for the size and the data (approach A-37).
    def _index(self, i):
        i = operator.index(i)  # can run Python; the size is read after it
        size = _nrn_vector_capacity(self._obj)
        if i < 0:
            i += size
        if i < 0 or i >= size:
            raise IndexError("Vector index out of range")
        return i

    if _VEC_CHANGES is not None:

        def __getitem__(self, i, _int=int):
            entry = self._Object__nrn_aux
            integer = type(i) is _int
            if integer and entry[1] == entry[0][0]:
                try:
                    return entry[2][i]
                except IndexError:
                    raise IndexError("Vector index out of range") from None
            if integer:
                if entry is _STALE_AUX:
                    # One-shot read (`Vector(10)[3]`): no views until a second
                    # access shows the Vector is reused. The size and the data
                    # are read with no call in between (the slot write after).
                    obj = self._obj
                    size = _nrn_vector_capacity(obj)
                    if -size <= i < size:
                        value = _nrn_vector_data(obj)[i if i >= 0 else i + size]
                        _SET_AUX(self, _VEC_SEEN_ONCE)
                        return value
                    raise IndexError("Vector index out of range")
                # Re-verify after _refresh_vec_view returns (a gc pass can run
                # on return) with no Python call between the check and the read.
                while True:
                    _refresh_vec_view(self)
                    entry = self._Object__nrn_aux
                    if entry[1] == entry[0][0]:
                        try:
                            return entry[2][i]
                        except IndexError:
                            raise IndexError("Vector index out of range") from None
            if isinstance(i, slice):
                return _vector_slice_get(self, i)
            i = self._index(i)  # may run __index__ and resize; re-check after
            while True:
                entry = self._Object__nrn_aux
                if entry[1] == entry[0][0]:
                    try:
                        return entry[2][i]
                    except IndexError:
                        raise IndexError("Vector index out of range") from None
                _refresh_vec_view(self)

        def __setitem__(self, i, val, _int=int, _float=float):
            entry = self._Object__nrn_aux
            plain = type(i) is _int and (type(val) is _float or type(val) is _int)
            if plain and entry[1] == entry[0][0]:
                try:
                    entry[2][i] = val
                    return
                except IndexError:
                    raise IndexError("Vector index out of range") from None
                except ValueError:
                    _float(val)  # raises OverflowError for huge int
                    raise
            if plain:
                while True:
                    _refresh_vec_view(self)
                    entry = self._Object__nrn_aux
                    if entry[1] == entry[0][0]:
                        try:
                            entry[2][i] = val
                            return
                        except IndexError:
                            raise IndexError("Vector index out of range") from None
                        except ValueError:
                            _float(val)
                            raise
            # Whatever can run Python (a value's __float__, an index's __index__,
            # iterating a sequence) runs before the counter and view are checked:
            # it can resize the Vector, and storage moves with it.
            if (
                type(val) is not _float
                and type(val) is not _int
                and not isinstance(i, slice)
            ):
                try:
                    val = ctypes.c_double(val).value
                except TypeError:
                    self._index(i)  # a bad index is reported first, as NEURON
                    raise
            if isinstance(i, slice):
                _vector_slice_set(self, i, val)
                return
            i = self._index(i)
            while True:
                entry = self._Object__nrn_aux
                if entry[1] == entry[0][0]:
                    try:
                        entry[2][i] = val
                        return
                    except IndexError:
                        raise IndexError("Vector index out of range") from None
                    except ValueError:
                        _float(val)
                        raise
                _refresh_vec_view(self)

        def __iter__(self):
            # Live, as in NEURON: elements appended during the loop are visited.
            # Re-check the storage counter after every yield and after every
            # refresh so no resize or gc pass can expose a stale memoryview.
            i = 0
            while True:
                entry = self._Object__nrn_aux
                if entry[1] != entry[0][0]:
                    _refresh_vec_view(self)
                    continue
                counts, seen, mv, n = entry
                while i < n:
                    if counts[0] != seen:
                        break
                    val = mv[i]
                    i += 1
                    yield val
                else:
                    return

        def __len__(self):
            entry = self._Object__nrn_aux
            if entry[1] == entry[0][0]:
                return entry[3]
            return _refresh_vec_view(self)[3]

    else:

        def __getitem__(self, i):
            if type(i) is int:  # in range; a fresh data pointer, used at once
                obj = self._obj
                if 0 <= i < _nrn_vector_capacity(obj):
                    return _nrn_vector_data(obj)[i]
                if i < 0 and type(self) is Vector:  # subclasses can override _index
                    i += _nrn_vector_capacity(obj)
                    if i < 0:
                        raise IndexError("Vector index out of range")
                    return _nrn_vector_data(obj)[i]
            if isinstance(i, slice):
                return _vector_slice_get(self, i)
            i = self._index(i)
            return _nrn_vector_data(self._obj)[i]

        def __setitem__(self, i, val):
            # Whatever can run Python (a value's __float__, an index's __index__,
            # iterating a sequence) runs before the size and the data pointer are
            # read: it can resize the Vector, and storage moves with it.
            # A float, a float subclass (its value is read directly) and an int
            # run nothing.
            if (
                type(val) is not float
                and type(val) is not int
                and not isinstance(i, slice)
            ):
                try:
                    val = ctypes.c_double(val).value  # what the store would accept
                except TypeError:
                    self._index(i)  # a bad index is reported first, as NEURON
                    raise
            if type(i) is int:
                obj = self._obj
                if 0 <= i < _nrn_vector_capacity(obj):
                    _nrn_vector_data(obj)[i] = val
                    return
                if i < 0 and type(self) is Vector:
                    i += _nrn_vector_capacity(obj)
                    if i < 0:
                        raise IndexError("Vector index out of range")
                    _nrn_vector_data(obj)[i] = val
                    return
            if isinstance(i, slice):
                _vector_slice_set(self, i, val)
                return
            i = self._index(i)
            _nrn_vector_data(self._obj)[i] = val

        def __iter__(self):
            # Live, as in NEURON: elements appended during the loop are visited.
            # The size and the data pointer are read again for every element: the
            # loop body can resize the Vector, and storage moves with it.
            obj = self._obj
            size, data = _nrn_vector_capacity, _nrn_vector_data
            i = 0
            while i < size(obj):
                yield data(obj)[i]
                i += 1

        def __len__(self):
            return _nrn_vector_capacity(self._obj)

    @property
    def __array_interface__(self):
        """Numpy array-interface protocol.

        `numpy.array(vec)` copies; `numpy.asarray(vec)` returns a
        **read-only** view, as real NEURON does. Use `vec.as_numpy()` for a
        mutable view, so a write through `np.asarray` cannot corrupt the
        Vector's storage.

        Empty vectors borrow a real empty array's interface. A NULL data
        pointer `(0, True)` is rejected by stricter numpy builds, which then
        fall back to the sequence protocol and fail in `float(vec)` with
        `TypeError: float() argument must be a string or a real number`.

        The dict is rebuilt on every access so resizes are seen. In tight
        loops, pin `numpy.asarray()` outside the loop or use `as_numpy()`.
        """
        size = _nrn_vector_capacity(self._obj)  # a subclass can override __len__
        if size == 0:
            # numpy guarantees its own empty-array data pointer is safe to expose.
            import numpy as _np

            return _np.empty(0, dtype=_np.float64).__array_interface__
        addr = _nrn_vector_data_address(self._obj) or 0
        return {
            "version": 3,
            "shape": (size,),
            "typestr": "<f8",  # little-endian float64
            "data": (addr, True),  # (address, read-only=True)
        }

    def as_numpy(self):
        """Return a numpy array view of this Vector's data (zero-copy)."""
        import numpy

        size = _nrn_vector_capacity(self._obj)  # not a subclass's __len__
        if size == 0:
            return numpy.array([], dtype=float)
        ptr = _nrn_vector_data_address(self._obj)
        cbuffer = _MEMVIEW_FROM_MEMORY(ptr, size * 8, 0x200)
        return numpy.ndarray((size,), float, cbuffer)

    @help_doc("Vector.to_python")
    def to_python(self, dest=None):
        """Return Vector contents as a Python list (or fill *dest*)."""
        size = _nrn_vector_capacity(self._obj)  # not a subclass's __len__
        if dest is not None:
            if len(dest) != size:
                raise RuntimeError(
                    f"hocobj_call error: hoc_execerror: {self.hname()} "
                    "Python Sequence not same size as Vector"
                )
            view = None if isinstance(dest, list) else _double_buffer(dest)
            # __len__ or a buffer request can run Python and resize self.
            if _nrn_vector_capacity(self._obj) < size:
                raise RuntimeError("Vector changed size before the copy")
            if view is not None and view.format == "d" and size:
                data = _nrn_vector_data_address(self._obj)
                view[:] = _MEMVIEW_FROM_MEMORY(data, size * 8, 0x100).cast("d")
                return dest
        result = [] if size == 0 else _nrn_vector_data(self._obj)[:size]
        if dest is not None:
            dest[:] = result
            return dest
        return result

    @help_doc("Vector.from_python")
    def from_python(self, seq):
        """Fill this Vector from a Python sequence. Resizes to match."""
        if isinstance(seq, collections.abc.Iterator) and not _PySequence_Check(seq):
            return self._append_values(seq)
        values = _vector_values(seq)
        Object.__getattr__(self, "resize")(len(values))  # not an override
        _copy_into_vector(self, values)
        return self

    def _append_values(self, iterator):
        """NEURON's from_python of an iterator: what it made before it failed
        stays."""
        values = array.array("d")
        complete = False
        try:
            for value in iterator:
                try:
                    values.append(value)
                except TypeError:
                    raise RuntimeError(
                        f"item {len(values)} is not a valid number"
                    ) from None
            complete = True
        finally:
            values = _vector_values(self.to_python()) + values
            Object.__getattr__(self, "resize")(len(values))  # not an override
            _copy_into_vector(self, values, interrupted=not complete)
        return self

    # --- Arithmetic (numeric protocol) ---
    # As NEURON's nrnpy_vec_math (share/lib/python/neuron/__init__.py), called
    # from py_hocobj_math (src/nrnpython/nrnpy_hoc.cpp). The other operand is a
    # number or a HOC object, which the HOC method rejects if it is not a
    # Vector; anything else is NotImplemented. Forward ops clone via `.c()`
    # then call the HOC method. Reversed sub/div use `mul(-1).add(x)` /
    # `pow(-1).mul(x)`; unary `-` uses `mul(-1)`. There are no in-place
    # operators, as in NEURON: `v += x` binds v to the new Vector that `v + x`
    # makes and leaves the old one (an alias, a recording Vector) alone.

    @staticmethod
    def _is_arith_operand(other):
        return isinstance(other, (Object, numbers.Number))

    def __add__(self, other):
        if not Vector._is_arith_operand(other):
            return NotImplemented
        return self.c().add(other)

    def __radd__(self, other):
        if not Vector._is_arith_operand(other):
            return NotImplemented
        return self.c().add(other)

    def __sub__(self, other):
        if not Vector._is_arith_operand(other):
            return NotImplemented
        return self.c().sub(other)

    def __rsub__(self, other):
        if not Vector._is_arith_operand(other):
            return NotImplemented
        return self.c().mul(-1).add(other)

    def __mul__(self, other):
        if not Vector._is_arith_operand(other):
            return NotImplemented
        return self.c().mul(other)

    def __rmul__(self, other):
        if not Vector._is_arith_operand(other):
            return NotImplemented
        return self.c().mul(other)

    def __truediv__(self, other):
        if not Vector._is_arith_operand(other):
            return NotImplemented
        return self.c().div(other)

    def __rtruediv__(self, other):
        if not Vector._is_arith_operand(other):
            return NotImplemented
        return self.c().pow(-1).mul(other)

    def __neg__(self):
        return self.c().mul(-1)

    def __pos__(self):
        return self.c()

    def __abs__(self):
        return self.c().abs()


class SectionList(Object):
    """HOC SectionList — collection of sections with morphology operations.

    Iteration uses the C iterator API as allsec() does, with a fresh
    iterator per ``__iter__`` so nested loops work. Morphology methods
    (append, remove, children, subtree, ...) dispatch to HOC.

    Usage:
        sl = n.SectionList()                 # empty
        sl = n.SectionList([sec1, sec2])     # pre-populated
        sl.append(sec=soma)
        sl.wholetree(sec=soma)
        for sec in sl: ...
        soma in sl
        len(sl)
    """

    __slots__ = ()
    __module__ = HOC_CLASS_MODULE
    _hoc_class_name = "SectionList"

    def __iter__(self):

        # sections._section_for, inlined as in allsec(): a Python section is
        # its own object, a HOC one gets a new wrapper.
        owner_refs = _PACKAGE.sections.PYTHON_SECTIONS.data
        from_ptr = _PACKAGE.sections.Section._from_ptr
        items = _nrn_sectionlist_data(self._obj)
        it = _nrn_sectionlist_iterator_new(items)
        try:
            # next() skips deleted entries and returns NULL at the sentinel.
            while sec_ptr := _nrn_sectionlist_iterator_next(it):
                owner_ref = owner_refs.get(sec_ptr)
                sec = owner_ref() if owner_ref is not None else None
                yield sec if sec is not None else from_ptr(sec_ptr)
        finally:
            _nrn_sectionlist_iterator_free(it)

    def __len__(self):
        items = _nrn_sectionlist_data(self._obj)
        return int(_nrn_sectionlist_to_array(items, None, 0))

    def __bool__(self):
        return len(self) != 0

    def __getitem__(self, index):
        # SectionList is backed by a C linked list, so indexing is O(n).
        # For repeated random access, materialize once with list(sl).
        if isinstance(index, slice):
            return list(self)[index]
        if not isinstance(index, int):
            raise TypeError(
                f"SectionList indices must be int or slice, not {type(index).__name__}"
            )
        if index < 0:
            secs = list(self)
            try:
                return secs[index]
            except IndexError:
                raise IndexError("SectionList index out of range") from None
        for i, sec in enumerate(self):
            if i == index:
                return sec
        raise IndexError("SectionList index out of range")


# ---------------------------------------------------------------------------
# Template section helpers — _resolve_template_section, _TemplateSectionArray
# ---------------------------------------------------------------------------


# approach A-102: the section is captured by generated HOC (`_mn_capture_cas`).
# No public call is known that returns a template-owned Section*; nrn_cas is
# valid only after HOC runs.
@hoc_locked
def _resolve_template_section(owner, name, idx=None):
    """Push a HOC section onto the stack via braces and snapshot it.

    Used for `cell.soma`, `cell.dend[i]`, and the top-level `n.soma` /
    `n.dend[i]`. Type-307 symbols are parsed as section references and
    `nrn_method_call` cannot dispatch them. `name { _mn_capture_cas() }`
    makes the section cas() inside the block and the proc records it; the
    braces pop the section when the block ends. The captured Section* stays
    valid because the template (or HOC top level) owns the section.

    `owner` is the template Object, or None for a top-level `create`d
    section (no `owner.` prefix in the command).
    """

    indices = _subscripts(idx)
    if owner is not None:
        owner_name = _instance_hname(owner)
        if len(indices) > 1:
            return _nd_component_section(owner_name, name, indices)
        sym = _nrn_method_symbol(owner._obj, name.encode("utf-8"))
        if indices and indices[0] >= int(_nrn_symbol_array_length(sym)):
            # HOC code checks an index against the length the array was last
            # declared with, by any object of the template; only the component
            # syntax (obj.dend[i]) checks it against the object's own length,
            # which can be longer. That syntax reaches public sections only.
            return _component_section(owner, owner_name, name, indices[0])
    # Save/restore the module-global slot and read into a local, so a nested
    # section resolution during the block cannot clobber the pending value.
    saved = _PACKAGE._template_section_capture.value
    _PACKAGE._template_section_capture.value = 0
    suffix = "".join(f"[{i}]" for i in indices)
    cmd = f"{name}{suffix} {{ _mn_capture_cas() }}"
    hoc_ac = in_dll(ctypes.c_double, libnrniv, "hoc_ac_")
    saved_ac = hoc_ac.value
    if owner is not None:
        # This hoc_ac_ is the address; braces: no echo. In the object's scope,
        # which reaches sections that are not public but not our top-level
        # proc.
        hoc_ac.value = 0.0
        cmd = f'{{execute("{name}{suffix} hoc_ac_ = this_section()", {owner_name})}}'
    try:
        ret = _nrn_hoc_call(cmd.encode("utf-8"))
        captured = _PACKAGE._template_section_capture.value
        if owner is not None:
            captured = int(hoc_ac.value)
    finally:
        _PACKAGE._template_section_capture.value = saved
        hoc_ac.value = saved_ac
    if ret != 0 or not captured:
        scope = owner._class_name + "." if owner is not None else ""
        raise AttributeError(f"Could not access section '{scope}{name}{suffix}'")
    return _PACKAGE.sections.Section._from_ptr(captured)


# gap-86: the component syntax checks the object's own dimensions. No public
# per-object dimension query is known, so HOC does the check (approach A-102).
def _nd_component_section(owner_name, name, indices):
    """Element *indices* (several subscripts) of section array *name* of the
    object *owner_name*, by the component syntax, which checks them against the
    object's own dimensions; the object's scope checks the symbol's, and
    indexes outside the object's sections past them. It reaches public members
    only and section_exists takes one subscript, so a missing element and a
    private array alike are a HOC error, printed, and an IndexError.
    """
    where = f"{owner_name}.{_member_expr(name, indices)}"
    hoc_ac = in_dll(ctypes.c_double, libnrniv, "hoc_ac_")
    saved_ac = hoc_ac.value
    hoc_ac.value = 0.0
    try:
        with _no_mpi_abort():
            ret = _nrn_hoc_call(f"{{{where} hoc_ac_ = this_section()}}".encode())
        captured = int(hoc_ac.value)
    finally:
        hoc_ac.value = saved_ac
    if ret != 0 or not captured:
        raise IndexError(f"{where} is past the object's dimensions or not public")
    return _PACKAGE.sections.Section._from_ptr(captured)


# (class name, section array name) -> whether the component syntax reaches it
# (only a public member).
_COMPONENT_SECTION_REACHABLE = {}


def _component_section(owner, owner_name, name, idx):
    """Element *idx* of section array *name* of *owner*, past the length the
    array was last declared with, through the component syntax.

    That syntax refuses a member that is not public with a HOC error, which
    would print and, on more than one MPI rank, abort. Whether the member is
    reached is learned once per class, on an element that exists, with that
    error kept quiet (_SuppressCStderr); an element of a member that is not
    public then raises IndexError here without asking HOC, since nothing else
    reaches it.
    """

    where = f"{owner._class_name}.{name}[{idx}]"
    key = (owner._class_name, name)
    reachable = _COMPONENT_SECTION_REACHABLE.get(key)
    if reachable is False:
        raise IndexError(
            f"{where} is past the length '{name}' was last declared with, "
            f"and '{name}' is not public"
        )
    if not _PACKAGE._n.section_exists(name, idx, owner):
        raise AttributeError(f"Could not access section '{where}'")
    hoc_ac = in_dll(ctypes.c_double, libnrniv, "hoc_ac_")
    saved_ac = hoc_ac.value
    hoc_ac.value = 0.0
    cmd = f"{{{owner_name}.{name}[{idx}] hoc_ac_ = this_section()}}".encode()
    try:
        if reachable is None:
            with _SuppressCStderr():
                ret = _nrn_hoc_call(cmd)
            _COMPONENT_SECTION_REACHABLE[key] = ret == 0
        else:
            ret = _nrn_hoc_call(cmd)
        captured = int(hoc_ac.value)
    finally:
        hoc_ac.value = saved_ac
    if ret != 0 and _COMPONENT_SECTION_REACHABLE[key] is False:
        return _component_section(owner, owner_name, name, idx)
    if ret != 0 or not captured:
        raise AttributeError(f"Could not access section '{where}'")
    return _PACKAGE.sections.Section._from_ptr(captured)


# SECTIONREF steering trampolines (one proc per steering symbol). Cached so the
# proc is defined once. See _steer_sectionref. Keys: sec (the rename path),
# parent, root, trueparent, child[i]; sibling is not steered here. approach
# A-102: nrn_method_call does not steer, and only parent and child have a bound
# public getter (nrn_section_parent and nrn_section_child, api.py).
_SECTIONREF_STEER_TRAMPOLINES = set()


def _steer_sectionref(sr_obj, which, index=None):
    """Resolve a SectionRef steering symbol to its Section via the HOC brace form.

    `sref.parent { ... }` is a parser steering construct that makes the
    relative section (parent/root/trueparent/child, or the ref's own `sec`)
    the accessed section for the block. ``nrn_method_call`` does not steer:
    ``nrn_cas()`` then returns the tree ROOT for sec/parent/root, which broke
    ``parentseg()`` and everything built on it (children, subtree, wholetree,
    trueparentseg). The brace form with ``_mn_capture_cas`` is the only
    correct path (mechanism: ``_resolve_template_section``). Returns the
    Section, or None when the ref has no such relative (e.g. parent of a
    root: the steering raises and nothing is captured).
    """

    n = _PACKAGE._n
    key = "child" if index is not None else which
    proc = f"_mn_steer_{key}"
    # Locked from the save to the restore: another thread's capture between
    # them would read or reset this one (gap-72).
    with HOC_LOCK:
        if proc not in _SECTIONREF_STEER_TRAMPOLINES:
            steer = f"{which}[$2]" if index is not None else which
            n(f"proc {proc}() {{ $o1.{steer} {{ _mn_capture_cas() }} }}")
            _SECTIONREF_STEER_TRAMPOLINES.add(proc)
            n._top_level = list_functions()
        # Same save/restore as _resolve_template_section.
        saved = _PACKAGE._template_section_capture.value
        _PACKAGE._template_section_capture.value = 0
        try:
            if index is not None:
                getattr(n, proc)(sr_obj, index)
            else:
                getattr(n, proc)(sr_obj)
            captured = _PACKAGE._template_section_capture.value
        finally:
            _PACKAGE._template_section_capture.value = saved
    if not captured:
        return None
    return _PACKAGE.sections._section_for(captured)


class _SectionRefChildren:
    """``sr.child``: ``sr.child[i]`` is the i-th child Section, len() is nchild."""

    __slots__ = ("_ref",)

    __reduce_ex__ = refuse_pickle

    def __init__(self, ref):
        self._ref = ref

    def __len__(self):
        return int(self._ref.nchild())

    def __getitem__(self, index):
        i = _array_index(index, len(self), "child index must be an integer")
        if i is None:
            raise IndexError("child index out of range")
        return _steer_sectionref(self._ref, "child", i)

    def __iter__(self):
        return (self[i] for i in range(len(self)))

    def __repr__(self):
        return f"{self._ref.hname()}.child"


# approach A-102: array elements have no public accessor (nrn_property_object_get
# covers scalars only), so they take the object-scope HOC path (gap-86).
@hoc_locked
def _read_object_member(owner, name, idx=None):
    """The Object in objref member *name* of template object *owner* (its
    element *idx* if an array), or None when nil.

    A scalar member is read directly. An array element's read asks the object's
    own scope for the pointer, as object_id(), so a member that is not public is
    reached, and takes a reference for the wrapper, since the pointer is
    borrowed.
    """
    if idx is None:
        obj = _nrn_property_object_get(owner._obj, name.encode("utf-8"))
    else:
        obj = int(
            _in_object_scope(
                owner,
                f"hoc_ac_ = object_id({_member_expr(name, idx)})",
                element=None if idx is None else name,
            )
        )
    if not obj:
        return None
    _nrn_object_ref(obj)
    return _wrap_owned_object(obj)


def _array_property(owner, name, sym, _type, qualified_name):
    """``owner.name`` for an array of doubles: Matrix.x, a template member of
    more than one dimension, or an ArrayProperty."""
    if name == "x" and owner._class_name == "Matrix":
        return _MatrixX(owner)
    is_var = _type == TYPES.VAR
    if is_var and _is_hoc_template(owner._class_name):
        dims = symbol_array_dims(sym)
        if len(dims) > 1:
            return _MemberArray(owner, name, dims)
    return ArrayProperty(
        owner,
        name,
        owner._array_size(name, sym),
        qualified_name=qualified_name,
        hoc_template_var=is_var,
    )


def _object_member(owner, name):
    """``owner.name`` for an objref member: its Object, or the proxy of an
    objref array."""
    sym = _nrn_method_symbol(owner._obj, name.encode("utf-8"))
    if _nrn_symbol_is_array(sym):
        return _MemberArray(owner, name, symbol_array_dims(sym))
    return _read_object_member(owner, name)


@hoc_locked
def _write_object_member(owner, name, value, idx=None):
    """Assign *value*, a HOC object, to objref member *name* of template object
    *owner* (its element *idx* if an array), as NEURON's attribute assignment.

    `member = List[k].object(0)` runs in the object's scope, the value in a
    List of its own: HOC's assignment, of any member, with a HOC error coming
    back as an exception (nrn_property_object_set has no nothrow variant).
    A reference leaves the member nil, as for a top-level objref; None and
    other values are TypeErrors.
    """
    if name == "this":  # assigning it releases the object itself
        raise AttributeError(f"cannot assign '{name}'")
    if isinstance(value, NrnRef):
        value = None
    elif not isinstance(value, Object):
        raise TypeError(
            "argument must be hoc.HocObject, not "
            + ("None" if value is None else type(value).__name__)
        )
    indices = _subscripts(idx)
    if not indices and _nrn_symbol_is_array(
        _nrn_method_symbol(owner._obj, name.encode("utf-8"))
    ):
        raise TypeError(f"'{name}' requires subscript for assignment")
    holder = List()
    holder.append(value if value is not None else _nil_holder())
    source = f"{holder.hname()}.object(0)" + (".none" if value is None else "")
    _in_object_scope(
        owner,
        f"{_member_expr(name, idx)} = {source}",
        element=name if indices else None,
    )


# approach A-102: a template object holds the nil. nrn_property_object_set with
# NULL may do it without HOC; not tried, and its NULL behaviour is unverified.
def _nil_holder():
    """An object whose member `none` is nil: an object's scope sees templates
    and built-ins, not the top level's objrefs, and none of those is nil."""
    n = _PACKAGE._n
    if "_MnNil" not in n._top_level:
        n("begintemplate _MnNil\npublic none\nobjref none\nendtemplate _MnNil")
        n._top_level = list_functions()
    return n._MnNil()


class _MemberArray:
    """An array member of a HOC template object, of any number of dimensions:
    ``cell.ob[i][j]`` for ``objref ob[2][3]``, ``cell.xa[i][j]`` for
    ``double xa[2][3]`` and, with *ref*, ``cell._ref_xa[i][j]``.

    As NEURON's array it is partial until every subscript is given: ``cell.xa[i]``
    is a row, with its own len() and iteration, and cannot be assigned. A
    nil element of an objref array reads as None. Holds the owner Object, which
    keeps the HOC object alive. The dimensions are the member symbol's, which
    those of the object itself can differ from (`double xa[$1][$2]` in init()).
    TODO(gap-86): needs a public accessor for an object's own dimensions.
    """

    __slots__ = ("_owner", "_name", "_dims", "_prefix", "_ref")

    __reduce_ex__ = refuse_pickle

    def __init__(self, owner, name, dims, prefix=(), ref=False):
        self._owner = owner
        self._name = name
        self._dims = tuple(dims)
        self._prefix = tuple(prefix)
        self._ref = ref

    def _index(self, idx):
        i = _array_index(idx, len(self), "array indices must be integers, not {}")
        if i is None:
            raise IndexError(f"{self._owner._class_name}.{self._name}")
        return i

    def _is_row(self):
        return len(self._prefix) + 1 < len(self._dims)

    def __getitem__(self, idx):
        indices = self._prefix + (self._index(idx),)
        if self._is_row():
            return _MemberArray(self._owner, self._name, self._dims, indices, self._ref)
        owner, name = self._owner, self._name
        if self._ref:
            return NrnHocTemplateVarRef(owner, name, indices)
        if owner._methods[name][0] == TYPES.OBJECTVAR:
            return _read_object_member(owner, name, indices)
        return _read_hoc_template_var(owner, name, indices)

    def __setitem__(self, idx, value):
        if self._ref or self._is_row():
            raise TypeError("Wrong number of subscripts")
        indices = self._prefix + (self._index(idx),)
        owner, name = self._owner, self._name
        if owner._methods[name][0] == TYPES.OBJECTVAR:
            _write_object_member(owner, name, value, indices)
        else:
            _write_hoc_template_var(owner, name, value, indices)

    def __len__(self):
        return self._dims[len(self._prefix)]

    def __iter__(self):
        for i in range(len(self)):
            yield self[i]

    def __repr__(self):
        if self._ref:
            return f"<incomplete pointer to hoc array {self._name}>"
        subscripts = "".join(f"[{i}]" for i in self._prefix)
        return f"{_instance_hname(self._owner)}.{self._name}{subscripts}[?]"


class _HeldSection:
    """A reference to a section struct (nrn_section_ref), so that whether the
    section is still in the model can be asked safely: once the last
    reference to a deleted section goes, its struct is freed and its memory
    can hold a new section, which nrn_section_is_active would then answer
    for. Released when this goes."""

    __slots__ = ("ptr", "_nrn_guard", "__weakref__")  # see _release

    def __init__(self, ptr):
        _nrn_section_ref(ptr)
        self.ptr = ptr

    def alive(self):
        return bool(_nrn_section_is_active(self.ptr))

    def __del__(self, _finalizing=sys.is_finalizing):
        if _finalizing():  # as in Object.__del__
            return
        try:
            ptr = self.ptr
        except AttributeError:  # nrn_section_ref raised in __init__
            return
        if _release.IN_GC[0]:  # a later finalizer of the pass may ask alive()
            _release.defer(self, _nrn_section_unref, ptr)
        else:
            _nrn_section_unref(ptr)


_release.hide(_HeldSection)


class _SectionEntry:
    """``cell.soma``: the Section, kept while it is in the model."""

    __slots__ = ("_section", "_held")

    def __init__(self, section):
        self._section = section
        self._held = _HeldSection(section._sec)

    def alive(self):
        return self._held.alive()

    def value(self, owner, name):
        return self._section


class _SectionArrayEntry:
    """``cell.dend``: the object's own length of the array (the symbol's
    dimensions when there are several).

    Each object of a template has its own length (`create dend[$1]` in
    init()); the symbol has only the length declared last, for any object.
    The length is found with section_exists(name, i, obj), which answers for
    the object's own array without a HOC error, and kept while an element
    that existed then is still in the model (`create` again deletes every
    element). section_exists is also 0 for an element deleted on its own
    (`dend[2] delete_section()`), so such an element can end the count early,
    where NEURON counts it (and aborts on access to it).
    """

    __slots__ = ("dims", "_held")

    def __init__(self, owner, name, sym):
        self.dims = symbol_array_dims(sym)
        if len(self.dims) > 1:  # no section_exists for more than one subscript
            anchor = (0,) * len(self.dims)
        else:
            length, anchor = _section_array_length(owner, name, sym)
            self.dims = (length,)
        self._held = None
        if anchor is not None:
            # It exists, so resolving it raises no HOC error, except for an
            # element past the declared length that is not public.
            try:
                section = _resolve_template_section(owner, name, idx=anchor)
            except IndexError:
                return
            self._held = _HeldSection(section._sec)

    def alive(self):
        # Nothing kept (no element could be): look again each time.
        return self._held is not None and self._held.alive()

    def value(self, owner, name):
        return _TemplateSectionArray(owner, name)


def _section_array_length(owner, name, sym):
    """``(length, index)`` of section array *name* of template object *owner*:
    its length and the lowest index seen to exist, or None.

    A binary search over section_exists (see _SectionArrayEntry), after
    trying the length the symbol was last declared with, which is the usual
    answer. Element 0 always counts: an array has at least one element.
    """

    section_exists = _PACKAGE._n.section_exists
    seen = []

    def exists(i):
        if section_exists(name, i, owner):
            seen.append(i)
            return True
        return False

    declared = int(_nrn_symbol_array_length(sym))
    if declared > 0 and exists(declared - 1) and not exists(declared):
        return declared, declared - 1
    exists(0)
    low, step = 0, 1
    while exists(low + step):
        low += step
        step *= 2
    high = low + step  # not exists(high)
    while high - low > 1:
        mid = (low + high) // 2
        if exists(mid):
            low = mid
        else:
            high = mid
    return high, min(seen) if seen else None


class _TemplateSectionArray:
    """Subscriptable proxy for a HOC `create name[N]` section array, of any
    number of dimensions.

    Supports `cell.dend[i]`, `cell.dend[i][j]`, `len()` and iteration, like the
    HocObject real NEURON returns; a partial index is a row, `cell.dend[i]`.
    Each element resolves through _resolve_template_section. `owner` is None
    for a top-level `create dend[N]` (`n.dend[i]`). The dimensions are looked
    up on each use, as NEURON's array does: running `create dend[M]` again
    changes them. A template object's are its own (_SectionArrayEntry); the
    top level's are the symbol's.
    """

    __slots__ = ("_owner", "_name", "_prefix")

    __reduce_ex__ = refuse_pickle

    def __init__(self, owner, name, prefix=()):
        self._owner = owner
        self._name = name
        self._prefix = tuple(prefix)

    def _dims(self):
        owner = self._owner
        if owner is not None:
            entry = owner._template_section_entry(self._name)
            if isinstance(entry, _SectionArrayEntry):
                return entry.dims
        else:
            sym = _top_level_symbol(self._name.encode("utf-8"))
            if sym and _nrn_symbol_is_array(sym):
                return symbol_array_dims(sym)
        raise TypeError(f"'{self._name}' is no longer a section array")

    def __getitem__(self, idx):
        dims = self._dims()
        size = dims[len(self._prefix)]
        if isinstance(idx, slice):
            return [self[i] for i in range(*idx.indices(size))]
        i = _array_index(idx, size, "section array indices must be integers, not {}")
        if i is None:
            scope = f"{self._owner._class_name}." if self._owner is not None else ""
            raise IndexError(
                f"index {idx} out of range [0, {size}) for {scope}{self._name}"
            )
        indices = self._prefix + (i,)
        if len(indices) < len(dims):
            return _TemplateSectionArray(self._owner, self._name, indices)
        return _resolve_template_section(self._owner, self._name, idx=indices)

    def __len__(self):
        return self._dims()[len(self._prefix)]

    def __setitem__(self, idx, value):
        dims = self._dims()
        if len(self._prefix) + 1 < len(dims):
            raise TypeError("Wrong number of subscripts")
        self[idx]  # a bad index is an IndexError first
        raise TypeError("not assignable")  # NEURON's text for dend[1] = x

    def __iter__(self):
        for i in range(len(self)):
            yield self[i]

    def __repr__(self):
        # As NEURON: "dend[?]", or "C[0].d[1][?]" in a template (_owner is None
        # for a top-level array).
        scope = f"{_instance_hname(self._owner)}." if self._owner is not None else ""
        subscripts = "".join(f"[{i}]" for i in self._prefix)
        return f"{scope}{self._name}{subscripts}[?]"


# ---------------------------------------------------------------------------
# ArrayProperty
# ---------------------------------------------------------------------------


class _MatrixX:
    """``m.x`` of a Matrix: ``m.x[i][j]`` is element ``(i, j)``, as in NEURON.

    Matrix.x steers with two indices, which nrn_property_array_get/set (one
    index) cannot pass, so elements go through Matrix.getval/setval. With
    ``ref`` it is ``m._ref_x``, whose elements are pointers
    (NrnMatrixElementRef). Holds the Matrix.
    """

    __slots__ = ("_matrix", "_row", "_ref")

    __reduce_ex__ = refuse_pickle

    def __init__(self, matrix, row=None, ref=False):
        self._matrix = matrix
        self._row = row
        self._ref = ref

    def __len__(self):
        if self._row is None:
            return int(self._matrix.nrow())
        return int(self._matrix.ncol())

    def _index(self, idx):
        i = _array_index(idx, len(self), "indices must be integers, not {}")
        if i is None:
            raise IndexError(f"{self._matrix.hname()}.x")
        return i

    def __getitem__(self, idx):
        idx = self._index(idx)
        if self._row is None:
            return _MatrixX(self._matrix, idx, self._ref)
        if self._ref:
            return NrnMatrixElementRef(self._matrix, self._row, idx)
        return float(self._matrix.getval(self._row, idx))

    def __setitem__(self, idx, value):
        idx = self._index(idx)
        if self._row is None:
            raise TypeError("Wrong number of subscripts")
        if self._ref:
            self[idx][0] = value
            return
        self._matrix.setval(self._row, idx, float(value))

    def __iter__(self):
        for i in range(len(self)):
            yield self[i]

    def __repr__(self):
        row = "" if self._row is None else f"[{self._row}]"
        return f"{self._matrix.hname()}.x{row}[?]"


class ArrayProperty:
    """Subscriptable wrapper for an Object's array-valued property.

    Returned by Object.__getattr__ when the property's symbol is array-valued
    (detected via nrn_symbol_is_array + nrn_symbol_array_length).
    Example: VClamp has amp[3], dur[3]; scalar access (amp[0]) reads/writes
    the underlying double via nrn_property_array_get/set.
    """

    __slots__ = (
        "_owner",
        "_name",
        "_name_encoded",
        "_size",
        "_qualified_name",
        "_hoc_template_var",
    )

    __reduce_ex__ = refuse_pickle

    # Hold the owner Object wrapper, not the bare obj*. The wrapper's __del__
    # unrefs the HOC object, so a proxy holding only the pointer would read
    # freed memory and segfault (`a = vc.amp; del vc; a[0]`).
    def __init__(self, owner, name, size, qualified_name=None, hoc_template_var=False):
        self._owner = owner
        self._name = name
        self._name_encoded = name.encode("utf-8") if isinstance(name, str) else name
        self._size = size
        self._qualified_name = qualified_name or name
        self._hoc_template_var = hoc_template_var

    # A NetCon's weight has no size yet (None): asking is a HOC call, wcnt(),
    # and core checks an index against the object's own count.
    def _core_has(self, idx):
        return (
            self._size is None
            and idx.__class__ is int
            and 0 <= idx < 0x10000  # a C int
            and _nrn_property_data_handle_is_valid(
                self._owner._obj, self._name_encoded, idx
            )
        )

    def _resolve(self, idx):
        size = len(self)
        i = _array_index(idx, size, "indices must be integers, not {}")
        if i is None:
            raise IndexError(
                f"index {idx} out of range [0, {size}) "
                f"for array property {self._qualified_name}"
            )
        return i

    def _check_owner(self):
        # As obj.<name> checks before every read: a point process that is in no
        # section has no data, and the property functions raise a HOC error
        # that aborts the process.
        self._owner._check_located()

    def __getitem__(self, idx):
        if self._core_has(idx):
            return _nrn_property_array_get(self._owner._obj, self._name_encoded, idx)
        idx = self._resolve(idx)
        self._check_owner()
        if self._hoc_template_var:
            return float(_read_hoc_template_var(self._owner, self._name, idx))
        return float(
            _property_array_get_checked(self._owner._obj, self._name_encoded, idx)
        )

    def __setitem__(self, idx, value):
        value = _to_double(value, TypeError)
        if self._core_has(idx):
            _nrn_property_array_set(self._owner._obj, self._name_encoded, idx, value)
            return
        idx = self._resolve(idx)
        self._check_owner()
        if self._hoc_template_var:
            _write_hoc_template_var(self._owner, self._name, value, idx)
            return
        _property_array_set_checked(
            self._owner._obj, self._name_encoded, idx, float(value)
        )

    def __len__(self):
        if self._size is None:
            return int(self._owner.wcnt())
        return self._size

    def __iter__(self):
        for i in range(len(self)):
            yield self[i]

    def __repr__(self):
        try:
            vals = list(self)
        except Exception:
            vals = "?"
        return f"<ArrayProperty {self._qualified_name} {vals}>"
