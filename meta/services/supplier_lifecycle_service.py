# -*- coding: utf-8 -*-
"""供应商生命周期动作服务（party_relation.lifecycle_stage）。

Spec: docs/superpowers/specs/2026-12-05-supplier-lifecycle-spec.md

口径：
- 阶段真源 = ``party_relations.lifecycle_stage``（仅 role='vendor'）；
- ``status`` 是派生投影：qualified → active，其余 → inactive；
- 迁移合法性由 YAML ``transitions``（state_field=lifecycle_stage）声明，
  本服务只做编排：前置校验 → apply_state → 同步投影 / 审计字段；
- 黑名单是 party 级：同一对手（party2_id）在各法人下的供应商关系一并受限。

本服务由 ``action_runtime`` 调用（service 方法），不经过通用 CRUD，
因此不会被 ``SupplierLifecycleGuardInterceptor`` 拦截。
"""

import logging
from datetime import date, datetime, timedelta
from typing import Any, Dict, Optional

from meta.core.state_action import apply_state
from meta.core.transition_service import TransitionConflict, TransitionService

logger = logging.getLogger(__name__)

OBJECT_TYPE = 'party_relation'
TABLE = 'party_relations'
STAGE_COLUMN = 'lifecycle_stage'
STATUS_COLUMN = 'status'

#: 迁移后 stage → 派生的 status 投影
STAGE_TO_STATUS = {
    'qualified': 'active',
    'temporary': 'active',
}

#: 必填原因的迁移
REASON_REQUIRED_ACTIONS = frozenset(
    ('suspend', 'blacklist', 'exit', 'reapply',
     'grant_temporary', 'renew_temporary', 'revoke_temporary'))

#: 错误码（action_runtime 直接把 code 回传给前端）
ERROR_RELATION_NOT_FOUND = 'SUPPLIER_LIFECYCLE_RELATION_NOT_FOUND'
ERROR_VENDOR_ONLY = 'SUPPLIER_LIFECYCLE_VENDOR_ONLY'
ERROR_REASON_REQUIRED = 'SUPPLIER_LIFECYCLE_REASON_REQUIRED'
ERROR_TRANSITION_INVALID = 'SUPPLIER_LIFECYCLE_TRANSITION_INVALID'
ERROR_HAS_OPEN_COMMITMENTS = 'SUPPLIER_HAS_OPEN_COMMITMENTS'
ERROR_HAS_UNSETTLED = 'SUPPLIER_HAS_UNSETTLED_DOCUMENTS'
ERROR_ONBOARDING_REQUIRED = 'SUPPLIER_ONBOARDING_REQUIRED'
ERROR_BLACKLISTED = 'SUPPLIER_BLACKLISTED'
ERROR_TEMPORARY_VALIDITY_INVALID = 'SUPPLIER_TEMPORARY_VALIDITY_INVALID'
ERROR_QUALIFICATION_DECISION_INVALID = 'SUPPLIER_QUALIFICATION_DECISION_INVALID'

#: 视为「已关闭、不构成在途承诺」的单据状态（FR-P0-08）
CLOSED_PO_STATUSES = ('draft', 'closed', 'cancelled')
CLOSED_CONTRACT_STATUSES = ('draft', 'closed', 'terminated')


class SupplierLifecycleError(Exception):
    """生命周期动作失败（携带稳定错误码）。"""

    def __init__(self, code: str, message: str, *, field_name: str = ''):
        super().__init__(message)
        self.code = code
        self.message = message
        self.field_name = field_name


def _truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if value in (None, ''):
        return False
    return str(value).strip().lower() in ('1', 'true', 'yes', 'on')


