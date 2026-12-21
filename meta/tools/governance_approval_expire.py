# -*- coding: utf-8 -*-
"""治理审批过期批量处置 CLI（L23 23.17，供 cron / 运维调度）。

用法::

    python -m meta.tools.governance_approval_expire
    python -m meta.tools.governance_approval_expire --now "2099-01-01T00:00:00+00:00" --json
    python -m meta.tools.governance_approval_expire --db /tmp/meta.db --tenant-id 101 --env production

口径：只把 pending 且 expires_at 已过的审批单转 expired（幂等）；失败输出告警形状
并返回非零退出码，便于调度器告警。
"""
import argparse
import json
import sys


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description='批量处置已过期的待审批单')
    parser.add_argument('--now', default=None,
                        help='按指定时点判断过期（默认当前时间）')
    parser.add_argument('--db', default=None, help='SQLite 数据库路径（默认平台库）')
    parser.add_argument('--tenant-id', type=int, default=None,
                        help='仅处置指定租户的审批单')
    parser.add_argument('--env', default=None, help='仅处置指定环境的审批单')
    parser.add_argument('--json', action='store_true', help='JSON 输出')
    return parser


def main(argv=None) -> int:
    args = _build_parser().parse_args(argv)

    from meta.core.datasource import get_data_source
    from meta.services.approval_service import ApprovalService

    if args.db:
        ds = get_data_source('sqlite', database=args.db)
    else:
        from meta.core.db_path import get_meta_db_path
        ds = get_data_source('sqlite', database=get_meta_db_path())

    result = ApprovalService(ds).run_expire_stale(
        now=args.now, tenant_id=args.tenant_id, env=args.env)
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        print('[governance_approval_expire] ok=%s expired=%s ids=%s' % (
            result.get('ok'), result.get('expired_count'),
            result.get('expired_ids')))
    return 0 if result.get('ok') else 2


if __name__ == '__main__':
    sys.exit(main())
