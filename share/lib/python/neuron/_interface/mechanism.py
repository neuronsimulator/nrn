"""Mechanism, DensityMechanism, and RangeVar wrappers for mechanism access."""
# The sections module and the package import this one first: they are reached
# as _PACKAGE.<name> at call time (see sections.py).
import ctypes

from .api import (
    _refused_double,
    _to_double,
    _nrn_section_is_active,
    _ERR_BUF,
    _ERR_BUF_SIZE,
    HOC_LOCK,
    TYPES,
    _ensure_topology,
    _nrn_rangevar_get_nothrow as _RANGEVAR_GET_NOTHROW,
    _nrn_rangevar_get_or_nan as _RANGEVAR_GET_OR_NAN,
    _nrn_rangevar_set_nothrow as _RANGEVAR_SET_NOTHROW,
    _data_changes_mv as _DATA_CHANGES,
    _node_ptr_or_null,
    _nrn_double_handle_free,
    _storage_changes,
    _C_DOUBLE_FROM_ADDR,
    _nrn_rangevar_ptr_or_null as _RANGEVAR_PTR_OR_NULL,
    _RV_INDEX,
    _RV_ERR,
    _RV_ERR_SIZE,
    _tree_changed as _TREE_CHANGED,
    _nrn_setpointer_pop,
    _N_MEMB_FUNC,
    _nrn_kschan_symbol_changes,
    _nrn_symbol,
    _nrn_symbol_type as _NRN_SYMBOL_TYPE,
    _PACKAGE,
)
from .nrnref import (
    _VOLTAGE_SYMBOL,
    _locate,
    _new_handle,
    NrnRangeArrayRef,
    NrnRangeVarRef,
    NrnRef,
    _require_pointer_source,
)
from .utils import (
    _DELETED_SECTION,
    _name_error,
    FuncWrapper,
    _try_wrap_density_nmodlrandom,
    expose_hoc_names,
    list_functions,
)


# Mechanisms that are always present and should be skipped during iteration
# (matches real NEURON's segment iteration behavior).
_SKIP_MECHS = frozenset({"morphology", "capacitance"})
_set_slot = object.__setattr__
_NO_ENTRIES = {}


def _mech_cache_rv(mech, name, seen, ptr):
    box = _C_DOUBLE_FROM_ADDR(ptr)
    if _DATA_CHANGES[0] == seen:
        rv = mech._Mechanism__nrn_rv
        if rv is None:
            _SET_MECH_RV(mech, {name: (seen, box)})
        else:
            rv[name] = (seen, box)
        return True
    return False


# Per-mechanism attribute cache, shared across all instances of the same
# mechanism type. Structure: {mech_name: {attr_name: (full_name, sym, sym_type)}}
# where attr_name is the unsuffixed user-facing name ('gnabar') and
# full_name is the resolved HOC symbol ('gnabar_hh').
#
# WHY: avoids encode + nrn_symbol + nrn_symbol_type on every `seg.hh.gnabar`
# read. Same approach as sections._SYMBOL_INFO_CACHE (real NEURON keeps the
# equivalent pmech_types/rangevars_ dicts at nrnpy_nrn.cpp:3146-3155). With the
# Mechanism instance cache on Segment this takes seg.hh.gnabar from ~10x+
# overhead to ~2-3x (current figures: benchmarks/python/canonical_constants.py).
# INVALIDATES: sections.forget_stale_symbols drops an entry whose name now
# resolves to another symbol (KSChan, gap-94). A later nrn_load_dll adds
# mechanisms without disturbing existing entries.
_MECH_ATTR_CACHE = {}


# What _all_density_mechanism_names last listed: [names, (n_memb_func,
# nrn_kschan_symbol_changes)].
_MECHANISM_NAMES = [None, None]


def _all_density_mechanism_names():
    """Return a list of all density mechanism names in registration order,
    excluding morphology and capacitance (matching real NEURON's iteration
    behavior).

    The symbol-table walk behind it costs ~340 us, so it is kept until the
    set can have changed: a new mechanism (KSChan creation, nrn_load_dll, any
    register_mech) raises n_memb_func, a KSChan rename its own count. Callers
    get a copy: one sorts it.
    """
    entry = _MECHANISM_NAMES
    # approach A-44: n_memb_func (a private global) is still read. It is the only
    # signal for a new mechanism type; nrn_kschan_symbol_changes (gap-94) counts
    # KSChan renames only.
    seen = (_N_MEMB_FUNC.value, _nrn_kschan_symbol_changes())
    if entry[1] == seen:
        return list(entry[0])
    mechs = [
        (subtype, name)
        for name, (type_, subtype) in list_functions().items()
        if type_ == TYPES.MECHANISM and name not in _SKIP_MECHS
    ]
    mechs.sort()
    names = [name for _, name in mechs]
    _MECHANISM_NAMES[:] = [names, seen]
    return list(names)


# n_memb_func when expose_mechanism_names last ran.
NAMES_SEEN = [None]


