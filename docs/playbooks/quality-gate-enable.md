---
owner: platform
last_verified: 2026-12-21
source_of_truth:
  - meta/config/gate_readiness.yaml
  - meta/tools/gate_readiness.py
  - docs/runbooks/quality-gate-enablement.md
  - docs/masterdata/open-confirmations.yaml
---

# Playbook：质量门禁启用 / 初始化

## 触发条件
启用/灰度/回滚质量门禁（供应商资质、设备校准）、跑就绪检查、初始化种子数据。

## 先决检查
1. 必读 [quality-gate-enablement.md](../runbooks/quality-gate-enablement.md)；
2. 确认人工确认台账 MDC 项（MDC-001/002/003）已 confirmed 且签字/decision_ref 完整；
3. 确认 category/site、设备/校准规格/记录等主数据已由 owner 确认；
4. 门禁默认关闭、`aql_boundary.auto_accept_reject_decision=false` 不可改。

## 执行路径
1. 初始化种子：`python -m meta.tools.quality_gate_seed --input <seed.yaml> --db <db> --json`（先 dry-run，确认后再 `--apply`）；
2. 就绪预检：`python -m meta.tools.gate_readiness --phase preflight --json`；有阻断先修数据/映射/签字；
3. 最小组织灰度：按 runbook 设置 `enable_flag` 控制参数，做业务校验；
4. 回滚：将 `rollback_flag/开关` 恢复默认关闭，复跑 preflight 确认零回归；
5. 记录证据：preflight 报告、种子应用结果、测试结果与变更单。

## 验证/证据
```powershell
python -m meta.tools.gate_readiness --json
python -m meta.tools.quality_gate_seed --input <seed.yaml> --db <db> --json
python d:\filework\test.py --root <worktree> --file meta\tests\tools\test_gate_readiness.py
python d:\filework\test.py --root <worktree> --file meta\tests\tools\test_quality_gate_seed.py
python d:\filework\test.py --root <worktree> --file meta\tests\tools\test_trigger_gates.py
```

## 回滚 / 停止
- 任一 preflight 阻断、无人工签字、到期/失准未处理、category/site 目标表缺失 → 停止并交业务/主数据 owner；
- Agent 不得自主打开默认关闭的生产门禁、不得代替人工放行或签字；
- AQL 自动接收/拒收永远禁止。

## 相关链接
[quality-gate-enablement.md](../runbooks/quality-gate-enablement.md)、[docs/specs/spec-quality-master-data-2026-12-20.md](../specs/spec-quality-master-data-2026-12-20.md)
