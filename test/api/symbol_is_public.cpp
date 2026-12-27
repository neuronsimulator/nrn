// NOTE: this assumes neuronapi.h is on your CPLUS_INCLUDE_PATH
// nrn_symbol_is_public tells a class's public members from a template's private
// and external names.
#include <array>
#include <iostream>
#include <set>
#include <string>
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

static std::set<std::string> public_names(const char* class_name) {
    std::set<std::string> names;
    SymbolTableIterator* it = nrn_symbol_table_iterator_new(
        nrn_symbol_table(nrn_symbol(class_name)));
    while (!nrn_symbol_table_iterator_done(it)) {
        Symbol* sym = nrn_symbol_table_iterator_next(it);
        if (nrn_symbol_is_public(sym)) {
            names.insert(nrn_symbol_name(sym));
        }
    }
    nrn_symbol_table_iterator_free(it);
    return names;
}

int main(void) {
    static std::array<const char*, 4> argv = {"symbol_is_public", "-nogui", "-nopython", nullptr};
    nrn_init(3, argv.data());

    bool ok = true;
    nrn_hoc_call(
        "outer = 5\n"
        "begintemplate Cell\n"
        "external outer\n"
        "public x, name, vec, soma, twice, go\n"
        "objref vec, hidden_vec\n"
        "strdef name, hidden_name\n"
        "create soma, hidden_sec\n"
        "proc init() { x = 1  hidden_x = 2 }\n"
        "func twice() { return 2*x + outer }\n"
        "proc go() { hidden_go() }\n"
        "proc hidden_go() { x = 3 }\n"
        "endtemplate Cell\n"
        "objref cell\n"
        "cell = new Cell()\n");

    ok &= check(public_names("Cell") ==
                    std::set<std::string>{"x", "name", "vec", "soma", "twice", "go"},
                "exactly the names declared public");

    // The same through an object.
    Object* cell = nrn_symbol_object_get(nrn_symbol("cell"));
    ok &= check(nrn_symbol_is_public(nrn_method_symbol(cell, "x")), "a public member");
    ok &= check(!nrn_symbol_is_public(nrn_method_symbol(cell, "hidden_x")), "a private member");
    ok &= check(nrn_method_symbol(cell, "outer") != nullptr, "an external name is in the table");
    ok &= check(!nrn_symbol_is_public(nrn_method_symbol(cell, "outer")), "an external name");
    ok &= check(!nrn_symbol_is_public(nullptr), "null symbol");

    // Members of built-in classes: a method, and a point process's variable and method.
    ok &= check(public_names("Vector").count("append") == 1, "Vector.append");
    ok &= check(public_names("IClamp").count("amp") == 1, "IClamp.amp");
    ok &= check(public_names("IClamp").count("get_loc") == 1, "IClamp.get_loc");

    return ok ? 0 : 1;
}
