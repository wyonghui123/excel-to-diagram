# -*- coding: utf-8 -*-
"""
[DECORATIVE] v3.16: DB 自动备份脚本
============================

Usage:
    # 一次性备份
    python scripts/backup_db.py

    # 定时 (cron) - 每小时备份 1 次, 保留 24 个
    python scripts/backup_db.py --watch 3600 --keep 24

    # 手动指定保留数量
    python scripts/backup_db.py --keep 7

    # 仅检查, 不备份
    python scripts/backup_db.py --check

Exit codes:
    0 - 成功
    1 - 失败
    2 - 警告 (备份 OK 但清理失败)
"""
import argparse
import os
import sys
import time
from datetime import datetime

# [DECORATIVE] v3.16: 找项目根 (从 scripts/ 跑时)
_HERE = os.path.dirname(os.path.abspath(__file__))
_PROJECT_ROOT = os.path.dirname(_HERE)
sys.path.insert(0, _PROJECT_ROOT)

# 默认配置
DEFAULT_DB = os.path.join(_PROJECT_ROOT, 'meta', 'architecture.db')
DEFAULT_BACKUP_DIR = os.path.join(_PROJECT_ROOT, 'meta', 'backups')


def _format_size(size_bytes: int) -> str:
    """格式化为可读 size"""
    size = float(size_bytes)
    for unit in ['B', 'KB', 'MB', 'GB']:
        if size < 1024:
            return '%.1f%s' % (size, unit)
        size /= 1024
    return '%.1fTB' % size


def _ensure_dir(path: str) -> None:
    """确保目录存在"""
    os.makedirs(path, exist_ok=True)


def _resolve_ops_backend() -> str:
    """后端分派统一入口（运行时后端解析，经 db_ops 中性门面）。"""
    from meta.core.db_ops import dispatch_backend
    return dispatch_backend()


def _provider_info() -> dict:
    from meta.core.db_ops import provider_info
    return provider_info()


def backup_db(db_path: str = DEFAULT_DB,
              backup_dir: str = DEFAULT_BACKUP_DIR,
              keep: int = 24) -> dict:
    """执行一次 DB 备份（按后端 provider 分派）。

    Returns: dict with keys {success, filename, size_bytes, duration_ms, integrity}
    """
    from meta.core import db_ops
    try:
        info = _provider_info()
    except Exception as e:
        return {'success': False, 'error': f'后端解析失败: {e}'}
    return db_ops.backup(
        backend=info['backend'],
        db_path=db_path,
        backup_dir=backup_dir,
        keep=keep,
    )


def cleanup_old_backups(backup_dir: str = DEFAULT_BACKUP_DIR, keep: int = 24) -> int:
    """清理旧备份, 保留最新的 N 个

    Returns: 删除数量
    """
    from meta.core import db_ops
    return db_ops.cleanup_old_backups(
        backup_dir=backup_dir, keep=keep)


def list_backups(backup_dir: str = DEFAULT_BACKUP_DIR) -> list:
    """列出所有备份"""
    from meta.core import db_ops
    items = db_ops.list_backups(backup_dir=backup_dir)
    backups = []
    for b in items:
        size_label = b.get('size_label')
        if not size_label:
            size_label = _format_size(b.get('size', 0))
        mtime = b.get('mtime_iso')
        if not mtime:
            mtime = datetime.fromtimestamp(b.get('mtime', 0)).isoformat()
        backups.append({
            'filename': b['filename'],
            'size': size_label,
            'mtime': mtime,
        })
    return backups


def watch_mode(interval: int, keep: int, db_path: str, backup_dir: str):
    """守护进程模式 - 每 N 秒备份 1 次"""
    print(f'[REFRESH] 监控模式启动 (每 {interval}s 备份, 保留 {keep} 个)')
    while True:
        try:
            result = backup_db(db_path, backup_dir, keep)
            if result.get('success'):
                print(f'[OK] [{datetime.now().isoformat()}] {result["filename"]} '
                      f'({result["size"]}, {result["duration_ms"]}ms, integrity={result["integrity"]})')
            else:
                print(f'[X] [{datetime.now().isoformat()}] 备份失败: {result.get("error")}')
        except Exception as e:
            print(f'[X] [{datetime.now().isoformat()}] 异常: {e}')
        time.sleep(interval)


