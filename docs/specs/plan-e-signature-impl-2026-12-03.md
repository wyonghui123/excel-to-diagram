# 电子签署实现计划（P0）

> 依据：[spec-platform-e-signature-2026-12-03.md](./spec-platform-e-signature-2026-12-03.md) v1.1
> 同构参照：`e188ac01`（文档抽取 profile + targets + 表名元数据解析）
> 测试唯一入口：`python d:\filework\test.py --file <path>`（L1，禁 pytest）
> 状态：P0 已交付（`3bce9d98`）；P1 进行中（profile + targets 骨架 + 外部签署页 token + 签署件回写 + 证据包与离线校验 + 草稿编辑 / 外部托管导入 / 兜底轮询与催办已落地）

---

## 0. P0 目标

打通「事件溯源骨架」：7 张表可生成、provider 适配器可注册、回调可幂等落事件、状态可重建。
不追求业务闭环（发起真实厂商、证据包、签署页均为 P1）。

| 能力 | P0 是否包含 | 判定 |
|---|---|---|
| 7 个对象 YAML + DDL | 是 | `sync_schema --generate` 无 diff |
| 常量枚举与 YAML parity | 是 | parity 测试通过 |
| provider 注册表 + 首个 adapter 桩 | 是 | `capabilities()` 可校验、external 抛 `NotSupported` |
| 事件落库（哈希链 + 幂等） | 是 | 重复回调事件数不变 |
| 状态重建 `rebuild_status` | 是 | 删状态后可恢复 |
| profile / 证据包 / 签署页 / BO 回写 | 否（P1） | — |

---

## 1. 里程碑

### M0 数据模型（7 表 + 迁移）

文件：
- `meta/schemas/signature_provider.yaml`
- `meta/schemas/signature_request.yaml`
- `meta/schemas/signature_participant.yaml`
- `meta/schemas/signature_task.yaml`
- `meta/schemas/signature_document.yaml`
- `meta/schemas/signature_event.yaml`
- `meta/schemas/signature_evidence_bundle.yaml`
- `meta/migrations/v437__e_signature.py`（DDL 与 generated_schema.sql 逐字一致）

口径：
- 全部 `tenancy: tenant`；`skip_generic_api: true`；`aspects: [audit_aspect]`。
- 表名以 YAML `table_name` 为唯一真源；业务代码走 `MetadataResolver.table_name`。
- `signature_events` append-only：不提供 update/delete 路由；服务层只 `insert`。
- 不加菜单、不加权限矩阵行（权限随 BO，§4.7）。

验收：
```
python -m meta.tools.sync_schema --generate
python -m meta.tools.sync_schema --check --against snapshot
```

### M1 常量与枚举

文件：`meta/services/signature/constants.py`

内容：
- 请求状态 `REQUEST_STATUSES`、任务状态 `TASK_STATUSES`
- 参与方角色 / 类型、任务动作
- 认证等级 `AUTH_LEVELS`（含排序权重）
- 事件类型 `EVENT_TYPES` / 来源 `EVENT_SOURCES`
- 能力集合 `PROVIDER_CAPABILITIES`、合规声明 `COMPLIANCE_FLAGS`
- 状态机转移表 `REQUEST_TRANSITIONS` / `TASK_TRANSITIONS`

验收：`meta/tests/service/test_signature_model.py` 中做 YAML `ui.options` parity。

### M2 profile 与 targets 骨架

文件：
- `meta/services/signature/profile.py`（复用 `document_extraction/profile.py` 的 fail-fast 风格，不抽基类）
- `meta/config/signature_profiles/purchase_contract.yaml`
- `meta/services/signature/targets/base.py` / `__init__.py` / `purchase_contract.py`

校验：`scene` 唯一、`business_object` 已登记、`jurisdiction`/`deployment`/`auth_level` 合法、至少一个 signer、`order_no` 连续、参与方等级 ≥ 场景值。

### M3 provider 适配器

文件：
- `meta/services/signature/providers/base.py`（`SignatureProviderAdapter` 抽象 + `RateLimit` + `NotSupported`）
- `meta/services/signature/providers/esign_cn.py`（首个桩：能力声明、限频、HMAC 验签、external 抛错）
- `meta/services/signature/providers/__init__.py`（`get_provider` / `available` / `validate_capabilities`）

硬约束：
- `adapter.capabilities()` 是能力唯一真源；DB `capabilities_json` 超集即报错。
- `origin='external'` 的 `create_request` / `remind` / `cancel_request` 必须抛 `NotSupported`。

### M4 服务层（事件溯源核心）

文件：`meta/services/signature/service.py`

函数：
- `create_draft(ds, payload, participants, documents, *, tenant_id)`：单事务落 request/participants/tasks/documents + `request.created` 事件
- `submit_request(ds, request_id, *, tenant_id)`：条件更新 `draft→pending`、冻结 `sha256_before`、落 `request.submitted`
- `record_event(ds, request_id, event_type, *, task_id=None, provider_event_id=None, source='platform', payload=None, occurred_at=None, tenant_id=None)`：算 `prev_hash/event_hash`、唯一冲突视为重复投递
- `handle_callback(ds, provider_code, headers, body, *, tenant_id)`：验签 → 解析 → `record_event` → 物化任务/请求状态
- `rebuild_status(ds, request_id, *, tenant_id)`：按事件重放覆盖 `status`/`completed_at`
- `cancel_request(ds, request_id, *, tenant_id)`：终态守卫 + `request.cancelled`

