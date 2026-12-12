# Workday Benefits 深研：Benefit Group 为中心、事件驱动与费用三件套

> 研究对象：Workday HCM 的 **Benefits**——计划与覆盖类型、Benefit Group、资格规则、生活事件与开放参保、费率与保险成本、选举与覆盖、与 Payroll 的扣款/收入映射、Spending Accounts / HSA / FSA 与 Benefit Credits、多任职处理。
> 资料基准：doc.workday.com 官方管理员指南与官方课程手册（*Benefits for Administrators*），以及 Oracle / SAP 官方对照文档。
> 说明：区分「官方文档事实」与「分析建议」；官方未覆盖的标 **未证实**，汇总见 §13。
> 配套：[Oracle Fusion Benefits 深研](research-fusion-benefits-2026-12-12.md)、[SAP 福利深研](research-sap-benefits-2026-12-12.md)。本文 §10 给出三家对照与 **B5 定案建议**（三份研究的合并结论）。

---

## 0. 结论先行

1. **Workday 的一等公民是 Benefit Group，不是 Program**：组决定"谁能参哪些计划、用哪套费率、等多久（waiting period）、拿多少弹性积分"，计划必须挂在至少一个组下。**它的层级比 Oracle 浅，但比 SAP 更"运营化"**。
2. **一个员工只能属于一个 Benefit Group（组资格互斥）**，组内再用 plan 级资格收窄；这解决了 Oracle"多 profile 判定顺序"的歧义问题，但代价是无法给同一人叠加多套福利口径。
3. **每个对象只有一条资格规则**（And/Or/括号 + 字段 + 运算符），可挂 group、plan、ACA 测量期与 passive event。**一条规则 + 组合表达式**，而不是多条 profile 叠加。
4. **参与人资格与家属资格分开配置**，与 Oracle 一致；资格既可随业务流程事件即时评估，也可"持久化"为每日批算。
5. **事件三分类：Open Enrollment / Benefit Event / Passive Event**，事件带 `Days to Enroll`（超期可禁止上报）、`Event Category` 映射、`Restricted by Reason`（仅在该原因下触发资格检查）。
6. **可变更集合由 Enrollment Event Rules 控制，默认是"可选任意计划"**——宽松默认是实施陷阱，本平台应改为**显式白名单**。
7. **费用三件套：费率（rate）× 保障级别（coverage level）× 成本（cost）**；费率支持固定额、薪资百分比、百分比+固定额、自定义，且带年龄/薪资/司龄/吸烟分档、min/max 与 Final Rounding Rule。
8. **保额有年龄下调（Age From/To × 百分比）与 Maximum Amount/Levels Allowed**；waiting period 支持天/周/月/年；**部分期折算由 Payroll subperiod 对 pay component 完成**（福利侧不重复折算）。
9. **扣款侧最完备**：Earnings / Deductions 分别映射、税前/税后与"非税雇主成本"分开、扣款优先级 + 净薪下限 + arrears 追缴上限，外部薪资用 External Payroll Deductions / Cloud Connect。
10. **弹性福利用 Benefit Credits/Offsets 实现**（按 coverage type 的 eligible/elected/waived 给额并抵扣），**没有 "Benefit Points" 对象**；HSA/FSA 是独立 plan type，HSA 需先绑 HDHP。
11. **多任职不是禁区**：资格可取自 primary job 或 1 个以上 additional jobs，薪资来源可选 Combine All Jobs / Combine Benefit Jobs，另有 `Change Benefit Jobs` 业务流程——但"组互斥"意味着不会给同一人形成多套参保。
12. **对 B5 的定案**（§10.4）：采用 **Workday 的"组"心智 + Oracle 的三层计划 + SAP 的额度模型**；资格为"单规则组 + 条件行 + any/all"，费率为"计算方法 + 分档 + 取整 + 上下限"，部分期折算交给薪资侧，弹性额度 P1，arrears/EOI 走 P2。

---

## 1. 对象模型

```text
Benefit Group（一等公民：人群 × 福利口径）
   ├── Worker Plan Eligibility（组内收窄：哪些人可参哪些计划）
   ├── Waiting Period（天/周/月/年 + 计算顺序）
   ├── Benefit Credits / Offsets（弹性积分与抵扣）
   └── Benefit Plan（必须属于 ≥1 个 group）
          ├── Coverage Type（计划分类；被多计划复用；决定是否必选与成本展示）
          └── Insurance Coverage / Coverage Level（保障定义：Employee Only / +Spouse / Family）
                 └── Coverage Target（旧称 Coverage Level：覆盖目标）
```

