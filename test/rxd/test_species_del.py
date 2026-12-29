import gc
import numpy


def test_species_del(neuron_instance):
    """Test deleting an uninitialized species does not raise any error or
    exceptions.
    """

    h, rxd, data, save_path = neuron_instance
    soma = h.Section(name="soma")
    cyt = rxd.Region([soma])
    c = rxd.Species(cyt)
    try:
        c.__del__()
    except:
        assert False


def test_species_del_deferred_compaction(neuron_nosave_instance):
    """Deleting initialized species defers compaction until needed and keeps
    surviving species' nodes, indices, fluxes, and simulation results intact.
    """
    h, rxd, _ = neuron_nosave_instance
    sec = h.Section(name="sec")
    sec.L = 10
    sec.diam = 2
    sec.nseg = 3
    cyt = rxd.Region([sec], nrn_region="i")

    s0 = rxd.Species(cyt, d=1, initial=1.0, name="s0")
    s1 = rxd.Species(cyt, d=1, initial=2.0, name="s1")
    s2 = rxd.Species(cyt, d=1, initial=3.0, name="s2")
    _ = s0.nodes
    h.finitialize(-65)

    # Add 1D node fluxes to both a deleted species (s1) and a surviving species (s2).
    s1.nodes[0].include_flux(100.0, units="molecule/ms")
    s2.nodes[1].include_flux(200.0, units="molecule/ms")
    h.finitialize(-65)

    initial_len = len(rxd.node._volumes)
    del s0, s1
    gc.collect()
    # Compaction is deferred until the next simulation / update / allocation.
    assert rxd.node._pending_removals

    h.finitialize(-65)
    assert not rxd.node._pending_removals
    assert len(rxd.node._volumes) < initial_len
    numpy.testing.assert_allclose(s2.nodes.concentration, 3.0)
    assert s2.indices() == list(s2._secs[0].indices)

    before = s2.nodes[1].concentration
    h.continuerun(1.0)
    assert s2.nodes[1].concentration > before

    # Creating a new species after deleting s0 while s2 is alive triggers
    # deferred compaction inside node._allocate() without leaking slots.
    s3 = rxd.Species(cyt, d=1, initial=4.0, name="s3")
    _ = s3.nodes
    len_with_two = len(rxd.node._volumes)
    del s3
    gc.collect()
    assert rxd.node._pending_removals

    s4 = rxd.Species(cyt, d=1, initial=5.0, name="s4")
    _ = s4.nodes
    assert not rxd.node._pending_removals
    assert len(rxd.node._volumes) == len_with_two
    h.finitialize(-65)
    numpy.testing.assert_allclose(s2.nodes.concentration, 3.0)
    numpy.testing.assert_allclose(s4.nodes.concentration, 5.0)
