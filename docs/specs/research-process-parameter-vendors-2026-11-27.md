# 工艺参数（过程指令 / 参数采集）头部产品研究：Oracle Fusion / SAP PP-PI / Siemens Opcenter

> 目的：为工艺参数「定义侧（`process_instruction`）→ 采集侧（`measurement_record`）」的模型做厂商对齐，回答三个核心问题：
> 1. set（下发目标）vs collect（采集实际）的双向语义怎么落地。
> 2. 采集的参数值落点（专门的工序参数结果 vs 通用观测），以及是否记录「是否在范围内」。
> 3. 范围校验与必填校验的语义（记录性告警 vs 阻断报工）。
> 范围：Oracle Fusion Cloud Manufacturing（25C 官方 demo 转录）、SAP PP-PI（PI Sheet / Control Recipe / Process Instruction）、Siemens Opcenter（Execution Foundation / Quality）。
> 状态：研究结论（仅文档），不改代码不改表。

---

## 1. 结论摘要（TL;DR）

1. **「参数定义（规格）与采集值（事实）分离」是主流共识**：Oracle 是 Operational Parameters 主数据（name/code/type/UOM/target/min/max）→ 挂到 Work Definition Operation（形成 per-operation 规格）→ 报工时采集 actual value；SAP 是 Process Instruction Category + Characteristics（目标值/公差/单位）分配到 Phase。我们 `process_instruction`（定义，含 direction=set/collect）→ `measurement_record`（采集事实）的分层**正确**。

2. **set / collect 双向语义得到印证**：Oracle Operational Parameters 有 Type=Collect/Set；SAP PI Sheet 通过 Control Recipe 下发 set value 到设备、通过 Process Message 回传 collect value。我们 `process_instruction.direction ∈ {set, collect}` **正确**。

3. **采集来源二元（自动 / 手工）是标准**：Oracle 明确「automated parameters（设备 sensor event，绑 equipment resource instance 到 workstation）＋ 操作员手工输入」；Opcenter Automation Gateway 做 in-process parameter binding（从自动化层采尺寸/扭矩/温度/压力，绑定 work order operation）。我们 `measurement_record.source ∈ {MANUAL, IOT, API, WORK_ORDER, ...}` **已覆盖**。

4. **关键缺口：主流产品都记录「是否在范围内（in range）」，我们缺失**。Oracle 的 EPR（电子生产记录）对每个参数显示 `specifications（min/max/UOM/target）+ actual value + whether they were in range + collection time + captured by + equipment`；Opcenter / 各 SPC 引擎也把「对上下限判定（绿/红）」作为 variable characteristic 的核心。我们 `measurement_record` 只有 `value_num/value_text`，**没有 in_range 判定，也未在采集时关联参数规格（`process_instruction` 的 min/max）**。

---

## 2. Oracle Fusion：工艺参数采集全流程（25C 官方 demo）

官方「Collect Operational Data When Executing Production at a Workstation」demo 给出完整闭环：

### 2.1 参数定义（Operational Parameters 主数据）

| 属性 | 说明 |
|---|---|
| parameter name / code / description | 唯一 name + code |
| Data Type | `numeric` / `string` |
| UOM | numeric 必选（common definition） |
| default target / minimum / maximum | 可选默认目标 / 上下限 |

### 2.2 挂到 Work Definition Operation

- 每个 operation 有 **Parameters 页签**，从参数主数据列表添加参数。
- 可编辑 target / min / max，形成 **operational parameter specification**（per work definition operation 的规格）。

### 2.3 执行时采集（completion flow / 报工）

- 采集发生在 **completion flow**（完成/报工流程），采集后 operation 照常完成。
- **自动采集**：connected equipment（sensor event types + equipment resource instance 映射到 workstation）→ automated parameters section。
- **手工采集**：operator 手工输入参数值。
- 采集的参数 **归属到该次 completion（报工事务）**。

### 2.4 落点（生产历史 + 电子生产记录）

- 实际值存 **production history**（生产历史事实）。
- 显示在 **EPR（Electronic Production Record）**，每个完成事务含：
  - `specifications`（min / max / UOM / target）
  - `actual values`
  - **`whether they were in range`（是否在范围内）**
  - `collection time` / `captured by` / `equipment details`

**对我们的直接启示**：Oracle 把「规格（min/max/target）」与「采集事实（actual value）」分离，并在事实侧记录「是否在范围内」——**范围判定是记录性的，不是阻断报工**（采集后 operation 照常完成）。

---

## 3. SAP PP-PI：Process Instruction / PI Sheet / Control Recipe

（依据 `spec-routing-process-manufacturing-benchmark-2026-11-01.md` §2.2/§2.5 + SAP 数据字典）

| 概念 | 语义 |
|---|---|
| Process Instruction | = **Process Instruction Category**（定制对象）＋ **Characteristics**（目标值 / 公差 / 单位），分配到 Phase |
| PI Sheet（COCHP） | 操作员在工序执行时填写的电子作业指导书，承载 set / collect 两类参数 |
| Control Recipe | 从 Process Order 下发到 Process Control（DCS/PLC），含 Process Instruction 的下发值 |
| Process Message | 设备采集的实际值回传（collect 方向） |

**set / collect 语义**：
- **set（下发）**：目标值（配方/设定值）经 Control Recipe 下发到设备。
- **collect（采集）**：实际值经 Process Message 从设备/操作员回传。

**范围校验**：Characteristics 带目标值/公差/单位，采集值对上下限判定（超差触发告警/消息），与 Oracle 的 in-range 记录同构。

