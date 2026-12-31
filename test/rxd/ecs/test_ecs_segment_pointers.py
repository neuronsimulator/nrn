import pytest


@pytest.fixture
def ecs_model(neuron_nosave_instance):
    """Two extracellular species, one section with 3D points and one without."""

    h, rxd, _ = neuron_nosave_instance
    dend = h.Section(name="dend")
    dend.pt3dadd(0, 0, 0, 2)
    dend.pt3dadd(30, 0, 0, 2)
    dend.nseg = 3
    axon = h.Section(name="axon")
    axon.L = 20
    axon.diam = 1
    axon.connect(dend(1))
    ecs = rxd.Extracellular(-60, -60, -60, 90, 60, 60, dx=10)
    k = rxd.Species(ecs, name="k", d=1, charge=1, initial=3)
    na = rxd.Species(ecs, name="na", d=1, charge=1, initial=140)
    yield (h, dend, ecs, (k, na))


def _count_searches(monkeypatch):
    """Record each search for the voxels of all segments."""
    from neuron.rxd import species

    cls = species._ExtracellularSpecies
    locate = cls._locate_segments
    searches = []

    def counted(self):
        searches.append(self._species)
        return locate(self)

    monkeypatch.setattr(cls, "_locate_segments", counted)
    return searches


def test_ecs_segments_located_once(ecs_model, monkeypatch):
    """Segments are located again only after a change, once per species"""

    h, dend, ecs, _ = ecs_model
    # the first one also inserts the ions, which changes the structure
    h.finitialize(-65)
    searches = _count_searches(monkeypatch)
    h.finitialize(-65)
    assert searches == []
    dend.L = 45
    h.finitialize(-65)
    assert sorted(searches) == ["k", "na"]


def _replace_last_point(h, sec):
    sec.pt3dremove(1)
    sec.pt3dadd(50, 0, 0, 1)


@pytest.mark.parametrize(
    "change",
    [
        lambda h, sec: setattr(sec, "L", 45),
        lambda h, sec: setattr(sec, "diam", 5),
        lambda h, sec: setattr(sec, "nseg", 5),
        lambda h, sec: sec.pt3dchange(1, 30, 40, 0, 6),
        lambda h, sec: sec.pt3dadd(30, 30, 0, 3),
        _replace_last_point,
    ],
    ids=["L", "diam", "nseg", "pt3dchange", "pt3dadd", "pt3dremove"],
)
@pytest.mark.parametrize("finitialize", [True, False])
def test_ecs_pointers_follow_changes(ecs_model, change, finitialize):
    """The kept pointers are the ones a new search finds, also when NEURON has
    not processed the change yet"""

    h, dend, ecs, all_species = ecs_model
    h.finitialize(-65)
    change(h, dend)
    if finitialize:
        h.finitialize(-65)
    for s in all_species:
        instance = s[ecs]._extracellular()
        kept = instance._segment_pointers()
        instance._pointers_key = None
        assert kept == instance._segment_pointers()
        assert len(kept[0]) == dend.nseg + 1


def test_ecs_current_scale_follows_faraday(ecs_model):
    """A new h.FARADAY changes the kept current scale factors"""

    h, dend, ecs, all_species = ecs_model
    h.finitialize(-65)
    instances = [s[ecs]._extracellular() for s in all_species]
    before = [instance._segment_pointers()[3] for instance in instances]
    faraday = h.FARADAY
    try:
        h.FARADAY = 2 * faraday
        for instance, old in zip(instances, before):
            assert instance._segment_pointers()[3] == [x / 2 for x in old]
    finally:
        h.FARADAY = faraday


@pytest.mark.parametrize("finitialize", [True, False])
def test_ecs_pointers_follow_sections(ecs_model, finitialize):
    """Pointers to a deleted section are dropped, and a new section is found"""

    h, dend, ecs, all_species = ecs_model
    h.finitialize(-65)
    h.delete_section(sec=dend)
    if finitialize:
        h.finitialize(-65)
    for s in all_species:
        assert len(s[ecs]._extracellular()._segment_pointers()[0]) == 1
    soma = h.Section(name="soma")
    soma.pt3dadd(0, 40, 0, 5)
    soma.pt3dadd(5, 40, 0, 5)
    h.finitialize(-65)
    for s in all_species:
        assert len(s[ecs]._extracellular()._segment_pointers()[0]) == 2
