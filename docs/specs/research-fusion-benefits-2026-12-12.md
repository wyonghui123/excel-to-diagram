# Oracle Fusion Benefits 深研：对象模型、参保机制与 B5 边界建议

> 研究对象：Oracle Fusion Cloud HCM 的 **Benefits（福利）** 产品族——计划配置（Program / Plan Type / Plan / Option）、资格（Eligibility Profile）、生活事件（Life Events）、费率与保额计算、参保（Enrollment）、与 Payroll 的缴费传递、以及 Benefits Billing（含 COBRA 人群）。
> 资料基准：Oracle Fusion Cloud HCM 官方实施指南与产品数据手册（25B/26B/26C），Oracle Help Center；辅以本仓库既有的 HCM 研究（[Fusion 劳动力管理](research-fusion-workforce-management-2026-12-05.md)、[Fusion 考勤深研](research-fusion-attendance-2026-12-10.md)、[Fusion vs Workday HCM](research-oracle-fusion-vs-workday-hcm-2026-12-05.md)）。
> 说明：本文明确区分「官方文档事实」「官方产品表述」与「分析建议」。无法从公开文档确认的内容标 **待核实**，统一在 §11 汇总。
> 定位：本文只做研究与边界建议，不含实现。B5 落码规格另行编写（参照 [spec-hcm-payroll-b1-2026-12-12.md](spec-hcm-payroll-b1-2026-12-12.md) 的写法）。
> 上游依赖：Roadmap Phase B5「福利：福利计划、参保、员工缴费 → 依赖 B1（薪资关系）」，见 [roadmap-hcm-2026-12-10.md](roadmap-hcm-2026-12-10.md) §5.2。

---

## 0. 结论先行

1. **Fusion Benefits 的核心不是"福利目录"，而是"资格 + 事件 + 窗口 + 费率"四件套**：计划层级只是目录，真正决定谁在什么时候能选什么、要交多少钱的，是 eligibility profile、life event、enrollment window 与 rate/coverage calculation。
2. **层级是 Program > Plan Type > Plan > Option，Option 是最低可选项且可跨 Plan 复用**；Plan 也可以"不属于任何 Program"（Plan Not In Program），用于独立参保或历史数据承接。**不要把它设计成严格树**。
3. **资格是"人 × 任职 × 家属"三层判定**：参与人资格（participant eligibility）与家属资格（dependent eligibility）是两份独立 profile；派生因子（年龄、服务年限、薪酬、工时）在读时计算，不落库。
4. **生活事件分 Explicit / Temporal / Scheduled（开放参保）三类**（另有不受限场景），每个事件带"通知时效"与"选择窗口"；超窗即锁定，只能走管理员特批或下一窗口。
5. **费率与保额是两套计算**：费率（rate）回答"每单位保额多少钱"，保额（coverage）回答"这个人保多少"。计算方法都支持 flat / multiple of compensation / multiple of coverage / multiple of parent / formula / 手工录入，并配 rounding、上下限、部分月折算。
6. **可变费率（variable rate）用 profile + treatment rule 表达**：同一计划下按年龄/吸烟/地区分档，处理规则支持 multiply / add / subtract / replace；这比"给每个档位建一个 plan"可维护得多。
7. **参保结果通过 Deduction Element 在 Payroll Relationship（就业）层级传给薪资**：员工缴费、雇主成本、flex credit 都由福利侧算出金额，薪资侧只负责计税与发放；`Benefits Person Element Entry Report` 用来查两侧不一致。
8. **多任职是硬边界**：默认每人只有一个 benefits relationship；多任职者只能由管理员参保，"multiple assignment processing" 限制明确。
9. **对中国场景要有取舍**：社保公积金属于 Payroll for China 的计算范畴（B1 已按"只声明不计算"处理），B5 真正该做的是**商业福利 + 补充医疗 + 弹性福利/税优**这条线，且必须把"税前/税后"区分补齐（当前 `payroll_items` 缺该字段）。
10. **对本平台的建议**：B5 P0 只做 `benefit_program / benefit_plan / benefit_option / benefit_eligibility_profile / benefit_rate / benefit_enrollment(+家属) / benefit_enrollment_window` 七类对象，费率复用 `rate_type` / `rate_record`，缴费写入 `attendance_payroll_input_lines`（`source_type=BENEFIT`）后交给 B1 导出；生活事件、保额上下限、欠缴、billing/COBRA 放 P1/P2。

