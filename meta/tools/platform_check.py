# -*- coding: utf-8 -*-
"""[PLAT-01 2026-11-22] 平台检查统一入口。

把已有的检查机制组合成一条命令，**不新增检查逻辑**：

    schema —— meta/tools/declaration_gate.py（YAML 结构 + 键消费者）
    seeds  —— meta/core/seed_declaration.py（YAML seeds 声明 vs 库，只读）
    db     —— meta/core/bo_completeness.py（种子完备性，含豁免留痕）

另附带一项增量检查（P1-3）：
    订阅事件类型必须是 change_event_types.py 词表中的值，
    避免拼错字符串导致订阅静默失效。

另附带一项增量检查（P2-M1）：
    BO YAML `action_runtime:` 声明 ↔ BO action 注册表双向一致，
    且 handler 的 module:function 引用可导入。

另附带一项增量检查（P3-2b）：
    `rules[].type=state_transition` 必须能由顶层 `transitions:` 派生
    （spec §14 单一真源；不一致 WARN，未迁移对象汇总为一条台账）。

用法：
    python -m meta.tools.platform_check --all
    python -m meta.tools.platform_check --schema --json
    python -m meta.tools.platform_check --seeds --db
    python -m meta.tools.platform_check --actions
    python -m meta.tools.platform_check --transitions
"""
from __future__ import annotations

import argparse
import ast
import copy
import json
import re
import sqlite3
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

ERROR = 'ERROR'
WARN = 'WARN'
MECHANISMS = ('schema', 'seeds', 'db', 'subscriptions', 'actions', 'policy',
              'transitions', 'taxonomy', 'errors', 'repo_audit', 'raw_sql',
              'raw_write', 'table_const', 'inline_time', 'value_copy',
              'tolerance', 'decimal_copy', 'numeric_guard',
              'table_name_copy', 'tenant_scope_copy', 'tenant_scope_dual',
              'error_import', 'table_name_fallback')

#: 不依赖运行库的静态检查项（--strict 发布闸门使用）
_STATIC_MECHANISMS = ('schema', 'actions', 'policy', 'transitions', 'taxonomy',
                      'errors', 'repo_audit', 'raw_sql', 'raw_write',
                      'table_const', 'inline_time', 'value_copy', 'tolerance',
                      'decimal_copy', 'numeric_guard', 'table_name_copy',
                      'tenant_scope_copy', 'tenant_scope_dual', 'error_import',
                      'table_name_fallback')

#: [P4-3] 存量问题基线：命中的 ERROR 降级为 WARN（只减不增）。
#: 新增对象 / 新增条目不会命中基线，仍按 ERROR 阻断。
BASELINE_PATH = (Path(__file__).resolve().parents[1]
                 / 'config' / 'platform_baseline.json')

#: 执行期已真正落地的策略字段；未列入者在声明时产生 WARN，
#: 防止把「只声明未执行」误当成安全控制（见 spec §13.1 / §14）。
#: confirmation：Kernel 与 customer_invoice.reverse 已接入 consume_confirmation。
ENFORCED_POLICIES = frozenset({'confirmation'})

POLICY_FIELDS = ('side_effect', 'confirmation', 'rate_limit', 'timeout_ms', 'exposure')

#: [P4-6 R10] 迁移目录调用仓储写入口必须显式声明 audit=False
MIGRATION_DIRS = ('migrations',)
#: [P4-6] 业务服务目录（直写 SQL 盘点范围）
SERVICE_DIRNAME = 'services'
#: [P7-B5] 错误码覆盖率闸门的扫描根（相对 `meta/`）：服务层 + API 层 + 平台核心层
ERROR_CODE_DIRS = ('services', 'api', 'core')
#: 方法内出现这些调用即视为已走平台层，不再按「绕过平台层写入」处理
AUDIT_AWARE_CALLS = frozenset({'apply_state', 'MetaRepository', 'AuditService'})
#: 审计实现自身写 audit_logs，属平台层，不纳入盘点
RAW_SQL_SKIP_FILES = frozenset({'audit_service.py', 'hu_exception_service.py'})
_SQL_INSERT = re.compile(r'\bINSERT\s+INTO\s+([A-Za-z_]\w*)', re.IGNORECASE)
_SQL_UPDATE = re.compile(r'\bUPDATE\s+([A-Za-z_]\w*)\s+SET\b', re.IGNORECASE)
#: [G-E] 手写状态写入（应走 apply_state）；捕获目标表。
#: 只看 SET 子句，WHERE 里出现 status 不算状态写入（如按 status 过滤的派生回写）。
_SQL_STATUS_SET = re.compile(
    r'\bUPDATE\s+(\w+)\s+SET\b(?:(?!\bWHERE\b)[^;])*?\bstatus\b',
    re.IGNORECASE)
#: 非单据状态表（任务 / 缓存 / 审计重试）：手写 UPDATE 属合理例外
NON_DOCUMENT_STATUS_TABLES = frozenset({
    'tasks', 'audit_logs', 'calc_results', 'allocation_results',
})
#: [G-E] 服务自带时间 / 取号函数（应走 MetaRepository）
#: hu_exception_service 自身维护物理异常队列（hu_exceptions 未建模为 BO），
#: 与 audit_service 同属平台基础设施层，不纳入业务服务盘点。
RAW_WRITE_SKIP_FILES = frozenset({'audit_service.py', 'hu_exception_service.py'})
#: 时间源私有副本 → 唯一实现（meta.core.coercion 中的符号）
TIME_HELPERS = {
    '_now': 'now_str',
    '_now_iso': 'now_iso',
    '_now_text': 'now_str',
    '_today': 'today_str',
}
#: [P2] 内联时间格式表达式的盘点根：live 代码；migrations / scripts 是一次性脚本，不纳入
INLINE_TIME_DIRS = ('core', 'services', 'api', 'tools')
#: [P2] 只有与 coercion 完全等价的格式才算回潮，其它格式（微秒 ISO / %Y%m%d 等）不在判定范围
INLINE_TIME_NOW_FORMAT = '%Y-%m-%d %H:%M:%S'
INLINE_TIME_DATE_FORMAT = '%Y-%m-%d'
#: [P3] 值归一唯一实现所在的模块与参与判定的符号（私有副本按「逐字同体」识别）
VALUE_COPY_MODULE = 'meta.core.coercion'
VALUE_COPY_SYMBOLS = ('as_json', 'as_datetime')
#: [P3] 私有副本的盘点根：业务 / 平台层；migrations、scripts 一次性脚本不纳入
VALUE_COPY_DIRS = ('core', 'services', 'api')
#: 体量太小的函数（如 `return value`）不参与比对，避免把无害的一行包装误判成副本
VALUE_COPY_MIN_STMTS = 2
#: [P1] 容差常量闸门：服务层模块级写死的比较容差（量纲未声明）
TOLERANCE_NAME_MARKERS = ('EPSILON', 'TOLERANCE')
#: [P1] 视为「容差值」的字面量集合；业务阈值（如 0.2 / 100）不判定，避免误报
TOLERANCE_LITERALS = frozenset({
    Decimal('1e-09'), Decimal('1e-06'), Decimal('0.00005'), Decimal('0.0001'),
    Decimal('0.005'), Decimal('0.01'), Decimal('0.02'),
})
#: [P1] 存量基线（内联白名单）：迁移后必须删除对应条目。
#: 分类：float 类型改动会动边界比较语义 / 双量纲复用待拆分 /
#:       比率档与 ratio(1e-6) 不同档 / 业务口径 / 计件并发域
TOLERANCE_ALLOWLIST = frozenset({
    # float 类型：改 Decimal 会动边界比较语义（1e-9 的 float 值不等于 Decimal('1e-9')）
    'services/doc_flow_service.py:_QTY_EPSILON',
    'services/purchase_contract_guard_service.py:_QTY_EPSILON',
    'services/requisition_contract_sourcing.py:_QTY_EPSILON',
    'services/sales_order_guard_service.py:_QTY_TOLERANCE',
    'services/sales_order_guard_service.py:_AMOUNT_TOLERANCE',
    'services/supplier_award_service.py:_QTY_TOLERANCE',
    # 数量档但用 1e-6 / 1e-4：与 qty(1e-9) 不同档，需先确认口径再迁
    'services/sales_contract_guard_service.py:_QTY_EPSILON',
    'services/sales_order_guard_service.py:_QTY_MULTIPLE_TOLERANCE',
    'services/sales_order_guard_service.py:_BILLING_AMOUNT_TOLERANCE',
    # 比率档（1e-6 / 0.0001 / 0.01）：与 ratio(1e-6) 口径不同，属百分比点数
    'services/customer_invoice/constants.py:PERCENT_TAIL_TOLERANCE',
    'services/payment_term_guard_service.py:_PCT_TOLERANCE',
    'services/payment_term_schedule_service.py:_PCT_TOLERANCE',
    'services/sales_order_guard_service.py:BILLING_PERCENT_TOLERANCE',
    'services/sourcing_guard_interceptor.py:_PCT_TOLERANCE',
    'services/sourcing_service.py:_PCT_TOLERANCE',
    # 金额 + 数量双量纲复用：需先拆成两个常量再迁
    'services/customer_invoice/constants.py:EPSILON',
    'services/sales_order_refund_service.py:TOLERANCE',
    # 业务口径（抽取 / 结算容忍），不是精度派生值
    'services/document_extraction/draft_service.py:AMOUNT_TOLERANCE',
    'services/document_extraction/draft_service.py:LINES_TOLERANCE_RATE',
    'services/external_worker_settlement_service.py:AMOUNT_TOLERANCE_ABS',
    'services/external_worker_settlement_service.py:AMOUNT_TOLERANCE_RATE',
    # 并发 Agent 在途域（HCM / 计件）：本批不动
    'services/absence_accrual_service.py:_EPSILON',
    'services/piece_rate_service.py:_QTY_TOLERANCE',
})


#: [P2] 数值归一副本闸门：私有函数里「Decimal 转换失败即吞掉」的第二实现
DECIMAL_COPY_DIRS = ('core', 'services')
#: [P2] 唯一实现：`as_decimal(value, default)` 空值/非法值统一返回 default
DECIMAL_COPY_REFERENCE = 'meta.core.coercion.as_decimal'
#: [P2] 存量基线（内联白名单）：迁移会丢告警日志或改变文本解析口径，保留并留痕
DECIMAL_COPY_ALLOWLIST = frozenset({
    # 解析失败时写告警日志：迁移到 as_decimal 会静默，日志是排障入口
    'services/item_structure_guard_service.py:_to_decimal',
    'services/payment_term_guard_service.py:_to_decimal',
    'services/sourcing_guard_interceptor.py:_to_decimal',
    'services/sourcing_service.py:_to_decimal',
    # 抽取文本口径：先剥千分位 / 货币符号 / 百分号再转 Decimal，不是纯归一
    'services/document_extraction/draft_service.py:_num',
})


