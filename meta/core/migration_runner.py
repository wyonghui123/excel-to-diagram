# -*- coding: utf-8 -*-
"""
数据库迁移运行器 (P0 增强)

提供数据库迁移脚本的执行和管理功能：
- 执行 SQL / Python 迁移脚本
- 记录迁移历史 + SHA256 checksum 验证
- 支持可重复执行（幂等性）
- 审计日志 (logs/migrations.log)
- 多实例并发协调 (migration_lock 表 + heartbeat 僵尸锁检测)
- 执行超时保护 (300s, Unix SIGALRM)
- 自动备份 DB (保留最近 5 个)
- P1: prerequisites + verify() + rollback() + schema_migrations 6 字段增强

增强历史:
  v1.0: 基础框架 (仅 .sql, 无 checksum/lock/backup/audit)
  v1.1 (P0): 支持 .py + checksum + migration_lock + 超时 + 备份 + 审计日志
  v1.2 (P1): schema_migrations 6 字段增强 + prerequisites + verify + rollback + migration status API
"""

import os
import re
import sys
import time
import socket
import shutil
import hashlib
import logging
import importlib
import importlib.util
import inspect
import threading
from pathlib import Path
from typing import List, Optional
from datetime import datetime
from meta.core.db_path import get_meta_db_path
from meta.core.backend_contracts import (
    BACKEND_PG,
    BACKEND_SQLITE,
    get_profile,
    list_backends,
    list_profiles,
    resolve_backend_for_dialect,
    resolve_provider,
)
from meta.core.migration_policy import (
    PG_LEGACY_MAX_VERSION,
    PG_NEW_MIGRATION_MIN_VERSION,
    is_pg_skipped_legacy,
    migration_version,
)

logger = logging.getLogger(__name__)

# 单个 migration 最大执行时间 (秒)
MIGRATION_TIMEOUT_SECONDS = 300

# migration_lock 僵尸锁检测阈值 (秒)
MIGRATION_LOCK_ZOMBIE_THRESHOLD = 60

# heartbeat 更新间隔 (秒)
MIGRATION_LOCK_HEARTBEAT_INTERVAL = 10

# 备份保留数量
BACKUP_RETENTION = 5

# 显式跳过名单：历史遗留脚本 / 已回滚迁移。每行一个文件名，`#` 后为理由。
SUPERSEDED_FILE_NAME = 'superseded.txt'


def _load_superseded(migrations_dir: str) -> set:
    """读取 `meta/migrations/superseded.txt`；文件缺失或不可读返回空集合。

    名单用于终结"每次 runner 都重跑并刷同样的错"：这些脚本或缺少
    `migrate()`、或前置迁移已不在仓库、或已人工回滚且无残留。
    """
    path = os.path.join(migrations_dir, SUPERSEDED_FILE_NAME)
    names = set()
    try:
        with open(path, 'r', encoding='utf-8') as f:
            for line in f:
                line = line.split('#', 1)[0].strip()
                if line:
                    names.add(line)
    except OSError:
        return names
    return names


# ----------------------------------------------------------------------
# 后端 profile / migration provider 单点解析（WP6.1）
# - 迁移表 DDL / P1 列 / 锁表 / 基线路径 / 版本边界 / 兼容规则均来自 provider；
# - 本模块仅保留兼容别名，不再硬编码后端常量。
# ----------------------------------------------------------------------
_PG_PROFILE = get_profile(BACKEND_PG)
_PG_ENV = _PG_PROFILE.env_constants
_PG_BACKEND = _PG_PROFILE.name
_SQLITE_PROFILE = get_profile(BACKEND_SQLITE)
_SQLITE_ENV = _SQLITE_PROFILE.env_constants
_SQLITE_BACKEND = _SQLITE_PROFILE.name
_PG_MIGRATION_PROVIDER = resolve_provider(_PG_BACKEND, "migration")
_SQLITE_MIGRATION_PROVIDER = resolve_provider(_SQLITE_BACKEND, "migration")
_PG_MIGRATION_LOCK = _PG_MIGRATION_PROVIDER.lock_config()

MIGRATIONS_TABLE = _SQLITE_MIGRATION_PROVIDER.migrations_table()

# [P1] schema_migrations 表 6 字段增强 - 给历史 DB 补齐时用的 ALTER TABLE ADD COLUMN.
# 如果表已存在但缺字段, ensure_migrations_table() 启动时会逐个 ALTER ADD.
# 注意: SQLite 的 ALTER TABLE ADD COLUMN 在 ROLLBACK 后列仍会保留 (SQLite 限制).
P1_COLUMNS = _SQLITE_MIGRATION_PROVIDER.p1_columns()

MIGRATION_LOCK_TABLE = _SQLITE_MIGRATION_PROVIDER.lock_table()

# ----------------------------------------------------------------------
# [PG Phase 1 2026-12-16] PostgreSQL 基线模式
# - 历史迁移（版本号 <= PG_LEGACY_MAX_VERSION）全部标记为 SQLite-only：不重放；
# - PG 基线由 provider 声明的 schema（+ 可选 RLS）一次装入；
# - 之后的新迁移必须版本号 > PG_LEGACY_MAX_VERSION，且通过 PG 兼容检查：
#   .py 必须提供 migrate_pg(data_source)；.sql 不得含 SQLite 专有语法。
# ----------------------------------------------------------------------
PG_BASELINE_MIGRATION_NAME = _PG_MIGRATION_PROVIDER.baseline_migration_name()
PG_BASELINE_SCHEMA_PATH = _PG_MIGRATION_PROVIDER.baseline_schema_relpath()
PG_BASELINE_RLS_PATH = _PG_MIGRATION_PROVIDER.baseline_rls_relpath()
_PG_RLS_ARTIFACT_NAME = Path(PG_BASELINE_RLS_PATH).name

# [P1-2] PG 迁移并发安全：
# - 互斥用事务级 pg_advisory_xact_lock（兼容 PgBouncer transaction pooling，
#   禁止会话级 pg_advisory_lock），锁由独立连接事务持有，迁移结束随事务释放；
# - 迁移会话超时统一用 SET LOCAL（lock_timeout / statement_timeout），事务结束自动失效。
PG_MIGRATION_ADVISORY_LOCK_KEY = _PG_MIGRATION_LOCK.advisory_lock_key
PG_MIGRATION_LOCK_TIMEOUT_MS_DEFAULT = _PG_MIGRATION_LOCK.lock_timeout_ms_default
PG_MIGRATION_DDL_LOCK_TIMEOUT_MS_DEFAULT = _PG_MIGRATION_LOCK.ddl_lock_timeout_ms_default
PG_MIGRATION_STATEMENT_TIMEOUT_MS_DEFAULT = (
    _PG_MIGRATION_LOCK.statement_timeout_ms_default
)
ENV_PG_MIGRATION_LOCK_TIMEOUT_MS = _PG_MIGRATION_LOCK.lock_timeout_env
ENV_PG_MIGRATION_DDL_LOCK_TIMEOUT_MS = _PG_MIGRATION_LOCK.ddl_lock_timeout_env
ENV_PG_MIGRATION_STATEMENT_TIMEOUT_MS = _PG_MIGRATION_LOCK.statement_timeout_env


