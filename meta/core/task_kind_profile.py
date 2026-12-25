# -*- coding: utf-8 -*-
"""任务类型配置（L0）：profile 读取 / 来源单据解析 / 建任务校验。

真源：``task_kind_profiles``（声明式配置，见 meta/schemas/task_kind_profile.yaml）。

口径（与 ``WorkExecutionService`` 历史实现保持一致）:
  · 空 ``task_kind`` / 空 ``doc_ref_type`` 放行（手工作业、无来源单据）；
  · 缺配置表或该作业类型未声明 ``allowed_doc_ref_types`` 时放行（无法校验的不误杀）；
  · 已声明时，``doc_ref_type`` 必须落在允许集合内，否则 ``DOC_REF_TYPE_NOT_ALLOWED``；
  · 未知 / 停用的 ``task_kind`` 抛 ``TASK_KIND_UNKNOWN`` / ``TASK_KIND_DISABLED``；
  · ``project_task`` 只能作为需求类任务的来源（需求类在 ``DEMAND_TASK_KINDS`` 显式登记），
    否则一律拒绝（FR-005）。

回滚：``EXECUTION_KERNEL_V2=false`` 时整体跳过校验，恢复旧行为。

分层：本模块属 L0，只依赖 ``meta.core``，不得 import ``meta.services``。
"""

from typing import Any, Dict, Optional

from meta.core.coercion import is_blank
from meta.core.feature_flags import is_enabled
from meta.core.tenant_sql_guard import apply_tenant_scope

TABLE = 'task_kind_profiles'
PROJECT_TASK_REF = 'project_task'

#: 显式登记「需求类」task_kind；``project_task`` 仅允许挂在需求类下。
#: 当前 ``tasks.task_kind`` 13 值全为执行类，故为空集（FR-005）。
DEMAND_TASK_KINDS = frozenset()

_NEUTRAL_PROFILE = {
    'is_warehouse_task_required': 0,
    'transaction_profile': 'none',
}


class TaskKindProfileError(ValueError):
    """任务类型配置错误；字段与 ``InventoryError`` 对齐，便于服务层无损转换。"""

    def __init__(self, code: str, message: str,
                 details: Optional[Dict[str, Any]] = None):
        super().__init__('[%s] %s' % (code, message))
        self.code = code
        self.message = message
        self.details = details or {}

    def to_dict(self) -> Dict[str, Any]:
        return {'code': self.code, 'message': self.message,
                'details': self.details, 'success': False}


def _table_exists(ds) -> bool:
    try:
        return bool(ds.execute('PRAGMA table_info("%s")' % TABLE).fetchall())
    except Exception:  # noqa: BLE001 - 精简夹具无 PRAGMA 支持
        return False


def load_profile(ds, task_kind: Any) -> Dict[str, Any]:
    """读作业类型配置；缺表 / 空 kind 返回中性 profile，未知 / 停用抛错。"""
    if is_blank(task_kind) or not _table_exists(ds):
        return dict(_NEUTRAL_PROFILE)
    sql, params = apply_tenant_scope(
        'SELECT * FROM %s WHERE kind = ?' % TABLE, [task_kind], TABLE,
        data_source=ds)
    rows = ds.query(sql, params)
    if not rows:
        raise TaskKindProfileError('TASK_KIND_UNKNOWN', '未注册的作业类型',
                                   {'task_kind': task_kind})
    profile = rows[0]
    if not profile.get('is_enabled'):
        raise TaskKindProfileError('TASK_KIND_DISABLED', '作业类型已停用',
                                   {'task_kind': task_kind})
    return profile


def parse_allowed_doc_ref_types(profile: Optional[Dict[str, Any]]) -> set:
    """解析 ``profile.allowed_doc_ref_types``（逗号分隔字符串或序列）为集合。

    空白表示该作业类型未声明来源约束（不参与校验）。
    """
    raw = (profile or {}).get('allowed_doc_ref_types')
    if isinstance(raw, (list, tuple, set)):
        return {str(item).strip() for item in raw if str(item).strip()}
    return {part.strip() for part in str(raw or '').split(',') if part.strip()}


def is_demand_task_kind(task_kind: Any) -> bool:
    """是否显式登记为需求类任务类型（FR-005）。"""
    return str(task_kind or '').strip() in DEMAND_TASK_KINDS


def assert_doc_ref_allowed(ds, task_kind: Any,
                           doc_ref_type: Any = None) -> bool:
    """建任务前校验来源单据类型；不合规抛 ``TaskKindProfileError``。"""
    if not is_enabled('EXECUTION_KERNEL_V2'):
        return True
    if is_blank(task_kind) or is_blank(doc_ref_type):
        return True
    if not _table_exists(ds):
        return True
    profile = load_profile(ds, task_kind)
    ref_type = str(doc_ref_type).strip()
    # FR-005：project_task 只产需求，不产执行任务；必须在「空 allowed 放行」之前判定。
    if ref_type == PROJECT_TASK_REF and not is_demand_task_kind(task_kind):
        raise TaskKindProfileError(
            'DOC_REF_TYPE_NOT_ALLOWED',
            '项目任务只能作为需求来源，不能作为执行任务的来源单据',
            {'task_kind': task_kind, 'doc_ref_type': ref_type,
             'reason': 'project_task_requires_demand_kind'})
    allowed = parse_allowed_doc_ref_types(profile)
    if not allowed:
        return True
    if ref_type not in allowed:
        raise TaskKindProfileError(
            'DOC_REF_TYPE_NOT_ALLOWED',
            '来源单据类型不在该作业类型的允许范围内',
            {'task_kind': task_kind, 'doc_ref_type': ref_type,
             'allowed': sorted(allowed)})
    return True


#: PTOM-04 / T3-02：存量 seed 的 `allowed_group_types='location'` 归一化映射
#: （与 ptom_governance.group_kind_matrix.legacy_aliases 同口径；不改 seed/DDL，读时归一）
GROUP_TYPE_ALIASES = {'location': 'warehouse_order'}


def parse_allowed_group_types(profile: Optional[Dict[str, Any]]) -> set:
    """解析 ``profile.allowed_group_types``（逗号分隔字符串或序列）为归一化集合。

    空白表示该作业类型未声明派工包类型约束（不参与校验）；
    存量别名（如 ``location``）按 ``GROUP_TYPE_ALIASES`` 归一化。
    """
    raw = (profile or {}).get('allowed_group_types')
    if isinstance(raw, (list, tuple, set)):
        parts = [str(item).strip() for item in raw if str(item).strip()]
    else:
        parts = [part.strip() for part in str(raw or '').split(',') if part.strip()]
    return {GROUP_TYPE_ALIASES.get(part, part) for part in parts}


def assert_group_type_allowed(ds, task_kind: Any,
                              group_type: Any = None) -> bool:
    """T3-02：任务挂派工包前校验 ``group_type`` 在该任务类型的允许集合内。"""
    if not is_enabled('EXECUTION_KERNEL_V2'):
        return True
    if is_blank(task_kind) or is_blank(group_type):
        return True
    if not _table_exists(ds):
        return True
    profile = load_profile(ds, task_kind)
    allowed = parse_allowed_group_types(profile)
    if not allowed:
        return True
    group = str(group_type).strip()
    group = GROUP_TYPE_ALIASES.get(group, group)
    if group not in allowed:
        raise TaskKindProfileError(
            'GROUP_TYPE_NOT_ALLOWED',
            '派工包类型不在该作业类型的允许范围内',
            {'task_kind': task_kind, 'group_type': group,
             'allowed': sorted(allowed)})
    return True
