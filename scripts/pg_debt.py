#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""pg_debt.py - SQLite-only 测试债务反扫的唯一工具（stats / triage / dedupe / manifest）。

单一事实（SSOT）：
- `meta/core/backend_test_registry.py` 的 `SQLITE_ONLY_TESTS` 是剩余债务唯一真源；
- 本工具只读写该真源，不维护第二份清单；
- `manifest` 子命令委托 `scripts/gen_backend_manifests.py` 生成/校验派生清单。

用法:
  python scripts/pg_debt.py stats [--breakdown] [--json]
  python scripts/pg_debt.py check [--json] [--max N]
  python scripts/pg_debt.py metrics [--json] [--since REV]
  python scripts/pg_debt.py triage [--top N] [--max-hits N] [--min-hits N] [--migration]
  python scripts/pg_debt.py dedupe <file> [<file> ...] [--dry-run]
  python scripts/pg_debt.py manifest [--check-only]
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
PROJECT_ROOT = SCRIPT_DIR.parent
REGISTRY_REL = Path('meta') / 'core' / 'backend_test_registry.py'

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


# --------------------------------------------------------------------------- #
# 真源读取
# --------------------------------------------------------------------------- #
def _registry_source() -> str:
    return (PROJECT_ROOT / REGISTRY_REL).read_text(encoding='utf-8')


def load_entries(source: Optional[str] = None) -> List[Dict[str, Any]]:
    """解析 SQLITE_ONLY_TESTS（AST，不依赖 import 副作用）。"""
    source = source if source is not None else _registry_source()
    tree = ast.parse(source)
    body = None
    for node in tree.body:
        if (isinstance(node, ast.AnnAssign)
                and getattr(node.target, 'id', '') == 'SQLITE_ONLY_TESTS'):
            body = node.value
            break
    if body is None or not isinstance(body, ast.Tuple):
        raise SystemExit('未找到 SQLITE_ONLY_TESTS 元组定义')
    entries = []
    for el in body.elts:
        if isinstance(el, ast.Dict):
            entries.append({k.value: ast.literal_eval(v)
                            for k, v in zip(el.keys, el.values)})
    return entries


