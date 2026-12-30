# SeaRoc Next · 城市建设工作台

当前交付面向 Windows 和游戏 1.7.0f1。沿用已投用的单一 CS2MCP、工程分块、审批、点名执行、基准档和实际读回。所有设计工具可在游戏未运行时工作。工作台没有游戏写入口，以下步骤也不是施工前置流程。

## 从工作台开始

逐车道连接、保护左转、独立行人相位和走廊配时的离线演示与适配范围见[路口与走廊优化](../traffic-next.md)。

在仓库根目录打开终端。生成示例时选一个新的输出目录。演示用三处虚拟场址，各有三张 SVG 和三份 JSON。它与本城资料分开保存。

~~~powershell
python scripts/searoc_next.py --demo --out "$env:TEMP/SeaRoc-demo"
~~~

本地有 Placemaker 2.0.5 时，可以把三张真实生成的概念效果图放进演示页。下例的包路径指向含 Generator 子目录的位置。如果使用了不同的发布目录，在命令中换成真实位置。

~~~powershell
python scripts/next_placemaker.py --package-root "D:/Mods/Placemaker/v2.0.5" --demo --out "$env:TEMP/SeaRoc-models"
python scripts/searoc_next.py --demo --gallery "$env:TEMP/SeaRoc-models" --out "$env:TEMP/SeaRoc-gallery"
~~~

使用 `python scripts/searoc_next.py --local --out 本机工作台` 可直接汇总本仓已存运营记录、本机组合与 Road Builder 文件。需要持续更新时附加 `--watch`，输入文件有变化才有新事实。浏览器中已经打开的静态页面需要刷新才能显示新文件。不要把生成的页面或组合信息提交到 Git。也可用 PowerShell 7 显式传入结果文件。

~~~powershell
$out = Join-Path $env:TEMP ("SeaRoc-" + (Get-Date -Format yyyyMMdd-HHmmss))
New-Item -ItemType Directory -Path $out | Out-Null
python -X utf8 scripts/next_ops.py > "$out/ops.json"
python -X utf8 scripts/next_mods.py inventory --output "$out/mods.json"
python -X utf8 scripts/searoc_next.py --ops "$out/ops.json" --mods "$out/mods.json" --out "$out/view"
~~~

| 要做的事 | 工具与实际边界 |
| --- | --- |
| 加速划区对账 | 原 plan_executor.verify 一次调用内复用一份全城格网，按 64 m 桶查框。保留重复格心、历史退区和实际占用分项。记录首次读数，未知原生帧不补造。下一次验收和施工写后读回不沿用。 |
| 查看问题和优先级 | [运营变化流](../next-ops.md) 读取审计与工单记录，分开显示待观察、未定、历史对账。不能据此确认实时状态或批准施工。 |
| 管理模组组合 | [盘点与对比](../next-mods.md) 分开记录目录、配置、缓存和历史日志。下载、放进 Mods、程序加载、产生有效数据是四件事。 |
| 地图与就业 | [离线导入](../next-import.md) 消费 Carto 和 InfoLoom 导出，坐标和日期不能互相代替。Building Use、Resource Locator 仅辅助定位，没有取用删除库存等动作。 |
| 道路与信号 | [路谱和路口](../next-streets.md) 读取 Road Builder 实际道路配置，输出六组断面对照。Traffic、TLE 为设计与读回对账，未接管原生车道和信号。 |
| 设计与施工衔接 | [街景生成](../next-scene.md) 处理临街、入口、地块和保护面。[分块转换](../next-layout.md) 用显式映射输出建筑、步道、道路升级的独立分块草稿。示意图不直接发建。树和缺落地路径的装饰分别列出。 |
| 建筑模型 | [Placemaker 离线生成器](../next-placemaker.md) 使用用户本地的 2.0.5 官方包，读取建筑体块和 3/4 视角 PNG。示例是独立设计，不表示游戏已经建成。 |
| 只读扩展 | [同桥补丁](../next-bridge.md) 与[采数入口](../next-feed.md) 增加版本化实体、变化批次、装饰目录三类 GET。原 .8 不含这些路径。只有指定采数角色能使用该扩展，沿用现有协作式权限模型。 |

## MOD 组合与退回

[32 项目录](mod-catalog.json) 保留提案分级，用途和风险分列。版本为资料登记时的目标。生产与试验组合分开管理，安装候选不等于推荐全开。

- 数据组合含 [Carto](https://mods.paradoxplaza.com/mods/87428/Windows)、[InfoLoom](https://mods.paradoxplaza.com/mods/91433/Windows)、[Building Use](https://mods.paradoxplaza.com/mods/94762/Windows) 和 [Resource Locator](https://mods.paradoxplaza.com/mods/99048/Windows)。保留 Unified Icon Library。CSV 或 GIS 数据由各模组各自的导出功能提供，不由安装自动生成。
- 造景组合含 [Advanced Line Tool](https://mods.paradoxplaza.com/mods/75816/Windows)、[Tree Controller](https://mods.paradoxplaza.com/mods/75993/Windows) 和 [Placemaker](https://mods.paradoxplaza.com/mods/163638/Windows)。只使用明确选择的场地，保留原有建筑和出入口。未经允许不启用后台扩张。未给第三方工具自动写入或第二施工员权限。
- 本地 Mods 包可能对所有组合可见，切换启动器组合不能保证禁用本地包。相同产品不要同时用本地包与 PDX 订阅安装。Traffic 和 TLE 只置于独立试验目录。Traffic 接替车道系统，TLE 与其他 TLE 派生版不能叠加。未验证的模拟公式变更不进入同一归因口径。
- 还原时先退出，按安装记录将此次增加的本地包移出 Mods，恢复原桥双件与原有组合，再从对应安全档开始。不要删除旧资源、覆盖城市原档或在缺失自定义路型时另存覆盖。未经授权不分发第三方 DLL、资产或存档。

## 开发回归

~~~powershell
python scripts/sync_agents.py --check
python -m unittest discover -s scripts/tests -p "test_*next*.py"
python -m unittest discover -s scripts/tests
~~~

与施工无关。空间投影和 GeoPackage 的可选依赖见导入说明。原工具源码契约测试使用 [已锁定的上游检出](../construction-portability.md)。桥原生回放与编译命令在上述补丁说明中。仅桥端开始登记、网站标兼容或测试通过，均不能证明实机已顺利加载和共存。
