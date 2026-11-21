# 基础设施条目的行业对照：头部产品怎么做（第四轮）

> 版本：v1.0（2026-11-21）
> 定位：针对 [infrastructure-roadmap-2026-11-21.md](./infrastructure-roadmap-2026-11-21.md) 与 [infrastructure-deep-design-2026-11-21.md](./infrastructure-deep-design-2026-11-21.md) 中**准备修改的每一条**（A1–A6 / B1–B4 / C1–C4 / D1–D6 / E1–E4），逐条去找头部产品与主流框架的对应做法，回答三个问题：
> ① 行业里这件事的标准解法是什么？② 我们的改法与它一致还是有偏差？③ 结论是照搬、调整，还是承认「在 SQLite 上做不到」？
> 上游：[industry-research-platform-giants-2026-11-21.md](./industry-research-platform-giants-2026-11-21.md)（第三轮：11 家平台架构）、[industry-research-agent-era-2026-11-21.md](./industry-research-agent-era-2026-11-21.md)（前两轮）。
> 方法：官方文档优先（PostgreSQL / Microsoft / Citus / Supabase / Redgate-Flyway / Mem0），厂商博客与工程指南为辅（B 级），本文推断标 D。

---

## 1. 结论摘要（TL;DR）

1. **行业对「裸 SQL 绕过 ORM 过滤」的标准答案不是改写器，而是 RLS。** EF Core 官方文档明确：全局查询过滤器对 `Database.SqlQuery` / `ExecuteSqlRaw` **不生效**，`FromSqlRaw` 只有可组合时才被包成子查询。而 PostgreSQL RLS 对 ORM、裸 SQL、psql 一视同仁。**这说明「框架级过滤器」天生不是强制层**——我们选择改写器，是因为 SQLite 没有 RLS，而不是因为改写器更优。

2. **RLS 的强制力来自「缺上下文 = 空结果」，不是「记得加谓词」。** `current_setting('app.tenant_id', true)` 在未设置时返回 NULL，`tenant_id = NULL` 恒不成立 → 查询返回零行。这是**结构性 fail-closed**。对照我们的 A1（`current_tenant_id()` 回落 `DEFAULT_TENANT_ID=1`），等于把结构性 fail-closed 改成了结构性 fail-open。

3. **唯一键必须带租户列，是分布式多租户的硬约束，不是洁癖。** Citus 官方 FAQ：主键/唯一约束**只有包含分布列时才能被强制**。这直接支撑 A4/B1「生成器统一注入 tenant 到唯一键与索引」。

4. **「建表时就强制」比「查询时拦截」更早、更便宜。** Supabase 官方承认：Dashboard 建表默认开 RLS，但**SQL editor / 迁移建表不会自动开**，于是提供 Event Trigger 在 `CREATE TABLE` 后强制 `ENABLE ROW LEVEL SECURITY`。这是 Lovable 事故后的官方加固文档——与我们「生成器 + lint」的组合完全同构。

5. **破坏性迁移的行业范式是「默认阻断 + 显式豁免 + 豁免留痕」，但有个著名坑。** strong_migrations 的 `safety_assured` 块与「正确写法」在 diff 里几乎无法区分，官方输出里就带这个警示。所以我们的 C4 白名单必须是**独立清单 + 审计日志**，不能是代码里的一个空块。

6. **迁移台账必须带 checksum，不只是版本号。** Flyway 的做法是 `flyway_schema_history` 记录已应用脚本的校验和，本地内容一改就 `CHECKSUM_MISMATCH` 并拒绝继续，必须显式 `repair`。我们现在的 v322–v327 串行脚本只有版本号，**缺这一层**——这正是 C3 要补的，而不只是「断点续跑」。

7. **Agent 记忆隔离的行业口径是「四维作用域即边界」。** Mem0 文档的表述是：每条记忆都对着 `user_id / agent_id / app_id / run_id` 写入与读取，这些**不是标签，是边界**。这为 E3「按租户硬分区」提供了直接先例。

---

## 2. 证据分级

| 级别 | 含义 |
|---|---|
| A | 官方文档 / 官方 FAQ / 官方安全指南 |
| B | 厂商博客、第三方教程、框架文档的二手整理 |
| D | 本文推断（明确标注） |

---

## 3. A 组：租户上下文与读写强制

### A1 写入归属强制（去 `DEFAULT 1`、显式 None 拒绝）

