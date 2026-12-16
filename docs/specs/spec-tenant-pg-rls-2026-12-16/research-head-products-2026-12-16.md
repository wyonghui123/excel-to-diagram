# 头部产品与一手资料补充研究：PostgreSQL RLS 多租户（2026-12-16）

> 目的：对 [spec.md](./spec.md) 做遗漏排查，只记录**对方案有增补/修正作用**的发现；不重复既有研究（`spec-tenant-model-2026-11-17/` 下已有 Salesforce/Shopify/ServiceNow/Google、Oracle/Spanner、智能体时代趋势等研究）。
> 研究方法：以官方文档/官方文档站与头部产品工程文档为主（PostgreSQL 官方、Supabase、AWS SaaS Factory / Aurora DSQL、Neon），第三方文章仅作线索。

---

## 1. 对标产品与它们的关键做法

| 产品/资料 | 做法 | 对本项目的意义 |
|---|---|---|
| **Supabase** | 面向暴露 schema 的表“默认必须启用 RLS + 显式 grants”；提供 Security/Performance Advisors 静态检查；文档强调 RLS 不用于业务筛选、只用于安全；提供 AI 提示词/最佳实践规范 | 印证“生成器 + 目录审计”路线；提供可直接照搬的 linter 检查项与性能写法 |
| **AWS SaaS Factory / Aurora DSQL 多租户 CRM** | Pool/Bridge/Silo 三模型；Pool 依赖一致的授权与查询强制；运行时使用最小权限 `app_runtime`（非管理员角色），支持 IAM 认证替代密码；指出 Pool 模型需额外埋点才能观测单租户资源消耗 | 支持三角色模型；补充“逐租户观测/资源治理”工作流与 IAM 认证远期项 |
| **Neon** | 多租户指南列出 database-per-tenant / schema-per-tenant / 共享表三条路线；RLS 指引要求自建 LOGIN 角色、无 `BYPASSRLS`、区别于内置角色 | 支持“应用角色非 owner、无 BYPASSRLS”；确认 Silo（database-per-tenant）作为未来大客户选项 |
| **PostgreSQL 官方 §5.10** | owner 默认不受策略约束（需 `FORCE`）；无策略时默认 deny；`SUPERUSER`/`BYPASSRLS` 永远绕过；`TRUNCATE`/`REFERENCES` 不受 RLS 约束；唯一/主键/外键检查始终绕过 RLS（covert channel）；`row_security=off` 在会被策略过滤时报错；策略引用其他表/行存在竞态与泄露风险 | 直接补充到角色权限、红线、测试 canary、侧信道与外键设计 |
| **社区/工具**（`pgrls`、`supabase-rls-check` 等） | 从 `pg_catalog` 静态审计 RLS 配置；典型检查如“有策略但 RLS 未启用（策略休眠）”“`USING (true)`”“`SECURITY DEFINER` 视图”“函数 search_path 可变”“逐行函数调用” | 作为 `test_rls_coverage.py` 检查项清单来源；不引入外部服务依赖 |

---

## 2. 发现的缺口与回填情况

| # | 发现 | 原方案是否有 | 回填位置 |
|---|---|---|---|
| 1 | **性能**：RLS 只负责安全，不作为筛选手段；显式 `tenant_id` 谓词 + `tenant_id` 索引应保留；策略里的稳定函数要包成 `(SELECT ...)` 走 initPlan，避免逐行求值 | 部分（提过索引） | spec §2 R2、§3.3、§5.4 |
| 2 | **策略休眠**：表上有 policy 但未 `ENABLE RLS` 时策略不生效，表面“已治理” | 无 | spec §5.2 第 3 项、§5.3 红队 |
| 3 | **`USING(true)` / 宽策略检查**：必须审计策略内容，而不只是“策略存在” | 无 | spec §5.2 第 2/8/9 项 |
| 4 | **视图 / 函数 / `search_path`**：非 `security_invoker` 视图以 owner 身份执行；`SECURITY DEFINER` 函数 owner 若高权限可绕过 RLS；可变 search_path 可劫持 | 部分（提过白名单） | spec §3.5、§5.2 第 6 项 |
| 5 | **物化视图不受 RLS 保护**：落地数据全量可读 | 无 | spec §3.5、§5.2 第 6 项 |
| 6 | **`TRUNCATE`/`REFERENCES` 不受 RLS 约束**（PG 官方明确） | 部分（已提回收 TRUNCATE） | spec §2 R3、§3.1、§5.3 |
| 7 | **引用完整性侧信道**：唯一/主键/外键检查始终绕过 RLS，可被用于探测他租户数据是否存在 | 无 | spec §3.6、§5.3、§6 风险 5 |
| 8 | **`row_security=off` 行为**：查询若会被策略过滤则报错，可用于备份/恢复防静默丢行与 CI canary | 无 | spec §5.4、§6 风险 13 |
| 9 | **策略不引用其他表/行**：PG 官方提示可能导致竞态/泄露 | 无（原计划仅简单谓词） | spec §2 R5、§3.3、§3.6 |
| 10 | **Pool 模型逐租户观测与噪声邻居**：PG 默认不知道哪个租户消耗资源；AWS 建议额外埋点 + 连接/速率限制 | 无 | spec §3.8、§5.4、§6 风险 12 |
| 11 | **平台默认行只读策略拆分**：不能把 `OR tenant_id = 0` 写进 `ALL` 策略（否则 USING 会让租户删改平台行），必须单独 `FOR SELECT` 策略 | 原方案只写了 OR，风险较高 | spec §3.3、§3.4、§5.2 第 8/9 项 |
| 12 | **`BYPASSRLS` 替代方案**：`meta_ops` 不授 `BYPASSRLS`，改用显式 `ops_platform` 策略（`pg_policies` 可见） | 无（原写 ops 角色） | spec §2 R3、§3.1、§3.3、§5.2 第 4 项 |
| 13 | **AI 时代基线**：Supabase 发布面向 AI agent 的 Postgres 最佳实践，把 RLS 作为必须由工具/规范强制的默认 | 已有反思（P0 建议） | spec §3.9、§5.1；后续同步 `.trae/rules` |
| 14 | **角色与认证**：Neon 要求自建非内置角色；Aurora DSQL 用 IAM 认证减少密码暴露 | 部分 | spec §3.1、§8 未决问题 7 |
| 15 | **分区直查**：父表策略不一定覆盖直查叶子分区；未来按租户分区时需专项验证 | 无 | spec §3.5、§5.2 第 10 项 |

