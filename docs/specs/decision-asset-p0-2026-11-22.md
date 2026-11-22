# 资产域 P0 八项决策建议（头部产品对照）

> 版本 v1.0 · 2026-11-22 · 性质：决策建议（只读研究，不含代码改动）
> 输入：[P0 实现方案 §10 R1–R8](file:///d:/filework/excel-to-diagram/docs/specs/plan-asset-management-p0-implementation-2026-11-22.md)、[SAP 研究](file:///d:/filework/excel-to-diagram/docs/specs/research-sap-operational-asset-management-2026-11-22.md)、[Fusion 业务侧](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-operational-asset-management-2026-11-22.md)、[EAM 横向](file:///d:/filework/excel-to-diagram/docs/specs/research-eam-vendors-benchmark-2026-11-22.md)
> 说明：SAP 细节来自公开资料整理，标〔待复核〕的事实不作为唯一依据；Fusion 结论有官方文档页支撑。

---

## 0. 决策总表

| # | 决策 | 建议 | 头部依据强度 | 迁移成本 |
|---|---|---|---|---|
| R1 | 停机分钟落点 | P0 派生 + 可选 action 记录；P1 再加 `cases.impact_minutes` | 中（Fusion Failure Event 有"是否停机"；SAP 有故障开始/结束） | 低 |
| R2 | 多设备事件粒度 | 一设备一 case；多设备用 `parent_case_id` 汇总 | 高（Fusion 物理层级父子同组织；SAP 多对象订单） | 低 |
| R3 | 多设备工单工序归属 | P0 工序不挂设备，默认主设备；P1 再加工序级 `equipment_id` | 中（SAP 对象清单在订单头，非工序级） | 低 |
| R4 | 质量检验与测量 | 保持两套；P1 只做可空引用，不双写 | 高（SAP PM 测量点/凭证 与 QM 检验特性分离；Fusion 仪表 ≠ 条件监控） | 低 |
| R5 | 序列跨组织 | 同法人跨 org 可调拨；跨法人禁止直接移动 | 高（Fusion 父子同组织 + 调拨前置；IFS 仅同 company） | 中 |
| R6 | 成本间接分摊 | P0 只做直接成本；P1 按工作中心费率分摊 | 高（SAP 结算需 costing sheet；Fusion 关单过账直接成本） | 低 |
| R7 | 位置编码掩码 | P0 不建掩码，用层级 + 类型校验；P1 可选结构标识 | 高（仅 SAP 强制掩码；Maximo/IFS/Fusion 均为灵活层级） | 低 |
| R8 | case 关闭与工单 | 默认阻断未完成工单；case_type 可配豁免 | 中（SAP 通知完成与订单 TECO 可配置联动） | 低 |
| R9 | 计划类型与扩展策略 | 单 `work_plan` 头表 + 按需 1:1 扩展表 | 高（SAP PM/QM 共享调度但分表；Maximo PM 与 Job Plan 分层） | 低 |

---

## 1. R1 停机分钟

**头部做法**

- Fusion：Failure Event 记录「是否停机、原因、解决、子资产致因」，停机是故障事件的属性，不是工单字段。
- SAP：通知有故障开始/结束与停机标识；工单有实际起止，但停机统计通常从通知取〔待复核〕。
- Maximo/HxGN/IFS：工单实际工时普遍不等于停机时长，停机一般单独记录。

**选项**

| 方案 | 优点 | 缺点 |
|---|---|---|
| A 只用 `detected_at/resolved_at` 派生 | 零新字段，P0 最快 | 无法表达多次停机、计划停机剔除 |
| B 加 `cases.impact_minutes` | 报表直接 | 平台表加列，需评估通用性 |
| C 用 `case_actions(RECORD_DOWNTIME, qty)` | 不改平台表，可多次记录 | 报表需聚合，语义隐晦 |

**建议：A + C 组合，P1 视报表再上 B。**
P0 以 `resolved_at − detected_at` 为默认停机；需要精确/多次停机时用 action 记录；只有当报表明确要求"一列停机分钟"时再加 `cases.impact_minutes`（通用字段，质量/交付 case 也可用）。

**理由**：Fusion 把停机放在故障事件而非工单，说明它属于"事件"语义；我们的 `cases` 正是事件，派生即可，先不加列。

---

## 2. R2 多设备事件粒度

**头部做法**

- Fusion：物理层级父子必须同组织；子资产继承顶层父资产位置；多资产可同单，但 Failure Event 归到具体资产/子资产。
- SAP：维护订单支持多对象（对象清单），但故障统计仍按对象。
- IFS：故障报告挂在具体 Object 上。

**建议：一设备一 case。**
- `cases.source_object_type='equipment'` + `source_object_id` 只指一台设备，MTBF/MTTR 口径清晰。
- 多设备同一事件（如产线跳停）建多个 case，用 `parent_case_id` 汇总；不引入 `case_equipment` 多对多。
- 若未来确实需要"一事件多设备"，再加 `case_lines` 的设备锚点（P1），不动主结构。

**理由**：四家的故障统计都以单对象为分母；多对多会让 MTBF 无法定义。

---

## 3. R3 多设备工单工序归属

**头部做法**

- SAP：对象清单在**订单头**，工序默认服务整单对象；工序级对象分配不是标准模型〔待复核〕。
- Fusion：工单支持多资产，但工序/任务通常不单独挂资产。
- IFS：Work Task 可绑定对象，但属高阶能力。

**建议：P0 工序不挂设备。**
- `work_order_equipment` 只表达"这单涉及哪些设备 + 主设备"；工序默认作用于主设备。
- 工序级设备归属 P1 再加 `work_order_operation.equipment_id`（可空，默认继承主设备）。
- 多设备场景下若工序差异大，优先拆单，而不是在一张单里做复杂分配。

**理由**：SAP 的对象清单在订单头，说明"多对象"首先是覆盖关系，不是执行关系；先保证成本与覆盖正确。

---

## 4. R4 质量检验与测量

**头部做法**

- SAP：PM 的测量点 + 测量凭证（IK11/IK12）与 QM 的检验特性/检验批是**两套对象**；测量点支持上下限与计数器，检验特性支持抽样与判定〔待复核〕。
- Fusion：仪表读数只驱动保养预测；阈值/故障触发靠条件事件，明确「仪表 ≠ 条件监控」。
- IFS：Test Point/Parameter 与质量检验分开。

**建议：保持两套，P1 只做可空引用。**
- 观测层 `measurement_record`；判定层 `inspection_line`；两者不互相写。
- P1：`inspection_line.measurement_id` 可空引用，或 `measuring_point.characteristic_id` 引用检验特性；只做"引用"，不做"同步双写"。
- 质量不合格 → 生成 `cases`，不直接改测量记录。

**理由**：三家都把"测量"与"判定"分开；合并会导致检验抽样、处置、返工语义丢失。

---

## 5. R5 序列跨组织

**头部做法**

- Fusion：物理层级父子必须同组织；库存位置的资产必须先做库存移动；跨组织保养需 Program 开关；位置同步要求序列控制且 1:1。
- IFS：Serial Object 移动仅限同 company。
- SAP：设备有"计划工厂"，可在工厂间转移；物料序列可按工厂分别建设备号〔待复核〕。

**建议：同法人跨 org 可调拨，跨法人禁止直接移动。**
- 允许：同 `legal_entity` 下 site/warehouse 之间，通过 `transfer_order`（有物料 + 序列）或安装使用期变更。
- 禁止：跨法人直接改 `equipment.org_id`；必须走"退役 + 新建设备"或正式的资产转移流程（P1）。
- 序列状态为 shipped/customer 时允许外部；在库设备跨组织必须先做库存移动。
- 安装校验：设备与目标位置的 `org` 必须同法人；跨法人安装直接拒绝。

**理由**：Fusion 与 IFS 都限制跨组织/跨公司移动，避免资产账与库存账脱节；SAP 的跨工厂也需显式转移动作。

---

## 6. R6 成本间接分摊

**头部做法**

- SAP：订单归集物料 + 内部作业 + 外协 + 间接费用，TECO 后按结算规则结算到成本中心/WBS/资产；间接费用依赖 costing sheet 配置。
- Fusion：关单过账物料 + 资源成本；间接费用通常在成本转移/分摊层处理。
- Maximo/HxGN：实际成本为主，间接分摊依赖费率表。

**建议：P0 只做直接成本。**
- `work_order_cost` = 物料实际 + 人工实际 + 外协实际；`overhead_allocated` 固定 0 并标注"未启用"。
- P1 引入工作中心费率与分摊规则（按工时或金额），此时再接 `resource_group` 的费率。
- 不在 P0 做结算分录；需要时走方案 A 的交接清单给外部财务。

**理由**：SAP 的间接费用依赖 costing sheet，属于"有 GL/CO 之后"的能力；P0 没有总账，做分摊只会产生无法验证的数字。

---

## 7. R7 位置编码掩码

**头部做法**

- SAP：功能位置有"结构标识"，定义层级数与编码掩码（如 `AAAA-BB-CC`），录入强校验〔待复核〕。
- Maximo：位置支持多级，但编码灵活，不强制掩码。
- IFS：Object Level + 父子约束，无掩码。
- Fusion：位置层级 + 类型，无掩码。

**建议：P0 不建掩码。**
- 用 `parent_id` + `location_type` + `object_level` + `serials_allowed` 表达结构；保存时校验层级与类型。
- P1 若客户要求"编号即结构"，再加可选 `structure_indicator`（模板 + 段位），仅对新建位置生效。
- 不把编码规则写进业务主键；`code` 仍由人工/序列生成。

**理由**：只有 SAP 强制掩码，其余三家都靠层级约束；掩码会把"改名/重组"变成高成本操作。

---

## 8. R8 case 关闭与工单

**头部做法**

- SAP：通知可独立完成（complete），订单 TECO 后可联动通知完成，属可配置行为〔待复核〕。
- Fusion：工单末道 count point 完成 → Completed；Close 才过账成本；故障事件与工单分开关闭。
- Maximo：Service Request 与 Work Order 分开，SR 可在工单完成后关闭，也可手工关闭并给原因。

**建议：默认阻断 + 可配置豁免。**
- 默认：存在关联 open 工单（非 Resolved/Closed/Cancelled）时，case 不允许 Closed；Resolved 可以。
- `case_types` 增加 `allow_close_with_open_order`（默认 false）；故障类强制 false。
- 关闭必须 `close_code`；故障类还需 `close_evidence_required`（照片/报告）。
- 强制关闭时记录原因与操作人，`reopen_count` 递增规则不变。

**理由**：SAP 的联动是可配置的，说明"严格阻断"不是唯一解；默认严格、按类型放宽，兼顾审计与现场效率。

---

## 9. R9 计划类型与扩展策略

**问题**：维修/点检/检测/质检/盘点/校准能否共用一张 `work_plan`？

**参数差异**：共性约 60%（日历、计量器、锚点、提前期、有效期、工作日历）；差异集中在 5 个维度——触发源（时间 vs 事务/事件）、产出物（工单/读数/检验批/盘点单/证书）、抽样（AQL）、冻结（截账）、路线（检查点顺序）。

**决策**

1. `work_plan` 头 + `work_plan_target` + `work_plan_line` 承载共性调度壳，不建 6 张独立计划表。
2. 类型专属字段**不塞宽表**；满足任一条件时建 1:1 扩展表：专属字段 ≥5 个、有独立状态/审批、产出物不是工单。
3. 扩展表按需落地：`work_plan_sampling`（QUALITY）、`work_plan_count`（STOCKTAKE）、`work_plan_route`（INSPECTION）。
4. 禁止用 JSON/KV 存类型差异；禁止让 `work_plan` 持有调度字段（见 exec spec §3.7 依赖方向）。
5. 当前 P0 只落地 `MAINTENANCE`，**暂不建任何扩展表**。

**理由**：SAP PM 的维护计划与 QM 的检验计划共享"周期 + 批次生成"思想但分表；Maximo 把 PM 与 Job Plan 分层；Oracle EAM 用规则组合表达差异。头部产品的共性是"调度壳统一、类型语义分表"。

**成本**：低（当前零新增表）。

---

## 10. 对实现方案的影响

| 决策 | 影响的表/字段 | 切片 |
|---|---|---|
| R1 | 无新字段（P0）；`cases.impact_minutes` 留 P1 | P0-6 |
| R2 | 无（用 `parent_case_id`） | P0-6 |
| R3 | 无（P1 加 `work_order_operation.equipment_id`） | P0-5 |
| R4 | `inspection_line` 引用留 P1 | P1 |
| R5 | `equipment.org_id` 校验、安装同法人校验 | P0-2 |
| R6 | `work_order_cost.overhead_allocated = 0` | P0-5 |
| R7 | `location.object_level` + 类型校验 | P0-1 |
| R8 | `case_types` 加 `allow_close_with_open_order` | P0-1 / P0-6 |
| R9 | 无（`work_plan` 三表已覆盖共性；扩展表按需） | P0-4 |

**结论**：9 项决策全部可以在不增加 P0 表的前提下落地；只有 R8 需要给 `case_types` 加一个布尔配置。

---

## 11. 仍待复核的事实

- SAP 通知"故障开始/结束"字段名与联动配置路径。
- SAP 订单对象清单是否允许工序级对象分配。
- Fusion Failure Event 的停机字段是"是否停机"还是同时存时长。
- Maximo/HxGN 对多设备工单的对象数量上限。

以上不阻塞 P0；实现时以平台现状与本文建议为准，事后用真实客户场景回归。
