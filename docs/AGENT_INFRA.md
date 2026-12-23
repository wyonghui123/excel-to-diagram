---
status: active-navigation
owner: platform
last_verified: 2026-12-21
---

# AGENT_INFRA.md（已收敛为导航页）

> 原 765 行多 Agent/部署速查正文已于 2026-12-21 收敛；历史内容仅通过 `git log -p -- docs/AGENT_INFRA.md` 查阅，不再作为当前执行依据。

## 当前入口

| 主题 | 唯一入口 |
|---|---|
| 项目硬规则与搜索约定 | [AGENTS.md](../AGENTS.md) |
| 环境 / 端口 / worktree / service_manager 槽位 | [docs/agent/ENV_AND_PORTS.md](agent/ENV_AND_PORTS.md) |
| 工具目录 | [docs/agent/TOOLS.md](agent/TOOLS.md) |
| 按任务查规则 | [.trae/rules/AGENT_INDEX.md](../.trae/rules/AGENT_INDEX.md) |
| 文档门户 | [docs/INDEX.md](INDEX.md) |
| 测试路由与夹具 | [docs/testing/README.md](testing/README.md) |
| 运维/部署 | [docs/OPS_MANUAL.md](OPS_MANUAL.md)、[docs/DEPLOYMENT_STANDARDS.md](DEPLOYMENT_STANDARDS.md) |
| 部署环境真源 | `tools/config/deploy_topology.yaml`（`python -m tools.lib.deploy_topology show production`） |
| Migration | [docs/MIGRATION_GUIDE.md](MIGRATION_GUIDE.md) |
| 治理/质量门禁 | [docs/runbooks/quality-gate-enablement.md](runbooks/quality-gate-enablement.md)、[docs/specs/INDEX.md](specs/INDEX.md) |

## 历史锚点去向

- 旧 worktree 路径表 / `release-prep` 固定 worktree：已废弃，统一见 [ENV_AND_PORTS.md](agent/ENV_AND_PORTS.md)。
- 旧 V007.x 部署/监控/身份检查 SOP：归入 [OPS_MANUAL.md](OPS_MANUAL.md) 与 [INCIDENT_RESPONSE_RUNBOOK.md](INCIDENT_RESPONSE_RUNBOOK.md)，旧正文见 git 历史。
- 自验证/服务启停：以 `scripts/service_manager.py`、`scripts/_wt_service.py`、`scripts/self_verify.py` 的 `--help` 为准。
- 多 Agent 行为约束：以 workspace `.trae/rules/IRON-RULES-CHEATSHEET.md` 与 `agent-ops.md` 为准。
