# ALLOW_RAW_SQL: 直连 staging 表核对状态 / 制造 target_record_id 漂移（守卫豁免）
# -*- coding: utf-8 -*-
"""Data 轨适配器测试（spec FR-010 / M2-03~05 / M2-10 / M2-11）。

覆盖:
  1. plan 幂等：同一文件两次 plan → plan_hash 相同、staging 行不翻倍；
  2. simulate 不写业务表、坏行 invalid、重复执行稳定；
  3. apply 四模式：create / upsert / update_only / delete（含授权）；
  4. verify 对象级计数 + target_record_id 漂移；
  5. rollback 只删本 run 新增记录，无工件 → ROLLBACK_UNAVAILABLE；
  6. ArtifactStore 路径 / 防穿越 / 30 天清理。

`domain` 对象用于服务层等价路径（不经 Flask / Android 上下文）。
"""

import os
import sys
import uuid
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from openpyxl import Workbook

PROJECT_ROOT = Path(__file__).parent.parent.parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from meta.core.datasource import get_data_source
from meta.core.migration import errors
from meta.core.migration.artifacts import ArtifactStore
from meta.core.migration.data_adapter import DataAdapter
from meta.core.migration.errors import MigrationError
from meta.core.migration.kernel import compute_plan_hash
from meta.tests.test_utils import get_test_db_path

pytestmark = pytest.mark.import_export

HEADERS = ['code', 'name', 'version_id']
STAGING_TABLE = 'import_staging_rows'


class _Ctx:
    run_id = 1
    should_cancel = False


def _ds():
    return get_data_source('sqlite', database=get_test_db_path())


def _version_id() -> int:
    row = _ds().execute(
        'SELECT id FROM versions WHERE product_id IS NOT NULL ORDER BY id LIMIT 1'
    ).fetchone()
    if not row:
        pytest.skip('测试库无可用版本数据')
    return row[0] if not isinstance(row, dict) else row['id']


def _code() -> str:
    return 'M2DATA_' + uuid.uuid4().hex[:8].upper()


def _workbook(path, rows, headers=None) -> str:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = 'domain'
    sheet.append(list(headers or HEADERS))
    for row in rows:
        sheet.append(row)
    workbook.save(str(path))
    return str(path)


def _adapter(tmp_path) -> DataAdapter:
    return DataAdapter(
        _ds(), artifact_store=ArtifactStore(str(tmp_path / 'artifacts')))


def _plan(adapter: DataAdapter, path: str, **options):
    options.setdefault('file_path', path)
    options.setdefault('object_types', ['domain'])
    plan = adapter.plan(_Ctx(), {
        'kind': 'data', 'mode': 'plan', 'target': path, 'options': options,
    })
    plan.plan_hash = compute_plan_hash(plan)
    return plan


def _create(adapter: DataAdapter, code: str, name: str, version_id: int) -> dict:
    result = adapter.import_service.import_rows(
        'domain', [{'row_no': 1, 'data': {
            'code': code, 'name': name, 'version_id': version_id}}],
        import_mode='create')
    assert result['success'] == 1, result
    return result


def _exists(code: str) -> bool:
    row = _ds().execute('SELECT COUNT(*) FROM domains WHERE code = ?',
                        (code,)).fetchone()
    return int(row[0]) > 0


def _count(code: str) -> int:
    row = _ds().execute('SELECT COUNT(*) FROM domains WHERE code = ?',
                        (code,)).fetchone()
    return int(row[0])


def _status_counts(batch_no: str) -> dict:
    cursor = _ds().execute(
        'SELECT status, COUNT(*) FROM %s WHERE batch_no = ? GROUP BY status'
        % STAGING_TABLE, (batch_no,))
    return {str(status): int(count) for status, count in cursor.fetchall()}


