#!/usr/bin/env bash
# Pour pinned x86_64 Homebrew bottles on the macos-15-intel runner.
#
# Homebrew no longer publishes Sequoia Intel bottles. `brew install mpich`
# (and openmpi, which depends on the same GCC) builds GCC from source and
# burns the wheel job's 60-minute cap before NEURON is compiled. This script
# fetches the last bottled files from nrn-ci-deps and installs those local
# bottles with --ignore-dependencies. It never `brew install`s a formula by
# name, so a missing bottle cannot fall through to a source build.
#
# The bottles still contain @@HOMEBREW_PREFIX@@ placeholders. fetch.sh also
# downloads the sibling .bottle.json tab; brew's local-bottle installer reads
# that file from beside the tarball and rewrites the placeholders.
#
# macOS 15 arm64 and Linux must not call this. Ubuntu 24.04 MPICH stays on
# install_mpich_noble.sh.
#
#   ci/deps/install_macos15_intel_bottles.sh
#   ci/deps/install_macos15_intel_bottles.sh --with-ccache
#
# --with-ccache also pours ccache, coreutils, and the bottles they link
# (neuron-ci). Wheel jobs do not need those.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [[ "$(uname -s)" != "Darwin" || "$(uname -m)" != "x86_64" ]]; then
  echo "error: install_macos15_intel_bottles is only for macOS Intel (Darwin x86_64)" >&2
  exit 1
fi

