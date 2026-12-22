# ALLOW_RAW_SQL: 迁移测试自建旧 CHECK 约束表并直插 / 直查 case_types、cases 等落库结果
# -*- coding: utf-8 -*-
"""Spec 1 T6：交易域客服 case_type 种子 + 元数据扩展 + 字典可扩 + C-E-4。"""
from __future__ import annotations

import json
import os
import sqlite3

import pytest

from meta.core import yaml_compat as yaml
from meta.core.case_kernel.config import DOMAIN_WHITELIST
from meta.core.event_outbox import ensure_outbox_table
from meta.migrations import v591__omni_after_sale_seed as v591
from meta.migrations import v610__cs_case_type_and_metadata as v610
from meta.services.case_service import LINK_RELATIONS
from meta.services.helpdesk import (
    HELPDESK_CLOSE_CODE_INVALID,
    HelpdeskService,
    HelpdeskServiceError,
)
from meta.tests.shared.mocks import MemDataSource
from meta.tests.shared.schema_subset import create_tables

_SCHEMA_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    'schemas')

TABLES = [
    'cases', 'case_lines', 'case_actions', 'case_links', 'case_messages',
    'case_types', 'number_sequences', 'holds',
    'control_parameter_defs', 'control_parameter_values',
    'enum_types', 'enum_values', 'work_orders', 'kb_articles',
]


def _yaml(bo_id):
    with open(os.path.join(_SCHEMA_DIR, '%s.yaml' % bo_id), 'rb') as handle:
        return yaml.safe_load(handle) or {}


def _fields(raw):
    return {field['id']: field for field in raw.get('fields') or ()}


def _enum_values(field):
    return [item['value'] for item in field.get('enum_values') or ()]


# ─────────────────────────────────────────────────────────────────────────────
# 1. 元数据契约（静态）
# ─────────────────────────────────────────────────────────────────────────────

def test_domain_and_relation_and_kb_category_extended_in_schema():
    domain_field = _fields(_yaml('case_type'))['domain']
    values = set(_enum_values(domain_field))
    assert {'ecommerce', 'omni'} <= values
    assert values == set(DOMAIN_WHITELIST)

    relation_field = _fields(_yaml('case_link'))['relation']
    relations = set(_enum_values(relation_field))
    assert {'sales_order', 'channel_after_sale', 'refund_record'} <= relations
    assert relations == set(LINK_RELATIONS)

    kb_field = _fields(_yaml('kb_article'))['category_code']
    kb_values = set(_enum_values(kb_field))
    assert {'AFTER_SALE', 'CUSTOMER_SERVICE'} <= kb_values


def test_close_codes_schema_and_business_dictionary():
    case_field = _fields(_yaml('case'))['close_code']
    values = set(_enum_values(case_field))
    spec_new = {
        'answered', 'transferred', 'no_response', 'resolved', 'compensated',
        'escalated', 'submitted', 'guided', 'refused', 'completed',
        'cancelled', 'arbitrated',
    }
    assert spec_new <= values
    source = (case_field.get('value_help') or {}).get('source') or {}
    assert source.get('type') == 'enum'
    assert source.get('enum_type_id') == 'case_close_code'

    enum_ids = {item[0] for item in v610.BUSINESS_ENUMS}
    assert 'case_close_code' in enum_ids
    dict_codes = {
        code for enum_id, _name, values_ in v610.BUSINESS_ENUMS
        if enum_id == 'case_close_code' for code, _label, _en in values_
    }
    assert spec_new <= dict_codes
    assert dict_codes <= values


