# 零售日结对账头部产品研究（第四轮）：日结边界 / 现金口径 / 差异审批 / 在途交易 / 外部对账

> 日期：2026-12-14 ｜ 服务于 [spec-retail-module-scope-2026-12-13.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-retail-module-scope-2026-12-13.md) v0.21（R6 实现契约 §12.7.11）
> 目的：只回答 R6 的 9 条待裁决（日结边界、期望/声明口径、与班次关账的分工、盲关补录、差异审批、迟到交易载体、现金溢短边界、重开与幂等、外部渠道对账），不重复前三轮的商品 / 促销 / 支付方式 / 交易上传综述。
> 置信度口径：**高** = 厂商官方文档原文；**中** = 官方帮助中心 / 开发者文档可推；**低** = 第三方资料或推断。文中「【推】」= 本人推断，非厂商文档。

---

## 0. 结论先行（10 条可落地结论）

| # | 结论 | 置信度 | spec 落点 |
|---|---|---|---|
| 1 | 头部产品把「门店日结」定义为**营业日的 tender 对账 + 关账锁定**，不是财务期间关账；财务过账、总账期间是另一层 | 高 | D-R62 / §12.7.11 A |
| 2 | 日结前**所有收银机 / 班次必须结束**；Oracle 明确「All registers must be closed」，D365 以 Close shift 为前置，思迅要求先完成对账才能开班次 | 高 | D-R63 |
| 3 | 「钱箱盘点」与「营业款申报」是两件事：Xstore 数钱箱（含备用金）后给建议缴存额；D365 的 tender declaration 是「钱箱里现有的钱」；国内「营业款对账」比的是应缴 / 实缴 | 高 | D-R60 / D-R61 |
| 4 | 我们的现金口径必须**只保留一个差**：日结现金差异 = Σ 钱箱溢短；日结里把「实点 − 备用金」当现金声明，期望侧只放支付行现金净额 | 高（机制）/中（具体公式） | D-R60 / D-R61 |
| 5 | 在途 / 未同步交易会直接算错日结金额：Xstore 要求离线单审阅后才能关店，D365 关班时警告离线库未同步，Toast 建议断网期间不要关账 | 高 | D-R65 |
| 6 | 差异处理是**阈值 + 原因 + 审批**，不是自动调账：D365 按 tender 调整并写备注，Xstore 必须选差异原因码，国内产品走店长授权 / 长短款报表 | 高 | D-R66 |
| 7 | 外部渠道对账是**T+1 异步**：微信交易账单上午 10 点后可申请、可查前三个月、下载链接 5 分钟内签名、需校验 hash；支付宝走对账中心；单边账是事后差错处理 | 高 | D-R62 |
| 8 | 「反结账 / 重开日结」在头部产品里存在但都是高风险操作：银豹可反结账并复用单据、有赞限 24 小时内、美团必须记录操作人与原因 | 高 | D-R67 |
| 9 | 抹零与退款必须能在日结报表里**定位到单据**：思迅明确「差异能定位到单据，哪一单多收、哪一单退款、哪一笔抹零」，Shopify 的现金报表把退款从 gross 扣成 net | 高 | D-R69 |
| 10 | 日结重复执行必须幂等：头部按班次 / 营业日结算，重复计算不重复过账；我们的载体是 `(store_id, business_date)` 唯一 + `tasks.origin_key` | 中（厂商细节）/高（机制） | D-R68 |

---

## 1. 日结在头部产品中的位置

