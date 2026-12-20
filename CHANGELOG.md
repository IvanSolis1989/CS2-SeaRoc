# 变更日志

上游来源、完整 SHA 和许可证见 [上游锁](docs/upstream-lock.json)。观察、采纳与实机验收的记录口径见 [上游同步 SOP](docs/upstream-sync-sop.md#01-上游登记与变更日志)。

## 2026-12-20

### 观察

五个公开仓库的默认分支 HEAD 均与已锁定或选定提交一致。下表记录各基线已有的上游变更。

| 仓库 | 默认分支与基线 | 基线涉及的上游变更 |
| --- | --- | --- |
| LancerComet/cities-skylines-2-mcp | `master` · [`d035511`](https://github.com/LancerComet/cities-skylines-2-mcp/commit/d035511273b912bf505aece3f31355f8d370f22d) | 合入交通报告、载具普查、路网读取、相联道路施工和行政区编辑等工具，以及相应集成修复与回归。 |
| mayor-modder/Cities2-MCP | `main` · [`5c6c11d`](https://github.com/mayor-modder/Cities2-MCP/commit/5c6c11d66e3954af20827cb5f6bab977a9dc6fc7) | 更新 Park Adventures 1.7.0f1 Wiki 语料和索引，版本见 [v0.6.0](https://github.com/mayor-modder/Cities2-MCP/releases/tag/v0.6.0)。 |
| Zedas030/cs2-agent-helpers | `main` · [`c741eae`](https://github.com/Zedas030/cs2-agent-helpers/commit/c741eaee55a2c8a97a617e7fe3ce4fbe2588a93b) | 更新 README、横幅和浅色/深色流程图。 |
| HamsterPark/cs2-carto-citymap | `main` · [`8826125`](https://github.com/HamsterPark/cs2-carto-citymap/commit/8826125a010653901c75f8f3debc20006fb82f0d) | 增加市政、公服、特殊交通图标与公园分区，修复机场和停车场的标记分类。 |
| nachocheesedog/cs2-mcp | `main` · [`20bb131`](https://github.com/nachocheesedog/cs2-mcp/commit/20bb131ba863e3e349b59d6dbdaec6a98aebb27f) | 增补社区资料署名，整理示例与示例配置。在该固定提交读取 [地形实现](https://github.com/nachocheesedog/cs2-mcp/blob/20bb131ba863e3e349b59d6dbdaec6a98aebb27f/mod/Terraform.cs)。 |

### 采纳

- 登记四个既有组件及 `cs2_terraform` 移植来源。隔离候选采用 LancerComet `d035511` 作为宿主基线，Nacho `20bb131` 作为地形源码来源。重建入口为 `patches/cs2mcp/cs2-terraform.patch`，补丁携带捐赠者的 MIT 许可副本 `LICENSE.nachocheesedog`。[上游锁](docs/upstream-lock.json)
- 隔离候选仅接入 `level` 局部平整、1–8 个显式刷点。默认预检返回实际笔刷边界和目标点高程；写入由候选守卫通过正式工单锁串行转发，结果不明时先回读。用本机 `26983845` 的游戏程序集编译，禁用自动部署。补丁在干净的锁定基线上重放后与候选树一致；原有 83 项 MCP 工具契约保持一致，候选共 84 项。 [构建与复测入口](docs/mcp-setup.md#7-地形平整隔离候选)

### 待实机

- `cs2_terraform` 隔离候选的游戏内工具加载、预演和地形结果待验。目标安装版本为 CS2 1.7.0f1（Steam build `26983845`），当前实机状态为 `UNOBSERVABLE_MANUAL_CHECK`。[安装核验](docs/research/cs2-build-26983845.md)
