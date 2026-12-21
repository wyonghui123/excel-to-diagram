---
owner: platform
last_verified: 2026-12-21
source_of_truth:
  - meta/core/release_train_contract.py
  - meta/services/release_flag_service.py
  - docs/runbooks/package-release-train.md
---

# Playbook：Feature Flag 变更与回滚

## 触发条件
打开/关闭/灰度 flag、设置 override、排查 flag evaluate、回滚开关。

## 先决检查
1. 必读 [package-release-train.md §5](../runbooks/package-release-train.md)；
2. 确认 flag 名在 `release_train_contract.RELEASE_FEATURE_FLAGS` 白名单；未登记按 fail-closed 处理；
3. 明确优先级：环境变量 > 运行期 override > 默认关闭；先查当前 override 与目标范围（租户/ring）。

## 执行路径
1. 记录变更单：flag 名、目标值、范围、回滚值、审批动作；
2. 通过统一入口 `ReleaseFlagService.set_override / clear_override`（或治理 API `/api/v2/governance/flags/...`）修改；
3. 用 `evaluate`/`resolve_release_flag` 验证目标范围与未命中范围结果；
4. 业务验证后清理临时 override，或按发布单保留灰度；
5. 若来自用户脚本/任意公式，拒绝执行。

## 验证/证据
```powershell
python d:\filework\test.py --root <worktree> --file meta\tests\service\package\test_release_flag_runtime.py
python d:\filework\test.py --root <worktree> --file meta\tests\api\test_governance_flag_api.py
python d:\filework\test.py --root <worktree> --file meta\tests\e2e\test_governance_live_e2e.py
python -m meta.tools.flag_consumer_guard
```
live E2E 需隔离环境变量；无环境自动 skip，不能把 skip 当通过。

## 回滚 / 停止
- 回滚：`set_override(flag, 'off', ...)` 或 `clear_override(flag)`，再 evaluate 确认恢复默认关闭；
- 生产打开 flag 属发布动作，缺审批/记录时停止；
- 非法状态、白名单外 flag、override 表不可读时不得继续，交人类 owner。

## 相关链接
[package-release-train.md](../runbooks/package-release-train.md)、[docs/agent/TOOLS.md](../agent/TOOLS.md)
