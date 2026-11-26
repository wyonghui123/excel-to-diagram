# 包装规格（pack_spec）头部产品研究

> 目的：为 B5 `pack_spec` / `pack_spec_line`（主数据册 P2）的字段与边界做厂商对齐。
> 范围：Microsoft D365（最完整）、Manhattan、Infor、SAP EWM。
> 状态：研究结论（仅文档）。

---

## 1. D365 Containerization（最完整参考）

D365 把「自动装箱」拆成**四件套**（[官方文档](https://learn.microsoft.com/en-au/dynamics365/supply-chain/warehousing/wave-containerization)）：

| 组件 | 职责 | 关键字段 |
|---|---|---|
| **Container type**（容器类型） | 物理容器规格 | 两套测量：Maximums（容量 L/W/H/V + 最大净重，装箱判断用）+ 外尺寸（嵌套/装载占位用）+ 皮重 + UOM + 属性 |
| **Container group**（容器组） | 相似容器分组 + 选箱顺序 | 打包顺序（大→小）+ 每容器填充率（utilization %） |
| **Container build template**（构建模板） | 选哪些分配行 + 怎么装 | filter query + 容器组 + packing strategy + mixing constraints |
| **Packing strategy**（打包策略） | 装箱算法 | Pack into all open containers / current container / Optimized 3D |

**嵌套装箱（Nested container）**：container type 可嵌套（Base query type = Container，内箱装外箱），wave 方法需 repeatable。

**混装约束（Mixing constraints）**：防止无关分配行共用容器——按字段值分组（如 `customer account` 字段，值变化即开新箱）。

---

## 2. 其他厂商

| 厂商 | 机制 | 要点 |
|---|---|---|
| Manhattan | Cartonization | 基于 item 尺寸/重量/规则自动选箱（案例：carton 用量 -10%） |
| Infor WMS | Cartonization configuration | carton 按尺寸排序（大→小） |
| SAP EWM | Packaging specification | 包装层级 + auxiliary packaging product（未取到官网原文，按已知口径） |

**共同点**：① 容器规格（container type）与装箱规则（pack spec）分离；② 装箱规则 = 「层级 × 数量 × 容器」；③ 混装约束是独立维度；④ 3D 装箱是高级可选能力（D365 也标 production-ready preview）。

---

## 3. 对我们 `pack_spec` 的启示（映射现有对象）

| 头部产品 | 我们现状 | 结论 |
|---|---|---|
| Container type | `container_type` **已建**（主数据 P1：尺寸/承重/容积/自重/堆叠） | **复用，不重建** |
| Container group | 无 | P2 可简化为 `pack_spec_line` 内联 `container_type_id` + `level` 序列，**暂不单建 container_group** |
| Build template（选单） | 无 | `pack_spec.item_id`（适用物料）+ `status`；选单过滤 P3 再考虑 `selection_rule_json` |
| Nested container | `pack_spec_line.level`（层级）+ `parent_level` | 用层级表达嵌套 |
| Mixing constraints | 无 | **补 `mixing_constraint`**（原 B5 未覆盖） |
| Packing strategy | 无 | P2 只做确定性装箱；`optimized_3d` 归 P3 |

---

## 4. 关键边界（单一事实，供 spec 审视）

- **`pack_spec_line` 是「包装层级」唯一权威**；`uom_conversion` 只做「交易单位换算」，二者都表达"几件一箱"但语义不同（物理装箱 vs 账务换算），**不得互相推导**（SOT-E26）。
- **`container_type` 是「容器物理规格」唯一权威**；`pack_spec` 只引用，不复制尺寸/承重。
- **`handling_unit` 是「实物容器」唯一权威**（运行时实例）；`pack_spec` 是规格模板（配置），`wms_pack` 按 spec 装箱产出 HU。

---

## 来源

- D365 Containerization — https://learn.microsoft.com/en-au/dynamics365/supply-chain/warehousing/wave-containerization
- D365 Container packing strategy — https://learn.microsoft.com/fr-fr/dynamics365/supply-chain/warehousing/container-packing-strategy-overview
- D365 Packing dimension & containerization — https://learn.microsoft.com/en-us/training/modules/describe-warehouse-management-dynamics-365/12-describe-packing-dimension-containerization
- Manhattan Simon & Schuster cartonization — https://www.manh.com/customer-stories/simon-and-schuster
- Infor WMS Cartonization configuration — https://docs.infor.com/wms/2022.x/en-us/useradminlib_op/sceconfigug/vrf1612894175905.html
