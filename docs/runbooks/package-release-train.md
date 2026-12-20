# 包交付与发布列车 Runbook（AI-L8）

> 决策真源：`docs/specs/spec-ops-topology-deploy-infra-2026-12-17/spec.md` + `tools/config/deploy_topology.yaml`
> 契约 owner：`meta/core/release_train_contract.py`（版本兼容/N-1/迁移阶段/feature flag/弃用窗口）、
> `meta/core/extension_package_contract.py`、`tools/lib/release_gate.py`、`tools/lib/package_delivery_contract.py`。
> 本文只给操作顺序与验收命令，不复制枚举阈值；出现冲突以 owner 与拓扑为准。

## 1. 发布前 Pre-flight（必须全绿）

```powershell
python d:\filework\test.py --file meta\tests\core\test_release_train_contract.py
python d:\filework\test.py --file meta\tests\service\package\test_extension_package_install_runtime.py
python d:\filework\test.py --file meta\tests\service\package\test_rule_package_delivery_service.py
python d:\filework\test.py --file meta\tests\service\package\test_release_flag_runtime.py
python d:\filework\test.py --file meta\tests\migrations\test_v630_extension_package_installations.py
python d:\filework\test.py --file meta\tests\migrations\test_v631_feature_flag_overrides.py
python -m meta.tools.rule_model_audit --strict
python -m meta.tools.metadata_gate --steps sync_schema_sqlite,sync_schema_pg,migration_equivalence
python -m lint_tests --changed --baseline meta\tests\lint_baseline.json --fail-on medium
```

检查项：
- `rule_model_audit --strict` 必须 0 error / 0 warning（含 `layered_delivery`/`doc_ssot`/`metadata_driven`）；
- 迁移契约与 SQLite/PG snapshot 无漂移（运行期表由迁移拥有、不进 generated_schema）；
- 变更前后台账确认：备份状态健康（见 §6），否则先补一次全量/DB 备份；
- 发布列车声明通过 `release_train_contract.validate_release_train`，核心版本来自平台版本 owner（`app_dependency.get_platform_version`）。

## 2. 迁移阶段顺序：expand → migrate → contract

规则（owner = `release_train_contract.MIGRATION_PHASES`）：

| 阶段 | 允许 | 禁止 |
|---|---|---|
| `expand` | 只做新增/兼容（新列/新表/双写准备） | 声明 `breaking=True`；删列/改语义 |
| `migrate` | 双写/回填/校验一致 | 删除 N-1 仍依赖的结构 |
| `contract` | 仅在后续发布移除旧结构 | 与 `expand` 同版本发布；单 Migration 同时声明 expand+contract |

- 每个迁移声明必须有 `id` / `phase` / `release_version`；`contract` 必须 `depends_on` 前置 `expand`；
- 单步声明 `phases` 只允许 1 个阶段（防止单 Migration 破坏 N-1）；
- 同一条链（`chain_id`）阶段必须严格按 `expand → migrate → contract` 递增，且 `contract` 发布版本必须晚于 `expand`；
- 人工审批点：执行含 `contract` 或移除类变更前，须在发布单登记 `migrate` 动作审批（环境变量名以 `release_gate.APPROVAL_ENV_VARS` 为准，本文不复制）。

## 3. 扩展包发布顺序（安装 / 升级 / 回滚）

1. **安装/升级前置**：
   - 包生命周期必须为 `published`（`deprecated` 允许但带弃用提示；`draft`/`retired` fail-closed）；
   - 含 `code_extension` 的包必须先走环境发布拿到 `code_release_id`，再调用 apply 绑定（本服务不写代码产物）；
   - `master_data_seed_refs` 只走独立 L4 种子轨（`master_data_seed_service.py` 账本 + `seed-apply` 审批），不随包 apply 写主数据。
2. **升级（pull）**：
   - 先用 `/api/v2/rules/packages/plan` 审阅 `disposition_counts` 与 `preview.items`：
     - `preserve`：租户新增且基线未含，保留；
     - `manual_merge`：租户与基线都改过，需人工确认，不自动覆盖；
     - `update`：仅更新未被租户改动的基线行；
   - 组件/基线行被移除时，包 manifest 必须声明 `upgrade` 模式 + `migration_plan`，并在 apply 时提供 `migrate` 动作审批；
   - 审批环境变量按动作由 `release_gate.APPROVAL_ENV_VARS` 决定（install/upgrade 各自独立，不可复用）。
