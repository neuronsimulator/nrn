# A point process without a section cannot receive events (#4048)
import re

import pytest

from neuron import h


def delete(b):
    h.delete_section(sec=b)


def change_nseg(b):
    h.keep_nseg_parm(0)
    try:
        b.nseg = 1
    finally:
        h.keep_nseg_parm(1)


@pytest.mark.parametrize("unlocate", [delete, change_nseg])
def test_finitialize(unlocate):
    b = h.Section(name="b")
    b.nseg = 3
    syn = h.ExpSyn(b(0.9))
    nc = h.NetCon(None, syn)
    h.finitialize(-65)
    unlocate(b)
    assert not syn.has_loc()
    message = re.escape(f"{syn} point process not located in a section")
    with pytest.raises(RuntimeError, match=message):
        h.finitialize(-65)
    with pytest.raises(RuntimeError, match=message):
        nc.event(0.1, 1)

    # the NetCon works again once its target has a section
    c = h.Section(name="c")
    syn.loc(c(0.5))
    nc.weight[0] = 0.5
    h.finitialize(-65)
    nc.event(0.1)
    while h.t < 0.2:
        h.fadvance()
    assert 0 < syn.g < 0.5


@pytest.mark.parametrize("cvode, nthread", [(0, 1), (1, 1), (0, 3)])
def test_during_run(cvode, nthread):
    # events to a point process whose section was deleted are dropped
    pc = h.ParallelContext()
    cv = h.CVode()
    a, b, c = (h.Section(name=name) for name in "abc")
    stim = h.NetStim()
    stim.start, stim.number, stim.interval, stim.noise = 1, 3, 1, 0
    syns = [h.NetRecSelf(sec(0.5)) for sec in (a, b, c)]
    ncs = [h.NetCon(stim, syn, 0, 1, 0.5) for syn in syns]
    pc.nthread(nthread)
    cv.active(cvode)
    h.dt = 0.025  # CVode changes it
    try:
        h.finitialize(-65)
        while h.t < 2.1:  # the second event and the first self event are on their way
            h.fadvance()
        delete(c)
        while h.t < 5:
            h.fadvance()
        assert [(syn.events, syn.selfevents, syn.weights) for syn in syns[:2]] == [
            (3, 3, 0.5)
        ] * 2
        del ncs[2]
        h.finitialize(-65)
        h.fadvance()
    finally:
        cv.active(0)
        pc.nthread(1)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
