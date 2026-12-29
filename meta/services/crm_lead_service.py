# -*- coding: utf-8 -*-
"""[2026-12-04] CRM 线索服务（spec-crm-platform §5.2 / §14.3 P0-03 / P0-09）。

职责:
  1. 线索 7 态状态迁移（assign / start_follow / qualify / disqualify /
     recycle / reopen / convert）—— 声明在 crm_lead.yaml transitions，
     本服务负责带事务的领域守卫与副作用。
  2. convert（转化）事务化流程：
       幂等检查 → 客户（查重 / 复用 / 新建）→ 联系人（复用 / 新建）
       → 可选商机 → 回写 converted_* → 状态迁移。

纪律:
  - leads 表无 updated_at 列 ⇒ apply_state 一律 updated_at_column=None；
  - 编号统一走 DocumentNumberService（YAML numbering.no_field）；
  - 不重造客户 / 联系人主体（parties / party_relations / customer_accounts）；
  - 领域错误带 code，service_action 会自动把它透传为失败信封。
"""
import logging
from datetime import datetime
from typing import Any, Dict, Mapping, Optional

from meta.core.state_action import apply_state
from meta.core.tenant_sql_guard import apply_tenant_scope

logger = logging.getLogger(__name__)

TABLE = 'crm_leads'
OBJECT_TYPE = 'crm_lead'

#: 已转化（幂等键命中，spec §5.2）
CODE_ALREADY_CONVERTED = 'CRM_LEAD_ALREADY_CONVERTED'
#: 线索不存在
CODE_NOT_FOUND = 'CRM_LEAD_NOT_FOUND'
#: 只有 qualified 才能转化
CODE_STATE_INVALID = 'CRM_LEAD_STATE_INVALID'
#: 缺少我方主体（新建客户时 party1_id 无法解析）
CODE_OUR_PARTY_MISSING = 'CRM_LEAD_OUR_PARTY_MISSING'
#: 状态迁移不被允许
CODE_TRANSITION_DENIED = 'CRM_LEAD_TRANSITION_DENIED'
#: 客户 / 联系人关联无效
CODE_REF_INVALID = 'CRM_LEAD_REF_INVALID'


class CrmLeadError(ValueError):
    """线索领域错误。"""

    def __init__(self, code: str, message: str, *,
                 field_name: Optional[str] = None,
                 rule: Optional[str] = None):
        self.code = code
        self.field_name = field_name
        self.rule = rule or code
        super().__init__('{0}: {1}'.format(code, message))


def _now() -> str:
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


