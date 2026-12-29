import os
import time
import sqlite3
import logging
import threading
import json
from pathlib import Path
from dataclasses import dataclass, field
from typing import Optional, Dict, Any
from meta.core.db_path import get_meta_db_path

logger = logging.getLogger(__name__)


@dataclass
class HealthThresholds:
    wal_size_warn_bytes: int = 1 * 1024 * 1024
    wal_size_crit_bytes: int = 5 * 1024 * 1024
    wal_pending_frames_warn: int = 100
    wal_pending_frames_crit: int = 500
    integrity_check_interval: int = 200
    temp_file_count_warn: int = 100
    temp_file_age_hours: int = 2


@dataclass
class DBHealthSnapshot:
    timestamp: float = field(default_factory=time.time)
    db_size_bytes: int = 0
    wal_size_bytes: int = 0
    shm_size_bytes: int = 0
    wal_pending_frames: int = 0
    checkpoint_count: int = 0
    integrity_status: str = "unknown"
    concurrent_processes: int = 0
    temp_file_count: int = 0
    warnings: list = field(default_factory=list)


class DBHealthMonitor:
    def __init__(self, db_path: str, thresholds: HealthThresholds = None,
                 temp_dir: str = None):
        self._db_path = db_path
        self._thresholds = thresholds or HealthThresholds()
        self._temp_dir = temp_dir or os.path.join(os.path.dirname(db_path), "..", "test_temp")
        self._lock = threading.Lock()
        self._snapshots: list = []
        self._max_snapshots = 20
        self._checkpoint_count = 0
        self._integrity_counter = 0
        self._enabled = True

    @property
    def db_path(self) -> str:
        return self._db_path

    def record_checkpoint(self):
        with self._lock:
            self._checkpoint_count += 1
            self._integrity_counter += 1

    def collect_snapshot(self, force_integrity: bool = False) -> DBHealthSnapshot:
        snap = DBHealthSnapshot()

        db_file = Path(self._db_path)
        if db_file.exists():
            snap.db_size_bytes = db_file.stat().st_size

        wal_file = Path(self._db_path + "-wal")
        if wal_file.exists():
            snap.wal_size_bytes = wal_file.stat().st_size

        shm_file = Path(self._db_path + "-shm")
        if shm_file.exists():
            snap.shm_size_bytes = shm_file.stat().st_size

        snap.concurrent_processes = self._detect_concurrent()

        snap.temp_file_count = self._count_temp_files()

        snap.checkpoint_count = self._checkpoint_count

        should_check_integrity = force_integrity
        if not should_check_integrity and self._integrity_counter >= self._thresholds.integrity_check_interval:
            should_check_integrity = True
            self._integrity_counter = 0

        if should_check_integrity:
            snap.integrity_status = self._check_integrity_readonly()

        try:
            # [V007.46 BUG-FIX] 改用 safe_connect_for_read: 加 mmap_size=0 + busy_timeout
            # 背景: V007.44 commit 910022e 改了 deploy_bundle 但工作树 meta/ 没改
            #       → 部署 agent 42d9bb4 接手时把工作树 deploy_bundle 也回滚了
            #       → 当前代码裸 sqlite3.connect(timeout=5) 无 mmap_size=0
            #       → 是 v005 138 个 disk I/O error 持续的直接根因
            from meta.core.safe_connect import safe_connect_for_read
            with safe_connect_for_read(self._db_path) as conn:
                # [V007.39 BUG-FIX] FULL → PASSIVE (FULL 阻塞读 → disk I/O error)
                cursor = conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
                busy, log_frames, checkpointed = cursor.fetchone()
                snap.wal_pending_frames = log_frames - checkpointed
                if snap.wal_pending_frames < 0:
                    snap.wal_pending_frames = 0
        except Exception as e:
            snap.warnings.append(f"wal_checkpoint failed: {e}")

        if snap.wal_size_bytes > self._thresholds.wal_size_crit_bytes:
            snap.warnings.append(
                f"WAL size CRITICAL: {snap.wal_size_bytes / 1024 / 1024:.1f}MB > "
                f"{self._thresholds.wal_size_crit_bytes / 1024 / 1024:.1f}MB"
            )
        elif snap.wal_size_bytes > self._thresholds.wal_size_warn_bytes:
            snap.warnings.append(
                f"WAL size WARNING: {snap.wal_size_bytes / 1024:.1f}KB"
            )

        if snap.wal_pending_frames > self._thresholds.wal_pending_frames_crit:
            snap.warnings.append(
                f"WAL pending frames CRITICAL: {snap.wal_pending_frames} > {self._thresholds.wal_pending_frames_crit}"
            )
        elif snap.wal_pending_frames > self._thresholds.wal_pending_frames_warn:
            snap.warnings.append(
                f"WAL pending frames WARNING: {snap.wal_pending_frames}"
            )

        if snap.concurrent_processes > 1:
            snap.warnings.append(
                f"Concurrent DB access detected: {snap.concurrent_processes} processes"
            )

        if snap.temp_file_count > self._thresholds.temp_file_count_warn:
            snap.warnings.append(
                f"Temp file count HIGH: {snap.temp_file_count} > {self._thresholds.temp_file_count_warn}"
            )

        with self._lock:
            self._snapshots.append(snap)
            if len(self._snapshots) > self._max_snapshots:
                self._snapshots = self._snapshots[-self._max_snapshots:]

        return snap

    def get_report(self) -> dict:
        with self._lock:
            if not self._snapshots:
                return {"status": "no_data", "message": "No snapshots collected yet"}

            latest = self._snapshots[-1]
            warnings = list(latest.warnings)

            if len(self._snapshots) >= 2:
                prev = self._snapshots[-2]
                wal_delta = latest.wal_pending_frames - prev.wal_pending_frames
                if wal_delta > 50:
                    warnings.append(f"WAL growing rapidly: +{wal_delta} frames since last check")

            return {
                "status": "critical" if any("CRITICAL" in w for w in warnings)
                else "warning" if warnings else "healthy",
                "timestamp": latest.timestamp,
                "metrics": {
                    "db_size_mb": round(latest.db_size_bytes / 1048576, 2),
                    "wal_size_kb": round(latest.wal_size_bytes / 1024, 1),
                    "wal_pending_frames": latest.wal_pending_frames,
                    "checkpoint_count": latest.checkpoint_count,
                    "integrity_status": latest.integrity_status,
                    "concurrent_processes": latest.concurrent_processes,
                    "temp_file_count": latest.temp_file_count,
                },
                "warnings": warnings,
                "snapshot_count": len(self._snapshots),
            }

    def log_health(self):
        report = self.get_report()
        if report["warnings"]:
            logger.warning("DB Health: %s - %s", report["status"], "; ".join(report["warnings"]))
        else:
            logger.debug("DB Health: %s", report["status"])
        return report

    def _detect_concurrent(self) -> int:
        count = 0
        try:
            db_dir = os.path.dirname(self._db_path)
            db_name = os.path.basename(self._db_path)
            for fname in [db_name, db_name + "-wal", db_name + "-shm"]:
                fpath = os.path.join(db_dir, fname)
                if os.path.exists(fpath):
                    try:
                        fd = os.open(fpath, os.O_RDONLY)
                        os.close(fd)
                    except OSError:
                        count += 1
        except Exception:
            pass
        return count

    def _count_temp_files(self) -> int:
        if not os.path.exists(self._temp_dir):
            return 0
        count = 0
        try:
            for fname in os.listdir(self._temp_dir):
                if fname.startswith("tmp") or fname.startswith("worker_"):
                    count += 1
        except Exception:
            pass
        return count

    def _check_integrity_readonly(self) -> str:
        try:
            # [V007.46 BUG-FIX] 改用 safe_connect_for_read: 加 mmap_size=0
            from meta.core.safe_connect import safe_connect_for_read
            with safe_connect_for_read(self._db_path) as conn:
                r = conn.execute("PRAGMA integrity_check").fetchone()
                return r[0]
        except Exception as e:
            return f"error: {e}"

    def disable(self):
        self._enabled = False

    def enable(self):
        self._enabled = True


