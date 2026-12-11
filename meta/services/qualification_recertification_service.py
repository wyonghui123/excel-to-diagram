# -*- coding: utf-8 -*-
"""资质复审任务生成（HCM 资质合规 P0-2 / §3.2 / §5.2）。

口径：
  · 到期前 90/60/30 天生成提醒任务；默认 90 天窗口内生成（窗口由控制参数
    ``hcm_qualification_expiring_window_days`` 覆盖，``remind_days`` 保留默认值）。
  · 任务类型：已过期且法定资质 → ``block``；已过期且配置了续期规则 → ``renew``；
    窗口内且配置了续期规则 → ``renew``；其余 → ``remind``。
  · 幂等：同一持有记录 + 同 ``task_type`` 已有在途任务
    （open / in_progress / escalated）时跳过，不重复建单。
  · 状态推进（§5.2）：已过期 → ``expired``；90 天窗口内有效/待核实 → ``expiring``；
    ``revoked`` / ``suspended`` 不参与扫描，避免覆盖人工处置结果。
  · 只写 ``recertification_tasks`` 与 ``qualification_holdings.status``；
    单条持有失败不阻断其余记录。
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Dict, List, Optional

from meta.core.parameter_reader import read_parameter
from meta.services.external_worker_account_service import (
    _tenant_scoped_execute,
    _tenant_scoped_query,
)

HOLDING_TABLE = 'qualification_holdings'
DEF_TABLE = 'qualification_defs'
TASK_TABLE = 'recertification_tasks'

#: 任务在途状态：命中即视为已生成，不再重复建单
OPEN_TASK_STATUSES = ('open', 'in_progress', 'escalated')

#: 进入 expiring 的默认提前量（§5.2）；可由控制参数
#: ``hcm_qualification_expiring_window_days`` 按租户 / 组织覆盖
EXPIRING_WINDOW_DAYS = 90
#: 默认提醒窗口（到期前 N 天生成任务）
DEFAULT_REMIND_DAYS = 30

#: 进入 expiring 与控制扫描的提前量参数编码
PARAM_EXPIRING_WINDOW_DAYS = 'hcm_qualification_expiring_window_days'

#: 需要走续期动作的续期规则（none 表示不续期，仅提醒）
RENEWAL_RULES = frozenset({'exam', 'training', 'ceu', 'employer_attest'})

#: 不参与扫描的持有状态
SKIPPED_HOLDING_STATUSES = ('revoked', 'suspended')


def _parse_date(value: Any) -> Optional[date]:
    if value is None:
        return None
    text = str(value).strip()[:10]
    if not text:
        return None
    try:
        return datetime.strptime(text, '%Y-%m-%d').date()
    except ValueError:
        return None


def _param_int(data_source, code: str, default: int) -> int:
    """读取整型控制参数；缺表 / 未定义 / 非法值回退默认。"""
    try:
        return int(read_parameter(data_source, code, default))
    except (TypeError, ValueError):
        return default


def _load_defs(data_source, tenant_id: int) -> Dict[str, Dict[str, Any]]:
    """加载资质定义（按 code 索引），用于判定法定资质与续期方式。"""
    rows = _tenant_scoped_query(
        data_source,
        'SELECT code, is_legally_required, renewal_rule '
        'FROM qualification_defs WHERE tenant_id = ?',
        [tenant_id], DEF_TABLE)
    return {row.get('code'): row for row in rows}


def _open_task_exists(data_source, holding_id, task_type: str) -> bool:
    placeholders = ','.join('?' for _ in OPEN_TASK_STATUSES)
    rows = _tenant_scoped_query(
        data_source,
        'SELECT id FROM recertification_tasks WHERE holding_id = ? '
        'AND task_type = ? AND status IN (%s) LIMIT 1' % placeholders,
        [holding_id, task_type] + list(OPEN_TASK_STATUSES), TASK_TABLE)
    return bool(rows)


def _decide_task_type(days_left: int, definition: Dict[str, Any]) -> str:
    """按剩余天数与资质配置选择任务类型。"""
    renewal_rule = str(definition.get('renewal_rule') or '').strip()
    if days_left < 0:
        if definition.get('is_legally_required'):
            return 'block'
        return 'renew' if renewal_rule in RENEWAL_RULES else 'remind'
    return 'renew' if renewal_rule in RENEWAL_RULES else 'remind'


def _insert_task(data_source, tenant_id: int, holding_id,
                 due_date: str, task_type: str, requested_by: str) -> int:
    now = datetime.now().isoformat(timespec='seconds')
    cursor = _tenant_scoped_execute(
        data_source,
        'INSERT INTO recertification_tasks '
        '(tenant_id, holding_id, due_date, task_type, status, '
        'created_by, created_at, updated_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
        [tenant_id, holding_id, due_date, task_type, 'open',
         requested_by, now, now],
        TASK_TABLE)
    return getattr(cursor, 'lastrowid', None) or 0


def _sync_holding_status(data_source, tenant_id: int, holding: Dict[str, Any],
                         days_left: int, now: str, window_days: int) -> bool:
    """按 §5.2 推进持有状态；返回是否发生变更。"""
    status = str(holding.get('status') or '')
    if days_left < 0:
        target = 'expired'
        applicable = ('unverified', 'valid', 'expiring')
    elif days_left <= window_days:
        target = 'expiring'
        applicable = ('unverified', 'valid')
    else:
        return False
    if status == target or status not in applicable:
        return False
    _tenant_scoped_execute(
        data_source,
        'UPDATE qualification_holdings SET status = ?, updated_at = ? '
        'WHERE id = ? AND tenant_id = ? AND status = ?',
        [target, now, holding.get('id'), tenant_id, status], HOLDING_TABLE)
    return True


def generate_recertification_tasks(
        data_source, *, tenant_id: int = 1,
        as_of: Optional[str] = None,
        remind_days: int = DEFAULT_REMIND_DAYS,
        requested_by: str = 'system') -> Dict[str, Any]:
    """扫描单租户资质持有记录，生成到期提醒 / 续期 / 阻断任务。

    Args:
        data_source: 具备 ``query`` / ``execute`` 的数据源。
        tenant_id: 租户 ID。
        as_of: 扫描基准日（``YYYY-MM-DD``），默认当天，便于补跑 / 测试。
        remind_days: 到期前多少天开始生成任务，默认 30。
        requested_by: 任务创建人（``created_by``）。

    Returns:
        ``{'tenant_id', 'as_of', 'scanned', 'created', 'skipped', 'task_ids',
        'status_updated', 'failed_holdings'}``。
    """
    as_of_date = _parse_date(as_of) or date.today()
    remind_days = max(int(remind_days), 0)
    window_days = _param_int(
        data_source, PARAM_EXPIRING_WINDOW_DAYS, EXPIRING_WINDOW_DAYS)
    placeholders = ','.join('?' for _ in SKIPPED_HOLDING_STATUSES)
    holdings = _tenant_scoped_query(
        data_source,
        'SELECT * FROM qualification_holdings WHERE tenant_id = ? '
        'AND status NOT IN (%s) ORDER BY id ASC' % placeholders,
        [tenant_id] + list(SKIPPED_HOLDING_STATUSES), HOLDING_TABLE)

    defs = _load_defs(data_source, tenant_id)
    now = datetime.now().isoformat(timespec='seconds')

    created, skipped, status_updated = 0, 0, 0
    task_ids: List[int] = []
    failed: List[str] = []

    for holding in holdings:
        try:
            due_text = (holding.get('expiry_date')
                        or holding.get('next_review_date'))
            due_date = _parse_date(due_text)
            if due_date is None:
                continue
            days_left = (due_date - as_of_date).days
            if days_left > window_days:
                continue

            if _sync_holding_status(data_source, tenant_id, holding,
                                    days_left, now, window_days):
                status_updated += 1

            definition = defs.get(holding.get('qualification_code')) or {}
            task_type = _decide_task_type(days_left, definition)
            if _open_task_exists(data_source, holding.get('id'), task_type):
                skipped += 1
                continue

            task_id = _insert_task(
                data_source, tenant_id, holding.get('id'),
                due_date.isoformat(), task_type, requested_by)
            task_ids.append(task_id)
            created += 1
        except Exception as exc:  # 单条持有失败不阻断其余记录
            failed.append('%s:%s' % (holding.get('id'), exc.__class__.__name__))

    return {
        'tenant_id': tenant_id,
        'as_of': as_of_date.isoformat(),
        'scanned': len(holdings),
        'created': created,
        'skipped': skipped,
        'task_ids': task_ids,
        'status_updated': status_updated,
        'failed_holdings': failed,
    }