# -*- coding: utf-8 -*-
"""v697：告警回链列收尾 —— 归档 legacy_task_id 映射后删除（PTOM S5 后继清理）。

依据:
  docs/specs/spec-platform-task-case-workflow-model-2026-12-24.md §15.7.1
  （legacy_task_id 为临时回链键，1 个版本后清理；清理前导出审计快照）

内容:
  · 导出 alert_events(alert_key, legacy_task_id, tenant_id) 回链映射到
    DB 同目录 `legacy_alert_task_link_archive.json`（仅存在回链行时写入）；
  · DROP COLUMN alert_events.legacy_task_id；
  · verify：列不存在；archive 结构合法（若存在）；tasks 无 24 值投影行。

幂等: 列已不存在时 [SKIP]（不重写 archive）。
回滚: 重新 ADD COLUMN legacy_task_id VARCHAR(200)，并按 archive 回填回链。

[ALLOW_DESTRUCTIVE] 按 spec §15.7.1 清理 legacy_task_id 回链列；删除前先导出
  JSON 快照（legacy_alert_task_link_archive.json），rollback 可按快照回填。
"""
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

from meta.migrations._migration_schema import has_table, table_columns

MIGRATION_NAME = 'v697__retire_alert_event_legacy_task_id'
ARCHIVE_FILENAME = 'legacy_alert_task_link_archive.json'

#: 与 v696.RETIRED_TASK_KIND_VALUES 同值（迁移文件不互相 import，保持历史不可变）；
#: 用于 verify 断言 tasks 24 值只读投影已清零（v696 已收口 CHECK）
RETIRED_PROJECTION_KINDS = (
    'atp_calibrate', 'offline_conflict', 'channel_off_shelf', 'store_short_pick',
    'promise_recalc', 'pickup_slot_release', 'channel_map_missing',
    'channel_status_unmapped', 'channel_address_decrypt_failed',
    'channel_order_exception', 'channel_stock_sync_failed',
    'channel_waybill_failed', 'channel_ship_overdue',
    'channel_collection_overdue', 'channel_false_shipment_risk',
    'channel_invoice_upload', 'channel_privacy_number_expiry',
    'channel_presale_due', 'channel_after_sale_deadline',
    'channel_arbitration', 'channel_settlement_diff', 'channel_auth_expiry',
    'after_sale_deadline', 'after_sale_arbitration',
)


def _bootstrap() -> None:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


def requires_tables() -> List[str]:
    return ['alert_events']


def prerequisites() -> List[str]:
    return ['v696__task_kind_channel_alert_retire']


def _archive_path(db_path) -> Path:
    return Path(db_path).resolve().parent / ARCHIVE_FILENAME


def _row_triplet(row):
    if isinstance(row, dict):
        return row.get('alert_key'), row.get('legacy_task_id'), row.get('tenant_id')
    return row[0], row[1], row[2]


def _collect_links(conn) -> List[Dict[str, Any]]:
    if not has_table(conn, 'alert_events'):
        return []
    if 'legacy_task_id' not in table_columns(conn, 'alert_events'):
        return []
    rows = conn.execute(
        'SELECT alert_key, legacy_task_id, tenant_id FROM alert_events '
        'WHERE legacy_task_id IS NOT NULL ORDER BY alert_key').fetchall()
    links = []
    for row in rows:
        alert_key, legacy_task_id, tenant_id = _row_triplet(row)
        links.append({
            'alert_key': alert_key,
            'legacy_task_id': legacy_task_id,
            'tenant_id': tenant_id,
        })
    return links


def _write_archive(db_path, links) -> str:
    target = _archive_path(db_path)
    payload = {
        'migration': MIGRATION_NAME,
        'exported_at': datetime.now().isoformat(timespec='seconds'),
        'count': len(links),
        'links': links,
    }
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
    return str(target)


def _read_archive(db_path) -> List[Dict[str, Any]]:
    target = _archive_path(db_path)
    if not target.exists():
        return []
    data = json.loads(target.read_text(encoding='utf-8'))
    links = data.get('links') if isinstance(data, dict) else None
    return links if isinstance(links, list) else []


def _drop_column(conn) -> None:
    if getattr(conn, 'is_pg_shim', False):
        conn.execute('ALTER TABLE alert_events DROP COLUMN IF EXISTS legacy_task_id')
    else:
        conn.execute('ALTER TABLE alert_events DROP COLUMN legacy_task_id')


