# -*- coding: utf-8 -*-
"""费控投影巡检工具（EX-04）：只调用投影服务，不重复实现计算。

用法:
    python meta/tools/expense_projection_check.py --db <db> --mode verify [--claim-id N]
    python meta/tools/expense_projection_check.py --db <db> --mode rebuild [--claim-id N]

verify: 无差异返回 0，有差异打印 JSON 并返回 1。
rebuild: 事务内重建后复验，仍有差异返回 1。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, Dict, List

os.environ.setdefault('ALLOW_RAW_SQL', '1')


def _adapter(db_path: str):
    from meta.core.sql_adapters import SQLiteAdapter
    adapter = SQLiteAdapter()
    adapter.connect(path=db_path)
    return adapter


def _claim_ids(ds) -> List[int]:
    rows = ds.execute('SELECT id FROM expense_claims ORDER BY id').fetchall()
    return [int(row[0]) for row in rows]


def run(mode: str, db_path: str, claim_id: Any = None,
        ds: Any = None) -> Dict[str, Any]:
    from meta.services.expense_projection_service import (
        rebuild_claim_projections,
        verify_claim_projections,
    )
    if ds is None:
        ds = _adapter(db_path)
    ids = [int(claim_id)] if claim_id not in (None, '') else _claim_ids(ds)
    diffs: List[Dict[str, Any]] = []
    for cid in ids:
        if mode == 'rebuild':
            with ds.transaction():
                rebuild_claim_projections(ds, cid)
            diffs.extend(verify_claim_projections(ds, cid))
        else:
            diffs.extend(verify_claim_projections(ds, cid))
    return {'mode': mode, 'claims': len(ids), 'diff_count': len(diffs),
            'diffs': diffs}


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--db', required=True)
    parser.add_argument('--mode', choices=('verify', 'rebuild'), default='verify')
    parser.add_argument('--claim-id', type=int, default=None)
    args = parser.parse_args(argv)
    result = run(args.mode, args.db, args.claim_id)
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return 1 if result['diff_count'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
