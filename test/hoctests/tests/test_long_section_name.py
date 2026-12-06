# Section names can have any length. The Python-side name accessors (the
# pysec_name hook behind secname() and nrn_sec2pysecname()) must return the
# whole name rather than truncating it into a fixed-size buffer.
import ctypes

import pytest
from neuron import h, nrn_dll_sym

LENGTHS = (100, 255, 256, 511, 512, 513, 1000, 5000)


@pytest.mark.parametrize("n", LENGTHS)
def test_python_section_names_are_whole(n):
    name = "a" * n
    sec = h.Section(name=name)
    assert sec.name() == name
    assert str(sec) == name

    # the HOC secname() with no argument goes through nrn_sec2pysecname(),
    # which prefixes Python sections with "_pysec."
    assert h.secname(sec=sec) == name
    with sec.push():
        assert h.secname() == "_pysec." + name
        assert h.secname(0) == name
        h("strdef sn")
        h.sectionname(h.sn)
        assert h.sn == name


@pytest.mark.parametrize("n", LENGTHS)
def test_hoc_section_pathname_is_whole(n):
    name = "b" * n
    sec = h.Section(name=name)
    pathname = nrn_dll_sym("hoc_section_pathname")
    pathname.restype = ctypes.c_char_p
    pathname.argtypes = [ctypes.c_void_p]
    ptr = int(sec.hoc_internal_name()[len("__nrnsec_") :], 16)
    assert pathname(ptr).decode() == "_pysec." + name
