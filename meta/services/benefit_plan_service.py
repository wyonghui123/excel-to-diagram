# -*- coding: utf-8 -*-
"""HCM 福利计划服务（B5-T3，福利域）。

依据:
  docs/specs/spec-hcm-benefits-b5-2026-12-12.md §3.1（benefit_plan_service）
  docs/specs/tasks-hcm-benefits-b5-2026-12-12.md（T3 = 配置 CRUD + 组解析）
  docs/specs/decision-hcm-benefits-model-2026-12-12.md（S7 薪资口径单点 / S9 组互斥）

职责:
  · 配置主数据 CRUD：benefit_group / benefit_program / benefit_plan_year /
    benefit_plan / benefit_option / benefit_plan_option
  · resolve_payroll_profile：按 (任职, 日期) 解析唯一薪资关系（S7 单点）
  · resolve_group：按 (员工, 任职, 日期) 解析唯一福利组（S9 唯一入口，禁静默择一）
  · list_group_plans：按组解析可用计划集 + 计划选项

约定:
  · 主数据写入统一走 ``meta.core.meta_repository.MetaRepository``（列白名单 /
    租户注入 / 字段级审计口径由平台承担），本模块不手写 INSERT / UPDATE。
  · ``code`` 唯一冲突统一映射 ``BENEFIT_CODE_DUPLICATE``；payload 缺必填字段
    或引用对象不存在统一 ``BENEFIT_STATE_INVALID``。
  · 组 / 计划集的法人口径：``legal_entity_id`` 为空 = 全法人；具体法人优先，
    具体法人与全法人同时命中时取具体法人，仍多于一条即 ``BENEFIT_GROUP_AMBIGUOUS``。
  · ``benefit_plan.program_id`` 为空 = Plan Not In Program，仅当组无可用 program 时可见。
"""
from __future__ import annotations

import sqlite3
from datetime import date, datetime
from typing import Any, Dict, List, Mapping, Optional, Sequence

from meta.core.meta_repository import MetaRepository

_GROUP = 'benefit_group'
_GROUP_TABLE = 'benefit_groups'
_PROGRAM = 'benefit_program'
_PROGRAM_TABLE = 'benefit_programs'
_PLAN = 'benefit_plan'
_PLAN_TABLE = 'benefit_plans'
_PLAN_YEAR = 'benefit_plan_year'
_PLAN_YEAR_TABLE = 'benefit_plan_years'
_OPTION = 'benefit_option'
_OPTION_TABLE = 'benefit_options'
_PLAN_OPTION = 'benefit_plan_option'
_PLAN_OPTION_TABLE = 'benefit_plan_options'

_PROFILE_TABLE = 'employee_payroll_profiles'
_EMPLOYMENT_TABLE = 'employment'

ACTIVE = 'ACTIVE'
INACTIVE = 'INACTIVE'

#: effective_to 为空时的比较上界（闭区间口径）
_OPEN_END = '9999-12-31'

CODE_GROUP_NOT_FOUND = 'BENEFIT_GROUP_NOT_FOUND'
CODE_GROUP_AMBIGUOUS = 'BENEFIT_GROUP_AMBIGUOUS'
CODE_PLAN_NOT_FOUND = 'BENEFIT_PLAN_NOT_FOUND'
CODE_CODE_DUPLICATE = 'BENEFIT_CODE_DUPLICATE'
CODE_PLAN_OPTION_DUPLICATE = 'BENEFIT_PLAN_OPTION_DUPLICATE'
CODE_PROFILE_MISSING = 'BENEFIT_PAYROLL_PROFILE_MISSING'
CODE_PROFILE_AMBIGUOUS = 'BENEFIT_PAYROLL_PROFILE_AMBIGUOUS'
CODE_INVALID = 'BENEFIT_STATE_INVALID'


