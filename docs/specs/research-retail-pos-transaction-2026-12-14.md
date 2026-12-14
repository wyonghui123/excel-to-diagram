# 零售 POS 头部产品研究（第三轮）：交易上传 / 交易号 / 作废 / 折扣分摊 / 支付幂等

> 日期：2026-12-14 ｜ 服务于 [spec-retail-module-scope-2026-12-13.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-retail-module-scope-2026-12-13.md) v0.19（R4 实现契约 §12.7.9）
> 目的：只回答 R4 的 5 条待裁决（§12.7.8 E1–E5）+ 补 2 条实现级问题（关班在途交易、跨日作废），不重复前三轮的商品 / 促销 / 支付方式综述。
> 置信度口径：**高** = 厂商官方文档原文；**中** = 官方帮助中心 / 开发者文档可推；**低** = 第三方资料或推断。文中「【推】」= 本人推断，非厂商文档。

---

## 0. 结论先行（7 条可落地结论）

| # | 结论 | 置信度 | spec 落点 |
|---|---|---|---|
| 1 | 离线补传在头部产品里**不是「重放一次下单」**，而是「本地先出凭证 → 上传时由服务端确认状态」；Xstore 甚至要人工审阅后才允许关店 | 高 | D-R48 / §12.7.9 V1：幂等键命中返回原单 + `duplicate=true`，不重算、不重建 |
| 2 | **禁止离线生成顺序整数单号**（跨机 / 跨模式必然撞号）；D365 就是被撞号逼成「13 位毫秒时间戳」 | 高 | D-R46 / E2：`receipt_no` = 终端前缀 + 本地序号，唯一性靠 `(store,device,local_seq)` 兜底 |
| 3 | 当日作废（post void）**只允许当日**，跨日一律走退货 / 冲正；退货必须凭原单（verified return） | 高 | D-R49 收窄 + 新 D-R50：`void` 仅限未关班未日结；跨日走 R5 `retail_return` |
| 4 | 订单级折扣按行比例分摊，**尾差入最后一桶 / 最后一行**（飞正舍入会让合计差 1 分） | 高 | D-R44 / D-R51：`Truncate` 到分 + 尾差入末行 + `source='rounding'` |
| 5 | 支付侧有**独立幂等键**（D365 `PaymentTransactionReferenceData`），不与订单号共用；重试同一笔不得二次扣款 | 高 | D-R47 / D-R51：`retail_payments.tender_ref` 唯一（同 `tender_type` 内），R4 只登记但键先建 |
| 6 | 关店 / 关班前必须处置**在途离线交易**：Xstore 未审阅不得关店；D365 关班时对未同步交易给警告 | 高 | 新 D-R52：R6 关班校验 `posting_state='pending'` + 待办；R4 只落标记 |
| 7 | 离线时长是厂商策略（Square 72h 过期、思迅 72h 断网、Toast 建议不关账），**没有厂商会自动重算价格** | 高（限制）/中（过期） | D-R48：不设过期、不重算；晚到即「日结后调整」，价格以成交快照为准 |

---

## 1. 离线交易与补传

| 产品 | 事实 | 来源 | 置信度 |
|---|---|---|---|
| Oracle Xstore | 离线交易进 `Offline Transaction Review`，逐笔 **Approve / Reject**；**所有离线交易须审阅（批准或驳回）后门店才能关店**；驳回置 canceled 并必须填原因；离线单凭 UUID / QR 补打小票 | https://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/22.0/rpxmo/offline-transactions2.htm | 高 |
| Oracle Xstore | 挂单 / 恢复挂单（suspend / resume）与小票补打是独立能力，挂单不算销售 | http://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/25.0/rpxug/modify-transaction.htm | 高 |
| D365 Commerce | 离线档案按超时自动切离线；**关班时校验离线库交易是否全部同步，未同步给出警告**（否则系统金额算错） | https://learn.microsoft.com/en-gb/dynamics365/commerce/fin-recon ｜ https://learn.microsoft.com/en-gb/dynamics365/commerce/dev-itpro/pos-offline-functionality | 高 |
| Square | 离线支付恢复联网后自动上传，**72 小时未上传则过期** | https://app.squareup.com/help/us/en/article/7777-process-card-payments-with-offline-mode | 高 |
| Toast | 断网期间**不要关账**，等离线支付处理完再 Close Out Day | https://support.toasttab.com/en/article/Offline-Mode-Recovery-and-Coming-Back-Online | 高 |

**结论**：头部产品把「离线交易」当成**待确认凭证**而非「客户端自说自话的账」：服务端是权威，上传只做确认与落账。我们的 `submit` 幂等返回原单与此一致；差别是我们不设人工审阅（POS 前端不在本期），改用「平台校验 + 失败落 `tasks`」。

---

## 2. 交易号与幂等键

