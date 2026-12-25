# -*- coding: utf-8 -*-
"""审批对象注册元数据加载（Rule Convergence M2 / FR-005 / SSOT v0.3）

唯一真源 = 各 BO YAML 顶层 ``approval`` 声明：

    approval:
      table: purchase_orders
      amount_fields: [gross_amount, net_amount, total_amount, amount]
      title_prefix: 采购订单审批          # 可选，默认 "{name}审批"
      title_field: order_no              # 可选，默认空 ⇒ 标题用记录 id
      id_key: purchase_order_id          # 可选，默认 "{bo}_id"
      app_id: procurement                # 可选，默认空串
      decision_actions:                  # 可选，默认派生 {bo}.approve / {bo}.reject
        approve: purchase_order.approve
        reject: purchase_order.reject
      submit:                            # 可选，提交处理器声明（工厂派生）
        action: submit                   # 可选，缺省由 action_runtime 是否声明 submit 判定
      withdraw:                          # 可选，撤回策略声明（枚举名，不按对象 id 分支）
        strategy: status_revert          # 缺省 status_revert；transfer_order 等特殊策略显式声明
        target: draft
      exemption:                         # 可选，审批候选决策豁免（元数据化，替代代码字典）
        decision: custom_domain_approval
        reason: "域内状态机承接审批判定"

审批策略（门限 / 审批人）仍由 DB ``approval_policy`` 维护，本模块不读 DB。
[DTBO-07 M3 2026-12-25] 提交/撤回处理器由 ``approval_handlers_factory`` 按声明派生；
候选决策豁免登记在治理配置 approval.decision_exemptions（只读访问器在本模块）。
registry 已加载时读 MetaObject；未加载时直读同名 schema 文件。
"""

from __future__ import annotations

import logging
import os
from typing import Any, Dict, Optional, Tuple

from meta.core import yaml_compat as yaml

logger = logging.getLogger(__name__)

_SCHEMA_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'schemas')

#: 旧 ``_AMOUNT_FIELDS`` 的唯一默认副本；对象未声明 amount_fields 时使用
DEFAULT_AMOUNT_FIELDS: Tuple[str, ...] = (
    'gross_amount', 'net_amount', 'total_amount', 'amount')

#: 决策动作键（与 decision_effect.DECISIONS 同口径，必须成对）
_DECISION_KEYS: Tuple[str, ...] = ('approve', 'reject')

#: [DTBO-07 M3 2026-12-25] 审批候选决策登记已元数据化：
#: 原 ``APPROVAL_DECISION_REGISTRY`` 17 条迁入治理声明
#: ``meta/config/domain_tx_bo_governance.yaml approval.decision_exemptions``
#: （每条带 owner/reason/expires_on/approved_by/decision_ref）；
#: 对象也可按需在 YAML ``approval.exemption: {decision, reason}`` 声明。
#: 本模块仅保留只读访问器（decision_exemptions / decision_exemption），不内置对象清单。
_CONFIG_REL = os.path.join('meta', 'config', 'domain_tx_bo_governance.yaml')

_cache: Dict[str, Dict[str, Any]] = {}
_doc_cache: Dict[str, Dict[str, Any]] = {}
_id_file_map: Optional[Dict[str, str]] = None
_decision_cache: Optional[Dict[str, Dict[str, Any]]] = None


def _schema_path(object_type: str) -> str:
    return os.path.join(_SCHEMA_DIR, '%s.yaml' % object_type)


def _resolve_schema_path(object_type: str) -> str:
    """对象 id → schema 文件路径（兼容文件名与对象 id 不一致，如 retail_return）。"""
    direct = _schema_path(object_type)
    if os.path.exists(direct):
        return direct
    global _id_file_map
    if _id_file_map is None:
        mapping: Dict[str, str] = {}
        if os.path.isdir(_SCHEMA_DIR):
            for filename in sorted(os.listdir(_SCHEMA_DIR)):
                if not filename.endswith('.yaml') or filename.startswith('_'):
                    continue
                path = os.path.join(_SCHEMA_DIR, filename)
                try:
                    with open(path, 'r', encoding='utf-8') as handle:
                        data = yaml.safe_load(handle) or {}
                except Exception:  # noqa: BLE001
                    continue
                if isinstance(data, dict):
                    oid = str(data.get('id') or filename[:-5])
                    mapping[oid] = path
        _id_file_map = mapping
    return _id_file_map.get(object_type, direct)


