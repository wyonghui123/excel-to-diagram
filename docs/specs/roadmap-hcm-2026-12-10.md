# HCM 后续模块路线图（对标 Oracle Fusion HCM）

> v1.3 · 2026-12-17 · 性质：**规划文档（非实现规格）**
> 状态：**Phase A（A1–A6）已落码**（交付记录见 §5.1）；**Phase B 剩余仅 B4 培训待启动**（已落码：B1 / B5 P0 / B1.1 薪酬结果承接与工资条 / B2 招聘 ATS 服务层、迁移与 §5.3 视图 / **B3 绩效与目标** / **B6 HR 工单**）
> 上游：
> - [Oracle Fusion 劳动力管理研究报告](research-fusion-workforce-management-2026-12-05.md) §6（HCM 产品家族）
> - [Oracle Fusion 考勤深研](research-fusion-attendance-2026-12-10.md)
> - [HCM 基础主数据与入转调离](spec-hcm-core-master-data-hire-transfer-exit-2026-12-08.md)
> - [人员资质 / 流动性 / 外部用工](spec-hcm-person-qualification-mobility-outsourcing-2026-12-05.md)
> - [HCM 合规子域](spec-hcm-compliance-subdomain-2026-12-09.md)
> - [HCM 员工自助门户 P0/P1](spec-hcm-employee-self-service-portal-2026-12-09.md)
> 范围：HCM 域后续模块的排序、边界、依赖与验收口径。
> 非范围：具体表结构 / 接口签名（由各模块 spec 落）、薪酬引擎算法、第三方 ATS 渠道对接。
> 变更：v1.0 首版（依据仓库现状盘点与 Fusion 25B/26B 能力域整理）；v1.1（2026-12-11）回填 Phase A 交付记录，据实修正 §1/§2/§3 基线与 §6.2 C7 口径；v1.2（2026-12-13）回填 Phase B 已落码状态（§0/§1/§2/§3），并把工资条规格编号由 B6 改标 **B1.1**（B6 保留给 HR 工单，避免撞号）；v1.3（2026-12-17）回填 **B3 绩效与目标、B6 HR 工单已落码**（题头/§0/§1/§2/§3/§5 Phase B）。

---

## 0. 结论先行

> 2026-12-11 回填：Phase A 已闭环（A1–A6，见 §5.1），下列排序结论不变；当前起点 = Phase B（B1 薪酬输入最优先）。
>
> 2026-12-14 回填：**B2 招聘 ATS 已落码**（T3–T13：7 对象 + `recruiting_service` / `offer_service` + v558 迁移 + v562/v563 作业与类型播种），**§5.3 视图 ①②③④ 已收口**（需求入职进度 / 申请看板 / 面试日历 / Offer 倒计时；呈现层通用规格 [spec-list-views-board-calendar-2026-12-14](spec-list-views-board-calendar-2026-12-14.md)，收尾决策见 B2 §5.3.1），Phase B 剩余 3 项，建议顺序 **B6 → B4 → B3**。B2 闭环边界已冻结为「需求 → Offer → 既有 `hire`」，D10–D18 决策摘要见 §5 B2 行。
>
> 2026-12-17 回填：**B3 绩效与目标已落码**（规格 [spec-hcm-performance-b3](spec-hcm-performance-b3-2026-12-15.md) v1.2，提交 `d3b4f0d5`，迁移 v580 / v596，含自助页面「我的目标 / 我的绩效&反馈」）；**B6 HR 工单已落码**（规格 [spec-hcm-hr-helpdesk-b6](spec-hcm-hr-helpdesk-b6-2026-12-14.md) v1.10，T1–T10，提交 `8bef7fbd`…`1aa6232c`，迁移 v569 / v571）。Phase B 仅剩 **B4 培训**待启动。

