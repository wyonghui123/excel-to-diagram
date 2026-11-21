# -*- coding: utf-8 -*-
"""schema 生成：uid 列与唯一索引（S1）

依据: docs/specs/spec-tenant-model-2026-11-17/spec-cross-instance-collaboration-2026-11-21.md
      §4.2 字段定义 / §4.3 索引 / §13 S1 步骤 2
"""

import pytest

from meta.core.models import FieldType, MetaField, MetaObject
from meta.core.schema_generator import (
    SchemaGenerator,
    resolve_system_fields,
)
from meta.core.table_name_validator import register_table_name

pytestmark = pytest.mark.unit

TABLE = "uid_gen_probe_objects"
register_table_name(TABLE)


def _object(tenancy: str) -> MetaObject:
    return MetaObject(
        id="uid_gen_probe",
        name="UID 生成探针",
        table_name=TABLE,
        tenancy=tenancy,
        fields=[
            MetaField(id="id", name="ID", field_type=FieldType.INTEGER,
                      db_column="id", required=True, unique=True),
            MetaField(id="name", name="名称", field_type=FieldType.STRING,
                      db_column="name", required=True),
        ],
    )


def test_resolve_system_fields_only_for_tenant():
    assert resolve_system_fields(_object("tenant")) == ["uid TEXT(40)"]
    assert resolve_system_fields(_object("platform")) == []
    assert resolve_system_fields(_object("exempt")) == []


def test_tenant_object_gets_uid_column_and_unique_index():
    generator = SchemaGenerator(dialect="sqlite")
    obj = _object("tenant")

    ddl = generator.generate_create_table(obj)
    assert "uid TEXT(40)" in ddl
    assert "tenant_id INTEGER NOT NULL DEFAULT 1" in ddl

    indexes = generator.generate_create_index(obj)
    assert ("CREATE UNIQUE INDEX IF NOT EXISTS ux_%s_uid ON %s(uid)"
            % (TABLE, TABLE)) in indexes
    # tenant_id 索引保持原样（不因 uid 改动）
    assert ("CREATE INDEX IF NOT EXISTS idx_%s_tenant ON %s(tenant_id)"
            % (TABLE, TABLE)) in indexes


@pytest.mark.parametrize("tenancy", ["platform", "exempt"])
def test_non_tenant_object_has_no_uid(tenancy):
    generator = SchemaGenerator(dialect="sqlite")
    obj = _object(tenancy)

    ddl = generator.generate_create_table(obj)
    assert "uid TEXT(40)" not in ddl
    assert "tenant_id" not in ddl

    indexes = generator.generate_create_index(obj)
    assert not any("_uid" in sql for sql in indexes)


def test_declared_uid_field_not_duplicated():
    generator = SchemaGenerator(dialect="sqlite")
    obj = _object("tenant")
    obj.fields.append(
        MetaField(id="uid", name="UID", field_type=FieldType.STRING, db_column="uid")
    )
    ddl = generator.generate_create_table(obj)
    assert ddl.count("uid ") == 1
