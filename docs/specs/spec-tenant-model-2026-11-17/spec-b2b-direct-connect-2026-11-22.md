# Specification：跨租户 B2B 双方直连（S9）

> 版本 v1.0（2026-11-22）。本文件把「跨租户 = 双方直连」的行业研究结论细化为可实施、可验收的规范。
> 上位设计：[cross-instance-process-design-2026-11-21.md](./cross-instance-process-design-2026-11-21.md) §1/§4/§5。
> 前置实现：[spec-cross-instance-collaboration-2026-11-21.md](./spec-cross-instance-collaboration-2026-11-21.md) v1.4（S1–S7）。
> 本文承接原规范 §1「范围外」的两项：跨租户 B2B 的信任模型与签名、`B2bTransport` 的具体协议。
> 核心决策：**双方直连，不做数据 hub；允许轻目录（只存寻址与能力元数据）**。

## 0. 实现契约摘要

```
拓扑      ：伙伴 A ⇄ 伙伴 B，HTTPS 直连；无中心数据节点，无共享库
伙伴模型  ：复用 integration_connection（一行 = 一个对端 × 一种协议），不新建伙伴表
报文签名  ：auth=hmac 仅传输认证；ack_mode=signed 必须非对称签名（ed25519 / rsa-pss-sha256）
回执      ：signed receipt 含 message_id + digest + business_state + received_at + key_id + signature
证据      ：出站行存 request_signature；入站签名交换写 direction=inbound 证据行（仅 signed 模式）
幂等      ：传输 出站 (connection_id, message_id) / 入站 signed (connection_id, peer_message_id)；
            业务 (uid, doc_version, action) + payload_hash
版本      ：X-Collab-Protocol-Version（传输语义）+ X-Collab-Schema-Version（报文形态）+ capabilities
错误      ：协议/安全错误 4xx；业务 disputed/rejected 仍 200 + body.business_state，避免盲目重试
超时      ：回执超时 → disputed/ack_timeout，进争议队列；不自动回滚已发单据
新增列    ：integration_connection 8 个；notification_deliveries 4 个；不新建表
迁移      ：v346__connection_b2b_partner.py、v347__delivery_b2b_evidence.py（v344 已被 quality_inspection_seed 占用；v345 由 S8 hold 占用）
新模块    ：meta/core/collab_security.py、meta/core/b2b_transport.py、meta/core/collab_receipt.py
接口      ：POST /api/v2/integrations/collab/receipts（签名校验）、连接 activate/suspend、对账查询
测试      ：test_collab_security / test_b2b_direct_transport / test_collab_receipt /
            test_collab_partner_lifecycle（AC-21～AC-30）
不做      ：hub、中心目录、供应商发现、供应链金融、完整 EDI 标准库、法律级存证认证
```

## 1. 范围

| 在范围内 | 不在范围内 |
|---|---|
| 直连伙伴的注册、激活、暂停、退役 | 中心化 hub / 数据中转 |
| 报文签名、验签、时间戳、防重放 | 供应商发现、网络效应、供应链金融 |
| 签名回执（同步 / 异步）与不可否认证据 | 法律意义上的 CA 存证认证 |
| 传输回执与业务受理分离 | 完整 AS2/AS4/EDI 标准实现（仅预留适配器接口） |
| 协议版本、报文版本、能力协商 | 字段级映射 DSL（P2 再做） |
| 密钥标识、轮换、吊销、到期告警 | 跨租户权限体系改造 |
| 日结对账与争议队列 | 多跳业务转发（沿用 S6 单跳） |

**直连的定义**：报文不经过任何第三方数据节点；双方各自持有对端地址、公钥/密钥与能力清单。轻目录只允许存“谁、在哪里、支持什么”，不得存业务报文。

## 2. 术语

