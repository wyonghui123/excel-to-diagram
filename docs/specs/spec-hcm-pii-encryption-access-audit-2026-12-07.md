# HCM L3/L4 字段加密与 PII 访问审计：实施规格（子规格）

> v0.1 · 2026-12-07 · 性质：**实现规格（子规格）**
> 状态：P0 / P1 已实现（v464–v469，2026-12-08）；AC2 已完成（2026-12-08，平台以 `severity: error` 作为 block）；P2 运维加固待做
> 上游：[人员信息、资质、外派与外部用工：实施规格](./spec-hcm-person-qualification-mobility-outsourcing-2026-12-05.md) C10 / §8.2 / §8.3 / §9 / §11
> 现状基线：2026-12-07 仓库快照（`d:\filework\excel-to-diagram`）
> 定位：主规格只声明了「L3/L4 走字段加密 + 独立权限 + 访问审计 + 双人授权」，本子规格把**密钥、密文格式、写入/读取链路、审计表、导出闸门、验收与迁移**细化到可实现、可测试。
> 原则：不新建第二套权限/审批引擎；声明式（YAML `semantics`）优先；默认拒绝（fail-closed）；明文只在授权的单次揭示路径出现。

---

## 0. 实现契约摘要（实现期只读本节）

| # | 决策 | 落地方式 |
|---|---|---|
| D-PII-01 | 应用层列加密，算法 AES-256-GCM | 新增 `meta/core/pii_crypto.py`；密文自描述信封 `enc:v1:<key_id>:<nonce_b64>:<ciphertext_b64>`；AAD 绑定租户/表/列/级别 |
| D-PII-02 | 两级密钥：KEK 走环境变量，租户 DEK 用 HKDF 派生 | `HCM_PII_KEK`（base64 32 字节）；`DEK = HKDF-SHA256(KEK, salt="tenant:<id>", info="hcm-pii:v1")`；密钥不落库、不入日志 |
| D-PII-03 | 检索走 HMAC-SHA256，不存明文、不用裸 SHA256 | `hash = HMAC-SHA256(pepper, normalize(field, value))`，输出 64 位小写十六进制；pepper 独立于 KEK（轮换 KEK 不破坏去重） |
| D-PII-04 | 写入由服务端统一计算密文/哈希/末四位 | `PiiFieldGuard` 挂在 ActionExecutor create/update；客户端只提交虚拟明文字段，禁止直接写 `*_encrypted` / `*_hash` |
| D-PII-05 | 读取默认掩码，明文仅走单次揭示接口 | 列表/详情返回 `[REDACTED]` + `*_masked`（由末四位派生列生成）；`POST /api/v2/person/pii/reveal` 返回一次明文 |
| D-PII-06 | L4 双人授权复用既有审批内核 | `tasks` + `requires_four_eyes=True`（`meta/core/task_state_machine.py:115`）；申请人 ≠ 审批人；批准后发一次性 grant |
| D-PII-07 | 新增只追加的 `access_audit_logs` 表 | 迁移 `v464__access_audit_log.py`（以提交时实际最大版本 +1 为准）；成功与拒绝都写；禁止 UPDATE/DELETE |
| D-PII-08 | 权限码按仓库单段规范落地 | `{bo}:{action}`（v249 收敛口径）；主规格 §8.1 的 `person.bank.decrypt` 等点号名为逻辑名 |
| D-PII-09 | 导出：L3 审批 + 水印 + 一次性下载；L4 禁止 | 复用审批内核；下载 token TTL 24h；L4 只允许聚合/脱敏结果 |
| D-PII-10 | 哈希 DQ 规则从 warning 升为 block 有前置条件（已完成 2026-12-08） | 存量回填完成 + 写入入口唯一后，已将 `person_bank_account.yaml` / `person_identification.yaml` 的 regex 严重度升为 `error`（平台 `SEVERITIES` 不含 `block`，`error` 即阻断级） |
| D-PII-11 | 开发/测试可用内置密钥，生产缺失即启动失败 | `APP_ENV in {dev,test}` 才降级；`doctor` 校验 KEK 长度/存在性 |
| D-PII-12 | 新增运行期依赖 `cryptography` | 先改根 `requirements.txt`（唯一真源），同步部署最小集 `meta/requirements.txt` |

