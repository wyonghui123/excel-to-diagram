# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 批229 双后端化：单据流批量映射/下游取消测试直连 SQLite 临时库，PG 下模块级 skip
# ALLOW_RAW_SQL: 批229 双后端化：既有 SQLite 专项测试保留裸 SQL/PRAGMA 断言
"""[单据流 Phase 2/S4] DOC_FLOW 批量映射 + 下游取消释放 + 事件触发验收。

合并自:
  · test_doc_flow_batch.py（映射模型 / 拆合层 / 原子性 / 边界）
  · test_doc_flow_cancel.py（下游取消 → 释放上游占用）
  · test_doc_flow_event_trigger.py（doc_flow.created 事件 → Workflow Run）

覆盖（spec 2026-09-29-doc-flow-phase2-spec.md §8 / §9.3.13 S4）:
- 规则/迁移: 新列建表 / 存量表幂等加列 / upsert 写新列且不覆盖 status /
  app.yaml 非法声明被拒
- 映射: field_map 改名生效 / 优先级链（直拷 < 改名 < 覆盖）/ 数量字段例外 /
  分单键字段自动进入头映射
- 拆合: 1:n 拆单 / n:1 合并 / 无 split_key 每行自成单 / 单表模式行为不变 /
  头字段取自首行 / 明细行 FK 指向单头
- 原子性/幂等: 组内超额 → 整批回滚 / 整批重放零新增 / 空 items 拒绝
- 错误/边界: SPLIT_KEY_FIELD_MISSING / HEAD_FK_NOT_FOUND / TARGET_LINE_BO_MISSING
- 取消: release_target_edges 同事务释放活跃 normal 边并收集 replay
- 事件: 命中起 Run / when 不命中不起 / trace_id 幂等 / 触发异常不阻断 derive

对应方案: docs/superpowers/specs/2026-09-29-doc-flow-phase2-spec.md §8、§9.3.13
"""
import contextlib
import json
from pathlib import Path

import pytest
from meta.tests import test_db_support as _b229_tds

pytestmark = pytest.mark.skipif(
    _b229_tds.current_backend() != 'sqlite',
    reason='批229: 单据流批量映射/下游取消测试直连 SQLite 临时库，PG 下模块级 skip')
import yaml

from meta.core.datasource import (
    _clear_data_source_cache_for_testing, get_data_source,
)
from meta.core.doc_flow_batch_engine import BatchDeriveResult, derive_batch
from meta.core.doc_flow_derive_engine import DocFlowDeriveError
from meta.core.doc_flow_reversal import release_target_edges
from meta.core.doc_flow_rule_store import (
    ensure_doc_flow_rule_table, get_rule, set_rule_status, upsert_rules,
)
from meta.core.doc_flow_schema import ensure_doc_flow_edge_tables
from meta.core.models import FieldType, MetaField, MetaObject, registry
from meta.core.models_annotations import SemanticAnnotation
from meta.core.schema_generator import sync_schema_from_meta
from meta.core.table_name_validator import invalidate_cache
from meta.core.task_event_schema import ensure_task_event_tables
from meta.core.task_schema import ensure_task_tables
from meta.core.workflow_store import publish_workflow
from meta.services.doc_flow_service import DocFlowService, init_doc_flow_service

# ---------------------------------------------------------------------------
# 演示 BO：订单行（源） → 交货单头 + 交货行（目标，头行两级）
# ---------------------------------------------------------------------------

SOURCE_BO = "dfb_order_line"
HEAD_BO = "dfb_delivery"
LINE_BO = "dfb_delivery_line"            # FK 走 semantics.parent_key
LINE_CONV_BO = "dfb_delivery_line_conv"  # FK 走命名约定 {头BO}_id
LINE_NOFK_BO = "dfb_delivery_line_nofk"  # 无任何 FK → HEAD_FK_NOT_FOUND

_REGISTERED_BOS = (SOURCE_BO, HEAD_BO, LINE_BO, LINE_CONV_BO, LINE_NOFK_BO)


def _field(fid, ftype, **kw):
    from meta.core.models import MetaField
    return MetaField(id=fid, name=fid, field_type=ftype, db_column=fid, **kw)


def _demo_metas():
    from meta.core.models import MetaObject

    source = MetaObject(
        id=SOURCE_BO, name="测试订单行", table_name="dfb_order_lines",
        fields=[
            _field("id", FieldType.INTEGER, required=True, unique=True),
            _field("order_no", FieldType.STRING),
            _field("line_no", FieldType.INTEGER),
            _field("ship_to", FieldType.STRING),
            _field("ship_point", FieldType.STRING),
            _field("item_name", FieldType.STRING),
            _field("alt_name", FieldType.STRING),
            _field("remark", FieldType.STRING),
            _field("quantity", FieldType.FLOAT, required=True),
            _field("unit", FieldType.STRING),
            _field("status", FieldType.STRING, default="open"),
        ],
    )
    head = MetaObject(
        id=HEAD_BO, name="测试交货单头", table_name="dfb_deliveries",
        fields=[
            _field("id", FieldType.INTEGER, required=True, unique=True),
            _field("delivery_no", FieldType.STRING),
            _field("ship_to", FieldType.STRING),
            _field("ship_point", FieldType.STRING),
            _field("remark", FieldType.STRING),
            _field("status", FieldType.STRING, default="new"),
            _field("quantity", FieldType.FLOAT),
            _field("created_at", FieldType.DATETIME),
        ],
    )
    line = MetaObject(
        id=LINE_BO, name="测试交货行", table_name="dfb_delivery_lines",
        fields=[
            _field("id", FieldType.INTEGER, required=True, unique=True),
            _field("delivery_id", FieldType.INTEGER,
                   semantics=SemanticAnnotation(parent_key=True)),
            _field("line_no", FieldType.INTEGER),
            _field("item_name", FieldType.STRING),
            _field("material_name", FieldType.STRING),
            _field("remark", FieldType.STRING),
            _field("status", FieldType.STRING, default="new"),
            _field("quantity", FieldType.FLOAT),
            _field("unit", FieldType.STRING),
            _field("created_at", FieldType.DATETIME),
        ],
    )
    line_conv = MetaObject(
        id=LINE_CONV_BO, name="测试交货行(命名约定FK)",
        table_name="dfb_delivery_lines_conv",
        fields=[
            _field("id", FieldType.INTEGER, required=True, unique=True),
            _field("dfb_delivery_id", FieldType.INTEGER),
            _field("item_name", FieldType.STRING),
            _field("quantity", FieldType.FLOAT),
        ],
    )
    line_nofk = MetaObject(
        id=LINE_NOFK_BO, name="测试交货行(无FK)",
        table_name="dfb_delivery_lines_nofk",
        fields=[
            _field("id", FieldType.INTEGER, required=True, unique=True),
            _field("item_name", FieldType.STRING),
            _field("quantity", FieldType.FLOAT),
        ],
    )
    return source, head, line, line_conv, line_nofk


