# 平台声明门禁遗留问题立项分析：加载期池校验 与 R21 扫描面

> 2026-11-23 · 性质：**独立立项 + 已实施** · 状态：已实施并回归通过（2026-11-23）
> 来源：P0-8b `inventory_issue` 收口回归时发现的 3 个红色用例，经溯源确认均早于本轮改动，本文单独立案细化。

## 0. 结论摘要

| 编号 | 问题 | 等级 | 影响 | 推荐方案 |
|---|---|---|---|---|
| L-01 | 加载期把 `doc_flow.pools` **声明**当作**引用**校验，新池必须在加载前已注册（鸡生蛋） | P1 | `METADATA_CONTRACT=enforce`（含全部测试进程）下 YAML 新池直接抛 `DeclarationError`；TP-08「新池零代码」能力失效 | 移除加载期声明校验，引用侧校验保留（规则行已覆盖） |
| L-02 | R21 全仓扫描「任何 UPDATE + 数量类列名」，误伤 6 处**业务投影/视图兼容触发器** | P1 | `lint_metamodel` 退出码 1 → `test_doc_flow_reversal_metamodel` 2 例红，阻断收口与 CI | 扫描面收窄到冲销实现 + 存量站点独立基线 |

两者均**不阻断 warn 模式下的业务运行**，但会阻断 enforce 环境启动与测试门禁，且分别削弱「声明式新池」与「R21 原边不可变」两个平台能力的可信度。

---

## 1. 证据与复现

### 1.1 复现命令（唯一入口，禁 pytest）

```
python d:\filework\test.py --file meta/tests/test_doc_flow_registry.py
→ 4 passed, 1 failed  (test_new_pool_only_in_yaml)

python d:\filework\test.py --file meta/tests/test_doc_flow_reversal_metamodel.py
→ 26 passed, 2 failed (test_lint_doc_flow_passes_on_real_schemas / test_lint_tool_exit_code_zero_for_doc_flow)
```

### 1.2 提交溯源（证明与 P0-8b 无关）

| 证据 | 提交 / 时间 |
|---|---|
| 池声明化与 YAML 优先 | `af08c6ee` 2026-11-21 19:18 |
| 声明面完整性闸门（加载期校验接入） | `9b1e6561` 2026-11-21 18:41 |
| R21 规则引入 | `ab4582fa` 2026-11-12 17:52 |
| 6 处 R21 命中文件最后修改 | `31377f3b`(v298, 11-19)、`81307515`(v302, 11-19)、`79167107`(delivery_discrepancy*, 11-20)、`887d85fb`(case_service，更早) |
| 本轮 P0-8b 提交 | `6f914332` 2026-11-23 13:43（未触及上述任一文件） |

结论：L-01 自 11-21 起、L-02 自 11-19 起即为红，属跨域存量问题。

---

## 2. L-01 加载期池声明校验

### 2.1 触发链