def _env_ms(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        value = int(str(raw).strip())
    except ValueError:
        logger.warning("Invalid %s=%r; using default %s", name, raw, default)
        return default
    return value if value >= 0 else default

PG_MIGRATIONS_TABLE = _PG_MIGRATION_PROVIDER.migrations_table()

# 新迁移 PG 兼容检查模式清单见 meta.core.dialect_strategies.pg (PGDialectStrategy.forbidden_patterns)
# migration_version / PG_LEGACY_MAX_VERSION 唯一 owner = meta.core.migration_policy


def is_legacy_sqlite_only(migration_name: str) -> bool:
    """版本号 <= PG_LEGACY_MAX_VERSION 的迁移均为 SQLite-only（PG 不重放）。"""
    version = migration_version(migration_name)
    return version is not None and version <= PG_LEGACY_MAX_VERSION


def _pg_relevant_py_source(content: str) -> Optional[str]:
    """提取 .py 迁移中 PG 路径实际涉及的源码（migrate_pg 及其传递引用的函数/常量）。

    SQLite 专有写法（PRAGMA legacy_alter_table / sqlite_master 查询等）通常只存在于
    `migrate()` 分支；整文件扫描会误伤已有 migrate_pg 的迁移。返回 None 表示无法
    解析或缺少 migrate_pg，调用方回退整文件扫描。
    """
    import ast

    try:
        tree = ast.parse(content)
    except SyntaxError:
        return None
    funcs = {}
    consts = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            funcs[node.name] = node
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    consts[target.id] = node
        elif isinstance(node, ast.AnnAssign):
            if isinstance(node.target, ast.Name) and node.value is not None:
                consts[node.target.id] = node
    if "migrate_pg" not in funcs:
        return None

    def referenced_names(node):
        names = set()
        for sub in ast.walk(node):
            if isinstance(sub, ast.Name):
                names.add(sub.id)
            elif isinstance(sub, ast.Attribute):
                names.add(sub.attr)
        return names

    def _scan_segment(node):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for idx, stmt in enumerate(node.body):
                if isinstance(stmt, ast.If) and "is_pg_shim" in ast.dump(stmt.test):
                    # is_pg_shim 守卫 return 之后的代码仅 SQLite 路径执行，
                    # 不参与 PG 兼容扫描。
                    return "\n".join(
                        ast.get_source_segment(content, s) or ""
                        for s in node.body[:idx]
                    )
        return ast.get_source_segment(content, node) or ""

    seen = set()
    chunks = []
    stack = ["migrate_pg"]
    while stack:
        name = stack.pop()
        if name in seen:
            continue
        node = funcs.get(name) or consts.get(name)
        if node is None:
            continue
        seen.add(name)
        segment = _scan_segment(node)
        if segment:
            chunks.append(segment)
        for ref in referenced_names(node):
            if ref in seen:
                continue
            if ref in funcs or ref in consts:
                stack.append(ref)
    return "\n".join(chunks)


def check_pg_migration_compatibility(file_path: str) -> List[str]:
    """检查迁移文件是否含 SQLite 专有写法，返回命中项标签列表。"""
    if not os.path.exists(file_path):
        return []
    with open(file_path, "r", encoding="utf-8", errors="replace") as f:
        content = f.read()
    hits = []
    patterns = _PG_MIGRATION_PROVIDER.compat_patterns()
    if file_path.endswith(".sql"):
        for pattern, label in patterns:
            if pattern.search(content):
                hits.append(label)
    else:
        pg_source = _pg_relevant_py_source(content)
        scan_text = content if pg_source is None else pg_source
        for pattern, label in patterns:
            if pattern.search(scan_text):
                hits.append(label)
        if not re.search(r"^def\s+migrate_pg\s*\(", content, re.M):
            hits.append("missing migrate_pg(data_source)")
    return hits


def _pg_migration_gate_hits(file_path: str) -> List[str]:
    """PG 执行期准入检查：与 migration_policy 口径一致。

    存量 586–616 的 .py 迁移已有 migrate_pg 即视为已接 PG，不再做全量 SQL 模式
    扫描（避免历史 Python `strftime()` / 仅在 SQLite 分支出现的 PRAGMA 误报阻断）；
    v617+ 新迁移仍严格走完整兼容检查。
    """
    name = os.path.basename(file_path)
    version = migration_version(name)
    if name.endswith('.py') and version is not None \
            and version < PG_NEW_MIGRATION_MIN_VERSION:
        with open(file_path, "r", encoding="utf-8", errors="replace") as f:
            content = f.read()
        if not re.search(r"^def\s+migrate_pg\s*\(", content, re.M):
            return ["missing migrate_pg(data_source)"]
        return []
    return check_pg_migration_compatibility(file_path)


def _project_root() -> Path:
    return Path(__file__).resolve().parents[2]


class MigrationRunner:
    """数据库迁移运行器"""

    def __init__(self, data_source, migrations_dir: str = None):
        """
        初始化迁移运行器

        Args:
            data_source: 数据源实例
            migrations_dir: 迁移脚本目录路径
        """
        self.data_source = data_source
        self.migrations_dir = migrations_dir or self._get_default_migrations_dir()
        self._heartbeat_timer = None
        self._lock_instance_id = None
        self._pg_migration_lock_held = False
        self.superseded_migrations = _load_superseded(self.migrations_dir)

    def _get_default_migrations_dir(self) -> str:
        """获取默认迁移目录路径"""
        current_dir = Path(__file__).parent.parent
        migrations_dir = current_dir / "migrations"
        if migrations_dir.exists():
            return str(migrations_dir)
        return str(current_dir / "core" / "migrations")

    # ------------------------------------------------------------------
    # 表初始化
    # ------------------------------------------------------------------

    def _backend_name(self) -> str:
        """按数据源 dialect 解析后端名；未知/替身空 dialect 默认 SQLite。"""
        dialect = getattr(self.data_source, "dialect", "")
        return resolve_backend_for_dialect(dialect) or _SQLITE_BACKEND

    @property
    def is_postgres(self) -> bool:
        """当前数据源是否为 PostgreSQL。"""
        return self._backend_name() == _PG_BACKEND

    def _migration_provider(self):
        """当前后端对应的迁移策略 provider（单一事实源）。"""
        if self.is_postgres:
            return _PG_MIGRATION_PROVIDER
        return _SQLITE_MIGRATION_PROVIDER

    def ensure_migrations_table(self):
        """确保迁移记录表 + migration_lock 表存在"""
        provider = self._migration_provider()
        migrations_table = provider.migrations_table()
        lock_table = provider.lock_table()
        if self.is_postgres:
            self.data_source.execute(migrations_table)
            if not self.data_source.in_transaction:
                self.data_source.commit()
            self.data_source.execute(lock_table)
            if not self.data_source.in_transaction:
                self.data_source.commit()
            logger.info("Migration tracking table + lock table ensured (PostgreSQL)")
            return
        self.data_source.execute(migrations_table)
        if not self.data_source.in_transaction:
            self.data_source.commit()
        self.data_source.execute(lock_table)
        if not self.data_source.in_transaction:
            self.data_source.commit()
        # [P1] schema_migrations 6 字段增强 - 给历史 DB 补齐
        self._ensure_p1_columns()
        logger.info("Migration tracking table + lock table ensured")

    def _ensure_p1_columns(self):
        """[P1] 给历史 schema_migrations 表 ALTER ADD 6 个新字段 (幂等).

        跳过已存在的字段 (检查 sqlite_master 列名).
        """
        try:
            # 读现有列名 (cursor.description 在某些 adapter 上不可用, 用 pragma table_info)
            rows = self.data_source.execute("PRAGMA table_info(schema_migrations)").fetchall()
            existing = {r[1] for r in rows} if rows else set()
            for col_name, col_def in _SQLITE_MIGRATION_PROVIDER.p1_columns():
                if col_name in existing:
                    continue
                sql = f"ALTER TABLE schema_migrations ADD COLUMN {col_name} {col_def}"
                try:
                    self.data_source.execute(sql)
                    if not self.data_source.in_transaction:
                        self.data_source.commit()
                    logger.info("[P1] Added column schema_migrations.%s", col_name)
                except Exception as e:
                    # ALTER ADD COLUMN 在 ROLLBACK 后列仍保留 (SQLite 限制),
                    # 但 column 已存在时报 'duplicate column name', 此时 OK
                    err_msg = str(e).lower()
                    if 'duplicate' in err_msg or 'already exists' in err_msg:
                        logger.debug("[P1] Column %s already exists (concurrent add?)", col_name)
                    else:
                        logger.warning("[P1] Failed to add column %s: %s", col_name, e)
        except Exception as e:
            logger.warning("[P1] _ensure_p1_columns failed (table may be new): %s", e)

    # ------------------------------------------------------------------
    # 查询 / 记录
    # ------------------------------------------------------------------

    def get_executed_migrations(self) -> List[str]:
        """获取已执行的迁移列表"""
        sql = "SELECT migration_name FROM schema_migrations ORDER BY id"
        cursor = self.data_source.execute(sql)
        rows = cursor.fetchall()
        return [row[0] for row in rows] if rows else []

    def is_migration_executed(self, migration_name: str, status: str = "SUCCESS") -> bool:
        """检查迁移是否已执行

        [P0-1 2026-09-14 prod 彩排修复] 默认校验 status='SUCCESS'。
        原实现只查记录存在性 → FAILED 记录被误判为已执行而永久跳过，
        且文件修改后触发 checksum mismatch 拒绝重跑 → 迁移卡死。
        对无 status 列的旧库（P0 阶段 4 字段结构）自动退回存在性检查。
        """
        sql = "SELECT 1 FROM schema_migrations WHERE migration_name = ?"
        params = [migration_name]
        if status:
            if self._schema_migrations_has_status_col():
                sql += " AND status = ?"
                params.append(status)
        cursor = self.data_source.execute(sql, params)
        return cursor.fetchone() is not None

    def _schema_migrations_has_status_col(self) -> bool:
        """探测 schema_migrations 是否已有 status 列 (结果缓存)"""
        if getattr(self, '_sm_status_col_cache', None) is None:
            try:
                if self.is_postgres:
                    cursor = self.data_source.execute(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema = current_schema() AND table_name = %s",
                        ("schema_migrations",),
                    )
                    cols = {r[0] for r in cursor.fetchall()}
                else:
                    cols = {r[1] for r in self.data_source.execute(
                        "PRAGMA table_info(schema_migrations)").fetchall()}
                self._sm_status_col_cache = 'status' in cols
            except Exception:
                self._sm_status_col_cache = False
        return self._sm_status_col_cache

    def is_migration_failed(self, migration_name: str) -> bool:
        """[P0-1] 检查迁移是否处于 FAILED 状态 (供运维工具/部署前检查使用)"""
        if not self._schema_migrations_has_status_col():
            return False
        cursor = self.data_source.execute(
            "SELECT 1 FROM schema_migrations WHERE migration_name = ? AND status = 'FAILED'",
            (migration_name,))
        return cursor.fetchone() is not None

    def _get_recorded_checksum(self, migration_name: str) -> Optional[str]:
        """获取已记录的 checksum"""
        sql = "SELECT checksum FROM schema_migrations WHERE migration_name = ?"
        cursor = self.data_source.execute(sql, (migration_name,))
        row = cursor.fetchone()
        return row[0] if row else None

    def record_migration(self, migration_name: str, checksum: str = None,
                         executed_by: Optional[str] = None,
                         execution_time_ms: Optional[int] = None,
                         backup_path: Optional[str] = None,
                         status: str = "SUCCESS",
                         error_message: Optional[str] = None,
                         environment: Optional[str] = None):
        """记录迁移执行 (P1: 支持 6 个新字段)

        Args:
            migration_name: 迁移名
            checksum: SHA256 文件 checksum
            executed_by: 执行人/工具 ('deploy.sh' / 'server.py' / 'manual')
            execution_time_ms: 执行耗时毫秒
            backup_path: 备份 DB 文件路径
            status: SUCCESS / FAILED / ROLLED_BACK
            error_message: 失败原因
            environment: staging / prod / dev
        """
        sql = (
            "INSERT INTO schema_migrations "
            "(migration_name, checksum, executed_by, execution_time_ms, "
            " backup_path, status, error_message, environment) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
        )
        self.data_source.execute(
            sql,
            (migration_name, checksum, executed_by, execution_time_ms,
             backup_path, status, error_message, environment),
        )
        if not self.data_source.in_transaction:
            self.data_source.commit()
        logger.info("Migration recorded: %s (status=%s)", migration_name, status)

    # ------------------------------------------------------------------
    # Checksum (SHA256)
    # ------------------------------------------------------------------

    def _compute_checksum(self, migration_name: str) -> Optional[str]:
        """计算 migration 文件的 SHA256 checksum

        与 tools/backfill_schema_migrations.py 的 compute_checksum 算法保持一致.
        """
        file_path = os.path.join(self.migrations_dir, migration_name)
        if not os.path.exists(file_path):
            return None
        h = hashlib.sha256()
        with open(file_path, 'rb') as f:
            for chunk in iter(lambda: f.read(8192), b''):
                h.update(chunk)
        return h.hexdigest()  # 64 字符十六进制

    # ------------------------------------------------------------------
    # DB 路径 / 备份
    # ------------------------------------------------------------------

    def _get_db_path(self) -> Path:
        """从 data_source 获取 DB 文件路径"""
        # SQLDataSource.connect() 设置 self._db_path
        db_path = getattr(self.data_source, '_db_path', None)
        if db_path:
            return Path(db_path)
        # fallback: 统一 db_path 解析 (env 优先)
        return Path(get_meta_db_path())

    def _backup_db(self) -> bool:
        """备份 DB 到 .bak.YYYYMMDD_HHMMSS, 保留最近 BACKUP_RETENTION 个"""
        db_path = self._get_db_path()
        if not db_path.exists():
            return True  # 新 DB, 无需备份

        # 检查磁盘空间 (至少留 DB 大小 2x)
        db_size = db_path.stat().st_size
        try:
            statvfs = os.statvfs(str(db_path.parent))
            free_space = statvfs.f_bavail * statvfs.f_bsize
            if free_space < db_size * 2:
                logger.error(
                    "Insufficient disk space: free=%dMB, db=%dMB",
                    free_space // 1024 // 1024, db_size // 1024 // 1024
                )
                return False
        except (OSError, AttributeError):
            # Windows: os.statvfs 不可用, 跳过磁盘检查
            logger.debug("statvfs unavailable (Windows?), skipping disk space check")

        bak_path = str(db_path) + f".bak.{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        shutil.copy2(str(db_path), bak_path)
        logger.info("DB backed up to %s", bak_path)

        # 清理旧备份: 只保留最近 BACKUP_RETENTION 个
        # [FIX 2026-07-15] Python 3.14 起 Path.glob() 不再支持绝对路径模式,
        # 改用文件名前缀 + 相对模式, 然后用前缀过滤掉无关文件
        bak_filename_prefix = Path(str(db_path)).name + ".bak."
        old_baks = [
            p for p in Path(db_path.parent).glob(bak_filename_prefix + "*")
            if p.name.startswith(bak_filename_prefix)
        ]
        old_baks.sort(key=lambda p: p.name)
        if len(old_baks) > BACKUP_RETENTION:
            for old_bak in old_baks[:-BACKUP_RETENTION]:
                old_bak.unlink()
                logger.info("Cleaned old backup: %s", old_bak)

        return True

    # ------------------------------------------------------------------
    # 审计日志
    # ------------------------------------------------------------------

    def _get_audit_log_path(self) -> Path:
        """获取审计日志文件路径 (logs/migrations.log)"""
        db_path = self._get_db_path()
        # db 在 meta/architecture.db, logs 在 项目根/logs/
        logs_dir = db_path.parent.parent / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        return logs_dir / "migrations.log"

    def _log_audit(self, migration_name: str, status: str,
                   checksum: Optional[str] = None, error: Optional[str] = None,
                   elapsed_ms: Optional[int] = None):
        """写审计日志到 logs/migrations.log

        Args:
            migration_name: migration 文件名
            status: SUCCESS / FAILED / SKIPPED
            checksum: SHA256 (成功时)
            error: 错误信息 (失败时)
            elapsed_ms: 执行耗时 (毫秒)
        """
        log_path = self._get_audit_log_path()
        instance_id = f"{socket.gethostname()}-{os.getpid()}"
        env = os.environ.get("MIGRATION_ENV", "unknown")
        timestamp = datetime.now().isoformat()
        cs_short = checksum[:16] + "..." if checksum else "NULL"
        line = (
            f"[{timestamp}] [{env}] [{instance_id}] "
            f"{migration_name} | {status} | checksum={cs_short} | "
            f"elapsed={elapsed_ms}ms"
        )
        if error:
            line += f" | error={error}"
        line += "\n"
        try:
            with open(log_path, "a", encoding="utf-8") as f:
                f.write(line)
        except Exception as e:
            logger.warning("Failed to write audit log: %s", e)

    # ------------------------------------------------------------------
    # Migration Lock (advisory lock + heartbeat)
    # ------------------------------------------------------------------

    def acquire_migration_lock(self, timeout_seconds: int = 60) -> bool:
        """获取 migration 锁. 超时返回 False.

        策略:
        1. INSERT (not REPLACE), 抢锁 - PRIMARY KEY 唯一约束保证互斥
        2. 抢到后启动 heartbeat, 跑完释放
        3. 抢不到: 轮询 heartbeat_at, 如果 > 60s 没更新 → 视为僵尸锁, 强制接管
        """
        self._lock_instance_id = f"{socket.gethostname()}-{os.getpid()}"
        deadline = time.time() + timeout_seconds

        while time.time() < deadline:
            try:
                self.data_source.execute(
                    "INSERT INTO migration_lock (id, locked_by, locked_at, heartbeat_at) "
                    "VALUES (1, ?, ?, ?)",
                    (self._lock_instance_id,
                     datetime.now().isoformat(),
                     datetime.now().isoformat())
                )
                if not self.data_source.in_transaction:
                    self.data_source.commit()
                logger.info("[MigrationLock] Acquired by %s", self._lock_instance_id)
                self._start_heartbeat()
                return True
            except Exception:
                # INSERT 失败 = 锁已被持有, 检查是否僵尸
                try:
                    if not self.data_source.in_transaction:
                        self.data_source.commit()
                except Exception:
                    pass
                row = None
                try:
                    cursor = self.data_source.execute(
                        "SELECT locked_by, heartbeat_at FROM migration_lock WHERE id = 1"
                    )
                    row = cursor.fetchone()
                except Exception:
                    pass

                if row:
                    locked_by, heartbeat_str = row
                    is_zombie = False
                    try:
                        heartbeat = datetime.fromisoformat(heartbeat_str)
                        if (datetime.now() - heartbeat).total_seconds() > MIGRATION_LOCK_ZOMBIE_THRESHOLD:
                            is_zombie = True
                    except (ValueError, TypeError):
                        is_zombie = True  # 无效 heartbeat, 视为僵尸

                    if is_zombie:
                        logger.warning(
                            "[MigrationLock] Zombie lock by %s (heartbeat=%s), "
                            "force taking over",
                            locked_by, heartbeat_str
                        )
                        try:
                            self.data_source.execute(
                                "DELETE FROM migration_lock WHERE id = 1"
                            )
                            if not self.data_source.in_transaction:
                                self.data_source.commit()
                        except Exception:
                            pass
                        continue  # 重试 INSERT

                time.sleep(2)  # 等 2s 再试

        logger.warning("[MigrationLock] Failed to acquire lock within %ds", timeout_seconds)
        return False

    def _start_heartbeat(self):
        """启动 heartbeat 定时器, 每 10s 更新 heartbeat_at"""
        self._heartbeat_timer = threading.Timer(
            MIGRATION_LOCK_HEARTBEAT_INTERVAL, self._heartbeat_loop
        )
        self._heartbeat_timer.daemon = True
        self._heartbeat_timer.start()

    def _heartbeat_loop(self):
        """heartbeat 循环 (daemon 线程)"""
        if self._lock_instance_id is None:
            return
        try:
            self.data_source.execute(
                "UPDATE migration_lock SET heartbeat_at = ? WHERE locked_by = ?",
                (datetime.now().isoformat(), self._lock_instance_id)
            )
            if not self.data_source.in_transaction:
                self.data_source.commit()
        except Exception as e:
            logger.warning("[MigrationLock] Heartbeat failed: %s", e)
        # 继续下一轮
        self._heartbeat_timer = threading.Timer(
            MIGRATION_LOCK_HEARTBEAT_INTERVAL, self._heartbeat_loop
        )
        self._heartbeat_timer.daemon = True
        self._heartbeat_timer.start()

    def _stop_heartbeat(self):
        """停止 heartbeat 定时器"""
        if self._heartbeat_timer:
            self._heartbeat_timer.cancel()
            self._heartbeat_timer = None

    def release_migration_lock(self):
        """释放锁"""
        self._stop_heartbeat()
        try:
            self.data_source.execute("DELETE FROM migration_lock WHERE id = 1")
            if not self.data_source.in_transaction:
                self.data_source.commit()
            logger.info("[MigrationLock] Released by %s", self._lock_instance_id)
        except Exception as e:
            logger.warning("[MigrationLock] Release failed: %s", e)
        self._lock_instance_id = None

    # ------------------------------------------------------------------
    # 执行超时
    # ------------------------------------------------------------------

    def _execute_with_timeout(self, func, timeout: int = MIGRATION_TIMEOUT_SECONDS):
        """带超时执行 (Unix: SIGALRM; Windows: 仅记录, 不强制)"""
        if os.name == 'posix':
            import signal

            def handler(signum, frame):
                raise TimeoutError(f"Migration exceeded {timeout}s")
            old_handler = signal.signal(signal.SIGALRM, handler)
            signal.alarm(timeout)
            try:
                return func()
            finally:
                signal.alarm(0)
                signal.signal(signal.SIGALRM, old_handler)
        else:
            # Windows: 不强制超时, 只记录
            start = time.time()
            result = func()
            elapsed = time.time() - start
            if elapsed > timeout:
                logger.warning(
                    "Migration took %.1fs (exceeds %ds soft limit)",
                    elapsed, timeout
                )
            return result

    # ------------------------------------------------------------------
    # SQL 执行
    # ------------------------------------------------------------------

    # 幂等迁移容忍的错误模式 (大小写不敏感子串匹配)
    # 迁移文件多次跑或被部分应用后, 这些错误表示 schema 已经是目标状态
    _IDEMPOTENT_ERRORS = (
        "duplicate column",       # ALTER TABLE ADD COLUMN
        "duplicate column name",  # SQLite 同上
        "already exists",         # CREATE TABLE/INDEX
        "duplicate index name",   # CREATE INDEX
        "index already exists",   # 同上
        "table already exists",   # CREATE TABLE
        "no such column",         # DROP COLUMN 已不存在
        "no such index",          # DROP INDEX 已不存在
    )

    def _is_idempotent_error(self, err_msg: str) -> bool:
        """判断错误是否属于幂等迁移可容忍的"""
        low = err_msg.lower()
        return any(pat in low for pat in self._IDEMPOTENT_ERRORS)

    def execute_sql_file(self, sql_file_path: str) -> bool:
        """
        执行 SQL 文件

        幂等策略: 对于 ALTER TABLE ADD COLUMN / CREATE INDEX 重复错误自动跳过.
        迁移文件应该写成可重复跑的 (IF NOT EXISTS / 重复 ALTER 也兼容),
        这样在 staging/prod 已经手工应用过部分 schema 时也能通过.

        策略:
          1. 优先用 sqlite3.Connection.executescript() 一次性跑全部 (它能处理 trigger 块 BEGIN/END)
          2. 捕获 sqlite3 错, 如果是 idempotent 错误, 重新走分语句模式跳过该语句
          3. 仍然错就 fail

        Args:
            sql_file_path: SQL 文件路径

        Returns:
            是否执行成功
        """
        try:
            with open(sql_file_path, 'r', encoding='utf-8') as f:
                sql_content = f.read()

            # 尝试 1: 用 executescript 一次性执行 (能处理 trigger BEGIN/END 块)
            try:
                # 获取底层 sqlite3 连接 (绕开 DataSource 包装)
                conn = self._get_raw_sqlite_connection()
                conn.executescript(sql_content)
                conn.commit()
                logger.info("SQL file executed successfully (executescript): %s", sql_file_path)
                return True
            except Exception as script_err:
                err_str = str(script_err)
                if not self._is_idempotent_error(err_str):
                    # 非幂等错误, 整文件失败
                    logger.error("Failed to execute SQL file %s: %s", sql_file_path, err_str[:300])
                    return False
                # idempotent 错: 走分语句模式, 跳过重复列
                logger.info(
                    "executescript hit idempotent error (%s), falling back to per-statement mode",
                    err_str[:200],
                )

            # 尝试 2: 分语句模式 (用于 idempotent 错误容错)
            statements = self._parse_sql_statements(sql_content)

            for statement in statements:
                statement = statement.strip()
                if statement and not statement.startswith('--'):
                    try:
                        self.data_source.execute(statement)
                    except Exception as stmt_err:
                        if self._is_idempotent_error(str(stmt_err)):
                            logger.info(
                                "SQL statement skipped (idempotent): %s... err=%s",
                                statement[:60].replace('\n', ' '),
                                str(stmt_err)[:100],
                            )
                            continue
                        raise

            if not self.data_source.in_transaction:
                self.data_source.commit()

            logger.info("SQL file executed successfully (per-statement): %s", sql_file_path)
            return True

        except Exception as e:
            logger.error("Failed to execute SQL file %s: %s", sql_file_path, str(e))
            return False

    def _get_raw_sqlite_connection(self) -> "sqlite3.Connection":
        """获取底层 sqlite3 连接 (用于 executescript 处理 trigger BEGIN/END 块)

        走 DataSource.get_connection() 会返回带事务管理的连接;
        直接读 self.data_source.connection 拿到 sqlite3.Connection
        """
        # 尝试常见属性名
        for attr in ('_conn', 'connection', 'conn', '_connection'):
            obj = getattr(self.data_source, attr, None)
            if obj is not None and hasattr(obj, 'executescript'):
                return obj
        # fallback: 从 datasource 拿 db_path 自己连接
        # 这种情况在生产环境是异常路径, 用临时连接
        import sqlite3
        db_path = getattr(self.data_source, 'database', None) or getattr(self.data_source, 'db_path', None)
        if db_path and os.path.exists(db_path):
            return sqlite3.connect(db_path)
        raise RuntimeError("Cannot get raw sqlite3 connection from DataSource")

    def _parse_sql_statements(self, sql_content: str) -> List[str]:
        """将 SQL 文件内容分割为独立的语句"""
        statements = []
        current_statement = []

        for line in sql_content.split('\n'):
            line = line.strip()

            if line.startswith('--'):
                continue

            current_statement.append(line)

            if line.endswith(';'):
                stmt = '\n'.join(current_statement)
                if stmt.strip():
                    statements.append(stmt)
                current_statement = []

        if current_statement:
            stmt = '\n'.join(current_statement)
            if stmt.strip():
                statements.append(stmt)

        return statements

    # ------------------------------------------------------------------
    # Python migration 执行
    # ------------------------------------------------------------------

    def _execute_py_migration(self, migration_name: str) -> Optional[bool]:
        """执行 .py migration, 统一调用 migrate(db_path, skip_backup)

        Returns:
            True = 成功, False = 失败, None = 跳过 (签名不兼容)
        """
        file_path = os.path.join(self.migrations_dir, migration_name)

        # 动态 import
        module_name = migration_name[:-3]  # 去掉 .py
        try:
            spec = importlib.util.spec_from_file_location(module_name, file_path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
        except Exception as e:
            logger.error("Failed to load migration %s: %s", migration_name, e)
            return False

        if not hasattr(module, 'migrate'):
            logger.warning(
                "Migration %s has no migrate() function, skipping", migration_name
            )
            return None

        # 检查签名兼容性
        accepts_skip_backup = True
        try:
            sig = inspect.signature(module.migrate)
            params = list(sig.parameters.keys())
            # 期望: migrate(db_path, skip_backup=False) 或 migrate(db_path)
            if not params or params[0] not in ('db_path', 'conn', 'database'):
                logger.warning(
                    "Migration %s has incompatible migrate() signature %s, skipping",
                    migration_name, sig
                )
                return None
            accepts_skip_backup = 'skip_backup' in params
        except (ValueError, TypeError):
            # 无法检查签名, 尝试调用
            pass

        db_path = self._get_db_path()
        try:
            # runner 已备份, 跳过 migration 内部备份
            if accepts_skip_backup:
                result = module.migrate(db_path, skip_backup=True)
            else:
                result = module.migrate(db_path)
            if result is None:
                # 旧签名 migrate() 无返回值, 视为成功
                return True
            return bool(result)
        except TypeError as e:
            # 签名不兼容 (如 migrate() 无参), 跳过
            logger.warning(
                "Migration %s signature incompatible (%s), skipping",
                migration_name, e
            )
            return None
        except Exception as e:
            logger.error(
                "Migration %s raised: %s", migration_name, e, exc_info=True
            )
            return False

    # ------------------------------------------------------------------
    # 单个 migration 执行 (增强: checksum + backup + audit)
    # ------------------------------------------------------------------

    def run_migration(self, migration_name: str, skip_backup: bool = False) -> bool:
        """
        执行单个迁移

        增强 (P0):
        - checksum 验证 (已执行时对比 checksum)
        - DB 备份 (执行前; 由 run_pending_migrations 整批预备份时可跳过)
        - 支持 .sql 和 .py
        - 审计日志

        Args:
            migration_name: 迁移名称（文件名）
            skip_backup: True 表示调用方已为本批做过一次备份，本迁移不再重复备份

        Returns:
            是否执行成功 (True = 成功执行或已执行, False = 失败)
        """
        # [PG Phase 1] PG 模式：拒绝重放 SQLite-only 历史迁移，新迁移必须通过兼容检查
        if self.is_postgres:
            if is_legacy_sqlite_only(migration_name):
                logger.error(
                    "Migration %s is SQLite-only (version <= %s) and must not be replayed "
                    "on PostgreSQL; PG baseline handles historical schema.",
                    migration_name, PG_LEGACY_MAX_VERSION,
                )
                return False
            file_path = os.path.join(self.migrations_dir, migration_name)
            hits = _pg_migration_gate_hits(file_path)
            if hits:
                logger.error(
                    "Migration %s is not PostgreSQL-compatible: %s",
                    migration_name, ", ".join(hits),
                )
                return False

        # 1. 幂等检查
        if self.is_migration_executed(migration_name):
            # checksum 验证
            recorded_checksum = self._get_recorded_checksum(migration_name)
            current_checksum = self._compute_checksum(migration_name)
            if recorded_checksum and current_checksum and recorded_checksum != current_checksum:
                logger.error(
                    "Migration %s checksum mismatch! recorded=%s, current=%s",
                    migration_name, recorded_checksum[:16], current_checksum[:16]
                )
                self._log_audit(migration_name, "FAILED",
                                error="checksum mismatch: file was modified after execution")
                return False
            logger.debug("Migration already executed: %s (checksum OK)", migration_name)
            return True

        # 1.5 [P0-1 2026-09-14] 清理同名 FAILED 残留行:
        # 走到这里说明该迁移未成功执行过; 若存在 FAILED 旧行, 其 checksum 是
        # 修改前文件的, 重跑成功 INSERT SUCCESS 后会双行共存,
        # _get_recorded_checksum 的 fetchone 可能取到旧行 → 后续误报 mismatch。
        if self._schema_migrations_has_status_col():
            try:
                self.data_source.execute(
                    "DELETE FROM schema_migrations WHERE migration_name = ? AND status = 'FAILED'",
                    (migration_name,))
                if not self.data_source.in_transaction:
                    self.data_source.commit()
            except Exception as e:
                logger.debug("cleanup FAILED row failed for %s: %s", migration_name, e)

        # 2. 文件存在检查
        file_path = os.path.join(self.migrations_dir, migration_name)
        if not os.path.exists(file_path):
            logger.error("Migration file not found: %s", file_path)
            return False

        # 2.5 [P1] prerequisites 检查
        # [B15] 前置依赖缺失从「静默跳过」改为明确失败：缺失依赖的迁移若被
        # 记录为成功/跳过，后续迁移会在错误结构上继续执行并静默分叉。
        try:
            ok, missing = self.check_prerequisites(migration_name)
            if not ok:
                error_msg = f"prerequisites missing: {missing}"
                logger.error(
                    "[B15] Migration %s prerequisites not met: %s. Failing.",
                    migration_name, missing,
                )
                self._record_failed_migration(migration_name, error_msg, elapsed_ms=0)
                self._log_audit(migration_name, "FAILED", error=error_msg)
                return False
        except Exception as e:
            logger.warning("[B15] check_prerequisites error for %s: %s",
                           migration_name, e)
            error_msg = f"prerequisites check error: {e}"
            self._record_failed_migration(migration_name, error_msg, elapsed_ms=0)
            self._log_audit(migration_name, "FAILED", error=error_msg)
            return False

        # 3. 备份 DB (整批预备份时由调用方承担)
        if not skip_backup and not self._backup_db():
            logger.error("Backup failed, abort migration: %s", migration_name)
            self._log_audit(migration_name, "FAILED", error="backup failed")
            return False

        # 4. 执行 (带超时)
        start_time = time.time()
        success = None

        def _do_execute():
            nonlocal success
            if migration_name.endswith('.sql'):
                success = self.execute_sql_file(file_path)
            elif migration_name.endswith('.py'):
                success = self._execute_py_migration(migration_name)
            else:
                logger.warning("Unknown migration type: %s", migration_name)
                success = None

        try:
            self._execute_with_timeout(_do_execute)
        except TimeoutError as e:
            elapsed_ms = int((time.time() - start_time) * 1000)
            logger.error("Migration %s timed out: %s", migration_name, e)
            self._log_audit(migration_name, "FAILED",
                            error=f"timeout: {e}", elapsed_ms=elapsed_ms)
            return False

        elapsed_ms = int((time.time() - start_time) * 1000)

        # 5. 处理结果
        if success is True:
            checksum = self._compute_checksum(migration_name)
            backup_path = self._get_latest_backup_path(migration_name)
            environment = os.environ.get("MIGRATION_ENV", "unknown")
            executed_by = os.environ.get("MIGRATION_EXECUTED_BY", "deploy.sh")

            # [P1] verify() 调用 (推荐, 非强制). 只警告不阻断.
            verify_status = "NOT_IMPLEMENTED"
            try:
                ran, ok, msg = self.verify_migration(migration_name)
                verify_status = "OK" if ok else "FAIL"
                if ran and not ok:
                    logger.warning("[P1] verify() reported problem: %s", msg)
                    verify_status = f"FAIL: {msg}"
            except Exception as e:
                logger.debug("[P1] verify_migration error: %s", e)

            try:
                self.record_migration(
                    migration_name, checksum,
                    executed_by=executed_by,
                    execution_time_ms=elapsed_ms,
                    backup_path=backup_path,
                    status="SUCCESS",
                    environment=environment,
                )
            except Exception as e:
                # [P1] 新字段未生效 (P0 阶段数据库无 P1 列) 时降级到 4 字段
                logger.debug("[P1] record_migration full fields failed (%s), fallback to P0 fields", e)
                self.data_source.execute(
                    "INSERT INTO schema_migrations (migration_name, checksum) VALUES (?, ?)",
                    (migration_name, checksum),
                )
                if not self.data_source.in_transaction:
                    self.data_source.commit()
            self._log_audit(migration_name, "SUCCESS",
                            checksum=checksum, elapsed_ms=elapsed_ms,
                            error=f"verify={verify_status}")
            # [租户模型 P2] 迁移可能新增 tenant_id 列：清空列探针缓存，
            # 否则迁移前缓存的 False 会让本进程后续查询跳过租户过滤。
            from meta.core.tenant_sql_guard import reset_tenant_column_cache

            reset_tenant_column_cache()
            return True
        elif success is None:
            # 跳过 (签名不兼容), 不记录, 不算失败
            self._log_audit(migration_name, "SKIPPED",
                            error="incompatible signature", elapsed_ms=elapsed_ms)
            logger.info("Migration %s skipped (incompatible signature)", migration_name)
            return True  # 不阻断后续 migration
        else:
            # [P1] 失败时记录 FAILED + error_message
            error_msg = "migration execution returned False"
            try:
                environment = os.environ.get("MIGRATION_ENV", "unknown")
                executed_by = os.environ.get("MIGRATION_EXECUTED_BY", "deploy.sh")
                self.record_migration(
                    migration_name, self._compute_checksum(migration_name),
                    executed_by=executed_by,
                    execution_time_ms=elapsed_ms,
                    status="FAILED",
                    error_message=error_msg,
                    environment=environment,
                )
            except Exception:
                # 降级: 只记 name
                logger.debug("[P1] record FAILED with full fields failed, skipping record")
            self._log_audit(migration_name, "FAILED",
                            error=error_msg, elapsed_ms=elapsed_ms)
            return False

    def _get_latest_backup_path(self, migration_name: str) -> Optional[str]:
        """[P1] 返回当前 migration 关联的最新备份路径 (若有)."""
        try:
            db_path = self._get_db_path()
            baks = sorted(
                [p for p in Path(db_path.parent).glob(Path(str(db_path)).name + ".bak.*")],
                key=lambda p: p.name, reverse=True,
            )
            if baks:
                return str(baks[0])
        except Exception as e:
            logger.debug("[P1] _get_latest_backup_path failed: %s", e)
        return None

    # ------------------------------------------------------------------
    # [P1] prerequisites / verify / rollback
    # ------------------------------------------------------------------

    def _load_migration_module(self, migration_name: str):
        """[P1] 动态 import 一个 .py migration 文件, 返回 module 对象.

        Returns:
            module 对象; 失败返回 None
        """
        if not migration_name.endswith('.py'):
            return None
        file_path = Path(self.migrations_dir) / migration_name
        if not file_path.exists():
            return None
        spec = importlib.util.spec_from_file_location(
            f"_migration_{migration_name.replace('.', '_').replace('/', '_')}",
            str(file_path),
        )
        if spec is None or spec.loader is None:
            return None
        try:
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return module
        except Exception as e:
            logger.debug("[P1] Failed to load module %s: %s", migration_name, e)
            return None

    # [P2-5] 迁移可回滚性标注（文本扫描模块级 IRREVERSIBLE / ROLLBACK_NOTE）
    _IRREVERSIBLE_RE = re.compile(r'^\s*IRREVERSIBLE\s*=\s*True\b', re.MULTILINE)
    _ROLLBACK_NOTE_RE = re.compile(r'^\s*ROLLBACK_NOTE\s*=\s*([^\r\n]+)', re.MULTILINE)

    def get_rollback_declaration(self, migration_name: str) -> tuple:
        """[P2-5] 读取迁移声明的可回滚性.

        Returns:
            (irreversible: bool, note: str)；未声明视为可逆 (False)
        """
        if not migration_name.endswith('.py'):
            return False, ''
        path = Path(self.migrations_dir) / migration_name
        if not path.exists():
            return False, ''
        try:
            text = path.read_text(encoding='utf-8')
        except Exception:
            return False, ''
        if not self._IRREVERSIBLE_RE.search(text):
            return False, ''
        match = self._ROLLBACK_NOTE_RE.search(text)
        note = match.group(1).strip().strip('\'"') if match else ''
        return True, note

    def list_irreversible_migrations(self) -> List[tuple]:
        """[P2-5] 列出迁移目录中所有声明 IRREVERSIBLE 的迁移.

        Returns:
            [(migration_name, rollback_note), ...]
        """
        if not os.path.exists(self.migrations_dir):
            return []
        result = []
        for name in sorted(os.listdir(self.migrations_dir)):
            if name.startswith('_') or not (name.endswith('.sql') or name.endswith('.py')):
                continue
            irreversible, note = self.get_rollback_declaration(name)
            if irreversible:
                result.append((name, note))
        return result

    def _record_failed_migration(self, migration_name: str, error_msg: str,
                                 elapsed_ms: int = 0) -> None:
        """记录 FAILED 行（兼容旧库无 P1 列时静默降级）。"""
        try:
            environment = os.environ.get("MIGRATION_ENV", "unknown")
            executed_by = os.environ.get("MIGRATION_EXECUTED_BY", "deploy.sh")
            self.record_migration(
                migration_name, self._compute_checksum(migration_name),
                executed_by=executed_by,
                execution_time_ms=elapsed_ms,
                status="FAILED",
                error_message=error_msg,
                environment=environment,
            )
        except Exception:
            logger.debug("[B15] record FAILED failed for %s", migration_name)

    def _table_exists(self, table_name: str) -> bool:
        try:
            row = self.data_source.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                (table_name,),
            ).fetchone()
            return row is not None
        except Exception:
            return False

    def check_prerequisites(self, migration_name: str) -> tuple:
        """[P1] 检查 migration 的 prerequisites 是否都已执行.

        [B15] 扩展表存在性检查: 迁移模块可声明 ``requires_tables()`` 或
        ``REQUIRES_TABLES``（表名列表），缺失时记 ``table:<name>``，防止
        「依赖的迁移记录为已执行但表实际缺失」时静默跑过。

        Returns:
            (ok: bool, missing: list[str])
        """
        module = self._load_migration_module(migration_name)
        if module is None:
            return True, []
        missing = []
        prereqs = []
        if hasattr(module, 'prerequisites'):
            try:
                prereqs = module.prerequisites() or []
            except Exception as e:
                logger.warning("[P1] prerequisites() raised for %s: %s", migration_name, e)
                missing.append('prerequisites() error: %s' % e)
        for p in prereqs:
            name = str(p)
            if name.endswith('.py'):
                executed = self.is_migration_executed(name)
            else:
                executed = (self.is_migration_executed(name)
                            or self.is_migration_executed(name + '.py'))
            if not executed:
                missing.append(name)

        required_tables = []
        try:
            if hasattr(module, 'requires_tables'):
                required_tables = module.requires_tables() or []
            elif hasattr(module, 'REQUIRES_TABLES'):
                required_tables = module.REQUIRES_TABLES or []
        except Exception as e:
            logger.warning("[B15] requires_tables() raised for %s: %s", migration_name, e)
            missing.append('requires_tables() error: %s' % e)
        for table in required_tables:
            if not self._table_exists(str(table)):
                missing.append('table:%s' % table)
        return (len(missing) == 0), missing

    def verify_migration(self, migration_name: str) -> tuple:
        """[P1] 调用 migration 的 verify() 函数 (推荐, 非强制).

        支持多后端入口（Track C）：
          - SQLite: legacy verify(db_path)；
          - PG: verify_pg(data_source) 优先，其次 verify_conn(conn) 经 PG shim。

        Returns:
            (ran: bool, ok: bool, msg: str)
        """
        module = self._load_migration_module(migration_name)
        if self.is_postgres():
            if module is None:
                return False, True, "verify() not implemented (skip)"
            verify_pg = getattr(module, 'verify_pg', None)
            verify_conn = getattr(module, 'verify_conn', None)
            if not callable(verify_pg) and not callable(verify_conn):
                return False, True, "PG verify not implemented (skip)"
            try:
                if callable(verify_pg):
                    result = verify_pg(self.data_source)
                else:
                    from meta.migrations._pg_migration_shim import run_pg_verify_conn

                    result = run_pg_verify_conn(self.data_source, verify_conn)
                if isinstance(result, dict):
                    ok = bool(result.get('ok'))
                else:
                    ok = bool(result)
                return True, ok, "PG verify() executed"
            except Exception as e:
                return True, False, f"PG verify() exception: {e}"
        if module is None or not hasattr(module, 'verify'):
            return False, True, "verify() not implemented (skip)"
        try:
            db_path = self._get_db_path()
            result = module.verify(db_path)
            # verify() 可能返回 bool 或 {"ok": bool, ...}；dict 非空恒为真，
            # 直接 bool(dict) 会把失败结果误报为 OK（如 v224）。
            if isinstance(result, dict):
                ok = bool(result.get('ok'))
            else:
                ok = bool(result)
            return True, ok, "verify() executed"
        except Exception as e:
            return True, False, f"verify() exception: {e}"

    def rollback_migration(self, migration_name: str,
                           backup_path: Optional[str] = None,
                           force_backup: bool = False) -> bool:
        """[P1] 回滚 migration. 3 策略优先级:
        1. 如果 migration 提供 rollback() 函数 → 调用 (推荐)
        2. 如果 force_backup / backup_path / 表内有 backup_path → 从备份恢复 (危险)
        3. 都没有 → 拒绝, 提示手动处理
        """
        if not self.is_migration_executed(migration_name):
            logger.warning("Migration %s not executed, nothing to rollback", migration_name)
            return True

        # 策略 1: 调用 rollback() 函数
        module = self._load_migration_module(migration_name)
        if module is not None and hasattr(module, 'rollback'):
            logger.info("[Rollback] Strategy 1: Calling %s.rollback()", migration_name)
            try:
                db_path = self._get_db_path()
                ok = module.rollback(db_path)
                if ok:
                    self._mark_rolled_back(migration_name)
                    self._log_audit(migration_name, "ROLLED_BACK",
                                    error=f"strategy=rollback_func backup=None")
                    # [租户模型 P2] 回滚可能删除 tenant_id 列，清空列探针缓存
                    from meta.core.tenant_sql_guard import reset_tenant_column_cache

                    reset_tenant_column_cache()
                    return True
                logger.warning("[Rollback] rollback() returned False, fallback to backup")
            except Exception as e:
                logger.error("[Rollback] rollback() failed: %s, fallback to backup", e)

        # 策略 2: 从备份恢复
        if not backup_path:
            rows = self.data_source.execute(
                "SELECT backup_path FROM schema_migrations WHERE migration_name = ?",
                (migration_name,),
            ).fetchall()
            if rows and rows[0][0]:
                backup_path = rows[0][0]
        if backup_path and os.path.exists(backup_path):
            if not force_backup:
                logger.error(
                    "[Rollback] backup_path=%s but force_backup=False. "
                    "Refusing to restore (use force_backup=True).",
                    backup_path,
                )
                return False
            logger.warning(
                "[Rollback] Strategy 2: Restoring DB from %s. "
                "WARNING: ALL changes after %s will be lost!",
                backup_path, migration_name,
            )
            db_path = self._get_db_path()
            shutil.copy2(backup_path, str(db_path))
            # 从 schema_migrations 删除该 migration 及之后的所有记录
            try:
                self.data_source.execute(
                    "DELETE FROM schema_migrations WHERE id >= "
                    "(SELECT id FROM schema_migrations WHERE migration_name = ?)",
                    (migration_name,),
                )
                if not self.data_source.in_transaction:
                    self.data_source.commit()
            except Exception as e:
                logger.error("[Rollback] Failed to delete schema_migrations rows: %s", e)
            self._log_audit(migration_name, "ROLLED_BACK_VIA_BACKUP",
                            error=f"backup={backup_path}")
            # [租户模型 P2] 备份恢复会让 schema 回退，清空列探针缓存
            try:
                from meta.core.tenant_sql_guard import reset_tenant_column_cache

                reset_tenant_column_cache()
            except Exception:  # noqa: BLE001 - 缓存清理失败不影响回滚结果
                logger.debug("[Rollback] reset_tenant_column_cache failed", exc_info=True)
            return True

        # 策略 3: 拒绝
        logger.error(
            "[Rollback] Cannot rollback %s: no rollback() function and no backup_path. "
            "Manual intervention required.", migration_name,
        )
        return False

    def _mark_rolled_back(self, migration_name: str):
        """[P1] 标记 migration 为 ROLLED_BACK (如果 status 列存在)"""
        try:
            rows = self.data_source.execute(
                "PRAGMA table_info(schema_migrations)"
            ).fetchall()
            cols = {r[1] for r in rows} if rows else set()
            if 'status' not in cols:
                return
            self.data_source.execute(
                "UPDATE schema_migrations SET status = 'ROLLED_BACK' WHERE migration_name = ?",
                (migration_name,),
            )
            if not self.data_source.in_transaction:
                self.data_source.commit()
        except Exception as e:
            logger.debug("[P1] _mark_rolled_back failed: %s", e)

    # ------------------------------------------------------------------
    # 批量执行 (增强: .py + .sql 扫描 + migration_lock)
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # [PG Phase 1] PostgreSQL 基线模式
    # ------------------------------------------------------------------

    def _acquire_pg_migration_lock(self) -> bool:
        """获取 PG 迁移互斥锁（事务级 advisory lock，超时返回 False）。"""
        acquire = getattr(self.data_source, "acquire_advisory_xact_lock", None)
        if not callable(acquire):
            return True
        timeout_ms = _env_ms(ENV_PG_MIGRATION_LOCK_TIMEOUT_MS,
                             PG_MIGRATION_LOCK_TIMEOUT_MS_DEFAULT)
        ok = acquire(PG_MIGRATION_ADVISORY_LOCK_KEY, timeout_ms=timeout_ms)
        self._pg_migration_lock_held = bool(ok)
        return bool(ok)

    def _release_pg_migration_lock(self) -> None:
        if not self._pg_migration_lock_held:
            return
        self._pg_migration_lock_held = False
        release = getattr(self.data_source, "release_advisory_xact_lock", None)
        if callable(release):
            release()

    def _apply_pg_migration_timeouts(self) -> None:
        """在当前 PG 事务内应用 SET LOCAL lock_timeout / statement_timeout。"""
        apply = getattr(self.data_source, "apply_local_timeouts", None)
        if not callable(apply):
            return
        if not getattr(self.data_source, "in_transaction", False):
            return
        apply(
            lock_timeout_ms=_env_ms(ENV_PG_MIGRATION_DDL_LOCK_TIMEOUT_MS,
                                    PG_MIGRATION_DDL_LOCK_TIMEOUT_MS_DEFAULT),
            statement_timeout_ms=_env_ms(ENV_PG_MIGRATION_STATEMENT_TIMEOUT_MS,
                                         PG_MIGRATION_STATEMENT_TIMEOUT_MS_DEFAULT),
        )

    def _apply_pg_tenant_context(self) -> None:
        """在当前 PG 事务内设置租户 GUC 默认租户（基线 tenant_id 列默认值依赖它）。"""
        guc = _PG_MIGRATION_PROVIDER.tenant_guc_name()
        if not guc:
            return
        try:
            self.data_source.execute(
                "SELECT set_config('%s', '1', true)" % guc)
        except Exception:  # noqa: BLE001 - 兼容无此 GUC 的替身连接
            pass

    def apply_pg_baseline(self, schema_path: Optional[str] = None,
                          rls_path: Optional[str] = None) -> bool:
        """在 PostgreSQL 上装载基线 Schema（+ 可选 RLS 策略）。

        幂等：已记录 ``__pg_baseline__`` 则直接返回 True。
        """
        if not self.is_postgres:
            raise RuntimeError("apply_pg_baseline() is only available on PostgreSQL data source")
        self.ensure_migrations_table()
        if self.is_migration_executed(PG_BASELINE_MIGRATION_NAME):
            logger.info("PG baseline already applied")
            return True

        root = _project_root()
        schema_file = _PG_MIGRATION_PROVIDER.baseline_schema_path(
            schema_path, root=root)
        if not schema_file.exists():
            logger.error("PG baseline schema file not found: %s", schema_file)
            return False
        files = list(_PG_MIGRATION_PROVIDER.baseline_sql_files(
            schema_path=schema_path, rls_path=rls_path, root=root))

        try:
            tx_ctx = self.data_source.transaction() if hasattr(self.data_source, "transaction") else None
            if tx_ctx is None:
                _PG_MIGRATION_PROVIDER.apply_baseline(
                    schema_path=schema_path, rls_path=rls_path,
                    execute_statement=self._execute_pg_statement,
                    root=root)
            else:
                with tx_ctx:
                    self._apply_pg_migration_timeouts()
                    _PG_MIGRATION_PROVIDER.apply_baseline(
                        schema_path=schema_path, rls_path=rls_path,
                        execute_statement=self._execute_pg_statement,
                        root=root)
        except Exception as e:
            logger.error("PG baseline apply failed: %s", e, exc_info=True)
            self._log_audit(PG_BASELINE_MIGRATION_NAME, "FAILED", error=str(e))
            return False

        self.record_migration(
            PG_BASELINE_MIGRATION_NAME,
            checksum=self._compute_checksum(str(schema_file)),
            executed_by="migration_runner:pg_baseline",
            status="SUCCESS",
        )
        self._log_audit(PG_BASELINE_MIGRATION_NAME, "SUCCESS",
                        error="files=%s" % ", ".join(str(p.name) for p in files))
        logger.info("PG baseline applied: %s", ", ".join(str(p) for p in files))
        return True

    def _execute_pg_statement(self, stmt: str, path: Path, index: int) -> None:
        try:
            self.data_source.execute(stmt)
        except Exception as e:
            raise RuntimeError(
                "PG baseline stmt #%d in %s failed: %s | stmt: %s"
                % (index, path.name, e, " ".join(stmt.split())[:200])
            ) from e

    def _execute_pg_sql_files(self, files: List[Path]) -> None:
        for path in files:
            with open(path, "r", encoding="utf-8") as f:
                content = f.read()
            for index, stmt in enumerate(self._parse_sql_statements(content)):
                self._execute_pg_statement(stmt, path, index)

    def _execute_pg_migration(self, migration_name: str) -> bool:
        """执行单条 PG 兼容的新迁移：.sql 逐句执行；.py 调用 migrate_pg(data_source)。"""
        file_path = os.path.join(self.migrations_dir, migration_name)
        if migration_name.endswith(".sql"):
            with open(file_path, "r", encoding="utf-8") as f:
                content = f.read()
            tx_ctx = self.data_source.transaction() if hasattr(self.data_source, "transaction") else None
            if tx_ctx is None:
                self._apply_pg_tenant_context()
                for stmt in self._parse_sql_statements(content):
                    self.data_source.execute(stmt)
            else:
                with tx_ctx:
                    self._apply_pg_migration_timeouts()
                    self._apply_pg_tenant_context()
                    for stmt in self._parse_sql_statements(content):
                        self.data_source.execute(stmt)
            return True

        module_name = "pg_" + migration_name[:-3]
        try:
            spec = importlib.util.spec_from_file_location(module_name, file_path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
        except Exception as e:
            logger.error("Failed to load migration %s: %s", migration_name, e)
            return False
        migrate_pg = getattr(module, "migrate_pg", None)
        if not callable(migrate_pg):
            logger.error("Migration %s has no migrate_pg(data_source)", migration_name)
            return False
        tx_ctx = self.data_source.transaction() if hasattr(self.data_source, "transaction") else None
        if tx_ctx is None:
            self._apply_pg_tenant_context()
            result = migrate_pg(self.data_source)
            return True if result is None else bool(result)
        with tx_ctx:
            self._apply_pg_migration_timeouts()
            self._apply_pg_tenant_context()
            result = migrate_pg(self.data_source)
            ok = True if result is None else bool(result)
            if not ok:
                raise RuntimeError("migrate_pg(%s) returned false; transaction rolled back"
                                   % migration_name)
        return True

    def run_pg_pending_migrations(self) -> int:
        """PG 模式：事务级 advisory lock 互斥 + 基线装载 + 仅执行 > PG_LEGACY_MAX_VERSION 的新迁移。"""
        if not self._acquire_pg_migration_lock():
            logger.warning(
                "PG migration advisory lock busy (timeout=%sms); skip this run",
                _env_ms(ENV_PG_MIGRATION_LOCK_TIMEOUT_MS,
                        PG_MIGRATION_LOCK_TIMEOUT_MS_DEFAULT),
            )
            return 0
        try:
            return self._run_pg_pending_migrations_locked()
        finally:
            self._release_pg_migration_lock()

    def _run_pg_pending_migrations_locked(self) -> int:
        self.ensure_migrations_table()
        if not self.is_migration_executed(PG_BASELINE_MIGRATION_NAME):
            if not self.apply_pg_baseline():
                return 0

        if not os.path.exists(self.migrations_dir):
            return 0
        candidates = sorted([
            f for f in os.listdir(self.migrations_dir)
            if (f.endswith(".sql") or f.endswith(".py"))
            and not f.startswith("_")
            and not is_pg_skipped_legacy(f)
            and migration_version(f) is not None
            and f not in self.superseded_migrations
        ])

        executed_count = 0
        for migration_file in candidates:
            if self.is_migration_executed(migration_file):
                continue
            file_path = os.path.join(self.migrations_dir, migration_file)
            hits = _pg_migration_gate_hits(file_path)
            if hits:
                logger.error("PG migration %s rejected: %s",
                             migration_file, ", ".join(hits))
                
                self._log_audit(migration_file, "FAILED",
                                error="not PG-compatible: %s" % ", ".join(hits))
                continue
            started = time.time()
            try:
                ok = self._execute_pg_migration(migration_file)
            except Exception as e:
                logger.error("PG migration %s raised: %s", migration_file, e, exc_info=True)
                ok = False
            elapsed_ms = int((time.time() - started) * 1000)
            if ok:
                self.record_migration(
                    migration_file,
                    checksum=self._compute_checksum(migration_file),
                    executed_by="migration_runner:pg",
                    execution_time_ms=elapsed_ms,
                    status="SUCCESS",
                )
                self._log_audit(migration_file, "SUCCESS",
                                error="elapsed_ms=%s" % elapsed_ms)
                executed_count += 1
            else:
                self._log_audit(migration_file, "FAILED", error="PG migration failed")
        return executed_count

    def run_pending_migrations(self) -> int:
        """
        执行所有待处理的迁移

        增强 (P0):
        - 同时扫描 .sql 和 .py
        - migration_lock 防多实例并发
        - heartbeat 防僵尸锁

        Returns:
            成功执行的迁移数量
        """
        if self.is_postgres:
            return self.run_pg_pending_migrations()
        self.ensure_migrations_table()

        if not os.path.exists(self.migrations_dir):
            logger.warning("Migrations directory not found: %s", self.migrations_dir)
            return 0

        # 获取 migration 锁
        if not self.acquire_migration_lock(timeout_seconds=60):
            logger.warning("Failed to acquire migration lock, skipping pending migrations")
            return 0

        try:
            executed_count = 0
            # 同时扫描 .sql 和 .py, 排除下划线开头的测试/工具脚本
            migration_files = sorted([
                f for f in os.listdir(self.migrations_dir)
                if (f.endswith('.sql') or f.endswith('.py'))
                and not f.startswith('_')
            ])
            # 基线 equiv-20261216 的 schema_migrations 缺 v465 记录：
            # upgrade 会在基线（v585）之后执行它。fresh 也放到 v585 与 v586 之间，
            # 保持两条路径的权限插入点/自增 ID 完全一致（等价门禁不再漂移）。
            deferred = 'v465__pii_reveal_request.py'
            if deferred in migration_files:
                migration_files.remove(deferred)
                insert_at = next(
                    (i for i, f in enumerate(migration_files)
                     if f.startswith('v586__')), len(migration_files))
                migration_files.insert(insert_at, deferred)
            if self.superseded_migrations:
                skipped = [f for f in migration_files
                           if f in self.superseded_migrations]
                migration_files = [f for f in migration_files
                                   if f not in self.superseded_migrations]
                if skipped:
                    logger.info("Skipped %d superseded migration(s): %s",
                                len(skipped), ', '.join(skipped))

            # [TEST-EFF 2026-12-11] 整批只备份一次: 原实现每执行一个迁移就 copy2
            # 一次整库, 空库跑全量迁移时库会从 0 长到十几 MB, 等于把库的各阶段历史
            # 反复复制一遍 (实测构建一次全量基线库 110s 里大半是备份), 还会在库旁
            # 遗留大量 build_*.db.bak.* 孤儿文件。备份语义不变: 本批执行前仍有一份
            # 一致的整库备份可回滚。
            pending = [f for f in migration_files if not self.is_migration_executed(f)]
            if pending and not self._backup_db():
                logger.error("Backup failed, abort pending migrations")
                return 0

            for migration_file in migration_files:
                try:
                    # [FIX 2026-07-15] 提前过滤已执行的 migration, 避免
                    # run_migration 对已执行的也返回 True 导致 executed_count 误计
                    if self.is_migration_executed(migration_file):
                        # 仍要校验 checksum (检测文件被篡改)
                        recorded_checksum = self._get_recorded_checksum(migration_file)
                        current_checksum = self._compute_checksum(migration_file)
                        if (recorded_checksum and current_checksum
                                and recorded_checksum != current_checksum):
                            logger.error(
                                "Migration %s checksum mismatch! recorded=%s, current=%s",
                                migration_file,
                                recorded_checksum[:16], current_checksum[:16]
                            )
                            self._log_audit(migration_file, "FAILED",
                                            error="checksum mismatch: file was modified after execution")
                        continue
                    if self.run_migration(migration_file, skip_backup=True):
                        executed_count += 1
                except Exception as e:
                    logger.error(
                        "Unexpected error running migration %s: %s",
                        migration_file, e, exc_info=True
                    )
                    self._log_audit(migration_file, "FAILED", error=str(e))

            logger.info("Executed %d migrations", executed_count)
            return executed_count
        finally:
            self.release_migration_lock()
            # [租户模型 P2] 无论成功与否都清一次列探针缓存（幂等、开销可忽略）
            try:
                from meta.core.tenant_sql_guard import reset_tenant_column_cache

                reset_tenant_column_cache()
            except Exception:  # noqa: BLE001 - 缓存清理失败不阻断迁移收尾
                logger.debug("[Migration] reset_tenant_column_cache failed", exc_info=True)

    def run_change_notification_migration(self) -> bool:
        """
        执行消息中心表迁移（事件/订阅 → 投递记录/站内收件箱）

        三个脚本各自记录执行状态，均使用 IF NOT EXISTS，重复调用安全。
        v283 必须在建表脚本之后执行（原地重建投递表以支持规则收件人）。

        Returns:
            是否执行成功
        """
        self.ensure_migrations_table()
        ok_events = self.run_migration("add_change_notification_tables.sql")
        ok_inbox = self.run_migration("add_notification_inbox_tables.sql")
        # P1-c：status_reason / idempotency_key + 事件索引（ALTER 重复列幂等跳过）
        ok_retry = self.run_migration("add_change_event_retry_columns.sql")
        # notification 规则收件人投递：投递表加 recipient_key / rule_id 与新的唯一键
        ok_rule = self.run_migration("v283__notification_rule_delivery.py")
        # v287：消息类型 E/W/I/S + 投递来源键 + message_occurrences + 事件派发租约
        ok_messages = self.run_migration("v287__message_center_messages.py")
        # v288：订阅渠道词表收敛（chk_channel 增加 im；websocket→in_app；飞书→im）
        ok_channels = self.run_migration("v288__subscription_channel_vocabulary.py")
        return (ok_events and ok_inbox and ok_retry and ok_rule
                and ok_messages and ok_channels)


# ----------------------------------------------------------------------
# [Phase 1.5 §3.13] PG 运行时启动前置检查
# ----------------------------------------------------------------------

_PG_CREATE_POLICY_RE = re.compile(
    r'CREATE\s+POLICY\s+(?:"([^"]+)"|([A-Za-z_][\w$]*))\s+ON\s+'
    r'(?:"?([A-Za-z_][\w$]*)"?\s*\.\s*)?"?([A-Za-z_][\w$]*)"?',
    re.IGNORECASE,
)


def collect_pending_pg_migrations(runner: "MigrationRunner") -> List[str]:
    """列出 PG 待执行的新迁移（仅版本号 > PG_LEGACY_MAX_VERSION；无版本号历史脚本视为 SQLite-only）。"""
    if not os.path.exists(runner.migrations_dir):
        return []
    executed = set(runner.get_executed_migrations())
    candidates = sorted(
        f for f in os.listdir(runner.migrations_dir)
        if (f.endswith(".sql") or f.endswith(".py"))
        and not f.startswith("_")
        and not is_pg_skipped_legacy(f)
        and migration_version(f) is not None
        and f not in runner.superseded_migrations
    )
    return [f for f in candidates if f not in executed]


def preflight_pg_runtime(data_source, rls_path: Optional[str] = None,
                         strict: bool = True) -> dict:
    """[Phase 1.5 §3.13] PG 运行时启动前置检查（只读，不执行 DDL/迁移）。

    检查项：
    1. schema_migrations 存在且命中 ``__pg_baseline__``（基线已装载）；
    2. 无 FAILED 迁移记录；
    3. 无未执行的新迁移（版本号 > PG_LEGACY_MAX_VERSION）；
    4. ``generated_rls.sql`` 若已生成：CREATE POLICY 清单必须全部已安装到
       ``pg_policies``；生成物尚未生成时 ``rls_status='not_generated'``（Phase 3 前允许）。

    strict=True 时任一失败抛 RuntimeError；返回值供日志/运维诊断。
    """
    dialect = getattr(data_source, "dialect", "")
    resolved_backend = resolve_backend_for_dialect(dialect)
    report = {
        "backend": "pg" if resolved_backend == _PG_BACKEND else "sqlite",
        "baseline_installed": False,
        "failed_migrations": [],
        "pending_migrations": [],
        "rls_status": "n/a",
        "rls_expected_policies": 0,
        "rls_installed_policies": 0,
        "rls_missing_policies": [],
    }
    if resolved_backend != _PG_BACKEND:
        return report

    errors: List[str] = []
    migration_tables = data_source.query(
        "SELECT to_regclass('schema_migrations') AS t"
    ) or []
    if not migration_tables or migration_tables[0].get("t") is None:
        errors.append(
            "schema_migrations 不存在：请先用 meta_migrator 执行 PG 基线装载 "
            "(MigrationRunner.apply_pg_baseline)"
        )
        if strict:
            raise RuntimeError("PG 运行时前置检查失败: " + "; ".join(errors))
        return report

    runner = MigrationRunner(data_source)
    executed = set(runner.get_executed_migrations())
    report["baseline_installed"] = PG_BASELINE_MIGRATION_NAME in executed
    if not report["baseline_installed"]:
        errors.append(
            "schema_migrations 未包含 %s：请先用 meta_migrator 执行 PG 基线装载"
            % PG_BASELINE_MIGRATION_NAME
        )

    if runner._schema_migrations_has_status_col():
        rows = data_source.query(
            "SELECT migration_name FROM schema_migrations WHERE status = 'FAILED'"
        ) or []
        report["failed_migrations"] = [r.get("migration_name") for r in rows]
        if report["failed_migrations"]:
            errors.append(
                "存在 FAILED 迁移: %s" % ", ".join(report["failed_migrations"])
            )

    report["pending_migrations"] = collect_pending_pg_migrations(runner)
    if report["pending_migrations"]:
        errors.append(
            "存在未执行的新迁移: %s" % ", ".join(report["pending_migrations"])
        )

    rls_file = Path(rls_path) if rls_path else (_project_root() / PG_BASELINE_RLS_PATH)
    if not rls_file.exists():
        report["rls_status"] = "not_generated"
    else:
        content = rls_file.read_text(encoding="utf-8")
        expected = set()
        for m in _PG_CREATE_POLICY_RE.finditer(content):
            policy = m.group(1) or m.group(2)
            schema = m.group(3)
            table = m.group(4)
            expected.add((schema, table, policy))
        report["rls_expected_policies"] = len(expected)
        installed_rows = data_source.query(
            "SELECT schemaname, tablename, policyname FROM pg_policies"
        ) or []
        installed = [
            (r.get("schemaname"), r.get("tablename"), r.get("policyname"))
            for r in installed_rows
        ]
        installed_exact = set(installed)
        installed_table_policy = {(t, p) for _, t, p in installed}
        missing = []
        for schema, table, policy in sorted(expected, key=lambda x: (x[1], x[2])):
            if schema:
                ok = (schema, table, policy) in installed_exact
            else:
                ok = (table, policy) in installed_table_policy
            if not ok:
                missing.append("%s.%s" % (table, policy))
        report["rls_installed_policies"] = len(installed)
        report["rls_missing_policies"] = missing
        if missing:
            report["rls_status"] = "mismatch"
            errors.append(
                "%s 与已安装策略不一致，缺失 %d 条（示例: %s）"
                % (_PG_RLS_ARTIFACT_NAME, len(missing), ", ".join(missing[:5]))
            )
        else:
            report["rls_status"] = "installed"

    if errors and strict:
        raise RuntimeError("PG 运行时前置检查失败: " + "; ".join(errors))
    return report


def init_change_notification_tables(data_source) -> bool:
    """
    初始化变更通知表

    便捷函数，用于在应用启动时初始化变更通知相关的数据库表。

    Args:
        data_source: 数据源实例

    Returns:
        是否初始化成功
    """
    runner = MigrationRunner(data_source)
    return runner.run_change_notification_migration()


def run_all_migrations(data_source, migrations_dir: str = None) -> int:
    """
    执行所有待处理的迁移

    便捷函数，用于在应用启动时执行所有数据库迁移。
    P0 增强: 支持 .py + .sql, migration_lock, checksum, backup, audit log.

    Args:
        data_source: 数据源实例
        migrations_dir: 迁移脚本目录路径

    Returns:
        成功执行的迁移数量
    """
    runner = MigrationRunner(data_source, migrations_dir)
    return runner.run_pending_migrations()


# ----------------------------------------------------------------------
# CLI 入口 (供 deploy.sh PHASE 2.5 调用)
# ----------------------------------------------------------------------

def _build_cli_parser():
    """构建 CLI 参数解析器（后端 choices 由 profile 注册表派生）。"""
    import argparse

    parser = argparse.ArgumentParser(description='Database migration runner')
    parser.add_argument('--dry-run', action='store_true',
                        help='Only list pending migrations, do not execute')
    parser.add_argument('--migrations-dir', default=None,
                        help='Migrations directory (default: meta/migrations/)')
    parser.add_argument('--db-path', default=None,
                        help='SQLite DB path (default: env SQLITE_DB_PATH or meta/architecture.db)')
    parser.add_argument('--db-backend', default=None, choices=list_backends(),
                        help='Database backend: %s (default: env DB_BACKEND or sqlite)'
                        % '/'.join(p.name for p in list_profiles()))
    parser.add_argument('--status', action='store_true',
                        help='[P1] List executed migrations with status')
    parser.add_argument('--rollback', metavar='NAME', default=None,
                        help='[P1] Rollback a migration by name')
    parser.add_argument('--force-backup', action='store_true',
                        help='[P1] With --rollback, force restore from backup (DANGEROUS)')
    # [2026-09-14 P0-2] 前端-only 部署解耦
    parser.add_argument('--frontend-only', action='store_true',
                        help='[P0-2] 拒绝执行: zip 在 N 天内没动 meta/core 或 meta/migrations (前端 dist-only 部署)')
    parser.add_argument('--since-hours', type=int, default=168,
                        help='[P0-2] 与 --frontend-only 配合: 多久内的修改算"有 backend 改动" (默认 168=7天)')
    parser.add_argument('--zip-path', default=None,
                        help='[P0-2] 与 --frontend-only 配合: 用于探查 mtime 的 zip 路径')
    return parser


def _cli_main():
    """CLI 入口: python -m meta.core.migration_runner [--dry-run] [--db-path PATH]

    P1 增加: --status / --rollback NAME [--force-backup]
    """
    parser = _build_cli_parser()
    args = parser.parse_args()

    # 延迟导入, 避免循环依赖
    from meta.core.datasource import get_data_source

    from meta.core.db_backends import BackendConfigError, resolve_runtime_backend
    try:
        backend = resolve_runtime_backend(raw=args.db_backend)
    except BackendConfigError as e:
        print("[backend] %s" % e, file=sys.stderr)
        return 2

    if backend == _PG_BACKEND and args.rollback:
        print("[PG] --rollback 不支持 PostgreSQL 后端；请使用 backup/restore 演练恢复",
              file=sys.stderr)
        return 2

    if backend == _PG_BACKEND:
        from meta.core.datasource import _force_runtime_profile_env
        pg_ops = importlib.import_module('meta.core.pg_ops')
        resolve_ops_pg_dsn = pg_ops.resolve_ops_pg_dsn
        _force_runtime_profile_env(BACKEND_PG)
        try:
            info = resolve_ops_pg_dsn(role=_PG_ENV["role_migrator"])
        except BackendConfigError as e:
            print("[PG] %s" % e, file=sys.stderr)
            return 2
        ds = get_data_source("postgresql", database=info['database'], dsn=info['dsn'])
        dialect = getattr(ds, 'dialect', '')
        if (not getattr(ds, 'is_connected', False)
                or resolve_backend_for_dialect(dialect) != _PG_BACKEND):
            print("[PG] 连接失败或数据源不是 PostgreSQL (database=%s)" % info['database'],
                  file=sys.stderr)
            return 2
    else:
        # DB 路径优先级: --db-path > SQLite 路径 env > 别名 env > meta/architecture.db
        if args.db_path:
            db_path = args.db_path
        else:
            db_path = os.environ.get(
                _SQLITE_ENV['sqlite_path'],
                os.environ.get(
                    _SQLITE_ENV['sqlite_path_alias'],
                    get_meta_db_path()
                )
            )
        ds = get_data_source("sqlite", database=db_path)
    runner = MigrationRunner(ds, args.migrations_dir)

    runner.ensure_migrations_table()

    # [2026-09-14 P0-2] 前端-only 部署解耦守卫
    # 防止: delta-7 staging 部署时 frontend dist 改动 → 部署脚本又跑 runner → 全链重跑 v070-v083
    # 触发 v071 守卫 bug. 规则: zip mtime N 小时内没有 meta/core 或 meta/migrations 改动则拒绝.
    if args.frontend_only:
        from datetime import datetime, timedelta
        zip_path = args.zip_path or os.environ.get('DEPLOY_ZIP_PATH')
        if not zip_path or not os.path.exists(zip_path):
            print("[P0-2] --frontend-only 需要 --zip-path (或 env DEPLOY_ZIP_PATH)", file=sys.stderr)
            print("       找不到 zip 文件, 拒绝执行以保护 DB", file=sys.stderr)
            return 2

        # 探查 zip 内 backend / migrations 的最新 mtime
        import zipfile
        since_cutoff = time.time() - args.since_hours * 3600
        latest_backend_mtime = 0.0
        latest_frontend_mtime = 0.0
        backend_changed = []
        try:
            with zipfile.ZipFile(zip_path, 'r') as zf:
                for info in zf.infolist():
                    # 转换 ZipDateTime (1980起) 到 epoch
                    ts = info.date_time
                    epoch = (datetime(ts[0], ts[1], ts[2], ts[3], ts[4], ts[5]) - datetime(1970, 1, 1)).total_seconds()
                    if info.filename.startswith('meta/core/') or info.filename.startswith('meta/migrations/'):
                        if epoch > latest_backend_mtime:
                            latest_backend_mtime = epoch
                        if epoch >= since_cutoff:
                            backend_changed.append(info.filename)
                    elif info.filename.startswith('frontend_dist_files/') or info.filename.startswith('dist/'):
                        if epoch > latest_frontend_mtime:
                            latest_frontend_mtime = epoch
        except zipfile.BadZipFile:
            print("[P0-2] zip 文件损坏: %s" % zip_path, file=sys.stderr)
            return 2

        zip_age_h = (time.time() - latest_backend_mtime) / 3600.0 if latest_backend_mtime else float('inf')
        frontend_age_h = (time.time() - latest_frontend_mtime) / 3600.0 if latest_frontend_mtime else float('inf')

        print("[P0-2] frontend-only 检查:")
        print("       zip = %s" % zip_path)
        print("       latest meta/core|migrations mtime = %.1fh ago (内 %d 个文件命中 %dh 窗口)" % (
            zip_age_h, len(backend_changed), args.since_hours))
        print("       latest frontend_dist_files mtime = %.1fh ago" % frontend_age_h)
        if backend_changed:
            print("       [!]  backend 文件命中窗口: %s" % ', '.join(backend_changed[:5]))
            print("       → 这是 backend 改动, 强制执行 migration runner (frontend-only 模式被覆盖)")
        else:
            print("       → 纯前端改动, 跳过 migration runner (delta-7 v071 bug 防御)")
            print("       NO PENDING MIGRATIONS: SKIP (frontend-only)")
            return 0

    if args.dry_run:
        executed = set(runner.get_executed_migrations())
        if not os.path.exists(runner.migrations_dir):
            print("Migrations directory not found: %s" % runner.migrations_dir)
            return 0

        if runner.is_postgres:
            pending = sorted([
                f for f in os.listdir(runner.migrations_dir)
                if (f.endswith('.sql') or f.endswith('.py'))
                and not f.startswith('_')
                and migration_version(f) is not None
                and not is_pg_skipped_legacy(f)
                and f not in executed
                and f not in runner.superseded_migrations
            ])
        else:
            pending = sorted([
                f for f in os.listdir(runner.migrations_dir)
                if (f.endswith('.sql') or f.endswith('.py'))
                and not f.startswith('_')
                and f not in executed
                and f not in runner.superseded_migrations
            ])

        print("=== Migration Dry-Run ===")
        print("Backend: %s" % ("pg" if runner.is_postgres else "sqlite"))
        print("Migrations dir: %s" % runner.migrations_dir)
        print("Executed: %d" % len(executed))
        print("Superseded: %d" % len(runner.superseded_migrations))
        if runner.is_postgres:
            baseline_done = PG_BASELINE_MIGRATION_NAME in executed
            print("PG baseline: %s" % (
                "applied" if baseline_done
                else "pending (will apply %s)" % PG_BASELINE_SCHEMA_PATH
            ))
        print("Pending: %d" % len(pending))
        print()
        for f in pending:
            checksum = runner._compute_checksum(f)
            cs_short = checksum[:16] + "..." if checksum else "NULL"
            if runner.is_postgres:
                hits = _pg_migration_gate_hits(
                    os.path.join(runner.migrations_dir, f)
                )
                if hits:
                    prereq_str = "pg_compat=REJECTED[%s]" % ",".join(hits)
                else:
                    prereq_str = "pg_compat=OK"
            else:
                # [P1] 提示 prerequisites
                ok, missing = runner.check_prerequisites(f)
                prereq_str = ("prereqs=OK" if ok else f"prereqs=MISSING[{','.join(missing)}]")
            print("  Would execute: %s (checksum=%s, %s)" % (f, cs_short, prereq_str))
        return 0

    if args.status:
        # [P1] 列出所有 executed + status
        rows = runner.data_source.execute(
            "SELECT migration_name, executed_by, execution_time_ms, status, environment, "
            "executed_at FROM schema_migrations ORDER BY id"
        ).fetchall()
        print("=== Migration Status ===")
        print("Executed: %d" % len(rows))
        print()
        print("%-50s %-12s %-10s %-10s %-16s" % ("name", "status", "time_ms", "env", "executed_at"))
        print("-" * 100)
        for r in rows:
            name, by, ms, st, env, ts = r
            print("%-50s %-12s %-10s %-10s %-16s" % (
                name[:50], (st or "UNKNOWN"), str(ms or "?"), (env or "?"), ts or "?"
            ))
        return 0

    if args.rollback:
        ok = runner.rollback_migration(args.rollback, force_backup=args.force_backup)
        if ok:
            print("Rolled back: %s" % args.rollback)
            return 0
        else:
            print("Rollback FAILED: %s (see logs/migrations.log)" % args.rollback)
            return 1

    if runner.is_postgres:
        if not runner.is_migration_executed(PG_BASELINE_MIGRATION_NAME):
            if not runner.apply_pg_baseline():
                print("FAILED: PG baseline apply failed (see logs/migrations.log)",
                      file=sys.stderr)
                return 1
        count = runner.run_pg_pending_migrations()
    else:
        count = runner.run_pending_migrations()
    print("OK: executed %d migrations" % count)
    return 0


if __name__ == '__main__':
    sys.exit(_cli_main())
