# 研究：AI 原生组织的目标与绩效管理（2026-12 趋势与落点）

> 日期：2026-12-15｜性质：**研究稿（趋势研究 + 落点建议）**，不含 DDL / 接口签名
> 用途：在 [B3 绩效与目标对标研究](research-hcm-performance-b3-2026-12-15.md)、[B3 实现规格](spec-hcm-performance-b3-2026-12-15.md)、[头部产品扩展研究](research-hcm-performance-leaders-2026-12-15.md) 已稳定的前提下，回答一个问题：**当组织变成「AI 原生 / 人机混合」，目标与绩效管理会怎么变，我们的统一目标模型与 B3 规格应该预留什么、不该提前做什么**。
> 方法：厂商官方文档 / 产品页与权威机构报告优先（标【官方】【机构】），厂商博客与媒体报道为旁证（标【厂商文章】【旁证】），检索不到的标【未验证】；访问日期均为 2026-12-15。
> 关联：[HR 知识库是否为智能体 AI 预留](research-hcm-kb-agentic-ai-2026-12-14.md)、[PII 权限模型跨领域适配](spec-pii-permission-adaptation-2026-12-15.md)。
> 非范围：不写 DDL、不改 B3 一期范围、不评估具体 LLM 采购与成本。

---

## §0 结论先行

1. **「AI 原生组织」尚无学术级统一定义，但业界内核已收敛为四件事**：智能按需可得（intelligence on tap）、人机混合团队（human–agent teams）、按「要做的工作/价值流」而不是职能来组织、以及由持续数据驱动的协调与重规划。微软把这类组织叫 Frontier Firm，并给出 work chart、human-agent ratio、agent boss、intelligence resources 等运营概念 [1][2][33]；麦肯锡叫 agentic organization，并单列「AI-native organization」的解剖研究 [3][5]；德勤强调运营模式从「控制」转向「持续协调」[7]。**这不是取消绩效管理，反而把「目标是否清楚、责任是否可归」推到更高优先级。**
2. **目标管理的第一变化：从「年度目标书」变成「持续重规划的价值议程 + 目标树」**。麦肯锡在 Talent to Value 框架上新增第五步「关注系统表现」，第一步要求把价值配置当作持续过程，动态跟踪 AI 在哪里创造/侵蚀优势 [4]。对目标模型的要求不是新增对象，而是**目标周期足够短、上级目标可随时重挂、AI 采用类目标可以挂在组织（ORG）上**。
3. **绩效对象从「员工」扩展成三层：人、AI 系统/智能体、人机协同系统**。HBR 中文版 2026-08 的三维框架 [8] 与麦肯锡「人与智能体两套互补绩效模型」[4] 指向一致：智能体看决策质量、可靠性、速度、成本；人看业务影响、定义与改进 AI 工作流的能力、合乎伦理地使用 AI、跨团队协作。**关键红线：智能体评估表与员工考核表不能混成一张表，否则两份评估都会失真 [8]。**
4. **智能体开始进入「组织台账」，和员工在同一平台被管理**。Workday Agent System of Record（ASOR）把 AI 智能体（含第三方）做成可注册、配置、激活、停用、追踪影响、管理成本、审计的中心化台账，并暴露使用与绩效数据 [11][12][14]；其 Check-In Agent 已用员工授权的连接器数据（邮件、Slack、文档、会议、Salesforce、GitHub、Jira 与 Workday goals）生成更具体的沟通草稿 [13]。**这意味着「数字员工」是独立对象，不是 employee 的新类型**。
5. **AI 使用/流畅度是否纳入绩效：出现分歧，但目前最稳妥的落点是「胜任力 + 成长型目标」，而不是「使用次数 KPI」**。SHRM 2025-12 报道两派观点：支持方认为 IC 看能否把 AI 有效整合进任务、经理看能否智能委派；反对方警告指标错位、刷使用量、某些岗位（财务、测试、招聘）强制用 AI 反而更差，替代方案是把 AI 流畅度当作岗位基本要求 [9]。Lattice 把 AI fluency 写进岗位胜任力（看决策方式、改进工作、更高层次贡献，而非使用量）[15]；Fortune 报道 Mimecast 约半数员工设了 AI 成长目标 [31]；Meta 被报道按角色定义 AI 技能与 AI 驱动的预期影响 [4]。
6. **产品侧 AI 正从「写作助手」走向「带证据的 agent 执行」**：Workday 有 Performance Agent（跨企业应用分析绩效数据、精简评审并建议动作）与 Check-In Agent（基于员工授权数据写 Check-in）[10][13]；Lattice AI Agent 从 1:1、反馈、目标、成长领域与历史评审生成评审草稿，Lattice MCP 让经理在对话里拉取 Salesforce/Notion/Jira 等上下文并起草、编辑、提交评审 [15]；Leapsome 的 AI 嵌入评审、调研、目标/OKR 与经理支持四类流程 [16]；北森用「岗位职责 + 上级目标 + 历史绩效」生成目标初稿、做 SMART/战略承接/上下对齐检查，并用目标达成、任务、日报、多源反馈生成评语 [22][23]。**共同前提不是模型，而是「结构化的证据链」——目标、反馈、1:1、Check-in、任务/项目产出与历史评审。**
7. **组织层出现了新的目标类别：AI 采用与 AI ROI**。HBR 引用调研称 91% 企业加码 AI、99% 列为最高优先级，但仅 18% 表示已实现高度可量化的业务价值 [8]；麦肯锡提到强生从约 900 个生成式 AI 用例中识别出 80% 价值来自 10–15% 的用例，并转向持续的战略规划 [4]。这验证统一 `goal` 的 `ORG` 主体是对的，同时提示二期需要「指标来源/度量方式」的表达（手工、连接器或系统指标），否则 AI 类目标只能停在文字层面。
8. **治理从「合规附录」变成「模型前置约束」**：欧盟 AI Act 把用于招聘筛选、绩效评估与监控、按个人行为分配任务、晋升/解雇等人事决定的 AI 列为高风险，用人单位作为 deployer 有按说明使用、确保输入数据适当、监控运行、保留日志、事先告知员工代表与受影响员工等义务 [25][26][27]；HBR 进一步主张每个智能体必须有明确的人类负责人，授权范围变更时评估表同步更新 [8]。**落到系统上就是：人在环、可解释、可追溯、权限不越界、评分不外包给模型。**
9. **对现有 B3 的判断：主干不需要为 AI 重写**。统一 `goal`（ORG/POSITION/EMPLOYEE）+ 周期/模板/评审 + 加权平均/手动覆盖 + 绩效档位校准 + 非匿名反馈 + 权限裁剪，本身已经是 AI 友好的骨架。**需要新增的是「证据链」与「AI 输出的草稿态 + 可追溯 + 人工确认」两条纪律**：先有可读的证据，才谈 AI 辅助；AI 永不直接写入最终评级、校准结果与薪酬结论。
10. **建议的分期**：B3 一期不变；**B3.5** 做评审参考束（原二期 P1 提前）、结构化证据来源字段、统计口径的宽严/偏差提示（不依赖大模型）、AI 调用审计位；**B4** 再做目标草稿与 SMART 校验、评语/总结草稿、Check-in 摘要、AI 采用类 ORG 目标与智能体台账（是否支持「数字员工」作为独立对象，需产品单独拍板，且不并入 `employees`）。

