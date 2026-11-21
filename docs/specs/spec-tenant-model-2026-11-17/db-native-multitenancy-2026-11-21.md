# 数据库原生多租户能力调研（Pool / Silo 与「上层无感」）

> 2026-11-21。逐条核实官方文档，未找到一手来源的标注在 §6。
> 相关：[architecture-rebaseline-2026-11-21.md](./architecture-rebaseline-2026-11-21.md)、
> [industry-research-platform-giants-2026-11-21.md](./industry-research-platform-giants-2026-11-21.md)

## 1. 「上层无感」要拆成三档

说「DB 层解决、上层无感」时，实际有三种不同强度，混在一起会得出错误结论：

| 档 | 含义 | 业务代码要不要知道租户 |
|---|---|---|
| **L1 注入点下移** | 租户身份在**建连时**写入会话（`SET app.tenant_id`），SQL 不再拼谓词 | 不用，但连接池/中间件要 |
| **L2 内核强制** | 数据库在查询重写阶段强制加谓词，连 owner 也绕不过 | 不用，连接层也不用 |
| **L3 容器级隔离** | 换连接目标（service / 数据库名）即换隔离域，Pool 与 Silo 是同一套机制的不同档 | 完全不用 |

只有 L3 才是字面意义的「上层无感」；L2 是「应用无感、连接层有感」；L1 只是把注入点从 SQL 挪到连接串。

## 2. 逐引擎对照

| 引擎 | 机制 | 强制点 | Pool / Silo 双支撑 | 档位 |
|---|---|---|---|---|
| **Oracle** | Application Containers（application root + application PDB）、VPD/FGAC | 内核；VPD「there is no way to bypass security」（SYS/DBA 例外，DDL 不过滤） | **是**：连接哪个 PDB 由 service 决定，应用只改连接串 | **L3**（App Containers）+ L2（VPD） |
| **PostgreSQL** | `CREATE POLICY` + `FORCE ROW LEVEL SECURITY` | 内核；superuser / `BYPASSRLS` / **表 owner 默认绕过**，`FORCE` 可约束 owner；引用完整性检查恒绕过 | 是：同库 RLS（Pool）+ schema-per-tenant 或独立库（Silo） | L2 |
| **SQL Server** | `CREATE SECURITY POLICY` + 内联 TVF 谓词 | 引擎层；与 PG 相反，`dbo`/`db_owner` 也**被过滤** | 是：single multitenant DB / sharded / hybrid（官方六种 tenancy pattern） | L2 |
| **Spanner** | instance / database / shared table / row 四档 | ACL 在表档默认共享，可用 FGAC 单独授权 | 是，官方明确支持混合档 | L1–L3 全档 |
| **CockroachDB** | RLS（**v25.2 起**） | 内核；旁路面：FK/PK/unique/`TRUNCATE`、CDC、备份恢复、LDR；view 不能建 policy | 是：database-per-tenant / schema / RLS 共享表 | L2 |
| **YugabyteDB** | RLS（YSQL stable 2026.1） | 内核；owner/superuser 默认 `BYPASSRLS` | 是（含 colocation） | L2 |
| **Snowflake** | row access policy（实现为动态 secure inline view）、四层密钥 | 查询执行时由 Snowflake 强制；表达式按 policy owner 角色求值 | 是：account（Silo）+ policy（Pool） | L1–L2 |
| **SQLite** | 无 | authorizer 回调只给 `(action, table, column, db)`，**表/列粒度**且仅在 prepare 阶段 | **否** | 无 |
| **Turso / libSQL** | Platform API 每租户建库；Multi-DB Schemas 已标 **Deprecated** | 平台/路由层（db 名与 hostname） | 仅 Silo | 库级，非 L3 |
| **Cloudflare D1** | 每租户一库 | 平台层；单库 10GB、单库单线程 | 仅 Silo | 库级 |
| **DynamoDB** | IAM 条件 `dynamodb:LeadingKeys` | **授权层**；官方注明 `Scan` 不带该键（需补 `Null` 条件才拒）、批/事务逐项授权 | 是（分区键即租户） | L1（授权） |

## 3. 三个结论

