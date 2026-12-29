# -*- coding: utf-8 -*-
"""[AIE-03 2026-12-27] 一致性门禁单进程编排（合并 25 个旧 pre-commit 钩子）。

依据: docs/specs/spec-agent-iteration-efficiency-2026-12-27.md §3 AIE-03。

设计:
- 每个 step 复用既有工具入口（直接 import 模块并调用其 main()），**不复制任何判定逻辑**；
- 单进程内先 register_from_directory 预热一次，后续 step 共享 yaml_loader 的对象缓存；
- --changed-only（默认）按 `git diff --cached --name-only` 匹配各 step 的 files 正则；
  staged 列表为空时（如 `pre-commit run --all-files`）按全量执行，保证对照有效；
- --all 强制全跑；任一 step FAIL 不中断，跑完其余 step 后统一汇总并 exit 1；
- 输出: `[PASS] step (0.8s)` / `[FAIL] step: <首条错误> (1.2s)` + 尾部总结。

用法:
    python -m meta.tools.consistency_gate --changed-only
    python -m meta.tools.consistency_gate --all
    python -m meta.tools.consistency_gate --all --json
    python -m meta.tools.consistency_gate --list
"""
from __future__ import annotations

import argparse
import contextlib
import importlib
import importlib.util
import inspect
import io
import json
import re
import subprocess
import sys
import time
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Step:
    step_id: str
    target: str                      # 'meta.tools.xxx' 模块名 或 'scripts/xxx.py' 脚本路径
    args: Tuple[str, ...]            # 全量模式参数
    file_regex: str
    always_run: bool = False
    changed_args: Optional[Tuple[str, ...]] = None  # 增量模式参数（默认同 args）


