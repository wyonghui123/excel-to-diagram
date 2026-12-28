# 研究：PLM effectivity 与 EBOM↔MBOM 对账 —— 头部产品对标（2026-12-28）

> 服务规格：[spec-plm-config-effectivity-mbom-recon-2026-12-06.md](spec-plm-config-effectivity-mbom-recon-2026-12-06.md)（版本与修订记录以该文件题头及第 11 节为准）
> 目的：校准 D5「配置与 effectivity 深度」与 D2「EBOM↔MBOM 双结构对账」的头部产品口径，明确哪些能力应跟进、哪些只做只读对账、哪些明确不做。
> 方法：查阅 Windchill、Teamcenter、ENOVIA/3DEXPERIENCE、SAP、Oracle Agile、Aras、Arena 及 Odoo 的公开文档/产品页，并与仓库既有研究交叉核对。
> 日期：2026-12-28
>
> 证据级别：P0 = 官方产品文档/官方帮助/官方产品页；P1 = 厂商博客/公开镜像/仓库既有研究综合；P2 = 社区帖/第三方资料。
> 检索限制：本轮 PTC 官方页面返回 522/403，Windchill 条目沿用仓库既有研究引用并标注「本轮未复核」；SAP 官方 `help.sap.com` 未抓取，使用公开镜像 `help.freedsap.com`；ENOVIA 使用公开帮助镜像与用户社区帖；Oracle Agile 仅抓取用户指南目录（TOC），目录未出现某术语不等于产品不支持；Aras/Arena 使用官方产品页。

---

## 0. 结论摘要

1. **effectivity 的头部共性不是「只有日期」，而是「日期闸门 + 非日期参数 + 变型/选项 + 修订上下文」的组合，但各产品侧重不同**：
   - Windchill：既有研究记录为 Date / Serial / MSN / Block / Lot，行级非日期能力最完整；本轮未复核 PTC 页面。
   - Teamcenter：Usage BOM 厂商博客明确 effectivity 可按 date、unit、milestone 组织，且以 occurrence（发生）为中心；usage 可拥有独立生命周期/修订/发布。
   - SAP：BOM 变更号提供日期生效切片；参数 effectivity 提供时间区间与序列号区间（`SERNR`）两类标准类型；BOM usage 下 BOM 独立维护。
   - ENOVIA：本轮抓取的配置帮助镜像明确 Variant/Option Effectivity 与 Evolution Effectivity，并以配置上下文过滤；未在该页看到日期/序列号 effectivity。
   - Oracle Agile：用户指南目录出现 date effectivity / site-specific effectivity，未见 serial/unit 术语；目录不能证明其不支持。
   - Aras / Arena：公开产品页强调变型配置、修订比较、ECO 红线与 EBOM/MBOM 转换/对账，未展开日期/序列号 effectivity 细节。
2. **EBOM↔MBOM 的头部产品普遍把「结构转换/派生」与「差异识别/闭环」分开**：
   - Windchill：BOM Transformer 管理 eBOM→mBOM 的关联结构，检测并解决差异；支持复用、分支、等效发生链接。
   - Aras：Manufacturing Process Planning 从 EBOM 转换 MBOM，官方产品页明确 real-time EBOM/MBOM reconciliation indicators、automatic reconciliation、version-controlled MBOMs derived from EBOM、plant-specific MBOMs。
   - Teamcenter：统一 BOM 管理与 usage BOM，ECN 内可编辑一个或多个 BOM；本轮抓取的页面未给出公开的对账算法细节。
   - SAP：BOM comparison 以 primary/secondary BOM 做两套 BOM 的比较；BOM usage 独立维护，未见自动派生承诺。
   - ENOVIA：社区帖描述对过滤后的配置结构做比较（结构/属性/几何视图）；未提 EBOM/MBOM。
   - Oracle Agile：目录出现 BOM Comparison Report，并保留 Legacy BOM Comparison Report（单层）；说明单层与多层比较是不同能力层级。
