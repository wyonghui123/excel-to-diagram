# 供应商门户（Supplier Portal）协同 Spec

> 版本 v0.1 · 2026-11-20 · 状态：**草案（未评审，未实施）**
> 定位：外部供应商与内部供应商的统一门户**视图层 + 动作白名单**，不新增交易对象。
> 依赖：[`spec-intercompany-iso-so-po-2026-11-20.md`](spec-intercompany-iso-so-po-2026-11-20.md)（内部供应商链路）、delivery 统一模型（v296–v302）。

---

## 0. 实现契约摘要

1. 门户 = 只读投影 + 动作白名单；所有写动作必须落到**本方单据**，禁止直接编辑对方单据。
2. 身份二分：本系统 `org`（内部供应商） vs 外部 `party`（外部供应商），由 `party.source` + `party_relation.internal_mark` 判定。
3. 内部供应商复用 SO / outbound delivery / 出库 / AR；不建门户专属单据。
4. 外部供应商用 PO + inbound delivery（ASN）+ receipt + vendor_invoice；**不建 SO**。
5. 统一在 `delivery` 交付事实，不统一在 `SO`。
6. ASN 建 `direction=in`、`status=released` 的 delivery，不过账、不参与 AP/AR 数量。
7. 内部场景不建对账单，复用 pair 匹配清单。
8. 禁止门户改价、改量、直接过账库存。

---

## 1. 目标与非目标

### 1.1 目标

- 外部供应商可完成：PO 确认、ASN 提交、收货差异申诉、发票登记、对账查看。
- 内部供应商可完成：内部 SO 确认、交货、发货过账、AR 查看、pair 匹配状态查看。
- 同一套门户页面与权限框架，按身份分流，不复制两套 UI。

### 1.2 非目标

- 不做供应商侧改价 / 改量 / 改交期承诺（异议只能申请，由采购方改单）。
- 不在门户内做过账（库存、AR、AP 均由服务层执行）。
- 不做 VMI / 寄售的货权库存模型（另立专题）。
- 不建内部对账单，不建外部独立总账。
- 不做付款执行，只展示付款状态（付款域不在本系统）。

---

## 2. 身份与判定

| 身份 | 判定 | 必须具备 | 门户可见 | 门户可写 |
|---|---|---|---|---|
| 内部供应商 | `party.source='org'` 且 `party_relation.internal_mark='internal'` | 销售 / 库存 / 核算职能组织 | 内部 PO（只读）、本方内部 SO、本方交货、本方 AR、pair 匹配状态 | 确认 SO、建/改交货、发货过账、开内部发票 |
| 外部供应商 | `party.source='external'`（或非本系统 org） | 有效的 `supplier_account` | 自己的 PO、ASN、收货结果、对账、发票状态 | 确认 PO、提交 ASN、登记发票、差异申诉 |

判定只做一次，结果用于菜单与动作白名单；**不得在门户代码里另写 `is_internal` 标志**（对齐 INV-IT-1）。

---

## 3. 对象映射

| 场景 | 外部供应商 | 内部供应商 | 落地单据 |
|---|---|---|---|
| 注册准入 | 资质、银行账户、税号审核 | 跳过准入，由 `org_party_mirror_service` 生成镜像 | `supplier_account` / `party` |
| PO 协同 | 确认 / 提异议（改期、改量申请） | 只读；确认动作落内部 SO 确认 | PO / 内部 SO |
| ASN | 提交 ASN（预计到货、箱唛、物流单号） | 交货单本身即 ASN，不重复录入 | `delivery`（in / out） |
| 发货 | 不适用（供应商自行发货，不在本系统过账） | 出库过账 | outbound `delivery` |
| 收货协同 | 查看收货量、拒收量、质检结果，可申诉 | 差异直接进 pair 匹配清单，不申诉 | `receipt` + 行 |
| 对账 | 期间对账单，采购方确认 | 不建对账单，展示 pair 匹配清单 | 外部：对账视图；内部：`match()` |
| 发票 | 登记 / 上传发票，走 PO / GR 匹配 | 禁外部发票；走 AR（卖方）/ AP（买方） | `vendor_invoice` / `customer_invoice` |
| 红字 | 申请贷项，采购方确认 | 红字成对联动（见 ISO spec §1.4-C） | `vendor_invoice` / `customer_invoice` |
| 付款 | 查看付款计划与状态 | 内部结算 / 净额，只读 | 付款域（本系统外） |

---

## 4. ASN 设计（复用 delivery）

