import pytest
from neuron import n


def test_density_mechanism_insert_and_uninsert():
    soma = n.Section("soma")
    dend = n.Section("dend")

    # Valid: single section and iterables of sections
    n.hh.insert(soma)
    assert "hh" in soma.psection()["density_mechs"]
    n.hh.uninsert(soma)
    assert "hh" not in soma.psection()["density_mechs"]

    n.hh.insert([soma, dend])
    assert "hh" in soma.psection()["density_mechs"]
    assert "hh" in dend.psection()["density_mechs"]
    n.hh.uninsert((s for s in (soma, dend)))
    assert "hh" not in soma.psection()["density_mechs"]
    assert "hh" not in dend.psection()["density_mechs"]

    # Invalid: segment (empty or with mechanisms), string, non-iterable, mixed list
    for bad in (soma(0.5), "soma", None, 123, [soma, soma(0.5)]):
        with pytest.raises(TypeError):
            n.hh.insert(bad)
        with pytest.raises(TypeError):
            n.hh.uninsert(bad)
    # Ensure failed mixed list did not partially insert into soma
    assert "hh" not in soma.psection()["density_mechs"]
