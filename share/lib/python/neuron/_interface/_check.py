"""Check mode for the cached addresses (MYNEURON_CHECK_POINTERS=1).

On a core with the change counts, held Segments, Mechanisms and Vectors read
and write through addresses kept while the core's counts stand. If a core ever
moved values without moving a count, those reads would give a wrong value with
no error. In check mode every read and write through a kept address is
compared with what NEURON's checked call gives, and a difference raises
PointerCheckError. A failure that some caller swallows still makes the process
exit with status 70. It is slow, and meant for test runs.

The hot paths are unchanged: api and object swap in the checking versions at
import, so with the variable unset nothing here runs.
"""

import atexit
import ctypes
import gc
import os
import sys

ENABLED = os.environ.get("MYNEURON_CHECK_POINTERS", "").strip().lower() not in (
    "",
    "0",
    "false",
    "no",
    "off",
)

_failures = []


class PointerCheckError(AssertionError):
    """A value through a kept address differs from NEURON's."""


def _failed(message):
    _failures.append(message)
    raise PointerCheckError("check mode: " + message)


def _report():
    if _failures:
        # os._exit skips the interpreter's final flush: without this, output
        # buffered for a pipe is lost.
        sys.stdout.flush()
        sys.stderr.write(
            f"check mode: {len(_failures)} difference(s); first: {_failures[0]}\n"
        )
        sys.stderr.flush()
        os._exit(70)


if ENABLED:
    atexit.register(_report)


def _same(a, b):
    return a == b or (a != a and b != b)


def rangevar_hooks(ptr_or_null, get_or_nan):
    """Checking versions of nrn_rangevar_ptr_or_null and the box factory.

    The wrapped ptr_or_null remembers which (symbol, section, x) gave each
    address. Before every read or write, a box made from that address checks
    that NEURON still keeps the value there: values that moved can leave a
    copy at the old address, so comparing values alone passes a stale read, or
    a write of the value already there, and touches memory NEURON freed. After
    the access it also compares the value with nrn_rangevar_get_or_nan.
    """
    origin = {}

    def checked_ptr_or_null(sym, sec, x):
        ptr = ptr_or_null(sym, sec, x)
        if ptr:
            origin[ptr] = (sym, sec, x)
        return ptr

    class CheckedBox:
        __slots__ = ("box", "ptr", "where")

        def __init__(self, ptr):
            self.box = ctypes.c_double.from_address(ptr)
            self.ptr = ptr
            self.where = origin.get(ptr)

        def _check_address(self, what):
            if self.where is not None:
                sym, sec, x = self.where
                now = ptr_or_null(sym, sec, x)
                if now != self.ptr:
                    _failed(
                        f"a {what} through a kept address at x={x}, but NEURON "
                        f"keeps the value at {hex(now) if now else 'no address'}"
                    )

        def _check(self, value, what):
            if self.where is not None:
                sym, sec, x = self.where
                expected = get_or_nan(sym, sec, x)
                if not _same(value, expected):
                    _failed(
                        f"a {what} through a kept address at x={x} gave {value!r}, "
                        f"NEURON has {expected!r}"
                    )

        # No collection inside a checked access. The plain access reads in one
        # step; the checks call ctypes, which can collect, and Python code a
        # collection runs (gc.callbacks, __del__) can delete the section between
        # them, a difference the plain access cannot have.
        @property
        def value(self):
            collecting = gc.isenabled()
            gc.disable()
            try:
                self._check_address("read")
                value = self.box.value
                self._check(value, "read")
                return value
            finally:
                if collecting:
                    gc.enable()

        @value.setter
        def value(self, value):
            collecting = gc.isenabled()
            gc.disable()
            try:
                self._check_address("write")
                self.box.value = value
                self._check(self.box.value, "write")
            finally:
                if collecting:
                    gc.enable()

    return checked_ptr_or_null, CheckedBox


def vector_refresh(plain_refresh, aux_of, set_aux, vector_data, vector_size):
    """A checking version of object._refresh_vec_view.

    The cache entry's count view is wrapped: each read of the count, which
    precedes every use of the kept data view and size, also checks that while
    the count reads what it read when the entry was made, the Vector's data
    address and size are still the entry's.
    """

    class CheckedCount:
        __slots__ = ("raw", "obj", "seen", "addr", "size")

        def __getitem__(self, k):
            collecting = gc.isenabled()  # as in CheckedBox
            gc.disable()
            try:
                count = self.raw[k]
                if count == self.seen:
                    obj = self.obj
                    size = vector_size(obj)
                    addr = _address(vector_data(obj)) if size else 0
                    if size != self.size or addr != self.addr:
                        _failed(
                            "a Vector's count did not move, but its "
                            f"size went {self.size} -> {size} or its data moved"
                        )
                return count
            finally:
                if collecting:
                    gc.enable()

    def checked_refresh(vec):
        aux = aux_of(vec)
        if aux[0].__class__ is CheckedCount:
            set_aux(vec, (aux[0].raw,) + tuple(aux[1:]))
        counts, seen, mv, size = plain_refresh(vec)
        wrapped = CheckedCount()
        wrapped.raw = counts
        wrapped.obj = vec._obj
        wrapped.seen = seen
        wrapped.size = size
        wrapped.addr = _address(vector_data(vec._obj)) if size else 0
        entry = (wrapped, seen, mv, size)
        set_aux(vec, entry)
        return entry

    return checked_refresh


def _address(pointer):
    return ctypes.cast(pointer, ctypes.c_void_p).value or 0
