# -*- coding: utf-8 -*-
"""[SSOT-G1 2026-12-22] legacy_registry 生成/校验 CLI。

产物: meta/generated/legacy_registry.json（legacy_fields + legacy_tables 合并）。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from meta.core.legacy_registry import (
    REGISTRY_REL,
    build_registry,
    check_registry,
    collect_registry,
    load_domain_config,
    registry_path,
    render_registry,
    validate_entries,
    write_registry,
)

__all__ = [
    'REGISTRY_REL', 'build_registry', 'check_registry', 'collect_registry',
    'load_domain_config', 'registry_path', 'render_registry',
    'validate_entries', 'write_registry', 'main',
]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='legacy_registry generator/checker')
    parser.add_argument('--root', default=None)
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--generate', action='store_true')
    group.add_argument('--check', action='store_true')
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args(argv)
    root = Path(args.root).resolve() if args.root else None

    if args.check:
        problems = check_registry(root)
        if args.json:
            print(json.dumps({'ok': not problems, 'problems': problems},
                             ensure_ascii=False))
        elif problems:
            for item in problems:
                print('[FAIL] %s' % item)
        else:
            print('[OK] legacy_registry 与声明一致')
        return 1 if problems else 0

    try:
        path = write_registry(root)
    except ValueError as exc:
        print('[FAIL] %s' % exc)
        return 1
    registry = build_registry(root)
    if args.json:
        print(json.dumps(registry, ensure_ascii=False))
    else:
        print('[OK] generated %s (%d entries)' % (
            path, registry.get('entry_count', 0)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