| 术语 | 定义 |
|---|---|
| **伙伴（partner）** | 一个外部参与方（法人或同平台实例）；用 `partner_code` 标识，不复用 `tenant_id` |
| **协议绑定** | 一个伙伴的一种接入方式；本文用一行 `integration_connection` 表示 |
| **请求签名** | 发送方对规范化请求串的签名；用于认证与完整性 |
| **签名回执** | 接收方对“已收到并已判定”的签名确认；用于不可否认（NRR） |
| **digest** | 请求体的 sha256；回执必须原样带回，双方比对 |
| **ack_mode** | `none / transport / business / signed`，声明需要哪一级回执 |
| **协议版本** | 传输语义版本（头、签名、回执格式），非报文业务版本 |
| **报文版本** | `schema_version`，对象字段形态的版本 |
| **证据行** | 记录一次签名交换的不可变投递行（`direction=inbound/outbound`） |
| **重放窗口** | 允许的时间戳偏移；超出即拒绝 |

## 3. 需求

### 3.1 功能需求

| ID | 需求 | 优先级 |
|---|---|---|
| FR-1 | 直连伙伴可注册、测试、激活、暂停、退役；状态驱动收发 | P0 |
| FR-2 | 出站请求必须携带伙伴标识、消息 ID、时间戳、密钥 ID、协议版本 | P0 |
| FR-3 | 入站必须验签、校验时间戳与消息 ID，失败不写业务表 | P0 |
| FR-4 | `ack_mode=signed` 时必须使用非对称签名，并返回可验签的回执 | P0 |
| FR-5 | 回执必须带 `message_id + digest + business_state + received_at` | P0 |
| FR-6 | 传输回执与业务受理结论分离，不得以 HTTP 200 代替业务受理 | P0 |
| FR-7 | 同 `message_id` 同 `digest` 重放返回首次结论；不同 `digest` → 409 | P0 |
| FR-8 | 协议/报文版本不兼容 → 明确拒绝，不静默丢字段 | P0 |
| FR-9 | 签名交换必须留下可审计证据行；签名与摘要不可被后续更新覆盖 | P0 |
| FR-10 | 密钥可轮换：轮换期允许双 `key_id` 并存，退役后旧密钥拒绝 | P1 |
| FR-11 | 日结对账：列出“已发出但未收到业务回执”的单据并告警 | P1 |
| FR-12 | 直连模式不得依赖任何中心数据服务；停用中心目录不影响收发 | P0 |

### 3.2 非功能需求

| ID | 要求 |
|---|---|
| NFR-1 | 签名/验签开销 < 5 ms/条（不含网络），不引入额外 DB 往返 |
| NFR-2 | 密钥不落业务表；只存 `env:` / `vault:` 引用 |
| NFR-3 | 时钟偏移容忍默认 300 s，可按连接覆盖 |
| NFR-4 | 签名证据保留默认 10 年，清理任务不得早于保留期删除 `signed=1` 行 |
| NFR-5 | 所有安全失败必须落 `collab.inbound_exception`，可被通知规则命中 |

## 4. 数据模型

### 4.1 `integration_connection` 扩展（YAML 先行）

| 字段 | 类型 | 默认 | 语义 |
|---|---|---|---|
| `partner_code` | string(64) | null | 外部参与方标识；同平台实例时 = `peer_instance_code`，异构系统时为企业代码 |
| `partner_profile` | json | null | 法务主体（名称、税号、国家、联系人）；只展示，不参与路由 |
| `protocol` | string(20) | null | `collab_json` / `as2` / `as4` / `sftp`；**null = 沿用 `channel_type` 既有行为**，仅 `channel_type=b2b` 时必填 |
| `protocol_version` | string(20) | `1` | 传输语义版本；主版本不兼容必须拒绝 |
| `capabilities` | json | null | `[{object_type, schema_versions, actions}]`；空 = 沿用 `exchange_scope` |
| `security_profile` | json | null | 见 §4.3；空 = 现有 HMAC/明文行为 |
| `ack_mode` | string(20) | `business` | `none / transport / business / signed` |
| `partner_status` | string(20) | `active` | `draft / active / suspended / retired` |

**与既有列的分工**（避免两套语义）：