3. **对本规格的直接结论**：
   - D5 保留现有日期闸门，新增行级 1:N 非日期 effectivity 子表；区间比较采用闭区间，纯数字按数值比较、其余按大小写不敏感字典序；先抽统一 `effectivity_resolver`，消除多服务重复 `_covers` / `_find_active_structure`。
   - D2 不把现有 `explode_structure` 改成无限深展开；新增递归 walker（源 `usage=engineering`、目标 `usage=production`），复用现有 diff 比较/汇总与接口；默认 `mode=single` 必须逐字段兼容。
   - EBOM→MBOM 派生、工厂级 MBOM、BOP、多学科 BOM、双向同步仍放在明确不做或 P4 可选边界，不因头部产品具备就提前建设。
   - 变型 effectivity 只做结构过滤表达式，不替代现有 CPQ 配置求解；`configuration.context_json` 可复用，`config_hash` 不变。

---

## 1. 分产品研究

### 1.1 PTC Windchill

**事实要点**

- Windchill Help `Setting Effectivity` 覆盖 Date / Serial / MSN / Block / Lot 等生效条件（既有研究引用；本轮 PTC 站点 522/403，未复核）。
- `Using the BOM Transformer` 与 `Transforming an eBOM into an mBOM`：BOM Transformer 管理 eBOM→mBOM 的关联结构，检测并解决差异；支持复用、分支、等效发生链接（既有研究引用；本轮未复核）。
- 既有研究还记录 Windchill 的 Options & Variants、Revision Rule、配置级变更管理等能力。

**对我方 D5/D2 的启示**

- D5：非日期 effectivity 必须是行级 1:N，而不是在结构行上堆稀疏列；序列号/批次等上下文需要独立子表与区间守卫。
- D2：头部口径不只是「比较出差异」，还包含「关联结构 + 差异闭环」；我方 P2 先做只读多层对账，P4 再考虑派生血缘，方向合理。
- 证据限制：PTC 官方页面本轮未抓取，具体字段/版本差异列入待验证清单，不作为唯一依据。

**来源**：[5][6][7][1]

### 1.2 Siemens Teamcenter

**事实要点**

- Teamcenter 2512 Usage BOM 厂商博客（本轮抓取）：BOM effectivity 可按 date、unit、milestone 组织；结构以 occurrence 为中心；Collaborative Parts 与 Part Usages 可拥有各自的生命周期/修订/发布；支持并发编辑，并在保持同步的同时分离设计件与 usage 件；页面未展开具体的比较/对账算法。
- Teamcenter Multi-BOM Edits 厂商博客（本轮抓取）：可在 ECN 内编辑一个或多个 BOM，支持 Replace All、redlines。
- 仓库既有研究：Teamcenter 生效上下文覆盖 units / date / market；统一 BOM 管理，EBOM/MBOM 同源治理；2606 引入 Copilot/BOM Agent。

**对我方 D5/D2 的启示**

- D5：我方已有 `usage` 字段方向正确，但只有日期闸门不够；需要把上下文扩展为统一 `effectivity_context`，并保持默认仅日期兼容。
- D2：ECN 可覆盖多个 BOM、支持红线/替换，说明「差异 → 变更单」闭环是头部共性；我方现有 `diff_structures → create_change → apply` 应保留并扩展，而不是另建对账对象。
- 证据限制：Teamcenter 博客未给出 serial/unit/market 的字段级模型与对账算法，相关条目只能作为方向性证据。

**来源**：[2][3][1]

### 1.3 Dassault ENOVIA / 3DEXPERIENCE

**事实要点**

- ENOVIA 配置帮助镜像（本轮抓取）：提供 Variant/Option Effectivity、Evolution Effectivity、Edit Configuration Context、Filter 等动作；相关能力需要 CFG 许可。
- ENOVIA 用户社区帖（本轮抓取，P2）：没有定义 effectivity 的对象在过滤后的结构中始终包含；可对过滤后的配置结构做比较（结构/属性/几何视图）；帖子未提 EBOM/MBOM。
- 仓库既有研究：ENOVIA 以 variant/options effectivity + evolution effectivity（模型版本）为主。

