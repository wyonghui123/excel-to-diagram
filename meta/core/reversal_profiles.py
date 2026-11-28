# -*- coding: utf-8 -*-
"""单据冲销档位策略表（声明式）。

每类单据在平台侧只声明一行：冲销方式、承诺处理口径、边锚点。
新增单据类型 = 加一行数据，不改编排代码。

档位语义（与 doc_flow_reversal 三档一一对应）:
- red_reverse: 红字边 + 原边置 reversed —— 整单冲销且保留红字痕迹（收货）
- red_ink:     仅红字边，原边保留 —— 数量调整
- counter:     反向单据边（退货/回运承载）—— 发货、调拨发货

承诺口径:
- no_revert:        已发生的投料/核销不回退（红冲只冲库存事实）
- release_remaining: 释放单据剩余承诺量

字段消费口径（两条路径各取所需，勿混用）:
- ``reverse_document`` / ``reverse_document_edges``：消费 ``mode``（策略分派）、
  ``reason_required``、``edges``；
- ``reversal_orchestrator.execute``：**不读本表**，只读 schema 的
  ``doc_effect.reversal``（to_state / from_states / idempotent_states / ref_field）。
  故在本表新增字段不会自动影响 execute 路径。
- ``commitment`` / ``close_guard``：供服务层与声明校验消费。
"""

MODE_RED_REVERSE = 'red_reverse'
MODE_RED_INK = 'red_ink'
MODE_COUNTER = 'counter'

VALID_MODES = frozenset({MODE_RED_REVERSE, MODE_RED_INK, MODE_COUNTER})
VALID_COMMITMENTS = frozenset({'no_revert', 'release_remaining'})

REVERSAL_PROFILES = {
    'receipt': {
        'mode': MODE_RED_REVERSE,
        'commitment': 'no_revert',
        'close_guard': True,
        'reason_required': True,
        'edges': ({
            'rule_id': 'receipt_line_to_inventory_txn',
            'source_bo': 'receipt_line',
        },),
    },
    'shipment': {
        'mode': MODE_COUNTER,
        'commitment': 'release_remaining',
        'close_guard': True,
        'reason_required': True,
        'edges': (),
    },
    'transfer_shipment': {
        'mode': MODE_COUNTER,
        'commitment': 'release_remaining',
        'close_guard': True,
        'reason_required': True,
        'edges': (),
    },
    # [A7 2026-11-21] 调拨单：反向调拨单承载回运；承诺剩余量随原单关闭释放。
    'transfer_order': {
        'mode': MODE_COUNTER,
        'commitment': 'release_remaining',
        'close_guard': True,
        'reason_required': True,
        'edges': (),
    },
    # [A7 2026-11-21] 盘点单：红字边 + 原边置 reversed（差异事实保留）。
    'inventory_count': {
        'mode': MODE_RED_REVERSE,
        'commitment': 'no_revert',
        'close_guard': True,
        'reason_required': True,
        'edges': (),
    },
    # [A7 2026-11-21] 库存调整单：红冲，无承诺量。
    'inventory_adjustment': {
        'mode': MODE_RED_REVERSE,
        'commitment': 'no_revert',
        'close_guard': True,
        'reason_required': True,
        'edges': (),
    },
    # [P0-8b 2026-11-23] 领料出库单：红字单 + 原单 red_reverse；未执行分配随红冲释放。
    'inventory_issue': {
        'mode': MODE_RED_REVERSE,
        'commitment': 'release_remaining',
        'close_guard': True,
        'reason_required': True,
        'edges': ({
            'rule_id': 'issue_line_to_inventory_txn',
            'source_bo': 'inventory_issue_line',
        },),
    },
    'customer_invoice': {
        'mode': MODE_RED_REVERSE,
        'commitment': 'release_remaining',
        'close_guard': True,
        'reason_required': True,
        'edges': ({
            'rule_id': 'customer_invoice_to_credit_memo',
            'source_bo': 'customer_invoice_line',
        },),
    },
    # 采购发票：红冲生成红字采购贷项凭证；原票行写出的 billing / ap_match
    # 正向边保留（历史事实），由红字边冲减消耗量。
    'vendor_invoice': {
        'mode': MODE_RED_INK,
        'commitment': 'release_remaining',
        'close_guard': True,
        'reason_required': True,
        'edges': ({
            'rule_id': 'po_schedule_to_vendor_invoice_line',
            'source_bo': 'vendor_invoice_line',
        }, {
            'rule_id': 'receipt_line_to_vendor_invoice_line',
            'source_bo': 'vendor_invoice_line',
        }),
    },
}


def get_profile(document_type):
    """返回单据的冲销档位；未声明即 KeyError（不做隐式兜底）。"""
    try:
        return REVERSAL_PROFILES[document_type]
    except KeyError:
        raise KeyError(
            '未声明冲销档位的单据类型: {0}'.format(document_type)) from None


def validate_profiles(profiles=None):
    """自检档位表结构；返回问题描述列表（空列表 = 通过）。

    档位表是纯字面量，写错 ``mode`` 只会在运行期分派时才暴露；此函数供
    测试与声明守卫调用（不抛异常，便于一次列出全部问题）。
    """
    table = REVERSAL_PROFILES if profiles is None else profiles
    problems = []
    for name, profile in table.items():
        if not isinstance(profile, dict):
            problems.append('{0}: 档位必须是 dict'.format(name))
            continue
        if profile.get('mode') not in VALID_MODES:
            problems.append('{0}: mode={1!r} 未登记在 VALID_MODES'.format(
                name, profile.get('mode')))
        if profile.get('commitment') not in VALID_COMMITMENTS:
            problems.append('{0}: commitment={1!r} 未登记在 VALID_COMMITMENTS'
                            .format(name, profile.get('commitment')))
        for flag in ('close_guard', 'reason_required'):
            if not isinstance(profile.get(flag), bool):
                problems.append('{0}: {1} 必须是 bool'.format(name, flag))
        edges = profile.get('edges')
        if not isinstance(edges, (tuple, list)):
            problems.append('{0}: edges 必须是 tuple/list'.format(name))
            continue
        for index, edge in enumerate(edges):
            if not isinstance(edge, dict):
                problems.append('{0}: edges[{1}] 必须是 dict'.format(name, index))
                continue
            for key in ('rule_id', 'source_bo'):
                if not str(edge.get(key) or ''):
                    problems.append('{0}: edges[{1}] 缺 {2}'.format(
                        name, index, key))
    return problems
