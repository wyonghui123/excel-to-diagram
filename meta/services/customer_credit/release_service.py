# -*- coding: utf-8 -*-
"""客户信用特批服务：申请 / 撤销 / 审批回写 / 一次性消费 / 过期派生。

关键规则（spec §6.3 / FR-005 / FR-007）:
  · 仅 enforcement_mode='enforce'、重算当前仍为 require_approval 时可创建；
  · frozen / block 强度拒绝创建（block 无特批旁路）；
  · source_fingerprint 与阻断日志指纹一致；check_log_id 必填；
  · 同 (source_doc_type, source_doc_id) 存在未消费 pending/approved 时拒绝重复创建；
  · status 存储枚举不含 expired —— 过期由 valid_until 与当前时间实时派生；
  · consumed 仅由最终动作（order_confirm / invoice_post）成功事务写入并带 consumed_at；
    重复消费拒绝；
  · 特批不修改信用档案。
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from meta.core.tenant_sql_guard import tenant_condition
from meta.services.customer_credit.common import (
    CustomerCreditError,
    RELEASE_TABLE,
    gen_no,
    json_dumps,
    json_loads,
    jsonable,
    now_local,
    now_text,
    parse_datetime_text,
    q4_num,
    table_exists,
)
from meta.services.customer_credit.fingerprint import load_source_doc
from meta.services.customer_credit.settings import (
    MODE_ENFORCE,
    CreditSettings,
    load_settings,
)

logger = logging.getLogger(__name__)

CONSUME_ACTIONS = ('order_confirm', 'invoice_post')


def _int_or_none(value: Any) -> Optional[int]:
    if value in (None, ''):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _tenant_condition(ds, table: str, prefix: str = ''):
    clause, params = tenant_condition(table, ds, column_prefix=prefix)
    return clause, list(params or [])


def _and_tenant(clause: str) -> str:
    return (' AND ' + clause) if clause else ''


class ReleaseService:
    def __init__(self, ds, settings: Optional[CreditSettings] = None):
        self.ds = ds
        self._settings = settings

    def _current_settings(self, settings: Optional[CreditSettings] = None) -> CreditSettings:
        # 不缓存控制参数：每次操作读取最新值（灰度切换 enforce/shadow 无需重启服务）
        return settings or self._settings or load_settings(self.ds)

    # ------------------------------------------------------------------ 读取
    def get_request(self, request_id: Any) -> Optional[Dict[str, Any]]:
        clause, tparams = _tenant_condition(self.ds, RELEASE_TABLE)
        rows = self.ds.query(
            'SELECT * FROM %s WHERE id = ?%s'
            % (RELEASE_TABLE, _and_tenant(clause)),
            [int(request_id)] + tparams)
        return rows[0] if rows else None

    def _require_request(self, request_id: Any) -> Dict[str, Any]:
        row = self.get_request(request_id)
        if row is None:
            raise CustomerCreditError(
                'CREDIT_RELEASE_NOT_FOUND', '特批申请不存在: %s' % request_id)
        return row

    def is_expired(self, row: Dict[str, Any], settings: Optional[CreditSettings] = None) -> bool:
        valid_until = row.get('valid_until')
        if valid_until in (None, ''):
            return False
        settings = self._current_settings(settings)
        dt = parse_datetime_text(valid_until, settings.business_timezone)
        if dt is None:
            return True
        return dt < now_local(settings.business_timezone)

    def present_request(self, row: Dict[str, Any],
                        settings: Optional[CreditSettings] = None) -> Dict[str, Any]:
        """补充实时派生字段（expired 不落库）。"""
        settings = self._current_settings(settings)
        expired = self.is_expired(row, settings)
        data = dict(row)
        data['is_expired'] = expired
        data['display_status'] = ('expired' if expired
                                  and str(row.get('status')) == 'approved'
                                  else row.get('status'))
        data['can_consume'] = (
            str(row.get('status')) == 'approved'
            and row.get('consumed_at') in (None, '') and not expired)
        if 'snapshot_json' in data and isinstance(data['snapshot_json'], str):
            data['snapshot_json'] = json_loads(data['snapshot_json'])
        return data

    def find_valid_release(self, customer_account_id: Any, sales_org_id: Any,
                           source_doc_type: str, source_doc_id: Any,
                           fingerprint: str) -> Optional[Dict[str, Any]]:
        """唯一有效判定：approved + 未消费 + 未过期 + 指纹匹配 + 作用域一致。"""
        cid = _int_or_none(customer_account_id)
        sid = _int_or_none(sales_org_id)
        if cid is None or source_doc_id in (None, '') or not fingerprint:
            return None
        clause, tparams = _tenant_condition(self.ds, RELEASE_TABLE)
        rows = self.ds.query(
            "SELECT * FROM %s WHERE customer_account_id = ? "
            "AND source_doc_type = ? AND source_doc_id = ? "
            "AND status = 'approved' AND consumed_at IS NULL "
            "AND source_fingerprint = ?%s ORDER BY id DESC"
            % (RELEASE_TABLE, _and_tenant(clause)),
            [cid, str(source_doc_type), int(source_doc_id), str(fingerprint)]
            + tparams)
        settings = self._current_settings()
        for row in rows or []:
            row_sid = _int_or_none(row.get('sales_org_id'))
            if (row_sid or None) != (sid or None):
                continue
            if self.is_expired(row, settings):
                continue
            return row
        return None

    def list_active_for_source(self, source_doc_type: str,
                               source_doc_id: Any) -> List[Dict[str, Any]]:
        clause, tparams = _tenant_condition(self.ds, RELEASE_TABLE)
        rows = self.ds.query(
            "SELECT * FROM %s WHERE source_doc_type = ? AND source_doc_id = ? "
            "AND status IN ('pending', 'approved') AND consumed_at IS NULL%s "
            "ORDER BY id DESC" % (RELEASE_TABLE, _and_tenant(clause)),
            [str(source_doc_type), int(source_doc_id)] + tparams)
        return list(rows or [])

    # ------------------------------------------------------------------ 申请
    def create_request(self, source_doc_type: str, source_doc_id: Any,
                       reason: Any, *, actor_id: Any = None,
                       valid_until: Any = None, as_of_date: Any = None,
                       settings: Optional[CreditSettings] = None
                       ) -> Dict[str, Any]:
        settings = self._current_settings(settings)
        if settings.enforcement_mode != MODE_ENFORCE:
            raise CustomerCreditError(
                'CREDIT_RELEASE_INVALID',
                '仅 enforcement_mode=enforce 时可创建特批（当前 %s）'
                % settings.enforcement_mode,
                {'enforcement_mode': settings.enforcement_mode})

        reason_text = str(reason or '').strip()
        if len(reason_text) < 5:
            raise CustomerCreditError(
                'CREDIT_RELEASE_VALIDATION', '申请原因必填且至少 5 个字符',
                {'field': 'reason'})

        valid_until_text = None
        if valid_until not in (None, ''):
            parsed = parse_datetime_text(valid_until, settings.business_timezone)
            if parsed is None:
                raise CustomerCreditError(
                    'CREDIT_RELEASE_VALIDATION', 'valid_until 时间格式非法',
                    {'field': 'valid_until'})
            if parsed <= now_local(settings.business_timezone):
                raise CustomerCreditError(
                    'CREDIT_RELEASE_VALIDATION', 'valid_until 必须晚于当前时间',
                    {'field': 'valid_until'})
            valid_until_text = parsed.strftime('%Y-%m-%d %H:%M:%S')

        # 指纹 + 作用域（从源单派生，不信任调用方）
        doc = load_source_doc(self.ds, source_doc_type, source_doc_id)
        header = doc['header']
        cid = _int_or_none(doc.get('customer_account_id')
                           or header.get('customer_account_id'))
        sid = _int_or_none(doc.get('sales_org_id'))
        doc_id = int(doc['id'])
        fingerprint = doc['fingerprint']

        # 重复未消费申请校验（先查，避免生成无意义日志）
        active = self.list_active_for_source(source_doc_type, doc_id)
        if active:
            raise CustomerCreditError(
                'CREDIT_RELEASE_DUPLICATE',
                '该单据已存在未消费的特批申请 %s（status=%s）'
                % (active[0].get('request_no'), active[0].get('status')),
                {'existing_request_id': active[0].get('id'),
                 'existing_request_no': active[0].get('request_no'),
                 'existing_status': active[0].get('status')})

        # 服务重新检查并落阻断检查日志快照
        from meta.services.customer_credit.check_service import (
            CustomerCreditCheckService,
        )
        if source_doc_type == 'sales_order':
            status = str(header.get('status') or '')
            simulate_action = 'submit' if status == 'draft' else 'confirm'
        else:
            simulate_action = 'post'
        check = CustomerCreditCheckService(
            self.ds, settings=settings).simulate(
                source_doc_type, doc_id, simulate_action,
                operator_id=_int_or_none(actor_id), as_of_date=as_of_date)
        if check.get('skipped'):
            raise CustomerCreditError(
                'CREDIT_RELEASE_INVALID', '当前执行模式为 off，不创建特批')
        decision = check['decision']
        reason_code = check.get('reason_code')
        if decision == 'released':
            raise CustomerCreditError(
                'CREDIT_RELEASE_DUPLICATE',
                '该单据已命中有效特批，无需重复创建',
                {'existing_request_id': check.get('release_request_id')})
        if decision != 'require_approval':
            if reason_code in ('FROZEN', 'NO_PROFILE',
                               'CURRENCY_RATE_MISSING') or decision == 'block':
                raise CustomerCreditError(
                    'CREDIT_RELEASE_NOT_ALLOWED',
                    '当前决策为 %s（reason=%s），不提供特批旁路'
                    % (decision, reason_code),
                    {'decision': decision, 'reason_code': reason_code,
                     'check_log_id': check.get('check_log_id')})
            raise CustomerCreditError(
                'CREDIT_RELEASE_NOT_REQUIRED',
                '当前无需特批（decision=%s, reason=%s）'
                % (decision, reason_code),
                {'decision': decision, 'reason_code': reason_code,
                 'check_log_id': check.get('check_log_id')})

        check_log_id = check.get('check_log_id')
        if check_log_id is None:
            raise CustomerCreditError(
                'CREDIT_RELEASE_INVALID', '创建特批需先产生阻断检查日志')
        # 指纹一致性（check 与实际加载同源；显式再断言一次）
        if check.get('source_fingerprint') and check['source_fingerprint'] != fingerprint:
            raise CustomerCreditError(
                'CREDIT_RELEASE_FINGERPRINT_MISMATCH',
                '源单指纹与检查日志指纹不一致，拒绝创建特批')

        snapshot = {
            'schema_version': 1,
            'check_log_id': check_log_id,
            'check_no': check.get('check_no'),
            'source_fingerprint': fingerprint,
            'rule_results': check.get('rule_results_json'),
            'exposure_detail': check.get('exposure_detail_json'),
        }
        now = now_text()
        row = {
            'request_no': gen_no('CCR'),
            'customer_account_id': int(cid),
            'sales_org_id': int(sid) if sid is not None else None,
            'source_doc_type': str(source_doc_type),
            'source_doc_id': doc_id,
            'source_fingerprint': fingerprint,
            'check_log_id': int(check_log_id),
            'requested_amount_base': (q4_num(check['doc_amount_base'])
                                      if check.get('doc_amount_base') is not None
                                      else None),
            'projected_exposure_base': (
                q4_num(check['projected_exposure_base'])
                if check.get('projected_exposure_base') is not None else None),
            'reason': reason_text,
            'status': 'pending',
            'approval_task_id': None,
            'valid_until': valid_until_text,
            'snapshot_json': json_dumps(snapshot),
            'created_at': now,
            'updated_at': now,
        }
        request_id = self.ds.insert(RELEASE_TABLE, row)
        request_id = int(request_id) if request_id is not None else None
        if request_id is None:
            clause, tparams = _tenant_condition(self.ds, RELEASE_TABLE)
            rows = self.ds.query(
                'SELECT id FROM %s WHERE request_no = ?%s'
                % (RELEASE_TABLE, _and_tenant(clause)),
                [row['request_no']] + tparams)
            request_id = int(rows[0]['id']) if rows else None
        if request_id is not None:
            task_id = self._create_approval_task(request_id, actor_id)
            if task_id:
                clause, tparams = _tenant_condition(self.ds, RELEASE_TABLE)
                self.ds.execute(
                    'UPDATE %s SET approval_task_id = ?, updated_at = ? WHERE id = ?%s'
                    % (RELEASE_TABLE, _and_tenant(clause)),
                    [str(task_id), now_text(), request_id] + tparams)
        return self.present_request(self._require_request(request_id))

    def _create_approval_task(self, request_id: int, actor_id: Any) -> Optional[str]:
        try:
            from meta.services.approval_task_service import ApprovalTaskService
            task_id = ApprovalTaskService(self.ds).create_task(
                'customer_credit_release_request', request_id,
                actor=str(actor_id or ''))
            if task_id:
                return str(task_id)
        except Exception as exc:  # noqa: BLE001 - 审批任务为平台能力，缺失时降级记录
            logger.warning('[customer_credit] 审批任务创建降级 request=%s: %s',
                           request_id, exc)
        # 兜底：直接登记 tasks(type=approval)，保证审批任务语义不丢
        try:
            if not table_exists(self.ds, 'tasks'):
                return None
            import uuid
            task_id = uuid.uuid4().hex
            self.ds.insert('tasks', {
                'id': task_id,
                'title': '客户信用特批 #%s' % request_id,
                'type': 'approval',
                'status': 'pending',
                'priority': 'P1',
                'executor_type': 'role',
                'approver_selection': None,
                'doc_ref_type': 'customer_credit_release_request',
                'doc_ref_id': str(request_id),
                'inputs': json_dumps({
                    'id': request_id,
                    'approve_permission': 'customer_credit_release_request:approve',
                }),
                'created_by': str(actor_id) if actor_id else None,
                'created_at': now_text(),
                'updated_at': now_text(),
            })
            return task_id
        except Exception as exc:  # noqa: BLE001
            logger.warning('[customer_credit] 审批任务兜底登记失败 request=%s: %s',
                           request_id, exc)
            return None

    # ------------------------------------------------------------------ 撤销
    def cancel_request(self, request_id: Any, *, actor_id: Any = None,
                       reason: Any = None) -> Dict[str, Any]:
        row = self._require_request(request_id)
        status = str(row.get('status') or '')
        if status == 'cancelled':
            return self.present_request(row)
        if status not in ('pending', 'approved'):
            raise CustomerCreditError(
                'CREDIT_RELEASE_STATE_INVALID',
                '当前状态 %s 不可撤销' % status,
                {'request_id': int(row['id']), 'status': status})
        if row.get('consumed_at') not in (None, ''):
            raise CustomerCreditError(
                'CREDIT_RELEASE_STATE_INVALID', '特批已消费，不可撤销',
                {'request_id': int(row['id']), 'status': status})
        clause, tparams = _tenant_condition(self.ds, RELEASE_TABLE)
        self.ds.execute(
            "UPDATE %s SET status = 'cancelled', updated_at = ? WHERE id = ?%s"
            % (RELEASE_TABLE, _and_tenant(clause)),
            [now_text(), int(row['id'])] + tparams)
        self._cancel_approval_task(row.get('approval_task_id'))
        return self.present_request(self._require_request(row['id']))

    def _cancel_approval_task(self, task_id: Any) -> None:
        if task_id in (None, '') or not table_exists(self.ds, 'tasks'):
            return
        try:
            clause, tparams = _tenant_condition(self.ds, 'tasks')
            and_t = (' AND ' + clause) if clause else ''
            self.ds.execute(
                "UPDATE tasks SET status = 'cancelled', updated_at = ? "
                "WHERE id = ? AND status IN ('pending', 'claimed', 'in_progress')%s"
                % and_t,
                [now_text(), str(task_id)] + tparams)
        except Exception as exc:  # noqa: BLE001
            logger.warning('[customer_credit] 关闭审批任务降级 task=%s: %s',
                           task_id, exc)

    # ------------------------------------------------------------------ 审批回调
    def on_approved(self, request_id: Any, *, approver_id: Any = None,
                    task_id: Any = None, comment: Any = None) -> Dict[str, Any]:
        row = self._require_request(request_id)
        status = str(row.get('status') or '')
        if status == 'approved':
            return self.present_request(row)
        if status != 'pending':
            raise CustomerCreditError(
                'CREDIT_RELEASE_STATE_INVALID',
                '仅待审批特批可通过（当前 %s）' % status,
                {'request_id': int(row['id']), 'status': status})
        now = now_text()
        sets = "status = 'approved', approved_at = ?, updated_at = ?"
        params: List[Any] = [now, now]
        approver = _int_or_none(approver_id)
        if approver is not None:
            sets += ', approver_id = ?'
            params.append(approver)
        if task_id not in (None, ''):
            sets += ', approval_task_id = COALESCE(approval_task_id, ?)'
            params.append(str(task_id)[:64])
        params.append(int(row['id']))
        clause, tparams = _tenant_condition(self.ds, RELEASE_TABLE)
        self.ds.execute(
            'UPDATE %s SET %s WHERE id = ?%s'
            % (RELEASE_TABLE, sets, _and_tenant(clause)),
            tuple(params) + tuple(tparams))
        return self.present_request(self._require_request(row['id']))

    def on_rejected(self, request_id: Any, *, reject_reason: Any = None,
                    approver_id: Any = None, task_id: Any = None) -> Dict[str, Any]:
        row = self._require_request(request_id)
        status = str(row.get('status') or '')
        if status == 'rejected':
            return self.present_request(row)
        if status != 'pending':
            raise CustomerCreditError(
                'CREDIT_RELEASE_STATE_INVALID',
                '仅待审批特批可驳回（当前 %s）' % status,
                {'request_id': int(row['id']), 'status': status})
        now = now_text()
        sets = "status = 'rejected', reject_reason = ?, updated_at = ?"
        params: List[Any] = [
            str(reject_reason).strip() if reject_reason not in (None, '') else None,
            now]
        approver = _int_or_none(approver_id)
        if approver is not None:
            sets += ', approver_id = ?'
            params.append(approver)
        params.append(int(row['id']))
        clause, tparams = _tenant_condition(self.ds, RELEASE_TABLE)
        self.ds.execute(
            'UPDATE %s SET %s WHERE id = ?%s'
            % (RELEASE_TABLE, sets, _and_tenant(clause)),
            tuple(params) + tuple(tparams))
        return self.present_request(self._require_request(row['id']))

    # ------------------------------------------------------------------ 消费
    def consume_release(self, request_id: Any, action: str) -> Dict[str, Any]:
        if action not in CONSUME_ACTIONS:
            raise CustomerCreditError(
                'CREDIT_RELEASE_INVALID', '不支持的消费动作: %r' % (action,))
        row = self._require_request(request_id)
        if row.get('consumed_at') not in (None, '') or str(row.get('status')) == 'consumed':
            raise CustomerCreditError(
                'CREDIT_RELEASE_DUPLICATE_CONSUME',
                '特批已消费，禁止重复消费',
                {'request_id': int(row['id']), 'consumed_at': row.get('consumed_at')})
        status = str(row.get('status') or '')
        if status != 'approved':
            raise CustomerCreditError(
                'CREDIT_RELEASE_STATE_INVALID',
                '仅已批准且未消费的特批可消费（当前 %s）' % status,
                {'request_id': int(row['id']), 'status': status})
        if self.is_expired(row):
            raise CustomerCreditError(
                'CREDIT_RELEASE_EXPIRED', '特批已过期，不可消费',
                {'request_id': int(row['id']), 'valid_until': row.get('valid_until')})
        now = now_text()
        clause, tparams = _tenant_condition(self.ds, RELEASE_TABLE)
        self.ds.execute(
            "UPDATE %s SET status = 'consumed', consumed_at = ?, "
            "consumed_by_action = ?, updated_at = ? "
            "WHERE id = ? AND status = 'approved' AND consumed_at IS NULL%s"
            % (RELEASE_TABLE, _and_tenant(clause)),
            [now, action, now, int(row['id'])] + tparams)
        return self.present_request(self._require_request(row['id']))


__all__ = ['ReleaseService', 'CONSUME_ACTIONS']