def raw_schema_doc(object_type: str) -> Dict[str, Any]:
    """读取对象原始 schema（字段/transitions/action_runtime/approval），带缓存。"""
    if object_type in _doc_cache:
        return _doc_cache[object_type]
    path = _resolve_schema_path(object_type)
    if not os.path.exists(path):
        _doc_cache[object_type] = {}
        return {}
    try:
        with open(path, 'r', encoding='utf-8') as handle:
            data = yaml.safe_load(handle) or {}
    except Exception as exc:  # noqa: BLE001 - 读取失败按未声明处理
        logger.warning('[approval_meta] 读取 %s 失败: %s', path, exc)
        data = {}
    result = data if isinstance(data, dict) else {}
    _doc_cache[object_type] = result
    return result


def approval_declaration(object_type: str) -> Dict[str, Any]:
    """对象 ``approval`` 声明（只读副本）；兼容注册表与直读 schema。"""
    return dict(_raw_declaration(object_type) or {})


def decision_exemptions() -> Dict[str, Dict[str, Any]]:
    """审批候选决策豁免只读视图（治理配置 + 对象 YAML approval.exemption 合并）。"""
    global _decision_cache
    if _decision_cache is not None:
        return {key: dict(value) for key, value in _decision_cache.items()}
    data = runtime_config_load()
    entries: Dict[str, Dict[str, Any]] = {}
    block = (data.get('approval') if isinstance(data, dict) else None) or {}
    for entry in (block.get('decision_exemptions') if isinstance(block, dict) else None) or []:
        if not isinstance(entry, dict):
            continue
        key = str(entry.get('object') or entry.get('key') or '').strip()
        if not key:
            continue
        normalized = dict(entry)
        normalized['object'] = key
        entries[key] = normalized
    # [DTBO-M7 2026-12-25] YAML approval.exemption 为对象级单一事实（配置台账可清零）
    if os.path.isdir(_SCHEMA_DIR):
        for filename in sorted(os.listdir(_SCHEMA_DIR)):
            if not filename.endswith('.yaml') or filename.startswith('_'):
                continue
            path = os.path.join(_SCHEMA_DIR, filename)
            try:
                with open(path, 'r', encoding='utf-8') as handle:
                    raw = yaml.safe_load(handle) or {}
            except Exception:  # noqa: BLE001
                continue
            if not isinstance(raw, dict):
                continue
            approval = raw.get('approval')
            exemption = approval.get('exemption') if isinstance(approval, dict) else None
            if not isinstance(exemption, dict) or not exemption.get('decision'):
                continue
            key = str(raw.get('id') or filename[:-5]).strip()
            if not key:
                continue
            normalized = dict(exemption)
            normalized['object'] = key
            normalized.setdefault('source', 'yaml')
            entries.setdefault(key, normalized)
    _decision_cache = entries
    return {key: dict(value) for key, value in entries.items()}


def runtime_config_load() -> Dict[str, Any]:
    """读取治理配置（失败按空返回；合法性由门禁 DTBO-CONFIG / DTBO-07 校验）。"""
    from meta.core import yaml_compat
    root = os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))))
    path = os.path.join(root, _CONFIG_REL)
    if not os.path.exists(path):
        return {}
    try:
        with open(path, 'r', encoding='utf-8') as handle:
            data = yaml_compat.safe_load(handle) or {}
    except Exception as exc:  # noqa: BLE001
        logger.warning('[approval_meta] 读取 %s 失败: %s', path, exc)
        return {}
    return data if isinstance(data, dict) else {}


def decision_exemption(object_type: str, decision: Optional[str] = None
                       ) -> Optional[Dict[str, Any]]:
    """按对象查审批决策豁免（YAML approval.exemption 优先，其次治理配置）。"""
    raw = _raw_declaration(object_type) or {}
    exemption = raw.get('exemption')
    entry: Optional[Dict[str, Any]] = None
    if isinstance(exemption, dict) and exemption.get('decision'):
        entry = dict(exemption)
        entry.setdefault('object', object_type)
    else:
        entry = decision_exemptions().get(object_type)
    if not entry:
        return None
    if decision is not None and str(entry.get('decision') or '') != decision:
        return None
    return dict(entry)