1. **L1 Core HR 已基本闭环**（人员、任职、组织职位编制、入转调离、旅程、资质技能、合规、权限投影、自助门户 P0/P1、外部用工），当前缺的不是“再加一个主数据对象”，而是 **L2 事务层**。
2. **下一个最该做的是考勤与假期（Absence + Time & Labor）**，理由不是“Fusion 有”，而是仓库里已有三块相邻资产：`shift` / `calendar_shift` / `employee_shift_assignment`（班次与人员排班关系）、`time_entry`（项目工时）、`timesheet`（外部用工工时单）。缺的是 **假期额度（应计/余额）** 与 **可支付工时规则链**，补齐后 HCM 才形成“休假—工时—结算”闭环。
3. **薪酬紧随考勤之后，但只做“输入 + 结果承接”，不自研完整薪税引擎**（中国社保/个税复杂度高，建议先做 payroll input / 工资项汇总 + 导出，再接外部薪资服务）。
4. **招聘 ATS 排第三**：它与 `hire` 编排天然衔接（Offer → Onboarding），但业务独立性高，且不阻塞考勤/薪酬。
5. **Phase B/C 的绩效、培训、福利、工单、继任、技能图谱、人力规划 **按“是否产生下游数据消费者”排序**，不为对标而堆模块。

---

## 1. 现状基线

### 1.1 已实现（按域）

| 域 | 已实现能力 | 关键落点 |
|---|---|---|
| 人员主数据 | 员工、雇佣、任职、试用期；PII 分层加密与访问审计 | `employee.yaml`、`employment` / `assignment`、`meta/services/employee_lifecycle_service.py` |
| 组织与职位 | 组织单元、职位、编制与占用校验 | `position.yaml`、`meta/services/headcount_check_service.py` |
| 入转调离 | 入职 / 调动 / 转正 / 离职 / 到期处理；主数据 + 变更日志 + outbox 事件 + 旅程 | `employee_lifecycle_service.py`、`journey.yaml` / `journey_task.yaml` |
| 资质与技能 | 资质定义 / 持有 / 要求 / 核验 / 证据；技能匹配 | `qualification_*.yaml`、`skill_service` |
| 合规 | 背景调查、职业健康检查、安全许可；上岗阻断闸门 | `meta/services/compliance_record_service.py`、`hcm_downstream.staffing_gate` |
| 权限投影 | 任职授权、岗位权限集、数据范围、组织成员投影 | `assignment_permission_grant.yaml`、`org_membership_projection_service.py` |
| 员工自助 | 自助请求、证明开具、资质续期、水印/二维码核验 | `self_service_*`、`person_document` |
| 外部用工 | 外派、零工、派工单、工时单、结算前置校验 | `global_assignment` / `gig_assignment`、`timesheet.yaml` / `timesheet_line.yaml` |
| 既有相邻资产 | 班次模板（`shift`）、日历班次（`calendar_shift`）、员工排班关系（`employee_shift_assignment`）、项目工时（`time_entry`） | 统一资源模型 FR-004 / FR-014 / FR-015 |
| 排班（A5） | 考勤组/成员、班次模式生成、排班发布、换班/开放班次、最小休息/周工时合规校验 | `attendance_group(_member)` / `attendance_shift_pattern` / `attendance_schedule` / `attendance_shift_swap`、`attendance_schedule_generator.validate_assignment` |
| 考勤与工时（A4） | 打卡采集、打卡规则、工时制度、日结果、异常申诉、补卡、加班与调休台账 | `attendance_punch_*`、`attendance_work_time_system`、`attendance_daily_result`、`attendance_exception_appeal`、`attendance_makeup_request`、`comp_time_ledger` |
| 假期（A1–A3） | 假勤类型、假期计划、应计规则与作业、台账（批号核销/FEFO/结转/到期）、申请与证明 | `absence_type` / `absence_plan` / `absence_accrual_rule` / `absence_ledger` / `absence_request(_day)` / `absence_certification` |
| 薪资输入（A6） | 周期汇总关账、薪资输入批次与明细、导出动作 | `attendance_period_summary` / `attendance_payroll_input(_line)`、`attendance_payroll_service` |
| 薪资输入（B1） | 薪资关系、工资项、薪资周期、社保/个税参数表、导出方案（不自研计税引擎） | `employee_payroll_profile` / `payroll_item` / `payroll_period` / `payroll_export_profile`、`payroll_export_service` |
| 薪酬结果承接（B1.1） | 外部结果批次导入 / 对账门禁 / 发布 / 撤销、工资条快照、员工自助查看与 PDF、打印归档 | `payroll_result_batch` / `payroll_result_line` / `payslip`、`payroll_result_service`、`/api/v1/self/payslips` |
| 福利（B5 P0） | 福利计划、资格、费率与保额、参保（含家属）、缴费生成 | 14 表 `benefit_*`、`benefit_*_service` |
| 绩效与目标（B3） | 统一目标（组织 / 岗位 / 员工多态）、评估模板与周期、评审项、自评 / 经理评 / 360 参与人评分、校准、结果共享与确认、反馈（随时 / 请求）；员工自助「我的目标 / 我的绩效 / 我的反馈」 | 13 表 `goals` / `performance_*` / `rating_scale*`（v596，编号序列 v580）、`goal_service` / `performance_service` / `performance_feedback_service`、`/api/v1/self/goals|performance|feedbacks`、`GoalsView` / `PerformanceView` |
| HR 工单（B6） | 复用 `case` 内核：服务台受理 / 回复 / 内部备注 / 分派 / 认领 / 升级 / 解决 / 关闭 / 重开 / CSAT、首响 + 解决双 SLA 扫描、`case_message` 消息分域、`kb_article` 知识库（检索权限前置 / AI 就绪）、通用员工帮助中心与 `kb_article` 管理 UI | `case` 扩展 + `case_message` / `kb_article` / `kb_article_feedback`（v569、v571）、`helpdesk_service` / `kb_article_service`、`/api/v1/self/help/*` |

