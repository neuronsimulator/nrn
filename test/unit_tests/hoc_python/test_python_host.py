"""NEURON in a program that started Python and calls nrn_init() itself, without -nopython.

nrnpython() and PythonObject are then the launcher's (nrnpy_launch.cpp), as under
nrniv, but Python is running already. They deadlocked, or called a null pointer.
"""

import os
import subprocess
import sys

import pytest
from neuron._interface import api

HOST = """
import ctypes
import sys

ctypes.CDLL(sys.argv[1], ctypes.RTLD_GLOBAL)  # modl_reg, which a program has
nrn = ctypes.PyDLL(sys.argv[2])
argv = (ctypes.c_char_p * 3)(b"NEURON", b"-nogui", None)
assert nrn.nrn_init(2, argv) == 0
before = sys.path[0], sys.executable, sys.argv[:]


def hoc(code):
    assert nrn.nrn_hoc_call(code.encode()) == 0, code


x = 0
exec(sys.argv[3])
assert x == 3, x
assert before == (sys.path[0], sys.executable, sys.argv)
"""


@pytest.mark.skipif(
    sys.platform != "linux", reason="loads libnrniv itself, as on Linux"
)
@pytest.mark.parametrize(
    "first_use",
    (
        """hoc('{nrnpython("x = 3")}')""",
        """hoc("objref p"); hoc("p = new PythonObject()"); hoc("p.x = p.abs(-3)")""",
        """from neuron import h; h('{nrnpython("x = 3")}')""",
    ),
)
def test_first_use_of_python(first_use):
    python = os.environ.get("NRN_PYTHON_EXECUTABLE", sys.executable)
    libraries = api.libmodlreg._name, api.libnrniv._name
    result = subprocess.run(
        [python, "-c", HOST, *map(str, libraries), first_use],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
