---
owner: platform
last_verified: 2026-12-21
source_of_truth:
  - AGENTS.md
  - docs/playbooks/INDEX.md
  - scripts/check_agent_knowledge.py
---

# 空白 Agent 入口演练记录（2026-12-21）

## 演练约束

- 只允许从主入口 [AGENTS.md](../../AGENTS.md) + workspace L0 铁律出发；
- 每个任务统计“读入口/路由/Playbook”跳数与“实际执行工具”调用次数；
- 目标：3 次工具调用内定位正确工具/playbook，且引用全部可达、不落入历史入口。

## 演练结果

| 序号 | 典型任务 | 路由路径（跳数） | 首次执行工具/证据 | 结果 |
|---|---|---|---|---|
| 1 | 跑单个测试并修复失败 | AGENTS.md → docs/testing/README.md → test.py（2 跳） | `python d:\filework\test.py --root <wt> --file <path>` | PASS |
| 2 | 新建表/修改 migration 并过门禁 | AGENTS.md → docs/playbooks/dev-migration.md → metadata_gate（2 跳） | `python -m meta.tools.metadata_gate --steps sync_schema_sqlite,sync_schema_pg,migration_equivalence` | PASS |
| 3 | 改 feature flag 并验证回滚 | AGENTS.md → docs/playbooks/flag-change.md → ReleaseFlagService（2 跳） | `python -m meta.tools.flag_consumer_guard` + flag 测试 | PASS |
| 4 | 启用质量门禁并跑就绪检查 | AGENTS.md → docs/playbooks/quality-gate-enable.md → gate_readiness（2 跳） | `python -m meta.tools.gate_readiness --json`、`quality_gate_seed --json` | PASS |
| 5 | 运营巡检与恢复演练 | AGENTS.md → docs/playbooks/backup-restore-ops.md → governance_ops_inspect（2 跳） | `python -m meta.tools.governance_ops_inspect --json`、`recover_db.py --drill` | PASS |

## 发现与修正

- 演练发现 `AGENT_INDEX.md` 曾引用旧端口/旧 handover，已收敛到 [ENV_AND_PORTS.md](ENV_AND_PORTS.md) 与 [docs/INDEX.md](../INDEX.md)。
- 工具命令统一登记到 [TOOLS.md](TOOLS.md)，由 `scripts/check_agent_knowledge.py --strict` 检查文件/模块存在。
- Playbook 路由统一登记到 [docs/playbooks/INDEX.md](../playbooks/INDEX.md)；自动检查要求 Tier-1 Playbook 文件存在、带元数据并被索引引用。

## 复跑方式

```powershell
python scripts/check_agent_knowledge.py --strict
python d:\filework\test.py --root <worktree> --file meta\tests\tools\test_agent_knowledge.py
```
