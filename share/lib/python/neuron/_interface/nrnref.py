"""Reference types for NEURON's pointer-based variable tracking (_ref_ syntax).

Two families live here:

* **Binding refs** (`NrnRangeVarRef`, `NrnVarRef`, `NrnObjectPropertyRef`):
  a pointer to an existing symbol, property or range variable, obtained with
  ``_ref_`` (``seg._ref_v``, ``n._ref_t``, ``ic._ref_amp``).
* **Fresh-value refs** (`NrnDoubleRef`, `NrnStrRef`, `NrnObjectRef`): a new
  anonymous settable cell holding a value, like real NEURON's ``h.ref(x)``
  (double, string, or objref cell). Created by ``NEURON.ref`` (gap-37).
"""
import abc
import ctypes
import operator
import os
import sys
import weakref

from .api import (
    _nrn_vector_data,
    _nrn_vector_capacity,
    _discard_object_stack_value,
    _nrn_double_ptr_pop,
    _nrn_double_ptr_push,
    _nrn_object_ref,
    _nrn_rangevar_get_nothrow,
    _nrn_rangevar_push_nothrow,
    _nrn_double_handle_free,
    _nrn_double_handle_new,
    _nrn_double_handle_ptr,
    _nrn_double_handle_push,
    _nrn_nseg_get,
    _nrn_section_is_active,
    _node_ptr_or_null,
    _storage_changes,
    _nrn_str_pop,
    _nrn_str_push,
    _nrn_symbol,
    _nrn_symbol_dataptr,
    _object_ptr_push,
    _property_array_get_checked,
    _property_array_push_checked,
    _property_get_checked,
    _property_push_checked,
    _ref_property_array_set_checked,
    _ref_property_set_checked,
    _top_level_symbol,
    _ERR_BUF,
    _ERR_BUF_SIZE,
    _as_double,
    _nrn_property_element_ptr,
    _nrn_rangevar_handle_str,
    symbol_array_dims,
    _PACKAGE,
)
from . import api as _api
from . import _release

# The count a _push raises when its caller keeps none.
_SCRATCH = [0]


# strdup/free for NrnStrRef. Loaded lazily so import never fails on an
# exotic platform without the default libc name. The strings are freed by
# NEURON (hoc_assign_str) and NEURON's strings by us, so they must come from
# the allocator libnrniv uses: the process's global symbols, which include a
# sanitizer's interceptors (an AddressSanitizer build preloads them; libc's own
# free would abort on their pointers).
_libc = None


def _windows_c_runtime(dll):
    """Name of the C runtime the NEURON library at path *dll* uses: MSVC's
    nrniv.dll has the Universal CRT, MinGW's libnrniv.dll msvcrt. A string one
    allocates and the other frees is heap corruption (0xC0000374)."""
    return "msvcrt" if dll.lower().endswith("libnrniv.dll") else "ucrtbase"


def _get_libc():
    global _libc
    if _libc is None:
        import ctypes.util

        try:
            if os.name == "nt":
                lib = ctypes.CDLL(_windows_c_runtime(_api.libnrniv._name))
                lib.strdup = lib._strdup
            else:
                lib = ctypes.CDLL(None)
            lib.strdup
        except (OSError, AttributeError):
            lib = ctypes.CDLL(ctypes.util.find_library("c") or "libc.so.6")
        lib.strdup.argtypes = [ctypes.c_char_p]
        lib.strdup.restype = ctypes.c_void_p
        lib.free.argtypes = [ctypes.c_void_p]
        lib.free.restype = None
        _libc = lib
    return _libc


def _symbol_info(name):
    return _PACKAGE.sections._get_symbol_info(name.decode("utf-8"))


def refuse_pickle(self, protocol):
    """``__reduce_ex__`` of a wrapper that is a HocObject in NEURON.

    NEURON pickles only Vectors. Python's default would pickle the slots,
    pointers and owned cells among them, and a copy would free or unref what
    only the original owns (copying ``n.ref("abc")`` freed its string twice).
    copy and deepcopy fall back to this too, so they raise the same error.
    """
    raise TypeError("HocObject: Only Vector instance can be pickled")


def _as_index(idx, type_message):
    """Return *idx* as an int, as NEURON reads a subscript (PyLong_AsLong).

    That is the index protocol: a numpy integer or a bool is an index, a float
    is not and raises TypeError(*type_message*), with ``{}`` standing for its
    type's name.
    """
    try:
        return operator.index(idx)
    except TypeError:
        raise TypeError(type_message.format(type(idx).__name__)) from None


def _array_index(idx, size, type_message):
    """Return *idx* as an index into a HOC array of *size*, or None if outside.

    As NEURON's araychk, a negative index is outside the array.
    """
    i = _as_index(idx, type_message)
    return i if 0 <= i < size else None


def _subscripts(idx):
    """The subscripts of a member element, as a tuple: *idx* is None (a
    scalar), one index or a tuple of them."""
    if idx is None:
        return ()
    return (idx,) if isinstance(idx, int) else tuple(idx)


def _flat_index(indices, dims):
    """Position of the element at *indices* in HOC's row-major storage of an
    array of shape *dims*."""
    if len(dims) == 1:
        return indices[0]
    flat = 0
    for i, d in zip(indices, dims):
        flat = flat * d + i
    return flat


_UNKNOWN_ADDRESS = object()