**对我方 D5/D2 的启示**

- D5：变型 effectivity 应定位为「结构过滤表达式」，不是 CPQ 求解器；我方 FR-D5-05 保持可选，且不得替代现有配置求解。
- D5：Evolution Effectivity 更接近模型/版本演进，不等同于序列号 effectivity；规格中不要把「修订规则」与「非日期 effectivity」混为一谈。
- D2：ENOVIA 的 compare 更偏配置结构比较；我方 EBOM↔MBOM 对账仍需独立口径，不能直接套用「配置结构比较」。
- 证据限制：帮助镜像页面未出现日期/序列号 effectivity，不能据此断言 ENOVIA 不支持。

**来源**：[8][9][1]

### 1.4 SAP

**事实要点**

- SAP Help 镜像 `Effectivity`（本轮抓取）：effectivity 由生效性/有效期与参数 effectivity 等机制管理。
- `Using Parameters to Define Effectivity`（本轮抓取）：标准参数 effectivity 包括时间区间与序列号区间两类；序列号参数示例为 `SERNR`；变更号日期生效与参数 effectivity 是不同机制。
- `BOM Usage`（本轮抓取）：不同 BOM usage 下 BOM 独立维护，可有各自的内部 BOM 编号。
- `Changing a BOM Header`（本轮抓取）：使用变更号修改 BOM 头时，系统按变更号切片头记录，旧记录写入 `valid_to`、新记录从 `valid_from` 开始，可同时看到两条记录。
- `BOMs for a BOM Comparison`（本轮抓取）：BOM 比较使用 primary/secondary BOM；不同 BOM 类别（Material BOM、Document structure、Equipment BOM、Functional location BOM、Order BOM、WBS BOM、Production order BOM）可参与比较。

**对我方 D5/D2 的启示**

- D5：日期闸门 + 序列号区间是头部常见组合；我方 `valid_from/valid_to` 保留为日期闸门，非日期区间放子表，与 SAP 的「日期生效 + 参数 effectivity」分层一致。
- D5：变更号切片历史记录说明「同一结构头多版本并存」是正常模型；我方已有 `item_structure_version_overlap` / `item_structure_version_ambiguous`，应保留而不是另起错误码。
- D2：BOM usage 独立维护与我方 `usage=engineering/production` 方向一致；BOM comparison 是两套 BOM 的字段级比较，不应自动改写或自动派生。
- 证据限制：SAP 官方帮助站点本轮未抓取，使用公开镜像；镜像内容未覆盖 BOM comparison 的层级深度与字段明细。

**来源**：[10][11][12][13][14][1]

### 1.5 Oracle Agile Product Collaboration

**事实要点**

- Oracle Agile Product Collaboration User Guide 目录（本轮抓取，P0 官方文档目录）：出现 date effectivity、site-specific effectivity、Effective BOM Explosion Report、BOM Comparison Report、Legacy BOM Comparison Report - Single Level Only；目录同时覆盖 revision 与 ECO 相关章节。
- 该目录未出现 serial/unit/block/lot effectivity 术语；但仅凭目录不能证明产品不支持。
- Legacy BOM Comparison Report 明确标注「Single Level Only」，说明单层比较与更完整的 BOM 比较是不同能力层级。

**对我方 D5/D2 的启示**

- D5：日期 effectivity 与站点/组织特定 effectivity 是成熟产品的基本盘；我方一期只做日期，P3 再做序列号/批次/块，节奏合理。
- D2：单层对账只能作为基线；头部产品已把多层比较与单层遗留报告区分开，我方 FR-D2-01 的多层对账是必要补课。
- 证据限制：本轮只抓取目录，未抓取正文；serial/unit 与 EBOM/MBOM 能力列入待验证。

**来源**：[15]

### 1.6 Aras Innovator

**事实要点**

