# ALLOW_RAW_SQL: T7 读模型测试直插 cases / sales_orders / channel_after_sales / case_evidence 等事实表并直查 sqlite_master 验证无物理读模型表
# ALLOW_SQLITE_SYNTAX: 迁移测试 test_migration_v611_seeds_idempotent_and_rollback 仍为 SQLite-only（sqlite3 直连验证视图/菜单/回滚）；sqlite_master 查询经兼容连接翻译到 PG 目录
# ALLOW_BROAD_RAISES: 只读视图插入在 SQLite 抛 OperationalError、PG 抛自身只读/视图错误，跨后端统一用 Exception 断言拒绝
# -*- coding: utf-8 -*-
"""Spec 1 T7：cs_case_view 查询投影 + 工作台列表 / 详情侧栏 + 菜单与迁移。"""
from __future__ import annotations

import json
import os
import sqlite3

import pytest
from flask import Flask

from meta.api.cs_workbench_api import (
    cs_workbench_bp,
    init_cs_workbench_api,
)
from meta.core import yaml_compat as yaml
from meta.core.menu_layering import group_for
from meta.core.schema_generator import SchemaGenerator
from meta.tools.sync_schema import get_all_meta_objects
from meta.migrations import v611__cs_case_view as v611
from meta.services.auth_middleware import token_blacklist_service
from meta.services.omni_cs_workbench_service import (
    FIELD_SOURCES,
    PROJECTION_FIELDS,
    VIEW_TABLE,
    CaseWorkbenchService,
)
from meta.services.token_service import TokenService
from meta.tests.shared.mocks import MemDataSource
from meta.tests.shared.schema_subset import create_tables
from meta.tests.test_db_support import new_compat_conn

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)

_SCHEMA_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    'schemas')

AUTH = {'HTTP_AUTHORIZATION': 'Bearer cs-workbench-token'}

TABLES = [
    'cases', 'case_types', 'case_links', 'case_evidence',
    'channel_after_sales', 'channel_order_exts',
    'sales_orders', 'sales_order_lines', 'parties', 'audit_logs',
    'attachments', 'attachment_links', 'menus', 'permissions',
]

SPEC_FIELDS = {
    'case_id', 'case_no', 'case_type_code', 'domain', 'channel', 'status',
    'priority', 'shop_id', 'assignee', 'first_response_due_at',
    'first_response_breached', 'due_at', 'due_breached',
    'platform_deadline_at', 'platform_deadline_breached', 'csat_score',
    'customer_id', 'customer_name', 'order_no', 'order_status',
    'after_sale_type', 'after_sale_status', 'arbitration_status', 'updated_at',
}


def _yaml(bo_id):
    with open(os.path.join(_SCHEMA_DIR, '%s.yaml' % bo_id), 'rb') as handle:
        return yaml.safe_load(handle) or {}


# ─────────────────────────────────────────────────────────────────────────────
# 夹具
# ─────────────────────────────────────────────────────────────────────────────

def _seed_types(conn):
    rows = (
        (1, 'cs_after_sale', '售后工单', 'ecommerce', 1),
        (2, 'omni_after_sale', '全渠道售后', 'omni', 1),
        (3, 'cs_t2', '租户2售后', 'ecommerce', 2),
    )
    for type_id, code, name, domain, tenant in rows:
        conn.execute(
            'INSERT INTO case_types (id, code, name, domain, '
            'source_object_types, stages, allowed_action_codes, tenant_id) '
            "VALUES (?, ?, ?, ?, '[\"sales_order\"]', '[\"triage\"]', "
            "'[\"case.claim\"]', ?)",
            (type_id, code, name, domain, tenant))