class TestPlan:
    def test_default_registry_includes_data_kind(self):
        from meta.core.migration.registry import build_default_registry

        kinds = build_default_registry(_ds()).kinds()
        assert 'data' in kinds and 'schema' in kinds

    def test_plan_records_unmapped_target(self, tmp_path):
        from meta.migrations.v293__migration_profiles import CREATE_TABLE
        from meta.tests import test_db_support as _tds
        from meta.core import db_backends as _db

        ds = _ds()
        ddl = CREATE_TABLE
        if _tds.current_backend() != _db.BACKEND_SQLITE:
            ddl = ddl.replace('INTEGER PRIMARY KEY AUTOINCREMENT', 'SERIAL PRIMARY KEY')
            ddl = ddl.replace('DATETIME', 'TIMESTAMP')
        ds.execute(ddl)
        profile_name = 'unmapped_%s' % uuid.uuid4().hex[:8]
        try:
            ds.execute(
                'INSERT INTO migration_profiles (object_type, profile_name, '
                'version, target_structure, bindings, created_at, tenant_id) '
                "VALUES ('domain', ?, 1, 'derived', ?, ?, 1)",
                (profile_name,
                 '[{"field": "code", "rename_from": "不存在的列"}]',
                 datetime.now().isoformat(sep=' ')))
            adapter = _adapter(tmp_path)
            path = _workbook(tmp_path / 'unmapped.xlsx',
                             [['未映射', _version_id()]],
                             headers=['name', 'version_id'])
            plan = _plan(adapter, path, profile_name=profile_name)

            assert plan.artifacts
            assert plan.artifacts[0]['code'] == errors.UNMAPPED_TARGET
            assert plan.artifacts[0]['target'] == 'code'
        finally:
            try:
                ds.execute('DELETE FROM migration_profiles WHERE object_type=? '
                           'AND profile_name=?', ('domain', profile_name))
            except Exception:  # noqa: BLE001
                pass

    def test_plan_is_idempotent(self, tmp_path):
        adapter = _adapter(tmp_path)
        version_id = _version_id()
        path = _workbook(tmp_path / 'plan.xlsx', [
            [_code(), '领域A', version_id],
            [_code(), '领域B', version_id],
        ])

        first = _plan(adapter, path)
        second = _plan(adapter, path)

        assert first.plan_hash == second.plan_hash
        assert [s.object for s in first.steps] == ['domain']
        batch_no = first.steps[0].params['batch_no']
        assert batch_no.startswith('STG-') and batch_no.endswith('-domain')
        assert adapter.staging_service.summary(batch_no)['total'] == 2
        # 再次 plan 幂等：不重复落 staging 行
        _plan(adapter, path)
        assert adapter.staging_service.summary(batch_no)['total'] == 2


class TestSimulate:
    def test_does_not_write_business_and_is_stable(self, tmp_path):
        adapter = _adapter(tmp_path)
        version_id = _version_id()
        good_a, good_b = _code(), _code()
        path = _workbook(tmp_path / 'sim.xlsx', [
            [good_a, '好行A', version_id],
            [None, '缺编码', version_id],
            [good_b, '坏类型', 'not-a-number'],
        ])
        plan = _plan(adapter, path)
        batch_no = plan.steps[0].params['batch_no']
        before = _count(good_a) + _count(good_b)

        report = adapter.simulate(_Ctx(), plan)

        assert report.ok is False
        assert report.checked == 3
        assert report.by_object[0]['failed'] == 2
        assert report.by_object[0]['ok'] == 1
        assert {item['code'] for item in report.mismatches} == {
            'REQUIRED_MISSING', 'TYPE_MISMATCH'}
        assert _count(good_a) + _count(good_b) == before

        counts = _status_counts(batch_no)
        assert counts.get('invalid') == 2 and counts.get('valid') == 1

        again = adapter.simulate(_Ctx(), plan)
        assert again.checked == 3
        assert again.by_object[0]['failed'] == 2
        assert _status_counts(batch_no) == counts


class TestApplyModes:
    def test_create_fails_on_existing(self, tmp_path):
        adapter = _adapter(tmp_path)
        version_id = _version_id()
        existing, fresh = _code(), _code()
        _create(adapter, existing, '已存在', version_id)
        path = _workbook(tmp_path / 'create.xlsx', [
            [existing, '再次创建', version_id],
            [fresh, '新记录', version_id],
        ])
        plan = _plan(adapter, path, import_mode='create')
        adapter.simulate(_Ctx(), plan)

        results = adapter.apply(_Ctx(), plan)

        assert results[0].affected == 1
        assert results[0].ok is False
        assert _count(existing) == 1
        assert _count(fresh) == 1

    def test_upsert_creates_and_updates(self, tmp_path):
        adapter = _adapter(tmp_path)
        version_id = _version_id()
        existing, fresh = _code(), _code()
        _create(adapter, existing, '旧名称', version_id)
        path = _workbook(tmp_path / 'upsert.xlsx', [
            [existing, '新名称', version_id],
            [fresh, '新增名称', version_id],
        ])
        plan = _plan(adapter, path, import_mode='upsert')
        adapter.simulate(_Ctx(), plan)

        results = adapter.apply(_Ctx(), plan)

        assert results[0].ok is True
        assert results[0].affected == 2
        assert _count(existing) == 1 and _count(fresh) == 1
        row = _ds().execute('SELECT name FROM domains WHERE code = ?',
                            (existing,)).fetchone()
        assert row[0] == '新名称'

        artifact = adapter.artifact_store.read(
            adapter._tenant(), adapter._run_key(plan), 'created_ids.json')
        assert artifact and artifact.get('domain')

    def test_update_only_fails_when_missing(self, tmp_path):
        adapter = _adapter(tmp_path)
        version_id = _version_id()
        existing, missing = _code(), _code()
        _create(adapter, existing, '旧名称', version_id)
        path = _workbook(tmp_path / 'update.xlsx', [
            [existing, '更新名称', version_id],
            [missing, '不存在', version_id],
        ])
        plan = _plan(adapter, path, import_mode='update_only')
        adapter.simulate(_Ctx(), plan)

        results = adapter.apply(_Ctx(), plan)

        assert results[0].ok is False
        assert results[0].affected == 1
        assert _exists(existing) and not _exists(missing)

    def test_delete_requires_manifest_and_permission(self, tmp_path):
        adapter = _adapter(tmp_path)
        version_id = _version_id()
        code_a, code_b = _code(), _code()
        _create(adapter, code_a, '待删A', version_id)
        _create(adapter, code_b, '待删B', version_id)
        rows = [[code_a, '待删A', version_id], [code_b, '待删B', version_id]]

        no_permission = _plan(adapter, _workbook(tmp_path / 'del1.xlsx', rows),
                              import_mode='delete')
        assert no_permission.steps[0].destructive is False
        adapter.simulate(_Ctx(), no_permission)
        with pytest.raises(MigrationError) as exc:
            adapter.apply(_Ctx(), no_permission)
        assert exc.value.code == errors.MODE_NOT_ALLOWED
        assert _exists(code_a) and _exists(code_b)

        allowed = _plan(adapter, _workbook(tmp_path / 'del2.xlsx', rows),
                        import_mode='delete', delete_manifest=['domain'],
                        allow_delete=True)
        assert allowed.steps[0].destructive is True
        adapter.simulate(_Ctx(), allowed)
        results = adapter.apply(_Ctx(), allowed)

        assert results[0].ok is True
        assert results[0].affected == 2
        assert not _exists(code_a) and not _exists(code_b)


