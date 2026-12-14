# Retail R0 评审记录（字段评审 · 样本画像 · 通用性裁决）

> 依据：`docs/specs/spec-retail-module-scope-2026-12-13.md` v0.8 §11.3 / §12.1 R0。
> 交付物③字段评审、④样本画像，另附本轮三条通用性裁决与 R0 门禁结果。
> 结论只约束 schema 骨架语义，**不含 DDL**；建表在 R1–R6 各自的迁移里落。

---

## 1. 评审范围

| 项 | 内容 |
|---|---|
| 对象 | 18 个对象组 / 20 张表（`meta/schemas/` 新增 20 个 YAML） |
| 方法 | 以 §4.4 每节的「不变量」逐条对照 YAML 的 `business_key` / `indexes` / `relations` / `enum_values` / `semantics` / `ui` |
| 判定口径 | ① 不变量在 schema 层能被静态表达（唯一键、非空、枚举、只读通道）→ 通过；② 只能靠服务层保证 → 记为「服务层不变量」，写入 R1–R6 的验收项 |

---

## 2. 三条重点不变量（§11.3 指定）

### 2.1 交易 `posted` 不可变

- **结论：通过（结构层已封堵）**。
- `retail_transaction` 只保留 `reversal_of_transaction_id`（指向原单）+ 反查索引，**已删除** `is_reversed` / `reversed_by_transaction_id` 两个回写字段——否则冲正时必然回写已 posted 的原单，与「不可变」直接冲突。
- `status` 与 `posting_state` 正交：`status` 只管业务态（completed / voided …），`posting_state` 只管过账态（pending / posted / failed / reversed），冲正不改原单任何字段。
- **服务层不变量（R4 验收）**：任何 update 已 `posted` 交易的调用必须抛错；冲正只允许新建 `reversal_of_transaction_id` 交易 + 反向支付行。

### 2.2 班次 `blind_closed` 释放收银台

- **结论：通过（结构层部分表达，其余转服务层）**。
- `store_shift` 唯一键 `(store_id, business_date, register_id, shift_no)` + 索引 `(register_id, status)`；「同一收银台同一时刻最多一个 open 班次」由部分唯一索引在 R1 迁移里落（`status='open'` 条件唯一）。
- `cash_drawer_session` 挂 `store_shift`，`opening_float` 为 `semantics.readonly_always: true`，不参与账务（D-R22）。
- **服务层不变量（R1 验收）**：`blind_closed` 是终态前的最后一步，进入后立即释放 `register`；同一 `register_id` 再开班次必须成功，不得要求先 `closed`。盲关后补录只走 `store_shift_declaration` 新增行，不回写班次。

### 2.3 退货累计量约束

- **结论：通过（结构层缺一列，已在服务层约束）**。
- `retail_return_line.original_line_id` 可空（无原单退货需在线授权），非空时强引用原交易行；`quantity` 为正数。
- **服务层不变量（R5 验收）**：`Σ retail_return_line.quantity (by original_line_id, status='posted') ≤ retail_transaction_line.quantity`，并发下用原行 `SELECT … FOR UPDATE` 串行化；超量 → 400 VALIDATION。
- 决策：**不加** `returned_qty` 冗余列到交易行（会形成第二真源，且退货可冲正）。

---

## 3. 三处偏差的裁决

| # | 偏差 | 裁决 | 理由 |
|---|---|---|---|
| 1 | `retail_return_line`：spec 写 `restock` + `stock_segment`，实现为 `is_restock` + `return_stock_status ∈ {unrestricted, blocked}` | **保留实现** | 平台 `stock_segment_type` 无 damaged 段；报损用 `stock_status='blocked'` 表达，避免新造第二个分段枚举（D-R3 不扩货权枚举）。`is_restock` 满足 LINT-6 的 `is_` 前缀 |
| 2 | `store_day_close` 多出 `transaction_count` / `sales_net_amount` / `refund_amount` / `discount_amount` | **保留** | 四者均为 `semantics.readonly_always: true` 的快照，只由日结服务写入，不参与账务计算（D-R22 允许快照不当账）；§4.2 的「日结汇总视图」仍按只读投影实现，不复制这些列做二次计算 |
| 3 | `promotion_rule.type` 命名为 `type`（不是 `rule_type`） | **保留 `type`** | 与 §4.4.6 表头一致；`type` 为 SQL 保留字风险已由 `db_column: type` 显式声明承担，PG 侧加引号即可（R3 迁移注意） |
| 4 | `retail_transaction_discount.source` 枚举含 `adjustment` | **保留** | §6.1 第 5 条离线改价差异需落一条 `adjustment` 折扣行留痕，且不回改已成交金额 |
| 5 | `retail_return` 补 `refund_payment_id` | **保留** | §4.4.7 要求；`refund_tender_mode='same_as_original'` 时非空（服务层校验） |

