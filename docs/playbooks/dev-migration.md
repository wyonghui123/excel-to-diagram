---
owner: platform
last_verified: 2026-12-21
source_of_truth:
  - docs/MIGRATION_GUIDE.md
  - meta/migrations/
  - tools/config/deploy_topology.yaml
---

# Playbook：开发 / 新表 / Migration

## 触发条件
新表/改表/新增列/索引/后端模块/BO 元数据变更。

## 先决检查
1. `python scripts/service_manager.py doctor`
2. `git status --short` 与 `git worktree list`，确认未在主工作树写别人改动；
3. 必读 [docs/MIGRATION_GUIDE.md](../MIGRATION_GUIDE.md) 与 `.trae/rules/AGENT_INDEX.md`。

## 执行路径
1. 明确 owner 与阶段：`expand → migrate → contract`；单步声明只允许一个 phase；
2. 新表/列走 migration owner，不手改 generated schema；运行期表不进 generated_schema；
3. 修改 service/contract 时先写/更新对应契约测试与迁移测试；
4. 仅跑目标测试，再跑门禁聚合；
5. 更新 spec/TODO/runbook 中的证据（提交号 + 测试路径）。

## 验证/证据
```powershell
python d:\filework\test.py --root <worktree> --file meta\tests\migrations\<test>.py
python -m meta.tools.metadata_gate --steps sync_schema_sqlite,sync_schema_pg,migration_equivalence
python -m lint_tests --changed --baseline meta\tests\lint_baseline.json --fail-on medium
```
涉及规则模型时追加 `python -m meta.tools.rule_model_audit --strict`。

## 回滚 / 停止
- 任何 `contract` 或删列/改语义变更必须有前置 `expand` 与人工审批，缺失则停止；
- 主工作树有未提交他人改动、迁移双向漂移、门禁非 0 时不得继续；
- 禁止用 pytest 直达或弱化断言绕过。

## 相关链接
[docs/MIGRATION_GUIDE.md](../MIGRATION_GUIDE.md)、[docs/testing/README.md](../testing/README.md)、[docs/specs/INDEX.md](../specs/INDEX.md)
