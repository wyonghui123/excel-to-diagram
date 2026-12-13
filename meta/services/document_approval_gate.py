# -*- coding: utf-8 -*-
"""提交审批闸门 —— 报价 / 订单共用的「提交 → 待审批」判定与任务创建。

事实源约定：
  · 是否需审批：行折扣/改价闸门（line_discount）优先，其次
    DocumentApprovalResolver（审批策略）；
  · 审批任务：ApprovalTaskService（tasks 表），单据上的 approval_status 只是缓存；
  · 阈值：control_parameter_defs，不在代码里写死。不同单据类型各自一条参数
    （sq_line_discount_threshold / so_line_discount_threshold），
    每条参数只定义一次，维度覆盖走 control_parameter_values，避免同一事实多处配置。

调用方只负责把返回结果写回 params，并自行决定异常如何转成守卫错误。
"""

import logging
from typing import Any, Dict, Optional

from meta.core.approval_status import (
    APPROVAL_APPROVED,
    APPROVAL_NOT_REQUIRED,
    APPROVAL_PENDING,
    STATUS_SUBMITTED,
)
from meta.core.rule_keys import DIMENSION_FIELDS
from meta.services.approval_task_service import ApprovalTaskService
from meta.services.control_parameter_service import ControlParameterResolver
from meta.services.document_approval_service import DocumentApprovalResolver

logger = logging.getLogger(__name__)

DEFAULT_DISCOUNT_THRESHOLD = 0.0


class DocumentApprovalGateError(Exception):
    """审批策略解析失败（策略表异常不得静默放行）。"""