---

## §1 概念界定：什么是 AI 原生组织

### 1.1 三组权威提法

| 来源 | 提法 | 与目标/绩效相关的关键点 |
|---|---|---|
| 微软 Work Trend Index 2025 [1][2][33] | **Frontier Firm（前沿企业）** | ① 智能按需可得；② 人机团队，每个员工都是「agent boss」；③ **human-agent ratio**（人类监督与智能体效率的配比）成为新的经营指标；④ **work chart** 替代 org chart，按「要做的工作」而非职能组织；⑤ **intelligence resources** 职能，像 IT+HR 的混合体来管数字劳动力 |
| 麦肯锡 [3][4][5][6] | **Agentic organization / AI-native organization** | 人类与虚拟/物理智能体大规模并肩工作、边际成本近零；Talent to Value 新增第五步「系统表现」，人与智能体用两套互补的绩效模型；AI-native 组织中管理者占比约 14%，低于对照组的 17–23%（管理幅度变宽、判断与编排更值钱） |
| 德勤 [7] | **运营模式从控制到持续协调** | 五项转变：技术与业务领导更一体、工作在人机之间重新设计、更动态的资源配置、更深生态、更频繁的运营模式再设计 |

### 1.2 归纳：AI 原生组织的五个特征（与绩效域直接相关）

1. **目标按价值流/成果定义，并持续重规划**——价值池移动快于年度计划周期，目标配置要能连续重评估 [4]。
2. **人机混合团队是默认单元**——智能体有角色、职责、负责人、预算与成本，能被注册与停用 [11][12]。
3. **证据自动沉淀**——评审与反馈的原料来自系统里真实发生的产出与协作记录，而不是年底自述 [13][15]。
4. **反馈高频且闭环**——Check-in、1:1、持续反馈从「体验加分项」变成「评估数据底座」[13][16]。
5. **人的价值上移到判断、编排与问责**——边界识别、问题定义、校验 AI、为智能体行为负责 [4][8]。

### 1.3 要避免的误读

- **AI 原生 ≠ 用 AI 打分**：目前头部厂商的 AI 仍集中在草稿、总结、校验、提示与建议动作 [10][15][16][22]，没有一家把最终定级交给模型。
- **AI 原生 ≠ 取消正式评审**：相反，HBR 与麦肯锡都强调清晰的目标、可归责与留痕；只是评审的输入变了、频率变了、对象多了一层 [4][8]。
- **AI 原生 ≠ 组织架构图换成「工作图」就不用目标**：work chart 说的是组织方式，不是目标消失；目标仍是把战略翻译成可执行单元的最小载体 [1][4]。

---

## §2 目标管理怎么变

### 2.1 变化一：从「年度目标书」到「持续重规划的价值议程」

- 麦肯锡把「定义价值议程」从年度规划改成**持续过程**：动态跟踪 AI 在哪里创造或侵蚀优势，并快速把人和智能体重新部署到新兴机会上 [4]。
- 含义：目标周期会更短（季度/月度滚动），**目标树需要支持「上级目标在周期中途被替换/改写」**，而不是只支持期初一次性对齐。
- 对 B3：`goals.parent_goal_id` + 独立目标周期已经能承载；需在二期考虑「上级目标变更通知与影响视图」，而不是改表。

### 2.2 变化二：目标主体从三类扩到五类（含智能体与人机系统）

