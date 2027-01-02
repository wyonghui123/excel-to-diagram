# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 批228 双后端化：销售订单抬头快照测试真实 SQLite 建表，PG 下模块级 skip
# ALLOW_RAW_SQL: 批228 双后端化：既有 SQLite 专项测试保留裸 SQL/PRAGMA 断言
"""销售订单抬头快照字段：联系人（W1-C）+ 区域（M3）

合并自 test_sales_order_contact.py 与 test_sales_order_territory.py：
两者都是「抬头字段从主数据带出默认值 → 确认/关闭后冻结」的同一业务模式，
且逐字共用 `_load_raw / _field / _reload_quietly / _BrokenDS` 与
`make_service`（真实 SQLite + yaml 真建表）脚手架，仅造表与工厂不同。
合并后共享辅助函数只保留一份，两个 fixture 分别保留各自造库逻辑。

依据: docs/superpowers/specs/2026-10-27-sales-order-contact-spec.md
      §3 FR-001~FR-010 / §9.3 / §9.5.4
      docs/superpowers/specs/2026-10-26-sales-territory-design.md
      §4.5 / §5 R-TER-8 / §6.1
"""
import inspect
import logging
import os
import sqlite3
import sys
from pathlib import Path

import pytest
from meta.tests import test_db_support as _b227_tds
import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
sys.path.insert(0, ROOT)

from meta.core.datasource import get_data_source  # noqa: E402
from meta.core.interceptors.audit_interceptor import AuditInterceptor  # noqa: E402
from meta.services.sales_order_guard_interceptor import (  # noqa: E402
    SalesOrderGuardInterceptor,
)
from meta.core.models import registry  # noqa: E402
from meta.core.schema_generator import SchemaGenerator  # noqa: E402
from meta.migrations.v134__sales_order_territory import (  # noqa: E402
    COLUMN,
    IDX_ORDER_TERRITORY,
    ORDER_TABLE,
    migrate,
    rollback,
    verify,
)
from meta.services.sales_order_guard_service import (  # noqa: E402
    SalesOrderGuardError,
    SalesOrderGuardService,
)
from meta.tests.factories._pricing_p2_helpers import create_tables, seed_row  # noqa: E402

SCHEMA_DIR = os.path.join(ROOT, "meta", "schemas")
TODAY = '2026-06-30'

pytestmark = [
    pytest.mark.unit,
    pytest.mark.skipif(
        _b227_tds.current_backend() != 'sqlite',
        reason='批228: 销售订单抬头快照测试真实 SQLite 建表，PG 下模块级 skip'),
]

CONTACT_FIELDS = ("contact_party_id", "contact_name_text", "contact_phone_text")
SNAPSHOT_FIELDS = ("contact_name_text", "contact_phone_text")


# ─────────────────────────────────────────────────────────────────────────────
# 共享脚手架
# ─────────────────────────────────────────────────────────────────────────────

