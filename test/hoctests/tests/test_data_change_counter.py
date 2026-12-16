# nrn_data_change_counter moves before Python can run during a change.
#
# Deleting a section or changing its nseg frees mechanism instances, and freeing
# one can run Python: here a make_mechanism instance whose HOC object holds the
# last reference to a Python object. The object goes before the instance's
# storage, and with keep_nseg_parm the first node an nseg change frees is an
# interior one, so no storage has moved yet. A caller that keeps pointers while
# the count stands must already see a new count there.
import ctypes

from neuron import h, nrn_dll_sym

_counter = nrn_dll_sym("nrn_data_change_counter")
_counter.restype = ctypes.POINTER(ctypes.c_size_t)
_count = _counter()

h(
    """
objref dcc_pending
dcc_made = 0
begintemplate DccHolder
    public a
    external dcc_pending, dcc_made
    objref held
    a = 0
    proc init() {
        dcc_made += 1
        if (dcc_made == 1) { held = dcc_pending }
    }
endtemplate DccHolder
"""
)
h.make_mechanism("dccholder", "DccHolder", "a")


class Freed:
    """Notes the count when the first instance's object is freed."""

    def __init__(self, seen):
        self.seen = seen

    def __del__(self):
        self.seen.append(_count[0])


def holding(name, seen):
    s = h.Section(name=name)
    s.nseg = 3
    h.dcc_made = 0
    h.dcc_pending = Freed(seen)
    s.insert("dccholder")
    h.dcc_pending = None
    return s


def test_deletion_counts_before_python_runs():
    seen = []
    s = holding("deleted", seen)
    before = _count[0]
    h.delete_section(sec=s)
    assert len(seen) == 1 and seen[0] > before


def test_nseg_change_counts_before_and_after():
    seen = []
    s = holding("shrunk", seen)
    before = _count[0]
    s.nseg = 1
    assert len(seen) == 1 and before < seen[0] < _count[0]


if __name__ == "__main__":
    test_deletion_counts_before_python_runs()
    test_nseg_change_counts_before_and_after()
