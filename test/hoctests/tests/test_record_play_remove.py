"""A Vector stops to record or play after finitialize and the run goes on."""

import pytest

from neuron import h

h.load_file("stdrun.hoc")

KINDS = ["record", "record_tvec", "record_dt", "record_times", "play_step", "play"]
pc = h.ParallelContext()


@pytest.fixture(params=["fixed", "cvode", "local", "threads"])
def method(request):
    Model.local_dt = request.param == "local"
    if request.param == "threads":
        # One after the other: Vector.record with an interval or with times reads
        # the voltage from the first thread, and Vector.play sets a flag that all
        # threads share. The thread sanitizer reports both.
        pc.nthread(3, False)
    elif request.param != "fixed":
        h.cvode_active(True)
    yield request.param
    Model.local_dt = False
    h.cvode.use_local_dt(False)
    h.cvode_active(False)
    pc.nthread(1)


@pytest.fixture
def local_dt():
    h.cvode_active(True)
    Model.local_dt = True
    yield
    Model.local_dt = False
    h.cvode.use_local_dt(False)
    h.cvode_active(False)
    pc.nthread(1)


class Model:
    """Three cells. The Vectors in self.vecs are removed during the run."""

    local_dt = False

    def __init__(self, kind):
        self.kind = kind
        self.secs = [h.Section(name=f"s{i}") for i in range(3)]
        if self.local_dt:  # ignored if there are no sections
            h.cvode.use_local_dt(True)
        self.stims = []
        for sec in self.secs:
            sec.insert("hh")
            self.stims.append(h.IClamp(sec(0.5)))
            self.stims[-1].dur = 1e9
        self.v = h.Vector().record(self.secs[0](0.5)._ref_v, 0.5)
        self.times = h.Vector([0, 1, 2, 3, 4])
        self.vecs = [vec for i in range(3) for vec in self.start(i)]

    def start(self, i):
        ref = self.secs[i](0.5)._ref_v
        vec = h.Vector()
        if self.kind == "record":
            return [vec.record(ref)]
        if self.kind == "record_tvec":
            tvec = h.Vector()
            h.cvode.record(ref, vec, tvec, sec=self.secs[i])
            return [vec, tvec]
        if self.kind == "record_dt":
            return [vec.record(ref, 0.1)]
        if self.kind == "record_times":
            return [vec.record(ref, self.times)]
        vec = h.Vector([0, 1, 2, 3, 4])
        vec.play(self.stims[i]._ref_amp, self.times, self.kind == "play")
        return [vec]

    def remove(self, how):
        if how == "destroy":
            self.vecs.clear()
        for vec in self.vecs:
            if self.kind.startswith("play"):
                vec.play_remove()
            else:
                h.cvode.record_remove(vec)
        self.sizes = [len(vec) for vec in self.vecs]

    def check(self):
        assert bool(h.cvode.use_local_dt()) == self.local_dt
        assert h.t == pytest.approx(3.5)
        assert len(self.v) == 8  # still records
        assert [len(vec) for vec in self.vecs] == self.sizes
        if self.kind == "play_step":
            # the value at the time of the removal
            assert [stim.amp for stim in self.stims] == [1, 1, 1]


@pytest.mark.parametrize("how", ["destroy", "remove"])
@pytest.mark.parametrize("kind", KINDS)
def test_between_runs(method, kind, how):
    model = Model(kind)
    for _ in range(2):  # again after a new finitialize
        h.finitialize(-65)
        h.continuerun(1.5)
        model.remove(how)
        h.continuerun(3.5)
        model.check()


@pytest.mark.parametrize("kind", KINDS)
def test_during_run(method, kind):
    model = Model(kind)
    fih = h.FInitializeHandler(
        1, lambda: h.cvode.event(1.5, lambda: model.remove("destroy"))
    )
    h.finitialize(-65)
    h.continuerun(3.5)
    model.check()


@pytest.mark.parametrize("kind", ["record_dt", "record_times"])
def test_record_again(kind):
    """The new recording starts with the next finitialize."""
    model = Model(kind)
    h.finitialize(-65)
    h.continuerun(1.5)
    for sec, vec in zip(model.secs, model.vecs):
        vec.record(sec(0.5)._ref_v)
    h.continuerun(3.5)
    h.finitialize(-65)
    h.continuerun(3.5)
    vec = model.vecs[0]
    assert len(vec) == round(3.5 / h.dt) + 1
    assert vec.to_python()[:: round(0.5 / h.dt)] == model.v.to_python()


@pytest.mark.parametrize("kind", ["record", "record_tvec", "play_step", "play"])
def test_local_dt_with_threads(local_dt, kind):
    """Each recording must be in the list of one Cvode only."""
    pc.nthread(2)
    model = Model(kind)
    for _ in range(2):
        h.finitialize(-65)
        h.continuerun(1.5)
        model.remove("destroy")
        h.continuerun(3.5)
        model.check()


@pytest.mark.parametrize("kind", ["record", "play"])
def test_after_change_of_threads(local_dt, kind):
    """The Cvodes that had the recordings in their lists do not exist any more."""
    model = Model(kind)
    h.finitialize(-65)
    h.continuerun(1)
    pc.nthread(3)
    h.fcurrent()  # deletes the Cvodes
    model.remove("destroy")
    h.finitialize(-65)
    h.continuerun(3.5)
    model.check()


@pytest.mark.parametrize("through_file", [False, True])
def test_savestate(tmp_path, through_file):
    """The event of a removed Vector can be in the saved queue."""
    model = Model("record_dt")
    h.finitialize(-65)
    h.continuerun(1.5)
    model.remove("destroy")
    state = h.SaveState()
    state.save()
    if through_file:
        path = str(tmp_path / "state.dat")
        state.fwrite(h.File(path))
        state = h.SaveState()
        state.fread(h.File(path))
    h.continuerun(3.5)
    v = model.secs[1](0.5).v
    state.restore()
    assert h.t == pytest.approx(1.5)
    h.continuerun(3.5)
    assert model.secs[1](0.5).v == v


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
