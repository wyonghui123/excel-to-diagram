# DocFlow 元数据驱动与平台能力补齐细化规格（2026-12-22）

> 状态：已完成（S0–S7 已落码：S7-01~08 完成，S7-07 Vitest 5 passed；S8 评估备忘与 4 项 trigger_gates 已登记；2026-12-22 增补头部产品对标与 S7/S8）
> 定位：基于 DocFlow 现有能力（CD-1 共用转单助手、CD-3 `doc_flow_rule` YAML/租户覆盖、TP-08 消耗池声明、M4 映射钩子、Customizing `doc_conversion` 组件）与 2026-12-22 缺口复审，把缺口细化为可执行的目标契约、数据模型、接口、实施切片与验收矩阵。
> 单一事实：代码/配置/迁移/schema > ADR > 既有 owner spec > 本 spec > TODO/派生摘要；文中新增对象、字段、接口、错误码均为**目标契约**，落码前先更新对应 owner；不复制既有 owner 的第二份口径。
> 实施计划与任务拆解：[plan-doc-flow-metadata-platform-2026-12-22.md](./plan-doc-flow-metadata-platform-2026-12-22.md)（S0–S8 任务 ID、文件、验证与里程碑；本 spec 只定义目标契约，不重复展开 WBS）。

---

## 0. 文档定位与边界

### 0.1 本文负责

1. DocFlow 规则真源、平台默认规则、租户覆盖与配置包交付的边界；
2. `check_hook / map_hook / create_hook` 三个元数据 hook 的运行期一致性；
3. `doc_conversion_contract` 校验补强、试算/预览/解释能力；
4. `doc_flow_lookup` 元数据化、租户隔离、配置包与校验；
5. 规则/码表管理 API、版本/审计/回滚、权限边界与最小管理界面；
6. 通用 `/api/v2/doc-flow/derive` 与专属 `create_from_*` 的收敛路径（CAP-10 二期）；
7. 对应迁移、守卫、测试与分批上线顺序。

### 0.2 本文不负责（引用既有 SSOT）

| 主题 | 唯一真源 | 本文关系 |
|---|---|---|
| 单据流边事实模型、未结量、冲销/补偿边 | `meta/core/doc_flow_schema.py`、`doc_flow_reversal.py`、`doc_flow_conversion.py` | 只读继承，不改边模型与冲销语义 |
| 规则模型 typed decision / 扩展包通用 ALM | `docs/adr/ADR-0002-rule-package-alm-boundary.md`、`ADR-0004` | 不把 `doc_conversion` 塞进 typed decision；复用包账本 |
| 自定义传输与 Doc Conversion 边界 | `docs/adr/ADR-0003-customizing-transport-and-doc-conversion-boundary.md` | 遵守“不建 `doc_type_copy_control` 平行表/引擎”；ADR 第 11 行“`doc_flow_rule` 无 tenant_id”为 CD-3 前历史现状，代码/ schema 已由 v621 更新 |
| 分层配置交付/包/种子/发布列车 | `docs/specs/spec-layered-config-delivery-ai-coding-2026-12-19.md` §3/§7/§9/§14 | 复用 `customizing_package` / 账本 / 计划应用/种子 preserve 语义；`doc_conversion` 组件与依赖顺序以该 spec 为准，本文只做 DocFlow 域演进 |
| Document Conversion / Copy Control 归一与 CAP-10 | `docs/specs/spec-rule-model-evolution-2026-12-18.md` §15.15 | 继承“`doc_flow_rule` = Document Conversion/Copy Control 配置侧，不建平行引擎”；其 §M3 中“doc_flow 只读”是规则模型 trace 场景边界，本文不改该边界，只补 DocFlow 自身配置能力 |
| DocFlow 现有运行时与 M4 映射链边界 | `docs/specs/spec-integration-module-2026-11-15.md` §4.4/§5.2、`meta/core/doc_flow_mapping_hooks.py` | 保留同应用/同库/同事务前提，**不把 DocFlow 上升为异步集成平台或独立平台模块**；本文“平台能力”仅指跨租户配置治理；M4 `condition/transform/lookup_ref` 语义不变，仅将 `check_hook/map_hook/create_hook` 三列定义为代码扩展 hook 并在 S5 激活 |
| DocFlow 规则/码表/运行 owner | `meta/schemas/doc_flow_rule.yaml`、`meta/core/doc_conversion_contract.py`、`doc_flow_rule_store.py`、`doc_flow_derive_engine.py`、`doc_flow_lookup_store.py` | 只引用其现有契约；目标改造落回对应 owner，本文不复制实现细节/DDL 列清单 |
| BO 元数据/自定义字段/校验器/权限 | `meta/schemas/*.yaml`、`meta/core/schema_generator.py`、平台权限/租户守卫 | 只使用既有 BO 元数据与权限能力 |
| Migration 契约/门禁 | `meta/core/migration_policy.py`、`metadata_gate.py`、`tools/migration_lint.py` | 新表/改表按既有 6 契约函数与门禁 |
| 当前 DocFlow 基础能力与阻塞记录 | `docs/specs/plan-integration-p1p2-2026-11-16.md` §3.4、`docs/specs/spec-integration-module-2026-11-15.md` | 本文在其上补齐，不推翻既有形态；启动覆盖阻塞按该计划记录为目标整改点 |

**明确非目标**：

- 不新建 `doc_type_copy_control` 平行表/第二套转换引擎；
- 不改变 `spec-integration-module-2026-11-15.md` 的运行边界：DocFlow 仍是同应用/同库/同事务的业务域能力，**不升级为异步集成平台/独立平台模块**；本文“平台能力”仅指跨租户配置治理；
- 不允许租户上传任意 Python/JS 脚本；hook 只能是平台注册表内的代码扩展，且 Customizing 包只携带 hook 引用 ID、不携带代码；
- `doc_flow_edges` 仍是 append-only 运行事实，不进配置包；
- 不把 `doc_conversion` 改造成通用 BPM/公式平台；不重写冲销/补偿/未结量；不改变 M4 的 `condition/transform/lookup_ref` 语义；
- 不一次性重写全部 `create_from_*` 专属服务。

### 0.3 不变式

1. **租户解析确定**：`tenant_id=0` 是平台默认基线，`tenant_id>0` 是租户覆盖；运行期只读 `status=active` 的有效规则；同一 `(tenant_id, rule_id)` 唯一，结果不依赖查询顺序。
2. **启动不覆盖配置**：应用启动只做能力校验/缺省检查，不再用 `app.yaml` 覆盖已存在的规则声明字段。
3. **元数据声明必须可执行**：schema 中可配置的字段/钩子，要么运行期真正生效，要么明确标记为 reserved 且发布校验拒绝/忽略；不允许“声明合法但运行期静默不生效”。
4. **校验失败 fail-closed**：未注册 hook、缺失码表、非法 pool/BO/字段、表达式引用未知字段、版本冲突均拒绝发布；运行期发现不一致拒绝派生并给稳定错误码。
5. **租户隔离**：规则、码表、版本、审计按 `tenant_id` 隔离；租户覆盖不得读取/改写其他租户数据。
6. **边事实不变**：新增规则能力只改变“如何计算/创建目标单据”，不改变 `doc_flow_edges` 的 append-only 事实模型、冲销边与未结量语义。
7. **兼容旧路径**：既有 `/derive`、`/rules`、`/edges`、`/trace` 与 Customizing `doc_conversion` 旧包继续可用；新字段/接口 additive。
8. **既有边界/owner 继承**：CD-3 的 `doc_flow_rule` schema/v621/contract/package component 基线不回退；本文新增 seed/版本/码表/策略能力复用既有种子、包账本与业务域边界，不造第二套；包级审计仍归 Customizing/包交付 owner，本文补规则级版本/审计/回滚。

---

## 1. 实现契约摘要（执行期只读本节）