class NrnRef(abc.ABC):
    """Abstract base class for NEURON references.

    Provides ``_push()`` and ``__getitem__``/``__setitem__`` interface.
    ``_push()`` is an internal protocol used by ``utils._push_args`` to place
    a typed pointer on NEURON's HOC stack before a C-API call.
    """

    __slots__ = ()

    __reduce_ex__ = refuse_pickle

    # What _push leaves on the stack, for utils._pop_args: "double_ptr",
    # "str" or "object".
    _slot = "double_ptr"
    # A reference with a cell of its own (h.ref(1)) equals only itself.
    _own_cell = False

    def __eq__(self, other):
        """Whether both hold the same address, as in NEURON (gap-115). Two that
        no longer hold one are equal there too."""
        if self is other:
            return True
        if not isinstance(other, NrnRef):
            return NotImplemented
        if self._own_cell or other._own_cell:
            return False
        mine, others = _target(self), _target(other)
        if mine is None or others is None:
            return mine is others
        if mine is _UNKNOWN_ADDRESS or others is _UNKNOWN_ADDRESS:
            return _names(self) == _names(other)
        return mine == others

    def __hash__(self):
        # Equal references can be found by different names (a child's 0 end is
        # its parent's node), and an address moves. NEURON's is a constant too.
        return object.__hash__(self) if self._own_cell else 0

    @abc.abstractmethod
    def _push(self, count=_SCRATCH):
        """Push the pointer. ``count[0]`` is raised just before the final
        ctypes push, with nothing in between: an interrupt is raised as a C
        call returns, so counting after the push could miss it (gap-84)."""
        raise NotImplementedError("_push() must be implemented by subclasses")

    def _pop(self):
        """Undo one successful ``_push`` during argument rollback."""
        _nrn_double_ptr_pop()

    @abc.abstractmethod
    def __repr__(self):
        raise NotImplementedError("__repr__ must be implemented by subclasses")

    @abc.abstractmethod
    def __getitem__(self, idx):
        raise NotImplementedError("__getitem__ must be implemented by subclasses")

    @abc.abstractmethod
    def __setitem__(self, idx, value):
        raise NotImplementedError("__setitem__ must be implemented by subclasses")

    def __len__(self):
        # All current Ref types wrap a single scalar. Subclasses that wrap
        # arrays must override this.
        return 1

    def get(self):
        return self[0]

    def set(self, value):
        """Set ``self[0] = value``; returns value for chaining. Return type is float."""
        self[0] = value
        return value


def _target(ref):
    """What a reference holds, to compare it: its address, None if it is dead,
    _UNKNOWN_ADDRESS where none can be asked for: a template's variable (gap-34), a
    whole array, an element past the end, or a member of an object whose
    wrapper is gone (gap-112: the object can still exist)."""
    from ._facades import _ref_address

    if isinstance(ref, _ObjectMemberRef) and ref._obj() is None:
        return _UNKNOWN_ADDRESS
    try:
        return _ref_address(ref)
    except ValueError:
        return None
    except (NotImplementedError, IndexError, TypeError):
        return _UNKNOWN_ADDRESS


def _names(ref):
    """What a reference was made from; an object by its HOC address."""
    slots = (
        slot for base in type(ref).__mro__ for slot in vars(base).get("__slots__", ())
    )
    values = [getattr(ref, slot) for slot in slots if slot != "_obj"]
    return [type(ref), *(getattr(value, "_obj", value) for value in values)]


class _ScalarRef(NrnRef):
    """Single-element NrnRef supporting only index 0."""

    __slots__ = ()

    def __getitem__(self, idx):
        if idx != 0:
            raise IndexError("Only index 0 is supported")
        return self._get()

    def __setitem__(self, idx, value):
        if idx != 0:
            raise IndexError("Only index 0 is supported")
        self._set(value)


def _push_double_ptr(ptr, count):
    count[0] += 1
    _nrn_double_ptr_push(ptr)


def _new_handle(sym, sec_ptr, x, index=0):
    """A core data_handle<double> to range variable *sym* at *x*, for the caller
    to free (_nrn_double_handle_free).

    It follows the value through nseg changes and storage moves and reads as
    NULL once NEURON freed it, so nothing here has to know which node is which.
    """
    handle = _nrn_double_handle_new(sym, sec_ptr, x, index)
    if handle:
        return handle
    if not _nrn_section_is_active(sec_ptr):
        raise ReferenceError("can't access a deleted section")
    err = _ERR_BUF()
    result = ctypes.c_double()
    _nrn_rangevar_get_nothrow(
        sym, sec_ptr, x, index, ctypes.byref(result), err, _ERR_BUF_SIZE
    )
    raise AttributeError(err.value.decode("utf-8", "replace") or _NODES_CHANGING)


def _locate(handle, sym, sec_ptr, x):
    """The center x of the node the value of *handle* (*sym*, a scalar) is in
    now, trying *x* first; None if NEURON freed it."""
    address = _nrn_double_handle_ptr(handle)
    if not address or not _nrn_section_is_active(sec_ptr):
        return None
    if _node_ptr_or_null(sym, sec_ptr, x) == address:
        return x
    for x in _PACKAGE.sections._nseg_xs(_nrn_nseg_get(sec_ptr)):
        if _node_ptr_or_null(sym, sec_ptr, x) == address:
            return x
    if not _node_ptr_or_null(_VOLTAGE_SYMBOL, sec_ptr, x):
        raise ReferenceError(_NODES_CHANGING)
    return None


# Python code that runs while NEURON frees or allocates nodes (a finalizer, a
# make_mechanism object's unref) gets no node: the tables have gaps then, and
# reading through them can crash.
_NODES_CHANGING = "not available while NEURON is changing a section's nodes"
_VOLTAGE_SYMBOL = _nrn_symbol(b"v")
_STALE = (None, None)
_C_DOUBLE_AT = ctypes.c_double.from_address

