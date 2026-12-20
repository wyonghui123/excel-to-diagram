# 质量 P2 未实现项：头部产品对标研究（供应商资质 / 设备校准 / 抽样与 AQL）

> 日期：2026-12-20 ｜ 定位：为 `spec-quality-master-data-2026-12-20` §11（P2 蓝图：T-Q7a/T-Q7b/T-Q8/SS-Q09）提供对标依据
> 方法：优先厂商官方帮助/官方产品页；SAP QM 官方 Help 为 JS 渲染抓取受限，采用咨询知识库 + SAP Press 目录 + 行业资料交叉，标注来源等级；社区/模板站仅作解释性参考，不作为产品能力唯一依据
> 范围：仅研究 T-Q7（供应商资质联动、设备校准）、T-Q8（抽样策略/AQL），不涉及 P1 已交付项

## ① 摘要（对 P2 方案的直接结论）

1. **头部产品把「抽样」拆成三层，而非一组字段**：抽样主数据/标准表（SAP Sampling Procedure、Oracle Inspection Level、Dynamics Acceptance Sampling Chart / Item Sampling、Flexible Sampling Plan）→ 计划/检验项挂接（检验特性/检验计划行/质量关联）→ 检检验批次执行时快照与判定。我们的 §11.3 分层方向一致，但 P2-A 需明确**样本数 `sample_size`、每个样本耗用数量 `sample_qty_per_unit`、总耗用量 `sample_quantity`** 三者语义（Oracle 官方定义与建议口径一致）。[cite:5][cite:6][cite:7][cite:9]
2. **固定/百分比抽样与 AQL 的判定语义不同**：Oracle 官方写明 fixed/percentage 下「任一代表样本失败则整批拒收」，AQL 下「失败样本数 ≥ 拒收数才拒收」。因此 P2-A 不能只替换样本量计算而完全不动判定口径；需在规格中显式声明沿用哪种接收规则（我们当前按特性 pass/fail，需补缺陷数/拒收数才谈得上 AQL）。[cite:5]
3. **AQL 不是一张表，而是一套切换体系**：ISO 2859-1/ANSI Z1.4 以正常/加严/放宽 + 转移规则（2/5 拒收转加严、连续 5 批接收转回正常、转移得分 ≥30 转放宽、加严连续 5 批拒收则暂停）为核心；ISO 2859-1:2026 还覆盖一次/二次/多次抽样方案。头部产品中仅 SAP（Dynamic Modification Rule + Quality Level + Skip）与 Dynamics（Flexible Sampling Plan：多 Level + Rounds + Skip-lot + 失败回退）做到动态切换；Oracle Fusion 只做单次正常方案 + 检验水平（Fixed/Percentage/ANSI Z1.4）。**我们 §11.5 将 P2-B 限为「正常单次方案」是合理的 MVP 边界，动态切换应立 P3 并独立规格。**[cite:2][cite:3][cite:8][cite:10][cite:11]
4. **供应商资质在头部产品里是独立主数据/流程，不是检验单字段**：SAP 用 Quality Info Record（供应商 + 物料 + 工厂/采购组织，含释放/冻结日期、免检数量 QE、源头检验、提前期）驱动检验批创建与采购控制；Oracle 用 Supplier Qualification 问卷/资格评审并持续维护；Siemens/ETQ/Veeva 用供应商评估 + PPAP + SCAR + 评分卡。**质量计划只应作为「读取方」在批准/建检时做门禁校检，不应在计划表里复制资质真源**；§11.1 的只读投影 + 开关校验方向正确，但建议补：有效期冻结/释放日期、条件合格须保留条件文本、采购组织/物料/工厂作用域对齐、可审计的例外放行（而非简单 bool 开关）。[cite:4][cite:12][cite:13][cite:14][cite:15]
5. **设备校准的正确对象是「检验/测量设备」而非仅「被检对象」**：SAP 把校准作为 PM 维护计划/任务清单 + 测量点/检验批 + 校准证书；Oracle OPM 有校准规格、有效期规则、校准频次、校准样品与结果处置；MasterControl（CMMS/Asset Excellence）、Siemens IBS QMS gage management 均有独立量具/校准历史/到期监控；法规（FDA 21 CFR 820.72）要求校准记录、溯源、失准处置。**关键修正：我们 §11.2 把 `inspection.equipment_id` 同时当「检验对象设备」与「校准门禁对象」会混淆语义——若门禁是检验用测量设备有效性，应增加「检验所用测量设备/量具」关联（入检验单或检验行），与「被检设备」分列。**[cite:16][cite:17][cite:18][cite:19][cite:20][cite:21]
6. **校准主数据需要「规格/周期 + 记录 + 门禁」三件套**：单条 `next_due_at` 记录不足以支撑到期预警、周期调整、失准重评；头部产品至少包含校准规格/频次（周期/依据）、校准记录（结果/证书/机构/下次到期）、使用前有效性门禁。建议 T-Q7b 在 §11.2 的 `equipment_calibration` 表基础上补 `校准规格/周期`（可放 `equipment` 扩展或独立 `calibration_spec`），并按「到期预警 → 校准执行 → 结果判定 → 使用门禁」细分里程碑。[cite:16][cite:17][cite:18][cite:19][cite:20]
7. **命名冲突必须显式隔离**：我们库内 `calibration_sessions`/`calibration_placements` 是 HCM 绩效校准（B3），头部产品里设备计量校准均属资产/计量域（gage/instrument/calibration）。§11.2 已标注禁止复用；建议对象名用 `equipment_calibration` 并在权限码/菜单位置（质量或资产域）上由业务定夺，避免跨域耦合。[cite:18][cite:19][cite:20]

