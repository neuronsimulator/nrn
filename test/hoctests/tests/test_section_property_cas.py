"""h.L, h.nseg, h.Ra and h.rallbranch use the accessed section and leave h.cas() alone (#4032)"""

import pytest
from neuron import h

values = {"L": 50.0, "nseg": 3, "Ra": 80.0, "rallbranch": 2.0}


@pytest.fixture
def sections():
    first = h.Section(name="first")
    second = h.Section(name="second")
    second.push()
    yield first, second
    h.pop_section()


@pytest.mark.parametrize("name", values)
def test_read_and_assign(sections, name):
    first, second = sections
    first_value = getattr(first, name)
    setattr(second, name, values[name])
    for _ in range(3):
        assert getattr(h, name) == values[name]
        assert h.cas() == second
    setattr(second, name, first_value)
    setattr(h, name, values[name])
    assert h.cas() == second
    assert getattr(second, name) == values[name]
    assert getattr(first, name) == first_value


@pytest.mark.parametrize("name", values)
def test_no_reference(sections, name):
    first, second = sections
    with pytest.raises(TypeError, match="Cannot be a reference"):
        getattr(h, "_ref_" + name)
    assert h.cas() == second


def test_refused_nseg(sections):
    first, second = sections
    with pytest.raises(ValueError):
        h.nseg = 0
    assert h.cas() == second


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
