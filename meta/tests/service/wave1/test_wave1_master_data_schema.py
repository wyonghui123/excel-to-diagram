# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 双后端夹具：PG 走 new_compat_conn 隔离 schema，SQLite 分支保留 :memory: + PRAGMA foreign_keys 校验
"""Wave1 销售主数据 schema 契约：客户销售组织 / 往来单位地址 / 销售员 / 区域

合并自 4 个逐域同构文件（test_customer_sales_org_schema / test_party_address_schema /
test_salesperson_schema / test_territory_schema）：四者共用同一套「registry 重载 →
内存 SQLite 真建表 → YAML 声明 / FK / 唯一索引 / NOT NULL」脚手架，且原实现让
`fk_conn` 与声明用例**每个测试都重新 reload 一次全量 schema**。

合并后：
  1. registry 每个 module 只重载一次（`_registry` autouse）；
  2. 表级断言按 (表, 期望) 参数化，覆盖与逐域文件逐条等价；
  3. 域内业务规则（部分唯一索引互斥、删除保护、UI 挂载、表单可见性）原样保留。

依据: docs/superpowers/specs/2026-10-25-sales-order-wave1-detailed-plan.md
      §4.2 / §4.4 / §5.2 / §5.4 / §5.5 / §6.2 / §6.5
      docs/superpowers/specs/2026-10-25-sales-order-wave2-detailed-plan.md
      §7.2 / §7.3 / §7.4（R-TER-2）

播种经 factories，本文件不含裸 SQL DML。
"""
import logging
import os
import sqlite3
import sys

import pytest
import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
sys.path.insert(0, ROOT)

from meta.core.models import registry  # noqa: E402
from meta.tests.factories._pricing_p2_helpers import create_tables, seed_row  # noqa: E402

SCHEMA_DIR = os.path.join(ROOT, "meta", "schemas")

# 四域需要的 FK 目标表并集（先目标表、再子表）
TABLES = [
    "currency", "payment_term", "tax_classification", "org", "rate_table",
    "customer_account", "customer_sales_org",
    "region", "address", "party", "party_address",
    "user", "salesperson", "customer_salesperson_assignment",
    "territory", "salesperson_territory_assignment",
]

# (源列, 目标表, 目标列) —— 逐表逐条断言，防 source_field 写错推错列
EXPECTED_FKS = {
    "customer_sales_orgs": [
        ("customer_account_id", "customer_accounts", "id"),
        ("sales_org_id", "orgs", "id"),
        ("tax_classification_id", "tax_classifications", "id"),
        ("payment_term_id", "payment_terms", "id"),
        ("currency_id", "currencies", "id"),
        ("rate_table_id", "rate_tables", "id"),
    ],
    "party_addresses": [
        ("party_id", "parties", "id"),
        ("address_id", "addresses", "id"),
    ],
    "salespersons": [
        ("party_id", "parties", "id"),
        ("user_id", "users", "id"),
    ],
    "customer_salesperson_assignments": [
        ("customer_account_id", "customer_accounts", "id"),
        ("sales_org_id", "orgs", "id"),
        ("salesperson_id", "salespersons", "id"),
    ],
    "territories": [
        ("parent_id", "territories", "id"),
        ("owner_org_id", "orgs", "id"),
    ],
    "salesperson_territory_assignments": [
        ("salesperson_id", "salespersons", "id"),
        ("territory_id", "territories", "id"),
    ],
}

# (表, 索引名, 真建索引 SQL 中额外的必含片段)
UNIQUE_INDEXES = [
    ("customer_sales_orgs", "uidx_customer_sales_org_account_org", None),
    ("party_addresses", "uidx_party_address_party_addr_role", None),
    ("party_addresses", "uidx_party_address_default", "WHERE"),
    ("salespersons", "uidx_salesperson_code", None),
    ("customer_salesperson_assignments", "uidx_customer_salesperson_assign", None),
    ("customer_salesperson_assignments", "uidx_customer_salesperson_primary", "IS_PRIMARY"),
    ("customer_salesperson_assignments", "uidx_customer_salesperson_primary_all_org",
     "SALES_ORG_ID IS NULL"),
    ("territories", "uq_territory_code", None),
    ("salesperson_territory_assignments", "uq_sta_triple", None),
    ("salesperson_territory_assignments", "uq_sta_primary", "IS_PRIMARY"),
]

