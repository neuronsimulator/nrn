"""A failed Python hook is the HOC error of the call that ran it, and of no later call.

The interface's hooks (neuron/_interface/_hooks.py) report a failure with
nrn_callback_failed, and core raises it when the hook returns (nrnpy_hooks.h).
A caller that called a hook directly left that failure behind, and the next
call of any hook failed with it.
"""

import pytest
from neuron import h


@pytest.fixture
def sec():
    if not h.name_declared("HookFailPnt"):  # first use in this process
        h(
            "begintemplate HookFailPnt\n"
            "public a\n"
            "proc init() { a = 3 }\n"
            "endtemplate HookFailPnt\n"
            'make_pointprocess("HookFailPnt")\n'
        )
    h("objref hook_fail_seg, hook_fail_obj\n")
    yield h.Section(name="hook_fail_rejected")
    h("objref hook_fail_seg, hook_fail_obj\n")  # they keep the section


def _hoc(code, sec):
    """Run HOC *code* with *sec* the default section: True if it succeeded."""
    sec.push()
    try:
        return bool(h(code))
    finally:
        h.pop_section()


def _valid_location_works(sec):
    """A valid location through a hook call that checks for a failure."""
    h.hook_fail_seg = sec(0.5)
    return _hoc("hook_fail_obj = new IClamp(hook_fail_seg)\n", sec)


def test_rejected_point_process_location(sec, capfd):
    assert _valid_location_works(sec)
    capfd.readouterr()
    # The location hook rejects a Vector, constructing and in loc().
    for code in (
        "hook_fail_obj = new HookFailPnt(new Vector(3))\n",
        "hook_fail_obj = new HookFailPnt(0.5)\nhook_fail_obj.loc(new Vector(3))\n",
    ):
        assert not _hoc(code, sec)
        assert "not a Python nrn.Segment" in capfd.readouterr().err
        assert _valid_location_works(sec)
        assert capfd.readouterr().err == ""
