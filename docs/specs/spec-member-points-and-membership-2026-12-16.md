# Spec：积分与会员（会员账户 · OneID · 等级成长 · 积分账本 · 同意与 PII · 渠道能力矩阵）

| 项 | 内容 |
|---|---|
| 日期 | 2026-12-16 |
| 状态 | **v0.4**（2026-12-16 增补：完成单一事实源（SSOT）与元数据模型驱动审视，细化 M1 实现方案与可执行任务（§8）；修正识别手机号双真源、归属权限改为对象级种子；D-MP-10 B2C 挂点 P1 后置；M1 范围不变，仍为当前唯一必做；O4-T1..T6 已落地并冻结为本域基线） |
| 范围 | `domain=member`：会员账户 / 身份 / 等级 / 积分成长账本 / 同意 / 合并回滚 / 渠道能力矩阵 / 会员 PII |
| 上游母 spec | [`spec-omnichannel-module-scope-2026-12-15.md`](./spec-omnichannel-module-scope-2026-12-15.md) v0.8 §2.5、§3.5、§4.7、§6.5、§7.5、§11.3（O4-T1..T6） |
| 关联 spec | [`spec-pii-permission-adaptation-2026-12-15.md`](./spec-pii-permission-adaptation-2026-12-15.md)（PII reveal 统一入口与权限适配） |
| 契约归属 | 本 spec 生效后，积分与会员域的**口径变更、分期任务、接口与守卫**以本文件为准；与母 spec 冲突处按 §1.3「对齐修订」执行 |
| 迁移真源 | `meta/migrations/v587__omni_member_metadata.py`（唯一建表/种子处；不得新增重复会员表） |

---

## 0. 实现契约摘要（执行期只读本节）

1. **单一事实源**：会员域基线 7 张表 `member_accounts / member_identities / member_tiers / member_growth_ledgers / member_consents / member_merge_logs / member_channel_capabilities`，加 M1 追加事件表 `member_attributions`（见 item 13，唯一归属事实表）；禁止 `omni_member*` 第二套表；禁止会员域读写 `customer_accounts`；订单/零售表不存会员明细或积分字段。注册会员必须挂已有 `parties`（`party_type='person'`）。身份/归属/账本查询只走各自唯一真源表，禁止派生缓存列与第二套归一化实现（D-MP-11）。
2. **身份与登录**：`member_identities` 是外部身份（平台 open_id / union_id / 手机号 hash / 邮箱 hash / 匿名 id）的唯一真源；`status` 仅 `active / unbound / replaced`；同一 `(tenant_id, channel_code, identity_type, identity_value_hash)` 仅允许 1 条 `active`。冲突一律返回 `MEMBER_IDENTITY_CONFLICT`（含候选账户与合并建议）并写审计，禁止静默覆盖。
3. **账本 append-only**：`member_growth_ledgers` 与 `member_merge_logs` 的 DB 触发器拦截**全部** `UPDATE/DELETE`；任何冲正、过期、合并迁移、解绑回滚都只能**追加**流水。
4. **余额口径（D-MP-01）**：
   - `points_balance = max(0, Σ points_delta WHERE status='posted')`
   - `growth_total = max(0, Σ growth_delta WHERE status='posted')`
   - `member_accounts.points_balance / growth_total` 仅为缓存；`recompute_member` 可对账修复并写 `omni.member.ledger_recomputed` 审计。
   - **过期不在查询时按墙钟过滤**：由 `expire_points(moment)` 扫描到期的 `earn` 批次，按成员维度 FIFO 剩余额度追加 `change_type='expire'` 负数流水（`biz_key='expire:{origin_ledger_id}'`、`source_doc_type='expire_job'`、`source_doc_id=原流水id`），原流水 `status` 恒为 `posted`。因此过期任务必须按计划运行，重算只修缓存不替代过期。
5. **幂等**：唯一索引 `(tenant_id, biz_key)`；重复提交返回 `{posted: False, idempotent: True, entry, balance, tier, hits}`，不重复计分（幂等分支不含 `capability` 键，见 §3.4）。
6. **负余额禁令**：`points_delta < 0` 且不足时事务回滚、写 `tasks(task_kind='member_points_insufficient', code='member_points_insufficient:{member_id}:{biz_key}')`、发 `omni.member.points_insufficient`，抛 `MEMBER_POINTS_INSUFFICIENT`（HTTP 409，`details` 含 `required/available/shortfall`）。退货冲正不足时扣至 0，并在 `calc_basis.adjusted=true` 留痕 + 写任务。
7. **等级只升不降（默认）**：`member_tiers.downgrade_enabled=0`；命中更高 `rank` 且 `growth_total >= min_growth` 才升级，写 `omni.member.tier_changed`；降级仅在 M4 按 tier 显式开启后生效。
8. **同意门禁**：`member_consents` 记录 `consent_type ∈ privacy_policy/membership_terms/marketing_sms/marketing_push/marketing_email/platform_data_sharing`、`channel`（默认 `global`）、`status ∈ granted/revoked`、`policy_version`、证据（时间/来源/文本版本/操作人/IP/设备）；未同意或已撤回一律拒绝 `MEMBER_CONSENT_REQUIRED` 并写 `omni.member.consent_denied`。渠道精确行优先，无渠道行回退 `global`。关闭账户前必须无未终止的营销授权（`marketing_sms/marketing_push/marketing_email`）且积分余额为 0。
9. **能力矩阵**：`member_channel_capabilities` 共 13 渠道 × 6 能力 = 78 行种子（自营 `global/pos/web/miniprogram` 除 `stored_value_sync` 外 `supported`；平台渠道默认 `unsupported`）。`supported` 放行；`limited` 放行并返回命中行以透传 `limitation_note`（降级而非静默）；未配置、`unsupported`、`is_enabled=0`、不在 `[valid_from, valid_to)` 一律拒绝 `MEMBER_CHANNEL_CAPABILITY_UNSUPPORTED`（`details` 含 `channel_code/capability/support_status/configured/limitation_note`）。
10. **PII 最小化**：手机号明文仅存 `member_accounts.primary_phone`（`pii.level=L3 / mask=last4 / revealable=true / reveal_permission=member_account:sensitive_read`）；`member_identities.identity_value` 只存掩码值，`identity_value_hash` 存不可逆摘要；列表、聚合、读模型与日志默认掩码，明文仅经统一 `/api/member/pii/reveal`（转发 PII reveal 服务，权限 + 审计）。
11. **测试入口**：`python d:\filework\test.py --root d:\filework\omni-impl-worktree --file <相对路径,...>`（禁 pytest）；本域回归禁新增失败，历史 8 条基线失败不属本域。
12. **会员识别口径（M1，D-MP-07）**：`POST /api/member/resolve` 是收银台/门店识别会员的唯一入口（按 `member_no / phone / member_card / identity`）。只读，仅返回掩码摘要与可用性，不返回 PII 明文（明文 reveal 仍走 `/api/member/pii/reveal`）；入参手机号仅在内存归一化 + hash，不写日志/审计明文。`merged` 自动沿 `merged_into_member_id` 归一到 survivor（≤5 跳，超出 `MEMBER_MERGE_CHAIN_TOO_DEEP` 409）并写审计；`closed` 拒绝 `MEMBER_ACCOUNT_NOT_ACTIVE`(409)；`frozen` 返回 200 但 `usable=false`（不透传会员权益）；成功不逐条写审计，仅拒绝/合并归一流痕。
13. **归属留痕（M1，D-MP-08）**：新增追加型事件表 `member_attributions`（非重复会员表；M1 迁移创建，编号实现时取当前最大值 +1，禁占号），记录 `bind / rebind / release` 事件；当前归属 = 该会员最新事件（事件溯源，**不建缓存列**）。同一会员已有当前归属时再次 `bind` 拒绝 `MEMBER_ATTRIBUTION_ALREADY_BOUND`(409)，改归属须显式 `rebind` 带原因；归属**只留痕不做分账结算**，不改订单/POS 交易表结构。门店注册（`register_channel='pos'` 且带 `register_shop_id`）与首笔带 `member_ref` 的 POS 过账交易自动追加 `bind`（失败不阻塞交易，写审计）。元数据模型驱动交付物：`meta/schemas/member_attribution.yaml` + 迁移 + 2 组 locked 枚举 + 对象级权限种子 `member_attribution:read / member_attribution:create`（见 §8）。
14. **分期优先级（D-MP-09）**：M1（会员识别 + POS `member_ref` 校验 + 归属留痕）为当前唯一必做；POS 成交/退货积分入账接线（MP-T1/MP-T2 的 `retail_transaction / retail_return` 分支）可选紧接；标签画像、权益执行器、付费会员/权益卡、保级降级、储值、券、SCRM、平台会员通、积分风控/日账/集团换算等 P1/P2 全部后置（见 §6）。
15. **B2C 订单买家/会员挂点（D-MP-10，P1 后置）**：采用「C 端自然人主档（`parties(person)`）+ 会员子账户」标准范式；`sales_orders` 新增可空 `buyer_party_id`（FK `parties`，仅 `party_type='person'`）与 `member_ref`（`member_no` 快照，无外键），订单表不存积分/等级/标签冗余；B2B `customer_accounts` 与 `customer_account_id` 语义不变（B2C 转单占位客户不视为真实买家，后续改为租户级默认配置）；写入优先官方绑定 `channel_order_ext.buyer_id → member_identities → member_accounts`，其次 `resolve` 命中会员回填；游客单两字段留空、写入失败不阻断下单；非会员建档默认不自动执行（Q-MP-11）；**不占 M1**。

---

## 1. 背景、边界与对齐修订

### 1.1 背景

O4-T1..T6 已在母 spec v0.8 下完成会员账户、身份、等级、积分账本、同意、合并、能力矩阵的服务/API/迁移/测试落地。随着积分与会员成为独立演进域（过期调度、订单接线、运营管理 API、合规治理），单列本 spec 承接后续需求，避免与全渠道主 spec 混杂；母 spec 仍保留总览与任务索引。

**v0.2 收敛说明（2026-12-16）**：业务确认已有 Retail POS、当前阶段的核心诉求是「收银/门店能识别会员」，因此把原 P0（订单/平台全量接线）与 P1/P2 整体后置，M1 只保留最小闭环：**会员识别解析端点 + POS `member_ref` 校验 + 门店/导购归属留痕**。归属留痕必须从第一天起记录（否则后续启用归属/业绩分账时历史不可回溯）；积分入账接线保留为可选紧接项。行业对标见 [`research-member-private-domain-head-products-2026-12-16.md`](./research-member-private-domain-head-products-2026-12-16.md) §6。

**v0.3 补充（2026-12-16）**：经二次对标有赞/微盟/Shopify/Square/Salesforce，确认头部产品在 B2C 订单上普遍保留 C 端买家/客户实体，会员作为其子账户/卡挂接（详见 D-MP-10 理由）。据此确定采用「客户（C 端自然人）⊃ 会员」标准范式：`sales_orders` 挂 `buyer_party_id + member_ref`（§3.11，P1 后置），B2B `customer_accounts` 语义不变；M1 范围不变。

**v0.4 补充（2026-12-16）**：完成 SSOT 与元数据模型驱动审视（D-MP-11，§8）：① 识别手机号只查 `member_identities`，删除 `primary_phone_hash` 回退（双真源）；② 归属为事件表唯一事实，禁止在 `member_accounts` 加当前归属缓存列，`register_shop_id` 仅注册原始事实；③ 归属权限改为对象级种子 `member_attribution:read / member_attribution:create`（M1 权限增量 3 项、共 24 项）；④ 明确 YAML/枚举/迁移/guards/生成 schema/契约测试/SSOT 守卫/服务分层/API 接线与细化任务清单。

### 1.2 范围与不在范围

