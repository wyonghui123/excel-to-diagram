# -*- coding: utf-8 -*-
"""供应商准入单服务：提交 / 审批 / 驳回，并编排生命周期阶段迁移。

Spec: docs/superpowers/specs/2026-12-05-supplier-lifecycle-spec.md
FR-P1-01（准入审批留痕：registered → prospective → qualified）、FR-P1-08（再准入）。

口径：
- 准入过程（单据 + 审批留痕）只在 ``supplier_onboardings``；
- 阶段真源仍是 ``party_relations.lifecycle_stage``，本服务只调用生命周期动作；
- 审批通过前先校验准入强制资质；任一步失败单据保持 submitted，可重试；
- 再准入（exited → registered）由生命周期 ``reapply`` 自动建一张 readmit 草稿单。
"""

import logging
from datetime import date, datetime
from typing import Any, Dict, Optional

from meta.core.state_action import apply_state
from meta.core.transition_service import TransitionConflict, TransitionService

logger = logging.getLogger(__name__)

OBJECT_TYPE = 'supplier_onboarding'
TABLE = 'supplier_onboardings'
STATUS_COLUMN = 'status'

STATUS_DRAFT = 'draft'
STATUS_SUBMITTED = 'submitted'
STATUS_APPROVED = 'approved'
STATUS_REJECTED = 'rejected'

ONBOARDING_INITIAL = 'initial'
ONBOARDING_CHANGE = 'change'
ONBOARDING_READMIT = 'readmit'

ERROR_NOT_FOUND = 'SUPPLIER_ONBOARDING_NOT_FOUND'
ERROR_INVALID_STATE = 'SUPPLIER_ONBOARDING_INVALID_STATE'
ERROR_RELATION_INVALID = 'SUPPLIER_ONBOARDING_RELATION_INVALID'
ERROR_STAGE_INVALID = 'SUPPLIER_ONBOARDING_STAGE_INVALID'
ERROR_REASON_REQUIRED = 'SUPPLIER_ONBOARDING_REASON_REQUIRED'
ERROR_ONBOARDING_REQUIRED = 'SUPPLIER_ONBOARDING_REQUIRED'

#: 允许提交准入的阶段（exited 需先 reapply 回到 registered）
SUBMITTABLE_STAGES = ('registered', 'prospective')


class SupplierOnboardingError(Exception):
    def __init__(self, code: str, message: str, *,
                 field_name: str = 'onboarding_id'):
        super().__init__(message)
        self.code = code
        self.message = message
        self.field_name = field_name


