import pytest
from neuron import h


def test_template_external_variables():
    h(
        """
        ext_val = -70
        double ext_arr[3]
        ext_arr[0] = 10
        ext_arr[1] = 20
        ext_arr[2] = 30
        strdef ext_str
        ext_str = "hello"
        objref ext_obj, ext_obj_arr[2]
        ext_obj = new Vector(2)
        ext_obj.x[0] = 3
        ext_obj.x[1] = 4
        ext_obj_arr[1] = new Vector(1)
        ext_obj_arr[1].x[0] = 5
        create ext_sec, ext_sec_arr[2]
        ext_sec.L = 123
        ext_sec_arr[1].L = 456

        begintemplate ExtVarCell
        external ext_val, ext_arr, ext_str, ext_obj, ext_obj_arr, ext_sec, ext_sec_arr
        public x
        proc init() { x = ext_val }
        endtemplate ExtVarCell
        """
    )

    c = h.ExtVarCell()
    assert c.x == -70.0

    # External scalar double: read, write, and pointer
    assert c.ext_val == -70.0
    c.ext_val = -60.0
    assert h.ext_val == -60.0
    assert c.ext_val == -60.0
    ref_val = c._ref_ext_val
    assert ref_val[0] == -60.0
    ref_val[0] = -55.0
    assert h.ext_val == -55.0
    assert c.x == -70.0

    # External double array: read, write, len, and element pointer
    assert len(c.ext_arr) == 3
    assert c.ext_arr[1] == 20.0
    c.ext_arr[1] = 42.0
    assert h.ext_arr[1] == 42.0
    ref_elem = c._ref_ext_arr[2]
    assert ref_elem[0] == 30.0
    ref_elem[0] = 99.0
    assert h.ext_arr[2] == 99.0

    # External string: read, write, and pointer
    assert c.ext_str == "hello"
    c.ext_str = "world"
    assert h.ext_str == "world"
    assert c.ext_str == "world"
    assert c._ref_ext_str[0] == "world"

    # External objref and objref array: read and write
    assert list(c.ext_obj) == [3.0, 4.0]
    new_vec = h.Vector([7, 8])
    c.ext_obj = new_vec
    assert list(h.ext_obj) == [7.0, 8.0]
    c.ext_obj = None
    assert h.ext_obj is None
    assert c.ext_obj is None
    assert list(c.ext_obj_arr[1]) == [5.0]
    c.ext_obj_arr[0] = h.Vector([11])
    assert list(h.ext_obj_arr[0]) == [11.0]

    # External section and section array: read (assignment raises TypeError)
    assert c.ext_sec.L == 123.0
    assert c.ext_sec_arr[1].L == 456.0
    with pytest.raises(TypeError):
        c.ext_sec = h.Section()
