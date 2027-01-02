# 小品与铺面（`scripts/decor.py`）

## 首选：让 Placemaker 自己设计（`pm-*`）

整块的绿地、广场、前庭、岸线缓冲带优先走这条路：给多边形、类型和风格，Placemaker 模组自己排步道、铺面、树和家具。下面"圈范围 → 生成装饰文件"的 `layout`/`draw`/`place` 保留，用来补几件或在没装 Placemaker 时用。需要带能力 `placemakerV1` 的桥和已装的 Placemaker。2027-01-02 在空地小样走通；压树、读档后再撤还没实机验过，别先用在树丛上。

```
decor.py pm-styles [--recipe park] --token T                 现场能用的类型、风格、参数（只读）
decor.py pm-preview --area A.json --token T [--shot P.png]   设计并停在预览；--shot 先把镜头对准地块再截图，另存一张不带界面的 P-clean.png
decor.py pm-build   --area A.json --token T                  重新设计一次，和上次预览一致才建
decor.py pm-cancel  --token T                                丢弃停着的预览
decor.py pm-remove  --area A.json --token T                  整组撤除本文件建的那一组
decor.py pm-status  [--area A.json] --token T                现场核对
decor.py pm-status  --area A.json --adopt 组号|--forget --token T   结果长期未定时，市长确认后只改账本
```

区域文件：

```json
{"id":"isle-park","approval":"市长原话",
 "placemaker":{"recipe":"park","preset":"formal","values":{},"features":{"playground":false},"seed":1,"allowClear":false},
 "polygon":[[0,0],[90,0],[90,70],[0,70]]}
```

- 文件名别用 `logs/decor/<id>.json`：那是账本的位置，会回 `FILE_INVALID`。放在同一目录就叫 `<id>.area.json`。装饰文件同理。
- 边界 3–64 点、不自交、60–60000 m²。`recipe`、`preset` 必填，可调参数的 id 和范围以 `pm-styles` 回执为准。`approval` 规则同 `place`：`pm-build`、`pm-remove` 时必须非空。
- 流程：`pm-preview --shot` → 看完截图立即 `pm-cancel`（游戏按原状态放开）→ 把截图、件数、造价、会清掉的和边界内现有的树和小品给市长看 → 批准后 `pm-build`。`pm-build` 会重新设计一次并核对一致，不需要预览一直停着。预览停着时其他施工、存档和调速都做不了，最长 10 分钟由桥自动取消；自动取消后游戏仍停着，跑一次 `pm-cancel` 放开。
- 预览回执：`willClear` 是会清掉的件数，`willClearComplete`、`ghost` 任一为 false 时清单不完整，别当作不伤树；`existingInside` 是实际边界内现有的无主树和小品（不论开不开 `allowClear`），不为 0 就可能被压住或隐藏；`permanent` 是撤不回的事项。
- `pm-build` 停在 `DESIGN_CHANGED`：区域文件改过，或这次设计的件数、素材、清除清单、实际边界和上次预览不同。什么都没建，重跑 `pm-preview` 重新给市长看。回执带 `layout_changed` 是这些都一致、逐件位置变了，照建并写明。
- 市长在停着的预览上自己点了面板的建造：下一条 `pm-*` 命令回 `BUILT_BY_PLAYER` 和组号，记账、按原状态恢复，不再建第二组；这一组 `pm-remove` 不撤，要撤在面板撤。停着的预览之后读档、换城或作业被顶掉，桥认不得它了：下一条命令发现这块地多出同型组，同样按市长代建记账。
- **还没停下**：桥取消后 30 秒仍停不下 Placemaker（或读不到它的状态），回 `PLACEMAKER_NOT_STOPPED`，设计仍可能建成。市长点的建造还没做完（`player_building`）也一样，桥不取消它。status 带 `guard`、这类码，或作业已收却仍 `stillRunning` 时，`pm-preview`、`pm-build`、`pm-remove`、`pm-cancel` 一个写请求也不发（退出码 3），停着的预览记录和账本原样留着，游戏不放开；起因是市长点的建造时回执码为 `BUILT_BY_PLAYER`。办法：等它停下后原样再跑一次；一直不停就重新载入存档再跑。
- 本文件的组按组名（就是文件 id）、类型、位置认，读档后组号变了也认得。同位置的同型组名字对不上（改过名或市长另建的）回 `GROUP_NAME_MISMATCH`，不撤也不重建。
- 账本在 `logs/decor/<id>.json` 的 `placemaker` 段，预览结果在 `<id>.pm.json`，最近一次结果在 `<id>.pm.last.json`。confirm、撤除发出后没有回音记 `unknown`、游戏保持暂停，不重发；等桥上的作业收掉再跑同一条命令，只读回核对。核对清楚前 `pm-cancel` 不放开游戏；核对清楚后开始前在走的，跑 `pm-cancel` 放开。
- **一直说不清**（例如结果未定期间市长在同地另建了同型组、桥又丢了作业）：`pm-status --area A.json` 列出同地同型的候选组 `candidates`（组号、组名、中心、件数，`existedBefore` 是建造前就有这个号）。把候选给市长看，由市长定：`--adopt 组号` 认作本文件的组（此后 `pm-remove` 会整组撤它；没有组名的不能认领），或 `--forget` 放弃这次记录（现场的组原样留着，以后 `pm-build` 会另建一组）。两者只改账本、不碰游戏；桥上作业没收掉或还没停下时拒绝（`SETTLE_REFUSED`）。游戏还停着就再跑 `pm-cancel` 放开。