1. **规则真源分层**：平台默认基线来自版本化声明目录 `meta/config/doc_flow_rules/*.yaml`，经幂等 seed/校验工具写入 `doc_flow_rule(tenant_id=0)`；启动期 `app_registry` 不再 upsert 覆盖已有规则；租户覆盖写 `tenant_id>0` 的同一 `doc_flow_rule` 表（整条规则快照，不做隐式字段合并）。
2. **规则生命周期**：新增 `doc_flow_rule_revision` 保存 draft/published/archived 快照与操作者；`doc_flow_rule` 作为 effective 读模型；发布/停用/回滚必须经校验、审计、版本号冲突检查（409）。
3. **Hook 真执行**：`check_hook`（创建前只读校验，可拒绝）、`map_hook`（声明式字段映射后覆盖/补充并接受目标字段白名单校验）、`create_hook`（事务内创建后校验/行级补丁，禁止提交/外部 IO，异常回滚）三阶段在派生引擎中真正执行；未注册 hook 发布拒绝，运行期缺失 fail-closed。
4. **校验补强**：`doc_conversion_contract` 新增 pool 登记校验、`target_line_bo/head_fk_field/display_fields` 元数据存在性校验、表达式字段引用静态校验、`lookup_ref` 码表存在性校验、规则重复/冲突检测；新增纯只读 validate/simulate。
5. **码表元数据化**：`doc_flow_lookup` 新增 YAML schema，增加 `tenant_id` 并重建主键 `(tenant_id, lookup_code, source_value)`；租户行按 `source_value` 覆盖平台行；纳入 `doc_conversion` Customizing component 导出/应用顺序（lookup 先于 rule）。
6. **DDL 单一 owner**：`doc_flow_rule` / `doc_flow_rule_revision` / `doc_flow_lookup` 的字段与约束以 `meta/schemas/*.yaml` 为准；store 不再保留手写 `RULE_TABLE_DDL`/`_ADDED_COLUMNS` 作为长期双源，由 schema owner/迁移生成并加一致性守卫。
7. **管理面与权限**：`/api/v2/doc-flow` 增加规则 validate/simulate/CRUD/publish/deprecate/rollback/revisions 与 lookup 管理接口；`/derive` 与 `/simulate` 强制校验源 BO 读 + 目标 BO 创建权限；前端提供 Copy Control 最小工作台（列表/编辑/校验试算/发布/版本查看/码表维护）。
8. **收敛路径**：通用 `/derive` 是唯一规则解释运行面；专属 `create_from_*` 先盘点标注（声明式可迁 / 需代码 hook / 永久保留），按域灰度迁移并做行为等价回归，不做大爆炸重写。
9. **切片顺序**：S0 守卫清债 → S1 规则真源/覆盖 → S2 校验与 simulate → S3 lookup 元数据化 → S4 生命周期/API/权限/UI → S5 hook 运行 → S6 CAP-10 盘点与试点收敛 → S7 对标策略补齐 → S8 评估项（尾差/单位换算/组织作用域/全链路可视化，只出评估与触发门禁，不直接落码）。
10. **字段消费者闭环**：`doc_flow_rule.yaml` 每个可配置字段必须登记消费者（声明/校验/引擎/API/UI 至少一处），守卫测试拦截“只存储不消费”；当前 `source_doc_type/target_doc_type/source_line_type/target_line_type`、`merge_key/merge_strategy` 等均需按 §4.9 实现或显式 reserved/拒绝，不再静默忽略。
11. **对标补齐优先级**：P1 补文档类型/行类型映射、下推/选单/追加选单过滤、合并聚合与排序、字段类型兼容校验、有序表单服务串、扩展层/diff/XML 展示；P2 评估尾差、单位换算、集团/组织作用域与全链路可视化。

---

## 2. 现状与缺口证据

| 编号 | 现状（证据） | 缺口 | 目标归属 |
|---|---|---|---|
| G1 | `check_hook/map_hook/create_hook` 存在于 `doc_flow_rule` schema/DDL/contract，但 `doc_flow_derive_engine.py` 只执行 `condition/transform/lookup_ref`；`app_loader.py` 标注 Phase 1 留空列位 | 声明合法但运行期不生效，管理层/使用方被误导 | §4.3 |
| G2 | 平台默认规则内容目前主要散落在迁移（如 `v279/v289/v363`；仓库内未发现 `app.yaml` 声明 `doc_flow`）；但 `app_registry._prepare_doc_flow` 保留“应用声明 `doc_flow.enabled` 时 upsert 规则”的启动路径，会覆盖声明字段（不改 `status`）；`plan-integration-p1p2-2026-11-16.md` §3.4 已记录重启覆盖阻塞 | 无单一版本化规则基线；只要应用声明规则，直接修正就会被启动冲掉 | §4.1 |
| G3 | `doc_flow_api.py` 仅 `GET /rules`、`GET /sources`、`POST /derive`、`GET /edges`、`GET /trace`；前端仅有 `DocFlowDerivePanel.vue`、`DocFlowSourcePicker.vue`、`DocFlowTracePanel.vue`（`src/services/domain/X1/docFlowService.js`） | 无规则保存/校验/试算/状态/回滚 API 与 Copy Control 规则工作台；直接 `publish_rule`/`set_rule_status` 无规则级 draft/版本/回滚/审计（包级账本只覆盖包 apply） | §4.2、§4.5 |
| G4 | `doc_flow_lookup_store.py` 手写 `CREATE TABLE`；无 schema YAML、无 `tenant_id`；`customizing_package.py` 的 `doc_conversion` 仅覆盖 `doc_flow_rule` | 码表不可租户覆盖、不可打包、漂移；`lookup_ref` 只校验非空码表名 | §4.4 |
| G5 | `doc_conversion_contract.py` 未校验 `pool`、`target_line_bo`、`head_fk_field`、`display_fields`；表达式只做语法检查；无规则冲突检测与试算 | 错配置可发布，运行期才暴露；无法安全自服务配置 | §4.2 |
| G6 | `doc_flow_rule_store.py` 保留手写 `RULE_TABLE_DDL`/`_ADDED_COLUMNS`；`v621` 另有一份 DDL；YAML schema 一份 | 新增字段需改多处，存在漂移风险 | §4.6 |
| G7 | `/edges`、`/trace` 调 `_forbidden`；`/derive` 仅 `login_required` 后直接服务层写入 | 可能绕过源读/目标创建权限，读写接口边界不一致 | §4.5 |
| G8 | 18 个服务文件仍含专属 `create_from_*`（`grep -rl 'def create_from_' meta/services`）；CAP-10 一期只抽共用 helper；`TODO_LONGTERM.md` 20.4 备注字段映射声明式化列二期 | 新单据类型接入仍写专属 Python；规则元数据只覆盖通用 `/derive` | §4.7 |
| G9 | `source_doc_type/target_doc_type/source_line_type/target_line_type` 在 contract 仅校验租户 `type_definitions` 存在性（`doc_conversion_contract.py` L297-312），但 `doc_flow_service.py`/派生引擎/API 无运行期消费 | 只校验字典存在、不参与运行期过滤或目标类型映射；BOTP/用友/SAP 核心配置在本平台不生效 | §4.9.1 |
| G10 | `merge_key/merge_strategy` 在 contract 仅校验结构/枚举（`doc_conversion_contract.py` L196-199、L288-295），`doc_flow_batch_engine.py` 实际只消费 `split_key`，分组后无字段级聚合、无排序、无字段消费者守卫 | 多单/多行合并无法按声明聚合口径落地；声明值可发布但运行期被忽略（伪元数据） | §4.9.3 |
| G11 | 规则只有单条 `condition`；无选单/追加选单过滤（filter/only-filter）、无排序策略、无有序表单服务策略、无尾差策略 | 头部产品把“选单条件、排序、表单服务、尾差”作为一等策略；当前只能靠专属 Python 或单表达式硬拼 | §4.9.2/§4.9.4/§4.9.6 |
| G12 | `doc_conversion_contract` 校验字段存在性但不校验源/目标字段类型兼容性；无 translator/单位换算标准声明层；自定义字段/特征组映射无专门校验 | 参照→文本、数值→文本、单位换算、特征组等映射在发布期不可判定，运行期静默转空或报错 | §4.2/§4.9.1 |
| G13 | 仅有平台基线 + 租户整条覆盖；无“平台/集团/组织”多级作用域、无规则扩展层（基线→扩展→override）与 XML/JSON 可迁移视图；UI 无继承/差异展示 | 对标产品支持多级作用域、扩展包/扩展编辑、XML 视图；当前租户只能整条复制，升级基线后难以维护差异 | §4.9.5 |

