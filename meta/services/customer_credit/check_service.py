# -*- coding: utf-8 -*-
"""客户信用检查服务（P0）—— 决策矩阵 + 规则评估 + 快照日志 + 特批匹配/消费。

入口：
  · check_order(order_id, action, ...)        订单 submit/confirm 守卫
  · check_invoice(invoice_id, ...)            发票 post 守卫
  · simulate(source_doc_type, source_doc_id, action, ...) 仅试算（写 simulate 日志）
  · run_check(...)                            通用执行

不变量（spec §3.7）:
  · action_allowed = enforcement_mode in ('off','shadow') OR decision in ('pass','warn','released')
  · profile_id IS NULL ⇔ profile_scope='NONE'
  · decision='released' ⇒ release_request_id 必填且指向有效 approved 特批
  · off 分支不计算、不写日志
  · 同一 ExposureResult + decision 一次序列化到结构化列与两份 JSON
"""
from __future__ import annotations

import logging
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from meta.core.tenant_sql_guard import tenant_condition
from meta.services.customer_credit.common import (
    CHECK_LOG_TABLE,
    CustomerCreditError,
    credit_tables_ready,
    gen_no,
    json_dumps,
    jsonable,
    now_text,
    q4,
    q4_num,
    q4_str,
    to_dec,
)
from meta.services.customer_credit.exposure_service import (
    CustomerCreditExposureService,
)
from meta.services.customer_credit.fingerprint import load_source_doc
from meta.services.customer_credit.profile_service import ProfileService
from meta.services.customer_credit.settings import (
    MODE_ENFORCE,
    MODE_OFF,
    MODE_SHADOW,
    NO_PROFILE_ALLOW,
    NO_PROFILE_BLOCK,
    NO_PROFILE_WARN,
    CreditSettings,
    load_settings,
    resolve_as_of_date,
)

logger = logging.getLogger(__name__)

#: 阻断原因 → 对外错误码（唯一映射）
REASON_ERROR_CODES = {
    'FROZEN': 'CREDIT_FROZEN',
    'NO_PROFILE': 'CREDIT_NO_PROFILE',
    'CURRENCY_RATE_MISSING': 'CREDIT_CURRENCY_RATE_MISSING',
    'CREDIT_LIMIT_EXCEEDED': 'CREDIT_LIMIT_EXCEEDED',
    'SINGLE_ORDER_LIMIT_EXCEEDED': 'CREDIT_SINGLE_ORDER_LIMIT_EXCEEDED',
    'OVERDUE_DAYS': 'CREDIT_OVERDUE',
}
REQUIRE_APPROVAL_CODE = 'CREDIT_RELEASE_REQUIRED'

REASON_MESSAGES = {
    'FROZEN': '客户信用档案已冻结，禁止该操作',
    'NO_PROFILE': '客户无信用档案，按无档案策略阻断',
    'CURRENCY_RATE_MISSING': '缺少信用币种折算汇率，按 fail-closed 阻断',
    'CREDIT_LIMIT_EXCEEDED': '超出客户信用额度',
    'SINGLE_ORDER_LIMIT_EXCEEDED': '超出单笔订单限额',
    'OVERDUE_DAYS': '客户逾期天数超过阈值',
    'EXEMPT': '客户信用豁免',
}

ACTION_TO_STAGE = {
    ('sales_order', 'submit'): 'order_submit',
    ('sales_order', 'confirm'): 'order_confirm',
    ('customer_invoice', 'post'): 'invoice_post',
}


def derive_action_allowed(mode: str, decision: str) -> bool:
    """§3.7 固定判定式（唯一实现）。"""
    if mode in (MODE_OFF, MODE_SHADOW):
        return True
    return decision in ('pass', 'warn', 'released')