| 产品 | 事实 | 来源 | 置信度 |
|---|---|---|---|
| Oracle Xstore | Store Close 是独立流程：清日数据、接收总部下载、清旧数据、跑报表；**所有 register 必须先关闭**；按配置还要求所有 till 已对账、所有 retail period 已结束 | [Store Open and Close](http://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/25.0/rpxug/store-open-and-close.htm) | 高 |
| Oracle Xstore | Store Close 与 Register Reconciliation 可以分离（register accountability 配置）：对账不是关店的强制前置，但关店会检查未对账的 retail period | [24/7 Store Environment](http://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/21.0/rpxmo/24-7-trading-environment.htm) | 高 |
| D365 Commerce | POS 的 end-of-day 包含 tender declaration、blind close shift、reconcile shift、close shift；财务信息再由总部 statement posting 过账，**trickle feed 把交易过账与财务过账分开** | [Financial reconciliation](https://learn.microsoft.com/en-us/dynamics365/commerce/fin-recon) | 高 |
| D365 Commerce | 报表 / 结算可按「工作日结束时间」而不是自然日切分；跨午夜交易可归同一营业日 | [Retail statements](https://learn.microsoft.com/zh-cn/dynamics365/commerce/retail-statements) | 高 |
| SAP | Omni Sales Transfer & Audit 的定位是「校验交易完整性 → 审计 → 财务与库存过账」，是销售审计层，不是门店收银界面 | [SAP Retail Store Next gen Store Operations](https://assets.dm.ux.sap.com/webinars/za-sap-picknpay-virtual-strategy-session/pdfs/day_2_session_3_sap_retail_store_pnp.pdf) | 中 |
| SAP | Omni Sales Transfer Audit 用规则集做完整性 / 准确性校验，输出错误可视化与更正跟踪，强调审计可追责 | [SAP DATARetail Series](https://assets.dm.ux.sap.com/dataretail/pdfs/oms_dataeetail_sept_2024.pdf) | 中 |

**结论**：日结是**门店营业日的事实冻结**，上游是交易 / 支付 / 班次，下游才是财务过账。我们不应在 R6 里造总账分录或财务期间，和 D-R9 / §9 风险 4 一致。

---

## 2. 现金口径：钱箱盘点 vs 营业款缴款

| 产品 | 事实 | 来源 | 置信度 |
|---|---|---|---|
| Oracle Xstore | 关 register 时逐 tender 组数钱：现金按面额数，信用卡只数笔数与金额；某组不平会提示「重新数」或「接受并继续关账」；按配置给出建议缴存额；不平必须选原因码并填备注 | [Register Open and Close](https://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/23.0/rpxmg/register-open-and-close.htm) ｜ [Closing the Register](http://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/21.0/rpxmg/closing-register.htm) ｜ [Register Open and Close 24.0](https://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/24.0/rpxmo/register-open-and-close.htm) | 高 |
| Oracle Xstore | Till Audit 可随时在开班清点后、关班清点前执行，系统显示该 tender 的 over/short；till 不必取出 | [Till Management](https://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/22.0/rpxmo/till-management.htm) | 高 |
| D365 Commerce | Tender declaration 的金额 = **当前钱箱里的总金额**，与 shift 的 expected amount 比较得到 overage / shortage；关班按 tender 调整并写备注 | [Shift and cash drawer management](https://learn.microsoft.com/en-au/dynamics365/commerce/shift-drawer-management) ｜ [Financial reconciliation](https://learn.microsoft.com/en-us/dynamics365/commerce/fin-recon) | 高 |
| D365 Commerce | 门店结算配置里 `Tender declaration calculation` 决定多次声明是「累加」还是「取最后一次」；`Rounding` 指定舍入差异过账科目；还有差异阈值 | [Store configurations for Retail statements](https://learn.microsoft.com/en-us/dynamics365/commerce/tasks/store-configurations-retail-statements) | 高 |
| Shopify POS | Cash tracking session 记录开班 float、关班 counted、系统 expected，分别给出 **discrepancy at start / at end**；支持 Add cash / Remove cash；一个设备同时只有一个 open session | [Tracking sales in Shopify POS](https://help.shopify.com/en/manual/sell-in-person/shopify-pos/cash-register-management/cash-tracking) | 高 |
| Shopify POS | 现金报表：Gross payments − Refunds = Net payments；有现金舍入的地区把舍入算进现金支付 | 同上 | 高 |
| 银豹 | 交接班打印汇总小票并上传未上传数据；日结可在交接班界面切换时间段统计；二者金额不一致的常见原因：日期不一致、多次交接班 / 退货、反结账、后台漏单 | [银豹使用帮助](http://www.pospal.cn/process/help5_5.html) ｜ [为什么交接班金额和日结报表不一样](http://www.pospal.cn/helphtml/help_105.html) | 中 |
| 思迅 | 前台对账前可启用「必须输入实缴金额」，对账完成可打印对账小票与缴款单明细；后台有「班次长短款」报表 | [思迅在线服务](http://service.sixun.com.cn/KB/KBShareDetail.aspx?Faq_no=35202506300029) ｜ [班次对账说明](https://service.sixun.com.cn/KB/OnlineDocReading.aspx?ID=258) | 中 |
| 微盟 | 营业款对账按门店 / 店员 / 支付方式展示：应缴（系统统计）、实缴（门店上缴）、差异（应缴 − 实缴） | [微盟帮助中心](https://help.weimob.com/os/article/6585) | 中 |
| 海鼎 / 微盟 | 收银机销售提报用于非现金对账；银行对账用数据对比一键查差异 | [海鼎案例](https://www.hdkj123.com/news/831.html) | 低 |

**结论**：头部产品里同时存在两个合法口径：

1. **钱箱口径**（Xstore / D365 / Shopify）：实点现金 vs 应有现金（= 备用金 + 现金收付净额），差异叫 over/short；
2. **营业款口径**（国内「应缴 / 实缴」）：门店上缴额 vs 系统应收，通常**不含备用金**。

两者不能混在一条等式里。我们的 R1 已经有 `cash_drawer_sessions.closing_count` / `expected_cash`（含备用金），R6 若再把「实点现金」直接和「支付行现金净额」比，会把备用金整笔算成长款。**R6 必须把现金声明换算成缴款口径：`Σ(closing_count − opening_float)`，期望侧只用支付行现金净额**；同时用 `day_totals().expected_cash − opening_float = 支付行现金净额` 做交叉断言。这样日结现金差异与 R1 的 Σ over/short 是同一个数，不产生第二套溢短。

> 前提：R1 的 `cash_drawer_sessions.opening_float` 每次都取班次 `start_amount`，同一班次多次开 / 关箱会重复扣备用金。R6 先要求「每班次恰一条已关箱记录」；若业务确需多箱，先由 R1.5 把后续箱的 `opening_float` 改为「前一箱 `closing_count`」。

---

## 3. 日结与班次关账的边界

| 产品 | 事实 | 来源 | 置信度 |
|---|---|---|---|
| Oracle Xstore | Store Close 前置：所有 register 关闭；按配置 till 必须对账、retail period 必须结束；未恢复的挂单会被列出，可取消关店或让系统自动作废；待处理订单只提示不改状态 | [Store Open and Close](http://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/25.0/rpxug/store-open-and-close.htm) | 高 |
| D365 Commerce | Blind close 会释放 register，但班次没有完全关闭；起始金额声明与 tender declaration 可以稍后、甚至从另一台收银机执行 | [Shift and cash drawer management](https://learn.microsoft.com/en-au/dynamics365/commerce/shift-drawer-management) | 高 |
| D365 Commerce | 关班时如果离线库还有未同步交易会警告，因为系统金额会算错；可以放弃关班去同步，也可以手工调整系统金额 | [Financial reconciliation](https://learn.microsoft.com/en-us/dynamics365/commerce/fin-recon) | 高 |
| D365 Commerce | 遗漏的 tender declaration 会被记 0，但官方明确「0 不代表实际清点」；要求重新清点时须整组重新提交 | [Commerce MCP shift & cash](https://learn.microsoft.com/ja-jp/dynamics365/commerce/commerce-mcp-shift-cash) | 高 |
| 思迅 | 开班次前需先在 PC 端完成对账，否则未对账数据无法对账；班次分早 / 中 / 晚 / 预留班 | [班次对账说明](https://service.sixun.com.cn/KB/OnlineDocReading.aspx?ID=258) | 中 |

**结论**：

- 班次关账 = 钱箱 / 收银员维度的盘点与释放；日结 = 营业日维度的 tender 汇总与冻结；
- 日结必须等所有班次 `closed`（`blind_closed` 只是释放收银台，不算完成）；盲关后补声明是合法路径，但必须在班次 `closed` 前补完；
- 日结**不回写**班次 / 钱箱，只读汇总，避免同一笔现金被两次记录。

---

## 4. 在途 / 离线交易对日结的影响

| 产品 | 事实 | 来源 | 置信度 |
|---|---|---|---|
| Oracle Xstore | 离线交易进入 `Offline Transaction Review`，逐笔 Approve / Reject；**未审阅完不得关店**；驳回必须填原因 | [Offline Transactions](http://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/22.0/rpxmo/offline-transactions2.htm) | 高 |
| D365 Commerce | 关班校验离线库交易是否全部同步，未同步给出警告；否则系统金额会算错 | [Financial reconciliation](https://learn.microsoft.com/en-us/dynamics365/commerce/fin-recon) | 高 |
| Toast | 断网期间不要执行 Close Out Day，等离线支付处理完再关账 | [Offline Mode Recovery](https://support.toasttab.com/en/article/Offline-Mode-Recovery-and-Coming-Back-Online) | 高 |
| 银豹 | 日结金额与交接班不一致的常见原因之一是「后台销售数据有部分没上传，流水号漏单」 | [银豹帮助](http://www.pospal.cn/helphtml/help_105.html) | 中 |

**结论**：头部产品对「未同步」的处理分两档：Xstore 硬阻断（必须审阅），D365 警告 + 可手工调整，Toast 建议不要关账。我们选择**硬阻断**：`posting_state ∈ {pending, failed}` 或已入库但库存未过账的交易存在时不允许关账；由 R4 的 `post` 任务先闭环。理由是我们没有 POS 前端做人工审阅，硬阻断是唯一能保证日结金额不被低估的方式。迟到交易本身仍按 D-R20 / D-R48 接收，但不回写日结快照。

---

## 5. 差异分类、阈值与审批

| 产品 | 事实 | 来源 | 置信度 |
|---|---|---|---|
| D365 Commerce | 关班时系统金额与声明金额不一致且超过阈值会提示，可按 tender 调整、查看原值与覆盖值、写备注用于审计；也可忽略提示继续关班，但问题会在总部过账时再次出现 | [Financial reconciliation](https://learn.microsoft.com/en-us/dynamics365/commerce/fin-recon) | 高 |
| Oracle Xstore | 不平的 tender 必须选原因码并填备注；可重新数或接受差异继续关账；建议缴存额按配置提示 | [Register Open and Close 24.0](https://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/24.0/rpxmo/register-open-and-close.htm) | 高 |
| 思迅 | 前台可要求输入实缴金额，对账后打印对账小票与缴款单；后台按班次出长短款 | [思迅在线服务](http://service.sixun.com.cn/KB/KBShareDetail.aspx?Faq_no=35202506300029) | 中 |
| 零售会计 | 现金长短款进 `cash over and short` 科目，长款是贷方 / 收益，短款是借方 / 费用；**不修改销售收入** | [Investopedia](https://www.investopedia.com/terms/o/over-and-short.asp) ｜ [AccountingTools](https://www.accountingtools.com/articles/what-is-the-cash-over-and-short-account.html) | 高 |

**结论**：差异的处理顺序是「先分类 → 再按阈值决定是否审批 → 最后只留痕不调账」。分类至少要区分短款 / 长款 / 串账（tender mismatch）/ 其他；串账的判定特征是**各 tender 有差异但合计接近 0**（例如把现金单记成微信），这时应提示改单或挂账，而不是让每个 tender 各自审批。阈值只对现金有意义（对应 D-R28 的 `retail.cash_variance_threshold`），非现金任何差异都应有说明。

---

## 6. 外部渠道对账：不属于门店日结

| 产品 / 渠道 | 事实 | 来源 | 置信度 |
|---|---|---|---|
| 微信支付 | 交易 / 资金账单：商户上午 10 点后可申请前三个月任一天的账单，拿 `download_url` 后**5 分钟内签名下载**，下载后校验 SHA1 与 `hash_value` | [下载账单开发指引](https://pay.wechatpay.cn/doc/v3/merchant/4013071218) ｜ [接入易错点](https://pay.weixin.qq.com/doc/v3/merchant/4054257699) | 高 |
| 支付宝 | 商家可在对账中心手工下载单日账单 / 资金账单，也可走接口 | [资金账单下载](https://opendocs.alipay.com/b/03ag5b) | 高 |
| 微信支付 | 单边账（用户扣款成功、商户未收到成功结果）有专门的防控指引，事后按投诉 / 退款处理 | [单边账防控指引](https://pay.weixin.qq.com/doc/global/v3/zh/4016687860) | 高 |
| 通联 | 银行卡单边账、长短款、重复扣款走差错处理，不在门店日结里自动调账 | [资金异常](https://cus.allinpay.com/statichtml/cusweb/html/abnormalCapital.html) | 中 |

**结论**：门店日结只能对「平台已知的支付行」做内部对账；渠道账单是 T+1 的外部事实，且可能包含单边账、退款时差、手续费。R6 不接渠道账单，只保留 `retail_payments.external_ref` 作为未来连接点；渠道对账另立 R6.1 / R7 评估，避免把日结拖成支付清算系统。

---

## 7. 反结账 / 重开：头部有，但都是高风险

| 产品 | 事实 | 来源 | 置信度 |
|---|---|---|---|
| 银豹 | PC / 安卓端可对已结账单据「反结账」，可备注，可选「作废并复用」或「直接反结账」；反结账后单据消失、库存恢复、款项原路退回；已反结账单不能再退货 / 反结账 | [退货、反结账功能](https://blog.pospal.cn/kb/340) | 中 |
| 有赞 | 收银端订单详情可反结账；原单与新单都不能再次反结账；**结账超过 24 小时不支持反结账** | [有赞帮助](https://help.youzan.com/displaylist/detail_4_5-1-103295) | 中 |
| 美团收银 | 订单明细里记录反结账时间、原因、操作人 | [美团 FAQ](https://rms.meituan.com/FAQ/FAQDetail/2597) | 中 |
| 第三方餐饮 | 反结账是高风险操作，需要管理员权限，必须填原因并记日志 | [逍遥餐饮文档](https://catering-docs.carefreecode.com/features/orders.html) | 低 |

**结论**：反结账是「日结前的纠错」，不是「日结后的重开」。头部要么限当日 / 24 小时，要么强制管理员 + 原因 + 日志。我们的 D-R9 已选「`closed` 后只读、更正走次日调整」，R6 应把这条写死：**不提供 reopen**；关账前可反复 `reconcile`，关账后只能冲正 / 退货 / 差异任务。

---

## 8. 幂等、可下钻与「只读快照」

| 产品 | 事实 | 来源 | 置信度 |
|---|---|---|---|
| D365 Commerce | 总部报表不重新计算明细，而是**使用 POS 已 finalize 的金额**生成财务过账；POS 调整保留原值与覆盖值 | [Financial reconciliation](https://learn.microsoft.com/en-us/dynamics365/commerce/fin-recon) | 高 |
| D365 Commerce | 按工作日过账时，同一营业日跨午夜的交易可以进同一张销售单 | [Retail statements](https://learn.microsoft.com/en-us/dynamics365/commerce/retail-statements) | 高 |
| 思迅 | 日结差异可定位到单据：哪一单多收、哪一单退款、哪一笔抹零 | [思迅行业分享](https://www.siss.com.cn/Phone/IndustryShareDetails?shareId=38) | 中 |
| Shopify POS | 关班报表包含 payment types 明细与导出；现金报表区分 gross / refunds / net | [Tracking sales in Shopify POS](https://help.shopify.com/en/manual/sell-in-person/shopify-pos/cash-register-management/cash-tracking) | 高 |
| Oracle Xstore | 关店时未恢复的挂单会被列出，可自动作废；待处理订单只提示、不改状态 | [Store Open and Close](http://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/25.0/rpxug/store-open-and-close.htm) | 高 |

**结论**：日结快照是「关账时点的只读结果」，不是账务真源；任何下钻都必须回到支付行 / 交易行 / 钱箱会话。我们的 D-R22 已经这么定，R6 只需把下钻路径产品化：按 tender 查支付行 → 支付行反查交易 → 交易上看 `rounding_amount`、退货看 `direction='out'` 的支付行与原单。

---

## 9. 对 R6 待裁决的裁决建议

| 原问题 | 裁决建议 | 依据 |
|---|---|---|
| E1 `expected_by_tender` 聚合源与下钻 | **支付行净额**：`Σ direction='in' − Σ direction='out'`，join `retail_transactions.status='posted'` 与 `business_date`；现金不另加备用金；所有下钻回支付行 | §2、§8；D-R60 |
| E2 头 JSON 与行表谁是真源 | **行表唯一**：`store_day_close_lines` 是逐 tender 快照，头三列 `*_by_tender` 在 v570 删除；头级 `transaction_count` 等保留但只读 | §8；D-R58 |
| E3 日结与班次关账边界 | 日结前所有班次必须 `closed`；日结只读汇总班次 / 钱箱，不回写；现金溢短只在 R1 记一次 | §3；D-R63 |
| E4 盲关 / 补录 | 盲关合法，但补声明必须在班次 `closed` 前完成；日结不接受二次录入声明 | §3；D-R61 / D-R63 |
| E5 差异关账审批 | 现金按 `retail.cash_variance_threshold`，非现金任何差异都要说明；超阈值 / 非现金差异对应 `tasks` 完成才可关账 | §5；D-R66 |
| E6 迟到交易「日结后调整」载体 | 不新建凭证表：R4 的 `retail_transaction:<id>:late_settlement` 任务 + 只读投影 `v_retail_transaction_late_settlement` 就是载体；财务凭证在财务域 | §4、§8；D-R64 / D-R69 |
| E7 现金溢短与钱箱差异边界 | 日结现金声明 = `Σ(closing_count − opening_float)`；日结现金差异 = Σ 钱箱溢短；用 `day_totals` 做交叉断言；要求每班次唯一已关箱记录，多箱先走 R1.5 补 `opening_float` 链 | §2；D-R60 / D-R61 |
| E8 退款 / 抹零定位 | 退款 = `direction='out'` 支付行 + 退货单；抹零 = 交易头 `rounding_amount`；日结下钻按 tender 列出这两类单据 | §8；D-R69 |
| E9 重开与关账幂等 | `closed` 终态，不提供 reopen；`reconcile` 可重复，`close` 幂等返回原快照；重复不重复建任务 | §7；D-R67 / D-R68 |
| E10 外部支付对账文件是否纳入本期 | **不纳入**：渠道账单 T+1、可能含单边账 / 手续费 / 退款时差；R6 只做内部 tender 对账 | §6；D-R62 |

---

## 10. 与既有裁决的冲突点（已消解）

| 冲突 | 原口径 | 本轮处理 |
|---|---|---|
| 关账后只读 vs 迟到交易仍接收 | D-R9 说 closed 后交易只读；D-R20 / D-R48 说迟到交易仍返 200 | 「只读」约束的是**已存在行**的修改 / 作废；迟到是**新事实**，允许入库但不回写日结快照，只生成调整任务 |
| 现金期望含不含备用金 | R1 `expected_cash` 含备用金；日结行 `expected_amount` 只说「支付行聚合」 | 明确两个口径分层：钱箱口径只在 R1；日结现金用缴款口径（扣备用金），并用 `day_totals` 交叉断言 |
| 日结差异 = 现金溢短？ | 两处都叫「差异」 | 日结现金差异与 R1 Σ over/short 是同一个数；不得在日结再算一套现金溢短 |
| 差异要「调整凭证」 vs 平台没有总账 | §4.4.8 写「差异 + 调整凭证」 | 调整凭证 = `tasks` + 既有 `inventory_issue` / 冲正交易；R6 不新建凭证表、不生成 GL 分录（D-R62 / D-R64） |
| 日结是否包含渠道对账 | 支付只登记（D-R6 / D-R47） | 保持一致：R6 只对内部支付行，渠道账单另立期次 |
| 钱箱 `expected_cash` 快照 vs 日结实时现金 | R1 关箱时把 `expected_cash` 写死；R6 若再用实时 `day_totals`，迟到现金会让两边差一笔 | 明确 R1 只作关箱快照；R6 现金差异用实时口径，并以 `day_diff = Σ stored_over_short − late_cash_net` 桥接 |

---

## Sources

- Oracle Retail Xstore POS — Store Open and Close：http://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/25.0/rpxug/store-open-and-close.htm
- Oracle Retail Xstore POS — Register Open and Close：https://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/23.0/rpxmg/register-open-and-close.htm
- Oracle Retail Xstore POS — Register Open and Close 24.0（差异原因码）：https://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/24.0/rpxmo/register-open-and-close.htm
- Oracle Retail Xstore POS — Closing the Register（Over/Short）：http://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/21.0/rpxmg/closing-register.htm
- Oracle Retail Xstore POS — Till Management（Till Audit）：https://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/22.0/rpxmo/till-management.htm
- Oracle Retail Xstore POS — 24/7 Trading Environment：http://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/21.0/rpxmo/24-7-trading-environment.htm
- Oracle Retail Xstore POS — Offline Transactions：http://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/22.0/rpxmo/offline-transactions2.htm
- D365 Commerce — Financial reconciliation in retail stores：https://learn.microsoft.com/en-us/dynamics365/commerce/fin-recon
- D365 Commerce — Cash management overview：https://learn.microsoft.com/en-us/dynamics365/commerce/cash-mgmt
- D365 Commerce — Shift and cash drawer management：https://learn.microsoft.com/en-au/dynamics365/commerce/shift-drawer-management
- D365 Commerce — Retail statements：https://learn.microsoft.com/zh-cn/dynamics365/commerce/retail-statements
- D365 Commerce — Store configurations for Retail statements：https://learn.microsoft.com/en-us/dynamics365/commerce/tasks/store-configurations-retail-statements
- D365 Commerce — Commerce MCP tools for shift and cash management：https://learn.microsoft.com/ja-jp/dynamics365/commerce/commerce-mcp-shift-cash
- Shopify POS — Tracking sales in Shopify POS：https://help.shopify.com/en/manual/sell-in-person/shopify-pos/cash-register-management/cash-tracking
- Shopify — Balancing a Cash Drawer：https://www.shopify.com/uk/blog/balancing-a-cash-drawer
- 银豹 — 交接班与日结：http://www.pospal.cn/process/help5_5.html
- 银豹 — 交接班金额与日结报表差异：http://www.pospal.cn/helphtml/help_105.html
- 银豹 — 退货、反结账功能：https://blog.pospal.cn/kb/340
- 思迅 — 班次对账说明：https://service.sixun.com.cn/KB/OnlineDocReading.aspx?ID=258
- 思迅 — 前台对账输入实缴金额 / 缴款单：http://service.sixun.com.cn/KB/KBShareDetail.aspx?Faq_no=35202506300029
- 思迅 — 差异定位到单据：https://www.siss.com.cn/Phone/IndustryShareDetails?shareId=38
- 微盟 — 营业款对账：https://help.weimob.com/os/article/6585
- 海鼎 — 收银机销售提报与银行对账：https://www.hdkj123.com/news/831.html
- 微信支付 — 下载账单开发指引：https://pay.wechatpay.cn/doc/v3/merchant/4013071218
- 微信支付 — 下载账单接入易错点：https://pay.weixin.qq.com/doc/v3/merchant/4054257699
- 微信支付 — 单边账防控指引：https://pay.weixin.qq.com/doc/global/v3/zh/4016687860
- 支付宝 — 资金账单下载：https://opendocs.alipay.com/b/03ag5b
- 通联 — 资金异常（单边账 / 长短款）：https://cus.allinpay.com/statichtml/cusweb/html/abnormalCapital.html
- Investopedia — Over and Short：https://www.investopedia.com/terms/o/over-and-short.asp
- AccountingTools — Cash over and short account：https://www.accountingtools.com/articles/what-is-the-cash-over-and-short-account.html
- 有赞 — 收银端反结账：https://help.youzan.com/displaylist/detail_4_5-1-103295
- 美团收银 — 反结账操作人与原因：https://rms.meituan.com/FAQ/FAQDetail/2597
- SAP — Retail Store Next gen Store Operations：https://assets.dm.ux.sap.com/webinars/za-sap-picknpay-virtual-strategy-session/pdfs/day_2_session_3_sap_retail_store_pnp.pdf
- SAP — Omni Sales Transfer Audit：https://assets.dm.ux.sap.com/dataretail/pdfs/oms_dataeetail_sept_2024.pdf
