#!/bin/sh
# zbic（任天堂的 zstd 变体，Switch 系统 22.0.0 以后的游戏、Switch 2 游戏的代码要用；GPLv2，https://github.com/kinnay/zbic）编成 iPhone / iPad 的
# Python 扩展（arm64 动态库，放进 Frameworks/zbic.framework，和 tools/frameworkify.py 处理的其他扩展一样）。不用 Mac：LLVM 的 clang + ld64.lld。
# 用法：tools/build_zbic_ios.sh <iOS SDK> <放着 Python.framework 的 Frameworks 目录> <Python 3.14 头文件目录> <输出目录>
set -eu
sdk=$1 fw=$2 inc=$3 out=$4
url=https://files.pythonhosted.org/packages/source/z/zbic/zbic-1.0.1.post1.tar.gz
sha=a798c24aea58f81a0b4bb0226f0f383b7e7f07a9a0150732cb45dc65ac541ff3
mkdir -p "$out/src"
[ -f "$out/zbic.tar.gz" ] || curl -sSfL -o "$out/zbic.tar.gz" "$url"
echo "$sha  $out/zbic.tar.gz" | sha256sum -c - >/dev/null
tar xzf "$out/zbic.tar.gz" -C "$out/src" --strip-components 1
clang -target arm64-apple-ios15.0 -isysroot "$sdk" -O2 -fPIC -DZSTD_ZBIC_SUPPORT=1 -I"$out/src/src" -I"$inc" \
    -dynamiclib -fuse-ld=lld -install_name @rpath/zbic.framework/zbic -F"$fw" -framework Python \
    -o "$out/zbic" "$out/src/src/module.c" "$out/src/src/zstd.c"
cp "$out/src/LICENSE" "$out/LICENSE"