---

## 1. 范围与现状

### 1.1 范围内

| 项 | 内容 |
|---|---|
| 加密对象 | `person_identifications.id_number_*`、`person_bank_accounts.account_no_*`、`iban`、`person_documents.is_sensitive=1` 关联文书、`dependents` 家庭信息、薪资包字段（依赖薪酬域建模） |
| 权限 | 字段级解密权限码、L4 双人授权、后台作业专用主体 |
| 审计 | `access_audit_logs`（谁、何时、哪个对象/字段、用途码、结果） |
| 导出 | L3 审批/水印/有效期；L4 禁止导出 |
| 运维 | 密钥配置校验、存量回填、密钥轮换、审计保留与清理 |

### 1.2 非目标

- 全盘/数据库透明加密（TDE）：与本规格互补，不在应用层实现。
- 附件内容级加密与对象存储桶策略：由附件/文件存储规格负责；本规格只要求 **L4 附件下载也写访问审计**。
- 生物特征采集/比对算法、健康数据解析。
- 薪酬计算与个税（只约定"薪资包字段"的敏感性标注方式）。
- 外部 KMS/HSM 接入：P2 适配层，P0/P1 用环境变量 KEK。

### 1.3 现状与差距（仓内已核实）

| 能力 | 现状 | 差距 |
|---|---|---|
| 密文列 | `person_identification.yaml:128` `id_number_encrypted`、`person_bank_account.yaml:120` `account_no_encrypted` 已建，`semantics.sensitivity: restricted` | **全仓无加解密实现**：`requirements.txt` 无 `cryptography`，`meta/core` 无 cipher 模块 |
| 哈希列 | 两表 `*_hash`（`max_length: 64` + 唯一索引）已建；DQ regex 为 `^[0-9a-fA-F]{64}$`，severity=warning | 无 HMAC 实现；无归一化规则；DQ 仍为 warning |
| 读面脱敏 | `meta/core/field_masking_service.py` 对 `sensitivity: restricted` 输出 `[REDACTED]`/手机/邮箱掩码 | 无 `last4` / 证件掩码策略；无「解密后揭示」通道 |
| 字段级权限 | `meta/core/field_permission_checker.py`（`PermissionAnnotation.readable/writable/roles`）+ `field_permissions` 表（`is_masked`） | 无解密权限码；`field_permissions` 只控制掩码，不控制解密 |
| 业务审计 | `meta/core/audit_service.py` 记录字段 old/new，已对密文列 `audit.exclude` | **无访问审计**（查看行为不落审计） |
| 双人授权 | `meta/core/task_state_machine.py:115` `requires_four_eyes`；`type=approval` 时强制 | 可复用；尚未与 PII 揭示流程接线 |
| 日志脱敏 | `meta/core/security/sensitive_fields.py` 单一声明表（`id_number` 已列入日志文本键） | 未覆盖 `*_encrypted` / `*_hash` / `iban` 字段 id |
| 导出 | 读面脱敏与导出链路共用 `sensitivity` 声明（`field_masking_service` 注释所述） | 无敏感导出审批、水印、有效期、下载审计 |

> 上表为 2026-12-07 起草时的差距快照；当前实施状态以 §12 验收与 §13 里程碑为准（P0/P1 已闭环，AC2 已于 2026-12-08 完成）。

---

## 2. PII 分级与字段矩阵

### 2.1 级别定义（承接主规格 §8.2）

| 级别 | 示例 | 静态存储 | 读取 | 导出 |
|---|---|---|---|---|
| L1 公开 | 姓名、工号、组织、职位 | 明文 | 常规权限 | 允许 |
| L2 内部 | 手机、邮箱、地址、银行账号末四位 | 明文 | 组织范围 + 读面掩码 | 允许（含掩码） |
| L3 敏感 | 证件号、银行账号、IBAN、家庭成员、薪资包 | **密文 + 哈希/末四位** | 独立权限；明文需揭示并审计 | 审批 + 水印 + 有效期 |
| L4 高敏 | 健康/体检、生物特征、背景调查结论、分类评估证据 | **密文** | 双人授权 + 单次揭示 + 审计 | **禁止**（仅聚合/脱敏） |

### 2.2 L3 字段清单（明确到列）