- `channel_type` 是渠道归类（`webhook/rest/file/b2b`），已有；本文**不新增枚举值**；
- `protocol` 只声明 B2B 承载协议，`null` 时不介入，webhook / rest 连接行为完全不受影响；
- `auth_type` 保留向后兼容；`channel_type=b2b` 时 `auth_type` 必须与 `security_profile.auth` 一致，否则保存返回 400（单一事实）。

**兼容性**：`protocol=null` + `ack_mode=business` + `partner_status=active` ⇒ 与 S5–S7 行为逐字等价。存量连接不写这些列即为该状态。

**唯一性**：`(partner_code, protocol, protocol_version)` 建部分唯一索引，条件 `partner_code IS NOT NULL AND partner_status <> 'retired'`。表按租户分库（`tenancy: tenant`），索引不重复带 `tenant_id`；存量连接 `partner_code` 为空，不参与约束。

### 4.2 `notification_deliveries` 扩展（证据承载）

继续遵守“不新建回执表”；在既有列（`message_id / payload_hash / business_state / receipt_type / receipt_payload / signed / received_at / direction`）之上只加 4 列：

| 列 | 类型 | 语义 |
|---|---|---|
| `key_id` | string(64) | 本次交换使用的密钥标识；轮换与审计用 |
| `request_signature` | text | 请求签名原文（base64）；入站证据行存对端签名 |
| `peer_message_id` | string(128) | 入站证据行保存对端 `message_id`（出站为空） |
| `ack_deadline_at` | datetime | 回执截止时刻；超过即 `disputed/ack_timeout` |

**索引**

- `ux_delivery_peer_message`：`(connection_id, peer_message_id)`，部分唯一，条件 `peer_message_id IS NOT NULL`。
- 现有 `uq_delivery_message (message_id)`（部分唯一，条件 `message_id IS NOT NULL`）**不变**。
- 两个命名空间刻意分开：出站用自己的 `message_id`，入站证据把对端 ID 写 `peer_message_id`，避免收发同 ID 时互相顶掉；入站幂等查 `ux_delivery_peer_message`。

**证据行的边界修订**：S5 规定“入站不写投递表”。本文只对 **`ack_mode=signed` 的签名交换** 例外：写 1 条 `direction=inbound`、`target_type=system`、`source_type=message` 的证据行，承载对端请求签名与本方回执。普通入站仍不写投递表。

### 4.3 `security_profile` 结构

```json
{
  "auth": "hmac | mtls | jws",
  "signing_alg": "hmac-sha256 | ed25519 | rsa-pss-sha256",
  "key_id": "hq-2026-01",
  "secret_ref": "env:COLLAB_HQ_HMAC",
  "cert_ref": "vault:partners/hq/public.pem",
  "timestamp_tolerance_s": 300,
  "require_signed_receipt": true,
  "ack_timeout_s": 900,
  "max_payload_bytes": 8388608
}
```

约束：

- `ack_mode=signed` → `signing_alg` 必须是 `ed25519` 或 `rsa-pss-sha256`，且必须有 `cert_ref`；**禁止 HMAC**（共享密钥无法防止对方否认）。
- `auth=hmac` → 必须有 `secret_ref`，最多支持 `ack_mode=business`。
- `auth` 取值须落在既有 `auth_type` 枚举内（`none/api_key/basic/bearer/oauth2_cc/hmac`）；`mtls`/`jws` 属 P1，届时同步扩展 `auth_type` 枚举，不先行落库非法值。
- 私钥永远不落库；只允许 `env:` / `vault:` 引用。
- 缺省值集中于 `meta/core/collab_security.py::DEFAULTS`，不在 YAML 与代码各写一份。

## 5. 协议契约

### 5.1 请求头

| 头 | 必填 | 说明 |
|---|---|---|
| `X-Collab-Partner` | 是 | 发送方 `partner_code` |
| `X-Collab-Message-Id` | 是 | 传输级唯一，ULID；重试复用 |
| `X-Collab-Timestamp` | 是 | Unix 秒；参与签名 |
| `X-Collab-Key-Id` | 是 | 签名密钥标识 |
| `X-Collab-Protocol-Version` | 是 | 主版本号，如 `1` |
| `X-Collab-Schema-Version` | 是 | 报文形态版本，如 `1` |
| `X-Collab-Signature` | 是 | 签名的 base64 |
| `Content-Type` | 是 | `application/json; charset=utf-8` |

