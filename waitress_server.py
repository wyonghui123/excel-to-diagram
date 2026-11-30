# -*- coding: utf-8 -*-
"""
Waitress WSGI server (v3.8 + v3.18 SQLite P0 保护)
=============================

方案 A 修订: Windows 用 waitress 替代 gunicorn
- 单进程 (单 worker)
- 多线程 (默认 4 线程, 可配)
- 跨平台 (Windows / Linux / macOS)
- 支持 SSE streaming
- 不需要 fcntl (Linux 限制)
- 单进程 → 不会 fork → SQLite 安全 (FR-001)

[WARNING] v3.18 P0 警告:
  生产环境同样使用 SQLite (architecture.db)。
  waitress 本身单进程, 但多个 waitress 实例 (不同端口或服务重启中) 会
  并发写 DB, 导致 WAL 损坏。本文件已加跨进程文件锁 + 启动时完整性检查。

Usage:
    waitress-serve --host=0.0.0.0 --port=3010 --threads=8 meta.server:app

或通过 Python:
    python -m waitress --host=0.0.0.0 --port=3010 --threads=8 meta.server:app

特性:
- threads=8: 8 个并发请求
- 单进程: SQLite WAL 安全
- streaming: 支持 SSE / chunked
"""
import multiprocessing
import os
import sys
import time
import json
import sqlite3
import atexit
import signal

# [DECORATIVE] v3.18 + v3.20: 多 agent 端口支持 (AGENT_PORT env, 默认读 scripts/ports.json)
# 🆕 v3.20: 增强 fallback - 错误处理 + 范围检查 + 启动日志
# [P1 端口单一真源] 兜底端口读 scripts/ports.json(backend), 读失败才用 3010
def _default_port():
    try:
        _ports_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'scripts', 'ports.json')
        with open(_ports_file, 'r', encoding='utf-8') as f:
            return int(json.load(f)['backend'])
    except Exception:
        return 3010


_DEFAULT_PORT = _default_port()


def _get_agent_port():
    """Resolve AGENT_PORT with safe fallback + validation.

    Priority:
      1. os.environ['AGENT_PORT'] (int convertible, 1-65535)
      2. _DEFAULT_PORT = scripts/ports.json(backend)
    """
    raw = os.environ.get('AGENT_PORT')
    if raw is None or raw == '':
        port = _DEFAULT_PORT
        print(f'[WAITRESS] AGENT_PORT not set, using default {port}')
        return port
    try:
        port = int(raw)
    except (ValueError, TypeError):
        print(f'[WAITRESS] AGENT_PORT={raw!r} is not an integer, '
              f'falling back to default {_DEFAULT_PORT}')
        return _DEFAULT_PORT
    if not (1 <= port <= 65535):
        print(f'[WAITRESS] AGENT_PORT={port} out of range (1-65535), '
              f'falling back to default {_DEFAULT_PORT}')
        return _DEFAULT_PORT
    return port


AGENT_PORT = _get_agent_port()


# [DECORATIVE] v3.18: DB 进程级文件锁 (跨所有 waitress/gunicorn/pytest 实例)
# [§3.3.6] 锁跟随平台库目录（一库一锁）—— 多实例各用各的 SQLITE_DB_PATH 时
#   不会互相挡住；单库多进程仍被同一把锁拦下（原保护不变）。
def _resolve_db_lock_file():
    repo_root = os.path.dirname(os.path.abspath(__file__))
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)
    from meta.core.db_path import get_db_lock_path
    return get_db_lock_path()


_DB_LOCK_FILE = _resolve_db_lock_file()
_db_lock_fd = None