@pytest.fixture(autouse=True)
def isolated_env(tmp_path, monkeypatch):
    """每个用例独立 DB 目录 + 数据源缓存 + registry 清理。"""
    monkeypatch.setenv("SQLITE_DB_DIR", str(tmp_path / "db"))
    monkeypatch.delenv("APP_DB_ROUTING", raising=False)
    monkeypatch.delenv("ENABLED_APPS", raising=False)
    _clear_data_source_cache_for_testing()
    yield
    from meta.core.models import registry
    for bo_id in _REGISTERED_BOS:
        registry._objects.pop(bo_id, None)
    _clear_data_source_cache_for_testing()


@pytest.fixture(scope="module")
def _doc_flow_templates(tmp_path_factory):
    """演示 BO 建表 + 边表 + 规则表只建一次，用例复制模板。"""
    base = tmp_path_factory.mktemp("doc_flow_batch_tpl")
    app_path, platform_path = base / "biz.db", base / "platform.db"
    from meta.core.models import registry
    from meta.core.schema_generator import sync_schema_from_meta
    from meta.core.table_name_validator import invalidate_cache

    metas = _demo_metas()
    for m in metas:
        registry.register(m)
    invalidate_cache()
    app_ds = get_data_source("sqlite", database=str(app_path))
    platform_ds = get_data_source("sqlite", database=str(platform_path))
    try:
        sync_schema_from_meta(app_ds, list(metas))
        ensure_doc_flow_edge_tables(app_ds)
        ensure_doc_flow_rule_table(platform_ds)
    finally:
        app_ds.disconnect()
        platform_ds.disconnect()
    return app_path, platform_path


@pytest.fixture
def dbs(tmp_path, _doc_flow_templates):
    """(应用业务库, 平台库) —— 从模板复制两个独立 SQLite 文件。"""
    from meta.tests.shared.db_schema import copy_sqlite_file

    app_path, platform_path = _doc_flow_templates
    biz, plat = tmp_path / "biz.db", tmp_path / "platform.db"
    copy_sqlite_file(app_path, biz)
    copy_sqlite_file(platform_path, plat)
    return (get_data_source("sqlite", database=str(biz)),
            get_data_source("sqlite", database=str(plat)))


@pytest.fixture
def ready_env(dbs):
    """复制模板后注册演示 BO，返回 (app_ds, platform_ds)。"""
    app_ds, platform_ds = dbs
    from meta.core.models import registry
    from meta.core.table_name_validator import invalidate_cache

    for m in _demo_metas():
        registry.register(m)
    invalidate_cache()
    return app_ds, platform_ds


def _make_rule(platform_ds, rule_id="dfb-rule", **overrides):
    """注册一条规则（默认 source→head 单表模式，可覆盖任意声明列）。"""
    rule = {"rule_id": rule_id, "source_bo": SOURCE_BO, "target_bo": HEAD_BO}
    rule.update(overrides)
    upsert_rules(platform_ds, [rule])
    return rule_id


def _insert_source(app_ds, row_id, quantity=10, ship_to="S1", ship_point="P1",
                   item_name="物料A", unit="PCS", order_no="SO-1",
                   line_no=1, status="open", remark=""):
    app_ds.insert("dfb_order_lines", {
        "id": row_id, "order_no": order_no, "line_no": line_no,
        "ship_to": ship_to,
        "ship_point": ship_point, "item_name": item_name, "alt_name": "",
        "remark": remark, "quantity": quantity, "unit": unit, "status": status,
    })


def _count(app_ds, table, where="", params=()):
    sql = "SELECT COUNT(*) FROM {0}".format(table)
    if where:
        sql += " WHERE " + where
    return app_ds.execute(sql, params).fetchall()[0][0]


# ---------------------------------------------------------------------------
# 规则表 4 列 + 存量迁移（T1）
# ---------------------------------------------------------------------------

_ADDED = ("field_map", "split_key", "target_line_bo", "head_fk_field")


