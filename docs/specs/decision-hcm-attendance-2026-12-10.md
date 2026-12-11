# 考勤与假勤：Fusion / Workday 对标与八项拍板建议

> 版本 v1.0 · 2026-12-10 · 性质：决策建议（只读研究，不含代码改动）
> 输入：
> - [考勤与假勤实施规格 §10 Q1–Q8](file:///d:/filework/excel-to-diagram/docs/specs/spec-hcm-attendance-leave-2026-12-10.md)
> - [Oracle Fusion 考勤深研](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-attendance-2026-12-10.md)
> - [Workday 考勤深研](file:///d:/filework/excel-to-diagram/docs/specs/research-workday-attendance-2026-12-10.md)
> - [中国头部考勤产品研究](file:///d:/filework/excel-to-diagram/docs/specs/research-cn-attendance-products-2026-12-10.md)
> - [Fusion vs Workday HCM 全面对比 §8 / §11 / §12](file:///d:/filework/excel-to-diagram/docs/specs/research-oracle-fusion-vs-workday-hcm-2026-12-05.md)
> 口径：官方文档事实优先；Workday 中国薪资依赖伙伴、Fusion 中国社保个税深度未公开，相关结论标〔待 POC〕，不作为唯一依据。

---

## 0. 决策总表

| # | 议题 | 建议（拍板） | 对标依据强度 | 可逆性 |
|---|---|---|---|---|
| D0 | 整体模型 | **混合**：Workday 的“原始/派生事实分层 + 规则版本化”＋ Fusion 的“假勤账户链 + 显式支付转移”；**不整体照搬任何一家** | 高（两家文档均支持分层，但边界不同） | 高（对象已按此设计） |
| Q1 | 小时工/计件工 | Phase A **覆盖固定月薪 + 标准/综合工时的小时工**；**计件不进 Phase A** | 中（两家均以时间块计量，不内建计件核算） | 高（后续加 `piece_rate` 不影响主链） |
| Q2 | 假期扣减口径 | **默认按工作日扣减**；连续日历日类假期（产假/护理假）按 `deduction_basis=CALENDAR_DAY` 显式配置 | 高（Workday 余额按计划单位、Fusion Accrual 按资格/计划） | 中（需给 `absence_type` 补 1 个字段） |
| Q3 | 综合工时审批 | 文号 + 有效期**入库强校验**；到期**阻断新增加班申请**（HR 可带审计覆盖）；**不替代政府审批** | 低（两家无中国审批概念） | 高（纯配置） |
| Q4 | 薪资导出 | Phase A **中间表 + 版本化文件导出**；API 接口 Phase B 再开 | 高（Workday ACRC 自动入薪、Fusion 走 Payroll Element，均要求“计算完成再交付”） | 高（文件格式可加版本） |
| Q5 | 人脸考勤 | Phase A **不做自研人脸**；只做设备接入 + `consent` + 替代方式 | 中（Workday Kiosk 支持人脸但需设备；中国法规要求单独同意且不得唯一方式） | 高（`method=FACE` 已预留） |
| Q6 | 排班预测 | Phase A **只做规则排班**（周期/模板/手工/换班）；需求预测 Phase C | 高（两家排班均为独立 SKU，且依赖历史客流/产能数据） | 高（`attendance_schedule` 不改） |
| Q7 | 多地社保/个税 | **不做计算**；只做参保地/城市字段 + `payroll_export_profile` 配置与导出 | 高（Workday 原生仅 6 国、中国靠伙伴；Fusion 中国社保需 POC） | 高（配置项） |
| Q8 | 历史迁移 | **期初余额 + 未结申请 + 近 3 个月原始打卡**；历史日结果**不迁移、只重算** | 高（Workday 原始 Time Block 不可变、派生可重算；Fusion 同样事实/派生分离） | 中（范围可扩，但清洗责任需合同约定） |

---

## 1. D0：整体模型——为什么是混合，而不是二选一

### 1.1 两家的边界差异（事实）

| 维度 | Fusion | Workday |
|---|---|---|
| 时间事实 | Time Card（日历/矩阵录入）+ 规则模板实时校验 → Payroll / Project Costing | Time Block（排班/手工/打卡/导入）→ Time Calculation → Calculated Time Block |
| 规则载体 | 事务规则 + Fast Formula（可编程） | Time Calculation Group（生效快照 + 优先级 + 条件规则） |
| 假勤 | Absence Type / Category + Accrual Plan + Qualification Plan | Time Off Plan + Leave Type + Request / LOA |
| 排班 | Workforce Scheduling（独立模块） | Scheduling（独立 SKU） |
| 交薪 | Payroll Relationship + Element + Fast Formula | ACRC 自动生成薪资输入 → Workday Payroll / 第三方 |
| 中国 | 原生 60+ 国家，中国社保个税需 POC | 原生 6 国（AU/CA/FR/IE/UK/US），中国靠伙伴 |

### 1.2 三个“不能照搬”的点

1. **Fusion 的三套对象模型不能整体搬**：Absence / Time & Labor / Scheduling 各自建模，跨域一致性靠集成与实施约定；我们的 spec 规模不足以承担三套模型的对账成本。**只取 Absence 的账户链**（type → plan → accrual → ledger → request）与“支付转移显式化”。
2. **Workday 的薪资闭环不能照搬**：ACRC 自动入薪的前提是原生薪资引擎，而 Workday Payroll 不含中国；照搬只会得到一个“必须再对接第三方薪资”的半成品。**只取事实分层与规则版本化**。
3. **两家的排班都不能当 Phase A 基线**：都是独立 SKU，且预测型排班依赖历史客流/产能数据，而我们当前没有该数据资产。

### 1.3 混合模型的落地映射（与 spec 对齐）

| 借鉴点 | 来源 | spec 落点 |
|---|---|---|
| 原始时间块不可变 | Workday | `attendance_punch_record` 只追加（K2） |
| 派生事实可重算 | Workday | `attendance_daily_result` / `_period_summary`（K10） |
| 规则生效快照 + 版本 | Workday | `attendance_work_time_system` / `_punch_rule` 的 `effective_from/to`（K6） |
| 假勤账户链 | Fusion | `absence_type/plan/accrual_rule/ledger/request`（K3） |
| 余额读时派生 | Fusion | `absence_ledger` 求和，不建可写余额表（K3/K10） |
| 支付转移显式化 | Fusion | `attendance_payroll_input(_line)` 单独成对象（K8） |
| 调休独立台账 | 中国产品 + Fusion | `comp_time_ledger`（K4） |

**结论：模型已定，不需要再改结构；Q1–Q8 只决定“范围与口径”。**

---

## 2. Q1：Phase A 是否覆盖小时工/计件工

**建议：覆盖固定月薪 + 标准/综合工时的小时工；计件不进 Phase A。**

理由：

- 两家都以“时间块 + 倍率”计量，计件需要“产量 × 单价”的第二套计量，属于薪资核算域，不属于考勤域；放进来会让 `attendance_payroll_input` 承担产量口径。
- 中国头部产品的“算薪闭环”里，计件通常在薪资模块按工序报工结算（与 MES/工单挂钩），考勤只提供出勤天数/工时。
- 我们的 `time_entry`（项目工时）与外部用工 `timesheet` 已存在，计件若要做，应走“报工 → 薪资”链，而不是塞进打卡链。

**影响**：**不新增薪资类型枚举**——考勤只产出时间口径（`payable_minutes` / OT / 假期天数），月薪/时薪/计件由薪资侧按各自规则消费；若报表需要“月薪/时薪”标签，从 `employment.employment_type` + 发薪频率派生。`attendance_daily_result` 的 `payable_minutes` 对小时工有值，对月薪工仅作异常判定。
**可逆性**：高。后续加计件只需新增 `piece_rate_record` 与导出项，不动考勤主链；细化方案见 [spec-hcm-piece-rate-2026-12-11.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-hcm-piece-rate-2026-12-11.md)。

> 2026-12-11 头部产品复核：Workday（Payroll earning type + Time Tracking 录产量）、SAP SuccessFactors（只分 Time Sheet / Time Off / Time Tracking）、UKG（hourly/gig 覆盖，计件走 pay rule）、盖雅（独立“计件工资/阳光绩效”方案，产量来自 MES）、北森（计件归佣金/薪资规则，考勤只管工时制）——**五家一致：产量事实不在考勤域**。据此维持原结论，仅把“`employment_type` 只区分 MONTHLY / HOURLY”修正为“不新增枚举”。

---

## 3. Q2：假期按自然日还是工作日扣减

**建议：默认按工作日扣减（WORKDAY）；连续日历日类假期按 `CALENDAR_DAY` 显式配置。**

理由：

- 中国法定年假 5/10/15 天按**工作日**计；病假、事假通常也按工作日；产假、护理假、育儿假多按**连续日历日**。
- Workday 的余额单位跟随 Time Off Plan 定义，Fusion 的 Accrual 按计划与资格计算——两家都不是“全局二选一”，而是**按计划配置**。照搬单一全局口径会做错。
- spec 已有 `absence_request_day.work_date / day_type / is_holiday`，天然支持按日拆分；缺的只是“扣哪几天”的配置开关。

**对 spec 的修订**：`absence_type` 增加 `deduction_basis`（枚举 WORKDAY / CALENDAR_DAY，默认 WORKDAY）；`absence_request_day` 生成时按该字段过滤 `day_type`（WORKDAY/MAKEUP_WORKDAY 计入，REST/HOLIDAY 不计入或计入，取决于口径）。

**影响**：余额计算与 `absence_ledger` 无关（ledger 只记数量），只影响申请拆日与日结果判定。
**可逆性**：中。存量申请需按新口径重算拆日，但 ledger 数量不变。

---

## 4. Q3：综合工时审批信息由谁维护、是否校验有效期

**建议：由 HR 合规管理员维护；文号 + 有效期入库；到期阻断新增加班申请，允许 HR 带审计覆盖。**

理由：

- Fusion / Workday 都没有“综合工时审批”概念（这是中国劳动监察事项），无法对标，只能按中国合规要求自建。
- 中国产品的通行做法是“审批文号 + 有效期 + 到期提醒”，但多数只提醒不阻断；我们的合规子域已确立“日期权威、状态派生”口径，应做成**强校验 + 可审计覆盖**，而不是只提醒。
- 风险点：阻断过强会影响已审批加班的历史结算，因此只阻断**新申请**，不回溯已有记录。

**对 spec 的修订**：`attendance_work_time_system` 的 `approval_no` / `approval_valid_to` 对 `COMPREHENSIVE` / `NON_FIXED` 设为必填；`overtime_request` 创建时校验 `as_of <= approval_valid_to`，过期返回可覆盖的错误码，覆盖动作写 `audit_aspect`。

**影响**：M1 配置校验 + M5 申请校验两处。
**可逆性**：高（纯配置 + 一处校验）。

---

## 5. Q4：薪资导出目标格式（文件 / API / 中间表）

**建议：Phase A 做“中间表 + 版本化文件导出”；API 放到 Phase B。**

理由：

- Workday 的 ACRC 本质是“计算完成后生成结构化薪资输入”，Fusion 是“计算后写 Element Entry”；两家的共同点是**先有稳定的中间结构，再接薪资**。我们照这个共性做，而不是照某家的具体传输方式。
- 中国企业的薪资引擎多为第三方（金蝶/用友/薪人薪事等），文件是最稳定的契约；API 需要双方联调与鉴权，不适合作为 Phase A 的第一版。
- 中间表 `attendance_payroll_input(_line)` 已能支撑重算、对账、冲正；文件只是它的一个导出视图。

**对 spec 的修订**：`attendance_payroll_input` 增加 `batch_no`、`version`、`checksum`、`reversal_of_id`；导出格式按 `payroll_export_profile`（列映射、编码、分隔符、日期格式）配置，不写死在代码里。

**影响**：M6 多一个导出适配层；不改计算链。
**可逆性**：高（Phase B 在中间表之上加 API，不动数据）。

---

## 6. Q5：人脸考勤是否进入 Phase A

**建议：Phase A 不自研人脸；只做“设备接入 + 单独同意 + 替代方式”。**

理由：

- Workday Kiosk 的人脸是**设备能力**（配合 ≥100 米地理围栏、班次前 10 分钟开放），不是 HCM 自建算法；Fusion 同样依赖设备/伙伴。
- 中国合规要求：人脸属敏感个人信息，需**单独同意**，且**不得作为唯一验证方式**（spec K9 已写）。自研算法还会引入活体检测、误识率、数据留存期限等额外义务。
- 我们的 Phase A 目标是把打卡事实链跑通，人脸不是必要条件；预留 `method=FACE` + `consent_id` + `device_id` 已足够承接后续硬件。

**影响**：M2 只做 APP/GPS/WiFi/DEVICE/API 五种来源；M7 只做同意记录与审计。
**可逆性**：高（接口已预留）。

---

## 7. Q6：排班是否需要需求预测

**建议：Phase A 只做规则排班；需求预测放 Phase C。**

理由：

- 两家排班都是独立 SKU，且“预测型排班”需要历史客流/产能/工时标准三套数据；我们当前只有 `shift` / `calendar_shift` / `employee_shift_assignment`，没有业务量数据。
- 规则排班（周期、模板、手工、换班）已能覆盖制造、零售、物业等主场景的 80%；预测排班的边际收益要等业务量数据积累后才成立。
- spec 的 `attendance_schedule.source` 已含 PATTERN/MANUAL/TEMPLATE/IMPORT/SWAP，后续加 FORECAST 只是新增枚举值。

**影响**：M3 范围收敛，不引入运筹算法依赖。
**可逆性**：高（`attendance_schedule` 结构不变）。

---

## 8. Q7：多地社保/个税是否进入 Phase B 薪资输入

**建议：不进入。只做参保地/城市字段与 `payroll_export_profile`；计算交给薪资引擎或伙伴。**

理由：

- Workday 原生薪资仅 6 国，中国靠伙伴；Fusion 中国社保个税覆盖需 POC——两家都不把“中国社保个税计算”当作考勤/时间的职责。
- 我们的 spec K8 已定“薪资只做输入”；社保个税属于薪税引擎，需要基数、比例、封顶线、专项附加扣除等一整套参数与年度调整，放进考勤子域会破坏边界。
- 但“参保地/城市”是考勤与薪资之间的必要维度（影响最低工资、加班基数、假期标准），应作为导出字段保留。

**对 spec 的修订**：`attendance_payroll_input_line` 增加 `social_insurance_city`、`payroll_profile_code`（可空）；新增 `payroll_export_profile` 配置对象（列映射 + 城市 + 方案编码）。

**影响**：M6 增加一个配置对象；不做计算。
**可逆性**：高。

---

## 9. Q8：历史考勤数据迁移范围与清洗责任

**建议：只迁“期初余额 + 未结申请 + 近 3 个月原始打卡”；历史日结果不迁移，按原始打卡重算。**

理由：

- Workday 的 Time Block 不可变、Calculated Time Block 可重算；Fusion 同样事实/派生分离。**派生数据本就不该迁移**——迁移派生会引入“两套口径”，且无法验证。
- 期初余额（年假/调休）必须迁，因为它是 `absence_ledger` 的期初事实，无法从打卡推导。
- 未结申请（SUBMITTED/APPROVED 未休）必须迁，否则审批链断。
- 近 3 个月原始打卡用于当期结算、争议追溯与“日结果重算”的输入；更早的打卡按法规留存要求由旧系统归档，不进入新库。
- 清洗责任：原始打卡的**清洗规则**（重复、跨天、时区）由我方定义并写入迁移脚本；**数据正确性**由数据提供方签字确认（合同条款），我方只负责规则可复现。

**影响**：迁移脚本 + 期初 ledger 导入 + 重算作业；不做历史日结果比对。
**可逆性**：中（范围可扩，但需重新定义清洗规则与验收口径）。

---

## 10. 对 spec 的修订点（待回填）

| # | 文件 | 修订 |
|---|---|---|
| 1 | spec §2.4 `absence_type` | 新增 `deduction_basis`（WORKDAY / CALENDAR_DAY，默认 WORKDAY） |
| 2 | spec §2.1 `attendance_work_time_system` | `approval_no` / `approval_valid_to` 对 COMPREHENSIVE / NON_FIXED 必填；补校验说明 |
| 3 | spec §2.6 `attendance_payroll_input` | 新增 `batch_no` / `version` / `checksum` / `reversal_of_id` |
| 4 | spec §2.6 `attendance_payroll_input_line` | 新增 `social_insurance_city` / `payroll_profile_code`（可空） |
| 5 | spec §2.6 新增 `payroll_export_profile` | 列映射 + 城市 + 方案编码 + 编码/分隔符/日期格式 |
| 6 | spec §4 流程 6（加班） | 增加“审批有效期校验 + 可审计覆盖”分支 |
| 7 | spec §10 | Q1–Q8 标注“已定稿，依据见 decision-hcm-attendance-2026-12-10.md” |
| 8 | spec 头部 | 状态由“草案”改为“草案（Q1–Q8 已定稿，待对象评审）” |

不在本次修订范围：对象结构（22 个）、K1–K13、R1–R9、AC1–AC12 均不变。

---

## 11. 待验证项

| # | 事项 | 验证方式 | 影响决策 |
|---|---|---|---|
| V1 | 中国法定年假在工作日口径下的跨年结转与折算 | 用 3 个真实案例（入职/离职/跨年）跑 `absence_accrual_rule` 试算 | Q2 |
| V2 | 综合工时审批到期的阻断强度是否可接受 | 与 HR 合规确认“覆盖”权限归属与审计要求 | Q3 |
| V3 | 第三方薪资（金蝶/用友/薪人薪事）的实际导入模板 | 索取 2 家模板做字段映射 | Q4 / Q7 |
| V4 | 人脸设备厂商的 SDK 与合规资质 | 选 1 家做接口预研（不采购） | Q5 |
| V5 | 历史打卡的数据质量（重复率、跨天率、时区） | 抽样 1 个月数据做清洗试跑 | Q8 |

---

## 12. 参考来源

- Oracle Fusion Absence Management / Time and Labor / Workforce Scheduling 官方文档（见 [Fusion 考勤深研](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-attendance-2026-12-10.md) §参考）
- Workday Time Tracking / Absence / Time Calculation Group / ACRC 官方文档（见 [Workday 考勤深研](file:///d:/filework/excel-to-diagram/docs/specs/research-workday-attendance-2026-12-10.md) §参考）
- 中国《劳动法》《职工带薪年休假条例》《个人信息保护法》及 2025 年法定节假日调整（见 [中国头部考勤产品研究](file:///d:/filework/excel-to-diagram/docs/specs/research-cn-attendance-products-2026-12-10.md) §参考）
- [Fusion vs Workday HCM 全面对比](file:///d:/filework/excel-to-diagram/docs/specs/research-oracle-fusion-vs-workday-hcm-2026-12-05.md) §8 / §11 / §12 / §13