---

## 1. 产品边界与数据流

### 1.1 Benefits 在 HCM 中的位置

| 相邻能力 | 归属 | 与福利的关系 |
|---|---|---|
| Core HR / 任职 | Core HR | 资格判定的输入（employment status / job / grade / location / 服务年限） |
| Compensation | Compensation | 福利是总薪酬的一部分；薪酬调整不改变福利结构，但影响"按薪酬倍数"的费率与保额 |
| Payroll | Payroll | 福利的**唯一资金出口**：员工缴费、雇主成本、弹性积分通过 element 进入薪资 |
| Absence | Absence | 无薪假/减班是 Benefits Billing 的触发人群；假期本身不改福利费率 |
| Person / 家属 | Core HR | `dependents` 是家属参保的主体来源 |
| 财务 / 总账 | Financials | 雇主成本与 billing 应收走财务，不在福利侧记账 |

### 1.2 端到端数据流

```text
计划配置（Program → Plan Type → Plan → Option）
   + 资格（participant / dependent eligibility profile）
   + 费率（rate）与保额（coverage）规则
        ↓
参保窗口（新员工窗口 / 开放参保 Scheduled life event）
        ↓
员工自助或管理员代录（Enrollment：选 option + 覆盖层级 + 家属）
        ↓
生活事件（结婚/生育/离职/年龄达标…）→ 允许的变更集合 → 事件驱动的重新参保
        ↓
参保结果（Enrollment + Coverage + 缴费金额 + 雇主成本 + flex credit）
        ↓
Deduction Element（Payroll Relationship 层级）→ Payroll → 工资单/个税/社保
        ↓
对账（Benefits Person Element Entry Report）/ 欠缴（arrears）/ Billing（无薪假、COBRA）
```

关键点：**福利侧只算"该收多少、该保多少"，不算税、不算社保基数**。这条边界与 B1 的「薪资只做输入与导出，不自研计税引擎」完全一致。

### 1.3 与 B1 的接口位置

| B1 已有 | B5 用法 |
|---|---|
| `employee_payroll_profiles`（薪资关系：pay_frequency / currency / base_amount / social_insurance_city） | 参保绑定薪资关系；按薪酬倍数的费率取 `base_amount` |
| `payroll_items`（外码 + 分类 + calc_type + is_taxable / is_si_base） | 福利缴费落成 DEDUCTION / EMPLOYER_COST 工资项 |
| `attendance_payroll_input(_lines)`（批次 + 行，version/status/exported_at 同事务） | 缴费写入行，`source_type=BENEFIT` |
| `payroll_periods`（OPEN / LOCKED / EXPORTED / CLOSED） | 缴费只允许在 OPEN 期间追加；已导出期间不得回改 |
| `payroll_export_profiles` + 导出服务（`LINE_DTO_KEYS` 17 键白名单） | **导出契约不改**，福利只贡献明细行 |

---

## 2. 对象模型

### 2.1 计划层级

```text
Benefit Program（按法人/员工群体组织的福利包）
   └── Plan Type（Medical / Dental / Life / Disability / Savings …，分类维度）
          └── Plan（具体计划，如"2026 年补充医疗 A 款"）
                 └── Option（最低可选项，如"员工 + 配偶 + 子女"覆盖层级）

Plan 也可以不属于 Program（Plan Not In Program）——独立参保/历史承接
Option 可被多个 Plan 复用（同一覆盖层级在不同计划间共享定义）
```

