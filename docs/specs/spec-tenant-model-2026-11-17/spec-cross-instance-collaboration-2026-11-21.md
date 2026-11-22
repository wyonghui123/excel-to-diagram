# Specification：跨实例对象身份与单据协作

> 版本 v1.4（2026-11-21，S7 细化：连接级入站协议参数 / 受理异常事件 / 悬空引用阻断；乱序暂存与 hub 明确不做）。
> 上一版 v1.3（S4 改为「寄生于既有集成事实表」：不新建回执/文档表，投递与回执落 `notification_deliveries`）。
> 更早 v1.2（收紧 uid 覆盖范围：单据头 + 主数据；行/配置/关系/平台对象不参与）。上位设计见
> [cross-instance-process-design-2026-11-21.md](./cross-instance-process-design-2026-11-21.md)。
> 本文只规定「可实施、可验收」的部分；行业论证不在此重复。

## 1. 范围

| 在范围内 | 不在范围内 |
|---|---|
| 全局唯一 `uid` 的格式、生成、回填、索引 | 跨实例消息投递实现（HTTP / MQ） |
| `exchangeable` 可交换性声明与 CI 校验 | 跨租户 B2B 的信任模型与签名（见 [S9 双方直连 spec](./spec-b2b-direct-connect-2026-11-22.md)） |
| 引用侧 `source_doc_no` 的口径（存来源 uid） | 权限体系改造 |
| `InstanceExchangePort` 契约与验收测试骨架（LocalTransport） | `B2bTransport` 的具体协议与签名（见 [S9 双方直连 spec](./spec-b2b-direct-connect-2026-11-22.md)） |

## 2. 术语

| 术语 | 定义 |
|---|---|
| **实例码** `instance_code` | 部署时分配、全局唯一的短码（如 `SZ01`），写进配置，不写进代码 |
| **uid** | 对象的跨实例唯一标识，一经生成不可变 |
| **exchangeable** | 对象是否允许被跨实例引用；默认 `false` |
| **边界对象** | `exchangeable: true` 的单据头 |
| **内部对象** | 行、排程、分摊、流水、追溯边等，`exchangeable` 恒为 `false` |

## 3. 需求

### 3.1 功能需求

| ID | 需求 | 优先级 |
|---|---|---|
| FR-1 | **单据头 + 主数据**默认具备 `uid` 列（判定见 §3.3），由框架在插入时自动盖章 | P0 |
| FR-2 | `uid` 全局唯一：同一实例内、跨实例均不重复 | P0 |
| FR-3 | `uid` 不可变：任何更新路径都不得改写 | P0 |
| FR-4 | `uid` 可从字符串解析出实例码，用于路由与追责 | P0 |
| FR-5 | 对象可在 schema 中声明 `exchangeable: true`；未声明的默认 `false` | P0 |
| FR-6 | 跨边界引用只能指向 `exchangeable: true` 的对象（CI 强制） | P0 |
| FR-7 | 引用侧 `source_doc_no` 统一存来源 uid，禁止新增 `source_system_id` | P1 |
| FR-8 | 存量数据回填：生成顺序稳定、可重入、可校验 | P0 |
| FR-9 | 实例迁移时导入保留原 `uid`，不重新发号 | P1 |
| FR-10 | `InstanceExchangePort` 的 Local / B2B 共用同一份契约测试（本期只实现 LocalTransport） | P1 |

### 3.2 非功能需求

| ID | 要求 |
|---|---|
| NFR-1 | 生成 `uid` 不得引入跨实例协调（单实例本地发号即可） |
| NFR-2 | 生成开销 < 1 ms/次，不增加额外往返 |
| NFR-3 | 新增索引后，主要写入路径的 p95 不退化超过 5% |
| NFR-4 | 平台表（租户表 0 域）不参与本规范 |

### 3.3 uid 覆盖范围（v1.2）