def test_cs_case_type_seeds_match_spec_table():
    kb_categories = set(
        _enum_values(_fields(_yaml('kb_article'))['category_code']))
    close_codes = set(
        _enum_values(_fields(_yaml('case'))['close_code']))
    by_code = {item['code']: item for item in v610.CS_CASE_TYPES}
    expected = {
        'cs_inquiry': ('ecommerce', 2, 1, True, 'CUSTOMER_SERVICE',
                       ['answered', 'transferred', 'no_response']),
        'cs_logistics': ('ecommerce', 2, 1, True, 'CUSTOMER_SERVICE',
                         ['resolved', 'compensated', 'escalated']),
        'cs_complaint': ('ecommerce', 1, 2, True, 'AFTER_SALE',
                         ['resolved', 'compensated', 'escalated']),
        'cs_after_sale_help': ('ecommerce', 2, 2, True, 'AFTER_SALE',
                               ['submitted', 'guided', 'refused']),
    }
    assert set(by_code) == set(expected)
    allowed_keys = {
        'first_response_hours', 'close_after_days', 'reopen_days',
        'csat_enabled', 'close_codes', 'kb_category', 'reply_templates',
        'work_calendar', 'allowed_actions',
    }
    for code, spec in expected.items():
        seed = by_code[code]
        config = seed['config']
        assert seed['domain'] == spec[0]
        assert config['first_response_hours'] == spec[1]
        assert seed['due_days'] == spec[2]
        assert config['csat_enabled'] is spec[3]
        assert config['kb_category'] == spec[4]
        assert config['kb_category'] in kb_categories
        assert config['close_codes'] == spec[5]
        assert set(config['close_codes']) <= close_codes
        assert set(config) <= allowed_keys
        assert config['allowed_actions']
        assert seed['allowed_action_codes'] == []

    patch = v610.OMNI_AFTER_SALE_PATCH
    assert patch['domain'] == 'omni'
    assert patch['config_patch']['kb_category'] == 'AFTER_SALE'
    assert set(patch['config_patch']['close_codes']) == {
        'completed', 'cancelled', 'arbitrated'}


# ─────────────────────────────────────────────────────────────────────────────
# 2. 迁移 v610：CHECK 重建 + 种子 + 幂等 + 回滚
# ─────────────────────────────────────────────────────────────────────────────

_OLD_SCHEMA_SQL = """
CREATE TABLE cases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_no TEXT,
    close_code VARCHAR(40) CHECK (close_code IN ('resolved_no_action', 'accepted', 'repaired', 'scrapped', 'returned', 'other'))
);
CREATE TABLE case_types (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL,
    name TEXT,
    domain VARCHAR(30) NOT NULL DEFAULT 'generic' CHECK (domain IN ('quality', 'delivery', 'service', 'audit', 'compliance', 'maintenance', 'hr', 'generic')),
    source_object_types TEXT,
    default_severity TEXT,
    stages TEXT,
    allowed_action_codes TEXT,
    liability_mode TEXT,
    due_days INTEGER,
    action_due_days INTEGER,
    verification_days INTEGER,
    sort_order INTEGER,
    description TEXT,
    config TEXT,
    status TEXT,
    created_at DATETIME,
    created_by TEXT,
    updated_by TEXT,
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE case_links (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id INTEGER,
    relation VARCHAR(30) NOT NULL CHECK (relation IN ('counterparty_document', 'finance_document', 'claim', 'inventory_txn', 'service_request', 'work_order', 'knowledge_article', 'other')),
    object_type TEXT,
    object_id TEXT
);
CREATE TABLE kb_articles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    article_no TEXT,
    category_code VARCHAR(40) CHECK (category_code IN ('POLICY', 'BENEFITS', 'PAYROLL', 'ATTENDANCE', 'TRAINING', 'OTHER'))
);
CREATE TABLE enum_types (
    id VARCHAR(200) PRIMARY KEY,
    name VARCHAR(200) NOT NULL,
    category VARCHAR(200) NOT NULL,
    mutability VARCHAR(200) NOT NULL,
    description TEXT,
    created_at DATETIME
);
CREATE TABLE enum_values (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    enum_type_id VARCHAR(200),
    code VARCHAR(200),
    name VARCHAR(200),
    name_en VARCHAR(200),
    sort_order INTEGER,
    is_active INTEGER,
    is_system INTEGER,
    created_at DATETIME
);
"""