| 产品 | 事实 | 来源 | 置信度 |
|---|---|---|---|
| D365 Commerce | 原交易号 = 固定段（store + terminal）+ 序列段；**离线与在线都生成，故会重号**；新方案改为「1970 起毫秒 13 位」交易号以避免重复 | https://learn.microsoft.com/zh-cn/dynamics365/commerce/channel-setup-retail | 高 |
| Tracepos（开发者文档） | **绝不在离线端生成会被别台机器复用的顺序整数**；离线 ID 用 `OFFLINE-{TERMINAL_ID}-{TIMESTAMP}` 这类确定性组合 | https://developer.tracepos.net/integrations/offline-pos.html | 中 |
| NewStore | 小票号是**服务端**按交易类型 + 年度 + 前缀生成的不间断序列（财政合规场景） | https://docs.newstore.com/docs/fiscalregulationsinmalta-1 | 中 |
| Kassly | 小票号按终端一段不断号序列（`POS-01-00000148`） | https://kasslypos.com/docs/receipts | 低 |
| 行业实践（第三方） | 离线端出「本机凭证号」，正式发票号待上传后补；两个号并存，避免伪造连续号 | https://biza.app/blog/offline-pos-what-happens-when-internet-drops/ | 低 |

**结论**：**唯一性必须由「设备维度的复合键」保证，不能靠单台机器的连续整数**。我们已有 `(store_id, device_id, local_seq)` 唯一索引，方向正确；`receipt_no` 只需保证同店可读且唯一（`uq_retail_transaction_receipt`），**不做跨店连续**，也不在服务端补号（E2 裁决：终端生成）。

---

## 3. 当日作废 vs 跨日冲正 / 退货

| 产品 | 事实 | 来源 | 置信度 |
|---|---|---|---|
| Oracle Xstore | **Post Void 仅限当日**：跨日单系统直接拒绝；post void 可在他台执行，但会把原交易的所有记录「当作没发生」，同时调平该钱箱的 tender 合计 | https://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/21.0/rpxug/void.htm | 高 |
| Oracle Xstore | 退货分 **verified return**（凭原单，本机或总部查得原单后回显原销售信息）与无原单退货；跨渠道订单也可回显原单退款 | http://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/25.0/rpxmo/return-transactions.htm | 高 |
| Trust Payments / BofA | 关联退款必须带 **终端号 + 小票号**（或原交易参考号），金额不得超过原交易额 | https://help.trustpayments.com/hc/en-us/articles/4402278530833 ｜ https://merchanthelp.bankofamerica.com/Payments_App_V1_01_11_Return | 高 |
| D365 | 退货须引用**同一原交易**，原行不得重复退；退货购物车须未挂支付、归属当前收银台 | https://learn.microsoft.com/es-es/dynamics365/commerce/commerce-mcp-returns | 高 |

**结论**：**「作废」是当日纠错，跨日只能退货 / 冲正**——这是财务与合规层面的硬边界。我们 R4 的 `void` 应加两条前置：`status='posted'` **且** 原交易营业日未日结（`store_day_close` 不存在或未关）；否则只能走 R5 退货（凭原单行 + 可退数量校验）。

---

## 4. 订单级折扣分摊与尾差

| 产品 | 事实 | 来源 | 置信度 |
|---|---|---|---|
| D365（Commerce Server 文档） | 订单级折扣按行摊：`ItemDiscount = Truncate((ItemAdjustedPrice / OrderAdjustedSubtotal) * DiscountAmount, 2)`，即**先算比例、向下截断到分** | https://learn.microsoft.com/fil-ph/previous-versions/commerce-server/ee785199(v=cs.20) | 高 |
| Chift（POS API 指南） | 跨税率分摊：逐桶 `round_half_up`，**余数给最后一桶**（`last = total − allocated`），避免出现「少一分」 | https://docs.chift.eu/guides/by-api/pos/guides-and-behaviours/amounts-rounding | 高 |
| 第三方分摊库 | 按营收比例分摊，**最后一条可摊行吸收舍入余数** | https://www.npmjs.com/package/@arraypress/discount-calculator | 中 |
| Shopify POS | 自定义行折扣按「单件」分摊，除不尽时最多差 1 分（$5/3 件 → $1.67 × 3 = $5.01），官方明确接受该误差 | https://shopify.dev/changelog/minor-rounding-change-for-custom-line-item-discounts-in-pos-115 | 高 |
| VMX POS | 按商品标价加权拆分，**余数由某一行吸收**，保证行合计等于输入总额 | https://vmxllc.com/docs/orders/order-page/ | 低 |

**结论**：头部分两种口径——**「合计必须严格等于头金额」**（D365 / Chift / VMX）与**「按件摊导致 ±1 分」**（Shopify）。我们选前者：`Σ discount_allocated = header.discount_amount` 严格相等，服务层 `Truncate` + 尾差入末行；这与 D-R44 的金额恒等式自洽，也让「头金额」成为唯一真源。