@dataclass
class PGHealthSnapshot:
    """PostgreSQL 健康快照（基于 pg_stat_activity / pg_locks，不读文件）。"""

    timestamp: float = field(default_factory=time.time)
    db_size_bytes: int = 0
    total_connections: int = 0
    active_connections: int = 0
    idle_in_transaction: int = 0
    lock_waits: int = 0
    longest_tx_sec: float = 0.0
    max_connections: int = 0
    query_latency_ms: float = 0.0
    checkpoint_count: int = 0
    warnings: list = field(default_factory=list)


class PGHealthMonitor:
    """PostgreSQL 健康监控（pg_stat_activity / 锁等待 / 延迟）。

    [Phase 1.5 §3.13] PG 分支不读取 SQLite 的 ``-wal`` / ``-shm`` 文件，
    也不执行 ``PRAGMA wal_checkpoint`` / ``PRAGMA integrity_check``。
    """

    def __init__(self, data_source=None, thresholds: HealthThresholds = None):
        self._data_source = data_source
        self._thresholds = thresholds or HealthThresholds()
        self._lock = threading.Lock()
        self._snapshots: list = []
        self._max_snapshots = 20
        self._checkpoint_count = 0
        self._enabled = True

    @property
    def db_path(self) -> str:
        return "postgresql"

    def record_checkpoint(self):
        with self._lock:
            self._checkpoint_count += 1

    def disable(self):
        self._enabled = False

    def enable(self):
        self._enabled = True

    def _get_data_source(self):
        if self._data_source is None:
            from meta.core.datasource import get_platform_data_source
            self._data_source = get_platform_data_source()
        return self._data_source

    def collect_snapshot(self, force_integrity: bool = False) -> PGHealthSnapshot:
        snap = PGHealthSnapshot()
        start = time.time()
        try:
            ds = self._get_data_source()
            rows = ds.query(
                "SELECT pg_database_size(current_database()) AS db_size_bytes"
            ) or [{}]
            snap.db_size_bytes = int(rows[0].get("db_size_bytes") or 0)

            rows = ds.query(
                "SELECT "
                "count(*) AS total_connections, "
                "count(*) FILTER (WHERE state <> 'idle') AS active_connections, "
                "count(*) FILTER (WHERE state = 'idle in transaction') AS idle_in_transaction, "
                "COALESCE(MAX(EXTRACT(EPOCH FROM (now() - xact_start))), 0) AS longest_tx_sec "
                "FROM pg_stat_activity "
                "WHERE datname = current_database() AND pid <> pg_backend_pid()"
            ) or [{}]
            snap.total_connections = int(rows[0].get("total_connections") or 0)
            snap.active_connections = int(rows[0].get("active_connections") or 0)
            snap.idle_in_transaction = int(rows[0].get("idle_in_transaction") or 0)
            snap.longest_tx_sec = float(rows[0].get("longest_tx_sec") or 0.0)

            rows = ds.query(
                "SELECT count(*) AS c FROM pg_locks WHERE NOT granted"
            ) or [{}]
            snap.lock_waits = int(rows[0].get("c") or 0)

            rows = ds.query(
                "SELECT current_setting('max_connections') AS v"
            ) or [{}]
            try:
                snap.max_connections = int(rows[0].get("v") or 0)
            except (TypeError, ValueError):
                snap.max_connections = 0
            snap.query_latency_ms = round((time.time() - start) * 1000, 2)
        except Exception as e:  # noqa: BLE001 - 健康检查失败记录告警而非抛出
            snap.warnings.append(f"pg health query failed: {e}")

        snap.checkpoint_count = self._checkpoint_count

        if snap.lock_waits > 0:
            snap.warnings.append(f"PG lock waits: {snap.lock_waits}")
        if snap.idle_in_transaction > 0:
            snap.warnings.append(f"PG idle in transaction: {snap.idle_in_transaction}")
        if snap.max_connections and snap.total_connections > snap.max_connections * 0.8:
            snap.warnings.append(
                f"PG connections HIGH: {snap.total_connections}/{snap.max_connections}"
            )
        if snap.longest_tx_sec > 600:
            snap.warnings.append(
                f"PG long transaction: {snap.longest_tx_sec:.0f}s > 600s"
            )

        with self._lock:
            self._snapshots.append(snap)
            if len(self._snapshots) > self._max_snapshots:
                self._snapshots = self._snapshots[-self._max_snapshots:]
        return snap

    def get_report(self) -> dict:
        with self._lock:
            latest = self._snapshots[-1] if self._snapshots else None
        if latest is None:
            latest = self.collect_snapshot()
        warnings = list(latest.warnings)
        return {
            "status": "critical" if any("CRITICAL" in w for w in warnings)
            else "warning" if warnings else "healthy",
            "backend": "pg",
            "timestamp": latest.timestamp,
            "metrics": {
                "backend": "pg",
                "db_size_mb": round(latest.db_size_bytes / 1048576, 2),
                "wal_size_kb": 0.0,
                "wal_pending_frames": 0,
                "checkpoint_count": latest.checkpoint_count,
                "integrity_status": "n/a",
                "concurrent_processes": latest.total_connections,
                "temp_file_count": 0,
                "pg_total_connections": latest.total_connections,
                "pg_active_connections": latest.active_connections,
                "pg_idle_in_transaction": latest.idle_in_transaction,
                "pg_lock_waits": latest.lock_waits,
                "pg_longest_transaction_sec": latest.longest_tx_sec,
                "pg_max_connections": latest.max_connections,
                "pg_query_latency_ms": latest.query_latency_ms,
            },
            "warnings": warnings,
            "snapshot_count": len(self._snapshots),
        }

    def log_health(self):
        report = self.get_report()
        if report["warnings"]:
            logger.warning("PG Health: %s - %s", report["status"], "; ".join(report["warnings"]))
        else:
            logger.debug("PG Health: %s", report["status"])
        return report


