#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""知识/规范健康检查（L23 后续 Agent 知识入口治理）。

检查：
  1. 活跃入口文档存在，且 docs/agent 元数据（owner/last_verified/source_of_truth）完整；
  2. 活跃入口本地 Markdown 链接可达；
  3. 历史入口已明确标记为历史/已迁移/已废弃；
  4. Tier-1 工具已登记在 docs/agent/TOOLS.md 且文件存在；
  5. docs/specs/INDEX.md 与磁盘一致（复用 gen_specs_index --check）。

退出码：0 通过；1 发现知识/入口问题；2 运行异常（--strict 语义一致，保留兼容）。
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

TIER1_PLAYBOOKS = (
    'docs/playbooks/INDEX.md',
    'docs/playbooks/dev-migration.md',
    'docs/playbooks/testing-and-fix.md',
    'docs/playbooks/flag-change.md',
    'docs/playbooks/artifact-release.md',
    'docs/playbooks/change-rollout-compensation.md',
    'docs/playbooks/quality-gate-enable.md',
    'docs/playbooks/backup-restore-ops.md',
    'docs/playbooks/multi-agent-handoff.md',
)
ACTIVE_DOCS = (
    'AGENTS.md',
    'docs/agent/ENV_AND_PORTS.md',
    'docs/agent/TOOLS.md',
    'docs/agent/KNOWLEDGE_POLICY.md',
    'docs/agent/BLANK_AGENT_DRILL_2026-12-21.md',
    'docs/playbooks/INDEX.md',
    'docs/INDEX.md',
    'docs/AGENT_INFRA.md',
    'docs/testing/README.md',
    '.trae/rules/AGENT_INDEX.md',
    'docs/runbooks/quality-gate-enablement.md',
    'docs/TODO_LONGTERM.md',
) + TIER1_PLAYBOOKS[1:]
LINK_SCAN_DOCS = (
    'AGENTS.md',
    'docs/agent/ENV_AND_PORTS.md',
    'docs/agent/TOOLS.md',
    'docs/agent/KNOWLEDGE_POLICY.md',
    'docs/agent/BLANK_AGENT_DRILL_2026-12-21.md',
    'docs/INDEX.md',
    'docs/AGENT_INFRA.md',
    'docs/testing/README.md',
    '.trae/rules/AGENT_INDEX.md',
    'docs/runbooks/quality-gate-enablement.md',
) + TIER1_PLAYBOOKS
LEGACY_MARKERS = {
    'QUICK_START.md': ('已废弃', '已迁移', '已收敛', '已归档', '历史'),
    'docs/AGENT_INFRA.md': ('已收敛', '历史'),
    'docs/AGENT_INFRA_DETAILED.md': ('已迁移', '已收敛', '已归档', '历史'),
    'docs/README.md': ('已迁移', '已收敛', '已归档', '历史'),
}
TIER1_TOOLS = {
    'gate_readiness': 'meta/tools/gate_readiness.py',
    'trigger_gates': 'meta/tools/trigger_gates.py',
    'governance_ops_inspect': 'meta/tools/governance_ops_inspect.py',
    'governance_approval_expire': 'meta/tools/governance_approval_expire.py',
    'governance_audit_worm': 'meta/tools/governance_audit_worm.py',
    'quality_gate_seed': 'meta/tools/quality_gate_seed.py',
    'metadata_gate': 'meta/tools/metadata_gate.py',
    'flag_consumer_guard': 'meta/tools/flag_consumer_guard.py',
    'check_agent_knowledge': 'scripts/check_agent_knowledge.py',
}
STALE_ACTIVE_PATTERNS = (
    'DEPLOY_INFRASTRUCTURE.md',
    'worktrees/release-prep',
    'D:/filework/worktrees/',
)
_MD_LINK = re.compile(r'\[[^\]]+\]\(([^)]+)\)')
_PY_CMD = re.compile(r'(?:python\s+-m\s+|python\s+)([A-Za-z0-9_./\\:-]+)')
_MODULE = re.compile(r'([A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+)')


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return ''


def _front_matter(text: str) -> Dict[str, bool]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != '---':
        return {}
    body: List[str] = []
    for line in lines[1:]:
        if line.strip() == '---':
            break
        body.append(line)
    keys = set()
    for line in body:
        if ':' in line and not line.startswith((' ', '\t', '-')):
            keys.add(line.split(':', 1)[0].strip())
    return {key: key in keys for key in ('owner', 'last_verified',
                                         'source_of_truth')}


def _check_links(root: Path, results: Dict[str, Any]) -> None:
    for rel in LINK_SCAN_DOCS:
        path = root / rel
        if not path.is_file():
            continue
        for raw in _MD_LINK.findall(_read(path)):
            target = raw.strip()
            if not target or target.startswith(('#', 'http://', 'https://',
                                                'mailto:', 'file://', '/')):
                continue
            if target.startswith('<') or '{{' in target or '*' in target:
                continue
            target = target.split('#', 1)[0].split('?', 1)[0]
            if not target or not re.search(r'\.[A-Za-z0-9]+$', target):
                continue
            if target.lower().endswith(('.md', '.py', '.json', '.yaml', '.yml')):
                resolved = (path.parent / target).resolve()
                if not resolved.exists():
                    results['errors'].append(
                        '活跃入口死链: %s -> %s' % (rel, raw))