# (表, 必填列, 可空列) —— 与逐域文件原有 table_info 断言完全一致
NOT_NULL_CASES = [
    ("customer_sales_orgs",
     ("customer_account_id", "sales_org_id"),
     ("tax_classification_id", "payment_term_id", "incoterm_code",
      "currency_id", "rate_table_id")),
    ("party_addresses",
     ("party_id", "address_id", "role", "is_default", "status"),
     ("description",)),
    ("salespersons",
     ("code", "name", "status"),
     ("party_id", "user_id")),
    ("customer_salesperson_assignments",
     ("customer_account_id", "salesperson_id", "is_primary", "status"),
     ("sales_org_id", "valid_from", "valid_to")),
    ("territories",
     ("code", "name", "territory_type", "status"),
     ("parent_id", "level", "owner_org_id", "description")),
    ("salesperson_territory_assignments",
     ("salesperson_id", "territory_id", "is_primary"),
     ("effective_from", "effective_to")),
]

pytestmark = pytest.mark.unit


def _load_raw(bo_id):
    with open(os.path.join(SCHEMA_DIR, bo_id + ".yaml"), "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def _field(schema, field_id):
    for f in schema.get("fields") or []:
        if f.get("id") == field_id:
            return f
    return None


def _index_sql(conn, name):
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='index' AND name=?", (name,)
    ).fetchone()
    return row[0] if row else None


def _fk_set(conn, table):
    return {(row[3], row[2], row[4]) for row in conn.execute(
        "PRAGMA foreign_key_list({0})".format(table))}


@pytest.fixture(scope="module", autouse=True)
def _registry():
    """全量 schema 只重载一次（原实现每用例重载一次）。"""
    logging.disable(logging.CRITICAL)
    try:
        registry.reload(SCHEMA_DIR)
    finally:
        logging.disable(logging.NOTSET)


@pytest.fixture(scope="module")
def conn():
    c = sqlite3.connect(":memory:")
    create_tables(c, TABLES)
    yield c
    c.close()


@pytest.fixture()
def fk_conn(tmp_path):
    from meta.core import db_backends as _db
    if _db.resolve_test_backend() == _db.BACKEND_PG:
        # PG 下用用例级隔离 schema，并显式补 compat DDL 剔除的表级 FK
        from meta.tests.test_db_support import new_compat_conn
        c = new_compat_conn('wave1_fk.db', tmp_path=tmp_path)
        create_tables(c, TABLES)
        for _ti, (_table, _fks) in enumerate(sorted(EXPECTED_FKS.items())):
            for _fi, (_field, _ref_t, _ref_c) in enumerate(_fks):
                c.execute(
                    "ALTER TABLE {0} ADD CONSTRAINT fk_w1_{1}_{2} "
                    "FOREIGN KEY ({3}) REFERENCES {4}({5})".format(
                        _table, _ti, _fi, _field, _ref_t, _ref_c))
        yield c
        c.close()
        return
    c = sqlite3.connect(":memory:")
    c.execute("PRAGMA foreign_keys = ON")
    assert c.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    create_tables(c, TABLES)
    yield c
    c.close()


# =============================================================================
# 表级契约（参数化）
# =============================================================================

@pytest.mark.parametrize("table", sorted(EXPECTED_FKS))
def test_table_created(conn, table):
    names = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert table in names


@pytest.mark.parametrize("table", sorted(EXPECTED_FKS))
def test_foreign_keys(conn, table):
    assert _fk_set(conn, table) == set(EXPECTED_FKS[table])


@pytest.mark.parametrize("table,name,needle", UNIQUE_INDEXES)
def test_unique_index_created(conn, table, name, needle):
    sql = (_index_sql(conn, name) or "").upper()
    assert "UNIQUE" in sql, "{0} 未在 {1} 上建 UNIQUE 索引".format(name, table)
    if needle:
        assert needle in sql


