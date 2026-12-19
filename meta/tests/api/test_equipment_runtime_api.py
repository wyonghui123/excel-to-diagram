# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 用例用最小 DDL 建 equipment / equipment_downtimes 夹具表。
"""设备运行时只读看板 API（/api/v2/equipment-runtime）。

覆盖：
  · board 按设备一行返回状态 / 进行中停机 / KPI（区间裁剪、MTTR、可用率）；
  · kpi 单设备同口径；参数校验（缺参 / 非法时间 / 设备不存在）；
  · org_id 过滤。
"""

import pytest
from flask import Flask

from meta.core.datasource import get_data_source
from meta.services import auth_middleware as auth_mw
from meta.services import token_version_service as tvs_mod
from meta.services.token_service import TokenService
from meta.tests import test_db_support as _tds


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

DDL = (
    """CREATE TABLE equipment (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        equipment_no VARCHAR(64),
        name VARCHAR(128),
        lifecycle_status VARCHAR(32),
        operational_status VARCHAR(32),
        org_id INTEGER,
        resource_id INTEGER,
        tenant_id INTEGER DEFAULT 1
    )""",
    """CREATE TABLE equipment_downtimes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        downtime_no VARCHAR(64) NOT NULL,
        equipment_id INTEGER NOT NULL,
        start_at DATETIME NOT NULL,
        end_at DATETIME,
        downtime_type VARCHAR(20) NOT NULL,
        reason_code_id INTEGER,
        reason_code VARCHAR(64),
        reason_name VARCHAR(128),
        source VARCHAR(20),
        work_order_id INTEGER,
        comment TEXT,
        created_at DATETIME,
        updated_at DATETIME,
        tenant_id INTEGER DEFAULT 1
    )""",
)

WINDOW = 'from=2026-11-01 00:00:00&to=2026-11-30 00:00:00'
HEADERS = {'Authorization': 'Bearer test-token'}
OBSERVED = 29 * 24 * 60  # 41760 分钟


@pytest.fixture()
def client(tmp_path, monkeypatch):
    ds = _tds.new_compat_conn()
    for ddl in DDL:
        ds.execute(ddl)
    ds.commit()

    import meta.api.equipment_runtime_api as api
    api.init_equipment_runtime_ds(ds)

    monkeypatch.setattr(auth_mw, 'is_self_service', lambda: True)
    monkeypatch.setattr(auth_mw.token_blacklist_service, 'is_blacklisted',
                        lambda token: False)
    monkeypatch.setattr(TokenService, 'verify_token', staticmethod(
        lambda token: {'user_id': 1, 'username': 'tester',
                       'token_version': 0}))
    monkeypatch.setattr(tvs_mod.token_version_service, 'check',
                        lambda user_id, version: True)

    app = Flask(__name__)
    app.config['TESTING'] = True
    app.register_blueprint(api.equipment_runtime_bp)
    with app.test_client() as test_client:
        yield test_client, ds
    api._ds = None


def _seed(ds):
    closed_eq = ds.insert('equipment', {
        'equipment_no': 'EQ-001', 'name': '注塑机',
        'lifecycle_status': 'INSTALLED', 'operational_status': 'IDLE',
        'org_id': 1,
    })
    open_eq = ds.insert('equipment', {
        'equipment_no': 'EQ-002', 'name': '压铸机',
        'lifecycle_status': 'IN_SERVICE', 'operational_status': 'DOWN',
        'org_id': 1,
    })
    ds.insert('equipment_downtimes', {
        'downtime_no': 'ED-20261110-0001', 'equipment_id': closed_eq,
        'start_at': '2026-11-10 08:00:00', 'end_at': '2026-11-10 09:00:00',
        'downtime_type': 'unplanned', 'reason_code': 'EQUIP_FAILURE',
        'reason_name': '设备故障', 'source': 'MANUAL',
    })
    ds.insert('equipment_downtimes', {
        'downtime_no': 'ED-20261120-0001', 'equipment_id': open_eq,
        'start_at': '2026-11-20 10:00:00', 'end_at': None,
        'downtime_type': 'unplanned', 'reason_code': 'EQUIP_FAILURE',
        'reason_name': '设备故障', 'source': 'MANUAL',
    })
    ds.commit()
    return closed_eq, open_eq


