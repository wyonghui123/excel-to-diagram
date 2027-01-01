# -*- coding: utf-8 -*-
"""定价条件护栏（v303）：费率类型上下限裁剪 + 阶梯区间自检。

对标:
  SAP 条件类型上下限（OVB2）、Fusion price break 连续性要求。
"""
import pytest

from meta.core.lookup_resolver import Candidate, ResolutionError
from meta.services.pricing_service import _clamp_condition_value


class TestConditionValueClamp:
    """条件值裁剪：空 = 不设限，两侧都配时先抬下限再压上限。"""

    def test_no_limits_keeps_value(self):
        assert _clamp_condition_value(12.5, None, None) == 12.5

    def test_empty_string_means_unlimited(self):
        assert _clamp_condition_value(12.5, "", "") == 12.5

    def test_upper_limit_caps_value(self):
        assert _clamp_condition_value(90.0, None, 30.0) == 30.0

    def test_lower_limit_raises_value(self):
        assert _clamp_condition_value(1.0, 5.0, None) == 5.0

    def test_value_inside_limits_unchanged(self):
        assert _clamp_condition_value(55.0, 0.0, 100.0) == 55.0


class TestScaleIntervals:
    """阶梯区间：from<to、禁重叠、允许空档。"""

    @staticmethod
    def _record(scale):
        return {"id": 7, "value": 10, "scale": scale}

    def test_contiguous_scale_ok(self):
        cand = Candidate.from_dict(self._record([
            {"from": 0, "to": 10, "rate": 100},
            {"from": 10, "to": None, "rate": 90},
        ]))
        assert len(cand.scale) == 2

    def test_gap_is_allowed(self):
        cand = Candidate.from_dict(self._record([
            {"from": 0, "to": 10, "rate": 100},
            {"from": 20, "to": None, "rate": 90},
        ]))
        assert len(cand.scale) == 2

    def test_overlap_rejected(self):
        with pytest.raises(ResolutionError, match="重叠"):
            Candidate.from_dict(self._record([
                {"from": 0, "to": 10, "rate": 100},
                {"from": 5, "to": 20, "rate": 90},
            ]))

    def test_zero_width_rejected(self):
        with pytest.raises(ResolutionError, match="区间非法"):
            Candidate.from_dict(self._record([{"from": 10, "to": 10, "rate": 1}]))

    def test_missing_from_rejected(self):
        with pytest.raises(ResolutionError, match="缺少 from"):
            Candidate.from_dict(self._record([{"to": 10, "rate": 1}]))


class TestRateTypeLimitsMigration:
    """v303：rate_types 补 lower_limit / upper_limit，幂等且可 verify。"""

    @staticmethod
    def _load_migration():
        import importlib.util
        from pathlib import Path

        path = (Path(__file__).resolve().parents[3] / 'migrations'
                / 'v303__rate_type_condition_limits.py')
        spec = importlib.util.spec_from_file_location('v303_limits', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_migrate_is_idempotent_and_verifiable(self, tmp_path):
        from meta.tests import test_db_support as _tds

        conn = _tds.new_compat_conn('limits.db', tmp_path=tmp_path)
        try:
            conn.execute('CREATE TABLE rate_types (id INTEGER PRIMARY KEY, code TEXT)')
            conn.commit()

            module = self._load_migration()
            assert module.migrate_conn(conn) is True
            conn.commit()
            assert module.migrate_conn(conn) is True          # 重复执行不报错
            conn.commit()
            assert module.verify_conn(conn) is True

            cur = conn.execute('SELECT lower_limit, upper_limit FROM rate_types')
            assert cur.fetchall() == []
        finally:
            conn.close()



# --- P2 PG 兼容（批 62）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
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