---

## 5. 支付幂等

| 产品 | 事实 | 来源 | 置信度 |
|---|---|---|---|
| D365 | 支付连接器有 **duplicate payment protection**：POS 维护 `PaymentTransactionReferenceData`（含支付连接器、终端、参考号等），在关键支付操作前用它检查是否已存在同笔交易 | https://learn.microsoft.com/en-gb/dynamics365/commerce/dev-itpro/duplicate-payments-protection | 高 |
| Trust Payments | 关联退款的定位键 = 终端号 + 小票号 | https://help.trustpayments.com/hc/en-us/articles/4402278530833 | 高 |

**结论**：支付行的幂等键**不能复用交易号**：一笔交易可有多笔支付（现金 + 扫码 + 储值），重试粒度在「单笔支付」。我们虽只登记（D-R6/R47），但**键要先建**：`retail_payments` 增 `tender_ref`（外部参考号）并在 `(store_id, tender_type, tender_ref)` 上唯一（部分为空则不约束），否则 R5 退款与外部对账无法幂等。

---

## 6. 关店 / 关班对在途交易的处置

| 产品 | 事实 | 来源 | 置信度 |
|---|---|---|---|
| Oracle Xstore | 离线交易未审阅（批准 / 驳回）**不得关店** | https://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/22.0/rpxmo/offline-transactions2.htm | 高 |
| D365 | 关班校验离线交易是否全部同步，未同步则警告（继续关会导致系统金额计算错误） | https://learn.microsoft.com/en-gb/dynamics365/commerce/fin-recon | 高 |
| Toast | 断网期间不要执行 Close Out Day | https://support.toasttab.com/en/article/Offline-Mode-Recovery-and-Coming-Back-Online | 高 |

**结论**：**关班前要能看到「在途 / 未过账」交易**。我们平台看不到「客户端还没上传」的单，但能看到已入库 `posting_state ∈ {pending, failed}` 的单——R6 关班应把这类交易提为阻塞项（或至少待办），R4 侧只需保证 `posting_state` 可靠可查。

---

## 7. 国内产品：离线时长与「自动归账」

| 产品 | 事实 | 来源 | 置信度 |
|---|---|---|---|
| 思迅（商旗） | **72 小时断网离线销售**，收银数据本地存储；恢复后自动同步 WMS / 加工 / 收银，「断网时段销量自动进库存、不必人工补录」；储值消费断网可用、离线单据完整存档、不丢单不重复结账 | https://www.siss.com.cn/Phone/IndustryShareDetails?shareId=79 ｜ https://www.sixun.com.cn/Phone/IndustryShareDetails?shareId=76 | 中 |
| 银豹 | 断网可正常收银，销售数据本地保存、联网自动上传；会员消费 / 货流 / 进货 / 调货等断网不可用 | http://pospal.cn/helphtml/help_7.html | 中 |

**结论**：国内产品把「自动归账」作为卖点，但都**不承诺断网期间的价格与促销**（银豹明确断网不支持会员消费）。我们的 D-R30（离线只做基础收银、成交价即权威）与之一致；**不设 72 小时过期**（过期由终端本地策略决定，平台侧晚到即调整）。

---

## 8. 对 R4 待裁决的裁决建议（§12.7.8 E）

| 原问题 | 裁决建议 | 依据 |
|---|---|---|
| E1 `submit` 与 `post` 是否对终端合并 | **合并为一次提交**（对内两段）：交易事实 + `status='posted'` 先落，库存投影走 `posting_state`；失败只落 `failed` + 待办，不回滚交易 | §1（上传即确认落账）、§6（未过账要可见） |
| E2 `receipt_no` 生成方 | **终端生成**：`<store_code>-<device_no>-<local_seq 补零>`；平台只校验同店唯一，不补号、不做跨店连续 | §2（禁止离线顺序整数、D365 撞号教训） |
| E3 未过账作废是否留行 | **留行**：`status='voided'` 保留头行，`posting_state` 不推进；**跨日或已日结不得作废**，只能退货 | §3（Post Void 仅当日） |
| E4 折扣分摊尾差 | **严格相等**：逐行 `Truncate(比例 × 头折扣, 2)`，尾差入最后一行并写 `source='rounding'`；测试断言 `Σ == header.discount_amount` | §4（D365 / Chift / VMX） |
| E5 `external_order_ref` 唯一性 | **只建值不加唯一**（货源在订单域）；但 `retail_payments.tender_ref` 必须唯一 | §5（支付幂等键独立） |

**补充 3 条新裁决**

