# 其他头部福利产品深研：一体化 HCM / 福利专用平台 / SMB 捆绑 / PEO / 中国本土

> v1.0 · 2026-12-12 · 性质：**研究稿（只做现状盘点与 B5 增量判断，不落码）**
> 状态：研究稿
> 上游：
> - [Oracle Fusion Benefits 深研](research-fusion-benefits-2026-12-12.md)
> - [SAP 福利深研](research-sap-benefits-2026-12-12.md)
> - [Workday Benefits 深研](research-workday-benefits-2026-12-12.md)（§10.4 B5 定案 D1–D8）
> - [B5 P0 实现规格](spec-hcm-benefits-b5-2026-12-12.md)
> - [B1 薪酬规格](spec-hcm-payroll-b1-2026-12-12.md)
> 边界：只研究「计划配置 / 资格 / 费率与保额 / 参保 / 缴费进薪资」五段；不含计税引擎、社保计算、承运商运营与保险经纪业务。
> 资料限制：ADP developers、Dayforce 帮助中心为登录/SAP 型站点，无法抓取正文；本文以厂商公开产品页 + 上市公司 10-K + 客户自建福利站点（真实配置结果）为主，二手来源均标注，未证实项集中列 §11。

---

## 0. 结论先行

| 产品 | 路线 | 可借鉴机制 | 对 B5 的结论 |
|---|---|---|---|
| ADP Workforce Now | 一体化 HCM（薪资为核） | 资格分类（eligibility class）→ 计划可及性；deduction 的 **start / change / stop** 三段指令；福利参保产生的扣款在薪资侧**只读** | B5「资格纯函数 + 缴费单向下沉」成立；但需显式「扣款起止期」语义 |
| Ceridian Dayforce | 一体化 HCM（WFM 为核） | **只展示有资格的计划**（资格预过滤发生在 UI 之前）；引导式比选 | 与 B5 D1（单规则组）一致，资格评估必须可在无 IO 下复算 |
| UKG Pro Benefits | 一体化 HCM（多地点复杂用工） | 资格组 + **coverage tier** + 雇主/雇员缴费规则 + **waived coverage 规则** + QLE 截止日与文档要求 | 与 B5 D2（一人一组）、D6（WAIVED 一等状态）一致；tier 需显式 |
| Benefitfocus Benefitplace | 福利专用平台（+险企侧） | 以 **plan year** 为中心的年度配置；web + 文件双通道参保；**eBilling** 把参保与账单同步 | B5 缺 plan year 锚点，建议 P0 补 |
| Businessolver | 福利专用平台 | 「建年度 → 导资格 → 载计划设计 → 映射承运商 → 配沟通 → 开放 → 监控」流水线；规则可配置 | B5 需要等价的年度启航顺序（P1 工作流） |
| bswift | 福利专用平台（exchange） | 生活事件与**证明材料清单**绑定，31 天窗口 | 事件白名单应带 `document_required` |
| Gusto | SMB 捆绑（薪资+福利） | **承运商是状态真源**：承运商处理并生效后才起扣，滞后则做扣款修正 | B5 无承运商，不可照抄；但要把「生效 ≠ 起扣」表达出来 |
| TriNet | PEO 共同雇佣 | 计划由 **PEO 主办（master plan）**，plan sponsor ≠ 雇主实体 | 多法人/集团场景需 `legal_entity_id` 字段位 |
| 北森 iTalentX | 中国一体化 HR SaaS | 300+ 城市社保规则库；社保个税与算薪同体系 | 社保计算留在薪资侧，B5 只引用参保城市 |
| 薪人薪事 | 中国一体化 HR SaaS | 年度调基提醒 + **自动补差进入下月薪资** | 补差是「未来周期」写入，与 B1 门禁相容，但必须写进规则 |
| 盖雅工场 | 中国 WFM+薪酬 | 自定义社保公积金缴纳规则，自动算缴费与**补缴**；计薪日历与考勤区间解耦 | 补缴/补差是薪资侧能力，B5 只提供金额与归属期 |
| 关爱通 / 最福利 / 宜员 | 中国弹性福利平台 | 积分账户 + 福利商城 + 按部门/职级/司龄差异化预算 + 家属共享 | 明确非目标；资格条件行可复用（未来 P2） |