| 对象 | 列 | 处理 | 掩码展示 | 解密权限码 |
|---|---|---|---|---|
| `person_identifications` | `id_number_encrypted` | AES-GCM | `id_number_masked`（保留末 4 位） | `person_identification:decrypt` |
| `person_identifications` | `id_number_hash` | HMAC | 不下发 | — |
| `person_bank_accounts` | `account_no_encrypted` | AES-GCM | `account_no_masked`（末 4 位） | `person_bank_account:decrypt` |
| `person_bank_accounts` | `account_no_hash` | HMAC | 不下发 | — |
| `person_bank_accounts` | `iban` | AES-GCM（同账号） | `iban_masked`（末 4 位） | `person_bank_account:decrypt` |
| `dependents` | `full_name` / `birth_date` / `relationship_code` | 明文 + 读面掩码（P0 不加密，字段级权限） | `full_name` 掩码为 `张*` | `dependent:read` |
| `person_documents` | `is_sensitive=1` 的 `document_ref` / `document_no` | 附件访问鉴权 + 审计 | 列表仅显示类型/状态 | `person_document:sensitive_read` |
| 薪酬域（待建模） | 薪资包字段 | 加密 + 权限 | 金额区间/脱敏 | `compensation:decrypt` |

> 说明：`dependents` 的家庭成员姓名/生日属于可识别信息，但查询频率高、加密会显著影响列表性能；P0 采用**字段级权限 + 读面掩码 + 访问审计**，P2 再评估是否整体加密。

### 2.3 L4 字段清单

| 场景 | 承载 | 处理 |
|---|---|---|
| 健康/体检结论 | `person_documents.document_type_code ∈ {health_check, medical_report}` 且 `is_sensitive=1` | 字段/附件密文；双人授权揭示；禁止导出 |
| 背景调查结论 | `person_documents.document_type_code = background_check` 且 `is_sensitive=1` | 同上 |
| 分类评估证据 | `classification_review.evidence`（附件引用）及评估备注 | 附件鉴权 + 双人授权 + 审计；备注字段加密 |
| 生物特征 | 尚未建模 | 建模时直接进入 L4 清单，禁止任何导出 |

### 2.4 掩码策略

| 策略 | 规则 | 适用 |
|---|---|---|
| `last4` | 仅保留末 4 位，其余以 `*` 填充，长度按原值（`************1234`） | 银行账号、IBAN、证件号 |
| `name` | 保留首字符，其余 `*`（`张*`；双字名 `张*明`） | 家庭成员姓名 |
| `redacted` | 固定 `[REDACTED]` | L4 全部、哈希列 |

> 末四位来源：写入时同步落 `*_last4` 派生列（L2），**列表/详情不触发解密**。派生列随加密列同事务写入，缺失时回退为 `[REDACTED]`。

---

## 3. 加密设计

### 3.1 密文格式

```
enc:v1:<key_id>:<nonce_b64>:<ciphertext_b64>
```

- `enc`：固定前缀，用于存量识别与回填（无前缀且非空 ⇒ 疑似明文，须阻断读取并告警）。
- `v1`：格式版本；`key_id`：KEK 版本标识（如 `k202612`），用于轮换路由。
- `nonce`：96-bit 随机数，**每次加密都重新生成**（同值两次加密结果必须不同）。
- `ciphertext`：AES-256-GCM 输出（含 16 字节 tag）。
- AAD：`tenant:<tenant_id>|table:<table>|column:<column>|level:<L3|L4>`；解密时重算比对，防跨租户/跨列/降级重放。
- 解密失败（tag 不匹配、AAD 不匹配、版本未知）一律 **fail-closed**：返回 `PII_DECRYPT_FAILED`，不返回部分明文，写 `access_audit_logs(result='denied')`。

### 3.2 密钥体系