# Range variable name -> whether a handle to it goes stale. Not vext, whose
# handle is a bare address, nor i_membrane_, whose storage can be turned off,
# nor what a POINTER points at outside NEURON's storage. diam is listed because
# asking the core for its text runs a pending geometry recompute.
_COUNTED = {b"i_membrane_": False, b"v": True, b"diam": True}
# "_ref_<name>" -> (name, symbol) of the scalars found counted, for Segment's
# short path. A POINTER is never listed: its target decides each time.
REF_SYMBOLS = {}


def _is_counted(name, sym, sec_ptr, x, index):
    counted = _COUNTED.get(name)
    if counted is None:
        buf = ctypes.create_string_buffer(64)
        length = _nrn_rangevar_handle_str(sym, sec_ptr, x, index, buf, len(buf))
        counted = length >= 0 and b"{raw=" not in buf.value
        text = name.decode("utf-8")
        if length >= 0 and not _PACKAGE.sections._is_pointer_rangevar(text, sym):
            _COUNTED[name] = counted
    return counted


class NrnRangeVarRef(NrnRef):
    """Pointer reference to a segment range variable: ``seg._ref_v``.

    As NEURON's, a data handle: it does not keep its section alive.
    """

    __slots__ = ("_sec", "_sec_ref", "_x", "_name", "_sym", "_index", "_handle", "_at")

    # _index is the element of a range variable array (None for a scalar);
    # NrnRangeArrayRef makes these for seg._ref_<array>[i].
    # _at is (storage change count, the double there then).
    def __init__(self, sec, x, name, index=None, sym=None, handle=None):
        self._handle = handle
        if name.__class__ is not bytes:
            name = name.encode("utf-8")
        if sym is None:
            sym = _nrn_symbol(name)
            if sym is None:
                raise NameError(f"No such mechanism or variable: {name}")
        self._index = index
        if sec.is_pysec():
            self._sec = None
            self._sec_ref = weakref.ref(sec)
        else:
            self._sec = sec
            self._sec_ref = None
        self._x = x
        self._name = name
        self._sym = sym
        self._at = _STALE
        if handle:
            return
        if _is_counted(name, sym, sec._sec, x, index or 0):
            self._handle = _new_handle(sym, sec._sec, x, index or 0)
            if index is None and name in _COUNTED:
                REF_SYMBOLS["_ref_" + name.decode("utf-8")] = name, sym
        else:
            self.__class__ = _NodeRangeVarRef
            if 0.0 < x < 1.0:
                self._handle = _new_handle(_VOLTAGE_SYMBOL, sec._sec, x)

    def __del__(self, _free=_nrn_double_handle_free):
        _free(self._handle)

    def __repr__(self):
        # Usable after the section is gone. One that can no longer be read
        # says "died", as NEURON's data_handle repr does.
        sec = self._sec if self._sec is not None else self._sec_ref()
        target = f"{sec}({self._x}).{self._name.decode('utf-8')}"
        if self._index is not None:
            target += f"[{self._index}]"
        try:
            self._cell(0)
        except (ReferenceError, RuntimeError, ValueError):
            return f"<NrnRef to {target}: died>"
        described = self._handle_text(sec)
        return described if described is not None else f"<NrnRef to {target}>"

    def _handle_text(self, sec):
        """NEURON's text for the reference, from the core (gap-65), or None."""
        x = self._x if sec is None else self._where(sec)
        if sec is None or x is None:
            return None
        buf = ctypes.create_string_buffer(256)
        args = self._sym, sec._sec, x, self._index or 0
        length = _nrn_rangevar_handle_str(*args, buf, len(buf))
        if length < 0:
            return None
        if length >= len(buf):
            buf = ctypes.create_string_buffer(length + 1)
            _nrn_rangevar_handle_str(*args, buf, len(buf))
        return buf.value.decode("utf-8", errors="replace")

    def _where(self, sec):
        """The x of its node now, or None: where a new handle has its address."""
        address = _nrn_double_handle_ptr(self._handle)
        args = self._sym, sec._sec
        for x in (self._x, *_PACKAGE.sections._nseg_xs(_nrn_nseg_get(sec._sec))):
            handle = _nrn_double_handle_new(*args, x, self._index or 0)
            found = _nrn_double_handle_ptr(handle) == address
            _nrn_double_handle_free(handle)
            if found:
                return x
        return None

    def _push(self, count=_SCRATCH):
        count[0] += 1
        if not _nrn_double_handle_push(self._handle):
            count[0] -= 1  # nothing was pushed
            raise RuntimeError("Invalid pointer")

    def _cell(self, offset):
        """(storage change count, the double *offset* elements on)."""
        while True:
            seen = _storage_changes[0]
            address = _nrn_double_handle_ptr(self._handle)
            if not address:
                raise ValueError("Invalid data_handle")
            box = _C_DOUBLE_AT(address + 8 * offset)
            if seen == _storage_changes[0]:
                return seen, box

    def _element(self, idx):
        # NEURON's element pointer indexes relative to itself:
        # seg._ref_xg[0][1] is xg[1], and seg._ref_xg[1][-1] is xg[0].
        name = self._name.decode("utf-8")
        length = _PACKAGE.sections._get_symbol_info(name)[3]
        if not 0 <= self._index + idx < length:
            raise IndexError(
                f"{name}[{self._index}] next_array_element({idx}): out of range"
            )
        return idx

    # A gc pass (any Python call may run one) can free or move storage: the
    # count is compared last, with nothing between it and the access.
    def __getitem__(self, idx):
        if type(idx) is not int:  # __index__ can delete this node
            idx = _as_index(idx, "indices must be integers, not {}")
        if self._index is not None:
            offset, at = self._element(idx), _STALE
            while at[0] != _storage_changes[0]:
                at = self._cell(offset)
            return at[1].value
        if idx != 0:
            raise IndexError("Only index 0 is supported")
        at = self._at
        while at[0] != _storage_changes[0]:
            at = self._at = self._cell(0)
        return at[1].value

    def __setitem__(self, idx, value):
        if type(idx) is not int:
            idx = _as_index(idx, "indices must be integers, not {}")
        if type(value) is not float and type(value) is not int:
            self[idx]  # NEURON checks before it calls __float__
            value = _as_double(value)  # user code may run: before the access
        if self._index is not None:
            offset, at = self._element(idx), _STALE
            while at[0] != _storage_changes[0]:
                at = self._cell(offset)
        else:
            if idx != 0:
                raise IndexError("Only index 0 is supported")
            at = self._at
            while at[0] != _storage_changes[0]:
                at = self._at = self._cell(0)
        at[1].value = value


