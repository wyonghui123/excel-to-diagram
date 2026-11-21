# SQLite 实例/租户搬迁可行性验证

> 版本：v1.0（2026-11-21）
> 定位：回答 [architecture-rebaseline-2026-11-21.md](./architecture-rebaseline-2026-11-21.md) §8 留下的未知项——**SQLite 没有 binlog，单实例搬迁到底能不能做到「秒级停写」**；并据此修正 P1.5 与 Silo 的成本模型。
> 结论先行：**能做到秒级停写，但前提是把「搬库」和「拆租户」分开看**——前者有官方工具（`sqlite3_rsync` / `VACUUM INTO` / backup API），后者没有 CDC 可用，必须靠「水位线增量 + 短冻结」。
> 现状实测：`meta/architecture.db` = 207,556,608 B（约 198 MiB）；已有 `scripts/backup_db.py` 使用 backup API；**运行期 journal_mode 有两种状态**（WAL+5s / DELETE+30s，见 `meta/core/db_config_detector.py`）。

---

## 1. 结论摘要

1. **「在线搬迁」在 SQLite 上是官方支持的能力，不是自研**。`sqlite3_rsync`（3.47 引入，3.50.4 起不再要求 WAL）复制的是**启动瞬间的一致性快照**，用页级差异协议传输；`VACUUM INTO` 生成事务一致的完整副本；backup API 支持分步拷贝。三者都不需要停机。
2. **真正的停写窗口只发生在最后一步**：第一次全量/增量在营业时间跑，第二次只搬「第一次运行期间变化的页」，然后冻结写入几秒完成切库。这与 Ghostferry 的「copy + catch-up」是同一范式，**差别只在增量来源**（binlog vs 页差异）。
3. **但我们的迁移多数不是「搬库」，而是「把一个 tenant 从共享实例拆出去」**。这是**逻辑子集搬迁**，不是页级复制：`sqlite3_rsync` 帮不上忙，必须自己做 FK 闭包 + 唯一键去重 + ID 保留 + 增量水位线。
4. **没有数据库级 CDC，但已有应用级变更日志**。Ghostferry 靠 binlog；SQLite 没有等价物，但本系统有 `audit_logs`（`object_type` / `object_id` / `action` / 时间戳），可作为变更驱动源。两个必须知道的事实：① `updated_at` 在 `audit_aspect` 里是**虚拟字段**（从 `audit_logs` 派生，不是物理列），所以「补 `updated_at` 列」是**错误处方**；② 审计写入**延迟到事务提交后刷写**（`add_pending_audit`），属 best-effort。覆盖率 131/197（66%），见 §4.5。
5. **成本模型要改**：搬迁成本不取决于库大小（198 MiB 在现代磁盘上是秒级），而取决于 ① pass1 期间的写入速率（决定第二次增量大小）② 租户的 FK 闭包（决定逻辑搬迁工作量）③ journal_mode（DELETE 模式下长读会阻塞写，无法在线跑基线）。
6. **对 Silo 的定价含义**：一客户一实例的平均搬迁成本很低，**真正的成本在「拆租户」的正确性验证**（行数、校验和、跨租户引用），而不是数据搬运本身。这支持「Silo 作为档位」而非「Silo 作为默认」。
7. **另有一个意外测量结果**：运行期 `TENANT_SCOPED_TABLES` 有 **197 张**表，而 schema YAML 里声明 `tenancy: tenant` 的只有 **14 张**——相差一个数量级。这是「手工清单与 yaml 双真源」的实测证据，也说明**任何基于 yaml 的覆盖率统计都严重低估**。

---

## 2. 先分清两种迁移

| | Type 1 实例整体搬迁 | Type 2 租户拆出 |
|---|---|---|
| 场景 | 换宿主机、换机房、实例重建 | 某客户从共享实例迁到独占实例（或反向回迁） |
| 数据范围 | 整库 | 单个 tenant（及其 org）的行子集 |
| 工具 | `sqlite3_rsync` / `VACUUM INTO` / backup API | 自研逻辑导出/导入 + 水位线增量 |
| 主要风险 | 切库窗口、WAL 状态 | FK 闭包遗漏、唯一键冲突、ID 重排、跨租户引用断裂 |
| 频率 | 低 | 高（Silo 承诺的核心动作） |