推荐用法（下列组合离线按不整地、不改分区能过；现场地形不同，以预演为准）：

| 场地 | 类型/风格 | 说明 |
|---|---|---|
| 中央绿地 | `park` 的 `formal`；`formalGarden` | `park/formal` 在 `values` 里把 `treeSpecies` 设成樱花（如 `["CherryBlossom01"]`，可选项以 `pm-styles --recipe park` 为准），`features` 里关 `playground`。这两种不刷地面涂料 |
| 宅邸前庭 | `gardenSquare` 的 `parterre`；`plaza` 的 `garden` | `gardenSquare` 必须 `values` 里 `"levels":0,"realWater":false`，否则会整地被拒 |
| 岸线内侧 | `verge` 的 `wildflowerVerge` | 只种不挖，放在离水一侧；会刷一点地面涂料。滨水区、海滩类一定改地形，第一版不放行 |

`park` 的 `fountainWalk` 喷泉下面要找平，实测尺寸（90×70、160×120 m）会以 `TERRAFORM` 拒绝。

会删什么、撤不回什么：

- 默认不清现场的树和小品，但新件可能压住它们、被游戏隐藏（建成回执 `newlyHidden` 给件数，清单在 `last` 指的文件里）。区域文件写 `allowClear: true` 才清，清单在预览里逐个列出；清掉的树和小品撤除时**不会补回来**。回执 `CLEARED_NOT_BUILT` 是没建成、清单里的件却已经没了，`cleared` 给件数。
- `pm-remove` 删掉整组的物件和铺面；组边界里的地面涂料整片刷回默认，原来就有的涂料也一起刷掉。被新件压住而隐藏的树会回来，可能变成树苗。步道节点接上了别的路时保留下来，回执记 `leftBehind`，不算失败。
- 整地、挖水、水源撤不回，第一版一律拒绝；分区、道路、放建筑的类型桥不开放。建成后和建前对照，少了清单外的建筑、路段、树或小品记 `UNEXPECTED_LOSS`，照实列出，不自动撤；组建出来了但回执丢失、对照没做完记 `BUILD_UNVERIFIED`，到现场看一眼。桥没证实现场清干净（`CLEANUP_UNCONFIRMED`）时游戏保持暂停。
- **同一块地不要既用 Placemaker 又逐件放置**：它清场和撤组会波及组外的无主小品。要补几件就放在它的边界外。

## 逐件放置（补几件）

一块地从"圈范围"到"摆好"：写区域文件 → 生成装饰文件 → 出平面图给市长看 → 批准后预演、放置。

```
decor.py styles                                            看风格、配色、全部参数和默认值
decor.py scan   --area A.json --out O.json                 读现场已有小品、铺面、树（只读）
decor.py layout --area A.json --obstacles O.json --out F.json
decor.py draw   --file F.json --out P.png                  平面图
decor.py preview --file F.json --token T                   原生预演
decor.py place  --file F.json --token T                    放置（先把市长批准原话填进 approval）
decor.py status --file F.json                              现场核对
decor.py remove --file F.json --token T [--ops p3,s1]      撤除本文件放过的
```

## 区域文件

只有 `id`、`style`、`polygon` 必填。坐标是世界 x/z 米。

```json
{"id":"isle-green","style":"garden","palette":"classic",
 "polygon":[[0,0],[48,0],[48,36],[0,36]],
 "entrances":[[24,0],[48,18]],
 "focus":[24,18],
 "keep_out":[{"polygon":[[2,2],[10,2],[10,8]]},{"circle":[40,30,3]}],
 "options":{"center":"gazebo","spacing":1.2},
 "seed":1}
```

- `id`：3–48 位小写字母、数字、连字符。
- `focus`：绿地、广场是中心点；前庭是**宅门**；步道是**海上任意一点**（决定长椅朝哪边）。
- `entrances`：入口点，会吸到最近的边上。绿地步道从这里通向中心；前庭第一个入口是院门，和宅门连成中轴。
- `keep_out`：不许放东西、不许铺的地方。
- `seed`：换长椅、盆栽、花灌木的款式（1、2、3…），结果可复现。

## 四种风格