# ----------------------------------------------------------------------
# 基础工具
# ----------------------------------------------------------------------
def _as_iso(value: Any) -> Optional[str]:
    """date / datetime / 字符串 → 'YYYY-MM-DD'；空值返回 None。"""
    if value in (None, ''):
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    return text[:10] if len(text) >= 10 else text


def _today(as_of: Any = None) -> str:
    return _as_iso(as_of) or date.today().isoformat()


def _rows(conn, sql: str, params: Sequence[Any]) -> List[Dict[str, Any]]:
    cursor = conn.execute(sql, params)
    names = [item[0] for item in (cursor.description or [])]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


def _repo(conn, tenant_id: int, object_id: str) -> MetaRepository:
    return MetaRepository(conn, object_id, tenant_id=tenant_id)


def _require_payload(payload: Mapping[str, Any], object_label: str,
                     required: Sequence[str]) -> Dict[str, Any]:
    """过滤 None 值并校验必填字段；缺失即 BENEFIT_STATE_INVALID。"""
    data = {key: value for key, value in dict(payload or {}).items()
            if value is not None}
    missing = [name for name in required if data.get(name) in (None, '')]
    if missing:
        raise ValueError('%s: %s 缺少必填字段 %s'
                         % (CODE_INVALID, object_label, ','.join(missing)))
    for key in ('code', 'name'):
        if isinstance(data.get(key), str):
            data[key] = data[key].strip()
    return data


def _create_master(conn, tenant_id: int, object_id: str, table_label: str,
                   payload: Mapping[str, Any],
                   required: Sequence[str]) -> Dict[str, Any]:
    """主数据建行：code 判重 → 落库 → 回读。

    判重先查后插（给出业务错误码），唯一索引冲突作为并发兜底再映射一次。
    """
    data = _require_payload(payload, table_label, required)
    repo = _repo(conn, tenant_id, object_id)

    code = data.get('code')
    if code:
        existed = repo.query('code = ?', (code,), columns='id')
        if existed:
            raise ValueError('%s: %s 编码 %s 已存在'
                             % (CODE_CODE_DUPLICATE, table_label, code))

    data['updated_at'] = repo.now()
    try:
        new_id = repo.insert(data, audit=False)
    except sqlite3.IntegrityError as exc:
        message = str(exc)
        if 'UNIQUE' in message.upper():
            raise ValueError('%s: %s 编码 %s 已存在'
                             % (CODE_CODE_DUPLICATE, table_label, code))
        raise ValueError('%s: %s 写入失败（%s）'
                         % (CODE_INVALID, table_label, message))
    return repo.fetch(new_id)


def _require_row(conn, tenant_id: int, object_id: str, record_id: Any,
                 code: str, label: str) -> Dict[str, Any]:
    row = _repo(conn, tenant_id, object_id).fetch(record_id)
    if row is None:
        raise ValueError('%s: %s %s 不存在' % (code, label, record_id))
    return row


def _effective_rows(conn, tenant_id: int, table: str, day: str,
                    legal_entity_id: Any = None,
                    extra_sql: str = '', extra_params: Sequence[Any] = (),
                    order_by: str = 'id') -> List[Dict[str, Any]]:
    """取覆盖 day 的 ACTIVE 行；legal_entity_id 给定时按「具体法人优先」收窄。"""
    sql = ('SELECT * FROM %s WHERE tenant_id = ? '
           "AND status = '%s' AND effective_from <= ? "
           "AND COALESCE(NULLIF(effective_to, ''), '%s') >= ?"
           % (table, ACTIVE, _OPEN_END))
    params: List[Any] = [tenant_id, day, day]
    if extra_sql:
        sql += ' AND ' + extra_sql
        params.extend(extra_params)

    if legal_entity_id in (None, ''):
        sql += ' AND legal_entity_id IS NULL'
    else:
        sql += ' AND (legal_entity_id IS NULL OR legal_entity_id = ?)'
        params.append(legal_entity_id)

    rows = _rows(conn, sql + ' ORDER BY ' + order_by, params)
    if legal_entity_id not in (None, ''):
        specific = [row for row in rows
                    if row.get('legal_entity_id') == legal_entity_id]
        if specific:
            return specific
    return rows