---

## 3. 仍建议保留的“非头部产品常规做法”

以下不是从对标产品补出来的，但与本仓库相关，继续保留在 spec 中：
- 原 §4 的 `ALLOWLIST`/基线账本由改动方自签问题 → 改为人工审批 + 到期日（属于流程治理，不在本轮 PG spec 展开）；
- 静态扫描对 SQL 注释的漏洞（`/* tenant_id: ... */` 可放行）→ 在旧护栏退役前若有新增 offender，需先剥离注释再扫描（本轮未改代码，仅记录为技术债）。

---

## 4. 结论

对照头部产品与官方一手资料后，原路线 B 的主体（PG + FORCE RLS + 三角色 + 事务级上下文 + 生成器 + fail-closed + 分阶段门禁）无需调整；**新增/修正 15 项**，已全部回填进 [spec.md](./spec.md)，主要集中在：
1. 策略内容审计（休眠策略、宽策略、initPlan 性能写法）；
2. 视图/物化视图/函数/分区等对象级绕过面；
3. 引用完整性侧信道与 `row_security=off` 校验；
4. 平台默认行的“只读 vs 写”策略拆分与 `meta_ops` 显式策略；
5. Pool 模型下的逐租户观测与资源治理。

---

## Sources

- [PostgreSQL 19 Documentation — 5.10. Row Security Policies](https://www.postgresql.org/docs/current/ddl-rowsecurity.html)
- [PostgreSQL 18 Documentation — COPY](https://www.postgresql.org/docs/18/sql-copy.html)
- [Supabase Docs — Row Level Security](https://supabase.com/docs/guides/database/postgres/row-level-security)
- [Supabase Docs — Performance and Security Advisors](https://supabase.com/docs/guides/observability/advisors)
- [Supabase Docs — Database Advisors](https://supabase.com/docs/guides/database/database-advisors?lint=0010_security_definer_view)
- [Supabase Docs — AI Prompts: Create RLS policies](https://supabase.com/docs/guides/ai-tools/ai-prompts/database-rls-policies)
- [Supabase Docs — Securing your API](https://supabase.com/docs/guides/api/securing-your-api)
- [Supabase KB — RLS Performance and Best Practices](https://supabase.com/kb/troubleshooting/rls-performance-and-best-practices-Z5Jjwv)
- [Supabase Blog — Introducing: Postgres Best Practices for AI Agents](https://supabase.com/blog/postgres-best-practices-for-ai-agents)
- [AWS — Multi-tenant SaaS architecture: 4 building blocks](https://aws.amazon.com/isv/resources/building-blocks-of-multi-tenant/)
- [AWS Database Blog — Building a multi-tenant CRM with Amazon Aurora DSQL](https://aws.amazon.com/blogs/database/building-a-multi-tenant-crm-with-amazon-aurora-dsql/)
- [AWS Prescriptive Guidance — Implementing managed PostgreSQL for multi-tenant SaaS applications](https://docs.aws.eu/prescriptive-guidance/latest/saas-multitenant-managed-postgresql/saas-multitenant-managed-postgresql.pdf)
- [Neon Docs — Multitenancy with Neon](https://neon.com/docs/guides/multitenancy)
- [Neon Docs — Run RLS queries](https://neon.com/docs/guides/rls-query-execution)
- [PyPI — pgrls](https://pypi.org/project/pgrls/0.31.0/)
- [PyPI — supabase-rls-check](https://pypi.org/project/supabase-rls-check/)
- [Aliyun Hologres — Row-level security（分区直查说明参考）](https://help.aliyun.com/en/hologres/security-and-compliance/row-level-security)
