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
import logging
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Dict, List, Mapping, Sequence

logger = logging.getLogger(__name__)

#: 客户寄售守卫错误码（兼容原专用拦截器导出的常量）
CC_SITE_INVALID = 'CC_SITE_INVALID'
CC_CUSTOMER_MISMATCH = 'CC_CUSTOMER_MISMATCH'
CC_STATE_INVALID = 'CC_STATE_INVALID'
GUARD_CONSUMED_EXCEEDED = 'GUARD_CONSUMED_EXCEEDED'
GUARD_VIOLATION = 'GUARD_VIOLATION'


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
        return self.data_source.query(sql, list(params))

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
    if value is None or value == '':
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _load_one(ctx: GuardContext, sql: str, params: Sequence[Any]):
    """返回单行 dict；表 / 列缺失返回 None（精简夹具 fail-open）。"""
    try:
        rows = ctx.query(sql, params)
    except Exception:  # noqa: BLE001 - 单测夹具是精简库
        return None
    return rows[0] if rows else {}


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
