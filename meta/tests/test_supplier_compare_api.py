# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 复用 test_supplier_sourcing 的临时库夹具（裸 sqlite3 DDL/DML），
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
from meta.tests.test_supplier_sourcing import (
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
        ds, visibility_mode='open', due_at=DUE_PAST, status='closed')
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
        ds, visibility_mode='open', due_at=DUE_PAST, status='closed')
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
        ds, visibility_mode='blind', due_at=DUE_PAST, status='closed')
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
