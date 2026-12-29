// NOTE: this assumes neuronapi.h is on your CPLUS_INCLUDE_PATH
// nrn_rangevar_set_all writes a scalar range variable in every segment of a
// section, as sec.name = value does in Python, and reports errors instead of
// raising them. On error it writes nothing.
#include <algorithm>
#include <array>
#include <cmath>
#include <cstring>
#include <iostream>
#include <string>
#include "neuronapi.h"
#include "cabcode.h"
#include "ocnotify.h"
#include "section.h"

using std::cerr;
using std::endl;

extern "C" void _ptrtest_reg();
extern "C" void modl_reg() {
    _ptrtest_reg();
}

constexpr double pi = 3.14159265358979323846;

static bool check(bool cond, const char* msg) {
    if (!cond) {
        cerr << "FAIL: " << msg << endl;
    }
    return cond;
}

static bool all_equal(Symbol* sym, Section* sec, int nseg, double value) {
    for (int i = 0; i < nseg; ++i) {
        if (nrn_rangevar_get(sym, sec, (i + 0.5) / nseg) != value) {
            return false;
        }
    }
    return true;
}

static double range_get(const char* name, Section* sec, double x, int index) {
    double value = std::nan("");
    char err[256]{};
    nrn_rangevar_get_nothrow(nrn_symbol(name), sec, x, index, &value, err, sizeof(err));
    return value;
}

// area(x) of HOC, which first recomputes the geometry if it is out of date.
static double hoc_area(Section* sec, double x) {
    nrn_section_push(sec);
    nrn_double_push(x);
    nrn_function_call(nrn_symbol("area"), 1);
    double const value = nrn_double_pop();
    nrn_section_pop();
    return value;
}

// Sets v in a section when the watched value is freed, as Python code run by a
// destructor (a NetCon's recorded callable) can during an nseg change.
struct SetVWhenFreed: Observer {
    Section* sec{};
    int rc{-1};
    char err[256]{};
    void update(Observable*) override {
        rc = nrn_rangevar_set_all(nrn_symbol("v"), sec, 5.0, err, sizeof(err));
    }
};

