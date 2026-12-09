# 换成 NX2Apple 引擎（进行中）

电脑端「Switch 移植工具」的 IPA 用的是 NX2Apple（github.com/LNPANDY/NX2Apple，MIT）。
它的引擎 = seedds/nxnative 固定在某个提交（`.upstream-ref`）+ `patches/series` 里的补丁。
在 NX2Apple 的检出里运行 `python3 tools/engine.py sync` 就生成 `engine/`，或者用 `tools/engine.py tree --out DIR` 导出不带 git 的引擎树。

手机端现在的 `upstream/nxnative/` 是从安卓 Switch 2 分支（`tools\s2\nxnative`）同步来的旧 nxnative，所以缺少：

- 启动器设置约 50 项（现在 9 项）：`dm/games/settings.tsv`，以及 `dm/ios/Sources/Launcher*.swift`
- 游戏内菜单、菜单按钮样式和菜单语言：`GameMenu.swift`、`DM_MENU_BUTTON`，以及 l10n
- BC 贴图 CPU 解码（`DM_TEX_BC_CPU`，补丁 0038）、体感 `--motion`、金手指 `--fetch-cheats`（补丁 0075）、`--shader-files`、外置 romfs `--romfs`

2026-12-09 时的规模（pin 12809b7d0fa1，45 个补丁）：

- `scripts/build_ipa_from_nsp.py`：5552 行，旧版 1821 行
- `dm/ios/tools/build_ipa.sh`：622 行，旧版 138 行。手机上由 `pyios/nxios/pack.py`（131 行）代替，要跟着重写
- 新增 `dm/ios/tools/{gen_build,gen_resources,pack_ipa,ios_metal,stage_resources.sh}`。宿主源码文件也变了：`host.py` 的编译清单和 `hostkit.py` 都要更新
- dm/ 下有约 1700 个文件不同

步骤：

1. 用 NX2Apple 的 `tools/engine.py tree` 生成引擎，用 `tools/sync_upstream.py` 换掉 `upstream/nxnative/`
2. 让 `pyios/nxios`（proc、tools、pack、host）跟上新的 build_ipa_from_nsp.py 和 build_ipa.sh
3. 更新 host-kit（SDK 子集、预编对象）以及 native-ios 的宿主编译检查
4. 设置页里灰色的选项逐项打开（`app/Sources/App.swift` 里的 `Pending`）
