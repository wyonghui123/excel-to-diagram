# -*- coding: utf-8 -*-
"""履约只读聚合巡检 CLI（spec-oms-generic-fulfillment-execution §13.8.2 P6）。

用法：
    python meta/tools/fulfillment_reconcile.py --db data/app.db
    python meta/tools/fulfillment_reconcile.py --db data/app.db --org 1 --json --strict
    python meta/tools/fulfillment_reconcile.py --db data/app.db --check C1,C5,C10
    python meta/tools/fulfillment_reconcile.py --db data/app.db --include-p7

退出码：
    0  无漂移（skipped 不算失败；--strict 下 skipped 视为失败）
    1  存在漂移 / 扫描异常
    2  环境错误（库文件不存在 / 无法打开）
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import List, Optional

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from meta.core.fulfillment_reconcile import CHECK_ORDER, run  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description='履约 C1–C24 只读聚合巡检')
    parser.add_argument('--db', required=True, help='平台库文件路径')
    parser.add_argument('--org', type=int, default=None,
                        help='按销售组织过滤（销售侧检查；采购 / 工时检查不适用）')
    parser.add_argument('--page-size', type=int, default=500,
                        help='分页大小（默认 500）')
    parser.add_argument('--check', default=None,
                        help='只跑指定编号，逗号分隔，如 C1,C5,C10（默认全部 C1–C24）')
    parser.add_argument('--include-p7', action='store_true',
                        help='开启 C20 外部工时汇总对账（C21 默认启用，不受此开关控制）')
    parser.add_argument('--json', action='store_true', help='输出机读 JSON')
    parser.add_argument('--strict', action='store_true',
                        help='存在漂移 / 异常 / skipped 时退出码 1')
    return parser


def _parse_checks(raw: Optional[str]) -> Optional[List[str]]:
    if not raw:
        return None
    items = [item.strip().upper() for item in raw.split(',') if item.strip()]
    unknown = [item for item in items if item not in CHECK_ORDER]
    if unknown:
        raise ValueError('未知巡检编号：%s' % ','.join(unknown))
    return items


def _print_human(report) -> None:
    print('=== 履约只读聚合巡检（C1–C24） ===')
    for item in report.checks:
        line = '[{0}] {1} {2}'.format(item.check_id, item.status.upper(),
                                      item.title)
        if item.note:
            line += ' — {0}'.format(item.note)
        print(line)
        for finding in item.findings:
            ref = (finding.get('row_id') or finding.get('line_id')
                   or finding.get('order_line_id')
                   or finding.get('schedule_id')
                   or finding.get('task_id') or finding.get('target_id')
                   or finding.get('invoice_id') or finding.get('timesheet_id')
                   or finding.get('purchase_order_line_id') or '-')
            detail = {key: value for key, value in finding.items()
                      if key not in ('check_id', 'row_id', 'line_id')}
            print('    [{0}] {1}'.format(ref, json.dumps(
                detail, ensure_ascii=False, sort_keys=True)))
    print('-- 汇总：checks={0} drift={1} failed={2}'.format(
        len(report.checks), report.drift_count,
        ','.join(report.failed_checks) or '-'))


def _pickup_rollup_spec(ds):
    """C5 派生规格来源：由工具层注入（core 不反向依赖服务层）。"""
    from meta.services.pickup_service import PickupService
    return PickupService(ds)._rollup_spec()


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)

    if not os.path.isfile(args.db):
        # 防 SQLite 连接时静默新建空库 → 误报无发现
        print('[ERROR] 库文件不存在: {0}'.format(args.db), file=sys.stderr)
        return 2

    try:
        check_ids = _parse_checks(args.check)
        from meta.core.datasource import get_data_source
        ds = get_data_source('sqlite', database=args.db)
        report = run(ds, org=args.org, page_size=args.page_size,
                     include_p7=args.include_p7, check_ids=check_ids,
                     rollup_spec_provider=_pickup_rollup_spec)
    except Exception as exc:  # noqa: BLE001 —— 库不可读 / 参数非法 / 注入异常
        print('[ERROR] 巡检失败: {0}'.format(exc), file=sys.stderr)
        return 2

    payload = report.to_dict()
    payload['db'] = args.db
    payload['include_p7'] = bool(args.include_p7)
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        _print_human(report)

    if report.failed_checks:
        return 1
    if args.strict and any(item.status == 'skipped' for item in report.checks):
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())