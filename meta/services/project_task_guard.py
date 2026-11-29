# -*- coding: utf-8 -*-
"""G15 ETO 执行守卫 —— 项目任务归属 / 可执行 / 引用判定的共享实现。

依据:
  docs/specs/spec-project-g15-eto-solution-2026-11-04.md §4.2 / §4.4 / §5

口径:
  · G1 `project_task_id` 非空 ⇒ `project_id` 非空。
  · G2 任务必须属于同一 `project_id`。
  · G3 任务 `status ∈ {planned, in_progress}` 且 `task_type = activity`。
    `strict=False` 用于库存/收货侧（历史段数据允许旧状态值，只拒绝终态）。
  · G4 `projects.design_mode = engineered` 且项目 activity 任务数 > 1 ⇒ 任务必填。
  · G9 任务被工单 / 库存事务 / 收货行引用 ⇒ 禁止删除或置 cancelled（409）。
  · 表 / 列缺失时 fail-open（与 v179 之前的旧库保持兼容），不阻断旧链路。

本模块不抛服务自有异常，由调用方（work_order_service / receipt_service /
拦截器）转换成各自的错误类型。
"""

from dataclasses import dataclass, field
from typing import Any, Dict, Optional

EXECUTABLE_STATUSES = ('planned', 'in_progress')
TERMINAL_STATUSES = ('draft', 'done', 'cancelled')
TASK_TYPE_ACTIVITY = 'activity'
DESIGN_MODE_ENGINEERED = 'engineered'
#: G5：工单锁定归属的状态（唯一真源，服务层 STATUS_RELEASED 由它派生）
LOCKED_STATUSES = ('released',)

RULE_PROJECT_REQUIRED = 'PROJECT_TASK_PROJECT_REQUIRED'
RULE_PROJECT_MISMATCH = 'PROJECT_TASK_PROJECT_MISMATCH'
RULE_NOT_EXECUTABLE = 'PROJECT_TASK_NOT_EXECUTABLE'
RULE_TASK_REQUIRED = 'PROJECT_TASK_REQUIRED'
RULE_TASK_LOCKED = 'PROJECT_TASK_LOCKED'
RULE_TASK_REFERENCED = 'PROJECT_TASK_REFERENCED'
#: S1：工单项目与需求来源反查项目不一致（原 MD_G22，由声明式与服务路径共用）
RULE_SOURCE_MISMATCH = 'ST_PROJECT_MISMATCH'


def _table_name(entity: str, fallback: str) -> str:
    """表名走元模型 SSOT；未声明时回退字面量。"""
    from meta.core.metadata_resolver import MetadataResolver
    return MetadataResolver.get_table_name(entity) or fallback


def task_table() -> str:
    return _table_name('project_task', 'project_tasks')


def project_table() -> str:
    return _table_name('project', 'projects')


#: G9 引用来源（实体名, 兜底表名, 列名, 人读标签）
REFERENCE_SOURCES = (
    ('work_order', 'work_orders', 'project_task_id', '工单'),
    ('inventory_transaction', 'inventory_transactions', 'project_task_id', '库存事务'),
    ('receipt_line', 'receipt_lines', 'project_task_id', '收货行'),
)


