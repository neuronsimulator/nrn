"""The variables and functions a Windows DLL exports, read from its export table.

ctypes' in_dll and attribute lookup ask GetProcAddress for the exported name.
MSVC exports a C++ global or function only under its decorated name
(?nrn_main_launch@@3HA for int nrn_main_launch), and nrniv.dll exports every
one, so on Windows api.in_dll and api._bind look the name up here.
"""

import ctypes
import struct

# The export directory's entry in the optional header, by its magic (PE32,
# PE32+). The 4 bytes before it count the entries.
_EXPORT_ENTRY = {0x10B: 96, 0x20B: 112}


def exports(base):
    """{name: RVA} of the named exports of the PE image mapped at address *base*.

    The loader has mapped every section at its RVA from *base*, so neither the
    section table nor the file is needed. A forwarder (its RVA is inside the
    export directory, where the text "OTHER.name" is) is another DLL's export
    and is left out.
    """

    def unpack(fmt, rva):
        return struct.unpack(fmt, ctypes.string_at(base + rva, struct.calcsize(fmt)))

    if ctypes.string_at(base, 2) != b"MZ":
        raise ValueError("not a PE image: no MZ header")
    (header,) = unpack("<I", 0x3C)
    (magic,) = unpack("<H", header + 24)
    if ctypes.string_at(base + header, 4) != b"PE\0\0" or magic not in _EXPORT_ENTRY:
        raise ValueError("not a PE32 or PE32+ image")
    entry = header + 24 + _EXPORT_ENTRY[magic]
    (entries,) = unpack("<I", entry - 4)
    directory, size = unpack("<II", entry) if entries else (0, 0)
    if not size:
        return {}
    n_functions, n_names, functions, names, ordinals = unpack("<5I", directory + 20)
    targets = unpack(f"<{n_functions}I", functions)
    return {
        ctypes.string_at(base + name).decode("latin-1"): targets[index]
        for name, index in zip(
            unpack(f"<{n_names}I", names), unpack(f"<{n_names}H", ordinals)
        )
        if not directory <= targets[index] < directory + size
    }


def variables(base):
    """{name: RVA} of the variables the image at *base* exports, by their Linux names.

    That is the name in_dll takes on Linux and macOS. An undecorated export
    (extern "C", or a MinGW build) keeps its name. In MSVC's decoration a 3
    after the @@ that ends the scope is a variable at namespace scope; it gets
    its Itanium name: ?x@@3HA is x, ?methods@python@neuron@@3U...A is
    _ZN6neuron6python7methodsE. A function (Y) or class member (0, 1, 2) is
    left out.
    """
    table = {}
    for name, rva in exports(base).items():
        if name.startswith("?"):
            scope, end, kind = name[1:].partition("@@")
            if not (end and kind.startswith("3")):
                continue
            parts = scope.split("@")[::-1]
            nested = "".join(f"{len(part)}{part}" for part in parts)
            name = parts[0] if len(parts) == 1 else f"_ZN{nested}E"
        table[name] = rva
    return table


# The C++ functions myneuron binds by their Linux (Itanium) name, and the name
# the MSVC build of nrniv.dll exports them under (x64). A decorated name has
# the return type in it, which the Itanium name lacks, so there is no formula.
# tests/unit/test_portable_names.py checks each against nrniv.dll's exports.
MSVC_FUNCTIONS = {
    "_Z15hoc_temp_objptrP6Object": "?hoc_temp_objptr@@YAPEAPEAUObject@@PEAU1@@Z",
    "_Z19lvappendsec_and_refPvP7Section": "?lvappendsec_and_ref@@YAXPEAXPEAUSection@@@Z",
    "_Z13vector_resizePvi": "?vector_resize@@YAXPEAXH@Z",
    "_Z10vector_vecPv": "?vector_vec@@YAPEANPEAX@Z",
    "_Z15vector_capacityPv": "?vector_capacity@@YAHPEAX@Z",
    "_Z14hoc_valid_stmtPKcP6Object": "?hoc_valid_stmt@@YA_NPEBDPEAUObject@@@Z",
    "_Z17ivoc_alias_lookupPKcP6Object": (
        "?ivoc_alias_lookup@@YAPEAUSymbol@@PEBDPEAUObject@@@Z"
    ),
    "_Z15hoc_unref_deferv": "?hoc_unref_defer@@YAXXZ",
    "_Z16can_change_morphP7Section": "?can_change_morph@@YAHPEAUSection@@@Z",
}


def functions(base):
    """{Linux name: RVA} of the MSVC_FUNCTIONS the image at *base* exports. A
    MinGW build (the Windows installer's) exports them by their Linux names."""
    table = exports(base)
    return {
        name: table[exported]
        for name, msvc in MSVC_FUNCTIONS.items()
        for exported in (msvc, name)
        if exported in table
    }