def _seed_orders(conn):
    orders = (
        (100, 'SO-100', 'confirmed', 5, 7, '张三', '138-0013-8000', 1),
        (200, 'SO-200', 'confirmed', 6, 8, None, '13900139000', 1),
        (300, 'SO-300', 'confirmed', 9, None, '王五', '13700137000', 2),
        (500, 'SO-500', 'confirmed', 6, None, '赵六', '13600136000', 1),
        (600, 'SO-600', 'confirmed', 6, None, '钱七', '13500135000', 1),
        (700, 'SO-700', 'confirmed', 6, None, '孙八', '13400134000', 1),
    )
    for (order_id, order_no, status, cust, party, name, phone, tenant) in orders:
        conn.execute(
            'INSERT INTO sales_orders (id, order_no, document_type_id, '
            'order_date, status, customer_account_id, contact_party_id, '
            'contact_name_text, contact_phone_text, org_id, sales_org_id, '
            'currency_id, channel, gross_amount, net_amount, tenant_id) '
            "VALUES (?, ?, 1, '2026-12-01', ?, ?, ?, ?, ?, 1, 1, 1, "
            "'ecommerce', 100, 100, ?)",
            (order_id, order_no, status, cust, party, name, phone, tenant))
    conn.execute(
        "INSERT INTO parties (id, code, name, tenant_id) "
        "VALUES (8, 'P8', '李四', 1)")
    exts = (
        (1, 200, 20, 'EXT-200', 1),
        (2, 500, 20, 'EXT-500', 1),
        (3, 600, 20, 'EXT-600', 1),
        (4, 700, 20, 'EXT-700', 1),
        (5, 100, 10, 'EXT-100', 1),
    )
    for ext_id, order_id, shop_id, ext_no, tenant in exts:
        conn.execute(
            'INSERT INTO channel_order_exts (id, sales_order_id, shop_id, '
            'external_order_no, tenant_id) VALUES (?, ?, ?, ?, ?)',
            (ext_id, order_id, shop_id, ext_no, tenant))


def _seed_cases(conn):
    cases = (
        # id, case_no, type_id, type_code, src_type, src_id, status,
        # severity, owner, org, first_due, first_resp, due, csat, updated,
        # tenant
        (1, 'CS-001', 1, 'cs_after_sale', 'sales_order', '100',
         'in_progress', 'critical', 'u1', 1,
         '2020-01-01 00:00:00', None, '2099-01-01 00:00:00', 1,
         '2026-12-17 09:00:00', 1),
        # 订单经 case_links(sales_order) 关联；无 platform deadline 投影
        (2, 'CS-002', 2, 'omni_after_sale', 'channel_order', 'EXT-X',
         'open', 'minor', 'u2', 1,
         None, None, None, 5, '2026-12-17 10:00:00', 1),
        (3, 'CS-T2', 3, 'cs_t2', 'sales_order', '300',
         'open', 'major', 'u9', 2,
         '2020-01-01 00:00:00', None, None, 4,
         '2026-12-17 09:30:00', 2),
        # 终态：所有超时标记应为 0
        (4, 'CS-004', 1, 'cs_after_sale', 'sales_order', '400',
         'resolved', 'major', 'u1', 1,
         '2020-01-01 00:00:00', None, '2020-01-01 00:00:00', 2,
         '2026-12-17 08:00:00', 1),
        (5, 'CS-005', 2, 'omni_after_sale', 'sales_order', '500',
         'open', 'minor', 'u2', 1,
         '2099-01-01 00:00:00', None, None, None,
         '2026-12-16 12:00:00', 1),
        # 无平台截止 + 未来首响时限（排序：NULLS LAST 后按首响 ASC）
        (6, 'CS-006', 1, 'cs_after_sale', 'sales_order', '600',
         'open', 'major', 'u2', 1,
         '2099-01-01 00:00:00', None, None, 5,
         '2026-12-17 11:00:00', 1),
        # 无平台截止 + 无首响时限；critical 优先级应排在 minor 前
        (7, 'CS-007', 1, 'cs_after_sale', 'sales_order', '700',
         'open', 'critical', 'u3', 1,
         None, None, '2099-01-01 00:00:00', 4,
         '2026-12-16 11:00:00', 1),
    )
    for row in cases:
        (case_id, case_no, type_id, type_code, src_type, src_id, status,
         severity, owner, org, first_due, first_resp, due, csat, updated,
         tenant) = row
        conn.execute(
            'INSERT INTO cases (id, case_no, case_type_id, case_type_code, '
            'source_object_type, source_object_id, source_doc_no, channel, '
            'title, status, severity, owner_user_id, org_id, detected_at, '
            'opened_at, opened_by, due_at, first_response_due_at, '
            'first_responded_at, csat_score, updated_at, tenant_id) '
            "VALUES (?, ?, ?, ?, ?, ?, ?, 'AGENT', ?, ?, ?, ?, ?, "
            "'2026-12-01 00:00:00', '2026-12-01 00:00:00', ?, ?, ?, ?, ?, ?, ?)",
            (case_id, case_no, type_id, type_code, src_type, src_id,
             'DOC-%d' % case_id, '工单 %s' % case_no, status, severity,
             owner, org, 'u1', due, first_due, first_resp, csat, updated,
             tenant))
    # 订单 400 供终态 case4 使用
    conn.execute(
        'INSERT INTO sales_orders (id, order_no, document_type_id, '
        'order_date, status, customer_account_id, contact_name_text, '
        'contact_phone_text, org_id, sales_org_id, currency_id, channel, '
        "tenant_id) VALUES (400, 'SO-400', 1, '2026-12-01', 'closed', 5, "
        "'周九', '13300133000', 1, 1, 1, 'ecommerce', 1)")
    # case_links：case2 经关联拿到订单 200 + 退款引用 RF-2
    conn.execute(
        "INSERT INTO case_links (case_id, relation, object_type, object_id, "
        "tenant_id) VALUES (2, 'sales_order', 'sales_order', '200', 1)")
    conn.execute(
        "INSERT INTO case_links (case_id, relation, object_type, object_id, "
        "tenant_id) VALUES (2, 'refund_record', 'refund_record', 'RF-2', 1)")