| 主体 | 现在（B3） | AI 原生组织的现实 | 建议 |
|---|---|---|---|
| 组织 ORG | ✅ 已有 | 新增 **AI 采用/AI ROI/治理** 类组织目标 [8] | 保持 ORG 主体；二期补「指标来源」 |
| 岗位 POSITION | ✅ 已有 | 岗位边界更快变化，岗位目标与技能要求联动 | 保持 |
| 员工 EMPLOYEE | ✅ 已有 | 目标里出现「把某流程改造成人机协同」这类新型目标 | 保持 |
| **AI 智能体** | ❌ 无 | 有角色、职责、负责人、成本、运行指标 [11][12][14] | **不进 `employees`**；二期单独立「智能体台账」域，绩效侧只读引用 |
| **人机协同系统** | ❌ 无 | 评估单元是「人 + agent + 流程」整体 [4][8] | 一期不建对象；用 **ORG 目标 + 团队目标 + 评审自由文本/标签** 表达 |

要点：麦肯锡明确指出绩效不再只归因于个人，而要问「系统表现如何」，但组织仍然需要**两套互补模型**而不是一张混合表 [4]；HBR 同样警告「一旦智能体评估表和员工考核表混为一谈，两份评估都会失去真实性」[8]。

### 2.3 变化三：目标质量从「经理把关」到「AI 预检 + 经理确认」

- 北森：输入工作方向后，AI 结合**岗位职责、上级目标、历史绩效**生成目标初稿，按 SMART 检查具体/可衡量，并检查是否承接战略、是否遗漏重点改进项、上下级目标是否真正对齐；对线下已确认目标可识别 Excel/PPT/图片/文档批量匹配到目标书字段 [22][23]。
- Leapsome：AI 嵌入 Goals & OKRs，提供目标建议与经理 Copilot [16]。
- Rhythms（厂商文章）：把 OKR 生命周期自动化——从战略起草上下文目标、从已连接工具自动更新进度、跨团队检测风险、从实时数据生成业务回顾 [32]。
- 对我们的含义：目标域要能被 AI 读懂的**结构化输入**是：目标树、岗位说明、历史评审评级与评语、技能要求、周期。这些 B3 都已具备或复用现有 `positions/employees/person_skill`，**不需要为新表**；但需要「AI 建议值 vs 人确认值」的可区分来源标记。

### 2.4 变化四：进度从「人工填报」到「自动同步 + 偏移检测」

- 自动进度同步在头部已是成熟做法（Betterworks 从 Jira/Asana/Salesforce/Google Sheets 同步、Culture Amp 级联目标进度汇总——见 [头部产品扩展研究](research-hcm-performance-leaders-2026-12-15.md) §3）。
- 智能体场景新增两个专属问题：**任务完成率**（输出满足验收标准且无需人工返工才算成功）与**目标偏移指数**（多步执行的智能体是否只顾优化可量化代理指标而偏离真实业务目标）[8]；德勤也建议为智能体建立五大类 KPI（运营、输出、思考效率等）[28]，学术侧提出 GCR（目标完成率）、自主性指数、多步任务韧性等任务无关指标 [29]。
- 对 B3：一期 `goals.progress_pct/current_value` 保持手工/接口更新即可；二期若要自动进度，摄入的是**外部指标读数**而非让 AI 改目标；目标偏移检测属于运行时监控（可观测性/agent ops），**不适合塞进绩效评估表**。

### 2.5 变化五：组织层新增「AI 采用与 AI 价值」目标族

HBR 给出的现状数据：91% 企业增加 AI 投入、99% 将 AI 列为最高优先级，但只有 18% 表示已实现高度可量化的业务价值；德勤 2026-01 报告称 84% 的企业还没有围绕 AI 重新设计岗位、流程与职业路径，仅 30% 设置了合理使用 AI 的绩效激励 [8]。这说明组织需要把 AI 目标写成**可度量、分层级**的：

| 层级 | 示例目标（ORG / 团队） | 度量方式 |
|---|---|---|
| 采用层 | 「Q3 前 60% 的客服工单由人机协同完成」 | 系统埋点 / 连接器读数 |
| 流程层 | 「将月结报告流程从 5 天压到 1 天」 | 流程实例时长 |
| 财务层 | 「AI 用例组合年度净收益 X」 | 财务口径 / 人工确认 |
| 风险层 | 「高风险 AI 用例 100% 完成人工复核与留痕」 | 审计记录 |

**不建议**把「AI 使用次数/Token 消耗」直接设为绩效指标——SHRM 报道的反对理由包括刷量、岗位不适配与激励错位 [9]。

### 2.6 对统一 `goal` 模型的启示（不改表，只列预留点）

- `owner_type` 未来可能扩展（AGENT / SYSTEM），**二期只允许加枚举，不把智能体塞进 `employees`**。
- 目标除了 `progress_pct/current_value`，需要能表达「这个进度的来源」：手工 / 外部连接器 / 系统指标。建议二期在 `goals` 增 `metric_source`（或独立 `goal_metric_readings`），保留单一目标表不变。
- 目标上的「AI 生成」要可识别：建议在目标/评语类文本字段旁预留 `generated_by`（`HUMAN / AI_DRAFT / AI_ASSISTED`）与输入引用，**审计上能回答「这句话是谁写的、依据是什么」**。
- 目标权重保持人工确认；AI 可建议权重，但不自动生效。

---

## §3 绩效评估怎么变

### 3.1 评估单元变成三层

HBR 三维框架 [8]（原文按「人的表现 / AI 系统与智能体 / 人机协同产出」三层，每层少量核心指标、按月或按季高频复盘、直接连到辅导、人员配置、晋升与工具治理）：

