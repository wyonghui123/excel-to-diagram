# -*- coding: utf-8 -*-
"""[v306 2026-11-19] 对齐交付类型配置与 lint L3（T5）

依据:
  docs/specs/spec-unified-delivery-2026-11-18.md §4.5 L3
  docs/specs/spec-delivery-t4-lifecycle-wiring-2026-11-19/spec.md

问题:
  v296 种子给 purchase_delivery 设了 asn_required=1，但其 milestone_flow
  为 `arrived→posted`（不含 shipped），违反 L3
  （`asn_required=1 ⇒ shipped ∈ flow`）。加载期 lint 会拒绝该配置。

修复:
  `asn_required=1` 且 flow 不含 `shipped` 的交付类型，置 `asn_required=0`
  （ASN 前置门槛只对含发运节点的流程生效）。逐行打印被修正类型。

幂等:
  重复执行时无可修正行；verify 断言无残留违规。
"""

import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v306__delivery_config_lint_alignment'

TYPE_TABLE = 'type_definitions'


def _flow_contains_shipped(flow) -> bool:
    text = str(flow or '').replace('→', '\n').replace('->', '\n').replace(',', '\n')
    return 'shipped' in {part.strip() for part in text.splitlines()}


def _violations(conn):
    rows = conn.execute(
        "SELECT id, code, milestone_flow, asn_required FROM %s "
        "WHERE level = 'header' AND asn_required = 1" % TYPE_TABLE).fetchall()
    return [row for row in rows if not _flow_contains_shipped(row[2])]


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v306] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        print('[v306] 开始: 对齐 asn_required 与 milestone_flow')
        conn.execute('BEGIN IMMEDIATE')
        violations = _violations(conn)
        for row in violations:
            conn.execute(
                "UPDATE %s SET asn_required = 0 WHERE id = ?" % TYPE_TABLE,
                (row[0],))
            print('  - [FIX] %s (id=%s): asn_required 1 → 0, flow=%r'
                  % (row[1], row[0], row[2]))
        if not violations:
            print('  - [SKIP] 无违规配置')
        conn.commit()
        print('[v306] 完成，修正 %s 条' % len(violations))
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v306] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v306 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        remaining = _violations(conn)
        if remaining:
            for row in remaining:
                print('[v306 verify] FAIL: %s (id=%s) flow=%r'
                      % (row[1], row[0], row[2]))
            return False
        print('[v306 verify] PASS')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    print('[v306 rollback] 配置修正不自动回滚（如需恢复请手工设置 asn_required）')
    return True


downgrade = rollback


if __name__ == '__main__':
    _REPO_ROOT = Path(__file__).resolve().parents[2]
    if str(_REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(_REPO_ROOT))
    from meta.core.db_path import get_meta_db_path

    db = Path(sys.argv[1]) if len(sys.argv) > 1 and not sys.argv[1].startswith('-') \
        else Path(get_meta_db_path())
    print('DB: %s' % db)
    if '--verify' in sys.argv:
        sys.exit(0 if verify(db) else 1)
    if '--rollback' in sys.argv:
        sys.exit(0 if rollback(db) else 1)
    if not migrate(db):
        sys.exit(1)
    sys.exit(0 if verify(db) else 1)
