// NOTE: this assumes neuronapi.h is on your CPLUS_INCLUDE_PATH
// nrn_rangevar_ptr_or_null: the address HOC's &sec.var(x) gives for a value
// nrn_data_change_counter covers, and NULL for everything else.
#include "neuronapi.h"
#include <algorithm>
#include <array>
#include <iostream>
#include <limits>
#include <string>
#include <vector>

using std::cerr;
using std::endl;

// ptrtest.mod and ppptrtest.mod, compiled into this executable.
extern "C" void _ptrtest_reg();
extern "C" void _ppptrtest_reg();
extern "C" void modl_reg() {
    _ptrtest_reg();
    _ppptrtest_reg();
}

// make_mechanism registers a mechanism for the rest of the process, and LeakSanitizer reports
// that registration (common_register in hocmech.cpp) as leaked at exit. Only an ASan build reads
// this hook.
extern "C" const char* __lsan_default_suppressions() {
    return "leak:make_mechanism\n";
}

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

// What the freeprobe instances of grown_sec see as an nseg change allocates its
// nodes: an instance's init procedure runs as its node is allocated.
static Section* grown_sec;
static Section* other_sec;  // a section whose nodes stay
static int grown;           // the nodes allocated so far
static bool grown_null = true;

// ptr_or_null_grow(), called as a node of grown_sec is allocated.
static void grow_probe() {
    if (grown_sec) {
        ++grown;
        Symbol* v = nrn_symbol("v");
        grown_null &= nrn_rangevar_ptr_or_null(v, other_sec, 0.5) == nullptr;
        for (int i = 0; i < 5; ++i) {
            grown_null &= nrn_rangevar_ptr_or_null(v, grown_sec, (i + 0.5) / 5) == nullptr;
        }
    }
    nrn_hoc_ret();
    nrn_double_push(0.0);
}

// What the freeprobe instances in freed_sec see as an nseg change frees its
// nodes: an instance's unref procedure runs as its node is freed.
static Section* freed_sec;
static int freed_nseg;
static std::vector<int> freed;  // the nodes freed so far
static int asked_unfreed;       // asks for a node not freed yet
static bool unfreed_read = true;
static bool all_null = true;

// ptr_or_null_probe(i), called as node i is freed.
static void probe() {
    if (freed_sec) {
        freed.push_back(static_cast<int>(*nrn_getarg(1)));
        Symbol* v = nrn_symbol("v");
        all_null &= nrn_rangevar_ptr_or_null(v, other_sec, 0.5) == nullptr;
        for (int i = 0; i < freed_nseg; ++i) {
            double const x = (i + 0.5) / freed_nseg;
            all_null &= nrn_rangevar_ptr_or_null(v, freed_sec, x) == nullptr;
            if (std::find(freed.begin(), freed.end(), i) == freed.end()) {
                ++asked_unfreed;
                unfreed_read &= nrn_rangevar_get_or_nan(v, freed_sec, x) == -60.0 - i;
            }
        }
    }
    nrn_hoc_ret();
    nrn_double_push(0.0);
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
    nrn_mechanism_insert(soma, nrn_symbol("ptrtest"));
    ok &= check(nrn_rangevar_ptr_or_null(nrn_symbol("out_ptrtest"), soma, 0.5) != nullptr,
                "ptrtest's plain variable: an address");
    ok &= check(nrn_rangevar_ptr_or_null(nrn_symbol("src_ptrtest"), soma, 0.5) == nullptr,
                "a POINTER: NULL");
    ok &= check(nrn_symbol_is_array(nrn_symbol("arr_ptrtest")) &&
                    nrn_rangevar_ptr_or_null(nrn_symbol("arr_ptrtest"), soma, 0.5) == nullptr,
                "an array: NULL");
    for (double x: {std::numeric_limits<double>::quiet_NaN(), -0.5, 1.5}) {
        ok &= check(nrn_rangevar_ptr_or_null(v, soma, x) == nullptr, "NaN or outside 0-1: NULL");
    }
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
    nrn_section_ref(dend);  // without a reference, deletion frees the Section
    nrn_section_push(dend);
    nrn_hoc_call("delete_section()\n");
    nrn_hoc_call("pop_section()\n");  // HOC's pop: the C one checks the section
    ok &= check(nrn_rangevar_ptr_or_null(v, dend, 0.5) == nullptr, "a deleted section: NULL");
    nrn_section_unref(dend);

    // With keep_nseg_parm(0) an nseg change frees the nodes one by one, and
    // freeing an instance can run code (here a template's unref procedure, in
    // Python a finalizer). That code gets NULL for every node of the section,
    // also for the nodes not freed yet, and of every other section.
    // Allocating an instance runs code too (the template's init), with the same
    // NULL.
    constexpr int fun_bltin = 280;  // a C function HOC calls
    nrn_register_function(probe, "ptr_or_null_probe", fun_bltin);
    nrn_register_function(grow_probe, "ptr_or_null_grow", fun_bltin);
    nrn_hoc_call(
        "proc free_probe() { ptr_or_null_probe($1) }\n"  // a template can't see C functions
        "proc grow_probe() { ptr_or_null_grow() }\n"
        "begintemplate FreeProbe\n"
        "public node\n"
        "external free_probe, grow_probe\n"
        "node = 0\n"
        "proc init() { grow_probe() }\n"
        "proc unref() { if ($1 == 0) { free_probe(node) } }\n"
        "endtemplate FreeProbe\n"
        "{make_mechanism(\"freeprobe\", \"FreeProbe\", \"node\")}\n");
    Section* cut = nrn_section_new("cut");
    nrn_mechanism_insert(cut, nrn_symbol("freeprobe"));
    other_sec = soma;
    grown_sec = cut;
    nrn_nseg_set(cut, 5);
    grown_sec = nullptr;
    ok &= check(grown == 4, "code ran as each new node was allocated");
    ok &= check(grown_null, "while an nseg change allocates nodes: NULL for each of them and soma");
    for (int i = 0; i < 5; ++i) {
        nrn_rangevar_set(nrn_symbol("node_freeprobe"), cut, (i + 0.5) / 5, i);
        nrn_rangevar_set(v, cut, (i + 0.5) / 5, -60.0 - i);
    }
    Symbol* node = nrn_symbol("node_freeprobe");
    ok &= check(nrn_rangevar_get_or_nan(node, cut, 0.5) == 2.0 &&
                    nrn_rangevar_ptr_or_null(node, cut, 0.5) == nullptr,
                "a value in an object: NULL");
    nrn_hoc_call("{keep_nseg_parm(0)}\n");
    freed_sec = cut;
    freed_nseg = 5;
    nrn_nseg_set(cut, 1);
    freed_sec = nullptr;
    nrn_hoc_call("{keep_nseg_parm(1)}\n");
    ok &= check(freed.size() == 5 && asked_unfreed > 0 && unfreed_read,
                "code ran as each node was freed and read the nodes not freed yet");
    ok &= check(all_null, "while an nseg change frees nodes: NULL for each of them and soma");
    ok &= check(nrn_rangevar_ptr_or_null(v, cut, 0.5) == value_ptr(v, cut, 0.5),
                "after the nseg change: HOC's address");
    return ok ? 0 : 1;
}
