# -*- coding: utf-8 -*-
"""预留 TTL 过期释放工具（T14，供 cron / 运维调度）。

用法::

    python -m meta.tools.reservation_expire
    python -m meta.tools.reservation_expire --now "2026-12-08 00:00:00" --json
    python -m meta.tools.reservation_expire --db /tmp/meta.db

口径：只释放 `peg_type=soft` 且 `valid_to` 已过的活跃预留；重复执行幂等。
"""
import argparse
import json
import sys


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description='释放已过有效期的 soft 预留')
    parser.add_argument('--now', default=None,
                        help='按指定时点判断过期（默认当前时间）')
    parser.add_argument('--db', default=None, help='SQLite 数据库路径（默认平台库）')
    parser.add_argument('--json', action='store_true', help='JSON 输出')
    return parser


def main(argv=None) -> int:
    args = _build_parser().parse_args(argv)

    from meta.core.datasource import get_data_source
    from meta.services.inventory_reservation_service import (
        InventoryReservationService,
    )

    if args.db:
        ds = get_data_source('sqlite', database=args.db)
    else:
        from meta.core.db_path import get_meta_db_path
        ds = get_data_source('sqlite', database=get_meta_db_path())

    expired = InventoryReservationService(ds).expire_reservations(now=args.now)
    if args.json:
        print(json.dumps({'expired': expired}, ensure_ascii=False))
    else:
        print('[reservation_expire] expired=%s' % expired)
    return 0


if __name__ == '__main__':
    sys.exit(main())