### 2.1 头部产品对标（2026-12-22 调研）

| 产品/能力 | 公开资料体现的关键模式 | 对本平台的启示 |
|---|---|---|
| **金蝶云 BOS / BOTP 单据转换规则**（最接近的标杆） | 转换路线设计器：关联主单据体/控制字段、单据类型映射、字段映射（自动/自定义公式/求和/平均/计数/最大/最小/逗号连接/过滤/仅过滤）、分组策略（1:1、N:1、按规则分组合并）、排序策略、选单条件策略、插件策略、表单服务策略（有序内置服务）、尾差策略；支持规则复制、启用、XML 查看、**扩展包**（不改原包）；运行时下推/选单/上查/下查/全流程跟踪 | 说明我们方向正确（规则+映射+钩子），但策略面比我们宽：必须补“消费型元数据”的策略字段与运行期能力；扩展层、XML/差异视图、有序表单服务值得纳入目标契约；尾差/单位换算先评估 |
| **用友 YonBIP 单据转换规则/特征同步** | 动态建模平台配置来源单→目的单转换规则（全局/集团作用域）、字段映射与按类型映射、转换规则的数据类型兼容矩阵、特征/自定义项与值转换器、特征组映射 | 需补字段类型兼容校验、自定义字段/特征组映射与 translator 概念；作用域是否需要集团/组织层级需产品决策（不能只做 tenant_id 二元） |
| **SAP S/4HANA Copy Control** | 头/行/计划行三层；复制需求 routine（gate）、数据传输 routine（mapper）、头/行 routine；与 Document Flow/Status 和 Customizing 传输治理结合；云端通过 Custom Fields/BAdI/Key-user extensibility 扩展 | “需求门禁 vs 字段映射”分离思想与我们的 `check_hook / field_map / map_hook` 一致；强项是传输/版本治理与运行状态/单据流的一体化；提醒我们 hook 必须真执行且发布可追溯 |
| **Oracle Fusion Cloud Order Management** | Copy Order 可选择复制范围（头/行/附件/账单计划）；通过 Manage Order Management Extensions 定义校验/默认值逻辑；Extensible Flexfields/服务映射扩展 | 复制操作需要显式范围/选项和默认值/校验扩展层；我们已有 target_data/hooks，可补“复制范围/排除字段/默认值策略”的声明与预览 |
| **Microsoft Dynamics 365 Business Central / SCM** | Copy Document 动作/报表/Codeunit，支持头/行选择；通过 AL 事件（如 `OnCopySalesDocOnBeforeCopyLines`）扩展复制前后逻辑；SCM 销售→采购有同步创建/更新选项 | 事件式 hook 是通用方向；我们 `check/map/create_hook` 的注册代码扩展模型合理；需要把“同步/重算/默认值选项”变成显式元数据而非散落代码 |
| **NetSuite** | Transaction Lineage Map SuiteApp 展示上下游交易图；Advanced Order Management 用规则做履约/寻源；SuiteFlow/工作流扩展 | 单据流追溯可视化和“规则驱动履约”是平台增值点；我们已有 edges/trace，后续可补 lineage 展示；规则引擎应保持与业务流程解耦 |
| **Odoo** | 销售→交货/发票/制造通过智能按钮与 procurement/stock 规则串联，代码/自动化规则扩展为主，非通用转换规则设计器 | 说明“单模块代码驱动”扩展成本高；我们的规则元数据方向优于 Odoo，但需补可配置策略与运行期解释 |

**对标结论**：我们不是要复制金蝶 BOTP 的完整复杂度，而是确认三件事：
1. 规则元数据必须做到“**每个字段有运行期消费者**”，当前 G9/G10 是硬缺口；
2. 策略层（类型映射、选择过滤、分组聚合、排序、表单服务、扩展层）是可平台化自服务的关键，至少 P1 补齐最小闭环；
3. 保持我们的差异化：租户级治理/审计/配置包/版本演练、边事实模型、补偿体系、只做代码 hook 的租户安全边界。

---

## 3. 设计原则

1. **元数据是契约，不是注释**：schema/YAML 中每个可配置字段都要有校验、运行期消费者和测试；无消费者的字段标 `reserved: true` 并在发布校验拒绝。
2. **平台默认 + 租户覆盖**：默认基线可版本化升级；租户只改自己行；运行期解析顺序固定“租户 active 覆盖 → 平台 active 基线”。
3. **代码扩展层只做代码**：hook 是平台注册的受信任代码扩展（非租户脚本），只声明引用 ID；规则包只带声明与引用，不带代码。
4. **先只读试算，再发布生效**：所有管理写操作前必须能 validate/simulate 并获得机器可读 issues；发布与包应用共享同一校验函数。
5. **来源可追溯**：每次规则/码表变更记录 actor、tenant、action、before/after 摘要、revision/package 账本引用。
6. **小步收敛**：先清债务与补校验，再开放写接口与 UI；CAP-10 按域试点、行为等价后才扩展。

---

## 4. 目标契约

### 4.1 规则真源、平台基线与租户覆盖（D1）

**职责拆分**

| 层 | 载体 | 读写方 | 说明 |
|---|---|---|---|
| 平台默认基线声明 | `meta/config/doc_flow_rules/*.yaml`（新） | 开发/发布流程 | 版本化、可 diff、可校验；字段集合严格对应 `doc_flow_rule.yaml` 声明字段 |
| 平台默认基线运行态 | `doc_flow_rule.tenant_id=0` | seed/管理 API/包应用 | 运行期 effective 行 |
| 租户覆盖运行态 | `doc_flow_rule.tenant_id>0` | 租户管理 API/租户包 | 与基线同结构完整规则快照；同 `rule_id` 存在且 active 时覆盖基线 |
| 版本历史 | `doc_flow_rule_revision` | API/包应用/审计 | draft/published/archived 快照，不参与运行期查询 |

**声明文件格式（目标）**

```yaml
version: 1
rules:
  - rule_id: shipment_issue_from_sales_order
    source_bo: sales_order
    target_bo: shipment
    direction: push
    pool: sales_order
    # ... 与 doc_flow_rule.yaml 声明字段一致（source_qty_field/field_map/transform/lookup_ref/check_hook...）
```

- loader/校验复用 `doc_conversion_contract.validate_rule_definition`；
- 工具：`python -m meta.tools.doc_flow_rule_seed --check|--apply [--sync] [--json]`
  - `--check`：只读比对声明目录与 DB 平台基线，缺失/字段漂移返回 1 并输出机器可读差异；
  - `--apply`：仅插入不存在规则（幂等）；`--sync` 显式把声明目录同步到平台基线（记录 revision/审计）；未给 `--sync` 不覆盖运行态既有规则；
  - 复用 `spec-layered-config-delivery-ai-coding-2026-12-19.md` 既有种子契约：dry-run/幂等/默认 preserve-skip、显式 replace/delete 才可覆盖并需审批审计；不新造第二套种子发布语义；
  - 该工具不自动在应用启动执行；发布流程显式调用。
- **启动行为**：`app_registry._prepare_doc_flow` 不再对已存在规则 `upsert_rules` 覆盖声明字段；只保留能力/pool 校验与缺省检查（若发现 app.yaml 内联规则且与基线冲突，输出告警并拒绝覆盖；迁移期一次性转换内联规则到声明目录）。
- **解析语义**：租户覆盖为整条规则快照，不做逐字段隐式合并；发布租户覆盖时必须通过完整校验；删除/弃用租户覆盖后回落到平台基线。
- **运行缓存**：规则解析继续由 `rule_provider` 统一入口；新增/发布/回滚后失效对应缓存（若存在），确保下一次派生读新版本。

**作业/验收**：

- 重启服务/应用后，直接修正的规则字段（包括 `condition/transform/lookup_ref`）不被覆盖；
- seed `--apply` 幂等，不产生重复规则/多余 revision；
- `--check` 能识别声明目录与 DB 漂移，且不因租户覆盖行误报。

