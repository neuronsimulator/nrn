# A WATCH condition can call a FUNCTION. See ../watch_func.inc

from neuron import h

h.load_file("stdrun.hoc")
pc = h.ParallelContext()


def run(cls, nthread):
    # v rises linearly, so each instance reaches its own limit at a different time
    secs = [h.Section(name=f"s{i}") for i in range(2)]
    stims = []
    pps = []
    for sec in secs:
        sec.L = sec.diam = 10
        stims.append(h.IClamp(sec(0.5)))
        stims[-1].dur = 1e9
        stims[-1].amp = 0.05
        for thresh in (-50, -30, -10):
            pps.append(cls(sec(0.5)))
            pps[-1].thresh = thresh
    pc.nthread(nthread)
    h.finitialize(-65)
    h.continuerun(10)
    pc.nthread(1)

    t_var = [pp.t_var for pp in pps]
    assert 0 < t_var[0] < t_var[1] < t_var[2]
    assert t_var[3:] == t_var[:3]
    assert [pp.t_func for pp in pps] == t_var


def test_watch_func_not_vectorized():
    run(h.WatchFunc, 1)


def test_watch_func_threadsafe():
    run(h.WatchFuncTS, 1)
    run(h.WatchFuncTS, 2)


if __name__ == "__main__":
    test_watch_func_not_vectorized()
    test_watch_func_threadsafe()