class TestRuleSchemaPhase2:

    def test_new_columns_created(self, dbs):
        _, platform_ds = dbs
        ensure_doc_flow_rule_table(platform_ds)
        cols = {r[1] for r in platform_ds.execute(
            "PRAGMA table_info(doc_flow_rule)").fetchall()}
        assert set(_ADDED) <= cols

    def test_legacy_table_migrated_idempotently(self, dbs):
        """存量 Phase 1 旧表（无新列）→ ensure 幂等加列。"""
        _, platform_ds = dbs
        platform_ds.execute("DROP TABLE IF EXISTS doc_flow_rule")
        platform_ds.execute("""
            CREATE TABLE IF NOT EXISTS doc_flow_rule (
                rule_id TEXT PRIMARY KEY, source_bo TEXT NOT NULL,
                target_bo TEXT NOT NULL,
                source_qty_field TEXT NOT NULL DEFAULT 'quantity',
                pool TEXT NOT NULL DEFAULT 'default',
                status TEXT NOT NULL DEFAULT 'active',
                check_hook TEXT, map_hook TEXT, create_hook TEXT,
                created_at TEXT, updated_at TEXT)
        """)
        before = {r[1] for r in platform_ds.execute(
            "PRAGMA table_info(doc_flow_rule)").fetchall()}
        assert not (set(_ADDED) & before)          # 旧表确实缺列

        ensure_doc_flow_rule_table(platform_ds)
        after = {r[1] for r in platform_ds.execute(
            "PRAGMA table_info(doc_flow_rule)").fetchall()}
        assert set(_ADDED) <= after

        # 二次调用幂等（列已存在不重复 ALTER）
        ensure_doc_flow_rule_table(platform_ds)
        assert set(_ADDED) <= {r[1] for r in platform_ds.execute(
            "PRAGMA table_info(doc_flow_rule)").fetchall()}

    def test_upsert_writes_new_columns_keeps_status(self, dbs):
        _, platform_ds = dbs
        ensure_doc_flow_rule_table(platform_ds)
        upsert_rules(platform_ds, [{
            "rule_id": "r1", "source_bo": SOURCE_BO, "target_bo": HEAD_BO,
            "field_map": {"item_name": "material_name"},
            "split_key": ["ship_to"], "target_line_bo": LINE_BO,
            "head_fk_field": "delivery_id",
        }])
        rule = get_rule(platform_ds, "r1")
        assert rule["field_map"] == {"item_name": "material_name"}   # 解析为 dict
        assert rule["split_key"] == ["ship_to"]
        assert rule["target_line_bo"] == LINE_BO
        assert rule["head_fk_field"] == "delivery_id"

        set_rule_status(platform_ds, "r1", "deprecated")
        upsert_rules(platform_ds, [{
            "rule_id": "r1", "source_bo": SOURCE_BO, "target_bo": HEAD_BO,
            "split_key": ["ship_to", "ship_point"],
        }])
        rule = get_rule(platform_ds, "r1")
        assert rule["status"] == "deprecated"                       # 运行态保留
        assert rule["split_key"] == ["ship_to", "ship_point"]       # 声明字段更新
        assert rule["field_map"] == {}                              # 未声明 → 回默认

    def test_split_key_must_be_string_array(self, tmp_path):
        from meta.core.app_loader import AppManifestError
        with pytest.raises(AppManifestError, match="split_key"):
            _load_manifest_rule(tmp_path / "b", {
                "rule_id": "r1", "source_bo": "demo_sales_order",
                "target_bo": "demo_delivery", "split_key": "ship_to",
            })

    def test_field_map_must_be_mapping(self, tmp_path):
        from meta.core.app_loader import AppManifestError
        with pytest.raises(AppManifestError, match="field_map"):
            _load_manifest_rule(tmp_path / "c", {
                "rule_id": "r1", "source_bo": "demo_sales_order",
                "target_bo": "demo_delivery", "field_map": ["item_name"],
            })

    def test_valid_declaration_parsed(self, tmp_path):
        m = _load_manifest_rule(tmp_path / "d", {
            "rule_id": "r1", "source_bo": "demo_sales_order",
            "target_bo": "demo_delivery",
            "field_map": {"item_name": "material_name"},
            "split_key": ["ship_to"], "target_line_bo": "demo_line",
            "head_fk_field": "delivery_id",
            "target_qty_field": "qty_received",
            "copied_fields": ["description"],
        })
        decl = m.doc_flow_rules[0]
        assert decl.field_map == {"item_name": "material_name"}
        assert decl.split_key == ["ship_to"]
        assert decl.target_line_bo == "demo_line"
        assert decl.head_fk_field == "delivery_id"
        assert decl.target_qty_field == "qty_received"
        assert decl.copied_fields == ["description"]


# ---------------------------------------------------------------------------
# 映射模型（L3）
# ---------------------------------------------------------------------------

class TestMappingModel:

    def test_field_map_renames_line_field(self, ready_env):
        """field_map 改名：源 item_name → 明细行 material_name。"""
        app_ds, platform_ds = ready_env
        _make_rule(platform_ds, split_key=[], target_line_bo=LINE_BO,
                   field_map={"item_name": "material_name"})
        _insert_source(app_ds, 1, quantity=10, item_name="物料A")

        derive_batch(app_ds, platform_ds, "dfb-rule",
                     [{"source_id": 1, "quantity": 4}])

        row = app_ds.execute(
            "SELECT material_name, quantity"
            " FROM dfb_delivery_lines").fetchall()[0]
        assert row[0] == "物料A"          # 改名映射落到 material_name
        assert row[1] == 4               # 数量 = 本次派生量

    def test_priority_chain_override_wins(self, ready_env):
        """优先级链：同名字段直拷 < field_map 改名 < target_data 静态覆盖。"""
        app_ds, platform_ds = ready_env
        _make_rule(platform_ds, field_map={"item_name": "material_name"},
                   target_line_bo=LINE_BO, split_key=[],
                   copied_fields=["item_name"])
        _insert_source(app_ds, 1, quantity=10, item_name="物料A")

        # 明细行同时存在同名 item_name 与改名目标 material_name：
        # 直拷写 item_name，改名覆盖 material_name（两者并存，互不干扰）
        derive_batch(app_ds, platform_ds, "dfb-rule",
                     [{"source_id": 1, "quantity": 4}])
        row = app_ds.execute(
            "SELECT item_name, material_name FROM dfb_delivery_lines"
        ).fetchall()[0]
        assert row == ("物料A", "物料A")

        # 静态覆盖（单表模式 head_overrides 即 target_data）压过改名
        _make_rule(platform_ds, "dfb-flat-rule",
                   field_map={"item_name": "remark"})
        _insert_source(app_ds, 2, quantity=10, item_name="物料B")
        derive_batch(app_ds, platform_ds, "dfb-flat-rule",
                     [{"source_id": 2, "quantity": 3}],
                     head_overrides={"remark": "覆盖值"})
        hrow = app_ds.execute(
            "SELECT remark FROM dfb_deliveries ORDER BY id DESC LIMIT 1"
        ).fetchall()[0]
        assert hrow[0] == "覆盖值"

    def test_split_key_fields_auto_enter_head(self, ready_env):
        """分单键字段自动进入头映射（无需在 field_map 重复声明）。"""
        app_ds, platform_ds = ready_env
        _make_rule(platform_ds, split_key=["ship_to", "ship_point"],
                   target_line_bo=LINE_BO)
        _insert_source(app_ds, 1, quantity=10, ship_to="上海", ship_point="浦东")

        derive_batch(app_ds, platform_ds, "dfb-rule",
                     [{"source_id": 1, "quantity": 4}])

        head = app_ds.execute(
            "SELECT ship_to, ship_point, created_at FROM dfb_deliveries"
        ).fetchall()[0]
        assert head[0] == "上海" and head[1] == "浦东" and head[2]

    def test_target_quantity_not_same_name_copied(self, ready_env):
        """Phase 1 裁定回归：目标行数量字段不参与同名直拷。"""
        app_ds, platform_ds = ready_env
        _make_rule(platform_ds)
        _insert_source(app_ds, 1, quantity=10)
        derive_batch(app_ds, platform_ds, "dfb-rule",
                     [{"source_id": 1, "quantity": 4}],
                     head_overrides={"delivery_no": "DN-1"})
        assert app_ds.execute(
            "SELECT quantity FROM dfb_deliveries").fetchall()[0][0] == 4

    def test_status_and_remark_never_copied(self, ready_env):
        """status / remark 属下游对象自身状态，不继承上游。"""
        app_ds, platform_ds = ready_env
        _make_rule(platform_ds, target_line_bo=LINE_BO, split_key=[])
        _insert_source(app_ds, 1, quantity=10, status="closed",
                       remark="上游备注")

        derive_batch(app_ds, platform_ds, "dfb-rule",
                     [{"source_id": 1, "quantity": 4}])

        head = app_ds.execute(
            "SELECT status, remark FROM dfb_deliveries").fetchall()[0]
        assert head[0] == "new"          # 下游初始态
        assert head[1] in (None, "")
        line = app_ds.execute(
            "SELECT status, remark FROM dfb_delivery_lines").fetchall()[0]
        assert line[0] == "new"
        assert line[1] in (None, "")