### 4.2 校验补强、试算与解释（D2/D5）

**`doc_conversion_contract.validate_rule_definition` 新增校验**（返回 `{ok, issues[]}`，issue 含 `path/code/message/severity`）：

| 检查 | 规则 | 错误码 |
|---|---|---|
| pool | `pool` 必须在 `doc_flow_registry.all_pools()` 中，且若 `source_bo` 的 YAML 声明 `doc_flow.pools` 必须属于其声明集合 | `DOC_FLOW_RULE_INVALID` |
| BO 引用 | `source_bo/target_bo` 存在；`target_line_bo` 存在且为明细 BO；`head_fk_field` 存在于 `target_line_bo` 且指向目标头表 | 同上 |
| 显示字段 | `display_fields` 中每个字段在 `source_bo/target_bo/target_line_bo` 的元数据中存在 | 同上 |
| 表达式 | `condition/transform` AST 允许语法检查；字段引用必须解析到 `source/head` 上下文字段或内置变量；未知字段拒绝 | 同上 |
| 码表 | `lookup_ref` 中每个 `lookup_code` 在有效租户码表集合中存在（租户覆盖或平台默认），且每个引用目标字段存在 | 同上 |
| 冲突 | 同租户 active 规则中 `(rule_id)` 唯一；对 `(source_bo,target_bo,pool,direction)` 完全重复且条件等价给出 error；部分重叠给出 warning | 同上 / `conflicts[]` |
| hook | 三类 hook 非空时必须在注册表对应 kind 下存在；未注册拒绝 | `DOC_FLOW_HOOK_UNAVAILABLE` |
| 字段类型兼容 | 按统一类型兼容矩阵校验直拷/`field_map`/`transform` 输出到目标字段的兼容性（至少：文本→文本、数值→数值/文本、日期→日期、参照→参照/文本/任意字段需显式声明；单位换算/translator 使用声明式配置而非隐式转换）；未知类型拒绝或 warning（按规则登记） | `DOC_FLOW_RULE_INVALID` |
| 单据/行类型 | `source_doc_type/target_doc_type/source_line_type/target_line_type` 非空时必须是可解析的 BO/单据类型编码或字典值；运行期消费（见 §4.9.1），不得继续只存储不消费 | `DOC_FLOW_RULE_INVALID` |
| 聚合/排序声明 | `aggregation` op 仅允许 `sum/avg/count/min/max/join`；`source_field` 存在且目标字段存在；旧 `merge_key/merge_strategy` 非默认值必须迁移或按 §4.9.3 报错，不能静默忽略 | `DOC_FLOW_RULE_INVALID` |

> 基线已有校验（SSOT 引用 `doc_conversion_contract.py`）：`rule_id/source_bo/target_bo` 必填、`direction/merge_strategy` 枚举、源/目标 BO 存在、`source_qty_field/target_qty_field/field_map/copied_fields/transform/lookup_ref/split_key/merge_key` 字段存在、表达式语法、`source_doc_type` 等四类单据/行类型在 `type_definitions` 存在、hook 在 `rule_extensions` 注册。上表只列需补强或改变运行期语义的检查项，避免把目标当现状。

**试算/解释接口（纯只读）**：

- `POST /api/v2/doc-flow/rules/validate`：入参 `{rule}`，返回 `{ok, issues, normalized_rule, rule_hash, dependencies, conflicts}`，不写库。
- `POST /api/v2/doc-flow/rules/simulate`：入参 `{rule_id}` 或 `{rule: {...}}` + `source_ids`/`sample_rows`；以 dry-run 方式按派生引擎计算目标行映射、条件命中、hook 结果、预计边数量与 warning；**不得写目标行、边表、取号、审计之外的副作用**；返回 `{ok, rows[], issues[], warnings[]}`，受源读/目标创建权限校验。
- 试算与正式派生共享同一校验/映射函数，避免“预览通过、正式失败”两套逻辑；simulate 可在 dry-run 下执行 `check_hook/map_hook` 及声明式表单服务，`create_hook` 因依赖持久化目标行在 simulate 中标记 `skipped` + warning，不伪造创建。

### 4.3 Hook 运行期契约（D2）

**执行阶段与顺序（固定）**：

1. 规则解析/权限/幂等检查；
2. 源行读取、数量与必要字段校验；
3. `check_hook`（若声明）：纯只读校验，入参含源/头/规则/租户上下文，返回 `{allowed: bool, issues[]}`；`allowed=false` 时拒绝派生，不写任何业务数据（未注册/加载失败直接 fail-closed）；
4. 声明式映射：直拷 → `field_map` → `transform` / `lookup_ref` → `target_data`；
5. 有序 `form_services`（§4.9.4，若声明）；与声明式映射同事务、仅做行级字段变换；
6. `map_hook`（若声明）：入参含 source/head/target 候选/规则/租户上下文；返回 `{fields: dict, issues?: []}`；只能写目标 BO 元数据声明字段，结果再次按目标字段类型/只读/必填校验，失败拒绝该行/整单回滚；
7. 目标头/行创建、取号、写边（既有 `doc_flow_conversion` 助手）；
8. `create_hook`（若声明）：事务内、目标行存在后调用；可返回 `{patches: [{target:'header'|'line', id, fields}], issues?: []}`，仅允许目标字段白名单 patch；禁止 commit/外部 IO/跨租户访问；抛错或校验失败触发事务回滚（边/目标/取号回滚由既有事务保证）；
9. 统一提交。

> 顺序为唯一真源：`check_hook` 在映射前；`form_services` 在声明式映射后、`map_hook` 前；`create_hook` 在目标创建后、提交前。§4.9.4 的管线顺序引用本节，不另立第二份。

**注册表**：当前 contract 通过 `rule_extensions` 的 `doc_flow_hook` 单项注册校验 hook 引用；S5 细分为三个明确 kind：`doc_flow_check_hook`、`doc_flow_map_hook`、`doc_flow_create_hook`（兼容读取旧 kind，避免破坏已注册扩展）；每项实现固定 callable 协议；注册表声明 owner/版本/说明；未注册或加载失败运行期 fail-closed（`DOC_FLOW_HOOK_UNAVAILABLE`）。不允许通过租户包注册/上传代码。

**兼容**：已有内置空值/缺省 hook 如无需执行可不注册；旧规则无 hook 字段保持原行为。

**包与既有边界**：Customizing `doc_conversion` 包只携带规则配置与 hook 引用 ID，不携带 hook 实现/脚本；接收端缺少对应注册项时 apply/validate fail-closed。M4 三钩子（`condition/transform/lookup_ref`）仍由 `meta/core/doc_flow_mapping_hooks.py` 执行，本文仅激活三个列级 code hook，不新建第二套 mapping 引擎；DocFlow 保持同应用/同库/同事务边界（见 §0.2）。

### 4.4 码表 `doc_flow_lookup` 元数据化（D3）

**目标 schema**（新增 `meta/schemas/doc_flow_lookup.yaml`，字段以 YAML 为 owner）：

| 字段 | 类型 | 说明 |
|---|---|---|
| `tenant_id` | int not null default 0 | 平台 0 / 租户覆盖 >0 |
| `lookup_code` | text not null | 码表编码 |
| `source_value` | text not null | 源值字符串 |
| `target_value` | text nullable | 目标值 |
| `description` | text not null default '' | 描述 |
| `is_active` | int not null default 1 | 禁用行不参与解析 |
| `created_at/updated_at` | text | 审计时间 |