- Aras Product Summary 官方产品页（本轮抓取，P0）：Variant Management 提供 Features/Options/Rules 与 configurator，并支持基于修订的比较（revision-driven comparison of resolved variants）。
- Manufacturing Process Planning：支持通过拖拽从 EBOM 转换 MBOM；官方页面明确 real-time EBOM/MBOM reconciliation indicators、automatic EBOM/MBOM reconciliation、version-controlled MBOMs derived from EBOM、plant-specific MBOMs。
- 该产品页未展开 date/serial/unit effectivity 细节。

**对我方 D5/D2 的启示**

- D2：EBOM→MBOM 派生 + 自动对账是头部产品真实能力，但我方当前只有同层 diff；P2 先做多层只读对账，P4 再做显式派生血缘，避免过早双写。
- D2：工厂级 MBOM 是 Aras 的独立能力，但我方明确列为非目标；如未来需要，应单独立项，不在本 spec 偷带。
- D5：变型配置与修订比较是头部常见组合；我方变型 effectivity 只做过滤，修订规则不建独立引擎。

**来源**：[16]

### 1.7 Arena PLM

**事实要点**

- Arena Engineering Change Management 官方产品页（本轮抓取，P0）：强调 BOM/ECO/AI item redlines、文件比较等变更管理能力。
- 仓库既有研究：Arena 以「修订 + 生效版本 + BOM 快照」为主，未显示序列号/单元 effectivity 深度。

**对我方 D5/D2 的启示**

- 中端/面向 ECO 的产品更强调修订、红线与生效版本，而不是完整参数 effectivity；我方 D5 的 P2 解释视图与 P3 非日期子表已覆盖主要价值点。
- 证据限制：官方产品页未展开 effectivity 数据模型；不能据此断言 Arena 不支持序列号。

**来源**：[17][1]

### 1.8 Odoo PLM（开源基线）

**事实要点**

- 仓库既有研究：Odoo PLM 提供基础 ECO 与 BoM 版本管理，effectivity 与 EBOM/MBOM 对账深度有限。

**对我方 D5/D2 的启示**

- 开源基线适合验证「基础变更 + 版本」路径，不适合作为 D5/D2 的头部对标；我方现有同层 diff 已高于该基线，下一步应按 Windchill/Teamcenter/SAP/Aras 的口径补齐多层与上下文。

**来源**：[1]

---

## 2. 跨产品对标矩阵

> 图例：强 = 公开资料明确支持核心场景；中 = 有相关能力但公开资料未展开或仅覆盖部分场景；弱 = 仅基础能力；未验证 = 本轮抓取资料未出现或未复核。单元格判断以 §1 与 §5 来源为准，不等同于产品完整能力清单。

| 产品 | 日期 effectivity | 序列号/批次/单元 | 变型/选项 | 修订规则/上下文 | EBOM↔MBOM 派生/血缘 | 多层/配置比较 | 差异闭环 |
|---|---|---|---|---|---|---|---|
| Windchill | 强 | 强（Serial/MSN/Block/Lot；本轮未复核） | 强 | 强（Revision Rule） | 强（BOM Transformer） | 强（关联结构差异检测） | 强（Detect and Resolve Discrepancies） |
| Teamcenter | 强（date） | 中（unit/milestone；serial 未验证） | 中/未验证 | 中（usage 级生命周期/修订/发布） | 中（统一 BOM + usage BOM；公开算法未展开） | 中/未验证 | 中（ECN 多 BOM 编辑/红线） |
| ENOVIA | 未验证（本轮页面未出现） | 未验证 | 强（Variant/Option Effectivity） | 强（Evolution Effectivity/配置上下文） | 未验证（社区帖未提 EBOM/MBOM） | 中（Filter and Compare Configured Structure） | 中（社区描述比较，闭环细节未展开） |
| SAP | 强（变更号/时间区间） | 强（SERNR 参数 effectivity） | 未验证（本轮 BOM 文档未展开） | 中（变更号切片、日期生效） | 中（BOM usage 独立；未见自动派生承诺） | 中（primary/secondary BOM comparison） | 中（比较报告，非自动闭环） |
| Oracle Agile | 强（date/site-specific） | 未验证（目录未出现） | 未验证 | 中（revision + ECO） | 未验证 | 中（BOM Comparison Report；Legacy 单层） | 中（ECO 关联） |
| Aras | 未验证（产品页未展开） | 未验证 | 强（Features/Options/Rules + configurator） | 中（revision-driven compare） | 强（MBOM derived from EBOM、自动对账、plant-specific） | 中/未验证（实时对账指标，层级未说明） | 强（real-time EBOM/MBOM reconciliation indicators） |
| Arena | 中（修订/生效版本，既有研究） | 未验证 | 弱/未验证 | 中（revision/ECO） | 弱/未验证 | 弱/未验证 | 中（ECO redlines） |
| Odoo PLM | 弱 | 弱 | 弱 | 弱 | 弱 | 弱 | 弱（基础 ECO/BoM 版本） |

