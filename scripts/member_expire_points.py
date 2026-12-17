# -*- coding: utf-8 -*-
"""MP-T9 会员积分过期任务 CLI（薄封装，业务逻辑在 MemberGrowthService.expire_points）。

用法:
    python scripts/member_expire_points.py --dry-run --json
    python scripts/member_expire_points.py --moment "2026-12-31 23:59:59"
    python scripts/member_expire_points.py --batch-size 200 --max-expire 500

调度建议: 外部计划任务每日 02:00 (Asia/Shanghai) 执行一次；重复执行安全（幂等）。
退出码: 0 成功无失败条目；1 执行异常或存在 failed 条目。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def _build_ds():
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    return get_data_source('sqlite', database=get_meta_db_path())


def run(argv=None) -> int:
    parser = argparse.ArgumentParser(description='会员积分过期任务')
    parser.add_argument('--moment', default=None,
                        help='过期判定时刻（默认当前时间）')
    parser.add_argument('--batch-size', type=int, default=200)
    parser.add_argument('--max-expire', type=int, default=None)
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--cursor', default=None)
    parser.add_argument('--actor', default='cli:member_expire_points')
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args(argv)

    try:
        from meta.services.member_growth_service import MemberGrowthService
        service = MemberGrowthService(_build_ds())
        result = service.expire_points(
            args.moment, actor=args.actor,
            batch_size=args.batch_size,
            max_expire=args.max_expire,
            dry_run=args.dry_run,
            cursor=args.cursor)
    except Exception as exc:  # noqa: BLE001
        if args.json:
            print(json.dumps({
                'success': False,
                'error': '%s: %s' % (type(exc).__name__, exc),
            }, ensure_ascii=False))
        else:
            print('执行失败: %s: %s' % (type(exc).__name__, exc))
        return 1

    if args.json:
        print(json.dumps(result, ensure_ascii=False, default=str))
    else:
        print('scanned=%s expired=%s points=%s skipped_inactive=%s failed=%s '
              'finished=%s dry_run=%s' % (
                  result.get('scanned'), result.get('expired_count'),
                  result.get('total_points_expired'),
                  result.get('skipped_inactive'), len(result.get('failed') or []),
                  result.get('finished'), result.get('dry_run')))
    if result.get('failed'):
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(run())