def _check_active_docs(root: Path, results: Dict[str, Any]) -> None:
    for rel in ACTIVE_DOCS:
        if not (root / rel).is_file():
            results['errors'].append('活跃入口缺失: %s' % rel)
    metadata_docs = list(TIER1_PLAYBOOKS) + [
        p.relative_to(root).as_posix()
        for p in (root / 'docs/agent').glob('*.md')
    ]
    for rel in metadata_docs:
        meta = _front_matter(_read(root / rel))
        for key in ('owner', 'last_verified', 'source_of_truth'):
            if not meta.get(key):
                results['errors'].append(
                    '%s 缺少 front-matter 元数据字段: %s' % (rel, key))
    for rel in LEGACY_MARKERS:
        path = root / rel
        if not path.is_file():
            results['errors'].append('历史入口文件不存在（不应删除或被误删）: %s'
                                     % rel)
            continue
        head = '\n'.join(_read(path).splitlines()[:40])
        if not any(marker in head for marker in LEGACY_MARKERS[rel]):
            results['errors'].append(
                '历史入口未标记为历史/已迁移/已废弃: %s' % rel)
    for rel in LINK_SCAN_DOCS:
        text = _read(root / rel)
        for pattern in STALE_ACTIVE_PATTERNS:
            if pattern in text:
                results['errors'].append(
                    '活跃入口包含已废弃引用 %s: %s' % (pattern, rel))
    _check_links(root, results)


def _check_tools(root: Path, results: Dict[str, Any]) -> None:
    tools_path = root / 'docs/agent/TOOLS.md'
    if not tools_path.is_file():
        return
    text = _read(tools_path)
    for name, rel in TIER1_TOOLS.items():
        if name not in text:
            results['errors'].append(
                'Tier-1 工具未登记到 docs/agent/TOOLS.md: %s' % name)
        if not (root / rel).is_file():
            results['errors'].append(
                'Tier-1 工具文件不存在: %s' % rel)
    for token in _PY_CMD.findall(text):
        token = token.strip().strip('`')
        if token.endswith('.py'):
            if token.startswith(('scripts/', 'tools/', 'meta/', 'src/')):
                if not (root / token).is_file():
                    results['errors'].append(
                        'TOOLS.md 命令指向缺失文件: %s' % token)
        else:
            match = _MODULE.search(token)
            if not match:
                continue
            module = match.group(1)
            if module.startswith('meta.tools.'):
                rel = module.replace('.', '/') + '.py'
                if not (root / rel).is_file():
                    results['errors'].append(
                        'TOOLS.md 命令指向缺失模块: %s' % module)


def _check_playbooks_and_drill(root: Path, results: Dict[str, Any]) -> None:
    index_text = _read(root / 'docs/playbooks/INDEX.md')
    for rel in TIER1_PLAYBOOKS[1:]:
        if not (root / rel).is_file():
            results['errors'].append('Tier-1 Playbook 缺失: %s' % rel)
        name = Path(rel).name
        if (root / rel).is_file() and name not in index_text:
            results['errors'].append(
                'Playbook 未登记到 docs/playbooks/INDEX.md: %s' % name)
    drill = _read(root / 'docs/agent/BLANK_AGENT_DRILL_2026-12-21.md')
    if drill.count('| PASS |') < 5:
        results['errors'].append(
            '空白 Agent 演练记录不足 5 个 PASS 任务')


def _check_spec_index(root: Path, results: Dict[str, Any]) -> None:
    generator = root / 'scripts/gen_specs_index.py'
    if not generator.is_file():
        results['errors'].append('缺少 scripts/gen_specs_index.py')
        return
    try:
        proc = subprocess.run(
            [sys.executable, str(generator), '--check'],
            cwd=str(root), capture_output=True, text=True, timeout=180)
    except (OSError, subprocess.SubprocessError) as exc:
        results['errors'].append('无法执行 spec 索引校验: %s' % exc)
        return
    if proc.returncode != 0:
        detail = (proc.stdout or proc.stderr).strip().splitlines()
        results['errors'].append(
            'docs/specs/INDEX.md 过期: %s' % (detail[0] if detail else '校验失败'))


def run_check(root: Path) -> Dict[str, Any]:
    root = Path(root).resolve()
    results: Dict[str, Any] = {
        'ok': True, 'root': str(root), 'errors': [], 'warnings': []}
    _check_active_docs(root, results)
    _check_tools(root, results)
    _check_playbooks_and_drill(root, results)
    _check_spec_index(root, results)
    results['ok'] = not results['errors']
    return results


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='知识/规范入口健康检查')
    parser.add_argument('--root', default=str(Path(__file__).resolve().parents[1]))
    parser.add_argument('--json', action='store_true')
    parser.add_argument('--strict', action='store_true',
                        help='兼容严格模式；存在任意 errors 即返回 1')
    args = parser.parse_args(argv)
    try:
        result = run_check(Path(args.root))
    except Exception as exc:  # noqa: BLE001
        payload = {'ok': False, 'error': str(exc)}
        print(json.dumps(payload, ensure_ascii=False) if args.json else
              '[check_agent_knowledge] error: %s' % exc)
        return 2
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        print('[check_agent_knowledge] ok=%s errors=%s warnings=%s' % (
            result['ok'], len(result['errors']), len(result['warnings'])))
        for item in result['errors']:
            print('  - %s' % item)
        for item in result['warnings']:
            print('  [WARN] %s' % item)
    return 0 if result['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
