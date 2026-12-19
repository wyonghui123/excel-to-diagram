# -*- coding: utf-8 -*-
"""HCM 请假原因字典服务（R1，考勤假勤域）。

依据: docs/specs/spec-hcm-attendance-residuals-2026-12-11.md §1 / §1.5（T2）/ §1.7

口径:
  · 分类唯一维度 = absence_type_id；`reason` 文本只是备注，不参与分类统计
    （§1.7 SSOT-1 / SSOT-2）。
  · 校验读时进行，**不落** reason_valid 字段（§1.7 SSOT-3）。
  · reason_id 为空合法（历史申请未选原因）；原因 absence_type_id 为空 = 通用，
    任意申请类型可选。
  · 状态取自枚举 active_status（v490 已播种），服务内不维护同值常量表（§1.7 MD-1）。
  · 纯函数风格：接收 sqlite3.Connection，不建连接、不 commit。

错误码:
  · ABSENCE_REASON_NOT_FOUND   reason_id 指向不存在的行（含跨租户）
  · ABSENCE_REASON_INACTIVE    原因已停用，不可用于新申请
  · ABSENCE_REASON_NOT_EFFECTIVE 原因不在申请日期生效区间内
  · ABSENCE_REASON_TYPE_MISMATCH 原因限定类型与申请类型不一致
"""
from __future__ import annotations

import sqlite3
from typing import Any, Dict, Optional

_ACTIVE = 'active'

CODE_REASON_NOT_FOUND = 'ABSENCE_REASON_NOT_FOUND'
CODE_REASON_INACTIVE = 'ABSENCE_REASON_INACTIVE'
CODE_REASON_NOT_EFFECTIVE = 'ABSENCE_REASON_NOT_EFFECTIVE'
CODE_REASON_TYPE_MISMATCH = 'ABSENCE_REASON_TYPE_MISMATCH'


def _date_text(value: Any) -> str:
    return str(value or '').strip().replace('T', ' ')[:10]


def validate_reason_reference(
    conn: sqlite3.Connection,
    tenant_id: int,
    reason_id: Optional[int],
    absence_type_id: Optional[int] = None,
    work_date: Any = None,
) -> Optional[Dict[str, Any]]:
    """校验请假申请的 reason_id 引用。

    Args:
        conn: 现有连接（调用方负责事务）。
        tenant_id: 租户。
        reason_id: 原因主键；None/0 视为未选（历史数据），直接返回 None。
        absence_type_id: 申请上的假期类型；None 时跳过类型一致性校验。
        work_date: 业务日期（申请日期）；传入时校验原因生效区间（NULL=不限）。

    Returns:
        原因快照 dict（id/code/name/absence_type_id），未选时为 None。

    Raises:
        ValueError: 原因不存在 / 已停用 / 不在生效区间 / 类型不匹配（错误串以错误码开头）。
    """
    if not reason_id:
        return None

    row = conn.execute(
        'SELECT id, code, name, absence_type_id, status, effective_from, effective_to '
        'FROM absence_reasons WHERE id=? AND tenant_id=?',
        (reason_id, tenant_id),
    ).fetchone()
    if row is None:
        raise ValueError(f'{CODE_REASON_NOT_FOUND}: reason_id={reason_id}')

    reason = {
        'id': row[0],
        'code': row[1],
        'name': row[2],
        'absence_type_id': row[3],
    }

    status = (row[4] or '').lower()
    if status != _ACTIVE:
        raise ValueError(
            f'{CODE_REASON_INACTIVE}: reason_id={reason_id} status={row[4]}')

    effective_date = _date_text(work_date)
    reason_from = _date_text(row[5])
    reason_to = _date_text(row[6])
    if effective_date and ((reason_from and effective_date < reason_from)
                           or (reason_to and effective_date > reason_to)):
        raise ValueError(
            f'{CODE_REASON_NOT_EFFECTIVE}: reason_id={reason_id} '
            f'work_date={effective_date}')

    # 通用原因（absence_type_id 为空）对任意类型可用；限定原因必须同类型
    reason_type_id = reason['absence_type_id']
    if (absence_type_id is not None and reason_type_id is not None
            and int(reason_type_id) != int(absence_type_id)):
        raise ValueError(
            f'ABSENCE_REASON_TYPE_MISMATCH: reason_type_id={reason_type_id} '
            f'absence_type_id={absence_type_id}')

    return reason