- 主键：`PRIMARY KEY (tenant_id, lookup_code, source_value)`；索引 `(tenant_id, lookup_code)`；
- **解析语义**：读取某 `lookup_code` 时，平台行（tenant_id=0）为底，租户行按 `(source_value)` 覆盖/补充；`is_active=0` 的租户行显式屏蔽该键（返回缺失）；码表整体缺失/引用键缺失按规则错误处理（错误码 `DOC_FLOW_LOOKUP_MISSING`，details 带 code/source_value）；
- **迁移**：新迁移按 6 契约函数实现 SQLite/PG；旧表 `tenant_id` 补 0 并重建主键；回滚/verify 覆盖数据保留；
- **CRUD/接口**：服务层 `list_lookup_codes(tenant)`、`get_lookup_map(code, tenant)`、`replace_lookup_code(code, rows, tenant)`、`upsert_lookup_values(rows, tenant)`；对外 API 见 §4.5；
- **Customizing 包**：`customizing_package.py` 的 `doc_conversion` component 增加 `doc_flow_lookup` schema/entity；导出包含码表行；component 内应用顺序固定 **lookup → rule**，回滚逆序；包校验需检查引用的 lookup_code 在合并后存在；旧包没有 lookup 数据保持兼容。组件间仍遵守 `spec-layered-config-delivery-ai-coding-2026-12-19.md` 既有依赖顺序（`type_dictionary → attribute_dictionary → numbering/control_parameter → line_type_assignment/doc_conversion → rule_model`），不新造第二套拓扑。

### 4.5 生命周期、管理 API、权限与 UI（D4/D6）

**数据模型**：新增 `meta/schemas/doc_flow_rule_revision.yaml`：

| 字段 | 说明 |
|---|---|
| `id` PK | 自增 |
| `tenant_id` | 0 平台 / 租户 |
| `rule_id` | 规则编码 |
| `version_no` | 同 `(tenant_id, rule_id)` 递增整数 |
| `status` | `draft / published / archived` |
| `snapshot_json` | 完整规则规范化快照 |
| `change_summary` | 可选说明 |
| `created_by`, `created_at` | 创建人/时间 |
| `published_by`, `published_at` | 发布人/时间 |
| `based_on_version` | 草稿/回滚基准版本（可空） |

唯一约束 `(tenant_id, rule_id, version_no)`；索引 `(tenant_id, rule_id, status)`。`doc_flow_rule` 仍是运行读取的 effective 表，由发布/回滚同事务写入。

**生命周期**：

```
draft(revision) --publish--> published(revision) + doc_flow_rule(active)
active rule --deprecate--> deprecated(规则停用，产生 archived/published 记录)
published(revision) --rollback--> 新 version_no 复制旧 snapshot 并发布
```

- 不允许直接改 `doc_flow_rule` 生效行绕过 revision（平台 seed 除外，须写 revision/审计；测试可用 helper）；
- 发布必须经过完整 `validate_rule_definition`；并发发布用 `expected_version`/唯一键冲突返回 `409 DOC_FLOW_RULE_VERSION_CONFLICT`；
- 每次 publish/deprecate/rollback/lookup 变更写既有 `audit_log`（如可用）或统一审计事件：actor、tenant、resource_type=`doc_flow_rule`/`doc_flow_lookup`、resource_id、action、before_hash/after_hash、revision/version、package_ref（若有）。
- **与包级账本分工**：Customizing 包 apply/rollback 的 `package_deployments` 账本与审计由 `rule_package_delivery_service`/`customizing_package` owner 负责，本文不复制；本文新增的是**规则级**修订/审计/回滚，事件可带 `package_ref` 关联包账本；包适配器字段仍从 schema owner 派生，不复制 DDL 列清单。

**API（`/api/v2/doc-flow`，目标契约）**：

| 方法与路径 | 说明 | 权限 |
|---|---|---|
| `GET /rules`（既有） | 有效规则列表，响应 additive 增加 `version/updated_at` | 登录；按租户上下文 |
| `GET /rules/<rule_id>` | 有效规则 + 当前有效版本号/来源（租户覆盖/基线） | 有源或目标 BO 读权限 |
| `POST /rules/validate` | 纯校验；不写库 | 规则管理权限 |
| `POST /rules/simulate` | 纯试算/解释；不写业务表/边 | 源读 + 目标创建权限 |
| `GET /rules/<rule_id>/revisions` | 历史版本列表（不含大 payload 或可选 `include_snapshot=1`） | 规则管理权限 |
| `GET /rules/<rule_id>/revisions/<version_no>` | 版本快照详情 | 规则管理权限 |
| `POST /rules` | 创建/保存租户覆盖 draft（`rule` 全量） | 租户规则管理权限 |
| `PUT /rules/<rule_id>` | 更新 draft；`If-Match`/`expected_version` 防并发 | 同上 |
| `POST /rules/<rule_id>/publish` | 校验并发布指定 draft/版本 | 同上（平台基线发布需平台管理员） |
| `POST /rules/<rule_id>/deprecate` | 停用租户覆盖/平台规则 | 同上 |
| `POST /rules/<rule_id>/rollback` | 回滚到指定版本（生成新版本） | 同上 |
| `GET /lookups` / `GET /lookups/<code>` | 查询普通/租户生效码表（支持 `effective=1`） | 规则管理权限/相关 BO 读 |
| `PUT /lookups/<code>` | 整表替换某 `lookup_code` 的租户行/平台行（按作用域） | 规则/码表管理权限 |
| `DELETE /lookups/<code>` | 删除租户覆盖，回落平台默认（平台表默认不可删或需平台管理员） | 同上 |
| `POST /derive`（既有） | 现有行为不变；新增权限检查 | 源 BO 读 + 目标 BO 创建 |
| `GET /edges` / `GET /trace`（既有） | 保持现有权限与形状 | 现规则 |

- **错误码**：沿用既有 `DOC_FLOW_*` 错误结构与 `DOC_FLOW_FORBIDDEN` 等既有码（错误响应含 `error_code + fix_hint`）；生命周期/校验补充的稳定码至少包括 `DOC_FLOW_RULE_INVALID`、`DOC_FLOW_RULE_NOT_FOUND`、`DOC_FLOW_RULE_VERSION_CONFLICT`、`DOC_FLOW_RULE_NOT_ACTIVE`、`DOC_FLOW_LOOKUP_MISSING`、`DOC_FLOW_HOOK_UNAVAILABLE`、`DOC_FLOW_SIMULATION_FAILED`；`details.issues` 使用 `{path, code, message, severity}`。
- **权限落地**：规则/码表管理复用现有权限体系新增资源权限（具体权限码在权限 owner 处登记；建议 `doc_flow_rule:manage`、`doc_flow_lookup:manage`）；`/derive`/`/simulate` 必须用与 `/edges`/`/trace` 相同的 `_forbidden`/权限 helper 做源读、目标创建断言，服务层再加次级断言（防绕过）。
- **UI（P1 交付最小工作台）**：在现有业务菜单/扩展点增加 Copy Control 页面：
  - 规则列表（筛选 source/target/pool/status/覆盖层）+ 详情抽屉（元数据字段编辑、JSON 高级字段）；
  - 校验/试算按钮显示 issues、映射结果、冲突/依赖；
  - 发布/停用/回滚/查看版本历史；
  - 码表编辑（按 lookup_code 维护租户行）；
  - 无权限隐藏管理按钮；不新建独立权限体系。

### 4.6 Schema/DDL 单一 owner（D5）

- `doc_flow_rule` 字段/索引/约束只维护在 `meta/schemas/doc_flow_rule.yaml`；`doc_flow_rule_store.py` 删除长期手写 DDL/加列逻辑，改为依赖 schema owner/迁移建表；若必须兼容旧库启动兜底，只能调用统一 schema generator 的产物，不得复制列清单。
- 新增守卫测试：
  1. YAML 字段集合 == store upsert 字段集合 == 迁移建表字段集合（或由 schema_generator 唯一推导）；
  2. `doc_flow_lookup`/`doc_flow_rule_revision` 同样受 schema 同步检查覆盖；
  3. 禁止 `doc_flow_rule_store.py` 再出现 `CREATE TABLE`/手写 `_ADDED_COLUMNS`（或以登记豁免方式冻结，只降不升）。

### 4.7 `create_from_*` 与通用派生收敛（CAP-10 二期）

- **盘点**：新增盘点文档/脚本（放 `docs/` 或 spec 附录：列出全部 `meta/services/` 中 `create_from_*`/同源转单入口、调用方、是否有规则配置、是否可用 `/derive` 等价替换）。
- **分类与策略**：

