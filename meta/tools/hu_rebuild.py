# -*- coding: utf-8 -*-
"""HU 投影重建 CLI（FR-024 / IF-002）。

用法（repo 根目录）::

    python -m meta.tools.hu_rebuild --dry-run
    python -m meta.tools.hu_rebuild --org 1 --dry-run --json
    python -m meta.tools.hu_rebuild --hu 12
    python -m meta.tools.hu_rebuild --db meta/architecture.db --org 1

说明:
- 默认只读重放并输出差异；加 `--dry-run` 同样只报差异，差异为 0 时退出码 0。
- 不带 `--dry-run` 时落库修复（status/parent/root/location + 结构内容行）。
- `--hu` 与 `--org` 互斥；都不传表示全量。
"""

import argparse
import json
import sys

from meta.core.datasource import get_data_source
from meta.services.hu_projection_service import HuProjectionService


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description='HU 投影重建（事件重放）')
    parser.add_argument('--db', default=None, help='SQLite 数据库路径（默认平台库）')
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument('--hu', type=int, default=None, help='只重建指定容器 id')
    scope.add_argument('--org', type=int, default=None, help='只重建指定组织')
    parser.add_argument('--dry-run', action='store_true', help='只输出差异，不落库')
    parser.add_argument('--json', action='store_true', help='JSON 输出')
    return parser


def main(argv=None) -> int:
    args = _build_parser().parse_args(argv)
    if args.db:
        ds = get_data_source('sqlite', database=args.db)
    else:
        from meta.core.db_path import get_meta_db_path
        ds = get_data_source('sqlite', database=get_meta_db_path())
    result = HuProjectionService(ds).rebuild_hu_projection(
        hu_id=args.hu, org_id=args.org, dry_run=bool(args.dry_run))

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    else:
        print('=== HU 投影重建 ===')
        print('检查容器: %d，存在差异: %d'
              % (result['checked'], result['different']))
        if args.dry_run:
            for diff in result['diffs']:
                print('  [DIFF] hu=%s(%s) %s: %r -> %r'
                      % (diff['hu_id'], diff['hu_no'], diff['field'],
                         diff['current'], diff['expected']))
        else:
            print('更新容器: %d，补齐内容行: %d'
                  % (result['updated'], result['inserted']))
    if args.dry_run and result['different']:
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())