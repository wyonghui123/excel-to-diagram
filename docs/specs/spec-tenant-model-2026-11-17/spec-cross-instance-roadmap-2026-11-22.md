# Specification：跨实例协作路线图与场景契约（S8–S11）

> 版本 v1.3（2026-11-22，二次核对：迁移号后移、边表只承接数量型关系、视图/对账先排除 collab、
> 规则不注册、路由 fail-closed、补 cryptography 依赖）。
> 版本 v1.2（2026-11-22，补 §12 实施任务分解；对账改为复用 `doc_flow_reconcile`，不新建引擎）。
> 版本 v1.1（2026-11-22，单一事实 / 元数据模型驱动审视：单据关系复用 `doc_flow_edges`、
> `external_ref` 泛化为身份别名表、P–T 场景并入矩阵、新增 AC-46～AC-50）。
> 版本 v1.0（2026-11-22，固化场景矩阵与 S8/S10/S11 契约）。
> 前置：[S1–S7](./spec-cross-instance-collaboration-2026-11-21.md)（已实施）、
> [S9 双方直连](./spec-b2b-direct-connect-2026-11-22.md)（已细化）。
> 行业依据：[industry-research-cross-instance-roadmap-2026-11-22.md](./industry-research-cross-instance-roadmap-2026-11-22.md)（下称「研究」）。
> 本文只写**契约与验收**；行业论证不重复，引用研究对应章节。

## 0. 实现契约摘要

```
矩阵      ：A–T 共 20 类场景 × 5 要素（信任/交互/幂等/失败/验收），任一格为空即视为未定义
S8        ：回执消费 + hold 暂存 + 死信/过期终态；不做自动重排、不做字段级合并
S9        ：见 spec-b2b-direct-connect-2026-11-22.md（本文不重复，仅补边界）
S10       ：external_ref 映射（独立命名空间 + 唯一）+ 声明式字段映射 + 只读批量对账
S11       ：轻目录（寻址/能力/证书）+ 本地路由清单；不做报文 hub；维持 S6 单跳
贯穿      ：断链演练 runbook / 四类对账差异 / 三项可观测指标
新增表    ：collab_inbound_hold（S8）、collab_identity_alias（S10，同时承载 §12.2 uid 别名）；S11 零新表
新增列    ：integration_connection.mapping_profile（S10）；purchase_contract.source_doc_no（合同变更）
复用      ：数量型单据关系走 doc_flow_edges；结构型走 source_doc_no；投递/回执走 notification_deliveries；
            事件走 change_events；伙伴走 integration_connection；同一事实禁止建第二张表
迁移      ：按波次分配（W1 v345、W2 v346/v347、W3 v348/v349、W5 v350）
不改      ：uid / exchangeable / 单跳 / inbound_policy 既有取值 / 存量连接默认行为
```

**二次核对修正（v1.3，均基于代码事实）**

| # | 原方案 | 核对后 | 依据 |
|---|---|---|---|
| 1 | W1 用 v344 | **v345 起** | `v344__quality_inspection_seed.py` 已存在 |
| 2 | 所有单据关系写 `doc_flow_edges`，`quantity=0` | **只有数量型关系写边且 `qty>0`；结构型走 `source_doc_no`** | `attach_edge()` 拒绝 `qty<=0` 且会派生目标单据；对账器把 `qty<=0` 记为 `INVALID_QUANTITY` |
| 3 | 「天然不影响视图/对账」 | **必须先改视图与对账排除 `edge_kind='collab'`** | 消耗视图未过滤 `edge_kind`；对账各域也未过滤 |
| 4 | 把 `collab.link.*` 登记进 `doc_flow_rules` | **不登记** | `doc_flow_rule` 无 enabled 字段，写入会被派生引擎当规则执行 |
| 5 | 路由未命中一律回落本地 | **`mode=remote` 未命中即 `route_unresolved`** | 静默回落会造成跨实例/本地数据分叉 |
| 6 | 未声明签名依赖 | **`requirements.txt` 补 `cryptography`** | 环境已装但未声明，干净部署会缺 |

## 1. 场景矩阵（20 类 × 5 要素）

**读法**：每格必须能回答「信任怎么建、交互怎么收、重复怎么去、失败怎么办、怎么验收」。任一格写「待定」即不得进入实施。

