# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库直接建表/插数，用文件声明豁免 raw-SQL 守卫。
"""v430：平台级文档抽取（2 表 + 9 索引），与 generated_schema.sql 逐字一致。"""

import sqlite3

import pytest

from meta.migrations import v430__document_extraction as v430

EXTRACTION_COLUMNS = (
    'id', 'attachment_id', 'attachment_sha256', 'doc_type', 'engine',
    'engine_version', 'channel', 'doc_subtype', 'jurisdiction',
    'document_standard', 'invoice_identity', 'status', 'disposition',
    'disposition_reason', 'buyer_org_id', 'verify_status',
    'verify_result_json', 'verified_at', 'verify_channel', 'deduction_status',
    'used_by_type', 'used_by_id', 'page_count', 'confidence_avg',
    'warnings_json', 'raw_json', 'error_code', 'error_msg', 'attempts',
    'duration_ms', 'draft_target_type', 'draft_target_id', 'draft_created_at',
    'requested_by', 'started_at', 'finished_at', 'tenant_id',
    'created_at', 'created_by', 'updated_by',
)

FIELD_COLUMNS = (
    'id', 'extraction_id', 'field_key', 'line_no', 'field_value', 'value_type',
    'confidence', 'is_inferred', 'is_ambiguous', 'page_no',
    'bbox_x', 'bbox_y', 'bbox_w', 'bbox_h', 'corrected_by', 'corrected_at',
    'tenant_id', 'created_at', 'created_by', 'updated_by',
)


def _make_db(tmp_path):
    db_path = tmp_path / 'meta.db'
    sqlite3.connect(str(db_path)).close()
    return db_path


def _columns(db_path, table):
    conn = sqlite3.connect(str(db_path))
    try:
        return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}
    finally:
        conn.close()


def _indexes(db_path):
    conn = sqlite3.connect(str(db_path))
    try:
        return {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index'")}
    finally:
        conn.close()


def test_migrate_creates_tables_and_indexes(tmp_path):
    db_path = _make_db(tmp_path)

    assert v430.migrate(db_path) is True
    assert v430.verify(db_path) is True

    assert set(EXTRACTION_COLUMNS) <= _columns(db_path, 'attachment_extractions')
    assert set(FIELD_COLUMNS) <= _columns(db_path, 'attachment_extraction_fields')
    assert set(v430.INDEX_NAMES) <= _indexes(db_path)


def test_numeric_columns_are_real(tmp_path):
    """金额/置信度/坐标列为 REAL（yaml number → FLOAT → REAL），不得建成 TEXT。"""
    db_path = _make_db(tmp_path)
    assert v430.migrate(db_path) is True

    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            'INSERT INTO attachment_extractions '
            '(attachment_id, attachment_sha256, engine, engine_version, channel, '
            'confidence_avg) VALUES (1, ?, ?, ?, ?, ?)',
            ['a' * 64, 'rapidocr', '1.0', 'ocr', 0.93])
        assert conn.execute(
            'SELECT typeof(confidence_avg) FROM attachment_extractions'
        ).fetchone()[0] == 'real'
    finally:
        conn.close()


def test_dedup_partial_unique_only_blocks_active_status(tmp_path):
    """uq_extraction_dedup 仅拦 queued/running/succeeded；failed 可重复。"""
    db_path = _make_db(tmp_path)
    assert v430.migrate(db_path) is True

    insert = (
        'INSERT INTO attachment_extractions '
        '(attachment_id, attachment_sha256, doc_type, engine, engine_version, '
        'channel, status) VALUES (?, ?, ?, ?, ?, ?, ?)')
    args = (1, 'b' * 64, 'vendor_invoice', 'rapidocr', '1.0', 'ocr')

    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(insert, args + ('succeeded',))
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(insert, args + ('running',))
        conn.execute(insert, args + ('failed',))
        conn.execute(insert, args + ('failed',))
    finally:
        conn.close()


def test_field_unique_key_includes_line_no(tmp_path):
    """同一字段可按行项目存多行（line_no 参与唯一键）。"""
    db_path = _make_db(tmp_path)
    assert v430.migrate(db_path) is True

    insert = (
        'INSERT INTO attachment_extraction_fields '
        '(extraction_id, field_key, line_no) VALUES (1, ?, ?)')
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(insert, ('line.item_name', 1))
        conn.execute(insert, ('line.item_name', 2))
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(insert, ('line.item_name', 2))
    finally:
        conn.close()


def test_migrate_is_idempotent(tmp_path):
    db_path = _make_db(tmp_path)
    assert v430.migrate(db_path) is True
    assert v430.migrate(db_path) is True
    assert v430.verify(db_path) is True


def test_downgrade_drops_tables_and_indexes(tmp_path):
    db_path = _make_db(tmp_path)
    assert v430.migrate(db_path) is True

    assert v430.downgrade(db_path) is True
    assert v430.verify(db_path) is False
    assert 'attachment_extractions' not in _indexes(db_path)
    assert 'uq_extraction_dedup' not in _indexes(db_path)


# --- P2 PG 兼容（批 68）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