---

## 4. 三条通用性裁决（shift / payment / promotion）

| 对象 | 结论 | 依据 |
|---|---|---|
| `store_shift` | **专属，不做通用班次** | 平台已有两层「班次」：D04 `shift`（时段模板，挂 `calendar_shift`）、D10 `attendance_shift_pattern`（考勤模式）。零售要的是第三层「营业日实例」，带 `business_date`（开班冻结）、收银台、钱箱、盲关；塞进模板表会变成一半字段可空、业务约束只对零售生效的分支表 |
| `retail_payment` | **专属，不做多态支付表** | 平台无通用收付款单（`payment_term*` 是付款条件，不是支付行）；`retail_payment.transaction_id` 强外键是审计与对账的前提。多态 `owner_type/owner_id` 会丢外键完整性。真正该通用的是 **`tender_type` 枚举**（R1b 播种，门店可扩）：将来财务做收付款新建 D08 `payment`，共用该枚举，不复用零售表 |
| `promotion` 族 | **结构通用，一期归属 D11** | 命名已去零售前缀（`promotion` / `promotion_rule` / `promotion_scope`，域注册 `^promotion`）；规则体 `condition` / `benefit` 为声明式 JSON；范围 `scope_type + scope_ref` 已含 store / store_group / store_type / item / item_group / category / member_tier。一期只有零售用例（D-R5 exclusive、`best_price` 预留），将来 B2B 订单促销**迁域不复制表**（只改 baseline 的 definitions / allowed_layers） |

> 反例备忘：`rate_table` / `pricing_determination` 是取价链路（X3），`rebate_*` 是事后按量返利（D01），二者都不能替代「交易时行级优惠」，所以 promotion 不能"复用"它们。

---

## 5. 样本画像：三家直营门店的一天

> 目的：验证 R1–R6 的期次切分。三店共用同一套对象，差异只在**开关**（价格管控档位、负库存、日清），不产生第四套表。

### 5.1 标准超市（`warehouse_role='store'`，日切 03:00，价格管控=central）

| 时刻 | 动作 | 落到的对象 / 期次 |
|---|---|---|
| 07:30 | 店长开班，选收银台 1，录入备用金 2000 | `store_shift`(open) + `cash_drawer_session`(opening_float) — R1 |
| 08:00 | 收货：供应商送货 120 行，差异 2 行 | `receipt`（复用）+ `store_receipt_note` 差异行 + `tasks` — R2 |
| 09:00–12:00 | 正常收银 300 单 | `retail_transaction` / `_line` / `retail_payment` / `retail_transaction_discount` — R4 |
| 11:20 | 「满 100 减 10」命中 47 单 | `promotion` / `promotion_rule` / `promotion_scope` 求值 + 行级快照 — R3 |
| 12:10 | 一笔退货（原单来自本店 09:40） | `retail_return` / `_line`（引用 `original_line_id`）+ 反向支付行 — R5 |
| 14:00 | 生鲜区临期折价 | `store_stock_clearance` / `_line`（折价档位 + 报损）— R3 |
| 15:30 | 收银台 1 盲关，点钞 8600，账实差 -12 | `store_shift`(blind_closed) + `store_shift_declaration`；差异 → `tasks`；释放收银台 1 — R1 |
| 16:00 | 收银台 2 开班（复用同一设备） | 验证 2.2 的「释放即可再开」 — R1 |
| 次日 03:10 | 日结关账 | `store_day_close` / `_line`：`expected_by_tender` / `declared_by_tender` / `diff_by_tender` 快照 + 差异任务 — R6 |
| 次日 04:00 | 补传昨晚离线 3 单（`occurred_at` 在 23:50） | `/retail/transactions/{id}/sync`，`settlement_posted=false` → 调整凭证 + 任务（D-R20）— R4 |

**验证结论**：① 日切 03:00 使 23:50 的交易归前一日，但补传发生在关账后 → 必须走 D-R20 调整，不能改历史日结；② 班次与钱箱分层（班次四态 / 钱箱备用金）缺一不可；③ 促销只出现在 R3、不被 R4 反向依赖（R4 只存快照引用）。

### 5.2 便利店（日切 00:00，价格管控=store_limited，负库存=off）