| 在范围 | 不在范围（另行 spec/阶段） |
|---|---|
| 会员账户与状态机、OneID 绑定/换绑/合并/拆分 | 储值卡、礼品卡、余额支付（能力位 `stored_value_sync` 恒 `unsupported`） |
| **会员识别解析（M1，收银台按手机号/会员码/会员号识别）** | 归属业绩分账/结算、导购提成发放（M1 只留痕，结算另行立项） |
| **门店/导购归属事件留痕（M1，只留痕不结算）** | 会员标签画像、RFM、自动化营销、企微 SCRM 触达（P1/P2 后置） |
| 积分/成长账本、幂等、冲正、过期、对账 | 积分商城、优惠券核销、券积分兑换 |
| 等级规则、成长升级与有效期 | 付费会员订阅、自动续费、权益卡 |
| 同意记录与营销/平台同步门禁 | 平台开放 API 具体实现、平台侧积分接口对接 |
| 渠道能力矩阵声明与降级 | 跨租户合并、跨品牌会员通 |
| **B2C 订单买家/会员挂点（`buyer_party_id` + `member_ref`，D-MP-10，P1 后置）** | 平台原始买家快照存储改造、跨租户买家识别、B2C 客户建档自动化（默认不做，见 Q-MP-11） |
| 会员 PII 掩码与 reveal 权限 | 全库 PII 规范本身（见 PII 专 spec） |

### 1.3 与母 spec 的对齐修订（本 spec 生效）

| 编号 | 母 spec 位置/原表述 | 本 spec 口径（以代码实现为准） | 原因 |
|---|---|---|---|
| A-MP-1 | §2.5.4 「余额 = Σ posted 且 (expires_at IS NULL OR expires_at > now)」 | 余额 = Σ posted（含已追加的 expire 负数流水），不在查询时按 `expires_at` 过滤 | 触发器拦截全表 UPDATE，不能把原流水改 `status='expired'`；墙钟过滤会造成余额跳变且与 fifo 消耗不可对账（D-MP-01） |
| A-MP-2 | §2.5.4 「触发器拦截金额字段 UPDATE」 | 触发器拦截 `member_growth_ledgers` / `member_merge_logs` 全部 UPDATE 与 DELETE | 实现按整表只追加，防止绕过改 `status/biz_key` |
| A-MP-3 | §2.5.4 未明确 limited 返回结构 | `earn_for_order` 返回 `capability` 行（含 `support_status/limitation_note`）；`unsupported/未配置/停用/过期` 才拒绝 | O4-T6 降级断言（D-MP-02） |
| A-MP-4 | §2.5.6 合并回滚未列循环/幂等细则 | 合并/拆分均以 `member_merge_logs` 快照 + `merge:{source}:{target}` / `unmerge:{...}` 幂等键；合并链成环拒绝 `MEMBER_MERGE_CYCLE` | O4-T2 已落地 |

---

## 2. 对象模型（冻结基线，字段细节见 v587 与 `meta/schemas/member_*.yaml`）

| 表 | 用途与关键约束 | 关键状态/枚举 |
|---|---|---|
| `member_accounts` | 会员主档：`member_no` 唯一、`party_id` 唯一、`primary_phone_hash` 唯一；`primary_phone` 明文（L3 可 reveal）；`tier_id`、`points_balance`、`growth_total`、`tier_valid_until` 为派生/缓存字段 | `status ∈ active/frozen/merged/closed` |
| `member_identities` | 外部身份：`(tenant_id, channel_code, identity_type, identity_value_hash)`；`status ∈ active/unbound/replaced`；同键仅 1 条 active（部分唯一索引）；`identity_value` 存掩码 | 渠道枚举 `channel_code`；身份类型 `phone_hash/email_hash/open_id/union_id/anonymous_id/...` |
| `member_tiers` | 等级定义：`tier_code` 唯一、`rank` 唯一；`min_growth`、`valid_months`、`downgrade_enabled`、`benefits` JSON、`is_active` | 种子：normal(rank1,0) / silver(rank2,1000) / gold(rank3,5000)，默认 `downgrade_enabled=0` |
| `member_growth_ledgers` | 积分/成长 append-only 事实表：`biz_key` 唯一；`change_type ∈ earn/redeem/expire/adjust/reverse`；`source_doc_type ∈ sales_order/retail_transaction/sales_return/retail_return/manual/expire_job`；`calc_basis` 计算依据 JSON；`expires_at` 批次过期时间 | `status` 恒 `posted`（D-MP-01） |
| `member_consents` | 同意事实：`consent_type ∈ privacy_policy/membership_terms/marketing_sms/marketing_push/marketing_email/platform_data_sharing`；`channel` 默认 `'global'`；唯一键 `(tenant_id, member_id, consent_type, channel)`；`status ∈ granted/revoked`；含 `policy_version`、证据 JSON、`granted_at/revoked_at` | 模板化 `platform_sync_stopped` 事件 |
| `member_merge_logs` | 合并/拆分/注销解绑审计：`action ∈ merge/unmerge/unbind`；`snapshot` JSON（身份/账本/等级/授权快照）；append-only 触发器 | 支撑守恒与回滚；注销时记录解绑 |
| `member_channel_capabilities` | 渠道能力声明：唯一键 `(tenant_id, channel_code, capability)`；`support_status ∈ supported/limited/unsupported`；`limitation_note`、`valid_from NOT NULL`、`valid_to`、`is_enabled` | 能力 `identity_bind/points_sync/tier_sync/coupon_sync/stored_value_sync/order_history_read` |

**派生字段与对账**：`member_accounts.points_balance / growth_total` 由 `MemberGrowthService._refresh_member` 在每次入账/冲正/过期/合并后刷新；`recompute_member` 全量重算并对比缓存，修复后写审计。

---

## 3. 领域规则契约

### 3.1 账户状态机与注册

- 状态迁移（`ALLOWED_TRANSITIONS`）：仅 `active → frozen`、`frozen → active`、`active → closed`；`merged` 由合并内部写入，`merged → active` 仅由拆分回滚恢复；`closed` 为终态。非法转换抛 `MEMBER_STATUS_TRANSITION_INVALID`（409）。
- 关闭前瞻校验：积分余额必须为 0；不得存在 `status='granted'` 的营销类授权（`marketing_sms / marketing_push / marketing_email`）；否则分别抛 `MEMBER_CLOSE_BALANCE_NOT_ZERO` / `MEMBER_CONSENT_ACTIVE_ON_CLOSE`（409）。关闭时将其 `active` 身份置 `unbound`（`unbind_reason='account_closed: ...'`），并在 `member_merge_logs` 追加 `action='unbind'` 快照。
- 注册：`phone` 归一化后判重（`normalize_phone` 非法抛 `MEMBER_PHONE_INVALID`）；`register_channel` 非法抛 `MEMBER_CHANNEL_INVALID`；手机号已存在返回 `MEMBER_IDENTITY_CONFLICT`（含候选账户），允许后续走合并；传入 `party_id` 时校验存在/`person` 类型/未被注册（`MEMBER_PARTY_NOT_FOUND` / `MEMBER_PARTY_NOT_PERSON` / `MEMBER_PARTY_ALREADY_REGISTERED`），未传则自动建 `parties(source='member_register')`；并发唯一冲突映射 `MEMBER_ACCOUNT_CONFLICT`（409）。
- 状态变更/合并/拆分均写 `audit_logs` 并 emit 对应 `omni.member.*` 事件；关闭账户不物理删表。

### 3.2 身份、归并与拆分

- `bind_identity`：同一身份重复绑定同账户幂等返回；绑定到其他账户抛 `MEMBER_IDENTITY_CONFLICT`；写前校验渠道能力（见 §3.5 `identity_bind`）。
- `rebind_identity`：旧身份置 `replaced`、新身份 `active`，保留 `replaced` 追溯；写 `omni.member.identity_rebound`。
- `unbind_identity`：必须填解绑原因（否则 `MEMBER_UNBIND_REASON_REQUIRED`），非 active 身份拒绝（`MEMBER_IDENTITY_NOT_ACTIVE`）；置 `unbound`，发事件；历史合并日志保留。
- `merge_accounts(source, target, reason, biz_key=...)`：必填来源/目标/原因；禁止自合并、来源已合并、任一方非 `active`、合并链成环；身份迁移（冲突身份置 `replaced` 留痕不静默覆盖）、积分/成长通过账本流水迁移（守恒）、等级取较高 `rank`、同意按新账户重新归一（冲突升级为 granted 时需保留证据）；写快照到 `member_merge_logs(action='merge')` 与 `omni.member.merged`；幂等键 `merge:{source}:{target}`。
- `unmerge_accounts`：仅 `action='merge'` 且未拆分过可拆；来源账户必须为 `active`；依据快照将身份、积分/成长（追加回滚流水，不足时按 §0.6 规则留痕）、等级、同意恢复；写 `action='unmerge'` 与 `omni.member.unmerged`；幂等。
- 注销后手机号 hash 清理与合并快照仍保留（仅掩码）。

### 3.3 积分与成长账本

- 计分规则走 `order_processing_rules(rule_type='member_earn')` + `OmniRuleEngine`；种子：
  - `MEMBER_EARN_POINTS_DEFAULT`（优先级 800，命中 `order_completed` 且 `paid_amount>0`，动作 `earn_points`，`rate=1`，`basis=paid_amount`，`exclude_shipping=true`）；
  - `MEMBER_EARN_GROWTH_DEFAULT`（810，`earn_growth`，`growth_rate=1`，同基数与运费口径）；
  - `MEMBER_EARN_TIER_UPGRADE`（820，条件 `member_tier_rank>=1`，动作 `tier_upgrade`，`downgrade_enabled=false`）。
- `earn_for_order`：按订单/渠道/会员组装输入，命中规则汇总 `points/growth` 后一次 `post_entry`；同订单重复调用按 `biz_key` 幂等；平台渠道先过 `points_sync` 能力校验（见 §3.5）；返回值含 `hits / balance / tier / capability`。
- `post_entry`：事务内重算余额；`points_delta<0` 不足即回滚 + 任务 + 事件 + 409；成功写 `omni.member.points_posted`；`points_delta` 可为浮点，但 `min` 截断到 0 不得为负。
- `redeem(member, points, biz_key, remark, actor)` / `adjust(member, points_delta, growth_delta, biz_key, remark, actor)` 均委托 `post_entry`；`redeem` 仅扣积分不扣成长；`adjust` 允许双调。当前 HTTP 层由 `POST /api/member/ledger/entries`（`member_growth_ledger:adjust`）统一落账，专用兑换/调账运营 API 在 M3（MP-T8）补齐。
- `reverse_for_return`：按退货数量/实退金额计算冲正；已消耗导致积分不足时扣至 0，`calc_basis.adjusted=true` 并写任务；原消费券/优惠不计入。
- `expire_points(moment=None, actor=None)`：扫描 `earn` 中 `expires_at<=moment` 且未生成 `expire:{id}` 的流水，按 FIFO 剩余额度追加 expire 负数流水（金额 = min(原批次积分, FIFO 剩余, 当前余额)）；返回 `expired_count / total_points_expired / entries`；可重复执行（幂等）。
- `recompute_member`：以账本为准回写两个缓存字段；`changed=false` 表示一致。
- 列表查询：按会员/时间/类型/来源单据分页；所有对外金额为 `points_delta` 与 `growth_delta`，禁止暴露内部 `calc_basis` 中未脱敏信息（calc_basis 仅返回安全摘要）。

### 3.4 等级与能力降级口径

- `_evaluate_tier`：按 `rank` 降序寻找 `is_active=1 AND min_growth<=growth_total` 的最高等级；仅当 `rank > 当前 rank` 时升级（默认不降）；升级写 `member_accounts.tier_id/tier_valid_until`（按 `valid_months`）并发 `omni.member.tier_changed`。
- 平台渠道入账经 `ensure_capability(member_channel, 'points_sync')`：
  - `supported`：正常入账；
  - `limited`：**仍入账**，返回 `capability` 行供上层展示 `limitation_note`（降级不阻断）；
  - `unsupported / 未配置 / is_enabled=0 / 过期`：抛 `MEMBER_CHANNEL_CAPABILITY_UNSUPPORTED`，写拒绝审计（`configured` 区分未配置与已配置）。