### 5.2 待签串（canonical string）

```
<METHOD>\n
<PATH>\n
<X-Collab-Timestamp>\n
<X-Collab-Message-Id>\n
<sha256(raw_body) hex>
```

- 先算 raw body 的 sha256，再拼串签名；禁止先解析 JSON 再序列化（会因键序/空白导致验签失败）。
- `PATH` 不含 query；query 参与 body 或另行列入，MVP 不使用 query 传业务参数。
- 签名算法由 `signing_alg` 决定；`key_id` 只用于选键，不参与签名。

### 5.3 回执结构（同步 body / 异步 POST）

```json
{
  "message_id": "01J...",
  "digest": "sha256 hex",
  "business_state": "accepted | disputed | rejected | in_progress",
  "reason": "ok | exists | stale_version | policy_reject | ...",
  "received_at": "2026-11-22T10:00:00+08:00",
  "key_id": "hq-2026-01",
  "signature": "base64"
}
```

回执签名串：

```
RECEIPT\n<message_id>\n<digest>\n<business_state>\n<received_at>
```

校验规则：`message_id`、`digest` 必须与本端出站记录一致；签名用对端公钥验证；任一不符 → `ack_invalid`，业务结论不得置为 `accepted`。

### 5.4 回执模式与超时

| ack_mode | 传输成功 | 业务结论来源 | 超时处理 |
|---|---|---|---|
| `none` | 记 `delivered` | 不等待，`business_state=none` | 无 |
| `transport` | 记 `delivered` | 不等待 | 无 |
| `business` | 记 `delivered` | 同步响应 body | 超时 → `disputed/ack_timeout` |
| `signed` | 记 `delivered` | 签名回执（同步或异步） | 超时 → `disputed/ack_timeout` |

- 同步回执默认超时 900 s；异步回执以 `ack_deadline_at` 为准。
- 异步回执入口：`POST /api/v2/integrations/collab/receipts`，同样验签与防重放。
- 回执到达后只更新 `business_state / receipt_type / receipt_payload / signed / received_at`，不覆盖 `status`。

### 5.5 错误码与 HTTP 映射

| 场景 | HTTP | body.code | 是否重试 |
|---|---|---|---|
| 未知伙伴 | 401 | `partner_unknown` | 否 |
| 伙伴暂停/退役 | 403 | `partner_suspended` | 否 |
| 签名缺失/错误 | 401 | `signature_invalid` | 否 |
| 时间戳超窗 | 401 | `timestamp_stale` | 否（时钟需校准） |
| 同 ID 不同摘要 | 409 | `replay_conflict` | 否 |
| 协议版本不支持 | 400 | `version_unsupported` | 否 |
| 报文结构非法 | 400 | `schema_invalid` | 否 |
| 报文过大 | 413 | `payload_too_large` | 否 |
| 业务拒绝/争议 | 200 | 见 `business_state` | 否（由业务处理） |
| 服务端临时故障 | 503 | `temporarily_unavailable` | 是（退避） |

**原则**：4xx 表示“这条报文本身有问题”，不重试；5xx 才重试。业务结论用 200 + body，避免对端把业务拒绝当成网络故障反复重投。

### 5.6 幂等与重放

- 传输层出站：`(connection_id, message_id)` 唯一；重试复用同一 ID，不产生第二条投递行。
- 传输层入站：仅 `ack_mode=signed` 写证据行，以 `(connection_id, peer_message_id)` 去重；同 ID 同 digest → 返回首次回执，不重复执行业务；同 ID 不同 digest → `replay_conflict`。
- 非 signed 入站：不写证据行，沿用 S5–S7 业务层幂等，不新建“已收消息表”。
- 业务层：沿用 S6 `(uid, doc_version, action) + payload_hash`，窗口 7 天；hash 不同 → `disputed`。
- 时间戳：偏移超过 `timestamp_tolerance_s` → `timestamp_stale`。

