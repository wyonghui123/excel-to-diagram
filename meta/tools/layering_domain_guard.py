# -*- coding: utf-8 -*-
"""分层域归属轻量守卫。

守两条零容忍不变量（对应 2026-12-18 BO 域归属排查）：
  1. 每个非豁免 schema 必须恰好命中一个域的 schema_patterns；
  2. 顶层服务模块若与某个 schema 同名（<stem>.py / <stem>_service.py），
     其域必须与 schema 域一致。

供测试与 pre-commit 共用；全量扫描不读 YAML/DB，仅做 stem/模块名匹配。
"""
import argparse
import json
import subprocess
from pathlib import Path

from meta.tools import layering_common as layering

ROOT = Path(__file__).resolve().parents[1]
SCHEMAS_DIR = ROOT / 'schemas'
BASELINE_PATH = ROOT / 'tests' / 'layering_baseline.json'


def staged_changed_paths(repo_root=None):
    """返回 staged 文件路径（不可用时返回空列表）。"""
    root = Path(repo_root or ROOT.parent)
    try:
        proc = subprocess.run(
            ['git', 'diff', '--cached', '--name-only', '--diff-filter=ACMR'],
            cwd=str(root), capture_output=True, text=True)
    except Exception:  # noqa: BLE001
        return []
    if proc.returncode != 0:
        return []
    return [line.strip().replace('\\', '/')
            for line in (proc.stdout or '').splitlines() if line.strip()]


def schema_stems(schemas_dir=SCHEMAS_DIR):
    return sorted(path.stem for path in Path(schemas_dir).glob('*.yaml'))


def schema_domain_ambiguities(domains, stems):
    """返回 {stem: [(domain, pattern), ...]}，包含未命中（空列表）与多域命中。"""
    exceptions = {
        entry['schema']
        for entry in domains.get('schema_domain_exceptions', [])
    }
    problems = {}
    for stem in stems:
        if stem in exceptions:
            continue
        hits = layering.schema_domain_candidates(stem, domains)
        if len(hits) != 1:
            problems[stem] = hits
    return problems


def schema_service_domain_mismatches(domains, stems, service_paths=None):
    """返回 [(module_rel, module_domain, schema_stem, schema_domain), ...]。"""
    if service_paths is None:
        service_paths = list(layering.iter_top_level_services())
    schema_domains = {}
    for stem in stems:
        hits = layering.schema_domain_candidates(stem, domains)
        if len(hits) == 1:
            schema_domains[stem] = hits[0][0]
    mismatches = []
    for path in service_paths:
        rel = layering.module_rel(path)
        module_domain = layering.resolve_domain(path, domains)
        if module_domain is None:
            continue
        candidates = [rel]
        if rel.endswith('_service'):
            candidates.append(rel[:-len('_service')])
        for stem in candidates:
            if stem in schema_domains and module_domain != schema_domains[stem]:
                mismatches.append((rel, module_domain, stem, schema_domains[stem]))
    return mismatches


def _format_ambiguities(ambiguities):
    problems = []
    for stem, hits in sorted(ambiguities.items()):
        if not hits:
            problems.append('schema 未命中任何域: %s' % stem)
        else:
            desc = ', '.join('%s(%s)' % (code, pattern) for code, pattern in hits)
            problems.append('schema 命中多个域: %s => %s' % (stem, desc))
    return problems


def collect_problems(baseline, stems=None):
    if stems is None:
        stems = schema_stems()
    domains = baseline['domains']
    problems = _format_ambiguities(schema_domain_ambiguities(domains, stems))
    for rel, mdom, stem, sdom in schema_service_domain_mismatches(domains, stems):
        problems.append(
            '服务与同名 schema 域不一致: %s=%s vs %s=%s'
            % (rel, mdom, stem, sdom)
        )
    return problems


def collect_changed_problems(baseline, changed_paths, repo_root=None):
    """只校验本次 staged 变更触及的 schema/service；基线文件变更则回退全量。"""
    changed = [str(p).replace('\\', '/') for p in changed_paths]
    if 'meta/tests/layering_baseline.json' in changed:
        return collect_problems(baseline)
    domains = baseline['domains']
    root = Path(repo_root or ROOT.parent)
    all_stems = schema_stems(root / 'meta' / 'schemas')
    changed_stems = sorted({
        Path(path).stem for path in changed
        if path.startswith('meta/schemas/')
        and path.endswith(('.yaml', '.yml'))
        and not Path(path).name.startswith('_')
    })
    changed_services = [
        root / path for path in changed
        if path.startswith('meta/services/') and path.endswith('.py')
        and Path(path).name != '__init__.py'
    ]
    problems = []
    if changed_stems:
        problems.extend(_format_ambiguities(
            schema_domain_ambiguities(domains, changed_stems)))
        for rel, mdom, stem, sdom in schema_service_domain_mismatches(
                domains, changed_stems):
            problems.append(
                '服务与同名 schema 域不一致: %s=%s vs %s=%s'
                % (rel, mdom, stem, sdom))
    if changed_services:
        for rel, mdom, stem, sdom in schema_service_domain_mismatches(
                domains, all_stems, service_paths=changed_services):
            item = ('服务与同名 schema 域不一致: %s=%s vs %s=%s'
                    % (rel, mdom, stem, sdom))
            if item not in problems:
                problems.append(item)
    return problems


def main(argv=None):
    parser = argparse.ArgumentParser(description='分层域归属轻量守卫')
    parser.add_argument(
        '--changed-only', action='store_true',
        help='只校验 staged 变更涉及的 schema/service（pre-commit 增量模式）')
    args = parser.parse_args(argv)
    baseline = json.loads(BASELINE_PATH.read_text(encoding='utf-8'))
    if args.changed_only:
        changed = staged_changed_paths(ROOT.parent)
        if not changed:
            print('[layering-domain] OK: 无 staged 变更（增量模式）')
            return 0
        problems = collect_changed_problems(baseline, changed, ROOT.parent)
        if problems:
            for item in problems:
                print('[layering-domain] %s' % item)
            print('[layering-domain] FAILED: %d 项问题' % len(problems))
            return 1
        print('[layering-domain] OK: 增量检查 %d 个 staged 文件' % len(changed))
        return 0
    stems = schema_stems()
    problems = collect_problems(baseline, stems)
    if problems:
        for item in problems:
            print('[layering-domain] %s' % item)
        print('[layering-domain] FAILED: %d 项问题' % len(problems))
        return 1
    print('[layering-domain] OK: %d 个 schema 唯一命中域，同名服务域一致' % len(stems))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