## ② 研究范围与来源等级

| 产品/标准 | 覆盖模块 | 来源等级 | 主要引用 |
|---|---|---|---|
| SAP S/4HANA QM | 抽样程序 Sampling Procedure、动态修改规则、质量信息记录、供应商评估、源头检验 | P1–P2（咨询知识库/SAP Press 目录/教程站交叉） | [cite:1][cite:2][cite:3][cite:12][cite:13] |
| SAP PM | 校准维护计划、任务清单、检验批、校准证书 | P1–P2（SAP 文档站/行业文章） | [cite:16][cite:21] |
| Oracle Fusion Cloud QM | Inspections Levels（Fixed/Percentage/ANSI Z1.4）、检验计划、抽样判定语义 | P0（Oracle 官方 25C 文档） | [cite:5] |
| Oracle Supplier Qualification Cloud | 供应商资格评审/问卷/持续维护 | P1（Oracle 教程页） | [cite:14] |
| Oracle OPM Quality / EBS | AQL 抽样方案、校准规格/频次/校准样品 | P1（Oracle 官方文档 12.2） | [cite:17][cite:22] |
| Microsoft Dynamics 365 SCM | Item sampling、Acceptance Sampling Chart、Flexible Sampling Plans（多级/轮次/跳批/失败回退） | P0（Microsoft Learn） | [cite:6][cite:7][cite:8][cite:9] |
| Siemens Opcenter Quality / IBS QMS | 供应商评估/PPAP、量具管理/校准历史/到期 | P0–P1（Siemens 官方产品页/案例） | [cite:19][cite:20] |
| ETQ Reliance（现 Octave） | Supply Chain Quality（PPAP/Receiving/SCAR/供应商评分） | P0–P1（产品页/厂商文章） | [cite:15] |
| MasterControl | Asset Excellence：校准控制/维保排程（独立 CMMS） | P0（厂商官网） | [cite:18] |
| Veeva Vault QMS | 供应商质量管理、合规流程/生命周期 | P0（产品概览/产品简报） | [cite:23] |
| ISO 2859-1 / ANSI Z1.4 | AQL 抽样体系、转移规则、2026 版范围 | P0（ISO 官方）+ P1（解释性指南） | [cite:10][cite:11] |
| FDA 21 CFR 820.72 | 检验/测量/试验设备校准要求与记录 | P0（法规原文） | [cite:24] |

## ③ 横向能力矩阵（只列与 P2 相关项）