class _NodeRangeVarRef(NrnRangeVarRef):
    """A reference whose own handle would not go stale (see _COUNTED).

    Its handle is to v, so it follows the node; the variable is looked up there
    on every access.
    """

    __slots__ = ()

    def _where(self, sec):
        if self._handle is None:
            return self._x
        return _locate(self._handle, _VOLTAGE_SYMBOL, sec._sec, self._x)

    def _segment(self, error, message):
        sec = self._sec if self._sec is not None else self._sec_ref()
        if sec is None or not _nrn_section_is_active(sec._sec):
            raise error(message)
        x = self._where(sec)
        if x is None:
            raise error(message)
        return sec(x)

    def _cell(self, offset):
        return self[offset]

    def _push(self, count=_SCRATCH):
        seg = self._segment(RuntimeError, "Invalid pointer")
        _PACKAGE.sections._ensure_rangevar_topology(
            seg._sec._sec, seg._x, self._name.decode("utf-8")
        )
        err = _ERR_BUF()
        args = self._sym, seg._sec._sec, seg._x, self._index or 0
        count[0] += 1
        if _nrn_rangevar_push_nothrow(*args, err, _ERR_BUF_SIZE):
            count[0] -= 1  # nothing was pushed
            raise RuntimeError(err.value.decode("utf-8", "replace"))

    def _access(self, idx, *value):
        if type(idx) is not int:
            idx = _as_index(idx, "indices must be integers, not {}")
        seg = self._segment(ValueError, "Invalid data_handle")
        name = self._name.decode("utf-8")
        try:
            if self._index is not None:
                target, key = getattr(seg, name), self._index + self._element(idx)
                return operator.setitem(target, key, *value) if value else target[key]
            if idx != 0:
                raise IndexError("Only index 0 is supported")
            return setattr(seg, name, *value) if value else getattr(seg, name)
        except AttributeError:
            raise ValueError("Invalid data_handle") from None

    def __getitem__(self, idx):
        return self._access(idx)

    def __setitem__(self, idx, value):
        if type(idx) is not int:
            idx = _as_index(idx, "indices must be integers, not {}")
        if type(value) is not float and type(value) is not int:
            self[idx]  # NEURON checks before it calls __float__
            value = _as_double(value)
        self._access(idx, value)


class NrnRangeArrayRef(NrnRef):
    """``seg._ref_<array>`` / ``seg.mech._ref_<array>``: ``[i]`` points at element ``i``.

    Like NEURON's ``nrn.RangeVar``, it has a len() and iterates over the
    element pointers, but is not itself a pointer: ``vec.record(seg._ref_xg)``
    fails where ``vec.record(seg._ref_xg[1])`` records ``xg[1]``.
    """

    __slots__ = ("_sec", "_x", "_name")
    _own_cell = True

    def __reduce_ex__(self, protocol):
        raise TypeError("cannot pickle 'nrn.RangeVar' object")

    def __init__(self, sec, x, name):
        self._sec = sec
        self._x = x
        self._name = name

    def __len__(self):
        return _symbol_info(self._name.encode("utf-8"))[3]

    def _resolve(self, idx):
        i = _as_index(idx, "indices must be integers, not {}")
        size = len(self)  # after any __index__ callback
        if i < 0:
            i += size
        if not 0 <= i < size:
            raise IndexError(self._name)
        return i

    def __getitem__(self, idx):
        idx = self._resolve(idx)
        # NEURON finds the node and checks the mechanism here, not at _ref_<name>.
        _PACKAGE.sections._ArrayRangeVar(self._sec, self._x, self._name)[idx]
        return NrnRangeVarRef(self._sec, self._x, self._name, idx)

    def __setitem__(self, idx, value):
        self[idx][0] = value

    def __iter__(self):
        for i in range(len(self)):
            yield self[i]

    def _push(self, count=_SCRATCH):
        raise RuntimeError(
            f"{self._name} is a range variable array; pass a pointer to one "
            f"element, e.g. _ref_{self._name}[0]"
        )

    def __repr__(self):
        return f"<NrnRef to {self._sec}({self._x}).{self._name}[]>"


class NrnVarRef(_ScalarRef):
    """Pointer reference to a global HOC double variable.

    Obtained via ``n._ref_t`` / ``n._ref_celsius`` etc. Used as a HOC
    pointer argument where a callable needs to read or write the global
    over time.
    """

    __slots__ = ("_name", "_sym")

    # Only doubles (subtype 0/2) are supported. Subtype 1 (integer globals)
    # would need POINTER(c_int) handling in _push and __getitem__.
    def __init__(self, name):
        if not isinstance(name, bytes):
            name = name.encode("utf-8")
        self._name = name
        self._sym = _top_level_symbol(self._name)
        if self._sym is None:
            raise NameError(f"No such mechanism or variable: {self._name}")

    def __repr__(self):
        return f"<NrnRef to n.{self._name.decode()}>"

    def _push(self, count=_SCRATCH):
        # A raw double*, so the HOC function being called (typically
        # Vector.record) can store the address and read it later. The C API
        # has no symbol-pointer push.
        _push_double_ptr(_nrn_symbol_dataptr(self._sym), count)

    def _get(self):
        return _nrn_symbol_dataptr(self._sym)[0]

    def _set(self, value):
        _nrn_symbol_dataptr(self._sym)[0] = value