| # | 场景 | 信任模型 | 交互语义 | 幂等键 | 失败处理 | 阶段 |
|---|---|---|---|---|---|---|
| A | 同实例同租户（本地） | 本地事务 | 同步调用 | 本地主键 | 事务回滚 | 已有 |
| B | 跨实例同租户（组织拆分） | 实例互信（`peer_instance_code`） | 单向 + 回执 | `uid + doc_version + action` | `disputed` / 人工 | S5–S8 |
| C | 跨租户 B2B（供应商/客户） | 双方直连 + 非对称签名 | 请求-响应 + 签名回执 | 传输 `message_id` + 业务 `uid` | 4xx 不重试；超时争议 | S9 |
| D | 集团总部 ↔ 事业部（同法人多实例） | 实例互信 + 路由清单 | 单向 + 回执 | `uid + doc_version` | 路由缺失回落本地 | S11 |
| E | 单实例多组织/工厂 | 本地（组织范围） | 同步 | 本地主键 | 回滚 | 已有 |
| F | 外部异构系统（SAP/Oracle/用友/金蝶） | 伙伴连接 + 签名/证书 | 批量 + 功能确认 | `external_ref` + 控制号 | staging 行级错误 | S10 |
| G | 外部 SaaS（电商/物流/支付） | 伙伴连接 + HMAC | webhook + 幂等 | 对端 `event_id` | 有界重试 + 死信 | S9/S10 |
| H | 集团内多级（经销/分子公司） | 实例互信 + 层级 | 单向 + 回执 | `uid + doc_version` | `disputed` / 人工 | S8/S11 |
| I | 三方协同（物流/仓储/报关） | 轻目录 + 直连 | 请求-响应 | `message_id` | 超时进争议 | S11 |
| J | 文件/邮件交换（SFTP/AS2） | 双方直连 + 签名 | 批量文件 + MDN | 文件名 + 控制号 | 重投 + 对账 | S9-P2/S10 |
| K | 主数据主控方（集团主控） | 实例互信（主控方权威） | 发布-订阅 | 主数据 `uid + version` | 版本裁决，不合并 | S8 |
| L | 批量迁移/期初导入 | 运维通道 | 批量导入 | 显式保留 `uid` | 全量回滚 | 已有 |
| M | 对账/结算 | 双方台账 | 批量对账 | `(uid, 期间)` | 四类差异 | 贯穿 |
| N | 逆向（退货/索赔） | 同 C / B | 请求-响应 + 回执 | `uid + doc_version` | 争议队列 | S9/S10 |
| O | 多协议伙伴（同一伙伴多通道） | 一行 = 伙伴 × 协议 | 按协议 | `message_id` | 按协议 | S10 |
| P | 中央仓 / 3PL（central WMS） | 货主 ↔ 仓，实例互信或伙伴签名 | 批量单据 + 整单确认 | 传输 `message_id` + 仓单号 | 拆单在发送方；库存快照对账 | S10 |
| Q | 合同 / 合同变更 | 实例互信或伙伴签名 | 单向 + 回执 | 合同 uid + `doc_version` | 变更单 + 生效日期 | S10 |
| R | 请购 / 集采（含合并） | 实例互信（同租户/集团） | 单向 + 回执 | 请购 uid + `doc_version` | 聚合失败进争议 | S10 |
| S | 服务中心 / 共享服务 | 实例互信或伙伴签名 | 单向 + 回执 | 工单 uid + `doc_version` | 显式转派，不自动中继 | S8 |
| T | 供应网络（多层级） | 伙伴签名 + 轻目录 | 直连或广播 | `message_id` + 参与方 ID | 跨层不做；mesh 可做 | S11 |

**结论性口径**：
- 只有 C/G/I/J 涉及跨信任边界签名；A/E/L 不走消息。
- 需要「回执消费」的是 B/C/D/F/G/H/I/J/N/P/Q/R/S（13 类）；需要「身份别名」的是 F/G/J/O/P/T（6 类）。
- P–T 的契约增量见 §3.1（身份别名）、§3.4（拆单/合并/变更关系）、§4（轻目录）；T 的跨层可视明确不做。
- 需要「路由清单」的只有 D/I/H；其余按连接直连。

## 2. S8：回执消费 / hold 暂存 / 冲突裁决

### 2.1 范围

| 做 | 不做 |
|---|---|
| 发送方消费回执并写回投递行 | 自动重排乱序报文（不猜测业务顺序） |
| `inbound_policy.action=hold` 暂存与人工重放 | 字段级自动合并 |
| 暂存 TTL、过期终态、异常事件 | 多跳转发 |
| 功能确认（`ack_mode=functional`） | 无限重试 |

### 2.2 `inbound_policy.action` 扩展（S7 闭集 → S8）

- 取值从 `{accept, reject}` 扩为 `{accept, reject, hold}`；`hold` 仅对声明了行的对象之外同样适用。
- `hold` 与 `lines` 可组合：先校验行规则，通过后再暂存。
- 保存校验沿用 `collab_policy.validate`，非法值仍返回 400 `inbound_policy_invalid`。

### 2.3 暂存数据模型（新表 `collab_inbound_hold`）

| 列 | 类型 | 说明 |
|---|---|---|
| `id` | integer | 主键 |
| `connection_id` | integer | 来源连接 |
| `peer_message_id` | string(128) | 对端传输 ID |
| `uid` | string(40) | 报文对象 uid |
| `object_type` | string(64) | `MetaObject.id` |
| `doc_version` | integer | 报文版本 |
| `payload` | text | 原始报文（JSON） |
| `payload_hash` | string(64) | 规范化 JSON 的 sha256 |
| `status` | string(20) | `holding / replayed / discarded / expired` |
| `reason` | string(200) | `policy_hold / manual` |
| `received_at` | datetime | 入站时刻 |
| `expires_at` | datetime | 过期时刻（默认 +7 天） |
| `replayed_at` | datetime | 重放时刻 |
| `last_error` | text | 重放失败原因 |

