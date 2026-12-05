#!/usr/bin/env bash
set -ex

# 3.12 stays first, so it is the default interpreter (Cython and the NumPy
# headers). 3.11 is last, matching the MinGW installer. No arguments builds
# against this list. ABI3 is off in the cmake line: an abi3 build rejects
# 3.11, and this package ships the Python extension modules for each version.
default_pythons="python3.12 python3.13 python3.14 python3.15 python3.11"

if test "$RX3D_OPT" = "" ; then
  RX3D_OPT=1 # a value of 2 takes much longer to build
fi

# If all the pythons are universal, then so is NEURON.
# Otherwise $CPU

# The macOS package static-links BSD libedit. ncurses is the termcap.
# Build it with nrn/packaging/python/build_static_ncurses_osx.bash.
# Do not put a GNU readline prefix on the search path.
READLINE_LIST="/opt/nrnwheel/arm64/ncurses"

CPU=`uname -m`

universal="yes" # changes to "no" if any python not universal

args="$*"
if test "$args" = "" ; then
  args="$default_pythons"
fi

MPI_LIST="/opt/homebrew/opt/openmpi/include;/opt/homebrew/opt/mpich/include"

# sysconfig.get_platform() encodes MACOSX_DEPLOYMENT_TARGET and archs,
# e.g. "macosx-10.9-universal2" or "macosx-10.15-universal2". The python.org
# interpreters on this machine do not all report the same target (3.11 and
# 3.12 say 10.9, 3.13 says 10.13, 3.14 and 3.15 say 10.15). NEURON requires
# 10.15, forced below, so a mismatch is printed and does not abort.
mac_platform=""
for i in $args ; do
  last_py=$i
  mplat=`$i -c 'import sysconfig; print(sysconfig.get_platform())'`
  echo "platform for $i is $mplat"
  if test "$mac_platform" = "" ; then
    mac_platform=$mplat
  fi
  if test "$mac_platform" != "$mplat" ; then
    echo "$i platform \"$mplat\" differs from previous python \"$mac_platform\"."
#    exit 1
  fi
done

# extract MACOSX_DEPLOYMENT_TARGET and archs from mac_platform
macosver=`$last_py -c 'import sysconfig; print(sysconfig.get_platform().split("-")[1])'`
archs=`$last_py -c 'import sysconfig; print(sysconfig.get_platform().split("-")[2])'`
if test "$archs" != "universal2" ; then
  universal=no
fi

# Arrgh. Recent changes to nrn source require at least 10.15!
macosver=10.15
mac_platform=macosx-$macosver-$archs

export MACOSX_DEPLOYMENT_TARGET=$macosver
echo "MACOSX_DEPLOYMENT_TARGET=$MACOSX_DEPLOYMENT_TARGET"

if test "$NRN_SRC" == "" ; then
  NRN_SRC=`pwd`
fi
NRN_BLD=$NRN_SRC/build
NSRC=$NRN_SRC
export NSRC

if [ "$(git -C "${NRN_SRC}" rev-parse --is-shallow-repository)" = 'true' ]; then
    printf 'ERROR: repository at path %s is shallow, please unshallow it (possibly via `git [pull|fetch] --unshallow`)\n' "${NRN_SRC}"
    exit 1
fi

NRN_INSTALL=/Applications/NEURON
export PATH=$NRN_INSTALL/bin:$PATH