class _ObjectMemberRef(_ScalarRef):
    """A reference to an object's member, which does not keep the object."""

    __slots__ = ("_obj", "_hoc_object")

    def _bind(self, obj):
        self._obj = weakref.ref(obj)
        self._hoc_object = obj._obj  # its address, only to compare


class NrnObjectPropertyRef(_ObjectMemberRef):
    """Pointer reference to a HOC-object property (e.g. ``ic._ref_amp``).

    Obtained via ``obj._ref_<prop>``. Optional ``idx`` selects an entry
    of an array property. Holds the object as a weakref; raises
    ``ReferenceError`` if the host object is deleted.
    """

    __slots__ = ("_name", "_idx")

    def __init__(self, obj, name, idx=None):
        self._bind(obj)
        if not isinstance(name, bytes):
            name = name.encode("utf-8")
        self._name = name
        self._idx = idx

    def __repr__(self):
        obj = self._obj()
        clsname = getattr(obj, "_class_name", "?")
        name = self._name.decode("utf-8")
        suffix = "" if self._idx is None else f"[{self._idx}]"
        return f"<NrnRef to {clsname}.{name}{suffix}>"

    def _owner(self):
        """The object, checked before its property data is touched.

        The weakref catches a collected wrapper. A point process that is in no
        section (never placed, or its section is deleted) has no data, and
        reading, writing or pushing its property would abort. Same guard as the
        direct ic.amp path, where NEURON says "No value"; its reference is a
        dead data_handle.
        """
        obj = self._obj()
        if obj is None:
            raise ReferenceError("Referenced object no longer exists")
        try:
            obj._check_located()
        except TypeError:
            raise ValueError("Invalid data_handle") from None
        return obj

    def _push(self, count=_SCRATCH):
        # idx=None: scalar property; idx=int: that array element.
        try:
            obj = self._owner()
        except ValueError:
            raise RuntimeError("Invalid pointer") from None  # NEURON's HOC error
        if self._idx is None:
            _property_push_checked(obj._obj, self._name, count)
        else:
            _property_array_push_checked(obj._obj, self._name, int(self._idx), count)

    def _get(self):
        obj = self._owner()
        if self._idx is None:
            return _property_get_checked(obj._obj, self._name)
        return _property_array_get_checked(obj._obj, self._name, int(self._idx))

    def _set(self, value):
        if type(value) is not float and type(value) is not int:
            value = _as_double(value)  # user code may run: before the checks
        obj = self._owner()
        if self._idx is None:
            _ref_property_set_checked(obj._obj, self._name, value)
        else:
            _ref_property_array_set_checked(obj._obj, self._name, int(self._idx), value)


class _TemplateMemberRef(_ObjectMemberRef):
    """Weakref-backed view of a user HOC template member."""

    __slots__ = ("_name",)

    def __init__(self, obj, name):
        self._bind(obj)
        self._name = name

    def _owner(self):
        obj = self._obj()
        if obj is None:
            raise ReferenceError("Referenced object no longer exists")
        return obj


class NrnHocTemplateVarRef(_TemplateMemberRef):
    """Safe scalar view of a user HOC template's numeric dataspace member.

    The public property-pointer API is only valid for C++ template properties;
    using it on a pure HOC template dereferences a null ``steer`` callback.
    Python-side reads and writes therefore use the same HOC trampolines as
    ``Object`` attribute access. A public dataspace-pointer API is still needed
    before this ref can be pushed to HOC calls such as ``Vector.record``.
    """

    __slots__ = ("_idx",)

    def __init__(self, obj, name, idx=None):
        super().__init__(obj, name)
        self._idx = idx

    def _push(self, count=_SCRATCH):
        # gap-34: nrn_property_element_ptr exists and NrnMatrixElementRef uses it.
        # Whether it reaches a template VAR is not tested, so this stays a raise.
        raise NotImplementedError(
            "pushing a reference to a user HOC-template variable requires "
            "a public object-dataspace pointer API (gap-34)"
        )

    def _get(self):
        return _PACKAGE.object._read_hoc_template_var(
            self._owner(), self._name, self._idx
        )

    def _set(self, value):
        _PACKAGE.object._write_hoc_template_var(
            self._owner(), self._name, value, self._idx
        )

    def __repr__(self):
        clsname = getattr(self._obj(), "_class_name", "?")
        suffix = "".join(f"[{i}]" for i in _subscripts(self._idx))
        return f"<NrnRef to HOC template {clsname}.{self._name}{suffix}>"


class NrnHocTemplateStrRef(_TemplateMemberRef):
    """``obj._ref_<strdef>`` of a HOC template object: ``[0]`` reads and
    writes the strdef, as NEURON's string reference does.

    It cannot be passed to HOC: that needs the strdef's ``char**``, which no
    C API gives. Holds the object as a weakref.
    """

    __slots__ = ()
    _own_cell = True

    def _push(self, count=_SCRATCH):
        raise NotImplementedError(
            f"a reference to strdef '{self._name}' of a HOC template object "
            "cannot be passed to HOC"
        )

    def _get(self):
        return _PACKAGE.object._read_hoc_template_string(self._owner(), self._name)

    def _set(self, value):
        _PACKAGE.object._write_hoc_template_string(self._owner(), self._name, value)

    def __repr__(self):
        clsname = getattr(self._obj(), "_class_name", "?")
        return f"<NrnRef to HOC template {clsname}.{self._name}>"