索引：`(connection_id, peer_message_id)` 唯一；`(status, expires_at)`；`(uid, doc_version)`。

**单一事实约束**：hold 不复制投递行、不新增回执表；`collab_inbound_hold` 是**唯一**保存「待处理原始报文」的表，按 `object_type` 通用（不为每种单据建表）。表必须 YAML 先行（`generic_api_mode: disabled`、菜单 `integration-collab-holds`、`tenancy: tenant`），迁移由 schema 生成，不手写 DDL。

### 2.4 状态机

```
holding ──人工重放成功──> replayed
holding ──人工丢弃────> discarded
holding ──TTL 到期────> expired（写 1 条 collab.inbound_exception，reason=hold_expired）
```

- `replayed` / `discarded` / `expired` 均为终态；重复重放返回首次结论，不改业务表。
- 暂存期间业务表不写、`change_events` 不发；受理结论为 `in_progress / reason=held`。

### 2.5 接口

| 方法 | 路径 | 语义 |
|---|---|---|
| GET | `/api/v2/integrations/collab/holds` | 列表（按状态/连接/uid 过滤，分页） |
| POST | `/api/v2/integrations/collab/holds/{id}/replay` | 走正常受理路径重放；幂等 |
| POST | `/api/v2/integrations/collab/holds/{id}/discard` | 丢弃并记审计 |

### 2.6 回执消费与功能确认

- 发送方只更新 `business_state / receipt_type / receipt_payload / signed / received_at`，不覆盖 `status`（沿用 S9 §5.4）。
- `ack_mode=functional`：回执表示「已收到且校验通过、业务待处理」，发送方记 `business_state=in_progress`；不得据此置 `accepted`。
- 回执验签失败 → `disputed/ack_invalid` + 异常事件，不重试。

### 2.7 冲突裁决（不做合并）

| 情形 | 结论 |
|---|---|
| 同 `uid`，`doc_version` 高于本地 | 正常落库（沿用 S6） |
| 同 `uid`，`doc_version` 低于本地 | `disputed/stale_version`，不暂存、不重排 |
| 同 `uid`，同版本，`payload_hash` 不同 | `disputed/replay_conflict`（409 语义） |
| 任一字段值不同 | 整单裁决，不做字段级合并 |

## 3. S10：异构连接器框架

### 3.1 `external_ref` → 通用身份别名表 `collab_identity_alias`

**单一事实判定**：外部单据号（`external_ref`）与 §12.2 的 uid 墓碑/别名（`uid_alias`）是同一类事实——「某命名空间下的别名 → 本地 uid」。不为两者各建一张表。

| 列 | 类型 | 说明 |
|---|---|---|
| `id` | integer | 主键 |
| `alias_type` | string(20) | `external_ref / uid_alias`（闭集，登记于 `meta/core/collab_identity.py`） |
| `scope` | string(64) | `external_ref` = `partner_code`；`uid_alias` = 原 `instance_code` |
| `alias_value` | string(128) | 原文（大小写敏感展示） |
| `alias_normalized` | string(128) | 归一化（小写 + 去空白），仅用于唯一性 |
| `uid` | string(40) | 本地对象 uid |
| `object_type` | string(64) | 仅 `external_ref` 必填；取自 `MetaObject.id` |
| `status` | string(20) | `active / retired` |
| `created_at` | datetime | 创建时刻 |

约束：
- 唯一 `(alias_type, scope, alias_normalized)`；冲突 409 `identity_alias_conflict`，不覆盖。
- 同一 `(alias_type, scope, uid)` 只允许一个 `active`；换号 = `retired` + 新建。
- `object_type` 必须 `exchangeable: true`，运行时从元数据校验，不维护对象白名单。
- 别名解析只允许一层，禁止链式（沿用 §12.2）。
- 反向查询 `uid → alias[]` 走 `(uid)` 索引。

**复用收益**：S10 落一张表即同时满足 §12.2 的墓碑/别名，不再排期第二张 `uid_alias`。

### 3.2 字段映射（`integration_connection.mapping_profile`）

新增 1 个 JSON 列，结构：

```json
{
  "order": {
    "source": {"po_no": "external_ref", "supplier_code": "supplier.code"},
    "defaults": {"currency": "CNY"},
    "lookups": {"uom": {"PCS": "piece", "KG": "kilogram"}},
    "required": ["po_no", "supplier_code"]
  }
}
```

- 只做「源字段 → 目标字段」与常量/码表；**不做表达式与脚本**。
- 映射键必须能在 `MetaObject` 字段或 `field_sets` 中找到；保存时校验，找不到 → 400 `mapping_field_unknown`。**不维护第二份字段清单**。
- 必填字段缺失 → `rejected/mapping_required_missing`，错误带字段路径。
- 未知源字段 → 忽略并记入 `unknown_fields`（沿用 S9 §5.7）。
- 码表命中失败 → `rejected/mapping_lookup_miss`，不做静默透传。
- 入站顺序固定为「验签 → 原始报文与哈希入证据 → 映射 → 落库」；映射不得改变原始哈希，签名验证的是原始报文。

