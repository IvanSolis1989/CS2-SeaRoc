# SeaRoc Next 场景分块草稿

`scripts/next_layout.py` 把 `next_scene.py` 的世界米制设计与已有总规分期、具体原生资产和现状道路意向绑定，输出各局可以审阅的 `plan_parts` 分块草稿。转换在本地完成。输出的 `authorization` 恒为 `null`。用户提供的坐标属于设计输入，现场接续、保护条件和施工可行性仍由原有流程核定。

| 设计对象 | 草稿表达 | 当前边界 |
| --- | --- | --- |
| 学校或其他已映射建筑 | 按现有服务归属输出 `facilities`，复用 `place=free` | 须有对应的原生建筑资产资料、设计轮廓内的显式锚点和朝向。水岸资产需要另用常规岸线规划 |
| 场景普通步道 | 归慢行与停车局，复用场景候选节点和 `net=path` 链路 | 明确选用具有 `Pathway` 层、宽度和坡度资料的资产。场景宽度与资产宽度可不同，现场高程和接续仍待核 |
| 现状道路树带等升级 | 归路网局，复用 `upgrades[].segments` | 仅接收显式给出的道路方向、几何、侧别和升级项。升级的是完整目标段，方向以 `from→to` 为准，具体路型是否支持仍由原校验和桥处理 |
| 独立树木 | 记录在 `tree_candidates` | .8 的 `/build/place` 支持原生树资产。现有总规的设施占地、编单和读回按建筑契约处理，当前无独立树木分块及读回路径 |
| 铺装、花带、台阶、独立灯具、座椅及其它细部 | 按实际设计类型列入 `unplaced`，保留场景原有 `scene_suppressed` | 当前总规没有对应的规划写入集合。路灯升级与点状灯具、路段树带与逐棵树分别记录 |

生成时不会把景观树种名称猜成真实资产，也不会把设计图中的树点批量改成路侧树带。示意站点保留设计清单，所有对象都标记 `ILLUSTRATIVE_GEOMETRY`。

## 命令与输入

先读草稿审阅摘要，复制输出的 `scene_sha256` 和 `base_sha256` 作为后续绑定的指纹。

```powershell
python scripts/next_layout.py --scene draft/scene.json --plan draft/base.json
```

绑定为一个 JSON 对象。以下给出字段形状，具体资产和坐标应来自已留存的项目资料。

```text
scene_sha256                         命令输出的完整场景指纹
base_sha256                          现有 city_plan 内容指纹
phase                                原方案已有分期号
prefabs[真实资产名]                   已保存的对应 /prefabs/info 完整响应
buildings[场景 ID]                   {prefab, service, at: [x, z], rotation}
walk_prefab                          步道采用的真实资产名
trees[场景 ID]                       独立树采用的真实资产名
tree_catalog                         原生 /prefabs?category=tree 或 Next 树目录的完整响应
roadside_upgrades[]                  {id, side, upgrades, segments}
roadside_upgrades[].segments[]       {prefab, from: [x,z], to: [x,z], controls?, y?, native?}
```

`rotation` 用 `city_plan` 的原生朝向，0 指北，90 指东。树目录需要完整、未截断的树类响应，所选名称须精确且唯一，原生 `locked=false`。支持 .8 的树类目录报告及 Next 专用树目录报告。道路升级仅提供 .8 已有的草带、树带、拓宽人行道、隔音屏、停车、照明与中央分隔带绿化。未知或较新选项会使这条升级进入审阅清单，避免把一组意图截成含义不同的请求。相同资产若在原方案已有记录，沿用同一响应，资料冲突需先由方案编制者核对。

```powershell
python scripts/next_layout.py --scene draft/scene.json --plan draft/base.json --bindings draft/bindings.json --out-dir draft/layout-review
```

目标目录须为新目录。输出每局一份原有命名的 `<agent>.json` 和一份 `layout-review.json`。旧方案和输出目录内的既有文件受到保留。与原方案已有条目撞号的草稿被拒，避免将新增设计当成覆盖旧条目。审阅清单逐项给出未纳入的原因，并按对象类型计数。所选步道资产的原生宽度与设计宽度不同时，`asset_variations` 逐项记录两个数字。输出的道路升级和步道仍需经过原分块及总体方案核验。

```powershell
python scripts/plan_parts.py check --plan draft/base.json --part draft/layout-review/public-services-agent.json --snapshot evidence/raw_current.json --phases 3
```

示例用第 3 期，实际取绑定的原方案分期。其他局应检查各自文件。合并仍由总控按现有 `plan_parts.py merge` 办理，后续审批、TIA、保护和施工由既有角色与入口负责。生成器只向独立草稿目录输出，拒绝把目标设为原方案的分块目录，不产生工单。

## 源码与离线验证

复用 `scripts/plan_parts.py` 的归属和分块结构，`scripts/city_plan.py` 的原生资产、分期、设施与道路升级格式。桥接范围对齐仓库 `docs/upstream-lock.json` 锁定的 Apache-2.0 上游及同版源码 `RequestHandlers.Build.cs`、`RequestHandlers.Placement.cs`、`RoadUpgradeRules.cs`。上游工具说明见 [Cities Skylines 2 MCP](https://github.com/LancerComet/cities-skylines-2-mcp)。

```powershell
python -m unittest discover -s scripts/tests -p test_next_layout.py
```

测试使用实际场景生成器和合成快照，验证分块读回、标准拼装、建筑与道路升级的步骤展开、遗漏归类、错指纹和旧文件保护。现场道路、资产解锁状态及施工效果需用实际存档核实。
