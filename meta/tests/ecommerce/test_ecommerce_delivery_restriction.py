# ALLOW_RAW_SQL: 停发配置测试直建内存库并直查审计/任务副作用
# -*- coding: utf-8 -*-
"""B2C 电商 P1 · 停发区域/承运商不可用配置测试（P1-T3）。"""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from flask import Flask

from meta.api.ecommerce_api import ecommerce_bp, init_services
from meta.core.guard_registry import GUARDS
from meta.core.omni_rules_dsl import evaluate_condition, validate_condition
from meta.core.schema_generator import SchemaGenerator
from meta.core.yaml_loader import get_yaml_schema_dir, register_from_directory
from meta.migrations import v589__ecommerce_delivery_restriction as v589
from meta.services.auth_middleware import token_blacklist_service
from meta.services.channel_common import OmniError
from meta.services.delivery_restriction_service import (
    DeliveryRestrictionService,
)
from meta.services.token_service import TokenService
from meta.tests.ecommerce.ecommerce_fixtures import build_ecom_ds

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[3]
SCHEMA_DIR = REPO_ROOT / 'meta' / 'schemas'
MOMENT = '2026-12-15 10:00:00'


def _norm(text: str) -> str:
    return ' '.join(str(text or '').split())


def _yaml() -> dict:
    return yaml.safe_load(
        (SCHEMA_DIR / 'delivery_restriction.yaml').read_text(encoding='utf-8'))


def test_delivery_restriction_metadata_contract():
    data = _yaml()
    assert data['id'] == 'delivery_restriction'
    assert data['table_name'] == 'delivery_restrictions'
    assert data['tenancy'] == 'tenant'
    assert data['org_scope']['mode'] == 'global'
    assert data['ui_view_config']['skip_auto_menu'] is True
    assert data['document']['state_field'] == 'status'
    assert {item['action'] for item in data['transitions']} == {'cancel'}
    for guard in data.get('guards', []):
        assert guard['name'] in GUARDS, guard['name']

    register_from_directory(get_yaml_schema_dir())
    from meta import get_meta_object
    generator = SchemaGenerator('sqlite')
    snapshot = _norm((SCHEMA_DIR / 'generated_schema.sql').read_text(
        encoding='utf-8'))
    meta_object = get_meta_object('delivery_restriction')
    assert meta_object is not None
    ddl = generator.generate_create_table(meta_object)
    assert any(_norm(sql) == _norm(ddl) for sql in v589.TABLE_SQLS)
    assert _norm(ddl) in snapshot
    for index_sql in generator.generate_create_index(meta_object):
        assert any(_norm(sql) == _norm(index_sql)
                   for sql in v589.INDEX_SQLS), index_sql
        assert _norm(index_sql) in snapshot, index_sql

    assert len(v589.NEW_ENUMS) == 3
    seed = {item[0]: {value[0] for value in item[3]}
            for item in v589.NEW_ENUMS}
    declared = {}
    for field in data['fields']:
        values = field.get('enum_values')
        if not values:
            continue
        enum_id = ((field.get('value_help') or {}).get('source') or {}
                   ).get('enum_type_id')
        assert enum_id, field['id']
        declared[enum_id] = set(values)
        expected = '%s IN (%s)' % (
            field['db_column'], ', '.join("'%s'" % v for v in values))
        assert expected in _norm(v589.TABLE_SQLS[0]), expected
    assert declared == seed
    assert {code for code, _, _ in v589.PERMISSION_SEED} == \
        set(data['seeds']['permissions'])
    assert len(v589.PERMISSION_SEED) == 4


