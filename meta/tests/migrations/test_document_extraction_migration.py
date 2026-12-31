# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在用例级隔离库建表/插数并查询索引。
# ALLOW_SQLITE_SYNTAX: 迁移测试用 PRAGMA table_info 校验列名与类型。
# ALLOW_BROAD_RAISES: 唯一约束违约在两个后端异常类型不同（sqlite3.IntegrityError / psycopg2 UniqueViolation）。
"""v430：平台级文档抽取（2 表 + 9 索引），与 generated_schema.sql 逐字一致。"""

import pytest

from meta.migrations import v430__document_extraction as v430
from meta.migrations._migration_schema import all_index_names
from meta.tests.test_db_support import new_compat_conn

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


def _make_conn(tmp_path):
    return new_compat_conn('meta.db', tmp_path=tmp_path)


def _columns(conn, table):
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


def _indexes(conn):
    return set(all_index_names(conn))


def _assert_unique_violation(exc_info):
    message = str(exc_info.value).lower()
    assert 'unique' in message or 'duplicate' in message


def test_migrate_creates_tables_and_indexes(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v430.migrate_conn(conn) is True
        conn.commit()
        assert v430.verify_conn(conn) is True

        assert set(EXTRACTION_COLUMNS) <= _columns(conn, 'attachment_extractions')
        assert set(FIELD_COLUMNS) <= _columns(conn, 'attachment_extraction_fields')
        assert set(v430.INDEX_NAMES) <= _indexes(conn)
    finally:
        conn.close()


def test_numeric_columns_are_real(tmp_path):
    """金额/置信度/坐标列为 REAL（yaml number → FLOAT → REAL），不得建成 TEXT。"""
    conn = _make_conn(tmp_path)
    try:
        assert v430.migrate_conn(conn) is True
        conn.commit()
        if getattr(conn, 'is_pg_shim', False):
            row = conn.execute(
                "SELECT data_type FROM information_schema.columns "
                "WHERE table_schema = current_schema() "
                "AND table_name = 'attachment_extractions' "
                "AND column_name = 'confidence_avg'").fetchone()
            assert row is not None
            assert row[0].lower() in ('real', 'double precision')
        else:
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
    conn = _make_conn(tmp_path)
    try:
        assert v430.migrate_conn(conn) is True
        conn.commit()
        insert = (
            'INSERT INTO attachment_extractions '
            '(attachment_id, attachment_sha256, doc_type, engine, engine_version, '
            'channel, status) VALUES (?, ?, ?, ?, ?, ?, ?)')
        args = (1, 'b' * 64, 'vendor_invoice', 'rapidocr', '1.0', 'ocr')

        conn.execute(insert, args + ('succeeded',))
        conn.commit()
        with pytest.raises(Exception) as exc_info:
            conn.execute(insert, args + ('running',))
        _assert_unique_violation(exc_info)
        conn.rollback()
        conn.execute(insert, args + ('failed',))
        conn.execute(insert, args + ('failed',))
        conn.commit()
    finally:
        conn.close()


def test_field_unique_key_includes_line_no(tmp_path):
    """同一字段可按行项目存多行（line_no 参与唯一键）。"""
    conn = _make_conn(tmp_path)
    try:
        assert v430.migrate_conn(conn) is True
        conn.commit()
        insert = (
            'INSERT INTO attachment_extraction_fields '
            '(extraction_id, field_key, line_no) VALUES (1, ?, ?)')
        conn.execute(insert, ('line.item_name', 1))
        conn.execute(insert, ('line.item_name', 2))
        conn.commit()
        with pytest.raises(Exception) as exc_info:
            conn.execute(insert, ('line.item_name', 2))
        _assert_unique_violation(exc_info)
        conn.rollback()
    finally:
        conn.close()


def test_migrate_is_idempotent(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v430.migrate_conn(conn) is True
        conn.commit()
        assert v430.migrate_conn(conn) is True
        conn.commit()
        assert v430.verify_conn(conn) is True
    finally:
        conn.close()


def test_downgrade_drops_tables_and_indexes(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v430.migrate_conn(conn) is True
        conn.commit()
        assert v430.rollback_conn(conn) is True
        conn.commit()
        assert v430.verify_conn(conn) is False
        indexes = _indexes(conn)
        assert 'attachment_extractions' not in indexes
        assert 'uq_extraction_dedup' not in indexes
    finally:
        conn.close()
