# -*- coding: utf-8 -*-
"""[K4 2026-11-20] 平台级 Case 服务 — 开案 / 行 / 链接 / 动作 / 关闭闭环。

依据: docs/specs/spec-platform-case-2026-11-19/spec.md §5 / §7 / §8 / §13
分层纪律:
- 状态 / 阶段 / 动作迁移只调 `case_kernel.lifecycle`（纯逻辑）；
- 动作元数据只读 `case_kernel.executors` 注册表，不复制定义；
- 事件与业务写同一事务入 outbox（`enqueue_event` 不自行提交）；
- 取号必须在业务事务**之前**（`NumberSequenceEngine` 拒绝事务内取号）；
- critical 挂起/释放只经 `case_hold_bridge` → `RuleHoldService`。
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from typing import Any, Dict, List, Mapping, Optional
from uuid import uuid4

import sqlite3

from meta.core.tenant_sql_guard import (
    tenant_scoped_execute, tenant_scoped_query,
)

from meta.core.asset_rule_codes import (
    CASE_ACTION_DUPLICATE,
    CASE_ACTION_NOT_ALLOWED,
    CASE_ACTION_NOT_FOUND,
    CASE_ACTION_STATE_INVALID,
    CASE_APPROVAL_POLICY_MISSING,
    CASE_APPROVAL_REQUIRED,
    CASE_CLOSE_BLOCKED,
    CASE_CLOSE_CODE_REQUIRED,
    CASE_CLOSE_OPEN_WORK_ORDER,
    CASE_CONFLICT,
    CASE_DEFECT_INVALID,
    CASE_EVIDENCE_REQUIRED,
    CASE_EXECUTOR_FAILED,
    CASE_INTERNAL_ERROR,
    CASE_LIABILITY_INVALID,
    CASE_LIABILITY_REQUIRED,
    CASE_LINE_INVALID,
    CASE_LINE_REQUIRED,
    CASE_LINK_INVALID,
    CASE_NO_REQUIRED,
    CASE_NOT_FOUND,
    CASE_PARENT_INVALID,
    CASE_QTY_EXCEEDED,
    CASE_QTY_INVALID,
    CASE_REASON_INVALID,
    CASE_SOURCE_INVALID,
    CASE_TRANSITION_INVALID,
    CASE_TYPE_DISABLED,
    CASE_TYPE_INVALID,
    CASE_TYPE_NOT_FOUND,
    CASE_VERIFICATION_REQUIRED,
    FAILURE_CODE_ENUM_TYPE,
    RULES,
)
from meta.core.asset_rule_params import PARAM_CLOSE_EVIDENCE_MIN, typed_default
from meta.core.case_kernel.config import (
    SEVERITIES,
    CaseConfigError,
    CaseTypeConfig,
    lint_config,
)
from meta.core.case_kernel.events import (
    build_case_event_payload,
    case_event_dedupe_key,
)
from meta.core.case_kernel.executors import (
    CASE_ACTION_NOT_SUPPORTED,
    CaseActionContext,
    CaseExecutionError,
    CaseExecutionResult,
    get_case_action_def,
    get_case_executor,
    is_action_registered,
)
import meta.services.case_executors  # noqa: F401 - 导入即注册领域执行器

from meta.core.case_kernel.lifecycle import (
    CaseLifecycleError,
    assert_action_transition,
    assert_stage,
    assert_transition,
    is_case_terminal,
    next_stage,
    requires_approval,
)
from meta.core.coercion import now_str
from meta.core.event_names import (
    CASE_ACTION_APPROVED,
    CASE_ACTION_EXECUTED,
    CASE_ACTION_PROPOSED,
    CASE_CANCELLED,
    CASE_CLOSED,
    CASE_OPENED,
    CASE_REOPENED,
    CASE_RESOLVED,
    CASE_STAGE_CHANGED,
)
from meta.core.event_outbox import PublisherContract, enqueue_event
from meta.core.line_items import LineItems
from meta.core.meta_repository import MetaRepository
from meta.core.number_sequence_engine import NumberSequenceEngine
from meta.core.parameter_reader import read_parameter
from meta.core.rule_trace import trace_rule
from meta.core.tenant_context import current_tenant_id
from meta.services.case_hold_bridge import on_case_closed, on_case_opened

logger = logging.getLogger(__name__)

#: 合法来源对象类型（手建案）
MANUAL_SOURCE_OBJECT_TYPE = 'manual'

#: G5 报修严重度默认：设备关键度（A/B/C）→ 案件严重度
SEVERITY_BY_EQUIPMENT_CRITICALITY = {'A': 'critical', 'B': 'major', 'C': 'minor'}

#: 链接关系白名单（与 case_links CHECK 一致）
#: [B6 2026-12-14] knowledge_article：HR 工单 ↔ 知识文章（D-B6-14）
#: [Spec1-T6 2026-12-17] 交易域售后：sales_order / channel_after_sale / refund_record
LINK_RELATIONS = (
    'counterparty_document', 'finance_document', 'claim',
    'inventory_txn', 'service_request', 'work_order', 'knowledge_article',
    'sales_order', 'channel_after_sale', 'refund_record', 'other',
)

#: 可继续编辑行的案件状态
EDITABLE_CASE_STATUSES = ('draft', 'open', 'in_progress')

#: [B6 2026-12-14] 建单渠道（与 case.yaml channel 内联枚举一致）
CASE_CHANNELS = ('PORTAL', 'AGENT', 'IMPORT', 'API')

#: 动作组 / 动作码常量
ACTION_GROUP_DISPOSITION = 'disposition'
ACTION_GROUP_VERIFICATION = 'verification'
VERIFICATION_ACTION_CODE = 'effectiveness_verify'
VERIFICATION_EXECUTOR_KEY = '*:effectiveness_verify'

#: G3 关闭最少证据数（参数码唯一真源：meta/core/asset_rule_params.py）
CONTROL_PARAM_CLOSE_EVIDENCE_MIN = PARAM_CLOSE_EVIDENCE_MIN
DEFAULT_CLOSE_EVIDENCE_MIN = typed_default(PARAM_CLOSE_EVIDENCE_MIN)


class CaseError(Exception):
    """Case 业务拒绝（携带 `CASE_*` 错误码）。"""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__('{0}: {1}'.format(code, message))


def _as_error(exc: Any) -> 'CaseError':
    """把内核异常（lifecycle / config）转成 CaseError，去掉重复错误码前缀。"""
    code = str(getattr(exc, 'code', CASE_TYPE_INVALID))
    text = str(exc)
    prefix = code + ': '
    if text.startswith(prefix):
        text = text[len(prefix):]
    return CaseError(code, text)


def _opt_float(value: Any) -> Optional[float]:
    if value is None or value == '':
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        raise CaseError(CASE_QTY_INVALID, '数量/金额必须是数字: {0!r}'.format(value))


def _coerce_dt(value: Any, label: str = 'detected_at') -> Optional[datetime]:
    if value is None or value == '':
        return None
    if isinstance(value, datetime):
        return value
    text = str(value).strip().replace('T', ' ')
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%d'):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise CaseError(CASE_TYPE_INVALID, '{0} 不是合法时间: {1!r}'.format(label, value))


class CaseService:
    """Case 写入服务（所有写方法同事务、事件同事务）。"""

    def __init__(self, data_source: Any):
        self._ds = data_source

    # ──────────────────────────────────────────────────────────────
    # 内部：事务 / 读取 / 事件
    # ──────────────────────────────────────────────────────────────

    @property
    def _tenant_id(self) -> int:
        return int(current_tenant_id() or 1)

    @property
    def lines(self) -> LineItems:
        """行明细读写（表名 / 父键 / 序号来自 BO YAML）。"""
        return LineItems(self._ds, 'case', tenant_id=self._tenant_id)

    def _transaction(self, commit: bool) -> bool:
        """本方法自行开启事务时返回 True（commit=False 由调用方决定提交）。"""
        started = not self._ds.in_transaction
        if started:
            self._ds.begin_transaction()
        return started

    def _load_case(self, case_id: Any) -> Optional[Dict[str, Any]]:
        rows = tenant_scoped_query(self._ds, 
            'SELECT * FROM cases WHERE id = ? AND tenant_id = ?',
            [case_id, self._tenant_id])
        return rows[0] if rows else None

    def _require_case(self, case_id: Any) -> Dict[str, Any]:
        case = self._load_case(case_id)
        if not case:
            raise CaseError(CASE_NOT_FOUND, '案件不存在: {0!r}'.format(case_id))
        return case

    def _ensure_domain_executors(self) -> None:
        """幂等确保内置 + 领域执行器已登记（注册表被测试清空后仍可恢复）。"""
        from meta.core.case_kernel.executors import register_builtin_executors
        from meta.core.hook_registry import get_hook
        from meta.services.case_executors import (
            case_service_grc, delivery_discrepancy, omni_after_sale)
        register_builtin_executors()
        delivery_discrepancy.register_delivery_discrepancy_executors()
        case_service_grc.register_case_service_grc_executors()
        omni_after_sale.register_omni_after_sale_executors()
        # FR-003：L3 / L4 执行器经 L0 hook 延迟解析（L1 不得 import 上层）；
        # 未完成启动装配时 get_hook 抛 HookNotRegistered，明确失败而非静默降级。
        get_hook('case_executor.maintenance')()
        get_hook('case_executor.task_exception')()

    def _load_action(self, action_id: Any) -> Optional[Dict[str, Any]]:
        rows = tenant_scoped_query(self._ds, 
            'SELECT * FROM case_actions WHERE id = ? AND tenant_id = ?',
            [action_id, self._tenant_id])
        return rows[0] if rows else None

    def _require_action(self, action_id: Any) -> Dict[str, Any]:
        action = self._load_action(action_id)
        if not action:
            raise CaseError(
                CASE_ACTION_NOT_FOUND, '动作不存在: {0!r}'.format(action_id))
        return action

    def _resolve_approval(self, action_id: Any) -> Dict[str, Any]:
        """解析动作审批策略（可覆写：测试注入）；懒导入避免顶层重依赖。"""
        from meta.services.document_approval_gate import resolve_submit_policy
        outcome = resolve_submit_policy(self._ds, 'case_action', action_id,
                                        trigger_action='case_action')
        return {'required': outcome['required'],
                'snapshot': outcome['policy_snapshot'],
                'policy_code': outcome['policy_code']}

    def _create_approval_task(self, action_id: Any,
                              policy_snapshot: Mapping[str, Any],
                              actor: str) -> Optional[str]:
        """建审批待办（可覆写：测试注入）；懒导入避免顶层重依赖。"""
        from meta.services.document_approval_gate import create_approval_task
        return create_approval_task(self._ds, 'case_action', action_id,
                                    policy_snapshot, actor)

    def _load_line(self, line_id: Any) -> Optional[Dict[str, Any]]:
        if line_id in (None, ''):
            return None
        return self.lines.load_one(line_id)

    def _load_type_row(self, case: Mapping[str, Any]) -> Dict[str, Any]:
        rows = tenant_scoped_query(self._ds, 
            'SELECT * FROM case_types WHERE id = ? AND tenant_id = ?',
            [case.get('case_type_id'), self._tenant_id])
        if not rows:
            raise CaseError(
                CASE_TYPE_NOT_FOUND,
                '案件类型不存在: {0!r}'.format(case.get('case_type_id')))
        return rows[0]

    def _load_type_for_case(self, case: Mapping[str, Any]) -> CaseTypeConfig:
        return self._build_cfg(self._load_type_row(case))

    def _rule_parameter(self, code: str, default: Any) -> Any:
        """读取控制参数；缺表 / 未定义 / 取值异常时回退默认值。"""
        return read_parameter(self._ds, code, default)

    def _assert_close_evidence_count(self, case_id: Any, evidence_ref: str,
                                     trace_id: Any = None,
                                     actor: Any = None) -> None:
        """G3：关闭证据条数需达到 asset.case.close_evidence_min。"""
        param = self._rule_parameter(CONTROL_PARAM_CLOSE_EVIDENCE_MIN,
                                     DEFAULT_CLOSE_EVIDENCE_MIN)
        try:
            min_count = int(float(param))
        except (TypeError, ValueError):
            min_count = DEFAULT_CLOSE_EVIDENCE_MIN
        if min_count <= 1:
            return
        already = tenant_scoped_query(self._ds, 
            'SELECT 1 FROM case_links WHERE tenant_id = ? AND case_id = ? '
            "AND relation = 'other' AND object_type = 'evidence' "
            'AND object_id = ? LIMIT 1',
            [self._tenant_id, case_id, evidence_ref])
        if already:
            return
        rows = tenant_scoped_query(self._ds, 
            'SELECT COUNT(*) AS cnt FROM case_links WHERE tenant_id = ? '
            "AND case_id = ? AND relation = 'other' "
            "AND object_type = 'evidence'",
            [self._tenant_id, case_id])
        current = int(rows[0].get('cnt') or 0) if rows else 0
        if current + 1 < min_count:
            trace_rule(self._ds, trace_id=trace_id,
                       rule_key=RULES[CASE_EVIDENCE_REQUIRED]['rule_key'],
                       object_type='case', object_id=case_id,
                       decision='block', violation_code=CASE_EVIDENCE_REQUIRED,
                       parameter_code=PARAM_CLOSE_EVIDENCE_MIN,
                       parameter_value=min_count,
                       inputs={'current': current + 1, 'required': min_count},
                       message='关闭证据条数不足', actor=actor)
            raise CaseError(
                CASE_EVIDENCE_REQUIRED,
                '关闭证据不足：至少 {0} 条，当前 {1} 条'.format(
                    min_count, current + 1))

    def _assert_close_codes(self, case_id: Any, trace_id: Any = None,
                            actor: Any = None) -> None:
        """批次 2：关联工单必须填写 FAILURE_CODE 字典叶子码。

        无关联工单时不拦（案例可独立关闭）；字典未配置时 fail-open。
        """
        rule_key = RULES[CASE_CLOSE_CODE_REQUIRED]['rule_key']
        works = tenant_scoped_query(self._ds, 
            'SELECT id, work_order_no, failure_code FROM work_orders '
            'WHERE tenant_id = ? AND source_case_id = ? ORDER BY id',
            [self._tenant_id, case_id])
        if not works:
            trace_rule(self._ds, trace_id=trace_id, rule_key=rule_key,
                       object_type='case', object_id=case_id,
                       decision='skip', message='无关联工单，跳过故障码校验',
                       actor=actor)
            return
        try:
            type_rows = tenant_scoped_query(self._ds, 
                'SELECT id FROM enum_types WHERE id = ?',
                [FAILURE_CODE_ENUM_TYPE])
            if not type_rows:
                logger.warning('故障码字典 FAILURE_CODE 未配置，跳过关闭校验')
                trace_rule(self._ds, trace_id=trace_id, rule_key=rule_key,
                           object_type='case', object_id=case_id,
                           decision='skip', message='故障码字典未配置',
                           actor=actor)
                return
            type_id = type_rows[0].get('id')
            missing, invalid = [], []
            for work in works:
                code = str(work.get('failure_code') or '').strip()
                label = str(work.get('work_order_no') or work.get('id'))
                if not code:
                    missing.append(label)
                    continue
                rows = tenant_scoped_query(self._ds, 
                    'SELECT is_active FROM enum_values '
                    'WHERE enum_type_id = ? AND code = ?', [type_id, code])
                children = tenant_scoped_query(self._ds, 
                    'SELECT COUNT(*) AS total FROM enum_values '
                    'WHERE enum_type_id = ? AND parent_code = ?',
                    [type_id, code])
                active = str(rows[0].get('is_active')).lower() not in (
                    '0', 'false', 'none', '') if rows else False
                if (not rows or not active
                        or int(children[0].get('total') or 0) > 0):
                    invalid.append('{0}({1})'.format(label, code))
        except Exception as error:  # noqa: BLE001 配置缺失不得阻断关闭
            logger.warning('关闭故障码校验失败，已放行: %s', error)
            trace_rule(self._ds, trace_id=trace_id, rule_key=rule_key,
                       object_type='case', object_id=case_id,
                       decision='skip', message='字典校验异常，已放行',
                       actor=actor)
            return
        if missing or invalid:
            parts = []
            if missing:
                parts.append('未填写：' + '、'.join(missing))
            if invalid:
                parts.append('无效/非叶子：' + '、'.join(invalid))
            trace_rule(self._ds, trace_id=trace_id, rule_key=rule_key,
                       object_type='case', object_id=case_id,
                       decision='block',
                       violation_code=CASE_CLOSE_CODE_REQUIRED,
                       inputs={'missing': missing, 'invalid': invalid},
                       message='关联工单故障码不满足关闭要求', actor=actor)
            raise CaseError(
                CASE_CLOSE_CODE_REQUIRED,
                '关联工单故障码不满足关闭要求（{0}）'.format('；'.join(parts)))
        trace_rule(self._ds, trace_id=trace_id, rule_key=rule_key,
                   object_type='case', object_id=case_id,
                   decision='allow', inputs={'work_orders': len(works)},
                   message='关联工单故障码校验通过', actor=actor)

    def _sequence_exists(self, sequence_id: Any) -> bool:
        try:
            rows = tenant_scoped_query(self._ds, 
                'SELECT 1 FROM number_sequences WHERE id = ? AND status = ? '
                'AND tenant_id = ? LIMIT 1',
                [sequence_id, 'active', self._tenant_id])
        except Exception:  # noqa: BLE001 - 探针失败按 fail-closed 处理
            return False
        return bool(rows)

    def _enum_type_exists(self, enum_type_id: Any) -> bool:
        try:
            rows = tenant_scoped_query(self._ds, 
                'SELECT 1 FROM enum_types WHERE id = ? LIMIT 1', [enum_type_id])
        except Exception:  # noqa: BLE001
            return False
        return bool(rows)

    def _enum_value_exists(self, enum_type_id: Any, code: Any) -> bool:
        try:
            rows = tenant_scoped_query(self._ds, 
                'SELECT 1 FROM enum_values WHERE enum_type_id = ? AND code = ? '
                'AND is_active = 1 LIMIT 1', [enum_type_id, code])
        except Exception:  # noqa: BLE001
            return False
        return bool(rows)

    def _build_cfg(self, row: Mapping[str, Any]) -> CaseTypeConfig:
        # lint L12 需要执行器注册表；并行测试可能清空注册表，装载配置前先幂等补登记。
        self._ensure_domain_executors()
        try:
            cfg = CaseTypeConfig.from_row(row)
            lint_config(
                cfg,
                sequence_exists=self._sequence_exists,
                enum_type_exists=self._enum_type_exists,
                enum_value_exists=self._enum_value_exists,
                action_exists=is_action_registered,
            )
        except CaseConfigError as exc:
            raise _as_error(exc)
        return cfg

    def _emit(self, event_name: str, entity_id: Any, payload: Dict[str, Any],
              dedupe_key: Optional[str] = None) -> Optional[str]:
        body = build_case_event_payload(event_name, **payload)
        contract = PublisherContract(
            app_id='platform', name=event_name, entity='case', trigger='manual')
        return enqueue_event(
            self._ds, contract, entity_id, body, dedupe_key=dedupe_key)

    def _update_case(self, case_row: Mapping[str, Any], **fields: Any) -> Dict[str, Any]:
        """乐观锁更新 cases（doc_version+1）；冲突抛 CASE_CONFLICT。"""
        version = int(case_row.get('doc_version') or 1)
        fields.setdefault('updated_at', now_str())
        updated = MetaRepository(self._ds, 'case').update_allowed(
            case_row.get('id'), fields,
            expected_version=version, version_column='doc_version')
        if not updated:
            raise CaseError(
                CASE_CONFLICT,
                '案件并发冲突（doc_version={0}）'.format(version))
        return self._load_case(case_row.get('id'))

    def touch_case(self, case_id: Any, actor: str = '') -> Dict[str, Any]:
        """仅推进 updated_by / updated_at（乐观锁 +1），不改变状态与阶段。"""
        case_row = self._load_case(case_id)
        if not case_row:
            raise CaseError(CASE_NOT_FOUND, '案件不存在: {0!r}'.format(case_id))
        fields = {'updated_by': str(actor or '')}
        return self._update_case(case_row, **fields)

    def _recompute_totals(self, case_id: Any) -> None:
        rows = tenant_scoped_query(self._ds, 
            'SELECT COALESCE(SUM(qty_affected), 0) AS total_qty, '
            'COALESCE(SUM(COALESCE(amount, 0)), 0) AS total_amount '
            'FROM case_lines WHERE case_id = ?', [case_id])
        totals = rows[0] if rows else {'total_qty': 0, 'total_amount': 0}
        tenant_scoped_execute(self._ds, 
            'UPDATE cases SET total_qty = ?, total_amount = ?, updated_at = ? '
            'WHERE id = ?',
            [float(totals.get('total_qty') or 0),
             float(totals.get('total_amount') or 0), now_str(), case_id])

    def _recompute_line_dispositioned(self, line_id: Any) -> None:
        if line_id in (None, ''):
            return
        rows = tenant_scoped_query(self._ds, 
            "SELECT COALESCE(SUM(qty), 0) AS qty FROM case_actions "
            "WHERE case_line_id = ? AND action_group = ? AND status = 'executed'",
            [line_id, ACTION_GROUP_DISPOSITION])
        qty = float(rows[0].get('qty') or 0) if rows else 0.0
        tenant_scoped_execute(self._ds, 
            'UPDATE case_lines SET qty_dispositioned = ? WHERE id = ?',
            [qty, line_id])

    def _max_seq_no(self, case_id: Any) -> int:
        rows = tenant_scoped_query(self._ds, 
            'SELECT COALESCE(MAX(seq_no), 0) AS seq_no FROM case_actions '
            'WHERE case_id = ?', [case_id])
        return int(rows[0].get('seq_no') or 0) if rows else 0

    # ──────────────────────────────────────────────────────────────
    # 内部：行 / 链接 / 动作写
    # ──────────────────────────────────────────────────────────────

    def _insert_line(self, case_id: Any, data: Mapping[str, Any], line_no: int,
                     actor: str) -> int:
        qty = _opt_float(data.get('qty_affected')) or 0.0
        if qty < 0:
            raise CaseError(CASE_QTY_INVALID, 'qty_affected 不能为负: {0}'.format(qty))
        now = now_str()
        return MetaRepository(self._ds, 'case_line').insert({
            'tenant_id': self._tenant_id,
            'case_id': case_id,
            'line_no': line_no,
            'source_line_type': data.get('source_line_type'),
            'source_line_id': data.get('source_line_id'),
            'item_id': data.get('item_id'),
            'uom_id': data.get('uom_id'),
            'qty_affected': qty,
            'qty_dispositioned': 0,
            'amount': _opt_float(data.get('amount')),
            'currency': data.get('currency'),
            'lot_no': data.get('lot_no'),
            'serial_no': data.get('serial_no'),
            'hu_no': data.get('hu_no'),
            'location_id': data.get('location_id'),
            'defect_code': data.get('defect_code'),
            'defect_text': data.get('defect_text'),
            'batch_key': data.get('batch_key') or '',
            'remark': data.get('remark'),
            'created_at': now,
            'created_by': actor,
            'updated_by': actor,
        })

    def _insert_link(self, case_id: Any, data: Mapping[str, Any], actor: str) -> int:
        relation = str(data.get('relation') or '').strip()
        object_type = str(data.get('object_type') or '').strip()
        object_id = str(data.get('object_id') or '').strip()
        if relation not in LINK_RELATIONS or not object_type or not object_id:
            raise CaseError(
                CASE_LINK_INVALID,
                '链接非法（relation={0!r}, object_type={1!r}, object_id={2!r}）'.format(
                    relation, object_type, object_id))
        existing = tenant_scoped_query(self._ds, 
            'SELECT 1 FROM case_links WHERE tenant_id = ? AND case_id = ? '
            'AND relation = ? AND object_type = ? AND object_id = ? LIMIT 1',
            [self._tenant_id, case_id, relation, object_type, object_id])
        if existing:
            raise CaseError(
                CASE_LINK_INVALID,
                '链接已存在: {0}/{1}/{2}'.format(relation, object_type, object_id))
        try:
            return self._ds.insert('case_links', {
                'tenant_id': self._tenant_id,
                'case_id': case_id,
                'relation': relation,
                'object_type': object_type,
                'object_id': object_id,
                'direction': data.get('direction'),
                'remark': data.get('remark'),
                'created_at': now_str(),
                'created_by': actor,
                'updated_by': actor,
            })
        except sqlite3.IntegrityError as exc:
            raise CaseError(CASE_LINK_INVALID, '链接唯一键冲突: {0}'.format(exc))

    def _update_action(self, action_id: Any, **fields: Any) -> None:
        assigns = ', '.join('{0} = ?'.format(key) for key in fields)
        params = list(fields.values()) + [action_id]
        tenant_scoped_execute(self._ds, 
            'UPDATE case_actions SET {0} WHERE id = ?'.format(assigns), params)

    # ──────────────────────────────────────────────────────────────
    # 1. 开案
    # ──────────────────────────────────────────────────────────────

    def _equipment_criticality(self, equipment_id: Any) -> Optional[str]:
        """读设备关键度（A/B/C）；缺表/缺行返回 None，不阻断开案。"""
        try:
            rows = tenant_scoped_query(self._ds, 
                'SELECT criticality FROM equipment WHERE id = ?', [equipment_id])
        except Exception:  # noqa: BLE001 - 精简夹具可能未建 equipment 表
            return None
        if not rows:
            return None
        return str(rows[0].get('criticality') or '').strip().upper() or None

    def _resolve_severity(self, payload: Mapping[str, Any], cfg: CaseTypeConfig,
                          source_object_type: str,
                          source_object_id: str) -> tuple:
        """G5：严重度取值顺序 = 显式传值 → 设备关键度默认 → 类型默认；返回 (值, 来源)。"""
        explicit = str(payload.get('severity') or '').strip()
        if explicit:
            return explicit, 'payload'
        if source_object_type == 'equipment' and source_object_id not in ('', '-'):
            criticality = self._equipment_criticality(source_object_id)
            mapped = SEVERITY_BY_EQUIPMENT_CRITICALITY.get(criticality or '')
            if mapped:
                return mapped, 'equipment.criticality={0}'.format(criticality)
        return str(cfg.default_severity), 'case_type.default_severity'

    def open_case(self, payload: Mapping[str, Any], actor: str = '',
                  commit: bool = True) -> Dict[str, Any]:
        payload = dict(payload or {})
        type_row = self._locate_case_type(payload)
        cfg = self._build_cfg(type_row)
        if cfg.status != 'active':
            raise CaseError(
                CASE_TYPE_DISABLED, '案件类型已停用: {0}'.format(cfg.code))

        source_object_type = str(payload.get('source_object_type') or '').strip()
        if not cfg.allows_source(source_object_type):
            raise CaseError(
                CASE_SOURCE_INVALID,
                '来源对象类型 {0!r} 不在类型 {1} 的 source_object_types 内'.format(
                    source_object_type, cfg.code))
        if source_object_type == MANUAL_SOURCE_OBJECT_TYPE:
            source_object_id = str(payload.get('source_object_id') or '').strip() or '-'
        else:
            source_object_id = str(payload.get('source_object_id') or '').strip()
            if not source_object_id:
                raise CaseError(
                    CASE_SOURCE_INVALID,
                    '非手工来源必须提供 source_object_id')

        reason_code = str(payload.get('reason_code') or '').strip() or None
        if reason_code and cfg.reason_enum_type_id \
                and not self._enum_value_exists(cfg.reason_enum_type_id, reason_code):
            raise CaseError(
                CASE_REASON_INVALID,
                '原因码 {0!r} 不在枚举 {1} 的启用值内'.format(
                    reason_code, cfg.reason_enum_type_id))

        severity, severity_source = self._resolve_severity(
            payload, cfg, source_object_type, source_object_id)
        if severity not in SEVERITIES:
            raise CaseError(
                CASE_TYPE_INVALID,
                'severity={0!r} 非法（合法值: {1}）'.format(severity, list(SEVERITIES)))

        liability_party_type = str(payload.get('liability_party_type') or '').strip() or None
        if cfg.liability_mode == 'none' and liability_party_type:
            raise CaseError(
                CASE_LIABILITY_INVALID,
                '类型 {0} 的 liability_mode=none，不得填写责任方 {1!r}'.format(
                    cfg.code, liability_party_type))

        parent_case_id = payload.get('parent_case_id')
        if parent_case_id not in (None, ''):
            parent = self._load_case(parent_case_id)
            if not parent:
                raise CaseError(
                    CASE_PARENT_INVALID,
                    '父案例不存在: {0!r}'.format(parent_case_id))
            if (parent.get('case_type_code') != cfg.code
                    and not payload.get('allow_cross_type_parent')):
                raise CaseError(
                    CASE_PARENT_INVALID,
                    '父子案例类型必须一致（父 {0!r} / 子 {1!r}）'.format(
                        parent.get('case_type_code'), cfg.code))
        else:
            parent_case_id = None

        detected_dt = _coerce_dt(payload.get('detected_at')) or datetime.now()
        detected_at = detected_dt.isoformat(sep=' ', timespec='seconds')
        opened_at = now_str()
        due_at = payload.get('due_at')
        if not due_at and cfg.due_days is not None:
            due_at = (datetime.now() + timedelta(days=cfg.due_days)).isoformat(
                sep=' ', timespec='seconds')

        # [B6 2026-12-14] 服务台 profile：首响时限在建单时按 case_type.config
        #   first_response_hours 固化一次，改派/配置变更不影响存量（D-B6-06/24）。
        first_response_due_at = payload.get('first_response_due_at')
        if not first_response_due_at:
            hours = (cfg.config or {}).get('first_response_hours')
            if hours not in (None, ''):
                first_response_due_at = (
                    datetime.now() + timedelta(hours=float(hours))).isoformat(
                    sep=' ', timespec='seconds')

        channel = str(payload.get('channel') or '').strip() or None
        if channel and channel not in CASE_CHANNELS:
            raise CaseError(
                CASE_TYPE_INVALID,
                'channel={0!r} 非法（合法值: {1}）'.format(
                    channel, list(CASE_CHANNELS)))

        # 取号必须在业务事务之前（引擎拒绝事务内取号）
        case_no = str(payload.get('case_no') or '').strip()
        if not case_no:
            if self._ds.in_transaction:
                raise CaseError(
                    CASE_NO_REQUIRED,
                    '开案取号必须在事务外执行，调用方需先取号并传 case_no')
            case_no = NumberSequenceEngine(self._ds).allocate(
                self._sequence_config(cfg),
                date_values={'detected_date': detected_dt})

        started = self._transaction(commit)
        try:
            case_id = self._ds.insert('cases', {
                'tenant_id': self._tenant_id,
                'case_no': case_no,
                'case_type_id': cfg.id,
                'case_type_code': cfg.code,
                'source_object_type': source_object_type,
                'source_object_id': source_object_id,
                'source_doc_no': payload.get('source_doc_no'),
                'title': payload.get('title') or cfg.name or case_no,
                'description': payload.get('description'),
                'reason_code': reason_code,
                'reason_text': payload.get('reason_text'),
                'severity': severity,
                'status': 'open',
                'stage': cfg.initial_stage,
                'parent_case_id': parent_case_id,
                'liability_party_type': liability_party_type,
                'liability_party_id': payload.get('liability_party_id'),
                'owner_user_id': payload.get('owner_user_id'),
                'org_id': payload.get('org_id'),
                'currency': payload.get('currency'),
                'total_qty': 0,
                'total_amount': 0,
                'detected_at': detected_at,
                'opened_at': opened_at,
                'opened_by': actor,
                'due_at': due_at,
                'channel': channel,
                'confidential': 1 if payload.get('confidential') else 0,
                'first_response_due_at': first_response_due_at,
                'external_ref': payload.get('external_ref'),
                'remark': payload.get('remark'),
                'reopen_count': 0,
                'doc_version': 1,
                'created_at': opened_at,
                'created_by': actor,
                'updated_by': actor,
                'updated_at': opened_at,
            })

            for index, line in enumerate(payload.get('lines') or [], 1):
                self._insert_line(case_id, dict(line or {}), index, actor)
            for link in payload.get('links') or []:
                self._insert_link(case_id, dict(link or {}), actor)

            self._recompute_totals(case_id)

            self._emit(
                CASE_OPENED, case_id,
                {
                    'case_id': case_id,
                    'case_no': case_no,
                    'case_type_code': cfg.code,
                    'source_object_type': source_object_type,
                    'source_object_id': source_object_id,
                    'severity': severity,
                    'severity_source': severity_source,
                    'status': 'open',
                    'stage': cfg.initial_stage,
                },
                dedupe_key=case_event_dedupe_key(CASE_OPENED, case_id=case_id))

            case_dict = self._load_case(case_id)
            if severity == 'critical':
                on_case_opened(self._ds, case_dict, actor)

            if started and commit:
                self._ds.commit()
        except Exception:
            if started:
                self._ds.rollback()
            raise
        return self._load_case(case_id)

    def _locate_case_type(self, payload: Mapping[str, Any]) -> Dict[str, Any]:
        type_id = payload.get('case_type_id')
        type_code = payload.get('case_type_code') or payload.get('code')
        rows: List[Dict[str, Any]] = []
        if type_id not in (None, ''):
            rows = tenant_scoped_query(self._ds, 
                'SELECT * FROM case_types WHERE id = ? AND tenant_id = ?',
                [type_id, self._tenant_id])
        elif type_code:
            rows = tenant_scoped_query(self._ds, 
                'SELECT * FROM case_types WHERE code = ? AND tenant_id = ?',
                [type_code, self._tenant_id])
        if not rows:
            raise CaseError(
                CASE_TYPE_NOT_FOUND,
                '案件类型不存在: id={0!r} code={1!r}'.format(type_id, type_code))
        return rows[0]

    def next_case_no(self, case_type_code: str) -> str:
        """预取案件编号；必须在业务事务外调用（开案事务内不可取号）。"""
        if getattr(self._ds, 'in_transaction', False):
            raise CaseError(
                CASE_NO_REQUIRED,
                '开案取号必须在事务外执行，调用方需先取号并传 case_no')
        type_row = self._locate_case_type({'case_type_code': case_type_code})
        cfg = CaseTypeConfig.from_row(type_row)
        return NumberSequenceEngine(self._ds).allocate(
            self._sequence_config(cfg),
            date_values={'detected_date': datetime.now()})

    def _sequence_config(self, cfg: CaseTypeConfig) -> Dict[str, Any]:
        if cfg.number_sequence_id is not None:
            rows = tenant_scoped_query(self._ds, 
                'SELECT * FROM number_sequences WHERE id = ? AND status = ? '
                'AND tenant_id = ?',
                [cfg.number_sequence_id, 'active', self._tenant_id])
        else:
            rows = tenant_scoped_query(self._ds, 
                'SELECT * FROM number_sequences WHERE code = ? AND status = ? '
                'AND tenant_id = ?',
                ['CASE_NO', 'active', self._tenant_id])
        if not rows:
            raise CaseError(
                CASE_TYPE_INVALID,
                '类型 {0} 未配置可用的编号序列（number_sequence_id / CASE_NO）'.format(
                    cfg.code))
        row = rows[0]
        return {
            'code': row.get('code'),
            'pattern': row.get('pattern'),
            'start_value': row.get('start_value') or 1,
            'on_exhaust': row.get('on_exhaust') or 'error',
            'date_field': row.get('date_field') or 'detected_date',
            'scope_fields': row.get('scope_fields'),
        }

    # ──────────────────────────────────────────────────────────────
    # 2. 加行
    # ──────────────────────────────────────────────────────────────

    def add_line(self, case_id: Any, payload: Mapping[str, Any], actor: str = '',
                 commit: bool = True) -> Dict[str, Any]:
        payload = dict(payload or {})
        case = self._require_case(case_id)
        if case.get('status') not in EDITABLE_CASE_STATUSES:
            raise CaseError(
                CASE_TRANSITION_INVALID,
                '案件状态 {0!r} 不允许加行'.format(case.get('status')))
        cfg = self._load_type_for_case(case)

        qty = float(payload.get('qty_affected') or 0)
        if qty < 0:
            raise CaseError(CASE_QTY_INVALID, 'qty_affected 不能为负: {0}'.format(qty))
        defect_code = str(payload.get('defect_code') or '').strip()
        if defect_code and cfg.defect_enum_type_id \
                and not self._enum_value_exists(cfg.defect_enum_type_id, defect_code):
            raise CaseError(
                CASE_DEFECT_INVALID,
                '缺陷码 {0!r} 不在枚举 {1} 的启用值内'.format(
                    defect_code, cfg.defect_enum_type_id))

        next_line_no = self.lines.next_sequence(case_id)

        started = self._transaction(commit)
        try:
            line_id = self._insert_line(case_id, payload, next_line_no, actor)
            self._recompute_totals(case_id)
            if started and commit:
                self._ds.commit()
        except Exception:
            if started:
                self._ds.rollback()
            raise
        return self._load_line(line_id)

    # ──────────────────────────────────────────────────────────────
    # 3. 加链接
    # ──────────────────────────────────────────────────────────────

    def add_link(self, case_id: Any, payload: Mapping[str, Any], actor: str = '',
                 commit: bool = True) -> Dict[str, Any]:
        payload = dict(payload or {})
        case = self._require_case(case_id)
        if case.get('status') not in EDITABLE_CASE_STATUSES:
            raise CaseError(
                CASE_TRANSITION_INVALID,
                '案件状态 {0!r} 不允许加链接'.format(case.get('status')))

        started = self._transaction(commit)
        try:
            link_id = self._insert_link(case_id, payload, actor)
            if started and commit:
                self._ds.commit()
        except Exception:
            if started:
                self._ds.rollback()
            raise
        rows = tenant_scoped_query(self._ds, 'SELECT * FROM case_links WHERE id = ?', [link_id])
        return rows[0] if rows else {}

    def remove_link(self, case_id: Any, link_id: Any, actor: str = '',
                    commit: bool = True) -> Dict[str, Any]:
        """移除关联（仅未终态案件；按 case_id 限定防越权删除）。"""
        case = self._require_case(case_id)
        if case.get('status') not in EDITABLE_CASE_STATUSES:
            raise CaseError(
                CASE_TRANSITION_INVALID,
                '案件状态 {0!r} 不允许移除链接'.format(case.get('status')))
        rows = tenant_scoped_query(self._ds, 
            'SELECT * FROM case_links WHERE id = ? AND case_id = ? AND tenant_id = ?',
            [link_id, case_id, self._tenant_id])
        if not rows:
            raise CaseError(CASE_LINK_INVALID,
                            '关联不存在: {0}'.format(link_id))
        started = self._transaction(commit)
        try:
            tenant_scoped_execute(self._ds, 
                'DELETE FROM case_links WHERE id = ? AND tenant_id = ?',
                [link_id, self._tenant_id])
            if started and commit:
                self._ds.commit()
        except Exception:
            if started:
                self._ds.rollback()
            raise
        return rows[0]

    # ──────────────────────────────────────────────────────────────
    # 4. 阶段推进
    # ──────────────────────────────────────────────────────────────

    def change_stage(self, case_id: Any, stage: str, actor: str = '',
                     commit: bool = True) -> Dict[str, Any]:
        case = self._require_case(case_id)
        if is_case_terminal(case.get('status')) or case.get('status') == 'closed':
            raise CaseError(
                CASE_TRANSITION_INVALID,
                '案件状态 {0!r} 不允许推进阶段'.format(case.get('status')))
        cfg = self._load_type_for_case(case)
        from_stage = str(case.get('stage') or '')
        try:
            target = next_stage(cfg, from_stage, stage)
        except CaseLifecycleError as exc:
            raise _as_error(exc)

        started = self._transaction(commit)
        try:
            updated = self._update_case(
                case, stage=target, updated_by=actor)
            self._emit(CASE_STAGE_CHANGED, case_id, {
                'case_id': case_id,
                'case_no': case.get('case_no'),
                'from_stage': from_stage,
                'to_stage': target,
            })
            if started and commit:
                self._ds.commit()
        except Exception:
            if started:
                self._ds.rollback()
            raise
        return updated

    # ──────────────────────────────────────────────────────────────
    # 5. 提出动作
    # ──────────────────────────────────────────────────────────────

    def propose_action(self, case_id: Any, payload: Mapping[str, Any],
                       actor: str = '', commit: bool = True) -> Dict[str, Any]:
        payload = dict(payload or {})
        case = self._require_case(case_id)
        if case.get('status') not in ('open', 'in_progress'):
            raise CaseError(
                CASE_TRANSITION_INVALID,
                '案件状态 {0!r} 不允许提出动作'.format(case.get('status')))
        cfg = self._load_type_for_case(case)

        action_code = str(payload.get('action_code') or '').strip()
        if action_code == VERIFICATION_ACTION_CODE \
                or action_code not in cfg.allowed_action_codes:
            raise CaseError(
                CASE_ACTION_NOT_ALLOWED,
                '动作 {0!r} 不在类型 {1} 的 allowed_action_codes 内'.format(
                    action_code, cfg.code))
        self._ensure_domain_executors()
        definition = get_case_action_def(cfg.code, action_code)
        if definition is None:
            raise CaseError(
                CASE_ACTION_NOT_SUPPORTED,
                '动作 {0!r} 未在执行器注册表注册'.format(action_code))

        qty = _opt_float(payload.get('qty'))
        if definition.qty_mode == 'none':
            qty = None
        elif definition.qty_mode == 'required' and qty is None:
            raise CaseError(CASE_QTY_INVALID, '动作 {0} 必须提供数量'.format(action_code))
        elif qty is not None and qty <= 0:
            raise CaseError(CASE_QTY_INVALID, '动作数量必须 > 0，实际 {0}'.format(qty))
        amount = _opt_float(payload.get('amount'))

        line_id = payload.get('case_line_id')
        line: Optional[Dict[str, Any]] = None
        if line_id not in (None, ''):
            line = self._load_line(line_id)
            if not line or int(line.get('case_id')) != int(case_id) \
                    or float(line.get('qty_affected') or 0) < 0:
                raise CaseError(
                    CASE_LINE_INVALID,
                    'case_line_id={0!r} 不属于该案件'.format(line_id))

        action_group = definition.action_group
        if action_group == ACTION_GROUP_DISPOSITION and qty is not None and line is None:
            raise CaseError(CASE_LINE_REQUIRED, '处置动作必须指定 case_line_id')

        if action_group == ACTION_GROUP_DISPOSITION and line is not None and qty is not None:
            rows = tenant_scoped_query(self._ds, 
                "SELECT COALESCE(SUM(qty), 0) AS used FROM case_actions "
                "WHERE case_line_id = ? AND action_group = ? "
                "AND status NOT IN ('cancelled', 'rejected')",
                [line.get('id'), ACTION_GROUP_DISPOSITION])
            used = float(rows[0].get('used') or 0) if rows else 0.0
            if used + qty > float(line.get('qty_affected') or 0):
                raise CaseError(
                    CASE_QTY_EXCEEDED,
                    '数量守恒越界: 已占用 {0} + 本次 {1} > 影响量 {2}'.format(
                        used, qty, line.get('qty_affected')))

        if cfg.liability_mode == 'required' \
                and action_group == ACTION_GROUP_DISPOSITION:
            if not (case.get('liability_party_type')
                    or payload.get('liability_party_type')):
                raise CaseError(
                    CASE_LIABILITY_REQUIRED,
                    '类型 {0} 要求处置动作填写责任方'.format(cfg.code))

        reason_code = str(payload.get('reason_code') or '').strip()
        batch_key = str(payload.get('batch_key') or '').strip()
        # 先算出头级 seq_no（同案件 MAX+1），行级动作同样递增
        seq_no = self._max_seq_no(case_id) + 1
        if line is not None:
            # 处置动作按数量分批：同价同量的重复提议仍视为重复，不同数量视为新批次
            qty_part = ''
            if action_group == ACTION_GROUP_DISPOSITION and qty is not None:
                qty_part = ':{0:g}'.format(qty)
            dedupe_key = '{0}:L{1}:{2}:{3}:{4}{5}'.format(
                case_id, line.get('id'), reason_code, action_code, batch_key,
                qty_part)
        else:
            dedupe_key = '{0}:H:{1}:{2}:{3}'.format(
                case_id, reason_code, action_code, seq_no)

        duplicated = tenant_scoped_query(self._ds, 
            "SELECT 1 FROM case_actions WHERE case_id = ? AND dedupe_key = ? "
            "AND status NOT IN ('cancelled', 'rejected') LIMIT 1",
            [case_id, dedupe_key])
        if duplicated:
            raise CaseError(
                CASE_ACTION_DUPLICATE,
                '动作已存在（未终结）: {0}'.format(dedupe_key))

        # 审批阈值金额回退：payload 未给金额时用行金额参与判定（存储仍以 payload 为准）
        threshold_amount = amount
        if threshold_amount is None and line is not None:
            threshold_amount = _opt_float(line.get('amount'))
        approval_required = requires_approval(
            cfg, action_code, qty, threshold_amount)
        status = 'approval_pending' if approval_required else 'approved'
        decided_by = None if approval_required else 'system:auto'
        decided_at = None if approval_required else now_str()

        started = self._transaction(commit)
        try:
            if case.get('status') == 'open':
                case = self._update_case(
                    case, status='in_progress', updated_by=actor)
            now = now_str()
            action_id = self._ds.insert('case_actions', {
                'tenant_id': self._tenant_id,
                'case_id': case_id,
                'case_line_id': line.get('id') if line else None,
                'dedupe_key': dedupe_key,
                'action_code': action_code,
                'action_group': action_group,
                'seq_no': seq_no,
                'status': status,
                'qty': qty,
                'amount': amount,
                'currency': payload.get('currency') or case.get('currency'),
                'liability_party_type': payload.get('liability_party_type')
                or case.get('liability_party_type'),
                'liability_party_id': payload.get('liability_party_id'),
                'reason_code': reason_code or None,
                'batch_key': batch_key,
                'approval_required': 1 if approval_required else 0,
                'approval_task_id': None,
                'decided_by': decided_by,
                'decided_at': decided_at,
                'executor_key': definition.executor_key,
                'external_ref': payload.get('external_ref'),
                'due_at': payload.get('due_at'),
                'remark': payload.get('remark'),
                'created_at': now,
                'created_by': actor,
                'updated_by': actor,
            })
            if approval_required:
                # [K5] 审批接线：解析策略 → 建待办 → 回写 approval_task_id（同事务）
                info = self._resolve_approval(action_id) or {}
                if not info.get('required') or not info.get('snapshot'):
                    raise CaseError(
                        CASE_APPROVAL_POLICY_MISSING,
                        '动作需审批但未命中 approval_policies（fail-closed）')
                task_id = self._create_approval_task(
                    action_id, info['snapshot'], actor)
                if not task_id:
                    raise CaseError(
                        CASE_APPROVAL_POLICY_MISSING,
                        '动作需审批但审批任务创建失败（fail-closed）')
                self._update_action(
                    action_id, approval_task_id=task_id, updated_by=actor)
            self._emit(CASE_ACTION_PROPOSED, case_id, {
                'case_id': case_id,
                'action_id': action_id,
                'action_code': action_code,
                'qty': qty,
                'amount': amount,
                'approval_required': bool(approval_required),
            })
            if not approval_required:
                self._emit(CASE_ACTION_APPROVED, case_id, {
                    'case_id': case_id,
                    'action_id': action_id,
                    'action_code': action_code,
                    'decided_by': decided_by,
                })
            if started and commit:
                self._ds.commit()
        except Exception:
            if started:
                self._ds.rollback()
            raise
        return self._load_action(action_id)

    # ──────────────────────────────────────────────────────────────
    # 5.5 审批决策（K5）
    # ──────────────────────────────────────────────────────────────

    def decide_action(self, action_id: Any, approved: bool, actor: str = '',
                      comment: str = '', task_id: Any = None,
                      commit: bool = True) -> Dict[str, Any]:
        """审批决策：approval_pending → approved / rejected（同事务留痕）。"""
        action = self._require_action(action_id)
        if action.get('status') != 'approval_pending':
            raise CaseError(
                CASE_ACTION_STATE_INVALID,
                '动作状态 {0!r} 不允许审批（需 approval_pending）'.format(
                    action.get('status')))
        bound_task = action.get('approval_task_id')
        if task_id not in (None, '') and bound_task not in (None, ''):
            if str(task_id) != str(bound_task):
                raise CaseError(
                    CASE_ACTION_STATE_INVALID,
                    '审批任务归属不符: task_id={0!r} 动作绑定 {1!r}'.format(
                        task_id, bound_task))
        target = 'approved' if approved else 'rejected'
        try:
            assert_action_transition(action.get('status'), target)
        except CaseLifecycleError as exc:
            raise _as_error(exc)

        started = self._transaction(commit)
        try:
            fields: Dict[str, Any] = {
                'status': target,
                'decided_by': actor,
                'decided_at': now_str(),
                'updated_by': actor,
            }
            comment = str(comment or '').strip()
            if comment:
                remark = action.get('remark')
                fields['remark'] = '{0}\n{1}'.format(remark, comment) \
                    if remark else comment
            self._update_action(action_id, **fields)
            if approved:
                # [K10e 2026-11-20] 决策 D3-A：批准后按配置生成整改任务（幂等）
                from meta.services.case_remediation_task import create_for_action
                case_row = self._load_case(action.get('case_id')) or {}
                create_for_action(self._ds, action, case_row, actor=actor or 'system')
                self._emit(CASE_ACTION_APPROVED, action.get('case_id'), {
                    'case_id': action.get('case_id'),
                    'action_id': action_id,
                    'action_code': action.get('action_code'),
                    'decided_by': actor,
                    'comment': comment,
                })
            if started and commit:
                self._ds.commit()
        except Exception:
            if started:
                self._ds.rollback()
            raise
        return self._load_action(action_id)

    def approve_action(self, action_id: Any, actor: str = '', comment: str = '',
                       task_id: Any = None, commit: bool = True) -> Dict[str, Any]:
        return self.decide_action(
            action_id, True, actor=actor, comment=comment,
            task_id=task_id, commit=commit)

    def reject_action(self, action_id: Any, actor: str = '', comment: str = '',
                      task_id: Any = None, commit: bool = True) -> Dict[str, Any]:
        return self.decide_action(
            action_id, False, actor=actor, comment=comment,
            task_id=task_id, commit=commit)

    # ──────────────────────────────────────────────────────────────
    # 6. 执行动作
    # ──────────────────────────────────────────────────────────────

    def execute_action(self, action_id: Any, actor: str = '',
                       commit: bool = True) -> Dict[str, Any]:
        action = self._require_action(action_id)
        if action.get('status') == 'executed':
            return action
        if action.get('approval_required') and action.get('status') not in (
                'approved', 'rejected', 'cancelled'):
            raise CaseError(
                CASE_APPROVAL_REQUIRED,
                '动作 {0} 需审批通过后才能执行（当前 {1}）'.format(
                    action_id, action.get('status')))
        if action.get('status') != 'approved':
            raise CaseError(
                CASE_ACTION_STATE_INVALID,
                '动作状态 {0!r} 不允许执行'.format(action.get('status')))

        case = self._require_case(action.get('case_id'))
        cfg = self._load_type_for_case(case)
        self._ensure_domain_executors()
        executor = get_case_executor(cfg.code, action.get('action_code'))
        if executor is None:
            raise CaseError(
                CASE_ACTION_NOT_SUPPORTED,
                '动作 {0!r} 无执行器'.format(action.get('action_code')))

        started = self._transaction(commit)
        try:
            cursor = tenant_scoped_execute(self._ds, 
                "UPDATE case_actions SET status = 'executing', updated_by = ? "
                "WHERE id = ? AND status = 'approved'",
                [actor, action_id])
            if not getattr(cursor, 'rowcount', 0):
                fresh = self._load_action(action_id)
                if fresh and fresh.get('status') == 'executed':
                    if started and commit:
                        self._ds.commit()
                    return fresh
                raise CaseError(
                    CASE_ACTION_STATE_INVALID,
                    '动作 {0} 状态已变化，无法执行'.format(action_id))

            try:
                result = self._apply_execution(
                    self._load_action(action_id), case, cfg, executor, actor)
            except CaseExecutionError as exc:
                self._mark_failed(action_id, exc.code, str(exc), actor)
                if started:
                    self._ds.commit()
                raise CaseError(exc.code, str(exc))
            except CaseError:
                raise
            except Exception as exc:  # noqa: BLE001 - 执行器任何异常都落 failed
                logger.exception('[CaseService] 执行器异常 action_id=%s', action_id)
                self._mark_failed(
                    action_id, CASE_EXECUTOR_FAILED, str(exc), actor)
                if started:
                    self._ds.commit()
                raise CaseError(CASE_EXECUTOR_FAILED, str(exc))

            if started and commit:
                self._ds.commit()
            return result
        except Exception:
            if started and self._ds.in_transaction:
                self._ds.rollback()
            raise

    def _apply_execution(self, action: Mapping[str, Any], case: Mapping[str, Any],
                         cfg: CaseTypeConfig, executor: Any,
                         actor: str) -> Dict[str, Any]:
        """调用执行器并按结果落库（调用方已置 executing）。"""
        line = self._load_line(action.get('case_line_id'))
        ctx = CaseActionContext(
            data_source=self._ds,
            case=case,
            action=action,
            line=line,
            case_type=cfg,
            actor=actor,
        )
        executor.validate(ctx)
        result = executor.execute(ctx) or CaseExecutionResult()

        if result.status == 'pending':
            self._update_action(
                action.get('id'),
                status='executing',
                executor_key=self._executor_key(action, cfg),
                updated_by=actor,
            )
            return self._load_action(action.get('id'))

        return self._finish_action(
            action, case, external_ref=result.external_ref,
            result_payload=result.result, side_effects=result.side_effects,
            executor_key=self._executor_key(action, cfg), actor=actor)

    def _executor_key(self, action: Mapping[str, Any], cfg: CaseTypeConfig) -> str:
        definition = get_case_action_def(cfg.code, action.get('action_code'))
        if definition is not None:
            return definition.executor_key
        return str(action.get('executor_key') or '')

    def _finish_action(self, action: Mapping[str, Any], case: Mapping[str, Any],
                       external_ref: str, result_payload: Optional[Mapping[str, Any]],
                       side_effects: Any, executor_key: str,
                       actor: str) -> Dict[str, Any]:
        now = now_str()
        ref = str(external_ref or action.get('external_ref') or '')
        result_text = action.get('result')
        if result_payload is not None:
            result_text = json.dumps(
                dict(result_payload), ensure_ascii=False, default=str)
        self._update_action(
            action.get('id'),
            status='executed',
            executed_by=actor,
            executed_at=now,
            external_ref=ref,
            result=result_text,
            executor_key=executor_key,
            updated_by=actor,
        )
        self._recompute_line_dispositioned(action.get('case_line_id'))
        self._emit(
            CASE_ACTION_EXECUTED, case.get('id'),
            {
                'case_id': case.get('id'),
                'action_id': action.get('id'),
                'action_code': action.get('action_code'),
                'qty': action.get('qty'),
                'external_ref': ref,
                'side_effects': list(side_effects or ()),
            },
            dedupe_key=case_event_dedupe_key(
                CASE_ACTION_EXECUTED, action_id=action.get('id')))
        return self._load_action(action.get('id'))

    def _mark_failed(self, action_id: Any, code: str, message: str,
                     actor: str) -> None:
        self._update_action(
            action_id,
            status='failed',
            result=json.dumps(
                {'code': code, 'message': message}, ensure_ascii=False),
            updated_by=actor,
        )

    # ──────────────────────────────────────────────────────────────
    # 7. 异步完成
    # ──────────────────────────────────────────────────────────────

    def complete_action(self, action_id: Any, external_ref: str = '',
                        result: Optional[Mapping[str, Any]] = None,
                        actor: str = '', commit: bool = True) -> Dict[str, Any]:
        action = self._require_action(action_id)
        if action.get('status') != 'executing':
            raise CaseError(
                CASE_ACTION_STATE_INVALID,
                '动作状态 {0!r} 不允许完成（需 executing）'.format(action.get('status')))
        case = self._require_case(action.get('case_id'))
        cfg = self._load_type_for_case(case)

        started = self._transaction(commit)
        try:
            finished = self._finish_action(
                action, case, external_ref=external_ref,
                result_payload=result, side_effects=(),
                executor_key=self._executor_key(action, cfg), actor=actor)
            if started and commit:
                self._ds.commit()
        except Exception:
            if started:
                self._ds.rollback()
            raise
        return finished

    # ──────────────────────────────────────────────────────────────
    # 8. 取消动作
    # ──────────────────────────────────────────────────────────────

    def cancel_action(self, action_id: Any, reason: str = '', actor: str = '',
                      commit: bool = True) -> Dict[str, Any]:
        action = self._require_action(action_id)
        if action.get('status') == 'executed':
            raise CaseError(
                CASE_ACTION_STATE_INVALID, '已执行的动作不能取消')
        try:
            assert_action_transition(action.get('status'), 'cancelled')
        except CaseLifecycleError as exc:
            raise _as_error(exc)

        started = self._transaction(commit)
        try:
            self._update_action(
                action_id, status='cancelled',
                remark=reason or action.get('remark'), updated_by=actor)
            if started and commit:
                self._ds.commit()
        except Exception:
            if started:
                self._ds.rollback()
            raise
        return self._load_action(action_id)

    # ──────────────────────────────────────────────────────────────
    # 9. 标记解决
    # ──────────────────────────────────────────────────────────────

    def resolve_case(self, case_id: Any, close_code: Optional[str] = None,
                     note: str = '', actor: str = '',
                     commit: bool = True) -> Dict[str, Any]:
        case = self._require_case(case_id)

        pending = tenant_scoped_query(self._ds, 
            "SELECT id FROM case_actions WHERE case_id = ? AND action_group = ? "
            "AND status NOT IN ('executed', 'cancelled', 'rejected') LIMIT 1",
            [case_id, ACTION_GROUP_DISPOSITION])
        if pending:
            raise CaseError(
                CASE_CLOSE_BLOCKED,
                '仍有未完成的处置动作: {0}'.format(pending[0].get('id')))

        try:
            assert_transition(case.get('status'), 'resolved')
        except CaseLifecycleError as exc:
            raise _as_error(exc)

        started = self._transaction(commit)
        try:
            lines = tenant_scoped_query(self._ds, 
                'SELECT id FROM case_lines WHERE case_id = ?', [case_id])
            for line in lines:
                self._recompute_line_dispositioned(line.get('id'))
            updated = self._update_case(
                case,
                status='resolved',
                resolved_at=now_str(),
                resolved_by=actor,
                close_code=close_code,
                resolution_note=note or case.get('resolution_note'),
                updated_by=actor,
            )
            self._emit(CASE_RESOLVED, case_id, {
                'case_id': case_id,
                'case_no': case.get('case_no'),
                'close_code': close_code,
            })
            if started and commit:
                self._ds.commit()
        except Exception:
            if started:
                self._ds.rollback()
            raise
        return updated

    # ──────────────────────────────────────────────────────────────
    # 10. 效果验证
    # ──────────────────────────────────────────────────────────────

    def verify_effectiveness(self, case_id: Any, evidence_ref: str = '',
                             effective: bool = True, actor: str = '',
                             commit: bool = True) -> Dict[str, Any]:
        case = self._require_case(case_id)
        if case.get('status') != 'resolved':
            raise CaseError(
                CASE_TRANSITION_INVALID,
                '仅 resolved 案件可做效果验证（当前 {0!r}）'.format(case.get('status')))
        cfg = self._load_type_for_case(case)
        executor = get_case_executor(cfg.code, VERIFICATION_ACTION_CODE)
        if executor is None:
            raise CaseError(
                CASE_ACTION_NOT_SUPPORTED, 'effectiveness_verify 执行器未注册')

        seq_no = self._max_seq_no(case_id) + 1
        dedupe_key = '{0}:H::{1}:{2}'.format(
            case_id, VERIFICATION_ACTION_CODE, seq_no)
        now = now_str()

        started = self._transaction(commit)
        try:
            action_id = self._ds.insert('case_actions', {
                'tenant_id': self._tenant_id,
                'case_id': case_id,
                'case_line_id': None,
                'dedupe_key': dedupe_key,
                'action_code': VERIFICATION_ACTION_CODE,
                'action_group': ACTION_GROUP_VERIFICATION,
                'seq_no': seq_no,
                'status': 'approved',
                'qty': None,
                'amount': None,
                'currency': case.get('currency'),
                'reason_code': None,
                'batch_key': '',
                'approval_required': 0,
                'approval_task_id': None,
                'decided_by': 'system:auto',
                'decided_at': now,
                'executor_key': VERIFICATION_EXECUTOR_KEY,
                'external_ref': evidence_ref or None,
                'created_at': now,
                'created_by': actor,
                'updated_by': actor,
            })
            action = self._load_action(action_id)
            executed = self._apply_execution(action, case, cfg, executor, actor)

            base = {}
            if executed.get('result'):
                try:
                    base = json.loads(executed.get('result'))
                except (TypeError, ValueError):
                    base = {}
            base['effective'] = bool(effective)
            self._update_action(
                action_id,
                result=json.dumps(base, ensure_ascii=False),
                updated_by=actor)
            if started and commit:
                self._ds.commit()
        except Exception:
            if started:
                self._ds.rollback()
            raise
        return self._load_action(action_id)

    # ──────────────────────────────────────────────────────────────
    # 11. 关闭
    # ──────────────────────────────────────────────────────────────

    def close_case(self, case_id: Any, evidence_ref: str = '', actor: str = '',
                   commit: bool = True) -> Dict[str, Any]:
        trace_id = uuid4().hex
        rule_key = RULES[CASE_CLOSE_OPEN_WORK_ORDER]['rule_key']
        case = self._require_case(case_id)
        if case.get('status') != 'resolved':
            raise CaseError(
                CASE_TRANSITION_INVALID,
                '仅 resolved 案件可关闭（当前 {0!r}）'.format(case.get('status')))
        cfg = self._load_type_for_case(case)

        if cfg.close_requires_verification:
            verified = tenant_scoped_query(self._ds, 
                "SELECT 1 FROM case_actions WHERE case_id = ? AND action_group = ? "
                "AND action_code = ? AND status = 'executed' LIMIT 1",
                [case_id, ACTION_GROUP_VERIFICATION, VERIFICATION_ACTION_CODE])
            if not verified:
                raise CaseError(
                    CASE_VERIFICATION_REQUIRED, '关闭前必须完成效果验证')
        if cfg.close_evidence_required and not str(evidence_ref or '').strip():
            trace_rule(self._ds, trace_id=trace_id, rule_key=rule_key,
                       object_type='case', object_id=case_id,
                       decision='block', violation_code=CASE_EVIDENCE_REQUIRED,
                       parameter_code=PARAM_CLOSE_EVIDENCE_MIN,
                       message='关闭缺少证据引用', actor=actor)
            raise CaseError(CASE_EVIDENCE_REQUIRED, '关闭必须提供证据引用')
        if cfg.close_evidence_required:
            self._assert_close_evidence_count(case_id, evidence_ref,
                                              trace_id=trace_id, actor=actor)
        if cfg.close_code_required:
            self._assert_close_codes(case_id, trace_id=trace_id, actor=actor)

        # G3：关联工单必须全部进入终态（Resolved / Closed / Cancelled）
        # case_type 允许带未完成工单关闭时（allow_close_with_open_order）跳过
        if not cfg.allow_close_with_open_order:
            open_orders = tenant_scoped_query(self._ds, 
                'SELECT work_order_no, status FROM work_orders '
                'WHERE tenant_id = ? AND source_case_id = ? '
                "AND status NOT IN ('Resolved', 'Closed', 'Cancelled') "
                'ORDER BY id LIMIT 5',
                [self._tenant_id, case_id])
            if open_orders:
                pending = '、'.join(
                    '{0}({1})'.format(row.get('work_order_no') or row.get('id'),
                                      row.get('status'))
                    for row in open_orders)
                trace_rule(self._ds, trace_id=trace_id, rule_key=rule_key,
                           object_type='case', object_id=case_id,
                           decision='block',
                           violation_code=CASE_CLOSE_OPEN_WORK_ORDER,
                           inputs={'open_orders': len(open_orders)},
                           message='存在未完成工单', actor=actor)
                raise CaseError(
                    CASE_CLOSE_OPEN_WORK_ORDER,
                    '存在未完成工单，禁止关闭：{0}'.format(pending))

        try:
            assert_transition(case.get('status'), 'closed')
        except CaseLifecycleError as exc:
            raise _as_error(exc)

        trace_rule(self._ds, trace_id=trace_id, rule_key=rule_key,
                   object_type='case', object_id=case_id,
                   decision='allow', message='关闭门禁全部通过', actor=actor)

        started = self._transaction(commit)
        try:
            if cfg.close_evidence_required:
                existing = tenant_scoped_query(self._ds, 
                    'SELECT 1 FROM case_links WHERE tenant_id = ? AND case_id = ? '
                    "AND relation = 'other' AND object_type = 'evidence' "
                    'AND object_id = ? LIMIT 1',
                    [self._tenant_id, case_id, evidence_ref])
                if not existing:
                    self._insert_link(case_id, {
                        'relation': 'other',
                        'object_type': 'evidence',
                        'object_id': evidence_ref,
                    }, actor)

            closed_at = now_str()
            closed = self._update_case(
                case,
                status='closed',
                closed_at=closed_at,
                closed_by=actor,
                updated_by=actor,
            )
            self._emit(CASE_CLOSED, case_id, {
                'case_id': case_id,
                'case_no': case.get('case_no'),
                'close_code': case.get('close_code'),
                'closed_at': closed_at,
            })
            on_case_closed(self._ds, case_id, actor)
            if started and commit:
                self._ds.commit()
        except Exception:
            if started:
                self._ds.rollback()
            raise
        return closed

    # ──────────────────────────────────────────────────────────────
    # 12. 重开
    # ──────────────────────────────────────────────────────────────

    def reopen_case(self, case_id: Any, reason: str, actor: str = '',
                    commit: bool = True) -> Dict[str, Any]:
        case = self._require_case(case_id)
        if case.get('status') != 'closed':
            raise CaseError(
                CASE_TRANSITION_INVALID,
                '仅 closed 案件可重开（当前 {0!r}）'.format(case.get('status')))
        if not str(reason or '').strip():
            raise CaseError(CASE_TRANSITION_INVALID, '重开必须填写原因')

        started = self._transaction(commit)
        try:
            updated = self._update_case(
                case,
                status='open',
                reopen_count=int(case.get('reopen_count') or 0) + 1,
                resolved_at=None,
                resolved_by=None,
                closed_at=None,
                closed_by=None,
                close_code=None,
                updated_by=actor,
            )
            if updated.get('severity') == 'critical':
                on_case_opened(self._ds, updated, actor)
            self._emit(CASE_REOPENED, case_id, {
                'case_id': case_id,
                'case_no': case.get('case_no'),
                'reason': reason,
                'reopen_count': updated.get('reopen_count'),
            })
            if started and commit:
                self._ds.commit()
        except Exception:
            if started:
                self._ds.rollback()
            raise
        return updated

    # ──────────────────────────────────────────────────────────────
    # 12b. 服务台支持（B6 2026-12-14）
    #
    # 服务台（HR/IT/财务/行政）需要三类平台没有单独动作的迁移：
    #   · open → in_progress（首条回复/认领后进入处理中）
    #   · 阶段回退仅用于 waiting_employee → in_progress 与重开
    #   · resolved → in_progress（未关闭时重开）
    # 这些仍是「status/stage 的单一写入口在 CaseService」，服务台只调用。
    # ──────────────────────────────────────────────────────────────

    def begin_processing(self, case_id: Any, actor: str = '',
                         commit: bool = True) -> Dict[str, Any]:
        """open → in_progress（幂等：已在 in_progress 直接返回）。"""
        case = self._require_case(case_id)
        if case.get('status') == 'in_progress':
            return case
        try:
            assert_transition(case.get('status'), 'in_progress')
        except CaseLifecycleError as exc:
            raise _as_error(exc)
        started = self._transaction(commit)
        try:
            updated = self._update_case(
                case, status='in_progress', updated_by=actor)
            if started and commit:
                self._ds.commit()
        except Exception:
            if started:
                self._ds.rollback()
            raise
        return updated

    def set_stage(self, case_id: Any, stage: str, actor: str = '',
                  allow_regress: bool = False,
                  commit: bool = True) -> Dict[str, Any]:
        """按 case_type.stages 设置阶段。

        allow_regress=True 仅用于服务台声明过的回退边（waiting_employee →
        in_progress、重开 → in_progress），回退目标仍必须在类型配置内。
        """
        case = self._require_case(case_id)
        if is_case_terminal(case.get('status')) or case.get('status') == 'closed':
            raise CaseError(
                CASE_TRANSITION_INVALID,
                '案件状态 {0!r} 不允许推进阶段'.format(case.get('status')))
        cfg = self._load_type_for_case(case)
        from_stage = str(case.get('stage') or '')
        if allow_regress:
            assert_stage(cfg, stage)
            target = str(stage)
        else:
            try:
                target = next_stage(cfg, from_stage, stage)
            except CaseLifecycleError as exc:
                raise _as_error(exc)
        if target == from_stage:
            return case
        started = self._transaction(commit)
        try:
            updated = self._update_case(case, stage=target, updated_by=actor)
            self._emit(CASE_STAGE_CHANGED, case_id, {
                'case_id': case_id,
                'case_no': case.get('case_no'),
                'from_stage': from_stage,
                'to_stage': target,
            })
            if started and commit:
                self._ds.commit()
        except Exception:
            if started:
                self._ds.rollback()
            raise
        return updated

    def resume_case(self, case_id: Any, reason: str, actor: str = '',
                    commit: bool = True) -> Dict[str, Any]:
        """resolved → in_progress（未关闭时重开；closed 请用 reopen_case）。"""
        case = self._require_case(case_id)
        if case.get('status') != 'resolved':
            raise CaseError(
                CASE_TRANSITION_INVALID,
                '仅 resolved 案件可重开（当前 {0!r}）'.format(case.get('status')))
        if not str(reason or '').strip():
            raise CaseError(CASE_TRANSITION_INVALID, '重开必须填写原因')
        try:
            assert_transition(case.get('status'), 'in_progress')
        except CaseLifecycleError as exc:
            raise _as_error(exc)
        started = self._transaction(commit)
        try:
            updated = self._update_case(
                case,
                status='in_progress',
                reopen_count=int(case.get('reopen_count') or 0) + 1,
                resolved_at=None,
                resolved_by=None,
                closed_at=None,
                closed_by=None,
                close_code=None,
                updated_by=actor,
            )
            self._emit(CASE_REOPENED, case_id, {
                'case_id': case_id,
                'case_no': case.get('case_no'),
                'reason': reason,
                'reopen_count': updated.get('reopen_count'),
            })
            if started and commit:
                self._ds.commit()
        except Exception:
            if started:
                self._ds.rollback()
            raise
        return updated

    # ──────────────────────────────────────────────────────────────
    # 13. 取消案件
    # ──────────────────────────────────────────────────────────────

    def cancel_case(self, case_id: Any, reason: str = '', actor: str = '',
                    commit: bool = True) -> Dict[str, Any]:
        case = self._require_case(case_id)
        if case.get('status') in ('closed', 'cancelled'):
            raise CaseError(
                CASE_TRANSITION_INVALID,
                '案件状态 {0!r} 不允许取消'.format(case.get('status')))
        try:
            assert_transition(case.get('status'), 'cancelled')
        except CaseLifecycleError as exc:
            raise _as_error(exc)

        started = self._transaction(commit)
        try:
            fields = {'status': 'cancelled', 'updated_by': actor}
            if str(reason or '').strip():
                fields['resolution_note'] = reason
            updated = self._update_case(case, **fields)
            self._emit(CASE_CANCELLED, case_id, {
                'case_id': case_id,
                'case_no': case.get('case_no'),
                'reason': reason,
            })
            on_case_closed(self._ds, case_id, actor)
            if started and commit:
                self._ds.commit()
        except Exception:
            if started:
                self._ds.rollback()
            raise
        return updated

    # ──────────────────────────────────────────────────────────────
    # 14. 只读
    # ──────────────────────────────────────────────────────────────

    def get_case(self, case_id: Any) -> Optional[Dict[str, Any]]:
        return self._load_case(case_id)

    def get_action(self, action_id: Any) -> Optional[Dict[str, Any]]:
        return self._load_action(action_id)


# ══════════════════════════════════════════════════════════════════════════
# BO Action handlers（12 个；统一信封 {'success', 'data', 'message'}）
# ══════════════════════════════════════════════════════════════════════════

def _envelope_ok(data: Any, message: str = '操作成功') -> Dict[str, Any]:
    return {
        'success': True,
        'data': data if isinstance(data, dict) else {},
        'message': message,
    }


def _envelope_fail(code: str, message: str) -> Dict[str, Any]:
    return {
        'success': False,
        'data': None,
        'message': message,
        'code': code,
        'status_code': 400,
    }


def _build_service() -> CaseService:
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path

    return CaseService(get_data_source('sqlite', database=get_meta_db_path()))


def _actor(context: Optional[Mapping[str, Any]]) -> str:
    context = context or {}
    return str(context.get('actor') or context.get('user_id') or '')


def _call(label: str, runner: Any) -> Dict[str, Any]:
    try:
        return _envelope_ok(runner(), '{0}成功'.format(label))
    except CaseError as exc:
        return _envelope_fail(exc.code, str(exc))
    except CaseLifecycleError as exc:
        return _envelope_fail(exc.code, str(exc))
    except CaseConfigError as exc:
        return _envelope_fail(exc.code, str(exc))
    except Exception as exc:  # noqa: BLE001 - 统一错误信封，不向外抛
        logger.exception('[CaseService] %s 失败', label)
        return _envelope_fail(
            CASE_INTERNAL_ERROR, '{0}失败: {1}'.format(label, exc))


def case_open_handler(params: Mapping[str, Any],
                      context: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    payload = dict(params or {})
    actor = _actor(context)
    return _call('开案', lambda: _build_service().open_case(payload, actor=actor))


def case_change_stage_handler(
        params: Mapping[str, Any],
        context: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    p = dict(params or {})
    actor = _actor(context)
    case_id = p.get('case_id') or p.get('id')
    stage = p.get('stage')
    return _call(
        '推进阶段',
        lambda: _build_service().change_stage(case_id, stage, actor=actor))


def case_propose_action_handler(
        params: Mapping[str, Any],
        context: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    p = dict(params or {})
    actor = _actor(context)
    case_id = p.get('case_id') or p.get('id')
    payload = p.get('payload') if isinstance(p.get('payload'), dict) else p
    return _call(
        '提出动作',
        lambda: _build_service().propose_action(case_id, payload, actor=actor))


def case_add_line_handler(params: Mapping[str, Any],
                          context: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    p = dict(params or {})
    actor = _actor(context)
    case_id = p.get('case_id') or p.get('id')
    payload = p.get('payload') if isinstance(p.get('payload'), dict) else p
    return _call('新增案例行',
                 lambda: _build_service().add_line(case_id, payload, actor=actor))


def case_add_link_handler(params: Mapping[str, Any],
                          context: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    p = dict(params or {})
    actor = _actor(context)
    case_id = p.get('case_id') or p.get('id')
    payload = p.get('payload') if isinstance(p.get('payload'), dict) else p
    return _call('新增关联',
                 lambda: _build_service().add_link(case_id, payload, actor=actor))


def case_remove_link_handler(params: Mapping[str, Any],
                             context: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    p = dict(params or {})
    actor = _actor(context)
    case_id = p.get('case_id') or p.get('id')
    link_id = p.get('link_id') or p.get('id')
    return _call('移除关联',
                 lambda: _build_service().remove_link(case_id, link_id, actor=actor))


def case_approve_action_handler(
        params: Mapping[str, Any],
        context: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    p = dict(params or {})
    actor = _actor(context)
    action_id = p.get('case_action_id') or p.get('action_id')
    return _call(
        '审批通过',
        lambda: _build_service().approve_action(
            action_id, actor=actor, comment=p.get('comment') or '',
            task_id=p.get('task_id')))


def case_reject_action_handler(
        params: Mapping[str, Any],
        context: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    p = dict(params or {})
    actor = _actor(context)
    action_id = p.get('case_action_id') or p.get('action_id')
    return _call(
        '审批驳回',
        lambda: _build_service().reject_action(
            action_id, actor=actor, comment=p.get('comment') or '',
            task_id=p.get('task_id')))


def case_execute_action_handler(
        params: Mapping[str, Any],
        context: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    p = dict(params or {})
    actor = _actor(context)
    action_id = p.get('action_id') or p.get('case_action_id') or p.get('id')
    return _call(
        '执行动作',
        lambda: _build_service().execute_action(action_id, actor=actor))


def case_cancel_action_handler(
        params: Mapping[str, Any],
        context: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    p = dict(params or {})
    actor = _actor(context)
    action_id = p.get('action_id') or p.get('case_action_id') or p.get('id')
    return _call(
        '取消动作',
        lambda: _build_service().cancel_action(
            action_id, p.get('reason') or '', actor=actor))


def case_resolve_handler(
        params: Mapping[str, Any],
        context: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    p = dict(params or {})
    actor = _actor(context)
    case_id = p.get('case_id') or p.get('id')
    return _call(
        '标记解决',
        lambda: _build_service().resolve_case(
            case_id, p.get('close_code'), p.get('note') or '', actor=actor))


def case_verify_effectiveness_handler(
        params: Mapping[str, Any],
        context: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    p = dict(params or {})
    actor = _actor(context)
    case_id = p.get('case_id') or p.get('id')
    effective = p.get('effective', True)
    if isinstance(effective, str):
        effective = effective.strip().lower() not in ('', '0', 'false', 'no')
    return _call(
        '效果验证',
        lambda: _build_service().verify_effectiveness(
            case_id, p.get('evidence_ref') or '', bool(effective), actor=actor))


def case_close_handler(
        params: Mapping[str, Any],
        context: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    p = dict(params or {})
    actor = _actor(context)
    case_id = p.get('case_id') or p.get('id')

    def _close_and_sync() -> Dict[str, Any]:
        service = _build_service()
        closed = service.close_case(
            case_id, p.get('evidence_ref') or '', actor=actor)
        # 单向回写来源（K9）：失败只记日志，不回滚已关闭的案件
        from meta.services.case_intake import sync_source_on_close
        sync_source_on_close(service._ds, case_id, actor=actor)
        return closed

    return _call('关闭案件', _close_and_sync)


def case_reopen_handler(
        params: Mapping[str, Any],
        context: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    p = dict(params or {})
    actor = _actor(context)
    case_id = p.get('case_id') or p.get('id')
    return _call(
        '重开案件',
        lambda: _build_service().reopen_case(
            case_id, p.get('reason') or '', actor=actor))


def case_cancel_handler(
        params: Mapping[str, Any],
        context: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    p = dict(params or {})
    actor = _actor(context)
    case_id = p.get('case_id') or p.get('id')
    return _call(
        '取消案件',
        lambda: _build_service().cancel_case(
            case_id, p.get('reason') or '', actor=actor))
