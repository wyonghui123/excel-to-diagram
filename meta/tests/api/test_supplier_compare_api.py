# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 批225 双后端化：SQLite 专有夹具/用例已显式 PG skip，保留 SQLite 基线路径
# ALLOW_RAW_SQL: 复用 test_supplier_sourcing_all 的临时库夹具（裸 sqlite3 DDL/DML），
#   不触碰生产库；本文件自身无内联 SQL。
"""供应商寻源比价 API（spec §6.3 / §11）

覆盖：
  · `sealed` 且未到 `due_at` → 403 + `SEALED_BEFORE_DUE`；
  · `open` → 200，返回 `negotiation / responses / lines[].offers / summary`；
  · N-24 有效响应：同供应商旧修订不出现；
  · `blind` 截止后 `supplier_name == '***'`。

被测端点：`meta/api/supplier_sourcing_api.py::get_comparison`。
登录 / 权限：按现有 API 测试做法注入 TokenService 桩与 `evaluate_code`，
不修改生产装饰器行为。
"""

import pytest
from flask import Flask

import meta.api.decorators as api_decorators
import meta.services.auth_middleware as auth_mw
from meta.api.supplier_sourcing_api import (
    init_supplier_sourcing_services,
    supplier_sourcing_bp,
)
from meta.tests.service.supplier.test_supplier_sourcing_all import (
    DUE_FUTURE,
    DUE_PAST,
    SUPPLIER_A,
    SUPPLIER_B,
    add_response,
    build_db,
    create_negotiation,
)

pytestmark = [pytest.mark.integration, pytest.mark.api]

AUTH_HEADERS = {'Authorization': 'Bearer supplier-sourcing-test'}
COMPARISON_URL = '/api/v2/supplier-sourcing/negotiations/{0}/comparison'

CURRENCY_RATES_DDL = (
    'CREATE TABLE currency_rates ('
    ' id INTEGER PRIMARY KEY AUTOINCREMENT,'
    ' currency_id INTEGER, to_currency_id INTEGER, rate_type TEXT,'
    ' rate REAL, valid_from TEXT, valid_to TEXT)')

ITEMS_DDL = ('CREATE TABLE items (id INTEGER PRIMARY KEY, base_uom INTEGER)')
ITEM_UOM_DDL = (
    'CREATE TABLE item_uom_conversions ('
    ' id INTEGER PRIMARY KEY AUTOINCREMENT,'
    ' item_id INTEGER, uom_id INTEGER, factor REAL)')


def _seed_usd(conn, rate=None):
    """补 USD 币种；（可选）补 USD→CNY 汇率。"""
    conn.execute("INSERT INTO currencies (id, code, name) "
                 "VALUES (2, 'USD', '美元')")
    if rate is not None:
        conn.execute(CURRENCY_RATES_DDL)
        conn.execute(
            "INSERT INTO currency_rates (currency_id, to_currency_id, "
            " rate_type, rate, valid_from) VALUES (2, 1, 'spot', ?, '2020-01-01')",
            [rate])


def _offers_by_supplier(data):
    return {offer['supplier_party_id']: offer
            for offer in data['lines'][0]['offers']}


class _StubTokenService:
    """登录桩：任意 token 视为固定测试用户。"""

    @staticmethod
    def verify_token(token):
        return {'user_id': 1, 'username': 'tester', 'token_version': 0}


class _StubBlacklist:
    @staticmethod
    def is_blacklisted(token):
        return False


@pytest.fixture()
def api_env(tmp_path, monkeypatch):
    """临时库 + Flask 测试客户端（蓝图 + 服务数据源均指向临时库）。"""
    from meta.tests import test_db_support as _tds
    if _tds.current_backend() != 'sqlite':
        pytest.skip(reason='复用 SQLite 模板库夹具（test_supplier_sourcing_all.build_db）验证比较 API，PG profile 禁止 sqlite3')
    conn, ds = build_db(tmp_path)
    monkeypatch.setattr(auth_mw, 'TokenService', _StubTokenService)
    monkeypatch.setattr(auth_mw, 'token_blacklist_service', _StubBlacklist)
    monkeypatch.setattr(api_decorators, 'evaluate_code',
                        lambda user_info, permission_code: True)

    app = Flask(__name__)
    app.config.update(TESTING=True)
    app.register_blueprint(supplier_sourcing_bp)
    init_supplier_sourcing_services(ds)

    with app.test_client() as client:
        yield client, conn, ds
    conn.close()


def _get(client, negotiation_id):
    return client.get(COMPARISON_URL.format(negotiation_id), headers=AUTH_HEADERS)