**跨产品结论**

1. **日期 effectivity 是基线，非日期 effectivity 是分水岭**：Windchill、SAP 明确支持序列号/参数 effectivity；Teamcenter 支持 unit/milestone；Agile/ENOVIA 的公开资料侧重点不同。我方 P3 非日期子表的方向成立，但必须把区间语义、重叠守卫、上下文缺失行为定义清楚。
2. **变型 effectivity 与 CPQ 求解不是同一层**：ENOVIA/Aras 的变型配置能力不应被误读为「所有结构都必须走配置求解」；我方保留 `configuration` 求解器与结构过滤的分层。
3. **EBOM↔MBOM 的头部能力是「转换/派生 + 对账 + 闭环」**：Aras 与 Windchill 明确覆盖；SAP 更偏两套 BOM 比较；Teamcenter 强调统一 BOM/usage 与 ECN。我方 P2 先做只读多层对账，P4 才做派生血缘，符合投入顺序。
4. **单层比较是明确的历史基线**：Oracle Agile 的 Legacy BOM Comparison Report 标注 Single Level Only，印证我方从单层升级到多层是必要演进，而非重复建设。

---

## 3. 对本规格的影响与修订落点

### 3.1 需求与设计落点

| 研究发现/代码事实 | 对规格的影响 | 落点 |
|---|---|---|
| Windchill/SAP/Teamcenter 的非日期 effectivity 为行级或参数级 1:N | 保留 `item_structure_line.valid_from/valid_to` 日期闸门，新增 `item_structure_line_effectivity` 子表；区间闭区间、重叠守卫 R19、歧义 EFF_AMBIGUOUS | FR-D5-02、FR-D5-04、TR-002、§9.3.1 |
| SAP 变更号切片、Teamcenter usage 生命周期、Windchill Revision Rule | 不新建 Revision Rule 引擎；默认 `latest_active` 口径不变；结构头已有 `item_structure_version_overlap` / `item_structure_version_ambiguous` 保留 | FR-D5-04、FR-D5-06、§9.3.1 |
| ENOVIA Variant/Option Effectivity 与 Aras configurator | 变型 effectivity 仅做结构过滤表达式，不替代 CPQ；`configuration.context_json` 可复用，`config_hash` 不变 | FR-D5-03、FR-D5-05、§7.1、§9.3.1 |
| Teamcenter usage BOM、SAP BOM usage 独立维护 | 多层级对账按源 `usage=engineering`、目标 `usage=production` 分别解析；现有 `explode_structure` 是「单层 + 虚拟件穿透」，不能直接当多层展开 | FR-D2-01、§7.1、§9.3.2 |
| Windchill BOM Transformer、Aras EBOM/MBOM reconciliation | P2 先做多层只读对账与差异闭环；P4 再做显式派生血缘；工厂级 MBOM/BOP/多学科/双向同步仍为非目标 | FR-D2-01、FR-D2-05、FR-D2-07、§9.4 |
| SAP primary/secondary BOM comparison、Agile BOM Comparison、ENOVIA configured structure compare | 对账只读、不自动改写；默认 `mode=single` 必须与现有输出完全一致；新字段只在 `mode=multi` 出现 | FR-D2-02、FR-D2-03、FR-D2-04、NFR-002、IF-002 |
| 代码复核：effectivity 判定在 explode/select/`item_structure_rule_engine`/engineering_change 多处重复 | 抽取统一 `effectivity_resolver` 作为 P2 第一步，消除重复 `_covers` / `_find_active_structure` | §7.1、§9.3.3、§9.5 |
| 代码复核：`item_structure_line` 无 `uom_code` / `component_revision` 列；结构头 `base_uom_id` 不是行单位 | `uom_code` 取组件物料 `items.base_uom`；无法解析与 `component_revision` 标记 `not_applicable`，不误报差异 | FR-D2-02、§7.1、§9.3.2 |
| 代码复核：R17/R18 已被基本单位换算守卫占用；最新迁移为 v697 | effectivity 守卫改用 R19/R20；TR-002 用 v698、TR-003 用 v699 | FR-D5-04、TR-002、TR-003、§7.1 |
| 代码复核：`meta/api/` 无 `item_structure` 路由 | IF-001 需要新增路由与权限注册；effectivity resolve 用 `item_structure:read`，diff 沿用 `engineering_change:read` | IF-001、§7.1、§9.3.3 |
| 头部产品版本/字段差异与目录缺失 | 不把未验证项写成结论；列入待验证清单，实施前按目标版本复核 | §4、TBD-5 |