| 层 | 评估什么 | 代表指标（原文） | 落到系统 |
|---|---|---|---|
| 人类贡献 | AI 无法替代的能力 | 边界判断力（升级上报准确率、溯源得分、修正质量指数）；协同统筹能力（团队 AI 渗透率、流程优化贡献指数、人头产出比）；学习迭代速度（工具落地滞后时长、培训落地转化率、实验尝试率） | 作为 `performance_template_sections` 的 COMPETENCY/SUMMARY 评论内容或 `goals`；**不建议一期把上述指标全做成字段** |
| AI 系统与智能体 | 智能体自身表现 | 目标达成度（任务完成率、错误率、目标偏移指数）；可解释与可追溯（输出溯源率、复现得分、解释充分度）；上报处置质量（极端场景流转准确率、误上报率、人工干预支持率） | 属于「智能体台账 / agent ops」域，**不是员工的 `performance_reviews`** |
| 人机协同系统 | 组合产出是否优于单方 | AI 接管率、互补协同指数、价值归因占比 | 一期无对象；用 ORG 目标 + 团队评审体现 |

### 3.2 人类贡献的重新定义与「AI 流畅度」定位

- **风格与取向**：SHRM 调研显示 44% 的领导者认为未来评审中「数量与质量同等重要」，39% 认为会更看重质量；同时提醒「AI 让数量近乎无限，质量与意图才是稀缺」[9]。
- **把 AI 流畅度放进胜任力**：Lattice 的 AI fluency 胜任力明确「不看使用量，而看人如何做决策、如何改进工作、如何做出更高层次贡献」[15]；SHRM 的替代方案也是把 AI 流畅度当作岗位的日常要求而非单独指标 [9]。
- **已有实践**：Meta 定义每个关键岗位所需的技能与 AI 驱动的预期影响并据此评估 [4]；Mimecast 让约半数员工设定「AI 成长目标」（如取得 AI 流畅度认证、学会搭建团队智能体）[31]。
- **对 B3**：不需要新增对象——复用 `skills`（可加 AI 类技能项）+ `performance_template_sections`（COMPETENCY 区）+ 可选 `goals`（成长型目标）。**关键是不要在评分模型里内置「AI 使用率」类自动计分**。

### 3.3 证据链取代自评：为什么「评审参考束」从体验项升级为前置条件

- Workday Check-In Agent：把员工写的内容落到「实际做成了什么」，数据来自员工**授权**的连接（邮件、Slack、文档、会议、Salesforce、GitHub、Jira）以及 Workday goals；对经理则把泛泛的表扬推向具体、可行动的反馈 [13]。
- Lattice：AI Agent 从 1:1、反馈、目标、成长领域与历史评审生成完整草稿；MCP 允许经理在对话中拉取跨系统上下文并起草、编辑、提交评审 [15]。
- **结论**：没有「目标 + 自评 + 反馈 + 历史评审 +（可选）1:1/Check-in」这束结构化输入，AI 只能生成空话。我们在 [头部产品扩展研究](research-hcm-performance-leaders-2026-12-15.md) 列为 P1 的「评审参考束」应当被看作 **B3.5 的必需项**；一期即使不做 AI，先把它做出来也能立刻改善经理写作质量。

### 3.4 AI 在评估环节的四类角色与红线

| 角色 | 头部做法 | 系统约束（建议） |
|---|---|---|
| 草稿生成 | 评语/总结/Check-in 草稿 [10][13][15][22] | 只能写入草稿态；保存 `generated_by` 与输入引用；经理必须编辑/确认后提交 |
| 质量校验 | SMART、战略承接、对齐检查 [22][23]；评语完整性提示 | 只给「提示/警告」，不阻断人工判断；留痕每次提示 |
| 对话辅导 | Check-In Agent 把泛泛表扬推向具体反馈 [13]；Leapsome 经理 Copilot [16] | 走本人权限，不跨范围聚合 |
| 偏差与风险提示 | 360 宽严提示（见扩展研究）；评分分布异常 | 用统计口径（均值/标准差/宽严系数）即可，不必用 LLM；只提示不自动改分 |

**红线**：最终评级、校准后评级、晋升与薪酬结论必须由人做出并可追责；模型输出不得作为唯一依据 [8][25]。

### 3.5 AI 引入后的新风险（需写进治理条款）

- **指标错位与「绩效悖论」**：高度依赖 AI 的员工看起来产出很高，而放慢节奏校验 AI 输出、修正错误的人反而像效率低 [8]。
- **锯齿化能力边界**：有实验显示，当任务略微超出 AI 能力边界时，可用 AI 的一组给出正确答案的概率反而低约 19%；只看产出速度会鼓励员工把工作交给 AI 越过边界 [8]。
- **劣质速成品与同质化**：AI 让低质量内容充斥、增加接收方负担；反复接触有偏输出还会放大人固有的判断偏差 [8]；生成式评语也天然趋同（本稿归纳，非单一来源）。
- **员工防御与操纵**：某 AI 厂商调研中约 10% 员工承认会篡改数据刻意拉低 AI 表现；当 AI 被视为「削减人力的工具」，旧 KPI 会把人与 AI 置于对立 [8]。
- **监控感与信任**：同一套 AI 生成数据既用来辅导又用来算薪，员工会把评估视作监控；应明确区分「发展数据」与「薪酬决策数据」，并让员工知道采集了什么、怎么用、如何申诉 [8]。
- **责任漂移**：把 AI 写上的组织架构图后，管理者对 AI 产出的错误发现率下降、更依赖额外复核、并把责任归给 AI 系统本身——且这只在已经「制度化」把智能体当员工的组织里显著出现 [30]。**结论：必须给每个智能体一名明确的人类负责人，并定义高风险决定的最低复核标准与升级路径 [30]。**