### 1.2 未实现

- **Payroll**：算薪引擎与社保/个税计算（B1 已交付输入四类 + 导出，B1.1 已交付结果承接 + 工资条，均不自研引擎）；银行代发与 GL 过账（P2/P3）。
- **Scheduling 深化**：需求预测、自动排班、换班竞标（A5 已交付换班 / 开放班次认领与合规校验）。
- **Recruiting**：B2 已落码（2026-12-14，含 §5.3 ①②③④ 视图），不再列为未实现。
- **Talent**：绩效与目标已落码（B3，2026-12-15）；培训（B4）、继任、职业发展、动态技能、人力规划未实现。
- **横切**：HR 工单已落码（B6，2026-12-15）；数字助手、人力分析未实现。

---

## 2. Fusion 模块分层对照

| 层 | Fusion 模块 | 本平台状态 |
|---|---|---|
| L1 Core HR | Core HR、Document Records、Journeys、Workforce Structures | **已覆盖** |
| L2 事务 | Absence Management、Time and Labor、Workforce Scheduling、Payroll、Benefits、Compensation、Recruiting | Absence / Time & Labor / Scheduling **已覆盖（Phase A）**；Payroll（B1 输入 + B1.1 结果承接/工资条）、Benefits（P0）、**Recruiting（B2）已覆盖**；Compensation **缺失** |
| L3 人才 | Performance + Goals、Learning、Succession、Career Development、Dynamic Skills、Workforce Modeling | **Performance + Goals（B3）已覆盖**；Learning 待启动（B4）；Succession / Career Development / Dynamic Skills / Workforce Modeling 缺失；技能仅有匹配 |
| 横切 | HR Help Desk、Digital Assistant、HCM Analytics | **HR Help Desk（B6）已覆盖**（复用 `case` 内核 + 知识库 + 帮助中心）；Digital Assistant、HCM Analytics 缺失（平台有通用报表/指标能力可复用） |

> 注：Fusion 的模块清单与能力描述见 [research-fusion-workforce-management-2026-12-05.md](research-fusion-workforce-management-2026-12-05.md) §6.1–§6.5；考勤细节见 [research-fusion-attendance-2026-12-10.md](research-fusion-attendance-2026-12-10.md)。

---

## 3. 覆盖度矩阵