| 能力 | SAP S/4HANA QM/PM | Oracle Fusion/OPM | Dynamics 365 SCM | Siemens / ETQ / MasterControl / Veeva | 我们 §11 现状 |
|---|---|---|---|---|---|
| 供应商资质真源 | Quality Info Record（供应商+物料+工厂，释放/冻结、QE 免检量、源头检验、提前期）；供应商评估 | Supplier Qualification 独立流程 + 检验水平/接收计划 | 质量关联按供应商/物料/交易事件触发质量订单 | 供应商准入/评估/PPAP/SCAR/评分卡（Siemens、ETQ、Veeva） | `supplier_qualification` 只读投影（0 行）；`category/site` 表未落地 |
| 资质对检验的门禁 | 质量信息记录冻结/释放、无检验控制/QE 豁免、源头检验 | 供应商资格与采购/接收检验衔接（流程级） | 质量关联决定是否生成质量订单、是否免检 | 供应商状态与收货/PPAP/纠正措施联动 | §11.1 T-Q7a 仅计划级参数开关 + 显式映射校验；无豁免数量/冻结字段 |
| 设备校准对象 | PM 设备 + 校准维护计划/任务清单 + 检验批 + 证书 | OPM：校准规格、有效期规则、校准频次、校准样品 | 质量测试/测试组；校准非核心（需外部资产/CMMS） | MasterControl Asset Excellence（校准+维保）；Siemens IBS gage management（量具历史/到期） | `equipment` 无校准字段；`calibration_sessions` 是 HCM 绩效校准（禁复用） |
| 校准门禁语义 | 校准到期/失准设备须受控；校准结果走检验批使用决策 | 校准规格有效期到期需再校准；校准样品结果处置 | —（偏质量检验，仪器校准多集成 CMMS） | 量具校准状态/到期监控，用于测量结果有效性 | §11.2 T-Q7b 拟建 `equipment_calibration`，需补规格/周期与「测量设备」区分 |
| 抽样方式 | Sampling Procedure：固定/百分比/100%/动态 + 验收/拒收数 + AQL | Inspection Level：100%/Fixed Count/Percentage/ANSI/ASQC Z1.4（按检验计划；Receiving/WIP 支持，其他计划仅 100%） | Item sampling（固定/百分比/全牌照）+ Acceptance Sampling Chart + Test Group + Flexible Sampling Plan | 头部 QMS 多为检验/抽样计划挂接测试组（ETQ/FactoryQA 提及 Receiving sampling plans；Siemens 检验规划） | `inspection` 字段已预留 full/fixed/percentage/aql；service 当前仅 full |
| 动态切换/跳批 | Dynamic Modification Rule（正常/加严/放宽/跳过）+ Quality Level（质量水平） | Fusion 未见动态切换（Opcenter/EBS 另有 SPC/抽样，本表不展开） | Flexible Sampling Plan：Level/轮次/时间窗/跳批/失败回退/超时提醒 | 高端 QMS 靠工作流/状态机定制；非开箱即用标准 | 未规划（§11.5 列为 P3 候选） |
| 计划级抽样配置 | 检验特性引用 Sampling Procedure | 检验计划/检验水平关联 | 质量关联 + Test Group 挂抽样与 AQL | 检验计划挂抽样/测试组 | `inspection_plan_line` 无抽样字段（§11.3 P2-A 拟扩展） |

## ④ 分主题深挖与对本项目 P2 设计的启示

### 4.1 供应商资质（T-Q7a）

**头部做法**
- SAP：Quality Info Record 以 **供应商 + 物料 + 工厂（采购组织）** 为作用域，维护释放日期/冻结（block）、检验控制、免检数量（QE）、源头检验与提前期；它直接决定采购订单收货是否生成检验批、是否免检/收费检验。供应商评估与质量水平（Quality Level）作为持续绩效指标，不直接替代资质。[cite:12][cite:13]
- Oracle Supplier Qualification：把「资格定义 → 问卷/预审 → 验证 → 持续维护」做成独立流程，产出资格结论并回写供应商主数据；质量检验侧另有 Receiving Inspection Plan / Inspection Level 决定收货是否检验。[cite:5][cite:14]
- Siemens / ETQ / Veeva：供应商质量以评估/PPAP/SCAR/评分卡 + 受控工作流为主，资质与批准状态属于供应商生命周期/质量流程的产出，检验模块读取结论。[cite:15][cite:19][cite:23]