| 产品 / 框架 | 做法 | 级别 |
|---|---|---|
| PostgreSQL RLS | `current_setting('app.tenant_id', true)` 未设置时返回 NULL，谓词不成立 → 零行；**永不回落到某个默认租户** | A |
| Hibernate 6 | discriminator 多租户用 `@TenantId` 字段，Hibernate **自动写入租户值、自动追加 where 条件**；解析不到租户标识属于配置错误 | A/B |
| Rails `acts_as_tenant` | 开启 `require_tenant` 后，无租户上下文直接抛 `NoTenantSet`，不静默取默认值 | B |

**判定：照搬，且比路线图更严格。**
- 去掉 `current_tenant_id()` 在数据路径上的回落，只保留在**展示/兼容读**上（或直接删）。
- 「无上下文」的合法结果只有两种：**抛错**或**空集**，不存在「落到 1」。
- 建议把这条写成不变量 I1'：「任何写租户表的路径，要么有显式租户，要么失败」。

### A2 / B4 读路径与原语过滤

| 产品 / 框架 | 做法 | 级别 |
|---|---|---|
| EF Core | `HasQueryFilter` 在模型层自动加谓词；`IgnoreQueryFilters()` 是**显式命名**的逃生口；**裸 SQL 不生效** | A |
| Hibernate | `@TenantId` 自动追加 where；`@Filter` 需要显式 `enableFilter`（历史上因此出过漏过滤） | A/B |
| PostgreSQL RLS | 不区分通道，**裸 SQL 同样受约束** | A |

**判定：路线图的「原语补谓词 + 改写器兜底」方向正确，但目标要写对。**
真正的目标不是「每个原语都加一个 where」，而是**「把访问收口到唯一入口」**：只要存在第二条通道（直连 sqlite3、临时脚本、导出任务），EF Core 那类漏洞就会重现。EF Core 的教训是——**filter 覆盖率不等于强制力**。
- `find_by_id` 不是「补个谓词」就完事，应改为**必须带租户参数的签名**（编译期就挡住）。
- 逃生口保留，但必须是 `system_scope(reason=...)` 这种**带理由且写审计**的形式（我们已有），不允许 `IgnoreQueryFilters` 式的无痕旁路。

### A3 裸 SQL 守卫 / 改写（`TENANT_SQL_REWRITE` 默认 off）

| 产品 / 框架 | 做法 | 级别 |
|---|---|---|
| PostgreSQL RLS | 数据库层强制，**默认开启即生效**；`row_security=off` 不是「绕过」，而是「一旦结果会被策略过滤就报错」 | A |
| Supabase | 建表时 Event Trigger 强制 `ENABLE ROW LEVEL SECURITY`；官方专门文档说明「SQL editor / 迁移建表不会自动开」 | A |
| SQLite | **无 RLS**；`sqlite3_set_authorizer` 可拒绝访问某张表，但**只有表级、没有行级** | A |

**判定：这是全部条目里最该改的一条，且优先级要高于路线图给的 P0「接主链路」。**
- 现状「默认 off」等价于「默认不设防」，而行业里凡是「默认关的强制」都出过事故（Supabase 这段文档本身就是事故后的加固说明）。
- 改法：默认 `shadow`（有统计、不改 SQL），按模块灰度到 `enforce`，并设**到期强制**（例如 30 天内全部模块必须 enforce），否则 shadow 会长期停留。
- 诚实承认：**SQLite 上做不到 RLS 等价强度**。A6 因此不是「P2 可选项」，而是「ADR-1 的触发条件」——见 A6。

### A4 / B1 唯一键、索引、视图

| 产品 / 框架 | 做法 | 级别 |
|---|---|---|
| Citus | 主键/唯一约束**必须包含分布列**，否则无法在单 shard 内校验，直接不支持 | A（FAQ） |
| Citus 多租户指南 | 所有表都带租户列；唯一约束统一加上 `tenant_id` | A |
| Supabase | 视图默认不受 RLS 保护，官方要求视图显式设置 `security_invoker` / 或改用 RLS 表 | A |
| Spanner | 唯一二级索引把租户前缀放进索引键，才能保证唯一性可局部校验 | A |

**判定：照搬。** A4 的「视图必须暴露 tenant」与 Supabase 的「视图默认不受保护」是同一个坑。生成器应把「视图缺 tenant 列」当作**建表失败**，而不是 lint 警告。

### A6 数据库层兜底（RLS 等价强度）