class TestVerifyAndRollback:
    def test_verify_counts_and_target_drift(self, tmp_path):
        adapter = _adapter(tmp_path)
        version_id = _version_id()
        code = _code()
        path = _workbook(tmp_path / 'verify.xlsx', [
            [code, '对账', version_id]])
        plan = _plan(adapter, path, import_mode='upsert')
        adapter.simulate(_Ctx(), plan)
        adapter.apply(_Ctx(), plan)
        batch_no = plan.steps[0].params['batch_no']

        report = adapter.verify(_Ctx(), plan)

        assert report.ok is True
        assert report.checked == 1
        assert report.by_object[0]['ok'] == 1

        _ds().execute(
            'UPDATE %s SET target_record_id = NULL WHERE batch_no = ?'
            % STAGING_TABLE, (batch_no,))
        drifted = adapter.verify(_Ctx(), plan)
        assert drifted.ok is False
        assert drifted.mismatches[0]['code'] == errors.TARGET_DRIFT

    def test_rollback_only_this_run(self, tmp_path):
        adapter = _adapter(tmp_path)
        version_id = _version_id()
        keep, created = _code(), _code()
        _create(adapter, keep, '保留记录', version_id)
        path = _workbook(tmp_path / 'rollback.xlsx', [
            [created, '本 run 新增', version_id]])
        plan = _plan(adapter, path, import_mode='upsert')
        adapter.simulate(_Ctx(), plan)
        adapter.apply(_Ctx(), plan)
        assert _exists(created)

        results = adapter.rollback(_Ctx(), plan)

        assert results[0].affected == 1
        assert not _exists(created)
        assert _exists(keep)

    def test_rollback_without_artifact(self, tmp_path):
        adapter = _adapter(tmp_path)
        version_id = _version_id()
        path = _workbook(tmp_path / 'noartifact.xlsx', [
            [_code(), '无工件', version_id]])
        plan = _plan(adapter, path)
        with pytest.raises(MigrationError) as exc:
            adapter.rollback(_Ctx(), plan)
        assert exc.value.code == errors.ROLLBACK_UNAVAILABLE


class TestArtifactStore:
    def test_write_read_and_traversal(self, tmp_path):
        store = ArtifactStore(str(tmp_path / 'store'))
        meta = store.write('1', 'run-a', 'created_ids', {'domain': [1, 2]})

        assert meta['size'] > 0 and len(meta['sha256']) == 64
        assert store.read('1', 'run-a', 'created_ids.json') == {'domain': [1, 2]}
        assert store.read('1', 'run-a', 'missing.json') is None

        base = os.path.abspath(str(tmp_path / 'store'))
        safe = store.path_for('../evil', '..')
        assert os.path.abspath(safe).startswith(base)

    def test_cleanup_removes_old_runs(self, tmp_path):
        store = ArtifactStore(str(tmp_path / 'store'))
        store.write('1', 'old-run', 'plan.json', {'ok': True})
        store.write('1', 'fresh-run', 'plan.json', {'ok': True})

        old_dir = store.path_for('1', 'old-run')
        old_ts = (datetime.now() - timedelta(days=40)).timestamp()
        os.utime(old_dir, (old_ts, old_ts))

        removed = store.cleanup(days=30)

        assert removed == 1
        assert not os.path.isdir(old_dir)
        assert os.path.isdir(store.path_for('1', 'fresh-run'))