| 层 | 作用 | 典型属性 |
|---|---|---|
| Program | 把"一个人群能选哪些计划"打包 | 适用法人/群体、是否允许跨 program 参保 |
| Plan Type | 分类与报表口径 | 医疗/牙科/寿险/伤残/储蓄等 |
| Plan | 一个可选计划 | 生效期间、是否需员工付费、是否允许家属、provider |
| Option | 覆盖层级/组合 | 覆盖对象（本人/配偶/子女/家庭）、是否可复用、排序 |

**设计提示（分析建议）**：本平台不需要"Plan Type"独立建表，用码表 `benefit_plan_type` 即可；真正需要建表的是 program / plan / option 三层，其中 **option 的复用性要在数据模型上体现**（`benefit_plan_option` 关联表，而不是把 option 冗余进 plan）。

### 2.2 资格对象

| 对象 | 作用 | 关键内容 |
|---|---|---|
| Participant Eligibility Profile | 谁有资格参保 | 任职状态、职位、职级、地点、服务年限、工会、薪酬区间；派生因子（年龄、服务年限、薪酬、工时） |
| Dependent Eligibility Profile | 哪些家属可被覆盖 | 关系码、年龄上限、学生状态、残障状态、是否同住 |
| Benefit Group | 人群分组，决定可用计划与费率结构 | 把" eligibility + rate"打包，按组参保 |
| Eligibility Criteria | profile 内的单条判据 | 字段、运算符、值、是否必需（Any/All 组合） |

**事实**：派生因子（derived factors）在读资格时实时计算，不预先落库；资格判定由批处理（eligibility 评估作业）产出结果，自助端只在窗口内展示"可选项"。

### 2.3 参保对象

| 对象 | 作用 | 关键内容 |
|---|---|---|
| Enrollment | 一个参与人在某计划上的参保记录 | 起止日期、状态、选定 option、覆盖层级 |
| Enrollment（Dependent） | 家属参保行 | 家属 ID、覆盖开始/结束、资格校验结果 |
| Coverage | 保额结果 | 保额金额、计算来源（flat / 倍数 / 手工） |
| Contribution | 缴费明细 | 员工缴费、雇主成本、flex credit、税前/税后、期间 |
| Enrollment Window | 参保窗口 | 新员工窗口、开放参保、事件窗口；开/闭时间与允许动作 |

### 2.4 事件与费率对象

| 对象 | 作用 |
|---|---|
| Life Event | 事件定义（类型、触发条件、通知时效、选择窗口、允许变更的计划集合） |
| Rate | 费率定义（计算方法、单位、金额/公式、有效期、rounding、上下限） |
| Variable Rate Profile | 可变费率分档（每档一个 eligibility profile + 费率/处理规则） |
| Coverage Calculation Rule | 保额计算方法（flat / 倍数 / 手工 / 按父级保额）与取整、上下限 |

**事实**：rate 与 coverage 在 Fusion 里是**分开配置**的（rate 定义"单价"，coverage 定义"保额"），最终缴费 = 费率 × 覆盖单位（或 formula 直接给金额）。把两者合成一个"费率表"会在"按薪酬倍数"场景下算错。

---

## 3. 关键机制

### 3.1 资格判定

- **三段式**：计划级资格（plan 对谁开放）→ 参与人资格（这个人现在能不能参）→ 家属资格（这个家属能不能被覆盖）。
- **判据来源**：任职（employment status / job / grade / location / 服务年限 / 工会 / 薪酬）+ 派生因子（年龄、服务年限、薪酬、工时）。
- **组合语义**：profile 内支持 Any / All 组合；未命中时返回"未命中原因"，用于自助端提示与工单排查。
- **时点语义**：资格按"事件发生日 / 生效日"判定，不按"当前日期"判定——否则补录历史参保会算错。
- **批处理**：资格评估与参保处理是异步作业，自助端看到的是上一次作业结果；**不要**把资格做成前端即时计算。

### 3.2 生活事件与窗口