| 能力 | 现状 | 缺口 | 优先级 |
|---|---|---|---|
| 人员 / 任职 / 组织职位 | 完整 | 合同期与多雇主口径待补齐 | — |
| 入转调离 | 完整 | 批量调动、跨法人调薪联动 | P2 |
| 资质 / 技能 / 合规 | 完整 | 技能等级与岗位要求的量化匹配 | P2 |
| 自助门户 | P0/P1 完成 | 考勤/假期自助（依赖 Phase A） | P1 |
| 排班 | **A5 完成**：考勤组、班次模式、排班发布、换班/开放班次、合规校验 | 需求预测、自动排班、竞标 | P2 |
| 工时 | **A4 完成**：打卡/规则/工时制度/日结果/异常申诉/补卡/加班与调休 | 规则链配置化程度待补 | P2 |
| 假期 | **A1–A3 完成**：类型/计划/应计/台账批号/申请/证明/结转 | 法定工龄口径已补（H12），无剩余 P0 | — |
| 薪酬 | **B1 完成**：薪资关系 / 工资项 / 周期 / 导出；**B1.1 完成**：结果承接 / 对账 / 发布 / 工资条（含 PDF） | 算薪与社保个税引擎（不做）；银行代发 / GL 过账（P2/P3） | — |
| 招聘 | **B2 完成**：需求 / 候选人 / 面试 / Offer → 既有 `hire`；列表视图 ①–④（进度 / 看板 / 日历 / 倒计时） | 渠道直连、电子签、候选人门户（不做） | — |
| 绩效 / 培训 / 福利 | 福利 **B5 P0 完成**（计划 / 参保 / 缴费）；绩效 **B3 完成**（目标 / 评估 / 校准 / 反馈 / 自助）；培训无 | 课程、报名、完成记录（B4） | P2 |
| HR 工单 | **B6 完成**（服务台受理 / 消息分域 / SLA / CSAT / 知识库 / 帮助中心） | 全渠道 / 邮件入站、Omnichannel、FCR 对外口径（不做） | — |
| 继任 / 职业 / 人力规划 / 分析 | 无 | 人才盘点、编制模拟、指标 | P3 |

---

## 4. 缺口分析（按业务闭环）

> 2026-12-11 回填：缺口 1（休假闭环）、3（排班只有关系没有规则）已闭环；缺口 2（工时口径分裂）按约束 C6 保持三套语义分离（考勤工时已建，不合并）；缺口 4（考勤结果无消费方）Phase A 只补到薪资输入批次，下游薪资引擎仍属 B1。以下为 2026-12-10 原始分析，保留作为依据。

1. **休假闭环缺失**：员工请假目前只能走通用审批，没有额度校验、没有余额扣减、没有跨年结转，HR 无法回答“还剩几天年假”。
2. **工时口径分裂**：`time_entry` 是项目成本口径（按任务/工步投入分钟），`timesheet` 是外部用工结算口径；两者都不能直接作为“考勤结果”支付工资。
3. **排班只有关系没有规则**：`employee_shift_assignment` 能表达“谁上哪个班”，但不能校验最小休息、周工时上限、法定节假日，也没有换班入口。
4. **考勤结果无消费方**：即使补了工时，也没有薪资消费方（time consumer）与缺勤扣款元素，闭环断在最后一步。
5. **人才模块缺数据源**：绩效、培训、继任都需要“岗位—技能—任职”的稳定事实，现有技能只有匹配分，缺等级与证据链（资质侧已有，技能侧未统一）。

---

## 5. 路线图

### Phase A — 考勤与假期闭环（P0）

**目标**：员工能请假、能看余额；主管能审批；HR 能导出可结算工时。

| 编号 | 模块 | 内容 | 依赖 | 状态（2026-12-11） |
|---|---|---|---|---|
| A1 | 假期类型与计划 | `absence_type` / `absence_reason` / `absence_plan`（应计 / 资格 / 补偿 / 无额度）；资格档案 | 组织、任职、雇佣类型 | **已落码**（`absence_reason` 于 R1 补落：v533 / `a08a0dc2`，申请侧 `reason_id` 引用校验） |
| A2 | 应计与余额 | accrual term（日历年/周年）、frequency（月/薪资期）、上限、结转、负余额；余额计算作业 | A1、日历 | **已落码**（含 H11 批号核销、H12 工龄口径、H13 取整） |
| A3 | 缺勤申请与证明 | 申请 → 审批 → 记录 → 余额扣减/回冲；证明附件入 `person_document` | A2、审批流、自助门户 | **已落码** |
| A4 | 考勤工时与规则 | 考勤工时条目（区别于 `time_entry`）、entry rules、calculation rules、加班阈值与倍率 | 班次、日历、A3 | **已落码** |
| A5 | 排班增强 | 排班表、开放班次、换班、最小休息/周工时校验 | `employee_shift_assignment`、A4 | **已落码**（v517，2026-12-11） |
| A6 | 薪资消费方接口 | time consumer set（薪资/项目成本）、缺勤扣款元素映射、导出契约 | A3/A4、Payroll 输入 | **部分落码**：薪资输入批次/明细/导出已建；导出就绪门禁（READY）+ 报文 DTO（R3）与计件计量（`piece_rate_record` → `ATT_PIECE_RATE_AMOUNT`，T1–T10）已落码；多消费方集合未建 |