3. **push 补丁**：
   - 仅当 manifest `push_allowed=true`、`upgrade_policy` 白名单允许且为纯配置补丁（不得携带 code_extension）；
   - 必须基于已安装版本（`previous_version` 非空），变更组件必须全部落在白名单内；
   - 需升级审批并写 `PUSH` 审计记录（`audit_logs` 可查）；超出白名单 fail-closed。
4. **回滚**：
   - 只接受显式审批的 revert 处置：`revert_requests` 非空且全部包含于 `approved_reverts`；
   - 需 `config-revert` 动作审批；若涉及 `code_release_id`，另需 `prod-rollback` 动作审批并在返回 `rollback_steps` 记录 `code_release_rollback`；
   - 回滚后核验安装态与账本一致：`extension_package_installations.source_deployment_id == package_deployments.id`、版本恢复为 `previous_version`、账本 `status=reverted` 且 `rollback_ref` 已写；
   - 卸载走 `POST /api/v2/rules/packages/installations/<id>/uninstall`（需 config-revert 审批，账本同步 reverted，重复调用幂等）。
5. **租户覆盖保留核验**（升级后必做）：
   - 对比升级前快照：租户修改过的行 `name/字段` 仍为租户值；租户新增行仍在；双改行保持 `manual_merge` 未覆盖；
   - 自动化回归：`test_extension_package_install_runtime.py::test_install_upgrade_preserves_overrides_and_installation_state`；
   - 虚拟分发回归：`test_virtual_extension_distribution.py`。

## 4. N-1 兼容验收

- 兼容窗口由 `release_train_contract.compatibility_matrix()` 给出（当前核心版本 N 与 N-1 两个版本）；
- 目标环境/包 manifest `platform_compat` 必须命中 N 或 N-1，包格式 major 必须受支持，否则发布拒绝；
- 验收：
  ```powershell
  python d:\filework\test.py --file meta\tests\core\test_release_train_contract.py
  ```
- 升级发布后保留一个 N-1 验收环境跑一遍 plan/apply 干跑（零写入）与契约测试，确认 N-1 未破坏。

## 5. Feature flag 灰度与回滚

- 词表 owner：`release_train_contract.RELEASE_FEATURE_FLAGS`（默认全部关闭）；
- 运行期覆盖表：`feature_flag_overrides`（v631 迁移；`ReleaseFlagService` 读写）；解析入口 `feature_flags.resolve_release_flag`；
- 打开：`ReleaseFlagService.set_override(flag_name, 'on', updated_by=..., reason=...)` 或环境变量；
- 关闭/回滚：`set_override(flag_name, 'off')` 或 `clear_override(flag_name)` 回到默认关闭；
- fail-closed：未登记 flag / 非法状态 / 覆盖表不可读一律返回关闭，不存储/求值租户脚本或任意公式；
- 审批点：flag 打开属于发布动作，按环境登记 `prod-deploy` 动作审批（环境变量名见 `release_gate.py`），发布单记录开关名与回滚值。

## 6. 备份 / 恢复演练联动（AI-L9r）

- 账本表 `package_deployments`、`seed_deployments`、`extension_package_installations` 属数据库级全量/DB 备份覆盖；
- 演练检查：`python scripts/recover_db.py --drill --backup-dir <dir> --db <db> --report <report.json>`，
  报告 `checks.ledger_tables` 必须为 ok（平台库场景校验账本表与 `plan_hash` 列存在）；
- 恢复后校验：同一包版本同 `plan_hash` 重放必须幂等（不新增账本行）；不同 `plan_hash` 必须被 `PACKAGE_LEDGER_REPLAY_CONFLICT` 拒绝；
- 健康摘要与告警：`/api/v2/rules/health` 响应含 `package_delivery`（失败/partial 计数、最近成功时间、重放冲突计数、种子失败计数）与映射告警（不泄露 payload）。

## 7. CI 门禁引用清单

```powershell
python d:\filework\test.py --file meta\tests\core\test_release_train_contract.py
python d:\filework\test.py --file meta\tests\service\package\test_extension_package_install_runtime.py
python d:\filework\test.py --file meta\tests\service\package\test_release_flag_runtime.py
python d:\filework\test.py --file meta\tests\migrations\test_v630_extension_package_installations.py
python d:\filework\test.py --file meta\tests\migrations\test_v631_feature_flag_overrides.py
python d:\filework\test.py --file tools\tests\test_package_delivery_ops.py
python -m meta.tools.rule_model_audit --strict
```

> 禁止绕过：不得用 `pytest` 直达、不得弱化断言、不得跳过 `rule_model_audit --strict`（CI schema-check 阻断）。