@pytest.mark.parametrize("table,required,nullable", NOT_NULL_CASES)
def test_not_null_and_nullable(conn, table, required, nullable):
    info = {r[1]: r for r in conn.execute("PRAGMA table_info({0})".format(table))}
    for column in required:
        assert info[column][3] == 1, "{0}.{1} 应为 NOT NULL".format(table, column)
    for column in nullable:
        assert info[column][3] == 0, "{0}.{1} 应可空".format(table, column)


# (表, 引用不存在目标行的载荷) —— 逐条验证 FK 真生效
DANGLING_FK_CASES = [
    ("customer_sales_orgs", {"customer_account_id": 999, "sales_org_id": 999}),
    ("party_addresses", {"party_id": 999, "address_id": 999, "role": "ship_to"}),
    ("salespersons", {"code": "SPX", "name": "孤儿",
                      "party_id": 999, "user_id": 999}),
    ("customer_salesperson_assignments",
     {"customer_account_id": 999, "salesperson_id": 999}),
    ("territories", {"code": "T-ORPHAN", "name": "孤儿", "parent_id": 999}),
    ("territories", {"code": "T-ORPHAN2", "name": "孤儿2", "owner_org_id": 999}),
    ("salesperson_territory_assignments",
     {"salesperson_id": 999, "territory_id": 999}),
]


@pytest.mark.parametrize("table,payload", DANGLING_FK_CASES)
def test_dangling_fk_rejected(fk_conn, table, payload):
    with pytest.raises(sqlite3.IntegrityError) as exc:
        seed_row(fk_conn, table, **payload)
    assert "FOREIGN KEY" in str(exc.value).upper()


# =============================================================================
# YAML 声明契约（按域保留业务语义）
# =============================================================================

class TestCustomerSalesOrgDeclaration:
    """W1-B：客户销售组织。"""

    def test_object_registered(self):
        mo = registry.get("customer_sales_org")
        assert mo is not None
        assert mo.table_name == "customer_sales_orgs"

    def test_parent_and_menu(self):
        schema = _load_raw("customer_sales_org")
        assert schema["parent_object"] == "customer_account"
        assert schema["ui_view_config"]["skip_auto_menu"] is True

    def test_required_and_override_fields(self):
        schema = _load_raw("customer_sales_org")
        for field_id in ("customer_account_id", "sales_org_id"):
            assert _field(schema, field_id)["required"] is True
        for field_id in ("tax_classification_id", "payment_term_id",
                         "incoterm_code", "currency_id", "rate_table_id"):
            assert _field(schema, field_id)["nullable"] is True

    def test_sales_org_candidate_set_narrowed(self):
        schema = _load_raw("customer_sales_org")
        source = _field(schema, "sales_org_id")["value_help"]["source"]
        assert source["target_bo"] == "org_sales_org"
        assert source["display_target_bo"] == "org"
        assert source["detail_target_bo"] == "org"

    def test_status_enum(self):
        schema = _load_raw("customer_sales_org")
        status = _field(schema, "status")
        assert status["default"] == "active"
        assert [v["value"] for v in status["enum_values"]] == ["active", "inactive"]

    def test_unique_index_declared(self):
        schema = _load_raw("customer_sales_org")
        found = [i for i in schema["indexes"]
                 if i.get("name") == "uidx_customer_sales_org_account_org"]
        assert found and found[0]["unique"] is True
        assert found[0]["fields"] == ["customer_account_id", "sales_org_id"]

    def test_account_child_section(self):
        schema = _load_raw("customer_account")
        children = (schema.get("ui_view_config") or {}).get("child_sections") or []
        match = [c for c in children if c.get("child_object") == "customer_sales_org"]
        assert match, "客户档案详情未挂载 customer_sales_org"
        assert match[0]["display"] == "tab"


