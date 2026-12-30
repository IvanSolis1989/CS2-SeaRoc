# 交通分析的离线输入

`traffic_inputs.py` 将已保存的路口核对单和该场景的原生交通读数转换成 `traffic_optimize.py` 的输入。输出用于诊断和方案推演。原工单、施工守卫、市长批准和 TIA 沿用原流程。

## 从已有读数出分析

1. 使用现行授权入口产生 `junction_review`，或直接使用已有 `tia_junction_preflight` 文件。新的 `junction_review sample` 从已有首末两次 `/state` 读取同帧的会话、载入代数和桥场景令牌，并从同一份道路数据的控制点计算朝路口外的切向方位。
2. 已有 `/next/traffic/lanes` 和 `/next/traffic/signals` 原生读数时，直接保存响应正文，每个文件留一个路口、一个响应。需要原生读数时，由获授权的采数席使用 `next_feed.py lanes --live --node INDEX:VERSION --scene SCENE` 和对应的 `signals` 命令，其标准输出就是响应正文。`node` 保留版本，例如 `123:4`。可重复传 `--lanes`、`--signals`。即使缺全部原生拓扑或信号读数，原核对单仍可生成队列、流量指数、堵塞和死锁诊断。
3. 需要模型配时和绿波时，补入同一局部范围内有来源的显式测量值。四时段相对流量指数、整段车辆数、信号内部 steps、目标车速和计划道路长度均不能换算成已实测转向需求、周期秒数或路口间车行时长。

```powershell
python scripts/traffic_inputs.py --review junction-review.json --lanes junction-lanes.json --signals junction-signals.json --measurements measurements.json --review-out review-for-optimizer.json --out design-for-optimizer.json
python scripts/traffic_optimize.py --review review-for-optimizer.json --design design-for-optimizer.json --out traffic-review.json
```

历史核对单原件只读。`--review-out` 与 `--out` 均另存，已有原件不得作为输出。转换器不会联网、启动取数、控速、施工或自动挑选一条路线。

## 读数与未核项

| 项目 | 采用的依据 |
|---|---|
| 路口身份 | 版本化实体、相同原生桥场景、会话、载入代数、帧。`scene.identity.sessionGuid/loadGeneration` 可从现有冻结核对单复用。旧核对单缺桥场景令牌时，路口诊断仍可生成，绑定车道、信号和测量仍未核。核对单与测量文件均缺失或均为 null 时，仍没有同源配时证据。 |
| 道路和车道 | 每个来、去方向独立映射；用版本化道路实体和原生 `lane` 匹配连接。设计编号取原生沿车辆行驶方向的连续 `lateralOrderIncoming` 或 `lateralOrderOutgoing`，从 1 开始。报告 `lane_map` 同时留 `native_index`、版本化车道实体及排序依据。方向、车型用途、近节点切向单独取证。 |
| 转向和行人 | 按实际连接及其路径。禁止通行的连线保留原观测，不作为可服务转向。未知方向、冲突性质或路径逐项列明。完整行人清单有明确原生声明才可供配时。同一进口的多段实际过街分别留在原始读数，当前相位模型还缺独立的过街动作身份，暂不为该路口生成配时。 |
| 信号 | 保存该帧的原生配置。原生步数与方案秒数分开。行人过街清单、实际分转向需求、饱和流率及 travel 时间有独立证据。 |
| 模型与效果 | 模型相位、绿灯和带宽是规划结果。实际效果需要施工后同一口径的采样和归因证据。 |

测量文件包含 `schema_version: 1` 和 `kind: "traffic_model_measurements"`。文件根必须与 `review-for-optimizer.json` 最新样本一致，提供 `save_id`、`synthetic`、`load_generation`、`session_guid`、`native_traffic_scene`、`network_revision`（样本 `network`）、`observed_frame`（样本 `frame_index`）。每口提供核对单中的 `id`、版本化 `node`、`source_ref` 和 `movements`。模型中的车辆转向和行人过街 `id` 直接用原生连接的版本化实体。

车辆转向的测量字段为 `demand_vph`、`saturation_vph`、`min_green_s`、`startup_lost_s`、`clearance_s`，过街的为 `min_green_s`、`clearance_s`。审核确定的周期选填该路口的 `cycle_s`。缺单项数值允许出诊断并如实保留，方案计时继续未核。走廊须在 `corridors` 显式列出欲分析的 `stops` 次序、`junction_id`、`movement`、从上一口接续的 `road_from_previous`、实测 `travel_s` 与 `travel_source_ref`。当选定车道与路段在两端无法对账时，走廊带宽仍未核。

离线复验使用仓库现有的路口核对与道路曲线逻辑。公开 SUMO 路网导入同样将道路 ID、起终车道索引与信号连接区分。其网络格式没有 CS2 原生实体版本和场景契约，故这里沿用本仓路网及源字段，未引入额外依赖。[SUMO PlainXML](https://github.com/eclipse-sumo/sumo/blob/main/docs/web/docs/Networks/PlainXML.md)
