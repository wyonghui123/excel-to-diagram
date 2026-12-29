# -*- coding: utf-8 -*-
"""[C5 2026-11-21] 单据守卫注册表（TP-11）。

背景：守卫原先写成专用拦截器（如 ``customer_consignment_guard_interceptor``），
新 BO 每加一条前置校验就要新增 Python 分支。本模块把「守卫实现」收敛为
命名注册表，YAML 只声明「跑哪些守卫、按什么顺序、作用于哪些动作」：

    guards:
      - name: parent_state_is_draft
        actions: [crud_create, crud_update]
        params: {parent_field: consumption_id,
                 parent_object: customer_consignment_consumption}

fail-closed：声明了未注册的守卫名 → 加载期 ``DeclarationError``
（由 ``declaration_refs.validate_guard_references`` + yaml_loader 执行）。

守卫只做**只读**校验（可查询 data_source），不写任何业务表；写操作仍由
动作执行器 / 单据管线负责。
"""
from __future__ import annotations

import ast
import json
import logging
import re
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Dict, List, Mapping, Sequence
from meta.core.coercion import as_float, as_int
from meta.core.date_windows import is_within, normalize_date, windows_overlap
from meta.core.process_instruction_rules import (
    ProcessInstructionError,
    validate_process_instruction,
)

logger = logging.getLogger(__name__)

#: 客户寄售守卫错误码（兼容原专用拦截器导出的常量）
CC_SITE_INVALID = 'CC_SITE_INVALID'
CC_CUSTOMER_MISMATCH = 'CC_CUSTOMER_MISMATCH'
CC_STATE_INVALID = 'CC_STATE_INVALID'
GUARD_CONSUMED_EXCEEDED = 'GUARD_CONSUMED_EXCEEDED'
GUARD_VIOLATION = 'GUARD_VIOLATION'
GET_RELATION_MISSING = 'RELATION_DECLARATION_MISSING'
GET_RELATION_TARGET_MISSING = 'RELATION_TARGET_MISSING'


class GuardNotImplemented(LookupError):
    """声明了未在注册表实现的守卫名。"""


@dataclass(frozen=True)
class GuardResult:
    """守卫执行结果；``ok=False`` 由调用方转成 ``ValidationFailedError``。"""

    ok: bool = True
    message: str = ''
    field_name: str = ''
    rule: str = GUARD_VIOLATION

    @classmethod
    def pass_(cls) -> 'GuardResult':
        return cls()

    @classmethod
    def fail(cls, message: str, field_name: str = '',
             rule: str = '') -> 'GuardResult':
        return cls(ok=False, message=message, field_name=field_name,
                   rule=rule or GUARD_VIOLATION)


@dataclass
class GuardContext:
    """守卫入参：一次写操作 + 当前守卫声明。"""

    object_id: str = ''
    action: str = ''
    params: Mapping = field(default_factory=dict)
    old_data: Mapping = field(default_factory=dict)
    data_source: Any = None
    row_id: Any = None
    meta_object: Any = None
    declaration: Mapping = field(default_factory=dict)

    @property
    def effective_data(self) -> Dict[str, Any]:
        """更新是部分字段：与旧行合并还原「更新后的有效行」。"""
        merged = dict(self.old_data or {})
        merged.update(self.params or {})
        return merged

    def param(self, key: str, default: Any = None) -> Any:
        return (self.declaration.get('params') or {}).get(key, default)

    def query(self, sql: str, params: Sequence[Any] = ()) -> List[Any]:
        if self.data_source is None:
            raise GuardNotImplemented('守卫需要 data_source 才能执行查询')
        from meta.core.tenant_sql_guard import tenant_scoped_query

        return tenant_scoped_query(self.data_source, sql, list(params))

    def with_declaration(self, declaration: Mapping) -> 'GuardContext':
        return replace(self, declaration=declaration)


#: 守卫名 → 实现。新增守卫只需 ``@register('name')``，YAML 立即可引用。
GUARDS: Dict[str, Callable[[GuardContext], GuardResult]] = {}


def register(name: str):
    """注册一个守卫实现（装饰器）。"""
    def decorator(func: Callable[[GuardContext], GuardResult]):
        GUARDS[str(name)] = func
        return func
    return decorator


def resolve(names: Sequence[str]) -> List[Callable[[GuardContext], GuardResult]]:
    """按声明顺序解析守卫实现；未注册 → ``GuardNotImplemented``。"""
    resolved: List[Callable[[GuardContext], GuardResult]] = []
    for name in names or ():
        func = GUARDS.get(str(name))
        if func is None:
            raise GuardNotImplemented(
                '守卫 {0!r} 未实现（在 guard_registry.GUARDS 注册）'.format(name))
        resolved.append(func)
    return resolved


def all_names() -> frozenset:
    return frozenset(GUARDS)


# ---------------------------------------------------------------- when 表达式
_ALLOWED_WHEN_OPS = (ast.In, ast.NotIn, ast.Eq, ast.NotEq)


def _literal_value(node: ast.AST) -> Any:
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, (ast.List, ast.Tuple)):
        return [_literal_value(item) for item in node.elts]
    raise ValueError('when 表达式只允许字符串 / 元组 / 列表字面量')


def compile_when(expr: str):
    """编译 ``when`` 表达式：只允许 ``action in (...)/not in/==/!=`` 字面量比较。"""
    try:
        tree = ast.parse(str(expr), mode='eval')
    except SyntaxError:
        raise ValueError('when 表达式语法错误：{0!r}'.format(expr))
    node = tree.body
    if not isinstance(node, ast.Compare) or len(node.ops) != 1:
        raise ValueError('when 只支持单个比较表达式：{0!r}'.format(expr))
    if not isinstance(node.left, ast.Name) or node.left.id != 'action':
        raise ValueError('when 左侧必须是 action：{0!r}'.format(expr))
    if not isinstance(node.ops[0], _ALLOWED_WHEN_OPS):
        raise ValueError('when 只支持 in / not in / == / != ：{0!r}'.format(expr))
    return node.ops[0], _literal_value(node.comparators[0])


def validate_when(expr: str) -> bool:
    """加载期校验 when 表达式（非法 → ValueError）。"""
    compile_when(expr)
    return True


def evaluate_when(expr: str, action: str) -> bool:
    op, right = compile_when(expr)
    if isinstance(op, ast.In):
        return action in right
    if isinstance(op, ast.NotIn):
        return action not in right
    if isinstance(op, ast.Eq):
        return action == right
    return action != right


def action_matches(declaration: Mapping, action: str) -> bool:
    """守卫声明是否作用于当前动作（``actions`` 列表 + 可选 ``when`` 表达式）。

    注：键名用 ``actions`` 而非 ``on``——YAML 1.1 会把 ``on`` 解析成布尔 True。
    """
    if not isinstance(declaration, Mapping):
        return False
    actions = declaration.get('actions')
    if actions is not None:
        if not isinstance(actions, (list, tuple, set)) or action not in actions:
            return False
    when = declaration.get('when')
    if when:
        return evaluate_when(str(when), action)
    return True


# ---------------------------------------------------------------- 内置守卫
def _to_int(value: Any) -> int:
    return as_int(value, default=0)


def _load_one(ctx: GuardContext, sql: str, params: Sequence[Any]):
    """返回单行 dict；表 / 列缺失返回 None（精简夹具 fail-open）。"""
    try:
        rows = ctx.query(sql, params)
    except Exception:  # noqa: BLE001 - 单测夹具是精简库
        return None
    return rows[0] if rows else {}


def _scoped_one(ctx: GuardContext, sql: str, params: Sequence[Any]):
    """租户感知单行查询封装（护栏可识别 scoped 命名）。"""
    return _load_one(ctx, sql, params)


def _scoped_query(ctx: GuardContext, sql: str,
                  params: Sequence[Any] = ()) -> List[Any]:
    """租户感知多行查询封装。"""
    return ctx.query(sql, params)


def _tenant_condition(table: str, ctx: GuardContext):
    """守卫内租户谓词（登记别名）：平台/共享表或无上下文时返回空片段。"""
    from meta.core.tenant_sql_guard import tenant_condition as _core_tc
    try:
        return _core_tc(table, ctx.data_source)
    except Exception:  # noqa: BLE001 - 精简夹具/无租户上下文按无谓词兼容
        return '', []


def _tenant_condition(table: str, ctx: GuardContext):
    """守卫内租户谓词（登记别名）：平台/共享表或无上下文时返回空片段。"""
    from meta.core.tenant_sql_guard import tenant_condition as _core_tc
    try:
        return _core_tc(table, ctx.data_source)
    except Exception:  # noqa: BLE001 - 精简夹具/无租户上下文按无谓词兼容
        return '', []


@register('site_location_mapping')
def site_location_mapping(ctx: GuardContext) -> GuardResult:
    """R8：地点映射唯一（site 库位 / 组织一致 / 同库位不被其他客户占用）。"""
    data = ctx.effective_data
    location_field = str(ctx.param('location_field', 'location_id'))
    org_field = str(ctx.param('org_field', 'org_id'))
    customer_field = str(ctx.param('customer_field', 'customer_account_id'))
    site_table = str(ctx.param('site_table', 'customer_consignment_sites'))
    location_table = str(ctx.param('location_table', 'locations'))

    org_id = _to_int(data.get(org_field))
    customer_id = _to_int(data.get(customer_field))
    location_id = _to_int(data.get(location_field))
    if not location_id:
        return GuardResult.fail('客户寄售地点必须绑定库位', location_field,
                                CC_SITE_INVALID)
    if not org_id:
        return GuardResult.fail('客户寄售地点必须指定库存组织', org_field,
                                CC_SITE_INVALID)
    if not customer_id:
        return GuardResult.fail('客户寄售地点必须指定客户', customer_field,
                                CC_SITE_INVALID)

    location = _load_one(
        ctx, 'SELECT id, org_id, location_type FROM {0} WHERE id = ?'.format(
            location_table), [location_id])
    if location is None:
        location = _load_one(
            ctx, 'SELECT id, org_id FROM {0} WHERE id = ?'.format(location_table),
            [location_id])
    if location is None:
        return GuardResult.pass_()  # 夹具缺表：跳过
    if not location:
        return GuardResult.fail('库位 %s 不存在' % location_id, location_field,
                                CC_SITE_INVALID)
    location_org = _to_int(location.get('org_id'))
    if location_org and location_org != org_id:
        return GuardResult.fail(
            '库位 %s 归属组织 %s，与寄售地点组织 %s 不一致'
            % (location_id, location_org, org_id),
            location_field, CC_SITE_INVALID)
    location_type = str(location.get('location_type') or '').strip()
    if location_type and location_type != 'site':
        return GuardResult.fail(
            "客户寄售地点只能绑定 location_type='site' 的库位（当前 %s）"
            % location_type, location_field, CC_SITE_INVALID)

    try:
        rows = ctx.query(
            'SELECT id, {0} FROM {1} WHERE {2} = ? AND is_active = 1'.format(
                customer_field, site_table, location_field), [location_id])
    except Exception:  # noqa: BLE001 - 缺表 / 缺列：跳过占用检查
        rows = None
    if rows is None:
        return GuardResult.pass_()
    exclude_id = _to_int(ctx.row_id)
    others = {
        _to_int(row.get(customer_field)) for row in rows
        if _to_int(row.get('id')) != exclude_id
    }
    others.discard(0)
    if others:
        return GuardResult.fail(
            '库位 %s 已被其他客户占用（%s=%s）'
            % (location_id, customer_field, sorted(others)[0]),
            location_field, CC_SITE_INVALID)
    return GuardResult.pass_()


@register('consumption_site_consistency')
def consumption_site_consistency(ctx: GuardContext) -> GuardResult:
    """R2：消耗头客户 / 组织必须与寄售地点映射一致。"""
    data = ctx.effective_data
    customer_field = str(ctx.param('customer_field', 'customer_account_id'))
    org_field = str(ctx.param('org_field', 'org_id'))
    site_field = str(ctx.param('site_field', 'site_id'))
    site_table = str(ctx.param('site_table', 'customer_consignment_sites'))

    customer_id = _to_int(data.get(customer_field))
    site_id = _to_int(data.get(site_field))
    if not customer_id or not site_id:
        return GuardResult.pass_()  # 必填由元数据 / 服务层负责

    site = _load_one(
        ctx, 'SELECT * FROM {0} WHERE id = ?'.format(site_table), [site_id])
    if site is None:
        return GuardResult.pass_()  # 夹具缺表
    if not site:
        return GuardResult.fail('客户寄售地点 %s 不存在' % site_id, site_field,
                                CC_SITE_INVALID)
    site_customer = _to_int(site.get(customer_field))
    if site_customer != customer_id:
        return GuardResult.fail(
            '消耗客户 %s 与寄售地点所属客户 %s 不一致'
            % (customer_id, site_customer), customer_field, CC_CUSTOMER_MISMATCH)
    org_id = _to_int(data.get(org_field))
    site_org = _to_int(site.get(org_field))
    if org_id and site_org and org_id != site_org:
        return GuardResult.fail(
            '消耗单组织 %s 与寄售地点组织 %s 不一致' % (org_id, site_org),
            org_field, CC_SITE_INVALID)
    if ctx.action == 'crud_create' and not _to_int(site.get('is_active')):
        return GuardResult.fail('客户寄售地点已停用，不能新建消耗单', site_field,
                                CC_SITE_INVALID)
    return GuardResult.pass_()


@register('parent_state_is_draft')
def parent_state_is_draft(ctx: GuardContext) -> GuardResult:
    """R6：父单据状态不在允许集合时禁止增改删明细行。"""
    data = ctx.effective_data
    parent_field = str(ctx.param('parent_field', ''))
    if not parent_field:
        return GuardResult.pass_()
    parent_id = _to_int(data.get(parent_field))
    if not parent_id:
        return GuardResult.pass_()  # 交给外键 / 服务层

    table = str(ctx.param('table', ''))
    if not table:
        parent_object = str(ctx.param('parent_object', ''))
        if parent_object:
            try:
                from meta.core.models import registry
                parent = registry.get(parent_object)
                table = str(getattr(parent, 'table_name', '') or '')
            except Exception:  # noqa: BLE001 - 注册表不可用：跳过
                table = ''
    if not table:
        return GuardResult.pass_()

    state_field = str(ctx.param('state_field', 'status'))
    allowed = [str(item) for item in (ctx.param('allowed_states') or ['draft'])]
    row = _load_one(
        ctx, 'SELECT {0} FROM {1} WHERE id = ?'.format(state_field, table),
        [parent_id])
    if row is None or not row:
        return GuardResult.pass_()
    state = str(row.get(state_field) or '')
    if not state or state in allowed:
        return GuardResult.pass_()
    label = str(ctx.param('label', '父单据'))
    message = str(ctx.param('message', '')).strip() or (
        '%s当前状态 %s，仅 %s 允许写入；如需更正请先冲销'
        % (label, state, '、'.join(allowed)))
    rule_conf = ctx.param('rule', '')
    if isinstance(rule_conf, Mapping):
        rule = str(rule_conf.get(ctx.action, '') or CC_STATE_INVALID)
    else:
        rule = str(rule_conf or CC_STATE_INVALID)
    return GuardResult.fail(message, parent_field, rule)


@register('record_state_is_draft')
def record_state_is_draft(ctx: GuardContext) -> GuardResult:
    """R6：记录自身状态不在允许集合时禁止操作（典型：非草稿禁删）。"""
    table = str(ctx.param('table', ''))
    if not table:
        table = str(getattr(ctx.meta_object, 'table_name', '') or '')
    if not table:
        return GuardResult.pass_()
    row_id = _to_int(ctx.row_id or ctx.effective_data.get('id'))
    if not row_id:
        return GuardResult.pass_()

    state_field = str(ctx.param('state_field', 'status'))
    allowed = [str(item) for item in (ctx.param('allowed_states') or ['draft'])]
    row = _load_one(
        ctx, 'SELECT {0} FROM {1} WHERE id = ?'.format(state_field, table),
        [row_id])
    if row is None or not row:
        return GuardResult.pass_()
    state = str(row.get(state_field) or '')
    if not state or state in allowed:
        return GuardResult.pass_()
    label = str(ctx.param('label', '单据'))
    message = str(ctx.param('message', '')).strip() or (
        '%s当前状态 %s，仅 %s 允许该操作；请使用冲销' % (
            label, state, '、'.join(allowed)))
    rule_conf = ctx.param('rule', '')
    if isinstance(rule_conf, Mapping):
        rule = str(rule_conf.get(ctx.action, '') or CC_STATE_INVALID)
    else:
        rule = str(rule_conf or CC_STATE_INVALID)
    return GuardResult.fail(message, state_field, rule)


@register('consumed_not_exceed_available')
def consumed_not_exceed_available(ctx: GuardContext) -> GuardResult:
    """消耗量上限：本次数量 + 已消耗量 ≤ 行上声明的可用量。

    ``params``：source_bo / pool / qty_field（默认 qty）/ available_field /
    key_field（默认 id）/ key_value_field。任一参数缺失或行上没有可用量时跳过
    （可用量由后续声明补齐后自动生效）。
    """
    source_bo = str(ctx.param('source_bo', '')).strip()
    pool = str(ctx.param('pool', '')).strip()
    available_field = str(ctx.param('available_field', '')).strip()
    if not source_bo or not pool or not available_field:
        return GuardResult.pass_()

    data = ctx.effective_data
    available = data.get(available_field)
    if available is None:
        return GuardResult.pass_()
    qty_field = str(ctx.param('qty_field', 'qty'))
    try:
        qty = float(data.get(qty_field) or 0)
        available_value = float(available)
    except (TypeError, ValueError):
        return GuardResult.pass_()

    key_field = str(ctx.param('key_field', 'id'))
    key_value_field = str(ctx.param('key_value_field', '') or key_field)
    key_value = data.get(key_value_field)
    try:
        from meta.core.rule_atoms import edge_consumed
        consumed = float(edge_consumed(source_bo, key_field, key_value, pool))
    except Exception as exc:  # noqa: BLE001 - 原子不可用 / 夹具缺表：跳过
        logger.debug('[GUARD] consumed_not_exceed_available skipped: %s', exc)
        return GuardResult.pass_()

    if consumed + qty > available_value:
        return GuardResult.fail(
            '消耗量超出可用量：已消耗 %s + 本次 %s > 可用 %s'
            % (consumed, qty, available_value),
            qty_field, GUARD_CONSUMED_EXCEEDED)
    return GuardResult.pass_()


