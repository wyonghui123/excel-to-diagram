# 资产域规则模型接线清单

> 版本 v1.0 · 2026-11-22 · 性质：规则归属判定 + 接线设计（只读，不含代码改动）
> 上游：[规则模型 v1.4](file:///d:/filework/excel-to-diagram/docs/specs/spec-rule-model-2026-11-10.md)、[规则模型横向扩展 v0.9](file:///d:/filework/excel-to-diagram/docs/specs/spec-rule-model-platform-expansion-2026-11-18.md)、[P0 实现方案](file:///d:/filework/excel-to-diagram/docs/specs/plan-asset-management-p0-implementation-2026-11-22.md)
> 判据沿用四条件：**条件分支 / 处置动作 / explain 与治理 / 业务频改**；四条全中才进规则模型，缺一条降级为静态元数据、契约或机制。

---

## 0. 结论

| 归类 | 数量 | 内容 |
|---|---|---|
| 进规则模型（P0） | 6 | 工单释放、工单技术完成、case 关闭、设备退役、报修严重度默认、超领/超预算审批 |
| 进规则模型（P1） | 2 | 测量超限升级/静默（ops_alert）、工单派工路由（notification/route） |
| 参数化（control_parameter） | 6 | 最少工序数、无许可放行、超领容差、预测窗口、批大小、告警静默 |
| 不进（静态数据/契约/机制） | 8 | PM 周期、故障码、保修判定、安装唯一、跨组织、自动生成、成本分摊、编号 |

**净增量：0 张表、0 个新 rule_type。** 全部复用现有 `state_transition` / `default` / `approval` / `notification` 场景与 7 个动作词。

---

## 1. 判据与现有能力

平台规则模型五层：L0 事实 → L1 条件 AST → L2 typed 判定（Validation / StateGuard / Default / ApprovalRequirement）→ L3 动作（block / warn_ack / hold / route / notify / default / lock）→ L4 治理（版本、生效期、优先级、hit_policy、scope）。

现有 8 个场景：`default` / `control_parameter` / `line_type` / `approval` / `state_transition` / `doc_flow` / `sourcing` / `notification`。

**资产域不需要新增场景**：所有候选都能落到 `state_transition`（门禁）、`default`（字段默认）、`approval`（审批）、`notification`（路由）。只有 P1 的告警类需要 `ops_alert`（横向扩展已规划）。

---

## 2. 进规则模型（P0 六条）

| # | 规则 | 场景 | 条件（L1） | 动作（L3） | explain | 频改理由 |
|---|---|---|---|---|---|---|
| G1 | 工单释放门禁 | `state_transition`（New→In Progress） | 工序数 ≥ N；设备非退役；许可齐备；必填备件已预留；工单类型允许 | `block` / `warn_ack` / `hold` | 每条不满足项：字段、期望、实际 | 各厂对"无许可能否开工"要求不同 |
| G2 | 工单技术完成门禁 | `state_transition`（In Progress→Resolved） | count point 全确认；未清工时 ≤ 容差；未领料为 0；必录故障码 | `block` / `warn_ack` | 未确认工序清单 | 有的厂允许带尾工完成 |
| G3 | case 关闭门禁 | `state_transition`（Resolved→Closed） | 关联工单全 Resolved/Closed；验证完成；证据齐备；close_code 必填 | `block` / `hold` | 阻断工单/缺失证据 | 不同 case_type 严格度不同 |
| G4 | 设备退役门禁 | `state_transition`（In Service→Retired） | 无 active 安装；无 open 工单；无 open case；财务关联可结束 | `block` | 阻断项清单 | 退役审批口径按组织不同 |
| G5 | 报修严重度默认 | `default` | 设备 criticality；是否停机；影响产线；客户等级 | `default`（severity） | 哪条规则给了什么值 | 各站点对 major/critical 定义不同 |
| G6 | 超领/超预算审批 | `approval` | 领料超容差；工单成本超预算；外协金额超限 | `route`（生成审批） | 金额/比例、阈值、审批链 | 审批阈值和层级频繁调整 |

### 2.1 规则实例形态（示例，落库由规则中心管理）

```yaml
rule_code: AST-WO-RELEASE-001
scenario: state_transition
rule_type: state_guard
scope: { org: "*", site: "SH01" }
priority: 100
hit_policy: first
effective_from: 2026-12-01
condition:
  and:
    - { field: work_order.order_type, op: "=", value: maintenance }
    - { field: work_order.operation_count, op: ">=", value: "@cp:asset.release.min_operations" }
    - { field: equipment.lifecycle_status, op: "not_in", value: [RETIRED, SCRAPPED] }
    - { field: work_order.permit_ready, op: "=", value: true }
actions:
  - { type: block, code: WO_RELEASE_NO_PERMIT, message: "许可未齐备，禁止释放" }
```

```yaml
rule_code: AST-CASE-CLOSE-001
scenario: state_transition
rule_type: state_guard
priority: 100
condition:
  and:
    - { field: case.case_type_code, op: "in", value: [MAINT_FAILURE, MAINT_NOTIFICATION] }
    - { field: case.open_work_order_count, op: "=", value: 0 }
    - { field: case.close_evidence_count, op: ">=", value: "@cp:asset.case.close_evidence_min" }
actions:
  - { type: block, code: CASE_CLOSE_OPEN_ORDER, message: "存在未完成工单" }
  - { type: hold, code: CASE_CLOSE_EVIDENCE, message: "缺少关闭证据" }
```

> `@cp:` 前缀表示取 `control_parameter` 值；规则里不写死阈值。

---

## 3. 进规则模型（P1 两条）

| # | 规则 | 场景 | 条件 | 动作 | 说明 |
|---|---|---|---|---|---|
| G7 | 测量超限升级/静默 | `ops_alert`（横向扩展已规划） | 测点值超限 + 持续时长；设备 criticality；是否维护窗口 | notify / route / hold | 阈值本身在测点，规则只决定"超限后通知谁、是否升级、是否静默" |
| G8 | 工单派工路由 | `notification` 或新增 route 子场景 | 技能、区域、resource_group、班次、负载 | route / notify | P0 先手工派工 + `resource_assignment`，P1 再规则化 |

**不建议 P0 做 G7/G8 的理由**：P0 没有告警采集与技能矩阵主数据，规则会缺 L0 事实；先用手工/静态配置，等数据齐了再上规则。

---

## 4. 不进规则模型

| 对象/逻辑 | 原因（缺哪条判据） | 正确载体 |
|---|---|---|
| PM 周期、提前期、季节窗口、extend、bypass | 无"条件→动作"，是每个计划行自己的属性 | `maintenance_item` 字段 |
| 故障/原因/措施码 4 级树 | 静态分类，不随条件变化 | `enum_type/enum_value` |
| 保修是否覆盖 | 确定公式（时间/计量先到），输入是设备与保修数据 | 领域服务 + `warranty_coverage`（P1） |
| 安装唯一、使用期不重叠、跨法人禁止 | 数据完整性契约，配置化会破坏一致性 | 数据库唯一约束 + 服务守卫 |
| 位置层级深度、能否挂序列 | 主数据结构 | `location.object_level/serials_allowed` |
| 预测自动生成、forecast→WO、巡检→WO | 机制/调度，不是判定 | 定时任务 + 幂等键 |
| 成本分摊 | 财务分配算法，已有专用对象 | `allocation_rule`（P1） |
| 编号规则 | 模板配置 | `number_sequence` |
| case_type 的来源/动作/时限/关闭要求 | 静态配置，无嵌套条件分支 | `case_types` 表 |
| 重试、幂等、outbox、时区 | 机制 | 服务/传输层 |

> 特别说明：**case_type 不进规则模型**。它是"每种 case 的静态契约"（来源对象白名单、允许动作、时限、关闭要求），没有条件分支；若强行做成规则，会把配置表变成第二套规则引擎。

---

## 5. 参数化边界（control_parameter）

| 参数 key | 默认 | 维度 | 用途 |
|---|---|---|---|
| `asset.release.min_operations` | 1 | org / site | G1 最少工序数 |
| `asset.release.allow_without_permit` | false | org / site | G1 无许可放行开关 |
| `asset.issue.over_issue_tolerance_pct` | 0 | org | G6 超领容差 |
| `asset.forecast.window_days` | 7 | org | 预测生成窗口 |
| `asset.forecast.batch_size` | 200 | 全局 | 预测批处理大小 |
| `asset.alert.silence_minutes` | 0 | site / equipment_class | G7 告警静默 |
| `asset.case.close_evidence_min` | 1 | org / case_type | G3 关闭证据数 |

**分工**：规则模型管「什么条件、做什么动作、为什么」；`control_parameter` 管「阈值是多少」；`case_type` 管「这类 case 的静态契约」。

---

## 6. 执行点与顺序

| 时机 | 规则 | 失败处理 |
|---|---|---|
| 状态迁移前 | G1/G2/G3/G4 | `block` 阻断并返回 findings；`hold` 生成 `holds` 记录；`warn_ack` 需确认后继续 |
| 字段默认/新建 | G5 | 只填空值；已有值不覆盖；explain 记录来源规则 |
| 审批入口 | G6 | 满足条件生成审批任务；不满足直接通过 |
| 事件之后 | G7/G8（P1） | 通知失败只重试，不回滚主事务 |

**顺序**：`default`（G5）→ `state_guard`（G1–G4）→ `approval`（G6）→ `notification`（G7/G8）。状态守卫失败不再进入审批。

---

## 7. 治理与 explain

- **作用域**：`org` / `site` / `equipment_class`；同条件多规则按 `priority` 升序、`hit_policy=first`。
- **版本与生效期**：规则有 `effective_from/to`；变更走新版本，不改历史。
- **explain**：每条命中项输出 `field / op / expected / actual / passed / rule_code`；前端在拦截提示里展示"哪条规则、哪个字段、差多少"。
- **试算**：规则中心支持用历史工单/case 事件回放（P1 replay）。

---

## 8. 验收（P0）

1. 无许可且 `allow_without_permit=false` 时释放被 block，提示含规则码与缺失项。
2. 工序数为 0 时释放被 block；调到 1 后通过。
3. 未确认 count point 时技术完成被 block；勾选"强制完成"（权限 + 原因）后通过。
4. 存在 open 工单时 case 关闭被 block；工单 Resolved 后通过。
5. 有 active 安装时设备退役被 block，列出安装位置与时间。
6. 报修 severity 按设备 criticality 默认，且 explain 显示来源规则。
7. 超领 10% 触发审批；容差调到 20% 后不触发。
8. 所有规则命中写入 trace，可在规则中心按单据回看。

---

## 9. 接线到 P0 切片

| 切片 | 规则 |
|---|---|
| P0-2 设备/安装 | G4 退役门禁 |
| P0-5 工单执行 | G1 释放、G2 技术完成、G6 超领审批 |
| P0-6 Case 集成 | G3 关闭门禁、G5 严重度默认 |
| P1 | G7 告警、G8 派工 |

---

## 10. 待决

| # | 问题 | 建议 |
|---|---|---|
| Q20 | G1 是否允许"无许可开工"按工单类型区分 | 用条件里的 `order_type`，不加新场景 |
| Q21 | G3 的豁免是 case_type 开关还是规则 | 静态开关放 `case_type`，动态条件放规则，两者不混 |
| Q22 | G6 是否复用采购/费用的审批链 | 复用 `approval` 场景，审批链按金额段配置 |
| Q23 | G7 是否 P0 就用 `ops_alert` | 否，P1；P0 用测点上下限 + notification 规则 |
