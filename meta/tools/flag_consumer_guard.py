# -*- coding: utf-8 -*-
"""Flag 消费方静态守卫（L23 D / 23.14）。

规则（单一 resolver，例外白名单只减不增）：
  1. 治理/交付运行时不得调用 ReleaseFlagService.effective(...) 旧入口；
  2. 不得在 feature_flags.py / release_flag_service.py 之外调用
     feature_flags.resolve_release_flag(...)（应走 resolve_for_decision 或
     resolve_release_flag_for）；
  3. 不得用 is_enabled('ENABLE_*') 读取发布列车 flag 词表中的 flag。

输出统一 ``--json`` 结构：{ok, violations, scanned, owner, fix_hint}；
退出码 0=通过，1=存在违规，2=参数错误。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List

OWNER = 'meta/tools/flag_consumer_guard.py'
ALLOWED_EFFECTIVE_FILES = {'meta/services/release_flag_service.py'}
ALLOWED_RESOLVE_FILES = {
    'meta/core/feature_flags.py',
    'meta/services/release_flag_service.py',
}
_EFFECTIVE_RE = re.compile(r'\.effective\s*\(')
_RESOLVE_LEGACY_RE = re.compile(r'resolve_release_flag\s*\(')
_IS_ENABLED_RE = re.compile(
    r'is_enabled\s*\(\s*[\'"]([A-Z][A-Z0-9_]+)[\'"]')


def _release_flag_names() -> set:
    try:
        root = str(Path(__file__).resolve().parents[2])
        if root not in sys.path:
            sys.path.insert(0, root)
        from meta.core import release_train_contract as rt
        return set(rt.RELEASE_FEATURE_FLAGS)
    except Exception:  # noqa: BLE001 - 导入失败时仍做前两条静态检查
        return set()


def scan(root: str) -> Dict[str, Any]:
    root_path = Path(root).resolve()
    release_flags = _release_flag_names()
    violations: List[Dict[str, Any]] = []
    scanned = 0
    for path in sorted(root_path.glob('meta/**/*.py')):
        rel = path.relative_to(root_path).as_posix()
        if rel == OWNER:
            continue
        if '/tests/' in ('/' + rel) or rel.startswith('meta/tests/'):
            continue
        scanned += 1
        try:
            lines = path.read_text(encoding='utf-8').splitlines()
        except OSError:
            continue
        for index, line in enumerate(lines, start=1):
            stripped = line.strip()
            if stripped.startswith('#'):
                continue
            if rel not in ALLOWED_EFFECTIVE_FILES and _EFFECTIVE_RE.search(line):
                violations.append({
                    'file': rel, 'line': index, 'kind': 'LEGACY_EFFECTIVE',
                    'detail': stripped[:160],
                })
            if rel not in ALLOWED_RESOLVE_FILES and _RESOLVE_LEGACY_RE.search(line):
                violations.append({
                    'file': rel, 'line': index, 'kind': 'LEGACY_RESOLVE',
                    'detail': stripped[:160],
                })
            for match in _IS_ENABLED_RE.finditer(line):
                name = match.group(1)
                if name in release_flags:
                    violations.append({
                        'file': rel, 'line': index,
                        'kind': 'RELEASE_FLAG_VIA_IS_ENABLED',
                        'detail': stripped[:160],
                    })
    return {
        'ok': not violations,
        'owner': OWNER,
        'scanned': scanned,
        'violations': violations,
        'fix_hint': (
            '改用 ReleaseFlagService.resolve_for_decision(...) 或 '
            'feature_flags.resolve_release_flag_for(...)'),
    }


def main(argv: List[str] = None) -> int:
    parser = argparse.ArgumentParser(description='flag 消费方静态守卫')
    parser.add_argument('--root', default=str(Path(__file__).resolve().parents[2]))
    parser.add_argument('--json', action='store_true', dest='as_json')
    args = parser.parse_args(argv)
    result = scan(args.root)
    if args.as_json:
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    else:
        for item in result['violations']:
            print('%(file)s:%(line)s [%(kind)s] %(detail)s' % item)
        print('flag_consumer_guard: %s (%d violations, %d scanned)' % (
            'ok' if result['ok'] else 'failed',
            len(result['violations']), result['scanned']))
    return 0 if result['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
