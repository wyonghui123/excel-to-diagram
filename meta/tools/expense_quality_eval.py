# -*- coding: utf-8 -*-
"""费控质量评估 CLI（EX-08）：全部指标从事实表实时读取，不建计数器表。

事实表: expense_claims / expense_compliance_findings /
        expense_document_verifications / audit_logs(automation decisions)。

用法:
    python meta/tools/expense_quality_eval.py --db <db>
"""
from __future__ import annotations

import argparse
import json
import os
from typing import Any, Dict, List

os.environ.setdefault('ALLOW_RAW_SQL', '1')


def evaluate_quality(ds) -> Dict[str, Any]:
    from meta.services.expense_common import fetch_all, table_exists
    from meta.services.expense_verification_metrics_service import (
        compute_verification_metrics,
    )
    result: Dict[str, Any] = {}
    if table_exists(ds, 'expense_claims'):
        rows = fetch_all(ds, 'SELECT status, audit_required FROM expense_claims',
                         [], 'expense_claims')
        by_status: Dict[str, int] = {}
        for row in rows:
            status = str(row.get('status') or 'unknown')
            by_status[status] = by_status.get(status, 0) + 1
        result['claims'] = {'total': len(rows), 'by_status': by_status}
    if table_exists(ds, 'expense_compliance_findings'):
        findings = fetch_all(
            ds, 'SELECT status, severity, source FROM expense_compliance_findings',
            [], 'expense_compliance_findings')
        open_count = sum(1 for f in findings if f.get('status') == 'open')
        waived = sum(1 for f in findings if f.get('status') == 'waived')
        resolved = sum(1 for f in findings
                       if f.get('status') in ('resolved', 'waived', 'closed'))
        ai_sourced = sum(1 for f in findings if f.get('source') == 'ai')
        result['findings'] = {
            'total': len(findings),
            'open': open_count,
            'waived': waived,
            'resolved': resolved,
            'resolution_rate': round(resolved / len(findings), 4) if findings else 0.0,
            'ai_sourced': ai_sourced,
        }
    result['verification'] = compute_verification_metrics(ds)
    if table_exists(ds, 'audit_logs'):
        rows = fetch_all(
            ds,
            "SELECT action, COUNT(1) AS cnt FROM audit_logs "
            "WHERE object_type = 'expense_claim' AND log_category = 'business' "
            "GROUP BY action", [], 'audit_logs')
        result['claim_actions'] = {str(r.get('action')): int(r.get('cnt') or 0)
                                   for r in rows}
    return result


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--db', required=True)
    args = parser.parse_args(argv)
    from meta.core.sql_adapters import SQLiteAdapter
    ds = SQLiteAdapter()
    ds.connect(path=args.db)
    print(json.dumps(evaluate_quality(ds), ensure_ascii=False, indent=2,
                     default=str))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