- 自营渠道（`SELF_CHANNELS`：global/pos/web/miniprogram 等）不查平台能力矩阵，直接入账。

### 3.5 能力矩阵解析优先级

`ensure_capability(channel_code, capability)` 判定顺序：
1. `(tenant, channel, capability)` 无行 → 拒绝（`configured=false`, `support_status='unsupported'`, `limitation_note` 空）；
2. `is_enabled=0` → 拒绝（`configured=true`）；
3. `now < valid_from` 或（`valid_to` 非空且 `now >= valid_to`）→ 拒绝；
4. `support_status='unsupported'` → 拒绝；
5. `limited` → 返回行（放行 + 限制说明透传）；
6. `supported` → 返回行。

**与 PII/同意的分工**：能力矩阵只管「渠道是否允许某能力」；同意管「用户是否授权」；两者独立，均通过才可执行对应动作。

### 3.6 同意门禁

- 记录：`record_consent` 按 `(tenant_id, member_id, consent_type, channel)` upsert，写 `status='granted'`、`policy_version`（必填，否则 `MEMBER_CONSENT_POLICY_VERSION_REQUIRED`）与证据；消费者不在 `active` 拒绝（`MEMBER_ACCOUNT_NOT_ACTIVE`）；类型/渠道/状态非法分别抛 `MEMBER_CONSENT_TYPE_INVALID / MEMBER_CONSENT_CHANNEL_INVALID / MEMBER_CONSENT_STATUS_INVALID`。撤回走 `revoke_consent`（`MEMBER_CONSENT_NOT_FOUND` 当记录不存在；写 `revoked_at` 与审计，不删历史）。
- 判定：`ensure_consent`（及营销/平台同步门禁封装）先查渠道精确行，其次 `global`；无记录视为未同意。拒绝写 `consent_denied` 审计并抛 `MEMBER_CONSENT_REQUIRED`。
- 平台同步（`platform_data_sharing`）同意撤回时发 `omni.member.platform_sync_stopped`（供 M2 接线通知平台/下游停止同步）。
- 营销类授权（`marketing_sms / marketing_push / marketing_email`）直接约束对外触达；关闭账户前必须全部撤回。

### 3.7 PII 与 reveal

- `member_accounts.primary_phone` 是会员域唯一明文手机号落点；API 列表/详情默认输出掩码（保留前 3 后 4），`primary_phone_hash` 不可逆（历史列，`register()` 写 `None`，识别与查询不读取，绑定真源在 `member_identities`，见 D-MP-11）。
- 明文 reveal 统一入口：`POST /api/member/pii/reveal`（`member_api.py` 绑定 `login_required` 后转发 `meta/api/pii_reveal_api.py:reveal_pii_payload`，`object_type='member_account'`、`field='primary_phone'`）；必须同时满足：
  1. 具备 `member_account:sensitive_read`（由 PII 适配层按 `member_account.yaml` 的 `reveal_permission` 校验）；
  2. 请求字段为可 reveal 字段（`primary_phone`）；其他字段拒绝；
  3. 每次 reveal 写 `audit_logs`（对象类型 `member_account`、字段、操作人、原因/工单），不缓存明文；
  4. 无权限 403，不支持字段 4xx，会员不存在 404。
- `member_identities.identity_value` 仅掩码，不允许 reveal 身份原值。

### 3.8 会员识别解析（M1，D-MP-07）

**唯一入口**：`POST /api/member/resolve`，收银台 / 门店 / 线上客服识别会员只走此端点；不得自行拼接查询 `member_accounts` / `member_identities`。

**入参**：

| 字段 | 必填 | 说明 |
|---|---|---|
| `identifier_type` | 是 | `member_no` / `phone` / `member_card` / `identity`；不在集合抛 `MEMBER_RESOLVE_IDENTIFIER_TYPE_INVALID` |
| `identifier` | 是 | 对应类型的原值；空/全空白抛 `MEMBER_RESOLVE_IDENTIFIER_REQUIRED` |
| `channel` | 否 | 默认 `global`；用于 `identity/member_card` 定位渠道内身份，非法抛 `MEMBER_CHANNEL_INVALID` |
| `shop_id` | 否 | 仅用于归属判断上下文（见 §3.9），不参与身份匹配 |

**匹配规则**：

1. `member_no`：精确匹配 `member_accounts.member_no`（租户内唯一）。
2. `phone`：先在内存用 `member_identity_service.normalize_phone` 归一化（非法抛 `MEMBER_RESOLVE_IDENTIFIER_INVALID`，不落任何原文），再用 `hash_identity` 算不可逆摘要（禁止第二套归一化/hash 实现）：
   - **唯一命中源** = `member_identities(identity_type='phone', status='active', identity_value_hash=hash)`；先匹配入参 `channel`（默认 `global`）的精确行，未命中再回退 `channel='global'`；
   - **不再回退** `member_accounts.primary_phone_hash`（`register()` 实际写 `None`，绑定真源在 `member_identities`，双真源会造成误判与索引冗余，见 D-MP-11）；
   - 均无 → 404 `MEMBER_RESOLVE_NOT_FOUND`。
3. `member_card`：按 `member_identities(identity_type='member_card', channel=入参 channel, identity_value_hash=hash(identifier))` 的 `active` 身份命中；成员多渠道时先匹配入参 `channel`，无则匹配 `global`。
4. `identity`：按入参 `channel` 匹配 `member_identities.external_member_no = identifier` 的 `active` 身份（可选 `shop_id` 精确限定门店身份；未传 `shop_id` 时取渠道内匹配）。`identity_type` 覆盖 `openid / unionid / platform_member / member_card`。
5. 所有路径均加租户谓词；同一 identifier 命中多条 active 身份（数据异常）时拒绝 `MEMBER_IDENTITY_CONFLICT`(409) 并写审计。

**状态语义**：

| 会员状态 | 行为 |
|---|---|
| `active` | 200，`usable=true` |
| `frozen` | 200，`usable=false`（可识别、不可透传权益/计分；由调用方提示） |
| `merged` | 沿 `merged_into_member_id` 归一到 survivor（≤5 跳，超出 409 `MEMBER_MERGE_CHAIN_TOO_DEEP`），响应返回 survivor 账户并带 `normalized_from_member_id` 与 `normalized=true`，写审计（`action='resolve_normalized'`） |
| `closed` | 409 `MEMBER_ACCOUNT_NOT_ACTIVE`，写审计 |

**响应（全部掩码，不含 PII 明文）**：

```json
{
  "success": true,
  "data": {
    "member_id": 123,
    "member_no": "M2026121600001",
    "display_name": "张**",
    "phone_mask": "138****1234",
    "status": "active",
    "usable": true,
    "tier": {"tier_id": 2, "tier_code": "silver", "name": "银卡", "rank": 2, "tier_valid_until": null},
    "points_balance": 320,
    "growth_total": 1200,
    "current_attribution": {"shop_id": 7, "staff_ref": "U1001", "action": "bind", "since": "2026-12-16 10:00:00"},
    "normalized": false,
    "normalized_from_member_id": null,
    "matched_by": "phone"
  }
}
```

- 明文手机号/身份原值不得出现在响应、日志、`audit_logs.detail` 或异常 message 中；需要明文走 §3.7 `/api/member/pii/reveal`。
- **审计口径**：成功识别不逐条写审计（避免高频收银刷库）；仅在拒绝（`not_found` / `not_active` / `conflict` / `chain_too_deep`）与 `merged → survivor` 归一化时写 `audit_logs`（`object_type='member_account'`、`action ∈ member_resolve_denied / member_resolve_normalized`、`detail` 仅含 `identifier_type`、掩码值与结果码）。
- **权限**：需新权限 `member_account:resolve`（M1 迁移新增，编号实现时取当次最大值 +1；v587 既有 21 项保持不变）；403 无权限，且接入数据范围守卫。
- **性能**：按 `member_identities` 唯一/部分唯一索引（`(tenant_id, channel_code, identity_type, identity_value_hash)`）、`(tenant_id, channel, external_member_no)` 与 `member_accounts.member_no` 唯一索引查询；**不再依赖 `idx_ma_phone_hash`**；单次 resolve 不做全表扫描。
- **服务分层（SSOT）**：解析逻辑单点收敛在 `meta/services/member_resolve_service.py`（只读），`POST /api/member/resolve`、POS `member_ref` 校验（§3.10）、归属自动 bind、未来 B2C 挂点全部复用它，禁止各处自写查询；序列化摘要复用 `MemberAccountService.serialize_account` 的掩码口径（`mask_phone` / `mask_identity`），不返回明文、不读写 `customer_accounts`。

### 3.9 归属留痕（M1，D-MP-08）

**定位**：门店/导购归属是后续业绩分账、导购提成、私域运营的前置事实，必须在 M1 起持续记录；M1 只**记录事件**，不做分账结算、不发提成、不改订单/POS 交易表。

**表 `member_attributions`（追加型，M1 迁移创建，不属重复会员表）**：

| 列 | 说明 |
|---|---|
| `id` / `tenant_id` / `uid` / `created_by` / `created_at` | 标准列 |
| `member_id` | 会员 id，FK → `member_accounts(id)`，NOT NULL |
| `action` | CHECK ∈ `bind / rebind / release`，NOT NULL |
| `shop_id` | 归属门店 id，FK → `locations(id)`，`bind/rebind` 时 NOT NULL |
| `staff_ref` | 导购/员工标识（字符串，非强外键，允许为空） |
| `channel` | 来源渠道，复用 13 渠道枚举 |
| `source_doc_type` | CHECK ∈ `member_register / pos_transaction / manual`，NOT NULL |
| `source_doc_id` | 来源单据 id（会员 id / 交易 id / 空） |
| `reason` | `rebind/release` 必填；`bind` 可为空 |
| `biz_key` | 幂等/去重键，唯一 `(tenant_id, biz_key)` |
| `occurred_at` | 事件发生时间，NOT NULL |

索引：`UNIQUE(tenant_id, biz_key)`、`INDEX(tenant_id, member_id, id DESC)`、`INDEX(tenant_id, shop_id, action)`。DB 触发器拦截全部 `UPDATE/DELETE`（与账本同款 append-only）。

**规则**：

1. **当前归属** = 该会员 `id` 最大的归属事件；`bind/rebind` 建立归属，`release` 释放（当前归属为空）。查询只取最新事件，不维护冗余缓存列（避免双写）。
2. `bind`：已存在当前归属时拒绝 409 `MEMBER_ATTRIBUTION_ALREADY_BOUND`（详情返回当前归属），不得静默覆盖；改归属必须显式 `rebind` 并填 `reason`（缺失抛 `MEMBER_ATTRIBUTION_REASON_REQUIRED`）。
3. `release`：须存在当前归属（否则 404 `MEMBER_ATTRIBUTION_NOT_FOUND`），须填 `reason`；释放后允许重新 `bind`。
4. `action` 非法抛 `MEMBER_ATTRIBUTION_ACTION_INVALID`；`bind/rebind` 缺 `shop_id` 抛 `MEMBER_ATTRIBUTION_SHOP_REQUIRED`。
5. `biz_key` 幂等：重复提交返回既有事件（`idempotent=true`），不重复追加；`bind` 自动触发时 `biz_key` 形如 `attr:bind:register:{member_id}` / `attr:bind:pos:{transaction_id}`。
6. **自动 bind 触发点**（全部失败不阻塞主流程，写 `audit_logs` 并继续）：
   - 会员注册：`register_channel='pos'` 且带 `register_shop_id` → 追加 `bind`（`source_doc_type='member_register'`、`source_doc_id=member_id`、`shop_id=register_shop_id`、`staff_ref=操作人`）；
   - POS 过账交易：`retail_transactions.member_ref` 命中会员且该会员当前无归属 → 追加 `bind`（`source_doc_type='pos_transaction'`、`source_doc_id=transaction_id`、`shop_id=交易门店`）。`member_ref` 未能解析到会员时仅记录审计/返回值提示，不拒单（见 §3.10）。
