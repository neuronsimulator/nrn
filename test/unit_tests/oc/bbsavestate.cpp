// BBSaveState saves and restores that a HOC error stops part way.
#include <../../nrnconf.h>
#include "bbsavestate.h"
#include "code.h"
#include "neuron.h"
#include "ocfunc.h"
#include "section.h"

#include <catch2/catch_test_macros.hpp>

#include <cmath>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <string>
#include <vector>

class TQItem;
extern void (*nrn_binq_enqueue_error_handler)(double, TQItem*);

namespace {
namespace fs = std::filesystem;

// bbss_restore_begin sets this global, with the bin queue on, and a restore
// that is over (finished or stopped) must have cleared it. MSVC does not export
// data from the NEURON library.
void check_restore_is_over() {
#if !defined(_MSC_VER)
    CHECK(nrn_binq_enqueue_error_handler == nullptr);
#endif
}

// save_test_bin, save_test and the restores use paths in the current directory
struct TemporaryDirectory {
    TemporaryDirectory()
        : previous(fs::current_path()) {
        // create_directory is false for one that exists, another process's included
        for (int i = 0; path.empty() || !fs::create_directory(path); ++i) {
            path = fs::temp_directory_path() / ("nrn_test_bbsavestate_" + std::to_string(i));
        }
        fs::current_path(path);
    }
    ~TemporaryDirectory() {
        fs::current_path(previous);
        fs::remove_all(path);
    }
    fs::path previous;
    fs::path path;
};

double soma_v() {
    REQUIRE(hoc_oc("bbss_cell.soma { hoc_ac_ = v(.5) }\n") == 0);
    return hoc_ac_;
}
// A spike source with gid 0 in a cell object, which BBSaveState needs, and the
// bin queue on. Freed with the test, whose sections share the process.
struct Model {
    Model() {
        static bool defined = false;
        if (!defined) {
            defined = true;
            REQUIRE(hoc_oc("begintemplate BBSSCell\n"
                           "public soma, connect2target\n"
                           "create soma\n"
                           "objref nil\n"
                           "proc init() { soma { insert hh } }\n"
                           "proc connect2target() { soma $o2 = new NetCon(&v(.5), $o1) }\n"
                           "endtemplate BBSSCell\n"
                           "objref bbss_cell, bbss_pc, bbss_nc, bbss_nil, bbss, bbss_cvode\n") ==
                    0);
        }
        REQUIRE(hoc_oc("bbss_cell = new BBSSCell()\n"
                       "bbss_pc = new ParallelContext()\n"
                       "bbss_pc.set_gid2node(0, bbss_pc.id)\n"
                       "bbss_cell.connect2target(bbss_nil, bbss_nc)\n"
                       "bbss_pc.cell(0, bbss_nc)\n"
                       "bbss = new BBSaveState()\n"
                       "bbss_cvode = new CVode()\n"
                       "bbss_cvode.queue_mode(1)\n"
                       "bbss_pc.set_maxstep(10)\n"
                       "finitialize(-65)\n"
                       "fadvance()\n") == 0);
    }
    ~Model() {
        CHECK(hoc_oc("bbss_cvode.queue_mode(0)\n"
                     "bbss_pc.gid_clear()\n"
                     "objref bbss_cell, bbss_pc, bbss_nc, bbss, bbss_cvode\n") == 0);
    }
};
}  // namespace

