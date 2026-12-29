# -*- coding: utf-8 -*-
"""数据库运维 provider 契约（Phase 1.6 WP7.2）。

依据: docs/specs/spec-tenant-pg-rls-2026-12-16/spec.md §3.13 / WP7.2

职责:
- 定义 ``OpsProvider`` 最小契约（备份/恢复演练/健康检查/诊断/备份清单）；
- 后端专有实现放在 ``pg_ops.py`` / ``sqlite_ops.py``，由 profile providers
  ``ops`` 槽位按需懒加载；
- ``meta.core.db_ops`` 作为中性门面消费本契约，禁止消费方按后端名分支。

边界:
- 本模块不得 import 任何 PG 专有模块或读取后端 env 字面量。
"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Tuple

__all__ = [
    'OpsProvider',
]


class OpsProvider:
    """运维 provider 最小契约（默认行为为不支持/空实现）。"""

    backend: Optional[str] = None
    label: str = ''
    is_file_based: bool = False
    backup_suffixes: Tuple[str, ...] = ()
    can_recover_in_place: bool = False

    # -- DSN / 展示 ------------------------------------------------------
    def resolve_dsn(
        self,
        role: Optional[str] = None,
        dsn: Optional[str] = None,
        env: Optional[Mapping[str, str]] = None,
        allow_runtime_dsn: bool = True,
    ) -> Dict[str, Any]:
        raise NotImplementedError

    def mask_dsn(self, dsn: Optional[str]) -> str:
        return str(dsn or '')

    def default_mask_dsn(self, env: Optional[Mapping[str, str]] = None) -> str:
        return ''

    # -- 健康检查 / 诊断 --------------------------------------------------
    def health_checks(
        self,
        dsn: Optional[str] = None,
        role: Optional[str] = None,
        env: Optional[Mapping[str, str]] = None,
        allow_test_schemas: bool = False,
    ) -> Dict[str, Any]:
        raise NotImplementedError

    def diagnose(
        self,
        db_path: Optional[str] = None,
        env: Optional[Mapping[str, str]] = None,
    ) -> Dict[str, Any]:
        raise NotImplementedError

    # -- 备份 / 校验 ------------------------------------------------------
    def backup(
        self,
        db_path: Optional[str] = None,
        backup_dir: Optional[str] = None,
        keep: int = 24,
        env: Optional[Mapping[str, str]] = None,
    ) -> Dict[str, Any]:
        raise NotImplementedError

    def backup_to(
        self,
        output_path: str,
        dsn: Optional[str] = None,
        role: Optional[str] = None,
        env: Optional[Mapping[str, str]] = None,
    ) -> Dict[str, Any]:
        raise NotImplementedError

    def verify_backup(
        self,
        backup_path: str,
        env: Optional[Mapping[str, str]] = None,
    ) -> Dict[str, Any]:
        raise NotImplementedError

    # -- 恢复 / 演练 ------------------------------------------------------
    def restore_drill(
        self,
        backup_path: Optional[str] = None,
        dsn: Optional[str] = None,
        role: Optional[str] = None,
        scratch_db: str = 'meta_restore_drill',
        keep: bool = False,
        env: Optional[Mapping[str, str]] = None,
    ) -> Dict[str, Any]:
        raise NotImplementedError

    def recover(
        self,
        db_path: Optional[str] = None,
        backup_path: Optional[str] = None,
        env: Optional[Mapping[str, str]] = None,
    ) -> Dict[str, Any]:
        raise NotImplementedError

    # -- 备份清单 / 清理 --------------------------------------------------
    def list_backups(self, backup_dir: str) -> List[Dict[str, Any]]:
        return []

    def cleanup_old_backups(self, backup_dir: str, keep: int = 24) -> int:
        return 0

    # -- 展示 ------------------------------------------------------------
    def backup_source_label(self, db_path: Optional[str] = None) -> str:
        return str(db_path or self.label or (self.backend or ''))
