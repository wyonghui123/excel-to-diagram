# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 临时库补主数据表（parties）与断言导入结果；不触碰生产库。
"""供应商寻源受限 Excel 导入（spec §16.2 / §19.3，I1-I6）"""

import io

import pytest
from flask import Flask
from openpyxl import Workbook

import meta.api.decorators as api_decorators
import meta.services.auth_middleware as auth_mw
from meta.api.supplier_sourcing_api import (
    init_supplier_sourcing_services,
    supplier_sourcing_bp,
)
from meta.services.supplier_negotiation_service import (
    SupplierSourcingError,
    publish,
)
from meta.services.supplier_sourcing_import_service import (
    LINE_OBJECT,
    SUPPLIER_OBJECT,
    import_children,
)
from meta.tests.inventory_test_doubles import MemDS
from meta.tests.service.test_supplier_sourcing import (
    DUE_FUTURE,
    SUPPLIER_A,
    build_db,
    create_negotiation,
)

pytestmark = [pytest.mark.integration, pytest.mark.api]

AUTH_HEADERS = {'Authorization': 'Bearer supplier-import-test'}


class _DS(MemDS):
    """MemDS + insert/update/find_by_id（导入内核经 ActionExecutor 写库）。"""

    def insert(self, table, data):
        cols = list(data)
        cur = self.conn.execute(
            'INSERT INTO %s (%s) VALUES (%s)'
            % (table, ', '.join(cols), ', '.join('?' * len(cols))),
            [data[c] for c in cols])
        return cur.lastrowid

    def update(self, table, record_id, data):
        cols = list(data)
        self.conn.execute(
            'UPDATE %s SET %s WHERE id = ?'
            % (table, ', '.join('{0} = ?'.format(c) for c in cols)),
            [data[c] for c in cols] + [record_id])
        self.conn.commit()
        return True

    def find_by_id(self, table, record_id):
        rows = self.query(
            'SELECT * FROM {0} WHERE id = ?'.format(table), [record_id])
        return rows[0] if rows else None


class _StubTokenService:
    @staticmethod
    def verify_token(token):
        return {'user_id': 1, 'username': 'tester', 'token_version': 0}


class _StubBlacklist:
    @staticmethod
    def is_blacklisted(token):
        return False


@pytest.fixture(autouse=True)
def _platform_is_app(monkeypatch):
    from meta.core import datasource
    monkeypatch.setattr(datasource, 'get_platform_data_source', lambda: None)
    from meta.core.models import registry
    if not registry._initialized:
        from meta.core.yaml_loader import (
            get_yaml_schema_dir, register_from_directory,
        )
        schema_dir = get_yaml_schema_dir()
        if schema_dir:
            register_from_directory(schema_dir)
    yield


def _ds_for(tmp_path, name):
    conn, _base = build_db(tmp_path, name)
    return conn, _DS(conn)


def _write_xlsx(tmp_path, name, headers, rows):
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(headers)
    for row in rows:
        sheet.append(row)
    path = tmp_path / name
    workbook.save(str(path))
    return str(path)


def _draft_negotiation(ds):
    negotiation_id, line_ids = create_negotiation(
        ds, line_qtys=(10,), supplier_ids=(SUPPLIER_A,), due_at=DUE_FUTURE)
    return negotiation_id, line_ids


# ---------------------------------------------------------------------------
# I1 draft 导入 2 行 + upsert
# ---------------------------------------------------------------------------
def test_import_lines_into_draft_and_upsert(tmp_path):
    conn, ds = _ds_for(tmp_path, 'import_lines.db')
    negotiation_id, line_ids = _draft_negotiation(ds)
    path = _write_xlsx(
        tmp_path, 'lines.xlsx',
        ['行号', '描述', '数量', '单位', '备注'],
        [[30, '新增行 A', 5, 3, '首轮'], [40, '新增行 B', 6, 3, '首轮']])

    result = import_children(ds, negotiation_id, LINE_OBJECT, path,
                             mode='execute', user_id=1)
    assert result['success'] == 2
    assert result['failed'] == 0
    assert result['created'] == 2
    assert result['rolled_back'] is False
    assert ds.query(
        'SELECT COUNT(*) AS n FROM supplier_negotiation_lines '
        'WHERE negotiation_id = ?', [negotiation_id])[0]['n'] == 3

    # 重复导入 → upsert 更新，不新增
    again = import_children(ds, negotiation_id, LINE_OBJECT, path,
                            mode='execute', user_id=1)
    assert again['success'] == 2
    assert again['created'] == 0
    assert again['updated'] == 2
    assert ds.query(
        'SELECT COUNT(*) AS n FROM supplier_negotiation_lines '
        'WHERE negotiation_id = ?', [negotiation_id])[0]['n'] == 3
    conn.close()


# ---------------------------------------------------------------------------
# I2 published 谈判拒绝
# ---------------------------------------------------------------------------
def test_import_rejected_when_not_draft(tmp_path):
    conn, ds = _ds_for(tmp_path, 'import_published.db')
    negotiation_id, _ = _draft_negotiation(ds)
    publish(ds, negotiation_id, user_id=1)
    path = _write_xlsx(
        tmp_path, 'published.xlsx', ['行号', '描述', '数量', '单位'],
        [[50, '不应写入', 1, 3]])

    with pytest.raises(SupplierSourcingError) as exc:
        import_children(ds, negotiation_id, LINE_OBJECT, path,
                        mode='execute', user_id=1)
    assert exc.value.code == 'NEGOTIATION_NOT_DRAFT'
    assert exc.value.status_code == 409
    assert ds.query(
        "SELECT COUNT(*) AS n FROM supplier_negotiation_lines "
        "WHERE negotiation_id = ? AND line_no = '50'",
        [negotiation_id])[0]['n'] == 0
    conn.close()


