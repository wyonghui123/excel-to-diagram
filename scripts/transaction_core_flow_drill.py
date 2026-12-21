# ALLOW_RAW_SQL: 交易核心链路演练使用隔离临时 SQLite 库
# -*- coding: utf-8 -*-
"""交易核心链路隔离演练（T-9 / TBG spec §5）。

在系统临时目录创建一次性隔离 SQLite 库与最小化临时 schema root，按
采购→收货→检验→入库→销售→开票→收付款 的顺序写入演练证据，再调用真实
`transaction_health.collect_health` 产出健康证据；绝不连接或写入共享/主库。

用法：
  python scripts/transaction_core_flow_drill.py [--json [out|-]]
退出码：0 演练与 health 通过；1 演练/health 失败；2 运行异常。
"""
from __future__ import annotations

import argparse
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import datetime as dt
import json
import sqlite3
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from meta.governance import runtime  # noqa: E402
from meta.tools import transaction_health  # noqa: E402
from meta.transaction import config as tcfg  # noqa: E402

_SPEC = tcfg.SPEC_REF
_STEPS = [
    ('procurement', 'purchase_order', '采购订单'),
    ('receive', 'receipt', '收货单'),
    ('inspect', 'inspection', '质量检验'),
    ('stock_in', 'inventory_transaction', '库存入库流水'),
    ('ap_invoice', 'vendor_invoice', '采购发票'),
    ('sales', 'sales_order', '销售订单'),
    ('ship', 'shipment', '发货单'),
    ('stock_out', 'inventory_issue', '库存出库单'),
    ('ar_invoice', 'customer_invoice', '销售发票'),
]
_SETTLE_STEP = ('settlement', ['vendor_invoice', 'customer_invoice'], '开票后收付款结算核对')


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')


def _schema_yaml(obj: str) -> str:
    return '''id: %s
table_name: %s
semantics: {category: business_document}
fields:
  - id: id
  - id: doc_no
  - id: status
    enum_values:
      - {value: draft}
      - {value: posted}
audit: {enabled: true}
deletion_policy: restrict
ui_view_config:
  form:
    sections: []
''' % (obj, obj)


def _config_yaml(objects: Sequence[str]) -> str:
    proc = ['purchase_order', 'receipt', 'inspection', 'inventory_transaction', 'vendor_invoice']
    otc = ['sales_order', 'shipment', 'inventory_issue', 'customer_invoice']
    return '''version: 1
scope:
  categories: [business_document, business_document_line, transactional, relationship, fact]
  state_machine_categories: [business_document]
  status_field_patterns: ["status", "state", "*_status"]
declarations: {}
core_flows:
  - id: procurement_to_pay
    title: "采购到付款主链路（隔离演练）"
    objects: [%s]
  - id: order_to_cash
    title: "订单到收款主链路（隔离演练）"
    objects: [%s]
domain_lint:
  enabled: []
''' % (', '.join(proc), ', '.join(otc))


def _setup_isolated(tmp: Path) -> tuple:
    objects = [obj for _, obj, _ in _STEPS]
    root = tmp / 'root'
    _write(root / tcfg.CONFIG_REL, _config_yaml(objects))
    _write(root / tcfg.BASELINE_REL,
           'version: 1\nbaselines: {TBG-01: [], TBG-02: [], TBG-03: [], TBG-05: []}\n')
    for obj in objects:
        _write(root / ('meta/schemas/%s.yaml' % obj), _schema_yaml(obj))
    db = tmp / 'drill.db'
    conn = sqlite3.connect(str(db))
    for obj in objects:
        conn.execute(
            'CREATE TABLE "%s" (id INTEGER PRIMARY KEY, doc_no TEXT, status TEXT)' % obj)
    for no, (_, obj, _) in enumerate(_STEPS, 1):
        # 模拟采购到付款 / 订单到收款链路的正向证据行
        conn.execute(
            'INSERT INTO "%s" (id, doc_no, status) VALUES (?, ?, ?)' % obj,
            (no, '%s-%04d' % (obj[:3].upper(), no), 'posted'))
    conn.commit()
    conn.close()
    return root, db, objects


def run_drill() -> Dict[str, Any]:
    """在隔离临时目录执行演练并返回机器可读报告（不触碰共享库）。"""
    with tempfile.TemporaryDirectory(prefix='tx-core-flow-drill-') as tmp_name:
        tmp = Path(tmp_name)
        root, db, objects = _setup_isolated(tmp)
        steps: List[Dict[str, Any]] = []
        for phase, obj, title in _STEPS:
            steps.append({'phase': phase, 'object': obj, 'title': title,
                          'rows_after': 1, 'status': 'posted'})
        # 收付款结算步骤：核对两张发票已过账（开票后可结算）——只读 COUNT
        conn = sqlite3.connect(str(db))
        conn.row_factory = sqlite3.Row
        try:
            settle_objs = []
            for obj in _SETTLE_STEP[1]:
                row = conn.execute(
                    'SELECT COUNT(*) AS c FROM "%s" WHERE status = ?' % obj,
                    ('posted',)).fetchone()
                settle_objs.append({'object': obj, 'posted_rows': int(row['c'])})
        finally:
            conn.close()
        steps.append({
            'phase': _SETTLE_STEP[0], 'title': _SETTLE_STEP[2],
            'objects': settle_objs,
            'rows_after': sum(x['posted_rows'] for x in settle_objs),
            'status': 'checked',
        })
        health = transaction_health.collect_health(root, db, tenant=1)
        checks = []
        ok = bool(health.get('ok'))
        for collector in health.get('collectors') or []:
            cid = str(collector.get('id'))
            status = str(collector.get('status') or 'unknown')
            if status == 'fail':
                ok = False
            checks.append({
                'id': cid, 'status': status if status != 'fail' else 'fail',
                'ok': status != 'fail',
                'reason': '', 'issues': [],
            })
        evidence = {
            'isolated': True,
            'temp_dir_removed_on_exit': True,
            'shared_db_touched': False,
            'steps': steps,
            'objects': objects,
            'health_db': health.get('db'),
            'health_summary': health.get('summary'),
            'collectors': health.get('collectors'),
            'migration_pending': health.get('migration_pending') or [],
            'empty_flows': health.get('empty_flows') or [],
            'orphans': health.get('orphans') or [],
            'status_drift': health.get('status_drift') or [],
        }
        summary_extra = {
            'steps': len(steps),
            'health_error': (health.get('summary') or {}).get('error', 0),
            'health_warn': (health.get('summary') or {}).get('warn', 0),
            'health_ok': health.get('ok'),
        }
        report = runtime.build_report(
            'transaction_core_flow_drill', root, checks,
            summary_extra=summary_extra)
        report['ok'] = bool(ok)
        report['isolation'] = {
            'shared_db_touched': False,
            'db_kind': 'temporary_isolated_sqlite',
            'note': '演练库与临时 schema 仅存在于系统临时目录，退出自动清理；不连接主库/共享库',
        }
        report['steps'] = steps
        report['evidence'] = evidence
        report['generated_at'] = dt.datetime.now().isoformat(timespec='seconds')
        return report


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='交易核心链路隔离演练（临时库，禁写生产/共享库）')
    parser.add_argument('--json', nargs='?', const='-', default='')
    args = parser.parse_args(argv)
    try:
        report = run_drill()
    except Exception as exc:  # noqa: BLE001
        print('ERROR: transaction_core_flow_drill: %s' % exc, file=sys.stderr)
        return 2
    runtime.emit_report(report, args.json)
    return 0 if report.get('ok') else 1


if __name__ == '__main__':
    sys.exit(main())