class NrnTopStrRef(NrnRef):
    """``h._ref_<strdef>`` of a top-level strdef: ``[0]`` reads and writes
    the string, as NEURON's string reference does.

    It cannot be passed to HOC: that needs the strdef's ``char**``, which no
    C API gives.
    """

    __slots__ = ("_name",)
    _own_cell = True

    def __init__(self, name):
        self._name = name

    def _push(self):
        raise NotImplementedError(
            f"a reference to strdef '{self._name}' cannot be passed to HOC"
        )

    def __getitem__(self, idx):
        if idx != 0:
            raise IndexError("index for hoc ref must be 0")

        return getattr(_PACKAGE._n, self._name)

    def __setitem__(self, idx, value):
        if idx != 0:
            raise IndexError("index for hoc ref must be 0")

        setattr(_PACKAGE._n, self._name, value)

    def __repr__(self):
        return f'<hoc ref pstr "{self[0]}">'  # NEURON's text


class NrnVectorElementRef(_ScalarRef):
    """Pointer to element ``i`` of a Vector, ``vec._ref_x[i]``.

    Pushed as the address in the Vector's data, as NEURON's pointer is; it
    follows the Vector only until the Vector is resized. Holds the Vector.
    """

    __slots__ = ("_vec", "_index")

    def __init__(self, vec, index):
        self._vec = vec
        self._index = index

    def _address(self):
        size = _nrn_vector_capacity(self._vec._obj)
        if not 0 <= self._index < size:
            raise IndexError(f"Vector index {self._index} out of range for size {size}")
        return ctypes.cast(
            ctypes.addressof(_nrn_vector_data(self._vec._obj).contents)
            + 8 * self._index,
            ctypes.POINTER(ctypes.c_double),
        )

    def _push(self, count=_SCRATCH):
        _push_double_ptr(self._address(), count)

    def _get(self):
        return self._address()[0]

    def _set(self, value):
        self._address()[0] = float(value)

    def __repr__(self):
        return f"<NrnRef to {self._vec.hname()}.x[{self._index}]>"


def _double_array_data(name, dims):
    """Base ``double*`` of top-level ``double name[...]`` with shape ``dims``.

    Looked up on every access: redeclaring the array reallocates it.
    """
    sym = _top_level_symbol(name.encode("utf-8"))
    current = symbol_array_dims(sym)
    if not current:
        raise TypeError(f"'{name}' is no longer an array")
    if current != dims:
        raise TypeError(f"'{name}' was redeclared with dimensions {current}")
    data = _nrn_symbol_dataptr(sym)
    if not data:
        raise RuntimeError(f"no data pointer for HOC array '{name}'")
    return data


class NrnDoubleArrayElementRef(NrnRef):
    """Pointer to an element of a top-level double array, ``n._ref_a[i][j]``.

    As NEURON's pointer, ``[k]`` reads the element ``k`` places further on in
    the array's row-major storage (``_ref_a[0][0][6]`` is ``a[1][2]`` for
    ``double a[3][4]``); unlike NEURON's raw pointer, reading past the end of
    the array raises.
    """

    __slots__ = ("_name", "_dims", "_flat")

    def __init__(self, name, dims, flat):
        self._name = name
        self._dims = dims
        self._flat = flat

    def _address(self, offset=0):
        offset = _as_index(offset, "indices must be integers, not {}")
        data = _double_array_data(self._name, self._dims)
        total = 1
        for d in self._dims:
            total *= d
        element = self._flat + offset
        if not 0 <= element < total:
            raise IndexError(self._name)
        return ctypes.cast(
            ctypes.addressof(data.contents) + 8 * element,
            ctypes.POINTER(ctypes.c_double),
        )

    def _push(self, count=_SCRATCH):
        _push_double_ptr(self._address(), count)

    def __getitem__(self, idx):
        return self._address(idx)[0]

    def __setitem__(self, idx, value):
        self._address(idx)[0] = float(value)

    def __repr__(self):
        return f"<NrnRef to {self._name}[{self._flat}]>"


class NrnMatrixElementRef(NrnRef):
    """Pointer to element ``(i, j)`` of a Matrix, ``m._ref_x[i][j]``.

    As NEURON's pointer, ``[k]`` reads the element ``k`` places further on in
    row-major order (``_ref_x[0][0][ncol]`` is ``x[1][0]``), within the
    matrix. Pushing it needs nrn_property_element_ptr (nrn#3900). Holds the
    Matrix.
    """

    __slots__ = ("_matrix", "_flat")

    def __init__(self, matrix, row, col):
        self._matrix = matrix
        self._flat = row * int(matrix.ncol()) + col

    def _element(self, offset=0):
        offset = _as_index(offset, "indices must be integers, not {}")
        nrow, ncol = int(self._matrix.nrow()), int(self._matrix.ncol())
        flat = self._flat + offset
        if not 0 <= flat < nrow * ncol:
            raise IndexError(f"{self._matrix.hname()}.x")
        return divmod(flat, ncol)

    def _push(self, count=_SCRATCH):
        row, col = self._element()
        indices = (ctypes.c_int * 2)(row, col)
        ptr = ctypes.POINTER(ctypes.c_double)()
        err = _ERR_BUF()
        if _nrn_property_element_ptr(
            self._matrix._obj,
            b"x",
            indices,
            2,
            ctypes.byref(ptr),
            err,
            _ERR_BUF_SIZE,
        ):
            raise RuntimeError(err.value.decode("utf-8", "replace"))
        _push_double_ptr(ptr, count)

    def __getitem__(self, idx):
        return float(self._matrix.getval(*self._element(idx)))

    def __setitem__(self, idx, value):
        self._matrix.setval(*self._element(idx), float(value))

    def __repr__(self):
        row, col = divmod(self._flat, max(int(self._matrix.ncol()), 1))
        return f"<NrnRef to {self._matrix.hname()}.x[{row}][{col}]>"