| 项 | 设计 |
|---|---|
| KEK | 环境变量 `HCM_PII_KEK`（base64，32 字节）；`HCM_PII_KEK_ID` 标识版本（默认 `k1`） |
| 租户 DEK | `HKDF-SHA256(KEK, salt=b"tenant:<tenant_id>", info=b"hcm-pii:v1", length=32)`，进程内缓存（按 key_id+tenant_id），不落盘 |
| 哈希 pepper | 独立环境变量 `HCM_PII_HASH_PEPPER`（base64，32 字节）；轮换 KEK 不影响哈希与唯一索引 |
| 开发/测试 | `APP_ENV ∈ {dev, test}` 且未配置时使用固定测试密钥，并在启动日志打印 `[PII] 使用开发密钥`；生产缺失 ⇒ **启动失败** |
| 密钥卫生 | 不写 DB、不写日志、不进入异常消息、不出现在 `doctor --json` 的输出值中（只报 `configured: true/false`） |
| 轮换 | `key_id` 前缀路由：新写用当前 key_id，旧密文按前缀解密；后台重加密作业分批（500 行/批，断点续跑），完成后下线旧 key |

### 3.3 哈希与归一化

- 算法：`HMAC-SHA256(pepper, normalized)`，输出小写 64 位十六进制（与 DQ regex、列宽 64 一致）。
- 归一化按字段类型注册（唯一真源 `meta/core/pii_crypto.py::NORMALIZERS`）：

| 类型 | 规则 |
|---|---|
| `national_id` / `passport` / `visa` / `work_permit` / `residence_permit` | 去空白与连字符，字母转大写 |
| `bank_account` | 仅保留数字与字母，字母转大写（保留 IBAN 结构字母） |
| `generic_doc_no` | 去两端空白，内部连续空白折叠为单个空格，字母转大写 |

- 归一化必须**幂等**；同一明文在任何入口得到同一哈希。归一化后的值不落库、不写日志。
- 哈希只用于查重/检索；**不得**用哈希反推明文，也不得对外暴露哈希值。

---

## 4. 写入链路

### 4.1 声明式标注（YAML `semantics`）

在既有 `sensitivity: restricted` 基础上扩展（向后兼容，未标注者行为不变）：

```yaml
semantics:
  sensitivity: restricted
  pii:
    level: L3                 # L2 / L3 / L4
    encrypted: true           # 该列为密文列
    hash_of: id_number        # 同表虚拟明文字段 id
    mask: last4               # last4 / name / redacted
    last4_column: id_number_last4
```

落地范围（P0）：`person_identification.yaml`、`person_bank_account.yaml`、`person_document.yaml`、`dependent.yaml`。新增 `*_last4` 列（`max_length: 8`，nullable，L2）。

### 4.2 服务端统一计算（`PiiFieldGuard`）

- 位置：`meta/core/pii_field_guard.py`，由 `ActionExecutor._do_create/_do_update` 在调用数据源写入前执行；服务层直写（脚本/迁移）必须显式调用 `pii_crypto.encrypt_field` / `hash_field`。
- 输入契约：
  - 接受虚拟明文字段：`id_number`、`account_no`、`iban`（`storage: VIRTUAL`，不落库）。
  - 输出：`*_encrypted`、`*_hash`、`*_last4` 由服务端填充。
- 拒绝规则：
  - 请求体出现 `*_encrypted` / `*_hash` 且值与服务端计算结果不一致 ⇒ `400 PII_SERVER_COMPUTED`。
  - 明文字段为空而密文列为空 ⇒ `400 PII_REQUIRED`（按 YAML required）。
  - 同一 `*_hash` 已存在 ⇒ `409 PII_DUPLICATE`（与 `person_match_check` 查重共用结论）。
- 审计：`audit.exclude` 保留密文列排除；新增虚拟明文字段**不得**进入 `audit_logs` 的 old/new。

### 4.3 事务与一致性

- 密文、哈希、末四位、业务字段同一事务写入；任一步失败整体回滚。
- `*_hash` 唯一索引兜底并发；唯一冲突转为 409，不重试覆盖。
- 事件 payload（outbox）只允许携带 `record_id` 与掩码值，禁止密文与明文。

---

## 5. 读取链路

### 5.1 默认响应

- 密文列与哈希列在 API 响应中替换为 `[REDACTED]`（服务端统一投影，不依赖前端隐藏）。
- 附加派生字段：`account_no_masked`、`id_number_masked`、`iban_masked`（来源 `*_last4`，不解密）。
- 附加能力标记：`capabilities.can_reveal_field = {field: bool}`（依据权限码与 L4 审批状态）。
- 无权限用户看到对象本身仍受对象级权限约束（`default-deny`，见平台通用能力 D-PC-15）。