三条跨路线结论：

1. **模型级判断：无返工。** 所有路线都把「计划设计（费率 × 保额）」与「个人选择（参保）」彻底分离，B5 的 13 表映射成立；差异集中在两个 B5 目前**隐含表达**的语义上（见 2、3）。
2. **B5 缺两个显式锚点：plan year（保障年度）与 coverage tier（保障档位）。** 二者在 11 个产品里全部存在；B5 现用「费率生效日 + 家属行」间接表达，跨年调价与家庭档定价会失真（§8 I1/I2）。
3. **中国本土把社保公积金当薪资侧能力**（城市政策库 + 年度调基 + 补差），与 B5「不做社保计算」一致；但「补差只能写入未来 OPEN 周期」必须显式成文，否则与 B1 的 `PAYROLL_PERIOD_LOCKED` 门禁硬冲突（§8 I6）。

---

## 1. 研究范围与方法

**选样标准**：① 与 B5 同段位（配置/资格/费率/参保/缴费）；② 代表一种**不同架构范式**，而非同范式换皮；③ 有可公开核验的资料。

| 路线 | 产品 | 为什么选它 |
|---|---|---|
| A 一体化 HCM | ADP Workforce Now、Dayforce、UKG Pro | 美国中大型市场三强，福利是 HCM 子模块 |
| B 福利专用平台 | Benefitfocus、Businessolver、bswift | 福利独立建站，年度运营最重 |
| C SMB 捆绑 | Gusto | 薪资+福利同栈，承运商深度耦合 |
| D PEO | TriNet | 雇主实体与计划主办方分离的极端形态 |
| E 中国本土 | 北森、薪人薪事、盖雅 | 社保公积金属地化 + 薪税一体 |
| F 中国弹性福利 | 关爱通、最福利、宜员 | 积分/商城/预算差异化 |

**方法**：厂商产品页取机制名词；10-K / SEC 文件取架构事实（PEO、eBilling）；客户自建福利站点取「真实配置结果」（等待期、31 天窗口、tier 价格表）。**未覆盖**：Mercer / Aon / WTW 经纪咨询侧、Zenefits / Justworks / Rippling（与 Gusto 同范式，未单独取证）、保险承运商核心系统。

---

## 2. 路线 A：一体化 HCM

### 2.1 共性机制（三家的最小公分母）

| 机制 | ADP | Dayforce | UKG Pro |
|---|---|---|---|
| 资格分组 | eligibility class（分类码） | eligibility rules | eligibility groups |
| 保障档位 | coverage level | coverage level | coverage tier |
| 费率 | rate table（按档位 × 频次） | rate table | premium rate table |
| 雇主分摊 | employer contribution / match | employer contribution | employer-match computation |
| 放弃参保 | waived | waived | **waived coverage rules** |
| 生活事件 | QLE + 31 天窗口 | life event | life event + 文档要求 |
| 证据 | EOI | EOI | EOI + dependent verification |
| 薪资联动 | deduction code（start/change/stop） | pay component | deduction / pay code |