---

## §4 产品与案例对标（2026-12 检索）

> 只列与「目标/绩效 + AI」直接相关的已检索能力；未公开细节的标【未验证】；效果数字（如提效百分比）未采纳为事实。

### 4.1 企业 HCM 套件

| 产品 | 已检索到的 AI 能力 | 证据 |
|---|---|---|
| **Workday** | ① **Performance Agent**：跨企业应用分析绩效数据，精简评审并建议动作；同期还有 Employee Sentiment Agent、Job Architecture Agent、Case Agent、Business Process Copilot [10]。② **Check-In Agent（Sana）**：用员工授权的邮件/Slack/文档/会议/Salesforce/GitHub/Jira 与 Workday goals 生成更具体的 Check-in，帮助员工写清「做成了什么」，帮经理把泛泛表扬变成可行动反馈 [13]。③ **Agent System of Record（ASOR）**：注册、配置（技能与访问权限）、激活、停用；定义角色职责、跟踪影响、管理成本、合规审计、查看使用与绩效数据；Sana 作为统一对话层，所有动作经 ASOR 路由以保持安全与可审计 [11][12][14]。④ 官方博客称 ASOR 让客户「像管理员工一样管 AI 智能体全生命周期」[14]。 | 【官方】 |
| **Oracle Fusion HCM** | ① Oracle AI for HCM：传统 + 生成式 AI 集合，覆盖招聘、人才管理、职业发展、服务交付等，强调保护敏感数据 [19]。② **AI Agent Studio**：用预置模板定制、自建或接入第三方智能体 [19][20]。③ 2026-08 发布新的 Fusion Agentic Applications 与 HR AI 智能体，覆盖人才管理（含 Work Architecture 等）[21]。④ 绩效域具体智能体行为细节【未验证】（公开资料仅到能力集合与 Agent 平台层）。 | 【官方】 |
| **SAP SuccessFactors** | 见 [头部产品扩展研究](research-hcm-performance-leaders-2026-12-15.md) §7：AI 洞察/写作/技能验证/情感分析/Joule/绩效准备智能体。本稿未新增检索。 | 【厂商页】 |

### 4.2 国际专业厂商

| 产品 | 已检索到的 AI 能力 | 证据 |
|---|---|---|
| **Lattice** | ① **AI Agent**：把已有绩效数据（1:1、反馈、目标、成长领域、更新）变成完整评审草稿 [15]。② **Lattice MCP**：经理不离开对话即可拉取目标、反馈、1:1、更新、历史评审，并结合 Salesforce、Notion、Jira 等外部系统上下文，起草、编辑、提交评审 [15]。③ **AI fluency 胜任力**：从「会不会用」转向「如何做决策、如何改进工作、如何贡献更高层次价值」[15]。 | 【厂商文章】 |
| **Leapsome** | AI 嵌入四类流程——Performance Reviews、敬业度调研、Goals & OKRs、Manager Support；具体包括 AI 生成评审问题、调研分析、目标建议、经理 Copilot「Leapy」[16]（该页为德文博客，为厂商自述）。 | 【厂商文章】 |
| **15Five** | Perform 含 AI 辅助评审、AI Agents，宣称连接 people context、work context 与组织上下文；具体 agent 行为细节【未验证】（需登录/演示）[17]。 | 【厂商页】 |
| **Betterworks** | AI 建议反馈（配合 nudges）、AI 推断的人才画像（实时、基于证据的技能识别与验证）、继任规划与人才档案 [18]。 | 【厂商页/手册】 |

### 4.3 国内头部

| 产品 | 已检索到的 AI 能力 | 证据 |
|---|---|---|
| **北森** | AI 目标助手：按岗位要求、历史绩效、同业标杆推荐目标内容/衡量标准/权重；结合岗位职责、上级目标、历史绩效生成目标初稿并做 SMART 检查；识别 Excel/PPT/图片/文档里的线下目标批量匹配字段；检查战略承接、遗漏改进事项与上下对齐 [22][23]。AI 绩效助手：识别自评/同事/上级角色，结合目标达成、任务、日报与多源反馈生成评语 [22]。另有 OGSMA 战略解码框架（目的→目标→策略→衡量→行动）[22 同站文章]。 | 【厂商文章】 |
| **飞书绩效** | 产品页强调「绩效 360°」：管理者可见员工 OKR、自评、重点工作产出、合作方 360° 环评，以及结果分布洞察与横纵向比较 [24]。**AI 相关具体功能本次未检索到官方说明【未验证】**（此前扩展研究引用的「360 评估人手松手紧提示」来自官方手册，仍属统计类提示）。 | 【厂商页】 |

### 4.4 判读

1. **套件厂商走「agent 台座」路线**：Workday/Oracle 都在建统一的智能体注册、权限、审计与编排层（ASOR / Agent Studio），绩效域只是其中一个应用场景。这提示「数字员工台账」如果做，应该放在平台级而不是绩效模块里。
2. **专业厂商走「上下文接入」路线**：Lattice MCP、Workday Check-In Agent 的竞争力在于接入 1:1、反馈、目标、历史评审以及 Jira/Salesforce/Slack 等工作系统——**本质是证据工程，不是提示词工程**。
3. **国内厂商走「目标质量 + 多源评语」路线**：北森把力气花在目标初稿、SMART、对齐校验和多源评语上，正好对应我们 B3 的输入结构（岗位、上级目标、历史评审、多源反馈）。

