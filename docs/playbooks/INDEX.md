---
owner: platform
last_verified: 2026-12-21
source_of_truth:
  - docs/agent/TOOLS.md
  - docs/agent/KNOWLEDGE_POLICY.md
---

# 任务 Playbook 路由（从主入口第 2 跳）

> 使用方式：`AGENTS.md` → 本页（按任务/关键词选卡）→ 对应 playbook（第 3 跳）→ 工具执行与证据验收。
> Playbook 只给操作顺序与验收口径，不复制枚举/阈值/端口；真源以各卡 `source_of_truth` 为准。

| 任务场景 | 触发关键词 | Playbook | 主工具 | 守护测试 |
|---|---|---|---|---|
| 开发 / 新表 / 迁移 | 新表、改表、migration、schema、后端模块、BO | [dev-migration.md](dev-migration.md) | `python -m meta.tools.metadata_gate` | `meta/tests/migrations/`、`tools/tests/test_package_delivery_ops.py` |
| 测试 / 修复失败 | 跑测试、修复失败、新增测试、--failed | [testing-and-fix.md](testing-and-fix.md) | `python d:\filework\test.py` | `meta/tests/tools/test_agent_knowledge.py` |
| Feature Flag 变更 | flag、开关、灰度、override、回滚开关 | [flag-change.md](flag-change.md) | `meta/services/release_flag_service.py` | `meta/tests/service/governance/test_package_registry_service.py`、`meta/tests/api/test_governance_flag_api.py` |
| 制品 / 扩展包发布 | 发版、registry、promote、revoke、影响分析 | [artifact-release.md](artifact-release.md) | `python -m meta.tools.rule_model_audit --strict` + `meta/services/package_registry_service.py` | `meta/tests/service/governance/test_package_registry_service.py` |
| 变更 / 审批 / Rollout / 补偿 | change、审批、执行、灰度发布、回滚、补偿 | [change-rollout-compensation.md](change-rollout-compensation.md) | `meta/services/change_control_service.py` | `meta/tests/service/governance/test_change_control_service.py`、`test_effect_execution_service.py` |
| 质量门禁启用 / 初始化 | 质量门禁、供应商资质、设备校准、就绪检查 | [quality-gate-enable.md](quality-gate-enable.md) | `python -m meta.tools.gate_readiness --json` | `meta/tests/tools/test_gate_readiness.py`、`test_quality_gate_seed.py` |
| 备份 / 恢复 / 巡检 / WORM | 备份、恢复演练、告警、过期审批、审计归档 | [backup-restore-ops.md](backup-restore-ops.md) | `python -m meta.tools.governance_ops_inspect --json` | `tools/tests/test_package_delivery_ops.py`、`meta/tests/tools/test_governance_ops_inspect.py` |
| 多 Agent / Worktree / 交接 | worktree、多 Agent、端口隔离、合并、清理 | [multi-agent-handoff.md](multi-agent-handoff.md) | `python scripts/service_manager.py doctor` | `meta/tests/tools/test_agent_knowledge.py` |
| DocFlow 规则管理 / 策略变更 | 单据流、doc_flow、规则发布、类型映射、选单、聚合、表单服务、基线 diff | [doc-flow-rule-management.md](doc-flow-rule-management.md) | `python -m meta.tools.doc_flow_rule_seed --check --json` | `meta/tests/service/doc_flow/test_doc_flow_strategies.py`、`test_doc_flow_rule_metadata_guard.py` |

## 通用约束

- 任何任务先跑 `python scripts/service_manager.py doctor`，再按本卡执行；
- 先查工具目录 [docs/agent/TOOLS.md](../agent/TOOLS.md) 与真源，不在文档外自创第二套阈值/端口；
- 出现需要默认关闭开关、生产变更、人工审批、跨域表/主数据确认时，停止并交由人类 owner；
- 新知识按 [KNOWLEDGE_POLICY.md](../agent/KNOWLEDGE_POLICY.md) 决定落点（测试/门禁/playbook/trigger gate）。
