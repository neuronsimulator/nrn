#include "neuronapi.h"

#include "../../nrnconf.h"
#include "hocdec.h"
#include "ivocvect.h"
#include "membfunc.h"
#include "oc_ansi.h"
#include "cabcode.h"
#include "code.h"
#include "nrniv_mf.h"
#include "nrnmpi.h"
#include "nrnmpiuse.h"
#include "ocfunc.h"
#include "ocmisc.h"
#include "ocjump.h"
#include "parse.hpp"
#include "nrn_ansi.h"
#include "section.h"
#include "shapeplt.h"
#include <array>
#include <cstring>
#include <exception>
#include <cstdio>
#include <limits>
#include <new>
#include <sstream>
#include <string>
#include <unordered_set>
#include <utility>
#include <vector>

/// A public face of hoc_Item
struct nrn_Item: public hoc_Item {};

struct SectionListIterator {
    explicit SectionListIterator(nrn_Item*);
    Section* next(void);
    int done(void) const;

  private:
    hoc_Item* initial;
    hoc_Item* current;
};

struct SymbolTableIterator {
    explicit SymbolTableIterator(Symlist*);
    Symbol* next(void);
    int done(void) const;

  private:
    Symbol* current;
};

/// A data_handle<double> the caller keeps (see nrn_double_handle_new)
struct nrn_DoubleHandle {
    neuron::container::data_handle<double> handle;
};

/****************************************
 * Connections to the rest of NEURON
 ****************************************/
extern int nrn_nobanner_;
extern int diam_changed;
extern int nrn_try_catch_nest_depth;
extern int hoc_execerror_messages;
extern char** nrn_global_argv;
extern NRN_DLLSYM int hoc_max_builtin_class_id;
extern "C" NRN_DLLSYM void nrnpy_set_pr_etal(int (*cbpr_stdoe)(int, char*), int (*cbpass)());
int ivocmain_session(int, const char**, const char**, int start_session);
void simpleconnectsection();
extern Object* hoc_newobj1(Symbol*, int);
extern void hoc_unref_defer();
extern NRN_DLLSYM char* (*nrnpy_pysec_name_p_)(Section*);
extern NRN_DLLSYM Object* (*nrnpy_pysec_cell_p_)(Section*);
extern NRN_DLLSYM int (*nrnpy_pysec_cell_equals_p_)(Section*, Object*);
extern std::tuple<int, const char**> nrn_mpi_setup(int argc, const char** argv);
extern std::size_t nrn_kschan_symbols_changed;
extern int nrn_nodes_changing;

extern "C" {

bool nrn_template_set_component_hooks(Symbol* template_sym,
                                      nrn_component_func component,
                                      nrn_component_asgn_func component_asgn,
                                      char* error_msg,
                                      size_t error_msg_size) {
    auto fail = [&](const char* message) {
        if (error_msg && error_msg_size) {
            std::snprintf(error_msg, error_msg_size, "%s", message);
        }
        return false;
    };
    if (!template_sym || template_sym->type != TEMPLATE || !template_sym->u.ctemplate) {
        return fail("template_sym is not a HOC template");
    }
    if (!component || !component_asgn) {
        return fail("component and component_asgn callbacks are required");
    }
    template_sym->u.ctemplate->component = component;
    template_sym->u.ctemplate->component_asgn = component_asgn;
    return true;
}

/****************************************
 * Initialization
 ****************************************/

int nrn_init(int argc, const char** argv) {
    if (nrn_global_argv) {
        return 0;  // NEURON is running: nrniv, or another client of this API, started it
    }
    nrn_nobanner_ = 1;
    auto [final_argc, final_argv] = nrn_mpi_setup(argc, argv);
    errno = 0;
    return ivocmain_session(final_argc, final_argv, nullptr, 0);
}

static int (*stdout_callback)(int, char*);

static int print_at_top_level(int stream, char* message) {
    // It may call HOC, as any other callback, also when a template's method prints.
    ObjectContext const top_level{nullptr};
    return stdout_callback(stream, message);
}

void nrn_stdout_redirect(int (*myprint)(int, char*)) {
    // the first argument of myprint is an integer indicating the output stream
    // if the int is 1, then stdout, else stderr
    // the char* is the message to display
    std::fflush(stdout);  // what HOC has printed comes first
    stdout_callback = myprint;
    nrnpy_set_pr_etal(myprint ? print_at_top_level : nullptr, nullptr);
}

/****************************************
 * Sections
 ****************************************/

namespace {
// The symbols nrn_section_new made for sections not yet deleted. They are in no
// symbol table, so nothing else frees them.
std::unordered_set<Symbol*> section_new_symbols;
// hoc_top_level_data slots of deleted ones, for the next nrn_section_new.
std::vector<int> section_new_free_slots;
}  // namespace

Section* nrn_section_new(char const* const name) {
    auto* symbol = new Symbol{};
    auto pitm = new hoc_Item*;
    symbol->name = strdup(name);
    symbol->type = 1;
    // Called from a template method, the install below works on the object's
    // data, so such a section is neither tracked nor given a free slot.
    bool const top_level = !hoc_thisobject;
    if (top_level && !section_new_free_slots.empty()) {
        symbol->u.oboff = section_new_free_slots.back();
        section_new_free_slots.pop_back();
    } else {
        hoc_install_object_data_index(symbol);
    }
    if (top_level) {
        section_new_symbols.insert(symbol);
    }
    hoc_top_level_data[symbol->u.oboff].psecitm = pitm;
    new_sections(nullptr, symbol, pitm, 1);
    return (*pitm)->element.sec;
}

// The hooks installed with nrn_section_owner_hooks_set. Sections are created
// only while these are the installed hooks: another provider's (NEURON's
// Python module installs its own) would read our owners as its objects.
static nrn_section_owner_name_func capi_owner_name;
static nrn_section_owner_cell_func capi_owner_cell;
static nrn_section_owner_cell_equals_func capi_owner_cell_equals;

static bool capi_owner_hooks_installed() {
    return capi_owner_name && nrnpy_pysec_name_p_ == capi_owner_name &&
           nrnpy_pysec_cell_p_ == capi_owner_cell &&
           nrnpy_pysec_cell_equals_p_ == capi_owner_cell_equals;
}

// Is there a section owned through the hooks, by any provider?
static bool owned_sections_exist() {
    hoc_Item* qsec;
    ITERATE(qsec, section_list) {
        Section* sec = hocSEC(qsec);
        if (sec->prop && sec->prop->dparam[PROP_PY_INDEX].get<void*>()) {
            return true;
        }
    }
    return false;
}

static bool owner_hooks_fail(char* error_msg, size_t error_msg_size, const char* message) {
    if (error_msg && error_msg_size) {
        std::strncpy(error_msg, message, error_msg_size - 1);
        error_msg[error_msg_size - 1] = '\0';
    }
    return false;
}

bool nrn_section_owner_hooks_set(nrn_section_owner_name_func name,
                                 nrn_section_owner_cell_func cell,
                                 nrn_section_owner_cell_equals_func cell_equals,
                                 char* error_msg,
                                 size_t error_msg_size) {
    if (!name || !cell || !cell_equals) {
        return owner_hooks_fail(error_msg,
                                error_msg_size,
                                "all three section owner hooks are required");
    }
    // The hooks are global. Refuse to replace another provider's (NEURON's own
    // Python module installs them), whose sections would then be misread.
    if ((nrnpy_pysec_name_p_ && nrnpy_pysec_name_p_ != name) ||
        (nrnpy_pysec_cell_p_ && nrnpy_pysec_cell_p_ != cell) ||
        (nrnpy_pysec_cell_equals_p_ && nrnpy_pysec_cell_equals_p_ != cell_equals)) {
        return owner_hooks_fail(error_msg,
                                error_msg_size,
                                "section owner hooks are already installed by another provider");
    }
    nrnpy_pysec_name_p_ = capi_owner_name = name;
    nrnpy_pysec_cell_p_ = capi_owner_cell = cell;
    nrnpy_pysec_cell_equals_p_ = capi_owner_cell_equals = cell_equals;
    return true;
}

bool nrn_section_owner_hooks_clear(char* error_msg, size_t error_msg_size) {
    // Whoever installed them: an interface that replaces NEURON's Python module
    // (nrniv -python) takes over its hooks this way.
    if (owned_sections_exist()) {
        return owner_hooks_fail(error_msg,
                                error_msg_size,
                                "owned sections exist; release them first");
    }
    nrnpy_pysec_name_p_ = capi_owner_name = nullptr;
    nrnpy_pysec_cell_p_ = capi_owner_cell = nullptr;
    nrnpy_pysec_cell_equals_p_ = capi_owner_cell_equals = nullptr;
    return true;
}

Section* nrn_section_new_owned(void* owner) {
    // A section owned by an interface object, as NEURON's Python module creates its own:
    // no HOC symbol, owner stored in dparam[PROP_PY_INDEX]; the name and cell
    // come from the hooks.
    if (!owner || !capi_owner_hooks_installed()) {
        return nullptr;
    }
    Section* sec = section_new_owned(owner);
    nrnpy_pysecname2sec_add(sec);
    return sec;
}

void* nrn_section_owner_get(Section* sec) {
    if (sec && sec->prop) {
        return sec->prop->dparam[PROP_PY_INDEX].get<void*>();
    }
    return nullptr;
}

void nrn_section_owned_release(Section* sec) {
    // Called when the owner is destroyed; mirrors the Python module's section
    // deallocation. Frees the section, or drops the reference HOC's
    // delete_section kept if it was deleted from HOC first.
    if (!sec) {
        return;
    }
    if (sec->prop && sec->prop->dparam[PROP_PY_INDEX].get<void*>()) {
        nrnpy_pysecname2sec_remove(sec);
        sec->prop->dparam[PROP_PY_INDEX] = nullptr;
        sec_free(sec->prop->dparam[8].get<hoc_Item*>());
    } else if (!sec->prop) {
        section_unref(sec);
    }
}

}  // extern "C"