### 5.7 版本与能力

- `X-Collab-Protocol-Version` 主版本不等 → `version_unsupported`。
- `X-Collab-Schema-Version` 高于本端支持 → `version_unsupported`；低于本端支持 → 按兼容映射处理（P2 引入映射表）。
- `capabilities` 声明对象、报文版本、允许动作；入站对象不在能力清单 → `rejected/capability_denied`。
- 未知字段：MVP **忽略但不静默**——受理结论附 `unknown_fields` 列表（`signed` 模式随证据行 `receipt_payload` 持久化，其余模式随响应体返回并落日志）；主版本不同则直接拒绝，不做“尽力而为”。

## 6. 伙伴生命周期与密钥

### 6.1 状态机

```
draft ──(连接测试通过 + 密钥就绪)──> active
active ──(暂停)──> suspended ──(恢复)──> active
draft | active | suspended ──(退役)──> retired（终态，不可回到 active）
```

| 状态 | 出站 | 入站 |
|---|---|---|
| `draft` | 拒绝（`partner_inactive`） | 拒绝 403 |
| `active` | 允许 | 允许 |
| `suspended` | `skipped/partner_suspended` | 403 `partner_suspended` |
| `retired` | 拒绝 | 403 |

激活前置条件：端点可达 + 安全配置完整 + 连接测试通过（`POST .../test`）。测试只发一条无业务副作用的 `ping` 文档。

### 6.2 密钥管理

- 三类用途分离：传输认证（mTLS/API key）、报文签名（Ed25519/RSA）、可选加密（JWE/CMS）。
- `key_id` 进入请求头与证据行；轮换期允许 `active_key_id` + `previous_key_id` 并存，默认重叠 14 天。
- 旧密钥退役后，携带旧 `key_id` 的请求 → `signature_invalid`（原因细分 `key_retired`）。
- 证书/密钥到期前 30/7 天告警；吊销后立即拒绝，不做宽限。
- 私钥只在部署环境，DB 只存引用；日志禁止输出签名原文与 secret。

## 7. 行为契约

### 7.1 出站

1. 业务事务提交 → 写投递行（`direction=outbound`，`message_id`、`payload_hash`、`key_id`、`request_signature`、`ack_deadline_at`）。
2. 伙伴状态非 `active` → `skipped`，不发起 HTTP。
3. 发送 → 5xx 按退避重试（复用同一 `message_id`）；4xx → `dead`，不重试。
4. 传输成功 → `delivered`；按 `ack_mode` 等待回执。
5. 回执验签通过 → 写 `business_state / receipt_type=signed / signed=true / receipt_payload / received_at`。
6. 超时或验签失败 → `disputed`，写 `collab.inbound_exception`（`reason=ack_timeout|ack_invalid`）。

### 7.2 入站

1. 查伙伴（`X-Collab-Partner` + 连接）→ 状态检查。
2. 时间戳窗口 → 验签 → 去重（`signed` 模式查证据行；其余走业务幂等）。
3. 版本/能力校验 → 业务受理（S6/S7 的 policy、版本、行同步）。
4. `ack_mode=signed` → 写证据行 + 返回签名回执；否则按 S7 返回。
5. 任一安全失败 → 写 1 条 `collab.inbound_exception`，不写业务表。

### 7.3 补偿与争议

- 不做分布式事务；已发出的单据不自动回滚。
- `disputed/ack_timeout` 进入争议队列，人工裁决（重发 / 冲销 / 关闭）。
- 冲销动作本身必须幂等，并走正常单据状态机。

## 8. 配置

| 配置项 | 位置 | 默认 |
|---|---|---|
| `COLLAB_CLOCK_SKEW_SECONDS` | 环境变量 | 300 |
| `COLLAB_ACK_TIMEOUT_SECONDS` | 环境变量（可按连接覆盖） | 900 |
| `COLLAB_EVIDENCE_RETENTION_DAYS` | 环境变量 | 3650 |
| `COLLAB_MAX_PAYLOAD_BYTES` | 环境变量（可按连接覆盖） | 8388608 |
| `security_profile` | `integration_connection` 行 | 见 §4.3 |
| `capabilities` | `integration_connection` 行 | 空 = `exchange_scope` |