#: [P4] 数值解析分支闸门：私有 helper 自建「Decimal 失败 → raise」
NUMERIC_GUARD_DIRS = ('core', 'services')
#: [P4] 唯一实现：解析失败抛域错误（带 code / rule / field_name，出口才能给 4xx）
NUMERIC_GUARD_REFERENCE = 'meta.core.guard_support.as_decimal_or_raise'
#: [P4] 参考实现自身不参与判定（本身就是唯一实现）
NUMERIC_GUARD_SKIP_FILES = frozenset({'core/guard_support.py', 'core/coercion.py'})
#: [P4] 保留项：判定口径不同，不在本闸门覆盖范围（迁移会改变既有语义）
NUMERIC_GUARD_ALLOWLIST = frozenset({
    # 按类型分派（bool / int / float / str），并区分「不支持的类型」文案
    'services/allocation_service.py:_to_decimal',
    # 错误消息固定带 `CODE: ` 前缀（RebateVolumeError 的 __str__ 契约）
    'services/rebate_volume_service.py:_dec',
    # [P6] 原 6 条「错误类不接收信封关键字」已清零：错误类补 code / rule / details，
    # 站点改走 as_decimal_or_raise；保持仅剩上述 2 条即为出口。
})


#: [P6] 表名解析私有副本闸门：服务层不得再定义 `_table_name(entity, fallback)`
TABLE_NAME_COPY_DIRS = ('services',)
#: [P6] 唯一实现：`MetadataResolver.table_name` = `get_table_name(entity) or fallback`
TABLE_NAME_COPY_REFERENCE = 'meta.core.metadata_resolver.MetadataResolver.table_name'
#: [P6] 存量基线（内联白名单）：迁移后必须删除对应条目
TABLE_NAME_COPY_ALLOWLIST = frozenset({
    # 在途域（fulfillment）：P6 不碰，B1 后仅剩此 1 条
    'services/purchase_order_fulfillment_service.py:_table_name',
})

#: [P6] 租户谓词私有副本闸门：服务层不得再定义「纯转发」的 `_tenant_scope*`
TENANT_SCOPE_COPY_DIRS = ('services',)
#: [P6] 唯一实现：`apply_tenant_scope`（追加谓词）/ `tenant_condition`（生成条件）
TENANT_SCOPE_COPY_REFERENCE = (
    'meta.core.tenant_sql_guard.apply_tenant_scope / tenant_condition')
#: [P6] 判定口径：体内**直接**调用 `apply_tenant_scope` / `tenant_condition`（纯拼 SQL 文本），
#: 且体内不出现 SQL 执行调用 —— 即「只包装守卫」的副本。
#: 自拼 WHERE / INSERT 列的变体（`_tenant_scoped_exists` / `_tenant_scoped_insert_parts`
#: / `_tenant_scope_clauses`）、把守卫与查询合一的包装（`_tenant_scoped_query`）
#: 均不判定：L0 尚无对应原语，属 P7（补原语后收口）。
TENANT_SCOPE_COPY_CALLS = ('apply_tenant_scope', 'tenant_condition')
TENANT_SCOPE_EXECUTE_CALLS = ('execute', 'query', 'query_one', 'query_all',
                              'fetchall', 'fetchone')
#: [P6] 存量基线（内联白名单）：B1 已清零，保持空集即为出口
TENANT_SCOPE_COPY_ALLOWLIST = frozenset()

#: [P7] 租户判定双口径闸门：唯一守卫模块（L0）
TENANT_DUAL_GUARD_REL = 'core/tenant_sql_guard.py'
#: [P7] 判定口径唯一源（`tenancy.is_tenant_scoped` 反向默认）；守卫内出现此符号即双口径残留
TENANT_DUAL_FORBIDDEN = ('TENANT_SCOPED_TABLES',)
#: [P7] 必须调用判定源的守卫函数（`TENANT_SCOPED_TABLES` fail-open 分支的替代）
TENANT_DUAL_FUNCS = ('apply_tenant_scope', 'tenant_condition')
TENANT_DUAL_REQUIRED_CALLS = ('is_tenant_scoped',)

#: [P6] 跨域错误类导入闸门：错误类已下沉 L0，却仍从**服务模块**导入
ERROR_IMPORT_DIRS = ('services', 'api')
#: [P6] 判定前置条件：该错误类名必须在 `meta/core` 有定义（即 L0 已有归属），
#: 否则属「错误类尚未下沉」（P7），不在本闸门范围 —— 否则全树跨域导入会被全量误判。
ERROR_IMPORT_CORE_DIRNAME = 'core'
ERROR_IMPORT_PACKAGE_PREFIX = 'meta.services.'
#: [P6] 存量基线（内联白名单）：B2 已清零（24 条改指 `meta.core.*_errors`），保持空集即为出口
ERROR_IMPORT_ALLOWLIST = frozenset()

#: [P6/P7-B4] 表名 fallback 闸门：运行期调用点不得再存表名副本（ERROR）
TABLE_NAME_FALLBACK_DIRS = ('core', 'services', 'api')

#: [P7-B4] 模块级/类体常量白名单：导入期求值时 registry 尚未加载，只能靠字面量兜底。
#: 文件级登记，新增文件须在此登记（只减不增）；已清零的文件必须删除条目。
TABLE_NAME_FALLBACK_MODULE_ALLOWLIST = frozenset({
    'services/asset_task_service.py',
    'services/automation_task_service.py',
    'services/batch_selection_service.py',
    'services/batch_write_service.py',
    'services/device_event_ingest_service.py',
    'services/device_signal_mapping_service.py',
    'services/equipment_downtime_service.py',
    'services/equipment_group_runtime_service.py',
    'services/equipment_status_service.py',
    'services/grir_accrual_service.py',
    'services/hu_consistency_service.py',
    'services/hu_projection_service.py',
    'services/operation_status_projection.py',
    'services/production_reporting_service.py',
    'services/rebate_accrual_service.py',
    'services/rebate_contract_service.py',
    'services/rebate_settlement_run_service.py',
    'services/rebate_settlement_service.py',
    'services/rebate_volume_service.py',
    'services/self_service_handlers.py',
    'services/signature/evidence.py',
    'services/signature/service.py',
    'services/signature/targets/purchase_contract.py',
    'services/signature/targets/strategic_contract.py',
    'services/signature/ui.py',
    'services/signature/writeback.py',
    'services/stock_availability_service.py',
    'services/strategic_contract_actions.py',
    'services/strategic_contract_link.py',
    'services/strategic_contract_publish.py',
    'services/strategic_contract_revision.py',
    'services/strategic_contract_signature.py',
    'services/task_dependency_service.py',
    'services/task_group_service.py',
    'services/transport_execution_service.py',
    'services/work_order_closure_service.py',
    'services/work_order_service.py',
})

#: [P7-B4] 函数内兜底白名单（`<file>:<entity>`）：B4 已清零，保持空集即为出口。
#: 仅允许「YAML 未声明 table_name 的非 BO 片段」登记，声明存在时一律走单参。
TABLE_NAME_FALLBACK_ALLOWLIST = frozenset({
    # 非 BO 片段：`org_function -> org_functions`（核心组织职能表，无 YAML 声明）
    'services/receipt/common.py:org_function',
})


def _issue(mechanism: str, level: str, bo: str, item: str,
           message: str, fix_hint: str = '') -> Dict[str, str]:
    return {
        'mechanism': mechanism,
        'level': level,
        'bo': bo,
        'item': item,
        'message': message,
        'fix_hint': fix_hint,
    }


# ── 数据库连接（只读用途，缺失时返回 None 而不是崩溃） ──

def _open_handle() -> Optional[sqlite3.Connection]:
    from meta.core.db_path import get_meta_db_path
    path = Path(get_meta_db_path())
    if not path.exists():
        return None
    return sqlite3.connect(str(path), timeout=10)


def _table_exists(handle, table: str) -> bool:
    row = handle.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
        (table,)).fetchone()
    return bool(row)


# ── 各机制适配器 ──

def collect_schema() -> List[Dict[str, str]]:
    """YAML 结构校验：直接复用 declaration_gate 的采集函数。"""
    from meta.tools import declaration_gate

    issues = [
        _issue('schema', ERROR, name, path, message)
        for name, path, message in declaration_gate.collect_errors()
    ]
    issues.extend(
        _issue('schema', ERROR, '<platform>', 'consumer', message)
        for message in declaration_gate.collect_consumer_errors()
    )

    # [P4-5a] 状态动作乐观锁声明（concurrency: 块）
    from meta.core import concurrency_policy

    issues.extend(
        _issue('schema', ERROR, bo, path, message)
        for bo, path, message in concurrency_policy.collect_errors()
    )
    issues.extend(collect_state_single_source_errors())
    return issues


def collect_state_single_source_errors() -> List[Dict[str, str]]:
    """[EX-01] 费控对象状态声明单源：声明 transitions 后禁止并存 rules[state_transition]。"""
    import yaml as _yaml

    issues: List[Dict[str, str]] = []
    schema_dir = Path(__file__).resolve().parents[1] / 'schemas'
    for path in sorted(schema_dir.glob('expense_*.yaml')):
        try:
            doc = _yaml.safe_load(path.read_text(encoding='utf-8')) or {}
        except Exception as exc:  # noqa: BLE001
            issues.append(_issue('schema', ERROR, path.stem, str(path), str(exc)))
            continue
        if not isinstance(doc, dict):
            continue
        rules = [r for r in (doc.get('rules') or [])
                 if isinstance(r, dict)
                 and str(r.get('type') or r.get('rule_type') or '') == 'state_transition']
        transitions = doc.get('transitions') or []
        if transitions and rules:
            issues.append(_issue(
                'schema', ERROR, doc.get('id') or path.stem,
                'rules[state_transition]',
                '已声明 transitions 的费控对象禁止并存 rules[state_transition]（双重声明）',
                '删除 rules[state_transition]，以 transitions 为唯一迁移声明'))
        if transitions:
            states = doc.get('states') or []
            codes = {str(item.get('code')) for item in states
                     if isinstance(item, dict) and item.get('code')}
            for transition in transitions:
                if not isinstance(transition, dict):
                    continue
                targets = [transition.get('to')] + list(
                    transition.get('from') or [] if isinstance(transition.get('from'), list)
                    else [transition.get('from')])
                missing = [str(t) for t in targets if t and str(t) not in codes]
                if missing:
                    issues.append(_issue(
                        'schema', ERROR, doc.get('id') or path.stem,
                        'transitions.%s' % transition.get('action'),
                        '状态未在 states 目录声明: %s' % missing))
    return issues


def collect_seeds(handle) -> List[Dict[str, str]]:
    """YAML seeds 声明 vs 库（只读比对）。"""
    if handle is None:
        return [_issue('seeds', WARN, '<platform>', 'db',
                       '平台库不存在，跳过 seeds 比对')]
    from meta.core.seed_declaration import declared_issues

    return [
        _issue('seeds', i.level, i.bo, i.item, i.message, i.fix_hint)
        for i in declared_issues(handle)
    ]


def collect_db() -> List[Dict[str, str]]:
    """种子完备性（含豁免留痕校验）。"""
    from meta.core import bo_completeness

    try:
        issues = bo_completeness.check_all()
    except FileNotFoundError as exc:
        return [_issue('db', WARN, '<platform>', 'db', str(exc))]
    return [
        _issue('db', i.level, i.bo, i.item, i.message, i.fix_hint)
        for i in issues
    ]