def expose_mechanism_names():
    """Give Segment, Section and Mechanism a HocName for every mechanism and
    range variable (gap-66). Run at import and after a HOC call that added
    a mechanism type (_bump_model_epoch)."""
    NAMES_SEEN[0] = _N_MEMB_FUNC.value
    types = {name: type_ for name, (type_, _) in list_functions().items()}
    mechanisms = {name for name, type_ in types.items() if type_ == TYPES.MECHANISM}
    ranges = [name for name, type_ in types.items() if type_ == TYPES.RANGEVAR]
    owned, members = [], list(ranges)
    for name in types:
        # gnabar_hh is seg.hh.gnabar. A mechanism's name can contain "_". Other
        # names that end like this do no harm: __getattr__ refuses them.
        at = name.find("_", 1)
        while at > 0:
            if name[at + 1 :] in mechanisms:
                owned.append(name)
                members.append(name[:at])
            at = name.find("_", at + 1)
    refs = [f"_ref_{name}" for name in ranges]
    sections = _PACKAGE.sections
    expose_hoc_names(sections.Section, ranges)
    expose_hoc_names(sections.Segment, [*ranges, *refs, *mechanisms, *owned])
    expose_hoc_names(Mechanism, [*members, *(f"_ref_{name}" for name in members)])


# Mechanism name -> its variable names in declaration order. Fixed once the
# mechanism is registered, except a KSChan's, which gains one with each gate.
_DECLARATION_ORDER = {}


def _mechanism_variables(mech_name):
    """A mechanism's variables in the order NEURON's ``for var in mech`` yields
    them: the mechanism symbol's own list, which MechanismStandard(name, 0)
    walks. None if MechanismStandard fails."""

    n = _PACKAGE._n
    try:
        standard = n.MechanismStandard(mech_name, 0)
        text = n.ref("")
        order = []
        for i in range(int(standard.count())):
            standard.name(text, i)
            order.append(text[0])
    except Exception:
        return None
    return order


def _declaration_order(mech_name, refresh=False):
    """_mechanism_variables(mech_name), kept after the first success; read
    again with *refresh*."""
    order = None if refresh else _DECLARATION_ORDER.get(mech_name)
    if order is None:
        order = _mechanism_variables(mech_name)
        if order is not None:
            _DECLARATION_ORDER[mech_name] = order
    return order


def _live_symbols(names):
    """[(name, Symbol*, type)] of those *names* HOC has a symbol for."""
    live = []
    for name in names:
        sym = _nrn_symbol(name.encode("utf-8"))
        if sym:
            live.append((name, sym, int(_NRN_SYMBOL_TYPE(sym))))
    return live


def _array_length(full_name):
    """Array size of a range variable, or 0 for a scalar."""

    info = _PACKAGE.sections._get_symbol_info(full_name)
    return info[3] if info is not None and info[2] else 0


def _unsuffixed(full_name, suffix):
    """*full_name* without the mechanism *suffix*, as NEURON's striptrail.

    A variable named without the suffix (extracellular's vext, xg and
    i_membrane) keeps its whole name.
    """
    if suffix and full_name.endswith(suffix):
        return full_name[: -len(suffix)]
    return full_name


def _has_nmodl_functions(mech_name):
    """Whether *mech_name* is an NMODL density mechanism, whose FUNCTIONs and
    PROCEDUREs NEURON lists and calls through the mechanism.

    nocmodl registers setdata_<suffix> for every density mechanism
    (nocpout.cpp), and MechFunc calls it first. A built-in mechanism has no
    such functions: extracellular's nlayer_extracellular is a HOC function.
    """
    return bool(_nrn_symbol(f"setdata_{mech_name}".encode("utf-8")))


def _reject_ref_assignment(owner, name, full_name, type_name):
    """Raise NEURON's error for ``owner._ref_x = value`` with a non-pointer value."""

    sym = _nrn_symbol(full_name.encode("utf-8"))
    if not sym:
        raise AttributeError(f"'{type_name}' object has no attribute '{name}'")
    if _PACKAGE.sections._is_pointer_rangevar(full_name, sym):
        raise ValueError("must be a hoc pointer")
    raise AttributeError(" For assignment, only POINTER var can have a _ref_ prefix")


def _declares(mech_name, full_name):
    """Whether mechanism *mech_name* declares range variable *full_name*.

    NEURON looks a mechanism attribute up among the mechanism's own variables
    (var_find_in_mech, nrnpy_nrn.cpp). An ion's names have no suffix, so
    without this seg.na_ion.v and seg.na_ion.gnabar_hh read the node's and
    hh's variables. Ask only for a name that is a range variable symbol (see
    sections._RANGEVAR_OWNER).
    """

    return _PACKAGE.sections._rangevar_owner(full_name) == mech_name