class ProjectTaskGuardError(ValueError):
    """守卫拒绝；`status_code` 供调用方映射（G9 为 409，其余 400）。"""

    def __init__(self, message: str, field_name: str = '', rule: str = '',
                 status_code: int = 400, details: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.field_name = field_name
        self.rule = rule
        self.status_code = status_code
        self.details = details or {}


def to_int(value: Any) -> int:
    if value is None or value == '':
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def table_exists(ds, name: str) -> bool:
    try:
        return bool(ds.query(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
            [name]))
    except Exception:  # noqa: BLE001 - 旧库/测试替身缺表时 fail-open
        return False


def table_columns(ds, name: str) -> set:
    if not table_exists(ds, name):
        return set()
    try:
        return {row.get('name') for row in ds.query(
            'PRAGMA table_info(%s)' % name)}
    except Exception:  # noqa: BLE001
        return set()


def load_task(ds, task_id: Any) -> Optional[Dict[str, Any]]:
    """读取任务；表/列缺失或任务不存在时返回 None。"""
    tid = to_int(task_id)
    if not tid or not table_exists(ds, task_table()):
        return None
    rows = ds.query(
        'SELECT id, project_id, task_type, status FROM %s WHERE id = ?'
        % task_table(), [tid])
    return rows[0] if rows else None


def assert_task_scope(ds, project_id: Any, task_id: Any,
                      is_missing_empty: bool = False):
    """G1 + G2：任务必带项目，且任务属于该项目；返回任务行（可为 None）。

    `is_missing_empty=True` 时，任务行不存在按「无法判定」放行（旧库/外部数据），
    仅做 G1；work_order 侧保持严格（任务不存在直接拒绝）。
    """
    pid = to_int(project_id)
    tid = to_int(task_id)
    if not tid:
        return None
    if not pid:
        raise ProjectTaskGuardError(
            '填写项目任务时必须同时填写项目',
            field_name='project_id', rule=RULE_PROJECT_REQUIRED,
            details={'project_task_id': tid})
    task = load_task(ds, tid)
    if task is None:
        if is_missing_empty:
            return None
        raise ProjectTaskGuardError(
            '项目任务不存在: %s' % tid,
            field_name='project_task_id', rule=RULE_PROJECT_MISMATCH,
            details={'project_task_id': tid, 'project_id': pid})
    if to_int(task.get('project_id')) != pid:
        raise ProjectTaskGuardError(
            '项目任务 %s 不属于项目 %s' % (tid, pid),
            field_name='project_task_id', rule=RULE_PROJECT_MISMATCH,
            details={'project_task_id': tid, 'project_id': pid})
    return task


def assert_task_executable(ds, project_id: Any, task_id: Any,
                           strict: bool = True):
    """G3：任务须为 activity 且处于可执行状态；返回任务行。"""
    task = assert_task_scope(ds, project_id, task_id)
    if task is None:
        return None
    task_type = str(task.get('task_type') or '').strip().lower()
    if task_type and task_type != TASK_TYPE_ACTIVITY:
        raise ProjectTaskGuardError(
            '只有活动（activity）任务可以执行，当前为 %s' % task_type,
            field_name='project_task_id', rule=RULE_NOT_EXECUTABLE,
            details={'project_task_id': to_int(task_id),
                     'task_type': task.get('task_type')})
    status = str(task.get('status') or '').strip().lower()
    if strict:
        if status not in EXECUTABLE_STATUSES:
            raise ProjectTaskGuardError(
                '任务状态 %s 不可执行（仅 planned / in_progress）' % (status or '空'),
                field_name='project_task_id', rule=RULE_NOT_EXECUTABLE,
                details={'project_task_id': to_int(task_id),
                         'status': task.get('status')})
    elif status in TERMINAL_STATUSES:
        raise ProjectTaskGuardError(
            '任务已进入终态 %s，不可再执行' % status,
            field_name='project_task_id', rule=RULE_NOT_EXECUTABLE,
            details={'project_task_id': to_int(task_id),
                     'status': task.get('status')})
    return task


def assert_engineered_task_required(ds, project_id: Any, task_id: Any) -> None:
    """G4：engineered 且项目 activity 任务数 > 1 ⇒ 工单必须挂任务。"""
    pid = to_int(project_id)
    if not pid or to_int(task_id):
        return
    if not table_exists(ds, project_table()) \
            or 'design_mode' not in table_columns(ds, project_table()):
        return
    rows = ds.query(
        'SELECT design_mode FROM %s WHERE id = ?' % project_table(), [pid])
    if not rows:
        return
    mode = str(rows[0].get('design_mode') or '').strip().lower()
    if mode != DESIGN_MODE_ENGINEERED:
        return
    if not table_exists(ds, task_table()):
        return
    count = 0
    columns = table_columns(ds, task_table())
    if 'task_type' in columns:
        found = ds.query(
            'SELECT COUNT(*) AS total FROM %s WHERE project_id = ? '
            'AND task_type = ?' % task_table(),
            [pid, TASK_TYPE_ACTIVITY])
        count = to_int(found[0].get('total')) if found else 0
    else:
        found = ds.query(
            'SELECT COUNT(*) AS total FROM %s WHERE project_id = ?'
            % task_table(), [pid])
        count = to_int(found[0].get('total')) if found else 0
    if count > 1:
        raise ProjectTaskGuardError(
            '工程定制（engineered）项目有 %s 个活动任务，工单必须指定项目任务'
            % count,
            field_name='project_task_id', rule=RULE_TASK_REQUIRED,
            details={'project_id': pid, 'activity_task_count': count})


def reference_counts(ds, task_id: Any) -> Dict[str, int]:
    """G9：统计任务被各来源引用的行数（缺表/缺列视为 0）。"""
    tid = to_int(task_id)
    counts: Dict[str, int] = {}
    if not tid:
        return counts
    for entity, fallback, column, label in REFERENCE_SOURCES:
        table = _table_name(entity, fallback)
        if not table_exists(ds, table) or column not in table_columns(ds, table):
            continue
        rows = ds.query(
            'SELECT COUNT(*) AS total FROM %s WHERE %s = ?' % (table, column),
            [tid])
        counts[label] = to_int(rows[0].get('total')) if rows else 0
    return counts


def assert_task_not_referenced(ds, task_id: Any) -> None:
    """G9：任务被引用时禁止删除 / 置 cancelled。"""
    counts = {label: value for label, value in reference_counts(ds, task_id).items()
              if value > 0}
    if not counts:
        return
    detail = '、'.join('%s %s 条' % (label, value)
                      for label, value in sorted(counts.items()))
    raise ProjectTaskGuardError(
        '项目任务已被引用（%s），请先解绑后再删除或取消' % detail,
        field_name='id', rule=RULE_TASK_REFERENCED, status_code=409,
        details={'project_task_id': to_int(task_id), 'references': counts})


# ---------------------------------------------------------------------------
# 归属派生 / 校验（声明式守卫与服务路径共用的唯一实现）
# 依据: docs/specs/plan-asset-rule-model-hardening-2026-11-28.md §13.8.8-§13.8.10
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Assignment:
    """归属归一化结果；0 / None 表示未填。"""

    project_id: int = 0
    project_task_id: int = 0
    order_line_id: Any = None
    derived_from: str = 'manual'  # manual | demand:<type>:<id> | schedule:<id>


@dataclass(frozen=True)
class CheckResult:
    """首个失败的判定结果；ok=True 时其余字段为空。"""

    ok: bool = True
    rule: str = ''
    field_name: str = ''
    message: str = ''
    details: Dict[str, Any] = field(default_factory=dict)


def _pick(payload: Dict[str, Any], old: Dict[str, Any],
          source: Dict[str, Any], key: str):
    """按 payload > old > source 取首个非空值；返回 (值, 是否来自 source)。"""
    for container in (payload, old, source):
        value = container.get(key)
        if not _blank(value):
            return value, container is source
    return None, False


def resolve_assignment(ds, payload: Optional[Dict[str, Any]],
                       source: Optional[Dict[str, Any]] = None,
                       old: Optional[Dict[str, Any]] = None,
                       params: Optional[Dict[str, Any]] = None) -> Assignment:
    """派生归属：payload 显式值 > old > source > 空。只读、幂等、不抛错。

    `ds` 当前不参与计算，仅为后续来源解析预留签名。
    """
    payload = dict(payload or {})
    old = dict(old or {})
    source = dict(source or {})

    project_value, project_from_source = _pick(payload, old, source, 'project_id')
    task_value, task_from_source = _pick(payload, old, source, 'project_task_id')
    line_value, line_from_source = _pick(payload, old, source, 'order_line_id')

    derived_from = 'manual'
    if project_from_source or task_from_source or line_from_source:
        demand_type = source.get('demand_type')
        demand_id = source.get('demand_id')
        schedule_id = source.get('schedule_id')
        if demand_type and demand_id:
            derived_from = 'demand:%s:%s' % (demand_type, demand_id)
        elif schedule_id:
            derived_from = 'schedule:%s' % schedule_id
        else:
            derived_from = 'demand'
    return Assignment(
        project_id=to_int(project_value),
        project_task_id=to_int(task_value),
        order_line_id=line_value,
        derived_from=derived_from)


def check_assignment(ds, assignment: Assignment,
                     old: Optional[Dict[str, Any]] = None,
                     params: Optional[Dict[str, Any]] = None,
                     source: Optional[Dict[str, Any]] = None) -> CheckResult:
    """G5 → S1 → G1 → G2 → G3 → G4，返回首个失败；只读、不写库。"""
    params = params or {}
    project_field = str(params.get('project_field') or 'project_id')
    task_field = str(params.get('task_field') or 'project_task_id')
    project_id = to_int(assignment.project_id)
    task_id = to_int(assignment.project_task_id)
    old = dict(old or {})

    status = str(old.get('status') or '').strip().lower()
    if old and status in LOCKED_STATUSES:
        changed = (project_id != to_int(old.get('project_id'))
                   or task_id != to_int(old.get('project_task_id')))
        if changed:
            return CheckResult(
                False, RULE_TASK_LOCKED, task_field,
                '工单已发布，禁止修改项目 / 项目任务归属',
                {'work_order_id': old.get('id')})

    source = dict(source or {})
    source_project_id = to_int(source.get('project_id'))
    if project_id and source_project_id and source_project_id != project_id:
        return CheckResult(
            False, RULE_SOURCE_MISMATCH, project_field,
            '工单项目与项目任务归属不一致',
            {'project_id': project_id,
             'source_project_id': source_project_id})

    if task_id:
        if not project_id:
            return CheckResult(False, RULE_PROJECT_REQUIRED, project_field,
                               '填写项目任务时必须同时填写项目',
                               {'project_task_id': task_id})
        if table_exists(ds, task_table()):
            try:
                assert_task_executable(ds, project_id, task_id)
            except ProjectTaskGuardError as error:
                return CheckResult(False, error.rule, error.field_name,
                                   str(error), error.details)
        # 缺任务表的旧库 / 精简夹具：保持 fail-open，不阻断既有链路
    try:
        assert_engineered_task_required(ds, project_id, task_id)
    except ProjectTaskGuardError as error:
        return CheckResult(False, error.rule, error.field_name,
                           str(error), error.details)
    return CheckResult()
