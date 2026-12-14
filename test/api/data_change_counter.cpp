// NOTE: this assumes neuronapi.h is on your CPLUS_INCLUDE_PATH
// nrn_data_change_counter: the count goes up whenever range-variable storage
// can move or be freed (instances made or removed, the storage sorted, an
// optional field switched on) or a section's end can be another node (connect,
// disconnect), and only then. While it reads the same, a
// pointer to a value taken before stays valid: writing values, finitialize and
// fadvance on an unchanged model leave it as it is.
#include "neuronapi.h"
#include <array>
#include <cstddef>
#include <iostream>
#include <string>

using std::cerr;
using std::endl;

extern "C" void modl_reg() {}

static bool check(bool cond, const char* msg) {
    if (!cond) {
        cerr << "FAIL: " << msg << endl;
    }
    return cond;
}

static void hoc_in(Section* sec, const char* cmd) {
    nrn_section_push(sec);
    nrn_hoc_call(cmd);
    nrn_section_pop();
}

static double hoc_read(Section* sec, const char* expr) {
    hoc_in(sec, (std::string("hoc_ac_ = ") + expr + "\n").c_str());
    return *nrn_symbol_dataptr(nrn_symbol("hoc_ac_"));
}

// The address of a range variable's value, through the HOC stack.
static double* value_ptr(Symbol* sym, Section* sec, double x) {
    nrn_rangevar_push(sym, sec, x);
    return nrn_double_ptr_pop();
}

int main(void) {
    static std::array<const char*, 4> argv = {"data_change_counter",
                                              "-nogui",
                                              "-nopython",
                                              nullptr};
    nrn_init(3, argv.data());

    bool ok = true;
    const size_t* changes = nrn_data_change_counter();
    ok &= check(changes != nullptr, "an address");
    ok &= check(nrn_data_change_counter() == changes, "the address stays the same");

    Section* soma = nrn_section_new("soma");
    nrn_nseg_set(soma, 3);
    nrn_mechanism_insert(soma, nrn_symbol("hh"));
    Section* dend = nrn_section_new("dend");
    nrn_nseg_set(dend, 5);
    nrn_mechanism_insert(dend, nrn_symbol("pas"));
    nrn_hoc_call("objref cv\ncv = new CVode()\nfinitialize(-65)\n");

    // Writing values and running the same model move nothing.
    Symbol* gnabar = nrn_symbol("gnabar_hh");
    double* p = value_ptr(gnabar, soma, 0.5);
    size_t const seen = *changes;
    nrn_rangevar_set(gnabar, soma, 0.5, 0.25);
    nrn_hoc_call("finitialize(-65)\nfor i = 1, 10 { fadvance() }\n");
    hoc_in(soma, "gnabar_hh = 0.375\n");
    ok &= check(*changes == seen, "writes, finitialize and fadvance are not counted");
    ok &= check(*p == 0.375 && *p == hoc_read(soma, "gnabar_hh(0.5)"),
                "a pointer taken before still reads the value");

    // Each of these can move or free storage.
    size_t n = *changes;
    nrn_mechanism_insert(dend, nrn_symbol("hh"));
    ok &= check(*changes > n, "insert counts");
    n = *changes;
    hoc_in(dend, "uninsert hh\n");
    ok &= check(*changes > n, "uninsert counts");
    n = *changes;
    nrn_section_push(soma);
    nrn_double_push(0.5);
    Object* stim = nrn_object_new(nrn_symbol("IClamp"), 1);
    nrn_section_pop();
    ok &= check(*changes > n, "making a point process counts");
    n = *changes;
    nrn_object_unref(stim);
    ok &= check(*changes > n, "freeing a point process counts");
    n = *changes;
    nrn_nseg_set(soma, 5);
    ok &= check(*changes > n, "an nseg change counts");
    n = *changes;
    nrn_hoc_call("cv.use_fast_imem(1)\n");
    ok &= check(*changes > n, "switching fast_imem on counts");
    n = *changes;
    nrn_section_push(dend);
    nrn_hoc_call("delete_section()\n");
    nrn_hoc_call("pop_section()\n");  // HOC's pop: the C one checks the section
    ok &= check(*changes > n, "deleting a section counts");

    // Connecting can make a section's end another node: c(0) is a(1), then b(1).
    Symbol* v = nrn_symbol("v");
    Section* a = nrn_section_new("a");
    Section* b = nrn_section_new("b");
    Section* c = nrn_section_new("c");
    nrn_section_connect(c, 0, a, 1);
    nrn_rangevar_set(v, a, 1.0, 11.0);
    nrn_rangevar_set(v, b, 1.0, 22.0);
    ok &= check(*value_ptr(v, c, 0.0) == 11.0, "c(0) is a(1)");
    n = *changes;
    nrn_section_connect(c, 0, b, 1);  // no storage moves
    ok &= check(*changes > n, "connecting a connected section again counts");
    double* end = value_ptr(v, c, 0.0);
    ok &= check(*end == 22.0 && *end == hoc_read(c, "v(0)"), "c(0) taken again is b(1)");
    n = *changes;
    hoc_in(c, "disconnect()\n");
    ok &= check(*changes > n, "disconnect counts");

    // A pointer taken again reads what HOC reads.
    nrn_hoc_call("finitialize(-65)\n");
    double* q = value_ptr(gnabar, soma, 0.5);
    nrn_rangevar_set(gnabar, soma, 0.5, 0.125);
    ok &= check(*q == 0.125 && *q == hoc_read(soma, "gnabar_hh(0.5)"),
                "a pointer taken after the changes reads the value");

    return ok ? 0 : 1;
}