def _load_raw(bo_id):
    with open(os.path.join(SCHEMA_DIR, bo_id + ".yaml"), "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def _field(schema, field_id):
    for f in schema.get("fields") or []:
        if f.get("id") == field_id:
            return f
    return None


def _reload_quietly():
    logging.disable(logging.CRITICAL)
    try:
        registry.reload(SCHEMA_DIR)
    finally:
        logging.disable(logging.NOTSET)


@pytest.fixture(scope="module", autouse=True)
def _schema_registered():
    """整模块只重载一次 registry（原实现每个声明用例内联重载一次）。"""
    _reload_quietly()
    


class _BrokenDS:
    """读侧异常：守卫必须 fail-open。"""

    def query(self, sql, params=None):
        raise RuntimeError('boom')


def _service(ds):
    svc = SalesOrderGuardService(ds)
    svc._today = lambda: TODAY
    return svc


@pytest.fixture(scope="module")
def _contact_schema_template(tmp_path_factory):
    """parties / person_profiles 建表只建一次，用例复制模板后种子。"""
    path = tmp_path_factory.mktemp("so_contact_tpl") / "template.db"
    conn = sqlite3.connect(str(path))
    create_tables(conn, ['party', 'person_profile'])
    conn.commit()
    conn.close()
    return path


@pytest.fixture(scope="module")
def _territory_schema_template(tmp_path_factory):
    """territories / 分配表建表只建一次，用例复制模板后种子。"""
    path = tmp_path_factory.mktemp("so_territory_tpl") / "template.db"
    conn = sqlite3.connect(str(path))
    create_tables(conn, ['territory', 'territory_account_assignment'])
    conn.commit()
    conn.close()
    return path


@pytest.fixture()
def make_contact_service(tmp_path, _contact_schema_template):
    """造 parties / person_profiles 库并返回守卫服务。

    `people` 每项形如 {'id': 1, 'name': '张三', 'mobile': '138...', 'party_type': 'person'}
    `mobile` 为 None 表示不建 person_profiles 档案。
    """
    from meta.tests.shared.db_schema import copy_sqlite_file

    opened = []

    def _factory(people=()):
        path = tmp_path / ('contact_%d.db' % len(opened))
        copy_sqlite_file(_contact_schema_template, path)
        conn = sqlite3.connect(str(path))
        for p in people:
            seed_row(conn, 'parties', id=p['id'], code='P%d' % p['id'],
                     name=p['name'], party_type=p.get('party_type', 'person'),
                     status=p.get('status', 'active'))
            if p.get('mobile') is not None:
                seed_row(conn, 'person_profiles', party_id=p['id'],
                         mobile=p['mobile'], email=p.get('email'))
        conn.commit()
        conn.close()
        ds = get_data_source('sqlite', database=str(path))
        opened.append(ds)
        return SalesOrderGuardService(ds)

    yield _factory
    for ds in opened:
        ds.disconnect()


@pytest.fixture()
def make_territory_service(tmp_path, _territory_schema_template):
    """按给定的客户分配行造库并返回守卫服务。

    `rows` 每项是分配行，第 i 行自动配 territory_id = 100 + i，返回值用于断言。
    """
    from meta.tests.shared.db_schema import copy_sqlite_file

    opened = []

    def _factory(rows=(), customer_id=1):
        path = tmp_path / ('territory_default_%d.db' % len(opened))
        copy_sqlite_file(_territory_schema_template, path)
        conn = sqlite3.connect(str(path))
        for i, row in enumerate(rows):
            territory_id = 100 + i
            seed_row(conn, 'territories', id=territory_id,
                     code='T%d' % territory_id, name='区域%d' % territory_id)
            seed_row(conn, 'territory_account_assignments',
                     customer_account_id=customer_id,
                     territory_id=territory_id, **row)
        conn.commit()
        conn.close()
        ds = get_data_source('sqlite', database=str(path))
        opened.append(ds)
        return _service(ds)

    yield _factory
    for ds in opened:
        ds.disconnect()


# =============================================================================
# 联系人（W1-C）：引用 + 确认时快照并置 / 冻结 / 改客户清空 / 审计排除
# =============================================================================

# ─────────────────────────────────────────────────────────────────────────────
# 声明层
# ─────────────────────────────────────────────────────────────────────────────

class TestContactDeclaration:

    def test_three_fields_exist_and_nullable(self):
        raw = _load_raw("sales_order")
        for fid in CONTACT_FIELDS:
            field = _field(raw, fid)
            assert field is not None, "缺少字段 {0}".format(fid)
            assert field.get("nullable") is True, fid
            assert field["db_column"] == fid

    def test_contact_party_id_is_single_value_party_reference(self):
        field = _field(_load_raw("sales_order"), "contact_party_id")
        assert field["type"] == "integer"
        assert field["ui"]["relation"] == "party"
        assert field["ui"]["multiple"] is False
        vh = field["value_help"]
        assert vh["source"]["type"] == "bo"
        assert vh["source"]["target_bo"] == "party"
        assert vh["source"]["value_field"] == "id"
        assert vh["source"]["display_field"] == "name"
        assert vh["behavior"]["multiple"] is False
        assert vh["behavior"]["validation"] is True

    def test_candidate_set_filtered_to_active_person(self):
        """候选集 = 全库自然人（status=active 且 party_type=person）。"""
        field = _field(_load_raw("sales_order"), "contact_party_id")
        assert field["value_help"]["source"]["value_filter"] == {
            "status": "active", "party_type": "person"}

    def test_value_filter_keys_are_db_columns(self):
        """value_filter 的 key 走 `_get_db_column` 映射 ⇒ 必须 field id == db_column。"""
        party = _load_raw("party")
        for key in ("status", "party_type"):
            field = _field(party, key)
            assert field is not None, key
            assert field["db_column"] == key, \
                "value_filter key {0} 与 db_column 不一致，过滤将失效".format(key)

    def test_snapshot_columns_length_and_widget(self):
        raw = _load_raw("sales_order")
        name = _field(raw, "contact_name_text")
        phone = _field(raw, "contact_phone_text")
        assert name["type"] == "string"
        assert name["ui"]["widget"] == "input"
        assert phone["type"] == "string"
        assert phone["max_length"] == 32
        assert phone["ui"]["widget"] == "input"

    def test_audit_excludes_snapshot_columns_in_all_three_actions(self):
        """FR-007：create / update / delete 三处均须显式 exclude。"""
        audit = _load_raw("sales_order")["audit"]
        for action in ("create", "update", "delete"):
            exclude = audit[action].get("exclude") or []
            for fid in SNAPSHOT_FIELDS:
                assert fid in exclude, \
                    "audit.{0} 未排除 {1}".format(action, fid)

    def test_form_exposes_contact_input_and_snapshot_section(self):
        ui = _load_raw("sales_order")["ui_view_config"]
        sections = ui["form"]["sections"]
        org_section = next(s for s in sections if s["title"] == "客户与组织")
        org_fields = [f for c in org_section["columns"] for f in c["fields"]]
        assert "contact_party_id" in org_fields
        # 编排无重复、无遗漏：原 salesperson_id / territory_id 仍在
        assert "salesperson_id" in org_fields
        assert "territory_id" in org_fields
        assert len(org_fields) == len(set(org_fields)), "客户与组织段字段重复"
        snap_section = next(
            (s for s in sections if s["title"] == "联系人快照（确认时写入）"), None)
        assert snap_section is not None, "缺联系人快照段"
        snap_fields = [f for c in snap_section["columns"] for f in c["fields"]]
        assert sorted(snap_fields) == sorted(SNAPSHOT_FIELDS)

    def test_list_exposes_contact_name_column(self):
        ui = _load_raw("sales_order")["ui_view_config"]
        columns = [c["field"] for c in ui["list"]["columns"]]
        assert "contact_name_text" in columns

    def test_generated_ddl_has_three_columns(self):
        
        sql = SchemaGenerator("sqlite").generate_create_table(
            registry.get("sales_order"))
        for fid in CONTACT_FIELDS:
            assert fid in sql

    def test_audit_fields_to_log_excludes_snapshot_columns(self):
        """用真实审计实现验证三档字段集均不含两张快照列（不只查 YAML 声明）。"""
        
        mo = registry.get("sales_order")
        interceptor = AuditInterceptor()
        for action, old, new in (
            ('crud_create', {}, {'contact_name_text': '张三',
                                 'contact_phone_text': '13800000000'}),
            ('crud_update', {'contact_name_text': '张三',
                             'contact_phone_text': '13800000000'},
             {'contact_name_text': '李四',
              'contact_phone_text': '13900000000'}),
            ('crud_delete', {}, {}),
        ):
            cfg = mo.audit.get_action_config(action)
            fields = interceptor._get_fields_to_log(mo, old, new, cfg)
            for fid in SNAPSHOT_FIELDS:
                assert fid not in fields, \
                    "审计 {0} 档字段集仍含 {1}".format(action, fid)


# ─────────────────────────────────────────────────────────────────────────────
# 快照回填（R-CNT-3）
# ─────────────────────────────────────────────────────────────────────────────

class TestContactSnapshot:

    def _confirm(self, svc, contact_party_id, old=None):
        return svc.snapshot_contact_text(
            {"status": "confirmed", "contact_party_id": contact_party_id},
            old or {"status": "submitted"})

    def test_writes_name_and_mobile(self, make_contact_service):
        svc = make_contact_service([{'id': 7, 'name': '张三', 'mobile': '13800000000'}])
        assert self._confirm(svc, 7) == {
            "contact_name_text": "张三", "contact_phone_text": "13800000000"}

    def test_no_person_profile_writes_name_only(self, make_contact_service):
        svc = make_contact_service([{'id': 7, 'name': '张三', 'mobile': None}])
        assert self._confirm(svc, 7) == {"contact_name_text": "张三"}

    def test_blank_mobile_writes_name_only(self, make_contact_service):
        svc = make_contact_service([{'id': 7, 'name': '张三', 'mobile': ''}])
        assert self._confirm(svc, 7) == {"contact_name_text": "张三"}

    def test_no_contact_returns_empty(self, make_contact_service):
        svc = make_contact_service([{'id': 7, 'name': '张三', 'mobile': '13800000000'}])
        assert self._confirm(svc, None) == {}
        assert self._confirm(svc, 999) == {}

    def test_not_confirmed_returns_empty(self, make_contact_service):
        svc = make_contact_service([{'id': 7, 'name': '张三', 'mobile': '13800000000'}])
        assert svc.snapshot_contact_text(
            {"status": "draft", "contact_party_id": 7},
            {"status": "submitted"}) == {}

    def test_repeat_confirm_does_not_overwrite(self, make_contact_service):
        svc = make_contact_service([{'id': 7, 'name': '张三', 'mobile': '13800000000'}])
        assert svc.snapshot_contact_text(
            {"status": "confirmed", "contact_party_id": 7},
            {"status": "confirmed"}) == {}

    def test_read_failure_fails_open(self):
        svc = SalesOrderGuardService(_BrokenDS())
        assert svc.snapshot_contact_text(
            {"status": "confirmed", "contact_party_id": 7},
            {"status": "submitted"}) == {}

    def test_source_is_person_profile_mobile(self):
        """电话来源唯一为 person_profiles.mobile（parties 无联系方式列）。"""
        src = inspect.getsource(SalesOrderGuardService._load_contact)
        assert "person_profiles" in src
        assert "pp.mobile" in src
        assert "pp.email" not in src


# ─────────────────────────────────────────────────────────────────────────────
# 快照冻结（R-CNT-1 / R-CNT-2）
# ─────────────────────────────────────────────────────────────────────────────

class TestContactSnapshotLocked:

    def _validate(self, data, old):
        return SalesOrderGuardService(_BrokenDS()).validate_order_write(
            data, old_data=old, is_create=False)

    @pytest.mark.parametrize(
        'data, old, expected_rule, expected_field',
        [
            ({'contact_name_text': '李四'},
             {'status': 'submitted', 'contact_name_text': '张三'},
             'contact_snapshot_locked', 'contact_name_text'),
            ({'contact_phone_text': '13900000000'},
             {'status': 'confirmed', 'contact_phone_text': '13800000000'},
             'contact_snapshot_locked', None),
            ({'contact_name_text': '李四'},
             {'status': 'draft', 'contact_name_text': '张三'}, None, None),
            ({'status': 'confirmed', 'contact_name_text': '张三'},
             {'status': 'submitted', 'contact_name_text': None}, None, None),
            ({'status': 'confirmed', 'contact_name_text': None},
             {'status': 'submitted', 'contact_name_text': '张三'},
             'contact_snapshot_locked', None),
            ({'contact_name_text': '张三'},
             {'status': 'confirmed', 'contact_name_text': '张三'}, None, None),
        ],
        ids=['submitted_rejects_snapshot_change', 'confirmed_rejects_snapshot_change',
             'draft_allows_snapshot_change',
             'confirming_with_non_blank_snapshot_allowed',
             'confirming_clearing_snapshot_rejected', 'same_value_allowed'],
    )
    def test_snapshot_locked(self, data, old, expected_rule, expected_field):
        if expected_rule is None:
            assert self._validate(data, old) is None
            return
        with pytest.raises(SalesOrderGuardError) as exc:
            self._validate(data, old)
        assert exc.value.rule == expected_rule
        if expected_field:
            assert exc.value.field_name == expected_field


# ─────────────────────────────────────────────────────────────────────────────
# 改客户即清空（R-CNT-4）
# ─────────────────────────────────────────────────────────────────────────────

class TestContactClearOnCustomerChange:

    def _clear(self, data, old):
        return SalesOrderGuardService(_BrokenDS()).contact_clear_on_customer_change(
            data, old_data=old)

    @pytest.mark.parametrize(
        'data, old, expected',
        [
            ({'customer_account_id': 2, 'contact_party_id': 7,
              'contact_name_text': '张三', 'contact_phone_text': '13800000000'},
             {'status': 'draft', 'customer_account_id': 1, 'contact_party_id': 7,
              'contact_name_text': '张三', 'contact_phone_text': '13800000000'},
             {'contact_party_id': None, 'contact_name_text': None,
              'contact_phone_text': None}),
            ({'customer_account_id': 1, 'contact_party_id': 7},
             {'status': 'draft', 'customer_account_id': 1, 'contact_party_id': 7}, {}),
            ({'customer_account_id': 2, 'contact_party_id': 7},
             {'status': 'submitted', 'customer_account_id': 1,
              'contact_party_id': 7}, {}),
            ({'customer_account_id': 2, 'contact_party_id': 7}, None, {}),
            ({'contact_party_id': 7},
             {'status': 'draft', 'customer_account_id': 1, 'contact_party_id': 7}, {}),
        ],
        ids=['draft_customer_change_clears_three_columns',
             'draft_customer_unchanged_keeps_columns',
             'non_draft_customer_change_does_not_clear', 'create_does_not_clear',
             'missing_customer_field_keeps_columns'],
    )
    def test_clear_on_customer_change(self, data, old, expected):
        assert self._clear(data, old) == expected


# ─────────────────────────────────────────────────────────────────────────────
# 候选集实测（value_help → BOEngine → QueryBuilder → SQLite）
# ─────────────────────────────────────────────────────────────────────────────

class TestContactCandidateSet:
    """FR-001 核心验收：下拉候选集只含「启用中的自然人」。

    走真实 provider 链路（value_help_providers → BOEngine → QueryBuilder → SQLite），
    不只断言 YAML 声明 —— `party_type` 过滤能否真正生效由此证明。
    """

    def _candidates(self, tmp_path, monkeypatch):
        path = tmp_path / 'candidate_set.db'
        conn = sqlite3.connect(str(path))
        create_tables(conn, ['party', 'person_profile'])
        seed_row(conn, 'parties', id=1, code='P1', name='张三',
                 party_type='person', status='active')
        seed_row(conn, 'parties', id=2, code='P2', name='某公司',
                 party_type='organization', status='active')
        seed_row(conn, 'parties', id=3, code='P3', name='停用的人',
                 party_type='person', status='inactive')
        conn.commit()
        conn.close()

        ds = get_data_source('sqlite', database=str(path))
        import meta.core.data_source_access as data_source_access
        monkeypatch.setattr(data_source_access, '_data_source_instance', ds)

        
        from dataclasses import replace
        from meta.core.value_help_providers import BoValueHelpProvider
        mo = registry.get('sales_order')
        field = next(f for f in mo.fields if f.id == 'contact_party_id')
        # 权限层需要 Flask app context（见 test_division_master 同款做法），
        # 本用例只验 value_filter 生效，故关掉权限层；过滤链路仍真实执行。
        provider = BoValueHelpProvider(
            replace(field.value_help.source, apply_target_permissions=False))
        result = provider.search('', [], {}, 1, 50, [], None)
        return [row['display'] for row in result['data']]

    def test_only_active_persons_in_candidate_set(self, tmp_path, monkeypatch):
        displays = self._candidates(tmp_path, monkeypatch)
        assert '张三' in displays
        assert '某公司' not in displays, "企业主体不得出现在联系人候选集"
        assert '停用的人' not in displays, "停用主体不得出现在联系人候选集"


# ─────────────────────────────────────────────────────────────────────────────
# 拦截器接线
# ─────────────────────────────────────────────────────────────────────────────

class TestContactInterceptorWiring:

    def _source(self):
        return inspect.getsource(SalesOrderGuardInterceptor.before_action)

    def test_snapshot_and_clear_are_wired(self):
        src = self._source()
        assert 'snapshot_contact_text' in src
        assert 'contact_clear_on_customer_change' in src

    def test_clear_runs_before_snapshot(self):
        """清空必须先于快照：清空后无联系人可快照。"""
        src = self._source()
        assert src.index('contact_clear_on_customer_change') \
            < src.index('snapshot_contact_text')

    def test_clear_and_snapshot_write_back_to_params(self):
        """更新场景 merged 是新 dict ⇒ 必须回写 context.params 才能落库。"""
        src = self._source()
        assert src.count('context.params.update(') >= 3


# =============================================================================
# 区域（M3）：字段声明 / 区域带出判定 / R-TER-8 冻结 / 迁移 v134
# =============================================================================

# ─────────────────────────────────────────────────────────────────────────────
# 声明层
# ─────────────────────────────────────────────────────────────────────────────

class TestTerritoryDeclaration:

    def test_field_nullable_and_active_candidates(self):
        
        raw = _load_raw("sales_order")
        field = _field(raw, "territory_id")
        assert field is not None
        assert field.get("nullable") is True
        assert field["value_help"]["source"]["target_bo"] == "territory"
        assert field["value_help"]["source"]["value_filter"] == {"status": "active"}
        assert field["ui"]["relation"] == "territory"

    def test_relation_and_index_declared(self):
        raw = _load_raw("sales_order")
        relations = {r["id"]: r for r in raw["relations"]}
        assert relations["sales_order_to_territory"]["source_field"] == "territory_id"
        assert relations["sales_order_to_territory"]["target"] == "territory"
        indexes = {i["name"]: i for i in raw["indexes"]}
        assert indexes[IDX_ORDER_TERRITORY]["fields"] == ["territory_id"]

    def test_list_and_form_expose_territory(self):
        ui = _load_raw("sales_order")["ui_view_config"]
        columns = [c["field"] for c in ui["list"]["columns"]]
        assert "territory_id" in columns
        form_fields = [
            f for section in ui["form"]["sections"]
            for column in section["columns"]
            for f in column["fields"]
        ]
        assert "territory_id" in form_fields

    def test_generated_ddl_has_column(self):
        
        sql = SchemaGenerator("sqlite").generate_create_table(
            registry.get("sales_order"))
        assert "territory_id" in sql
        assert "FOREIGN KEY (territory_id) REFERENCES territories(id)" in sql


# ─────────────────────────────────────────────────────────────────────────────
# §6.1 客户主区域判定
# ─────────────────────────────────────────────────────────────────────────────

class TestTerritoryDefault:

    def test_primary_wins_over_priority(self, make_territory_service):
        svc = make_territory_service([
            {"is_primary": 0, "priority": 1},
            {"is_primary": 1, "priority": 99},
        ])
        assert svc.territory_default({"customer_account_id": 1}) == {
            "territory_id": 101}

    def test_priority_ascending_when_no_primary(self, make_territory_service):
        svc = make_territory_service([
            {"is_primary": 0, "priority": 5},
            {"is_primary": 0, "priority": 2},
        ])
        assert svc.territory_default({"customer_account_id": 1}) == {
            "territory_id": 101}

    def test_priority_null_ranks_last(self, make_territory_service):
        svc = make_territory_service([
            {"is_primary": 0, "priority": None},
            {"is_primary": 0, "priority": 9},
        ])
        assert svc.territory_default({"customer_account_id": 1}) == {
            "territory_id": 101}

    def test_latest_effective_from_breaks_tie(self, make_territory_service):
        svc = make_territory_service([
            {"is_primary": 0, "priority": 2, "effective_from": "2026-01-01"},
            {"is_primary": 0, "priority": 2, "effective_from": "2026-05-01"},
        ])
        assert svc.territory_default({"customer_account_id": 1}) == {
            "territory_id": 101}

    def test_expired_assignment_ignored(self, make_territory_service):
        svc = make_territory_service([
            {"is_primary": 0, "effective_to": "2026-06-29"},
        ])
        assert svc.territory_default({"customer_account_id": 1}) == {}

    def test_future_assignment_ignored(self, make_territory_service):
        svc = make_territory_service([
            {"is_primary": 0, "effective_from": "2026-07-01"},
        ])
        assert svc.territory_default({"customer_account_id": 1}) == {}

    def test_boundary_days_inclusive(self, make_territory_service):
        svc = make_territory_service([
            {"is_primary": 0, "effective_from": TODAY, "effective_to": TODAY},
        ])
        assert svc.territory_default({"customer_account_id": 1}) == {
            "territory_id": 100}

    def test_blank_effective_from_means_immediate(self, make_territory_service):
        svc = make_territory_service([{"is_primary": 0, "effective_from": None}])
        assert svc.territory_default({"customer_account_id": 1}) == {
            "territory_id": 100}

    def test_no_assignment_returns_empty(self, make_territory_service):
        svc = make_territory_service([])
        assert svc.territory_default({"customer_account_id": 1}) == {}

    def test_missing_customer_returns_empty(self, make_territory_service):
        svc = make_territory_service([{"is_primary": 1}])
        assert svc.territory_default({"customer_account_id": None}) == {}

    def test_manual_value_not_overwritten(self, make_territory_service):
        svc = make_territory_service([{"is_primary": 1}])
        assert svc.territory_default({
            "customer_account_id": 1, "territory_id": 999}) == {}

    def test_read_failure_fails_open(self):
        svc = _service(_BrokenDS())
        assert svc.territory_default({"customer_account_id": 1}) == {}


# ─────────────────────────────────────────────────────────────────────────────
# R-TER-8 确认后冻结
# ─────────────────────────────────────────────────────────────────────────────

class TestTerritoryLocked:

    def _validate(self, data, old):
        return SalesOrderGuardService(_BrokenDS()).validate_order_write(
            data, old_data=old, is_create=False)

    @pytest.mark.parametrize(
        'data, old, expected_rule, expected_field',
        [
            ({'territory_id': 2}, {'status': 'confirmed', 'territory_id': 1},
             'order_territory_locked', 'territory_id'),
            ({'territory_id': 2}, {'status': 'closed', 'territory_id': 1},
             'order_territory_locked', None),
            ({'territory_id': 1}, {'status': 'confirmed', 'territory_id': 1}, None, None),
            ({'territory_id': 2}, {'status': 'draft', 'territory_id': 1}, None, None),
            ({'territory_id': 2}, {'status': 'submitted', 'territory_id': 1}, None, None),
        ],
        ids=['confirmed_rejects_change', 'closed_rejects_change',
             'confirmed_allows_same_value', 'draft_allows_change',
             'submitted_allows_change'],
    )
    def test_territory_locked(self, data, old, expected_rule, expected_field):
        if expected_rule is None:
            assert self._validate(data, old) is None
            return
        with pytest.raises(SalesOrderGuardError) as exc:
            self._validate(data, old)
        assert exc.value.rule == expected_rule
        if expected_field:
            assert exc.value.field_name == expected_field


# ─────────────────────────────────────────────────────────────────────────────
# 迁移 v134
# ─────────────────────────────────────────────────────────────────────────────

def _stub_db(tmp_path: Path) -> Path:
    db = tmp_path / 'sales_order_territory.db'
    conn = sqlite3.connect(str(db))
    conn.execute('CREATE TABLE sales_orders (id INTEGER PRIMARY KEY)')
    conn.commit()
    conn.close()
    return db


def _columns(path: Path, table: str):
    conn = sqlite3.connect(str(path))
    try:
        return [r[1] for r in conn.execute(
            'PRAGMA table_info({0})'.format(table))]
    finally:
        conn.close()


def _index_names(path: Path) -> set:
    conn = sqlite3.connect(str(path))
    try:
        return {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index'")}
    finally:
        conn.close()


class TestTerritoryMigration:

    def test_adds_column_and_index(self, tmp_path):
        db = _stub_db(tmp_path)
        assert COLUMN not in _columns(db, ORDER_TABLE)
        assert migrate(db) is True
        assert COLUMN in _columns(db, ORDER_TABLE)
        assert IDX_ORDER_TERRITORY in _index_names(db)
        assert verify(db) is True

    def test_rerun_is_idempotent(self, tmp_path):
        db = _stub_db(tmp_path)
        assert migrate(db) is True
        assert migrate(db) is True
        assert verify(db) is True

    def test_missing_table_terminates(self, tmp_path):
        db = tmp_path / 'empty.db'
        sqlite3.connect(str(db)).close()
        assert migrate(db) is False
        assert verify(db) is False

    def test_rollback_drops_index_keeps_column(self, tmp_path):
        db = _stub_db(tmp_path)
        assert migrate(db) is True
        assert rollback(db) is True
        assert IDX_ORDER_TERRITORY not in _index_names(db)
        assert COLUMN in _columns(db, ORDER_TABLE)