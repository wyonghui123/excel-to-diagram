# 零售退货换货头部产品研究（第五轮）：原单 / 无单退货 · 可退量 · 退款渠道 · 换货 · 回库段 · 跨店 · 离线

> 日期：2026-12-15 ｜ 服务于 [spec-retail-module-scope-2026-12-13.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-retail-module-scope-2026-12-13.md) v0.22（R5 退货契约 §4.4.7）
> 目的：只回答 R5 的 9 条待裁决——①原单 / 无单退货边界 ②可退量与防超退 ③退款渠道一致性 ④换货建模 ⑤回库与处置段 ⑥跨店与税率 / 损耗归属 ⑦离线退货 ⑧审批与审计 ⑨退货与日结 / 任务边界。不重复前四轮的商品 / 促销 / 支付方式 / 交易上传 / 日结综述。
> 置信度口径：**高** = 厂商官方文档原文；**中** = 官方帮助中心 / 开发者文档可推；**低** = 第三方资料或推断。文中「【推】」= 本人推断，非厂商文档。

---

## 0. 结论先行（10 条可落地结论）

| # | 结论 | 置信度 | spec 落点 |
|---|---|---|---|
| 1 | 头部产品把退货拆成**三段**：授权 / 凭证 → 收货与处置 → 资金退回；退货单本身**不是销售单**，而是一组「负向凭证 + 库存回补 + 资金退回」 | 高 | §4.4.7 定位、D-R83 |
| 2 | **有原单退货是默认路径**，且必须实时校验「可退量」；无原单退货是**例外路径**，一律「额度 + 授权 + 退款方式受限」 | 高 | D-R80 / D-R81 / D-R87 |
| 3 | 退款**默认原路**；换渠道退款不是自由选择，而是「原 tender → 允许的退款 tender 矩阵 + 经理覆盖 + 专用权限」 | 高 | D-R82 |
| 4 | **换货没有独立对象**：Shopify / 有赞 / Square / Xstore 都是「退货 + 新商品」组合，差价轧差（补收 / 退还） | 高 | D-R83 |
| 5 | 回库是**两个决定**：是否入库（restock / skip）与入到哪个状态（可售 / 冻结 / 退货库位），头部用 disposition / return location 表达，**不是**一个布尔 | 高 | D-R84 |
| 6 | 跨店退货有**三个不同归属**：退款入本店班次、库存回本店、税务沿用**原店**税率（无原单才用本店） | 高（Xstore 原文）/ 中（国内） | D-R85 |
| 7 | 离线退货在头部是**受限能力**：Xstore 离线单必须事后逐笔审阅才能关店；D365 只能退「仍在本地离线库」的单，且提示可退量可能过期 | 高 | D-R86 |
| 8 | 防超退靠**服务端实时校验 + 渠道侧同步兜底**，客户端显示的「可退量」只是提示，不是权威 | 高 | D-R81 |
| 9 | 退货回库的**成本必须按原销售成本回冲**，不能用当前成本；RMS 的 `TRAN_CODE 4 Customer Return` 明确「增加 SOH、反向冲销收入与 COGS」 | 中（第三方转述 RMS 账本） | D-R90 |
| 10 | 「日结后」到达的退货**不回写日结**，只影响当日/次日并生成调整任务；退货单过账后不可修改，只能反向冲正 | 高 | §4.4.7 不变量 5、R6 D-R48 衔接 |

---

## 1. 退货在头部产品中的位置