| 产品 | 做法 | 级别 |
|---|---|---|
| PostgreSQL | RLS + `FORCE ROW LEVEL SECURITY`（表 owner 也受约束）+ 应用使用**非 owner 角色** | A |
| Sqlite | 无 RLS；只能用视图 + 触发器 + 生成列做**弱等价**；authorizer 只能表级 | A |
| Snowflake | account 级密钥作为访问控制之外的第二层（见第三轮 §3.9） | A |

**判定：调整优先级与措辞。**
- 不要在文档里写「适配器 + 视图 + 生成列达到 RLS 等价强度」——**达不到**，应写成「弱等价，仅覆盖已知通道」。
- 给出**迁 PG 的触发条件**（三条任一即触发）：
  1. 出现无法收口的裸 SQL 通道（脚本/导出/三方工具直连）；
  2. 出现同一库内混租（Pool 真实启用）；
  3. 合规要求「数据库层可证明的隔离」。
- 这三条比「以后再说」有价值得多，因为它把 ADR-1 从偏好问题变成**可观测的触发条件**。

---

## 4. B 组：Schema、约束与迁移

### B2 表分类（`TENANT_SCOPED_TABLES` 手工清单）

| 产品 / 框架 | 做法 | 级别 |
|---|---|---|
| Citus | 建表后必须显式 `create_distributed_table(..., 'tenant_id')`；没声明的表就是本地表 | A |
| Rails `acts_as_tenant` | **逐模型** `acts_as_tenant :account` 显式声明，默认不启用 | A |
| Hibernate | `@TenantId` 显式标注字段，未标注即不参与过滤 | A |
| Supabase | 默认关，靠 Event Trigger 兜底 | A |

**判定：行业普遍是「显式声明 + 默认不启用」，这与我们「由 schema 推导、冲突即报错」一致，但要注意一个反直觉结论：**
默认不启用意味着**新表默认是共享表**，这正是 Supabase/Lovable 事故的根因。所以我们的生成器必须反转默认：**新表默认按租户表处理，共享表需要显式 `tenancy: shared` 并给理由**。这比「照搬行业」更进一步，且有多起事故作为依据。

### B3 / C4 破坏性变更拦截

| 产品 / 工具 | 做法 | 级别 |
|---|---|---|
| strong_migrations | 破坏性操作**默认阻断**，需 `safety_assured { }` 显式豁免；官方提示：豁免块与正确写法在 diff 中难以区分 | A |
| squawk | 迁移 SQL lint：`ACCESS EXCLUSIVE` 锁、`NOT NULL` 无默认、`ADD COLUMN ... DEFAULT` 等 | A |
| Atlas | `migrate lint` 的 destructive 分析器默认开启，plan 阶段拦截 DROP | A |
| gh-ost / pt-osc | 大表在线 DDL，避免长时间锁表 | A |

**判定：照搬，但把「豁免留痕」做成硬要求。**
- 白名单独立文件（`migrations/allow-destructive.yaml`），每条带 `reason` + `expires`。
- 豁免触发时写审计日志，并在 CI 输出里显著列出——**不能只靠代码里的一个空块**。

### C3 迁移编排（ledger + 幂等 + 断点）

| 工具 | 做法 | 级别 |
|---|---|---|
| Flyway | `flyway_schema_history` 记录版本、描述、**checksum**、执行时间、成功标记；内容改动 → `CHECKSUM_MISMATCH` 拒绝继续，必须 `repair` | A |
| Liquibase | `DATABASECHANGELOG` + checksum + `validCheckSum` 机制 | A |
| Atlas | `atlas.sum` 完整性文件 + `migrate apply --dry-run` | A |
| Alembic | `alembic_version` 单版本指针（**无逐脚本 checksum**，是它的已知弱点） | A |

**判定：路线图的 C3 缺了最关键的 checksum。**
「幂等 + 断点续跑」只解决「中断后能不能继续」，不解决「已应用的脚本被偷偷改过」。C3 应补：
- 每条迁移记录 `version + checksum + applied_at + success + instance_id`；
- 本地脚本内容变化 → 拒绝启动并报错（不是自动修复）；
- 修复只能走显式 `repair`（对应 Flyway），并留审计。

---

## 5. C 组：门禁与测试

### C1 静态门禁

| 观察 | 结论 | 级别 |
|---|---|---|
| EF Core 的 filter 被裸 SQL 绕过 | 静态扫描只能覆盖「源码里的 SQL 字面量」，覆盖不到运行期拼接与外部工具 | A/D |
| Supabase 选择「建表时强制」而非「扫描代码」 | 头部做法是**把强制前移到 DDL**，而不是靠 lint 兜底 | A |
| 我们已知正则在 f-string 上误报 | 纯文本门禁的信噪比会随时间下降 | D |

