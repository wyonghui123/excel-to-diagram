# HR 知识库是否要为智能体 AI 预留：行业研究（2026-12）

- 日期：2026-12-14｜性质：**研究稿（判断 + 一期钩子建议）**
- 用途：回答「B6 知识库要不要考虑智能体 AI」，并给出对 [B6 规格](spec-hcm-hr-helpdesk-b6-2026-12-14.md) 的最小增量
- 方法：厂商官方文档优先，分析机构/媒体/判例为辅；证据分级：
  - **【官方】** 厂商官方文档/公告
  - **【第三方】** 分析机构、媒体、判例、工作论文
  - **【未验证】** 检索未找到可证实来源，不作结论依据
- 访问日期：均为 2026-12-14；厂商功能名以官方页面为准

---

## §0 结论

1. **一期不做 AI 功能，但必须做「AI 就绪」的数据结构。** 头部产品已把知识库从「内容仓库」变成「检索底座 + 智能体工具面」：ServiceNow 能生成/编辑/合并文章【官方】[1]，Oracle 能从事后工单生成知识【官方】[22]，Atlassian 能「找知识→生成带引用的解决计划→跨系统执行」【官方】[31]。这些能力的地基都是稳定的文章对象、可下推的权限标签、有效期与反馈信号。
2. **一期明确不做**：向量库/embedding 表、GraphRAG、agent 运行时、自动发布、AI 给雇佣决策建议。
3. **必须现在做（否则二期返工）**：稳定 ID + 版本 + 内容 hash、Markdown 正文、**检索前可下推的敏感级**、有效期/复审人、**带原因码与查询原文的反馈事件**、发布留痕与「AI 生成」标记、稳定分类编码。
4. **二期路线**：DB 全文检索 → hybrid（BM25+向量）+ rerank → 带引用 RAG 问答 → **supervised agent**（生成解决计划，人批准后执行）。
5. **红线**：
   - 权限过滤必须发生在**检索前**，不能只做 UI 遮蔽；
   - 答案必须带引用，无引用不生成；
   - AI 不输出录用/晋升/绩效评级等雇佣决策建议（EU AI Act 高风险边界）；
   - 不自研向量库，AI 层整体外采/托管。

**一句话**：一期把 `kb_article` 做成「**可被机器安全消费的政策对象**」，二期就能直接挂到任何 RAG/agent 上；如果只做成富文本 CMS，二期买哪家都要重做治理。

---

## §1 头部产品现状（功能名以官方文档为准）

| 厂商 | 写作辅助 | 搜索问答（带引用） | 自助 deflection | 智能体执行事务 | 知识缺口发现 | 内容治理 |
|---|---|---|---|---|---|---|
| Microsoft | △ | ● 声明式 agent 知识源 / Foundry IQ agentic retrieval【官方】[6][9] | △ | ● Foundry Agent Service SharePoint 工具【官方】[7] | ○ | ● 只返回用户有权限内容【官方】[6][7] |
| ServiceNow | ● Otto 生成/编辑/合并文章【官方】[1] | ● Navigation Assistant 逐字复述、不总结【官方】[4] | ● HRSD 场景【官方】[3][5] | ● Otto for HRSD【官方】[5] | ● Knowledge Gaps / Demand Insights【官方】[2][3] | ●【官方】[1] |
| Salesforce | △ | ● Prompt Builder + retriever【官方】[17][18] | ● HR Service / Employee Support【官方】[14][15] | ● Agentforce HR Service【官方】[15] | ○ | △ |
| Workday | △ 产品页提及生成/翻译【官方】[21] | ● Self-Service Agent【官方】[19] | ●【官方】[19] | ● 技能 + 安全组 + 运行时 API 权限【官方】[19] | ○ | ●【官方】[19] |
| Oracle | ● SR 知识增强助手生成文章【官方】[22] | △ | △ | ● AI Agent Studio（含人工审批节点）【官方】[23] | ● 从已解决 SR 识别缺口【官方】[22] | △ |
| Zendesk | ○ | ● | ● 自动化解决分层计费【官方】[23] | ● Specialized AI Agents【官方】[24] | ○ | ○ |
| Intercom | ○ | ● Fin【官方】[26] | ●【官方】[26] | ● Procedures/升级分支【官方】[27][28] | ○ | △ |
| Freshworks | ○ | ●【官方】[30] | ● | ● | ● 从升级对话诊断缺口【官方】[29] | ● 来源过滤检索【官方】[30] |
| Glean | ○ | ● ACL 镜像 + 查询时裁剪【官方】[32] | ● | △ A2A | ○ | ● verified 标记【官方】[33] |
| Guru | ○ | ● MCP Search/Ask【官方】[35] | △ | △ MCP 工具【官方】[35] | △ | ● Verification（verifier/频率/时间戳）【官方】[34] |
| Atlassian | △ | ● Request Resolver + 引用【官方】[31] | ● | ● supervised/autonomous 可选【官方】[31] | ● 缺口识别/起草【官方】[31] | ● 人复核发布【官方】[31] |
| SAP | ○ | ● Joule【官方】[36] | ●【官方】[36] | ● 自动建 case【官方】[36] | ○ | ○ |