- **D-R50 作废边界**：`retail_transaction.void` 仅当 `status='posted'` ∧ 该交易营业日未日结（无 `store_day_close` 记录或未关）；跨日 / 已日结 → 只允许 R5 `retail_return`（凭原单行，可退数量 ≤ 原行数量 − 已退）。
- **D-R51 尾差与支付幂等键**：行分摊 `Truncate(比例 × 头折扣, 2)` + 尾差入最后一行（`source='rounding'`），`Σ discount_allocated = header.discount_amount` 严格成立；`retail_payments` 增 `tender_ref`，在 `(store_id, tender_type, tender_ref)` 上唯一（为空不约束）。
- **D-R52 关班在途交易**：R6 关班校验存在 `posting_state ∈ {pending, failed}` 或未送达标记的交易时，产出阻塞项 + `tasks`；R4 不为关班写逻辑，只保证 `posting_state` 与 `sync` 回执可查。

---

## 9. 与既有裁决的冲突点（已消解）

| 冲突 | 原口径 | 本轮处理 |
|---|---|---|
| 迟到交易 vs 当日作废 | D-R48 允许迟到交易照常落账；Oracle 禁跨日 post void | 不冲突：迟到交易**落账**（新事实），跨日**纠错**（作废）才被禁止 |
| 离线促销 | D-R30 离线不求值，成交价权威 | 与 §7 国内产品一致；R4 只接受快照，不重算 |
| 支付只登记 vs 支付幂等 | D-R6 / D-R47 只登记 | 登记也要幂等键：`tender_ref` 唯一，避免 R5 退款与外部对账重号 |

---

## 10. 来源清单

- Oracle Retail Xstore POS — Modify a Transaction：http://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/25.0/rpxug/modify-transaction.htm
- Oracle Retail Xstore POS — Post Void（仅当日）：https://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/21.0/rpxug/void.htm
- Oracle Retail Xstore POS — Electronic Journal / Post Void：http://docs.oracle.com/cd/E62106_01/xpos/pdf/190/html/managers_guide/electronic_journal.htm
- Oracle Retail Xstore POS — Offline Transactions（须审阅）：http://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/22.0/rpxmo/offline-transactions2.htm
- Oracle Retail Xstore POS — Return Transactions（verified return）：http://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/25.0/rpxmo/return-transactions.htm
- D365 Commerce — Set up a retail channel（交易号重号与 13 位毫秒号）：https://learn.microsoft.com/zh-cn/dynamics365/commerce/channel-setup-retail
- D365 Commerce — POS offline functionality：https://learn.microsoft.com/ja-jp/dynamics365/commerce/dev-itpro/pos-offline-functionality
- D365 Commerce — Financial reconciliation in retail stores（关班校验未同步）：https://learn.microsoft.com/en-gb/dynamics365/commerce/fin-recon
- D365 Commerce — Duplicate payment protection：https://learn.microsoft.com/en-gb/dynamics365/commerce/dev-itpro/duplicate-payments-protection
- D365 Commerce — Returns MCP（引用同一原交易）：https://learn.microsoft.com/es-es/dynamics365/commerce/commerce-mcp-returns
- D365 Commerce Server (previous versions) — Order Subtotal Discount（Truncate 公式）：https://learn.microsoft.com/fil-ph/previous-versions/commerce-server/ee785199(v=cs.20)
- Square — Process offline payments（72h 过期）：https://app.squareup.com/help/us/en/article/7777-process-card-payments-with-offline-mode
- Toast — Offline Mode Recovery（勿在离线时关账）：https://support.toasttab.com/en/article/Offline-Mode-Recovery-and-Coming-Back-Online
- Tracepos — Offline & Edge POS Synchronization（禁离线顺序整数号）：https://developer.tracepos.net/integrations/offline-pos.html
- NewStore — Fiscal regulations in Malta（服务端连续小票号）：https://docs.newstore.com/docs/fiscalregulationsinmalta-1
- Kassly — Receipts（终端序列）：https://kasslypos.com/docs/receipts
- Chift — Amounts, roundings and totals（余数入最后一桶）：https://docs.chift.eu/guides/by-api/pos/guides-and-behaviours/amounts-rounding
- Shopify — POS 行折扣舍入变更（±1 分）：https://shopify.dev/changelog/minor-rounding-change-for-custom-line-item-discounts-in-pos-115
- 思迅 商旗 — 72 小时离线与自动归账：https://www.siss.com.cn/Phone/IndustryShareDetails?shareId=79
- 思迅 — 储值断网可用、不丢单不重复结账：https://www.sixun.com.cn/Phone/IndustryShareDetails?shareId=76
- 银豹 — 断网了还能正常收银吗：http://pospal.cn/helphtml/help_7.html
- Trust Payments — Linked refund（终端号 + 小票号）：https://help.trustpayments.com/hc/en-us/articles/4402278530833
