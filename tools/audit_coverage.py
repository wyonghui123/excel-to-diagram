# -*- coding: utf-8 -*-
"""租户表审计覆盖率（AUDIT 前置，迁移增量依赖）。

背景：拆租户的增量追平依赖 ``audit_logs``，未接入审计的租户表在搬迁期间
的变更不可见。本脚本统计并可选补齐 ``audit:`` 声明。

用法：
    python tools/audit_coverage.py            # 只报告
    python tools/audit_coverage.py --fix      # 为缺失的 schema 追加标准 audit 块
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_DIR = ROOT / 'meta' / 'schemas'
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

BLOCK = """audit:
  enabled: true
  create:
    enabled: true
    fields: all
  update:
    enabled: true
    fields: changed_only
"""

# 只追加不更新的表用 id/rowid 水位线即可；视图无法审计。
APPEND_ONLY = {
    'audit_logs', 'change_events', 'inventory_transactions', 'serial_transactions',
    'hu_transactions', 'print_runs', 'task_events', 'import_staging_rows',
}


def needs_audit(table: str) -> bool:
    return not (table.startswith('v_') or table.endswith('_view') or table in APPEND_ONLY)


def load():
    rows = []
    for path in sorted(SCHEMA_DIR.glob('*.yaml')):
        text = path.read_text(encoding='utf-8')
        try:
            doc = yaml.safe_load(text)
        except Exception as e:  # noqa: BLE001 - 损坏文件单独报告
            rows.append((path, None, 'yaml-error: %s' % e))
            continue
        if not isinstance(doc, dict) or not doc.get('table_name'):
            continue
        audit = doc.get('audit')
        if isinstance(audit, dict):
            status = 'enabled' if audit.get('enabled', True) else 'disabled'
        elif audit is None:
            status = 'missing'
        else:
            status = 'malformed'
        rows.append((path, doc['table_name'], status))
    return rows


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--fix', action='store_true')
    parser.add_argument('--tenant-only', action='store_true', default=True)
    args = parser.parse_args()

    from meta.core.tenancy import is_tenant_scoped

    rows = load()
    missing = [
        r for r in rows
        if r[2] == 'missing' and is_tenant_scoped(r[1]) and needs_audit(r[1])
    ]
    exempted = [r for r in rows if r[2] == 'missing' and is_tenant_scoped(r[1]) and not needs_audit(r[1])]
    other = [r for r in rows if r[2] in ('disabled', 'malformed') or r[2].startswith('yaml-error')]

    print('[audit_coverage] schemas=%d tenant_missing=%d append_only_or_view=%d other=%d'
          % (len(rows), len(missing), len(exempted), len(other)))
    for path, table, _ in missing[:20]:
        print('  missing: %s (%s)' % (path.name, table))
    for path, table, status in other[:10]:
        print('  %s: %s (%s)' % (status, path.name, table))

    if args.fix and missing:
        for path, _table, _status in missing:
            text = path.read_text(encoding='utf-8')
            if not text.endswith('\n'):
                text += '\n'
            path.write_text(text + BLOCK, encoding='utf-8')
        print('[audit_coverage] fixed=%d' % len(missing))
    return 0


if __name__ == '__main__':
    sys.exit(main())