def _old_db(tmp_path):
    db_path = tmp_path / 'v610.db'
    conn = sqlite3.connect(str(db_path))
    conn.executescript(_OLD_SCHEMA_SQL)
    conn.execute(
        "INSERT INTO enum_types (id, name, category, mutability) VALUES "
        "('task_kind', '任务类型', 'business', 'extensible')")
    conn.execute(
        "INSERT INTO case_types (code, name, domain, source_object_types, "
        "default_severity, stages, allowed_action_codes, liability_mode, "
        "due_days, config, status, sort_order, tenant_id) VALUES "
        "('omni_after_sale', '全渠道售后申请', 'service', "
        "'[\"sales_order\", \"retail_transaction\"]', 'minor', "
        "'[\"triage\", \"inspection\", \"resolution\", \"closed\"]', "
        "'[\"approve\", \"reject\", \"inspect\", \"request_refund\"]', "
        "'none', 7, '{\"refund_modes\": [\"original\", \"offline\", \"manual\"]}', "
        "'active', 10, 1)")
    conn.commit()
    return db_path, conn


def test_migration_rebuilds_checks_and_seeds_idempotently(tmp_path):
    db_path, conn = _old_db(tmp_path)
    conn.close()

    assert v610.migrate(str(db_path)) is True
    assert v610.verify(str(db_path)) is True

    conn = sqlite3.connect(str(db_path))
    sql = {row[0]: str(row[1] or '') for row in conn.execute(
        "SELECT name, sql FROM sqlite_master WHERE type='table'")}
    for value in ('ecommerce', 'omni'):
        assert "'%s'" % value in sql['case_types']
    for value in ('sales_order', 'channel_after_sale', 'refund_record'):
        assert "'%s'" % value in sql['case_links']
    for value in ('answered', 'completed', 'arbitrated'):
        assert "'%s'" % value in sql['cases']
    for value in ('AFTER_SALE', 'CUSTOMER_SERVICE'):
        assert "'%s'" % value in sql['kb_articles']

    # 新值可写入（CHECK 已放行）
    conn.execute(
        "INSERT INTO cases (case_no, close_code) VALUES ('AS-1', 'completed')")
    conn.execute(
        "INSERT INTO case_links (case_id, relation, object_type, object_id) "
        "VALUES (1, 'sales_order', 'sales_order', '100')")
    conn.execute(
        "INSERT INTO kb_articles (article_no, category_code) "
        "VALUES ('KB-1', 'AFTER_SALE')")

    # omni_after_sale 更新且保留既有 refund_modes
    row = conn.execute(
        "SELECT domain, config FROM case_types WHERE code='omni_after_sale'"
    ).fetchone()
    assert row[0] == 'omni'
    config = json.loads(row[1])
    assert config['refund_modes'] == ['original', 'offline', 'manual']
    assert config['kb_category'] == 'AFTER_SALE'
    assert set(config['close_codes']) == {
        'completed', 'cancelled', 'arbitrated'}
    assert config['csat_enabled'] is True

    # 4 个 cs_* 种子
    rows = conn.execute(
        "SELECT code, domain, config FROM case_types "
        "WHERE code LIKE 'cs_%' ORDER BY code").fetchall()
    assert {row[0] for row in rows} == {
        'cs_inquiry', 'cs_logistics', 'cs_complaint', 'cs_after_sale_help'}
    assert all(row[1] == 'ecommerce' for row in rows)

    # 幂等（先提交并释放读连接，避免重建表时锁库）
    conn.commit()
    conn.close()
    assert v610.migrate(str(db_path)) is True
    assert v610.verify(str(db_path)) is True
    conn = sqlite3.connect(str(db_path))
    assert conn.execute(
        "SELECT COUNT(*) FROM case_types WHERE code='cs_inquiry'"
    ).fetchone()[0] == 1
    conn.close()

    # 回滚：撤销 cs_* 与字典，还原 omni_after_sale
    assert v610.rollback(str(db_path)) is True
    conn = sqlite3.connect(str(db_path))
    assert conn.execute(
        "SELECT COUNT(*) FROM case_types WHERE code LIKE 'cs_%'"
    ).fetchone()[0] == 0
    assert conn.execute(
        "SELECT COUNT(*) FROM enum_types WHERE id='case_close_code'"
    ).fetchone()[0] == 0
    restored = conn.execute(
        "SELECT domain, config FROM case_types WHERE code='omni_after_sale'"
    ).fetchone()
    assert restored[0] == 'service'
    assert 'kb_category' not in json.loads(restored[1])
    conn.close()


