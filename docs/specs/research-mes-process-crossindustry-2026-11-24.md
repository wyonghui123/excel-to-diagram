# 跨行业 MES 主数据研究：流程 / 换线 / 工装寿命 / 批次控制

> 2026-11-24 · 性质：研究（不直接约束实现，结论进 `spec-mes-masterdata-2026-11-24.md` v1.2）
> 目的：回答「这套 MES 主数据是否支持不同制造行业」，补齐流程行业、换线、工装寿命、批次控制四块的业界基线。

---

## 0. 结论

1. **配方不是新物种，是分层**。ISA-88 把配方分四层：General / Site / Master / Control。我们的 `work_definition(definition_kind='recipe')` 只应对应 **Master recipe**（设备相关、可执行模板）；Control recipe 是批次实例，属事务域，不进主数据。
2. **流程行业的主数据核心是「物料规格 + 配方 + 设备组（equipment train）」**，不是「工序先后」。Siemens Opcenter Process 明确以 materials / formula / recipe / batch management + 规格管理为主数据骨架。
3. **换线矩阵是独立维度**，不是 `setup_minutes` 一个数。SAP 用两级分组（setup category group + setup group）构成矩阵，按「前一产品组 × 后一产品组」取换型时间。
4. **工装寿命 = 上限 + 计数 + 预警 + 强制更换**，计数单位可以是次数或切削时间；计数是运行累计值（事务），上限是主数据。
5. **批次/序列号控制是物料主数据开关**：Oracle 的 serial control 有「无控制 / 收货时录入 / 预置」三档，lot control 同样在 item 属性上；我们 `items` 表当前**完全没有**这类字段，是真实缺口。

---

## 1. ISA-88 配方四层与我们的映射

| ISA-88 层 | 内容 | 我们的落点 |
|---|---|---|
| General recipe | 企业级、与设备无关的产品配方 | `work_definition(definition_kind='recipe')` + `org_id=集团` + revision |
| Site recipe | 站点级，含本地物料编码/法规/EHS 差异 | 同表，`org_id=工厂`，独立 `code` 或 revision |
| Master recipe | 绑定 process cell / equipment class，含 phase 参数、期望时长、过程检查 | 同表 + `work_definition_operation`（工序/阶段）+ `operation_parameter`（参数）+ `operation_resource_requirement`（设备类绑定） |
| Control recipe | 单批次实例，含 Batch ID、计划开始时间 | **不入主数据**：由工单/批次事务实例化 |

要点：
- 四层不是四张表，而是**同一模型的四级实例化**；我们用 `org_id` + `revision` + 引用关系表达前三级，第四级落事务。
- Master recipe 的「equipment class 绑定」= 我们 `operation_resource_requirement.resource_group_id`（而不是具体 `resource_id`），这是当前设计已具备的能力。
- 结论：**流程行业不需要新增「配方表」**，`definition_kind='recipe'` 已足够；缺的是参数化与网络拓扑（见 §6）。

---

## 2. 流程行业头部产品的共同主数据要素

| 产品 | 主数据要素 |
|---|---|
| Siemens Opcenter Execution Process | materials、formula、recipe、BOM、批次管理；与规格管理系统集成，管理原料关键特性（酸度、粘度）与时效参数（成熟度、保质期） |
| Rockwell PharmaSuite | 配方/工艺、物料与容器、洁净状态、电子批记录（eBR） |
| Werum PAS-X | Master Batch Record（MBR）、物料/容器、设备与洁净区、称重与配料 |
| Emerson Syncade | 配方、物料、设备单元、订单/批次 |
| SAP Digital Manufacturing / PP-PI | Master Recipe、Production Version、Resource、Master Inspection Characteristic、Batch |

横向归纳出 5 类主数据：

1. **物料规格**（含可变特性：酸度/粘度/水分/效期）→ 我们已有 `attribute_definition` + `item_attribute_values` + `batch_attribute_values`，**可承载**。
2. **配方/公式**（含版本、批量基准、收率）→ `work_definition(recipe)` + revision，**可承载**；收率缺口见 §6。
3. **设备组 / equipment train**（一组设备按顺序完成一个 phase）→ `resource_group`（`work_unit`/`station`），**可承载**；但缺「设备组内顺序」语义。
4. **批次与时效**（batch、shelf life、retest）→ `batches` + `items.shelf_life_days`，**部分可承载**；缺物料级批次控制开关。
5. **洁净/清洁状态**（clean / dirty / cleaning，清洁有效期）→ **缺失**，属流程行业独有；建议不进 P1/P2，作为行业扩展点声明。

参考：Siemens 官方对 Opcenter Execution Process 的定位是 "materials, formula, recipe and batch management"，并强调原料可变特性与时效参数。

---

## 3. 换线矩阵（Setup Matrix）

SAP 的做法（`SAPinsider` 对 setup matrix 的说明）：

- 矩阵由**两级分组**构成：`setup category group`（粗分组）与 `setup group`（细分组）。
- 一张矩阵给出「前一产品组 → 后一产品组」的换型时间，用于有限产能下的排序优化。
- 应用场景：单产线、同一时刻只生产一种产品、混合订单排序。

COSMO 的实现进一步说明矩阵维度可以是：**工作中心 / 物料 / 工装** 三者之一或组合。

对我们的启示：

| 方案 | 评估 |
|---|---|
| 继续用 `work_definition_operation.setup_minutes` 单值 | 只支持固定换型时间，无法表达「A→B 比 A→C 快」 |
| 新建 `changeover_matrix` 表（from_group × to_group × resource_group → setup_minutes + clean_minutes） | 标准做法，正确但增表 |
| 用 `attribute`/`rate` 机制硬凑 | 语义错位，不可取 |