# ---------------------------------------------------------------------------
# 拆合层（L4）
# ---------------------------------------------------------------------------

class TestSplitMerge:

    def test_split_one_to_many(self, ready_env):
        """1:n 拆单：2 个不同分单键 → 2 张单头，各带正确明细与边。"""
        app_ds, platform_ds = ready_env
        _make_rule(platform_ds, split_key=["ship_to"], target_line_bo=LINE_BO)
        _insert_source(app_ds, 1, quantity=10, ship_to="上海")
        _insert_source(app_ds, 2, quantity=10, ship_to="北京")
        _insert_source(app_ds, 3, quantity=10, ship_to="上海")

        result = derive_batch(app_ds, platform_ds, "dfb-rule", [
            {"source_id": 1, "quantity": 4},
            {"source_id": 2, "quantity": 5},
            {"source_id": 3, "quantity": 6},
        ])

        assert isinstance(result, BatchDeriveResult)
        assert len(result.heads) == 2
        assert result.total_edges == 3 and result.skipped_replays == 0
        assert _count(app_ds, "dfb_deliveries") == 2
        assert _count(app_ds, "dfb_delivery_lines") == 3

        # 上海组 = 行 1 + 行 3（合并同组），北京组 = 行 2
        by_head = {}
        for hid, qty in app_ds.execute(
                "SELECT delivery_id, quantity FROM dfb_delivery_lines").fetchall():
            by_head.setdefault(hid, []).append(qty)
        assert sorted(sorted(v) for v in by_head.values()) == [[4.0, 6.0], [5.0]]

    def test_merge_many_to_one(self, ready_env):
        """n:1 合并：同一分单键 → 1 张单头 + 3 明细行 + 3 边。"""
        app_ds, platform_ds = ready_env
        _make_rule(platform_ds, split_key=["ship_to"], target_line_bo=LINE_BO)
        for rid in (1, 2, 3):
            _insert_source(app_ds, rid, quantity=10, ship_to="上海")

        result = derive_batch(app_ds, platform_ds, "dfb-rule", [
            {"source_id": 1, "quantity": 2},
            {"source_id": 2, "quantity": 3},
            {"source_id": 3, "quantity": 4},
        ])

        assert len(result.heads) == 1
        assert _count(app_ds, "dfb_deliveries") == 1
        assert _count(app_ds, "dfb_delivery_lines") == 3
        assert _count(app_ds, "doc_flow_edges") == 3
        # 行号不继承上游，目标行从 max+1 重新编号
        line_nos = {r[0] for r in app_ds.execute(
            "SELECT line_no FROM dfb_delivery_lines").fetchall()}
        assert line_nos == {1, 2, 3}

    def test_no_split_key_each_row_own_head(self, ready_env):
        """无 split_key → 每行自成一组（各建一张单头）。"""
        app_ds, platform_ds = ready_env
        _make_rule(platform_ds, target_line_bo=LINE_BO)
        for rid in (1, 2, 3):
            _insert_source(app_ds, rid, quantity=10, ship_to="上海")

        result = derive_batch(app_ds, platform_ds, "dfb-rule", [
            {"source_id": 1, "quantity": 2},
            {"source_id": 2, "quantity": 3},
            {"source_id": 3, "quantity": 4},
        ])
        assert len(result.heads) == 3
        assert _count(app_ds, "dfb_deliveries") == 3

    def test_flat_mode_behaviour_unchanged(self, ready_env):
        """单表模式（target_line_bo 空）：逐项建目标行，不涉及明细行表。"""
        app_ds, platform_ds = ready_env
        _make_rule(platform_ds)
        _insert_source(app_ds, 1, quantity=10)
        _insert_source(app_ds, 2, quantity=10)

        result = derive_batch(app_ds, platform_ds, "dfb-rule", [
            {"source_id": 1, "quantity": 4},
            {"source_id": 2, "quantity": 5},
        ], head_overrides={"delivery_no": "DN-1"})

        assert result.total_edges == 2
        assert _count(app_ds, "dfb_deliveries") == 2       # 两行（Phase 1 行为）
        assert _count(app_ds, "dfb_delivery_lines") == 0

    def test_head_from_first_row_and_line_fk(self, ready_env):
        """头字段取自组内首行；明细行 FK 正确指向单头。"""
        app_ds, platform_ds = ready_env
        _make_rule(platform_ds, split_key=["ship_to"], target_line_bo=LINE_BO)
        _insert_source(app_ds, 1, quantity=10, ship_to="上海", ship_point="浦东")
        _insert_source(app_ds, 2, quantity=10, ship_to="上海", ship_point="浦东")

        result = derive_batch(app_ds, platform_ds, "dfb-rule", [
            {"source_id": 1, "quantity": 2},
            {"source_id": 2, "quantity": 3},
        ])

        head_id = result.heads[0]
        assert app_ds.execute(
            "SELECT ship_to FROM dfb_deliveries WHERE id=?",
            (head_id,)).fetchall()[0][0] == "上海"
        fks = {r[0] for r in app_ds.execute(
            "SELECT delivery_id FROM dfb_delivery_lines").fetchall()}
        assert fks == {head_id}

        # 边：target_bo = 单头，target_id = 单头 ID，target_item = 明细行 ID
        edges = app_ds.execute(
            "SELECT target_bo, target_id, target_item FROM doc_flow_edges"
        ).fetchall()
        assert {e[0] for e in edges} == {HEAD_BO}
        assert {e[1] for e in edges} == {str(head_id)}
        assert {e[2] for e in edges} == {
            str(r[0]) for r in app_ds.execute(
                "SELECT id FROM dfb_delivery_lines").fetchall()}

    def test_naming_convention_fk(self, ready_env):
        """裁定 C 第 ③ 级：命名约定 {头BO}_id 可解析外键。"""
        app_ds, platform_ds = ready_env
        _make_rule(platform_ds, split_key=[], target_line_bo=LINE_CONV_BO)
        _insert_source(app_ds, 1, quantity=10)

        result = derive_batch(app_ds, platform_ds, "dfb-rule",
                              [{"source_id": 1, "quantity": 4}])
        assert _count(app_ds, "dfb_delivery_lines_conv") == 1
        assert app_ds.execute(
            "SELECT dfb_delivery_id FROM dfb_delivery_lines_conv"
        ).fetchall()[0][0] == result.heads[0]


