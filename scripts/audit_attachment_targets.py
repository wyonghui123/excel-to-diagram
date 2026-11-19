"""[M1-04] 附件目标白名单盘点：存量挂接 vs BO YAML 声明。

用途（spec §6.5.5 第 4 步）：
  在把 `ATTACHMENT_TARGET_STRICT` 从 0 切到 1 之前，先确认「哪些 target_type
  有存量数据但未在 BO YAML 声明 `attachment.enabled: true`」。这些目标在 strict
  模式下会被拒绝，属于**必须回填声明**的清单。

用法：
    python scripts/audit_attachment_targets.py            # 人类可读报告
    python scripts/audit_attachment_targets.py --json     # 机器可读
退出码：
    0 = 全部存量目标均已声明（可切 strict）
    1 = 存在未声明的存量目标（禁止切 strict）
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)


def _load_registry():
    from meta.core.models import registry
    from meta.core.yaml_loader import get_yaml_schema_dir, register_from_directory

    if not registry.get_all():
        register_from_directory(get_yaml_schema_dir())
    return registry.get_all()


def _query_counts():
    from meta.core.db_path import get_meta_db_path

    path = get_meta_db_path()
    if not os.path.exists(path):
        return path, {}
    conn = sqlite3.connect('file:%s?mode=ro' % path.replace('\\', '/'), uri=True)
    try:
        rows = conn.execute(
            "SELECT target_type, COUNT(*) FROM attachment_links "
            "WHERE status = 'active' GROUP BY target_type ORDER BY 2 DESC"
        ).fetchall()
    except sqlite3.Error:
        rows = []
    finally:
        conn.close()
    return path, {str(t): int(c) for t, c in rows}


def build_report():
    objects = _load_registry()
    declared = {
        bo_id for bo_id, obj in objects.items()
        if getattr(obj, 'attachment_enabled', False)
    }
    db_path, counts = _query_counts()
    rows = []
    for target_type, links in counts.items():
        rows.append({
            'target_type': target_type,
            'active_links': links,
            'declared': target_type in declared,
            'known_bo': target_type in objects,
        })
    missing = [r for r in rows if not r['declared']]
    return {
        'db_path': db_path,
        'declared_count': len(declared),
        'declared': sorted(declared),
        'targets': rows,
        'missing': missing,
        'can_strict': not missing,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description='附件目标白名单盘点（M1-04）')
    parser.add_argument('--json', action='store_true', help='输出 JSON')
    args = parser.parse_args()

    report = build_report()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report['can_strict'] else 1

    print('DB: %s' % report['db_path'])
    print('已声明 attachment.enabled 的 BO: %d 个' % report['declared_count'])
    print('')
    if not report['targets']:
        print('（无存量附件挂接记录）')
    else:
        print('%-28s %8s %8s %8s' % ('target_type', 'active', 'declared', 'known_bo'))
        for row in report['targets']:
            print('%-28s %8d %8s %8s' % (
                row['target_type'], row['active_links'],
                'Y' if row['declared'] else 'N',
                'Y' if row['known_bo'] else 'N',
            ))
    print('')
    if report['can_strict']:
        print('OK：所有存量目标均已声明，可切 ATTACHMENT_TARGET_STRICT=1')
        return 0
    print('BLOCKED：以下目标有存量数据但未声明，切 strict 会导致其附件不可见/不可挂：')
    for row in report['missing']:
        print('  - %s（%d 条）' % (row['target_type'], row['active_links']))
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
