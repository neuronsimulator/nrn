// NOTE: this assumes neuronapi.h is on your CPLUS_INCLUDE_PATH
// A C API client (for example a Python or MATLAB interface) creates sections owned by its own
// objects, the way NEURON's Python module does (nrnpy_newsection): the name
// and cell come from the client's hooks, and the section is found through
// _pysec and section_owner(). The hooks here are plain C functions.
#include <array>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iostream>
#include "neuronapi.h"

using std::cerr;
using std::endl;

extern "C" void modl_reg() {}

// What the bin queue does with an event earlier than its current bin: a restore
// sets it for the time it runs (bbsavestate.cpp), and must put it back.
class TQItem;
extern void (*nrn_binq_enqueue_error_handler)(double, TQItem*);

static bool check(bool cond, const char* msg) {
    if (!cond) {
        cerr << "FAIL: " << msg << endl;
    }
    return cond;
}

// Stands in for the interface's Section object. The hooks reach it from the
// Section* with nrn_section_owner_get, including while it is being created.
struct Owner {
    const char* name;            // nullptr: unnamed
    Object* cell;                // nullptr: no cell
    bool new_cell_each = false;  // the cell hook makes a new object each call, as Python's does
};

static Owner owner_a{"cellA.soma", nullptr};
static int name_calls;
static int foreign_owner_calls;  // a hook saw an owner that is not an Owner of ours
static char name_buffer[64];

static Owner* owner_of(Section* sec) {
    auto* owner = static_cast<Owner*>(nrn_section_owner_get(sec));
    return owner;
}

// Called only for owned sections, including while one is being created and when
// it is released; must not return NULL, and must return the same name each time.
static char* section_name(Section* sec) {
    ++name_calls;
    Owner* owner = owner_of(sec);
    if (!owner) {
        ++foreign_owner_calls;
        std::snprintf(name_buffer, sizeof(name_buffer), "__nrnsec_0x%zx", (std::size_t) sec);
    } else if (owner->name) {
        std::snprintf(name_buffer, sizeof(name_buffer), "%s", owner->name);
    } else {
        // Unnamed: core recognises this form and keeps it out of the _pysec lookup.
        std::snprintf(name_buffer, sizeof(name_buffer), "__nrnsec_0x%zx", (std::size_t) sec);
    }
    return name_buffer;
}

// Called for every section; returns a new reference for an owned one with a cell.
static Object* section_cell(Section* sec) {
    Owner* owner = owner_of(sec);
    if (owner && owner->new_cell_each) {
        // The new object's one reference. TmpCell counts the ones not yet freed.
        return nrn_object_new(nrn_symbol("TmpCell"), 0);
    }
    if (!owner || !owner->cell) {
        return nullptr;
    }
    nrn_object_ref(owner->cell);
    return owner->cell;
}

static int cell_equals_calls;
static int section_cell_equals(Section* sec, Object* obj) {
    ++cell_equals_calls;
    Owner* owner = owner_of(sec);
    if (owner && owner->new_cell_each) {
        // Each TmpCell the hook makes stands for the same cell.
        return obj && std::strcmp(nrn_class_name(obj), "TmpCell") == 0;
    }
    return owner && owner->cell && owner->cell == obj;
}

static char other[] = "other.soma";
static char* other_name(Section*) {
    return other;
}

static double call_double(const char* func, bool& ok) {
    char err[256]{};
    ok &= check(nrn_function_call_nothrow(nrn_symbol(func), 0, err, sizeof(err)) == 0, func);
    return nrn_double_pop();
}

static double hoc_value(const char* name) {
    return *nrn_symbol_dataptr(nrn_symbol(name));
}

// As Python's delete_section(sec=sec): push, delete_section, then HOC's
// pop_section, which (unlike nrn_section_pop) accepts a deleted section.
static void delete_section(Section* sec) {
    nrn_section_push(sec);
    nrn_function_call(nrn_symbol("delete_section"), 0);
    nrn_double_pop();
    nrn_function_call(nrn_symbol("pop_section"), 0);
    nrn_double_pop();
}