class TestPartyAddressDeclaration:
    """W1-C：往来单位地址（W1-R13 默认地址唯一）。"""

    def test_object_registered(self):
        mo = registry.get("party_address")
        assert mo is not None
        assert mo.table_name == "party_addresses"

    def test_parent_and_menu(self):
        schema = _load_raw("party_address")
        assert schema["parent_object"] == "party"
        assert schema["ui_view_config"]["skip_auto_menu"] is True

    def test_required_fields(self):
        schema = _load_raw("party_address")
        for field_id in ("party_id", "address_id", "role", "is_default", "status"):
            assert _field(schema, field_id)["required"] is True
        assert _field(schema, "description")["nullable"] is True

    def test_role_enum(self):
        schema = _load_raw("party_address")
        role = _field(schema, "role")
        assert [v["value"] for v in role["enum_values"]] == \
            ["sold_to", "ship_to", "bill_to"]

    def test_is_default_switch(self):
        schema = _load_raw("party_address")
        is_default = _field(schema, "is_default")
        assert is_default["type"] == "boolean"
        assert is_default["default"] is False

    def test_indexes_declared(self):
        schema = _load_raw("party_address")
        by_name = {i.get("name"): i for i in schema["indexes"]}
        triple = by_name["uidx_party_address_party_addr_role"]
        assert triple["unique"] is True
        assert triple["fields"] == ["party_id", "address_id", "role"]
        default = by_name["uidx_party_address_default"]
        assert default["unique"] is True
        assert default["type"] == "partial"
        assert "is_default" in default["condition"]

    def test_party_id_ui_face(self):
        schema = _load_raw("party_address")
        party_id = _field(schema, "party_id")
        assert party_id["value_help"]["source"]["target_bo"] == "party_archive"
        assert party_id["ui"]["relation"] == "party_archive"

    def test_party_detail_child_section(self):
        schema = _load_raw("party_archive")
        children = (schema.get("ui_view_config") or {}).get("child_sections") or []
        match = [c for c in children if c.get("child_object") == "party_address"]
        assert match, "业务伙伴详情未挂载 party_address"
        assert match[0]["display"] == "tab"

    def test_order_address_fields(self):
        schema = _load_raw("sales_order")
        for field_id in ("ship_to_address_id", "bill_to_address_id"):
            f = _field(schema, field_id)
            assert f["nullable"] is True
            assert f["value_help"]["source"]["target_bo"] == "address"
        sections = schema["ui_view_config"]["form"]["sections"]
        rendered = [c.get("fields") for s in sections for c in s.get("columns") or []]
        assert ["ship_to_address_id", "bill_to_address_id"] in rendered

    def test_order_address_relations(self):
        schema = _load_raw("sales_order")
        refs = {r["id"]: r for r in schema["relations"]}
        assert refs["sales_order_to_ship_to_address"]["target"] == "address"
        assert refs["sales_order_to_ship_to_address"]["source_field"] == \
            "ship_to_address_id"
        assert refs["sales_order_to_bill_to_address"]["target"] == "address"

    def test_address_deletion_guard(self):
        schema = _load_raw("address")
        restricted = {(r["table"], r["foreign_key"])
                      for r in schema["deletion_policy"]["restrict_on"]}
        assert ("party_addresses", "address_id") in restricted
        assert ("sales_orders", "ship_to_address_id") in restricted
        assert ("sales_orders", "bill_to_address_id") in restricted