def collect_subscriptions(handle) -> List[Dict[str, str]]:
    """[P1-3] 订阅事件类型必须命中词表（词表唯一源：change_event_types.py）。

    event_types 的解析复用派发器实现，避免出现第二套解析规则。
    空值不判定（保持既有「空=未订阅」语义）。
    """
    if handle is None or not _table_exists(handle, 'change_subscriptions'):
        return []

    from meta.core.change_event_types import (
        CANONICAL_EVENT_TYPES, EVENT_TYPE_LABELS, parse_subscription_types)

    known = set(CANONICAL_EVENT_TYPES) | set(EVENT_TYPE_LABELS)
    issues: List[Dict[str, str]] = []
    rows = handle.execute(
        'SELECT id, event_types FROM change_subscriptions').fetchall()
    for row in rows:
        sub_id = row[0]
        raw = row[1] if len(row) > 1 else None
        for item in parse_subscription_types(raw):
            if item not in known:
                issues.append(_issue(
                    'subscriptions', ERROR, str(sub_id), 'event_types',
                    '订阅了未登记的事件类型: {0!r}'.format(item),
                    '改为词表中的类型，或在 change_event_types.EVENT_TYPE_LABELS 登记扩展事件'))
    return issues


# ── 汇总 ──

def collect_actions() -> List[Dict[str, str]]:
    """[P2-M1] 动作声明 ↔ 注册表一致性（声明可加载 / handler 可导入 / 注册齐全）。"""
    from meta.core.action_runtime_loader import (
        DeclarationError, load_declarations, resolve_handler)

    try:
        declarations = load_declarations()
    except DeclarationError as exc:
        return [_issue('actions', ERROR, '<platform>', 'action_runtime', str(exc),
                       '修正 meta/schemas/*.yaml 的 action_runtime 声明')]

    issues: List[Dict[str, str]] = []
    for declaration in declarations:
        if declaration.is_generic or declaration.is_service:
            # [P4-2] 无 handler = 通用执行器接管，必须能由 transitions 声明执行
            # [P4-6] service 调用型声明无 handler_ref，service/method 由 loader 校验
            continue
        try:
            resolve_handler(declaration.handler_ref)
        except DeclarationError as exc:
            issues.append(_issue(
                'actions', ERROR, declaration.action_ref, 'handler', str(exc),
                '修正 handler 的 module:function 引用'))
        if not declaration.reason:
            issues.append(_issue(
                'actions', ERROR, declaration.action_ref, 'reason',
                '带 handler 的动作未说明为何不能通用执行',
                '补 reason 字段；纯状态动作可删除 handler 交给通用执行器'))

    # [P4-2] 通用动作必须能命中 transitions 的 (action) 声明
    from meta.core.transition_engine import TransitionError, load_transitions

    try:
        transitions = load_transitions()
    except TransitionError as exc:
        issues.append(_issue('actions', ERROR, '<platform>', 'transitions',
                             str(exc), '修正 meta/schemas/*.yaml 的 transitions 声明'))
        transitions = {}

    for declaration in declarations:
        if not declaration.is_generic:
            continue
        # [G-A 2026-11-24] approval_only 只推进审批投影、不迁移 status，
        # 由通用执行器直接承接，天然无需 transitions 声明。
        if declaration.kwargs.get('approval_only'):
            continue
        actions = {t.action for t in transitions.get(declaration.object_type, [])}
        if declaration.action_name() not in actions:
            issues.append(_issue(
                'actions', ERROR, declaration.action_ref, 'generic',
                '无 handler 但 transitions 未声明动作 {0}'.format(
                    declaration.action_name()),
                '补 transitions 声明，或改为显式 handler'))

    from meta.core.bo_action_registry import bo_action_registry
    from meta.services.bo_action_registrations import register_all_bo_actions

    try:
        register_all_bo_actions(bo_action_registry)
    except Exception as exc:  # noqa: BLE001 - 启动期异常即门禁失败
        issues.append(_issue('actions', ERROR, '<platform>', 'register', str(exc),
                             '检查注册期异常（含 handler 导入失败）'))
        return issues

    declared = {d.action_ref for d in declarations}
    registered = set(bo_action_registry.list_ids())
    for action_ref in sorted(declared - registered):
        issues.append(_issue('actions', ERROR, action_ref, 'registry',
                             'YAML 已声明但注册表缺失',
                             '确认 register_all_bo_actions 调用了 _register_declared'))

    # 反向：已有 action_runtime 声明的对象，其动作必须全部来自 YAML，
    # 防止「再补一个 Python 注册块」绕过声明（声明优先会让它被静默覆盖）。
    migrated = {d.object_type for d in declarations}
    for action_id in sorted(registered):
        meta = bo_action_registry.get(action_id)
        if getattr(meta, 'object_type', None) in migrated and action_id not in declared:
            issues.append(_issue(
                'actions', ERROR, action_id, 'registry',
                '对象已有 action_runtime 声明，但该动作仍由 Python 注册',
                '迁入 YAML 的 action_runtime，或确认其不属于声明范围'))
    return issues


def collect_policies(declarations=None) -> List[Dict[str, str]]:
    """[P3-1 2026-11-23] 已声明但执行期未落地的策略字段（WARN）。"""
    if declarations is None:
        from meta.core.action_runtime_loader import load_declarations
        declarations = load_declarations()

    issues: List[Dict[str, str]] = []
    for declaration in declarations:
        for field in POLICY_FIELDS:
            if field in declaration.kwargs and field not in ENFORCED_POLICIES:
                issues.append(_issue(
                    'policy', WARN, declaration.object_type, declaration.action_ref,
                    '{0} 已声明但执行期未落地（P3-1b）'.format(field),
                    '落地前不得依赖该字段做安全假设；落地后加入 ENFORCED_POLICIES'))
    return issues


def _schema_documents() -> List[Dict[str, Any]]:
    """按文件顺序返回经过解析的 BO 声明（跳过下划线前缀 / 解析失败者）。"""
    from meta.core import yaml_compat as yaml
    from meta.core.transition_engine import SCHEMA_DIR

    documents: List[Dict[str, Any]] = []
    for path in sorted(SCHEMA_DIR.glob('*.yaml'), key=lambda p: p.name):
        if path.name.startswith('_'):
            continue
        try:
            data = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
        except Exception:  # noqa: BLE001 - 解析失败由 schema 机制报错
            continue
        if isinstance(data, dict) and data.get('id'):
            documents.append(data)
    return documents


def _state_transition_rules(documents=None) -> List[Dict[str, Any]]:
    """返回声明了 `state_transition` 的 BO [{object, rules}]。

    只取 ``state_field == status`` 的规则：顶层 `transitions:` 目前只描述
    status（delivery 口径），enabled / is_active / usage_status 不适用。
    """
    result: List[Dict[str, Any]] = []
    for data in (documents if documents is not None else _schema_documents()):
        rules = [
            raw for raw in (data.get('rules') or [])
            if isinstance(raw, dict)
            and str(raw.get('type') or raw.get('rule_type') or '').lower()
            == 'state_transition'
            and str(raw.get('state_field') or 'status') == 'status'
        ]
        if rules:
            result.append({'object': str(data['id']), 'rules': rules})
    return result


def _status_enum_values(documents=None) -> Dict[str, List[str]]:
    """返回 {object_id: status 字段枚举值}，供 transitions 状态合法性校验。"""
    result: Dict[str, List[str]] = {}
    for data in (documents if documents is not None else _schema_documents()):
        for field in (data.get('fields') or []):
            if not isinstance(field, dict) or field.get('id') != 'status':
                continue
            values = [
                str(item.get('value'))
                for item in (field.get('enum_values') or [])
                if isinstance(item, dict) and item.get('value') not in (None, '')
            ]
            if values:
                result[str(data['id'])] = values
            break
    return result


def _field_ids(documents=None) -> Dict[str, List[str]]:
    """返回 {object_id: [字段 id]}，供 transitions.extra_fields / gate 字段校验。"""
    result: Dict[str, List[str]] = {}
    for data in (documents if documents is not None else _schema_documents()):
        ids = [
            str(field.get('id'))
            for field in (data.get('fields') or [])
            if isinstance(field, dict) and field.get('id')
        ]
        if ids:
            result[str(data['id'])] = ids
    return result


def _missing_edges(rule: Dict[str, Any], transitions,
                   object_id: str = '') -> List[str]:
    """返回 rule 中无法由 transitions 派生的 (from, action→to) 描述。

    对齐口径有三种：transition.action 等于 action_ref 的动词 / 全名；
    transition.permission 等于 action_ref（当规则复用一个权限码给多个动作时，
    如 engineering_change 的 submit / cancel 共用 `:create`）；
    规则未声明 action_ref 时（内部迁移），transition.action 等于规则 id
    或其去掉 `<object_id>` 后缀的动词（如 `task_pending_to_ready` → `pending_to_ready`）。
    """
    action_ref = str(rule.get('action_ref') or '').strip()
    verb = action_ref.split(':')[-1] if action_ref else ''
    rule_id = str(rule.get('id') or '')
    to_state = str(rule.get('to_state') or '')
    from_states = [str(state) for state in (rule.get('from_states') or [])]

    if not from_states:
        return ['规则无 from_states（通配边无法用 transitions 表达）']

    actions = {verb, action_ref} if action_ref else set()
    if rule_id:
        actions.add(rule_id)
        suffix = '_' + object_id if object_id else ''
        if suffix and rule_id.endswith(suffix):
            actions.add(rule_id[:-len(suffix)])
    actions.discard('')

    if not actions:
        return ['规则未声明 action_ref 且无 id（无法对齐 transitions）']

    missing: List[str] = []
    for from_state in from_states:
        found = any(
            transition.to_state == to_state
            and from_state in transition.from_states
            and (transition.action in actions
                 or (action_ref and (transition.permission or '') == action_ref))
            for transition in transitions)
        if not found:
            missing.append('{0} --{1}--> {2}'.format(from_state, verb or rule_id or '?',
                                                       to_state))
    return missing