**读法**：写作与执行已不稀缺，稀缺的是**缺口发现 + 治理信号**（ServiceNow / Freshworks / Atlassian 最产品化）。知识库的价值锚点不是「能写」，而是「能证明哪条内容可信、缺什么」。

---

## §2 能力分层与技术模式

| 层 | 内容 | 说明 |
|---|---|---|
| L0 内容 | 文章 + 分类 + 敏感级 + 状态 + 有效期 | AI 能力的天花板由这一层决定 |
| L1 检索 | hybrid（BM25 + 向量）→ RRF → semantic rerank【官方】[10] | 当前性价比最高；纯向量通常不如 hybrid |
| L2 RAG | chunk + embedding + top-k + 引用 | chunk 与元数据一起进 prompt【官方】[18]；文件不宜过大【官方】[8] |
| L3 Agentic RAG | 查询规划、子查询、多轮补检、答案合成【官方】[9] | 适合「一句话，答案散在 3 篇」 |
| L4 GraphRAG | 实体图辅助多跳检索【官方】[13] | HR 元数据天然有「员工—政策—法人—国家」图，但一期建图属过度设计 |
| L5 Agent runtime | 工具调用 + 编排 + 审批节点【官方】[23][31] | 必须配 supervised 模式 |

### 问答与执行的边界（建议作为产品红线）

- **可直接执行**：可逆、低金额、幂等、本人事务——查余额/假期、下载证明、提交信息变更。Workday 将「提交支持请求、查看缺勤」列为 Self-Service Agent 技能，并按安全组放权【官方】[19]。
- **必须 human-in-the-loop**：不可逆或影响他人权益——处分、薪酬调整、offer 审批、绩效结论、政策例外。Workday 用「技能 + 安全组 + 运行时 API 权限」三层约束，而不是给 agent 万能账号【官方】[19]。
- **推荐中间态**：agent 生成「带引用的解决计划」，人一键批准后执行（Atlassian supervised）【官方】[31]；合规内容可采用 ServiceNow「逐字复述、不总结」模式【官方】[4]。

---

## §3 治理与风险