**此前的路线图把两者混为一谈**（D3 / P1.5 只写「迁移编排」）。分开之后，工作量与风险分布完全不同：Type 1 是「买工具」，Type 2 是「写业务逻辑」。

---

## 3. Type 1：整库搬迁的四种手段

| 手段 | 一致性语义 | 是否在线 | 增量能力 | 适用 |
|---|---|---|---|---|
| backup API（`source.backup(dest)`） | 单一读事务快照 | 是（源端持读锁，WAL 下不阻塞写） | 可分批（`pages`/`progress`），可重复调用追平 | **已有实现**，基线首选 |
| `VACUUM INTO 'file'` | 事务一致快照 + 重建（体积更小） | 是 | 无（每次全量） | 新建目标库、清理碎片 |
| `sqlite3_rsync` | **启动瞬间的快照**；运行中的改动不传输 | 是 | **页级差异**（带宽高效） | 大库二次追平 |
| Litestream | 持续复制 WAL 页，可 PITR | 是（独立进程） | 持续 | 容灾；不用于计划性搬迁 |

官方口径（A 级）：
- `sqlite3_rsync`：「REPLICA becomes a copy of a snapshot of ORIGIN as it existed when the command started」，运行期间的写入不进副本 → **副本是一致快照，但滞后于启动时刻**。
- 3.50.4 起 `sqlite3_rsync` **取消 WAL 模式限制**，并对「两侧已很接近」的场景优化了带宽。
- `VACUUM INTO`：官方明确它是「backup API 的替代方案」，用于生成备份副本。
- Litestream：接管 checkpoint，持续把 WAL 页复制到副本；restore 支持时间点，且**不会覆盖已存在的目标文件**（防误覆盖）。

### 3.1 推荐切换协议（Type 1）

1. **基线（营业时间，不停机）**：`VACUUM INTO` 或 backup API 生成目标库；目标端跑 `PRAGMA integrity_check` + 逐表 `COUNT(*)`。
2. **追平（营业时间）**：`sqlite3_rsync` 第二次运行，传输页级差异（此时差异通常远小于全量）。
3. **冻结（秒级）**：应用切只读或暂停写入 → 第三次 `sqlite3_rsync`（差异 = 冻结前最后一次写）→ 校验。
4. **切换**：连接串指向新库 → 恢复写入 → 旧库保留只读 N 天（回滚窗口）。
5. **回滚**：旧库仍在，切回连接即可；期间新库写入需按水位线回放（或直接接受丢失窗口内的写入——由业务决定）。

**关键前提（实测未满足）**：基线必须在 **WAL 模式**下跑。DELETE 模式下长读事务持有 SHARED 锁，写入在提交阶段被阻塞，无法「营业时间在线」。

**实测结论（2026-11-21）**：`meta/architecture.db` 头部字节为 `write_version=1 / read_version=1`，即 **legacy rollback journal，不是 WAL**。所以当前生产实例**不能**直接跑在线基线。两条出路：

1. **一次性切 WAL**：`PRAGMA journal_mode=WAL` 需短暂独占（秒级），之后所有基线/追平都可在线；**但在当前环境是禁止项，见 §3.2**。
2. **接受停机全量**：实测裸拷贝 0.25 s，`integrity_check` 8.6 s 可在切换前对副本先做，真正的停写窗口只剩拷贝 + 少量校验。198 MiB 规模下这条路已经足够便宜。

**判定（已按经验文档修正）**：② 不是「短期权宜」，而是**当前唯一可行路径**——WAL 在本环境属禁止项（§3.2）。因此搬迁必须按「计划停机」组织，不能对外承诺「在线迁移」。当前置条件满足后可重新评估；在此之前，实例增长只会让停机窗口线性变长，超过阈值即触发迁 PG（§5.1）。

