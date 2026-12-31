# -*- coding: utf-8 -*-
"""PII 存量加密回填（AC11 / §10.2）。

口径:
  · 扫描 ``*_encrypted`` 列中非空且不以 ``enc:`` 开头的行，视为历史明文；
  · 每批 500 行加密写回，同时派生检索哈希（``*_hash``）与末四位（``*_last4``）；
  · 回填按 ``id`` 键集分页，重复执行幂等（已加密行以 ``enc:`` 前缀跳过）；
  · 回填期间 ``pii_backfill_state`` 标记 running，读取侧据此返回
    ``PII_BACKFILL_IN_PROGRESS``（守卫函数 ``is_backfill_running``）。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from meta.core import pii_crypto
from meta.core.repository_support import update_row
from meta.core.tenant_sql_guard import has_tenant_column, tenant_condition

#: 单批最多处理行数（§10.2）
BACKFILL_BATCH_SIZE = 500

#: 密文信封前缀；命中即视为已加密，不再重复处理
ENCRYPTED_PREFIX = 'enc:'

#: 回填状态表（v468）
STATE_TABLE = 'pii_backfill_state'

#: 读取拦截错误码（§10.2）
CODE_BACKFILL_IN_PROGRESS = 'PII_BACKFILL_IN_PROGRESS'


def _pii_rule(field) -> Dict[str, Any]:
    semantics = getattr(field, 'semantics', None)
    pii = getattr(semantics, 'pii', None) if semantics is not None else None
    return pii if isinstance(pii, dict) else {}


def collect_targets() -> List[Dict[str, Any]]:
    """从 YAML 元数据收集需回填的加密列及其哈希/末四位伴生列。"""
    from meta.core.models import registry

    targets: List[Dict[str, Any]] = []
    for meta_obj in registry.all():
        hash_by_plain: Dict[str, Any] = {}
        for field in meta_obj.fields:
            rule = _pii_rule(field)
            plain = rule.get('hash_of')
            if plain:
                hash_by_plain[str(plain)] = field
        for field in meta_obj.fields:
            rule = _pii_rule(field)
            if not rule.get('encrypted'):
                continue
            plain_field = str(rule.get('plain_field') or '')
            hash_field = hash_by_plain.get(plain_field)
            targets.append({
                'object_id': getattr(meta_obj, 'id', ''),
                'table': meta_obj.table_name,
                'column': field.db_column,
                'level': str(rule.get('level') or 'L3').upper(),
                'hash_column': hash_field.db_column if hash_field else None,
                'hash_normalizer': str(
                    _pii_rule(hash_field).get('hash_normalizer')
                    or 'generic_doc_no') if hash_field else 'generic_doc_no',
                'last4_column': rule.get('last4_column') or None,
            })
    return targets


def _table_exists(ds, table: str) -> bool:
    checker = getattr(ds, 'table_exists', None)
    if checker is None:
        return True
    try:
        return bool(checker(table))
    except Exception:
        return False


def _tenant_condition(table: str, ds):
    """状态表无 tenant_id（v468 全局单行）：缺列时直接返回空片段（避免 PG 严格模式误判）。"""
    try:
        if not has_tenant_column(ds, table):
            return '', []
        return tenant_condition(table, ds)
    except Exception:  # noqa: BLE001 - 旧库/精简夹具兼容
        return '', []


def is_backfill_running(ds, table: str) -> bool:
    """该表是否处于回填中；状态表缺失（未迁移）按未回填处理。

    状态表按 table_name 全局单行（v468 无 tenant_id），不追加租户谓词。
    """
    clause, tparams = _tenant_condition(STATE_TABLE, ds)
    sql = ('SELECT phase FROM pii_backfill_state WHERE table_name = ?'
           + (' AND ' + clause if clause else ''))
    try:
        rows = ds.query(sql, (table,) + tuple(tparams))
    except Exception:
        return False
    return bool(rows) and str(rows[0].get('phase') or '') == 'running'


def _mark(ds, table: str, status: str, *, scanned: int = 0,
          encrypted: int = 0) -> None:
    now = datetime.now().isoformat()
    clause, tparams = _tenant_condition(STATE_TABLE, ds)
    sql = ('UPDATE pii_backfill_state SET phase = ?, scanned_rows = ?, '
           'encrypted_rows = ?, finished_at = ? WHERE table_name = ?'
           + (' AND ' + clause if clause else ''))
    params = [status, scanned, encrypted,
              now if status != 'running' else None, table] + list(tparams)
    cur = ds.execute(sql, tuple(params))
    if not getattr(cur, 'rowcount', 0):
        insert_params = [table, status, scanned, encrypted, now,
                         now if status != 'running' else None] + list(tparams)
        ds.execute(
            'INSERT INTO pii_backfill_state (table_name, phase, scanned_rows, '
            'encrypted_rows, started_at, finished_at) '
            'VALUES (?, ?, ?, ?, ?, ?)',
            tuple(insert_params))
    if not getattr(ds, 'in_transaction', False):
        ds.commit()


def backfill_table(ds, target: Dict[str, Any], *,
                   batch_size: int = BACKFILL_BATCH_SIZE,
                   tenant_id: Optional[int] = None,
                   dry_run: bool = False) -> Dict[str, Any]:
    """回填单表单列，返回 ``{table, column, scanned, encrypted, skipped}``。"""
    table = target['table']
    column = target['column']
    hash_column = target.get('hash_column')
    last4_column = target.get('last4_column')
    level = target.get('level') or 'L3'

    summary = {
        'table': table, 'column': column,
        'scanned': 0, 'encrypted': 0, 'skipped': False,
    }
    if not _table_exists(ds, table):
        summary['skipped'] = True
        return summary

    batch = max(1, min(int(batch_size or BACKFILL_BATCH_SIZE),
                       BACKFILL_BATCH_SIZE))
    if not dry_run:
        _mark(ds, table, 'running')

    select_columns = ['id', 'tenant_id', column]
    if hash_column:
        select_columns.append(hash_column)
    if last4_column:
        select_columns.append(last4_column)

    last_id = 0
    scanned = 0
    encrypted = 0
    table_clause, table_extra = tenant_condition(
        table, ds, tenant_id=tenant_id)
    try:
        while True:
            sql = (
                'SELECT %s FROM %s WHERE %s IS NOT NULL AND %s != ? '
                "AND %s NOT LIKE 'enc:%%' AND id > ?%s "
                'ORDER BY id LIMIT ?' % (
                    ', '.join(select_columns), table, column, column,
                    column,
                    (' AND ' + table_clause) if table_clause else ''))
            params = ['', last_id] + list(table_extra) + [batch]
            rows = ds.query(sql, tuple(params))
            if not rows:
                break

            for row in rows:
                last_id = int(row['id'])
                scanned += 1
                plaintext = row.get(column)
                if not dry_run:
                    updates: Dict[str, Any] = {column: pii_crypto.encrypt_field(
                        plaintext,
                        tenant_id=int(row.get('tenant_id') or 1),
                        table=table, column=column, level=level)}
                    if hash_column:
                        updates[hash_column] = pii_crypto.hash_field(
                            plaintext,
                            field_type=target.get('hash_normalizer'))
                    if last4_column:
                        updates[last4_column] = pii_crypto.last4(plaintext)
                    # 表名来自 YAML 元数据（运行时确定），走 L0 写骨架；
                    # L1 直接 ds.update(变量表名) 会被写边界守卫判为动态表名。
                    update_row(ds, table, row['id'], updates)
                encrypted += 1

            if not dry_run:
                if not getattr(ds, 'in_transaction', False):
                    ds.commit()
    except Exception:
        if not dry_run:
            _mark(ds, table, 'failed', scanned=scanned, encrypted=encrypted)
        raise

    summary['scanned'] = scanned
    summary['encrypted'] = encrypted
    if not dry_run:
        _mark(ds, table, 'done', scanned=scanned, encrypted=encrypted)
    return summary


def backfill_all(ds, *, batch_size: int = BACKFILL_BATCH_SIZE,
                 tenant_id: Optional[int] = None,
                 table: Optional[str] = None,
                 dry_run: bool = False) -> Dict[str, Any]:
    """回填全部（或指定表）加密列，返回汇总。"""
    results = []
    for target in collect_targets():
        if table and target['table'] != table:
            continue
        results.append(backfill_table(
            ds, target, batch_size=batch_size, tenant_id=tenant_id,
            dry_run=dry_run))
    return {
        'tables': results,
        'scanned': sum(item['scanned'] for item in results),
        'encrypted': sum(item['encrypted'] for item in results),
        'dry_run': bool(dry_run),
    }