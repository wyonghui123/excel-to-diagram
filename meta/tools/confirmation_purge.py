# -*- coding: utf-8 -*-
"""[P3-1b 2026-11-23] 确认令牌过期清理工具（供 cron / 运维调度）。

用法::

    python -m meta.tools.confirmation_purge              # 默认保留 7 天
    python -m meta.tools.confirmation_purge --keep-days 30
    python -m meta.tools.confirmation_purge --db-path /tmp/meta.db

为什么不做成 job executor：内置 dispatcher 承担的是用户发起的异步作业，
周期维护任务由外部 cron 驱动即可，避免为一条 DELETE 引入常驻注册。
"""
import argparse
import sqlite3
import sys

from meta.core.db_path import get_meta_db_path
from meta.services.confirmation_token_service import purge_expired


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='清理已过期的动作确认令牌')
    parser.add_argument('--keep-days', type=int, default=7,
                        help='过期后保留天数（默认 7，用于短期排查追溯）')
    parser.add_argument('--db-path', default=None,
                        help='meta 库路径（默认取 get_meta_db_path）')
    args = parser.parse_args(argv)

    if args.keep_days < 0:
        parser.error('--keep-days 不能为负')

    db_path = args.db_path or get_meta_db_path()
    try:
        deleted = purge_expired(keep_days=args.keep_days, db_path=db_path)
    except sqlite3.OperationalError as exc:
        print('[confirmation_purge] 失败：%s（请确认已执行 v360 迁移）' % exc)
        return 1
    print('[confirmation_purge] db=%s keep_days=%s deleted=%s'
          % (db_path, args.keep_days, deleted))
    return 0


if __name__ == '__main__':
    sys.exit(main())
