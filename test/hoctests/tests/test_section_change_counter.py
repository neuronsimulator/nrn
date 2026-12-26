# nrn_section_change_counter moves before Python can run during a change.
#
# Deleting a section or changing its nseg frees nodes, and freeing a node can
# run Python: here a NetCon's recorded callable, whose __del__ runs when the
# source it watches goes with its node. A caller that skips its liveness check
# while the count stands must already see a new count there, or it reads a
# deleted section, or a node past the new nseg.
import ctypes

from neuron import h, nrn_dll_sym

_counter = nrn_dll_sym("nrn_section_change_counter")
_counter.restype = ctypes.POINTER(ctypes.c_size_t)
_count = _counter()


class Recorder:
    """A NetCon record callable that notes the count when it is freed."""

    def __init__(self, seen):
        self.seen = seen

    def __call__(self):
        pass

    def __del__(self):
        self.seen.append(_count[0])


def watched(sec, x, seen):
    nc = h.NetCon(sec(x)._ref_v, None, sec=sec)
    nc.record(Recorder(seen))
    return nc


def test_deletion_counts_before_python_runs():
    s = h.Section(name="deleted")
    seen = []
    nc = watched(s, 0.5, seen)
    before = _count[0]
    h.delete_section(sec=s)
    assert seen == [before + 1]
    assert _count[0] == before + 1
    del nc


def test_nseg_change_counts_before_and_after():
    s = h.Section(name="shrunk")
    s.nseg = 3
    seen = []
    nc = watched(s, 1.0 / 6.0, seen)  # on a node the change drops
    before = _count[0]
    s.nseg = 1
    assert seen == [before + 1]
    assert _count[0] == before + 2
    del nc


if __name__ == "__main__":
    test_deletion_counts_before_python_runs()
    test_nseg_change_counts_before_and_after()