## 9. 验收标准

| ID | 可观测断言 |
|---|---|
| AC-21 | 新建伙伴默认 `draft`；未测试通过不能激活；`suspended` 出站 `skipped/partner_suspended`、入站 403 |
| AC-22 | 篡改 body 或签名 → 401 `signature_invalid`，业务表不变，恰好 1 条 `collab.inbound_exception` |
| AC-23 | 时间戳超窗 → 401 `timestamp_stale`；同 `message_id` 同 digest 重放 → 返回首次回执且不新增业务行；不同 digest → 409 `replay_conflict` |
| AC-24 | `ack_mode=signed` 的出站行必须有 `request_signature`；回执 digest 不符或验签失败 → `disputed/ack_invalid`，不得 `accepted` |
| AC-25 | 协议主版本不支持 → 400 `version_unsupported`；未知字段出现在 `unknown_fields` 中且不影响已知字段落库（`signed` 模式持久化到证据行 `receipt_payload`） |
| AC-26 | 每次签名交换：发送方恰好 1 条出站行，接收方恰好 1 条入站证据行；两行的 `key_id`、`request_signature`、`received_at` 均非空 |
| AC-27 | 轮换期双 `key_id` 均可用；旧密钥退役后携带旧 ID 的请求被拒且错误原因可区分 |
| AC-28 | 断链 30 分钟后恢复：重试复用同一 `message_id`，业务表无重复行，对账无“多发”（演练 runbook 见 [roadmap §5.1](./spec-cross-instance-roadmap-2026-11-22.md#51-断链演练-runbook)） |
| AC-29 | 日结对账能列出超过 `ack_deadline_at` 仍未回执的单据，并写 `disputed/ack_timeout` + 异常事件 |
| AC-30 | 关闭中心目录/不部署任何第三方服务，两端仍能完成收发（直连独立性） |

## 10. 分阶段交付

| 阶段 | 内容 | 是否改变存量行为 |
|---|---|---|
| S9-P0 | 伙伴字段 + HMAC/Ed25519 签名 + 时间戳 + 幂等 + 签名回执 + 证据行 + 错误码 + 连接测试 | 否（存量连接默认 `collab_json/business/active`） |
| S9-P1 | mTLS + 密钥轮换 + 异步回执 + 日结对账（四类差异见 [roadmap §3.3](./spec-cross-instance-roadmap-2026-11-22.md#33-批量对账只读)） + 证书告警 | 否（仅新伙伴启用） |
| S9-P2 | AS2/AS4 适配器 + 小伙伴门户；`external_ref` 映射与字段映射移入 [S10](./spec-cross-instance-roadmap-2026-11-22.md#3-s10异构连接器框架) | 否（按伙伴启用） |

## 11. 风险与对策

| 风险 | 对策 |
|---|---|
| 共享密钥冒充“不可否认” | `ack_mode=signed` 强制非对称签名，保存密文证据 |
| 时钟漂移导致大面积 401 | 默认 300 s 容忍 + 对端时钟告警；不要用“自动放宽”掩盖问题 |
| 回执丢失导致长期 `none` | `ack_deadline_at` + 日结对账 + 人工争议队列 |
| 轮换期一把密钥下线过快 | 双 `key_id` 重叠 14 天 + 退役前拨测 |
| 直连伙伴增多后退化成 N 套脚本 | 复用连接服务 + 统一协议适配器 + 统一证据/对账 |
| 证据行膨胀 | 按证据保留期归档；证据行与业务行分离，不参与业务查询 |
| 对端重放/重试风暴 | `message_id` 去重 + 409 冲突 + 退避与限流 |

## 12. 行业依据（摘要）

| 参照 | 采纳点 |
|---|---|
| AS2 (RFC 4130) | signed MDN + MIC 摘要校验 = 不可否认接收；`Message-ID` 去重 |
| Peppol / AS4 | 数据直连、目录只存寻址与能力；AS4 签名 Receipt |
| EBICS 3.0 | 认证/加密/签名三密钥分离；H004/H005 版本协商；密钥轮换 |
| Stripe / GitHub / Slack | HMAC-SHA256 + 时间戳纳入签名 + 重放窗口 + 事件 ID 去重 |
| Oracle B2B / IBM Sterling | 伙伴档案、证书库、协议适配、异常队列是规模化直连的必备运维层 |

## 13. 明确不做

- 不做报文 hub / 中心数据节点 / 共享数据库；轻目录（仅寻址 / 能力 / 证书元数据）可做，且必须可整体关闭（[roadmap §4](./spec-cross-instance-roadmap-2026-11-22.md#4-s11路由与轻目录)）。
- 不做供应商发现、网络效应、供应链金融。
- 不做完整 AS2/AS4/EDI 标准库；只在 P2 做适配器。
- 不做法律级 CA 存证；只做企业级不可否认证据。
- 不放开业务多跳；沿用 S6 单跳约束。
- 不把 `tenant_id` 当伙伴标识。

## 14. 待决问题（含建议）

| 问题 | 建议 |
|---|---|
| 伙伴是否独立成表？ | MVP 复用 `integration_connection`（一行 = 对端 × 协议）；同一伙伴多协议时再拆 `collab_partner`（P2） |
| 默认签名算法？ | 同平台/内网用 HMAC；跨租户 B2B 默认 Ed25519，RSA 仅对端要求时启用 |
| 回执同步还是异步？ | 默认同步（900 s）；批量/大报文用异步 + `ack_deadline_at` |
| 证据保留年限？ | 默认 10 年；法务有更高要求时按连接覆盖 |
| 未知字段策略？ | 同主版本忽略并审计；主版本不同拒绝，不做静默兼容 |

## 15. 实施落点

| # | 文件 | 动作 |
|---|---|---|
| 1 | `meta/schemas/integration_connection.yaml` | 加 §4.1 八字段 + 伙伴唯一索引 + 表单分组「直连伙伴」 |
| 2 | `meta/schemas/notification_delivery.yaml` | 加 §4.2 四字段 + `peer_message_id` 部分唯一索引 |
| 3 | `meta/migrations/v346__connection_b2b_partner.py` | 加列（可空）+ 索引 |
| 4 | `meta/migrations/v347__delivery_b2b_evidence.py` | 加列（可空）+ 索引 |
| 5 | `meta/core/collab_security.py` | DEFAULTS、canonical string、sign/verify、key_id 选择、时间窗口 |
| 6 | `meta/core/b2b_transport.py` | 直连 HTTP 实现 `InstanceExchangePort`；同步/异步回执 |
| 7 | `meta/core/collab_receipt.py` | 回执验签、状态写回、超时判定、证据行写入 |
| 8 | `meta/services/integration_connection_service.py` | 伙伴字段校验（signed 必须非对称、激活前置条件） |
| 9 | `meta/api/integration_module_api.py` | 回执入口、activate/suspend、对账查询 |
| 10 | `meta/tools/collab_reconcile.py` | 日结对账：未回执 → `ack_timeout` + 异常事件 |
| 11 | 测试 | `test_collab_security.py`、`test_b2b_direct_transport.py`、`test_collab_receipt.py`、`test_collab_partner_lifecycle.py` |

## 16. 测试清单

| 文件 | 覆盖 |
|---|---|
| `test_collab_security.py` | canonical 串、HMAC/Ed25519 签验、时间窗口、key_id 选择、轮换双密钥 |
| `test_b2b_direct_transport.py` | 同步/异步回执、4xx 不重试、5xx 重试复用 message_id、超大报文 |
| `test_collab_receipt.py` | 回执验签、digest 不符、超时 → `ack_timeout`、证据行字段完整性 |
| `test_collab_partner_lifecycle.py` | draft→active 前置条件、suspended 收发行为、retired、对账查询 |
| `meta/tests/api/` 增量 | 回执入口验签、activate/suspend、错误码与 HTTP 映射 |
