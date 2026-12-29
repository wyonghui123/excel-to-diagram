# 质量门禁启用 Runbook（供应商资质 / 设备校准）

> 对应 L23 C 23.8–23.11；唯一配置与就绪检查入口：`meta/config/gate_readiness.yaml` + `meta/tools/gate_readiness.py`。
> 门禁默认关闭（`require_supplier_qualification=false` / `require_equipment_calibration=false`），启用必须经人类签字。

## 数据初始化清单（启用前准备）

- **供应商资质（23.8）**：准备 `category`（物料组→资质类别映射）与 `site`（供应商地点→检验地点映射）主数据；由供应商域投影 `supplier_qualification` 有效记录（**前置条件**：该投影写方 `SupplierQualificationService` 已就绪且至少存在 1 条 active 结论，即 `spec-supplier-crm-app-ssot-2026-12-29.md` B1 完成；在此之前 `require_supplier_qualification` 开关不得置 true）；维护 `party_relations` 唯一 vendor 往来关系；在控制参数 `quality.qualification.scope_map` 写入 `version/groups/orgs/sites`（含采购组织映射与默认范围说明）。归属边界：质量域只读消费投影，不写供应商域真源。
- **设备校准（23.9）**：准备设备/仪器主数据 `equipment`（含设备类型与校准目标范围）；维护 `equipment_calibration_specs`（active 且 is_required，归属 `equipment_id` 或 `equipment_kind` 二选一、周期单位合法、同目标唯一 active 强制规格）；准备 `equipment_calibrations`（active 记录、`next_due_at`）；归属决策：设备主数据归资产/设备域，校准规格与记录归质量域（见质量 spec §11.2）。
- 上述初始化由业务/主数据 owner 准备；Agent 只可起草与跑 preflight，不得自主修改默认关闭的生产门禁或代替人工签字。
- 初始化种子工具（L23 23.8/23.9）：模板 `meta/config/quality_gate_seed.template.yaml`，确认后 `python -m meta.tools.quality_gate_seed --input <seed.yaml> --db <meta.db> --json` 校验并输出幂等 SQL 计划，`--apply` 要求 `status: confirmed` 且目标表存在。

## 启用（Enable）

1. 运行 `python -m meta.tools.gate_readiness --json` 查看数据/映射/告警/runbook/人工签字是否就绪（退出码 0=可启用，1=存在阻断，2=配置或运行异常）。
2. 人工在 `docs/masterdata/open-confirmations.yaml` 将对应 MDC 项（MDC-003 供应商 / MDC-002 校准）改为 `confirmed` 并填写 `decision_ref`。
3. 修复数据/映射阻断后，在质量域控制参数中把 `enable_flag` 设为 `true`（灰度范围优先最小组织）。
4. 复跑 gate_readiness，确认 `status=ready`。

## 灰度（Canary）

1. 先在单组织/最小业务范围开启，观察 1–2 个作业周期。
2. 仅当阻断告警无新增、且抽样/收货业务指标正常后，再扩大范围。
3. 灰度期间保持回滚开关可达（见下）。

## 回滚（Rollback）

1. 立即将 `rollback_flag` 设为 `false`（默认关闭），门禁恢复关闭且行为不回归。
2. 核对 `quality.inspection.qualification_block_mode` / `calibration_block_mode` 是否需临时切 `warn`（仅限审批授权）。
3. 记录回滚原因与影响单号；业务恢复后在待确认台账补记复盘。

## 数据修复（Data Fix）

- 供应商资质：补齐 `supplier_qualification` 有效记录（由 `SupplierQualificationService` 产出，B1 写出）与 `party_relations` 唯一 vendor 关系；在 `quality.qualification.scope_map` 补齐 `version/groups/orgs/sites` 映射，避免空映射或多重 vendor 关系歧义。
- 设备校准：补齐 `equipment`、`equipment_calibration_specs`（active 且 is_required，规格归属 equipment 或 equipment_kind 二选一）与 `equipment_calibrations`（active 记录）。
- AQL 抽样：缺标准行/版本不匹配/区间歧义时，返回 422/409 并在 `details.fix_hint` 给出修复动作；**B2 自动接收/拒收判定不做**（另立 ADR 触发前禁止实现）。

## 到期/失准运营流程（23.9）

1. **提醒**：按 `equipment_calibrations.next_due_at` 周期巡检，到期前提醒设备负责人送检（只读查询/通知，不改开关）。
2. **隔离/降级**：校准过期或失准设备关联的检验/放行按 `calibration_block_mode` 处理；默认 `block` 阻断，审批授权后临时降级 `warn` 并留痕。
3. **受影响批次/工单回查**：按设备关联的检验记录/工单回溯已放行批次，评估是否需复检/召回并登记质量事件。
4. **人工放行审批**：例外放行必须由具备授权权限的人类审批并填写原因，写入审计；Agent 仅可只读查询、起草或发起申请，不得自主放行。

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
