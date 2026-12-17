# -*- coding: utf-8 -*-
"""全渠道（O1）守卫实现 — 导入即注册到 guard_registry.GUARDS。

依据: docs/specs/spec-omnichannel-module-scope-2026-12-15.md §2.2 / §2.3 / §2.4.1
"""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from meta.core.coercion import as_float, as_int
from meta.core.guard_registry import GuardContext, GuardResult, register
from meta.core.omni_rules_dsl import (
    validate_action, validate_condition, RULE_TYPES, CHANNELS,
)

_FALSE_LITERALS = frozenset({'0', 'false', 'no', 'n', 'off', ''})


def _to_int(value: Any) -> int:
    return as_int(value, default=0)


def _is_true(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(value).strip().lower() not in _FALSE_LITERALS


def _query_row(ctx: GuardContext, sql: str, params: Sequence[Any]):
    try:
        rows = ctx.query(sql, params)
    except Exception:  # noqa: BLE001 - 精简夹具缺表 fail-open
        return None
    return rows[0] if rows else {}


def _validate_profile(ctx: GuardContext, data: Mapping) -> GuardResult:
    location_id = _to_int(data.get('location_id'))
    org_id = _to_int(data.get('org_id'))
    if location_id and org_id:
        row = _query_row(
            ctx,
            'SELECT id, org_id, status FROM locations WHERE id = ?',
            [location_id],
        )
        if row:
            loc_org = _to_int(row.get('org_id'))
            if loc_org and loc_org != org_id:
                return GuardResult.fail(
                    '档案组织与 location.org_id 不一致（G-LFP-1）', 'org_id',
                    rule='OMNI_ORG_SCOPE_MISMATCH')
            if str(row.get('status') or '') != 'active' and \
                    str(data.get('status') or 'active') == 'active':
                return GuardResult.fail(
                    'location 非 active，不可启用履约档案（G-LFP-1）', 'location_id',
                    rule='OMNI_LOCATION_INACTIVE')

    ownership = str(data.get('ownership_type') or 'direct')
    share_policy = str(data.get('share_policy') or 'excluded')
    if share_policy == 'shared' and ownership in (
            'franchise', 'consignment', 'agency'):
        return GuardResult.fail(
            '加盟/寄售/代理门店不可声明 share_policy=shared（G-LFP-2）',
            'share_policy', rule='OMNI_SHARE_OWNERSHIP_FORBIDDEN')

    bopis = _is_true(data.get('is_bopis_enabled'))
    curbside = _is_true(data.get('is_curbside_enabled'))
    instant = _is_true(data.get('is_instant_delivery_enabled'))
    ship_from_store = _is_true(data.get('is_ship_from_store_enabled'))
    if curbside and not bopis:
        return GuardResult.fail(
            'curbside_enabled=true 需 bopis_enabled=true（G-LFP-3）',
            'is_curbside_enabled', rule='OMNI_CAPABILITY_DEPENDENCY')
    if instant and not ship_from_store:
        return GuardResult.fail(
            'instant_delivery_enabled=true 需 ship_from_store_enabled=true（G-LFP-3）',
            'is_instant_delivery_enabled', rule='OMNI_CAPABILITY_DEPENDENCY')

    handling = _to_int(data.get('handling_time_minutes'))
    if handling < 0:
        return GuardResult.fail(
            'handling_time_minutes 不可为负（G-LFP-4）',
            'handling_time_minutes', rule='OMNI_CAPACITY_NEGATIVE')
    capacity = data.get('daily_capacity_qty')
    max_open = data.get('max_open_orders')
    if capacity is not None and _to_int(capacity) < 0:
        return GuardResult.fail(
            'daily_capacity_qty 不可为负（G-LFP-4）',
            'daily_capacity_qty', rule='OMNI_CAPACITY_NEGATIVE')
    if max_open is not None and _to_int(max_open) < 0:
        return GuardResult.fail(
            'max_open_orders 不可为负（G-LFP-4）',
            'max_open_orders', rule='OMNI_CAPACITY_NEGATIVE')
    if capacity is not None and max_open is not None and \
            _to_int(capacity) == 0 and _to_int(max_open) == 0:
        return GuardResult.fail(
            'daily_capacity_qty 与 max_open_orders 不可同时为 0（G-LFP-4）',
            'daily_capacity_qty', rule='OMNI_CAPACITY_NEGATIVE')
    return GuardResult.pass_()


@register('omni_profile_location_org_matches')
def omni_profile_location_org_matches(ctx: GuardContext) -> GuardResult:
    """G-LFP-1：档案 org_id 必须与 location.org_id 一致；启用时 location 必须 active。"""
    return _validate_profile(ctx, ctx.effective_data)


@register('omni_profile_share_policy_ownership')
def omni_profile_share_policy_ownership(ctx: GuardContext) -> GuardResult:
    """G-LFP-2：加盟/寄售/代理不可 shared。"""
    data = ctx.effective_data
    ownership = str(data.get('ownership_type') or 'direct')
    share_policy = str(data.get('share_policy') or 'excluded')
    if share_policy == 'shared' and ownership in (
            'franchise', 'consignment', 'agency'):
        return GuardResult.fail(
            '加盟/寄售/代理门店不可声明 share_policy=shared（G-LFP-2）',
            'share_policy', rule='OMNI_SHARE_OWNERSHIP_FORBIDDEN')
    return GuardResult.pass_()


@register('omni_profile_capability_dependency')
def omni_profile_capability_dependency(ctx: GuardContext) -> GuardResult:
    """G-LFP-3：能力依赖（curbside ⇒ bopis；instant ⇒ ship_from_store）。"""
    data = ctx.effective_data
    if _is_true(data.get('is_curbside_enabled')) and \
            not _is_true(data.get('is_bopis_enabled')):
        return GuardResult.fail(
            'curbside_enabled=true 需 bopis_enabled=true（G-LFP-3）',
            'is_curbside_enabled', rule='OMNI_CAPABILITY_DEPENDENCY')
    if _is_true(data.get('is_instant_delivery_enabled')) and \
            not _is_true(data.get('is_ship_from_store_enabled')):
        return GuardResult.fail(
            'instant_delivery_enabled=true 需 ship_from_store_enabled=true（G-LFP-3）',
            'is_instant_delivery_enabled', rule='OMNI_CAPABILITY_DEPENDENCY')
    return GuardResult.pass_()


@register('omni_profile_capacity_nonnegative')
def omni_profile_capacity_nonnegative(ctx: GuardContext) -> GuardResult:
    """G-LFP-4：产能/时长/在办上限非负；capacity 与 max_open 不可同时为 0。"""
    data = ctx.effective_data
    if _to_int(data.get('handling_time_minutes')) < 0:
        return GuardResult.fail(
            'handling_time_minutes 不可为负（G-LFP-4）',
            'handling_time_minutes', rule='OMNI_CAPACITY_NEGATIVE')
    capacity = data.get('daily_capacity_qty')
    max_open = data.get('max_open_orders')
    if capacity is not None and _to_int(capacity) < 0:
        return GuardResult.fail(
            'daily_capacity_qty 不可为负（G-LFP-4）',
            'daily_capacity_qty', rule='OMNI_CAPACITY_NEGATIVE')
    if max_open is not None and _to_int(max_open) < 0:
        return GuardResult.fail(
            'max_open_orders 不可为负（G-LFP-4）',
            'max_open_orders', rule='OMNI_CAPACITY_NEGATIVE')
    if capacity is not None and max_open is not None and \
            _to_int(capacity) == 0 and _to_int(max_open) == 0:
        return GuardResult.fail(
            'daily_capacity_qty 与 max_open_orders 不可同时为 0（G-LFP-4）',
            'daily_capacity_qty', rule='OMNI_CAPACITY_NEGATIVE')
    return GuardResult.pass_()


_POLICY_PARAM_FIELDS = (
    'display_lock_qty', 'display_lock_ratio', 'safety_buffer_qty',
    'safety_buffer_ratio', 'safety_buffer_days', 'sellable_ratio',
    'sync_buffer_qty', 'off_shelf_threshold_qty', 'soft_lock_ttl_minutes',
    'is_offline_priority',
)
_RATIO_FIELDS = ('display_lock_ratio', 'safety_buffer_ratio', 'sellable_ratio')


def _validate_inventory_policy(data: Mapping) -> GuardResult:
    if _to_int(data.get('item_id')) and _to_int(data.get('category_id')):
        return GuardResult.fail(
            'item_id 与 category_id 不可同时填写（G-IP-1）', 'category_id',
            rule='OMNI_POLICY_SCOPE_CONFLICT')
    if _to_int(data.get('location_id')) and _to_int(data.get('location_group_id')):
        return GuardResult.fail(
            'location_id 与 location_group_id 不可同时填写（G-IP-1）',
            'location_group_id', rule='OMNI_POLICY_SCOPE_CONFLICT')
    if str(data.get('channel') or 'all') not in CHANNELS:
        return GuardResult.fail(
            'channel 不合法（G-IP-3）', 'channel', rule='OMNI_POLICY_CHANNEL_INVALID')
    if str(data.get('channel') or 'all') == 'b2b' and (
            _to_int(data.get('location_id')) or _to_int(data.get('location_group_id'))):
        return GuardResult.fail(
            'channel=b2b 不允许配置门店/地点组维度（G-IP-3）', 'location_id',
            rule='OMNI_POLICY_CHANNEL_LOCATION')
    has_param = any(data.get(name) is not None for name in _POLICY_PARAM_FIELDS)
    if not has_param:
        return GuardResult.fail(
            '库存策略至少需要一个有效数值参数（G-IP-2）', 'display_lock_qty',
            rule='OMNI_POLICY_PARAMS_EMPTY')
    for name in _RATIO_FIELDS:
        raw = data.get(name)
        if raw is None:
            continue
        value = as_float(raw, default=-1.0)
        if value < 0 or value > 1:
            return GuardResult.fail(
                '{0} 必须在 [0,1]（G-IP-2）'.format(name), name,
                rule='OMNI_POLICY_RATIO_RANGE')
    for name in ('display_lock_qty', 'safety_buffer_qty', 'safety_buffer_days',
                 'sync_buffer_qty', 'off_shelf_threshold_qty'):
        raw = data.get(name)
        if raw is not None and as_float(raw, default=-1.0) < 0:
            return GuardResult.fail(
                '{0} 不可为负（G-IP-2）'.format(name), name,
                rule='OMNI_POLICY_NEGATIVE')
    ttl = data.get('soft_lock_ttl_minutes')
    if ttl is not None and not (1 <= _to_int(ttl) <= 1440):
        return GuardResult.fail(
            'soft_lock_ttl_minutes 必须在 1–1440（G-IP-2）', 'soft_lock_ttl_minutes',
            rule='OMNI_POLICY_TTL_RANGE')
    return GuardResult.pass_()


@register('omni_inventory_policy_scope_exclusive')
def omni_inventory_policy_scope_exclusive(ctx: GuardContext) -> GuardResult:
    """G-IP-1：item/category 互斥；location/location_group 互斥。"""
    data = ctx.effective_data
    if _to_int(data.get('item_id')) and _to_int(data.get('category_id')):
        return GuardResult.fail(
            'item_id 与 category_id 不可同时填写（G-IP-1）', 'category_id',
            rule='OMNI_POLICY_SCOPE_CONFLICT')
    if _to_int(data.get('location_id')) and _to_int(data.get('location_group_id')):
        return GuardResult.fail(
            'location_id 与 location_group_id 不可同时填写（G-IP-1）',
            'location_group_id', rule='OMNI_POLICY_SCOPE_CONFLICT')
    return GuardResult.pass_()


@register('omni_inventory_policy_params_present')
def omni_inventory_policy_params_present(ctx: GuardContext) -> GuardResult:
    """G-IP-2：至少一个参数；比例 ∈ [0,1]；TTL ∈ [1,1440]。"""
    return _validate_inventory_policy(ctx.effective_data)


@register('omni_inventory_policy_channel_location')
def omni_inventory_policy_channel_location(ctx: GuardContext) -> GuardResult:
    """G-IP-3：b2b 不允许门店/地点组维度。"""
    data = ctx.effective_data
    if str(data.get('channel') or 'all') == 'b2b' and (
            _to_int(data.get('location_id')) or _to_int(data.get('location_group_id'))):
        return GuardResult.fail(
            'channel=b2b 不允许配置门店/地点组维度（G-IP-3）', 'location_id',
            rule='OMNI_POLICY_CHANNEL_LOCATION')
    return GuardResult.pass_()


@register('omni_rule_condition_fields_allowed')
def omni_rule_condition_fields_allowed(ctx: GuardContext) -> GuardResult:
    """G-OPR-1：condition 字段/操作符必须在 rule_type 白名单内。"""
    data = ctx.effective_data
    rule_type = str(data.get('rule_type') or '')
    if rule_type not in RULE_TYPES:
        return GuardResult.fail(
            'rule_type 不合法', 'rule_type', rule='RULE_TYPE_INVALID')
    errors = validate_condition(rule_type, data.get('condition'))
    if errors:
        return GuardResult.fail(
            'condition 非法：{0}'.format(','.join(errors[:5])), 'condition',
            rule=errors[0])
    return GuardResult.pass_()


@register('omni_rule_action_type_allowed')
def omni_rule_action_type_allowed(ctx: GuardContext) -> GuardResult:
    """G-OPR-2：action.type 必须在 rule_type 动作白名单内。"""
    data = ctx.effective_data
    rule_type = str(data.get('rule_type') or '')
    errors = validate_action(rule_type, data.get('action'))
    if errors:
        return GuardResult.fail(
            'action 非法：{0}'.format(','.join(errors[:5])), 'action',
            rule=errors[0])
    return GuardResult.pass_()


@register('omni_rule_key_immutable_version')
def omni_rule_key_immutable_version(ctx: GuardContext) -> GuardResult:
    """G-OPR-3：rule_key 不可修改；version 必须递增。"""
    data = ctx.effective_data
    old = ctx.old_data or {}
    if old:
        if old.get('rule_key') and data.get('rule_key') and \
                str(old.get('rule_key')) != str(data.get('rule_key')):
            return GuardResult.fail(
                'rule_key 不可修改（G-OPR-3）', 'rule_key',
                rule='OMNI_RULE_KEY_IMMUTABLE')
        old_version = _to_int(old.get('version')) or 1
        new_version = _to_int(data.get('version'))
        if new_version and new_version <= old_version:
            return GuardResult.fail(
                '修改规则必须 version+1（G-OPR-3）', 'version',
                rule='OMNI_RULE_VERSION_STALE')
    return GuardResult.pass_()


# ---------------------------------------------------------------------------
# O4 会员 OneID 守卫（G-MA / G-MI / G-MT / G-MGL / G-MC / G-MML / G-MCC）
# ---------------------------------------------------------------------------

_MEMBER_PLATFORM_CHANNELS = frozenset({
    'taobao', 'tmall', 'jd', 'douyin', 'pdd', 'wechat_shop', 'xhs', 'kuaishou',
    'dewu',
})
_MEMBER_ACCOUNT_DERIVED_FIELDS = (
    'growth_total', 'points_balance', 'tier_id', 'primary_phone_hash',
)


def _query_rows(ctx: GuardContext, sql: str, params: Sequence[Any] = ()):
    try:
        return list(ctx.query(sql, params) or [])
    except Exception:  # noqa: BLE001 - 精简夹具缺表 fail-open
        return None


def _member_account_row(ctx: GuardContext, member_id: Any):
    if not _to_int(member_id):
        return None
    return _query_row(
        ctx,
        'SELECT id, status, merged_into_member_id FROM member_accounts '
        'WHERE id = ?', [_to_int(member_id)])


@register('omni_member_account_party_person')
def omni_member_account_party_person(ctx: GuardContext) -> GuardResult:
    """G-MA-1：party 必须为 person 且不存在其他会员账户。"""
    data = ctx.effective_data
    party_id = _to_int(data.get('party_id'))
    if not party_id:
        return GuardResult.fail(
            'party_id 必填（G-MA-1）', 'party_id', rule='MEMBER_PARTY_REQUIRED')
    row = _query_row(
        ctx, 'SELECT id, party_type FROM parties WHERE id = ?', [party_id])
    if row:
        ptype = str(row.get('party_type') or '')
        if ptype and ptype != 'person':
            return GuardResult.fail(
                '会员只能关联 person 类型 party（G-MA-1）', 'party_id',
                rule='MEMBER_PARTY_NOT_PERSON')
    rows = _query_rows(
        ctx,
        'SELECT id FROM member_accounts WHERE party_id = ? AND tenant_id = ?',
        [party_id, _to_int(data.get('tenant_id')) or 1])
    if rows:
        own_id = _to_int(ctx.row_id)
        if not own_id or any(_to_int(r.get('id')) != own_id for r in rows):
            return GuardResult.fail(
                '该 party 已存在会员账户（G-MA-1）', 'party_id',
                rule='MEMBER_ACCOUNT_DUPLICATE_PARTY')
    return GuardResult.pass_()


@register('omni_member_account_derived_readonly')
def omni_member_account_derived_readonly(ctx: GuardContext) -> GuardResult:
    """G-MA-2：派生字段禁止通过 CRUD 直接写入（仅服务/账本任务更新）。"""
    data = ctx.effective_data
    old = ctx.old_data or {}
    if old:
        for name in _MEMBER_ACCOUNT_DERIVED_FIELDS:
            if name in (ctx.params or {}) and \
                    str(old.get(name)) != str(data.get(name)):
                return GuardResult.fail(
                    '{0} 为派生字段，不可直接修改（G-MA-2）'.format(name), name,
                    rule='MEMBER_ACCOUNT_DERIVED_READONLY')
    else:
        for name in ('growth_total', 'points_balance'):
            if _to_int(data.get(name)) not in (0,):
                return GuardResult.fail(
                    '{0} 为派生字段，新建时须为 0（G-MA-2）'.format(name), name,
                    rule='MEMBER_ACCOUNT_DERIVED_READONLY')
        if _to_int(data.get('tier_id')):
            return GuardResult.fail(
                'tier_id 为派生字段，不可直接指定（G-MA-2）', 'tier_id',
                rule='MEMBER_ACCOUNT_DERIVED_READONLY')
    return GuardResult.pass_()


@register('omni_member_account_primary_phone')
def omni_member_account_primary_phone(ctx: GuardContext) -> GuardResult:
    """G-MA-3：手机号格式校验（允许 + 与数字，5–20 位）。"""
    phone = str(ctx.effective_data.get('primary_phone') or '').strip()
    if not phone:
        return GuardResult.pass_()
    digits = phone[1:] if phone.startswith('+') else phone
    if not digits.isdigit() or not (5 <= len(digits) <= 20):
        return GuardResult.fail(
            'primary_phone 格式非法（G-MA-3）', 'primary_phone',
            rule='MEMBER_PHONE_INVALID')
    return GuardResult.pass_()


@register('omni_member_identity_active_unique')
def omni_member_identity_active_unique(ctx: GuardContext) -> GuardResult:
    """G-MI-1：同类型+哈希+渠道仅允许一条 active 身份。"""
    data = ctx.effective_data
    if str(data.get('status') or 'active') != 'active':
        return GuardResult.pass_()
    rows = _query_rows(
        ctx,
        'SELECT id FROM member_identities WHERE identity_type = ? '
        "AND identity_value_hash = ? AND channel = ? AND status = 'active' "
        'AND tenant_id = ?',
        [str(data.get('identity_type') or ''),
         str(data.get('identity_value_hash') or ''),
         str(data.get('channel') or 'global'),
         _to_int(data.get('tenant_id')) or 1])
    if rows:
        own_id = _to_int(ctx.row_id)
        if not own_id or any(_to_int(r.get('id')) != own_id for r in rows):
            return GuardResult.fail(
                '该渠道身份已被其他 active 记录占用（G-MI-1）',
                'identity_value_hash', rule='MEMBER_IDENTITY_CONFLICT')
    return GuardResult.pass_()


@register('omni_member_identity_channel_capability')
def omni_member_identity_channel_capability(ctx: GuardContext) -> GuardResult:
    """G-MI-2：平台渠道身份绑定前需能力矩阵允许（未配置默认 unsupported）。"""
    data = ctx.effective_data
    channel = str(data.get('channel') or 'global')
    if channel not in _MEMBER_PLATFORM_CHANNELS:
        return GuardResult.pass_()
    row = _query_row(
        ctx,
        'SELECT support_status FROM member_channel_capabilities '
        "WHERE channel_code = ? AND capability = 'identity_bind' "
        'AND is_enabled = 1',
        [channel])
    status = str((row or {}).get('support_status') or 'unsupported')
    if status not in ('supported', 'limited'):
        return GuardResult.fail(
            '渠道 {0} 不支持会员身份绑定（G-MI-2）'.format(channel), 'channel',
            rule='MEMBER_CHANNEL_CAPABILITY_UNSUPPORTED')
    return GuardResult.pass_()


@register('omni_member_tier_min_growth_monotonic')
def omni_member_tier_min_growth_monotonic(ctx: GuardContext) -> GuardResult:
    """G-MT-1：同租户 rank 升序时 min_growth 非递减。"""
    data = ctx.effective_data
    rank = _to_int(data.get('rank'))
    min_growth = as_float(data.get('min_growth'), default=-1.0)
    if rank < 1 or min_growth < 0:
        return GuardResult.fail(
            'rank 须 ≥1 且 min_growth 须 ≥0（G-MT-1）', 'min_growth',
            rule='MEMBER_TIER_RANGE')
    rows = _query_rows(
        ctx,
        'SELECT id, rank, min_growth FROM member_tiers WHERE tenant_id = ? '
        'ORDER BY rank ASC',
        [_to_int(data.get('tenant_id')) or 1])
    if not rows:
        return GuardResult.pass_()
    own_id = _to_int(ctx.row_id)
    points = []
    for row in rows:
        if own_id and _to_int(row.get('id')) == own_id:
            points.append((rank, min_growth))
        else:
            points.append((_to_int(row.get('rank')),
                           as_float(row.get('min_growth'), default=0.0)))
    if not any(p[0] == rank and p[1] == min_growth for p in points):
        points.append((rank, min_growth))
    points.sort(key=lambda item: item[0])
    for prev, cur in zip(points, points[1:]):
        if cur[1] < prev[1]:
            return GuardResult.fail(
                'min_growth 须随 rank 非递减（G-MT-1）', 'min_growth',
                rule='MEMBER_TIER_NON_MONOTONIC')
    return GuardResult.pass_()


@register('omni_member_tier_min_growth_no_backfill')
def omni_member_tier_min_growth_no_backfill(ctx: GuardContext) -> GuardResult:
    """G-MT-2：已有等级 min_growth 不可下调（避免存量会员被回写降级）。"""
    old = ctx.old_data or {}
    if not old:
        return GuardResult.pass_()
    if 'min_growth' not in (ctx.params or {}):
        return GuardResult.pass_()
    old_val = as_float(old.get('min_growth'), default=0.0)
    new_val = as_float(ctx.effective_data.get('min_growth'), default=0.0)
    if new_val < old_val:
        return GuardResult.fail(
            '已有等级 min_growth 不可下调（G-MT-2）', 'min_growth',
            rule='MEMBER_TIER_THRESHOLD_DECREASE')
    return GuardResult.pass_()


@register('omni_member_growth_ledger_append_only')
def omni_member_growth_ledger_append_only(ctx: GuardContext) -> GuardResult:
    """G-MGL-3：账本只追加，禁止更新/删除。"""
    return GuardResult.fail(
        '会员积分成长账本只追加，禁止修改/删除（G-MGL-3）',
        rule='MEMBER_LEDGER_APPEND_ONLY')


@register('omni_member_growth_ledger_biz_key_idempotent')
def omni_member_growth_ledger_biz_key_idempotent(
        ctx: GuardContext) -> GuardResult:
    """G-MGL-1：biz_key 幂等。"""
    data = ctx.effective_data
    biz_key = str(data.get('biz_key') or '').strip()
    if not biz_key:
        return GuardResult.fail(
            'biz_key 必填（G-MGL-1）', 'biz_key', rule='MEMBER_BIZ_KEY_REQUIRED')
    rows = _query_rows(
        ctx,
        'SELECT id FROM member_growth_ledgers WHERE biz_key = ? '
        'AND tenant_id = ?', [biz_key, _to_int(data.get('tenant_id')) or 1])
    if rows:
        return GuardResult.fail(
            'biz_key 重复（G-MGL-1）', 'biz_key', rule='MEMBER_BIZ_KEY_DUPLICATE')
    return GuardResult.pass_()


@register('omni_member_growth_ledger_account_active')
def omni_member_growth_ledger_account_active(ctx: GuardContext) -> GuardResult:
    """G-MGL-2：仅 active 会员账户可记账。"""
    row = _member_account_row(ctx, ctx.effective_data.get('member_id'))
    if row is not None and str(row.get('status') or '') != 'active':
        return GuardResult.fail(
            '仅 active 会员账户可记账（G-MGL-2）', 'member_id',
            rule='MEMBER_ACCOUNT_NOT_ACTIVE')
    return GuardResult.pass_()


@register('omni_member_consent_revoked_requires_time')
def omni_member_consent_revoked_requires_time(ctx: GuardContext) -> GuardResult:
    """G-MC-1：revoked 必须填 revoked_at；granted 不应有 revoked_at。"""
    data = ctx.effective_data
    status = str(data.get('status') or 'granted')
    if status == 'revoked' and not data.get('revoked_at'):
        return GuardResult.fail(
            '撤回授权必须填写 revoked_at（G-MC-1）', 'revoked_at',
            rule='MEMBER_CONSENT_REVOKED_AT_REQUIRED')
    if status == 'granted' and data.get('revoked_at'):
        return GuardResult.fail(
            'granted 状态不应带 revoked_at（G-MC-1）', 'revoked_at',
            rule='MEMBER_CONSENT_REVOKED_AT_UNEXPECTED')
    return GuardResult.pass_()


@register('omni_member_consent_member_active')
def omni_member_consent_member_active(ctx: GuardContext) -> GuardResult:
    """G-MC-2：仅 active 会员可采集/撤回授权。"""
    row = _member_account_row(ctx, ctx.effective_data.get('member_id'))
    if row is not None and str(row.get('status') or '') != 'active':
        return GuardResult.fail(
            '仅 active 会员可维护授权（G-MC-2）', 'member_id',
            rule='MEMBER_ACCOUNT_NOT_ACTIVE')
    return GuardResult.pass_()


@register('omni_member_merge_log_append_only')
def omni_member_merge_log_append_only(ctx: GuardContext) -> GuardResult:
    """G-MML-1：合并日志只追加，禁止修改/删除。"""
    if ctx.action in ('crud_update', 'crud_delete'):
        return GuardResult.fail(
            '会员合并日志只追加，禁止修改/删除（G-MML-1）',
            rule='MEMBER_MERGE_LOG_APPEND_ONLY')
    return GuardResult.pass_()


@register('omni_member_merge_log_action_required')
def omni_member_merge_log_action_required(ctx: GuardContext) -> GuardResult:
    """G-MML-2：merge/unmerge 必须给出 merged_member_id；unbind 必须给出 identity_ids。"""
    data = ctx.effective_data
    action = str(data.get('action') or '')
    if action not in ('merge', 'unmerge', 'unbind'):
        return GuardResult.fail(
            'action 非法（G-MML-2）', 'action', rule='MEMBER_MERGE_ACTION_INVALID')
    if not _to_int(data.get('survivor_member_id')):
        return GuardResult.fail(
            'survivor_member_id 必填（G-MML-2）', 'survivor_member_id',
            rule='MEMBER_MERGE_SURVIVOR_REQUIRED')
    if action in ('merge', 'unmerge') and not _to_int(
            data.get('merged_member_id')):
        return GuardResult.fail(
            'merge/unmerge 必须填写 merged_member_id（G-MML-2）',
            'merged_member_id', rule='MEMBER_MERGE_TARGET_REQUIRED')
    if action == 'unbind' and not data.get('identity_ids'):
        return GuardResult.fail(
            'unbind 必须给出 identity_ids（G-MML-2）', 'identity_ids',
            rule='MEMBER_MERGE_IDENTITY_REQUIRED')
    return GuardResult.pass_()


@register('omni_member_channel_capability_limited_note')
def omni_member_channel_capability_limited_note(
        ctx: GuardContext) -> GuardResult:
    """G-MCC-1：limited 必须给出 limitation_note。"""
    data = ctx.effective_data
    if str(data.get('support_status') or 'unsupported') == 'limited' and \
            not str(data.get('limitation_note') or '').strip():
        return GuardResult.fail(
            'limited 状态必须填写 limitation_note（G-MCC-1）',
            'limitation_note',
            rule='MEMBER_CAPABILITY_NOTE_REQUIRED')
    return GuardResult.pass_()


@register('omni_member_channel_capability_validity')
def omni_member_channel_capability_validity(ctx: GuardContext) -> GuardResult:
    """G-MCC-2：valid_to 存在时必须 >= valid_from。"""
    data = ctx.effective_data
    to = str(data.get('valid_to') or '')
    frm = str(data.get('valid_from') or '')
    if to and frm and to < frm:
        return GuardResult.fail(
            'valid_to 不可早于 valid_from（G-MCC-2）', 'valid_to',
            rule='MEMBER_CAPABILITY_VALIDITY_INVALID')
    return GuardResult.pass_()


@register('omni_member_attribution_append_only')
def omni_member_attribution_append_only(ctx: GuardContext) -> GuardResult:
    """G-MATTR-1：归属留痕只追加，禁止修改/删除。"""
    if ctx.action in ('crud_update', 'crud_delete'):
        return GuardResult.fail(
            '会员归属留痕只追加，禁止修改/删除（G-MATTR-1）',
            rule='MEMBER_ATTRIBUTION_APPEND_ONLY')
    return GuardResult.pass_()


@register('omni_member_attribution_action_valid')
def omni_member_attribution_action_valid(ctx: GuardContext) -> GuardResult:
    """G-MATTR-2：action 必须为 bind/rebind/release。"""
    data = ctx.effective_data
    action = str(data.get('action') or '')
    if action not in ('bind', 'rebind', 'release'):
        return GuardResult.fail(
            'action 非法（G-MATTR-2）', 'action',
            rule='MEMBER_ATTRIBUTION_ACTION_INVALID')
    return GuardResult.pass_()


@register('omni_member_attribution_shop_required')
def omni_member_attribution_shop_required(ctx: GuardContext) -> GuardResult:
    """G-MATTR-3：bind/rebind 必须给出 shop_id。"""
    data = ctx.effective_data
    action = str(data.get('action') or '')
    if action in ('bind', 'rebind') and not _to_int(data.get('shop_id')):
        return GuardResult.fail(
            'bind/rebind 必须填写 shop_id（G-MATTR-3）', 'shop_id',
            rule='MEMBER_ATTRIBUTION_SHOP_REQUIRED')
    if not _to_int(data.get('shop_id')):
        return GuardResult.fail(
            'shop_id 必填（G-MATTR-3）', 'shop_id',
            rule='MEMBER_ATTRIBUTION_SHOP_REQUIRED')
    return GuardResult.pass_()


@register('omni_member_attribution_reason_required')
def omni_member_attribution_reason_required(ctx: GuardContext) -> GuardResult:
    """G-MATTR-4：rebind/release 必须给出 reason。"""
    data = ctx.effective_data
    action = str(data.get('action') or '')
    if action in ('rebind', 'release') and not str(
            data.get('reason') or '').strip():
        return GuardResult.fail(
            'rebind/release 必须填写 reason（G-MATTR-4）', 'reason',
            rule='MEMBER_ATTRIBUTION_REASON_REQUIRED')
    return GuardResult.pass_()
