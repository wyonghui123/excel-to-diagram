# -*- coding: utf-8 -*-
"""
统一测试入口 (合规 wrapper for conftest.py 硬阻断)

[背景] d:\filework\test.py 是 conftest.py TEST_ENTRY 唯一合法入口。
       任何 pytest 调用必须经由本入口，否则 conftest._block_unguarded_entry()
       会调用 os._exit(1) 立即终止。

[历史] 2026-06-12 此文件被 48 行 E2E 模拟脚本覆盖 (现备份为 test.py.bak.20260612_e2e_dump),
       导致 scripts/agent_test.py 调它时实际跑 E2E 模拟而非 pytest。
       本版本 (2026-06-13) 恢复为合规 pytest 入口。

[用法]
    python d:\filework\test.py --all
    python d:\filework\test.py --failed
    python d:\filework\test.py --skip
    python d:\filework\test.py --unit
    python d:\filework\test.py --integration
    python d:\filework\test.py --file <path>
    python d:\filework\test.py --file <path1>,<path2>   (逗号分隔多文件, 一次进程跑完)
    python d:\filework\test.py --single <test_id>
    python d:\filework\test.py --changed [--base HEAD]   (只跑与本次改动相关的测试)
    python d:\filework\test.py --port <3010-3019>
    python d:\filework\test.py --json <output.json>
    python d:\filework\test.py --status

[--failed 语义] 按上一轮落盘的 failed nodeid 精确重跑 (清单在 test_temp/test_failed_last_run.json);
       没有清单时直接返回 0, 不再回退 pytest --lf (该缓存会被中断轮次污染成大量历史记录)
"""
import os
import sys
import json
import time
import argparse
import shutil
import subprocess
from pathlib import Path
from datetime import datetime

def _detect_project_root() -> Path:
    """默认按 cwd 所属 git worktree 推导项目根；非仓库目录回退主工作树。"""
    env_root = os.environ.get('TEST_PROJECT_ROOT')
    if env_root:
        return Path(env_root)
    try:
        proc = subprocess.run(
            ['git', 'rev-parse', '--show-toplevel'],
            cwd=str(Path.cwd()), capture_output=True, text=True, timeout=5)
    except Exception:
        proc = None
    if proc is not None and proc.returncode == 0:
        lines = [x for x in (proc.stdout or '').strip().splitlines() if x.strip()]
        candidate = Path(lines[0]) if lines else None
        if candidate is not None and (candidate / 'meta' / 'tests').is_dir():
            return candidate
    return Path('d:/filework/excel-to-diagram')


# 路径常量 (非仓库 cwd 回退主工作树；--root / TEST_PROJECT_ROOT 可显式覆盖)
PROJECT_ROOT = _detect_project_root()
TEST_DIR = PROJECT_ROOT / 'meta' / 'tests'
PERF_DIR = TEST_DIR / 'performance'
RESULTS_DIR = PROJECT_ROOT / 'test_temp'
RESULTS_DIR.mkdir(exist_ok=True)


def _db_backends():
    """导入多后端契约真源 meta/core/db_backends.py。

    入口只消费契约（后端名/env 常量/DSN 校验/白名单），不自行硬编码字面量。
    """
    root = str(PROJECT_ROOT)
    added = root not in sys.path
    if added:
        sys.path.insert(0, root)
    try:
        import meta.core.db_backends as db_backends
        return db_backends
    finally:
        if added:
            try:
                sys.path.remove(root)
            except ValueError:
                pass


def _backend_manifests():
    """导入 per-backend manifest 只读加载器（Phase 1.6 WP4.2）。"""
    root = str(PROJECT_ROOT)
    added = root not in sys.path
    if added:
        sys.path.insert(0, root)
    try:
        import meta.core.backend_manifests as backend_manifests
        return backend_manifests
    finally:
        if added:
            try:
                sys.path.remove(root)
            except ValueError:
                pass


def _current_test_backend(args) -> str:
    """当前测试后端名（main 已解析进 args.db；缺省按契约默认 sqlite）。"""
    try:
        return _db_backends().resolve_test_backend(raw=getattr(args, 'db', None))
    except Exception:
        return 'sqlite'


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description='统一测试入口 (合规 wrapper)',
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument('--all', action='store_true', help='全量测试 (--all)')
    parser.add_argument('--failed', action='store_true', help='仅跑 failed/error (--failed)')
    parser.add_argument('--skip', action='store_true', help='仅跑 skip (--skip)')
    parser.add_argument('--unit', action='store_true', help='仅单元测试 (--unit)')
    parser.add_argument('--integration', action='store_true', help='仅集成测试 (--integration)')
    parser.add_argument('--fast', action='store_true',
                        help='快速回归: 全量但跳过 slow 标记的慢文件 (--fast)')
    parser.add_argument('--slow', action='store_true',
                        help='只跑慢文件车道: 与 --fast 互补, 仅执行 conftest 标记为 slow 的'
                             '文件 (--fast + --slow 两段覆盖全量)')
    parser.add_argument('--file', metavar='PATH', help='单文件或逗号分隔多文件 (--file meta/tests/a.py,b.py)')
    parser.add_argument('--perf', action='store_true',
                        help='只跑 performance/ 性能画像 (默认全量已排除该目录)')
    parser.add_argument('--single', metavar='TEST_ID', help='单测快速反馈 (--single path::func)')
    parser.add_argument('--changed', action='store_true',
                        help='变更驱动: 只跑 git diff 命中的测试文件 (--changed)')
    parser.add_argument('--base', metavar='REF', default='HEAD',
                        help='--changed 的比较基线 (默认 HEAD, 即含未提交改动)')
    parser.add_argument('--port', type=int, default=None,
                        help='多 agent 端口 (3010-3019, 默认自动分配避免 3010 冲突)')
    parser.add_argument('--db', choices=list(_db_backends().BACKEND_PROFILES.keys()), default=None,
                        help='测试数据库后端 (默认 sqlite; pg 需 PG_TEST_DSN/TEST_PG_DSN 与 psycopg2; '
                             '也可用 TEST_DB_BACKEND 环境变量)')
    parser.add_argument('--json', metavar='PATH', help='JSON 输出到文件')
    parser.add_argument('--status', action='store_true', help='查询最近一次状态')
    parser.add_argument('--root', metavar='DIR',
                        help='测试项目根目录 (默认按 cwd 所属 git worktree 推导; 非仓库回退主工作树)')
    parser.add_argument('--force', action='store_true', help='强制重跑 (忽略缓存)')
    parser.add_argument('--timeout', type=int, default=0, help='整轮墙钟超时秒数 (默认 0=不限制; 卡死由 TEST_STALL_TIMEOUT 心跳看门狗兜底)')
    parser.add_argument('--chunks', nargs='?', type=int, const=8, default=0, metavar='N',
                        help='分段跑全量: 把测试文件切成 N 批, 每批独立进程(-n 0)跑完即释放内存 (默认 8; 0=不分段)')
    parser.add_argument('--profile', choices=['smoke', 'pr', 'nightly'], default=None,
                        help='执行画像: smoke=已迁移契约层目录(快速), pr=分段全量跳过 slow, '
                             'nightly=分段全量(chunks=8)')
    parser.add_argument('--shard', metavar='I/N',
                        help='分片执行: 只跑第 I 片(从 1 开始)/共 N 片, 按文件连续切分, 单进程 -n 0')
    parser.add_argument('--allow-unchunked', action='store_true',
                        help='允许 --all 不分段执行 (默认拒绝: 单进程全量会累积 2GB+ 并可能拖死 IDE)')
    parser.add_argument('--durations', type=int, default=10, metavar='N',
                        help='报告最慢 N 个用例 (默认 10; 0=不报告)')
    parser.add_argument('--strict', action='store_true',
                        help='诊断模式: 把 pytest.skip 转为 FAIL, 暴露被 skip 掩盖的真实问题 '
                             '(等价 TEST_STRICT=1, 会把合理环境 skip 也判失败, 不要用于日常回归)')
    parser.add_argument('--quarantine', action='store_true',
                        help='隔离清单复跑: 只执行 meta/tests/quarantine.json 里的已知失败用例; '
                             '默认所有模式下这些用例被跳过')
    parser.add_argument('--no-perf-gate', action='store_true',
                        help='关闭跑后的耗时自检（[PERF-GATE]，也可用 TEST_NO_PERF_GATE=1）')
    parser.add_argument('--update-baseline', action='store_true',
                        help='跑完后把本轮实测耗时并入 meta/tests/duration_baseline.json')
    return parser.parse_args()


def _parse_shard(spec: str):
    """解析 --shard I/N, 返回 (i, n)。"""
    try:
        i_str, n_str = spec.split('/')
        i, n = int(i_str), int(n_str)
    except (AttributeError, ValueError):
        raise SystemExit(f'[SHARD] 非法分片参数 {spec!r}, 应为 I/N (如 1/8)')
    if n < 2 or not 1 <= i <= n:
        raise SystemExit(f'[SHARD] 非法分片参数 {spec!r}, 要求 I>=1, N>=2, I<=N')
    return i, n


def _max_workers() -> int:
    """--all 的并行度 (TEST_MAX_WORKERS, 默认 4, 范围 1..8)。

    背景: 4 worker 全量时, 单 worker 会累积到 500MB+ RSS, 叠加 IDE 自身占用后
    Windows 全局 commit 吃紧, worker 内 threading.Timer.start() 抛
    "can't start new thread" -> xdist INTERNALERROR -> 整机卡死/远程断开。

    [TEST-EFF 2026-12-10] 数据源缓存加界 (DS_CACHE_MAX) 后, 4 worker 全量
    无内存熔断, 同一仓库状态墙钟 372.44s -> 224.29s (1.66x), 失败集与 2
    worker 一致, 故默认提到 4; 若再遇线程/内存告警可用 TEST_MAX_WORKERS=2 回退。
    """
    try:
        n = int(os.environ.get('TEST_MAX_WORKERS', '4'))
    except ValueError:
        n = 4
    return max(1, min(8, n))


def _slow_workers() -> int:
    """--slow 车道并行度 (TEST_MAX_WORKERS_SLOW, 默认 3)。

    [TEST-EFF P0-3] 慢车道 4 worker 曾在跑到 99.8% (13142/13165) 后 600s 无任何
    进度被卡死看门狗终止 —— 尾部 23 个用例并非真卡死: 逐个单进程复跑均为
    15~35s 通过。根因是 4 个 worker 同时抢真实 create_app / 全量迁移 / 同一个
    sqlite 库造成的锁等待, 越是长文件越容易被拖住。
    同时, 同一批文件 4 worker 全量画像 95.2s 的 test_import_export_export_api
    串行实测仅 24.5s (争用把单文件耗时放大近 4 倍), 低成本文件在 4 worker 下
    排名被系统性虚高。

    [TEST-EFF P0-5 2026-12-11] per-worker 库快照 + ``--dist=load`` + 用例级
    超时 (240s) 落地后, 3 worker 不再复现尾部堆积: 慢名单重算后的 40 个文件
    (1927 用例) 实测 835.57s / 1760 passed / 167 skipped / 0F0E, 最重用例
    50.21s, 远低于超时线。故默认由 2 提到 3; 若机器上还有其他并发负载、
    出现锁等待告警, 用 TEST_MAX_WORKERS_SLOW=2 回到旧口径。
    """
    try:
        n = int(os.environ.get('TEST_MAX_WORKERS_SLOW', '3'))
    except ValueError:
        n = 3
    return max(1, min(8, n))


