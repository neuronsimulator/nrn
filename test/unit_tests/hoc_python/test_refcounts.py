from neuron import h, nrn
import gc
import sys
import tracemalloc

version_info = sys.version_info
major_minor = version_info.major * 100 + version_info.minor


def version_dependent_refcount(rcnt: int) -> int:
    """
    Refcounting has changed in Python 3.14 so we need to modify what NEURON expects.

    For more details, see:
    https://docs.python.org/3.14/whatsnew/3.14.html#whatsnew314-refcount
    """
    return rcnt if major_minor < 314 else rcnt - 1


def test_seg_from_sec_x_ref_python():
    """
    A reproducer of calling `seg_from_sec_x` with a Python Section
    """
    soma1 = nrn.Section("soma1")
    nc1 = h.NetCon(soma1(0.5)._ref_v, None)
    seg1 = nc1.preseg()
    del soma1

    assert sys.getrefcount(seg1) == version_dependent_refcount(2)
    # It is unclear why we get 3 ref-counts when we use plain python. With nrniv we get 2.
    # At least it is consistent with the test below and we assert that the section
    # really gets deleted (in hoc)
    assert sys.getrefcount(seg1.sec) == version_dependent_refcount(3)  # seg->pysec_ + 1

    del seg1  # NOTE: section fully destroyed together with segment
    gc.collect()

    h("n_sections=0")
    h("forall { n_sections+=1 }")
    h('soma_is_valid=section_exists("soma1")')
    assert h.n_sections == 0
    assert not h.soma_is_valid


def test_seg_from_sec_x_ref_hocpy():
    """A reproducer of calling `seg_from_sec_x` without a Python Section

    Without the fix we would get one extra ref to sec and possibly (upon interpreter exit):
      "Fatal Python error: bool_dealloc: "deallocating True or False: bug likely caused by a
       refcount error in a C extension"
    """
    h("create soma")
    h("objref nc")
    h("objref nil")
    h("soma nc = new NetCon(&v(0.5), nil)")
    nc = h.nc
    seg = nc.preseg()  # uses `seg_from_sec_x`

    assert sys.getrefcount(seg) == version_dependent_refcount(2)
    assert sys.getrefcount(seg.sec) == version_dependent_refcount(3)  # seg->pysec_ + 1

    del seg  # NOTE: section py wrapper destroyed with segment, hoc-level section kept
    gc.collect()

    h("n_sections=0")
    h("forall { n_sections+=1 }")
    h('soma_is_valid=section_exists("soma")')
    assert h.n_sections == 1
    assert h.soma_is_valid


def test_new_builtin_instance_does_not_leak():
    """Creating an instance of a built-in class, or of a Python subclass of one, must not leave
    the temporary HocObject of the class call behind (96 bytes per instance before the fix)."""

    class MyVector(h.Vector):
        pass

    sec = h.Section(name="leak_test")
    syn = h.ExpSyn(sec(0.5))
    n = 10_000
    for make in (h.Vector, MyVector, lambda: h.NetCon(None, syn)):
        make()
        gc.collect()
        tracemalloc.start()
        for _ in range(n):
            make()
        gc.collect()
        leaked = tracemalloc.get_traced_memory()[0]
        tracemalloc.stop()
        assert leaked < 8 * n, f"{make}: {leaked / n:.0f} bytes left per instance"
