# -*- coding: utf-8 -*-
"""[OD-P2 2026-12-18] 组织层级运维工具：双读 parity / 回滚重建旧闭包。

用法:
  python -m meta.tools.org_hierarchy --parity [--db <sqlite>] [--hierarchy <code>] [--as-of YYYY-MM-DD]
  python -m meta.tools.org_hierarchy --rebuild-legacy [--db <sqlite>] [--as-of YYYY-MM-DD]
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from meta.services.org_hierarchy_service import OrgHierarchyService  # noqa: E402


def _default_db() -> Path:
    from meta.core.backend_contracts import BACKEND_SQLITE, get_profile
    env_constants = get_profile(BACKEND_SQLITE).env_constants
    env = (
        os.environ.get(env_constants['sqlite_path_alias'])
        or os.environ.get('DATABASE_PATH')
    )
    if env:
        return Path(env)
    from meta.core.db_path import get_meta_db_path
    resolved = Path(get_meta_db_path())
    if resolved.exists():
        return resolved
    for candidate in (ROOT / 'architecture.db',):
        if candidate.exists():
            return candidate
    return resolved


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='组织层级 parity / 回滚重建工具')
    parser.add_argument('--db', default=None, help='SQLite DB 路径')
    parser.add_argument('--hierarchy', default=None, help='层级 code（parity 过滤）')
    parser.add_argument('--as-of', default=None, help='生效日 YYYY-MM-DD')
    parser.add_argument('--parity', action='store_true', help='新层级 vs 旧 parent_id 双读校验')
    parser.add_argument('--rebuild-legacy', action='store_true',
                        help='用旧 parent_id 投影重建旧 org_hierarchy（管理用途回滚）')
    parser.add_argument('--json', action='store_true', help='JSON 输出')
    args = parser.parse_args(argv)
    if not args.parity and not args.rebuild_legacy:
        parser.print_help()
        return 0
    db_path = Path(args.db) if args.db else _default_db()
    if not db_path.exists():
        print('FAIL: DB 不存在: {0}'.format(db_path))
        return 1
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        service = OrgHierarchyService(conn)
        if args.rebuild_legacy:
            count = service.rebuild_legacy_closure(as_of=args.as_of)
            conn.commit()
            if args.json:
                print(json.dumps({'rebuilt_rows': count}, ensure_ascii=False))
            else:
                print('OK: 旧 org_hierarchy 重建 {0} 行'.format(count))
            return 0
        report = service.parity_report(args.hierarchy, as_of=args.as_of)
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            print('OK: parity 通过' if report.get('ok') else
                  'FAIL: parity 差异 {0} 项'.format(len(report.get('differences') or [])))
            for item in (report.get('differences') or [])[:20]:
                print('  - {0}'.format(item))
        return 0 if report.get('ok') else 1
    finally:
        conn.close()


if __name__ == '__main__':
    sys.exit(main())