7. **审计**：每次归属事件写 `audit_logs`（`object_type='member_account'`、`action='member_attribution_{bind|rebind|release}'`）；自动 bind 的失败同样写审计并记 `success=false`。
8. **API 与权限**：`POST /api/member/accounts/{member_id}/attribution`（追加 `bind/rebind/release` 事件，权限 `member_attribution:create`）、`GET /api/member/accounts/{member_id}/attribution`（当前归属 + 历史事件列表，分页，权限 `member_attribution:read`）。按元数据模型驱动，两权限声明在 `member_attribution.yaml` 的 `seeds.permissions` 并进入 M1 迁移 `PERMISSION_SEED`，不复用 `member_account:update/read`（避免普通资料编辑权限可改归属）。
9. **SSOT 与元数据驱动约束（D-MP-11）**：
   - 归属**唯一真源** = `member_attributions` 事件表；当前归属只按 `INDEX(tenant_id, member_id, id DESC)` 取最新事件，严禁在 `member_accounts`（或任何表）新增 `current_shop_id / current_staff_ref / attribution_status` 等缓存列；`member_accounts.register_shop_id` 仅保留为注册原始事实，不得作为当前归属读取。
   - `member_attributions` 与账本同款 append-only：DB 触发器拦截全部 `UPDATE/DELETE`。
   - 并发一致性：`bind/rebind/release` 的业务校验（当前归属判断）在单个事务内完成，`UNIQUE(tenant_id, biz_key)` 作为重复提交的幂等兜底；并发重复 bind 只能有 1 条成功，其余返回幂等或 409。
   - 元数据驱动交付：新 YAML `meta/schemas/member_attribution.yaml`（表名 `member_attributions`，locked 枚举 2 组 `member_attribution_action ∈ bind/rebind/release`、`member_attribution_source_doc_type ∈ member_register/pos_transaction/manual`，索引声明，UI/列表视图，`guards` 引用 `omni_guards` 已注册守卫，`seeds.permissions` 含 `member_attribution:read / create`）→ 迁移 DDL 与 YAML 生成 DDL 逐字一致 → `meta/schemas/generated_schema.sql` 同步 → 契约测试三处一致（YAML 枚举 ↔ 迁移 `NEW_ENUMS` ↔ DDL CHECK）。
   - 自动 bind 调用点（注册 / POS 过账）只调用 `MemberAttributionService`，不得直接 INSERT 该表。

### 3.10 POS `member_ref` 校验（M1）

现有 `retail_transactions.member_ref`（v568）为无外键自由文本，v577 已建 `(member_ref, business_date)` 索引，`GET /api/v1/retail/transactions?member_ref=` 反查已实现。M1 线上只补**写入侧**校验，不改历史数据：

1. POS 交易过账请求带 `member_ref` 时，按 `member_no` 精确解析会员（等价于 §3.8 `identifier_type='member_no'`）：
   - 命中 `active` → 正常过账，并按 §3.9 规则尝试自动 `bind`；
   - 命中 `frozen` → 正常过账（不阻塞），响应带 `member_usable=false` 提示；
   - 命中 `merged` → 过账仍按原 `member_ref` 落库（不改写历史语义），响应带 `member_normalized_to` 提示；自动 bind 记到 survivor；
   - 未命中 / `closed` → **默认不拒单**，响应带 `member_ref_valid=false` 与告警码（`MEMBER_REF_NOT_FOUND` / `MEMBER_REF_NOT_ACTIVE`），写审计；由开关 `retail.member_ref_strict`（默认 `false`）控制是否严格拒绝。
2. 校验失败**不得**导致交易回滚或丢单（铁律：收银可用性优先）；错误码仅用于响应提示与监控。
3. 不新增 `retail_transactions` 列、不改表结构；`member_ref` 仍为快照标识，不建外键。

### 3.11 B2C 订单买家/会员挂点（D-MP-10，P1 后置）

对标结论（有赞「客户 ⊃ 会员」同一用户 ID、微盟同一 `wid`、Shopify Customer、Square Customer Directory + LoyaltyAccount、Salesforce Customer Profile + LoyaltyProgramMember）：B2C 订单需要挂一个 C 端自然人实体，会员作为其子账户/卡挂在该实体上；B2B 客户（公司/售达方）是另一对象。本系统采用等价范式：**`parties(person)` 作为 C 端客户主档 + `member_accounts` 作为会员账户**，B2B `customer_accounts` 语义不变。

**字段契约（`sales_orders` 新增，可空、不改历史数据）**

| 字段 | 类型/约束 | 含义 |
|---|---|---|
| `buyer_party_id` | INTEGER NULL，FK `parties(id)`，仅允许 `party_type='person'`；索引 `(tenant_id, buyer_party_id)` | B2C 订单的下单自然人（客户主档）；非会员也可有；会员订单与 `member_accounts.party_id` 相同 |
| `member_ref` | VARCHAR(64) NULL，不建外键；索引 `(tenant_id, member_ref, order_date)` | 与 POS `retail_transactions.member_ref` 同口径，存 `member_no` 快照；仅会员订单有值 |

**写入规则（电商转单 / 订单确认时）**

1. 优先按平台买家标识走官方绑定：`channel_order_ext.buyer_id → member_identities → member_accounts`，命中则写 `member_ref = member_no`、`buyer_party_id = member_accounts.party_id`。
2. 无官方绑定但可识别（人工/客服调用 §3.8 `resolve` 或平台授权手机号命中会员）：写 `member_ref`，并回填 `buyer_party_id = 该会员.party_id`。
3. 非会员买家：仅当来源明确授权或经客户域建档流程（`parties(person)`，`source='ecommerce_buyer'`）写入 `buyer_party_id`；**转单回调默认不自动建档**（避免未授权创建 PII 主体，见 Q-MP-11）。
4. 游客单 / 未命中：`buyer_party_id` 与 `member_ref` 均留空，只保留 `channel_order_ext.buyer_id` 镜像；任何校验失败不得阻断下单/转单（写审计告警）。
5. `sales_orders.customer_account_id`（B2B 售达方）保持必填与现有语义；B2C 转单仍填占位客户，**不得被当作真实买家**；后续单独将硬编码 `1` 改为租户级默认客户配置（缺失时告警）。

**读侧与后续积分接线**

- 订单查询可按 `member_ref` 反查（与 POS `GET /api/v1/retail/transactions?member_ref=` 同口径）；订单表不存会员等级/积分/标签冗余（守住 D-MP-06）。
- M2 起 `sales_order` 分支积分入账以 `sales_orders.member_ref` 解析会员；为空则跳过并记录任务，不阻断订单。

**守卫**

- `member_ref` 为快照、不建外键；`buyer_party_id` 不得跨租户指向他租户 `parties`；`buyer_party_id` 非 person 拒绝写入。

---

## 4. API 与权限矩阵（冻结基线）

### 4.1 端点（`meta/api/member_api.py`，前缀 `/api/member`）

| 方法 | 路径 | 说明 | 权限 |
|---|---|---|---|
| POST | `/api/member/accounts` | 注册会员 | `member_account:create` |
| GET | `/api/member/accounts/{member_id}` | 详情（掩码） | `member_account:read` |
| POST | `/api/member/accounts/{member_id}/status` | 状态变更（含关闭前校验） | `member_account:update` |
| POST | `/api/member/accounts/{member_id}/merge` | 合并会员（路径 id 为被合并来源会员，body `target_member_id`） | `member_account:update` |
| POST | `/api/member/accounts/{member_id}/unmerge` | 拆分会话（回滚合并；路径 id 为原来源会员） | `member_account:update` |
| POST | `/api/member/accounts/{member_id}/unbind-identity` | 解绑身份 | `member_identity:update` |
| POST | `/api/member/identities/bind` | 绑定身份 | `member_identity:create` |
| POST | `/api/member/identities/{identity_id}/rebind` | 换绑身份 | `member_identity:update` |
| POST | `/api/member/ledger/entries` | 记一笔账本流水（人工入账/调账） | `member_growth_ledger:adjust` |
| GET | `/api/member/accounts/{member_id}/ledger` | 会员账本流水 | `member_growth_ledger:read` |
| POST | `/api/member/accounts/{member_id}/recompute` | 重算缓存对账 | `member_growth_ledger:adjust` |
| POST | `/api/member/consents` | 记录/更新同意 | `member_consent:create` 或 `member_consent:update` |
| GET | `/api/member/accounts/{member_id}/consents` | 查询会员同意 | `member_consent:read` |
| POST | `/api/member/pii/reveal` | 会员 PII reveal（转发 `reveal_pii_payload`，统一权限+审计） | `member_account:sensitive_read`（由 PII 适配层校验） |
| POST | `/api/member/resolve` | **M1 新增**：会员识别解析（`member_no/phone/member_card/identity`，只读掩码摘要，见 §3.8） | `member_account:resolve`（M1 迁移新增） |
| POST | `/api/member/accounts/{member_id}/attribution` | **M1 新增**：追加归属事件（`bind/rebind/release`，见 §3.9） | `member_attribution:create`（对象级种子） |
| GET | `/api/member/accounts/{member_id}/attribution` | **M1 新增**：当前归属 + 历史事件（分页） | `member_attribution:read`（对象级种子） |

完整路由表以 `meta/api/member_api.py`（`member_bp`，`url_prefix='/api/member'`）为准：v0.1 基线 14 个端点，加 M1 新增 3 个 = 17 个。当前**尚未提供**：会员列表检索、等级管理、能力矩阵管理、合并日志查询、独立兑换/调账/撤回同意端点，分别由 M3 任务卡补齐；任何新增端点必须在 `member_bp` 注册并补权限种子与 403 测试。

### 4.2 错误码（统一错误体 `{code, message, details}`）

