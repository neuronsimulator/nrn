#include <catch2/catch_test_macros.hpp>

#include "hocdec.h"
#include "oc_ansi.h"
#include "parse.hpp"

#include <cstdlib>
#include <cstring>
#include <random>
#include <string>
#include <thread>
#include <vector>

static Symbol* first_of_name(Symlist* list, const char* name) {
    for (Symbol* sp = list->first; sp; sp = sp->next) {
        if (strcmp(sp->name, name) == 0) {
            return sp;
        }
    }
    return nullptr;
}

TEST_CASE("hoc_table_lookup finds what a search of the list finds", "[NEURON][symbol]") {
    Symlist* list = nullptr;
    std::mt19937 gen{1};
    auto const pick = [&](int n) { return static_cast<int>(gen() % n); };
    auto const name = [&] { return "s" + std::to_string(pick(60)); };
    std::vector<Symbol*> in;
    for (int i = 0; i < 20000; ++i) {
        int const what = pick(100);
        if (what < 6 || in.empty()) {  // a name can be there more than once
            in.push_back(hoc_install(name().c_str(), UNDEF, 0., &list));
        } else if (what < 9) {
            int const k = pick(in.size());
            hoc_unlink_symbol(in[k], list);
            free(in[k]->name);
            free(in[k]);
            in.erase(in.begin() + k);
        } else if (what < 10) {
            hoc_rename_symbol(in[pick(in.size())], name().c_str());
        } else {
            auto const n = name();
            REQUIRE(hoc_table_lookup(n.c_str(), list) == first_of_name(list, n.c_str()));
        }
    }
    hoc_free_list(&list);
    REQUIRE(list == nullptr);
}

TEST_CASE("hoc_table_lookup in several threads", "[NEURON][symbol]") {
    for (int round = 0; round < 50; ++round) {
        Symlist* list = nullptr;
        for (int i = 0; i < 500; ++i) {
            hoc_install(("s" + std::to_string(i)).c_str(), UNDEF, 0., &list);
        }
        Symbol* const last = list->last;
        std::vector<int> missed(4);
        std::vector<std::thread> threads;
        for (auto& n: missed) {
            threads.emplace_back([&n, list, last] {
                for (int i = 0; i < 200; ++i) {
                    n += hoc_table_lookup("s499", list) != last;
                }
            });
        }
        for (auto& t: threads) {
            t.join();
        }
        REQUIRE(missed == std::vector<int>(4));
        hoc_free_list(&list);
    }
}