状态机：严格按 Spec §4.1/§4.2 转移表，非法转移抛 `SignatureError`。

验收：
- 重复回调 100 次 → 事件数不变（A-ES-01）
- 清空 `status` 后 `rebuild_status` 恢复（A-ES-02 / A-ES-11）
- 同一文件并发第二请求被拒（A-ES-06）
- `capabilities_json` 超集报错（A-ES-08）

### M5 API 蓝图

文件：`meta/services/signature/api.py`（`signature_bp`）

P0 只落：创建草稿、提交、撤回、详情、列表、回调入口、重建（管理员）。
签署页 / 证据包 / 导入外部托管留 P1。

### M6 回归

```
python d:\filework\test.py --file meta/tests/service/test_signature_model.py
python d:\filework\test.py --file meta/tests/service/test_signature_callback.py
python d:\filework\test.py --file meta/tests/service/test_signature_profile.py
python -m meta.tools.sync_schema --check --against snapshot
```

### M7 外部签署页（D-ES-07）

文件：`meta/services/signature/service.py`（`get_sign_task` / `submit_sign_action`）、`meta/api/signature_api.py`。

- token 只落哈希；签署页按 token 哈希比对 + 过期 + 终态校验。
- 签署动作写 `task.viewed` / `task.signed` / `task.declined`，IP / UA 留痕。

### M8 签署件回写（D-ES-08）

文件：`meta/services/signature/writeback.py`。

- `request.completed` 后逐份 `download_signed`，经 `attachment_service.upload_and_link` 新建附件（`link_role='signed'`）再回挂 BO。
- 回填 `sha256_after` / `signed_attachment_id` 兼幂等标记；`NotSupported` 记日志跳过，不伪造。
- A-ES-05：原附件字节与哈希不变，签署件是新增行。

### M9 证据包与离线校验（D-ES-11 / A-ES-04）

文件：`meta/services/signature/evidence.py`、`meta/tools/verify_signature_evidence.py`。

- zip = `manifest.json` + `events.json`（全量事件含链哈希）+ `documents/` + `provider/evidence.bin`。
- 生成时复核签署件 sha256；缺失/不支持在 manifest 标注，不伪造。
- 证据包作为 `attachments` 行以 `link_role='evidence'` 回挂 BO；每份一行，重生成 = 新行。
- `verify_bundle` 纯离线校验；CLI `python -m meta.tools.verify_signature_evidence <zip>`。

### M10 草稿编辑 / 外部导入 / 轮询与催办

文件：`meta/services/signature/service.py`、`meta/api/signature_api.py`。

- `update_draft`：仅草稿可编辑；`scene` / `business_object_*` 不可变；参与方/文件整体替换并重建任务。
- `import_external`：落 `origin='external'`，事件 `source='external'`；仅支持 pending/completed；已完成时回写签署件并通知 target。
- `remind_request` / `poll_request` / `poll_pending`：能力缺失抛 `NotSupported`；轮询仅处理进行中、非外部托管请求，差异以 `source='poll'` 幂等落事件；超过 `POLL_STALE_MINUTES` 才轮询。
- API：`PATCH /signature_requests/<id>`、`POST /signature_requests/import`、`POST /signature_requests/<id>/remind`、`POST /signature_requests/<id>/evidence`、`GET /signature_evidence/<id>/download`。

验收：
```
python d:\filework\test.py --file meta/tests/service/test_signature_draft_import.py
python d:\filework\test.py --file meta/tests/service/test_signature_poll.py
python d:\filework\test.py --file meta/tests/service/test_signature_evidence.py
python d:\filework\test.py --file meta/tests/service/test_signature_target_writeback.py
```

---

## 2. 关键实现约定

| 约定 | 做法 |
|---|---|
| 表名 | 一律 `MetadataResolver.table_name('signature_xxx', 'signature_xxxs')` |
| 租户 | 所有读写带 `tenant_id`；查询用 `tenant_condition` |
| 事件哈希 | `event_hash = sha256(prev_hash + payload_hash + occurred_at)`；`prev_hash` 为该请求上一条事件哈希 |
| 幂等 | `UNIQUE(provider_id, provider_event_id)`；平台事件用 `source` + 业务键落 `provider_event_id` 前缀 |
| 不改原件 | `signature_documents` 只存哈希与附件 ID；签署件新建 `attachments`（P1） |
| 无第二真源 | 不新增 `signature_status` 列到 BO；不维护厂商白名单 |
| 禁止裸 SQL | 遵循平台 `raw_sql` 守卫；需要条件更新时用参数化 `ds.execute` 并注明原因 |

## 3. 风险

| # | 风险 | 处置 |
|---|---|---|
| 1 | 厂商真实 API 未接入 | P0 用桩 adapter，接口签名按 Spec §5.2 固化 |
| 2 | SQLite 唯一索引对 NULL 不生效 | 平台事件统一写非空 `provider_event_id`（`platform:<type>:<request_id>:<occurred_at>`） |
| 3 | 事件哈希链并发写 | 单请求串行；SQLite 单写者，必要时以事务包裹 prev_hash 读取 + insert |
| 4 | 迁移号冲突（并行会话） | 当前最新 v435，本次取 v436；如被占用顺延并同步文档 |