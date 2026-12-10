// Starts CPython under nrniv, special, or a C host. Nothing else: the objects that
// connect HOC and Python (PythonObject, nrnpython's callbacks, h) come from the neuron package,
// which fills neuron::python::methods itself.
//
// Python.h is not included and libpython is not linked when Python is dynamic. Every function
// looked up below is in the CPython 3.2+ stable ABI, so one libnrniv serves every Python.
// The exceptions, as before, are optional data: Py_NoSiteFlag and PyOS_ReadlineFunctionPointer;
// and PyMem_RawMalloc, which is stable from 3.13 and exported by every libpython.
#include <../../nrnconf.h>

#if defined(USE_PYTHON)

#include <InterViews/resource.h>
#include "nrnoc2iv.h"
#include "classreg.h"
#include "hoccontext.h"
#include "hocstr.h"
#include "nrnpy.h"
#include "nrnpy_launch.h"
#include "nrnwrap_dlfcn.h"
#include "oc_ansi.h"
#include "ocfile.h"

#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <clocale>
#include <cstring>
#include <filesystem>
#include <fmt/format.h>
#include <stdexcept>
#include <string>
#include <string_view>

extern HocStr* hoc_cbufstr;
extern char* hoc_ctp;
extern const char* hoc_promptstr;
extern int nrnpy_nositeflag;
extern std::string nrnpy_pyexe;
extern int nrn_global_argc;
extern char** nrn_global_argv;
extern int nrn_istty_;
extern int (*p_nrnpy_pyrun)(const char*);
extern char* neuronhome_forward();
extern "C" void nrnpy_set_pr_etal(int (*cbpr_stdoe)(int, char*), int (*cbpass)());
#if DARWIN || defined(__linux__)
extern const char* path_prefix_to_libnrniv();
#endif