class NrnArrayPropertyRef(NrnRef):
    """``obj._ref_<array>``: ``[i]`` is a reference to element ``i``.

    As in NEURON, pushed bare it points at element 0, and it has no len().
    """

    __slots__ = ("_owner", "_name", "_size")

    def __reduce_ex__(self, protocol):
        # Pickles as its owner allows: NEURON pickles vec._ref_x (loading it
        # back as the Vector) and refuses any other owner.
        return object.__reduce_ex__(self, protocol)

    def __init__(self, owner, name, size):
        self._owner = owner
        self._name = name
        self._size = size

    def __len__(self):
        raise TypeError("Most HocObject have no len()")

    def __getitem__(self, idx):
        i = _array_index(idx, self._size, "array reference index must be an integer")
        if i is None:
            raise IndexError(
                f"index {idx} out of range [0, {self._size}) for {self._name}"
            )
        return self._owner._property_ref(self._name, idx=i)

    def __setitem__(self, idx, value):
        self[idx][0] = value

    def _push(self, count=_SCRATCH):
        self[0]._push(count)

    def __repr__(self):
        # Not owner.hname(): a template member named hname would be that.

        return (
            f"<NrnRef to {_PACKAGE.object._instance_hname(self._owner)}.{self._name}>"
        )


class NrnDoubleRef(_ScalarRef):
    """Fresh anonymous double cell, like real NEURON's ``h.ref(3.0)``.

    Owns a Python ``c_double`` and pushes its address as a HOC ``$&1``
    pointer arg (``hoc_pushpx`` equivalent). HOC ``$&1 = v`` writes in place,
    so a Python-owned cell is safe (unlike the string case). Settable from
    both sides via ``r[0]``.
    """

    __slots__ = ("_cell",)
    _own_cell = True

    def __init__(self, value=0.0):
        self._cell = ctypes.c_double(float(value))

    def __repr__(self):
        return f"<NrnDoubleRef {self._cell.value!r}>"

    def _push(self, count=_SCRATCH):
        _push_double_ptr(
            ctypes.cast(ctypes.byref(self._cell), ctypes.POINTER(ctypes.c_double)),
            count,
        )

    def _get(self):
        return self._cell.value

    def _set(self, value):
        self._cell.value = float(value)


class NrnRawDoubleRef(_ScalarRef):
    """A reference to a double at a raw address, e.g. a numpy array element.

    NEURON's ``numpy_element_ref(array, i)`` (no bounds checking). Holds the
    owner (the array) so the memory outlives the reference.
    """

    __slots__ = ("_address", "_owner")

    def __init__(self, address, owner=None):
        self._address = int(address)
        self._owner = owner

    def __repr__(self):
        return f"<NrnRawDoubleRef 0x{self._address:x}>"

    def _push(self, count=_SCRATCH):
        _push_double_ptr(
            ctypes.cast(self._address, ctypes.POINTER(ctypes.c_double)), count
        )

    def _get(self):
        return ctypes.c_double.from_address(self._address).value

    def _set(self, value):
        ctypes.c_double.from_address(self._address).value = float(value)


def numpy_element_ref(numpy_array, index):
    """A HOC reference to element `index` of a contiguous float64 array, as
    neuron.numpy_element_ref. No bounds checking, as in NEURON."""
    address = numpy_array.ctypes.data + int(index) * ctypes.sizeof(ctypes.c_double)
    return NrnRawDoubleRef(address, numpy_array)


class NrnStrRef(_ScalarRef):
    """Fresh anonymous string cell, like real NEURON's ``h.ref('')``.

    Backs a libc-``strdup`` ``char*`` (a ``c_void_p`` cell) and pushes the
    cell's address as a HOC ``$s1`` string pointer arg (``hoc_pushstr``
    equivalent, ``nrn_str_push(char**)``).

    The cell must be libc-allocated (or NULL). On ``$s1 = "..."``,
    ``hoc_assign_str`` ``free()``s the current ``char*`` and stores an
    ``emalloc``'d (``std::malloc``) copy, so Python-owned ctypes string memory
    would corrupt the heap. See ``nrnpy_hoc.cpp`` ``mkref`` / ``hoc_assign_str``;
    covered by a 50-writeback HOC stress test (``tests/regression/test_hoc_ref.py``
    ``test_str_ref_repeated_hoc_writeback_no_corruption``).
    Python-side ``r[0] = s`` does the same: ``free`` the old, ``strdup`` the
    new. ``__del__`` frees the final buffer.
    """

    __slots__ = ("_cell", "_nrn_guard", "__weakref__")  # see _release
    _own_cell = True

    def __init__(self, value=""):
        if isinstance(value, bytes):
            data = value
        else:
            data = str(value).encode("utf-8")
        libc = _get_libc()
        self._cell = ctypes.c_void_p(libc.strdup(data))
        if type(self).__del__ is not _STR_REF_DEL:  # need not call ours
            _release.keep(self, _free_str_cell, self._cell)

    def __repr__(self):
        return f"<NrnStrRef {self[0]!r}>"

    _slot = "str"

    def _push(self, count=_SCRATCH):
        ptr = ctypes.cast(ctypes.addressof(self._cell), ctypes.POINTER(ctypes.c_char_p))
        count[0] += 1
        _nrn_str_push(ptr)

    def _pop(self):
        _nrn_str_pop()

    def _get(self):
        if not self._cell.value:
            return ""
        return ctypes.string_at(self._cell.value).decode("utf-8")

    def _set(self, value):
        data = value if isinstance(value, bytes) else str(value).encode("utf-8")
        libc = _get_libc()
        old = self._cell.value
        self._cell.value = libc.strdup(data)
        if old:
            libc.free(old)

    def __del__(self, _finalizing=sys.is_finalizing):
        if _finalizing():  # as Object.__del__
            return
        # Guarded for a half-constructed instance (strdup or _get_libc failed).
        cell = getattr(self, "_cell", None)
        if cell is None:
            return
        if type(self).__del__ is not _STR_REF_DEL and _release.has_token(self):
            return  # a subclass __del__ called this; the token releases
        if _release.IN_GC[0]:  # later finalizers of the pass may use or fill it
            _release.defer(self, _free_str_cell, cell)
        else:
            _free_str_cell(cell)