def _by_file(entries: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    grouped: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for entry in entries:
        grouped[entry['test'].split('::', 1)[0]].append(entry)
    return dict(grouped)


# --------------------------------------------------------------------------- #
# stats
# --------------------------------------------------------------------------- #
def cmd_stats(args: argparse.Namespace) -> int:
    entries = load_entries()
    grouped = _by_file(entries)
    whole_files = sum(
        1 for es in grouped.values()
        if any('::' not in e['test'] for e in es))
    mig_files = {f: es for f, es in grouped.items() if '/migrations/' in f}
    mig_cases = sum(len(es) for es in mig_files.values())

    if args.json:
        payload: Dict[str, Any] = {
            'total': len(entries),
            'files': len(grouped),
            'whole_file_entries': whole_files,
            'migration': {'files': len(mig_files), 'cases': mig_cases},
            'non_migration': {
                'files': len(grouped) - len(mig_files),
                'cases': len(entries) - mig_cases,
            },
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    print('SQLITE_ONLY_TESTS total: %d  files: %d  whole_file_entries: %d'
          % (len(entries), len(grouped), whole_files))
    print('migration: %d files / %d cases' % (len(mig_files), mig_cases))
    print('non-migration: %d files / %d cases'
          % (len(grouped) - len(mig_files), len(entries) - mig_cases))

    if args.breakdown:
        buckets = {'0 refs': 0, '1 ref': 0, '2-3 refs': 0, '4-8 refs': 0, '9+ refs': 0}
        bucket_cases = dict.fromkeys(buckets, 0)
        for f, es in grouped.items():
            if '/migrations/' in f:
                continue
            try:
                src = (PROJECT_ROOT / f).read_text(encoding='utf-8')
            except OSError:
                continue
            n = len(re.findall(r'sqlite3\.|SQLiteAdapter\(', src))
            key = ('0 refs' if n == 0 else '1 ref' if n == 1 else
                   '2-3 refs' if n <= 3 else '4-8 refs' if n <= 8 else '9+ refs')
            buckets[key] += 1
            bucket_cases[key] += len(es)
        print('non-migration by sqlite refs:')
        for key in ('0 refs', '1 ref', '2-3 refs', '4-8 refs', '9+ refs'):
            print('  %-10s %4d files / %4d cases'
                  % (key, buckets[key], bucket_cases[key]))
    return 0


# --------------------------------------------------------------------------- #
# check（防回潮门禁：total > max 即 exit 1）
# --------------------------------------------------------------------------- #
def cmd_check(args: argparse.Namespace) -> int:
    try:
        entries = load_entries()
    except (SystemExit, OSError) as exc:
        print('[DEBT] 读取真源失败: %s' % (exc,), file=sys.stderr)
        return 2
    grouped = _by_file(entries)
    whole_files = sum(
        1 for es in grouped.values()
        if any('::' not in e['test'] for e in es))
    total = len(entries)
    max_allowed = args.max if args.max is not None else 0

    if args.json:
        payload = {
            'total': total,
            'files': len(grouped),
            'whole_file_entries': whole_files,
            'entries': entries,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    if total <= max_allowed:
        if not args.json:
            print('[DEBT] ok (total=%d)' % total)
        return 0

    if not args.json:
        print('[DEBT] FAIL: SQLITE_ONLY_TESTS total=%d > max=%d'
              % (total, max_allowed))
    for entry in entries[:20]:
        print('  - %s' % entry.get('test', '<missing test>'))
    if total > 20:
        print('  ... 其余 %d 条已省略' % (total - 20))
    print('修复指引: 改中性夹具 / 补 ALLOW_SQLITE_SYNTAX 结构化头 / '
          '重开债务走评审协议（spec-test-db-neutrality-and-agent-guardrails-2027-01-02 §4.1 A4）',
          file=sys.stderr if args.json else sys.stdout)
    return 1


# --------------------------------------------------------------------------- #
# metrics（P2-9：指标采集，只读）
# --------------------------------------------------------------------------- #
def _git_changed_test_files(since):
    try:
        out = subprocess.run(
            ['git', 'diff', '--name-only', '--diff-filter=AMR',
             '%s...HEAD' % since],
            cwd=str(REPO_ROOT), capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return []
    return [
        line.strip() for line in out.splitlines()
        if line.strip().startswith('meta/tests/')
        and line.strip().endswith('.py')
        and os.path.basename(line.strip()).startswith('test_')
    ]


def cmd_metrics(args: argparse.Namespace) -> int:
    try:
        entries = load_entries()
    except (SystemExit, OSError) as exc:
        print('[METRICS] 读取真源失败: %s' % (exc,), file=sys.stderr)
        return 2
    sys.path.insert(0, str(REPO_ROOT / 'scripts'))
    import lint_tests as _lint

    tests_root = REPO_ROOT / 'meta' / 'tests'
    files = _lint.collect_files(tests_root)
    allow_header_files = 0
    allow_structured_files = 0
    allow_bare_files = 0
    bare_with_hits = 0
    hits = Counter()
    for path in files:
        try:
            text = path.read_text(encoding='utf-8', errors='replace')
        except OSError:
            continue
        is_bare = False
        if 'ALLOW_SQLITE_SYNTAX' in text:
            allow_header_files += 1
            allow = _lint._parse_allow_header(text)
            if allow['kind'] == 'structured':
                allow_structured_files += 1
            elif allow['kind'] == 'bare':
                allow_bare_files += 1
                is_bare = True
        file_hits = _lint._sqlite_pattern_all_hits(text)
        if is_bare and file_hits:
            bare_with_hits += 1
        for _lineno, pattern_id, _reason, _sev in file_hits:
            hits[pattern_id] += 1

    new_hits = {'rev': args.since, 'count': 0}
    if args.since:
        for rel in _git_changed_test_files(args.since):
            try:
                text = (REPO_ROOT / rel).read_text(encoding='utf-8', errors='replace')
            except OSError:
                continue
            new_hits['count'] += len(_lint._sqlite_pattern_all_hits(text))

    payload = {
        'debt_total': len(entries),
        'debt_files': len(_by_file(entries)),
        'allow_header_files': allow_header_files,
        'allow_structured_files': allow_structured_files,
        'allow_bare_files': allow_bare_files,
        'sqlite_pattern_hits': dict(sorted(hits.items())),
        'new_hits_since': new_hits,
        'changed_ready_ratio': None,
    }

    warnings = []
    baseline_files = _lint.load_sqlite_allow_baseline()
    if baseline_files and bare_with_hits > len(baseline_files):
        warnings.append('allow_bare_files(有命中) 上升: %d > 基线 %d'
                        % (bare_with_hits, len(baseline_files)))
    if files and (allow_structured_files / len(files)) > 0.10:
        warnings.append('allow_structured_files 占比 > 10%%: %d/%d'
                        % (allow_structured_files, len(files)))
    if args.since and new_hits['count'] > 0:
        warnings.append('new_hits_since.count > 0: %d' % new_hits['count'])

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        for key in ('debt_total', 'debt_files', 'allow_header_files',
                    'allow_structured_files', 'allow_bare_files'):
            print('%s: %s' % (key, payload[key]))
        print('sqlite_pattern_hits: %s' % json.dumps(
            payload['sqlite_pattern_hits'], ensure_ascii=False))
        print('new_hits_since: %s' % json.dumps(
            payload['new_hits_since'], ensure_ascii=False))
        print('changed_ready_ratio: %s' % payload['changed_ready_ratio'])
    for warning in warnings:
        print('[METRIC-WARN] %s' % warning, file=sys.stderr)
    return 0


# --------------------------------------------------------------------------- #
# triage
# --------------------------------------------------------------------------- #
def cmd_triage(args: argparse.Namespace) -> int:
    entries = load_entries()
    grouped = _by_file(entries)
    rows: List[Dict[str, Any]] = []
    for f, es in grouped.items():
        if args.migration and '/migrations/' not in f:
            continue
        try:
            src = (PROJECT_ROOT / f).read_text(encoding='utf-8')
        except OSError:
            src = ''
        hits = len(re.findall(r'sqlite3\.|SQLiteAdapter\(', src))
        if args.max_hits is not None and hits > args.max_hits:
            continue
        if args.min_hits is not None and hits < args.min_hits:
            continue
        whole = any('::' not in e['test'] for e in es)
        if '/migrations/' in f:
            cat = 'A-migration'
        elif 'SQLiteAdapter(' in src:
            cat = 'C-SQLiteAdapter'
        elif hits:
            cat = 'B-sqlite3'
        else:
            cat = 'D-no-direct-sqlite'
        rows.append({
            'file': f,
            'cases': len(es),
            'hits': hits,
            'whole': whole,
            'category': cat,
            'uses_tds': 'test_db_support' in src,
        })
    if args.sort == 'hits':
        rows.sort(key=lambda r: (r['hits'], -r['cases'], r['file']))
    else:
        rows.sort(key=lambda r: (-r['cases'], r['hits'], r['file']))
    rows = rows[:args.top] if args.top else rows

    print('%-4s %-4s %-2s %-18s %-6s %s' % ('N', 'REF', 'WF', 'CAT', 'TDS', 'FILE'))
    for r in rows:
        print('%4d %4d %-2s %-18s %-6s %s'
              % (r['cases'], r['hits'], 'Y' if r['whole'] else '-',
                 r['category'], 'Y' if r['uses_tds'] else '-',
                 r['file'].replace('meta/tests/', '')))
    print('shown: %d files / %d cases'
          % (len(rows), sum(r['cases'] for r in rows)))
    return 0


# --------------------------------------------------------------------------- #
# dedupe
# --------------------------------------------------------------------------- #
def _normalize_target(raw: str) -> str:
    p = Path(raw)
    if p.is_absolute():
        try:
            p = p.resolve().relative_to(PROJECT_ROOT)
        except ValueError:
            raise SystemExit('文件不在仓库根内: %s' % raw)
        return p.as_posix()
    text = p.as_posix()
    while text.startswith('./'):
        text = text[2:]
    return text


def cmd_dedupe(args: argparse.Namespace) -> int:
    targets = {_normalize_target(t) for t in args.files}
    source = _registry_source()
    lines = source.splitlines()
    tree = ast.parse(source)
    body = None
    for node in tree.body:
        if (isinstance(node, ast.AnnAssign)
                and getattr(node.target, 'id', '') == 'SQLITE_ONLY_TESTS'):
            body = node.value
            break
    if body is None or not isinstance(body, ast.Tuple):
        raise SystemExit('未找到 SQLITE_ONLY_TESTS 元组定义')

    total_before = len(body.elts)
    drop: List[Tuple[int, int]] = []
    for el in body.elts:
        if not isinstance(el, ast.Dict):
            continue
        t = ast.literal_eval(el.values[[k.value for k in el.keys].index('test')])
        if t.split('::', 1)[0] in targets:
            drop.append((el.lineno, el.end_lineno))
    removed = len(drop)
    if removed == 0:
        print('REMOVED 0  TOTAL %d (no matches)' % total_before)
        return 1 if args.strict else 0

    new_lines = list(lines)
    for start, end in sorted(drop, reverse=True):
        del new_lines[start - 1:end]
    new_source = '\n'.join(new_lines) + '\n'
    new_entries = load_entries(new_source)
    if len(new_entries) != total_before - removed:
        raise SystemExit('删除后条目数校验失败：期望 %d，实际 %d'
                         % (total_before - removed, len(new_entries)))

    if args.dry_run:
        print('REMOVED %d (dry-run)  TOTAL %d -> %d'
              % (removed, total_before, len(new_entries)))
        for f in sorted(targets):
            print('  target:', f)
        return 0

    (PROJECT_ROOT / REGISTRY_REL).write_text(new_source, encoding='utf-8')
    print('REMOVED %d  TOTAL %d -> %d' % (removed, total_before, len(new_entries)))
    return 0


# --------------------------------------------------------------------------- #
# manifest
# --------------------------------------------------------------------------- #
def cmd_manifest(args: argparse.Namespace) -> int:
    script = SCRIPT_DIR / 'gen_backend_manifests.py'
    steps: List[List[str]] = []
    if not args.check_only:
        steps.append([sys.executable, str(script), '--write', '--backend', 'pg'])
    steps.append([sys.executable, str(script), '--check', '--backend', 'pg'])
    steps.append([sys.executable, str(script), '--check', '--backend', 'sqlite'])
    for step in steps:
        print('$ ' + ' '.join(step[1:]))
        rc = subprocess.run(step, cwd=str(PROJECT_ROOT)).returncode
        if rc != 0:
            print('FAILED rc=%d' % rc)
            return rc
    return 0


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description='SQLite-only 测试债务反扫工具')
    sub = parser.add_subparsers(dest='cmd', required=True)

    p_stats = sub.add_parser('stats', help='打印剩余登记统计（唯一真源直读）')
    p_stats.add_argument('--breakdown', action='store_true',
                         help='附带非迁移文件按 sqlite 引用数分桶')
    p_stats.add_argument('--json', action='store_true')

    p_check = sub.add_parser('check', help='债务归零门禁（total > max 即 exit 1）')
    p_check.add_argument('--json', action='store_true')
    p_check.add_argument('--max', type=int, default=0,
                         help='允许的最大条目数（默认 0）')

    p_metrics = sub.add_parser('metrics', help='[P2-9] 指标采集（只读）')
    p_metrics.add_argument('--json', action='store_true')
    p_metrics.add_argument('--since', default=None, metavar='REV',
                           help='统计 git diff REV...HEAD 改动测试文件的新增命中数')

    p_tri = sub.add_parser('triage', help='按文件列出剩余登记与建议分类')
    p_tri.add_argument('--top', type=int, default=0, help='只显示前 N 行（0=全部）')
    p_tri.add_argument('--max-hits', type=int, default=None)
    p_tri.add_argument('--min-hits', type=int, default=None)
    p_tri.add_argument('--migration', action='store_true', help='只看 /migrations/ 文件')
    p_tri.add_argument('--sort', choices=('cases', 'hits'), default='cases')

    p_ded = sub.add_parser('dedupe', help='按文件列表删除 SQLITE_ONLY_TESTS 登记')
    p_ded.add_argument('files', nargs='+')
    p_ded.add_argument('--dry-run', action='store_true')
    p_ded.add_argument('--strict', action='store_true',
                       help='无匹配时返回非零退出码')

    p_man = sub.add_parser('manifest', help='重生成并校验 PG/SQLite 派生清单')
    p_man.add_argument('--check-only', action='store_true')

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd == 'stats':
        return cmd_stats(args)
    if args.cmd == 'check':
        return cmd_check(args)
    if args.cmd == 'metrics':
        return cmd_metrics(args)
    if args.cmd == 'triage':
        return cmd_triage(args)
    if args.cmd == 'dedupe':
        return cmd_dedupe(args)
    if args.cmd == 'manifest':
        return cmd_manifest(args)
    return 2


if __name__ == '__main__':
    raise SystemExit(main())