| 风险 | 可证实做法/依据 | 对 B6 的含义 |
|---|---|---|
| 权限泄露（HR_ONLY/机密） | Glean ACL 镜像 + 查询时按登录用户裁剪【官方】[32]；微软只返回用户有权限内容、SharePoint 工具仅支持用户身份【官方】[6][7]；Workday 运行时双校验【官方】[19] | **敏感级必须是检索前置 filter**，不是 UI 遮蔽 |
| PII / 敏感信息 | OWASP LLM02:2025【官方】[37] | 文章正文与工单消息进入检索前需脱敏/排除 |
| 幻觉与溯源 | Foundry Groundedness/Relevance 评估器【官方】[11]；Request Resolver 强制引用【官方】[31] | 「无引用不生成」；评测集从现在开始积累 |
| 内容过期 | Guru verifier/频率/时间戳【官方】[34]；Glean verified【官方】[33]；ServiceNow AI 合并重复文章【官方】[1] | `expires_at`/`last_reviewed_at` 是 AI 前置条件，不是附属功能 |
| Prompt injection | OWASP LLM01:2025：RAG 与微调都不能完全缓解，含间接注入【官方】[37][38] | HRBP 自由录入正文是注入面；二期需输入/输出防护与来源审查 |
| 审计与可观测 | Oracle agent observability【官方】[23]；Zendesk 按自动化解决计量【官方】[23] | 记录 query/命中/引用/采纳/转人工 |
| 法规 | EU AI Act Annex III 第 4 点：招聘筛选、影响劳动关系条款的 AI 属高风险【官方】[40]；Article 6(3) 狭窄程序性任务可豁免，但对自然人画像一律高风险【官方】[39]；高风险适用日已推迟（独立系统 2027-12-02、嵌入产品 2028-08-02）【第三方】[41][42] | **纯知识问答/工单助手通常不落入高风险；一旦输出录用/晋升/绩效建议即进入高风险** → 本项目明确不做该产品线 |

---

## §4 效果证据（区分口径）

| 来源 | 数据 | 性质 |
|---|---|---|
| Intercom Fin | 全客户平均解决率 76%，头部 80–93%【官方】[26] | 厂商宣称；resolution rate 定义未统一 |
| Zendesk Specialized AI Agents | 可自动化最多 80% 工作流【官方】[24] | 厂商宣称；且把「自动化解决」做成计费分层【官方】[23] |
| Salesforce 客户故事 | Manager Agent 约 3,000 次咨询、准确率 74%、HR 工单同比降 50%【官方】[16] | 厂商客户故事；74% 是准确率，不等于自主完成率 |
| Gartner | 2029 年 agentic AI 可自主解决 80% 常见客服问题；91% 服务负责人面临上 AI 压力，58% 计划培养人工坐席审校 AI 内容【第三方】[43][44] | 预测/调研，非实测 |
| Gartner | 42% 企业计划 2026 年底前部署 agent，但仅 22% 从生成式 AI 获得显著价值【第三方】[45] | 调研 |
| Air Canada 案（Moffatt v. Air Canada） | 聊天机器人错误政策构成过失性虚假陈述，公司对网站信息负责【第三方】[46] | 判例旁证：答案错误由企业承担 |
| MIT NANDA《The GenAI Divide》 | 常被转述为「95% 试点失败」，原始口径是「95% 组织零回报」，媒体放大【第三方】[47] | 工作论文、方法学有争议，不作结论基础 |

**结论**：厂商数据只能证明「方向可行」，不能作为我们的收益承诺；一期不设 deflection 目标，先积累可度量信号（命中率、引用点击、转人工率、重复提问率、CSAT）。

---

## §5 对照 B6 v1.0：差距清单

| 能力 | B6 v1.0 现状 | AI 就绪判断 | 建议 |
|---|---|---|---|
| 稳定 ID | `id` + `article_no` | ✅ | 保持 |
| 版本/内容 hash | `version` | ⚠️ 缺 hash | 加 `content_hash`（重嵌入/审计/去重） |
| 正文格式 | `body`（Markdown 子集） | ✅ | 强制 Markdown，标题层级即 chunk 边界 |
| 分类 | 枚举 `kb_article_category` | ✅ | 保持稳定编码 |
| 权限标签 | `audience`（EMPLOYEE/HR_ONLY） | ⚠️ 粒度不足 | 升级为 `sensitivity`（PUBLIC/INTERNAL/HR_ONLY/CONFIDENTIAL），必须可下推检索 |
| 有效期/复审 | `expires_at` / `last_reviewed_at` / `owner_user_id` | ✅ | 保持；到期提醒进作业 |
| 反馈 | 文章上 `helpful_yes/no` 计数 | ⚠️ 无原因/查询原文 | 改为 `kb_article_feedback` 事件（原因码 + 查询原文 + 来源），计数读时聚合 |
| 查询日志 | 无 | ⚠️ 缺口挖掘缺原料 | 一期可只记「无结果查询」（走 feedback/搜索日志），二期补全量 |
| 发布留痕 | `status` + `published_at` | ⚠️ 缺审核人/AI 标记 | 加 `reviewed_by` / `reviewed_at` / `ai_generated` |
| 摘要写法 | `summary` 自由文本 | ⚠️ | 规范要求「一句话结论 + 适用范围」，提升未来答案质量 |
| 段落锚点 | 无 | 可选 | Markdown 标题自动生成锚点，供引用深链 |
| 向量/图谱 | 无 | ✅ 一期不做 | 二期外采检索层 |
| 评测集 | 无 | ⚠️ | 现在可手工维护 30–50 条 golden Q/A（每分类 3–5 条） |