class CrmLeadService:
    """线索写服务（action_runtime service 目标）。"""

    def __init__(self, data_source):
        self.ds = data_source

    # ------------------------------------------------------------------ 基础
    def _fetch_lead(self, lead_id: Any) -> Dict[str, Any]:
        if lead_id in (None, ''):
            raise CrmLeadError(CODE_NOT_FOUND, '缺少线索 ID', field_name='id')
        sql = 'SELECT * FROM {0} WHERE id = ?'.format(TABLE)  # noqa: S608
        params = [lead_id]
        sql, params = apply_tenant_scope(sql, params, TABLE, data_source=self.ds)
        rows = self.ds.query(sql, params)
        if not rows:
            raise CrmLeadError(CODE_NOT_FOUND, '线索 {0} 不存在'.format(lead_id),
                               field_name='id')
        return dict(rows[0])

    def _apply(self, lead_id: Any, action: str, *,
               extra_fields: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """执行一次线索状态迁移（统一关闭 updated_at 写入）。"""
        from meta.core.transition_service import TransitionConflict

        try:
            return apply_state(
                self.ds, OBJECT_TYPE, TABLE, action, lead_id,
                extra_fields=extra_fields,
                updated_at_column=None,
            )
        except TransitionConflict as exc:
            code = getattr(exc, 'code', '') or ''
            raise CrmLeadError(
                CODE_TRANSITION_DENIED,
                '线索动作 {0} 不允许：{1}'.format(action, exc),
                rule=code or CODE_TRANSITION_DENIED,
            ) from exc

    # ---------------------------------------------------------- 状态动作
    def assign(self, lead_id: Any = None, actor: Any = None,
               owner_user_id: Any = None, pool_status: Any = None) -> Dict[str, Any]:
        extra: Dict[str, Any] = {}
        if owner_user_id not in (None, ''):
            extra['owner_user_id'] = owner_user_id
            # 分配即离开公海：未显式指定时默认转为私有池（公海 = owner 空 + public）
            extra['pool_status'] = pool_status or 'private'
        elif pool_status:
            extra['pool_status'] = pool_status
        if actor:
            extra.setdefault('updated_by', actor)
        return self._apply(lead_id, 'assign', extra_fields=extra or None)

    def start_follow(self, lead_id: Any = None, actor: Any = None) -> Dict[str, Any]:
        extra = {'updated_by': actor} if actor else None
        return self._apply(lead_id, 'start_follow', extra_fields=extra)

    def qualify(self, lead_id: Any = None, actor: Any = None) -> Dict[str, Any]:
        extra = {'updated_by': actor} if actor else None
        return self._apply(lead_id, 'qualify', extra_fields=extra)

    def disqualify(self, lead_id: Any = None, actor: Any = None,
                   reason: Any = None) -> Dict[str, Any]:
        extra = {'updated_by': actor} if actor else None
        from meta.core.transition_service import TransitionConflict
        try:
            return apply_state(
                self.ds, OBJECT_TYPE, TABLE, 'disqualify', lead_id,
                extra_fields=extra, reason_code=reason, updated_at_column=None,
            )
        except TransitionConflict as exc:
            raise CrmLeadError(
                CODE_TRANSITION_DENIED,
                '线索关闭不允许：{0}'.format(exc),
                rule=getattr(exc, 'code', '') or CODE_TRANSITION_DENIED,
            ) from exc

    def recycle(self, lead_id: Any = None, actor: Any = None) -> Dict[str, Any]:
        # 公海回收规则（spec §5.2）：① owner 置空 ② pool_status = public
        extra: Dict[str, Any] = {'pool_status': 'public', 'owner_user_id': None}
        if actor:
            extra['updated_by'] = actor
        return self._apply(lead_id, 'recycle', extra_fields=extra)

    def reopen(self, lead_id: Any = None, actor: Any = None) -> Dict[str, Any]:
        extra: Dict[str, Any] = {'pool_status': 'private'}
        if actor:
            extra['updated_by'] = actor
        return self._apply(lead_id, 'reopen', extra_fields=extra)

    def convert(self, lead_id: Any = None, actor: Any = None,
                **kwargs) -> Dict[str, Any]:
        """action_runtime 入口：扁平 kwargs 组装 payload 后委托 convert_lead。"""
        payload = {key: value for key, value in kwargs.items()
                   if value not in (None, '')}
        if actor:
            payload.setdefault('actor', actor)
        return self.convert_lead(lead_id, payload=payload, actor=actor)

    # ---------------------------------------------------------------- 转化
    def convert_lead(self, lead_id: Any = None, payload: Optional[Mapping] = None,
                     actor: Any = None) -> Dict[str, Any]:
        """线索转化（幂等；取号在事务外，写入整段一个事务内完成）。"""
        payload = dict(payload or {})
        lead = self._fetch_lead(lead_id)

        # 幂等：converted_* 任一已存在即视为已转化，返回首次结果
        if any(lead.get(key) for key in
               ('converted_account_id', 'converted_contact_id',
                'converted_opportunity_id')):
            return {
                'already_converted': True,
                'lead_id': lead['id'],
                'account_id': lead.get('converted_account_id'),
                'contact_id': lead.get('converted_contact_id'),
                'opportunity_id': lead.get('converted_opportunity_id'),
            }

        if lead.get('status') != 'qualified':
            raise CrmLeadError(
                CODE_STATE_INVALID,
                '线索状态为 {0}，只有 qualified 可以转化'.format(lead.get('status')),
                field_name='status')

        # 取号必须在事务外：编号引擎 / 编号门面内部会显式 commit，
        # 放在 transaction() 内会提前提交外层事务，后续步骤失败就无法整体回滚
        # （spec §10 ① 任一步失败全部回滚）。
        numbers = self._preallocate_numbers(lead, payload)

        with self.ds.transaction():
            account = self._resolve_account(lead, payload, numbers)
            contact = self._resolve_contact(lead, payload, account, numbers)
            opportunity = None
            if payload.get('create_opportunity'):
                opportunity = self._create_opportunity(
                    lead, payload, account, contact, numbers)

            extra: Dict[str, Any] = {
                'converted_account_id': account['id'],
                'converted_contact_id': contact['id'],
            }
            if opportunity:
                extra['converted_opportunity_id'] = opportunity['id']
            if actor:
                extra['updated_by'] = actor

            self._apply(lead['id'], 'convert', extra_fields=extra)

        return {
            'already_converted': False,
            'lead_id': lead['id'],
            'account_id': account['id'],
            'contact_id': contact['id'],
            'opportunity_id': opportunity['id'] if opportunity else None,
        }

    # ---- 转化子步骤 ----
    def _preallocate_numbers(self, lead: Mapping, payload: Mapping) -> Dict[str, Any]:
        """事务外预取转化需要的全部编号。

        NumberSequenceEngine / 编号门面内部会显式 commit，若在 transaction() 内
        取号会提前提交外层事务，后续步骤失败将留下半成品（spec §10 ①）。
        """
        numbers: Dict[str, Any] = {}

        account_id = payload.get('account_id')
        if not account_id:
            account_name = (payload.get('account_name')
                            or lead.get('name') or '').strip()
            if account_name:
                sql = 'SELECT id FROM customer_accounts WHERE name = ?'
                sql, params = apply_tenant_scope(
                    sql, [account_name], 'customer_accounts', data_source=self.ds)
                if not self.ds.query(sql, params):
                    from meta.services.org_party_mirror_service import (
                        OrgPartyMirrorService,
                    )
                    numbers['party_code'] = (
                        OrgPartyMirrorService(self.ds)._generate_party_code())

        if not payload.get('contact_id'):
            from meta.services.document_number_service import (
                DocumentNumberService,
            )
            contact_no = DocumentNumberService(self.ds).allocate_for(
                'contact', {'created_at': _now()}, required=True)
            if not contact_no:
                raise CrmLeadError('CONTACT_NO_REQUIRED', '联系人编号生成失败',
                                   field_name='contact_no')
            numbers['contact_no'] = contact_no

        if payload.get('create_opportunity'):
            from meta.services.document_number_service import (
                DocumentNumberService,
            )
            opp_no = DocumentNumberService(self.ds).allocate_for(
                'crm_opportunity', {'created_at': _now()}, required=True)
            if not opp_no:
                raise CrmLeadError('CRM_OPP_NO_REQUIRED', '商机编号生成失败',
                                   field_name='opp_no')
            numbers['opp_no'] = opp_no
        return numbers

    def _resolve_our_party(self, lead: Mapping, payload: Mapping) -> int:
        party_id = payload.get('party1_id')
        if party_id:
            return int(party_id)
        sql = ("SELECT p.id FROM parties p "
               "WHERE p.source = 'org' AND p.party_type = 'organization'")
        params: list = []
        org_id = payload.get('org_id') or lead.get('org_id')
        if org_id:
            sql += ' AND p.org_id = ?'
            params.append(org_id)
        sql += ' ORDER BY p.id LIMIT 1'
        sql, params = apply_tenant_scope(sql, params, 'parties', data_source=self.ds)
        row = self.ds.execute(sql, params).fetchone()
        if row:
            return int(row[0])
        if org_id:
            # 指定组织暂无内部表示 → 退回任意我方主体（单法人库常见）
            return self._resolve_our_party(lead, {'org_id': None})
        raise CrmLeadError(
            CODE_OUR_PARTY_MISSING,
            '库中缺少我方主体（parties.source=org），无法新建客户；'
            '请先在组织管理同步内部主体或直接传入已有客户',
            field_name='account_id')

    def _resolve_account(self, lead: Mapping, payload: Mapping,
                         numbers: Optional[Mapping] = None) -> Dict[str, Any]:
        account_id = payload.get('account_id')
        if account_id:
            sql = 'SELECT * FROM customer_accounts WHERE id = ?'
            sql, params = apply_tenant_scope(
                sql, [account_id], 'customer_accounts', data_source=self.ds)
            rows = self.ds.query(sql, params)
            if not rows:
                raise CrmLeadError(
                    CODE_REF_INVALID,
                    '客户 {0} 不存在'.format(account_id), field_name='account_id')
            return dict(rows[0])

        account_name = (payload.get('account_name') or lead.get('name') or '').strip()
        if not account_name:
            raise CrmLeadError(CODE_REF_INVALID, '新建客户缺少名称',
                               field_name='account_name')

        # 查重：同名客户直接复用（spec §5.2 查重优先）
        sql = 'SELECT * FROM customer_accounts WHERE name = ?'
        sql, params = apply_tenant_scope(
            sql, [account_name], 'customer_accounts', data_source=self.ds)
        rows = self.ds.query(sql, params)
        if rows:
            return dict(rows[0])

        party1_id = self._resolve_our_party(lead, payload)
        party_code = (numbers or {}).get('party_code')
        if not party_code:
            # 兜底：直接调用（非 convert_lead 路径）时才在事务内取号
            from meta.services.org_party_mirror_service import (
                OrgPartyMirrorService,
            )
            party_code = OrgPartyMirrorService(self.ds)._generate_party_code()
        party2_id = self.ds.insert('parties', {
            'code': party_code,
            'name': account_name,
            'party_type': 'organization',
            'status': 'active',
        })
        relation_id = self.ds.insert('party_relations', {
            'party1_id': party1_id,
            'party2_id': party2_id,
            'role': 'customer',
            'internal_mark': 'external',
            'le_org_id': payload.get('le_org_id') or lead.get('org_id'),
            'status': 'active',
        })
        account_id = self.ds.insert('customer_accounts', {
            'relation_id': relation_id,
            'name': account_name,
            'created_at': _now(),
        })
        return {'id': account_id, 'relation_id': relation_id, 'name': account_name}

    def _resolve_contact(self, lead: Mapping, payload: Mapping,
                         account: Mapping,
                         numbers: Optional[Mapping] = None) -> Dict[str, Any]:
        relation_id = account.get('relation_id')
        if relation_id is None:
            # 复用已有客户时补读关系
            rows = self.ds.query(
                'SELECT relation_id FROM customer_accounts WHERE id = ?',
                [account['id']])
            relation_id = rows[0]['relation_id'] if rows else None
        if relation_id is None:
            raise CrmLeadError(CODE_REF_INVALID, '客户缺少客商关系',
                               field_name='account_id')

        contact_id = payload.get('contact_id')
        if contact_id:
            rows = self.ds.query(
                'SELECT * FROM contacts WHERE id = ? AND party_relation_id = ?',
                [contact_id, relation_id])
            if not rows:
                raise CrmLeadError(
                    CODE_REF_INVALID,
                    '联系人 {0} 不存在或不属于该客户'.format(contact_id),
                    field_name='contact_id')
            return dict(rows[0])

        from meta.services.contact_service import ContactService

        existing_primary = self.ds.execute(
            'SELECT id FROM contacts WHERE party_relation_id = ? AND is_primary = 1 '
            'LIMIT 1', (relation_id,)).fetchone()
        contact_name = (payload.get('contact_name') or lead.get('contact_name')
                        or lead.get('name') or '')
        if not contact_name:
            raise CrmLeadError(CODE_REF_INVALID, '新建联系人缺少姓名',
                               field_name='contact_name')
        contact_payload: Dict[str, Any] = {
            'party_relation_id': relation_id,
            'name': contact_name,
            'mobile': payload.get('mobile') or lead.get('mobile'),
            'email': payload.get('email') or lead.get('email'),
            'title': payload.get('contact_title'),
            'is_primary': not bool(existing_primary),
        }
        contact_no = (numbers or {}).get('contact_no')
        if contact_no:
            contact_payload['contact_no'] = contact_no
        created = ContactService(self.ds).create_contact(
            contact_payload, actor=payload.get('actor'))
        return created

    def _create_opportunity(self, lead: Mapping, payload: Mapping,
                            account: Mapping, contact: Mapping,
                            numbers: Optional[Mapping] = None) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            'name': payload.get('opportunity_name') or lead.get('name'),
            'account_id': account['id'],
            'primary_contact_id': contact.get('id'),
            'stage': 'qualify',
            'amount': payload.get('amount', lead.get('estimated_amount')),
            'currency_id': payload.get('currency_id') or lead.get('currency_id'),
            'expected_close_date': payload.get('expected_close_date'),
            'source_lead_id': lead['id'],
            'owner_user_id': payload.get('owner_user_id') or lead.get('owner_user_id'),
            'org_id': payload.get('org_id') or lead.get('org_id'),
            'status': 'open',
            'created_at': _now(),
        }
        opp_no = (numbers or {}).get('opp_no')
        if not opp_no:
            # 兜底：直接调用（非 convert_lead 路径）时才在事务内取号
            from meta.services.document_number_service import (
                DocumentNumberService,
            )
            opp_no = DocumentNumberService(self.ds).allocate_for(
                'crm_opportunity', data, required=True)
            if not opp_no:
                raise CrmLeadError('CRM_OPP_NO_REQUIRED', '商机编号生成失败',
                                   field_name='opp_no')
        data['opp_no'] = opp_no
        opp_id = self.ds.insert('crm_opportunities', data)
        result = dict(data)
        result['id'] = opp_id
        return result


# ---------------------------------------------------------------- 便捷函数
def convert_lead(ds, lead_id: Any, payload: Optional[Mapping] = None,
                 actor: Any = None) -> Dict[str, Any]:
    """模块级转化入口（测试 / 脚本复用）。"""
    return CrmLeadService(ds).convert_lead(lead_id, payload=payload, actor=actor)