def collect_transitions() -> List[Dict[str, str]]:
    """[P3-2b] `rules[].state_transition` 必须可由顶层 `transitions:` 派生。

    spec §14 口径：动作级 transitions 为单一真源，rules 降为派生产物。
    并存期只报 WARN，避免阻断他人 WIP：
      · 已声明 transitions 的对象逐个校验 (action, from, to)；
      · 未迁移对象按对象汇总为一条台账 WARN。
    """
    from meta.core.transition_engine import (
        TransitionError, deprecation_notices, load_transitions, validate_schema)

    try:
        declared = load_transitions()
    except TransitionError as exc:
        return [_issue('transitions', ERROR, '<platform>', 'transitions', str(exc),
                       '修正 meta/schemas/*.yaml 的 transitions 声明')]

    documents = _schema_documents()
    issues: List[Dict[str, str]] = []

    # from / to 必须是 status 枚举内的值（spec §5.2）
    status_values = _status_enum_values(documents)
    field_ids = _field_ids(documents)
    from meta.core.effects_loader import declared_names as effect_names

    try:
        allowed_effects = effect_names()
    except Exception as exc:  # noqa: BLE001 - 配置损坏按声明期错误报出
        return [_issue('transitions', ERROR, '<platform>', 'effects',
                       'effects.yaml 加载失败: {0}'.format(exc),
                       '修正 meta/config/effects.yaml')]

    for object_id, transitions in sorted(declared.items()):
        for problem in validate_schema(
                object_id, transitions, status_values.get(object_id),
                field_ids=field_ids.get(object_id),
                effect_names=allowed_effects):
            issues.append(_issue(
                'transitions', ERROR, object_id, 'enum', problem,
                '状态值 / extra_fields / gate / validations / determinations / effects 必须与声明一致'))
        # [P4-4 T8] 宽限期内的旧状态仍接受，但必须可见（到期后 validate_schema 报 ERROR）
        for notice in deprecation_notices(transitions):
            issues.append(_issue(
                'transitions', WARN, object_id, 'deprecated_from', notice,
                '在 deprecated_until 前完成在途数据迁移并移除旧 from 状态'))

    backlog: List[str] = []
    backlog_edges = 0

    for entry in _state_transition_rules(documents):
        object_id = entry['object']
        rules = entry['rules']
        transitions = declared.get(object_id) or []
        if not transitions:
            backlog.append(object_id)
            backlog_edges += sum(len(r.get('from_states') or []) or 1 for r in rules)
            continue
        for rule in rules:
            missing = _missing_edges(rule, transitions, object_id)
            if missing:
                issues.append(_issue(
                    'transitions', ERROR, object_id, str(rule.get('id') or '?'),
                    'state_transition 无法由顶层 transitions 派生: {0}'.format(
                        '; '.join(missing)),
                    '在 YAML 顶层补齐 transitions（动作级单一真源）'))

        # [P4-5c] 多变体动作各变体目标不同时，rules 不得写 to_state（单值无法表达）
        multi: Dict[str, set] = {}
        for transition in transitions:
            if transition.applies_when:
                multi.setdefault(transition.action, set()).add(transition.to_state)
        multi = {action: targets for action, targets in multi.items()
                 if len(targets) > 1}
        if multi:
            for rule in rules:
                if not rule.get('to_state'):
                    continue
                action_ref = str(rule.get('action_ref') or '')
                verb = (action_ref.split(':')[-1] if action_ref
                        else str(rule.get('id') or ''))
                if verb in multi:
                    issues.append(_issue(
                        'transitions', ERROR, object_id, str(rule.get('id') or '?'),
                        '动作 {0} 存在多变体（目标 {1}），rules 不得声明 to_state'.format(
                            verb, '/'.join(sorted(multi[verb]))),
                        '删除 rule.to_state；UI 目标由 applies_when 变体决定'))

    if backlog:
        issues.append(_issue(
            'transitions', ERROR, '<platform>', 'backlog',
            '{0} 个对象 / 约 {1} 条边尚未迁到顶层 transitions'.format(
                len(backlog), backlog_edges),
            '按对象逐步迁移；迁移后 rules 降为派生（spec §14）'))
    return issues


def _document_status_values(data: Dict[str, Any]) -> List[str]:
    """返回单个对象 status 字段的枚举值。"""
    for field in data.get('fields') or []:
        if isinstance(field, dict) and field.get('id') == 'status':
            return [
                str(item.get('value'))
                for item in (field.get('enum_values') or [])
                if isinstance(item, dict) and item.get('value') not in (None, '')
            ]
    return []


def _transition_flows(data: Dict[str, Any]) -> List[tuple]:
    """返回对象 transitions 声明的 (from, to) 边列表。"""
    flows: List[tuple] = []
    for item in data.get('transitions') or []:
        if not isinstance(item, dict):
            continue
        raw_from = item.get('from')
        sources = raw_from if isinstance(raw_from, (list, tuple)) else [raw_from]
        for source in sources:
            if source not in (None, ''):
                flows.append((str(source), str(item.get('to'))))
    return flows


def collect_taxonomy() -> List[Dict[str, str]]:
    """[P4-3 G6] BO 类型模型约束（规则唯一来源：meta/config/bo_capabilities.yaml）。

    校验项：
      · 类型配置本身合法（未知能力列 / 未知约束键在加载期报错）；
      · 每个对象必须显式分类，且 category 在能力矩阵内；
      · 类型声明的约束（append-only / 行对象禁状态机 / 主数据两态 /
        配置发布流 / 单据规则需 document + transitions）。
    """
    from meta.core.bo_capabilities import (
        CapabilityConfigError, type_for_category, validate_config)

    problems = validate_config()
    if problems:
        return [_issue('taxonomy', ERROR, '<platform>', 'bo_capabilities', problem,
                       '修正 meta/config/bo_capabilities.yaml') for problem in problems]

    issues: List[Dict[str, str]] = []
    for data in _schema_documents():
        object_id = str(data['id'])
        category = str((data.get('semantics') or {}).get('category') or '').strip()
        try:
            type_def = type_for_category(category)
        except CapabilityConfigError as exc:
            issues.append(_issue('taxonomy', ERROR, '<platform>', 'bo_capabilities',
                                 str(exc), '修正 meta/config/bo_capabilities.yaml'))
            return issues

        if type_def is None:
            issues.append(_issue(
                'taxonomy', ERROR, object_id, 'category',
                '缺少或未知 semantics.category: {0!r}'.format(category),
                '在对象 YAML 声明 semantics.category，并在能力矩阵登记该取值'))
            continue

        transitions = [item for item in (data.get('transitions') or [])
                       if isinstance(item, dict)]
        if type_def.flag('forbid_transitions'):
            if transitions:
                issues.append(_issue(
                    'taxonomy', ERROR, object_id, 'transitions',
                    '{0} 类型禁止声明 transitions（只追加 / 随头）'.format(type_def.label),
                    '删除 transitions，改由反向记录或头对象驱动'))
            # [B13 2026-12-15] 禁止 transitions 的对象同样不得用 state_transition 规则绕过
            bad_rules = [
                rule for rule in (data.get('rules') or [])
                if isinstance(rule, dict)
                and str(rule.get('type') or rule.get('rule_type') or '').lower()
                == 'state_transition'
                and str(rule.get('state_field') or 'status') == 'status'
            ]
            if bad_rules:
                issues.append(_issue(
                    'taxonomy', ERROR, object_id, 'rules.state_transition',
                    '{0} 类型禁止 state_transition 规则'.format(type_def.label),
                    '删除 state_transition 规则，改由反向记录或头对象驱动'))

        if type_def.flag('forbid_action_runtime') and data.get('action_runtime'):
            issues.append(_issue(
                'taxonomy', ERROR, object_id, 'action_runtime',
                '{0} 类型禁止独立动作'.format(type_def.label),
                '把动作挂到单据头对象'))

        allowed_states = type_def.constraints.get('allowed_status_values')
        if allowed_states:
            declared_states = set(_document_status_values(data))
            extra = sorted(declared_states - {str(item) for item in allowed_states})
            if extra:
                issues.append(_issue(
                    'taxonomy', ERROR, object_id, 'status_enum',
                    '{0} 状态只允许 {1}，出现 {2}'.format(
                        type_def.label,
                        '/'.join(str(item) for item in allowed_states),
                        ', '.join(extra)),
                    '停用不删除；主数据状态回到 active/inactive 两态'))

        allowed_flows = type_def.constraints.get('allowed_flows')
        if allowed_flows:
            allowed = {(str(item[0]), str(item[1])) for item in allowed_flows}
            illegal = sorted({flow for flow in _transition_flows(data)
                              if flow not in allowed})
            if illegal:
                issues.append(_issue(
                    'taxonomy', ERROR, object_id, 'allowed_flows',
                    '{0} 状态迁移只允许 {1}，出现 {2}'.format(
                        type_def.label,
                        ', '.join('{0}→{1}'.format(*item) for item in sorted(allowed)),
                        ', '.join('{0}→{1}'.format(*item) for item in illegal)),
                    '按发布流声明 transitions；其余迁移改为新版本记录'))

        required_effects = type_def.constraints.get('required_effects') or []
        for transition in transitions:
            effects = {str(item) for item in (transition.get('effects') or [])}
            missing = [effect for effect in required_effects if effect not in effects]
            if missing:
                issues.append(_issue(
                    'taxonomy', ERROR, object_id,
                    'transitions.{0}.effects'.format(transition.get('action') or '?'),
                    '{0} 迁移必须声明 effects: {1}'.format(
                        type_def.label, ', '.join(missing)),
                    '补 effects 声明，保证发布事件可被消费'))

        if type_def.flag('rules_require_document'):
            rules = [rule for rule in (data.get('rules') or [])
                     if isinstance(rule, dict)
                     and str(rule.get('type') or rule.get('rule_type') or '').lower()
                     == 'state_transition'
                     and str(rule.get('state_field') or 'status') == 'status']
            state_field = (data.get('document') or {}).get('state_field')
            if rules and not (state_field and transitions):
                issues.append(_issue(
                    'taxonomy', ERROR, object_id, 'document',
                    '声明了 state_transition 规则，但缺少 document.state_field 或 transitions',
                    '补齐 document 六件套与顶层 transitions（单一真源）'))
    return issues


def collect_error_codes() -> List[Dict[str, str]]:
    """[P4-3 G6][P7-B5] 错误码必须全覆盖：meta/services + meta/api + meta/core。"""
    from meta.core.error_mapping import collect_service_codes, missing_codes

    base = Path(__file__).resolve().parents[1]
    found: Dict[str, List[str]] = {}
    for sub in ERROR_CODE_DIRS:
        for code, locations in collect_service_codes(base / sub).items():
            found.setdefault(code, []).extend(locations)
    issues: List[Dict[str, str]] = []
    for code in sorted(missing_codes(found)):
        locations = ', '.join(found[code][:2])
        issues.append(_issue(
            'errors', ERROR, '<platform>', code,
            '错误码未登记 HTTP 映射: {0}'.format(locations),
            '在 meta/core/error_mapping.KNOWN_HTTP_STATUS 登记状态码'))
    return issues


def _parse_module(path: Path) -> Optional[ast.Module]:
    try:
        return ast.parse(path.read_text(encoding='utf-8'))
    except (OSError, SyntaxError, UnicodeDecodeError):
        return None


def _func_name(call: ast.Call) -> str:
    func = call.func
    if isinstance(func, ast.Attribute):
        return func.attr
    if isinstance(func, ast.Name):
        return func.id
    return ''


def _in_function(node: ast.AST, parents: Dict[ast.AST, ast.AST]) -> bool:
    """节点是否位于函数/方法体内（运行期求值），而非模块级/类体常量（导入期求值）。"""
    parent = parents.get(node)
    while parent is not None:
        if isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return True
        if isinstance(parent, ast.ClassDef):
            return False
        parent = parents.get(parent)
    return False


def _repo_receivers(tree: ast.Module) -> set:
    """收集 `name = MetaRepository(...)` 形式的接收者变量名。"""
    names = set()
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Assign, ast.AnnAssign)):
            continue
        value = node.value
        if not isinstance(value, ast.Call):
            continue
        func = value.func
        callee = (func.attr if isinstance(func, ast.Attribute)
                  else getattr(func, 'id', ''))
        if callee != 'MetaRepository':
            continue
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        names.update(target.id for target in targets
                     if isinstance(target, ast.Name))
    return names


def _is_repo_call(call: ast.Call, receivers: set) -> bool:
    func = call.func
    if not isinstance(func, ast.Attribute):
        return False
    owner = func.value
    if isinstance(owner, ast.Call):
        inner = owner.func
        callee = (inner.attr if isinstance(inner, ast.Attribute)
                  else getattr(inner, 'id', ''))
        return callee == 'MetaRepository'
    if isinstance(owner, ast.Name):
        return owner.id in receivers
    return False


def _audit_disabled(call: ast.Call) -> bool:
    for keyword in call.keywords:
        if keyword.arg == 'audit':
            return (isinstance(keyword.value, ast.Constant)
                    and keyword.value.value is False)
    return False


