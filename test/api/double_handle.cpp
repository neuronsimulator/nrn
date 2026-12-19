// NOTE: this assumes neuronapi.h is on your CPLUS_INCLUDE_PATH
// nrn_double_handle_pop keeps the pointer a push left on the stack as a handle the caller owns,
// as NEURON's Python seg._ref_v does: nrn_double_handle_ptr is NULL once the value's storage is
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

// A handle to a range variable's value, taken as a caller would: push, then pop.
static nrn_DoubleHandle* handle_of(const char* name, Section* sec, double x) {
    nrn_rangevar_push(nrn_symbol(name), sec, x);
    return nrn_double_handle_pop();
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
    ok &= check(hv != nullptr, "1: pop gives a handle");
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
    ok &= check(rangevar("v", c, 0.0) == -22.0, "2: a new push at c(0) is b(.5)");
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

    // 5. A point process variable: the handle follows the IClamp when it moves, and dies with it.
    nrn_hoc_call(
        "objref ic\n"
        "create pp\n"
        "pp ic = new IClamp(0.5)\n");
    Object* ic = nrn_symbol_object_get(nrn_symbol("ic"));
    nrn_property_push(ic, "amp");
    nrn_DoubleHandle* hamp = nrn_double_handle_pop();
    ok &= check(hamp != nullptr && nrn_double_handle_ptr(hamp) != nullptr, "5: handle to ic.amp");
    nrn_hoc_call("pp ic.loc(0.1)\n");
    *nrn_double_handle_ptr(hamp) = 3.0;
    ok &= check(nrn_property_get(ic, "amp") == 3.0, "5: the write after loc is ic.amp");
    nrn_hoc_call("objref nilobj\nic = nilobj\n");
    ok &= check(nrn_double_handle_ptr(hamp) == nullptr, "5: NULL once the IClamp is freed");
    nrn_double_push(7.0);
    ok &= check(!nrn_double_handle_push(hamp), "5: push refuses the freed IClamp's handle");
    ok &= check(stack_untouched(), "5: the stack is as it was");
    nrn_double_handle_free(hamp);

    // 6. pop takes only a pointer to a double, and leaves anything else where it was.
    nrn_double_push(1.0);
    ok &= check(nrn_double_handle_pop() == nullptr, "6: a number is not a pointer");
    ok &= check(nrn_stack_type() == STACK_IS_NUM && nrn_double_pop() == 1.0,
                "6: the number is still on the stack");
    nrn_double_push(1);
    Object* tmp = nrn_object_new(nrn_symbol("Vector"), 1);
    nrn_object_push(tmp);
    ok &= check(nrn_double_handle_pop() == nullptr, "6: an object is not a pointer");
    ok &= check(nrn_object_pop() == tmp, "6: the object is still on the stack");
    nrn_object_unref(tmp);
    nrn_object_unref(tmp);

    // 7. A pointer into storage NEURON does not track keeps its address, as _ref_ does in Python.
    // Extracellular vext lives with its node and cannot be uninserted.
    Section* x = nrn_section_new("x");
    nrn_nseg_set(x, 3);
    nrn_mechanism_insert(x, nrn_symbol("extracellular"));
    char err[256];
    ok &= check(nrn_rangevar_push_nothrow(nrn_symbol("vext"), x, 0.5, 0, err, sizeof(err)) == 0,
                "7: push of vext[0]");
    nrn_DoubleHandle* hx = nrn_double_handle_pop();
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
    // A HOC variable is untracked too.
    nrn_hoc_call("handle_target = 5\n");
    double* target = nrn_symbol_dataptr(nrn_symbol("handle_target"));
    nrn_double_ptr_push(target);
    nrn_DoubleHandle* ht = nrn_double_handle_pop();
    ok &= check(ht != nullptr && nrn_double_handle_ptr(ht) == target,
                "7: a HOC variable's handle is its address");
    *nrn_double_handle_ptr(ht) = 6.0;
    ok &= check(hoc_read(soma, "handle_target") == 6.0, "7: HOC reads the write");
    nrn_double_handle_free(ht);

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

    return ok ? 0 : 1;
}
