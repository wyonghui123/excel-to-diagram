# -*- coding: utf-8 -*-
"""Party 合并引用注册表生成 / 校验。

用法：
  python -m meta.tools.party_merge_registry --generate
  python -m meta.tools.party_merge_registry --check
  python -m meta.tools.party_merge_registry --json
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import List, Optional

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from meta.core.party_merge_registry import (  # noqa: E402
    REGISTRY_PATH,
    build_registry,
    check_registry,
    render_registry,
    write_registry,
)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='Party 合并引用注册表生成/校验')
    parser.add_argument('--generate', action='store_true',
                        help='重新生成 meta/generated/party_merge_registry.json')
    parser.add_argument('--check', action='store_true',
                        help='校验注册表与 schema 声明一致且策略完整')
    parser.add_argument('--json', action='store_true',
                        help='输出注册表 JSON 到 stdout')
    parser.add_argument('--root', default=str(ROOT))
    args = parser.parse_args(argv)
    if not (args.generate or args.check or args.json):
        parser.print_help()
        return 2
    root = Path(args.root)
    if args.json:
        sys.stdout.write(render_registry(build_registry(root)))
        return 0
    if args.generate:
        data = write_registry(root=root)
        print('ok party_merge_registry: %d entries -> %s'
              % (data['entry_count'], REGISTRY_PATH))
        return 0
    problems = check_registry(root)
    if problems:
        for problem in problems:
            print('[FAIL] %s' % problem)
        print('FAILED: %d 项 party merge 注册表问题' % len(problems))
        return 1
    print('OK: party merge registry 与 schema 声明一致')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
