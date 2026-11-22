# -*- coding: utf-8 -*-
"""质量检验 P0 端到端（T12 / W6 出口）。

覆盖（真实 create_app + 快照库，HTTP 全链）:
  1. 主链: 手工建单 → start → 录入结果 → complete(accept)
     · 检验单落库为 accepted
     · 批次质量状态 inspection → unrestricted
  2. 负例: 服务物料建单 → 400 QUALITY_SERVICE_ITEM
  3. 负例: 合格结果却选择返工 → 400 QUALITY_DISPOSITION_INVALID
  4. 拒收: 不合格结果 → rejected + 批次 blocked + 自动建质量议题

运行: python d:\\filework\\test.py --file meta/tests/e2e/test_quality_inspection_e2e.py
"""
import sys
from pathlib import Path

import pytest

project_root = Path(__file__).resolve().parents[3]
if str(project_root) not in sys.path:
    sys.path.insert(0, str(project_root))

pytestmark = pytest.mark.e2e

GOODS_ITEM = 900001
SERVICE_ITEM = 900002
BATCH_ID = 900001
BASE = '/api/v1/quality/inspections'


@pytest.fixture(scope='module')
def client():
    from meta.server import create_app

    app = create_app()
    test_client = app.test_client()
    login = test_client.get('/api/v1/auth/dev-login?username=admin')
    assert login.status_code == 200, login.data
    return test_client


@pytest.fixture()
def db_path():
    from meta.core.db_path import get_meta_db_path

    return get_meta_db_path()


@pytest.fixture()
def seeded(client, db_path):
    """每个用例前重置质量夹具（依赖 client，保证表已建）。返回 org/uom 落点。"""
    from meta.tests.shared.quality_fixtures import e2e_connection, seed_e2e_quality

    conn = e2e_connection(db_path)
    try:
        ids = seed_e2e_quality(conn)
        conn.commit()
    finally:
        conn.close()
    yield ids


def _create_manual(client, ids, **overrides):
    payload = {
        'org_id': ids['org_id'], 'item_id': GOODS_ITEM, 'batch_id': BATCH_ID,
        'uom_id': ids['uom_id'], 'lot_qty': 10, 'inspection_date': '2026-11-22',
    }
    payload.update(overrides)
    return client.post(BASE, json=payload)


def test_manual_chain_to_release(client, seeded, db_path):
    """主链：建单 → 开始 → 录结果 → 合格接收 → 批次放行。"""
    created = _create_manual(client, seeded)
    body = created.get_json()
    assert created.status_code == 200, body
    inspection_id = body['data']['inspection_id']
    assert body['data']['inspection_no'].startswith('QIN-')

    detail = client.get('{0}/{1}'.format(BASE, inspection_id))
    data = detail.get_json()['data']
    assert data['status'] == 'pending'
    assert data['source_doc_type'] == 'manual'
    assert data['plan_id'] == 900002, '应命中库存检验计划（快照）'
    assert len(data['lines']) == 1, data['lines']
    line_id = data['lines'][0]['id']

    listed = client.get(BASE, query_string={'org_id': seeded['org_id']})
    assert listed.status_code == 200
    assert listed.get_json()['data']['total'] >= 1

    started = client.post('{0}/{1}/start'.format(BASE, inspection_id))
    assert started.status_code == 200, started.get_json()
    assert started.get_json()['data']['status'] == 'in_progress'

    saved = client.post('{0}/{1}/results'.format(BASE, inspection_id),
                        json={'lines': [{'id': line_id, 'result_value': '5'}]})
    assert saved.status_code == 200, saved.get_json()
    assert saved.get_json()['data']['result'] == 'pass'

    done = client.post('{0}/{1}/complete'.format(BASE, inspection_id),
                       json={'disposition': 'accept'})
    result = done.get_json()
    assert done.status_code == 200, result
    assert result['data']['status'] == 'accepted'
    assert result['data']['result'] == 'pass'
    assert result['data']['disposition'] == 'accept'

    from meta.tests.shared.quality_fixtures import batch_quality_status, e2e_connection

    conn = e2e_connection(db_path)
    try:
        assert batch_quality_status(conn, BATCH_ID) == 'unrestricted'
    finally:
        conn.close()


def test_rejected_opens_quality_case(client, seeded, db_path):
    """拒收：不合格结果 → 判定 rejected、批次 blocked、议题落库（T14/T17）。"""
    created = _create_manual(client, seeded)
    inspection_id = created.get_json()['data']['inspection_id']

    detail = client.get('{0}/{1}'.format(BASE, inspection_id)).get_json()['data']
    line_id = detail['lines'][0]['id']

    client.post('{0}/{1}/start'.format(BASE, inspection_id))
    client.post('{0}/{1}/results'.format(BASE, inspection_id),
                json={'lines': [{'id': line_id, 'result_value': '9'}]})

    done = client.post('{0}/{1}/complete'.format(BASE, inspection_id),
                       json={'disposition': 'rework', 'note': '尺寸超上限'})
    body = done.get_json()
    assert done.status_code == 200, body
    assert body['data']['status'] == 'rejected'
    assert body['data']['disposition'] == 'rework'
    assert body['data']['case_id'], '拒收应自动建质量议题'

    from meta.tests.shared.quality_fixtures import batch_quality_status, e2e_connection

    conn = e2e_connection(db_path)
    try:
        assert batch_quality_status(conn, BATCH_ID) == 'blocked'
        row = conn.execute(
            "SELECT id FROM cases WHERE source_object_type='inspection' "
            "AND source_object_id=?", (str(inspection_id),)).fetchone()
        assert row is not None
    finally:
        conn.close()


def test_service_item_rejected(client, seeded):
    """负例：服务物料不建立检验单。"""
    response = _create_manual(client, seeded, item_id=SERVICE_ITEM)
    body = response.get_json()
    assert response.status_code == 400, body
    assert body['code'] == 'QUALITY_SERVICE_ITEM'


def test_pass_requires_accept_disposition(client, seeded):
    """负例：合格结果只能选择接收，不能返工。"""
    created = _create_manual(client, seeded)
    inspection_id = created.get_json()['data']['inspection_id']

    detail = client.get('{0}/{1}'.format(BASE, inspection_id)).get_json()['data']
    line_id = detail['lines'][0]['id']

    client.post('{0}/{1}/start'.format(BASE, inspection_id))
    client.post('{0}/{1}/results'.format(BASE, inspection_id),
                json={'lines': [{'id': line_id, 'result_value': '5'}]})

    done = client.post('{0}/{1}/complete'.format(BASE, inspection_id),
                       json={'disposition': 'rework'})
    body = done.get_json()
    assert done.status_code == 400, body
    assert body['code'] == 'QUALITY_DISPOSITION_INVALID'