**与我们 §11.1 的对照与建议**
1. **作用域对齐**：我们的计划锚点是 `supplier_id`（party）+ `supplier_site_id`（locations supplier_site）+ `item_category_id`（item_groups）+ `org_id`（库存组织），而 `supplier_qualification` 是 `relation_id + category_id + org_id(采购组织) + site_id + valid_from/valid_to`。我们的显式映射参数方向正确；需补充「映射版本/生效日期」或至少审计日志，避免 JSON 参数静默漂移改历史判定。
2. **条件合格与例外**：头部产品中条件合格通常携带条件/整改期限并允许放行但留痕（条件文本、复评日期）；SAP 还有冻结/释放日期与 QE 豁免。建议 §11.1 细化：`accept_conditional=true` 时把 `conditions`、`next_review_at` 写入检验单告警或计划备注（只读快照），并增加独立权限 `quality_plan:override_supplier_qualification`（带必填理由、审批留痕）作为业务例外口，而不是只靠参数 `warn` 弱化门禁。
3. **豁免/免检**：SAP QE 与「No inspection」控制说明：资质门禁与「是否建检/免检」是两件事。我们已有 `resolve_inspection_required` 三值模式（P1 已交付）；T-Q7a 不应把资质失败直接等同于「不建检」，而应默认阻断建检/批准并要求处理，是否允许「资质到期但本批免检」需单独参数与审计。
4. **零 DDL 的边界**：SAP 风格要求 `category/site` 成为可引用主数据。当前 `supplier_qualification` 的 FK 依赖表缺失且 0 行，建议把「补齐供应商主数据（category/site/供应商资质投影产生流程）」列为 T-Q7a 的显式前置里程碑，否则只能用 id 映射演示，不能上线生产。

### 4.2 设备校准（T-Q7b）

**头部做法**
- SAP：校准并非 QM 独立主数据，而是 PM 设备 + 维护计划（周期）+ 任务清单（校准项目/标准）+ 检验批（结果记录）+ 使用决策 + 校准证书；量具/测量设备也是 PM 设备一类。[cite:16][cite:21]
- Oracle OPM QM：校准规格（可绑定资源）+ 有效期规则（按分钟/小时/天/周/月/年）+ 校准频次 → 生成校准样品（Calibration Sample）→ 录入检验结果 → 质量处置；到期后需重新校准。[cite:17][cite:22]
- MasterControl：Asset Excellence 将资产生命周期、校准控制、维保排程放在同一 CMMS 体系；Siemens IBS QMS 的 gage management 管理量具类型、校准/借还/维修历史并监控到期。[cite:18][cite:19]
- 法规：FDA 21 CFR 820.72（检验、测量与试验设备）要求校准程序/记录/溯源/状态标识/失准处置/软件确认，说明校准记录必须可追溯且与在用品状态绑定。[cite:24]

**与我们 §11.2 的对照与建议**
1. **核心语义修正（重要）**：§11.2 当前把 `inspection.equipment_id` 作为「校准门禁对象」，但头部实践中校准门禁针对的是**执行检验所用的测量/试验设备**；而 `inspection_plan.equipment_id` 注释为「设备锚点（检验/校准对象）」——存在「被检设备」与「检验用设备」两种语义。建议把两者分列：保留 `plan.equipment_id` 表示被检/校准对象；新增检验用测量设备关联（`inspection.instrument_id` 或 `inspection_line.instrument_id`，视粒度；或 `equipment.equipment_kind=measuring_instrument` 过滤），校准门禁校验后者。若业务只要求「被检设备校准有效才允许检验/使用」，则应在规格中写清语义并调整字段命名，避免双关。
2. **校准规格/周期独立于校准记录**：建议拆两层对象：`calibration_spec`（设备/量具类别、周期、依据标准、有效期规则、首次到期）与 `equipment_calibration`（校准事件/结果/证书/下次到期/机构/状态）；或先在 `equipment` 增周期字段 + 记录表，后续演进。头部产品均支持按设备/量具类型配置周期与有效期规则。[cite:17][cite:18][cite:19]
3. **门禁不只一个点**：校准有效性应在三个点检查——① 计划/检验计划批准引用该校准对象时；② 检验执行/使用前（按 `inspection_date`）；③ 校准到期预警/失准后影响在检批次（审计与在制品拦截）。§11.2 已覆盖 ①②，建议补 ③ 的 P3 候选项（到期任务、失准影响评估/重新检验），并明确不属于 P2。
4. **状态与证据字段**：结果 `pass/fail/limited` + 作废 `status` + 证书/机构/方法/附件引用方向正确；建议补 `calibration_standard`（溯源标准/标准器）、`environment`（温湿度等可选）、`performed_by`；并采用「只作废不物理删」的历史保留（与头部审计要求一致）。[cite:17][cite:24]
5. **命名隔离**：HCM 的 `calibration_sessions/calibration_placements` 与计量校准仅英文同名；建议在 schema description/权限码/菜单命名中显式加 `metrology` 或 `equipment` 前缀（如 `equipment_calibration`），并在测试中保留「不得引用 calibration_sessions」反向断言。

