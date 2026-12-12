# ALLOW_RAW_SQL: 本文件用裸 SQL 调整 staging 行 created_at 以验证 TTL 清理（守卫豁免）
# -*- coding: utf-8 -*-
"""M2-01 导入行为锁定测试（统一迁移平台）。

锁定现有导入 / 暂存行为，防止 M2 内核改造回归：
  1. `import_from_excel` 成功导入与坏行报错
  2. `import_rows` create / upsert / update_only / delete 四模式与 delete 授权
  3. `import_cascade` 多 sheet 级联导入与返回键
  4. staging 状态流转（pending → invalid → imported）
  5. `purge_expired` TTL 清理与错误批次永久保留

依据: docs/specs/spec-migration-platform-2026-11-18/（M2-01 / M2-02 / M2-06）
"""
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
from meta.tests.test_utils import get_test_db_path

pytestmark = pytest.mark.import_export

STAGING_SHEETS = [
    {'name': '领域', 'object_type': 'domain',
     'columns': ['操作模式', '编码', '名称']},
]


def _ds():
    return get_data_source('sqlite', database=get_test_db_path())


def _version_id():
    """取测试库中真实存在的版本 id。"""
    row = _ds().execute(
        'SELECT id FROM versions WHERE product_id IS NOT NULL ORDER BY id LIMIT 1'
    ).fetchone()
    if not row:
        pytest.skip('测试库无可用版本数据')
    return row[0] if not isinstance(row, dict) else row['id']


def _code() -> str:
    return 'M2LOCK_' + uuid.uuid4().hex[:8].upper()


def _write_workbook(path, sheets) -> str:
    wb = Workbook()
    wb.remove(wb.active)
    for sheet_name, rows in sheets:
        ws = wb.create_sheet(sheet_name)
        for row in rows:
            ws.append(row)
    wb.save(str(path))
    return str(path)


@pytest.fixture
def staging(tmp_path):
    from meta.services.import_staging_service import ImportStagingService
    return ImportStagingService(_ds(), export_root=str(tmp_path))


class TestImportFromExcelLegacy:
    """锁死废弃入口 `import_from_excel` 的旧语义（薄壳后仍须一致）。"""

    def test_success_imports_all_rows(self, tmp_path, ie_service):
        version_id = _version_id()
        code_a, code_b = _code(), _code()
        path = _write_workbook(tmp_path / 'ok.xlsx', [('领域', [
            ['编码', '名称', '版本'],
            [code_a, '锁定领域A', version_id],
            [code_b, '锁定领域B', version_id],
        ])])

        result = ie_service.import_from_excel('domain', path)

        assert result.success_count == 2
        assert result.failed_count == 0
        row = _ds().execute(
            'SELECT COUNT(*) FROM domains WHERE code IN (?, ?)',
            (code_a, code_b)).fetchone()
        assert int(row[0]) == 2

    def test_bad_row_reports_errors(self, tmp_path, ie_service):
        version_id = _version_id()
        path = _write_workbook(tmp_path / 'bad.xlsx', [('领域', [
            ['编码', '名称', '版本'],
            [_code(), '好行', version_id],
            [None, '缺必填编码', version_id],
        ])])

        result = ie_service.import_from_excel('domain', path)

        assert result.success_count >= 1
        assert result.failed_count >= 1
        assert result.errors
        assert all(isinstance(item, str) for item in result.errors)


class TestImportRowsModes:
    """`import_rows` 四模式分派与结果聚合契约。"""

    REQUIRED_KEYS = {
        'object_type', 'total', 'success', 'failed', 'skipped',
        'created', 'updated', 'deleted', 'rows', 'errors',
        'successes', 'skipped_items',
    }

    def test_invalid_mode_raises(self, ie_service):
        with pytest.raises(ValueError):
            ie_service.import_rows('domain', [], import_mode='replace')

    def test_delete_requires_allow_delete(self, ie_service):
        with pytest.raises(PermissionError, match='MODE_NOT_ALLOWED'):
            ie_service.import_rows(
                'domain', [{'code': _code()}], import_mode='delete')

    def test_create_mode(self, ie_service):
        version_id = _version_id()
        code = _code()
        result = ie_service.import_rows('domain', [
            {'row_no': 2, 'data': {'code': code, 'name': '内核创建', 'version_id': version_id}},
        ], import_mode='create')

        assert self.REQUIRED_KEYS <= set(result)
        assert result['total'] == 1
        assert result['success'] == 1
        assert result['created'] == 1
        assert result['rows'][0]['ok'] is True
        assert result['rows'][0]['operation'] == 'create'
        assert result['rows'][0]['record_id'] is not None

    def test_upsert_creates_then_updates(self, ie_service):
        """裸 dict 行（无 row_no）也应被接纳，row_no 取序位。"""
        version_id = _version_id()
        code = _code()

        first = ie_service.import_rows(
            'domain', [{'code': code, 'name': '首次', 'version_id': version_id}],
            import_mode='upsert')
        assert first['created'] == 1
        assert first['rows'][0]['row_no'] == 1

        second = ie_service.import_rows(
            'domain', [{'code': code, 'name': '再次', 'version_id': version_id}],
            import_mode='upsert')
        assert second['updated'] == 1
        assert second['rows'][0]['operation'] == 'update'

    def test_update_only_missing_is_failed(self, ie_service):
        result = ie_service.import_rows('domain', [
            {'code': _code(), 'name': '不存在', 'version_id': _version_id()},
        ], import_mode='update_only')

        assert result['failed'] == 1
        assert result['errors'][0]['error_code'] == 'NOT_FOUND'
        assert result['errors'][0]['message'] == '记录不存在'

    def test_delete_mode_removes_record(self, ie_service):
        version_id = _version_id()
        code = _code()
        ie_service.import_rows('domain', [
            {'code': code, 'name': '待删除', 'version_id': version_id},
        ], import_mode='create')

        result = ie_service.import_rows('domain', [
            {'code': code, 'version_id': version_id},
        ], import_mode='delete', allow_delete=True)

        assert result['deleted'] == 1
        assert result['success'] == 1
        row = _ds().execute(
            'SELECT COUNT(*) FROM domains WHERE code = ?', (code,)).fetchone()
        assert int(row[0]) == 0