def test_sealed_before_due_returns_403(api_env):
    client, _conn, ds = api_env
    negotiation_id, _ = create_negotiation(
        ds, visibility_mode='sealed', due_at=DUE_FUTURE)

    response = _get(client, negotiation_id)

    assert response.status_code == 403
    payload = response.get_json()
    assert payload['success'] is False
    assert payload['code'] == 'SEALED_BEFORE_DUE'


def test_open_mode_returns_comparison_matrix(api_env):
    client, _conn, ds = api_env
    negotiation_id, line_ids = create_negotiation(
        ds, visibility_mode='open', due_at=DUE_PAST, status='bidding_closed')
    line_id = line_ids[0]
    add_response(ds, negotiation_id, SUPPLIER_A, 1, [(line_id, 100, 10.5)])
    add_response(ds, negotiation_id, SUPPLIER_B, 1, [(line_id, 100, 11.2)])

    response = _get(client, negotiation_id)

    assert response.status_code == 200
    payload = response.get_json()
    assert payload['success'] is True
    data = payload['data']
    assert {'negotiation', 'responses', 'lines', 'summary'} <= set(data)

    assert data['negotiation']['id'] == negotiation_id
    assert data['negotiation']['visibility_mode'] == 'open'
    assert data['negotiation']['currency'] == 'CNY'
    assert data['summary']['line_count'] == 1
    assert data['summary']['response_count'] == 2

    line = data['lines'][0]
    assert line['negotiation_line_id'] == line_id
    assert line['uom'] == 'PCS'
    assert len(line['offers']) == 2
    offer = line['offers'][0]
    assert {'response_line_id', 'supplier_party_id', 'supplier_name',
            'unit_price', 'currency', 'award_status', 'awarded_qty',
            'price_break'} <= set(offer)
    assert offer['supplier_name'] in ('甲供应商', '乙供应商')
    assert {round(item['unit_price'], 2) for item in line['offers']} == {10.5, 11.2}


def test_effective_responses_exclude_old_revision(api_env):
    client, _conn, ds = api_env
    negotiation_id, line_ids = create_negotiation(
        ds, visibility_mode='open', due_at=DUE_PAST, status='bidding_closed')
    line_id = line_ids[0]
    # 供应商 A 提交两版；旧版价格不得出现在矩阵里
    add_response(ds, negotiation_id, SUPPLIER_A, 1, [(line_id, 100, 10.0)])
    add_response(ds, negotiation_id, SUPPLIER_A, 2, [(line_id, 100, 9.0)])

    response = _get(client, negotiation_id)

    assert response.status_code == 200
    data = response.get_json()['data']
    assert data['summary']['response_count'] == 1
    assert data['responses'][0]['revision_no'] == 2
    offers = data['lines'][0]['offers']
    assert [offer['unit_price'] for offer in offers] == [9.0]


def test_blind_mode_masks_supplier_name_after_due(api_env):
    client, _conn, ds = api_env
    negotiation_id, line_ids = create_negotiation(
        ds, visibility_mode='blind', due_at=DUE_PAST, status='bidding_closed')
    line_id = line_ids[0]
    add_response(ds, negotiation_id, SUPPLIER_A, 1, [(line_id, 100, 10.0)])
    add_response(ds, negotiation_id, SUPPLIER_B, 1, [(line_id, 100, 11.0)])

    response = _get(client, negotiation_id)

    assert response.status_code == 200
    data = response.get_json()['data']
    assert {row['supplier_name'] for row in data['responses']} == {'***'}
    names = {offer['supplier_name'] for offer in data['lines'][0]['offers']}
    assert names == {'***'}
    # 盲评只隐名，价格照常可见
    assert {offer['unit_price'] for offer in data['lines'][0]['offers']} == {10.0, 11.0}


def test_comparison_converts_currency_and_marks_best(api_env):
    """多币种折算到谈判币，并由后端标记最优价。"""
    client, conn, ds = api_env
    _seed_usd(conn, rate=7.0)
    negotiation_id, line_ids = create_negotiation(
        ds, visibility_mode='open', due_at=DUE_PAST, status='bidding_closed')
    line_id = line_ids[0]
    add_response(ds, negotiation_id, SUPPLIER_A, 1, [(line_id, 100, 10.0)])
    add_response(ds, negotiation_id, SUPPLIER_B, 1, [(line_id, 100, 1.2)],
                 currency_id=2)

    response = _get(client, negotiation_id)

    assert response.status_code == 200
    data = response.get_json()['data']
    offers = _offers_by_supplier(data)
    assert offers[SUPPLIER_A]['fx_rate'] == 1.0
    assert offers[SUPPLIER_A]['unit_price'] == 10.0
    assert offers[SUPPLIER_B]['price_currency'] == 'USD'
    assert offers[SUPPLIER_B]['price_original'] == 1.2
    assert round(offers[SUPPLIER_B]['price_base'], 2) == 8.4
    assert offers[SUPPLIER_B]['currency'] == 'CNY'

    line = data['lines'][0]
    assert offers[SUPPLIER_B]['is_best'] is True
    assert offers[SUPPLIER_A]['is_best'] is False
    assert line['best_supplier_id'] == SUPPLIER_B
    assert round(line['best_price_base'], 2) == 8.4