# ---------------------------------------------------------------------------
# 原子性 / 幂等 / 边界
# ---------------------------------------------------------------------------

class TestAtomicityAndIdempotency:

    def test_over_derive_rolls_back_whole_batch(self, ready_env):
        """组内某行超额 → 整批回滚（单头/明细行/边全不留）。"""
        app_ds, platform_ds = ready_env
        _make_rule(platform_ds, split_key=["ship_to"], target_line_bo=LINE_BO)
        _insert_source(app_ds, 1, quantity=10, ship_to="上海")
        _insert_source(app_ds, 2, quantity=5, ship_to="上海")

        with pytest.raises(DocFlowDeriveError) as exc:
            derive_batch(app_ds, platform_ds, "dfb-rule", [
                {"source_id": 1, "quantity": 6},
                {"source_id": 2, "quantity": 8},   # 8 > 源行数量 5 → 超额
            ])
        assert exc.value.code == "OVER_DERIVE"

        assert _count(app_ds, "dfb_deliveries") == 0
        assert _count(app_ds, "dfb_delivery_lines") == 0
        assert _count(app_ds, "doc_flow_edges") == 0

    def test_same_source_same_head_is_replay(self, ready_env):
        """头行模式幂等：同源行 + 同单头 + 同规则 → 第二次即重放（不累计）。"""
        app_ds, platform_ds = ready_env
        _make_rule(platform_ds, split_key=["ship_to"], target_line_bo=LINE_BO)
        _insert_source(app_ds, 1, quantity=10, ship_to="上海")

        result = derive_batch(app_ds, platform_ds, "dfb-rule", [
            {"source_id": 1, "quantity": 6},
            {"source_id": 1, "quantity": 6},   # 同源同行同头 → 重放
        ])
        assert result.total_edges == 1 and result.skipped_replays == 1
        assert _count(app_ds, "doc_flow_edges") == 1

    def test_same_source_same_head_different_qty_rejected(self, ready_env):
        """头行模式不允许同单多行：同源行 + 同单头但数量不同 → 显式错误码。

        spec §14.4 硬约束 2：头行模式是「一源行 = 一目标行」，
        追加第二行必须显式拒绝，不能静默重放吞掉数量。
        """
        app_ds, platform_ds = ready_env
        _make_rule(platform_ds, split_key=["ship_to"], target_line_bo=LINE_BO)
        _insert_source(app_ds, 1, quantity=10, ship_to="上海")

        derive_batch(app_ds, platform_ds, "dfb-rule",
                     [{"source_id": 1, "quantity": 6}])
        assert _count(app_ds, "doc_flow_edges") == 1
        assert _count(app_ds, "dfb_delivery_lines") == 1
        head_id = app_ds.execute("SELECT id FROM dfb_deliveries").fetchall()[0][0]

        with pytest.raises(DocFlowDeriveError) as exc:
            derive_batch(app_ds, platform_ds, "dfb-rule",
                         [{"source_id": 1, "quantity": 4}],
                         head_overrides={"id": head_id})
        assert exc.value.code == "HEAD_LINE_MULTI_NOT_SUPPORTED"

        # 拒绝后：既无新边，也无新明细行/单头
        assert _count(app_ds, "doc_flow_edges") == 1
        assert _count(app_ds, "dfb_delivery_lines") == 1
        assert _count(app_ds, "dfb_deliveries") == 1

    def test_default_quantity_is_open_qty(self, ready_env):
        """quantity 缺省 = 源行未结量（源数量 − 同池已消耗）。"""
        app_ds, platform_ds = ready_env
        _make_rule(platform_ds, split_key=["ship_to"], target_line_bo=LINE_BO)
        _insert_source(app_ds, 1, quantity=10, ship_to="上海")
        _insert_source(app_ds, 2, quantity=8, ship_to="上海")

        result = derive_batch(app_ds, platform_ds, "dfb-rule", [
            {"source_id": 1}, {"source_id": 2},
        ])
        assert result.total_edges == 2
        assert _count(app_ds, "doc_flow_edges") == 2
        assert sorted(r[0] for r in app_ds.execute(
            "SELECT quantity FROM doc_flow_edges").fetchall()) == [8.0, 10.0]

    def test_batch_replay_zero_new(self, ready_env):
        """整批重放（attach 既有单头）→ 零新增 + skipped_replays 计数。"""
        app_ds, platform_ds = ready_env
        _make_rule(platform_ds, split_key=["ship_to"], target_line_bo=LINE_BO)
        _insert_source(app_ds, 1, quantity=10, ship_to="上海")
        _insert_source(app_ds, 2, quantity=10, ship_to="上海")

        first = derive_batch(app_ds, platform_ds, "dfb-rule", [
            {"source_id": 1, "quantity": 3},
            {"source_id": 2, "quantity": 4},
        ])
        assert first.total_edges == 2 and first.skipped_replays == 0
        head_id = first.heads[0]

        replay = derive_batch(
            app_ds, platform_ds, "dfb-rule",
            [{"source_id": 1, "quantity": 3}, {"source_id": 2, "quantity": 4}],
            head_overrides={"id": head_id},
        )
        assert replay.total_edges == 0
        assert replay.skipped_replays == 2
        assert replay.heads == [head_id]
        # 零新增：单头 1、明细行 2、边 2（未翻倍）
        assert _count(app_ds, "dfb_deliveries") == 1
        assert _count(app_ds, "dfb_delivery_lines") == 2
        assert _count(app_ds, "doc_flow_edges") == 2

    def test_attach_unknown_head_rejected(self, ready_env):
        app_ds, platform_ds = ready_env
        _make_rule(platform_ds, split_key=[], target_line_bo=LINE_BO)
        _insert_source(app_ds, 1, quantity=10)
        with pytest.raises(DocFlowDeriveError) as exc:
            derive_batch(app_ds, platform_ds, "dfb-rule",
                         [{"source_id": 1, "quantity": 1}],
                         head_overrides={"id": 9999})
        assert exc.value.code == "TARGET_ROW_NOT_FOUND"

    def test_empty_items_rejected(self, ready_env):
        app_ds, platform_ds = ready_env
        _make_rule(platform_ds, target_line_bo=LINE_BO)
        with pytest.raises(DocFlowDeriveError) as exc:
            derive_batch(app_ds, platform_ds, "dfb-rule", [])
        assert exc.value.code == "BATCH_EMPTY"

    def test_rule_not_found(self, ready_env):
        app_ds, platform_ds = ready_env
        with pytest.raises(DocFlowDeriveError) as exc:
            derive_batch(app_ds, platform_ds, "no-such-rule",
                         [{"source_id": 1, "quantity": 1}])
        assert exc.value.code == "RULE_NOT_FOUND"

    def test_deprecated_rule_rejected(self, ready_env):
        app_ds, platform_ds = ready_env
        _make_rule(platform_ds, target_line_bo=LINE_BO)
        set_rule_status(platform_ds, "dfb-rule", "deprecated")
        with pytest.raises(DocFlowDeriveError) as exc:
            derive_batch(app_ds, platform_ds, "dfb-rule",
                         [{"source_id": 1, "quantity": 1}])
        assert exc.value.code == "RULE_DEPRECATED"

    def test_source_row_not_found(self, ready_env):
        app_ds, platform_ds = ready_env
        _make_rule(platform_ds, split_key=["ship_to"], target_line_bo=LINE_BO)
        with pytest.raises(DocFlowDeriveError) as exc:
            derive_batch(app_ds, platform_ds, "dfb-rule",
                         [{"source_id": 999, "quantity": 1}])
        assert exc.value.code == "SOURCE_ROW_NOT_FOUND"