### 4.3 抽样策略与 AQL（T-Q8）

**头部做法**
- SAP QM Sampling Procedure（QDV1 等）：定义抽样类型（固定、百分比、100%、动态）、验收/拒收数、AQL 水平、检验严重度（正常/加严/放宽）与动态修改规则；动态修改规则按供应商/物料/质量水平历史在正常→放宽→加严→跳过间切换，质量水平分阶段并带跳批最大天数。[cite:1][cite:2][cite:3]
- Oracle Fusion Cloud QM Inspection Level：Receiving/WIP 检验计划可选 100%、Fixed Count、Percentage、ANSI/ASQC Z1.4（按收货数量自动推导可接受缺陷上限）；同时定义每个样本所需物料数量与样本 UOM；**百分比/固定抽样任一代表样本失败即整批拒收，AQL 则在失败样本数 ≥ 拒收数时拒收**；Fusion 仅 Receiving/WIP 支持抽样，其他计划仅 100%。[cite:5]
- Oracle OPM/EBS：AQL 单次正常抽样方案，按 AQL 规格与批量区间定义最大可拒缺陷数（如拒收数 ≥3 则判拒）。[cite:17][cite:22]
- Dynamics 365 SCM：Item Sampling 支持固定数量、百分比、整牌照；Test Group 挂抽样计划/AQL/破坏性检测；Acceptance Sampling Charts 由「样本量码字表（批量×检验水平）+ AQL 表（码字×AQL → 样本量/接收/拒收数）」组成；Flexible Sampling Plans 支持多 Level、轮次/时间窗、跳批（如 1/5）、失败回退与超时告警。[cite:6][cite:7][cite:8][cite:9]
- ISO 2859-1（2026 版）：覆盖一次、二次、多次抽样；切换规则是体系一部分（正常起步、2/5 拒收转加严、加严连续 5 批接收转正常、转移得分 ≥30 且生产稳定/批准转放宽、放宽 1 批拒收转正常、加严 5 批拒收暂停）；ANSI/ASQ Z1.4 转移规则原理一致。[cite:10][cite:11]

