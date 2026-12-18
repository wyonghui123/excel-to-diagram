# -*- coding: utf-8 -*-
"""新迁移文件模板（spec-rule-model-evolution §15.13.3 / M9-0c）。

本文件以下划线开头，不参与迁移扫描/执行；新迁移从 v617 起全局唯一递增版本号，
复制本模板后必须保留全部 6 个契约函数：

  requires_tables() -> list        前置表存在校验
  prerequisites() -> list          前置迁移名
  migrate(db_path, skip_backup=False) -> bool   SQLite 幂等迁移
  verify(db_path) -> bool          目标表/列/索引齐全
  rollback(db_path) -> bool        SQLite 可逆回退
  migrate_pg(data_source) -> bool  PG 幂等迁移（失败/False 触发事务回滚）

约束:
  - 不修改任何已执行的历史迁移文件（checksum 校验会拒绝）；
  - migrate_pg 内通过 meta.migrations._pg_migration_shim.PgMigrationConn 执行幂等
    DDL/回填/种子；新表若不在生成基线中必须显式 CREATE TABLE IF NOT EXISTS；
  - 纯结构且 PG 基线已覆盖的迁移，migrate_pg 至少做幂等 ensure 并注明基线覆盖口径。
"""
from __future__ import annotations

from pathlib import Path


def requires_tables() -> list:
    return []


def prerequisites() -> list:
    return []


def migrate(db_path, skip_backup: bool = False) -> bool:
    """SQLite 幂等迁移（仅检测 / ADD COLUMN / CREATE INDEX IF NOT EXISTS / 重建表）。"""
    path = Path(db_path)
    if not path.exists():
        return False
    return True


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        return False
    return True


def rollback(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        return False
    return True


def migrate_pg(data_source) -> bool:
    """PG 幂等迁移：返回 False 或抛错时由 MigrationRunner 事务回滚。"""
    return True
