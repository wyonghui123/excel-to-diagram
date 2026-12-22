# -*- coding: utf-8 -*-
"""客商角色档案（customer_account / vendor_account）关系校验与孤儿巡检。

FR-005：``relation_id`` 不建 DB 外键，改为「应用层存在性校验 + 定时孤儿检测」。
- 写入前校验：:class:`PartyAccountService.assert_relation_role`（由拦截器调用）；
- 定时巡检：:class:`PartyAccountOrphanCheckHandler`（MaintenanceScheduler 作业）。
"""

import logging
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

#: 档案对象 → 要求的 party_relation.role
ACCOUNT_RELATION_ROLES = {
    'customer_account': 'customer',
    'vendor_account': 'vendor',
}

#: 巡检范围（表名, 期望角色）
ACCOUNT_TABLES = (
    ('customer_accounts', 'customer'),
    ('vendor_accounts', 'vendor'),
)


class RelationReferenceError(Exception):
    """relation_id 缺失、指向不存在的 party_relation，或角色不匹配。"""


class PartyAccountService:
    """客商档案的关系引用校验 / 孤儿检测。"""

    def __init__(self, data_source):
        self.ds = data_source

    def assert_relation_role(self, relation_id: Any,
                             expected_role: str) -> Dict[str, Any]:
        """校验 relation_id 存在且角色匹配；返回关系行。"""
        if relation_id in (None, ''):
            raise RelationReferenceError('relation_id 必填')
        # party_relations 为双主体模型：party1_id=我方组织，party2_id=对方 party；
        # 真源 schema 无 party_id 列，禁止再查询不存在的列。
        rows = self.ds.query(
            'SELECT id, role, party1_id, party2_id, le_org_id '
            'FROM party_relations WHERE id = ?',
            [relation_id])
        if not rows:
            raise RelationReferenceError('relation_id=%s 不存在' % relation_id)
        row = rows[0]
        if expected_role and row.get('role') != expected_role:
            raise RelationReferenceError(
                'relation_id=%s 的角色为 %s，期望 %s' % (
                    relation_id, row.get('role'), expected_role))
        return row

    def find_orphans(self, limit: int = 2000) -> List[Dict[str, Any]]:
        """返回 relation_id 失效（缺失 / 角色不符）的档案行。"""
        from meta.core.tenant_sql_guard import tenant_condition
        r_clause, r_params = tenant_condition(
            'party_relations', self.ds, column_prefix='r.')
        on_clause = 'ON r.id = a.relation_id'
        if r_clause:
            on_clause += ' AND ' + r_clause
        orphans: List[Dict[str, Any]] = []
        for table, role in ACCOUNT_TABLES:
            try:
                sql = (
                    f'SELECT a.id, a.relation_id, r.role AS relation_role '
                    f'FROM {table} a LEFT JOIN party_relations r {on_clause} '
                    f'WHERE a.relation_id IS NULL OR r.id IS NULL '
                    f'OR r.role != ? LIMIT ?'
                )
                rows = self.ds.query(
                    sql, list(r_params) + [role, int(limit)])
            except Exception:  # noqa: BLE001 - 表尚未部署时跳过
                continue
            for row in rows:
                reason = ('missing' if row.get('relation_role') is None
                          else 'role_mismatch')
                orphans.append({
                    'table': table,
                    'id': row.get('id'),
                    'relation_id': row.get('relation_id'),
                    'reason': reason,
                })
        return orphans


class PartyAccountOrphanCheckHandler:
    """MaintenanceScheduler 作业处理器：客商档案孤儿巡检。"""

    def __init__(self, data_source=None, limit: int = 2000):
        self.data_source = data_source
        self.limit = limit

    def execute(self, params: Optional[dict] = None,
                context: Optional[dict] = None) -> Dict[str, Any]:
        params = params or {}
        context = context or {}
        ds = self.data_source or context.get('data_source')
        if ds is None:
            from meta.core.datasource import get_platform_data_source
            ds = get_platform_data_source()

        service = PartyAccountService(ds)
        orphans = service.find_orphans(limit=int(params.get('limit') or self.limit))
        message = '客商档案孤儿检测：发现 %d 条失效 relation_id' % len(orphans)
        if orphans:
            logger.warning('[party_account_orphan] %s', message)
        else:
            logger.info('[party_account_orphan] %s', message)
        return {
            'success': not orphans,
            'orphan_count': len(orphans),
            'orphans': orphans,
            'message': message,
        }