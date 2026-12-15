# -*- coding: utf-8 -*-
"""审计 hash 链（FR-014）—— 算法口径 + 写入端串链。

链定义：
  - ``prev_hash`` = 上一行的 ``row_hash``，链起点为 64 个 ``0``；
  - ``row_hash``  = ``sha256(prev_hash + canonical_json(payload))``。

为什么放在 core：写入端在 ``meta/core/audit_service.py``（热路径），而 core 不得
import services，故算法与串链写入归 core；``meta/services/audit_hash_chain.py``
只保留离线 backfill / verify 运维入口，复用同一份字段口径（避免两处真源漂移）。

字段口径（三条硬约束）：
  1. 只纳入「写入后不再变更」的列。``outcome`` 会被 ``BatchAuditContext`` 事后
     改写、``status``/``retry_count``/``error_message`` 会被 ``audit_retry_worker``
     改写 → 若纳入，正常维护会被 verify 误报为篡改。
  2. 值统一转 ``str``。SQLite 类型亲和会把写入的 ``'123'`` 存成 ``int``，校验时
     若直接 ``json.dumps`` 会得到类型不一致的 payload → 假篡改。
  3. 链是**全局**的（跨租户）。取上一行 hash 的查询故意不带 tenant 谓词，已登记
     ``meta/tests/service/tenant/test_tenant_paths_all.py`` 的 ALLOWLIST。

并发：单进程内 ``_CHAIN_LOCK`` 串行，并在锁内**回读 DB** 最后一条已提交 hash
（不保留进程级全局缓存）。这样多个 DB 交替写互不串链，事务回滚后也不会把
缓存里的「幽灵 hash」写进下一条记录。多进程部署需改为 ``BEGIN IMMEDIATE``；
当前后端为单进程，故按进程内串行实现。
"""
import hashlib
import json
import logging
import threading
from typing import Any, Dict

from meta.core.tenant_sql_guard import tenant_scoped_execute

_logger = logging.getLogger(__name__)

#: 链起点（首条记录的前驱 hash）
ZERO_HASH = '0' * 64

#: 参与 hash 的字段（顺序固定；缺失/None 一律按空串处理）
HASH_FIELDS = (
    'object_type', 'object_id', 'action', 'field_name',
    'old_value', 'new_value', 'user_id', 'user_name',
    'ip_address', 'user_agent', 'trace_id', 'transaction_id',
    'agent_id', 'agent_session_id', 'tool_call_id',
    'log_category', 'log_level', 'action_kind',
    'parent_object_type', 'parent_object_id',
    'cascade_root_id', 'cascade_root_action',
    'change_set_id', 'reason_code', 'retention_until',
    'created_at', 'extra_data',
)

_CHAIN_LOCK = threading.RLock()

#: 已确认「audit_logs 缺链列」的 DB 标识（降级判定缓存，避免重复 PRAGMA）
_CHAIN_UNSUPPORTED = set()

#: 入库时由列默认值补齐的字段（写入方省略该键 → DB 落默认值）。
#: 若按空串参与 hash，校验时读回的是默认值 → 必然假篡改。
_COLUMN_DEFAULTS = {
    'log_category': 'business',
    'log_level': 'INFO',
    'action_kind': 'instance',
}


def canonical_payload(record: Dict[str, Any]) -> str:
    """构造规范化 payload（字段顺序固定、值统一 str）。"""
    payload = {}
    for field in HASH_FIELDS:
        value = record[field] if field in record else _COLUMN_DEFAULTS.get(field)
        if isinstance(value, (dict, list)):
            payload[field] = json.dumps(value, ensure_ascii=False, sort_keys=True)
        elif value is None:
            payload[field] = ''
        else:
            payload[field] = str(value)
    return json.dumps(payload, ensure_ascii=False, sort_keys=True)


def compute_row_hash(prev_hash: str, record: Dict[str, Any]) -> str:
    """计算单条记录的 row_hash。"""
    raw = (prev_hash + canonical_payload(record)).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()


def _ds_key(ds) -> str:
    """连接标识：优先 DB 路径，退化到对象 id（用于缓存「无链列」判定）。"""
    for attr in ('db_path', 'path'):
        value = getattr(ds, attr, None)
        if value:
            return str(value)
    return 'id:{0}'.format(id(ds))