### 3.2 规格修订记录

规格各版本的修订摘要以 `spec-plm-config-effectivity-mbom-recon-2026-12-06.md` 第 11 节「修订记录」为单一真源，本文不重复抄录。

---

## 4. 待验证清单

| ID | 事项 | 当前证据 | 下一步 |
|---|---|---|---|
| V-1 | Windchill 目标版本的 effectivity 类型与字段（Serial/MSN/Block/Lot/Date） | 既有研究引用，本轮 PTC 页面 522/403 | 实施前按目标 Windchill 版本复核官方帮助 |
| V-2 | Teamcenter 目标版本 serial/unit/market 的字段级模型与 BOM 对账算法 | 2512 Usage BOM 博客仅给 date/unit/milestone 与 occurrence 方向 | 查目标版本官方文档/帮助；确认是否需在 `effectivity_context` 增加 market |
| V-3 | ENOVIA 是否支持日期/序列号 effectivity 及 EBOM/MBOM 对账 | 本轮帮助镜像未出现相关术语；社区帖未提 EBOM/MBOM | 查目标版本 ENOVIA 官方文档；避免把「未出现」当「不支持」 |
| V-4 | SAP BOM comparison 的层级深度、字段范围与 BOM 类别组合 | 镜像仅说明 primary/secondary 与可比较类别 | 查 SAP 官方帮助正文；确认是否多层、是否跨 usage |
| V-5 | Oracle Agile 当前 BOM Comparison 是否支持多层、是否支持 serial/unit effectivity | 仅抓取目录；Legacy 报告标注 Single Level Only | 抓取正文或目标版本文档；确认当前报告层级 |
| V-6 | Aras EBOM/MBOM 自动对账的匹配键、层级深度与 effectivity 支持 | 官方产品页为能力描述，无字段/算法细节 | 查 Aras 目标版本文档；只把已证实能力写入规格 |
| V-7 | Arena effectivity 数据模型（是否支持序列号/批次） | 官方产品页未展开；既有研究只记录修订/生效版本 | 查官方帮助；不作为本轮结论依据 |
| V-8 | 我方多层对账路径口径在真实 BOM 上的稳定性 | 规格暂定组件链 + 同级序号为主、行号展示/兜底 | 用真实 BOM 样本验证；对应规格 TBD-2 |
| V-9 | 头部产品版本差异 | 本轮抓取页面未绑定具体版本 | 对应规格 TBD-5，实施前按目标版本复核 |

---

## 5. 参考来源

