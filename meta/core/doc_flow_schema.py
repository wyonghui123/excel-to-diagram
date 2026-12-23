# -*- coding: utf-8 -*-
"""[单据流 Phase 1] DOC_FLOW 边表 + 消耗视图的统一 schema 定义

职责:
- 平台提供**唯一**的边表元数据定义（BO/MetaObject 形式，spec §3.2"元数据驱动，
  非 migration 裸建"）
- 应用在 app.yaml 声明 `doc_flow: enabled` 后，由 app_registry._prepare_doc_flow
  在**该应用业务表所在的库**内建表（物理分散、结构统一，spec §12/§13.2）

设计要点（spec 2026-09-29-doc-flow-phase1-spec.md §4）:
- 17 列定稿（主文档 §3.0，VBFA 对标）+ Phase 0 预留 3 列（跨实例字段）
- 幂等键 = 7 元组唯一索引（同源同规则同目标不可重复派生，重放安全）
- 边是事实流水：append-only，无通用写 Action（唯一写入口 = derive 引擎）
- 消耗视图 v_doc_flow_consumed_qty：按 (源行, 池) 聚合已消耗量。
  **不做 open_qty 通用视图**——源行数量在异构业务表里，无法通用 JOIN；
  未结量 = 源行数量字段值 − consumed_qty（由使用方/引擎相减，spec §7）。

对应方案: docs/superpowers/specs/2026-09-08-doc-flow-quantity-semantics.md §3.0
          docs/superpowers/specs/2026-09-29-doc-flow-phase1-spec.md §4 / §7
"""
from __future__ import annotations

import warnings

from meta.core.models import (
    FieldType, IndexSource, MetaField, MetaIndex, MetaObject, ObjectType,
)

# ─────────────────────────────────────────────────────────────────────────────
# 字段定义（§3.0 定稿 17 列 + Phase 0 预留 3 列）
# ─────────────────────────────────────────────────────────────────────────────

def _f(fid: str, ftype: FieldType, *, required: bool = False,
       default=None, description: str = "") -> MetaField:
    return MetaField(
        id=fid, name=fid, field_type=ftype, db_column=fid,
        required=required, default=default, description=description,
    )


DOC_FLOW_EDGE_ID = "doc_flow_edge"
DOC_FLOW_EDGE_TABLE = "doc_flow_edges"
DOC_FLOW_CONSUMED_VIEW = "v_doc_flow_consumed_qty"

# 池名 = 单据流历史记录的「类别判别符」（采购发票 Spec D-VI-10）：
# billing（计费池）/ ap_match（应付匹配池）。
# sales_contract（销售合同释放池，销售合同 Spec §6.2）。
# purchase_contract（采购合同释放池，采购合同 Spec §6.2）。
# 唯一事实源，禁止在服务/迁移里写字面量。
POOL_BILLING = "billing"
POOL_AP_MATCH = "ap_match"
POOL_SALES_CONTRACT = "sales_contract"
POOL_PURCHASE_CONTRACT = "purchase_contract"
POOL_PURCHASING = "purchasing"
# sourcing（寻源/需求转采购消耗池，v327 supply sourcing flow 使用）。
POOL_SOURCING = "sourcing"
# po / contract（寻源需求行被采购订单行 / 采购合同行消耗，v327 使用）。
POOL_PO = "po"
POOL_CONTRACT = "contract"
POOL_INVENTORY_ISSUE = "inventory_issue"
POOL_INVENTORY_RECEIPT = "inventory_receipt"
POOL_INVENTORY_RETURN = "inventory_return"
POOL_INVENTORY_RETURN_OUT = "inventory_return_out"
POOL_SALES_DELIVERY = "sales_delivery"
POOL_TRANSFER = "transfer"
POOL_TRANSFER_MOVE = "transfer_move"
POOL_TRANSFER_RECEIPT = "transfer_receipt"
POOL_TRANSFER_SHIPMENT = "transfer_shipment"
# 跨边界（Phase 0 只读隔离）：collab 边专用系统池，不绑定业务 BO、不进 doc_flow_rules。
POOL_COLLAB = "collab"

