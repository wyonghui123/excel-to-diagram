# -*- coding: utf-8 -*-
"""[P4-1 2026-11-23] 元数据仓储（spec-bo-generalization-p4 §5 G3）。

把各服务里反复出现的 `_tenant_scope` / `_fetch_one` / `_insert` / 列白名单
收敛到一处：表名、列名、租户列全部取自 BO YAML，禁止调用方手写。

    repo = MetaRepository(ds, 'delivery')
    repo.fetch(delivery_id)                 # 自动追加租户谓词
    repo.insert({'delivery_no': 'D001'})    # 列白名单 + tenant_id 注入
    repo.update_allowed(delivery_id, {'status': 'arrived'})
    repo.query('status = ?', ['draft'], order_by='id')
    with repo.transaction():                # 复用/降级事务边界
        repo.batch_insert([{'delivery_no': 'D002'}, {'delivery_no': 'D003'}])

口径:
  · 值键可以写字段 id 或物理列名，内部统一归一为 `db_column`；
  · 未声明的列直接报错（防手误 / 防越权写），系统列（id / tenant_id /
    created_at / updated_at / created_by / updated_by / uid）除外；
  · 租户谓词复用 `tenant_sql_guard`，`TENANT_ENFORCE_ENABLED=0` 或旧库无
    `tenant_id` 列时自动降级为不过滤（与既有服务同口径）。
"""
from __future__ import annotations

import logging
import uuid
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Mapping, Optional, Sequence

from meta.core.action_constants import CRUD_CREATE, CRUD_UPDATE
from meta.core.models_enums import FieldStorage
from meta.core.tenant_context import current_tenant_id
from meta.core.tenant_sql_guard import (
    apply_tenant_scope,
    has_tenant_column,
    tenant_condition,
)
from meta.core.tenancy import is_tenant_scoped
from meta.core.coercion import now_str

logger = logging.getLogger(__name__)

#: 所有 BO 共有的系统列（允许写入，但不必在 YAML fields 中逐个声明）
SYSTEM_COLUMNS = (
    'id', 'tenant_id', 'created_at', 'updated_at', 'created_by', 'updated_by',
    'uid',
)


