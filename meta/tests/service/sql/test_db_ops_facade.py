# -*- coding: utf-8 -*-
"""WP7 运维门面 / RuntimeProvider / IsolationProvider 契约测试。"""

from __future__ import annotations

import pytest

from meta.core import db_ops, backend_contracts as contracts
from meta.core.runtime_providers import resolve_runtime_provider

pytestmark = pytest.mark.unit


def test_db_ops_dispatch_and_provider_info_two_backends():
    assert db_ops.resolve_backend(env={}) == contracts.BACKEND_SQLITE
    assert db_ops.resolve_backend(env={"DB_BACKEND": "pg"}) == contracts.BACKEND_PG
    assert db_ops.dispatch_backend(env={"DB_BACKEND": "pg"}) == contracts.BACKEND_PG

    info = db_ops.provider_info(contracts.BACKEND_SQLITE, env={})
    assert info["backend"] == contracts.BACKEND_SQLITE
    assert info["is_file_based"] is True
    assert info["can_recover_in_place"] is True

    pg_info = db_ops.provider_info(contracts.BACKEND_PG, env={})
    assert pg_info["backend"] == contracts.BACKEND_PG
    assert pg_info["is_file_based"] is False


def test_db_ops_mask_dsn_and_unknown_backend_fail_fast():
    masked = db_ops.mask_dsn(contracts.BACKEND_PG, "postgresql://u:secret@h:5432/db")
    assert "secret" not in masked
    assert masked.endswith("/db")
    with pytest.raises(contracts.BackendConfigError):
        db_ops.provider_for("oracle")


def test_runtime_and_isolation_providers_by_profile():
    sqlite_rt = resolve_runtime_provider(contracts.BACKEND_SQLITE)
    assert sqlite_rt.is_file_based is True
    assert sqlite_rt.supports_runtime_init is True
    assert sqlite_rt.default_db_path()

    pg_rt = resolve_runtime_provider(contracts.BACKEND_PG)
    assert pg_rt.is_file_based is False
    assert pg_rt.supports_runtime_init is False

    sqlite_iso = contracts.resolve_provider(contracts.BACKEND_SQLITE, "isolation")
    assert sqlite_iso.required_rls() is False
    assert sqlite_iso.mechanism() == "row_filter_app_only"

    pg_iso = contracts.resolve_provider(contracts.BACKEND_PG, "isolation")
    assert pg_iso.required_rls() is True
    assert pg_iso.mechanism() == "rls"
    assert pg_iso.transaction_tenant_guc()