def _seed_channel_after_sales(conn):
    rows = (
        # id, shop, ext_no, order_id, ext_order_no, type, status,
        # deadline, arbitration, linked_case, refund_ref, tenant
        (1, 10, 'AS-100', 100, 'SO-100', 'return_refund', 'returning',
         '2020-01-01 00:00:00', 'buyer_requested', 1, 'RF-1', 1),
        (2, 10, 'AS-004', 400, 'SO-400', 'refund_only', 'closed',
         '2020-02-01 00:00:00', 'none', 4, None, 1),
        (3, 20, 'AS-005', 500, 'SO-500', 'exchange', 'processing',
         '2026-12-16 00:00:00', 'platform_intervened', 5, None, 1),
    )
    for (row_id, shop_id, ext_no, order_id, ext_order_no, as_type, status,
         deadline, arbitration, linked_case, refund_ref, tenant) in rows:
        conn.execute(
            'INSERT INTO channel_after_sales (id, shop_id, '
            'external_after_sale_no, sales_order_id, external_order_no, '
            'after_sale_type, status, platform_deadline_at, '
            'arbitration_status, linked_case_id, refund_request_ref, '
            'tenant_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (row_id, shop_id, ext_no, order_id, ext_order_no, as_type,
             status, deadline, arbitration, linked_case, refund_ref,
             tenant))


def _ensure_view(conn):
    meta_obj = next(
        obj for obj in get_all_meta_objects()
        if getattr(obj, 'id', None) == VIEW_TABLE)
    dialect = getattr(conn, 'dialect', None) or 'sqlite'
    if str(dialect).lower() in ('pg', 'postgres'):
        dialect = 'postgresql'
    conn.execute(SchemaGenerator(str(dialect).lower()).generate_create_table(meta_obj))


def _build_conn(seed_extra=True):
    conn = new_compat_conn('cs_workbench.db')
    create_tables(conn, TABLES)
    v611.migrate_conn(conn)
    _ensure_view(conn)
    _seed_types(conn)
    _seed_orders(conn)
    _seed_cases(conn)
    _seed_channel_after_sales(conn)
    if seed_extra:
        conn.execute(
            'INSERT INTO audit_logs (object_type, object_id, action, '
            'field_name, new_value, created_at) '
            "VALUES ('case', 1, 'after_sale_refund_requested', '1', ?, "
            "'2026-12-17 09:30:00')",
            (json.dumps({'amount': 12.5, 'mode': 'original',
                         'status': 'requested', 'refund_seq': 'R1'}),))
        conn.execute(
            'INSERT INTO case_evidence (case_id, subject_type, subject_id, '
            'scene, evidence_type, content, submitted_by_type, submitted_at, '
            'result, tenant_id) '
            "VALUES (1, 'case', 1, 'after_sale_negotiation', 'TEXT', "
            "'image proof', 'CUSTOMER', '2026-12-17 09:10:00', "
            "'PENDING', 1)")
    conn.commit()
    return conn