**判定：C1 从「主力防线」降级为「早期提示」。** 主力放在 A3（运行期改写，默认开）+ B1（建表即合规）。C1 保留，但只拦「新增文件里的裸 SQL」，且必须能一键白名单（带 reason）。

### C2 / C3 脚手架与两租户回归

| 观察 | 结论 | 级别 |
|---|---|---|
| Citus 的 Rails/Django 指南都要求「每张表带租户列 + 唯一约束带租户」 | 脚手架应把这条做成默认生成结果 | A |
| 各框架的多租户测试都以「租户 A 查不到租户 B」为最小用例 | 与我们的 C3 一致 | A/D |

**判定：照搬。** 把「跨租户用例」写进 schema 生成器的验收：生成的测试文件缺两租户用例 → 生成失败。

---

## 6. D 组：多实例运维

### D1 实例清单与误连防护

| 产品 | 做法 | 级别 |
|---|---|---|
| ServiceNow | instance 是运维与升级单元，有实例清单、克隆（clone）与家族升级 | A/B |
| AWS SaaS Lens | tenant registry 作为一等对象，记录租户→资源映射 | A |
| Argo CD ApplicationSet | cluster generator 把同一制品展开到 N 个集群 | A |
| Stripe | restricted key 限定资源与动作，凭据本身没有跨账号权限 | A |

**判定：清单必须是「配置即真源」（Git 里的 YAML），不是数据库里的一张表。**
理由：清单要参与部署（GitOps）、要能 diff、要能审计。用 DB 表当清单真源，等于让「清单」和「数据」共享同一个故障域。

### D3 迁移 fan-out

| 工具 | 做法 | 级别 |
|---|---|---|
| Flyway / Liquibase | 多数据源/多 schema 逐个应用，每个库独立台账 | A |
| Atlas | 每个目标库单独 `migrate apply`，配 `--dry-run` 预演 | A |
| Argo CD | 同一 Application 模板按集群展开，逐个同步并可单独回滚 | A |
| Terraform `for_each` | 同一变更展开到 N 个实例，plan 阶段可见全部影响 | A |

**判定：照搬「单制品 + 逐实例台账 + 逐实例可回滚」。**
关键不是「一次推给所有实例」，而是**每个实例有独立的成功/失败状态**，且失败不阻塞其他实例（失败隔离）。路线图的 D3 目前只写「幂等/断点/失败隔离」，应补「逐实例 ledger」。

### D4 漂移检测

| 工具 | 做法 | 级别 |
|---|---|---|
| Terraform | `plan` 做期望态 vs 实际态 diff；`-refresh-only` 只刷新不改 | A |
| Atlas | `schema diff` 比较期望 schema 与库内实际 | A |
| Liquibase | `diff` / `diff-changelog` | A |
| CloudFormation | drift detection 单独触发，结果按资源列出 | A |

**判定：照搬。** 我们现有 `sync_schema --check` 只比列，应扩到**索引 / 视图 / 触发器 / 唯一键**，否则「漂移」是片面的。

### D5 备份与恢复演练

| 产品 | 做法 | 级别 |
|---|---|---|
| AWS Well-Architected SaaS Lens | 把「恢复演练」列为必做项，RPO/RTO 必须有实测 | A |
| PostgreSQL | `pg_verifybackup` 可校验备份完整性 | A |
| Snowflake | zero-copy clone / Time Travel 把「恢复」缩短到秒级 | A |

**判定：验收标准从「有备份脚本」改为「有演练报告 + 实测 RTO」。** 没有演练的备份等于没有备份。

### D6 凭据与防误连

| 产品 | 做法 | 级别 |
|---|---|---|
| Stripe | restricted key + 审计 | A |
| PostgreSQL | 每实例独立角色 + 连接串限定 database；RLS 绑角色 | A |
| Vault | 动态凭据，短 TTL，按实例签发 | A |

**判定：照搬「凭据即边界」。** 具体到我们：每实例独立 SQLite 文件路径 + 连接前缀白名单 + 启动时校验「实例 ID ↔ 路径」一致，不一致直接拒绝启动。

---

## 7. E 组：Agent 侧

### E1 运维通道（plan-only + 审批）