#: 全部已注册池常量（``all_pools()`` 的常量基座；声明期新池只需写 BO YAML）。
ALL_POOLS = frozenset({
    POOL_BILLING, POOL_AP_MATCH, POOL_SALES_CONTRACT, POOL_PURCHASE_CONTRACT,
    POOL_PURCHASING, POOL_SOURCING, POOL_PO, POOL_CONTRACT,
    POOL_INVENTORY_ISSUE, POOL_INVENTORY_RECEIPT,
    POOL_INVENTORY_RETURN, POOL_INVENTORY_RETURN_OUT, POOL_SALES_DELIVERY,
    POOL_TRANSFER, POOL_TRANSFER_MOVE, POOL_TRANSFER_RECEIPT,
    POOL_TRANSFER_SHIPMENT,
})

#: 系统池（不绑定业务 BO、不可作为规则池登记，仅由对应 edge_kind 写通道使用）。
SYSTEM_POOLS = frozenset({POOL_COLLAB})

#: source_bo → 该对象的全部消耗池。
#: 多数对象单池；收货行 / 销售计划行 / 发运行 / 采购计划行 / 调拨行同时进多个池
#: （如 receipt_line 既有入库池又有应付匹配池），因此值是元组而非单值。
#: 新增 doc_flow 规则前必须先在这里登记，否则 validate_pool_registry 会报错。
#:
#: [C2 2026-11-21 / TP-08] 默认回落表：仅当对象的 BO YAML 未声明
#: ``doc_flow.pools`` 时使用。运行期唯一读取入口是
#: ``doc_flow_registry.get_pools()`` / ``all_pools()``，禁止直接引用本表。
#: 存量 12 个 source_bo 已在对应 YAML 落地声明，本表只兜底无 YAML 的对象。
_DEFAULT_POOLS_BY_SOURCE_BO = {
    "requisition_line": (POOL_PURCHASING, POOL_SOURCING),
    # 寻源需求行：可用量被采购订单行（po）与采购合同行（contract）消耗（v327）
    "supplier_negotiation_line": (POOL_PO, POOL_CONTRACT),
    "purchase_order_schedule": (POOL_PURCHASING, POOL_BILLING),
    "receipt_line": (POOL_INVENTORY_RECEIPT, POOL_AP_MATCH,
                     POOL_INVENTORY_RETURN_OUT),
    "sales_order_schedule": (POOL_SALES_DELIVERY, POOL_BILLING),
    "shipment_line": (POOL_INVENTORY_ISSUE, POOL_INVENTORY_RETURN,
                      POOL_BILLING, POOL_AP_MATCH),
    # 寄售结算行：应付只锚定结算行（v323 规则 consignment_settlement_line_to_vendor_invoice_line）
    "consignment_settlement_line": (POOL_AP_MATCH,),
    # 客户寄售消耗行：消耗量只被销售发票行消耗（批次 B v328 规则）
    "customer_consignment_consumption_line": (POOL_BILLING,),
    "demand_allocation": (POOL_TRANSFER, POOL_INVENTORY_ISSUE),
    # 领料出库行：被 allocation_to_issue_line / issue_line_to_inventory_txn
    # / issue_line_to_asset_card 消耗（v363）
    "inventory_issue_line": (POOL_INVENTORY_ISSUE,),
    "transfer_order_line": (POOL_TRANSFER_MOVE, POOL_TRANSFER_RECEIPT,
                            POOL_TRANSFER_SHIPMENT),
    "customer_invoice_line": (POOL_BILLING,),
    "sales_contract_line": (POOL_SALES_CONTRACT,),
    "purchase_contract_line": (POOL_PURCHASE_CONTRACT,),
    # S6 销售履约试点：delivery → freight_order_line（delivery.yaml doc_flow.pools）
    "delivery": (POOL_BILLING,),
}


