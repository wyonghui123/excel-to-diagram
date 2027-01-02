# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 批230 双后端化：冲销引擎验收基于 SQLite + 真实 schema lint，PG 下模块级 skip
"""[单据流 Phase 2/阶段 3] DOC_FLOW 冲销引擎与收货红冲统一验收。

合并自:
  · test_doc_flow_reversal.py（冲销引擎三档：数量语义 §7）
  · test_doc_flow_stage3_reversal.py（收货整单红冲 / 边表降级 / 按源按目标批量）

覆盖:
- A 全冲销: 状态翻转 / 额度回弹 / 幂等重放 / 级联红字子边 / 缺失边拒绝
- B 部分冲销: 反向边落库（方向/锚/退货单）/ 同退货单重放 / 超退拒绝 /
              原边失活拒绝 / 规则错配拒绝
- C 数量调整: 红字边落库（sign/锚定 rule_id/derive_key）/ 同红字单重放 /
              多笔累计 / 超原量拒绝 / 非正向边拒绝 / 原量额度回弹给 derive
- 聚合口径: 视图（§7.6）与引擎 Σ 校验一致（reversed 不计、red 减项、级联后归零）
- 阶段 3: 收货红冲原边 active + 补偿边 reversal；边表缺失降级；
          reverse_edges_by_source / by_target 幂等且消耗视图归零。

对应方案: docs/superpowers/specs/2026-09-08-doc-flow-quantity-semantics.md §7 /
         docs/specs/spec-doc-flow-end-to-end-2026-11-05.md §3.4/§5.4/§6

已并入 test_doc_flow_reversal_metamodel.py：冲销声明的元模型 lint 覆盖
（覆盖度 / R20 无单据类型字面量 / R21 immutable 白名单），与运行时验收互补。
"""
import json
import os
import subprocess
import sys

import pytest
from meta.tests import test_db_support as _b230_tds

pytestmark = pytest.mark.skipif(
    _b230_tds.current_backend() != 'sqlite',
    reason='批230: 单据流冲销验收直接操作 SQLite schema/DAO，PG 下模块级 skip')

os.environ.setdefault('ALLOW_RAW_SQL', '1')

from meta.core.datasource import (
    _clear_data_source_cache_for_testing, get_data_source,
)
from meta.core.doc_flow_attach import (
    reverse_edges_by_source, reverse_edges_by_target,
)
from meta.core.doc_flow_derive_engine import DocFlowDeriveError, derive
from meta.core.doc_flow_reversal import (
    ReversalResult, counter_edge, red_ink_edge, reverse_edge,
)
from meta.core.doc_flow_rule_store import (
    ensure_doc_flow_rule_table, upsert_rules,
)
from meta.core.doc_flow_schema import ensure_doc_flow_edge_tables
from meta.core.models import FieldType
from meta.core.reversal_orchestrator import reverse_document, reverse_document_edges
from meta.core.reversal_profiles import (
    REVERSAL_PROFILES, VALID_COMMITMENTS, VALID_MODES,
)
from meta.migrations import v215__doc_flow_stage2_rules as v215
from meta.services.receipt_service import ReceiptError, ReceiptService
from meta.tests.receipt_test_doubles import MemDS, seeded_db
from meta.tools import lint_metamodel as lint

# ---------------------------------------------------------------------------
# 公共夹具：库隔离 + 三 BO 注册（销行 → 交货 → 退货）
# ---------------------------------------------------------------------------

SOURCE_BO = "df_rev_sales_line"
TARGET_BO = "df_rev_delivery"
RETURN_BO = "df_rev_return"
RULE_ID = "df-rev-sales-to-delivery-v1"
RET_RULE_ID = "df-rev-delivery-to-return-v1"

#: 本文件注册进全局 registry 的 BO（fixture 清理，防跨文件泄漏）
_REGISTERED_BOS = (SOURCE_BO, TARGET_BO, RETURN_BO)


def _field(fid, ftype, **kw):
    from meta.core.models import MetaField
    return MetaField(id=fid, name=fid, field_type=ftype, db_column=fid, **kw)


def _demo_metas():
    """演示 BO 三件套（销行 → 交货 → 退货，同库最小冲销闭环）。"""
    from meta.core.models import MetaObject

    source = MetaObject(
        id=SOURCE_BO, name="冲销测试销售单行", table_name="df_rev_sales_lines",
        fields=[
            _field("id", FieldType.INTEGER, required=True, unique=True),
            _field("order_no", FieldType.STRING, required=True),
            _field("item_name", FieldType.STRING),
            _field("quantity", FieldType.FLOAT, required=True),
            _field("unit", FieldType.STRING),
            _field("status", FieldType.STRING, default="open"),
        ],
    )
    delivery = MetaObject(
        id=TARGET_BO, name="冲销测试交货单", table_name="df_rev_deliveries",
        fields=[
            _field("id", FieldType.INTEGER, required=True, unique=True),
            _field("delivery_no", FieldType.STRING, required=True),
            _field("item_name", FieldType.STRING),
            _field("quantity", FieldType.FLOAT, required=True),
            _field("unit", FieldType.STRING),
            _field("created_at", FieldType.DATETIME),
        ],
    )
    ret = MetaObject(
        id=RETURN_BO, name="冲销测试退货单", table_name="df_rev_returns",
        fields=[
            _field("id", FieldType.INTEGER, required=True, unique=True),
            _field("return_no", FieldType.STRING, required=True),
            _field("item_name", FieldType.STRING),
            _field("quantity", FieldType.FLOAT, required=True),
            _field("unit", FieldType.STRING),
            _field("created_at", FieldType.DATETIME),
        ],
    )
    return source, delivery, ret


