# -*- coding: utf-8 -*-
"""P2 多后端测试改造：候选文件「SQLite 基线漂移」前置筛选与分类登记。

背景：大批量 PG 试跑前若不先确认 SQLite 基线，会把已经漂移（与 PG 无关）的
文件混进候选，持续稀释通过率。本脚本按「先 SQLite、后可选 PG」两阶段分批
运行 test.py，把每个候选文件登记进 JSON 清单；后续批量直接跳过已登记的
``sqlite_baseline_drift`` 文件（除非显式 ``--retest-drift``）。

用法：
  python scripts/pg_baseline_drift_screen.py --files "a.py,b.py" [--pg]
  python scripts/pg_baseline_drift_screen.py --candidates-file candidates.txt --chunk-size 15
  python scripts/pg_baseline_drift_screen.py --list-drift

约束：
  - 测试唯一入口仍是 ``python d:\\filework\\test.py``（本脚本只做调用与结果归类）；
  - ``--pg`` 阶段只运行已加入 ``TEST_READY_FILES[pg]`` 的文件，未入白名单的
    仅标记为 ``sqlite_green_pending_pg``，不会绕过 PG 门禁。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
TEST_ENTRY = ROOT.parent / 'test.py'
RESULTS_DIR = ROOT / 'test_temp'
DEFAULT_REGISTRY = (
    ROOT / 'docs' / 'specs' / 'spec-tenant-pg-rls-2026-12-16'
    / 'pg-baseline-drift-registry.json'
)

STATUS_SQLITE_DRIFT = 'sqlite_baseline_drift'
STATUS_SQLITE_GREEN = 'sqlite_green'
STATUS_PENDING_PG = 'sqlite_green_pending_pg'
STATUS_DUAL_GREEN = 'dual_green'
STATUS_PG_NEEDED = 'pg_adaptation_needed'
STATUS_RUN_ERROR = 'run_untrusted'
STATUS_UNATTRIBUTED = 'sqlite_unattributed_failure'


def _now() -> str:
    return datetime.now().isoformat(timespec='seconds')


def _normalize_target(raw: str) -> str:
    text = str(raw).strip().replace('\\', '/')
    if text.startswith('./'):
        text = text[2:]
    if '::' in text:
        text = text.split('::', 1)[0]
    if not text.startswith('meta/') and (ROOT / text).is_file():
        text = str((ROOT / text).resolve()).replace('\\', '/')
        text = text[len(str(ROOT).replace('\\', '/')) + 1:]
    return text


def _load_registry(path: Path) -> dict:
    if not path.is_file():
        return {'version': 1, 'updated_at': _now(), 'files': {}}
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError):
        return {'version': 1, 'updated_at': _now(), 'files': {}}
    data.setdefault('version', 1)
    data.setdefault('files', {})
    return data


def _save_registry(path: Path, data: dict) -> None:
    data['updated_at'] = _now()
    data['files'] = dict(sorted(data['files'].items()))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + '\n',
        encoding='utf-8',
    )


def _chunks(items: list, size: int) -> list:
    return [items[i:i + size] for i in range(0, len(items), size)]


def _read_failed_details(trace_id: str) -> list:
    """读取本轮 failed/skip 明细，只保留 outcome=failed 的记录。"""
    path = RESULTS_DIR / f'test_failed_{trace_id}.jsonl'
    if not path.is_file():
        return []
    records = []
    for line in path.read_text(encoding='utf-8', errors='replace').splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if rec.get('outcome') == 'failed':
            records.append(rec)
    return records


def _clean_error(rec: dict) -> str:
    raw = str(rec.get('error') or '').strip()
    first = raw.splitlines()[0].strip() if raw else 'failed'
    where = rec.get('when') or ''
    text = f'[{where}] {first}' if where else first
    return text[:260]


def _run_batch(files: list, backend: str, timeout: int) -> dict:
    """调用 test.py 运行一批文件，返回 {summary, records, raw_stdout_tail}。"""
    if not files:
        return {'summary': None, 'records': [], 'tail': ''}
    fd, tmp_name = tempfile.mkstemp(prefix=f'screen_{backend}_', suffix='.json')
    os.close(fd)
    json_path = Path(tmp_name)
    cmd = [
        sys.executable, str(TEST_ENTRY),
        '--db', backend,
        '--file', ','.join(files),
        '--json', str(json_path),
        '--no-perf-gate',
    ]
    env = os.environ.copy()
    env['PYTHONIOENCODING'] = 'utf-8'
    if backend == 'pg':
        from meta.core import db_backends as _db
        profile = _db.get_profile(_db.BACKEND_PG)
        test_dsn_key = profile.env_constants.get('test_dsn')
        test_dsn_alias = profile.env_constants.get('test_dsn_alias')
        aliases = (test_dsn_alias,) if test_dsn_alias else ()
        if not (env.get(test_dsn_key)
                or any(env.get(alias) for alias in aliases)):
            raise RuntimeError(
                'PG 筛选需要 PG_TEST_DSN 环境变量'
                '（示例 postgresql://meta_migrator@127.0.0.1:5432/meta_test）'
            )
    summary = None
    tail = ''
    try:
        proc = subprocess.run(
            cmd, cwd=str(ROOT), env=env, capture_output=True, text=True,
            encoding='utf-8', errors='replace', timeout=timeout,
        )
        out = (proc.stdout or '') + (proc.stderr or '')
        tail = '\n'.join(out.splitlines()[-12:])
        if json_path.is_file():
            try:
                summary = json.loads(json_path.read_text(encoding='utf-8'))
            except (OSError, json.JSONDecodeError):
                summary = None
    except subprocess.TimeoutExpired:
        tail = f'TIMEOUT after {timeout}s'
    finally:
        try:
            json_path.unlink(missing_ok=True)
        except OSError:
            pass
    records = []
    if summary and summary.get('trace_id'):
        records = _read_failed_details(summary['trace_id'])
    return {'summary': summary, 'records': records, 'tail': tail}


def _apply_stage(registry: dict, files: list, backend: str, result: dict,
                 retest_drift: bool = False) -> dict:
    """把一批运行结果落到 registry，返回本批分类计数。"""
    stats = {}
    summary = result.get('summary')
    records = result.get('records') or []
    if not summary or 'total' not in summary or not summary.get('trusted', True):
        for rel in files:
            entry = registry['files'].setdefault(rel, {})
            if not retest_drift and entry.get('status') == STATUS_SQLITE_DRIFT:
                continue
            entry.update({
                'status': STATUS_RUN_ERROR,
                'updated_at': _now(),
                'reason': '测试入口无有效汇总（timeout/中断/收集错误）',
            })
            stats[STATUS_RUN_ERROR] = stats.get(STATUS_RUN_ERROR, 0) + 1
        return stats

    by_file = {rel: [] for rel in files}
    for rec in records:
        nid = str(rec.get('test') or '')
        file_part = nid.split('::', 1)[0]
        if file_part in by_file:
            by_file[file_part].append(rec)

    total_unattributed = (
        int(summary.get('failed', 0) or 0) + int(summary.get('errors', 0) or 0)
    )
    attributed = 0
    for rel in files:
        entry = registry['files'].setdefault(rel, {})
        if not retest_drift and entry.get('status') == STATUS_SQLITE_DRIFT:
            stats[STATUS_SQLITE_DRIFT] = stats.get(STATUS_SQLITE_DRIFT, 0) + 1
            continue
        fails = by_file.get(rel) or []
        attributed += len(fails)
        if backend == 'sqlite':
            if fails:
                entry.update({
                    'status': STATUS_SQLITE_DRIFT,
                    'updated_at': _now(),
                    'reason': _clean_error(fails[0]),
                    'failure_nodeids': [str(r.get('test')) for r in fails[:20]],
                    'sqlite_failure_count': len(fails),
                })
                stats[STATUS_SQLITE_DRIFT] = stats.get(STATUS_SQLITE_DRIFT, 0) + 1
            elif total_unattributed > 0:
                entry.update({
                    'status': STATUS_UNATTRIBUTED,
                    'updated_at': _now(),
                    'reason': '本批汇总有失败但未归属到该文件，需单独复跑核验',
                })
                stats[STATUS_UNATTRIBUTED] = stats.get(STATUS_UNATTRIBUTED, 0) + 1
            else:
                entry.update({
                    'status': STATUS_SQLITE_GREEN,
                    'updated_at': _now(),
                    'reason': '',
                    'failure_nodeids': [],
                    'sqlite_failure_count': 0,
                })
                stats[STATUS_SQLITE_GREEN] = stats.get(STATUS_SQLITE_GREEN, 0) + 1
        else:
            if fails:
                entry.update({
                    'status': STATUS_PG_NEEDED,
                    'updated_at': _now(),
                    'reason': _clean_error(fails[0]),
                    'failure_nodeids': [str(r.get('test')) for r in fails[:20]],
                })
                stats[STATUS_PG_NEEDED] = stats.get(STATUS_PG_NEEDED, 0) + 1
            elif total_unattributed > 0:
                entry.update({
                    'status': STATUS_RUN_ERROR,
                    'updated_at': _now(),
                    'reason': 'PG 本批有失败但未归属到该文件，需单独复跑核验',
                })
                stats[STATUS_RUN_ERROR] = stats.get(STATUS_RUN_ERROR, 0) + 1
            else:
                entry.update({
                    'status': STATUS_DUAL_GREEN,
                    'updated_at': _now(),
                    'reason': '',
                    'failure_nodeids': [],
                })
                stats[STATUS_DUAL_GREEN] = stats.get(STATUS_DUAL_GREEN, 0) + 1
    return stats


def _pg_ready_set() -> set:
    try:
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        from meta.core import backend_manifests as _manifests
        from meta.core import db_backends as _db
        return set(_manifests.ready_test_files(_db.BACKEND_PG))
    except Exception as exc:  # noqa: BLE001 - 白名单读取失败不阻断 SQLite 筛选
        print(f'[SCREEN] 无法读取 PG 白名单，跳过 PG 阶段: {exc}')
        return set()


def _collect_targets(args) -> list:
    raw = []
    if args.files:
        raw.extend(p for p in args.files.split(',') if p.strip())
    if args.candidates_file:
        text = Path(args.candidates_file).read_text(encoding='utf-8')
        raw.extend(line.strip() for line in text.splitlines() if line.strip()
                   and not line.strip().startswith('#'))
    raw.extend(args.paths or [])
    seen, out = set(), []
    for item in raw:
        rel = _normalize_target(item)
        if rel and rel not in seen:
            seen.add(rel)
            out.append(rel)
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description='P2 SQLite 基线漂移前置筛选与登记')
    parser.add_argument('paths', nargs='*', help='候选测试文件路径（也可用 --files/--candidates-file）')
    parser.add_argument('--files', help='逗号分隔的候选文件')
    parser.add_argument('--candidates-file', help='每行一个候选文件路径（# 开头为注释）')
    parser.add_argument('--registry', default=str(DEFAULT_REGISTRY), help='漂移登记 JSON 路径')
    parser.add_argument('--chunk-size', type=int, default=15, help='每批文件数（默认 15）')
    parser.add_argument('--timeout', type=int, default=1800, help='每批 test.py 墙钟超时秒数')
    parser.add_argument('--pg', action='store_true', help='SQLite 绿的文件再跑 PG（需已在白名单或标记 pending）')
    parser.add_argument('--retest-drift', action='store_true', help='重新核验已登记 sqlite_baseline_drift 的文件')
    parser.add_argument('--list-drift', action='store_true', help='只列出已登记的 SQLite 基线漂移文件后退出')
    args = parser.parse_args()

    registry_path = Path(args.registry)
    registry = _load_registry(registry_path)

    if args.list_drift:
        drift = sorted(
            rel for rel, entry in registry['files'].items()
            if entry.get('status') == STATUS_SQLITE_DRIFT
        )
        for rel in drift:
            entry = registry['files'][rel]
            print(f'{rel}\t{entry.get("reason", "")}')
        print(f'[SCREEN] sqlite_baseline_drift 共 {len(drift)} 个文件')
        return 0

    targets = _collect_targets(args)
    if not targets:
        print('[SCREEN] 未提供候选文件')
        return 2

    skipped_drift = []
    if not args.retest_drift:
        filtered = []
        for rel in targets:
            entry = registry['files'].get(rel) or {}
            if entry.get('status') == STATUS_SQLITE_DRIFT:
                skipped_drift.append(rel)
            else:
                filtered.append(rel)
        targets = filtered
    if skipped_drift:
        print(f'[SCREEN] 跳过已登记 SQLite 基线漂移 {len(skipped_drift)} 个文件：')
        for rel in skipped_drift:
            print(f'  - {rel}')

    sqlite_stats = {}
    for chunk in _chunks(targets, max(1, args.chunk_size)):
        result = _run_batch(chunk, 'sqlite', args.timeout)
        stats = _apply_stage(registry, chunk, 'sqlite', result)
        for key, value in stats.items():
            sqlite_stats[key] = sqlite_stats.get(key, 0) + value
        print(f'[SCREEN] SQLite chunk {len(chunk)} 文件: {stats}')
        _save_registry(registry_path, registry)

    print(f'[SCREEN] SQLite 阶段汇总: {sqlite_stats}')
    print(f'[SCREEN] 登记清单: {registry_path}')

    if args.pg:
        ready = _pg_ready_set()
        eligible = [
            rel for rel in targets
            if (registry['files'].get(rel) or {}).get('status') == STATUS_SQLITE_GREEN
        ]
        runnable = []
        for rel in eligible:
            if rel in ready:
                runnable.append(rel)
            else:
                entry = registry['files'][rel]
                entry['status'] = STATUS_PENDING_PG
                entry['reason'] = 'SQLite 基线已绿；未加入 TEST_READY_FILES[pg]，待临时/正式白名单后跑 PG'
                entry['updated_at'] = _now()
        _save_registry(registry_path, registry)
        print(
            f'[SCREEN] PG 阶段: SQLite 绿 {len(eligible)} 文件，'
            f'其中已在 PG 白名单可跑 {len(runnable)}，待入白名单 {len(eligible) - len(runnable)}'
        )
        pg_stats = {}
        for chunk in _chunks(runnable, max(1, args.chunk_size)):
            result = _run_batch(chunk, 'pg', args.timeout)
            stats = _apply_stage(registry, chunk, 'pg', result)
            for key, value in stats.items():
                pg_stats[key] = pg_stats.get(key, 0) + value
            print(f'[SCREEN] PG chunk {len(chunk)} 文件: {stats}')
            _save_registry(registry_path, registry)
        print(f'[SCREEN] PG 阶段汇总: {pg_stats}')

    return 0


if __name__ == '__main__':
    raise SystemExit(main())