### 4.1 方案对比

| 方案 | 做法 | 单一事实 | 扩展性 |
|---|---|---|---|
| A 轻量 | 只在 PO / delivery 回写 `asn_no` | 弱：ASN 行、批次、箱唛无处放 | 差 |
| B 复用 delivery（采用） | ASN 建 `direction=in`、`status=released`、`source='supplier_portal'` 的 delivery；收货时同一张单 `arrived → posted` | 强：交付链只有一条 | 好 |

### 4.2 状态机与守卫

```
draft → released → arrived → posted
                  ↘ cancelled（仅采购方）
```

1. ASN 状态**不参与** `inventory_balances` 累加；`posted` 只能由采购方收货动作触发。
2. ASN 数量**不参与** AP 匹配；AP 数量只认 `receipt_line`。
3. 供应商只能操作自己 PO 关联的 ASN，且只能 `draft / released`；不能 `posted / cancelled`。
4. 同一 PO 行可多次 ASN，累计 ASN 量 ≤ PO 未收量；超发进 exception，不阻断。
5. ASN 幂等键：`supplier_account_id + asn_no`，重复提交返回原单。

---

## 5. 门户动作白名单

| 动作 | 外部 | 内部 | 落到 | 说明 |
|---|---|---|---|---|
| PO 确认 | ✅ | ❌ | PO 确认状态 | 内部供应商不确认 PO |
| SO 确认 | ❌ | ✅ | 内部 SO | 价格只读，来自 PO |
| 提交 ASN | ✅ | ❌ | inbound delivery | 仅 released |
| 建交货 / 发货 | ❌ | ✅ | outbound delivery | 本方法人出库 |
| 收货确认 | ❌ | ❌ | receipt | 仅采购方 |
| 差异申诉 | ✅ | ❌ | exception 清单 | 内部走匹配清单 |
| 登记发票 | ✅ | ❌ | vendor_invoice | 内部禁上传 |
| 开内部发票 | ❌ | ✅ | customer_invoice | AR 锚 SO / 交货 |
| 改价 / 改量 | ❌ | ❌ | — | 只能由采购方改 PO |
| override 匹配 | ❌ | ❌ | — | 仅采购方财务 |

---

## 6. 硬守卫

1. **展示 ≠ 事实**：门户页面全部只读投影；写动作必须映射到本方单据。
2. **内部供应商禁改价**：价格异议只能由买方改 PO 后重新下发。
3. **ASN 不绕库存**：ASN 只写交付通知字段，过账仍由 receipt / shipment 服务执行。
4. **内部不建对账单**：对账展示 pair 匹配清单；单边差异进 exception。
5. **权限最小可见**：集采代采时收货法人可见收货协同但不可见 PO 价格；多段链按 org 隔离，禁止跨 pair 聚合。
6. **身份不落单据**：门户身份只做权限判定，不在单据表写 `is_internal` / `portal_flag`。

---

## 7. 分期

| 阶段 | 内容 | 验收 |
|---|---|---|
| S1 | 只读门户：PO / ASN / 收货 / 发票 / 匹配状态查询（内外共用） | 外部与内部各 1 条只读链路 |
| S2 | 外部写：PO 确认与异议、ASN 提交、发票登记、差异申诉 | 外部闭环，ASN 不过账 |
| S3 | 内部写：SO 确认、交货、pair 匹配清单、内部红字 | 与 ISO P2-2 / P2-3 同步 |

---

## 8. 测试计划

| 编号 | 用例 |
|---|---|
| T-P1 | 外部供应商只能看到自己的 PO 与 ASN，跨供应商不可见 |
| T-P2 | ASN 提交后库存余额不变，`posted` 仅收货动作可触发 |
| T-P3 | 累计 ASN > PO 未收量 → exception，不阻断 |
| T-P4 | 内部供应商确认 SO 后价格不可改（`SO_INTERNAL_PRICE_READONLY`） |
| T-P5 | 外部对账单只汇总 vendor_invoice，不产生独立账 |
| T-P6 | 门户不出现 `is_internal` / `portal_flag` 字段（schema 扫描） |

---

## 9. 待确认

1. 外部供应商协同是否已有第三方 SRM？若有，门户只做集成，不新建。
2. 内部供应商是否真的需要门户身份，还是走内部菜单即可（多数企业选后者）。
3. 外部对账单是新建视图还是 `vendor_invoice` 期间汇总查询。
4. ASN 是否需要行级批次 / 序列号，若需要，先确认 delivery_line 的批次字段能力。