def test_board_returns_one_row_per_equipment(client):
    test_client, ds = client
    _seed(ds)

    response = test_client.get('/api/v2/equipment-runtime/board?' + WINDOW,
                               headers=HEADERS)

    assert response.status_code == 200
    payload = response.get_json()
    assert payload['success'] is True
    data = payload['data']
    assert data['total'] == 2
    assert data['formula_version'] == 'p1'
    first, second = data['items']

    assert first['equipment_no'] == 'EQ-001'
    assert first['operational_status'] == 'IDLE'
    assert first['open_downtime'] is None
    assert first['downtime_minutes'] == 60.0
    assert first['unplanned_minutes'] == 60.0
    assert first['event_count'] == 1
    assert first['mttr_minutes'] == 60.0
    assert first['observed_minutes'] == OBSERVED
    assert first['availability_pct'] == round(
        (1 - 60 / OBSERVED) * 100, 2)

    assert second['equipment_no'] == 'EQ-002'
    assert second['open_downtime'] is not None
    assert second['open_downtime']['downtime_no'] == 'ED-20261120-0001'
    assert second['open_downtime']['elapsed_minutes'] > 0
    assert second['downtime_minutes'] == 13800.0
    assert second['mttr_minutes'] == 13800.0


def test_board_org_filter(client):
    test_client, ds = client
    _seed(ds)
    ds.insert('equipment', {
        'equipment_no': 'EQ-009', 'name': '其他组织设备',
        'lifecycle_status': 'INSTALLED', 'operational_status': 'IDLE',
        'org_id': 2,
    })
    ds.commit()

    response = test_client.get(
        '/api/v2/equipment-runtime/board?' + WINDOW + '&org_id=1',
        headers=HEADERS)

    assert response.status_code == 200
    codes = [row['equipment_no'] for row in response.get_json()['data']['items']]
    assert codes == ['EQ-001', 'EQ-002']


def test_kpi_single_equipment(client):
    test_client, ds = client
    _seed(ds)

    response = test_client.get(
        '/api/v2/equipment-runtime/kpi?' + WINDOW + '&equipment_id=1',
        headers=HEADERS)

    assert response.status_code == 200
    data = response.get_json()['data']
    assert data['equipment_no'] == 'EQ-001'
    assert data['mttr_minutes'] == 60.0
    assert data['availability_pct'] == round((1 - 60 / OBSERVED) * 100, 2)
    assert data['formula_version'] == 'p1'


def test_kpi_requires_equipment_id(client):
    test_client, _ds = client

    response = test_client.get('/api/v2/equipment-runtime/kpi?' + WINDOW,
                               headers=HEADERS)

    assert response.status_code == 400
    payload = response.get_json()
    assert payload['success'] is False
    assert payload['code'] == 'INVALID_ARGUMENT'


def test_kpi_unknown_equipment_returns_404(client):
    test_client, _ds = client

    response = test_client.get(
        '/api/v2/equipment-runtime/kpi?' + WINDOW + '&equipment_id=999',
        headers=HEADERS)

    assert response.status_code == 404
    assert response.get_json()['code'] == 'EQUIPMENT_NOT_FOUND'


def test_board_rejects_invalid_window(client):
    test_client, _ds = client

    response = test_client.get(
        '/api/v2/equipment-runtime/board?from=2026-13-99&to=2026-11-30',
        headers=HEADERS)

    assert response.status_code == 400
    assert response.get_json()['code'] == 'INVALID_ARGUMENT'


def test_board_rejects_reversed_window(client):
    test_client, _ds = client

    response = test_client.get(
        '/api/v2/equipment-runtime/board?from=2026-11-30&to=2026-11-01',
        headers=HEADERS)

    assert response.status_code == 400
    assert response.get_json()['code'] == 'INVALID_ARGUMENT'