@pytest.fixture
def svc():
    conn = _build_conn()
    yield CaseWorkbenchService(MemDataSource(conn)), conn
    conn.close()


@pytest.fixture
def api(monkeypatch):
    conn = _build_conn()
    ds = MemDataSource(conn)
    state = {
        'user': {
            'user_id': 1, 'id': 1, 'username': 'cs_agent',
            'permissions': ['cs_workbench:view'], 'token_version': 0,
        }
    }
    monkeypatch.setattr(
        TokenService, 'verify_token',
        staticmethod(lambda token: dict(state['user'])))
    monkeypatch.setattr(
        token_blacklist_service, 'is_blacklisted', lambda token: False)
    app = Flask(__name__)
    app.config.update(TESTING=True)
    init_cs_workbench_api(ds)
    app.register_blueprint(cs_workbench_bp)
    http = app.test_client()
    http.environ_base.update(AUTH)
    yield http, ds, state, conn
    conn.close()


# ─────────────────────────────────────────────────────────────────────────────
# 1. 元数据 / 配置
# ─────────────────────────────────────────────────────────────────────────────

def test_schema_view_metadata_and_projection_fields():
    raw = _yaml('cs_case_view')
    assert raw['object_type'] == 'view'
    assert raw['table_name'] == VIEW_TABLE
    assert raw.get('skip_auto_menu') is True
    field_ids = {f['id'] for f in raw['fields']}
    assert SPEC_FIELDS <= field_ids
    assert set(PROJECTION_FIELDS) <= field_ids
    assert set(FIELD_SOURCES) <= field_ids
    definition = raw['view_definition']
    assert 'tenant_id' in definition
    assert 'first_response_breached' in definition
    assert 'platform_deadline_breached' in definition
    # 授权只读：read/list 映射 cs_workbench:view，无写权限
    perms = (raw.get('authorization') or {}).get('permissions') or {}
    assert perms.get('read') == 'cs_workbench:view'
    assert perms.get('list') == 'cs_workbench:view'
    assert 'create' not in perms and 'update' not in perms
    assert raw.get('generic_api_mode') == 'read_only'


def test_ui_view_config_list_and_detail():
    ui = _yaml('cs_case_view')['ui_view_config']
    list_cfg = ui['list']
    assert list_cfg['data_source']['url'] == '/api/v1/cs/workbench/cases'
    assert list_cfg['data_source']['items_path'] == 'data.items'
    assert list_cfg['data_source']['total_path'] == 'data.total'
    assert set(list_cfg['searchFields']) == {
        'case_no', 'order_no', 'after_sale_no', 'customer_phone_last4'}
    queue_ids = {q['id'] for q in list_cfg['queues']}
    assert {'all', 'mine', 'sla_breached', 'first_response',
            'platform_deadline', 'arbitration', 'low_csat'} <= queue_ids
    detail = ui['detail']
    tabs = {tab['id']: tab for tab in detail['tabs']}
    assert tabs['messages']['type'] == 'case_messages'
    assert {'basic', 'sla', 'order', 'after_sale', 'csat'} <= set(tabs)


def test_menu_layering_and_migration_seed_constants():
    assert group_for('cs_workbench', 'cs_case_view') == 'sales'
    assert v611.MENU_SEED['menu_code'] == 'cs_workbench'
    assert v611.MENU_SEED['primary_object_type'] == 'cs_case_view'
    assert v611.MENU_SEED['menu_path'] == '/cs/workbench'
    assert 'cs_workbench:view' in v611.MENU_SEED['required_permissions']
    assert ('cs_workbench:view', '客服工作台查看') in v611.PERMISSIONS


# ─────────────────────────────────────────────────────────────────────────────
# 2. 查询投影：派生列 / 脱敏 / 无物理表
# ─────────────────────────────────────────────────────────────────────────────