| 时刻 | 动作 | 与标准超市的差异 |
|---|---|---|
| 06:50 | 单人班次开班，无独立钱箱盘点 | 同一 `store_shift`，`cash_drawer_session` 一条即可 |
| 全天 | 高频小单（800+），大量扫码 PLU | 依赖 `item_barcodes` 一品多码（R2 跨域）；称重商品缺 PLU 直接拒单（400） |
| 22:00 | 鲜食日清：清零 + 报损 | `store_stock_clearance` 同表，`cutoff_time` 更早，`disposal_mode` 侧重报损 |
| 00:05 | 日结 | 日切 00:00 ⇒ 跨零点交易归属次日，验证 `resolve_business_date` 单入口 |

**验证结论**：日切值是**门店级参数**（`store_profile.day_cutoff_time`），不是全局常量；同一套对象能覆盖 00:00 与 03:00 两种形态。

### 5.3 生鲜店（日切 03:00，价格管控=central，临期折价 3 档）

| 时刻 | 动作 | 与标准超市的差异 |
|---|---|---|
| 07:00 | 收货按「剩余保质期」拒收 | 需 `items.min_remaining_shelf_life_days`（跨域 spec I-06），`store_receipt_note` 记录拒收原因 |
| 全天 | 称重商品按实际重量成交 | `retail_transaction_line.quantity` 为重量；`uom_id` 非 base_uom 时库存仍按 `base_uom` 记账（跨域 I-11） |
| 18:00 / 20:00 / 21:30 | 三档临期折价 | `store_stock_clearance_line.discount_tiers` JSON（三档），折扣落 `retail_transaction_discount(source='promotion' 或 'manual')` |
| 闭店 | 未售临期品报损 | `store_stock_clearance_line(disposal_mode='scrap')` + `stock_status='blocked'` |

**验证结论**：生鲜不新增表，只新增**参数与档位**；「临期折价」与「促销」共用折扣落账通道，但求值入口不同（清仓是批处理，促销是行级求值）——R3 需保证两者不双算。

### 5.4 期次切分回归

| 期 | 是否被三店画像覆盖 | 反例（会被打回） |
|---|---|---|
| R1 门店与班次 | 全店 | 若把 `business_date` 做成全局参数 → 便利店跨零点算错 |
| R2 门店库存作业 | 全店 | 若把一品多码放到 R2 之后 → 便利店无法开单 |
| R3 价格与促销 | 全店 | 若清仓与促销共用求值入口 → 生鲜双算 |
| R4 POS 交易 | 全店 | 若交易日结后不可补传 → 标准超市 04:00 场景失败 |
| R5 退货 | 全店 | 若无原单退货也要离线可用 → 与 §6.1 白名单冲突 |
| R6 日结 | 全店 | 若把补传交易塞进历史日结 → D-R20 违反 |

---

## 6. R0 门禁与产物

| 项 | 结果 |
|---|---|
| 域注册 D11（`domains.order` / `definitions` / `allowed_layers`） | 完成；`^store_` `^retail_` `^promotion` `^cash_drawer_` |
| 20 张表骨架 YAML | 完成（先骨架 + 唯一键 + 枚举，无迁移） |
| 菜单层级前缀 | 完成：`menu_layering.GROUPS` 增 `retail-operations`（sort 25），`_BO_RULES` 增 `^(store_\|retail_\|promotion\|cash_drawer_)` |
| 权限维度 | 完成：`dimension_object_mapping.yaml` 增 `location` 维度（generic，`value_table: locations`，`filter_through_hierarchy: true`，priority 65），9 张表登记 `store_id` / `location_id` |
| §12.2 六条门禁 | 全绿（`sync_schema` / `schema_lint --fail-on-stale` / `gen_tenant_tables` / `gen_uid_type_codes` / `declaration_gate` / `validate_ui_view_config`） |
| 维度映射测试 | `test_dimension_mapping_position.py` 10 passed |

**已知遗留（非本轮引入）**：`test_menu_reachability.py` 中 `engineering_change-list` 双入口失败为存量问题；`retail-operations` 分组需本地 `architecture.db` 菜单同步后才非空（服务启动时 `menu_auto_generator` 会按 schema 自动生成，R1 迁移后自然满足）。

---

## 7. R1 待补

1. `v560`：6 张表 DDL（含 `store_shift` 的 `status='open'` 部分唯一索引）+ `location.warehouse_role='store'` 校验。
2. `v561`：枚举种子 `tender_type`（DB 枚举，门店可扩）/ `store_shift_status` / `shift_declaration_type` / `cash_movement_type`。
3. 菜单：`retail-operations` 下 20 条列表入口由 `menu_auto_generator` 生成后核对父级归属。
4. 服务层不变量：§2.1 / §2.2 / §2.3 三条验收用例先写（R1 起逐期补齐）。
5. 控制参数：`retail.restock_lead_days` / `retail.auto_replenish`（R2 随 `seeds.control_parameters` 落）。