| 对象 | 作用 | 事实要点 |
|---|---|---|
| Benefit Group | 人群与福利口径的载体 | 组资格互斥，每人仅一组；组内含 waiting period、credits、可用计划集 |
| Benefit Plan | 可选计划 | 必填 Participating Benefit Group（可多个），组内再用 Worker Plan Eligibility 收窄 |
| Coverage Type | 分类维度 | 一个类型被多计划复用；决定是否必选、成本如何展示 |
| Coverage Level / Insurance Coverage | 保障层级与定义 | 覆盖对象组合；与费率相乘得成本 |
| Rate | 费率 | 固定额 / 薪资百分比 / 百分比+固定额 / 自定义；分档 + min/max + rounding |
| Benefit Credits / Offsets | 弹性积分 | 按 coverage type 的 eligible/elected/waived 给额并抵扣 |

**与 Oracle 的关键差异**：Oracle 用 Program 打包"能选哪些计划"，Workday 用 Group 打包"能选哪些计划 + 等多久 + 费率口径 + 弹性积分"。**Group 承载了更多运营语义**。

---

## 2. 资格规则

**事实**：

- 规则是条件表达式：And / Or / 括号 + 源字段 + 运算符（可含派生字段）。
- 可挂在 group、plan、ACA 测量期、passive event 上；**每个对象仅 1 条规则**。
- 组资格互斥：每人只能属于一个 group。
- 参与人资格与家属资格**分开配置**。
- 评估方式：随业务流程事件即时评估，也可"持久化"为每日批算（适用大组织）。
- 未证实：是否存在专门 eligibility override 任务（推断通过改规则或数据加载实现）。

**分析建议**：

1. **单规则 + 组合表达式**比"多 profile 叠加"更可解释（无判定顺序歧义），但需要规则编辑器/可视化条件行——正与本平台"受控声明式配置"路线吻合。
2. **组互斥**值得抄：本平台 `benefit_enrollment` 以 `benefit_group_id` 固定人群口径，避免同一人出现两套费率。
3. **persist（每日批算）** 是规模化必需：资格结果可落"每日快照"，自助端读快照而不是实时算。本平台 P0 可先实时算（人数小），P1 加批处理。

---

## 3. 生活事件与开放参保

| 机制 | 事实 | 实施要点 |
|---|---|---|
| 事件分类 | Open Enrollment / Benefit Event / Passive Event；Event 字段映射 Event Category | 三类事件共用一张事件表 + 类别码 |
| 时效 | `Days to Enroll` 定义窗口，可禁止超期上报 | 超期一律拒绝，特批走管理员留痕 |
| 资格检查范围 | `Restricted by Reason`：资格检查仅在该原因下触发 | 避免"结婚事件却触发入职资格校验" |
| 可变更集合 | Enrollment Event Rules 的 Coverage Rules + Allowed Benefit Plan Changes；**默认 Can Select Any Plan** | 必须显式白名单，禁止默认全放开 |
| 开放参保流程 | OE：initiate → close → finalize，依 plan year definition 带入计划 | 与"新员工窗口"分开建模 |

**分析建议**：`Restricted by Reason` 与"显式白名单"这两条直接进 B5 设计——它们是"事件驱动参保"最容易出错的两个点。

---

## 4. 费率与保险成本

| 能力 | Workday 事实 | 本平台映射 |
|---|---|---|
| 计算方法 | 固定额 / 薪资百分比 / 百分比 + 固定额 / 自定义 | `calc_method` 枚举含 `COMPOSITE` |
| 分档 | 年龄 / 薪资 / 司龄 / 吸烟 | 复用 `rate_record`（keys + scale + hit_policy） |
| 上下限 | 费率 min/max；保额 Maximum Amount / Levels Allowed | `min_amount` / `max_amount` / `max_levels` |
| 取整 | Final Rounding Rule | `rounding_mode` + `rounding_unit` |
| 年龄下调 | Age From/To × 百分比下调保额 | 保额规则里的 `age_factor` 分档 |
| 保险成本 | 成本 = 保障级别 × 费率；保障可为金额/倍数/薪资百分比 | `coverage_rule` 三种基数 |
| 等待期 | 天/周/月/年 + 计算顺序（如"入职后首个薪资期开始"） | `waiting_period_unit` + `start_rule` |
| 部分期折算 | 由 Payroll subperiod 对 pay component 折算 | **不在福利侧折算**，交给 B1 期间/批次 |

**关键判断**：Workday 把"部分月折算"放在 Payroll 侧（subperiod），而不是福利侧。本平台应明确同一条边界——**福利只出应缴金额，折算由薪资期间规则处理**，否则两次折算必然对不上。

