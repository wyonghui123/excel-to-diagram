# 质量门禁启用 Runbook（供应商资质 / 设备校准）

> 对应 L23 C 23.8–23.11；唯一配置与就绪检查入口：`meta/config/gate_readiness.yaml` + `meta/tools/gate_readiness.py`。
> 门禁默认关闭（`require_supplier_qualification=false` / `require_equipment_calibration=false`），启用必须经人类签字。

## 启用（Enable）

1. 运行 `python -m meta.tools.gate_readiness --json` 查看数据/映射/告警/runbook/人工签字是否就绪（退出码 0=可启用，1=存在阻断，2=配置或运行异常）。
2. 人工在 `docs/masterdata/open-confirmations.yaml` 将对应 MDC 项（MDC-003 供应商 / MDC-002 校准）改为 `confirmed` 并填写 `decision_ref`。
3. 修复数据/映射阻断后，在质量域控制参数中把 `enable_param` 设为 `true`（灰度范围优先最小组织）。
4. 复跑 gate_readiness，确认 `status=ready`。

## 灰度（Canary）

1. 先在单组织/最小业务范围开启，观察 1–2 个作业周期。
2. 仅当阻断告警无新增、且抽样/收货业务指标正常后，再扩大范围。
3. 灰度期间保持回滚开关可达（见下）。

## 回滚（Rollback）

1. 立即将 `rollback_param` 设为 `false`（默认关闭），门禁恢复关闭且行为不回归。
2. 核对 `quality.inspection.qualification_block_mode` / `calibration_block_mode` 是否需临时切 `warn`（仅限审批授权）。
3. 记录回滚原因与影响单号；业务恢复后在待确认台账补记复盘。

## 数据修复（Data Fix）

- 供应商资质：补齐 `supplier_qualification` 有效记录与 `party_relations` 唯一 vendor 关系；在 `quality.qualification.scope_map` 补齐 `version/groups/orgs/sites` 映射，避免空映射或多重 vendor 关系歧义。
- 设备校准：补齐 `equipment`、`equipment_calibration_specs`（active 且 is_required，规格归属 equipment 或 equipment_kind 二选一）与 `equipment_calibrations`（active 记录）。
- AQL 抽样：缺标准行/版本不匹配/区间歧义时，返回 422/409 并在 `details.fix_hint` 给出修复动作；**B2 自动接收/拒收判定不做**（另立 ADR 触发前禁止实现）。

## 验证（Verify）

```
python -m meta.tools.gate_readiness --json
python -m meta.tools.gate_readiness --phase declaration --json
python -m meta.tools.gate_readiness --gate quality_supplier_qualification --json
python -m meta.tools.metadata_gate
```

## 告警与 SLO

- 告警事件映射 owner：`tools/lib/package_delivery_ops.py::EVENT_ALERT_MAP`；
- 环境健康阈值复用 `tools/config/deploy_topology.yaml`，不新增第二阈值体系。
