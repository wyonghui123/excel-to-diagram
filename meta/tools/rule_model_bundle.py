# -*- coding: utf-8 -*-
"""规则模型 bundle CLI（spec-rule-model §13.3 / M7b）。

用法：
  python -m meta.tools.rule_model_bundle export --out bundle.json
  python -m meta.tools.rule_model_bundle validate --bundle bundle.json [--ds path]
  python -m meta.tools.rule_model_bundle import --bundle bundle.json --user u [--write-draft]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional


def _load_bundle(path: str):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def _data_source(ds_path: Optional[str] = None):
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path

    database = ds_path or str(get_meta_db_path())
    return get_data_source('sqlite', database=database)


def _print_json(payload) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True,
                     default=str))


def _cmd_export(args) -> int:
    from meta.core.rule_model_bundle import export_bundle

    ds = _data_source(args.ds)
    bundle = export_bundle(
        ds,
        tables=args.table or None,
        definitions=args.definition or None,
        bundle_version=args.bundle_version)
    if args.out:
        Path(args.out).write_text(
            json.dumps(bundle, ensure_ascii=False, indent=2, sort_keys=True)
            + '\n', encoding='utf-8')
        _print_json({'status': 'ok', 'out': args.out})
    else:
        _print_json(bundle)
    return 0


def _cmd_validate(args) -> int:
    from meta.core.rule_model_bundle import validate_bundle

    report = validate_bundle(
        _load_bundle(args.bundle),
        data_source=_data_source(args.ds) if args.ds else None,
        overlap_mode=args.overlap_mode)
    _print_json(report)
    return 1 if report.get('errors') else 0


def _cmd_import(args) -> int:
    from meta.core.rule_model_bundle import import_bundle
    from meta.services.rule_config_publish_service import (
        RuleConfigPublishService,
    )

    bundle = _load_bundle(args.bundle)
    service = RuleConfigPublishService(data_source=_data_source(args.ds))
    if not args.write_draft:
        from meta.core.rule_model_bundle import validate_bundle

        report = validate_bundle(
            bundle, data_source=service.ds,
            overlap_mode=args.overlap_mode)
        report['dry_run'] = True
        report['write_draft_required'] = True
        _print_json(report)
        return 1 if report.get('errors') else 0
    report = import_bundle(
        service, bundle, user_id=args.user_id, user_name=args.user,
        overlap_mode=args.overlap_mode)
    _print_json(report)
    return 0 if report.get('status') == 'ok' else 1


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='规则模型 bundle 工具')
    sub = parser.add_subparsers(dest='command', required=True)

    p_export = sub.add_parser('export', help='导出 active/draft 为确定性 bundle')
    p_export.add_argument('--out', default='')
    p_export.add_argument('--ds', default=None)
    p_export.add_argument('--table', action='append')
    p_export.add_argument('--definition', action='append')
    p_export.add_argument('--bundle-version', type=int, default=1)
    p_export.set_defaults(func=_cmd_export)

    p_validate = sub.add_parser('validate', help='只读校验 bundle')
    p_validate.add_argument('--bundle', required=True)
    p_validate.add_argument('--ds', default=None)
    p_validate.add_argument('--overlap-mode', default=None)
    p_validate.set_defaults(func=_cmd_validate)

    p_import = sub.add_parser('import', help='导入 bundle（仅 draft）')
    p_import.add_argument('--bundle', required=True)
    p_import.add_argument('--ds', default=None)
    p_import.add_argument('--user', default='cli')
    p_import.add_argument('--user-id', default=None)
    p_import.add_argument('--write-draft', action='store_true')
    p_import.add_argument('--overlap-mode', default=None)
    p_import.set_defaults(func=_cmd_import)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