def _slow_test_timeout() -> int:
    """慢车道单用例超时秒数 (TEST_SLOW_TEST_TIMEOUT, 默认 240, 0=关闭)。

    [TEST-EFF P0-7 2026-12-11] 慢车道原来只有「600s 无任何 report 才杀整轮」的
    心跳看门狗: 单个用例卡在 SQLite 锁/C 层时不会产生 report, 整条车道要空等
    10 分钟才被终止, 且不区分是哪个用例。改为按用例超时后, 卡住的 worker 由
    thread 方式打印全部线程栈并 os._exit, xdist 按 --max-worker-restart 预算
    重启 worker 继续跑剩余用例, 卡点用例被明确记成 failed 而不是整轮无结论。

    取值依据: 同机并发 4 worker 的另一工作树全量时, 最重单用例
    test_runtime_view_config_engine 实测 156.81s; 240s 留 53% 余量, 既不会
    把「邻居把机器占满」误判成卡死, 又能让真卡死用例在 4 分钟内出结论。
    """
    try:
        n = int(os.environ.get('TEST_SLOW_TEST_TIMEOUT', '240'))
    except ValueError:
        n = 240
    return max(0, n)


def _tree_rss_mb(root_pid: int) -> int:
    """统计 pytest 进程树 RSS(MB); psutil 缺失或进程已退出返回 -1 (不熔断)。"""
    try:
        import psutil
    except ImportError:
        return -1
    try:
        root = psutil.Process(root_pid)
        procs = [root] + root.children(recursive=True)
    except Exception:
        return -1
    total = 0
    for p in procs:
        try:
            total += p.memory_info().rss
        except Exception:
            pass
    return total // (1024 * 1024)


