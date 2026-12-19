// NOTE: this assumes neuronapi.h is on your CPLUS_INCLUDE_PATH
// nrn_vector_change_counter: each Vector's count goes up when its size changes
// or its data may have moved, and only then. Writing elements leaves it as it
// is, and so does changing another Vector.
#include "neuronapi.h"
#include <array>
#include <cstddef>
#include <iostream>

using std::cerr;
using std::endl;

extern "C" void modl_reg() {}

static bool check(bool cond, const char* msg) {
    if (!cond) {
        cerr << "FAIL: " << msg << endl;
    }
    return cond;
}

static Object* vector_named(const char* name) {
    return nrn_symbol_object_get(nrn_symbol(name));
}

int main(void) {
    static std::array<const char*, 4> argv = {"vector_change_counter",
                                              "-nogui",
                                              "-nopython",
                                              nullptr};
    nrn_init(3, argv.data());

    bool ok = true;
    nrn_hoc_call(
        "objref v1, v2, v3\n"
        "v1 = new Vector(5)\n"
        "v2 = new Vector(4)\n"
        "v2.fill(2)\n");
    Object* v1 = vector_named("v1");
    Object* v2 = vector_named("v2");
    const size_t* c1 = nrn_vector_change_counter(v1);
    const size_t* c2 = nrn_vector_change_counter(v2);
    ok &= check(c1 != nullptr && c2 != nullptr && c1 != c2, "one count per Vector");
    ok &= check(nrn_vector_change_counter(v1) == c1, "the address stays the same");

    size_t n = *c1;
    size_t other = *c2;
    nrn_hoc_call("v1.x[0] = 1.5\nv1.fill(3.25)\n");
    ok &= check(*c1 == n, "writing elements is not counted");

    nrn_hoc_call("v1.resize(12)\n");
    ok &= check(*c1 - n == 1, "resize counts once");
    n = *c1;
    nrn_hoc_call("v1.append(4.5)\n");
    ok &= check(*c1 - n == 1, "appending a number counts once");
    n = *c1;
    nrn_hoc_call("v1.append(v2)\n");
    ok &= check(*c1 - n == 2, "appending a Vector: buffer_size, then the insert");
    ok &= check(*c2 == other, "changing v1 leaves v2's count");
    n = *c1;
    nrn_hoc_call("v1.insrt(2, 9)\n");
    ok &= check(*c1 > n, "insrt counts");
    n = *c1;
    nrn_hoc_call("v1.remove(0, 2)\n");
    ok &= check(*c1 > n, "remove counts");
    n = *c1;
    nrn_hoc_call("v1.buffer_size(256)\n");
    ok &= check(*c1 - n == 1, "buffer_size counts once");
    n = *c1;
    nrn_hoc_call("v1.clear()\n");
    ok &= check(*c1 - n == 1, "clear counts once");

    // resample and psth swap new storage into the Vector.
    nrn_hoc_call("v3 = new Vector(8)\nv3.indgen()\n");
    n = *c1;
    nrn_hoc_call("v1.resample(v3, 0.5)\n");
    ok &= check(*c1 > n, "resample counts");
    nrn_hoc_call("v3.resize(10)\nv3.fill(1)\n");
    n = *c1;
    nrn_hoc_call("v1.psth(v3, 1, 1, 2)\n");
    ok &= check(*c1 > n, "psth counts");

    // Recording appends one value per step.
    nrn_hoc_call(
        "create soma\n"
        "access soma\n"
        "objref vrec, spk, ns, nc, nil\n"
        "vrec = new Vector()\n"
        "vrec.record(&soma.v(0.5))\n"
        "ns = new NetStim()\n"
        "ns.start = 0.05\n"
        "ns.number = 2\n"
        "ns.interval = 0.05\n"
        "spk = new Vector()\n"
        "nc = new NetCon(ns, nil)\n"
        "nc.record(spk)\n"
        "finitialize(-65)\n");
    const size_t* crec = nrn_vector_change_counter(vector_named("vrec"));
    const size_t* cspk = nrn_vector_change_counter(vector_named("spk"));
    n = *crec;
    size_t nspk = *cspk;
    other = *c2;
    nrn_hoc_call("for i = 0, 10 { fadvance() }\n");
    ok &= check(*crec > n, "Vector.record counts");
    ok &= check(*cspk > nspk, "NetCon.record counts");
    ok &= check(*c2 == other, "a run leaves a Vector it does not record");
    return ok ? 0 : 1;
}