**与我们 §11.3 的对照与建议**
1. **P2-A 的边界修订**：§11.3 P2-A 目前仅 fixed/percentage 样本量计算，建议同步定义**接收判定**：按 Oracle 官方口径，fixed/percentage 若任一检验样本/特性失败则整批拒收——这需要 `inspection_lines` 现有 pass/fail 即可；但 `sample_qty_per_unit` 是「每个样本的检验耗用量」而非「每个样本的样本数」，不要把耗用量当缺陷计数。总量 `sample_quantity = sample_size × sample_qty_per_unit` 应作为派生只读校验对象（参照 Oracle 的 sample qty per test）。
2. **P2-B 的范围调整**：建议更名为「AQL 抽样标准表主数据 + 单次正常检验（Single Normal）」，明确不承诺转移规则；AQL 表对象沿用 Dynamics 的「码字表 + AQL 表」或合并为区间行（标准+检验水平+AQL+批量区间→样本量码/样本量/Ac/Re），并允许业务维护标准版本（ISO 2859-1 / ANSI Z1.4），不是写死在代码里。[cite:8][cite:10]
3. **缺陷/拒收模型前置**：Oracle/SAP/Dynamics 的 AQL 判定依赖每个样本或每特性的缺陷数 `defect_count` 与接收/拒收数；我们当前 `inspection_lines` 只有逐项 pass/fail。若只做「样本量查表 + 手工录入合格/不合格样本数」，可先加 `inspections.accept_qty/reject_qty` 快照并保持现有处置矩阵；若做完整 AQL，需新增缺陷计数与抽样判定聚合，建议另立规格并评估对 `quality_decision` 的影响。[cite:5][cite:8]
4. **动态切换/跳批放 P3**：SAP Dynamic Modification Rule/Quality Level 与 Dynamics Flexible Sampling Plan 说明头部能力需要「供应商+物料/检验计划」维度的历史批次台账、质量水平状态机、转移得分/暂停/恢复审批。这超出单张检验单范围，无法靠 §11.3 的字段扩展收敛；建议在 P3 立项，并显式声明 P2-B 不含.skip-lot/加严放宽。[cite:2][cite:3][cite:9][cite:11]
5. **抽样层级**：头部产品把抽样挂在检验计划/检验特性（SAP）或检验水平/质量关联（Oracle/Dynamics）。我们计划在 `inspection_plan_line` 增行级抽样字段并允许控制参数默认，方向合理；建议补充「计划头默认 + 行覆盖 + 组织参数默认」三级优先级（与 SAP 特性引用抽样程序 + 工厂/组织默认类似），并在 `resolve_plan` 中显式记录命中的抽样来源以便审计。
6. **检验水平/标准维度**：Oracle 允许按计划类型限制抽样（Receiving/WIP 可抽样，其他 100%），我们 P2-A 建议加同类型约束：按检验来源类型（receipt/process/final 等）配置允许的抽样方法，避免成品全检/法规强制 100% 场景被误配为抽样。[cite:5]

## ⑤ 对 §11 的 5 条回写建议（供下一轮修订规格）

| # | 对应章节 | 建议修订 | 理由（对标） |
|---|---|---|---|
| 1 | §11.1 T-Q7a | 增补「条件合格留痕（conditions/next_review_at 快照）+ 例外放行权限/审计」；补「免检/豁免（QE）与资质门禁分离」说明；前置补齐供应商主数据 `category/site` | SAP Quality Info Record/QE、Oracle Supplier Qualification、ETQ/Veeva 评审留痕 |
| 2 | §11.2 T-Q7b | 区分「被检设备对象」与「检验用测量设备」；校准门禁校验后者；增加 `calibration_spec`（周期/依据/有效期规则）层或设备扩展字段；补溯源标准/执行人字段；P3 增到期预警/失准影响评估 | SAP PM 校准、Oracle OPM 校准规格/频次、MasterControl/Siemens gage、FDA 820.72 |
| 3 | §11.3 P2-A | 明确 fixed/percentage 任一失败样本即整批拒收；`sample_size/sample_qty_per_unit/sample_quantity` 三者语义；按检验来源类型限定可抽样范围；计划头/行/参数三级优先级 | Oracle Inspection Levels 判定语义与 sample qty per test、Dynamics Item sampling |
| 4 | §11.3 P2-B | 更名「AQL 标准表 + 单次正常」；标准表按标准版本/检验水平/AQL/批量区间建模（不硬编码）；缺陷数模型决策单列；明确不含转移规则/跳批 | ISO 2859-1:2026、Dynamics Acceptance Sampling Charts、SAP Dynamic Modification |
| 5 | §11.5 P3 候选 | 新增 P3 项：AQL 动态切换（正常/加严/放宽/暂停 + 转移得分 + 跳批 + 质量水平台账）；校准到期提醒/失准影响评估；供应商豁免数量/冻结释放日期 | SAP Quality Level/Dynamic Modification/Info Record 冻结与 QE、Dynamics Flexible Sampling Plan、MasterControl CMMS |

## ⑥ 来源（Sources）

