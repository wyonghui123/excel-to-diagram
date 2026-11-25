# -*- coding: utf-8 -*-
"""schema 生成：uid 列与唯一索引（S1）

依据: docs/specs/spec-tenant-model-2026-11-17/spec-cross-instance-collaboration-2026-11-21.md
      §4.2 字段定义 / §4.3 索引 / §13 S1 步骤 2
"""

import pytest

from meta.core.models import FieldType, MetaField, MetaObject, SemanticAnnotation
from meta.core.schema_generator import (
    SchemaGenerator,
    resolve_system_fields,
)
from meta.core.table_name_validator import register_table_name

pytestmark = pytest.mark.unit

TABLE = "uid_gen_probe_objects"
register_table_name(TABLE)


def _object(tenancy: str, category: str = "business_document") -> MetaObject:
    return MetaObject(
        id="uid_gen_probe",
        name="UID 生成探针",
        table_name=TABLE,
        tenancy=tenancy,
        semantics=SemanticAnnotation(category=category),
        fields=[
            MetaField(id="id", name="ID", field_type=FieldType.INTEGER,
                      db_column="id", required=True, unique=True),
            MetaField(id="name", name="名称", field_type=FieldType.STRING,
                      db_column="name", required=True),
        ],
    )


def test_resolve_system_fields_only_for_tenant_documents():
    assert resolve_system_fields(_object("tenant")) == ["uid TEXT(40)"]
    assert resolve_system_fields(_object("platform")) == []
    assert resolve_system_fields(_object("exempt")) == []


@pytest.mark.parametrize("category", ["master_data", "core_entity", "transactional", "business_object"])
def test_master_data_and_documents_need_uid(category):
    assert resolve_system_fields(_object("tenant", category)) == ["uid TEXT(40)"]


@pytest.mark.parametrize("category", [
    "business_document_line",
    "business_config",
    "configuration",
    "relationship",
    "system_entity",
    "security_entity",
    "",
])
def test_lines_config_relations_need_no_uid(category):
    """v1.2 收紧：行 / 配置 / 关系 / 系统对象不做跨实例身份。"""
    assert resolve_system_fields(_object("tenant", category)) == []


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
