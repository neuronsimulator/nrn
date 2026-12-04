// NOTE: this assumes neuronapi.h is on your CPLUS_INCLUDE_PATH
// nrn_rangevar_set_all writes a scalar range variable in every segment of a
// section, as sec.name = value does in Python, and reports errors instead of
// raising them.
#include <array>
#include <cstring>
#include <iostream>
#include "neuronapi.h"

using std::cerr;
using std::endl;

extern "C" void modl_reg() {}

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
                "no section");
    ok &= check(nrn_rangevar_set_all(nrn_symbol("soma"), dend, 1.0, err, sizeof(err)) != 0 &&
                    std::strstr(err, "not a range variable") != nullptr,
                "not a range variable");
    ok &= check(all_equal(g, dend, 5, 0.0003), "failed calls wrote nothing");

    // diam: as sec.diam = value, area follows.
    Symbol* diam = nrn_symbol("diam");
    ok &= check(nrn_rangevar_set_all(diam, dend, 2.5, err, sizeof(err)) == 0 &&
                    all_equal(diam, dend, 5, 2.5),
                "diam");
    return ok ? 0 : 1;
}
