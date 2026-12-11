#pragma once
// nrnpy_launch.cpp
void nrnpython_launcher_reg();
bool nrnpy_launch_interface();
// nrnpy.cpp
void* nrnpy_open_libpython();
void nrnpy_forget_pythonobject_provider();