### 5.2 单次揭示接口

```
POST /api/v2/person/pii/reveal
权限: <bo>:decrypt（如 person_bank_account:decrypt）
Body: {
  "object_type": "person_bank_account",
  "record_id": 123,
  "field": "account_no",
  "purpose_code": "payroll_processing",
  "reason": "2026-12 工资发放账户核对",
  "grant_token": "<L4 必填>"
}
```

| 情况 | 响应 |
|---|---|
| 成功 | `200 {"value": "...", "expires_in": 0}`；`Cache-Control: no-store`、`Pragma: no-cache`；立即写 `access_audit_logs(result='success')` |
| 无权限 | `403 PII_FORBIDDEN` + 审计 `denied` |
| L4 未授权/授权过期/已使用 | `403 PII_GRANT_REQUIRED` / `PII_GRANT_EXPIRED` + 审计 `denied` |
| 解密失败 | `500 PII_DECRYPT_FAILED` + 审计 `denied` |
| 限流 | `429 PII_RATE_LIMITED`；默认 60 次/小时/用户（参数可配） |

- 明文只出现在该响应体；禁止批量揭示、禁止在列表/导出/通知/事件中复用。
- 每次调用必须带 `purpose_code`（码表 `pii_purpose_code`）与 `reason`；`system_job` 之外的空 reason 拒绝。

### 5.3 禁止面（测试必须覆盖）

- 日志、异常消息、审计 old/new、outbox payload、通知模板、导出文件默认内容、前端 store 缓存中不得出现明文。
- 响应头禁止 `ETag` 缓存明文；前端不得持久化到 localStorage/sessionStorage。

---

## 6. 权限与双人授权

### 6.1 权限码（单段式，随迁移播种）

| 权限码 | 说明 | 默认角色 |
|---|---|---|
| `person_identification:decrypt` | 证件号揭示 | HR 合规、外派专员 |
| `person_bank_account:decrypt` | 银行账号/IBAN 揭示 | 薪酬专员 |
| `dependent:read` | 家庭成员明细 | HR、直线经理（本组织） |
| `person_document:sensitive_read` | 敏感文书元数据（不含附件内容） | HR 合规 |
| `person_pii:reveal_request` | 发起 L4 揭示申请 | HR 合规 |
| `person_pii:reveal_approve` | 审批 L4 揭示申请 | HR 负责人、安全负责人 |
| `person_pii:export` | 申请 L3 导出 | 薪酬、HR 合规 |
| `access_audit:read` | 查询访问审计 | 安全审计、平台管理员 |
| `pii:system_decrypt` | 后台作业专用主体 | 仅服务账号 |

播种方式：迁移内 `INSERT OR IGNORE INTO permissions (code, name, resource_type, action)`（参照 `v301__platform_permissions.py`）。

### 6.2 L4 双人授权流程

1. 申请人调 `POST /api/v2/person/pii/reveal-requests`，生成 `tasks` 审批任务（`type=approval`，`requires_four_eyes=True`），记录对象/字段/用途/reason。
2. 审批人（≠ 申请人，且持 `person_pii:reveal_approve`）批准。
3. 系统写入 `pii_reveal_grants`：`token_hash`、`expires_at`（默认 5 分钟）、`used_at=NULL`，绑定 `user_id + object_type + object_id + field`。
4. 申请人携 `grant_token` 调揭示接口；成功后 `used_at` 置位，**一次性**。
5. 申请拒绝/过期/重复使用均写 `access_audit_logs(result='denied')`。

### 6.3 后台作业

- 批量场景（工资文件生成、审计抽查）使用独立服务账号 + `pii:system_decrypt`；**不豁免**审计，逐条记录 `purpose_code='system_job'` 与 `job_run_id`（写入 `request_id`）。
- 作业参数与日志不得包含明文；产物文件按 §8 的导出规则处理。

---

## 7. 访问审计

### 7.1 表结构（迁移 `v464__access_audit_log.py`）

