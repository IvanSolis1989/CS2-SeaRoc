# SeaRoc Next 的 .8 可选只读桥

该补丁在 CS2MCP 0.9.0-searoc.8 源码树 **645d64246cc384dad6ab32f26b97d92df141afb2** 上编译。它仍使用同一个 CS2MCP 进程、既有本机 HTTP 监听器、鉴权与 ECS 主线程队列。能力由 /ping 的 capability 名称声明，运行中的实际取数仍以请求回执为准。正式施工、预演、控制速度及存档全部沿用原入口。

[补丁](../patches/next/cs2mcp8-next-readonly.patch)不附游戏程序集、资产、城市数据或可执行二进制。已有 .8 不提供下列新路径。接入时应使用 SeaRoc Next 已登记且授权的只读工具，或继续既有读取方式。MCP 的城市当前状态、全城指标和告警仍由原工具提供。

## 读数与变化批次

| 方法和路径 | 作用 | 主要回执 |
| --- | --- | --- |
| GET /next/entities | ids 为 1–64 个不同的版本化 index:version，逗号分隔。可带 scene | SNAPSHOT，scene、frame、loadGeneration、rows |
| GET /next/changes，初次 | ids 与上同，可带 scene。服务端只建立一个本地观察缓存 | BASELINE，scene、feed、after=0、sampleFrame、loadGeneration、leaseSeconds、rows |
| GET /next/changes，后续 | scene、feed、after 必填。limit 为 1–4 个批次，默认 4 | DELTA，after、head、more、sampleFrame、loadGeneration、batches |
| GET /next/design-prefabs | kind 为 tree、staticObject 或 surface，query 为 2–80 字符，limit 为 1–50，默认 25。可带 scene | CATALOG，scene、frame、kind、matches、truncated、complete、examined、incompleteReason、rows |

四类成功回执均含 schema=1。变化批次含 sequence、frame、rows。按 sequence 顺序替换单个版本化实体的完整摘要，保存服务端返回的 after。more=true 时可继续读历史批次，期间无需再次读 ECS。序号只在已观察字段确有变化时递增，因此同帧可有多条序号，无变化也可有新 sampleFrame。同帧读数不应在时序指标中当作多次独立模拟观察。

scene 绑定桥实例与原生加载代次。进程重启、加载、回菜单或换档后，要用新场景的实体清单重新建立基线。读取超出历史保留范围返回 HTTP 409 / OVERFLOW，带 earliestAfter、head 和 resyncRequired=true。过期或换场返回 HTTP 409 / FEED_EXPIRED 或 SCENE_CHANGED。旧缓存留作历史证据，不能把缺页、冲突或者读取失败当作零变化。启动新基线会完整返回所有指定记录。持有超过 head 的游标、缺参数或无效版本号返回 HTTP 400。没有可用载入时原桥同样会拒绝读数。

基线最多并存 8 份，120 墙钟秒无读取则过期。 已超时离队的新入口在主线程跳过；取消的基线不保留可用槽位，已取消的历史轮询不续租。各自保留最近 32 个变化批次。没有后台扫描和长轮询。服务在游标到 head 时，才按已监视的最多 64 个实体读取一次。建议先做已有只读取图和锚点发现，再挑与工程或运营相关的 IDs 订阅。观察间出现又恢复的变化、未订阅的实体、新生的未知 ID、未纳入字段和分区格网均需要既有来源；本接口没有宣称提供完整 ECS 事件日志。尚无实机测得的读取时延。

读数将 temporary、deleted、destroyed、missing 与 present 分开。道路边提供起终点及有原生曲线时的四个贝塞尔控制点和长度。建筑可读其原生 Building.m_RoadEdge，正式联网仍依既有路口及道路端口回读。建筑、树和其他物体带原生变换、Prefab 与 Owner 的版本化引用。Surface 对象另给 surface.nativeNodeCount、surface.complete、surface.nodes，原生缓冲须有 3–64 个有限坐标才返回完整顶点。点列仅是世界坐标的原生边界，适用于出图和选区比对；它不证明新铺面几何可建。缺缓冲、节点不足、过大或坐标无效时只报告不完整。

Python 调用方通过获准的只读采集函数使用这些路径。将实体表按 (index, version) 建索引，从 BASELINE 保存 (scene, feed, after)，拉取 DELTA 时核对身份和序号连续性，成功应用整页后才保存新 after。FEED_EXPIRED、SCENE_CHANGED、OVERFLOW 或序号不连续均抛弃该游标，重新取基线。调用失败时暂留上次已验证值及时间。正式施工核验继续使用原有原生真预演、保护与送后读回。

## 树、摆件、铺面和路口

目录行返回原生实体与名称、类型、锁定状态、可读的 ObjectGeometryData 尺寸。目录按类别查找，入口最短间隔 1 墙钟秒，过频返回 HTTP 429 / CATALOG_RATE_LIMITED 和 retryAfterMilliseconds。一次最多接收 1024 个原生 chunk 元数据并检查 256 个实体。收到请求后以 4 毫秒为遍历预算，在进入下一条原生读前检查；单次已开始的 ECS 查询不能由桥强行中断，4 毫秒不代表 HTTP 或主线程硬时限。complete=false 时，examined 是实查候选数，matches 是匹配数下限，incompleteReason 报 NATIVE_CHUNK_LIMIT、ENTITY_SCAN_LIMIT 或 ELAPSED_TIME_BUDGET，truncated=true。它不表示全量搜索完成，也没有承诺翻页可以补全。即使 complete=true，返回行数仍受 limit 限制，须同时 truncated=false 方可作为完整匹配集。静物分类只展示原生 StaticObjectPrefab 且有几何、排除普通建筑和 AssetStamp 的目录条目。它不证明某个 Prefab 可以独立放置，亦不取代实际可用、权属和碰撞核验。首次加载告警沿用 .8 的 stalenessWarning。

