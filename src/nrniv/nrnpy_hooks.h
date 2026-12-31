#pragma once
// Calls of the hooks the Python interface installs. They are Python functions (ctypes
// callbacks), so a failure cannot be a C++ exception thrown through them: the hook calls
// nrn_callback_failed and returns, and the error is raised here.
void nrnpy_raise_callback_error();
extern bool nrnpy_callback_failed;

struct nrnpy_check_callback {
    ~nrnpy_check_callback() noexcept(false) {
        if (nrnpy_callback_failed) {
            nrnpy_raise_callback_error();
        }
    }
};

template <typename R, typename... P, typename... A>
R nrnpy_call(R (*hook)(P...), A... args) {
    nrnpy_check_callback check{};
    return hook(args...);
}

// Reached from HOC before anything used Python: have the launcher import the interface, if it can.
bool nrnpy_launch_interface();
template <typename Hook>
void nrnpy_need_hook(Hook const& hook) {
    if (!hook) {
        nrnpy_launch_interface();
    }
}
