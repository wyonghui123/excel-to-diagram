---
owner: platform
last_verified: 2026-12-21
source_of_truth:
  - tools/lib/package_delivery_ops.py
  - scripts/backup-scheduler.sh
  - scripts/recover_db.py
  - tools/ops_scheduler_v1.1.py
---

# Playbook：备份 / 恢复 / 巡检 / WORM

## 触发条件
备份/恢复演练、运营巡检、告警处理、过期审批、审计不可变触发器与 WORM 归档。

## 先决检查
1. 读 [package-release-train.md §6](../runbooks/package-release-train.md) 与 [docs/OPS_MANUAL.md](../OPS_MANUAL.md)；
2. 查当前健康/告警：`python -m meta.tools.governance_ops_inspect --json`；
3. 确认告警推送复用既有 `tools.alert_monitor.send_im` 与事件映射，不新建第二套阈值/通道；
4. 确认目标环境已完成 `scripts/backup-scheduler.sh install`（每日 03:20 审计 WORM 任务）。

## 执行路径
1. 运营巡检：`python -m meta.tools.governance_ops_inspect --json --fail-on-alert`；
2. 批量过期审批：`python -m meta.tools.governance_approval_expire --json`（幂等，记录 expired_ids）；
3. 审计不可变：`python -m meta.tools.governance_audit_worm --ensure-triggers --verify --archive --json`；
4. 恢复演练：`python scripts/recover_db.py --drill --db <db> --report <report.json>`，检查 `checks.ledger_tables` 与 `append_only_audit`；
5. 告警 critical 按 [INCIDENT_RESPONSE_RUNBOOK.md](../INCIDENT_RESPONSE_RUNBOOK.md) 升级人工。

## 验证/证据
```powershell
python d:\filework\test.py --root <worktree> --file tools\tests\test_package_delivery_ops.py
python d:\filework\test.py --root <worktree> --file tools\tests\test_backup_ops_a9.py
python d:\filework\test.py --root <worktree> --file meta\tests\tools\test_governance_ops_inspect.py
```

## 回滚 / 停止
- WORM verify/触发器安装失败、恢复演练失败、审计链异常 → 停止并升级事故；
- 不得绕过 append-only 触发器或删除证据；不得用新阈值/新推送通道替代既有 owner；
- 推送失败返回非 0 时保留本地 JSON 巡检证据。

## 相关链接
[package-release-train.md](../runbooks/package-release-train.md)、[INCIDENT_RESPONSE_RUNBOOK.md](../INCIDENT_RESPONSE_RUNBOOK.md)、[docs/agent/TOOLS.md](../agent/TOOLS.md)