class TestSalespersonDeclaration:
    """W1-D：销售员 + 客户销售员分配（W1-R16 主销售员唯一）。"""

    def test_objects_registered(self):
        sp = registry.get("salesperson")
        assign = registry.get("customer_salesperson_assignment")
        assert sp is not None and sp.table_name == "salespersons"
        assert assign is not None
        assert assign.table_name == "customer_salesperson_assignments"

    def test_parent_and_menu(self):
        assign = _load_raw("customer_salesperson_assignment")
        assert assign["parent_object"] == "customer_account"
        assert assign["ui_view_config"]["skip_auto_menu"] is True
        assert _load_raw("salesperson")["ui_view_config"]["skip_auto_menu"] is True

    def test_required_and_optional_fields(self):
        sp = _load_raw("salesperson")
        for field_id in ("code", "name", "status"):
            assert _field(sp, field_id)["required"] is True
        for field_id in ("party_id", "user_id", "description"):
            assert _field(sp, field_id).get("nullable") is True
        assign = _load_raw("customer_salesperson_assignment")
        for field_id in ("customer_account_id", "salesperson_id",
                         "is_primary", "status"):
            assert _field(assign, field_id)["required"] is True
        for field_id in ("sales_org_id", "valid_from", "valid_to"):
            assert _field(assign, field_id).get("nullable") is True

    def test_salesperson_status_enum(self):
        status = _field(_load_raw("salesperson"), "status")
        assert status["default"] == "active"
        assert [v["value"] for v in status["enum_values"]] == ["active", "inactive"]

    def test_assignment_indexes_declared(self):
        schema = _load_raw("customer_salesperson_assignment")
        found = {i["name"]: i for i in schema["indexes"]}
        triple = found["uidx_customer_salesperson_assign"]
        assert triple["unique"] is True
        assert triple["fields"] == ["customer_account_id", "sales_org_id",
                                    "salesperson_id"]
        primary = found["uidx_customer_salesperson_primary"]
        assert primary["unique"] is True and primary["type"] == "partial"
        assert "is_primary = 1" in primary["condition"]
        all_org = found["uidx_customer_salesperson_primary_all_org"]
        assert all_org["unique"] is True and all_org["type"] == "partial"
        assert "sales_org_id IS NULL" in all_org["condition"]

    def test_account_child_section(self):
        schema = _load_raw("customer_account")
        children = (schema.get("ui_view_config") or {}).get("child_sections") or []
        match = [c for c in children
                 if c.get("child_object") == "customer_salesperson_assignment"]
        assert match, "客户档案详情未挂载 customer_salesperson_assignment"
        assert match[0]["display"] == "tab"

    def test_order_salesperson_field(self):
        schema = _load_raw("sales_order")
        field = _field(schema, "salesperson_id")
        assert field is not None
        assert field.get("nullable") is True
        assert field["value_help"]["source"]["target_bo"] == "salesperson"
        assert field["ui"]["relation"] == "salesperson"
        form = schema["ui_view_config"]["form"]
        flat = [f for section in form["sections"]
                for col in section["columns"] for f in col["fields"]]
        assert "salesperson_id" in flat

    def test_order_relation_declared(self):
        schema = _load_raw("sales_order")
        match = [r for r in schema["relations"]
                 if r.get("id") == "sales_order_to_salesperson"]
        assert match
        assert match[0]["source_field"] == "salesperson_id"
        assert match[0]["target"] == "salesperson"

    def test_deletion_protection(self):
        schema = _load_raw("salesperson")
        restrict = schema["deletion_policy"]["restrict_on"]
        tables = {(r["table"], r["foreign_key"]) for r in restrict}
        assert ("customer_salesperson_assignments", "salesperson_id") in tables
        assert ("sales_orders", "salesperson_id") in tables