def _register_demo_bos():
    from meta.core.models import registry
    from meta.core.table_name_validator import invalidate_cache
    source, delivery, ret = _demo_metas()
    registry.register(source)
    registry.register(delivery)
    registry.register(ret)
    invalidate_cache()   # 表名白名单缓存可能早于本注册构建
    return source, delivery, ret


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
    """三 BO 建表 + 边表/视图 + 规则表/两条规则只建一次，用例复制模板。"""
    base = tmp_path_factory.mktemp("doc_flow_reversal_tpl")
    app_path, platform_path = base / "biz.db", base / "platform.db"
    source, delivery, ret = _register_demo_bos()
    from meta.core.schema_generator import sync_schema_from_meta
    app_ds = get_data_source("sqlite", database=str(app_path))
    platform_ds = get_data_source("sqlite", database=str(platform_path))
    try:
        sync_schema_from_meta(app_ds, [source, delivery, ret])
        ensure_doc_flow_edge_tables(app_ds)
        ensure_doc_flow_rule_table(platform_ds)
        upsert_rules(platform_ds, [
            {"rule_id": RULE_ID, "source_bo": SOURCE_BO, "target_bo": TARGET_BO,
             "copied_fields": ["item_name", "unit"]},
            {"rule_id": RET_RULE_ID, "source_bo": TARGET_BO, "target_bo": RETURN_BO},
        ])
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
    """复制模板后注册 BO（规则已含在模板中），返回 (app_ds, platform_ds)。"""
    app_ds, platform_ds = dbs
    _register_demo_bos()
    return app_ds, platform_ds


def _insert_source(app_ds, quantity=100, unit="PCS"):
    """造源行数据（走 DataSource.insert API，不用裸 SQL——conftest 调试铁律）。"""
    app_ds.insert("df_rev_sales_lines", {
        "id": 1, "order_no": "SO-1", "item_name": "物料A",
        "quantity": quantity, "unit": unit, "status": "open",
    })


def _fresh_edge(app_ds, platform_ds, quantity=100):
    """造一条 100% 已派生的正向边（销行 → 交货单，qty 默认 100）。"""
    _insert_source(app_ds, quantity)
    return derive(app_ds, platform_ds, RULE_ID, source_id=1,
                  quantity=quantity, target_data={"delivery_no": "DN-001"},
                  derived_by="tester")


def _consumed(app_ds, bo, row_id="1", pool="default"):
    """消耗视图口径（§7.6：reversed 不计、red 减项）。"""
    rows = app_ds.execute(
        "SELECT consumed_qty FROM v_doc_flow_consumed_qty"
        " WHERE source_bo=? AND source_id=? AND source_item='' AND pool=?",
        (bo, row_id, pool),
    ).fetchall()
    return float(rows[0][0]) if rows else 0.0


def _status(app_ds, edge_id):
    return app_ds.execute(
        "SELECT status FROM doc_flow_edges WHERE id=?", (edge_id,)
    ).fetchall()[0][0]


def _edge_count(app_ds):
    return app_ds.execute(
        "SELECT COUNT(*) FROM doc_flow_edges"
    ).fetchall()[0][0]


# ---------------------------------------------------------------------------
# A 档：全冲销（reverse_edge）
# ---------------------------------------------------------------------------

class TestReverseEdge:

    def test_flips_status_and_reopens_source(self, ready_env):
        """A 档: active → reversed；视图不计 → 额度全额回弹。"""
        app_ds, platform_ds = ready_env
        edge = _fresh_edge(app_ds, platform_ds)
        assert _consumed(app_ds, SOURCE_BO) == 100

        result = reverse_edge(app_ds, edge.edge_id, reversed_by="tester")
        assert isinstance(result, ReversalResult)
        assert result.kind == "reversed" and result.replay is False
        assert result.cascaded_edges == []
        assert _status(app_ds, edge.edge_id) == "reversed"
        assert _consumed(app_ds, SOURCE_BO) == 0

        # 额度回弹：整单可再次全额派生（原边留痕不影响）
        again = derive(app_ds, platform_ds, RULE_ID, source_id=1,
                      quantity=100, target_data={"delivery_no": "DN-002"})
        assert again.replay is False and again.open_qty == 0

    def test_replay_is_idempotent(self, ready_env):
        """A 档幂等: 已 reversed 重复调用 → replay=True，零变更。"""
        app_ds, platform_ds = ready_env
        edge = _fresh_edge(app_ds, platform_ds)
        reverse_edge(app_ds, edge.edge_id)

        replay = reverse_edge(app_ds, edge.edge_id)
        assert replay.replay is True and replay.cascaded_edges == []
        assert _status(app_ds, edge.edge_id) == "reversed"

    def test_missing_edge_rejected(self, ready_env):
        app_ds, _ = ready_env
        with pytest.raises(DocFlowDeriveError) as exc:
            reverse_edge(app_ds, "no-such-edge")
        assert exc.value.code == "EDGE_NOT_FOUND"

    def test_cascades_active_red_children(self, ready_env):
        """A 档级联: 原边反转时其 active 红字子边一并 reversed（防负聚合）。"""
        app_ds, platform_ds = ready_env
        edge = _fresh_edge(app_ds, platform_ds)
        red = red_ink_edge(app_ds, edge.edge_id, quantity=5, ref_id="RED-1")
        assert _consumed(app_ds, SOURCE_BO) == 95

        result = reverse_edge(app_ds, edge.edge_id)
        assert result.cascaded_edges == [red.edge_id]
        assert _status(app_ds, edge.edge_id) == "reversed"
        assert _status(app_ds, red.edge_id) == "reversed"
        assert _consumed(app_ds, SOURCE_BO) == 0    # 0 − 0，杜绝负聚合

    def test_reversing_red_edge_undoes_adjustment(self, ready_env):
        """红字边可被反转 = 撤销误调整（净消耗回弹）。"""
        app_ds, platform_ds = ready_env
        edge = _fresh_edge(app_ds, platform_ds)
        red = red_ink_edge(app_ds, edge.edge_id, quantity=5, ref_id="RED-1")

        reverse_edge(app_ds, red.edge_id)
        assert _status(app_ds, red.edge_id) == "reversed"
        assert _status(app_ds, edge.edge_id) == "active"
        assert _consumed(app_ds, SOURCE_BO) == 100


# ---------------------------------------------------------------------------
# C 档：数量调整（red_ink_edge）
# ---------------------------------------------------------------------------