def test_comparison_missing_fx_rate_returns_422(api_env):
    """币种不同且无汇率 → FX_RATE_MISSING，不静默按 1:1 处理。"""
    client, conn, ds = api_env
    _seed_usd(conn, rate=None)
    negotiation_id, line_ids = create_negotiation(
        ds, visibility_mode='open', due_at=DUE_PAST, status='bidding_closed')
    add_response(ds, negotiation_id, SUPPLIER_A, 1,
                 [(line_ids[0], 100, 10.0)], currency_id=2)

    response = _get(client, negotiation_id)

    assert response.status_code == 422
    assert response.get_json()['code'] == 'FX_RATE_MISSING'


def test_comparison_converts_uom_to_negotiation_unit(api_env):
    """响应单位与谈判单位不同 → 按换算率折算到谈判单位。"""
    client, conn, ds = api_env
    conn.execute("INSERT INTO uoms (id, code, name) VALUES (4, 'KG', '千克')")
    conn.execute(ITEMS_DDL)
    conn.execute(ITEM_UOM_DDL)
    conn.execute("INSERT INTO items (id, base_uom) VALUES (901, 4)")
    # 1 PCS = 1000 KG
    conn.execute("INSERT INTO item_uom_conversions (item_id, uom_id, factor) "
                 "VALUES (901, 3, 1000)")
    negotiation_id, line_ids = create_negotiation(
        ds, visibility_mode='open', due_at=DUE_PAST, status='bidding_closed')
    line_id = line_ids[0]
    ds.execute('UPDATE supplier_negotiation_lines SET uom_id = 4 WHERE id = ?',
               [line_id])
    response_a = add_response(ds, negotiation_id, SUPPLIER_A, 1,
                              [(line_id, 2, 5000.0)])
    ds.execute('UPDATE supplier_response_lines SET uom_id = 3 '
               ' WHERE response_id = ?', [response_a])

    response = _get(client, negotiation_id)

    assert response.status_code == 200
    data = response.get_json()['data']
    line = data['lines'][0]
    assert line['uom'] == 'KG'
    offer = line['offers'][0]
    assert offer['uom'] == 'KG'
    assert offer['uom_factor'] == 1000.0
    assert offer['unit_price'] == 5.0


def test_comparison_uom_conversion_missing_returns_422(api_env):
    """单位不同且无换算关系 → UOM_CONVERSION_MISSING。"""
    client, _conn, ds = api_env
    negotiation_id, line_ids = create_negotiation(
        ds, visibility_mode='open', due_at=DUE_PAST, status='bidding_closed')
    response_a = add_response(ds, negotiation_id, SUPPLIER_A, 1,
                              [(line_ids[0], 100, 10.0)])
    ds.execute('UPDATE supplier_response_lines SET uom_id = 4 '
               ' WHERE response_id = ?', [response_a])

    response = _get(client, negotiation_id)

    assert response.status_code == 422
    assert response.get_json()['code'] == 'UOM_CONVERSION_MISSING'


def test_expired_response_excluded_from_comparison(api_env):
    """报价有效期已过 → 不进入比价矩阵。"""
    client, conn, ds = api_env
    negotiation_id, line_ids = create_negotiation(
        ds, visibility_mode='open', due_at=DUE_PAST, status='bidding_closed')
    line_id = line_ids[0]
    add_response(ds, negotiation_id, SUPPLIER_A, 1, [(line_id, 100, 10.0)])
    response_b = add_response(ds, negotiation_id, SUPPLIER_B, 1,
                              [(line_id, 100, 9.0)])
    ds.execute("UPDATE supplier_responses SET valid_to = '2020-01-01' "
               ' WHERE id = ?', [response_b])

    response = _get(client, negotiation_id)

    assert response.status_code == 200
    data = response.get_json()['data']
    assert data['summary']['response_count'] == 1
    assert [row['supplier_party_id'] for row in data['responses']] == [SUPPLIER_A]
    assert len(data['lines'][0]['offers']) == 1


# --- P2 PG 兼容（批 66）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        # SQLite 后端保持基线行为（不预建种子、不切租户上下文）
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