| style | 做什么 | 默认配色 | 专有参数（默认） |
|---|---|---|---|
| `garden` 中央绿地 | 步道、中心小广场和中心物、面向中心的长椅、步道两侧交替矮灯、节点花坛、绿篱收边，其余留草 | classic | `center` fountain / gazebo / flowerbed / none；`path_width` 2.4；`plaza_radius` 自动；`hedge`、`lamps`、`benches` true |
| `forecourt` 宅邸前庭 | 铺装加边带、中轴步道、两侧对称草坪花圃和绿篱、成对的灯和盆栽、中轴喷泉 | sandstone | `fountain`、`lawn`、`hedge` true；`walk_width` 3.0；`band_width` 1.2 |
| `promenade` 沿岸步道 | 沿临水边的带状铺装、面海长椅、灯、花箱；地够深时靠陆侧有花坛和垃圾桶 | sandstone | `band_width` 1.0；`planters` true；`sea_line` 手工指定临水线 `[[x,z],...]` |
| `plaza` 小广场 | 满铺主铺加边带、中心物和环形嵌条、周边灯和盆栽、开阔处花坛长椅组 | modern | `center` fountain / statue / gazebo / flowerbed / none；`band_width` 1.6；`benches` true |

通用参数：`spacing`（间距倍数，大于 1 更稀）；换件 `bench`、`lamp`、`low_lamp`、`pot`、`flowerbed`、`bush`、`hedge_piece`、`fountain_piece`；换铺面 `field`（主铺）、`band`（边带）、`focal`（中心）、`path`（步道）、`inlay`（嵌条）。写错参数名会直接报错。

## 配色

| palette | 主铺 | 边带 | 中心 | 步道 |
|---|---|---|---|---|
| `classic` 经典灰 | Tiles Surface 01 | Tiles Surface 03 | Tiles Surface 01 | Concrete Surface 02 |
| `sandstone` 暖砂岩 | Tiles Surface 02 | Tiles Surface 03 | Concrete Surface 02 | Tiles Surface 02 |
| `modern` 现代混凝土 | Concrete Surface 02 | Tiles Surface 03 | Concrete Surface 01 | Concrete Surface 02 |
| `brick` 红砖 | Park Brick Surface 01 | Tiles Surface 01 | Tiles Surface 02 | Tiles Surface 02 |

## 常用名单（米，宽×深）

| 类 | 预制件 |
|---|---|
| 长椅 | `GardenBench01`–`04`（约 2.1×0.8） |
| 灯 | 高 3 米：`EU_LightpolePark01`、`LightpolePark01/02/04`、`NA_LightpolePark01`；矮：`GardenLight01`–`03` |
| 花 | `Flowerbed01`（2.5×2.5）、`Flowerbed02`、`GardenBed01WideLow`、`FlowerPot01`、`PlantPot01`、`FlowerBushCity01/02`、`GreenBushCity01/02` |
| 绿篱段 | `HedgePieceLow01/02`、`HedgePieceHigh01`（长约 4.1，长边沿正面方向） |
| 水景、亭 | `SmallFountain01`–`03`（约 4×4）、`LargeFountain01`–`03`（约 9×9）、`Gazebo01`–`03`（约 6.5）、`Pergola01/02`、`PergolaSmall01` |
| 其他 | `Trashbin01`、`Bollard01`、`Parasol01/02`、`Table01`、`TableSet01`、`DeckChair01`、`OutdoorSofa01`、`BicycleStatue01` |
| 铺面 | `Tiles Surface 01/02/03`、`Concrete Surface 01/02`、`Pavement Surface 01/02`、`Grass Surface 01/02`、`Sand Surface 01/02`、`Park Stone Surface 01/02`、`Park Brick Surface 01`、`Park Concrete Surface 01`、`Forestry Surface 01` |

默认只用本体素材。DLC 件（`ParkBench01/02`、`ParkFlutistStatue01`）和模组铺面（如 `EAI - Surface Pack ...`）要在 `options` 里点名才用，先确认现场装了。

## 手编逐点清单

不走 `layout`，直接写装饰文件，同样用 `draw`、`preview`、`place`：

```json
{"schema":1,"id":"gate-pots","approval":"市长原话",
 "props":[{"op":"p0","prefab":"FlowerPot01","x":12.0,"z":3.5,"rotation":0}],
 "surfaces":[{"op":"s0","prefab":"Tiles Surface 02","nodes":[[10,2],[16,2],[16,6],[10,6]]}]}
```

`op` 在整份文件里不重号。`rotation` 是度，0 = 正面朝 +Z，朝向 (dx, dz) 用 atan2(dx, dz)。铺面节点不重复首点，绕向随意。

## 注意

- **铺面不查道路和建筑**：游戏不拦，压上去也能放。多边形要自己避开，或写进 `keep_out`。
- 铺面之间不能重叠（共边可以），不能带洞；每块边长至少 0.4 米、面积至少 2.5 平方米、节点至多 128。生成器自己处理，手编时自查。
- 一份文件小品加铺面最多 500 件。地太大时生成器自动拉大间距，仍嫌空就分块做。
- 放不下会自动减配（大喷泉换小、取消中心广场或草坪花圃），看输出的 `notes`。
- `scan` 扫到的树、旧小品、旧铺面会避开；不带 `--obstacles` 就当空地。
- 平面图是示意：长椅深色一侧是靠背；素材实际外观和朝向以游戏内为准。
