# 任务清单：身份语义归一 + 唯一索引（步骤 ①）

> 依据：`spec.md`（同目录）。完成一项即在 `[ ]` 打 `[x]`，并按「验证」列取证。

## T0 前置

- [x] T0.1 确认工作位置：主工作树存在他人未提交改动 ⇒ **只改不提交**（L2/R4），未新建 worktree
  - 验证：开工前后 `git status --short` 对比，仅本任务文件变化
- [x] T0.2 记录当前他人未提交文件清单，实施期间不触碰
  - 验证：`git status --short` 输出与开工前一致（除本任务新增/修改文件）

## T1 模型与解析

- [x] T1.1 `meta/core/models.py`：新增 `MetaAlternativeKey`（id / fields / unique / lookup / primary），`MetaObject` 增 `alternative_keys`
- [x] T1.2 `meta/core/yaml_loader.py`：`parse_alternative_keys` + `parse_meta_object` 接线 + `_KNOWN_OBJECT_KEYS` 加 `"alternative_keys"`
  - 验证：`test_yaml_loader.py` 53 passed（含全 schema 未知顶层键检查）

## T2 单一解析器

- [x] T2.1 新建 `meta/core/business_key_resolver.py`：`BusinessKeyGroup`、`resolve_business_keys`、`resolve_unique_keys`、`resolve_index_keys`、`resolve_primary_key`、`unique_index_name`
- [x] T2.2 手工核对 `version` / `enum_value` / `user` / `items` 四类对象的解析结果符合 spec §3.3
  - 验证：version=(product_id,name)、enum_value=(enum_type_id,code)、user=(username)、sales_order=(order_no)；`item` 对象 id 为 `item`（`items.yaml:16`）

## T3 运行期裁决

- [x] T3.1 `metadata_driven_validator._check_business_key_composite` 改为按组校验；缺分量跳过；保留 `version_id` 与关键词兜底块
- [x] T3.2 `message_registry.py` 增 `validation.object.alternative_key_duplicate`（zh/en）
- [x] T3.3 `action_executor._validate_business_key_uniqueness` 改为委托解析器（消除第二套实现）
  - 验证：`test_metadata_driven_validator.py` 50 passed；新用例断言 `alternative_key_duplicate` 与组合 WHERE

## T4 索引生成

- [x] T4.1 `schema_generator.generate_create_index`：追加 `resolve_index_keys` 唯一索引；抑制规则引擎的相等/真子集唯一索引与 YAML 已声明等价索引；租户前导列沿用现值逻辑
  - 验证：`test_schema_generator.py` 11 passed；新用例断言 `uidx_versions_product_id_name` 存在且无 `(name)` 窄唯一索引

## T5 迁移

- [x] T5.1 新建 `meta/migrations/v318__business_key_unique_indexes.py`（migrate + verify + 重复预检 + 幂等 + 头部回滚说明）
- [x] T5.2 临时库验证三条路径：含重复 ⇒ `False` 且列出命中组；干净库 ⇒ `True`；重复执行 ⇒ `True` 且 `verify` 为 `True`
  - 验证：`test_business_key_resolver.py::TestMigrationV318` 3 项通过（临时库，不残留）

## T6 Lint 与测试

- [x] T6.1 `meta/tools/lint_metamodel.py` 增 `--keys` 并纳入 `--all`
  - 验证：`python meta/tools/lint_metamodel.py --keys` → 250 schema(s), 0 violation(s)，退出码 0
- [x] T6.2 新建 `meta/tests/test_business_key_resolver.py`：覆盖解析优先级、支配消解、校验器按组合键裁决（version 场景）、迁移预检与幂等、生成器索引抑制、lint 违规
  - 验证：17 passed
- [x] T6.3 回归：`test_metadata_driven_validator.py`（50 passed）、`test_key_template_api.py`（40 passed）、
      `test_import_export_api.py` 受影响子集（`TestImportConsistencyValidation` / `TestImportExportServiceUpsert` /
      `TestBusinessKeyContext` 全通过）
  - 说明：整文件 152 项跑到 89 passed / 0 failed 时卡在 `test_01_export_then_import_update_domain`，
    主线程堆栈停在 `import_export_service.py:7468` 的 `openpyxl` 逐行读取（约 7000 行级联导出文件），
    与本次身份键改动无调用关系，判定为存量性能问题，另行登记

## T7 收尾

- [x] T7.1 汇总「已做 / 未做（快照重生成、A 组声明、lookup API）/ 发现的存量数据问题」交用户确认
- [x] T7.2 未 commit、未执行迁移到真实库