class SupplierLifecycleService:
    """七个生命周期动作的编排实现。"""

    def __init__(self, data_source):
        self.ds = data_source
        self._transitions = TransitionService(
            data_source, OBJECT_TYPE, TABLE,
            status_column=STAGE_COLUMN, updated_at_column=None)

    # ── 动作入口（action_runtime 按方法名调用）──

    def approve_registration(self, relation_id, actor=None, reason=None,
                             reason_code=None):
        return self._apply('approve_registration', relation_id, actor=actor,
                           reason=reason, reason_code=reason_code)

    def qualify(self, relation_id, actor=None, reason=None, reason_code=None,
                qualification_decision=None, qualification_valid_to=None,
                qualification_category_id=None, qualification_org_id=None,
                qualification_site_id=None, qualification_conditions=None):
        """准入通过（prospective/temporary → qualified），并产出资格结论。

        结论默认 decision=qualified、valid_from=今日、valid_to=必需证书最早
        失效日；显式传 not_qualified 会被稳定错误码拒绝（D-SS-1 = A）。
        """
        options = {
            'qualification_decision': qualification_decision,
            'qualification_valid_to': qualification_valid_to,
            'qualification_category_id': qualification_category_id,
            'qualification_org_id': qualification_org_id,
            'qualification_site_id': qualification_site_id,
            'qualification_conditions': qualification_conditions,
        }
        return self._apply('qualify', relation_id, actor=actor,
                           reason=reason, reason_code=reason_code,
                           qualification_options=options)

    def suspend(self, relation_id, actor=None, reason=None, reason_code=None,
                force=None):
        return self._apply('suspend', relation_id, actor=actor,
                           reason=reason, reason_code=reason_code, force=force)

    def resume(self, relation_id, actor=None, reason=None, reason_code=None):
        """suspended → 恢复：按临时有效期选择目标阶段。

        suspended 保留临时有效期 ⇒ 恢复时若仍在有效期内回 temporary，
        已过期则回 prospective；无临时日期按普通 resume 处理。
        """
        row = self._load_relation(relation_id)
        valid_to = self._parse_date(row.get('temporary_valid_to'))
        if row.get('temporary_valid_from') or valid_to is not None:
            action = ('resume_temporary'
                      if valid_to is not None and valid_to >= date.today()
                      else 'resume_expired')
        else:
            action = 'resume'
        return self._apply(action, relation_id, actor=actor,
                           reason=reason, reason_code=reason_code)

    def blacklist(self, relation_id, actor=None, reason=None, reason_code=None):
        return self._apply('blacklist', relation_id, actor=actor,
                           reason=reason, reason_code=reason_code)

    def exit(self, relation_id, actor=None, reason=None, reason_code=None,
             force=None):
        return self._apply('exit', relation_id, actor=actor,
                           reason=reason, reason_code=reason_code, force=force)

    def reapply(self, relation_id, actor=None, reason=None, reason_code=None):
        return self._apply('reapply', relation_id, actor=actor,
                           reason=reason, reason_code=reason_code)

    # ── 临时供应商（FR-P2-03）──

    def grant_temporary(self, relation_id, valid_from=None, valid_to=None,
                        actor=None, reason=None, reason_code=None):
        """prospective → temporary：有效期必填，valid_to ≥ 当日。"""
        from_date, to_date = self._normalize_validity(
            valid_from, valid_to, require_to=True)
        return self._apply(
            'grant_temporary', relation_id, actor=actor,
            reason=reason, reason_code=reason_code,
            field_overrides={
                'temporary_valid_from': from_date,
                'temporary_valid_to': to_date,
            })

    def renew_temporary(self, relation_id, valid_from=None, valid_to=None,
                        actor=None, reason=None, reason_code=None):
        """temporary → temporary：新到期日必须晚于原值且不早于当日。"""
        row = self._load_relation(relation_id)
        current_to = row.get('temporary_valid_to')
        from_date, to_date = self._normalize_validity(
            valid_from, valid_to, require_to=True, current_to=current_to)
        return self._apply(
            'renew_temporary', relation_id, actor=actor,
            reason=reason, reason_code=reason_code,
            field_overrides={
                'temporary_valid_from':
                    from_date or row.get('temporary_valid_from'),
                'temporary_valid_to': to_date,
            })

    def revoke_temporary(self, relation_id, actor=None, reason=None,
                         reason_code=None):
        """temporary → prospective：撤销临时资格并清空有效期。"""
        return self._apply(
            'revoke_temporary', relation_id, actor=actor,
            reason=reason, reason_code=reason_code,
            field_overrides={
                'temporary_valid_from': None,
                'temporary_valid_to': None,
            })

    # ── 到期处理 ──

    def expire_temporary_relations(self, today=None) -> int:
        """扫描并回退已过期的临时供应商（幂等）。

        到期只能回 prospective，不自动转 qualified；撤销与到期共用
        revoke_temporary 边，以 reason_code='temporary_expired' 区分。
        """
        today = today or date.today()
        rows = self.ds.query(
            "SELECT id, role, lifecycle_stage, status FROM party_relations "
            "WHERE role = 'vendor' AND lifecycle_stage = 'temporary' "
            "AND temporary_valid_to IS NOT NULL AND temporary_valid_to < ?",
            [today.strftime('%Y-%m-%d')])
        expired = 0
        for row in rows:
            row = dict(row)
            try:
                self._apply(
                    'revoke_temporary', row.get('id'), actor='system',
                    reason='临时供应商有效期已过（%s），系统自动回退为潜在供应商'
                           % today.strftime('%Y-%m-%d'),
                    reason_code='temporary_expired',
                    field_overrides={
                        'temporary_valid_from': None,
                        'temporary_valid_to': None,
                    },
                    record=row)
            except SupplierLifecycleError as error:
                if error.code == ERROR_TRANSITION_INVALID:
                    # CAS 失败（已被其他请求推进）或状态已变化 ⇒ 跳过
                    logger.debug('[supplier_lifecycle] 到期跳过 %s: %s',
                                 row.get('id'), error.message)
                    continue
                raise
            expired += 1
        return expired

    def expiring_temporary_relations(self, today=None, warn_days=7):
        """返回 warn_days 内到期的临时供应商行（用于预警）。"""
        today = today or date.today()
        end = today + timedelta(days=max(int(warn_days or 0), 0))
        return [dict(row) for row in self.ds.query(
            "SELECT id, party2_id, temporary_valid_to FROM party_relations "
            "WHERE role = 'vendor' AND lifecycle_stage = 'temporary' "
            "AND temporary_valid_to IS NOT NULL "
            "AND temporary_valid_to >= ? AND temporary_valid_to <= ? "
            "ORDER BY temporary_valid_to",
            [today.strftime('%Y-%m-%d'), end.strftime('%Y-%m-%d')])]

    # ── 编排 ──

    def _apply(self, action: str, relation_id, *, actor=None, reason=None,
               reason_code=None, force=None, field_overrides=None,
               record=None, qualification_options=None) -> Dict[str, Any]:
        row = dict(record) if record is not None else self._load_relation(relation_id)
        if row.get('role') != 'vendor':
            raise SupplierLifecycleError(
                ERROR_VENDOR_ONLY,
                '生命周期阶段只适用于供应商关系（当前角色：%s）' % row.get('role'),
                field_name=STAGE_COLUMN)

        reason_text = (reason or '').strip()
        if action in REASON_REQUIRED_ACTIONS and not reason_text:
            raise SupplierLifecycleError(
                ERROR_REASON_REQUIRED, '执行 %s 必须填写原因' % action,
                field_name='lifecycle_reason')

        from_stage = row.get(STAGE_COLUMN)
        try:
            transition = self._transitions.resolve(action, from_stage, record=row)
        except TransitionConflict as exc:
            raise SupplierLifecycleError(
                ERROR_TRANSITION_INVALID, str(exc), field_name=STAGE_COLUMN)
        if transition is None:
            raise SupplierLifecycleError(
                ERROR_TRANSITION_INVALID,
                '供应商关系当前阶段 %s 不允许执行 %s' % (from_stage, action),
                field_name=STAGE_COLUMN)

        to_stage = transition.to_state

        forced = _truthy(force)
        reason_code_text = (reason_code or '').strip()

        # P1：合格前置（强制资质 + 已审批准入单）
        qualify_options = dict(qualification_options or {})
        if action == 'qualify':
            qualify_decision = str(
                qualify_options.get('qualification_decision') or 'qualified').strip()
            if qualify_decision not in ('qualified', 'conditionally_qualified'):
                raise SupplierLifecycleError(
                    ERROR_QUALIFICATION_DECISION_INVALID,
                    '准入通过不能使用资格决定: %s' % qualify_decision,
                    field_name=STAGE_COLUMN)
            qualify_options['qualification_decision'] = qualify_decision
            if reason_code_text != 'onboarding':
                self._guard_qualify(row)

        # P1：再准入前置（无 active 黑名单）+ 自动建 readmit 草稿单
        if action == 'reapply':
            self._guard_reapply(row, actor)

        commitments = {}
        if action == 'suspend' and not forced:
            commitments = self._open_commitments(row.get('party2_id'))
            if commitments['total']:
                raise SupplierLifecycleError(
                    ERROR_HAS_OPEN_COMMITMENTS,
                    '供应商存在 %d 张未关闭承诺类单据（采购订单 %d / 采购合同 %d），'
                    '如需强制暂停请勾选「强制暂停」并填写原因'
                    % (commitments['total'], commitments['purchase_orders'],
                       commitments['purchase_contracts']),
                    field_name=STAGE_COLUMN)

        # P1：退出前置（未结清承诺 + 发票/收货），force 例外
        if action == 'exit' and not forced:
            commitments = self._open_commitments(row.get('party2_id'))
            settlements = self._open_settlements(row.get('id'))
            if commitments['total'] or settlements['total']:
                raise SupplierLifecycleError(
                    ERROR_HAS_UNSETTLED,
                    '供应商存在在途承诺 %d 张、未结清结算单据 %d 张'
                    '（发票 %d / 收货 %d），如需强制退出请勾选「强制退出」并填写原因'
                    % (commitments['total'], settlements['total'],
                       settlements['invoices'], settlements['receipts']),
                    field_name=STAGE_COLUMN)

        projected_status = STAGE_TO_STATUS.get(to_stage, 'inactive')
        changed_at = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        changed_by = str(actor or 'system')[:64]

        extra_fields = {
            STATUS_COLUMN: projected_status,
            'lifecycle_changed_at': changed_at,
            'lifecycle_changed_by': changed_by,
            'lifecycle_reason': reason_text or None,
            'lifecycle_reason_code': (reason_code or '').strip() or None,
        }
        # 离开 temporary 清空有效期（suspend 保留，供恢复时判定目标阶段）
        overrides = dict(field_overrides or {})
        if (from_stage == 'temporary' and to_stage != 'temporary'
                and action != 'suspend'
                and 'temporary_valid_to' not in overrides):
            overrides['temporary_valid_from'] = None
            overrides['temporary_valid_to'] = None
        extra_fields.update(overrides)
        try:
            apply_state(
                self.ds, OBJECT_TYPE, TABLE, action, row.get('id'),
                extra_fields=extra_fields,
                reason_code=extra_fields['lifecycle_reason_code'],
                status_column=STAGE_COLUMN,
                updated_at_column=None,
                record=row,
            )
        except TransitionConflict as exc:
            raise SupplierLifecycleError(
                ERROR_TRANSITION_INVALID, str(exc), field_name=STAGE_COLUMN)

        # D-SS-1 = A：准入通过时由 SupplierQualificationService 产出 relation 级结论
        qualification = None
        if action == 'qualify':
            qualification = self._record_qualification_conclusion(
                row, actor, qualify_options)

        affected = 1
        if action == 'blacklist' and row.get('party2_id') is not None:
            self._ensure_blacklist_record(row, changed_at, changed_by,
                                          reason_text, reason_code)
            affected += self._cascade_blacklist(row, changed_at, changed_by,
                                                reason_text, reason_code)

        # 供应商品类联动（LINK-R01/R02/R04）：阶段变化后同步 ASL；
        # 未迁移环境无 vendor_categories 表时由服务端按无数据处理。
        if from_stage != to_stage:
            self._cascade_vendor_categories(
                row, from_stage, to_stage, reason_text)

        result = {
            'id': row.get('id'),
            'action': action,
            'from_stage': from_stage,
            'to_stage': to_stage,
            'status': projected_status,
            'affected_count': affected,
            'forced': forced,
        }
        if qualification is not None:
            result['qualification'] = qualification
        return result

    def _open_commitments(self, party_id) -> Dict[str, int]:
        """统计在途承诺类单据（表缺失 / 读失败按 0 处理，不阻断动作）。"""
        result = {'purchase_orders': 0, 'purchase_contracts': 0, 'total': 0}
        if party_id in (None, ''):
            return result
        try:
            rows = self.ds.query(
                'SELECT COUNT(*) AS cnt FROM purchase_orders '
                'WHERE supplier_party_id = ? '
                "  AND status NOT IN ('draft', 'closed', 'cancelled')",
                [party_id])
            result['purchase_orders'] = int(rows[0].get('cnt') or 0) if rows else 0
            rows = self.ds.query(
                'SELECT COUNT(*) AS cnt FROM purchase_contracts '
                'WHERE supplier_party_id = ? '
                "  AND status NOT IN ('draft', 'closed', 'terminated')",
                [party_id])
            result['purchase_contracts'] = int(rows[0].get('cnt') or 0) if rows else 0
        except Exception as error:  # noqa: BLE001 - 老库缺表时不做前置阻断
            logger.debug('[supplier_lifecycle] 在途承诺查询失败，按无单据处理: %s',
                         error)
            return result
        result['total'] = result['purchase_orders'] + result['purchase_contracts']
        return result

    def _open_settlements(self, relation_id) -> Dict[str, int]:
        """统计未结清结算类单据（发票 / 收货），缺表按 0 处理。"""
        result = {'invoices': 0, 'receipts': 0, 'total': 0}
        if relation_id in (None, ''):
            return result
        account_id = None
        try:
            rows = self.ds.query(
                'SELECT id FROM vendor_accounts WHERE relation_id = ? LIMIT 1',
                [relation_id])
            account_id = rows[0].get('id') if rows else None
        except Exception as error:  # noqa: BLE001
            logger.debug('[supplier_lifecycle] 供应商账户查询失败: %s', error)
            return result
        if account_id is None:
            return result
        try:
            rows = self.ds.query(
                'SELECT COUNT(*) AS cnt FROM vendor_invoices '
                'WHERE supplier_account_id = ? '
                "  AND status NOT IN ('draft', 'paid', 'closed', 'cancelled')",
                [account_id])
            result['invoices'] = int(rows[0].get('cnt') or 0) if rows else 0
        except Exception as error:  # noqa: BLE001
            logger.debug('[supplier_lifecycle] 未结清发票查询失败: %s', error)
        try:
            rows = self.ds.query(
                'SELECT COUNT(*) AS cnt FROM receipts '
                'WHERE supplier_account_id = ? '
                "  AND status NOT IN ('draft', 'closed', 'cancelled')",
                [account_id])
            result['receipts'] = int(rows[0].get('cnt') or 0) if rows else 0
        except Exception as error:  # noqa: BLE001
            logger.debug('[supplier_lifecycle] 未结清收货查询失败: %s', error)
        result['total'] = result['invoices'] + result['receipts']
        return result

    def _guard_qualify(self, row) -> None:
        """合格前置：已审批准入单 + 强制资质有效。"""
        relation_id = row.get('id')
        try:
            from meta.services.supplier_onboarding_service import (
                SupplierOnboardingService)

            SupplierOnboardingService(self.ds).require_approved_for_qualify(
                relation_id)
        except SupplierLifecycleError:
            raise
        except Exception as error:  # noqa: BLE001 - 缺表 / 内部错误不阻断
            code = getattr(error, 'code', None)
            if code == ERROR_ONBOARDING_REQUIRED:
                raise SupplierLifecycleError(
                    ERROR_ONBOARDING_REQUIRED,
                    getattr(error, 'message', str(error)),
                    field_name=STAGE_COLUMN)
            logger.debug('[supplier_lifecycle] 准入单校验跳过: %s', error)

        try:
            from meta.services.supplier_qualification_service import (
                SupplierQualificationError, SupplierQualificationService)

            SupplierQualificationService(self.ds).verify_for_qualify(
                relation_id)
        except SupplierQualificationError as error:
            raise SupplierLifecycleError(
                error.code, error.message, field_name=STAGE_COLUMN)

    def _record_qualification_conclusion(self, row, actor, options) -> Dict[str, Any]:
        """准入通过后写入资格结论；领域错误转稳定错误码，非领域错误上抛。"""
        from meta.services.supplier_qualification_service import (
            SupplierQualificationError, SupplierQualificationService)

        options = dict(options or {})
        decision = str(options.get('qualification_decision') or 'qualified').strip()
        today = date.today()
        valid_to = options.get('qualification_valid_to')
        service = SupplierQualificationService(self.ds)
        if not valid_to:
            cap = service.required_valid_to(row.get('id'), today=today)
            valid_to = cap.strftime('%Y-%m-%d') if cap else None
        try:
            return service.record_conclusion(
                relation_id=row.get('id'), decision=decision, actor=actor,
                valid_from=today.strftime('%Y-%m-%d'), valid_to=valid_to,
                category_id=options.get('qualification_category_id'),
                org_id=options.get('qualification_org_id'),
                site_id=options.get('qualification_site_id'),
                conditions=options.get('qualification_conditions'))
        except SupplierQualificationError as error:
            raise SupplierLifecycleError(
                error.code, error.message, field_name=STAGE_COLUMN)

    def _guard_reapply(self, row, actor) -> None:
        """再准入前置：无 active 黑名单；并确保存在 readmit 准入单。"""
        try:
            from meta.services.supplier_blacklist_service import (
                SupplierBlacklistService)

            if SupplierBlacklistService(self.ds).is_blacklisted(
                    row.get('party2_id')):
                raise SupplierLifecycleError(
                    ERROR_BLACKLISTED,
                    '供应商存在有效黑名单，不能直接再准入；请先解除黑名单',
                    field_name=STAGE_COLUMN)
        except SupplierLifecycleError:
            raise
        except Exception as error:  # noqa: BLE001
            logger.debug('[supplier_lifecycle] 黑名单校验跳过: %s', error)

        try:
            from meta.services.supplier_onboarding_service import (
                SupplierOnboardingService)

            SupplierOnboardingService(self.ds).ensure_draft_for_reapply(
                row.get('id'), actor=actor)
        except Exception as error:  # noqa: BLE001 - 缺表不阻断 reapply
            logger.debug('[supplier_lifecycle] 再准入准入单处理跳过: %s', error)

    def _ensure_blacklist_record(self, row, changed_at, changed_by, reason,
                                 reason_code) -> None:
        """拉黑动作同步登记 party 级黑名单事实（缺表不阻断）。"""
        try:
            from meta.services.supplier_blacklist_service import (
                SupplierBlacklistService)

            SupplierBlacklistService(self.ds).ensure_active(
                row.get('party2_id'), relation_id=row.get('id'),
                scope='group', reason=reason, reason_code=reason_code,
                actor=changed_by)
        except Exception as error:  # noqa: BLE001
            logger.warning('[supplier_lifecycle] 黑名单登记失败: %s', error)

    # ── 有效期校验 ──

    @staticmethod
    def _parse_date(value) -> Optional[date]:
        if value in (None, ''):
            return None
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        try:
            return datetime.strptime(str(value)[:10], '%Y-%m-%d').date()
        except (TypeError, ValueError):
            return None

    def _normalize_validity(self, valid_from, valid_to, *, require_to=True,
                            current_to=None):
        """校验临时有效期，返回 (from, to) 的 YYYY-MM-DD 字符串。

        规则（spec §4.7）：到期日必填、≥ 当日；生效日 ≤ 到期日；
        续期时新到期日必须晚于原到期日。
        """
        today = date.today()
        from_date = self._parse_date(valid_from)
        to_date = self._parse_date(valid_to)
        if valid_to not in (None, '') and to_date is None:
            raise SupplierLifecycleError(
                ERROR_TEMPORARY_VALIDITY_INVALID,
                '临时有效期到期日格式必须为 YYYY-MM-DD',
                field_name='temporary_valid_to')
        if valid_from not in (None, '') and from_date is None:
            raise SupplierLifecycleError(
                ERROR_TEMPORARY_VALIDITY_INVALID,
                '临时有效期生效日格式必须为 YYYY-MM-DD',
                field_name='temporary_valid_from')
        if require_to and to_date is None:
            raise SupplierLifecycleError(
                ERROR_TEMPORARY_VALIDITY_INVALID,
                '临时供应商必须填写有效期到期日',
                field_name='temporary_valid_to')
        if to_date is not None and to_date < today:
            raise SupplierLifecycleError(
                ERROR_TEMPORARY_VALIDITY_INVALID,
                '临时有效期到期日不得早于当日',
                field_name='temporary_valid_to')
        if from_date is not None and to_date is not None \
                and from_date > to_date:
            raise SupplierLifecycleError(
                ERROR_TEMPORARY_VALIDITY_INVALID,
                '临时有效期生效日不得晚于到期日',
                field_name='temporary_valid_from')
        current = self._parse_date(current_to)
        if current is not None and to_date is not None \
                and to_date <= current:
            raise SupplierLifecycleError(
                ERROR_TEMPORARY_VALIDITY_INVALID,
                '续期后的到期日必须晚于原到期日（原 %s）' % current,
                field_name='temporary_valid_to')
        fmt = '%Y-%m-%d'
        return (from_date.strftime(fmt) if from_date else None,
                to_date.strftime(fmt) if to_date else None)

    def _load_relation(self, relation_id) -> Dict[str, Any]:
        if relation_id in (None, ''):
            raise SupplierLifecycleError(
                ERROR_RELATION_NOT_FOUND, 'relation_id 必填', field_name='id')
        rows = self.ds.query(
            'SELECT id, role, party1_id, party2_id, lifecycle_stage, status, '
            'temporary_valid_from, temporary_valid_to '
            'FROM party_relations WHERE id = ?', [relation_id])
        if not rows:
            raise SupplierLifecycleError(
                ERROR_RELATION_NOT_FOUND,
                'party_relation id=%s 不存在' % relation_id, field_name='id')
        return dict(rows[0])

    def _cascade_vendor_categories(self, row, from_stage, to_stage,
                                   reason_text) -> Dict[str, int]:
        """阶段变更后同步供应商品类授权（本地导入避免装配期循环依赖）。"""
        from meta.services.vendor_category_service import VendorCategoryService
        return VendorCategoryService(self.ds).on_vendor_stage_changed(
            row.get('id'), from_stage, to_stage, reason=reason_text or '')

    def _cascade_blacklist(self, row, changed_at, changed_by, reason,
                           reason_code) -> int:
        """party 级拉黑：同对手（party2_id）在各法人下的供应商关系同步受限。

        只覆盖仍可迁移的五个阶段；已 blacklisted / exited 的行保持原状
        （exited 视为已终止，不再重复打标）。逐行走 apply_state，避免绕过
        平台状态机（raw_write 检查）。
        """
        if row.get('party2_id') is None:
            return 0
        siblings = self.ds.query(
            "SELECT id, lifecycle_stage, status FROM party_relations "
            "WHERE party2_id = ? AND role = 'vendor' AND id <> ? "
            "AND lifecycle_stage IN "
            "('registered', 'prospective', 'temporary', 'qualified', 'suspended')",
            [row.get('party2_id'), row.get('id')])
        extra_fields = {
            STATUS_COLUMN: 'inactive',
            'lifecycle_changed_at': changed_at,
            'lifecycle_changed_by': changed_by,
            'lifecycle_reason': reason or None,
            'lifecycle_reason_code': (reason_code or '').strip() or None,
            'temporary_valid_from': None,
            'temporary_valid_to': None,
        }
        affected = 0
        for sibling in siblings:
            sibling = dict(sibling)
            try:
                apply_state(
                    self.ds, OBJECT_TYPE, TABLE, 'blacklist', sibling.get('id'),
                    extra_fields=extra_fields,
                    reason_code=extra_fields['lifecycle_reason_code'],
                    status_column=STAGE_COLUMN,
                    updated_at_column=None,
                    record=sibling,
                )
            except TransitionConflict as exc:
                raise SupplierLifecycleError(
                    ERROR_TRANSITION_INVALID, str(exc), field_name=STAGE_COLUMN)
            self._cascade_vendor_categories(
                sibling, sibling.get('lifecycle_stage'), 'blacklisted', reason)
            affected += 1
        return affected