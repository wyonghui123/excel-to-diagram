# -*- coding: utf-8 -*-
"""合同守卫基类 —— 销售 / 采购合同释放守卫的共用骨架。

依据: docs/specs/plan-domain-capability-consolidation-2026-11-29.md §18.8 (CAP-34)

只上移两个合同守卫「确定同构」的 6 个方法；语义有差异的部分保留子类，
通过模板方法强制覆盖：
  · `_preview_line_net(line)`  金额内核预演（销售走订单头 / 采购走行内计算）
  · `_approval_dims(org_id)`   审批阈值参数字典（采购按组织维度，销售全局）

约定：
  1. 基类只读，不写库、不管事务边界（BO 写流程仍持有）
  2. 错误类保持子类（`SalesContractGuardError` / `PurchaseContractGuardError`），
     基类不定义任何业务错误
  3. 平台视图 / 边表缺失时 fail-open（返回 None / 0），与迁移前逐字一致
"""

import logging
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)


def _is_blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _to_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


class ContractGuardBase:
    """合同释放守卫共用能力（只读；子类提供业务常量与错误语义）。"""

    #: 释放池标识（sales_contract / purchase_contract）
    POOL = ''
    #: 合同行 BO
    CONTRACT_LINE_BO = ''
    #: 订单行 BO
    ORDER_LINE_BO = ''
    #: 释放边 rule_id
    EDGE_RULE_ID = ''
    #: 日志前缀（如 '[sales_contract_guard]'）
    LOG_TAG = ''
    #: 激活免审金额阈值控制参数名
    APPROVAL_THRESHOLD_PARAM = ''

    # ---------------- 释放量 / 金额（平台视图） ----------------

    def _consumed_qty(self, contract_line_id: Any) -> Optional[float]:
        """Σ 已释放量（平台唯一事实源：v_doc_flow_consumed_qty）。"""
        try:
            rows = self.ds.query(
                'SELECT consumed_qty FROM v_doc_flow_consumed_qty '
                'WHERE source_bo = ? AND source_id = ? AND pool = ?',
                [self.CONTRACT_LINE_BO, str(contract_line_id), self.POOL])
        except Exception as exc:  # noqa: BLE001 - 视图缺失 → fail-open
            logger.warning('%s 读取已释放量 %s 失败: %s',
                           self.LOG_TAG, contract_line_id, exc)
            return None
        return sum(_to_float(row.get('consumed_qty')) for row in rows)

    def _consumed_amount(self, contract_line_id: Any) -> Optional[float]:
        """Σ 已释放金额（v_doc_flow_consumed_amount）；视图缺失 → None。"""
        try:
            rows = self.ds.query(
                'SELECT consumed_amount FROM v_doc_flow_consumed_amount '
                'WHERE source_bo = ? AND source_id = ? AND pool = ?',
                [self.CONTRACT_LINE_BO, str(contract_line_id), self.POOL])
        except Exception as exc:  # noqa: BLE001 - 视图缺失 → fail-open
            logger.warning('%s 读取已释放金额 %s 失败: %s',
                           self.LOG_TAG, contract_line_id, exc)
            return None
        return sum(_to_float(row.get('consumed_amount')) for row in rows)

    # ---------------- 当前订单行已写入的净边（排除自身） ----------------

    def _edge_qty(self, contract_line_id: Any, line_id: Any) -> float:
        """当前订单行已写入的净边量（用于超量校验排除自身）。"""
        if _is_blank(line_id):
            return 0.0
        try:
            rows = self.ds.query(
                "SELECT COALESCE(SUM(CASE WHEN quantity_sign = 'red' "
                'THEN -quantity ELSE quantity END), 0) AS qty '
                'FROM doc_flow_edges WHERE rule_id = ? AND source_bo = ? '
                "AND source_id = ? AND target_bo = ? AND target_id = ? "
                "AND status = 'active'",
                [self.EDGE_RULE_ID, self.CONTRACT_LINE_BO,
                 str(contract_line_id), self.ORDER_LINE_BO, str(line_id)])
        except Exception as exc:  # noqa: BLE001 - 边表缺失 → 视为 0
            logger.warning('%s 读取行边 %s 失败: %s',
                           self.LOG_TAG, line_id, exc)
            return 0.0
        return _to_float(rows[0].get('qty')) if rows else 0.0

    def _edge_amount(self, contract_line_id: Any, line_id: Any) -> float:
        """当前订单行已写入的净边金额（用于金额超限校验排除自身）。"""
        if _is_blank(line_id):
            return 0.0
        try:
            rows = self.ds.query(
                "SELECT COALESCE(SUM(CASE WHEN quantity_sign = 'red' "
                'THEN -amount ELSE amount END), 0) AS amount '
                'FROM doc_flow_edges WHERE rule_id = ? AND source_bo = ? '
                "AND source_id = ? AND target_bo = ? AND target_id = ? "
                "AND status = 'active'",
                [self.EDGE_RULE_ID, self.CONTRACT_LINE_BO,
                 str(contract_line_id), self.ORDER_LINE_BO, str(line_id)])
        except Exception as exc:  # noqa: BLE001 - 边表缺失 → 视为 0
            logger.warning('%s 读取行边金额 %s 失败: %s',
                           self.LOG_TAG, line_id, exc)
            return 0.0
        return _to_float(rows[0].get('amount')) if rows else 0.0

    # ---------------- 金额预演 / 审批阈值（模板方法） ----------------

    def _preview_net_amount(self, data: Dict[str, Any],
                            old_data: Optional[Dict[str, Any]] = None) -> float:
        """按金额内核预演订单行净额（具体内核由子类 `_preview_line_net` 提供）。

        取不到行 / 抬头或税率缺失 → 0（视为未定价，不占额；价值链路另有
        定价完整性校验拦截）。
        """
        line = dict(old_data or {})
        line.update(data or {})
        if _is_blank(line.get('unit_price')):
            return 0.0
        try:
            values = self._preview_line_net(line)
        except Exception as exc:  # noqa: BLE001 - 税率缺失等 → 跳过金额校验
            logger.warning('%s 预演行金额失败: %s', self.LOG_TAG, exc)
            return 0.0
        return _to_float(values.get('net_amount'))

    def _preview_line_net(self, line: Dict[str, Any]) -> Dict[str, Any]:
        """子类实现：返回含 `net_amount` 的金额字典。"""
        raise NotImplementedError(
            '%s 未实现 _preview_line_net' % type(self).__name__)

    def _approval_threshold(self, org_id: Any = None) -> float:
        """激活免审金额阈值（参数缺失 → 0 = 全量必审）。"""
        dims = self._approval_dims(org_id)
        try:
            # 延迟导入：core 不反向依赖 services 顶层
            from meta.services.control_parameter_service import (
                ControlParameterResolver,
            )
            value = ControlParameterResolver(self.ds).resolve(
                self.APPROVAL_THRESHOLD_PARAM, dims)
        except Exception as exc:  # noqa: BLE001 - 参数表缺失 → 默认值
            logger.warning('%s 读取 %s 失败: %s', self.LOG_TAG,
                           self.APPROVAL_THRESHOLD_PARAM, exc)
            value = None
        return _to_float(value, 0.0)

    def _approval_dims(self, org_id: Any) -> Dict[str, Any]:
        """子类可覆盖：审批阈值按组织维度取值（默认全局）。"""
        return {}