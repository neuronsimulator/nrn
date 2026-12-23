// NOTE: this assumes neuronapi.h is on your CPLUS_INCLUDE_PATH
// nrn_section_change_counter counts section deletions and nseg changes.
#include "neuronapi.h"
#include <array>
#include <cstring>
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

static Section* section_named(const char* name) {
    std::array<Section*, 8> secs{};
    int n = nrn_sectionlist_to_array(nrn_allsec(), secs.data(), secs.size());
    for (int i = 0; i < n && i < static_cast<int>(secs.size()); ++i) {
        if (std::strcmp(nrn_secname(secs[i]), name) == 0) {
            return secs[i];
        }
    }
    return nullptr;
}

int main(void) {
    static std::array<const char*, 4> argv = {"section_change_counter",
                                              "-nogui",
                                              "-nopython",
                                              nullptr};
    nrn_init(3, argv.data());

    bool ok = true;
    const size_t* changes = nrn_section_change_counter();
    ok &= check(changes != nullptr, "an address");
    size_t count = *changes;

    nrn_hoc_call("create a, b\n");
    Section* api_sec = nrn_section_new("c");
    ok &= check(*changes == count, "making sections is not counted");
    nrn_hoc_call(
        "connect b(0), a(1)\n"
        "a { pt3dadd(0, 0, 0, 1) pt3dadd(10, 0, 0, 1) }\n"
        "finitialize(-65)\n");
    ok &= check(*changes == count, "connect, pt3dadd and finitialize are not counted");

    nrn_hoc_call("a.nseg = 5\n");
    // Twice: as the change starts, and once the new nodes are set up.
    ok &= check(*changes - count == 2, "an nseg change counts twice");
    count = *changes;
    nrn_hoc_call("a.nseg = 5\n");
    ok &= check(*changes == count, "the same nseg is not counted");
    nrn_nseg_set(api_sec, 4);
    ok &= check(*changes - count == 2, "nrn_nseg_set counts");
    count = *changes;
    nrn_hoc_call("forall nseg = 3\n");
    ok &= check(*changes - count == 6, "each section whose nseg changes counts");
    count = *changes;

    Section* b = section_named("b");
    ok &= check(b != nullptr, "b is found");
    nrn_section_ref(b);
    ok &= check(nrn_section_is_active(b), "b is active");
    nrn_hoc_call("b delete_section()\n");
    ok &= check(*changes - count == 1, "a deletion counts once");
    ok &= check(!nrn_section_is_active(b), "b is gone");
    nrn_section_unref(b);

    ok &= check(nrn_section_change_counter() == changes, "the address stays the same");
    return ok ? 0 : 1;
}