| 产品 | 事实 | 来源 | 置信度 |
|---|---|---|---|
| Oracle Retail OMS | 退货明确分**三段**：Create the Return Authorization → Receive the Returned Merchandise into the Warehouse → Credit the Customer | [Returns/Refunds](http://docs.oracle.com/en/industries/retail/retail-oms-suite-cloud/26.1.101.0/rommh/returnsRefunds.htm) | 高 |
| Oracle Xstore | 退货交易与销售交易同族：扫描原小票条码即进入 return 模式并回显原销售信息；退款作为交易的 tender 行落账 | [Return Transactions 25.0](https://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/25.0/rpxmo/return-transactions.htm) | 高 |
| D365 Commerce | POS 退货**按负数量行写回总部**，最终作为「负销售行」的销售订单过账；RMA 口径在新特性下已弃用 | [Create returns in POS](https://learn.microsoft.com/en-ca/dynamics365/commerce/pos-returns) | 高 |
| 有赞门店 | 售后骨架 = 原订单 + 售后类型（**仅退款 / 退货退款 / 换货**）；「仅退款 ≠ 收到货」，资金与库存恢复分开核对 | [门店退货处理](https://www.youzan.com/doc/retail-store/refund-order) | 中 |
| 微盟 | 收银台退款入口两个动作：**仅退款**（库存不变）/ **退款并退货入库**（填入库数量） | [收银台退款使用说明](https://help.weimob.com/details/2502) | 中 |

**结论**：退货单不是「一张负销售单」，而是「凭证（引原单）+ 处置（回不回库、回哪段）+ 资金（退给谁、走哪条 tender）」三件事的组合。我们的 `retail_return` / `retail_return_line` 结构方向正确，但**处置与资金两个维度都还只有二值开关**（见 §11 差距表）。

---

## 2. 原单退货、无原单退货与「购买历史」

| 产品 | 事实 | 来源 | 置信度 |
|---|---|---|---|
| Oracle Xstore | 三类退货：**Verified**（凭小票 / 信用卡查到原单）、**Unverified**（有票但库里查不到）、**Blind**（无票）；后两者流程基本相同 | [Xstore 7.0 User Guide](https://docs.oracle.com/cd/E62106_01/xpos/pdf/7/Xstore%20User%20Guide_ver7.0.pdf) | 高 |
| Oracle Xstore | 无票时可用**会员购买历史**查单；历史里查不到可转 blind return；**blind return 有最高金额，超限要求经理授权或直接不允许** | [Return Transactions 23.0](http://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/23.0/rpxug/return-transactions.htm) ｜ [22.0 盲退额度](http://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/22.0/rpxug/return-transactions.htm) | 高 |
| Oracle Xstore | 「历史里找不到商品」继续盲退，**受安全权限控制，可能要求经理覆盖**；盲退 / 未验证退货是否允许打折由配置项分别控制 | [23.0 原文](http://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/23.0/rpxmo/return-transactions.htm) ｜ [Configurator](http://docs.oracle.com/en/industries/retail/retail-xstore-cloud/22.0/xocug/configurator1.htm) | 高 |
| D365 Commerce | 退货必须能检索到原交易 / 订单（Receipt ID、Order number、Channel reference ID、Invoice ID），并且返回数量 ≤ **Available to return** | [Create returns in POS](https://learn.microsoft.com/en-ca/dynamics365/commerce/pos-returns) | 高 |
| D365 Commerce | 另有 **Return product** 操作「不校验原交易、允许任意商品退回」，微软明确建议：**只给授权用户，或强制经理覆盖** | 同上 | 高 |
| 银豹 | 退货是**员工级权限**（收银员资料 → 收银端权限 → 退货）；可在销售单据界面退货（关联原单），也可直接退货 | [退货权限](http://pospal.cn/helphtml/help_21.html) ｜ [退货、反结账](https://blog.pospal.cn/kb/340) | 中 |
| 思迅 | 顾客丢了小票也能退：**扫会员码 / 报手机号调原销售单**；找不到原单只能手工登记（被列为「糊涂账」问题） | [退货换货选型指南](https://www.siss.com.cn/Phone/IndustryShareDetails?shareId=78) | 中 |
| 行业实践 | 无票退货普遍「按**最低售价**退款」、要求出示证件、禁止现金退款改店储值 | [Michigan 消费者提示](https://www.michigan.gov/consumerprotection/protect-yourself/consumer-alerts/shopping/avoiding-unhappy-returns) ｜ [US Chamber](https://www.uschamber.com/co/grow/customers/how-to-write-refund-and-return-policy) | 中 |

**结论**：

1. 无原单退货**不是禁止项**，而是「**降级路径**」：降级 = 更低退款额（最低价 / 原价打折）+ 更严凭证（证件 / 会员）+ 更窄退款方式（储值 / 换货 / 现金上限）+ 更高审批（经理 / 店长）。
2. 我们 spec 现在只写了「`original_transaction_id` 空 → 必须审批（D-R8）」，**缺额度、缺退款方式限制、缺商品级不可退**（见 D-R80 / D-R87）。
3. 「购买历史/会员码查单」意味着一件事：**退货不是必须拿小票，但必须能定位原单**。我们有 `retail_transactions.receipt_no` 与 `(store_id, device_id, local_seq)`，但 spec 未声明「按会员/手机号定位原单」的查询口径——一期可以只支持票号，二期再补会员维度（会员在边界外）。

---

## 3. 可退量与防超退

| 产品 | 事实 | 来源 | 置信度 |
|---|---|---|---|
| D365 Commerce | 每行显示原购数量、历史已退数量与 **Available to return**；本次退货数量必须 **≤ Available to return** | [Create returns in POS](https://learn.microsoft.com/en-ca/dynamics365/commerce/pos-returns) | 高 |
| D365 Commerce | 退货时优先发起 **RTS 实时调用**校验可退量，目的就是防止「同一件商品在多店重复退」 | 同上 | 高 |
| D365 Commerce | 断网时用**渠道侧同步的退货量**兜底，并明确提示「这是离线退货，可退量可能已过期」；若仍超退，**总部过账（statement posting）时报错** | 同上 | 高 |
| D365 Commerce | 有专门批处理 **Update return quantities** 计算可退量，并通过配送作业推到门店渠道库，建议与 P 作业同频 | 同上 | 高 |
| Shopify POS | 退货 / 换货必须从**原订单**发起，先选原订单再选商品 | [Exchange or refund an order](https://help.shopify.com/en/manual/sell-in-person/shopify-pos/order-management/exchange-refund) | 高 |
| 我方现状 | `retail_return_lines.yaml` 已写「Σ 同一原行已退 quantity（已过账）≤ 原行 quantity」 | [retail_return_lines.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/retail_return_lines.yaml) | — |

**结论**：

- 我们的不变量**方向正确但不够**：只写了「不超原行数量」，**没写「在哪一层校验」**。头部做法是「**下单时软校验（提示）+ 过账时硬校验（事务内重算）**」；
- 我们**没有 RTS 等价物**（服务端实时查询），也没有「渠道侧同步」概念，因为 POS 不在本期——这恰恰意味着：**我们的服务端必须成为唯一权威**，客户端传来的可退量一律不可信；
- 建议新增只读投影 `v_retail_returnable_lines`（原行数量 − 已过账退货数量），并在过账事务内二次校验（D-R81）。

---

## 4. 退款渠道一致性

| 产品 | 事实 | 来源 | 置信度 |
|---|---|---|---|
| D365 Commerce | 渠道**退货政策**按「原支付方式」配置**允许的退款 tender 列表**：礼品卡买的只能退新礼品卡 / 店铺积分；现金买的可退现金 / 礼品卡 / 客户账户，**不能退信用卡** | [创建和更新渠道的退货和退款政策](https://learn.microsoft.com/zh-cn/dynamics365/commerce/refund_policy_returns) | 高 |
| D365 Commerce | 政策可配 **「经理可否覆盖」**；覆盖需要 **「允许使用所有付款方式进行退款」** 的 POS 权限，没权限的店员**无法靠经理刷卡绕过**（必须由有权限者在自己收银机发起） | 同上 | 高 |
| D365 Commerce | 关联退款可用原支付 token 直接退原卡，无需顾客再次刷卡 | [Create returns in POS](https://learn.microsoft.com/en-ca/dynamics365/commerce/pos-returns) | 高 |
| 银豹 | 开通微信 / 支付宝退款后，收银端退货、反结账「**钱原路退回**」；并明确提示管控员工权限以免误操作 | [退货、反结账](https://blog.pospal.cn/kb/340) | 中 |
| 微盟 | 线上退款**自动返还买家原有支付账号**；失败（如余额不足）可**重新退款或更换退款方式**；线下退款由收银员手工操作 | [收银台退款使用说明](https://help.weimob.com/details/2502) | 中 |
| Shopify | 退款**只能退原支付方式**；顾客已失去该支付方式时，只能自行找银行领取；Interac 借记必须**持原卡当面**退 | [Refunding orders](https://help.shopify.com/en/manual/orders/refunds-returns/refunding-orders) ｜ [Interac 退款](https://help.shopify.com/en/manual/sell-in-person/shopify-pos/payment-management/refund-interac-payments) | 高 |
| 有赞 | 退款按「当前支持方式」退回，并要求核对「资金退回结果」而不只看提交成功 | [门店退货处理](https://www.youzan.com/doc/retail-store/refund-order) | 中 |

**结论**：我们的 `refund_tender_mode ∈ {same_as_original, override}` **粒度太粗**：

- 它只能表达「是否换渠道」，**不能表达「换到哪个渠道是允许的」**；
- 头部是一张**矩阵**（原 tender → 允许的退款 tender 集合）+ **覆盖权限**；
- 而且必须落**实际退款 tender**，否则日结按 tender 汇总时无据可依（R6 已按 tender 行汇总）。

→ D-R82：保留 `refund_tender_mode` 作为「是否偏离原路」的判定，新增 `refund_tender_type`（实际退款方式，必填），允许集合由参数 `retail.refund_tender_matrix` 决定。

---

## 5. 换货与差价

| 产品 | 事实 | 来源 | 置信度 |
|---|---|---|---|
| Shopify POS | 换货（POS Pro）：选原订单 → Exchange → 选退回商品 → 加新商品 → **差价当场收取或退给顾客**；退回商品**加入该 POS 设备所属地点的库存** | [Exchanges](https://help.shopify.com/en/manual/sell-in-person/shopify-pos/order-management/exchange-item) ｜ [Exchange or refund](https://help.shopify.com/en/manual/sell-in-person/shopify-pos/order-management/exchange-refund) | 高 |
| 有赞 | 门店换货：选原订单 → 退换货 → 换货 → 选退回商品 + **添加要换的新商品** → 按**同价 / 补差价 / 退差价**结算；原「跨商品换货」开关已下线，统一走该入口 | [有赞换货规则](https://www.youzan.com/wenwen/questions/youzan-product-exchange-setup) | 中 |
| Square | Return 与 **Exchange** 是同一入口的两个分支；退货时可勾选 **restock** 或 **skip this step** | [Process a return or exchange](https://squareup.com/help/us/en/article/6350-process-a-return-or-exchange-with-square-for-retail) | 高 |
| Oracle Xstore | 同一笔退货交易内可做**串号交换**（换同款不同串号），套件（kit）必须整套退 | [Return Transactions 25.0](https://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/25.0/rpxmo/return-transactions.htm) | 高 |
| 有赞（边界） | 若按「退货重购」执行，必须同时核对**原单退款、新单价格与会员优惠**，避免重复收钱或库存遗漏 | [门店退货处理](https://www.youzan.com/doc/retail-store/refund-order) | 中 |

**结论**：**换货不是第三种单据**，而是「退货单 + 新交易」两张单的组合，差额 = 新交易应收 − 退货应退。

- 我方 spec 没有 exchange 概念；如果直接不建，会丢「这两张单是一次换货」的业务事实（售后统计、店员绩效、顾客体验都会断）；
- 建议**不建 exchange 对象**，但在 `retail_returns` 增 `exchange_transaction_id`（可空），由退货单指向新交易（D-R83）；
- 明确禁止「负价商品行」表达换货——那是把换货塞进一张交易，会让折扣分摊、税务、日结三方全错。

---

## 6. 回库段与处置

| 产品 | 事实 | 来源 | 置信度 |
|---|---|---|---|
| D365 Commerce | 退货可按**退货库位**（return location）落库，按商品 / 退货原因码配置；原因码不匹配时落到默认退货库位；库位可设 **Block inventory** | [Create returns in POS](https://learn.microsoft.com/en-ca/dynamics365/commerce/pos-returns) | 高 |
| D365 Supply Chain | 退货要同时给 **reason code**（为什么退）与 **disposition code + disposition action**（退回的货怎么处理：入库 / 报废 / 退款不退货 / 退客户） | [Specify how to dispose of returned items](https://learn.microsoft.com/fil-ph/dynamics365/supply-chain/sales-marketing/specify-how-to-dispose-of-returned-items) ｜ [Sales returns](https://learn.microsoft.com/en-gb/dynamics365/supply-chain/sales-marketing/sales-returns) | 高 |
| 有赞 | 明确区分「**仅退款**」与「退货入库」，并要求核对**验收方式**；商品损坏**不能简单按可售库存恢复** | [门店退货处理](https://www.youzan.com/doc/retail-store/refund-order) | 中 |
| 微盟 | 「退款并退货入库」需填**入库数量**；「仅退款」库存不变 | [收银台退款使用说明](https://help.weimob.com/details/2502) | 中 |
| Square | 退货时可勾选 **restock**（回库）或 **skip**（不回库） | [Process a return or exchange](https://squareup.com/help/us/en/article/6350-process-a-return-or-exchange-with-square-for-retail) | 高 |
| 思迅 | 破损商品可做**报损**、可做**供应商索赔**，全程线上审批、单据留存 | [退货换货选型指南](https://www.siss.com.cn/Phone/IndustryShareDetails?shareId=78) | 中 |

**结论**：头部把「回不回库」和「回哪个状态」拆开表达（restock/skip + disposition/return location + block inventory）。我方现在是：

- `is_restock`（布尔）+ `return_stock_status ∈ {unrestricted, blocked}`（自建枚举）；
- 平台已有 `inventory_disposition ∈ {restock, scrap, repair, return_to_vendor, return_to_customer, none}`（`sales_order_line`）与 `stock_status ∈ {unrestricted, blocked}`（`inventory_balance`）；

→ **同一事实两套表达**。建议 D-R84：删 `is_restock`，`return_stock_status` 改为复用 `stock_status` 值域并置 `readonly_always`，处置语义用 `inventory_disposition` 落库；`damaged` 不是 `stock_segment_type` 的新值（沿用 D-R3）。

---

## 7. 跨店退货：三个归属必须分开

| 产品 | 事实 | 来源 | 置信度 |
|---|---|---|---|
| Oracle Xstore | 退货税率**由原小票上的原店号决定**；原店号缺失（无原单 / 未验证）时用**退货门店**税率 | [Return Transactions 25.0](https://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/25.0/rpxmo/return-transactions.htm) | 高 |
| Oracle Xstore | 跨境退货可被门店策略**直接禁止**（提示不可处理） | 同上 | 高 |
| 思迅天店 | 连锁版支持**跨店退换货**：调取原销售单据完成退换，售后记录**总部后台统一留存** | [思迅天店 FAQ](https://www.td365.com.cn/newsportal/detail/16809) | 中 |
| 我方 spec | `store_id ≠ 原交易 store_id` 需：原店/本店 `store_profile` 允许 + 权限点 + 审计；**库存回本店**，损耗归属按配置（默认本店承担） | §4.4.7 不变量 3 | — |

**结论**：跨店退货有**三个不同归属**，混在一起必错：

| 归属 | 应落到 | 理由 |
|---|---|---|
| 资金归属 | **本店** `register_id` / `shift_id` / `business_date` | 钱从本店钱箱出去，日结必须在本店体现 |
| 库存归属 | **本店** `location_id` | 货在本店，回库只能回本店（spec 已定） |
| 税务归属 | **原店** `tax_code_id` 快照（无原单才用本店） | Xstore 原文；否则跨税率门店退货会多退/少退税 |

此外，**原店可能已日结**：此时不得回写原店日结（R6 不变量 1），只能在本店日结反映，并给原店生成调整任务（D-R85）。

---

## 8. 离线退货

| 产品 | 事实 | 来源 | 置信度 |
|---|---|---|---|
| Oracle Xstore | 断连时可在 Offline POS 手工录退货；退款需填金额与**授权码**；给顾客 **UUID QR 码**便于联网后补打小票；**所有离线交易须在关店前批准/驳回** | [Return Transactions 22.0](http://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/22.0/rpxmo/return-transactions.htm) ｜ [25.0](https://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/25.0/rpxmo/return-transactions.htm) | 高 |
| D365 Commerce | 离线时**只能退「离线创建且仍在离线库」的交易**；若该单已同步到线上，系统直接报错（防止重复退），并提示可去另一台 POS 退 | [Create returns in POS](https://learn.microsoft.com/en-ca/dynamics365/commerce/pos-returns) | 高 |
| D365 Commerce | 离线可退量来自**渠道侧同步**，可能过期；系统给警告但仍然放行，超退最终在总部过账时报错 | 同上 | 高 |
| 我方 R4 | 已有离线幂等键 `(store_id, device_id, local_seq)`，`submit` 命中返回原单 + `duplicate=true` | [research-retail-pos-transaction-2026-12-14.md](file:///d:/filework/excel-to-diagram/docs/specs/research-retail-pos-transaction-2026-12-14.md) D-R48 | — |

**结论**：头部把离线退货当**高风险待确认凭证**，不是「客户端自说自话的账」。我们没有 POS 前端做人工审阅，因此：

- 一期建议**默认拒绝离线退货**（参数 `retail.allow_offline_return=false`）；
- 若必须放开：`offline=true` 的退货单一律 `pending_approval`，**不自动回库、不自动退款**，审批后才过账（D-R86）。

---

## 9. 退货与日结 / 班次 / 任务边界

| 事实 | 来源 | 置信度 |
|---|---|---|
| 退货退款在日结里必须**能定位到单据**（哪一单退、哪一笔抹零、哪一笔退款），Shopify 的现金报表把退款从 gross 扣成 net | [research-retail-day-close-2026-12-14.md](file:///d:/filework/excel-to-diagram/docs/specs/research-retail-day-close-2026-12-14.md) §0 #9 | 高 |
| 退货计入**发生时**的营业日 / 班次；原单所在营业日已日结的，**不回写**，只影响本次 | R6 §4.4.8 不变量 1 / D-R48 | — |
| 退款支付行必须是**负向 `retail_payment`**，日结按 tender 汇总时与销售相抵 | 我方 R4 / R6 契约 | — |

**结论**（给 R5 的实现约束）：

1. 退货单必须有 `business_date` / `shift_id` / `register_id`（已有），**不允许**沿用原单的营业日；
2. 退款 = 负向支付行，`tender_type` 必须与 `refund_tender_type` 一致；
3. 日结前若退款仍 `pending` / `failed`，按 R6 的硬阻断口径处理（不许关账）；
4. 日结后到达的退货单正常过账，但**不改日结快照**，只生成调整任务（`tasks.origin_key` 唯一）。

---

## 10. 审批与审计

| 产品 | 事实 | 来源 | 置信度 |
|---|---|---|---|
| 思迅 | **大额退货、无小票退货要有授权环节**；谁退的、谁批的、货回没回库事后可查；敏感操作记录账号 / 时间 / 修改前后内容，异常推送总部稽核 | [退货换货选型指南](https://www.siss.com.cn/Phone/IndustryShareDetails?shareId=78) | 中 |
| 思迅 | 「退货超过额度，单子**自动转店长审批**」，收银员点不了，店长手机放行 | [权限管理](https://www.siss.com.cn/Phone/IndustryShareDetails?shareId=26) | 中 |
| Oracle Xstore | 盲退超额度 / 历史查不到商品继续退，都要**经理覆盖**；盲退是否允许打折是独立配置 | [22.0](http://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/22.0/rpxug/return-transactions.htm) ｜ [23.0](http://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/23.0/rpxmo/return-transactions.htm) | 高 |
| D365 Commerce | 不可退商品的例外需要 **「Allow return of non-returnable items」** 专用 POS 权限 | [Create returns in POS](https://learn.microsoft.com/en-ca/dynamics365/commerce/pos-returns) | 高 |
| 行业实践 | 退货欺诈防控依赖：**限时、要证件、禁现金退款、留存记录** | [Shopify 退货欺诈](https://www.shopify.com/hk-en/blog/return-fraud) ｜ [NBCC 退款欺诈](https://nbcc.police.uk/images/guidance_download/pdf/Refund%20Fraud.pdf) | 中 |

**结论**：审批触发点应是**一张显式集合**，而不是零散 `if`：

| 触发条件 | 审批 | 依据 |
|---|---|---|
| 无原单（`original_transaction_id` 空） | 强制 | D-R8 / Xstore blind |
| 跨店（`store_id ≠ original_store_id`） | 强制 | spec 不变量 3 / 思迅跨店 |
| 换渠道退款（实际 tender ≠ 原 tender） | 强制 + 权限 | D365 政策覆盖 |
| 超过无单额度 / 退货期限 | 强制 | Xstore 额度 / 思迅超限 |
| 商品不可退（`items.is_returnable=false`） | 强制 + 专用权限 | D365 Block item return |
| 退款额 > 原行净额 − 已退额 | **直接拒绝**（不是审批） | 财务硬约束 |
| 离线退货 | 强制 | D-R86 |

---

## 11. 我方 R5 骨架 vs 头部：差距表

| 维度 | 我方现状（[retail_returns.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/retail_returns.yaml) / [retail_return_lines.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/retail_return_lines.yaml)） | 头部 | 差距 |
|---|---|---|---|
| 原单引用 | `original_transaction_id` 可空 + 审批 | 必须能定位原单；无单=降级路径 | ⚠️ 缺额度 / 退款方式限制 |
| 跨店 | `original_store_id` 已有；`store_id` 为本店 | 三归属分离（资金 / 库存 / 税务） | ⚠️ 缺「税务按原店」与「原店已日结」处理 |
| 可退量 | 注释写了不变量，无落点 | Available to return + RTS + 渠道同步 | ❌ 无只读投影 / 无过账二次校验 |
| 退款方式 | `refund_tender_mode`（二值） | 矩阵 + 覆盖权限 + 实际 tender | ❌ 粒度不足 |
| 实际退款 tender | 无 | 必须有（日结按 tender 汇总） | ❌ 缺字段 |
| 换货 | 无 | 退货 + 新销售组合 | ❌ 无关联键 |
| 回库 | `is_restock` + `return_stock_status`（自建枚举） | disposition + return location + block | ⚠️ 双表达，需收敛 |
| 不可退商品 | 无 | 商品 / 类目级 Block + 例外权限 | ❌ 缺 `items.is_returnable` |
| 退货期限 | 无 | 政策窗口（30 天等） | ❌ 缺参数 |
| 优惠 / 券 / 积分 | 无 | 券核销回退规则、积分余额自动退回 | ❌ 边界未声明 |
| 成本回冲 | 无 | 按原销售成本反向冲销 COGS | ❌ 缺口径 |
| 离线 | R4 有幂等键 | 离线退货受限 + 事后审阅 | ⚠️ R5 未约束 |
| 审批 | 三处隐式（无单 / 跨店 / override） | 显式触发集合 + 专用权限 | ⚠️ 需显式化 |

---

## 12. 裁决建议（D-R80 – D-R90，接续 §12.7.12 的 D-R79）

| 编号 | 裁决 | 理由 / 外部依据 |
|---|---|---|
| **D-R80** | **无单退货例外化**：`original_transaction_id` 为空时，强制 `pending_approval`；实际退款 tender 仅允许 `{cash, stored_value/gift_card}`（禁原路），金额受参数 `retail.no_receipt_return_limit` 限制（0 = 禁止无单退货） | Xstore 盲退额度 + 经理授权；行业「无票按最低价 / 禁现金」实践 |
| **D-R81** | **可退量单一事实**：新增只读投影 `v_retail_returnable_lines`（原行 `quantity` − Σ 已过账退货 `quantity`）；过账事务内二次校验；`retail_return_lines` **不存储** 已退量 | D365 Available to return + RTS + 过账报错 |
| **D-R82** | **退款 tender 矩阵**：保留 `refund_tender_mode`；新增 `refund_tender_type`（实际退款 tender，必填）；允许集合由参数 `retail.refund_tender_matrix`（JSON：原 tender → 允许列表）决定；不在集合内 ⇒ 需 `retail.return_override_tender` 权限 + 审批 + 审计 | D365 渠道退货政策 + 「经理可否覆盖」+ 专用权限 |
| **D-R83** | **换货组合化**：不建 `retail_exchange` 对象；`retail_returns` 增 `exchange_transaction_id`（可空，指向新交易）；差价 = 新交易应收 − 退货应退；**禁止负价商品行** | Shopify / 有赞 / Square / Xstore 一致 |
| **D-R84** | **处置字段收敛**：删除 `is_restock`；`return_stock_status` 复用 `stock_status` 值域（`unrestricted/blocked`）并置 `readonly_always`；处置语义落 `inventory_disposition`（与 `sales_order_line` 同值域）；`damaged` 不新增 `stock_segment_type` 值 | 单一事实源；D365 disposition + return location；我方已有枚举 |
| **D-R85** | **跨店三归属**：退款入本店班次、库存回本店、税务用原店 `tax_code_id` 快照（无原单用本店）；原店已日结 ⇒ 不回写，生成原店调整任务 | Xstore 原店税率；思迅跨店退换；R6 不变量 1 |
| **D-R86** | **离线退货收紧**：`offline=true` 一律 `pending_approval`，不自动回库、不自动退款；一期参数 `retail.allow_offline_return=false` 直接拒绝 | Xstore 离线单须审阅；D365 离线退货受限 |
| **D-R87** | **商品级不可退**：`items` 增 `is_returnable`（默认 true）；R5 过账守卫校验；例外需 `retail.return_nonreturnable` 权限 + 审计 | D365 Block item return / Toggle return eligibility |
| **D-R88** | **优惠与权益回退边界**：退款额 ≤ 原行 `line_net` 快照 − 已退额；券 / 积分 / 储值回退由会员 / 促销域负责，R5 只落 `loyalty_reversal_ref`（可空）；**禁止按原价退** | 思迅券核销回退规则；微盟积分余额自动退回 |
| **D-R89** | **退货期限与价保**：`store_profile` 增 `return_window_days` / `price_adjust_window_days`（0 = 不限）；超窗口 ⇒ 审批；`price_adjust` 只退差额且必须引用原行 | IKEA 30 天价保；Xstore 政策化 |
| **D-R90** | **成本回冲口径**：回库成本取原销售 `inventory_transactions` 的成本快照（成本层），**不在退货行复制 `unit_cost`**；若成本域无可引用快照，先在成本域补「销售成本引用」再实现 R5 | RMS `TRAN_CODE 4` 反向冲销收入与 COGS |

---

## 13. 对 §4.4.7 的增补点（字段 / 枚举 / 守卫 / 视图 / 端点）

| 位置 | 增补 | 说明 |
|---|---|---|
| `retail_returns` | `refund_tender_type`（必填） | 实际退款 tender，日结汇总依据（D-R82） |
| `retail_returns` | `exchange_transaction_id`（可空） | 换货关联新交易（D-R83） |
| `retail_returns` | `offline`（bool，默认 false） | 离线退货标记（D-R86） |
| `retail_returns` | `approval_request_id`（可空） | 与 `change_request` / 审批域统一（不新建审批对象） |
| `retail_returns` | `reversal_of_return_id`（可空） | 已过账退货只能反向冲正（新单），不能改单 |
| `retail_return_lines` | `inventory_disposition`（必填，枚举同 `sales_order_line`） | 取代 `is_restock`（D-R84） |
| `retail_return_lines` | `original_tax_code_id`（可空） | 原行税码快照，红冲 / 跨店税务归属（D-R85） |
| `retail_return_lines` | `return_stock_status`（只读） | 由 service 按 disposition 派生，值域复用 `stock_status` |
| `retail_return_lines` | `loyalty_reversal_ref`（可空） | 券 / 积分 / 储值回退的外部引用（D-R88） |
| 枚举 `reason_code` | 与 spec §4.4.7 对齐 | YAML 已含 `price_adjust`，spec 表格未列，需同步 |
| 状态机 | `posted` 终态；`rejected` 终态；新增 `voided` 或「反向冲正单」 | 过账后不可改（头 `posted` 已定，需补冲正口径） |
| 守卫 | `retail_return_post` / `retail_return_approve` / `retail_return_void` | 动作守卫三件套（D-R75 口径） |
| 视图 | `v_retail_returnable_lines`、`v_retail_return_refund_summary` | 可退量 + 按 tender 退款汇总（D-R81） |
| 参数 | `retail.no_receipt_return_limit`、`retail.refund_tender_matrix`、`retail.allow_offline_return`、`retail.return_window_days` | 与 R1/R4/R6 参数同族命名 |
| 不变量 | ①超退 ②退款额 ≤ 原行净额 − 已退额 ③换渠道需权限 ④无单需额度 + 审批 ⑤跨店三归属 ⑥回库只进 `owned` 段 ⑦已过账不可改 | 写成 §4.4.7 显式编号 |

---

## 14. 风险与开放问题

1. **会员维度缺失**：头部无票退货常靠「会员码 / 手机号」定位原单；我方会员域在边界外，一期只能按票号退，二期需补 `retail_transactions` ← 会员标识 的反查路径。
2. **序列号 / 批次退货**：D365 有专门的 serial return 校验；我方 `retail_transaction_lines` 无序列号维度，退货只能按行数量校验（同款不同件不可辨）。
3. **换货的「一次换多张单」**：`exchange_transaction_id` 只能表达 1:1；若一次换货拆成多笔新交易，需要关联表或复用 `promotion_hits` 式 JSON 引用（建议一期只支持 1:1）。
4. **跨店 + 加盟**：D-R11 三档治理下，加盟店跨店退货的损耗归属可能与直营相反，`store_profile` 需按「门店类型」而非「门店」配置。
5. **税务红冲**：本期不做发票，只落 `tax_amount`；中国境内需红字发票 / 冲减当期销项（增值税法实施条例第十三条），属财务域，R5 只保证「税码与金额可复算」。
6. **退款失败的挂账**：微盟支持「失败后换方式重试」，我方需定义 `refund_payment` 的 `failed` 状态与重试幂等，否则日结会出现「应收已退、实际未退」。

---

## 15. 来源清单

- Oracle Xstore：[Return Transactions 25.0](https://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/25.0/rpxmo/return-transactions.htm) ｜ [23.0 用户指南](http://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/23.0/rpxug/return-transactions.htm) ｜ [22.0 盲退额度](http://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/22.0/rpxug/return-transactions.htm) ｜ [22.0 离线退货](http://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/22.0/rpxmo/return-transactions.htm) ｜ [23.0 经理覆盖](http://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/23.0/rpxmo/return-transactions.htm) ｜ [7.0 用户指南 PDF](https://docs.oracle.com/cd/E62106_01/xpos/pdf/7/Xstore%20User%20Guide_ver7.0.pdf) ｜ [Configurator 盲退打折](http://docs.oracle.com/en/industries/retail/retail-xstore-cloud/22.0/xocug/configurator1.htm)
- Oracle Retail OMS：[Returns/Refunds](http://docs.oracle.com/en/industries/retail/retail-oms-suite-cloud/26.1.101.0/rommh/returnsRefunds.htm) ｜ [Return Reason Codes (WRTR)](http://docs.oracle.com/cd/E68434_01/oroms/pdf/151/cws_help/WRTR.htm) ｜ [RMS Stock Ledger（第三方）](https://blog.retailcoder.com/blog/rms-stock-ledger)
- D365 Commerce：[Create returns in POS](https://learn.microsoft.com/en-ca/dynamics365/commerce/pos-returns) ｜ [渠道退货与退款政策](https://learn.microsoft.com/zh-cn/dynamics365/commerce/refund_policy_returns) ｜ [退货处置方式](https://learn.microsoft.com/fil-ph/dynamics365/supply-chain/sales-marketing/specify-how-to-dispose-of-returned-items) ｜ [Sales returns](https://learn.microsoft.com/en-gb/dynamics365/supply-chain/sales-marketing/sales-returns)
- Shopify：[Exchanges](https://help.shopify.com/en/manual/sell-in-person/shopify-pos/order-management/exchange-item) ｜ [Exchange or refund](https://help.shopify.com/en/manual/sell-in-person/shopify-pos/order-management/exchange-refund) ｜ [Refunding orders](https://help.shopify.com/en/manual/orders/refunds-returns/refunding-orders) ｜ [Interac 退款](https://help.shopify.com/en/manual/sell-in-person/shopify-pos/payment-management/refund-interac-payments) ｜ [Return fraud](https://www.shopify.com/hk-en/blog/return-fraud)
- Square：[Process a return or exchange](https://squareup.com/help/us/en/article/6350-process-a-return-or-exchange-with-square-for-retail)
- 国内：[银豹退货权限](http://pospal.cn/helphtml/help_21.html) ｜ [银豹退货、反结账](https://blog.pospal.cn/kb/340) ｜ [思迅退货换货](https://www.siss.com.cn/Phone/IndustryShareDetails?shareId=78) ｜ [思迅权限与超限审批](https://www.siss.com.cn/Phone/IndustryShareDetails?shareId=26) ｜ [思迅天店跨店退换](https://www.td365.com.cn/newsportal/detail/16809) ｜ [有赞门店退货](https://www.youzan.com/doc/retail-store/refund-order) ｜ [有赞换货规则](https://www.youzan.com/wenwen/questions/youzan-product-exchange-setup) ｜ [微盟收银台退款](https://help.weimob.com/details/2502)
- 政策 / 税务 / 实践：[IKEA 30 天价保](https://www.ikea.com/ph/en/customer-service/terms-conditions/ikea-family-price-protection-terms-and-conditions-pubabd33210/) ｜ [增值税法实施条例 第十三条](https://fgk.chinatax.gov.cn/zcfgk/c100010/c5246349/content.html) ｜ [红字数电发票规则](https://www.gov.cn/zhengce/202411/content_6989160.htm) ｜ [Michigan 无票退货提示](https://www.michigan.gov/consumerprotection/protect-yourself/consumer-alerts/shopping/avoiding-unhappy-returns) ｜ [US Chamber 退货政策](https://www.uschamber.com/co/grow/customers/how-to-write-refund-and-return-policy) ｜ [NBCC 退款欺诈](https://nbcc.police.uk/images/guidance_download/pdf/Refund%20Fraud.pdf)