| 产品 | 做法 | 级别 |
|---|---|---|
| Terraform MCP server | 默认只读；apply 需显式开启，另有 `auto_approve`、`is_destroy` 独立开关 | A |
| Kubernetes | `--dry-run=server` 做服务端预演，不落盘 | A |
| 主流 coding agent | 默认只读/需确认，写操作按工具粒度授权 | B |

**判定：照搬。** 迁移与部署默认 `plan-only`，`apply` 必须带审批令牌；破坏性操作（`is_destroy` 类）单独授权，不复用普通 apply 权限。

### E2 会话沙箱

| 产品 | 做法 | 级别 |
|---|---|---|
| AWS Lambda / Firecracker | 每次调用独立 microVM | A |
| gVisor | 用户态内核拦截系统调用 | A |
| E2B / AgentCore Code Interpreter | 每会话一个隔离执行环境，退出即销毁 | A/B |

**判定：P2 合理。** 本地开发期可先用「容器 + 只读挂载 + 无出网」近似，但要明确这是近似，不是等价。

### E3 记忆 / 上下文隔离

| 产品 | 做法 | 级别 |
|---|---|---|
| Mem0 | 四维作用域 `user_id / agent_id / app_id / run_id`，官方定性为「边界」而非标签 | A |
| LangGraph Store | namespace 是**元组**（如 `("users", uid, "memories")`），按前缀做物理分区 | A |
| Vertex AI Agent Engine | Session 与 Memory Bank 是两个独立资源，各自绑定作用域 | A |

**判定：照搬「命名空间即分区」。** 我们的 E3 应把前缀定为 `实例/租户/agent`，且落在**不同表或不同目录**，不是同一张表加 metadata 过滤——后者一旦过滤条件写错就是全量泄漏（与 MemLeak 论文结论一致）。

### E4 审计

| 产品 | 做法 | 级别 |
|---|---|---|
| Salesforce | Setup Audit Trail / Event Monitoring | A |
| AWS | CloudTrail 按账号记录 API 调用 | A |
| PostgreSQL | `pgAudit` 记录语句级审计 | A |

**判定：照搬四个字段：谁 / 哪实例 / 哪租户 / 改了什么（前后值）。** 且审计写入必须独立于业务事务（否则回滚会带走证据）。

---

## 8. 判定汇总

| 条目 | 行业对应 | 判定 |
|---|---|---|
| A1 去 `DEFAULT 1` 回落 | PG RLS / Hibernate / acts_as_tenant 均「无上下文即失败」 | **照搬，并写成不变量** |
| A2 读路径 | EF Core filter 覆盖 ORM、不覆盖裸 SQL | **调整目标**：不是补谓词，是收口到唯一入口 |
| A3 改写器默认 off | PG RLS 默认生效；Supabase 用 Event Trigger 强制 | **优先改默认值**，shadow 起步 + 到期 enforce |
| A4 唯一键/视图 | Citus 唯一约束必须含分布列；Supabase 视图默认不受 RLS 保护 | **照搬**，视图缺 tenant 即失败 |
| A6 库层兜底 | PG RLS + FORCE；SQLite 无 RLS | **降级措辞**，并给出迁 PG 三触发条件 |
| B2 表分类 | 行业默认「不声明即共享」→ 事故根源 | **反转默认**：默认租户表，共享需显式声明 |
| B3/C4 破坏性拦截 | strong_migrations / squawk / Atlas | **照搬 + 豁免留痕** |
| C1 静态门禁 | 头部把强制前移到 DDL | **降级为辅助** |
| C2/C3 脚手架与回归 | Citus 指南要求每表带租户列 | **照搬** |
| C3 迁移台账 | Flyway checksum + repair | **补 checksum**（当前缺失） |
| D1 实例清单 | ServiceNow 实例、Argo CD ApplicationSet | **照搬**，清单用 Git 配置 |
| D3 fan-out | Flyway 多库、Argo CD 逐集群 | **补逐实例 ledger** |
| D4 漂移 | Terraform plan / Atlas diff | **扩到索引/视图/触发器** |
| D5 备份 | SaaS Lens 要求演练 | **验收改为演练报告** |
| D6 凭据 | Stripe restricted key / Vault | **照搬「凭据即边界」** |
| E1 plan-only | Terraform MCP 默认只读 | **照搬** |
| E2 会话沙箱 | Firecracker / gVisor / E2B | **P2 合理，先近似** |
| E3 记忆隔离 | Mem0 四维 / LangGraph namespace 元组 | **物理分区，不用 metadata 过滤** |
| E4 审计 | CloudTrail / pgAudit | **照搬四字段** |