def test_projection_has_no_physical_table_and_is_readonly(svc):
    service, conn = svc
    objects = conn.execute(
        "SELECT type FROM sqlite_master WHERE type='view' AND "
        "name = 'cs_case_view'").fetchall()
    assert objects == [('view',)]
    assert not conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND "
        "name='cs_case_view'").fetchone()
    with pytest.raises(Exception):
        conn.execute("INSERT INTO cs_case_view (case_id) VALUES (1)")

    listed = service.list_cases(tenant=1)
    assert listed['read_only'] is True
    assert listed['total'] == 6
    row = next(item for item in listed['items'] if item['case_id'] == 1)
    assert row['case_no'] == 'CS-001'
    assert row['domain'] == 'ecommerce'
    assert row['priority'] == 'critical'
    assert row['shop_id'] == 10
    assert row['assignee'] == 'u1'
    assert row['order_no'] == 'SO-100'
    assert row['order_status'] == 'confirmed'
    assert row['after_sale_type'] == 'return_refund'
    assert row['after_sale_status'] == 'returning'
    assert row['arbitration_status'] == 'buyer_requested'
    assert row['csat_score'] == 1
    assert row['customer_id'] == 5
    # 客户脱敏投影：不出现明文姓名 / 手机号
    assert row['customer_name'] == '张**'
    assert row['customer_phone_last4'] == '8000'
    assert '张三' not in json.dumps(row, ensure_ascii=False)
    assert '13800138000' not in json.dumps(row, ensure_ascii=False)


def test_breach_derivations_and_terminal_cases(svc):
    service, _conn = svc
    listed = service.list_cases(tenant=1)
    by_id = {item['case_id']: item for item in listed['items']}

    first = by_id[1]
    assert first['first_response_breached'] == 1
    assert first['due_breached'] == 0
    assert first['platform_deadline_breached'] == 1
    assert first['sla_breached'] == 1
    assert first['_markers']['overdue'] is True

    # 终态（resolved）不再算超时
    resolved = by_id[4]
    assert resolved['first_response_breached'] == 0
    assert resolved['due_breached'] == 0
    assert resolved['platform_deadline_breached'] == 0
    assert resolved['sla_breached'] == 0
    assert resolved['_markers']['overdue'] is False

    # 平台截止已过、工单未终态 → 平台超时 + 汇总超时
    platform = by_id[5]
    assert platform['platform_deadline_breached'] == 1
    assert platform['first_response_breached'] == 0
    assert platform['sla_breached'] == 1

    # 无镜像行 → platform_deadline_at / 状态字段为 NULL / none
    no_channel = by_id[2]
    assert no_channel['platform_deadline_at'] is None
    assert no_channel['platform_deadline_breached'] == 0
    assert no_channel['arbitration_status'] == 'none'


def test_default_sort_nulls_last_and_priority(svc):
    service, _conn = svc
    listed = service.list_cases(tenant=1)
    # 平台截止 ASC（NULLS LAST）→ 首响 ASC（NULLS LAST）→ 优先级 DESC → 更新 DESC
    assert [item['case_id'] for item in listed['items']] == [1, 4, 5, 6, 7, 2]

    ordered = service.list_cases(tenant=1, ordering='-updated_at')
    updated = [item['updated_at'] for item in ordered['items']]
    assert updated == sorted(updated, reverse=True)


# ─────────────────────────────────────────────────────────────────────────────
# 3. 筛选 / 关键字 / 店铺范围 / 租户隔离 / 分页
# ─────────────────────────────────────────────────────────────────────────────

def test_filters_keyword_scope_and_pagination(svc):
    service, _conn = svc

    def ids(**kwargs):
        return {item['case_id'] for item in service.list_cases(**kwargs)['items']}

    assert ids(tenant=1, filters={'domain': 'omni'}) == {2, 5}
    assert ids(tenant=1, filters={'status': 'in_progress'}) == {1}
    assert ids(tenant=1, filters={'priority': 'critical'}) == {1, 7}
    assert ids(tenant=1, filters={'shop_id': 10}) == {1, 4}
    assert ids(tenant=1, filters={'assignee': 'u1'}) == {1, 4}
    assert ids(tenant=1, filters={'sla_breached': 1}) == {1, 5}
    assert ids(tenant=1, filters={'csat_score__lte': 2}) == {1, 4}
    assert ids(tenant=1, filters={
        'arbitration_status__in': 'buyer_requested,platform_intervened'}) == {1, 5}
    assert ids(tenant=1, filters={'case_type': 'cs_after_sale'}) == {1, 4, 6, 7}

    # 关键字：case_no / 订单号（含 case_links 关联）/ 售后单号 / 手机号后四位
    assert ids(tenant=1, keyword='CS-001') == {1}
    assert ids(tenant=1, keyword='SO-200') == {2}
    assert ids(tenant=1, keyword='AS-100') == {1}
    assert ids(tenant=1, keyword='8000') == {1}
    assert ids(tenant=1, keyword='9000') == {2}
    assert ids(tenant=1, keyword='NOPE') == set()

    # 租户隔离
    assert ids(tenant=1) == {1, 2, 4, 5, 6, 7}
    assert ids(tenant=2) == {3}

    # 店铺数据范围
    assert ids(tenant=1, allowed_shop_ids=[10]) == {1, 4}
    assert ids(tenant=1, allowed_shop_ids=[20]) == {2, 5, 6, 7}
    assert ids(tenant=1, allowed_shop_ids=[]) == set()
    assert ids(tenant=1, allowed_shop_ids=[99]) == set()

    # 分页
    page = service.list_cases(tenant=1, page=2, page_size=2)
    assert page['total'] == 6
    assert page['page'] == 2 and page['page_size'] == 2
    assert [item['case_id'] for item in page['items']] == [5, 6]


