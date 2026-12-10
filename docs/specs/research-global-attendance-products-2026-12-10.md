# 全球与亚洲头部考勤产品研究：能力对标与遗漏补充

> v1.0 · 2026-12-10 · 性质：**对标研究（补充 Fusion / Workday / 中国产品之外的产品）**
> 输入：
> - [考勤与假勤实施规格](file:///d:/filework/excel-to-diagram/docs/specs/spec-hcm-attendance-leave-2026-12-10.md)（Phase A：考勤组 / 打卡 / 排班 / 假勤台账 / 加班调休 / 日结果 / 薪资输入）
> - [考勤假勤拍板建议](file:///d:/filework/excel-to-diagram/docs/specs/decision-hcm-attendance-2026-12-10.md)
> - [HCM ↔ 履约跨域契约决策](file:///d:/filework/excel-to-diagram/docs/specs/decision-hcm-fulfillment-boundary-2026-12-10.md)
> 覆盖：UKG Pro WFM、Ceridian Dayforce、ADP Workforce Now、Deputy、SAP SuccessFactors Time Tracking；Paycom、Paylocity、Rippling、Zoho People、BambooHR、Personio、HiBob、Darwinbox、Keka、greytHR。
> 方法：官方帮助文档 / 产品页优先；第三方演示与销售材料标〔未证实〕。定价与许可不在范围。

---

## 1. 结论先行

1. **我们的对象模型没有结构性缺失**：考勤组、原始打卡、排班、假期台账、加班调休、日结果、薪资输入，与 15 家产品的核心骨架一致。
2. **真正的遗漏集中在“规则参数”而非“对象”**：补签限额、宽限期、取整口径、加班上限、津贴规则——这些在头部产品里都是**可配置策略**，我们目前多数只有字段没有策略。
3. **中国工厂最痛的两项我们都没覆盖**：**周期轮班模式**（四班三运转、做二休二）用现有“星期掩码”表达不了；**补签滥用**没有次数/时间窗/分钟数限制。
4. **一线体验差距在“换班市场 + 开放班次”**：UKG / Dayforce / Deputy / Paycom / Paylocity / Rippling / Darwinbox 全部产品化，我们只预留了 `source=SWAP`。
5. **不应对标的部分**：连续算薪（Dayforce）、fair workweek 预测排班补偿（美加）、award interpretation（澳新）、指纹硬件——与我们的中国 Phase A 边界不符。

---

## 2. 全球 WFM 五家要点

| 产品 | 机制要点（只列差异） |
|---|---|
| **UKG Pro WFM** | Attendance Policy 按次数/时长计点，含 tracking period、免罚次数、阈值升级纪律；shift swap / open shift / vacation bid；schedule rule 控最小班间休息与最大连续天数；Work Rule 内置 round rule；Pay Rule 算 OT 与溢价、OT equalization；Pro Absence 管 LOA 资格与文书（间歇假/复工多靠伙伴）；worked cost center 分摊工单成本；ML 预测排班与实时遵从看板〔部分未证实〕 |
| **Dayforce** | Employment Rules 引擎覆盖 200+ 国家，含取整/宽限〔未证实细节〕；open shift bidding 按 seniority + 响应时间授予；predictive scheduling premium 按地区配置；休息不足可禁止打卡；absence 含 accrual 与 FMLA 连续/间歇假（第三方佐证）；project 工时分摊 GL；**continuous calculation** 实时 gross→net |
| **ADP Workforce Now** | points system + 纪律/改进计划；swap / drop / open shift 均带审批与资格筛选；最小休息、最大连续天数标记；geofence + IP 限制 + geo-pinning + 离线采集；Time Dashboard 预警将超 OT / 日上限；ADP Absence 管 FMLA、州法、间歇假与复工；job costing 深度依赖 Workforce Suite/伙伴 |
| **Deputy** | Shift Offer / Shift Swap / Open shift（先到先得 + 审批）；stress profile 控每班/每周/每日上限、每周天数、班间最小休息，超限可 override；timesheet rounding + 休息自动扣；award interpretation 算 penalty/allowance；leave 含“休假中继续累计”；无 LOA case、无 job costing |
| **SAP SuccessFactors Time Tracking** | Time Valuation 是核心：time type group、溢价、跨午夜、valuation trace；overtime 计算/审批/上限 + time account；无排班、无 occurrence、无 GPS 防伪；LOA 非原生；成本中心随薪资分摊〔深度未证实〕 |

---

## 3. HR 套件与亚洲九家要点

| 产品 | 机制要点（只列差异） |
|---|---|
| **Paycom** | Web clock / 硬件 / IP 过滤 / geofence / 蓝牙 Microfence（约 30 英尺）；开放班次认领与互换，符合规则可自动批准；打卡时按 job/role/location 自动 labor allocation；多税辖区按比例分配；无原生 occurrence〔未证实罚则引擎〕 |
| **Paylocity** | 原生 attendance points，达阈值触发奖励/纪律；AI 排班建议 + 开放班次/换班，按资质、年龄、工时容量校验；班次 differential code 自动加价；timecard 审批直通 payroll |
| **Rippling** | Scheduling 独立产品：AI 生成、发布、换班/认领、手机确认，按 PTO 余额与资质排班；打卡支持 mobile/web/设备 + geolocation 校验；按工作地法规套 OT/休息规则；发薪前拦截重复/漏打卡与班次不匹配；项目工时 job code 审批；无 comp off、无积分 |
| **Zoho People** | **补签限额最完整**：事后 X 天、每周/月/薪期 X 次、禁未来日期、多级审批；shift pattern 按 group/location/dept/role 自动轮班，冲突报错；班次津贴按日费率；Kiosk 人脸 + 拍照比对标记异常；comp off 可按休息日/假日授予并设过期 |
| **BambooHR** | Time Clock + iPad Kiosk（按姓名）；移动端可强制 GPS、可关闭 web 打卡；内置美加州省 OT 规则或自定义日/周倍率，按 location 选规则；payroll 只取已审批工时，支持多 pay rate 与 shift differential；假期含结转、负余额豁免、跨年请求拆分；无排班、无积分 |
| **Personio** | clock in/out + OT 余额；OT 重算有硬截止（2025-11-01 后不回溯）；假期 entitlement/结转/负余额，无年中过期与 blackout 原生配置；无排班（靠 Planerio/Staffomatic），仅重复 work schedule；补签限额弱〔未证实〕 |
| **HiBob** | attendance entry（clock-in/out/break）+ attendance policy 定义 OT、休息扣减、审批人；日汇总输出 regular / OT / premium-eligible hours；周末倍率与 bank holiday premium 分开；项目/可计费工时走 API；无 roster、无积分、无围栏〔未证实〕 |
| **Darwinbox** | 移动 check-in + geotag/geofence + AI 人脸 + 一天多次 check-in + 语音 bot；规则化 rostering、shift pattern、多地点多班次、换班申请；OT/comp off 可设日/周/月/季上限，按最低工时授予；多国节假日、optional leave、absconding；补签走审批 |
| **Keka** | **adjustment（改日志）与 regularization（免罚）分离**，按次数/时间窗/累计分钟限额，超限升级多级审批；penalization 按迟到次数或累计小时，含宽限、每月免 N 次、可扣假期；OT fixed/flexible + App 审批；comp off 支持半日；shift pattern/rotation + Scheduler |
| **greytHR** | Geofence Auto Sign-in（进出园区自动签到）、Geo Mark、GPS Live Tracking（外勤需同意）；overstay 支持弹性班/24h 班超时；split shift、rest day override；OT policy 含阈值与 auto-grant OT/comp off，comp off 可半日/全日、设最低工时与过期；Shift Roster 管理员分配；印度 statutory payroll 联动 |

---

## 4. 能力矩阵（✓ 有 / △ 部分 / — 无 / ? 未证实）

| 能力 | UKG | Dayforce | ADP | Deputy | SAP SF | Paycom | Paylocity | Rippling | Zoho | Bamboo | Personio | HiBob | Darwinbox | Keka/greytHR |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A 异常积分/occurrence | ✓ | ✓ | ✓ | — | — | △ | ✓ | — | — | — | — | — | — | ✓ |
| B 换班/开放班次 | ✓ | ✓ | ✓ | ✓ | — | ✓ | ✓ | ✓ | △ | — | — | — | ✓ | △ |
| C 最小休息/连续天数 | ✓ | ✓ | ✓ | ✓ | △ | △ | ✓ | △ | — | — | — | — | △ | △ |
| D 离线打卡 | △ | △ | ✓ | △ | △ | △ | △ | △ | △ | △ | △ | ? | △ | △ |
| E 宽限/取整 | ✓ | ✓ | ✓ | ✓ | ✓ | △ | ✓ | △ | ✓ | ✓ | ? | △ | △ | ✓ |
| F 加班上限预警 | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | △ | △ | ✓ | ✓ |
| G LOA/间歇假/复工 | △ | ✓ | ✓ | △ | △ | ? | ? | — | — | — | — | — | △ | — |
| H 津贴/多倍率规则 | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | △ | ✓ | ✓ | △ | ✓ | ✓ | ✓ |
| I 工单/项目成本分摊 | ✓ | ✓ | △ | — | △ | ✓ | △ | ✓ | — | — | — | △ | ? | — |
| J 排班遵从/需求预测 | ✓ | ✓ | ✓ | △ | — | △ | ✓ | △ | — | — | — | — | △ | △ |
| K 连续算薪 | — | ✓ | — | — | — | — | — | — | — | — | — | — | — | — |

---

## 5. 与我们 Phase A 的差距（按优先级）

### P0：直接影响薪资准确性与合规，建议 Phase A 补

| # | 遗漏能力 | 头部依据 | 我们现状 | 建议落点 |
|---|---|---|---|---|
| G1 | **补签限额**（事后 N 天、每周期 N 次、累计 N 分钟、超限升级审批） | Zoho / Keka 最完整；中国产品普遍有次数限制 | 流程 5 有补签，但无任何限额 | `attendance_punch_rule` 增 `makeup_max_days_after / makeup_max_times_per_month / makeup_max_minutes / makeup_escalate_after` |
| G2 | **宽限期 + 取整口径** | UKG/ADP/Deputy/SAP 全部可配；我们只有 rounding mark/break | 有取整字段，无迟到/早退宽限；`late_minutes` 会放大争议 | `attendance_punch_rule` 增 `late_grace_minutes / early_grace_minutes / round_to_schedule` |
| G3 | **周期轮班模式**（四班三运转、做二休二、白夜休休） | Zoho shift pattern、Darwinbox rostering、Keka rotation、UKG schedule pattern | `employee_shift_assignment` 只有“星期掩码 + 生效区间”，表达不了按周期循环 | 新增 `attendance_shift_pattern`（`cycle_days`、`pattern_json`、`anchor_date`），由服务展开为 `attendance_schedule` |
| G4 | **离线打卡与同步冲突** | ADP 明确支持离线采集；Dayforce/Deputy 移动端可离线 | `attendance_punch_record` 无离线标记，弱网厂区/地下室会丢卡 | 增 `client_uuid`（幂等）、`is_offline`、`synced_at`、`device_fingerprint` |
| G5 | **打卡防作弊字段** | ADP geofence+IP、Paycom Microfence、Zoho 拍照比对；GPS 伪造检测〔多未证实〕 | 有 lat/lng、BSSID、device_id、raw_payload，无“是否模拟定位/照片/设备指纹” | 增 `is_mock_location`、`ip_address`、`photo_document_id`（复用 `person_document`） |
| G6 | **加班上限与预警**（中国 36h/月、日/周上限） | 五家 WFM 全部有 OT 上限与预警；Darwinbox 支持日/周/月/季 | `work_time_system` 只有阈值与倍率，无限额、无预警 | 增 `ot_cap_minutes_per_day/week/month/quarter`；`attendance_period_summary` 增 `ot_cap_exceeded` 标记，不硬阻断 |
| G7 | **班次/夜班津贴与薪资科目** | SAP Time Valuation、UKG Pay Rule、Paylocity differential、Zoho 日费率 | 只有 OT 倍率（1.5/2/3），无夜班/班次/岗位津贴 | `attendance_payroll_input_line` 增 `earning_code`（含 `NIGHT_SHIFT` / `SHIFT_ALLOWANCE` / `FULL_ATTENDANCE`）；津贴规则放 `attendance_work_time_system.allowance_rules` |

> G1–G7 都是**参数与字段级补充**，不改 22 个对象骨架，也不改 K1–K13。

### P1：Phase A+ / 与履约联动

| # | 能力 | 依据 | 说明 |
|---|---|---|---|
| G8 | 换班市场 / 开放班次 / 班次竞标 | UKG / Dayforce / Deputy / Paycom / Paylocity / Rippling / Darwinbox | 我们只预留 `source=SWAP`；建议 Phase A+ 做 `attendance_shift_swap` + `attendance_open_shift`，与履约的 `resource_availability` 对齐 |
| G9 | 异常积分 / occurrence | UKG / Paylocity / Keka | 迟到、no-show 累计计点并联动纪律；中国蓝领有用，但依赖员工关系流程，Phase B 更稳 |
| G10 | 排班遵从 / 实时出勤看板 | UKG / Dayforce / ADP / Paylocity | 依赖日结果实时化；先做 T+1 看板，Phase B 做实时 |
| G11 | 多法人/多地点节假日与周末规则 | Zoho / Darwinbox / BambooHR | 我们已有 `holiday_calendar.region_code` + year；需补“考勤组跨法人”校验规则 |
| G12 | 加班转调休的周期上限 | Darwinbox / Keka / greytHR | 我们有 `comp_time_ledger`，缺“季度/年度累计上限”与“到期前提醒”策略 |

### P2：明确后置或不做

| # | 能力 | 判断 |
|---|---|---|
| G13 | LOA 长病假/产假 case 管理、间歇假、复工 | 中国以 `absence_request` 按日/小时已能覆盖；case 管理与复工检查放 Phase C |
| G14 | 疲劳/最小休息/连续工作天数硬约束 | 中国非强制；作为排班校验的软警告（Phase B） |
| G15 | 需求预测排班、fair workweek 预测补偿 | 无业务量数据；已定 Phase C |
| G16 | 外协/派遣人员考勤 | 已定由履约 `time_entry` + `timesheet` 承载，不进考勤域（见跨域决策 S3） |
| G17 | 工单/项目成本分摊 | 与跨域决策 S4 一致；Phase A 只按人/部门，Phase B 加工单分摊行 |
| G18 | 连续算薪 / award interpretation / 指纹硬件 | 与中国薪资架构、法规不匹配；不做 |

---

## 6. 建议补充的最小集合（可直接回填 spec）

| 对象 | 新增字段/对象 | 对应差距 |
|---|---|---|
| `attendance_punch_rule` | `late_grace_minutes`、`early_grace_minutes`、`round_to_schedule`、`makeup_max_days_after`、`makeup_max_times_per_month`、`makeup_max_minutes`、`makeup_escalate_after` | G1 / G2 |
| `attendance_punch_record` | `client_uuid`、`is_offline`、`synced_at`、`device_fingerprint`、`is_mock_location`、`ip_address`、`photo_document_id` | G4 / G5 |
| `attendance_work_time_system` | `ot_cap_minutes_per_day/week/month/quarter`、`allowance_rules`（json） | G6 / G7 |
| `attendance_payroll_input_line` | `earning_code`（NORMAL / OT / NIGHT_SHIFT / SHIFT_ALLOWANCE / FULL_ATTENDANCE / LEAVE_DEDUCT） | G7 |
| 新对象 `attendance_shift_pattern` | `cycle_days`、`pattern_json`、`anchor_date`、`status` | G3 |

新增 schema 从 13 个变 14 个；`sync_schema --generate` 快照与枚举注册需同步（K13）。

---

## 7. 待验证

| # | 事项 | 方式 |
|---|---|---|
| V1 | 中国客户实际轮班制式（四班三运转/两班倒/做二休二）占比 | 访谈 3 家制造客户，决定 `attendance_shift_pattern` 是否 P0 |
| V2 | 补签限额的合理默认值（次数/分钟） | 参照 2 家中国产品后台默认值 |
| V3 | 夜班津贴是否按小时/班次/日 | 与薪资顾问确认科目定义 |
| V4 | 离线打卡的数据冲突率 | 选 1 个弱网厂区试点 1 个月 |
| V5 | 加班上限是预警还是阻断 | HR 合规确认（与跨域决策 V2 合并） |

---

## 8. 参考来源

- UKG：<https://communityfiles.ukg.com/support/KOL/onlinehelp81/Subsystems/Help-WAT/Content/Attendance/Attendance_policies.htm>；<https://www.ukg.com/learn/article-library/operations-leaders/how-workforce-management-software-supports-labor-law-compliance-practical-buyers-guide>
- Dayforce：<https://www.dayforce.com/how-we-help/dayforce/workforce-management-software/time-and-attendance-tracking>；<https://www.dayforce.com/how-we-help/dayforce/workforce-management-software/absence-management>；<https://www.dayforce.com/blog/real-time-payroll>
- ADP：<https://www.adp.com/what-we-offer/products/adp-workforce-now/workforce-management.aspx>；<https://www.adp.com/what-we-offer/benefits/benefits-administration/absence-management.aspx>
- Deputy：<https://help.deputy.com/hc/en-au/articles/4688698300687-Open-shifts>；<https://help.deputy.com/hc/en-au/articles/4658226793999-Set-up-stress-profiles-and-fatigue-management>；<https://www.deputy.com/au/award-interpretation>
- SAP：<https://www.sap.cn/products/hcm/employee-time-tracking-software.html>
- Paycom：<https://www.paycom.com/our-solution/time-and-attendance/>；<https://www.paycom.com/our-solution/labor-allocation/>
- Paylocity：<https://www.paylocity.com/our-products/time-and-labor/time-and-attendance/>
- Rippling：<https://www.rippling.com/products/hr/time-and-attendance-v2>
- Zoho：<https://www.zoho.com/people/help/v4/adminguide/user-shiftsettings.html>；<https://www.zoho.com/people/help/v4/adminguide/comp-off.html>
- BambooHR：<https://bamboohr.screenstepslive.com/m/78187/l/902238-overtime-rules>；<https://bamboohr.screenstepslive.com/m/78187/l/904250-time-tracking-settings>
- Personio：<https://support.personio.de/hc/en-us/articles/6619817395485-Frequently-Asked-Questions-Time-off-and-attendance>
- HiBob：<https://apidocs.hibob.com/docs/explore-attendance-api>
- Darwinbox：<https://darwinbox.com/ae/products/time-and-attendance>
- Keka：<https://help.keka.com/migrated/admin/setting-up-a-tracking-penalization-policy>；<https://help.keka.com/admin/admin-help/how-can-we-configure/edit-the-settings-of-attendance-regularization>
- greytHR：<https://www.greythr.com/help-admin/attendance-settings/define-comp-off-overtime-policy>

> 未证实项：UKG/ADP/Dayforce 的 GPS 伪造检测细节、Dayforce occurrence 官方文档、Personio 补签限额、HiBob 围栏能力、Darwinbox 外协考勤；均已在上文标注，不单独作为决策依据。