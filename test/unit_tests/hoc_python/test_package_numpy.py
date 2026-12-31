import pytest


def test_from_neuron_import_numpy():
    # Published models (ModelDB 151681) use ``from neuron import numpy``.
    np = pytest.importorskip("numpy")
    from neuron import numpy

    assert numpy is np
