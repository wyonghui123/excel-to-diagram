# -*- coding: utf-8 -*-
"""WP10 fake 后端冒烟用例（--db=fake 就绪白名单唯一目标文件）。

依据: docs/specs/spec-tenant-pg-rls-2026-12-16/spec.md WP10.2

职责:
- 在 sqlite/fake 两种测试后端下均可运行（不连接任何真实数据库）；
- 断言 fake profile/工厂可构造、可校验、SchemaGenerator 可消费。
"""

from __future__ import annotations

import pytest

from meta.core import backend_contracts as contracts
from meta.core.models import FieldType, MetaField, MetaObject, ObjectType
from meta.core.schema_generator import SchemaGenerator
from meta.tests import fake_backend_plugin as plugin

pytestmark = pytest.mark.unit


def test_fake_profile_is_experimental_and_valid():
    profile = plugin.build_profile()
    assert profile.name == 'fake'
    assert profile.status == contracts.STATUS_EXPERIMENTAL
    assert contracts.validate_profile(profile) is None


def test_fake_providers_satisfy_contract_types():
    assert isinstance(
        plugin.create_dialect_provider(), plugin.FakeDialectStrategy)
    assert isinstance(
        plugin.create_schema_ddl_provider(), plugin.FakeSchemaDDLProvider)
    assert isinstance(
        plugin.create_migration_provider(), plugin.FakeMigrationProvider)
    assert isinstance(
        plugin.create_isolation_provider(), plugin.FakeIsolationProvider)
    assert isinstance(
        plugin.create_runtime_provider(), plugin.FakeRuntimeProvider)
    assert isinstance(
        plugin.create_ops_provider(), plugin.FakeOpsProvider)


def test_fake_schema_generator_emits_fake_types():
    obj = MetaObject(
        id='fake_demo',
        name='FakeDemo',
        table_name='fake_demo',
        description='fake schema demo',
        object_type=ObjectType.ENTITY,
        fields=[
            MetaField(
                id='id',
                name='id',
                field_type=FieldType.INTEGER,
                db_column='id',
                unique=True,
            ),
            MetaField(
                id='name',
                name='name',
                field_type=FieldType.STRING,
                db_column='name',
            ),
        ],
    )
    generator = SchemaGenerator(provider=plugin.create_schema_ddl_provider())
    ddl = generator.generate_create_table(obj)
    assert 'CREATE TABLE' in ddl
    assert 'FAKE_INT' in ddl
    assert 'FAKE_VARCHAR' in ddl
    assert 'FAKE_IDENTITY' in ddl
