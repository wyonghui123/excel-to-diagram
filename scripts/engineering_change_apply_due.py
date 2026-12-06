# -*- coding: utf-8 -*-
"""G4 工程变更单：生效日批量应用（P2-1）

由外部计划任务每日调用（建议 00:10），拾取 `approved` 且勾选「到期自动应用」
的单，在生效日到达后逐条应用。

依据: docs/specs/spec-project-g4-engineering-bom-2026-11-03.md §9.4.3

用法:
    python scripts/engineering_change_apply_due.py --dry-run
    python scripts/engineering_change_apply_due.py --as-of 2026-12-06
    python scripts/engineering_change_apply_due.py --json

退出码:
    0  执行完成且无失败
    1  有单条失败（其余候选已继续处理）
    2  参数 / 运行环境错误
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _print_human(result):
    print('[apply_due] as_of=%s dry_run=%s scanned=%s'
          % (result.get('as_of'), result.get('dry_run'), result.get('scanned')))
    if result.get('dry_run'):
        for row in result.get('would_apply') or []:
            print('  WOULD APPLY id=%s change_no=%s effective_date=%s'
                  % (row.get('id'), row.get('change_no'),
                     row.get('effective_date')))
    for row in result.get('applied') or []:
        print('  APPLIED id=%s change_no=%s lines=%s'
              % (row.get('id'), row.get('change_no'),
                 row.get('applied_lines')))
    for row in result.get('skipped') or []:
        print('  SKIP    id=%s change_no=%s reason=%s'
              % (row.get('id'), row.get('change_no'), row.get('reason')))
    for row in result.get('failed') or []:
        print('  FAILED  id=%s change_no=%s rule=%s message=%s'
              % (row.get('id'), row.get('change_no'), row.get('rule'),
                 row.get('message')))
    print('summary: applied=%d skipped=%d failed=%d'
          % (len(result.get('applied') or []), len(result.get('skipped') or []),
             len(result.get('failed') or [])))


def main(argv=None):
    parser = argparse.ArgumentParser(
        description='工程变更单到期自动应用（opt-in，幂等）')
    parser.add_argument('--as-of', dest='as_of', default=None,
                        help='基准日 YYYY-MM-DD（默认今天）')
    parser.add_argument('--limit', type=int, default=None,
                        help='单次最多处理条数（默认 200）')
    parser.add_argument('--dry-run', action='store_true',
                        help='只列出候选，不写库')
    parser.add_argument('--allow-backdated', action='store_true',
                        help='允许应用生效日早于基准日的单')
    parser.add_argument('--json', action='store_true', help='输出 JSON')
    args = parser.parse_args(argv)

    from meta.services.engineering_change_service import (
        DEFAULT_DUE_LIMIT, create_service,
    )

    try:
        service = create_service()
        result = service.apply_due(
            as_of=args.as_of,
            limit=args.limit or DEFAULT_DUE_LIMIT,
            allow_backdated=args.allow_backdated,
            dry_run=args.dry_run,
        )
    except Exception as error:  # noqa: BLE001 - CLI 顶层错误退出码 2
        print('[apply_due] ERROR: %s' % error, file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        _print_human(result)
    return 1 if result.get('failed') else 0


if __name__ == '__main__':
    sys.exit(main())