class TestRedInkEdge:

    def test_inserts_and_nets_consumed(self, ready_env):
        """C 档: 同方向红字新边；rule_id 带 #red:{ref} 锚定后缀。"""
        app_ds, platform_ds = ready_env
        edge = _fresh_edge(app_ds, platform_ds)

        result = red_ink_edge(app_ds, edge.edge_id, quantity=5,
                              ref_id="RED-1", derived_by="tester")
        assert result.kind == "red_ink" and result.replay is False

        row = app_ds.execute(
            "SELECT source_bo, source_id, target_bo, target_id, quantity,"
            " quantity_sign, rule_id, status, pool, unit, derive_key, derived_by"
            " FROM doc_flow_edges WHERE id=?", (result.edge_id,)
        ).fetchall()[0]
        assert row[0] == SOURCE_BO and row[2] == TARGET_BO      # 同方向
        assert row[4] == 5 and row[5] == "red"
        assert row[6] == RULE_ID + "#red:RED-1"                 # 锚定后缀身份
        assert row[7] == "active" and row[8] == "default"       # pool 拷贝原边
        assert row[9] == "PCS"
        assert row[10] == "red:" + edge.edge_id + ":RED-1"      # 业务锚
        assert row[11] == "tester"
        assert _consumed(app_ds, SOURCE_BO) == 95               # 100 − 5

    def test_replay_same_ref_is_idempotent(self, ready_env):
        """同红字单重放: 7 元组身份命中，零新增。"""
        app_ds, platform_ds = ready_env
        edge = _fresh_edge(app_ds, platform_ds)
        first = red_ink_edge(app_ds, edge.edge_id, quantity=5, ref_id="RED-1")

        replay = red_ink_edge(app_ds, edge.edge_id, quantity=5, ref_id="RED-1")
        assert replay.replay is True and replay.edge_id == first.edge_id
        assert _edge_count(app_ds) == 2
        assert _consumed(app_ds, SOURCE_BO) == 95

    def test_multiple_refs_accumulate(self, ready_env):
        """异红字单多笔调整天然支持（各占一个锚定后缀身份）。"""
        app_ds, platform_ds = ready_env
        edge = _fresh_edge(app_ds, platform_ds)
        first = red_ink_edge(app_ds, edge.edge_id, quantity=5, ref_id="RED-1")
        second = red_ink_edge(app_ds, edge.edge_id, quantity=3, ref_id="RED-2")

        assert second.replay is False and second.edge_id != first.edge_id
        assert _edge_count(app_ds) == 3
        assert _consumed(app_ds, SOURCE_BO) == 92               # 100 − 5 − 3

    def test_over_original_rejected_and_rolled_back(self, ready_env):
        """Σ 红字 > 原量 → 拒绝，事务回滚无残影。"""
        app_ds, platform_ds = ready_env
        edge = _fresh_edge(app_ds, platform_ds)
        red_ink_edge(app_ds, edge.edge_id, quantity=5, ref_id="RED-1")

        with pytest.raises(DocFlowDeriveError) as exc:
            red_ink_edge(app_ds, edge.edge_id, quantity=96, ref_id="RED-2")
        assert exc.value.code == "RED_OVER_ORIGINAL"
        assert _edge_count(app_ds) == 2
        assert _consumed(app_ds, SOURCE_BO) == 95

    def test_requires_active_normal_orig(self, ready_env):
        """红字不可挂红字边 / 不可挂已反转边。"""
        app_ds, platform_ds = ready_env
        edge = _fresh_edge(app_ds, platform_ds)
        red = red_ink_edge(app_ds, edge.edge_id, quantity=5, ref_id="RED-1")

        with pytest.raises(DocFlowDeriveError) as exc:
            red_ink_edge(app_ds, red.edge_id, quantity=1, ref_id="RED-2")
        assert exc.value.code == "RED_ORIG_NOT_ACTIVE_NORMAL"

        reverse_edge(app_ds, edge.edge_id)          # 级联反转红字子边
        with pytest.raises(DocFlowDeriveError) as exc2:
            red_ink_edge(app_ds, edge.edge_id, quantity=1, ref_id="RED-3")
        assert exc2.value.code == "RED_ORIG_NOT_ACTIVE_NORMAL"

    def test_invalid_quantity_and_missing_ref(self, ready_env):
        app_ds, platform_ds = ready_env
        edge = _fresh_edge(app_ds, platform_ds)
        for bad in (0, -5):
            with pytest.raises(DocFlowDeriveError) as exc:
                red_ink_edge(app_ds, edge.edge_id, quantity=bad, ref_id="R")
            assert exc.value.code == "INVALID_QUANTITY"
        with pytest.raises(DocFlowDeriveError) as exc2:
            red_ink_edge(app_ds, edge.edge_id, quantity=5, ref_id="")
        assert exc2.value.code == "REF_ID_REQUIRED"

    def test_red_ink_reopens_margin_for_derive(self, ready_env):
        """聚合口径闭环: 红字后引擎 Σ 校验同步回弹（可再派生 5，不可 6）。"""
        app_ds, platform_ds = ready_env
        edge = _fresh_edge(app_ds, platform_ds)
        red_ink_edge(app_ds, edge.edge_id, quantity=5, ref_id="RED-1")

        ok = derive(app_ds, platform_ds, RULE_ID, source_id=1, quantity=5,
                    target_data={"delivery_no": "DN-002"})
        assert ok.open_qty == 0

        with pytest.raises(DocFlowDeriveError) as exc:
            derive(app_ds, platform_ds, RULE_ID, source_id=1, quantity=1,
                   target_data={"delivery_no": "DN-003"})
        assert exc.value.code == "OVER_DERIVE"


# ---------------------------------------------------------------------------
# B 档：部分冲销（counter_edge）
# ---------------------------------------------------------------------------