# ─────────────────────────────────────────────────────────────────────────────
# 3. cs_* 可开单 / 首响 / 解决 / CSAT / 关闭码字典可扩
# ─────────────────────────────────────────────────────────────────────────────

@pytest.fixture()
def helpdesk_env(tmp_path):
    db_path = tmp_path / 'cs.db'
    conn = sqlite3.connect(str(db_path), isolation_level=None)
    create_tables(conn, TABLES, with_indexes=True)
    v591.migrate_conn(conn)
    v610.migrate_conn(conn)
    conn.execute(
        "INSERT INTO number_sequences (tenant_id, code, name, pattern, "
        "date_field, start_value, on_exhaust, status) VALUES "
        "(1, 'CASE_NO', '案例编号', 'CASE-{DATE:yyyymmdd}-{SEQ:4}', "
        "'detected_date', 1, 'error', 'active')")
    ds = MemDataSource(conn)
    ensure_outbox_table(ds)
    return {'conn': conn, 'ds': ds, 'service': HelpdeskService(ds)}


def _open_cs(env, **extra):
    payload = {
        'case_type_code': 'cs_inquiry',
        'title': '这件衣服有货吗',
        'description': '想确认尺码库存',
        'channel': 'AGENT',
        'org_id': 1,
    }
    payload.update(extra)
    return env['service'].open_ticket(payload, actor='cs_agent_1')


def test_cs_type_open_reply_resolve_close_csat(helpdesk_env):
    env = helpdesk_env
    case = _open_cs(env)
    case_id = case['id']
    row = env['conn'].execute(
        'SELECT status, stage, first_response_due_at, due_at, '
        'case_type_code FROM cases WHERE id=?', (case_id,)).fetchone()
    assert row[0] == 'open'
    assert row[1] == 'triage'
    assert row[2] is not None and row[3] is not None
    assert row[4] == 'cs_inquiry'

    # 坐席回复 → 首响 + in_progress
    env['service'].post_message(
        case_id, '在的，我帮您查一下库存', visibility='PUBLIC',
        direction='AGENT', actor='cs_agent_1')
    status, stage, first_at = env['conn'].execute(
        'SELECT status, stage, first_responded_at FROM cases WHERE id=?',
        (case_id,)).fetchone()
    assert status == 'in_progress'
    assert first_at is not None

    # 关闭码不在类型 close_codes 内 → 拒绝
    with pytest.raises(HelpdeskServiceError) as err:
        env['service'].resolve(case_id, '已解答', actor='cs_agent_1',
                               close_code='other')
    assert err.value.code == HELPDESK_CLOSE_CODE_INVALID

    resolved = env['service'].resolve(
        case_id, '已答复库存', actor='cs_agent_1', close_code='answered')
    assert resolved['status'] == 'resolved'
    assert resolved['close_code'] == 'answered'
    assert resolved['stage'] == 'resolved'
    closed = env['service'].close(case_id, actor='cs_agent_1')
    assert closed['status'] == 'closed'
    csat = env['service'].submit_csat(
        case_id, 5, comment='满意', actor='customer_1')
    assert float(csat['csat_score']) == 5.0

    # 其它 cs_* 类型同样可开单
    for code in ('cs_logistics', 'cs_complaint', 'cs_after_sale_help'):
        other = _open_cs(env, case_type_code=code, title='测试 %s' % code)
        assert other['case_type_code'] == code
        assert other['status'] == 'open'


