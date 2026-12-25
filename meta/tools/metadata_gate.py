# -*- coding: utf-8 -*-
"""规则模型元数据门禁统一入口（spec-rule-model-evolution §15.11.4 / M9-0b）。

按顺序执行既有门禁工具（不重复实现其逻辑），并附加 M9-0c 迁移政策检查：

  declaration_gate / schema_lint / sync_schema(sqlite/pg snapshot) /
  drift_check --strict / gen_capability_matrix --check --strict /
  migration_equivalence --check / rule_model_audit --strict /
  migration_policy（版本号唯一性 + PG 覆盖口径，进程内调用）/
  migration_lint（L1-L8 迁移质量 lint，存量走 tools/migration_lint.legacy.yaml 基线）

用法::

    python -m meta.tools.metadata_gate
    python -m meta.tools.metadata_gate --steps schema_lint,migration_policy
    python -m meta.tools.metadata_gate --json out.json

退出码：0 全部通过；1 任一步骤失败。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

PROJECT_ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class GateStep:
    name: str
    argv: Tuple[str, ...]
    internal: Optional[str] = None


def _py(*args: str) -> Tuple[str, ...]:
    return (sys.executable, *args)


GATE_STEPS: Tuple[GateStep, ...] = (
    GateStep('declaration_gate', _py('-m', 'meta.tools.declaration_gate')),
    GateStep('schema_lint', _py('-m', 'meta.tools.schema_lint')),
    # [WP4 2026-12-23] 租户声明完备性（sharing×tenancy / 唯一键租户归属 / merge 分类一致）
    GateStep('masterdata_declaration_lint',
             _py('-m', 'meta.tools.masterdata_lint', '--rule', 'MDL-05,MDL-06,MDL-07')),
    # [identity-contract W4 2026-12-24] 身份契约（canonical 形状/一致性/legacy ratchet）
    GateStep('identity_contract',
             _py('-m', 'meta.tools.identity_contract', '--gate')),
    GateStep('sync_schema_sqlite',
             _py('-m', 'meta.tools.sync_schema', '--check',
                 '--against', 'snapshot')),
    GateStep('sync_schema_pg',
             _py('-m', 'meta.tools.sync_schema', '--check',
                 '--against', 'snapshot', '--source', 'postgresql')),
    GateStep('drift_check',
             _py('-m', 'meta.tools.drift_check', '--strict')),
    GateStep('capability_matrix',
             _py('-m', 'meta.tools.gen_capability_matrix',
                 '--check', '--strict')),
    GateStep('migration_equivalence',
             _py('-m', 'meta.tools.migration_equivalence', '--check')),
    GateStep('rule_model_audit',
             _py('-m', 'meta.tools.rule_model_audit', '--strict')),
    GateStep('gate_readiness',
             _py('-m', 'meta.tools.gate_readiness', '--phase', 'declaration')),
    GateStep('migration_policy', (), internal='migration_policy'),
    GateStep('migration_lint',
             _py(str(PROJECT_ROOT / 'tools' / 'migration_lint.py'))),
    GateStep('masterdata_meta_gate',
             _py('-m', 'meta.tools.masterdata_meta_gate', '--strict')),
    GateStep('masterdata_lint',
             _py('-m', 'meta.tools.masterdata_lint', '--strict')),
    GateStep('masterdata_confirmations',
             _py('-m', 'meta.tools.masterdata_confirmations', '--check',
                 '--strict-overdue')),
    GateStep('transaction_meta_gate',
             _py('-m', 'meta.tools.transaction_meta_gate', '--strict')),
    # [DTBO 2026-12-24] 领域事务 BO 单一事实（M3 批次启用 DTBO-07；其余规则后续批次加入）
    GateStep('domain_tx_bo_gate',
             _py('-m', 'meta.tools.domain_tx_bo_gate', '--strict',
                 '--check', 'DTBO-01,DTBO-02,DTBO-03,DTBO-04,DTBO-05,DTBO-06,DTBO-07,DTBO-08,DTBO-09,DTBO-10,DTBO-11,DTBO-12')),
    # [PTOM M0 2026-12-25] 平台任务/案例/工作流对象层单一事实（OC-02/05/07/08 report-only，M1/M2 启用）
    GateStep('ptom_gate',
             _py('-m', 'meta.tools.ptom_gate', '--strict',
                 '--check', 'PTOM-01,PTOM-02,PTOM-03,PTOM-04,PTOM-05,PTOM-06,PTOM-07,PTOM-08,PTOM-09,PTOM-10,PTOM-11,PTOM-12,OC-01,OC-02,OC-03,OC-04,OC-05,OC-06,OC-07,OC-08,OC-09,OC-10')),
)


def _run_migration_policy(migrations_dir: Optional[Path] = None) -> Dict[str, Any]:
    from meta.core import migration_policy as policy

    directory = migrations_dir or (PROJECT_ROOT / 'meta' / 'migrations')
    dup = policy.duplicate_version_report(directory)
    pg = policy.pg_compatibility_report(directory)
    errors: List[str] = []
    errors.extend(item['message'] for item in dup.get('violations') or [])
    errors.extend(pg.get('errors') or [])
    return {
        'ok': not errors,
        'errors': errors,
        'warnings': pg.get('warnings') or [],
        'duplicate_versions': dup.get('violations') or [],
        'pg_migrations': pg.get('migrations') or {},
    }


def _default_runner(argv: Sequence[str]) -> Dict[str, Any]:
    # migration_equivalence 在冷缓存下需重建 fresh（全量迁移回放）再跑 upgrade；
    # 实测总耗时可达 20+ 分钟，900s 会误杀门禁，放宽到 30 分钟。
    proc = subprocess.run(
        list(argv), cwd=str(PROJECT_ROOT), capture_output=True, text=True,
        encoding='utf-8', errors='replace', timeout=1800)
    return {
        'returncode': proc.returncode,
        'stdout': proc.stdout,
        'stderr': proc.stderr,
    }


def run_gate(
        steps: Optional[Sequence[str]] = None,
        *,
        runner: Callable[[Sequence[str]], Dict[str, Any]] = _default_runner,
        migrations_dir: Optional[Path] = None,
        ) -> Dict[str, Any]:
    selected = list(GATE_STEPS)
    if steps:
        wanted = set(steps)
        selected = [step for step in selected if step.name in wanted]
        unknown = wanted - {step.name for step in selected}
        if unknown:
            return {
                'ok': False,
                'steps': [],
                'errors': ['未知门禁步骤: %s' % sorted(unknown)],
            }
    results: List[Dict[str, Any]] = []
    for step in selected:
        if step.internal == 'migration_policy':
            payload = _run_migration_policy(migrations_dir)
            results.append({
                'name': step.name,
                'ok': bool(payload.get('ok')),
                'detail': payload,
            })
            continue
        outcome = runner(step.argv)
        results.append({
            'name': step.name,
            'ok': outcome.get('returncode', 1) == 0,
            'returncode': outcome.get('returncode'),
            'stdout': (outcome.get('stdout') or '')[-4000:],
            'stderr': (outcome.get('stderr') or '')[-4000:],
        })
    return {
        'ok': all(item['ok'] for item in results),
        'steps': results,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='规则模型元数据门禁统一入口')
    parser.add_argument('--steps', default='',
                        help='逗号分隔步骤名；省略=全部')
    parser.add_argument('--json', '--out', default='',
                        help="JSON 报告输出路径；'-' 输出到 stdout")
    parser.add_argument('--strict', action='store_true', help='严格模式（步骤自身已带严格参数）')
    args = parser.parse_args(argv)
    steps = [item.strip() for item in args.steps.split(',') if item.strip()]
    try:
        report = run_gate(steps or None)
    except Exception as exc:  # noqa: BLE001 - 运行异常固定退出码 2
        print('ERROR: metadata_gate 运行异常: %s' % exc, file=sys.stderr)
        return 2
    if args.json:
        payload = json.dumps(report, ensure_ascii=False, indent=2) + '\n'
        if args.json == '-':
            print(payload, end='')
        else:
            Path(args.json).write_text(payload, encoding='utf-8')
    for item in report.get('steps') or []:
        print('[%s] %s' % ('OK' if item['ok'] else 'FAIL', item['name']))
        if not item['ok']:
            for message in item.get('detail', {}).get('errors') or []:
                print('  - %s' % message)
            if item.get('stderr'):
                print('  ' + item['stderr'].strip().splitlines()[-1])
    for error in report.get('errors') or []:
        print('[FAIL] %s' % error)
    return 0 if report.get('ok') else 1


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