# ─────────────────────────────────────────────────────────────────────────────
# 4. 详情 + 侧栏
# ─────────────────────────────────────────────────────────────────────────────

def test_detail_sidebars_masked_and_scoped(svc):
    service, _conn = svc
    detail = service.get_case_detail(1, tenant=1)
    assert detail is not None
    assert detail['read_only'] is True
    assert detail['case']['case_no'] == 'CS-001'
    assert detail['case']['customer_name'] == '张**'

    # 订单侧栏：只返回安全字段，不含明文 PII
    assert detail['order']['order_no'] == 'SO-100'
    assert detail['order']['status'] == 'confirmed'
    assert 'contact_phone_text' not in detail['order']
    assert 'contact_name_text' not in detail['order']
    assert '张三' not in json.dumps(detail, ensure_ascii=False)
    assert '13800138000' not in json.dumps(detail, ensure_ascii=False)

    # 售后侧栏：平台镜像 + 退款记录
    after_sale = detail['after_sale']
    assert after_sale['type'] == 'return_refund'
    assert after_sale['status'] == 'returning'
    assert after_sale['refund_ref'] == 'RF-1'
    assert len(after_sale['records']) == 1
    assert after_sale['records'][0]['external_after_sale_no'] == 'AS-100'
    assert after_sale['refunds'][0]['amount'] == 12.5

    # 证据侧栏（T3 case_evidence 复用）
    assert detail['evidence_total'] == 1
    assert detail['evidence'][0]['content'] == 'image proof'
    # 知识侧栏（T10 接入前占位）
    assert detail['knowledge'] == []

    # 经 case_links 关联订单 / 退款引用
    detail2 = service.get_case_detail(2, tenant=1)
    assert detail2['order']['order_no'] == 'SO-200'
    assert detail2['order']['status'] == 'confirmed'
    assert detail2['case']['customer_name'] == '李**'
    assert detail2['after_sale']['refund_ref'] == 'RF-2'

    # 租户 / 店铺范围越权 / 不存在
    assert service.get_case_detail(3, tenant=1) is None
    assert service.get_case_detail(1, tenant=1, allowed_shop_ids=[20]) is None
    assert service.get_case_detail(999, tenant=1) is None


# ─────────────────────────────────────────────────────────────────────────────
# 5. API（权限 / 数据范围 / 响应契约）
# ─────────────────────────────────────────────────────────────────────────────

def test_api_list_and_detail_contract(api):
    http, _ds, _state, _conn = api
    resp = http.get('/api/v1/cs/workbench/cases')
    assert resp.status_code == 200
    body = resp.get_json()
    assert body['success'] is True
    data = body['data']
    assert data['total'] == 6
    assert data['page'] == 1 and data['page_size'] == 20
    assert [item['case_id'] for item in data['items']] == [1, 4, 5, 6, 7, 2]
    first = data['items'][0]
    assert first['customer_name'] == '张**'
    assert '张三' not in json.dumps(data, ensure_ascii=False)

    filtered = http.get('/api/v1/cs/workbench/cases', query_string={
        'domain': 'omni', 'page': 1, 'page_size': 1})
    assert filtered.status_code == 200
    f_data = filtered.get_json()['data']
    assert f_data['total'] == 2
    assert f_data['page_size'] == 1
    assert len(f_data['items']) == 1

    keyword = http.get('/api/v1/cs/workbench/cases',
                       query_string={'keyword': 'AS-100'})
    assert keyword.get_json()['data']['total'] == 1

    detail = http.get('/api/v1/cs/workbench/cases/1')
    assert detail.status_code == 200
    detail_data = detail.get_json()['data']
    assert detail_data['case']['case_id'] == 1
    assert detail_data['order']['order_no'] == 'SO-100'
    assert len(detail_data['evidence']) == 1
    assert detail_data['knowledge'] == []

    missing = http.get('/api/v1/cs/workbench/cases/999')
    assert missing.status_code == 404
    assert missing.get_json()['code'] == 'CS_CASE_NOT_FOUND'