// Sections from nrn_section_new, which have a symbol that delete_section frees,
// and owned sections, which have none: made together, the owned ones deleted by
// HOC and then released, or only released.
static void section_cycle() {
    Section* plain = nrn_section_new("cycle_plain");
    Section* deleted = nrn_section_new_owned(&owner_a);
    Section* released = nrn_section_new_owned(&owner_a);
    delete_section(deleted);
    delete_section(plain);
    nrn_section_owned_release(released);
    nrn_section_owned_release(deleted);
}

// nrn_mallinfo(0) is the heap in use, where it counts bytes (see
// section_new_delete.cpp).
static double heap_in_use() {
    nrn_double_push(0);
    nrn_function_call(nrn_symbol("nrn_mallinfo"), 1);
    return nrn_double_pop();
}

static bool heap_in_use_is_exact() {
    static void* volatile block;
    double const before = heap_in_use();
    block = std::malloc(4096);
    double const with_block = heap_in_use();
    std::free(block);
    return with_block - before >= 4096 && heap_in_use() == before;
}

int main(void) {
    static std::array<const char*, 4> argv = {"section_owner", "-nogui", "-nopython", nullptr};
    nrn_init(3, argv.data());

    bool ok = true;
    char err[256]{};
    nrn_hoc_call(
        "func section_count() { local n  n = 0  forall n += 1  return n }\n"
        "pysec_L = 0\n"
        "objref nil, nc, ncl\n"
        "tmp_cells = 0\n"
        "begintemplate TmpCell\nexternal tmp_cells\nproc init() { tmp_cells += 1 }\n"
        "proc unref() { if ($1 <= 0) tmp_cells -= 1 }\nendtemplate TmpCell\n");
    owner_a.cell = nrn_object_new(nrn_symbol("List"), 0);

    ok &= check(nrn_section_new_owned(&owner_a) == nullptr,
                "no owned section before the hooks are installed");
    ok &= check(!nrn_section_owner_hooks_set(
                    section_name, nullptr, section_cell_equals, err, sizeof(err)) &&
                    std::strstr(err, "required") != nullptr,
                "a NULL hook is refused");
    ok &= check(nrn_section_owner_hooks_set(
                    section_name, section_cell, section_cell_equals, err, sizeof(err)),
                "install hooks");
    ok &= check(nrn_section_owner_hooks_set(
                    section_name, section_cell, section_cell_equals, err, sizeof(err)),
                "installing the same hooks again is allowed");
    ok &= check(!nrn_section_owner_hooks_set(
                    other_name, section_cell, section_cell_equals, err, sizeof(err)) &&
                    std::strstr(err, "already installed") != nullptr,
                "another provider's hooks are refused");
    ok &= check(nrn_section_new_owned(nullptr) == nullptr, "a NULL owner is refused");

    Section* owned = nrn_section_new_owned(&owner_a);
    ok &= check(owned != nullptr, "create an owned section");
    ok &= check(nrn_section_owner_get(owned) == &owner_a, "nrn_section_owner_get");
    ok &= check(std::strcmp(nrn_secname(owned), "cellA.soma") == 0, "name comes from the hook");
    ok &= check(call_double("section_count", ok) == 1.0, "section is in the section list");

    // Sections NEURON owns itself have no owner.
    Section* plain = nrn_section_new("plain");
    ok &= check(nrn_section_owner_get(plain) == nullptr, "a HOC section has no owner");
    ok &= check(nrn_section_owner_get(nullptr) == nullptr, "NULL section has no owner");

    // section_owner() reaches the cell through the cell hook.
    nrn_section_push(owned);
    ok &= check(nrn_function_call_nothrow(nrn_symbol("section_owner"), 0, err, sizeof(err)) == 0,
                "section_owner call succeeds");
    Object* cell = nrn_object_pop();
    ok &= check(cell == owner_a.cell, "section_owner returns the owning cell");
    nrn_object_unref(cell);
    nrn_section_pop();

    // HOC finds the section by its _pysec name.
    nrn_hoc_call("_pysec.cellA.soma { pysec_L = L }\n");
    ok &= check(hoc_value("pysec_L") == 100.0, "_pysec name lookup");

    // NetCon.precell uses the cell hook, precelllist the cell_equals hook.
    cell_equals_calls = 0;
    nrn_hoc_call(
        "objref precell\n"
        "_pysec.cellA.soma nc = new NetCon(&v(.5), nil)\n"
        "precell = nc.precell()\n"
        "ncl = nc.precelllist()\n"
        "ncl_count = ncl.count()\n"
        "objref nc, ncl\n");
    ok &= check(nrn_symbol_object_get(nrn_symbol("precell")) == owner_a.cell,
                "NetCon.precell is the cell");
    nrn_hoc_call("objref precell\n");
    ok &= check(hoc_value("ncl_count") == 1.0, "NetCon.precelllist finds the NetCon");
    ok &= check(cell_equals_calls == 1, "precelllist asks cell_equals once");

    // cvode.statename finds the state through the hook-provided name.
    nrn_hoc_call(
        "objref cv\ncv = new CVode()\n_pysec.cellA.soma insert hh\n"
        "cv.active(1)\nfinitialize(-65)\nstrdef sname\ncv.statename(0, sname, 0)\n"
        "cv.active(0)\n");
    ok &= check(std::strcmp(nrn_symbol_str_get(nrn_symbol("sname")), "cellA.soma.v(0.5)") == 0,
                "cvode.statename names the owned section");

    // The clear refuses while an owned section exists.
    ok &= check(!nrn_section_owner_hooks_clear(err, sizeof(err)) &&
                    std::strstr(err, "owned sections exist") != nullptr,
                "clear is refused while an owned section exists");

    // The owner going away frees the section; release asks the name hook once more.
    name_calls = 0;
    nrn_section_owned_release(owned);
    ok &= check(name_calls == 1, "release asks the name hook for the _pysec entry");
    owned = nullptr;
    ok &= check(call_double("section_count", ok) == 1.0, "release frees the section");
    nrn_hoc_call("pysec_L = 0\n_pysec.cellA.soma { pysec_L = L }\n");
    ok &= check(hoc_value("pysec_L") == 0.0, "release removes the _pysec name");

    // A section without a name or a cell.
    Owner unnamed{nullptr, nullptr};
    owned = nrn_section_new_owned(&unnamed);
    ok &= check(std::strncmp(nrn_secname(owned), "__nrnsec_0x", 11) == 0, "unnamed section name");
    nrn_section_push(owned);
    nrn_function_call_nothrow(nrn_symbol("section_owner"), 0, err, sizeof(err));
    cell = nrn_object_pop();
    ok &= check(cell == nullptr, "section_owner of a section without a cell is nil");
    nrn_section_pop();
    nrn_section_owned_release(owned);

    // Once HOC has used the _pysec lookup, the name hook runs inside
    // nrn_section_new_owned, before the caller has the Section*; it finds its
    // owner with nrn_section_owner_get.
    name_calls = 0;
    owned = nrn_section_new_owned(&owner_a);
    ok &= check(name_calls == 1, "the name hook runs during creation");
    ok &= check(foreign_owner_calls == 0, "the name hook found its owner during creation");

    // Deleted from HOC first: release only drops the reference HOC kept.
    nrn_section_push(owned);
    ok &= check(nrn_function_call_nothrow(nrn_symbol("delete_section"), 0, err, sizeof(err)) == 0,
                "delete_section from HOC");
    nrn_double_pop();
    // nrn_section_pop rejects a deleted section; HOC's pop_section does not.
    ok &= check(nrn_function_call_nothrow(nrn_symbol("pop_section"), 0, err, sizeof(err)) == 0,
                "pop the deleted section");
    nrn_double_pop();
    ok &= check(call_double("section_count", ok) == 1.0,
                "HOC delete removes it from the section list");
    ok &= check(!nrn_section_is_active(owned), "deleted section is inactive");
    ok &= check(nrn_section_owner_get(owned) == nullptr, "a deleted section has no owner");
    // Its _pysec name went with it: the lookup must not reach a freed section.
    nrn_hoc_call("pysec_L = 0\n_pysec.cellA.soma { pysec_L = L }\n");
    ok &= check(hoc_value("pysec_L") == 0.0, "_pysec name removed by delete_section");
    nrn_section_owned_release(owned);

    // Two sections with one name: the _pysec lookup cannot tell which is meant
    // and refuses the name with an error, until one goes; then it finds the other.
    Owner dup_a{"dup.soma", nullptr}, dup_b{"dup.soma", nullptr};
    Owner top_a{"dupsoma", nullptr}, top_b{"dupsoma", nullptr};
    std::array<Section*, 4> dups{nrn_section_new_owned(&dup_a),
                                 nrn_section_new_owned(&dup_b),
                                 nrn_section_new_owned(&top_a),
                                 nrn_section_new_owned(&top_b)};
    nrn_section_length_set(dups[1], 20.0);
    nrn_section_length_set(dups[3], 30.0);
    for (const char* name: {"dup.soma", "dupsoma"}) {
        char cmd[64];
        std::snprintf(cmd, sizeof(cmd), "_pysec.%s { pysec_L = L }\n", name);
        nrn_hoc_call("pysec_L = 0\n");
        ok &= check(nrn_hoc_call(cmd) != 0 && hoc_value("pysec_L") == 0.0,
                    "_pysec refuses a name two sections have");
    }
    nrn_section_owned_release(dups[0]);
    nrn_section_owned_release(dups[2]);
    nrn_hoc_call("pysec_L = 0\n_pysec.dup.soma { pysec_L = L }\n");
    ok &= check(hoc_value("pysec_L") == 20.0, "_pysec finds the cell section left of two");
    nrn_hoc_call("pysec_L = 0\n_pysec.dupsoma { pysec_L = L }\n");
    ok &= check(hoc_value("pysec_L") == 30.0, "_pysec finds the section left of two");
    nrn_section_owned_release(dups[1]);
    nrn_section_owned_release(dups[3]);

    // The _pysec lookup finds a name of one or two parts, section or
    // cell.section; a name with more parts is not found.
    Owner layered{"layer.cell.soma", nullptr};
    owned = nrn_section_new_owned(&layered);
    ok &= check(nrn_hoc_call("_pysec.layer.cell.soma { pysec_L = L }\n") != 0,
                "_pysec does not find a name of three parts");
    nrn_section_owned_release(owned);

    // A cell hook may make a new object for each call, as NEURON's Python
    // module does: the cell-list queries free the ones they get, and compare
    // cells with the cell_equals hook.
    Owner owner_e{"cellE.soma", nullptr, true};
    owned = nrn_section_new_owned(&owner_e);
    nrn_hoc_call(
        "objref syn_e, nc_e, cv_e, tmp_cell\n"
        "tmp_cell = new TmpCell()\n"
        "cv_e = new CVode()\n"
        "_pysec.cellE.soma syn_e = new ExpSyn(0.5)\n"
        "_pysec.cellE.soma nc_e = new NetCon(&v(0.5), syn_e)\n"
        "pre_count = nc_e.precelllist().count()\n"
        "post_count = nc_e.postcelllist().count()\n"
        "name_count = cv_e.netconlist(\"TmpCell\", \"TmpCell\", \"\").count()\n"
        "pre_obj_count = cv_e.netconlist(tmp_cell, \"\", \"\").count()\n"
        "post_obj_count = cv_e.netconlist(\"\", tmp_cell, \"\").count()\n");
    ok &= check(hoc_value("pre_count") == 1.0 && hoc_value("post_count") == 1.0,
                "precelllist and postcelllist find the NetCon");
    ok &= check(hoc_value("name_count") == 1.0, "netconlist finds the NetCon by cell names");
    ok &= check(hoc_value("pre_obj_count") == 1.0, "netconlist finds the NetCon by its precell");
    ok &= check(hoc_value("post_obj_count") == 1.0, "netconlist finds the NetCon by its postcell");
    ok &= check(hoc_value("tmp_cells") == 1.0, "the cell-list queries free the cells they get");
    nrn_hoc_call("objref syn_e, nc_e, cv_e, tmp_cell\n");
    nrn_section_owned_release(owned);

    // BBSaveState saves an owned section only as part of a Python cell; a cell
    // that is a plain HOC object stops the save with an error. Here the cell
    // hook makes a new object each time, which BBSaveState frees.
    Owner owner_b{"cellB.soma", nullptr, true};
    owned = nrn_section_new_owned(&owner_b);
    nrn_hoc_call(
        "objref pc_bbss, nc_bbss\n"
        "pc_bbss = new ParallelContext()\n"
        "pc_bbss.set_gid2node(7, pc_bbss.id())\n"
        "_pysec.cellB.soma nc_bbss = new NetCon(&v(0.5), nil)\n"
        "pc_bbss.cell(7, nc_bbss)\n"
        "finitialize(-65)\n");
    // nrn_object_new returns a reference this test owns.
    Object* bbss = nrn_object_new(nrn_symbol("BBSaveState"), 0);
    ok &= check(nrn_method_call_nothrow(
                    bbss, nrn_method_symbol(bbss, "save_test"), 0, err, sizeof(err)) != 0 &&
                    std::strstr(err, "only as part of a Python cell") != nullptr,
                "BBSaveState refuses a cell that is not a Python object");
    nrn_object_unref(bbss);
    nrn_hoc_call("pc_bbss.gid_clear()\nobjref nc_bbss, pc_bbss\n");
    nrn_section_owned_release(owned);

    // A cell someone holds, returned by the hook with a new reference, keeps
    // its references through the save. RefCell's unref procedure records the
    // count an unref leaves; the test holds extra references so that a wrong
    // unref shows there instead of freeing the cell during the save.
    nrn_hoc_call(
        "begintemplate RefCell\npublic refs\nproc init() { refs = -1 }\n"
        "proc unref() { refs = $1 }\nendtemplate RefCell\n");
    Owner owner_c{"cellC.soma", nrn_object_new(nrn_symbol("RefCell"), 0)};
    for (int i = 0; i < 4; ++i) {
        nrn_object_ref(owner_c.cell);
    }
    owned = nrn_section_new_owned(&owner_c);
    nrn_hoc_call(
        "objref pc_bbss, nc_bbss\n"
        "pc_bbss = new ParallelContext()\n"
        "pc_bbss.set_gid2node(8, pc_bbss.id())\n"
        "_pysec.cellC.soma nc_bbss = new NetCon(&v(0.5), nil)\n"
        "pc_bbss.cell(8, nc_bbss)\n");
    bbss = nrn_object_new(nrn_symbol("BBSaveState"), 0);
    ok &= check(nrn_method_call_nothrow(
                    bbss, nrn_method_symbol(bbss, "save_test"), 0, err, sizeof(err)) != 0 &&
                    std::strstr(err, "only as part of a Python cell") != nullptr,
                "BBSaveState refuses a held HOC cell");
    nrn_object_unref(bbss);
    ok &= check(nrn_property_get(owner_c.cell, "refs") == -1.0,
                "BBSaveState does not unref a cell the hook holds");
    nrn_hoc_call("pc_bbss.gid_clear()\nobjref nc_bbss, pc_bbss\n");
    nrn_section_owned_release(owned);
    for (int i = 0; i < 5; ++i) {
        nrn_object_unref(owner_c.cell);
    }

    // Makes the owned section named name the spike source of a gid and calls the
    // BBSaveState method; true if that stops with an error that has message.
    auto bbss_refuses = [&](const char* name, const char* method, const char* message) {
        char cmd[256];
        std::snprintf(cmd,
                      sizeof(cmd),
                      "objref pc_bbss, nc_bbss\n"
                      "pc_bbss = new ParallelContext()\n"
                      "pc_bbss.set_gid2node(10, pc_bbss.id())\n"
                      "_pysec.%s nc_bbss = new NetCon(&v(0.5), nil)\n"
                      "pc_bbss.cell(10, nc_bbss)\n",
                      name);
        nrn_hoc_call(cmd);
        Object* ss = nrn_object_new(nrn_symbol("BBSaveState"), 0);
        Symbol* const m = nrn_method_symbol(ss, method);
        bool const refused = nrn_method_call_nothrow(ss, m, 0, err, sizeof(err)) != 0 &&
                             std::strstr(err, message) != nullptr;
        nrn_object_unref(ss);
        nrn_hoc_call("pc_bbss.gid_clear()\nobjref nc_bbss, pc_bbss\n");
        return refused;
    };

    // The cell hook may give a point process, or no cell: neither is a Python
    // cell, which BBSaveState needs for an owned spike source.
    Owner owner_g{"cellG.soma", nrn_object_new(nrn_symbol("IntFire1"), 0)};
    owned = nrn_section_new_owned(&owner_g);
    ok &= check(bbss_refuses("cellG.soma", "save_test", "only as part of a Python cell"),
                "BBSaveState refuses an owned spike source whose cell is a point process");
    nrn_section_owned_release(owned);
    nrn_object_unref(owner_g.cell);
    Owner owner_f{"cellF.soma", nullptr};
    owned = nrn_section_new_owned(&owner_f);
    ok &= check(bbss_refuses("cellF.soma", "save_test", "only as part of a Python cell"),
                "BBSaveState refuses an owned spike source without a cell");
    nrn_section_owned_release(owned);

    // A binary save refused in its counting pass frees the BBSaveState it made
    // (a leak shows in a sanitizer build).
    Owner owner_h{"cellH.soma", nullptr, true};
    owned = nrn_section_new_owned(&owner_h);
    ok &= check(bbss_refuses("cellH.soma", "save_test_bin", "only as part of a Python cell"),
                "BBSaveState refuses a binary save of a cell that is not a Python object");
    nrn_section_owned_release(owned);

    // A HOC cell with HOC sections: BBSaveState would write only those, so a
    // cell that also has owned sections stops the save. The same BBSaveState
    // looks again on each save: the owned section comes after a first save.
    nrn_hoc_call(
        "begintemplate MixCell\npublic soma\ncreate soma\nendtemplate MixCell\n"
        "objref mix_cell, pc_bbss, nc_bbss\n"
        "mix_cell = new MixCell()\n"
        "pc_bbss = new ParallelContext()\n"
        "pc_bbss.set_gid2node(9, pc_bbss.id())\n"
        "mix_cell.soma nc_bbss = new NetCon(&v(0.5), nil)\n"
        "pc_bbss.cell(9, nc_bbss)\n"
        "finitialize(-65)\n");
    // save, unlike save_test, finishes, so the object can save again.
    bbss = nrn_object_new(nrn_symbol("BBSaveState"), 0);
    // save or restore with the file
    auto call_with_file = [&](const char* method, const char* fname) {
        char* fname_p = const_cast<char*>(fname);
        nrn_str_push(&fname_p);
        Symbol* const m = nrn_method_symbol(bbss, method);
        bool const done = nrn_method_call_nothrow(bbss, m, 1, err, sizeof(err)) == 0;
        if (done) {
            nrn_double_pop();
        }
        return done;
    };
    ok &= check(call_with_file("save", "section_owner_bbss.dat"), "BBSaveState saves a HOC cell");
    // mix_cell holds the cell; the hook returns a new reference to it.
    Owner owner_d{"cellD.dend", nrn_symbol_object_get(nrn_symbol("mix_cell"))};
    owned = nrn_section_new_owned(&owner_d);
    // A refused save leaves its file partly written: keep the first one.
    ok &= check(!call_with_file("save", "section_owner_bbss_refused.dat") &&
                    std::strstr(err, "owned sections as well as HOC sections") != nullptr,
                "BBSaveState refuses a HOC cell that also has owned sections");
    // A restore refused part way puts back the settings it changed for the time
    // it runs, as one that finishes does: here, with the bin queue, its handler.
    nrn_hoc_call("objref cv_q\ncv_q = new CVode()\ncv_q.queue_mode(1, 0)\n");
    ok &= check(!call_with_file("restore", "section_owner_bbss.dat") &&
                    std::strstr(err, "owned sections as well as HOC sections") != nullptr,
                "BBSaveState refuses to restore a HOC cell that also has owned sections");
    ok &= check(nrn_binq_enqueue_error_handler == nullptr,
                "a refused restore puts back the bin queue's handler");
    // restore_test refuses the cell in its counting pass. It reads the time from in/tmp.
    std::filesystem::create_directory("in");
    std::ofstream("in/tmp") << "0\n";
    ok &= check(nrn_method_call_nothrow(
                    bbss, nrn_method_symbol(bbss, "restore_test"), 0, err, sizeof(err)) != 0 &&
                    std::strstr(err, "owned sections as well as HOC sections") != nullptr,
                "BBSaveState.restore_test refuses a HOC cell that also has owned sections");
    ok &= check(nrn_binq_enqueue_error_handler == nullptr,
                "a restore refused in its counting pass puts back the bin queue's handler");
    nrn_hoc_call("cv_q.queue_mode(0, 0)\nobjref cv_q\n");
    nrn_object_unref(bbss);
    nrn_hoc_call("pc_bbss.gid_clear()\nobjref nc_bbss, pc_bbss\n");
    nrn_section_owned_release(owned);
    nrn_hoc_call("objref mix_cell\n");

    // With the hooks installed, a section from nrn_section_new is still not
    // owned: releasing it does nothing, and HOC deletes it, which frees its
    // symbol. An owned section made after it, which may get the same memory, has
    // its own name and is released as usual.
    double const sections = call_double("section_count", ok);
    Section* made = nrn_section_new("made");
    nrn_section_owned_release(made);
    ok &= check(nrn_section_is_active(made) && std::strcmp(nrn_secname(made), "made") == 0,
                "releasing a section that is not owned leaves it");
    nrn_section_ref(made);
    delete_section(made);
    owned = nrn_section_new_owned(&owner_a);
    ok &= check(!nrn_section_is_active(made) && std::strcmp(nrn_secname(made), "") == 0 &&
                    nrn_section_owner_get(made) == nullptr,
                "the deleted section has no name and no owner");
    ok &= check(std::strcmp(nrn_secname(owned), "cellA.soma") == 0, "the owned one has its name");
    nrn_section_unref(made);
    nrn_section_owned_release(owned);
    bool const exact = heap_in_use_is_exact();
    for (int i = 0; i < 50; ++i) {
        section_cycle();
    }
    double const before = heap_in_use();
    for (int i = 0; i < 500; ++i) {
        section_cycle();
    }
    double const growth = heap_in_use() - before;
    if (!exact) {
        cerr << "SKIP: nrn_mallinfo gives no heap size on this platform/runtime" << endl;
    } else if (growth != 0) {
        ok &= check(false, "creating, deleting and releasing sections uses no memory");
        cerr << "the heap grew by " << growth << " bytes" << endl;
    }
    ok &= check(call_double("section_count", ok) == sections, "no section is left");

    // With no owned section left the hooks can be cleared, and then replaced.
    ok &= check(nrn_section_owner_hooks_clear(err, sizeof(err)), "clear the hooks");
    ok &= check(nrn_section_new_owned(&owner_a) == nullptr, "no owned section after the clear");
    ok &= check(nrn_section_owner_hooks_set(
                    other_name, section_cell, section_cell_equals, err, sizeof(err)),
                "install other hooks after the clear");
    owned = nrn_section_new_owned(&owner_a);
    ok &= check(owned && std::strcmp(nrn_secname(owned), "other.soma") == 0,
                "the new hooks name the section");
    nrn_section_owned_release(owned);

    nrn_object_unref(owner_a.cell);
    return ok ? 0 : 1;
}
