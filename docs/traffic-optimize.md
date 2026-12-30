# 路口交通优化

`traffic_optimize.py` 读取授权采数工具已经保存的路口观测，批量找出死锁、堵点和回溢，生成供审核的逐进口、逐车道、相位配时及走廊协调草案。命令只读输入并输出报告。审批、原生预演、写锁、施工及正式回读仍走各自现有入口。

## 运行

```powershell
python scripts/traffic_optimize.py --demo --out traffic-demo.json
python scripts/traffic_optimize.py --review junction-before.json --out traffic-findings.json
python scripts/traffic_optimize.py --review junction-before.json --design design-before.json --after junction-after.json --after-design design-after.json --out traffic-review.json
python scripts/traffic_optimize.py --review junction-before.json --design design-before.json --after junction-after.json --out traffic-review.json --watch
```

`--watch` 默认每 5 秒检查文件变化，接受 `--interval`。复测文件可以在启动后由有权采证的角色另行提供。读取期间原件有变时重新读取。解析失败会报出原因并保留上次完整报告，读者可从报告身份和帧识别其时点。按 Ctrl+C 结束。监视模式不连接游戏。

## 输入和证据

- `--review` 接受现有 `junction_review.py` 产生的 `tia_junction_review`，也接受相同结构的 `tia_junction_preflight`。按原始路口、四时段、真实队列/路长、堵点图标和死锁取证。拥堵证据优先于指数，单次低指数用于诊断。整体路段口径可以用于发现，无法替代驶入方向或路口的队列。诊断原始口径和时点随报告保留。
- `--design` 是同一时点归一的可选 JSON，包含 `intersections`、可选 `input_evidence` 与 `corridors`。每口 `id` 与核对单一致。需要 `save_id`、`synthetic`、`session_guid`、`load_generation`、`network_revision`（最近样本的 `network`）、`observed_frame`（最近样本的 `frame_index`）、版本化 `node` 与完整道路版本集合吻合。原核对单缺少载入身份时仍出诊断，详细设计显示待核。若任一方给出原生场景标记 `native_traffic_scene`，两方必须有相同的标记；只使用最近样本的标记。观测来源填 `source`（`export` 或 `manual`）和 `source_ref`；精确完整的范围和人行横道清单分别用 `scope_complete` 和 `crosswalk_inventory_complete` 记录。导出能力不完整时用 `input_evidence` 记录原生状态和缺项。
- `approaches` 沿用 `next_streets.py` 的单口模型。每条包含 `id`、版本化 `road`、离开节点的 `bearing` 以及按序的 `incoming`、`outgoing` 车道用途。车辆 `movements` 用 `kind=vehicle`、`id`、`from/to`（`approach`、从 1 开始的 `lane`、`use`）和实际 `path` 折线。人行用 `kind=crosswalk`、`id`、`approach`、`path`。采用经证明的实际路径，路端位置或道路中心线无法替代逐车道路径。
- 配时需要车辆的 `demand_vph`、同车道 `saturation_vph`、`startup_lost_s`，以及各车辆和行人移动的 `min_green_s`、`clearance_s`。行人最小绿及清空值由现场设计依据单列。缺值时输出所缺字段；不从游戏显示指数反推车流、饱和流、通行能力或绿灯秒数。
- `corridors[].stops[]` 按行进顺序记录 `junction_id`、受协调的直行 `movement`。相邻口须由同一版本化有向路段衔接。第二站起填 `road_from_previous`、实际运行时间 `travel_s` 和证据 `travel_source_ref`。每条走廊只计算指定方向。走廊共享路口时会协调公共周期和偏移，多个方向的偏移约束相抵触时不输出可用绿带。
- `--after` 输入后一份同口径核对单。只比较明确同城同载入、较晚原生帧、相同路网指纹、路口/道路版本和同一 6 小时时段的样本。复测逐臂保留驶入指数、排队和车流量；新增回溢、恶化及流量下降会单列。可选 `--after-design` 提供同帧完整控制回读，核对语义车道移动、相位顺序、绿时和清空时间。观察改善与控制匹配同时成立也只能说明该次对照，复测未确认时不得记为已改善。

## 计算和交接

沿用 `next_streets` 校验同一出车道、几何碰触和交叉。互斥分组保证保护左转和独立行人相位，多个已证互不冲突的同类移动可同放。最小绿、清空及已知启动损失按相位保留，剩余秒数分配给模型下最饱和的车道组。有效绿与模型的车道组容量分开标注。局部真实回溢、死锁或堵点优先处理，停止生成向该口增加绿的建议。候选过饱和明确标注，不作为可协调的周期。绿波按同周期、第一个口有效绿起点和实际行程时间计算偏移，理论绿带取各口最短有效绿。模型未模拟车队离散或随机到达，因此仍须真实复测。[FHWA 信号定时手册](https://ops.fhwa.dot.gov/publications/fhwahop08024/chapter3.htm) [FHWA 协调偏移方法](https://ops.fhwa.dot.gov/publications/signal_timing/03.htm)

本地已有原生草案路径接受明确提出的 `native` 字段，与节点原始坐标 `at=[x,z]` 和计划期 `phase` 一并按 `next_streets` 校验；原输入草案只列在 `dispatch.user_native_reference.junctions` 供查阅。优化器生成的建议另列在 `dispatch.recommendations`，路口有未核队列时保留模型和缺项，建议清单不收录。报告不生成可执行原生计划。固定相位、独立行人和绿波按设计稿输出。原生开关灯、全停、路臂禁转及加减人行横道的草案无法表达逐车道连接或专用信号相位；有能力差距时保留设计稿，须到支持该能力的版本和审批入口另行审核。对外部实现比对了 SUMO 的相位、过渡和偏移表达，仓库已有路口路径规则与规划字段，继续用现有模块处理实际存档身份与桥能力。[SUMO 信号模型](https://github.com/eclipse-sumo/sumo/blob/main/docs/web/docs/Simulation/Traffic_Lights.md)

`--demo` 含合成三口，其中两口采用 80 秒周期，第二口偏移 22.5 秒，理论单向绿带 20 秒。另一口有 88/95 米回溢和堵点图标，独立给出先清下游的诊断。报告 `identity.synthetic=true`。任何报告的 `dispatch.review_required=true`、`dispatch.applied=false`。