def test_api_requires_permission_and_applies_shop_scope(api):
    http, _ds, state, _conn = api

    # 无权限 → 403
    state['user'] = {
        'user_id': 2, 'id': 2, 'username': 'no_perm',
        'permissions': ['case:read'], 'token_version': 0,
    }
    denied = http.get('/api/v1/cs/workbench/cases')
    assert denied.status_code == 403

    # 未登录 → 401
    anonymous = Flask(__name__)
    init_cs_workbench_api(_ds)
    anonymous.register_blueprint(cs_workbench_bp)
    anon_http = anonymous.test_client()
    assert anon_http.get('/api/v1/cs/workbench/cases').status_code == 401

    # 店铺范围：仅可见 shop 20 的工单；越权详情 404
    state['user'] = {
        'user_id': 3, 'id': 3, 'username': 'shop20_agent',
        'permissions': ['cs_workbench:view'],
        'data_scope_shop_ids': [20], 'token_version': 0,
    }
    scoped = http.get('/api/v1/cs/workbench/cases')
    assert scoped.status_code == 200
    scoped_data = scoped.get_json()['data']
    assert {item['case_id'] for item in scoped_data['items']} == {2, 5, 6, 7}
    assert http.get('/api/v1/cs/workbench/cases/1').status_code == 404
    assert http.get('/api/v1/cs/workbench/cases/2').status_code == 200


# ─────────────────────────────────────────────────────────────────────────────
# 6. 迁移 v611：视图 + 菜单 + 权限 + 幂等 + 回滚
# ─────────────────────────────────────────────────────────────────────────────

def test_migration_v611_seeds_idempotent_and_rollback(tmp_path):
    conn = new_compat_conn('v611.db', tmp_path=tmp_path)
    try:
        create_tables(conn, TABLES)
        conn.commit()

        assert v611.migrate_conn(conn) is True
        conn.commit()
        assert v611.verify_conn(conn) is True

        view_row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='view' AND "
            "name='cs_case_view'").fetchone()
        assert view_row and 'tenant_id' in view_row[0]
        assert not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND "
            "name='cs_case_view'").fetchone()
        menu = conn.execute(
            'SELECT menu_code, menu_path, page_type, primary_object_type, '
            'required_permissions, parent_menu FROM menus '
            "WHERE menu_code='cs_workbench'").fetchone()
        assert menu == ('cs_workbench', '/cs/workbench', 'object_list',
                        'cs_case_view', '["cs_workbench:view"]', 'sales')
        assert conn.execute(
            "SELECT 1 FROM permissions WHERE code='cs_workbench:view'").fetchone()

        # 幂等：重复执行不报错、不产生重复菜单 / 权限
        assert v611.migrate_conn(conn) is True
        conn.commit()
        assert conn.execute(
            "SELECT COUNT(*) FROM menus WHERE menu_code='cs_workbench'"
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT COUNT(*) FROM permissions WHERE code='cs_workbench:view'"
        ).fetchone()[0] == 1

        # 回滚：删除视图 / 菜单 / 权限，事实表不受影响
        assert v611.rollback_conn(conn) is True
        conn.commit()
        assert not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE name='cs_case_view'").fetchone()
        assert not conn.execute(
            "SELECT 1 FROM menus WHERE menu_code='cs_workbench'").fetchone()
        assert not conn.execute(
            "SELECT 1 FROM permissions WHERE code='cs_workbench:view'").fetchone()
        assert v611.verify_conn(conn) is False
    finally:
        conn.close()