# ---------------------------------------------------------------------------
# I3 物料编码不存在 → 行级 CODE_NOT_FOUND，整批不写
# ---------------------------------------------------------------------------
def test_import_unknown_item_code_rolls_back(tmp_path):
    conn, ds = _ds_for(tmp_path, 'import_code.db')
    negotiation_id, _ = _draft_negotiation(ds)
    path = _write_xlsx(
        tmp_path, 'code.xlsx',
        ['行号', '物料编码', '描述', '数量', '单位'],
        [[60, 'NOPE-001', '不存在物料', 1, 3]])

    with pytest.raises(SupplierSourcingError) as exc:
        import_children(ds, negotiation_id, LINE_OBJECT, path,
                        mode='execute', user_id=1)
    assert exc.value.code == 'IMPORT_VALIDATION_FAILED'
    assert exc.value.status_code == 422
    errors = (exc.value.extra or {}).get('errors') or []
    assert errors and errors[0]['code'] == 'CODE_NOT_FOUND'
    assert ds.query(
        "SELECT COUNT(*) AS n FROM supplier_negotiation_lines "
        "WHERE negotiation_id = ? AND line_no = '60'",
        [negotiation_id])[0]['n'] == 0
    conn.close()


# ---------------------------------------------------------------------------
# I4 不支持的对象
# ---------------------------------------------------------------------------
def test_import_disabled_for_response_line(tmp_path):
    conn, ds = _ds_for(tmp_path, 'import_disabled.db')
    negotiation_id, _ = _draft_negotiation(ds)
    path = _write_xlsx(
        tmp_path, 'resp.xlsx', ['行号', '描述', '数量', '单位'],
        [[70, 'x', 1, 3]])

    with pytest.raises(SupplierSourcingError) as exc:
        import_children(ds, negotiation_id, 'supplier_response_line', path,
                        mode='execute', user_id=1)
    assert exc.value.code == 'IMPORT_DISABLED'
    assert exc.value.status_code == 400
    conn.close()


# ---------------------------------------------------------------------------
# I5 授标列被丢弃
# ---------------------------------------------------------------------------
def test_award_columns_are_dropped(tmp_path):
    conn, ds = _ds_for(tmp_path, 'import_award_cols.db')
    negotiation_id, _ = _draft_negotiation(ds)
    path = _write_xlsx(
        tmp_path, 'award.xlsx',
        ['行号', '描述', '数量', '单位', '授标状态', '授标数量'],
        [[80, '带授标列', 2, 3, 'awarded', 99]])

    result = import_children(ds, negotiation_id, LINE_OBJECT, path,
                             mode='execute', user_id=1)
    assert result['success'] == 1
    assert result['failed'] == 0
    columns = {row['name'] for row in ds.query(
        'PRAGMA table_info(supplier_negotiation_lines)')}
    assert 'award_status' not in columns
    assert 'awarded_qty' not in columns
    conn.close()


# ---------------------------------------------------------------------------
# I6 供应商导入 + upsert
# ---------------------------------------------------------------------------
def test_import_suppliers_by_code(tmp_path):
    conn, ds = _ds_for(tmp_path, 'import_supplier.db')
    negotiation_id, _ = _draft_negotiation(ds)
    ds.execute('CREATE TABLE IF NOT EXISTS parties '
               '(id INTEGER PRIMARY KEY, code TEXT, name TEXT)')
    ds.execute("INSERT INTO parties (id, code, name) VALUES (9, 'SUP-9', '测试供应商')")
    ds.commit()

    path = _write_xlsx(
        tmp_path, 'suppliers.xlsx', ['供应商编码', '备注'],
        [['SUP-9', '首轮邀请']])

    result = import_children(ds, negotiation_id, SUPPLIER_OBJECT, path,
                             mode='execute', user_id=1)
    assert result['success'] == 1
    assert ds.query(
        'SELECT COUNT(*) AS n FROM supplier_negotiation_suppliers '
        'WHERE negotiation_id = ? AND supplier_party_id = 9',
        [negotiation_id])[0]['n'] == 1

    again = import_children(ds, negotiation_id, SUPPLIER_OBJECT, path,
                            mode='execute', user_id=1)
    assert again['success'] == 1
    assert again['created'] == 0
    assert again['updated'] == 1
    conn.close()


# ---------------------------------------------------------------------------
# 端点：multipart 上传
# ---------------------------------------------------------------------------
def test_import_endpoint_accepts_upload(tmp_path, monkeypatch):
    conn, ds = _ds_for(tmp_path, 'import_api.db')
    negotiation_id, _ = _draft_negotiation(ds)
    path = _write_xlsx(
        tmp_path, 'api.xlsx', ['行号', '描述', '数量', '单位'],
        [[90, '端点导入', 3, 3]])

    monkeypatch.setattr(auth_mw, 'TokenService', _StubTokenService)
    monkeypatch.setattr(auth_mw, 'token_blacklist_service', _StubBlacklist)
    monkeypatch.setattr(api_decorators, 'evaluate_code',
                        lambda user_info, permission_code: True)

    app = Flask(__name__)
    app.config.update(TESTING=True)
    app.register_blueprint(supplier_sourcing_bp)
    init_supplier_sourcing_services(ds)

    with open(path, 'rb') as handle:
        payload = io.BytesIO(handle.read())
    with app.test_client() as client:
        response = client.post(
            '/api/v2/supplier-sourcing/negotiations/{0}/lines/import'.format(
                negotiation_id),
            headers=AUTH_HEADERS,
            data={'file': (payload, 'api.xlsx'), 'mode': 'execute'},
            content_type='multipart/form-data')
    assert response.status_code == 200
    body = response.get_json()['data']
    assert body['success'] == 1
    conn.close()
