# nrn#3987: SectionRef.parent and SectionRef.trueparent of a section without
# one raise AttributeError in Python (so hasattr and tab completion work)
# and print nothing. In HOC it is still an error.
import rlcompleter

import pytest

from neuron import h


def test_root_has_no_parent(capfd):
    soma = h.Section(name="soma")
    sr = h.SectionRef(sec=soma)
    for name in ("parent", "trueparent"):
        with pytest.raises(AttributeError) as e:
            getattr(sr, name)
        assert "SectionRef has no parent for soma" in str(e.value)
        assert not hasattr(sr, name)
    assert capfd.readouterr().err == ""
    assert not sr.has_parent()


def test_completion(capfd):
    soma = h.Section(name="soma")
    sr = h.SectionRef(sec=soma)
    completer = rlcompleter.Completer({"sr": sr})
    matches = []
    state = 0
    while True:
        m = completer.complete("sr.", state)
        if m is None:
            break
        matches.append(m)
        state += 1
    assert capfd.readouterr().err == ""
    assert "sr.parent" in matches
    assert "sr.has_parent(" in matches


def test_with_parent():
    parent = h.Section(name="parent")
    child = h.Section(name="child")
    child.connect(parent(1))
    sr = h.SectionRef(sec=child)
    assert hasattr(sr, "parent")
    assert sr.parent == parent
    assert sr.has_trueparent()
    assert sr.trueparent == parent
    assert sr.root == parent


def test_hoc_still_errors(capfd):
    soma = h.Section(name="soma")
    sr = h.SectionRef(sec=soma)
    h("objref sr_")
    h.sr_ = sr
    for name in ("parent", "trueparent"):
        assert h("sr_." + name) is False
        assert "SectionRef has no parent for" in capfd.readouterr().err


if __name__ == "__main__":
    # ctest runs this file with the interpreter, not with pytest.
    raise SystemExit(pytest.main([__file__]))
