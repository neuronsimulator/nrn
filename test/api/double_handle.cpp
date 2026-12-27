// NOTE: this assumes neuronapi.h is on your CPLUS_INCLUDE_PATH
// nrn_double_handle_new gives the caller a handle to a range variable's value to keep, as
// NEURON's Python seg._ref_v does: nrn_double_handle_ptr is NULL once the value's storage is
// gone, and nrn_double_handle_push hands the handle itself to a HOC call.
#include "neuronapi.h"
#include <array>
#include <cmath>
#include <cstddef>
#include <cstdio>
#include <fstream>
#include <iostream>
#include <string>

using std::cerr;
using std::endl;

extern "C" void modl_reg() {}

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
    nrn_hoc_call("pop_section()\n");  // HOC's pop: the C one checks the section
}

static double hoc_read(Section* sec, const char* expr) {
    hoc_in(sec, (std::string("hoc_ac_ = ") + expr + "\n").c_str());
    return *nrn_symbol_dataptr(nrn_symbol("hoc_ac_"));
}

static nrn_DoubleHandle* handle_of(const char* name, Section* sec, double x, int index = 0) {
    return nrn_double_handle_new(nrn_symbol(name), sec, x, index);
}

static double rangevar(const char* name, Section* sec, double x) {
    return nrn_rangevar_get(nrn_symbol(name), sec, x);
}

static void set_rangevar(const char* name, Section* sec, double x, double value) {
    nrn_rangevar_set(nrn_symbol(name), sec, x, value);
}

static void finitialize(double v) {
    nrn_double_push(v);
    nrn_function_call(nrn_symbol("finitialize"), 1);
    nrn_double_pop();
}

// Checks that a refused push left the stack as it was: the number put there first is on top.
static bool stack_untouched() {
    return nrn_stack_type() == STACK_IS_NUM && nrn_double_pop() == 7.0;
}

// Called from HOC: pushes a handle until the stack is full, then takes them all off again.
static nrn_DoubleHandle* full_handle = nullptr;
static int fill_pushed = 0;
static bool fill_popped_ok = true;
static void fill_stack() {
    double* address = nrn_double_handle_ptr(full_handle);
    while (nrn_double_handle_push(full_handle)) {
        ++fill_pushed;
    }
    for (int i = 0; i < fill_pushed; ++i) {
        fill_popped_ok &= nrn_double_ptr_pop() == address;
    }
    nrn_hoc_ret();
    nrn_double_push(0.0);
}

// handle_probe(i), called as an nseg change frees node i of freed_sec.
static Section* freed_sec = nullptr;
static Section* freed_child = nullptr;  // its 0 end is a node of freed_sec
static Section* other_sec = nullptr;    // a section whose nodes stay
static int probe_calls = 0;
static bool probe_null = true;
static bool probe_kept = true;
static std::array<nrn_DoubleHandle*, 5> kept{};  // taken before the change
static void probe() {
    if (freed_sec) {
        ++probe_calls;
        // From the last node to the first. The one being freed still has its voltage, which
        // goes after its mechanisms.
        int const freeing = static_cast<int>(*nrn_getarg(1));
        probe_kept &= freeing == 5 - probe_calls;
        for (int i = 0; i < 5; ++i) {
            probe_null &= !handle_of("v", freed_sec, (i + 0.5) / 5);
            double* const pv = nrn_double_handle_ptr(kept[i]);
            probe_kept &= i > freeing ? pv == nullptr : pv && *pv == -60.0 - i;
        }
        for (Section* sec: {freed_sec, freed_child, other_sec}) {
            for (double x: {0.0, 0.5, 1.0}) {
                probe_null &= !handle_of("v", sec, x) && !handle_of("vext", sec, x);
            }
        }
    }
    nrn_hoc_ret();
    nrn_double_push(0.0);
}

// init_probe(), called as an nseg change clones a node of init_sec.
static Section* init_sec = nullptr;
static Section* init_other = nullptr;
static int init_calls = 0;
static bool init_null = true;
static void init_probe() {
    if (init_sec) {
        ++init_calls;
        for (Section* sec: {init_sec, init_other}) {
            for (double x: {0.0, 0.1, 0.5, 0.9, 1.0}) {
                init_null &= !handle_of("v", sec, x) && !handle_of("vext", sec, x);
            }
        }
    }
    nrn_hoc_ret();
    nrn_double_push(0.0);
}