---

## 5. 参保、覆盖与 EOI

- **选举只有两态：Elect / Waive**；`Auto Enroll` 计划固定为 Elect 且**只读**（员工不能改选）。
- **Waive 有日期规则**可配（何时可放弃、放弃后何时可再参）。
- **EOI（Evidence of Insurability）**：可外链提交，批准/拒绝决定最终覆盖额；可设 **Pending EOI 期间默认覆盖**。
- 未证实：是否存在独立 "Late Enrollment" 对象（推断由事件规则 + 时效实现）。

**分析建议**：

1. `WAIVED` 作为一等状态（与 SAP opt-out 呼应）——B5 已采纳。
2. **默认参保记录只读**：系统创建的默认参保，员工只能在窗口内"改选/放弃"，不能直改字段。
3. **EOI 只留字段位**（`eoi_required` / `eoi_status` / `eoi_deadline`），P2 再做外链与审批。

---

## 6. 与 Payroll 的集成

| 能力 | Workday 事实 | 本平台（B1 接口） |
|---|---|---|
| 映射 | 计划上分别映射 **Earnings**（应税雇主成本 / 推算收入）与 **Deductions**（税前/税后员工成本、非税雇主成本） | `payroll_items.category` = EARNING / DEDUCTION / EMPLOYER_COST + **`is_pre_tax`** |
| 扣款治理 | 扣款优先级、净薪下限、arrears 跟踪与追缴上限 | P0 不做 arrears，但缴费行留"应缴 vs 实缴"差额位 |
| 外部薪资 | External Payroll Deductions 选扣款代码；Cloud Connect for Third-Party Payroll（双向 Connector） | `payroll_export_profiles` 同构思路，P2 |
| 错误处理 | "Earning or Deduction Missing from Pay Results" 排查 + payroll audit exceptions | B1 的 `PAYROLL_ITEM_UNMAPPED` 告警同类 |

**结论**：三家的缴费出口本质相同（福利算金额 → 薪资组件 → 计税发放）。本平台不需要新对象，只需补齐 `is_pre_tax` 与 `source_type=BENEFIT`。

---

## 7. Spending Accounts / HSA / FSA 与弹性福利

**事实**：

- Spending Account、HSA 是**独立 plan type**；HSA 必须先绑 HDHP 计划（依赖关系）。
- HSA/FSA 扣款按**剩余薪资期数**计算，可设末期 true-up 阈值。
- 弹性福利用 **Benefit Credits / Offsets**：按 coverage type 的 eligible / elected / waived 给额并抵扣。
- 推断：Workday 没有 "Benefit Points" 对象。

**分析建议**：

- "按剩余薪资期数分摊 + 末期 true-up" 是中国补充医疗/体检额度也必须处理的场景 → 额度对象需 `period_allocation` 与 `true_up` 两种模式（P1）。
- 弹性积分在本平台就是 `benefit_allowance` 的一种 `credit` 类型，P1 落地，不做商城。

---

## 8. 多任职

**事实**：

- 资格可取自 primary job 或 1 个以上 additional jobs；薪资来源可选 **Combine All Jobs / Combine Benefit Jobs**。
- `Change Benefit Jobs` 是独立业务流程；Add/End Additional Job 可挂资格检查。
- 推断：组互斥 ⇒ 同一人多任职不会形成多套参保。

**分析建议**：本平台 P0 保持"一人一任职一参保"，但**资格口径枚举**里预留 `salary_basis`（PRIMARY / COMBINED），避免以后只能改表。

---

## 9. 中国本地化

| 项 | 状态 |
|---|---|
| 社保公积金 | 属本地 Payroll / 合作伙伴承载，福利侧不建模（**推断**，官方未取到Workday 中国社保条目） |
| 补充医疗 / 体检 | 走普通 plan + coverage + rate，可配报销额度 |
| 税优健康险 / 税延养老 | 需税前标记 + 政策上限，计税在外部引擎 |

---

## 10. 三家对照与 B5 定案

### 10.1 对象与层级

| 维度 | Oracle Fusion | SAP（新版） | Workday |
|---|---|---|---|
| 一级心智 | Program | 福利类型 | **Benefit Group** |
| 层级深度 | 深（Program > Plan Type > Plan > Option） | 浅（类型 → 计划） | 中（Group > Plan > Coverage Type/Level） |
| 选项复用 | 支持 | 未证实 | Coverage Type 可复用 |
| 计划脱离上级 | 支持（Plan Not In Program） | 未证实 | 推断不支持（必属 ≥1 group） |

### 10.2 机制对比

