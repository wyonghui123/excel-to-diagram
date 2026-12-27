# -*- coding: utf-8 -*-
"""[AIE-04 2026-12-27] 生成物一键同步。

按序调用全部 schema 派生生成器 / 注册表生成器，把「新增/修改 meta/schemas/*.yaml 后
忘记重生成」造成的 N 个漂移钩子连环失败收敛为一条命令。

用法:
    python scripts/sync_all_generated.py            # 同步全部生成物
    python scripts/sync_all_generated.py --dry-run  # 只打印将执行的命令
    python scripts/sync_all_generated.py --migration-objects crm_lead,crm_opportunity

说明:
- 失败即停（exit 1），已执行步骤的产物保留在磁盘，修复后可重新全量执行（幂等）。
- 各步骤只调用既有工具命令，不复制任何判定/生成逻辑。
- 依据 docs/specs/spec-agent-iteration-efficiency-2026-12-27.md §3 AIE-04。
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path


def _project_root() -> Path:
    proc = subprocess.run(['git', 'rev-parse', '--show-toplevel'],
                          cwd=str(Path(__file__).parent), capture_output=True, text=True)
    if proc.returncode == 0 and proc.stdout.strip():
        return Path(proc.stdout.strip())
    return Path(__file__).resolve().parents[1]


def build_steps(python: str):
    return [
        ('schema DDL (sqlite/pg)', [python, '-m', 'meta.tools.sync_schema', '--generate']),
        ('state catalog', [python, '-m', 'meta.tools.sync_state_catalog', '--write']),
        ('state codes', [python, '-m', 'meta.tools.sync_state_catalog', '--write-codes']),
        ('transition rules', [python, '-m', 'meta.tools.sync_transition_rules', '--write']),
        ('tenant tables', [python, 'tools/gen_tenant_tables.py']),
        ('uid type codes', [python, 'tools/gen_uid_type_codes.py']),
        ('capability matrix', [python, '-m', 'meta.tools.gen_capability_matrix']),
        ('expense ui config', [python, '-m', 'meta.tools.gen_expense_ui_config']),
        ('state field matrix', [python, '-m', 'meta.tools.gen_state_field_matrix']),
        ('doc flow rule catalog', [python, '-m', 'meta.tools.doc_flow_rule_catalog', '--write']),
        ('masterdata registry', [python, '-m', 'meta.tools.masterdata_registry', '--generate']),
        ('rule catalog', [python, '-m', 'meta.tools.rule_catalog', '--write']),
        ('rule data config matrix', [python, '-m', 'meta.tools.rule_data_config_matrix', '--write']),
        ('rule execution matrix', [python, '-m', 'meta.tools.rule_execution_matrix', '--write']),
        ('rule test matrix', [python, '-m', 'meta.tools.rule_test_matrix', '--write']),
        ('party merge registry', [python, '-m', 'meta.tools.party_merge_registry', '--generate']),
        ('legacy registry', [python, '-m', 'meta.tools.legacy_registry', '--generate']),
        ('specs index', [python, 'scripts/gen_specs_index.py']),
    ]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='AIE-04 生成物一键同步')
    parser.add_argument('--dry-run', action='store_true', help='只打印命令，不执行')
    parser.add_argument('--root', default=None, help='项目根（默认 git toplevel）')
    parser.add_argument('--migration-objects', default='',
                        help='逗号分隔的新增对象 id，追加 migration_registry --register')
    args = parser.parse_args(argv)

    root = Path(args.root).resolve() if args.root else _project_root()
    steps = build_steps(sys.executable)
    objs = [x.strip() for x in args.migration_objects.split(',') if x.strip()]
    if objs:
        cmd = [sys.executable, '-m', 'meta.tools.migration_registry', '--register']
        for o in objs:
            cmd += ['--object', o]
        steps.insert(1, ('migration registry', cmd))

    if args.dry_run:
        for name, cmd in steps:
            print('[DRY-RUN] %-26s %s' % (name, ' '.join(cmd)))
        return 0

    for idx, (name, cmd) in enumerate(steps, 1):
        print('[%02d/%02d] %s ...' % (idx, len(steps), name), flush=True)
        proc = subprocess.run(cmd, cwd=str(root))
        if proc.returncode != 0:
            print('[FAIL] %s (exit %d): %s' % (name, proc.returncode, ' '.join(cmd)), flush=True)
            return 1
    print('[OK] 全部生成物已同步')

    status = subprocess.run(['git', 'status', '--short'], cwd=str(root),
                            capture_output=True, text=True, encoding='utf-8', errors='replace')
    lines = [x for x in (status.stdout or '').splitlines() if '__pycache__' not in x]
    if lines:
        print('[INFO] 变更文件 (%d):' % len(lines))
        for line in lines[:60]:
            print('  ' + line)
        if len(lines) > 60:
            print('  ... 其余 %d 个' % (len(lines) - 60))
    else:
        print('[INFO] 工作树无变更（生成物已是最新）')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
