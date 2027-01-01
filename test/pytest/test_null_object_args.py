import pytest
from neuron import h


def test_none_args_raise_instead_of_segfault():
    with pytest.raises(RuntimeError, match="not a PythonObject"):
        h.Vector(None)

    with pytest.raises(RuntimeError, match="not a PythonObject"):
        h.Vector().from_python(None)

    with pytest.raises(RuntimeError, match="not a Python nrn.Section"):
        h.SectionRef(None)

    sl = h.SectionList()
    with pytest.raises(RuntimeError, match="not a Python nrn.Section"):
        sl.append(None)

    sf = h.StringFunctions()
    with pytest.raises(RuntimeError, match="cannot have aliases"):
        sf.alias(None)

    with pytest.raises(RuntimeError, match="cannot have aliases"):
        sf.alias_list(None)