def test_close_code_dictionary_extensible_without_code_change(helpdesk_env):
    env = helpdesk_env
    # 字典本身可扩：写入新的枚举值（元数据新增，不改代码）
    env['conn'].execute(
        "INSERT INTO enum_values (enum_type_id, code, name, name_en, "
        "sort_order, is_active, is_system) VALUES "
        "('case_close_code', 'goodwill', '善意处理', 'goodwill', 99, 1, 0)")
    env['conn'].commit()
    assert env['conn'].execute(
        "SELECT COUNT(*) FROM enum_values WHERE enum_type_id='case_close_code' "
        "AND code='goodwill'").fetchone()[0] == 1

    # 类型 config.close_codes 扩入既有关闭码 'other'（配置驱动，不改代码）
    case = _open_cs(env)
    cfg_row = env['conn'].execute(
        "SELECT config FROM case_types WHERE code='cs_inquiry'").fetchone()
    config = json.loads(cfg_row[0])
    config['close_codes'] = list(config['close_codes']) + ['other']
    env['conn'].execute(
        "UPDATE case_types SET config=? WHERE code='cs_inquiry'",
        (json.dumps(config, ensure_ascii=False),))
    env['conn'].commit()
    resolved = env['service'].resolve(
        case['id'], '按既定关闭码处理', actor='cs_agent_1', close_code='other')
    assert resolved['status'] == 'resolved'
    assert resolved['close_code'] == 'other'


# ─────────────────────────────────────────────────────────────────────────────
# 4. C-E-4：omni_after_sale case 状态由 CaseService 驱动
# ─────────────────────────────────────────────────────────────────────────────

def test_omni_after_sale_status_driven_by_case_service():
    source = open(
        os.path.join(os.path.dirname(os.path.abspath(__file__)),
                     '..', '..', 'services', 'omni_after_sale_service.py'),
        encoding='utf-8').read()
    # 不直接写 cases 状态：状态写入只经 CaseService
    assert 'UPDATE cases SET status' not in source
    assert "insert('cases'" not in source
    assert 'self._case_service().open_case(' in source
    assert 'self._case_service().cancel_case(' in source
    assert 'begin_processing(' in source

    exec_source = open(
        os.path.join(os.path.dirname(os.path.abspath(__file__)),
                     '..', '..', 'services', 'case_executors',
                     'omni_after_sale.py'),
        encoding='utf-8').read()
    # 执行器不直接改 case 表，状态由 CaseService 独占
    assert 'UPDATE cases' not in exec_source
    assert "insert('cases'" not in exec_source

    from meta.services.case_executors import omni_after_sale as exec_mod
    codes = set(exec_mod.registered_action_codes(exec_mod.CASE_TYPE_CODE))
    assert {'approve', 'reject', 'inspect', 'request_refund', 'resolve'} \
        <= codes


def test_omni_after_sale_case_resolve_with_new_close_code(tmp_path):
    """新 close_code（completed）可经 CaseService 解决 / 关闭 omni_after_sale。"""
    from meta.services.case_service import CaseService

    db_path = tmp_path / 'omni.db'
    conn = sqlite3.connect(str(db_path), isolation_level=None)
    create_tables(conn, TABLES, with_indexes=True)
    v591.migrate_conn(conn)
    v610.migrate_conn(conn)
    conn.execute(
        "INSERT INTO number_sequences (tenant_id, code, name, pattern, "
        "date_field, start_value, on_exhaust, status) VALUES "
        "(1, 'CASE_NO', '案例编号', 'CASE-{DATE:yyyymmdd}-{SEQ:4}', "
        "'detected_date', 1, 'error', 'active')")
    ds = MemDataSource(conn)
    ensure_outbox_table(ds)
    service = CaseService(ds)
    case = service.open_case({
        'case_type_code': 'omni_after_sale',
        'source_object_type': 'sales_order',
        'source_object_id': '100',
        'title': '售后申请 SO-100',
        'channel': 'API',
        'lines': [{'source_line_type': 'sales_order_line',
                   'source_line_id': '1001', 'qty_affected': 1,
                   'amount': 100}],
    }, actor='system:omni')
    assert case['status'] == 'open'
    service.begin_processing(case['id'], actor='system:omni')
    resolved = service.resolve_case(
        case['id'], close_code='completed', note='退款与平台同步完成',
        actor='system:omni')
    assert resolved['status'] == 'resolved'
    assert resolved['close_code'] == 'completed'
    closed = service.close_case(case['id'], actor='system:omni')
    assert closed['status'] == 'closed'

# --- P2 PG 兼容（批 70）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.tests import test_db_support as _p2_tds
    seed = request.getfixturevalue('platform_migrated_seed')
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