```sql
CREATE TABLE IF NOT EXISTS access_audit_logs (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id             INTEGER NOT NULL,
    user_id               INTEGER,
    user_name             TEXT    NOT NULL DEFAULT '',
    action                TEXT    NOT NULL,          -- reveal / export / batch_decrypt / query
    object_type           TEXT    NOT NULL,
    object_id             INTEGER,
    field_name            TEXT    NOT NULL DEFAULT '',
    purpose_code          TEXT    NOT NULL,
    reason                TEXT    NOT NULL DEFAULT '',
    result                TEXT    NOT NULL,          -- success / denied
    deny_reason           TEXT    NOT NULL DEFAULT '',
    ip_address            TEXT    NOT NULL DEFAULT '',
    user_agent            TEXT    NOT NULL DEFAULT '',
    trace_id              TEXT    NOT NULL DEFAULT '',
    request_id            TEXT    NOT NULL DEFAULT '',
    approval_instance_id  INTEGER,
    created_at            TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_access_audit_tenant_time ON access_audit_logs (tenant_id, created_at);
CREATE INDEX IF NOT EXISTS ix_access_audit_user_time   ON access_audit_logs (tenant_id, user_id, created_at);
CREATE INDEX IF NOT EXISTS ix_access_audit_object      ON access_audit_logs (tenant_id, object_type, object_id);
```

同迁移建 `pii_reveal_grants`（`id, tenant_id, user_id, object_type, object_id, field_name, purpose_code, approval_instance_id, token_hash, expires_at, used_at, created_at`，`token_hash` 建唯一索引）。

### 7.2 写入时机矩阵

| 事件 | 是否写 | 关键字段 |
|---|---|---|
| 揭示成功 | 是 | `action=reveal, result=success` |
| 揭示被拒/解密失败/限流 | 是 | `action=reveal, result=denied, deny_reason` |
| L4 申请/审批/驳回 | 是 | `action=reveal, result=denied/success`（审批动作写 `deny_reason='approved'` 或驳回原因） |
| 含 L3/L4 的导出 | 是（每文件一条 + 行数） | `action=export, purpose_code, request_id=下载 token` |
| 后台批量解密 | 是（每对象一条） | `action=batch_decrypt, request_id=job_run_id` |
| 审计查询本身 | 是 | `action=query`（查了谁的时间段） |
| 审计日志清理 | 是 | `action=query, purpose_code='retention_purge'`，写清理条数 |

- 写审计失败 ⇒ **业务操作失败**（fail-closed），避免"无审计的访问"。
- 审计写入使用独立连接/事务，不与业务事务绑定（业务回滚不影响已发生的访问记录）。

### 7.3 不可篡改与保留

- 仅追加：服务层不提供 UPDATE/DELETE；迁移内建触发器 `BEFORE UPDATE/DELETE ... RAISE(ABORT)` 兜底。
- 保留 3 年（主规格 §9.1，可按法域覆盖）；清理由 `job_admin` 定时作业执行，单次删 1000 行、保留清理摘要。
- 审计导出（交给安全团队）需双人授权，导出文件同样带水印与有效期。

### 7.4 查询接口

```
GET /api/v2/security/access-audit?from=&to=&user_id=&object_type=&object_id=&field=&result=&purpose_code=&page=&size=
权限: access_audit:read
```

- 时间区间必填且最大跨度 31 天；默认按 `created_at DESC`。
- 返回不含明文/密文，只含元数据。

---

## 8. 导出控制

| 级别 | 策略 |
|---|---|
| L1/L2 | 按既有权限导出；L2 保持掩码口径 |
| L3 | 必须审批（复用审批内核）；下载 token 一次性、TTL 24h；文件水印 + 指纹写审计 |
| L4 | **禁止**导出；仅允许聚合统计（k-匿名，`k≥5`）或人工脱敏后另行审批 |

- 水印内容：`user_id/用户名 + 导出时间 + purpose_code + request_id + 有效期`；CSV/XLSX 在首行注释与元数据 sheet 双写；PDF 用既有打印平台加水印。
- 下载链路：`POST /api/v2/person/pii/export` 创建申请 → 审批 → 生成一次性下载 token → `GET /api/v2/person/pii/export/{token}`；每次下载写 `access_audit_logs`。
- 文件指纹（SHA-256）与行数写入审计，便于泄漏溯源。

---

## 9. 日志与脱敏