**3.1 真正的 L3 只有 Oracle Application Containers。**
它把「Pool 与 Silo」做成了同一套对象模型：application root 放共享元数据（data-linked / metadata-linked common objects），每个 application PDB 各有数据；**换 service 即换隔离域**，应用只改连接串。这正是我们讨论的「两层模型」的数据库原生实现。

**3.2 其余引擎都是「把注入点从 SQL 挪到连接」。**
PG / SQL Server / CockroachDB / YugabyteDB / Snowflake / Oracle VPD 都属于 L2：数据库确实强制，但**必须先有人把租户身份写进会话**。业务代码可以完全不知道租户，连接池必须知道。因此这类方案的正确形态是：
- 一个连接获取入口，负责 `SET` 租户；
- 业务层禁止直接 `connection()`；
- 池化时务必 `SET LOCAL`（事务级）或连接归还前重置，否则会串租户。

**3.3 SQLite 家族没有捷径。**
authorizer 到表/列粒度，且只在 prepare 阶段；没有行级机制。托管方案（Turso Platform、D1）提供的是**库级隔离**，只能解决 Silo，解决不了 Pool。这印证了我们此前的判定：在 SQLite 上，应用层改写器已经是该底座的上限，不是设计选择上的最优。

## 4. 对我们的判定

| 选项 | 能否让上层无感 | 判定 |
|---|---|---|
| 继续 SQLite + 改写器 | 否（L0，靠应用注入） | 现状；已做到该底座上限，保留为**短期** |
| SQLite + 每租户一库 + 路由 | 部分（Silo 可用，Pool 不行） | 适合当我们真要做 Silo 托管时，不必自研搬迁协议 |
| **PostgreSQL + RLS + FORCE** | **是（L2：业务无感、连接层有感）** | **升级首选**：改动最小，且能同时覆盖 Pool 与 Silo |
| PG + Citus schema-based | 是 | Pool 规模化时再上，schema 即分片逻辑单元 |
| CockroachDB / YugabyteDB | 是 | 需要分布式时的替代；注意 RLS 是近期版本才有，旁路面较宽 |
| Oracle Application Containers | **是（L3）** | 唯一真正的「改连接串即换隔离」，但引入商业库，不符合当前技术栈 |
| Spanner | 是 | 云绑定，除非整体上云 |

**结论：我们等的不是「找一个让 SQLite 变强的开关」，而是「把强制点搬到有 RLS 的引擎」。** 在此之前，改写器 + 默认拒绝是必要的补网；之后，RLS 可以把这层补网变成兜底而非主防线。

## 5. 对既有文档的修正

1. **Spanner 的表述要改**：官方明说「没有租户级安全」的是**行档（row）**，不是表档（table）；表档默认 ACL 共享，可用 FGAC 单独授权。此前文档写成「共享表档无租户级安全」，属口径不准。
2. **CockroachDB / YugabyteDB 已支持 RLS**（v25.2 / YSQL 2026.1）。此前按「均无 RLS」推断的结论需要撤回。
3. **Oracle VPD 不是「万无一失」**：SYS/DBA 可绕过、DDL 不过滤；12c 起官方建议用 RAS 取代 VPD。
4. **DynamoDB 的 `LeadingKeys` 不是存储层强制**：它是 IAM 授权条件，且 `Scan` 需额外条件才能拒绝。

## 6. 未找到一手来源（不作结论）

- PostgreSQL 官方文档**未收录** `SET LOCAL app.tenant_id` + `current_setting()` 这一写法（该模式广泛存在于云厂商文档与社区，但不是 PG 官方推荐范式）。
- libSQL / sqld「单端点按 namespace 路由」的现行官方文档（Multi-DB Schemas 已 Deprecated）。
- Snowflake secure view 的强制点细节（row access policy 的强制点已核实）。

## 7. 迁移触发条件（并入路线图 ADR-1）

出现以下任一条件，即启动 PG 迁移评估，而不是继续加固 SQLite：

1. 存在无法收口的裸 SQL 通道（当前 ratchet 已报警：522 > 264）；
2. 需要同库混租（Pool 开启）；
3. 合规要求「可证明的数据库层隔离」（RLS + FORCE 才是可证明的）。
