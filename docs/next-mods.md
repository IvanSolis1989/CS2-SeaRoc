# SeaRoc Next 模组盘点与恢复清单

工具读取 Windows 的游戏用户目录，提供当前组合、缓存版本与文件 SHA-256、历史加载线索、已声明依赖和四套用途建议。盘点不影响游戏运行。生成的清单只供离线对照和还原准备，可放到用户目录或仓库忽略的工作目录。

## 命令

```powershell
python -X utf8 scripts/next_mods.py inventory --output next-mods-current.json
python -X utf8 scripts/next_mods.py inventory --user-dir D:/Backups/CS2-user-data --output next-mods-backup.json
python -X utf8 scripts/next_mods.py compare next-mods-current.json next-mods-backup.json --output next-mods-diff.json
```

省略 `--output` 时输出 JSON 到标准输出。指定输出时须给尚不存在的文件，脚本不会覆盖旧清单。默认游戏用户目录是 `%USERPROFILE%/AppData/LocalLow/Colossal Order/Cities Skylines II`。候选建议来自 [mod-catalog.json](next/mod-catalog.json)，可通过 `--catalog` 指明另一份同格式目录。

## 证据口径

| 读入来源 | 可以证明 | 仍需保留的未知 |
| --- | --- | --- |
| `.cache/Mods/playset_config.json` | 当前磁盘活动组合里的明确启用标记及先后顺序 | 当前运行进程是否已采用这份配置。读不全时未知启用按 `null` 保存 |
| `pdx_mods_cache.json` 及 `pdx_mods`、旧 `mods_subscribed` 目录 | 元数据版本、包目录修订号、声明依赖及现存产物哈希 | 目录存在不证明启用。多个修订并存保留；缓存项版本和实际加载修订分别报 |
| `Mods/` | 手放模组目录与已读文件指纹 | 无对应游戏日志时加载保持未证。本地模组独立于 Paradox 组合的启用记录 |
| `Logs/Modding.log`、`Logs/CS2MCP.log` | 最近可辨认的历史会话启用列表与注册记录、已明确加载的 Burst 代码、桥开始注册的版本 | 未列出的模组可能仍曾加载。磁盘 UUID 与日志数字组合 ID 无法直接相等，同名只用于对照各自清单。取数不证明当前进程或存档正在使用该组合 |

工具读取公开模组身份、版本及依赖字段，仅给 DLL、PDB、COK、CID、SO 和单文件 bundle 按实际内容计算哈希。报告不读取密钥、模组设置或游戏存档目录，不运行 DLL，也不复制完整日志。每个包保留相对路径、独立文件哈希及读取状态。配置、磁盘和历史日志可以来自不同时间，报告不承诺原子快照。


公开 ZIP 本地副本保留 `local:<目录名>`。已知目录别名与已读主程序集名一致时，`local_release_source` 给出可能对应的公开发行页。目录名独自匹配仅记 `PACKAGE_NAME_ONLY_UNVERIFIED`。两种提示都不证明 Paradox 订阅、启用或二进制等同；版本对照需原始包哈希等证据。盘点看到对应 PDX 副本或启用记录时提示并存，缓存仍可能只是在磁盘保留。历史日志中本地路径的 Burst 加载记为 `LOCAL_BURST_CODE_LOADED`，与 PDX 的加载修订和组合记录分开。

## 当前与建议组合

- **当前**按活动磁盘组合列出原顺序和本地模组。加载证据仍见每项 `load_evidence`。
- **生产**以原生游戏和已验的单一 SeaRoc 桥为基线。现有 Road Builder 的共享路型、Extra Assets Importer、Extra Networks and Areas、Plop the Growables 和当前资产包在切换前须核存档的实际引用，见 `retain_pending_save_dependency_review`。
- **数据**汇集 Carto、InfoLoom、Building Use、Resource Locator、Skyve 等只供数据导出、观察或管理的候选。缓存元数据里明确的依赖会随组列出，未下载候选的完整依赖还要在选定发行版核实。
- **美术**汇集 Find It、Placemaker、线形工具、贴花等造景候选。放入存档的共享资产或设施影响卸载后的表现，独立保留源与版本。
- **交通**将 Traffic 和原生车道改动识别为所有权风险。Traffic Tool Essentials（TTE，125342）与任一个 Traffic Lights Enhancement（TLE，78960、128911、131571）互斥，TLE 各版本也只选一个。Anarchy 可能改变原生错误处理，独立验证，不能替代项目保护或把预演拒绝自动改为放行。

建议组合用 `RECOMMENDATION_ONLY` 标记。缓存声明的 MOD 依赖按 ID 展开，识别到 DLC 等不同类型时保留未核状态。静态冲突和依赖判断针对已识别的 Paradox ID；仅有本地文件或某篇日志时不会推断同一模组已经在活动组合启用。已验证的发行版、当前存档依赖与玩家实际调整仍需逐项核对，工具无施工准入作用。

## 对照与恢复

`inventory` 输出 `kind=searoc_next_mod_inventory`，`schema_version=1`。统一看板可读 `summary`、`profiles` 和 `issues`。`mods[].key` 使用 `pdx:<ID>` 或 `local:<目录名>`，未能可靠绑定发行 ID 的调查候选用 `catalog:<名称>`。同一模组的磁盘证据保存在 `mods[].packages` 下，历史证据保存在 `mods[].load_evidence` 下。

`compare` 输出 `kind=searoc_next_mod_diff`，按稳定 ID 列新增、移除，以及启用、顺序、版本、哈希、依赖、日志等变化。变更项保留前后字段供审阅。文件未找到或读取不全时，以证据状态区分失去观测和确认变更。

`recovery` 提供原组合启用/停用与顺序、Paradox 发行链接、缓存修订与路径、已记录本地桥产物的哈希。还原所需存档、模组设置和共享资产仍要保留实际已有备份；JSON 不能还原文件，也不能保证平台仍可下载指定修订。

Skyve 已提供完整的组合管理和兼容报告。SeaRoc 的这项工具只补可供看板与离线对账使用的本机证据、文件指纹与差异导出，无需安装 Skyve。上游仓库公开文档可供参照，本实现没有复制上游代码。 [Skyve 项目说明](https://github.com/JadHajjar/Skyve/blob/main/README.md)