| 域 | 代码 |
|---|---|
| 账户 | `MEMBER_ACCOUNT_NOT_FOUND`(404)、`MEMBER_ACCOUNT_NOT_ACTIVE`(409/400)、`MEMBER_ACCOUNT_CONFLICT`(409)、`MEMBER_ACCOUNT_REQUIRED`、`MEMBER_STATUS_INVALID`、`MEMBER_STATUS_TRANSITION_INVALID`(409)、`MEMBER_CLOSE_BALANCE_NOT_ZERO`(409)、`MEMBER_CONSENT_ACTIVE_ON_CLOSE`(409)、`MEMBER_PARTY_NOT_FOUND`(404)、`MEMBER_PARTY_NOT_PERSON`(400)、`MEMBER_PARTY_ALREADY_REGISTERED`(409)、`MEMBER_NO_GENERATION_FAILED`、`MEMBER_PARTY_CODE_FAILED`、`MEMBER_TIER_NOT_FOUND` |
| 身份/能力 | `MEMBER_PHONE_INVALID`、`MEMBER_CHANNEL_INVALID`、`MEMBER_MEMBER_ID_REQUIRED`、`MEMBER_IDENTITY_TYPE_INVALID`、`MEMBER_IDENTITY_VALUE_REQUIRED`、`MEMBER_IDENTITY_NOT_FOUND`(404)、`MEMBER_IDENTITY_NOT_ACTIVE`、`MEMBER_IDENTITY_CONFLICT`(409)、`MEMBER_SHOP_REQUIRED`、`MEMBER_UNBIND_REASON_REQUIRED`、`MEMBER_CHANNEL_CAPABILITY_UNSUPPORTED` |
| 合并/拆分 | `MEMBER_MERGE_SELF`、`MEMBER_MERGE_REASON_REQUIRED`、`MEMBER_ALREADY_MERGED`(409)、`MEMBER_MERGE_CYCLE`(409)、`MEMBER_NOT_MERGED`、`MEMBER_MERGE_LOG_NOT_FOUND`(404)、`MEMBER_MERGE_LOG_UNAVAILABLE` |
| 账本 | `MEMBER_LEDGER_UNAVAILABLE`、`MEMBER_LEDGER_CHANGE_TYPE_INVALID`、`MEMBER_LEDGER_BIZ_KEY_REQUIRED`、`MEMBER_LEDGER_SOURCE_TYPE_INVALID`、`MEMBER_LEDGER_POST_FAILED`、`MEMBER_POINTS_INSUFFICIENT`(409)、`MEMBER_EARN_SOURCE_REQUIRED`、`MEMBER_REVERSE_SOURCE_REQUIRED`、`MEMBER_REVERSE_SOURCE_NOT_FOUND` |
| 同意 | `MEMBER_CONSENT_TYPE_INVALID`、`MEMBER_CONSENT_CHANNEL_INVALID`、`MEMBER_CONSENT_STATUS_INVALID`、`MEMBER_CONSENT_POLICY_VERSION_REQUIRED`、`MEMBER_CONSENT_UNAVAILABLE`、`MEMBER_CONSENT_NOT_FOUND`(404)、`MEMBER_CONSENT_REQUIRED` |
| 识别（M1） | `MEMBER_RESOLVE_IDENTIFIER_REQUIRED`、`MEMBER_RESOLVE_IDENTIFIER_INVALID`、`MEMBER_RESOLVE_IDENTIFIER_TYPE_INVALID`、`MEMBER_RESOLVE_NOT_FOUND`(404)、`MEMBER_MERGE_CHAIN_TOO_DEEP`(409)；复用 `MEMBER_CHANNEL_INVALID`、`MEMBER_IDENTITY_CONFLICT`(409)、`MEMBER_ACCOUNT_NOT_ACTIVE`(409) |
| 归属（M1） | `MEMBER_ATTRIBUTION_ACTION_INVALID`、`MEMBER_ATTRIBUTION_SHOP_REQUIRED`、`MEMBER_ATTRIBUTION_ALREADY_BOUND`(409)、`MEMBER_ATTRIBUTION_NOT_FOUND`(404)、`MEMBER_ATTRIBUTION_REASON_REQUIRED` |
| POS 校验提示（M1，非拒绝码） | `MEMBER_REF_NOT_FOUND`、`MEMBER_REF_NOT_ACTIVE`（仅响应提示与监控，不拒单，见 §3.10） |

所有拒绝动作必须写审计或拒绝事件（见 §3）。

### 4.3 权限种子（v587 `PERMISSION_SEED`，共 21 项）

`member_account:read / create / update / delete / view_pii / sensitive_read`、`member_identity:read / create / update`、`member_tier:read / create / update / delete`、`member_growth_ledger:read / adjust`、`member_consent:read / create / update`、`member_merge_log:read`、`member_channel_capability:read / update`。

新增端点必须复用或补充权限种子并通过 `permission_sync_service` 同步；金额/敏感操作（调账、PII reveal、注销）默认走上述专用权限，不复用普通 update。

**M1 权限增量（3 项，迁移后共 24 项，D-MP-11）**：
- `member_account:resolve`：声明在 `meta/schemas/member_account.yaml` 的 `seeds.permissions`，用于 `POST /api/member/resolve`；
- `member_attribution:read`、`member_attribution:create`：声明在 `meta/schemas/member_attribution.yaml` 的 `seeds.permissions`，用于归属 GET/POST（按对象声明，不复用 `member_account:read/update`，避免普通资料编辑权限可改归属）。

三项在 M1 迁移（`v589__omni_member_attribution.py`）的 `PERMISSION_SEED` 中追加，权限编号实现时取库内当前最大值 +1（禁占号）；编号不与 v587 21 项冲突。**契约测试同步**：`test_omni_member_metadata_contract.py` 现断言「YAML 权限声明 == v587 `PERMISSION_SEED` 且 len==21」，M1 须改为「YAML 声明（24） == v587(21) ∪ v589 增量(3)」并保留 v587 基线断言，不得删除既有 7 表/枚举/能力种子断言。

---

## 5. 守卫与测试门禁（已完成基线）

| 类别 | 守卫/测试 | 文件 |
|---|---|---|
| 架构守卫 | 订单/渠道服务不读写会员明细表；订单表无会员/积分/等级列；会员域不复用 `customer_accounts`；`v587` 含 `member_accounts.party_id` | `meta/tests/omni/test_omni_ssot_guard.py`（O4-T6 新增 2 条） |
| 迁移契约 | 7 表/枚举/权限/等级/78 行能力/3 条计分规则种子与 schema 契约 | `meta/tests/omni/test_omni_member_metadata_contract.py` |
| **M1 识别服务**（待实现） | resolve 四类 identifier、merged 归一（含多跳/超跳/环）、frozen/closed、手机号仅查 `member_identities`、明文不落审计 | `meta/tests/omni/test_omni_member_resolve_service.py` |
| **M1 归属服务**（待实现） | append-only 触发器、bind/rebind/release、重复 bind 409、`biz_key` 幂等、rebind/release 原因必填、当前归属=最新事件、自动 bind 成功/失败不阻塞、禁止缓存列 | `meta/tests/omni/test_omni_member_attribution_service.py` |
| **M1 元数据契约**（待实现） | `member_attributions` DDL == YAML 生成 DDL、2 组 locked 枚举三处一致、权限 21+3 契约、SSOT 守卫（无归属缓存列/不读写 `customer_accounts`/订单域不引用归属） | `meta/tests/omni/test_omni_member_m1_metadata_contract.py` |
| **M1 识别/归属 API**（待实现） | `/api/member/resolve`、归属 GET/POST 权限 403、数据范围、租户隔离、POST member_ref 校验接线与不拒单 | `meta/tests/omni/test_omni_member_resolve_api.py`（或并入 `test_omni_member_api.py`） |
| **M1 POS 校验**（待实现） | 按 `member_no` 解析、active/frozen/merged/未命中/closed、`retail.member_ref_strict` 开关、自动 bind 幂等、不改交易表结构；新增用例并入既有零售测试或独立文件，并回归 `meta/tests/service/retail/test_retail_transaction_service.py`、`meta/tests/api/test_retail_api.py`、`meta/tests/api/test_retail_member_lookup_api.py` | `meta/tests/service/retail/` 或 `meta/tests/omni/test_omni_member_pos_member_ref.py` |
| 账户与合并 | 注册冲突、身份幂等/冲突、合并迁移+幂等、拆分守恒、手机号 hash 清理 | `meta/tests/omni/test_omni_member_service.py` |
| 账本 | 幂等、缓存重算、超扣拒绝不落流水+任务、规则计分/等级、limited 降级/停用/过期拒绝、重复提交与超扣并发保护 | `meta/tests/omni/test_omni_member_growth_service.py` |
| 同意 | upsert/审计/撤回、营销门禁、渠道精确优先/global 回退、平台同步停止事件 | `meta/tests/omni/test_omni_member_consent_service.py` |
| API 权限 | 注册/详情/合并/拆分/状态、数据范围、能力拒绝 409 | `meta/tests/omni/test_omni_member_api.py` |
| PII reveal | 主手机号 reveal 权限/审计/别名路由、掩码列表 | `meta/tests/api/test_pii_reveal_all.py`（L946+） |

验收命令（统一入口）：

```
python d:\filework\test.py --root d:\filework\omni-impl-worktree --file meta/tests/omni/test_omni_member_growth_service.py,meta/tests/omni/test_omni_member_service.py,meta/tests/omni/test_omni_member_consent_service.py,meta/tests/omni/test_omni_member_api.py,meta/tests/omni/test_omni_member_metadata_contract.py,meta/tests/omni/test_omni_ssot_guard.py,meta/tests/api/test_pii_reveal_all.py
```

**M1 追加验收命令（实现后执行，文件按实际落地路径确认）**：

```
python d:\filework\test.py --root d:\filework\omni-impl-worktree --file meta/tests/omni/test_omni_member_resolve_service.py,meta/tests/omni/test_omni_member_attribution_service.py,meta/tests/omni/test_omni_member_m1_metadata_contract.py,meta/tests/omni/test_omni_member_resolve_api.py,meta/tests/service/retail/test_retail_transaction_service.py,meta/tests/api/test_retail_api.py,meta/tests/api/test_retail_member_lookup_api.py
```

---

## 6. 分期与任务卡（后续演进）

> **分期口径（D-MP-09，v0.2）**：M1 为当前唯一必做；M2 的 POS 积分入账分支可选紧接（M2 其余及 M3–M5 全部后置）。下文 M2–M5 保留完整任务卡供排期复用，不删除。

### M1 · 会员识别与归属留痕（当前唯一必做，P0）

> 细化实现步骤、文件清单与顺序见 §8。任务按依赖顺序：**MP-T16 元数据/服务先行（§8.1–§8.3）→ MP-T14 识别（§8.4）→ MP-T15 POS 接线（§8.5）→ 测试与守卫收口（§8.6）**；MP-T16 表必须先建，MP-T14 响应中的 `current_attribution` 与 MP-T15 自动 bind 都依赖它。