def test_create_validation_cancel_audit_and_recalc_task():
    conn, ds, _shop = build_ecom_ds(shop_active=False)
    conn.execute("INSERT INTO carriers (id, name) VALUES (11, '顺丰')")
    conn.commit()
    service = DeliveryRestrictionService(ds)
    with pytest.raises(OmniError) as exc:
        service.create_restriction({'name': '无范围', 'reason': '测试'})
    assert exc.value.code == 'DELIVERY_RESTRICTION_SCOPE_REQUIRED'
    with pytest.raises(OmniError) as exc:
        service.create_restriction({
            'name': '缺承运商', 'reason': '测试',
            'restriction_type': 'carrier_unavailable',
            'region_code': '650000'})
    assert exc.value.code == 'DELIVERY_RESTRICTION_CARRIER_REQUIRED'
    with pytest.raises(OmniError) as exc:
        service.create_restriction({
            'name': '有效期反了', 'reason': '测试', 'region_code': '650000',
            'valid_from': '2026-12-15 10:00:00',
            'valid_to': '2026-12-14 10:00:00'})
    assert exc.value.code == 'DELIVERY_RESTRICTION_VALIDITY_INVALID'

    created = service.create_restriction({
        'name': '新疆停发', 'restriction_type': 'stop_ship',
        'region_code': '650000', 'region_level': 'province',
        'reason': '天气', 'valid_from': '2026-12-01 00:00:00',
        'valid_to': '2026-12-31 23:59:59'}, actor='tester')
    assert created['status'] == 'active'
    assert created['region_level'] == 'province'
    updated = service.update_restriction(
        created['id'], {'region_code': '650100', 'region_name': '乌鲁木齐'},
        actor='tester')
    assert updated['region_code'] == '650100'
    cancelled = service.cancel_restriction(created['id'], actor='tester')
    assert cancelled['status'] == 'cancelled'
    with pytest.raises(OmniError) as exc:
        service.cancel_restriction(created['id'], actor='tester')
    assert exc.value.code == 'DELIVERY_RESTRICTION_TRANSITION_INVALID'
    with pytest.raises(OmniError) as exc:
        service.update_restriction(created['id'], {'reason': '改'})
    assert exc.value.code == 'DELIVERY_RESTRICTION_CANCELLED'

    audits = ds.query(
        "SELECT action FROM audit_logs WHERE object_type = "
        "'delivery_restriction' ORDER BY id")
    actions = [row['action'] for row in audits]
    assert 'create' in actions and 'update' in actions
    assert 'region_code_change' in actions and 'cancel' in actions
    tasks = ds.query(
        "SELECT * FROM tasks WHERE title LIKE '%停发配置变更触发在途重算%'")
    assert len(tasks) == 3


