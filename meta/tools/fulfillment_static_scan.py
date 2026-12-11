# -*- coding: utf-8 -*-
"""履约静态扫描 CLI（spec-oms-generic-fulfillment-execution §13.14 M6-①②③④ + §17 M6-⑤）。

契约与 `task_decision_reconcile.py` / `doc_flow_reconcile.py` 同形：

  · 只读源码与 YAML，绝不写库；
  · 有 findings 且 `--strict` → 退出码 1（CI 用）；
  · 环境错误（根目录不存在 / 规则名非法 / YAML 解析失败）→ [ERROR] + 退出码 2。

用法（repo 根目录）::

    python meta/tools/fulfillment_static_scan.py
    python meta/tools/fulfillment_static_scan.py --strict
    python meta/tools/fulfillment_static_scan.py --rule M6-1 --rule M6-3 --json
"""
import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from meta.core.fulfillment_static_scan import REPO_ROOT, run  # noqa: E402

RULE_CHOICES = ('M6-1', 'M6-2', 'M6-3', 'M6-4', 'M6-5')


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description='履约静态扫描（M6-①②③④⑤）')
    parser.add_argument('--root', default=str(REPO_ROOT),
                        help='仓库根目录（默认按模块位置推导）')
    parser.add_argument('--rule', action='append', choices=RULE_CHOICES,
                        help='只跑指定规则（可重复；默认四条全跑）')
    parser.add_argument('--json', action='store_true', help='输出机读 JSON')
    parser.add_argument('--strict', action='store_true',
                        help='存在 findings 时退出码 1')
    return parser


def _print_human(payload: dict, roots: str) -> None:
    print('=== 履约静态扫描（M6-①②③④⑤）===')
    print('根目录: {0}'.format(roots))
    scanned = payload.get('scanned') or {}
    print('扫描范围: {0}'.format(scanned))
    if payload.get('ok'):
        print('[OK] 无发现')
        return
    for finding in payload.get('findings') or []:
        print('[{0}] {1}:{2} — {3}'.format(
            finding['rule'], finding['file'], finding['line'],
            finding['message']))


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    root = Path(args.root)
    if not root.is_dir():
        print('[ERROR] 根目录不存在: {0}'.format(args.root))
        return 2

    try:
        report = run(root=root, rules=args.rule)
        payload = report.to_dict()
    except Exception as exc:  # noqa: BLE001 —— YAML 解析/规则名非法等环境错误
        print('[ERROR] 静态扫描失败: {0}'.format(exc))
        return 2

    if args.json:
        payload = dict(payload, root=str(root))
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        _print_human(payload, str(root))

    if args.strict and not payload.get('ok'):
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())