# 主数据业务待确认清单

> 本文件由 `python -m meta.tools.masterdata_confirmations --generate` 生成，**禁止手改**。
> 唯一真源：`docs/masterdata/open-confirmations.yaml`；修改后必须重新生成并提交。

## 汇总

| 状态 | 数量 |
|---|---|
| open | 5 |
| confirmed | 1 |
| deferred | 0 |
| rejected | 0 |
| superseded | 0 |

## 明细

| ID | 领域 | 主题 | Owner | Approver | due_date | status | blocking_gate | 默认策略 | decision_ref |
|---|---|---|---|---|---|---|---|---|---|
| MDC-001 | quality | AQL 基线表复核 | 质量体系负责人 | 质量总监 / PM | 2026-12-31 | confirmed | 开启 quality.sampling.enabled_methods 含 aql 之前 | quality.sampling.enabled_methods 默认含 aql（2026-12-21 已确认启用 AQL 基线） | 2026-12-21 PM 确认质量 P2-5 AQL B1：采用 ANSI/ASQ Z1.4-2003 Level II 75 行基线 |
| MDC-002 | quality | 校准门禁口径（block_mode/gate_target/require_spec/instrument_kinds） | 质量体系负责人 + 设备主管 | 质量总监 | 2027-01-15 | open | 开启 quality.inspection.require_equipment_calibration=true 前 | quality.inspection.require_equipment_calibration 默认 false；门禁默认值仅在开关开启后生效 |  |
| MDC-003 | quality_supply | 供应商资质 category/site 投影与 scope_map | 采购质量 SQM + 供应链 | 质量总监 / 供应链负责人 | 2027-01-15 | open | 开启供应商资质校验门禁前 | 默认关闭/不阻断收货 |  |
| MDC-004 | tm | TM 运价/承运商资质口径与生效范围 | 物流/运输采购负责人 | 供应链负责人 / PM | 2027-01-31 | open | 启用运价取价/承运商资质强校验前 | 仅允许显式配置，缺省不阻断 |  |
| MDC-005 | asset_production | 设备 BOM 范围、来源与维护责任 | 设备资产负责人 + 生产负责人 | 生产负责人 / PM | 2027-01-31 | open | 设备 BOM 维护/发布启用前 | 只读/回退现有资产口径 |  |
| MDC-006 | asset | 资产保修边界与提示口径 | 资产负责人 + 财务负责人 | 财务负责人 / PM | 2027-02-15 | open | 保修提示正式上线前 | 保修提示默认关闭或仅信息展示 |  |

## open 项（需推动确认）

- **MDC-002** 校准门禁口径（block_mode/gate_target/require_spec/instrument_kinds）｜owner=质量体系负责人 + 设备主管｜due=2027-01-15｜阻断条件：开启 quality.inspection.require_equipment_calibration=true 前
- **MDC-003** 供应商资质 category/site 投影与 scope_map｜owner=采购质量 SQM + 供应链｜due=2027-01-15｜阻断条件：开启供应商资质校验门禁前
- **MDC-004** TM 运价/承运商资质口径与生效范围｜owner=物流/运输采购负责人｜due=2027-01-31｜阻断条件：启用运价取价/承运商资质强校验前
- **MDC-005** 设备 BOM 范围、来源与维护责任｜owner=设备资产负责人 + 生产负责人｜due=2027-01-31｜阻断条件：设备 BOM 维护/发布启用前
- **MDC-006** 资产保修边界与提示口径｜owner=资产负责人 + 财务负责人｜due=2027-02-15｜阻断条件：保修提示正式上线前

## confirmed 项

- **MDC-001** AQL 基线表复核｜approver=质量总监 / PM｜decision_ref=2026-12-21 PM 确认质量 P2-5 AQL B1：采用 ANSI/ASQ Z1.4-2003 Level II 75 行基线｜recertify_on=标准版本/检验水平/AQL 序列变更，或开关启用前