class TestErrorsAndBoundaries:

    def test_split_key_field_missing(self, ready_env):
        app_ds, platform_ds = ready_env
        _make_rule(platform_ds, split_key=["no_such_field"],
                   target_line_bo=LINE_BO)
        _insert_source(app_ds, 1, quantity=10)
        with pytest.raises(DocFlowDeriveError) as exc:
            derive_batch(app_ds, platform_ds, "dfb-rule",
                         [{"source_id": 1, "quantity": 1}])
        assert exc.value.code == "SPLIT_KEY_FIELD_MISSING"

    def test_head_fk_not_found(self, ready_env):
        app_ds, platform_ds = ready_env
        _make_rule(platform_ds, split_key=[], target_line_bo=LINE_NOFK_BO)
        _insert_source(app_ds, 1, quantity=10)
        with pytest.raises(DocFlowDeriveError) as exc:
            derive_batch(app_ds, platform_ds, "dfb-rule",
                         [{"source_id": 1, "quantity": 1}])
        assert exc.value.code == "HEAD_FK_NOT_FOUND"

    def test_declared_head_fk_wins(self, ready_env):
        """裁定 C 第 ① 级：规则显式声明 head_fk_field 优先。"""
        app_ds, platform_ds = ready_env
        _make_rule(platform_ds, split_key=[], target_line_bo=LINE_BO,
                   head_fk_field="delivery_id")
        _insert_source(app_ds, 1, quantity=10)
        result = derive_batch(app_ds, platform_ds, "dfb-rule",
                              [{"source_id": 1, "quantity": 2}])
        assert app_ds.execute(
            "SELECT delivery_id FROM dfb_delivery_lines").fetchall()[0][0] \
            == result.heads[0]

    def test_target_line_bo_missing(self, ready_env):
        app_ds, platform_ds = ready_env
        _make_rule(platform_ds, split_key=[], target_line_bo="no_such_bo")
        _insert_source(app_ds, 1, quantity=10)
        with pytest.raises(DocFlowDeriveError) as exc:
            derive_batch(app_ds, platform_ds, "dfb-rule",
                         [{"source_id": 1, "quantity": 1}])
        assert exc.value.code == "TARGET_LINE_BO_MISSING"


# ---------------------------------------------------------------------------
# app.yaml 声明解析辅助
# ---------------------------------------------------------------------------

