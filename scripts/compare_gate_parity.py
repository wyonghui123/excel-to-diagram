# -*- coding: utf-8 -*-
"""[AIE-03 2026-12-27] consistency_gate 与旧 pre-commit 钩子的对照脚本。

依据: docs/specs/spec-agent-iteration-efficiency-2026-12-27.md §3 AIE-03。

做三件事:
1. 配置对照: 旧 .pre-commit-config.yaml 中每个旧钩子的 entry 是否与 gate STEPS 的
   target/参数逐项等价（对照期用于确认合并没有改判定口径）；
2. 输出对照: 旧 CLI 逐 step 独立子进程执行 vs `consistency_gate --all --json`；
3. 比对 PASS/FAIL 集合与首个错误行，打印表格并返回退出码（0=逐项一致）。

用法:
    python scripts/compare_gate_parity.py
    python scripts/compare_gate_parity.py --skip-cli   # 只做配置对照（秒级）
    python scripts/compare_gate_parity.py --json-out D:/filework/.tmp/gate_parity.json
"""
from __future__ import annotations

import argparse
import json
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from meta.tools.consistency_gate import (  # noqa: E402
    STEPS,
    first_error_line,
    step_cli_command,
)


def _load_hooks() -> dict:
    config_path = ROOT / '.pre-commit-config.yaml'
    try:
        import yaml
    except ImportError:
        return {}
    data = yaml.safe_load(config_path.read_text(encoding='utf-8')) or {}
    hooks = {}
    for repo in data.get('repos') or []:
        for hook in repo.get('hooks') or []:
            hooks[hook.get('id')] = {
                'entry': hook.get('entry', ''),
                'files': hook.get('files', ''),
                'always_run': bool(hook.get('always_run', False)),
                'stages': hook.get('stages', []),
            }
    return hooks


def _hook_entry_args(entry: str):
    tokens = shlex.split(entry)
    if tokens and tokens[0] in ('python', 'python3'):
        tokens = tokens[1:]
    if len(tokens) >= 2 and tokens[0] == '-m':
        return tokens[1], tokens[2:]
    if tokens and tokens[0].endswith('.py'):
        return tokens[0], tokens[1:]
    return (tokens[0] if tokens else ''), tokens[1:]


def compare_config(steps=STEPS, hooks=None):
    """返回 (mismatches, info) 两个列表。旧钩子已下线时只记 info 不算不一致。"""
    if hooks is None:
        hooks = _load_hooks()
    mismatches = []
    info = []
    for step in steps:
        hook = hooks.get(step.step_id)
        if hook is None:
            info.append('%s: 旧钩子已不在 .pre-commit-config.yaml（对照期后正常）' % step.step_id)
            continue
        target, args = _hook_entry_args(hook['entry'])
        expected_target = step.target
        expected_args = list(step.changed_args if step.changed_args is not None else step.args)
        if target != expected_target or args != expected_args:
            mismatches.append('%s: gate=%s %s vs hook=%s %s'
                              % (step.step_id, expected_target, expected_args,
                                 target, args))
        if hook['files'] and hook['files'] != step.file_regex:
            mismatches.append('%s: files 正则不一致\n  gate=%s\n  hook=%s'
                              % (step.step_id, step.file_regex, hook['files']))
        if hook['always_run'] != step.always_run:
            mismatches.append('%s: always_run gate=%s hook=%s'
                              % (step.step_id, step.always_run, hook['always_run']))
    return mismatches, info


def run_old_cli(steps=STEPS, timeout: int = 900):
    rows = {}
    for step in steps:
        cmd = step_cli_command(step, incremental=False)
        start = time.perf_counter()
        try:
            proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True,
                                  encoding='utf-8', errors='replace', timeout=timeout)
            rc = proc.returncode
            text = (proc.stdout or '') + '\n' + (proc.stderr or '')
        except subprocess.TimeoutExpired:
            rc = 1
            text = 'TIMEOUT after %ss' % timeout
        rows[step.step_id] = {
            'status': 'PASS' if rc == 0 else 'FAIL',
            'rc': rc,
            'seconds': round(time.perf_counter() - start, 2),
            'command': ' '.join(cmd),
            'first_error': '' if rc == 0 else first_error_line(text),
        }
        print('  old-cli %-30s %s (%.2fs)' % (step.step_id, rows[step.step_id]['status'],
                                              rows[step.step_id]['seconds']), flush=True)
    return rows


