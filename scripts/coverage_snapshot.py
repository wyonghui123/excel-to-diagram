# -*- coding: utf-8 -*-
"""coverage_snapshot.py — 覆盖率采集/快照一键化（v5.61）

背景：覆盖率采集此前是三段手工命令（清数据 → test.py 跑批 → combine/json），
并且基线数字靠人工抄进 meta/tests/_tools/COVERAGE_BASELINE.md，已出现两次口径漂移
（73.6% / 71.1% 手抄、旧数据含已删模块导致 report 直接 exit 1）。

本脚本把整条链路收成一条命令，并**只用 coverage JSON 的原子字段**计算百分比，
避免 `coverage report` 的 Cover 混合列被误当成行覆盖：

    行覆盖   = covered_lines / num_statements
    分支覆盖 = (num_branches - missing_branches) / num_branches

用法（在 excel-to-diagram 下）：

    # 全量行覆盖（夜间基线，约 55 分钟）
    python scripts/coverage_snapshot.py --mode line --scope all

    # 全量分支覆盖
    python scripts/coverage_snapshot.py --mode branch --scope all

    # PR 影响面（变更驱动，只跑 git diff 命中的测试）
    python scripts/coverage_snapshot.py --mode line --scope changed

    # 只分析已有 JSON（不重新采集），附带高杠杆缺口清单
    python scripts/coverage_snapshot.py --mode branch --from-json test_temp/coverage-branch.json --gaps

产物：
    test_temp/coverage-<mode>.json           # 原子数据（交给下游脚本/Codecov）
    test_temp/coverage_snapshot_<mode>.md    # 可直接贴进基线文档的 md 片段
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TEST_TEMP = PROJECT_ROOT / 'test_temp'
TEST_ENTRY = PROJECT_ROOT / 'scripts' / 'test_entry.py'
BOOTSTRAP = PROJECT_ROOT / 'scripts' / 'coverage_bootstrap'

# 口径 → 配置文件（两份配置除 branch/data_file 外完全一致，见 .coveragerc[.branch]）
RC_FILES = {
    'line': PROJECT_ROOT / '.coveragerc',
    'branch': PROJECT_ROOT / '.coveragerc.branch',
}

# 高杠杆阈值：语句多且覆盖率低才算收益高（小文件 0% 没有杠杆）
GAP_MIN_STATEMENTS = 300
GAP_MAX_COVERAGE = 60.0


def _run(cmd, env=None):
    """执行子命令，失败即退出（避免「假装成功」的覆盖率快照）。"""
    proc = subprocess.run(cmd, cwd=str(PROJECT_ROOT), env=env)
    if proc.returncode != 0:
        sys.exit(f'[SNAPSHOT] 命令失败(exit={proc.returncode}): {" ".join(str(c) for c in cmd)}')


def _coverage_cmd(*args):
    return [sys.executable, '-m', 'coverage', *args]


def _collect_env(mode: str) -> dict:
    env = dict(os.environ)
    env['COVERAGE_PROCESS_START'] = str(RC_FILES[mode])
    # 保留既有 PYTHONPATH，避免覆盖 --port 等场景注入的路径
    prev = env.get('PYTHONPATH', '')
    env['PYTHONPATH'] = str(BOOTSTRAP) + (os.pathsep + prev if prev else '')
    return env


def _resolve_changed_base(base: str) -> str:
    """[D14-15] changed 范围默认基线：显式 --base > CI 基准分支 > 本地 main > HEAD~1。

    以前固定让 test_entry 用默认 HEAD：提交后工作区干净 → 0 变更 → 采集空数据
    仍然 exit 0，覆盖率门禁被静默放行。
    """
    if base:
        return base
    ci_base = os.environ.get('GITHUB_BASE_REF', '').strip()
    candidates = [f'origin/{ci_base}'] if ci_base else []
    candidates += ['origin/main', 'main', 'HEAD~1']
    for candidate in candidates:
        proc = subprocess.run(
            ['git', 'rev-parse', '--verify', '--quiet', candidate],
            cwd=str(PROJECT_ROOT), capture_output=True)
        if proc.returncode == 0:
            return candidate
    return 'HEAD'


def _test_cmd(scope: str, paths: str, base: str = '') -> list:
    if scope == 'all':
        return [sys.executable, str(TEST_ENTRY), '--all', '--chunks', '8', '--no-perf-gate']
    if scope == 'changed':
        resolved = _resolve_changed_base(base)
        return [sys.executable, str(TEST_ENTRY), '--changed', '--base', resolved]
    if scope == 'file':
        if not paths:
            sys.exit('[SNAPSHOT] --scope file 需要 --paths <a,b>')
        return [sys.executable, str(TEST_ENTRY), '--file', paths]
    sys.exit(f'[SNAPSHOT] 未知 --scope: {scope}')


def collect(mode: str, scope: str, paths: str, base: str = '') -> Path:
    """清数据 → 跑测 → combine → json。返回 JSON 路径。"""
    rc = str(RC_FILES[mode])
    TEST_TEMP.mkdir(exist_ok=True)

    # 1. 清旧数据：删模块后旧 .coverage 会引用不存在的文件，report/json 直接 exit 1
    _run(_coverage_cmd('erase', '--rcfile', rc))

    # 2. 采集
    _run(_test_cmd(scope, paths, base), env=_collect_env(mode))

    # 3. 合并并行片段（无数据时 combine 返回 0 但会提示，不影响后续 --fail-under 判断）
    _run(_coverage_cmd('combine', '--rcfile', rc))

    # 4. 落 JSON（原子字段，供百分比计算与下游消费）
    out = TEST_TEMP / f'coverage-{mode}.json'
    _run(_coverage_cmd('json', '--rcfile', rc, '-o', str(out)))
    return out


def _pct(numerator: float, denominator: float) -> float:
    return round(100.0 * numerator / denominator, 1) if denominator else 0.0


def summarize(data: dict) -> dict:
    tot = data['totals']
    stmts = tot['num_statements']
    covered = tot['covered_lines']
    # 行口径的 JSON 不含 num_branches / missing_branches 键，故一律 get 兜底
    branches = tot.get('num_branches', 0)
    miss_br = tot.get('missing_branches', 0)
    return {
        'statements': stmts,
        'covered_lines': covered,
        'missing_lines': tot['missing_lines'],
        'line_pct': _pct(covered, stmts),
        'branches': branches,
        'missing_branches': miss_br,
        'branch_pct': _pct(branches - miss_br, branches) if branches else None,
        'files': len(data['files']),
        'zero_files': sum(1 for v in data['files'].values()
                          if v['summary']['num_statements'] and not v['summary']['covered_lines']),
    }


def gaps(data: dict, top: int = 20) -> list:
    """高杠杆缺口：语句数 ≥ GAP_MIN_STATEMENTS 且行覆盖 < GAP_MAX_COVERAGE。"""
    rows = []
    for path, v in data['files'].items():
        s = v['summary']
        if s['num_statements'] < GAP_MIN_STATEMENTS:
            continue
        cov = _pct(s['covered_lines'], s['num_statements'])
        if cov >= GAP_MAX_COVERAGE:
            continue
        branches = s.get('num_branches', 0)
        rows.append({
            'file': path.replace('\\', '/'),
            'statements': s['num_statements'],
            'missing': s['missing_lines'],
            'line_pct': cov,
            'branches': branches,
            'branch_pct': (_pct(branches - s.get('missing_branches', 0), branches)
                           if branches else None),
        })
    rows.sort(key=lambda r: -r['missing'])
    return rows[:top]


def render_md(mode: str, summary: dict, gap_rows: list, source: str) -> str:
    lines = [
        f'### 覆盖率快照（{mode} 口径，source={source}）',
        '',
        '| 指标 | 值 |',
        '|---|---|',
        f'| 语句数（分母） | {summary["statements"]:,} |',
        f'| 已执行语句 | {summary["covered_lines"]:,} |',
        f'| 未执行语句 | {summary["missing_lines"]:,} |',
        f'| **行覆盖** | **{summary["line_pct"]}%** |',
    ]
    if summary['branches']:
        lines += [
            f'| 分支数 | {summary["branches"]:,} |',
            f'| 未覆盖分支 | {summary["missing_branches"]:,} |',
            f'| **分支覆盖** | **{summary["branch_pct"]}%** |',
        ]
    lines += [
        f'| 纳入文件数 | {summary["files"]:,} |',
        f'| 0% 文件数 | {summary["zero_files"]:,} |',
        '',
        '> 百分比均由 JSON 原子字段计算（行=covered_lines/num_statements，'
        '分支=(num_branches-missing_branches)/num_branches），不使用 `coverage report` 的 Cover 混合列。',
    ]
    if gap_rows:
        lines += [
            '',
            f'#### 高杠杆缺口（语句 ≥{GAP_MIN_STATEMENTS} 且行覆盖 <{GAP_MAX_COVERAGE:.0f}%，按未执行行排序）',
            '',
            '| 文件 | 语句 | 未执行 | 行覆盖 | 分支 | 分支覆盖 |',
            '|---|--:|--:|--:|--:|--:|',
        ]
        for r in gap_rows:
            bp = f'{r["branch_pct"]}%' if r['branch_pct'] is not None else '-'
            lines.append(f'| `{r["file"]}` | {r["statements"]} | {r["missing"]} | '
                         f'{r["line_pct"]}% | {r["branches"]} | {bp} |')
        total_missing = sum(r['missing'] for r in gap_rows)
        lines += ['', f'合计未执行 **{total_missing:,}** 行（占全仓缺失的 '
                      f'{_pct(total_missing, summary["missing_lines"])}%）。']
    return '\n'.join(lines) + '\n'


def main() -> None:
    parser = argparse.ArgumentParser(description='覆盖率采集 + 快照（行/分支双口径）')
    parser.add_argument('--mode', choices=('line', 'branch'), default='line')
    parser.add_argument('--scope', choices=('all', 'changed', 'file'), default='all',
                        help='all=全量（夜间基线）, changed=git diff 影响面（PR）, file=指定文件')
    parser.add_argument('--paths', default='', help='--scope file 时的目标，逗号分隔')
    parser.add_argument('--base', default='',
                        help='--scope changed 的比较基线（默认 origin/main 等，禁止空 diff 放行）')
    parser.add_argument('--from-json', metavar='PATH', default='',
                        help='跳过采集，直接分析已有 coverage JSON')
    parser.add_argument('--gaps', action='store_true', help='输出高杠杆缺口清单')
    parser.add_argument('--top', type=int, default=20, help='缺口清单条数（默认 20）')
    parser.add_argument('--no-write', action='store_true', help='只打印，不写 md 文件')
    args = parser.parse_args()

    if args.from_json:
        json_path = Path(args.from_json)
        if not json_path.is_absolute():
            json_path = PROJECT_ROOT / json_path
        source = str(json_path.relative_to(PROJECT_ROOT)) if json_path.is_relative_to(PROJECT_ROOT) else str(json_path)
    else:
        source = f'test.py --scope {args.scope}'
        json_path = collect(args.mode, args.scope, args.paths, args.base)

    with json_path.open(encoding='utf-8') as f:
        data = json.load(f)

    summary = summarize(data)
    if not args.from_json and summary['statements'] <= 0:
        sys.exit('[SNAPSHOT] 采集结果为空（0 条可覆盖语句）：--changed 未命中或测试未采集到覆盖，'
                 '拒绝产出“通过”快照')
    gap_rows = gaps(data, args.top) if args.gaps else []
    report = render_md(args.mode, summary, gap_rows, source)

    print(report)
    if not args.no_write:
        out_md = TEST_TEMP / f'coverage_snapshot_{args.mode}.md'
        out_md.write_text(report, encoding='utf-8')
        print(f'[SNAPSHOT] md 片段已写入: {out_md}')
    if not args.from_json:
        print(f'[SNAPSHOT] JSON: {json_path}')


if __name__ == '__main__':
    main()