_global_monitor: Optional[object] = None
_monitor_lock = threading.Lock()


def get_monitor(db_path: str = None):
    global _global_monitor
    with _monitor_lock:
        if _global_monitor is None:
            from meta.core.runtime_providers import (
                RuntimeContext,
                provider_for_connection,
                resolve_runtime_provider,
            )
            provider = provider_for_connection(db_path) if db_path is not None else None
            if provider is not None:
                ctx = RuntimeContext(backend=provider.backend)
            elif db_path is not None:
                provider = resolve_runtime_provider()
                ctx = RuntimeContext(backend=provider.backend, db_path=db_path)
            else:
                provider = resolve_runtime_provider()
                ctx = RuntimeContext(
                    backend=provider.backend,
                    db_path=provider.default_db_path(),
                )
            _global_monitor = provider.create_health_monitor(ctx)
        return _global_monitor


def init_monitor(db_path: str = None, thresholds: HealthThresholds = None,
                 data_source=None):
    """初始化健康监控：按 runtime provider 选择 SQLite/PG 监控实现。"""
    global _global_monitor
    with _monitor_lock:
        from meta.core.runtime_providers import RuntimeContext, resolve_runtime_provider
        provider = resolve_runtime_provider(data_source=data_source)
        if db_path is None:
            db_path = provider.default_db_path()
        ctx = RuntimeContext(
            backend=provider.backend,
            db_path=db_path,
            data_source=data_source,
            thresholds=thresholds,
        )
        _global_monitor = provider.create_health_monitor(ctx)
        logger.info("Health monitor initialized (backend=%s)", provider.backend)
        return _global_monitor