rm -r -f $NRN_INSTALL
cd $NRN_SRC
mkdir -p $NRN_BLD
rm -r -f $NRN_BLD/*
cd $NRN_BLD

PYVS="py" # package file name suffix, e.g. py-312-313-314-315-311
pythons="" # will be arg value of NRN_PYTHON_DYNAMIC
for i in $args ; do
  PYVER=`$i -c 'from sys import version_info as v ; print (str(v.major) + str(v.minor)); quit()'`
  PYVS=${PYVS}-${PYVER}
  pythons="${pythons}${i};"
done

archs_cmake="" # arg for CMAKE_OSX_ARCHITECTURES, eg. arm64;x86_64
if test "$universal" = "yes" ; then
  archs_cmake='-DCMAKE_OSX_ARCHITECTURES=arm64;x86_64'
fi

# The reason for the "-DCMAKE_PREFIX_PATH=/usr/X11" below
# is to definitely link against the xquartz.org installation instead
# of the one under /opt/homebrew/ (which I think came
# from brew install gedit). User installations are expected to have the
# former and would only accidentally have the latter.

cmake .. -G Ninja -DCMAKE_INSTALL_PREFIX=$NRN_INSTALL \
  -DNRN_ENABLE_MPI_DYNAMIC=ON \
  -DNRN_MPI_DYNAMIC="$MPI_LIST" \
  -DPYTHON_EXECUTABLE=`which python3` -DNRN_ENABLE_PYTHON_DYNAMIC=ON \
  -DNRN_ENABLE_ABI3=OFF \
  -DNRN_PYTHON_DYNAMIC="$pythons" \
  -DIV_ENABLE_X11_DYNAMIC=ON \
  -DNRN_ENABLE_CORENEURON=OFF \
  -DNRN_RX3D_OPT_LEVEL=$RX3D_OPT \
  -DNRN_WHEEL_STATIC_READLINE=ON \
  $archs_cmake \
  -DCMAKE_PREFIX_PATH="/usr/X11;$READLINE_LIST" \
  -DCMAKE_C_COMPILER=clang -DCMAKE_CXX_COMPILER=clang++

ninja install

if test "$universal" = "yes" ; then
  _temp="`lipo -archs $NRN_INSTALL/share/nrn/demo/release/$CPU/special`"
  if test "$_temp" != "x86_64 arm64" ; then
    echo "universal build failed. lipo -archs .../special is \"$_temp\" instead of \"x86_64 arm64\""
    exit 1
  fi
fi
$NRN_INSTALL/bin/neurondemo -c 'quit()'

chk () {
  # Can launch python and import neuron
  # only needs PYTHONPATH
  (
    export PYTHONPATH=$NRN_INSTALL/lib/python
    $1 -c 'from neuron import test; test()'
    $1 -c 'from neuron.tests import test_rxd; test_rxd.test(); quit()'
  )
  return # need to work out the multiprocessing problem
  # Launching nrniv does not need NRN_PYLIB and PYTHONHOME
  (
    $NRN_INSTALL/bin/nrniv -python -pyexe $1 -c 'import neuron ; neuron.test() ; quit()'
    $NRN_INSTALL/bin/nrniv -python -pyexe $1 -c 'from neuron.tests import test_rxd; test_rxd.test(); quit()'
  )
}

# test basic functionality
for i in $args ; do
  chk $i
done

# Serial foreign ctest of this install prefix, before ninja macpkg strips,
# codesigns, and notarizes. Oldest and newest configured Pythons. A failure
# exits here, so the package is not signed. Packages are installed into a
# venv under the build tree. NRN_FOREIGN_ROOT stays the install prefix.
foreign_ctest () {
  py_abs=$("$1" -c 'import sys; print(sys.executable)')
  py_mm=$("$py_abs" -c 'from sys import version_info as v; print("%d.%d" % (v.major, v.minor))')
  py_key=$("$py_abs" -c 'from sys import version_info as v; print(v.major * 100 + v.minor)')
  # 3.10.7 has no cp315 wheel. NumPy ceilings match the wheel lockfile.
  # The venv does not see framework site-packages, and neuron.test imports NumPy.
  if test "$py_key" -ge 315 ; then
    mpl='matplotlib==3.11.2'
    npy='numpy>=2.5.2,<=2.5.4'
  elif test "$py_key" -ge 314 ; then
    mpl='matplotlib==3.10.7'
    npy='numpy>=2.3.2,<=2.3.3'
  else
    mpl='matplotlib==3.10.7'
    npy='numpy<=2.2.3'
  fi
  vdir="${NRN_BLD}/foreign-venv-${py_mm}"
  rm -rf "$vdir"
  "$py_abs" -m venv "$vdir"
  vpy="${vdir}/bin/python"
  echo "foreign ctest on Python ${py_mm} (${vpy}), base ${py_abs}"
  "$vpy" -m pip install --disable-pip-version-check --only-binary=:all: \
    "$npy" \
    'pytest==9.1.1' \
    "$mpl" \
    'plotly==7.1.0' \
    'anywidget==0.11.0' \
    'find-libpython==0.5.1'
  fdir="${NRN_BLD}/foreign-ctest-${py_mm}"
  rm -rf "$fdir"
  env -u PYTHONPATH -u NEURONHOME \
    cmake -S "${NRN_SRC}/test/foreign" -B "$fdir" \
      -DNRN_FOREIGN_PYTHON="$vpy" \
      -DNRN_FOREIGN_ROOT="$NRN_INSTALL" \
      -DNRN_FOREIGN_CI=ON
  env -u PYTHONPATH -u NEURONHOME \
    cmake --build "$fdir" --target foreign --parallel
  env -u PYTHONPATH -u NEURONHOME \
    ctest --test-dir "$fdir" -L serial --output-on-failure --timeout 600 -j4
}

git -C "${NRN_SRC}" submodule update --init -- test/rxd/testdata
# A normal checkout has README.md and a .git gitfile, not README or a .git
# directory. After submodule update, fail only when the data is absent.
if test ! -d "${NRN_SRC}/test/rxd/testdata/rxdtests" ; then
  echo "test/rxd/testdata is missing. Not signing or notarizing." >&2
  exit 1
fi

min_py=""
max_py=""
min_key=0
max_key=0
for i in $args ; do
  py_key=$("$i" -c 'from sys import version_info as v; print(v.major * 100 + v.minor)')
  if test "$min_py" = "" || test "$py_key" -lt "$min_key" ; then
    min_py=$i
    min_key=$py_key
  fi
  if test "$max_py" = "" || test "$py_key" -gt "$max_key" ; then
    max_py=$i
    max_key=$py_key
  fi
done

trap 'echo "Foreign ctest failed. Not signing or notarizing." >&2' ERR
foreign_ctest "$min_py"
if test "$max_py" != "$min_py" ; then
  foreign_ctest "$max_py"
fi
trap - ERR

describe="$(git -C "${NRN_SRC}" describe)"
macos=macos${MACOSX_DEPLOYMENT_TARGET}
PACKAGE_FULL_NAME=nrn-${describe}-${mac_platform}-${PYVS}.pkg
PACKAGE_FILE_NAME=$NRN_BLD/src/mac/build/NEURON.pkg

#/Applications/Packages.app from
# http://s.sudre.free.fr/Software/Packages/about.html
# For mac to do a productsign, need my developerID_installer.cer
# and Neurondev.p12 file. To add to the keychain, double click each
# of those files. By default, I added my certificates to the login keychain.

# Will sign the binaries, construct above
# mentioned PACKAGE_FILE_NAME, request notarization from
# Apple, and staple the package.
if ! ninja macpkg ; then 
  echo "ninja macpkg failed. (because of notarization failure?)"
  echo "Not creating $PACKAGE_FULL_NAME"
  echo "  from $PACKAGE_FILE_NAME"
  exit 1
fi

# Copy the package to $HOME/$PACKAGE_FULL_NAME
# You should then manually upload that to github.
cp $PACKAGE_FILE_NAME $HOME/$PACKAGE_FULL_NAME

echo "
  Manually upload $HOME/$PACKAGE_FULL_NAME to github
"
