# Specification：跨实例对象身份与单据协作

> 版本 v1.2（2026-11-21，收紧 uid 覆盖范围：单据头 + 主数据；行/配置/关系/平台对象不参与）。上位设计见
> [cross-instance-process-design-2026-11-21.md](./cross-instance-process-design-2026-11-21.md)。
> 本文只规定「可实施、可验收」的部分；行业论证不在此重复。

## 1. 范围

| 在范围内 | 不在范围内 |
|---|---|
| 全局唯一 `uid` 的格式、生成、回填、索引 | 跨实例消息投递实现（HTTP / MQ） |
| `exchangeable` 可交换性声明与 CI 校验 | 跨租户 B2B 的信任模型与签名 |
| 引用侧 `source_doc_uid` 的口径 | 权限体系改造 |
| `LocalPort` 契约与验收测试骨架 | `RemotePort` 的具体协议 |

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
| FR-7 | 引用侧字段统一为 `source_doc_uid`，禁止新增 `source_system_id` | P1 |
| FR-8 | 存量数据回填：生成顺序稳定、可重入、可校验 | P0 |
| FR-9 | 实例迁移时导入保留原 `uid`，不重新发号 | P1 |
| FR-10 | `LocalPort` 与 `RemotePort` 共用同一份契约测试（本期只实现 Local） | P1 |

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
| 引用侧表 | `source_doc_uid` | TEXT(40) | 可空；非空时须能解析出实例码 |
| 引用侧表 | `source_doc_type` | TEXT | 保留现有 |

`ulid_body` 由 `meta/core/uid.py` 进程内生成（无 DB 依赖）；**不复用** `number_sequence_engine`，原因见 §4.1。

### 4.3 索引

| 索引 | 目的 |
|---|---|
| `ux_<table>_uid`（UNIQUE） | 唯一性约束 + 按 uid 反查 |
| `ix_<table>_src_uid`（引用侧） | 按上游 uid 查下游单据 |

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
| `source_doc_uid` 指向 `exchangeable: true` 的表 | 通过 |
| 指向内部对象（如行表） | **CI 失败** |
| `source_doc_uid` 无法解析实例码 | 写入时拒绝 |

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

## 9. 分阶段交付

| 阶段 | 内容 | 是否改变业务行为 |
|---|---|---|
| S1 | 生成器 + 框架盖章 + 索引 + 回填 + AC-1/2/3/6/7 | 否（只增列） |
| S2 | `exchangeable` 声明 + CI 引用校验 + AC-4/5 | 否 |
| S3 | 引用侧 `source_doc_no` 口径升级为来源 uid（不新增列）+ AC-8 | 否（值等价） |
| S4 | `LocalPort` + 契约测试骨架 + AC-10 | 否（本地直调） |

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

### 12.3 版本与身份分离
- `uid` **不含版本**；版本独立为 `doc_version`（整数，每次业务变更 +1）；
- 跨边界消息体为 `(uid, doc_version, action)`，接收方以 `(uid, doc_version, action)` 做幂等键；
- 并发更新用 `If-Match: <doc_version>` 语义，冲突返回 409 而非覆盖。

依据：FHIR 的 `meta.versionId` 映射为弱 ETag，身份是 `type + logical id`，版本不属于身份。

### 12.4 幂等窗口写死
- 窗口 **7 天**（Stripe 为 ≥24 小时，我们取更长以覆盖对账周期）；
- 窗口内重复请求：返回**首次**的状态码与响应体；
- 同 key 但参数哈希不同：**409**，不执行；
- 窗口外：**409 + 提示重新取号**，不做“静默重放”。

### 12.5 送达凭证（不能以 HTTP 200 结案）
- 新增 `collab_receipt(uid, doc_version, action, receiver_instance, receipt_type, payload_hash, received_at, signed)`；
- `RemotePort` 发送后进入 `sent`；收到回执才转 `accepted`；超时 → `disputed`；
- 跨租户场景要求**签名回执**（对应 AS2 MDN / Peppol AS4 的非否认回执）。

### 12.6 引用完整性
- **同库**：引用列删除策略三选一并显式声明（`restrict` / `set_null` / `cascade`），**禁止默认 cascade**；Salesforce 的 lookup 默认是 `SetNull`，与我们「默认保守」一致；
- **跨库**：软引用无外键，靠每日**悬空检测**任务（`source_doc_no` 内存的 uid 解析不到 → 记入 `dangling_refs`）；
- 悬空引用**不阻断读取**，但**阻断确认/关闭动作**（避免带着断链推进流程）。

### 12.7 uid 生成不得依赖 DB 事务
`NumberSequenceEngine.allocate()` 在事务内直接抛错，因此 uid 必须进程内生成（§4.1）。这条是**实现约束**，不是偏好——任何「用号段表发 uid」的方案都不可行。

### 12.8 `exchangeable` 的撤销
- 撤销前必须校验**外部引用计数为 0**（含 `collab_receipt` 与 `dangling_refs`）；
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

## 13. 实现细化（按 S1–S4 拆到文件）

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

### S4 协作端口骨架

| 步骤 | 触点 | 说明 |
|---|---|---|
| 1 | 新增 `meta/core/collaboration_port.py` | 协议 + `LocalPort`；`RemotePort` 仅留接口，抛 `NotImplementedError` |
| 2 | 新增 `collab_receipt` 表 | §12.5 字段；**延后到 RemotePort 落地时创建**，LocalPort 阶段不建空表 |
| 3 | 契约测试 | 同一组用例参数化跑 Local（全绿）与 Remote（skip） |
| 4 | 验收 | AC-10 |

## 14. 仍需你拍板（其余已给建议）

1. **实例码命名**：建议 `地区+序号`（如 `SZ01`），长度上限 8；一旦分配不可回收（拆分后旧码进退役列表）。
2. **`type_code` 是否暴露给客户**：若会出现在对外接口/导出文件里，需要一次命名评审——它比 uid 主体更难改。
3. **是否接受 uid 不可读**：打印、客服沟通仍用业务单号；若业务希望「客户能看懂的全局号」，则需另设对外编号，不与 uid 混用。
