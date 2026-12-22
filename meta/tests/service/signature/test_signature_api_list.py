# -*- coding: utf-8 -*-
"""电子签署 S1：请求列表过滤 / 分页 / 关键字（服务层契约）。

对应 plan-signature-ui-impl §2.1：
  - 多选 status（status__in）
  - scene / origin / business_object_type 精确过滤
  - q 在 request_no / subject 上做跨列 OR 包含匹配
  - 返回 (rows, total)，按 id DESC 稳定排序
"""

import sqlite3

import pytest

from meta.core.datasource import get_data_source
from meta.migrations import v437__e_signature as v437
from meta.services.signature import service


@pytest.fixture
def ds(tmp_path):
    path = tmp_path / 'signature.db'
    sqlite3.connect(str(path)).close()
    assert v437.migrate(path) is True
    return get_data_source('sqlite', database=str(path))


def _insert(ds, *, request_no, subject, status='draft', origin='platform',
            scene='purchase_contract', tenant_id=1,
            business_object_type='purchase_contract'):
    return ds.insert(service.TABLE_REQUEST, {
        'created_at': '2026-12-03 00:00:00',
        'request_no': request_no,
        'scene': scene,
        'origin': origin,
        'business_object_type': business_object_type,
        'business_object_id': 1001,
        'subject': subject,
        'status': status,
        'auth_level_required': 'face',
        'tenant_id': tenant_id,
    })


@pytest.fixture
def seeded(ds):
    _insert(ds, request_no='ES-001', subject='采购合同 A', status='draft')
    _insert(ds, request_no='ES-002', subject='采购合同 B', status='pending')
    _insert(ds, request_no='ES-003', subject='销售合同 C', status='in_progress',
            scene='sales_contract', origin='external')
    _insert(ds, request_no='ES-004', subject='框架协议 D', status='completed')
    _insert(ds, request_no='ES-005', subject='采购合同 E', status='cancelled')
    _insert(ds, request_no='OTHER-1', subject='其他租户', tenant_id=2)
    return ds


def test_pagination_and_total(seeded):
    rows, total = service.list_requests(seeded, tenant_id=1, limit=2, offset=0)
    assert total == 5
    assert [row['request_no'] for row in rows] == ['ES-005', 'ES-004']

    rows, total = service.list_requests(seeded, tenant_id=1, limit=2, offset=4)
    assert total == 5
    assert [row['request_no'] for row in rows] == ['ES-001']


def test_tenant_isolation(seeded):
    rows, total = service.list_requests(seeded, tenant_id=2)
    assert total == 1
    assert rows[0]['request_no'] == 'OTHER-1'


def test_single_status(seeded):
    rows, total = service.list_requests(seeded, tenant_id=1, status='draft')
    assert total == 1
    assert rows[0]['request_no'] == 'ES-001'


def test_multi_status(seeded):
    rows, total = service.list_requests(
        seeded, tenant_id=1, statuses=['draft', 'pending'])
    assert total == 2
    assert {row['request_no'] for row in rows} == {'ES-001', 'ES-002'}


def test_scene_and_origin(seeded):
    rows, total = service.list_requests(
        seeded, tenant_id=1, scene='sales_contract')
    assert total == 1
    assert rows[0]['request_no'] == 'ES-003'

    rows, total = service.list_requests(
        seeded, tenant_id=1, origin='external')
    assert total == 1
    assert rows[0]['request_no'] == 'ES-003'


def test_q_matches_subject_or_request_no(seeded):
    rows, total = service.list_requests(seeded, tenant_id=1, q='采购合同')
    assert total == 3
    assert {row['request_no'] for row in rows} == {'ES-001', 'ES-002', 'ES-005'}

    rows, total = service.list_requests(seeded, tenant_id=1, q='es-003')
    assert total == 1
    assert rows[0]['request_no'] == 'ES-003'


def test_q_combined_with_status(seeded):
    rows, total = service.list_requests(
        seeded, tenant_id=1, q='采购合同', statuses=['draft', 'pending'])
    assert total == 2
    assert {row['request_no'] for row in rows} == {'ES-001', 'ES-002'}


def test_business_object_type_filter(seeded):
    _insert(seeded, request_no='ES-006', subject='采购订单 F',
            business_object_type='purchase_order')
    rows, total = service.list_requests(
        seeded, tenant_id=1, business_object_type='purchase_order')
    assert total == 1
    assert rows[0]['request_no'] == 'ES-006'


# --- P2 PG 兼容（批 65）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