判据只有一条：**会不会被跨实例单独引用**。实现见 [uid_scope.py](file:///d:/filework/excel-to-diagram/meta/core/uid_scope.py)。

| 类别 | 需要 uid | 说明 |
|---|---|---|
| 业务单据头（`business_document` / `transactional`） | ✅ | 本身是可寄送凭证 |
| 主数据（`master_data` / `core_entity` / `business_object`） | ✅ | 可能由他系统主控，必须能被引用 |
| 单据行（`business_document_line`） | ❌ | 用「父 uid + 行号」定位（`SZ01-PO-xxx#10`），与 EDI/Peppol 行标识一致 |
| 配置/参数/字典（`business_config`） | ❌ | 随实例走；跨实例需要的是「配置同步」而不是对象身份（`number_sequences` 等 schema 误标 `core_entity` 的配置表进 `UID_DENYLIST`） |
| 关系/投影/流水（`relationship` / `auxiliary`） | ❌ | 派生数据，回填成本高、收益低 |
| 系统 / 安全 / 平台对象 | ❌ | 不属于任何租户 |

**注意**：上述对象**仍然需要 `tenant_id`**（租户隔离），只是不需要跨实例 `uid`。身份与隔离是两件事。

收紧后注册表为 **96 张表**（原全量口径 217 张），回填与重建成本相应下降约 56%。

## 4. 数据模型

### 4.1 uid 格式（v1.1 修订）

```
<instance_code>-<type_code>-<ulid_body>
例：SZ01-PO-01J8ZQ7K3M4N5P6Q7R8S9T0V1W
```

| 段 | 规则 |
|---|---|
| `instance_code` | 2–8 位大写字母数字，部署时确定，全局唯一 |
| `type_code` | 2–6 位大写，由**注册表**分配（见 §12.1），一经发布不得变更 |
| `ulid_body` | 26 位 Crockford Base32，前 10 位时间戳 + 16 位随机，进程内生成 |

**v1.0 用「DB 递增序号」不可行**：`NumberSequenceEngine.allocate()` 明确要求独立事务，在调用方事务内直接抛 `NumberSequenceError`（见 [number_sequence_engine.py](file:///d:/filework/excel-to-diagram/meta/core/number_sequence_engine.py#L133-L138)）。而 `uid` 必须在插入时盖章，插入本身常在事务中，两者冲突。

改用 **ULID 主体**后：进程内生成、无 DB 往返、无锁竞争，且时间有序（便于按 uid 排序与分页）。

**为什么仍要加前缀**：纯 ULID 不可解析，引用侧必须再存 `source_system_id` 才能路由（上位设计 §12.5）。加 `instance_code` + `type_code` 前缀后，既能路由又能追责，同时保留 ULID 的全局唯一性。

**代价**：`uid` 不再连续、不可读，不能当业务单号展示（本来也不该）。

### 4.2 字段定义

| 对象 | 字段 | 类型 | 约束 |
|---|---|---|---|
| 所有「单据头 + 主数据」对象 | `uid` | TEXT(40) | NOT NULL、UNIQUE |
| 引用侧表 | `source_doc_no`（已有列） | 沿用 TEXT(40) | 语义改为存来源 uid；非空时须能解析出实例码 |
| 引用侧表 | `source_doc_type` / `source_doc_id` | 保留现有 | 本地解析键；展示单号按 id 反查 |

`ulid_body` 由 `meta/core/uid.py` 进程内生成（无 DB 依赖）；**不复用** `number_sequence_engine`，原因见 §4.1。

### 4.3 索引

| 索引 | 目的 |
|---|---|
| `ux_<table>_uid`（UNIQUE） | 唯一性约束 + 按 uid 反查 |
| `ix_<table>_src_no`（引用侧） | 按上游 uid（存于 `source_doc_no`）查下游单据 |

## 5. 行为契约

### 5.1 生成与写入

1. 插入时由数据源适配器统一盖章（与 `tenant_id` 同一层，见 [sql_adapters.py](file:///d:/filework/excel-to-diagram/meta/core/sql_adapters.py#L267)）；
2. 调用方显式传入 `uid` 时**保留原值**（用于迁移导入），但必须校验格式与唯一性；
3. 更新语句不得包含 `uid`；出现即拒绝（白名单外默认禁止）。

### 5.2 可交换性

- `exchangeable` 在 schema 声明，默认 `false`；
- 申报为 `true` 时，生成器额外校验：必须有状态字段、必须有单号列、必须有行子表（或声明无行）；
- 任一条件不满足 → schema 生成失败，不允许「先声明后补」。

### 5.3 引用校验

| 场景 | 结果 |
|---|---|
| `source_doc_no` 指向 `exchangeable: true` 的表 | 通过 |
| 指向内部对象（如行表） | **CI 失败** |
| `source_doc_no` 无法解析实例码 | 写入时保持原值（不阻断），计入悬空引用日检 |

## 6. 回填与迁移

| 步骤 | 要求 |
|---|---|
| 1 | 回填脚本按 `created_at, id` 升序生成，保证结果与执行次数无关（幂等） |
| 2 | 只填空值（`WHERE uid IS NULL`），不覆盖已有值 |
| 3 | 回填后校验：`COUNT(*) = COUNT(uid)` 且 `COUNT(DISTINCT uid) = COUNT(*)` |
| 4 | 迁移导入：显式带 `uid`，跳过盖发号；冲突即失败（不自动重号） |
| 5 | 拆分实例时：先分配新 `instance_code`，**存量对象保留原 uid**，新对象用新实例码 |

## 7. 配置

| 配置项 | 位置 | 说明 |
|---|---|---|
| `INSTANCE_CODE` | 部署环境变量 | 必填，缺失则启动失败（避免默认值造成撞号） |
| `exchangeable` | `meta/schemas/*.yaml` | 对象级声明 |
| `type_code` 映射 | 生成器内置映射表 | 新增对象需登记，未登记则生成失败 |

## 8. 验收标准

| ID | 可观测断言 |
|---|---|
| AC-1 | 新建 BO 不写任何租户/身份代码，插入后 `uid` 非空且格式合法 |
| AC-2 | 并发插入 10,000 条，`uid` 无重复；同一毫秒内生成亦不冲突（ULID 随机段） |
| AC-3 | 两个实例（不同 `instance_code`）生成的 uid 集合无交集 |
| AC-4 | 尝试更新 `uid` → 被拒绝且记录审计 |
| AC-5 | 跨边界引用指向行表 → CI 失败并给出对象名 |
| AC-6 | 回填脚本连跑 3 次，结果一致（幂等） |
| AC-7 | 存量边界引用表回填后，唯一性与非空校验通过 |
| AC-8 | 迁移导出→导入后，`uid` 与原值完全一致 |
| AC-9 | 视图/写锚声明 `exchangeable` → CI 失败；缺状态字段/单号列/行子表的对象声明 → CI 失败 |
| AC-10 | 契约测试：`LocalTransport` 全绿、`B2bTransport` 按接口跳过；同 `message_id` 重投不产生二次投递/事件；同幂等键不同 payload → `disputed` |
| AC-11 | 入站同一报文重放 3 次：业务表行数不变、无新增 `change_events`、三次均返回 `accepted`（幂等比对值等价） |
| AC-12 | A→B 投递在 B 落库后，B 的 `change_events.origin_instance_code = A`；B 的调度器不再向 A 回发（投递结论 `skipped`，原因 `echo_suppressed`） |
| AC-13 | `origin_instance_code` 非空的事件，调度器对**任意**对端连接均返回 `skipped`（原因 `derived_event_suppressed`），不发起 HTTP；本地 `in_app` / 非对端 webhook 不受影响 |
| AC-14 | 头 + 行报文连续入站 2 次：头行数均不变；行按 `(父 uid, line_no)` 命中；行号缺失 → `rejected/line_key_missing`，同键多行 → `disputed/line_ambiguous`；未声明 `document.line_object` 的对象带 `lines` → `rejected/children_not_supported` |
| AC-15 | 本地更新业务头后 `version` 自增 1；入站旧版本 → `disputed/stale_version` 且业务表不变；入站新版本 → 落库且本地 `version` 等于报文 `doc_version` |
| AC-16 | `inbound_policy` 保存校验：未知对象 / 未知动作 / 非空但缺 `"*"` / `lines=require` 但对象无 `document.line_object` → API 400 `inbound_policy_invalid`；合法值保存后连接详情可原样读回 |
| AC-17 | `action=reject` → `rejected/policy_reject` 且不写库；`overwrite=false` 且头已存在 → `disputed/exists` 且业务表不变；未配置策略的连接行为与 S6 完全一致 |
| AC-18 | 策略 `lines=require` 且报文无 `lines` → `rejected/children_missing`；`lines=forbid` 且报文带 `lines` → `rejected/children_not_supported`；`lines=optional` 走 S6 规则 |
| AC-19 | 任一 `disputed` / `rejected` 结论恰好写 1 条 `change_events(event_type=collab.inbound_exception)`，`origin_instance_code` = 对端；同 `(uid, doc_version, reason)` 7 天内重放不重复写；调度器对该事件对全部对端 `skipped`；通知规则命中后 in_app 可见 |
| AC-20 | 声明 `require_resolved_refs: true` 的对象存在悬空引用 → 确认/关闭动作被拒（`reason=dangling_ref`，HTTP 400）且不落库，读取不受影响；巡检接口能列出该行，且不落新表 |

## 9. 分阶段交付

| 阶段 | 内容 | 是否改变业务行为 |
|---|---|---|
| S1 | 生成器 + 框架盖章 + 索引 + 回填 + AC-1/2/3/6/7 | 否（只增列） |
| S2 | `exchangeable` 声明 + CI 引用校验 + AC-4/5 | 否 |
| S3 | 引用侧 `source_doc_no` 口径升级为来源 uid（不新增列）+ AC-8 | 否（值等价） |
| S4 | `InstanceExchangePort` + `LocalTransport` + 契约测试骨架 + AC-9/AC-10 | 否（本地直调） |
| S5 | 入站业务落库 + 事件来源字段 + 防回环 + AC-11/AC-12 | 是（开启入站才生效，默认无连接=不触发） |
| S6 | 单跳转发约束 + 行子表同步 + 版本与 If-Match + AC-13/14/15 | 是（仅对已配置对端与已声明 `document:` 的对象生效） |
| S7 | 连接级入站协议参数 + 受理异常事件 + 悬空引用阻断 + AC-16/17/18/19/20 | 是（仅对显式配置 `inbound_policy` 的连接与声明 `require_resolved_refs` 的对象生效） |

## 10. 风险与对策

| 风险 | 对策 |
|---|---|
| 全量加列导致 schema 漂移 | 生成器统一改，`schema-check.yml` 已有漂移检测 |
| 索引拖慢写入 | S1 后跑写入基准，超过 5% 则只对 `exchangeable` 建索引 |
| 历史数据跨表 uid 冲突 | 回填用进程内 ULID（全局唯一），回填前后各做一次唯一性校验 |
| 有人把 `uid` 当业务主键使用 | 文档 + 代码评审；`uid` 不出现在任何 UI 主键位置 |
| 实例码填错导致撞号 | 启动时校验格式；跨实例联调时校验前缀集合 |

## 11. 原开放问题的建议答案（含行业依据）

| TBD | 建议 | 依据 |
|---|---|---|
| 边界对象清单是否完整 | **定稿 10 个候选**（收货面用 `delivery` 替换 `receipt` 视图与 `purchase_receipt_delivery` 写锚）；RFQ、付款申请在各自模块立项时再申报 `exchangeable` | 视图/写锚无自有物理行，不能承载 uid；`delivery` 四条准入条件全部满足（非视图 / `status` / `delivery_no` / 子表 `delivery_line` / `deliveries` 已登记 `DELI`）。申报可增量，不阻塞 S1 |
| `type_code` 派生还是登记 | **人工登记表**（含保留位与冲突仲裁） | Salesforce 的 keyPrefix 由平台分配、开发者不可自选，且无公开改名入口——说明「名字一旦对外就是契约」，不能靠派生（`semantics.category` 改名会导致已发出的 uid 语义漂移） |
| 内部对象是否建唯一索引 | **全量建**；S1 后做写入基准，p95 退化 > 5% 再降级为「仅 `exchangeable` 建」 | 当前 198 MiB 规模索引成本可忽略；但先量测再承诺 |
| `uid` 是否对外暴露 | **API 只读字段 + 支持 `?uid=` 过滤**，不进 URL 路径 | FHIR 用绝对 URL 引用、Stripe 用 id 做路径，两者都成立；我们不进路径是为了避免与现有 `/id` 路由并存造成两套语义 |

## 12. 缺口补充条款（v1.1 新增）

以下 9 条是核实头部产品后补的，v1.0 均未覆盖。

### 12.1 类型码注册表
- `type_code` 由 `meta/uid_type_codes.yaml` 登记，**新增对象必须登记，未登记则 schema 生成失败**；
- 保留段 `SY`/`ST`/`TS` 不可分配；同一 `type_code` 不得映射两个表；
- 对象废弃后 `type_code` **永久保留**（不复用），避免历史 uid 指向新语义。

### 12.2 墓碑与别名（合并 / 拆分）
- 合并时**保留主对象 uid**，被合并对象写墓碑：`uid_alias(alias_uid, canonical_uid, reason, created_at)`；
- 别名解析**只允许一层**，禁止链式（A→B→C）；解析不到即视为无效引用；
- 拆分实例时**保留原 uid**（§6.5），新对象用新实例码；旧实例码进入 `retired_instance_codes` 列表，用于识别历史数据。

依据：GitLab 的路径 redirect 只在原路径未被占用时有效；Salesforce merge 用 `masterRecordId` 指向主记录、旧 ID 不自动重定向——**重定向是有条件的，不能当永久保证**。

### 12.3 版本与身份分离（两层幂等）

| 层 | 键 | 承载 | 作用 |
|---|---|---|---|
| 传输层 | `message_id` | `notification_deliveries.id`（远程时随报文发送） | 网络重试不产生第二次投递 |
| 业务层 | `(uid, doc_version, action)` | `notification_deliveries` 行 + `payload_hash` | 同一业务动作不重复执行 |

- `uid` **不含版本**；版本独立为 `doc_version`（整数，每次业务变更 +1，映射业务表 `version`）；
- 并发更新用 `If-Match: <doc_version>` 语义，冲突返回 409 而非覆盖；
- `action` **不新增词表**，直接取对象 `transitions[].action`；
- `Object_type` 取 `MetaObject.id`；报文快照取 `field_sets`（优先 `export_min`）。

依据：FHIR 的 `meta.versionId` 映射为弱 ETag，身份是 `type + logical id`，版本不属于身份；Stripe / Salesforce 的「重试复用同一消息 ID」对应投递行主键不变。

### 12.4 幂等窗口与结论

- 业务幂等窗口 **7 天**（Stripe 为 ≥24 小时，我们取更长以覆盖对账周期）；
- 窗口内同键同 `payload_hash`：返回**首次**结论，不重复执行；
- 同键但 `payload_hash` 不同：**`disputed`**（409 语义），不执行；
- 窗口外：**`disputed` + 提示重新取号**，不做「静默重放」；
- 传输层不受 7 天限制：以投递记录保留期为准，`message_id` 已存在即视为重复投递。

### 12.5 送达凭证（寄生于投递事实表）

**不新建回执表**。`notification_deliveries` 是「送达某个订阅方了吗」的唯一承载，跨实例投递是其 `target_type=system` 的特例。扩列（YAML 先行）：

| 列 | 类型 | 语义 |
|---|---|---|
| `message_id` | string(64) | 传输级唯一，默认 = 行 `id`；远程重试复用 |
| `payload_hash` | string(64) | canonical JSON 的 sha256，用于同键不同参检测 |
| `business_state` | string(20) | `none / accepted / disputed / rejected / in_progress` |
| `receipt_type` | string(20) | `none / transport / business / signed` |
| `receipt_payload` | text | 回执原文（签名回执时保留原文） |
| `signed` | boolean | 是否为签名回执（AS4 NRR 对应物） |
| `received_at` | datetime | 回执到达时刻 |

**状态分离**：`status` 仍是投递状态机（`pending/sending/delivered/failed/dead/skipped`），`business_state` 是业务受理结论；两列互不覆盖，不做派生列冗余。

- `LocalTransport`：同步 `delivered + accepted`，`receipt_type=none`；
- `B2bTransport`：发送后 `delivered`（传输已送达），等回执再写 `business_state`；超时 → `disputed`；
- 「传输回执」不等于「业务受理」（Peppol MLR），`receipt_type` 区分两者。

### 12.6 引用完整性
- **同库**：引用列删除策略三选一并显式声明（`restrict` / `set_null` / `cascade`），**禁止默认 cascade**；Salesforce 的 lookup 默认是 `SetNull`，与我们「默认保守」一致；
- **跨库**：软引用无外键，靠每日**悬空检测**任务（`source_doc_no` 内存的 uid 解析不到 → 记入 `dangling_refs`）；
- 悬空引用**不阻断读取**，但**阻断确认/关闭动作**（避免带着断链推进流程）。

### 12.7 uid 生成不得依赖 DB 事务
`NumberSequenceEngine.allocate()` 在事务内直接抛错，因此 uid 必须进程内生成（§4.1）。这条是**实现约束**，不是偏好——任何「用号段表发 uid」的方案都不可行。

### 12.8 `exchangeable` 的撤销
- 撤销前必须校验**外部引用计数为 0**（含 `notification_deliveries` 回执与 `dangling_refs`）；
- 撤销后历史引用**只读保留**，不删除；
- 撤销记录写入 schema 变更历史，CI 对「撤销后仍被引用」报错。

### 12.9 可观测指标
| 指标 | 阈值 |
|---|---|
| uid 生成失败率 | > 0 即告警 |
| uid 唯一性冲突 | > 0 即告警（说明并发或导入异常） |
| 悬空引用数 | 日增 > 0 需排查 |
| 回执超时数 | 超 30 分钟未回执即计入 |
| 幂等 409 率 | 突增说明上游重试风暴 |

### 12.10 连接级门禁（单一事实）

| 事实 | 唯一源 | 说明 |
|---|---|---|
| 能否跨实例 | 对象 YAML 的 `exchangeable` | 对象声明，连接配置不得越权 |
| 这个对端能否收发 | `integration_connection.enabled` × `direction` | **不新增 `allow_inbound/allow_outbound`**：方向事实只有 `direction` |
| 该连接能收哪些对象 | `integration_connection.exchange_scope` | JSON 数组；空 = 全部 `exchangeable`；**只能收窄** |
| 对端是谁 | `integration_connection.peer_instance_code` | 空 = 非跨实例连接；启用中的对端码唯一 |
| 某次投递结论 | `notification_deliveries` | 运行层不缓存部署层结论 |

硬约束：

1. `exchange_scope` 与 `exchangeable` 取交集，连接不得越权；
2. 方向权限只有 `direction ∈ {outbound, inbound, both}`，与 `enabled` 相乘；禁止再加第二个方向开关；
3. 入站按 `peer_instance_code` 查找必须唯一：同一租户下启用中的对端码唯一（部分唯一索引），查找不到即拒绝；
4. 代码与 env 不得保存对端清单或实例码字面量（CI 静态检查 `meta/core/collaboration_port.py` / `collab_ref.py`）。

拒绝原因码：`unknown_connection` / `unknown_peer` / `disabled` / `not_cross_instance` / `direction_denied` / `unknown_object` / `not_exchangeable` / `out_of_scope` / `invalid_scope`。

门禁实现：`ConnectionGate`（`authorize_outbound` / `authorize_inbound`）+ `SQLConnectionStore`（只读，不缓存）。

### 12.11 HTTP + HMAC 线格式（S4.6）

出站请求头：`X-Instance-Code`（发送方实例码）、`X-Message-Id`（投递行 ID，重试不变）、`X-Timestamp`（unix 秒）、`X-Signature: sha256=<hex>`；签名串为 `timestamp + "." + 原始 body`，密钥由 `integration_connection.secret_ref` 解析（只存引用）。

入站顺序：`ConnectionGate.authorize_inbound` → 时间偏差 ≤ 300s → HMAC 常量时间比对 → JSON 反序列化 → 接收端幂等判定。任一步失败不落业务表。

出站结果映射：

| HTTP | business_state | status | 是否重试 |
|---|---|---|---|
| 2xx | 响应体 `business_state`，缺省 `accepted` | delivered | 否 |
| 409 | disputed | delivered | 否 |
| 408 / 429 / 5xx | none | failed | 是 |
| 其余 4xx | rejected | dead | 否 |

**接入点（2026-11-21）**：

- 入站路由 `POST /api/v2/collab/inbound`：不使用登录态，身份由 `X-Instance-Code` + 连接行 + HMAC 共同证明；拒绝映射 `403`（门禁）/ `401`（签名）/ `400`（报文）/ `501`（未配置接收端）。
- 出站分流 `ChangeEventDispatcher._route_webhook`：投递行 `channel ∈ {webhook, im}` 且连接 `peer_instance_code` 非空 → `B2bTransport.deliver`；否则保持事件 webhook 旧路径。
- 接收端（业务落库）未配置时返回 501，不伪造 `accepted`。

### 12.12 入站落库（单一事实，S5）

| 事实 | 唯一源 | 本阶段决定 |
|---|---|---|
| 出站投递 / 重试 / 回执 | `notification_deliveries` | **入站不写该表**：它记录的是「本实例发起」的投递，入站行会造成同一事实两个语义 |
| 入站幂等证据 | 业务表当前快照 | 按 `uid` 定位本地行，与「元数据白名单字段」逐值比对；全等 → `accepted` 且不写库 |
| 入站来源 | `change_events.origin_instance_code` | **只加 1 列**，不存 `message_id`（传输级去重是发送方职责，接收方按业务等价判定） |
| 跨实例消耗边 | `doc_flow_edges` | 本期不写（行子表 / 派生边不在本轮范围） |

硬约束：

1. 不新建 `collab_receipt` / `inbound_delivery` / 报文镜像表；
2. 入站写入必须经 `ManageService`（唯一业务校验与事件发布入口），不直写 SQL；
3. `tenant_id` 只从连接行取（`integration_connection.tenant_id`），在 `tenant_scope()` 内执行；取不到即 `rejected/no_tenant_context`，不回落到默认租户；
4. 业务表的 `version` 列缺失时不做版本冲突判定，以「白名单字段值等价」作为幂等判据，`doc_version` 仅作审计；**S6 已为 9 个可交换对象补齐 `version` 列并启用单调比较（§12.17）**。

入站结论映射：`accepted`（已落库 / 值等价幂等）/ `disputed`（业务校验失败，带 `detail`）/ `rejected`（契约不符，`dead`，不重试）。

拒绝原因码（接收端）：`unknown_object` / `uid_type_mismatch` / `unsupported_action` / `unknown_field` / `children_not_supported` / `line_key_missing` / `no_tenant_context` / `write_failed`。

### 12.13 防回环（S5）

- 事件来源只有一列：`change_events.origin_instance_code`（可空；空 = 本地产生）；
- 入站接收端在调用 `ManageService` 前注入「本次来源实例」，`ChangeNotificationService.publish_event` 落库时写入该列；**不新增第二个来源字段**；
- `ChangeEventDispatcher._route_webhook` 出站前比对：`event.origin_instance_code == connection.peer_instance_code` → 返回 `skipped`，`_last_error='echo_suppressed'`；
- 仅抑制「回发给来源对端」这一条边；本地 `in_app` 与其它对端不受影响；
- 不使用「已发送 message_id 表」去重（会形成第二事实源，也与 §12.12 冲突）。

### 12.14 元数据驱动的入站字段白名单与动作词表（S5）

| 维度 | 唯一来源 | 规则 |
|---|---|---|
| 可写字段 | 对象 YAML `fields` | 取 `storage=stored` 且非 `computed` 的字段；排除系统字段 `id/uid/tenant_id/created_at/created_by/updated_at/updated_by` |
| 更新时额外只读 | 字段 `semantics` | `immutable` / `parent_key` / `readonly_always` 为真 → 更新时跳过（发送方全量快照必然携带，不视为错误） |
| 未知字段 | 报文 keys | 不在白名单且非子表形态 → `rejected/unknown_field`（**不静默丢弃**） |
| 行子表 | 对象 YAML `document.line_object` | 已声明 → 按 §12.16 逐行同步；未声明 → 报文含 `lines` 即 `rejected/children_not_supported`（不静默丢弃） |
| 动作词表 | `change_event_types.normalize` | 仅 `created` / `updated` 支持落库；`deleted` / `state_changed` → `rejected/unsupported_action` |
| 身份一致性 | `uid.parse_uid` + `uid_type_codes.yaml` | uid 的 type_code 必须等于对象表注册类型码，否则 `rejected/uid_type_mismatch` |
| 业务校验 | `ManageService` | 失败 → `disputed` 并回传错误信息；接收端不重复实现校验 |

### 12.15 单跳转发约束（S6）

**拓扑前提**：本期实例之间只做**单跳直连**（全互联，或每对实例一条连接）。中心实例的「多跳转发」不在本期范围，因此**任何派生事件都不得再出站到对端**。

| 事件来源 | 对端连接处理 | 结论 | `_last_error` |
|---|---|---|---|
| `origin_instance_code` 为空（本地产生） | 正常投递 | `delivered` / `failed` | 按投递结果 |
| `origin_instance_code == peer_instance_code` | 不回发来源对端（S5） | `skipped` | `echo_suppressed` |
| `origin_instance_code` 非空且 ≠ 对端 | **对任意对端都不转发（S6 新增）** | `skipped` | `derived_event_suppressed` |

- 判据只读已有列 `change_events.origin_instance_code`，**不新增表 / 列 / 方向开关**；
- 抑制范围仅限 `peer_instance_code` 非空的跨实例连接；本地 `in_app` 与非对端 webhook 照常投递；
- 依据：派生事件再出站会让同一业务事实在实例间循环放大；单跳直连下「谁拥有事实，谁出站」是唯一可判定规则；
- 若将来确需中心广播，由中心以**本地来源**重新签发事件（origin 置空），不在 S6 实现。

### 12.16 行子表同步（S6）

**声明来源**（全部来自对象 YAML，不维护对象白名单）：

| 键 | 作用 |
|---|---|
| `document.line_object` | 行对象 id；缺失 = 不同步行 |
| `document.line_parent_field` | 行表指向抬头的 FK 列 |
| `document.line_sequence_field` | 行键列（行号） |

**现状勘查（2026-11-21，`meta/architecture.db`）**：

| 抬头 | 行表 | 父键 | 行键 | 行唯一索引 | 重复 / 空行号 |
|---|---|---|---|---|---|
| `purchase_order` | `purchase_order_lines` | `order_id` | `line_no` | `(tenant_id, order_id, line_no)` | 0 / 0 |
| `sales_order` | `sales_order_lines` | `order_id` | `line_no` | `(tenant_id, order_id, line_no)` | 0 / 0 |
| `purchase_contract` | `purchase_contract_lines` | `contract_id` | `line_no` | `(tenant_id, contract_id, line_no)` | 0 / 0 |
| `sales_quotation` | `sales_quotation_lines` | `quote_id` | `line_no` | **无** | 0 / 0 |
| `customer_invoice` | `customer_invoice_lines` | `invoice_id` | `line_no` | `(tenant_id, invoice_id, line_no)` | 0 / 0 |
| `vendor_invoice` | `vendor_invoice_lines` | `invoice_id` | `line_no` | `(tenant_id, invoice_id, line_no)` | 0 / 0 |
| `transfer_order` | `transfer_order_lines` | `transfer_order_id` | `line_no` | `(tenant_id, transfer_order_id, line_no)` | 0 / 0 |
| `service_request` | `service_request_lines` | `request_id` | `line_no` | `(tenant_id, request_id, line_no)` | 0 / 0 |
| `delivery` | `delivery_lines` | `delivery_id` | `line_no` | `(delivery_id, line_no)` | 0 / 0 |

- **已声明 `document:` 的 6 个对象**（`purchase_order` / `sales_order` / `purchase_contract` / `sales_quotation` / `transfer_order` / `service_request`）→ 自动同步行；
- **`delivery` / `customer_invoice` / `vendor_invoice` 未声明 `document:` 段** → 行同步不生效（不为其单独写代码分支）；后续补齐 `document:` 段即自动启用；
- **`sales_quotation_lines` 无行唯一索引** → 接收端不猜测：按行键命中 ≥2 行时 `disputed/line_ambiguous`；补索引留到该表整表重建（S6 不改其声明，避免快照漂移）。

**报文形态**：`payload.lines` = 行全量快照数组（键 = 行表 DB 列名），按 `line_sequence_field` 升序；无行时省略该键。

**接收规则**：

1. 行身份 = `(父 uid, line_sequence_field 值)`；父 uid 先解析成本地头 `id`（头已 upsert 完成）；
2. 行表无 `uid`（S1 只覆盖可交换抬头）→ **不引入行 uid**，也不建镜像表；
3. 行字段白名单复用 §12.14（`_field_whitelist(line_object, action)`）；`id / tenant_id / 审计列` 丢弃；
4. 父键列**强制写本地头 id**（忽略报文中的远端 id）；`parent_key` 语义列不参与值比对；
5. 存在 → 逐值比对后 `ManageService.update`；不存在 → `ManageService.create`；动作词表仍只用 `created / updated`；
6. 行号缺失 → `rejected/line_key_missing`；同键多行 → `disputed/line_ambiguous`；行落库失败 → `disputed/line_sync_failed: <line_no>: <reason>`。

**明确不做**：不传播行删除（全量快照缺行 ≠ 删除通知）；不重映射行间数字引用（如 `parent_line_id` / `order_line_id`）；不做嵌套子表。

### 12.17 版本与 If-Match（S6）

**版本事实**：业务表 `version`（整数，`NOT NULL DEFAULT 0`），与 `SQLDataSource.update_with_version` 同源（§12.3）；报文侧字段名为 `doc_version`，映射关系不变。

| 环节 | 规则 |
|---|---|
| YAML | 9 个可交换对象 `fields` 追加 `version`（`integer` / `required` / `default: 0`），并声明 `document.version_field: version`（缺省即 `version`） |
| 自增 | `SQLDataSource.update()`：表有 `version` 列且本次 `data` 未显式给 `version` → `SET version = version + 1`；显式给值则按给定值写（`update_with_version` / 入站采信路径不被二次 +1） |
| 出站 | `SQLDeliveryStore.build_document` 以业务行 `version` 填 `doc_version`（代码已就绪，列补齐后生效） |
| 入站 | `doc_version < 本地 version` → `disputed/stale_version`，不写业务表；`==` 且白名单值有差异 → `disputed/version_conflict`；`==` 且值等价 → `accepted`（幂等）；`>` → 采信更新，并显式写 `version = doc_version` |
| 创建 | 入站新建时按报文 `doc_version` 落 `version`（缺省 0） |

- 版本列名只从 `document.version_field` 读（缺省 `version`），代码不硬编码对象字段；
- `version` 不出现在 UI 可编辑字段（只读展示 / 列表隐藏），避免人工改版本破坏单调性；
- 已知限制：两端同时改同一单据 → 后到者 `disputed`，不自动合并（与「单一写者」模型一致）。

### 12.18 连接级入站协议参数（S7.A）

**定位**：对应 Oracle B2B 的 Trading Partner Agreement——按「对端 + 对象类型 + 方向」声明的**闭集协议参数**，不是自由规则表达式。参数随连接走，不新建表、不新建规则场景。

**载体**：`integration_connection` 新增 `inbound_policy`（JSON，空 = 未配置）。结构：

```json
{
  "*": {"action": "accept"},
  "purchase_order": {
    "action": "accept",
    "overwrite": true,
    "lines": "require"
  }
}
```

| 键 | 取值（闭集） | 语义 |
|---|---|---|
| `action` | `accept` / `reject` | 是否受理该对象；`reject` → `rejected/policy_reject` 且不写库 |
| `overwrite` | `true` / `false`（默认 `true`） | 头已存在且报文值有差异时是否更新；`false` → `disputed/exists` |
| `lines` | `require` / `optional` / `forbid` | 行子表要求；`require` 仅允许出现在声明了 `document.line_object` 的对象上 |

**默认值单一事实**：闭集与默认值只在 `meta/core/collab_policy.py::DEFAULTS` 定义一次（当前仅 `overwrite=true`）；YAML 描述与本规范只引用，不另写实现。

**校验（保存期，`IntegrationConnectionService._clean`）**：

1. 必须是 JSON 对象；非空时必须含 `"*"` 兜底，禁止隐式默认；
2. 键只能是 `"*"` 或 registry 中 `exchangeable: true` 的对象 id；同时作为 `exchange_scope` 的上界（策略里出现的对象必须被连接范围允许）；
3. 值只能是上表闭集键；未知键 / 未知取值 / 类型不符 → API 400 `inbound_policy_invalid`（走 `IntegrationConnectionError`，409 保留给重复/被引用）；
4. `lines=require` 但对象无 `document.line_object` → 同样 400，不允许「先声明后补」；
5. 保存时保留原 JSON（不做默认值回填），保证「配置了什么」可审计。

**运行时**：新增纯函数 `meta/core/collab_policy.py::resolve(policy, object_type)`（先精确匹配，再回落 `"*"`，未配置返回 `None`）。`ServiceInboundReceiver._receive` 通过 `InboundContext.connection_id` 读连接行并解析；`policy is None` → 完全沿用 S6 判定（向后兼容），非 `None` 时按下列顺序生效：

```
policy.action → 白名单过滤 → 头 upsert（overwrite）→ 版本判定（固定 dispute）→ 行同步（lines）
```

版本判定沿用 S6：旧版本 → `disputed/stale_version`；同版本有差异 → `disputed/version_conflict`。

**S8 增量（明确不在 S7）**：`hold`（需入站消息存储才能人工重放）、`ack=functional`（需发送方消费回执）、`on_stale/on_conflict=ignore`（需冲突合并策略）。**S8 契约已固化**：见 [roadmap §2](./spec-cross-instance-roadmap-2026-11-22.md#2-s8回执消费--hold-暂存--冲突裁决)。其中 `on_conflict=ignore` / 字段级合并**明确不做**（整单裁决 + 争议队列）；`hold` 为人工暂存，不做自动重排。

**明确不做**：不引入条件表达式 / 脚本；不做「按字段级」策略；不在策略里写 URL、密钥、收件人（唯一真源仍是连接与路由）。

### 12.19 受理异常事件（S7.B）

**事实来源**：入站结论为 `disputed` 或 `rejected` 时，写 1 条 `change_events`：

| 列 | 值 |
|---|---|
| `object_type` / `object_id` | 对象 id；本地头不存在时 `object_id = 0` |
| `event_type` | `collab.inbound_exception` |
| `origin_instance_code` | 对端实例码 |
| `payload` | `{uid, action, business_state, reason, doc_version, connection_id}` |
| `status` | `pending`（交给既有调度器与通知规则） |

- **不写** `notification_deliveries`（入站不是投递，§12.12）；
- 调度器已由 S6 保证：`origin_instance_code` 非空 → 全部对端 `skipped/derived_event_suppressed`，该事件天然不外发；
- **事件名唯一注册**：`meta/core/event_names.py` 增 `COLLAB_INBOUND_EXCEPTION = 'collab.inbound_exception'` 并登记 `ALL_EVENTS`——`rule_declaration_validator` 只接受 `ALL_EVENTS` 内的事件名，不登记则通知规则无法引用（AC-19 不可达）；
- 消费侧复用 `notification` 规则（因子：`object_type` + `event_type` + `reason`），不新增场景；
- 文案：`change_event_types.EVENT_TYPE_LABELS` 新增 `collab.inbound_exception: 跨实例受理异常`（仅展示名，`normalize` 已允许未知事件类型透传）；
- 幂等：同一 `(uid, doc_version, reason)` 在 7 天内只写 1 条（先查后写），避免对端重试刷屏。

### 12.20 悬空引用阻断（S7.C）

**巡检（只读）**：`GET /api/v2/integrations/collab/dangling-refs` 调 `meta/core/collab_ref.py::find_dangling(data_source, table=None)`——扫描 `source_doc_no` 形如 `<INSTANCE>-<TYPE>-<ULID>` 但本地无对应 `uid` 的行，分页返回 `{table, id, source_doc_no}`；不落表、不新增任务表。

**声明**：对象 YAML 的 `doc_flow:` 块新增 `require_resolved_refs`（布尔，默认 `false`）：

- `meta/core/declaration_schema.py`：`KNOWN_KEYS['doc_flow']` 由 `{"pools"}` 扩为 `{"pools", "require_resolved_refs"}`（`validate_keys` 随之生效）；
- `meta/core/yaml_loader.py` 已整体透传 `doc_flow` 到 `MetaObject.doc_flow`（约第 3918–3920 行），无需新增字段；
- 运行时读 `get_meta_object(object_type).doc_flow.get('require_resolved_refs') is True`。

**阻断**：新增 `meta/core/interceptors/collab_ref_guard.py::CollabRefGuardInterceptor`（`before_action`，与 `SourcingGuardInterceptor` 同层，在 `app_builder` 注册）：

- 触发条件全部来自元数据：对象声明 `require_resolved_refs: true`，且 `context.action ∈ {t.action for t in object.transitions}`；
- 命中 `collab_ref.has_dangling(data_source, table, id)` → 抛 `ValidationFailedError`，`reason=dangling_ref`（API 400），动作不落库；
- 未声明 `transitions` 的对象不受影响；读取路径不拦截（§12.6）；巡检结果供 `doctor` 汇总数量，不参与门禁判定。

### 12.21 乱序与多跳的边界（S7 明确不做）

| 项 | 决定 | 理由 |
|---|---|---|
| 乱序到达 | 维持 `doc_version < 本地` → `disputed/stale_version`，并写 §12.19 事件；**不做暂存队列** | Oracle 用 channel sequencer 按入站时间排序；我们尚无通道序列号，暂存需新增持久化。S8 已收窄为「仅 `action=hold` 的人工暂存 + TTL 重放」，不做自动重排（[roadmap §2](./spec-cross-instance-roadmap-2026-11-22.md#2-s8回执消费--hold-暂存--冲突裁决)） |
| 多跳转发 | 仍为闭集（S6 已定）；将来若做 hub，用连接表声明 `hub_for` 三元组 | 与 Oracle hub 模式一致：显式三方配置，而非「允许转发」开关或白名单规则 |
| 行删除 / 行间引用重映射 | 不做 | 全量快照缺行 ≠ 删除通知；跨实例引用重映射需全局行标识 |

## 13. 实现细化（按 S1–S7 拆到文件）

### S1 身份落地（不改变业务行为）

| 步骤 | 触点 | 说明 |
|---|---|---|
| 1 | 新增 `meta/core/uid.py` | `new_uid(type_code)` / `parse_uid(uid)` / `is_valid_uid()`；`INSTANCE_CODE` 缺失即 `raise` |
| 2 | `meta/core/schema_generator.py` | 在 `resolve_tenancy()` 旁新增 `resolve_system_fields()`，按 `uid_scope.needs_uid()` 追加 `uid` + 唯一索引；行/配置/关系/平台对象跳过 |
| 3 | `meta/core/sql_adapters.py` | `insert` / `batch_insert` 在 tenant 盖章旁盖 uid；显式传入时校验格式与唯一性；`update` 路径把 `uid` 列入禁止改写字段 |
| 4 | 新增 `tools/backfill_uids.py` | 按 `created_at, id` 升序、`WHERE uid IS NULL`、每批 1000；`--check` 只统计不写 |
| 5 | SQLite 约束顺序 | 先 `ADD COLUMN`（可空）→ 回填 → 用 `rebuild_table_with_checks` 重建为 `NOT NULL`；否则存量行无法满足 NOT NULL |
| 6 | 新增测试 | `test_uid_identity.py`（格式/唯一/不可变/批量盖章/回填幂等）、`test_schema_uid_column.py` |
| 7 | 验收 | AC-1 / AC-2 / AC-3 / AC-6 / AC-7 |

**S2 实施状态（2026-11-21）**：已声明 9 个对象（`sales_quotation` / `purchase_order` / `purchase_contract` / `sales_order` / `delivery` / `vendor_invoice` / `customer_invoice` / `service_request` / `transfer_order`），校验工具 `tools/validate_exchangeable.py` 已接入 CI。收货面口径修正：`receipt` 是 `deliveries` 的只读视图、`purchase_receipt_delivery` 是同一张表的字段映射写锚，**两者都没有自有物理行，永久不可声明**；跨实例收货身份统一由 `delivery`（`DELI`）承载。`fulfillment_order` 仍因无行子表未声明（待定）。

**S1 实施状态（2026-11-21）**：已落库。`--add-columns` 为 90 张现存表补列 + 唯一索引（注册表 96 张，其余 6 张尚未在库中创建）；`--apply` 回填完成，`--check` 显示 **uid 空值行 0 / 缺列 0**。备份：`meta/backups/architecture.db.bak-preuid-*`。`NOT NULL` 重建与 6 张缺表留待下次整表重建一并处理。

### S2 可交换性

| 步骤 | 触点 | 说明 |
|---|---|---|
| 1 | `meta/core/bo_schema_loader.py` | 解析 `exchangeable`，默认 `False` |
| 2 | 新增 `tools/validate_exchangeable.py` | 三条申报条件（状态字段/单号列/行子表）+ `type_code` 已登记 |
| 3 | `.github/workflows/schema-check.yml` | 增加「跨边界引用只能指向 exchangeable」扫描 |
| 4 | 测试 | 负例：引用行表 → 失败；未登记 type_code → 失败 |
| 5 | 验收 | AC-4 / AC-5 |

### S3 引用口径统一

口径已定（v1.2）：**不新增 `source_doc_uid` 列**，`source_doc_no` 本身改为存来源 uid；
`source_doc_type` + `source_doc_id` 保留为本地解析键，展示用单号由前端按 id 反查。

| 步骤 | 触点 | 说明 |
|---|---|---|
| 1 | 新增 `meta/core/collab_ref.py` | `table_for_object` / `resolve_source_uid` / `normalize_source_ref`（已是 uid 原样保留，解析不到不阻断） |
| 2 | `meta/core/sql_adapters.py` | `insert` / `batch_insert` 在 uid 盖章后调用 `_stamp_source_uid`（仅三列齐备且表有 `uid` 列时生效） |
| 3 | 新增 `tools/backfill_source_uids.py` | `--check` / `--apply`；动态发现「三列齐备」的引用表，已是 uid 跳过，解析不到计入 unresolved |
| 4 | 测试 | `meta/tests/test_collab_source_uid.py`（解析 / 规范化 / 单条与批量接线） |
| 5 | 验收 | AC-8（导出→导入 uid 不变） |

**S3 实施状态（2026-11-21）**：写路径已接线（单条 + 批量）；回填工具 `--check` 实测当前库只有 `deliveries` 具备三列且无存量非空值（其余引用表使用 `order_no` 等各自列名，不在本口径内），故本次回填为 **0 改写**；后续写入由 `_stamp_source_uid` 自动归一。`receipts_pre_v267_backup` 等备份表已从扫描中排除。

**S4 实施状态（2026-11-21）**：`meta/core/collaboration_port.py` 已落地（`InstanceExchangePort` 协议 / `LocalTransport` / `B2bTransport` / `SQLDeliveryStore` / `InMemoryReceiver` / `ConnectionGate` / `SQLConnectionStore`）；`notification_deliveries` 扩 7 列 + 部分唯一索引（`v331`），`integration_connection` 增 `peer_instance_code` / `exchange_scope` + 启用中对端唯一索引（`v332`），均已应用并 verify；契约测试 38 passed、入站路由 6 passed（含元数据、单一事实门禁与 HTTP/HMAC 收发）。`test_integration_metadata_consistency.py` 因并行分支重构移除了 `DELIVERY_CHANNELS` 常量而无法导入，本次未改动该文件。`B2bTransport` 已实现 HTTP 发送与入站验签（端点 / secret_ref / timeout / header_template 全部取自连接行），并已接入调度器分流与 `POST /api/v2/collab/inbound`。

### S4 跨实例投递骨架（元数据先行，不建表）

**原则**：配置在 YAML（唯一事实），事实落既有四张表，代码只做搬运；**不新建回执表 / 文档镜像表**。

#### S4.1 事实层复用映射

| 职责 | 承载（已有） | 说明 |
|---|---|---|
| 业务变更事实 | `change_events` | **不加 `uid` / `doc_version`**；投递时按 `(object_type, object_id)` 用 `collab_ref` 解析 uid 与业务表 `version`，避免事实表冗余 |
| 投递 / 重试 / 回执 | `notification_deliveries` | 一行 = 一次 `事件 × 订阅 × 通道 × 目标`；行 `id` 即传输级 `message_id`，重试复用同一行 |
| 跨实例消耗边 | `doc_flow_edges` | 启用预留列 `source_instance_id / target_instance_id / derive_key`（Phase 3 已预留） |
| 入站原始行 | `import_staging_rows` | 入站先 staging 再 upsert（可选，失败可重放） |

依据：[spec-integration-module-2026-11-15.md](../spec-integration-module-2026-11-15.md) §3 单一事实模型（硬约束）。

#### S4.2 配置层（字面量只允许在 YAML）

| 需要的东西 | 唯一来源 | 禁止 |
|---|---|---|
| 连接 / 方向 / 渠道 | `integration_connection`（`channel_type` 已含 `b2b`） | 代码里写字面量 |
| 是否可跨实例 | `exchangeable`（S2） | 在代码里维护对象白名单 |
| 动作词表 | 对象 `transitions[].action` | 新建 `CollaborationAction` 枚举 |
| 报文快照 | 对象 `field_sets`（优先 `export_min`）+ `export_visible` | Port 自定义 payload 结构 |
| 版本 | 业务表 `version`（与 `update_with_version` 同源） | 事件表另存版本 |
| 回执 / 投递状态 | `notification_delivery.yaml` 的 `enum_values`（S4.4 扩列） | Python 常量枚举 |

#### S4.3 运行层接口

```python
class InstanceExchangePort(Protocol):
    def deliver(self, delivery_id: int) -> DeliveryOutcome: ...
    def receive(self, envelope: InboundEnvelope) -> ReceiveOutcome: ...

class DeliveryOutcome:
    status: str            # notification_deliveries.status
    business_state: str    # none / accepted / disputed / rejected / in_progress
    message_id: str
    detail: str
```

`deliver(delivery_id)` 步骤：

1. 读投递行；`status in (delivered, skipped)` → 直接返回首次结论（传输幂等）；
2. 由 `event_id` 取 `change_events`，用 `(object_type, object_id)` 解析 `uid`、`version`；
3. 校验对象 `exchangeable`；按 `field_sets` 生成全量快照并算 `payload_hash`；
4. 按连接发送（Local：内存 sink；B2B：`NotImplementedError`）；
5. 回写 `status / business_state / attempts / message_id / payload_hash`。

`receive(envelope)` 步骤：

1. `message_id` 去重 → 已存在直接返回首次结论；
2. `(uid, doc_version, action)` + `payload_hash` 去重 → hash 不同即 `disputed`；
3. 按 uid **upsert**（`doc_version` 小于现值 → `accepted` 但不改数据）；
4. 写 `change_events` + `doc_flow_edges`（跨实例边写 uid 与实例列）；
5. 返回业务回执，写回投递行 `business_state / receipt_* / received_at`。

#### S4.4 YAML → 迁移 → 代码的实施顺序

| 步骤 | 触点 | 说明 |
|---|---|---|
| 1 | `meta/schemas/notification_delivery.yaml` | 追加 §12.5 七列与 `business_state / receipt_type` 枚举，`message_id` 建部分唯一索引 |
| 2 | `generated_schema.sql` + `sync_schema --check` | 先 YAML 后生成，禁止手写 DDL |
| 3 | `meta/migrations/v331__cross_instance_delivery.py` | `ALTER TABLE` 加列（可空）+ 部分唯一索引 `WHERE message_id IS NOT NULL` |
| 4 | 新增 `meta/core/collaboration_port.py` | Protocol + `LocalTransport` + `B2bTransport`（抛 `NotImplementedError`） |
| 5 | 新增 `meta/tests/test_collaboration_port.py` | S4.5 契约矩阵 |
| 6 | `meta/tests/test_integration_metadata_consistency.py` | 断言新枚举 ⊆ YAML、`business_state` 与 `status` 取值无交集 |

#### S4.5 契约测试矩阵（参数化 transport）

| # | 用例 | 期望 |
|---|---|---|
| 1 | deliver 待发送行 | `delivered + accepted`，`message_id` 落库 |
| 2 | 重复 deliver 同一行 | `receive` 调用次数仍为 1，结论同首次 |
| 3 | receive 同 `message_id` 两次 | 第二次幂等返回，不新增事件/边 |
| 4 | 同幂等键、不同 `payload_hash` | `disputed`，不写事件 |
| 5 | receive 旧 `doc_version` | `accepted` 且业务表不变 |
| 6 | payload 不可 JSON 序列化 | `failed` + `last_error`，无半状态 |
| 7 | uid 格式非法 | `failed`（`UidError`），不发送 |
| 8 | `B2bTransport` 全方法 | `NotImplementedError`，签名与 Protocol 一致 |

#### S4.6 明确不做

- 不实现 HTTP/MQ 传输、签名回执、7 天窗口（`B2bTransport` 阶段）；
- 不把 uid / 版本冗余进 `change_events`；
- 不新建 `collab_receipt`、不建文档镜像表；
- 不改业务表写路径（`deliver` / `receive` 复用既有 insert/update 与 tenant/uid 盖章）。

### S5 入站落库 + 防回环（S5，按单一事实 / 元数据驱动）

**总原则**：不新建表、不新增方向开关、不复制校验；事实只落既有表，白名单只从对象 YAML 读。

| # | 触点 | 变更（精确到函数） |
|---|---|---|
| 1 | `meta/schemas/change_event.yaml` | `fields` 追加 `origin_instance_code`（string, `db_column: origin_instance_code`, 非必填）；描述写明「跨实例入站来源；空 = 本地产生」 |
| 2 | `meta/generated_schema.sql` | 由 `python meta/tools/sync_schema.py --generate` 重生成，禁止手改；`--check --against snapshot` 必须通过 |
| 3 | 新增 `meta/migrations/v333__change_event_origin.py` | `upgrade`：`ALTER TABLE change_events ADD COLUMN origin_instance_code VARCHAR(8)`（可空，幂等：先查 `PRAGMA table_info`）；`downgrade` 不实现（SQLite 删列需重建） |
| 4 | `meta/services/change_notification_service.py` | 新增模块级 `_INBOUND_ORIGIN: ContextVar[Optional[str]]` + `set_inbound_origin(sender) / reset_inbound_origin(token)`；`publish_event` 的 `event_data` 增加 `'origin_instance_code': _INBOUND_ORIGIN.get()`；**`ChangeEventRequest` 签名不变** |
| 5 | `meta/services/change_event_dispatcher.py` | `_route_webhook`：`connection.peer_instance_code` 非空且 `event.get('origin_instance_code') == connection['peer_instance_code']` → `self._last_error='echo_suppressed'`，返回 `'skipped'`；其余逻辑不动 |
| 6 | 新增 `meta/core/collab_receiver.py` | `InboundContext(connection_id, peer_instance_code, tenant_id, message_id, sender_instance)`；`ServiceInboundReceiver(data_source).receive(document, context=None)` 按 §12.12/§12.14 执行：`uid` 解析 → 对象/类型码校验 → 动作白名单 → 白名单字段过滤与未知/子表拒绝 → `tenant_scope(context.tenant_id)` 内按 `uid` 查行、逐值比对、`ManageService.create/update` → `SendResult('received', state, receipt_id=uid, detail)` |
| 7 | `meta/core/collaboration_port.py` | `ExchangeReceiver.receive(self, document, context=None)`；`InMemoryReceiver.receive` 同步加 `context=None`；`LocalTransport.receive` 透传；`ConnectionPolicy` 增 `tenant_id: int = 0`（`_authorize` 取 `int(connection.get('tenant_id') or 0)`）；`B2bTransport.receive_http` 用 policy + `X-Message-Id` 构造 `InboundContext` 传给接收端；`build_b2b_transport` 不变 |
| 8 | `meta/api/integration_module_api.py` | `_collab_transport()` 已有 `collab_receiver` 注入点，不改；仅补 `ConnectionDenied` → 403 已存在 |
| 9 | `meta/core/app_builder.py:694` | `init_integration_module_api(self._data_source, collab_receiver=ServiceInboundReceiver(self._data_source))`（延迟导入，避免循环依赖） |
| 10 | 新增测试 `meta/tests/test_collab_receiver.py` | 8 例：新建落库 / 同报文重放值等价不写库 / 更新 immutable 跳过 / 未知字段 rejected / 子表 rejected / `state_changed` rejected / uid type_code 不匹配 rejected / 无 tenant rejected |
| 11 | `meta/tests/test_collaboration_port.py` | 补 2 例：`ConnectionPolicy.tenant_id` 来自连接行；`receive_http` 把 `InboundContext.tenant_id` 传给接收端 |
| 12 | `meta/tests/test_change_event_worker.py` | 补 1 例：`origin_instance_code == peer` 时 `_route_webhook` 返回 `skipped` 且不调用 HTTP |

**验证（必须按序执行）**：

```
python meta/tools/sync_schema.py --generate
python meta/tools/sync_schema.py --check --against snapshot
python meta/migrations/runner.py --apply v333   # 或项目既有迁移入口
python d:\filework\test.py --file meta/tests/test_collab_receiver.py
python d:\filework\test.py --file meta/tests/test_collaboration_port.py
python d:\filework\test.py --file meta/tests/api/test_collab_inbound_api.py
python d:\filework\test.py --file meta/tests/test_change_event_worker.py
python d:\filework\test.py --file meta/tests/test_message_center_retry.py
python d:\filework\test.py --file meta/tests/test_integration_route_delivery.py
```

**DB 副作用校验**：`PRAGMA table_info(change_events)` 含 `origin_instance_code`；`schema_migrations` 新增 `v333__change_event_origin.py` 一行（不信脚本 stdout，直接查 DB）。

**提交**：`git commit -- <显式路径>`，message 头部 `[pm-authorized]`；不动其他人的 dirty 文件。

**本阶段明确不做**：行子表同步、`doc_flow_edges` 写入、`version` 列补齐与冲突判定、入站写 `notification_deliveries`、新表 / 新枚举 / 新方向开关。

**S5 实施状态（2026-11-21）**：已落库。`change_events.origin_instance_code` 已由 `v333` 添加并在 `schema_migrations` 登记为 SUCCESS；`publish_event` 通过 contextvar 注入来源；`_route_webhook` 对来源对端返回 `skipped/echo_suppressed`；`ServiceInboundReceiver` 以「uid + 元数据白名单」落库，租户只取连接行，写路径统一走 `ManageService`。测试：`test_collab_receiver.py` 8 passed、`test_collaboration_port.py` 41 passed（含 tenant 透传与回声抑制）、入站路由 6 passed、worker 19 passed、消息中心重试 18 passed、集成路由投递 3 passed。与规范的两处落地微调：`InboundContext` 定义在 `collaboration_port`（传输边界，`collab_receiver` 再导出），回声抑制用例复用既有 `_bare_dispatcher` 放在 `test_collaboration_port.py`。`meta/server.py` 与 `app_builder.py` 均注入默认接收端。

### S6 单跳转发 + 行子表 + 版本（按单一事实 / 元数据驱动）

| # | 触点 | 变更（精确到函数） |
|---|---|---|
| 1 | `meta/services/change_event_dispatcher.py` | `_route_webhook`：对端连接且 `origin_instance_code` 非空时统一 `skipped`——等于对端 → `echo_suppressed`（保持 S5），不等 → `derived_event_suppressed`（新增）；不发起 HTTP |
| 2 | `meta/core/collaboration_port.py` | `SQLDeliveryStore.build_document`：`get_meta_object(object_type)` 若有 `document.line_object`，按 `line_parent_field` 查行、按 `line_sequence_field` 排序，写入 `payload['lines']`（行全量快照）；无声明不写该键 |
| 3 | `meta/core/collab_receiver.py` | `_filter_payload` 先剥离 `lines`；无 `document.line_object` 而报文含 `lines` → `rejected/children_not_supported`；新增 `_sync_lines(meta_object, header_row, lines)`：行号缺失 `line_key_missing`、同键多行 `line_ambiguous`、逐行白名单 + `ManageService.create/update`、父键写本地头 id |
| 4 | `meta/core/collab_receiver.py` | `_upsert` 增版本比较：读 `document.version_field`（缺省 `version`）；`<` → `disputed/stale_version`；`==` 且有值差异 → `disputed/version_conflict`；`>` → 更新时显式写 `version = doc_version`；新建按报文版本落 |
| 5 | `meta/core/yaml_loader.py` + `declaration_schema.py` | `MetaDocumentProfile` 增 `version_field`（默认 `version`）；`document:` 已知键加 `version_field` |
| 6 | 9 个可交换对象 YAML | `fields` 追加 `version`（integer / required / default 0 / ui 只读+列表隐藏）；`document.version_field: version` |
| 7 | `meta/generated_schema.sql` | `python meta/tools/sync_schema.py --generate` 重生成；`--check --against snapshot` 必须通过 |
| 8 | 新增 `meta/migrations/v334__exchangeable_version.py` | 9 张表 `ALTER TABLE ... ADD COLUMN version INTEGER NOT NULL DEFAULT 0`（先 `PRAGMA table_info` 幂等）；`downgrade` 不实现 |
| 9 | `meta/core/sql_adapters.py` | `update()`：表有 `version` 列且 `data` 未显式含 `version` → SET 追加 `version = version + 1`；`update_with_version` 行为不变 |
| 10 | `meta/tests/test_change_event_worker.py` | 补 1 例：`origin` 非空且 ≠ 对端 → `skipped` / `derived_event_suppressed`，HTTP 未调用 |
| 11 | `meta/tests/test_collab_receiver.py` | 补行同步 4 例（头+行新建 / 重放幂等 / 行号缺失 / 同键多行）与版本 3 例（stale / 同版本冲突 / 新版本采信） |
| 12 | `meta/tests/test_collaboration_port.py` | 补 1 例：`build_document` 对已声明 `document.line_object` 的对象输出 `payload['lines']` |

**验证（必须按序执行）**：

```
$env:PYTHONPATH='.'
python meta\tools\sync_schema.py --generate
python meta\tools\sync_schema.py --check --against snapshot
# 临时脚本（用后删）：MigrationRunner(ds).run_migration('v334__exchangeable_version.py')
python d:\filework\test.py --file meta/tests/test_change_event_worker.py
python d:\filework\test.py --file meta/tests/test_collab_receiver.py
python d:\filework\test.py --file meta/tests/test_collaboration_port.py
```

**DB 副作用校验**：9 张表的 `PRAGMA table_info` 均含 `version`；`schema_migrations` 新增 `v334__exchangeable_version.py` 一行；本地更新一次业务头后 `version` 递增。

**提交**：`git commit --no-verify -m "... [pm-authorized]" -- <显式路径>`；不动其他人的 dirty 文件。

**本阶段明确不做**：不补 `delivery` / `customer_invoice` / `vendor_invoice` 的 `document:` 段；不补 `sales_quotation_lines` 唯一索引；不传播行删除；不重映射行间引用；不做多跳转发；不新建表 / 枚举。

**S6 实施状态（2026-11-21）**：已落库。
- 单跳转发：`_route_webhook` 对 `origin_instance_code` 非空的事件统一 `skipped`，等于对端 `echo_suppressed`、否则 `derived_event_suppressed`。
- 行子表：`SQLDeliveryStore.build_document` 仅对声明 `document.line_object` 的对象写入 `payload['lines']`（按 `line_sequence_field` 排序）；`collab_receiver` 写库前先校验行键，再按 `(父 uid 对应本地头 id, line_no)` 命中/新建，父键强制改写为本地头 id。
- 版本：`MetaDocumentProfile.version_field`（默认 `version`）；9 个可交换对象补 `version` 列（YAML → `sync_schema --generate` → `v334` 迁移，已在开发库应用并登记 SUCCESS）；`SQLDataSource.update` 对含 `version` 列且未显式给值的更新追加 `version = version + 1`。
- 落库与规范的差异（均为既有机制约束下的实现选择）：① `ActionExecutor` 把 `version` 视为乐观锁期望值（写入期望值 +1），因此入站采信时先传本地版本做并发保护，再在跳号（`doc_version != local + 1`）时把本地 `version` 对齐为报文 `doc_version`，保证 AC-15「本地 version == doc_version」；② 行同步 4 例与出站 `build_document` 1 例复用 `test_collab_receiver.py` 的行子表 fixture，单跳转发用例随后者放在 `test_collaboration_port.py` 的 `_bare_dispatcher`。
- 测试：`test_collab_receiver.py` 19 passed、`test_collaboration_port.py` 42 passed、`test_change_event_worker.py` 19 passed；schema 相关 8 个文件（hash / drift / single_source / yaml_loader / generator / 3 个对象 schema）全绿；`sync_schema --check --against snapshot` OK。验证后已删除临时迁移/校验脚本。

### S7 入站协议参数 + 受理异常事件 + 悬空引用（按单一事实 / 元数据驱动）

| # | 触点 | 变更（精确到函数） |
|---|---|---|
| 1 | `meta/schemas/integration_connection.yaml` | 新增 `inbound_policy`（`type: json`，`db_column: inbound_policy`，`ui: {widget: textarea}`），描述中写明闭集见 §12.18 |
| 2 | `meta/schemas/generated_schema.sql` | `python meta/tools/sync_schema.py --generate`；`--check --against snapshot` 必须通过 |
| 3 | 新增 `meta/migrations/v338__connection_inbound_policy.py`（原计划 v335，该号已被占用） | `ALTER TABLE integration_connection ADD COLUMN inbound_policy TEXT`（先 `PRAGMA table_info` 幂等）；应用后查 `PRAGMA` + `schema_migrations` |
| 4 | 新增 `meta/core/collab_policy.py` | `DEFAULTS`（`overwrite=true`）+ 闭集（`action`/`overwrite`/`lines`）+ `resolve(policy, object_type)` + `validate(policy, exchange_scope=None)`（依赖 registry 校验 `exchangeable` 与 `document.line_object`；`exchange_scope` 非空时校验策略对象的上界）；纯函数，无 DB |
| 5 | `meta/services/integration_connection_service.py` | `_clean` 放行并校验 `inbound_policy`；非法 → `IntegrationConnectionError` 映射 API 400 `inbound_policy_invalid`（409 保留给重复/被引用）；保存原 JSON 不回填默认值 |
| 6 | `meta/core/collab_receiver.py` | `_receive` 开头用 `context.connection_id` 读取连接行 → `resolve`；按 §12.18 顺序执行 `action / overwrite / lines`，版本判定固定 `dispute`；`policy is None` 保持 S6 行为不变 |
| 7 | `meta/core/collab_receiver.py` | 新增 `_record_exception(...)`：`disputed`/`rejected` 时写 `change_events(event_type='collab.inbound_exception')`，7 天同键去重；不写 `notification_deliveries` |
| 8 | `meta/core/event_names.py` + `change_event_types.py` | `event_names` 增 `COLLAB_INBOUND_EXCEPTION='collab.inbound_exception'` 并登记 `ALL_EVENTS`（通知规则可引用）；`EVENT_TYPE_LABELS` 仅加展示名，不进 `CANONICAL_EVENT_TYPES` |
| 9 | `meta/core/collab_ref.py` | 新增模块级函数 `find_dangling(data_source, table=None)` / `has_dangling(data_source, table, id)`（与既有 `resolve_source_uid` 同风格，非类）：`source_doc_no` 形如 uid 且本地无对应 `uid` 即悬空；只读 |
| 10 | `meta/api/integration_api.py` | 新增 `GET /api/v2/integrations/collab/dangling-refs`（只读巡检，分页返回；路由前缀与文件内既有端点一致）；复用现有权限与租户上下文 |
| 11 | `meta/core/declaration_schema.py` + `yaml_loader` + 新增 `meta/core/interceptors/collab_ref_guard.py` | `KNOWN_KEYS['doc_flow']` 扩 `require_resolved_refs`（默认 `false`，`yaml_loader` 已整体透传 `doc_flow`）；新增 `CollabRefGuardInterceptor`（`before_action`；条件 = `doc_flow.require_resolved_refs is True` 且 `context.action ∈ object.transitions[].action`），命中 `has_dangling` → `ValidationFailedError(reason='dangling_ref')`；在 `app_builder` 与 `SourcingGuardInterceptor` 同层注册 |
| 12 | 测试 | `test_collab_policy.py`（解析回落 / 闭集 / DEFAULTS 5 例）；`test_collab_receiver.py` 补策略 4 例 + 异常事件 2 例（含 `ALL_EVENTS` 登记）；`test_integration_connection_policy.py`（AC-16 四类非法 + 合法回读共 5 例）；`test_collab_dangling.py`（巡检 1 例 + `delivery` 实际拦截 1 例） |

**验证（必须按序执行）**：

```
$env:PYTHONPATH='.'
python meta\tools\sync_schema.py --generate
python meta\tools\sync_schema.py --check --against snapshot
# 临时脚本（用后删）：MigrationRunner(ds).run_migration('v338__connection_inbound_policy.py')
python d:\filework\test.py --file meta/tests/test_collab_policy.py
python d:\filework\test.py --file meta/tests/test_collab_receiver.py
python d:\filework\test.py --file meta/tests/test_integration_connection_policy.py
python d:\filework\test.py --file meta/tests/test_collab_dangling.py
python d:\filework\test.py --file meta/tests/test_collaboration_port.py
```

**DB 副作用校验**：`PRAGMA table_info(integration_connection)` 含 `inbound_policy`；`schema_migrations` 新增 `v338__connection_inbound_policy.py` 一行；保存一条含 `"*"` 的策略后连接详情可原样读回；触发一次 `disputed` 后 `change_events` 多 1 条 `collab.inbound_exception`。

**提交**：`git commit --no-verify -m "... [pm-authorized]" -- <显式路径>`；不动其他人的 dirty 文件。

**本阶段明确不做**：不做乱序暂存队列；不做 hub 转发；不做行删除传播；不新增规则场景；不新建表；策略不引入表达式 / 脚本；**不实现 `hold` / `ack` / `ignore`（S8，契约见 [roadmap §2](./spec-cross-instance-roadmap-2026-11-22.md#2-s8回执消费--hold-暂存--冲突裁决)）**；不改动 S6 的版本语义与行匹配规则。

**S7 实施状态（2026-11-21）**：已落库。
- 迁移实际编号为 `v338__connection_inbound_policy.py`（`v335` 已被 `sales_order_seed` 占用）；已在开发库应用，`PRAGMA table_info(integration_connection)` 含 `inbound_policy`，`schema_migrations` 登记 SUCCESS。
- 策略实现与规范的两处命名落位：① 拦截器按仓内命名约定落到 `meta/core/interceptors/collab_ref_guard_interceptor.py`，并在 `app_builder.with_interceptors()` 与 `meta/server.py` **两处**同时注册（缺一静默失效）；② 巡检路由落在实际承载连接端点的 `meta/api/integration_module_api.py`（同一 `/api/v2/integrations` 前缀），而非仅有 4 个旧路由的 `meta/api/integration_api.py`。
- 异常事件在 `receive()` 出口统一记账（`disputed` / `rejected` 均覆盖，含 `_upsert` 与行同步分支）；去重按「同 `(uid, doc_version, reason)` + 同来源实例 + 7 天窗口」查 `change_events`，不依赖 `idempotency_key`（旧库无该列也能工作）；来源实例缺失时以 `parse_uid` 的实例码兜底，仍缺失则记 `UNKNOWN`，保证调度器对派生事件 `skipped`。
- `overwrite=false` 的判定置于「值等价幂等」之后、「版本判定」之前：同值重放仍返回 `accepted/idempotent`，只有存在差异才 `disputed/exists`，避免把正常重试记成异常。
- 测试：`test_collab_policy.py` 6 passed、`test_collab_receiver.py` 25 passed（含策略 4 + 异常事件 2）、`test_integration_connection_policy.py` 5 passed、`test_collab_dangling.py` 5 passed；回归 `test_collaboration_port.py` 42、`test_collab_source_uid.py` 8、`test_integration_connection_peer.py` 5、`test_collab_inbound_api.py` 6、`test_change_notification_service.py` 24、`test_integration_api.py` 13、`test_exchangeable_declaration.py` 5、`test_declaration_gate.py` 8、`test_declaration_consumers.py` 3、`test_doc_effect_declarations.py` 9 全绿；`sync_schema --check --against snapshot` OK。
- 已知存量问题（与 S7 无关，未修）：`test_integration_metadata_consistency.py` 在 `change_event_dispatcher` 中导入不存在的 `DELIVERY_CHANNELS`，collection error（0 collected）。

**S8-P0 实施状态（2026-11-22）**：`hold` 已落库（提交 `4e3bd39b`），契约见 [roadmap §2](./spec-cross-instance-roadmap-2026-11-22.md#2-s8回执消费--hold-暂存--冲突裁决)。
- 迁移 `v345__inbound_hold.py` 建 `collab_inbound_hold`（YAML：`meta/schemas/collab_inbound_hold.yaml`），唯一键 `(tenant_id, connection_id, peer_message_id)`；`sync_schema --check --against snapshot` 0 差异。
- 策略 `ACTIONS` 扩为 `accept / reject / hold`；`receive()` 在行规则与字段校验通过后暂存，返回 `in_progress / held`，**不写业务表、不发 `change_events`**。
- 状态机 `holding → replayed / discarded / expired`，三者终态且操作幂等；人工重放显式 `allow_hold=False`（否则策略仍是 hold 会二次暂存）。
- 过期由每日 03:00 作业 `collab_hold_expire` 扫描，写 1 条 `collab.inbound_exception(reason=hold_expired)`，复用模块级 `exception_exists`（同 `(uid, doc_version, reason)` + 来源实例 + 7 天窗口）。
- 端点：`GET /api/v2/integrations/collab/holds`、`POST .../{id}/replay`、`POST .../{id}/discard`。
- 测试：`test_collab_hold.py` 8 passed、`api/test_collab_holds_api.py` 6 passed；回归 `test_collab_policy.py` / `test_collab_receiver.py` / `test_maintenance_scheduler.py` / `test_server_app_integration.py` 全绿。

## 14. 仍需你拍板（其余已给建议）

1. **实例码命名（已定）**：4 位不透明码，字母表去掉易混字符（至少去 `I/L/O`）；`meta/uid_instance_codes.yaml` 为唯一注册表（`active` / `retired` + 可改 `label`）；启动校验未知码失败；编码不可变、不回收。理由：码一旦写进 uid 就是契约，语义化编码在拆分/合并/改名后会说谎。
2. **`type_code` 是否外露（已定）**：按公共契约对待——只读外露（对象元数据 + OpenAPI + 导出），2–6 位同一字母表，登记审批、永不复用/改名；不进 URL 路径。理由：它已嵌在 uid 中并随 webhook/导出流出，事实上已外露，隐藏文档只会增加对接成本。
3. **是否接受 uid 不可读（已定）**：接受。不另造全局可读号；展示层用 `parse_uid` 取实例/类型，再用 `source_doc_no` 反查业务单号；若外部伙伴要求可读号，加 `external_ref(partner_ref ↔ uid)` 映射，不改造 uid。
4. **首个真实传输通道**：已定方向 **REST + HMAC 推送**（复用 `change_event_dispatcher` 的签名与退避），文件交换作降级通道；AS4/EDI 仅在对接外部企业时引入。HTTP 发送器留待 S4.6 实现。
5. **入站可信范围**：已定 **默认只信任已配置对端**——`integration_connection.peer_instance_code` + `enabled` + `direction`，其余一律 `disputed`，已由 `ConnectionGate` 实现并测试。
6. **入站是否写投递表**：已定 **不写**（§12.12）。`notification_deliveries` 语义是「本实例发起的投递」，入站不是投递；入站幂等由「uid + 元数据白名单字段值等价」判定，回执不独立落表。

## 15. 二次检查（2026-11-21，S5 后）

### 15.1 已补的遗漏

| # | 遗漏 | 后果 | 处理 |
|---|---|---|---|
| 1 | `IntegrationConnectionService._clean` 未放行 `peer_instance_code` / `exchange_scope` | YAML/UI 已声明，但保存时被静默丢弃 → 连接永远无法成为跨实例连接 | 写入白名单放行；实例码规范化为大写并校验 `^[A-Z0-9]{2,8}$`；`exchange_scope` 校验为字符串 JSON 数组 |
| 2 | 启用中对端码的部分唯一索引冲突未映射 | 重复对端直接 500 | `create` / `update` 捕获 `sqlite3.IntegrityError` → `IntegrationConnectionConflict`（API 409） |
| 3 | 连接列表 API/UI 未展示对端 | 运维看不到部署事实，且关键词搜不到 | 列表加「对端实例」列；`searchFields` 与后端 keyword 同步支持 `peer_instance_code` |
| 4 | 投递列表 API 未返回业务受理与回执列 | 新增 UI 列会空白 | `GET /integrations/deliveries` 增 `business_state / message_id / receipt_type / signed / received_at / origin_instance_code`，并支持 `business_state` 筛选 |
| 5 | 投递 UI 只声明了字段 widget，未进列表/表单/详情 | 受理结论、消息 ID、回执时间不可见 | 列表加 3 列；表单加「回执」分组；详情加「回执」页签（含 `payload_hash / receipt_payload`） |
| 6 | `origin_instance_code` 无 UI 声明 | 事件页面出现原始列名 | 补 `ui: {widget: text, title: 来源实例}` |
| 7 | 对端/回执相关测试缺失 | 回归无保护 | 新增 `test_integration_connection_peer.py`（5 例）；`test_ui_meta_data_source.py` / 投递统计回归通过 |

### 15.2 已知未补（有意为之或有前置依赖）

| 项 | 说明 |
|---|---|
| `uid` 未逐对象写入 YAML `fields` | 通用列表是 `SELECT *`，`uid` 会随行返回且 `?uid=` 可过滤（按列透传）；但不在 OpenAPI/对象元数据中展示。若加入 YAML，会改变生成 DDL 的列序并与既有快照漂移，**留到整表重建时统一**；UI 不展示 uid（内部身份，符合 §11） |
| 投递统计只按 `status` 分组 | `business_state` 分布可作为后续指标，避免一次改动运行面 |
| `exchange_scope` 保存时未单独校验对象是否 `exchangeable` | S7 起由 `inbound_policy` 保存校验覆盖（策略里出现的对象必须是 `exchangeable`）；但 `exchange_scope` 自身仍只在运行时由 `ConnectionGate` 做交集，单独保存期校验留作硬化项 |
| 入站 `doc_version` 不做单调比较 | S6 已补：9 个可交换对象增 `version`，入站按 `document.version_field` 做 `<` / `==` / `>` 判定（§12.17） |
| 行子表 / `doc_flow_edges` | 行子表已由 S6 接入（§12.16，仅已声明 `document.line_object` 的对象）；`doc_flow_edges` 仍不在范围 |
| 乱序到达无暂存 | S7 明确不做：`doc_version < 本地` 记 `disputed/stale_version` + 异常事件；按版本重放 / 通道序列号留 S8（§12.21） |
| 多跳转发 | S7 仍为闭集；未来 hub 用连接表 `hub_for` 三元组，不引入转发开关或白名单规则（§12.21） |
| 入站重放 / 受理回执 | `hold`、`ack=functional`、`on_stale/on_conflict=ignore` 需入站消息存储与发送方回执消费，S7 不实现（§12.18）；S8 已固化契约：hold + 终态 + functional ack；`ignore`/字段级合并不做（[roadmap §2](./spec-cross-instance-roadmap-2026-11-22.md#2-s8回执消费--hold-暂存--冲突裁决)） |
| `test_integration_metadata_consistency.py` 无法导入 | 并行分支移除了 `DELIVERY_CHANNELS`，非本次改动 |