| 任务 | 依据 | 实现要点 | 出口条件 |
|---|---|---|---|
| MP-T16 归属留痕（表 + 元数据 + 服务 + API + 迁移） | §3.9、D-MP-08、D-MP-11、§8.1–§8.3 | **16a 元数据/迁移**：新增 `meta/schemas/member_attribution.yaml`（`table_name: member_attributions`，主键/租户/审计列、`member_id` FK `member_accounts`、`shop_id` FK `locations`、`staff_ref`、`channel` 13 渠道枚举复用、`source_doc_type ∈ member_register/pos_transaction/manual`、`source_doc_id`、`action ∈ bind/rebind/release`、`reason`、`biz_key` 唯一 `(tenant_id, biz_key)`、`occurred_at`；索引 `UNIQUE(tenant_id,biz_key)`、`(tenant_id, member_id, id DESC)`、`(tenant_id, shop_id, action)`；`seeds.permissions` 声明 `member_attribution:read/create`；`guards` 引用已注册守卫）。新增 `meta/migrations/v589__omni_member_attribution.py`（建表/索引/append-only BEFORE UPDATE/DELETE 触发器/满足 YAML 的 DDL/`NEW_ENUMS` 2 组/`PERMISSION_SEED` 3 项含 `member_account:resolve`，仿 v587 的 verify/rollback）；同步 `member_account.yaml` 权限种子增 `member_account:resolve`；`python -m meta.tools.sync_schema --diff` 后同步 `meta/schemas/generated_schema.sql`。**16b 服务**：`meta/services/member_attribution_service.py`（`append_event`、`current_attribution`、`history`、`bind_auto`；事务内校验当前归属；`biz_key` 幂等返回既有事件 `idempotent=true`；`source_doc_type='member_register/pos_transaction'` 自动键 `attr:bind:register:{member_id}` / `attr:bind:pos:{transaction_id}`；每次事件写审计，自动 bind 失败写 `success=false` 审计且不阻断主业务）。**16c API**：`meta/api/member_api.py` 增 `POST/GET /api/member/accounts/{member_id}/attribution`，权限 `member_attribution:create/read`（`require_permission`），租户/数据范围守卫，复用 `omni_common.write_audit` / `OmniError`。**16d 自动触发接线**：`MemberAccountService.register()` 在 `register_channel='pos'` 且 `register_shop_id` 时调用 `bind_auto`（`shop_id=register_shop_id`，`source_doc_type='member_register'`，`source_doc_id=member_id`）；失败捕获写审计不撤销注册 | 表/触发器/索引/DDL==YAML/枚举/权限契约测试（`member_attributions` DDL 逐字一致；2 组枚举 YAML↔种子↔DDL CHECK 三处一致；权限 21+3=24 断言更新）；append-only 触发器拒绝 UPDATE/DELETE；bind 幂等、重复 bind 409、rebind/release 带原因留痕、release 后可重新 bind、当前归属=最新事件且无缓存列；自动 bind 成功/失败两路径；GET 返回当前归属 + 历史分页；无权限 403 与租户隔离测试；SSOT 守卫（`member_accounts` 无归属缓存列、会员域不读写 `customer_accounts`、订单/零售域不 JOIN `member_attributions`） |
| MP-T14 会员识别解析端点（依赖 MP-T16 表） | §3.8、D-MP-07、D-MP-11、§8.4 | **14a 服务**：`meta/services/member_resolve_service.py`（只读；输入 `identifier_type/identifier/channel/shop_id`；校验类型/空值；phone 复用 `member_identity_service.normalize_phone/hash_identity`；**只查 `member_identities`**（入参 channel 精确优先 → `global` 回退，`identity_type='phone'`、`status='active'`），禁止读 `primary_phone_hash` 与 `customer_accounts`；`member_no` 查 `member_accounts.member_no`；`member_card`/`identity` 按 `external_member_no + channel`（表无此映射时返回 404，Q-MP-09）；`merged` 沿 `merged_into_member_id` 归一 ≤5 跳，超跳/成环 409 `MEMBER_MERGE_CHAIN_TOO_DEEP`；`frozen` 200 `usable=false`；`closed` 409 `MEMBER_ACCOUNT_NOT_ACTIVE`；多候选冲突 409 `MEMBER_IDENTITY_CONFLICT`；摘要复用 `MemberAccountService.serialize_account` 掩码口径；`current_attribution` 调 `MemberAttributionService.current_attribution`）。**14b 审计**：拒绝写审计（`member_resolve_denied` / `member_identity_conflict` 等），merged 归一流痕 `member_resolve_normalized`，成功不逐条审计；审计 extra 不含手机号明文/完整 hash。**14c API**：`meta/api/member_api.py` 增 `POST /api/member/resolve`，权限 `member_account:resolve`，租户谓词 + 数据范围守卫，统一错误映射（400/403/404/409） | 四类 identifier 命中/未命中 404/非法 400；phone 仅查 `member_identities`（构造 `primary_phone_hash` 非空但身份表无记录的用例必须 404，防双真源回归）；merged 归一含多跳与超跳 409；frozen/closed 语义；冲突 409；无权限 403；数据范围/租户隔离；手机号明文不出现在响应/日志/审计；响应 `current_attribution` 与实例一致；单测 + API 测试 |
| MP-T15 POS `member_ref` 校验接线（依赖 MP-T14 + MP-T16） | §3.10、D-MP-08、§8.5 | 在 `meta/services/retail_transaction_service.py` 交易提交/过账入口（带 `member_ref` 时）调用 `MemberResolveService` 按 `member_no` 解析：active 正常过账并 `bind_auto`（`source_doc_type='pos_transaction'`、`source_doc_id=transaction_id`、`biz_key='attr:bind:pos:{transaction_id}'`，`shop_id` 取交易门店；已有当前归属则 no-op 不报错）；frozen 过账 + `member_usable=false`；merged 过账 + `member_normalized_to` + 用 survivor 触发 bind；未命中/closed 默认不拒单（`retail.member_ref_strict` 默认 false，读取配置安全默认值），返回 `member_ref_valid=false` + `MEMBER_REF_NOT_FOUND`/`MEMBER_REF_NOT_ACTIVE` 提示并写审计；strict=true 时按错误码拒绝；解析/归属异常一律吞并写审计，不阻断交易；`meta/api/retail_api.py` 响应透传校验字段；**不改 `retail_transactions` 表结构、不加会员列** | 有效 member_ref 正常过账且自动 bind；无效不拒单且响应带告警码；strict 开关开启时拒绝码正确；frozen/merged 提示正确；重复过账/重试 `biz_key` 幂等不重复 bind；自动 bind 失败仍成功过账并留审计；不回归零售既有测试（`meta/tests/service/retail/test_retail_transaction_service.py`、`meta/tests/api/test_retail_api.py`、`meta/tests/api/test_retail_member_lookup_api.py`） |

**M1 实施任务清单（细化，文件与顺序见 §8）**：

| 子任务 | 内容 | 主要文件（新建/修改） | 依赖 |
|---|---|---|---|
| MP-T16a | 归属 YAML（字段/枚举/索引/守卫/权限种子） | 新建 `meta/schemas/member_attribution.yaml`；改 `meta/schemas/member_account.yaml`（权限种子 +`member_account:resolve`） | — |
| MP-T16b | 迁移 v589（表/索引/触发器/枚举/权限种子 3 项）+ 生成 schema 同步 | 新建 `meta/migrations/v589__omni_member_attribution.py`；更新 `meta/schemas/generated_schema.sql`（`python -m meta.tools.sync_schema --diff/--execute`） | T16a |
| MP-T16c | 守卫注册（append-only 与归属校验） | 改 `meta/core/omni_guards.py` | T16a |
| MP-T16d | 归属服务（事件追加/幂等/当前/历史/自动 bind） | 新建 `meta/services/member_attribution_service.py` | T16b |
| MP-T16e | 归属 API + 注册自动 bind 接线 + 归属审计 | 改 `meta/api/member_api.py`、`meta/services/member_account_service.py` | T16d |
| MP-T14a | 识别服务（四类 identifier / 归一 / 状态 / 审计，复用 identity helper） | 新建 `meta/services/member_resolve_service.py` | T16d |
| MP-T14b | 识别 API（`POST /api/member/resolve`） | 改 `meta/api/member_api.py`（`member_bp` 已注册，不新建蓝图） | T14a |
| MP-T15a | POS `member_ref` 校验 + 自动 bind 接线（strict 开关、不拒单默认） | 改 `meta/services/retail_transaction_service.py`、`meta/api/retail_api.py` | T14a、T16d |
| MP-T15b | POS 校验测试 + 零售回归 | 新建/并入 `meta/tests/service/retail/`、`meta/tests/api/` 相关用例 | T15a |
| TEST-MP-M1 | 契约/SSOT/服务/API 测试与既有测试更新 | 新建 `meta/tests/omni/test_omni_member_resolve_service.py`、`test_omni_member_attribution_service.py`、`test_omni_member_m1_metadata_contract.py`、`test_omni_member_resolve_api.py`；改 `meta/tests/omni/test_omni_member_metadata_contract.py`（21→24 union）、`meta/tests/omni/test_omni_ssot_guard.py` | 各实现任务 |

**M1 验收命令**：新增测试文件后追加到 §5 验收命令（统一入口 `python d:\filework\test.py --root d:\filework\omni-impl-worktree --file ...`，禁 pytest）；M1 回归须覆盖 §5 既有 7 个测试文件 + M1 新增测试文件 + 零售相关既有测试文件，不新增失败。

### M2 · 订单/退货/平台接线（**可选紧接**，P0；其中 POS 积分入账分支可后置）

| 任务 | 依据 | 实现要点 | 出口条件 |
|---|---|---|---|
| MP-T1 订单完成积分入账接线（**POS `retail_transaction` 分支可选紧接**；`sales_order` 分支后置） | 母 spec §4.7；本 spec §3.3 | 订单 `completed` 事件回调 `MemberGrowthService.earn_for_order`；`biz_key` 由来源单据确定（`sales_order:{id}` / `retail_transaction:{id}`），重复事件幂等；平台渠道 `points_sync` limited 透传提示、unsupported 拒绝但**不阻塞订单完成**（记录拒绝任务/审计）；失败重试不造成双倍积分 | 订单完成/重放各 1 次流水；平台 unsupported 订单仍可完成且留拒绝痕迹；E2E 覆盖 |
| MP-T2 退货/取消冲正接线（**POS `retail_return` 分支可选紧接**；`sales_return` 分支后置） | 母 spec §2.5.4；本 spec §3.3 | 确认退货/整单取消回调 `reverse_for_return`；按原单 `biz_key` 关联，部分退货累计不超原积分；已花完按扣至 0 + `adjusted=true` + 任务；原积分未入账不得冲正 | 部分/多次退累计正确；超扣不产生负余额；幂等重放不重复冲正 |
| MP-T3 平台同步门禁接线 | 母 spec §2.5.5；本 spec §3.5/§3.6 | 平台数据同步前校验 `platform_data_sharing` 同意 + 对应渠道能力（如 `points_sync/tier_sync/order_history_read`）；撤回同意触发 `platform_sync_stopped` 下游通知；无同意拒绝并写审计 | 撤回同意后同步被阻断；limited 能力透传话术；单测 + 接线测试 |
| MP-T4 营销触达同意门禁接线 | 母 spec §2.5.5 | 短信/push/邮件入口统一调营销同意门禁；拒绝记录 `consent_denied`（含触达类型/活动）；渠道精确优先 | 三类营销各覆盖未同意拒绝、同意放行、global 回退 |
| MP-T17 B2C 订单买家/会员挂点（**P1 后置**） | §3.11、D-MP-10 | `sales_order.yaml` 同步新增 `buyer_party_id`（FK `parties(person)`）与 `member_ref`（`member_no` 文本、无外键）+ 索引（迁移号取当次最大 +1，`customer_account_id` 必填不动）；电商转单/审单按「官方绑定 `buyer_id → member_identities`」优先回填两者，`resolve` 命中可回填 `member_ref`；游客单留空且不阻断下单；非会员建档默认不自动执行；订单反查按 `member_ref` 与 POS 同口径 | 列/索引/契约测试（含 person 类型与跨租户校验）；`sales_order.yaml` 与 `generated_schema.sql` 同步；绑定命中/识别命中/游客三路径；写入失败不阻断下单；订单表无积分/等级冗余（D-MP-06 守卫）；`member_ref` 反查命中 |

### M3 · 运营管理 API（P1，后置）

| 任务 | 实现要点 | 出口条件 |
|---|---|---|
| MP-T5 等级管理 API | 复用 `member_tier:*` 权限；`tier_code`/`rank` 唯一校验；`min_growth` 单调递增校验；已被会员引用的等级只允许改名称/权益/有效期，不允许降 rank 或删除；`downgrade_enabled` 仅显式开启才生效；变更写审计 | CRUD + 冲突/引用拒绝 + 403 + 审计测试 |
| MP-T6 能力矩阵管理 API | `GET/PUT /api/member/channel-capabilities`（`member_channel_capability:read/update`）；`valid_from <= valid_to` 校验；`limited/unsupported` 必须填 `limitation_note`；变更写审计；默认种子不可物理删，仅可停用/改有效期 | 读写/校验/审计/权限测试 |
| MP-T7 会员查询与合并日志 API | 会员分页检索（手机号后 4 位/会员号/等级/状态，手机号精确查询走 hash）、合并/拆分日志列表（`member_merge_log:read`）与账本筛选（类型/来源单据/时间）；全部输出掩码 | 检索命中/脱敏/权限测试 |
| MP-T8 人工调账与兑换加强 | 基于 `POST /api/member/ledger/entries`（`member_growth_ledger:adjust`）或新增专用端点：原因/工单必填、操作人 + `biz_key` 幂等、调账上限与负向调账校验、禁止调分变负；兑换扣减复用 `redeem` 语义 | 权限/幂等/审计/超限测试 |

### M4 · 过期与等级有效期任务（P1，后置）

| 任务 | 实现要点 | 出口条件 |
|---|---|---|
| MP-T9 积分过期调度任务 | 定时/批量调用 `expire_points`；分页上限与游标、单次最大过期数、幂等（`expire:{id}` 已存在跳过）；`members` 非 active 跳过并记录；写运行摘要与失败重试；提供手工触发接口/命令；产生 `source_doc_type='expire_job'` 流水与 `points_posted` 事件 | 跨日多次运行不重复扣减；FIFO 剩余正确；部分消耗批次按剩余过期；重算一致 |
| MP-T10 等级有效期与降级 | `tier_valid_until` 到期评估：`downgrade_enabled=1` 才允许按当前 `growth_total` 重算等级（追加 `tier_changed` 审计），否则维持原等级并顺延/标记；与过期任务分事务；输出到期清单 | 开启降级/未开启两路径测试；到期边界（含时区 Asia/Shanghai）测试 |