def supports_chain(ds) -> bool:
    """当前 DB 是否有 ``prev_hash`` / ``row_hash`` 列。

    历史 DDL（``meta/scripts/init_database.py`` 的极简 13 列版本、v318 迁移前的
    生产库）没有这两列。链是**可降级**的旁路能力：缺列时必须退回普通插入，
    绝不能让审计写失败拖垮业务写（历史上正是这条导致 ``Failed to write audit
    log: no such column: row_hash`` 并让用例拿不到审计行）。
    """
    key = _ds_key(ds)
    if key in _CHAIN_UNSUPPORTED:
        return False
    try:
        cur = ds.execute("PRAGMA table_info(audit_logs)")
        rows = cur.fetchall() if cur is not None else []
    except Exception:
        rows = []
    names = {row[1] for row in rows}
    if {'prev_hash', 'row_hash'} <= names:
        return True
    if rows:
        # 表存在但缺列 → 固化判定，避免每次插入都付一次 PRAGMA
        _CHAIN_UNSUPPORTED.add(key)
        _logger.warning(
            '[audit_hash] audit_logs 缺 prev_hash/row_hash 列（%s），'
            '本次降级为不串链；补齐请跑 meta/migrations/v318 或 init_database 新 DDL', key)
    return False


def last_chained_hash(ds) -> str:
    """读取最近一条**已串链**记录的 row_hash（无则返回链起点）。

    走 id 主键倒序扫描，遇到第一条非 NULL row_hash 即停；链健全时只读 1 行。
    """
    if not supports_chain(ds):
        return ZERO_HASH
    cur = ds.execute(
        "SELECT row_hash FROM audit_logs WHERE row_hash IS NOT NULL "
        "ORDER BY id DESC LIMIT 1"
    )
    row = cur.fetchone() if cur is not None else None
    if not row:
        return ZERO_HASH
    value = row[0] if isinstance(row, (tuple, list)) else row.get('row_hash')
    return value or ZERO_HASH


def _insert_row(ds, table: str, record: Dict[str, Any]) -> Any:
    """插入一行：优先走 DataSource.insert，原生连接退回 execute。

    HCM 等少数服务用 ``sqlite3.Connection`` 直连调 ``apply_state(audit=True)``，
    连接没有 ``insert`` 方法 —— 历史行为是只打 warning、审计静默丢失
    （见 meta/tests/service/transition/test_state_action_audit.py）。
    """
    if hasattr(ds, 'insert'):
        return ds.insert(table, record)
    columns = list(record)
    sql = "INSERT INTO {0} ({1}) VALUES ({2})".format(
        table, ", ".join(columns), ", ".join("?" for _ in columns))
    cur = tenant_scoped_execute(ds, sql, tuple(record.values()))
    return getattr(cur, 'lastrowid', None)


def insert_chained_record(ds, table: str, record: Dict[str, Any]) -> Any:
    """在一个原子步骤内补齐 prev_hash / row_hash 并插入。

    Args:
        ds: DataSource（execute + insert）或原生 sqlite3.Connection
        table: 审计表名（通常 ``audit_logs``）
        record: 待插入行（会被就地补两个 hash 字段）
    Returns:
        新行 id（DataSource.insert / cursor.lastrowid）
    """
    if not supports_chain(ds):
        # 降级：老 DDL 无链列，退回普通插入（审计不能因链能力缺失而丢行）
        record.pop('prev_hash', None)
        record.pop('row_hash', None)
        return _insert_row(ds, table, record)
    with _CHAIN_LOCK:
        # 回读当前 DB 已可见的最后一条已串链 hash（同事务内可见本事务未提交行，
        # 回滚后自然回落到上一条已提交行；多 DB 各自独立）。
        prev_hash = last_chained_hash(ds)
        record['prev_hash'] = prev_hash
        record['row_hash'] = compute_row_hash(prev_hash, record)
        return _insert_row(ds, table, record)


def reset_chain_cache() -> None:
    """清空进程内降级判定缓存（切换 DB / 离线 backfill / 补列后调用）。"""
    _CHAIN_UNSUPPORTED.clear()
