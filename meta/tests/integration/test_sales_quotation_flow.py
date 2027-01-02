# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 批227 双后端化：报价单迁移链测试直连 SQLite 文件，PG 下模块级 skip
# ALLOW_RAW_SQL: 批227 双后端化：既有 SQLite 专项测试保留裸 SQL/PRAGMA 断言
"""[P2] 销售报价单端到端结构 / 行为集成（L2）

依据 docs/specs/spec-sales-quotation-object-model-2026-11-17.md v1.4 §11 / §12 P2。

流程（全程只碰 tmp_path，不启停服务）：
  1. 临时空 SQLite → 按 YAML 建基线
  2. 跑全部迁移（含 v298 / v302 种子）
  3. 断言 P2 字段、SQL_ALT 种子、批量过期、备选行默认不转单

不做框架级建单：报价取价 / 状态机 / 转化已有单元测试覆盖；
本文件守住「迁移链最终形态」这一层。

ALLOW_RAW_SQL: 结构/种子断言需要直接读 PRAGMA 与种子表，且夹具造数需裸 INSERT。
"""
import pytest

from meta.tests import test_db_support as _b227_tds

pytestmark = [
    pytest.mark.integration,
    pytest.mark.slow,
    pytest.mark.skipif(
        _b227_tds.current_backend() != 'sqlite',
        reason='批227: 报价单迁移链测试直连 SQLite 文件，PG 下模块级 skip'),
]

from meta.core.datasource import get_data_source

TODAY = '2026-11-18'


@pytest.fixture(scope='module')
def migrated_db(tmp_path_factory, platform_migrated_seed):
    """[TEST-EFF P0-3] 全量建库+迁移 (~110s) 改由 session 级种子缓存提供, 此处只拷贝。"""
    from meta.tests.conftest import _snapshot_db

    db_path = tmp_path_factory.mktemp('sq_flow') / 'sq_flow.db'
    _snapshot_db(platform_migrated_seed, db_path)
    ds = get_data_source('sqlite', path=str(db_path))
    try:
        yield ds
    finally:
        ds.disconnect()


def _columns(ds, table):
    return {row['name'] for row in ds.query('PRAGMA table_info(%s)' % table)}


def _line_type_id(ds, code):
    rows = ds.query(
        "SELECT id FROM type_definitions WHERE scope_bo='sales_quotation' "
        "AND level='line' AND code=?", [code])
    return rows[0]['id'] if rows else None


def test_p2_columns_exist_after_migrations(migrated_db):
    assert 'order_probability' in _columns(migrated_db, 'sales_quotations')
    assert 'reject_reason' in _columns(migrated_db, 'sales_quotation_lines')


def test_alt_line_type_seeded(migrated_db):
    rows = migrated_db.query(
        "SELECT code, line_category, delivery_relevant, status "
        "FROM type_definitions WHERE scope_bo='sales_quotation' "
        "AND level='line' AND code='SQL_ALT'")
    assert rows, '缺少备选行类型 SQL_ALT'
    assert rows[0]['line_category'] == 'material'
    assert int(rows[0]['delivery_relevant']) == 1
    assert rows[0]['status'] == 'active'


def test_alt_lines_are_excluded_from_full_conversion(migrated_db):
    from meta.services.sales_quotation_conversion_service import (
        SalesQuotationConversionService,
    )

    service = SalesQuotationConversionService(data_source=migrated_db)
    std_id = _line_type_id(migrated_db, 'SQL_STD')
    alt_id = _line_type_id(migrated_db, 'SQL_ALT')
    quote_lines = [
        {'id': 1, 'line_no': '10', 'line_type_id': std_id, 'qty': 2,
         'unit_price': 10, 'item_id': 1, 'status': 'open'},
        {'id': 2, 'line_no': '20', 'line_type_id': alt_id, 'qty': 1,
         'unit_price': 5, 'item_id': 2, 'status': 'open'},
        {'id': 3, 'line_no': '30', 'line_type_id': std_id, 'qty': 1,
         'unit_price': 8, 'item_id': 3, 'status': 'cancelled'},
    ]
    picked = service._pick_lines(quote_lines, None)
    assert [row['id'] for row in picked] == [1]

    # 显式选中备选行仍允许（把备选价带进订单）
    picked = service._pick_lines(quote_lines, [{'quote_line_id': 2, 'qty': 1}])
    assert [row['id'] for row in picked] == [2]


def test_batch_expire_only_moves_overdue_submitted(migrated_db):
    from meta.services.sales_quotation_guard_service import (
        SalesQuotationGuardService,
    )

    ds = migrated_db
    # 本用例只验证过期扫描/状态推进；引用表种子不在关注范围，关闭外键检查
    ds.execute('PRAGMA foreign_keys=OFF')
    ds.execute(
        "INSERT INTO sales_quotations (quote_no, document_type_id, quote_date, "
        "valid_to, status, approval_status, customer_account_id, org_id, "
        "sales_org_id, currency_id, net_amount, tax_amount, gross_amount) "
        "VALUES ('SQ-T-001', 1, ?, ?, 'submitted', 'not_required', 1, 1, 1, 1, "
        "0, 0, 0)", [TODAY, '2026-01-01'])
    ds.execute(
        "INSERT INTO sales_quotations (quote_no, document_type_id, quote_date, "
        "valid_to, status, approval_status, customer_account_id, org_id, "
        "sales_org_id, currency_id, net_amount, tax_amount, gross_amount) "
        "VALUES ('SQ-T-002', 1, ?, ?, 'accepted', 'approved', 1, 1, 1, 1, "
        "0, 0, 0)", [TODAY, '2026-01-01'])

    guard = SalesQuotationGuardService(ds, today=TODAY)
    assert guard.expire_stale() >= 1

    rows = ds.query(
        "SELECT quote_no, status FROM sales_quotations "
        "WHERE quote_no IN ('SQ-T-001', 'SQ-T-002') ORDER BY quote_no")
    status = {row['quote_no']: row['status'] for row in rows}
    assert status['SQ-T-001'] == 'expired'
    assert status['SQ-T-002'] == 'accepted'
