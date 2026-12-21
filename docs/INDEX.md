---
owner: platform
last_verified: 2026-12-21
source_of_truth:
  - AGENTS.md
  - .trae/rules/AGENT_INDEX.md
  - docs/specs/INDEX.md
---

# docs/INDEX.md（文档门户）

> 本页只做当前活跃文档导航；历史 handoff / incident / V007.x 文档保留在原处仅作档案，不作为当前规则。活跃文档健康检查：`python scripts/check_agent_knowledge.py --strict`。

## 0. 必读入口

| 文档 | 用途 |
|---|---|
| [AGENTS.md](../AGENTS.md) | 项目行为指引（硬规则/搜索约定/任务入口） |
| [docs/agent/ENV_AND_PORTS.md](agent/ENV_AND_PORTS.md) | 环境 / 端口 / worktree / service_manager 槽位总表 |
| [docs/agent/TOOLS.md](agent/TOOLS.md) | Tier-1 工具目录与测试证据 |
| [docs/playbooks/INDEX.md](playbooks/INDEX.md) | 任务型 Playbook 路由（第 2 跳） |
| [docs/agent/KNOWLEDGE_POLICY.md](agent/KNOWLEDGE_POLICY.md) | 知识准入/落点/DoD/复审闭环 |
| [docs/agent/BLANK_AGENT_DRILL_2026-12-21.md](agent/BLANK_AGENT_DRILL_2026-12-21.md) | 空白 Agent 入口演练记录 |
| [.trae/rules/AGENT_INDEX.md](../.trae/rules/AGENT_INDEX.md) | 按“我要做什么”定位规则 |
| [docs/testing/README.md](testing/README.md) | 测试分层、唯一入口、路由与夹具 |
| [docs/AGENT_INFRA.md](AGENT_INFRA.md) | 多 Agent/部署旧入口的收口导航页 |

## 1. 运维 / 部署 / 恢复

| 文档 | 用途 |
|---|---|
| [OPS_MANUAL.md](OPS_MANUAL.md) | 拓扑查询、发布回滚、健康检查、告警 |
| [DEPLOYMENT_STANDARDS.md](DEPLOYMENT_STANDARDS.md) | 编码/部署/审计规范（拓扑真源版） |
| [MIGRATION_GUIDE.md](MIGRATION_GUIDE.md) | migration 创建/运行/lint |
| [INCIDENT_RESPONSE_RUNBOOK.md](INCIDENT_RESPONSE_RUNBOOK.md) | 告警/事故响应 |
| `tools/config/deploy_topology.yaml` | 环境事实唯一真源（`python -m tools.lib.deploy_topology show production`） |

## 2. 治理 / 质量 / 规格 / 待办

| 文档 | 用途 |
|---|---|
| [specs/INDEX.md](specs/INDEX.md) | 全部 spec 生成索引（脚本维护，禁止手改） |
| [TODO_LONGTERM.md](TODO_LONGTERM.md) | 长期任务/验收证据/触发待办 |
| [runbooks/quality-gate-enablement.md](runbooks/quality-gate-enablement.md) | 质量门禁启用/灰度/回滚/初始化/失准运营 |
| [masterdata/open-confirmations.yaml](masterdata/open-confirmations.yaml) | 主数据人工确认唯一台账 |
| `meta/config/gate_readiness.yaml` + `meta/tools/gate_readiness.py` | 质量门禁就绪单一入口 |
| `meta/config/trigger_gates.yaml` + `meta/tools/trigger_gates.py` | 受控待办/触发条件机器可判定记录 |

## 3. 历史档案说明

- `docs/` 下的 `DEPLOY_HANDOVER_*`、`HANDOFF_*`、`INCIDENT_*`、`V007.*`、`DEEP_DIVE_*` 等为历史快照；如需引用请注明“历史”，不要当成当前操作规范。
- 旧入口 [docs/README.md](README.md)、[docs/AGENT_INFRA_DETAILED.md](AGENT_INFRA_DETAILED.md) 已收敛为指针，原文见 git 历史。
- `docs/specs/INDEX.md` 的条目数量以脚本生成结果为准，本文不复制计数。
