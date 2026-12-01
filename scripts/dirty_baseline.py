# -*- coding: utf-8 -*-
"""在途改动归属基线（多会话共享 main 工作树时区分「我改的 / 别人改的」）。

背景：多个 Agent 会话共用同一个 main 工作树时，`git status` 里混着所有人的
未提交改动。归集提交或解读测试/漂移告警时，无法判断某文件是不是本会话所为。

用法：
  python scripts/dirty_baseline.py save              # 会话开始时记录一次基线
  python scripts/dirty_baseline.py status            # 查看新增 / 基线内 / 已清理
  python scripts/dirty_baseline.py check --staged    # 提交前检查（pre-commit 调用）

会话标识：环境变量 AGENT_NAME，其次 AGENT_PORT，缺省为 main。
基线文件：.runtime/dirty_baseline_<label>.json（已 gitignore，仅本机有效）。
"""
import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATE_DIR = ROOT / '.runtime'


def _label() -> str:
    raw = os.environ.get('AGENT_NAME') or (
        f"port{os.environ['AGENT_PORT']}" if os.environ.get('AGENT_PORT') else 'main')
    return re.sub(r'[^0-9A-Za-z_.-]', '_', raw)


def _state_path(label: str) -> Path:
    return STATE_DIR / f'dirty_baseline_{label}.json'


def _git(*args: str) -> str:
    return subprocess.run(
        ['git', *args], capture_output=True, text=True,
        cwd=str(ROOT), timeout=30,
    ).stdout


def _status_files() -> list:
    files = []
    for line in _git('status', '--porcelain').splitlines():
        if len(line) < 4:
            continue
        path = line[3:]
        if ' -> ' in path:  # rename: 取新路径
            path = path.split(' -> ', 1)[1]
        files.append(path.strip().strip('"'))
    return sorted(files)


def cmd_save(_args) -> int:
    label = _label()
    payload = {
        'label': label,
        'head': _git('rev-parse', '--short', 'HEAD').strip(),
        'saved_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        'files': _status_files(),
    }
    STATE_DIR.mkdir(exist_ok=True)
    _state_path(label).write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding='utf-8')
    print(f"[BASELINE] 已记录 {label}: {len(payload['files'])} 个在途文件 -> {_state_path(label).relative_to(ROOT)}")
    return 0


def _load(label: str):
    path = _state_path(label)
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


def cmd_status(_args) -> int:
    label = _label()
    baseline = _load(label)
    if baseline is None:
        print(f"[BASELINE] 无基线（{label}）：先运行 python scripts/dirty_baseline.py save")
        return 0
    base = set(baseline['files'])
    current = set(_status_files())
    new = sorted(current - base)
    kept = sorted(current & base)
    gone = sorted(base - current)
    print(f"[BASELINE] {label} @ {baseline['saved_at']} (HEAD {baseline['head']})")
    print(f"  本会话新增 {len(new)} 个（可安全提交/归因）")
    for f in new[:20]:
        print(f"    + {f}")
    print(f"  基线内在途 {len(kept)} 个（可能来自其他会话，提交前确认）")
    for f in kept[:20]:
        print(f"    = {f}")
    if gone:
        print(f"  基线内已清理/提交 {len(gone)} 个")
    return 0


def cmd_check(args) -> int:
    if not args.staged:
        print('[BASELINE] check 需要 --staged')
        return 0
    label = _label()
    baseline = _load(label)
    if baseline is None:
        return 0  # 无基线不打扰
    staged = [p.strip() for p in _git('diff', '--cached', '--name-only', '--diff-filter=ACMR').splitlines() if p.strip()]
    overlap = sorted(set(staged) & set(baseline['files']))
    if not overlap:
        return 0
    print(f"[BASELINE] [归属] staged 中有 {len(overlap)} 个文件在 {label} 会话基线内"
          f"（可能属于其他会话的在途改动）:")
    for f in overlap[:10]:
        print(f"  = {f}")
    print('  确认无误可忽略；单会话场景可先 save 再提交。')
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description='在途改动归属基线')
    sub = parser.add_subparsers(dest='cmd', required=True)
    sub.add_parser('save').set_defaults(func=cmd_save)
    sub.add_parser('status').set_defaults(func=cmd_status)
    p_check = sub.add_parser('check')
    p_check.add_argument('--staged', action='store_true')
    p_check.set_defaults(func=cmd_check)
    args = parser.parse_args()
    return args.func(args)


if __name__ == '__main__':
    sys.exit(main())