#!/bin/sh
# Builds RARLAB's UnRAR (its DLL API) with spt_unrar.cpp, for pyios/nxios/rar.py: RAR archives inside download sites' self-extracting .exe.
#   unrar/build.sh ios  <out.dylib>   on a Mac, with Xcode's iPhone SDK (.github/workflows/unrar-ios.yml): Frameworks/unrar.dylib in the IPA
#   unrar/build.sh host <out>         this machine, for tests/test_rar.py (Linux: a .so; macOS: a .dylib)
# The source is downloaded from rarlab.com and checked against its SHA-256. Two changes are made to it, and checked:
#   file.cpp includes spt_io.hpp (archives read through the converter's callback), and MAXSFXSIZE goes from 4 MB to 64 MB
#   (how far into a self-extracting .exe UnRAR looks for the archive).
# UnRAR's license (license.txt in the source) lets its source be used to handle RAR archives; it may not be used to make a RAR compressor.
set -eu
VER=7.3.2
SHA=f61a1160d6e2ebbda2ad353c8e82f62ab4312f97fde23c6c2c982d25e0014f99
here=$(cd "$(dirname "$0")" && pwd)
kind=$1; out=$2
case "$out" in /*) ;; *) out=$(pwd)/$out ;; esac
work=${UNRAR_WORK:-$(mktemp -d)}
mkdir -p "$work"
tgz=$work/unrarsrc-$VER.tar.gz
[ -f "$tgz" ] || curl -sSfL -o "$tgz" "https://www.rarlab.com/rar/unrarsrc-$VER.tar.gz"
got=$( (sha256sum "$tgz" 2>/dev/null || shasum -a 256 "$tgz") | cut -d' ' -f1)
[ "$got" = "$SHA" ] || { echo "unrarsrc-$VER.tar.gz: SHA-256 $got, expected $SHA" >&2; exit 1; }
b=$work/build-$kind
rm -rf "$b"; mkdir -p "$b"
tar -xzf "$tgz" -C "$b"
b=$b/unrar
cp "$here/spt_io.hpp" "$here/spt_unrar.cpp" "$b/"
cd "$b"
awk '{ print } /^#include "rar.hpp"/ && !done { print "#include \"spt_io.hpp\""; done = 1 }' file.cpp > file.cpp.new && mv file.cpp.new file.cpp
sed -e 's/^#define  MAXSFXSIZE        0x400000$/#define  MAXSFXSIZE        0x4000000/' rardefs.hpp > rardefs.hpp.new && mv rardefs.hpp.new rardefs.hpp
grep -q '^#include "spt_io.hpp"' file.cpp || { echo "file.cpp: could not add spt_io.hpp" >&2; exit 1; }
grep -q 'MAXSFXSIZE        0x4000000$' rardefs.hpp || { echo "rardefs.hpp: could not change MAXSFXSIZE" >&2; exit 1; }
# the library's sources: OBJECTS and LIB_OBJ of UnRAR's makefile (its "lib" target)
objs=$(sed -n '/^OBJECTS=/,/^$/p; /^LIB_OBJ=/p' makefile | sed -e 's/^[A-Z_]*=//' -e 's/\\//g' | tr ' \t' '\n\n' | grep '\.o$' | sort -u)
srcs="spt_unrar.cpp"
for o in $objs; do srcs="$srcs ${o%.o}.cpp"; done
flags="-O2 -std=c++11 -fPIC -DRARDLL -DRAR_SMP -D_FILE_OFFSET_BITS=64 -D_LARGEFILE_SOURCE -Wno-logical-op-parentheses -Wno-switch -Wno-dangling-else"
case $kind in
ios)
    CXX="xcrun -sdk iphoneos clang++ -target arm64-apple-ios15.0"
    LINK="-dynamiclib -install_name @rpath/unrar.dylib -lpthread" ;;
host)
    if [ "$(uname)" = Darwin ]; then CXX=${CXX:-clang++}; LINK="-dynamiclib -lpthread"; else CXX=${CXX:-g++}; LINK="-shared -lpthread"; fi ;;
*) echo "usage: build.sh ios|host <out>" >&2; exit 2 ;;
esac
for s in $srcs; do $CXX $flags -c "$s" -o "${s%.cpp}.o" 2> "${s%.cpp}.log" || { cat "${s%.cpp}.log" >&2; exit 1; }; done
mkdir -p "$(dirname "$out")"
$CXX $LINK -o "$out" $(for s in $srcs; do printf '%s ' "${s%.cpp}.o"; done)
if [ "$kind" = ios ]; then xcrun strip -x "$out"; fi
cp license.txt "$(dirname "$out")/unrar-license.txt"
echo "built $out ($(wc -c < "$out") bytes) from unrarsrc-$VER"