TEST_CASE("BBSaveState after a save or restore that stops on an error", "[NEURON][bbsavestate]") {
    TemporaryDirectory dir;
    Model model;
    const double saved_v = soma_v();

    SECTION("counts leaves no BBSS_IO behind") {
        BBSaveState ss;
        int* gids{};
        int* sizes{};
        REQUIRE(ss.counts(&gids, &sizes) == 1);
        REQUIRE(ss.f == nullptr);
        // which gid2buffer would delete a second time
        std::vector<char> buffer(sizes[0]);
        ss.gid2buffer(gids[0], buffer.data(), sizes[0]);
        std::free(gids);
        std::free(sizes);
    }

    SECTION("a binary save that cannot write its files") {
        // no binbufout directory: fails after the counts
        REQUIRE(hoc_oc("bbss.save_test_bin()\n") > 0);
        fs::create_directory("binbufout");
        CHECK(hoc_oc("bbss.save_test_bin()\n") == 0);
        CHECK(fs::exists("binbufout/0.size"));
    }

    SECTION("the binary API: a restore of a gid that is not there") {
        int len{}, global_size{};
        int* gids{};
        int* sizes{};
        void* ref = bbss_buffer_counts(&len, &gids, &sizes, &global_size);
        REQUIRE(len == 1);
        std::vector<char> global(global_size), cell(sizes[0]);
        const int size = sizes[0];
        bbss_save_global(ref, global.data(), global_size);
        bbss_save(ref, 0, cell.data(), size);
        bbss_save_done(ref);
        std::free(gids);
        std::free(sizes);

        REQUIRE(hoc_oc("finitialize(-70)\n") == 0);
        bbss_restore_global(nullptr, global.data(), global_size);
        ref = bbss_buffer_counts(&len, &gids, &sizes, &global_size);
        std::free(gids);
        std::free(sizes);
        REQUIRE_THROWS(bbss_restore(ref, 999, 1, cell.data(), size));
        check_restore_is_over();
        bbss_save_done(ref);

        bbss_restore_global(nullptr, global.data(), global_size);
        ref = bbss_buffer_counts(&len, &gids, &sizes, &global_size);
        std::free(gids);
        std::free(sizes);
        bbss_restore(ref, 0, 1, cell.data(), size);
        bbss_restore_done(ref);
        check_restore_is_over();
        CHECK(soma_v() == saved_v);
    }

    SECTION("restore_test_bin without a cell's file") {
        fs::create_directory("binbufout");
        REQUIRE(hoc_oc("bbss.save_test_bin()\n") == 0);
        fs::copy("binbufout", "binbufin");
        fs::rename("binbufin/0.size", "size");
        REQUIRE(hoc_oc("finitialize(-70)\n") == 0);
        REQUIRE(hoc_oc("bbss.restore_test_bin()\n") > 0);
        check_restore_is_over();
#if !defined(_WIN32)  // restore_test_bin opens its files in text mode
        fs::rename("size", "binbufin/0.size");
        CHECK(hoc_oc("bbss.restore_test_bin()\n") == 0);
        check_restore_is_over();
        CHECK(soma_v() == saved_v);
#endif
    }

    SECTION("restore_test without a cell's file") {
        // counts succeeds, so the object holds its state until it is freed
        const char* const new_bbss = "objref bbss\nbbss = new BBSaveState()\n";
        REQUIRE(hoc_oc("bbss.save_test()\n") == 0);
        REQUIRE(hoc_oc(new_bbss) == 0);
        fs::create_directory("in");
        fs::copy_file("bbss_out/tmp", "in/tmp");
        REQUIRE(hoc_oc("finitialize(-70)\n") == 0);
        REQUIRE(hoc_oc("bbss.restore_test()\n") > 0);
        check_restore_is_over();
        REQUIRE(hoc_oc(new_bbss) == 0);
        // restore_test's file for a cell: the number of pieces, then each piece
        std::ofstream("in/tmp.0") << "1\n" << std::ifstream("bbss_out/tmp.0.0").rdbuf();
        REQUIRE(hoc_oc("bbss.restore_test()\n") == 0);
        check_restore_is_over();
        CHECK(std::abs(soma_v() - saved_v) < 1e-10);
    }

    SECTION("restore from a truncated file") {
        REQUIRE(hoc_oc("bbss.save(\"state\")\n") == 0);
        std::string line, head;
        std::ifstream in("state");
        // the time and "//core": the next read is a HOC error (a cut before a
        // count is an assert, which aborts)
        for (int i = 0; i < 2 && std::getline(in, line); ++i) {
            head += line + "\n";
        }
        std::ofstream("truncated") << head;
        REQUIRE(hoc_oc("finitialize(-70)\n") == 0);
        REQUIRE(hoc_oc("bbss.restore(\"truncated\")\n") > 0);
        check_restore_is_over();
        REQUIRE(hoc_oc("bbss.restore(\"state\")\n") == 0);
        CHECK(std::abs(soma_v() - saved_v) < 1e-10);
    }
}