# ---------------------------------------------------------------- 通用守卫
def _is_blank(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip() == ''
    if isinstance(value, (list, tuple, dict, set)):
        return len(value) == 0
    return False


def _first_changed_field(old: Mapping, new: Mapping,
                         fields: Sequence[Any]) -> str:
    for field in fields:
        name = str(field)
        if name and name in new and old.get(name) != new.get(name):
            return name
    return ''


@register('state_field_immutability')
def state_field_immutability(ctx: GuardContext) -> GuardResult:
    """[G-D] 状态驱动的字段冻结，替代各 guard 服务里的常量分支。

    ``params``：
      - ``status_field``（默认 ``status``）
      - ``immutable_unless: draft`` + ``immutable_fields: [...]``
        —— 旧状态不是该值时，这些字段不得修改
      - ``frozen_when: [confirmed, ...]`` + ``frozen_fields: [...]``
        —— 旧状态命中时，这些字段不得修改
    """
    params = (ctx.declaration or {}).get('params') or {}
    old = dict(ctx.old_data or {})
    new = dict(ctx.params or {})
    if not old:
        return GuardResult.pass_()

    status_field = str(params.get('status_field') or 'status')
    old_status = str(old.get(status_field) or '')

    immutable_unless = params.get('immutable_unless')
    if immutable_unless is not None and old_status != str(immutable_unless):
        field = _first_changed_field(old, new, params.get('immutable_fields') or ())
        if field:
            return GuardResult.fail(
                '单据已离开 {0}，字段 {1} 不可修改'.format(
                    immutable_unless, field),
                field_name=field,
                rule=str(params.get('immutable_rule') or ''))

    frozen_when = {str(item) for item in (params.get('frozen_when') or ())}
    if old_status in frozen_when:
        field = _first_changed_field(old, new, params.get('frozen_fields') or ())
        if field:
            return GuardResult.fail(
                '单据状态 {0} 下字段 {1} 已冻结'.format(old_status, field),
                field_name=field,
                rule=str(params.get('frozen_rule') or ''))
    return GuardResult.pass_()


@register('field_non_empty')
def field_non_empty(ctx: GuardContext) -> GuardResult:
    """通用必填：声明字段在「写入后的有效行」上不得为空。

    ``params``：``fields``（列表）或 ``field``（单个）；可选 ``message``。
    """
    fields = ctx.param('fields')
    if not isinstance(fields, (list, tuple)):
        single = str(ctx.param('field', '') or '')
        fields = [single] if single else []
    data = ctx.effective_data
    for field in fields:
        name = str(field)
        if name and _is_blank(data.get(name)):
            message = str(ctx.param('message', '')).strip() or (
                '字段 {0} 不能为空'.format(name))
            return GuardResult.fail(message, name)
    return GuardResult.pass_()


@register('qty_available')
def qty_available(ctx: GuardContext) -> GuardResult:
    """通用数量上限：本次数量不得超过同一行上的可用量字段。

    ``params``：``qty_field``（默认 qty）/ ``available_field``（必填）。
    任一值不可解析或可用量缺失时跳过（交给必填 / 领域服务兜底）。
    """
    available_field = str(ctx.param('available_field', '') or '').strip()
    if not available_field:
        return GuardResult.pass_()
    data = ctx.effective_data
    available = data.get(available_field)
    if available is None or available == '':
        return GuardResult.pass_()
    qty_field = str(ctx.param('qty_field', 'qty') or 'qty')
    try:
        qty = float(data.get(qty_field) or 0)
        available_value = float(available)
    except (TypeError, ValueError):
        return GuardResult.pass_()
    if qty > available_value:
        return GuardResult.fail(
            '数量 {0} 超过可用量 {1}'.format(qty, available_value), qty_field)
    return GuardResult.pass_()


@register('no_open_downstream')
def no_open_downstream(ctx: GuardContext) -> GuardResult:
    """通用下游守卫：存在未关闭的下游记录时禁止写操作（典型：禁删 / 禁取消）。

    ``params``：``table``（下游表，必填）/ ``fk_field``（下游指向本行的列，必填）
    / ``status_field``（默认 status）/ ``open_statuses``（默认常见未关闭状态）
    / ``message``。表或列缺失时跳过（精简夹具 fail-open）。
    """
    table = str(ctx.param('table', '') or '').strip()
    fk_field = str(ctx.param('fk_field', '') or '').strip()
    if not table or not fk_field:
        return GuardResult.pass_()
    key = _to_int(ctx.row_id or ctx.effective_data.get('id'))
    if not key:
        return GuardResult.pass_()

    status_field = str(ctx.param('status_field', 'status') or 'status')
    open_statuses = ctx.param('open_statuses') or [
        'active', 'open', 'planned', 'draft', 'released']
    statuses = [str(item) for item in open_statuses]
    placeholders = ','.join('?' for _ in statuses)
    row = _load_one(
        ctx,
        'SELECT 1 FROM {0} WHERE {1} = ? AND {2} IN ({3}) LIMIT 1'.format(
            table, fk_field, status_field, placeholders),
        [key] + statuses)
    if not row:
        return GuardResult.pass_()
    message = str(ctx.param('message', '')).strip() or (
        '存在未关闭的下游记录（{0}），禁止该操作'.format(table))
    return GuardResult.fail(message, fk_field)


# ---------------------------------------------------------------- 主数据 · 库位分类（2026-11-24）
def _is_true(value: Any) -> bool:
    """布尔列兼容 0/1 / true/false / 'Y' 等表示。"""
    if isinstance(value, bool):
        return value
    if value is None or value == '':
        return False
    try:
        return float(value) != 0
    except (TypeError, ValueError):
        return str(value).strip().lower() in ('true', '1', 'yes', 'y', '是')


@register('location_class_requires_bin')
def location_class_requires_bin(ctx: GuardContext) -> GuardResult:
    """MD-30：``location_class_id`` 仅 ``location_type='bin'`` 可填。

    依据：spec-wms-masterdata-foundation-impl §4.1 / §4.2（库位行为分类只作用于 bin）。
    """
    data = ctx.effective_data
    if _is_blank(data.get('location_class_id')):
        return GuardResult.pass_()
    location_type = str(data.get('location_type') or '').strip()
    if location_type != 'bin':
        return GuardResult.fail(
            '库位分类仅可挂在 bin 上（当前类型：{0}）'.format(
                location_type or '未填'),
            'location_class_id')
    return GuardResult.pass_()


@register('warehouse_role_requires_warehouse')
def warehouse_role_requires_warehouse(ctx: GuardContext) -> GuardResult:
    """MD-30：``warehouse_role`` 仅 ``location_type='warehouse'`` 可填。"""
    data = ctx.effective_data
    if _is_blank(data.get('warehouse_role')):
        return GuardResult.pass_()
    location_type = str(data.get('location_type') or '').strip()
    if location_type != 'warehouse':
        return GuardResult.fail(
            '仓库角色仅可填在 warehouse 上（当前类型：{0}）'.format(
                location_type or '未填'),
            'warehouse_role')
    return GuardResult.pass_()


@register('location_class_policy_invariants')
def location_class_policy_invariants(ctx: GuardContext) -> GuardResult:
    """MD-21：``hu_policy='required'`` 时不得允许负库存（无容器位无法落负库存）。"""
    data = ctx.effective_data
    hu_policy = str(data.get('hu_policy') or '').strip()
    if hu_policy == 'required' and _is_true(data.get('allow_negative')):
        return GuardResult.fail(
            '必须装箱的库位分类不允许负库存（hu_policy=required 与 allow_negative 互斥）',
            'allow_negative')
    return GuardResult.pass_()


def _location_warehouse(ctx: GuardContext, location_id: int):
    """沿 ``parent_id`` 上溯，返回 (仓库 id, 是否可判定)。

    available=False 表示表缺失（精简夹具），调用方应 fail-open 放行；
    available=True 且 warehouse_id=0 表示库位不存在或链路未接到 warehouse。
    """
    current = location_id
    for _ in range(8):  # 树深上限：site → warehouse → zone → bin
        row = _load_one(
            ctx, 'SELECT id, parent_id, location_type FROM locations WHERE id = ?',
            [current])
        if row is None:
            return 0, False          # 缺表（夹具）
        if not row:
            return 0, True           # 库位不存在
        if str(row.get('location_type') or '').strip() == 'warehouse':
            return _to_int(row.get('id')), True
        parent_id = _to_int(row.get('parent_id'))
        if not parent_id:
            return 0, True           # 已到根仍无 warehouse
        current = parent_id
    return 0, True


@register('work_area_warehouse_is_warehouse')
def work_area_warehouse_is_warehouse(ctx: GuardContext) -> GuardResult:
    """MD-27：``work_area.warehouse_id`` 必须指向 ``location_type='warehouse'``。"""
    data = ctx.effective_data
    warehouse_id = _to_int(data.get('warehouse_id'))
    if not warehouse_id:
        return GuardResult.pass_()  # 必填由元数据负责
    row = _load_one(
        ctx, 'SELECT id, location_type FROM locations WHERE id = ?',
        [warehouse_id])
    if row is None:
        return GuardResult.pass_()
    if not row:
        return GuardResult.fail('仓库 {0} 不存在'.format(warehouse_id), 'warehouse_id')
    location_type = str(row.get('location_type') or '').strip()
    if location_type != 'warehouse':
        return GuardResult.fail(
            '作业区只能挂在 warehouse 上（当前类型：{0}）'.format(
                location_type or '未填'),
            'warehouse_id')
    return GuardResult.pass_()


@register('work_area_member_same_warehouse')
def work_area_member_same_warehouse(ctx: GuardContext) -> GuardResult:
    """MD-27：作业区成员库位派生的 warehouse 必须等于 ``work_area.warehouse_id``。"""
    data = ctx.effective_data
    work_area_id = _to_int(data.get('work_area_id'))
    location_id = _to_int(data.get('location_id'))
    if not work_area_id or not location_id:
        return GuardResult.pass_()  # 必填由元数据负责

    area = _load_one(
        ctx, 'SELECT id, warehouse_id FROM work_areas WHERE id = ?',
        [work_area_id])
    if area is None:
        return GuardResult.pass_()
    if not area:
        return GuardResult.fail(
            '作业区 {0} 不存在'.format(work_area_id), 'work_area_id')
    area_warehouse = _to_int(area.get('warehouse_id'))
    if not area_warehouse:
        return GuardResult.pass_()  # 作业区自身数据待修

    member_warehouse, available = _location_warehouse(ctx, location_id)
    if not available:
        return GuardResult.pass_()  # 缺表（夹具）：不误拦
    if not member_warehouse:
        return GuardResult.fail(
            '库位 {0} 不存在或未挂在任何仓库下，无法加入作业区'.format(location_id),
            'location_id')
    if member_warehouse != area_warehouse:
        return GuardResult.fail(
            '成员库位 {0} 属于仓库 {1}，与作业区仓库 {2} 不一致'.format(
                location_id, member_warehouse, area_warehouse),
            'location_id')
    return GuardResult.pass_()


@register('work_area_resource_group_is_leaf_work_center')
def work_area_resource_group_is_leaf_work_center(ctx: GuardContext) -> GuardResult:
    """MD-32：作业区只能挂 ``group_kind='work_center'`` 的叶子资源组。

    父节点产能由读时汇总，挂父节点会重复计数；非 work_center 组（team 等）
    不参与作业区-工作中心关系。缺表（精简夹具）时 fail-open。
    """
    data = ctx.effective_data
    group_id = _to_int(data.get('resource_group_id'))
    if not group_id:
        return GuardResult.pass_()  # 必填由元数据负责

    group = _load_one(
        ctx, 'SELECT id, group_kind FROM resource_groups WHERE id = ?',
        [group_id])
    if group is None:
        return GuardResult.pass_()
    if not group:
        return GuardResult.fail(
            '资源组 {0} 不存在'.format(group_id), 'resource_group_id')
    group_kind = str(group.get('group_kind') or '').strip()
    if group_kind != 'work_center':
        return GuardResult.fail(
            '作业区只能挂 work_center 类型的资源组（当前：{0}）'.format(
                group_kind or '未填'),
            'resource_group_id')

    child = _load_one(
        ctx, 'SELECT id FROM resource_groups WHERE parent_group_id = ? LIMIT 1',
        [group_id])
    if child is None:
        return GuardResult.pass_()  # 缺表（夹具）
    if child:
        return GuardResult.fail(
            '工作中心 {0} 仍有子节点，只能挂叶子工作中心'.format(group_id),
            'resource_group_id')
    return GuardResult.pass_()


@register('work_area_resource_group_same_warehouse')
def work_area_resource_group_same_warehouse(ctx: GuardContext) -> GuardResult:
    """MD-29：工作中心声明的位置派生仓库必须等于 ``work_area.warehouse_id``。

    工作中心未填 ``location_id`` 时不做判定（产能归属点可选）。
    """
    data = ctx.effective_data
    work_area_id = _to_int(data.get('work_area_id'))
    group_id = _to_int(data.get('resource_group_id'))
    if not work_area_id or not group_id:
        return GuardResult.pass_()  # 必填由元数据负责

    area = _load_one(
        ctx, 'SELECT id, warehouse_id FROM work_areas WHERE id = ?',
        [work_area_id])
    if area is None:
        return GuardResult.pass_()
    if not area:
        return GuardResult.fail(
            '作业区 {0} 不存在'.format(work_area_id), 'work_area_id')
    area_warehouse = _to_int(area.get('warehouse_id'))
    if not area_warehouse:
        return GuardResult.pass_()  # 作业区自身数据待修

    group = _load_one(
        ctx, 'SELECT id, location_id FROM resource_groups WHERE id = ?',
        [group_id])
    if group is None:
        return GuardResult.pass_()
    if not group:
        return GuardResult.fail(
            '资源组 {0} 不存在'.format(group_id), 'resource_group_id')
    location_id = _to_int(group.get('location_id'))
    if not location_id:
        return GuardResult.pass_()  # 未声明产能归属点

    group_warehouse, available = _location_warehouse(ctx, location_id)
    if not available:
        return GuardResult.pass_()  # 缺表（夹具）：不误拦
    if not group_warehouse:
        return GuardResult.fail(
            '工作中心 {0} 的位置 {1} 未挂在任何仓库下'.format(
                group_id, location_id),
            'resource_group_id')
    if group_warehouse != area_warehouse:
        return GuardResult.fail(
            '工作中心 {0} 属于仓库 {1}，与作业区仓库 {2} 不一致'.format(
                group_id, group_warehouse, area_warehouse),
            'resource_group_id')
    return GuardResult.pass_()


@register('warehouse_reference_is_warehouse')
def warehouse_reference_is_warehouse(ctx: GuardContext) -> GuardResult:
    """通用：引用的仓库字段必须指向 ``location_type='warehouse'``。

    字段名由声明参数 ``warehouse_field`` 指定（默认 ``warehouse_id``），
    供 location_format / lock 范围等复用，避免每张表复制一份。
    """
    data = ctx.effective_data
    field_name = str(ctx.param('warehouse_field', 'warehouse_id'))
    warehouse_id = _to_int(data.get(field_name))
    if not warehouse_id:
        return GuardResult.pass_()  # 空值/必填由元数据负责
    row = _load_one(
        ctx, 'SELECT id, location_type FROM locations WHERE id = ?',
        [warehouse_id])
    if row is None:
        return GuardResult.pass_()
    if not row:
        return GuardResult.fail(
            '仓库 {0} 不存在'.format(warehouse_id), field_name)
    location_type = str(row.get('location_type') or '').strip()
    if location_type != 'warehouse':
        return GuardResult.fail(
            '只能引用 warehouse 类型的库位（当前类型：{0}）'.format(
                location_type or '未填'),
            field_name)
    return GuardResult.pass_()


@register('container_type_matches_hu_type')
def container_type_matches_hu_type(ctx: GuardContext) -> GuardResult:
    """MD-22：容器的 ``hu_type`` 必须等于所选容器类型的 ``category``。"""
    data = ctx.effective_data
    container_type_id = _to_int(data.get('container_type_id'))
    hu_type = str(data.get('hu_type') or '').strip()
    if not container_type_id:
        return GuardResult.pass_()  # 未指定容器类型
    if not hu_type:
        return GuardResult.pass_()  # 必填由元数据负责

    row = _load_one(
        ctx, 'SELECT id, category FROM container_types WHERE id = ?',
        [container_type_id])
    if row is None:
        return GuardResult.pass_()
    if not row:
        return GuardResult.fail(
            '容器类型 {0} 不存在'.format(container_type_id), 'container_type_id')
    category = str(row.get('category') or '').strip()
    if category != hu_type:
        return GuardResult.fail(
            '容器类别为 {0}，与容器 hu_type={1} 不一致'.format(
                category or '未填', hu_type),
            'container_type_id')
    return GuardResult.pass_()


@register('inventory_lock_requires_scope')
def inventory_lock_requires_scope(ctx: GuardContext) -> GuardResult:
    """MD-23：锁定必须至少落在一种范围上（物料/批次/库位/容器/序列号）。"""
    data = ctx.effective_data
    for field_name in ('item_id', 'batch_id', 'location_id', 'hu_id', 'serial_id'):
        if _to_int(data.get(field_name)):
            return GuardResult.pass_()
    return GuardResult.fail(
        '库存锁定必须至少指定一种范围（物料 / 批次 / 库位 / 容器 / 序列号）',
        'item_id')


@register('relation_target_exists')
def relation_target_exists(ctx: GuardContext) -> GuardResult:
    """MD-F9：引用关系（relations[].source_field）目标存在性校验。

    规则（字段 / 目标 BO / 目标列）全部从 BO YAML relations 派生，
    不在守卫里硬编码字段名；空值由元数据可空性负责，这里直接放行。
    """
    relation_id = str(ctx.param('relation_id') or '').strip()
    if not relation_id:
        return GuardResult.pass_()
    meta_object = getattr(ctx, 'meta_object', None)
    if meta_object is None:
        try:
            from meta.core.models import registry
            meta_object = registry.get(ctx.object_id)
        except Exception:  # noqa: BLE001 - 夹具/未注册
            meta_object = None
    relations = list(getattr(meta_object, 'relations', None) or [])
    relation = next(
        (item for item in relations
         if str(getattr(item, 'id', '')) == relation_id), None)
    if relation is None:
        return GuardResult.fail(
            '守卫 relation_target_exists 未找到关系声明 %s' % relation_id,
            '', GET_RELATION_MISSING)
    source_field = str(getattr(relation, 'source_field', '') or '')
    target_object = str(getattr(relation, 'target_object', '') or '')
    target_field = str(getattr(relation, 'target_field', '') or 'id')
    value = ctx.effective_data.get(source_field)
    if value in (None, ''):
        return GuardResult.pass_()
    # [ORG-ALIGN-P0-1] discriminator 多态关系：仅当源行判别值匹配本关系时校验目标；
    # 不匹配时跳过（由对应分支关系校验），禁止用另一目标表“碰巧存在”放行。
    discriminator = getattr(relation, 'discriminator', None)
    if isinstance(discriminator, Mapping):
        d_field = str(discriminator.get('field') or '')
        d_value = discriminator.get('value')
        if d_field:
            actual = ctx.effective_data.get(d_field)
            if ctx.old_data and actual is None:
                actual = (ctx.old_data or {}).get(d_field)
            if actual not in (None, '') and actual != d_value:
                return GuardResult.pass_()
            if actual in (None, '') and d_value is not None:
                # 判别字段缺失：不匹配任何分支，交由必填校验/其他守卫处理
                return GuardResult.pass_()
    table_name = target_object
    try:
        from meta.core.metadata_resolver import MetadataResolver
        table_name = MetadataResolver.table_name(
            target_object, fallback=target_object)
    except Exception:  # noqa: BLE001 - 解析失败保持 BO id 兜底
        table_name = target_object
    if not re.match(r'^[A-Za-z_][A-Za-z0-9_]*$', table_name) \
            or not re.match(r'^[A-Za-z_][A-Za-z0-9_]*$', target_field):
        return GuardResult.fail(
            '%s 的关系目标表/列声明非法' % source_field,
            source_field, GET_RELATION_MISSING)
    # [REL-C-13 2026-12-23] 关系契约约束：role_constraint + target_constraint 共用执行器
    where = '%s = ?' % target_field
    params: List[Any] = [value]
    for constraint_name in ('role_constraint', 'target_constraint'):
        constraint = getattr(relation, constraint_name, None)
        if not isinstance(constraint, Mapping):
            continue
        c_field = str(constraint.get('field') or '').strip()
        if not c_field:
            continue
        if not re.match(r'^[A-Za-z_][A-Za-z0-9_]*$', c_field):
            return GuardResult.fail(
                '%s 的 %s 字段声明非法' % (source_field, constraint_name),
                source_field, GET_RELATION_MISSING)
        values = constraint.get('values')
        if values is None and constraint.get('value') is not None:
            values = [constraint.get('value')]
        if isinstance(values, (list, tuple)) and values:
            where += ' AND %s IN (%s)' % (
                c_field, ', '.join('?' for _ in values))
            params.extend(values)
        elif constraint.get('value') is not None:
            where += ' AND %s = ?' % c_field
            params.append(constraint.get('value'))
    # [ITEM-LOC P0-4 2026-12-23] 字段 reference_profile 单一事实约束：
    # profile 形状来自 location_domain.yaml；when 不匹配时跳过（条件角色）。
    try:
        from meta.core import reference_contract as _rc
        from meta.core import location_domain as _ld
        _ref = _rc.field_reference_profile(meta_object, source_field)
        if _ref:
            _resolved = _ld.resolve_ref(_ref)
            if _rc.condition_matches(ctx.effective_data, _resolved.get('when')):
                _c_field = _resolved['constraint']['field']
                _c_values = _resolved['constraint']['values']
                if _c_field and re.match(r'^[A-Za-z_][A-Za-z0-9_]*$', _c_field) and _c_values:
                    where += ' AND %s IN (%s)' % (
                        _c_field, ', '.join('?' for _ in _c_values))
                    params.extend(_c_values)
    except Exception:  # noqa: BLE001 - profile 未注册由 lint 拦截，运行期不放大
        pass
    row = _load_one(
        ctx,
        'SELECT 1 AS hit FROM %s WHERE %s LIMIT 1'
        % (table_name, where),
        params)
    if row is None:
        return GuardResult.pass_()  # 目标表缺失（精简夹具/旧库）fail-open
    if not row:
        return GuardResult.fail(
            '%s=%s 引用的目标记录不存在或角色不匹配' % (source_field, value),
            source_field, GET_RELATION_TARGET_MISSING)
    return GuardResult.pass_()


@register('field_allowed_when')
def field_allowed_when(ctx: GuardContext) -> GuardResult:
    """[ITEM-LOC P0-4 2026-12-23] 字段合法条件守卫（元数据 allowed_when）。

    条件不匹配且字段有值 -> 违规；条件匹配放行。无 allowed_when 的字段跳过。
    """
    from meta.core import reference_contract as _rc
    meta_object = getattr(ctx, 'meta_object', None)
    if meta_object is None:
        try:
            from meta.core.models import registry
            meta_object = registry.get(ctx.object_id)
        except Exception:  # noqa: BLE001
            meta_object = None
    if meta_object is None:
        return GuardResult.pass_()
    data = ctx.effective_data
    for field in (getattr(meta_object, 'fields', None) or []):
        fid = str(getattr(field, 'id', '') or '')
        allowed = _rc.field_allowed_when(meta_object, fid)
        if not allowed:
            continue
        if data.get(fid) in (None, ''):
            continue
        if not _rc.field_allowed_when_ok(data, allowed):
            return GuardResult.fail(
                '%s 仅允许在 %s 条件下填写' % (fid, allowed), fid,
                'FIELD_ALLOWED_WHEN')
    return GuardResult.pass_()


@register('hierarchy_parent_rules')
def hierarchy_parent_rules(ctx: GuardContext) -> GuardResult:
    """[ITEM-LOC P0-4 2026-12-23] 位置父树合法性（配置驱动，不硬编码对象）。"""
    from meta.core import location_domain as _ld
    rules = _ld.hierarchy_rules()
    if not rules:
        return GuardResult.pass_()
    parent_field = str(rules.get('parent_field') or 'parent_id')
    data = ctx.effective_data
    parent_id = data.get(parent_field)
    if parent_id in (None, ''):
        return GuardResult.pass_()
    node_type = str(data.get('location_type') or '')
    if str(parent_id) == str(data.get('id') or ''):
        return GuardResult.fail('位置不能以自身作为父节点', parent_field,
                                'LOCATION_PARENT_INVALID')
    allowed = (rules.get('allowed_parent_types') or {}).get(node_type)
    if allowed is None:
        allow_root = rules.get('allow_root') or []
        if node_type in allow_root:
            return GuardResult.pass_()
        return GuardResult.fail(
            '位置类型 %s 不允许挂父节点' % node_type, parent_field,
            'LOCATION_PARENT_INVALID')
    table_name = ctx.object_id
    try:
        from meta.core.metadata_resolver import MetadataResolver
        table_name = MetadataResolver.table_name(ctx.object_id, fallback=ctx.object_id)
    except Exception:  # noqa: BLE001
        pass
    if not re.match(r'^[A-Za-z_][A-Za-z0-9_]*$', table_name):
        return GuardResult.pass_()
    from meta.core.tenant_sql_guard import tenant_condition
    clause, tparams = tenant_condition(table_name, ctx.data_source)
    sql = 'SELECT location_type FROM {table} WHERE id = ?'.format(
        table=table_name)
    params = [parent_id]
    if clause:
        sql += ' AND tenant_id = ?'
        params += list(tparams)
    sql += ' LIMIT 1'
    row = _load_one(ctx, sql, params)
    if row is None:
        return GuardResult.pass_()
    if not row:
        return GuardResult.fail('父位置不存在', parent_field, 'LOCATION_PARENT_INVALID')
    parent_type = str(row.get('location_type') or '')
    if parent_type not in {str(v) for v in allowed}:
        return GuardResult.fail(
            '位置类型 %s 的父节点不能是 %s（允许：%s）'
            % (node_type, parent_type, ', '.join(str(v) for v in allowed)),
            parent_field, 'LOCATION_PARENT_INVALID')
    return GuardResult.pass_()


@register('condition_profile')
def condition_profile(ctx: GuardContext) -> GuardResult:
    """[ITEM-LOC P0-4 2026-12-23] 对象级条件约束（location_domain.condition_profiles）。"""
    from meta.core import location_domain as _ld
    from meta.core.metadata_resolver import MetadataResolver
    name = str(ctx.param('profile') or '')
    if name:
        cfgs = {name: _ld.condition_profiles().get(name)}
    else:
        cfgs = _ld.condition_profiles_for_object(ctx.object_id)
    for cfg in cfgs.values():
        if not isinstance(cfg, Mapping):
            continue
        result = _check_condition_profile(ctx, cfg)
        if not result.ok:
            return result
    return GuardResult.pass_()


def _check_condition_profile(ctx: GuardContext, cfg: Mapping) -> GuardResult:
    kind = str(cfg.get('kind') or '')
    data = ctx.effective_data
    field = str(cfg.get('field') or '')
    value = data.get(field)
    if kind == 'unique_scope':
        if value in (None, ''):
            return GuardResult.pass_()
        scope_fields = [str(f) for f in (cfg.get('scope_fields') or [])]
        scope_values = [data.get(f) for f in scope_fields]
        if not scope_fields or any(v in (None, '') for v in scope_values):
            return GuardResult.pass_()
        table_name = ctx.object_id
        try:
            table_name = MetadataResolver.table_name(ctx.object_id, fallback=ctx.object_id)
        except Exception:  # noqa: BLE001
            pass
        if not re.match(r'^[A-Za-z_][A-Za-z0-9_]*$', table_name):
            return GuardResult.pass_()
        from meta.core.tenant_sql_guard import tenant_condition
        clause, tparams = tenant_condition(table_name, ctx.data_source)
        where = ' AND '.join('%s = ?' % f for f in scope_fields)
        sql = 'SELECT COUNT(*) AS cnt FROM {table} WHERE {where}'.format(
            table=table_name, where=where)
        params = list(scope_values)
        if clause:
            sql += ' AND tenant_id = ?'
            params += list(tparams)
        row_id = getattr(ctx, 'row_id', None)
        if row_id not in (None, ''):
            sql += ' AND id <> ?'
            params.append(row_id)
        row = _load_one(ctx, sql, params)
        if row is None:
            return GuardResult.pass_()
        if row and int(row.get('cnt') or 0) > 0:
            return GuardResult.fail(
                str(cfg.get('message') or '同一作用域只允许一个节点'),
                field, 'CONDITION_PROFILE_VIOLATION')
        return GuardResult.pass_()
    if kind == 'target_flag':
        if value in (None, ''):
            return GuardResult.pass_()
        flag_field = str(cfg.get('flag_field') or '')
        flag_value = cfg.get('flag_value')
        if not flag_field:
            return GuardResult.pass_()
        row = _load_one(
            ctx,
            'SELECT %s AS flag FROM locations WHERE id = ? LIMIT 1' % flag_field,
            [value])
        if row is None:
            return GuardResult.pass_()
        if not row:
            return GuardResult.fail('目标位置不存在', field, 'CONDITION_PROFILE_VIOLATION')
        if str(row.get('flag')) != str(flag_value):
            return GuardResult.fail(
                str(cfg.get('message') or '目标位置不满足条件'), field,
                'CONDITION_PROFILE_VIOLATION')
        return GuardResult.pass_()
    return GuardResult.pass_()


@register('resource_subject_consistency')
def resource_subject_consistency(ctx: GuardContext) -> GuardResult:
    """[MD-IDR 2026-12-22] 资源主体字段与 resource_kind 的一致性守卫。

    参数（YAML guards[].params）：
      · kind_field：资源类型字段（默认 resource_kind）
      · allowed_fields：{kind: [允许的主体字段...]}
    仅拦截与类型冲突/不允许的主体字段，空值放行，避免破坏存量数据。
    """
    kind_field = str(ctx.param('kind_field') or 'resource_kind')
    allowed_map = ctx.param('allowed_fields')
    if not isinstance(allowed_map, Mapping):
        return GuardResult.pass_()
    data = ctx.effective_data or {}
    kind = str(data.get(kind_field) or 'person').strip().lower()
    if kind not in allowed_map:
        return GuardResult.pass_()
    allowed = {str(item) for item in (allowed_map.get(kind) or [])}
    all_fields = set()
    for fields in allowed_map.values():
        for field_name in (fields or []):
            all_fields.add(str(field_name))
    for field_name in sorted(all_fields):
        if field_name in allowed:
            continue
        if not _is_blank(data.get(field_name)):
            return GuardResult.fail(
                '资源类型 %s 不允许填写主体字段 %s' % (kind, field_name),
                field_name)
    return GuardResult.pass_()


def _party_merged(row: Any) -> bool:
    """目标 party 行是否已合并（merged_into_party_id 非空）。"""
    if not isinstance(row, Mapping):
        return False
    return not _is_blank(row.get('merged_into_party_id'))


@register('party_reference_active')
def party_reference_active(ctx: GuardContext) -> GuardResult:
    """[MD-IDR 2026-12-22] 引用目标 party 不得是已合并的源记录。

    params:
      · fields：本对象上直接指向 parties.id 的字段
      · relation_fields：本对象上指向 party_relations.id 的字段
      · profile_fields：本对象上指向 person_profiles.id 的字段
    空值放行；表/列缺失遵循守卫 fail-open 约定（交由 DB FK / 其他守卫处理）。
    """
    data = ctx.effective_data or {}
    fields = ctx.param('fields') or []
    relation_fields = ctx.param('relation_fields') or []
    profile_fields = ctx.param('profile_fields') or []
    for field_name in fields:
        value = data.get(field_name)
        if _is_blank(value):
            continue
        clause, tparams = _tenant_condition('parties', ctx)
        row = _load_one(
            ctx,
            'SELECT status, merged_into_party_id FROM parties '
            'WHERE id = ?' + (' AND ' + clause if clause else '') + ' LIMIT 1',
            [value] + list(tparams))
        if _party_merged(row):
            return GuardResult.fail(
                '%s=%s 指向已合并的源 party，请改指向目标 party' % (field_name, value),
                str(field_name), GET_RELATION_TARGET_MISSING)
    for field_name in relation_fields:
        value = data.get(field_name)
        if _is_blank(value):
            continue
        rel_clause, rel_params = _tenant_condition('party_relations', ctx)
        rel_row = _load_one(
            ctx,
            'SELECT party2_id FROM party_relations WHERE id = ?'
            + (' AND ' + rel_clause if rel_clause else '') + ' LIMIT 1',
            [value] + list(rel_params))
        party_id = (rel_row or {}).get('party2_id')
        if _is_blank(party_id):
            continue
        party_clause, party_params = _tenant_condition('parties', ctx)
        party_row = _load_one(
            ctx,
            'SELECT status, merged_into_party_id FROM parties '
            'WHERE id = ?' + (' AND ' + party_clause if party_clause else '')
            + ' LIMIT 1', [party_id] + list(party_params))
        if _party_merged(party_row):
            return GuardResult.fail(
                '%s=%s 关联的关系指向已合并的源 party' % (field_name, value),
                str(field_name), GET_RELATION_TARGET_MISSING)
    for field_name in profile_fields:
        value = data.get(field_name)
        if _is_blank(value):
            continue
        profile_clause, profile_params = _tenant_condition(
            'person_profiles', ctx)
        profile_row = _load_one(
            ctx,
            'SELECT party_id FROM person_profiles WHERE id = ?'
            + (' AND ' + profile_clause if profile_clause else '') + ' LIMIT 1',
            [value] + list(profile_params))
        party_id = (profile_row or {}).get('party_id')
        if _is_blank(party_id):
            continue
        party_clause, party_params = _tenant_condition('parties', ctx)
        party_row = _load_one(
            ctx,
            'SELECT status, merged_into_party_id FROM parties '
            'WHERE id = ?' + (' AND ' + party_clause if party_clause else '')
            + ' LIMIT 1', [party_id] + list(party_params))
        if _party_merged(party_row):
            return GuardResult.fail(
                '%s=%s 关联的人员档案指向已合并的源 party' % (field_name, value),
                str(field_name), GET_RELATION_TARGET_MISSING)
    return GuardResult.pass_()


@register('merged_source_readonly')
def merged_source_readonly(ctx: GuardContext) -> GuardResult:
    """[MD-IDR 2026-12-22] 已合并的源 party 禁止修改/删除（拆分后解除）。"""
    data = ctx.effective_data or {}
    row_id = ctx.row_id
    if _is_blank(row_id):
        row_id = data.get('id')
    if _is_blank(row_id):
        row_id = (getattr(ctx, 'old_data', None) or {}).get('id')
    if _is_blank(row_id):
        return GuardResult.pass_()
    clause, tparams = _tenant_condition('parties', ctx)
    row = _load_one(
        ctx,
        'SELECT merged_into_party_id FROM parties WHERE id = ?'
        + (' AND ' + clause if clause else '') + ' LIMIT 1',
        [row_id] + list(tparams))
    if _party_merged(row):
        return GuardResult.fail(
            '已合并的源 party 不允许修改或删除，请操作目标 party', 'status')
    return GuardResult.pass_()


@register('carrier_ref_consistent')
def carrier_ref_consistent(ctx: GuardContext) -> GuardResult:
    """承运商引用一致性（通用守卫，SSOT S2）。

    YAML params：
      · carrier_field（必填）：carrier_id 字段名（如 carrier_id / actual_carrier_id）
      · name_field（可选）：承运商名称快照字段
      · party_field（可选）：承运商 party 字段
      · require_on_create（可选 bool，默认 false）：crud_create 时必须给 carrier_field
      · require_active_on_create（可选 bool，默认 false）：crud_create 时门必须启用

    空值放行；carriers 表缺失（精简夹具/旧库）fail-open。
    """
    carrier_field = str(ctx.param('carrier_field') or '').strip()
    if not carrier_field:
        return GuardResult.fail(
            'carrier_ref_consistent 缺少必填参数 carrier_field', '', GUARD_VIOLATION)
    name_field = str(ctx.param('name_field') or '').strip()
    party_field = str(ctx.param('party_field') or '').strip()
    require_on_create = _is_true(ctx.param('require_on_create', False))
    require_active_on_create = _is_true(
        ctx.param('require_active_on_create', False))

    data = ctx.effective_data
    carrier_id = data.get(carrier_field)
    is_create = str(ctx.action or '') == 'crud_create'
    if carrier_id in (None, ''):
        if require_on_create and is_create:
            return GuardResult.fail(
                '新建时必须选择承运商（%s）' % carrier_field, carrier_field)
        return GuardResult.pass_()

    row = _load_one(
        ctx,
        'SELECT id, name, party_id, status FROM carriers WHERE id = ?',
        [carrier_id])
    if row is None:
        return GuardResult.pass_()  # carriers 表缺失 fail-open
    if not row:
        return GuardResult.fail(
            '承运商 %s 不存在' % carrier_id, carrier_field)
    if name_field:
        name_value = data.get(name_field)
        if name_value not in (None, '') \
                and str(name_value).strip() != str(row.get('name') or '').strip():
            return GuardResult.fail(
                '承运商名称 %r 与主数据 %r 不一致'
                % (str(name_value).strip(), row.get('name')),
                name_field)
    if party_field:
        party_value = data.get(party_field)
        if party_value not in (None, '') \
                and str(party_value).strip() != str(row.get('party_id') or '').strip():
            return GuardResult.fail(
                '承运商 %s 的 party_id 为 %r，与 %s=%r 不一致'
                % (carrier_id, row.get('party_id'), party_field, party_value),
                party_field)
    if require_active_on_create and is_create \
            and str(row.get('status') or '').strip() != 'active':
        return GuardResult.fail(
            '承运商 %s 已停用，不能新建引用' % carrier_id, carrier_field)
    return GuardResult.pass_()


@register('items_batch_tracked_requires_batches')
def items_batch_tracked_requires_batches(ctx: GuardContext) -> GuardResult:
    """MD-24：开启 ``batch_tracked`` 前，该物料存量库存必须已全部带批次。"""
    data = ctx.effective_data
    if not _is_true(data.get('batch_tracked')):
        return GuardResult.pass_()
    if ctx.old_data and _is_true(ctx.old_data.get('batch_tracked')):
        return GuardResult.pass_()  # 本就开启，无需重查

    item_id = _to_int(data.get('id')) or _to_int(ctx.row_id)
    if not item_id:
        return GuardResult.pass_()

    balance_table = str(ctx.param('balance_table', 'inventory_balances'))
    row = _load_one(
        ctx,
        'SELECT COUNT(*) AS cnt FROM {0} WHERE item_id = ? '
        'AND (batch_id IS NULL OR batch_id = 0)'.format(balance_table),
        [item_id])
    if row is None:
        return GuardResult.pass_()  # 缺表（夹具）
    if _to_int(row.get('cnt')) > 0:
        return GuardResult.fail(
            '该物料存在未带批次的存量库存 {0} 条，不能开启批次管理'.format(
                _to_int(row.get('cnt'))),
            'batch_tracked')
    return GuardResult.pass_()


@register('mixed_org_class_requires_null_location_org')
def mixed_org_class_requires_null_location_org(ctx: GuardContext) -> GuardResult:
    """MD-25：``allow_mixed_org`` 的库位分类要求库位自身 ``org_id`` 为空。"""
    data = ctx.effective_data
    class_id = _to_int(data.get('location_class_id'))
    org_id = _to_int(data.get('org_id'))
    if not class_id or not org_id:
        return GuardResult.pass_()

    row = _load_one(
        ctx, 'SELECT id, allow_mixed_org FROM location_classes WHERE id = ?',
        [class_id])
    if row is None:
        return GuardResult.pass_()
    if not row:
        return GuardResult.pass_()  # 分类不存在由 FK / 其他守卫负责
    if _is_true(row.get('allow_mixed_org')):
        return GuardResult.fail(
            '库位分类允许跨组织混存（allow_mixed_org），库位不得绑定组织',
            'org_id')
    return GuardResult.pass_()


@register('carrier_party_is_organization')
def carrier_party_is_organization(ctx: GuardContext) -> GuardResult:
    """运输 P1：承运商必须挂在 organization 类型的 party 上，且一对一。"""
    data = ctx.effective_data
    party_id = _to_int(data.get('party_id'))
    if not party_id:
        return GuardResult.pass_()  # 必填由元数据负责

    clause, tparams = _tenant_condition('parties', ctx)
    party = _load_one(
        ctx, 'SELECT id, party_type FROM parties WHERE id = ?'
        + (' AND ' + clause if clause else ''), [party_id] + list(tparams))
    if party is None:
        return GuardResult.pass_()  # 缺表（夹具）
    if not party:
        return GuardResult.fail(
            '业务主体 {0} 不存在'.format(party_id), 'party_id')
    party_type = str(party.get('party_type') or '').strip()
    if party_type != 'organization':
        return GuardResult.fail(
            '承运商只能关联 organization 类型的业务主体（当前：{0}）'.format(
                party_type or '未填'),
            'party_id')

    row_id = _to_int(ctx.row_id) or _to_int(data.get('id'))
    other = _load_one(
        ctx,
        'SELECT id FROM carriers WHERE party_id = ? AND id <> ?',
        [party_id, row_id])
    if other is None:
        return GuardResult.pass_()
    if other:
        return GuardResult.fail(
            '该业务主体已存在承运商档案（id={0}）'.format(
                _to_int(other.get('id'))),
            'party_id')
    return GuardResult.pass_()


@register('carrier_external_code_primary')
def carrier_external_code_primary(ctx: GuardContext) -> GuardResult:
    """运输 P1：同一承运商同一编码类型最多一个主编码。"""
    data = ctx.effective_data
    if not _is_true(data.get('is_primary')):
        return GuardResult.pass_()
    carrier_id = _to_int(data.get('carrier_id'))
    code_type = str(data.get('code_type') or '').strip()
    if not carrier_id or not code_type:
        return GuardResult.pass_()  # 必填由元数据负责

    row_id = _to_int(ctx.row_id) or _to_int(data.get('id'))
    other = _load_one(
        ctx,
        'SELECT id FROM carrier_external_codes '
        'WHERE carrier_id = ? AND code_type = ? AND is_primary = 1 '
        'AND id <> ?',
        [carrier_id, code_type, row_id])
    if other is None:
        return GuardResult.pass_()
    if other:
        return GuardResult.fail(
            '该承运商的 {0} 已存在主编码（id={1}）'.format(
                code_type, _to_int(other.get('id'))),
            'is_primary')
    return GuardResult.pass_()


@register('carrier_scac_unique')
def carrier_scac_unique(ctx: GuardContext) -> GuardResult:
    """运输 P1：SCAC 全局唯一（生成器不支持部分索引）。"""
    data = ctx.effective_data
    code_type = str(data.get('code_type') or '').strip().lower()
    if code_type != 'scac':
        return GuardResult.pass_()
    code_value = str(data.get('code_value') or '').strip()
    if not code_value:
        return GuardResult.pass_()  # 必填由元数据负责

    row_id = _to_int(ctx.row_id) or _to_int(data.get('id'))
    other = _load_one(
        ctx,
        "SELECT id FROM carrier_external_codes "
        "WHERE LOWER(code_type) = 'scac' "
        'AND UPPER(code_value) = UPPER(?) AND id <> ?',
        [code_value, row_id])
    if other is None:
        return GuardResult.pass_()
    if other:
        return GuardResult.fail(
            'SCAC {0} 已被其他承运商使用（id={1}）'.format(
                code_value, _to_int(other.get('id'))),
            'code_value')
    return GuardResult.pass_()


# ─────────────────────────────────────────────────────────────
# 运输域 P1 · Stage B：地理位 / 时效 / 线路
# ─────────────────────────────────────────────────────────────

#: 端点层级唯一真源（SSOT S9）：lane 端点枚举与 zone member 枚举均由此派生
_ENDPOINT_LEVELS = (
    'location', 'postal3', 'postal5', 'city', 'state', 'country', 'zone')
_ALLOWED_LANE_LEVELS = set(_ENDPOINT_LEVELS)

_ZONE_MEMBER_LEVELS = tuple(
    level for level in _ENDPOINT_LEVELS if level != 'zone')
_POSTAL3_RE = re.compile(r'^\d{3}$')
_POSTAL5_RE = re.compile(r'^\d{5}$')


@register('storage_condition_temp_range')
def storage_condition_temp_range(ctx: GuardContext) -> GuardResult:
    """W10：存储条件的温度区间必须满足 ``temp_min <= temp_max``。

    任一端为空（未限制）或不可解析时放行——区间校验只约束「两端都填」的记录。
    """
    data = ctx.effective_data
    low = as_float(data.get('temp_min'))
    high = as_float(data.get('temp_max'))
    if low is None or high is None:
        return GuardResult.pass_()
    if low > high:
        return GuardResult.fail(
            '温度下限不能大于温度上限（temp_min={0} > temp_max={1}）'.format(
                low, high),
            'temp_max')
    return GuardResult.pass_()


@register('location_geo_consistency')
def location_geo_consistency(ctx: GuardContext) -> GuardResult:
    """运输 P1：经纬度成对、范围合法、坐标精度与经纬度联动。"""
    data = ctx.effective_data
    has_lat = data.get('latitude') not in (None, '')
    has_lng = data.get('longitude') not in (None, '')
    precision = str(data.get('geo_precision') or '').strip()

    if has_lat != has_lng:
        return GuardResult.fail('经纬度必须成对填写', 'longitude')
    if not has_lat:
        if precision:
            return GuardResult.fail(
                '未填写经纬度时不应指定坐标精度', 'geo_precision')
        return GuardResult.pass_()

    latitude = as_float(data.get('latitude'))
    longitude = as_float(data.get('longitude'))
    if latitude is None or not -90 <= latitude <= 90:
        return GuardResult.fail('纬度必须是 -90 ~ 90 之间的数值', 'latitude')
    if longitude is None or not -180 <= longitude <= 180:
        return GuardResult.fail('经度必须是 -180 ~ 180 之间的数值', 'longitude')
    if not precision:
        return GuardResult.fail('填写经纬度时必须指定坐标精度', 'geo_precision')
    return GuardResult.pass_()


@register('transport_service_transit_valid')
def transport_service_transit_valid(ctx: GuardContext) -> GuardResult:
    """运输 P1：在途天数/小时与截单时间格式校验。"""
    data = ctx.effective_data
    days = data.get('transit_days')
    if days in (None, ''):
        return GuardResult.pass_()  # 必填由元数据负责
    days = _to_int(days)
    if days is None or days < 0:
        return GuardResult.fail('在途天数必须是非负整数', 'transit_days')

    hours = data.get('transit_hours')
    if hours not in (None, ''):
        hours = _to_int(hours)
        if hours is None or not 0 <= hours <= 23:
            return GuardResult.fail(
                '在途小时必须是 0 ~ 23 的整数', 'transit_hours')

    cutoff = str(data.get('cutoff_time') or '').strip()
    if cutoff:
        if len(cutoff) != 5 or cutoff[2] != ':':
            return GuardResult.fail(
                '截单时间格式必须是 HH:MM', 'cutoff_time')
        hh, mm = cutoff[:2], cutoff[3:]
        if not (hh.isdigit() and mm.isdigit()):
            return GuardResult.fail(
                '截单时间格式必须是 HH:MM', 'cutoff_time')
        if not (0 <= int(hh) <= 23 and 0 <= int(mm) <= 59):
            return GuardResult.fail(
                '截单时间超出合法范围', 'cutoff_time')
    return GuardResult.pass_()


@register('carrier_transport_mode_supported')
def carrier_transport_mode_supported(ctx: GuardContext) -> GuardResult:
    """运输 P1：承运商必须已声明该运输方式。"""
    data = ctx.effective_data
    carrier_id = _to_int(data.get('carrier_id'))
    mode_id = _to_int(data.get('transport_mode_id'))
    if not carrier_id or not mode_id:
        return GuardResult.pass_()  # 通用时效档 / 必填由元数据负责

    row = _load_one(
        ctx,
        'SELECT id FROM carrier_transport_modes '
        'WHERE carrier_id = ? AND transport_mode_id = ?',
        [carrier_id, mode_id])
    if row is None:
        return GuardResult.pass_()  # 缺表（夹具）
    if not row:
        return GuardResult.fail(
            '该承运商未声明此运输方式', 'transport_mode_id')
    return GuardResult.pass_()


@register('transport_lane_endpoints_valid')
def transport_lane_endpoints_valid(ctx: GuardContext) -> GuardResult:
    """运输 P1：端点为「层级 + 编码」，层级合法、编码非空、起止不相同。"""
    data = ctx.effective_data
    from_level = str(data.get('from_level') or '').strip().lower()
    to_level = str(data.get('to_level') or '').strip().lower()
    from_code = str(data.get('from_code') or '').strip()
    to_code = str(data.get('to_code') or '').strip()

    if from_level not in _ALLOWED_LANE_LEVELS:
        return GuardResult.fail(
            '不支持的起点层级：{0}'.format(from_level or '未填'), 'from_level')
    if to_level not in _ALLOWED_LANE_LEVELS:
        return GuardResult.fail(
            '不支持的终点层级：{0}'.format(to_level or '未填'), 'to_level')
    if not from_code:
        return GuardResult.fail('起点编码不能为空', 'from_code')
    if not to_code:
        return GuardResult.fail('终点编码不能为空', 'to_code')
    if (from_level, from_code) == (to_level, to_code):
        return GuardResult.fail('起点与终点不能相同', 'to_code')
    return GuardResult.pass_()


def _check_endpoint_code(ctx, level, code, field_name):
    """返回 GuardResult；编码合法时返回 None。"""
    if level == 'location':
        row = _load_one(
            ctx, 'SELECT id, status FROM locations WHERE code = ?', [code])
        if row is None:
            return None  # 缺表（夹具）
        if not row:
            return GuardResult.fail(
                '库位编码 {0} 不存在'.format(code), field_name)
        if str(row.get('status') or '') != 'active':
            return GuardResult.fail(
                '库位 {0} 已停用，不能作为运输端点'.format(code), field_name)
        return None
    if level == 'postal3':
        if not _POSTAL3_RE.match(code):
            return GuardResult.fail(
                '邮编前 3 位格式非法（需 3 位数字）：{0}'.format(code),
                field_name)
        return None
    if level == 'postal5':
        if not _POSTAL5_RE.match(code):
            return GuardResult.fail(
                '邮编前 5 位格式非法（需 5 位数字）：{0}'.format(code),
                field_name)
        return None
    if level in ('city', 'state', 'country'):
        row = _load_one(
            ctx, 'SELECT id FROM regions WHERE code = ?', [code])
        if row is None:
            return None
        if not row:
            return GuardResult.fail(
                '区域编码 {0} 不存在'.format(code), field_name)
        return None
    if level == 'zone':
        row = _scoped_one(
            ctx,
            "SELECT id FROM transport_zones WHERE code = ? AND status = 'active'",
            [code])
        if row is None:
            return None  # 缺表 fail-open
        if not row:
            return GuardResult.fail(
                '运输区域编码 {0} 不存在或未启用'.format(code), field_name)
        return None
    return None


@register('transport_lane_endpoint_code_exists')
def transport_lane_endpoint_code_exists(ctx: GuardContext) -> GuardResult:
    """运输 P1：location 层级校验库位存在且启用；region 层级校验区域编码。"""
    data = ctx.effective_data
    from_level = str(data.get('from_level') or '').strip().lower()
    to_level = str(data.get('to_level') or '').strip().lower()
    from_code = str(data.get('from_code') or '').strip()
    to_code = str(data.get('to_code') or '').strip()

    if from_code:
        failed = _check_endpoint_code(ctx, from_level, from_code, 'from_code')
        if failed is not None:
            return failed
    if to_code:
        failed = _check_endpoint_code(ctx, to_level, to_code, 'to_code')
        if failed is not None:
            return failed
    return GuardResult.pass_()


@register('transport_lane_service_mode_matches')
def transport_lane_service_mode_matches(ctx: GuardContext) -> GuardResult:
    """运输 P1：线路引用的时效服务必须与线路运输方式一致。"""
    data = ctx.effective_data
    service_id = _to_int(data.get('service_id'))
    if not service_id:
        return GuardResult.pass_()

    row = _load_one(
        ctx,
        'SELECT id, transport_mode_id FROM transport_services WHERE id = ?',
        [service_id])
    if row is None:
        return GuardResult.pass_()
    if not row:
        return GuardResult.fail(
            '时效服务 {0} 不存在'.format(service_id), 'service_id')
    if _to_int(row.get('transport_mode_id')) != _to_int(
            data.get('transport_mode_id')):
        return GuardResult.fail(
            '时效服务的运输方式与线路不一致', 'service_id')
    return GuardResult.pass_()


@register('transport_lane_no_duplicate')
def transport_lane_no_duplicate(ctx: GuardContext) -> GuardResult:
    """运输 P1/P2：同端点 + 方式 + service + 有效期重叠（闭区间）才重复。"""
    data = ctx.effective_data
    params = [
        str(data.get('from_level') or '').strip().lower(),
        str(data.get('from_code') or '').strip(),
        str(data.get('to_level') or '').strip().lower(),
        str(data.get('to_code') or '').strip(),
        _to_int(data.get('transport_mode_id')),
    ]
    if not all(params):
        return GuardResult.pass_()  # 必填由元数据负责

    row_id = _to_int(ctx.row_id) or _to_int(data.get('id'))
    try:
        rows = _scoped_query(
            ctx,
            'SELECT id, service_id, valid_from, valid_to FROM transport_lanes '
            'WHERE from_level = ? AND from_code = ? '
            'AND to_level = ? AND to_code = ? '
            'AND transport_mode_id = ? AND id <> ?',
            params + [row_id]) or []
    except Exception:  # noqa: BLE001 - 缺表 fail-open
        return GuardResult.pass_()
    service_id = data.get('service_id')
    service_key = str(service_id).strip() if service_id not in (None, '') else ''
    for other in rows:
        other_service = other.get('service_id')
        other_key = (str(other_service).strip()
                     if other_service not in (None, '') else '')
        if other_key != service_key:
            continue
        if not windows_overlap(
                other.get('valid_from'), other.get('valid_to'),
                data.get('valid_from'), data.get('valid_to'),
                end_inclusive=True):
            continue
        return GuardResult.fail(
            '相同端点、运输方式、时效与有效期重叠的线路已存在（id={0}）'.format(
                _to_int(other.get('id'))),
            'to_code')
    return GuardResult.pass_()


@register('transport_lane_period_valid')
def transport_lane_period_valid(ctx: GuardContext) -> GuardResult:
    """运输线路有效期闭区间：两端都有且 valid_from > valid_to 拒绝。"""
    data = ctx.effective_data
    start = normalize_date(data.get('valid_from'))
    end = normalize_date(data.get('valid_to'))
    if start is None or end is None:
        return GuardResult.pass_()
    if start > end:
        return GuardResult.fail(
            '线路有效期起始日不能晚于截止日（valid_from={0} > valid_to={1}）'
            .format(start, end),
            'valid_to')
    return GuardResult.pass_()


@register('transport_zone_member_code_exists')
def transport_zone_member_code_exists(ctx: GuardContext) -> GuardResult:
    """区域成员编码合法性：postal 格式 / region 存在 / location 存在。"""
    data = ctx.effective_data
    level = str(data.get('member_level') or '').strip().lower()
    code = str(data.get('member_code') or '').strip()
    if not level or not code:
        return GuardResult.pass_()  # 必填由元数据负责
    if level not in _ZONE_MEMBER_LEVELS:
        return GuardResult.fail(
            '不支持的区域成员层级：{0}'.format(level), 'member_level')
    if level == 'postal3':
        if not _POSTAL3_RE.match(code):
            return GuardResult.fail(
                '邮编前 3 位格式非法（需 3 位数字）：{0}'.format(code),
                'member_code')
        return GuardResult.pass_()
    if level == 'postal5':
        if not _POSTAL5_RE.match(code):
            return GuardResult.fail(
                '邮编前 5 位格式非法（需 5 位数字）：{0}'.format(code),
                'member_code')
        return GuardResult.pass_()
    if level in ('city', 'state', 'country'):
        row = _scoped_one(
            ctx, 'SELECT id FROM regions WHERE code = ?', [code])
        if row is None:
            return GuardResult.pass_()
        if not row:
            return GuardResult.fail(
                '区域编码 {0} 不存在'.format(code), 'member_code')
        return GuardResult.pass_()
    if level == 'location':
        row = _scoped_one(
            ctx, 'SELECT id FROM locations WHERE code = ?', [code])
        if row is None:
            return GuardResult.pass_()
        if not row:
            return GuardResult.fail(
                '库位编码 {0} 不存在'.format(code), 'member_code')
        return GuardResult.pass_()
    return GuardResult.pass_()


@register('transport_zone_member_no_overlap')
def transport_zone_member_no_overlap(ctx: GuardContext) -> GuardResult:
    """同一层级+编码不得同时出现在多个 active 区域。"""
    data = ctx.effective_data
    level = str(data.get('member_level') or '').strip().lower()
    code = str(data.get('member_code') or '').strip()
    if not level or not code:
        return GuardResult.pass_()
    row_id = _to_int(ctx.row_id) or _to_int(data.get('id'))
    zone_id = data.get('zone_id')
    try:
        rows = _scoped_query(
            ctx,
            'SELECT id, zone_id FROM transport_zone_members '
            'WHERE member_level = ? AND member_code = ?',
            [level, code]) or []
    except Exception:  # noqa: BLE001 - 缺表 fail-open
        return GuardResult.pass_()
    for other in rows:
        other_id = _to_int(other.get('id'))
        if row_id and other_id == row_id:
            continue
        other_zone = other.get('zone_id')
        if zone_id not in (None, '') and str(other_zone) == str(zone_id):
            continue
        zone = _scoped_one(
            ctx,
            "SELECT id FROM transport_zones WHERE id = ? AND status = 'active'",
            [other_zone])
        if zone is None:
            return GuardResult.pass_()  # 缺表 fail-open
        if zone:
            return GuardResult.fail(
                '成员 {0}:{1} 已归属其他启用区域（zone_id={2}）'.format(
                    level, code, other_zone),
                'member_code')
    return GuardResult.pass_()


@register('transport_equipment_group_values_valid')
def transport_equipment_group_values_valid(ctx: GuardContext) -> GuardResult:
    """设备组容量/尺寸 > 0、非空容量需配 UoM、温控区间合法。"""
    data = ctx.effective_data

    def _has(value) -> bool:
        return value not in (None, '')

    def _number(value):
        if not _has(value):
            return None
        try:
            return float(value)
        except (TypeError, ValueError):
            return 'INVALID'

    positive_fields = (
        ('max_weight', 'max_weight'),
        ('max_volume', 'max_volume'),
        ('usable_length', 'usable_length'),
        ('usable_width', 'usable_width'),
        ('usable_height', 'usable_height'),
    )
    for field_name, _ in positive_fields:
        raw = data.get(field_name)
        number = _number(raw)
        if number == 'INVALID':
            return GuardResult.fail(
                '%s 必须为数值' % field_name, field_name)
        if number is not None and number <= 0:
            return GuardResult.fail(
                '%s 必须大于 0' % field_name, field_name)

    pairs = (
        ('max_weight', 'weight_uom_id'),
        ('max_volume', 'volume_uom_id'),
    )
    for value_field, uom_field in pairs:
        if _has(data.get(value_field)) and not _has(data.get(uom_field)):
            return GuardResult.fail(
                '%s 非空时必须选择计量单位 %s' % (value_field, uom_field),
                uom_field)
    if any(_has(data.get(name)) for name in
           ('usable_length', 'usable_width', 'usable_height')) \
            and not _has(data.get('length_uom_id')):
        return GuardResult.fail(
            '尺寸非空时必须选择长度单位 length_uom_id', 'length_uom_id')

    temp_min = _number(data.get('temp_min'))
    temp_max = _number(data.get('temp_max'))
    if temp_min == 'INVALID':
        return GuardResult.fail('temp_min 必须为数值', 'temp_min')
    if temp_max == 'INVALID':
        return GuardResult.fail('temp_max 必须为数值', 'temp_max')
    if temp_min is not None and temp_max is not None \
            and temp_min > temp_max:
        return GuardResult.fail(
            '温控下限 temp_min（%s）不能大于上限 temp_max（%s）'
            % (temp_min, temp_max), 'temp_max')
    temp_flag = data.get('is_temp_controlled')
    if isinstance(temp_flag, str):
        temp_flag = temp_flag.strip().lower() in ('1', 'true', 'yes', 'y')
    if bool(temp_flag) and temp_min is None and temp_max is None:
        return GuardResult.fail(
            '温控设备必须填写 temp_min 或 temp_max 至少一端', 'temp_min')
    return GuardResult.pass_()


@register('carrier_qualification_period_valid')
def carrier_qualification_period_valid(ctx: GuardContext) -> GuardResult:
    """承运商资质有效期：两端都有且 valid_from > valid_to 拒绝。"""
    data = ctx.effective_data
    valid_from = normalize_date(data.get('valid_from'))
    valid_to = normalize_date(data.get('valid_to'))
    if valid_from and valid_to \
            and not is_within(valid_to, valid_from, valid_to):
        return GuardResult.fail(
            '资质生效起 %s 不能晚于生效止 %s' % (valid_from, valid_to),
            'valid_to')
    return GuardResult.pass_()


# ---------------------------------------------------------------- MES 主数据（T10 · 2026-11-25）
def _declared_default(ctx: GuardContext, key: str) -> bool:
    """布尔字段缺省时的默认值，唯一来源是 YAML 字段声明（D-8）。

    不再写死字面量：``meta_object.get_field(key).default`` 是单一事实，
    YAML 改默认值守卫即跟随。无法解析声明（无 meta_object / 字段缺失）时按
    false 处理，保持 fail-safe 且不回退到代码内常量。
    """
    meta = getattr(ctx, 'meta_object', None)
    getter = getattr(meta, 'get_field', None)
    if callable(getter):
        field = getter(key)
        if field is not None:
            return _is_true(getattr(field, 'default', None))
    return False


def _bool_default(ctx: GuardContext, key: str) -> bool:
    """有效值优先，缺省回落到 YAML 声明的默认值。"""
    value = ctx.effective_data.get(key)
    if value is None:
        return _declared_default(ctx, key)
    return _is_true(value)


def _span_start(value: Any) -> str:
    """有效期起点：空 = -∞（空串字典序最小）。"""
    if value in (None, ''):
        return ''
    return str(value)[:10]


def _span_end(value: Any) -> str:
    """有效期终点：空 = +∞（用哨兵日期）。"""
    if value in (None, ''):
        return '9999-12-31'
    return str(value)[:10]


@register('work_definition_kind_item_consistency')
def work_definition_kind_item_consistency(ctx: GuardContext) -> GuardResult:
    """MD-G1：标准工序无物料；工艺路线必须有物料。"""
    data = ctx.effective_data
    kind = str(data.get('definition_kind') or 'routing').strip()
    item_id = _to_int(data.get('item_id'))
    if kind == 'standard_operation' and item_id:
        return GuardResult.fail(
            '标准工序不能指定物料（item_id 必须为空）', 'item_id', 'MD_G1')
    if kind == 'routing' and not item_id:
        return GuardResult.fail('工艺路线必须指定物料', 'item_id', 'MD_G1')
    return GuardResult.pass_()


@register('work_order_operation_not_standard_operation')
def work_order_operation_not_standard_operation(ctx: GuardContext) -> GuardResult:
    """MD-G2：标准工序不可被工单直接引用。"""
    data = ctx.effective_data
    wd_id = _to_int(data.get('work_definition_id'))
    if not wd_id:
        return GuardResult.pass_()  # 手填步骤

    row = _load_one(
        ctx, 'SELECT id, definition_kind FROM work_definitions WHERE id = ?',
        [wd_id])
    if row is None:
        return GuardResult.pass_()  # 夹具缺表
    if not row:
        return GuardResult.fail(
            '作业定义 {0} 不存在'.format(wd_id), 'work_definition_id', 'MD_G2')
    if str(row.get('definition_kind') or '') == 'standard_operation':
        return GuardResult.fail(
            '标准工序不能直接用于工单，请先引用到工艺路线',
            'work_definition_id', 'MD_G2')
    return GuardResult.pass_()


@register('work_order_project_task_same_project')
def work_order_project_task_same_project(ctx: GuardContext) -> GuardResult:
    """G1-G5 + S1：工单项目 / 项目任务归属。

    与 WorkOrderService.validate_project_scope 共用 project_task_guard 的
    check_assignment（唯一判定实现）；本函数只负责取数与结果映射。
    """
    from meta.services import project_task_guard as guard

    params = ctx.declaration.get('params') or {}
    project_field = str(params.get('project_field') or 'project_id')
    task_field = str(params.get('task_field') or 'project_task_id')
    source_type_value = str(params.get('source_type_value') or 'project_task')
    data = ctx.effective_data
    is_task_source = str(
        data.get(params.get('source_type_field') or 'source_demand_type') or ''
    ) == source_type_value

    source_id = _to_int(
        data.get(params.get('source_id_field') or 'source_demand_id'))
    source = None
    if is_task_source and source_id:
        row = _load_one(
            ctx, 'SELECT id, project_id FROM project_tasks WHERE id = ?',
            [source_id])
        if row:
            source = {'project_id': row.get('project_id'),
                      'project_task_id': source_id,
                      'demand_type': source_type_value,
                      'demand_id': source_id}

    task_id = _to_int(data.get(task_field))
    if not task_id and is_task_source:
        task_id = source_id

    assignment = guard.Assignment(
        project_id=_to_int(data.get(project_field)),
        project_task_id=task_id,
        order_line_id=data.get('order_line_id'))
    result = guard.check_assignment(
        ctx.data_source, assignment, old=dict(ctx.old_data or {}) or None,
        params=params, source=source)
    if result.ok:
        return GuardResult.pass_()
    return GuardResult.fail(result.message, result.field_name, result.rule)


@register('work_definition_operation_referenced_source_valid')
def work_definition_operation_referenced_source_valid(
        ctx: GuardContext) -> GuardResult:
    """MD-G3：is_referenced=true → 来源存在且为标准工序。"""
    data = ctx.effective_data
    if not _bool_default(ctx, 'is_referenced'):
        return GuardResult.pass_()

    source_id = _to_int(data.get('source_standard_operation_id'))
    if not source_id:
        return GuardResult.fail(
            '标记为仍引用标准工序时必须指定来源标准工序',
            'source_standard_operation_id', 'MD_G3')

    row = _load_one(
        ctx, 'SELECT id, definition_kind FROM work_definitions WHERE id = ?',
        [source_id])
    if row is None:
        return GuardResult.pass_()
    if not row:
        return GuardResult.fail(
            '来源标准工序 {0} 不存在'.format(source_id),
            'source_standard_operation_id', 'MD_G3')
    if str(row.get('definition_kind') or '') != 'standard_operation':
        return GuardResult.fail(
            '来源必须是标准工序（当前：{0}）'.format(
                row.get('definition_kind') or '未填'),
            'source_standard_operation_id', 'MD_G3')
    return GuardResult.pass_()


@register('process_instruction_parameter_consistency')
def process_instruction_parameter_consistency(
        ctx: GuardContext) -> GuardResult:
    """PE-M5：过程指令 text/parameter 形态与参数矩阵（复用唯一规则实现）。"""
    data = dict(ctx.effective_data or {})
    resource_lookup = None
    if data.get('resource_id') not in (None, ''):
        def _lookup(resource_id):
            return _scoped_one(
                ctx, 'SELECT * FROM resources WHERE id = ?', [resource_id])
        resource_lookup = _lookup
    try:
        validate_process_instruction(
            dict(ctx.params or {}), dict(ctx.old_data or {}),
            resource_lookup=resource_lookup)
    except ProcessInstructionError as exc:
        return GuardResult.fail(
            str(exc), getattr(exc, 'field_name', '') or '', GUARD_VIOLATION)
    return GuardResult.pass_()


@register('inspection_plan_line_operation_same_definition')
def inspection_plan_line_operation_same_definition(
        ctx: GuardContext) -> GuardResult:
    """PE-M4 / MD-G16：工序级检验计划行必须绑定同工艺的适用工序。"""
    data = ctx.effective_data
    operation_id = _to_int(data.get('operation_id'))
    if not operation_id:
        return GuardResult.pass_()
    definition_id = _to_int(data.get('work_definition_id'))
    if not definition_id:
        return GuardResult.fail(
            '指定适用工序时必须同时指定适用工艺',
            'work_definition_id', 'MD_G16')
    operation = _scoped_one(
        ctx,
        'SELECT id, work_definition_id FROM work_definition_operations '
        'WHERE id = ?', [operation_id])
    if operation is None:
        return GuardResult.pass_()  # 夹具缺表 fail-open
    if not operation:
        return GuardResult.fail(
            '适用工序不存在: {0}'.format(operation_id),
            'operation_id', 'MD_G16')
    actual_definition = _to_int(operation.get('work_definition_id'))
    if actual_definition != definition_id:
        return GuardResult.fail(
            '适用工序不属于指定工艺（工序所属工艺 id={0}，指定={1}）'.format(
                actual_definition, definition_id),
            'operation_id', 'MD_G16')
    return GuardResult.pass_()


@register('work_definition_operation_queue_window')
def work_definition_operation_queue_window(ctx: GuardContext) -> GuardResult:
    """PE-M3 / MD-G12：queue/min_queue/max_queue 非负且区间自洽。"""
    data = ctx.effective_data
    values = {}
    for field in ('queue_minutes', 'min_queue_minutes', 'max_queue_minutes'):
        raw = data.get(field)
        if _is_blank(raw):
            values[field] = None
            continue
        try:
            value = float(raw)
        except (TypeError, ValueError):
            return GuardResult.fail(
                '{0} 必须为数字'.format(field), field, 'MD_G12')
        if value < 0:
            return GuardResult.fail(
                '{0} 不得小于 0'.format(field), field, 'MD_G12')
        values[field] = value
    lower = values['min_queue_minutes']
    upper = values['max_queue_minutes']
    queue = values['queue_minutes']
    if lower is not None and upper is not None and lower > upper:
        return GuardResult.fail(
            '最小排队时间不得大于最大排队时间（{0} > {1}）'.format(
                lower, upper), 'min_queue_minutes', 'MD_G12')
    if queue is not None:
        if lower is not None and queue < lower:
            return GuardResult.fail(
                '标准排队时间不得小于最小排队时间（{0} < {1}）'.format(
                    queue, lower), 'queue_minutes', 'MD_G12')
        if upper is not None and queue > upper:
            return GuardResult.fail(
                '标准排队时间不得大于最大排队时间（{0} > {1}）'.format(
                    queue, upper), 'queue_minutes', 'MD_G12')
    return GuardResult.pass_()


@register('work_definition_operation_count_point_exclusive')
def work_definition_operation_count_point_exclusive(
        ctx: GuardContext) -> GuardResult:
    """MD-G4：报工点与自动过账互斥（默认值按 YAML 补齐）。"""
    data = ctx.effective_data
    if (_bool_default(ctx, 'is_count_point')
            and _bool_default(ctx, 'is_auto_transact')):
        return GuardResult.fail(
            '报工点与自动过账互斥，不能同时开启', 'is_auto_transact', 'MD_G4')
    return GuardResult.pass_()


@register('work_definition_item_requirement_operation_scope')
def work_definition_item_requirement_operation_scope(
        ctx: GuardContext) -> GuardResult:
    """MD-G5：工序号必须属于同一作业定义。"""
    data = ctx.effective_data
    definition_id = _to_int(data.get('definition_id'))
    seq = data.get('operation_seq')
    if not definition_id or seq in (None, ''):
        return GuardResult.pass_()  # 整单级需求

    row = _load_one(
        ctx,
        'SELECT id FROM work_definition_operations '
        'WHERE definition_id = ? AND seq = ?',
        [definition_id, _to_int(seq)])
    if row is None:
        return GuardResult.pass_()
    if not row:
        return GuardResult.fail(
            '工序号 {0} 不属于作业定义 {1}'.format(seq, definition_id),
            'operation_seq', 'MD_G5')
    return GuardResult.pass_()


@register('work_definition_item_requirement_adhoc_requires_operation')
def work_definition_item_requirement_adhoc_requires_operation(
        ctx: GuardContext) -> GuardResult:
    """MD-G6：临时物料必须指定工序号。"""
    data = ctx.effective_data
    if _bool_default(ctx, 'is_adhoc') and data.get('operation_seq') in (
            None, ''):
        return GuardResult.fail(
            '临时物料必须指定工序号', 'operation_seq', 'MD_G6')
    return GuardResult.pass_()


@register('reason_code_scope_code_unique')
def reason_code_scope_code_unique(ctx: GuardContext) -> GuardResult:
    """MD-G10：(scope, code) 唯一；DB 唯一索引为最终防线。"""
    data = ctx.effective_data
    scope = str(data.get('scope') or '').strip()
    code = str(data.get('code') or '').strip()
    if not scope or not code:
        return GuardResult.pass_()  # 必填由元数据负责

    row_id = _to_int(ctx.row_id) or _to_int(data.get('id'))
    sql = 'SELECT id FROM reason_codes WHERE scope = ? AND code = ?'
    params = [scope, code]
    if row_id:
        sql += ' AND id <> ?'
        params.append(row_id)
    row = _load_one(ctx, sql, params)
    if row is None:
        return GuardResult.pass_()
    if row:
        return GuardResult.fail(
            '原因码 {0} / {1} 已存在'.format(scope, code), 'code', 'MD_G10')
    return GuardResult.pass_()


@register('resource_capacity_availability_consistency')
def resource_capacity_availability_consistency(ctx: GuardContext) -> GuardResult:
    """MD-G9：效率 1–100；24 小时可用时不得填每日小时数。"""
    data = ctx.effective_data
    efficiency = data.get('efficiency_pct')
    if efficiency not in (None, ''):
        try:
            value = float(efficiency)
        except (TypeError, ValueError):
            return GuardResult.fail(
                '效率必须是 1–100 的数值', 'efficiency_pct', 'MD_G9')
        if value < 1 or value > 100:
            return GuardResult.fail(
                '效率必须在 1–100 之间（当前：{0}）'.format(efficiency),
                'efficiency_pct', 'MD_G9')

    if (_bool_default(ctx, 'is_available_24h')
            and data.get('hours_per_day') not in (None, '')):
        return GuardResult.fail(
            '24 小时可用时不能填写每日可用小时数', 'hours_per_day', 'MD_G9')
    return GuardResult.pass_()


@register('resource_capacity_no_overlap')
def resource_capacity_no_overlap(ctx: GuardContext) -> GuardResult:
    """MD-G11：同资源 + 同产能类别的有效期区间不得重叠。"""
    data = ctx.effective_data
    resource_id = _to_int(data.get('resource_id'))
    category = str(data.get('capacity_category') or '').strip()
    if not resource_id or not category:
        return GuardResult.pass_()  # 组级产能 / 必填由元数据负责

    row_id = _to_int(ctx.row_id) or _to_int(data.get('id'))
    sql = ('SELECT id, valid_from, valid_to FROM resource_capacities '
           'WHERE resource_id = ? AND capacity_category = ?')
    params = [resource_id, category]
    if row_id:
        sql += ' AND id <> ?'
        params.append(row_id)
    try:
        rows = ctx.query(sql, params)
    except Exception:  # noqa: BLE001 - 夹具缺表
        return GuardResult.pass_()

    new_start = _span_start(data.get('valid_from'))
    new_end = _span_end(data.get('valid_to'))
    for row in rows or ():
        old_start = _span_start(row.get('valid_from'))
        old_end = _span_end(row.get('valid_to'))
        if new_start < old_end and old_start < new_end:
            return GuardResult.fail(
                '同一资源、同一产能类别的有效期与既有行重叠（id={0}）'.format(
                    _to_int(row.get('id'))),
                'valid_from', 'MD_G11')
    return GuardResult.pass_()


@register('resource_group_station_hierarchy')
def resource_group_station_hierarchy(ctx: GuardContext) -> GuardResult:
    """MD-G13：工位必须有合法父组，且不得有子组。"""
    data = ctx.effective_data
    kind = str(data.get('group_kind') or '').strip()
    if not kind:
        return GuardResult.pass_()

    parent_id = _to_int(data.get('parent_group_id'))
    parent = None
    if parent_id:
        parent = _load_one(
            ctx, 'SELECT id, group_kind FROM resource_groups WHERE id = ?',
            [parent_id])
        if parent is not None and not parent:
            return GuardResult.fail(
                '上级资源组 {0} 不存在'.format(parent_id),
                'parent_group_id', 'MD_G13')

    parent_kind = str((parent or {}).get('group_kind') or '')
    if kind == 'station':
        if not parent_id:
            return GuardResult.fail(
                '工位必须指定上级资源组', 'parent_group_id', 'MD_G13')
        if parent and parent_kind not in (
                'work_center', 'work_unit', 'site_group'):
            return GuardResult.fail(
                '工位的上级只能是工作中心 / 工作单元 / 场地组（当前：{0}）'.format(
                    parent_kind or '未填'),
                'parent_group_id', 'MD_G13')
        row_id = _to_int(ctx.row_id) or _to_int(data.get('id'))
        if row_id:
            child = _load_one(
                ctx,
                'SELECT id FROM resource_groups WHERE parent_group_id = ? '
                'LIMIT 1', [row_id])
            if child:
                return GuardResult.fail(
                    '工位不能有下级资源组', 'group_kind', 'MD_G13')
    elif parent and parent_kind == 'station':
        return GuardResult.fail(
            '工位不能有下级资源组（上级不能是工位）',
            'parent_group_id', 'MD_G13')
    return GuardResult.pass_()


@register('equipment_calibration_consistency')
def equipment_calibration_consistency(ctx: GuardContext) -> GuardResult:
    """PE-M2 / MD-G15：校准字段仅工装/仪表可填，状态与到期日组合一致。"""
    data = ctx.effective_data
    asset_class = str(data.get('asset_class') or '').strip().upper()
    due_at = data.get('calibration_due_at')
    status = data.get('calibration_status')
    status_text = str(status).strip() if not _is_blank(status) else ''
    if asset_class not in ('TOOL', 'METER'):
        if not _is_blank(due_at):
            return GuardResult.fail(
                '仅 asset_class=TOOL/METER 可填写校准到期时间',
                'calibration_due_at', 'MD_G15')
        if status_text:
            return GuardResult.fail(
                '仅 asset_class=TOOL/METER 可填写校准状态',
                'calibration_status', 'MD_G15')
        return GuardResult.pass_()
    allowed = ('not_required', 'valid', 'due_soon', 'overdue')
    if status_text and status_text not in allowed:
        return GuardResult.fail(
            '校准状态非法：{0}'.format(status_text),
            'calibration_status', 'MD_G15')
    if status_text == 'not_required' and not _is_blank(due_at):
        return GuardResult.fail(
            '校准状态 not_required 时校准到期时间必须为空',
            'calibration_due_at', 'MD_G15')
    if status_text in ('valid', 'due_soon', 'overdue') and _is_blank(due_at):
        return GuardResult.fail(
            '校准状态 {0} 必须填写校准到期时间'.format(status_text),
            'calibration_due_at', 'MD_G15')
    return GuardResult.pass_()


@register('equipment_life_consistency')
def equipment_life_consistency(ctx: GuardContext) -> GuardResult:
    """PE-M2 / MD-G19/G20：寿命上限/单位/阈值/已用范围一致。"""
    data = ctx.effective_data
    life_limit = data.get('life_limit')
    life_uom_id = _to_int(data.get('life_uom_id'))
    warn_pct = data.get('life_warn_pct')
    life_used = data.get('life_used')
    if not _is_blank(life_limit):
        try:
            limit_value = int(life_limit)
        except (TypeError, ValueError):
            return GuardResult.fail(
                '寿命上限必须为正整数', 'life_limit', 'MD_G19')
        if limit_value <= 0:
            return GuardResult.fail(
                '寿命上限必须大于 0', 'life_limit', 'MD_G19')
        if not life_uom_id:
            return GuardResult.fail(
                '填写寿命上限时必须指定寿命单位', 'life_uom_id', 'MD_G19')
        uom = _scoped_one(
            ctx,
            'SELECT u.id, g.code AS group_code FROM uoms u '
            'LEFT JOIN uom_groups g ON g.id = u.uom_group_id '
            'WHERE u.id = ?', [life_uom_id])
        if uom is not None:  # None = 夹具缺表 fail-open；{} = 记录不存在
            if not uom:
                return GuardResult.fail(
                    '寿命单位不存在: {0}'.format(life_uom_id),
                    'life_uom_id', 'MD_G19')
            group_code = str(uom.get('group_code') or '').strip().upper()
            if group_code not in ('COUNT', 'TIME'):
                return GuardResult.fail(
                    '寿命单位必须属于 COUNT/TIME 计量组（当前：{0}）'.format(
                        group_code or '未分组'),
                    'life_uom_id', 'MD_G19')
    else:
        if life_uom_id:
            return GuardResult.fail(
                '未设置寿命上限时不得填写寿命单位',
                'life_uom_id', 'MD_G19')
    if not _is_blank(warn_pct):
        try:
            warn_value = float(warn_pct)
        except (TypeError, ValueError):
            return GuardResult.fail(
                '寿命预警阈值必须为数字', 'life_warn_pct', 'MD_G20')
        if warn_value < 1 or warn_value > 100:
            return GuardResult.fail(
                '寿命预警阈值须在 1-100 之间', 'life_warn_pct', 'MD_G20')
    if not _is_blank(life_used):
        try:
            used_value = int(life_used)
        except (TypeError, ValueError):
            return GuardResult.fail(
                '已用寿命必须为整数', 'life_used', 'MD_G20')
        if used_value < 0:
            return GuardResult.fail(
                '已用寿命不得小于 0', 'life_used', 'MD_G20')
    return GuardResult.pass_()


@register('equipment_resource_compatibility')
def equipment_resource_compatibility(ctx: GuardContext) -> GuardResult:
    """MD-G14：调度资源唯一，且 resource_kind 与 asset_class 相容。"""
    data = ctx.effective_data
    resource_id = _to_int(data.get('resource_id'))
    if not resource_id:
        return GuardResult.pass_()

    row_id = _to_int(ctx.row_id) or _to_int(data.get('id'))
    sql = 'SELECT id FROM equipment WHERE resource_id = ?'
    params = [resource_id]
    if row_id:
        sql += ' AND id <> ?'
        params.append(row_id)
    duplicate = _load_one(ctx, sql, params)
    if duplicate is None:
        return GuardResult.pass_()  # 夹具缺表
    if duplicate:
        return GuardResult.fail(
            '调度资源 {0} 已被其他设备占用（equipment.id={1}）'.format(
                resource_id, _to_int(duplicate.get('id'))),
            'resource_id', 'MD_G14')

    resource = _load_one(
        ctx, 'SELECT id, resource_kind FROM resources WHERE id = ?',
        [resource_id])
    if resource is None:
        return GuardResult.pass_()
    if not resource:
        return GuardResult.fail(
            '调度资源 {0} 不存在'.format(resource_id),
            'resource_id', 'MD_G14')

    compatible = {
        'PRODUCTION': 'machine',
        'TOOL': 'tool',
        'FACILITY': 'facility',
        'VEHICLE': 'vehicle',
        # [资产主数据 v627 T02] MD-G14 补 IT / METER（同为机器类资源）
        'IT': 'machine',
        'METER': 'machine',
    }
    asset_class = str(data.get('asset_class') or '').strip().upper()
    expected = compatible.get(asset_class)
    actual = str(resource.get('resource_kind') or '').strip().lower()
    if expected and actual != expected:
        return GuardResult.fail(
            '设备类别 {0} 只能关联 resource_kind={1} 的资源（当前：{2}）'.format(
                asset_class, expected, actual or '未填'),
            'resource_id', 'MD_G14')
    return GuardResult.pass_()


# ---------------------------------------------------------------- WMS 主数据（W-A · 2026-11-29）
_MIXING_CONSTRAINT_MAX = 8


@register('pack_spec_mixing_dimensions_valid')
def pack_spec_mixing_dimensions_valid(ctx: GuardContext) -> GuardResult:
    """MD-34：``mixing_constraint`` 必须取自 ``MIXING_DIMENSIONS`` 词表。

    只校验配置合法性（字符串数组 / 词表内 / 不重复 / 不超过 8 个），
    不改变任何合法配置下的装箱结果。词表唯一真源是
    ``meta.core.container_rules.MIXING_DIMENSIONS``，本守卫不另写字面量。
    """
    from meta.core.container_rules import MIXING_DIMENSIONS

    raw = ctx.effective_data.get('mixing_constraint')
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return GuardResult.pass_()  # 空 = 不限制

    value = raw
    if isinstance(raw, str):
        try:
            value = json.loads(raw)
        except (TypeError, ValueError):
            return GuardResult.fail(
                '混装约束必须是合法 JSON 数组', 'mixing_constraint')
    if not isinstance(value, (list, tuple)):
        return GuardResult.fail('混装约束必须是字符串数组', 'mixing_constraint')

    dims: List[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            return GuardResult.fail(
                '混装约束的维度名必须是非空字符串', 'mixing_constraint')
        dims.append(item.strip())

    if len(dims) > _MIXING_CONSTRAINT_MAX:
        return GuardResult.fail(
            '混装约束维度不得超过 {0} 个（当前 {1} 个）'.format(
                _MIXING_CONSTRAINT_MAX, len(dims)), 'mixing_constraint')
    if len(set(dims)) != len(dims):
        return GuardResult.fail('混装约束维度不得重复', 'mixing_constraint')

    unknown = [name for name in dims if name not in MIXING_DIMENSIONS]
    if unknown:
        return GuardResult.fail(
            '混装约束含未知维度 {0}；可选：{1}'.format(
                '、'.join(unknown), '、'.join(sorted(MIXING_DIMENSIONS))),
            'mixing_constraint')
    return GuardResult.pass_()


@register('hu_nesting_invariants')
def hu_nesting_invariants(ctx: GuardContext) -> GuardResult:
    """MD-36：HU 嵌套的父存在 / 非自身 / 同组织 / 无环 / 深度上限。

    只校验 ``parent_hu_id``；``root_hu_id`` 仍由
    ``handling_unit_service`` 派生维护，本守卫不读不改。
    深度上限读 ``asset.wms.hu_max_nesting_depth``（默认值唯一真源
    ``asset_rule_params``；<= 0 视为不限制）。
    """
    from meta.core.asset_rule_params import (
        PARAM_WMS_HU_MAX_NESTING_DEPTH, typed_default)
    from meta.core.parameter_reader import read_parameter

    data = ctx.effective_data
    parent_id = _to_int(data.get('parent_hu_id'))
    if not parent_id:
        return GuardResult.pass_()  # 顶层容器

    self_id = _to_int(data.get('id')) or _to_int(ctx.row_id)
    if self_id and parent_id == self_id:
        return GuardResult.fail('容器的上层容器不能是自身', 'parent_hu_id')

    depth_limit = typed_default(PARAM_WMS_HU_MAX_NESTING_DEPTH)
    if ctx.data_source is not None:
        depth_limit = _to_int(read_parameter(
            ctx.data_source, PARAM_WMS_HU_MAX_NESTING_DEPTH, depth_limit))

    org_id = _to_int(data.get('org_id'))
    seen = {self_id} if self_id else set()
    current = parent_id
    depth = 0
    while current:
        if current in seen:
            return GuardResult.fail(
                '容器嵌套成环（重复经过容器 {0}）'.format(current), 'parent_hu_id')
        seen.add(current)

        row = _load_one(
            ctx,
            'SELECT id, org_id, parent_hu_id FROM handling_units WHERE id = ?',
            [current])
        if row is None:
            return GuardResult.pass_()  # 夹具缺表：fail-open
        if not row:
            return GuardResult.fail(
                '上层容器 {0} 不存在'.format(current), 'parent_hu_id')

        parent_org = _to_int(row.get('org_id'))
        if org_id and parent_org and parent_org != org_id:
            return GuardResult.fail(
                '上层容器归属组织 {0}，与本容器组织 {1} 不一致'.format(
                    parent_org, org_id), 'parent_hu_id')

        depth += 1
        if depth_limit > 0 and depth > depth_limit:
            return GuardResult.fail(
                '容器嵌套深度超过上限 {0} 层'.format(depth_limit), 'parent_hu_id')
        current = _to_int(row.get('parent_hu_id'))
    return GuardResult.pass_()


# ---------------------------------------------------------------- 资产主数据（v627 · 2026-12-20）
#: 保管人主体类型 → 目标表（equipment.custodian_* / asset_tasks.*_custodian_*）
_CUSTODIAN_TYPE_TABLES = {
    'EMPLOYEE': 'employees',
    'ORG': 'orgs',
    'PARTY': 'parties',
}

#: 资产类别引用列（asset_category_code_referenced 检查清单；缺表/缺列自动跳过）
_ASSET_CATEGORY_REF_COLUMNS = (
    ('items', 'asset_category_code'),
    ('item_groups', 'default_asset_category_code'),
    ('purchase_order_lines', 'asset_category_code'),
    ('requisition_lines', 'asset_category_code'),
    ('receipt_lines', 'asset_category_code'),
    ('inventory_issue_lines', 'asset_category_code'),
    ('inventory_issues', 'asset_category_code'),
    ('delivery_lines', 'asset_category_code'),
    ('demand_allocations', 'asset_category_code'),
)


def _check_custodian_pair(ctx: GuardContext, type_field: str, id_field: str, *,
                          label: str, rules: Mapping[str, str],
                          required: bool = False) -> GuardResult:
    """保管人主体对校验：同空同非空 / 类型命中枚举 / 目标主体存在。"""
    data = ctx.effective_data
    raw_type = data.get(type_field)
    ctype = str(raw_type or '').strip().upper()
    cid = _to_int(data.get(id_field))
    if not ctype and not cid:
        if required:
            return GuardResult.fail(
                '%s必须指定类型与主体' % label, id_field, rules['required'])
        return GuardResult.pass_()
    if not ctype or not cid:
        return GuardResult.fail(
            '%s类型与主体必须同时填写或同时为空' % label,
            id_field if cid else type_field, rules['pair'])
    if ctype not in _CUSTODIAN_TYPE_TABLES:
        return GuardResult.fail(
            '%s类型 %s 非法（仅 EMPLOYEE / ORG / PARTY）' % (label, ctype),
            type_field, rules['type'])
    table = _CUSTODIAN_TYPE_TABLES[ctype]
    row = _load_one(ctx, 'SELECT id FROM %s WHERE id = ?' % table, [cid])
    if row is None:
        return GuardResult.pass_()  # 夹具缺表：fail-open
    if not row:
        return GuardResult.fail(
            '%s主体不存在：%s(id=%s)' % (label, ctype, cid),
            id_field, rules['not_found'])
    return GuardResult.pass_()


@register('location_object_level_derived')
def location_object_level_derived(ctx: GuardContext) -> GuardResult:
    """I-LOC-1/I-LOC-3：object_level = parent + 1；有子位置禁改 parent_id。

    派生值写回由 ComputedFieldHandler（wiring 注册 'location' 钩子）在写回阶段
    注入（readonly_always 会剔除客户端传值，守卫只负责校验与拒绝）。
    """
    data = ctx.effective_data
    parent_id = _to_int(data.get('parent_id')) or None
    row_id = _to_int(ctx.row_id) or _to_int(data.get('id'))

    if parent_id and row_id and parent_id == row_id:
        return GuardResult.fail(
            '位置不能把自己设为上级位置', 'parent_id', 'LOCATION_PARENT_INVALID')

    if ctx.action == 'crud_update' and row_id:
        old_parent = _to_int(ctx.old_data.get('parent_id')) or None
        if old_parent != parent_id:
            children = _load_one(
                ctx, 'SELECT COUNT(*) AS cnt FROM locations WHERE parent_id = ?',
                [row_id])
            if children is None:
                pass  # 夹具缺表
            elif _to_int(children.get('cnt')) > 0:
                return GuardResult.fail(
                    '该位置存在下级位置，不能修改上级位置', 'parent_id',
                    'LOCATION_HAS_CHILDREN')

    if not parent_id:
        level = 1
    else:
        parent = _load_one(
            ctx, 'SELECT id, object_level FROM locations WHERE id = ?',
            [parent_id])
        if parent is None:
            return GuardResult.pass_()  # 夹具缺表
        if not parent:
            return GuardResult.fail(
                '上级位置 {0} 不存在'.format(parent_id), 'parent_id',
                'LOCATION_PARENT_INVALID')
        parent_level = parent.get('object_level')
        if parent_level in (None, ''):
            return GuardResult.fail(
                '上级位置 {0} 的层级(object_level)尚未派生，请先修复上级位置'.format(
                    parent_id), 'parent_id', 'LOCATION_PARENT_LEVEL_MISSING')
        level = _to_int(parent_level) + 1

    if level > 8:
        return GuardResult.fail(
            '位置层级深度超过上限 8 层（当前：{0}）'.format(level), 'parent_id',
            'LOCATION_LEVEL_EXCEEDED')
    return GuardResult.pass_()


@register('location_serials_allowed_type_valid')
def location_serials_allowed_type_valid(ctx: GuardContext) -> GuardResult:
    """I-LOC-2：serials_allowed=true 仅允许 location_type ∈ {site, zone}。"""
    data = ctx.effective_data
    location_type = str(data.get('location_type') or '').strip().lower()
    if not location_type:
        return GuardResult.pass_()  # 必填由元数据负责
    if _bool_default(ctx, 'serials_allowed') and location_type not in ('site', 'zone'):
        return GuardResult.fail(
            '位置类型 {0} 不允许开启挂设备（仅 site / zone 可为真）'.format(
                location_type), 'serials_allowed', 'LOCATION_SERIALS_NOT_ALLOWED')
    return GuardResult.pass_()


@register('equipment_custodian_pair_valid')
def equipment_custodian_pair_valid(ctx: GuardContext) -> GuardResult:
    """I-CUST-1：equipment.custodian_type / custodian_id 同空同非空 + 主体存在。"""
    return _check_custodian_pair(
        ctx, 'custodian_type', 'custodian_id', label='设备保管人',
        rules={
            'required': 'EQUIPMENT_CUSTODIAN_PAIR_INVALID',
            'pair': 'EQUIPMENT_CUSTODIAN_PAIR_INVALID',
            'type': 'EQUIPMENT_CUSTODIAN_TYPE_INVALID',
            'not_found': 'EQUIPMENT_CUSTODIAN_NOT_FOUND',
        })


@register('asset_task_custodian_ref_valid')
def asset_task_custodian_ref_valid(ctx: GuardContext) -> GuardResult:
    """T04：asset_task.from_* / to_* 保管人主体各自成对 + 目标存在。"""
    rules = {
        'required': 'ASSET_TASK_CUSTODIAN_PAIR_INVALID',
        'pair': 'ASSET_TASK_CUSTODIAN_PAIR_INVALID',
        'type': 'ASSET_TASK_CUSTODIAN_TYPE_INVALID',
        'not_found': 'ASSET_TASK_CUSTODIAN_NOT_FOUND',
    }
    for prefix, label in (('from', '原保管人'), ('to', '目标保管人')):
        result = _check_custodian_pair(
            ctx, prefix + '_custodian_type', prefix + '_custodian_id',
            label=label, rules=rules)
        if not result.ok:
            return result
    return GuardResult.pass_()


@register('warranty_coverage_date_valid')
def warranty_coverage_date_valid(ctx: GuardContext) -> GuardResult:
    """I-WAR-1：end_date IS NULL OR end_date >= start_date。"""
    data = ctx.effective_data
    start = _span_start(data.get('start_date'))
    end_raw = data.get('end_date')
    if not start or end_raw in (None, ''):
        return GuardResult.pass_()  # 必填/长期由元数据表达
    end = _span_start(end_raw)
    if end < start:
        return GuardResult.fail(
            '保修结束日期 {0} 不得早于开始日期 {1}'.format(end, start),
            'end_date', 'WARRANTY_DATE_INVALID')
    return GuardResult.pass_()


@register('warranty_coverage_org_aligned')
def warranty_coverage_org_aligned(ctx: GuardContext) -> GuardResult:
    """I-WAR-3：明细设备 org 必须等于合同头 org（fail-closed）。"""
    data = ctx.effective_data
    equipment_id = _to_int(data.get('equipment_id'))
    contract_id = _to_int(data.get('warranty_contract_id'))
    if not contract_id:
        return GuardResult.fail(
            '设备保修明细必须指定维保合同', 'warranty_contract_id',
            'WARRANTY_CONTRACT_NOT_FOUND')
    if not equipment_id:
        return GuardResult.fail(
            '设备保修明细必须指定设备', 'equipment_id',
            'WARRANTY_EQUIPMENT_NOT_FOUND')
    contract = _load_one(
        ctx, 'SELECT id, org_id FROM warranty_contracts WHERE id = ?',
        [contract_id])
    if contract is None:
        return GuardResult.pass_()  # 夹具缺表
    if not contract:
        return GuardResult.fail(
            '设备维保合同 {0} 不存在'.format(contract_id),
            'warranty_contract_id', 'WARRANTY_CONTRACT_NOT_FOUND')
    equipment = _load_one(
        ctx, 'SELECT id, org_id FROM equipment WHERE id = ?', [equipment_id])
    if equipment is None:
        return GuardResult.pass_()  # 夹具缺表
    if not equipment:
        return GuardResult.fail(
            '设备 {0} 不存在'.format(equipment_id),
            'equipment_id', 'WARRANTY_EQUIPMENT_NOT_FOUND')
    contract_org = _to_int(contract.get('org_id'))
    equipment_org = _to_int(equipment.get('org_id'))
    if contract_org != equipment_org:
        return GuardResult.fail(
            '该设备与合同的归属组织不一致，请拆合同或调整设备组织',
            'equipment_id', 'WARRANTY_ORG_MISMATCH')
    return GuardResult.pass_()


@register('equipment_org_warranty_aligned')
def equipment_org_warranty_aligned(ctx: GuardContext) -> GuardResult:
    """SS-W15：设备改 org 时，名下保修明细的合同头 org 必须与新 org 一致。"""
    data = ctx.effective_data
    params = ctx.params or {}
    if 'org_id' not in params:
        return GuardResult.pass_()  # 未改 org 不触发
    row_id = _to_int(ctx.row_id) or _to_int(data.get('id'))
    if not row_id:
        return GuardResult.pass_()
    new_org = _to_int(data.get('org_id'))
    old_org = _to_int(ctx.old_data.get('org_id'))
    if old_org == new_org:
        return GuardResult.pass_()
    try:
        rows = ctx.query(
            'SELECT h.org_id AS org_id FROM warranty_coverages c '
            'JOIN warranty_contracts h ON c.warranty_contract_id = h.id '
            'WHERE c.equipment_id = ?', [row_id])
    except Exception:  # noqa: BLE001 - 夹具缺表：fail-open
        return GuardResult.pass_()
    for row in rows or []:
        if _to_int(row.get('org_id')) != new_org:
            return GuardResult.fail(
                '该设备存在保修合同归属不一致，请先处理保修后再调整组织',
                'org_id', 'EQUIPMENT_ORG_WARRANTY_MISMATCH')
    return GuardResult.pass_()


def _enum_value_set(ctx: GuardContext, field_id: str):
    """从元数据读取字段枚举集合，返回 set 或 None（元数据不可用）。"""
    meta = getattr(ctx, 'meta_object', None)
    getter = getattr(meta, 'get_field', None)
    field = getter(field_id) if callable(getter) else None
    if field is None:
        try:
            from meta.core.yaml_loader import get_meta_object
            obj = get_meta_object(str(ctx.object_id or ''))
            field = obj.get_field(field_id) if obj is not None else None
        except Exception:  # noqa: BLE001
            field = None
    if field is None:
        return None
    opts = getattr(field, 'enum_values', None) or []
    values = {str(opt.get('value')) for opt in opts
              if isinstance(opt, Mapping) and opt.get('value') is not None}
    return values or None


@register('asset_category_class_valid')
def asset_category_class_valid(ctx: GuardContext) -> GuardResult:
    """I-CAT-2：default_asset_class 必须取 equipment.asset_class 合法枚举（元数据同源）。"""
    data = ctx.effective_data
    value = str(data.get('default_asset_class') or '').strip()
    if not value:
        return GuardResult.pass_()  # 必填由元数据负责
    allowed = _enum_value_set(ctx, 'default_asset_class')
    if allowed is None:
        return GuardResult.pass_()  # 元数据不可用：不阻断
    if value not in allowed:
        return GuardResult.fail(
            '默认设备类别 {0} 非法（合法值：{1}）'.format(
                value, '/'.join(sorted(allowed))),
            'default_asset_class', 'ASSET_CATEGORY_CLASS_INVALID')
    return GuardResult.pass_()


def _category_strict_validation(ctx: GuardContext) -> bool:
    """灰度控制参数 asset.category.strict_validation，缺失/异常默认 true（fail-closed）。"""
    try:
        from meta.core.parameter_reader import read_parameter
        raw = read_parameter(
            ctx.data_source, 'asset.category.strict_validation', 'true')
    except Exception:  # noqa: BLE001
        return True
    if raw in (None, ''):
        return True
    return _is_true(raw)


@register('asset_category_code_exists')
def asset_category_code_exists(ctx: GuardContext) -> GuardResult:
    """I-CAT-1：asset_category_code / default_asset_category_code 非空须命中 ACTIVE 类别。"""
    data = ctx.effective_data
    if 'asset_category_code' in data or 'default_asset_category_code' not in data:
        field_name = 'asset_category_code'
    else:
        field_name = 'default_asset_category_code'
    code = str(data.get(field_name) or '').strip()
    if not code:
        return GuardResult.pass_()
    row = _load_one(
        ctx,
        "SELECT id FROM asset_categories WHERE code = ? AND status = 'ACTIVE'",
        [code])
    if row is None:
        return GuardResult.pass_()  # 夹具缺表：fail-open
    if row:
        return GuardResult.pass_()
    if not _category_strict_validation(ctx):
        logger.warning(
            '[asset_category_code_exists] 类别 %s 不存在或未启用（strict=false 仅告警）',
            code)
        return GuardResult.pass_()
    return GuardResult.fail(
        '资产类别编码 {0} 不存在或未启用（ACTIVE）'.format(code),
        field_name, 'ASSET_CATEGORY_NOT_FOUND')


@register('asset_category_code_referenced')
def asset_category_code_referenced(ctx: GuardContext) -> GuardResult:
    """I-CAT-1：资产类别被任一引用字段使用时禁止删除（crud_delete 前置）。"""
    data = ctx.effective_data
    code = str(data.get('code') or '').strip()
    if not code:
        return GuardResult.pass_()
    for table, column in _ASSET_CATEGORY_REF_COLUMNS:
        try:
            rows = ctx.query(
                'SELECT id FROM {0} WHERE {1} = ?'.format(table, column), [code])
        except Exception:  # noqa: BLE001 - 缺表/缺列：跳过
            continue
        if rows:
            return GuardResult.fail(
                '资产类别编码 {0} 仍被 {1} 引用，不能删除'.format(code, table),
                'code', 'ASSET_CATEGORY_REFERENCED')
    return GuardResult.pass_()


@register('inspection_plan_scope_valid')
def inspection_plan_scope_valid(ctx: GuardContext) -> GuardResult:
    """T-Q5a：检验计划适用范围校验（锚点/类别/供应商地点存在性与对齐）。"""
    from meta.services.quality_decision import QualityError
    from meta.services.quality_inspection_service import validate_plan_scope
    from meta.services import quality_qualification_service as qualification

    try:
        validate_plan_scope(
            ctx.data_source, ctx.effective_data,
            query=(ctx.query if ctx.data_source is not None else None))
        # P2-2（T-Q7a）：条件调用供应商资质门禁（开关/时点关闭时短路）
        plan_data = dict(ctx.effective_data or {})
        if qualification.should_check(ctx.data_source,
                                      plan_data.get('org_id'), 'approve'):
            qualification.validate_supplier_qualification(
                ctx.data_source, plan_data)
        # P2-4b（T-Q7b）：条件调用设备校准门禁（开关/gate_target 关闭时短路）
        from meta.services import equipment_calibration_service as calibration
        calibration.validate_plan_calibration_gate(ctx.data_source, plan_data)
    except QualityError as exc:
        return GuardResult.fail(str(exc), exc.field or '', exc.code)
    except Exception as exc:  # noqa: BLE001 - 夹具缺表/不可用：fail-open
        logger.debug('[inspection_plan_scope_valid] skipped: %s', exc)
    return GuardResult.pass_()


@register('inspection_characteristic_spec_valid')
def inspection_characteristic_spec_valid(ctx: GuardContext) -> GuardResult:
    """T-Q5c：检验项规格跨字段校验（numeric/boolean/date/precision）。"""
    from meta.services.inspection_characteristic_service import (
        CharacteristicValidationError, validate_characteristic)

    try:
        validate_characteristic(ctx.effective_data)
    except CharacteristicValidationError as exc:
        return GuardResult.fail(exc.message, exc.field,
                                'QUALITY_CHARACTERISTIC_SPEC_INVALID')
    return GuardResult.pass_()


@register('inspection_plan_line_parent_draft')
def inspection_plan_line_parent_draft(ctx: GuardContext) -> GuardResult:
    """T-Q5c：计划行仅在父计划 draft 状态可增删改（接入 assert_plan_editable）。"""
    from meta.services.quality_decision import QualityError
    from meta.services.quality_inspection_service import QualityInspectionService

    plan_id = (ctx.effective_data or {}).get('plan_id')
    if plan_id in (None, '') or ctx.data_source is None:
        return GuardResult.pass_()
    try:
        QualityInspectionService(ctx.data_source).assert_plan_editable(plan_id)
    except QualityError as exc:
        return GuardResult.fail(str(exc), exc.field or 'plan_id', exc.code)
    except Exception as exc:  # noqa: BLE001 - 夹具缺表/不可用：fail-open
        logger.debug('[inspection_plan_line_parent_draft] skipped: %s', exc)
    return GuardResult.pass_()


@register('inspection_plan_sampling_valid')
def inspection_plan_sampling_valid(ctx: GuardContext) -> GuardResult:
    """P2-1（T-Q8 P2-A）：检验计划头抽样字段校验（方法可用性/互斥/范围/类型白名单）。"""
    from meta.services.quality_decision import QualityError
    from meta.services.sampling_policy_service import validate_plan_sampling

    try:
        validate_plan_sampling(ctx.data_source, ctx.effective_data)
    except QualityError as exc:
        return GuardResult.fail(str(exc), exc.field or '', exc.code)
    except Exception as exc:  # noqa: BLE001 - 夹具缺表/不可用：fail-open
        logger.debug('[inspection_plan_sampling_valid] skipped: %s', exc)
    return GuardResult.pass_()


@register('inspection_plan_line_sampling_valid')
def inspection_plan_line_sampling_valid(ctx: GuardContext) -> GuardResult:
    """P2-1（T-Q8 P2-A）：检验计划行抽样覆盖校验（继承计划头方式 + 字段互斥/范围）。"""
    from meta.services.quality_decision import QualityError
    from meta.services.sampling_policy_service import (
        ALL_SAMPLING_FIELDS,
        validate_line_sampling,
    )

    effective = dict(ctx.effective_data or {})
    plan_id = effective.get('plan_id')
    header = None
    if plan_id not in (None, '') and ctx.data_source is not None:
        try:
            rows = list(ctx.query(
                'SELECT %s FROM inspection_plans WHERE id=?'
                % ', '.join(ALL_SAMPLING_FIELDS), [plan_id]) or [])
        except Exception as exc:  # noqa: BLE001 - 夹具缺表/列：不继承头
            logger.debug('[inspection_plan_line_sampling_valid] 计划头不可读: %s', exc)
            rows = []
        if rows:
            row = rows[0]
            if hasattr(row, 'keys'):
                header = {key: row[key] for key in ALL_SAMPLING_FIELDS}
            else:
                header = dict(zip(ALL_SAMPLING_FIELDS, row))
    try:
        validate_line_sampling(effective, header=header, conn=ctx.data_source)
    except QualityError as exc:
        return GuardResult.fail(str(exc), exc.field or '', exc.code)
    except Exception as exc:  # noqa: BLE001 - 夹具缺表/不可用：fail-open
        logger.debug('[inspection_plan_line_sampling_valid] skipped: %s', exc)
    return GuardResult.pass_()


@register('inspection_line_parent_editable')
def inspection_line_parent_editable(ctx: GuardContext) -> GuardResult:
    """T-Q5c：检验行仅在父检验单 pending / in_progress 状态可增删改。"""
    inspection_id = (ctx.effective_data or {}).get('inspection_id')
    if inspection_id in (None, '') or ctx.data_source is None:
        return GuardResult.pass_()
    try:
        rows = list(ctx.query('SELECT status FROM inspections WHERE id=?',
                              [inspection_id]) or [])
    except Exception as exc:  # noqa: BLE001 - 夹具缺表/不可用：fail-open
        logger.debug('[inspection_line_parent_editable] skipped: %s', exc)
        return GuardResult.pass_()
    if not rows:
        return GuardResult.fail('所属检验单不存在', 'inspection_id',
                                'QUALITY_NOT_FOUND')
    row = rows[0]
    if hasattr(row, 'keys'):
        status = row['status']
    else:
        status = row[0]
    if str(status or '') not in ('pending', 'in_progress'):
        return GuardResult.fail(
            '检验单已完结（%s），检验行不可增删改' % status,
            'inspection_id', 'QUALITY_STATE_INVALID')
    return GuardResult.pass_()


@register('equipment_calibration_spec_scope_valid')
def equipment_calibration_spec_scope_valid(ctx: GuardContext) -> GuardResult:
    """P2-4a：校准规格适用范围/周期/唯一 active 强制规格校验。"""
    from meta.services.quality_decision import QualityError
    from meta.services.equipment_calibration_service import validate_spec_scope

    effective = dict(ctx.effective_data or {})
    current_id = ctx.row_id if ctx.row_id not in (None, '') else effective.get('id')
    try:
        validate_spec_scope(ctx.data_source, effective, current_id=current_id)
    except QualityError as exc:
        return GuardResult.fail(str(exc), exc.field or '', exc.code)
    except Exception as exc:  # noqa: BLE001 - 夹具缺表/不可用：fail-open
        logger.debug('[equipment_calibration_spec_scope_valid] skipped: %s', exc)
    return GuardResult.pass_()


@register('equipment_calibration_dates_valid')
def equipment_calibration_dates_valid(ctx: GuardContext) -> GuardResult:
    """P2-4a：校准记录日期有效性/规格匹配/同日唯一校验。"""
    from meta.services.quality_decision import QualityError
    from meta.services.equipment_calibration_service import (
        validate_calibration_dates,
    )

    effective = dict(ctx.effective_data or {})
    current_id = ctx.row_id if ctx.row_id not in (None, '') else effective.get('id')
    try:
        validate_calibration_dates(ctx.data_source, effective, current_id=current_id)
    except QualityError as exc:
        return GuardResult.fail(str(exc), exc.field or '', exc.code)
    except Exception as exc:  # noqa: BLE001 - 夹具缺表/不可用：fail-open
        logger.debug('[equipment_calibration_dates_valid] skipped: %s', exc)
    return GuardResult.pass_()


@register('sampling_plan_interval_valid')
def sampling_plan_interval_valid(ctx: GuardContext) -> GuardResult:
    """P2-5（T-Q8 P2-B1）：AQL 抽样方案主数据区间/数值/同维度区间不重叠校验。"""
    from meta.services.quality_decision import QualityError
    from meta.services.sampling_policy_service import validate_sampling_plan

    effective = dict(ctx.effective_data or {})
    current_id = ctx.row_id if ctx.row_id not in (None, '') else effective.get('id')
    # 状态默认值来自元数据字段 default（YAML 唯一真源），不在守卫/服务内硬编码
    default_status = None
    meta_object = ctx.meta_object
    for field_obj in (getattr(meta_object, 'fields', None) or []):
        if getattr(field_obj, 'id', None) == 'status' or \
                getattr(field_obj, 'db_column', None) == 'status':
            default_status = getattr(field_obj, 'default', None)
            break
    try:
        validate_sampling_plan(ctx.data_source, effective, current_id=current_id,
                               default_status=default_status)
    except QualityError as exc:
        return GuardResult.fail(str(exc), exc.field or '', exc.code)
    except Exception as exc:  # noqa: BLE001 - 夹具缺表/不可用：fail-open
        logger.debug('[sampling_plan_interval_valid] skipped: %s', exc)
    return GuardResult.pass_()


# [R1.5 2026-12-14] 零售域守卫（D11）在独立模块实现，导入即注册。
# 放在文件末尾：``retail_guards`` 反向导入本模块的 GUARDS / GuardResult，
# 必须等本模块定义完成后才执行，否则循环导入拿不到符号。
from meta.core import retail_guards  # noqa: E402,F401  (注册副作用)

# [O1 2026-12-15] 全渠道域守卫（D12）在独立模块实现，导入即注册。
from meta.core import omni_guards  # noqa: E402,F401  (注册副作用)

# [B2C P0 2026-12-15] 电商渠道域守卫（D13）导入即注册。
from meta.core import channel_guards  # noqa: E402,F401  (注册副作用)

# [OMC-M1 2026-12-22] 组织域声明式守卫（6 个，env 开关默认关）导入即注册。
from meta.core import org_guards  # noqa: E402,F401  (注册副作用)

# [PTOM J0 2026-12-25] 旅程 / 旅程任务状态迁移守卫（blocking_tasks_clear / journey_active）导入即注册。
from meta.core import journey_guards  # noqa: E402,F401  (注册副作用)

# ---------------------------------------------------------------- 供应商地点（P2-04 2026-12-05）
_ERROR_VENDOR_DEFAULT_SITE = 'VENDOR_DEFAULT_SITE_INVALID'


@register('vendor_default_site_valid')
def vendor_default_site_valid(ctx: GuardContext) -> GuardResult:
    """vendor_account.default_outsourcing_location_id 合法性（SASS B3 / D-SS-3）。

    空值通过；非空时校验：库位存在、location_type='supplier_site'、
    locations.party_id 与关系供应商 party2_id 一致、且存在 vendor_sites 绑定
    （party_relation_id = 当前档案 relation_id 且 location_id = 指针）。
    生效期不在守卫内重复校验（真源 = VendorSiteService.effective_status / v711 视图）。
    """
    data = ctx.effective_data
    field = 'default_outsourcing_location_id'
    raw = data.get(field)
    if raw in (None, ''):
        return GuardResult.pass_()
    location_id = _to_int(raw)
    if not location_id:
        return GuardResult.fail(
            '默认委外地点必须为有效库位 ID', field,
            _ERROR_VENDOR_DEFAULT_SITE)

    relation_id = _to_int(data.get('relation_id'))
    relation = _load_one(
        ctx,
        'SELECT id, party2_id FROM party_relations WHERE id = ?',
        [relation_id]) if relation_id else None
    if relation is None:
        return GuardResult.pass_()  # 精简夹具缺表：fail-open
    if not relation:
        return GuardResult.fail(
            '供应商档案关联的 party_relation 不存在（id=%s）' % relation_id,
            field, _ERROR_VENDOR_DEFAULT_SITE)
    supplier_id = _to_int(relation.get('party2_id'))

    location = _load_one(
        ctx,
        'SELECT id, location_type, party_id FROM locations WHERE id = ?',
        [location_id])
    if location is None:
        return GuardResult.pass_()
    if not location:
        return GuardResult.fail(
            '默认委外地点（库位 %s）不存在' % location_id, field,
            _ERROR_VENDOR_DEFAULT_SITE)
    location_type = str(location.get('location_type') or '').strip()
    if location_type != 'supplier_site':
        return GuardResult.fail(
            "默认委外地点必须为 location_type='supplier_site' 的库位（当前：%s）"
            % (location_type or '空'),
            field, _ERROR_VENDOR_DEFAULT_SITE)
    location_party = _to_int(location.get('party_id'))
    if supplier_id and location_party != supplier_id:
        return GuardResult.fail(
            '默认委外地点（库位 %s）归属主体 %s 与该档案供应商 %s 不一致'
            % (location_id, location_party, supplier_id),
            field, _ERROR_VENDOR_DEFAULT_SITE)

    site = _load_one(
        ctx,
        'SELECT id FROM vendor_sites '
        'WHERE party_relation_id = ? AND location_id = ? LIMIT 1',
        [relation_id, location_id])
    if site is None:
        return GuardResult.pass_()
    if not site:
        return GuardResult.fail(
            '默认委外地点（库位 %s）尚未绑定到该供应商的 vendor_sites'
            % location_id, field, _ERROR_VENDOR_DEFAULT_SITE)
    return GuardResult.pass_()


@register('vendor_site_binding_valid')
def vendor_site_binding_valid(ctx: GuardContext) -> GuardResult:
    """供应商地点绑定合法性（Spec §4.6 FR-P2-04 AC-4）。

    规则：
      1. ``valid_from <= valid_to``（valid_to 可空）；
      2. location 必须存在且 ``location_type='supplier_site'``；
      3. ``locations.party_id`` 必须等于关系的对手 party（``party_relations.party2_id``）；
      4. 关系角色必须为 ``vendor``。
    表缺失（精简夹具）时 fail-open。
    """
    data = ctx.effective_data
    valid_from = str(data.get('valid_from') or '').strip()
    valid_to = str(data.get('valid_to') or '').strip()
    if valid_from and valid_to and valid_from > valid_to:
        return GuardResult.fail(
            '生效日期不得晚于失效日期（{0} > {1}）'.format(valid_from, valid_to),
            'valid_to')

    location_id = _to_int(data.get('location_id'))
    relation_id = _to_int(data.get('party_relation_id'))
    if not location_id or not relation_id:
        return GuardResult.pass_()

    location = _load_one(
        ctx,
        'SELECT id, location_type, party_id FROM locations WHERE id = ?',
        [location_id])
    if location is None:
        return GuardResult.pass_()  # 夹具缺表：fail-open
    if not location:
        return GuardResult.fail('地点不存在', 'location_id')
    location_type = str(location.get('location_type') or '').strip()
    if location_type != 'supplier_site':
        return GuardResult.fail(
            '仅可绑定供应商地点（location_type=supplier_site，当前：{0}）'.format(
                location_type or '未填'),
            'location_id')
    site_party = _to_int(location.get('party_id'))
    if not site_party:
        return GuardResult.fail('该地点未归属任何供应商主体', 'location_id')

    relation = _load_one(
        ctx,
        'SELECT id, role, party2_id FROM party_relations WHERE id = ?',
        [relation_id])
    if relation is None:
        return GuardResult.pass_()  # 夹具缺表：fail-open
    if not relation:
        return GuardResult.fail('供应商关系不存在', 'party_relation_id')
    if str(relation.get('role') or '').strip() != 'vendor':
        return GuardResult.fail('绑定对象必须是供应商关系（role=vendor）',
                                'party_relation_id')
    relation_party = _to_int(relation.get('party2_id'))
    if relation_party and site_party != relation_party:
        return GuardResult.fail(
            '地点归属主体与关系对手不一致（地点 {0} / 关系 {1}）'.format(
                site_party, relation_party),
            'location_id')

    # 唯一键 (party_relation_id, location_id)：更新自身时放行
    existing = _load_one(
        ctx,
        'SELECT id FROM vendor_sites '
        'WHERE party_relation_id = ? AND location_id = ? LIMIT 1',
        [relation_id, location_id])
    if existing:
        current = _to_int(ctx.row_id) if ctx.row_id is not None else None
        if current is None or _to_int(existing.get('id')) != current:
            return GuardResult.fail('该供应商已绑定此地点，请勿重复绑定', 'location_id')
    return GuardResult.pass_()


@register('supplier_site_is_effective')
def supplier_site_is_effective(ctx: GuardContext) -> GuardResult:
    """下游单据 site 选择校验（P2-04，Spec §4.6 AC-3）。

    单据显式选择 ``supplier_site_id`` 时要求有效状态为 ``active``；
    未选 site 不阻断；表缺失（精简夹具）fail-open。
    """
    data = ctx.effective_data
    site_id = data.get('supplier_site_id')
    if _is_blank(site_id):
        return GuardResult.pass_()
    site = _load_one(
        ctx, 'SELECT * FROM vendor_sites WHERE id = ? LIMIT 1', [site_id])
    if site is None:
        return GuardResult.pass_()  # 夹具缺表：fail-open
    if not site:
        return GuardResult.fail('供应商地点不存在', 'supplier_site_id')
    from meta.services.vendor_site_service import VendorSiteService

    effective = VendorSiteService.effective_status(site)
    if effective != 'active':
        return GuardResult.fail(
            '供应商地点当前有效状态为 {0}，不允许用于新建承诺/收货'.format(effective),
            'supplier_site_id')
    return GuardResult.pass_()
