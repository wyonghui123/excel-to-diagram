# -*- coding: utf-8 -*-
"""身份契约审视/门禁工具（投影模型 + 审视模型）。

[identity-contract W0 2026-12-24] 依据 docs/specs/spec-tenant-bo-generalization-2026-12-24.md §10.1。

用法::

    python -m meta.tools.identity_contract --review --json
    python -m meta.tools.identity_contract --gate
    python -m meta.tools.identity_contract --review --out tmp/review.json

约定：
  · 审视只读、默认 stdout，不落持久第二真源；`--out` 为临时证据；
  · 不直接读裸 YAML（通过 meta.core.identity_contract 的 loader/accessor）；
  · 门禁 `--gate` 与 `--review` 复用同一评估结果。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, Optional

from meta.core import identity_contract as contract
from meta.core import identity_meta_model as model


def _print_text_review(review: Dict[str, Any]) -> None:
    summary = review.get('summary') or {}
    declarations = summary.get('declarations') or {}
    legacy = summary.get('legacy') or {}
    consistency = summary.get('consistency') or {}
    print('[identity_contract] policy_version={0} objects={1}'.format(
        review.get('policy_version'), summary.get('objects')))
    print('  tenant_non_view_tables={0}'.format(
        declarations.get('tenant_non_view_tables')))
    print('  canonical={0} top_only={1} legacy_mirror={2} field_only={3} '
          'alt_only={4} conflict_only={5} none={6}'.format(
              declarations.get('canonical_declared'), declarations.get('top_only'),
              declarations.get('legacy_mirror'), declarations.get('field_only'),
              declarations.get('alt_only'), declarations.get('conflict_only'),
              declarations.get('no_declaration')))
    print('  statuses={0}'.format(summary.get('statuses')))
    print('  consistency={0}'.format(consistency))
    print('  legacy field_only_remaining={0} legacy_mirror_remaining={1} '
          'baseline_present={2} ratchet_issues={3}'.format(
              legacy.get('field_only_remaining'),
              legacy.get('legacy_mirror_remaining'),
              legacy.get('baseline_present'), legacy.get('ratchet_issues')))
    gaps = review.get('consistency_gaps') or []
    if gaps:
        print('  consistency_gaps:')
        for item in gaps[:20]:
            print('    - {0} ({1}): {2}'.format(
                item.get('object'), item.get('file'), item.get('detail')))
        if len(gaps) > 20:
            print('    ... +{0}'.format(len(gaps) - 20))
    for message in (review.get('baseline') or {}).get('issues') or []:
        print('  baseline_issue: {0}'.format(message))
    ratchet = review.get('ratchet_issues') or []
    for message in ratchet[:10]:
        print('  ratchet_issue: {0}'.format(message))
    if len(ratchet) > 10:
        print('  ratchet_issue: ... +{0}'.format(len(ratchet) - 10))


def _print_text_gate(result: Dict[str, Any]) -> None:
    if result.get('ok'):
        print('[identity_contract] gate OK')
        return
    print('[identity_contract] gate FAILED ({0} errors)'.format(
        len(result.get('errors') or [])))
    for error in result.get('errors') or []:
        if isinstance(error, dict):
            print('  - [{0}] {1}'.format(
                error.get('kind') or error.get('token') or 'error',
                error.get('message')))
        else:
            print('  - {0}'.format(error))


def run_review(root: Optional[Path] = None) -> Dict[str, Any]:
    return contract.build_review(root)


def run_gate(root: Optional[Path] = None) -> Dict[str, Any]:
    return contract.evaluate_gate(root)


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(
        description='身份契约审视/门禁（identity contract）')
    parser.add_argument('--review', action='store_true',
                        help='输出身份契约审视投影（默认）')
    parser.add_argument('--gate', action='store_true', help='门禁模式（失败退出码 1）')
    parser.add_argument('--json', action='store_true', help='JSON 输出到 stdout')
    parser.add_argument('--out', default='', help='临时证据输出路径（可选）')
    parser.add_argument('--root', default='', help='仓库根（默认自动探测）')
    args = parser.parse_args(argv)
    root = Path(args.root) if args.root else None

    if args.gate:
        result = run_gate(root)
        payload = json.dumps(result, ensure_ascii=False, indent=2)
        if args.out:
            Path(args.out).write_text(payload, encoding='utf-8')
        if args.json:
            print(payload)
        else:
            _print_text_gate(result)
        return 0 if result.get('ok') else 1

    review = run_review(root)
    if args.out:
        Path(args.out).write_text(
            json.dumps(review, ensure_ascii=False, indent=2), encoding='utf-8')
    if args.json:
        print(json.dumps(review, ensure_ascii=False, indent=2))
    else:
        _print_text_review(review)
    return 0


if __name__ == '__main__':
    sys.exit(main())