void nrn_section_new_symbol_free(Symbol* sym) {
    if (!section_new_symbols.erase(sym)) {
        return;  // HOC declared it and keeps it
    }
    auto& data = hoc_top_level_data[sym->u.oboff];
    delete data.psecitm;
    data.psecitm = nullptr;
    section_new_free_slots.push_back(sym->u.oboff);
    free(sym->name);
    delete sym;
}

extern "C" {

void nrn_section_connect(Section* child_sec, double child_x, Section* parent_sec, double parent_x) {
    nrn_pushsec(child_sec);
    hoc_pushx(child_x);
    nrn_pushsec(parent_sec);
    hoc_pushx(parent_x);
    simpleconnectsection();
}

void nrn_section_length_set(Section* sec, const double length) {
    // TODO: call can_change_morph(sec) to check pt3dconst_; how should we handle
    // that?
    // TODO: is there a named constant so we don't have to use the magic number 2?
    sec->prop->dparam[2] = length;
    // nrn_length_change updates 3D points if needed
    nrn_length_change(sec, length);
    diam_changed = 1;
    sec->recalc_area_ = 1;
}

double nrn_section_length_get(Section* sec) {
    return section_length(sec);
}

double nrn_section_Ra_get(Section* sec) {
    return nrn_ra(sec);
}

void nrn_section_Ra_set(Section* sec, double const val) {
    // TODO: ensure val > 0
    // TODO: is there a named constant so we don't have to use the magic number 7?
    sec->prop->dparam[7] = val;
    diam_changed = 1;
    sec->recalc_area_ = 1;
}

double nrn_section_rallbranch_get(const Section* sec) {
    return sec->prop->dparam[4].get<double>();
}

void nrn_section_rallbranch_set(Section* sec, double const val) {
    // TODO: is there a named constant so we don't have to use the magic number 4?
    sec->prop->dparam[4] = val;
    diam_changed = 1;
    sec->recalc_area_ = 1;
}

char const* nrn_secname(Section* sec) {
    return secname(sec);
}

void nrn_section_push(Section* sec) {
    nrn_pushsec(sec);
}

void nrn_section_pop(void) {
    nrn_sec_pop();
}

void nrn_mechanism_insert(Section* sec, const Symbol* mechanism) {
    // TODO: throw exception if mechanism is not an insertable mechanism?
    mech_insert1(sec, mechanism->subtype);
}

bool nrn_section_is_active(const Section* sec) {
    if (!sec->prop) {
        return false;
    }
    return true;
}

const size_t* nrn_section_change_counter(void) {
    return &nrn_sections_changed;
}

void nrn_section_ref(Section* sec) {
    section_ref(sec);
}

void nrn_section_unref(Section* sec) {
    section_unref(sec);
}

Section* nrn_cas(void) {
    Section* sec = nrn_noerr_access();
    return sec;
}

/****************************************
 * Segments
 ****************************************/

int nrn_nseg_get(const Section* sec) {
    // always one more node than nseg
    return sec->nnode - 1;
}

void nrn_nseg_set(Section* const sec, const int nseg) {
    nrn_change_nseg(sec, nseg);
}

void nrn_segment_diam_set(Section* const sec, const double x, const double diam) {
    if (sec && sec->recalc_area_ && sec->npt3d) {
        // As nrn_rangevar_set (#3921): derive the segment diameters from pending 3-d points
        // first, or the other segments keep stale ones. Without 3-d points nothing is pending
        // that this write would lose, and a 0 diameter keeps its error for the next read.
        nrn_area_ri_no_diam_error(sec);
    }
    Node* const node = node_exact(sec, x);
    // TODO: this is fine if no 3D points; does it work if there are 3D points?
    for (auto prop = node->prop; prop; prop = prop->next) {
        if (prop->_type == MORPHOLOGY) {
            prop->param(0) = diam;
            diam_changed = 1;
            node->sec->recalc_area_ = 1;
            break;
        }
    }
}

double nrn_segment_diam_get(Section* const sec, const double x) {
    // Geometry from 3d points writes diam lazily, gated per-section on
    // recalc_area_. Mirror the range-variable read path (nrnpy_nrn.cpp) so a
    // diam read after pt3dadd returns the 3d-derived value, not a stale default.
    if (sec && sec->recalc_area_) {
        // nrn_area_ri normally reports a non-positive diameter with
        // hoc_execerror after clamping it to 1e-6. A C value accessor cannot
        // let that C++ exception unwind across its ABI, so complete the same
        // recompute without raising the HOC-level diagnostic.
        nrn_area_ri_no_diam_error(sec);
    }
    Node* const node = node_exact(sec, x);
    for (auto prop = node->prop; prop; prop = prop->next) {
        if (prop->_type == MORPHOLOGY) {
            return prop->param(0);
        }
    }
    return 0.0;
}

int nrn_segment_node_index(Section* const sec, const double x) {
    if (!sec || !sec->prop) {
        return -1;
    }
    return node_exact(sec, x)->v_node_index;
}

int nrn_segment_mechanisms(Section* const sec,
                           const double x,
                           Symbol** const mechanisms,
                           const int max) {
    // Same x rule as nrn_segment_nmodlrandom_get; NaN would index past the node array.
    if (!sec || !nrn_section_is_active(sec) || !(x >= 0.0 && x <= 1.0)) {
        return -1;
    }
    // The node's property list, head first, as Python's segment iterator walks it.
    int count = 0;
    for (Prop* p = node_exact(sec, x)->prop; p; p = p->next) {
        if (mechanisms && count < max) {
            mechanisms[count] = memb_func[p->_type].sym;
        }
        ++count;
    }
    return count;
}

const size_t* nrn_data_change_counter(void) {
    return &nrn_data_changed;
}

double* nrn_rangevar_ptr_or_null(Symbol* sym, Section* sec, double x) {
    try {
        // Null for every node while nodes are freed or allocated (an nseg
        // change, a deletion), as that can run Python.
        if (nrn_nodes_changing || !sym || sym->type != RANGEVAR || !sec || !sec->prop ||
            !sec->pnode || sec->nnode <= 1 || !(0.0 < x && x < 1.0)) {
            return nullptr;
        }
        Node* const nd = sec->pnode[node_index(sec, x)];
        if (!nd) {
            return nullptr;
        }
        if (sym->u.rng.type == VINDEX) {
            auto handle = nd->v_handle();
            return handle ? static_cast<double*>(handle) : nullptr;
        }
        // diam's writes have side effects; extracellular and fast_imem values
        // and object-dataspace mechanisms are not in the counted storage.
        if (sym->u.rng.type == MORPHOLOGY || sym->u.rng.type == EXTRACELL ||
            sym->u.rng.type == IMEMFAST || sym->subtype == NRNPOINTER || is_array(*sym)) {
            return nullptr;
        }
        Prop* const m = nrn_mechanism(sym->u.rng.type, nd);
        if (!m || m->ob) {
            return nullptr;
        }
        auto handle = m->param_handle_legacy(sym->u.rng.index);
        return handle ? static_cast<double*>(handle) : nullptr;
    } catch (...) {
        return nullptr;
    }
}

double nrn_rangevar_get(Symbol* sym, Section* sec, double x) {
    if (sym->u.rng.type == MORPHOLOGY && sec->recalc_area_) {
        // As HOC's sec.diam(x): derive diam from the 3-d points first if that
        // is pending, without HOC's error for a diam <= 0 (see
        // nrn_segment_diam_get).
        nrn_area_ri_no_diam_error(sec);
    }
    return *nrn_rangepointer(sec, sym, x);
}

namespace {

// After a range-variable write, what HOC assignment and the Python setter do:
// a diam write updates area and 3-d points, an xraxial write recomputes the
// axial terms.
void rangevar_written(Symbol* sym, Section* sec) {
    if (sym->u.rng.type == MORPHOLOGY) {
        diam_changed = 1;
        sec->recalc_area_ = 1;
        nrn_diam_change(sec);
    } else if (sym->u.rng.type == EXTRACELL && sym->u.rng.index == 0) {
        diam_changed = 1;
    }
}
}  // namespace

void nrn_rangevar_set(Symbol* sym, Section* sec, double x, double value) {
    if (sym->u.rng.type == MORPHOLOGY) {
        // After a diam write, nrn_diam_change copies every segment's diam into
        // the section's 3-d points. If the segment diameters are still waiting
        // to be derived from those points (recalc_area_, e.g. right after
        // pt3dadd), the other segments hold stale values, such as the 500 µm
        // default, which would overwrite the points' own diameters. So first
        // derive them from the points.
        if (sec->recalc_area_ && sec->npt3d) {
            nrn_area_ri_no_diam_error(sec);
        }
    }
    *nrn_rangepointer(sec, sym, x) = value;
    rangevar_written(sym, sec);
}

void nrn_rangevar_push(Symbol* sym, Section* sec, double x) {
    hoc_push(nrn_rangepointer(sec, sym, x));
}

namespace {
// Locate element `index` of a range variable at x, as NEURON's Python module
// does (nrnpy_rangepointer takes the array index directly, where
// nrn_rangepointer reads it from the interpreter stack). Returns nullptr and
// writes a message instead of raising a HOC error. The handle is invalid on
// failure. Without derive_diam, a diam still waiting to be derived from the 3-d
// points is left as it is, as a Python _ref_diam leaves it.
neuron::container::data_handle<double> rangevar_handle(Symbol* sym,
                                                       Section* sec,
                                                       double x,
                                                       int index,
                                                       char* error_msg,
                                                       size_t error_msg_size,
                                                       bool derive_diam = true) {
    auto fail = [&](const std::string& message) -> neuron::container::data_handle<double> {
        if (error_msg && error_msg_size) {
            std::strncpy(error_msg, message.c_str(), error_msg_size - 1);
            error_msg[error_msg_size - 1] = '\0';
        }
        return {};
    };
    if (!sym || sym->type != RANGEVAR) {
        return fail("not a range variable");
    }
    if (!sec || !sec->prop) {
        return fail("section was deleted");
    }
    if (!(x >= 0.0 && x <= 1.0)) {
        return fail("x must be in [0, 1]");
    }
    int const length = is_array(*sym) ? sym->arayinfo->sub[0] : 1;
    if (index < 0 || index >= length) {
        return fail(std::string(sym->name) + ": index out of range");
    }
    if (sym->u.rng.type == EXTRACELL) {
        // nrnpy_rangepointer ignores the index for extracellular arrays.
        if (double* pd = nrn_vext_pd(sym, index, node_ptr(sec, x, nullptr))) {
            return neuron::container::data_handle<double>{pd};
        }
    }
    int err = 0;
    auto const handle = nrnpy_rangepointer(sec, sym, x, &err, index);
    if (handle.is_invalid_handle()) {
        if (sym->u.rng.type == IMEMFAST) {
            return fail("i_membrane_ needs cvode.use_fast_imem(1)");
        }
        if (err == 2) {
            return fail(std::string(sym->name) + ": POINTER is not set");
        }
        return fail(std::string(sym->name) + ": mechanism is not inserted at this location");
    }
    if (!handle.holds<double*>()) {
        return fail(std::string(sym->name) + ": opaque pointer has no numeric value");
    }
    if (derive_diam && sym->u.rng.type == MORPHOLOGY && sec->recalc_area_) {
        nrn_area_ri(sec);
    }
    return neuron::container::data_handle<double>(handle);
}

double* rangevar_element(Symbol* sym,
                         Section* sec,
                         double x,
                         int index,
                         char* error_msg,
                         size_t error_msg_size) {
    auto handle = rangevar_handle(sym, sec, x, index, error_msg, error_msg_size);
    return handle ? static_cast<double*>(handle) : nullptr;
}
}  // namespace

int nrn_rangevar_get_nothrow(Symbol* sym,
                             Section* sec,
                             double x,
                             int index,
                             double* value,
                             char* error_msg,
                             size_t error_msg_size) {
    if (error_msg && error_msg_size) {
        error_msg[0] = '\0';
    }
    try {
        double* pd = rangevar_element(sym, sec, x, index, error_msg, error_msg_size);
        if (!pd) {
            return 1;
        }
        if (value) {
            *value = *pd;
        }
        return 0;
    } catch (const std::exception& e) {
        if (error_msg && error_msg_size) {
            std::strncpy(error_msg, e.what(), error_msg_size - 1);
            error_msg[error_msg_size - 1] = '\0';
        }
        return 1;
    }
}

double nrn_rangevar_get_or_nan(Symbol* sym, Section* sec, double x) {
    constexpr double nan = std::numeric_limits<double>::quiet_NaN();
    try {
        if (!sym || sym->type != RANGEVAR || !sec || !sec->prop || !(x >= 0.0 && x <= 1.0)) {
            return nan;
        }
        if (sym->u.rng.type == VINDEX) {
            return node_ptr(sec, x, nullptr)->v();
        }
        if (sym->u.rng.type == MORPHOLOGY && sec->recalc_area_) {
            // As nrn_segment_diam_get: recompute diam from 3-d points without
            // the HOC error (and its object-stack reset) for a diam <= 0.
            nrn_area_ri_no_diam_error(sec);
        }
        // Unset or opaque POINTERs, a mechanism not inserted at x and
        // i_membrane_ without fast_imem all give a handle that holds no double*.
        int err = 0;
        auto const handle = nrnpy_rangepointer(sec, sym, x, &err, 0);
        double* const pd = handle.holds<double*>() ? handle.get<double*>() : nullptr;
        return pd ? *pd : nan;
    } catch (...) {
        return nan;
    }
}

size_t nrn_kschan_symbol_changes(void) {
    return nrn_kschan_symbols_changed;
}

int nrn_rangevar_set_nothrow(Symbol* sym,
                             Section* sec,
                             double x,
                             int index,
                             double value,
                             char* error_msg,
                             size_t error_msg_size) {
    if (error_msg && error_msg_size) {
        error_msg[0] = '\0';
    }
    try {
        double* pd = rangevar_element(sym, sec, x, index, error_msg, error_msg_size);
        if (!pd) {
            return 1;
        }
        *pd = value;
        rangevar_written(sym, sec);
        return 0;
    } catch (const std::exception& e) {
        if (error_msg && error_msg_size) {
            std::strncpy(error_msg, e.what(), error_msg_size - 1);
            error_msg[error_msg_size - 1] = '\0';
        }
        return 1;
    }
}

namespace {
// The parent's node at sec's connected end, found as nrn_parent_info does,
// from the parent's current nodes and without changing anything. While the
// parent's nseg change frees its old nodes, sec->parentnode can be one of them.
Node* current_parent_node(Section* sec) {
    for (Section* psec = sec->parentsec; psec; sec = psec, psec = sec->parentsec) {
        if (!psec->prop) {
            return nullptr;
        }
        double const x = nrn_connection_position(sec);
        if (x != nrn_section_orientation(psec)) {
            if (!psec->pnode) {
                return nullptr;
            }
            return (x == 0.0 || x == 1.0) ? psec->pnode[psec->nnode - 1]
                                          : psec->pnode[node_index(psec, x)];
        }
    }
    return sec->parentnode;
}
}  // namespace

int nrn_rangevar_set_all(Symbol* sym,
                         Section* sec,
                         double value,
                         char* error_msg,
                         size_t error_msg_size) {
    if (error_msg && error_msg_size) {
        error_msg[0] = '\0';
    }
    auto fail = [&](const std::string& message) {
        if (error_msg && error_msg_size) {
            std::strncpy(error_msg, message.c_str(), error_msg_size - 1);
            error_msg[error_msg_size - 1] = '\0';
        }
        return 1;
    };
    try {
        if (!sym || sym->type != RANGEVAR) {
            return fail("not a range variable");
        }
        if (!sec || !sec->prop) {
            return fail("section was deleted");
        }
        if (is_array(*sym)) {
            return fail(std::string(sym->name) + ": missing index");
        }
        int const type = sym->u.rng.type;
        if (type == IMEMFAST) {
            // nrn_rangeconst would raise a HOC error.
            return fail("i_membrane_ cannot be assigned a value");
        }
        if (type == MORPHOLOGY && !can_change_morph(sec)) {
            // nrn_rangeconst would write nothing.
            return fail("diam cannot be changed while pt3dconst is set");
        }
        // Check every node nrn_rangeconst writes before it writes any: it
        // raises a HOC error at the first segment it cannot write. A node is
        // null while an nseg change with keep_nseg_parm(0) frees the nodes one
        // by one, which can run Python.
        if (!sec->pnode) {
            return fail("the section's nodes are being changed");
        }
        for (int i = 0; i < sec->nnode; ++i) {
            if (!sec->pnode[i]) {
                return fail("the section's nodes are being changed");
            }
        }
        if (type == VINDEX) {
            // v is also written at the connected end, a node of the parent. As
            // node_ptr does, set up the topology first if it is pending.
            if (tree_changed) {
                setup_topology();
            }
            if (!sec->parentnode || sec->parentnode != current_parent_node(sec)) {
                return fail("the parent's nodes are being changed");
            }
        } else {
            for (int i = 0; i < sec->nnode - 1; ++i) {
                int err = 0;
                auto const handle = nrnpy_dprop(sym, 0, sec, i, &err);
                if (handle.is_invalid_handle()) {
                    return fail(std::string(sym->name) +
                                (err == 2 ? ": POINTER is not set in every segment"
                                          : ": mechanism is not inserted in every segment"));
                }
                if (!handle.holds<double*>()) {
                    return fail(std::string(sym->name) + ": opaque pointer has no numeric value");
                }
            }
        }
        // As HOC's sec.name = value: the geometry is not brought up to date
        // first (that can fail for a diam <= 0), since every segment is written.
        double d = value;
        nrn_rangeconst(sec,
                       sym,
                       neuron::container::data_handle<double>{neuron::container::do_not_search, &d},
                       0);
        return 0;
    } catch (const std::exception& e) {
        return fail(e.what());
    }
}

int nrn_rangevar_push_nothrow(Symbol* sym,
                              Section* sec,
                              double x,
                              int index,
                              char* error_msg,
                              size_t error_msg_size) {
    if (error_msg && error_msg_size) {
        error_msg[0] = '\0';
    }
    try {
        auto handle = rangevar_handle(sym, sec, x, index, error_msg, error_msg_size);
        if (!handle) {
            return 1;
        }
        hoc_push(std::move(handle));
        return 0;
    } catch (const std::exception& e) {
        if (error_msg && error_msg_size) {
            std::strncpy(error_msg, e.what(), error_msg_size - 1);
            error_msg[error_msg_size - 1] = '\0';
        }
        return 1;
    }
}

int nrn_rangevar_handle_str(Symbol* sym,
                            Section* sec,
                            double x,
                            int index,
                            char* buf,
                            size_t size) {
    if (buf && size) {
        buf[0] = '\0';
    }
    try {
        auto handle = rangevar_handle(sym, sec, x, index, buf, size);
        if (!handle) {
            return -1;
        }
        // The text Python's interface prints for a reference, e.g.
        // data_handle<double>{Node::field::Voltage row=0/2 val=-65}.
        std::ostringstream os;
        os << handle;
        auto const text = os.str();
        if (buf && size) {
            std::snprintf(buf, size, "%s", text.c_str());
        }
        return static_cast<int>(text.size());
    } catch (const std::exception& e) {
        if (buf && size) {
            std::snprintf(buf, size, "%s", e.what());
        }
        return -1;
    }
}

Object* nrn_segment_nmodlrandom_get(Section* sec, double x, Symbol* sym) {
    if (!sec || !nrn_section_is_active(sec) || !(x >= 0.0 && x <= 1.0) || !sym ||
        sym->type != RANGEOBJ || sym->subtype != NMODLRANDOM) {
        return nullptr;
    }
    Prop* prop = nrn_mechanism(sym->u.rng.type, node_exact(sec, x));
    if (!prop) {
        return nullptr;
    }
    Object* obj = nrn_nmodlrandom_wrap(prop, sym);
    hoc_obj_ref(obj);
    return obj;
}

Object* nrn_pntproc_nmodlrandom_get(Object* point_process, Symbol* sym) {
    if (!point_process || !point_process->ctemplate || !point_process->ctemplate->is_point_ ||
        !sym || sym->type != RANGEOBJ || sym->subtype != NMODLRANDOM ||
        hoc_table_lookup(sym->name, point_process->ctemplate->symtable) != sym) {
        return nullptr;
    }
    auto* pnt = ob2pntproc_0(point_process);
    if (!pnt || !pnt->prop) {
        return nullptr;
    }
    Object* obj = nrn_pntproc_nmodlrandom_wrap(pnt, sym);
    hoc_obj_ref(obj);
    return obj;
}

int nrn_setpointer_pop(Symbol* pointer_sym,
                       Section* sec,
                       double x,
                       char* error_msg,
                       size_t error_msg_size) {
    if (error_msg && error_msg_size > 0) {
        error_msg[0] = '\0';
    }
    auto fail = [&](const char* msg) {
        if (error_msg && error_msg_size > 0) {
            std::snprintf(error_msg, error_msg_size, "%s", msg);
        }
        return 1;
    };
    // The source pointer is whatever the caller pushed (e.g. via
    // nrn_rangevar_push), which reuses every existing way of obtaining one. Pop
    // it first, before the validations below, so the stack stays balanced even
    // on the error paths. It is the same data handle a dparam slot holds.
    neuron::container::data_handle<double> src = hoc_pop_handle<double>();
    // Only a mechanism POINTER range variable can be a setpointer target; the
    // slot it wires lives in the mechanism's dparam array (mirrors the guard in
    // nrn_pointer_assign / nrnpy_nrn.cpp).
    if (!pointer_sym || pointer_sym->type != RANGEVAR || pointer_sym->subtype != NRNPOINTER) {
        return fail("target is not a POINTER range variable");
    }
    // Locate the mechanism instance that owns this POINTER at (sec, x).
    Node* const nd = node_exact(sec, x);
    Prop* prop = nullptr;
    for (Prop* p = nd->prop; p; p = p->next) {
        if (p->_type == pointer_sym->u.rng.type) {
            prop = p;
            break;
        }
    }
    if (!prop) {
        return fail("the POINTER's mechanism is not present at the target segment");
    }
    // Wire the POINTER to the popped source handle (stable across data
    // permutation), the same assignment nrn_pointer_assign performs without the
    // PyObject* source.
    prop->dparam[pointer_sym->u.rng.index] = src;
    return 0;
}

int nrn_pp_setpointer_pop(Object* pp, const char* name, char* error_msg, size_t error_msg_size) {
    if (error_msg && error_msg_size > 0) {
        error_msg[0] = '\0';
    }
    auto fail = [&](const char* msg) {
        if (error_msg && error_msg_size > 0) {
            std::snprintf(error_msg, error_msg_size, "%s", msg);
        }
        return 1;
    };
    // Pop the source first (as nrn_setpointer_pop does) so the stack stays
    // balanced on every error path below. It is the same data handle a dparam
    // slot holds, obtained any way the stack supports (nrn_rangevar_push,
    // nrn_property_push, ...).
    neuron::container::data_handle<double> src = hoc_pop_handle<double>();
    // A point process is addressed by its instance object, not by (sec, x):
    // several point processes may share one location, so the segment alone
    // cannot say which instance owns the POINTER slot. This is the difference
    // from nrn_setpointer_pop, whose (sec, x) uniquely identifies the single
    // density-mechanism instance at a segment.
    if (!pp || !pp->ctemplate || !pp->ctemplate->is_point_) {
        return fail("object is not a point process");
    }
    // Resolve the POINTER by name in the point process's own symbol table, the
    // same lookup nrn_property_get uses (bare name, e.g. "vgap").
    Symbol* pointer_sym = hoc_table_lookup(name, pp->ctemplate->symtable);
    if (!pointer_sym || pointer_sym->type != RANGEVAR || pointer_sym->subtype != NRNPOINTER) {
        return fail("target is not a POINTER variable of this point process");
    }
    auto* const pnt = ob2pntproc_0(pp);
    if (!pnt || !pnt->prop) {
        return fail("point process is not located in a section");
    }
    // Wire the POINTER to the popped source handle -- the same slot assignment
    // nrn_setpointer_pop and nrn_pointer_assign perform, minus the PyObject*.
    pnt->prop->dparam[pointer_sym->u.rng.index] = src;
    return 0;
}

nrn_Item* nrn_allsec(void) {
    return static_cast<nrn_Item*>(section_list);
}

nrn_Item* nrn_sectionlist_data(const Object* obj) {
    // TODO: verify the obj is in fact a SectionList
    return (nrn_Item*) obj->u.this_pointer;
}

Section* nrn_section_parent(Section* sec) {
    // The section sec is connected to (SectionRef.parent), or NULL if sec is a
    // root. This is the raw connectivity; nrn_section_trueparent additionally
    // walks through parents joined at their 0 end.
    if (!sec) {
        return nullptr;
    }
    return sec->parentsec;
}

Section* nrn_section_trueparent(Section* sec) {
    // SectionRef.trueparent: the parent, except that a section connected to the
    // 0 end of its parent shares that parent's true parent, so the walk climbs
    // until the connection is not at the beginning. NULL if there is none.
    if (!sec) {
        return nullptr;
    }
    return nrn_trueparent(sec);
}

Section* nrn_section_child(Section* sec) {
    // First child connected to sec, or NULL if it has none. Walk the rest with
    // nrn_section_sibling; the order matches SectionRef.child[i].
    if (!sec) {
        return nullptr;
    }
    return sec->child;
}

Section* nrn_section_sibling(Section* sec) {
    // Next section sharing sec's parent, or NULL. With nrn_section_child this
    // iterates every child of a section:
    //   for (Section* c = nrn_section_child(p); c; c = nrn_section_sibling(c))
    if (!sec) {
        return nullptr;
    }
    return sec->sibling;
}

int nrn_sectionlist_to_array(nrn_Item* sl, Section** buf, int maxlen) {
    // Snapshot a section list (from nrn_allsec() or nrn_sectionlist_data(obj))
    // into buf in a single call -- the batched form of the section-list
    // iterator, which crosses the API boundary once per section. Building a
    // section array this way (an allsec gather, rebuilt whenever the topology
    // changes) becomes one crossing instead of one per section. The list is a
    // circular doubly-linked list of hoc_Item with sl as the sentinel, so walk
    // from sl->next back around to sl. Semi-deleted sections (no Section, or a
    // freed prop) are skipped, matching SectionListIterator; read-only, it does
    // not prune them.
    //
    // Fills up to maxlen entries and returns the TOTAL number of live sections,
    // which may exceed maxlen when buf is too small. Call with buf=NULL and
    // maxlen=0 to obtain just the count in one pass. Detecting whether a cached
    // snapshot has gone stale is a separate matter -- watch structure_change_cnt.
    if (!sl) {
        return 0;
    }
    int total = 0;
    for (hoc_Item* q = sl->next; q && q != sl; q = q->next) {
        Section* sec = q->element.sec;
        if (sec && sec->prop != nullptr) {
            if (buf && total < maxlen) {
                buf[total] = sec;
            }
            ++total;
        }
    }
    return total;
}

/****************************************
 * Functions, objects, and the stack
 ****************************************/

Symbol* nrn_symbol(char const* const name) {
    return hoc_lookup(name);
}

int nrn_symbol_type(const Symbol* sym) {
    // TODO: these types are in parse.hpp and are not the same between versions,
    // so we really should wrap
    return sym->type;
}

int nrn_symbol_subtype(const Symbol* sym) {
    return sym->subtype;
}

double* nrn_symbol_dataptr(const Symbol* sym) {
    // Only a scalar/array VAR has a real double* to hand back. Anything else --
    // a function (e.g. finitialize), an object, a string, a template (all with
    // type != VAR), or a section-level property (USERPROPERTY: nseg/L/Ra/
    // rallbranch, whose u member is a {membrane type, index} pair, not a
    // pointer) -- has no dataptr, so return nullptr instead of a reinterpreted
    // union member that the caller would dereference as garbage.
    if (!sym || sym->type != VAR) {
        return nullptr;
    }
    switch (sym->subtype) {
    case NOTUSER:
        // A NOTUSER runtime scalar (created in HOC by e.g. `x = 42`) does not
        // store its value at sym->u.pval -- for that subtype the union member
        // holds an object-data offset, not a pointer. The real storage is in
        // the top-level object-data array (see the NOTUSER branch of eval() in
        // oc/code.cpp, which reads *OPVAL(sym) ==
        // *hoc_top_level_data[sym->u.oboff].pval). Return that address so the
        // result is a dereferenceable double*, as the name promises.
        return hoc_top_level_data[sym->u.oboff].pval;
    case USERPROPERTY:
        return nullptr;
    default:
        // USERDOUBLE built-ins such as `t`, plus the typed USERINT/USERFLOAT
        // scalars whose storage aliases sym->u.pval (callers cast as needed).
        return sym->u.pval;
    }
}

Object* nrn_symbol_object_get(const Symbol* sym) {
    // A top-level objref (`objref o`) stores its Object* in the top-level
    // object-data array, not at sym->u.pval. Returns the bound object, or NULL
    // if the objref is nil or `sym` is not an objref. The object is returned
    // borrowed (its reference count is not incremented); call nrn_object_ref to
    // retain it past the next assignment to this objref.
    if (!sym || sym->type != OBJECTVAR) {
        return nullptr;
    }
    return hoc_top_level_data[sym->u.oboff].pobj[0];
}

bool nrn_symbol_object_set(Symbol* sym, Object* obj) {
    // Bind `obj` to a top-level objref, following HOC's assignment refcount
    // rules (hoc_obj_set): retain the new object, then release the previously
    // bound one. Retaining first keeps `obj` alive when the old object holds its
    // only reference (self-assignment, or an element or member of the old
    // object). A NULL obj clears the objref (makes it nil). Returns true on
    // success, false if `sym` is not an objref.
    if (!sym || sym->type != OBJECTVAR) {
        return false;
    }
    Object** cell = hoc_top_level_data[sym->u.oboff].pobj;
    if (*cell == obj) {  // `o = o` is a no-op in HOC too
        return true;
    }
    hoc_obj_ref(obj);        // NULL-safe
    hoc_dec_refcount(cell);  // unref the old content and NULL the cell
    *cell = obj;
    return true;
}

const char* nrn_symbol_str_get(const Symbol* sym) {
    // A top-level strdef (`strdef s`) stores its char* in the top-level
    // object-data array. Returns the string, or NULL if `sym` is not a strdef.
    if (!sym || sym->type != STRING) {
        return nullptr;
    }
    return hoc_top_level_data[sym->u.oboff].ppstr[0];
}

bool nrn_symbol_str_set(Symbol* sym, const char* value) {
    // Copy `value` into a top-level strdef's storage (freeing the previous
    // string), via the same helper HOC string assignment uses. Returns true on
    // success, false if `sym` is not a strdef.
    if (!sym || sym->type != STRING) {
        return false;
    }
    hoc_assign_str(hoc_top_level_data[sym->u.oboff].ppstr, value);
    return true;
}

bool nrn_symbol_is_array(const Symbol* sym) {
    return sym->arayinfo != nullptr;
}

bool nrn_symbol_is_public(const Symbol* sym) {
    // 0 is private and 2 is `external`, a link to a top-level symbol.
    return sym && sym->cpublic == 1;
}

void nrn_symbol_push(Symbol* sym) {
    hoc_pushpx(sym->u.pval);
}

Symbol* nrn_symbol_pop(void) {
    // Pop a Symbol (a STACK_IS_SYM entry) off the interpreter stack. Interpreter
    // frames for object-component access (e.g. reading or assigning pyobj.attr)
    // carry the attribute's Symbol on the stack; a binding that unwinds such a
    // frame needs to pop it. Public counterpart to the internal hoc_spop.
    return hoc_spop();
}

void nrn_double_push(double val) {
    hoc_pushx(val);
}

double nrn_double_pop(void) {
    return hoc_xpop();
}

void nrn_double_ptr_push(double* addr) {
    hoc_pushpx(addr);
}

double* nrn_double_ptr_pop(void) {
    return hoc_pxpop();
}

nrn_DoubleHandle* nrn_double_handle_new(Symbol* sym, Section* sec, double x, int index) {
    try {
        // Code that freeing or allocating nodes runs (a Python finalizer, a
        // mechanism's init) gets NULL for every node.
        if (nrn_nodes_changing || !sec || !sec->prop || !sec->pnode || !(x >= 0.0 && x <= 1.0)) {
            return nullptr;
        }
        // An init that raised an error leaves a section with nodes missing.
        if (!sec->pnode[node_index(sec, x)]) {
            return nullptr;
        }
        auto handle = rangevar_handle(sym, sec, x, index, nullptr, 0, false);
        return handle ? new (std::nothrow) nrn_DoubleHandle{std::move(handle)} : nullptr;
    } catch (...) {
        return nullptr;
    }
}

double* nrn_double_handle_ptr(nrn_DoubleHandle* h) {
    return h ? static_cast<double*>(h->handle) : nullptr;
}

bool nrn_double_handle_push(nrn_DoubleHandle* h) {
    // Check for a full stack here: the HOC error hoc_push raises for it resets the interpreter.
    if (!h || !static_cast<double*>(h->handle) || hoc_stack_size() >= hoc_nstack) {
        return false;
    }
    hoc_push(h->handle);
    return true;
}

void nrn_double_handle_free(nrn_DoubleHandle* h) {
    delete h;
}

void nrn_str_push(char** str) {
    hoc_pushstr(str);
}

char** nrn_str_pop(void) {
    return hoc_strpop();
}

void nrn_int_push(int i) {
    hoc_pushi(i);
}

int nrn_int_pop(void) {
    if (hoc_stack_type_is_ndim()) {
        return hoc_pop_ndim();
    }
    return hoc_ipop();
}

void nrn_object_push(Object* obj) {
    hoc_push_object(obj);
}

void nrn_object_ptr_push(Object** obj_ref) {
    // Push a writable object-reference slot (the out-parameter form of
    // nrn_object_push). When a callee assigns to the corresponding $oN arg,
    // hoc assigns through this slot, updating *obj_ref in place. Unlike
    // nrn_object_push, which pushes an object by value, this exposes the
    // h.ref(obj) idiom (a callee that writes back into the caller's objref).
    // Named for the pointer it pushes (cf. nrn_double_ptr_push); the "ref" in
    // nrn_object_ref/unref is reference counting, a different concept.
    hoc_pushobj(obj_ref);
}

Object* nrn_object_pop(void) {
    // Returns NULL for a nil object reference (an unset objref) rather than
    // crashing: the ref-count bump that hands back a reference would otherwise
    // dereference NULL. This matters when unwinding a stack that may carry a nil
    // object -- e.g. the HOC-to-Python write-back path, where an objref RHS can
    // be nil. A non-NULL result is reference-counted and should be unref'd
    // (nrn_object_unref) when no longer needed.
    Object** obptr = hoc_objpop();
    Object* ob = *obptr;
    if (ob) {
        ob->refcount++;
    }
    hoc_tobj_unref(obptr);
    return ob;
}

nrn_stack_types_t nrn_stack_type(void) {
    // An array-dimension marker is a distinct stack entry that core does not
    // classify; nrn_int_pop consumes it, so report it as an integer.
    if (hoc_stack_type_is_ndim()) {
        return STACK_IS_INT;
    }
    switch (hoc_stack_type()) {
    case STRING:
        return STACK_IS_STR;
    case VAR:
        return STACK_IS_VAR;
    case NUMBER:
        return STACK_IS_NUM;
    case OBJECTVAR:
        return STACK_IS_OBJVAR;
    case OBJECTTMP:
        return STACK_IS_OBJTMP;
    case USERINT:
        return STACK_IS_INT;
    case SYMBOL:
        return STACK_IS_SYM;
    }
    return STACK_UNKNOWN;
}

char const* nrn_stack_type_name(nrn_stack_types_t id) {
    switch (id) {
    case STACK_IS_STR:
        return "STRING";
    case STACK_IS_VAR:
        return "VAR";
    case STACK_IS_NUM:
        return "NUMBER";
    case STACK_IS_OBJVAR:
        return "OBJECTVAR";
    case STACK_IS_OBJTMP:
        return "OBJECTTMP";
    case STACK_IS_INT:
        return "INT";
    case STACK_IS_SYM:
        return "SYMBOL";
    default:
        return "UNKNOWN";
    }
}

Object* nrn_object_new(Symbol* sym, int narg) {
    return hoc_newobj1(sym, narg);
}

Object* nrn_object_new_wrap(Symbol* sym, void* cpp_object) {
    // Wrap an existing C++ payload as a HOC Object of the class `sym` (which
    // must be a C++/CPLUSOBJECT template). Unlike nrn_object_new, which runs the
    // HOC constructor and pulls arguments off the stack, this backs the new
    // object directly with `cpp_object`, stored as its this_pointer. Pass
    // nullptr to construct an unbacked instance to fill in later. The returned
    // object has refcount 0; ref it (nrn_object_ref) to keep it alive.
    return hoc_new_object(sym, cpp_object);
}

int nrn_object_new_nothrow(Symbol* sym,
                           int narg,
                           Object** result,
                           char* error_msg,
                           size_t error_msg_size) {
    // Like nrn_object_new, but a HOC constructor error (bad arguments, a failing
    // INITIAL, etc.) is caught and reported instead of thrown, so a non-C++
    // caller (ctypes, MATLAB, ...) does not have a C++ exception propagate
    // across the FFI boundary. On success returns 0 with *result set; on error
    // returns nonzero with *result NULL and error_msg populated.
    Object* object{};
    bool const ok = nrn_nothrow([&] { object = OcJump::newobj_throw_on_exception(sym, narg); },
                                error_msg,
                                error_msg_size);
    if (result) {
        *result = object;
    }
    return !ok;
}

Symbol* nrn_method_symbol(const Object* obj, char const* const name) {
    return hoc_table_lookup(name, obj->ctemplate->symtable);
}

void nrn_method_call(Object* obj, Symbol* method_sym, int narg) {
    OcJump::execute_throw_on_exception(obj, method_sym, narg);
}

void nrn_function_call(Symbol* sym, int narg) {
    // NOTE: this differs from hoc_call_func in that the response remains on the
    // stack
    OcJump::execute_throw_on_exception(sym, narg);
}

static bool call_method(Object* obj,
                        Symbol* method_sym,
                        int narg,
                        char* error_msg,
                        size_t error_msg_size,
                        HocReturnType* type) {
    // obj may not outlive the call.
    bool const builtin = obj->ctemplate->id <= hoc_max_builtin_class_id;
    auto const outer = hoc_return_type_code;
    if (type) {
        hoc_return_type_code = HocReturnType::floating;
    }
    bool const ok = nrn_nothrow([&] { OcJump::execute_throw_on_exception(obj, method_sym, narg); },
                                error_msg,
                                error_msg_size);
    if (type) {
        // After a method in HOC it is of what that called.
        *type = builtin ? hoc_return_type_code : HocReturnType::floating;
        hoc_return_type_code = outer;
    }
    // Release the temporary object HOC kept alive during the call (hoc_pop_defer),
    // as the Python binding does after each call; the result has its own reference.
    hoc_unref_defer();
    return ok;
}

int nrn_method_call_nothrow(Object* obj,
                            Symbol* method_sym,
                            int narg,
                            char* error_msg,
                            size_t error_msg_size) {
    // hoc_return_type_code stays as the method set it, for a caller that reads it.
    return !call_method(obj, method_sym, narg, error_msg, error_msg_size, nullptr);
}

int nrn_function_call_nothrow(Symbol* sym, int narg, char* error_msg, size_t error_msg_size) {
    bool const ok = nrn_nothrow([&] { OcJump::execute_throw_on_exception(sym, narg); },
                                error_msg,
                                error_msg_size);
    // Release the temporary object HOC kept alive during the call (hoc_pop_defer),
    // as the Python binding does after each call; the result has its own reference.
    hoc_unref_defer();
    return !ok;
}

void nrn_object_ref(Object* obj) {
    obj->refcount++;
}

void nrn_object_unref(Object* obj) {
    // Deleting the object can run HOC, and Python: a template's unref() procedure. There is nobody
    // to raise its error in, and it has been printed.
    nrn_nothrow([&] {
        OcJump::fpycall(
            [](void* o, void*) -> void* {
                hoc_obj_unref(static_cast<Object*>(o));
                hoc_unref_defer();
                return nullptr;
            },
            obj,
            nullptr);
    });
}

char const* nrn_class_name(const Object* obj) {
    return obj->ctemplate->sym->name;
}

bool nrn_prop_exists(const Object* obj) {
    return ob2pntproc_0(const_cast<Object*>(obj))->prop;
}

double nrn_distance(Section* sec0, double x0, Section* sec1, double x1) {
    Node* node0 = node_exact(sec0, x0);
    Node* node1 = node_exact(sec1, x1);
    Section* dummy_sec = nullptr;
    Node* dummy_node = nullptr;
    return topol_distance(sec0, node0, sec1, node1, &dummy_sec, &dummy_node);
}

/****************************************
 * Plot Shape
 ****************************************/

ShapePlotInterface* nrn_get_plotshape_interface(Object* ps) {
    // The object is one of two classes, and a ShapePlot's interface is not its first base.
    void* that = ps->u.this_pointer;
#if HAVE_IV
    if (hoc_usegui) {
        return static_cast<ShapePlot*>(that);
    }
#endif
    return static_cast<ShapePlotData*>(that);
}

Object* nrn_get_plotshape_section_list(ShapePlotInterface* spi) {
    return spi->neuron_section_list();
}

const char* nrn_get_plotshape_varname(ShapePlotInterface* spi) {
    return spi->varname();
}

float nrn_get_plotshape_low(ShapePlotInterface* spi) {
    return spi->low();
}

float nrn_get_plotshape_high(ShapePlotInterface* spi) {
    return spi->high();
}

/****************************************
 * Miscellaneous
 ****************************************/
int nrn_hoc_call(char const* const command) {
    return hoc_oc(command);
}

SectionListIterator::SectionListIterator(nrn_Item* my_sectionlist)
    : initial(my_sectionlist)
    , current(my_sectionlist->next) {}

Section* SectionListIterator::next() {
    if (!current) {
        return nullptr;
    }

    Section* sec = nullptr;
    while (current != initial) {
        // Save next pointer before possibly deleting current
        auto* q = current;
        current = current->next;
        sec = q->element.sec;

        // Check if the section is still valid
        if (!sec || sec->prop == nullptr) {
            // Drop the item and the list's reference to its section, as forall does
            hoc_l_delete(q);
            if (sec) {
                section_unref(sec);
            }
            continue;  // Try next
        }

        return sec;
    }

    return nullptr;
}

int SectionListIterator::done(void) const {
    if (initial == current) {
        return 1;
    }
    return 0;
}

SymbolTableIterator::SymbolTableIterator(Symlist* list)
    : current(list->first) {}

Symbol* SymbolTableIterator::next(void) {
    Symbol* result = current;
    current = current->next;
    return result;
}

int SymbolTableIterator::done(void) const {
    if (!current) {
        return 1;
    }
    return 0;
}

// copy semantics isn't great, but only two data items
// and is cleaner to use in a for loop than having to free memory at the end
SectionListIterator* nrn_sectionlist_iterator_new(nrn_Item* my_sectionlist) {
    return new SectionListIterator(my_sectionlist);
}

void nrn_sectionlist_iterator_free(SectionListIterator* sl) {
    delete sl;
}

Section* nrn_sectionlist_iterator_next(SectionListIterator* sl) {
    return sl->next();
}

int nrn_sectionlist_iterator_done(SectionListIterator* sl) {
    return sl->done();
}

SymbolTableIterator* nrn_symbol_table_iterator_new(Symlist* my_symbol_table) {
    return new SymbolTableIterator(my_symbol_table);
}

void nrn_symbol_table_iterator_free(SymbolTableIterator* st) {
    delete st;
}

Symbol* nrn_symbol_table_iterator_next(SymbolTableIterator* st) {
    return st->next();
}

int nrn_symbol_table_iterator_done(SymbolTableIterator* st) {
    return st->done();
}

int nrn_vector_capacity(const Object* vec) {
    // TODO: throw exception if vec is not a Vector
    return vector_capacity((IvocVect*) vec->u.this_pointer);
}

double* nrn_vector_data(Object* vec) {
    // TODO: throw exception if vec is not a Vector
    return vector_vec((IvocVect*) vec->u.this_pointer);
}

const size_t* nrn_vector_change_counter(Object* vec) {
    // TODO: throw exception if vec is not a Vector
    return &static_cast<IvocVect*>(vec->u.this_pointer)->changes();
}

namespace {
// Classes declared with begintemplate keep their members in the object's
// dataspace; built-in (C++) classes expose them through ctemplate->steer,
// which HOC templates do not have.
bool is_hoc_template(const Object* obj) {
    return !(obj->ctemplate->sym->subtype & (CPLUSOBJECT | JAVAOBJECT));
}

// The symbol of member `name` of a HOC template's object; `data` becomes the
// data it indexes. A name the template declares `external` has no storage in
// the object: its symbol links to the top-level one.
Symbol* template_member(const Object* obj, const char* name, Objectdata*& data) {
    data = obj->u.dataspace;
    Symbol* sym = hoc_table_lookup(name, obj->ctemplate->symtable);
    if (sym && sym->cpublic == 2 && (sym->type == VAR || sym->type == OBJECTVAR)) {
        data = hoc_top_level_data;
        return sym->u.sym;
    }
    return sym;
}

// Element i of a HOC template's double member, public or not (as the Python
// interface allows), or nullptr if `name` is not one or i is out of range.
double* template_var(const Object* obj, const char* name, int i) {
    Objectdata* data;
    Symbol* sym = template_member(obj, name, data);
    if (!sym || sym->type != VAR || i < 0 ||
        static_cast<size_t>(i) >= hoc_total_array_data(sym, data)) {
        return nullptr;
    }
    return data[sym->u.oboff].pval + i;
}

// The slot of a HOC template's objref member, or nullptr if `name` is not one.
Object** template_objref(const Object* obj, const char* name) {
    if (!is_hoc_template(obj)) {
        return nullptr;
    }
    Objectdata* data;
    Symbol* sym = template_member(obj, name, data);
    if (!sym || sym->type != OBJECTVAR) {
        return nullptr;
    }
    return data[sym->u.oboff].pobj;
}
}  // namespace

namespace {
struct steer_request {
    Object* obj;
    Symbol* sym;
    const int* indices;
    int nindex;
    double* result;
};

// What hoc_object_component does for a C++ class variable such as Vector.x or
// Matrix.x: indices, then the array-dimension marker, then the symbol, then the
// class's steer function, which leaves a pointer to the element.
void* steer_element(void* request, void*) {
    auto* r = static_cast<steer_request*>(request);
    for (int k = 0; k < r->nindex; ++k) {
        hoc_pushx(r->indices[k]);
    }
    if (r->nindex) {
        hoc_push_ndim(r->nindex);
    }
    hoc_pushs(r->sym);
    r->obj->ctemplate->steer(r->obj->u.this_pointer);
    r->result = hoc_pxpop();
    return nullptr;
}

// OcJump::fpycall with HOC error messages and the MPI abort on error turned
// off, as hoc_execute1 does, so an error the caller reports itself is neither
// printed nor fatal on more than one rank. Both flags are restored, also after
// an error (hoc_execerror sets hoc_execerror_messages to 1).
void* quiet_fpycall(void* (*f)(void*, void*), void* a) {
    struct restore {
        int messages = std::exchange(hoc_execerror_messages, 0);
        int mpiabort = std::exchange(nrn_mpiabort_on_error_, 0);
        ~restore() {
            hoc_execerror_messages = messages;
            nrn_mpiabort_on_error_ = mpiabort;
        }
    } const saved{};
    return OcJump::fpycall(f, a, nullptr);
}

// Element i of a C++ class variable reached through its steer function. A
// one-dimensional array (Vector.x) needs its index on the stack first, as HOC
// pushes it; a scalar (Pointer.val) keeps the old pointer arithmetic. An array
// with more than one index (Matrix.x) has no element i: nullptr, which the
// callers treat like an invalid point-process handle, as they do an index out of
// range.
double* steered_element(const Object* obj, Symbol* sym, int i) {
    int const nsub = sym->arayinfo ? sym->arayinfo->nsub : 0;
    if (nsub > 1) {
        return nullptr;
    }
    // A one-dimensional steer function (Vector.x, NetCon.weight) sets the array
    // size and then raises a HOC error for an index outside it. Ask for element 0
    // and check i against the size it left in the symbol, so an index out of range
    // raises nothing. What cannot be checked first (an empty array, a freed
    // Pointer) still raises; quiet_fpycall restores the interpreter state and
    // silences the error as hoc_execute1 does: no message, no MPI abort.
    int const first = 0;
    steer_request request{const_cast<Object*>(obj), sym, &first, nsub, nullptr};
    bool failed = false;
    try {
        quiet_fpycall(steer_element, &request);
    } catch (...) {
        failed = true;
    }
    if (failed || (nsub && (i < 0 || i >= sym->arayinfo->sub[0]))) {
        return nullptr;
    }
    return request.result + i;
}
}  // namespace

double nrn_property_get(const Object* obj, const char* name) {
    if (is_hoc_template(obj)) {
        auto const pd = template_var(obj, name, 0);
        return pd ? *pd : std::numeric_limits<double>::quiet_NaN();
    }
    auto sym = hoc_table_lookup(name, obj->ctemplate->symtable);
    if (!obj->ctemplate->is_point_) {
        hoc_pushs(sym);
        // put the pointer for the memory location on the stack
        obj->ctemplate->steer(obj->u.this_pointer);
        return *hoc_pxpop();
    } else {
        auto handle = point_process_pointer(ob2pntproc_0(const_cast<Object*>(obj)), sym, 0);
        return handle ? *handle : std::numeric_limits<double>::quiet_NaN();
    }
}

double nrn_property_array_get(const Object* obj, const char* name, int i) {
    if (is_hoc_template(obj)) {
        auto const pd = template_var(obj, name, i);
        return pd ? *pd : std::numeric_limits<double>::quiet_NaN();
    }
    auto sym = hoc_table_lookup(name, obj->ctemplate->symtable);
    if (!obj->ctemplate->is_point_) {
        auto element = steered_element(obj, sym, i);
        return element ? *element : std::numeric_limits<double>::quiet_NaN();
    } else {
        auto handle = point_process_pointer(ob2pntproc_0(const_cast<Object*>(obj)), sym, i);
        return handle ? *handle : std::numeric_limits<double>::quiet_NaN();
    }
}

void nrn_property_set(Object* obj, const char* name, double value) {
    if (is_hoc_template(obj)) {
        if (auto const pd = template_var(obj, name, 0)) {
            *pd = value;
        }
        return;
    }
    auto sym = hoc_table_lookup(name, obj->ctemplate->symtable);
    if (!obj->ctemplate->is_point_) {
        hoc_pushs(sym);
        // put the pointer for the memory location on the stack
        obj->ctemplate->steer(obj->u.this_pointer);
        *hoc_pxpop() = value;
    } else {
        auto handle = point_process_pointer(ob2pntproc_0(obj), sym, 0);
        if (handle) {
            *handle = value;
        }
    }
}

void nrn_property_array_set(Object* obj, const char* name, int i, double value) {
    if (is_hoc_template(obj)) {
        if (auto const pd = template_var(obj, name, i)) {
            *pd = value;
        }
        return;
    }
    auto sym = hoc_table_lookup(name, obj->ctemplate->symtable);
    if (!obj->ctemplate->is_point_) {
        if (auto element = steered_element(obj, sym, i)) {
            *element = value;
        }
    } else {
        auto handle = point_process_pointer(ob2pntproc_0(obj), sym, i);
        if (handle) {
            *handle = value;
        }
    }
}

void nrn_property_push(Object* obj, const char* name) {
    if (is_hoc_template(obj)) {
        hoc_pushpx(template_var(obj, name, 0));
        return;
    }
    auto sym = hoc_table_lookup(name, obj->ctemplate->symtable);
    if (!obj->ctemplate->is_point_) {
        hoc_pushs(sym);
        // put the pointer for the memory location on the stack
        obj->ctemplate->steer(obj->u.this_pointer);
    } else {
        hoc_push(point_process_pointer(ob2pntproc_0(obj), sym, 0));
    }
}

void nrn_property_array_push(Object* obj, const char* name, int i) {
    if (is_hoc_template(obj)) {
        hoc_pushpx(template_var(obj, name, i));
        return;
    }
    auto sym = hoc_table_lookup(name, obj->ctemplate->symtable);
    if (!obj->ctemplate->is_point_) {
        hoc_pushpx(steered_element(obj, sym, i));
    } else {
        hoc_push(point_process_pointer(ob2pntproc_0(obj), sym, i));
    }
}

bool nrn_property_data_handle_is_valid(const Object* obj, const char* name, int i) {
    if (is_hoc_template(obj)) {
        return template_var(obj, name, i) != nullptr;
    }
    auto sym = hoc_table_lookup(name, obj->ctemplate->symtable);
    if (!obj->ctemplate->is_point_) {
        return steered_element(obj, sym, i) != nullptr;
    }
    return static_cast<bool>(point_process_pointer(ob2pntproc_0(const_cast<Object*>(obj)), sym, i));
}

int nrn_property_element_ptr(Object* obj,
                             const char* name,
                             const int* indices,
                             int nindex,
                             double** ptr,
                             char* error_msg,
                             size_t error_msg_size) {
    auto fail = [&](const char* message) {
        if (error_msg && error_msg_size) {
            std::strncpy(error_msg, message, error_msg_size - 1);
            error_msg[error_msg_size - 1] = '\0';
        }
        return 1;
    };
    if (error_msg && error_msg_size) {
        error_msg[0] = '\0';
    }
    if (!ptr) {
        return fail("ptr is NULL");
    }
    *ptr = nullptr;
    if (!obj || !name || nindex < 0 || (nindex && !indices)) {
        return fail("invalid argument");
    }
    Symbol* sym = hoc_table_lookup(name, obj->ctemplate->symtable);
    if (!sym) {
        return fail("no such property");
    }
    int const nsub = sym->arayinfo ? sym->arayinfo->nsub : 0;
    if (obj->ctemplate->is_point_) {
        // point_process_pointer reads sym->u.rng, which only a RANGEVAR has.
        if (sym->type != RANGEVAR) {
            // A make_pointprocess template keeps its variables in the HOC
            // dataspace, which this function does not reach.
            return fail(is_hoc_template(obj)
                            ? "variables of a make_pointprocess template are not supported"
                            : "not a variable of a point process or of Vector, Matrix or Pointer");
        }
        // Point-process arrays are one-dimensional; a scalar takes no index.
        if (nindex != nsub || nsub > 1) {
            return fail("wrong number of indices");
        }
        int const i = nindex ? indices[0] : 0;
        if (i < 0 || (nsub && i >= sym->arayinfo->sub[0])) {
            return fail("index out of range");
        }
        // Checked here because point_process_pointer raises a HOC error for it.
        auto* const pnt = ob2pntproc_0(obj);
        if (!pnt || !pnt->prop) {
            return fail("point process not located in a section");
        }
        auto handle = point_process_pointer(pnt, sym, i);
        if (!handle) {
            return fail("no data for this property (POINTER not set?)");
        }
        *ptr = &*handle;
        return 0;
    }
    if (!obj->ctemplate->steer || sym->type != VAR) {
        return fail("not a variable of a point process or of Vector, Matrix or Pointer");
    }
    if (nindex != nsub) {
        return fail("wrong number of indices");
    }
    // The steer function raises HOC errors (index out of range, freed Pointer);
    // fpycall restores the interpreter state, including the stack, and rethrows.
    steer_request request{obj, sym, indices, nindex, nullptr};
    try {
        quiet_fpycall(steer_element, &request);
    } catch (const std::exception& e) {
        return fail(e.what());
    } catch (...) {
        return fail("unknown error");
    }
    *ptr = request.result;
    return 0;
}

Object* nrn_property_object_get(const Object* obj, const char* name) {
    // Borrowed, as nrn_symbol_object_get: NULL if the member is nil or `name` is
    // not an objref member of a HOC template.
    Object** cell = template_objref(obj, name);
    return cell ? *cell : nullptr;
}

bool nrn_property_object_set(Object* obj, const char* name, Object* value) {
    // HOC assignment refcount rules, as nrn_symbol_object_set: retain the new
    // object, then release the old one; NULL makes the member nil. Assigning
    // the current value is a no-op, as `a.m = a.m` is. The cell is written
    // before the old object is released: if the old object held the last
    // reference to `obj`, releasing it frees `obj` and its cells, and freeing
    // the cell releases `value` with the other members. `obj` itself is not
    // ref'd or unref'd, so a template's unref() sees the same calls as for HOC.
    Object** cell = template_objref(obj, name);
    if (!cell) {
        return false;
    }
    Object* old = *cell;
    if (old == value) {
        return true;
    }
    hoc_obj_ref(value);  // NULL-safe
    *cell = value;
    hoc_obj_unref(old);  // NULL-safe; may free obj (see above)
    return true;
}

char const* nrn_symbol_name(const Symbol* sym) {
    return sym->name;
}

Symlist* nrn_symbol_table(const Symbol* sym) {
    // TODO: ensure sym is an object or class
    // NOTE: to use with an object, call nrn_get_symbol(nrn_class_name(obj))
    return sym->u.ctemplate->symtable;
}

Symlist* nrn_global_symbol_table(void) {
    return hoc_built_in_symlist;
}

Symlist* nrn_top_level_symbol_table(void) {
    return hoc_top_level_symlist;
}

int nrn_symbol_array_length(const Symbol* sym) {
    return sym->arayinfo->sub[0];
}

int nrn_symbol_array_dims(const Symbol* sym, int* dims, int max_dims) {
    // Number of dimensions of an array symbol (0 for a scalar), with up to
    // max_dims of the sizes written to dims; nrn_symbol_array_length gives
    // only the first.
    if (!sym || !sym->arayinfo) {
        return 0;
    }
    const Arrayinfo* info = sym->arayinfo;
    if (dims) {
        for (int i = 0; i < info->nsub && i < max_dims; ++i) {
            dims[i] = info->sub[i];
        }
    }
    return info->nsub;
}

// Function to register function/object in hoc
void nrn_register_function(void (*proc)(), const char* func_name, int type) {
    Symbol* sym;
    sym = hoc_install(func_name, type, 0, &hoc_top_level_symlist);
    sym->u.u_proc->defn.pf = proc;
    sym->u.u_proc->nauto = 0;
    sym->u.u_proc->nobjauto = 0;
}

void nrn_hoc_ret() {
    hoc_ret();
}

/****************************************
 * Parameter-reading functions
 ****************************************/
Object** nrn_objgetarg(int arg) {
    return hoc_objgetarg(arg);
}

char* nrn_gargstr(int arg) {
    return hoc_gargstr(arg);
}

double* nrn_getarg(int arg) {
    return hoc_getarg(arg);
}

std::FILE* nrn_obj_file_arg(int i) {
    return hoc_obj_file_arg(i);
}

bool nrn_ifarg(int arg) {
    return ifarg(arg);
}


bool nrn_is_object_arg(int arg) {
    return hoc_is_object_arg(arg);
}


bool nrn_is_str_arg(int arg) {
    return hoc_is_str_arg(arg);
}


bool nrn_is_double_arg(int arg) {
    return hoc_is_double_arg(arg);
}


bool nrn_is_pdouble_arg(int arg) {
    return hoc_is_pdouble_arg(arg);
}
}