# ----------------------------------------------------------------------
# 配置主数据：组 / 计划集 / 计划 / 选项
# ----------------------------------------------------------------------
def create_group(conn, tenant_id: int, payload: Mapping[str, Any]) -> Dict[str, Any]:
    """建福利组（code / name / effective_from 必填；等待期与薪资口径走 DDL 默认）。"""
    return _create_master(conn, tenant_id, _GROUP, '福利组', payload,
                          ('code', 'name', 'effective_from'))


def update_group(conn, tenant_id: int, group_id: Any,
                 payload: Mapping[str, Any]) -> Dict[str, Any]:
    """改福利组：仅更新 payload 声明字段；显式 None 允许清空可空列。"""
    _require_row(conn, tenant_id, _GROUP, group_id,
                 CODE_GROUP_NOT_FOUND, '福利组')
    data = {key: value for key, value in dict(payload or {}).items()
            if key not in ('id', 'tenant_id')}
    for key in ('code', 'name'):
        if isinstance(data.get(key), str):
            data[key] = data[key].strip()
    data['updated_at'] = _repo(conn, tenant_id, _GROUP).now()
    _repo(conn, tenant_id, _GROUP).update_allowed(group_id, data, audit=False)
    return _require_row(conn, tenant_id, _GROUP, group_id,
                        CODE_GROUP_NOT_FOUND, '福利组')


def create_program(conn, tenant_id: int, payload: Mapping[str, Any]) -> Dict[str, Any]:
    """建福利计划集（program）。"""
    return _create_master(conn, tenant_id, _PROGRAM, '福利计划集', payload,
                          ('code', 'name', 'effective_from'))


def create_plan_year(conn, tenant_id: int, payload: Mapping[str, Any]) -> Dict[str, Any]:
    """建保障年度锚点（只承载时间基准，不承载金额）。"""
    data = _require_payload(payload, '保障年度', ('code', 'name',
                                                'start_date', 'end_date'))
    if data.get('start_date') and data.get('end_date') \
            and _as_iso(data['start_date']) > _as_iso(data['end_date']):
        raise ValueError('%s: 保障年度 start_date(%s) 晚于 end_date(%s)'
                         % (CODE_INVALID, data['start_date'], data['end_date']))
    return _create_master(conn, tenant_id, _PLAN_YEAR, '保障年度', data,
                          ('code', 'name', 'start_date', 'end_date'))


def create_plan(conn, tenant_id: int, payload: Mapping[str, Any]) -> Dict[str, Any]:
    """建福利计划；``program_id`` 为空 = Plan Not In Program。"""
    return _create_master(conn, tenant_id, _PLAN, '福利计划', payload,
                          ('code', 'name', 'effective_from'))


def create_option(conn, tenant_id: int, payload: Mapping[str, Any]) -> Dict[str, Any]:
    """建福利选项（员工 / 配偶 / 子女 / 家庭等覆盖目标）。"""
    return _create_master(conn, tenant_id, _OPTION, '福利选项', payload,
                          ('code', 'name'))


