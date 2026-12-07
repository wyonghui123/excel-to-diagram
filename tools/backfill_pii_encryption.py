# -*- coding: utf-8 -*-
"""PII 存量加密回填脚本（AC11 / §10.2）。

扫描 ``*_encrypted`` 列中非空且不以 ``enc:`` 开头的历史明文，按批（默认 500）
加密写回，并派生检索哈希与末四位。可重复执行：已加密行会被跳过（幂等）。

用法：
    python tools/backfill_pii_encryption.py --dry-run
    python tools/backfill_pii_encryption.py
    python tools/backfill_pii_encryption.py --table person_bank_accounts --batch 500
    python tools/backfill_pii_encryption.py --db meta/architecture.db
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def resolve_db_path(explicit: str) -> str:
    if explicit:
        return explicit
    from meta.core.sql_config import DatabaseConfig

    return DatabaseConfig.from_env().db_path


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='PII 存量加密回填')
    parser.add_argument('--db', default='', help='SQLite 库路径（默认取环境配置）')
    parser.add_argument('--table', default='', help='只回填指定表')
    parser.add_argument('--batch', type=int, default=500, help='单批行数（上限 500）')
    parser.add_argument('--dry-run', action='store_true', help='只统计不写回')
    args = parser.parse_args(argv)

    from meta.core.datasource import get_data_source
    from meta.core.yaml_loader import get_yaml_schema_dir, register_from_directory
    from meta.services.pii_backfill_service import backfill_all

    register_from_directory(get_yaml_schema_dir())
    ds = get_data_source('sqlite', database=resolve_db_path(args.db))
    summary = backfill_all(
        ds, batch_size=args.batch, table=args.table or None,
        dry_run=args.dry_run)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())