---

## §5 对现有 B3 / 目标域的落点建议

### 5.1 不动的部分（继续成立）

- 单一 `goal` 表 + `owner_type ∈ {ORG, POSITION, EMPLOYEE}` + `parent_goal_id` 目标树 + 目标周期与评估周期解耦。
- `performance_cycle → template/template_sections → review → participants/items/ratings` 骨架与 8 状态流程。
- 只计 `MANAGER` 评级、`WEIGHTED_AVERAGE` + `MANUAL`、有效评级 = `COALESCE(calibrated_level_id, rating_level_id)`。
- 校准一期只做绩效 3 档看板、非匿名反馈、权限三档与自助入口。
- 与供应商绩效「共享原语、分离对象」的结论同样适用于智能体：**不建多态大表**.

### 5.2 B3.5 建议增项（不改一期范围，按优先级）

| 优先级 | 增项 | 为什么现在做 | 最小做法 |
|---|---|---|---|
| P1 | **评审参考束** | 已从「体验优化」升级为 AI 前置条件（§3.3），也是经理写评审的实际痛点 | 评审详情聚合返回：本期目标树与进度、自评、已提交反馈、历史评审有效评级与摘要、（若有）任务/项目/产出附件；只读、按权限裁剪 |
| P1 | **AI 输出来源标记与审计位** | 所有厂商的 AI 都先出草稿；没有来源标记就无法审计与追责 [8][25] | 在评审项评论、总结、目标描述等文本表预留 `generated_by`（HUMAN/AI_DRAFT/AI_ASSISTED）与 `source_refs`（证据 id 列表）；所有 AI 写入走草稿接口，不直接落最终表 |
| P1 | **目标进度来源字段** | ORG 层 AI 目标需要外部读数（§2.5）；也为二期自动进度铺路 | `goals` 增 `metric_source`（MANUAL/CONNECTOR/SYSTEM）与可选 `source_ref`；一期仍只写手工值，兼容为空 |
| P2 | **统计口径的宽严/偏差提示** | 头部已在做（飞书 360 松紧提示），且**不依赖大模型**、可解释 | 在评审/校准视图给出评分人宽严系数（相对均值偏离）、部门分布、异常高分低分列表；只提示不改分 |
| P2 | **AI 辅助接口的权限同源** | 防越权聚合是 AI 辅助最大的风险点；Workday 也强调 agent 继承登录者权限与审批 [11][14] | AI 辅助读取一律走当前用户 `employee_data_scope` + 分区可见性裁剪；禁止跨范围聚合；记录调用日志 |
| P2 | **AI 流畅度类胜任力** | 若公司决定引导 AI 采用，走胜任力比走使用量 KPI 稳 [9][15] | 复用 `skills` 加 AI 类技能项 + 模板 COMPETENCY 分区；不需要新表 |
| P3 | **ORG 层 AI 目标样例与度量模板** | 帮助组织把 AI 投资写成可度量目标（§2.5） | 种子数据或模板，不加表 |

### 5.3 B4 以后再考虑（含需单独拍板的）

1. **AI 辅助具体功能**：目标草稿与 SMART/对齐校验（对标北森）、评语与总结草稿（对标 Workday/Lattice/15Five）、Check-in 摘要与面谈辅助、评审问题生成（对标 Leapsome）。共同前置：B3.5 的参考束与来源标记。
2. **智能体台账（数字员工）**：是否做「AI agent 作为组织成员/可被分配工作与目标」——参考 Workday ASOR 的注册、配置、激活、停用、owner、成本、使用与绩效数据 [11][12][14]。**建议作为独立的平台域（AI 资产/智能体治理）而不是绩效子表**，与 `employees` 分离；绩效域仅在需要时只读引用。
3. **人机协同系统指标**：AI 接管率、互补协同指数、价值归因占比 [8]——概念清晰但数据依赖高，列为观察项。
4. **自动进度连接器**：从 Jira/项目管理/CRM/数据平台采集指标读数——属于集成工程，先单点验证。
5. **明确不做**：AI 自动定级/自动校准/自动淘汰建议；把 AI 使用次数设为强制 KPI；把智能体与员工混在同一张评估表；在没有人工确认与留痕的情况下让模型写最终评语。

### 5.4 三期路线一句话

> **B3（一期）**：把目标、评审、校准、反馈的「记录与流程」做对 → **B3.5**：把「证据链 + 来源可追溯 + 统计提示」做出来（AI 友好底座）→ **B4**：在底座上加 AI 草稿/校验/摘要；智能体台账另立域、单独拍板。

---

## §6 治理、隐私与风险

### 6.1 法规基线：EU AI Act 把 HR 绩效类 AI 列为高风险