def collect_repo_audit(root: Optional[Path] = None) -> List[Dict[str, str]]:
    """[P4-6 R10] 迁移/种子脚本经仓储写业务表必须显式 audit=False。"""
    base = Path(root) if root else Path(__file__).resolve().parents[1]
    issues: List[Dict[str, str]] = []
    for dirname in MIGRATION_DIRS:
        for path in sorted((base / dirname).glob('*.py')):
            tree = _parse_module(path)
            if tree is None:
                continue
            receivers = _repo_receivers(tree)
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                if _func_name(node) not in ('insert', 'update_allowed'):
                    continue
                if not _is_repo_call(node, receivers):
                    continue
                if _audit_disabled(node):
                    continue
                issues.append(_issue(
                    'repo_audit', ERROR, path.stem, _func_name(node),
                    '迁移/种子脚本经仓储写业务表必须显式 audit=False',
                    '改为 ...insert(values, audit=False) / '
                    'update_allowed(..., audit=False)'))
    return issues


def _raw_tables(func) -> set:
    tables = set()
    for node in ast.walk(func):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            tables.update(_SQL_INSERT.findall(node.value))
            tables.update(_SQL_UPDATE.findall(node.value))
    return tables


def collect_raw_sql(root: Optional[Path] = None) -> List[Dict[str, str]]:
    """[P4-6 §12.7.1] 服务方法直写 INSERT/UPDATE 且未走平台写入入口。

    命中项写入基线后降级为 WARN；基线外的**新增**直写仍按 ERROR 阻断，
    保证清单只减不增。
    """
    base = Path(root) if root else Path(__file__).resolve().parents[1]
    issues: List[Dict[str, str]] = []
    for path in sorted((base / SERVICE_DIRNAME).glob('*.py')):
        if path.name in RAW_SQL_SKIP_FILES:
            continue
        tree = _parse_module(path)
        if tree is None:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            called = {_func_name(call) for call in ast.walk(node)
                      if isinstance(call, ast.Call)}
            if called & AUDIT_AWARE_CALLS:
                continue
            tables = _raw_tables(node)
            if not tables:
                continue
            issues.append(_issue(
                'raw_sql', ERROR, path.stem, node.name,
                '直写 SQL 未经平台层：{0}'.format(', '.join(sorted(tables))),
                '改走 MetaRepository / apply_state；'
                '派生回写需在 audit.update.exclude 声明'))
    return issues


def collect_raw_write(root: Optional[Path] = None) -> List[Dict[str, str]]:
    """[G-E] 应用层不得自带时间 / 取号函数，也不得手写单据状态 UPDATE。

    时间源唯一实现是 `meta.core.coercion`（now_str / now_iso / today_str），
    服务里再定义一份即视为样板回潮。
    存量命中进 `platform_baseline.json`（WARN）；**新增**文件或新增条目
    不命中基线，按 ERROR 阻断，保证「新 BO 不重新长出样板」。
    """
    base = Path(root) if root else Path(__file__).resolve().parents[1]
    issues: List[Dict[str, str]] = []
    for path in sorted((base / SERVICE_DIRNAME).glob('*.py')):
        if path.name in RAW_WRITE_SKIP_FILES:
            continue
        tree = _parse_module(path)
        if tree is None:
            continue

        for node in tree.body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if node.name in TIME_HELPERS:
                issues.append(_issue(
                    'raw_write', ERROR, path.stem, node.name,
                    '服务自带时间函数 {0}'.format(node.name),
                    '删除本文件 {0}，改用 meta.core.coercion.{1}（或 MetaRepository.now()）'
                    .format(node.name, TIME_HELPERS[node.name])))
            elif node.name == '_inserted_id':
                issues.append(_issue(
                    'raw_write', ERROR, path.stem, node.name,
                    '服务自带取号函数 _inserted_id',
                    '改用 MetaRepository.insert(...) 返回的主键'))

        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for literal in ast.walk(node):
                if not isinstance(literal, ast.Constant):
                    continue
                if not isinstance(literal.value, str):
                    continue
                matched = _SQL_STATUS_SET.search(literal.value)
                if not matched:
                    continue
                if matched.group(1).lower() in NON_DOCUMENT_STATUS_TABLES:
                    continue
                issues.append(_issue(
                    'raw_write', ERROR, path.stem, node.name,
                    '手写单据状态 UPDATE（绕过 apply_state）：{0}'.format(
                        matched.group(1)),
                    '改用 apply_state(...)；派生回写须在 audit.update.exclude 声明'))
                break
    return issues


def _issue_key(issue: Dict[str, str]) -> str:
    return '{0}|{1}|{2}'.format(issue['mechanism'], issue['bo'], issue['item'])


def load_baseline(path: Optional[Path] = None) -> List[str]:
    """读取存量基线（缺失 = 空基线）。"""
    target = Path(path) if path else BASELINE_PATH
    if not target.exists():
        return []
    try:
        data = json.loads(target.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return []
    entries = data.get('entries') if isinstance(data, dict) else data
    return [str(item) for item in entries or []]


def save_baseline(issues: Iterable[Dict[str, str]],
                  path: Optional[Path] = None) -> Path:
    """把当前 ERROR 写入基线（只允许减少，不允许新增未登记项）。"""
    target = Path(path) if path else BASELINE_PATH
    entries = sorted({_issue_key(issue) for issue in issues
                      if issue['level'] == ERROR})
    payload = {
        'version': 1,
        'description': '平台静态检查存量问题基线（P4-3 起）；新增问题不得加入本文件',
        'entries': entries,
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + '\n',
                      encoding='utf-8')
    return target


def _apply_baseline(issues: List[Dict[str, str]],
                    baseline: Optional[Iterable[str]] = None
                    ) -> List[Dict[str, str]]:
    """基线内的 ERROR 降级为 WARN（并标注存量），其余保持不变。"""
    known = set(baseline if baseline is not None else load_baseline())
    if not known:
        return issues
    result: List[Dict[str, str]] = []
    for issue in issues:
        if issue['level'] == ERROR and _issue_key(issue) in known:
            downgraded = dict(issue)
            downgraded['level'] = WARN
            downgraded['message'] = issue['message'] + '（存量，基线豁免）'
            result.append(downgraded)
        else:
            result.append(issue)
    return result


def collect_table_const(root: Optional[Path] = None) -> List[Dict[str, str]]:
    """[P1 2026-11-24] 服务层不得再新增表名字面量（单一事实：YAML `table_name`）。

    存量 300+ 条进 `platform_baseline.json`（WARN）；新增条目按 ERROR 阻断。
    例外：未建模为 BO 的物理表（如流水表）需在代码注释说明，并登记基线。
    """
    base = Path(root) if root else Path(__file__).resolve().parents[1]
    issues: List[Dict[str, str]] = []
    for path in sorted((base / SERVICE_DIRNAME).glob('*.py')):
        tree = _parse_module(path)
        if tree is None:
            continue
        for node in tree.body:
            if not isinstance(node, ast.Assign) or len(node.targets) != 1:
                continue
            target = node.targets[0]
            if not isinstance(target, ast.Name) or not target.id.endswith('_TABLE'):
                continue
            value = node.value
            if not (isinstance(value, ast.Constant)
                    and isinstance(value.value, str) and value.value.strip()):
                continue
            issues.append(_issue(
                'table_const', ERROR, path.stem, target.id,
                '表名字面量 {0} = {1!r}（第二真源）'.format(target.id, value.value),
                '改用 MetadataResolver.get_table_name(<object_id>) 或声明 table_name'))
    return issues


def _is_datetime_now_call(node) -> bool:
    """`datetime.now()`（无参无关键字）。"""
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr == 'now' and not node.args and not node.keywords
            and isinstance(node.func.value, ast.Name) and node.func.value.id == 'datetime')


def _is_date_today_call(node) -> bool:
    """`date.today()` 及模块形式 `datetime.date.today()`。"""
    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr == 'today' and not node.args and not node.keywords):
        return False
    owner = node.func.value
    if isinstance(owner, ast.Name):
        return owner.id == 'date'
    return (isinstance(owner, ast.Attribute) and owner.attr == 'date'
            and isinstance(owner.value, ast.Name) and owner.value.id == 'datetime')


def _inline_time_target(node):
    """识别与 coercion 完全等价的内联时间表达式，返回应收敛到的函数名。"""
    if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
        return None
    if node.func.attr == 'strftime' and len(node.args) == 1 and not node.keywords \
            and isinstance(node.args[0], ast.Constant):
        fmt = node.args[0].value
        if fmt == INLINE_TIME_NOW_FORMAT and _is_datetime_now_call(node.func.value):
            return 'now_str'
        if fmt == INLINE_TIME_DATE_FORMAT and _is_date_today_call(node.func.value):
            return 'today_str'
        return None
    if node.func.attr == 'isoformat' and not node.args and len(node.keywords) == 1 \
            and node.keywords[0].arg == 'timespec' \
            and isinstance(node.keywords[0].value, ast.Constant) \
            and node.keywords[0].value.value == 'seconds' \
            and _is_datetime_now_call(node.func.value):
        return 'now_iso'
    return None


def collect_inline_time(root: Optional[Path] = None) -> List[Dict[str, str]]:
    """[P2 2026-12-12] 内联时间格式表达式回潮闸门。

    时间源唯一实现在 `meta.core.coercion`；业务 / 平台层不得再手写
    `datetime.now().strftime('%Y-%m-%d %H:%M:%S')`、`date.today().strftime('%Y-%m-%d')`、
    `datetime.now().isoformat(timespec='seconds')` 这三种与之一一对应的写法。
    其它格式（微秒 ISO、`%Y%m%d` 等）语义不同，不在本闸门判定范围。
    """
    base = Path(root) if root is not None else Path(__file__).resolve().parents[1]
    issues: List[Dict[str, str]] = []
    for dirname in INLINE_TIME_DIRS:
        for path in sorted((base / dirname).rglob('*.py')):
            if '__pycache__' in path.parts or 'tests' in path.parts:
                continue
            if path.name == 'coercion.py' and path.parent.name == 'core':
                continue  # 唯一实现自身
            tree = _parse_module(path)
            if tree is None:
                continue
            for node in ast.walk(tree):
                target = _inline_time_target(node)
                if target is None:
                    continue
                issues.append(_issue(
                    'inline_time', ERROR, path.stem,
                    '{0}@L{1}'.format(target, node.lineno),
                    '内联时间格式表达式（时间源第二真源）',
                    '改用 meta.core.coercion.{0}()'.format(target)))
    return issues


def _func_body_fingerprint(node) -> str:
    """函数体指纹：形参名归一为占位符、去文档字符串，用于识别逐字复制。"""
    args = node.args
    params = [a.arg for a in args.posonlyargs + args.args + args.kwonlyargs]
    if args.vararg:
        params.append(args.vararg.arg)
    if args.kwarg:
        params.append(args.kwarg.arg)
    index = {name: '__p{0}__'.format(i) for i, name in enumerate(params)}
    body = [
        stmt for stmt in node.body
        if not (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant)
                and isinstance(stmt.value.value, str))
    ]
    clone = ast.Module(body=copy.deepcopy(body), type_ignores=[])
    for item in ast.walk(clone):
        if isinstance(item, ast.Name) and item.id in index:
            item.id = index[item.id]
    return ast.dump(clone, annotate_fields=True, include_attributes=False)


