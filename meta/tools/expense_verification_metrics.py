# -*- coding: utf-8 -*-
"""票据验真质量指标 CLI（EX-08，只读事实表）。

用法:
    python meta/tools/expense_verification_metrics.py --db <db> [--provider P]
"""
from __future__ import annotations

import argparse
import json
import os
from typing import List

os.environ.setdefault('ALLOW_RAW_SQL', '1')


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--db', required=True)
    parser.add_argument('--provider', default=None)
    parser.add_argument('--date-from', default=None)
    parser.add_argument('--date-to', default=None)
    args = parser.parse_args(argv)
    from meta.core.sql_adapters import SQLiteAdapter
    from meta.services.expense_verification_metrics_service import (
        compute_verification_metrics,
    )
    ds = SQLiteAdapter()
    ds.connect(path=args.db)
    result = compute_verification_metrics(
        ds, provider=args.provider, date_from=args.date_from,
        date_to=args.date_to)
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