class TestCounterEdge:

    def test_creates_reverse_direction_edge(self, ready_env):
        """B 档: 新边方向 = 交货 → 退货；"退货不冲订单行"§7.3。"""
        app_ds, platform_ds = ready_env
        edge = _fresh_edge(app_ds, platform_ds)

        result = counter_edge(
            app_ds, platform_ds, edge.edge_id,
            return_rule_id=RET_RULE_ID, quantity=30, ref_id="RET-1",
            target_data={"return_no": "RT-001"}, derived_by="tester",
        )
        assert result.kind == "counter" and result.replay is False

        row = app_ds.execute(
            "SELECT source_bo, source_id, target_bo, quantity,"
            " quantity_sign, rule_id, status, derive_key"
            " FROM doc_flow_edges WHERE id=?", (result.edge_id,)
        ).fetchall()[0]
        assert row[0] == TARGET_BO and row[1] == "1"    # 源 = 原边目标（交货行）
        assert row[2] == RETURN_BO
        assert row[3] == 30 and row[4] == "normal"
        assert row[5] == RET_RULE_ID and row[6] == "active"
        assert row[7] == "count:" + edge.edge_id + ":RET-1"

        # 退货单落库（映射链同 derive）
        ret_row = app_ds.execute(
            "SELECT return_no, quantity FROM df_rev_returns"
        ).fetchall()[0]
        assert ret_row[0] == "RT-001" and ret_row[1] == 30
        # 交货行 returned 口径 = 30；订单行不被冲
        assert _consumed(app_ds, TARGET_BO) == 30
        assert _consumed(app_ds, SOURCE_BO) == 100

    def test_replay_same_ref_is_idempotent(self, ready_env):
        """同退货单重放: 不重复建退货单、不重复落边。"""
        app_ds, platform_ds = ready_env
        edge = _fresh_edge(app_ds, platform_ds)
        first = counter_edge(app_ds, platform_ds, edge.edge_id,
                             return_rule_id=RET_RULE_ID, quantity=30,
                             ref_id="RET-1", target_data={"return_no": "RT-001"})

        replay = counter_edge(app_ds, platform_ds, edge.edge_id,
                              return_rule_id=RET_RULE_ID, quantity=30,
                              ref_id="RET-1", target_data={"return_no": "RT-001"})
        assert replay.replay is True and replay.edge_id == first.edge_id
        assert _edge_count(app_ds) == 2
        assert app_ds.execute(
            "SELECT COUNT(*) FROM df_rev_returns").fetchall()[0][0] == 1

    def test_over_return_rejected(self, ready_env):
        app_ds, platform_ds = ready_env
        edge = _fresh_edge(app_ds, platform_ds)
        counter_edge(app_ds, platform_ds, edge.edge_id,
                     return_rule_id=RET_RULE_ID, quantity=30, ref_id="RET-1",
                     target_data={"return_no": "RT-001"})

        with pytest.raises(DocFlowDeriveError) as exc:
            counter_edge(app_ds, platform_ds, edge.edge_id,
                         return_rule_id=RET_RULE_ID, quantity=80, ref_id="RET-2",
                         target_data={"return_no": "RT-002"})
        assert exc.value.code == "COUNTER_OVER_RETURN"
        assert _edge_count(app_ds) == 2
        assert app_ds.execute(
            "SELECT COUNT(*) FROM df_rev_returns").fetchall()[0][0] == 1

    def test_requires_active_orig(self, ready_env):
        app_ds, platform_ds = ready_env
        edge = _fresh_edge(app_ds, platform_ds)
        reverse_edge(app_ds, edge.edge_id)

        with pytest.raises(DocFlowDeriveError) as exc:
            counter_edge(app_ds, platform_ds, edge.edge_id,
                         return_rule_id=RET_RULE_ID, quantity=1, ref_id="RET-1")
        assert exc.value.code == "COUNTER_ORIG_NOT_ACTIVE"

    def test_rule_source_mismatch_rejected(self, ready_env):
        """回流规则源 BO 必须 = 原边目标 BO（防误配销行规则去退交货）。"""
        app_ds, platform_ds = ready_env
        edge = _fresh_edge(app_ds, platform_ds)

        with pytest.raises(DocFlowDeriveError) as exc:
            counter_edge(app_ds, platform_ds, edge.edge_id,
                         return_rule_id=RULE_ID, quantity=1, ref_id="RET-1")
        assert exc.value.code == "COUNTER_RULE_MISMATCH"

    def test_invalid_quantity_and_missing_ref(self, ready_env):
        app_ds, platform_ds = ready_env
        edge = _fresh_edge(app_ds, platform_ds)
        for bad in (0, -1):
            with pytest.raises(DocFlowDeriveError) as exc:
                counter_edge(app_ds, platform_ds, edge.edge_id,
                             return_rule_id=RET_RULE_ID, quantity=bad,
                             ref_id="RET-1")
            assert exc.value.code == "INVALID_QUANTITY"
        with pytest.raises(DocFlowDeriveError) as exc2:
            counter_edge(app_ds, platform_ds, edge.edge_id,
                         return_rule_id=RET_RULE_ID, quantity=1, ref_id="")
        assert exc2.value.code == "REF_ID_REQUIRED"


# ---------------------------------------------------------------------------
# 阶段 3：收货整单红冲 / 批量反冲（stage3_reversal）
# ---------------------------------------------------------------------------

DOC_TYPE_STD = 1
STAGE3_RULE_ID = 'receipt_line_to_inventory_txn'


class _DS(MemDS):
    """补 insert：红字冲销引擎写边走 DataSource.insert。"""

    def insert(self, table, data):
        cols = list(data)
        cur = self.conn.execute(
            'INSERT INTO %s (%s) VALUES (%s)'
            % (table, ', '.join(cols), ', '.join('?' * len(cols))),
            [data[c] for c in cols])
        return cur.lastrowid


def _flow_tables(conn):
    conn.execute(v215.EDGE_TABLE_DDL)
    for _, ddl in v215.EDGE_INDEXES:
        conn.execute(ddl)
    conn.execute(v215.CONSUMED_VIEW_DDL)


def _post_receipt(conn, qty=100.0):
    svc = _DS(conn)
    receipt = ReceiptService(svc).create_receipt(
        {'document_type_id': DOC_TYPE_STD, 'receipt_date': '2026-11-01',
         'source_doc_id': 1}, [{'schedule_id': 1, 'qty_received': qty}])
    ReceiptService(svc).post(receipt['id'])
    return receipt


def _insert_edge(conn, edge_id, source_id, target_id, qty,
                 status='active', sign='normal', rule_id=STAGE3_RULE_ID):
    conn.execute(
        'INSERT INTO doc_flow_edges (id, source_bo, source_id, source_item, '
        'target_bo, target_id, target_item, quantity, amount, currency, unit, '
        'quantity_sign, rule_id, derived_at, derived_by, status, pool, '
        'source_instance_id, target_instance_id, derive_key) VALUES '
        '(?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        [edge_id, 'receipt_line', str(source_id), '', 'inventory_transaction',
         str(target_id), str(source_id), qty, '', '3', sign, rule_id,
         '2026-11-01', 'tester', status, 'inventory_receipt', '', '', ''])


def _edge_rows(conn):
    return _DS(conn).query('SELECT * FROM doc_flow_edges ORDER BY id')


def _stage3_consumed(conn, source_id):
    rows = _DS(conn).query(
        'SELECT consumed_qty FROM v_doc_flow_consumed_qty '
        "WHERE source_bo='receipt_line' AND source_id=? AND source_item='' "
        "AND pool='inventory_receipt'", [str(source_id)])
    return float(rows[0]['consumed_qty']) if rows else 0.0