class DocumentApprovalGate:
    """单据提交审批闸门（报价 / 订单同构）。"""

    def __init__(self, data_source, object_type: str, *,
                 line_table: str,
                 line_parent_field: str,
                 threshold_code: str,
                 policy_code: str,
                 policy_name: str,
                 override_sql: str = "price_source = 'manual'",
                 line_status_sql: str = "status = 'open'",
                 default_threshold: float = DEFAULT_DISCOUNT_THRESHOLD):
        self.data_source = data_source
        self.object_type = object_type
        self.line_table = line_table
        self.line_parent_field = line_parent_field
        self.threshold_code = threshold_code
        self.policy_code = policy_code
        self.policy_name = policy_name
        self.override_sql = override_sql
        self.line_status_sql = line_status_sql
        self.default_threshold = default_threshold

    # ------------------------------------------------------------------
    # 判定
    # ------------------------------------------------------------------
    def should_resolve(self, data: Dict[str, Any],
                       old_data: Optional[Dict[str, Any]]) -> bool:
        """是否处于「非 submitted → submitted」的提交跃迁。"""
        if str(data.get('status') or '') != STATUS_SUBMITTED:
            return False
        if str((old_data or {}).get('status') or '') == STATUS_SUBMITTED:
            return False
        return str(data.get('approval_status') or '') != APPROVAL_APPROVED

    def resolve_submit(self, record_id: Any, data: Dict[str, Any],
                       old_data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """返回 {'approval_status': ..., 'policy_snapshot': snapshot?}。

        非提交跃迁返回空字典；策略解析异常抛 DocumentApprovalGateError。
        """
        if not self.should_resolve(data, old_data):
            return {}
        if record_id in (None, ''):
            return {'approval_status': APPROVAL_NOT_REQUIRED}

        gate = self.line_gate(record_id, data, old_data)
        if gate:
            logger.info(
                '[%s] id=%s 行折扣/改价触发审批 (max=%.4f%%, override=%s)',
                self.object_type, record_id, gate['max_discount_percent'],
                gate['override_count'])
            return {'approval_status': APPROVAL_PENDING, 'policy_snapshot': gate}

        try:
            decision = DocumentApprovalResolver(self.data_source).resolve(
                self.object_type, record_id)
        except Exception as error:  # noqa: BLE001 - 策略表异常不得静默放行
            raise DocumentApprovalGateError('审批策略解析失败: {0}'.format(error))
        if not (decision or {}).get('required'):
            return {'approval_status': APPROVAL_NOT_REQUIRED}

        logger.info('[%s] id=%s 命中审批策略 %s', self.object_type, record_id,
                    (decision or {}).get('policy_code'))
        return {'approval_status': APPROVAL_PENDING,
                'policy_snapshot': (decision or {}).get('snapshot')}

    # ------------------------------------------------------------------
    # 行折扣 / 改价
    # ------------------------------------------------------------------
    def line_gate(self, record_id: Any, data: Dict[str, Any],
                  old_data: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
        """超阈值或存在改价行 → 返回合成 policy_snapshot；未触发返回 None。"""
        sql = (
            'SELECT MAX(discount_percent) AS max_discount, '
            'COALESCE(SUM(CASE WHEN {override} THEN 1 ELSE 0 END), 0) '
            'AS override_count '
            'FROM {table} WHERE {parent} = ? AND {status}'
        ).format(override=self.override_sql, table=self.line_table,
                 parent=self.line_parent_field, status=self.line_status_sql)
        try:
            rows = self.data_source.query(sql, [record_id]) or []
        except Exception as error:  # noqa: BLE001 - 闸门查询失败不阻断提交
            logger.warning('[%s] 行折扣闸门查询失败，跳过: %s',
                           self.object_type, error)
            return None

        row = rows[0] if rows else {}
        max_discount = float(row.get('max_discount') or 0)
        override_count = int(row.get('override_count') or 0)
        try:
            merged = dict(old_data or {})
            merged.update(data or {})
            threshold = self.discount_threshold(merged)
        except Exception as error:  # noqa: BLE001 - 解析失败按最严阈值
            logger.warning('[%s] 折扣阈值解析失败，按 %.2f 处理: %s',
                           self.object_type, self.default_threshold, error)
            threshold = self.default_threshold

        if override_count <= 0 and max_discount <= threshold:
            return None
        return {
            'policy_code': self.policy_code,
            'policy_name': self.policy_name,
            'trigger': 'line_discount',
            self.line_parent_field: record_id,
            'max_discount_percent': max_discount,
            'threshold_percent': threshold,
            'override_count': override_count,
            'steps': [],
        }

    def discount_threshold(self, data: Dict[str, Any]) -> float:
        """解析行折扣审批阈值（百分比；未配置时取默认 0）。"""
        dims = {
            key: data.get(key) for key in DIMENSION_FIELDS
            if data.get(key) not in (None, '')
        }
        value = ControlParameterResolver(self.data_source).resolve(
            self.threshold_code, dims)
        if value in (None, ''):
            return self.default_threshold
        return float(value)

    # ------------------------------------------------------------------
    # 任务
    # ------------------------------------------------------------------
    def create_task(self, record_id: Any, policy_snapshot: Optional[Dict[str, Any]],
                    actor: str = '') -> None:
        create_approval_task(self.data_source, self.object_type, record_id,
                             policy_snapshot, actor)


def create_approval_task(data_source, object_type: str, record_id: Any,
                         policy_snapshot: Optional[Dict[str, Any]],
                         actor: str = '') -> Optional[str]:
    """创建审批任务；失败只告警，不阻断已完成的单据提交。返回任务 id。"""
    try:
        return ApprovalTaskService(data_source).create_task(
            object_type, record_id,
            policy_snapshot=policy_snapshot, actor=actor)
    except Exception as error:  # noqa: BLE001 - 建任务失败不阻断提交
        logger.warning('[%s] 审批任务创建失败(id=%s): %s',
                       object_type, record_id, error)
        return None


#: 提交解析后延迟建任务的登记键（写前登记 → 落库成功后补建）
DEFERRED_APPROVAL_KEY = 'deferred_approval_task'


def resolve_submit_policy(data_source, object_type: str, record_id: Any,
                          trigger_action: str = 'submit') -> Dict[str, Any]:
    """解析单据审批策略，归一为 {'required', 'policy_code', 'policy_snapshot'}。

    与 `DocumentApprovalGate` 的行折扣闸门无关，供无行折扣单据
    （合同 / 调拨单 / 案件动作等）共用；策略表异常不静默放行。
    """
    try:
        decision = DocumentApprovalResolver(data_source).resolve(
            object_type, record_id, trigger_action) or {}
    except Exception as error:  # noqa: BLE001 - 策略表异常不得静默放行
        raise DocumentApprovalGateError('审批策略解析失败: {0}'.format(error))
    return {
        'required': bool(decision.get('required')),
        'policy_code': decision.get('policy_code'),
        'policy_snapshot': decision.get('snapshot'),
    }


def defer_approval_task(context, record_id: Any,
                        policy_snapshot: Optional[Dict[str, Any]]) -> None:
    """写前登记待建审批任务，落库成功后由 `flush_approval_task` 补建。

    两段式：持久化失败时不会留下孤儿任务（采购订单 / 合同拦截器口径）。
    """
    extra = getattr(context, 'extra', None)
    if extra is None:
        return
    extra[DEFERRED_APPROVAL_KEY] = {
        'record_id': record_id,
        'policy_snapshot': policy_snapshot,
    }


def flush_approval_task(context, object_type: str,
                        flag_key: str = DEFERRED_APPROVAL_KEY) -> Optional[str]:
    """写后补建登记过的审批任务；未登记 / 写失败则不建。返回任务 id。

    `flag_key` 由调用方注入（各域登记键不同），其余判定逐字保留。
    """
    extra = getattr(context, 'extra', None) or {}
    info = extra.pop(flag_key, None)
    if not info:
        return None
    result = getattr(context, 'result', None)
    if result is not None and not getattr(result, 'success', True):
        return None
    actor = str(getattr(context, 'user_id', '') or
                getattr(context, 'user_name', '') or '')
    return create_approval_task(context.data_source, object_type,
                                info['record_id'], info.get('policy_snapshot'),
                                actor)