class RangeVar:
    """A single range variable on a mechanism at a segment.

    Obtained from ``for var in seg.hh``. Behaves like a 1-element double
    array (an array variable like extracellular's ``xraxial`` has its own
    length): read via ``rv[0]``, write via ``rv[0] = value``. Each access
    reads the variable at the segment, as NEURON's RangeVar does.
    """

    __slots__ = ("_seg", "_full_name", "_mech")

    def __reduce_ex__(self, protocol):
        raise TypeError("cannot pickle 'nrn.RangeVar' object")

    def __init__(self, seg, full_name, mech=None):
        self._seg = seg
        self._full_name = full_name
        self._mech = mech

    def name(self):
        return self._full_name

    def mech(self):
        """The Mechanism this variable belongs to, as NEURON's RangeVar.mech()."""
        if self._mech is None:
            raise AttributeError("RangeVar has no mechanism")
        self._mech._check_valid()  # NEURON checks the section first
        return self._mech

    def _array(self):
        """The segment's array accessor for an array variable, else None.

        A scalar read of an array (extracellular's xraxial, xg, ...) throws
        through ctypes; NEURON's RangeVar indexes its elements.
        """
        self._seg._sec._check_alive()  # every RangeVar method checks first

        info = _PACKAGE.sections._get_symbol_info(self._full_name)
        if info is None or not info[2]:
            return None
        return getattr(self._seg, self._full_name)

    def __len__(self):
        array = self._array()
        return 1 if array is None else len(array)

    def __getitem__(self, idx):
        # HOC can delete the host section while this ref is held: _array
        # rejects the read before it dereferences a freed Section*/node.
        array = self._array()
        if array is not None:
            return array[idx]  # checks the mechanism itself
        if idx not in (0, -1):  # a one-element sequence, as NEURON's
            raise IndexError("Only index 0 is supported")
        # As NEURON's, the variable is looked up at the segment on every
        # access, which Segment does: an uninserted mechanism raises
        # AttributeError (reading it would throw through ctypes), one inserted
        # again reads again, and a POINTER and a section loop are checked.
        return getattr(self._seg, self._full_name)

    def __setitem__(self, idx, value):
        value = _to_double(value, ValueError)
        # HOC may have deleted the host section.
        if not _nrn_section_is_active(self._seg._sec._sec):
            raise ReferenceError(f"nrn.RangeVar {_DELETED_SECTION}")
        array = self._array()
        if array is not None:
            array[idx] = value
            return
        if idx not in (0, -1):  # a one-element sequence, as NEURON's
            raise IndexError("Only index 0 is supported")
        setattr(self._seg, self._full_name, value)  # see __getitem__

    def __repr__(self):
        return f"<RangeVar {self._full_name}>"


class MechFunc(FuncWrapper):
    """A mechanism's NMODL FUNCTION or PROCEDURE bound to its segment.

    ``seg.hh.rates``: callable, ``name()`` is ``"hh.rates"``, ``mech()`` the
    Mechanism, and the repr is the name, as NEURON's NPyMechFunc.
    """

    __slots__ = ("_mech",)

    def __reduce_ex__(self, protocol):
        raise TypeError("cannot pickle 'nrn.MechFunc' object")

    def __init__(self, func, name, doc="", *, mech):
        super().__init__(func, name, doc)
        self._mech = mech

    def name(self):
        return self._name

    def mech(self):
        return self._mech

    def __repr__(self):
        return self._name

    def __str__(self):
        return self._name


def _bind_mech_func(mech_obj, name, full_name):
    """Build the closure here so scalar reads in __getattr__ allocate no cells."""
    # NMODL PROCEDURE and FUNCTION both compile to FUN_BLTIN (280),
    # not PROCEDURE (271, HOC-only `proc`); the HOC name is
    # `<name>_<mech>`. The function needs its mechanism bound to a
    # segment first via nmodl's setdata_<mech>, so wrap both:
    # hh.rates(v) instead of setdata_hh(x, sec=sec) + rates_hh(sec=sec).
    seg = mech_obj._seg
    mech = mech_obj._name
    qualified = f"{mech}.{name}"

    def mech_func(*args):
        mech_obj._check_valid()
        n = _PACKAGE._n
        setdata = getattr(n, f"setdata_{mech}")
        # Another thread's setdata between the two calls would
        # make fn read its segment (gap-72). approach A-17: two HOC
        # crossings under this lock; an atomic call would make them one.
        with HOC_LOCK:
            setdata(mech_obj._x, sec=seg._sec)
            # A gc pass on the way there can have moved mech_obj to another x.
            while mech_obj._seen != _storage_changes[0]:
                mech_obj._check_valid()
                setdata(mech_obj._x, sec=seg._sec)
            fn = getattr(n, full_name)
            return fn(*args, sec=seg._sec)

    return MechFunc(
        mech_func,
        qualified,
        f"NEURON mechanism function: {qualified}()",
        mech=mech_obj,
    )


_SET_ERR, _SET_ERR_SIZE = ctypes.create_string_buffer(256), ctypes.c_size_t(256)


def _checked_rangevar_set(mech, sym, value):
    """The write after mech._check_valid_for_assignment(). A gc pass between the
    check and the write can uninsert the mechanism or delete the section
    (gap-96); nrn_rangevar_set would then throw through ctypes and abort. With
    the nothrow setter the check runs again and raises NEURON's error."""
    sec_ptr = mech._seg._sec._sec
    # A gc pass since the caller's check can have moved mech to another x. From
    # Python 3.12 on none can run between this comparison and the call; on 3.11
    # one can, while ctypes converts the arguments (gap-68).
    while mech._seen != _storage_changes[0]:
        mech._check_valid_for_assignment()
    if _RANGEVAR_SET_NOTHROW(
        sym, sec_ptr, mech._x, _RV_INDEX, value, _SET_ERR, _SET_ERR_SIZE
    ):
        mech._check_valid_for_assignment()
        raise RuntimeError(_SET_ERR.value.decode("utf-8", "replace"))


def _checked_rangevar_get(mech, sym):
    """The read, likewise: nrn_rangevar_get throws at a node without the mechanism."""
    sec_ptr, value = mech._seg._sec._sec, ctypes.c_double()
    out = ctypes.byref(value)
    while mech._seen != _storage_changes[0]:
        mech._check_valid()
    if _RANGEVAR_GET_NOTHROW(
        sym,
        sec_ptr,
        mech._x,
        _RV_INDEX,
        out,
        _SET_ERR,
        _SET_ERR_SIZE,
    ):
        mech._check_valid()
        raise RuntimeError(_SET_ERR.value.decode("utf-8", "replace"))
    return value.value


