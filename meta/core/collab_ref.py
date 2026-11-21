# -*- coding: utf-8 -*-
"""跨实例来源引用（S3）

依据: docs/specs/spec-tenant-model-2026-11-17/spec-cross-instance-collaboration-2026-11-21.md
      §4.4 / §13 S3

口径（v1.2 决定，不新增列）：
- ``source_doc_type`` + ``source_doc_id`` 指向本地来源单据；
- ``source_doc_no`` **统一存来源单据的 uid**（可解析、跨实例唯一），
  不再存业务单号；展示用单号由前端按 id 反查。

本模块只做「解析」与「规范化」，不做写入决策；写入钩子在
``SQLDataSource._stamp_source_uid``。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

#: 来源单据号列（存量语义，S3 起存 uid）
SOURCE_NO_FIELD = 'source_doc_no'
SOURCE_TYPE_FIELD = 'source_doc_type'
SOURCE_ID_FIELD = 'source_doc_id'

_object_table_cache: Dict[str, Optional[str]] = {}


def table_for_object(object_type: Any) -> Optional[str]:
    """对象 id → 物理表名（未知对象返回 ``None``，不抛错）。"""
    key = str(object_type or '').strip().lower()
    if not key:
        return None
    if key in _object_table_cache:
        return _object_table_cache[key]
    table = None
    try:
        from meta import get_meta_object

        meta_object = get_meta_object(key)
        table = getattr(meta_object, 'table_name', None) or None
    except Exception as exc:  # noqa: BLE001 - 未注册对象 / 加载失败
        logger.debug('[collab_ref] unknown object_type=%s (%s)', key, exc)
    _object_table_cache[key] = table
    return table


def _uid_tables() -> set:
    from meta.core.uid import UidError, _load_registry

    try:
        return set(_load_registry())
    except UidError as exc:
        logger.debug('[collab_ref] uid registry unavailable: %s', exc)
        return set()


def resolve_source_uid(data_source, object_type: Any, object_id: Any) -> Optional[str]:
    """按 (object_type, object_id) 查来源单据 uid；不可解析返回 ``None``。"""
    if object_id in (None, '', 0):
        return None
    table = table_for_object(object_type)
    if not table or table not in _uid_tables():
        return None
    try:
        cursor = data_source.execute(
            'SELECT uid FROM "%s" WHERE id = ?' % table, [int(object_id)]
        )
        row = cursor.fetchone()
    except Exception as exc:  # noqa: BLE001 - 旧库无 uid 列 / 表不存在
        logger.debug('[collab_ref] resolve failed table=%s: %s', table, exc)
        return None
    if not row or not row[0]:
        return None
    return str(row[0])


def normalize_source_ref(data_source, data: Dict[str, Any]) -> Dict[str, Any]:
    """把 ``source_doc_no`` 规范为来源 uid（已有 uid 则原样保留）。

    - 显式给了 ``source_doc_no``：如果已是合法 uid 或无法解析，原样保留；
    - 未给或为空：按 (type, id) 解析后补上；
    - 解析不到的保持原值（不阻断写入，由每日悬空检测兜底）。
    """
    from meta.core.uid import is_valid_uid

    value = data.get(SOURCE_NO_FIELD)
    if value and is_valid_uid(str(value)):
        return data
    uid = resolve_source_uid(
        data_source, data.get(SOURCE_TYPE_FIELD), data.get(SOURCE_ID_FIELD)
    )
    if not uid:
        return data
    return dict(data, **{SOURCE_NO_FIELD: uid})


# ---------------------------------------------------------------------------
# 悬空引用巡检（S7.C，spec §12.20）
# ---------------------------------------------------------------------------

_type_table_cache: Optional[Dict[str, Optional[str]]] = None


def _table_for_type(type_code: str) -> Optional[str]:
    """类型码 → 本实例物理表（注册表反查；未知返回 ``None``）。"""
    global _type_table_cache
    if _type_table_cache is None:
        from meta.core.uid import UidError, _load_registry

        try:
            registry = _load_registry()
        except UidError as exc:
            logger.debug('[collab_ref] uid registry unavailable: %s', exc)
            return None
        _type_table_cache = {code: table for table, code in registry.items()}
    return _type_table_cache.get(str(type_code))


def _uid_exists(data_source, uid: str) -> bool:
    """uid 的 type_code 对应的本地表里是否存在该 uid。"""
    from meta.core.uid import UidError, parse_uid

    try:
        _instance, type_code, _body = parse_uid(uid)
    except UidError:
        return False
    table = _table_for_type(type_code)
    if not table:
        return False
    try:
        cursor = data_source.execute(
            'SELECT 1 FROM "%s" WHERE uid = ? LIMIT 1' % table, [uid])
        return cursor.fetchone() is not None
    except Exception as exc:  # noqa: BLE001 - 表不存在 / 旧库无 uid 列
        logger.debug('[collab_ref] uid lookup failed table=%s: %s', table, exc)
        return False


def _referencing_tables(data_source) -> list:
    """声明了 ``source_doc_no`` 的业务表（只看 uid 注册表内的表）。"""
    from meta.core.uid import UidError, _load_registry

    try:
        tables = list(_load_registry())
    except UidError as exc:
        logger.debug('[collab_ref] uid registry unavailable: %s', exc)
        return []
    result = []
    for table in tables:
        try:
            columns = data_source.get_table_columns(table) or {}
        except Exception:  # noqa: BLE001 - 表不存在
            continue
        if SOURCE_NO_FIELD in columns:
            result.append(table)
    return result


def find_dangling(data_source, table: Optional[str] = None) -> list:
    """扫描形如 uid 但本地无对应行的 ``source_doc_no``；只读、不落表。

    返回 ``[{table, id, source_doc_no}]``；``source_doc_no`` 非 uid 形态的行
    不算悬空（可能是存量业务单号，§5.3 不阻断）。
    """
    from meta.core.uid import is_valid_uid

    tables = [table] if table else _referencing_tables(data_source)
    dangling = []
    for name in tables:
        try:
            cursor = data_source.execute(
                'SELECT id, source_doc_no FROM "%s" WHERE source_doc_no IS NOT NULL'
                " AND source_doc_no <> ''" % name)
            rows = cursor.fetchall()
        except Exception as exc:  # noqa: BLE001 - 表不存在
            logger.debug('[collab_ref] scan failed table=%s: %s', name, exc)
            continue
        for row in rows:
            uid = str(row[1])
            if not is_valid_uid(uid):
                continue
            if _uid_exists(data_source, uid):
                continue
            dangling.append({
                'table': name,
                'id': row[0],
                'source_doc_no': uid,
            })
    return dangling


def has_dangling(data_source, table: str, object_id: Any) -> bool:
    """单行是否有悬空引用（写前守卫用；读取路径不调用）。"""
    from meta.core.uid import is_valid_uid

    if object_id in (None, '', 0):
        return False
    try:
        cursor = data_source.execute(
            'SELECT source_doc_no FROM "%s" WHERE id = ?' % table,
            [int(object_id)])
        row = cursor.fetchone()
    except Exception as exc:  # noqa: BLE001 - 表不存在 / 无该列
        logger.debug('[collab_ref] has_dangling failed table=%s: %s', table, exc)
        return False
    if not row or not row[0]:
        return False
    uid = str(row[0])
    if not is_valid_uid(uid):
        return False
    return not _uid_exists(data_source, uid)