> UKG 一行含「waived coverage rules」「QLE 文档要求」来自第三方实施顾问总结（[predictivehr](https://predictivehr.com/blog/ukg-benefits-administration-before-open-enrollment/)），非官方文档，标为二手。

### 2.2 三家差异（决定 B5 该抄谁）

- **ADP**：薪资是核，福利参保产生的 deduction 在薪资 API 侧**只读**，直到显式 suspend；扣款生命周期是 `start / change / stop` 三段带生效日的指令（[开发者指南](https://developers.adp.com/guides/api-guides/deduction-instruction-guide-for-adp-workforce-now-next-gen---may-2021)）。→ **启示**：福利→薪资是「一次性写入 + 之后冻结」的单向流，与 B1 导出后冻结、B5 快照不改历史完全同构。
- **Dayforce**：把「只展示有资格的计划」写进产品承诺（[产品页](https://www.dayforce.com/how-we-help/dayforce/hrm-software/employee-benefits-management)）。→ **启示**：资格评估必须能在**无 IO** 下对「人 × 计划」批量复算，否则 UI 预过滤会变成 N+1 查询；B5 的 `evaluate_profile()` 纯函数 + `build_context()` 分离正是此意。
- **UKG**：面向多地点、多班次、多用工类型的复杂组织，规则面最宽（雇主匹配、waived 规则、文档）。→ **启示**：规则面宽 ≠ 需要表达式引擎；UKG 仍以「组 + 参数化规则」表达，佐证 B5 不做 SAP 式规则语言（D2 定案）。

### 2.3 对 B5 的读法

「资格分类（class）/ 资格组（group）/ 资格规则（rules）」是同一概念的三种叫法，**行业最小公分母是「命名分组 + 组内条件」**，不是「表达式」。B5 的 D1（单规则组 + 条件行 any/all）+ D2（一人一组）落在公分母上，不需升级为多 profile 叠加。

---

## 3. 路线 B：福利专用平台

### 3.1 年度流水线（福利专用平台的核心差异）

福利独立建站的厂商，产品叙事都以 **plan year（保障年度）** 为轴：建年度 → 导入资格 → 载计划设计（medical/dental/vision/life）→ 配 HSA/FSA 限额与雇主供款 → 映射承运商 → 配沟通与提醒 → 开放参保 → 看板监控（谁没开始、谁卡在依赖验证）。

> 该流水线顺序取自 Businessolver 第三方功能综述（[software.informer](https://businessolver.software.informer.com/)），属二手；厂商侧只公开「configurable / rules-based / single-source」（[官网](https://businessolver.com/benefits-technology/)）。

**对 B5 的意义**：B5 的 `enrollment_windows` 只表达「什么时候能选」，没有表达「这次参保属于哪一年、用哪一年的费率与限额」。缺年度锚点导致的典型问题：跨年调价、开放期跨年、限额（HSA/FSA 类）按年重置都无法回答「哪一年」。

### 3.2 承运商与账单

Benefitfocus 的差异点是**险企侧**：Benefitplace 同时服务雇主与健康计划，提供 web + 文件双通道参保，并用 **eBilling** 同步参保与账单（会员数据 ↔ 发票）（[产品页](https://www.benefitfocus.com/health-plan-solutions)、[10-K](https://www.sec.gov/Archives/edgar/data/1576169/000119312516478532/d52297d10k.htm)）。

**对 B5 的意义**：对账（参保人数 × 费率 ↔ 承运商发票）在海外是刚需，在国内由 HR/经纪线下完成。B5 **不建承运商与账单对象**（非目标），但 `benefit_contributions.calc_snapshot_json` + `source_id` 已足以让未来做「参保台账导出」而无需改表 —— 这是把对账能力留在数据层、不留在流程层。

### 3.3 证据与文档

bswift 系列客户站点把生活事件与**证明材料**逐项绑定（结婚证、出生证明、离婚判决、死亡证明…），并统一「事件后 31 天内办理，否则等下一个开放季」（[life events](https://learn.bswift.com/benefityourliferesources-fulltime/life-events)、[new hire](https://learn.bswift.com/broadridge/new-hire)）。

**对 B5 的意义**：EOI 在 B5 定案为 P2 是对的，但**「该事件是否必须上传材料」是 P0 就能表达的布尔语义**；否则 P1 加证据对象要回改事件表结构（§8 I5）。

---

## 4. 路线 C：SMB 捆绑（Gusto）

SMB 路线的核心事实：**承运商是状态真源**。Gusto 帮助中心写明：员工在 Gusto 参保后，扣款在**承运商处理完成且保障生效之后**才开始；若承运商在生效后才确认，Gusto 会做**扣款修正**（[管理福利](https://support.gusto.com/article/220721164658117/Guide-to-managing-benefits-with-gusto)）；等待期选项直接来自承运商提供集合（[设置健康福利](https://support.gusto.com/article/106622032100000/set-up-and-manage-health-benefits-for-your-team-in-gusto)）。

**对 B5 的意义（反面教材）**：

- B5 平台内**没有承运商实体**，不能把「参保状态」寄托给外部确认，否则状态机永远停在中间态。
- 但「保障生效日 ≠ 扣款起始期」是真实业务事实（中国体现在：当月 15 日入职、次月生效、当月工资是否扣）。B5 若把缴费期默认等于保障生效期，会在跨月入职/离职场景产生少扣或多扣，且**事后只能靠 arrears 补**（B5 定案 arrears 为 P2）→ 必须 P0 就把「扣款起止期」建成显式字段（§8 I3）。

---

## 5. 路线 D：PEO 共同雇佣（TriNet）

TriNet 的 10-K 明确：PEO 以**共同雇佣**模式运作，由 PEO 主办员工福利计划（PEO-sponsored plan offerings），雇主与 PEO 之间按合同划分责任（[10-K](https://www.sec.gov/Archives/edgar/data/937098/000093709825000016/tnet-20241231.htm)）。

**架构启示（两条，均指向「计划的归属主体」）**：

1. **plan sponsor ≠ 雇主实体**。计划的法定主办方可以不是发薪法人。B5 现设计把计划挂在 `tenant` 下，等于假设「一个租户 = 一个计划主办方」。国内集团多法人共用一个福利计划（或反之，同租户不同法人不同计划集）时无法表达。
2. **参保人 × 计划的授权关系由合同定义**，不是由组织架构自动推导。这反向支持 B5 的「组互斥 + 显式资格」：不做隐式继承。

结论：P0 只加 `legal_entity_id`（可空）字段位，不建 PEO / 多主办方模型（§8 I4）。

---

## 6. 路线 E/F：中国本土

### 6.1 社保公积金四件事（薪资侧）

| 能力 | 北森 | 薪人薪事 | 盖雅 |
|---|---|---|---|
| 城市政策库 | 300+ 城市社保规则（[产品页](https://www.beisen.com/product/corehr1/)） | 300+ 城市基数范围与比例（[博客](https://blog.xinrenxinshi.com/a/xin-chou-he-suan-9330.html)） | 自定义缴纳规则（[薪酬云](https://www.gaiaworks.cn/solution/payroll.html)） |
| 基数上下限 | 合规校验 | 基数可关联基本工资 | 规则内校验 |
| 年度调基 | 属地规则调整 | 7 月提醒 + **自动补差进下月** | 自动算缴费与**补缴** |
| 申报缴款 | 直连税局 | 一键报税 | 打通税局客户端 |

> 三家均为厂商自述；细节以厂商博客为准，未逐条核验官方文档。

**与 B5 的关系**：社保计算（比例、基数、补差）**全部留在薪资侧**，B5 只提供「参保城市引用 + 金额 + 归属期」。这与 B1 决策 Q7「只做字段与 profile，不做计算」完全一致，不需要改。

**但补差路径需要成文**：薪人薪事「补差进入下月薪资」= 写入**未来 OPEN 周期**。B1 已有 `_assert_period_editable()` 拦截 LOCKED/EXPORTED/CLOSED 区间；B5 缴费若允许回写历史周期，会在服务层直接抛 `PAYROLL_PERIOD_LOCKED`。因此 B5 规格必须写死「arrears 只能归属未来未锁定周期」，否则 P2 做 arrears 时会推翻 B1 门禁（§8 I6）。

### 6.2 弹性福利（积分 / 商城）

关爱通、最福利、宜员的做法一致：企业把福利预算转成**积分**，员工在商城兑换；预算可按**部门 / 职级 / 司龄**差异化下发（[关爱通](https://cardmall-online.guanaitong.com/index/introduction)、[最福利](https://www.zuifuli.com/h5/)、[宜员](https://www.yiyuangroup.com/blog-article/jc7xtp0tm8fv)）。

**对 B5 的两点价值**：

1. **资格模型的复用例证**：差异化预算的维度（部门/职级/司龄）与 B5 条件行（`employment_type` / `job_grade` / 服务年限）同构 —— 未来做积分不需要新资格引擎，只需新发放对象。
2. **边界确认**：积分 ≠ 工资项。积分发放不产生税前列支，也不进 `attendance_payroll_input_lines`；B5 保持非目标（§10 非目标已有弹性商城），本次不扩。

### 6.3 中国福利的「非社保」部分

补充医疗（团险）、体检、年节礼品、EAP、餐补/交通/通讯补贴在国内普遍由**福利平台或供应商**承接，HR 系统只做「预算 + 名单 + 发票」。这类支出多数以**费用报销或补贴**入账，不是保险合同。B5 的 `benefit_plans` 若强绑「保险计划」语义会不匹配；应保持「计划 = 可参保的福利单元」，险种只是其中一个 `benefit_type`（P0 不建险种对象，用枚举 + 自由字段即可）。

---

## 7. 横向对照

| 维度 | ADP | Dayforce | UKG | Benefitfocus | Businessolver | bswift | Gusto | TriNet | 北森/薪人薪事/盖雅 |
|---|---|---|---|---|---|---|---|---|---|
| 资格表达 | class | rules | group | 规则 + 文件导入 | 规则 | 规则 | 承运商 + 等待期 | PEO 统一 | 社保方案分组 |
| 档位（tier） | 有 | 有 | 有 | 有 | 有 | 有 | 有 | 有 | 社保基数档 |
| 年度锚点 | 计划年 | 计划年 | 计划年 | **plan year 为轴** | **plan year 为轴** | plan year | 保单年 | 计划年 | 自然年 + 7 月调基 |
| 费率来源 | rate table | rate table | rate table | 计划设计 | 计划设计 | 计划设计 | 承运商 | master plan | 社保规则库 |
| 状态真源 | 平台 | 平台 | 平台 | 平台 | 平台 | 平台 | **承运商** | PEO | 社保局 / 平台 |
| 生活事件 | QLE 31 天 | life event | QLE + 文档 | 事件 + 文件 | 事件 + 文档 | 事件 + 文档清单 | 承运商规则 | PEO 规则 | 线下为主 |
| 薪资联动 | deduction 三段 | pay component | deduction | 出文件 | 出文件 | 出文件 | 自动扣款 | PEO 代发 | 薪税一体 |
| 雇主成本 | 有 | 有 | 有 | 有 | 有 | 有 | 有 | PEO 承担 | 社保企业部分 |
| 对账/账单 | 有 | 有 | 有 | **eBilling** | 有 | 有 | 承运商对账 | PEO | 线下 |

---

## 8. 对 B5 的增量建议（I1–I8）

> 级别：**P0** = 落码前改 spec；**P1** = 首个迭代后补；**P2** = 预留字段位，不实现。

| # | 建议 | 依据 | 级别 | 落点 |
|---|---|---|---|---|
| I1 | 新增 `benefit_plan_years`（plan_id, year, coverage_start/end, status）作为费率 / 保额 / 开放期的归属年 | Benefitfocus / Businessolver 均以 plan year 为轴；三家 HCM 都有计划年 | **P0** | spec §2 表数 13 → 14；T1 增表；`rates/coverage_rules/enrollment_windows` 增 `plan_year_id` |
| I2 | `benefit_enrollments` 增 `coverage_tier`（`EE_ONLY` / `EE_SPOUSE` / `EE_CHILDREN` / `FAMILY`），费率按 tier 定价，家属行只做一致性校验 | ADP coverage level / UKG coverage tier / Benefitfocus 档位价表 | **P0** | spec §2 enrollments 增列 + §3 参保校验函数 + §7 验收增「tier 与家属行一致」 |
| I3 | `benefit_enrollments` 增 `deduction_start_period_id` / `deduction_end_period_id`（可空，引用 `payroll_periods`），分离「保障生效」与「起扣」 | Gusto「承运商生效后才起扣 + 修正」；ADP deduction start/change/stop | **P0**（字段位 + 校验）/ P1（自动推导） | spec §2 + §3 `resolve_deduction_periods()` |
| I4 | `benefit_plans` / `benefit_groups` 增 `legal_entity_id`（可空） | TriNet PEO：plan sponsor ≠ 雇主；国内集团多法人 | **P0**（字段位）/ P2（差异化计划集） | spec §2 + §11 判定表 |
| I5 | 事件表增 `document_required`（默认 0）；P1 再建证据对象 | bswift 生活事件与材料清单逐项绑定 | **P0**（布尔）/ P1（证据表） | spec §2 事件表 |
| I6 | 写死「arrears / 补差只能归属**未来 OPEN** 周期」，复用 `BENEFIT_PERIOD_NOT_OPEN` | 薪人薪事「补差进下月」；B1 `_assert_period_editable` | **P0**（规则） | spec §4 增 L7；§3 缴费函数前置校验 |
| I7 | 承运商确认状态不建对象，P2 仅预留 `external_status` / `carrier_confirmed_at` | Gusto 承运商为真源，B5 无承运商 | P2 | spec §10 非目标 + §2 预留列（不落码） |
| I8 | 弹性积分 / 福利商城保持非目标；仅记录「积分 ≠ 工资项」判定 | 关爱通 / 最福利 / 宜员 | 非目标 | spec §10 非目标补一句 |

**I1 与 I2 是对已提交 spec 的实质修订（13 → 14 表、enrollments 增列）**；若采纳，必须先改 [spec §0 C1 / §2 / §7](spec-hcm-benefits-b5-2026-12-12.md) 再落码，避免 T1 建表后回改。I3–I6 属「加字段位 + 加规则」，可在 T1 迁移前一并合入。

---

## 9. 与已定案 D1–D8 的冲突检查

| 定案 | 内容 | 本次研究是否推翻 | 说明 |
|---|---|---|---|
| D1 | 单规则组 + 条件行 any/all | 否 | ADP class / UKG group 同构；Dayforce rules 仍非表达式引擎 |
| D2 | 组互斥（一人一组） | 否 | 所有路线均假设「同一时点单一参保集」；PEO 仍以合同收敛到一套计划 |
| D3 | 部分期折算归薪资侧 | 否 | 无产品在福利侧做按日折算；中国补差亦在薪资侧 |
| D4 | COMPOSITE + 分档 + 取整 | 否 | 三家 HCM 均为 rate table + 档位价；tier（I2）是补充而非替代 |
| D5 | 事件可变更集合显式白名单 | 否 | bswift 事件清单天然是白名单 + 材料要求 |
| D6 | `WAIVED` / 只读 `AUTO_ENROLLED` 一等状态 | 否 | UKG「waived coverage rules」直接佐证 |
| D7 | `benefit_pay_basis` 显式薪资口径 | 否 | 无产品把口径藏在计算中；均为显式 pay basis / pay period |
| D8 | arrears / EOI / 外部薪资 P2，P0 留字段位 | 否（加强） | I5/I6 正是「P0 留语义、P2 落实现」 |

**结论**：D1–D8 无一条被推翻；I1–I6 是在既有定案上补「显式锚点」，不改机制。

---

## 10. 实施陷阱（按踩坑概率排序）

1. **用「家属行数」代替 coverage tier**：FAMILY 档费率通常不等于「员工 + 配偶 + 子女」三项相加；险种（如配偶不保 dental）也无法用行数表达。
2. **没有 plan year**：跨年开放季、年度限额重置、跨年费率版本全部无锚点，最终会在 `enrollment_windows` 上堆日期补丁。
3. **把起扣日等同保障生效日**：跨月入职/离职、承运商滞后、试用期后补缴都会错，且事后只能 arrears 补。
4. **arrears 回写已导出周期**：直接撞 B1 `PAYROLL_PERIOD_LOCKED`；正确路径是归属未来 OPEN 周期。
5. **资格表达式化**（抄 SAP）：配置不可测、不可解释，UI 预过滤无法复算，最终退化为硬编码。
6. **用 tenant 代替雇主实体**：多法人集团无法差异化计划集；PEO/共保模式无法表达。
7. **把「计划」硬绑保险语义**：国内补充医疗/体检/年节福利并非保险合同，模型会扭曲（用 `benefit_type` 枚举 + 自由字段兜住）。

---

## 11. 未证实项与资料缺口

| # | 项 | 状态 |
|---|---|---|
| U1 | ADP 资格分类（eligibility class）的具体判定字段与优先级 | 未证实：开发者文档为登录/SAP 站点，仅有 deduction 指南摘要 |
| U2 | Dayforce 费率表是否支持 composite / 分档 / min-max | 未证实：产品页仅称「forecasting and adjusting plans」 |
| U3 | UKG waived coverage rules 的具体规则粒度 | 二手（实施顾问总结），无官方文档 |
| U4 | Benefitfocus eBilling 的账单口径（按人头 / 按险种） | 未证实：10-K 仅述「同步参保与账单」 |
| U5 | Businessolver 年度流水线顺序 | 二手（第三方软件目录），厂商未公开步骤名 |
| U6 | Gusto 扣款修正的账务处理（补扣 / 退补） | 帮助中心只说「apply deduction corrections」，未述算法 |
| U7 | 北森 / 薪人薪事 / 盖雅社保规则库的更新时效与责任划分 | 厂商自述，无第三方审计 |
| U8 | 中国弹性福利平台的税务处理（发票 / 个税） | 未证实：厂商称「合规税务优化」，无细则 |

---

## 12. 参考来源

**一体化 HCM**

- [Dayforce — Employee Benefits Management](https://www.dayforce.com/how-we-help/dayforce/hrm-software/employee-benefits-management)
- [UKG Pro Benefits（产品页）](https://www.ukg.com/learn/resources/product-info/ukg-pro-benefits-draft)
- [UKG Pro Benefits Hub](https://www.ukg.com/resources/product-info/ukg-pro-benefits-hub)
- [UKG — Open Enrollment 2027 指南](https://www.ukg.com/blog/hr-leaders/open-enrollment-2027-hr-tips-smarter-simpler-season)
- [PredictiveHR — UKG Benefits 实施清单（二手）](https://predictivehr.com/blog/ukg-benefits-administration-before-open-enrollment/)
- [ADP — Deduction Instruction Guide（Next Gen）](https://developers.adp.com/guides/api-guides/deduction-instruction-guide-for-adp-workforce-now-next-gen---may-2021)
- [ADP — 2026 福利管理软件横向（含 Benefitfocus 能力清单）](https://www.adp.com/resources/articles-and-insights/articles/b/best-employee-benefits-administration-software.aspx)
- [Bindbee — 向 ADP Workforce Now 写 deduction / earning（二手开发者博客）](https://bindbee.dev/blog/write-earnings-deductions-adp-workforce-now)

**福利专用平台**

- [Benefitfocus — Health Plan Solutions（Benefitplace）](https://www.benefitfocus.com/health-plan-solutions)
- [Benefitfocus — 10-K（eBilling & Payment）](https://www.sec.gov/Archives/edgar/data/1576169/000119312516478532/d52297d10k.htm)
- [Businessolver — Benefits Technology](https://businessolver.com/benefits-technology/)
- [Businessolver 功能综述（二手）](https://businessolver.software.informer.com/)
- [bswift — Life Events（客户站点）](https://learn.bswift.com/benefityourliferesources-fulltime/life-events)
- [bswift — New Hire Enrollment（客户站点）](https://learn.bswift.com/broadridge/new-hire)

**SMB / PEO**

- [Gusto — 管理福利与扣款](https://support.gusto.com/article/220721164658117/Guide-to-managing-benefits-with-gusto)
- [Gusto — 设置健康福利（等待期）](https://support.gusto.com/article/106622032100000/set-up-and-manage-health-benefits-for-your-team-in-gusto)
- [Gusto — Benefits 产品页](https://gusto.com/product/benefits)
- [TriNet — 10-K（PEO 共同雇佣）](https://www.sec.gov/Archives/edgar/data/937098/000093709825000016/tnet-20241231.htm)

**中国本土**

- [北森 — 核心人力（薪酬 / 社保）](https://www.beisen.com/product/corehr1/)
- [北森 — 社保个税模块说明](https://www.beisen.com/res/3345.html)
- [薪人薪事 — 一键算薪与社保补差](https://blog.xinrenxinshi.com/a/xin-chou-he-suan-9330.html)
- [薪人薪事 — 社保公积金对接](https://blog.xinrenxinshi.com/a/she-bao-gong-ji-9207.html)
- [盖雅工场 — 薪酬云（自定义社保规则 / 补缴）](https://www.gaiaworks.cn/solution/payroll.html)
- [盖雅工场 — HRSSC（社保公积金、福利管理）](https://www.gaiaworks.cn/gaia-hrssc.html)
- [中智关爱通 — 弹性福利平台](https://cardmall-online.guanaitong.com/index/introduction)
- [最福利 — 积分福利平台](https://www.zuifuli.com/h5/)
- [宜员科技 — 弹性福利平台](https://www.yiyuangroup.com/blog-article/jc7xtp0tm8fv)
- [CDP — 一站式福利生态案例](https://www.cdpgroupltd.com/en/archives/6925)