| # | 来源 | 级别 | 本轮是否抓取 | 链接/说明 |
|---|---|---|---|---|
| [1] | 仓库既有研究：PLM 头部能力差距分析 | P1 综合 | 本轮读取 | `docs/specs/research-plm-leaders-capabilities-2026-12-06.md` |
| [2] | Siemens Teamcenter：Usage BOM for downstream collaboration | P1 厂商博客 | 是 | https://blogs.sw.siemens.com/teamcenter/usage-bom-downstream-collaboration/ |
| [3] | Siemens Teamcenter：Teamcenter multi-BOM edits | P1 厂商博客 | 是 | https://blogs.sw.siemens.com/teamcenter/teamcenter-multi-bom-edits/ |
| [4] | 仓库既有研究：Teamcenter PLM 对象模型 | P1 综合 | 本轮读取 | `docs/specs/research-teamcenter-plm-object-model-2026-12-06.md` |
| [5] | PTC Windchill Help：Setting Effectivity | P0 官方帮助 | 否（522/403） | http://support.ptc.com/help/windchill/r12.1.2.0/en/Windchill_Help_Center/changemanagement/ChgMgmtEffectivitySet.html |
| [6] | PTC Windchill Help：Using the BOM Transformer | P0 官方帮助 | 否（522/403） | http://support.ptc.com/help/windchill/r13.0.0.0/en/Windchill_Help_Center/mpmlink/ExpMPM_MPSBUsing.html |
| [7] | PTC Windchill Help：Transforming an eBOM into an mBOM | P0 官方帮助 | 否（522/403） | http://support.ptc.com/help/windchill/cloud/r12.0.2.0/en/Windchill_Help_Center/ExpMPM_EbomMbom.html |
| [8] | ENOVIA 配置帮助镜像：Edit Variants and Options Effectivity / Edit Evolution Effectivity / Edit Configuration Context | P2 公开帮助镜像 | 是 | https://help-3dexperience.aesvietnam.com/English/FmeUserMap/fme-r-ui-ActBar-Configuration.htm |
| [9] | ENOVIA 用户社区：Filter and Compare Configured Structure | P2 社区帖 | 是 | https://3dswym.3dexperience.3ds.com/post/enovia-user-community/filter-and-compare-configured-structure_oVZKRPHFRfaX7xVOoatUlA |
| [10] | SAP Help 镜像：Effectivity | P1 公开镜像 | 是 | https://help.freedsap.com/ENHELPhtml/PPBDBOM/Effectivity.html |
| [11] | SAP Help 镜像：Using Parameters to Define Effectivity | P1 公开镜像 | 是 | https://help.freedsap.com/ENHELPhtml/PPBDBOM/UsingParameterstoDefineEffectivi.html |
| [12] | SAP Help 镜像：BOM Usage | P1 公开镜像 | 是 | https://help.freedsap.com/ENHELPhtml/PPBDBOM/BOMUsage.html |
| [13] | SAP Help 镜像：Changing a BOM Header | P1 公开镜像 | 是 | https://help.freedsap.com/ENHELPhtml/PPBDBOM/ChangingaBOMHeader.html |
| [14] | SAP Help 镜像：BOMs for a BOM Comparison | P1 公开镜像 | 是 | https://help.freedsap.com/ENHELPhtml/PPBDBOM/BOMsforaBOMComparison.html |
| [15] | Oracle Agile Product Collaboration User Guide TOC | P0 官方文档目录 | 是 | https://docs.oracle.com/cd/E50306_29/otn/pdf/user/html_agaad/output/toc.htm |
| [16] | Aras Innovator Product Summary | P0 官方产品页 | 是 | https://aras.com/de-de/technology/platform/aras-innovator-product-summary |
| [17] | Arena PLM Engineering Change Management | P0 官方产品页 | 是 | https://www.arenasolutions.com/solutions/engineering-change-management/ |
| [18] | 仓库既有研究：SAP PLM 对象模型 | P1 综合 | 本轮读取 | `docs/specs/research-sap-plm-object-model-2026-12-06.md` |

> 注：SAP 页面使用公开镜像，ENOVIA 使用公开帮助镜像与社区帖；涉及实施硬约束仍以主规格、仓库 schema/配置与目标版本官方文档为准。PTC 条目本轮未复核，已在正文与矩阵中标注。
