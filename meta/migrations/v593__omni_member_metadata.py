# -*- coding: utf-8 -*-
"""v593 — 全渠道 O4 会员元数据：OneID 账户/身份/等级/账本/授权/合并日志/能力矩阵。

依据: docs/specs/spec-omnichannel-module-scope-2026-12-15.md §2.5 / §4.7 / §11.2–§11.4

内容:
  · 7 张表（DDL 与 meta/schemas/generated_schema.sql 逐字一致）:
      member_accounts / member_identities / member_tiers /
      member_growth_ledgers / member_consents / member_merge_logs /
      member_channel_capabilities
  · 索引（部分唯一索引 uidx_mi_active_identity 由生成器产出）
  · member_growth_ledgers / member_merge_logs 只追加触发器（BEFORE UPDATE/DELETE 拦截）
  · 11 组 locked 枚举种子（YAML enum_values ↔ 种子 ↔ DDL CHECK 三处一致；
    channel_code 复用 v587 统一枚举，不重复种子）
  · 21 个权限码种子
  · 种子：等级默认配置（普通/银卡/金卡，运营可改）、渠道能力矩阵
    （未配置默认 unsupported，平台渠道全部 unsupported）、member_earn 规则、
    会员中心菜单入口

幂等: CREATE ... IF NOT EXISTS；枚举/权限/种子按主键或业务唯一键判重跳过。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from meta.migrations._migration_schema import (
    has_table as _ms_has_table,
    index_names as _ms_index_names,
    index_sqls as _ms_index_sqls,
    object_names as _ms_object_names,
    sqlite_table_sql_file as _ms_table_sql_file,
    table_columns as _ms_table_columns,
    table_sql as _ms_table_sql,
    sqlite_ddl_with_autoincrement as _ms_ddl,
    trigger_exists as _ms_trigger_exists,
)

from meta.services.omni_common import dumps_json

TENANT_ID = 1
PERMISSION_TABLE = 'permissions'
ENUM_TYPE_TABLE = 'enum_types'
ENUM_VALUE_TABLE = 'enum_values'
SEED_TS = '2026-12-15 00:00:00'

TABLE_SQLS = (
    """
    CREATE TABLE IF NOT EXISTS member_accounts (
        created_by VARCHAR(200),
        updated_by VARCHAR(200),
        id INTEGER PRIMARY KEY,
        member_no VARCHAR(32) NOT NULL,
        party_id INTEGER NOT NULL,
        status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'merged', 'frozen', 'closed')),
        merged_into_member_id INTEGER,
        tier_id INTEGER,
        tier_valid_until DATETIME,
        growth_total REAL NOT NULL DEFAULT 0,
        points_balance REAL NOT NULL DEFAULT 0,
        primary_phone VARCHAR(32),
        primary_phone_hash VARCHAR(64),
        register_channel VARCHAR(32) NOT NULL CHECK (register_channel IN ('global', 'pos', 'web', 'miniprogram', 'taobao', 'tmall', 'jd', 'douyin', 'pdd', 'wechat_shop', 'xhs', 'kuaishou', 'dewu')),
        register_shop_id INTEGER,
        home_location_id INTEGER,
        register_at DATETIME NOT NULL,
        last_active_at DATETIME,
        remark VARCHAR(500),
        created_at DATETIME NOT NULL,
        updated_at DATETIME,
        tenant_id INTEGER NOT NULL DEFAULT 1,
        uid TEXT(40),
        FOREIGN KEY (party_id) REFERENCES parties(id),
        FOREIGN KEY (merged_into_member_id) REFERENCES member_accounts(id),
        FOREIGN KEY (tier_id) REFERENCES member_tiers(id),
        FOREIGN KEY (home_location_id) REFERENCES locations(id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS member_channel_capabilities (
        created_by VARCHAR(200),
        updated_by VARCHAR(200),
        id INTEGER PRIMARY KEY,
        channel_code VARCHAR(32) NOT NULL CHECK (channel_code IN ('global', 'pos', 'web', 'miniprogram', 'taobao', 'tmall', 'jd', 'douyin', 'pdd', 'wechat_shop', 'xhs', 'kuaishou', 'dewu')),
        capability VARCHAR(24) NOT NULL CHECK (capability IN ('identity_bind', 'points_sync', 'tier_sync', 'coupon_sync', 'stored_value_sync', 'order_history_read')),
        support_status VARCHAR(16) NOT NULL DEFAULT 'unsupported' CHECK (support_status IN ('supported', 'limited', 'unsupported')),
        limitation_note VARCHAR(255),
        valid_from DATETIME NOT NULL,
        valid_to DATETIME,
        is_enabled INTEGER NOT NULL DEFAULT 1,
        created_at DATETIME NOT NULL,
        updated_at DATETIME,
        tenant_id INTEGER NOT NULL DEFAULT 1,
        uid TEXT(40)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS member_consents (
        created_by VARCHAR(200),
        updated_by VARCHAR(200),
        id INTEGER PRIMARY KEY,
        member_id INTEGER NOT NULL,
        consent_type VARCHAR(32) NOT NULL CHECK (consent_type IN ('privacy_policy', 'membership_terms', 'marketing_sms', 'marketing_push', 'marketing_email', 'platform_data_sharing')),
        channel VARCHAR(32) NOT NULL DEFAULT 'global' CHECK (channel IN ('global', 'pos', 'web', 'miniprogram', 'taobao', 'tmall', 'jd', 'douyin', 'pdd', 'wechat_shop', 'xhs', 'kuaishou', 'dewu')),
        status VARCHAR(16) NOT NULL DEFAULT 'granted' CHECK (status IN ('granted', 'revoked')),
        policy_version VARCHAR(32) NOT NULL,
        evidence_ref VARCHAR(255),
        granted_at DATETIME NOT NULL,
        revoked_at DATETIME,
        created_at DATETIME NOT NULL,
        updated_at DATETIME,
        tenant_id INTEGER NOT NULL DEFAULT 1,
        uid TEXT(40),
        FOREIGN KEY (member_id) REFERENCES member_accounts(id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS member_growth_ledgers (
        created_by VARCHAR(200),
        updated_by VARCHAR(200),
        id INTEGER PRIMARY KEY,
        member_id INTEGER NOT NULL,
        change_type VARCHAR(16) NOT NULL CHECK (change_type IN ('earn', 'redeem', 'expire', 'adjust', 'reverse')),
        points_delta REAL NOT NULL DEFAULT 0,
        growth_delta REAL NOT NULL DEFAULT 0,
        biz_key VARCHAR(128) NOT NULL,
        source_doc_type VARCHAR(32) NOT NULL CHECK (source_doc_type IN ('sales_order', 'retail_transaction', 'sales_return', 'retail_return', 'manual', 'expire_job')),
        source_doc_id INTEGER,
        calc_basis TEXT,
        occurred_at DATETIME NOT NULL,
        expires_at DATETIME,
        status VARCHAR(16) NOT NULL DEFAULT 'posted' CHECK (status IN ('posted', 'expired', 'reversed')),
        remark VARCHAR(200),
        created_at DATETIME NOT NULL,
        tenant_id INTEGER NOT NULL DEFAULT 1,
        uid TEXT(40),
        FOREIGN KEY (member_id) REFERENCES member_accounts(id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS member_identities (
        created_by VARCHAR(200),
        updated_by VARCHAR(200),
        id INTEGER PRIMARY KEY,
        member_id INTEGER NOT NULL,
        identity_type VARCHAR(16) NOT NULL CHECK (identity_type IN ('phone', 'unionid', 'openid', 'member_card', 'platform_member')),
        identity_value_hash VARCHAR(64) NOT NULL,
        identity_value_mask VARCHAR(64) NOT NULL,
        channel VARCHAR(32) NOT NULL DEFAULT 'global' CHECK (channel IN ('global', 'pos', 'web', 'miniprogram', 'taobao', 'tmall', 'jd', 'douyin', 'pdd', 'wechat_shop', 'xhs', 'kuaishou', 'dewu')),
        shop_id INTEGER,
        external_member_no VARCHAR(64),
        is_primary INTEGER NOT NULL DEFAULT 0,
        verified_at DATETIME,
        status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'unbound', 'replaced')),
        unbind_reason VARCHAR(200),
        created_at DATETIME NOT NULL,
        updated_at DATETIME,
        tenant_id INTEGER NOT NULL DEFAULT 1,
        uid TEXT(40),
        FOREIGN KEY (member_id) REFERENCES member_accounts(id),
        FOREIGN KEY (shop_id) REFERENCES channel_shops(id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS member_merge_logs (
        created_by VARCHAR(200),
        updated_by VARCHAR(200),
        id INTEGER PRIMARY KEY,
        action VARCHAR(16) NOT NULL CHECK (action IN ('merge', 'unmerge', 'unbind')),
        survivor_member_id INTEGER NOT NULL,
        merged_member_id INTEGER,
        identity_ids TEXT,
        reason VARCHAR(200) NOT NULL,
        operator_id INTEGER,
        snapshot TEXT,
        occurred_at DATETIME NOT NULL,
        created_at DATETIME NOT NULL,
        tenant_id INTEGER NOT NULL DEFAULT 1,
        uid TEXT(40),
        FOREIGN KEY (survivor_member_id) REFERENCES member_accounts(id),
        FOREIGN KEY (merged_member_id) REFERENCES member_accounts(id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS member_tiers (
        created_by VARCHAR(200),
        updated_by VARCHAR(200),
        id INTEGER PRIMARY KEY,
        tier_code VARCHAR(32) NOT NULL,
        name VARCHAR(50) NOT NULL,
        rank INTEGER NOT NULL,
        min_growth REAL NOT NULL DEFAULT 0,
        validity_months INTEGER,
        downgrade_enabled INTEGER NOT NULL DEFAULT 0,
        benefits TEXT,
        is_enabled INTEGER NOT NULL DEFAULT 1,
        description VARCHAR(500),
        created_at DATETIME NOT NULL,
        updated_at DATETIME,
        tenant_id INTEGER NOT NULL DEFAULT 1,
        uid TEXT(40)
    )
    """,
)

INDEX_SQLS = (
    'CREATE UNIQUE INDEX IF NOT EXISTS uidx_ma_member_no ON member_accounts(tenant_id, member_no)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uidx_ma_party ON member_accounts(tenant_id, party_id)',
    'CREATE INDEX IF NOT EXISTS idx_ma_phone_hash ON member_accounts(primary_phone_hash)',
    'CREATE INDEX IF NOT EXISTS idx_ma_status_merged ON member_accounts(status, merged_into_member_id)',
    'CREATE INDEX IF NOT EXISTS idx_ma_tier ON member_accounts(tier_id)',
    'CREATE INDEX IF NOT EXISTS idx_member_accounts_id ON member_accounts(id)',
    'CREATE INDEX IF NOT EXISTS idx_member_accounts_tenant ON member_accounts(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_member_accounts_uid ON member_accounts(uid)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uidx_mcc_channel_capability ON member_channel_capabilities(tenant_id, channel_code, capability)',
    'CREATE INDEX IF NOT EXISTS idx_member_channel_capabilities_id ON member_channel_capabilities(id)',
    'CREATE INDEX IF NOT EXISTS idx_member_channel_capabilities_tenant ON member_channel_capabilities(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_member_channel_capabilities_uid ON member_channel_capabilities(uid)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uidx_mc_member_type_channel ON member_consents(tenant_id, member_id, consent_type, channel)',
    'CREATE INDEX IF NOT EXISTS idx_mc_member_status ON member_consents(member_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_member_consents_id ON member_consents(id)',
    'CREATE INDEX IF NOT EXISTS idx_member_consents_tenant ON member_consents(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_member_consents_uid ON member_consents(uid)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uidx_mgl_biz ON member_growth_ledgers(tenant_id, biz_key)',
    'CREATE INDEX IF NOT EXISTS idx_mgl_member_time ON member_growth_ledgers(member_id, occurred_at)',
    'CREATE INDEX IF NOT EXISTS idx_mgl_expire ON member_growth_ledgers(status, expires_at)',
    'CREATE INDEX IF NOT EXISTS idx_member_growth_ledgers_id ON member_growth_ledgers(id)',
    'CREATE INDEX IF NOT EXISTS idx_member_growth_ledgers_tenant ON member_growth_ledgers(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_member_growth_ledgers_uid ON member_growth_ledgers(uid)',
    "CREATE UNIQUE INDEX IF NOT EXISTS uidx_mi_active_identity ON member_identities(tenant_id, identity_type, identity_value_hash, channel) WHERE status = 'active'",
    'CREATE INDEX IF NOT EXISTS idx_mi_member ON member_identities(member_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_member_identities_id ON member_identities(id)',
    'CREATE INDEX IF NOT EXISTS idx_member_identities_tenant ON member_identities(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_member_identities_uid ON member_identities(uid)',
    'CREATE INDEX IF NOT EXISTS idx_mml_survivor_time ON member_merge_logs(survivor_member_id, occurred_at)',
    'CREATE INDEX IF NOT EXISTS idx_mml_merged ON member_merge_logs(merged_member_id)',
    'CREATE INDEX IF NOT EXISTS idx_member_merge_logs_id ON member_merge_logs(id)',
    'CREATE INDEX IF NOT EXISTS idx_member_merge_logs_tenant ON member_merge_logs(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_member_merge_logs_uid ON member_merge_logs(uid)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uidx_mt_tier_code ON member_tiers(tenant_id, tier_code)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uidx_mt_rank ON member_tiers(tenant_id, rank)',
    'CREATE INDEX IF NOT EXISTS idx_mt_enabled_rank ON member_tiers(is_enabled, rank)',
    'CREATE INDEX IF NOT EXISTS idx_member_tiers_tenant ON member_tiers(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_member_tiers_uid ON member_tiers(uid)',
)

#: 只追加表：member_growth_ledgers / member_merge_logs 拦截 UPDATE / DELETE
APPEND_ONLY_TRIGGERS = (
    (
        'trg_member_growth_ledgers_no_update',
        """
        CREATE TRIGGER IF NOT EXISTS trg_member_growth_ledgers_no_update
        BEFORE UPDATE ON member_growth_ledgers
        BEGIN
            SELECT RAISE(ABORT, 'member_growth_ledgers is append-only');
        END
        """,
    ),
    (
        'trg_member_growth_ledgers_no_delete',
        """
        CREATE TRIGGER IF NOT EXISTS trg_member_growth_ledgers_no_delete
        BEFORE DELETE ON member_growth_ledgers
        BEGIN
            SELECT RAISE(ABORT, 'member_growth_ledgers is append-only');
        END
        """,
    ),
    (
        'trg_member_merge_logs_no_update',
        """
        CREATE TRIGGER IF NOT EXISTS trg_member_merge_logs_no_update
        BEFORE UPDATE ON member_merge_logs
        BEGIN
            SELECT RAISE(ABORT, 'member_merge_logs is append-only');
        END
        """,
    ),
    (
        'trg_member_merge_logs_no_delete',
        """
        CREATE TRIGGER IF NOT EXISTS trg_member_merge_logs_no_delete
        BEFORE DELETE ON member_merge_logs
        BEGIN
            SELECT RAISE(ABORT, 'member_merge_logs is append-only');
        END
        """,
    ),
)

TRIGGER_NAMES = tuple(name for name, _ in APPEND_ONLY_TRIGGERS)

#: 新增 locked 枚举（YAML enum_values ↔ 本种子 ↔ DDL CHECK 三处一致）
#: channel_code 复用 v587 统一枚举，不在此重复种子。
NEW_ENUMS = (
    ('member_account_status', '会员账户状态', 'locked', (
        ('active', '正常', 'ACTIVE'),
        ('merged', '已合并', 'MERGED'),
        ('frozen', '冻结', 'FROZEN'),
        ('closed', '注销', 'CLOSED'),
    )),
    ('member_identity_type', '会员渠道身份类型', 'locked', (
        ('phone', '手机号', 'PHONE'),
        ('unionid', '微信 UnionID', 'UNIONID'),
        ('openid', '微信 OpenID', 'OPENID'),
        ('member_card', '会员卡', 'MEMBER_CARD'),
        ('platform_member', '平台会员', 'PLATFORM_MEMBER'),
    )),
    ('member_identity_status', '会员渠道身份状态', 'locked', (
        ('active', '生效', 'ACTIVE'),
        ('unbound', '已解绑', 'UNBOUND'),
        ('replaced', '已换绑', 'REPLACED'),
    )),
    ('member_growth_change_type', '会员积分成长变更类型', 'locked', (
        ('earn', '获取', 'EARN'),
        ('redeem', '扣减', 'REDEEM'),
        ('expire', '过期', 'EXPIRE'),
        ('adjust', '调整', 'ADJUST'),
        ('reverse', '反向冲回', 'REVERSE'),
    )),
    ('member_ledger_source_doc_type', '会员账本来源单据类型', 'locked', (
        ('sales_order', '销售订单', 'SALES_ORDER'),
        ('retail_transaction', '零售交易', 'RETAIL_TRANSACTION'),
        ('sales_return', '销售退货', 'SALES_RETURN'),
        ('retail_return', '零售退货', 'RETAIL_RETURN'),
        ('manual', '手工', 'MANUAL'),
        ('expire_job', '过期任务', 'EXPIRE_JOB'),
    )),
    ('member_growth_ledger_status', '会员账本状态', 'locked', (
        ('posted', '已入账', 'POSTED'),
        ('expired', '已过期', 'EXPIRED'),
        ('reversed', '已冲回', 'REVERSED'),
    )),
    ('member_consent_type', '会员同意类型', 'locked', (
        ('privacy_policy', '隐私政策', 'PRIVACY_POLICY'),
        ('membership_terms', '会员条款', 'MEMBERSHIP_TERMS'),
        ('marketing_sms', '营销短信', 'MARKETING_SMS'),
        ('marketing_push', '营销推送', 'MARKETING_PUSH'),
        ('marketing_email', '营销邮件', 'MARKETING_EMAIL'),
        ('platform_data_sharing', '平台数据共享', 'PLATFORM_DATA_SHARING'),
    )),
    ('member_consent_status', '会员同意状态', 'locked', (
        ('granted', '已授权', 'GRANTED'),
        ('revoked', '已撤回', 'REVOKED'),
    )),
    ('member_merge_action', '会员合并动作', 'locked', (
        ('merge', '合并', 'MERGE'),
        ('unmerge', '拆分', 'UNMERGE'),
        ('unbind', '解绑', 'UNBIND'),
    )),
    ('member_capability_code', '会员渠道能力编码', 'locked', (
        ('identity_bind', '身份绑定', 'IDENTITY_BIND'),
        ('points_sync', '积分同步', 'POINTS_SYNC'),
        ('tier_sync', '等级同步', 'TIER_SYNC'),
        ('coupon_sync', '优惠券同步', 'COUPON_SYNC'),
        ('stored_value_sync', '储值同步', 'STORED_VALUE_SYNC'),
        ('order_history_read', '订单历史读取', 'ORDER_HISTORY_READ'),
    )),
    ('member_capability_support_status', '会员能力支持状态', 'locked', (
        ('supported', '支持', 'SUPPORTED'),
        ('limited', '有限支持', 'LIMITED'),
        ('unsupported', '不支持', 'UNSUPPORTED'),
    )),
)

#: 权限播种：(code, name, resource_type)
PERMISSION_SEED = (
    ('member_account:read', '查看会员账户', 'member_account'),
    ('member_account:create', '创建会员账户', 'member_account'),
    ('member_account:update', '修改会员账户', 'member_account'),
    ('member_account:delete', '注销会员账户', 'member_account'),
    ('member_account:view_pii', '查看会员 PII', 'member_account'),
    ('member_account:sensitive_read', '查看会员敏感信息', 'member_account'),
    ('member_identity:read', '查看会员渠道身份', 'member_identity'),
    ('member_identity:create', '绑定会员渠道身份', 'member_identity'),
    ('member_identity:update', '修改会员渠道身份', 'member_identity'),
    ('member_tier:read', '查看会员等级', 'member_tier'),
    ('member_tier:create', '创建会员等级', 'member_tier'),
    ('member_tier:update', '修改会员等级', 'member_tier'),
    ('member_tier:delete', '删除会员等级', 'member_tier'),
    ('member_growth_ledger:read', '查看会员积分成长账本', 'member_growth_ledger'),
    ('member_growth_ledger:adjust', '调整会员积分成长', 'member_growth_ledger'),
    ('member_consent:read', '查看会员同意授权', 'member_consent'),
    ('member_consent:create', '采集会员同意授权', 'member_consent'),
    ('member_consent:update', '更新会员同意授权', 'member_consent'),
    ('member_merge_log:read', '查看会员合并日志', 'member_merge_log'),
    ('member_channel_capability:read', '查看会员渠道能力矩阵', 'member_channel_capability'),
    ('member_channel_capability:update', '修改会员渠道能力矩阵', 'member_channel_capability'),
)

#: 等级默认配置（运营可通过 member_tier:update 修改）
TIER_SEED = (
    ('normal', '普通会员', 1, 0, 12, '{"discount": 1.0, "points_multiplier": 1.0}',
     '默认入门等级，注册即享'),
    ('silver', '银卡会员', 2, 1000, 12,
     '{"discount": 0.98, "points_multiplier": 1.2}', '年度成长值达标自动升级'),
    ('gold', '金卡会员', 3, 5000, 12,
     '{"discount": 0.95, "points_multiplier": 1.5}', '高价值会员等级'),
)

#: 渠道能力矩阵种子：自营渠道核心能力 supported，平台渠道默认 unsupported
_ALL_CHANNELS = (
    'global', 'pos', 'web', 'miniprogram', 'taobao', 'tmall', 'jd', 'douyin',
    'pdd', 'wechat_shop', 'xhs', 'kuaishou', 'dewu',
)
_SELF_CHANNELS = frozenset({'global', 'pos', 'web', 'miniprogram'})
_ALL_CAPABILITIES = (
    'identity_bind', 'points_sync', 'tier_sync', 'coupon_sync',
    'stored_value_sync', 'order_history_read',
)
_CAPABILITY_LABELS = {
    'identity_bind': '会员身份绑定',
    'points_sync': '积分同步',
    'tier_sync': '等级同步',
    'coupon_sync': '优惠券同步',
    'stored_value_sync': '储值同步',
    'order_history_read': '订单历史读取',
}


def build_capability_seed():
    rows = []
    for channel in _ALL_CHANNELS:
        for capability in _ALL_CAPABILITIES:
            if channel in _SELF_CHANNELS:
                if capability == 'stored_value_sync':
                    status = 'unsupported'
                    note = '储值卡能力见 O6 范围，一期不启用'
                else:
                    status = 'supported'
                    note = None
            else:
                status = 'unsupported'
                note = '平台渠道未配置该会员能力（默认 unsupported）；对外话术：该平台暂不支持{0}'.format(
                    _CAPABILITY_LABELS[capability])
            rows.append((channel, capability, status, note))
    return tuple(rows)


CAPABILITY_SEED = build_capability_seed()

#: member_earn 规则种子（写入 order_processing_rules，rule_type='member_earn'）
MEMBER_EARN_RULES = (
    (
        'MEMBER_EARN_POINTS_DEFAULT', '会员消费积分默认规则', 800,
        {'all': [{'field': 'paid_amount', 'op': 'gt', 'value': 0}]},
        {'type': 'earn_points', 'params': {
            'rate': 1, 'growth_rate': 0, 'basis': 'paid_amount',
            'event': 'order_completed', 'exclude_shipping': True}},
    ),
    (
        'MEMBER_EARN_GROWTH_DEFAULT', '会员消费成长值默认规则', 810,
        {'all': [{'field': 'paid_amount', 'op': 'gt', 'value': 0}]},
        {'type': 'earn_growth', 'params': {
            'growth_rate': 1, 'basis': 'paid_amount',
            'event': 'order_completed', 'exclude_shipping': True}},
    ),
    (
        'MEMBER_EARN_TIER_UPGRADE', '会员等级升级默认规则', 820,
        {'all': [{'field': 'member_tier_rank', 'op': 'gte', 'value': 1}]},
        {'type': 'tier_upgrade', 'params': {'downgrade_enabled': False}},
    ),
)

MENU_SEED = {
    'menu_code': 'omni_member_center',
    'menu_name': '全渠道会员中心',
    'menu_path': '/omni/members',
    'page_type': 'worklist',
    'object_types': ['member_account', 'member_tier'],
    'primary_object_type': 'member_account',
    'required_permissions': [
        'member_account:read', 'member_tier:read'],
    'description': '全渠道会员 OneID/等级/积分账本/授权/渠道能力矩阵入口',
    'sort_order': 930,
}

REQUIRED_COLUMNS = {
    'member_accounts': (
        'id', 'member_no', 'party_id', 'status', 'merged_into_member_id',
        'tier_id', 'tier_valid_until', 'growth_total', 'points_balance',
        'primary_phone', 'primary_phone_hash', 'register_channel',
        'register_shop_id', 'home_location_id', 'register_at',
        'last_active_at', 'remark', 'created_at', 'updated_at', 'tenant_id',
        'uid'),
    'member_identities': (
        'id', 'member_id', 'identity_type', 'identity_value_hash',
        'identity_value_mask', 'channel', 'shop_id', 'external_member_no',
        'is_primary', 'verified_at', 'status', 'unbind_reason', 'created_at',
        'updated_at', 'tenant_id', 'uid'),
    'member_tiers': (
        'id', 'tier_code', 'name', 'rank', 'min_growth', 'validity_months',
        'downgrade_enabled', 'benefits', 'is_enabled', 'description',
        'created_at', 'updated_at', 'tenant_id', 'uid'),
    'member_growth_ledgers': (
        'id', 'member_id', 'change_type', 'points_delta', 'growth_delta',
        'biz_key', 'source_doc_type', 'source_doc_id', 'calc_basis',
        'occurred_at', 'expires_at', 'status', 'remark', 'created_at',
        'tenant_id', 'uid'),
    'member_consents': (
        'id', 'member_id', 'consent_type', 'channel', 'status',
        'policy_version', 'evidence_ref', 'granted_at', 'revoked_at',
        'created_at', 'updated_at', 'tenant_id', 'uid'),
    'member_merge_logs': (
        'id', 'action', 'survivor_member_id', 'merged_member_id',
        'identity_ids', 'reason', 'operator_id', 'snapshot', 'occurred_at',
        'created_at', 'tenant_id', 'uid'),
    'member_channel_capabilities': (
        'id', 'channel_code', 'capability', 'support_status',
        'limitation_note', 'valid_from', 'valid_to', 'is_enabled',
        'created_at', 'updated_at', 'tenant_id', 'uid'),
}

REQUIRED_INDEXES = {
    'member_accounts': (
        'uidx_ma_member_no', 'uidx_ma_party', 'idx_ma_phone_hash',
        'idx_ma_status_merged', 'idx_ma_tier'),
    'member_identities': ('uidx_mi_active_identity', 'idx_mi_member'),
    'member_tiers': ('uidx_mt_tier_code', 'uidx_mt_rank', 'idx_mt_enabled_rank'),
    'member_growth_ledgers': (
        'uidx_mgl_biz', 'idx_mgl_member_time', 'idx_mgl_expire'),
    'member_consents': ('uidx_mc_member_type_channel', 'idx_mc_member_status'),
    'member_merge_logs': ('idx_mml_survivor_time', 'idx_mml_merged'),
    'member_channel_capabilities': ('uidx_mcc_channel_capability',),
}

TABLES = tuple(REQUIRED_COLUMNS.keys())


def _has_table(conn, name):
    return _ms_has_table(conn, name)


def _column_names(conn, table):
    return _ms_table_columns(conn, table)


def _index_names(conn, table):
    return _ms_index_names(conn, table)


def _do_tables(conn):
    for sql in TABLE_SQLS:
        conn.execute(sql.strip())
    for sql in INDEX_SQLS:
        conn.execute(sql)
    print('  + CREATE TABLE %d 张（含 %d 条索引）' % (len(TABLE_SQLS), len(INDEX_SQLS)))


def _do_triggers(conn):
    for name, sql in APPEND_ONLY_TRIGGERS:
        conn.execute(sql.strip())
        print('  + TRIGGER %s' % name)


def _do_enums(conn):
    if not (_has_table(conn, ENUM_TYPE_TABLE)
            and _has_table(conn, ENUM_VALUE_TABLE)):
        print('  - [SKIP] enum_types / enum_values 不存在，跳过枚举播种')
        return
    for enum_type_id, enum_type_name, mutability, values in NEW_ENUMS:
        if conn.execute('SELECT 1 FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                        (enum_type_id,)).fetchone():
            print('  - [SKIP] enum_type %s' % enum_type_id)
        else:
            conn.execute(
                'INSERT INTO %s (id, name, category, mutability, '
                'dimension_schema, description, created_at) '
                "VALUES (?, ?, 'business', ?, NULL, ?, CURRENT_TIMESTAMP)"
                % ENUM_TYPE_TABLE,
                (enum_type_id, enum_type_name, mutability, enum_type_name))
            print('  + INSERT enum_type %s' % enum_type_id)
        row = conn.execute(
            'SELECT COALESCE(MAX(sort_order), 0) FROM %s WHERE enum_type_id=?'
            % ENUM_VALUE_TABLE, (enum_type_id,)).fetchone()
        sort_order = int(row[0] or 0)
        for code, name, name_en in values:
            if conn.execute(
                    'SELECT 1 FROM %s WHERE enum_type_id=? AND code=?'
                    % ENUM_VALUE_TABLE, (enum_type_id, code)).fetchone():
                print('  - [SKIP] enum_value %s.%s' % (enum_type_id, code))
                continue
            sort_order += 1
            conn.execute(
                'INSERT INTO %s (enum_type_id, code, name, name_en, sort_order, '
                "is_active, is_system, created_at) VALUES (?, ?, ?, ?, ?, 1, 0, "
                "CURRENT_TIMESTAMP)" % ENUM_VALUE_TABLE,
                (enum_type_id, code, name, name_en, sort_order))
            print('  + INSERT enum_value %s.%s' % (enum_type_id, code))


def _do_permissions(conn):
    if not _has_table(conn, PERMISSION_TABLE):
        print('  - [SKIP] %s 不存在，跳过权限播种' % PERMISSION_TABLE)
        return
    columns = set(_column_names(conn, PERMISSION_TABLE))
    for code, name, resource_type in PERMISSION_SEED:
        if conn.execute('SELECT 1 FROM %s WHERE code=?' % PERMISSION_TABLE,
                        (code,)).fetchone():
            print('  - [SKIP] 权限 %s' % code)
            continue
        values = {'code': code, 'name': name, 'resource_type': resource_type,
                  'action': code.split(':', 1)[1]}
        insert_cols = [c for c in ('code', 'name', 'resource_type', 'action')
                       if c in columns]
        conn.execute(
            'INSERT INTO %s (%s) VALUES (%s)'
            % (PERMISSION_TABLE, ', '.join(insert_cols),
               ', '.join('?' for _ in insert_cols)),
            [values[c] for c in insert_cols])
        print('  + INSERT 权限 %s' % code)


def _do_tiers(conn):
    if not _has_table(conn, 'member_tiers'):
        return 0
    cols = set(_column_names(conn, 'member_tiers'))
    inserted = 0
    for tier_code, name, rank, min_growth, validity_months, benefits, desc in \
            TIER_SEED:
        exists = conn.execute(
            'SELECT 1 FROM member_tiers WHERE tenant_id = ? AND tier_code = ?',
            (TENANT_ID, tier_code)).fetchone()
        if exists:
            continue
        row = {
            'tier_code': tier_code, 'name': name, 'rank': rank,
            'min_growth': min_growth, 'validity_months': validity_months,
            'downgrade_enabled': 0, 'benefits': benefits, 'is_enabled': 1,
            'description': desc, 'created_at': SEED_TS,
            'updated_at': SEED_TS, 'tenant_id': TENANT_ID,
        }
        keys = [key for key in row if key in cols]
        conn.execute(
            'INSERT INTO member_tiers (%s) VALUES (%s)'
            % (', '.join(keys), ', '.join('?' for _ in keys)),
            [row[key] for key in keys])
        inserted += 1
    print('  + seed member_tiers=%d' % inserted)
    return inserted


def _do_capabilities(conn):
    if not _has_table(conn, 'member_channel_capabilities'):
        return 0
    cols = set(_column_names(conn, 'member_channel_capabilities'))
    inserted = 0
    for channel, capability, status, note in CAPABILITY_SEED:
        exists = conn.execute(
            'SELECT 1 FROM member_channel_capabilities WHERE tenant_id = ? '
            'AND channel_code = ? AND capability = ?',
            (TENANT_ID, channel, capability)).fetchone()
        if exists:
            continue
        row = {
            'channel_code': channel, 'capability': capability,
            'support_status': status, 'limitation_note': note,
            'valid_from': SEED_TS, 'valid_to': None, 'is_enabled': 1,
            'created_at': SEED_TS, 'updated_at': SEED_TS,
            'tenant_id': TENANT_ID,
        }
        keys = [key for key in row if key in cols]
        conn.execute(
            'INSERT INTO member_channel_capabilities (%s) VALUES (%s)'
            % (', '.join(keys), ', '.join('?' for _ in keys)),
            [row[key] for key in keys])
        inserted += 1
    print('  + seed member_channel_capabilities=%d' % inserted)
    return inserted


def _do_member_earn_rules(conn):
    if not _has_table(conn, 'order_processing_rules'):
        print('  - [SKIP] order_processing_rules 不存在，跳过 member_earn 规则播种')
        return 0
    cols = set(_column_names(conn, 'order_processing_rules'))
    inserted = 0
    for rule_key, name, priority, condition, action in MEMBER_EARN_RULES:
        exists = conn.execute(
            'SELECT 1 FROM order_processing_rules WHERE tenant_id = ? '
            'AND rule_key = ?', (TENANT_ID, rule_key)).fetchone()
        if exists:
            continue
        row = {
            'rule_key': rule_key, 'name': name, 'rule_type': 'member_earn',
            'channel': 'all', 'shop_id': None, 'priority': priority,
            'condition': dumps_json(condition), 'action': dumps_json(action),
            'is_stop_on_match': 0, 'valid_from': None, 'valid_to': None,
            'is_enabled': 1, 'version': 1,
            'description': 'v593 会员积分成长默认规则种子',
            'created_at': SEED_TS, 'updated_at': SEED_TS,
            'tenant_id': TENANT_ID,
        }
        keys = [key for key in row if key in cols]
        conn.execute(
            'INSERT INTO order_processing_rules (%s) VALUES (%s)'
            % (', '.join(keys), ', '.join('?' for _ in keys)),
            [row[key] for key in keys])
        inserted += 1
    print('  + seed member_earn rules=%d' % inserted)
    return inserted


def _do_menu(conn):
    if not _has_table(conn, 'menus'):
        print('  - [SKIP] menus 不存在，跳过会员菜单播种')
        return 0
    menu = MENU_SEED
    if conn.execute('SELECT 1 FROM menus WHERE menu_code = ?',
                    (menu['menu_code'],)).fetchone():
        print('  - [SKIP] 菜单 %s' % menu['menu_code'])
        return 0
    cols = set(_column_names(conn, 'menus'))
    row = {
        'menu_code': menu['menu_code'], 'menu_name': menu['menu_name'],
        'menu_path': menu['menu_path'], 'page_type': menu['page_type'],
        'object_types': dumps_json(menu['object_types']),
        'primary_object_type': menu['primary_object_type'],
        'bo_bindings': dumps_json([]),
        'required_permissions': dumps_json(menu['required_permissions']),
        'required_any_permission': 0, 'description': menu['description'],
        'sort_order': menu['sort_order'], 'is_active': 1,
        'show_in_sidebar': 1, 'auto_generated': 0,
    }
    keys = [key for key in row if key in cols]
    conn.execute(
        'INSERT INTO menus (%s) VALUES (%s)'
        % (', '.join(keys), ', '.join('?' for _ in keys)),
        [row[key] for key in keys])
    print('  + seed menu %s' % menu['menu_code'])
    return 1


def migrate_conn(conn):
    _do_tables(conn)
    _do_triggers(conn)
    _do_enums(conn)
    _do_permissions(conn)
    _do_tiers(conn)
    _do_capabilities(conn)
    _do_member_earn_rules(conn)
    _do_menu(conn)
    return True


def migrate(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v593] DB 不存在: %s' % path)
        return False
    from meta.core.schema_generator import rebuild_table_with_checks
    rebuild_table_with_checks(str(path), 'menus', {'page_type': [
        'object_list', 'object_detail', 'multi_object_hub', 'custom_page',
        'dashboard', 'report', 'rule_center', 'worklist', '']})
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v593] 开始: 全渠道 O4 会员元数据（7 表/枚举/权限/只追加触发器/种子）')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v593] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify_conn(conn):
    problems = []
    for table, columns in REQUIRED_COLUMNS.items():
        if not _has_table(conn, table):
            problems.append('缺表 %s' % table)
            continue
        existing = set(_column_names(conn, table))
        missing = [c for c in columns if c not in existing]
        if missing:
            problems.append('%s 缺列: %s' % (table, ', '.join(missing)))
        indexes = set(_index_names(conn, table))
        missing_indexes = [name for name in REQUIRED_INDEXES.get(table, ())
                           if name not in indexes]
        if missing_indexes:
            problems.append('%s 缺索引: %s' % (table, ', '.join(missing_indexes)))
    for name in TRIGGER_NAMES:
        if not _ms_trigger_exists(conn, name):
            problems.append('缺触发器 %s' % name)
    if _has_table(conn, ENUM_TYPE_TABLE) and _has_table(conn, ENUM_VALUE_TABLE):
        for enum_type_id, _, _, values in NEW_ENUMS:
            codes = {row[0] for row in conn.execute(
                'SELECT code FROM %s WHERE enum_type_id=?' % ENUM_VALUE_TABLE,
                (enum_type_id,)).fetchall()}
            expected = {value[0] for value in values}
            if codes != expected:
                problems.append('枚举 %s 值集漂移' % enum_type_id)
    if _has_table(conn, PERMISSION_TABLE):
        for code, _, _ in PERMISSION_SEED:
            if not conn.execute('SELECT 1 FROM %s WHERE code=?'
                                % PERMISSION_TABLE, (code,)).fetchone():
                problems.append('缺权限码: %s' % code)
    if _has_table(conn, 'member_tiers'):
        for tier_code, _, _, _, _, _, _ in TIER_SEED:
            if not conn.execute(
                    'SELECT 1 FROM member_tiers WHERE tenant_id=? AND '
                    'tier_code=?', (TENANT_ID, tier_code)).fetchone():
                problems.append('缺等级种子: %s' % tier_code)
    if _has_table(conn, 'member_channel_capabilities'):
        for channel, capability, _, _ in CAPABILITY_SEED:
            if not conn.execute(
                    'SELECT 1 FROM member_channel_capabilities WHERE '
                    'tenant_id=? AND channel_code=? AND capability=?',
                    (TENANT_ID, channel, capability)).fetchone():
                problems.append('缺能力矩阵种子: %s/%s' % (channel, capability))
    if _has_table(conn, 'order_processing_rules'):
        for rule_key, _, _, _, _ in MEMBER_EARN_RULES:
            if not conn.execute(
                    'SELECT 1 FROM order_processing_rules WHERE tenant_id=? '
                    'AND rule_key=? AND rule_type=?',
                    (TENANT_ID, rule_key, 'member_earn')).fetchone():
                problems.append('缺 member_earn 规则: %s' % rule_key)
    if _has_table(conn, 'menus'):
        if not conn.execute('SELECT 1 FROM menus WHERE menu_code=?',
                            (MENU_SEED['menu_code'],)).fetchone():
            problems.append('缺菜单: %s' % MENU_SEED['menu_code'])
    if problems:
        print('[v593 verify] FAIL: ' + '；'.join(problems))
        return False
    print('[v593 verify] OK: 7 表 / 4 只追加触发器 / 11 组枚举 / 21 权限码 / '
          '等级默认配置 / 能力矩阵 / member_earn 规则 / 会员菜单')
    return True


def verify(db_path):
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn):
    if not getattr(conn, 'is_pg_shim', False):
        for name in TRIGGER_NAMES:
            conn.execute('DROP TRIGGER IF EXISTS %s' % name)
    for table in reversed(TABLES):
        conn.execute('DROP TABLE IF EXISTS %s' % table)
    if _has_table(conn, 'menus'):
        conn.execute('DELETE FROM menus WHERE menu_code=?',
                     (MENU_SEED['menu_code'],))
    if _has_table(conn, 'order_processing_rules'):
        for rule_key, _, _, _, _ in MEMBER_EARN_RULES:
            conn.execute(
                'DELETE FROM order_processing_rules WHERE tenant_id=? '
                'AND rule_key=?', (TENANT_ID, rule_key))
    if _has_table(conn, PERMISSION_TABLE):
        for code, _, _ in PERMISSION_SEED:
            conn.execute('DELETE FROM %s WHERE code=?' % PERMISSION_TABLE,
                         (code,))
    if _has_table(conn, ENUM_VALUE_TABLE):
        for enum_type_id, _, _, _ in NEW_ENUMS:
            conn.execute('DELETE FROM %s WHERE enum_type_id=?'
                         % ENUM_VALUE_TABLE, (enum_type_id,))
    if _has_table(conn, ENUM_TYPE_TABLE):
        for enum_type_id, _, _, _ in NEW_ENUMS:
            conn.execute('DELETE FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                         (enum_type_id,))
    return True


def rollback(db_path):
    path = Path(db_path)
    if not path.exists():
        print('[v593 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        rollback_conn(conn)
        conn.commit()
        print('[v593 rollback] 已回滚 7 张表 / 触发器 / 枚举 / 权限码 / 种子')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


TABLE_SQLS = _ms_ddl(TABLE_SQLS)


def migrate_pg(data_source):
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)
