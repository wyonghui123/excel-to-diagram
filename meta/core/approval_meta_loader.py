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

审批策略（门限 / 审批人）仍由 DB ``approval_policy`` 维护，本模块不读 DB。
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

#: [P2 B12 2026-12-15] 审批候选判定登记（spec-domain-rule-config-completion-p2 §6.2）。
#: 存在 approve/reject/submit 类动作或 approval_* 字段但无顶层 ``approval`` 的对象，
#: 逐对象给出结论与不接通用审批引擎的理由（17/17 闭环，不留悬空候选）。
#: 新增审批候选必须在此登记，由 B13 守卫 test_domain_rule_config_guards 校验。
APPROVAL_DECISION_REGISTRY: Dict[str, Dict[str, str]] = {
    'benefit_enrollment': {
        'decision': 'custom_domain_approval',
        'reason': '8 态状态机由 submit/approve/reject 等领域转换承接，资格校验与留痕在 benefit_enrollment 服务，不接通用审批任务引擎',
    },
    'change_request': {
        'decision': 'custom_domain_approval',
        'reason': 'draft→submitted→approved/rejected→applied 由 change_request 域状态机与变更服务承接审批判定',
    },
    'contract_revision': {
        'decision': 'custom_domain_approval',
        'reason': 'submit/approve/reject 由合同修订状态机与合同审批服务承接，审批对象挂在合同域',
    },
    'contract_version': {
        'decision': 'action_name_only',
        'reason': 'submit 仅把草稿提交为待发布（pending），发布/替代/终止均非审批动作，无审批状态机',
    },
    'customer_invoice': {
        'decision': 'action_name_only',
        'reason': 'submit 仅将草稿提交为 submitted 供开票过账，无独立审批决策流；红冲/过账由发票域编排',
    },
    'engineering_change': {
        'decision': 'custom_domain_approval',
        'reason': 'in_review/approved/rejected 由工程变更状态机与变更服务承接，YAML 已注明保留 in_review + approve 作为后续接入点',
    },
    'inspection_plan': {
        'decision': 'custom_domain_approval',
        'reason': 'quality_plan（对象 id=inspection_plan）approve/hold/obsolete 由检验方案版本状态机与质量域服务承接',
    },
    'inventory_count': {
        'decision': 'custom_domain_approval',
        'reason': 'submit/approve 由盘点状态机与盘点服务承接，approve 后 post 生成差异调整单，审批与过账强耦合',
    },
    'process_instance': {
        'decision': 'custom_domain_approval',
        'reason': '流程实例 13 态状态机自带 submit/approve/reject 动作，由流程引擎自身承接',
    },
    'rate_table': {
        'decision': 'custom_domain_approval',
        'reason': 'approve 将价目表发布为 approved（仅 approved 参与取价），由定价域状态机承接',
    },
    'rebate_contract': {
        'decision': 'custom_domain_approval',
        'reason': 'approve/release/close 由返利合同状态机与反利服务承接，approval_required 为域内开关',
    },
    'supplier_form_response': {
        'decision': 'custom_domain_approval',
        'reason': '提交/接受/拒绝由供应商表单评估流程与评分服务承接，非通用审批任务',
    },
    'supplier_response': {
        'decision': 'action_name_only',
        'reason': 'submitted 为供应商报价提交、withdrawn 为撤回，审批授标在 supplier_negotiation 抬头通用 approval（SN_AWARD）承接',
    },
    'task': {
        'decision': 'custom_domain_approval',
        'reason': '任务状态机以 task_waiting_approval 等转换承接，approve/reject 为任务流转动作（task.yaml 当前为并行 WIP，暂不改 YAML）',
    },
    'vendor_invoice': {
        'decision': 'action_name_only',
        'reason': 'submit 仅草稿→submitted，后续 match/post 为三单匹配与过账领域动作，无独立审批决策流',
    },
    'offer_revisions': {
        'decision': 'child_of_approval_header',
        'reason': 'offer 的修订快照子表（offer.yaml child_tables），审批挂在 offer 抬头通用 approval（offer.submit/approve/reject）',
    },
    'time_entry': {
        'decision': 'external_sync_exempt',
        'reason': 'time_entry.approval_status 由 HCM 外部同步维护，spec 已登记豁免',
    },
}

_cache: Dict[str, Dict[str, Any]] = {}


def _raw_declaration(object_type: str) -> Optional[Dict[str, Any]]:
    from meta.core.models import registry

    meta_obj = registry.get(object_type)
    if meta_obj is not None:
        return dict(getattr(meta_obj, 'approval', None) or {})

    path = os.path.join(_SCHEMA_DIR, '%s.yaml' % object_type)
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
    _cache.clear()