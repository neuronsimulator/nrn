# BBSaveState writes each cell's name. A Python cell is a PythonObject made
# anew for each request, with the next free index, so save_test_bin sized a
# cell's buffer with one name and wrote another: PythonObject[99] counted,
# PythonObject[100] written, and the write overflowed the buffer (an assert).
# Runs in a subprocess: the PythonObject indices depend on the process history,
# and the failure aborts the process.
import subprocess
import sys

import pytest

SCRIPT = r"""
import os
import shutil
import sys
from neuron import h

pc = h.ParallelContext()
h("objref po_probe, po_hold")
h("strdef po_name")
# While a PythonObject lives, each new one takes the next index.
h("po_hold = new PythonObject()")
h("begintemplate BBSSHocCell\npublic soma\ncreate soma\nendtemplate BBSSHocCell")


def next_index():  # of a PythonObject made and freed
    h("po_probe = new PythonObject()")
    h('{sprint(po_name, "%s", po_probe)}')
    h("objref po_probe")
    return int(h.po_name.split("[")[1].rstrip("]"))


def advance_to(index):  # the next PythonObject gets index
    i = next_index()
    assert i < index, (i, index)
    h("for i=1,%d { po_probe = new PythonObject() }" % (index - 1 - i))
    h("objref po_probe")


class Cell:
    def __init__(self, gid):
        self.soma = h.Section(name="soma", cell=self)
        self.dend = h.Section(name="dend", cell=self)
        self.dend.connect(self.soma(1))
        self.soma.insert("hh")
        pc.set_gid2node(gid, pc.id())
        pc.cell(gid, h.NetCon(self.soma(0.5)._ref_v, None, sec=self.soma))


cells = [Cell(gid) for gid in range(3)]
hoc = h.BBSSHocCell()  # a HOC cell too, as in test_hoc_po.py
hoc.soma.insert("hh")
pc.set_gid2node(3, pc.id())
pc.cell(3, h.NetCon(hoc.soma(0.5)._ref_v, None, sec=hoc.soma))
pc.set_maxstep(10)


def state():
    return [h.t] + [c.soma(0.5).v for c in cells + [hoc]]


def run(tstop):
    h.finitialize(-65)
    pc.psolve(tstop)
    return state()


def restored(restore):
    h.finitialize(-70)
    restore()
    return state()


os.mkdir("binbufout")
advance_to(20)
start = next_index() + 1
run(1)
h.BBSaveState().save_test_bin()
span = next_index() - start  # PythonObjects made by one save
assert 0 < span < 70, span

# The indices of the next save's PythonObjects pass 99 half way through.
advance_to(100 - span // 2)
expect = run(1)
h.BBSaveState().save_test_bin()
if sys.platform != "win32":  # restore_test_bin opens its files in text mode
    shutil.copytree("binbufout", "binbufin")
    assert restored(h.BBSaveState().restore_test_bin) == expect

run(1)
h.BBSaveState().save("allcell-bbss.dat")
got = restored(lambda: h.BBSaveState().restore("allcell-bbss.dat"))
assert max(abs(a - b) for a, b in zip(got, expect)) < 1e-10, (got, expect)
with open("allcell-bbss.dat") as f:
    lines = f.read().split("\n")
assert lines.count("PythonObject") == len(cells)
assert "BBSSHocCell[0]" in lines

h.BBSaveState().save_test()
with open("bbss_out/tmp.0.0") as f:
    assert "PythonObject" in f.read().split("\n")
print("saved and restored")
"""


def test_bbss_pycell_name(tmp_path):
    r = subprocess.run(
        [sys.executable, "-c", SCRIPT], cwd=tmp_path, capture_output=True, text=True
    )
    if sys.platform == "darwin" and "Interceptors are not working" in r.stderr:
        pytest.skip("the sanitizer does not reach a macOS Python subprocess")
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.split("\n")[-2] == "saved and restored", r.stdout


if __name__ == "__main__":
    import pathlib
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        test_bbss_pycell_name(pathlib.Path(d))