def run_gate_all(timeout: int = 1800):
    cmd = [sys.executable, '-m', 'meta.tools.consistency_gate', '--all', '--json']
    start = time.perf_counter()
    proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True,
                          encoding='utf-8', errors='replace', timeout=timeout)
    seconds = round(time.perf_counter() - start, 2)
    try:
        data = json.loads(proc.stdout or '{}')
    except json.JSONDecodeError as exc:
        raise RuntimeError('gate --json 输出无法解析: %s\nSTDOUT:\n%s\nSTDERR:\n%s'
                           % (exc, (proc.stdout or '')[:2000], (proc.stderr or '')[:2000]))
    return data, seconds, proc.returncode


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='AIE-03 gate 与旧钩子对照')
    parser.add_argument('--skip-cli', action='store_true', help='只做配置对照，不跑子进程')
    parser.add_argument('--json-out', default='', help='把对照结果写入 JSON 文件')
    args = parser.parse_args(argv)

    config_mismatches, config_info = compare_config()
    print('[1/2] 配置对照: 不一致 %d 项 / 提示 %d 项'
          % (len(config_mismatches), len(config_info)))
    for item in config_mismatches:
        print('  [CONFIG-MISMATCH] ' + item)
    for item in config_info:
        print('  [CONFIG-INFO] ' + item)

    report = {
        'config_mismatches': config_mismatches,
        'config_info': config_info,
        'steps': [],
        'parity_ok': True,
    }
    exit_code = 1 if config_mismatches else 0

    if not args.skip_cli:
        print('[2/2] 输出对照: 旧 CLI 逐 step vs consistency_gate --all ...', flush=True)
        old_rows = run_old_cli()
        gate_data, gate_seconds, gate_rc = run_gate_all()
        gate_rows = {r['step']: r for r in gate_data.get('results', [])}
        print('  gate --all: %d 步 / %d FAIL / %.2fs'
              % (gate_data.get('executed', 0), gate_data.get('failed', 0), gate_seconds))
        mismatch = 0
        print('  %-30s %-6s %-6s %-9s %s' % ('step', 'old', 'gate', 'seconds', 'match'))
        for step in STEPS:
            old = old_rows.get(step.step_id, {})
            gate = gate_rows.get(step.step_id, {})
            same = old.get('status') == gate.get('status')
            if not same:
                mismatch += 1
            print('  %-30s %-6s %-6s %-9s %s'
                  % (step.step_id, old.get('status', 'MISSING'),
                     gate.get('status', 'MISSING'),
                     '%.2f/%.2f' % (old.get('seconds', -1), gate.get('seconds', -1)),
                     'OK' if same else 'MISMATCH'))
            report['steps'].append({
                'step': step.step_id,
                'old': old,
                'gate': gate,
                'match': same,
            })
        report['gate_total_seconds'] = gate_seconds
        report['gate_rc'] = gate_rc
        report['mismatches'] = mismatch
        report['parity_ok'] = mismatch == 0 and not config_mismatches
        print('[RESULT] 输出不一致 %d 项；gate 总耗时 %.2fs（旧 CLI 逐项耗时 %.2fs）'
              % (mismatch, gate_seconds,
                 sum(r.get('seconds', 0) for r in old_rows.values())))
        if mismatch:
            exit_code = 1
        elif config_mismatches:
            exit_code = 1

    if args.json_out:
        out_path = Path(args.json_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                            encoding='utf-8')
        print('[INFO] 对照报告已写入 %s' % out_path)
    print('[DONE] parity_ok=%s' % report['parity_ok'])
    return exit_code


if __name__ == '__main__':
    raise SystemExit(main())