def _write_manifest(app_dir: Path, rule: dict) -> Path:
    app_dir.mkdir(parents=True, exist_ok=True)
    (app_dir / "schemas").mkdir(exist_ok=True)
    manifest = {
        "app": {
            "id": "demoapp", "name": "演示应用", "version": "1.0.0",
            "schemas": ["schemas/demo_sales_order.yaml",
                        "schemas/demo_delivery.yaml"],
            "blueprints": [], "components": [],
            "doc_flow": {"enabled": True, "rules": [rule]},
        }
    }
    (app_dir / "app.yaml").write_text(
        yaml.safe_dump(manifest, allow_unicode=True), encoding="utf-8")
    for name, bo in (("demo_sales_order", "demo_sales_orders"),
                     ("demo_delivery", "demo_deliveries")):
        (app_dir / "schemas" / f"{name}.yaml").write_text(
            yaml.safe_dump({
                "id": name, "name": name, "table_name": bo,
                "fields": [
                    {"id": "id", "name": "ID", "type": "integer",
                     "db_column": "id", "required": True, "unique": True},
                ],
            }, allow_unicode=True), encoding="utf-8")
    return app_dir


def _load_manifest_rule(tmp_path: Path, rule: dict):
    """写一份 app.yaml 并解析；非法声明会抛 AppManifestError。"""
    from meta.core.app_loader import load_manifest
    # 目录名必须与 app.id 一致（app_loader 启动期校验）
    (tmp_path / "demoapp").mkdir(parents=True, exist_ok=True)
    app_dir = _write_manifest(tmp_path / "demoapp", rule)
    return load_manifest(app_dir)


# ---------------------------------------------------------------------------
# 下游取消 → 释放上游占用（cancel / release_target_edges）
# ---------------------------------------------------------------------------

class _Cursor:
    def __init__(self, rows=None, rowcount=0):
        self._rows = rows or []
        self.rowcount = rowcount

    def fetchall(self):
        return self._rows


class _ReversalResult:
    def __init__(self, replay=False):
        self.replay = replay


class FakeDS:
    def __init__(self, edge_rows=None, line_rows=None):
        self._edge_rows = edge_rows or []
        self._line_rows = line_rows or []
        self.sql = []
        self.transactions = 0

    def execute(self, sql, params=()):
        self.sql.append(('execute', sql, tuple(params)))
        # 状态迁移走 apply_state 的 CAS UPDATE，假库需给出受影响行数语义
        updated = str(sql).lstrip().upper().startswith('UPDATE')
        return _Cursor(self._edge_rows, rowcount=1 if updated else 0)

    def query(self, sql, params=()):
        self.sql.append(('query', sql, tuple(params)))
        return self._line_rows

    @contextlib.contextmanager
    def transaction(self):
        self.transactions += 1
        yield


def test_release_requires_target_bo_and_ids():
    assert release_target_edges(FakeDS(), '', ['1']) == {'released': [], 'replay': []}
    assert release_target_edges(FakeDS(), 'shipment_line', []) == \
        {'released': [], 'replay': []}


def test_release_queries_active_normal_edges(monkeypatch):
    calls = []

    def fake_reverse(ds, edge_id, **kwargs):
        calls.append((edge_id, kwargs))
        return _ReversalResult(replay=False)

    monkeypatch.setattr('meta.core.doc_flow_reversal.reverse_edge', fake_reverse)
    ds = FakeDS(edge_rows=[{'id': 'e1'}, {'id': 'e2'}])
    result = release_target_edges(ds, 'shipment_line', [11, 12],
                                  reversed_by='shipment_service.cancel')
    assert result['released'] == ['e1', 'e2']
    assert result['replay'] == []
    assert [call[0] for call in calls] == ['e1', 'e2']
    sql = ds.sql[0][1]
    assert "target_bo" in sql and "status='active'" in sql \
        and "quantity_sign='normal'" in sql


def test_release_collects_replay(monkeypatch):
    monkeypatch.setattr(
        'meta.core.doc_flow_reversal.reverse_edge',
        lambda ds, edge_id, **kw: _ReversalResult(replay=True))
    ds = FakeDS(edge_rows=[{'id': 'e1'}])
    result = release_target_edges(ds, 'receipt_line', [1], reversed_by='test')
    assert result == {'released': [], 'replay': ['e1']}


def test_release_runs_in_one_transaction(monkeypatch):
    monkeypatch.setattr(
        'meta.core.doc_flow_reversal.reverse_edge',
        lambda ds, edge_id, **kw: _ReversalResult(replay=False))
    ds = FakeDS()
    release_target_edges(ds, 'receipt_line', [1], reversed_by='test')
    assert ds.transactions == 1


def test_shipment_cancel_releases_lines(monkeypatch):
    released = []
    monkeypatch.setattr(
        'meta.services.shipment_service.release_target_edges',
        lambda ds, bo, ids, **kw: released.append((bo, list(ids))))
    from meta.services.shipment_service import ShipmentService

    service = ShipmentService(data_source=FakeDS(line_rows=[{'id': 11}, {'id': 12}]))
    monkeypatch.setattr(service, '_require_header',
                        lambda _id: {'id': _id, 'status': 'draft'})
    # FakeDS 无 deliveries 物理表/里程碑 UPDATE 行数语义，走旧库兼容分支；
    # 本用例只锁"取消后释放上游边"这一接缝
    monkeypatch.setattr(service, '_unified', lambda: False)
    service.cancel(7)
    assert released == [('shipment_line', [11, 12])]


# ---------------------------------------------------------------------------
# S4 接缝：`doc_flow.created` 事件 → Workflow Run（event_trigger）
#
# 覆盖 spec §9.3.13 S4:
# - 事件命中：payload 成为 Run inputs，`doc_ref` 取自 `target_id`
# - when 不命中：不起 Run
# - 幂等：同一 trace_id 重复事件不重复起 Run
# - 触发异常不阻断 derive（业务事务已提交）
# ---------------------------------------------------------------------------

EVT_SOURCE_BO = "df_evt_sales_line"
EVT_TARGET_BO = "df_evt_delivery"
EVT_RULE_ID = "df-evt-sales-to-delivery-v1"
WORKFLOW_KEY = "wf-doc-flow-created"
_EVT_REGISTERED_BOS = (EVT_SOURCE_BO, EVT_TARGET_BO)


def _evt_field(fid, ftype, **kw):
    return MetaField(id=fid, name=fid, field_type=ftype, db_column=fid, **kw)