- 高风险场景覆盖：招聘/筛选（含定向广告、简历过滤、候选人评估），以及**绩效与行为的监控和评估、基于个人行为或特征的任务分配、晋升/解雇/劳动条件等决定** [25][26]。
- 对**提供商（provider）**：风险管理体系、技术文档、使用说明、准确性/稳健性/网络安全、人工监督设计、日志与透明度 [25][27]。
- 对**用人单位（deployer）**：按说明使用、确保输入数据适当、监控运行、保留日志、在部署前告知员工代表与受影响员工；发现超出可接受范围的风险时应停止使用并通知提供商与监管机构 [25]。
- 有限豁免（窄程序性任务、改进已完成的人类活动、检测偏差但不替代人类判断、为高风险评估做预备性任务）不适用于**对自然人进行画像**的 AI——而绩效评估本质上就是画像 [25 引述的论文归纳]。
- **本文不构成法律意见**：具体是否落入高风险、豁免是否适用、中国《个人信息保护法》/工会程序要求，需法务在立项时逐条确认。

### 6.2 产品与工程上的七条治理条款（建议写进 B4 AI 设计）

1. **人在环**：AI 只出草稿/提示；提交、定级、校准、晋升、薪酬必须由具名的人类完成。
2. **来源可追溯**：每段 AI 文本保存生成时间、模型/提供方、输入证据引用；可被审计回放。
3. **权限同源**：AI 辅助以当前用户的 `employee_data_scope` 与分区可见性运行，不跨范围聚合，不绕过审批。
4. **数据最小化**：连接器（邮件/IM/文档/代码库）接入必须是员工授权、可撤销、可查看「接入了什么」；否则不接。
5. **区分发展数据与决策数据**：用于辅导的原始信号与用于评级/薪酬的结果分开存储与授权；员工知道采集了什么、用于什么、如何申诉 [8]。
6. **禁止外包判断**：不对模型输出做自动化定级；如将来做任何自动化，需先完成高风险评估与人工监督设计（§6.1）。
7. **智能体有主人**：若未来引入智能体台账，每个智能体必须有明确的人类 owner、边界与升级路径；员工不对「系统在超出边界时的行为」单独承担责任，除非系统给了校验动力与工具 [8][30]。

### 6.3 与本仓库既有约束的衔接

- PII：评审、反馈、AI 输入引用涉及个人信息，读取与脱敏复用 [PII 权限模型跨领域适配](spec-pii-permission-adaptation-2026-12-15.md) 与 `employee_data_scope`。
- 审计：AI 草稿的生成/修改/确认三段都应有审计轨迹，沿用 `audit_aspect` 与平台事件。
- 知识库：此前的 [HR 知识库是否为智能体 AI 预留](research-hcm-kb-agentic-ai-2026-12-14.md) 结论（权限过滤前置、结构化元数据）同样适用于 AI 读取绩效证据。

---

## §7 未验证项与后续研究

| # | 未验证 / 待确认 | 影响 |
|---|---|---|
| 1 | Workday Performance Agent 的具体输入、输出与人工确认流程（仅有发布稿一句描述） | 影响我们对「AI 评审助手」交互的参考深度 |
| 2 | Oracle 绩效域具体 AI 智能体的行为级说明（官方仅见集合与 Agent Studio） | 同上 |
| 3 | 15Five AI Agents 的实际功能与数据范围（需登录/演示） | 同上 |
| 4 | 飞书绩效是否已上线 AI 功能及其边界 | 国内对标完整性 |
| 5 | Meta「按 AI 技能/影响评分」的细则（经麦肯锡引 Business Insider 二手） | 仅作方向参考，不作设计依据 |
| 6 | EU AI Act 对「绩效评估」高风险的具体适用与时间表（法务逐条复核） | B4 若做自动化排序/定级前的合规前置 |
| 7 | Workday ASOR 的数据模型细节（智能体记录有哪些字段、如何与 worker 关联） | 决定「数字员工台账」是否为独立域参考设计 |
| 8 | 「AI 原生组织」尚无学术共识定义，本稿 §1 为业界提法归纳 | 概念边界在后续研究中可能收敛 |

后续建议按需再开两篇小研究：① **绩效证据链与连接器权限模型**（邮件/IM/代码库/项目系统接入的人事数据治理）；② **智能体台账对象模型**（注册、owner、权限、成本、运行指标、审计，与 `employees` 的边界）。

---

## §8 来源（访问日期均为 2026-12-15）

