#!/usr/bin/env python3
"""Print the NEURON CI matrix as JSON for GitHub Actions.

Ubuntu rows run on every pull request. FULL_CI=true adds the slow rows:
Intel AddressSanitizer and arm64 ThreadSanitizer. Those also run on a push
to master or a release branch.

The six macOS-15-intel cmake configurations are not here. On macOS the
workflow does not apply CC=gcc-10 or CC=gcc-12, and Ubuntu already builds
MUSIC, dynamic Python, CoreNEURON, MPI off, and Python off.
"""

import json
import os
import sys

UBUNTU = [
    {
        "os": "ubuntu-22.04",
        "config": {
            "matrix_eval": "CC=gcc-10 CXX=g++-10",
            "build_mode": "python",
        },
    },
    {
        "os": "ubuntu-22.04",
        "config": {
            "matrix_eval": "CC=gcc-12 CXX=g++-12",
            "build_mode": "cmake",
            "music": "ON",
        },
    },
    {
        "os": "ubuntu-22.04",
        "config": {
            "matrix_eval": "CC=gcc-12 CXX=g++-12",
            "build_mode": "cmake",
            "python_dynamic": "ON",
        },
    },
    {
        "os": "ubuntu-22.04",
        "config": {
            "matrix_eval": "CC=gcc-10 CXX=g++-10",
            "build_mode": "cmake",
            "cmake_option": "-DNRN_ENABLE_CORENEURON=ON",
        },
    },
    {
        "os": "ubuntu-22.04",
        "config": {
            "matrix_eval": "CC=gcc-10 CXX=g++-10",
            "build_mode": "cmake",
            "cmake_option": "-DNRN_ENABLE_MPI=OFF -DNRN_ENABLE_INTERVIEWS=OFF -DNRN_ENABLE_CORENEURON=ON",
        },
    },
    {
        "os": "ubuntu-22.04",
        "config": {
            "matrix_eval": "CC=gcc-12 CXX=g++-12",
            "build_mode": "cmake",
            "cmake_option": "-DNRN_ENABLE_PYTHON=OFF -DNRN_ENABLE_RX3D=OFF -DNRN_ENABLE_CORENEURON=ON",
        },
    },
    {
        "os": "ubuntu-22.04",
        "config": {
            "matrix_eval": "CC=gcc-12 CXX=g++-12",
            "build_mode": "cmake",
            "python_dynamic": "ON",
            "python_min_version": "3.11",
            "python_max_version": "3.14",
        },
    },
    {
        "os": "ubuntu-22.04",
        "config": {
            "build_mode": "cmake",
            "cmake_option": "-DNRN_ENABLE_CORENEURON=ON -DNRN_ENABLE_INTERVIEWS=OFF",
            "flag_warnings": "ON",
            "sanitizer": "undefined",
        },
    },
    {
        # CoreNEURON is LeakSanitizer-clean only with MPI disabled, and
        # address-leak still fails in the MPI libraries. This row is address.
        "os": "ubuntu-22.04",
        "config": {
            "build_mode": "cmake",
            "cmake_option": "-DNRN_ENABLE_CORENEURON=ON -DNRN_ENABLE_INTERVIEWS=OFF",
            "sanitizer": "address",
        },
    },
    {
        # No TSan-instrumented OpenMP runtime. RX3D + TSan is still off.
        "os": "ubuntu-24.04",
        "config": {
            "build_mode": "cmake",
            "cmake_option": "-DNRN_ENABLE_CORENEURON=ON -DNRN_ENABLE_MPI=OFF -DCORENRN_ENABLE_OPENMP=OFF -DNRN_ENABLE_RX3D=OFF",
            "sanitizer": "thread",
        },
    },
]

# Slow set. Not part of an unlabeled pull request.
# RX3D stays off: those tests time out under the sanitizer.
SLOW = [
    {
        "os": "macOS-15-intel",
        "config": {
            "build_mode": "cmake",
            "cmake_option": "-DNRN_ENABLE_CORENEURON=ON -DNRN_ENABLE_INTERVIEWS=OFF -DNRN_ENABLE_RX3D=OFF",
            "sanitizer": "address",
        },
    },
    {
        "os": "macOS-15",
        "config": {
            "build_mode": "cmake",
            "cmake_option": "-DNRN_ENABLE_CORENEURON=ON -DNRN_ENABLE_INTERVIEWS=OFF -DNRN_ENABLE_RX3D=OFF",
            "sanitizer": "thread",
        },
    },
]


def matrix(full):
    rows = list(UBUNTU)
    if full:
        rows.extend(SLOW)
    return {"include": rows}


def main():
    full = os.environ.get("FULL_CI", "") == "true"
    json.dump(matrix(full), sys.stdout, separators=(",", ":"))
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
