"""Shape.nearest_seg() and selected_seg(), which need a window (InterViews and a display).

A Python hook makes their segment. They crashed where it failed, and where nothing
had used Python yet to install it.
"""

import os
import shutil
import subprocess
import sys

import pytest

HOC = """create soma
access soma
objref shape
shape = new Shape()
print shape.nearest_seg(0, 0)
quit()
"""

PYTHON = """
from neuron import h
from neuron._interface.sections import Section

soma = h.Section(name="soma")
shape = h.Shape()
print(shape.nearest_seg(0, 0))


def fail(self, x):
    raise ValueError(x)


call, Section.__call__ = Section.__call__, fail
for method, args in (shape.nearest_seg, (0, 0)), (shape.selected_seg, ()):
    try:
        method(*args)
    except RuntimeError:
        print("error")
Section.__call__ = call
print(shape.selected_seg())
"""


def run(command):
    env = dict(os.environ)
    # macOS does not pass the sanitizer preload on to child processes (as in
    # test_gui_quit.py and test_basic.py's test_errorcode).
    if "NRN_SANITIZER_PRELOAD_VAR" in os.environ:
        env[os.environ["NRN_SANITIZER_PRELOAD_VAR"]] = os.environ[
            "NRN_SANITIZER_PRELOAD_VAL"
        ]
    result = subprocess.run(
        command, env=env, input="", capture_output=True, text=True, timeout=120
    )
    if any(no_segment in result.stdout for no_segment in ("NULLobject", "None")):
        pytest.skip("no window")
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def test_before_anything_uses_python(tmp_path):
    program = tmp_path / "shape.hoc"
    program.write_text(HOC)
    nrniv = shutil.which("nrniv")
    assert "PythonObject" in run([nrniv, "-notatty", "-nobanner", str(program)])


def test_failing_hook():
    python = os.environ.get("NRN_PYTHON_EXECUTABLE", sys.executable)
    lines = run([python, "-c", PYTHON]).split()
    assert lines == ["soma(0)", "error", "error", "soma(0)"]