class TestImportCascadeLock:
    """锁定 `import_cascade` 多 sheet 行为与返回键。"""

    SHEET_RESULT_KEYS = {
        'success', 'created', 'updated', 'failed', 'skipped', 'deleted',
        'errors', 'warnings', 'successes', 'skipped_items',
    }

    def test_two_sheet_cascade(self, tmp_path, ie_service):
        from meta.services.import_export_types import ImportResult

        version_id = _version_id()
        code = _code()
        path = _write_workbook(tmp_path / 'cascade.xlsx', [
            ('领域', [
                ['操作模式', '编码', '名称'],
                ['create - 新增', code, '级联锁定领域'],
            ]),
            ('备注信息', [
                ['操作模式', '关联对象类型', '关联对象编码', '备注分类', '备注内容'],
                ['create - 新增', 'domain', code, 'important', '级联锁定备注'],
            ]),
        ])

        result = ie_service.import_cascade(
            path, mode='execute', conflict_strategy='upsert',
            context={'version_id': version_id})

        assert isinstance(result, ImportResult)
        assert set(result.results) == {'domain', 'annotation'}
        for object_type in ('domain', 'annotation'):
            assert self.SHEET_RESULT_KEYS <= set(result.results[object_type])
        assert result.results['domain']['success'] >= 1
        # 级联顺序：父对象（领域）先于子对象（备注）
        order = list(result.results)
        assert order.index('domain') < order.index('annotation')

        row = _ds().execute(
            'SELECT COUNT(*) FROM domains WHERE code = ? AND version_id = ?',
            (code, version_id)).fetchone()
        assert int(row[0]) == 1


class TestStagingLifecycle:
    """staging 状态流转：pending → invalid / imported。"""

    def test_status_flow(self, tmp_path, staging):
        batch_no = staging.new_batch_no()
        path = _write_workbook(tmp_path / 'stage.xlsx', [('领域', [
            ['操作模式', '编码', '名称'],
            ['create - 新增', _code(), '暂存行1'],
            ['create - 新增', _code(), '暂存行2'],
        ])])

        staged = staging.stage_workbook(batch_no, path, STAGING_SHEETS)
        assert staged['staged_rows'] == 2
        assert staging.has_batch(batch_no) is True
        summary = staging.summary(batch_no)
        assert summary['total'] == 2
        assert summary['by_status']['pending'] == 2

        marked = staging.apply_preview(
            batch_no,
            {'errors': [{'sheet': '领域', 'row': 2, 'field': '编码',
                         'error': '编码不能为空'}]},
            [{'name': '领域', 'object_type': 'domain'}])
        assert marked == 1
        bad_row = staging.get_row(batch_no, 'domain', 2)
        assert bad_row['status'] == 'invalid'
        assert bad_row['error_code'] == 'REQUIRED_MISSING'

        staging.apply_result(batch_no, {
            'domain': {'failed': 0, 'errors': [], 'skipped_items': []}})
        assert staging.get_row(batch_no, 'domain', 3)['status'] == 'imported'
        assert staging.get_row(batch_no, 'domain', 2)['status'] == 'invalid'


class TestPurgeExpired:
    """`purge_expired`：普通过期批次删除，错误批次永久保留。"""

    def test_purge_expired_keeps_error_batches(self, tmp_path, staging):
        normal_batch = staging.new_batch_no()
        error_batch = staging.new_batch_no()
        path = _write_workbook(tmp_path / 'purge.xlsx', [('领域', [
            ['操作模式', '编码', '名称'],
            ['create - 新增', _code(), '清理行1'],
            ['create - 新增', _code(), '清理行2'],
        ])])
        staging.stage_workbook(normal_batch, path, STAGING_SHEETS)
        staging.stage_workbook(error_batch, path, STAGING_SHEETS)
        staging.apply_preview(
            error_batch,
            {'errors': [{'sheet': '领域', 'row': 2, 'field': '编码',
                         'error': '编码不能为空'}]},
            [{'name': '领域', 'object_type': 'domain'}])

        old_created_at = (datetime.now() - timedelta(days=30)).isoformat(
            timespec='seconds')
        staging.ds.execute(
            'UPDATE import_staging_rows SET created_at = ? WHERE batch_no IN (?, ?)',
            (old_created_at, normal_batch, error_batch))
        staging.ds.commit()

        deleted = staging.purge_expired(ttl_days=7)

        assert deleted >= 2
        assert staging.has_batch(normal_batch) is False
        assert staging.has_batch(error_batch) is True

    def test_purge_skips_fresh_batches(self, tmp_path, staging):
        batch_no = staging.new_batch_no()
        path = _write_workbook(tmp_path / 'fresh.xlsx', [('领域', [
            ['操作模式', '编码', '名称'],
            ['create - 新增', _code(), '新批次行'],
        ])])
        staging.stage_workbook(batch_no, path, STAGING_SHEETS)

        staging.purge_expired(ttl_days=7)

        assert staging.has_batch(batch_no) is True
