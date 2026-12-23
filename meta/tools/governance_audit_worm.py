# -*- coding: utf-8 -*-
"""治理审计关键表 append-only / WORM 运维 CLI（L23 23.19）。

用法::

    python -m meta.tools.governance_audit_worm --verify --json
    python -m meta.tools.governance_audit_worm --ensure-triggers --json
    python -m meta.tools.governance_audit_worm --archive --json
    python -m meta.tools.governance_audit_worm --verify --db /tmp/meta.db

口径：
  · append-only 触发器缺失时 --verify 返回非零（fail-closed）；
  · --archive 归档到既有备份状态根目录下的 audit_archive/（只读文件 + 链式摘要），
    不新建第二套备份体系。
"""
import argparse
import json
import sys


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description='治理审计关键表 append-only / WORM')
    parser.add_argument('--db', default=None, help='SQLite 数据库路径（默认平台库）')
    parser.add_argument('--verify', action='store_true',
                        help='校验 append-only 触发器是否齐全')
    parser.add_argument('--ensure-triggers', action='store_true',
                        help='幂等安装 append-only 触发器（阻止 UPDATE/DELETE）')
    parser.add_argument('--archive', action='store_true',
                        help='归档审计关键表到只读 WORM 文件（链式摘要）')
    parser.add_argument('--archive-dir', default=None,
                        help='归档目录（默认复用既有备份状态根目录/audit_archive）')
    parser.add_argument('--environment', default='production',
                        help='环境名（用于定位既有备份状态根目录）')
    parser.add_argument('--now', default=None, help='归档时间戳（默认当前 UTC）')
    parser.add_argument('--json', action='store_true', help='JSON 输出')
    return parser


def main(argv=None) -> int:
    args = _build_parser().parse_args(argv)
    if not (args.verify or args.ensure_triggers or args.archive):
        args.verify = True

    from tools.lib import package_delivery_ops as ops

    db_path = args.db
    if not db_path:
        from meta.core.db_path import get_meta_db_path
        db_path = str(get_meta_db_path())

    result = {}
    ok = True
    if args.ensure_triggers:
        result['ensure_triggers'] = ops.ensure_append_only_triggers(db_path)
        ok = ok and bool(result['ensure_triggers'].get('ok'))
    if args.verify:
        result['verify'] = ops.append_only_triggers_report(db_path)
        ok = ok and bool(result['verify'].get('ok'))
    if args.archive:
        archived = ops.archive_append_only_ledgers(
            db_path, archive_dir=args.archive_dir,
            environment=args.environment, now=args.now)
        result['archive'] = archived
        ok = ok and bool(archived.get('ok'))
    result['ok'] = ok

    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        print('[governance_audit_worm] ok=%s' % ok)
    return 0 if ok else 2


if __name__ == '__main__':
    sys.exit(main())