### 3.2 为什么不能「顺手切 WAL」

本仓库已有三次与 WAL 直接相关的教训：

| 证据 | 内容 |
|---|---|
| `docs/HANDOFF_LOG_SERVICE.md` §12.3 | 运维端点 `/api/manage/journal_mode` 的场景写的就是「**WAL 模式导致 disk I/O error，需远程切换到 DELETE 模式**」——WAL 是事故后的**回退目标**，不是推荐配置 |
| `docs/spec-sqlite-corruption-fix.md` §1.1 | 该库至少损坏 4 次；识别的 6 个根因包含多进程持连接（Flask reloader、ops_server 独立写连接）、残留 `-wal`/`-shm`、运行时 `VACUUM` |
| 同上 + 本次实测 | Python 运行时 SQLite = **3.50.4**；该版本有官方确认的 **WAL-Reset Bug**（多连接/多进程同时写或 checkpoint 时触发），3.51.3 才修复 |

**结论：WAL 在当前环境是被禁止项，不是候选方案。** 切换前必须同时满足 5 个前置条件：

1. SQLite ≥ 3.51.3（升级运行时或换驱动自带的 SQLite）；
2. 单写进程（`use_reloader=False`；`ops_server` 不独立持写连接）；
3. 数据库位于**本地 NTFS**，禁止网络盘 / 共享盘；
4. 启动时清理孤立 `-wal` / `-shm`；
5. 禁用运行时 `VACUUM`（改 `incremental_vacuum` 或 `VACUUM INTO`）。

任何一条不满足，**保持 DELETE 模式 + 停机全量搬迁**。这也解释了为什么生产库文件头是 `1/1`：它是事故后被人为切回去的结果，不是遗漏。**擅自切 WAL 等于重放一次已知事故。**

---

## 4. Type 2：租户拆出的五个真问题

### 4.1 FK 闭包

拆 tenant 时不是「按 tenant_id 过滤每张表」就够：子表可能没有 tenant_id（例如通过父表关联的明细），必须从租户根对象出发做**闭包遍历**。行业做法（Citus 多租户指南）是**每张表都带租户列**——这正好呼应 B2「默认租户表」的结论：**表带 tenant_id 不仅为了过滤，也是为了可搬迁**。

### 4.2 唯一键冲突

拆出到独立库后，原本「全局唯一」的值（编码、单号）可能与目标库冲突。Citus 的硬约束（唯一键必须含分布列）说明：**唯一性本来就应该按租户作用域定义**。若存在跨租户全局唯一的业务键，搬迁时必须重编号并保留映射表。

### 4.3 ID 保留

保留原 ID 可以让外键与审计可追溯，但会与目标库自增序列冲突。做法：目标库插入显式 ID + 上调 `sqlite_sequence`。**不要重排 ID**，否则历史日志与外部引用全部失效。

### 4.4 跨租户引用

存量数据里可能存在「A 租户的单据引用了 B 租户的主数据」（本轮 P0 寻源 5 张表问题就是同类）。搬迁前必须做一次**跨租户引用扫描**，结果作为搬迁前的阻断项——这比搬完再发现要便宜一个数量级。

### 4.5 无数据库级 CDC，改以 `audit_logs` 为变更源

Ghostferry 靠 binlog 持续追平；SQLite 没有 binlog。可选替代：

| 方案 | 前提 | 判定 |
|---|---|---|
| `audit_logs` 水位线扫描 | 表已接入 `audit_aspect`，且写入经过审计拦截器 | **推荐**：直接复用现有变更日志 |
| 触发器写 change_log 表 | 需要在所有租户表建触发器 | 可行，但增加写放大；适合作为过渡 |
| 双写（应用层同时写源/目标） | 改造写入路径，风险高 | 不推荐 |
| 直接停机全量 | 无 | 兜底：租户数据量小（<10 万行）时可接受 |