| 分类 | 判据 | 处理 |
|---|---|---|
| A 可声明化 | 纯字段映射/过滤/条件/数量/拆分合并/码表转换 | 迁移为 `doc_flow_rule` + 通用 `/derive`；保留薄 service 包装兼容旧 API |
| B 需代码 hook | 少量特殊业务规则/副作用（取号、校验、特殊字段） | 声明式主体 + 注册 hook；专属代码缩为 hook + service wrapper |
| C 永久专属 | 复杂状态机/跨聚合/非单据流语义 | 保留专属服务，但必须复用 `doc_flow_conversion` helper 并在盘点表登记 owner/原因 |

- **试点**：S6 选择 1 个高频/低风险转单链路（试点域在盘点后冻结，不预设）做 A/B 迁移；要求：
  - 新旧路径在相同夹具下字段/金额/数量/边结果逐项等价；
  - 旧 API 响应/权限/幂等保持兼容；
  - 新增 parity 测试与 golden 数据；
  - 通过后再扩展下一个域，不做大爆炸迁移。

### 4.8 迁移与兼容

- 新增迁移编号按仓库最新顺延，遵守 6 契约函数（apply/rollback/verify 等）与 metadata gate；
- 迁移内容：
  1. `doc_flow_rule_revision` 建表；
  2. `doc_flow_lookup` 增 `tenant_id` 并重建主键/索引（旧数据回填 0，索引幂等）；
  3. 如需要，为 `doc_flow_rule` 增加版本/来源记录所需列或仅用 revision 表 + 现有字段（优先不动 effective 表结构，减少破坏）；
  4. 旧 `doc_flow_rule_store.ensure_table` 兼容期保留调用但内部走统一 schema owner；
- 旧 Customizing 包（只含 rules、无 lookup）仍可 plan/apply；新包 schema 版本 additive 增加 lookups 字段；plan/apply/rollback 账本兼容读取；与 `doc_conversion` 包的租户包合并时保持租户隔离。

### 4.9 对标增补的声明式策略与元数据一致性（S7/S8）

> 依据 §2.1 对标，以下能力进入目标契约；S7 实现 P1 最小闭环，S8 只做评估/触发门禁。所有新增字段必须是 `doc_flow_rule.yaml` additive 字段、发布校验覆盖、运行期真实消费、simulate 可解释。

#### 4.9.1 文档类型 / 行类型映射（P1）

- `source_doc_type/target_doc_type/source_line_type/target_line_type` 从“死字段”变为运行期一等过滤/默认映射：
  - 非空时，派生只允许匹配的来源类型；目标类型作为目标单据默认类型/过滤条件；
  - 选择列表接口按来源/目标类型映射过滤可选源单与目标类型（对应金蝶单据类型映射/选单过滤、SAP 单据类型/项目类别）；
  - 空值表示“不限制/由目标 BO 默认值决定”；非法编码在 validate 阶段拒绝；运行期不匹配返回 `DOC_FLOW_RULE_NOT_ACTIVE`/`DOC_FLOW_RULE_INVALID` 的明确原因；
  - 类型值来源优先取 BO 元数据字段/字典，不在代码中硬编码字符串清单。
- 新增/扩展 `GET /api/v2/doc-flow/sources` 的过滤参数与响应：`source_doc_type/target_doc_type/source_line_type/target_line_type/rule_id` 均参与筛选；试算接口同样校验类型匹配。

#### 4.9.2 下推 / 选单 / 追加选单过滤与排序（P1）

- 规则新增 additive 字段 `selection_conditions`（JSON）：
  - `select`：选单列表来源过滤表达式（对标 BOTP 选单条件策略）；
  - `append`：追加选单时“仅过滤”表达式（已有目标单时追加选择）；
  - 未配置时默认回落到现有 `condition`；
  - 表达式复用安全表达式求值器，字段来自源 BO/头元数据，validate 静态校验。
- 新增 `sort_by`（JSON 有序数组 `[{"field": "...", "direction": "asc|desc"}]`）：
  - 校验源字段存在、方向合法；批量拆分/合并前按排序策略处理源行，保证分组/行号/映射顺序确定；
  - `simulate` 返回排序后的行顺序。
- 运行时操作语义明确：`derive` 对应下推；新增/扩展只读选择接口（如 `POST /api/v2/doc-flow/sources/query`）支持选单/追加选单模式过滤；追加选单不重复消耗已用数量（复用现有池/已耗量机制），不改变 edges append-only。

#### 4.9.3 分组 / 合并聚合策略与弃用死字段（P1）

- 保留既有裁定：`split_key` 是拆/合统一分组键；补充 `aggregation`（JSON）：
  - 结构：`{ "<目标字段>": { "op": "sum|avg|count|min|max|join", "source_field": "<源字段>", "separator": "," } }`；
  - `op=join` 时 `separator` 必填；`count` 可省略 `source_field`（按行计数）；
  - 仅当多源/多行合并到同一目标头/行时生效；字段必须在源/目标 BO 元数据存在；类型兼容；未声明聚合的非键字段按确定规则取首行值并在 `simulate` warning；
  - 分组后写入目标行金额/数量/文本汇总，校验总数量守恒（除非规则显式声明允许尾差，尾差属于 §4.9.6）。
- `merge_key` / `merge_strategy` 处置：
  - 兼容期可读取旧默认值（`merge_key=[]`、`merge_strategy='sum'`），不产生额外聚合；**非默认旧值不得静默忽略**，validate 给出 `DOC_FLOW_RULE_INVALID` 并给出迁移到 `aggregation` 的 `fix_hint`；
  - S7 完成后在 schema 中标记 deprecated（UI/文档不再引导新规则填写），引擎与测试确保字段消费者守卫能区分“兼容读取”和“真实消费”。
- 排序策略见 §4.9.2；多组织拆分字段若未来支持，按 `split_key` 保持确定性。

#### 4.9.4 有序表单服务策略（P1）

- 规则新增 additive 字段 `form_services`（有序数组）：`[{"service": "<registered_service_code>", "params": {...}, "enabled": true}]`。
- 服务注册表：仅平台注册的内置代码服务（如字段赋值/常量、表达式计算、单位换算、税额/金额重算等；首批清单在 S7 评审冻结），每个服务声明 `code/params_schema/allowed_fields/order_constraints`；禁止租户上传脚本。
- 执行顺序引用 §4.3 唯一管线：`check_hook` → 声明式映射（直拷→field_map→transform→lookup_ref→target_data）→ `form_services` 按声明顺序 → `map_hook` → 目标创建/取号/写边 → `create_hook`；所有步骤在同一事务内；任一步校验失败整单回滚。
- 校验：未知服务码/非法参数/目标字段不存在/顺序冲突拒绝发布；`simulate` 逐行返回各 service 前后字段变化/命中记录；不得依赖外部 IO 或跨租户访问。

#### 4.9.5 扩展层、基线版本与差异视图（P1）

- 租户覆盖记录 `base_version`/`base_hash`（来自平台基线或租户上一次发布版本）；当平台基线更新后，规则列表/详情标记“覆盖已过期”，提供 baseline vs override diff 与迁移提示，不自动覆盖租户配置。
- 规则 JSON/XML 规范视图：`GET /rules/<rule_id>/revisions/<version_no>` 返回规范化快照；管理 UI 支持只读 XML/JSON 视图、复制规则为新 draft、启用/停用切换；导出/导入与 Customizing 包使用同一 snapshot schema，保证可移植。
- 规则编辑支持“继承/覆盖/扩展”视图（对标 BOTP 扩展包）：基线字段灰色只读、租户覆盖字段高亮、扩展 hook 引用只在代码注册表可选项中出现；不新建独立扩展包表，继续复用 `doc_flow_rule_revision` + Customizing 包账本。
- **作用域边界**：本期只支持平台（tenant_id=0）与租户（tenant_id>0）；是否需要“集团/组织”层级（用友 BIP/多组织 ERP 模式）列入 Q7 产品决策，未决定前不引入 `org_id` 维度、不伪造多级继承。

#### 4.9.6 P2 评估项（不纳入 S7 承诺）

