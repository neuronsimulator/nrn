"""The core's CoreNEURON hooks: neuron.coreneuron's enable, file_mode, nrncore_arg.

pc.psolve asks libnrniv's nrncore_is_enabled() whether to run CoreNEURON, and
nrncore_psolve() for its argument string. Both go through function pointers
that NEURON's Python module sets (nrnpy_hoc.cpp); while they are NULL,
coreneuron.enable = True is silently ignored and NEURON simulates the model
itself. As NEURON's, the hooks read the "neuron.coreneuron" module only if it
has been imported, and print a Python error instead of raising it (if
enable raises, pc.psolve simulates nothing and returns -1). A pointer someone
else set is left alone.
"""

import ctypes
import sys
import traceback

_MODULE = "neuron.coreneuron"


def _opt_value(option):
    """int(neuron.coreneuron.<option>); 0 without the module, -1 on error."""
    module = sys.modules.get(_MODULE)
    if module is None:
        return 0
    try:
        return int(getattr(module, option))
    except BaseException:
        traceback.print_exc()
        return -1


def _nrncore_arg(tstop):
    """strdup() of neuron.coreneuron.nrncore_arg(tstop); NULL if empty or on error.

    The core frees the string, so it comes from the allocator libnrniv uses.
    """
    from .nrnref import _get_libc

    module = sys.modules.get(_MODULE)
    if module is None:
        return None
    try:
        arg = module.nrncore_arg(tstop)
        if not isinstance(arg, str) or not arg.isascii():
            raise TypeError(
                "neuron.coreneuron.nrncore_arg() must return an ascii string"
            )
    except BaseException:
        traceback.print_exc()
        return None
    if not arg:
        return None
    # approach A-63: libc's strdup, because the core frees the string with free(),
    # so the allocator must match. The raw slot writes in register() are what a
    # hook registry (A-63) would replace.
    return _get_libc().strdup(arg.encode("ascii"))


def register(libnrniv):
    from .api import _CFUNCTYPE_KEEPALIVE, in_dll

    int_hook = ctypes.CFUNCTYPE(ctypes.c_int)
    hooks = (
        ("nrnpy_nrncore_enable_value_p_", int_hook, lambda: _opt_value("enable")),
        ("nrnpy_nrncore_file_mode_value_p_", int_hook, lambda: _opt_value("file_mode")),
        (
            "nrnpy_nrncore_arg_p_",
            ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_double),
            _nrncore_arg,
        ),
    )
    try:
        slots = [in_dll(ctypes.c_void_p, libnrniv, sym) for sym, _, _ in hooks]
    except ValueError:
        return  # a core built without dlfcn support has no CoreNEURON launcher
    for slot, (_, ctype, fn) in zip(slots, hooks):
        if not slot.value:
            cb = ctype(fn)
            # Keep the callbacks alive for as long as the core can call them.
            _CFUNCTYPE_KEEPALIVE.append(cb)
            slot.value = ctypes.cast(cb, ctypes.c_void_p).value