# 顺序与原 .pre-commit-config.yaml 中钩子声明顺序一致
STEPS: Tuple[Step, ...] = (
    Step('schema-drift', 'meta.tools.sync_schema',
         ('--check', '--against', 'snapshot', '--tracked-only'),
         r'^meta/schemas/.*\.(yaml|yml|sql)$'),
    Step('tenant-tables-drift', 'tools/gen_tenant_tables.py',
         ('--check', '--tracked-only'),
         r'^(meta/schemas/.*\.ya?ml|tools/gen_tenant_tables\.py|meta/core/tenant_tables_generated\.py)$'),
    Step('uid-type-codes-drift', 'tools/gen_uid_type_codes.py',
         ('--check', '--tracked-only'),
         r'^(meta/schemas/.*\.ya?ml|meta/core/uid_scope\.py|tools/gen_uid_type_codes\.py|meta/uid_type_codes\.yaml)$'),
    Step('layering-domain-guard', 'meta.tools.layering_domain_guard',
         (),
         r'^(meta/schemas/.*\.ya?ml|meta/tests/layering_baseline\.json|meta/services/.*\.py)$',
         changed_args=('--changed-only',)),
    Step('message-catalog-check', 'meta.core.message_catalog',
         ('--check',),
         r'^(meta/messages/.*\.ya?ml|meta/core/message_catalog\.py|meta/core/error_codes\.py)$'),
    Step('declaration-gate', 'meta.tools.declaration_gate',
         (),
         r'^(meta/schemas/.*\.ya?ml|meta/core/declaration_(schema|consumers)\.py|meta/core/relation_contract\.py)$'),
    Step('party-merge-registry', 'meta.tools.party_merge_registry',
         ('--check',),
         r'^(meta/schemas/.*\.ya?ml|meta/generated/party_merge_registry\.json|meta/tools/party_merge_registry\.py|meta/core/party_merge_registry\.py)$'),
    Step('legacy-registry', 'meta.tools.legacy_registry',
         ('--check',),
         r'^(meta/config/(org|identity)_domain\.yaml|meta/generated/legacy_registry\.json|meta/tools/legacy_registry\.py|meta/core/legacy_registry\.py)$'),
    Step('capability-matrix-drift', 'meta.tools.gen_capability_matrix',
         ('--check',),
         r'^(meta/schemas/.*\.ya?ml|meta/config/bo_capability_baseline\.yaml|meta/generated/bo_capability_matrix\.yaml|meta/tools/gen_capability_matrix\.py)$'),
    Step('expense-ui-config-drift', 'meta.tools.gen_expense_ui_config',
         ('--check',),
         r'^(meta/schemas/expense_.*\.ya?ml|meta/generated/expense_menus\.json|src/generated/expense.*|meta/tools/gen_expense_ui_config\.py)$'),
    Step('masterdata-registry-drift', 'meta.tools.masterdata_registry',
         ('--check',),
         r'^(meta/schemas/.*\.ya?ml|meta/config/masterdata_.*\.ya?ml|meta/quality/rules/.*\.ya?ml|meta/generated/masterdata_registry\.json|meta/tools/masterdata_registry\.py|meta/core/masterdata_registry\.py)$'),
    Step('rule-catalog-drift', 'meta.tools.rule_catalog',
         ('--check',),
         r'^(meta/schemas/.*\.ya?ml|meta/schemas/\.rule_ids_snapshot\.json|meta/config/.*\.ya?ml|meta/generated/(rule_catalog|rule_execution_matrix)\.json|meta/tools/(rule_catalog|rule_execution_matrix)\.py|meta/core/rule_ids\.py)$'),
    Step('rule-data-config-matrix-drift', 'meta.tools.rule_data_config_matrix',
         ('--check',),
         r'^(meta/schemas/.*\.ya?ml|meta/config/.*\.ya?ml|meta/generated/rule_data_config_matrix\.json|meta/tools/rule_data_config_matrix\.py)$'),
    Step('rule-execution-matrix-drift', 'meta.tools.rule_execution_matrix',
         ('--check',),
         r'^(meta/schemas/.*\.ya?ml|meta/generated/rule_execution_matrix\.json|meta/config/rule_execution_exemptions\.json|meta/tools/rule_execution_matrix\.py|meta/core/rule_ids\.py|meta/services/.*\.py)$'),
    Step('rule-test-matrix-drift', 'meta.tools.rule_test_matrix',
         ('--check',),
         r'^(meta/schemas/.*\.ya?ml|meta/generated/rule_test_matrix\.json|meta/tests/generated/.*|meta/tools/rule_test_matrix\.py)$'),
    Step('state-field-matrix-drift', 'meta.tools.gen_state_field_matrix',
         ('--check',),
         r'^(meta/schemas/.*\.ya?ml|meta/generated/state_field_matrix\.yaml|meta/tools/gen_state_field_matrix\.py)$'),
    Step('state-codes-drift', 'meta.tools.sync_state_catalog',
         ('--check-codes',),
         r'^(meta/schemas/.*\.ya?ml|meta/generated/state_codes\.py|meta/tools/sync_state_catalog\.py)$'),
    Step('doc-flow-rules-drift', 'meta.tools.doc_flow_rule_catalog',
         ('--check',),
         r'^(meta/config/doc_flow_rules/.*\.ya?ml|meta/generated/doc_flow_rules\.py|meta/tools/doc_flow_rule_catalog\.py)$'),
    Step('masterdata-target', 'meta.tools.masterdata_target_contract',
         ('--check',),
         r'^(meta/schemas/.*\.ya?ml|meta/config/(masterdata_target_domain|location_domain|masterdata_baselines)\.yaml|meta/generated/masterdata_target_(graph|report)\.json|meta/(core|tools)/masterdata_target_contract\.py)$'),
    Step('masterdata-declaration-lint', 'meta.tools.masterdata_lint',
         ('--rule', 'MDL-05,MDL-06,MDL-07'),
         r'^(meta/schemas/.*\.ya?ml|meta/masterdata/lint_rules/(declarations|registry)\.py|meta/tools/masterdata_lint\.py)$'),
    Step('ui-view-config', 'meta.tools.validate_ui_view_config',
         (),
         r'^(meta/schemas/.*\.ya?ml|meta/tools/ui_view_config\.schema\.json)$'),
    Step('ssot-lint', 'meta.tools.ssot_lint',
         ('--fast',),
         r'^(meta/schemas/.*\.ya?ml|meta/config/(org|identity)_domain\.yaml|meta/config/(masterdata_target_domain|location_domain|masterdata_baselines)\.yaml|meta/config/artifact_registry\.yaml|meta/generated/.*|meta/core/(org_domain|org_guards|guard_registry|transition_engine|yaml_loader|declaration_(schema|consumers)|legacy_registry|relation_contract|schema_generator|masterdata_target_contract)\.py|meta/core/interceptors/declarative_guard_interceptor\.py|meta/tools/(ssot_lint|metadata_model_lint|org_model_lint|validate_ui_view_config|declaration_gate|org_domain|masterdata_relation_lint|legacy_registry|masterdata_target_contract)\.py|meta/migrations/v\d+__.*(enums|employee_master).*\.py)$'),
    Step('ptom-gate', 'meta.tools.ptom_gate',
         ('--strict', '--check',
          'PTOM-01,PTOM-02,PTOM-03,PTOM-04,PTOM-05,PTOM-06,PTOM-07,PTOM-08,PTOM-09,PTOM-10,'
          'PTOM-11,PTOM-12,OC-01,OC-02,OC-03,OC-04,OC-05,OC-06,OC-07,OC-08,OC-09,OC-10'),
         r'^(meta/schemas/.*\.ya?ml|meta/config/ptom_.*\.yaml|meta/tools/(ptom_gate|metadata_gate|schema_lint)\.py|meta/core/(task_event_schema|workflow_store|workflow_engine|child_task|event_contract|event_outbox)\.py|meta/services/.*\.py|meta/tests/architecture/test_(ptom_gate|object_contract_guard|object_boundary_guard|task_derivation_guard|approval_projection_guard|event_write_entry_guard)\.py)$'),
    Step('specs-index', 'scripts/gen_specs_index.py',
         (),
         r'^docs/specs/.*\.md$'),
    Step('dirty-baseline', 'scripts/dirty_baseline.py',
         ('check', '--staged'),
         r'^$',  # 仅 always_run 生效
         always_run=True),
)