def collect_value_copy(root: Optional[Path] = None) -> List[Dict[str, str]]:
    """[P3 2026-12-12] 值归一私有副本回潮闸门。

    判定口径：模块级私有函数（`_` 开头）的函数体与 `meta.core.coercion` 中
    `as_json` / `as_datetime` 的实现**逐字同体**（形参名归一后比对）。
    多一个分支、异常类型不同的近似副本语义可能不同，不在本闸门判定范围。
    """
    base = Path(root) if root is not None else Path(__file__).resolve().parents[1]
    coercion_tree = _parse_module(base / 'core' / 'coercion.py')
    if coercion_tree is None:
        return []

    refs: Dict[str, str] = {}
    for node in coercion_tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in VALUE_COPY_SYMBOLS \
                and len(node.body) >= VALUE_COPY_MIN_STMTS:
            refs[_func_body_fingerprint(node)] = node.name

    issues: List[Dict[str, str]] = []
    for dirname in VALUE_COPY_DIRS:
        for path in sorted((base / dirname).rglob('*.py')):
            if '__pycache__' in path.parts or 'tests' in path.parts:
                continue
            if path.name == 'coercion.py' and path.parent.name == 'core':
                continue  # 唯一实现自身
            tree = _parse_module(path)
            if tree is None:
                continue
            for node in tree.body:
                if not isinstance(node, ast.FunctionDef) \
                        or not node.name.startswith('_') \
                        or len(node.body) < VALUE_COPY_MIN_STMTS:
                    continue
                target = refs.get(_func_body_fingerprint(node))
                if target is None:
                    continue
                issues.append(_issue(
                    'value_copy', ERROR, path.stem,
                    '{0}@L{1}'.format(node.name, node.lineno),
                    '与 {0}.{1} 逐字同体的私有副本（值归一第二真源）'.format(
                        VALUE_COPY_MODULE, target),
                    '删除副本，改用 {0}.{1}()'.format(VALUE_COPY_MODULE, target)))
    return issues


def _swallowed_number_return(stmt) -> bool:
    """`return 0 / None / _ZERO` 这类「非法值静默归零」的收尾语句。"""
    if not isinstance(stmt, ast.Return) or stmt.value is None:
        return False
    value = stmt.value
    if isinstance(value, ast.Constant) and value.value is None:
        return True
    if isinstance(value, ast.Call) and _func_name(value) == 'Decimal' and value.args:
        arg = value.args[0]
        return isinstance(arg, ast.Constant) and arg.value in (0, '0')
    return isinstance(value, ast.Name) and value.id.endswith('ZERO')


def collect_decimal_copy(root: Optional[Path] = None) -> List[Dict[str, str]]:
    """[P2 2026-12-12] 数值归一私有副本闸门。

    判定口径：`meta/{core,services}` 内 `_` 开头的函数，若存在一段
    `try: ... Decimal(...) ... except ...: return 0 / None / _ZERO`
    （即转换失败静默归零）的归一实现，视为 `coercion.as_decimal` 的第二真源。
    只判「吞掉非法值」形态：转换失败即抛业务错误的守卫不属于本闸门
    （错误信封由 P4 单独收敛）。

    存量条目在 `DECIMAL_COPY_ALLOWLIST`，迁移后须删除；基线外新增即 ERROR。
    """
    base = Path(root) if root is not None else Path(__file__).resolve().parents[1]
    issues: List[Dict[str, str]] = []
    for dirname in DECIMAL_COPY_DIRS:
        for path in sorted((base / dirname).rglob('*.py')):
            if '__pycache__' in path.parts or 'tests' in path.parts:
                continue
            rel = path.relative_to(base).as_posix()
            tree = _parse_module(path)
            if tree is None:
                continue
            for node in ast.walk(tree):
                if not isinstance(node, ast.FunctionDef) or not node.name.startswith('_'):
                    continue
                if '{0}:{1}'.format(rel, node.name) in DECIMAL_COPY_ALLOWLIST:
                    continue
                for inner in ast.walk(node):
                    if not isinstance(inner, ast.Try):
                        continue
                    converts = any(
                        isinstance(call, ast.Call) and _func_name(call) == 'Decimal'
                        for stmt in inner.body for call in ast.walk(stmt))
                    swallows = any(
                        handler.body
                        and _swallowed_number_return(handler.body[-1])
                        for handler in inner.handlers)
                    if converts and swallows:
                        issues.append(_issue(
                            'decimal_copy', ERROR, rel,
                            '{0}@L{1}'.format(node.name, node.lineno),
                            '私有数值归一实现（Decimal 转换失败即吞掉）',
                            '改用 {0}(value, default)'.format(DECIMAL_COPY_REFERENCE)))
                        break
    return issues


def _imports_invalid_operation(tree) -> bool:
    """模块是否 `from decimal import ... InvalidOperation` 或 `import decimal`。"""
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if any(alias.name == 'InvalidOperation' for alias in node.names):
                return True
        elif isinstance(node, ast.Import):
            if any(alias.name == 'decimal' for alias in node.names):
                return True
    return False


def _is_invalid_operation(node) -> bool:
    """异常类型节点是否指向 InvalidOperation（裸名 / 属性 / 元组成员）。"""
    if isinstance(node, ast.Name):
        return node.id == 'InvalidOperation'
    if isinstance(node, ast.Attribute):
        return node.attr == 'InvalidOperation'
    if isinstance(node, ast.Tuple):
        return any(_is_invalid_operation(elt) for elt in node.elts)
    return False


def _handler_raises_domain(handler) -> bool:
    """except 分支内是否有 `raise XxxError(...)`（构造式抛出，非裸重抛）。"""
    for stmt in ast.walk(handler):
        if isinstance(stmt, ast.Raise) and isinstance(stmt.exc, ast.Call):
            return True
    return False


def _is_decimal_parse_call(call) -> bool:
    """`Decimal(<非常量>)` 才算解析入参；`Decimal(0)` 之类常量构造不判定。"""
    return (isinstance(call, ast.Call) and _func_name(call) == 'Decimal'
            and bool(call.args) and not isinstance(call.args[0], ast.Constant))


def _try_body_has_decimal(node) -> bool:
    return any(_is_decimal_parse_call(call)
               for stmt in node.body for call in ast.walk(stmt))


def _own_decimal_parse(node, invalid_operation_imported: bool = False) -> bool:
    """函数内存在私有「解析 → 抛错」实现。

    形态 A（P4）：`try: ... return Decimal(...)` 且 except 分支 raise。
    形态 B（P5）：同一 try 体内出现 `Decimal(...)`，且 except 分支
      ① 捕获 InvalidOperation 后 raise，或 ② 直接 `raise <DomainError>(...)`。
      形态 B 仅在模块 import 了 InvalidOperation / decimal 时启用（抑制误报）。
    """
    for inner in ast.walk(node):
        if not isinstance(inner, ast.Try) or not inner.body:
            continue
        last = inner.body[-1]
        if (isinstance(last, ast.Return)
                and isinstance(last.value, ast.Call)
                and _func_name(last.value) == 'Decimal'
                and any(any(isinstance(stmt, ast.Raise) for stmt in ast.walk(handler))
                        for handler in inner.handlers)):
            return True
        if not invalid_operation_imported or not _try_body_has_decimal(inner):
            continue
        for handler in inner.handlers:
            if _is_invalid_operation(handler.type) and any(
                    isinstance(stmt, ast.Raise) for stmt in ast.walk(handler)):
                return True
            if _handler_raises_domain(handler):
                return True
    return False


def collect_numeric_guard(root: Optional[Path] = None) -> List[Dict[str, str]]:
    """[P4 2026-12-12] 数值解析分支闸门。

    判定：`meta/{core,services}` 内函数存在 `try: ... return Decimal(...)`
    且 except 分支 raise，即自建了一套「解析失败 → 抛错」实现。这类函数
    抛出的错误往往没带登记码，出口只能回落 500，绕过了域错误信封。
    唯一实现 = `meta.core.guard_support.as_decimal_or_raise`（参考实现自身不判定）。
    [P5] 形态 B：同 try 体内 `Decimal(...)` + except 捕获 InvalidOperation 后 raise，
    或 except 内直接 `raise <DomainError>(...)`（仅模块 import 了 InvalidOperation 时启用）。
    保留项在 `NUMERIC_GUARD_ALLOWLIST`（判定口径不同，迁移会改变既有语义）。
    """
    base = Path(root) if root is not None else Path(__file__).resolve().parents[1]
    issues: List[Dict[str, str]] = []
    for dirname in NUMERIC_GUARD_DIRS:
        for path in sorted((base / dirname).rglob('*.py')):
            if '__pycache__' in path.parts or 'tests' in path.parts:
                continue
            rel = path.relative_to(base).as_posix()
            if rel in NUMERIC_GUARD_SKIP_FILES:
                continue
            tree = _parse_module(path)
            if tree is None:
                continue
            invalid_operation_imported = _imports_invalid_operation(tree)
            for node in ast.walk(tree):
                if not isinstance(node, ast.FunctionDef):
                    continue
                if '{0}:{1}'.format(rel, node.name) in NUMERIC_GUARD_ALLOWLIST:
                    continue
                if not _own_decimal_parse(node, invalid_operation_imported):
                    continue
                issues.append(_issue(
                    'numeric_guard', ERROR, rel,
                    '{0}@L{1}'.format(node.name, node.lineno),
                    '私有数值解析分支（Decimal 解析失败后自建 raise）',
                    '改用 {0}(value, error_cls=...)，错误码才能被出口登记'.format(
                        NUMERIC_GUARD_REFERENCE)))
    return issues


def _function_body(node) -> List[ast.stmt]:
    """去掉 docstring 后的语句列表（判断「一行包装」用）。"""
    body = list(node.body)
    if body and isinstance(body[0], ast.Expr) \
            and isinstance(body[0].value, ast.Constant) \
            and isinstance(body[0].value.value, str):
        return body[1:]
    return body


def _calls_any(node, names) -> bool:
    """函数体内是否出现 `names` 中的调用（按名字匹配，不限接收者）。"""
    for item in ast.walk(node):
        if isinstance(item, ast.Call) and _func_name(item) in names:
            return True
    return False


def _is_same_name(node, want: str) -> bool:
    return isinstance(node, ast.Name) and node.id == want


def _is_table_name_wrapper(node) -> bool:
    """是否为「表名解析」的通用私有别名（entity / fallback 两个参数原样透传）。

    形态 A：`return MetadataResolver.table_name(entity, fallback)`（纯别名）
    形态 B：`return get_table_name(entity) or fallback`
    只有 1 个参数（`_table()` / `_get_table_name_for_bo(bo)`）的定点包装不判定：
    它们不是通用副本，改造成本高、收益低。
    """
    params = [arg.arg for arg in node.args.args]
    if len(params) < 2:
        return False
    body = [stmt for stmt in _function_body(node)
            if not isinstance(stmt, (ast.Import, ast.ImportFrom))]
    if len(body) != 1 or not isinstance(body[0], ast.Return):
        return False
    value = body[0].value
    if isinstance(value, ast.Call) and _func_name(value) == 'table_name' \
            and len(value.args) >= 2:
        return (_is_same_name(value.args[0], params[0])
                and _is_same_name(value.args[1], params[1]))
    if not isinstance(value, ast.BoolOp) or not isinstance(value.op, ast.Or):
        return False
    head = value.values[0]
    if not (isinstance(head, ast.Call) and _func_name(head) == 'get_table_name'
            and head.args):
        return False
    return (_is_same_name(head.args[0], params[0])
            and _is_same_name(value.values[-1], params[1]))


