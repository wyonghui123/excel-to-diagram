# -*- coding: utf-8 -*-
"""供应商品类授权服务（ASL，VC-R01~VC-R15 / LINK-R01~R06）。

职责:
  - 六态授权：pending/approved/suspended/expired/revoked/rejected 及 13 条迁移边
  - 申请/审批/挂起/恢复/撤销/到期/重新申请
  - 唯一授权真源：:meth:`is_authorized` 单点判定（禁止调用方自拼条件）
  - 首选供应商唯一性（品类 + 法人）
  - 生命周期联动：挂起 → ASL suspended；拉黑/退出 → revoked；
    临时阶段结束 → 重设有效期或置 expired

状态一律经 YAML ``transitions`` + :func:`apply_state` 写入；本服务不直接
UPDATE ``status``（LINK-R06）。仅 ``valid_to`` 的临时窗口重设允许直接写列。
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Dict, List, Optional

from meta.core.state_action import apply_state
from meta.core.transition_service import TransitionConflict

TABLE = 'vendor_categories'
OBJECT = 'vendor_category'
RELATION_TABLE = 'party_relations'
CATEGORY_TABLE = 'supplier_categories'

PROTECTED_FIELDS = ('status', 'valid_from', 'valid_to', 'approved_by',
                    'approved_at')
STATUSES = ('pending', 'approved', 'suspended', 'expired', 'revoked',
            'rejected')
SOURCES = ('manual', 'sourcing', 'qualification', 'temporary_grant', 'import')
DELETABLE_STATUSES = ('pending', 'rejected', 'revoked')
ACTIVE_STATUSES = ('pending', 'approved', 'suspended', 'expired')
VENDOR_STAGES = ('qualified', 'temporary')

#: 状态原因码（transitions 声明 reason_required 的动作必填）
REASON_APPROVER_REJECT = 'approver_rejected'
REASON_MANUAL_SUSPEND = 'manual_suspend'
REASON_MANUAL_REVOKE = 'manual_revoke'
REASON_VENDOR_SUSPENDED = 'vendor_suspended'
REASON_VENDOR_BLACKLISTED = 'vendor_blacklisted'
REASON_VENDOR_EXITED = 'vendor_exited'
REASON_TEMPORARY_EXPIRED = 'temporary_expired'
REASON_EXPIRED_BY_JOB = 'expired_by_job'

#: 授权结论原因码（is_authorized / 闸门共用，spec §4.4）
REASON_SUPPLIER_CATEGORY_MISSING = 'SUPPLIER_CATEGORY_MISSING'
REASON_SUPPLIER_CATEGORY_INACTIVE = 'SUPPLIER_CATEGORY_INACTIVE'
REASON_SUPPLIER_CATEGORY_CONTRACT_REQUIRED = 'SUPPLIER_CATEGORY_CONTRACT_REQUIRED'
REASON_SUPPLIER_TEMPORARY_CONTRACT_FORBIDDEN = (
    'SUPPLIER_TEMPORARY_CONTRACT_FORBIDDEN')
REASON_VENDOR_STAGE_INVALID = 'VENDOR_CATEGORY_VENDOR_STAGE_INVALID'
REASON_VENDOR_CATEGORY_NOT_APPROVED = 'VENDOR_CATEGORY_NOT_APPROVED'
REASON_VENDOR_CATEGORY_EXPIRED = 'VENDOR_CATEGORY_EXPIRED'
REASON_VENDOR_CATEGORY_TEMPORARY_FORBIDDEN = (
    'VENDOR_CATEGORY_TEMPORARY_FORBIDDEN')

#: 错误码（spec §6.3）
ERROR_NOT_FOUND = 'VENDOR_CATEGORY_NOT_FOUND'
ERROR_DUPLICATE = 'VENDOR_CATEGORY_DUPLICATE'
ERROR_VENDOR_ONLY = 'VENDOR_CATEGORY_VENDOR_ONLY'
ERROR_VENDOR_STAGE_INVALID = 'VENDOR_CATEGORY_VENDOR_STAGE_INVALID'
ERROR_VALIDITY_INVALID = 'VENDOR_CATEGORY_VALIDITY_INVALID'
ERROR_TEMPORARY_FORBIDDEN = 'VENDOR_CATEGORY_TEMPORARY_FORBIDDEN'
ERROR_SUPPLIER_CATEGORY_INACTIVE = 'SUPPLIER_CATEGORY_INACTIVE'
ERROR_APPROVAL_FORBIDDEN = 'VENDOR_CATEGORY_APPROVAL_FORBIDDEN'
ERROR_REASON_REQUIRED = 'VENDOR_CATEGORY_REASON_REQUIRED'
ERROR_EXPIRED = 'VENDOR_CATEGORY_EXPIRED'
ERROR_INVALID_TRANSITION = 'VENDOR_CATEGORY_INVALID_TRANSITION'
ERROR_PROTECTED_FIELD = 'VENDOR_CATEGORY_PROTECTED_FIELD'
ERROR_PREFERRED_DUPLICATE = 'VENDOR_CATEGORY_PREFERRED_DUPLICATE'
ERROR_IN_USE = 'VENDOR_CATEGORY_IN_USE'
ERROR_INVALID_FIELD = 'VENDOR_CATEGORY_INVALID_FIELD'


class VendorCategoryError(ValueError):
    """供应商品类授权业务错误（带稳定错误码）。"""

    def __init__(self, code: str, message: str, field_name: Optional[str] = None):
        super().__init__(message)
        self.code = code
        self.rule = code
        self.field_name = field_name


def _as_int(value: Any, default: Optional[int] = None) -> Optional[int]:
    if value in (None, ''):
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_bool(value: Any) -> int:
    if isinstance(value, str):
        return 1 if value.strip().lower() in ('1', 'true', 'yes', 'y', 'on') else 0
    return 1 if value else 0


def _as_date(value: Any) -> Optional[date]:
    if value in (None, ''):
        return None
    text = str(value).strip()[:10]
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _as_date_text(value: Any) -> Optional[str]:
    parsed = _as_date(value)
    return parsed.isoformat() if parsed else None


def _today() -> date:
    return date.today()


def _now_text() -> str:
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _differs(left: Any, right: Any) -> bool:
    """宽松比较（None/空串等价；日期只比较到日）。"""
    if left in (None, '') and right in (None, ''):
        return False
    left_date, right_date = _as_date(left), _as_date(right)
    if isinstance(left, str) and isinstance(right, str) and (
            left_date or right_date):
        return left_date != right_date
    return str(left) != str(right)


class VendorCategoryService:
    """供应商 × 采购品类的带状态授权关系（ASL）。"""

    def __init__(self, data_source):
        self.ds = data_source

    # ------------------------------------------------------------------ 读取
    def get(self, category_id: Any) -> Dict[str, Any]:
        return self._load(category_id)

    def _load(self, category_id: Any) -> Dict[str, Any]:
        cid = _as_int(category_id)
        if cid is None:
            raise VendorCategoryError(ERROR_NOT_FOUND, 'id 必填', 'id')
        rows = self.ds.query(
            'SELECT id, vendor_relation_id, supplier_category_id, status, '
            'valid_from, valid_to, source, is_preferred, status_reason, '
            'approved_by, approved_at, remark FROM %s WHERE id = ?' % TABLE,
            [cid])
        if not rows:
            raise VendorCategoryError(
                ERROR_NOT_FOUND, '供应商品类授权 id=%s 不存在' % cid, 'id')
        return dict(rows[0])

    def _load_relation(self, relation_id: Any) -> Dict[str, Any]:
        rid = _as_int(relation_id)
        if rid is None:
            raise VendorCategoryError(
                ERROR_INVALID_FIELD, 'vendor_relation_id 必填',
                'vendor_relation_id')
        rows = self.ds.query(
            'SELECT id, party1_id, party2_id, role, status, lifecycle_stage, '
            'le_org_id, temporary_valid_from, temporary_valid_to '
            'FROM %s WHERE id = ?' % RELATION_TABLE, [rid])
        if not rows:
            raise VendorCategoryError(
                ERROR_NOT_FOUND, '供应商关系 id=%s 不存在' % rid,
                'vendor_relation_id')
        row = dict(rows[0])
        if (row.get('role') or '') != 'vendor':
            raise VendorCategoryError(
                ERROR_VENDOR_ONLY, '仅 role=vendor 的关系可建立品类授权',
                'vendor_relation_id')
        return row

    def _load_supplier_category(self, category_id: Any) -> Dict[str, Any]:
        cid = _as_int(category_id)
        if cid is None:
            raise VendorCategoryError(
                ERROR_INVALID_FIELD, 'supplier_category_id 必填',
                'supplier_category_id')
        rows = self.ds.query(
            'SELECT id, code, name, status, is_contract_required, '
            'is_temporary_vendor_allowed FROM %s WHERE id = ?' % CATEGORY_TABLE,
            [cid])
        if not rows:
            raise VendorCategoryError(
                ERROR_INVALID_FIELD, '采购品类 id=%s 不存在' % cid,
                'supplier_category_id')
        return dict(rows[0])

    def _find_by_pair(self, relation_id: int,
                      category_id: int) -> Optional[Dict[str, Any]]:
        rows = self.ds.query(
            'SELECT id, status FROM %s WHERE vendor_relation_id = ? '
            'AND supplier_category_id = ?' % TABLE, [relation_id, category_id])
        return dict(rows[0]) if rows else None

    def _table_available(self) -> bool:
        try:
            self.ds.query('SELECT 1 FROM %s LIMIT 1' % TABLE)
            return True
        except Exception as exc:  # noqa: BLE001 - 未迁移环境视为无数据
            if 'no such table' in str(exc).lower():
                return False
            raise

    # ------------------------------------------------------------------ 校验
    def _ensure_vendor_stage(self, relation: Dict[str, Any]) -> str:
        stage = str(relation.get('lifecycle_stage') or '')
        if stage not in VENDOR_STAGES:
            raise VendorCategoryError(
                ERROR_VENDOR_STAGE_INVALID,
                '供应商阶段 %s 不可申请品类授权（仅 qualified/temporary）'
                % (stage or '空'), 'vendor_relation_id')
        return stage

    def _ensure_category_active(self, category: Dict[str, Any]) -> None:
        if category.get('status') != 'active':
            raise VendorCategoryError(
                ERROR_SUPPLIER_CATEGORY_INACTIVE,
                '采购品类 %s 已停用，不能授权' % category.get('code'),
                'supplier_category_id')

    def _normalize_grant(self, relation: Dict[str, Any],
                         category: Dict[str, Any], data: Dict[str, Any],
                         existing: Optional[Dict[str, Any]] = None
                         ) -> Dict[str, Any]:
        """校验并归一化有效期 / 来源 / 首选标记（VC-R04~R06）。"""
        stage = self._ensure_vendor_stage(relation)
        self._ensure_category_active(category)

        valid_from = _as_date_text(data.get('valid_from'))
        if valid_from is None:
            valid_from = _as_date_text((existing or {}).get('valid_from'))
        if valid_from is None:
            valid_from = _today().isoformat()

        valid_to = _as_date_text(data.get('valid_to'))
        if valid_to is None and 'valid_to' not in (data or {}):
            valid_to = _as_date_text((existing or {}).get('valid_to'))

        if valid_to and _as_date(valid_from) > _as_date(valid_to):
            raise VendorCategoryError(
                ERROR_VALIDITY_INVALID, '生效日不能晚于失效日', 'valid_to')

        if stage == 'temporary':
            if not _as_bool(category.get('is_temporary_vendor_allowed')):
                raise VendorCategoryError(
                    ERROR_TEMPORARY_FORBIDDEN,
                    '品类不允许临时供应商，不能授予临时授权',
                    'supplier_category_id')
            window_from = _as_date(relation.get('temporary_valid_from'))
            window_to = _as_date(relation.get('temporary_valid_to'))
            if window_from and _as_date(valid_from) < window_from:
                raise VendorCategoryError(
                    ERROR_VALIDITY_INVALID,
                    '授权生效日早于临时供应商有效期起点', 'valid_from')
            if window_to:
                if valid_to is None:
                    # 临时授权默认镜像临时期上限，避免长期授权
                    valid_to = window_to.isoformat()
                if _as_date(valid_to) > window_to:
                    raise VendorCategoryError(
                        ERROR_VALIDITY_INVALID,
                        '授权失效日超出临时供应商有效期上限', 'valid_to')

        source = str(data.get('source')
                     or (existing or {}).get('source') or 'manual').strip()
        if source not in SOURCES:
            raise VendorCategoryError(
                ERROR_INVALID_FIELD, 'source 非法: %s' % source, 'source')

        is_preferred = _as_bool(
            data.get('is_preferred',
                     (existing or {}).get('is_preferred', 0)))

        return {
            'valid_from': valid_from,
            'valid_to': valid_to,
            'source': source,
            'is_preferred': is_preferred,
        }

    def check_preferred(self, relation_id: Any, supplier_category_id: Any,
                        exclude_id: Any = None) -> bool:
        """首选唯一性（品类 + 法人，VC-R13）；重复抛错，通过返回 True。"""
        relation = self._load_relation(relation_id)
        sql = (
            'SELECT vc.id FROM %s vc JOIN %s pr ON pr.id = vc.vendor_relation_id '
            'WHERE vc.supplier_category_id = ? AND vc.is_preferred = 1' % (
                TABLE, RELATION_TABLE))
        params: List[Any] = [_as_int(supplier_category_id)]
        le_org_id = _as_int(relation.get('le_org_id'))
        if le_org_id is None:
            sql += ' AND pr.le_org_id IS NULL'
        else:
            sql += ' AND pr.le_org_id = ?'
            params.append(le_org_id)
        exclude = _as_int(exclude_id)
        if exclude is not None:
            sql += ' AND vc.id <> ?'
            params.append(exclude)
        rows = self.ds.query(sql, params)
        if rows:
            raise VendorCategoryError(
                ERROR_PREFERRED_DUPLICATE,
                '同一品类同一法人只能有一个首选供应商',
                'is_preferred')
        return True

    # ------------------------------------------------------------------ 写入
    def validate_create(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """创建前校验（通用 CRUD 与领域服务共用）。"""
        data = dict(payload or {})
        if data.get('status') not in (None, '', 'pending'):
            raise VendorCategoryError(
                ERROR_PROTECTED_FIELD, '新建授权状态固定为待审批', 'status')

        relation = self._load_relation(data.get('vendor_relation_id'))
        category = self._load_supplier_category(data.get('supplier_category_id'))
        relation_id = int(relation['id'])
        category_id = int(category['id'])

        if self._find_by_pair(relation_id, category_id):
            raise VendorCategoryError(
                ERROR_DUPLICATE,
                '该供应商在此品类已有授权记录，请使用重新申请(reapply)',
                'supplier_category_id')

        grant = self._normalize_grant(relation, category, data)
        if grant['is_preferred']:
            self.check_preferred(relation_id, category_id)

        return {
            'vendor_relation_id': relation_id,
            'supplier_category_id': category_id,
            **grant,
            'status': 'pending',
            'status_reason': None,
            'remark': data.get('remark'),
        }

    def create(self, payload: Dict[str, Any],
               actor: Any = None) -> Dict[str, Any]:
        record = self.validate_create(payload)
        record.update({
            'created_at': _now_text(),
            'created_by': actor,
            'updated_by': actor,
        })
        new_id = self.ds.insert(TABLE, record)
        return self._load(new_id)

    def update(self, category_id: Any,
               payload: Dict[str, Any]) -> Dict[str, Any]:
        existing = self._load(category_id)
        cid = int(existing['id'])
        data = dict(payload or {})
        for key in PROTECTED_FIELDS:
            if key in data and _differs(existing.get(key), data.get(key)):
                raise VendorCategoryError(
                    ERROR_PROTECTED_FIELD,
                    '%s 只能通过授权动作修改' % key, key)

        fields: Dict[str, Any] = {}
        if 'remark' in data:
            fields['remark'] = data.get('remark')
        if 'source' in data:
            source = str(data.get('source') or '').strip()
            if source not in SOURCES:
                raise VendorCategoryError(
                    ERROR_INVALID_FIELD, 'source 非法: %s' % source, 'source')
            fields['source'] = source
        if 'is_preferred' in data:
            preferred = _as_bool(data.get('is_preferred'))
            if preferred:
                self.check_preferred(
                    existing.get('vendor_relation_id'),
                    existing.get('supplier_category_id'), exclude_id=cid)
            fields['is_preferred'] = preferred

        if fields:
            columns = ', '.join('%s = ?' % key for key in fields)
            self.ds.execute(
                'UPDATE %s SET %s WHERE id = ?' % (TABLE, columns),
                list(fields.values()) + [cid])
        return self._load(cid)

    # ------------------------------------------------------------------ 状态
    def approve(self, category_id: Any, actor: Any = None) -> Dict[str, Any]:
        row = self._load(category_id)
        if row.get('status') != 'pending':
            raise VendorCategoryError(
                ERROR_APPROVAL_FORBIDDEN, '仅待审批记录可批准', 'status')
        if actor in (None, ''):
            raise VendorCategoryError(
                ERROR_APPROVAL_FORBIDDEN, '审批人不能为空', 'approved_by')

        relation = self._load_relation(row.get('vendor_relation_id'))
        category = self._load_supplier_category(row.get('supplier_category_id'))
        self._normalize_grant(relation, category, {}, existing=row)

        valid_to = _as_date(row.get('valid_to'))
        if valid_to is not None and valid_to < _today():
            raise VendorCategoryError(
                ERROR_EXPIRED, '授权失效日已过，不能批准', 'valid_to')
        if _as_bool(row.get('is_preferred')):
            self.check_preferred(
                row.get('vendor_relation_id'),
                row.get('supplier_category_id'), exclude_id=row.get('id'))

        return self._apply(category_id, 'approve', extra_fields={
            'approved_by': actor,
            'approved_at': _now_text(),
            'status_reason': None,
        })

    def reject(self, category_id: Any, reason: str, actor: Any = None,
               reason_code: str = REASON_APPROVER_REJECT) -> Dict[str, Any]:
        reason = str(reason or '').strip()
        if not reason:
            raise VendorCategoryError(
                ERROR_REASON_REQUIRED, '拒绝必须填写原因', 'status_reason')
        return self._apply(category_id, 'reject',
                           extra_fields={'status_reason': reason},
                           reason_code=reason_code)

    def suspend(self, category_id: Any, reason: str, actor: Any = None,
                reason_code: str = REASON_MANUAL_SUSPEND) -> Dict[str, Any]:
        reason = str(reason or '').strip()
        if not reason:
            raise VendorCategoryError(
                ERROR_REASON_REQUIRED, '挂起必须填写原因', 'status_reason')
        return self._apply(category_id, 'suspend',
                           extra_fields={'status_reason': reason},
                           reason_code=reason_code)

    def resume(self, category_id: Any, actor: Any = None) -> Dict[str, Any]:
        row = self._load(category_id)
        valid_to = _as_date(row.get('valid_to'))
        if valid_to is not None and valid_to < _today():
            raise VendorCategoryError(
                ERROR_EXPIRED, '授权已过期，只能重新申请', 'valid_to')
        return self._apply(category_id, 'resume',
                           extra_fields={'status_reason': None})

    def revoke(self, category_id: Any, reason: str, actor: Any = None,
               reason_code: str = REASON_MANUAL_REVOKE) -> Dict[str, Any]:
        reason = str(reason or '').strip()
        if not reason:
            raise VendorCategoryError(
                ERROR_REASON_REQUIRED, '撤销必须填写原因', 'status_reason')
        return self._apply(category_id, 'revoke',
                           extra_fields={'status_reason': reason},
                           reason_code=reason_code)

    def expire(self, category_id: Any, reason: str = '授权已到期',
               reason_code: str = REASON_EXPIRED_BY_JOB,
               actor: Any = None) -> Dict[str, Any]:
        return self._apply(category_id, 'expire',
                           extra_fields={'status_reason': str(reason or '')},
                           reason_code=reason_code)

    def reapply(self, category_id: Any, valid_from: Any = None,
                valid_to: Any = None, actor: Any = None) -> Dict[str, Any]:
        """重新申请（rejected/expired/revoked → pending）。

        日期只能经动作调整：默认将已过期的生效日顺延到今日，失效日保持
        未过期值，否则清空（长期），避免重新申请后再次因过期被拒。
        """
        row = self._load(category_id)
        if row.get('status') not in ('rejected', 'expired', 'revoked'):
            raise VendorCategoryError(
                ERROR_INVALID_TRANSITION,
                '当前状态 %s 不可重新申请' % row.get('status'), 'status')
        new_from = _as_date_text(valid_from) or (
            row.get('valid_from') if _as_date(row.get('valid_from')) and
            _as_date(row.get('valid_from')) >= _today()
            else _today().isoformat())
        if valid_to is not None:
            new_to = _as_date_text(valid_to)
        else:
            current_to = _as_date(row.get('valid_to'))
            new_to = current_to.isoformat() if (
                current_to and current_to >= _today()) else None
        if new_to and _as_date(new_from) > _as_date(new_to):
            raise VendorCategoryError(
                ERROR_VALIDITY_INVALID, '生效日不能晚于失效日', 'valid_to')
        return self._apply(category_id, 'reapply', extra_fields={
            'status_reason': None,
            'approved_by': None,
            'approved_at': None,
            'valid_from': new_from,
            'valid_to': new_to,
        })

    def _apply(self, category_id: Any, action: str, *,
               extra_fields: Optional[Dict[str, Any]] = None,
               reason_code: Optional[str] = None) -> Dict[str, Any]:
        row = self._load(category_id)
        cid = int(row['id'])
        try:
            apply_state(
                self.ds, OBJECT, TABLE, action, cid,
                extra_fields=extra_fields,
                reason_code=reason_code,
                status_column='status',
                updated_at_column=None,
                record=row)
        except TransitionConflict as exc:
            raise VendorCategoryError(
                ERROR_INVALID_TRANSITION, str(exc), 'status') from exc
        return self._load(cid)

    def delete(self, category_id: Any) -> bool:
        row = self._load(category_id)
        self.assert_deletable(row)
        self.ds.execute('DELETE FROM %s WHERE id = ?' % TABLE, [int(row['id'])])
        return True

    def assert_deletable(self, category: Any) -> None:
        row = category if isinstance(category, dict) else self._load(category)
        if row.get('status') not in DELETABLE_STATUSES:
            raise VendorCategoryError(
                ERROR_IN_USE, '仅待审批/已拒绝/已撤销可删除，生效态请先撤销',
                'status')

    # ------------------------------------------------------------------ 判定
    def is_authorized(self, vendor_relation_id: Any,
                      supplier_category_id: Any,
                      on_date: Any = None,
                      context: Optional[Dict[str, Any]] = None
                      ) -> Dict[str, Any]:
        """唯一授权判定入口（GATE-R02/R03/R04 的 ASL 部分）。

        ``context`` 支持 ``has_contract``（是否已关联生效采购合同）。
        返回 ``{decision: allow|deny, reason, as_of, asl_id,
        supplier_category_id}``。
        """
        as_of = _as_date(on_date) or _today()
        result = {
            'decision': 'deny',
            'reason': None,
            'as_of': as_of.isoformat(),
            'asl_id': None,
            'supplier_category_id': _as_int(supplier_category_id),
        }
        try:
            relation = self._load_relation(vendor_relation_id)
        except VendorCategoryError:
            result['reason'] = REASON_VENDOR_STAGE_INVALID
            return result
        stage = str(relation.get('lifecycle_stage') or '')
        if stage not in VENDOR_STAGES:
            result['reason'] = REASON_VENDOR_STAGE_INVALID
            return result

        try:
            category = self._load_supplier_category(supplier_category_id)
        except VendorCategoryError:
            result['reason'] = REASON_SUPPLIER_CATEGORY_INACTIVE
            return result
        if category.get('status') != 'active':
            result['reason'] = REASON_SUPPLIER_CATEGORY_INACTIVE
            return result

        # 平台硬红线 → 品类策略（spec §4.4 固定顺序）
        has_contract = bool((context or {}).get('has_contract'))
        if stage == 'temporary' and has_contract:
            result['reason'] = REASON_SUPPLIER_TEMPORARY_CONTRACT_FORBIDDEN
            return result
        if (stage == 'temporary'
                and not _as_bool(category.get('is_temporary_vendor_allowed'))):
            result['reason'] = REASON_VENDOR_CATEGORY_TEMPORARY_FORBIDDEN
            return result
        if (context is not None
                and _as_bool(category.get('is_contract_required'))
                and not has_contract):
            result['reason'] = REASON_SUPPLIER_CATEGORY_CONTRACT_REQUIRED
            return result

        rows = self.ds.query(
            'SELECT id, status, valid_from, valid_to FROM %s '
            'WHERE vendor_relation_id = ? AND supplier_category_id = ?' % TABLE,
            [int(relation['id']), int(category['id'])])
        row = dict(rows[0]) if rows else None
        if row is None or row.get('status') != 'approved':
            result['reason'] = REASON_VENDOR_CATEGORY_NOT_APPROVED
            result['asl_id'] = row.get('id') if row else None
            return result

        result['asl_id'] = row.get('id')
        valid_from = _as_date(row.get('valid_from'))
        valid_to = _as_date(row.get('valid_to'))
        if valid_from and as_of < valid_from:
            result['reason'] = REASON_VENDOR_CATEGORY_EXPIRED
            return result
        if valid_to and as_of > valid_to:
            result['reason'] = REASON_VENDOR_CATEGORY_EXPIRED
            return result

        result['decision'] = 'allow'
        return result

    # ------------------------------------------------------------------ 联动
    def on_vendor_stage_changed(self, vendor_relation_id: Any,
                                from_stage: Optional[str],
                                to_stage: Optional[str],
                                reason: str = '',
                                actor: Any = 'system') -> Dict[str, int]:
        """生命周期阶段变更后的 ASL 联动（LINK-R01/R02/R04/R05）。"""
        counts = {'suspended': 0, 'revoked': 0, 'expired': 0,
                  'validity_reset': 0}
        if not self._table_available():
            return counts
        rid = _as_int(vendor_relation_id)
        if rid is None:
            return counts
        rows = [dict(row) for row in self.ds.query(
            'SELECT id, status, source, valid_to FROM %s '
            'WHERE vendor_relation_id = ?' % TABLE, [rid])]
        if not rows:
            return counts

        if to_stage == 'suspended':
            for row in rows:
                if row.get('status') != 'approved':
                    continue
                self.suspend(
                    row['id'], reason or '供应商已挂起', actor=actor,
                    reason_code=REASON_VENDOR_SUSPENDED)
                counts['suspended'] += 1
            return counts

        if to_stage in ('blacklisted', 'exited'):
            code = (REASON_VENDOR_BLACKLISTED if to_stage == 'blacklisted'
                    else REASON_VENDOR_EXITED)
            default_reason = ('供应商已进入黑名单'
                              if to_stage == 'blacklisted' else '供应商已退出')
            for row in rows:
                if row.get('status') not in ACTIVE_STATUSES:
                    continue
                self.revoke(
                    row['id'], reason or default_reason, actor=actor,
                    reason_code=code)
                counts['revoked'] += 1
            return counts

        if from_stage == 'temporary' and to_stage == 'qualified':
            # 临时转合格：临时授权重设有效期为长期，状态保持 approved
            for row in rows:
                if (row.get('source') == 'temporary_grant'
                        and row.get('status') == 'approved'
                        and row.get('valid_to') is not None):
                    self.ds.execute(
                        'UPDATE %s SET valid_to = NULL WHERE id = ?' % TABLE,
                        [row['id']])
                    counts['validity_reset'] += 1
            return counts

        if from_stage == 'temporary' and to_stage == 'prospective':
            # 临时期结束：临时授权置 expired（LINK-R04）
            for row in rows:
                if (row.get('source') == 'temporary_grant'
                        and row.get('status') in ('approved', 'suspended')):
                    self.expire(
                        row['id'], reason or '临时供应商资格到期',
                        reason_code=REASON_TEMPORARY_EXPIRED, actor=actor)
                    counts['expired'] += 1
            return counts

        return counts

    def sync_stage_mismatches(self) -> Dict[str, int]:
        """回填：把已挂起/拉黑/退出供应商名下的存量 ASL 对齐（LINK-R01/R02）。"""
        counts = {'suspended': 0, 'revoked': 0, 'expired': 0,
                  'validity_reset': 0}
        if not self._table_available():
            return counts
        rows = self.ds.query(
            'SELECT DISTINCT vc.vendor_relation_id AS rid, '
            'pr.lifecycle_stage AS stage FROM %s vc '
            'JOIN %s pr ON pr.id = vc.vendor_relation_id '
            "WHERE vc.status IN ('pending', 'approved', 'suspended')"
            % (TABLE, RELATION_TABLE))
        for row in rows:
            stage = row.get('stage')
            if stage not in ('suspended', 'blacklisted', 'exited'):
                continue
            result = self.on_vendor_stage_changed(
                row.get('rid'), stage, stage)
            for key in counts:
                counts[key] += result.get(key, 0)
        return counts

    def expire_due(self, on_date: Any = None) -> List[int]:
        """到期作业：扫描 approved / suspended 且 valid_to 已过的 ASL 并置 expired。"""
        if not self._table_available():
            return []
        as_of = _as_date(on_date) or _today()
        rows = self.ds.query(
            "SELECT id, valid_to FROM %s "
            "WHERE status IN ('approved', 'suspended') "
            'AND valid_to IS NOT NULL' % TABLE)
        expired: List[int] = []
        for row in rows:
            valid_to = _as_date(row.get('valid_to'))
            if valid_to is None or valid_to >= as_of:
                continue
            try:
                self.expire(row['id'], reason='授权已到期',
                            reason_code=REASON_EXPIRED_BY_JOB)
            except VendorCategoryError:
                continue
            expired.append(int(row['id']))
        return expired


__all__ = [
    'ERROR_APPROVAL_FORBIDDEN', 'ERROR_DUPLICATE', 'ERROR_EXPIRED',
    'ERROR_INVALID_FIELD', 'ERROR_INVALID_TRANSITION', 'ERROR_IN_USE',
    'ERROR_NOT_FOUND', 'ERROR_PREFERRED_DUPLICATE', 'ERROR_PROTECTED_FIELD',
    'ERROR_REASON_REQUIRED', 'ERROR_SUPPLIER_CATEGORY_INACTIVE',
    'ERROR_TEMPORARY_FORBIDDEN', 'ERROR_VALIDITY_INVALID',
    'ERROR_VENDOR_ONLY', 'ERROR_VENDOR_STAGE_INVALID',
    'REASON_APPROVER_REJECT', 'REASON_EXPIRED_BY_JOB', 'REASON_MANUAL_REVOKE',
    'REASON_MANUAL_SUSPEND', 'REASON_TEMPORARY_EXPIRED',
    'REASON_VENDOR_BLACKLISTED', 'REASON_VENDOR_EXITED',
    'REASON_VENDOR_SUSPENDED', 'VendorCategoryError', 'VendorCategoryService',
]