def __getattr__(name: str):
    """[TP-08 过渡期] 保留 ``POOLS_BY_SOURCE_BO`` 同名导出一个版本周期。

    该名已降级为默认回落表；运行期请改用
    ``doc_flow_registry.get_pools()``（声明优先），否则新池声明不会生效。
    """
    if name == 'POOLS_BY_SOURCE_BO':
        warnings.warn(
            'doc_flow_schema.POOLS_BY_SOURCE_BO 已降级为默认表，'
            '运行期请使用 doc_flow_registry.get_pools()',
            DeprecationWarning, stacklevel=2)
        return _DEFAULT_POOLS_BY_SOURCE_BO
    raise AttributeError(
        'module {0!r} has no attribute {1!r}'.format(__name__, name))


def pool_for(source_bo):
    """该对象唯一的消耗池；未登记或有多池时返回 None。

    供「按对象取一个池」的派生列使用（合同行释放量）；多池对象由具体规则
    决定池，不能靠本函数猜。
    """
    from meta.core.doc_flow_registry import get_pools
    pools = get_pools(source_bo) or ()
    return pools[0] if len(pools) == 1 else None


def validate_pool_registry(rule_rows) -> None:
    """校验 doc_flow_rule 规则行的池登记闭合。

    rule_rows: 可迭代，元素为 dict（含 source_bo / pool）或 (source_bo, pool)。
    违反任一条抛 ValueError：池无常量 / 池未登记到该 source_bo。
    """
    from meta.core.doc_flow_registry import all_pools, get_pools
    known_pools = all_pools()
    for row in rule_rows:
        if isinstance(row, dict):
            source_bo, pool = row.get("source_bo"), row.get("pool")
        else:
            source_bo, pool = row[0], row[1]
        if pool not in known_pools:
            raise ValueError(
                "doc_flow_rule 使用了未注册的池 {0!r}（source_bo={1!r}）；"
                "在 BO YAML doc_flow.pools 声明，或在 doc_flow_schema "
                "声明 POOL_* 常量".format(pool, source_bo))
        registered = get_pools(source_bo)
        if not registered:
            raise ValueError(
                "doc_flow_rule 的 source_bo {0!r} 未登记 POOLS_BY_SOURCE_BO"
                "（或该 BO YAML 的 doc_flow.pools）".format(source_bo))
        if pool not in registered:
            raise ValueError(
                "doc_flow_rule 的池 {0!r} 未登记到 source_bo {1!r}（已登记: {2}）"
                .format(pool, source_bo, list(registered)))