**验收口径**：
- 年假 5/10/15 天梯度可按工龄自动授予，跨年结转有上限 → **已实现**（`tenure_source` + `rounding` + `carryover_limit`）；
- 请假申请在额度不足时被阻断，审批通过后余额即时可见 → **已实现**；
- 跨夜班、法定节假日加班可按倍率计算 → **已实现**（spec AC8）；
- 工时/缺勤结果能导出为薪资输入文件，字段与目标系统对齐 → **已实现**（B1：导出方案列映射 + 外部工资项编码 + 参保城市/薪资关系快照，见 [spec-hcm-payroll-b1](spec-hcm-payroll-b1-2026-12-12.md)）。

### 5.1 Phase A 交付记录（2026-12-11 回填）

| 编号 | 交付对象（`meta/schemas/`） | 关键服务 / 动作 | 迁移 | 提交 |
|---|---|---|---|---|
| A1 | `absence_type` / `absence_plan` | 菜单与权限 | v501 / v502 | `ccb407f2` |
| A2 | `absence_accrual_rule` / `absence_ledger` / `absence_plan` | `absence_accrual_service`、`absence_batch_ops_service`、`run_all` / `expire_all` / `carryover_all` 作业 | v507 / v512 / v514–v516 | `ccb407f2`、`d102e450`、`ef344c36` |
| A3 | `absence_request` / `absence_request_day` / `absence_certification` | 审批回调写台账（USE / REVERSE）、证明挂 `person_document` | 随 A1/A2 批次 | `ccb407f2` |
| A4 | `attendance_punch_record` / `attendance_punch_rule` / `attendance_work_time_system` / `attendance_daily_result` / `attendance_exception_appeal` / `attendance_makeup_request` / `comp_time_ledger` | `attendance_calc_service`、申诉/补卡动作 | v500 / v506 | `ccb407f2` |
| A5 | `attendance_group(_member)` / `attendance_shift_pattern` / `attendance_schedule` / `attendance_shift_swap` | `attendance_schedule_generator.validate_assignment`、`attendance_shift_swap_service`、结转/关账作业 | v517 | `d794a3c0` |
| A6 | `attendance_period_summary` / `attendance_payroll_input(_line)` | `attendance_payroll_service`（build / export）、`period_summary_close_all` | v506 / v517 | `ccb407f2`、`d794a3c0` |
| R1 | `absence_reason`（+ `absence_request.reason_id` 可空 FK） | `absence_reason_service.validate_reason_reference`（提交 CAS 前 `pre_check`）、字典 CRUD 派生权限 | v533 | `a08a0dc2` |

测试基线：`test_attendance_shift_swap_service.py`、`test_attendance_schedule_generator.py`、`test_attendance_period_summary_service.py`、`test_absence_batch_ops_service.py`、`test_absence_calc_service.py`、`test_absence_accrual_service.py`、`test_schema_migration_drift.py`。

### 5.2 Phase A 之后的已知缺口与决策（回填）

| # | 事项 | 结论 | 触发 / 依据 |
|---|---|---|---|
| H15 | 批号模型通用化 | **不做**：维持 H11 在 `absence_ledger` 内的台账私有批号（GRANT 行 id + FEFO 核销） | ① `comp_time_ledger` 落地 R-CT-2 到期作业且需按批核销；② 出现第二个非 HCM 台账需 FEFO 批次核销；③ 出现跨域批号口径报表 / 成本追溯 |