def _kill_tree(pid: int) -> None:
    """定向杀掉 pytest 进程树 (只杀自己起的测试进程, 不影响 IDE/其他服务)。"""
    try:
        subprocess.run(['taskkill', '/T', '/F', '/PID', str(pid)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
    except Exception:
        pass


def _quarantine_files() -> list:
    """[QUARANTINE] 从 meta/tests/quarantine.json 提取涉及的文件绝对路径。

    只按清单涉及的文件做收集, 避免为 214 条复跑去扫 25000+ 条的收集期。
    """
    try:
        data = json.loads((TEST_DIR / 'quarantine.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return []
    files = []
    for entry in data.get('entries', []):
        rel = (entry.get('nodeid') or '').split('::')[0]
        if not rel:
            continue
        path = (PROJECT_ROOT / rel).resolve()
        if path not in files:
            files.append(path)
    return [str(p) for p in files]


def _prune_test_temp(results_dir: Path, max_age_hours: float = 6.0) -> None:
    """[TEST-EFF P2] 清理 test_temp 中上一轮遗留的临时产物（只动 6 小时前的）。

    背景: pytest 每轮的 basetemp 由 ``_detach_rmtree`` 异步回收, 但被强杀 / 看门狗
    终止的轮次不会走到回收, 于是 ``tmp_pytest_*`` 目录与其内的 ``tmp*.db`` 逐轮
    累积（实测 2089 文件 / 594MB, 其中 722 个 tmp*.db、178MB 超过 6 小时）。
    迁移备份 ``*.bak.*`` 与 per-worker 库同理。

    保守策略: 只匹配 tmp* 前缀 / *.bak.* / worker_* 三类, 只删 6 小时前的, 因此
    不会误删并发会话正在使用的产物; ``base_test.db`` / ``platform_seed_*`` 等可复用
    基线缓存不在匹配范围内。
    """
    cutoff = time.time() - max_age_hours * 3600
    removed_files = 0
    freed = 0
    try:
        candidates = list(results_dir.iterdir())
    except OSError:
        return
    for p in candidates:
        try:
            if p.stat().st_mtime >= cutoff:
                continue
            name = p.name
            if not (name.startswith('tmp') or name.startswith('worker_') or '.bak.' in name):
                continue
            if p.is_dir():
                for f in p.rglob('*'):
                    if f.is_file():
                        freed += f.stat().st_size
                        removed_files += 1
                shutil.rmtree(p)
            else:
                freed += p.stat().st_size
                p.unlink()
                removed_files += 1
        except OSError:
            continue
    if removed_files:
        print(f'[TEST-TEMP] 清理 {removed_files} 个过期临时文件, 释放 {freed // 1048576}MB')


def _detach_rmtree(path: Path) -> None:
    """[TEST-EFF P0-5] 用分离进程异步删除目录。

    一轮 pytest 的 basetemp 实测有 2000+ 文件/数百 MB, Windows Defender 下删除
    要数秒; 放到分离进程里做, 不把删除时间算进本轮墙钟。
    """
    try:
        if not path.exists():
            return
        subprocess.Popen(
            ['cmd', '/c', 'rmdir', '/s', '/q', str(path)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, 'DETACHED_PROCESS', 0),
        )
    except Exception:
        pass


def build_pytest_cmd(args) -> list:
    """根据 args 构造 pytest 命令"""
    cmd = [sys.executable, '-m', 'pytest']

    # [TEST-EFF P0-6] 默认禁用 pytest-rerunfailures: 本仓库没有任何 --reruns 用法
    # (全仓 grep 无命中), 但插件一加载就会起一个阻塞在 socket.accept() 的
    # `Thread-1 (run_server)` 常驻线程 -> 每轮都进「残留线程」告警, 并让本轮
    # worker_run.db 无法删除 (WinError 32)。需要重跑时显式 TEST_RERUNS=1。
    if os.environ.get('TEST_RERUNS') != '1':
        cmd += ['-p', 'no:rerunfailures']

    if args.profile == 'smoke':
        # 本地快速反馈: 只跑已迁移的快速契约层目录 (declaration/unit), 跳过 slow。
        # 不用 -m 'unit and not slow': 实测 unit 口径仍有 8000+ 用例 / 50 分钟, 不构成快速反馈。
        layer_dirs = [d for d in ('declaration', 'unit') if (TEST_DIR / d).is_dir()]
        targets = [str(TEST_DIR / d) for d in layer_dirs] or [str(TEST_DIR)]
        cmd += targets + ['-n', '0', '-q', '--tb=short', '-m', 'not slow']
    elif args.perf:
        # [PERF-SPLIT 2026-12-10] 性能画像独立入口: 串行执行, 保证测量稳定。
        cmd += [str(PERF_DIR), '-n', '0', '-q', '--tb=short',
                f'--durations={args.durations}']
    elif args.slow:
        # [TEST-EFF P0-2] 重文件独立车道: 全量里 53 个 >=20s 文件占 44% 时间, 与常规文件
        # 同池跑时 --dist=loadfile 的尾部会被单个重文件拖住 (实测 4 worker 跑到 99.9%
        # 后停滞 13 分钟)。拆成 --fast / --slow 两段, 各自独立并行、独立出结果。
        # [TEST-EFF P0-7 2026-12-11] 用例级分片: slow 车道全部是重文件, 沿用全局
        # --dist=loadfile 时并行度等于「同时打开的文件数」, 单个 200s 文件独自压住
        # 一个 worker, 尾部只能干等 (实测 2 worker 全量 2229.87s, 而各文件耗时按
        # LPT 装箱只需 ~1394s)。改为 --dist=load 后由 xdist 动态派发单用例,
        # 重文件内部也并行; 前提是写隔离 —— 每个 worker 已有独立的 worker_<id>.db
        # (base_test.db 快照 + backup, 见 conftest.pytest_configure), 不再共库争锁。
        # 注意: 这里不加 worker 数, 只改分发粒度; 并发上限仍由 TEST_MAX_WORKERS_SLOW
        # 控制 (历史 4 worker 共库时尾部锁等待曾把整机拖死)。
        cmd += [str(TEST_DIR), '-n', str(_slow_workers()), '-q', '--tb=short',
                '-m', 'slow', f'--durations={args.durations}',
                f'--ignore={PERF_DIR}', '--dist=load']
        _slow_timeout = _slow_test_timeout()
        if _slow_timeout:
            cmd += [f'--timeout={_slow_timeout}', '--timeout-method=thread']
    elif args.fast:
        # [TEST-EFF P2-3] 快速回归: 跳过 conftest 登记的 slow 文件 (实测 >=55s/文件)
        cmd += [str(TEST_DIR), '-n', str(_max_workers()), '-q', '--tb=short',
                '-m', 'not slow', f'--ignore={PERF_DIR}']
    elif args.quarantine:
        # [QUARANTINE 2026-12-11] 复跑已知失败清单, 确认哪些红点已恢复 (跳过的不再计入 F)
        q_files = _quarantine_files()
        if not q_files:
            return None
        cmd += q_files + ['-n', '0', '-q', '--tb=short', '--quarantine', '-rs']
    elif args.all:
        # [TEST-EFF P1-9] 全量改 -q: 1.5 万条用例的 -v 输出本身是可观的 I/O/渲染开销
        # [TEST-EFF P2] 并行度默认 2: 4 个 worker 曾在 32GB 机器上把整机推到
        # "can't start new thread" 临界, 连带拖死 IDE。可用 TEST_MAX_WORKERS 覆盖(1..8)
        cmd += [str(TEST_DIR), '-n', str(_max_workers()), '-q', '--tb=short',
                f'--durations={args.durations}', f'--ignore={PERF_DIR}']
    elif args.failed:
        # [TEST-EFF P1-6] 只按上一轮落盘的 failed nodeid 精确重跑; 清单由
        # _resolve_failed_scope() 在 main() 里解析, 空清单已提前返回。
        nodeids = getattr(args, 'failed_nodeids', [])
        if not nodeids:
            return None
        cmd += list(nodeids)
        cmd += ['-n', '0', '-v', '--tb=short']
    elif args.skip:
        cmd += [str(TEST_DIR), '-n', '0', '-rs', '--tb=line']  # show skip reasons
    elif args.unit:
        cmd += [str(TEST_DIR), '-n', '0', '-m', 'unit', '-v', '--tb=short']
    elif args.integration:
        cmd += [str(TEST_DIR), '-n', '0', '-m', 'integration', '-v', '--tb=short']
    elif args.changed:
        # 变更驱动选择: 目标文件由 main() 解析后放入 args.changed_files
        targets = list(getattr(args, 'changed_files', []))
        if not targets:
            return None
        cmd += targets + ['-n', '0', '-q', '--tb=short',
                          f'--durations={args.durations}']
    elif args.file:
        # 支持逗号分隔多文件: 同一次进程内跑完, 省掉 N-1 次 ~8s 的 YAML 全量加载
        paths = [p.strip() for p in args.file.split(',') if p.strip()]
        cmd += [str(PROJECT_ROOT / p) for p in paths]
        cmd += ['-n', '0', '-q', '--tb=short', f'--durations={args.durations}']
    elif args.single:
        # 支持 path::Class / path::Class::test / path::test 完整 nodeid。
        # 直接作为 pytest 位置参数传入：旧实现把 `::` 之后的部分交给 -k，
        # 遇到 `Class::test` 会构成非法表达式并导致全部用例被 deselect。
        if '::' in args.single:
            file_part, node = args.single.split('::', 1)
            cmd += [f'{PROJECT_ROOT / file_part}::{node}', '-n', '0', '-q', '--tb=short',
                    f'--durations={args.durations}']
        else:
            cmd += [str(PROJECT_ROOT / args.single), '-n', '0', '-q', '--tb=short', f'--durations={args.durations}']
    elif args.status:
        # 状态查询: 读 progress.json 并打印
        return None  # 特殊处理
    else:
        # 默认: 单元测试
        cmd += [str(TEST_DIR), '-n', '0', '-m', 'unit', '-v', '--tb=short']

    return cmd


def _progress_path(trace_id: str) -> Path:
    """[TEST-EFF P1-1] 每轮独立的进度文件。

    旧实现固定 test_progress.json：并发/连续两轮 run 会互相覆盖，
    导致摘要 P/F/E 与实际不符。改为按 trace_id 隔离。
    """
    return RESULTS_DIR / f'test_progress_{trace_id}.json'


def _prune_progress_files(keep: int = 5) -> None:
    """[TEST-EFF P1-1] 只留最近 keep 份本轮进度/失败明细文件，防目录膨胀。

    [P2 批 51] 并发的多进程 test.py 各自持有独立 progress 文件；若中途被当作
    "旧的" 删掉，该进程后续写盘会从 total=0 的默认结构重建，最终 --json 的
    total 丢失（passed>0 但 passed+skipped!=total → 被验收契约误判）。因此只
    清理超过 STALE_SECONDS 未更新的陈旧文件，活跃会话的进度文件一律保留。
    """
    stale_before = time.time() - 900
    try:
        files = sorted(RESULTS_DIR.glob('test_progress_*.json'), key=lambda p: p.stat().st_mtime)
        for old in files[:-keep]:
            try:
                if old.stat().st_mtime >= stale_before:
                    continue
                old.unlink(missing_ok=True)
            except OSError:
                pass
    except OSError:
        pass
    try:
        files = sorted(RESULTS_DIR.glob('test_failed_*.jsonl'), key=lambda p: p.stat().st_mtime)
        for old in files[:-keep]:
            try:
                if old.stat().st_mtime >= stale_before:
                    continue
                old.unlink(missing_ok=True)
            except OSError:
                pass
    except OSError:
        pass


def _cleanup_stale_temp_dirs(max_age_hours: int = 24) -> None:
    """[2026-11-18] 清理被杀进程残留的 test_temp 临时目录。

    导入类用例会在临时目录里留 200MB+ 的 test.db 副本；进程被 STALL-GUARD
    杀掉后没人回收（曾累积 273 个 / 3.3GB）。只清理超过 max_age_hours
    未改动的目录，避免误删其他会话正在使用的目录。

    [2026-11-30] 增加 pytest 自身 tmp 根 `pytest-of-*/pytest-*`：
    旧实现只匹配 `tmp*`，实测该目录累积 220MB / 1400+ 项无人回收。
    """
    import shutil

    cutoff = time.time() - max_age_hours * 3600
    removed = 0
    stale = list(RESULTS_DIR.glob('tmp*'))
    for base in RESULTS_DIR.glob('pytest-of-*'):
        if base.is_dir():
            stale.extend(base.glob('pytest-*'))

    def _newest_mtime(path: Path) -> float:
        """目录本身与其直接子项的最新 mtime (pytest 会话目录自身 mtime 不随子项更新)。"""
        newest = path.stat().st_mtime
        try:
            for child in path.iterdir():
                try:
                    newest = max(newest, child.stat().st_mtime)
                except OSError:
                    pass
        except OSError:
            pass
        return newest

    for path in stale:
        if not path.is_dir():
            continue
        try:
            if _newest_mtime(path) > cutoff:
                continue
            shutil.rmtree(path, ignore_errors=True)
            removed += 1
        except OSError:
            continue
    if removed:
        print(f'[TEST-CLEANUP] 清理残留临时目录 {removed} 个 (> {max_age_hours}h)')


# ─── [TEST-EFF P1-6] --failed 确定性化 ────────────────────────────────────────
# 旧实现 --failed 等价 --lf，依赖 .pytest_cache/v/cache/lastfailed；一旦有一轮
# --all 被中断/熔断，该缓存会残留数千条历史记录，下一次 --failed 变成"全量重放"。
# 新做法：conftest 在 controller 侧把本轮 failed 的 nodeid 以 JSONL 追加到
# FAILED_TESTS_FILE（每轮按 trace_id 隔离），test.py 汇总成稳定清单
# test_failed_last_run.json；下一次 --failed 直接按 nodeid 精确重跑。
def _failed_path(trace_id: str) -> Path:
    """本轮 failed/skip 明细文件 (conftest 追加写入, 按 trace_id 隔离)。"""
    return RESULTS_DIR / f'test_failed_{trace_id}.jsonl'


def _last_failed_file(backend: str = 'sqlite') -> Path:
    """最近一轮可信运行的失败清单 (跨轮稳定文件, 按 backend 隔离)。

    SQLite 与 PG 的失败清单互不覆盖/混跑，避免在 PG 下重放 SQLite 专属失败。
    """
    name = str(backend or 'sqlite').strip().lower()
    return RESULTS_DIR / f'test_failed_last_run_{name}.json'


def _read_failed_nodeids(trace_id: str) -> list:
    """从本轮 JSONL 明细中提取去重后的 failed nodeid。"""
    path = _failed_path(trace_id)
    if not path.exists():
        return []
    nodeids, seen = [], set()
    try:
        lines = path.read_text(encoding='utf-8', errors='replace').splitlines()
    except OSError:
        return []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if rec.get('outcome') != 'failed':
            continue
        nid = rec.get('test')
        if nid and nid not in seen:
            seen.add(nid)
            nodeids.append(nid)
    return nodeids


def _write_failed_snapshot(nodeids: list, meta: dict, backend: str = 'sqlite') -> None:
    """原子写入稳定失败清单（按 backend 分文件）。"""
    backend = str(backend or 'sqlite').strip().lower()
    payload = {
        'timestamp': datetime.now().isoformat(),
        'backend': backend,
        'nodeids': nodeids,
        **meta,
    }
    path = _last_failed_file(backend)
    try:
        tmp = path.with_suffix('.tmp')
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
        tmp.replace(path)
    except OSError:
        pass


def _save_failed_snapshot(trace_id: str, result: dict, args) -> None:
    """把本轮 failed nodeid 落成稳定清单 (仅可信轮次)。

    局部运行 (--file/--single) 全绿时不动既有清单，避免"用 --file 调试一条"
    就把上一轮的全部失败记录覆盖成空。清单按 backend 隔离。
    """
    if getattr(args, '_suppress_failed_snapshot', False):
        return  # 分段模式由 run_chunked 汇总后统一写
    if not result.get('trusted'):
        return
    nodeids = _read_failed_nodeids(trace_id)
    full_scope = bool(args.all or args.failed)
    if not nodeids and not full_scope:
        return
    backend = _current_test_backend(args)
    _write_failed_snapshot(nodeids, {
        'trace_id': trace_id,
        'scope': 'all' if args.all else ('failed' if args.failed else 'partial'),
        'total': result.get('total', 0),
        'failed': result.get('failed', 0),
        'errors': result.get('errors', 0),
    }, backend=backend)


def _resolve_failed_scope(backend: str = 'sqlite') -> tuple:
    """决定 --failed 本轮的重跑范围（按 backend 读取对应清单）。

    Returns:
        ('nodeids', [nodeid...]) — 按上一轮清单精确重跑 (部分失效 nodeid 会被忽略)
        ('none', [])            — 无可重跑失败 (上轮可信运行无失败 / 尚无基线清单)

    不再回退 pytest --lf: 该缓存会被中断/熔断轮次写成数千条历史记录,
    且在缓存为空时会退化成"跑全部用例"，与 --failed 语义相反。
    """
    backend = str(backend or 'sqlite').strip().lower()
    path = _last_failed_file(backend)
    if not path.exists():
        return 'none', []
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError):
        return 'none', []
    recorded = data.get('nodeids')
    if not isinstance(recorded, list) or not recorded:
        return 'none', []
    recorded_backend = str(data.get('backend') or 'sqlite').strip().lower()
    if recorded_backend != backend:
        print(f'[FAILED] 清单 backend 不匹配 ({recorded_backend} != {backend})，忽略 {path.name}')
        return 'none', []

    valid, stale = [], []
    for nid in recorded:
        file_part = str(nid).split('::', 1)[0]
        (valid if (PROJECT_ROOT / file_part).exists() else stale).append(str(nid))
    if stale:
        print(f'[FAILED] 忽略 {len(stale)} 条已不存在的用例记录: {", ".join(stale[:3])}'
              + (' ...' if len(stale) > 3 else ''))
    if not valid:
        return 'none', []
    return 'nodeids', valid


def show_status() -> int:
    """读最近一轮的进度文件并打印"""
    candidates = sorted(
        list(RESULTS_DIR.glob('test_progress_*.json')) + [RESULTS_DIR / 'test_progress.json'],
        key=lambda p: p.stat().st_mtime if p.exists() else 0,
    )
    progress_file = candidates[-1] if candidates else None
    if progress_file is None or not progress_file.exists():
        print('[STATUS] no progress file found, run a test first')
        return 1
    try:
        data = json.loads(progress_file.read_text(encoding='utf-8'))
        print(f'[STATUS] {progress_file.name}')
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    except Exception as e:
        print(f'[STATUS] error: {e}')
        return 1


# [TEST-EFF P2-3b] 并行模式的基础库 / worker 库管理。
# 背景: test.py 原先不注入 SQLITE_DB_PATH，conftest 里的 per-worker 快照分支
# 因此从未触发 —— 2 个 worker 共用 meta/architecture.db，交叉写入导致数据膨胀，
# 全量跑到约 35% 就把测试进程树推到 4GB，触发内存熔断 (exit -3)。
# 做法: 主进程用 SQLite backup API 生成 base_test.db 一致性快照并注入
# SQLITE_DB_PATH / ARCH_DB_PATH / TEST_DB_PATH，再由 conftest 为每个 worker
# 各复制一份，实现真正的写隔离。
BASE_DB_TTL_SECONDS = 12 * 3600


def _base_db_path() -> Path:
    return RESULTS_DIR / 'base_test.db'


def _base_db_stamp_path() -> Path:
    return RESULTS_DIR / 'base_test.db.stamp.json'


def _schema_projection_hash(schema_dir: Path) -> str:
    """[AIE-01] 通过 meta.core.schema_projection 计算 schema 声明 DDL 投影 hash。"""
    root = str(PROJECT_ROOT)
    added = root not in sys.path
    if added:
        sys.path.insert(0, root)
    try:
        from meta.core.schema_projection import schema_projection_hash
        return schema_projection_hash(schema_dir)
    except Exception:
        return ''
    finally:
        if added:
            try:
                sys.path.remove(root)
            except ValueError:
                pass


def _src_schema_fingerprint(src: Path) -> str:
    """源库 DDL + schema 声明 DDL 投影指纹；任一步失败返回空串（视为不可复用）。

    [TEST-EFF P1-2] 旧实现对比源库 mtime_ns：开发服务只要提交一条业务数据，
    快照就失效，每轮重做 205MB 备份 + ~2.6s schema 预热。测试依赖的是表结构
    与用例自建数据，不是开发库里的业务行，所以指纹只覆盖 DDL 与 YAML 声明
    （YAML 变更会改变期望结构，需重建模板并重新预热）。

    [AIE-01 2026-12-27] YAML 部分由「逐文件 size+mtime_ns」改为「DDL 结构投影
    hash」：label/description/ui 等文案改动不再触发 ~6 分钟的快照重建。
    """
    import hashlib
    import sqlite3

    parts = []
    try:
        conn = sqlite3.connect(f'file:{src.as_posix()}?mode=ro', uri=True, timeout=10)
        try:
            for row in conn.execute(
                    'SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name'):
                parts.append('|'.join('' if c is None else str(c) for c in row))
        finally:
            conn.close()
        projection = _schema_projection_hash(PROJECT_ROOT / 'meta' / 'schemas')
        if not projection:
            return ''
        parts.append('schema_projection:' + projection)
    except (OSError, sqlite3.Error):
        return ''
    return hashlib.sha256('\n'.join(parts).encode('utf-8')).hexdigest()


def _is_snapshot_reusable(src: Path, src_fp: str) -> bool:
    """源库 schema 指纹与快照文件均未变时才可复用。

    快照本身的 size/mtime 必须与落盘时一致（测试写入会让 mtime_ns 变化），
    源库则只比 schema 指纹，避免开发库的数据写入把模板判废。
    """
    if not src_fp:
        return False
    try:
        stamp = json.loads(_base_db_stamp_path().read_text(encoding='utf-8'))
        d_stat = _base_db_path().stat()
        return (
            stamp.get('src_fp') == src_fp
            and stamp.get('base_size') == d_stat.st_size
            and stamp.get('base_mtime_ns') == d_stat.st_mtime_ns
        )
    except (OSError, ValueError):
        return False


def _stamp_snapshot(src_fp: str) -> None:
    """记录「源库 schema 指纹 + 快照」指纹（在瘦身/预热之后调用）。"""
    if not src_fp:
        return
    try:
        d_stat = _base_db_path().stat()
        _base_db_stamp_path().write_text(json.dumps({
            'src_fp': src_fp,
            'base_size': d_stat.st_size,
            'base_mtime_ns': d_stat.st_mtime_ns,
        }), encoding='utf-8')
    except OSError:
        pass


# [TEST-EFF P1-2] 开发/历史运行累积的日志类数据：用例只依赖 schema 和自建数据，
# 带进模板只会让每个 worker 多复制 180MB+（实测 205MB -> 19MB，复制 1.9s -> 0.2s）。
# change_events 通过外键引用 audit_logs，一并清空以保持引用完整。
_PRUNE_TABLES = ('audit_logs', 'change_events', 'task_events', 'import_staging_rows')


def _prune_template_db(db_path: Path) -> None:
    """清空模板中的运行残留并 VACUUM 回收空间；失败只降级为「模板偏大」。"""
    import sqlite3

    try:
        conn = sqlite3.connect(str(db_path), timeout=60)
    except sqlite3.Error as e:
        print(f'[TEST-DB] 模板瘦身跳过 ({e})')
        return
    try:
        conn.execute('PRAGMA foreign_keys=OFF')
        removed = 0
        for table in _PRUNE_TABLES:
            try:
                removed += conn.execute(f'DELETE FROM "{table}"').rowcount
            except sqlite3.Error:
                continue
        conn.commit()
        if removed:
            conn.execute('VACUUM')
    except sqlite3.Error as e:
        print(f'[TEST-DB] 模板瘦身跳过 ({e})')
    finally:
        conn.close()


def _make_run_copy(template: str, trace_id: str = '') -> str:
    """复制只读模板 base_test.db 为本轮工作库，测试写入不污染模板指纹。

    [P2 批 51] 文件名按 trace_id 隔离：多个并发 test.py 进程（批跑/多 Agent）
    共用固定 `worker_run.db` 时会互相覆盖并触发 sqlite "database is locked"。
    """
    import sqlite3

    name = 'worker_run_%s.db' % trace_id if trace_id else 'worker_run.db'
    dst = RESULTS_DIR / name
    for suffix in ('', '-wal', '-shm'):
        try:
            Path(f'{dst}{suffix}').unlink()
        except OSError:
            pass
    src_conn = sqlite3.connect(f'file:{Path(template).as_posix()}?mode=ro', uri=True, timeout=10)
    try:
        dst_conn = sqlite3.connect(str(dst))
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
    finally:
        src_conn.close()
    return str(dst)


def _parallel_workers(cmd: list) -> int:
    """从 pytest 命令读取 -n 并行度 (非并行模式返回 0)。"""
    for i, item in enumerate(cmd):
        if item == '-n' and i + 1 < len(cmd):
            try:
                return max(0, int(cmd[i + 1]))
            except ValueError:
                return 0
    return 0


def _warm_schema_guard(base_db: str) -> None:
    """[TEST-EFF P1-1] 在 base_test.db 上预热 schema_sync_guard。

    每个 worker 复制出的库都会继承这条守卫记录，create_app 的 schema 同步
    从 ~2.9s 降到 ~0.03s。失败只降级为"无加速"，不影响测试正确性。

    [AIE-02 2026-12-27] 超时默认 60s（TEST_WARM_GUARD_TIMEOUT 可配，上限 120s）：
    旧实现等 300s 后才回退，实测纯浪费 ~5 分钟；超时即跳过，让 worker 按需同步。
    """
    try:
        timeout = int(os.environ.get('TEST_WARM_GUARD_TIMEOUT', '60'))
    except ValueError:
        timeout = 60
    timeout = max(5, min(120, timeout))
    t0 = time.time()
    try:
        r = subprocess.run(
            [sys.executable, '-m', 'meta.core.schema_sync_guard', '--db', base_db],
            cwd=str(PROJECT_ROOT), capture_output=True, text=True, timeout=timeout)
        elapsed = time.time() - t0
        if r.returncode != 0:
            print(f'[TEST-DB] schema 守卫预热失败 (exit {r.returncode}, {elapsed:.1f}s)，'
                  f'回退逐进程全量同步')
        elif os.environ.get('TEST_PHASE_TIMING') == '1':
            print(f'[TEST-PHASE] warm_schema_guard: {elapsed:.2f}s')
    except Exception as e:
        elapsed = time.time() - t0
        print(f'[TEST-DB] schema 守卫预热失败 ({e}, {elapsed:.1f}s)，回退逐进程全量同步')


def _check_source_db_schema(src: Path) -> None:
    """检测源库是否落后于声明（只做提示，不阻断运行）。

    [TEST-EFF 2026-12-11] worktree 库停在 v072 之前时，``schema_sync_guard`` 只比对
    "YAML 建表部分"，历史表（如 ``org_permission_sets``）的列落后不会被发现：
    ``dev_login`` 查 ``org_id``/``permission_set_id`` 直接 500，被测接口全部 401，
    表现为大批"鉴权类用例失败"（实测 80 条隔离条目都由这一个坏库造成）。
    这里在快照生成前体检一次，把"几千条 401"换成一行可执行的提示。
    """
    import sqlite3

    try:
        conn = sqlite3.connect(f'file:{src.as_posix()}?mode=ro', uri=True, timeout=10)
        try:
            rows = conn.execute('PRAGMA table_info(org_permission_sets)').fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        return  # 读不了库就交给下游原有逻辑处理
    cols = {r[1] for r in rows}
    if not cols:
        gap = '缺表 org_permission_sets'
    elif not {'org_id', 'permission_set_id'} <= cols:
        gap = f'列落后（现有 {sorted(cols)}）'
    else:
        return
    print(f'[TEST-DB] WARN 源库 {src} 的 org_permission_sets schema {gap}：'
          f'v072 之前的库会让 dev-login 500、鉴权类用例大面积 401。')
    print('[TEST-DB] WARN 请先对源库补齐迁移后重跑：'
          f'python -m meta.core.migration_runner --db-path {src}')


def _is_usable_source(src: Path) -> bool:
    """源库是否值得做快照。

    干净检出（新 worktree / CI）首跑时，仓库内并不存在 meta/architecture.db；
    但导入期初始化会 connect 出 0 表空文件（个别测试 hook 还会往里写孤立视图）。
    若下一轮把这个空壳当快照源，base_test.db 只剩 schema、没有 seed 数据，
    用例会因为缺菜单/管理员等数据大面积变红——比"没有快照"更糟。
    """
    import sqlite3

    try:
        conn = sqlite3.connect(f'file:{src.as_posix()}?mode=ro', uri=True, timeout=10)
        try:
            count = conn.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
        finally:
            conn.close()
    except sqlite3.Error:
        return False
    return count >= 20  # 真实开发库约 476 张表；阈值只用于排除空壳


def _prepare_shared_db(cmd: list):
    """生成 base_test.db 快照并返回路径；外部已指定库时返回 None。

    [2026-11-18] 非并行运行（--single / --file / -n 0）同样走快照：
    旧行为下这类运行不注入库路径，conftest 回退到 meta/architecture.db，
    导入类用例每次把 1.7 万行写进开发库，import_staging_rows 曾累积到
    10.5 万行 / 243MB，单次导入越来越慢直至触发 STALL-GUARD。
    """
    import sqlite3

    db = _db_backends()
    sqlite_env_keys = (db.ENV_RUNTIME_SQLITE_PATH, *db.ENV_RUNTIME_SQLITE_PATH_ALIASES)
    if any(os.environ.get(key) for key in sqlite_env_keys):
        return None  # 调用方已指定库 (worktree / 自定义)，不覆盖

    src = PROJECT_ROOT / 'meta' / 'architecture.db'
    if not src.exists():
        return None
    if not _is_usable_source(src):
        print(f'[TEST-DB] 源库 {src} 是空壳库（几乎无业务表），跳过快照；'
              f'请提供真实开发库，或用 {db.ENV_RUNTIME_SQLITE_PATH} 指定库')
        return None

    _check_source_db_schema(src)

    src_fp = _src_schema_fingerprint(src)
    if _is_snapshot_reusable(src, src_fp):
        print('[TEST-DB] 复用 base_test.db 快照（含 schema 预热）')
        return str(_base_db_path())

    _cleanup_shared_db()
    try:
        src_conn = sqlite3.connect(f'file:{src.as_posix()}?mode=ro', uri=True, timeout=10)
        try:
            dst_conn = sqlite3.connect(str(_base_db_path()))
            try:
                src_conn.backup(dst_conn)
            finally:
                dst_conn.close()
        finally:
            src_conn.close()
    except sqlite3.Error as e:
        print(f'[TEST-DB] 生成 base_test.db 失败 ({e})，回退为 worker 共用主库')
        _cleanup_shared_db()
        return None

    before_mb = _base_db_path().stat().st_size // 1048576
    _prune_template_db(_base_db_path())
    after_mb = _base_db_path().stat().st_size // 1048576
    print(f'[TEST-DB] base_test.db 已生成 ({before_mb}MB -> {after_mb}MB)')
    _warm_schema_guard(str(_base_db_path()))
    _stamp_snapshot(src_fp)
    return str(_base_db_path())


def _cleanup_shared_db() -> None:
    """清理 base_test.db（含指纹）与 worker_*.db (含 -wal/-shm)。"""
    for pattern in ('base_test.db*', 'worker_*.db*'):
        try:
            for p in RESULTS_DIR.glob(pattern):
                try:
                    p.unlink()
                except OSError:
                    pass
        except OSError:
            pass


def _cleanup_worker_dbs(trace_id: str = '') -> None:
    """只清理本轮 worker 库；base_test.db 留待下一轮按指纹复用。

    [P2 批 51] 传入 trace_id 时只删本轮的 worker_run_<trace>.db*，
    避免并发 test.py 互删对方正在使用的工作库。
    """
    try:
        pattern = ('worker_run_%s.db*' % trace_id) if trace_id else 'worker_*.db*'
        for p in RESULTS_DIR.glob(pattern):
            try:
                p.unlink()
            except OSError:
                pass
    except OSError:
        pass


def _drop_stale_snapshot() -> None:
    """超过 TTL 的快照才删除，避免 205MB 长期滞留磁盘。"""
    try:
        age = time.time() - _base_db_path().stat().st_mtime
    except OSError:
        return
    if age > BASE_DB_TTL_SECONDS:
        _cleanup_shared_db()


# [TEST-EFF P1-3c] 分段执行: 全量单进程会累积到 ~2GB 基线, 叠加导出类用例的
# 1.3GB 尖峰后, 在 ~35% 处触发 4GB 熔断 (exit -3)。把文件切成 N 批, 每批独立
# pytest 进程 (并行度仍由 TEST_MAX_WORKERS 决定), 跑完即退出把内存还给系统, 最后汇总各批 P/F/E/S。
_TEST_FILES_CACHE = (None, [])


def _collect_test_files() -> list:
    """收集待跑测试文件 (与 conftest 的 collect_ignore 对齐)。

    单轮内被多处调用 (分段/分片/全量守卫), 按 TEST_DIR 缓存避免重复 rglob。
    """
    global _TEST_FILES_CACHE
    key = str(TEST_DIR)
    if _TEST_FILES_CACHE[0] == key:
        return list(_TEST_FILES_CACHE[1])
    ignored = {'test_export_e2e.py'}
    files = []
    for p in sorted(TEST_DIR.rglob('test_*.py')):
        if '__pycache__' in p.parts or p.name in ignored:
            continue
        # [PERF-SPLIT 2026-12-10] performance/ 是性能画像而非功能回归,
        # 默认全量/分片/守卫一律排除, 单独用 `--perf` 运行。
        if PERF_DIR in p.parents:
            continue
        files.append(str(p))
    _TEST_FILES_CACHE = (key, files)
    return list(files)


_GENERIC_TOKENS = {
    'meta', 'services', 'service', 'core', 'tests', 'test', 'schemas', 'schema',
    'migrations', 'scripts', 'api', 'models', 'model', 'utils', 'common',
    'shared', 'base', 'generated', 'generated_schema', 'config', 'constants',
    'helpers', 'helper', 'errors', 'types', 'enums', 'registry', 'factory',
    'fixtures', 'conftest', 'settings', 'main',
}
_STEM_NOISE = ('_service', '_mixin', '_repository', '_repo', '_helper', '_controller')


def _git_changed_files(base: str) -> list:
    """列出 base..工作区 的变更文件 + 未跟踪文件 (相对 PROJECT_ROOT)。"""
    def _run(cmd):
        try:
            proc = subprocess.run(cmd, cwd=str(PROJECT_ROOT), text=True,
                                  capture_output=True, timeout=60)
        except Exception as error:  # git 缺失/超时都不该阻断测试
            print(f'[CHANGED] git 调用失败: {error}')
            return []
        if proc.returncode != 0:
            print(f'[CHANGED] git 退出码 {proc.returncode}: {proc.stderr.strip()[:200]}')
            return []
        return [line.strip() for line in proc.stdout.splitlines() if line.strip()]

    files = _run(['git', 'diff', '--name-only', base])
    files += _run(['git', 'ls-files', '--others', '--exclude-standard'])
    return sorted({f for f in files if f and not f.endswith('.pyc')})


def _load_import_index(changed):
    """[TEST-EFF P1-4] 加载 import 增量索引; 缺失或比变更文件旧时增量重建。

    返回 {"相对路径": [mtime, [模块...]]}; 不可用时返回 None (退化为文件名匹配)。
    """
    path = PROJECT_ROOT / '.runtime' / 'test_import_index.json'
    gen = PROJECT_ROOT / 'scripts' / 'gen_test_map.py'
    need_build = not path.exists()
    if not need_build:
        try:
            index_mtime = path.stat().st_mtime
            for rel in changed:
                if not rel.endswith('.py'):
                    continue
                src = PROJECT_ROOT / rel
                if src.exists() and src.stat().st_mtime > index_mtime:
                    need_build = True
                    break
        except OSError:
            need_build = True
    if need_build:
        if not gen.exists():
            return None
        started = time.time()
        try:
            proc = subprocess.run([sys.executable, str(gen)], cwd=str(PROJECT_ROOT),
                                  capture_output=True, text=True, timeout=300)
        except Exception as error:
            print(f'[CHANGED] import 索引重建失败, 退化为文件名匹配: {error}')
            return None
        if proc.returncode != 0:
            print('[CHANGED] import 索引重建失败, 退化为文件名匹配: '
                  f'{(proc.stderr or proc.stdout).strip()[:200]}')
            return None
        print(f'[CHANGED] import 索引增量重建 {round(time.time() - started, 1)}s')
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    if data.get('version') != 2 or not isinstance(data.get('files'), dict):
        return None
    return data['files']


def _impact_tables(files):
    """由原始 import 索引推导 (模块->测试集, 模块->引用它的生产模块集)。"""
    direct, importers = {}, {}
    for rel, entry in files.items():
        mods = entry[1] if isinstance(entry, list) and len(entry) == 2 else ()
        if rel.startswith('meta/tests/'):
            if not Path(rel).name.startswith('test_'):
                continue
            for mod in mods:
                direct.setdefault(mod, set()).add(rel)
        else:
            owner = rel[:-3].replace('/', '.')
            if owner.endswith('.__init__'):
                owner = owner[:-len('.__init__')]
            for mod in mods:
                if mod != owner:
                    importers.setdefault(mod, set()).add(owner)
    return direct, importers


def _impact_hits(rel, tables):
    """单个变更文件 -> 受它影响的测试文件 (import 直达 + 一跳传递)。"""
    if not rel.endswith('.py'):
        return set()
    direct, importers = tables
    mod = rel[:-3].replace('/', '.')
    if mod.endswith('.__init__'):
        mod = mod[:-len('.__init__')]
    keys = [mod]
    if rel.endswith('__init__.py'):  # 包被改 -> 其下所有子模块的测试都受影响
        prefix = mod + '.'
        keys += [key for key in direct if key.startswith(prefix)]
    hits = set()
    for key in keys:
        hits |= direct.get(key, set())
        for parent in importers.get(key, ()):
            hits |= direct.get(parent, set())
    return hits


def _map_changed_to_tests(changed, test_files, impact_files=None):
    """把变更文件保守映射到测试文件 (宁可多跑, 不漏跑)。

    规则:
      0. import 关系优先: 有索引时, meta/**.py 用「模块->测试」(含一跳) 选中;
      1. 变更本身是 meta/tests 下的 test_*.py → 直接选中;
      2. meta/ 下的模块/schema → 用文件名主干 (去掉 _service/_mixin 等后缀)
         与业务域目录名去匹配测试文件路径;
      3. 其它 (docs/、前端、工具脚本) 不映射, 由调用方提示补跑 --fast。
    """
    tests = [Path(p) for p in test_files]
    known = {t.relative_to(PROJECT_ROOT).as_posix(): t for t in tests
             if PROJECT_ROOT in t.parents}
    tables = _impact_tables(impact_files) if impact_files else None
    picked, rows, unmapped = set(), [], []
    for rel in changed:
        norm = rel.replace('\\', '/')
        path = PROJECT_ROOT / norm
        hits = set()
        if tables is not None and norm.startswith(('meta/', 'scripts/', 'tools/')) \
                and norm.endswith('.py') and not norm.startswith('meta/tests/'):
            for hit in _impact_hits(norm, tables):
                if hit in known:
                    hits.add(known[hit])
        if (norm.startswith('meta/tests/') and path.suffix == '.py'
                and path.name.startswith('test_') and path.exists()):
            hits.add(path)
        elif norm.startswith('meta/') and path.suffix in ('.py', '.yaml', '.sql'):
            keys = {path.stem}
            for suffix in _STEM_NOISE:
                if path.stem.endswith(suffix) and len(path.stem) > len(suffix) + 3:
                    keys.add(path.stem[:-len(suffix)])
            parts = Path(norm).parts
            if len(parts) >= 4:  # meta/services/<domain>/xxx.py
                keys.add(parts[2])
            keys = {key.lower() for key in keys
                    if len(key) >= 4 and key.lower() not in _GENERIC_TOKENS}
            for test in tests:
                haystack = str(test).replace('\\', '/').lower()
                if any(key in haystack for key in keys):
                    hits.add(test)
        if hits:
            picked |= hits
            rows.append((norm, len(hits)))
        else:
            unmapped.append(norm)
    return sorted(str(p) for p in picked), rows, unmapped


def _load_profile(project_path) -> dict:
    """统一口径读取耗时画像（唯一真源：meta/tests/duration_profile.py）。

    与 conftest 的 --slow 判定共用同一份解析逻辑，避免两处对同画像得出不同结论。
    """
    root = str(PROJECT_ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)
    from meta.tests.duration_profile import load_profile
    return load_profile(project_path)


def _load_durations() -> dict:
    """[TEST-EFF P0-1] 读取上轮落盘的文件耗时画像 (相对路径 -> 秒)。"""
    return _load_profile(RESULTS_DIR / 'test_durations.json')


def _load_baseline_durations() -> dict:
    """[TEST-EFF P0-5] 仓内耗时基线兜底（干净 worktree / CI 首次跑没有运行时画像）。

    没有这份兜底时 _chunk_plan 只能按文件数均分，8 批里重的批会更重，
    分段反而拉长墙钟；基线在仓内已随全量跑更新，直接复用即可。
    """
    return _load_profile(PROJECT_ROOT / 'meta' / 'tests' / 'duration_baseline.json')


def _rel_to_root(path: str) -> str:
    """把绝对路径转成相对 PROJECT_ROOT 的 posix 形式 (与 pytest nodeid 对齐)。"""
    try:
        return Path(path).resolve().relative_to(PROJECT_ROOT.resolve()).as_posix()
    except (ValueError, OSError):
        return Path(path).as_posix()


# [PERF-GATE 2026-12-12] 跑完对着基线自检耗时：新增慢文件、相对基线显著变慢
# 都当场告警，把「基线漂移」变成每次跑的副产品，而不是等人手工重测。
PERF_GATE_SLOW_SECONDS = 20.0
PERF_GATE_REGRESSION_RATIO = 1.5
PERF_GATE_REGRESSION_MIN_SECONDS = 3.0


def _perf_scope_files(args) -> list:
    """本轮实际执行的测试文件（相对 PROJECT_ROOT 的 posix 路径）。

    test_durations.json 是全机共享的（conftest 合并写入，保留其他会话条目），
    必须按本轮范围过滤，否则会把别人的数值当成本轮结果。
    """
    scope = getattr(args, '_perf_scope', None)
    if scope:
        return list(scope)
    if getattr(args, 'file', None):
        return [_rel_to_root(p.strip()) for p in args.file.split(',') if p.strip()]
    if getattr(args, 'single', None):
        return [_rel_to_root(args.single.split('::')[0])]
    if getattr(args, 'changed_files', None):
        return [_rel_to_root(p) for p in args.changed_files]
    if getattr(args, 'failed_nodeids', None):
        return sorted({_rel_to_root(n.split('::')[0]) for n in args.failed_nodeids})
    if getattr(args, 'slow', False) or getattr(args, 'perf', False):
        # 慢车道/性能画像的文件范围由 marker 决定，静态不可知 -> 本轮不对比
        return []
    if getattr(args, 'all', False) or getattr(args, 'fast', False):
        return [_rel_to_root(str(p)) for p in _collect_test_files()]
    return []


def _perf_gate(args) -> None:
    """对照 meta/tests/duration_baseline.json 校验本轮耗时（只告警，不改退出码）。"""
    if os.environ.get('TEST_NO_PERF_GATE') == '1' or getattr(args, 'no_perf_gate', False):
        return
    scope = _perf_scope_files(args)
    if not scope:
        return
    runtime = _load_durations()
    measured = {key: runtime[key] for key in scope if key in runtime}
    if not measured:
        return
    baseline = _load_baseline_durations()

    # 只把本轮实测写出来，供 update_duration_baseline.py 合并（避免全机共享画像污染）
    subset = RESULTS_DIR / 'last_run_durations.json'
    try:
        subset.write_text(json.dumps({
            'generated_at': datetime.now().isoformat(),
            'files': {k: round(v, 3) for k, v in measured.items()},
        }, ensure_ascii=False, indent=2), encoding='utf-8')
    except OSError:
        pass

    slow_new, slow_upgrade, slower, faster = [], [], [], []
    for key, seconds in measured.items():
        base = baseline.get(key)
        if base is None:
            if seconds >= PERF_GATE_SLOW_SECONDS:
                slow_new.append((seconds, key))
        elif seconds >= PERF_GATE_SLOW_SECONDS > base:
            slow_upgrade.append((seconds, base, key))
        elif seconds > base * PERF_GATE_REGRESSION_RATIO + PERF_GATE_REGRESSION_MIN_SECONDS:
            slower.append((seconds, base, key))
        elif base > 0 and seconds < base * 0.5:
            faster.append((seconds, base, key))

    print(f'\n[PERF-GATE] 本轮 {len(measured)} 个文件有耗时画像'
          f'（慢文件阈值 {PERF_GATE_SLOW_SECONDS:.0f}s）')
    for seconds, key in sorted(slow_new, reverse=True)[:5]:
        print(f'  + 新增慢文件(未登记基线): {seconds:.2f}s  {key}')
    for seconds, base, key in sorted(slow_upgrade, reverse=True)[:5]:
        print(f'  ^ 升级为慢文件: {base:.2f}s -> {seconds:.2f}s  {key}')
    for seconds, base, key in sorted(slower, reverse=True)[:5]:
        print(f'  ! 相对基线显著变慢: {base:.2f}s -> {seconds:.2f}s  {key}')
    for seconds, base, key in sorted(faster)[:5]:
        print(f'  - 显著变快(可下调基线): {base:.2f}s -> {seconds:.2f}s  {key}')

    problems = len(slow_new) + len(slow_upgrade) + len(slower)
    if not problems:
        print('  OK: 无新增慢文件、无相对基线显著变慢')
    else:
        print(f'  待处理 {problems} 项，本轮实测画像: test_temp/last_run_durations.json')
        print('  合并基线: python scripts/update_duration_baseline.py '
              '--runtime test_temp/last_run_durations.json')
        print('  或下一次跑加 --update-baseline 让本轮直接并入基线')

    if getattr(args, 'update_baseline', False):
        merge_script = Path(__file__).resolve().parent / 'update_duration_baseline.py'
        try:
            rc = subprocess.call([sys.executable, str(merge_script), '--runtime', str(subset)])
        except OSError as exc:
            print(f'[PERF-GATE] 调用合并脚本失败: {exc}')
            return
        print(f'[PERF-GATE] 基线合并{"完成" if rc == 0 else f"失败 rc={rc}"}')


def _chunk_plan(files: list, chunks: int) -> list:
    """把文件切成 chunks 批。

    [TEST-EFF P0-1] 有耗时画像时用 LPT 贪心（按耗时降序放入当前最轻的桶），
    批次墙钟更均衡；无运行时画像时退到仓内基线（干净检出同样均衡），
    两者都没有才按文件数均分。
    """
    n = max(1, min(chunks, len(files) or 1))
    if not files:
        return []
    durations = _load_durations() or _load_baseline_durations()
    if not durations:
        base, extra = divmod(len(files), n)
        plan, idx = [], 0
        for i in range(n):
            size = base + (1 if i < extra else 0)
            if size <= 0:
                continue
            plan.append(files[idx:idx + size])
            idx += size
        return plan
    known = sorted(durations.values())
    fallback = known[len(known) // 2] if known else 1.0
    weighted = []
    for f in files:
        seconds = durations.get(_rel_to_root(f), 0.0) or fallback
        weighted.append((seconds, str(f), f))
    weighted.sort(key=lambda row: (-row[0], row[1]))
    buckets = [[] for _ in range(n)]
    loads = [0.0] * n
    for seconds, _, f in weighted:
        bucket = loads.index(min(loads))
        buckets[bucket].append(f)
        loads[bucket] += seconds
    return [bucket for bucket in buckets if bucket]


def run_chunked(args) -> dict:
    """分段跑全量: 每批一个独立进程, 汇总 P/F/E/S。"""
    import uuid

    start = time.time()
    trace_id = uuid.uuid4().hex[:32]
    files = _collect_test_files()
    plan = _chunk_plan(files, args.chunks) if files else []
    print(f'[CHUNKS] {len(files)} 个测试文件 → {len(plan)} 批 '
          f'(每批独立进程 -n {_max_workers()}, 跑完释放内存)')

    agg = {'success': True, 'total': 0, 'passed': 0, 'failed': 0,
           'errors': 0, 'skipped': 0, 'trusted': True, 'aborted_chunks': []}
    chunk_results = []
    all_failed_nodeids = []
    for i, group in enumerate(plan, 1):
        chunk_args = argparse.Namespace(**vars(args))
        chunk_args.json = None  # 各批不单独落盘, 由汇总结果统一写
        chunk_args._suppress_failed_snapshot = True  # 由本函数汇总后统一写清单
        cmd = [sys.executable, '-m', 'pytest'] + group + [
            '-n', str(_max_workers()), '-q', '--tb=short', f'--durations={args.durations}']
        if getattr(args, 'fast', False):  # --profile pr: 分段 + 跳过 slow
            cmd += ['-m', 'not slow']
        print(f'\n[CHUNKS] ===== 批 {i}/{len(plan)} ({len(group)} 文件) =====')
        r = run_pytest(cmd, chunk_args)
        chunk_results.append({
            'index': i,
            'files': len(group),
            'total': r.get('total', 0),
            'passed': r.get('passed', 0),
            'failed': r.get('failed', 0),
            'errors': r.get('errors', 0),
            'skipped': r.get('skipped', 0),
            'duration': r.get('duration', 0),
            'exit_code': r.get('exit_code'),
            'aborted': r.get('aborted'),
        })
        for k in ('total', 'passed', 'failed', 'errors', 'skipped'):
            agg[k] += r.get(k, 0)
        all_failed_nodeids.extend(_read_failed_nodeids(r.get('trace_id', '')))
        if not r.get('success'):
            agg['success'] = False
        if r.get('trusted') is False:
            agg['trusted'] = False
        if r.get('aborted'):
            agg['aborted_chunks'].append(f'chunk {i}: {r["aborted"]}')
            print(f'[CHUNKS] 批 {i} 中止, 继续后续批次 (该批结果仅覆盖中止前部分)')

    agg['duration'] = round(time.time() - start, 2)
    agg['trace_id'] = trace_id
    agg['exit_code'] = 0 if agg['success'] else 1
    agg['port'] = args.port
    agg['backend'] = _current_test_backend(args)
    agg['cmd'] = f'chunked --all (chunks={len(plan)})'
    agg['chunks'] = len(plan)
    agg['chunk_results'] = chunk_results
    if agg['total'] <= 0:
        agg['trusted'] = False
    if not agg['trusted']:
        agg['success'] = False
        print('[RESULT-UNTRUSTED] 分段全量无有效汇总（总 total=0 或有批不可信），不得判定为通过')

    # [TEST-EFF P1-6] 汇总各批 failed nodeid, 可信时刷新稳定清单
    if agg['trusted']:
        seen, nodeids = set(), []
        for nid in all_failed_nodeids:
            if nid not in seen:
                seen.add(nid)
                nodeids.append(nid)
        _write_failed_snapshot(nodeids, {
            'trace_id': trace_id,
            'scope': 'all',
            'total': agg['total'],
            'failed': agg['failed'],
            'errors': agg['errors'],
        }, backend=_current_test_backend(args))

    _write_json(agg, args)
    _print_summary(agg)
    return agg


def _configure_db_backend(args) -> int:
    """校验并注入 --db 后端环境（契约真源 meta/core/db_backends.py，fail-closed）。

    - 后端解析只读 --db / TEST_DB_BACKEND（不继承运行时 DB_BACKEND）；
    - 后端专属准备（DSN 校验/驱动可用/版本探测/env 注入）由 provider 钩子
      ``meta.tests.<backend>_test_provider.prepare_test_backend(profile, args)``
      实现（门面：meta.tests.test_db_support.prepare_test_backend）；新增后端
      只需注册 profile + provider，不改本函数。
    """
    db = _db_backends()
    try:
        backend = db.resolve_test_backend(raw=args.db)
    except db.BackendConfigError as e:
        print(f'[DB] {e}')
        return 2
    args.db = backend
    args.non_test_acknowledged = False
    profile = db.get_profile(backend)
    os.environ[db.ENV_TEST_BACKEND] = backend
    from meta.tests import test_db_support as tds
    return tds.prepare_test_backend(profile, args)


def _build_env(args, trace_id: str) -> dict:
    """构造 pytest 子进程环境 (TEST_ENTRY 满足 conftest 硬阻断)。"""
    db = _db_backends()
    backend = _current_test_backend(args)
    env = os.environ.copy()
    env['TEST_ENTRY'] = '1'  # 满足 conftest 硬阻断
    env[db.ENV_TEST_BACKEND] = backend
    profile = db.get_profile(backend)
    if profile.test_dsn_env:
        # 测试命名空间不继承运行时后端；profile 默认值强制覆盖（PG 等独立服务后端）
        env.pop(db.ENV_RUNTIME_BACKEND, None)
        env.update(profile.env_defaults)
        for key in (
            db.ENV_RUNTIME_SQLITE_PATH,
            *db.ENV_RUNTIME_SQLITE_PATH_ALIASES,
            'TEST_DB_PATH',
        ):
            env.pop(key, None)
    env['AGENT_PORT'] = str(args.port)
    env['AGENT_TRACE_ID'] = trace_id
    env.setdefault('META_LOG_LEVEL', 'WARNING')  # 测试时降噪: 服务端 INFO 日志不进终端
    env['PROGRESS_FILE'] = str(_progress_path(trace_id))
    # [TEST-EFF P1-5] 有界数据源缓存：每个测试文件一个临时库，连接池不设上限时
    # 内存随模块数线性增长（4 worker 实测 4.1GB 被内存熔断）。内存上限由
    # DS_CACHE_MAX=8 决定；空闲阈值只控制额外淘汰频率 —— 设大（30s）可减少
    # 「淘汰→外部持有者惰性重连」的抖动，对 SQLite 更温和（改动前 5s 过于激进）。
    env.setdefault('DS_CACHE_MAX', '8')
    env.setdefault('DS_CACHE_IDLE_SEC', '30')
    # [TEST-EFF P1-6] 本轮 failed nodeid 明细, 供 --failed 精确重跑
    env['FAILED_TESTS_FILE'] = str(_failed_path(trace_id))
    if args.json:
        env['AGENT_JSON_OUTPUT'] = str(RESULTS_DIR / args.json if not Path(args.json).is_absolute() else args.json)
    return env


def run_pytest(cmd: list, args) -> dict:
    """调 pytest, 收集结果, 写 JSON"""
    import uuid
    trace_id = uuid.uuid4().hex[:32]
    start = time.time()

    # [TEST-EFF P0-4] 阶段计时: 默认静默, TEST_PHASE_TIMING=1 时打印各阶段耗时,
    # 用于把「单文件墙钟」拆成 主进程准备 / 子进程 / 主进程收尾 三段。
    _t = time.time()

    def _mark(label):
        nonlocal _t
        if os.environ.get('TEST_PHASE_TIMING') != '1':
            return
        now = time.time()
        print(f'[TEST-PHASE] {label}: {now - _t:.2f}s (累计 {now - start:.2f}s)')
        _t = now

    env = _build_env(args, trace_id)
    backend = _current_test_backend(args)
    # [TEST-EFF P2-3b] 并行模式注入基础库快照，激活 conftest 的 per-worker 隔离
    # （仅本地文件后端 sqlite profile 声明 sqlite_path_env）
    sqlite_profile = _db_backends().get_profile(backend)
    needs_sqlite_file = sqlite_profile.sqlite_path_env is not None
    base_db = _prepare_shared_db(cmd) if needs_sqlite_file else None
    if base_db:
        # [TEST-EFF P2-3d] 非并行模式也走「模板 + 本轮副本」：测试写入副本，
        # 模板指纹得以保留，下一轮可直接复用（原实现写模板导致每轮重建 205MB）。
        if _parallel_workers(cmd) == 0:
            base_db = _make_run_copy(base_db, trace_id)
        env[sqlite_profile.sqlite_path_env] = base_db
        for alias in sqlite_profile.sqlite_path_env_aliases:
            env[alias] = base_db
        env['TEST_DB_PATH'] = base_db
    _mark('prepare_db(快照+本轮副本)')

    # [TEST-EFF P0-5] 每轮独立 pytest basetemp。旧实现所有轮次共用一个
    # pytest-of-<user> 根, 而 pytest 在 sessionfinish 会删除除最近 3 个以外的
    # 历史 run 目录: 实测积累 21374 文件 / 3.3GB 后, 单次退出光删目录就要 6.2s,
    # 且随历史持续恶化 (单文件墙钟里 pytest 自己只占 3.4s)。
    # 改为每轮独立 basetemp 后, 退出尾延迟归零; 目录由分离进程异步回收。
    run_basetemp = RESULTS_DIR / f'tmp_pytest_{trace_id[:12]}'
    cmd += [f'--basetemp={run_basetemp}']

    print(f'[TEST] cmd: {" ".join(cmd)}')
    print(f'[TEST] cwd: {PROJECT_ROOT}')
    print(f'[TEST] trace_id: {trace_id}')

    # [TEST-EFF P1-1] 本轮进度文件按 trace_id 隔离，无需清理历史残留；
    # 结束后只保留最近 5 份，避免目录膨胀
    stale_progress = _progress_path(trace_id)
    try:
        if stale_progress.exists():
            stale_progress.unlink()
    except OSError:
        pass

    # [TEST-EFF P2] 内存熔断 + 整体超时: 用 Popen 轮询进程树 RSS, 超限即定向终止,
    # 避免测试把整机内存/commit 吃光导致 IDE 卡死。关闭: TEST_MEM_LIMIT_MB=0
    # 默认 8192MB: 4 worker 实测峰值 6.29GB（2026-12-10，91% 进度处），
    # 6144 会熔断；8192 留 ~1.9GB 缓冲，内存更大的机器可用 TEST_MEM_LIMIT_MB 上调。
    try:
        mem_limit_mb = int(os.environ.get('TEST_MEM_LIMIT_MB', '8192') or 0)
    except ValueError:
        mem_limit_mb = 8192
    # [TEST-EFF P2-2 R10] 卡死看门狗: pytest.ini 已移除全局 --timeout (每用例一个
    # Timer 线程, 资源紧张时 timer.start() 抛 can't start new thread 直接整轮崩)。
    # 这里改为看进度文件心跳: 超过 TEST_STALL_TIMEOUT 秒没有新 report 即判卡死,
    # 定向杀测试进程树并保留最后进度。关闭: TEST_STALL_TIMEOUT=0
    try:
        stall_timeout = int(os.environ.get('TEST_STALL_TIMEOUT', '600') or 0)
    except ValueError:
        stall_timeout = 600
    progress_file = stale_progress
    aborted = None
    exit_code = -2
    try:
        proc = subprocess.Popen(
            cmd,
            cwd=str(PROJECT_ROOT),
            env=env,
            stdout=None,  # 继承终端, 保持实时输出
            stderr=None,
        )
        deadline = time.time() + args.timeout if args.timeout else None
        last_beat = time.time()
        while proc.poll() is None:
            if stall_timeout > 0:
                try:
                    if progress_file.exists():
                        last_beat = max(last_beat, progress_file.stat().st_mtime)
                except OSError:
                    pass
                idle = time.time() - last_beat
                if idle > stall_timeout:
                    aborted = f'STALL {int(idle)}s 无新进度'
                    print(f'[STALL-GUARD] {int(idle)}s 无新 report (> {stall_timeout}s), '
                          f'判定卡死, 定向终止 (调高: TEST_STALL_TIMEOUT; 关闭: =0)')
                    _kill_tree(proc.pid)
                    break
            if mem_limit_mb > 0:
                mb = _tree_rss_mb(proc.pid)
                if mb > mem_limit_mb:
                    aborted = f'MEM_GUARD {mb}MB > {mem_limit_mb}MB'
                    print(f'[MEM-GUARD] 测试进程树 RSS={mb}MB 超过上限 {mem_limit_mb}MB, '
                          f'定向终止以免拖死整机 (调高: TEST_MEM_LIMIT_MB; 关闭: =0)')
                    _kill_tree(proc.pid)
                    break
            if deadline and time.time() > deadline:
                aborted = f'TIMEOUT {args.timeout}s'
                print(f'[TEST] TIMEOUT after {args.timeout}s')
                _kill_tree(proc.pid)
                break
            time.sleep(2)
        exit_code = proc.wait(timeout=30)
    except Exception as e:
        print(f'[TEST] ERROR: {e}')
        exit_code = -2
    _mark('child(含启动/收集/用例/退出清理)')
    _detach_rmtree(run_basetemp)
    if aborted and aborted.startswith('MEM_GUARD'):
        exit_code = -3
    elif aborted and aborted.startswith('STALL'):
        exit_code = -4
    elif aborted:
        exit_code = -1

    # [TEST-EFF P2-3c] worker 库每轮必清；base_test.db 未过期则保留，
    # 下一轮命中指纹即跳过 205MB 快照生成与 schema 预热（纯静态测试省 10s+）。
    if base_db:
        _cleanup_worker_dbs(trace_id)
        _drop_stale_snapshot()
    _mark('cleanup_worker_dbs')

    duration = time.time() - start

    # 解析结果
    result = {
        'success': exit_code == 0,
        'duration': round(duration, 2),
        'trace_id': trace_id,
        'exit_code': exit_code,
        'port': args.port,
        'backend': backend,
        'cmd': ' '.join(cmd),
    }
    if getattr(args, 'non_test_acknowledged', False):
        result['non_test_acknowledged'] = True
    if aborted:
        result['aborted'] = aborted

    # [TEST-EFF P1-1] 读本轮进度文件（按 trace_id 隔离）
    progress_file = _progress_path(trace_id)
    if progress_file.exists():
        try:
            progress = json.loads(progress_file.read_text(encoding='utf-8'))
            p = progress.get('progress', {})
            result['total'] = p.get('total', 0)
            result['passed'] = p.get('passed', 0)
            result['failed'] = p.get('failed', 0)
            result['errors'] = p.get('errors', 0)
            result['skipped'] = p.get('skipped', 0)
        except Exception:
            pass

    # [TEST-EFF P1-2] 结果契约：以下任一情况判为不可信，不能当作"通过"。
    #   ① 没有任何汇总数字（进程被信号杀掉 / 调度器 atexit 抢先退出时旧实现会漏汇总）
    #   ② exit != 0 但 F=E=0（失败被吞或汇总缺失，典型是 Ctrl-C / 中断退出码）
    has_summary = 'total' in result
    result['trusted'] = has_summary and not (
        exit_code != 0 and result.get('failed', 0) == 0 and result.get('errors', 0) == 0
    )
    if not result['trusted']:
        result['success'] = False
        print('[RESULT-UNTRUSTED] 本轮无有效汇总（①无 total 或 ②exit!=0 但 F=E=0），'
              '不得判定为通过；请复跑该范围')

    # [TEST-EFF P1-6] 可信轮次才刷新失败清单, 中断/熔断轮次不得污染它
    _save_failed_snapshot(trace_id, result, args)

    _prune_progress_files()
    _write_json(result, args)
    _print_summary(result)

    return result


def _write_json(result: dict, args) -> None:
    """按 --json 参数落盘结果文件。"""
    if not args.json:
        return
    json_path = Path(args.json)
    if not json_path.is_absolute():
        json_path = RESULTS_DIR / args.json
    json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'[TEST] JSON saved: {json_path}')


def _print_summary(result: dict) -> None:
    """打印统一结果摘要。"""
    print('=' * 60)
    print(f'Trace ID:  {result["trace_id"]}')
    print(f'Backend:   {result.get("backend", "sqlite")}')
    if result.get('non_test_acknowledged'):
        print('DSN Guard: NON-TEST ACKNOWLEDGED (!) 非 *_test 库，结果不可用于门禁')
    print(f'Duration:  {result["duration"]:.2f}s')
    print(f'Exit:      {result["exit_code"]}')
    if 'total' in result:
        print(f'Total:     {result["total"]} (P={result["passed"]}, F={result["failed"]}, E={result["errors"]}, S={result.get("skipped", 0)})')
    if result.get('precheck_failed'):
        print('Precheck:  FAIL (collection 阶段即失败, 未执行用例)')
    if result.get('trusted') is False:
        print('Trusted:   NO (汇总不可信, 不构成通过证据)')
    print(f'Success:   {result["success"]}')
    print('=' * 60)


def _auto_assign_port() -> int:
    """[P0 v3.18.5+] 自动分配空闲端口 (避免 3010 默认冲突)

    策略: 优先 3011-3019 (3010 留给"主 Agent"), 选第一个
        - 没有 .service_status_<port>.json
        - 没有 .service_manager_<port>.lock
        - 端口未被占用
    全占 → fallback 3010 + WARNING
    """
    for port in range(3011, 3020):
        status_file = PROJECT_ROOT / f'.service_status_{port}.json'
        lock_file = PROJECT_ROOT / f'.service_manager_{port}.lock'
        if status_file.exists() or lock_file.exists():
            continue
        # 端口未被占 → 选它
        return port
    # 全占 fallback
    print('[AUTO-PORT-WARN] 3011-3019 全部被占用, fallback 3010 (可能与其他 Agent 冲突)')
    return 3010


def _preflight_service_age(port: int, max_age: int = 300) -> None:
    """[P0 v3.18.5+] preflight 检查服务年龄

    检测 .service_status_<port>.json 是否过期 (>5min)
    避免"重启了但没生效"陷阱
    """
    status_file = PROJECT_ROOT / f'.service_status_{port}.json'
    if not status_file.exists():
        return  # 没启动过, 不警告

    try:
        age = time.time() - status_file.stat().st_mtime
        if age > max_age:
            print(f'[PREFLIGHT-WARN] 端口 {port} 服务已运行 {int(age)}s '
                  f'(> {max_age}s), 可能不是最新代码')
            print(f'  建议先: powershell -File scripts/service_manager.ps1 '
                  f'restart -Port {port}')
    except OSError:
        pass


def _preflight_schema_drift() -> None:
    """schema 源文件比 generated_schema.sql 新时提示 (跨会话未提交改动的典型症状)。

    症状: 测试报 `no such column: xxx`, 但代码路径与改动无关 —— 通常是
    别的会话改了 meta/schemas/*.yaml 而没重新生成 DDL。
    """
    schema_dir = PROJECT_ROOT / 'meta' / 'schemas'
    if str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))
    from meta.core.backend_contracts import (
        BACKEND_SQLITE,
        schema_snapshot_file,
        schema_snapshot_name,
    )
    generated = schema_snapshot_file(BACKEND_SQLITE, root=PROJECT_ROOT)
    snapshot_name = schema_snapshot_name(BACKEND_SQLITE)
    try:
        if not generated.exists():
            return
        sources = list(schema_dir.glob('*.yaml'))
        if not sources:
            return
        newest = max(sources, key=lambda p: p.stat().st_mtime)
        lag = newest.stat().st_mtime - generated.stat().st_mtime
        if lag > 60:
            print(f'[SCHEMA-DRIFT] {newest.name} 比 {snapshot_name} 新 '
                  f'{int(lag / 60)} 分钟')
            dirty = ''
            try:
                dirty = subprocess.run(
                    ['git', 'status', '--porcelain', '--', newest.name],
                    capture_output=True, text=True, cwd=str(schema_dir), timeout=5,
                ).stdout.strip()
            except Exception:
                pass
            if dirty:
                print('  [归属] 该 schema 文件当前未提交：若本会话没改它, 属于其他会话的在途改动, 与本轮回归无关')
            else:
                print('  若测试报 no such column, 先确认是否为其他会话未提交的 schema 改动')
    except OSError:
        pass


def _ready_scope_error(args) -> int:
    """非 SQLite 后端下校验选择范围属于该后端的就绪白名单；否则显式 unsupported 报错。

    就绪范围来源 ``meta/core/backend_manifests/<backend>.json``（scope_mode=all 的后端全量允许）。
    禁止"跑全量时静默跳过非就绪套件"造成假绿：宽范围 selector 直接拒绝，
    显式目标只要有一个不在白名单中就整体退出 2。
    日志前缀对 pg 保持 ``[PG-UNSUPPORTED] pg_unsupported`` 兼容既有约定。
    """
    manifests = _backend_manifests()
    backend = _current_test_backend(args)
    if manifests.scope_mode(backend) == manifests.SCOPE_ALL:
        return 0
    tag = backend.upper()
    token = f'{backend}_unsupported'
    ready = tuple(manifests.ready_test_files(backend))
    broad = [f'--{flag}' for flag in ('all', 'unit', 'integration', 'fast', 'slow', 'skip', 'perf')
             if getattr(args, flag, False)]
    if getattr(args, 'profile', None):
        broad.append(f'--profile {args.profile}')
    if getattr(args, 'shard', None):
        broad.append(f'--shard {args.shard}')
    if broad:
        print(f'[{tag}-UNSUPPORTED] {token}: %s 覆盖非就绪套件，--db={backend} 下禁止静默跳过'
              % ' '.join(broad))
        print(f'[{tag}-UNSUPPORTED] 请用 --file 显式运行 {backend} 就绪套件'
              f'（meta/core/backend_manifests/{backend}.json::ready_test_files）:')
        for rel in ready:
            print(f'  - {rel}')
        return 2

    targets = []
    if args.file:
        targets = [p.strip() for p in args.file.split(',') if p.strip()]
    elif args.single:
        targets = [args.single.split('::', 1)[0]]
    elif getattr(args, 'changed', False):
        targets = [str(p) for p in getattr(args, 'changed_files', [])]
    elif args.failed:
        targets = [str(nid).split('::', 1)[0]
                   for nid in getattr(args, 'failed_nodeids', [])]
        if not targets:
            return 0  # 清单稍后在 failed 分支解析后再校验
    else:
        print(f'[{tag}-UNSUPPORTED] {token}: 未指定 selector（默认全量 unit 套件），'
              f'--db={backend} 需显式 --file 指定就绪套件')
        return 2

    unsupported = []
    for target in targets:
        rel = _rel_to_root(str(target))
        if not manifests.is_ready(backend, rel):
            unsupported.append(rel)
    if unsupported:
        print(f'[{tag}-UNSUPPORTED] {token}: 以下套件尚未就绪（--db={backend} 不执行）:')
        for rel in unsupported[:20]:
            print(f'  - {rel}')
        if len(unsupported) > 20:
            print(f'  ... 共 {len(unsupported)} 个文件')
        print(f'[{tag}-UNSUPPORTED] {backend} 就绪白名单见 '
              f'meta/core/backend_manifests/{backend}.json::ready_test_files')
        return 2
    return 0


def main() -> int:
    global PROJECT_ROOT, TEST_DIR, RESULTS_DIR, PERF_DIR
    try:
        sys.stdout.reconfigure(line_buffering=True)  # detached 重定向时也能实时看到进度
    except Exception:
        pass
    args = parse_args()
    if args.strict:
        # [TEST-EFF P0-1] 诊断模式: conftest._setup_strict_mode() 读 TEST_STRICT,
        # 把 pytest.skip 猴补为 pytest.fail, 用于定位 except→skip 的假绿。
        os.environ['TEST_STRICT'] = '1'
        print('[STRICT] TEST_STRICT=1: pytest.skip 将转为 FAIL (诊断模式, 不适合日常回归)')
    if args.root:
        PROJECT_ROOT = Path(args.root)
        TEST_DIR = PROJECT_ROOT / 'meta' / 'tests'
        # [TEST-EFF P0-1b] PERF_DIR 原先只在模块导入期算一次，--root 指向 worktree 时
        # 仍指向主工作树，--ignore/--perf 全部打偏（worktree 里 performance/ 会被
        # 当普通用例收集）。这里跟随 --root 一起重算。
        PERF_DIR = TEST_DIR / 'performance'
        RESULTS_DIR = PROJECT_ROOT / 'test_temp'
        RESULTS_DIR.mkdir(exist_ok=True)

    db_rc = _configure_db_backend(args)
    if db_rc != 0:
        return db_rc

    # [TEST-EFF P2] 每轮开跑前清一次过期临时产物 (只删 6 小时前的, 不碰并发会话)
    _prune_test_temp(RESULTS_DIR)

    # [P0] 自动分配 AGENT_PORT (避免 3010 默认冲突)
    if args.port is None:
        if not os.environ.get('AGENT_PORT'):
            args.port = _auto_assign_port()
            print(f'[AUTO-PORT] 分配端口 {args.port}')
        else:
            args.port = int(os.environ['AGENT_PORT'])

    # [P0] preflight 服务年龄检查
    _preflight_service_age(args.port)
    _preflight_schema_drift()

    if args.status:
        return show_status()

    # 状态查询不需要清理临时目录: 放到 status 分支之后, 避免纯查询也扫描/删除
    _cleanup_stale_temp_dirs()

    # [TEST-LAYER B2] 执行画像与分片/全量的互斥校验
    selector_flags = ('all', 'unit', 'integration', 'fast', 'slow', 'failed', 'skip',
                      'file', 'single', 'changed', 'perf')

    if args.perf:
        conflicts = [f'--{f}' for f in selector_flags
                     if f != 'perf' and getattr(args, f)]
        if conflicts:
            print(f'[TEST] --perf 不能与 {" ".join(conflicts)} 同用')
            return 2
        if not PERF_DIR.is_dir():
            print(f'[PERF] 目录不存在: {PERF_DIR}')
            return 2

    if args.changed:
        conflicts = [f'--{f}' for f in selector_flags
                     if f != 'changed' and getattr(args, f)]
        if conflicts:
            print(f'[TEST] --changed 不能与 {" ".join(conflicts)} 同用')
            return 2
        base = args.base or 'HEAD'
        changed = _git_changed_files(base)
        if not changed:
            print(f'[CHANGED] {base} 以来无变更, 无需测试')
            return 0
        selected, rows, unmapped = _map_changed_to_tests(
            changed, _collect_test_files(), _load_import_index(changed))
        print(f'[CHANGED] {base} 以来变更 {len(changed)} 个文件 -> 命中 '
              f'{len(selected)} 个测试文件')
        for rel, count in rows:
            print(f'  - {rel} -> {count}')
        for rel in unmapped:
            print(f'  ! {rel} 未映射到测试')
        if not selected:
            print('[CHANGED] 没有可跑的测试; 建议改用 --fast (全量跳过 slow)')
            return 2
        if len(selected) > 200:
            print(f'[CHANGED] 命中 {len(selected)} 个文件, 已接近全量;'
                  f' 建议改用 --fast')
        elif unmapped:
            print('[CHANGED] 存在未映射变更, 建议补跑一次 --fast')
        args.changed_files = selected
    scope_rc = _ready_scope_error(args)
    if scope_rc != 0:
        return scope_rc
    if args.profile:
        conflicts = [f'--{f}' for f in selector_flags if getattr(args, f)]
        if conflicts:
            print(f'[TEST] --profile 不能与 {" ".join(conflicts)} 同用')
            return 2
    if args.shard:
        conflicts = [f'--{f}' for f in selector_flags + ('profile',) if getattr(args, f)]
        if conflicts:
            print(f'[TEST] --shard 不能与 {" ".join(conflicts)} 同用')
            return 2
        i, n = _parse_shard(args.shard)
        files = _collect_test_files()
        plan = _chunk_plan(files, n)
        if i > len(plan):
            print(f'[SHARD] 第 {i} 片超出范围 (共 {len(plan)} 片, {len(files)} 个文件)')
            return 2
        group = plan[i - 1]
        print(f'[SHARD] 分片 {i}/{n}: {len(group)} 个文件 (全量 {len(files)} 文件)')
        # [TEST-EFF P0-1] 冻结耗时画像: 各分片必须基于同一份画像选文件，
        # 否则分片 1 跑完刷新画像会改变后续分片计划，造成覆盖遗漏/重复。
        os.environ['TEST_DURATIONS_NO_WRITE'] = '1'
        cmd = [sys.executable, '-m', 'pytest'] + group + [
            '-n', '0', '-q', '--tb=short', f'--durations={args.durations}']
        result = run_pytest(cmd, args)
        args._perf_scope = [_rel_to_root(str(p)) for p in group]
        _perf_gate(args)
        return 0 if result['success'] else 1

    if args.profile == 'nightly':
        args.all = True
        if not args.chunks:
            args.chunks = 8
    elif args.profile == 'pr':
        # 合入前画像: 全量跳过 slow, 与 nightly 同分段链路 (每批独立进程释放内存)
        args.all = True
        args.fast = True
        if not args.chunks:
            args.chunks = 8

    # [TEST-LAYER B2] 全量不分段默认拒绝: 单进程全量实测累积 2GB+,
    # 在 ~28.7% 处把 IDE 一起拖死。显式 --allow-unchunked / TEST_ALLOW_UNCHUNKED=1 才放行。
    if args.all and not args.chunks:
        file_count = len(_collect_test_files())
        if file_count > 200 and not (
                args.allow_unchunked or os.environ.get('TEST_ALLOW_UNCHUNKED') == '1'):
            print(f'[TEST-GUARD] 拒绝执行不分段全量: {file_count} 个测试文件 (约 2 万用例),'
                  f' 单进程会累积 2GB+ 内存并可能拖死 IDE')
            print('  推荐: python d:\\filework\\test.py --all --chunks 8')
            print('  或:   python d:\\filework\\test.py --profile nightly')
            print('  CI/运维需单进程全量时显式加 --allow-unchunked (或 TEST_ALLOW_UNCHUNKED=1)')
            return 2

    # [TEST-EFF P1-3c] 分段跑全量: 每批独立进程, 避免单进程内存累积触发熔断
    if args.all and args.chunks and args.chunks > 0:
        result = run_chunked(args)
        args._perf_scope = [_rel_to_root(str(p)) for p in _collect_test_files()]
        _perf_gate(args)
        return 0 if result['success'] else 1

    # [TEST-EFF P1-6] --failed 按上轮落盘的 nodeid 精确重跑
    if args.failed:
        mode, nodeids = _resolve_failed_scope(args.db)
        if mode == 'none':
            print('[FAILED] 无可重跑的失败用例（上一轮可信运行无失败，或尚无基线清单）')
            print('         如需建立基线: python d:\\filework\\test.py --all | --chunks')
            return 0
        args.failed_nodeids = nodeids
        scope_rc = _ready_scope_error(args)
        if scope_rc != 0:
            return scope_rc
        print(f'[FAILED] 按上一轮清单精确重跑 {len(nodeids)} 个用例')

    cmd = build_pytest_cmd(args)
    if cmd is None:
        if args.quarantine:
            print('[QUARANTINE] 清单为空或不可读, 无需复跑')
            return 0
        return show_status()

    result = run_pytest(cmd, args)
    _perf_gate(args)
    return 0 if result['success'] else 1


if __name__ == '__main__':
    sys.exit(main())