**先纠正一个前提**：本系统的 `updated_at` 是 `audit_aspect` 里的**虚拟字段**（`storage: virtual`，从 `audit_logs` 取 `MAX(created_at) WHERE action='UPDATE'`），不是物理列。因此正确做法**不是**给表加 `updated_at`，而是**确认变更源覆盖到哪些表**。可用的变更源有两层：

| 变更源 | 覆盖 | 事务性 | 适用 |
|---|---|---|---|
| `created_at`（真实列，`write_through`，有索引） | 接入 `audit_aspect` 的表 | 与数据同写 | 只解决「新增」 |
| `audit_logs`（`object_type` + `object_id` + `action` + 时间戳） | 接入 `audit_aspect` 的表 | **提交后刷写**（`add_pending_audit`），best-effort | 新增 + 更新，作为水位线驱动 |

**当前实测（2026-11-21）**：
- 运行期 `TENANT_SCOPED_TABLES` = **197 张**；schema YAML 中声明 `tenancy: tenant` 的只有 **14 张**（差一个数量级 → 双真源，见 B2）。
- 接入 `audit_aspect` 的 **131 张（66%）**；**66 张未接入**，其中有大量主数据与库存表：`products`、`users`、`orgs`、`parties`、`inventory_balances`、`item_uom_conversions`、`holds`、`tasks`、`workflows`。

**按声明动作面分类（2026-11-21 实测）**：

| 组 | 数量 | 处理 |
|---|---|---|
| 已接入 `audit_aspect` | 131 | 用 `audit_logs` 做增量 |
| 未接入，声明可写（auto CRUD 或无 `actions:`，或含 POST/PUT/PATCH/DELETE） | 52 | 接入 `audit_aspect` |
| 未接入，声明只读但代码里有 UPDATE/DELETE | 9 | 关系/投影表，替换式写入；接入 audit 或冻结期重搬 |
| 未接入，且有 UPDATE/DELETE 的典型：`inventory_balances`(3+1)、`org_members`(1+5)、`org_data_permissions`、`document_serial_links` | — | 同上 |
| 未接入，无 schema 的业务运行表 | 2 | `app_deployments`、`migration_profiles`，单独处置 |
| 未接入，声明只读且无 UPDATE/DELETE | 3 | `inventory_transactions`、`serial_transactions`、`hu_transactions`，可用 `max(id)` 水位线 |

实测中发现的反例（重要）：

- **API 只读 ≠ 数据不变**。`inventory_balances` 接口只暴露 read/list，但代码里有 3 处 UPDATE、1 处 DELETE——它是 `inventory_transactions` 的投影表。
- **替换式写入看不见删除**。`org_members`、`org_data_permissions`、`document_serial_links` 都是「先 DELETE 再 INSERT」，`max(id)` 水位线无法感知被删的行。

**结论**：真正可豁免的只有 **3 张**（`inventory_transactions`、`serial_transactions`、`hu_transactions`）；其余 **63 张需要接入 `audit_aspect` 或冻结期全量重搬**。改 schema 声明是声明式改动，比逐个补列便宜——但前提仍是 P0 的「收口唯一通道」，否则旁路写入不会产生审计。

**切换前必须对账**（因为审计是提交后刷写，存在「数据已提交、审计未落」的窗口）：停止写入 → 等待 pending flush 排空 → 逐表比对 `COUNT(*)` 与 `MAX(id)` → 对改动表做抽样校验和 → 才允许切换。

---

## 5. 成本模型（取代「库越大越慢」的直觉）

| 因子 | 影响 | 度量 |
|---|---|---|
| pass1 期间写入速率 | 决定第二次增量与冻结时长 | 每分钟变更页数 / 行数 |
| FK 闭包规模 | 决定 Type 2 的导出工作量 | 单租户关联表数 |
| journal_mode | 决定能否在线跑基线 | `PRAGMA journal_mode` |
| 目标端校验耗时 | 决定切换前后总时长 | 逐表 COUNT + 校验和 |
| 网络带宽（跨机） | 决定 pass1 时长 | MiB/s |

