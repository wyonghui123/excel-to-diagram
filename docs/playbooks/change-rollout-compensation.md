---
owner: platform
last_verified: 2026-12-21
source_of_truth:
  - meta/core/effect_contract.py
  - meta/services/change_control_service.py
  - meta/services/fleet_rollout_service.py
  - meta/services/approval_service.py
---

# Playbook：变更 / 审批 / Rollout / 补偿

## 触发条件
创建或审批变更、执行 rollout、灰度到全量、失败回滚/补偿、过期审批处置。

## 先决检查
1. `python scripts/service_manager.py doctor`
2. 明确变更类型与 effect 合同、目标环境/租户、审批策略、回滚方案；
3. 审批人须具备目录授权（governance:approve / release_approver 等），Agent 不得替代人类审批；
4. 先查现有审批是否过期/待处理，避免重复提交。

## 执行路径
1. `plan` 预览 → 创建 change → `submit` 进入审批；
2. 查看审批详情 `approval_progress` 与 `next_actions`；人工 decide 后记录审计；
3. rollout 先 canary/最小租户，核对健康与指标，再放量；
4. 失败/补偿按 effect 合同执行真实回滚与补偿，保留 `compensation_failed` 等审计；
5. 过期未决审批由 `meta.tools.governance_approval_expire` 批量幂等处置。

## 验证/证据
```powershell
python d:\filework\test.py --root <worktree> --file meta\tests\service\governance\test_change_control_service.py
python d:\filework\test.py --root <worktree> --file meta\tests\service\governance\test_effect_execution_service.py
python d:\filework\test.py --root <worktree> --file meta\tests\service\governance\test_fleet_rollout_service.py
python d:\filework\test.py --root <worktree> --file meta\tests\service\governance\test_approval_policy_service.py
```
运营健康/告警：`python -m meta.tools.governance_ops_inspect --json`；live 场景见 `meta/tests/e2e/test_governance_live_e2e.py`。

## 回滚 / 停止
- 审批过期、无权审批、补偿失败、预算超限、健康告警 critical → 停止并交人类；
- 不得绕过审批或跳过真实回退/补偿动作，不得把补偿失败降级为成功；
- 生产变更必须记录 reason 与审批证据。

## 相关链接
[docs/specs/spec-governance-agent-native-execution-2026-12-21.md](../specs/spec-governance-agent-native-execution-2026-12-21.md)、[docs/agent/TOOLS.md](../agent/TOOLS.md)