def link_plan_option(conn, tenant_id: int, plan_id: Any, option_id: Any, *,
                     is_default: bool = False,
                     sort_order: int = 100) -> Dict[str, Any]:
    """建立计划-选项关联；重复关联 → BENEFIT_PLAN_OPTION_DUPLICATE。"""
    _require_row(conn, tenant_id, _PLAN, plan_id, CODE_PLAN_NOT_FOUND, '福利计划')
    _require_row(conn, tenant_id, _OPTION, option_id, CODE_INVALID, '福利选项')

    repo = _repo(conn, tenant_id, _PLAN_OPTION)
    existed = repo.query('plan_id = ? AND option_id = ?', (plan_id, option_id),
                         columns='id')
    if existed:
        raise ValueError('%s: 计划 %s 与选项 %s 已关联'
                         % (CODE_PLAN_OPTION_DUPLICATE, plan_id, option_id))

    data = {
        'plan_id': plan_id,
        'option_id': option_id,
        'is_default': 1 if is_default else 0,
        'sort_order': int(sort_order),
        'updated_at': repo.now(),
    }
    try:
        new_id = repo.insert(data, audit=False)
    except sqlite3.IntegrityError:
        raise ValueError('%s: 计划 %s 与选项 %s 已关联'
                         % (CODE_PLAN_OPTION_DUPLICATE, plan_id, option_id))
    return repo.fetch(new_id)


# ----------------------------------------------------------------------
# 薪资口径单点（S7）
# ----------------------------------------------------------------------
def resolve_payroll_profile(conn, tenant_id: int, employment_id: Any,
                            as_of: Any) -> Dict[str, Any]:
    """解析任职在 as_of 生效的唯一薪资关系。

    取值顺序：任职级记录优先；无任职级记录时回退同员工的员工级记录
    （``employment_id IS NULL``，与 B1 resolve_profile 同口径）。
    零行 → BENEFIT_PAYROLL_PROFILE_MISSING；多行 → BENEFIT_PAYROLL_PROFILE_AMBIGUOUS。
    """
    day = _today(as_of)
    condition = ("status = '%s' AND effective_from <= ? "
                 "AND COALESCE(NULLIF(effective_to, ''), '%s') >= ?"
                 % (ACTIVE, _OPEN_END))
    rows = _rows(conn, 'SELECT * FROM %s WHERE tenant_id = ? AND employment_id = ? '
                       'AND %s ORDER BY id' % (_PROFILE_TABLE, condition),
                 (tenant_id, employment_id, day, day))

    if not rows:
        employment = _rows(conn, 'SELECT employee_id FROM %s WHERE id = ? '
                                 'AND tenant_id = ?' % _EMPLOYMENT_TABLE,
                           (employment_id, tenant_id))
        if employment:
            rows = _rows(
                conn,
                'SELECT * FROM %s WHERE tenant_id = ? AND employment_id IS NULL '
                'AND employee_id = ? AND %s ORDER BY id'
                % (_PROFILE_TABLE, condition),
                (tenant_id, employment[0]['employee_id'], day, day))

    if not rows:
        raise ValueError('%s: 任职 %s 在 %s 无生效薪资关系'
                         % (CODE_PROFILE_MISSING, employment_id, day))
    if len(rows) > 1:
        raise ValueError('%s: 任职 %s 在 %s 命中 %d 条生效薪资关系（%s）'
                         % (CODE_PROFILE_AMBIGUOUS, employment_id, day,
                            len(rows), ','.join(str(row['id']) for row in rows)))
    return rows[0]


# ----------------------------------------------------------------------
# 组互斥解析（S9）
# ----------------------------------------------------------------------
def resolve_group(conn, tenant_id: int, employee_id: Any, employment_id: Any,
                  as_of: Any) -> Dict[str, Any]:
    """解析员工在 as_of 生效的唯一福利组（一人一组，冲突不静默择一）。

    Raises:
        ValueError: BENEFIT_GROUP_NOT_FOUND（任职不存在 / 无覆盖组）、
                    BENEFIT_GROUP_AMBIGUOUS（同口径多于一组）。
    """
    day = _today(as_of)
    employment = _rows(conn, 'SELECT employee_id, legal_entity_id FROM %s '
                             'WHERE id = ? AND tenant_id = ?'
                       % _EMPLOYMENT_TABLE, (employment_id, tenant_id))
    if not employment:
        raise ValueError('%s: 任职 %s 不存在' % (CODE_GROUP_NOT_FOUND, employment_id))
    if employee_id not in (None, '') \
            and employment[0].get('employee_id') != employee_id:
        raise ValueError('%s: 任职 %s 不属于员工 %s'
                         % (CODE_GROUP_NOT_FOUND, employment_id, employee_id))

    rows = _effective_rows(conn, tenant_id, _GROUP_TABLE, day,
                           employment[0].get('legal_entity_id'))
    if not rows:
        raise ValueError('%s: 员工 %s 在 %s 无生效福利组'
                         % (CODE_GROUP_NOT_FOUND, employee_id, day))
    if len(rows) > 1:
        raise ValueError('%s: 员工 %s 在 %s 命中 %d 个生效福利组（%s）'
                         % (CODE_GROUP_AMBIGUOUS, employee_id, day, len(rows),
                            ','.join(str(row['id']) for row in rows)))
    return rows[0]