**停写窗口估算（D 级，需实测校准）**：`窗口 ≈ 冻结前最后一次写量 / 传输速率 + 校验时间`；对 198 MiB 库、秒级写速率，窗口在**秒级**；对高写入实例可能到十秒级。**不随库总量线性增长**。

**实测（2026-11-21，242.6 MiB 备份副本，本地磁盘，脚本 `scripts/bench_migration.py`）**：

| 步骤 | 耗时 | 说明 |
|---|---|---|
| 裸文件拷贝 | 0.25 s | 仅无写入时一致，作为下限 |
| `VACUUM INTO` | 5.29 s | 产物 238.5 MiB |
| backup API（2048 页/批） | 3.73 s | 31 批，可重复调用追平 |
| `PRAGMA integrity_check` | 8.60 s | **验证的真正大头** |
| 281 张表逐表 `COUNT(*)` 对账（源 + 目标） | 0.34 s | 差异 0 |
| 库内表总数 | 281 | 其中租户表 197 |
| **生产库 journal_mode** | **legacy（header 1/1）** | 非 WAL → 在线基线当前不可用，见 §3.1 |
| 运行时 SQLite 版本 | **3.50.4** | 含 WAL-Reset Bug（3.51.3 修复），是 WAL 禁止项的直接原因 |

**结论修正**：**停写窗口可以压到秒级**——最贵的 `integrity_check`（8.6 s）可以在**冻结前**对目标库跑完；冻结期内只需「最后一次增量 + 逐表 COUNT 对账（0.34 s）」。所以 §5 公式里的大头不是校验，而是最后一次增量传输。

**一个方法论纠正**：备份副本的 `journal_mode` 是 `delete`，但它只是新建库的默认值，不能据此判断源库。**判断持久模式应直接读文件头偏移 18 的 2 个字节**（`2/2` = WAL，`1/1` = legacy rollback journal）；实测生产主库为 `1/1`。

### 5.1 何时触发迁 PG

在原三条触发条件（§ rebaseline）基础上，补一条可观测指标：

4. **单租户拆出的冻结窗口连续三次超过业务可接受阈值**（例如 > 30 s）→ 说明当前底座无法支撑 Silo 档位的承诺。
5. **停机全量窗口随规模增长超过业务上限，且 WAL 的 5 个前置条件无法满足**（§3.2）→ 底座已到极限，不是优化能解决的。

---

## 6. 对 P1.5 与 ADR-6 的修正

| 原表述 | 修正 |
|---|---|
| P1.5「单实例在线搬迁方案（对标 Ghostferry 的最小版）」 | 拆成两项：**T1 整库搬迁**（用官方工具，协议见 §3.1）+ **T2 租户拆出**（自研逻辑搬迁，五个问题见 §4） |
| 迁移验收「能搬走」 | 增加：逐表行数一致、校验和一致、跨租户引用为零、目标库 `integrity_check` 通过、回滚窗口保留 |
| 「Silo 成本 ≈ 实例数」 | 改为「Silo 成本 ≈ 拆租户的正确性验证成本」，数据搬运本身已商品化 |
| ADR-6 Pool 门禁 | 补一条：**开启 Pool 前必须已有 T2 拆出能力**（否则客户进得来、出不去） |

---

## 7. 待实测（本轮未执行）

| 项 | 说明 |
|---|---|
| 真实切库窗口 | **已实测**：242.6 MiB / 本地磁盘，基线 3.7–5.3 s、`integrity_check` 8.6 s、逐表对账 0.34 s；冻结窗口可压到秒级（见 §5） |
| `sqlite3_rsync` 在本项目环境的可用性 | Windows 下需自行编译；Python `sqlite3` 模块不自带该工具，需评估是否改为「backup API 增量 + 自研页 diff」 |
| 水位线覆盖率 | **已实测并分类**：197 张中 131 张接入 `audit_aspect`；未接入的 66 张 = 52 张声明可写 + 9 张替换式写入 + 2 张无 schema + **3 张真追加型（可豁免）**（见 §4.5） |
| DELETE 模式的实例占比 | **已测生产主库**：`meta/architecture.db` header 为 `1/1`（legacy rollback journal），非 WAL；其余实例未逐一测量，需部署时纳入实例清单 |
| WAL 前置条件（5 项） | **全部未满足**：运行时 3.50.4（含 WAL-Reset Bug）、库至少损坏 4 次、曾因 WAL 报 disk I/O error 而回退；在条件满足前**禁止切换**（§3.2） |