| 维度 | Oracle | SAP | Workday |
|---|---|---|---|
| 资格表达 | 多 profile + 派生因子 + UDC | 业务规则 | **单规则 + And/Or 表达式** |
| 资格粒度 | 可挂多层多条 | 规则可输出额度 | 每对象 1 条；group 互斥 |
| 家属资格 | 独立 profile | 未证实 | 独立配置 |
| 事件 | 三类 + timeliness | 独立事件对象 + 批处理 | 三类 + Days to Enroll + Restricted by Reason |
| 可变更集合 | 计划/选项级配置 | 未证实 | Event Rules，**默认全放开**（陷阱） |
| 费率 | rate + coverage 双配置 | 福利薪资 → 规则 → 额度 | **rate × coverage level = cost** + 分档/取整/上下限 |
| 部分期折算 | 费率与保额各自 proration | 未证实 | **Payroll subperiod 统一折算** |
| 弹性福利 | FSA/HSA 计算器（美国向） | Allowance/Reimbursement 额度 | **Benefit Credits/Offsets** |
| 缴费出口 | Deduction Element（就业级） | pay component / wage type | Earnings + Deductions 映射 + arrears 治理 |
| 多任职 | 管理员专属 | 未证实 | 支持 Combine jobs + 专门 BP |

### 10.3 三家共同点（可视为行业铁律）

1. **福利不算税**：只给金额与税前/税后标记。
2. **参保是事实、费率是规则**：参保生效即冻结。
3. **事件 + 窗口**双机制，超期锁定。
4. **资格读时判、结果可解释**。
5. **缴费单一出口到薪资**。
6. **家属资格独立于参与人资格**。

### 10.4 B5 定案建议（合并三份研究）

**对象（P0 八类 + P1 三类）**

```text
P0: benefit_group（人群口径：资格/等待期/可用计划/费率口径）
    benefit_program（可选，按法人打包）
    benefit_plan（benefit_type 码表；plan_not_in_program 标志）
    benefit_option（覆盖层级；plan × option 关联表，支持复用）
    benefit_eligibility_profile + criterion（单规则组 + 条件行 + any/all）
    benefit_rate（calc_method 含 COMPOSITE；分档复用 rate_record）
    benefit_coverage_rule（基数/倍数/年龄因子/min-max/取整）
    benefit_enrollment + benefit_enrollment_dependent + benefit_contribution
    benefit_enrollment_window（NEW_HIRE / OPEN / EVENT）

P1: benefit_life_event（三类 + 时效 + 显式白名单 + restricted_by_reason）
    benefit_allowance（额度/报销/credits；period_allocation + true_up）
    benefit_waiting_period（或并入 group 字段）
```

**关键设计决定**

| # | 决定 | 依据 |
|---|---|---|
| D1 | 资格 = 单规则组（1..n 条件行 + any/all），不做多 profile 叠加 | Workday 可解释性；本平台不做规则引擎 |
| D2 | 组互斥（一人一组），组内 plan 级资格收窄 | Workday；避免一人在多套费率下重复参保 |
| D3 | 部分期折算归属薪资侧（B1 期间/批次），福利侧只出应缴金额 | Workday subperiod；避免双边折算 |
| D4 | 费率支持 COMPOSITE（百分比 + 固定额）与分档、min/max、Final Rounding | Workday 费用三件套 |
| D5 | 事件可变更集合**显式白名单**，缺省不允许任意计划 | Workday 默认全放开 = 陷阱 |
| D6 | `WAIVED` / `AUTO_ENROLLED`（只读）为一等状态 | Workday Auto Enroll 只读 + SAP opt-out |
| D7 | `benefit_pay_basis` 显式声明薪资口径（含 COMBINED 预留） | SAP 福利薪资；Workday Combine jobs |
| D8 | arrears/EOI/外部薪资对接放 P2，但字段位在 P0 预留 | Workday/三家共性 |

**P0 边界不变**：不做生活事件批量、不做报表引擎、不做规则表达式编辑器、不做商城积分。

---

## 11. 平台现状与缺口（相对 Workday）

| Workday 能力 | 本平台现状 | 处置 |
|---|---|---|
| Benefit Group | 无 | P0 建 `benefit_group` |
| Plan / Coverage Type / Coverage Level | 无 | P0 `benefit_plan` / `benefit_option` |
| 资格单规则 + 表达式 | 无条件规则引擎 | P0 条件行 + any/all（受控） |
| 等待期 | 无 | P0 group 字段（unit + start_rule） |
| 费率分档与 COMPOSITE | `rate_record` 可分档，无组合计算 | P0 扩 `calc_method` |
| 保额年龄因子/上下限/取整 | 无 | P0 `benefit_coverage_rule` |
| 事件规则白名单 | 无 | P1 |
| Auto Enroll / Waive | 无 | P0 状态 + 只读默认参保 |
| EOI | 无 | 字段位（P0）/流程（P2） |
| 扣款优先级/净薪下限/arrears | 无 | P2（P0 留差额字段） |
| 弹性积分 credits | 无 | P1 `benefit_allowance` |
| 多任职 Combine jobs | 无（P0 单人单任职） | P2 + `salary_basis` 预留 |