---

## §6 对 B6 规格的最小增量（建议）

> 以下增量已体现在 B6 规格 v1.1；均为「字段/事件/约束」，不引入 AI 运行时。

**必须现在做（D-B6-16…20）**

1. **敏感级替代受众**：`kb_article.sensitivity ∈ {PUBLIC, INTERNAL, HR_ONLY, CONFIDENTIAL}`；员工侧只取 `PUBLIC/INTERNAL`，代理侧按权限取；**检索 SQL 必须带该条件**。
2. **内容指纹与来源留痕**：`content_hash`、`reviewed_by`、`reviewed_at`、`ai_generated`（布尔，默认 false，先留字段不用）。
3. **反馈事件化**：新增 `kb_article_feedback`（`article_id` / `helpful` / `reason_code` / `query_text` / `source` / `created_at` / `user_id`）；文章上的计数改为读时聚合，避免双源。
4. **摘要规范**：`summary` 必填（≤300 字），要求「一句话结论 + 适用范围」；空摘要不允许发布。
5. **答案引用锚点**：正文按 Markdown 标题渲染 `data-anchor`，一期只做前端锚点，不建 chunk 表。

**可选（低成本、有信号价值）**

- 记录「搜索无结果 / 低点击」查询（独立 `kb_search_log` 或用消息/审计表），为二期缺口看板供数。
- 同义词/别名表（如「年假/带薪年休假」）。
- 30–50 条 golden Q/A 评测集与固定抽样流程。
- 文章内「适用范围 / 不适用情形 / 生效日期」三段模板。

**明确不做（过度设计）**

- 向量库/embedding 表/语义缓存/chunk 表；
- GraphRAG 实体图；
- agent 工具注册表、prompt 版本管理平台；
- 自动摘要/自动打标流水线（一期没有评测集，无法验证收益）；
- 自动发布知识、AI 直接修改工单数据、AI 输出雇佣决策建议。

---

## §7 平台现状与建设方式

- 代码核实：当前仓库**没有产品级 AI/LLM 模块**（无模型网关、无向量检索、无 agent runtime）；只有测试基础设施与租户模型研究。B6 一期不引入这些依赖。
- 自建 vs 采购判断维度（按权重）：
  1. **权限模型耦合度**：检索必须吃 `sensitivity` + `org_scope` + 法人实体；外采系统需能接受源系统 ACL（微软/Glean 的解法）【官方】[6][32]；
  2. 数据驻留与合规；
  3. 计费可预测性（按 token vs 按自动化解决分层差异大）【官方】[23]；
  4. 评测/可观测是否开箱【官方】[11][23]；
  5. 上线速度与锁定风险。
- 建议：**知识库与检索自建（先 DB 全文/`ILIKE`），AI 层二期外采/托管**（检索托管 + 统一模型网关），**不自研向量库**。
- 二期技术路线：DB 全文 → hybrid + rerank → 带引用 RAG → supervised agent（生成解决计划，人批准后执行），每一步先补评测与审计再接生成。

---

## §8 待确认与风险

1. `sensitivity` 四档是否足够：是否需要「按法人实体/国家」再分层（二期用元数据标签扩展）。
2. 员工搜索是否允许命中 `INTERNAL`：建议允许，但 `HR_ONLY/CONFIDENTIAL` 永不进入员工检索。
3. `ai_generated` 是否一上线就采集：建议留字段 + 默认 false，二期启用时补录历史。
4. 搜索日志：一期是否落库（涉及存储与隐私），建议只记聚合指标，正文不落。
5. 评测集维护责任人：建议由 HR 知识管理员兼任（对应 Gartner 的「人工坐席转知识审校」趋势）【第三方】[44]。