# Mechanism name -> the scalar variable whose handle marks an instance of it, or
# v where it has none with an address of its own (extracellular, a mechanism
# with only arrays): then the node is followed and ismembrane asked, which does
# not notice an uninsert followed by an insert.
ANCHORS = {}


def _anchor(name, sec_ptr, x):
    symbol = ANCHORS.get(name)
    if symbol is None:
        for _, symbol, sym_type in _live_symbols(_declaration_order(name) or ()):
            if sym_type == TYPES.RANGEVAR and _node_ptr_or_null(symbol, sec_ptr, x):
                break
        else:
            symbol = _VOLTAGE_SYMBOL
            if not (
                _node_ptr_or_null(symbol, sec_ptr, x)
                and _PACKAGE.sections._ismembrane(sec_ptr, name)
            ):
                # Nodes are being moved, or the mechanism is not here (it was
                # uninserted during ``for mech in seg``): no answer to keep.
                return symbol
        ANCHORS[name] = symbol
    return symbol


class Mechanism:
    """A density mechanism (e.g. ``hh``, ``pas``) at a specific segment.

    Obtained via ``seg.<mech_name>`` (e.g. ``seg.hh``). Range variables are
    attribute reads/writes (``seg.hh.gnabar``); NMODL ``FUNCTION``/``PROCEDURE``
    blocks are callable methods. ``Mechanism`` is a non-owning wrapper —
    insertion lives on the parent Section (``sec.insert('hh')``).
    """

    # __nrn_rv is write-guarded: {attr_name: (seen, c_double)} or None.
    __slots__ = (
        "_from",
        "_seg",
        "_x",
        "_name",
        "_is_ion",
        "_handle",
        "_anchor",
        "_seen",
        "__nrn_rv",
    )

    # As NEURON's nrn.Mechanism: no pickle, copy or deepcopy (the default
    # copied the slots; copy.copy(seg.hh) did not return).
    def __reduce_ex__(self, protocol):
        raise TypeError("cannot pickle 'nrn.Mechanism' object")

    def __init__(self, seg, name, node=None, handle=None):
        _SET_HANDLE(self, handle)
        # The segment it was taken from, which segment() returns; NEURON's
        # mechanism keeps it through nseg changes.
        _SET_FROM(self, seg)
        # The segment of the node it is in: *node* at a child's 0 end, where
        # it is the parent's (Segment._node_owner). Its variables are read and
        # written there, at _x, where that node is now.
        if node is not None:
            # A non-owning copy: the user's parent Section is not kept alive.
            sections = _PACKAGE.sections
            seg = sections.Segment(sections.Section._from_ptr(node._sec._sec), node._x)
        _SET_SEG(self, seg)
        x = seg._x
        _SET_X(self, x)
        _SET_NAME(self, name)
        _SET_IS_ION(self, name.endswith("_ion"))
        # The handle, to one of its variables, says which node it is in and
        # dies with it; None at an end, whose node nseg changes keep. _seen is
        # the storage change count _x was last found at.
        _SET_SEEN(self, _storage_changes[0])
        _SET_ANCHOR(self, ANCHORS.get(name))
        if handle is None and 0.0 < x < 1.0:
            sec_ptr = seg._sec._sec
            symbol = _anchor(name, sec_ptr, x)
            _SET_ANCHOR(self, symbol)
            _SET_HANDLE(self, _new_handle(symbol, sec_ptr, x))
        _SET_MECH_RV(self, None)

    def __del__(self, _free=_nrn_double_handle_free):
        _free(self._handle)

    def _check_valid(self):
        """Raise ReferenceError if this mechanism's storage is gone, or the
        section of the segment it was taken from, as NEURON."""
        if self._from is not self._seg:
            self._from._sec._check_alive()
        self._check_node()

    def _check_node(self):
        """Raise ReferenceError if this mechanism's storage is gone.

        The section deleted, the mechanism uninserted (also if it was inserted
        again since), or its node freed by an nseg change.
        """
        self._seg._sec._check_alive()
        while self._seen != _storage_changes[0]:
            seen = _storage_changes[0]
            x = self._where()
            if x is None:
                raise ReferenceError(
                    f"mechanism '{self._name}' is no longer inserted in "
                    f"{self._seg._sec!r}"
                )
            self._x = x
            self._seen = seen

    def _at(self, x):
        """True if this wrapper is for the node now at *x*."""
        if self._seen != _storage_changes[0]:
            seen = _storage_changes[0]
            where = self._where()
            if where is None:
                return False
            _set_slot(self, "_x", where)
            _set_slot(self, "_seen", seen)
        return self._x == x

    def _where(self):
        """The x its node is at now, or None if its storage is gone."""
        sec_ptr = self._seg._sec._sec
        x, handle = self._x, self._handle
        if handle is not None:
            x = _locate(handle, self._anchor, sec_ptr, x)
        if (
            x is not None
            and (handle is None or self._anchor == _VOLTAGE_SYMBOL)
            and not _PACKAGE.sections._ismembrane(sec_ptr, self._name)
        ):
            return None
        return x

    def _check_valid_for_assignment(self):
        """_check_valid, with NEURON's text for an assignment through a
        Mechanism of a deleted section."""
        try:
            self._check_valid()
        except ReferenceError:
            if not _nrn_section_is_active(self._from._sec._sec):
                raise ReferenceError(f"nrn.Mechanism {_DELETED_SECTION}") from None
            raise

    def _invalid_repr(self):
        try:
            self._check_node()
        except ReferenceError:
            if not _nrn_section_is_active(self._from._sec._sec):
                return "<mechanism of deleted section>"
            return "<segment invalid or or mechanism uninserted>"
        return None

    def name(self):
        self._check_valid()
        return self._name

    def segment(self):
        """The segment this mechanism belongs to (a method, as in NEURON)."""
        self._check_valid()
        return self._from

    def _array_site(self):
        """(Section, x) where an array variable or a RangeVar of this mechanism
        is read: NEURON's go through the segment the mechanism was taken from
        (nrnpy_rangepointer), not through the node at a child's 0 end, nor the
        node the mechanism follows through nseg changes."""
        return self._from._sec, self._from._x

    def is_ion(self):
        self._check_valid()
        return self._is_ion

    def _varnames(self):
        """Return the list of range variable names for this mechanism.

        For non-ion mechanisms (e.g. hh), range variables are suffixed:
        gnabar_hh, m_hh, etc.  For ions (e.g. na_ion), variables follow
        a strict naming convention: eX, Xi, Xo, iX, diX_dv_ where X is
        the ion prefix (e.g. "na" for na_ion).
        """
        # NEURON lists the mechanism symbol's own variables, which include
        # unsuffixed ones such as extracellular's xraxial and vext.
        # NMODL RANDOM members are listed too; they are objects (_random_names).
        order = [
            name
            for name, _, sym_type in _live_symbols(_declaration_order(self._name) or ())
            if sym_type == TYPES.RANGEVAR
        ]
        if order:
            return order

        names = []
        if self._is_ion:
            # Ion variable naming convention: for ion prefix X
            # eX (reversal), Xi (internal conc), Xo (external conc),
            # iX (current), diX_dv_ (current derivative)
            x = self._name.split("_")[0]  # "na", "k", "ca", etc.
            ion_patterns = {f"e{x}", f"{x}i", f"{x}o", f"i{x}", f"di{x}_dv_"}
            for sym_name, (type_, _) in list_functions().items():
                if type_ == TYPES.RANGEVAR and sym_name in ion_patterns:
                    names.append(sym_name)
        else:
            suffix = f"_{self._name}"
            for sym_name, (type_, _) in list_functions().items():
                if type_ == TYPES.RANGEVAR and sym_name.endswith(suffix):
                    names.append(sym_name)
        return sorted(names)

    def _random_names(self):
        """Return full names of NMODL RANDOM members for this mechanism."""
        if self._is_ion:
            return []

        suffix = f"_{self._name}"
        order = _declaration_order(self._name)
        if order is None:  # MechanismStandard failed: any symbol may be one
            order = [name for name in list_functions() if name.endswith(suffix)]
        declared = _live_symbols(order)
        names = []
        for sym_name, sym, sym_type in declared:
            if not sym_name.endswith(suffix):
                continue
            if TYPES.RANGEOBJ is not None:
                if sym_type == TYPES.RANGEOBJ:
                    names.append(sym_name)
                continue
            wrapped = _try_wrap_density_nmodlrandom(
                self._seg._sec._sec, self._x, sym, sym_type
            )
            if wrapped is not None:
                names.append(sym_name)
        return sorted(names)

    def __getattr__(self, name):
        """Resolve unsuffixed attribute name to a range variable read or an NMODL function wrapper."""
        if _DATA_CHANGES is not None:
            rv = self.__nrn_rv
            if rv is not None:
                hit = rv.get(name)
                if hit is not None and hit[0] == _DATA_CHANGES[0]:
                    return hit[1].value
        # The _MECH_ATTR_CACHE entry of a scalar range variable while the
        # wrapper is known valid (the epoch has not moved since it was checked)
        # and no tree setup is pending at its node. Then only the section's
        # liveness is left to check: on a core with the one-call accessors
        # (sections._SCALAR_RANGEVARS) the access itself checks it. Anything
        # else is checked below. approach A-34: tree_changed (a private global)
        # is a hint, not a contract; nrn_section_change_counter is the public
        # counter to key this on.
        entry = None
        if self._seen == _storage_changes[0] and (
            0.0 < self._x < 1.0 or not _TREE_CHANGED.value
        ):
            entry = _MECH_ATTR_CACHE.get(self._name, _NO_ENTRIES).get(name)
        if entry is not None and entry[2] == TYPES.RANGEVAR:
            sec_ptr = self._seg._sec._sec
            if _DATA_CHANGES is not None and 0.0 < self._x < 1.0:
                while True:
                    seen = _DATA_CHANGES[0]
                    if seen != self._seen:
                        break
                    ptr = _RANGEVAR_PTR_OR_NULL(entry[1], sec_ptr, self._x)
                    if not ptr:
                        break
                    if _mech_cache_rv(self, name, seen, ptr):
                        # Re-verify after helper return (a gc pass can run on return)
                        # with no Python call between the check and the read.
                        rv = self.__nrn_rv
                        if rv is not None:
                            hit = rv.get(name)
                            if hit is not None and hit[0] == _DATA_CHANGES[0]:
                                return hit[1].value
            # approach A-46: one call. NaN sends the access to the checked path,
            # which raises NEURON's error.
            if self._seen == _storage_changes[0]:
                value = _RANGEVAR_GET_OR_NAN(entry[1], sec_ptr, self._x)
                if value == value:
                    return value
        # HOC can delete the host section while this Mechanism is held; check
        # before touching freed Section*/node storage. Dunder probes
        # (copy/pickle) skip the check and raise AttributeError as usual, but
        # not __name__, which help() probes first: NEURON's help() of a dead
        # mechanism raises.
        if name == "__name__":
            self._check_valid()
            raise AttributeError(name)
        if not (name.startswith("__") and name.endswith("__")):
            # An uninserted mechanism leaves the section alive but frees its
            # prop, so a range-var read SIGABRTs where real NEURON raises
            # ReferenceError. Revalidation is a cheap epoch compare except
            # after a mutation.
            self._check_valid()
            if not 0.0 < self._x < 1.0 and self._name == "extracellular":
                # Its variables are found with node_exact; see
                # sections._ensure_rangevar_topology.
                _ensure_topology(self._seg._sec._sec, self._x)
        # Pointer/reference to a mechanism range variable: seg.brain._ref_V1.
        # Used as the source side of a setpointer (seg.body._ref_PTR = that).
        if name.startswith("_ref_"):
            var = name[5:]
            full = var if self._is_ion else "%s_%s" % (var, self._name)

            info = _PACKAGE.sections._rangevar_info(full)
            if info is None or not _declares(self._name, full):
                raise AttributeError(
                    f"'nrn.Mechanism' object has no attribute '{name}'"
                )
            if info[2]:
                return NrnRangeArrayRef(*self._array_site(), full)
            if _PACKAGE.sections._is_pointer_rangevar(full, info[0]):
                # raises if unset; an opaque POINTER is its own reference
                value = _PACKAGE.sections._pointer_rangevar_get(
                    self._seg._sec, self._x, full
                )
                if isinstance(value, _PACKAGE.sections.OpaquePointer):
                    return value
            return NrnRangeVarRef(self._seg._sec, self._x, full)
        cache = _MECH_ATTR_CACHE.setdefault(self._name, {})
        entry = cache.get(name)
        if entry is not None:
            full_name, sym, sym_type = entry
            if sym_type == TYPES.RANGEVAR:
                return _checked_rangevar_get(self, sym)
            if sym_type == TYPES.RANGEOBJ:
                wrapped = _try_wrap_density_nmodlrandom(
                    self._seg._sec._sec, self._x, sym, sym_type
                )
                if wrapped is None:
                    raise ReferenceError(
                        f"NMODL RANDOM variable '{full_name}' is no longer live"
                    )
                return wrapped
            # FUN_BLTIN entries are not cached: each call wraps a new closure.
            # Fall through to rebuild it below.
            # TODO(gap-46): if seg.hh.rates(v)-style calls become a bottleneck,
            # cache the (setdata, fn) pair keyed on (mech, name).

        # Map unsuffixed name to the suffixed range variable.
        # For ions: "ena" → "ena" (no suffix)
        # For hh: "gnabar" → "gnabar_hh"
        full_name = name if self._is_ion else f"{name}_{self._name}"

        sym = _nrn_symbol(full_name.encode("utf-8"))
        if sym:
            sym_type = int(_NRN_SYMBOL_TYPE(sym))
            if sym_type == TYPES.RANGEVAR and _declares(self._name, full_name):
                if _array_length(full_name):
                    # seg.mech.c[i]: the scalar getter throws inside the core
                    # for an array variable, so never cache it as a scalar.

                    return _PACKAGE.sections._ArrayRangeVar(
                        *self._array_site(), full_name
                    )

                if _PACKAGE.sections._is_pointer_rangevar(full_name, sym):
                    # Never cached: the fast path would read it unchecked.
                    return _PACKAGE.sections._pointer_rangevar_get(
                        self._seg._sec, self._x, full_name
                    )
                cache[name] = (full_name, sym, sym_type)
                return _checked_rangevar_get(self, sym)
            if (
                sym_type == TYPES.FUN_BLTIN
                and not self._is_ion
                and _has_nmodl_functions(self._name)
            ):
                return _bind_mech_func(self, name, full_name)

            # RANGEOBJ: see api.TypeCodes.record_rangeobj. Cached like a RANGEVAR.
            if TYPES.RANGEOBJ is None or sym_type == TYPES.RANGEOBJ:
                wrapped = _try_wrap_density_nmodlrandom(
                    self._seg._sec._sec, self._x, sym, sym_type
                )
                if wrapped is not None:
                    cache[name] = (full_name, sym, TYPES.RANGEOBJ)
                    return wrapped

        raise _name_error(
            AttributeError, name, f"'{self._name}' mechanism has no variable '{name}'"
        )

    def _func_names(self):
        """Return list of NMODL PROCEDURE/FUNCTION names exposed by this mech."""
        if self._is_ion or not _has_nmodl_functions(self._name):
            return []

        suffix = f"_{self._name}"
        # Skip setdata helper — it's an internal nmodl entry, not a user-facing
        # procedure, and shouldn't appear in dir(hh).
        skip = {f"setdata_{self._name}"}
        names = []

        for sym_name, (type_, _) in list_functions().items():
            if (
                type_ == TYPES.FUN_BLTIN
                and sym_name.endswith(suffix)
                and sym_name not in skip
            ):
                names.append(sym_name[: -len(suffix)])
        return sorted(names)

    def _assign_pointer(self, member, src_ref):
        """Wire this density mechanism's NMODL POINTER ``member`` at this
        segment to the address referenced by ``src_ref`` (implements
        ``seg.mech._ref_PTR = src._ref_X``).

        Uses the public ``nrn_setpointer_pop`` API (nrn#3828), which consumes
        exactly one source handle.
        """
        _require_pointer_source(src_ref)
        seg = self._seg
        target = "%s_%s" % (member, self._name)
        sym = _nrn_symbol(target.encode("utf-8"))
        if not sym:
            raise NameError("no such density POINTER: %s" % target)

        # Fallible values are prepared before pushing; the C API consumes the
        # source handle on success and failure. It finds the node with
        # node_exact, which throws on a section loop.
        err = _ERR_BUF()
        if not 0.0 < self._x < 1.0:
            _ensure_topology(seg._sec._sec, self._x)
        with HOC_LOCK:  # the pop must take this push (gap-72)
            src_ref._push()
            rc = _nrn_setpointer_pop(
                sym,
                seg._sec._sec,
                ctypes.c_double(self._x),
                err,
                _ERR_BUF_SIZE,
            )
        if rc != 0:
            raise RuntimeError(
                "setpointer %s failed: %s"
                % (target, err.value.decode("utf-8", "replace"))
            )

    def _converted_for_assignment(self, value):
        """``value`` as a double, then the validity check again: the
        conversion may have run user code that deleted the section or
        uninserted the mechanism."""
        value = _to_double(value, ValueError)
        self._check_valid_for_assignment()
        return value

    def __delattr__(self, name):
        if name == "_Mechanism__nrn_rv":
            raise AttributeError(
                f"'{type(self).__name__}' object attribute '{name}' is read-only"
            )
        super().__delattr__(name)

    def __setattr__(self, name, value):
        """Write unsuffixed range variable on the mechanism at the current segment; populates cache."""
        if _DATA_CHANGES is not None and (type(value) is float or type(value) is int):
            rv = self.__nrn_rv
            if rv is not None:
                hit = rv.get(name)
                if hit is not None and hit[0] == _DATA_CHANGES[0]:
                    try:
                        hit[1].value = value
                        return
                    except OverflowError as exc:
                        raise ValueError(f"bad value: {exc}") from None
        if name.startswith("_"):
            if name == "_Mechanism__nrn_rv":
                raise AttributeError(
                    f"'{type(self).__name__}' object attribute '{name}' is read-only"
                )
            if not name.startswith("_ref_"):
                super().__setattr__(name, value)
                return
            # POINTER assignment: seg.mech._ref_PTR = src._ref_X.
            if isinstance(value, NrnRef):
                self._check_valid_for_assignment()  # HOC may have deleted it.
                self._assign_pointer(name[5:], value)
                return
            _reject_ref_assignment(
                self, name, "%s_%s" % (name[5:], self._name), "nrn.Mechanism"
            )
        entry = None  # the fast path of __getattr__
        if self._seen == _storage_changes[0] and (
            0.0 < self._x < 1.0 or not _TREE_CHANGED.value
        ):
            entry = _MECH_ATTR_CACHE.get(self._name, _NO_ENTRIES).get(name)
        if (
            entry is not None
            and entry[2] == TYPES.RANGEVAR
            and (type(value) is float or type(value) is int)
        ):
            sec_ptr = self._seg._sec._sec
            if _DATA_CHANGES is not None and 0.0 < self._x < 1.0:
                while True:
                    seen = _DATA_CHANGES[0]
                    if seen != self._seen:
                        break
                    ptr = _RANGEVAR_PTR_OR_NULL(entry[1], sec_ptr, self._x)
                    if not ptr:
                        break
                    if _mech_cache_rv(self, name, seen, ptr):
                        rv = self.__nrn_rv
                        if rv is not None:
                            hit = rv.get(name)
                            if hit is not None and hit[0] == _DATA_CHANGES[0]:
                                try:
                                    hit[1].value = value
                                    return
                                except OverflowError as exc:
                                    raise ValueError(f"bad value: {exc}") from None
            try:
                if self._seen == _storage_changes[0] and not _RANGEVAR_SET_NOTHROW(
                    entry[1], sec_ptr, self._x, _RV_INDEX, value, _RV_ERR, _RV_ERR_SIZE
                ):
                    return
            except ctypes.ArgumentError:
                pass  # raised below, after the checks

        # The write below dereferences the mechanism's storage; raise cleanly
        # if HOC deleted the section, uninserted the mechanism or changed nseg.
        self._check_valid_for_assignment()
        if not 0.0 < self._x < 1.0 and self._name == "extracellular":
            _ensure_topology(self._seg._sec._sec, self._x)  # as __getattr__
        cache = _MECH_ATTR_CACHE.setdefault(self._name, {})
        entry = cache.get(name)
        if entry is not None:
            full_name, sym, sym_type = entry
            if sym_type == TYPES.RANGEVAR:
                if type(value) is not float and type(value) is not int:
                    value = self._converted_for_assignment(value)
                try:
                    _checked_rangevar_set(self, sym, value)
                except ctypes.ArgumentError as exc:
                    raise _refused_double(exc, ValueError) from None
                return
            if sym_type == TYPES.RANGEOBJ:
                raise ValueError(
                    f"NMODL RANDOM variable '{full_name}' is not assignable"
                )

        full_name = name if self._is_ion else f"{name}_{self._name}"

        sym = _nrn_symbol(full_name.encode("utf-8"))
        sym_type = int(_NRN_SYMBOL_TYPE(sym)) if sym else None
        if sym and sym_type == TYPES.RANGEVAR and _declares(self._name, full_name):
            if _array_length(full_name):
                # Like NEURON, seg.mech.c = x on an array variable sets c[0],
                # of the node's mechanism (mech_setattro), not the child's.

                _PACKAGE.sections._ArrayRangeVar(self._seg._sec, self._x, full_name)[
                    0
                ] = value
                return

            if _PACKAGE.sections._is_pointer_rangevar(full_name, sym):
                _PACKAGE.sections._pointer_rangevar_set(
                    self._seg._sec, self._x, full_name, value, self
                )
                return
            if type(value) is not float and type(value) is not int:
                value = self._converted_for_assignment(value)
            cache[name] = (full_name, sym, TYPES.RANGEVAR)
            try:
                _checked_rangevar_set(self, sym, value)
            except ctypes.ArgumentError as exc:
                raise _refused_double(exc, ValueError) from None
            return

        if sym and (TYPES.RANGEOBJ is None or sym_type == TYPES.RANGEOBJ):
            wrapped = _try_wrap_density_nmodlrandom(
                self._seg._sec._sec, self._x, sym, sym_type
            )
            if wrapped is not None:
                cache[name] = (full_name, sym, TYPES.RANGEOBJ)
                raise ValueError(
                    f"NMODL RANDOM variable '{full_name}' is not assignable"
                )

        raise _name_error(
            AttributeError, name, f"'{self._name}' mechanism has no variable '{name}'"
        )

    def __iter__(self):
        """Iterate over RangeVar objects for this mechanism."""
        self._check_valid()
        for full_name in self._varnames():
            yield RangeVar(self._from, full_name, mech=self)

    @property
    def __dict__(self):
        """Range variables and NMODL functions mapped to None, as NEURON's."""
        symbols = list_functions()
        suffix = "" if self._is_ion else f"_{self._name}"
        names = [
            _unsuffixed(full_name, suffix)
            for full_name in self._varnames()
            if symbols.get(full_name, (None,))[0] == TYPES.RANGEVAR
        ]
        names.extend(self._func_names())
        return dict.fromkeys(sorted(names))

    def __dir__(self):
        self._check_valid()
        # Range variables: hh exposes "gnabar", "m", etc. (unsuffixed)
        suffix = "" if self._is_ion else f"_{self._name}"
        names = {_unsuffixed(full_name, suffix) for full_name in self._varnames()}
        # NMODL PROCEDURE/FUNCTION names exposed by the mechanism
        names.update(self._func_names())
        suffix = f"_{self._name}"
        for full_name in self._random_names():
            names.add(full_name[: -len(suffix)])
        # Python-side helpers
        names.update(["name", "is_ion", "segment"])
        names.update(name for name in dir(type(self)) if name.startswith("__"))
        return sorted(names)

    def __eq__(self, other):
        if not isinstance(other, Mechanism):
            return NotImplemented
        return self._name == other._name and self._seg == other._seg

    def __hash__(self):
        return hash((self._name, self._seg))

    def __repr__(self):
        # NEURON prints the mechanism name, or why the wrapper is dead.
        return self._invalid_repr() or self._name


