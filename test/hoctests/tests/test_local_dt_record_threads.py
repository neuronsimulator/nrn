"""Vector record and play with a local variable time step and several threads."""

import pytest

from neuron import h

h.load_file("stdrun.hoc")
pc = h.ParallelContext()


def run(nthread):
    """Each cell has its own time steps, its own recording and its own stimulus."""
    secs = [h.Section(name=f"s{i}") for i in range(4)]
    stims, vecs = [], []
    times = h.Vector([0, 1, 2, 3])
    for i, sec in enumerate(secs):
        sec.insert("hh")
        stims.append(h.IClamp(sec(0.5)))
        stims[i].dur = 1e9
        amp = h.Vector([0, 0.1 * i, 0.2 * i, 0])
        amp.play(stims[i]._ref_amp, times, True)
        v, t = h.Vector(), h.Vector()
        h.cvode.record(sec(0.5)._ref_v, v, t, sec=sec)
        vecs.append((t, v, amp))
    h.cvode_active(True)
    h.cvode.use_local_dt(True)
    pc.nthread(nthread)
    try:
        h.finitialize(-65)
        h.continuerun(3)
        return [(t.to_python(), v.to_python()) for t, v, _ in vecs]
    finally:
        pc.nthread(1)
        h.cvode.use_local_dt(False)
        h.cvode_active(False)


@pytest.mark.parametrize("nthread", [2, 3, 4])
def test_same_as_one_thread(nthread):
    expected = run(1)
    # the cells do not have the same time steps
    assert len({len(t) for t, _ in expected}) > 1
    assert run(nthread) == expected


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