| 事件类型 | 触发方式 | 典型场景 |
|---|---|---|
| Explicit（显式） | 员工/管理员申报 | 结婚、生育、离婚、家属死亡、换工作地点 |
| Temporal（时间型） | 时间到达自动触发 | 达到年龄上限、服务年限达标、学生身份失效 |
| Scheduled（计划型） | 固定日期批量开启 | 开放参保（Open Enrollment） |
| 不受限（特定场景） | 管理员特批 | 数据修正、合规补录 |

- **事件三要素**：通知时效（多久内必须申报）、选择窗口（申报后多久内可改选）、允许变更集合（可加/可减/可换哪些计划）。
- **超窗处理**：事件失效后不能再自助改选，只能管理员特批（需留痕），或等下一个 scheduled 窗口。
- **开放参保（Scheduled）** 与"新员工窗口"是两套窗口机制，不要合并：前者对存量人群批量开启，后者按入职日期滚动开启。

### 3.3 费率计算

| 计算方法 | 语义 | 风险点 |
|---|---|---|
| Flat Amount | 固定金额/期 | 分档多时配置爆炸 |
| Multiple of Compensation | 薪酬 × 系数 | 薪酬口径（base vs total）必须锁定 |
| Multiple of Coverage | 保额 × 系数 | 依赖 coverage 先算 |
| Multiple of Parent Rate | 父级选项费率 × 系数 | 选项复用时的父子关系要显式 |
| Formula | 公式/表达式 | 可维护性差，需版本化 |
| No Standard Value | 手工录入 | 需权限与审计 |

**配置项事实**：费率支持有效区间、缺省值/增量、部分月折算（proration）、rounding、上下限（high/low limits）；可变费率用 treatment rule（multiply / add / subtract / replace）叠加到基础费率上。

**分析建议**：本平台把"计算方法"落成枚举（`FLAT` / `MULT_COMP` / `MULT_COVERAGE` / `MULT_PARENT` / `MANUAL`），公式类先不做（`FORMULA` 留枚举但 P0 不实现），费率数值与分档复用既有 `rate_record`（keys / scale / hit_policy / priority / valid_from/to），避免另造一套费率表。

### 3.4 保额计算与取整

- 保额基础：固定额 / 薪酬倍数 / 按父级 option / 手工。
- 取整与上下限：按公司政策四舍五入到千元、设定最低/最高保额。
- 部分月折算：月中参保/退出按比例折算（与费率 proration 是两个独立开关）。
- **快照原则**：参保生效时把费率与保额写入参保记录，后续调价不改历史（与 B1 "字典改单位不得回改历史"同一条原则）。

### 3.5 默认参保与豁免

- **默认参保**：未在窗口内选择的人，按默认 option 自动参保（通常配合"默认费率"与"可撤销"）。
- **豁免（waive）**：员工主动放弃某计划，需留痕；豁免者不产生缴费，但仍参与资格判定与合规报表。
- **flex credit**：公司给弹性积分，员工用积分抵扣缴费；积分余额与缴费在同一参保记录上结算。

### 3.6 多任职与 benefits relationship

**事实**：Fusion 默认按"人"建一个 benefits relationship，并经 Payroll Relationship（就业）把缴费要素落到具体任职；多任职者的参保"只能由管理员处理"（multiple assignment processing 限制），自助端会受限。

**分析建议**：本平台 P0 明确"**一人一任职一参保**"，多任职放 P2；模型上仍保留 `employment_id` 外键（不必另建 benefits relationship 表），避免以后返工。

---

## 4. 与 Payroll 的集成

### 4.1 Deduction Element

| 环节 | 事实 |
|---|---|
| 传递层级 | Payroll Relationship（就业）级，不是 person 级 |
| 传递内容 | 员工缴费、雇主成本、flex credit 三类金额 |
| 元素类型 | Deduction Element（扣减类）；雇主成本走对应 element |
| 计税 | 福利侧只标记税前/税后与是否计入社保基数，实际计算在薪资侧 |
| 一致性检查 | `Benefits Person Element Entry Report` 对比福利侧应发与薪资侧 element entry |

