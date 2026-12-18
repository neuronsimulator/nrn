# nrn#3987: SectionRef.parent and SectionRef.trueparent of a section without
# one raise AttributeError in Python (so hasattr and tab completion work)
# and print nothing. In HOC it is still an error.
import os
import rlcompleter
import tempfile

import pytest

from neuron import h


class CaptureStderr:
    """Capture what C code writes to file descriptor 2."""

    def __enter__(self):
        self.file = tempfile.TemporaryFile(mode="w+b")
        self.saved = os.dup(2)
        os.dup2(self.file.fileno(), 2)
        return self

    def __exit__(self, *args):
        os.dup2(self.saved, 2)
        os.close(self.saved)
        self.file.seek(0)
        self.text = self.file.read().decode()
        self.file.close()


def test_root_has_no_parent():
    soma = h.Section(name="soma")
    sr = h.SectionRef(sec=soma)
    for name in ("parent", "trueparent"):
        with CaptureStderr() as err:
            with pytest.raises(AttributeError) as e:
                getattr(sr, name)
        assert "SectionRef has no parent for soma" in str(e.value)
        assert err.text == ""
        with CaptureStderr() as err:
            assert not hasattr(sr, name)
        assert err.text == ""
    assert not sr.has_parent()


def test_completion():
    soma = h.Section(name="soma")
    sr = h.SectionRef(sec=soma)
    completer = rlcompleter.Completer({"sr": sr})
    with CaptureStderr() as err:
        matches = []
        state = 0
        while True:
            m = completer.complete("sr.", state)
            if m is None:
                break
            matches.append(m)
            state += 1
    assert err.text == ""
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


def test_hoc_still_errors():
    soma = h.Section(name="soma")
    sr = h.SectionRef(sec=soma)
    h.sr_ = sr
    with CaptureStderr():
        with pytest.raises(RuntimeError):
            h("sr_.parent")
