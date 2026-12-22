# GitHub 上可整合的 CS2 AI、MCP、脚本与 Mod（2026-12-22）

按关键词、主题标签和代码内容检索，去重后约 220 个仓库，其中 70 多个看了源码或核对了许可证。只在线阅读，没有克隆、编译或进游戏验证。许可证以仓库里的 LICENSE 文件为准。

判断口径：对“新地图、AI 出总规、分期施工”是否有真实收益；我们是否已经有；许可证能否移植。我们只允许一个施工 Mod，所以别人的 Mod 只能移植源码或借鉴思路，不能一起装。

## 建议整合

| 次序 | 做什么 | 来源 | 许可证 | 改动量 |
| --- | --- | --- | --- | --- |
| 1 | 成片路网一次预演、一次落地，支持三次曲线、共享端点、T 接、十字切段和路段回读；端点吸附加高差过滤 | [nachocheesedog/cs2-mcp](https://github.com/nachocheesedog/cs2-mcp) 的 `mod/Operations.cs`；高差过滤取 [Evity](https://github.com/Evity/cities-skylines-2-mcp) 的 `RequestHandlers.Roads.cs` | MIT；Apache-2.0 | 中到大 |
| 2 | 公交站点和线路的真预演 | 自有代码：现有公交工具已会寻路和校验，只差接入预演 | — | 小 |
| 3 | 桥内直接读信息面板的数字，自动与 `/city/facts` 对账 | Evity 的 `RequestHandlers.Infoview.cs`（原作者 [rizrmdhn](https://github.com/rizrmdhn/cities-skylines-2-mcp)） | Apache-2.0 | 小到中 |
| 4 | 总规几何检查：快速路平交、道路与铁路平交、转弯半径、曲线内纵坡、净空、贴着旧路平行 | [mayorgergich/cs2-city-manager](https://github.com/mayorgergich/cs2-city-manager) 的 `plan.py`；nachocheesedog 的 `server/tools10.py`、`geom.py` | MIT | 小到中，纯 Python |
| 5 | 沿弯曲主干生成支路、施工前预测分区深度损失、修正道路半格对齐造成的分区裂缝 | nachocheesedog 的 `server/tools12.py`、`zoning.py`、`align.py` | MIT | 中 |
| 6 | 参数化立交，在预制件覆盖不了时使用 | nachocheesedog 的 `server/tools11.py`；[zilianli/section2change](https://github.com/zilianli/section2change) 的生成层 | MIT | 大，前几项验收后再定 |

- 第 1 项是目前最大的缺口：现在逐段施工，预演也查不出同批道路之间的冲突。
- 第 1–3 项要改桥，应编进同一个 DLL。桥版本一变，原有对表登记就失效，分开做要重复对表。
- 第 3 项的 54 行对表清单里约有 27 行可望自动核对，其余仍要人看。
- nachocheesedog 是我们已登记的地形捐赠者，此前只取了地形部分。它没有 1.7 的验证记录，半径检查用的是现实车速公式，移植时换成预制件数据，或只作提示。

核对的提交：nachocheesedog `20bb131ba863`、Evity `2db5514ece52`、rizrmdhn `f1470d44cc6e`、mayorgergich `85365cd7e3c9`、section2change `12c1d17c6430`。

## 有用但不急

| 项目 | 许可证 | 可取之处 |
| --- | --- | --- |
| [LancerComet PR #5](https://github.com/LancerComet/cities-skylines-2-mcp/pull/5) | Apache-2.0 | 路口禁左、禁右、禁直，约 40 行 |
| [dragonofmercy/Cs2NetworkMultitoolReborn](https://github.com/dragonofmercy/Cs2NetworkMultitoolReborn) | MIT | 一次提交多条道路的写法，高架 80 m 切段的原因 |
| [333william333/cs2-map-builder](https://github.com/333william333/cs2-map-builder)、[thedevdavid](https://github.com/thedevdavid/cities-skylines-2-mcp) | MIT、Apache-2.0 | 节点间距和新路净距的实测教训 |
| [Flashbond/Mert-s-ToolBox](https://github.com/Flashbond/Mert-s-ToolBox)、[TNJ2026/CityWeaverMCP](https://github.com/TNJ2026/CityWeaverMCP) | MIT、Apache-2.0 | 多边形整平、坡面和柔化 |
| [WongDarren](https://github.com/WongDarren/cities-skylines-2-mcp) 的 `docs/PLAYBOOK.md` | Apache-2.0 | 公交、立交经验，过转换卡后才能入册 |
| [hurryman2212](https://github.com/hurryman2212/cities-skylines-2-mcp) | Apache-2.0 | 高压线接端子、施工后认回新路 |
| [ottollm](https://github.com/ottollm/cities-skylines-2-mcp) | Apache-2.0 | 预制件为什么锁着，仅里程碑模式需要 |
| [legeling/skylines-map-kit](https://github.com/legeling/skylines-map-kit) | MIT | 人画草图再导入总规的格式 |
| [Kano9420Sana/TransitOpsManager](https://github.com/Kano9420Sana/TransitOpsManager)、[KDanielK/Bottlenecks-CS2-mod](https://github.com/KDanielK/Bottlenecks-CS2-mod) | MIT | 建成后的公交配车、货运堵点体检 |

## 不能用或不建议用

- **不能抄代码**：[Subcontractor](https://github.com/HydrateFrequently/Subcontractor)、[placemaker](https://github.com/jackwrichards/placemaker)（GPL-3.0，并入后整体须按 GPL 开源）；[AutoBusLines、AutoTramLines](https://github.com/amitkrishnanm/AutoBusLines)（保留所有权利）；[InterchangeBuilder-NativeLaneConnections](https://github.com/YansongG-HKU/InterchangeBuilder-NativeLaneConnections)（附加限制条款）；[krzychu124/Traffic](https://github.com/krzychu124/Traffic)、[claude-city](https://github.com/JohannesDam/claude-city)、[cs2-city-assistant](https://github.com/madigec/cs2-city-assistant)、[RailInspector](https://github.com/HanDaWoon/RailInspector)、[cs2-osm-importer](https://github.com/digiphreniac/cs2-osm-importer)（没有许可证）。
- **会绕过守卫**：[agents-plugins](https://github.com/CitiesSkylinesModding/agents-plugins)（MIT）能驱动游戏界面，但调试口可执行任意脚本，绕开工单锁，只适合市长另行批准的排错。
- **重复或无关**：[Stadtgeist](https://github.com/MKI002/CS2-MCP-Stadtgeist)、[airimayor](https://github.com/proj-airi/airimayor)、[SkylinesLink](https://github.com/Vodkakakaka/SkylinesLink) 等 MCP 与我们已有能力重叠；真实地理、出图、统计和娱乐类 Mod 对出总规没有直接帮助。
- **没有现成来源**：按人口和岗位自动生成公交线网。能找到的都不看需求，需要自研。

## 顺带发现的现有问题

1. `scripts/city_plan.py` 不拦快速路平交，也不比对道路与铁路相交。实测两种方案都能通过校验，对应第 4 项。
2. 桥的 `cs2_upgrade_road` 每次从空标志写起，再次升级可能冲掉已有的绿化或隔音，来自源码核对，未实测。加禁转前要先改。
3. 道路半格对齐造成的分区裂缝，我们没有处理。依据是 nachocheesedog 的说明，影响大小未在存档里验证。

## 移植规则

- 只移植 MIT 和 Apache-2.0 代码。动手前先建第三方声明文件，附原版权、许可文本、来源提交和改动说明。
- 新来源登记到 `docs/upstream-lock.json`，按 [上游同步 SOP](../upstream-sync-sop.md) 走隔离候选、离线验证和实机验收。
