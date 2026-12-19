#pragma once

// Limited-API helpers for libnrnpython / hoc (Py_LIMITED_API=0x030C0000).
// Include after Python.h. PyTypeObject is opaque; extra type data uses
// PEP 697 negative basicsize.

#include <cstdio>
#include <cstring>
#include <string>

#ifndef PyList_GET_ITEM
#define PyList_GET_ITEM(op, i) PyList_GetItem((op), (i))
#endif
#ifndef PyTuple_GET_SIZE
#define PyTuple_GET_SIZE(op) PyTuple_Size(op)
#endif
#ifndef PyFloat_AS_DOUBLE
#define PyFloat_AS_DOUBLE(op) PyFloat_AsDouble(op)
#endif

#if defined(Py_LIMITED_API)
#define PyUnicode_AsUTF8(op) PyUnicode_AsUTF8AndSize((op), nullptr)

template <class T>
inline void nrn_Py_IncRef(T* o) {
    Py_IncRef(reinterpret_cast<PyObject*>(o));
}
#undef Py_INCREF
#define Py_INCREF(op) nrn_Py_IncRef(op)

template <class T>
inline void nrn_Py_DecRef(T* o) {
    Py_DecRef(reinterpret_cast<PyObject*>(o));
}
#undef Py_DECREF
#define Py_DECREF(op) nrn_Py_DecRef(op)

template <class T>
inline void nrn_Py_XIncRef(T* o) {
    if (o) {
        Py_IncRef(reinterpret_cast<PyObject*>(o));
    }
}
#undef Py_XINCREF
#define Py_XINCREF(op) nrn_Py_XIncRef(op)

template <class T>
inline void nrn_Py_XDecRef(T* o) {
    if (o) {
        Py_DecRef(reinterpret_cast<PyObject*>(o));
    }
}
#undef Py_XDECREF
#define Py_XDECREF(op) nrn_Py_XDecRef(op)
#endif

inline PyObject* nrnpy_tp_alloc(PyTypeObject* type, Py_ssize_t nitems = 0) {
    using allocfunc_t = PyObject* (*) (PyTypeObject*, Py_ssize_t);
    auto alloc = reinterpret_cast<allocfunc_t>(PyType_GetSlot(type, Py_tp_alloc));
    if (!alloc) {
        return PyType_GenericAlloc(type, nitems);
    }
    return alloc(type, nitems);
}

template <class T>
inline void nrnpy_tp_free(T* self) {
    auto* py = reinterpret_cast<PyObject*>(self);
    using freefunc_t = void (*)(void*);
    auto free_slot = reinterpret_cast<freefunc_t>(PyType_GetSlot(Py_TYPE(py), Py_tp_free));
    if (free_slot) {
        free_slot(py);
    } else {
        PyObject_Free(py);
    }
}

#if defined(Py_LIMITED_API)
#undef PyObject_New
#define PyObject_New(type, typeobj) ((type*) nrnpy_tp_alloc((typeobj), 0))
#endif

inline PyObject* nrnpy_type_mro(PyTypeObject* type) {
    return PyObject_GetAttrString(reinterpret_cast<PyObject*>(type), "__mro__");
}

// Dereference a weakref with PyWeakref_GetRef semantics:
//   1: referent is alive; *pobj is set to a new strong reference
//   0: referent is dead; *pobj is set to nullptr
//  -1: error (exception set); *pobj is set to nullptr
// Under Py_LIMITED_API=0x030C0000 (Python 3.12 Stable ABI), PyWeakref_GetRef
// is unavailable (< 3.13) while PyWeakref_GetObject was removed in Python 3.15.
// Calling the weakref object via PyObject_CallNoArgs works across 3.10+.
inline int nrnpy_weakref_get_ref(PyObject* ref, PyObject** pobj) {
#if (defined(Py_LIMITED_API) && Py_LIMITED_API >= 0x030D0000) || \
    (!defined(Py_LIMITED_API) && PY_VERSION_HEX >= 0x030D0000)
    return PyWeakref_GetRef(ref, pobj);
#else
    PyObject* obj = PyObject_CallNoArgs(ref);
    if (!obj) {
        *pobj = nullptr;
        return -1;
    }
    if (obj == Py_None) {
        Py_DECREF(obj);
        *pobj = nullptr;
        return 0;
    }
    *pobj = obj;
    return 1;
#endif
}

inline int nrnpy_run_simple_string(const char* command) {
    // PyRun_SimpleString prints and clears the error. SystemExit makes
    // PyErr_Print terminate the process with that status. A later call must
    // not see a pending exception.
    auto fail = []() {
        PyErr_Print();
        return -1;
    };
    PyObject* main_mod = PyImport_AddModule("__main__");
    if (!main_mod) {
        return fail();
    }
    PyObject* dict = PyModule_GetDict(main_mod);
    PyObject* code = Py_CompileString(command, "<string>", Py_file_input);
    if (!code) {
        return fail();
    }
    PyObject* result = PyEval_EvalCode(code, dict, dict);
    Py_DECREF(code);
    if (!result) {
        return fail();
    }
    Py_DECREF(result);
    return 0;
}

inline PyObject* nrnpy_run_string(const char* str, int start, PyObject* globals, PyObject* locals) {
    PyObject* code = Py_CompileString(str, "<string>", start);
    if (!code) {
        return nullptr;
    }
    PyObject* result = PyEval_EvalCode(code, globals, locals);
    Py_DECREF(code);
    return result;
}

inline int nrnpy_run_file(FILE* fp, const char* filename) {
    std::string src;
    char buf[4096];
    while (true) {
        size_t n = std::fread(buf, 1, sizeof buf, fp);
        if (n) {
            src.append(buf, n);
        }
        if (n < sizeof buf) {
            break;
        }
    }
    PyObject* main_mod = PyImport_AddModule("__main__");
    if (!main_mod) {
        return -1;
    }
    PyObject* dict = PyModule_GetDict(main_mod);
    // CPython sets __file__ in __main__ for `python script.py`; PyEval_EvalCode does not.
    if (PyObject* fileobj = PyUnicode_DecodeFSDefault(filename)) {
        if (PyDict_SetItemString(dict, "__file__", fileobj) < 0) {
            Py_DECREF(fileobj);
            PyErr_Print();
            return -1;
        }
        Py_DECREF(fileobj);
    } else {
        PyErr_Clear();
    }
    PyObject* code = Py_CompileString(src.c_str(), filename, Py_file_input);
    if (!code) {
        PyErr_Print();
        return -1;
    }
    PyObject* result = PyEval_EvalCode(code, dict, dict);
    Py_DECREF(code);
    if (!result) {
        PyErr_Print();
        return -1;
    }
    Py_DECREF(result);
    return 0;
}

inline int nrnpy_run_interactive_console() {
    static const char* lines[] = {
        "import code as nrn_limited_code\n",
        "nrn_limited_interpreter = "
        "nrn_limited_code.InteractiveConsole(locals=globals())\n",
        "nrn_limited_interpreter.interact(\"\", exitmsg=\"\")\n",
    };
    for (const char* line: lines) {
        if (nrnpy_run_simple_string(line)) {
            PyErr_Print();
            return -1;
        }
    }
    return 0;
}
