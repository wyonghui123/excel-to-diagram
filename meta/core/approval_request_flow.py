# -*- coding: utf-8 -*-
"""[P3-2 2026-12-11] 审批请求生命周期（状态 CAS 唯一实现）。

收拢请假 / 加班 / 补签 / 申诉四类单据重复了 4 遍的机械样板，
不承载任何领域判断：

1. 读现状（租户隔离）：不存在 → `*_NOT_FOUND`；
2. 目标状态已达成 → `already_applied=True`（幂等，不重复执行业务回写）；
3. 领域禁止态（如「已通过不可取消」）→ 调用方声明的错误；
4. 其余非来源态 → `*_STATE_INVALID`；
5. 条件更新（CAS：`WHERE ... AND status=<现状>`），并发落空后重读判别；
6. 业务回写（写余额 / 认定加班 / 落打卡 / 重算）由 `on_success` 注入，
   与状态推进同事务；调用方回滚即可让平台重试重新进入。

契约：
  · 本模块不 commit / rollback，事务边界归调用方（与 handler 约定一致）；
  · `on_success(conn, previous_status)` 仅在 CAS 成功后执行，返回值并入结果；
  · `on_already_applied(conn)` 仅在目标状态已达成时执行，用于回读业务字段
    （如补签的 punch_record_id），返回值并入结果；
  · `pre_check(conn)` 仅在来源态合法、CAS 之前执行，异常即中止推进；
    用于单据级引用校验（如请假原因字典），不参与幂等分支（重复提交不重复校验）；
  · 结果最小形状 `{<id_field>, 'new_status', 'already_applied'}`。
"""

import sqlite3
from typing import Any, Callable, Dict, Iterable, Optional

#: 幂等判别与错误文案的兜底（调用方通常显式传入领域错误码）
DEFAULT_NOT_FOUND_CODE = 'REQUEST_NOT_FOUND'
DEFAULT_INVALID_STATE_CODE = 'REQUEST_STATE_INVALID'


def _load_status(conn: sqlite3.Connection, table: str, tenant_id: int,
                 request_id: int) -> Optional[str]:
    row = conn.execute(
        'SELECT status FROM {0} WHERE tenant_id=? AND id=?'.format(table),
        (tenant_id, request_id),
    ).fetchone()
    return str(row[0]) if row else None


def _invalid_state(code: str, status: Optional[str]) -> ValueError:
    return ValueError('{0}: {1}'.format(code, status or '空'))


def _already_applied(conn: sqlite3.Connection, request_id: int,
                     to_status: str, id_field: str,
                     on_already_applied: Optional[Callable[[sqlite3.Connection],
                                                            Optional[Dict[str, Any]]]]
                     ) -> Dict[str, Any]:
    result = {
        id_field: request_id,
        'new_status': to_status,
        'already_applied': True,
    }
    if on_already_applied is not None:
        result.update(on_already_applied(conn) or {})
    return result


def apply(
    conn: sqlite3.Connection,
    table: str,
    tenant_id: int,
    request_id: int,
    from_statuses: Iterable[str],
    to_status: str,
    *,
    extra_set: Iterable[str] = (),
    extra_params: Iterable[Any] = (),
    on_success: Optional[Callable[[sqlite3.Connection, str],
                                  Optional[Dict[str, Any]]]] = None,
    on_already_applied: Optional[Callable[[sqlite3.Connection],
                                          Optional[Dict[str, Any]]]] = None,
    pre_check: Optional[Callable[[sqlite3.Connection], None]] = None,
    not_found_code: str = DEFAULT_NOT_FOUND_CODE,
    invalid_state_code: str = DEFAULT_INVALID_STATE_CODE,
    forbidden: Optional[Dict[str, str]] = None,
    id_field: str = 'request_id',
) -> Dict[str, Any]:
    """把单据从 `from_statuses` 原子推进到 `to_status`。

    Args:
        conn: 调用方连接（本函数不提交事务）。
        table: 单据物理表名（内部常量，不接受外部输入）。
        tenant_id / request_id: 租户与主键（跨租户视为不存在）。
        from_statuses: 允许的来源状态集合。
        to_status: 目标状态；当前已是该状态 ⇒ 幂等返回。
        extra_set: 追加 SET 片段（如 `approver_id=COALESCE(?, approver_id)`）。
        extra_params: `extra_set` 中占位符的参数，按出现顺序。
        on_success: CAS 成功后的业务回写，入参为连接与推进前状态。
        on_already_applied: 目标状态已达成时的补充读数。
        pre_check: 来源态合法后、CAS 前的单据级校验；抛错即中止（同事务回滚）。
        not_found_code: 不存在（含跨租户）时的错误码。
        invalid_state_code: 来源状态非法时的错误码。
        forbidden: 领域禁止态 → 完整错误文案，如
            `{'APPROVED': 'MAKEUP_CANCEL_FORBIDDEN: 已通过的补签不可取消'}`。
        id_field: 结果中的主键键名（请假/加班/补签 `request_id`，申诉 `appeal_id`）。

    Returns:
        `{id_field: ..., 'new_status': to_status, 'already_applied': bool, ...}`。
    """
    current = _load_status(conn, table, tenant_id, request_id)
    if current is None:
        raise ValueError(not_found_code)
    if current == to_status:
        return _already_applied(
            conn, request_id, to_status, id_field, on_already_applied)
    if forbidden and current in forbidden:
        raise ValueError(forbidden[current])
    if current not in tuple(from_statuses):
        raise _invalid_state(invalid_state_code, current)

    if pre_check is not None:
        pre_check(conn)

    assignments = ['status=?', "updated_at=datetime('now')"]
    assignments.extend(extra_set)
    sql = 'UPDATE {0} SET {1} WHERE tenant_id=? AND id=? AND status=?'.format(
        table, ', '.join(assignments))
    args = [to_status]
    args.extend(extra_params)
    args.extend((tenant_id, request_id, current))
    cur = conn.execute(sql, tuple(args))

    if cur.rowcount == 0:
        # 并发已推进 / 行被删除：重读判别，避免把竞态当业务失败
        latest = _load_status(conn, table, tenant_id, request_id)
        if latest is None:
            raise ValueError(not_found_code)
        if latest == to_status:
            return _already_applied(
                conn, request_id, to_status, id_field, on_already_applied)
        raise _invalid_state(invalid_state_code, latest)

    result: Dict[str, Any] = {
        id_field: request_id,
        'new_status': to_status,
        'already_applied': False,
    }
    if on_success is not None:
        result.update(on_success(conn, current) or {})
    return result