def main():
    parser = argparse.ArgumentParser(
        description='DB 自动备份 - DB 损坏预防方案 2/3',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument('--db', default=DEFAULT_DB, help=f'数据库路径 (默认: {DEFAULT_DB})')
    parser.add_argument('--backup-dir', default=DEFAULT_BACKUP_DIR, help=f'备份目录 (默认: {DEFAULT_BACKUP_DIR})')
    parser.add_argument('--keep', type=int, default=24, help='保留最新 N 个备份 (默认: 24)')
    parser.add_argument('--watch', type=int, metavar='SECONDS', help='监控模式, 每 N 秒备份 1 次')
    parser.add_argument('--list', action='store_true', help='列出所有备份')
    parser.add_argument('--check', action='store_true', help='仅检查 DB 完整性, 不备份')
    parser.add_argument('--no-cleanup', action='store_true', help='不清理旧备份')
    args = parser.parse_args()

    if args.list:
        backups = list_backups(args.backup_dir)
        print(f'备份列表 ({len(backups)} 个):')
        for b in backups:
            print(f'  {b["filename"]:50s} {b["size"]:>10s}  {b["mtime"]}')
        return 0

    if args.check:
        from meta.core import db_ops
        try:
            info = _provider_info()
        except Exception as e:
            print(f'[X] 后端解析失败: {e}')
            return 1
        dsn = args.db if info.get('is_file_based') else None
        try:
            report = db_ops.health_checks(dsn=dsn)
        except Exception as e:
            print(f'[X] 健康检查失败: {e}')
            return 1
        healthy = report['overall'] != 'unhealthy'
        print(f"[{'OK' if healthy else 'X'}] "
              f"{info.get('label', info['backend'])} 健康检查: "
              f"{report['overall']} ({report['dsn']})")
        for name, item in report['checks'].items():
            print(f"  {name}: {item['status']} - {item['detail']}")
        return 0 if healthy else 1

    if args.watch:
        watch_mode(args.watch, args.keep, args.db, args.backup_dir)
        return 0

    # 一次性备份（按运行时后端 provider 分派）
    try:
        info = _provider_info()
    except Exception as e:
        print(f'[X] 后端解析失败: {e}')
        return 1
    from meta.core import db_ops
    print(f'开始备份: {db_ops.backup_source_label(db_path=args.db)}')
    result = backup_db(args.db, args.backup_dir, args.keep)

    if not result.get('success'):
        print(f'[X] 备份失败: {result.get("error")}')
        return 1

    print(f'[OK] 备份成功:')
    print(f'  文件名: {result["filename"]}')
    print(f'  大小:   {result["size"]} ({result["size_bytes"]:,} bytes)')
    print(f'  耗时:   {result["duration_ms"]}ms')
    print(f'  完整性: {result["integrity"]}')
    if result.get('format'):
        print(f'  格式:   {result.get("format")} ({", ".join(result.get("format_flags", []))})')
        print(f'  SHA256: {result.get("checksum_sha256")}')

    # 清理旧备份
    if not args.no_cleanup:
        deleted = cleanup_old_backups(args.backup_dir, args.keep)
        if deleted:
            print(f'  [SYMBOL]️ 清理 {deleted} 个旧备份 (保留最新 {args.keep} 个)')

    # 列出所有备份
    backups = list_backups(args.backup_dir)
    print(f'\n当前备份数: {len(backups)}')
    for b in backups[-3:]:
        print(f'  {b["filename"]:50s} {b["size"]:>10s}  {b["mtime"]}')

    return 0


if __name__ == '__main__':
    sys.exit(main())
