# 任务清单：MDM-P1 整单合并（FR-7）

> 依据：`spec-master-data-governance-2026-11-22.md` §4.7 / §14
> 状态：**已完成（2026-11-22）**（方案 A 已批准；迁移 v351 已落地）
> 测试唯一入口：`python d:\filework\test.py --file <path>`（禁 pytest）

## 前置决策（未批准前不执行 01 之后的任务）

- [x] **D0 用户批准方案 A**：提前落地 W3 表 `collab_identity_alias`，迁移号 v351（紧随 v345，跳过 roadmap 预留给 W2/W3/W5 的 v346–v350）。

## 实现任务

- [x] **T01 别名表 schema**
  - 文件：`meta/schemas/collab_identity_alias.yaml`
  - 内容：`tenancy: tenant`、`generic_api_mode: disabled`、`semantics.category: auxiliary`；列 `alias_type / scope / alias_value / alias_normalized / uid / object_type / status / created_at`；唯一索引 `(alias_type, scope, alias_normalized)`、索引 `(uid)`、`(uid, alias_type, status)`
  - DoD：`sync_schema --check` 无漂移；不生成 `uid` 列

- [x] **T02 迁移 v351**
  - 文件：`meta/migrations/v351__collab_identity_alias.py`
  - 内容：`CREATE TABLE/INDEX IF NOT EXISTS`，`migrate/verify/upgrade` 形态对齐 `v345__inbound_hold.py`
  - DoD：`verify()` 连跑两次均 OK

- [x] **T03 别名服务**
  - 文件：`meta/core/collab_identity.py`
  - 函数：`ALIAS_TYPES` 闭集、`normalize`、`write_uid_alias`（冲突 `IdentityAliasConflict`，不覆盖）、`resolve_uid_alias`（只解析一层）、`retire_uid_alias`
  - DoD：A→B→C 链式解析返回无效；重复写入不覆盖

- [x] **T04 合并服务**
  - 文件：`meta/core/master_data_merge.py`
  - 函数：`MergeError`、`validate_merge`、`preview_merge`（零写入）、`execute_merge`（源 `status='retired'` + 写别名 + 审计，返回 `{'new_status': 'retired'}`）、`execute_unmerge`（恢复源状态 + 别名 `retired`）
  - DoD：历史单据行零修改；主记录业务字段不变

- [x] **T05 审批 Action**
  - 文件：`meta/services/master_data_merge_actions.py`
  - 内容：`approve/reject` handler，从 `task.inputs` 读计划；返回含 `data.new_status` 的生效回执
  - DoD：无计划/非法计划 → 不出回执、任务不归位

- [x] **T06 Action 注册**
  - 文件：`meta/services/bo_action_registrations.py`
  - 内容：注册 `master_data.merge.approve` / `master_data.merge.reject`
  - DoD：`bo_action_registry` 启动校验通过

- [x] **T07 API 端点**
  - 文件：`meta/api/master_data_api.py`
  - 端点：`POST /merge/preview`（`crud_read`）、`POST /merge/request`（`crud_update`，建 `tasks(type='approval')`）、`POST /merge/unmerge`（管理员 + 审计）
  - DoD：`request` 不直接改业务表；`preview` 零写入

- [x] **T08 测试**
  - 文件：`meta/tests/test_master_data_merge.py`
  - 覆盖：AC-MDM-13（retired + 别名反查 + 历史不断链）、审批拒绝零写入、unmerge 恢复、自身/跨对象/重复合并拒绝、一层解析
  - DoD：`python d:\filework\test.py --file meta\tests\test_master_data_merge.py` 全绿

- [x] **T09 回归**
  - 命令：
    ```
    python d:\filework\test.py --file meta\tests\test_master_data.py
    python d:\filework\test.py --file meta\tests\test_duplicate_check_api.py
    ```
  - DoD：均全绿；`--failed` 复跑无新增失败

## 完成定义

AC-MDM-13 全链路可观测；合并/拆分/拒绝均审计留痕；不新增第二套身份承载；不修改历史单据。