### 4.2 对本平台的含义

- B1 的 `payroll_items` 已能表达 `DEDUCTION` / `EMPLOYER_COST` / `is_taxable` / `is_si_base`，**但缺 `is_pre_tax`（税前/税后）**——补充医疗、税优健康险必须区分，这是 B5 的第一优先缺口。
- 缴费写入 `attendance_payroll_input_lines` 时，`source_type` 需扩 `BENEFIT`，`source_id` 指向参保/缴费记录，保证可回溯。
- 期间状态机复用 B1：OPEN 期间可追加，LOCKED/EXPORTED 后只读；跨期补缴走"下一期间 + 追溯标记"，不直接改已导出批次。

---

## 5. Benefits Billing 与特殊人群

| 人群 | 为什么需要 Billing | Fusion 做法 |
|---|---|---|
| 无薪假 / 停薪留职 | 无工资可扣，保费仍需缴纳 | Prepare Benefit Coverage Charge Data → Generate Benefit Coverage Charges |
| 减班 / 部分工时 | 工资不足以覆盖保费 | 同上，差额转为应收 |
| 退休人员 | 不再发薪但保留福利 | 独立 billing 流程 |
| COBRA 人群 | 离职后依法延续保障，个人全额承担 | billing + 独立资格与费率 |

**分析建议**：B5 P0 不做 billing，仅保留"参保记录可标记 `billing_required`"字段位；真正的 billing 应收、账单、核销放 P2（复用平台既有应收/账单能力，避免另建财务子账）。

---

## 6. 中国本地化要点

| 场景 | 归属 | 说明 |
|---|---|---|
| 社保 / 公积金 | Payroll for China（B1 边界） | B1 已按"`is_si_base` 只声明不计算"处理；B5 **不重复计算** |
| 补充医疗 / 商业保险 | B5 核心场景 | 员工与雇主共同缴费，需区分税前/税后 |
| 税优健康险 / 税延养老 | B5 + Payroll | 税前扣除额度有政策上限，需在缴费记录上打标记，由外部引擎计税 |
| 弹性福利（积分） | B5 P2 | 积分发放、抵扣、过期；与缴费同记录结算 |
| 年节福利 / 实物福利 | B5 P2 | 多与采购/商城集成，不进入薪资 |
| 家属参保 | B5 P0 | 复用 `dependents`（关系码、生日、`is_benefit_eligible`） |

**边界提醒**：中国社保的缴费基数上下限、比例、险种由城市政策决定，已在 B1 的 `social_insurance_city` 与外部引擎边界内；B5 若把社保做成"福利计划"，会与 B1 的导出契约冲突——**不推荐**。

---

## 7. 竞品对照（简述）

| 维度 | Oracle Fusion Benefits | Workday Benefits | SAP SuccessFactors | 国内弹性福利平台 |
|---|---|---|---|---|
| 计划层级 | Program > Plan Type > Plan > Option | Benefit Plan / Plan Year / Coverage Type | Benefit Program > Plan > Option | 商城式（商品/权益包） |
| 资格 | Participant + Dependent 双 profile，派生因子 | Eligibility Rules（条件表达式） | Eligibility 规则 + 事件 | 人群标签 |
| 事件 | Explicit / Temporal / Scheduled | Benefit Event（含开放期） | Life Event / Open Enrollment | 事件 + 人工 |
| 费率 | 六种计算方法 + 可变费率 profile | Rate 表 + 计算规则 | Cost/Contribution 配置 | 商品定价 |
| 缴费出口 | Deduction Element → Payroll | Payroll 集成 | Payroll 集成 | 通常推送财务/薪资接口 |

> 竞品细节仅为轮廓对照，不作为实施依据；本表未逐条核对最新版本文档（**待核实**）。

**分析建议**：本平台不做"福利商城"，做"计划 + 资格 + 事件 + 缴费"四件套；商城/积分是另一条产品线（P2）。

---

## 8. 平台现状盘点

### 8.1 可复用资产