def _acquire_db_lock():
    """获取 DB 进程级文件锁。Windows 用 msvcrt, Linux 用 fcntl。"""
    global _db_lock_fd
    try:
        if os.path.exists(_DB_LOCK_FILE):
            # 验证锁文件 PID 是否存活, 如果死了说明是 stale 锁
            try:
                with open(_DB_LOCK_FILE, 'r') as f:
                    first_line = f.readline().strip()
                    if first_line and first_line.isdigit():
                        stale_pid = int(first_line)
                        if _is_pid_alive(stale_pid):
                            print(f'[WAITRESS][P0 启动失败] 另一个实例 PID={stale_pid} 持有 DB 锁!')
                            return False
                        else:
                            print(f'[WAITRESS] 清理 stale 锁 (PID={stale_pid} 已死)')
                            try:
                                os.unlink(_DB_LOCK_FILE)
                            except OSError:
                                pass
            except (OSError, ValueError):
                pass

        _db_lock_fd = open(_DB_LOCK_FILE, 'w')
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(_db_lock_fd.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(_db_lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        _db_lock_fd.write(f"{os.getpid()}\n{time.time()}\n")
        _db_lock_fd.flush()
        return True
    except (BlockingIOError, IOError, OSError):
        return False


def _release_db_lock():
    """释放 DB 进程级文件锁。"""
    global _db_lock_fd
    if _db_lock_fd:
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(_db_lock_fd.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(_db_lock_fd, fcntl.LOCK_UN)
        except Exception:
            pass
        try:
            _db_lock_fd.close()
        except Exception:
            pass
        _db_lock_fd = None
    try:
        if os.path.exists(_DB_LOCK_FILE):
            os.unlink(_DB_LOCK_FILE)
    except OSError:
        pass


def _is_pid_alive(pid):
    """检查 PID 是否存活。"""
    if os.name == 'nt':
        import ctypes
        kernel32 = ctypes.windll.kernel32
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            exit_code = ctypes.c_ulong()
            ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
            return bool(ok) and exit_code.value == STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    else:
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False


def _emit_startup_failure(error_code, message, suggestion, details=None):
    """[FR-014] 启动失败结构化输出（JSON + 中文修复建议），由调用方 sys.exit(1)。"""
    payload = {
        'event': 'startup_failure',
        'success': False,
        'error_code': error_code,
        'message': message,
        'suggestion': suggestion,
        'details': details or {},
    }
    print(json.dumps(payload, ensure_ascii=False))
    print(f'[WAITRESS][P0 启动失败] {message}')
    for key, value in (details or {}).items():
        print(f'  {key}: {value}')
    print(f'  建议: {suggestion}')


def _check_db_integrity_at_startup():
    """[DECORATIVE] 启动时 fail-fast integrity check, 损坏/被锁则不启动。"""
    db_path = os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        'meta', 'architecture.db'
    )
    if not os.path.exists(db_path):
        return  # 首次启动正常
    try:
        conn = sqlite3.connect(db_path, timeout=5)
        result = conn.execute("PRAGMA integrity_check").fetchone()
        conn.close()
        if result and result[0] != 'ok':
            _emit_startup_failure(
                'startup_db_corrupted', f'DB 完整性校验失败: {result[0]}',
                'python d:\\filework\\test.py --force-recover-db',
                {'DB 路径': db_path},
            )
            sys.exit(1)
    except sqlite3.OperationalError as e:
        if 'locked' in str(e).lower() or 'busy' in str(e).lower():
            _emit_startup_failure(
                'startup_db_locked', 'DB 被锁定（其他进程正在写库，无法启动）',
                'python scripts/service_manager.py doctor --fix 清理残留锁后重启服务',
                {'DB 路径': db_path, '错误详情': str(e)},
            )
            sys.exit(1)
        _emit_startup_failure(
            'startup_db_unavailable', f'DB 不可用: {e}',
            'python scripts/service_manager.py doctor --fix',
            {'DB 路径': db_path},
        )
        sys.exit(1)
    except sqlite3.DatabaseError as e:
        _emit_startup_failure(
            'startup_db_corrupted', f'DB 已损坏: {e}',
            'python d:\\filework\\test.py --force-recover-db',
            {'DB 路径': db_path},
        )
        sys.exit(1)


# [DECORATIVE] v3.8: 启动前 hook
def _on_starting():
    print('[WAITRESS] Starting v3.18 (1 process × 8 threads + DB lock)')
    print(f'[WAITRESS] Bind: 0.0.0.0:{AGENT_PORT}')
    print(f'[WAITRESS] PID: {os.getpid()}')
    print(f'[WAITRESS] AGENT_PORT: {AGENT_PORT}')
    print(f'[WAITRESS] FLASK_DEBUG: {os.environ.get("FLASK_DEBUG", "not set")}')

    # [DECORATIVE] P0 防御检查
    _check_db_integrity_at_startup()

    # [DECORATIVE] 获取跨进程文件锁
    if not _acquire_db_lock():
        _emit_startup_failure(
            'startup_db_locked', 'DB 锁被占用，无法启动（已有其他服务实例持有 DB 锁）',
            'python scripts/service_manager.py doctor --fix 清理残留锁后重启服务',
            {'锁文件': _DB_LOCK_FILE},
        )
        sys.exit(1)
    print(f'[WAITRESS] DB process lock acquired: {_DB_LOCK_FILE}')

    # 注册退出 hook
    atexit.register(_release_db_lock)
    try:
        signal.signal(signal.SIGTERM, lambda s, f: (_release_db_lock(), sys.exit(0)))
        signal.signal(signal.SIGINT, lambda s, f: (_release_db_lock(), sys.exit(0)))
    except (AttributeError, ValueError):
        pass  # Windows 不支持所有信号


_on_starting()


# [DECORATIVE] v3.8: 用 waitress 直接 serve Flask app
# 这一行让 waitress-serve 直接 import 时执行
from meta.server import create_app  # noqa: E402

# [DECORATIVE] v3.8: 关键修复 - create_app() 必须在 __main__ 之外
# 让 waitress-serve 也能 import 到 application
try:
    from meta.server import create_app
    application = create_app()
except Exception as e:
    print(f'[WAITRESS] Failed to create app: {e}')
    _release_db_lock()
    raise

print(f'[WAITRESS] App created: {application is not None}')

if __name__ == '__main__':
    import sys
    use_flask = os.environ.get('USE_FLASK_DEV') == '1'
    try:
        if use_flask:
            print('[WAITRESS] Using Flask dev server (USE_FLASK_DEV=1)')
            application.run(host='0.0.0.0', port=AGENT_PORT, debug=False, use_reloader=False)
        else:
            print('[WAITRESS] Starting waitress.serve()')
            from waitress import serve
            serve(
                application,
                host='0.0.0.0',
                port=AGENT_PORT,  # [DECORATIVE] v3.18: 来自 env AGENT_PORT
                threads=8,
                ident=f'bo_action_server_v3.18_port{AGENT_PORT}',
                # 调优
                channel_timeout=60,
                recv_bytes=65536,
                send_bytes=65536,
            )
    except Exception as e:
        print(f'[WAITRESS] Server ERROR: {type(e).__name__}: {e}')
        import traceback
        traceback.print_exc()
        raise
    finally:
        _release_db_lock()