WITH_CCACHE=0
if [[ $# -gt 1 ]]; then
  echo "usage: $0 [--with-ccache]" >&2
  exit 2
fi
if [[ "${1:-}" == "--with-ccache" ]]; then
  WITH_CCACHE=1
elif [[ $# -eq 1 ]]; then
  echo "usage: $0 [--with-ccache]" >&2
  exit 2
fi

# Do not upgrade the runner's CMake, Ninja, or other image kegs, and do not
# rebuild dependents of the older bottles we pour.
export HOMEBREW_NO_AUTO_UPDATE=1
export HOMEBREW_NO_INSTALL_UPGRADE=1
export HOMEBREW_NO_INSTALLED_DEPENDENTS_CHECK=1
export HOMEBREW_NO_INSTALL_CLEANUP=1
export HOMEBREW_NO_ENV_HINTS=1
export HOMEBREW_NO_ASK=1
export NRN_CI_DEPS_SOURCE="${NRN_CI_DEPS_SOURCE:-release}"

WORKDIR="$(mktemp -d -t nrn-macos15-intel-bottles.XXXXXX)"
cleanup() { rm -rf "${WORKDIR}"; }
trap cleanup EXIT

fetch_one() {
  local id="$1" try
  for try in 1 2 3; do
    if "${SCRIPT_DIR}/fetch.sh" "${id}" "${WORKDIR}"; then
      return 0
    fi
    echo "fetch failed (try ${try}): ${id}" >&2
    sleep 15
  done
  echo "error: fetch failed for ${id}" >&2
  return 1
}

manifest_file() {
  python3 -c 'import json,sys; print(json.load(sys.stdin)["file"])' \
    <<<"$(python3 "${SCRIPT_DIR}/_manifest.py" get "$1")"
}

receipt_path() {
  local formula="$1" cellar
  cellar="$(brew --cellar "${formula}" 2>/dev/null || true)"
  if [[ -z "${cellar}" || ! -d "${cellar}" ]]; then
    return 1
  fi
  find "${cellar}" -name INSTALL_RECEIPT.json -print -quit
}

poured_from_bottle() {
  local formula="$1" receipt
  receipt="$(receipt_path "${formula}" || true)"
  if [[ -z "${receipt}" ]]; then
    return 1
  fi
  python3 -c 'import json,sys; raise SystemExit(0 if json.load(open(sys.argv[1])).get("poured_from_bottle") else 1)' \
    "${receipt}"
}

# mode is "must" (fail if the keg exists but was not poured) or "keep"
# (leave an image keg alone, including one that was not poured).
pour_bottle() {
  local mode="$1" id="$2" tab_id="$3" formula="$4"
  local bottle_name log
  if brew list --versions "${formula}" >/dev/null 2>&1; then
    if poured_from_bottle "${formula}"; then
      echo "${formula} already poured from a bottle"
      return 0
    fi
    if [[ "${mode}" == "must" ]]; then
      echo "error: ${formula} is installed but was not poured from a bottle" >&2
      exit 1
    fi
    echo "${formula} already installed; leaving the image keg"
    return 0
  fi

  fetch_one "${id}"
  fetch_one "${tab_id}"
  bottle_name="$(manifest_file "${id}")"
  if [[ ! -f "${WORKDIR}/${bottle_name}" ]]; then
    echo "error: missing bottle ${bottle_name}" >&2
    exit 1
  fi
  # The tab must sit beside the tarball. brew strips ".bottle.N.tar.gz"
  # down to ".bottle.json" when it looks for the sibling.
  log="$(mktemp)"
  if ! brew install --ignore-dependencies --formula "${WORKDIR}/${bottle_name}" >"${log}" 2>&1; then
    cat "${log}" >&2
    echo "error: brew install of ${formula} bottle failed" >&2
    rm -f "${log}"
    exit 1
  fi
  if grep -E -q 'from source|==> make |==> \./configure|==> cmake ' "${log}"; then
    cat "${log}" >&2
    echo "error: ${formula} built from source; refusing to continue" >&2
    rm -f "${log}"
    exit 1
  fi
  if ! grep -q 'Pouring ' "${log}"; then
    cat "${log}" >&2
    echo "error: ${formula} install did not pour a bottle" >&2
    rm -f "${log}"
    exit 1
  fi
  rm -f "${log}"
  if ! poured_from_bottle "${formula}"; then
    echo "error: ${formula} receipt is not poured_from_bottle" >&2
    exit 1
  fi
  echo "poured ${formula} from ${bottle_name}"
}

require_present() {
  local formula
  for formula in "$@"; do
    if ! brew list --versions "${formula}" >/dev/null 2>&1; then
      echo "error: ${formula} is not installed. Refusing to brew install it (no Intel bottle)." >&2
      exit 1
    fi
  done
}

# GCC's bottled runtime closure, then MPI. Image kegs are kept when present
# so cmake, ninja, lz4, xz, zstd, and openssl are not rebuilt.
pour_bottle keep macos15-intel-gmp-6.3.0 macos15-intel-gmp-6.3.0-tab gmp
pour_bottle keep macos15-intel-isl-0.28 macos15-intel-isl-0.28-tab isl
pour_bottle keep macos15-intel-mpfr-4.2.2 macos15-intel-mpfr-4.2.2-tab mpfr
pour_bottle keep macos15-intel-libmpc-1.4.1 macos15-intel-libmpc-1.4.1-tab libmpc
pour_bottle keep macos15-intel-lz4-1.10.0 macos15-intel-lz4-1.10.0-tab lz4
pour_bottle keep macos15-intel-xz-5.8.3 macos15-intel-xz-5.8.3-tab xz
pour_bottle keep macos15-intel-zstd-1.5.7_1 macos15-intel-zstd-1.5.7_1-tab zstd
pour_bottle keep macos15-intel-openssl-3-3.6.3 macos15-intel-openssl-3-3.6.3-tab openssl@3

pour_bottle must macos15-intel-libevent-2.1.13 macos15-intel-libevent-2.1.13-tab libevent
pour_bottle must macos15-intel-hwloc-2.14.0 macos15-intel-hwloc-2.14.0-tab hwloc
pour_bottle must macos15-intel-pmix-6.1.0 macos15-intel-pmix-6.1.0-tab pmix
pour_bottle must macos15-intel-prrte-4.1.0_1 macos15-intel-prrte-4.1.0_1-tab prrte

require_present json-c libunistring
pour_bottle must macos15-intel-gettext-1.0 macos15-intel-gettext-1.0-tab gettext
pour_bottle keep macos15-intel-ncurses-6.6 macos15-intel-ncurses-6.6-tab ncurses
pour_bottle must macos15-intel-readline-8.3.3 macos15-intel-readline-8.3.3-tab readline
pour_bottle must macos15-intel-flex-2.6.4_2 macos15-intel-flex-2.6.4_2-tab flex
pour_bottle must macos15-intel-bash-5.3.15 macos15-intel-bash-5.3.15-tab bash
pour_bottle must macos15-intel-libomp-22.1.8 macos15-intel-libomp-22.1.8-tab libomp
pour_bottle must macos15-intel-gcc-16.2.0 macos15-intel-gcc-16.2.0-tab gcc
# Current automake has no Intel bottle. MUSIC autogen.sh needs one, and
# building 1.20 from source is the next thing the Intel install would compile.
pour_bottle must macos15-intel-automake-1.18.1_1 macos15-intel-automake-1.18.1_1-tab automake

# mpich and open-mpi both install MPI compiler wrappers. Pour mpich, unlink
# it, then pour open-mpi. That is the same end state as the old brew lines.
brew unlink open-mpi >/dev/null 2>&1 || true
brew unlink openmpi >/dev/null 2>&1 || true
pour_bottle must macos15-intel-mpich-5.0.1 macos15-intel-mpich-5.0.1-tab mpich
brew unlink mpich || true
pour_bottle must macos15-intel-open-mpi-5.0.10 macos15-intel-open-mpi-5.0.10-tab open-mpi

if [[ "${WITH_CCACHE}" -eq 1 ]]; then
  pour_bottle keep macos15-intel-blake3-1.8.7 macos15-intel-blake3-1.8.7-tab blake3
  pour_bottle keep macos15-intel-fmt-12.2.0 macos15-intel-fmt-12.2.0-tab fmt
  pour_bottle keep macos15-intel-hiredis-1.4.1 macos15-intel-hiredis-1.4.1-tab hiredis
  pour_bottle keep macos15-intel-xxhash-0.8.3 macos15-intel-xxhash-0.8.3-tab xxhash
  pour_bottle must macos15-intel-ccache-4.14 macos15-intel-ccache-4.14-tab ccache
  pour_bottle must macos15-intel-coreutils-9.11 macos15-intel-coreutils-9.11-tab coreutils
fi

# packaging/python/build_wheels.bash looks at opt/openmpi (no hyphen).
# packaging/python/test_wheels.sh uses opt/open-mpi and `brew link openmpi`.
OPT="$(brew --prefix)/opt"
if [[ -d "${OPT}/open-mpi" && ! -e "${OPT}/openmpi" ]]; then
  ln -s open-mpi "${OPT}/openmpi"
fi
if [[ -d "${OPT}/openmpi" && ! -e "${OPT}/open-mpi" ]]; then
  ln -s openmpi "${OPT}/open-mpi"
fi

# Same switch test_wheels.sh uses. Leave Open MPI linked and MPICH unlinked.
brew unlink openmpi
brew link mpich
brew unlink mpich
brew link openmpi

if [[ -d "${OPT}/open-mpi" && ! -e "${OPT}/openmpi" ]]; then
  ln -s open-mpi "${OPT}/openmpi"
fi
if [[ -d "${OPT}/openmpi" && ! -e "${OPT}/open-mpi" ]]; then
  ln -s openmpi "${OPT}/open-mpi"
fi

test -d "${OPT}/mpich/include"
test -x "${OPT}/mpich/bin/mpirun"
if [[ -d "${OPT}/open-mpi/include" ]]; then
  test -x "${OPT}/open-mpi/bin/mpirun"
elif [[ -d "${OPT}/openmpi/include" ]]; then
  test -x "${OPT}/openmpi/bin/mpirun"
else
  echo "error: neither opt/open-mpi/include nor opt/openmpi/include exists" >&2
  exit 1
fi

for formula in gcc mpich open-mpi flex hwloc libevent pmix prrte bash libomp readline gettext automake; do
  if ! poured_from_bottle "${formula}"; then
    echo "error: ${formula} was not poured from a bottle" >&2
    exit 1
  fi
done

echo "macos-15-intel bottles poured (gcc $(brew list --versions gcc))"