H15 不做的理由：平台「授予 → 核销」模式共 4 例（`absence_ledger` / `comp_time_ledger` / `inventory_quota_ledger` / `cumulative_usage`），仅 1 例需要批号；`batch_id` 已有三种语义（薪资单据批次 / HCM 台账批号 / 制造物理批次），通用化与「余额单写者」守卫、域归属 fail、L5 横切约束冲突；Phase B 的薪酬追溯需要的是期间版本（`version` / `reversal_of`），福利需要参保区间，均非批号。届时若要通用，优先「策略配置化」（对齐 `batch_selection_policy.rule_json`），而非新增通用余额表。

### 5.3 Phase A 遗留项规格

A6 收尾（导出就绪门禁 / 报文契约）、规则链配置校验、请假原因字典、多消费方结论，见 [spec-hcm-attendance-residuals-2026-12-11.md](spec-hcm-attendance-residuals-2026-12-11.md)（R1–R4；R2 登记为不做）。

### Phase B — 薪酬输入与人才基础（P1）

| 编号 | 模块 | 内容 | 依赖 |
|---|---|---|---|
| B1 | 薪酬输入 | 薪资关系、工资项、周期汇总、社保/个税参数表、导出；**不自研计税引擎**（计件输入侧已落码）。**已落码（2026-12-12）**，迁移 v534 / v536 / v537 / v538 / v539 / v540 | A6 |
| B1.1 | 薪酬结果承接 + 工资条 | 外部薪资结果回传（导入 / 对账门禁 / 发布 / 撤销）、`payslip` 发布快照、员工自助查看与 PDF 归档。**已落码（2026-12-13）**，迁移 v548 | B1 |
| B2 | 招聘 ATS | 招聘需求 → 候选人 → 面试 → Offer → 调用既有 `hire`（规格 [spec-hcm-recruiting-b2](spec-hcm-recruiting-b2-2026-12-13.md) **v1.3**：7 对象 / 10 枚举 / 21 权限 / 4 参数 / T1–T13；已拍板 D1–D18，含 SLA 报表、排期改期、再投递、事件口径）。**已落码 2026-12-14**：`recruiting_service` / `offer_service` + v558（7 表 / 12 索引）/ v562（3 条批量作业）/ v563（4 头类型挂编号）；**R5 视图收口 2026-12-14**：§5.3 ①②③④ 以列表呈现层落地（[通用视图规格](spec-list-views-board-calendar-2026-12-14.md)，收尾决策见 B2 §5.3.1）；决策摘要 D3 需求软校验·Offer 接受硬校验、D8 `filled` 派生不落列、D9 修订 append-only、D10/D11 aging 走 `stage_entered_at` 且 SLA 单阈值、D13 只标重不合并、D15 事件只写 `change_events` 由外部只读消费、D18 模板变量入 `snapshot_json` | 岗位编制、入职编排 |
| B3 | 绩效与目标 | 目标库、评估周期、评级、校准。规格 [spec-hcm-performance-b3](spec-hcm-performance-b3-2026-12-15.md) v1.2（13 表 / 23 组枚举）。**已落码 2026-12-15**：迁移 v580（编号序列）+ v596（结构与元数据：13 表 / 5 管理端菜单 / 参考量表），提交 `d3b4f0d5`；`goal_service` / `performance_service` / `performance_feedback_service` + `/api/v1/self/goals|performance|feedbacks` + 自助页面「我的目标 / 我的绩效&反馈」 | 任职、岗位 |
| B4 | 培训 | 课程、报名、完成记录 → 回写资质/技能 | 资质、技能 |
| B5 | 福利 | 福利计划、参保、员工缴费；**P0 已落码（2026-12-12）**，迁移 v545 / v546 / v547 | B1 |
| B6 | HR 工单 | 人事问询 / 事务异常 / 投诉申诉；复用 `case` + `case_type`（不建 `hr_ticket`）；新增 `case_message`（回复/内部备注分域）与 `kb_article`（知识库）；首响+解决双 SLA、自动关闭/重开、CSAT；规格 [spec-hcm-hr-helpdesk-b6](spec-hcm-hr-helpdesk-b6-2026-12-14.md) v1.2（D-B6-01…26，含 AI 就绪与单一事实/元数据驱动约束：`sensitivity` 检索前置过滤、反馈事件化、权限归 `case:*`、声明位置矩阵；见 [KB+AI 研究](research-hcm-kb-agentic-ai-2026-12-14.md)）。**已落码 2026-12-15**（T1–T10，提交 `8bef7fbd`…`1aa6232c`；迁移 v569 结构/服务台种子/知识库与 v571 SLA 作业；`helpdesk_service` / `kb_article_service`、`/api/v1/self/help/*`、通用帮助中心与 `kb_article` 管理 UI；规格已回填至 v1.10，测试实际路径见 B6 §T10/§11）；不做全渠道/邮件入站、Omnichannel、FCR/自助解决率对外口径 | 自助门户 |