### 3.3 批量对账（只读）

- **复用** `meta/core/doc_flow_reconcile.py` 的 `scan()`：结构域 / 边域 / 视图对账 / 事务互检沿用；只新增 `partner` 域做双边比对，**不新建对账引擎**。
- 输出四类差异：`extra`（本地有、对端无）、`missing`（对端有、本地无）、`mismatch`（值不同）、`dangling`（引用悬空）。
- 端点 `GET /api/v2/integrations/collab/reconcile?partner=&object_type=&from=&to=`，只读、可分页。
- 不落对账结果表；需要留存时由定时任务导出文件。
- 修复动作：`extra/missing` 走人工或重发；`mismatch` 进争议；`dangling` 复用 S7 巡检。

### 3.4 单据关系：数量型复用 `doc_flow_edges`，结构型走 `source_doc_no`

二次核对 `doc_flow_edges` 的真实约束后，修正 v1.1 的「全部关系都塞边表」：

- `attach_edge()` 要求 `quantity > 0`，且会触发目标单据派生（`derive()`），**不能用于纯结构关系**；
- 对账器把 `quantity <= 0` 记为 `INVALID_QUANTITY`，且尚未过滤 `edge_kind`；
- 消耗视图按 `(tenant, bo, id, item, pool)` 聚合，未排除 `edge_kind`。

因此分两类，不强行统一：

| 关系 | 承载 | 取值 |
|---|---|---|
| 请购 → PO（合并）、订单 → 发货单（拆分） | `doc_flow_edges` | 实际分摊 `quantity > 0`；`pool='collab'`；`edge_kind='collab'`；`rule_id='collab.link.consolidate/split'`；两端填本地 id（跨实例补 `source_instance_id/target_instance_id`）；唯一 7 元组天然幂等 |
| 合同变更（amend）、工单转派（transfer） | **不写边** | 变更：新 `purchase_contract` 行 + `source_doc_no`=原件 uid；转派：同 uid + `version+1`；两者均不需要关系表 |

必做的三处配套（都属于「不污染既有事实」）：

1. `doc_flow_consumed_view` 定义加 `WHERE edge_kind <> 'collab'`，并重生成快照；
2. `doc_flow_reconcile` 的边域 / 事务互检 / 视图对账统一加 `edge_kind <> 'collab'`；
3. `rule_id` 用保留前缀 `collab.link.*`，**不写入 `doc_flow_rule`**（该表无 enabled 字段，写入会被派生引擎当成规则执行）；规则加载器跳过该前缀。

合同 `effective_at` 仅作业务字段，不参与版本比较；WMS 拆单仍由发送方完成，接收方整单原子。

## 4. S11：路由与轻目录

### 4.1 边界（与「双方直连」统一）

- **不做报文 hub**：任何模式下业务报文都不得经过第三方实例存储转发。
- **可做轻目录**：只存 `instance_code / endpoint / capabilities / 公钥指纹 / protocol`，不存业务数据。
- 轻目录必须可整体关闭；关闭后直连仍可收发（对应 S9 AC-30）。

### 4.2 路由清单（部署期配置）

```yaml
collab_routing:
  - tenant_id: 1
    object_type: purchase_order
    partner_code: HQ01
    connection_code: conn-hq-po
    mode: remote          # local / remote / auto
```

- 业务流程只引用 `(tenant, object_type, partner)`，不得出现 URL / 实例地址。
- `mode=remote` 且查不到路由/连接不可用 → `route_unresolved` 失败，**不得静默回落本地**；只有 `mode=local/auto` 才允许回落。否则会出现「本应跨实例却写成本地」的数据分叉。
- 路由变更不改代码，只改配置。
- T 类供应网络：广播 = 逐伙伴生成投递（N 条），不做组播；跨层可视明确不做（§10）。

### 4.3 轻目录

- S11-P0：`integration_connection` 即本地目录，导出为只读快照（JSON），供人工交换。
- S11-P1：如需运行时发现，新增 `collab_directory_entry` 表（`partner_code, instance_code, endpoint, capabilities, public_key_fingerprint, status, updated_at`），唯一键 `(partner_code, instance_code)`。
- 目录条目为 `suspended/retired` → 出站 `skipped`、入站 403（沿用 S9 伙伴状态机）。

### 4.4 转发策略

- 默认关闭；仅当显式配置三元组 `(from_scope, object_type, to_partner)` 时才允许。
- 转发只产出「寻址结论」，不转发报文；仍受 S6 单跳约束。
- 未命中三元组 → 拒绝（`forwarding_denied`），不静默放行。

## 5. 贯穿项

### 5.1 断链演练 runbook