- 扩展 `meta/core/security/sensitive_fields.py` 明细表：`id_number_encrypted`、`id_number_hash`、`account_no_encrypted`、`account_no_hash`、`iban`、`account_no_last4`（日志文本键）。
- 读面掩码统一走 `field_masking_service`，新增 `last4` / `name` 策略（按 §2.4），L4 固定 `[REDACTED]`。
- 回归测试：`caplog`/日志文件捕获后断言无明文；异常消息断言只含字段名与错误码。
- `requirements.txt` 增加 `cryptography>=42.0`；`meta/requirements.txt` 同步（部署最小集）。

---

## 10. 迁移、回填与回滚

1. **v464**：建 `access_audit_logs`、`pii_reveal_grants`、触发器与索引；播种权限码；补齐五表 `*_last4` 列（`PRAGMA table_info` 判列，幂等）。
2. **回填**：扫描 `*_encrypted` 非空且**不以 `enc:` 开头**的行 ⇒ 视为明文，分批（500 行）加密并写回，同时计算哈希与末四位；回填期间该表读取拦截（返回 `PII_BACKFILL_IN_PROGRESS`）。当前仓库为新表，预期回填 0 行，但保留守门逻辑。
3. **升级 DQ（已完成 2026-12-08）**：回填完成且写入入口唯一后，两表哈希 regex 规则 severity 已由 `warning` 升为 `error`（D-PII-10；平台阻断级即 `error`）。
4. **回滚**：列保留（SQLite 删列需重建表）；审计表与触发器**不删除**；加密开关可用 `PII_ENCRYPTION_ENABLED=0` 临时关闭写入加密（读取仍兼容明文），仅限故障处置并写审计。

---

## 11. 测试策略

| 层 | 用例 |
|---|---|
| 单元（crypto） | 往返一致；同值两次加密密文不同；篡改密文/ tag / AAD ⇒ 失败；未知版本 ⇒ 失败；key_id 路由；哈希归一化幂等且 64 hex；末四位派生 |
| 单元（guard） | 客户端直写 `*_encrypted` ⇒ 400；明文空 ⇒ 400；hash 冲突 ⇒ 409；审计 old/new 不含明文 |
| 服务（写入） | 建证件/账户后库内只有密文+哈希+末四位；事务回滚一致性 |
| 服务（读取） | 列表返回 `[REDACTED]` + `*_masked`；`can_reveal_field` 随权限变化；无解密权限揭示 ⇒ 403 且审计 denied |
| 服务（L4） | 无 grant ⇒ 403；他人 grant ⇒ 403；过期/重复使用 ⇒ 403；审批人=申请人 ⇒ 拒绝；成功一次性消费 |
| API | 揭示响应头 `no-store`；限流 429；审计查询权限与时间跨度校验；导出 token 一次性 |
| 安全守卫 | AST/正则守卫：禁止 `id_number`/`account_no` 明文直写 DB、禁止日志出现解密结果、禁止绕过 `PiiFieldGuard` 写密文列 |
| 数据质量 | 哈希 regex 升 block 后的负例；唯一索引存在性；`*_last4` 与密文同事务 |
| 运维 | `doctor` 对 KEK 缺失/长度错误在 prod 下报错、dev 下告警；回填幂等；清理作业保留摘要 |

测试入口统一 `python d:\filework\test.py --file <相对路径>`（禁直接 pytest）。

---

## 12. 验收标准