- **树**可以用既有 /prefabs?category=tree 或新目录找 TreeData，沿用原 /build/preview/place、/build/place 与 /city/objects 的真实读回。可以把树阵离线展开成现有单对象操作。该补丁没有新增批量写接口，也不将旧场景的 Prefab Entity 当持久身份。若需要连续原生新点，LineTool 的线、曲线、网格和固定种子可借鉴做点位草图。 [LineTool 的原生工具源码与说明](https://github.com/algernon-A/LineTool-CS2)
- **摆件与铺面**由带能力 `decorBatchV1` 的桥整批放置和撤除（`/build/decor/batch`、`/build/decor/remove`，预演在 `/build/preview/decor/` 下），现场读回走 `GET /city/decor`。只收独立静物（含树、贴花）和带渲染面的铺面；建筑、网络件、带子网的附着件不收，预演须逐件通过且没有连带拆除。施工只用 `scripts/decor.py`（离线出方案和平面图、预演、放置、撤除、核对，逐件记账，结果未定只读回）。桥端和实机行为未验证前，按预演回执和现场读回为准。做法参考 [AreaBucket 源码](https://github.com/Cmyna/AreaBucket)
- **Placemaker 整块设计**由带能力 `placemakerV1` 的桥驱动已装的 Placemaker 模组（预演 `/build/preview/placemaker`，确认、取消、撤除在 `/build/placemaker/` 下，读回在 `/placemaker/` 下），只走它的公开成员，不引用它的 DLL。施工只用 `scripts/decor.py pm-*`：预览停着时游戏暂停，设计变了不建，结果未定只读回。桥端和实机行为未验证前，按预览回执和现场读回为准。
- **原版路口**仍走原 /city/road-graph 和 /build/preview/junction、/build/junction，保留当前信号控制、按进口禁转及过街的范围。
- **Traffic** 的车道连接和优先规则用其工具内部临时定义及存档数据。换路型、反向、道路模板变化可使旧规则失效。未发现受支持的稳定写入口及版本化回读契约，保持离线车道图，不直接调 UI 工具或写私有组件。 [Traffic 使用说明](https://github.com/krzychu124/Traffic/blob/main/README.md) · [LaneConnectorToolSystem](https://github.com/krzychu124/Traffic/blob/main/Code/Tools/LaneConnectorToolSystem.cs)
- **Traffic Lights Enhancement** 的定制相位属于上游工具和额外存档数据。发布说明与本地游戏版本不同，未证兼容或公开写入接口。有原路轴和流量输入时可先离线描述相位；如果未来有受支持接口，一个节点的同类控制须有清楚的唯一归属。 [TLE 项目及存档说明](https://github.com/slyh/Cities2-TrafficLightsEnhancement) · [TLE 操作指南](https://github.com/slyh/Cities2-TrafficLightsEnhancement/blob/master/GUIDE.md)

上游单实体 inspection 已能查居民与员工，本补丁沿用它采用的版本化身份与主线程执行边界，增加固定量摘要而不重复逐户读取。Unity ECS chunk change 版本会随写访问而变化，并不等于实体字段值变化。因此这一版对所选字段按值比较，不把 ECS 的脏块或工具暂态当成有效施工变化。 [Evity 上游能力表](https://github.com/Evity/cities-skylines-2-mcp) · [Unity ECS 变更版本说明](https://docs.unity3d.com/Packages/com.unity.entities%401.4/manual/systems-version-numbers.html)

## 离线验收

准备独立的 .8 源码目录。645d642… 是 Git **tree**，用它作为独立索引/检出的文件基准，不能作为 commit 参数切分支。使用补丁前可通过独立索引执行 git apply --check --cached --whitespace=error-all。应用后从独立源码根执行下列命令，部署开关须关闭。

~~~~powershell
dotnet build CS2MCP.Bridge/CS2MCP.Bridge.csproj -c Release -p:DeployToGame=false -p:SkipDeploy=true
~~~~

从 SeaRoc Next 根构建和运行纯变化日志测试。BridgeSourceDir 指向已打补丁的独立源码目录，测试产物可留在同一临时目录。

~~~~powershell
$bridgeSource = (Resolve-Path -LiteralPath '.next-bridge-src/CS2MCP.Bridge').Path
dotnet build patches/next/tests/NextChangeFeed.Tests.csproj -c Release --artifacts-path .next-bridge-src/test-build "-p:BridgeSourceDir=$bridgeSource"
dotnet .next-bridge-src/test-build/bin/NextChangeFeed.Tests/release/NextChangeFeed.Tests.dll
~~~~

本机候选产物 [CS2MCP.dll](../.next-bridge-src/CS2MCP.Bridge/bin/Release/CS2MCP.dll) 与 [CS2MCP.pdb](../.next-bridge-src/CS2MCP.Bridge/bin/Release/CS2MCP.pdb) 仅供隔离验收。桥及干净树应用补丁的重放均以 0 警告、0 错误编译。22 项离线断言覆盖相同值、读取失败和取消的原子性、八个超时基线、同帧变化、版本化状态、顺序重放、溢出、批量上限以及目录实体数和耗时界限。原生局部读数、未知资产、换档场景失效、Surface 边界和实际游戏时延仍需独立实机验证；本轮没有登录游戏、部署或写入游戏安装目录。
