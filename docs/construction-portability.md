# 换机恢复施工与点名办理

当前组合为游戏内桥 `0.9.0-searoc.8`、原版 83 工具 MCP 服务、同一次检出的 Python 脚本与角色配置。已迁入实机单步入口，旧电脑的临时工作树、历史批量驱动、手填锁文件和 `CS2_Z3_ROOT` 均不需要。新机仍需自行安装游戏，并单独迁移私有城市资料。

## 1. 离线自检

在仓库根目录操作。准备 Git、Python 3.11 以上、Node.js、.NET SDK 8。具体环境见 [README](../README.md#环境依赖)。以下命令不访问游戏。

```powershell
python scripts/git_privacy_guard.py install
python scripts/sync_agents.py --check
python scripts/release-tools/z3/run.py --help
python -m unittest discover -s scripts/tests -p "test_release_tools.py"
python -m unittest discover -s scripts/tests -p "test_prepare_bridge.py"
```

Git 钩子按本次检出位置安装。另按[三端接入备忘](mcp-setup.md)配置本机 MCP 路径，并在 Codex 的 `/hooks` 确认信任。不要复制旧电脑的 Git 配置、客户端凭据或派单锁。

三个客户端均从仓库根目录使用下列完整脚本路径。OpenCode 按命令片段匹配权限，工作目录单独设置且命令只写 `python run.py` 时，单凭文件名无法确认是哪份脚本。不要用这种形式派单。这些项目规则用于协作，不能替代操作系统权限隔离。

## 2. 还原施工桥

在新检出中按[上游锁](upstream-lock.json)准备基版。已有正确的上游目录可跳过克隆。服务从原版目录构建，游戏桥在另一个目录构建。不要把带补丁的 113 工具服务注册到现有角色。

```powershell
git clone https://github.com/LancerComet/cities-skylines-2-mcp.git vendor/cities-skylines-2-mcp
git -C vendor/cities-skylines-2-mcp checkout --detach d035511273b912bf505aece3f31355f8d370f22d
python scripts/prepare_bridge.py
```

[还原工具](../scripts/prepare_bridge.py)从本地 Git 源码重放八份补丁，按锁校验并输出到 `.local/upstreams/cs2mcp-actions`。另有上游副本时可加 `--source "<本地上游仓库>"`。核对末层源码树为 `645d64246cc384dad6ab32f26b97d92df141afb2`。若已有目录校验冲突，保留现场副本，改在全新检出中重建。该命令不会向 Mods 写入文件。

核对目标游戏与锁表中已验证的 Steam build `26983845` 和游戏程序集。各命令成功后再进行下一步。把下方游戏路径替换为包含 `Cities2_Data` 的游戏安装目录。

```powershell
npm --prefix vendor/cities-skylines-2-mcp/mcp-server ci
npm --prefix vendor/cities-skylines-2-mcp/mcp-server run build
dotnet build .local/upstreams/cs2mcp-actions/CS2MCP.Bridge/CS2MCP.Bridge.csproj -c Release "-p:GamePath=<游戏安装目录>" -p:SkipDeploy=true -p:DeployToGame=false
```

另获换装批准、保存并确认游戏进程退出后，按[接入备忘第 10 节](mcp-setup.md#10-换装-searoc8)安装和回读本次 Release 产物。新机编译路径可能使 DLL 哈希不同。用安装前后的同批文件核对哈希，再由获授权的实机会话核对 `cs2_ping` 的桥版本。正式施工前确认对应存档与载入身份。

## 3. 续建已有城市

- 先让旧机完成在途请求，核清未定结果，留好最新独立存档、滚动槽和对应游戏资料。不要让两台电脑同时施工。
- **私下迁移**对应城市的方案、批准、会诊和分块，所有独立版本目录、工单与回执，存档画像、空间登记、时序、城市日志、`logs/rollback/` 台账及其引用的备份。保留各版本相对目录和历史证据。不要将这些文件、游戏存档、密钥、运行锁或用户配置推到 GitHub。仓库自带的模板不能恢复城市。
- 旧工单中的方案和批准可能是绝对路径。由实机会话在新机根据真实载入重采、按原批准和旧工单正规续编，核对工单实际指向。不要改写工单里的路径、已发记录或批准指纹来强行续办。若存在未定发送，先在原址回读。
- 现场能力分工见[施工席手册](agents/builder-ops.md)。用 `rollback_slots.py status` 读五槽和未决，`plan_executor.py compile` 编单，`verify` 只读核对，`observe` 按授权观察。分区逐格回读由授权角色经 `bridge_guard.py` 读取 `/city/zoning/cells`。批后独立另存由施工席使用已有游戏保存工具，回读 `/game/saves`。用 [work_order_log.py](../scripts/work_order_log.py) 记录收尾，不用历史临时脚本。

## 4. 点名施工

仅供 `builder-ops` 使用。先确认已授权的工单、现场和暂停状态。下面是同一次操作的不同写法，**只选一条**。尖括号均为操作人员替换的占位符，不是固定城市或点位。

```text
python scripts/release-tools/z3/run.py <期次> <步骤编号> --proposal <方案编号>
python scripts/release-tools/z3/run.py <期次> <步骤编号> --wo "<当前工单路径>"
python scripts/release-tools/z3/run.py <期次> <步骤编号>
```

默认从仓库的 `logs/work-orders/` 中按期次及步骤查找唯一工单。存在同名项时指定方案或工单。`--wo` 相对路径按命令运行目录解释。入口位置与工作目录无关。

[run.py](../scripts/release-tools/z3/run.py) 通过 [drv.py](../scripts/release-tools/z2/drv.py) 取工单身份、获取单写锁，调用 `rollback_slots.py save` 保存基准，按原执行器的 `wanted` 点名，采用 `max_ops=1`、`brief=False`。不额外勾选检查点，不自行复速。辅助模块不提供旧批量命令。体检照常记录，已批单座普通或沿岸设施、已批点名商工划区沿用执行器的例外范围。住宅、办公和其他步骤不享受这项例外。原有预演、保护、适用 TIA、堵点和死锁规则保留。

运行后看点名步骤的 `step_state` 和原址读回。`PHASE_PARTIAL` 可以表示该步已完成而本期仍有其他事项。`ALREADY_COMPLETE` 表示工单已有完成记录。执行器额度不能解释为整条流程只有一次网络请求。基准保存、预演、读回和获准的附带操作各自有请求。超时、结果不明或工单显示已发送时不要重启命令碰运气。先只读核对原址，按正式回执恢复。

执行回执位于 `logs/release-tools/z3/`，已由 Git 忽略。点名步骤状态和发送历史仍由原工单保管。未点名的步骤不会被选中施工，原执行器仍可能更新全期复核标记。回执中的 `sent` 是执行器计数，遇到明确拒绝也应保留原始响应。例如正式放置收到 `409 would_demolish` 时，执行器可记录为零，不能据此断定从未发过请求。日志、工单与锁文件不得作为可分发工具打包。

实机使用过的是点名设施和划区的原流程。新入口已做离线回归。涉及自动拆除的修路工单仍受旧执行器的拆除重试逻辑影响，单次调用可能向同一建筑发出两次拆除请求。授权只允许一次物理写入时，不要用它处理这类工单。