class TestTerritoryDeclaration:
    """W2-E：区域 + 销售员区域分配（R-TER-2 主区域唯一）。"""

    def test_objects_registered(self):
        ter = registry.get("territory")
        assign = registry.get("salesperson_territory_assignment")
        assert ter is not None and ter.table_name == "territories"
        assert assign is not None
        assert assign.table_name == "salesperson_territory_assignments"

    def test_parent_and_menu(self):
        assign = _load_raw("salesperson_territory_assignment")
        assert assign["parent_object"] == "salesperson"
        assert assign["ui_view_config"]["skip_auto_menu"] is True
        assert _load_raw("territory")["ui_view_config"]["skip_auto_menu"] is True

    def test_required_and_optional_fields(self):
        ter = _load_raw("territory")
        for field_id in ("code", "name", "territory_type", "status"):
            assert _field(ter, field_id)["required"] is True
        for field_id in ("parent_id", "level", "owner_org_id", "description"):
            assert _field(ter, field_id).get("nullable") is True
        assign = _load_raw("salesperson_territory_assignment")
        for field_id in ("salesperson_id", "territory_id", "is_primary"):
            assert _field(assign, field_id)["required"] is True
        for field_id in ("effective_from", "effective_to"):
            assert _field(assign, field_id).get("nullable") is True

    def test_status_enum(self):
        status = _field(_load_raw("territory"), "status")
        assert status["default"] == "active"
        assert [v["value"] for v in status["enum_values"]] == ["active", "inactive"]

    def test_display_name_is_sales_territory(self):
        # 中文名收口：区域 → 销售区域（对象标识 / 表名 / 权限码不变）
        ter = _load_raw("territory")
        assert ter["name"] == "销售区域"
        assert ter["description"].startswith("销售区域")
        assert "区域" in ter["semantics"]["aliases"]

    def test_territory_type_enum(self):
        typ = _field(_load_raw("territory"), "territory_type")
        assert typ["required"] is True
        assert typ["default"] == "geographic"
        assert [v["value"] for v in typ["enum_values"]] == [
            "geographic", "industry", "account", "channel"]

    def test_level_is_derived_not_editable(self):
        schema = _load_raw("territory")
        level = _field(schema, "level")
        assert level["ui"]["editable"] is False
        assert level["ui"]["readonly"] is True
        form_fields = []
        for section in schema["ui_view_config"]["form"]["sections"]:
            for column in section["columns"]:
                form_fields.extend(column["fields"])
        assert "level" not in form_fields, "level 不应进入录入表单"

    def test_hierarchy_and_exclude_self(self):
        parent = _field(_load_raw("territory"), "parent_id")
        assert parent["value_help"]["source"]["target_bo"] == "territory"
        assert parent["value_help"]["source"]["hierarchy"]["enabled"] is True
        assert parent["value_help"]["source"]["hierarchy"]["parent_field"] == "parent_id"
        assert parent["value_help"]["behavior"]["exclude_self"] is True
        assert parent["semantics"]["hierarchy_level"]["max_depth"] == 10

    def test_indexes_declared(self):
        ter = {i["name"]: i for i in _load_raw("territory")["indexes"]}
        assert ter["uq_territory_code"]["unique"] is True
        assert ter["uq_territory_code"]["fields"] == ["code"]
        assert "idx_territory_parent" in ter
        assert "idx_territory_owner_org" in ter
        assert "idx_territory_status" in ter

        assign = {i["name"]: i for i in
                  _load_raw("salesperson_territory_assignment")["indexes"]}
        triple = assign["uq_sta_triple"]
        assert triple["unique"] is True
        assert triple["fields"] == ["salesperson_id", "territory_id",
                                    "effective_from"]
        primary = assign["uq_sta_primary"]
        assert primary["unique"] is True and primary["type"] == "partial"
        assert "is_primary = 1" in primary["condition"]

    def test_salesperson_child_section(self):
        schema = _load_raw("salesperson")
        children = (schema.get("ui_view_config") or {}).get("child_sections") or []
        match = [c for c in children
                 if c.get("child_object") == "salesperson_territory_assignment"]
        assert match, "销售员详情未挂载 salesperson_territory_assignment"
        assert match[0]["display"] == "tab"

    def test_deletion_protection(self):
        schema = _load_raw("territory")
        tables = {(r["table"], r["foreign_key"])
                  for r in schema["deletion_policy"]["restrict_on"]}
        assert ("territories", "parent_id") in tables
        assert ("salesperson_territory_assignments", "territory_id") in tables


# =============================================================================
# 唯一性业务规则（真插数据触发索引）
# =============================================================================

class TestPartyAddressRules:

    def test_second_default_rejected(self, conn):
        """W1-R13：同一往来单位同一角色至多一条启用默认地址。"""
        seed_row(conn, "addresses", id=11, country_id=1, code="A11")
        seed_row(conn, "addresses", id=12, country_id=1, code="A12")
        seed_row(conn, "parties", id=11, code="P11")
        seed_row(conn, "party_addresses", party_id=11, address_id=11,
                 role="ship_to", is_default=1)
        with pytest.raises(sqlite3.IntegrityError):
            seed_row(conn, "party_addresses", party_id=11, address_id=12,
                     role="ship_to", is_default=1)

    def test_duplicate_triple_rejected(self, conn):
        seed_row(conn, "addresses", id=21, country_id=1, code="A21")
        seed_row(conn, "parties", id=21, code="P21")
        seed_row(conn, "party_addresses", party_id=21, address_id=21,
                 role="bill_to", is_default=0)
        with pytest.raises(sqlite3.IntegrityError):
            seed_row(conn, "party_addresses", party_id=21, address_id=21,
                     role="bill_to", is_default=0)


