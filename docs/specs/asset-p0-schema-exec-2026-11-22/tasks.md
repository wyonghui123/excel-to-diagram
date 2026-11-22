# 资产域 P0-1 / P0-2 Schema 落地 Tasks

> 依赖 spec：`./spec.md`（决策完整版）
> 约束：只改 `meta/schemas/*.yaml`；不提交 git；测试统一 `python d:\filework\test.py`。

## [x] T1 location 增两字段

- 文件：`meta/schemas/location.yaml`
- 操作：在 `location_type` 字段后插入 `object_level`（integer, nullable, 1–8）、`serials_allowed`（boolean, required, default false）。
- 完成判据：`audit_declaration.py` 无新增 ERROR；两字段可被解析。✅

## [x] T2 新增 equipment.yaml

- 文件：`meta/schemas/equipment.yaml`（新建）
- 操作：23 个字段、枚举、关联 `value_help`、`deletion_policy`、`org_scope`、6 条索引、`seeds.numbering: EQUIPMENT_NO`。✅

## [x] T3 新增 equipment_installation.yaml

- 文件：`meta/schemas/equipment_installation.yaml`（新建）
- 操作：字段、`source_type` 枚举、索引；部分唯一以注释 + 服务层守卫落。✅

## [x] T4 新增 equipment_bom_line.yaml

- 文件：`meta/schemas/equipment_bom_line.yaml`（新建）
- 操作：字段、`qty` decimal(18,4)、`source`/`status` 枚举、3 条索引、I9 注释。✅

## [x] T5 验证与取证

- `python scripts/audit_declaration.py` → exit 0，`declaration_issues: []`，`parse_errors: []`。✅
- `python d:\filework\test.py --file meta/tests/test_seed_audit.py` → 7 passed。✅
- `python d:\filework\test.py --file meta/tests/test_yaml_loader.py` → 53 passed（含全量 schema 未知键检查）。✅
- `python d:\filework\test.py --failed` → 无可重跑失败用例。✅
- `git status --short` → 改动面仅 4 个 YAML + 1 个 docs 目录。✅

## [x] T6 汇报

- 输出：改动文件清单、验证结果、延期项（case_type 种子 / FAULT_* 枚举 / MAINT_PLAN_NO / key_template 自动化）。✅

## [x] T7 P0-1 平台枚举扩展

- `meta/schemas/case_type.yaml`：`domain` 增 `maintenance`。✅
- `meta/schemas/case_link.yaml`：`relation` 增 `work_order`。✅
- 验证：`audit_declaration.py` 零问题；`test_yaml_loader.py` 53 passed。✅

## [x] T8 三对象 ui_view_config 三态

- `equipment` / `equipment_installation` / `equipment_bom_line` 各补 list / form / detail。✅
- 验证：全量 schema 未知键检查通过。✅

## [x] T9 新增 measuring_point.yaml（P0-3）

- 多态归属 + 编码唯一；MEASUREMENT/COUNTER；量程/回卷/精度；投影字段；`uk_mp_code`。✅
- 验证：audit 零问题；yaml_loader 53 passed。✅

## [x] T10 新增 measurement_record.yaml（P0-3）

- 八类主体；测点/特性至少一个非空；计数器逻辑值与冲销；`uk_mr_obs` 六列唯一。✅
- 验证：audit 零问题；yaml_loader 53 passed。✅

## [x] T11 新增 work_plan.yaml（P0-4，泛化 maintenance_plan）

- 七类 `plan_type`；调度参数（提前期/Call Horizon/预测窗口/错过补偿/自动释放）；`WORK_PLAN_NO` 序列。✅

## [x] T12 新增 work_plan_target.yaml

- 多态覆盖 + `include_children`；`uk_wpt_plan_target`。✅

## [x] T13 新增 work_plan_line.yaml

- `content_type` 三态（任务清单/检验计划/手工）；FIXED/FLOATING；CALENDAR/METER/MIXED；行级周期与执行投影。✅
- 验证：audit 零问题；yaml_loader 53 passed。✅