def _free_str_cell(cell):
    ptr = cell.value
    if ptr:
        cell.value = None  # an explicit __del__() call frees once
        try:
            _get_libc().free(ptr)
        except Exception:
            pass


_STR_REF_DEL = NrnStrRef.__del__
_release.hide(NrnStrRef)


def _release_object(obj):
    """Drop a reference cell's reference to HOC object *obj*.

    The last reference to a template cell (or a List of them) deletes its
    sections, so that moves the model epoch, as Object.__del__ does (gap-68).
    """

    # Read the class before the object can go.
    class_name = (_api._nrn_class_name(obj) or b"").decode("utf-8", "replace")
    _api._nrn_object_unref(obj)
    if _PACKAGE.object._may_own_sections(class_name):
        _PACKAGE._bump_model_epoch()


class NrnObjectRef(_ScalarRef):
    """Fresh anonymous object cell, like real NEURON's ``h.ref(obj)`` / ``h.ref(None)``.

    Holds an ``Object*`` cell (NULL for ``None``) and pushes its address as a
    HOC objref pointer arg (``Object**``, via ``nrn_object_ptr_push``).
    Invariant: the cell owns exactly one reference to its content, or holds
    NULL. ``hoc_assign_obj`` (``$o1 = x``) unrefs the old content and refs the
    new, preserving it. The cell takes its reference at construction
    (``nrn_object_ref``) and releases it in ``__del__`` (``nrn_object_unref``).
    ``r[0]`` refs the content again before wrapping, so the returned ``Object``
    owns its own reference, independent of the cell.

    Foreign Python objects use the active PythonObject provider and read back
    as the original Python value, not a second HOC wrapper.
    """

    __slots__ = ("_cell", "_nrn_guard", "__weakref__")  # see _release
    _own_cell = True

    def __init__(self, value=None):
        self._cell = ctypes.c_void_p(0)
        if type(self).__del__ is not _OBJECT_REF_DEL:  # need not call ours
            _release.keep(self, _release_object_cell, self._cell)
        self[0] = value

    def __repr__(self):
        return f"<NrnObjectRef {self[0]!r}>"

    _slot = "object"

    def _push(self, count=_SCRATCH):
        _object_ptr_push(ctypes.byref(self._cell), count)

    def _pop(self):
        _discard_object_stack_value()

    def _get(self):
        ptr = self._cell.value
        if not ptr:
            return None
        # Conversion consumes a reference even for PythonObject payloads; the
        # cell keeps its own.

        _nrn_object_ref(ptr)
        # Pass the raw int, not c_void_p: Object._obj is an int everywhere
        # (nrn_object_pop's c_void_p restype yields one) and Object.__eq__
        # compares it, so a c_void_p would make a round-tripped object
        # unequal to its source.
        return _PACKAGE.utils._wrap_owned_object(ptr)

    def _set(self, value):
        old = self._cell.value
        if value is None:
            new_ptr = None
        elif isinstance(value, _PACKAGE.object.Object):
            new_ptr = value._obj
            _nrn_object_ref(new_ptr)  # cell claims a ref to the new content
        else:
            new_ptr = _PACKAGE.utils._new_python_object(value)
        # Acquire before replacing: failed conversion leaves the old cell intact.
        self._cell.value = new_ptr
        if old:
            _release_object(old)  # release the old content

    def __del__(self, _finalizing=sys.is_finalizing):
        # Release the cell's one reference. Guarded like Object.__del__ against
        # interpreter teardown and half-constructed instances.
        if _finalizing():
            return
        cell = getattr(self, "_cell", None)
        if cell is None:
            return
        if type(self).__del__ is not _OBJECT_REF_DEL and _release.has_token(self):
            return  # a subclass __del__ called this; the token releases
        if _release.IN_GC[0]:  # later finalizers of the pass may use or fill it
            _release.defer(self, _release_object_cell, cell)
        elif cell.value:
            _release_object_cell(cell)


def _release_object_cell(cell):
    ptr = cell.value
    if ptr:
        cell.value = None  # an explicit __del__() call releases once
        try:
            _release_object(ptr)
        except Exception:
            pass


_OBJECT_REF_DEL = NrnObjectRef.__del__
_release.hide(NrnObjectRef)


def _require_pointer_source(ref):
    """Raise NEURON's ValueError unless *ref* names a double variable.

    A POINTER is a data handle. A fresh value cell (``h.ref(...)``) or a string
    reference pushes something else, which the core's pop does not take: its
    C++ exception terminates the process. ``nrn_pointer_assign`` in NEURON
    answers every such reference with this ValueError.
    """
    if isinstance(
        ref,
        (
            NrnDoubleRef,
            NrnStrRef,
            NrnObjectRef,
            NrnTopStrRef,
            NrnHocTemplateStrRef,
        ),
    ):
        raise ValueError("must be a hoc pointer")