| 已有对象 / 服务 | 复用方式 | 需要补什么 |
|---|---|---|
| `party` / `person_profile` / `employee` | 参保主体 | 无 |
| `employment`（person_id / employee_id / legal_entity_id / employment_type / service_start_date / status） | 资格判定的主数据来源；参保挂 `employment_id` | 无 |
| `dependents`（relationship_code / birth_date / is_benefit_eligible / PII L3 `dependent:decrypt`） | 家属参保主体 | 可加 `student_status` / `disabled_flag`（P1） |
| `employee_payroll_profiles` | 参保绑定薪资关系；按薪酬倍数取 `base_amount`；`social_insurance_city_id` 做地区分档 | 无 |
| `payroll_items` | 缴费落成 DEDUCTION / EMPLOYER_COST | **缺 `is_pre_tax`** |
| `payroll_periods` + `attendance_payroll_input(_lines)` | 缴费写入批次行 | `source_type` 需加 `BENEFIT` |
| `payroll_export_profiles` + 导出服务 | 缴费随薪资导出 | 无（`LINE_DTO_KEYS` 17 键不改） |
| `rate_type` / `rate_record` / `pricing_determination` | 费率分档（keys / scale / hit_policy / priority / valid_from/to） | 无（B5 新增"计算方法"枚举在 plan/rate 上） |
| `social_insurance_city` | 地区分档（`si_base_lower/upper`、`min_wage_amount`） | 无 |
| `absence_request`（`approval:` 接线 + action handler） | 参保申请/审批范式 | 无 |
| 审计（`audit_aspect`）/ 事件总线 / 权限码双段式 | 参保变更留痕与外发 | 无 |

### 8.2 缺口清单

| # | 缺口 | 影响 | 优先级 |
|---|---|---|---|
| G1 | 无任何福利对象（program/plan/option/enrollment） | 核心能力缺失 | P0 |
| G2 | `payroll_items` 缺税前/税后标记 | 补充医疗、税优健康险无法正确计税 | P0 |
| G3 | 输入行 `source_type` 无 `BENEFIT` | 缴费无法按来源追溯 | P0 |
| G4 | 无资格 profile 与派生因子读时计算 | 资格只能硬编码 | P0 |
| G5 | 无参保窗口 / 开放参保 | 只能管理员代录 | P0（窗口）/ P1（开放参保批量） |
| G6 | 无生活事件 | 事件驱动改选缺失 | P1 |
| G7 | 无保额上下限 / 取整 / 部分月折算 | 保额口径不可控 | P1 |
| G8 | 无欠缴（arrears）追踪 | 停薪期保费丢失 | P2 |
| G9 | 无 billing / COBRA | 特殊人群无法收费 | P2 |
| G10 | 无多任职参保 | 多任职者只能人工 | P2 |
| G11 | 无弹性积分 / 商城 | 弹性福利缺失 | P2 |

---

## 9. B5 建议（分析建议）

### 9.1 建议对象模型（P0）

```text
benefit_program（福利包：法人 / 员工群体 / 生效期间）
   └── benefit_plan（计划；plan_type 码表；可 plan_not_in_program）
          └── benefit_plan_option（计划 × 选项关联；option 可跨计划复用）
                 └── benefit_option（覆盖层级：本人 / 配偶 / 子女 / 家庭）

benefit_eligibility_profile（参与人资格）
   └── benefit_eligibility_criterion（字段 / 运算符 / 值 / any-all）

benefit_rate（费率：plan/option × 计算方法 × 有效期 × rounding × 上下限）
   └── rate_record 复用（分档：年龄/地区/薪酬区间）

benefit_coverage_rule（保额计算：flat / 倍数 / 手工 + 取整 + 上下限 + 部分月折算）

benefit_enrollment_window（窗口：NEW_HIRE / OPEN_ENROLLMENT / EVENT）

benefit_enrollment（参保主记录：employee × employment × plan × 期间 × 状态）
   ├── benefit_enrollment_dependent（家属行：dependent_id + 覆盖起止 + 资格结果）
   └── benefit_contribution（缴费明细：员工/雇主/税前税后/期间/金额）
```