class TestSalespersonRules:

    def test_second_primary_rejected(self, conn):
        seed_row(conn, "salespersons", code="SP11", name="甲")
        seed_row(conn, "salespersons", code="SP12", name="乙")
        seed_row(conn, "customer_salesperson_assignments",
                 customer_account_id=1, sales_org_id=318, salesperson_id=11,
                 is_primary=1)
        with pytest.raises(sqlite3.IntegrityError):
            seed_row(conn, "customer_salesperson_assignments",
                     customer_account_id=1, sales_org_id=318, salesperson_id=12,
                     is_primary=1)

    def test_second_all_org_primary_rejected(self, conn):
        seed_row(conn, "salespersons", code="SP21", name="丙")
        seed_row(conn, "salespersons", code="SP22", name="丁")
        seed_row(conn, "customer_salesperson_assignments",
                 customer_account_id=2, sales_org_id=None, salesperson_id=21,
                 is_primary=1)
        with pytest.raises(sqlite3.IntegrityError):
            seed_row(conn, "customer_salesperson_assignments",
                     customer_account_id=2, sales_org_id=None, salesperson_id=22,
                     is_primary=1)

    def test_duplicate_triple_rejected(self, conn):
        seed_row(conn, "salespersons", code="SP31", name="戊")
        seed_row(conn, "customer_salesperson_assignments",
                 customer_account_id=3, sales_org_id=318, salesperson_id=31,
                 is_primary=0)
        with pytest.raises(sqlite3.IntegrityError):
            seed_row(conn, "customer_salesperson_assignments",
                     customer_account_id=3, sales_org_id=318, salesperson_id=31,
                     is_primary=0)


class TestTerritoryRules:

    def test_duplicate_code_rejected(self, conn):
        seed_row(conn, "territories", code="T-DUP", name="甲区")
        with pytest.raises(sqlite3.IntegrityError):
            seed_row(conn, "territories", code="T-DUP", name="乙区")

    def test_duplicate_triple_rejected(self, conn):
        seed_row(conn, "salespersons", id=31, code="SPT31", name="戊")
        seed_row(conn, "territories", id=31, code="T31", name="三一区")
        seed_row(conn, "salesperson_territory_assignments",
                 salesperson_id=31, territory_id=31,
                 effective_from="2026-10-01", is_primary=0)
        with pytest.raises(sqlite3.IntegrityError):
            seed_row(conn, "salesperson_territory_assignments",
                     salesperson_id=31, territory_id=31,
                     effective_from="2026-10-01", is_primary=0)

    def test_second_primary_rejected(self, conn):
        seed_row(conn, "salespersons", id=41, code="SPT41", name="己")
        seed_row(conn, "territories", id=41, code="T41", name="四一区")
        seed_row(conn, "territories", id=42, code="T42", name="四二区")
        seed_row(conn, "salesperson_territory_assignments",
                 salesperson_id=41, territory_id=41,
                 effective_from="2026-10-01", is_primary=1)
        with pytest.raises(sqlite3.IntegrityError):
            seed_row(conn, "salesperson_territory_assignments",
                     salesperson_id=41, territory_id=42,
                     effective_from="2026-10-01", is_primary=1)

    def test_null_effective_from_not_constrained_on_primary(self, conn):
        # SQLite 唯一索引把 NULL 视为互不相等：无生效日的主区域不互斥
        seed_row(conn, "salespersons", id=51, code="SPT51", name="庚")
        seed_row(conn, "territories", id=51, code="T51", name="五一区")
        seed_row(conn, "territories", id=52, code="T52", name="五二区")
        seed_row(conn, "salesperson_territory_assignments",
                 salesperson_id=51, territory_id=51,
                 effective_from=None, is_primary=1)
        seed_row(conn, "salesperson_territory_assignments",
                 salesperson_id=51, territory_id=52,
                 effective_from=None, is_primary=1)
        count = conn.execute(
            "SELECT COUNT(*) FROM salesperson_territory_assignments "
            "WHERE salesperson_id=51 AND is_primary=1").fetchone()[0]
        assert count == 2, "effective_from 为 NULL 时主区域不互斥, 实际 {0}".format(count)

# --- P2 PG 兼容（批 72）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.tests import test_db_support as _p2_tds
    seed = request.getfixturevalue('platform_migrated_seed')
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