> 2026-12-12 回填：B1 已落码（T1–T7，迁移 v534 / v536 / v537 / v538 / v539 / v540；规格 [spec-hcm-payroll-b1-2026-12-12.md](spec-hcm-payroll-b1-2026-12-12.md)）。范围仍按 K8 / Q7 收窄：只做薪资关系、工资项、周期、导出方案四类输入与导出，不自研计税与社保计算引擎；B5 的依赖（薪资关系）已具备。
>
> 2026-12-12 回填：B5 P0 已落码（T1–T12，迁移 v545 结构+14 表 / v546 菜单与权限码 / v547 动作权限码）。范围按 T0 定稿 A/A/A/B/A 执行（**14 表 / 17 组枚举**）；只做计划配置、资格、费率与保额、参保（含家属）、缴费生成，不自研计税与社保计算，不做 billing / COBRA / 欠缴追缴 / 弹性商城。三文档互链：[规格](spec-hcm-benefits-b5-2026-12-12.md) / [任务分解](tasks-hcm-benefits-b5-2026-12-12.md) / [决策记录](decision-hcm-benefits-model-2026-12-12.md)。
>
> 2026-12-13 回填：B1 的下游「薪资结果承接 + 工资条」已落码（T1–T7，迁移 v548；规格 [spec-hcm-payroll-result-payslip-2026-12-13.md](spec-hcm-payroll-result-payslip-2026-12-13.md)，交付记录见其 §7.1）。范围：外部结果回传（导入 / 对账门禁 / 发布 / 撤销）+ 工资条发布快照 + 员工自助查看与 PDF 下载（标准打印模板 + 归档）；仍不自研计税与社保计算，不做银行代发与 GL 过账（P2/P3）。B6 工单模块本身尚未启动。
>
> 2026-12-17 回填：**B3 绩效与目标、B6 HR 工单均已落码并合并**。B3：规格 v1.2，提交 `d3b4f0d5`，迁移 v580 / v596，含员工自助「我的目标 / 我的绩效&反馈」页面；B6：规格 v1.10（状态与测试路径已回填），T1–T10，提交 `8bef7fbd`…`1aa6232c`，迁移 v569 / v571。Phase B 仅剩 **B4 培训**待启动。

### Phase C — 战略与优化（P2/P3）

| 编号 | 模块 | 内容 |
|---|---|---|
| C1 | 继任与职业发展 | 关键岗位、继任池、职业路径 |
| C2 | 动态技能图谱 | 技能等级、证据、岗位要求量化匹配 |
| C3 | 编制与人力规划 | 编制模拟、场景对比 |
| C4 | 需求预测与优化排班 | 业务量 → 人力需求 → 排班建议 |
| C5 | 人力分析 | 流失率、编制达成、人工成本、加班趋势 |
| C6 | 数字助手 | 政策问答、余额查询、请假发起 |

---

## 6. 优先级依据与前置约束

### 6.1 为什么考勤排第一

- **资产相邻**：班次、人员排班、工时单三块已有，边际成本最低；
- **下游可复用**：自助门户、审批流、`person_document`、事件总线、权限投影都可直接接；
- **闭环价值高**：没有考勤，薪酬只能做“拍数”，招聘/绩效也缺出勤数据；
- **风险可控**：不涉及资金计算引擎，只做规则与事实记录。

