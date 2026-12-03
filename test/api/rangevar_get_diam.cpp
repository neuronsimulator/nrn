// NOTE: this assumes neuronapi.h is on your CPLUS_INCLUDE_PATH
// nrn_rangevar_get reads diam as HOC's sec.diam(x) does. When the geometry
// comes from 3-d points, NEURON derives the segment diameters from them
// lazily: pt3dadd, pt3dchange and an nseg change only mark the section, and
// the next area recompute writes the diameters. A diam read must run that
// recompute first, or it returns the stale value (500 µm, the default, right
// after pt3dadd).
#include <array>
#include <cmath>
#include <iostream>
#include "neuronapi.h"

using std::cerr;
using std::endl;

extern "C" void modl_reg(){/* No modl_reg */};

static bool close_to(double got, double want, const char* msg) {
    if (std::fabs(got - want) > 1e-9) {
        cerr << "FAIL: " << msg << " — got " << got << ", want " << want << endl;
        return false;
    }
    return true;
}

static void hoc_in(Section* sec, const char* cmd) {
    nrn_section_push(sec);
    nrn_hoc_call(cmd);
    nrn_section_pop();
}

// A section with nseg segments and the 3-d points that `points` adds.
static Section* tapered(const char* name, const char* points, int nseg) {
    Section* sec = nrn_section_new(name);
    nrn_nseg_set(sec, nseg);
    hoc_in(sec, points);
    return sec;
}

int main(void) {
    static std::array<const char*, 4> argv = {"rangevar_get_diam", "-nogui", "-nopython", nullptr};
    nrn_init(3, argv.data());
    Symbol* diam = nrn_symbol("diam");
    bool ok = true;

    // Read right after pt3dadd, before anything else recomputes the diameters.
    Section* a = tapered("a", "{ pt3dclear() pt3dadd(0, 0, 0, 10) pt3dadd(100, 0, 0, 20) }\n", 1);
    ok &= close_to(nrn_rangevar_get(diam, a, 0.5), 15.0, "diam after pt3dadd");

    // A changed point.
    hoc_in(a, "{ pt3dchange(1, 100, 0, 0, 40) }\n");
    ok &= close_to(nrn_rangevar_get(diam, a, 0.5), 25.0, "diam after pt3dchange");

    // An nseg change: each segment's diam is the points' mean diameter over it.
    nrn_nseg_set(a, 5);
    const std::array<double, 5> want = {13.0, 19.0, 25.0, 31.0, 37.0};
    for (int i = 0; i < 5; ++i) {
        ok &= close_to(nrn_rangevar_get(diam, a, (i + 0.5) / 5), want[i], "diam after nseg 5");
    }

    // The same bits as HOC's sec.diam(x), each read first on its own section.
    const char* points = "{ pt3dclear() pt3dadd(0, 0, 0, 10) pt3dadd(100, 0, 0, 40) }\n";
    Section* b = tapered("b", points, 5);
    Section* b_hoc = tapered("b_hoc", points, 5);
    double* hoc_ac = nrn_symbol_dataptr(nrn_symbol("hoc_ac_"));
    for (int i = 0; i < 5; ++i) {
        double x = (i + 0.5) / 5;
        double got = nrn_rangevar_get(diam, b, x);
        *hoc_ac = x;
        hoc_in(b_hoc, "hoc_ac_ = diam(hoc_ac_)\n");
        if (got != *hoc_ac) {
            cerr << "FAIL: x = " << x << ": nrn_rangevar_get " << got << ", HOC " << *hoc_ac
                 << endl;
            ok = false;
        }
    }

    // Without 3-d points a written diam reads back unchanged.
    Section* c = nrn_section_new("c");
    nrn_rangevar_set(diam, c, 0.5, 7.0);
    ok &= close_to(nrn_rangevar_get(diam, c, 0.5), 7.0, "diam set without 3-d points");

    // A diam of 0 is set to 1e-6 by the recompute, as in HOC, but without HOC's
    // error: the read returns instead of throwing.
    nrn_rangevar_set(diam, c, 0.5, 0.0);
    ok &= close_to(nrn_rangevar_get(diam, c, 0.5), 1e-6, "diam 0 read as 1e-6");

    return ok ? 0 : 1;
}