def collect_table_name_copy(root: Optional[Path] = None) -> List[Dict[str, str]]:
    """[P6 2026-12-12] 表名解析私有副本闸门。

    服务层出现 `def _table_name(entity, fallback): return get_table_name(entity) or fallback`
    即判为副本；唯一实现 `TABLE_NAME_COPY_REFERENCE`。
    签名不同（如 `_resolve_table_name(bo_id)` 走维度解析）不判定。
    """
    base = Path(root) if root is not None else Path(__file__).resolve().parents[1]
    issues: List[Dict[str, str]] = []
    for dirname in TABLE_NAME_COPY_DIRS:
        for path in sorted((base / dirname).rglob('*.py')):
            if '__pycache__' in path.parts or 'tests' in path.parts:
                continue
            rel = path.relative_to(base).as_posix()
            tree = _parse_module(path)
            if tree is None:
                continue
            for node in ast.walk(tree):
                if not isinstance(node, ast.FunctionDef):
                    continue
                if not _is_table_name_wrapper(node):
                    continue
                if '{0}:{1}'.format(rel, node.name) in TABLE_NAME_COPY_ALLOWLIST:
                    continue
                issues.append(_issue(
                    'table_name_copy', ERROR, rel,
                    '{0}@L{1}'.format(node.name, node.lineno),
                    '表名解析私有副本（`get_table_name(...) or fallback`）',
                    '改用 {0}(<entity>, <fallback>)，副本删除'.format(
                        TABLE_NAME_COPY_REFERENCE)))
    return issues


def collect_tenant_scope_copy(root: Optional[Path] = None) -> List[Dict[str, str]]:
    """[P6 2026-12-12] 租户谓词私有副本闸门。

    服务层出现「只包装守卫」的 `_tenant_scope*`（体内直接调用 `apply_tenant_scope`
    / `tenant_condition`，且不执行 SQL）即判为副本；唯一实现见
    `TENANT_SCOPE_COPY_REFERENCE`。自拼 WHERE / INSERT 列、守卫与查询合一的
    变体不在判定范围（L0 无对应原语，P7 收口）。
    """
    base = Path(root) if root is not None else Path(__file__).resolve().parents[1]
    issues: List[Dict[str, str]] = []
    for dirname in TENANT_SCOPE_COPY_DIRS:
        for path in sorted((base / dirname).rglob('*.py')):
            if '__pycache__' in path.parts or 'tests' in path.parts:
                continue
            rel = path.relative_to(base).as_posix()
            tree = _parse_module(path)
            if tree is None:
                continue
            for node in ast.walk(tree):
                if not isinstance(node, ast.FunctionDef):
                    continue
                if not (node.name == '_tenant_scope'
                        or node.name.startswith('_tenant_scoped')):
                    continue
                body = _function_body(node)
                if not body:
                    continue
                if not _calls_any(node, TENANT_SCOPE_COPY_CALLS):
                    continue
                if _calls_any(node, TENANT_SCOPE_EXECUTE_CALLS):
                    continue
                if '{0}:{1}'.format(rel, node.name) in TENANT_SCOPE_COPY_ALLOWLIST:
                    continue
                issues.append(_issue(
                    'tenant_scope_copy', ERROR, rel,
                    '{0}@L{1}'.format(node.name, node.lineno),
                    '租户谓词私有副本（各写一份 tenant_id 拼接）',
                    '直接调用 {0}，副本删除'.format(TENANT_SCOPE_COPY_REFERENCE)))
    return issues


def collect_tenant_scope_dual(root: Optional[Path] = None) -> List[Dict[str, str]]:
    """[P7 2026-12-12] 租户判定双口径闸门。

    守卫模块内不得再引用 `TENANT_SCOPED_TABLES`（未登记=不筛的 fail-open 口径），
    `apply_tenant_scope` / `tenant_condition` 必须走 `tenancy.is_tenant_scoped`
    （反向默认，未登记=筛）。判定源只允许一套，否则生成器漂移时 raw SQL 静默跨租户。
    """
    base = Path(root) if root is not None else Path(__file__).resolve().parents[1]
    path = base / TENANT_DUAL_GUARD_REL
    tree = _parse_module(path)
    if tree is None:
        return []
    rel = TENANT_DUAL_GUARD_REL
    issues: List[Dict[str, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id in TENANT_DUAL_FORBIDDEN:
            issues.append(_issue(
                'tenant_scope_dual', ERROR, rel,
                'TENANT_SCOPED_TABLES@L{0}'.format(node.lineno),
                '守卫模块仍在引用第二套判定口径（未登记=不筛）',
                '判定源统一为 `meta.core.tenancy.is_tenant_scoped`'))
        elif isinstance(node, ast.Attribute) and node.attr in TENANT_DUAL_FORBIDDEN:
            issues.append(_issue(
                'tenant_scope_dual', ERROR, rel,
                'TENANT_SCOPED_TABLES@L{0}'.format(node.lineno),
                '守卫模块仍在引用第二套判定口径（未登记=不筛）',
                '判定源统一为 `meta.core.tenancy.is_tenant_scoped`'))
    seen = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef) or node.name not in TENANT_DUAL_FUNCS:
            continue
        seen.add(node.name)
        if _calls_any(node, TENANT_DUAL_REQUIRED_CALLS):
            continue
        issues.append(_issue(
            'tenant_scope_dual', ERROR, rel,
            '{0}@L{1}'.format(node.name, node.lineno),
            '守卫函数未使用唯一判定源（`is_tenant_scoped`）',
            '改用 `tenancy.is_tenant_scoped(<table>)` 做前置判定'))
    for name in TENANT_DUAL_FUNCS:
        if name in seen:
            continue
        issues.append(_issue(
            'tenant_scope_dual', ERROR, rel, name,
            '守卫函数缺失（判定源无承载点）',
            '恢复 `meta.core.tenant_sql_guard.{0}`'.format(name)))
    return issues


def _core_error_names(base: Path) -> set:
    """收集 `meta/core` 中已定义的错误类名（L0 已归属的错误类型）。"""
    names = set()
    for path in sorted((base / ERROR_IMPORT_CORE_DIRNAME).rglob('*.py')):
        if '__pycache__' in path.parts or 'tests' in path.parts:
            continue
        tree = _parse_module(path)
        if tree is None:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name.endswith('Error'):
                names.add(node.name)
    return names


def collect_error_import(root: Optional[Path] = None) -> List[Dict[str, str]]:
    """[P6 2026-12-12] 跨域错误类导入闸门。

    判定条件：错误类名在 `meta/core` 已有定义（L0 已归属），调用点却仍
    `from meta.services.<mod> import <Xxx>Error`。此类导入是「导入路径没跟着下沉」，
    改指向 `meta.core` 即消除，不需要新增能力。
    错误类尚未下沉的跨域导入（P7）不判定，避免全树误报。
    """
    base = Path(root) if root is not None else Path(__file__).resolve().parents[1]
    core_errors = _core_error_names(base)
    issues: List[Dict[str, str]] = []
    for dirname in ERROR_IMPORT_DIRS:
        for path in sorted((base / dirname).rglob('*.py')):
            if '__pycache__' in path.parts or 'tests' in path.parts:
                continue
            rel = path.relative_to(base).as_posix()
            tree = _parse_module(path)
            if tree is None:
                continue
            for node in ast.walk(tree):
                if not isinstance(node, ast.ImportFrom) or not node.module:
                    continue
                if not node.module.startswith(ERROR_IMPORT_PACKAGE_PREFIX):
                    continue
                source = node.module[len('meta.'):].replace('.', '/') + '.py'
                if rel == source:
                    continue
                for alias in node.names:
                    if not alias.name.endswith('Error'):
                        continue
                    if alias.name not in core_errors:
                        continue
                    if '{0}:{1}'.format(rel, alias.name) in ERROR_IMPORT_ALLOWLIST:
                        continue
                    issues.append(_issue(
                        'error_import', ERROR, rel,
                        '{0}->{1}@L{2}'.format(alias.name, node.module, node.lineno),
                        '错误类「{0}」已定义在 L0，仍从服务层导入'.format(alias.name),
                        '改从 `meta.core` 对应模块导入（错误类唯一归属层）'))
    return issues


def collect_table_name_fallback(root: Optional[Path] = None) -> List[Dict[str, str]]:
    """[P6 → P7-B4 2026-12-12] 表名 fallback 闸门（ERROR；导入期常量例外）。

    判定口径（P7-B4 升级）：
      · 声明存在且字面量与声明不一致 → ERROR（代码里藏着过期表名，与语法层级无关）；
      · 声明存在且字面量 == 声明（纯冗余副本）：
          - 函数/方法内（运行期求值）→ ERROR，必须改 `table_name(<entity>)` 单参；
          - 模块级/类体（导入期求值，registry 尚未加载）→ 按文件登记
            `TABLE_NAME_FALLBACK_MODULE_ALLOWLIST`，未登记 = WARN；
      · YAML 未声明 table_name（非 BO 片段）→ 登记 `TABLE_NAME_FALLBACK_ALLOWLIST`，
        未登记 = WARN。
    """
    from meta.core.metadata_resolver import MetadataResolver
    from meta.core.models import registry
    from meta.core.yaml_loader import get_yaml_schema_dir, register_from_directory

    if not getattr(registry, '_objects', None):
        # 闸门自给自足：声明源 = YAML。registry 为空时 get_table_name 全返回 None，
        # 本闸门会静默跳过所有站点（形同失效），故先注册再扫。
        register_from_directory(get_yaml_schema_dir())

    base = Path(root) if root is not None else Path(__file__).resolve().parents[1]
    issues: List[Dict[str, str]] = []
    for dirname in TABLE_NAME_FALLBACK_DIRS:
        for path in sorted((base / dirname).rglob('*.py')):
            if '__pycache__' in path.parts or 'tests' in path.parts:
                continue
            rel = path.relative_to(base).as_posix()
            tree = _parse_module(path)
            if tree is None:
                continue
            parents: Dict[ast.AST, ast.AST] = {}
            for parent in ast.walk(tree):
                for child in ast.iter_child_nodes(parent):
                    parents[child] = parent
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call) or len(node.args) < 2:
                    continue
                if _func_name(node) != 'table_name':
                    continue
                entity, literal = node.args[0], node.args[1]
                if not (isinstance(entity, ast.Constant)
                        and isinstance(entity.value, str)):
                    continue
                if not (isinstance(literal, ast.Constant)
                        and isinstance(literal.value, str)):
                    continue

                site = '{0}@L{1}'.format(rel, node.lineno)
                key = '{0}:{1}'.format(rel, entity.value)
                declared = MetadataResolver.get_table_name(entity.value)

                if not declared:
                    if key in TABLE_NAME_FALLBACK_ALLOWLIST:
                        continue
                    issues.append(_issue(
                        'table_name_fallback', WARN, rel, site,
                        'YAML 未声明 table_name（entity={0}），调用点自带兜底「{1}」'.format(
                            entity.value, literal.value),
                        '补 YAML `table_name` 声明；确属非 BO 片段则登记 '
                        'TABLE_NAME_FALLBACK_ALLOWLIST'))
                    continue

                if declared != literal.value:
                    issues.append(_issue(
                        'table_name_fallback', ERROR, rel, site,
                        '表名 fallback「{0}」与 YAML 声明「{1}」不一致（entity={2}）'.format(
                            literal.value, declared, entity.value),
                        '把调用点字面量改为声明值；声明缺失时先补 `table_name`'))
                    continue

                if _in_function(node, parents):
                    if key in TABLE_NAME_FALLBACK_ALLOWLIST:
                        continue
                    issues.append(_issue(
                        'table_name_fallback', ERROR, rel, site,
                        '声明已存在，运行期调用点仍带冗余兜底「{0}」（entity={1}）'.format(
                            literal.value, entity.value),
                        '改为 `MetadataResolver.table_name(<entity>)` 单参；'
                        '声明缺失时应 fail-fast（MetadataError）'))
                elif rel not in TABLE_NAME_FALLBACK_MODULE_ALLOWLIST:
                    issues.append(_issue(
                        'table_name_fallback', WARN, rel, site,
                        '模块级常量新增表名兜底副本（entity={0}），文件未登记'.format(
                            entity.value),
                        '登记 TABLE_NAME_FALLBACK_MODULE_ALLOWLIST，或改为从 YAML 声明派生'))
    return issues


