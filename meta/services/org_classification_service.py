# -*- coding: utf-8 -*-
"""[OD-P1 2026-12-18] 组织分类唯一写手（OrgClassificationService）。

依据: docs/specs/spec-org-domain-unification-2026-12-18.md §2.2 / §2.3 / §1.2

职责:
  · orgs.org_kind / orgs.org_subtype 为唯一分类真源，org_type 为只读兼容投影；
  · 写入经 org_domain.validate_org_classification 校验并按配置派生 org_type；
  · 维护 org_functions(function_type='legal_entity') 过渡期投影行与 kind 的双向 parity；
  · 变更后同步 Party 内部表示（不删除原则由镜像服务保证）。
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from meta.core import org_domain, org_function
from meta.core.domain_error import DomainError
from meta.core.tenant_sql_guard import tenant_condition

logger = logging.getLogger(__name__)

CLASSIFICATION_FIELDS = ('org_kind', 'org_subtype', 'org_type')


class OrgClassificationService:
    def __init__(self, ds):
        self.ds = ds

    # ---------- 基础读取 ----------

    def _rows_to_dicts(self, cursor) -> List[Dict[str, Any]]:
        columns = [d[0] for d in cursor.description] if cursor.description else []
        return [dict(zip(columns, row)) for row in cursor.fetchall()]

    def _columns(self, table: str) -> set:
        try:
            cursor = self.ds.execute('PRAGMA table_info({0})'.format(table))
            return {row[1] for row in cursor.fetchall()}
        except Exception:  # noqa: BLE001 - 非 SQLite 适配器回退
            return set()

    def _require_columns(self) -> None:
        cols = self._columns('orgs')
        if cols and not {'org_kind', 'org_subtype'}.issubset(cols):
            raise DomainError(
                'ORG_DOMAIN_CONFIG_INVALID',
                'orgs 缺少 org_kind/org_subtype 列，请先执行 v501 迁移', 500)

    def _get_org_row(self, org_id: int) -> Optional[Dict[str, Any]]:
        _tc, _tp = tenant_condition('orgs', self.ds)
        cursor = self.ds.execute(
            'SELECT * FROM orgs WHERE id = ?{0}'.format(
                ' AND ' + _tc if _tc else ''), [org_id, *_tp])
        rows = self._rows_to_dicts(cursor)
        return rows[0] if rows else None

    def get_functions(self, org_id: int) -> List[str]:
        if not self._table_exists('org_functions'):
            return []
        rows = self.ds.execute(
            'SELECT function_type FROM org_functions WHERE org_id = ?',
            [org_id]).fetchall()
        return [row[0] for row in rows]

    def _table_exists(self, table: str) -> bool:
        try:
            cursor = self.ds.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
                (table,))
            return cursor.fetchone() is not None
        except Exception:  # noqa: BLE001
            try:
                return bool(self.ds.table_exists(table))
            except Exception:
                return False

    # ---------- 查询 ----------

    def get_classification(self, org_id: int) -> Dict[str, Any]:
        self._require_columns()
        row = self._get_org_row(org_id)
        if not row:
            raise DomainError('NOT_FOUND', '组织不存在: %s' % org_id, 404)
        return {
            'org_id': org_id,
            'org_kind': row.get('org_kind'),
            'org_subtype': row.get('org_subtype'),
            'org_type': row.get('org_type'),
            'functions': self.get_functions(org_id),
        }

    # ---------- 写入（唯一入口） ----------

    def classify(self, org_id: int, kind: str, subtype: Optional[str] = None,
                 *, org_type: Optional[str] = None,
                 sync_party: bool = True) -> Dict[str, Any]:
        """设置组织分类并派生兼容投影 org_type；返回最新分类。"""
        self._require_columns()
        normalized = org_domain.validate_org_classification(
            kind, subtype, org_type=org_type, entity_store='org')
        row = self._get_org_row(org_id)
        if not row:
            raise DomainError('NOT_FOUND', '组织不存在: %s' % org_id, 404)
        _tc, _tp = tenant_condition('orgs', self.ds)
        self.ds.execute(
            'UPDATE orgs SET org_kind = ?, org_subtype = ?, org_type = ? '
            'WHERE id = ?{0}'.format(' AND ' + _tc if _tc else ''),
            [normalized['kind'], normalized['subtype'], normalized['org_type'],
             org_id, *_tp])
        self._sync_function_projection(org_id, normalized['kind'])
        if sync_party:
            self._sync_party(org_id)
        return self.get_classification(org_id)

    def set_legal_entity(self, org_id: int, enabled: bool = True) -> Dict[str, Any]:
        if enabled:
            return self.classify(org_id, org_function.LEGAL_ENTITY, 'company')
        return self.classify(org_id, 'operating_unit', 'other')

    def sync_org_type_projection(self, org_id: int) -> Optional[str]:
        """按当前 kind/subtype 重算并写回只读投影 org_type。"""
        self._require_columns()
        row = self._get_org_row(org_id)
        if not row:
            return None
        compat = org_domain.compat_org_type(
            row.get('org_kind'), row.get('org_subtype'))
        _tc, _tp = tenant_condition('orgs', self.ds)
        self.ds.execute(
            'UPDATE orgs SET org_type = ? WHERE id = ?{0}'.format(
                ' AND ' + _tc if _tc else ''),
            [compat, org_id, *_tp])
        return compat

    def _sync_function_projection(self, org_id: int, kind: str) -> None:
        """维护 legal_entity 函数投影行与 kind 的双向 parity。"""
        if not self._table_exists('org_functions'):
            return
        funcs = self.get_functions(org_id)
        has_projection = org_function.LEGAL_ENTITY in funcs
        if kind == org_function.LEGAL_ENTITY:
            if not has_projection:
                self.ds.execute(
                    'INSERT OR IGNORE INTO org_functions '
                    '(org_id, function_type, is_primary) VALUES (?, ?, 0)',
                    [org_id, org_function.LEGAL_ENTITY])
        elif has_projection:
            self.ds.execute(
                'DELETE FROM org_functions WHERE org_id = ? AND function_type = ?',
                [org_id, org_function.LEGAL_ENTITY])

    def _sync_party(self, org_id: int) -> None:
        try:
            from meta.services.org_party_mirror_service import OrgPartyMirrorService
            OrgPartyMirrorService(self.ds).sync_party_for_org(org_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                '[OrgClassification] party 同步失败 org#%s: %s', org_id, exc)

    # ---------- 守卫/校验 ----------

    def assert_projection_parity(self, org_id: int) -> None:
        info = self.get_classification(org_id)
        kind = info.get('org_kind')
        has_fn = org_function.LEGAL_ENTITY in (info.get('functions') or [])
        if (kind == org_function.LEGAL_ENTITY) != has_fn:
            raise DomainError(
                'ORG_FUNCTION_PARITY_CONFLICT',
                'org#%s kind=%r 与 legal_entity 职能投影不一致' % (org_id, kind), 422)
