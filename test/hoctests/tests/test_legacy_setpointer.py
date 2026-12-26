# h.setpointer is deprecated in favor of h._ref_foo = h.ref_bar
# This test file started out life to cover nrnpy_setpointer_helper

from neuron import h
from neuron.expect_hocerr import expect_err, set_quiet

set_quiet(False)


def test_setpointer1():
    s = h.Section("soma")
    s.insert("sdatats")
    seg = s(0.5)
    mech = seg.sdatats
    vref = seg._ref_v
    h.setpointer(vref, "p", mech)
    seg.v = -10
    print(seg.v, mech.p, seg, mech)
    mech.p = 25
    print(seg.v, mech.p, seg, mech)
    return s


def test_setpointer2():
    s = h.Section("soma")
    s.insert("sdatats")
    seg = s(0.5)

    expect_err('h.setpointer(seg._ref_v, "foo", seg.sdatats)')
    expect_err('h.setpointer(seg._ref_v, "p", seg)')
    expect_err("h.setpointer(seg._ref_v, 5, seg.sdatats)")


def test_setpointer_stale():
    s = h.Section("soma")
    s.insert("sdatats")
    seg = s(0.5)
    mech = seg.sdatats
    s.uninsert("sdatats")
    s.insert("sdatats")
    try:
        h.setpointer(seg._ref_v, "p", mech)
    except ReferenceError as e:
        print(e)
    else:
        assert False


def test_setpointer_bad_name():
    s = h.Section("soma")
    s.insert("sdatats")
    seg = s(0.5)
    for name in (5, "\u00e9"):
        try:
            h.setpointer(seg._ref_v, name, seg.sdatats)
        except TypeError as e:
            assert "setpointer(_ref_hocvar" in str(e)
        else:
            assert False


if __name__ == "__main__":
    s = test_setpointer1()
    s = test_setpointer2()
    test_setpointer_stale()
    test_setpointer_bad_name()