class SupplierOnboardingService:
    """准入单状态机与阶段编排。"""

    def __init__(self, data_source):
        self.ds = data_source
        self._transitions = TransitionService(
            data_source, OBJECT_TYPE, TABLE, status_column=STATUS_COLUMN,
            updated_at_column=None)

    # ------------------------------------------------------------------
    # 创建（供 reapply / 测试 / 门户调用）
    # ------------------------------------------------------------------
    def create_onboarding(self, relation_id: Any, *,
                          onboarding_type: str = ONBOARDING_INITIAL,
                          actor: Any = None,
                          apply_date: Any = None,
                          remark: Any = None) -> Dict[str, Any]:
        relation = self._load_relation(relation_id)
        onboarding_type = (onboarding_type or ONBOARDING_INITIAL).strip()
        if onboarding_type not in (ONBOARDING_INITIAL, ONBOARDING_CHANGE,
                                   ONBOARDING_READMIT):
            raise SupplierOnboardingError(
                ERROR_INVALID_STATE, '非法准入类型：%s' % onboarding_type,
                field_name='onboarding_type')
        day = apply_date or date.today()
        if isinstance(day, datetime):
            day = day.date()
        if not isinstance(day, date):
            day = _parse_date(day) or date.today()
        onboarding_no = self._next_no(day)
        stamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        actor_text = str(actor or 'system')[:64]
        cursor = self.ds.execute(
            'INSERT INTO %s (onboarding_no, apply_date, party_relation_id, '
            '  party_id, onboarding_type, status, remark, created_by, '
            '  updated_by, created_at) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)' % TABLE,
            [onboarding_no, day.strftime('%Y-%m-%d'), relation.get('id'),
             relation.get('party2_id'), onboarding_type, STATUS_DRAFT,
             remark, actor_text, actor_text, stamp])
        onboarding_id = getattr(cursor, 'lastrowid', None)
        return {'id': onboarding_id, 'onboarding_no': onboarding_no,
                'status': STATUS_DRAFT, 'onboarding_type': onboarding_type}

    # ------------------------------------------------------------------
    # 动作
    # ------------------------------------------------------------------
    def submit(self, onboarding_id: Any, actor: Any = None) -> Dict[str, Any]:
        row = self._load(onboarding_id)
        if str(row.get('status')) != STATUS_DRAFT:
            raise SupplierOnboardingError(
                ERROR_INVALID_STATE,
                '仅草稿准入单可提交（当前 %s）' % row.get('status'))
        relation = self._load_relation(row.get('party_relation_id'))
        if relation.get('lifecycle_stage') not in SUBMITTABLE_STAGES:
            raise SupplierOnboardingError(
                ERROR_STAGE_INVALID,
                '供应商当前阶段 %s 不允许提交准入（需先再准入回到 registered）'
                % relation.get('lifecycle_stage'),
                field_name='party_relation_id')
        stamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        self._apply('submit', row, extra_fields={
            STATUS_COLUMN: STATUS_SUBMITTED,
            'submitted_at': stamp,
            'submitted_by': str(actor or 'system')[:64],
        })
        return {'id': onboarding_id, 'status': STATUS_SUBMITTED,
                'action': 'submit'}

    def approve(self, onboarding_id: Any, actor: Any = None) -> Dict[str, Any]:
        row = self._load(onboarding_id)
        if str(row.get('status')) != STATUS_SUBMITTED:
            raise SupplierOnboardingError(
                ERROR_INVALID_STATE,
                '仅已提交准入单可审批（当前 %s）' % row.get('status'))
        relation = self._load_relation(row.get('party_relation_id'))
        stage = relation.get('lifecycle_stage')
        if stage not in SUBMITTABLE_STAGES:
            raise SupplierOnboardingError(
                ERROR_STAGE_INVALID,
                '供应商当前阶段 %s 不允许准入审批' % stage,
                field_name='party_relation_id')

        # 强制资质前置（未满足时不改单据状态，可补齐后重试）
        from meta.services.supplier_qualification_service import (
            SupplierQualificationService)

        SupplierQualificationService(self.ds).verify_for_qualify(
            relation.get('id'))

        reason = '准入单 %s 审批通过' % (row.get('onboarding_no') or row.get('id'))
        from meta.services.supplier_lifecycle_service import (
            SupplierLifecycleService)

        lifecycle = SupplierLifecycleService(self.ds)
        if stage == 'registered':
            lifecycle.approve_registration(
                relation.get('id'), actor=actor, reason=reason,
                reason_code='onboarding')
            stage = 'prospective'
        if stage == 'prospective':
            lifecycle.qualify(
                relation.get('id'), actor=actor, reason=reason,
                reason_code='onboarding')

        stamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        self._apply('approve', row, extra_fields={
            STATUS_COLUMN: STATUS_APPROVED,
            'approved_at': stamp,
            'approved_by': str(actor or 'system')[:64],
        })
        return {'id': onboarding_id, 'status': STATUS_APPROVED,
                'action': 'approve', 'party_relation_id': relation.get('id'),
                'lifecycle_stage': 'qualified'}

    def reject(self, onboarding_id: Any, actor: Any = None,
               reject_reason: Any = None) -> Dict[str, Any]:
        row = self._load(onboarding_id)
        if str(row.get('status')) != STATUS_SUBMITTED:
            raise SupplierOnboardingError(
                ERROR_INVALID_STATE,
                '仅已提交准入单可驳回（当前 %s）' % row.get('status'))
        reason_text = (reject_reason or '').strip()
        if not reason_text:
            raise SupplierOnboardingError(
                ERROR_REASON_REQUIRED, '驳回必须填写原因',
                field_name='reject_reason')
        stamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        self._apply('reject', row, extra_fields={
            STATUS_COLUMN: STATUS_REJECTED,
            'rejected_at': stamp,
            'rejected_by': str(actor or 'system')[:64],
            'reject_reason': reason_text,
        })
        return {'id': onboarding_id, 'status': STATUS_REJECTED,
                'action': 'reject'}

    # ------------------------------------------------------------------
    # 查询 / 供生命周期调用
    # ------------------------------------------------------------------
    def latest_for_relation(self, relation_id: Any) -> Optional[Dict[str, Any]]:
        try:
            rows = self.ds.query(
                'SELECT id, status, onboarding_type, onboarding_no '
                'FROM %s WHERE party_relation_id = ? ORDER BY id DESC LIMIT 1'
                % TABLE, [relation_id])
        except Exception:  # noqa: BLE001 - 缺表按无准入单
            return None
        return dict(rows[0]) if rows else None

    def ensure_draft_for_reapply(self, relation_id: Any,
                                 actor: Any = None) -> Optional[Dict[str, Any]]:
        """再准入必须有准入单：若无 draft/submitted 单则自动建一张 readmit 草稿。"""
        try:
            rows = self.ds.query(
                'SELECT id, status, onboarding_no FROM %s '
                'WHERE party_relation_id = ? AND status IN (?, ?) '
                'ORDER BY id DESC LIMIT 1' % TABLE,
                [relation_id, STATUS_DRAFT, STATUS_SUBMITTED])
        except Exception as error:  # noqa: BLE001 - 缺表不阻断 reapply
            logger.debug('[supplier_onboarding] 再准入准入单检查跳过: %s', error)
            return None
        if rows:
            return dict(rows[0])
        return self.create_onboarding(
            relation_id, onboarding_type=ONBOARDING_READMIT, actor=actor)

    def require_approved_for_qualify(self, relation_id: Any) -> None:
        """手工 qualify 守卫：存在准入单时，最近一张必须已通过。"""
        latest = self.latest_for_relation(relation_id)
        if latest is None:
            return
        if str(latest.get('status')) != STATUS_APPROVED:
            raise SupplierOnboardingError(
                ERROR_ONBOARDING_REQUIRED,
                '供应商存在未通过的准入单（%s），请先完成准入审批'
                % (latest.get('onboarding_no') or latest.get('id')),
                field_name='party_relation_id')

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------
    def _apply(self, action: str, row: Dict[str, Any], *,
               extra_fields: Dict[str, Any]) -> None:
        try:
            transition = self._transitions.resolve(
                action, row.get(STATUS_COLUMN), record=row)
        except TransitionConflict as error:
            raise SupplierOnboardingError(ERROR_INVALID_STATE, str(error))
        if transition is None:
            raise SupplierOnboardingError(
                ERROR_INVALID_STATE,
                '准入单当前状态 %s 不允许执行 %s'
                % (row.get(STATUS_COLUMN), action))
        try:
            apply_state(
                self.ds, OBJECT_TYPE, TABLE, action, row.get('id'),
                extra_fields=extra_fields, status_column=STATUS_COLUMN,
                updated_at_column=None, record=row)
        except TransitionConflict as error:
            raise SupplierOnboardingError(ERROR_INVALID_STATE, str(error))

    def _load(self, onboarding_id: Any) -> Dict[str, Any]:
        if onboarding_id in (None, ''):
            raise SupplierOnboardingError(ERROR_NOT_FOUND, 'onboarding_id 必填')
        rows = self.ds.query(
            'SELECT id, onboarding_no, party_relation_id, party_id, '
            '       onboarding_type, status FROM %s WHERE id = ?' % TABLE,
            [onboarding_id])
        if not rows:
            raise SupplierOnboardingError(
                ERROR_NOT_FOUND, '准入单 id=%s 不存在' % onboarding_id)
        return dict(rows[0])

    def _load_relation(self, relation_id: Any) -> Dict[str, Any]:
        if relation_id in (None, ''):
            raise SupplierOnboardingError(
                ERROR_RELATION_INVALID, 'relation_id 必填',
                field_name='party_relation_id')
        rows = self.ds.query(
            'SELECT id, role, party2_id, le_org_id, lifecycle_stage, status '
            'FROM party_relations WHERE id = ?', [relation_id])
        if not rows:
            raise SupplierOnboardingError(
                ERROR_RELATION_INVALID,
                'party_relation id=%s 不存在' % relation_id,
                field_name='party_relation_id')
        relation = dict(rows[0])
        if relation.get('role') != 'vendor':
            raise SupplierOnboardingError(
                ERROR_RELATION_INVALID, '准入只适用于供应商关系',
                field_name='party_relation_id')
        return relation

    def _next_no(self, day: date) -> str:
        prefix = 'SUPONB-%s-' % day.strftime('%Y%m')
        last_no = None
        try:
            rows = self.ds.query(
                'SELECT onboarding_no FROM %s WHERE onboarding_no LIKE ? '
                'ORDER BY onboarding_no DESC LIMIT 1' % TABLE,
                [prefix + '%'])
            last_no = rows[0].get('onboarding_no') if rows else None
        except Exception as error:  # noqa: BLE001
            logger.debug('[supplier_onboarding] 取号失败，使用时间戳兜底: %s', error)
        seq = 1
        if last_no:
            try:
                seq = int(str(last_no).rsplit('-', 1)[-1]) + 1
            except ValueError:
                seq = 1
        return '%s%06d' % (prefix, seq)


def _parse_date(value: Any) -> Optional[date]:
    if value in (None, ''):
        return None
    if isinstance(value, date):
        return value if not isinstance(value, datetime) else value.date()
    try:
        return date.fromisoformat(str(value).strip()[:10])
    except ValueError:
        return None