namespace {

// The stable-ABI functions the launcher calls.
#define NRNPY_FUNCTIONS(X)                                             \
    X(int, Py_IsInitialized, (void) )                                  \
    X(void, Py_Initialize, (void) )                                    \
    X(int, Py_FinalizeEx, (void) )                                     \
    X(void, Py_SetProgramName, (const wchar_t*) )                      \
    X(wchar_t*, Py_DecodeLocale, (const char*, size_t*) )              \
    X(int, PyGILState_Ensure, (void) )                                 \
    X(void, PyGILState_Release, (int) )                                \
    X(PyObject*, Py_CompileString, (const char*, const char*, int) )   \
    X(PyObject*, PyEval_EvalCode, (PyObject*, PyObject*, PyObject*) )  \
    X(PyObject*, PyEval_GetBuiltins, (void) )                          \
    X(PyObject*, PyImport_AddModule, (const char*) )                   \
    X(PyObject*, PyModule_GetDict, (PyObject*) )                       \
    X(PyObject*, PyDict_New, (void) )                                  \
    X(PyObject*, PyDict_GetItemString, (PyObject*, const char*) )      \
    X(int, PyDict_SetItemString, (PyObject*, const char*, PyObject*) ) \
    X(PyObject*, PyList_New, (ssize_t))                                \
    X(int, PyList_Append, (PyObject*, PyObject*) )                     \
    X(PyObject*, PyUnicode_DecodeFSDefault, (const char*) )            \
    X(PyObject*, PyObject_CallFunctionObjArgs, (PyObject*, ...))       \
    X(int, PyObject_IsTrue, (PyObject*) )                              \
    X(void, PyErr_Print, (void) )                                      \
    X(void, PyErr_Clear, (void) )                                      \
    X(void, Py_DecRef, (PyObject*) )

#ifndef NRNPYTHON_DYNAMICLOAD
// libpython is linked: take the addresses here, so that libnrniv NEEDs it.
#define X(ret, name, args) extern "C" ret name args;
NRNPY_FUNCTIONS(X)
#undef X
#endif

struct PyApi {
#define X(ret, name, args) ret(*name) args{};
    NRNPY_FUNCTIONS(X)
#undef X
} py;

void* library{};  // dlopen handle of libpython when Python is dynamic

void* symbol(const char* name) {
    return dlsym(library ? library : RTLD_DEFAULT, name);
}

bool bind_functions() {
#ifdef NRNPYTHON_DYNAMICLOAD
    // If the program NEURON runs in started Python, use that one: a libpython opened next to a
    // python that contains its own is a second interpreter, waiting for the first one's GIL.
    auto* const running = reinterpret_cast<int (*)()>(symbol("Py_IsInitialized"));
    if (!running || !running()) {
        library = nrnpy_open_libpython();
        if (!library) {
            return false;
        }
    }
#define X(ret, name, args)                                                    \
    py.name = reinterpret_cast<ret(*) args>(symbol(#name));                   \
    if (!py.name) {                                                           \
        Fprintf(stderr, fmt::format("libpython has no {}\n", #name).c_str()); \
        return false;                                                         \
    }
    NRNPY_FUNCTIONS(X)
#undef X
#else
#define X(ret, name, args) py.name = ::name;
    NRNPY_FUNCTIONS(X)
#undef X
#endif
    return true;
}

constexpr int eval_input = 258;  // Py_eval_input and Py_file_input: stable ABI constants
constexpr int file_input = 257;

// Everything the launcher does that Python says better. Runs in its own namespace.
constexpr auto bootstrap = R"py(
import os, sys

if executable:  # not in a program that started Python itself
    sys.executable = executable
    sys.argv = argv
if neuron_parent and neuron_parent not in sys.path:
    sys.path.append(neuron_parent)
basic_path = tuple(sys.path)


def set_path(filename):
    # python script.py: the script's directory, links resolved. Otherwise ''.
    first = os.path.dirname(os.path.realpath(filename)) if filename else ""
    sys.path[:] = (first, *basic_path)


def compile_file(filename):
    set_path(filename)
    with open(filename, "rb") as stream:
        code = compile(stream.read(), filename, "exec")
    sys.modules["__main__"].__file__ = filename
    return code


def flush():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except Exception:
            pass


def import_readline():
    # Importing it later would replace PyOS_ReadlineFunctionPointer.
    try:
        import readline
    except ImportError:
        pass


def interact():
    # The console is the standard library's: a code.py in the working directory must not replace
    # it, also when PYTHONPATH names that directory (an empty entry, as in PYTHONPATH=:dir).
    here = os.path.realpath(os.getcwd())
    path = sys.path[:]
    sys.path[:] = [p for p in basic_path if os.path.realpath(p or os.curdir) != here]
    try:
        import code
    finally:
        sys.path[:] = path
    code.InteractiveConsole(vars(sys.modules["__main__"])).interact("", exitmsg="")


def import_neuron():
    import neuron


class Facades:
    # `import hoc` without neuron, as scripts for nrniv -python do: hoc, nrn and
    # _neuron_section are modules the interface makes.
    @staticmethod
    def find_spec(name, path=None, target=None):
        if name in ("hoc", "nrn", "_neuron_section") and "neuron" not in sys.modules:
            import neuron
            return sys.modules[name].__spec__ or importlib.machinery.ModuleSpec(name, Facades)

    @staticmethod
    def create_module(spec):
        return sys.modules[spec.name]

    @staticmethod
    def exec_module(module):
        pass


import importlib.machinery
sys.meta_path.append(Facades)
)py";

PyObject* launcher{};  // the bootstrap code's namespace
wchar_t* saved_progname{};
bool started{};
bool host{};  // the program NEURON runs in started Python

struct Gil {
    int state{py.PyGILState_Ensure()};
    ~Gil() {
        py.PyGILState_Release(state);
    }
};

// Print the error, as PyRun_SimpleString does: SystemExit ends the process here.
int failed() {
    py.PyErr_Print();
    return -1;
}

int eval_code(PyObject* code, PyObject* globals) {
    if (!code) {
        return failed();
    }
    auto* const result = py.PyEval_EvalCode(code, globals, globals);
    py.Py_DecRef(code);
    if (!result) {
        return failed();
    }
    py.Py_DecRef(result);
    return 0;
}

PyObject* main_namespace() {
    return py.PyModule_GetDict(py.PyImport_AddModule("__main__"));
}

int run_string(const char* code) {
    return eval_code(py.Py_CompileString(code, "<string>", file_input), main_namespace());
}

// Call a bootstrap function. Returns a new reference, or null with the error set.
PyObject* call(const char* function, const char* arg = nullptr) {
    auto* const f = py.PyDict_GetItemString(launcher, function);
    if (!arg) {
        return py.PyObject_CallFunctionObjArgs(f, nullptr);
    }
    auto* const a = py.PyUnicode_DecodeFSDefault(arg);
    auto* const result = a ? py.PyObject_CallFunctionObjArgs(f, a, nullptr) : nullptr;
    if (a) {
        py.Py_DecRef(a);
    }
    return result;
}

int call_or_print(const char* function, const char* arg = nullptr) {
    auto* const result = call(function, arg);
    if (!result) {
        return failed();
    }
    py.Py_DecRef(result);
    return 0;
}

std::string directory_of_neuron_package() {
    std::string path{neuronhome_forward()};
    if (path.empty()) {
        return {};
    }
#if defined(__linux__) || defined(DARWIN)
    path = path_prefix_to_libnrniv();
#else
    path += "/lib/";
#endif
    path += "python";
    return isDirExist(path + "/neuron") ? path : std::string{};
}

// The UTF-8 Mode the python program would choose (PEP 540). Py_Initialize does not choose it
// before 3.15: it uses the compat configuration, which leaves the mode off in the C locale.
// Like python, look at LC_CTYPE once it is set from the environment: a locale the environment
// names that is not installed leaves it "C" too.
bool utf8_mode() {
    if (auto const* const option = std::getenv("PYTHONUTF8"); option && *option) {
        return std::string_view{option} == "1";
    }
#if defined(WIN32)
    return false;
#else
    std::string const saved{setlocale(LC_CTYPE, nullptr)};
    setlocale(LC_CTYPE, "");
    std::string_view const ctype{setlocale(LC_CTYPE, nullptr)};
    bool const legacy = ctype == "C" || ctype == "POSIX";
    setlocale(LC_CTYPE, saved.c_str());
    return legacy;
#endif
}

// Start CPython. Returns the path of the Python program.
std::string initialize() {
    if (nrnpy_nositeflag) {
        if (auto* const flag = static_cast<int*>(symbol("Py_NoSiteFlag"))) {
            *flag = 1;
        } else {
            Fprintf(stderr,
                    "Warning: -Py_NoSiteFlag is ignored. Py_Initialize() imports site, "
                    "so sitecustomize and usercustomize still run.\n");
        }
    }
    // PyConfig is not in the stable ABI. Py_Initialize reads this global if the Python has it.
    if (auto* const flag = static_cast<int*>(symbol("Py_UTF8Mode")); flag && utf8_mode()) {
        *flag = 1;
    }
    std::string pyexe = nrnpy_pyexe;
#ifndef NRNPYTHON_DYNAMICLOAD
    if (pyexe.empty()) {
        pyexe = neuron::config::default_python_executable;
    }
#endif
    if (pyexe.empty() || !std::filesystem::path{pyexe}.is_absolute()) {
        throw std::runtime_error(fmt::format(
            "The Python program name must be an absolute path (-pyexe or NRN_PYTHONEXE), not '{}'",
            pyexe));
    }
    // sys.prefix and the virtual environment follow the program name. The decoding is
    // discussed in test/pyinit/c_locale_pyexe.py. Python keeps the pointer.
    saved_progname = py.Py_DecodeLocale(pyexe.c_str(), nullptr);
    if (!saved_progname) {
        throw std::runtime_error("Could not decode the Python executable path");
    }
    py.Py_SetProgramName(saved_progname);
    py.Py_Initialize();
    return pyexe;
}

void run_bootstrap(std::string const& pyexe) {
    Gil gil{};
    launcher = py.PyDict_New();
    auto const set = [](const char* name, PyObject* value) {
        py.PyDict_SetItemString(launcher, name, value);
        py.Py_DecRef(value);
    };
    py.PyDict_SetItemString(launcher, "__builtins__", py.PyEval_GetBuiltins());
    set("executable", py.PyUnicode_DecodeFSDefault(pyexe.c_str()));
    set("neuron_parent", py.PyUnicode_DecodeFSDefault(directory_of_neuron_package().c_str()));
    auto* const argv = py.PyList_New(0);
    for (int i = 0; i < nrn_global_argc; ++i) {
        auto* const s = py.PyUnicode_DecodeFSDefault(nrn_global_argv[i]);
        py.PyList_Append(argv, s);
        py.Py_DecRef(s);
    }
    set("argv", argv);
    if (eval_code(py.Py_CompileString(bootstrap, "<nrniv>", file_input), launcher)) {
        throw std::runtime_error("The Python launcher failed");
    }
}

// Start Python once. False, with a message, if there is no usable Python.
bool start() {
    static bool unavailable{};
    if (!started) {
        if (unavailable || !bind_functions()) {
            unavailable = true;
            return false;
        }
        host = py.Py_IsInitialized();
        run_bootstrap(host ? std::string{} : initialize());
        started = true;
    }
    return true;
}

// readline for a Python prompt, with NEURON's event loop running while it waits.
char* python_getline(FILE*, FILE*, const char* prompt) {
    hoc_cbufstr->buf[0] = '\0';
    hoc_promptstr = prompt;
    int const r = hoc_get_line();
    if (r != 1 && r != EOF) {
        return nullptr;
    }
    auto const size = r == 1 ? std::strlen(hoc_cbufstr->buf) + 1 : 1;
    auto* const alloc = reinterpret_cast<void* (*) (size_t)>(symbol("PyMem_RawMalloc"));
    auto* const line = static_cast<char*>(alloc ? alloc(size) : std::malloc(size));
    if (line) {
        std::memcpy(line, r == 1 ? hoc_cbufstr->buf : "", size);
    }
    if (r == 1) {
        hoc_ctp = hoc_cbufstr->buf + size - 1;
    }
    return line;
}

// nrniv dir/x.py: x.py is HOC's current file while it runs, so load_file("rel.hoc") in it looks
// in dir, as from a .hoc file. On Windows its \ become /, as libnrnpython did.
struct CurrentFile {
    std::string saved{hoc_xopen_file_ ? hoc_xopen_file_ : ""};
    explicit CurrentFile(std::string name) {
#if defined(WIN32)
        std::replace(name.begin(), name.end(), '\\', '/');
#endif
        set(name);
    }
    ~CurrentFile() {
        set(saved);
    }
    static void set(std::string const& name) {
        if (!hoc_xopen_file_ || name.size() >= hoc_xopen_file_size_) {
            hoc_xopen_file_size_ = name.size() + 100;
            hoc_xopen_file_ = static_cast<char*>(erealloc(hoc_xopen_file_, hoc_xopen_file_size_));
        }
        std::memcpy(hoc_xopen_file_, name.c_str(), name.size() + 1);
    }
};

int run_file(const char* filename) {
    if (auto* const fp = fopen(filename, "r")) {
        fclose(fp);
    } else {
        Fprintf(stderr, fmt::format("Could not open {}\n", filename).c_str());
        return 0;
    }
    if (!start()) {
        return 0;
    }
    Gil gil{};
    CurrentFile const current{filename};
    int const code = eval_code(call("compile_file", filename), main_namespace());
    call_or_print("flush");
    fflush(stdout);
    fflush(stderr);
    return !code;
}

void set_path(std::string_view filename) {
    if (started) {  // otherwise nothing has run yet, and run_file or nrnpython sets it
        Gil gil{};
        call_or_print("set_path", std::string{filename}.c_str());
    }
}

// nrniv -python: -c "command" or the first file.py, then a prompt if this is a terminal.
int run_main() {
    if (!start()) {
        fprintf(stderr, "Python not available\n");
        return 1;
    }
    Gil gil{};
    call_or_print("import_readline");
    if (auto* const slot = static_cast<char* (**) (FILE*, FILE*, const char*)>(
            symbol("PyOS_ReadlineFunctionPointer"))) {
        *slot = python_getline;
    }
    bool error{}, path_set{};
    for (int i = 1; i < nrn_global_argc; ++i) {
        std::string_view const arg{nrn_global_argv[i]};
        if (arg == "-c" && i + 1 < nrn_global_argc) {
            call_or_print("set_path", "");
            path_set = true;
            error = run_string(nrn_global_argv[i + 1]) != 0;
            break;
        }
        if (arg.size() > 3 && arg.substr(arg.size() - 3) == ".py") {
            path_set = true;
            error = !run_file(nrn_global_argv[i]);
            break;
        }
    }
    if (nrn_istty_) {
        if (!path_set) {
            call_or_print("set_path", "");
        }
        if (call_or_print("interact")) {
            error = true;
        }
    }
    return error;
}

void finalize() {
    py.PyGILState_Ensure();  // no release: nothing is left to release it to
    // The interface's hooks are Python functions. Forget them before Python goes away: NEURON
    // still prints, and destroys objects, on its way out.
    auto const keep_start = neuron::python::methods.interpreter_start;
    neuron::python::methods = {};
    neuron::python::methods.interpreter_start = keep_start;
    nrnpy_set_pr_etal(nullptr, nullptr);
    nrnpy_forget_pythonobject_provider();
    py.Py_FinalizeEx();
    started = false;
}

int interpreter_start(int mode) {
    if (mode == 2) {
        return run_main();
    }
    if (mode == 0 && started) {
        finalize();
    }
    return 0;  // mode 1: Python starts when it is first used
}

// nrnpython("statement"). The interface registers its own when Python started NEURON.
void nrnpython_statement() {
    int ok{};
    {
        HocTopContextManager context{};
        bool const first = !started;
        if (start()) {
            Gil gil{};
            if (first && !host) {
                call_or_print("set_path", "");
            }
            ok = run_string(hoc_gargstr(1)) == 0;
        }
    }
    hoc_retpushx(ok);
}

}  // namespace

// new PythonObject() in HOC: the interface that implements it must be there.
bool nrnpy_launch_interface() {
    if (!neuron::python::methods.interpreter_start) {
        return false;  // Python launched NEURON, or -nopython
    }
    HocTopContextManager context{};
    if (!start()) {
        return false;
    }
    Gil gil{};
    return call_or_print("import_neuron") == 0;
}

void nrnpython_launcher_reg() {
    neuron::python::methods.interpreter_start = interpreter_start;
    neuron::python::methods.interpreter_set_path = set_path;
    neuron::python::methods.hoc_nrnpython = nrnpython_statement;
    p_nrnpy_pyrun = run_file;
}

#else  // without Python there is no interface to launch

bool nrnpy_launch_interface() {
    return false;
}

#endif  // USE_PYTHON
