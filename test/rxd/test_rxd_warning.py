import warnings

import pytest


def test_warning_hierarchy(neuron_nosave_instance):
    import neuron

    _, rxd, _ = neuron_nosave_instance
    assert issubclass(neuron.NEURONWarning, UserWarning)
    assert issubclass(rxd.RxDWarning, neuron.NEURONWarning)


def test_rxd_warnings_use_rxd_warning(neuron_nosave_instance):
    h, rxd, _ = neuron_nosave_instance

    with pytest.warns(rxd.RxDWarning):
        rxd.Region([], name="empty")

    with pytest.warns(rxd.RxDWarning):
        rxd.geometry.ConstantArea()

    soma = h.Section("soma")
    cyt = rxd.Region(soma.wholetree(), name="cyt")
    ca = rxd.Species(cyt, name="ca", initial=0)
    with pytest.warns(rxd.RxDWarning):
        ca.nodes[0].include_flux(lambda: 0.0)

    ecs = rxd.Extracellular(-10, -10, -10, 10, 10, 10, dx=20)
    k = rxd.Species(ecs, name="k", charge=1, d=1.0, initial=0)
    with pytest.warns(rxd.RxDWarning):
        k.nodes[0].d = 2.0


def test_rxd_warning_filtering(neuron_nosave_instance):
    h, rxd, _ = neuron_nosave_instance

    with warnings.catch_warnings(record=True) as recorded:
        warnings.simplefilter("always")
        warnings.simplefilter("ignore", rxd.RxDWarning)
        rxd.Region([], name="ignored_empty")
        warnings.warn("non-rxd warning", UserWarning)

    assert len(recorded) == 1
    assert recorded[0].category is UserWarning
    assert str(recorded[0].message) == "non-rxd warning"

    with warnings.catch_warnings():
        warnings.simplefilter("error", rxd.RxDWarning)
        with pytest.raises(rxd.RxDWarning):
            rxd.Region([], name="error_empty")