---

## 9. 需要落到路线图/深入设计文档的修改

1. **A1** 补一句：「无上下文 = 抛错或空集，回落默认租户不合法」。
2. **A3** 优先级说明改为「默认值本身就是缺陷」；`shadow` 起步，设 enforce 到期日。
3. **A6** 从「P2 可选项」改为「ADR-1 触发条件」，写入三条触发条件；删除「达到 RLS 等价强度」的表述。
4. **B2** 反转默认：新表默认租户表，`tenancy: shared` 需理由。
5. **C1** 标注「辅助防线，非主力」。
6. **C3** 增加 checksum + 显式 repair。
7. **D3** 增加「逐实例 ledger 与失败隔离」。
8. **D4** 漂移检测范围扩到索引/视图/触发器/唯一键。
9. **D5** 验收改为「演练报告 + 实测 RTO」。
10. **E3** 明确「物理分区，禁用 metadata 过滤」。

---

## 10. 未证实 / 不适用

| 项 | 说明 |
|---|---|
| Hibernate `CurrentTenantIdentifierResolver` 返回 null 的具体异常类型 | 未逐字核对，仅按「解析不到即配置错误」表述 |
| SQLite `authorizer` 在生产多租户中的成熟用法 | 未见一手案例，只作为「表级兜底」提及，不作为方案基础 |
| E2B / AgentCore 的具体隔离实现（容器 vs microVM） | 产品页口径，未取得架构文档 |
| 「所有头部公司都用 RLS」 | 不成立：Salesforce 用内核改写，Snowflake 用 account 隔离。RLS 只是共享库场景的主流解 |

---

## 11. 来源

| # | 材料 | 发布方 | 级别 |
|---|---|---|---|
| 1 | 9.28 System Administration Functions（`current_setting(..., missing_ok)` 语义）https://www.postgresql.org/docs/17/functions-admin.html | PostgreSQL | A |
| 2 | 5.8 Row Security Policies（`row_security=off` 报错而非绕过）https://www.postgresql.org/docs/15/ddl-rowsecurity.html | PostgreSQL | A |
| 3 | CREATE POLICY https://www.postgresql.org/docs/16/sql-createpolicy.html | PostgreSQL | A |
| 4 | Global Query Filters（`HasQueryFilter` / `IgnoreQueryFilters` / 限制）https://learn.microsoft.com/ef/core/querying/filters | Microsoft | A |
| 5 | FAQ：唯一约束必须包含分布列 https://docs.citusdata.com/en/v10.2/faq/faq.html | Citus | A |
| 6 | Multi-tenant Applications（每表带租户列）https://docs.citusdata.com/en/v8.3/use_cases/multi_tenant.html | Citus | A |
| 7 | Ruby on Rails 多租户迁移指南（唯一约束含 tenant_id）https://docs.citusdata.com/en/v8.0/develop/migration_mt_ror.html | Citus | A |
| 8 | Hardening the Data API（Dashboard 默认开 RLS，SQL/迁移不默认；Event Trigger 兜底）https://supabase.com/docs/guides/api/hardening-data-api | Supabase | A |
| 9 | Row Level Security（Auto-enable RLS for new tables）https://supabase.com/docs/guides/database/postgres/row-level-security | Supabase | A |
| 10 | Validate error codes：`CHECKSUM_MISMATCH` / repair https://documentation.red-gate.com/fd/validate-error-codes-287015530.html | Redgate Flyway | A |
| 11 | Hibernate 6 `@TenantId` 自动追加 where（二手整理）https://jpa-buddy.com/blog/hibernate6-whats-new-and-why-its-important/ | JPA Buddy | B |
| 12 | strong_migrations（破坏性默认阻断、`safety_assured` 无痕豁免问题）https://github.com/ankane/strong_migrations | ankane | A |
| 13 | Partition Memories by Entity（user_id/agent_id/run_id 作用域）https://docs.mem0.ai/cookbooks/essentials/entity-partitioning-playbook | Mem0 | A |
| 14 | 第三轮：各平台一手架构对照（cell / 实例 / 密钥 / agent 隔离） | 见同目录 | A/B |

---

## CHANGELOG

| 日期 | 变更 |
|---|---|
| 2026-11-21 | v1.0 创建：按 A/B/C/D/E 五组逐条对照头部产品与主流框架；产出 10 条文档修改项 |