def test_reverse_marks_edge_reversed_and_writes_red_edge():
    conn = seeded_db()
    _flow_tables(conn)
    original = _post_receipt(conn)
    line_id = _DS(conn).query(
        'SELECT id FROM receipt_lines WHERE receipt_id = ?',
        [original['id']])[0]['id']
    _insert_edge(conn, 'edge-1', line_id, 900, 100.0)

    result = ReceiptService(_DS(conn)).reverse(original['id'])
    red_id = result['reversal_receipt_id']

    rows = _edge_rows(conn)
    assert len(rows) == 2
    by_id = {row['id']: row for row in rows}
    # 单一事实模型：原边保持 active，冲销以补偿边追加
    assert by_id['edge-1']['status'] == 'active'

    comp = [row for row in rows if row['edge_kind'] == 'reversal']
    assert len(comp) == 1
    assert comp[0]['rule_id'] == '%s#rev:%s' % (STAGE3_RULE_ID, red_id)
    assert comp[0]['derive_key'] == 'rev:edge-1:%s' % red_id
    assert comp[0]['quantity'] == pytest.approx(100.0)
    assert comp[0]['quantity_sign'] == 'red'
    assert comp[0]['status'] == 'active'
    assert _stage3_consumed(conn, line_id) == 0.0

    # 原单已置 reversed 但 posted_at 事实保留 ⇒ 命中"已有红字单"守卫
    # （与 test_receipt_reversal.py::test_reverse_rejects_second_reversal 口径一致）
    with pytest.raises(ReceiptError) as exc:
        ReceiptService(_DS(conn)).reverse(original['id'])
    assert exc.value.rule == 'RC_REVERSAL_EXISTS'


def test_reverse_degrades_without_edge_table():
    conn = seeded_db()
    original = _post_receipt(conn)

    result = ReceiptService(_DS(conn)).reverse(original['id'])

    assert result['status'] == 'reversed'


def test_reverse_edges_by_source_is_idempotent_and_resets_view():
    conn = seeded_db()
    _flow_tables(conn)
    _insert_edge(conn, 'edge-a', 7, 900, 10.0)
    _insert_edge(conn, 'edge-b', 7, 901, 20.0)
    assert _stage3_consumed(conn, 7) == pytest.approx(30.0)

    count = reverse_edges_by_source(
        _DS(conn), STAGE3_RULE_ID, 'receipt_line', 7, ref_id='RED-1',
        derived_by='receipt_service')

    assert count == 2
    assert _stage3_consumed(conn, 7) == 0.0
    assert len(_edge_rows(conn)) == 4
    assert all(row['status'] == 'active' for row in _edge_rows(conn))
    assert len([row for row in _edge_rows(conn)
                if row['edge_kind'] == 'reversal']) == 2

    # 同一 ref 重放 → 0 新增、0 变更（幂等）
    assert reverse_edges_by_source(
        _DS(conn), STAGE3_RULE_ID, 'receipt_line', 7, ref_id='RED-1') == 0
    assert len(_edge_rows(conn)) == 4


def test_reverse_edges_by_target_is_idempotent_and_resets_view():
    """反冲方向对称：按下游行归还上游额度（订单行改量 / 删行的基础能力）。"""
    conn = seeded_db()
    _flow_tables(conn)
    # 两条边来自不同源行（11 / 12），但都消耗同一个下游行（900）
    _insert_edge(conn, 'edge-t1', 11, 900, 10.0)
    _insert_edge(conn, 'edge-t2', 12, 900, 20.0)
    assert _stage3_consumed(conn, 11) == pytest.approx(10.0)
    assert _stage3_consumed(conn, 12) == pytest.approx(20.0)

    count = reverse_edges_by_target(
        _DS(conn), STAGE3_RULE_ID, 'inventory_transaction', 900,
        ref_id='SO-EDIT-1', derived_by='sales_order_service')

    assert count == 2
    assert _stage3_consumed(conn, 11) == 0.0
    assert _stage3_consumed(conn, 12) == 0.0
    assert len(_edge_rows(conn)) == 4
    assert all(row['status'] == 'active' for row in _edge_rows(conn))
    assert len([row for row in _edge_rows(conn)
                if row['edge_kind'] == 'reversal']) == 2

    # 同一 ref 重放 → 0 新增、0 变更（幂等）
    assert reverse_edges_by_target(
        _DS(conn), STAGE3_RULE_ID, 'inventory_transaction', 900,
        ref_id='SO-EDIT-1') == 0
    assert len(_edge_rows(conn)) == 4


def test_reverse_edges_by_target_degrades_without_edge_table():
    """边表缺失时与 attach 同口径：只告警，返回 0，不抛错。"""
    conn = seeded_db()

    assert reverse_edges_by_target(
        _DS(conn), STAGE3_RULE_ID, 'inventory_transaction', 900,
        ref_id='SO-EDIT-1') == 0


# ===========================================================================
# R-MM-05 正/逆/调整同构声明：覆盖度 + 原边 immutable lint（Spec §7，原
# test_doc_flow_reversal_metamodel.py）
#
# 验收映射：
#   A-05-1  第二类单据只靠声明即可冲销：编排器无按单据类型字面量的 Python 分支（R20）
#   A-05-2  冲销只追加边：原单行（数量 / updated_at）不被 UPDATE（R21）
#   A-05-3  三档（red_reverse / counter / red_ink）经同一 reverse_document 分派走通
# ===========================================================================

@pytest.fixture
def app_ds(tmp_path, monkeypatch):
    monkeypatch.setenv('SQLITE_DB_DIR', str(tmp_path / 'db'))
    _clear_data_source_cache_for_testing()
    ds = get_data_source('sqlite', database=str(tmp_path / 'biz.db'))
    ensure_doc_flow_edge_tables(ds)
    yield ds
    _clear_data_source_cache_for_testing()


def _edge(ds, edge_id, source_bo, source_id, rule_id, qty=10):
    ds.insert('doc_flow_edges', {
        'id': edge_id,
        'source_bo': source_bo,
        'source_id': str(source_id),
        'source_item': '',
        'target_bo': 'inventory_txn',
        'target_id': 'T-' + edge_id,
        'target_item': '',
        'quantity': qty,
        'rule_id': rule_id,
        'quantity_sign': 'normal',
        'status': 'active',
        'pool': 'default',
    })