def __getattr__(name: str) -> Any:
    """兼容只读访问器：APPROVAL_DECISION_REGISTRY → 治理配置元数据视图。"""
    if name == 'APPROVAL_DECISION_REGISTRY':
        from types import MappingProxyType
        return MappingProxyType({
            key: MappingProxyType(dict(value))
            for key, value in decision_exemptions().items()
        })
    raise AttributeError(name)


def _raw_declaration(object_type: str) -> Optional[Dict[str, Any]]:
    from meta.core.models import registry

    meta_obj = registry.get(object_type)
    if meta_obj is not None:
        return dict(getattr(meta_obj, 'approval', None) or {})

    path = _resolve_schema_path(object_type)
    if not os.path.exists(path):
        return None
    try:
        with open(path, 'r', encoding='utf-8') as handle:
            data = yaml.safe_load(handle) or {}
    except Exception as exc:  # noqa: BLE001 - 读取失败按未声明处理
        logger.warning('[approval_meta] 读取 %s 失败: %s', path, exc)
        return None
    return dict(data.get('approval') or {})


def _object_name(object_type: str) -> str:
    from meta.core.models import registry

    meta_obj = registry.get(object_type)
    return str(getattr(meta_obj, 'name', '') or object_type)


def _decision_actions(object_type: str,
                      raw: Dict[str, Any]) -> Dict[str, str]:
    """决策动作：显式声明优先，否则按 ``{bo}.approve`` / ``{bo}.reject`` 派生。

    存在性校验不在此处做——注册表装配顺序在启动期不稳定，误判会把可审批对象
    整体降级为不可审批；动作缺失由决策执行期的硬错误兜底（fail-closed 同效）。
    """
    declared = raw.get('decision_actions')
    if isinstance(declared, dict) and declared:
        actions = {key: str(declared.get(key) or '') for key in _DECISION_KEYS}
        if not all(actions.values()):
            logger.warning(
                '[approval_meta] %s: decision_actions 必须成对声明 approve/reject，'
                '按不可审批处理', object_type)
            return {}
        return actions
    return {key: '%s.%s' % (object_type, key) for key in _DECISION_KEYS}


def get_approval_meta(object_type: str) -> Dict[str, Any]:
    """返回审批元数据；未声明 ``approval.table`` 时 table 为空串（不可审批）。"""
    if object_type in _cache:
        return _cache[object_type]

    raw = _raw_declaration(object_type) or {}
    table = str(raw.get('table') or '')
    # 显式 amount_fields: [] 表示该对象不参与金额分段（恒 0.0），
    # 只有完全未声明时才回落到默认优先级。
    if 'amount_fields' in raw:
        amount_fields = raw.get('amount_fields') or []
    else:
        amount_fields = list(DEFAULT_AMOUNT_FIELDS)
    meta = {
        'table': table,
        'amount_fields': tuple(str(item) for item in amount_fields),
        'title_prefix': str(raw.get('title_prefix')
                            or '%s审批' % _object_name(object_type)),
        'title_field': str(raw.get('title_field') or ''),
        'id_key': str(raw.get('id_key') or '%s_id' % object_type),
        'app_id': str(raw.get('app_id') or ''),
        'decision_actions': _decision_actions(object_type, raw),
        # [K10a 2026-11-20] 任务详情展示所需的审批权限与上下文对象（可选声明）
        'approve_permission': str(raw.get('approve_permission') or ''),
        'context_object': dict(raw.get('context_object') or {}),
        # [K10e 2026-11-20] 批准后整改任务声明（可选；未声明 = 不生成）
        'remediation_task': dict(raw.get('remediation_task') or {}),
    }
    _cache[object_type] = meta
    return meta


def reload() -> None:
    """清空进程内缓存（测试 / 热加载用）。"""
    global _decision_cache, _id_file_map
    _cache.clear()
    _doc_cache.clear()
    _id_file_map = None
    _decision_cache = None
    try:
        from meta.core import approval_handlers_factory
        approval_handlers_factory.clear_cache()
    except Exception:  # noqa: BLE001 - 工厂尚未加载/不可用时不阻断 reload
        pass