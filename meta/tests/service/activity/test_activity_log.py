# -*- coding: utf-8 -*-
"""CAP-27 单据留言与活动：核心校验 / 分页 / 软删 / 租户 + API 契约测试。

测试入口（唯一）::

    python d:\\filework\\test.py --file "meta/tests/service/test_activity_log.py"
"""
from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
from flask import Flask, g

from meta.api import bo_api
from meta.api.bo import activity as bo_activity
from meta.core import activity_log as core
from meta.core.tenant_context import tenant_scope
from meta.migrations.v410__activity_log import ACTIVITY_LOG_DDL

pytestmark = pytest.mark.unit


def _create_activity_log(ds):
    for statement in ACTIVITY_LOG_DDL:
        ds.execute(statement)
    ds.commit()


@pytest.fixture()
def ds(tmp_path):
    from meta.tests import test_db_support as _tds
    data_source = _tds.new_compat_conn()
    _create_activity_log(data_source)
    yield data_source
    data_source.disconnect()


def _add_note(ds, body='需要复核', author='u1', object_type='sales_order',
              object_id=9):
    return core.add_note(
        ds, object_type=object_type, object_id=object_id,
        body=body, author_id=author)


# ── 必填矩阵 ────────────────────────────────────────────────────────

@pytest.mark.parametrize('body', [None, '', '   '])
def test_note_body_required(ds, body):
    with pytest.raises(core.ActivityError):
        _add_note(ds, body=body)


def test_note_body_length_limit(ds):
    entry = _add_note(ds, body='字' * 10000)
    assert len(entry['body']) == 10000
    with pytest.raises(core.ActivityError):
        _add_note(ds, body='字' * 10001)


def test_note_cannot_carry_activity_fields(ds):
    entry = _add_note(ds)
    assert entry['kind'] == 'note'
    assert entry['assignee_id'] is None
    assert entry['due_at'] is None
    assert entry['done_at'] is None
    assert entry['status'] == 'open'


def test_visibility_customer_allowed_in_core(ds):
    """core 保留 customer 校验与列；首期由 API 层返回 400（见下方 API 契约）。"""
    entry = core.add_note(
        ds, object_type='sales_order', object_id=9, body='对外说明',
        author_id='u1', visibility='customer')
    assert entry['visibility'] == 'customer'
    assert [item['id'] for item in core.list_by_object(
        ds, object_type='sales_order', object_id=9,
        visibility='customer')['items']] == [entry['id']]


def test_visibility_invalid_rejected(ds):
    with pytest.raises(core.ActivityError):
        core.add_note(ds, object_type='sales_order', object_id=9,
                      body='x', author_id='u1', visibility='public')


def test_activity_subject_and_assignee_required(ds):
    with pytest.raises(core.ActivityError):
        core.add_activity(ds, object_type='sales_order', object_id=9,
                          subject='', assignee_id='u2', author_id='u1')
    with pytest.raises(core.ActivityError):
        core.add_activity(ds, object_type='sales_order', object_id=9,
                          subject='补发票', assignee_id='', author_id='u1')


def test_activity_defaults_open_and_fields(ds):
    entry = core.add_activity(
        ds, object_type='sales_order', object_id=9, subject='补发票',
        assignee_id='u2', author_id='u1', due_at='2026-12-01 09:00:00',
        body='请补充')
    assert entry['kind'] == 'activity'
    assert entry['status'] == 'open'
    assert entry['assignee_id'] == 'u2'
    assert entry['due_at'] == '2026-12-01 09:00:00'
    assert entry['done_at'] is None


# ── 完成幂等 ────────────────────────────────────────────────────────

def test_complete_activity_idempotent(ds):
    entry = core.add_activity(
        ds, object_type='sales_order', object_id=9, subject='补发票',
        assignee_id='u2', author_id='u1')
    first = core.complete_activity(ds, entry['id'], actor='u2')
    assert first['status'] == 'done'
    assert first['done_at']
    second = core.complete_activity(ds, entry['id'], actor='u9')
    assert second['done_at'] == first['done_at']


def test_complete_note_rejected(ds):
    entry = _add_note(ds)
    with pytest.raises(core.ActivityError):
        core.complete_activity(ds, entry['id'], actor='u1')


# ── 软删 ────────────────────────────────────────────────────────────

def test_soft_delete_hides_from_list_but_keeps_row(ds):
    entry = _add_note(ds)
    deleted = core.delete_entry(ds, entry['id'], actor='u1')
    assert deleted['deleted_at']
    assert deleted['deleted_by'] == 'u1'
    assert core.list_by_object(
        ds, object_type='sales_order', object_id=9)['items'] == []
    rows = ds.query(
        'SELECT id, deleted_at FROM activity_log WHERE id = ?', (entry['id'],))
    assert rows and rows[0]['deleted_at']
    with pytest.raises(core.ActivityError):
        core.get_entry(ds, entry['id'])