### 9.2 状态机（只经 YAML `transitions`）

```text
benefit_enrollment: DRAFT → SUBMITTED → APPROVED → ACTIVE → ENDED
                        ↘ REJECTED        ↘ CANCELLED
（ACTIVE 前允许改选；ACTIVE 后改选必须走事件或 window，不能裸写）
```

`benefit_plan` / `benefit_option` 用 `active_status`（ACTIVE / INACTIVE），不设状态机——与 `payroll_item` 同口径。

### 9.3 与 B1 的联动

1. **参保 → 缴费**：`benefit_contribution` 在 `payroll_period` 为 OPEN 时生成 `attendance_payroll_input_lines` 行（`source_type=BENEFIT`、`source_id=enrollment/contribution id`），复用 B1 批次的 version/status/exported_at 同事务语义。
2. **缴费 → 导出**：导出方案与 `LINE_DTO_KEYS` 17 键**不改**；福利只提供行。外码映射仍走 `payroll_items.code`。
3. **工资项**：福利缴费必须有对应 `payroll_items` 记录（`category=DEDUCTION` / `EMPLOYER_COST`），并补 `is_pre_tax`。
4. **追溯**：已 EXPORTED 期间不得回写；补缴走下一期间 + `source_type=BENEFIT` + 备注引用原期间（B1 追溯口径的同一条原则）。

### 9.4 分阶段范围

| 阶段 | 范围 | 明确不做 |
|---|---|---|
| **B5-P0** | program / plan / option、资格 profile（任职类 + 年龄/服务年限/薪酬派生）、费率（FLAT + MULT_COMP + MULT_COVERAGE）、保额 flat/倍数、参保（管理员代录 + 员工自助申请/审批）、家属参保、缴费 → 输入行 → B1 导出、参保窗口（新员工 + 管理员手动开窗） | 生活事件、开放参保批量作业、公式费率、欠缴、billing |
| **B5-P1** | 生活事件（三类 + 时效/窗口）、开放参保、可变费率分档、保额上下限/取整/部分月折算、默认参保与豁免、税前税后口径完善 | COBRA/billing、多任职 |
| **B5-P2** | 欠缴（arrears）、billing（无薪假/退休/COBRA）、多任职参保、弹性积分/商城、总薪酬报表 | — |

### 9.5 验收口径（B5-P0）

| # | 口径 | 验证方式 |
|---|---|---|
| A1 | 同一 (employee, employment, option) 的有效期间不重叠 | 服务层校验 + 单测 |
| A2 | 资格判定是纯函数，返回命中/未命中原因项 | 单测覆盖任一类判据与 any/all 组合 |
| A3 | 参保生效即冻结费率与保额，后续调价不改历史 | 改费率后查历史参保记录不变 |
| A4 | 缴费金额 = 费率 × 覆盖单位（或手工额），取整单点 | 单测覆盖 flat/倍数/手工三类 |
| A5 | 缴费只在 OPEN 期间可追加，LOCKED/EXPORTED 拒绝 | 单测 + 批次状态断言 |
| A6 | 导出契约不变：`LINE_DTO_KEYS` 17 键、`external_code_source` 语义不变 | 既有导出测试全绿 + 新增福利行用例 |
| A7 | 状态只经 `transitions`；参保改选有审计留痕 | 状态守卫测试 + audit 断言 |
| A8 | 家属 PII 沿用 `dependent:decrypt` | 掩码/权限测试 |

### 9.6 设计原则

1. **计划目录不建树**：option 可复用，plan 可不属于 program。
2. **资格读时判、结果可解释**：不落"资格结果表"，只落"未命中原因"用于展示。
3. **费率为规则、参保为事实**：费率可改，参保快照不可改。
4. **福利不算税**：只给税前/税后标记与金额，计税在外部引擎。
5. **单一出口**：福利只能通过 payroll input 影响薪资，禁止直接写薪资结果表。
6. **一人一任职一参保（P0）**：多任职显式放 P2，模型预留 `employment_id`。
7. **窗口优先**：先在窗口、再谈事件；事件是窗口的补充，不是替代。