_SET_MECH_RV = Mechanism._Mechanism__nrn_rv.__set__
_SET_HANDLE = Mechanism._handle.__set__
_SET_FROM = Mechanism._from.__set__
_SET_SEG = Mechanism._seg.__set__
_SET_X = Mechanism._x.__set__
_SET_NAME = Mechanism._name.__set__
_SET_IS_ION = Mechanism._is_ion.__set__
_SET_SEEN = Mechanism._seen.__set__
_SET_ANCHOR = Mechanism._anchor.__set__


# Set by the neuron package: builds what h.<mechanism> returns (its
# neuron.DensityMechanism, with code, file, ast, ions), as NEURON's Python
# module calls the factory the package registers. None: DensityMechanism.
_density_mechanism_factory = None


def set_density_mechanism_factory(factory):
    """Register the function that makes the object h.<mechanism name> returns."""
    global _density_mechanism_factory
    _density_mechanism_factory = factory


def density_mechanism(name):
    """What n.<mechanism name> returns."""
    if _density_mechanism_factory is not None:
        return _density_mechanism_factory(name)
    return DensityMechanism(name)


class DensityMechanism:
    """Represents a density mechanism type (e.g. hh, pas).

    Returned by n.hh, n.pas, etc. Can be used with Section.insert():
        soma.insert(n.hh)   # equivalent to soma.insert('hh')
    """

    __slots__ = ("_name",)

    def __init__(self, name):
        self._name = name

    @property
    def name(self):
        return self._name

    def insert(self, secs):
        """Insert this mechanism into a section or iterable of sections."""

        if isinstance(secs, _PACKAGE.sections.Section):
            secs.insert(self._name)
        else:
            for sec in secs:
                sec.insert(self._name)

    def uninsert(self, secs):
        """Remove this mechanism from a section or iterable of sections."""

        if isinstance(secs, _PACKAGE.sections.Section):
            secs.uninsert(self._name)
        else:
            for sec in secs:
                sec.uninsert(self._name)

    def __repr__(self):
        return self._name

    def __str__(self):
        return self._name
