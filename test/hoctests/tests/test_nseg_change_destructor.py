"""Python run while nseg changes can use the section and its children (#3989)"""

import pytest
from neuron import h


class OnFree:
    """A NetCon's recorded callable; NEURON holds the only reference to it."""

    def __init__(self, action):
        self.action = action

    def __call__(self):
        pass

    def __del__(self):
        self.action()


@pytest.fixture(params=[0, 1])
def keep(request):
    old = h.keep_nseg_parm(request.param)
    yield request.param
    h.keep_nseg_parm(old)


def change_nseg(sec, nseg, action):
    """Set sec.nseg from 3 to nseg; the node at 5/6 is freed and action runs."""
    nc = h.NetCon(sec(5 / 6)._ref_v, None, sec=sec)
    nc.record(OnFree(action))
    sec.nseg = nseg


def test_read_section(keep):
    s = h.Section(name="s")
    s.nseg = 3
    h.finitialize(-65)
    seen = []
    change_nseg(s, 1, lambda: seen.append((s.nseg, s(0.5).v, s(0.5).area(), s.cm)))
    assert seen == [(1, -65.0, s(0.5).area(), s.cm)]


def test_read_child(keep):
    s = h.Section(name="s")
    s.nseg = 3
    child = h.Section(name="child")
    child.connect(s(5 / 6))
    h.finitialize(-65)
    seen = []
    change_nseg(s, 1, lambda: seen.append(child(0).v))
    assert seen == [-65.0]


def test_initialize(keep):
    s = h.Section(name="s")
    s.nseg = 3
    seen = []
    change_nseg(s, 1, lambda: (h.finitialize(-70), seen.append(s(0.5).v)))
    assert seen == [-70.0]


@pytest.mark.parametrize("inner", [4, 5, 7])
def test_change_nseg_again(keep, inner):
    s = h.Section(name="s")
    s.nseg = 3
    ran = []
    change_nseg(s, 1, lambda: (setattr(s, "nseg", inner), ran.append(s.nseg)))
    assert ran == [inner]
    assert s.nseg == inner
    s.insert("pas")
    # each segment has its morphology and capacitance once
    same = h.Section(name="same")
    same.nseg = inner
    same.insert("pas")
    h.finitialize(-60)
    for _ in range(5):
        h.fadvance()
    assert [seg.v for seg in s] == [seg.v for seg in same]


def test_delete_section(keep):
    s = h.Section(name="s")
    s.nseg = 3
    ran = []
    change_nseg(s, 1, lambda: (h.delete_section(sec=s), ran.append(True)))
    assert ran == [True]
    assert not h.section_exists("s")
    h.finitialize(-65)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
