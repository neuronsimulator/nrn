import numpy
import pytest


def test_nodelist_diff(neuron_nosave_instance):
    h, rxd, _ = neuron_nosave_instance
    sec = h.Section()
    sec.nseg = 3
    cyt = rxd.Region([sec])
    species = rxd.Species(cyt, d=1)
    h.finitialize()
    nodes = species.nodes

    assert nodes.diff == [1, 1, 1]
    nodes.diff = 2
    assert [node.d for node in nodes] == [2, 2, 2]
    nodes.diff = [1, 2, 3]
    assert nodes.diff == [1, 2, 3]

    with pytest.raises(rxd.RxDException):
        nodes.diff = [4, 5]
    assert nodes.diff == [1, 2, 3]


def test_nodelist_diff_3d(neuron_nosave_instance):
    h, rxd, _ = neuron_nosave_instance
    sec = h.Section()
    sec.L = 5
    sec.diam = 2
    rxd.set_solve_type(dimension=3)
    cyt = rxd.Region([sec], dx=0.75)
    species = rxd.Species(cyt, d=1)
    h.finitialize()
    nodes = species.nodes

    nodes[-1:].diff = [(2, 3, 4)]
    values = nodes.diff
    assert list(values[0]) == [1, 1, 1]
    assert list(values[-1]) == [2, 3, 4]
    values[-1][0] = 5
    assert list(nodes[-1].d) == [2, 3, 4]


def test_nodelist_diff_extracellular(neuron_nosave_instance):
    h, rxd, _ = neuron_nosave_instance
    ecs = rxd.Extracellular(-10, -10, -10, 10, 10, 10, dx=10)
    species = rxd.Species(ecs, d=1)
    nodes = species.nodes

    with pytest.warns(UserWarning, match="whole extracellular grid"):
        nodes[:1].diff = 2
    assert nodes.diff == [2] * len(nodes)
    with pytest.warns(UserWarning, match="whole extracellular grid"):
        nodes[:1].diff = [numpy.array([2, 3, 4])]
    assert list(nodes[-1].d) == [2, 3, 4]


def test_only_nodes(neuron_instance):
    """Test to make sure node lists only contain nodes"""

    h, rxd, data, save_path = neuron_instance

    dend = h.Section("dend")
    r = rxd.Region(h.allsec())
    hydrogen = rxd.Species(r, initial=1)
    water = rxd.Species(r, initial=1)

    h.finitialize(-65)

    nodelist = hydrogen.nodes

    # test that should not work, so an append that succeeds is an error

    try:
        nodelist.append(water.nodes)  # append nodelist
        raise Exception("should not get here")
    except TypeError:
        ...

    try:
        nodelist.extend([1, 2, 3, water.nodes[0]])  # extend with non-nodes
        raise Exception("should not get here")
    except TypeError:
        ...

    try:
        nodelist[0] = 17
        raise Exception("should not get here")
    except TypeError:
        ...

    try:
        nl = rxd.nodelist.NodeList(
            [1, 2, 3, water.nodes[0]]
        )  # create NodeList with non-nodes
        raise Exception("should not get here")
    except TypeError:
        ...

    try:
        nodelist.insert(1, "llama")  # insert non-node into nodelist
        raise Exception("should not get here")
    except TypeError:
        ...

    # test that should work, so getting in the except is an error
    try:
        nodelist.append(water.nodes[0])  # append node
    except TypeError:
        raise Exception("should not get here")

    try:
        original_length = len(nodelist)  # extend nodes
        nodelist.extend(item for item in water.nodes)
        assert len(nodelist) == original_length + len(water.nodes)
    except TypeError:
        raise Exception("should not get here")

    try:
        nodelist[0] = water.nodes[0]
    except TypeError:
        raise Exception("should not get here")

    try:
        nl = rxd.nodelist.NodeList(
            [water.nodes[0], water.nodes[0]]
        )  # create nodelist with nodes
    except TypeError:
        raise Exception("should not get here")

    try:
        nodelist.insert(1, water.nodes[0])  # insert node into nodelist
    except TypeError:
        raise Exception("should not get here")

    try:
        nl = rxd.nodelist.NodeList([])  # create empty nodelist
    except TypeError:
        raise Exception("should not get here")

    try:
        nl = rxd.nodelist.NodeList(
            item for item in [water.nodes[0], water.nodes[0]]
        )  # create nodelist with nodes generator
        assert len(nl) == 2
    except TypeError:
        raise Exception("should not get here")


def test_different_regions(neuron_nosave_instance):
    h, rxd, _ = neuron_nosave_instance
    sec = h.Section(name="sec")
    cyt = rxd.Region(h.allsec())
    ecs = rxd.Extracellular(-10, -10, -10, 10, 10, 10, dx=10)
    k = rxd.Species([ecs, cyt], name="k", charge=1)
    nd = k.nodes(sec)
    assert abs(nd.x[0] - 0.5) < 1e-12


@pytest.mark.filterwarnings("ignore:Changing the diffusion coefficient")
@pytest.mark.parametrize("access", ["node", "species", "region"])
@pytest.mark.parametrize("reuse", ["assigned", "returned"])
def test_extracellular_d_reused_array(neuron_nosave_instance, access, reuse):
    """An array changed in place and assigned again must reach the solver."""
    h, rxd, _ = neuron_nosave_instance
    ecs = rxd.Extracellular(-10, -10, -10, 10, 10, 10, dx=10)
    species = rxd.Species(ecs, d=0, initial=lambda node: float(node._i == 0))
    node = species.nodes[0]
    h.finitialize(-65)
    target = {"node": node, "species": species, "region": species[ecs]}[access]

    d = numpy.zeros(3)
    target.d = d
    if reuse == "returned":
        d = target.d
    d[:] = 5
    target.d = d
    assert list(node.d) == [5, 5, 5]

    before = node.value
    h.fadvance()
    assert node.value < before


@pytest.mark.filterwarnings("ignore:Changing the diffusion coefficient")
def test_extracellular_d_invalid(neuron_nosave_instance):
    """Invalid coefficients are rejected and leave the previous value in place."""
    h, rxd, _ = neuron_nosave_instance
    ecs = rxd.Extracellular(-10, -10, -10, 10, 10, 10, dx=10)
    species = rxd.Species(ecs, d=1)
    node = species.nodes[0]

    for value in ([5, 5], [1, 2, 3, 4]):
        with pytest.raises(rxd.RxDException):
            node.d = value
    with pytest.raises(ValueError):
        node.d = "abc"
    assert node.d == 1