STEP_IDS: Tuple[str, ...] = tuple(s.step_id for s in STEPS)


def step_cli_command(step: Step, incremental: bool = False) -> List[str]:
    """返回与旧 pre-commit hook 等价的独立进程命令（供对照脚本使用）。"""
    args = step.changed_args if (incremental and step.changed_args is not None) else step.args
    if step.target.endswith('.py'):
        script_path = Path(step.target)
        if not script_path.is_absolute():
            script_path = ROOT / script_path
        cmd = [sys.executable, str(script_path)]
    else:
        cmd = [sys.executable, '-m', step.target]
    return cmd + list(args)


def staged_changed_files(root: Path = ROOT) -> Optional[List[str]]:
    """读取 staged 文件列表；git 不可用时返回 None（调用方按全量保守处理）。"""
    try:
        proc = subprocess.run(
            ['git', 'diff', '--cached', '--name-only'],
            cwd=str(root), capture_output=True, text=True,
            encoding='utf-8', errors='replace')
    except OSError:
        return None
    if proc.returncode != 0:
        return None
    return [ln.strip().replace('\\', '/') for ln in proc.stdout.splitlines() if ln.strip()]


def select_steps(steps: Sequence[Step], changed_files: Sequence[str],
                 all_mode: bool) -> List[Tuple[Step, bool]]:
    """返回 [(step, incremental)]；incremental 决定该 step 用 changed_args 还是 args。"""
    selected: List[Tuple[Step, bool]] = []
    for step in steps:
        if all_mode:
            selected.append((step, False))
            continue
        if step.always_run:
            selected.append((step, False))
            continue
        if any(re.search(step.file_regex, path) for path in changed_files):
            selected.append((step, True))
    return selected


def _load_target(target: str):
    if not target.endswith('.py'):
        return importlib.import_module(target)
    script_path = Path(target)
    if not script_path.is_absolute():
        script_path = ROOT / target
    mod_name = '_aie_gate_script_' + re.sub(r'[^0-9a-zA-Z_]', '_', target)
    if mod_name in sys.modules:
        return sys.modules[mod_name]
    scripts_dir = str(script_path.parent)
    added = scripts_dir not in sys.path
    if added:
        sys.path.insert(0, scripts_dir)
    try:
        spec = importlib.util.spec_from_file_location(mod_name, str(script_path))
        if spec is None or spec.loader is None:
            raise ImportError('无法加载脚本: %s' % target)
        module = importlib.util.module_from_spec(spec)
        sys.modules[mod_name] = module
        try:
            spec.loader.exec_module(module)
        except Exception:
            sys.modules.pop(mod_name, None)
            raise
        return module
    finally:
        if added and scripts_dir in sys.path:
            sys.path.remove(scripts_dir)


def _accepts_argv(main_fn) -> bool:
    try:
        sig = inspect.signature(main_fn)
    except (TypeError, ValueError):
        return False
    return any(p.kind in (inspect.Parameter.POSITIONAL_ONLY,
                          inspect.Parameter.POSITIONAL_OR_KEYWORD)
               for p in sig.parameters.values())


def invoke_step(step: Step, incremental: bool) -> Tuple[int, str, float]:
    """单进程调用 step 的 main()；返回 (rc, 输出文本, 耗时秒)。"""
    args = step.changed_args if (incremental and step.changed_args is not None) else step.args
    start = time.perf_counter()
    out = io.StringIO()
    err = io.StringIO()
    rc = 1
    old_argv = list(sys.argv)
    try:
        module = _load_target(step.target)
        main_fn = getattr(module, 'main', None)
        if main_fn is None:
            return 1, '模块缺少 main(): %s' % step.target, time.perf_counter() - start
        sys.argv = ['consistency-gate'] + list(args)
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                if _accepts_argv(main_fn):
                    value = main_fn(list(args))
                else:
                    value = main_fn()
            except SystemExit as exc:
                code = exc.code
                if code is None or code == 0:
                    value = 0
                elif isinstance(code, int):
                    value = code
                else:
                    err.write(str(code) + '\n')
                    value = 1
            except Exception:  # noqa: BLE001 - 单 step 异常不拖垮其余 step
                err.write(traceback.format_exc())
                value = 1
        rc = value if isinstance(value, int) else (0 if not value else 1)
    except Exception:  # noqa: BLE001 - import 失败同样记为 FAIL
        err.write(traceback.format_exc())
        rc = 1
    finally:
        sys.argv = old_argv
    text = out.getvalue()
    if err.getvalue():
        text = (text + ('\n' if text and not text.endswith('\n') else '')
                + err.getvalue())
    return rc, text, time.perf_counter() - start


