# -*- coding: utf-8 -*-
"""[OMC-M3 2026-12-22] 元数据审计单一出口（L-M9 / SSOT-G0）。

汇总域 pack 与生成物 --check，输出统一 JSON 审计报告：

- 域 pack：
  - ``org``：``metadata_model_lint``（L-M1~L-M8）
  - ``identity``：``masterdata_relation_lint``（IDR-REL-01~06）
- 元数据门禁：
  - ``ui_view_config``：UI 视图配置 + 组织域生命周期语义（L-M7）
  - ``declaration_gate``：schema 键白名单 + 消费者登记
  - ``org_domain``：组织域策略/枚举/schema 引用
- 生成物漂移：
  - ``sync_schema``：YAML 期望 DDL ↔ generated_schema.sql 快照
  - ``tenant_tables``：租户表注册表
  - ``uid_type_codes``：uid 类型码注册表
  - ``party_merge_registry``：Party 合并引用注册表

兼容旧 CLI 别名：``python -m meta.tools.org_model_lint`` 与
``python -m meta.tools.masterdata_relation_lint`` 保持原入口与输出。

用法::

    python -m meta.tools.ssot_lint
    python -m meta.tools.ssot_lint --json
    python -m meta.tools.ssot_lint --out meta/generated/ssot_lint_report.json
    python -m meta.tools.ssot_lint --skip sync_schema,uid_type_codes

退出码：0 通过；1 存在失败。
"""
from __future__ import annotations

import argparse
import datetime
import json
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

#: 生成物漂移检查（子进程复用既有 CLI，保证输出口径一致）
ARTIFACT_CHECKS: Sequence[Tuple[str, Tuple[str, ...]]] = (
    ('sync_schema', ('-m', 'meta.tools.sync_schema', '--check',
                     '--against', 'snapshot', '--tracked-only')),
    ('tenant_tables', ('tools/gen_tenant_tables.py', '--check', '--tracked-only')),
    ('uid_type_codes', ('tools/gen_uid_type_codes.py', '--check', '--tracked-only')),
    ('party_merge_registry', ('-m', 'meta.tools.party_merge_registry', '--check')),
)

CHECK_IDS: Tuple[str, ...] = (
    'ui_view_config', 'declaration_gate', 'org_domain',
) + tuple(item[0] for item in ARTIFACT_CHECKS)


def _run_subprocess(argv: Sequence[str], root: Path, timeout: int = 300) -> Dict[str, Any]:
    started = time.monotonic()
    try:
        proc = subprocess.run(
            [sys.executable] + list(argv), cwd=str(root),
            capture_output=True, text=True, timeout=timeout)
        output = ((proc.stderr or '') + (proc.stdout or '')).strip()
        lines = output.splitlines()
        return {
            'ok': proc.returncode == 0,
            'returncode': proc.returncode,
            'duration_ms': int((time.monotonic() - started) * 1000),
            'errors': [] if proc.returncode == 0 else lines[-20:],
        }
    except Exception as exc:  # noqa: BLE001
        return {
            'ok': False,
            'returncode': -1,
            'duration_ms': int((time.monotonic() - started) * 1000),
            'errors': ['%s: %s' % (type(exc).__name__, exc)],
        }


def _check_ui_view_config(docs: Optional[Sequence[Tuple[str, Any]]]) -> List[str]:
    from meta.tools import validate_ui_view_config as ui_mod
    result = ui_mod.validate_docs(docs=list(docs) if docs is not None else None)
    errors: List[str] = []
    for key in ('schema', 'widget', 'field', 'contract'):
        for item in result.get(key) or ():
            errors.append('%s: %s' % (key, ' | '.join(str(x) for x in item)))
    return errors


def _check_declaration_gate() -> List[str]:
    from meta.tools import declaration_gate as gate_mod
    errors: List[str] = []
    for source, path, message in gate_mod.collect_errors():
        errors.append('%s | %s | %s' % (source, path, message))
    errors.extend(gate_mod.collect_consumer_errors())
    return errors


def _check_org_domain() -> List[str]:
    from meta.tools import org_domain as domain_tool
    return list(domain_tool.run_check())


def _run_org_pack(docs: Optional[Sequence[Tuple[str, Any]]],
                  schema_dir: Optional[str]) -> Dict[str, Any]:
    from meta.tools import metadata_model_lint
    result = metadata_model_lint.run_lint(docs=docs, schema_dir=schema_dir)
    return {
        'ok': result['ok'],
        'summary': result['summary'],
        'violations': result['violations'],
        'exemptions': result['exemptions'],
    }


def _run_identity_pack(root: Path) -> Dict[str, Any]:
    from meta.tools import masterdata_relation_lint
    issues = masterdata_relation_lint.collect_issues(root)
    return {
        'ok': not issues,
        'summary': {'issues': len(issues)},
        'issues': issues,
    }