---

## 12. 实施陷阱

1. **组口径混用**：同一人因数据变更落进两个组，费率与积分双算。
2. **资格规则允许多条叠加**：判定顺序不同结果不同，工单无法复现。
3. **事件默认"可选任意计划"**：一次结婚事件可以改全部计划，审计无法解释。
4. **福利侧与薪资侧都做折算**：两边各折一次，金额差一天都对不上。
5. **Auto Enroll 记录可编辑**：默认参保被手工改动后，与"是否放弃"的语义混乱。
6. **费率与保额混成一个字段**：成本 = 费率 × 保障级别，混存后年龄下调无法表达。
7. **取整规则散落各处**：保费、保额、雇主成本各按不同精度取整。
8. **arrears 不追**：停薪期保费直接丢失（P0 至少要能记录差额）。
9. **多任职直接放开自助**：三家都不约而同设限，本平台也应设限。
10. **把弹性积分当商城**：积分定价、商品、发货是另一条产品线。

---

## 13. 未证实项与资料缺口

| # | 事项 | 状态 |
|---|---|---|
| 1 | 是否存在 eligibility override 独立任务 | **未证实** |
| 2 | 是否存在独立 "Late Enrollment" 对象 | **未证实**（推断由事件规则 + 时效实现） |
| 3 | plan 是否必须属于至少一个 group（"不属组"场景） | 推断为"必须"，需核实 |
| 4 | 多任职下组互斥的具体判定口径（primary vs additional） | 部分事实，边界**待核实** |
| 5 | 中国社保在 Workday 的承载方（合作方/本地 Payroll） | **未证实** |
| 6 | HSA/FSA 末期 true-up 的具体阈值配置项 | **待核实** |
| 7 | Workday 是否支持"福利积分"（非 credits） | 推断不支持 |
| 8 | 事件规则白名单粒度（coverage type 级 or plan 级） | **待核实** |

---

## 14. 参考来源

1. Workday Admin Guide — *Create Benefit Groups*：<https://doc.workday.com/admin-guide/en-us/human-capital-management/benefits/set-up-benefits/dan1370797048544.html>
2. Workday Admin Guide — *Create Benefit Eligibility Rules*：<https://doc.workday.com/admin-guide/en-us/human-capital-management/benefits/set-up-benefits/dan1370797047834.html>
3. Workday Admin Guide — *Create Enrollment Event Rules*：<https://doc.workday.com/admin-guide/en-us/human-capital-management/benefits/enrollment-events-and-rules/dan1370797380474.html>
4. Workday 课程手册 *Benefits for Administrators* — Event Setup / Benefit Plans / Open Enrollment：<https://doc.workday.com/workday-education/en-us/course-manuals/benefits-for-administrators/>
5. Workday Admin Guide — *Create Health Care Rates*：<https://doc.workday.com/admin-guide/en-us/human-capital-management/benefits/costs-and-rates/san1384219214176.html>
6. Workday Admin Guide — *Create Insurance Plans*：<https://doc.workday.com/admin-guide/en-us/human-capital-management/benefits/set-up-employee-benefit-plans/dan1370796530571.html>
7. Workday Admin Guide — *Define Deduction Priorities and Arrears Handling*：<https://doc.workday.com/admin-guide/en-us/payroll/net-pay-validation-and-arrears/dan1370796876134.html>
8. Oracle Fusion Cloud HCM — *Objects to Configure Before Creating a Benefits Hierarchy*：<http://docs.oracle.com/en/cloud/saas/human-resources/faibf/objects-to-configure-before-creating-a-benefits-hierarchy.html>
9. SAP SuccessFactors Employee Central 官方特性页：<https://www.sap.cn/products/hcm/employee-central-hris/features.html>
10. 本仓库：[Oracle Fusion Benefits 深研](research-fusion-benefits-2026-12-12.md)、[SAP 福利深研](research-sap-benefits-2026-12-12.md)、[Fusion vs Workday HCM](research-oracle-fusion-vs-workday-hcm-2026-12-05.md)、[HCM Roadmap](roadmap-hcm-2026-12-10.md)。