def first_error_line(text: str) -> str:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not lines:
        return 'exit non-zero（无输出）'
    for ln in lines:
        low = ln.lower()
        if ('fail' in low or 'error' in low or 'traceback' in low
                or '不一致' in ln or '缺失' in ln or '漂移' in ln):
            return ln[:200]
    return lines[-1][:200]


def _warm_registry(quiet: bool = False) -> float:
    start = time.perf_counter()
    sink = io.StringIO()
    try:
        from meta.core.yaml_loader import register_from_directory
        if quiet:
            with contextlib.redirect_stdout(sink):
                register_from_directory(str(ROOT / 'meta' / 'schemas'))
        else:
            register_from_directory(str(ROOT / 'meta' / 'schemas'))
    except Exception as exc:  # noqa: BLE001 - 预热失败不阻断 step 自身加载
        print('[consistency-gate] warmup skipped: %s' % exc)
    return time.perf_counter() - start


def run_gate(all_mode: bool = False, changed_files: Optional[Sequence[str]] = None,
             steps: Sequence[Step] = STEPS, quiet: bool = False) -> dict:
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))

    note = ''
    if not all_mode:
        if changed_files is None:
            changed_files = staged_changed_files(ROOT)
        if changed_files is None:
            all_mode = True
            note = 'staged 列表不可用，按全量执行'
        elif not changed_files:
            all_mode = True
            note = 'staged 文件为空，按全量执行'

    selected = select_steps(steps, changed_files or (), all_mode)
    results: List[dict] = []
    total_start = time.perf_counter()
    warm_seconds = 0.0
    if selected and not quiet:
        warm_seconds = _warm_registry()
        print('[consistency-gate] warmup register_from_directory %.2fs%s'
              % (warm_seconds, (' | ' + note) if note else ''), flush=True)
    elif selected:
        warm_seconds = _warm_registry(quiet=True)

    for step, incremental in selected:
        rc, text, seconds = invoke_step(step, incremental)
        status = 'PASS' if rc == 0 else 'FAIL'
        result = {
            'step': step.step_id,
            'status': status,
            'rc': rc,
            'seconds': round(seconds, 2),
            'incremental': incremental,
            'args': list(step.changed_args if (incremental and step.changed_args is not None)
                         else step.args),
        }
        if rc != 0:
            result['error'] = first_error_line(text)
        results.append(result)
        if not quiet:
            if rc == 0:
                print('[PASS] %s (%.2fs)' % (step.step_id, seconds), flush=True)
            else:
                print('[FAIL] %s: %s (%.2fs)'
                      % (step.step_id, result['error'], seconds), flush=True)

    failed = [r for r in results if r['status'] == 'FAIL']
    skipped = len(steps) - len(results)
    summary = {
        'mode': 'all' if all_mode else 'changed-only',
        'total_steps': len(steps),
        'executed': len(results),
        'skipped': skipped,
        'passed': len(results) - len(failed),
        'failed': len(failed),
        'seconds': round(time.perf_counter() - total_start, 2),
        'warmup_seconds': round(warm_seconds, 2),
        'results': results,
    }
    if not quiet:
        print('[consistency-gate] 模式=%s 执行 %d / 跳过 %d / PASS %d / FAIL %d 总耗时 %.2fs'
              % (summary['mode'], summary['executed'], skipped, summary['passed'],
                 summary['failed'], summary['seconds']), flush=True)
    return summary


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='AIE-03 一致性门禁（单进程）')
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--changed-only', action='store_true',
                       help='按 git staged 文件匹配 step（默认）')
    group.add_argument('--all', action='store_true', help='强制执行全部 step')
    parser.add_argument('--list', action='store_true', help='列出全部 step')
    parser.add_argument('--json', action='store_true', help='输出 JSON 摘要')
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.list:
        for step in STEPS:
            print('%s\t%s %s\talways_run=%s\tfiles=%s'
                  % (step.step_id, step.target, ' '.join(step.args),
                     step.always_run, step.file_regex))
        return 0

    summary = run_gate(all_mode=args.all, quiet=args.json)
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 1 if summary['failed'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