def _build_edge_meta() -> MetaObject:
    """构造边表 MetaObject（每次调用返回新实例，避免共享可变状态）。"""
    fields = [
        _f("id", FieldType.STRING, required=True,
           description="边 ID（uuid4 hex）"),
        _f("source_bo", FieldType.STRING, required=True,
           description="源业务对象类型（对标 VBFA.VBTYP_V）"),
        _f("source_id", FieldType.STRING, required=True,
           description="源对象 ID（对标 VBFA.VBELV）"),
        _f("source_item", FieldType.STRING, default="",
           description="源对象行项目（对标 VBFA.POSNV；头级派生为空串）"),
        _f("target_bo", FieldType.STRING, required=True,
           description="目标业务对象类型（对标 VBFA.VBTYP_N）"),
        _f("target_id", FieldType.STRING, required=True,
           description="目标对象 ID（对标 VBFA.VBELN）"),
        _f("target_item", FieldType.STRING, default="",
           description="目标对象行项目（对标 VBFA.POSNN）"),
        _f("quantity", FieldType.FLOAT, required=True,
           description="源行侧消耗量（本边导致源行被消耗多少，≥0；对标 RFMNG）"),
        _f("amount", FieldType.FLOAT, default=0,
           description="源行侧消耗金额（对标 RFWRT）"),
        _f("currency", FieldType.STRING, default="",
           description="金额币种（对标 WAERS）"),
        _f("unit", FieldType.STRING, default="",
           description="数量单位（对标 MEINS）"),
        _f("quantity_sign", FieldType.STRING, required=True, default="normal",
           description="normal=正向 / red=红字（Phase 1 恒 normal，Phase 2 启用红字）"),
        _f("rule_id", FieldType.STRING, required=True,
           description="复制规则 ID（对标 Copy Control 变体）"),
        _f("derived_at", FieldType.DATETIME,
           description="派生时间（对标 ERDAT，引擎写入 ISO 字符串）"),
        _f("derived_by", FieldType.STRING, default="",
           description="派生执行者（对标 ERNAM）"),
        _f("status", FieldType.STRING, required=True, default="active",
           description="active / reversed（Phase 2 起冲销引擎维护）"),
        _f("pool", FieldType.STRING, required=True, default="default",
           description="消耗池（§6.5：同池规则共享上限校验，异池各自独立）"),
        _f("tenant_id", FieldType.INTEGER, default=1,
           description="租户 ID（平台机制表，随源单据租户；存量默认 1）"),
        # Phase 0 预留（跨实例字段，Phase 1 恒空串）
        _f("source_instance_id", FieldType.STRING, default="",
           description="预留：源实例 ID（跨实例派生，Phase 3 启用）"),
        _f("target_instance_id", FieldType.STRING, default="",
           description="预留：目标实例 ID（跨实例派生，Phase 3 启用）"),
        _f("derive_key", FieldType.STRING, default="",
           description="预留：业务幂等键（调用方自定义去重维度，Phase 3 启用）"),
        # 单一事实模型（D5）：边类型 + 补偿指向
        _f("edge_kind", FieldType.STRING, required=True, default="normal",
           description="边类型：normal / counter / red_ink / reversal"),
        _f("reverses_edge_id", FieldType.STRING, default="",
           description="补偿边指向的被补偿边 ID（reversal 专用，补偿不可变历史）"),
        # 单一事实 D5/R-SF-08：结构化业务引用（编码/解码唯一入口 = doc_flow_identity）
        _f("biz_ref_type", FieldType.STRING, default="",
           description="结构化业务引用类型（doc_flow_edge/doc_line/document；空=legacy）"),
        _f("biz_ref_id", FieldType.STRING, default="",
           description="结构化业务引用 ID（编码由 doc_flow_identity 统一生成）"),
    ]

    indexes = [
        MetaIndex(
            fields=["source_bo", "source_id", "source_item",
                    "target_bo", "target_id", "target_item", "rule_id"],
            db_columns=["source_bo", "source_id", "source_item",
                        "target_bo", "target_id", "target_item", "rule_id"],
            name="uq_doc_flow_idem", unique=True,
            source=IndexSource.SCHEMA,
            description="7 元组幂等键（§3.0）：同源同规则同目标不可重复派生",
        ),
        MetaIndex(
            fields=["source_bo", "source_id", "status"],
            db_columns=["source_bo", "source_id", "status"],
            name="idx_doc_flow_source", source=IndexSource.SCHEMA,
            description="源侧消耗聚合（Σ 校验 / 消耗视图走此索引）",
        ),
        MetaIndex(
            fields=["target_bo", "target_id", "status"],
            db_columns=["target_bo", "target_id", "status"],
            name="idx_doc_flow_target", source=IndexSource.SCHEMA,
            description="目标侧追溯（查目标单由哪些源派生而来）",
        ),
        MetaIndex(
            fields=["source_bo", "source_id", "source_item", "status"],
            db_columns=["source_bo", "source_id", "source_item", "status"],
            name="idx_doc_flow_edges_src", source=IndexSource.SCHEMA,
            description="源行级已派生子查询（list_edges 按源行追溯 / 未结量按行聚合）",
        ),
        # A2（v677）：结构化身份/逆向/覆盖索引（全部 additive）
        MetaIndex(
            fields=["tenant_id", "biz_ref_type", "biz_ref_id", "status",
                    "edge_kind"],
            db_columns=["tenant_id", "biz_ref_type", "biz_ref_id", "status",
                        "edge_kind"],
            name="idx_doc_flow_edges_biz_ref", source=IndexSource.SCHEMA,
            description="结构化业务引用聚合（returned/returnable 原单行维度）",
        ),
        MetaIndex(
            fields=["tenant_id", "reverses_edge_id", "edge_kind", "status"],
            db_columns=["tenant_id", "reverses_edge_id", "edge_kind", "status"],
            name="idx_doc_flow_edges_reverses", source=IndexSource.SCHEMA,
            description="追加补偿/红字/反向边按原边聚合（reversible/red/counter）",
        ),
        MetaIndex(
            fields=["tenant_id", "source_bo", "source_id", "source_item",
                    "pool", "status", "quantity_sign"],
            db_columns=["tenant_id", "source_bo", "source_id", "source_item",
                        "pool", "status", "quantity_sign"],
            name="idx_doc_flow_edge_metrics", source=IndexSource.SCHEMA,
            description="消耗/指标聚合覆盖索引（metrics/query/list_sources）",
        ),
    ]

    return MetaObject(
        id=DOC_FLOW_EDGE_ID,
        name="单据流边",
        table_name=DOC_FLOW_EDGE_TABLE,
        description="单据流派生边（事实流水，append-only；唯一写入口 = derive 引擎）",
        fields=fields,
        indexes=indexes,
    )


