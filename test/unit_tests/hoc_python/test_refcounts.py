from neuron import h, hclass, nrn
import gc
import sys
import tracemalloc
import weakref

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


def test_netcon_celllist_no_refcount_leak():
    """Verify precelllist, postcelllist, and CVode.netconlist do not leak Python cells (#1760)."""
    cv = h.CVode()

    class Cell:
        def __init__(self):
            self.soma = h.Section(name="soma", cell=self)

    c1 = Cell()
    c2 = Cell()
    w1 = weakref.ref(c1)
    w2 = weakref.ref(c2)

    syn = h.ExpSyn(c2.soma(0.5))
    nc = h.NetCon(c1.soma(0.5)._ref_v, syn, sec=c1.soma)

    r1_before = sys.getrefcount(c1)
    r2_before = sys.getrefcount(c2)

    for _ in range(10):
        assert list(nc.precelllist()) == [nc]
        assert list(nc.postcelllist()) == [nc]
        assert nc in list(cv.netconlist("", "", ""))

    assert sys.getrefcount(c1) == r1_before
    assert sys.getrefcount(c2) == r2_before

    del nc, syn, c1, c2
    gc.collect()
    assert w1() is None
    assert w2() is None


def test_netcon_celllist_hoc_cell():
    """Verify precelllist, postcelllist, and CVode.netconlist preserve live HOC cells."""
    cv = h.CVode()
    h(
        """
    begintemplate RefTestHCell
    public soma
    create soma
    proc init() { create soma }
    endtemplate RefTestHCell
    """
    )

    hc1 = h.RefTestHCell()
    hc2 = h.RefTestHCell()
    syn = h.ExpSyn(hc2.soma(0.5))
    nc = h.NetCon(hc1.soma(0.5)._ref_v, syn, sec=hc1.soma)

    for _ in range(5):
        assert list(nc.precelllist()) == [nc]
        assert list(nc.postcelllist()) == [nc]
        assert nc in list(cv.netconlist(hc1, "", ""))
        assert nc in list(cv.netconlist("", hc2, ""))
        assert nc in list(cv.netconlist("", "", ""))


def test_netconlist_python_cells():
    """CVode.netconlist finds a cell given as an object, for a Python class and for a Python
    subclass of a HOC template"""
    cv = h.CVode()
    h("begintemplate NetconlistCell\nendtemplate NetconlistCell")

    class PythonCell:
        pass

    class TemplateCell(hclass(h.NetconlistCell)):
        pass

    for cell_class in PythonCell, TemplateCell:
        cell, other = cell_class(), cell_class()
        soma = h.Section(name="soma", cell=cell)
        syn = h.ExpSyn(soma(0.5))
        nc = h.NetCon(soma(0.5)._ref_v, syn, sec=soma)
        assert list(cv.netconlist(cell, "", "")) == [nc]
        assert list(cv.netconlist("", cell, "")) == [nc]
        assert len(cv.netconlist(other, "", "")) == 0
        assert len(cv.netconlist("", other, "")) == 0
        del nc, syn, soma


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


def test_section_cell_weakref():
    """Exercise pysec2cell, pysec_cell, and pysec_cell_equals for live and dead weakrefs."""

    class Cell:
        pass

    # Live weakrefs: pysec2cell, pysec_cell, pysec_cell_equals
    c1 = Cell()
    c2 = Cell()
    s1 = h.Section(name="s1", cell=c1)
    s2 = h.Section(name="s2", cell=c2)
    syn1 = h.ExpSyn(s2(0.5))
    nc1 = h.NetCon(s1(0.5)._ref_v, syn1, sec=s1)

    assert s1.cell() is c1
    assert s2.cell() is c2
    assert nc1.precell() is c1
    assert nc1.postcell() is c2
    assert list(nc1.precelllist()) == [nc1]
    assert list(nc1.postcelllist()) == [nc1]

    # Dead weakrefs: drop strong references so the cell weakrefs expire
    c3 = Cell()
    c4 = Cell()
    s3 = h.Section(name="s3", cell=c3)
    s4 = h.Section(name="s4", cell=c4)
    syn2 = h.ExpSyn(s4(0.5))
    nc2 = h.NetCon(s3(0.5)._ref_v, syn2, sec=s3)

    assert s3.cell() is c3
    assert nc2.precell() is c3
    assert nc2.postcell() is c4

    del c3, c4
    gc.collect()

    assert s3.cell() is None
    assert s4.cell() is None
    assert nc2.precell() is None
    assert nc2.postcell() is None
    # nc2's own cells are gone, so there is nothing to search for
    assert list(nc2.precelllist()) == []
    assert list(nc2.postcelllist()) == []

    # nc1's cells are still alive, so these scan every NetCon and pysec_cell_equals
    # compares c1/c2 with the dead weakrefs of s3/s4. That must not crash or match nc2.
    assert list(nc1.precelllist()) == [nc1]
    assert list(nc1.postcelllist()) == [nc1]