- **尾差策略**：合并/换算的小数尾差调差（BOTP 尾差策略）需要业务部门给定分配/补偿口径与舍入规则；先登记 `trigger_gates`/决策项，不擅自实现。
- **单位换算 / 翻译器**：跨 UOM 换算、值转换器表扩展；评估复用现有 UoM/参数能力还是新增声明式 translator；先补类型兼容矩阵与显式转换声明。
- **集团/组织范围作用域**：见 §4.9.5 Q7。
- **全链路可视化**：在既有 `edges/trace/node_groups` 之上提供上下游图形化 lineage（对标 NetSuite Lineage Map/金蝶全流程跟踪）；先做只读 API 契约评估，不阻塞 S0–S7。

### 4.10 逆向/红字与退货正向场景（S9 候选，未落码）

本文 S0–S8 保持冲销引擎只读继承；口径上**逆向 = 取消/全额冲销 + 红字/部分冲销调整**，**退货 = 独立正向 DocFlow**（正数量、独立状态机/池、引用原单并受可退量守卫，不写原正向池的 `counter/red` 边）。细化契约（`flow_kind/reversal_tier/reversal_anchor`、退货 `origin_ref_required/returnable_guard`、预检/校验/守恒/可退量/幂等/循环防护、场景矩阵与 AC-RR）见 [spec-doc-flow-reversal-return-2026-12-22.md](./spec-doc-flow-reversal-return-2026-12-22.md)，待评审立项后实施。默认 `flow_kind=normal` 规则仍拒绝 `qty <= 0` 且不写 `red_ink/counter` 边。

---

## 5. 实施切片

| 切片 | 范围 | 关键文件 | 退出条件 |
|---|---|---|---|
| **S0 守卫与清债** | 盘点规则/字段；建立“字段消费者清单”（schema 字段 → 运行期消费者/显式 reserved）；加 schema↔store↔迁移一致性守卫；冻结新增手写 DDL；建立 `doc_flow_rule` 当前基线清单（只读） | `meta/tests/**/doc_flow*`、`meta/core/doc_flow_rule_store.py`、`meta/schemas/doc_flow_rule.yaml` | 新守卫测试通过；未改业务行为；报告现有规则来源清单与死字段清单（G9/G10 等） |
| **S1 规则真源/覆盖** | 新增声明目录与 seed/check 工具；移除启动覆盖；租户覆盖解析与缓存失效；迁移期收口内联规则 | `meta/config/doc_flow_rules/*.yaml`、`meta/tools/doc_flow_rule_seed.py`、`meta/core/app_registry.py`、`meta/core/rule_provider.py`、`doc_conversion_contract.py` | seed 幂等/`--check` 有效；重启不覆盖；租户覆盖生效；单测覆盖 |
| **S2 校验与 simulate** | contract 补全校验（pool/BO/display/表达式/lookup/冲突/字段类型兼容/单据类型/聚合声明）；dry-run simulate/explain 纯函数；错误码统一 | `meta/core/doc_conversion_contract.py`、`doc_flow_derive_engine.py`、`doc_flow_api.py`、`doc_flow_service.py`、相关单测 | 非法 pool/BO/表达式/lookup/重复规则/类型不兼容全被拒；simulate 零写入；死字段非默认值被拒；错误码/`fix_hint` 单测 |
| **S3 lookup 元数据化** | `doc_flow_lookup.yaml`、迁移 tenant_id+PK、resolver/loader/service、Customizing 组件/排序/校验 | `meta/schemas/doc_flow_lookup.yaml`、`doc_flow_lookup_store.py`、`customizing_package.py`、`rule_package_delivery_service.py`、新迁移 | 租户覆盖/屏蔽语义生效；包导出/应用/回滚往返测试；旧数据保留 |
| **S4 生命周期/API/权限/UI** | revision 表/服务/审计；副作用 API；权限 helper；前端 Copy Control 工作台 | `meta/schemas/doc_flow_rule_revision.yaml`、`doc_flow_service.py`、`doc_flow_api.py`、新前端页面/组件、权限配置、测试 | 版本/回滚/并发冲突/权限拒绝/审计全部可验；旧 API 回归通过；UI 可完成基本配置-试算-发布-回滚 |
| **S5 hook 运行** | hook 注册表 kind/协议；引擎三阶段调用与事务回滚；contract 校验；fixtures/测试 | `doc_flow_mapping_hooks.py` 或新 hook registry、`doc_flow_derive_engine.py`、`doc_flow_action.py`、测试 | check 拒绝不写库；map 覆盖字段白名单校验；create patch/异常回滚；未注册 hook fail-closed |
| **S6 CAP-10 盘点与试点** | 全部 `create_from_*` 盘点分类；选 1 域做 A/B 等价迁移 + parity 测试 | `docs/` 盘点表、目标域 service、`doc_flow_rule` 配置、测试 | 盘点完成并审批；试点域新旧输出等价；旧 API 兼容；无回归测试失败 |
| **S7 对标策略补齐（P1）** | 4.9.1 文档/行类型映射；4.9.2 选单/追加过滤+排序；4.9.3 合并聚合+旧字段处置；4.9.4 有序表单服务；4.9.5 扩展/base_version/diff/XML 视图 | `meta/schemas/doc_flow_rule.yaml`（additive 字段）、`doc_flow_conversion.py`、`doc_flow_batch_engine.py`、`doc_flow_derive_engine.py`、`doc_conversion_contract.py`、API/UI、新测试 | S7 各项验收 AC-15–AC-19 通过；新旧规则兼容；simulate 可解释；无静默降级 |
| **S8 评估项（P2）** | 尾差、单位换算/translator、集团/组织作用域、全链路可视化 | 评估文档、`trigger_gates.yaml`、决策项 | 产出评估与触发条件，不直接改运行逻辑；经人类决策后再立项 |

> S0–S3 可并行于测试基础设施，但 S4 的发布/回滚必须复用 S1/S2 的真源与校验；S5 的 hook 校验依赖 S2；S6 在 S1–S5 稳定后启动；S7 依赖 S1/S2/S3 的真源与校验，可先于 S4 的完整 UI 做后端契约与 simulate；S8 不阻塞前序切片。

---

## 6. 验收矩阵

| 编号 | 场景 | 预期 | 所属切片 |
|---|---|---|---|
| AC-01 | 平台规则声明与 DB 基线一致 | `seed --check` 返回 0；缺失/漂移返回 1 且输出差异 | S1 |
| AC-02 | 规则修正后重启 | 直接修正的规则字段在服务重启/应用加载后保持不被覆盖 | S1 |
| AC-03 | 租户覆盖 | 租户 active 覆盖生效；停用/删除后回落平台基线；不串租户 | S1 |
| AC-04 | 非法 pool / 不存在的 target_line_bo / 缺失 head_fk_field / display_fields 拼写错误 | validate 拒绝，返回 issue path/code；不产生 effective 规则 | S2 |
| AC-05 | 表达式引用不存在字段 / 缺失 lookup_code | validate 拒绝；运行期给 `fix_hint`；不写目标/边 | S2 |
| AC-06 | simulate | 有数据映射预览与 warning；DB 行数/边/取号不变；无权限拒绝 | S2 |
| AC-07 | lookup 租户覆盖/屏蔽 | 平台默认 + 租户 override 生效；`is_active=0` 屏蔽；空码表报 `DOC_FLOW_LOOKUP_MISSING` | S3 |
| AC-08 | lookup 配置包 | 导出/导入/回滚往返一致；lookup 先于 rule 应用；旧包兼容 | S3 |
| AC-09 | 版本与并发 | draft 不影响运行；publish 生成 published 版本 + effective 更新；并发 publish 409；rollback 生成新版本且行为回到旧版 | S4 |
| AC-10 | 审计与权限 | 每次 publish/deprecate/rollback/lookup 变更有 actor/tenant/before/after 审计；无权限 API 返回 `DOC_FLOW_FORBIDDEN`；`/derive` 缺源读或目标创建权限被拒 | S4 |
| AC-11 | hook 运行 | `check_hook` 拒绝零写入；`map_hook` 字段生效且非法字段拒绝；`create_hook` patch 生效、异常整单回滚；未知 hook 发布/运行 fail-closed | S5 |
| AC-12 | 旧路径回归 | 既有 `/derive`、`/edges`、`/trace`、单测、Customizing 旧包全部通过且响应形状兼容 | S0–S5 |
| AC-13 | schema 漂移守卫 | YAML/store/迁移字段一致性守卫通过；新增手写 DDL 被守卫拦截 | S0/S3 |
| AC-14 | CAP-10 试点 | 试点域新旧实现输出/边/金额/数量逐项一致；旧 API 兼容；无回归 | S6 |
| AC-15 | 字段消费者守卫 | `doc_flow_rule.yaml` 每个字段都有消费者或显式 reserved；G9/G10 死字段在严格测试被标记/拦截；非默认 `merge_key/merge_strategy` 不再静默忽略 | S0/S2/S7 |
| AC-16 | 文档/行类型映射 | 非空类型映射在选单/派生时正确过滤/设定目标类型；不匹配拒绝并给原因；空值兼容“不限制” | S7 |
| AC-17 | 选单/追加过滤与排序 | `selection_conditions.select/append` 与 `sort_by` 在选单查询/批处理中生效；追加选单选单不重复消耗；非法表达式/字段发布拒绝 | S7 |
| AC-18 | 合并聚合 | 多源/多行合并按 `aggregation` 输出 sum/avg/count/min/max/join；分组/行序确定；数量/金额守恒或明确 warning；simulate 展示聚合结果 | S7 |
| AC-19 | 表单服务/扩展层 | `form_services` 按声明顺序执行且前后字段可解释；未知服务/非法参数拒绝；base_version 与基线 diff 正确显示、不自动覆盖租户覆盖；JSON/XML 快照往返一致 | S7 |
| AC-20 | 字段类型兼容与自定义字段映射 | 源/目标字段类型按兼容矩阵校验；不兼容或缺少显式 translator/单位换算声明时发布拒绝；自定义字段/特征组字段能按元数据解析并参与映射校验 | S2/S7 |