class MetaRepositoryError(ValueError):
    """仓储参数 / 元数据解析失败。"""

    def __init__(self, message: str, *, code: str = 'META_REPO_INVALID',
                 field_name: Optional[str] = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.field_name = field_name

    def to_dict(self) -> Dict[str, Any]:
        return {'code': self.code, 'message': self.message,
                'field_name': self.field_name}


def _rows(data_source: Any, sql: str, params: Sequence[Any]) -> List[Dict[str, Any]]:
    """查询统一返回 dict 行；兼容 DataSource.query 与裸连接。"""
    query = getattr(data_source, 'query', None)
    if callable(query):
        return [dict(row) for row in query(sql, list(params))]
    cursor = data_source.execute(sql, list(params))
    columns = [item[0] for item in (cursor.description or [])]
    if not columns:
        return []
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def _load_meta_object(object_id: str):
    from meta.core.yaml_loader import get_meta_object

    meta = get_meta_object(object_id)
    if meta is None:
        raise MetaRepositoryError(
            '未注册的 BO: {0}'.format(object_id), code='META_OBJECT_NOT_FOUND')
    return meta


class MetaRepository:
    """按 BO 元数据读写单张表。"""

    def __init__(self, data_source: Any, object_id: str, *,
                 tenant_id: Optional[int] = None,
                 tenant_column: str = 'tenant_id'):
        self.ds = data_source
        self.object_id = object_id
        self.meta = _load_meta_object(object_id)
        self.table = self.meta.table_name
        self.tenant_column = tenant_column
        self._tenant_id = tenant_id

        # 只允许 STORED 字段参与写入（VIRTUAL / DERIVED / computed 由平台派生）
        self._columns: Dict[str, Any] = {}
        self._field_ids = set()
        for field in self.meta.fields:
            self._field_ids.add(field.id)
            self._columns.setdefault(field.id, field)
            self._columns.setdefault(field.db_column, field)
        self._writable = {
            field.db_column for field in self.meta.fields
            if field.storage == FieldStorage.STORED and not field.computed
        }
        #: 物理列 → 字段 id（审计声明按字段 id 表达，写入按物理列执行）
        self._field_id_by_column = {
            field.db_column: field.id for field in self.meta.fields
        }

    # ------------------------------------------------------------------ 基础
    @staticmethod
    def now() -> str:
        """平台统一时间戳（秒级字符串），与既有服务 `_now()` 同口径。"""
        return now_str()

    @contextmanager
    def transaction(self) -> Iterator['MetaRepository']:
        """复用 data_source 事务；无事务能力时降级为不加事务（不改变行为）。

        [G-E] 服务不再各自写 `begin_transaction()`：DataSource 走 `transaction()`，
        裸 sqlite 连接（单测夹具）用显式 BEGIN / commit / rollback。
        """
        ds = self.ds
        tx = getattr(ds, 'transaction', None)
        if callable(tx):
            if getattr(ds, 'in_transaction', False):
                yield self
            else:
                with tx():
                    yield self
            return

        execute = getattr(ds, 'execute', None)
        commit = getattr(ds, 'commit', None)
        rollback = getattr(ds, 'rollback', None)
        if (callable(execute) and callable(commit) and callable(rollback)
                and not getattr(ds, 'in_transaction', False)):
            try:
                execute('BEGIN')
            except Exception:  # noqa: BLE001 - 驱动不支持显式 BEGIN 时降级
                yield self
                return
            try:
                yield self
                commit()
            except Exception:
                rollback()
                raise
            return

        yield self

    # ------------------------------------------------------------------ 元数据
    def column(self, name: str) -> str:
        """字段 id / 物理列名 → 物理列名；未声明报错。"""
        if name in SYSTEM_COLUMNS:
            return name
        field = self._columns.get(name)
        if field is None:
            raise MetaRepositoryError(
                '{0} 未声明字段: {1}'.format(self.object_id, name),
                code='META_COLUMN_UNDECLARED', field_name=name)
        return field.db_column

    def columns(self) -> List[str]:
        """该表声明的可写物理列（不含系统列）。"""
        return sorted(self._writable)

    # ------------------------------------------------------------------ 读
    def fetch(self, record_id: Any, *, columns: str = '*') -> Optional[Dict[str, Any]]:
        """按主键读取；自动追加租户谓词。"""
        sql = 'SELECT {0} FROM {1} WHERE id = ?'.format(columns, self.table)
        sql, params = self._scope(sql, [record_id])
        rows = _rows(self.ds, sql, params)
        return rows[0] if rows else None

    def query(self, where_sql: str = '', params: Sequence[Any] = (), *,
              columns: str = '*', order_by: Optional[str] = None,
              limit: Optional[int] = None,
              offset: Optional[int] = None) -> List[Dict[str, Any]]:
        """按 WHERE 片段查询；租户谓词由仓储追加。"""
        sql = 'SELECT {0} FROM {1}'.format(columns, self.table)
        if where_sql:
            sql += ' WHERE ' + where_sql
        if order_by:
            sql += ' ORDER BY ' + order_by
        if limit is not None:
            sql += ' LIMIT {0}'.format(int(limit))
        if offset is not None:
            sql += ' OFFSET {0}'.format(int(offset))
        sql, scoped = self._scope(sql, list(params))
        return _rows(self.ds, sql, scoped)

    # ------------------------------------------------------------------ 写
    def insert(self, values: Mapping[str, Any], *,
               audit: bool = True) -> int:
        """插入一行（列白名单 + tenant_id 注入），返回自增主键。

        [P4-5b] 默认按对象 `audit.create.*` 写字段级审计；`audit=False`
        仅供建表 / 迁移 / 种子脚本显式关闭。
        """
        data = self._normalize(values, allow_system=True)
        if self._tenant_enabled() and self.tenant_column not in data:
            data[self.tenant_column] = self._resolve_tenant_id()
        if not data:
            raise MetaRepositoryError(
                '{0} 插入缺少可写字段'.format(self.object_id),
                code='META_INSERT_EMPTY')
        names = list(data)
        sql = 'INSERT INTO {0} ({1}) VALUES ({2})'.format(
            self.table, ', '.join(names), ', '.join('?' for _ in names))
        cursor = self.ds.execute(sql, [data[name] for name in names])
        raw_id = getattr(cursor, 'lastrowid', 0)
        if raw_id in (None, '', 0):
            new_id = data.get('id', 0)
        else:
            try:
                new_id = int(raw_id)
            except (TypeError, ValueError):
                new_id = raw_id
        if audit and new_id:
            self._write_audit(CRUD_CREATE, new_id, None, data)
        return new_id

    def update_allowed(self, record_id: Any,
                       values: Mapping[str, Any], *,
                       audit: bool = True,
                       expected_version: Any = None,
                       version_column: Optional[str] = None) -> bool:
        """按 YAML 声明字段更新一行；未声明列直接报错。

        [P4-5b] 默认按对象 `audit.update.*` 写字段级审计（写前读旧值）。
        [P4-6] 传 `expected_version` + `version_column` 时按行版本 CAS，
        并把版本列自增 1；返回 False 表示版本冲突 / 记录不存在。
        """
        data = self._normalize(values, allow_system=True)
        if not data:
            return False
        old_row = None
        tracking = self._tracking(CRUD_UPDATE) if audit else None
        if tracking is not None and tracking.enabled:
            old_row = self.fetch(record_id)
        cas = version_column is not None and expected_version is not None
        assignments = ', '.join('{0} = ?'.format(name) for name in data)
        if cas:
            assignments += ', {0} = COALESCE({0}, 0) + 1'.format(version_column)
        sql = 'UPDATE {0} SET {1} WHERE id = ?'.format(self.table, assignments)
        params = list(data.values()) + [record_id]
        if cas:
            sql += ' AND {0} = ?'.format(version_column)
            params.append(expected_version)
        condition, extra = tenant_condition(self.table, self.ds,
                                            self._tenant_id)
        if condition:
            sql += ' AND ' + condition
            params.extend(extra)
        cursor = self.ds.execute(sql, params)
        updated = bool(getattr(cursor, 'rowcount', 1))
        if audit and updated:
            self._write_audit(CRUD_UPDATE, record_id, old_row, data, tracking)
        return updated

    def batch_insert(self, rows: Sequence[Mapping[str, Any]], *,
                     audit: bool = True) -> List[int]:
        """在同一事务内批量插入，返回自增主键列表（[G-E]）。

        任何一行失败即回滚整批；审计仍按对象 `audit.create.*` 逐行写入。
        """
        if not rows:
            return []
        ids: List[int] = []
        with self.transaction():
            for row in rows:
                ids.append(self.insert(row, audit=audit))
        return ids

    # ------------------------------------------------------------------ 内部
    def _tracking(self, action: str):
        from meta.core import audit_field_policy

        return audit_field_policy.resolve_tracking(self.meta, action)

    def _write_audit(self, action: str, record_id: Any,
                     old_row: Optional[Mapping[str, Any]],
                     values: Mapping[str, Any], tracking=None) -> None:
        """按 `audit.<action>.*` 写字段级审计；失败只告警（不阻塞业务写）。"""
        try:
            from meta.core import audit_field_policy

            tracking = tracking or self._tracking(action)
            if not tracking.enabled:
                return
            new_values = {self._field_id_by_column.get(key, key): value
                          for key, value in values.items()}
            old_values = {self._field_id_by_column.get(key, key): value
                          for key, value in (old_row or {}).items()}
            changes = audit_field_policy.select_changes(
                tracking, old_values, new_values)
            if not changes:
                return

            from meta.core.datasource import resolve_audit_data_source
            from meta.core.audit_service import AuditService

            service = AuditService(resolve_audit_data_source(self.ds))
            change_set_id = uuid.uuid4().hex
            for field_name, (old_value, new_value) in changes.items():
                service.log(self.object_id, record_id, action,
                            field_name=field_name,
                            old_value=old_value, new_value=new_value,
                            change_set_id=change_set_id)
        except Exception as exc:  # noqa: BLE001 - 审计失败不得回滚业务
            logger.warning('[meta_repo] 字段审计写入失败 %s.%s id=%s: %s',
                           self.object_id, action, record_id, exc)

    def _normalize(self, values: Mapping[str, Any], *,
                   allow_system: bool) -> Dict[str, Any]:
        """键归一为物理列名 + 列白名单校验。"""
        if not isinstance(values, Mapping):
            raise MetaRepositoryError(
                '{0} 写入值必须是映射'.format(self.object_id),
                code='META_VALUES_INVALID')
        data: Dict[str, Any] = {}
        for key, value in values.items():
            name = str(key)
            if name in SYSTEM_COLUMNS:
                if not allow_system:
                    continue
                data[name] = value
                continue
            field = self._columns.get(name)
            if field is None:
                raise MetaRepositoryError(
                    '{0} 未声明字段: {1}'.format(self.object_id, name),
                    code='META_COLUMN_UNDECLARED', field_name=name)
            if field.db_column not in self._writable:
                raise MetaRepositoryError(
                    '{0} 字段不可写（派生 / 计算）: {1}'.format(
                        self.object_id, name),
                    code='META_COLUMN_READONLY', field_name=name)
            data[field.db_column] = value
        return data

    def _tenant_enabled(self) -> bool:
        """表是否参与行级租户隔离且确有 tenant_id 列。"""
        if not is_tenant_scoped(self.table):
            return False
        try:
            return has_tenant_column(self.ds, self.table)
        except Exception:  # noqa: BLE001 - 桩数据源 / 未连接按未迁移处理
            return False

    def _resolve_tenant_id(self) -> int:
        if self._tenant_id is not None:
            return int(self._tenant_id)
        return int(current_tenant_id())

    def _scope(self, sql: str, params: Sequence[Any]):
        return apply_tenant_scope(sql, list(params), self.table,
                                  self._tenant_id, data_source=self.ds)


__all__ = ['MetaRepository', 'MetaRepositoryError', 'SYSTEM_COLUMNS']