def migrate_conn(conn, db_path=None) -> Dict[str, Any]:
    """在已打开连接上执行（内存库 / PG shim / 测试用；事务由调用方控制）。

    db_path 仅用于定位回链快照归档目录（与连接后端无关）。
    """
    if not has_table(conn, 'alert_events'):
        return {'skipped': True, 'links': 0}
    if 'legacy_task_id' not in table_columns(conn, 'alert_events'):
        return {'skipped': True, 'links': 0}
    links = _collect_links(conn)
    if db_path is not None and links:
        target = _write_archive(db_path, links)
        print('[v697] 回链快照已导出: %s (%d 行)' % (target, len(links)))
    _drop_column(conn)
    return {'skipped': False, 'links': len(links)}


def migrate(db_path, skip_backup: bool = False) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v697] DB 不存在: %s' % path)
        return False
    _bootstrap()
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        if not has_table(conn, 'alert_events'):
            print('[v697] [SKIP] 缺表 alert_events')
            return True
        if 'legacy_task_id' not in table_columns(conn, 'alert_events'):
            print('[v697] [SKIP] legacy_task_id 已不存在')
            return True
        conn.execute('BEGIN IMMEDIATE')
        result = migrate_conn(conn, db_path=path)
        conn.commit()
        print('[v697] 已删除 alert_events.legacy_task_id（快照 %d 行）'
              % result['links'])
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def rollback_conn(conn, db_path=None) -> bool:
    if not has_table(conn, 'alert_events'):
        return True
    if 'legacy_task_id' not in table_columns(conn, 'alert_events'):
        conn.execute(
            'ALTER TABLE alert_events ADD COLUMN legacy_task_id VARCHAR(200)')
    links = _read_archive(db_path) if db_path is not None else []
    for link in links:
        conn.execute(
            'UPDATE alert_events SET legacy_task_id = ? '
            'WHERE alert_key = ? AND tenant_id = ?',
            (link.get('legacy_task_id'), link.get('alert_key'),
             link.get('tenant_id')))
    print('[v697 rollback] 回链列已恢复（快照回填 %d 行）' % len(links))
    return True


def rollback(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v697 rollback] DB 不存在: %s' % path)
        return False
    _bootstrap()
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        rollback_conn(conn, db_path=path)
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


#: 兼容别名（迁移框架统一入口）
downgrade = rollback


def verify_conn(conn) -> bool:
    problems: List[str] = []
    if has_table(conn, 'alert_events'):
        if 'legacy_task_id' in table_columns(conn, 'alert_events'):
            problems.append('alert_events.legacy_task_id 仍存在')
    if has_table(conn, 'tasks'):
        placeholders = ', '.join('?' for _ in RETIRED_PROJECTION_KINDS)
        rows = conn.execute(
            'SELECT COUNT(1) FROM tasks WHERE task_kind IN (%s)' % placeholders,
            RETIRED_PROJECTION_KINDS).fetchone()
        count = 0
        if rows:
            count = int((rows.get('COUNT(1)') if isinstance(rows, dict)
                         else rows[0]) or 0)
        if count:
            problems.append('tasks 仍含 %d 行 24 值只读投影' % count)
    if problems:
        print('[v697 verify] FAIL: ' + '；'.join(problems))
        return False
    print('[v697 verify] OK: legacy_task_id 已清理 / tasks 无 24 值投影行')
    return True


def _verify_archive(db_path) -> List[str]:
    target = _archive_path(db_path)
    if not target.exists():
        return []
    try:
        data = json.loads(target.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        return ['回链快照无法解析: %s' % exc]
    if not isinstance(data, dict) or data.get('migration') != MIGRATION_NAME:
        return ['回链快照 migration 标识不符']
    links = data.get('links')
    if not isinstance(links, list) or data.get('count') != len(links):
        return ['回链快照 count 与 links 行数不一致']
    return []


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        ok = verify_conn(conn)
    finally:
        conn.close()
    archive_problems = _verify_archive(path)
    if archive_problems:
        print('[v697 verify] FAIL: ' + '；'.join(archive_problems))
        return False
    return ok


def migrate_pg(data_source):
    from meta.migrations._pg_migration_shim import run_pg_migration_conn

    return run_pg_migration_conn(data_source, migrate_conn)