1. 【机构】Microsoft, *2025 Work Trend Index Annual Report — The Year the Frontier Firm Is Born*（PDF）. https://assets-c4akfrf5b4d3f4b7.z01.azurefd.net/assets/2025/04/2025WorkTrendIndexAnnualReport_5.1_6813c2d4e2d57.pdf
2. 【旁证】36氪《微软年度〈工作趋势指数〉报告：前沿企业正崛起，与 AI 相关新岗位涌现》. https://m.36kr.com/p/3267575373697417
3. 【机构】McKinsey, *The agentic organization: Contours of the next paradigm for the AI era*（PDF）. https://www.mckinsey.com/capabilities/people-and-organization/our-insights/the-agentic-organization-contours-of-the-next-paradigm-for-the-ai-era
4. 【机构】McKinsey, *Rewiring talent strategy in the age of AI*（2026-06-18）. https://www.mckinsey.com/capabilities/people-and-organization/our-insights/rewiring-talent-to-value-in-the-age-of-ai
5. 【机构】McKinsey, *Fit for the race: the anatomy of an AI-native organization*. https://www.mckinsey.com/capabilities/people-and-organization/fit-for-the-race-the-anatomy-of-an-ai-native-organization
6. 【机构】McKinsey, *The seven operating truths of AI-native companies*. https://www.mckinsey.com/capabilities/business-building/our-insights/the-seven-operating-truths-of-ai-native-companies
7. 【机构】Deloitte Insights, *Rewiring the op model for AI*. https://www.deloitte.com/global/en/insights/topics/technology-management/rewiring-ai-operating-model.html
8. 【机构/媒体】Randy Bean、Erik Strauss、Randeep Singh，《别再只看产出数量了，AI 时代的考核要看这三层》，哈佛商业评论（腾讯新闻转载，2026-08-07）. https://view.inews.qq.com/a/20260807A042F700
9. 【机构】SHRM, *Is It Time to Measure AI Use During Performance Reviews?*（2025-12-08）. https://www.shrm.org/topics-tools/news/is-time-to-measure-ai-use-performance-reviews
10. 【官方】Workday, *Workday Illuminate Expands with New AI Agents for HR, Finance, and Industry*（2025-09-16 投资者稿）. https://investor.workday.com/files/doc_news/Workday-Illuminate-Expands-with-New-AI-Agents-for-HR-Finance-and-Industry-09-16-2025-2025.pdf
11. 【官方】Workday, *Workday Agent System of Record* 产品页. https://www.workday.com/en-us/artificial-intelligence/agent-system-of-record.html
12. 【官方】Workday 文档《设置时需考虑的事项：Agent System of Record》. https://doc.workday.com/admin-guide/zh-cn/workday-ai/-/-/-/setup-considerations--agent-system-of-record.html
13. 【官方】Workday 博客, *How Workday's HR Team Is Reimagining Workflows With Sana*. https://blog.workday.com/en-us/how-workdays-hr-team-is-reimagining-workflows-with-sana.html
14. 【官方】Workday 博客, *The Agentic Wave: A New Era of Workforce Management*. https://blog.workday.com/en-us/the-agentic-wave-new-era-workforce-management.html
15. 【厂商文章】Lattice Blog（AI Agent、Lattice MCP、AI fluency 胜任力等文章汇总页）. https://lattice.com/blog
16. 【厂商文章】Leapsome Blog, *Leapsome AI: Funktionen und Use Cases für People Teams*（2025-11）. https://www.leapsome.com/de/blog/product-updates-nov-2025
17. 【厂商页】15Five, *Perform* 产品页. https://www.15five.com/products/perform
18. 【厂商页】Betterworks, *2025 Solutions Brochure*（PDF）. https://www.betterworks.com/assets/2025/10/2025-SolutionsBrochure-FNL.pdf
19. 【官方】Oracle, *Oracle AI for Human Capital Management*. https://www.oracle.com/europe/human-capital-management/ai-at-work/
20. 【官方】Oracle, *Oracle AI for HCM Solution Overview*（PDF）. https://www.oracle.com/anz/a/ocom/docs/applications/human-capital-management/oracle-ai-hcm-cloud-overview.pdf
21. 【官方】Oracle, *Oracle Adds New Fusion Agentic Applications and AI Agents to Help Organizations Improve Talent Management*（2026-08-11）. https://www.oracle.com/bz/news/announcement/oracle-adds-new-fusion-agentic-applications-and-ai-agents-to-help-improve-talent-management-2026-08-11/
22. 【厂商文章】北森《绩效管理连续五年位居中国绩效管理 SaaS 市场第一》. https://www.beisen.com/news/723.html
23. 【厂商文章】北森《企业绩效管理难题怎么破?北森 AI 绩效助手助力目标量化与公正评价》. https://www.beisen.com/res/2417.html
24. 【厂商页】飞书 People / 飞书绩效. https://www.feishu.cn/product/people
25. 【机构】Baker McKenzie, *European Union: The EU Artificial Intelligence Act — Key takeaways for HR*（PDF）. https://www.bakermckenzie.com/-/media/files/insight/publications/2026/01/european-union_-the-eu-artificial-intelligence-act--key-takeaways-for-hr.pdf
26. 【官方】EU AI Act Service Desk, *Employment*. https://ai-act-service-desk.ec.europa.eu/en/employment-0
27. 【官方】EUR-Lex, *Rules for trustworthy artificial intelligence in the EU*. https://eur-lex.europa.eu/legal-content/EN/TXT/?uri=legissum:4762484
28. 【机构】Deloitte, *The measured leap: appraising AI agent impact with agent operations*（PDF）. https://www.deloitte.com/content/dam/assets-zone3/us/en/docs/services/consulting/2025/ai-agent-observability-human-in-the-loop.pdf
29. 【机构】arXiv 2511.08242, *Towards Outcome-Oriented, Task-Agnostic Evaluation of AI Agents*（PDF）. https://arxiv.org/pdf/2511.08242.pdf
30. 【机构】Wiles et al., *Putting AI on the Org Chart: Evidence on Delegation and Oversight*（PDF）. https://www.emmawiles.com/storage/ai_employee.pdf
31. 【旁证】Fortune, *How companies are adding AI to year-end performance reviews*（2026-12-07）. https://fortune.com/2026/12/07/first-companies-paid-workers-more-for-using-ai-now-its-showing-up-in-performance-reviews/
32. 【厂商文章】Rhythms, *How AI is Transforming Goal Management in 2026*. https://www.rhythms.ai/blog/how-ai-is-transforming-goal-management-in-2026
33. 【旁证】新浪科技《微软：2025 年工作趋势指数年度报告》（2025-09-25）. https://finance.sina.com.cn/tech/roll/2025-09-25/doc-infrrvkx1146444.shtml

> 注：厂商博客/手册中的能力为自述，效果与准确率未见独立验证；本稿仅将其作为「能力存在」旁证，不引用其效果数字。
