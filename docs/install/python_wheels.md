# Building Python Wheels

See also [this document](../dev/python/wheels).

## Linux wheels

In order to have NEURON binaries run on most Linux distros, we rely on the [manylinux project](https://github.com/pypa/manylinux).
Current NEURON Linux image is based on `manylinux_2_28`.

### Setting up Docker

[Docker](https://en.wikipedia.org/wiki/Docker_(software)) is required for building Linux wheels.
You can find instructions on how to setup Docker on Linux [here](https://docs.docker.com/engine/install/).


### NEURON Docker Image Workflow

Linux wheel builds run inside
[neuronsimulator/neuron_wheel](https://hub.docker.com/r/neuronsimulator/neuron_wheel).
GitHub Actions and Azure pull these tags from Docker Hub:

* `manylinux_2_28_x86_64`
* `manylinux_2_28_aarch64`

`pyproject.toml` sets those names (`manylinux-x86_64-image` and `manylinux-aarch64-image`).

Publish again after a change to [packaging/python/Dockerfile](../../packaging/python/Dockerfile) has been reviewed and merged to `master`. The steps below build that file and push the two tags.

### One-time: store the Docker Hub token

1. Sign in as a Docker Hub user who can push `neuronsimulator/neuron_wheel`.
2. Create a personal access token on that account.
3. In the GitHub settings for `neuronsimulator/nrn`, under Actions, store:
   * variable `DOCKERHUB_USERNAME`: the Docker Hub user name
   * secret `DOCKERHUB_TOKEN`: the personal access token

When `docker login` asks for a password, paste the personal access token.

### Publish from GitHub Actions

1. On GitHub, open **Actions** → **Build custom Docker image for manylinux wheels** → **Run workflow**. Choose the `master` branch.
2. Fill in the form:
   * **The base Docker image to use:** `manylinux_2_28`
   * **Whether to upload (push) the image to the container registry:** off
   * **The name of the container registry:** `docker.io`
   * **The tag prefix for the final Docker image:** leave empty
3. Run the workflow. It builds `x86_64` and `aarch64` and does not push.
4. Run it again with upload turned on.

The images are then:

* `docker.io/neuronsimulator/neuron_wheel:manylinux_2_28_x86_64`
* `docker.io/neuronsimulator/neuron_wheel:manylinux_2_28_aarch64`

A prefix is joined to the front of that tag with no extra character. An empty prefix produces the names above.

### Build and push on your own machine

For `x86_64`:

```
cd nrn/packaging/python
docker build -t neuronsimulator/neuron_wheel:manylinux_2_28_x86_64 .
docker login --username=<dockerhub-username>
docker push neuronsimulator/neuron_wheel:manylinux_2_28_x86_64
```

For `aarch64`:

```
cd nrn/packaging/python
docker build -t neuronsimulator/neuron_wheel:manylinux_2_28_aarch64 --build-arg MANYLINUX_IMAGE=manylinux_2_28_aarch64 .
docker login --username=<dockerhub-username>
docker push neuronsimulator/neuron_wheel:manylinux_2_28_aarch64
```

The `docker login` password is the personal access token from the one-time steps.

To push a trial tag, change the name after the colon (for example `manylinux_2_28_x86_64-test`). The wheel build keeps using the two tags in `pyproject.toml` until you push those names.

This figure is that laptop path: the Dockerfile, a maintainer machine, Docker Hub, then the Azure wheel jobs.

![](images/docker-workflow.png)

### Pull the image

```
docker pull neuronsimulator/neuron_wheel:manylinux_2_28_x86_64
```

### MPI support

The `neuronsimulator/neuron_wheel` image supplies MPICH and OpenMPI. The GitHub Linux wheel is compatible with OpenMPI and MPICH only. Compatibility with HPE MPT is left out of that wheel because the headers are not open source, so the wheel no longer includes `libnrnmpi_mpt.so`.

HPE MPI use of NEURON is generally a build from source on that machine. The headers and `libmpi.so` are already there, and `NRN_MPI_DYNAMIC` can name their include directory. Azure's Linux wheel job still unpacks the secure file `mpt_headears.2.21.tar.gz` and builds `libnrnmpi_mpt.so` when `TF_BUILD` is set. Those headers are not locally downloadable.

### CI dependency archive (pinned downloads)

Wheel **test** jobs install both MPICH and OpenMPI so
[packaging/python/test_wheels.sh](../../packaging/python/test_wheels.sh) can
exercise dynamic MPI. On Ubuntu 24.04, stock MPICH was broken
([LP#2072338](https://bugs.launchpad.net/ubuntu/+source/mpich/+bug/2072338));
CI therefore installs a **pinned** pair of `.deb` files from the dedicated
CI-deps archive
[nrn-ci-deps / ci-deps-v1](https://github.com/neuronsimulator/nrn-ci-deps/releases/tag/ci-deps-v1)
instead of downloading them from Launchpad on every run (and instead of mixing
pins into NEURON product Releases on `nrn`).

See **[CI dependency archive](ci_deps.md)** and
[ci/deps/README.md](../../ci/deps/README.md) for:

* the catalog (`MANIFEST.yml`) and `managed: true|false`
* hosting on [neuronsimulator/nrn-ci-deps](https://github.com/neuronsimulator/nrn-ci-deps)
* `fetch.sh` / `install_mpich_noble.sh` / `publish.sh` / `check-upstream.sh`
* how to add the next flaky third-party download

Azure macOS wheels build a static **ncurses** on the agent with
[packaging/python/build_static_ncurses_osx.bash](../../packaging/python/build_static_ncurses_osx.bash),
the same script GitHub Actions uses (see the macOS section below). CMake
fetches BSD libedit and links that archive. The pipeline does not download
the old secure file `readline7.0-ncurses6.4.tar.gz`.

## Windows wheels (`win_amd64`)

**`NEURONHOME` must round-trip through the active ANSI code page.** The wheel refuses a
path that code page cannot store. `import neuron` raises, and `nrniv` exits. NEURON does
not substitute a best-fit narrow path and does not keep going with a different directory.
An install under a user profile whose characters that code page cannot store can succeed
at `pip install` and then fail on import. Linux and macOS wheels do not have this limit.
Install under a path the active code page can store, or enable Windows "Use Unicode UTF-8
for worldwide language support" so the active code page is UTF-8.

GitHub Actions `windows-2022` builds an MSVC wheel (Visual Studio 17 2022 x64), not MinGW
`setup.exe`. How to build locally, including `CMAKE_GENERATOR` / `CMAKE_GENERATOR_PLATFORM` and
`ci/win_msvc_wheel_deps.cmd`, is under [Windows build — MSVC Python wheel](windows.md#msvc-python-wheel).

`nrnivmodl` on that wheel needs `cl.exe` (Build Tools) and CMake; the wheel does not ship MinGW.
That `nrnivmodl` is nocmodl. It does not accept `-nmodl` or `-nmodlflags`. Those options select
the NMODL transpiler, which this wheel does not ship.
See [Installing Binary Distribution — Windows](install_instructions.md#windows) for what the
installed wheel includes: CoreNEURON is off, `nrnivmodl` produces `nrnmech.dll` and does not
produce `special`, `sortspike` and `mkthreadsafe` are omitted, and MPI needs an external
MS-MPI runtime (`msmpi.dll` is not in the wheel).

## macOS wheels

Note that for macOS there is no docker image needed, but all required dependencies must exist.
In order to have the wheels working on multiple macOS target versions, special consideration must be made for `MACOSX_DEPLOYMENT_TARGET`.

Azure and GitHub Actions both run
[packaging/python/build_static_ncurses_osx.bash](../../packaging/python/build_static_ncurses_osx.bash)
before the wheel build. The script sets `MACOSX_DEPLOYMENT_TARGET` to 10.9 on
`x86_64` and 11.0 on `arm64`, and installs `libncurses.a` under
`/opt/nrnwheel/$(uname -m)/ncurses`. libedit itself is fetched by CMake.

### Installing macOS prerequisites

Install the necessary Python versions by downloading the universal2 installers from https://www.python.org/downloads/macos/
You'll need several other packages installed as well (brew is fine):

```
brew install --cask xquartz
brew install flex bison mpich cmake
brew unlink mpich && brew install openmpi
brew uninstall --ignore-dependencies libomp || echo "libomp doesn't exist"
```

Bison and flex installed through brew will not be symlinked into /opt/homebrew (installing it next to the version provided by OSX can cause problems). To ensure the installed versions will actually be picked up:

```
export BREW_PREFIX=$(brew --prefix)
export PATH=/opt/homebrew/opt/bison/bin:/opt/homebrew/opt/flex/bin:$PATH
```

## Launch the wheel building

### Linux

You can build the wheel for a specific Python version using:
```
bash packaging/python/build_wheels.bash linux 311   # 311 → cp311-cp311 (versioned, not abi3)
bash packaging/python/build_wheels.bash linux 312   # 312 → cp312-abi3 (CPython 3.12 limited API)
```

To build wheels with CoreNEURON support you have to set the environmental variable `NRN_ENABLE_CORENEURON=ON`:
```
NRN_ENABLE_CORENEURON=ON bash packaging/python/build_wheels.bash linux '3*'
```
where we are passing `'3*'` (note the quotes!) to build the product wheels (`cp311-cp311` and `cp312-abi3`).

By default, the build system uses all of the processing units available on a machine; this can be customized using the `CMAKE_BUILD_PARALLEL_LEVEL` environmental variable.

Note that using [podman](https://podman.io/) is supported, however, you must set the environmental variable `CIBW_CONTAINER_ENGINE=podman` before launching the `build_wheels.bash` script.

### macOS
As mentioned above, for macOS all dependencies have to be available on a system. You have to then clone NEURON repository and execute:

```
cd nrn
bash packaging/python/build_wheels.bash osx 311  # 311 → cp311-cp311
bash packaging/python/build_wheels.bash osx 312  # 312 → cp312-abi3
```

In some cases, setuptools-scm will see extra commits and consider your build as "dirty," resulting in filenames such as `NEURON-9.0a1.dev0+g9a96a3a4d.d20230717-cp310-cp310-macosx_11_0_arm64.whl` (which should have been `NEURON-9.0a0-cp310-cp310-macosx_11_0_arm64.whl`). If this happens, you can set an environment variable to correct this behavior:

```
export SETUPTOOLS_SCM_PRETEND_VERSION=9.0a
```

Change the pretend version to whatever is relevant for your case.

## Testing the wheels

There are two complementary approaches: a **smoke script** that ships with
the packaging tree, and the **foreign CTest harness** that reuses a large
portable subset of the developer suite against an installed wheel.

### Smoke tests (`test_wheels.sh`)

Quick health check after building a wheel (or against TestPyPI):

```
# first arg is a Python 3.11+ interpreter and second arg is the matching wheel
bash packaging/python/test_wheels.sh python3.11 wheelhouse/neuron_nightly-9.1.0-cp311-cp311-manylinux_2_28_x86_64.whl

# Or pass a pip requirement as the second argument
bash packaging/python/test_wheels.sh python3.11 neuron-nightly
```

This covers import/`neuron.test()`, basic `nrnivmodl`, and a few MPI /
CoreNEURON paths when available. It is intentionally smaller than a full
developer `ctest` run.

### Foreign CTest against a wheel (portable suite)

For broader coverage without rebuilding NEURON, configure the standalone
project under `test/foreign` against a venv that has the wheel installed:

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -U pip pytest
# local wheel, or e.g. neuron-nightly from PyPI:
pip install path/to/NEURON-*.whl
# pip install neuron-nightly

# From the NEURON source tree (same revision as the wheel when possible):
cmake -S test/foreign -B build-ctest \
  -DNRN_FOREIGN_PYTHON="$(which python)" \
  -DNRN_FOREIGN_ALLOW_SKEW=ON   # only if source tip ≠ wheel revision

cmake --build build-ctest --target test-install -j
# default: build mechanisms + ctest -L serial

# Full ctest control against the foreign binary dir:
ctest --test-dir build-ctest -L mpi --output-on-failure -j2
ctest --test-dir build-ctest -L coreneuron --output-on-failure -j2
```

Notes:

* Version policy defaults to a hard match between the wheel’s git identity
  and this source tree; use `-DNRN_FOREIGN_ALLOW_SKEW=ON` for exploratory
  runs (for example `neuron-nightly` vs a feature branch).
* MPI tests register only if the wheel was built with MPI **and** `mpiexec`
  is on `PATH` at foreign configure time.
* See `test/foreign/README.md` and `test/foreign/INVENTORY.md` for
  labels, dependencies (e.g. RxD plot packages), and what remains
  build-only (Catch2 unit tests, NMODL unit binaries, …).

The same foreign harness is used after a **prefix install** via the main
build target `test-install` when `NRN_ENABLE_TESTS=ON` (see the CMake
option documentation for `NRN_ENABLE_TESTS`).

### MacOS considerations

On MacOS, launching `nrniv -python` or `special -python` can fail to load `neuron` module due to security restrictions.
For this specific purpose, please `export SKIP_EMBEDED_PYTHON_TEST=true` before launching the tests
(for `test_wheels.sh`).

## Publishing the wheels on PyPI via GitHub Actions

Release wheels are built and published by the
[NEURON Release](https://github.com/neuronsimulator/nrn/actions/workflows/release.yml)
workflow, not Azure.

### Workflow inputs

When you click **Run workflow**:

* **Use workflow from** (controller) — which checkout provides `release.yml`. Use **`master`** for dry-run and ship.
* **`rel_branch`** — the git ref whose sources are built (usually `release/x.y`).
* **`rel_tag`** — the version name (`x.y.z`).
* **`upload`** — `false` = dry-run, `true` = create the tag, attach artifacts to a GitHub pre-release, and publish wheels to PyPI.

### Release wheels (dry-run, then ship)

1. Open [NEURON Release](https://github.com/neuronsimulator/nrn/actions/workflows/release.yml) → **Run workflow**.
2. **Use workflow from:** `master`.
3. Set `rel_branch` to `release/x.y` (or the cherry-pick branch for a pre-merge smoke).
4. Set `rel_tag` to `x.y.z`.
5. Leave Python/OS lists at the defaults unless you are deliberately narrowing the matrix.
6. Set **`upload` to `false`** and run. This builds and tests wheels, runs ModelDB CI and nrn-build-ci against **this run’s** merged `wheels` artifact, and builds the full-src package and Windows installer. It does **not** push a tag or upload to PyPI.
7. Confirm `neuron.__version__` is non-empty on a wheel from the artifact, and that ModelDB V2 used this run’s artifact URL (not a nightly fallback).
8. If only ModelDB failed, retest without rebuilding wheels: [ModelDB CI (reuse wheels)](https://github.com/neuronsimulator/nrn/actions/workflows/modeldb-ci-reuse-wheels.yml). Pass the dry-run `wheels` artifact id or `https://github.com/neuronsimulator/nrn/actions/artifacts/<id>` URL, `neuron_v1=neuron==<previous>`, and `modeldb_ci_ref=master`.
9. When the dry-run is green **and** `rel_branch` still points at the same SHA, run the same workflow again with **`upload=true`**.

Do not treat Azure `NRN_RELEASE_UPLOAD` as the release path.

### Nightly wheels

Nightly wheels are published from `master` by
[wheels-nightly.yml](https://github.com/neuronsimulator/nrn/actions/workflows/wheels-nightly.yml)
on a schedule (and can be dispatched manually). One run checks out a single
commit and uploads Linux x86_64 (`ubuntu-24.04`), Linux arm64
(`ubuntu-24.04-arm`), macOS x86_64 (`macos-15-intel`), macOS arm64
(`macos-15`), and the MSVC `win_amd64` wheel (`windows-2022`) when that
dev version has no files on PyPI yet. `skip-existing` leaves a file that is
already there, so a later upload of the same version adds only the missing
wheels. A manual Azure run can still upload when `NRN_NIGHTLY_UPLOAD` is
not false.
Azure has no nightly wheel schedule. Pull requests,
pushes, and manual runs still build wheels there.

## How to test GHA wheels locally

Download the merged `wheels` artifact from a [NEURON Release](https://github.com/neuronsimulator/nrn/actions/workflows/release.yml) or [wheels-ci](https://github.com/neuronsimulator/nrn/actions/workflows/wheels-ci.yml) run, unzip it, and pass a `.whl` to `packaging/python/test_wheels.sh`.

## How to test Azure wheels locally

Azure still publishes a `drop` zip for some PR builds. After retrieving the Azure drop URL (i.e. from the GitHub PR comment, or by going to Azure for a specific build):

```bash
python3 -m pip wheel neuron-gpu-nightly --wheel-dir tmp --find-links 'https://dev.azure.com/neuronsimulator/aa1fb98d-a914-45c3-a215-5e5ef1bd7687/_apis/build/builds/7600/artifacts?artifactName=drop&api-version=7.0&%24format=zip'
```
will download the wheel and its dependencies to `tmp/` and then you can test it with:

```bash
./packaging/python/test_wheels.sh python3 ./tmp/NEURON_gpu_nightly-...whl true
```