| 步骤 | 动作 | 记录字段 |
|---|---|---|
| 1 | 断开 A→B 链路 30 分钟 | 开始/结束时刻 |
| 2 | 期间产生 N 条待发单据 | 积压条数 |
| 3 | 恢复链路，等待自动重试 | 恢复耗时 |
| 4 | 核对业务表 | 重复行数（必须 0） |
| 5 | 跑日结对账 | 差异数（必须 0） |
| 6 | 归档演练报告 | 报告路径 + 结论 |

频率：每季度一次；发版涉及投递/回执时追加一次。

### 5.2 日结对账

- 四类差异（§3.3）+ `ack_timeout` 单列。
- 每类给修复归属：自动（重发）/ 人工（争议）/ 忽略（已退役）。
- 差异数 > 0 必须产生告警事件，不允许「静默归零」。

### 5.3 可观测

| 指标 | 口径 | 告警 |
|---|---|---|
| `collab_ack_timeout_rate` | 超时回执 / 已发出 | > 1% 且持续 15 min |
| `collab_signature_fail_rate` | 验签失败 / 入站 | > 0（安全事件） |
| `collab_reconcile_diff` | 日对账差异条数 | > 0 |
| `collab_hold_backlog` | `holding` 条数 | > 100 或最老 > 24 h |

所有安全/受理失败仍写 `collab.inbound_exception`（S7），指标由其派生。

## 6. 阶段依赖

```
S8-P0（回执消费 + hold + 终态）── 可基于 S7 独立开工
S9（信任层）────────────────── 独立开工
S8-P1（functional ack）──────── 依赖 S9 回执结构
S10-P0（身份别名 + 映射）── 仅依赖 S7/S9 的 partner 字段
S10-P1（批量对账）──────────── 依赖 S9 回执 + S8 终态
S11（路由/轻目录）──────────── 依赖 S9 伙伴字段；P1 目录表可延后
贯穿（演练/对账/指标）──────── S9 上线后启动
```

## 7. 验收标准

| ID | 可观测断言 |
|---|---|
| AC-31 | `action=hold` → 业务表零写入、`change_events` 零新增、hold 行 `status=holding`、受理结论 `in_progress/held` |
| AC-32 | 重放成功 → 业务行恰好 1 条、hold 行 `replayed`；重复重放不再写业务行 |
| AC-33 | 丢弃 → `discarded` 且无业务行；丢弃动作留审计 |
| AC-34 | TTL 到期 → `expired` + 恰好 1 条 `collab.inbound_exception(reason=hold_expired)`；不写业务表 |
| AC-35 | 旧版本报文 → 仍 `disputed/stale_version`，不进暂存、不自动重排 |
| AC-36 | 同版本不同 `payload_hash` → `disputed/replay_conflict`；任一字段差异不触发字段级合并 |
| AC-37 | `ack_mode=functional` → 发送方记 `in_progress`，不得出现 `accepted` |
| AC-38 | `external_ref` 重复绑定不同 uid → 409 `identity_alias_conflict`；同 uid 重复绑定幂等 |
| AC-39 | `external_ref` 大小写不同但归一化相同 → 视为冲突；展示保留原文 |
| AC-40 | 映射必填缺失 → `rejected/mapping_required_missing` 且带字段路径；码表命中失败 → `mapping_lookup_miss` |
| AC-41 | 对账接口只读，能分别列出 `extra/missing/mismatch/dangling` 计数与明细 |
| AC-42 | 目录/连接中伙伴为 `suspended/retired` → 出站 `skipped`、入站 403 |
| AC-43 | 路由清单命中 → 使用声明的连接；`mode=remote` 未命中 → `route_unresolved` 且不发 HTTP；仅 `local/auto` 回落；代码中无实例地址 |
| AC-44 | 转发三元组未配置 → `forwarding_denied`；配置后仍为单跳，业务报文不经中间实例 |
| AC-45 | 断链 30 分钟恢复 → 重复行 0、对账差异 0、演练报告字段齐全 |
| AC-46 | N 张请购合成 1 张 PO → `doc_flow_edges` 恰好 N 条 `collab.link.consolidate`，分摊数量之和 = PO 行数量；重复入站不增边；`doc_flow_consumed_view` 与对账结果不含 collab 边 |
| AC-47 | 合同变更 → 新 `purchase_contract` 行 + `source_doc_no`=原件 uid，**不写关系边**；原件在 `effective_at` 前保持生效；未来生效版本不被判 `stale_version` |
| AC-48 | WMS 拆单 → 1 张订单对应 N 张发货单、N 条 `split` 边且数量之和 = 订单量；接收方无行级部分受理 |
| AC-49 | `collab_identity_alias` 中 `external_ref` 与 `uid_alias` 共存互不干扰；同 `(alias_type, scope, alias_normalized)` 冲突 409 |
| AC-50 | 映射键不在 `MetaObject`/`field_sets` → 400 `mapping_field_unknown`；`exchangeable=false` 对象绑定 external_ref → 400；代码中无对象/字段白名单 |