def _metas():
    source = MetaObject(
        id=EVT_SOURCE_BO, name="事件触发测试销售行", table_name="df_evt_sales_lines",
        fields=[
            _evt_field("id", FieldType.INTEGER, required=True, unique=True),
            _evt_field("order_no", FieldType.STRING, required=True),
            _evt_field("item_name", FieldType.STRING),
            _evt_field("quantity", FieldType.FLOAT, required=True),
            _evt_field("unit", FieldType.STRING),
            _evt_field("status", FieldType.STRING, default="open"),
        ],
    )
    target = MetaObject(
        id=EVT_TARGET_BO, name="事件触发测试交货单", table_name="df_evt_deliveries",
        fields=[
            _evt_field("id", FieldType.INTEGER, required=True, unique=True),
            _evt_field("delivery_no", FieldType.STRING),
            _evt_field("item_name", FieldType.STRING),
            _evt_field("quantity", FieldType.FLOAT, required=True),
            _evt_field("unit", FieldType.STRING),
            _evt_field("created_at", FieldType.DATETIME),
        ],
    )
    return source, target


@pytest.fixture(autouse=True)
def evt_isolated_env(tmp_path, monkeypatch):
    monkeypatch.setenv("SQLITE_DB_DIR", str(tmp_path / "db"))
    monkeypatch.delenv("APP_DB_ROUTING", raising=False)
    monkeypatch.delenv("ENABLED_APPS", raising=False)
    _clear_data_source_cache_for_testing()
    yield
    for bo_id in _EVT_REGISTERED_BOS:
        registry._objects.pop(bo_id, None)
    _clear_data_source_cache_for_testing()


@pytest.fixture()
def env(tmp_path):
    app_ds = get_data_source("sqlite", database=str(tmp_path / "biz.db"))
    platform_ds = get_data_source("sqlite", database=str(tmp_path / "platform.db"))
    source, target = _metas()
    registry.register(source)
    registry.register(target)
    invalidate_cache()
    sync_schema_from_meta(app_ds, [source, target])
    ensure_doc_flow_edge_tables(app_ds)
    ensure_doc_flow_rule_table(platform_ds)
    with platform_ds.transaction():
        ensure_task_tables(platform_ds)
        ensure_task_event_tables(platform_ds)
    upsert_rules(platform_ds, [
        {"rule_id": EVT_RULE_ID, "source_bo": EVT_SOURCE_BO,
         "target_bo": EVT_TARGET_BO},
    ])
    app_ds.insert("df_evt_sales_lines", {
        "id": 1, "order_no": "SO-EVT-1", "item_name": "物料A",
        "quantity": 100.0, "unit": "PCS", "status": "open",
    })
    init_doc_flow_service(DocFlowService(app_ds, platform_ds))
    return app_ds, platform_ds


def _publish(platform_ds, when="target_bo == 'df_evt_delivery'"):
    return publish_workflow(
        platform_ds, workflow_key=WORKFLOW_KEY, name="单据流触发",
        nodes=[{"node_id": "n1", "title": "处理下游单据",
                "executor_type": "human", "step_number": 1}],
        trigger_kind="event",
        trigger_expr=json.dumps({
            "event": "doc_flow.created", "when": when, "doc_ref": "target_id",
        }),
    )


def _derive(trace_id, quantity=10.0):
    from meta.services.doc_flow_service import get_doc_flow_service
    return get_doc_flow_service().derive(
        {"rule_id": EVT_RULE_ID,
         "sources": [{"source_id": 1, "quantity": quantity}],
         "target": {"mode": "create", "data": {"delivery_no": "DN-EVT"}}},
        derived_by="tester", trace_id=trace_id)


def _runs(platform_ds):
    rows = platform_ds.execute(
        "SELECT id, trigger_kind, inputs, meta, idempotency_key"
        " FROM workflow_runs ORDER BY created_at").fetchall()
    return [{"run_id": row[0], "trigger_kind": row[1],
             "inputs": json.loads(row[2]) if row[2] else None,
             "meta": json.loads(row[3]) if row[3] else {},
             "idempotency_key": row[4]} for row in rows]


class TestDocFlowCreatedTrigger:

    def test_event_starts_run_with_inputs_and_doc_ref(self, env):
        _, platform_ds = env
        _publish(platform_ds)

        view = _derive("trace-evt-1")

        runs = _runs(platform_ds)
        assert len(runs) == 1
        run = runs[0]
        assert run["trigger_kind"] == "event"
        assert run["inputs"]["rule_id"] == EVT_RULE_ID
        assert run["inputs"]["source_bo"] == EVT_SOURCE_BO
        assert run["inputs"]["target_bo"] == EVT_TARGET_BO
        assert run["inputs"]["target_id"] == view["target"]["ids"][0]
        assert run["inputs"]["row_count"] == 1
        assert run["inputs"]["trace_id"] == "trace-evt-1"
        assert run["meta"]["doc_ref"] == str(view["target"]["ids"][0])
        assert run["idempotency_key"] == (
            "doc_flow.created:trace-evt-1:{0}".format(WORKFLOW_KEY))

    def test_when_not_matched_starts_nothing(self, env):
        _, platform_ds = env
        _publish(platform_ds, when="target_bo == 'other_bo'")

        _derive("trace-evt-2")

        assert _runs(platform_ds) == []

    def test_duplicate_event_does_not_start_second_run(self, env):
        _, platform_ds = env
        _publish(platform_ds)

        _derive("trace-evt-3", quantity=10.0)
        _derive("trace-evt-3", quantity=10.0)

        runs = _runs(platform_ds)
        assert len(runs) == 1
        assert runs[0]["inputs"]["trace_id"] == "trace-evt-3"

    def test_trigger_failure_does_not_block_derive(self, env, monkeypatch):
        from meta.core import workflow_trigger

        _, platform_ds = env
        _publish(platform_ds)

        def boom(*args, **kwargs):
            raise RuntimeError("trigger down")

        monkeypatch.setattr(workflow_trigger, "start_runs_for_event", boom)

        view = _derive("trace-evt-4")
        assert len(view["created"]) == 1
        assert _runs(platform_ds) == []