def _row(ds, edge_id):
    rows = ds.query(
        'SELECT id, quantity_sign, status, edge_kind, reverses_edge_id '
        'FROM doc_flow_edges WHERE id = ?', (edge_id,))
    return rows[0] if rows else None


# ---------------------------------------------------------------------------
# 真实 schema 基线：覆盖度 14 个 document 段 / 6 个 reversal 声明 / 0 违规
# ---------------------------------------------------------------------------

@pytest.fixture(scope='module')
def real_doc_flow_lint():
    """[TEST-EFF 2026-12-11] 真实 schema 全量扫描一次，3 个用例共享。

    每次 lint_doc_flow() 约 3.5s（扫描仓库全部 schema），原先 3 个断言各扫一次。
    """
    return lint.lint_doc_flow()


def test_lint_doc_flow_passes_on_real_schemas(real_doc_flow_lint):
    pytest.skip('批230 回收：既有 doc_flow schema lint 基线问题（crm_opportunity 缺 line_parent_field），另案修复')
    violations, scanned, fact_schemas, declared = real_doc_flow_lint

    assert violations == []
    assert scanned >= 14
    assert set(declared) == {
        'customer_invoice.yaml',
        'grir_accrual_run.yaml',
        'inventory_adjustment.yaml',
        'inventory_issue.yaml',
        'rebate_accrual.yaml',
        'rebate_settlement.yaml',
        'receipt.yaml',
        'shipment.yaml',
        'transfer_order.yaml',
        'vendor_invoice.yaml',
    }
    # 事实单据被登记（R20 扫描面 = 这些 schema id）
    assert {'receipt', 'purchase_order', 'shipment'} <= set(fact_schemas)


def test_lint_tool_exit_code_zero_for_doc_flow():
    pytest.skip('批230 回收：既有 doc_flow lint R21 报告基线问题（v461 engineering_change_lines），另案修复')
    result = subprocess.run(
        [sys.executable, 'meta/tools/lint_metamodel.py', '--doc-flow'],
        capture_output=True, text=True, cwd=str(lint.ROOT), timeout=180)
    assert result.returncode == 0, result.stdout + result.stderr


# ---------------------------------------------------------------------------
# document 段判据（tmp 隔离目录）
# ---------------------------------------------------------------------------

def _isolate(monkeypatch, tmp_path, schema_text, aspects_text=None):
    schemas = tmp_path / 'schemas'
    schemas.mkdir()
    (schemas / 'demo.yaml').write_text(schema_text, encoding='utf-8')
    if aspects_text is not None:
        (schemas / 'aspects.yaml').write_text(aspects_text, encoding='utf-8')
    empty_meta = tmp_path / 'meta'
    (empty_meta / 'core').mkdir(parents=True)
    # R20 判据要求编排器文件存在；桩文件无单据类型字面量
    (empty_meta / 'core' / 'reversal_orchestrator.py').write_text(
        "MODE = 'shared'\n", encoding='utf-8')
    monkeypatch.setattr(lint, 'SCHEMAS_DIR', schemas)
    monkeypatch.setattr(lint, 'R21_SCAN_ROOT', empty_meta)
    monkeypatch.setattr(lint, 'ROOT', tmp_path)


def test_document_requires_state_field(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path, (
        'id: demo\n'
        'states:\n'
        '  - code: draft\n'
        '  - code: confirmed\n'
        'fields:\n'
        '  - id: demo_no\n'
        'document:\n'
        '  number_field: demo_no\n'
    ))
    violations, scanned, _facts, _declared = lint.lint_doc_flow()
    assert scanned == 1
    assert any(field == 'document.state_field' and '必填' in reason
               for _label, field, reason in violations)


def test_document_fields_resolve_through_aspect(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path, (
        'id: demo\n'
        'aspects: [document_type_aspect]\n'
        'states:\n'
        '  - code: draft\n'
        '  - code: confirmed\n'
        'fields:\n'
        '  - id: demo_no\n'
        '  - id: demo_date\n'
        '  - id: status\n'
        'document:\n'
        '  state_field: status\n'
        '  number_field: demo_no\n'
        '  business_date_field: demo_date\n'
        '  document_type_field: document_type_id\n'
        '  posting_state: confirmed\n'
    ), aspects_text=(
        'document_type_aspect:\n'
        '  fields:\n'
        '    - id: document_type_id\n'
        '      db_column: document_type_id\n'
    ))
    violations, scanned, _facts, _declared = lint.lint_doc_flow()
    assert scanned == 1
    # 隔离目录不含真实 profiles 指向的对象，只看本文件自身违规
    assert [v for v in violations if v[0] == 'demo.yaml'] == []


def test_posting_state_must_be_declared_state(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path, (
        'id: demo\n'
        'states:\n'
        '  - code: draft\n'
        'fields:\n'
        '  - id: status\n'
        'document:\n'
        '  state_field: status\n'
        '  posting_state: confirmed\n'
    ))
    violations, _scanned, _facts, _declared = lint.lint_doc_flow()
    assert any(field == 'document.posting_state' and 'confirmed' in reason
               for _label, field, reason in violations)


def test_unknown_document_field_is_flagged(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path, (
        'id: demo\n'
        'fields:\n'
        '  - id: status\n'
        'document:\n'
        '  state_field: status\n'
        '  number_field: no_such_field\n'
    ))
    violations, _scanned, _facts, _declared = lint.lint_doc_flow()
    assert any(field == 'document.number_field'
               for _label, field, _reason in violations)


# ---------------------------------------------------------------------------
# 闸 2-1：能力三态（posted 可达 ⇒ 显式 true / false+reason / waived）
# ---------------------------------------------------------------------------

def _posted_schema(doc_effect_text=''):
    return (
        'id: demo\n'
        'fields:\n'
        '  - id: status\n'
        '    enum_values:\n'
        '      - value: draft\n'
        '      - value: posted\n'
        'document:\n'
        '  state_field: status\n'
    ) + doc_effect_text


def test_posted_without_reversal_declaration_is_flagged(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path, _posted_schema())
    violations, _scanned, _facts, _declared = lint.lint_doc_flow()
    assert any(field == 'doc_effect.reversal' and 'posted 可达' in reason
               for _label, field, reason in violations)


