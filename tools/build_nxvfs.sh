#!/bin/sh
# 编 nxvfs.dylib（iPhone / iPad，arm64）。不用 Mac：LLVM 的 clang + ld64.lld，SDK 用宿主工具包里的（<App>/hostkit/sdk，或 SDK=…）
# 用法：tools/build_nxvfs.sh <iOS SDK 目录> <输出 nxvfs.dylib>
set -eu
sdk=$1 out=$2
clang -target arm64-apple-ios15.0 -isysroot "$sdk" -O2 -Wall -Wno-unused-function -dynamiclib -fuse-ld=lld \
    -install_name @rpath/nxvfs.dylib -o "$out" "$(dirname "$0")/../nxvfs/nxvfs.c"