## 8. 实施落点

| # | 文件 | 动作 |
|---|---|---|
| 1 | `meta/core/collab_policy.py` | `ACTIONS` 增 `hold`；`lines` 与 hold 的组合校验 |
| 2 | `meta/core/collab_hold.py` | 新建：暂存写入、重放、丢弃、过期扫描 |
| 3 | `meta/core/collab_receiver.py` | `action=hold` 分支；受理结论 `in_progress/held` |
| 4 | `meta/api/integration_module_api.py` | holds 列表 / replay / discard / reconcile / directory 端点 |
| 5 | `meta/migrations/v345__inbound_hold.py` + `meta/schemas/collab_inbound_hold.yaml` | 新建 hold 表（YAML 先行）：`generic_api_mode: disabled`、菜单 `integration-collab-holds`（运行面只读 + 行内重放/丢弃） |
| 6 | `meta/migrations/v346__identity_alias.py` + `meta/schemas/collab_identity_alias.yaml` | 新建身份别名表 + 两个唯一索引（external_ref / uid_alias 共用） |
| 6b | `meta/migrations/v347__collab_links.py` | `purchase_contract.source_doc_no`；**不注册** `collab.link.*` 规则 |
| 6c | `meta/core/doc_flow_schema.py` | 消耗视图加 `edge_kind <> 'collab'`，重生成快照 |
| 7 | `meta/schemas/integration_connection.yaml` | 加 `mapping_profile`（json）；`partner_profile` 文档化 `legal_id` |
| 8 | `meta/core/collab_mapping.py` | 新建：声明式映射校验（键取自 MetaObject/field_sets）与应用 |
| 8b | `meta/core/collab_identity.py` / `collab_links.py` | 别名类型闭集；数量型关系边写入助手（`qty>0`、`pool='collab'`，不走 `attach_edge`） |
| 9 | `meta/core/collab_directory.py` | 新建：路由清单解析 + 轻目录快照（P1 落表） |
| 10 | `meta/core/doc_flow_reconcile.py` + `meta/tools/collab_reconcile.py` | 扩展 `partner` 域（双边比对）；工具只做导入与导出，不重写对账逻辑 |
| 11 | 测试 | `test_collab_hold.py`、`test_collab_identity.py`、`test_collab_links.py`、`test_collab_mapping.py`、`test_collab_routing.py` |

> 编号按波次分配（W1 v345、W2 v346/v347、W3 v348/v349、W5 v350 可选）；v344 已被 `quality_inspection_seed` 占用。每波开工前复核最大号，S9 spec §15 的占位号在 W2 同步修订。

## 9. 风险与对策

| 风险 | 对策 |
|---|---|
| hold 变成「永不处理」的垃圾站 | TTL 7 天 + 过期事件 + backlog 告警 |
| 用户期待「自动合并」 | 文档与 UI 明示：整单裁决，差异进争议队列 |
| external_ref 大小写/空白导致重复绑定 | `alias_normalized` 唯一 + 原文展示 |
| `doc_flow_edges` 被视图/对账当成消耗 | `pool='collab'` + `edge_kind='collab'`；**先改**消耗视图与对账各域排除该值，再写边 |
| 把纯结构关系塞进边表 | 合同变更/工单转派不写边；只有数量型关系才用 `doc_flow_edges` |
| 别名表退化为万能表 | `alias_type` 闭集；只存「别名 → uid」，禁止塞业务字段 |
| 映射变成第二套 DSL | 只允许声明式映射；键必须来自元数据；表达式需求走 P2 评审 |
| 路由清单与连接配置双份真相 | 路由只引用 `connection_code`，不复制 endpoint |
| 轻目录演化成报文 hub | 目录字段白名单；代码评审禁止 payload 入目录 |
| 对账只做单边 | 必须能导入对端台账再比对，否则标记 `one_sided` |

## 10. 明确不做

- 不做自动乱序重排、不做字段级合并。
- 不做报文 hub / 存储转发；轻目录不存业务数据。
- 不做表达式/脚本映射；不做供应商发现。
- 不做多跳业务转发（维持 S6 单跳）。
- 不改变 `uid` / `exchangeable` / `inbound_policy` 既有语义。

## 11. 待决问题

| 问题 | 建议 |
|---|---|
| hold TTL 默认值 | 7 天，可按连接覆盖；与业务幂等窗口一致 |
| 对账由谁发起 | 双方各自日跑 + 差异交换；P0 只做本地侧 |
| 轻目录放配置文件还是表 | P0 配置 + 快照导出；P1 需要运行时发现再落表 |
| 路由清单归属 | 部署配置，不进业务库；与拓扑清单同源 |
| 批量对账是否落表 | 不落；导出文件 + 只读接口 |
| 单据关系是否复用 `doc_flow_edges` | **数量型是**（§3.4）；结构型走 `source_doc_no`，不写边、不建表 |
| 合同变更是否新建 BO | 不建；复用 `purchase_contracts` + `source_doc_no`（无 amend 边） |