def _build_consumed_view_meta() -> MetaObject:
    """构造消耗视图 MetaObject。

    按池分组（§3.4 v1.4 多池修订：异池消耗不串扰扣减）。
    红字分支（quantity_sign='red'）公式一次写对，Phase 2 激活——Phase 1
    恒 normal，等价于 Σ(quantity WHERE active)。
    """
    from meta.core.doc_flow_metrics import signed_active_sum_sql
    sql = (
        "SELECT tenant_id, source_bo, source_id, source_item, pool, "
        "{0} AS consumed_qty "
        "FROM doc_flow_edges "
        "GROUP BY tenant_id, source_bo, source_id, source_item, pool"
    ).format(signed_active_sum_sql())
    return MetaObject(
        id="doc_flow_consumed_view",
        name="单据流已消耗量视图",
        table_name=DOC_FLOW_CONSUMED_VIEW,
        description="按 (源行, 消耗池) 聚合的已消耗量；未结量 = 源行数量 − consumed_qty",
        object_type=ObjectType.VIEW,
        view_definition=sql,
    )


def ensure_doc_flow_edge_tables(data_source) -> int:
    """在指定库内建边表 + 索引 + 消耗视图（幂等，启动期调用）。

    走 sync_schema_from_meta（SchemaMigrator）：表存在则跳过、缺列则补、
    索引 CREATE INDEX IF NOT EXISTS —— 与应用 BO 补建表同一机制。

    边表是**平台机制表**（非业务 BO，不进 BO registry），故显式登记进
    表名安全白名单（table_name_validator），使引擎的边写路径通过校验。

    Returns:
        处理的元数据对象数（恒 2：边表 + 视图）。
    """
    from meta.core.schema_generator import sync_schema_from_meta
    from meta.core.table_name_validator import register_table_name

    register_table_name(DOC_FLOW_EDGE_TABLE)
    register_table_name(DOC_FLOW_CONSUMED_VIEW)
    return sync_schema_from_meta(
        data_source, [_build_edge_meta(), _build_consumed_view_meta()]
    )


def edge_table_exists(data_source) -> bool:
    """指定库内是否已存在边表（legacy 回归验收用：未启用实例应返回 False）。"""
    try:
        rows = data_source.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
            (DOC_FLOW_EDGE_TABLE,),
        ).fetchall()
    except Exception:  # noqa: BLE001 - 库不可读视为不存在
        return False
    return bool(rows)