**建议**：P1/P2 不建；在规格中声明为「已知缺口 + 触发条件（承接流程/食品/涂料行业时启用）」，并给出最小模型草案，避免后续重复讨论。

---

## 4. 工装 / 模具寿命（Tool Life）

业界的共同模型（Syntec 刀具寿命管理、MES-DX 治具/金型管理、迈斯线束刀具预警）：

- **上限**：按使用次数（shots）或切削时间（minutes）设定上限（如 10000 次）。
- **计数**：每次使用累加；达到 95% 预警，达到 100% 强制更换/停机。
- **归属**：上限是主数据（随工装），计数是运行累计（事务或投影）。

对我们的启示：

| 事实 | 权威 |
|---|---|
| 寿命上限 + 计量单位 | `equipment`（`asset_class=TOOL`）新增字段，主数据 |
| 已用次数/时长 | 事务累计 → 投影到 `equipment`，标注 derived |
| 预警阈值 | 主数据（百分比或绝对值） |

结论：**不建 Tool 表**（沿用既有决定），只在 `equipment` 上加寿命上限与计量单位；已用值走投影，符合 SS1 的「派生不入库为权威」。

---

## 5. 批次与序列号控制

| 系统 | 字段位置 | 取值 |
|---|---|---|
| Oracle Inventory | item 属性 `Serial Generation` | No serial number control / Dynamic entry at inventory receipt / Predefined / ... |
| Oracle Inventory | item 属性 `Lot Control` | No control / Full control 等 |
| SAP MM | material master 的 batch management indicator | 批次管理开/关（另有 valuation class 等） |

共同点：**「该物料是否批次/序列号管理」是物料主数据开关**，不是库存事务属性。

我们现状：`items` 表 grep `control` / `lot_*` / `serial_*` **零命中**；`batches` 表存在但只覆盖「批次实例」，缺「物料是否需要批次」的开关。

这是跨行业（尤其食品、化工、医药、电子）的**硬缺口**，不是可选项。

---

## 6. 对我们的 5 条修订建议

| # | 建议 | 期次 |
|---|---|---|
| R5 | `items` 新增 `lot_control`（none/warn/full）与 `serial_control`（none/entry/preset） | P1 |
| R6 | `equipment` 新增 `life_limit` + `life_uom_id` + `life_warn_pct`；已用值 `life_used` 为投影 | P2 |
| R7 | 规格 §0 增加「适用行业与边界」表，明确支持/部分/不做 | 本文档落地 |
| R8 | 换线矩阵列为 P3 触发项，给出最小模型（from_group/to_group/resource_group/setup_minutes/clean_minutes），不实现 | P3 |
| R9 | 流程网络（非顺序工序）列为 P3 触发项，最小模型 `operation_dependency`（predecessor/successor/依赖类型/lag），不实现 | P3 |

---

## 7. 明确不做（跨行业边界）

| 项 | 原因 |
|---|---|
| 独立 Tool / Die 表 | `equipment(asset_class=TOOL)` 已覆盖台账；寿命用字段表达 |
| 独立 Recipe / Formula 表 | `work_definition(definition_kind='recipe')` 已覆盖 |
| Control Recipe 表 | 属批次事务实例，不进主数据 |
| 洁净状态 / 清洁有效期模型 | 流程行业专属，暂无落地场景 |
| eBR / MBR / 21 CFR Part 11 | 合规模块，非主数据 |
| SPC 控制图 / OEE | 分析域，非主数据 |
| 载具/容器级 genealogy | 事务追溯，非主数据（HU 按需 `hu_type='wip'`） |

---

## 8. 来源

- [ANSI/ISA-88.00.01-2010 Batch Control Part 1: Models and Terminology](https://webstore.ansi.org/preview-pages/ISA/preview_ANSI+ISA+88.00.01-2010.pdf)
- [ISA-88 Batch Control: Physical and Procedural Models](https://v5ultimate.com/glossary/isa-88)
- [Batch Control Architecture, Recipes & Procedural Model](https://open-exam-prep.com/study-guides/isa-cap/system-design-networks-control-standards/batch-control-isa88)
- [Recipe Development Process Re-Design with ANSI/ISA-88 in Pharmaceutical Industry](http://gooa.las.ac.cn/apipaperc/api/paper/pdfdown?wid=JA201904022605964ZK&roid=RO201904022605964ZK)
- [Streamline Your Production Changeovers in Sequence Using the Setup Matrix — SAPinsider](https://sapinsider.org/streamline-your-production-changeovers-in-sequence-using-the-setup-matrix/)
- [COSMO Advanced Manufacturing Pack — Maintenance-/Setup Matrix](https://docs.cosmoconsult.com/us-en/business-central/advanced-manufacturing-pack/PM/maintenance-order-setup-order/maintenance-setup-matrix.html)
- [Syntec Tool Life Management](https://www.syntecclub.com/cncrel/Manual/PDF/Tool%20Life%20Management%20(New%20Version)_ENG.pdf)
- [MES-DX 治工具・金型管理（寿命カウンタ）](https://mes-dx.com/mes-functions/tool-management)
- [迈斯软件 — MES 设备管理（刀具寿命预警）](https://www.hfmes.net/content/593.html)
- [Oracle Inventory Item Attributes](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/24b/faims/inventory-item-attributes.html)
- [Oracle Order Entry/Shipping — Item Attributes](http://docs.oracle.com/cd/A60725_05/html/comnls/us/oe/itmatts.htm)
- [Siemens Opcenter Execution Process](https://plm.sw.siemens.com/en-US/opcenter/execution/process/)
- [What's new in Opcenter Execution Discrete 2607](https://blogs.sw.siemens.com/opcenter/whats-new-in-opcenter-execution-discrete-2607/)
