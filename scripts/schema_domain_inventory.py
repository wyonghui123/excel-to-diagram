# -*- coding: utf-8 -*-
"""T11a schema 域归属只读盘点（不改基线）。

对 meta/schemas 顶层每个 YAML 文件名做静态映射：
  - 命中域：文件名命中某个域的 module_patterns（临时口径，T11 会落 schema_patterns）
  - 未命中：任何域 pattern 都不命中
  - 多域冲突：多个域同时命中（需显式裁决）

用法：python scripts/schema_domain_inventory.py [--json]
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINE_PATH = ROOT / 'meta' / 'tests' / 'layering_baseline.json'
SCHEMAS_DIR = ROOT / 'meta' / 'schemas'


def load_baseline():
    return json.loads(BASELINE_PATH.read_text(encoding='utf-8'))


def schema_stems():
    return sorted(path.stem for path in SCHEMAS_DIR.glob('*.yaml'))


def scan(domains):
    hit, miss, conflicts = {}, [], {}
    for stem in schema_stems():
        matched = []
        for code in domains['order']:
            patterns = domains['definitions'][code].get('module_patterns', [])
            if any(re.search(pattern, stem) for pattern in patterns):
                matched.append(code)
        if not matched:
            miss.append(stem)
        elif len(matched) > 1:
            conflicts[stem] = matched
        else:
            hit[stem] = matched[0]
    return hit, miss, conflicts


def main():
    baseline = load_baseline()
    hit, miss, conflicts = scan(baseline['domains'])
    result = {
        'total': len(schema_stems()),
        'hit': hit,
        'miss': miss,
        'conflicts': conflicts,
        'gap': len(miss) + len(conflicts),
    }
    if '--json' in sys.argv:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return
    print('schemas 总数: {0}'.format(result['total']))
    print('命中域: {0} / 未命中: {1} / 多域冲突: {2} / gap: {3}'.format(
        len(hit), len(miss), len(conflicts), result['gap']))
    if miss:
        print('\n未命中（{0}）：'.format(len(miss)))
        for stem in miss:
            print('  -', stem)
    if conflicts:
        print('\n多域冲突（{0}）：'.format(len(conflicts)))
        for stem, codes in sorted(conflicts.items()):
            print('  -', stem, '->', ','.join(codes))


if __name__ == '__main__':
    main()