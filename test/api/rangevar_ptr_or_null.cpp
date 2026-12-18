// NOTE: this assumes neuronapi.h is on your CPLUS_INCLUDE_PATH
// nrn_rangevar_ptr_or_null: the address HOC's &sec.var(x) gives for a value
// nrn_data_change_counter covers, and NULL for everything else.
#include "neuronapi.h"
#include <array>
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
    static std::array<const char*, 4> argv = {"rangevar_ptr_or_null",
                                              "-nogui",
                                              "-nopython",
                                              nullptr};
    nrn_init(3, argv.data());

    bool ok = true;
    Section* soma = nrn_section_new("soma");
    nrn_nseg_set(soma, 5);
    nrn_mechanism_insert(soma, nrn_symbol("hh"));
    nrn_mechanism_insert(soma, nrn_symbol("extracellular"));
    Section* dend = nrn_section_new("dend");
    nrn_hoc_call("finitialize(-65)\n");

    Symbol* gnabar = nrn_symbol("gnabar_hh");
    Symbol* v = nrn_symbol("v");
    double* p = nrn_rangevar_ptr_or_null(gnabar, soma, 0.5);
    ok &= check(p && p == value_ptr(gnabar, soma, 0.5), "gnabar_hh: HOC's address");
    ok &= check(nrn_rangevar_ptr_or_null(v, soma, 0.3) == value_ptr(v, soma, 0.3),
                "v: HOC's address");
    *p = 0.25;
    ok &= check(hoc_read(soma, "gnabar_hh(0.5)") == 0.25, "a write through it is the value");
    double* pv = nrn_rangevar_ptr_or_null(v, soma, 0.3);
    *pv = -61.5;
    ok &= check(hoc_read(soma, "v(0.3)") == -61.5, "a write to v through it is the value");

    // NULL for what the count doesn't cover or there is no value for.
    ok &= check(nrn_rangevar_ptr_or_null(nrn_symbol("diam"), soma, 0.5) == nullptr, "diam: NULL");
    ok &= check(nrn_rangevar_ptr_or_null(nrn_symbol("i_membrane_"), soma, 0.5) == nullptr,
                "i_membrane_: NULL");
    ok &= check(nrn_rangevar_ptr_or_null(nrn_symbol("e_extracellular"), soma, 0.5) == nullptr,
                "extracellular: NULL");
    ok &= check(nrn_rangevar_ptr_or_null(v, soma, 0.0) == nullptr &&
                    nrn_rangevar_ptr_or_null(v, soma, 1.0) == nullptr,
                "the ends: NULL");
    ok &= check(nrn_rangevar_ptr_or_null(nrn_symbol("g_pas"), soma, 0.5) == nullptr,
                "a mechanism not inserted: NULL");
    ok &= check(nrn_rangevar_ptr_or_null(nrn_symbol("hoc_ac_"), soma, 0.5) == nullptr,
                "not a range variable: NULL");
    ok &= check(nrn_rangevar_ptr_or_null(nullptr, soma, 0.5) == nullptr &&
                    nrn_rangevar_ptr_or_null(v, nullptr, 0.5) == nullptr,
                "a null symbol or section: NULL");
    nrn_section_push(dend);
    nrn_hoc_call("delete_section()\n");
    nrn_hoc_call("pop_section()\n");  // HOC's pop: the C one checks the section
    ok &= check(nrn_rangevar_ptr_or_null(v, dend, 0.5) == nullptr, "a deleted section: NULL");
    return ok ? 0 : 1;
}