- [x] AC1 已标注表的密文列写入后 DB 中不存在明文，`enc:v1:` 前缀 100% 覆盖（实际加密列 3 个：`id_number_encrypted` / `account_no_encrypted` / `iban`；`dependents` 按 §2.2 决策 P0 不加密；测试：`test_pii_field_guard.py` / `test_pii_crypto.py`）。
- [x] AC2 哈希列均为 64 位小写十六进制、同值跨入口稳定；DQ regex 已由 `warning` 升为阻断级（2026-12-08，`severity: error`；平台严重度枚举为 error/warning/info，无字面 `block`）。
- [x] AC3 列表/详情默认只返回掩码；响应中无 `*_encrypted` / `*_hash` 原值（测试：`test_field_masking.py` 23 passed）。
- [x] AC4 无 `*:decrypt` 权限调揭示接口 ⇒ 403 且 `access_audit_logs` 有 denied 记录（测试：`test_pii_reveal_api.py` 18 passed）。
- [x] AC5 揭示成功 ⇒ 明文仅一次返回，响应头 `no-store`，审计 success（同上）。
- [x] AC6 L4 未走双人授权不可揭示；申请人 ≠ 审批人；grant 一次性、TTL 默认 5 分钟（已参数化为 `pii_reveal_grant_ttl_seconds`，默认 300；测试：`test_pii_reveal_request_api.py` 23 passed）。
- [x] AC7 审计表禁止 UPDATE/DELETE；保留 3 年清理作业可配置且有清理审计（测试：`test_audit_retention.py`、`test_pii_access_audit_migration.py`）。
- [x] AC8 含 L3 的导出必须审批 + 水印 + 24h 一次性下载；L4 导出被硬阻断（测试：`test_pii_export_api.py`）。
- [x] AC9 日志/异常/事件 payload 中无明文（测试：`test_pii_field_guard.py` + 架构守卫）。
- [x] AC10 生产环境缺少 KEK 启动失败；`doctor` 能识别配置缺失（`doctor` §[12] PII 加密配置；测试：`test_pii_crypto.py`）。
- [x] AC11 存量回填脚本幂等，重复执行不产生二次加密（测试：`test_pii_backfill.py`）。
- [x] AC12 关键路径测试全绿（crypto / guard / masking / audit / reveal / export / backfill / guard）。

---

## 13. 里程碑

| 阶段 | 交付 |
|---|---|
| P0（基础闭环） | 已完成（v464）：`cryptography` 依赖；`pii_crypto` + `PiiFieldGuard`；PII `semantics` 与 `*_last4`；读面掩码；`access_audit_logs` + 揭示接口 + 权限播种；单元/服务/API 测试 |
| P1（L4 与导出） | 已完成（v465–v469）：L4 双人授权（复用 `requires_four_eyes`）；`pii_reveal_grants`；导出审批/水印/一次性下载；审计查询接口与保留作业 |
| P2（运维加固） | 待做：KEK 轮换与重加密作业；KMS/HSM 适配；哈希 pepper 轮换方案；审计日志对接 SIEM；`dependents` 是否加密的评估 |

---

## 14. 风险与待决

| # | 事项 | 处置 |
|---|---|---|
| R1 | 薪资包字段尚无真源（薪酬域未建模） | 建模时按本规格 `semantics.pii.level=L3` 标注；接口预留 `compensation:decrypt` |
| R2 | 生物特征未建模 | 建模即入 L4，禁止导出；采集合规另行评审 |
| R3 | 导出链路入口需核实（`field_masking_service` 注释提到与导出服务共用 `sensitivity`） | P0 实施前先定位实际导出服务并加闸门，避免双通道 |
| R4 | 哈希归一化规则变更会破坏历史去重 | 归一化器带版本；变更需全量重算 + 唯一索引切换窗口（P2） |
| R5 | 进程内 DEK 缓存的内存安全 | 不落地、不序列化；租户切换时按 key 失效；进程退出自然释放 |
| R6 | 多实例部署的密钥一致性 | 所有实例从同一密钥管理源读取；轮换期间保留新旧 key_id |
| R7 | 审计写入放大（高频列表若逐行解密） | 列表不解密（末四位派生列）；仅揭示/导出/批处理写审计 |
| R8 | 旧文档 `docs/superpowers/specs/2026-10-29-pii-field-level-security-spec.md` 在仓库中不存在（`sensitive_fields.py` 等注释引用） | 已修正（2026-12-08）：引用改指本规格 §5（读面）/ §7（审计） |

---

## 15. 与主规格的关系

- 主规格 C10 / §8.2 / §8.3 的落地细节以本子规格为准；字段命名冲突时以本子规格 §2 的列级矩阵为准。
- 主规格 §11「L3/L4 字段加密与访问审计生效」保持未勾选，按本规格 P0/P1 完成后逐条勾选（对应 §12 AC1–AC12）。
- DQ：`meta/quality/rules/person_bank_account.yaml` 与 `person_identification.yaml` 的哈希 regex 严重度已升为 `error`（阻断级，2026-12-08；与主规格 DQ3 对齐）。
- 与平台通用能力规格的边界：审计保留策略沿用 D-PC-16；幂等键沿用 D-PC-07/14；审批复用既有审批内核，不新建流程引擎。