class CustomerCreditCheckService:
    def __init__(self, ds, settings: Optional[CreditSettings] = None):
        self.ds = ds
        self._settings = settings

    # ------------------------------------------------------------------ 便捷入口
    def check_order(self, order_id: Any, action: str, *, operator_id: Any = None,
                    as_of_date: Any = None, persist: bool = True
                    ) -> Dict[str, Any]:
        stage = ACTION_TO_STAGE.get(('sales_order', str(action)))
        if stage is None:
            raise CustomerCreditError(
                'CREDIT_ACTION_INVALID', '不支持的订单信用动作: %r' % (action,))
        return self.run_check('sales_order', order_id, stage,
                              operator_id=operator_id, as_of_date=as_of_date,
                              persist=persist)

    def check_invoice(self, invoice_id: Any, *, operator_id: Any = None,
                      as_of_date: Any = None, persist: bool = True
                      ) -> Dict[str, Any]:
        return self.run_check('customer_invoice', invoice_id, 'invoice_post',
                              operator_id=operator_id, as_of_date=as_of_date,
                              persist=persist)

    def simulate(self, source_doc_type: str, source_doc_id: Any, action: str,
                 *, operator_id: Any = None, as_of_date: Any = None,
                 persist: bool = True) -> Dict[str, Any]:
        if source_doc_type == 'sales_order':
            if action not in ('submit', 'confirm'):
                raise CustomerCreditError(
                    'CREDIT_ACTION_INVALID', '订单试算 action 仅支持 submit/confirm')
        elif source_doc_type == 'customer_invoice':
            if action != 'post':
                raise CustomerCreditError(
                    'CREDIT_ACTION_INVALID', '发票试算 action 仅支持 post')
        else:
            raise CustomerCreditError(
                'CREDIT_SOURCE_DOC_INVALID',
                '不支持的源单类型: %r' % (source_doc_type,))
        result = self.run_check(source_doc_type, source_doc_id, 'simulate',
                                operator_id=operator_id, as_of_date=as_of_date,
                                persist=persist, action=action)
        return result

    # ------------------------------------------------------------------ 核心
    def run_check(self, source_doc_type: str, source_doc_id: Any,
                  check_stage: str, *, operator_id: Any = None,
                  as_of_date: Any = None, persist: bool = True,
                  action: Optional[str] = None) -> Dict[str, Any]:
        settings = self._settings or load_settings(self.ds)
        if settings.enforcement_mode == MODE_OFF:
            # 决策矩阵 row 1：不计算、不落日志
            return {
                'skipped': True,
                'decision': 'skip',
                'reason_code': None,
                'enforcement_mode': MODE_OFF,
                'is_action_allowed': True,
                'action_allowed': True,
                'check_log_id': None,
                'check_no': None,
                'error': None,
                'warnings': list(settings.warnings),
            }

        as_of = resolve_as_of_date(as_of_date, settings)
        doc = load_source_doc(self.ds, source_doc_type, source_doc_id)
        header = doc['header']
        fingerprint = doc['fingerprint']
        customer_account_id = doc.get('customer_account_id') or header.get(
            'customer_account_id')
        sales_org_id = doc.get('sales_org_id')
        source_doc_id_int = int(doc['id'])

        profile_service = ProfileService(self.ds)
        resolution = profile_service.resolve_profile(
            customer_account_id, sales_org_id, lock=False)
        profile = resolution['profile']
        profile_scope = resolution['scope']

        # 正常档案：先锁档案行，再计算（禁止先查后锁）
        if profile is not None and (profile.get('credit_status') or 'normal') == 'normal':
            resolution = profile_service.resolve_profile(
                customer_account_id, sales_org_id, lock=True)
            profile = resolution['profile']
            profile_scope = resolution['scope']

        exposure_service = CustomerCreditExposureService(self.ds)
        overrides = self._build_overrides(
            source_doc_type, source_doc_id_int, check_stage, action, doc, header)

        decision = 'pass'
        reason_code: Optional[str] = None
        rule_results: List[Dict[str, Any]] = []
        exposure: Optional[Dict[str, Any]] = None
        release_request_id: Optional[int] = None
        warnings: List[str] = list(settings.warnings)

        credit_status = (profile.get('credit_status') or 'normal') if profile else None
        if profile is not None and credit_status == 'frozen':
            decision = 'block'
            reason_code = 'FROZEN'
        elif profile is not None and credit_status == 'exempt':
            decision = 'pass'
            reason_code = 'EXEMPT'
            exposure = self._compute_best_effort(
                exposure_service, customer_account_id, sales_org_id, as_of,
                overrides, profile, profile_scope, settings, warnings)
        elif profile is None:
            # 无档案：无信用币种基准，不计算实时敞口（决策仅由 no_profile_policy 决定）
            policy = settings.no_profile_policy
            decision = {NO_PROFILE_ALLOW: 'pass', NO_PROFILE_WARN: 'warn',
                        NO_PROFILE_BLOCK: 'block'}.get(policy, 'pass')
            reason_code = 'NO_PROFILE'
            exposure = None
            warnings.append('无信用档案，未计算实时敞口（profile_scope=NONE）')
        else:
            # 正常档案：规则评估
            try:
                exposure = exposure_service.compute_exposure(
                    customer_account_id, sales_org_id, as_of, overrides,
                    profile=profile, profile_scope=profile_scope,
                    settings=settings, raise_on_missing_rate=False)
            except CustomerCreditError as exc:
                # 源单字段非法等基础设施性错误向上抛出
                raise exc

            if exposure.get('rate_missing'):
                decision = 'block'
                reason_code = 'CURRENCY_RATE_MISSING'
                missing = exposure.get('missing_rates') or []
                rule_results.append({
                    'rule_code': 'currency_rate_missing',
                    'actual': None,
                    'threshold': None,
                    'result': 'error',
                    'exceeded': None,
                    'explain': '缺少汇率: %s' % ', '.join(
                        sorted(str(m.get('pair')) for m in missing)),
                })
            else:
                rule_results, reason_code = self._evaluate_rules(
                    profile, exposure, source_doc_type, check_stage)
                if reason_code is not None:
                    strength = profile.get('control_strength') or 'block'
                    if strength == 'warn':
                        decision = 'warn'
                    elif strength == 'special_approval':
                        decision = 'require_approval'
                        release = self._find_valid_release(
                            customer_account_id, sales_org_id,
                            source_doc_type, source_doc_id_int,
                            fingerprint, settings)
                        if release is not None:
                            decision = 'released'
                            release_request_id = int(release['id'])
                    else:
                        decision = 'block'
                else:
                    decision = 'pass'

        # 最终动作消费特批（仅 confirm / post；同一事务）
        if decision == 'released' and release_request_id is not None \
                and persist and check_stage in ('order_confirm', 'invoice_post'):
            consume_action = ('order_confirm' if check_stage == 'order_confirm'
                              else 'invoice_post')
            from meta.services.customer_credit.release_service import (
                ReleaseService,
            )
            ReleaseService(self.ds, settings=settings).consume_release(
                release_request_id, consume_action)

        allowed = derive_action_allowed(settings.enforcement_mode, decision)
        result = self._assemble_result(
            check_stage=check_stage, source_doc_type=source_doc_type,
            source_doc_id=source_doc_id_int, document=doc,
            customer_account_id=int(customer_account_id),
            sales_org_id=int(sales_org_id) if sales_org_id not in (None, '') else None,
            fingerprint=fingerprint, profile=profile,
            profile_scope=profile_scope, settings=settings, as_of=as_of,
            decision=decision, reason_code=reason_code,
            rule_results=rule_results, exposure=exposure,
            release_request_id=release_request_id, allowed=allowed,
            warnings=warnings)
        result['operator_id'] = self._int_or_none(operator_id)

        if persist:
            self._persist_log(result)
        return result

    # ------------------------------------------------------------------ 规则
    def _build_overrides(self, source_doc_type: str, source_doc_id: int,
                         stage: str, action: Optional[str],
                         doc: Dict[str, Any], header: Dict[str, Any]
                         ) -> Dict[str, Any]:
        doc_gross = header.get('gross_amount')
        if doc_gross in (None, ''):
            doc_gross = sum((to_dec(ln.get('gross_amount') or 0)
                             for ln in (doc.get('line_rows') or [])),
                            Decimal('0'))
        if source_doc_type == 'sales_order':
            act = action
            if stage == 'order_submit':
                act = 'submit'
            elif stage == 'order_confirm':
                act = 'confirm'
            if act not in ('submit', 'confirm'):
                return {}
            return {
                'kind': 'order',
                'order_id': source_doc_id,
                'action': act,
                'doc_info': {
                    'doc_type': 'sales_order',
                    'id': source_doc_id,
                    'currency_id': header.get('currency_id'),
                    'gross_amount': doc_gross,
                },
            }
        act = action
        if stage == 'invoice_post':
            act = 'post'
        if act != 'post':
            return {}
        return {
            'kind': 'invoice',
            'invoice_id': source_doc_id,
            'action': 'post',
            'doc_info': {
                'doc_type': 'customer_invoice',
                'id': source_doc_id,
                'currency_id': header.get('currency_id'),
                'gross_amount': doc_gross,
            },
        }

    def _evaluate_rules(self, profile: Dict[str, Any],
                        exposure: Dict[str, Any], source_doc_type: str,
                        check_stage: str) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        rules: List[Dict[str, Any]] = []
        reason: Optional[str] = None

        projected_total = to_dec(exposure.get('projected_exposure_base') or 0)
        effective_limit = to_dec(exposure.get('effective_limit_base') or 0)
        limit_exceeded = projected_total > effective_limit
        rules.append({
            'rule_code': 'credit_limit',
            'actual': q4_num(projected_total),
            'threshold': q4_num(effective_limit),
            'result': 'exceeded' if limit_exceeded else 'pass',
            'exceeded': q4_num(projected_total - effective_limit) if limit_exceeded else 0.0,
            'explain': '投影后总敞口 %s 对比有效额度 %s（card_limit×(1+容忍度%%)）'
                       % (q4_str(projected_total), q4_str(effective_limit)),
        })
        if limit_exceeded and reason is None:
            reason = 'CREDIT_LIMIT_EXCEEDED'

        single_limit_raw = profile.get('single_order_limit')
        if source_doc_type != 'sales_order' or check_stage == 'invoice_post':
            rules.append({
                'rule_code': 'single_order_limit',
                'actual': None, 'threshold': q4_num(single_limit_raw)
                if single_limit_raw is not None else None,
                'result': 'skipped', 'exceeded': None,
                'explain': '非销售订单动作，不适用单笔限额',
            })
        elif single_limit_raw in (None, ''):
            rules.append({
                'rule_code': 'single_order_limit',
                'actual': q4_num(exposure.get('doc_amount_base') or 0),
                'threshold': None, 'result': 'skipped', 'exceeded': None,
                'explain': '档案未启用 single_order_limit',
            })
        else:
            doc_base = to_dec(exposure.get('doc_amount_base') or 0)
            threshold = to_dec(single_limit_raw)
            hit = doc_base > threshold
            rules.append({
                'rule_code': 'single_order_limit',
                'actual': q4_num(doc_base),
                'threshold': q4_num(threshold),
                'result': 'exceeded' if hit else 'pass',
                'exceeded': q4_num(doc_base - threshold) if hit else 0.0,
                'explain': '订单折算金额 %s 对比单笔限额 %s'
                           % (q4_str(doc_base), q4_str(threshold)),
            })
            if hit and reason is None:
                reason = 'SINGLE_ORDER_LIMIT_EXCEEDED'

        overdue_threshold_raw = profile.get('overdue_days_threshold')
        max_days = int((exposure.get('overdue') or {}).get('max_overdue_days') or 0)
        if overdue_threshold_raw in (None, ''):
            rules.append({
                'rule_code': 'overdue_days',
                'actual': max_days, 'threshold': None,
                'result': 'skipped', 'exceeded': None,
                'explain': '档案未启用 overdue_days_threshold',
            })
        else:
            threshold_days = int(to_dec(overdue_threshold_raw))
            hit = max_days > threshold_days
            rules.append({
                'rule_code': 'overdue_days',
                'actual': max_days, 'threshold': threshold_days,
                'result': 'exceeded' if hit else 'pass',
                'exceeded': (max_days - threshold_days) if hit else 0,
                'explain': '最大逾期天数 %s 对比阈值 %s'
                           % (max_days, threshold_days),
            })
            if hit and reason is None:
                reason = 'OVERDUE_DAYS'
        return rules, reason

    # ------------------------------------------------------------------ 特批查询
    def _find_valid_release(self, customer_account_id: Any, sales_org_id: Any,
                            source_doc_type: str, source_doc_id: int,
                            fingerprint: str, settings: CreditSettings
                            ) -> Optional[Dict[str, Any]]:
        from meta.services.customer_credit.release_service import ReleaseService
        return ReleaseService(self.ds, settings=settings).find_valid_release(
            customer_account_id, sales_org_id, source_doc_type,
            source_doc_id, fingerprint)

    # ------------------------------------------------------------------ 组装结果
    def _assemble_result(self, *, check_stage: str, source_doc_type: str,
                         source_doc_id: int, document: Dict[str, Any],
                         customer_account_id: int,
                         sales_org_id: Optional[int], fingerprint: str,
                         profile: Optional[Dict[str, Any]], profile_scope: str,
                         settings: CreditSettings, as_of: str,
                         decision: str, reason_code: Optional[str],
                         rule_results: List[Dict[str, Any]],
                         exposure: Optional[Dict[str, Any]],
                         release_request_id: Optional[int],
                         allowed: bool, warnings: List[str]) -> Dict[str, Any]:
        profile_id = int(profile['id']) if profile else None
        credit_currency_id = (int(profile['credit_currency_id']) if profile
                              else (exposure or {}).get('credit_currency_id'))
        effective_limit = (to_dec(exposure.get('effective_limit_base'))
                           if exposure and exposure.get('effective_limit_base')
                           is not None
                           else ProfileService.effective_limit(profile))
        current_exposure = (to_dec(exposure.get('current_exposure_base'))
                            if exposure and exposure.get('current_exposure_base')
                            is not None else None)
        projected_exposure = (to_dec(exposure.get('projected_exposure_base'))
                              if exposure and exposure.get('projected_exposure_base')
                              is not None else None)
        projected_available = (q4(effective_limit - projected_exposure)
                               if effective_limit is not None
                               and projected_exposure is not None else None)
        doc_amount_base = (to_dec(exposure.get('doc_amount_base'))
                           if exposure and exposure.get('doc_amount_base')
                           is not None else None)
        overdue = (exposure or {}).get('overdue') or {}
        overdue_days_max = (int(overdue.get('max_overdue_days'))
                            if exposure is not None else None)
        overdue_amount = (to_dec(overdue.get('overdue_amount_base'))
                          if exposure is not None else None)

        rule_results_obj = {
            'schema_version': 1,
            'rules': rule_results,
        }
        exposure_detail_obj = self._build_exposure_detail(
            exposure, as_of, settings, warnings)

        result = {
            'check_no': gen_no('CCL'),
            'check_log_id': None,
            'source_doc_type': source_doc_type,
            'source_doc_id': source_doc_id,
            'source_fingerprint': fingerprint,
            'check_stage': check_stage,
            'as_of_date': as_of,
            'customer_account_id': customer_account_id,
            'sales_org_id': sales_org_id,
            'profile_id': profile_id,
            'profile_scope': profile_scope,
            'profile_snapshot': ProfileService.snapshot(profile),
            'credit_currency_id': credit_currency_id,
            'credit_limit_snapshot': (q4_num(profile.get('credit_limit') or 0)
                                      if profile else None),
            'tolerance_pct_snapshot': (q4_num(profile.get('tolerance_pct') or 0)
                                       if profile else None),
            'effective_limit_base': effective_limit,
            'current_exposure_base': current_exposure,
            'projected_exposure_base': projected_exposure,
            'projected_available_credit_base': projected_available,
            'doc_amount_base': doc_amount_base,
            'overdue_days_max': overdue_days_max,
            'overdue_amount_base': overdue_amount,
            'decision': decision,
            'reason_code': reason_code,
            'enforcement_mode': settings.enforcement_mode,
            'is_action_allowed': bool(allowed),
            'action_allowed': bool(allowed),
            'release_request_id': release_request_id,
            'release_required': (decision == 'require_approval'),
            'rule_results': rule_results,
            'rule_results_json': rule_results_obj,
            'exposure_detail': exposure_detail_obj,
            'exposure_detail_json': exposure_detail_obj,
            'warnings': list(warnings or []),
            'operator_id': None,
            'error': None,
        }
        if not allowed:
            code = self._error_code_for(decision, reason_code)
            data = {
                'check_log_id': None,  # 落库后回填
                'check_no': result['check_no'],
                'decision': decision,
                'reason_code': reason_code,
                'rule_results': rule_results,
                'release_required': result['release_required'],
                'release_request_id': release_request_id,
                'profile_id': profile_id,
                'scope': profile_scope,
                'enforcement_mode': settings.enforcement_mode,
            }
            result['error'] = {
                'code': code,
                'message': REASON_MESSAGES.get(reason_code or '', '客户信用检查未通过'),
                'data': data,
            }
        return result

    @staticmethod
    def _int_or_none(value: Any) -> Optional[int]:
        if value in (None, ''):
            return None
        if isinstance(value, dict):
            value = value.get('id') or value.get('user_id')
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _error_code_for(decision: str, reason_code: Optional[str]) -> str:
        if decision == 'require_approval':
            return REQUIRE_APPROVAL_CODE
        if reason_code and reason_code in REASON_ERROR_CODES:
            return REASON_ERROR_CODES[reason_code]
        return 'CREDIT_BLOCKED'

    def _build_exposure_detail(self, exposure: Optional[Dict[str, Any]],
                               as_of: str, settings: CreditSettings,
                               warnings: List[str]) -> Dict[str, Any]:
        if exposure is None:
            return {
                'schema_version': 1,
                'as_of_date': as_of,
                'rate_type': settings.rate_type,
                'computed': False,
                'warnings': [{'code': 'exposure_not_computed',
                              'message': '本分支未计算敞口（frozen/off）'}]
                            + [{'code': 'settings_warning', 'message': w}
                               for w in (warnings or [])],
                'missing_rates': [],
                'used_rates': [],
                'orders': [],
                'invoices': [],
            }
        return {
            'schema_version': 1,
            'as_of_date': exposure.get('as_of_date'),
            'rate_type': exposure.get('rate_type'),
            'credit_currency_id': exposure.get('credit_currency_id'),
            'effective_limit_base': (float(q4(exposure['effective_limit_base']))
                                     if exposure.get('effective_limit_base')
                                     is not None else None),
            'order_exposure_base': float(q4(exposure.get('order_exposure_base') or 0)),
            'invoice_exposure_base': float(q4(exposure.get('invoice_exposure_base') or 0)),
            'manual_exposure_base': 0.0,
            'total_exposure_base': float(q4(exposure.get('total_exposure_base') or 0)),
            'available_credit_base': (float(q4(exposure['available_credit_base']))
                                      if exposure.get('available_credit_base')
                                      is not None else None),
            'current_order_exposure_base': float(
                q4(exposure.get('current_order_exposure_base') or 0)),
            'current_invoice_exposure_base': float(
                q4(exposure.get('current_invoice_exposure_base') or 0)),
            'current_total_exposure_base': float(
                q4(exposure.get('current_total_exposure_base') or 0)),
            'doc_amount_base': (float(q4(exposure['doc_amount_base']))
                                if exposure.get('doc_amount_base') is not None
                                else None),
            'overdue': jsonable(exposure.get('overdue') or {}),
            'warnings': [{'code': 'settings_warning', 'message': w}
                         for w in (warnings or [])] + list(exposure.get('warnings') or []),
            'missing_rates': exposure.get('missing_rates') or [],
            'used_rates': exposure.get('rate_snapshots') or [],
            'orders': exposure.get('orders') or [],
            'invoices': exposure.get('invoices') or [],
        }

    def _compute_best_effort(self, service: CustomerCreditExposureService,
                             customer_account_id: Any, sales_org_id: Any,
                             as_of: str, overrides: Dict[str, Any],
                             profile: Optional[Dict[str, Any]],
                             profile_scope: str, settings: CreditSettings,
                             warnings: List[str]) -> Optional[Dict[str, Any]]:
        try:
            result = service.compute_exposure(
                customer_account_id, sales_org_id, as_of, overrides,
                profile=profile, profile_scope=profile_scope,
                settings=settings, raise_on_missing_rate=False)
            if result.get('rate_missing'):
                warnings.append('敞口折算汇率缺失（exempt/无档案诊断不阻断）')
            return result
        except Exception as exc:  # noqa: BLE001 - 诊断敞口失败不改变既定决策
            warnings.append('敞口诊断计算失败: %s' % exc)
            return None

    # ------------------------------------------------------------------ 日志持久化
    def _persist_log(self, result: Dict[str, Any]) -> int:
        row = {
            'check_no': result['check_no'],
            'customer_account_id': int(result['customer_account_id']),
            'sales_org_id': (int(result['sales_org_id'])
                             if result['sales_org_id'] is not None else None),
            'profile_id': result['profile_id'],
            'profile_scope': result['profile_scope'],
            'source_doc_type': result['source_doc_type'],
            'source_doc_id': int(result['source_doc_id']),
            'source_fingerprint': result['source_fingerprint'],
            'check_stage': result['check_stage'],
            'as_of_date': result['as_of_date'],
            'decision': result['decision'],
            'reason_code': result['reason_code'],
            'enforcement_mode': result['enforcement_mode'],
            'is_action_allowed': 1 if result['is_action_allowed'] else 0,
            'credit_currency_id': result['credit_currency_id'],
            'credit_limit_snapshot': result['credit_limit_snapshot'],
            'tolerance_pct_snapshot': result['tolerance_pct_snapshot'],
            'effective_limit_base': (q4_num(result['effective_limit_base'])
                                     if result['effective_limit_base'] is not None
                                     else None),
            'current_exposure_base': (q4_num(result['current_exposure_base'])
                                      if result['current_exposure_base'] is not None
                                      else None),
            'projected_exposure_base': (q4_num(result['projected_exposure_base'])
                                        if result['projected_exposure_base'] is not None
                                        else None),
            'projected_available_credit_base': (
                q4_num(result['projected_available_credit_base'])
                if result['projected_available_credit_base'] is not None else None),
            'doc_amount_base': (q4_num(result['doc_amount_base'])
                                if result['doc_amount_base'] is not None else None),
            'overdue_days_max': result['overdue_days_max'],
            'overdue_amount_base': (q4_num(result['overdue_amount_base'])
                                    if result['overdue_amount_base'] is not None
                                    else None),
            'rule_results_json': json_dumps(result['rule_results_json']),
            'exposure_detail_json': json_dumps(result['exposure_detail_json']),
            'release_request_id': result['release_request_id'],
            'operator_id': result.get('operator_id'),
            'created_at': now_text(),
        }
        log_id = self.ds.insert(CHECK_LOG_TABLE, row)
        if log_id is None:
            clause, tparams = tenant_condition(CHECK_LOG_TABLE, self.ds)
            and_t = (' AND ' + clause) if clause else ''
            rows = self.ds.query(
                'SELECT id FROM %s WHERE check_no = ?%s'
                % (CHECK_LOG_TABLE, and_t),
                [row['check_no']] + list(tparams or []))
            log_id = int(rows[0]['id']) if rows else None
        else:
            log_id = int(log_id)
        result['check_log_id'] = log_id
        if result.get('error'):
            result['error']['data']['check_log_id'] = log_id
        self._schedule_blocked_log_preserve(result, row, log_id)
        return log_id

    def _schedule_blocked_log_preserve(self, result: Dict[str, Any],
                                       row: Dict[str, Any],
                                       log_id: Optional[int]) -> None:
        """阻断分支：业务事务回滚会带走本事务写入的日志，登记回滚后重放。"""
        if result.get('is_action_allowed'):
            return
        if log_id is None:
            return
        if not getattr(self.ds, 'in_transaction', False):
            return
        if not hasattr(self.ds, 'defer_after_transaction'):
            return
        payload = dict(row)
        payload['id'] = int(log_id)

        def _reinsert() -> None:
            try:
                clause, tparams = tenant_condition(CHECK_LOG_TABLE, self.ds)
                and_t = (' AND ' + clause) if clause else ''
                existing = self.ds.query(
                    'SELECT id FROM %s WHERE id = ?%s'
                    % (CHECK_LOG_TABLE, and_t),
                    [int(log_id)] + list(tparams or []))
                if existing:
                    return
                self.ds.insert(CHECK_LOG_TABLE, payload)
            except Exception as exc:  # noqa: BLE001
                logger.warning('[customer_credit] 阻断日志补偿写入失败 id=%s: %s',
                               log_id, exc)

        self.ds.defer_after_transaction(_reinsert)

    # ------------------------------------------------------------------ 错误构造
    @staticmethod
    def raise_if_blocked(result: Dict[str, Any]) -> None:
        if result.get('action_allowed', True):
            return
        error = result.get('error') or {}
        code = error.get('code') or 'CREDIT_BLOCKED'
        message = error.get('message') or '客户信用检查未通过'
        raise CustomerCreditError(code, message, error.get('data'))


__all__ = [
    'CustomerCreditCheckService', 'derive_action_allowed',
    'REASON_ERROR_CODES', 'REASON_MESSAGES', 'REQUIRE_APPROVAL_CODE',
    'ACTION_TO_STAGE',
]