### M5 · 合规与数据治理（P2，后置）

| 任务 | 实现要点 | 出口条件 |
|---|---|---|
| MP-T11 同意策略版本与再授权 | `policy_version` 变更后旧同意视为待重授权；按 `consent_type` 批量生成待办/触达；记录重授权证据 | 版本升级后未重授权被门禁拒绝 |
| MP-T12 注销后数据最小化与留存 | 关闭账户后延迟匿名化（保留账本主体为掩码/内部 id）、清理多余 PII、保留合并/审计快照；明确留存期限与删除任务 | 注销后不可检索明文/不可 reveal；账本守恒不受影响 |
| MP-T13 会员数据导出与权限复核 | `member_account:export` 导出脱敏清单（不含明文手机号）；`sensitive_read` 与 `member_points:adjust` 高敏权限双人复核配置与审计抽查 | 导出脱敏、越权 403、审计可追溯 |

---

## 7. 关键决策与待决问题

### 7.1 已定决策

| 编号 | 决策 | 理由 |
|---|---|---|
| D-MP-01 | 余额口径为 Σ posted；过期通过追加 expire 负流水实现，原流水不改状态、查询不按 `expires_at` 过滤 | 账本整表 append-only；墙钟过滤会破坏 FIFO 与对账；过期任务可重跑幂等 |
| D-MP-02 | `limited` 能力降级放行并透传 `limitation_note`；`unsupported/未配置/停用/过期` 拒绝 | 业务可见且可追踪，不静默跳过；拒绝时 `configured` 区分未配置 |
| D-MP-03 | 账户关闭采用同步前瞻校验（余额为 0 + 无营销授权），不做异步清理兜底 | 关闭后账本/同意不可再生，先拦截避免脏终态 |
| D-MP-04 | 等级默认只升不降，降级按 tier 配置在 M4 才开启 | 避免过往消费下滑导致会员体验突变；运营可按等级显式开启 |
| D-MP-05 | 身份表只存 hash + 掩码；会员域仅 `member_accounts.primary_phone` 可 reveal | 最小化 PII 落点，统一走 PII reveal 权限与审计 |
| D-MP-06 | 订单/零售表不存会员积分/等级冗余列 | 订单域与会员域解耦，防止双写不一致（G-GEN-O4 守卫） |
| D-MP-07 | 会员识别走单一只读端点 `POST /api/member/resolve`；入参手机号仅内存归一化+hash；响应全掩码；`merged` 归一到 survivor（≤5 跳）；`frozen` 200 但 `usable=false`；`closed` 409；成功不逐条审计、仅拒绝/归一写审计；新增权限 `member_account:resolve` | 收银高频识别不能泄漏明文或写爆审计；新权限与普通读隔离便于收银角色最小授权 |
| D-MP-08 | 归属采用追加事件表 `member_attributions`（`bind/rebind/release`），当前归属=最新事件；重复 bind 拒绝、改归属须显式 rebind 带原因；只留痕不做分账；POS 带 `member_ref` 默认不拒单（严格模式由开关控制） | 历史归属不可回填，必须首日留痕；不改订单/POS 表保持域解耦；收银可用性优先 |
| D-MP-09 | 分期收敛：M1（识别 + POS `member_ref` 校验 + 归属留痕）当前唯一必做；M2 的 POS 积分入账分支可选紧接；M3–M5 及其他 P1/P2 后置 | 当前诉求聚焦「识别用户」，先打通最小闭环，运营与合规类需求按实际排期启动 |
| D-MP-11 | SSOT 与元数据模型驱动审视定案：① 识别手机号唯一查 `member_identities`，删除 `primary_phone_hash` 回退；② 归属唯一事实 = `member_attributions` 追加事件表，当前归属取最新事件，禁止任何归属缓存列，`register_shop_id` 仅注册事实；③ 归属权限按对象种子 `member_attribution:read/create`，M1 权限增量 3 项共 24 项，契约测试改 union 断言；④ 新表按元数据模型驱动交付（YAML + locked 枚举 + 迁移 DDL 逐字一致 + guards + generated_schema + 契约测试）；服务分层 `member_resolve_service` / `member_attribution_service` 单点收敛，自动触发只经服务层 | `register()` 中 `primary_phone_hash` 实际恒为 `None`，回退匹配永远落空且形成双真源误导；事件溯源避免缓存列双写与并发漂移；普通资料编辑权限不应能改归属；元数据驱动保证 Schema/枚举/权限/契约单点声明 |
| D-MP-10 | B2C 订单采用「C 端自然人主档 + 会员子账户」标准范式：`sales_orders` 新增可空 `buyer_party_id`（FK `parties(person)`）与 `member_ref`（`member_no` 快照、无外键），订单表不存积分/等级冗余；`customer_accounts` 仍为 B2B 售达方，B2C 转单占位客户不视为真实买家；游客单两字段留空、仅留平台 `buyer_id` 镜像；非会员建档默认不自动执行；属 P1 后置，不占 M1 | 对标有赞/微盟（同一客户 ID，会员为客户子集）、Shopify（Customer 与 Company 分离）、Square/Salesforce（客户档案 + 会员账户）的通用做法；补齐 B2C 订单与买家/会员断链；沿用 `customer_accounts` 不混合 B2B/B2C 语义 |

### 7.2 待决问题（M1 实现前 / 后续评审前确认）

| 编号 | 问题 | 建议默认 |
|---|---|---|
| Q-MP-01 | 积分计分基数是否扣减优惠/运费、按实付还是商品行金额 | 沿用种子：`paid_amount`，`exclude_shipping=true`；优惠扣减在订单规则命中前完成 |
| Q-MP-02 | 部分退货冲正按比例还是按实退金额 | 优先按原单行分摊比例；无法分摊时按实退金额/原实付比例 |
| Q-MP-03 | 过期是否支持多批次部分过期（earn 批次部分消耗后剩余过期） | 已按 FIFO 剩余额度实现，确认与运营口径一致即可 |
| Q-MP-04 | 平台积分同步遇到平台侧已有积分/冲突时归属 | M2 先做能力拒绝与跳过，不自动合并平台积分；需平台侧对账另立项 |
| Q-MP-05 | 积分精度（浮点 vs 整数分） | 当前账本字段浮点；对外展示按 2 位小数，调账最小单位 1 分（M3 收敛） |
| Q-MP-06 | 合并后原账户等级有效期如何继承 | 取较高 rank 的 `tier_valid_until` 较大者；拆分按快照恢复 |
| Q-MP-07 | 归属口径：首次注册 / 首次识别 / 首笔带 `member_ref` 交易 / 加盟与直营差异 | 默认取「首个可确定门店的事件」：POS 注册带门店，或首笔带 `member_ref` 的过账交易；加盟与直营 M1 一视同仁，结算阶段再区分 |
| Q-MP-08 | 归属维度：门店 / 导购 / 加盟商是否需要多级归属或跨店调动 | M1 只记录 `shop_id + staff_ref` 单级当前归属；多级（大区/加盟商）与调动审批后置 |
| Q-MP-09 | 识别入口与卡号类型：除手机号/会员号外，是否启用实体会员卡号、外部平台会员码 | M1 支持 `member_no / phone`；`member_card / identity` 端点预留，未配置数据时返回 404 |
| Q-MP-10 | 本期是否启用 POS 成交/退货积分入账（MP-T1/T2 的 `retail_transaction / retail_return` 分支） | 默认暂不启用，M1 验收通过后按运营意愿紧接；启用前需确认 Q-MP-01/02 计分与冲正口径 |
| Q-MP-11 | 非会员 B2C 买家的客户建档触发与 PII 边界（转单自动建 party vs 客服/运营授权后建；按手机号/收件人建 party 的合规口径） | 默认不自动建档：转单仅在官方绑定或 `resolve` 命中会员时写 `buyer_party_id`/`member_ref`，游客单留空；非会员建档走客户域后续流程（`parties(person)`，`source='ecommerce_buyer'`，最小 PII + 审计） |

---

## 8. M1 实现方案（SSOT 与元数据模型驱动，D-MP-11）

> 本节为 M1（MP-T14 / MP-T15 / MP-T16）的执行级方案：先定唯一真源与禁止项，再按元数据模型驱动交付 Schema/枚举/权限，最后落地服务、API 与接线。执行期以本节 + §0 为准。

### 8.1 SSOT 审视结论（唯一真源与禁止项）

| 主题 | 唯一真源 | 必须禁止 | 依据 |
|---|---|---|---|
| 手机号 → 会员 | `member_identities(identity_type='phone', status='active')`，入参 `channel` 精确优先 → `channel='global'` 回退；归一化/hash/掩码复用 `member_identity_service.normalize_phone / hash_identity / mask_phone` | 回退读 `member_accounts.primary_phone_hash`（`register()` 实际写 `None`）；自写第二套归一化；落明文或完整 hash 到日志/审计 | §3.8、D-MP-11 |
| 会员号 / 外部身份 → 会员 | `member_accounts.member_no`；`member_identities(channel, external_member_no)`（`member_card`/`identity` 无配置数据返回 404） | 访问 `customer_accounts`；查询 `sales_orders`/`retail_transactions` 作为识别源 | §3.8、Q-MP-09 |
| 当前归属 | `member_attributions` 最新事件（`id DESC`，索引 `(tenant_id, member_id, id DESC)`） | 在 `member_accounts` 或任何表新增 `current_shop_id / current_staff_ref / attribution_status` 等缓存列；把 `register_shop_id` 当当前归属读取 | §3.9、D-MP-08、D-MP-11 |
| 归属写入 | `MemberAttributionService.append_event()`（唯一写入口） | 业务代码直接 `INSERT INTO member_attributions`；UPDATE/DELETE 历史事件（触发器 + 服务双拦截） | §3.9 |
| 归属权限 | YAML `seeds.permissions` 声明 → 迁移 `PERMISSION_SEED` → `permission_sync_service` 同步 | 复用 `member_account:read/update`；硬编码权限名而无种子 | §4.3 |
| 枚举（动作/来源单据） | YAML locked enum ↔ 迁移 `NEW_ENUMS` ↔ DDL `CHECK` 三处一致 | 三处任何一处漂移；使用自由文本 | §2、§8.2 |
| Schema | `meta/schemas/member_attribution.yaml` 生成 DDL == 迁移 DDL；`generated_schema.sql` 同步 | 手写 DDL 与 YAML 不一致；跳过 `sync_schema --diff` | `meta/core/schema_generator.py` |
| 响应摘要与审计 | 复用 `MemberAccountService.serialize_account` 掩码口径；审计复用 `omni_common.write_audit` / `_audit` 风格 | 返回明文手机号；成功识别逐条写审计；自动 bind 失败抛异常阻断交易 | §3.8、§3.9 |

### 8.2 元数据模型驱动交付物（表 / YAML / 迁移 / 守卫）

**新表 `member_attributions`（追加型事件表；迁移号实现时取当前最大 +1，当前应为 `v589`）**

| 列 | 类型/语义 | 约束 |
|---|---|---|
| `id / tenant_id / uid / created_by / created_at` | 审计公共列（沿用仓库标准列） | `id` 主键；`tenant_id` 非空；`uid` 唯一（如仓库标准要求） |
| `member_id` | 归属会员 | `NOT NULL`，FK `member_accounts(id)` |
| `action` | 事件类型 | locked 枚举 `bind / rebind / release`，DDL CHECK 约束 |
| `shop_id` | 归属门店 | `NOT NULL`，FK `locations(id)`（或仓库实际门店表名，以 YAML/迁移校验为准） |
| `staff_ref` | 导购/经办人引用（可选） | 可空文本 |
| `channel` | 来源渠道 | 13 渠道枚举（复用身份/能力矩阵同一渠道枚举，不新增第 14 值） |
| `source_doc_type` | 事件来源单据类型 | locked 枚举 `member_register / pos_transaction / manual`，DDL CHECK 约束 |
| `source_doc_id` | 来源单据 id/文本 | 可空 |
| `reason` | 原因 | `rebind/release` 服务层必填（可空存储，校验在服务层） |
| `biz_key` | 幂等键 | `NOT NULL`；`UNIQUE(tenant_id, biz_key)`；自动键 `attr:bind:register:{member_id}`、`attr:bind:pos:{transaction_id}` |
| `occurred_at` | 业务发生时间 | `NOT NULL`（默认当前时间） |