1. [yaml_loader.py#L4214](file:///d:/filework/excel-to-diagram/meta/core/yaml_loader.py#L4214)：单文件加载即调用 `validate_local_references(data)`，早于目录级注册。
2. [declaration_refs.py#L128-139](file:///d:/filework/excel-to-diagram/meta/core/declaration_refs.py#L128-L139)：逐个校验 `doc_flow.pools[*].pool` 必须 ∈ 快照池集合。
3. [doc_flow_registry.py#L106-109](file:///d:/filework/excel-to-diagram/meta/core/doc_flow_registry.py#L106-L109)：快照池 = `ALL_POOLS` 常量 ∪ 已 `refresh` 的声明池。
4. [yaml_loader.py#L4497-4498](file:///d:/filework/excel-to-diagram/meta/core/yaml_loader.py#L4497-L4498)：目录级 `refresh(objects)` 在**所有文件加载完之后**才执行。
5. [declaration_schema.py#L394](file:///d:/filework/excel-to-diagram/meta/core/declaration_schema.py#L394)：`METADATA_CONTRACT=enforce` 时抛 `DeclarationError`（[conftest.py#L37](file:///d:/filework/excel-to-diagram/meta/tests/conftest.py#L37) 在测试进程默认 enforce）。

### 2.2 根因

`doc_flow.pools` 是**注册来源**（registry 由它构建），却被当作**消费引用**去反查 registry。任何只在 YAML 里新增的池，在加载该文件时必然尚未注册 → 永真失败。

现有单测 [test_doc_flow_registry.py#L61-88](file:///d:/filework/excel-to-diagram/meta/tests/test_doc_flow_registry.py#L61-L88) 正是 TP-08 的目标场景（`drill_brand_new_pool`），说明设计意图与校验实现相互矛盾。存量 schema 未暴露该问题，是因为其池名均已在 `POOL_*` 常量表（[doc_flow_schema.py#L50-68](file:///d:/filework/excel-to-diagram/meta/core/doc_flow_schema.py#L50-L68)）。

### 2.3 影响面

- 测试/CI：所有 enforce 进程加载含**新池**的 YAML 即失败。
- 运行期：`warn`（生产默认）仅记 `[C1]` 告警，不阻断，但污染启动日志、掩盖真问题。
- 能力：TP-08「新池零代码」形同虚设，新池被迫回填 Python 常量，声明化收益归零。

### 2.4 方案对比

| 方案 | 做法 | 优点 | 缺点 | 风险 |
|---|---|---|---|---|
| **A（推荐）** | 删除 `doc_flow.pools` 的加载期校验（声明即注册）；引用侧校验保持不变 | 3 行内改动；语义正确；保留 fail-closed 主门禁 | 失去「池名拼写」兜底 | 低 |
| B | 两阶段加载：先全量解析→refresh→再逐文件校验 | 保留拼写检查 | 改核心加载器路径（启动热路径），回归面大 | 中高 |
| C | 预扫描目录内 `doc_flow.pools` 构造快照注入 `load_yaml_file` | 保留检查且不重排加载 | 需两次读文件/文本预解析，脆弱 | 中 |
| D | 把该问题写入 `.declaration_baseline.json` | 零代码 | 基线文件当前为空且「只允许缩小」，等于给闸门开后门 | 高（不推荐） |

**推荐 A**，依据：真正的「引用」校验已有两处且更精确——
[rule_declaration_validator.py#L663-673](file:///d:/filework/excel-to-diagram/meta/core/rule_declaration_validator.py#L663-L673)（规则行的 `source_bo/pool` 必须成对且 ∈ `get_pools(source_bo)`）与
[doc_flow_schema.py#L139-165](file:///d:/filework/excel-to-diagram/meta/core/doc_flow_schema.py#L139-L165)（启动期 `validate_pool_registry`，由 [app_registry.py#L934](file:///d:/filework/excel-to-diagram/meta/core/app_registry.py#L934) 调用）。移除声明期反查不会丢失任何真实门禁。

可选补充（非阻断）：`scripts/audit_declaration.py` 增加「声明池 vs 常量池」差集报告，供人工核对拼写，不进入加载路径。

### 2.5 验收

1. `test_doc_flow_registry.py` 5/5。
2. 新增用例：**规则行**引用未声明到该 `source_bo` 的池仍被拦（证明门禁未丢）。
3. 回归：`test_declaration_gate.py`、`test_bo_completeness.py`、`test_document_profile.py`、`meta/tests/integration/test_schema_migration_drift.py`。
4. 服务启动 smoke：`python scripts/service_manager.py restart` 后日志无新增 `[C1]` 告警。

---

## 3. L-02 R21 全仓数量列扫描

### 3.1 规则与实现

- 规则原文：`docs/specs/spec-bo-relation-metamodel-single-fact-2026-11-12.md#L318` ——「逆向/调整只能追加边，原边 immutable；任何 UPDATE 原单数量/状态视为违规」。
- 实现：[lint_metamodel.py#L819-837](file:///d:/filework/excel-to-diagram/meta/tools/lint_metamodel.py#L819-L837) 扫描 **`meta/` 全部生产 .py**，命中 `UPDATE <table> SET ... WHERE` 且 SET 子句含数量类列名（[#L122-127](file:///d:/filework/excel-to-diagram/meta/tools/lint_metamodel.py#L122-L127)：`quantity|qty*|*_qty`）即违规，白名单只有 1 条（[#L114-117](file:///d:/filework/excel-to-diagram/meta/tools/lint_metamodel.py#L114-L117)）。

### 3.2 6 处命中逐条定性

| # | 文件:行 | 语句要点 | 列 | 业务性质 | 是否冲销路径 |
|---|---|---|---|---|---|
| 1 | `meta/migrations/v298__shipment_unified_delivery.py:215` | `shipment_lines` 视图 `INSTEAD OF UPDATE` 触发器 → 同步 `delivery_lines` | `planned_qty` | 迁移期**视图兼容层** | 否 |
| 2 | `meta/migrations/v302__shipment_return_classification.py:312` | 同上触发器重注册 | `planned_qty` | 同上 | 否 |
| 3 | `meta/services/delivery_discrepancy_confirm.py:223` | 到货确认写收货事实 | `arrived_qty` / `rejected_qty` | 收货**事实投影** | 否 |
| 4 | `meta/services/case_executors/delivery_discrepancy.py:348` | 差异关闭（backorder_close）行计划量归零 | `planned_qty` | 业务处置（非红冲） | 否 |
| 5 | `meta/services/case_service.py:298` | 案件合计重算 | `total_qty` | 派生**投影** | 否 |
| 6 | `meta/services/case_service.py:312` | 行已处置量重算 | `qty_dispositioned` | 派生**投影** | 否 |

6 处均不在 `REVERSAL_PROFILES` / `reversal_primitives` / `reversal_orchestrator` 的冲销实现面内。

### 3.3 根因

R21 的语义是「**冲销**不得改写原单行」，但实现用「全仓 + 列名正则」近似，缺少两个上下文：

1. **路径上下文**：不区分是否为冲销/补偿实现；
2. **列语义上下文**：投影列（`arrived_qty`/`total_qty`/`qty_dispositioned`）与单据原始业务数量（`quantity`/`planned_qty` 原始行）同属 `*_qty` 命名，被一视同仁。

### 3.4 方案对比

| 方案 | 做法 | 优点 | 缺点 | 风险 |
|---|---|---|---|---|
| **A（推荐，主）** | R21 扫描面收窄为「冲销实现集」：`reversal_primitives.py` + `reversal_orchestrator.py` + `REVERSAL_PROFILES` 各档位登记的 handler 文件；其余 `meta/` 的命中降级为报告 | 与规则语义一致；不产生跨域误杀 | 需维护「冲销实现集」清单 | 中 |
| B | 收窄列判据为原单业务数量列白名单（排除投影列）并跳过 `INSTEAD OF` 触发器体 | 改动小 | 列白名单需随建模演进维护；#4 `planned_qty` 仍命中 | 中 |
| C（过渡，可叠加） | 新增独立 `R21_LEGACY_BASELINE`（6 条，带分类理由），与「补偿原语白名单」分离 | 立即恢复绿；阻止继续扩大 | 若不加收敛，长期漂移 | 低 |
| D | 把存量代码改成 `ds.update()` 规避扫描 | 零 lint 配置 | 治标不治本，且违背「单一写入口」可读性 | 高（不推荐） |

**推荐 A + C 组合**：本阶段先建 `R21_LEGACY_BASELINE` 恢复门禁绿并冻结存量；同一 PR 或紧随其后把默认扫描集收窄到冲销实现，让全仓扫描仅作为报告。长期方向是 B 的列语义化。

### 3.5 必须同步处理的耦合

[test_doc_flow_reversal_metamodel.py#L358-362](file:///d:/filework/excel-to-diagram/meta/tests/test_doc_flow_reversal_metamodel.py#L358-L362) 对 `R21_ALLOWLIST` 做**精确相等断言**，任何白名单调整都会连带失败。需改为结构性断言：

- 每条基线条目必须携带非空 reason，且 `(路径, 表)` ∈ 已知存量清单（防止扩大）；
- 新增反例：在冲销 handler 内 `UPDATE ... SET quantity = ...` 必须仍被拦（证明收窄未放水）。

### 3.6 验收

1. `test_doc_flow_reversal_metamodel.py` 28/28。
2. `python -m meta.tools.lint_metamodel --doc-flow`（或测试内 subprocess 同一入口）退出码 0。
3. 反向用例：冲销实现面内新增数量列 `UPDATE` 仍报 R21。
4. 基线/白名单净新增条目 = 批准的 6 条（代码评审可见）。

### 3.7 实施后口径（2026-11-23）

- **阻断扫描面**：仅 `meta/core/reversal_primitives.py`、`meta/core/reversal_orchestrator.py`
  （`R21_REVERSAL_IMPL_FILES`）内的数量列 `UPDATE` 判为 R21 违规，补偿原语白名单除外。
- **报告扫描面**：其余 `meta/` 生产代码命中只打印 `[doc-flow][R21 report]`，不阻断。
- **存量冻结基线**：6 条非冲销命中文件化到 `meta/schemas/.r21_baseline.json`
  （`version/owner/reason/expires_at/entries`），只减不增；单测对基线做结构性断言并冻结快照防扩大。
- 长期方向（冲销实现集自动反查、投影列 computed/readonly 豁免、CI 增量门禁）见 §6.3，
  记为 L2-6/L2-7/L2-8 后续推进，不在本次实施范围。

---

## 4. 任务拆分（待批准）

| # | 任务 | 文件 | 验收 |
|---|---|---|---|
| L1-1 | 移除加载期 `doc_flow.pools` 声明校验 | `meta/core/declaration_refs.py`（或 yaml_loader 调用处） | diff 仅该段 |
| L1-2 | 补「规则行引用未声明池仍被拦」单测 | `meta/tests/test_doc_flow_registry.py` | 新增 1 例通过 |
| L1-3 | L-01 回归 | 见 §2.5 四个文件 + 启动 smoke | 全绿 + 日志无新增告警 |
| L2-1 | 定义「冲销实现集」常量并收窄 R21 默认扫描 | `meta/tools/lint_metamodel.py` | 默认扫描集可枚举、可测试 |
| L2-2 | 新增 `R21_LEGACY_BASELINE`（6 条，分类理由） | `meta/tools/lint_metamodel.py` | 6 条全部带 reason |
| L2-3 | 精确断言改结构性断言 + 防扩大快照 | `meta/tests/test_doc_flow_reversal_metamodel.py` | 28/28 |
| L2-4 | R21 反向用例（冲销面内仍拦） | 同上 | 新增 1 例 |
| L2-5 | 文档回写：R21 扫描口径说明 | 本文件 §3、相关 spec 注记 | 口径可追溯 |

每个任务完成后用 `python d:\filework\test.py --file <对应用例>` 验证；涉及 lint 工具本身的改动追加 `--file meta/tests/test_doc_flow_reversal_metamodel.py`。

---

## 5. 风险与开放问题

| # | 风险/问题 | 处置 |
|---|---|---|
| 1 | 移除声明期拼写校验后，错别字池名不再阻断 | 由规则行引用校验兜底；可选 audit 脚本报告 |
| 2 | 「冲销实现集」硬编码易过期 | 首版显式常量 + 单测断言 profile 档位均能反查到实现；后续改为由 `doc_flow_rules.executor` 反查 |
| 3 | 测试精确断言变更属门禁语义调整 | 独立提交 + 评审可见 |
| 4 | `sync_schema --check --against db` 另有 20 条存量漂移（collab/inspection/work_plan/vendor_invoices 等） | **另案**，不在本立项范围 |
| 5 | 其他会话可能同时改 `lint_metamodel.py` / `declaration_refs.py` | 开工前确认工作区干净；只 stage 本任务文件；`[pm-authorized]` |

开放问题（编码前锁定）：

- Q1：是否保留「声明池 vs 常量池」拼写审计报告？（建议保留为报告，不阻断）
- Q2：R21 收窄后，全仓扫描要保留「报告级」还是完全移除？（建议保留报告级）
- Q3：L-01 与 L-02 是否同一 PR 交付？（建议分开两个提交，便于回滚）

---

## 6. 头部产品实践对照与建议修订（2026-11-23 补充）

### 6.1 模式一：声明先注册，引用后校验（两阶段激活）

| 产品/机制 | 做法 | 对我们的含义 |
|---|---|---|
| Kubernetes/Helm | CRD 必须先注册，之后才能创建该 kind 的资源；用 `crd-install` hook 或独立 CRD chart 把「注册」与「使用」拆成两阶段 | 与我们完全同构：`doc_flow.pools` 是注册面，加载期反查注册表 = 在注册前校验，顺序错误 |
| SAP S/4HANA | CDS 视图按依赖激活；激活报错（如 5140）需用 where-used list 找出依赖对象并重激活 | 声明面的「激活」应整体完成后，再做跨对象引用校验 |
| Salesforce Metadata API | 部署前 `checkOnly`（validate-only）干跑，不落库；依赖在包内解析后一次性 deploy | 拼写/引用审计应做成**不落库的干跑**，而非加载热路径的硬拦截 |
| Odoo | 模块 manifest `depends` 决定加载顺序，registry 构建后才可被引用；registry 与 DB 不同步直接报错 | 目录级 `refresh` 就是 registry 构建；单文件阶段不应查询 registry |

**修订建议**：L1-1 明确为 **A1「声明即注册」**（对齐 Helm CRD 顺序）；若团队坚持保留拼写检查，选 **A2 两阶段**（先全量注册 → 再统一引用校验，对齐 SAP 激活/Helm hook），并把 A2 列为备选而非默认。另新增**非阻断**的 `audit_declaration` 干跑（Salesforce checkOnly 模式）。

### 6.2 模式二：已过账单据不可原地改，纠正 = 新单据

| 产品/机制 | 做法 | 对我们的含义 |
|---|---|---|
| SAP FI（FB08） | 反冲后原凭证不可改；禁止直接修凭证，只能取消 → 重新过账 | 「原单 immutable + 红字单」方向正确 |
| Oracle Fusion Subledger | Final 状态分录可反冲（借贷对调/变号）；原分录与更正分录成对呈现、可对照 | 与我们「红字单 + 关联」一致；建议报表层显式呈现原单/红字对照 |
| NetSuite | void 走 reversing journal；void 后原交易不得再做影响总账的修改；反冲分录与原分录永久关联、不可直接编辑 | 与 `reverse_policy` / `doc_effect` 契约一致 |
| 事件溯源（Azure 架构中心） | 事件永不更新，撤销 = 追加补偿事件 | R21 的「只追加边」就是该原则的落地 |

**修订建议**：R21 的语义边界应明确为「**冲销/补偿实现面**」，而非全仓；投影列（`arrived_qty`/`total_qty`/`qty_dispositioned`）本质是事实投影，应在 schema 中标记 computed/readonly 并让 lint 豁免——这与本项目「事实与投影分离」原则一致，也对齐 Oracle「原分录 + 更正分录对照」而非改原单的建模方式。

### 6.3 模式三：架构规则用 fitness function + 冻结基线

| 产品/机制 | 做法 | 对我们的含义 |
|---|---|---|
| ArchUnit `FreezingArchRule` | 首次运行冻结全部存量违规（测试通过）；之后只对**新增**违规失败，并支持基线逐步缩小 | 与 R21 存量 6 站点处置方式一致，但基线应**文件化、可审查、只减不增** |
| Semgrep `--baseline-commit` / `nosem` | 只报告基线提交之后的增量；行内注释定点豁免；存量问题进 triage 流程 | 全仓扫描保留为报告级（Semgrep triage 思路），门禁只卡增量与冲销面 |

**修订建议**：
- L2-2 基线形态改为 `meta/schemas/.r21_baseline.json`（字段：`version/owner/reason/expires_at`，与既有 `.declaration_baseline.json` 风格一致），禁止代码内散落 dict；提供仅允许「人工审查后缩小」的更新命令。
- 新增 **L2-6**：把「冲销实现集」显式化（`REVERSAL_PROFILES` 各档位 → handler 文件可枚举），并加测试断言「档位新增必须能被反查到实现」，避免扫描面过期。
- 新增 **L2-7**：在 schema 侧把投影列标记 computed/readonly（复用 `readonly_always`），R21 对投影列豁免，写进规则说明。
- 新增 **L2-8**（可选）：CI 采用「基线增量门禁」——全量 lint 仅报告，阻断条件 = 冲销面违规 或 基线外新增。

### 6.4 结论

行业实践支持本立项的 **A（L-01）/ A+C（L-02）** 方向，但给出两点修正：

1. L-01 的推荐表述应改为「声明即注册（A1）」，两阶段（A2）仅作为需要拼写门禁时的备选；
2. L-02 的基线应从「代码白名单」升级为「文件化冻结基线 + 只卡增量」，并同步把投影列从判据中豁免。

### 6.5 参考来源

- Helm：CRD 必须先注册后使用、`crd-install` 两阶段 — https://v3.helm.sh/docs/topics/charts/ 、 https://v3-1-0.helm.sh/docs/chart_best_practices/custom_resource_definitions/
- Salesforce：Metadata API validate-only / checkOnly 干跑 — https://developer.salesforce.com/blogs/2025/10/master-metadata-api-deployments-with-best-practices
- SAP：CDS 激活依赖与 where-used 重激活 — https://www.dberror.org/sap-s4hana/5140/
- SAP FB08：反冲后原凭证不可改、只能取消→重过账 — https://www.sappane.com/kdict/modules/76/16/06/fb08
- Oracle Fusion Subledger：Final 状态反冲、借贷对调/变号 — https://docs.oracle.com/en/cloud/saas/financials/26b/fausl/using-subledger-accounting.pdf
- NetSuite：reversing journal、void 后原交易不可改 — https://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_N1471552.html 、 https://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/bridgehead_N1469460.html
- Azure 架构中心：事件不可变、纠正=补偿事件 — https://learn.microsoft.com/en-ca/azure/architecture/patterns/event-sourcing
- ArchUnit `FreezingArchRule`：冻结存量、只拦新增 — https://www.javadoc.io/doc/com.tngtech.archunit/archunit/1.3.1/com/tngtech/archunit/library/freeze/FreezingArchRule.html
- Semgrep：`--baseline-commit` 增量与 nosem 豁免 — https://semgrep.dev/docs/cli-reference 、 https://semgrep.dev/docs/semgrep-code/triage-remediation/
- Odoo：模块依赖加载顺序与 registry — https://www.odoo.com/lt_LT/forum/pagalba-1/upgrade-to-19-issue-294967

---

## 7. 执行结果（2026-11-23）

### 7.1 任务完成情况

| # | 任务 | 产物 | 结果 |
|---|---|---|---|
| L1-1 | 移除加载期 `doc_flow.pools` 声明校验（A1 声明即注册） | `meta/core/declaration_refs.py`：删除声明期反查、移除 `_pool_names`/快照 `pools` 字段、更新模块口径 | 完成 |
| L1-2 | 引用侧门禁未丢单测 | `test_doc_flow_registry.py`（规则行引用未声明池仍被拦）、`test_declaration_references.py`（声明新池不再被拦） | 完成 |
| L1-3 | L-01 回归 | 见 7.2 | 全绿 |
| L2-1 | 冲销实现集 + 收窄默认扫描面 | `lint_metamodel.py`：`R21_REVERSAL_IMPL_FILES`、`lint_r21()`，其余命中降级报告 | 完成 |
| L2-2 | 文件化冻结基线（6 条带分类理由） | `meta/schemas/.r21_baseline.json`（version/owner/reason/expires_at/entries） | 完成 |
| L2-3 | 结构性断言 + 防扩大快照 | `test_doc_flow_reversal_metamodel.py`：`R21_FROZEN_LEGACY_BASELINE`、基线可审计 | 完成 |
| L2-4 | R21 反向用例（冲销面内仍拦 + 面外仅报告） | 同上：新增 2 例 | 完成 |
| L2-5 | 文档回写 | 本文件 §3.7 / §7 | 完成 |

### 7.2 回归证据（唯一入口 `python d:\filework\test.py --file ...`）

- `test_doc_flow_registry.py` + `test_declaration_references.py` + `test_declaration_gate.py`
  + `test_bo_completeness.py` + `test_document_profile.py` → **68 passed / 0 failed**。
- `integration/test_schema_migration_drift.py` + `test_doc_flow_registry.py`
  + `test_doc_flow_pool_registry.py` → **17 passed / 0 failed**。
- `test_doc_flow_reversal_metamodel.py` → **31 passed / 0 failed**。
- `python meta/tools/lint_metamodel.py --doc-flow` → **0 violation，退出码 0**（无报告行 ⇒ 全仓命中恰好等于 6 条基线）。

### 7.3 回归中发现的关联缺陷（已随本次修复）

`test_schema_migration_drift.py::test_all_seeded_doc_flow_rules_use_registered_pools` 暴露 P0-8b 声明缺口：
`v363__inventory_issue_doc_flow_rules.py` 种下的 3 条规则以 `pool=inventory_issue` 挂在
`demand_allocation` / `inventory_issue_line` 上，但两者 YAML 均未声明该池，启动期
`validate_pool_registry` 会 fail-closed。修复：

- `meta/schemas/demand_allocation.yaml` 的 `doc_flow.pools` 增 `inventory_issue`；
- `meta/schemas/inventory_issue_line.yaml` 新增 `doc_flow.pools: [inventory_issue]`；
- `meta/core/doc_flow_schema.py` 的默认回落表同步这两条（与 YAML 声明逐项相等）。

> 该缺陷与 L-01 同源（声明面与引用面口径不一致），但属 P0-8b 引入，特此记录以便追溯。

### 7.4 开放问题处置

- **Q1**：保留「声明池 vs 常量池」拼写审计为**报告级**（不阻断），未新增硬门禁。
- **Q2**：全仓 R21 扫描保留**报告级**（`[doc-flow][R21 report]`），门禁只卡冲销实现面。
- **Q3**：L-01（`declaration_refs.py` + 两个测试 + 三处声明）与 L-02（`lint_metamodel.py` +
  `.r21_baseline.json` + 测试 + 本文档）**分开提交**，便于独立回滚。

### 7.5 后续待办复核（2026-11-23 更新）

- **L2-8（CI 门禁）— 已落地**：`.github/workflows/lint.yml` 新增 `meta-lint` job，
  PR/push 全量运行 `python meta/tools/lint_metamodel.py --doc-flow`（实测 <1s，无需增量）。
- **L2-6（冲销实现集自动反查）— 复核后暂不实施**：`REVERSAL_PROFILES` 各档位不含
  per-profile handler 路径（`reversal_profiles.py` 仅 `mode/commitment/edges`），实际实现
  集中在 `reversal_primitives` + `reversal_orchestrator` 两个核心文件。当前显式集合
  `R21_REVERSAL_IMPL_FILES` 已是正确语义边界，自动反查无增量收益，避免为反查而反查。
- **D-01（sync_schema 存量漂移）— 复核为非代码问题**：`meta/architecture.db` 为 gitignore
  的本地校验库，CI 由 `sync_schema` 从 YAML 现生成（`tests.yml:55`）。用 YAML 现生成临时库后
  `--check --against db` **0 漂移**，证明 8 条（5 张 work_plan* 表缺失 + 3 处 CHECK）均为本地库
  陈旧；`demand_allocations.target_bo` 的 `inventory_issue` 在 YAML 已声明，无需迁移。
  操作项仅剩「按 sanctioned 命令刷新本地校验库」，属环境动作。
- **L2-7（投影列 computed/readonly 豁免）— 复核后暂缓**：现有 6 条基线列
  `planned_qty / arrived_qty / rejected_qty / total_qty / qty_dispositioned` 在 YAML 中
  均**未**标记 `computed` / `semantics.readonly_always`（实测 `delivery_line.yaml`、
  `case.yaml`、`case_line.yaml`），按语义豁免当前零收益；且直接标 `readonly_always`
  会让写路径跳过落库，属建模决策而非 lint 改动。待投影列在 schema 中显式标记后再启用降噪。
- **Q1（声明池拼写审计报告）— 已完成**：`scripts/audit_declaration.py` 新增
  `doc_flow_pool_audit`（declared / constant 双向差集），报告级不阻断；实测差集为空、
  退出码 0、无弃用告警。
