# Switch 移植工具 · iPhone 版

在 iPhone 上把 Switch 游戏（NSP）转成可安装的 IPA 的转换 App 的全部源码。
不含任何密钥和游戏文件；prod.keys 和 NSP 由使用者自己放进 App 的文件夹。

## 目录

| 目录 | 内容 |
|---|---|
| `app/` | 转换 App：SwiftUI 界面（`Sources/App.swift`）、内置 Python 的启动（`Sources/PyRunner.m`）、xcodegen 工程（`project.yml`） |
| `pyios/nxios/` | App 里运行的 Python 部分：用线程模拟子进程（`proc.py`、`pools.py`）、外部工具的替身（`tools.py`）、入口（`app.py`、`ipa.py`）、在手机上编译链接游戏宿主（`host.py`、`cc.py`）、打包 IPA（`pack.py`，替代 Mac 上的 build_ipa.sh）、图标（`image.py`）、系统字体抽取（`font.py`） |
| `pyios/nxio/` | spirv-cross 改成可在进程内调用的库（`nx_spirv_cross_run`） |
| `pyios/cross_ext.py` | 交叉编译 Python 扩展（pycryptodome、lz4） |
| `nxtools/` | nx_extract 和 dmsh_xlate（C#）编成 iPhone 原生库的工程和入口（`Exports.cs`） |
| `nxcc/` | iPhone 版 clang + ld64.lld（LLVM 21.1.8）的入口 |
| `third_party/` | nxtools 用到的第三方源码 |
| `upstream/nxnative/` | nxnative（MIT）：转换脚本、游戏宿主源码、游戏配置。含本项目对宿主的修改（着色器源码在手机上现场编译：`dm/gfx/nvn/mtl_srclib.*`） |
| `tools/` | `hostkit.py`（生成并核对宿主工具包）、`frameworkify.py`（Python 原生模块改装成 framework）、`sync_upstream.py`（从本机的 nxnative 同步） |
| `.github/workflows/` | 云端构建，见下 |

## 云端构建（GitHub Actions，按顺序）

1. `python-ios.yml`：用 CPython 官方源码编 iPhone 版 Python 3.14 和扩展（pycryptodome、lz4、capstone）
2. `llvm-ios.yml`：LLVM 21.1.8 的 clang + lld 编成 `nxcc.dylib`
3. `native-ios.yml`：`nxtools.dylib`、`nxspirv.dylib`，并检查游戏宿主能编译
4. `host-kit.yml`：宿主工具包（SDK 子集、预编部分、按钮图标字体），并用官方 LLVM 21 按手机上的同一套命令编译链接核对
5. `converter-ios.yml`：把以上全部装进转换 App，输出未签名的 `SPTConvert.ipa`

每一步的产物放在仓库的 Release 里，后面的步骤从那里下载。

第 4、5 步只在私有仓库（自己的私有副本）里上传、编译：宿主工具包和转换 App 里带 iPhone SDK 的文件和取自苹果系统字体的字母，许可不允许公开分发，所以公开仓库的 Release 里没有它们。

## 使用

1. 用自己的签名工具安装 `SPTConvert.ipa`
2. 在“文件”App 的“我的 iPhone › Switch 转换”里放入 `prod.keys`；每个游戏一个文件夹放 NSP（更新、DLC 放在一起）
3. 打开 App，下拉刷新，点游戏开始转换（转换期间留在前台）
4. 生成的 IPA 用分享按钮交给签名工具安装

转出的游戏 IPA 需要 iOS 26，按 A18 编译（iPhone 16 系列或更新）。转换一个游戏约需 NSP 大小 3 倍的空间。
