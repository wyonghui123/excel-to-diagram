---
owner: platform
last_verified: 2026-12-21
source_of_truth:
  - meta/services/package_registry_service.py
  - meta/core/package_registry_contract.py
  - docs/runbooks/package-release-train.md
---

# Playbook：制品 / 扩展包发布与撤销

## 触发条件
发布/验证/晋级/撤销 registry 制品、查询依赖/升级影响/where-used、扩展包安装升级。

## 先决检查
1. 必读 [package-release-train.md](../runbooks/package-release-train.md)；
2. 确认制品状态与合法迁移链（如 uploaded → verified → published，撤销走 revoke）；
3. 确认签名、sha256、平台兼容窗口（N/N-1）与审批要求；
4. 含 `code_extension` 时先取得 `code_release_id`；`master_data_seed_refs` 只走独立种子轨。

## 执行路径
1. 创建/校验制品：registry create/verify；
2. 发布前查 `dependencies`、`impact`、`registry/where-used`，核对目标键与影响面；
3. `promote` 到目标状态并保留 reason；记录操作者/审计；
4. 安装/升级/回滚按 runbook §3，升级先看 `disposition_counts` 与 `manual_merge`；
5. 需要撤销时走 `revoke`（带 reason，幂等），并评估受影响安装/租户覆盖保留。

## 验证/证据
```powershell
python d:\filework\test.py --root <worktree> --file meta\tests\service\governance\test_package_registry_service.py
python d:\filework\test.py --root <worktree> --file meta\tests\service\package\test_extension_package_install_runtime.py
python d:\filework\test.py --root <worktree> --file tools\tests\test_package_delivery_ops.py
python -m meta.tools.rule_model_audit --strict
```
live 场景见 `meta/tests/e2e/test_governance_live_e2e.py`。

## 回滚 / 停止
- 已发布制品撤销走 `revoke`；安装态回滚需审批（config-revert/prod-rollback），不得绕过；
- `draft`/`retired` 或平台兼容不匹配 fail-closed；无审批/签名不完整时停止。

## 相关链接
[package-release-train.md](../runbooks/package-release-train.md)、[docs/agent/TOOLS.md](../agent/TOOLS.md)
