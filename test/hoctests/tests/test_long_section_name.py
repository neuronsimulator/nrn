# Section names can have any length. The Python-side name accessors (the
# pysec_name hook behind secname() and sectionname()) must return the whole
# name rather than cutting it off in a fixed-size buffer.
from neuron import h

LENGTHS = (100, 255, 256, 511, 512, 513, 1000, 5000)


def check_python_section_name(n):
    name = "a" * n
    sec = h.Section(name=name)
    assert sec.name() == name
    assert str(sec) == name
    assert h.secname(sec=sec) == "_pysec." + name
    sec.push()
    try:
        assert h.secname() == "_pysec." + name
        assert h.secname(0) == name
        h("sectionname(long_section_name_sn)")
        assert h.long_section_name_sn == "_pysec." + name
    finally:
        h.pop_section()


def test_python_section_names_are_whole():
    h("strdef long_section_name_sn")
    for n in LENGTHS:
        check_python_section_name(n)


if __name__ == "__main__":
    test_python_section_names_are_whole()