constexpr int FUN_BLTIN = 280;  // a C function HOC calls

int main(void) {
    static std::array<const char*, 4> argv = {"double_handle", "-nogui", "-nopython", nullptr};
    nrn_init(3, argv.data());
    bool ok = true;
    const size_t* changes = nrn_data_change_counter();

    // 1. A live handle reads and writes through ptr, and follows the value when storage moves.
    Section* soma = nrn_section_new("soma");
    nrn_nseg_set(soma, 3);
    nrn_mechanism_insert(soma, nrn_symbol("pas"));
    finitialize(-65);
    nrn_DoubleHandle* hv = handle_of("v", soma, 0.5);
    ok &= check(hv != nullptr, "1: new gives a handle");
    double* p = nrn_double_handle_ptr(hv);
    ok &= check(p != nullptr, "1: a live handle has an address");
    *p = -70.0;
    ok &= check(rangevar("v", soma, 0.5) == -70.0, "1: a write through ptr is what NEURON reads");
    ok &= check(hoc_read(soma, "v(0.5)") == -70.0, "1: HOC reads the write");
    set_rangevar("v", soma, 0.5, -61.0);
    ok &= check(*nrn_double_handle_ptr(hv) == -61.0, "1: a write by NEURON is what ptr reads");
    size_t const seen = *changes;
    finitialize(-65);
    ok &= check(*nrn_double_handle_ptr(hv) == -65.0, "1: finitialize is seen through ptr");
    ok &= check(nrn_double_handle_ptr(hv) == p && *changes == seen,
                "1: the counter has not moved, so the address has not");
    nrn_hoc_call("for i = 1, 10 { fadvance() }\n");
    ok &= check(nrn_double_handle_ptr(hv) == p && *changes == seen,
                "1: fadvance on an unchanged model moves nothing");
    ok &= check(*nrn_double_handle_ptr(hv) == rangevar("v", soma, 0.5),
                "1: ptr agrees with the value NEURON reads after fadvance");

    // The counter contract: after it moves, ask ptr again and it is the value NEURON has now.
    Section* other = nrn_section_new("other");
    nrn_mechanism_insert(other, nrn_symbol("hh"));
    ok &= check(*changes > seen, "1: inserting a mechanism moves the counter");
    finitialize(-65);
    set_rangevar("v", soma, 0.5, -43.0);
    ok &= check(*nrn_double_handle_ptr(hv) == -43.0 && rangevar("v", soma, 0.5) == -43.0,
                "1: after the counter moved, ptr is asked again and reads the value");
    nrn_double_handle_free(hv);

    // 2. A pointer held at a section's end is the node it was taken for, not the location.
    Section* a = nrn_section_new("a");
    Section* b = nrn_section_new("b");
    Section* c = nrn_section_new("c");
    nrn_section_connect(c, 0, a, 0.5);
    nrn_DoubleHandle* hc = handle_of("v", c, 0.0);
    nrn_section_connect(c, 0, b, 0.5);  // c(0) is now b(.5); the handle is still a(.5)
    set_rangevar("v", a, 0.5, -11.0);
    set_rangevar("v", b, 0.5, -22.0);
    ok &= check(*nrn_double_handle_ptr(hc) == -11.0, "2: after a reconnect, the handle is a(.5)");
    ok &= check(rangevar("v", c, 0.0) == -22.0, "2: c(0) is now b(.5)");
    // Vector.play with the handle itself drives a(.5), not b(.5).
    nrn_double_push(2);
    Object* vec = nrn_object_new(nrn_symbol("Vector"), 1);
    nrn_vector_data(vec)[0] = -20.0;
    nrn_vector_data(vec)[1] = -30.0;
    ok &= check(nrn_double_handle_push(hc), "2: push of a live handle");
    nrn_double_push(*nrn_symbol_dataptr(nrn_symbol("dt")));
    nrn_method_call(vec, nrn_method_symbol(vec, "play"), 2);
    nrn_object_unref(nrn_object_pop());  // play returns the vector
    finitialize(-65);
    nrn_hoc_call("fadvance()\n");
    ok &= check(rangevar("v", a, 0.5) == -30.0, "2: the played value is in a(.5)");
    ok &= check(rangevar("v", b, 0.5) == -65.0, "2: b(.5) was not played into");
    nrn_method_call(vec, nrn_method_symbol(vec, "play_remove"), 0);
    nrn_object_unref(vec);
    nrn_double_handle_free(hc);

    // 3. NULL once the storage dies, and push refuses a dead handle.
    // uninsert
    Section* s = nrn_section_new("s");
    nrn_nseg_set(s, 3);
    nrn_mechanism_insert(s, nrn_symbol("pas"));
    nrn_DoubleHandle* hg = handle_of("g_pas", s, 0.5);
    ok &= check(nrn_double_handle_ptr(hg) != nullptr, "3: g_pas is alive");
    set_rangevar("g_pas", s, 0.5, 0.001);
    ok &= check(*nrn_double_handle_ptr(hg) == 0.001, "3: g_pas reads back");
    hoc_in(s, "uninsert pas\n");
    ok &= check(nrn_double_handle_ptr(hg) == nullptr, "3: ptr is NULL after uninsert");
    nrn_double_push(7.0);
    ok &= check(!nrn_double_handle_push(hg), "3: push refuses a handle after uninsert");
    ok &= check(stack_untouched(), "3: a refused push leaves the stack as it was");
    // a reinserted channel is a new instance: the old handle stays dead
    nrn_mechanism_insert(s, nrn_symbol("pas"));
    ok &= check(nrn_double_handle_ptr(hg) == nullptr,
                "3: a reinserted mechanism is not the old one");
    nrn_double_handle_free(hg);

    // nseg 5 -> 1 -> 5 frees the nodes at x = .1 and keeps the middle one
    nrn_nseg_set(s, 5);
    nrn_DoubleHandle* h1 = handle_of("v", s, 0.1);
    nrn_DoubleHandle* h5 = handle_of("v", s, 0.5);
    nrn_nseg_set(s, 1);
    nrn_nseg_set(s, 5);
    ok &= check(nrn_double_handle_ptr(h1) == nullptr, "3: x=.1 is dead after nseg 5 -> 1 -> 5");
    ok &= check(nrn_double_handle_ptr(h5) != nullptr, "3: x=.5 is alive after nseg 5 -> 1 -> 5");
    set_rangevar("v", s, 0.5, -9.0);
    ok &= check(*nrn_double_handle_ptr(h5) == -9.0, "3: x=.5 reads what was written");
    nrn_double_push(7.0);
    ok &= check(!nrn_double_handle_push(h1), "3: push refuses the dead x=.1");
    ok &= check(stack_untouched(), "3: the stack is as it was");
    nrn_double_handle_free(h1);
    nrn_double_handle_free(h5);

    // keep_nseg_parm(0): an nseg change frees interior nodes and the x=1 end, not the root's 0 end
    nrn_hoc_call("keep_nseg_parm(0)\n");
    nrn_nseg_set(s, 3);
    nrn_DoubleHandle* hm = handle_of("v", s, 0.5);
    nrn_DoubleHandle* he = handle_of("v", s, 1.0);
    nrn_DoubleHandle* hr = handle_of("v", s, 0.0);
    nrn_nseg_set(s, 7);
    ok &= check(nrn_double_handle_ptr(hm) == nullptr,
                "3: interior is dead under keep_nseg_parm(0)");
    ok &= check(nrn_double_handle_ptr(he) == nullptr, "3: x=1 is dead under keep_nseg_parm(0)");
    ok &= check(nrn_double_handle_ptr(hr) != nullptr, "3: the root's 0 end is alive");
    nrn_hoc_call("keep_nseg_parm(1)\n");
    nrn_double_handle_free(hm);
    nrn_double_handle_free(he);
    nrn_double_handle_free(hr);

    // a deleted section
    Section* d = nrn_section_new("d");
    nrn_nseg_set(d, 3);
    nrn_DoubleHandle* hd = handle_of("v", d, 0.5);
    ok &= check(nrn_double_handle_ptr(hd) != nullptr, "3: alive before the section is deleted");
    hoc_in(d, "delete_section()\n");
    ok &= check(nrn_double_handle_ptr(hd) == nullptr, "3: ptr is NULL after delete_section");
    nrn_double_push(7.0);
    ok &= check(!nrn_double_handle_push(hd), "3: push refuses a handle after delete_section");
    ok &= check(stack_untouched(), "3: the stack is as it was after the deletion");
    nrn_double_handle_free(hd);

    // 4. NaN is a value, not a dead handle.
    nrn_mechanism_insert(s, nrn_symbol("pas"));
    nrn_DoubleHandle* hn = handle_of("g_pas", s, 0.5);
    *nrn_double_handle_ptr(hn) = std::nan("");
    double* pn = nrn_double_handle_ptr(hn);
    ok &= check(pn != nullptr && std::isnan(*pn),
                "4: NaN written through ptr reads back, non-NULL");
    ok &= check(std::isnan(rangevar("g_pas", s, 0.5)), "4: NEURON reads the NaN");
    ok &= check(nrn_double_handle_push(hn), "4: a handle holding NaN can be pushed");
    nrn_double_ptr_pop();
    hoc_in(s, "uninsert pas\n");
    ok &= check(nrn_double_handle_ptr(hn) == nullptr, "4: NULL after the mechanism is gone");
    nrn_double_handle_free(hn);

    // 5. NULL, with no HOC error and the stack as it was, when there is no such value.
    Symbol* sv = nrn_symbol("v");
    nrn_double_push(7.0);
    ok &= check(!nrn_double_handle_new(nullptr, s, 0.5, 0), "5: a NULL symbol");
    ok &= check(!handle_of("hoc_ac_", s, 0.5), "5: not a range variable");
    ok &= check(!nrn_double_handle_new(sv, nullptr, 0.5, 0), "5: a NULL section");
    for (const char* name: {"v", "diam"}) {
        for (double bad: {-0.1, 1.1, std::nan("")}) {
            ok &= check(!handle_of(name, s, bad), "5: x out of range");
        }
        ok &= check(!handle_of(name, s, 0.5, 1) && !handle_of(name, s, 0.5, -1),
                    "5: index out of range");
    }
    ok &= check(!handle_of("g_pas", s, 0.5), "5: a mechanism that is not inserted");
    ok &= check(!handle_of("i_membrane_", s, 0.5), "5: i_membrane_ without use_fast_imem");
    Section* del = nrn_section_new("del");
    nrn_section_ref(del);
    hoc_in(del, "delete_section()\n");
    ok &= check(!handle_of("v", del, 0.5) && !handle_of("diam", del, 0.5), "5: a deleted section");
    nrn_section_unref(del);
    ok &= check(stack_untouched(), "5: the stack is as it was");

    // 6. A diam handle leaves diameters that wait for the 3-d points alone, as _ref_diam does,
    // and reads them once they are derived. It works for a diam <= 0 too, where deriving would be
    // a HOC error.
    Section* m = nrn_section_new("m");
    nrn_nseg_set(m, 3);
    hoc_in(m, "{pt3dadd(0, 0, 0, 4) pt3dadd(50, 0, 0, 6) pt3dadd(100, 0, 0, 8)}\n");
    nrn_DoubleHandle* hdiam = handle_of("diam", m, 0.5);
    ok &= check(hdiam && *nrn_double_handle_ptr(hdiam) == 500.0, "6: diam is not derived yet");
    double const derived = rangevar("diam", m, 0.5);
    ok &= check(derived > 5.9 && derived < 6.1 && *nrn_double_handle_ptr(hdiam) == derived,
                "6: the handle reads the derived diam");
    nrn_double_handle_free(hdiam);
    set_rangevar("diam", m, 0.5, 0.0);
    hdiam = handle_of("diam", m, 0.5);
    ok &= check(hdiam && *nrn_double_handle_ptr(hdiam) == 0.0, "6: a diam of 0 has a handle");
    nrn_double_handle_free(hdiam);
    set_rangevar("diam", m, 0.5, 6.0);

    // A mechanism variable at the 0 end is the first segment's. Looking it up does not need the
    // tree, so a loop of sections does not matter.
    nrn_mechanism_insert(m, nrn_symbol("pas"));
    set_rangevar("g_pas", m, 0.1, 0.004);
    Section* loop = nrn_section_new("loop");
    nrn_section_connect(m, 0, loop, 0.5);
    nrn_section_connect(loop, 0, m, 0.5);
    nrn_DoubleHandle* hend = handle_of("g_pas", m, 0.0);
    ok &= check(hend && *nrn_double_handle_ptr(hend) == 0.004, "6: g_pas(0) is g_pas(0.1)");
    nrn_double_handle_free(hend);
    hoc_in(loop, "disconnect()\n");

    // 7. A pointer into storage NEURON does not track keeps its address, as _ref_ does in Python.
    // Extracellular vext lives with its node and cannot be uninserted.
    Section* x = nrn_section_new("x");
    nrn_nseg_set(x, 3);
    nrn_mechanism_insert(x, nrn_symbol("extracellular"));
    char err[256];
    nrn_DoubleHandle* hx = handle_of("vext", x, 0.5);
    double* px = nrn_double_handle_ptr(hx);
    ok &= check(hx != nullptr && px != nullptr, "7: a vext handle has an address");
    *px = 0.25;
    double vext_read = 0.0;
    ok &= check(nrn_rangevar_get_nothrow(
                    nrn_symbol("vext"), x, 0.5, 0, &vext_read, err, sizeof(err)) == 0 &&
                    vext_read == 0.25,
                "7: the write through the handle is vext");
    nrn_mechanism_insert(other, nrn_symbol("pas"));  // moves the counter
    finitialize(-65);
    ok &= check(nrn_double_handle_ptr(hx) == px,
                "7: an untracked handle keeps its address after the counter moved");
    *px = 0.5;  // finitialize reset vext to 0
    ok &= check(nrn_rangevar_get_nothrow(
                    nrn_symbol("vext"), x, 0.5, 0, &vext_read, err, sizeof(err)) == 0 &&
                    vext_read == 0.5,
                "7: and still writes vext");
    ok &= check(nrn_double_handle_push(hx), "7: an untracked handle can be pushed");
    ok &= check(nrn_double_ptr_pop() == px, "7: the pushed pointer is the address");
    nrn_double_handle_free(hx);
    // index picks the element.
    nrn_DoubleHandle* hx1 = handle_of("vext", x, 0.5, 1);
    ok &= check(nrn_double_handle_ptr(hx1) == px + 1, "7: vext[1] is the element after vext[0]");
    ok &= check(!handle_of("vext", x, 0.5, 2), "7: vext has two layers");
    nrn_double_handle_free(hx1);

    // 8. free never touches the model: after the storage is gone, and for NULL.
    nrn_DoubleHandle* gone_v = handle_of("v", s, 0.5);
    nrn_DoubleHandle* gone_g = nullptr;
    nrn_mechanism_insert(s, nrn_symbol("pas"));
    gone_g = handle_of("g_pas", s, 0.5);
    hoc_in(s, "delete_section()\n");
    ok &= check(nrn_double_handle_ptr(gone_v) == nullptr &&
                    nrn_double_handle_ptr(gone_g) == nullptr,
                "8: both are dead after the section is deleted");
    nrn_double_handle_free(gone_v);
    nrn_double_handle_free(gone_g);
    nrn_double_handle_free(nullptr);
    ok &= check(nrn_double_handle_ptr(nullptr) == nullptr, "8: ptr of NULL is NULL");
    nrn_double_push(7.0);
    ok &= check(!nrn_double_handle_push(nullptr) && stack_untouched(),
                "8: push of NULL is refused with the stack as it was");

    // 9. On a full stack push is refused without a HOC error. That error would reset the
    // interpreter and skip the rest of the file it is reading.
    full_handle = handle_of("v", soma, 0.5);
    nrn_register_function(fill_stack, "handle_fill_stack", FUN_BLTIN);
    const char* script = "double_handle_full_stack.hoc";
    std::ofstream(script) << "handle_fill_stack()\nafter_full_stack = 1\n";
    nrn_hoc_call("after_full_stack = 0\n{xopen(\"double_handle_full_stack.hoc\")}\n");
    std::remove(script);
    ok &= check(fill_pushed > 0, "9: the stack took some handles before it was full");
    ok &= check(fill_popped_ok, "9: the refused push left the last handle on top");
    ok &= check(hoc_read(soma, "after_full_stack") == 1.0, "9: HOC read the rest of the file");
    nrn_double_handle_free(full_handle);

    // 10. An nseg change frees the nodes one by one, and freeing a mechanism can run code (here a
    // template's unref procedure, in Python a finalizer). That code gets NULL for every node, and
    // the handles taken before die one by one with their nodes.
    nrn_register_function(probe, "handle_probe", FUN_BLTIN);
    nrn_register_function(init_probe, "init_probe", FUN_BLTIN);
    nrn_hoc_call(
        "proc free_probe() { handle_probe($1) }\n"  // a template can't see C functions
        "proc new_probe() { init_probe() }\n"
        "begintemplate FreeProbe\n"
        "public node\n"
        "external free_probe, new_probe\n"
        "node = 0\n"
        "proc init() { new_probe() }\n"
        "proc unref() { if ($1 == 0) { free_probe(node) } }\n"
        "endtemplate FreeProbe\n"
        "{make_mechanism(\"freeprobe\", \"FreeProbe\", \"node\")}\n");
    Section* cut = nrn_section_new("cut");
    nrn_nseg_set(cut, 5);
    nrn_mechanism_insert(cut, nrn_symbol("freeprobe"));
    Section* child = nrn_section_new("child");
    nrn_section_connect(child, 0, cut, 0.9);
    nrn_mechanism_insert(child, nrn_symbol("extracellular"));
    finitialize(-65);  // sets up the tree: child(0) is the node of cut(0.9)
    for (int i = 0; i < 5; ++i) {
        set_rangevar("node_freeprobe", cut, (i + 0.5) / 5, i);
        set_rangevar("v", cut, (i + 0.5) / 5, -60.0 - i);
        kept[i] = handle_of("v", cut, (i + 0.5) / 5);
        ok &= check(nrn_double_handle_ptr(kept[i]) != nullptr, "10: alive before the change");
    }
    nrn_hoc_call("{keep_nseg_parm(0)}\n");
    freed_sec = cut;
    freed_child = child;
    other_sec = soma;
    nrn_nseg_set(cut, 1);
    freed_sec = nullptr;
    nrn_hoc_call("{keep_nseg_parm(1)}\n");
    ok &= check(probe_calls == 5, "10: code ran as each node was freed");
    ok &= check(probe_null, "10: NULL for every node while nodes are freed");
    ok &= check(probe_kept, "10: a handle taken before dies with its node, not earlier");
    for (nrn_DoubleHandle* h: kept) {
        ok &= check(nrn_double_handle_ptr(h) == nullptr, "10: all are dead after the change");
        nrn_double_handle_free(h);
    }
    // Growing a section clones nodes, which runs the template's init.
    nrn_mechanism_insert(cut, nrn_symbol("freeprobe"));  // keep_nseg_parm(0) dropped it
    init_sec = cut;
    init_other = nrn_section_new("fresh");  // its tree is not set up yet
    nrn_mechanism_insert(init_other, nrn_symbol("extracellular"));
    nrn_nseg_set(cut, 3);
    init_sec = nullptr;
    ok &= check(init_calls == 2, "10: init ran for both cloned nodes");
    ok &= check(init_null, "10: NULL for every node while nodes are allocated");
    nrn_nseg_set(cut, 1);

    // Once the change is done, child(0) is the new node of cut.
    nrn_DoubleHandle* hchild = handle_of("v", child, 0.0);
    set_rangevar("v", cut, 0.5, -33.0);
    ok &= check(hchild && *nrn_double_handle_ptr(hchild) == -33.0, "10: after it, a handle again");
    nrn_double_handle_free(hchild);

    return ok ? 0 : 1;
}