# ── 游标分页 / kinds 过滤 ───────────────────────────────────────────

def test_cursor_pagination_desc(ds):
    ids = [_add_note(ds, body='n%d' % i)['id'] for i in range(5)]
    page1 = core.list_by_object(
        ds, object_type='sales_order', object_id=9, limit=2)
    assert [item['id'] for item in page1['items']] == [ids[-1], ids[-2]]
    assert page1['next_before_id'] == ids[-2]
    page2 = core.list_by_object(
        ds, object_type='sales_order', object_id=9, limit=2,
        before_id=page1['next_before_id'])
    assert [item['id'] for item in page2['items']] == [ids[-3], ids[-4]]
    page3 = core.list_by_object(
        ds, object_type='sales_order', object_id=9, limit=2,
        before_id=page2['next_before_id'])
    assert [item['id'] for item in page3['items']] == [ids[0]]
    assert page3['next_before_id'] is None


def test_kinds_filter(ds):
    _add_note(ds)
    core.add_activity(ds, object_type='sales_order', object_id=9,
                      subject='补发票', assignee_id='u2', author_id='u1')
    result = core.list_by_object(
        ds, object_type='sales_order', object_id=9, kinds=['activity'])
    assert len(result['items']) == 1
    assert result['items'][0]['kind'] == 'activity'
    all_items = core.list_by_object(
        ds, object_type='sales_order', object_id=9, kinds='note,activity')
    assert len(all_items['items']) == 2


# ── 租户隔离 ────────────────────────────────────────────────────────

def test_tenant_isolation(ds):
    with tenant_scope(2):
        tenant2 = _add_note(ds, body='租户2')
    assert tenant2['tenant_id'] == 2
    with tenant_scope(1):
        assert core.list_by_object(
            ds, object_type='sales_order', object_id=9)['items'] == []
    with tenant_scope(2):
        items = core.list_by_object(
            ds, object_type='sales_order', object_id=9)['items']
        assert [item['id'] for item in items] == [tenant2['id']]


# ── API 契约：customer 400 / 作者删除权限 ───────────────────────────

@pytest.fixture()
def api_app(monkeypatch, ds):
    app = Flask(__name__)
    app.config['TESTING'] = True
    app.register_blueprint(bo_api.bo_bp)
    # T13 拆分后留言 / 删除视图落在 meta/api/bo/activity.py，patch 实际执行模块
    monkeypatch.setattr(bo_activity, '_get_data_source', lambda: ds)
    monkeypatch.setattr(bo_activity, '_activity_object_denied', lambda *args: False)
    return app


def _invoke(app, view, args, path, method='GET', json=None, user=None):
    with app.test_request_context(path, method=method, json=json):
        g.current_user = user or {'user_id': 'u1', 'permissions': []}
        result = view.__wrapped__(*args)
    if isinstance(result, tuple):
        return result[0].get_json(), result[1]
    return result.get_json(), 200


def test_api_note_customer_visibility_400(api_app):
    body, status = _invoke(
        api_app, bo_activity.create_object_note, ('sales_order', 9),
        '/api/v2/bo/sales_order/9/notes', method='POST',
        json={'body': 'x', 'visibility': 'customer'})
    assert status == 400
    assert body['success'] is False


def test_api_note_author_from_login(api_app):
    body, status = _invoke(
        api_app, bo_activity.create_object_note, ('sales_order', 9),
        '/api/v2/bo/sales_order/9/notes', method='POST',
        json={'body': '登录用户留言'}, user={'user_id': 'u7'})
    assert status == 200
    assert body['data']['author_id'] == 'u7'
    assert body['data']['kind'] == 'note'


def test_api_delete_only_author_or_admin(api_app, ds):
    entry = _add_note(ds, author='u1')

    body, status = _invoke(
        api_app, bo_activity.delete_activity_log_entry, (entry['id'],),
        '/api/v2/bo/activity-log/%d' % entry['id'], method='DELETE',
        user={'user_id': 'u2', 'permissions': []})
    assert status == 403
    assert body['success'] is False

    body, status = _invoke(
        api_app, bo_activity.delete_activity_log_entry, (entry['id'],),
        '/api/v2/bo/activity-log/%d' % entry['id'], method='DELETE',
        user={'user_id': 'admin', 'permissions': ['*']})
    assert status == 200
    assert body['data']['deleted_by'] == 'admin'