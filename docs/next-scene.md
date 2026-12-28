# SeaRoc Next 场景图纸与摆件清单

输入地块轮廓、临街路缘、入口和保护面，输出同尺图纸与对应的设计清单。图纸包含俯视平面、入口人视示意、远处体量轮廓和夜景示意。出图不调用游戏。清单状态为 `DESIGN_ONLY`，供规划局拿去核查。

## 快速出图

```powershell
python scripts/next_scene.py --demo --out YOUR_OUTPUT_DIRECTORY
python scripts/next_scene.py --demo --base-only --out YOUR_BASE_ONLY_DIRECTORY
```

文件名为 `{scene}-{variant}.svg` 与同名 `.json`。三种场景为 `west-gate` 西门停车楼、`waterfront` 临港、`east-hill` 东山。三种形态为 `formal` 规整、`clustered` 疏密、`natural` 自然。`--demo` 使用合成几何，共输出九份 SVG、九份 JSON。`--base-only` 去掉示意摆件，便于对照和检查净空。输出可以重复生成，已有不同内容的同名文件会保留。

## 从实际地块出图

```powershell
python scripts/next_scene.py --site SITE.json --scene west-gate --variant natural --out YOUR_OUTPUT_DIRECTORY
```

以下是合成输入示例。用已核地块数据替换坐标，并在 `source` 填实际来源。

```json
{
  "id": "west-gate-example",
  "boundary": [[500,800],[740,800],[740,920],[720,940],[500,940]],
  "frontage": [[500,800],[640,800],[740,800]],
  "inward": "left",
  "depth_m": 140,
  "source": {"kind":"illustrative","label":"合成输入示例"},
  "entrances": {"walk-west":[525,804],"walk-east":[715,804],"vehicle":[618,804]},
  "protection": [{"label":"现有楼保护面","polygon":[[580,872],[660,872],[660,915],[580,915]]}]
}
```

- 世界坐标为米，`x` 向东、`z` 向北。`frontage` 沿路缘填有向折线，`inward` 指地块位于行进方向的哪一侧。`depth_m` 定义模板向内铺开的设计深度，越界与保护冲突会剔除。曲边按折线顶点近似。保留足够的弧线控制资料可减少弯道的几何简化。
- 西门入口使用 `walk-west, walk-east, vehicle`，临港使用 `public-west, public-east, freight`，东山使用 `school, bus, drop-off`。未给的入口标为示意。既有楼、路口净空、水工和保护设施可用面写入 `protection`，使用者可在 `source` 留原始资料定位。输入支持简单多边形，孔洞用保护面表达。
- 可传 `--registry PATH`。输入 `source.save_id` 与 `source.synthetic` 须和空间台账一致。叠加 `spatial_registry.py` 的 `reserved_corridors` 中 `z_layer=0m` 条目。上下层结构若需要保留平面净空，可在地块输入中记录保护面。`source` 可记录帧和修订，生成器只读已有材料，游戏身份及时效由原规划流程核对。
- 株距和退距采用样例设置。点位附沿路缘累计米、向内退距和切线方位。街区稳定 ID、模板版和变体决定种子，每段种植带独立生成。规整等距，疏密以三或五株分组，自然分布在设计带内改变间距和偏移。越界、侵入保护面、压步行净空或与邻近摆件相交的候选留在 `suppressed`。

## 衔接现有规划

JSON 的 `placements` 区分 `tier=basic` 和 `tier=decoration`。基础层为步行线路、主体、铺面和绿地等设计要素。步行候选提供 `Pavement Path` 预制件名提示，其余体量、台阶和保护面保留各自语义。装饰层提供树、灯、坐凳、导视等示意点位，资产支持待核。可用停车量从功能预制件能力取值。夜景和三个视角均为设计示意，真实地形、坡道接续和水工仍待验证。

`planning_handoff.candidate_set` 的 `nodes` 和 `links` 沿用 `city_plan` 字段，步道链接归慢行与停车局。对口局核查实际接续、地块边界、预制件回执和期次后，可将已核条目纳入 `plan_parts` 的 `set`，再走现有校验与制图。输出不包含工单或批准。

方法参考 Placemaker 的地块模板与分层，以及 Advanced Line Tool 的沿线距离和侧移。生成器复用本仓 `_common` 的坐标与几何计算。[Placemaker](https://github.com/jackwrichards/placemaker/blob/master/docs/publish/MOD-PAGE.md) · [Advanced Line Tool](https://github.com/algernon-A/LineTool-CS2)