**索引**：`UNIQUE(tenant_id, biz_key)`、`INDEX(tenant_id, member_id, id DESC)`（当前归属/历史）、`INDEX(tenant_id, shop_id, action)`（按门店/动作统计）。

**元数据与迁移文件清单**

1. 新建 `meta/schemas/member_attribution.yaml`：
   - `id: member_attribution`，`table_name: member_attributions`，字段语义（上方列）、`locked` 枚举 2 组：`MEMBER_ATTRIBUTION_ACTION`（`bind/rebind/release`）、`MEMBER_ATTRIBUTION_SOURCE_DOC_TYPE`（`member_register/pos_transaction/manual`）；
   - `indexes` 声明上述 3 个索引；`ui`/列表视图声明（当前归属、历史事件）；
   - `guards` 引用 `meta/core/omni_guards.py` 已注册守卫（新增 `omni_member_attribution_*`：append-only 写拦截、`shop_id` 必填、`action` 合法性等，注册后再在 YAML 引用）；
   - `seeds.permissions` 声明 `member_attribution:read`、`member_attribution:create`。
2. 修改 `meta/schemas/member_account.yaml`：`seeds.permissions` 追加 `member_account:resolve`（不改字段与既有权限）。
3. 新建 `meta/migrations/v589__omni_member_attribution.py`（仿 `v587__omni_member_metadata.py` 结构）：
   - `TABLE_SQLS`：建表 DDL 必须与 YAML 生成 DDL 逐字一致（含 CHECK 与默认值）；
   - `INDEX_SQLS`：3 个索引；
   - `APPEND_ONLY_TRIGGERS` + `_do_triggers`：为 `member_attributions` 建 BEFORE UPDATE / BEFORE DELETE 触发器，`RAISE(ABORT, 'member_attributions is append-only')`；
   - `NEW_ENUMS`：2 组 locked 枚举种子（与 YAML、DDL CHECK 一致）；
   - `PERMISSION_SEED`：M1 增量 3 项（`member_account:resolve`、`member_attribution:read`、`member_attribution:create`），权限编号取库内当前最大值 +1，不占号；
   - `verify` / `rollback` 分支与 v587 同风格。
4. 同步生成 Schema：在 `d:\filework\omni-impl-worktree`（分支 `agent/omni-impl`）运行 `python -m meta.tools.sync_schema --diff`，确认仅新增 `member_attributions` 相关条目（无未豁免漂移）后运行 `--execute`，更新 `meta/schemas/generated_schema.sql`；如有存量漂移走 `meta/schemas/drift_allowlist.json` 原则，不得顺手改无关表。
5. 守卫：`meta/core/omni_guards.py` 注册归属守卫；扩展 `meta/tests/omni/test_omni_ssot_guard.py`：① `member_accounts` 不得出现归属缓存列（`current_shop_id / current_staff_ref / attribution_status` 等）；② 会员域代码不得引用 `customer_accounts`；③ 零售/订单域不得 JOIN/读取 `member_attributions`（只经 `MemberAttributionService`）；④ `member_attributions` 存在 append-only 触发器。
6. 契约测试：更新 `meta/tests/omni/test_omni_member_metadata_contract.py`（权限断言改为 `YAML(24) == v587(21) ∪ v589(3)`，保留 v587 基线断言）；新建 `meta/tests/omni/test_omni_member_m1_metadata_contract.py`（新表 DDL == YAML、2 组枚举三处一致、权限 3 项、索引、触发器拒绝 UPDATE/DELETE）。

### 8.3 服务与 API 分层（单点收敛）

**`meta/services/member_resolve_service.py`（只读，新增）**
- `resolve(identifier_type, identifier, channel='global', shop_id=None)` → 统一返回结构：`{found, usable, member: {id, member_no, status, tier_code, tier_name, points_balance, growth_total, primary_phone_mask}, normalized: bool, normalized_from_member_id, current_attribution, warnings}`；空/非法类型抛 `MEMBER_RESOLVE_IDENTIFIER_REQUIRED / _TYPE_INVALID / _INVALID`；未命中 404 `MEMBER_RESOLVE_NOT_FOUND`；冲突 409 `MEMBER_IDENTITY_CONFLICT`（含候选与合并建议）；`merged` 跟链 ≤5 跳（防御成环），超限 409 `MEMBER_MERGE_CHAIN_TOO_DEEP`，归一后写审计 `member_resolve_normalized`；`closed` 409 `MEMBER_ACCOUNT_NOT_ACTIVE`；`frozen` 200 `usable=false`；成功不写审计；拒绝写 `member_resolve_denied`。审计 extra 只含 `identifier_type / channel / shop_id / reason_code`，不含 identifier 原文与 hash。
- 复用 `member_identity_service` 的归一化/hash/掩码与 `MemberAccountService` 的账户/tier 读取；不得写任何表。

**`meta/services/member_attribution_service.py`（新增）**
- `append_event(member_id, action, shop_id, channel='global', staff_ref=None, source_doc_type='manual', source_doc_id=None, reason=None, biz_key=None, occurred_at=None, actor=None)`：校验 action∈枚举、shop_id 必填、`rebind/release` 必填 reason；`biz_key` 已存在时直接返回既有事件且 `idempotent=true`（幂等分支不重复写审计，避免重试噪音）；`bind` 时事务内取当前归属，已有则抛 409 `MEMBER_ATTRIBUTION_ALREADY_BOUND`；`rebind` 需已有当前归属（否则 409/404 按 §3.9 口径，建议 404 `MEMBER_ATTRIBUTION_NOT_FOUND`）；`release` 无当前归属 404 `MEMBER_ATTRIBUTION_NOT_FOUND`；成功追加事件并写审计 `omni.member.attribution_{action}`。
- `current_attribution(member_id)` → 最新事件（无则 None）；`history(member_id, page/page_size)` → 分页事件列表。
- `bind_auto(member_id, shop_id, channel, source_doc_type, source_doc_id, member_no)`：供注册/POS 调用；已有当前归属则直接返回（no-op，`idempotent=false`、`skipped=true`），不抛 409；`biz_key` 复用自动键；任何异常捕获并写 `omni.member.attribution_auto_bind_failed`（`success=false`）审计，不向上抛。
- 权限与审计：API 层用 `require_permission('member_attribution:create')` / `('member_attribution:read')`；租户谓词与数据范围守卫与现有 member_api 一致。

**接线点（只改调用，不改表结构）**
- `MemberAccountService.register()`：`register_channel='pos'` 且 `register_shop_id` 存在时，在注册事务提交后调用 `bind_auto(member_id, shop_id=register_shop_id, channel='pos', source_doc_type='member_register', source_doc_id=str(member_id), biz_key='attr:bind:register:{member_id}')`；失败不影响注册结果。
- `retail_transaction_service` 交易提交/过账：带 `member_ref` 时调 `MemberResolveService.resolve('member_no', member_ref, channel='pos', shop_id=门店)`；按 §3.10 与 §8.5 处理响应；成功后（含 merged 归一后的 survivor）调 `bind_auto(..., source_doc_type='pos_transaction', source_doc_id=str(transaction_id), biz_key='attr:bind:pos:{transaction_id}')`。
- `meta/api/member_api.py`：在既有 `member_bp` 新增 3 个端点（不新建蓝图）；
- `meta/server.py`：`member_bp` 已注册，无需改动。

### 8.4 MP-T14 实施步骤（识别）

1. 新建 `member_resolve_service.py`：先写 identifier 归一与查询（member_no / phone / member_card / identity），phone 只查 `member_identities`（channel 精确 → global 回退，`status='active'`）。
2. 实现 merged 链归一（循环上限 5，记录 `normalized_from_member_id`；成环或超 5 跳 409）与状态语义（frozen/closed/active）。
3. 接入 `current_attribution`：直接调用 `MemberAttributionService.current_attribution(member_id)`，生产代码不加 fallback 或 try/except 吞错（表由 MP-T16 先行落地）。
4. 在 `member_api.py` 增 `POST /api/member/resolve`：解析 JSON → 调服务 → 映射错误码（400/403/404/409）→ 返回掩码摘要；`require_permission('member_account:resolve')`；写审计在服务层统一。
5. 测试 `test_omni_member_resolve_service.py` + `test_omni_member_resolve_api.py`：四类 identifier、404/400、merged 多跳/超跳/环、frozen/closed、冲突、双真源回归（`primary_phone_hash` 有值但 `member_identities` 无记录 → 404）、明文不落响应/审计、403/租户/数据范围。

### 8.5 MP-T15 实施步骤（POS `member_ref` 校验与自动 bind）

1. 在 `meta/services/retail_transaction_service.py` 定位交易提交/过账入口（读 `meta/api/retail_api.py` 中 `submit_transaction` 调用链，确认过账成功、拿到 `transaction_id` 与门店 `shop_id` 的时机）。
2. 入口内：若交易 `member_ref` 非空，调用 `resolve('member_no', member_ref, channel='pos', shop_id=shop_id)`：
   - active → 正常过账，交易结果附 `member_ref_valid=true`、`member_usable=true`，过账后 `bind_auto`；
   - frozen → 正常过账，`member_ref_valid=true`、`member_usable=false`；
   - merged → 正常过账，`member_normalized_to`（survivor `member_no`），以 survivor 调 `bind_auto`；
   - 未命中/closed → 默认不拒单，`member_ref_valid=false`，按 `MEMBER_REF_NOT_FOUND` / `MEMBER_REF_NOT_ACTIVE` 填告警并写审计（`omni.member.member_ref_invalid`）；`retail.member_ref_strict` 为 true 时抛对应错误拒绝过账；
   - resolve 或 bind 抛任何异常：捕获，写审计 `omni.member.member_ref_check_failed`，交易继续（不阻断）。
3. `meta/api/retail_api.py` 透传上述响应字段（不改既有字段语义）；不新增 `retail_transactions` 列。
4. 测试：POS 校验新增用例（可新建 `meta/tests/omni/test_omni_member_pos_member_ref.py` 或并入 `meta/tests/service/retail/test_retail_transaction_service.py`），同时回归 `meta/tests/api/test_retail_api.py`、`meta/tests/api/test_retail_member_lookup_api.py`。

### 8.6 执行顺序与验收门禁

1. MP-T16a/b/c（YAML + 迁移 v589 + 守卫 + 生成 schema）→ 跑 `test_omni_member_metadata_contract.py`、`test_omni_member_m1_metadata_contract.py`。
2. MP-T16d/e（归属服务 + API + 注册自动 bind）→ 跑 `test_omni_member_attribution_service.py`、`test_omni_member_api.py`。
3. MP-T14（识别服务 + API）→ 跑 `test_omni_member_resolve_service.py`、`test_omni_member_resolve_api.py`。
4. MP-T15（POS 校验 + 自动 bind）→ 跑新增 POS 用例 + 零售相关既有测试。
5. 收口：扩展 `test_omni_ssot_guard.py`，按 §5 两条验收命令（既有 7 文件 + M1 追加文件）全量回归，统一入口 `python d:\filework\test.py --root d:\filework\omni-impl-worktree --file ...`，禁 pytest；不新增失败（历史 8 条基线失败不属本域），完成后 `git commit --no-verify` 并验证 `git log --oneline -1` 与 `git status --short`。
