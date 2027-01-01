def test_region_sections(neuron_instance):
    """A test that regions and species do not keep sections alive"""

    h, rxd, data, save_path = neuron_instance
    soma = h.Section(name="soma")
    cyt = rxd.Region(soma.wholetree(), name="cyt")
    ca = rxd.Species(cyt, name="ca", charge=2)
    h.finitialize(-65)
    soma = None

    for sec in h.allsec():
        assert False


def test_section_removal(neuron_instance):
    """A test that deleted sections are removed from rxd"""

    h, rxd, data, save_path = neuron_instance
    soma = h.Section(name="soma")
    cyt = rxd.Region(soma.wholetree(), name="cyt")
    ca = rxd.Species(cyt, name="ca", charge=2)
    h.finitialize(-65)

    soma = h.Section(name="soma")
    h.finitialize(-65)

    assert not ca.nodes


def test_FractionalVolume_zero_surface_fraction_3d(neuron_instance):
    h, rxd, data, save_path = neuron_instance
    dend1 = h.Section("dend1")
    dend1.nseg = 5
    import warnings

    with warnings.catch_warnings(record=True) as w:
        cyt = rxd.Region(
            dend1.wholetree(),
            "i",
            name="cyt",
            geometry=rxd.FractionalVolume(volume_fraction=0.8),
            dx=0.25,
        )
        ca = rxd.Species(cyt, name="ca", charge=2, initial=1e-12)
        dend1.L = 10
        dend1.diam = 2
        rxd.set_solve_type(domain=[dend1], dimension=3)
        h.finitialize()
        assert len(w) == 1


def test_FractionalVolume_zero_surface_fraction_1d(neuron_instance):
    h, rxd, data, save_path = neuron_instance
    dend1 = h.Section("dend1")
    dend1.nseg = 5
    import warnings

    with warnings.catch_warnings(record=True) as w:
        cyt = rxd.Region(
            dend1.wholetree(),
            "i",
            name="cyt",
            geometry=rxd.FractionalVolume(volume_fraction=0.8),
            dx=0.25,
        )
        ca = rxd.Species(cyt, name="ca", charge=2, initial=1e-12)
        dend1.L = 10
        dend1.diam = 2
        rxd.set_solve_type(domain=[dend1], dimension=1)
        h.finitialize()
        assert len(w) == 1


def test_assign_parents_tree_and_regions(neuron_nosave_instance):
    """Verify parent assignment for connected branches, missing parents, and
    separate regions on the same morphology tree.
    """
    h, rxd, _ = neuron_nosave_instance
    soma = h.Section(name="soma")
    dend_a = h.Section(name="dend_a")
    dend_b = h.Section(name="dend_b")
    branch_a1 = h.Section(name="branch_a1")
    for sec in (soma, dend_a, dend_b, branch_a1):
        sec.L = 10
        sec.diam = 2
        sec.nseg = 3

    dend_a.connect(soma(1.0))
    dend_b.connect(soma(1.0))
    branch_a1.connect(dend_a(1.0))

    # Region 1 excludes soma so dend_a and dend_b share a virtual root at soma,
    # while branch_a1 connects directly to dend_a.
    r1 = rxd.Region([dend_a, dend_b, branch_a1], name="r1")
    # Region 2 only has soma; dend_a in r1 must not link to soma in r2.
    r2 = rxd.Region([soma], name="r2")
    sp = rxd.Species([r1, r2], d=1, initial=1, name="sp")
    _ = sp.nodes

    by_key = {(s._region, s._sec): s for s in sp._secs}
    # branch_a1's parent in r1 is dend_a's Section1D at its 1-end node (index nseg).
    parent_obj, parent_idx = by_key[(r1, branch_a1)]._parent
    assert parent_obj is by_key[(r1, dend_a)]
    assert parent_idx == dend_a.nseg

    # dend_a and dend_b share the same virtual root (missing parent soma in r1).
    p_a_obj, p_a_root = by_key[(r1, dend_a)]._parent
    p_b_obj, p_b_root = by_key[(r1, dend_b)]._parent
    assert p_a_obj() is sp and p_b_obj() is sp
    assert p_a_root == p_b_root

    # soma in r2 has its own root distinct from r1's virtual root.
    p_s_obj, p_s_root = by_key[(r2, soma)]._parent
    assert p_s_obj() is sp
    assert p_s_root != p_a_root