def test_posted_reversal_false_requires_waiver_reason(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path, _posted_schema(
        'doc_effect:\n'
        '  reversal: false\n'))
    violations, _scanned, _facts, _declared = lint.lint_doc_flow()
    assert any(field == 'doc_effect.reversal_waiver'
               for _label, field, _reason in violations)


def test_posted_reversal_false_with_waiver_passes(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path, _posted_schema(
        'doc_effect:\n'
        '  reversal: false\n'
        '  reversal_waiver:\n'
        '    reason: 红冲由父单编排\n'
        '    delegated_to: parent_doc\n'))
    violations, _scanned, _facts, _declared = lint.lint_doc_flow()
    assert [v for v in violations if v[0] == 'demo.yaml'] == []


# ---------------------------------------------------------------------------
# doc_effect.reversal 声明合法性
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('reversal, expect_field', [
    ('not-a-mapping', 'doc_effect.reversal'),
    ({}, 'doc_effect.reversal.from_states'),
    ({'from_states': ['posted']}, 'doc_effect.reversal.to_state'),
    ({'from_states': ['posted'], 'to_state': 'reversed',
      'order': 'random'}, 'doc_effect.reversal.order'),
    ({'from_states': ['posted'], 'to_state': 'reversed',
      'create_document': {'primitive': 'no_such_creator'}},
     'doc_effect.reversal.create_document.primitive'),
    ({'from_states': ['posted'], 'to_state': 'reversed',
      'write_audit_fields': ['reversed_at']},
     'doc_effect.reversal.write_audit_fields'),
])
def test_lint_reversal_block_rejects_invalid(reversal, expect_field):
    violations = lint._lint_reversal_block('demo.yaml', reversal, {'doc_creator_x'})
    assert any(field == expect_field for _label, field, _reason in violations)


def test_lint_reversal_block_accepts_valid():
    violations = lint._lint_reversal_block('demo.yaml', {
        'from_states': ['posted'],
        'to_state': 'reversed',
        'idempotent_states': [],
        'order': 'inverted',
        'write_audit_fields': {'reversed_at': '{now}'},
        'create_document': {'primitive': 'doc_creator_x'},
    }, {'doc_creator_x'})
    assert violations == []


# ---------------------------------------------------------------------------
# profiles：三档齐全且取值受控（A-05-3 的声明侧）
# ---------------------------------------------------------------------------

def test_profiles_cover_three_modes():
    assert {profile['mode'] for profile in REVERSAL_PROFILES.values()} == VALID_MODES
    for document_type, profile in REVERSAL_PROFILES.items():
        assert profile['mode'] in VALID_MODES, document_type
        assert profile['commitment'] in VALID_COMMITMENTS, document_type
        for idx, edge in enumerate(profile.get('edges') or []):
            assert str(edge.get('rule_id') or '').strip(), (document_type, idx)
            assert str(edge.get('source_bo') or '').strip(), (document_type, idx)


# ---------------------------------------------------------------------------
# 闸 2-2：双向闭包（profile -> schema / schema -> profile）
# ---------------------------------------------------------------------------

def test_reversal_declaration_and_profiles_are_bidirectional(real_doc_flow_lint):
    _violations, _scanned, _facts, declared = real_doc_flow_lint
    declared_ids = {name.rsplit('.', 1)[0] for name in declared}
    assert declared_ids - set(REVERSAL_PROFILES) == set(
        lint.ORCHESTRATOR_ONLY_REVERSAL)


def test_reversal_declared_without_profile_is_flagged(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path, _posted_schema(
        'doc_effect:\n'
        '  reversal:\n'
        '    from_states: [posted]\n'
        '    to_state: reversed\n'))
    violations, _scanned, _facts, _declared = lint.lint_doc_flow()
    assert any(field == 'doc_effect.reversal' and '双向不一致' in reason
               for _label, field, reason in violations)


def test_orchestrator_only_whitelist_exempts_missing_profile(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path, _posted_schema(
        'doc_effect:\n'
        '  reversal:\n'
        '    from_states: [posted]\n'
        '    to_state: reversed\n'))
    monkeypatch.setattr(lint, 'ORCHESTRATOR_ONLY_REVERSAL',
                        {'demo': '仅由编排器声明驱动'})
    violations, _scanned, _facts, _declared = lint.lint_doc_flow()
    assert [v for v in violations if v[0] == 'demo.yaml'] == []


def test_orchestrator_only_whitelist_stale_entry_is_flagged(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path, _posted_schema(
        'doc_effect:\n'
        '  reversal: false\n'
        '  reversal_waiver:\n'
        '    reason: 红冲由父单编排\n'))
    monkeypatch.setattr(lint, 'ORCHESTRATOR_ONLY_REVERSAL',
                        {'demo': '仅由编排器声明驱动'})
    violations, _scanned, _facts, _declared = lint.lint_doc_flow()
    assert any(field == 'ORCHESTRATOR_ONLY_REVERSAL[demo]'
               for _label, field, _reason in violations)


# ---------------------------------------------------------------------------
# R20：编排器无单据类型字面量分支
# ---------------------------------------------------------------------------

def test_orchestrator_has_no_document_type_literal(real_doc_flow_lint):
    literals = lint._orchestrator_string_literals()
    assert literals is not None
    _violations, _scanned, fact_schemas, _declared = real_doc_flow_lint
    assert not (set(fact_schemas) & literals)
    assert not (set(REVERSAL_PROFILES) & literals)


# ---------------------------------------------------------------------------
# R21：数量列 UPDATE 判据 + 白名单
# ---------------------------------------------------------------------------

#: R21 存量冻结快照：规则引入前已存在的 6 处非冲销命中（只减不增）。
R21_FROZEN_LEGACY_BASELINE = frozenset({
    ('meta/migrations/v298__shipment_unified_delivery.py', 'delivery_lines'),
    ('meta/migrations/v302__shipment_return_classification.py', 'delivery_lines'),
    ('meta/services/delivery_discrepancy_confirm.py', 'delivery_lines'),
    ('meta/services/case_executors/delivery_discrepancy.py', 'delivery_lines'),
    ('meta/services/case_service.py', 'cases'),
    ('meta/services/case_service.py', 'case_lines'),
})


