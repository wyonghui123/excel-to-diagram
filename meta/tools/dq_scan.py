# -*- coding: utf-8 -*-
"""DQ 扫描 CLI（MDM-P1 / FR-6）。

用法：
    python -m meta.tools.dq_scan --object party
    python -m meta.tools.dq_scan --rule-id party_name_required

只读：报告写 ``meta/exports/dq/``，不落表。
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import sys
from pathlib import Path

from meta.core.data_quality import DqRuleError, scan_data_quality


def _ensure_registry() -> None:
    """独立 CLI 进程需要先加载平台 schema，否则对象无法解析。"""
    from meta.core.models import registry

    if registry.get('party') is not None:
        return

    from meta.core.yaml_loader import register_from_directory

    schemas_dir = Path(__file__).resolve().parents[1] / 'schemas'
    # schema 加载的日志统一吞掉，保证 stdout 只有 JSON 报告。
    with contextlib.redirect_stdout(io.StringIO()), \
            contextlib.redirect_stderr(io.StringIO()):
        register_from_directory(str(schemas_dir))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description='只读执行 DQ 规则并输出报告')
    parser.add_argument('--object', dest='object_type', default=None,
                        help='只扫描指定对象（object_type）')
    parser.add_argument('--rule-id', dest='rule_id', default=None,
                        help='只执行指定规则 id')
    parser.add_argument('--rules-dir', dest='rules_dir', default=None,
                        help='规则目录（默认 meta/quality/rules）')
    parser.add_argument('--output-dir', dest='output_dir', default=None,
                        help='报告目录（默认 meta/exports/dq）')
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    _ensure_registry()
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            report = scan_data_quality(
                args.object_type,
                args.rule_id,
                rules_dir=args.rules_dir,
                output_dir=args.output_dir,
            )
    except DqRuleError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    print(json.dumps(report.as_dict(), ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