def run_report(root: Optional[Path] = None,
               *, docs: Optional[Sequence[Tuple[str, Any]]] = None,
               schema_dir: Optional[str] = None,
               skip: Sequence[str] = (),
               fast: bool = False) -> Dict[str, Any]:
    """执行域 pack 与门禁，返回统一审计报告（可序列化为 JSON）。

    ``fast=True`` 时由专属 hook 拦截的检查（ui_view_config/declaration_gate 与
    生成物漂移 sync_schema/tenant_tables/uid_type_codes/party_merge_registry）
    不重复执行，报告保留条目标记 ``skipped`` 并注明拦截方；域 pack 与
    org_domain 配置校验仍全量执行，审计/CI 默认全量执行。
    """
    root = Path(root or ROOT)
    skipped = {str(item).strip() for item in skip if str(item).strip()}
    started = time.monotonic()

    packs: Dict[str, Dict[str, Any]] = {}
    pack_errors: List[str] = []
    if 'org' not in skipped:
        packs['org'] = _run_org_pack(docs, schema_dir)
    if 'identity' not in skipped:
        packs['identity'] = _run_identity_pack(root)

    def run_in_process(check_id: str, runner) -> Dict[str, Any]:
        check_started = time.monotonic()
        try:
            errors = list(runner())
            return {
                'id': check_id,
                'ok': not errors,
                'duration_ms': int((time.monotonic() - check_started) * 1000),
                'errors': errors,
            }
        except Exception as exc:  # noqa: BLE001
            return {
                'id': check_id,
                'ok': False,
                'duration_ms': int((time.monotonic() - check_started) * 1000),
                'errors': ['%s: %s' % (type(exc).__name__, exc)],
            }

    in_process = (
        ('ui_view_config', lambda: _check_ui_view_config(docs)),
        ('declaration_gate', _check_declaration_gate),
        ('org_domain', _check_org_domain),
    )
    # fast 模式下由专属 pre-commit hook 拦截的检查（报告仍显式标记 skipped）
    fast_delegate_hooks = {
        'ui_view_config': 'pre-commit hook ui-view-config',
        'declaration_gate': 'pre-commit hook declaration-gate',
    }

    def run_artifact(check_id: str, argv: Tuple[str, ...]) -> Dict[str, Any]:
        entry = _run_subprocess(argv, root)
        entry['id'] = check_id
        return entry

    # 保持顺序：先进程内、后生成物；并行执行压缩总耗时（门禁预算）
    task_fns = []
    for check_id, runner in in_process:
        if check_id in skipped:
            continue
        if fast and check_id in fast_delegate_hooks:
            continue
        task_fns.append((check_id, lambda runner=runner, cid=check_id: run_in_process(cid, runner)))
    for check_id, argv in ARTIFACT_CHECKS:
        if check_id in skipped:
            continue
        if fast:
            continue
        task_fns.append((check_id, lambda argv=argv, cid=check_id: run_artifact(cid, argv)))
    checks: List[Dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(fn) for _, fn in task_fns]
        for future in futures:
            checks.append(future.result())
    if fast:
        for check_id, _runner in in_process:
            if check_id in skipped or check_id not in fast_delegate_hooks:
                continue
            checks.append({
                'id': check_id,
                'ok': True,
                'skipped': True,
                'duration_ms': 0,
                'errors': [],
                'note': 'fast 模式跳过：由 %s 拦截' % fast_delegate_hooks[check_id],
            })
        for check_id, _argv in ARTIFACT_CHECKS:
            if check_id in skipped:
                continue
            checks.append({
                'id': check_id,
                'ok': True,
                'skipped': True,
                'duration_ms': 0,
                'errors': [],
                'note': 'fast 模式跳过：由专属门禁（pre-commit hook / agent_done 检查）拦截',
            })

    failed = [name for name, pack in packs.items() if not pack.get('ok')]
    failed.extend(item['id'] for item in checks if not item.get('ok'))
    skipped_ids = list(skipped) + [
        item['id'] for item in checks if item.get('skipped')]
    org_violations = sum(
        len(pack.get('violations') or ()) for pack in packs.values()
    ) + sum(len(pack.get('issues') or ()) for pack in packs.values())
    check_errors = sum(len(item.get('errors') or ()) for item in checks)
    return {
        'ok': not failed,
        'root': str(root),
        'generated_at': datetime.datetime.now(
            datetime.timezone.utc).isoformat(timespec='seconds'),
        'duration_ms': int((time.monotonic() - started) * 1000),
        'packs': packs,
        'checks': checks,
        'summary': {
            'packs': len(packs),
            'checks': len(checks),
            'failed': failed,
            'skipped': skipped_ids,
            'profile': 'fast' if fast else 'full',
            'violations': org_violations,
            'check_errors': check_errors,
            'objects': (packs.get('org', {}).get('summary') or {}).get('objects', 0),
            'pack_errors': pack_errors,
        },
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='元数据审计单一出口（L-M9）')
    parser.add_argument('--root', default=str(ROOT))
    parser.add_argument('--schema-dir', default=None)
    parser.add_argument('--skip', default='', help='跳过的 pack/check id（逗号分隔）')
    parser.add_argument('--fast', action='store_true',
                        help='快速模式：跳过生成物子进程检查（由专属 hook 拦截）')
    parser.add_argument('--json', action='store_true', help='stdout 输出 JSON 报告')
    parser.add_argument('--out', default=None, help='将 JSON 报告写入文件')
    args = parser.parse_args(argv)

    report = run_report(
        Path(args.root), schema_dir=args.schema_dir,
        skip=[item for item in args.skip.split(',') if item.strip()],
        fast=args.fast)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for name, pack in report['packs'].items():
            if pack.get('ok'):
                print('[OK] pack:%s' % name)
            else:
                print('[FAIL] pack:%s' % name)
                for item in (pack.get('violations') or pack.get('issues') or ())[:20]:
                    print('     %s' % json.dumps(item, ensure_ascii=False))
        for item in report['checks']:
            tag = 'OK' if item.get('ok') else 'FAIL'
            print('[%s] check:%s (%sms)' % (tag, item['id'], item.get('duration_ms', 0)))
            if not item.get('ok'):
                for line in (item.get('errors') or ())[:20]:
                    print('     %s' % line)
        summary = report['summary']
        print('ssot_lint: %s | packs=%d checks=%d violations=%d check_errors=%d duration=%dms' % (
            'OK' if report['ok'] else 'FAIL', summary['packs'], summary['checks'],
            summary['violations'], summary['check_errors'], report['duration_ms']))
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
