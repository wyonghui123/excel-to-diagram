---
owner: platform
last_verified: 2026-12-21
source_of_truth:
  - scripts/ports.json
  - scripts/service_manager.py
  - scripts/agent_bootstrap.ps1
  - tools/config/deploy_topology.yaml
---

# 环境 / 端口 / Worktree 总表（唯一解释页）

> 本文只解释几套容易混淆的概念与查询方式；**具体数字与端点以列出的真源文件/命令为准**，不要在其他文档手写第二份。

## 1. 本地服务端口（开发/测试）

- 默认共享端口真源：`scripts/ports.json`（当前默认 FE=3006、BE=3010）。
- 查询/体检唯一入口：`python scripts/service_manager.py doctor`。
- 启停/重启统一走 `scripts/service_manager.py`；禁止 `npm run dev`、`Get-Process python` 判活、`taskkill /F /IM python.exe`。

## 2. service_manager 会话槽位（改后端需重启验证时）

- `slot 0` = 共享环境，所有会话只使用、不重启。
- `slot N > 0` = 私有沙箱，端口由 `service_manager.py` 按步长派生（slot1 → FE 3026 / BE 3031，步长 20）。
- 流程：`python scripts/service_manager.py acquire-session` → 得到 `SM_SLOT` 与端口 → `start/restart --slot N` 验证 → `release-session --slot N`。
- 真源：`scripts/service_manager.py` 的 `_slot_ports()` / `SLOT_STRIDE`。

## 3. Agent worktree 端口（agent_bootstrap）

- `scripts/agent_bootstrap.ps1` 使用 `-Port 3011–3019`（`3010` 保留给主实例）与 `AGENT_PORT` 环境变量，用于隔离测试/Agent 运行，**不是**上面的 service_manager 槽位端口。
- worktree 路径：脚本在仓库父目录创建 `${AgentName}-worktree`（当前示例：`D:/filework/gov-exec-worktree`）；分支名 `${AgentName}-${BaseBranch}`。
- 真源：`scripts/agent_bootstrap.ps1`、`_wt_service.py`。

## 4. 部署/远端环境

- 环境事实唯一真源：`tools/config/deploy_topology.yaml`。
- 查询：`python -m tools.lib.deploy_topology show production`（staging 同理）。
- 运维操作：`docs/OPS_MANUAL.md`、`docs/DEPLOYMENT_STANDARDS.md`、`tools/validate_deploy_topology.py --scan-all`。

## 5. 相关 Playbook

- 多 Agent / worktree / 交接：[docs/playbooks/multi-agent-handoff.md](../playbooks/multi-agent-handoff.md)

## 6. 禁止事项

- 不得在规则/文档/代码中硬编码第二份端口或环境端点表；
- 不得把 `AGENT_PORT`（3011–3019）与 `SM_SLOT` 私有槽位（3026/3031 起）混用；
- 不得在主工作树直接 commit/stash 其他 Agent 的改动。