---

## 8. 来源

| # | 材料 | 发布方 | 级别 |
|---|---|---|---|
| 1 | Database Remote-Copy Tool For SQLite（快照语义、页级差异）https://www.sqlite.org/rsync.html | SQLite | A |
| 2 | Release 3.50.4（取消 WAL 限制、带宽优化）https://www.sqlite.org/releaselog/3_50_4.html | SQLite | A |
| 3 | VACUUM（`VACUUM INTO` 作为 backup API 替代）https://www.sqlite.org/lang_vacuum.html | SQLite | A |
| 4 | Online Backup API https://www.sqlite.org/backup.html | SQLite | A |
| 5 | How it works（WAL 页复制、shadow WAL）https://litestream.io/how-it-works/ | Litestream | A |
| 6 | restore（时间点恢复、不覆盖已存在文件）https://litestream.io/reference/restore/ | Litestream | A |
| 7 | 多租户指南：每表带租户列 https://docs.citusdata.com/en/v8.3/use_cases/multi_tenant.html | Citus | A |
| 8 | 第三轮：Ghostferry（copy + catch-up 范式） | 见同目录 | A |

---

## CHANGELOG

| 日期 | 变更 |
|---|---|
| 2026-11-21 | v1.0 创建：区分整库搬迁与租户拆出；确认 SQLite 可用官方工具做在线基线 + 秒级冻结；指出无 CDC 是唯一硬缺口，并给出水位线替代与前置检查 |
| 2026-11-21 | v1.1 补实测：`TENANT_SCOPED_TABLES` 197 张 / YAML 仅声明 14 张（双真源导致 93% 低估）；缺 `updated_at` 38 张，其中 26 张为可更新表，需作为 P1.5 前置工程 |
| 2026-11-21 | v1.2 **纠正 v1.1 的处方**：`updated_at` 为 `audit_aspect` 虚拟字段，不可也不应加物理列；变更源应为 `audit_logs`（提交后刷写，best-effort）。实测 `audit_aspect` 覆盖 131/197，66 张未接入，按追加型/主数据型分别处置 |
| 2026-11-21 | v1.3 完成 66 张的分类：52 张声明可写、9 张替换式写入（`inventory_balances`/`org_members` 等）、2 张无 schema、3 张真追加型可豁免；**需接入审计 63 张**；补反例「API 只读 ≠ 数据不变」 |
| 2026-11-21 | v1.4 实测耗时（242.6 MiB）：VACUUM INTO 5.29 s、backup API 3.73 s、integrity_check 8.60 s、281 表对账 0.34 s；结论修正为「校验可移出冻结窗口，停写压到秒级」；新增基准脚本 `scripts/bench_migration.py` |
| 2026-11-21 | v1.5 **关键前提被实测推翻**：生产主库文件头为 `1/1`（legacy rollback journal，非 WAL），在线基线当前不可用；短期改为「停机全量（拷贝 0.25 s）」，长期切 WAL。补方法论：判断持久模式看文件头而非副本 |
| 2026-11-21 | v1.6 **修正 v1.5 的「长期切 WAL」**：查经验文档发现 WAL 在本项目是禁止项（`/api/manage/journal_mode` 的用途就是 WAL→IO error 后回退 DELETE；库至少损坏 4 次；运行时 3.50.4 含 WAL-Reset Bug）。改为「停机全量是唯一可行路径」，并给出 WAL 的 5 个前置信条件与迁 PG 新触发条件 |