## 12. 实施任务分解（WBS）

### 12.0 波次与关键路径

| 波次 | 内容 | 迁移号 | 依赖 | 可并行 |
|---|---|---|---|---|
| W0 | 准备与基线 | — | — | — |
| W1 | S8-P0：hold + 回执消费 | v345 | W0 | 与 W2 并行 |
| W2 | S9-P0：伙伴字段 + 签名 + 回执 | v346 / v347 | W0 | 与 W1 并行 |
| W3 | S10-P0：身份别名 + 映射 + 关系边 | v348 / v349 | W2（partner 字段） | 否 |
| W4 | S8-P1 + S10-P1：functional ack + 对账 | — | W1、W2 | 内部可并行 |
| W5 | S11：路由 + 轻目录 | v350（可选） | W2、W3 | 否 |
| W6 | 贯穿：演练 / 指标 / 日对账 | — | W3 | 三项可并行 |

**关键路径**：W0 → W2 → W3 → W6。W1 与 W2 互不阻塞；W4 等 W1/W2 双双完成。

**进度**：W0、W1 已于 2026-11-22 完成（W1 含 UI 运行面：菜单 `integration-collab-holds` + 列表 + 行内重放/丢弃，
列表端点收紧为管理员；实现细节与验证见
[spec-w1-inbound-hold-2026-11-22.md](./spec-w1-inbound-hold-2026-11-22.md) 与
[tasks-w1-inbound-hold-2026-11-22.md](./tasks-w1-inbound-hold-2026-11-22.md)）。

**并行冲突提示**：W1 与 W2 都会改 `collab_receiver.py` 与 `integration_module_api.py`；可并行开发，但合并必须串行（先 W1 后 W2），避免同一函数反复冲突。

**全局完成定义（每个任务都适用）**
1. `python d:\filework\test.py --file <对应测试>` 全绿，且回归文件不退化；
2. `sync_schema` 校验无漂移，迁移重复执行无副作用；
3. 代码中不出现硬编码的对象清单 / 字段清单 / 实例地址；
4. 不新增与既有事实表重复的表或列；
5. 对应 AC 已写入测试并在 PR 描述中逐条勾选。

### 12.1 W0 准备（T0）

| ID | 任务 | 文件 / 命令 | 完成判定 |
|---|---|---|---|
| T0-1 | 复核最大迁移号，同步 S9 §15 占位号 | `meta/migrations/`、S9 spec | 编号无冲突，记录 max |
| T0-2 | 跑基线：4 个 collab 测试 + schema 校验 | `test.py --file ...` | 记录基线结果，无新增失败 |
| T0-3 | 文档冻结：roadmap v1.2 + 研究文档 | 本文、研究文档 | 两文件提交 |

### 12.2 W1 S8-P0（T1）

| ID | 任务 | 文件 | 依赖 | 完成判定 |
|---|---|---|---|---|
| T1-1 | hold 表 YAML + 迁移 v345 + 生成校验 | `meta/schemas/collab_inbound_hold.yaml`、`v345__inbound_hold.py` | T0 | `sync_schema` 一致，迁移幂等 |
| T1-2 | 策略闭集扩 `hold` | `meta/core/collab_policy.py` | T1-1 | 合法值通过、非法 400；单测绿 |
| T1-3 | 暂存/重放/丢弃/过期扫描 | `meta/core/collab_hold.py` | T1-1 | 四状态迁移正确；重复重放幂等 |
| T1-4 | receiver 接 hold 分支 | `meta/core/collab_receiver.py` | T1-3 | 不写业务表/事件；结论 `in_progress/held` |
| T1-5 | 过期异常事件 | `collab_hold.py`、`collab_receiver.py` | T1-3 | 1 条事件 + 7 天去重 |
| T1-6 | 三个 API 端点 | `meta/api/integration_module_api.py` | T1-4 | 列表分页、replay/discard 权限正确 |
| T1-7 | 过期扫描接入调度器 | `meta/core/maintenance_scheduler.py` | T1-3 | 每日任务注册，可手动触发 |
| T1-8 | 测试 | `meta/tests/test_collab_hold.py` | T1-4~7 | AC-31～AC-34 全绿 |
| T1-9 | 回写实施状态 | S7 spec、本文 §7 | T1-8 | 状态与测试数一致 |

### 12.3 W2 S9-P0（T2）

