---
owner: platform
last_verified: 2026-12-21
source_of_truth:
  - AGENTS.md
  - docs/agent/TOOLS.md
  - scripts/check_agent_knowledge.py
---

# 知识准入与维护规则（Knowledge Policy）

> 目标：让后续 Agent 用**更短的入口**自然找到可靠知识；控制规则文件继续膨胀，过期知识及时收敛。

## 1. 四个判断问题

任何新规则/经验/踩坑进入仓库前，先回答：

1. 这是**长期规律**还是临时状态？临时状态只进 TODO/工单，不进规则。
2. 能否编码成**测试、lint、门禁、工具 `fix_hint`/退出码**？能编码的优先编码，不新增说明文。
3. 如果不能编码，应该更新**哪份现有 playbook/runbook/spec/TOOLS.md**？优先改现有文件，不新建独立规则文件。
4. 如果暂不实施，登记到 `meta/config/trigger_gates.yaml` 或 `docs/TODO_LONGTERM.md` 受控项，写明触发条件/owner。

## 2. 知识落点矩阵

| 知识类型 | 唯一落点 | 例子 |
|---|---|---|
| 环境/端口/拓扑事实 | 配置真源 + `docs/agent/ENV_AND_PORTS.md` 导航 | `scripts/ports.json`、`tools/config/deploy_topology.yaml` |
| 系统约束/不可违反口径 | 合同/测试/lint/门禁 | `meta/core/effect_contract.py`、`check_agent_knowledge.py` |
| 工具用法与退出码 | 工具自身 `--help`/docstring + `docs/agent/TOOLS.md` | `meta/tools/gate_readiness.py` |
| 可重复操作流程 | `docs/playbooks/*.md`（复杂细节下沉 runbook） | `docs/playbooks/quality-gate-enable.md` |
| 延后事项/触发条件 | `meta/config/trigger_gates.yaml` + TODO | 未触发不实施 |
| 历史决策/事故/交接 | spec / runbook / 历史档案（明确标注历史） | `docs/specs/`、`HANDOFF_*` |
| 活跃规则总路由 | `AGENTS.md` + `.trae/rules/AGENT_INDEX.md` | 只做导航，不复制长正文 |

## 3. 规则文件增长控制

- 不新增第 N 个独立规则文件，除非：owner 明确批准、无现有文件可合并、必须自动加载且有测试/门禁约束。
- 活跃规则/工具/入口文档带 `owner / last_verified / source_of_truth`（`docs/agent/`、`docs/playbooks/INDEX.md` 强制）。
- 过期文档只留短指针并标注“历史/已迁移/已废弃”，旧正文靠 git 历史保留；不得在活跃入口引用。
- 新增 Tier-1 工具必须登记 `docs/agent/TOOLS.md` 与守护测试；新增任务域必须登记 `docs/playbooks/INDEX.md`。
- 知识健康检查：`python scripts/check_agent_knowledge.py --strict`，新增/修改入口后必须通过。

## 4. 功能/修复完成定义（DoD）

涉及新能力、流程或重要修复的变更，合并前至少满足：

- [ ] 入口路由：`AGENTS.md` / `AGENT_INDEX.md` / `docs/playbooks/INDEX.md` 能找到它；
- [ ] 工具/配置：命令、退出码、`--json`、真源路径明确；Tier-1 已登记 `TOOLS.md`；
- [ ] 验证：有测试或门禁（单元/服务/API/live/门禁脚本）且通过；
- [ ] 文档：runbook/playbook/spec/TODO 更新证据（提交号 + 测试 + 未完成项）；
- [ ] 延后项：写入 TODO 或 `trigger_gates.yaml`，写明触发条件/owner；
- [ ] 知识检查：`check_agent_knowledge.py --strict` 通过。

## 5. 复审/事故闭环

每次复审或事故后按顺序处理：

1. 现象与根因归入现有 owner 文档/代码，不新开平行规则；
2. 能转成测试/lint/门禁的，补守卫；
3. 能转成操作卡的，更新/新增 `docs/playbooks/*.md`；
4. 需未来触发的，更新 `trigger_gates.yaml`；
5. 清理过时入口/冲突描述，并运行知识健康检查；
6. 月度复盘检查 TODO 受控项与历史入口标记。

## 6. 相关入口

- [AGENTS.md](../../AGENTS.md)、[docs/INDEX.md](../INDEX.md)、[AGENT_INDEX.md](../../.trae/rules/AGENT_INDEX.md)
- [docs/playbooks/INDEX.md](../playbooks/INDEX.md)、[docs/agent/TOOLS.md](TOOLS.md)
- [BLANK_AGENT_DRILL_2026-12-21.md](BLANK_AGENT_DRILL_2026-12-21.md)
