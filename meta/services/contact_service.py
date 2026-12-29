# -*- coding: utf-8 -*-
"""[2026-12-04] 联系人服务（spec-crm-platform §4.4 / §14.4 / P0-08）。

职责:
  1. 主联系人唯一守卫 —— 同一 party_relation 至多一个 is_primary=1。
     数据库无法用部分唯一索引表达（SQLite），故由本模块守卫：
       - 新建 / 更新 is_primary=1 时校验；
       - 线索转化建首个联系人时同样走这里。
  2. 供线索转化复用的 create_contact（取号 CONTACT_NO + 事务内插入）。

归属: L2 主数据（客商共用），不属于 crm_ 私有对象。
"""
import logging
from datetime import datetime
from typing import Any, Dict, Optional

from meta.core.tenant_sql_guard import apply_tenant_scope

logger = logging.getLogger(__name__)

#: 同一客商关系已存在主联系人（spec §14.4）
CODE_PRIMARY_CONFLICT = 'CONTACT_PRIMARY_CONFLICT'
#: 客商关系缺失（建联系人必须挂关系）
CODE_RELATION_REQUIRED = 'CONTACT_RELATION_REQUIRED'


class ContactError(ValueError):
    """联系人领域错误（code 供 API / 测试断言）。"""

    def __init__(self, code: str, message: str, *,
                 field_name: Optional[str] = None,
                 rule: Optional[str] = None):
        self.code = code
        self.field_name = field_name
        self.rule = rule or code
        super().__init__('{0}: {1}'.format(code, message))


def ensure_single_primary(ds, party_relation_id: int,
                          contact_id: Optional[int] = None) -> None:
    """同 party_relation 仅一个 is_primary=1；冲突→CONTACT_PRIMARY_CONFLICT。

    contact_id 为当前正在写入的联系人（更新场景排除自身）。
    """
    if not party_relation_id:
        raise ContactError(CODE_RELATION_REQUIRED, '联系人必须归属一个客商关系',
                           field_name='party_relation_id')

    sql = ('SELECT id FROM contacts WHERE is_primary = 1 '
           'AND party_relation_id = ?')
    params: list = [party_relation_id]
    if contact_id is not None:
        sql += ' AND id <> ?'
        params.append(contact_id)
    sql += ' LIMIT 1'
    sql, params = apply_tenant_scope(sql, params, 'contacts', data_source=ds)
    row = ds.execute(sql, params).fetchone()
    if row:
        raise ContactError(
            CODE_PRIMARY_CONFLICT,
            '该客商关系已存在主联系人（id={0}），请先取消其主联系人标记'.format(row[0]),
            field_name='is_primary')


def _now() -> str:
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _today() -> str:
    return datetime.now().strftime('%Y-%m-%d')


def _scoped_row(ds, sql: str, params: list, table: str):
    sql, params = apply_tenant_scope(sql, params, table, data_source=ds)
    return ds.execute(sql, params).fetchone()


def sync_person_contact(ds, contact_id: Any,
                        today: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """联系人保存后单向同步自然人主联系方式到 person_contacts（D-SS-2）。

    仅当 party_id 指向自然人（parties.party_type='person'）时生效；
    已有同类型主记录 → 更新 value / effective_start_date=today / is_verified=0；
    无主记录 → 插入 is_primary=1、is_verified=0。组织联系人直接跳过。
    """
    if contact_id in (None, ''):
        return None
    contact = _scoped_row(
        ds, 'SELECT id, party_id, mobile, email, tenant_id FROM contacts WHERE id = ?',
        [contact_id], 'contacts')
    if not contact:
        return None
    party_id = contact[1]
    if party_id in (None, ''):
        return None
    party = _scoped_row(
        ds, 'SELECT id, party_type FROM parties WHERE id = ?',
        [party_id], 'parties')
    if not party or (party[1] or '') != 'person':
        return None

    effective_date = today or _today()
    tenant_id = contact[4] if len(contact) > 4 and contact[4] is not None else 1
    synced: Dict[str, Any] = {}
    for contact_type, raw in (('mobile', contact[2]), ('email', contact[3])):
        value = str(raw or '').strip()
        if not value:
            continue
        existing = _scoped_row(
            ds,
            'SELECT id FROM person_contacts WHERE person_id = ? '
            'AND contact_type = ? AND is_primary = 1 ORDER BY id LIMIT 1',
            [party_id, contact_type], 'person_contacts')
        if existing:
            ds.update('person_contacts', existing[0], {
                'value': value,
                'effective_start_date': effective_date,
                'is_verified': 0,
                'updated_at': _now(),
            })
            synced[contact_type] = {
                'id': existing[0], 'action': 'updated', 'value': value}
            continue
        new_id = ds.insert('person_contacts', {
            'person_id': party_id,
            'contact_type': contact_type,
            'value': value,
            'is_primary': 1,
            'is_verified': 0,
            'effective_start_date': effective_date,
            'tenant_id': tenant_id,
            'created_at': _now(),
            'updated_at': _now(),
        })
        synced[contact_type] = {
            'id': new_id, 'action': 'inserted', 'value': value}
    return synced


class ContactService:
    """联系人写服务（action_runtime / 转化内部复用）。"""

    def __init__(self, data_source):
        self.ds = data_source

    # ---- 主联系人守卫 ----
    def assert_single_primary(self, party_relation_id: int,
                              contact_id: Optional[int] = None) -> None:
        ensure_single_primary(self.ds, party_relation_id, contact_id)

    # ---- 创建（线索转化复用；调用方负责事务边界） ----
    def create_contact(self, payload: Dict[str, Any],
                       actor: Optional[str] = None) -> Dict[str, Any]:
        """在调用方事务内创建联系人并返回 {'id', 'contact_no', ...}。

        取号必须在插入前完成；编号生成器读取 created_at，故此处先补齐时间。
        """
        data = dict(payload or {})
        data.setdefault('created_at', _now())
        if actor and not data.get('created_by'):
            data['created_by'] = actor
        if data.get('is_primary'):
            self.assert_single_primary(data.get('party_relation_id'))

        if not data.get('contact_no'):
            from meta.services.document_number_service import (
                DocumentNumberService, DocumentNumberError,
            )
            number = DocumentNumberService(self.ds).allocate_for(
                'contact', data, required=True)
            if not number:
                raise ContactError('CONTACT_NO_REQUIRED', '联系人编号生成失败',
                                   field_name='contact_no')
            data['contact_no'] = number

        data.pop('id', None)
        try:
            contact_id = self.ds.insert('contacts', data)
        except Exception as exc:  # noqa: BLE001 - 唯一索引冲突等落为领域错误
            raise ContactError(
                'CONTACT_CREATE_FAILED',
                '联系人创建失败: {0}'.format(exc),
            ) from exc
        self.sync_person_contact(contact_id)
        result = dict(data)
        result['id'] = contact_id
        return result

    # ---- 自然人联系方式单向同步（D-SS-2） ----
    def sync_person_contact(self, contact_id: Any,
                            today: Optional[str] = None) -> Optional[Dict[str, Any]]:
        return sync_person_contact(self.ds, contact_id, today=today)