### 6.2 架构约束（沿用既有原则）

| # | 约束 | 说明 |
|---|---|---|
| C1 | 单一事实 | 余额由“授予 + 消费”事实推导，不落可写汇总；状态由日期派生（同合规子域 K4） |
| C2 | 元数据驱动 | 新对象一律 `meta/schemas/*.yaml` + 枚举注册 + 迁移 + `sync_schema --generate` 快照 |
| C3 | 租户隔离 | 所有 raw SQL 必须带 `tenant_id`，新增文件零容忍（`test_tenant_raw_sql_guard.py`） |
| C4 | 分层归属 | 新服务模块必须命中 `layering_baseline.json` 的 `layers` 与 `domains` |
| C5 | 事件外发 | 状态变更只写事件，登记 `event_names`，由下游订阅，HCM 不回写 |
| C6 | 工时口径分离 | `time_entry`（项目成本）、`timesheet`（外部结算）、考勤工时（payroll input）三套语义不合并 |
| C7 | 排班对象复用 | 复用 `shift` 班次模板；排班实例按 spec M2/M3 落 `attendance_shift_pattern` / `attendance_schedule`，不新建第二套班次模板表 |

### 6.3 风险

| 风险 | 影响 | 缓解 |
|---|---|---|
| 中国本地化规则（综合工时/不定时工时）无标准模板 | 排班与加班规则需定制 | 先在配置层做“工时制度”枚举，规则后置 |
| 社保/个税政策变化频繁 | 自研薪资引擎维护成本高 | Phase B 只做输入与导出 |
| 考勤工时与项目工时冲突 | 同一员工两套工时 | 明确主口径：考勤为主，项目工时按任务分摊 |
| 多地点/跨夜班/跨时区 | 排班与日历复杂度上升 | Phase A 先支持单时区、跨夜班，跨时区后置 |

---

## 7. 非目标

- 不在 Phase A/B 自研完整薪税计算引擎；
- 不对接第三方背调 / 体检机构（沿用合规子域非目标）；
- 不做门禁硬件、GPS 硬件集成；
- 不做招聘渠道（猎聘/BOSS 等）直连；
- 不做完整劳动力优化算法（运筹求解），Phase C 仅做需求预测与建议。

---

## 8. 待决问题

| # | 问题 | 影响范围 | 状态（2026-12-11） |
|---|---|---|---|
| Q1 | 考勤范围是否覆盖小时工/计件工，还是先只做固定月薪员工？ | A4/A5 | **已定（2026-12-11 头部产品复核）**：Phase A 覆盖固定月薪 + 标准/综合工时小时工，**不新增薪资类型枚举**（由 `employment_type` + 发薪频率派生）；计件不进考勤主链，Phase B1 以 `piece_rate_record`（良品数 × 单价 + 对应工时）+ 导出项 `ATT_PIECE_RATE_AMOUNT` 落地，产量来源限定 MES 报工 / `time_entry`，不引入批号维度。**2026-12-11 计件计量 T1–T10 已落码**（提交 `1c1174ac`…`1438120a`）。详见 [计件计量实现方案](file:///d:/filework/excel-to-diagram/docs/specs/spec-hcm-piece-rate-2026-12-11.md) |
| Q2 | 假期额度按“自然日”还是“工作日”扣减？ | A2/A3 | **已定**：单位真源 = `absence_type.unit`（DAY/HOUR），按日明细 `absence_request_day` 承载，不做双轨 |
| Q3 | 薪资目标是导出给外部系统，还是平台内做工资条？ | B1 | **已定（Phase A）**：只做导出（K8），平台内工资条不在 Phase A |
| Q4 | 招聘是否需要与外部招聘网站对接？ | B2 | **已定（B2 v1.3）**：本期不做渠道直连；渠道只留枚举 + 备注，批次用 `batch_code`，简历批量入库复用 `ImportStagingService`；出站事件由对方按 `change_events` 只读消费（D15），不做订阅与投递 |
| Q5 | 排班是否需要同时服务制造、仓储、服务多业务域？ | A5/C4 | **部分已定**：按考勤组 + 工时制度配置，不按业务域硬编码；多域模板化待 C4 |