# Tasks: 统一交付 T3 — 生命周期派生与迁移校验

> 上游 spec: `docs/specs/spec-delivery-t3-lifecycle-2026-11-19/spec.md`
> 状态规则: 每个任务完成即验证，不批量收尾。

---

## T3.1 元模型承载里程碑与迁移表

- 文件: `meta/core/models.py`
- 改动:
  - 新增 `MetaMilestone` / `MetaTransition` dataclass；
  - `MetaObject` 增加 `milestones` / `transitions` 字段。
- 验证: `python d:\filework\test.py --single meta/tests/test_yaml_loader.py`

## T3.2 加载器解析两段声明

- 文件: `meta/core/yaml_loader.py`
- 改动:
  - import 补 `MetaMilestone` / `MetaTransition`；
  - `parse_meta_object` 在状态策略之后解析 `milestones:` / `transitions:`。
- 验证: 同上；并确认 `find_unknown_keys` 无误报（T2 已加入白名单）。

## T3.3 生命周期模块

- 文件: `meta/core/delivery/__init__.py`（新建）、`meta/core/delivery/lifecycle.py`（新建）
- 改动:
  - `DeliveryTypeConfig` + `from_row`（flow 归一 / advance_rule 校验）；
  - `milestone_order` / `derive_status` / `milestone_reached` / `assert_transition` / `applicable_milestones` / `is_terminal`；
  - 错误码常量与 `DeliveryStateError`。
- 验证: 模块导入无副作用；`python -c` 不做，改由 T3.4 覆盖。

## T3.4 单测

- 文件: `meta/tests/test_delivery_lifecycle.py`（新建）
- 覆盖: 派生（最小链 / 跳跃 / 终态优先）、开关关闭、ASN/POD 开关、internal 双侧过账、advance_rule 三档、迁移合法/非法/flow 外/终态迁出、配置非法、适用里程碑。
- 验证: `python d:\filework\test.py --single meta/tests/test_delivery_lifecycle.py`

## T3.5 回归与提交

- 验证:
  - `python d:\filework\test.py --single meta/tests/test_yaml_loader.py`
  - `python d:\filework\test.py --single meta/tests/test_schema_single_source.py`
  - `python d:\filework\test.py --single meta/tests/test_shipment_service.py`
  - `python d:\filework\test.py --single meta/tests/test_receipt_service.py`
  - `python -m meta.tools.sync_schema --check --against db`
- 提交: 仅 add 本任务 5 个文件 + spec 目录，message 前缀 `[pm-authorized] feat(delivery): T3 生命周期派生与迁移校验`。

---

## 完成后（不在本任务）

- T4 三服务改调用；
- T5 配置 lint L1–L7；
- T10 `applicable_milestones` / `available_actions` 接口。