- [cite:1] [SAP QM Sampling Procedure | SAP Consulting Knowledge](https://sap.gugulii.com/docs/s4-qm/qm-a03-01/)
- [cite:2] [SAP QM Dynamic Modification Rule | SAP Consulting Knowledge](https://sap.gugulii.com/docs/s4-qm/qm-a03-02/)
- [cite:3] [SAP QM explained: inspection lots, usage decision, dynamic modification, quality level | SAP NFe](https://www.sapnfe.com/sap-qm)
- [cite:4] [SAP PRESS Quality Management with SAP S/4HANA — Contents](https://www.sap-press.com/quality-management-with-sap-s4hana_4924/toc/3425)
- [cite:5] [Oracle Fusion Cloud Quality Management 25C — Inspection Levels](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25c/fauqm/inspection-levels.html)
- [cite:6] [Microsoft Learn — Describe Quality Management Capabilities (Dynamics 365 SCM)](https://learn.microsoft.com/en-us/training/modules/describe-inventory-management-supply-chain-management/8-describe-quality-management)
- [cite:7] [Microsoft Learn — Quality associations (Dynamics 365 SCM)](https://learn.microsoft.com/en-au/dynamics365/supply-chain/inventory/quality-associations)
- [cite:8] [Microsoft Learn — Acceptance sampling (Dynamics 365 SCM)](https://learn.microsoft.com/en-gb/dynamics365/supply-chain/inventory/quality-acceptance-sampling)
- [cite:9] [Microsoft Learn — Flexible sampling plans (Dynamics 365 SCM)](https://learn.microsoft.com/en-us/dynamics365/supply-chain/inventory/quality-flexible-sampling-plans)
- [cite:10] [ISO 2859-1:2026 — Sampling procedures for inspection by attributes (Scope)](https://www.iso.org/obp/ui/es/#!iso:std:85464:en)
- [cite:11] [ISO 2859-1 switching rules: normal, tightened, reduced | qmbench](https://qmbench.com/guides/iso-2859-1-switching-rules/)
- [cite:12] [SAP QM Quick Guide — Quality Info Record / source inspection (TutorialsPoint)](https://www.tutorialspoint.com/sap_qm/sap_qm_quick_guide.htm)
- [cite:13] [SAP QM Quality Info Record notes (LobeHub SAP QM skill)](https://lobehub.com/skills/boxlogodev-sapstack-sap-qm)
- [cite:14] [Oracle Procurement Cloud R11 — Supplier Qualification](https://www.oracle.com/webfolder/technetwork/tutorials/tutorial/cloud/r11/rcd/r11_procurement_rcd.htm)
- [cite:15] [Octave Reliance — Supply Chain Quality Management](https://www.octave.com/products/asset-performance-management/reliance/supply-chain-quality-management)
- [cite:16] [Managing Calibrations in SAP | Reliabilityweb](https://reliabilityweb.com/articles/entry/managing_calibrations_in_sap)
- [cite:17] [Oracle Process Manufacturing Quality Management — Calibration Frequency / Calibration Specification](http://docs.oracle.com/cd/E26401_01/doc.122/e49067/T322808T322814.htm)
- [cite:18] [MasterControl — Intelligent QMS + MES + CMMS / Asset Excellence](https://www.mastercontrol.com/)
- [cite:19] [Siemens — IBS QMS gage management](https://www.sw.siemens.com/en-US/technology/ibs-qms/)
- [cite:20] [Siemens — Opcenter X Quality (supplier assessment, incoming inspection)](https://www.plm.automation.siemens.com/global/en/industries/consumer-products-retail/closed-loop-quality.html)
- [cite:21] [SAP S/4HANA PM Calibration Maintenance — End User Manual (SAP docs info)](https://www.sapdocs.info/sap/plant-maintenance/)
- [cite:22] [Oracle EBS 12.2 What's New — Define and Manage Acceptance Quality Limit (AQL) Sampling Plans](http://docs.oracle.com/en/applications/e-business-suite/readiness/manufacturing/12.2/whats-new/ebs-mfg-wn-f49969.htm)
- [cite:23] [Veeva QMS Product Brief (supplier quality management, QMS)](https://www.veeva.com/resources/veeva-vault-qms-product-brief/)
- [cite:24] [21 CFR Part 820 — Quality System Regulation (calibration standards/records)](https://www.govinfo.gov/content/pkg/CFR-1999-title21-vol8/html/CFR-1999-title21-vol8-part820.htm)