**对我们的启示**：SAP 印证了 `direction=set`（下发，目标值）与 `direction=collect`（采集，实际值）是两个方向的独立语义；采集值对特性上下限判定。

---

## 4. Siemens Opcenter：参数绑定 + 规格内监控 + SPC

| 能力 | 说明 |
|---|---|
| Automation Gateway（Execution Foundation） | **in-process parameter binding**：从自动化层采集尺寸/扭矩/温度/固化时间/压力/序列号，绑定 work order operation，自动打上正确生产上下文，消除手工录入 |
| 5Ms — Measure | MES 监控测量值，**确保在规格限制（specification limits）内**；SPC 主动监控趋势识别朝超规格方向发展的过程 |
| Quality Control | 采集检验结果（variable characteristic，带 LSL/USL），绿=范围内 / 红=范围外，SPC 控制图 |

**对我们的启示**：Opcenter 印证了三点——① 自动采集（设备层）与手工采集并存；② 测量值对规格限制判定（in-range）；③ 规格限制（LSL/USL）与采集事实分离。

---

## 5. 三厂商对照与对我们模型的验证 / 缺口

| 维度 | Oracle Fusion | SAP PP-PI | Opcenter | 我们现状 | 结论 |
|---|---|---|---|---|---|
| 参数定义 | Operational Parameters（name/code/type/UOM/target/min/max） | Process Instruction Category + Characteristics | Specification（nominal + USL/LSL） | `process_instruction`（parameter_code/name/data_type/uom/target/min/max） | ✅ 一致 |
| set / collect | Type = Collect/Set | Control Recipe（set）/ Process Message（collect） | setpoint / actual | `direction ∈ {set, collect}` | ✅ 一致 |
| 采集来源 | 设备自动 + 操作员手工 | 设备 + 操作员 | Automation Gateway + 手工 | `source ∈ {IOT, API, MANUAL, ...}` | ✅ 一致 |
| 采集落点 | production history + EPR | Process Message / 批次特性 | 检验结果 / SPC 数据 | `measurement_record`（subject=WORK_ORDER, source=WORK_ORDER） | ✅ 复用通用观测可行 |
| **范围判定** | **记录 whether in range** | 超差告警/消息 | **绿/红（对 LSL/USL）** | ❌ **无 in_range，采集时不关联规格** | ⚠️ **缺口** |
| 必填/强制采集 | completion flow 采集 | PI Sheet 必填特性 | 检验计划必录 | `process_instruction.is_required` + R6「inspection_id 非空强制」 | ⚠️ 语义待明确 |

---

## 6. 结论与回写建议（对应 D1-D6 spec R6）

**验证通过的部分**（无需改）：`process_instruction`（定义，set/collect 双向）+ `measurement_record`（采集事实，多态主体 + 来源渠道）的分层与主流完全一致，D1-D6 R6「复用 `measurement_record`（`subject_type='WORK_ORDER'`、`source='WORK_ORDER'`、`source_ref='work_order_operation:<id>'`）」方向正确。

**三个缺口（建议在工艺参数采集落地时补）**：

1. **采集时关联参数规格**：`measurement_record` 需回链 `process_instruction`（或至少 `parameter_code`），否则采集值无法对应「该采哪个参数、其 min/max/target 是什么」。主流产品都保留「规格 → 事实」的引用关系。现有 `measuring_point_id` / `characteristic_id` 是资产域/检验域的规格引用，**不是制造域工艺参数规格**，需区分。

2. **记录「是否在范围内」（in_range）**：Oracle EPR 明确记录 `whether they were in range`，Opcenter 绿/红，SAP 超差告警。建议 `measurement_record` 增 `in_range`（或采集服务在写事实时按 `process_instruction.min/max` 计算后回写），语义为**记录性判定（非阻断报工）**——与 Oracle 一致：采集后 operation 照常完成，in_range 只进生产记录。

3. **明确「必填参数」是否阻断报工**：Oracle 是 completion flow 采集（未明示缺失是否阻断）；SAP PI Sheet 有必填特性。我们的 `process_instruction.is_required` + D1-D6 R6「inspection_id 非空强制」需在报工服务里明确：`is_required=collect` 参数缺失时 → `PRODUCTION_PARAMETER_REQUIRED` 阻断，还是只告警。**建议必填参数缺失阻断报工**（与检验强制采集口径一致），非必填参数缺失不阻断。

---

## 来源

- Oracle Fusion Cloud SCM 25C「Collect Operational Data When Executing Production at a Workstation」（Readiness demo 转录）— http://docs.oracle.com/en/cloud/saas/readiness/common/rrdem/collect-operational-data-when-executing-production-at-a-workstation.html
- Oracle Fusion Manufacturing「Create and Use Process Operational Parameters in Work Definitions」— https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25d/faumf/create-and-use-process-operational-parameters-in-work-definitions.html
- Siemens Opcenter「OT to MES Integration with Industrial Edge and Opcenter」（Automation Gateway in-process parameter binding）— https://www.siemens.com/en-gb/content/architecture-hub/op-center/
- Siemens Opcenter「Controlling the 5Ms — Part 4: Measure」— https://blogs.sw.siemens.com/opcenter/controlling-the-5ms-in-pursuit-of-product-quality-part-4-measure/
- SAP ABAP Table COCHP（PI sheet: Control Recipe Header）— https://www.sapdatasheet.org/abap/tabl/cochp.html
- 既有研究 `spec-routing-process-manufacturing-benchmark-2026-11-01.md`（§2.2 Fusion Operational Parameters / §2.5 SAP PP-PI Master Recipe）