**建议验证入口**（落码后）：

- 后端：`python d:\filework\test.py --root D:\filework\<worktree> --file meta/tests/service/doc_flow/...`、`--file meta/tests/tools/...`
- 包/迁移：对应 `test_package_delivery`、migration 契约测试（按现有命名）
- 前端：现有 Vitest/MSW 套件覆盖管理页只读/写入烟测
- 知识/索引：`python scripts/gen_specs_index.py --check`、`python scripts/check_agent_knowledge.py --strict`

---

## 7. 开放问题（落码前评审冻结）

| 编号 | 问题 | 推荐默认 |
|---|---|---|
| Q1 | 规则/码表管理权限码如何接入现有权限点？ | 复用现有 BO 权限 helper，并为管理操作新增 `doc_flow_rule:manage` / `doc_flow_lookup:manage`（权限 owner 登记） |
| Q2 | 平台基线变更是否必须通过 Customizing/发布流程？ | 声明目录 + seed `--sync`/包账本二选一统一入口；生产不允许直接手改 DB 生效行 |
| Q3 | hook 协议是否允许跨表写？ | 不允许；`create_hook` 仅允许事务内目标行 patch，跨聚合动作写业务服务/事件另行设计 |
| Q4 | `doc_flow_lookup` 租户覆盖粒度？ | 按 `source_value` 覆盖/补充 + `is_active=0` 屏蔽，保留平台底表 |
| Q5 | S6 CAP-10 试点域选哪个？ | S6 前完成全量盘点后按“高频/低风险/可声明化”评分选 1 个 |
| Q6 | 是否保留 `app.yaml` 内联 `doc_flow.rules`？ | 迁移期兼容读取但不写库；新配置只走声明目录/管理 API/租户包 |
| Q7 | 是否需要平台/集团/组织多级规则作用域？ | 先做平台(0)+租户(>0)；集团/组织维度需产品明确多组织管理模型后再立项，不在 S0–S7 引入 |
| Q8 | 首批内置表单服务清单与冻结边界？ | S7 评审冻结最小集（字段赋值/表达式/单位换算/税价重算等），只做平台内置代码服务，不做租户脚本 |
| Q9 | 尾差、单位换算/translator 是否进入近期版本？ | 先做类型兼容矩阵与显式转换声明；尾差登记 `trigger_gates.yaml`，经业务确认舍入/调差口径后实施 |
| Q10 | 租户覆盖是否允许“扩展层 patch”而非整条快照？ | 本期仍用整条快照 + `base_version`/diff/继承视图；若未来需要 patch 语义，单独评估与兼容策略 |

---

## 8. 参考

- `meta/schemas/doc_flow_rule.yaml`
- `meta/core/doc_conversion_contract.py`
- `meta/core/doc_flow_rule_store.py`
- `meta/core/doc_flow_derive_engine.py`
- `meta/core/doc_flow_mapping_hooks.py`
- `meta/core/doc_flow_lookup_store.py`
- `meta/core/doc_flow_registry.py`
- `meta/core/doc_flow_schema.py`
- `meta/core/app_registry.py`
- `meta/api/doc_flow_api.py`
- `meta/services/doc_flow_service.py`
- `meta/core/customizing_package.py`
- `meta/services/rule_package_delivery_service.py`
- `src/components/business/DocFlow/DocFlowDerivePanel.vue`、`DocFlowSourcePicker.vue`、`DocFlowTracePanel.vue`、`src/services/domain/X1/docFlowService.js`
- `docs/adr/ADR-0003-customizing-transport-and-doc-conversion-boundary.md`
- `docs/specs/spec-integration-module-2026-11-15.md`
- `docs/specs/plan-integration-p1p2-2026-11-16.md`
- `docs/specs/spec-rule-model-evolution-2026-12-18.md`
- `docs/specs/spec-layered-config-delivery-ai-coding-2026-12-19.md`
- `docs/specs/spec-doc-flow-reversal-return-2026-12-22.md`（S9 候选：逆向/退货/红字细化规格）

**头部产品公开资料（对标调研）**：

- 金蝶云 BOS 单据转换规则：<https://help.open.kingdee.com/dokuwiki/doku.php?id=%E5%8D%95%E6%8D%AE%E8%BD%AC%E6%8D%A2%E8%A7%84%E5%88%99>
- 金蝶云 BOS 平台特性：<https://help.open.kingdee.com/dokuwiki/doku.php?id=bos%E5%B9%B3%E5%8F%B0>
- 用友 YonBIP 单据特征同步/转换映射参考：<https://bip.yonyou.com/#/column-detail/Document-feature-synchronization>
- 用友 YonBIP 转换规则字段类型说明（帮助中心）：`https://yonbip.diwork.com/iuap-hc-client/ucf-wh/client/index.html#/detail/XTLCZX0032`
- SAP S/4HANA Copy Control / Document Flow（学习资料）：<https://open-exam-prep.com/study-guides/sap-s4hana-sd/sales-documents-orders/copying-control-document-flow>
- SAP SD Copy Control 参数说明（VOFM requirements / data transfer routines）：<https://thesdvault.com/sap-sd-copy-control>
- Oracle Fusion Cloud Order Management 官方帮助（Extensible Flexfields/Extensions）：<https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25d/faiom/guidelines-for-setting-up-extensible-flexfields-in-order.html>
- Microsoft Dynamics 365 Business Central Copy Document：<https://learn.microsoft.com/en-us/dynamics365/business-central/sales-how-sell-products>
- Microsoft Dynamics 365 Business Central Copy Document Mgt. 事件：<https://learn.microsoft.com/ja-jp/dynamics365/business-central/application/base-application/codeunit/microsoft.utilities.copy-document-mgt.>
- Microsoft Dynamics 365 SCM 销售订单转采购订单同步选项：<https://learn.microsoft.com/en-gb/dynamics365/supply-chain/sales-marketing/tasks/create-purchase-order-sales-order>
- NetSuite Order Management SuiteApps / Transaction Lineage Map：<https://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_1508778720.html>
- Odoo Invoicing processes（销售订单→交货/开票）：<https://www.odoo.com/documentation/master/applications/finance/accounting/customer_invoices/overview.html>