def test_match_filter_and_rule_condition_fields():
    conn, ds, _shop = build_ecom_ds(shop_active=False)
    conn.execute("INSERT INTO carriers (id, name) VALUES (11, '顺丰'), "
                 "(12, '中通')")
    conn.commit()
    service = DeliveryRestrictionService(ds)
    base = {'reason': '测试', 'valid_from': '2026-12-01 00:00:00',
            'valid_to': '2026-12-31 23:59:59'}
    service.create_restriction(dict(
        base, name='新疆停发', restriction_type='stop_ship',
        region_code='650000', region_level='province'))
    service.create_restriction(dict(
        base, name='杭州延迟', restriction_type='delay_ship',
        region_code='650000', region_level='province'))
    service.create_restriction(dict(
        base, name='杭州顺丰不可用', restriction_type='carrier_unavailable',
        region_code='330100', region_level='city', carrier_id=11))
    service.create_restriction(dict(
        base, name='已过期', restriction_type='stop_ship',
        region_code='110000', region_level='province',
        valid_from='2026-01-01 00:00:00',
        valid_to='2026-11-30 23:59:59'))
    service.create_restriction(dict(
        base, name='未生效', restriction_type='stop_ship',
        region_code='310000', region_level='province',
        valid_from='2026-12-20 00:00:00', valid_to=None))
    summary = service.match('650100', carrier_id=11, moment=MOMENT)
    assert summary['is_stop_ship_region'] is True
    assert summary['delay_ship'] is True
    assert summary['is_blocked'] is True
    assert summary['blocked_carrier_ids'] == []
    assert service.is_stop_ship_region('110000', moment=MOMENT) is False
    assert service.is_stop_ship_region('310000', moment=MOMENT) is False

    carrier_summary = service.match('330100', moment=MOMENT)
    assert carrier_summary['is_stop_ship_region'] is False
    assert carrier_summary['blocked_carrier_ids'] == [11]
    filtered = service.filter_carriers([11, 12], '330100', moment=MOMENT)
    assert filtered['allowed'] == [12]
    assert filtered['blocked'] == [11]
    empty = service.filter_carriers(
        [11], '330100', moment=MOMENT, create_task_on_empty=True,
        biz_id=99)
    assert empty['allowed'] == []
    assert empty['reason'] == 'NO_AVAILABLE_CARRIER'
    assert empty['fallback_task_id']
    stop_plan = service.filter_carriers(
        [11, 12], '650100', moment=MOMENT, create_task_on_empty=True)
    assert stop_plan['allowed'] == []
    assert stop_plan['reason'] == 'STOP_SHIP_REGION'
    assert stop_plan['fallback_task_id']
    tasks = ds.query(
        "SELECT * FROM tasks WHERE title LIKE '%停发/无可用承运商兜底%'")
    assert len(tasks) == 2

    stop_condition = {'all': [{'field': 'is_stop_ship_region', 'op': 'eq',
                               'value': True}]}
    assert validate_condition('route', stop_condition) == []
    assert evaluate_condition(
        stop_condition, service.rule_context('650100', moment=MOMENT)) is True
    assert evaluate_condition(
        stop_condition, service.rule_context('110000', moment=MOMENT)) is False
    blocked_condition = {'all': [{'field': 'blocked_carrier_ids',
                                  'op': 'contains', 'value': 11}]}
    assert validate_condition('route', blocked_condition) == []
    assert evaluate_condition(
        blocked_condition,
        service.rule_context('330100', moment=MOMENT)) is True


def test_delivery_restriction_api(monkeypatch):
    conn, ds, _shop = build_ecom_ds(shop_active=False)
    conn.execute("INSERT INTO carriers (id, name) VALUES (11, '顺丰')")
    conn.commit()
    state = {'user': {'user_id': 1, 'username': 'ecom_admin',
                      'permissions': ['*'], 'token_version': 0}}
    monkeypatch.setattr(
        TokenService, 'verify_token',
        staticmethod(lambda token: dict(state['user'])))
    monkeypatch.setattr(
        token_blacklist_service, 'is_blacklisted', lambda token: False)
    app = Flask(__name__)
    app.config.update(TESTING=True)
    init_services(ds)
    app.register_blueprint(ecommerce_bp)
    client = app.test_client()
    client.environ_base.update(
        {'HTTP_AUTHORIZATION': 'Bearer ecom-test-token'})
    created = client.post('/api/ecommerce/delivery-restrictions', json={
        'name': '新疆停发', 'restriction_type': 'stop_ship',
        'region_code': '650000', 'region_level': 'province',
        'reason': '天气', 'valid_from': '2026-12-01 00:00:00'})
    assert created.status_code == 201
    restriction_id = created.get_json()['data']['id']
    listed = client.get('/api/ecommerce/delivery-restrictions')
    assert listed.status_code == 200
    assert listed.get_json()['data']['total'] == 1
    updated = client.put(
        '/api/ecommerce/delivery-restrictions/%s' % restriction_id,
        json={'region_name': '新疆'})
    assert updated.status_code == 200
    assert updated.get_json()['data']['region_name'] == '新疆'
    cancelled = client.post(
        '/api/ecommerce/delivery-restrictions/%s/cancel' % restriction_id,
        json={})
    assert cancelled.status_code == 200
    assert cancelled.get_json()['data']['status'] == 'cancelled'
    state['user'] = {'user_id': 2, 'username': 'viewer',
                     'permissions': ['delivery_restriction:read']}
    denied = client.post('/api/ecommerce/delivery-restrictions', json={
        'name': 'x', 'region_code': '650000', 'reason': 'x'})
    assert denied.status_code == 403


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