---

## 10. 实施陷阱

1. **把 rate 与 coverage 合成一张表**：按薪酬倍数时会算错（费率是单价，保额是数量）。
2. **资格按"当前日期"判定**：补录历史参保时全错，应按事件/生效日判定。
3. **参保记录不冻结金额**：调价后历史工资单对不上，审计无法解释。
4. **家属资格只看关系码**：忽略年龄上限、学生状态、是否同住，合规报表会漏人。
5. **开放参保与新员工窗口合并**：存量人群批量开启时会把新人重复纳入。
6. **缴费直接写薪资结果**：绕过 input 批次，导出对账断裂（违反 B1 单一出口）。
7. **在已导出期间补缴**：破坏批次不可变性，只能下一期间 + 追溯标记。
8. **把社保做成福利计划**：与 B1 的 `is_si_base` 声明口径冲突。
9. **税前/税后不区分**：补充医疗与税优健康险税额错误，且难以追溯。
10. **多任职硬做自助**：Fusion 明确限制多任职自助参保，本平台短期也不该做。

---

## 11. 未证实项与资料缺口

| # | 事项 | 状态 |
|---|---|---|
| 1 | Life Event 是否确有第四类 "Unrestricted" 的独立枚举（而非管理员特批场景） | **待核实** |
| 2 | 可变费率 treatment rule 在"多档同时命中"时的叠加顺序 | **待核实** |
| 3 | 保额部分月折算与费率 proration 是否同一开关 | **待核实** |
| 4 | `Benefits Person Element Entry Report` 的具体比对字段集 | **待核实**（仅确认用途） |
| 5 | 多任职 "multiple assignment processing" 限制的完整边界（哪些操作允许） | **待核实** |
| 6 | Flex credit 过期与结转规则 | **待核实** |
| 7 | 中国税优健康险/税延养老在 Fusion 是否有本地化模板 | 倾向"无"，需配置 |
| 8 | Benefits Billing 与财务应收的集成点（是否直接生成发票） | **待核实** |
| 9 | Workday / SAP 最新版本福利对象细节 | **待核实**（本文仅轮廓对照） |

---

## 12. 参考来源

1. Oracle Fusion Cloud HCM — Benefits, *Implementing Benefits*（25B/26B），Oracle Help Center：计划层级、资格 profile、费率与保额计算、可变费率。
2. Oracle Fusion Cloud HCM — Benefits, *Administering Benefits* / *Using Benefits Self Service*：参保窗口、开放参保、默认参保与豁免。
3. Oracle Fusion Cloud HCM — Benefits, *Life Events*：显式/时间型/计划型事件、时效与选择窗口、允许变更集合。
4. Oracle Fusion Cloud HCM — Benefits, *Benefits and Payroll Integration*：Deduction Element、Payroll Relationship 层级、`Benefits Person Element Entry Report`。
5. Oracle Fusion Cloud HCM — Benefits, *Benefits Billing*：Prepare Benefit Coverage Charge Data / Generate Benefit Coverage Charges、无薪假与 COBRA 人群。
6. Oracle Fusion Cloud HCM — *Multiple Assignments and Benefits*（multiple assignment processing 限制）。
7. 本仓库既有研究：[Fusion 考勤深研](research-fusion-attendance-2026-12-10.md)、[Fusion 劳动力管理](research-fusion-workforce-management-2026-12-05.md)、[Fusion vs Workday HCM](research-oracle-fusion-vs-workday-hcm-2026-12-05.md)。
8. 本仓库规格：[B1 薪酬规格](spec-hcm-payroll-b1-2026-12-12.md)、[B1 决策记录](decision-hcm-payroll-rule-model-2026-12-12.md)、[HCM Roadmap](roadmap-hcm-2026-12-10.md)。