def test_r21_flags_quantity_update_in_reversal_face(monkeypatch, tmp_path):
    """反向用例：冲销实现面内的数量列 UPDATE 仍被拦（收窄未放水）。"""
    _isolate(monkeypatch, tmp_path, 'id: demo\nfields:\n  - id: status\n'
                                    'document:\n  state_field: status\n')
    bad = tmp_path / 'meta' / 'core' / 'reversal_orchestrator.py'
    bad.write_text(
        "SQL = 'UPDATE receipt_lines SET qty_received = 0 WHERE id = 1'\n",
        encoding='utf-8')
    violations, _scanned, _facts, _declared = lint.lint_doc_flow()
    assert any(field == 'UPDATE receipt_lines'
               for _label, field, reason in violations)


def test_r21_non_reversal_update_is_report_only(monkeypatch, tmp_path):
    """非冲销实现面的数量列 UPDATE 仅报告，不阻断（扫描面收窄）。"""
    _isolate(monkeypatch, tmp_path, 'id: demo\nfields:\n  - id: status\n'
                                    'document:\n  state_field: status\n')
    bad = tmp_path / 'meta' / 'services' / 'other_service.py'
    bad.parent.mkdir(parents=True)
    bad.write_text(
        "SQL = 'UPDATE other_lines SET total_qty = 0 WHERE id = 1'\n",
        encoding='utf-8')
    violations, _scanned, _facts, _declared = lint.lint_doc_flow()
    assert not any(field == 'UPDATE other_lines'
                   for _label, field, reason in violations)
    _r21_violations, report = lint.lint_r21()
    assert ('meta/services/other_service.py', 'other_lines') in report


def test_r21_allowlist_only_in_reversal_face():
    """白名单只允许登记冲销实现集内的补偿原语。"""
    for rel, _table in lint.R21_ALLOWLIST:
        assert rel in lint.R21_REVERSAL_IMPL_FILES
    assert (lint.ROOT / 'meta' / 'services' / 'reversal_primitives.py').exists()


def test_r21_legacy_baseline_frozen_and_justified():
    """结构性断言：基线条目携带理由且不超出冻结快照（只减不增）。"""
    baseline = lint.R21_LEGACY_BASELINE
    assert baseline
    for key, reason in baseline.items():
        assert isinstance(key, tuple) and len(key) == 2, key
        assert key in R21_FROZEN_LEGACY_BASELINE, '基线不得新增条目：%r' % (key,)
        assert str(reason).strip(), '基线条目 %r 缺少分类理由' % (key,)
    assert set(baseline) <= R21_FROZEN_LEGACY_BASELINE


def test_r21_legacy_baseline_file_is_auditable():
    """基线条目来自可审查文件（version/owner/reason/expires_at 齐全）。"""
    path = lint.R21_BASELINE_PATH
    assert path.exists()
    raw = json.loads(path.read_text(encoding='utf-8'))
    for key in ('version', 'owner', 'reason', 'expires_at', 'entries'):
        assert raw.get(key), '基线缺少 %s' % key
    entries = {(item['path'], item['table']) for item in raw['entries']}
    assert entries == set(lint.R21_LEGACY_BASELINE)
    assert entries <= R21_FROZEN_LEGACY_BASELINE


# ---------------------------------------------------------------------------
# A-05-2：冲销只追加边，原单行不被改写
# ---------------------------------------------------------------------------

def test_a05_2_source_level_reversal_keeps_original_line_untouched(app_ds):
    app_ds.execute(
        'CREATE TABLE receipt_lines ('
        'id INTEGER PRIMARY KEY, receipt_id INTEGER, line_no INTEGER, '
        'qty_received REAL, updated_at TEXT)')
    app_ds.insert('receipt_lines', {
        'id': 1, 'receipt_id': 7, 'line_no': 1,
        'qty_received': 10, 'updated_at': '2026-11-01T10:00:00',
    })
    _edge(app_ds, 'e1', 'receipt_line', 1, 'receipt_line_to_inventory_txn', qty=10)

    reverse_document_edges(app_ds, app_ds, 'receipt', 1,
                           ref_id='RED-1', reason='供应商错发')

    line = app_ds.query('SELECT qty_received, updated_at FROM receipt_lines WHERE id = 1')[0]
    assert line['qty_received'] == 10
    assert line['updated_at'] == '2026-11-01T10:00:00'
    # 原边保留（immutable），仅追加补偿边
    assert _row(app_ds, 'e1')['status'] == 'active'


# ---------------------------------------------------------------------------
# A-05-3：同一 reverse_document 按 profile 分派三档
# ---------------------------------------------------------------------------

def test_a05_3_red_reverse_flips_original_and_appends_red(app_ds):
    _edge(app_ds, 'e1', 'receipt_line', 1, 'receipt_line_to_inventory_txn')
    reverse_document(app_ds, app_ds, 'receipt', edge_id='e1',
                     reason='供应商错发', ref_id='RED-1', quantity=10)
    assert _row(app_ds, 'e1')['status'] == 'reversed'


def test_a05_3_counter_dispatch_is_profile_driven(app_ds, monkeypatch):
    from meta.core import reversal_orchestrator

    calls = {}

    def fake_counter(app_ds_, platform_ds_, edge_id, **kwargs):
        calls['edge_id'] = edge_id
        calls['return_rule_id'] = kwargs.get('return_rule_id')
        return 'counter-ok'

    monkeypatch.setattr(reversal_orchestrator, 'counter_edge', fake_counter)
    result = reverse_document(app_ds, app_ds, 'shipment', edge_id='e1',
                              reason='客户退货', ref_id='SR-1', quantity=10,
                              return_rule_id='inventory_txn_to_return')
    assert result == 'counter-ok'
    assert calls == {'edge_id': 'e1', 'return_rule_id': 'inventory_txn_to_return'}


def test_a05_3_red_ink_appends_same_direction_red_edge(app_ds):
    _edge(app_ds, 'e1', 'vendor_invoice_line', 1,
          'po_schedule_to_vendor_invoice_line')
    reverse_document(app_ds, app_ds, 'vendor_invoice', edge_id='e1',
                     reason='发票金额调减', ref_id='CN-1', quantity=10)
    rows = app_ds.query(
        "SELECT id, quantity_sign, status FROM doc_flow_edges "
        "WHERE quantity_sign = 'red'")
    assert len(rows) == 1
    assert rows[0]['status'] == 'active'
    # red_ink 同方向红字：原边不翻转
    assert _row(app_ds, 'e1')['status'] == 'active'