def _tolerance_literal(node) -> Optional[str]:
    """提取容差字面量文本（支持 `1e-9` / `0.01` / `Decimal('0.005')`）。"""
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) \
            and not isinstance(node.value, bool):
        return repr(node.value)
    if isinstance(node, ast.Call) and _func_name(node) == 'Decimal' and node.args:
        arg = node.args[0]
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            return arg.value
    return None


def collect_tolerance_const(root: Optional[Path] = None) -> List[Dict[str, str]]:
    """[P1 2026-12-12] 服务层写死容差常量闸门（只减不增）。

    判定口径：`meta/services/**` 模块级赋值，变量名含 EPSILON / TOLERANCE，
    且值落在容差字面量集合（1e-9 / 1e-6 / 0.00005 / 0.0001 / 0.005 / 0.01 / 0.02）。
    这些值必须由 `meta.core.tolerance.epsilon(kind, decimals, half=...)` 派生，
    否则「同一量纲不同文件不同值」无从发现。

    存量条目在 `TOLERANCE_ALLOWLIST`，迁移后须删除；基线外新增即 ERROR。
    """
    base = Path(root) if root is not None else Path(__file__).resolve().parents[1]
    issues: List[Dict[str, str]] = []
    for path in sorted((base / SERVICE_DIRNAME).rglob('*.py')):
        if '__pycache__' in path.parts or 'tests' in path.parts:
            continue
        rel = path.relative_to(base).as_posix()
        tree = _parse_module(path)
        if tree is None:
            continue
        for node in tree.body:
            if not isinstance(node, ast.Assign) or len(node.targets) != 1 \
                    or not isinstance(node.targets[0], ast.Name):
                continue
            name = node.targets[0].id
            if not any(marker in name for marker in TOLERANCE_NAME_MARKERS):
                continue
            text = _tolerance_literal(node.value)
            if text is None:
                continue
            try:
                value = Decimal(text)
            except (InvalidOperation, ValueError):
                continue
            if value not in TOLERANCE_LITERALS:
                continue
            if '{0}:{1}'.format(rel, name) in TOLERANCE_ALLOWLIST:
                continue
            issues.append(_issue(
                'tolerance', ERROR, rel,
                '{0}@L{1}'.format(name, node.lineno),
                '写死的比较容差 {0}（未声明量纲 / 精度）'.format(text),
                '改用 meta.core.tolerance.epsilon(kind, decimals, half=...)'))
    return issues


def collect(mechanisms: Iterable[str] = MECHANISMS, *,
            apply_baseline: bool = True) -> List[Dict[str, str]]:
    selected = set(mechanisms)
    issues: List[Dict[str, str]] = []
    if 'schema' in selected:
        issues.extend(collect_schema())
    if 'policy' in selected:
        issues.extend(collect_policies())
    if 'transitions' in selected:
        issues.extend(collect_transitions())
    if 'taxonomy' in selected:
        issues.extend(collect_taxonomy())
    if 'errors' in selected:
        issues.extend(collect_error_codes())
    if 'repo_audit' in selected:
        issues.extend(collect_repo_audit())
    if 'raw_sql' in selected:
        issues.extend(collect_raw_sql())
    if 'raw_write' in selected:
        issues.extend(collect_raw_write())
    if 'table_const' in selected:
        issues.extend(collect_table_const())
    if 'inline_time' in selected:
        issues.extend(collect_inline_time())
    if 'value_copy' in selected:
        issues.extend(collect_value_copy())
    if 'tolerance' in selected:
        issues.extend(collect_tolerance_const())
    if 'decimal_copy' in selected:
        issues.extend(collect_decimal_copy())
    if 'numeric_guard' in selected:
        issues.extend(collect_numeric_guard())
    if 'table_name_copy' in selected:
        issues.extend(collect_table_name_copy())
    if 'tenant_scope_copy' in selected:
        issues.extend(collect_tenant_scope_copy())
    if 'tenant_scope_dual' in selected:
        issues.extend(collect_tenant_scope_dual())
    if 'error_import' in selected:
        issues.extend(collect_error_import())
    if 'table_name_fallback' in selected:
        issues.extend(collect_table_name_fallback())

    handle = None
    need_db = selected & {'seeds', 'db', 'subscriptions'}
    if need_db:
        handle = _open_handle()
    try:
        if 'seeds' in selected:
            issues.extend(collect_seeds(handle))
        if 'db' in selected:
            issues.extend(collect_db())
        if 'subscriptions' in selected:
            issues.extend(collect_subscriptions(handle))
        if 'actions' in selected:
            issues.extend(collect_actions())
    finally:
        if handle is not None:
            handle.close()
    return _apply_baseline(issues) if apply_baseline else issues


def _collect_declaration_set() -> List[Dict[str, str]]:
    """[P3-0] active 声明集快照一致性（发布闸门用）。"""
    from meta.core.declaration_set import verify
    return [{
        'level': ERROR,
        'mechanism': 'declaration_set',
        'bo': '-',
        'item': 'active',
        'message': problem,
        'fix_hint': 'python -m meta.core.declaration_set build / activate <version>',
    } for problem in verify()]


def _parse_args(argv: Optional[List[str]]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description='平台检查统一入口')
    parser.add_argument('--schema', action='store_true', help='YAML 结构校验')
    parser.add_argument('--seeds', action='store_true', help='seeds 声明 vs 库')
    parser.add_argument('--db', action='store_true', help='种子完备性')
    parser.add_argument('--subscriptions', action='store_true', help='订阅事件类型校验')
    parser.add_argument('--actions', action='store_true', help='动作声明 vs 注册表一致性')
    parser.add_argument('--policy', action='store_true',
                        help='执行策略字段是否已落地（未落地为 WARN）')
    parser.add_argument('--transitions', action='store_true',
                        help='rules[].state_transition ↔ 顶层 transitions 派生一致性')
    parser.add_argument('--taxonomy', action='store_true',
                        help='BO 类型模型 / 能力矩阵约束')
    parser.add_argument('--errors', action='store_true',
                        help='服务错误码 HTTP 映射覆盖率')
    parser.add_argument('--repo-audit', action='store_true',
                        help='迁移/种子脚本经仓储写业务表必须显式 audit=False')
    parser.add_argument('--raw-sql', action='store_true',
                        help='服务直写 SQL 盘点（基线外新增即 ERROR）')
    parser.add_argument('--raw-write', action='store_true',
                        help='服务自带 _now/_inserted_id 与手写状态 UPDATE（基线外新增即 ERROR）')
    parser.add_argument('--table-const', action='store_true',
                        help='服务层表名字面量（单一事实应在 YAML table_name；基线外新增即 ERROR）')
    parser.add_argument('--inline-time', action='store_true',
                        help='内联时间格式表达式（应统一走 meta.core.coercion；基线外新增即 ERROR）')
    parser.add_argument('--value-copy', action='store_true',
                        help='值归一私有副本（与 coercion 实现逐字同体；基线外新增即 ERROR）')
    parser.add_argument('--tolerance', action='store_true',
                        help='服务层写死容差常量（应走 meta.core.tolerance.epsilon；基线外新增即 ERROR）')
    parser.add_argument('--decimal-copy', action='store_true',
                        help='数值归一私有副本（Decimal 转换失败即吞掉；基线外新增即 ERROR）')
    parser.add_argument('--numeric-guard', action='store_true',
                        help='数值解析私有分支（Decimal 失败后自建 raise；存量已清零）')
    parser.add_argument('--table-name-copy', action='store_true',
                        help='表名解析私有副本（`_table_name` 一行包装；基线外新增即 ERROR）')
    parser.add_argument('--tenant-scope-copy', action='store_true',
                        help='租户谓词私有副本（`_tenant_scope*`；基线外新增即 ERROR）')
    parser.add_argument('--tenant-scope-dual', action='store_true',
                        help='租户判定双口径（守卫模块引用 `TENANT_SCOPED_TABLES` 即 ERROR）')
    parser.add_argument('--error-import', action='store_true',
                        help='跨域错误类导入（从其他服务模块借 `*Error`；错误类应来自 L0）')
    parser.add_argument('--table-name-fallback', action='store_true',
                        help='表名 fallback 漂移（调用点字面量 vs YAML 声明，WARN）')
    parser.add_argument('--strict', action='store_true',
                        help='静态闸门：schema + actions + policy + transitions + '
                             'taxonomy + errors + repo_audit + raw_sql + raw_write + '
                             'table_const + inline_time + value_copy + tolerance + '
                             'decimal_copy + numeric_guard + table_name_copy + '
                             'tenant_scope_copy + tenant_scope_dual + error_import + '
                             'table_name_fallback + '
                             'active 声明集一致性（不依赖 DB）')
    parser.add_argument('--write-baseline', action='store_true',
                        help='把当前 ERROR 写入存量基线（meta/config/platform_baseline.json）')
    parser.add_argument('--all', action='store_true', help='等价于全部打开')
    parser.add_argument('--json', action='store_true', help='JSON 输出（CI 用）')
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = _parse_args(argv)
    selected = [m for m in MECHANISMS if getattr(args, m)]
    if args.strict and not args.all:
        # 发布闸门只做静态校验；seeds/db 依赖运行库，由环境校验单独执行
        selected = [m for m in selected if m in _STATIC_MECHANISMS] or list(_STATIC_MECHANISMS)
    if args.all or not selected:
        selected = list(MECHANISMS)

    if args.write_baseline:
        issues = collect(selected, apply_baseline=False)
        target = save_baseline(issues)
        print('已写入基线: {0}（ERROR 条目 {1}）'.format(
            target, len(load_baseline(target))))
        return 0

    issues = collect(selected)
    if args.strict:
        selected.append('declaration_set')
        issues.extend(_apply_baseline(_collect_declaration_set()))
    errors = [i for i in issues if i['level'] == ERROR]

    if args.json:
        print(json.dumps(
            {'selected': selected, 'issues': issues,
             'error_count': len(errors)},
            ensure_ascii=False, indent=2))
    else:
        for i in issues:
            print('{0} [{1}] {2} {3} | {4}'.format(
                i['level'], i['mechanism'], i['bo'], i['item'], i['message']))
            if i.get('fix_hint'):
                print('      修复: {0}'.format(i['fix_hint']))
        print('检查项: {0}；问题: {1}（ERROR {2}）'.format(
            ', '.join(selected), len(issues), len(errors)))
    return 1 if errors else 0


if __name__ == '__main__':
    sys.exit(main())
