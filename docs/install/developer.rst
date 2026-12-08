Developer Builds
================

Developer builds for creating Binary and Python wheel distributions, tests, documentation, code coverage.
Each aspect generally has extra dependencies and special instructions.

**Python versions**

* Source CMake: GIL-enabled CPython **3.11+**. See
  :ref:`NRN_ENABLE_ABI3 <cmake-nrn-enable-abi3>`.
* ``NRN_ENABLE_ABI3=ON`` (default when the default Python is 3.12+):
  limited API, ``cp312-abi3`` / ``libnrnpython.abi3``. Needs CPython
  **3.12+**.
* ``NRN_ENABLE_ABI3=OFF`` (default when the default Python is older than
  3.12): versioned ``hoc.cpython-3XY`` and ``libnrnpythonX.Y``.
* Wheels: a versioned ``cp311-cp311`` artifact plus a ``cp312-abi3``
  artifact tested on 3.12–3.14 (see :doc:`python_wheels`). RxD needs
  Cython ≥ 3.1.
* Free-threaded CPython is not supported.

CMake option details live in :doc:`../cmake_doc/options`.

**Downloading development build artifacts**

Open the `NEURON Actions page <https://github.com/neuronsimulator/nrn/actions>`_,
choose a successful run for the branch or commit you want, and open its
**Artifacts** section. Sign in to GitHub to download the archive while the
artifact is still available.

* For Python, select a **Build NEURON Python wheels for CI** or nightly wheel
  run (**Build NEURON Python wheels for nightly upload**). Use the combined ``wheels`` artifact when available, or the individual
  ``wheels-<Python>-<platform>`` artifact. Extract it and choose the ``.whl``
  that matches your interpreter, operating system and architecture. See
  :doc:`python_wheels` for the supported wheel tags.
* For the standalone 64-bit Windows installer, select a **Windows Installer**
  run and extract ``nrn-nightly-AMD64.exe`` from the artifact of the same name.

After installing a wheel into your Python environment, confirm which build
that interpreter imports::

    python -c "import neuron; print(neuron.__version__); print(neuron.h.nrnversion())"

**Tests overview**

* In-tree CTest (build directory): enable with
  :ref:`-DNRN_ENABLE_TESTS=ON <cmake-nrn-enable-tests-option>`, then
  ``ctest`` from the main build directory.
* Install / wheel portable suite: target ``test-install`` (same option), or
  configure ``test/foreign`` directly — see that option page and
  ``test/foreign/README.md``.
* Wheel smoke script: ``packaging/python/test_wheels.sh`` (documented under
  :doc:`python_wheels`).
* Coverage workflow: :doc:`code_coverage`.
* Sanitizers / debugging: :doc:`debug`.


.. toctree::
   :maxdepth: 2

   mac_pkg.md
   python_wheels.md
   ci_deps.md
   windows.md
   formatting.md
   code_coverage.md
   debug.md
