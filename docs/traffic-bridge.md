# SeaRoc Next 的 Traffic 与 TLE 同桥适配

候选补丁基于 .8 和 Next 只读补丁的源码树 **e808c1f66a8cbdc530cf47faf9d704dfb4b79bde**。沿用原 CS2MCP 监听器、鉴权、模拟主线程和工单唯一施工席。两个模组由游戏按原方式加载。候选不附第三方 DLL、资源、存档或可执行二进制。

| 系统 | 已核发布组件 | 普通构建 | 另在测试档构建和主城构建放行 |
| --- | --- | --- | --- |
| Traffic | Traffic 0.2.14.2，MVID 64dc4c37-1d43-44b9-9c68-2aa762e2d6ae | 车道、驶向、优先和过街读取及差异诊断 | 原生车道连接、专用转向及优先权的异步预演与提交 |
| Traffic Lights Enhancement | C2VM.TrafficLightsEnhancement 1.2.0.0，MVID 808e8c7a-c1fd-455e-a112-edc2299c4d5c | 原生信号、配置和可证协调组的读取，沿用已批准的既有组单成员偏移 | 加入保护左转与独立行人相位的配置差异、受控提交和原生生成计划读回 |

本机比对的 DLL SHA-256 为 Traffic **7D6B859F3D0C5A6C6CB32FC6E831397BAF0920AE5714F1704B2E721AB6DA4AC5**、TLE **21CC5DE192F6DA188210A2508B427615149BA95381CC9273D13C8561BEA8DE25**。上游新版本要重新对表。 [Traffic 源码](https://github.com/krzychu124/Traffic) · [TLE 源码](https://github.com/slyh/Cities2-TrafficLightsEnhancement)

## 构建和写资格

直写五项已在测试档实测通过。主城构建 2026-12-30 起在主城运行，让行的写入和撤销已实机验过，其余四项还没在主城写过。默认构建不会注册写入阶段。各种构建都复用已授权的本机 **8642** 和现有写锁。是否进入哪一种模式以及真实载入的档案须由实机席以后核对。

| 构建 | 本地配置 | 原生授权 |
| --- | --- | --- |
| 默认普通桥 | 不读取实验配置 | 原普通工程、原正式五槽及已有批准的 TLE 成员偏移使用原入口。 |
| 主城 | EnableCityTraffic=true，不读配置文件、不绑定存档标识 | 已载入城市、没在载入、桥服务在运行时放行五项写入。其他写操作和普通构建一样。回执 runtimeProfile=city_traffic_v1。不能和下面两种测试档构建同时给。 |
| 原独立目录实验 | EnableIsolatedTrafficTest=true，schema=1 | 游戏实际用户资料根和原主城根分开。仅明确指定的测试档获得该实验的写资格。 |
| 同一 Windows 用户三份另存实验 | EnableIsolatedTrafficTest=true 与 EnableSameRootTrafficTest=true，schema=2 | 使用同一个真实游戏资料根。仅原生当前载入「特拉普-交通测试」指定资产时运行新增五项及其已授权短停辅助。三档未经验证时，程序保持只读。 |

主城构建的 /ping 能力清单有 nextTrafficDirectWriteV1 和 nextTrafficCityV1，没有 nextTrafficIsolatedProfileV1。写入结果未定（APPLY_UNVERIFIED、UNDO_UNVERIFIED）后只挡交通的预览、写入和刷新，撤销仍可用，修路、建筑、划区、存档和读档照常，重新载入后自动解除。封锁时回 409，文字是 `traffic writes are locked for this load after an undetermined traffic result; …`，和“正在写入”那句不同，等多久都不会放开。用法见[主城怎么用](traffic-next.md#主城怎么用)。

两种测试档配置只从实际加载的本地 **Mods/CS2MCP/CS2MCP.dll** 同目录的 **traffic-test-profile.json** 读取，运行中可识别更新，无须因配置再重启。原独立目录 schema 1 使用 userDataPath、mainUserDataPath、testSaveGuid、mainSaveGuid，认定真实资料根相互独立。新同根 schema 2 须采用 mode=same_root_three_saves_v1、userDataPath、citySessionGuid、formalSaveGuid、testSaveGuid、recoverySaveGuid。桥核对实际根和本地 Mod 来源，认明「特拉普-正式保留」「特拉普-交通测试」「特拉普-备用恢复」三个唯一有效的游戏内手工本地资产。三项原生 checkpointGuid 必须非空且互异，原生城市 sessionGuid 三项相同并与当前城市一致。自动档、云同名、重复包 ID 或仅在磁盘复制改名的文件不能获得角色。

/game/saves 仅在同根实验构建另返 checkpointGuid、原生 userDataPath 及 userDataPathVerified，可在配置前读取。/state.session.trafficIsolationMode 与交通回执的 isolationMode 说明同根模式，trafficIsolatedStorage/isolatedStorage 为 false。trafficSaveCheckpoints/saveCheckpoints 是已验证的三资产身份，trafficSaveCheckpoint/saveCheckpoint 是已证当前资产角色。只有当前原生 instigatorGuid 精确等于原始交通测试档才取得 trafficRuntimeProfile/runtimeProfile。正式保留、备用、其它同城档和任何新保存档重载都保持只读。由本次同进程实际保存并登记的测试产物，重载时若仍能核对原生 GUID、城身份和物理包，可回显 test_output；换进程后没有这份作者凭据时保持未知。

游戏内「继续游戏」会随最近存档与载入动作更新。重开应从存档列表认明确切的测试资产及对应 GUID，继续游戏链接不能代替这项确认。当前仍无实际保存、重载、启动或安装记录。

## 请求及证据

| 方法 | 路径 | 输入 |
| --- | --- | --- |
| GET | /next/traffic/lanes 或 /next/traffic/signals | 版本化 node，可选 scene，无正文 |
| POST | /build/preview/traffic/lanes 或 /build/preview/traffic/signals | JSON 正文含 node、scene、changes |
| POST | /build/traffic/lanes 或 /build/traffic/signals | 同以上，另含本次通过预演或已授权配置差异得到的一次性 previewToken |

回执带 schema、kind、node、scene、frame、loadGeneration、sessionGuid、runtimeProfile、isolatedStorage、status 和 data。scene 绑定桥进程与载入代。GET 的 runtimeProfile 只说明该时点的写资格。重载、换城、过期版本、缺模组和证据不完整有各自的真实状态。

车道 changes.kind 支持 connection（fromEdge、fromLane、toEdge、toLane、enabled）、turn（fromEdge、fromLane、turn）、rows（edge、lane、targets，整组给出保留去向）与 priority（edge、lane、priority）。边同样采用版本化引用，lane 使用该边的实际索引。车道用途、横向次序、连接曲线和有归属证据的过街曲线随 GET 返回。crosswalkInventoryComplete=false 时保留已读项目与缺项原因。

Traffic 写入直接改它的保存数据。预演只给配置差异和一次性凭据，写前留底，写后读回，脚本判不通过就撤销。见[写入做法](traffic-transaction.md)。

TLE changes.operation 还支持 protectedTurn、exclusivePedestrian、phaseTiming、greenWaveMemberOffset 和 greenWaveCycleTiming。保护左转和独立行人采用配置差异，只在测试档构建和主城构建放行。显示原配置、拟改配置、当下原生生成计划及影响清单，批准后单发。正向验证核实际局部配置、原生生成的全部关联移动及具体掩码。候选只处理可识别的非协调组预设及稳定原默认配时；保护左转要求右侧通行且实际存在中央转向。普通相位时长和会重算其它成员的整组周期继续诊断。

普通诊断使用 DIAGNOSTIC_ONLY、previewKind=diagnostic、state=unsupported，且无 token。配置差异使用 CONFIGURATION_DIFF_VERIFIED、previewKind=configuration_diff；原生预演使用 NATIVE_PREVIEW_VERIFIED、previewKind=native。可提交凭据必须绑定原场景、原生同帧、原版本对象和相同请求内容，只能消费一次。正式提交复用旧入口的暂停语义。工单仍先持久记录此次发送意图，再用合法写锁和原守卫提交。桥内一次性预约也阻止同一请求触发第二次原生 Apply。

已发未定、局部影响未知、清场未证时保留原响应和同场景围栏，可以独立只读复核。普通不适用、明确未启动或可证已清场的拒绝各自回执。后续不得重发未定事项或强清；实验版的写入入口、排队保存和自动弹窗都沿用原生专用围栏状态。换档完成后，若旧工具仍持有现场或消费集合未证为空，仍拒保存和恢复模拟。已停止的围栏允许进入原恢复读档校验，仍核暂停、其它工具与保存空闲、原槽和身份。原生工具确认新载入、已交还且消费集合为空后才解除旧围栏。普通构建不具有新增五类写入资格。实验工单保存基准或结果时，复用当次 /state.session 的 nextTrafficScene、sessionGuid 和 loadGeneration，分别传 expectTrafficScene、expectSession 和 expectLoadGeneration。桥在入队及实际原生保存前验证。三档模式只用 pre_traffic_slot_1 至 pre_traffic_slot_5、pre_traffic_restore_hold 和新增的 post-traffic-r… 归档；已有槽需另给当次登记的 expectCheckpointGuid，物理目标须仍是该进程登记的本地包、同一 Windows 文件身份、无重解析并且单链接。归档只新增。恢复读档只允许已登记的同根测试槽或 hold，既有时点和同城参数外，另核原现场的 expectTrafficScene、expectLoadGeneration，以及目标原生资产的 expectCheckpointGuid。菜单对新资产的载入不会继承写资格。

## 本轮合并的现场回归

旧桥在 r126 的 990412:1 路口返回 priority_junction_paths_incomplete。源码查到两类会触发该拒因的分支：把仅有 Road 标记的节点当作道路边，以及把同边不安全掉头纳入普通优先连接。旧回执只留同一拒因，不能锁定实际先命中哪一支。候选只从优先权有效性核对中排除已明示禁止的连接和原不安全掉头，仍核路口其余移动。GET 也提供实际连接层优先权和灯控位，正式施工读回及重载都据此判断。旧回执没有这两个字段时，该层效果保留未证。

三份 r126 交通只读记录在帧 38733900 各读出 9 条连接及 3 条不安全掉头。一般连线编辑保持原掉头、路径和原有相邻车道，新增不安全移动或借正常请求删除原掉头均拒。专用转向仍须实际形成纯转向。市长单独批准的 991079 路口西进口只向南右转的范围要求显式 approvedUnsafeRemoval 记录，列明来源、唯一保留的右转、原左转及原掉头及各原生曲线。旧请求和旧批准记录无此权限。旧版号需以当前同一场景的原生对象与物理锚重新绑定，不能重用历史编号开工。

同根实验的 initializePermittedTurns 仅适用于确实尚无 TLE 路口配置的已点名步骤。拟改为 Permitted Turns 和 With Traffic，正式发送仍用该步现有批准、场景绑定与唯一凭据。写后和重载都核实际配置及完整原生生成移动。215286:1 与 215375:1 的冷读只证其早期尚无配置。市长后续手工建成了当时的载入场景基线，但未写进原交通测试源文件。之后若重开和重载，以当次实际配置确认是否仍需初始化，不沿用旧瞬时回执，也不借初始化改变保护左转或独立行人。保护左转必须看到实际原生通行掩码，设置已保存本身不能证明效果。215286:1 的既有实读中，6 个中央转向都和直行共享进口车道，配置变更后生成计划仍相同且这些转向的实际 go 掩码全为 0。该表现与 TLE 1.2 发布程序集对仅有共享左转车道时降级为让行的分支一致。本次没有读到该场景的原生降级备注，也未把修改设置计作保护左转生效。独立行人使用自己的原生计划回读口径。

## r127–r128 离线修订

r127 优先权早期拒绝只有 409、发 0 和旧合并码。新回执拆出原生场景、请求状态、默认工具/活动选择/应用模式、消费集合与工步前态，并在已有读数时返回分类计数。拒绝、实际 Apply 未定和现场写围栏分别记录。未定工单即使现场围栏后来解除，也须回原位置核实，不能重发。

机动车与自行车共享曲线时，按实际原生位分别核。Road 为 2，Bicycle 为 16384，复合为 16386。删除机动车连接必须保留该目标原有自行车位、方向、曲线和安全标志。回执的 intendedTargets 只列机动车目标，retainedBicycleTargets 记录原自行车许可。正式读回和重载都区分两种模式，也核同一路口其它进口的已读自行车路径。r128 的三项旧工单记录发 0。旧现场回执未含完整原生模式三谓词，离线专项使用清楚标记的反事实 2/16386，不当作已读现场模式。

r127 TLE 的 B 口事后有配置而无完整原生生成计划。候选在原生 Modification4 末尾提交一次，在 Modification4B barrier 后见证同次发布，再以稳定且实际变化的目标缓冲验收。旧缓冲、无变化或缺字段保留未定。该调度未在实机试验，也不继承旧工单的发送权。

## 离线复建

准备独立的 .8 + Next 源码目录，使用上述 Git tree 作为文件基准。该 tree 不能作为 Git commit 来切换。在干净副本校验并应用 [源码补丁](../patches/traffic/cs2mcp8-next-traffic.patch)，关闭部署后构建。

~~~~powershell
dotnet build CS2MCP.Bridge/CS2MCP.Bridge.csproj -c Release -p:DeployToGame=false -p:SkipDeploy=true
dotnet build CS2MCP.Bridge/CS2MCP.Bridge.csproj -c Release -p:EnableCityTraffic=true -p:DeployToGame=false -p:SkipDeploy=true --artifacts-path .city-traffic-build
dotnet build CS2MCP.Bridge/CS2MCP.Bridge.csproj -c Release -p:EnableIsolatedTrafficTest=true -p:DeployToGame=false -p:SkipDeploy=true --artifacts-path .isolated-traffic-build
dotnet build CS2MCP.Bridge/CS2MCP.Bridge.csproj -c Release -p:EnableIsolatedTrafficTest=true -p:EnableSameRootTrafficTest=true -p:DeployToGame=false -p:SkipDeploy=true --artifacts-path .same-root-traffic-build
~~~~

从项目工作树构建桥合同测试。BridgeSourceDir 指向应用补丁后的 CS2MCP.Bridge，GamePath 指向仅用于读取程序集的本地安装目录。

~~~~powershell
dotnet build patches/traffic/tests/NextTrafficRequest.Tests.csproj -c Release --artifacts-path .bridge/traffic-contract-build "-p:BridgeSourceDir=$bridgeSource" "-p:GamePath=$gamePath" -p:DeployToGame=false -p:SkipDeploy=true
dotnet .bridge/traffic-contract-build/bin/NextTrafficRequest.Tests/release/NextTrafficRequest.Tests.dll
~~~~

[车道](traffic-lanes.md)、[写入做法](traffic-transaction.md)、[TLE 离线测试](../patches/traffic/signal-tests/README.md)记录各自测试边界。离线测试使用已知程序集的真实字段、方法签名、值类型运算，以及替身驱动的状态机回归。当前仍无实机调用、保存并重载的证据。

以上是旧版（`573c08a`）的说法。现行版改成直接写 Traffic 的保存数据，流程见[实机五项](traffic-next.md)。补丁 SHA-256 **1725053a4dea19df1bf9dbd16513275f77b5855ffc68cd2132a93735fb7283d3**，CS2MCP.Bridge 目录树 **85f1f196b5f3b4277572ed9179a060a57fdd79cc**，从头打补丁得到的目录树与它一致；补丁另含 `mcp-server/src/index.ts` 的一处只读路由豁免。2027-01-01 第二版只修按格划区：第一版（补丁 `ffa30e78…`、目录树 `e23c44b6…`）实机第一次整批预演就回 500，因为在 ToolUpdate 里用了只在 Modification1 开放的命令缓冲，什么都没改；现在临时区块改由 `BridgeZoneCellPreviewSystem` 同一帧在 Modification1 建。`patches/traffic/tests/Test-CommandBufferPhases.ps1` 按真实 `Game.dll` 核对桥里每个系统用的命令缓冲在所在阶段是否开放，第一版过不了、这版四种构建都过；`Test-ZoneCellHandoff.ps1` 直接跑编译出的桥，确认建临时区块出错、读档换城、被别的工具打断后清单都不留给下一次，四种构建都过；四种构建 0 警告、0 错误，下列各项重跑全过，修复还没有实机验证。第一版加了整批划区 `/build/zone/batch`（`zoneBatch`）、整批施工 `/build/batch`（`buildBatchV1`）、离家空房门槛 `/city/households/move-out`（`householdMoveOut`）和地形写入的设置文件开关，口径见[能力真值表](capability-truth-matrix.md)；四种构建 0 警告、0 错误，桥合同 314、构建隔离 7、同根编译 5、主城构建 9 全过，交通部分没动。上一版 2026-12-31（补丁 `a3c4e7dd…`、目录树 `3e9fa70f…`）加了混合路口读车道、拆除清单上限 200、航道端点取水面、队首方向四项，主城版和默认版构建 0 警告、0 错误，桥合同 199、优先权 19、旁路车道 81 全过，这四项还没有实机验证。再上一版 2026-12-30 离线结果：四种构建 0 警告、0 错误，桥合同 199、Next 22、优先权 19、TLE 60、构建隔离 7、同根编译 5、主城构建 9 全过。测试档构建已在独立测试档实测通过五项并重新载入核对；主城构建同日在主城载入运行，让行写入和撤销已实机验过。