| ID | 任务 | 文件 | 依赖 | 完成判定 |
|---|---|---|---|---|
| T2-0 | 依赖声明：`cryptography`（签名/验签） | `requirements.txt` | T0 | 干净环境可安装；版本锁定 |
| T2-1 | 伙伴字段迁移 v346 | `integration_connection.yaml`、`v346__connection_b2b_partner.py` | T0、T2-0 | 8 字段落库；缺省 null 不影响存量 |
| T2-2 | 证据列迁移 v347 | `notification_delivery.yaml`、`v347__delivery_b2b_evidence.py` | T2-1 | 4 列 + 部分唯一索引 |
| T2-3 | 签名/验签内核 | `meta/core/collab_security.py` | T2-1 | 固定向量通过；算法白名单生效 |
| T2-4 | 出站传输 | `meta/core/b2b_transport.py` | T2-3 | 头/待签串/超时/幂等符合 §5 |
| T2-5 | 入站验签 | `meta/core/b2b_transport.py` | T2-3 | 失败 401/403；重放窗口生效 |
| T2-6 | 回执生成/解析/落证据 | `meta/core/collab_receipt.py` | T2-3 | 签名回执可验；证据行 `direction=inbound` |
| T2-7 | 伙伴/密钥 API | `meta/api/integration_module_api.py` | T2-1、T2-6 | 激活/挂起/轮换可用 |
| T2-8 | 测试 | `test_collab_security.py`、`test_b2b_transport.py`、`test_collab_receipt.py` | T2-4~7 | AC-21～AC-27 全绿 |
| T2-9 | 回写实施状态 | S9 spec §16 | T2-8 | 与测试数一致 |

### 12.4 W3 S10-P0（T3）

| ID | 任务 | 文件 | 依赖 | 完成判定 |
|---|---|---|---|---|
| T3-1 | 别名表 YAML + v348 | `collab_identity_alias.yaml`、`v348__identity_alias.py` | T0 | 两个唯一约束生效 |
| T3-2 | 别名绑定/解析/退役 | `meta/core/collab_identity.py` | T3-1 | 冲突 409；同 uid 幂等；非 exchangeable 拒绝 |
| T3-3 | 视图/对账排除 collab + 边写入助手 + v349 | `doc_flow_schema.py`、`doc_flow_reconcile.py`、`collab_links.py`、`v349__collab_links.py` | T2-1 | 先排除后写边；`qty>0`、`pool='collab'`；不注册规则 |
| T3-4 | 合同变更链路 | `purchase_contract.yaml` + 生成 | T3-3 | `source_doc_no` 落库；不写边；`effective_at` 不参与版本比较 |
| T3-5 | 映射配置与校验 | `integration_connection.yaml`、`collab_mapping.py` | T3-2 | 未知字段 400；不做第二份清单 |
| T3-6 | 映射执行 | `collab_mapping.py` | T3-5 | defaults/lookups/unknown/required 行为正确 |
| T3-7 | receiver 接入顺序 | `collab_receiver.py` | T3-6 | 验签/证据 → policy → mapping → upsert；错误码正确 |
| T3-8 | 别名查询 + 对账端点 | `integration_module_api.py` | T3-2、T3-3 | 只读、分页；视图与对账不含 collab 边 |
| T3-9 | 测试 | `test_collab_identity.py`、`test_collab_links.py`、`test_collab_mapping.py` | T3-2~8 | AC-38～41、AC-46～50 全绿 |

### 12.5 W4 回执与对账（T4）

| ID | 任务 | 文件 | 依赖 | 完成判定 |
|---|---|---|---|---|
| T4-1 | `ack_mode=functional` | `collab_security.py`、`collab_receipt.py` | T2-6 | 发送方只记 `in_progress`（AC-37） |
| T4-2 | 对账 `partner` 域 | `meta/core/doc_flow_reconcile.py` | T3-3 | 四类差异可列出（AC-41） |
| T4-3 | 对端台账导入 + 单边标记 | `meta/tools/collab_reconcile.py` | T4-2 | 缺对端数据标 `one_sided` |
| T4-4 | 测试 | `test_collab_reconcile.py` | T4-3 | AC-41、AC-46 绿 |

### 12.6 W5 S11（T5）

| ID | 任务 | 文件 | 依赖 | 完成判定 |
|---|---|---|---|---|
| T5-1 | 路由清单加载与校验 | `meta/core/collab_directory.py`、部署配置 | T2-1 | `mode=remote` 未命中 → `route_unresolved`，不发 HTTP |
| T5-2 | 轻目录快照导出/导入 | `collab_directory.py` | T5-1 | P0 零新表；可整体关闭 |
| T5-3 | 转发三元组开关 | `collab_directory.py` | T5-1 | 未配置 `forwarding_denied`；仍单跳 |
| T5-4 | 测试 | `test_collab_routing.py` | T5-1~3 | AC-42～44 绿 |
| T5-5 | （可选）目录表 v350 | `v350__directory_entry.py` | T5-3 | 仅运行时发现需要时才做 |

### 12.7 W6 贯穿（T6）

| ID | 任务 | 文件 | 依赖 | 完成判定 |
|---|---|---|---|---|
| T6-1 | 断链演练 runbook + 可重复脚本 | `meta/tools/`、运维文档 | T3 | 30 分钟演练重复行 0（AC-45） |
| T6-2 | 四项指标埋点与告警 | 观测模块 | T3 | 超阈值告警可触发 |
| T6-3 | 日对账定时任务 | `maintenance_scheduler.py` | T4-2 | 差异 > 0 必告警 |
| T6-4 | 全量回归与文档收口 | — | T1~T6 | 全测试绿、无 schema 漂移 |
