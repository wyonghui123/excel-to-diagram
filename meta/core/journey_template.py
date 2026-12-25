# -*- coding: utf-8 -*-
"""人员旅程模板读取（L0）。

真源:
  · 模板项：``journey_template_items``（见 meta/schemas/journey_template_item.yaml；
    表由 v695 部分 A 产出，表未就位时读冻结种子 ``TEMPLATE_SEEDS`` 兼容）；
  · 旅程类型：``meta/schemas/journey.yaml`` 的 journey_type 枚举；
  · 清单项码表：``meta/schemas/journey_task.yaml`` 的 task_code 枚举（label 即 task_name 默认值）。

分层：本模块属 L0，只依赖 ``meta.core``，不得 import ``meta.services``。
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Tuple

from meta.core import yaml_compat as yaml
from meta.core.coercion import is_blank
from meta.core.tenant_sql_guard import apply_tenant_scope

TABLE = 'journey_template_items'
_SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schemas'

#: 显式空模板声明（评审：mobility 暂不建模板；给 mobility 模板时移除该声明）
JOURNEY_EMPTY_TYPES = frozenset({'mobility'})

#: 冻结模板种子（v695 一次性搬迁来源；task_name 不入库，按码表 label 取）
TEMPLATE_SEEDS: Dict[str, List[Dict[str, Any]]] = {
    'onboarding': [
        {'task_code': 'qualification_archive', 'assignee_role': 'hr',
         'due_days': 0, 'is_blocking': False, 'sort_order': 10},
        {'task_code': 'account_provision', 'assignee_role': 'it',
         'due_days': 1, 'is_blocking': False, 'sort_order': 20},
        {'task_code': 'other', 'assignee_role': 'manager',
         'due_days': 7, 'is_blocking': False, 'sort_order': 30},
    ],
    'transfer': [
        {'task_code': 'knowledge_transfer', 'assignee_role': 'manager',
         'due_days': 0, 'is_blocking': False, 'sort_order': 10},
        {'task_code': 'account_provision', 'assignee_role': 'it',
         'due_days': 0, 'is_blocking': False, 'sort_order': 20},
        {'task_code': 'settlement', 'assignee_role': 'hr',
         'due_days': 0, 'is_blocking': False, 'sort_order': 30},
    ],
    'offboarding': [
        {'task_code': 'asset_return', 'assignee_role': 'it',
         'due_days': 0, 'is_blocking': True, 'sort_order': 10},
        {'task_code': 'access_revoke', 'assignee_role': 'it',
         'due_days': 0, 'is_blocking': True, 'sort_order': 20},
        {'task_code': 'settlement', 'assignee_role': 'hr',
         'due_days': 0, 'is_blocking': False, 'sort_order': 30},
    ],
}


class JourneyTemplateError(ValueError):
    """旅程模板配置错误（带机器可读 code，服务层可无损转换）。"""

    def __init__(self, code: str, message: str,
                 details: Dict[str, Any] | None = None):
        super().__init__('[%s] %s' % (code, message))
        self.code = code
        self.message = message
        self.details = details or {}


@lru_cache(maxsize=1)
def _enum_values(object_id: str, field_id: str) -> Tuple[Tuple[str, str], ...]:
    """读 schema 字段 inline enum_values → ((value, label), ...)，保持声明顺序。"""
    path = _SCHEMA_DIR / ('%s.yaml' % object_id)
    with path.open('r', encoding='utf-8') as handle:
        data = yaml.safe_load(handle) or {}
    for field in data.get('fields') or []:
        if str(field.get('id') or '') != field_id:
            continue
        return tuple(
            (str(item.get('value')),
             str(item.get('label') or item.get('name') or item.get('value')))
            for item in field.get('enum_values') or []
            if isinstance(item, dict) and item.get('value') is not None)
    return ()


def journey_types() -> Tuple[str, ...]:
    """旅程类型枚举（唯一真源 = journey.yaml journey_type 字段）。"""
    return tuple(value for value, _label in _enum_values('journey', 'journey_type'))


def task_code_labels() -> Dict[str, str]:
    """清单项码表 value -> label（唯一真源 = journey_task.yaml task_code 字段）。"""
    return {value: label
            for value, label in _enum_values('journey_task', 'task_code')}


def task_code_label(code: Any) -> str:
    text = str(code or '')
    return task_code_labels().get(text, text)


def _table_exists(ds) -> bool:
    try:
        return bool(ds.execute('PRAGMA table_info("%s")' % TABLE).fetchall())
    except Exception:  # noqa: BLE001 - 精简夹具无 PRAGMA 支持
        return False


def _normalize(row: Dict[str, Any]) -> Dict[str, Any]:
    is_blocking = row.get('is_blocking')
    if isinstance(is_blocking, str):
        is_blocking = is_blocking.strip().lower() not in ('', '0', 'false', 'no')
    code = str(row.get('task_code') or '')
    return {
        'task_code': code,
        'task_name': task_code_label(code),
        'assignee_role': str(row.get('assignee_role') or ''),
        'due_days': int(row.get('due_days') or 0),
        'is_blocking': bool(is_blocking),
        'sort_order': int(row.get('sort_order') or 10),
    }


def load_template(ds, journey_type: Any) -> List[Dict[str, Any]]:
    """读旅程模板项（按 sort_order, id 排序）；空模板返回 ``[]``。

    Args:
        ds: 数据源（需支持 execute/query）。
        journey_type: 旅程业务类型；未知抛 ``JOURNEY_TYPE_UNKNOWN``。

    Returns:
        ``[{task_code, task_name, assignee_role, due_days, is_blocking, sort_order}]``
    """
    jtype = '' if is_blank(journey_type) else str(journey_type).strip()
    if jtype not in journey_types():
        raise JourneyTemplateError(
            'JOURNEY_TYPE_UNKNOWN', '未知的旅程类型: %s' % journey_type,
            {'journey_type': journey_type})
    if not _table_exists(ds):
        rows: List[Dict[str, Any]] = [
            dict(item) for item in TEMPLATE_SEEDS.get(jtype, [])]
    else:
        sql, params = apply_tenant_scope(
            'SELECT * FROM %s WHERE journey_type = ? AND is_enabled = 1 '
            'ORDER BY sort_order ASC, id ASC' % TABLE,
            [jtype], TABLE, data_source=ds)
        rows = [dict(row) for row in ds.query(sql, params)]
    return [_normalize(row) for row in rows]