int main(void) {
    static std::array<const char*, 4> argv = {"rangevar_set_all", "-nogui", "-nopython", nullptr};
    nrn_init(3, argv.data());

    bool ok = true;
    char err[256]{};
    Section* soma = nrn_section_new("soma");
    Section* dend = nrn_section_new("dend");
    nrn_section_connect(dend, 0.0, soma, 1.0);
    nrn_nseg_set(dend, 5);
    Symbol* v = nrn_symbol("v");
    Symbol* g = nrn_symbol("g_pas");
    Symbol* gnabar = nrn_symbol("gnabar_hh");

    // Every segment of a mechanism's variable.
    nrn_mechanism_insert(dend, nrn_symbol("pas"));
    ok &= check(nrn_rangevar_set_all(g, dend, 0.0003, err, sizeof(err)) == 0, "set g_pas");
    ok &= check(all_equal(g, dend, 5, 0.0003), "every segment has the value");

    // v: every segment and both end nodes; dend's 0 end is soma's 1 end.
    ok &= check(nrn_rangevar_set_all(v, dend, -12.5, err, sizeof(err)) == 0, "set v");
    ok &= check(all_equal(v, dend, 5, -12.5), "every segment's v");
    ok &= check(nrn_rangevar_get(v, dend, 0.0) == -12.5 && nrn_rangevar_get(v, dend, 1.0) == -12.5,
                "both end nodes");
    ok &= check(nrn_rangevar_get(v, soma, 1.0) == -12.5, "the parent's node at the joint");
    ok &= check(nrn_rangevar_get(v, soma, 0.5) != -12.5, "soma's own segment is untouched");

    // Errors, and nothing written.
    ok &= check(nrn_rangevar_set_all(gnabar, dend, 0.2, err, sizeof(err)) != 0 &&
                    std::strstr(err, "not inserted") != nullptr,
                "uninserted mechanism is reported");
    ok &= check(nrn_rangevar_set_all(nrn_symbol("i_membrane_"), dend, 1.0, err, sizeof(err)) != 0,
                "i_membrane_ is refused");
    ok &= check(nrn_rangevar_set_all(g, nullptr, 1.0, err, sizeof(err)) != 0 &&
                    std::strstr(err, "deleted") != nullptr,
                "null section");
    ok &= check(nrn_rangevar_set_all(nullptr, dend, 1.0, err, sizeof(err)) != 0 &&
                    std::strstr(err, "not a range variable") != nullptr,
                "null symbol");
    ok &= check(nrn_rangevar_set_all(nrn_symbol("finitialize"), dend, 1.0, err, sizeof(err)) != 0 &&
                    std::strstr(err, "not a range variable") != nullptr,
                "not a range variable");
    ok &= check(all_equal(g, dend, 5, 0.0003), "failed calls wrote nothing");

    // An array range variable is refused, and no element is written.
    Section* ext = nrn_section_new("ext");
    nrn_nseg_set(ext, 3);
    nrn_mechanism_insert(ext, nrn_symbol("extracellular"));
    for (const char* name: {"xg", "vext"}) {
        double const before0 = range_get(name, ext, 0.5, 0);
        double const before1 = range_get(name, ext, 0.5, 1);
        std::string const expected = std::string(name) + ": missing index";
        ok &= check(nrn_rangevar_set_all(nrn_symbol(name), ext, 7.0, err, sizeof(err)) != 0 &&
                        expected == err,
                    "an array range variable is refused");
        ok &= check(before0 != 7.0 && before1 != 7.0, "the array does not already hold 7");
        for (int i = 0; i < 3; ++i) {
            double const x = (i + 0.5) / 3;
            ok &= check(range_get(name, ext, x, 0) == before0 &&
                            range_get(name, ext, x, 1) == before1,
                        "no array element was written");
        }
    }

    // A deleted section that the caller still holds a reference to.
    Section* gone = nrn_section_new("gone");
    nrn_section_ref(gone);
    nrn_section_push(gone);
    nrn_hoc_call("{delete_section()}\n");
    nrn_section_pop();
    ok &= check(!nrn_section_is_active(gone), "gone is deleted");
    for (Symbol* sym: {v, g, nrn_symbol("diam")}) {
        ok &= check(nrn_rangevar_set_all(sym, gone, 1.0, err, sizeof(err)) != 0 &&
                        std::strcmp(err, "section was deleted") == 0,
                    "a deleted section is reported");
    }
    nrn_section_unref(gone);

    // Without a buffer, or with one of length 0, only the status is returned.
    Symbol* not_range = nrn_symbol("finitialize");
    ok &= check(nrn_rangevar_set_all(not_range, dend, 1.0, nullptr, 0) != 0, "NULL buffer");
    ok &= check(nrn_rangevar_set_all(not_range, dend, 1.0, nullptr, sizeof(err)) != 0,
                "NULL buffer with a length");
    ok &= check(nrn_rangevar_set_all(g, dend, 0.0003, nullptr, 0) == 0,
                "success with a NULL buffer");
    ok &= check(nrn_rangevar_set_all(g, dend, 0.0003, nullptr, sizeof(err)) == 0,
                "success with a NULL buffer with a length");
    std::array<char, 32> buf;
    auto const untouched_from = [&buf](std::size_t n) {
        return std::all_of(buf.begin() + n, buf.end(), [](char c) { return c == '#'; });
    };
    buf.fill('#');
    ok &= check(nrn_rangevar_set_all(not_range, dend, 1.0, buf.data(), 0) != 0 && untouched_from(0),
                "a buffer of length 0 is not written on failure");
    ok &= check(nrn_rangevar_set_all(g, dend, 0.0003, buf.data(), 0) == 0 && untouched_from(0),
                "a buffer of length 0 is not written on success");

    // A message that does not fit is cut, terminated, and stays in the length.
    ok &= check(nrn_rangevar_set_all(not_range, dend, 1.0, buf.data(), 8) != 0 &&
                    std::memcmp(buf.data(), "not a r", 8) == 0 && untouched_from(8),
                "a message cut to 8 bytes");
    buf.fill('#');
    ok &= check(nrn_rangevar_set_all(not_range, dend, 1.0, buf.data(), 1) != 0 && buf[0] == '\0' &&
                    untouched_from(1),
                "a message cut to the terminator");

    // diam: as sec.diam = value, area follows.
    Symbol* diam = nrn_symbol("diam");
    double const L = 100.0;  // the default length
    // Computes the area with the old diam, so that it is current before the write.
    ok &= check(std::abs(hoc_area(dend, 0.5) - pi * 500.0 * L / 5) < 1e-6, "area before");
    ok &= check(nrn_rangevar_set_all(diam, dend, 2.5, err, sizeof(err)) == 0 &&
                    all_equal(diam, dend, 5, 2.5),
                "diam");
    for (int i = 0; i < 5; ++i) {
        ok &= check(std::abs(hoc_area(dend, (i + 0.5) / 5) - pi * 2.5 * L / 5) < 1e-9,
                    "area follows diam");
    }

    // With 3-d points, their diameters and the area follow too.
    Section* rod = nrn_section_new("rod");
    nrn_nseg_set(rod, 2);
    nrn_section_push(rod);
    nrn_hoc_call("{pt3dadd(0, 0, 0, 10) pt3dadd(50, 0, 0, 15) pt3dadd(100, 0, 0, 20)}\n");
    nrn_section_pop();
    // Computes the geometry from the tapered points, so that it is current.
    ok &= check(std::abs(hoc_area(rod, 0.25) - pi * 4.0 * 50.0) > 1.0, "area of the taper");
    ok &= check(rod->npt3d == 3 && rod->pt3d[0].d == 10.f && rod->pt3d[2].d == 20.f,
                "tapered 3-d points");
    ok &= check(nrn_rangevar_set_all(diam, rod, 4.0, err, sizeof(err)) == 0,
                "diam with 3-d points");
    for (int i = 0; i < rod->npt3d; ++i) {
        ok &= check(rod->pt3d[i].d == 4.f, "every 3-d point has the diam");
    }
    for (double x: {0.25, 0.75}) {
        ok &= check(std::abs(hoc_area(rod, x) - pi * 4.0 * 50.0) < 1e-9,
                    "area follows diam with 3-d points");
        ok &= check(nrn_rangevar_get(diam, rod, x) == 4.0, "diam read back from 3-d points");
    }

    // As HOC's sec.diam = value, the geometry is not updated before the write,
    // so a diam of 0 can be written and then repaired.
    ok &= check(nrn_rangevar_set_all(diam, dend, 0.0, err, sizeof(err)) == 0, "diam 0, as in HOC");
    ok &= check(nrn_rangevar_set_all(diam, dend, 3.0, err, sizeof(err)) == 0 &&
                    all_equal(diam, dend, 5, 3.0),
                "a positive diam after a diam of 0");

    // With pt3dconst set, HOC's sec.diam = value writes nothing: refused.
    nrn_hoc_call("pt3dconst(1)\n");
    ok &= check(nrn_rangevar_set_all(diam, dend, 4.0, err, sizeof(err)) != 0 &&
                    std::strstr(err, "pt3dconst") != nullptr,
                "diam with pt3dconst set is refused");
    nrn_hoc_call("pt3dconst(0)\n");
    ok &= check(all_equal(diam, dend, 5, 3.0), "with pt3dconst set, no diam was written");

    // A POINTER set in some segments only: refused before anything is written,
    // also through the POINTERs that are set.
    Section* a = nrn_section_new("a");
    Section* s = nrn_section_new("s");
    nrn_nseg_set(a, 3);
    nrn_nseg_set(s, 3);
    nrn_mechanism_insert(a, nrn_symbol("ptrtest"));
    Symbol* src = nrn_symbol("src_ptrtest");
    auto wire = [&](double x) {
        nrn_rangevar_push(v, s, x);
        return nrn_setpointer_pop(src, a, x, err, sizeof(err)) == 0;
    };
    ok &= check(wire(1.0 / 6.0) && wire(0.5), "wire two of three POINTERs");
    nrn_rangevar_set(v, s, 1.0 / 6.0, -61.0);
    nrn_rangevar_set(v, s, 0.5, -62.0);
    ok &= check(nrn_rangevar_set_all(src, a, 7.0, err, sizeof(err)) != 0 &&
                    std::strstr(err, "POINTER is not set") != nullptr,
                "a POINTER that is not set is reported");
    ok &= check(nrn_rangevar_get(v, s, 1.0 / 6.0) == -61.0 && nrn_rangevar_get(v, s, 0.5) == -62.0,
                "nothing is written through the POINTERs that are set");
    ok &= check(wire(5.0 / 6.0) && nrn_rangevar_set_all(src, a, 7.0, err, sizeof(err)) == 0 &&
                    all_equal(v, s, 3, 7.0),
                "with every POINTER set, each target is written");

    // v at a child's 0 end is its parent's node. While the parent's nseg change
    // frees that node, code run by a destructor must not write it.
    static SetVWhenFreed freed0;
    Section* p0 = nrn_section_new("p0");
    Section* c0 = nrn_section_new("c0");
    nrn_nseg_set(p0, 3);
    nrn_section_connect(c0, 0.0, p0, 1.0);
    nrn_rangevar_get(v, c0, 0.0);  // sets up the topology
    freed0.sec = c0;
    // keep_nseg_parm(0) frees the nodes from the 1 end, so the node at 1/6 goes last.
    neuron::container::notify_when_handle_dies(node_ptr(p0, 1.0 / 6.0, nullptr)->v_handle(),
                                               &freed0);
    nrn_hoc_call("keep_nseg_parm(0)\n");
    nrn_nseg_set(p0, 1);
    nrn_hoc_call("keep_nseg_parm(1)\n");
    ok &= check(freed0.rc != 0 && std::strstr(freed0.err, "being changed") != nullptr,
                "keep_nseg_parm(0): v is refused while the parent's end node is freed");
    ok &= check(nrn_rangevar_set_all(v, c0, -7.0, err, sizeof(err)) == 0 &&
                    nrn_rangevar_get(v, p0, 1.0) == -7.0,
                "after the change, v reaches the parent's new node");

    static SetVWhenFreed freed1;
    Section* p1 = nrn_section_new("p1");
    Section* c1 = nrn_section_new("c1");
    nrn_nseg_set(p1, 3);
    nrn_section_connect(c1, 0.0, p1, 5.0 / 6.0);
    nrn_rangevar_get(v, c1, 0.0);
    freed1.sec = c1;
    // keep_nseg_parm(1), 3 segments to 1: the middle node stays, and the node at
    // 5/6 is freed before the one at 1/6.
    neuron::container::notify_when_handle_dies(node_ptr(p1, 1.0 / 6.0, nullptr)->v_handle(),
                                               &freed1);
    nrn_nseg_set(p1, 1);
    ok &= check(freed1.rc != 0 && std::strstr(freed1.err, "being changed") != nullptr,
                "keep_nseg_parm(1): v is refused while the parent's node is freed");
    ok &= check(nrn_rangevar_set_all(v, c1, -8.0, err, sizeof(err)) == 0 &&
                    nrn_rangevar_get(v, p1, 0.5) == -8.0,
                "after the change, v reaches the parent's new node");
    return ok ? 0 : 1;
}