---

## 来源（访问日期 2026-12-14）

1. ServiceNow, Explore ServiceNow Otto in Knowledge Management — https://www.servicenow.com/docs/r/zurich/servicenow-platform/now-assist-in-knowledge-management/exploring-now-assist-KM.html
2. ServiceNow, Configure skills for potential gaps — https://www.servicenow.com/docs/r/australia/servicenow-platform/now-assist-in-knowledge-management/configure-na-km.html
3. ServiceNow, Machine learning solutions for HR Service Delivery — https://www.servicenow.com/docs/r/australia/employee-service-management/hr-service-delivery/predictive-intelligence-for-hr-service-delivery.html
4. ServiceNow, Navigation Assistant AI voice agent — https://www.servicenow.com/docs/r/australia/employee-service-management/now-assist-for-hrsd/navigation-assistant-ai-voice-agent.html
5. ServiceNow, Use agentic workflows (Otto for HRSD) — https://www.servicenow.com/docs/r/zurich/employee-service-management/now-assist-for-hrsd/now-assist-hrsd-ai-agents-use-cases.html
6. Microsoft Learn, Add knowledge sources to your declarative agent — https://learn.microsoft.com/en-ca/plugins/knowledge-sources
7. Microsoft Learn, Use SharePoint with the Foundry Agent Service API — https://learn.microsoft.com/en-ca/AZURE/foundry/agents/how-to/tools/sharepoint
8. Microsoft Learn, Optimize Content Retrieval in Your Agent — https://learn.microsoft.com/he-il/plugins/optimize-content-retrieval
9. Microsoft Learn, Agentic Retrieval Overview – Foundry IQ — https://learn.microsoft.com/is-is/azure/search/agentic-retrieval-overview
10. Microsoft Learn, Hybrid Search Overview – Foundry IQ — https://learn.microsoft.com/fil-ph/Azure/search/hybrid-search-overview
11. Microsoft Learn, Built-in Evaluators Reference – Microsoft Foundry — https://learn.microsoft.com/en-us/azure/foundry/concepts/built-in-evaluators
12. Microsoft Learn, Add Microsoft 365 Copilot and agent experiences — https://learn.microsoft.com/en-us/sharepoint/dev/embedded/build/agent-experiences
13. Microsoft Learn, Create and query an entity graph – Foundry IQ — https://learn.microsoft.com/en-us/azure/search/agentic-knowledge-source-how-to-entity-graph
14. Salesforce, Agentforce Use Case: Employee Support — https://www.salesforce.com/agentforce/use-cases/employee-support/
15. Salesforce, Salesforce Launches Agentforce HR Service — https://www.salesforce.com/news/stories/agentforce-hr-service-announcement/
16. Salesforce, Customer story: Agentforce for HR/IT — https://www.salesforce.com/customer-stories/agentforce-for-HR-IT/
17. Salesforce, Achieving Reliable Agent Behaviour – Levels of Determinism — https://www.salesforce.com/in/agentforce/levels-of-determinism/
18. Salesforce Developers, Build and Test a Prompt in Prompt Builder — https://developer.salesforce.com/docs/ai/ground-agentforce-on-website/guide/aes-create-prompt.html
19. Workday, Set Up Self-Service Agent — https://doc.workday.com/admin-guide/en-us/workday-ai/agents/workday-built-agents/self-service-agent/set-up-self-service-agent.html
20. Workday, Introducing Sana from Workday — https://investor.workday.com/news-and-events/press-releases/news-details/2026/Introducing-Sana-from-Workday-Superintelligence-for-Work-That-Finds-Answers-Takes-Action-and-Automates-Workflows/default.aspx
21. Workday, Knowledge and Case Management — https://www.workday.com/pl-pl/products/human-capital-management/knowledge-case-management.html
22. Oracle, Generate Knowledge from Human-Resolved Service Requests（26D）— http://docs.oracle.com/en/cloud/saas/readiness/service/26d/bsvc26d/26D-b2b-service-wn-f50369.htm
23. Oracle, How do I use AI Agent Studio?（26B）— https://docs.oracle.com/en/cloud/saas/fusion-ai/26b/aiaas/how-do-i-use-ai-agent-studio.pdf
24. Zendesk, About automated resolution tiers — https://support.zendesk.com/hc/pt-br/articles/9570369117338
25. Zendesk Newsroom, Specialized AI Agents — https://www.zendesk.com/it/newsroom/articles/specialized-agents/
26. Intercom, Fin, the AI agent that resolves — https://www.intercom.com/drlp/ai-chatbot
27. Intercom, Transitioning from Fin Tasks to Procedures — https://www.intercom.io/help/en/articles/13459670-transitioning-from-fin-tasks-to-procedures
28. Intercom, Best practices for Fin Tasks — https://www.intercom.com/help/en/articles/10539969-best-practices-for-fin-tasks
29. Freshdesk, Improve knowledge base for AI Copilot agent — https://support.freshdesk.com/support/solutions/articles/50000014549
30. Freshdesk, Build and curate knowledge for AI agents — https://crmsupport.freshworks.com/support/solutions/articles/50000011712
31. Atlassian, AI for Service Management Guide — https://www.atlassian.com/collections/service/guides/ai-service-management
32. Glean Docs, Core security principles — https://docs.glean.com/security/security-principles
33. Glean Docs, How Glean accesses information — https://docs.glean.com/user-guide/assistant/how-glean-accesses-info
34. Guru, Verification — https://www.getguru.com/es/features/verification
35. Guru Developers, Connecting Guru to Your Chatbot — https://developer.getguru.com/docs/connecting-guru-to-your-chatbot
36. SAP, SuccessFactors Enterprise Service Management — http://global.sap.com/uk/products/hcm/enterprise-service-management.html
37. OWASP, 2025 Top 10 Risk & Mitigations for LLMs — https://genai.owasp.org/llm-top-10/
38. OWASP, LLM01:2025 Prompt Injection — https://genai.owasp.org/llmrisk/llm01-prompt-injection/
39. EU AI Act Service Desk, Article 6 — https://ai-act-service-desk.ec.europa.eu/en/ai-act/article-6
40. EU AI Act Service Desk, Employment — https://ai-act-service-desk.ec.europa.eu/en/employment-0
41. European Parliament, AI Act simplification measures（2026-06）— https://www.europarl.europa.eu/news/hr/press-room/20260611IPR45207
42. European Parliament Legislative Train, Digital omnibus on AI — https://www.europarl.europa.eu/legislative-train/spotlight-JD26/file-digital-omnibus-on-ai
43. Gartner, Agentic AI to resolve 80% of common service issues by 2029（2025-03-05）— https://www.gartner.com/en/newsroom/press-releases/2025-03-05-gartner-predicts-agentic-ai-will-autonomously-resolve-80-percent-of-common-customer-service-issues-without-human-intervention-by-2029
44. Gartner, Service leaders blend human strengths with AI（2025-12-17）— https://www.gartner.com/en/newsroom/press-releases/2025-12-17-customer-service-and-support-leaders-must-prioritize-blending-human-strengths-with-ai-intelligence-in-2026
45. Gartner, AI Context Platforms Close the Agentic AI Value Gap — https://www.gartner.com/en/articles/ai-context-platforms-agentic-ai-value-gap
46. ABA, BC Tribunal Confirms Companies Remain Liable for AI Chatbot Information — https://americanbar.org/groups/business_law/resources/business-law-today/2024-february/bc-tribunal-confirms-companies-remain-liable-information-provided-ai-chatbot/
47. Project NANDA (MIT), The GenAI Divide（工作论文镜像）— https://www.artificialintelligence-news.com/wp-content/uploads/2025/08/ai_report_2025.pdf

> 未验证项：ServiceNow Now Assist → Otto 的更名时间、Oracle Digital Assistant 是否并入 Agent Studio、Microsoft Viva 侧具体 agent 功能名；本文未将其作为论据。