# ----------------------------------------------------------------------
# 组内可用计划 + 选项
# ----------------------------------------------------------------------
def _group_programs(conn, tenant_id: int, group: Mapping[str, Any],
                    day: str) -> List[Dict[str, Any]]:
    """组对应计划集：按法人口径（空 = 全法人，具体法人优先）解析 program。"""
    return _effective_rows(conn, tenant_id, _PROGRAM_TABLE, day,
                           group.get('legal_entity_id'))


def list_group_plans(conn, tenant_id: int, group_id: Any,
                     as_of: Any = None) -> List[Dict[str, Any]]:
    """列出组在 as_of 可用的计划（含选项）。

    计划集只由 ``benefit_plan.program_id`` 关联合成；``program_id`` 为空的
    计划（Plan Not In Program）仅在组无可用 program 时可见。
    """
    group = _require_row(conn, tenant_id, _GROUP, group_id,
                         CODE_GROUP_NOT_FOUND, '福利组')
    day = _today(as_of)

    programs = _group_programs(conn, tenant_id, group, day)
    program_ids = [row['id'] for row in programs]

    plan_sql = ('SELECT * FROM %s WHERE tenant_id = ? '
                "AND status = '%s' AND effective_from <= ? "
                "AND COALESCE(NULLIF(effective_to, ''), '%s') >= ?"
                % (_PLAN_TABLE, ACTIVE, _OPEN_END))
    params: List[Any] = [tenant_id, day, day]
    if program_ids:
        plan_sql += ' AND program_id IN (%s)' % ','.join('?' for _ in program_ids)
        params.extend(program_ids)
    else:
        plan_sql += ' AND program_id IS NULL'

    plans = _rows(conn, plan_sql + ' ORDER BY sort_order, id', params)
    for plan in plans:
        plan['is_plan_not_in_program'] = plan.get('program_id') in (None, '')
        plan['options'] = _rows(
            conn,
            'SELECT po.id AS plan_option_id, po.plan_id, po.option_id, '
            'po.is_default, po.sort_order, o.code AS option_code, '
            'o.name AS option_name, o.coverage_target '
            'FROM %s po JOIN %s o ON o.id = po.option_id '
            'WHERE po.tenant_id = ? AND po.plan_id = ? '
            "AND o.status = '%s' ORDER BY po.sort_order, po.id"
            % (_PLAN_OPTION_TABLE, _OPTION_TABLE, ACTIVE),
            (tenant_id, plan['id']))
    return plans


__all__ = [
    'ACTIVE', 'INACTIVE',
    'CODE_CODE_DUPLICATE', 'CODE_GROUP_AMBIGUOUS', 'CODE_GROUP_NOT_FOUND',
    'CODE_INVALID', 'CODE_PLAN_NOT_FOUND', 'CODE_PLAN_OPTION_DUPLICATE',
    'CODE_PROFILE_AMBIGUOUS', 'CODE_PROFILE_MISSING',
    'create_group', 'create_option', 'create_plan', 'create_plan_year',
    'create_program', 'link_plan_option', 'list_group_plans',
    'resolve_group', 'resolve_payroll_profile', 'update_group',
]