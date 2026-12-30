# 信号配时和 TLE

Next 桥按当前游戏世界中已加载的 TLE 读取路口。TLE 可选。适配验证的发行文件为 `C2VM.TrafficLightsEnhancement.dll`，AssemblyVersion 和 FileVersion 均为 `1.2.0.0`，SHA-256 为 `21CC5DE192F6DA188210A2508B427615149BA95381CC9273D13C8561BEA8DE25`，MVID 为 `808e8c7a-c1fd-455e-a112-edc2299c4d5c`。桥检查已加载程序集的版本和 MVID。程序集缺失、重复、构建不同或 TLE 系统未在当前世界就绪时，会返回可区分的不可用状态。

GitHub 上游 `7e584bc9bb1381d9c8036185e383879362e12a09` 的部分成员方法与这个发行版不同。程序集元数据和方法行为以发行件为依据。 [TLE 上游仓库](https://github.com/bruceyboy24804/Cities2-TrafficLightsEnhancement/tree/7e584bc9bb1381d9c8036185e383879362e12a09)

## 现状读回

`GET /next/traffic/signals?node=<index:version>` 读取已有信号灯的版本化路口。返回的数据包含原生当前/下一信号组、已配置的模式、行人设置、实际相位缓冲区里的配时，以及当前绿波组。绿波组枚举完整现有成员及其版本、角色、偏移、锁定、固定相位、可核相位数和本地周期。没有本地相位方案的成员，其相位数和本地周期为 `null`。TLE 未给出路口配置组件时，`configuration` 为 `null`。

配时的合同单位为 TLE step。发行版 `SyncRoute.SecondsPerStep` 为 `1.0666667` 模拟秒，现实等待时长随游戏速度变动。批准及读回使用原生整数步，避免来回换算引入舍入差异。

## 已有组的成员偏移

已确认的操作为 `{"operation":"greenWaveMemberOffset","offsetSteps":<integer>}`。TLE 的组主节点没有成员偏移写入。可批准的偏移是该组当前原生周期内的规范值。配置差异回执为 `configuration_diff`，其 `data.before` 与 `data.proposed` 都按 GET 的 `data.coordination` 形状逐项列出同一完整组。拟改字段仅为目标成员的 `offsetSteps` 和 `offsetLocked`。组运行状态和比例适配状态作为实际读数一并显示。

正式执行依赖按现有工单批准并绑定该差异。候选复核原组和所有成员后只调用一次 `TrafficGroupSystem.SetMemberOffset(Entity,int)`，再独立回读整个组。目标已经是拟改值且已锁定时，输出 `NO_CHANGE`。调用后发现读回不明或别的成员超出已批准差异，输出 `APPLY_UNVERIFIED`，继续执行前须按原规则查现场。本操作沿用现有桥和唯一写锁。它没有启动 TLE 原生交通试运行，不能作为优化结果或通畅证明。

## 保护左转和行人独立相位

这两项用市长批准的配置差异代替原生试运行。写入口只在测试档构建（`isolated_traffic_v1`）和主城构建（`city_traffic_v1`）生效，并核本次工单、预演回执、同一场景及帧。普通构建仍可读信号现状及配置建议。还没有 TLE 配置的灯口，先用 `initializePermittedTurns` 初始化成许可左转。已有信号组的单成员偏移沿用上节独立规则。主城命令见[主城怎么用](traffic-next.md#主城怎么用)。

| 请求的 `operation` | 现有设置适用范围 | 正式配置差异 |
| --- | --- | --- |
| `protectedTurn` | 右侧通行，未编组且已有 TLE 预设，在 `PermittedTurns` 与 `ProtectedTurns` 之间切换，实际计划含左转。 | 按实际 TLE preset 入口设置预设和原生模式值，展示高位标志变化。 |
| `exclusivePedestrian` | 未编组的现有 TLE 预设，实际计划含人行横道，可在 `WithTraffic` 与 `Exclusive` 之间切换。 | 按 TLE setter 投影行人模式，保留原路口的其他可核配置。 |

两项请求都带布尔 `enabled`。自定义相位、已有信号组、原生生成未结束、原相位含用户配时或影响清单不全时，测试写入口不会签发回执。当前范围只支持默认最大步数的可核预设，避免实际原生重生成重置既有配时。

GET 提供三个可对账向量。 `phaseConfiguration` 为 `patternFlags`、`pattern`、`mode`、`pedestrianMode`。 `phaseProposals` 使用实际发行件的配置副本方法生成。 `phaseImpact` 列出目标路口、相接道路及端点、完整 SubLane 版本，附节点位置及可读的车道曲线。部分车道缺曲线时，仍在完整版本清单中保留。差异回执含 `before`、`proposed`、`beforeGenerated`、`impact` 和 `nativeDryRun=false`。

批准单发先在游戏原生 Modification4 末尾提交 TLE 配置并标记 `Updated`，让原版 TLE 在 Modification4B 生成相位。桥见证同次 4B barrier 后再读完整目标缓冲、核对其实际变化与终读稳定，不能拿旧缓冲或已改变的配置当这次发布。返回的 nativePublication 和只读 phaseInitialization 留下各阶段与缺项。生成计划记录组数、实配时、行人专用掩码和每个车道的 Go、Yield、实际信号掩码。必须同源保留每条 `lane/sourceLane/kind` 及其版本，且节点、道路和车道清单不变。保护左转需要每条实际左转至少有一个已证保护的 Go 位。同相位实际 Go 的掉头或右转，只有现有原生冲突矩阵同时证明双向无冲突或兼容合流时才允许共用保护位。附证缺失时沿用严格分离口径。并发 Yield、实际 Go 为零或未证冲突关系都不能验成保护左转。独立行人需要每条已登记人行横道获得行人专用 Go 位，且任何车流的 Go 或 Yield 都不能使用这些位。桥核对 TLE 计划与真实 LaneSignal 和 ExtraLaneSignal。丢行、冲突、读回不全或超时均保持 `APPLY_UNVERIFIED`，禁止重发。

本轮授权和验收以开启保护左转为范围。对于已原生证实能与其它移动合法共用相位的保护左转，本轮未建立关闭它的反向前态桥接证据，不会用本次候选自动关闭。

另存并重新载入后，要在该测试档中用实际几何及接续重识别路口和车道，逐项比对保存前的原生配置和相位证据。旧实体编号可变，配置标志与组数相符也不足以确认重载后生效。读取失败或车道无法可靠重识别时保留未核。

## 其他信号诊断

未配置的原生灯口也可只读查看 approachMovements 的实际进口、转向和来源绑定。只有排除共享直行、掉头和相反侧转向后，才标作专用中央转向。共享中央转与掉头单列。缺车道归属时该项仍待核。该诊断不改变批准配置、预演合同或施工发送步骤。

`phaseTiming` 可读取现有预设最大持续步数和原生有效绿灯步数。 `greenWaveCycleTiming` 可列出周期建议和受影响成员。整组周期会重算全员适配状态及未锁定的偏移，当前缺完整逐成员拟值证明。两项均不发正式写回执。

## 验证范围

37 项可移植离线测试通过。实际发行 TLE `1.2.0.0` 的配置副本和配时方法已直接执行，生成相位的读回判定以离线正反例校核。测试档上的写入和重新载入已实机验证，主城构建还没有实机运行过。 [信号适配离线测试](../patches/traffic/signal-tests/README.md)
