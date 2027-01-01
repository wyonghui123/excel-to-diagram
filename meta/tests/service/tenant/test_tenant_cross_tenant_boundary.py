# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 跨租户边界用例的夹具 DDL 保留 SQLite 建表语法，兼容连接在 PG 模式自动翻译
"""跨租户负向回归（2026-12-15 P0）。

OWASP Cross-Tenant Boundary Test 的服务层落地：用真实 SQLite 数据源 + `tenant_scope`
验证租户 1 读不到 / 改不到租户 2 的数据，租户 2 自身读写正常。
覆盖 2026-12-15 三轮审计修复的核心服务：
  B1 DocumentNumberService（序列 + 动态类型表）
  B2 ShipmentService（订单 / 交货单读取）
  B3 FulfillmentOrchestrationService（履约单 / 行联查）
  B4 WorkOrderClosureService（未清任务 / 工序 / 许可 / 物料 / 预留）
  B5 StoreDayCloseService（任务回查）
  B6 InventoryReservationService（预留查询 / 按来源释放 / SO 行联查）
  B7 WorkOrderService（工单/里程碑/许可/覆盖命中读写隔离）
  B8 SerialNumberService（按号查历史 / 主档回查 / 单据链接计数）
  B9 HandlingUnitService（容器按号查找 / 内容与子容器读取）
  B10 repository_support（require_row / load_children 通用读写骨架）
  B11 WorkExecutionService（任务 / 仓内任务读写隔离）
  B12 CustomerInvoiceService（抬头 / 发货单回查隔离）
  B13 SalesOrderFulfillmentService（订单 / 计划行 / 履约行 / 组合件结构隔离）
  B14 TransferOrderService（调拨抬头 / 行汇总 / 反向单调拨回查隔离）
  B15 SubcontractService（委外累计净收 JOIN 聚合隔离）
  B16 InternalIsoMatchService（跨法人 pair 上下文 / 发票 / 行履约隔离）
  B17 HuConsistencyService（HU 一致性扫描按租户收敛）
  B18 InventoryPostingService（库存过账 / 余额重建隔离）
  B19 InternalIsoPairingService（内部购销配对读取 / 传播写回）
  B20 approval_policy_admin_service（审批策略三表读写隔离）
  B21 TransportExecutionService（月台交接 / 趟次 / 上架前置隔离）
  B22 ImportStagingService（导入暂存行落库 / 汇总 / 回写隔离）
  B23 ServiceAcceptanceService（验收事件 / 计划行回写 / 履约行推进隔离）
  B24 PickupService（提货单查找 / 核销流水 / 履约行回写隔离）
  B25 PurchaseContractGuardService（合同 / 合同行 / 期次引用隔离）
  B26 附件平台（附件 / 链接 / 目标存在性 / 软删隔离）
  B27 job_run_store（作业 run / 触发器租户隔离 + 调度器平台路径）
  B28 SalesContractGuardService（合同 / 合同行 / 期次读写隔离）
  B29 TransferOrderGuardService（调拨抬头 / 行 / 未清余额隔离）
  B30 SalesQuotationGuardService（报价 / 行号 / 转单 / 过期隔离）
  B31 PurchaseOrderGuardService（需求分配反冲 / 删除校验隔离）
  B32 DemandTraceService（需求线索读写 / 追溯 / 关闭隔离）
  B33 HuProjectionService（容器投影加载 / 重建 / 回写隔离）
  B34 InventoryIssueService（出库行 / 分配上限 / 序列链接 / 解除分配隔离）
  B35 FulfillmentOrderLineService（履约单/行读取 / 在建量 / 拆行序号 / 建行隔离）
  B36 RetailTransactionService（班次 / 商品主数据读取隔离 + 缺表 fail-open）
  B37 TransferShipmentService（发货单头行 / 调拨单 / 调拨行隔离）
  B38 ProjectStructureBaselineService（项目校验 / 基线读取 / 刷新 / 建基线隔离）
  B39 TransportAppointmentService（预约读取 / 冲突窗口 / 状态推进隔离）
  B40 trace_link_service（序列 / 容器链接幂等判定与写入隔离）
  B41 BatchTraceService（批次 / 序列 / 容器 / 单据 / 事件双向追溯隔离）
  B42 TransferOrderFromAllocationService（分配 / 需求行 / 物料组 / 回写隔离）
  B43 ReceiptPostingMixin（完工量 / 服务额度 / 验收金额 / 行过账隔离）
  B44 ReceiptInventoryPostingMixin（服务物料 / 项目归属 / 计划行回写隔离）
  B45 InvoiceCreditMixin（可贷行 / 已贷汇总 / 退货量 / 已开票量隔离）
  B46 InvoicePersistenceMixin（抬头行落库 / 状态写入 / 来源策略可见性隔离）
  B47 document_extraction.metrics（指标 / 通道 / 失败码 / STP 隔离）
  B48 ReceiptAllocationMixin（PO 分配 / 收货净量 / 反向分配隔离）
  B49 ReceiptLookupMixin & ReceiptHeaderMetaMixin（订单 / 计划行 / 抬头 / 类型读取隔离）
  B50 ReceiptLineMixin（供应商关系 / 入库库位 / 无单开关隔离）
  B51 ReceiptCreationMixin（抬头与行落库租户归属）
  B52 ReceiptReversePrepareMixin（发运 / 交付 / 退货流水读取隔离）
  B53 receipt_actions（计划行取行 / 计划行边写入隔离）
  B54 ReceiptCancelReverseMixin（红冲存在性 / 原单行置反隔离）
  B55 RuleHoldService（挂起应用 / 释放 / 查询隔离）
  B56 StockAvailabilityService（余额 / 预留 / 批次 / 库位 / 快照新鲜度隔离）
  B57 InventoryCountService（盘点单加载 / 物料回查 / 差异调整单更正隔离）
  B58 InventoryAdjustmentService（调整单加载 / 红冲存在性 / 来源回查 / 物料回查隔离）
  B59 LaborService（资源 / 任务回查 / 幂等键查找 / 工时落库归属隔离）
  B60 project_task_guard（任务加载 / 归属校验 / 工程活动计数 / 引用统计隔离）
  B61 InventoryAgingService（库龄报表 / FIFO 明细钻取隔离）
  B62 AssetTaskService（任务 / 资产 / 设备 / 事件 / 异常读取与投影写回隔离）
  B63 TerritoryGuardService（父链上溯 / 子树层级重算 / 层级落库 / 区域状态校验隔离）
  B64 FulfillmentOrderService（来源订单 / 客户回查 / 编号生成 / 落库归属隔离）
  B65 SalesQuotationAmountService（报价抬头读取 / 行与抬头金额回写隔离）
  B66 SalesQuotationPricingService（配置快照 / 报价抬头 / 取价写回隔离）
  B67 LaborCostingService（资源角色 / 费率卡 / 费率行取价隔离）
  B68 InventoryIssueFromAllocationService（需求分配 / 需求行 / 出库类型读取隔离）
  B69 DeliverySlotService（时段查询 / 容量预留与释放隔离）
  B70 HuEventService（HU 事件幂等查询 / 写入归属隔离）
  B71 BatchWriteService（批次查找 / 物料基本单位与保质期隔离）
  B72 TaskDependencyService（依赖查重 / 物化 / 前置任务查询隔离）
  B73 InternalIsoGuardInterceptor（采购/销售锚点行跨租户不可见）
  B74 TaskGroupService（派工包读写 / 作业区校验 / 进度聚合隔离）
  B75 StockingTypePolicy（库位用途隔离 + 共享段用途矩阵放行）
  B76 WorkOrderExecutionService（工单桥接来源与工序读取隔离）
  B77 FulfillmentQtyMaterializer（履约数量物化读写 / 通道流水聚合隔离）
  B78 derived_rollup（派生汇总读取抬头行 / 回写状态隔离）
  B79 status_projection（状态投影读取子实体与回写父状态隔离）
  B80 number_sequence_engine（编号序列取号 / 预览按租户隔离）
  B81 fulfillment_source_profile（来源配置读取与解析按租户隔离）
  B82 QualityInspectionService（控制参数/计划行/收货行/委外回写联查隔离）
  B83 pii_backfill_service（存量加密回填跨租户隔离 + 状态表共享放行）
  B84 qty_counter（累计量条件更新 / 余额回读按租户收敛）
  B85 ServiceInvoiceService（已开票守卫 / 行类型 / 客户账户回查隔离）
  B86 CustomerConsignmentService（站点余额解析 / 物料基本单位回查隔离）
  B87 AssetLifecycleService（单据序列链接 / 未关闭工单计数隔离）
  B88 InvoiceConsumptionMixin（客户寄售消耗抬头与行读取隔离）
  B89 invoice_pricing_adapter（开票定价模式控制参数读取隔离）
  B90 ShipmentService（取号就绪探测 / 单据类型分类读取收敛）
  B91 PartyAddressService（默认地址联查 / 客户档案伙伴回查隔离）
  B92 PurchaseOrderFulfillmentService（采购抬头读取 / 行统计计划联查隔离）
  B93 retail_posting（零售过账库存单据 / 门店组织回查隔离）
  B94 retail_return_posting（退货单头查找 / 行号取号隔离）
  B95 attachment_service（未引用字节清理回查按租户收敛）
  B96 requisition_po_conversion（采购申请读取 / 已分配量汇总隔离）
  B97 sales_quotation_conversion_service（报价转化联查 / 累计转化量隔离）
  B98 subcontract_pricing_service（委外费率联查取价按租户隔离）
  B99 AmountRecalcService（抬头读取 / 行 id 回查按租户收敛）
  B100 document_extraction.resolvers（税号解析 / 供应商关系与账户联查隔离）
  B101 document_extraction.compliance（同票 identity 行查询按租户收敛）
  B102 document_extraction.pool（票头字段读取按租户收敛）
  B103 PurchasePricingService（累计量 / 最近采购单取价联查隔离）
  B104 computation_service（委外进度 PO 汇总 / 已结算发票联查隔离）
  B105 CustomerConsignmentService（已开票引用检查按租户收敛）
  B106 customer_invoice.common（血缘行与事实边诊断隔离）
  B107 InvoiceConsumptionMixin（寄售消耗已开票量聚合隔离）
  B108 InvoiceGuardMixin（有效核销存在性检查隔离）
  B109 InvoiceLifecycleMixin（取消应收期次按租户收敛）
  B110 InvoiceBillingMixin（订单派生开票状态读写隔离）
  B111 ScheduleSourceMixin（到期期次清单双路径联查隔离）
  B112 document_extraction.queue（任务读取 / 领取 / 超时回收租户隔离与系统作用域旁路）
  B113 access_audit_query_service（PII 访问审计查询按租户收敛）
  B114 OrgContextResolver（项目 / 订单行 / 订单唯一行组织解析隔离）
  B115 PermissionAuditService（用户权限摘要关联路径隔离）
  B116 PermissionService（组织角色与权限码旧路径隔离）
  B117 InventoryAgingService（FIFO 首个入库日 CTE 按租户收敛）
  B118 reverse_consumption（来源行已消费量两表 JOIN 隔离）
  B119 SalespersonService（主销售员解析 assignments/salespersons 隔离）
  B120 SalesOrderGuardService（订单行发票引用查询隔离）
  B121 SupplierUninvoicedInvoiceGenerator（供应商科目解析 party_relations/vendor_accounts 隔离）
  B122 PolicyMixin（服务验收二单匹配 schedules/lines 隔离）
  B123 WaveAllocationService（默认暂存库位 locations/location_classes 隔离）
  B124 OrgScopeService（组织子树递归 CTE 隔离）
  B125 child_task（任务复用查找按租户收敛）
"""

from __future__ import annotations

import os

os.environ.setdefault("ALLOW_RAW_SQL", "1")

import pytest

from meta.core import tenancy
from meta.core.datasource import get_data_source
from meta.core.inventory_constants import STATUS_OPEN, STATUS_PARTIALLY_FULFILLED
from meta.core.tenant_context import tenant_scope
from meta.services import fulfillment_orchestration_service as fos
from meta.services import shipment_service as ship_mod
from meta.services import store_day_close_service as sdc
from meta.services import work_order_closure_service as woc

pytestmark = pytest.mark.unit


def _ds(tmp_path, name):
    from meta.tests.pg_test_support import make_ds
    return make_ds(tmp_path, name)


# ---------------------------------------------------------------------------
# B1 DocumentNumberService
# ---------------------------------------------------------------------------

def test_document_number_and_type_table_cross_tenant_isolated(tmp_path):
    from meta.services.document_number_service import DocumentNumberService

    ds = _ds(tmp_path, 'docnum_tenant.db')
    with ds.transaction():
        ds.execute('CREATE TABLE number_sequences (id INTEGER PRIMARY KEY, '
                   'code TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute('CREATE TABLE contract_types (id INTEGER PRIMARY KEY, '
                   'number_sequence_id INTEGER, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute("INSERT INTO number_sequences (id, code, tenant_id) "
                   "VALUES (11, 'SO', 1)")
        ds.execute("INSERT INTO number_sequences (id, code, tenant_id) "
                   "VALUES (22, 'SO', 2)")
        ds.execute('INSERT INTO contract_types (id, number_sequence_id, tenant_id) '
                   'VALUES (101, 11, 1)')
        ds.execute('INSERT INTO contract_types (id, number_sequence_id, tenant_id) '
                   'VALUES (202, 22, 2)')

    svc = DocumentNumberService(ds)
    config = {'type_table': 'contract_types', 'type_field': 'contract_type_id',
              'no_field': 'order_no', 'date_field': 'order_date'}

    with tenant_scope(1):
        assert svc._resolve_sequence_by_code('SO') == 11
        assert svc._resolve_sequence_id('order', config, {'contract_type_id': 202}) is None
        assert svc._resolve_sequence_id('order', config, {'contract_type_id': 101}) == 11
    with tenant_scope(2):
        assert svc._resolve_sequence_by_code('SO') == 22
        assert svc._resolve_sequence_id('order', config, {'contract_type_id': 202}) == 22
        assert svc._resolve_sequence_id('order', config, {'contract_type_id': 101}) is None


# ---------------------------------------------------------------------------
# B2 ShipmentService
# ---------------------------------------------------------------------------

def test_shipment_order_and_header_cross_tenant_isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(ship_mod, '_header_table', lambda: 'deliveries')
    monkeypatch.setattr(ship_mod, '_order_table', lambda: 'sales_orders')

    ds = _ds(tmp_path, 'shipment_tenant.db')
    with ds.transaction():
        ds.execute('CREATE TABLE sales_orders (id INTEGER PRIMARY KEY, order_no TEXT, '
                   'org_id INTEGER, order_date TEXT, status TEXT, '
                   'ship_to_party_id INTEGER, ship_to_address_text TEXT, '
                   'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute('CREATE TABLE deliveries (id INTEGER PRIMARY KEY, delivery_no TEXT, '
                   'status TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute("INSERT INTO sales_orders (id, order_no, status, tenant_id) "
                   "VALUES (1, 'SO-T2', 'open', 2)")
        ds.execute("INSERT INTO sales_orders (id, order_no, status, tenant_id) "
                   "VALUES (2, 'SO-T1', 'open', 1)")
        ds.execute("INSERT INTO deliveries (id, delivery_no, status, tenant_id) "
                   "VALUES (1, 'DN-T1', 'draft', 1)")
        ds.execute("INSERT INTO deliveries (id, delivery_no, status, tenant_id) "
                   "VALUES (2, 'DN-T2', 'draft', 2)")

    svc = object.__new__(ship_mod.ShipmentService)
    svc.ds = ds

    with tenant_scope(1):
        assert svc._load_order(1) is None
        assert svc._load_order(2)['order_no'] == 'SO-T1'
        with pytest.raises(ship_mod.ShipmentError) as exc:
            svc._require_header(2)
        assert exc.value.rule == 'DN_NOT_FOUND'
        assert svc._require_header(1)['delivery_no'] == 'DN-T1'

    with tenant_scope(2):
        assert svc._load_order(1)['order_no'] == 'SO-T2'
        assert svc._require_header(2)['delivery_no'] == 'DN-T2'


# ---------------------------------------------------------------------------
# B3 FulfillmentOrchestrationService
# ---------------------------------------------------------------------------

def test_fulfillment_order_and_lines_cross_tenant_isolated(tmp_path):
    ds = _ds(tmp_path, 'fulfillment_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE %s (id INTEGER PRIMARY KEY, fulfillment_no TEXT, '
            'order_id INTEGER, site_id INTEGER, fulfillment_type TEXT, '
            'status TEXT, workflow_run_id TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)' % fos.ORDERS_TABLE)
        ds.execute(
            'CREATE TABLE %s (id INTEGER PRIMARY KEY, fulfillment_line_no TEXT, '
            'fulfillment_order_id INTEGER, item_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)' % fos.LINES_TABLE)
        ds.execute(
            'CREATE TABLE %s (id INTEGER PRIMARY KEY, item_type TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)' % fos.ITEMS_TABLE)
        ds.execute(
            'INSERT INTO %s (id, fulfillment_no, fulfillment_type, status, tenant_id) '
            "VALUES (1, 'FO-T2', 'delivery', 'draft', 2)" % fos.ORDERS_TABLE)
        ds.execute(
            'INSERT INTO %s (id, fulfillment_no, fulfillment_type, status, tenant_id) '
            "VALUES (2, 'FO-T1', 'delivery', 'draft', 1)" % fos.ORDERS_TABLE)
        ds.execute(
            'INSERT INTO %s (id, item_type, tenant_id) '
            "VALUES (50, 'physical', 2)" % fos.ITEMS_TABLE)
        ds.execute(
            'INSERT INTO %s (id, item_type, tenant_id) '
            "VALUES (60, 'service', 1)" % fos.ITEMS_TABLE)
        ds.execute(
            'INSERT INTO %s (id, fulfillment_line_no, fulfillment_order_id, item_id, tenant_id) '
            "VALUES (10, 'FL-T2', 1, 50, 2)" % fos.LINES_TABLE)
        ds.execute(
            'INSERT INTO %s (id, fulfillment_line_no, fulfillment_order_id, item_id, tenant_id) '
            "VALUES (20, 'FL-T1', 2, 60, 1)" % fos.LINES_TABLE)

    svc = object.__new__(fos.FulfillmentOrchestrationService)
    svc.ds = ds

    with tenant_scope(1):
        with pytest.raises(fos.OrchestrationStartError):
            svc._load_order(1)
        assert svc._load_order(2)['fulfillment_no'] == 'FO-T1'
        lines, _ = svc._load_lines(1)
        assert lines == []
        lines_t1, _ = svc._load_lines(2)
        assert [line['fulfillment_line_no'] for line in lines_t1] == ['FL-T1']
        assert lines_t1[0]['item_type'] == 'service'

    with tenant_scope(2):
        assert svc._load_order(1)['fulfillment_no'] == 'FO-T2'
        lines_t2, source = svc._load_lines(1)
        assert [line['fulfillment_line_no'] for line in lines_t2] == ['FL-T2']
        assert source == 'items.item_type'


# ---------------------------------------------------------------------------
# B4 WorkOrderClosureService
# ---------------------------------------------------------------------------

def test_work_order_closure_queries_cross_tenant_isolated(tmp_path):
    ds = _ds(tmp_path, 'work_order_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE %s (id INTEGER PRIMARY KEY, code TEXT, status TEXT, '
            'doc_ref TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)' % woc.TASK_TABLE)
        ds.execute(
            'CREATE TABLE %s (id INTEGER PRIMARY KEY, seq INTEGER, '
            'operation_name TEXT, status TEXT, work_order_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)' % woc.OPERATION_TABLE)
        ds.execute(
            'CREATE TABLE %s (id INTEGER PRIMARY KEY, permit_no TEXT, status TEXT, '
            'work_order_id INTEGER, tenant_id INTEGER NOT NULL DEFAULT 1)' % woc.PERMIT_TABLE)
        ds.execute(
            'CREATE TABLE %s (id INTEGER PRIMARY KEY, line_no INTEGER, '
            'component_item_id INTEGER, qty_issued REAL, qty_returned REAL, '
            'work_order_id INTEGER, tenant_id INTEGER NOT NULL DEFAULT 1)' % woc.COMPONENT_TABLE)
        ds.execute(
            'CREATE TABLE %s (id INTEGER PRIMARY KEY, source_line_id INTEGER, '
            'status TEXT, source_doc_type TEXT, source_doc_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)' % woc.RESERVATION_TABLE)

        ds.execute(
            "INSERT INTO %s (id, code, status, doc_ref, tenant_id) "
            "VALUES (1, 'T-T2', 'pending', 'work_order:99', 2)" % woc.TASK_TABLE)
        ds.execute(
            "INSERT INTO %s (id, seq, operation_name, status, work_order_id, tenant_id) "
            "VALUES (1, 10, 'op', 'pending', 99, 2)" % woc.OPERATION_TABLE)
        ds.execute(
            "INSERT INTO %s (id, permit_no, status, work_order_id, tenant_id) "
            "VALUES (1, 'PM-T2', 'approved', 99, 2)" % woc.PERMIT_TABLE)
        ds.execute(
            'INSERT INTO %s (id, line_no, component_item_id, qty_issued, qty_returned, '
            'work_order_id, tenant_id) VALUES (1, 10, 501, 5, 0, 99, 2)'
            % woc.COMPONENT_TABLE)
        ds.execute(
            "INSERT INTO %s (id, source_line_id, status, source_doc_type, "
            "source_doc_id, tenant_id) VALUES (1, 10, ?, 'work_order', 99, 2)"
            % woc.RESERVATION_TABLE, [STATUS_OPEN])

    svc = object.__new__(woc.WorkOrderClosureService)
    svc.ds = ds

    with tenant_scope(1):
        assert svc._pending_tasks(99) == []
        assert svc._pending_operations(99) == []
        assert svc._open_permits(99) == []
        assert svc._open_materials(99) == []
        assert svc._open_reservations(99) == []

    with tenant_scope(2):
        assert len(svc._pending_tasks(99)) == 1
        assert len(svc._pending_operations(99)) == 1
        assert len(svc._open_permits(99)) == 1
        assert len(svc._open_materials(99)) == 1
        assert len(svc._open_reservations(99)) == 1


# ---------------------------------------------------------------------------
# B5 StoreDayCloseService
# ---------------------------------------------------------------------------

def test_store_day_close_task_lookup_cross_tenant_isolated(tmp_path):
    ds = _ds(tmp_path, 'day_close_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE %s (id INTEGER PRIMARY KEY, origin_key TEXT, status TEXT, '
            'created_at TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)' % sdc.TASK_TABLE)
        ds.execute(
            'INSERT INTO %s (id, origin_key, status, created_at, tenant_id) '
            "VALUES (7, 'day_close:2', 'pending', '2026-01-01', 2)" % sdc.TASK_TABLE)
        ds.execute(
            'INSERT INTO %s (id, origin_key, status, created_at, tenant_id) '
            "VALUES (8, 'day_close:2', 'pending', '2026-01-02', 1)" % sdc.TASK_TABLE)

    svc = object.__new__(sdc.StoreDayCloseService)
    svc.ds = ds

    with tenant_scope(1):
        assert svc._task_id('day_close:2') == '8'
    with tenant_scope(2):
        assert svc._task_id('day_close:2') == '7'


# ---------------------------------------------------------------------------
# B6 InventoryReservationService
# ---------------------------------------------------------------------------

def test_inventory_reservation_cross_tenant_isolated(tmp_path):
    from meta.core.inventory_errors import InventoryError
    from meta.services import inventory_reservation_service as irs

    ds = _ds(tmp_path, 'reservation_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE inventory_reservations ('
            'id INTEGER PRIMARY KEY, reservation_key TEXT, '
            'location_id INTEGER, batch_id INTEGER, org_id INTEGER, '
            'demand_object_type TEXT, demand_object_id INTEGER, '
            'demand_line_id INTEGER, status TEXT, qty_reserved REAL DEFAULT 0, '
            'qty_fulfilled REAL DEFAULT 0, source_doc_type TEXT, '
            'source_doc_id INTEGER, remark TEXT, updated_at TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE sales_orders (id INTEGER PRIMARY KEY, org_id INTEGER, '
            'status TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE sales_order_lines (id INTEGER PRIMARY KEY, '
            'order_id INTEGER, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO inventory_reservations (id, reservation_key, "
            "demand_object_type, demand_object_id, demand_line_id, status, "
            "qty_reserved, qty_fulfilled, source_doc_type, source_doc_id, "
            "tenant_id) VALUES (1, 'K-T2', 'sales_order_line', 88, 501, ?, "
            "10, 2, 'sales_order', 7, 2)", [STATUS_OPEN])
        ds.execute(
            "INSERT INTO inventory_reservations (id, reservation_key, "
            "demand_object_type, demand_object_id, demand_line_id, status, "
            "qty_reserved, qty_fulfilled, source_doc_type, source_doc_id, "
            "tenant_id) VALUES (2, 'K-T1', 'sales_order_line', 88, 501, ?, "
            "10, 2, 'sales_order', 7, 1)", [STATUS_OPEN])
        ds.execute("INSERT INTO sales_orders (id, org_id, status, tenant_id) "
                   "VALUES (1, 100, 'open', 2)")
        ds.execute("INSERT INTO sales_orders (id, org_id, status, tenant_id) "
                   "VALUES (2, 200, 'open', 1)")
        ds.execute('INSERT INTO sales_order_lines (id, order_id, tenant_id) '
                   'VALUES (10, 1, 2)')
        ds.execute('INSERT INTO sales_order_lines (id, order_id, tenant_id) '
                   'VALUES (20, 2, 1)')

    svc = irs.InventoryReservationService(ds)

    with tenant_scope(1):
        assert svc._by_key('K-T2') is None
        assert svc._by_key('K-T1')['id'] == 2
        with pytest.raises(InventoryError):
            svc._load(1)
        assert svc._load(2)['id'] == 2
        active = svc._active_by_demand('sales_order_line', 88)
        assert [row['id'] for row in active] == [2]
        assert svc._load_sales_order_line(10) is None
        assert svc._load_sales_order_line(20)['header_org_id'] == 200
        assert svc.release_by_source('sales_order', 7, reason='串租户检查') == 1

    with tenant_scope(2):
        assert svc._by_key('K-T2')['id'] == 1
        assert [row['id'] for row in svc._active_by_demand('sales_order_line', 88)] == [1]
        assert svc._load_sales_order_line(10)['header_org_id'] == 100
        assert svc._load_sales_order_line(20) is None
        # 租户 1 的按来源释放不得影响到租户 2 的预留
        with pytest.raises(InventoryError):
            svc._load(2)
        assert svc._load(1)['status'] == STATUS_OPEN


# ---------------------------------------------------------------------------
# B7 WorkOrderService
# ---------------------------------------------------------------------------

def test_work_order_cross_tenant_isolated(tmp_path):
    from meta.services import work_order_service as wos

    ds = _ds(tmp_path, 'work_order_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE work_orders (id INTEGER PRIMARY KEY, '
            'work_order_no TEXT, status TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE sla_milestones (id INTEGER PRIMARY KEY, '
            'work_order_id INTEGER, milestone_type TEXT, state TEXT, '
            'due_at TEXT, warn_at TEXT, started_at TEXT, '
            'paused_total_minutes INTEGER, completed_at TEXT, '
            'warned_at TEXT, breached_at TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE work_order_permits (id INTEGER PRIMARY KEY, '
            'work_order_id INTEGER, permit_no TEXT, status TEXT, '
            'returned_by TEXT, returned_at TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE sla_coverages (id INTEGER PRIMARY KEY, name TEXT, '
            'org_id INTEGER, calendar_id INTEGER, start_date TEXT, '
            'end_date TEXT, active INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE sla_coverage_rules (id INTEGER PRIMARY KEY, '
            'coverage_id INTEGER, severity TEXT, channel TEXT, '
            'first_response_minutes INTEGER, '
            'first_response_warn_minutes INTEGER, '
            'resolution_minutes INTEGER, resolution_warn_minutes INTEGER, '
            'seq INTEGER, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO work_orders (id, work_order_no, status, tenant_id) "
            "VALUES (1, 'WO-202612-0009', 'In Progress', 2)")
        ds.execute(
            "INSERT INTO sla_milestones (id, work_order_id, milestone_type, "
            "state, tenant_id) VALUES (1, 1, 'resolution', 'Running', 2)")
        ds.execute(
            "INSERT INTO work_order_permits (id, work_order_id, permit_no, "
            "status, tenant_id) VALUES (1, 1, 'PT-1', 'issued', 2)")
        ds.execute(
            "INSERT INTO sla_coverages (id, name, org_id, calendar_id, "
            "start_date, end_date, active, tenant_id) "
            "VALUES (1, 'T2 Sla', NULL, NULL, NULL, NULL, 1, 2)")
        ds.execute(
            "INSERT INTO sla_coverage_rules (id, coverage_id, severity, "
            "channel, seq, tenant_id) VALUES (1, 1, 'high', NULL, 1, 2)")

    svc = wos.WorkOrderService(ds)

    with tenant_scope(1):
        with pytest.raises(wos.WorkOrderError):
            svc._require_work_order(1)
        assert svc._load_milestones(1) == []
        with pytest.raises(wos.WorkOrderError):
            svc.revoke_permit(1)
        match = svc.match_coverage({'severity': 'high'})
        assert match.get('coverage') is None
        # 租户 1 取号不得把租户 2 的单号算进序号
        new_no = svc._next_work_order_no()
        assert new_no.endswith('-%04d' % 1)
        new_id = svc._insert('work_orders', {
            'work_order_no': new_no, 'status': 'New'})
        stamped = ds.query(
            'SELECT tenant_id FROM work_orders WHERE id = ?', [new_id])
        assert stamped[0]['tenant_id'] == 1

    with tenant_scope(2):
        assert svc._require_work_order(1)['work_order_no'] == 'WO-202612-0009'
        assert [row['id'] for row in svc._load_milestones(1)] == [1]
        match = svc.match_coverage({'severity': 'high'})
        assert match.get('coverage', {}).get('id') == 1
        # 租户 1 的作废尝试不得影响租户 2 的许可
        still = ds.query(
            'SELECT status FROM work_order_permits WHERE id = ?', [1])
        assert still[0]['status'] == 'issued'
        assert svc._next_work_order_no().endswith('-0010')
        svc.revoke_permit(1)
        revoked = ds.query(
            'SELECT status FROM work_order_permits WHERE id = ?', [1])
        assert revoked[0]['status'] == 'cancelled'


# ---------------------------------------------------------------------------
# B8 SerialNumberService
# ---------------------------------------------------------------------------

def test_serial_number_cross_tenant_isolated(tmp_path):
    from meta.services.serial_number_service import (
        SerialNumberError, SerialNumberService)

    ds = _ds(tmp_path, 'serial_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE serial_numbers (id INTEGER PRIMARY KEY, '
            'item_id INTEGER, org_id INTEGER, serial_no TEXT, '
            'usage_status TEXT, quality_status TEXT, '
            'current_location_id INTEGER, batch_id INTEGER, '
            'parent_serial_id INTEGER, relation_type TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE serial_transactions (id INTEGER PRIMARY KEY, '
            'serial_id INTEGER, txn_type TEXT, org_id INTEGER, '
            'doc_type TEXT, doc_id INTEGER, line_id INTEGER, txn_date TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE document_serial_links (id INTEGER PRIMARY KEY, '
            'serial_id INTEGER, doc_type TEXT, doc_id INTEGER, '
            'line_id INTEGER, direction TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO serial_numbers (id, item_id, org_id, serial_no, "
            "usage_status, quality_status, tenant_id) "
            "VALUES (1, 10, 100, 'SN-T2', 'in_stores', 'unrestricted', 2)")
        ds.execute(
            "INSERT INTO serial_numbers (id, item_id, org_id, serial_no, "
            "usage_status, quality_status, tenant_id) "
            "VALUES (2, 10, 100, 'SN-T1', 'in_stores', 'unrestricted', 1)")
        ds.execute(
            "INSERT INTO serial_transactions (id, serial_id, txn_type, "
            "org_id, doc_type, doc_id, line_id, txn_date, tenant_id) "
            "VALUES (1, 1, 'create', 100, NULL, NULL, NULL, "
            "'2026-12-01', 2)")
        ds.execute(
            "INSERT INTO document_serial_links (id, serial_id, doc_type, "
            "doc_id, line_id, direction, tenant_id) "
            "VALUES (1, 1, 'shipment', 77, 5, 'out', 2)")

    svc = SerialNumberService(ds)

    with tenant_scope(1):
        assert svc._find_serial(10, 100, 'SN-T2') is None
        assert svc._find_serial(10, 100, 'SN-T1')['id'] == 2
        with pytest.raises(SerialNumberError):
            svc.trace_serial('SN-T2')
        traced = svc.trace_serial('SN-T1')
        assert [m['serial']['id'] for m in traced['matches']] == [2]
        assert svc.line_link_count('shipment', 5) == 0

    with tenant_scope(2):
        assert svc._find_serial(10, 100, 'SN-T2')['id'] == 1
        traced = svc.trace_serial('SN-T2')
        assert [m['serial']['id'] for m in traced['matches']] == [1]
        assert len(traced['matches'][0]['transactions']) == 1
        assert svc.line_link_count('shipment', 5) == 1


# ---------------------------------------------------------------------------
# B9 HandlingUnitService
# ---------------------------------------------------------------------------

def test_handling_unit_cross_tenant_isolated(tmp_path):
    from meta.services.handling_unit_service import HandlingUnitService

    ds = _ds(tmp_path, 'handling_unit_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE handling_units (id INTEGER PRIMARY KEY, '
            'hu_no TEXT, org_id INTEGER, parent_hu_id INTEGER, '
            'root_hu_id INTEGER, status TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE handling_unit_items (id INTEGER PRIMARY KEY, '
            'hu_id INTEGER, content_type TEXT, child_hu_id INTEGER, '
            'item_id INTEGER, qty REAL, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO handling_units (id, hu_no, org_id, parent_hu_id, "
            "root_hu_id, status, tenant_id) "
            "VALUES (1, 'HU-T2', 100, NULL, 1, 'open', 2)")
        ds.execute(
            "INSERT INTO handling_units (id, hu_no, org_id, parent_hu_id, "
            "root_hu_id, status, tenant_id) "
            "VALUES (2, 'HU-T1', 100, NULL, 2, 'open', 1)")
        ds.execute(
            "INSERT INTO handling_units (id, hu_no, org_id, parent_hu_id, "
            "root_hu_id, status, tenant_id) "
            "VALUES (3, 'HU-T2-CHILD', 100, 1, 1, 'open', 2)")
        ds.execute(
            "INSERT INTO handling_unit_items (id, hu_id, content_type, "
            "child_hu_id, item_id, qty, tenant_id) "
            "VALUES (1, 1, 'hu', 3, NULL, 0, 2)")
        ds.execute(
            "INSERT INTO handling_unit_items (id, hu_id, content_type, "
            "child_hu_id, item_id, qty, tenant_id) "
            "VALUES (2, 2, 'hu', NULL, 10, 5, 1)")

    svc = HandlingUnitService(ds)

    with tenant_scope(1):
        assert svc._find_hu('HU-T2', 100) is None
        assert svc._find_hu('HU-T1', 100)['id'] == 2
        assert svc._children(1) == []
        contents = svc._contents(2)
        assert [row['id'] for row in contents] == [2]

    with tenant_scope(2):
        assert svc._find_hu('HU-T2', 100)['id'] == 1
        assert [row['id'] for row in svc._contents(1)] == [1]
        assert [row['child_hu_id'] for row in svc._children(1)] == [3]
        assert svc._contents(2) == []


# ---------------------------------------------------------------------------
# B10 repository_support
# ---------------------------------------------------------------------------

def test_repository_support_cross_tenant_isolated(tmp_path):
    from meta.core.repository_support import load_children, require_row

    class _NotFound(LookupError):
        def __init__(self, message, field_name='', **kwargs):
            super().__init__(message)
            self.field_name = field_name
            self.extra = kwargs

    ds = _ds(tmp_path, 'repository_support_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE sales_order_lines (id INTEGER PRIMARY KEY, '
            'item_id INTEGER, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute("INSERT INTO items (id, name, tenant_id) "
                   "VALUES (1, 'T2', 2)")
        ds.execute("INSERT INTO items (id, name, tenant_id) "
                   "VALUES (2, 'T1', 1)")
        ds.execute("INSERT INTO sales_order_lines (id, item_id, tenant_id) "
                   "VALUES (1, 1, 2)")
        ds.execute("INSERT INTO sales_order_lines (id, item_id, tenant_id) "
                   "VALUES (2, 2, 1)")

    with tenant_scope(1):
        with pytest.raises(_NotFound):
            require_row(ds, 'items', 1, error=_NotFound, field='id',
                        not_found='不存在')
        assert require_row(ds, 'items', 2, error=_NotFound, field='id',
                           not_found='不存在')['name'] == 'T1'
        assert [r['id'] for r in load_children(
            ds, 'sales_order_lines', 'item_id', 2)] == [2]
        assert load_children(ds, 'sales_order_lines', 'item_id', 1) == []
    with tenant_scope(2):
        assert require_row(ds, 'items', 1, error=_NotFound, field='id',
                           not_found='不存在')['name'] == 'T2'
        assert [r['id'] for r in load_children(
            ds, 'sales_order_lines', 'item_id', 1)] == [1]


# ---------------------------------------------------------------------------
# B11 WorkExecutionService
# ---------------------------------------------------------------------------

def test_work_execution_cross_tenant_isolated(tmp_path):
    from meta.core.inventory_errors import InventoryError
    from meta.services.work_execution_service import WorkExecutionService

    ds = _ds(tmp_path, 'work_execution_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE tasks (id INTEGER PRIMARY KEY, task_no TEXT, '
            'status TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE warehouse_tasks (id INTEGER PRIMARY KEY, '
            'task_id INTEGER, from_location_id INTEGER, '
            'to_location_id INTEGER, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute("INSERT INTO tasks (id, task_no, status, tenant_id) "
                   "VALUES (1, 'T-T2', 'open', 2)")
        ds.execute("INSERT INTO tasks (id, task_no, status, tenant_id) "
                   "VALUES (2, 'T-T1', 'open', 1)")
        ds.execute("INSERT INTO warehouse_tasks (id, task_id, tenant_id) "
                   "VALUES (1, 1, 2)")
        ds.execute("INSERT INTO warehouse_tasks (id, task_id, tenant_id) "
                   "VALUES (2, 2, 1)")

    svc = WorkExecutionService(ds)

    with tenant_scope(1):
        assert svc.load_task(2)['id'] == 2
        with pytest.raises(InventoryError) as exc:
            svc.load_task(1)
        assert exc.value.code == 'TASK_NOT_FOUND'
        assert svc._load_warehouse_task(1) is None
        assert svc._load_warehouse_task(2)['id'] == 2

    with tenant_scope(2):
        assert svc.load_task(1)['id'] == 1
        assert svc._load_warehouse_task(1)['id'] == 1
        with pytest.raises(InventoryError):
            svc.load_task(2)


# ---------------------------------------------------------------------------
# B12 CustomerInvoiceService（lookup_mixin）
# ---------------------------------------------------------------------------

def test_customer_invoice_lookup_cross_tenant_isolated(tmp_path):
    from meta.services.customer_invoice.common import CustomerInvoiceError
    from meta.services.customer_invoice_service import CustomerInvoiceService

    ds = _ds(tmp_path, 'customer_invoice_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE customer_invoices (id INTEGER PRIMARY KEY, '
            'invoice_no TEXT, status TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE shipments (id INTEGER PRIMARY KEY, status TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute("INSERT INTO customer_invoices "
                   "(id, invoice_no, status, tenant_id) "
                   "VALUES (1, 'SI-T2', 'draft', 2)")
        ds.execute("INSERT INTO customer_invoices "
                   "(id, invoice_no, status, tenant_id) "
                   "VALUES (2, 'SI-T1', 'draft', 1)")
        ds.execute("INSERT INTO shipments (id, status, tenant_id) "
                   "VALUES (1, 'shipped', 2)")
        ds.execute("INSERT INTO shipments (id, status, tenant_id) "
                   "VALUES (2, 'shipped', 1)")

    svc = CustomerInvoiceService(ds)

    with tenant_scope(1):
        assert svc._require_header(2)['id'] == 2
        with pytest.raises(CustomerInvoiceError):
            svc._require_header(1)
        assert svc._require_shipment(2)['id'] == 2
        with pytest.raises(CustomerInvoiceError):
            svc._require_shipment(1)

    with tenant_scope(2):
        assert svc._require_header(1)['id'] == 1
        assert svc._require_shipment(1)['id'] == 1
        with pytest.raises(CustomerInvoiceError):
            svc._require_header(2)


# ---------------------------------------------------------------------------
# B13 SalesOrderFulfillmentService
# ---------------------------------------------------------------------------

def test_sales_order_fulfillment_cross_tenant_isolated(tmp_path):
    from meta.services.sales_order_fulfillment_service import (
        FulfillmentOrchestrationError,
        SalesOrderFulfillmentService,
    )

    ds = _ds(tmp_path, 'so_fulfillment_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE sales_orders (id INTEGER PRIMARY KEY, '
            'fulfillment_status TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE sales_order_lines (id INTEGER PRIMARY KEY, '
            'order_id INTEGER, item_id INTEGER, qty REAL, status TEXT, '
            'fulfillment_status TEXT, parent_line_id INTEGER, '
            'line_type_id INTEGER, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE sales_order_schedules (id INTEGER PRIMARY KEY, '
            'order_id INTEGER, line_id INTEGER, schedule_kind TEXT, '
            'status TEXT, promised_qty REAL, delivered_qty REAL, '
            'orchestration_started_at TEXT, created_by TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE fulfillment_order_lines (id INTEGER PRIMARY KEY, '
            'schedule_line_id INTEGER, decision_key TEXT, qty_requested REAL, '
            'status TEXT, superseded_by_line_id INTEGER, decided_at TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE item_structures (id INTEGER PRIMARY KEY, '
            'item_id INTEGER, usage TEXT, status TEXT, '
            'bundle_fulfillment_policy TEXT, bundle_ship_mode TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE item_structure_lines (id INTEGER PRIMARY KEY, '
            'structure_id INTEGER, component_item_id INTEGER, qty_per REAL, '
            'fixed_qty REAL, line_no INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')

        ds.execute("INSERT INTO sales_orders (id, fulfillment_status, tenant_id) "
                   "VALUES (1, 'not_started', 2)")
        ds.execute("INSERT INTO sales_orders (id, fulfillment_status, tenant_id) "
                   "VALUES (2, 'not_started', 1)")
        ds.execute("INSERT INTO sales_order_lines (id, order_id, item_id, qty, "
                   "status, parent_line_id, tenant_id) "
                   "VALUES (1, 1, 1, 5, 'open', NULL, 2)")
        ds.execute("INSERT INTO sales_order_lines (id, order_id, item_id, qty, "
                   "status, parent_line_id, tenant_id) "
                   "VALUES (2, 2, 2, 5, 'open', NULL, 1)")
        ds.execute("INSERT INTO sales_order_schedules (id, order_id, line_id, "
                   "schedule_kind, status, promised_qty, delivered_qty, tenant_id) "
                   "VALUES (1, 1, 1, 'delivery', 'planned', 5, 0, 2)")
        ds.execute("INSERT INTO sales_order_schedules (id, order_id, line_id, "
                   "schedule_kind, status, promised_qty, delivered_qty, tenant_id) "
                   "VALUES (2, 2, 2, 'delivery', 'planned', 5, 0, 1)")
        ds.execute("INSERT INTO fulfillment_order_lines (id, schedule_line_id, "
                   "decision_key, qty_requested, status, tenant_id) "
                   "VALUES (1, 1, 'k2', 1, 'open', 2)")
        ds.execute("INSERT INTO fulfillment_order_lines (id, schedule_line_id, "
                   "decision_key, qty_requested, status, tenant_id) "
                   "VALUES (2, 2, 'k1', 1, 'open', 1)")
        # 租户 2 的履约行挂到租户 1 的计划行 id 上：若求和未带租户谓词会挤爆额度
        ds.execute("INSERT INTO fulfillment_order_lines (id, schedule_line_id, "
                   "decision_key, qty_requested, status, tenant_id) "
                   "VALUES (3, 2, 'k1', 100, 'open', 2)")
        ds.execute("INSERT INTO item_structures (id, item_id, usage, status, "
                   "bundle_fulfillment_policy, tenant_id) "
                   "VALUES (1, 1, 'sales', 'active', 'explode_only', 2)")
        ds.execute("INSERT INTO item_structures (id, item_id, usage, status, "
                   "bundle_fulfillment_policy, tenant_id) "
                   "VALUES (2, 2, 'sales', 'active', 'explode_only', 1)")
        ds.execute("INSERT INTO item_structure_lines (id, structure_id, "
                   "component_item_id, qty_per, fixed_qty, line_no, tenant_id) "
                   "VALUES (1, 1, 91, 1, 0, 1, 2)")
        ds.execute("INSERT INTO item_structure_lines (id, structure_id, "
                   "component_item_id, qty_per, fixed_qty, line_no, tenant_id) "
                   "VALUES (2, 2, 92, 1, 0, 1, 1)")

    svc = SalesOrderFulfillmentService(ds)

    with tenant_scope(1):
        assert svc._load_order(1) is None
        assert svc._load_order(2)['id'] == 2
        with pytest.raises(FulfillmentOrchestrationError) as exc:
            svc._load_schedule_line(1)
        assert exc.value.rule == 'FOL_SCHEDULE_NOT_FOUND'
        assert svc._load_schedule_line(2)['id'] == 2
        assert svc._fetch_decision_lines(1, 'k2') == []
        assert [r['id'] for r in svc._fetch_decision_lines(2, 'k1')] == [2]
        # 租户 2 的履约行不可见 → 额度充足（若泄漏则 1 + 100 + 4 > 5）
        svc._assert_schedule_capacity(
            svc._load_schedule_line(2), [{'qty_requested': 4}])
        assert svc._load_bundle_components(1) == []
        assert svc._load_bundle_components(2)[0]['component_item_id'] == 92
        with pytest.raises(FulfillmentOrchestrationError) as exc:
            svc.resolve_bundle_decision(1)
        assert exc.value.rule == 'FOL_ORDER_LINE_NOT_FOUND'
        assert svc.resolve_bundle_decision(2)['decision'] == 'explode'

    with tenant_scope(2):
        assert svc._load_order(1)['id'] == 1
        assert svc._load_schedule_line(1)['id'] == 1
        assert [r['id'] for r in svc._fetch_decision_lines(1, 'k2')] == [1]
        # 同 schedule_line_id=2 上租户 1 的行不可见
        assert [r['id'] for r in svc._fetch_decision_lines(2, 'k1')] == [3]
        assert svc._load_bundle_components(2) == []
        assert svc.resolve_bundle_decision(1)['decision'] == 'explode'
        with pytest.raises(FulfillmentOrchestrationError) as exc:
            svc.resolve_bundle_decision(2)
        assert exc.value.rule == 'FOL_ORDER_LINE_NOT_FOUND'


# ---------------------------------------------------------------------------
# B14 TransferOrderService
# ---------------------------------------------------------------------------

def test_transfer_order_cross_tenant_isolated(tmp_path):
    from meta.services.transfer_order_service import (
        TransferOrderError,
        TransferOrderService,
    )

    ds = _ds(tmp_path, 'transfer_order_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE transfer_orders (id INTEGER PRIMARY KEY, '
            'transfer_order_no TEXT, document_type_id INTEGER, '
            'transfer_date TEXT, status TEXT, approval_status TEXT, '
            'fulfillment_status TEXT, from_org_id INTEGER, to_org_id INTEGER, '
            'legal_entity_id INTEGER, from_location_id INTEGER, '
            'to_location_id INTEGER, project_id INTEGER, '
            'actual_ship_date TEXT, carrier_name TEXT, waybill_no TEXT, '
            'reversal_of_transfer_id INTEGER, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE transfer_order_lines (id INTEGER PRIMARY KEY, '
            'transfer_order_id INTEGER, line_no INTEGER, line_type_id INTEGER, '
            'item_id INTEGER, uom_id INTEGER, qty REAL, qty_shipped REAL, '
            'qty_received REAL, status TEXT, fulfillment_status TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO transfer_orders (id, transfer_order_no, status, "
            "tenant_id) VALUES (1, 'TO-1', 'released', 2)")
        ds.execute(
            "INSERT INTO transfer_orders (id, transfer_order_no, status, "
            "tenant_id) VALUES (2, 'TO-2', 'released', 1)")
        ds.execute(
            "INSERT INTO transfer_orders (id, transfer_order_no, status, "
            "reversal_of_transfer_id, tenant_id) "
            "VALUES (3, 'TO-3', 'draft', 2, 2)")
        ds.execute(
            "INSERT INTO transfer_order_lines (id, transfer_order_id, line_no, "
            "qty, qty_shipped, qty_received, status, tenant_id) "
            "VALUES (10, 2, 10, 5, 5, 2, 'open', 1)")
        # 租户 2 的行挂在租户 1 的调拨单 id 上：汇总若未加租户谓词会被算进去
        ds.execute(
            "INSERT INTO transfer_order_lines (id, transfer_order_id, line_no, "
            "qty, qty_shipped, qty_received, status, tenant_id) "
            "VALUES (20, 2, 10, 100, 100, 50, 'open', 2)")

    svc = TransferOrderService(data_source=ds)

    with tenant_scope(1):
        assert svc._load_header(1) is None
        with pytest.raises(TransferOrderError) as exc:
            svc._require_header(1)
        assert exc.value.rule == 'TO_NOT_FOUND'
        assert svc._load_header(2)['id'] == 2
        assert svc._total_shipped(2) == 5
        assert svc._total_received(2) == 2
        # 租户 2 的反向单不可见
        assert svc._find_reversal(2) is None

    with tenant_scope(2):
        assert svc._load_header(2) is None
        assert svc._load_header(1)['id'] == 1
        assert svc._total_shipped(2) == 100
        assert svc._total_received(2) == 50
        assert svc._find_reversal(2)['id'] == 3


# ---------------------------------------------------------------------------
# B15 SubcontractService
# ---------------------------------------------------------------------------

def test_subcontract_received_net_qty_cross_tenant_isolated(tmp_path):
    from meta.services.subcontract_service import SubcontractService

    ds = _ds(tmp_path, 'subcontract_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE deliveries (id INTEGER PRIMARY KEY, doc_type TEXT, '
            'status TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE delivery_lines (id INTEGER PRIMARY KEY, '
            'delivery_id INTEGER, order_line_id INTEGER, arrived_qty REAL, '
            'rejected_qty REAL, status TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute("INSERT INTO deliveries (id, doc_type, status, tenant_id) "
                   "VALUES (1, 'subcontract_receipt', 'received', 1)")
        ds.execute("INSERT INTO deliveries (id, doc_type, status, tenant_id) "
                   "VALUES (2, 'subcontract_receipt', 'received', 2)")
        ds.execute(
            "INSERT INTO delivery_lines (id, delivery_id, order_line_id, "
            "arrived_qty, rejected_qty, status, tenant_id) "
            "VALUES (1, 1, 100, 10, 1, 'received', 1)")
        # 租户 2 的同 PO 行到货：若 JOIN 未带租户谓词会被算进租户 1 的净收
        ds.execute(
            "INSERT INTO delivery_lines (id, delivery_id, order_line_id, "
            "arrived_qty, rejected_qty, status, tenant_id) "
            "VALUES (2, 2, 100, 100, 0, 'received', 2)")

    with tenant_scope(1):
        assert SubcontractService.received_net_qty(ds, 100) == 9.0
    with tenant_scope(2):
        assert SubcontractService.received_net_qty(ds, 100) == 100.0


# ---------------------------------------------------------------------------
# B16 InternalIsoMatchService
# ---------------------------------------------------------------------------

def test_internal_iso_match_cross_tenant_isolated(tmp_path):
    from meta.services.internal_iso_match_service import (
        InternalIsoMatchService,
    )

    ds = _ds(tmp_path, 'internal_iso_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE sales_orders (id INTEGER PRIMARY KEY, status TEXT, '
            'org_id INTEGER, source_purchase_order_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE sales_order_lines (id INTEGER PRIMARY KEY, '
            'order_id INTEGER, line_no INTEGER, '
            'source_purchase_order_id INTEGER, '
            'source_purchase_order_line_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE vendor_invoices (id INTEGER PRIMARY KEY, '
            'status TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE vendor_invoice_lines (id INTEGER PRIMARY KEY, '
            'invoice_id INTEGER, schedule_id INTEGER, receipt_line_id INTEGER, '
            'shipment_line_id INTEGER, qty REAL, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE purchase_order_schedules (id INTEGER PRIMARY KEY, '
            'line_id INTEGER, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE purchase_order_lines (id INTEGER PRIMARY KEY, '
            'order_id INTEGER, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE receipt_lines (id INTEGER PRIMARY KEY, '
            'receipt_id INTEGER, schedule_id INTEGER, order_line_id INTEGER, '
            'qty_received REAL, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE receipts (id INTEGER PRIMARY KEY, status TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE shipment_lines (id INTEGER PRIMARY KEY, '
            'delivery_id INTEGER, order_line_id INTEGER, shipped_qty REAL, '
            'qty REAL, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE deliveries (id INTEGER PRIMARY KEY, status TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')

        for tid, so_id, sol_id, po_line, sched_id, inv_id, vil_id, org in (
                (1, 1, 11, 21, 31, 41, 51, 1),
                (2, 2, 12, 22, 32, 42, 52, 2)):
            ds.execute(
                'INSERT INTO sales_orders (id, status, org_id, '
                'source_purchase_order_id, tenant_id) '
                "VALUES (?, 'open', ?, 100, ?)", [so_id, org, tid])
            ds.execute(
                'INSERT INTO sales_order_lines (id, order_id, line_no, '
                'source_purchase_order_id, source_purchase_order_line_id, '
                'tenant_id) VALUES (?, ?, 1, 100, ?, ?)',
                [sol_id, so_id, po_line, tid])
            ds.execute(
                'INSERT INTO purchase_order_lines (id, order_id, tenant_id) '
                'VALUES (?, 100, ?)', [po_line, tid])
            ds.execute(
                'INSERT INTO purchase_order_schedules (id, line_id, tenant_id) '
                'VALUES (?, ?, ?)', [sched_id, po_line, tid])
            ds.execute(
                "INSERT INTO vendor_invoices (id, status, tenant_id) "
                "VALUES (?, 'posted', ?)", [inv_id, tid])
            ds.execute(
                'INSERT INTO vendor_invoice_lines (id, invoice_id, schedule_id, '
                'qty, tenant_id) VALUES (?, ?, ?, 1, ?)',
                [vil_id, inv_id, sched_id, tid])

    svc = InternalIsoMatchService(data_source=ds)

    with tenant_scope(1):
        assert svc._pair_context(100)['sales_order_id'] == 1
        assert svc._invoice_ids(100) == [41]
        assert [r['sales_order_line_id'] for r in svc._line_rows(100)] == [11]

    with tenant_scope(2):
        assert svc._pair_context(100)['sales_order_id'] == 2
        assert svc._invoice_ids(100) == [42]
        assert [r['sales_order_line_id'] for r in svc._line_rows(100)] == [12]


# ---------------------------------------------------------------------------
# B17 HuConsistencyService
# ---------------------------------------------------------------------------

def test_hu_consistency_scan_cross_tenant_isolated(tmp_path):
    from meta.services.hu_consistency_service import HuConsistencyService

    ds = _ds(tmp_path, 'hu_consistency_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE handling_units (id INTEGER PRIMARY KEY, hu_no TEXT, '
            'org_id INTEGER, parent_hu_id INTEGER, root_hu_id INTEGER, '
            'status TEXT, location_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE handling_unit_items (id INTEGER PRIMARY KEY, '
            'hu_id INTEGER, content_type TEXT, child_hu_id INTEGER, '
            'serial_id INTEGER, item_id INTEGER, batch_id INTEGER, '
            'qty REAL, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE serial_numbers (id INTEGER PRIMARY KEY, '
            'serial_no TEXT, current_location_id INTEGER, usage_status TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE inventory_balances (id INTEGER PRIMARY KEY, '
            'org_id INTEGER, location_id INTEGER, item_id INTEGER, '
            'batch_id INTEGER, stock_status TEXT, qty_on_hand REAL, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE document_hu_links (id INTEGER PRIMARY KEY, '
            'doc_type TEXT, doc_id INTEGER, line_id INTEGER, hu_id INTEGER, '
            'link_type TEXT, org_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE hu_transactions (id INTEGER PRIMARY KEY, '
            'hu_id INTEGER, txn_type TEXT, doc_type TEXT, doc_id INTEGER, '
            'line_id INTEGER, serial_id INTEGER, child_hu_id INTEGER, '
            'reversal_of_hu_transaction_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')

        # 租户 1：完整封箱（有内容行、余额充足）→ 无告警
        ds.execute(
            "INSERT INTO handling_units (id, hu_no, org_id, root_hu_id, "
            "status, location_id, tenant_id) "
            "VALUES (1, 'HU-1', 1, 1, 'sealed', 1, 1)")
        ds.execute(
            "INSERT INTO handling_unit_items (id, hu_id, content_type, "
            "item_id, qty, tenant_id) "
            "VALUES (1, 1, 'material', 7, 1, 1)")
        ds.execute(
            "INSERT INTO inventory_balances (id, org_id, location_id, item_id, "
            "batch_id, stock_status, qty_on_hand, tenant_id) "
            "VALUES (1, 1, 1, 7, 0, 'unrestricted', 10, 1)")
        # 租户 2：已封箱但无任何内容行 → 对租户 1 不可见
        ds.execute(
            "INSERT INTO handling_units (id, hu_no, org_id, root_hu_id, "
            "status, location_id, tenant_id) "
            "VALUES (2, 'HU-2', 2, 2, 'sealed', 2, 2)")

    with tenant_scope(1):
        result = HuConsistencyService(ds).scan()
        assert 'EMPTY_SEALED' not in result['summary']['by_code']
        assert result['summary']['checks'].get('EMPTY_SEALED') == 'ok'

    with tenant_scope(2):
        result = HuConsistencyService(ds).scan()
        codes = [f['code'] for f in result['findings']]
        assert codes == ['EMPTY_SEALED']
        assert result['findings'][0]['hu_id'] == 2


# ---------------------------------------------------------------------------
# B18 InventoryPostingService（分录 / 余额查询 / 重建 / UPSERT）
# ---------------------------------------------------------------------------

_INV_ENTRY = {
    'transaction_type_id': 1, 'transaction_date': '2026-12-16',
    'uom_id': 1, 'qty': 3, 'base_qty': 3, 'direction': 'in',
    'batch_id': None, 'stock_status': 'unrestricted',
    'stock_segment_type': 'owned', 'project_id': 0, 'project_task_id': 0,
    'sales_order_line_id': 0, 'owner_party_id': 0, 'custodian_party_id': 0,
    'source_line_id': 99, 'created_by': 1,
}


def test_inventory_posting_cross_tenant_isolated(tmp_path):
    from meta.services.inventory_posting_service import InventoryPostingService

    ds = _ds(tmp_path, 'inventory_posting_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE inventory_transactions (id INTEGER PRIMARY KEY, '
            'transaction_no TEXT, transaction_type_id INTEGER, '
            'transaction_date TEXT, org_id INTEGER, location_id INTEGER, '
            'item_id INTEGER, uom_id INTEGER, qty REAL, base_qty REAL, '
            'direction TEXT, batch_id INTEGER, stock_status TEXT, '
            'stock_segment_type TEXT, project_id INTEGER, '
            'project_task_id INTEGER, sales_order_line_id INTEGER, '
            'owner_party_id INTEGER, custodian_party_id INTEGER, '
            'source_doc_type TEXT, source_doc_id INTEGER, '
            'source_line_id INTEGER, source_event_key TEXT, '
            'transfer_group_id TEXT, reversal_of_transaction_id INTEGER, '
            'remark TEXT, created_by INTEGER, created_at TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE inventory_balances (id INTEGER PRIMARY KEY, '
            'org_id INTEGER, location_id INTEGER, item_id INTEGER, '
            'batch_id INTEGER, stock_status TEXT, stock_segment_type TEXT, '
            'project_id INTEGER, project_task_id INTEGER, '
            'sales_order_line_id INTEGER, owner_party_id INTEGER, '
            'custodian_party_id INTEGER, qty_on_hand REAL, '
            'qty_reserved REAL, first_received_date TEXT, updated_at TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE UNIQUE INDEX uq_inv_balance_segment ON '
            'inventory_balances(org_id, location_id, item_id, batch_id, '
            'stock_status, stock_segment_type, project_id, project_task_id, '
            'sales_order_line_id, owner_party_id, custodian_party_id)')
        ds.execute(
            'CREATE TABLE inventory_counts (id INTEGER PRIMARY KEY, '
            'org_id INTEGER, location_id INTEGER, status TEXT, '
            'posting_block INTEGER, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE inventory_reservations (id INTEGER PRIMARY KEY, '
            'org_id INTEGER, item_id INTEGER, stock_segment_type TEXT, '
            'project_id INTEGER, project_task_id INTEGER, '
            'sales_order_line_id INTEGER, owner_party_id INTEGER, '
            'custodian_party_id INTEGER, location_id INTEGER, '
            'batch_id INTEGER, qty_reserved REAL, qty_fulfilled REAL, '
            'status TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE transfer_orders (id INTEGER PRIMARY KEY, '
            'from_org_id INTEGER, to_org_id INTEGER, status TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE transfer_order_lines (id INTEGER PRIMARY KEY, '
            'transfer_order_id INTEGER, item_id INTEGER, qty_shipped REAL, '
            'qty_received REAL, tenant_id INTEGER NOT NULL DEFAULT 1)')

        # 租户 1：tx2 / 余额 id2 / 调拨 h1-l1 / 预留 id1 / 盘点冻结
        ds.execute(
            "INSERT INTO inventory_transactions (id, transaction_no, "
            "transaction_type_id, transaction_date, org_id, location_id, "
            "item_id, uom_id, qty, base_qty, direction, batch_id, "
            "stock_status, stock_segment_type, project_id, project_task_id, "
            "sales_order_line_id, owner_party_id, custodian_party_id, "
            "source_line_id, source_event_key, tenant_id) "
            "VALUES (2, 'INV-1', 1, '2026-12-01', 1, 1, 100, 1, 7, 7, 'in', "
            "0, 'unrestricted', 'owned', 0, 0, 0, 0, 0, 10, 'EVT-SHARED', 1)")
        # 租户 2：tx1 / tx3（独占事件键）/ 余额 id1 / 调拨 h2-l2 / 预留 id2
        ds.execute(
            "INSERT INTO inventory_transactions (id, transaction_no, "
            "transaction_type_id, transaction_date, org_id, location_id, "
            "item_id, uom_id, qty, base_qty, direction, batch_id, "
            "stock_status, stock_segment_type, project_id, project_task_id, "
            "sales_order_line_id, owner_party_id, custodian_party_id, "
            "source_line_id, source_event_key, tenant_id) "
            "VALUES (1, 'INV-2', 1, '2026-12-02', 2, 2, 200, 1, 5, 5, 'in', "
            "0, 'unrestricted', 'owned', 0, 0, 0, 0, 0, 10, 'EVT-SHARED', 2)")
        ds.execute(
            "INSERT INTO inventory_transactions (id, transaction_no, "
            "transaction_type_id, transaction_date, org_id, location_id, "
            "item_id, uom_id, qty, base_qty, direction, batch_id, "
            "stock_status, stock_segment_type, project_id, project_task_id, "
            "sales_order_line_id, owner_party_id, custodian_party_id, "
            "source_line_id, source_event_key, tenant_id) "
            "VALUES (3, 'INV-3', 1, '2026-12-02', 2, 2, 200, 1, 9, 9, 'in', "
            "0, 'unrestricted', 'owned', 0, 0, 0, 0, 0, 11, 'EVT-T2-ONLY', 2)")

        ds.execute(
            "INSERT INTO inventory_balances (id, org_id, location_id, item_id, "
            "batch_id, stock_status, stock_segment_type, project_id, "
            "project_task_id, sales_order_line_id, owner_party_id, "
            "custodian_party_id, qty_on_hand, qty_reserved, updated_at, "
            "tenant_id) VALUES (2, 1, 1, 100, 0, 'unrestricted', 'owned', "
            "0, 0, 0, 0, 0, 10, 0, '2026-12-01', 1)")
        ds.execute(
            "INSERT INTO inventory_balances (id, org_id, location_id, item_id, "
            "batch_id, stock_status, stock_segment_type, project_id, "
            "project_task_id, sales_order_line_id, owner_party_id, "
            "custodian_party_id, qty_on_hand, qty_reserved, updated_at, "
            "tenant_id) VALUES (1, 2, 2, 200, 0, 'unrestricted', 'owned', "
            "0, 0, 0, 0, 0, 50, 0, '2026-12-02', 2)")

        ds.execute(
            "INSERT INTO inventory_counts (id, org_id, status, posting_block, "
            "tenant_id) VALUES (1, 1, 'counting', 1, 1)")
        ds.execute(
            "INSERT INTO inventory_counts (id, org_id, status, posting_block, "
            "tenant_id) VALUES (2, 2, 'counting', 1, 2)")

        ds.execute(
            "INSERT INTO inventory_reservations (id, org_id, item_id, "
            "stock_segment_type, project_id, project_task_id, "
            "sales_order_line_id, owner_party_id, custodian_party_id, "
            "location_id, batch_id, qty_reserved, qty_fulfilled, status, "
            "tenant_id) VALUES (1, 1, 100, 'owned', 0, 0, 0, 0, 0, 1, 0, "
            "4, 0, 'open', 1)")
        ds.execute(
            "INSERT INTO inventory_reservations (id, org_id, item_id, "
            "stock_segment_type, project_id, project_task_id, "
            "sales_order_line_id, owner_party_id, custodian_party_id, "
            "location_id, batch_id, qty_reserved, qty_fulfilled, status, "
            "tenant_id) VALUES (2, 2, 200, 'owned', 0, 0, 0, 0, 0, 2, 0, "
            "30, 0, 'open', 2)")

        ds.execute(
            "INSERT INTO transfer_orders (id, from_org_id, to_org_id, status, "
            "tenant_id) VALUES (1, 1, 2, 'shipped', 1)")
        ds.execute(
            "INSERT INTO transfer_orders (id, from_org_id, to_org_id, status, "
            "tenant_id) VALUES (2, 2, 3, 'shipped', 2)")
        ds.execute(
            "INSERT INTO transfer_order_lines (id, transfer_order_id, item_id, "
            "qty_shipped, qty_received, tenant_id) "
            "VALUES (1, 1, 100, 8, 2, 1)")
        ds.execute(
            "INSERT INTO transfer_order_lines (id, transfer_order_id, item_id, "
            "qty_shipped, qty_received, tenant_id) "
            "VALUES (2, 2, 200, 9, 0, 2)")

    svc = object.__new__(InventoryPostingService)
    svc.ds = ds
    svc._next_transaction_no = lambda _d: 'INV-NEW'

    with tenant_scope(1):
        assert svc._find_existing('EVT-SHARED', 10)['id'] == 2
        assert svc._find_existing('EVT-T2-ONLY', 11) is None
        assert svc._load_transaction(1) is None
        assert svc._load_transaction(2)['item_id'] == 100
        assert svc.on_hand(2, 2, 200) == 0.0
        assert svc.on_hand(1, 1, 100) == 10.0
        assert svc._posting_block_active(2, None) is False
        assert svc._posting_block_active(1, None) is True

        transit = svc.in_transit()
        assert [(row['item_id'], row['outbound'], row['inbound'])
                for row in transit] == [(100, 6.0, 6.0)]

        report = svc.diff_report()
        assert report['rows'] and all(
            row['item_id'] == 100 for row in report['rows'])

        # 租户 2 的独占事件键对租户 1 不可见 → 空反冲，不触碰租户 2 分录
        assert svc.reverse_by_source(
            'EVT-T2-ONLY', {'source_doc_type': 'transfer_order',
                            'source_doc_id': 9})['created'] == 0

        # 余额汇总只回写本租户余额，租户 2 余额保持 0
        assert svc.rebuild_reserved_qty() == 1
        raw = ds.execute('SELECT id, qty_reserved FROM inventory_balances '
                         'ORDER BY id').fetchall()
        assert [(row[0], row[1]) for row in raw] == [(1, 0), (2, 4)]

        # UPSERT 命中本租户既有行：+2 累加到 12，租户 2 行不动
        entry = dict(_INV_ENTRY, org_id=1, location_id=1, item_id=100,
                     base_qty=2.0, qty=2.0)
        svc._apply_balance(entry)
        raw = ds.execute('SELECT id, tenant_id, qty_on_hand FROM '
                         'inventory_balances ORDER BY id').fetchall()
        assert [tuple(row) for row in raw] == [(1, 2, 50.0), (2, 1, 12.0)]

        # 重建只删建本租户余额，租户 2 余额原样保留
        svc.rebuild_balances()
        raw = ds.execute('SELECT tenant_id, item_id, qty_on_hand FROM '
                         'inventory_balances ORDER BY tenant_id').fetchall()
        assert [tuple(row) for row in raw] == [
            (1, 100, 7.0), (2, 200, 50.0)]

    with tenant_scope(2):
        assert svc._find_existing('EVT-SHARED', 10)['id'] == 1
        assert svc._load_transaction(2) is None
        assert svc.on_hand(1, 1, 100) == 0.0
        assert svc.on_hand(2, 2, 200) == 50.0
        assert svc._posting_block_active(1, None) is False
        assert svc._posting_block_active(2, None) is True
        transit = svc.in_transit()
        assert [(row['item_id'], row['outbound'], row['inbound'])
                for row in transit] == [(200, 9.0, 9.0)]

        entry = dict(_INV_ENTRY, org_id=2, location_id=2, item_id=201)
        txn = svc._insert_transaction(
            entry, 'transfer_order', 9, 'EVT-NEW', 'r1')
        assert svc._find_existing('EVT-NEW', 99)['id'] == txn['id']
        stamped = ds.execute(
            'SELECT tenant_id FROM inventory_transactions WHERE id = ?',
            [txn['id']]).fetchone()
        assert stamped[0] == 2

        svc._apply_balance(entry)
        svc._apply_balance(dict(entry, base_qty=2.0, qty=2.0))
        raw = ds.execute(
            'SELECT tenant_id, qty_on_hand FROM inventory_balances '
            'WHERE item_id = 201').fetchone()
        assert (raw[0], raw[1]) == (2, 5.0)

    # 租户 2 写入的分录对租户 1 不可见
    with tenant_scope(1):
        assert svc._find_existing('EVT-NEW', 99) is None


# ---------------------------------------------------------------------------
# B19 InternalIsoPairingService（内部购销配对读取 / 传播写回）
# ---------------------------------------------------------------------------

def test_internal_iso_pairing_cross_tenant_isolated(tmp_path):
    import contextlib

    from meta.services import internal_iso_pairing_service as iip

    class _Fw:
        def transaction(self):
            return contextlib.nullcontext()

    ds = _ds(tmp_path, 'internal_iso_pairing_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE purchase_orders (id INTEGER PRIMARY KEY, '
            'order_no TEXT, status TEXT, document_type_id INTEGER, '
            'org_id INTEGER, supplier_party_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE purchase_order_lines (id INTEGER PRIMARY KEY, '
            'order_id INTEGER, line_no INTEGER, qty REAL, '
            'line_type_id INTEGER, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE purchase_order_schedules (id INTEGER PRIMARY KEY, '
            'line_id INTEGER, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE sales_orders (id INTEGER PRIMARY KEY, '
            'order_no TEXT, status TEXT, source_purchase_order_id INTEGER, '
            'updated_at TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE sales_order_lines (id INTEGER PRIMARY KEY, '
            'order_id INTEGER, source_purchase_order_line_id INTEGER, '
            'qty REAL, updated_at TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE deliveries (id INTEGER PRIMARY KEY, '
            'sales_order_id INTEGER, status TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE shipment_lines (id INTEGER PRIMARY KEY, '
            'delivery_id INTEGER, order_line_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE parties (id INTEGER PRIMARY KEY, source TEXT, '
            'org_id INTEGER, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE type_definitions (id INTEGER PRIMARY KEY, '
            'scope_bo TEXT, level TEXT, code TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE customer_accounts (id INTEGER PRIMARY KEY, '
            'relation_id INTEGER, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE party_relations (id INTEGER PRIMARY KEY, '
            'party1_id INTEGER, party2_id INTEGER, role TEXT, status TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')

        # 类型种子（CD-2：type_definitions 已租户化，各租户独立种子）
        ds.execute(
            "INSERT INTO type_definitions (id, scope_bo, level, code, tenant_id) "
            "VALUES (31, 'sales_order', 'line', 'STD', 1)")
        ds.execute(
            "INSERT INTO type_definitions (id, scope_bo, level, code, tenant_id) "
            "VALUES (32, 'sales_order', 'line', 'SVC', 1)")
        ds.execute(
            "INSERT INTO type_definitions (id, scope_bo, level, code, tenant_id) "
            "VALUES (51, 'purchase_order', 'document', 'INTERNAL_PO', 1)")
        ds.execute(
            "INSERT INTO type_definitions (id, scope_bo, level, code, tenant_id) "
            "VALUES (33, 'sales_order', 'line', 'STD', 2)")
        ds.execute(
            "INSERT INTO type_definitions (id, scope_bo, level, code, tenant_id) "
            "VALUES (34, 'sales_order', 'line', 'SVC', 2)")
        ds.execute(
            "INSERT INTO type_definitions (id, scope_bo, level, code, tenant_id) "
            "VALUES (52, 'purchase_order', 'document', 'INTERNAL_PO', 2)")

        # 采购订单 / 行 / 计划行
        ds.execute(
            "INSERT INTO purchase_orders (id, order_no, status, "
            "document_type_id, org_id, supplier_party_id, tenant_id) "
            "VALUES (1, 'PO-T2', 'confirmed', 51, 2, 201, 2)")
        ds.execute(
            "INSERT INTO purchase_orders (id, order_no, status, "
            "document_type_id, org_id, supplier_party_id, tenant_id) "
            "VALUES (2, 'PO-T1', 'confirmed', 51, 1, 102, 1)")
        ds.execute(
            "INSERT INTO purchase_order_lines (id, order_id, line_no, qty, "
            "line_type_id, tenant_id) VALUES (201, 1, 1, 9, 31, 2)")
        ds.execute(
            "INSERT INTO purchase_order_lines (id, order_id, line_no, qty, "
            "line_type_id, tenant_id) VALUES (101, 2, 1, 5, 31, 1)")
        ds.execute(
            "INSERT INTO purchase_order_schedules (id, line_id, tenant_id) "
            "VALUES (8, 201, 2)")
        ds.execute(
            "INSERT INTO purchase_order_schedules (id, line_id, tenant_id) "
            "VALUES (9, 101, 1)")

        # 内部销售订单 / 行
        ds.execute(
            "INSERT INTO sales_orders (id, order_no, status, "
            "source_purchase_order_id, tenant_id) "
            "VALUES (1, 'SO-T2', 'confirmed', 1, 2)")
        ds.execute(
            "INSERT INTO sales_orders (id, order_no, status, "
            "source_purchase_order_id, tenant_id) "
            "VALUES (2, 'SO-T1', 'confirmed', 2, 1)")
        ds.execute(
            "INSERT INTO sales_order_lines (id, order_id, "
            "source_purchase_order_line_id, qty, tenant_id) "
            "VALUES (11, 1, 201, 10, 2)")
        ds.execute(
            "INSERT INTO sales_order_lines (id, order_id, "
            "source_purchase_order_line_id, qty, tenant_id) "
            "VALUES (12, 2, 101, 10, 1)")

        # 交货 / 发运：租户 2 有一条挂在 sales_order_id=2 的交货，
        # 用于验证租户 1 的履约探测不会被跨租户行误拦
        ds.execute(
            "INSERT INTO deliveries (id, sales_order_id, status, tenant_id) "
            "VALUES (1, 1, 'delivered', 2)")
        ds.execute(
            "INSERT INTO deliveries (id, sales_order_id, status, tenant_id) "
            "VALUES (2, 2, 'draft', 1)")
        ds.execute(
            "INSERT INTO deliveries (id, sales_order_id, status, tenant_id) "
            "VALUES (3, 2, 'delivered', 2)")
        ds.execute(
            "INSERT INTO shipment_lines (id, delivery_id, order_line_id, "
            "tenant_id) VALUES (1, 1, 11, 2)")
        ds.execute(
            "INSERT INTO shipment_lines (id, delivery_id, order_line_id, "
            "tenant_id) VALUES (2, 2, 12, 1)")

        # party / 客户档案
        ds.execute(
            "INSERT INTO parties (id, source, org_id, tenant_id) "
            "VALUES (101, 'org', 1, 1)")
        ds.execute(
            "INSERT INTO parties (id, source, org_id, tenant_id) "
            "VALUES (102, 'org', 3, 1)")
        ds.execute(
            "INSERT INTO parties (id, source, org_id, tenant_id) "
            "VALUES (201, 'org', 2, 2)")
        ds.execute(
            "INSERT INTO parties (id, source, org_id, tenant_id) "
            "VALUES (202, 'org', 4, 2)")
        ds.execute(
            "INSERT INTO customer_accounts (id, relation_id, tenant_id) "
            "VALUES (301, 401, 1)")
        ds.execute(
            "INSERT INTO customer_accounts (id, relation_id, tenant_id) "
            "VALUES (302, 402, 2)")
        ds.execute(
            "INSERT INTO party_relations (id, party1_id, party2_id, role, "
            "status, tenant_id) VALUES (401, 102, 101, 'customer', "
            "'active', 1)")
        ds.execute(
            "INSERT INTO party_relations (id, party1_id, party2_id, role, "
            "status, tenant_id) VALUES (402, 202, 201, 'customer', "
            "'active', 2)")

    svc = iip.InternalIsoPairingService(data_source=ds, framework=_Fw())

    with tenant_scope(1):
        with pytest.raises(iip.InternalIsoPairingError) as exc:
            svc._load_po(1)
        assert exc.value.code == 'PO_NOT_FOUND'
        assert svc._load_po(2)['order_no'] == 'PO-T1'
        assert svc._load_po_lines(1) == []
        t1_lines = svc._load_po_lines(2)
        assert [(r['id'], r['line_type_code']) for r in t1_lines] == [
            (101, 'STD')]
        assert svc._find_existing_sales_order(1) is None
        assert svc._find_existing_sales_order(2)['id'] == 2

        # 配对解析：租户 2 的 SO 行 / 计划行 / 发运行均不可见
        assert svc._parse_pair({'order_line_id': 11}, 'ar') is None
        assert svc._parse_pair({'schedule_id': 8}, 'ap') is None
        assert svc._parse_pair({'shipment_line_id': 1}, 'ar') is None
        pair = svc._parse_pair({'order_line_id': 12}, 'ar')
        assert (pair['sales_order_id'], pair['purchase_order_id'],
                pair['purchase_order_line_id']) == (2, 2, 101)
        pair_sched = svc._parse_pair({'schedule_id': 9}, 'ap')
        assert (pair_sched['purchase_order_id'],
                pair_sched['purchase_order_line_id']) == (2, 101)
        pair_ship = svc._parse_pair({'shipment_line_id': 2}, 'ar')
        assert (pair_ship['sales_order_id'], pair_ship['shipment_line_id'],
                pair_ship['delivery_id']) == (2, 2, 2)

        # 租户 2 挂在 SO 2 的交货不影响租户 1 的履约判定 → reduce 同步成功
        svc._assert_pair_not_fulfilled(2)
        reduced = svc.propagate_po_change(2, 'reduce')
        assert reduced['lines'] == [{'sales_order_line_id': 12, 'qty': 5}]
        raw = ds.execute(
            'SELECT id, qty FROM sales_order_lines ORDER BY id').fetchall()
        assert [tuple(r) for r in raw] == [(11, 10.0), (12, 5.0)]

        # 跨租户 PO 不可传播
        with pytest.raises(iip.InternalIsoPairingError) as exc2:
            svc.propagate_po_change(1, 'cancel')
        assert exc2.value.code == 'PAIR_NOT_FOUND'

        cancelled = svc.propagate_po_change(2, 'cancel')
        assert cancelled['status'] == 'cancelled'
        raw = ds.execute(
            'SELECT id, status FROM sales_orders ORDER BY id').fetchall()
        assert [tuple(r) for r in raw] == [
            (1, 'confirmed'), (2, 'cancelled')]

        # 类型 / party / 客户档案解析
        assert svc._resolve_type_id(
            'purchase_order', 'document', 'INTERNAL_PO') == 51
        assert svc._resolve_line_type_ids([]) == {'STD': 31, 'SVC': 32}
        with pytest.raises(iip.InternalIsoPairingError) as exc3:
            svc._assert_internal_po_type(
                {'order_no': 'PO-T2', 'document_type_id': 999})
        assert exc3.value.code == 'NOT_INTERNAL_PO'
        svc._assert_internal_po_type(
            {'order_no': 'PO-T1', 'document_type_id': 51})
        with pytest.raises(iip.InternalIsoPairingError) as exc4:
            svc._enrich_parties({'org_id': 2})
        assert exc4.value.code == 'BUYER_PARTY_NOT_FOUND'
        assert svc._enrich_parties({'org_id': 1})['buyer_party_id'] == 101
        with pytest.raises(iip.InternalIsoPairingError) as exc5:
            svc._seller_org_id(201)
        assert exc5.value.code == 'SELLER_NOT_INTERNAL_ORG'
        assert svc._seller_org_id(102) == 3
        assert svc._resolve_customer_account(102, 101) == 301
        with pytest.raises(iip.InternalIsoPairingError) as exc6:
            svc._resolve_customer_account(202, 201)
        assert exc6.value.code == 'CUSTOMER_ACCOUNT_NOT_FOUND'

    with tenant_scope(2):
        assert svc._load_po(1)['order_no'] == 'PO-T2'
        assert svc._find_existing_sales_order(1)['id'] == 1
        pair = svc._parse_pair({'order_line_id': 11}, 'ar')
        assert (pair['sales_order_id'], pair['purchase_order_line_id']) == (
            1, 201)
        ship = svc._parse_pair({'shipment_line_id': 1}, 'ar')
        assert (ship['sales_order_id'], ship['shipment_line_id']) == (1, 1)
        with pytest.raises(iip.InternalIsoPairingError) as exc7:
            svc._assert_pair_not_fulfilled(1)
        assert exc7.value.code == 'PAIR_ALREADY_FULFILLED'
        assert svc._resolve_type_id(
            'purchase_order', 'document', 'INTERNAL_PO') == 52
        assert svc._resolve_line_type_ids([]) == {'STD': 33, 'SVC': 34}
        assert svc._resolve_customer_account(202, 201) == 302


# ---------------------------------------------------------------------------
# B20 approval_policy_admin_service（审批策略读写）
# ---------------------------------------------------------------------------

def test_approval_policy_admin_cross_tenant_isolated(tmp_path):
    from meta.services import approval_policy_admin_service as apa

    def _payload(**overrides):
        data = {
            'code': 'po_amount_approval',
            'name': '采购订单金额审批',
            'scope_bo': 'purchase_order',
            'conditions': [{'field_id': 'gross_amount', 'operator': 'ge',
                            'value': 5000}],
            'steps': [{'step_no': 1, 'approver_type': 'role',
                       'approver_ref': 'purchasing_manager'}],
        }
        data.update(overrides)
        return data

    ds = _ds(tmp_path, 'approval_policy_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE approval_policies (id INTEGER PRIMARY KEY, '
            'code TEXT, name TEXT, scope_bo TEXT, trigger_action TEXT, '
            'task_type TEXT, priority INTEGER, status TEXT, description TEXT, '
            'effective_from TEXT, effective_to TEXT, version INTEGER, '
            'created_by TEXT, updated_by TEXT, created_at TEXT, '
            'updated_at TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE approval_policy_conditions (id INTEGER PRIMARY KEY, '
            'policy_id INTEGER, group_no INTEGER, logic TEXT, field_id TEXT, '
            'operator TEXT, value_text TEXT, value_number REAL, '
            'value_json TEXT, created_by TEXT, updated_by TEXT, '
            'created_at TEXT, updated_at TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE approval_policy_steps (id INTEGER PRIMARY KEY, '
            'policy_id INTEGER, step_no INTEGER, stage_no INTEGER, '
            'approver_type TEXT, approver_ref TEXT, min_amount REAL, '
            'max_amount REAL, approve_mode TEXT, action_type TEXT, '
            'routing_json TEXT, sla_hours INTEGER, created_by TEXT, '
            'updated_by TEXT, created_at TEXT, updated_at TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')

    with tenant_scope(1):
        t1 = apa.save_policy(ds, _payload(name='租户一策略'), actor='u1')
        assert t1['version'] == 1
        t1_id = t1['id']
        assert len(t1['conditions']) == 1 and len(t1['steps']) == 1

    with tenant_scope(2):
        # 同 code 可在租户 2 独立创建（dup 检查不跨租户）
        t2 = apa.save_policy(ds, _payload(name='租户二策略'), actor='u2')
        assert t2['id'] != t1_id
        t2_id = t2['id']
        assert len(t2['conditions']) == 1 and len(t2['steps']) == 1
        assert t2['conditions'][0]['tenant_id'] == 2
        assert t2['steps'][0]['tenant_id'] == 2

        # 列表 / 详情只看到本租户
        page = apa.list_policies(ds)
        assert page['total'] == 1
        assert [row['id'] for row in page['items']] == [t2_id]
        assert page['items'][0]['condition_count'] == 1
        assert page['items'][0]['step_count'] == 1
        assert apa.list_policies(ds, keyword='租户一')['total'] == 0
        assert apa.list_policies(ds, keyword='租户二')['total'] == 1
        assert apa.get_policy(ds, t1_id) is None
        assert apa.get_policy(ds, t2_id)['name'] == '租户二策略'

        # 跨租户更新被拒绝
        with pytest.raises(LookupError):
            apa.save_policy(ds, {'name': '越权改名'}, policy_id=t1_id)

        # 子表整体替换不影响对方租户
        updated = apa.save_policy(ds, {'name': '租户二改名'}, policy_id=t2_id)
        assert updated['version'] == 2
        assert updated['name'] == '租户二改名'
        assert len(updated['conditions']) == 1

    with tenant_scope(1):
        page = apa.list_policies(ds)
        assert page['total'] == 1
        assert [row['id'] for row in page['items']] == [t1_id]
        assert page['items'][0]['name'] == '租户一策略'
        assert page['items'][0]['condition_count'] == 1
        assert page['items'][0]['step_count'] == 1
        assert apa.get_policy(ds, t2_id) is None

    raw = ds.query(
        'SELECT id, tenant_id, name FROM approval_policies ORDER BY id')
    assert {(r['id'], r['tenant_id']) for r in raw} == {
        (t1_id, 1), (t2_id, 2)}
    for table in ('approval_policy_conditions', 'approval_policy_steps'):
        rows = ds.query('SELECT policy_id, tenant_id FROM %s' % table)
        assert {(r['policy_id'], r['tenant_id']) for r in rows} == {
            (t1_id, 1), (t2_id, 2)}


# ---------------------------------------------------------------------------
# B21 TransportExecutionService（月台交接 / 趟次 / 上架前置）
# ---------------------------------------------------------------------------

def test_transport_execution_cross_tenant_isolated(tmp_path):
    from meta.services.transport_execution_service import (
        TransportExecutionService, TransportExecutionError,
        LOAD_STAGE_INCOMPLETE, TRIP_TASK_INVALID, INBOUND_UNLOAD_REQUIRED,
        PUTAWAY_LINE_INVALID,
    )

    ds = _ds(tmp_path, 'transport_execution_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE tasks (id TEXT PRIMARY KEY, title TEXT, type TEXT, '
            'status TEXT, priority TEXT, executor_type TEXT, task_kind TEXT, '
            'doc_ref_type TEXT, doc_ref_id TEXT, origin_key TEXT, '
            'group_id INTEGER, group_seq INTEGER, created_by TEXT, '
            'created_at TEXT, updated_at TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE warehouse_tasks (task_id TEXT, from_location_id INTEGER, '
            'to_location_id INTEGER, item_id INTEGER, uom_id INTEGER, '
            'qty REAL, base_qty REAL, batch_id INTEGER, stock_status TEXT, '
            'hu_id INTEGER, created_at TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE task_groups (id INTEGER PRIMARY KEY, group_no TEXT, '
            'group_type TEXT, title TEXT, status TEXT, org_id INTEGER, '
            'created_by TEXT, created_at TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE transport_handovers (id INTEGER PRIMARY KEY, '
            'doc_ref_type TEXT, doc_ref_id INTEGER, handover_type TEXT, '
            'seq INTEGER, actual_start_at TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE inventory_transactions (id INTEGER PRIMARY KEY, '
            'source_doc_type TEXT, source_doc_id INTEGER, '
            'transaction_type_id INTEGER, created_at TEXT, '
            'transaction_date TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE inventory_transaction_types (id INTEGER PRIMARY KEY, '
            'category TEXT)')
        ds.execute("INSERT INTO inventory_transaction_types (id, category) "
                   "VALUES (1, 'receipt')")

        # 租户 1：单据 101 已完成集货 + 卸货交接 + 过账收货
        ds.execute(
            "INSERT INTO tasks (id, status, task_kind, doc_ref_type, doc_ref_id, "
            "tenant_id) VALUES ('t1_done', 'done', 'wms_stage', "
            "'goods_receipt', 101, 1)")
        ds.execute(
            "INSERT INTO transport_handovers (id, doc_ref_type, doc_ref_id, "
            "handover_type, seq, actual_start_at, tenant_id) VALUES "
            "(1, 'goods_receipt', 101, 'unload', 1, "
            "'2026-01-01 08:00:00', 1)")
        ds.execute(
            'INSERT INTO inventory_transactions (id, source_doc_type, '
            'source_doc_id, transaction_type_id, created_at, tenant_id) VALUES '
            "(1, 'goods_receipt', 101, 1, '2026-01-01 09:00:00', 1)")
        # 租户 2：单据 202 已完成集货；单据 101 有一条本租户卸载交接
        ds.execute(
            "INSERT INTO tasks (id, status, task_kind, doc_ref_type, doc_ref_id, "
            "tenant_id) VALUES ('t2_done', 'done', 'wms_stage', "
            "'goods_receipt', 202, 2)")
        ds.execute(
            "INSERT INTO transport_handovers (id, doc_ref_type, doc_ref_id, "
            "handover_type, seq, actual_start_at, tenant_id) VALUES "
            "(2, 'goods_receipt', 101, 'return', 1, "
            "'2026-01-01 10:00:00', 2)")

    svc = TransportExecutionService(ds)

    # 1) assert_load_allowed 只认本租户集货任务
    with tenant_scope(1):
        svc.assert_load_allowed('goods_receipt', 101)
    with tenant_scope(2):
        with pytest.raises(TransportExecutionError) as exc:
            svc.assert_load_allowed('goods_receipt', 101)
        assert exc.value.code == LOAD_STAGE_INCOMPLETE
        svc.assert_load_allowed('goods_receipt', 202)

    # 2) create_putaway_tasks：卸货 / 收货过账均按租户过滤
    putaway_line = [{'item_id': 1, 'uom_id': 1, 'qty': 2,
                     'from_location_id': 1, 'to_location_id': 2}]
    with tenant_scope(1):
        first = svc.create_putaway_tasks('goods_receipt', 101, putaway_line)
        assert first['created'] == 1
        again = svc.create_putaway_tasks('goods_receipt', 101, putaway_line)
        assert again['created'] == 0
        assert again['task_ids'] == first['task_ids']
    with tenant_scope(2):
        with pytest.raises(TransportExecutionError) as exc:
            svc.create_putaway_tasks('goods_receipt', 101, putaway_line)
        assert exc.value.code == INBOUND_UNLOAD_REQUIRED

    # 3) create_transport_trip / trip_stops：任务挂接与停靠列表按租户隔离
    with tenant_scope(1):
        trip1 = svc.create_transport_trip(
            'TRIP-1', [{'seq': 1, 'task_id': 't1_done'}], org_id=10)
        group1 = trip1['group_id']
    with tenant_scope(2):
        trip2 = svc.create_transport_trip(
            'TRIP-2', [{'seq': 1, 'task_id': 't2_done'}], org_id=20)
        group2 = trip2['group_id']
        # 看不到租户 1 的任务，不能挂接
        with pytest.raises(TransportExecutionError) as exc:
            svc.create_transport_trip(
                'TRIP-X', [{'seq': 1, 'task_id': 't1_done'}], org_id=20)
        assert exc.value.code == TRIP_TASK_INVALID
        assert svc.trip_stops(group1) == []
        stops2 = svc.trip_stops(group2)
        assert [row['id'] for row in stops2] == ['t2_done']
    with tenant_scope(1):
        stops1 = svc.trip_stops(group1)
        assert [row['id'] for row in stops1] == ['t1_done']
        assert svc.trip_stops(group2) == []

    # 4) reconcile_handovers：计数与库存事务检查均只统计本租户
    with tenant_scope(1):
        rec1 = svc.reconcile_handovers('goods_receipt', 101,
                                       expected={'unload': 1})
        assert rec1['ok'] is True
        assert rec1['counts'] == {'unload': 1}
    with tenant_scope(2):
        rec2 = svc.reconcile_handovers('goods_receipt', 101)
        assert rec2['counts'] == {'return': 1}
        # 租户 1 的单据 101 有库存事务，租户 2 自己这条 return 看不到它
        assert rec2['ok'] is True

    raw_groups = ds.query(
        'SELECT id, tenant_id FROM task_groups ORDER BY id')
    assert {(r['id'], r['tenant_id']) for r in raw_groups} == {
        (group1, 1), (group2, 2)}
    raw_tasks = ds.query(
        "SELECT id, tenant_id FROM tasks WHERE task_kind = 'wms_putaway'")
    assert len(raw_tasks) == 1 and raw_tasks[0]['tenant_id'] == 1
    raw_wt = ds.query('SELECT tenant_id FROM warehouse_tasks')
    assert [r['tenant_id'] for r in raw_wt] == [1]


# ---------------------------------------------------------------------------
# B22 ImportStagingService（导入暂存行落库 / 汇总 / 回写 / 清理）
# ---------------------------------------------------------------------------

def test_import_staging_cross_tenant_isolated(tmp_path):
    from datetime import datetime, timedelta
    from openpyxl import Workbook
    from meta.services.import_staging_service import ImportStagingService

    ds = _ds(tmp_path, 'import_staging_tenant.db')
    recent_at = (datetime.now() - timedelta(days=1)).strftime(
        '%Y-%m-%d %H:%M:%S')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE import_staging_rows (id INTEGER PRIMARY KEY, '
            'batch_run_id INTEGER, batch_no TEXT, object_type TEXT, '
            'row_no INTEGER, raw_payload TEXT, status TEXT, error_field TEXT, '
            'error_code TEXT, error_message TEXT, target_record_id INTEGER, '
            'created_at TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        # 租户 1：批次 STG-T1（2 行 pending）+ 过期批次 STG-OLD1
        ds.execute(
            "INSERT INTO import_staging_rows (id, batch_no, object_type, row_no, "
            "raw_payload, status, created_at, tenant_id) VALUES "
            "(1, 'STG-T1', 'item', 1, '{}', 'pending', ?, 1)", (recent_at,))
        ds.execute(
            "INSERT INTO import_staging_rows (id, batch_no, object_type, row_no, "
            "raw_payload, status, created_at, tenant_id) VALUES "
            "(2, 'STG-T1', 'item', 2, '{}', 'pending', ?, 1)", (recent_at,))
        ds.execute(
            "INSERT INTO import_staging_rows (id, batch_no, object_type, row_no, "
            "raw_payload, status, created_at, tenant_id) VALUES "
            "(3, 'STG-OLD1', 'item', 1, '{}', 'pending', '2020-01-01 00:00:00', 1)")
        # 租户 2：同名批次 STG-T1（独立）+ 过期批次 STG-OLD2
        ds.execute(
            "INSERT INTO import_staging_rows (id, batch_no, object_type, row_no, "
            "raw_payload, status, created_at, tenant_id) VALUES "
            "(4, 'STG-T1', 'item', 1, '{}', 'pending', ?, 2)", (recent_at,))
        ds.execute(
            "INSERT INTO import_staging_rows (id, batch_no, object_type, row_no, "
            "raw_payload, status, created_at, tenant_id) VALUES "
            "(5, 'STG-OLD2', 'item', 1, '{}', 'pending', '2020-01-01 00:00:00', 2)")

    svc = ImportStagingService(ds, export_root=str(tmp_path / 'exports'))

    with tenant_scope(1):
        assert svc.has_batch('STG-T1') is True
        assert svc.has_batch('STG-OLD2') is False
        assert svc.summary('STG-T1')['total'] == 2
        assert svc.summary('STG-OLD2')['total'] == 0
        batches, total = svc.list_batches()
        assert total == 2
        assert {row['batch_no'] for row in batches} == {'STG-T1', 'STG-OLD1'}
        rows, row_total = svc.list_rows('STG-T1')
        assert row_total == 2 and len(rows) == 2
        assert svc.get_row('STG-T1', 'item', 1)['id'] == 1
        assert svc.get_row('STG-T1', 'item', 3) is None

        # 跨租户回写：租户 2 的行改不动
        assert svc._mark_row('STG-T1', 'item', 1, 'skipped',
                             None, None, 'x') >= 1
        svc.apply_result('STG-T1', {'item': {'failed': 0}})
        info = svc.batch_info('STG-T1')
        assert info is not None

    with tenant_scope(2):
        rows2, total2 = svc.list_rows('STG-T1')
        assert total2 == 1
        assert rows2[0]['id'] == 4
        assert rows2[0]['status'] == 'pending'
        assert svc.get_row('STG-T1', 'item', 1)['id'] == 4
        assert svc.get_row('STG-T1', 'item', 2) is None

    # stage_workbook 写入按租户落 tenant_id
    book_path = tmp_path / 'staging.xlsx'
    wb = Workbook()
    ws = wb.active
    ws.title = 'Items'
    ws.append(['code', 'name'])
    ws.append(['A1', '甲'])
    wb.save(str(book_path))
    sheets = [{'name': 'Items', 'object_type': 'item',
               'columns': ['code', 'name']}]
    with tenant_scope(1):
        staged1 = svc.stage_workbook('STG-INS', str(book_path), sheets)
        assert staged1['staged_rows'] == 1
    with tenant_scope(2):
        staged2 = svc.stage_workbook('STG-INS', str(book_path), sheets)
        assert staged2['staged_rows'] == 1
        rows_ins, total_ins = svc.list_rows('STG-INS')
        assert total_ins == 1

    raw_ins = ds.query(
        "SELECT tenant_id FROM import_staging_rows WHERE batch_no = 'STG-INS'")
    assert sorted(r['tenant_id'] for r in raw_ins) == [1, 2]

    # purge_expired 只清理本租户过期批次
    with tenant_scope(1):
        assert svc.purge_expired(ttl_days=7) == 1
        assert svc.has_batch('STG-OLD1') is False
    with tenant_scope(2):
        assert svc.has_batch('STG-OLD2') is True
        assert svc.purge_expired(ttl_days=7) == 1
        assert svc.has_batch('STG-OLD2') is False


# ---------------------------------------------------------------------------
# B23 ServiceAcceptanceService（验收事件 / 计划行回写 / 履约行推进）
# ---------------------------------------------------------------------------

def test_service_acceptance_cross_tenant_isolated(tmp_path):
    from meta.services.service_acceptance_facts import (
        accepted_qty_total, requires_customer_signoff,
    )
    from meta.services.service_acceptance_service import (
        ERR_QTY_OVERFLOW, ERR_SCHEDULE_MISSING,
        ServiceAcceptanceError, ServiceAcceptanceService,
    )

    ds = _ds(tmp_path, 'service_acceptance_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE sales_order_schedules (id INTEGER PRIMARY KEY, '
            'order_id INTEGER, line_id INTEGER, schedule_kind TEXT, '
            'promised_qty REAL, promised_date TEXT, status TEXT, '
            'accepted_qty REAL, accepted_at TEXT, accepted_by INTEGER, '
            'acceptance_evidence_ref TEXT, service_visit_no INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE sales_order_lines (id INTEGER PRIMARY KEY, '
            'order_id INTEGER, qty REAL, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE work_orders (id INTEGER PRIMARY KEY, schedule_id INTEGER, '
            'status TEXT, updated_at TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE service_events (id TEXT PRIMARY KEY, '
            'work_order_id INTEGER, event_type TEXT, occurred_at TEXT, '
            'actor TEXT, payload TEXT, note TEXT, dedupe_key TEXT UNIQUE, '
            'created_at TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE fulfillment_orders (id INTEGER PRIMARY KEY, '
            'order_id INTEGER, status TEXT, execution_channel TEXT, '
            'fulfillment_type TEXT, source_object_type TEXT, '
            'source_profile_key TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE fulfillment_order_lines (id INTEGER PRIMARY KEY, '
            'fulfillment_order_id INTEGER, order_line_id INTEGER, status TEXT, '
            'qty_requested REAL, qty_cancelled REAL, qty_allocated REAL, '
            'qty_shipped REAL, qty_fulfilled REAL, location_id INTEGER, '
            'allocated_at TEXT, shipped_at TEXT, delivered_at TEXT, '
            'picked_up_at TEXT, cancelled_at TEXT, rejected_at TEXT, '
            'reject_reason TEXT, status_reason TEXT, updated_at TEXT, '
            'superseded_by_line_id INTEGER, change_version INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE fulfillment_source_profiles (id INTEGER PRIMARY KEY, '
            'profile_key TEXT, source_object_type TEXT, allowed_channels TEXT, '
            'enabled INTEGER, acceptance_source TEXT)')

        # 租户 1：订单行 500 / 计划行 700 / 工单 900 / 履约单 300 + 行 400
        ds.execute("INSERT INTO sales_order_lines (id, order_id, qty, tenant_id) "
                   "VALUES (500, 1, 10, 1)")
        ds.execute("INSERT INTO sales_order_schedules (id, order_id, line_id, "
                   "schedule_kind, promised_qty, promised_date, status, "
                   "accepted_qty, service_visit_no, tenant_id) "
                   "VALUES (700, 1, 500, 'service', 10, '2026-12-20', "
                   "'planned', 0, 1, 1)")
        ds.execute("INSERT INTO work_orders (id, schedule_id, status, tenant_id) "
                   "VALUES (900, 700, 'in_progress', 1)")
        ds.execute("INSERT INTO fulfillment_orders (id, order_id, status, "
                   "execution_channel, tenant_id) "
                   "VALUES (300, 1, 'open', 'acceptance', 1)")
        ds.execute("INSERT INTO fulfillment_order_lines (id, fulfillment_order_id, "
                   "order_line_id, status, qty_requested, qty_cancelled, "
                   "qty_fulfilled, tenant_id) "
                   "VALUES (400, 300, 500, 'pending', 10, 0, 0, 1)")
        # 租户 2：订单行 501 / 计划行 701 / 工单 901 / 履约单 301 + 行 401
        ds.execute("INSERT INTO sales_order_lines (id, order_id, qty, tenant_id) "
                   "VALUES (501, 1, 8, 2)")
        ds.execute("INSERT INTO sales_order_schedules (id, order_id, line_id, "
                   "schedule_kind, promised_qty, promised_date, status, "
                   "accepted_qty, service_visit_no, tenant_id) "
                   "VALUES (701, 1, 501, 'service', 8, '2026-12-20', "
                   "'planned', 0, 1, 2)")
        ds.execute("INSERT INTO work_orders (id, schedule_id, status, tenant_id) "
                   "VALUES (901, 701, 'in_progress', 2)")
        ds.execute("INSERT INTO fulfillment_orders (id, order_id, status, "
                   "execution_channel, tenant_id) "
                   "VALUES (301, 1, 'open', 'acceptance', 2)")
        ds.execute("INSERT INTO fulfillment_order_lines (id, fulfillment_order_id, "
                   "order_line_id, status, qty_requested, qty_cancelled, "
                   "qty_fulfilled, tenant_id) "
                   "VALUES (401, 301, 501, 'pending', 8, 0, 0, 2)")
        # 跨租户诱饵：租户 1 名下履约行指向租户 2 的订单行 501（qty_requested=1）
        ds.execute("INSERT INTO fulfillment_order_lines (id, fulfillment_order_id, "
                   "order_line_id, status, qty_requested, qty_cancelled, "
                   "qty_fulfilled, tenant_id) "
                   "VALUES (399, 300, 501, 'pending', 1, 0, 0, 1)")

    svc = ServiceAcceptanceService(ds)

    with tenant_scope(1):
        # 跨租户计划行不可见
        with pytest.raises(ServiceAcceptanceError) as exc:
            svc.accept(701, qty=1)
        assert exc.value.code == ERR_SCHEDULE_MISSING
        assert svc._current_status(701) is None

        first = svc.accept(700, qty=4, actor=1, evidence_ref='EV-T1')
        assert first['duplicate'] is False
        assert first['accepted_qty'] == pytest.approx(4.0)
        assert accepted_qty_total(ds, 700) == pytest.approx(4.0)
        assert accepted_qty_total(ds, 701) == pytest.approx(0.0)
        assert requires_customer_signoff(ds, 700) is False
        assert requires_customer_signoff(ds, 701) is False

    with tenant_scope(2):
        # 租户 1 的履约行 399（qty_requested=1）不可见，上限仍按自身行 401（8）
        second = svc.accept(701, qty=5)
        assert second['accepted_qty'] == pytest.approx(5.0)
        assert second['promised_qty'] == pytest.approx(8.0)
        assert accepted_qty_total(ds, 700) == pytest.approx(0.0)
        assert accepted_qty_total(ds, 701) == pytest.approx(5.0)
        assert svc._current_status(700) is None
        with pytest.raises(ServiceAcceptanceError) as exc2:
            svc.accept(701, qty=4)  # 5 + 4 > 8
        assert exc2.value.code == ERR_QTY_OVERFLOW
        assert accepted_qty_total(ds, 701) == pytest.approx(5.0)

        # 无法完成：仅取消本租户计划行与工单
        closed = svc.close(701, outcome='unable', reason='客户现场无法作业')
        assert closed['schedule_status'] == 'cancelled'

    ev_rows = ds.query('SELECT event_type, tenant_id FROM service_events')
    assert sorted((r['event_type'], r['tenant_id']) for r in ev_rows) == [
        ('accept', 1), ('accept', 2), ('close', 2)]

    wo_rows = ds.query('SELECT id, status, tenant_id FROM work_orders ORDER BY id')
    assert [(r['id'], r['status'], r['tenant_id']) for r in wo_rows] == [
        (900, 'in_progress', 1), (901, 'Cancelled', 2)]

    line_rows = ds.query(
        'SELECT id, status, qty_fulfilled, tenant_id FROM fulfillment_order_lines '
        'WHERE id IN (400, 401) ORDER BY id')
    assert [(r['id'], r['tenant_id']) for r in line_rows] == [
        (400, 1), (401, 2)]
    assert line_rows[0]['status'] == 'partially_fulfilled'
    assert line_rows[0]['qty_fulfilled'] == pytest.approx(4.0)
    assert line_rows[1]['status'] == 'partially_fulfilled'
    assert line_rows[1]['qty_fulfilled'] == pytest.approx(5.0)


# ---------------------------------------------------------------------------
# B24 PickupService（提货单 / 核销流水 / 履约行回写）
# ---------------------------------------------------------------------------

def test_pickup_cross_tenant_isolated(tmp_path, monkeypatch):
    from meta.services.document_number_service import DocumentNumberService
    from meta.services.pickup_service import PickupError, PickupService

    monkeypatch.setattr(
        DocumentNumberService, 'allocate_for',
        lambda self, object_type, payload, required=False: 'PKU-20261216-000001')

    ds = _ds(tmp_path, 'pickup_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE fulfillment_orders (id INTEGER PRIMARY KEY, '
            'fulfillment_no TEXT, order_id INTEGER, fulfillment_type TEXT, '
            'execution_channel TEXT, status TEXT, fulfillment_derived_at TEXT, '
            'created_at TEXT, updated_at TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE fulfillment_order_lines (id INTEGER PRIMARY KEY, '
            'fulfillment_order_id INTEGER, order_line_id INTEGER, '
            'superseded_by_line_id INTEGER, item_id INTEGER, uom_id INTEGER, '
            'location_id INTEGER, qty_requested REAL, qty_fulfilled REAL, '
            'qty_cancelled REAL, status TEXT, picked_up_at TEXT, '
            'created_at TEXT, updated_at TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE fulfillment_pickups (id INTEGER PRIMARY KEY, '
            'fulfillment_order_id INTEGER, pickup_code TEXT, pickup_mode TEXT, '
            'pickup_location_id INTEGER, authorized_pickup_name TEXT, '
            'authorized_pickup_phone TEXT, ready_at TEXT, '
            'pickup_expires_at TEXT, picked_up_at TEXT, '
            'pickup_operator_id TEXT, status TEXT, created_at TEXT, '
            'updated_at TEXT, created_by TEXT, updated_by TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE fulfillment_pickup_lines (id INTEGER PRIMARY KEY, '
            'fulfillment_pickup_id INTEGER, fulfillment_line_id INTEGER, '
            'seq INTEGER, qty_picked REAL, picked_at TEXT, operator_id TEXT, '
            'idempotency_key TEXT, created_at TEXT, created_by TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE change_events (id INTEGER PRIMARY KEY, '
            'object_type TEXT, object_id INTEGER, event_type TEXT, '
            'changed_fields TEXT, old_values TEXT, new_values TEXT, '
            'payload TEXT, channels TEXT, status TEXT, '
            'retry_count INTEGER DEFAULT 0, created_at TEXT, '
            'delivered_at TEXT, audit_log_id INTEGER, retention_until TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')

        # 租户 1：履约单 100 + 履约行 900
        ds.execute("INSERT INTO fulfillment_orders (id, fulfillment_no, "
                   "order_id, status, tenant_id) "
                   "VALUES (100, 'FO-T1', 10, 'in_progress', 1)")
        ds.execute("INSERT INTO fulfillment_order_lines (id, fulfillment_order_id, "
                   "order_line_id, qty_requested, qty_fulfilled, qty_cancelled, "
                   "status, tenant_id) VALUES (900, 100, 501, 10, 0, 0, 'packed', 1)")
        # 租户 2：履约单 200 + 履约行 910
        ds.execute("INSERT INTO fulfillment_orders (id, fulfillment_no, "
                   "order_id, status, tenant_id) "
                   "VALUES (200, 'FO-T2', 20, 'in_progress', 2)")
        ds.execute("INSERT INTO fulfillment_order_lines (id, fulfillment_order_id, "
                   "order_line_id, qty_requested, qty_fulfilled, qty_cancelled, "
                   "status, tenant_id) VALUES (910, 200, 502, 8, 0, 0, 'packed', 2)")

    svc = PickupService(ds)

    with tenant_scope(1):
        with pytest.raises(PickupError) as exc:
            svc.ensure_pickup(200)
        assert exc.value.rule == 'PICKUP_ORDER_NOT_FOUND'
        p1 = svc.ensure_pickup(100)
        assert p1['fulfillment_order_id'] == 100

    with tenant_scope(2):
        with pytest.raises(PickupError) as exc2:
            svc.ensure_pickup(100)
        assert exc2.value.rule == 'PICKUP_ORDER_NOT_FOUND'
        p2 = svc.ensure_pickup(200)
        assert p2['fulfillment_order_id'] == 200

    with tenant_scope(1):
        # 租户 2 提货单不可见
        with pytest.raises(PickupError) as exc3:
            svc.mark_ready(p2['id'])
        assert exc3.value.rule == 'PICKUP_NOT_FOUND'
        svc.mark_ready(p1['id'])
        # 租户 2 履约行不可见
        with pytest.raises(PickupError) as exc4:
            svc.confirm_pickup(100, 'req-t1-cross',
                               [{'fulfillment_line_id': 910, 'qty_picked': 1}])
        assert exc4.value.rule == 'PICKUP_LINE_NOT_FOUND'
        # 租户 2 履约单不可见
        with pytest.raises(PickupError) as exc5:
            svc.confirm_pickup(200, 'req-t1-cross2',
                               [{'fulfillment_line_id': 900, 'qty_picked': 1}])
        assert exc5.value.rule == 'PICKUP_ORDER_NOT_FOUND'
        done = svc.confirm_pickup(100, 'req-t1',
                                  [{'fulfillment_line_id': 900, 'qty_picked': 4}])
        assert done['pickup_lines'][0]['qty_picked'] == pytest.approx(4.0)

    with tenant_scope(2):
        svc.mark_ready(p2['id'])
        done2 = svc.confirm_pickup(200, 'req-t2',
                                   [{'fulfillment_line_id': 910, 'qty_picked': 3}])
        assert done2['pickup_lines'][0]['qty_picked'] == pytest.approx(3.0)

    pickup_rows = ds.query(
        'SELECT id, fulfillment_order_id, tenant_id FROM fulfillment_pickups '
        'ORDER BY id')
    assert [(r['fulfillment_order_id'], r['tenant_id']) for r in pickup_rows] == [
        (100, 1), (200, 2)]

    pl_rows = ds.query(
        'SELECT fulfillment_line_id, tenant_id FROM fulfillment_pickup_lines '
        'ORDER BY id')
    assert [(r['fulfillment_line_id'], r['tenant_id']) for r in pl_rows] == [
        (900, 1), (910, 2)]

    line_rows = ds.query(
        'SELECT id, status, qty_fulfilled, tenant_id FROM fulfillment_order_lines '
        'ORDER BY id')
    assert [(r['id'], r['status'], r['tenant_id']) for r in line_rows] == [
        (900, 'partially_fulfilled', 1), (910, 'partially_fulfilled', 2)]
    assert line_rows[0]['qty_fulfilled'] == pytest.approx(4.0)
    assert line_rows[1]['qty_fulfilled'] == pytest.approx(3.0)


# ---------------------------------------------------------------------------
# B25 PurchaseContractGuardService（合同 / 合同行 / 期次引用）
# ---------------------------------------------------------------------------

def test_purchase_contract_guard_cross_tenant_isolated(tmp_path):
    from meta.services.purchase_contract_guard_service import (
        PurchaseContractGuardError, PurchaseContractGuardService,
    )

    ds = _ds(tmp_path, 'purchase_contract_guard_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE purchase_contracts (id INTEGER PRIMARY KEY, '
            'contract_no TEXT, status TEXT, supplier_party_id INTEGER, '
            'purchase_org_id INTEGER, purchase_legal_entity_id INTEGER, '
            'org_id INTEGER, currency_id INTEGER, effective_from TEXT, '
            'effective_to TEXT, payment_term_id INTEGER, incoterm_code TEXT, '
            'document_type_id INTEGER, net_amount REAL, gross_amount REAL, '
            'approval_status TEXT, approved_by INTEGER, approved_at TEXT, '
            'terminated_reason TEXT, reopen_reason TEXT, over_release_mode TEXT, '
            'amount_limit REAL, min_release_amount REAL, '
            'is_frozen INTEGER DEFAULT 0, previous_contract_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE purchase_contract_lines (id INTEGER PRIMARY KEY, '
            'contract_id INTEGER, line_no INTEGER, line_type_id INTEGER, '
            'status TEXT, contract_qty REAL, contract_amount REAL, '
            'min_release_qty REAL, uom_id INTEGER, item_id INTEGER, '
            'unit_price REAL, rate_table_id INTEGER, tax_code_id INTEGER, '
            'tax_rate_percent REAL, line_from TEXT, line_to TEXT, measure TEXT, '
            'service_start_date TEXT, service_end_date TEXT, '
            'service_acceptance_required INTEGER, billing_method TEXT, '
            'description TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE purchase_contract_schedules (id INTEGER PRIMARY KEY, '
            'contract_line_id INTEGER, planned_qty REAL, ratio_percent REAL, '
            'period_from TEXT, period_to TEXT, milestone_type TEXT, status TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')

        # 租户 1：合同 1（自引用续签链诱饵）+ 行 10
        ds.execute("INSERT INTO purchase_contracts (id, contract_no, status, "
                   "supplier_party_id, purchase_org_id, currency_id, "
                   "effective_from, effective_to, previous_contract_id, "
                   "tenant_id) VALUES (1, 'PC-T1', 'active', 10, 1, 1, "
                   "'2026-01-01', '2026-12-31', 1, 1)")
        ds.execute("INSERT INTO purchase_contract_lines (id, contract_id, "
                   "line_no, status, contract_qty, measure, line_from, line_to, "
                   "tenant_id) VALUES (10, 1, 1, 'open', 100, 'quantity', "
                   "'2026-01-01', '2026-12-31', 1)")
        # 租户 2：合同 2 + 行 20
        ds.execute("INSERT INTO purchase_contracts (id, contract_no, status, "
                   "supplier_party_id, purchase_org_id, currency_id, "
                   "effective_from, effective_to, tenant_id) "
                   "VALUES (2, 'PC-T2', 'active', 20, 2, 1, "
                   "'2026-01-01', '2026-12-31', 2)")
        ds.execute("INSERT INTO purchase_contract_lines (id, contract_id, "
                   "line_no, status, contract_qty, measure, line_from, line_to, "
                   "tenant_id) VALUES (20, 2, 1, 'open', 50, 'quantity', "
                   "'2026-01-01', '2026-12-31', 2)")

    svc = PurchaseContractGuardService(ds)

    with tenant_scope(1):
        # 跨租户合同引用不可见
        with pytest.raises(PurchaseContractGuardError) as exc:
            svc.validate_order_write({'contract_id': 2})
        assert exc.value.rule == 'G-PC-6'
        with pytest.raises(PurchaseContractGuardError) as exc2:
            svc.validate_line_write({'contract_line_id': 20, 'qty': 1})
        assert exc2.value.rule == 'G-PC-7'
        with pytest.raises(PurchaseContractGuardError) as exc3:
            svc.validate_schedule_write({'contract_line_id': 20,
                                         'planned_qty': 5})
        assert exc3.value.rule == 'G-PC-10'
        # 本租户合同可见且供应商校验仍生效
        assert svc.validate_order_write({'contract_id': 1}) is None
        with pytest.raises(PurchaseContractGuardError) as exc4:
            svc.validate_order_write({'contract_id': 1,
                                      'supplier_party_id': 999})
        assert exc4.value.rule == 'G-PC-3'
        assert svc.validate_line_write({'contract_line_id': 10, 'qty': 5}) is None
        assert svc.validate_schedule_write(
            {'contract_line_id': 10, 'planned_qty': 5,
             'period_from': '2026-06-01'}) is None

    with tenant_scope(2):
        # 租户 1 合同（含自引用续签链）对租户 2 不可见，不会误判循环
        with pytest.raises(PurchaseContractGuardError) as exc5:
            svc.validate_order_write({'contract_id': 1})
        assert exc5.value.rule == 'G-PC-6'
        assert svc.validate_contract_write(
            {'id': 202, 'previous_contract_id': 1}) is None
        assert svc.validate_order_write({'contract_id': 2}) is None
        assert svc.validate_line_write({'contract_line_id': 20, 'qty': 5}) is None
        assert svc.validate_schedule_write(
            {'contract_line_id': 20, 'planned_qty': 5,
             'period_from': '2026-06-01'}) is None


# ---------------------------------------------------------------------------
# B26 附件平台（附件 / 链接 / 目标存在性 / 软删）
# ---------------------------------------------------------------------------

def test_attachment_cross_tenant_isolated(tmp_path):
    from meta.core.error_codes import ErrorCode
    from meta.services import attachment_service as att

    from meta.core.models import registry
    if not registry._initialized:
        from meta.core.yaml_loader import (register_from_directory,
                                           get_yaml_schema_dir)
        register_from_directory(get_yaml_schema_dir())

    ds = _ds(tmp_path, 'attachment_tenant.db')
    with ds.transaction():
        ds.execute('CREATE TABLE sales_orders (id INTEGER PRIMARY KEY, '
                   'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE attachments (id INTEGER PRIMARY KEY, '
            'created_at TEXT, created_by TEXT, updated_by TEXT, '
            'original_file_name TEXT, display_name TEXT, mime_type TEXT, '
            'size_bytes INTEGER, sha256 TEXT, storage_backend TEXT, '
            'storage_key TEXT, category TEXT, status TEXT, scan_status TEXT, '
            'uploaded_by TEXT, uploaded_at TEXT, description TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE attachment_links (id INTEGER PRIMARY KEY, '
            'created_at TEXT, created_by TEXT, updated_by TEXT, '
            'attachment_id INTEGER, target_type TEXT, target_id INTEGER, '
            'link_role TEXT, seq INTEGER, is_primary INTEGER, '
            'visibility TEXT, status TEXT, description TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')

        ds.execute('INSERT INTO sales_orders (id, tenant_id) VALUES (10, 1)')
        ds.execute('INSERT INTO sales_orders (id, tenant_id) VALUES (20, 2)')
        ds.execute('INSERT INTO sales_orders (id, tenant_id) VALUES (21, 2)')
        ds.execute(
            "INSERT INTO attachments (id, created_at, created_by, updated_by, "
            "original_file_name, display_name, mime_type, size_bytes, sha256, "
            "storage_backend, storage_key, category, status, scan_status, "
            "uploaded_by, uploaded_at, description, tenant_id) VALUES "
            "(100, '2026-12-01T00:00:00', 'tester', 'tester', 'a.pdf', 'a', "
            "'application/pdf', 1024, 'sha1', 'fs', "
            "'tenants/1/attachments/a', 'other', 'active', 'unchecked', "
            "'tester', '2026-12-01T00:00:00', '', 1)")
        ds.execute(
            "INSERT INTO attachments (id, created_at, created_by, updated_by, "
            "original_file_name, display_name, mime_type, size_bytes, sha256, "
            "storage_backend, storage_key, category, status, scan_status, "
            "uploaded_by, uploaded_at, description, tenant_id) VALUES "
            "(200, '2026-12-01T00:00:00', 'other2', 'other2', 'b.pdf', 'b', "
            "'application/pdf', 1024, 'sha2', 'fs', "
            "'tenants/2/attachments/b', 'other', 'active', 'unchecked', "
            "'other2', '2026-12-01T00:00:00', '', 2)")
        ds.execute(
            "INSERT INTO attachment_links (id, created_at, created_by, "
            "updated_by, attachment_id, target_type, target_id, link_role, "
            "seq, is_primary, visibility, status, description, tenant_id) "
            "VALUES (1000, '2026-12-01T00:00:00', 'tester', 'tester', 100, "
            "'sales_order', 10, 'supporting', 10, 0, 'internal', 'active', "
            "'', 1)")
        ds.execute(
            "INSERT INTO attachment_links (id, created_at, created_by, "
            "updated_by, attachment_id, target_type, target_id, link_role, "
            "seq, is_primary, visibility, status, description, tenant_id) "
            "VALUES (2000, '2026-12-01T00:00:00', 'other2', 'other2', 200, "
            "'sales_order', 20, 'supporting', 20, 0, 'internal', 'active', "
            "'', 2)")

    att._table_cache.clear()
    att.init_attachment_service(ds)
    try:
        admin = {'user_id': 1, 'user_name': 'tester', 'is_admin': True}
        with tenant_scope(1):
            assert att._get_attachment(100)['id'] == 100
            assert att._get_attachment(200) is None
            assert att._get_link(1000)['id'] == 1000
            assert att._get_link(2000) is None
            assert att._active_link_count('sales_order', 10) == 1
            assert att._active_link_count('sales_order', 20) == 0
            assert att._next_seq('sales_order', 10) == 20
            assert att._next_seq('sales_order', 20) == 10
            assert att.assert_attachment_access(100, user=admin)['id'] == 100
            listed = att.list_by_target('sales_order', 10, user=admin)
            assert listed['total'] == 1
            assert listed['items'][0]['id'] == 100
            assert att.list_by_target('sales_order', 20, user=admin)['total'] == 0

            # 跨租户目标不可见：不可挂接 / 不可删 / 不可解绑 / 不可下载
            with pytest.raises(att.AttachmentError) as exc:
                att.create_link(100, 'sales_order', 20, user=admin)
            assert exc.value.code == ErrorCode.ATTACHMENT_TARGET_DELETED.value
            with pytest.raises(att.AttachmentError) as exc2:
                att.delete_attachment(200, user=admin)
            assert exc2.value.code == ErrorCode.ATTACHMENT_NOT_FOUND.value
            with pytest.raises(att.AttachmentError) as exc3:
                att.unlink(2000, user=admin)
            assert exc3.value.code == ErrorCode.ATTACHMENT_LINK_NOT_FOUND.value
            with pytest.raises(att.AttachmentError) as exc4:
                att.open_content(200, user=admin)
            assert exc4.value.code == ErrorCode.ATTACHMENT_NOT_FOUND.value
            with pytest.raises(att.AttachmentError) as exc5:
                att.open_content(200, target_type='sales_order', target_id=20,
                                 user=admin)
            assert exc5.value.code == ErrorCode.ATTACHMENT_NOT_FOUND.value

            # 本租户解绑 / 软删仍正常，且不波及其他租户
            assert att.unlink(1000, user=admin)['link']['status'] == 'deleted'
            assert att.delete_attachment(100, user=admin)[
                'attachment']['status'] == 'deleted'
            raw_link = ds.execute(
                'SELECT status, tenant_id FROM attachment_links WHERE id = ?',
                (1000,)).fetchone()
            assert tuple(raw_link) == ('deleted', 1)

        with tenant_scope(2):
            assert att._get_attachment(100) is None
            assert att._get_link(1000) is None
            assert att._get_attachment(200)['status'] == 'active'
            assert att._get_link(2000)['status'] == 'active'
            assert att._active_link_count('sales_order', 20) == 1
            assert att._next_seq('sales_order', 21) == 10
            listed2 = att.list_by_target('sales_order', 20, user=admin)
            assert listed2['total'] == 1
            assert listed2['items'][0]['id'] == 200
            with pytest.raises(att.AttachmentError) as exc6:
                att.assert_attachment_access(100, user=admin)
            assert exc6.value.code == ErrorCode.ATTACHMENT_NOT_FOUND.value

            # 同租户新建链接：tenant_id 盖章 + seq 按本租户计算
            created = att.create_link(200, 'sales_order', 21, user=admin)
            link_row = att._get_link(created['link']['id'])
            assert link_row['tenant_id'] == 2
            assert link_row['seq'] == 10
            # 租户 1 的目标对租户 2 同样不可见
            with pytest.raises(att.AttachmentError) as exc7:
                att.create_link(200, 'sales_order', 10, user=admin)
            assert exc7.value.code == ErrorCode.ATTACHMENT_TARGET_DELETED.value
    finally:
        att.init_attachment_service(None)
        att._table_cache.clear()


# ---------------------------------------------------------------------------
# B27 job_run_store（作业 run / 触发器租户隔离 + 调度器平台路径）
# ---------------------------------------------------------------------------

def test_job_run_store_cross_tenant_isolated(tmp_path):
    from meta.core.job_run_store import JobRunStore
    from meta.core.tenant_context import system_scope
    from meta.core.tenant_sql_guard import reset_tenant_column_cache
    from meta.tests import inventory_test_doubles as inv
    from meta.tests import test_db_support as _tds

    reset_tenant_column_cache()
    conn = _tds.new_compat_conn('job_run_tenant.db', tmp_path=tmp_path)
    conn.executescript(
        'CREATE TABLE job_definitions ('
        'id INTEGER PRIMARY KEY, code TEXT UNIQUE, name TEXT, '
        'description TEXT, handler TEXT, default_params TEXT, '
        'timeout_seconds INTEGER DEFAULT 300, max_attempts INTEGER DEFAULT 3, '
        'backoff_seconds INTEGER DEFAULT 60, status TEXT DEFAULT \'active\', '
        'created_at TEXT, updated_at TEXT);'
        'CREATE TABLE job_triggers ('
        'id INTEGER PRIMARY KEY, job_id INTEGER, trigger_type TEXT, '
        'cron_expr TEXT, interval_seconds INTEGER, params_override TEXT, '
        'timezone TEXT, enabled INTEGER DEFAULT 1, next_run_at REAL, '
        'last_run_at REAL, created_at TEXT, updated_at TEXT, '
        'tenant_id INTEGER NOT NULL DEFAULT 0);'
        'CREATE TABLE task_runs ('
        'id INTEGER PRIMARY KEY, run_key TEXT, job_id INTEGER, '
        'trigger_id INTEGER, task_id INTEGER, status TEXT, params TEXT, '
        'attempt INTEGER, max_attempts INTEGER, scheduled_for REAL, '
        'progress TEXT, result TEXT, error TEXT, worker_id TEXT, '
        'claimed_at REAL, started_at REAL, finished_at REAL, '
        'duration_ms INTEGER, lease_until REAL, next_retry_at REAL, '
        'created_at TEXT, updated_at TEXT, '
        'tenant_id INTEGER NOT NULL DEFAULT 0);'
    )
    conn.execute(
        "INSERT INTO job_definitions (id, code, name, handler, default_params, "
        "created_at, updated_at) VALUES (1, 'job_a', 'A', 'noop', '{}', "
        "'2026-12-01 00:00:00', '2026-12-01 00:00:00')")
    conn.execute(
        "INSERT INTO job_definitions (id, code, name, handler, default_params, "
        "created_at, updated_at) VALUES (2, 'job_b', 'B', 'noop', '{}', "
        "'2026-12-01 00:00:00', '2026-12-01 00:00:00')")

    conn.executemany(
        'INSERT INTO job_triggers (id, job_id, trigger_type, cron_expr, '
        'interval_seconds, params_override, timezone, enabled, next_run_at, '
        'last_run_at, created_at, updated_at, tenant_id) '
        'VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',
        [
            (100, 1, 'cron', '*/5 * * * *', None, '{}', 'Asia/Shanghai', 1,
             1000, None, '2026-12-01 00:00:00', '2026-12-01 00:00:00', 1),
            (200, 1, 'cron', '*/10 * * * *', None, '{}', 'Asia/Shanghai', 1,
             1000, None, '2026-12-01 00:00:00', '2026-12-01 00:00:00', 2),
            (201, 2, 'interval', None, 60, '{}', 'Asia/Shanghai', 1,
             1000, None, '2026-12-01 00:00:00', '2026-12-01 00:00:00', 2),
        ])
    conn.executemany(
        'INSERT INTO task_runs (id, run_key, job_id, trigger_id, task_id, '
        'status, params, attempt, max_attempts, scheduled_for, progress, '
        'result, error, worker_id, claimed_at, started_at, finished_at, '
        'duration_ms, lease_until, next_retry_at, created_at, updated_at, '
        'tenant_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
        [
            (1001, 't:1000', 1, 100, None, 'failed', '{}', 1, 3, 1000,
             None, None, None, None, None, None, None, None, None, None,
             '2026-12-01 00:00:00', '2026-12-01 00:00:00', 1),
            (1002, 't:2000', 1, 200, None, 'failed', '{}', 1, 3, 1000,
             None, None, None, None, None, None, None, None, None, None,
             '2026-12-01 00:00:00', '2026-12-01 00:00:00', 2),
            (1003, 'manual:a1', 1, None, None, 'pending', '{}', 1, 3, 1000,
             None, None, None, None, None, None, None, None, None, None,
             '2026-12-01 00:00:00', '2026-12-01 00:00:00', 1),
            (1004, 'orphan:1', 1, 999, None, 'failed', '{}', 1, 3, 1000,
             None, None, None, None, None, None, None, None, None, None,
             '2026-12-01 00:00:00', '2026-12-01 00:00:00', 1),
            (2001, 'manual:a2', 2, None, None, 'pending', '{}', 1, 3, 1000,
             None, None, None, None, None, None, None, None, None, None,
             '2026-12-01 00:00:00', '2026-12-01 00:00:00', 2),
            (2002, 'orphan:2', 2, 999, None, 'failed', '{}', 1, 3, 1000,
             None, None, None, None, None, None, None, None, None, None,
             '2026-12-01 00:00:00', '2026-12-01 00:00:00', 2),
            (2003, 't:cap', 1, None, None, 'claimed', '{}', 1, 3, 1000,
             None, None, None, 'w2', 4000, 4000, None, None, 5000, None,
             '2026-12-01 00:00:00', '2026-12-01 00:00:00', 2),
            (2004, 'job:dead', 1, None, None, 'pending', '{}', 1, 3, 1000,
             None, None, None, None, None, None, None, None, None, None,
             '2026-12-01 00:00:00', '2026-12-01 00:00:00', 2),
            (2005, 'job:skip', 1, None, None, 'pending', '{}', 1, 3, 1000,
             None, None, None, None, None, None, None, None, None, None,
             '2026-12-01 00:00:00', '2026-12-01 00:00:00', 2),
        ])

    ds = inv.MemDS(conn)
    store = JobRunStore(ds)

    def raw_run(run_id):
        return ds.query('SELECT * FROM task_runs WHERE id = ?', [run_id])[0]

    def raw_trigger(trigger_id):
        return ds.query('SELECT * FROM job_triggers WHERE id = ?',
                        [trigger_id])[0]

    # ── 租户 1：跨租户 run / trigger 不可见、不可写 ─────────────────────
    with tenant_scope(1):
        assert store.get_run(1001)['id'] == 1001
        assert store.get_run(1002) is None
        assert store.get_run(2001) is None
        assert store.find_run_by_key('t:1000')['id'] == 1001
        assert store.find_run_by_key('t:2000') is None
        assert {r['id'] for r in store.list_runs()} == {1001, 1003, 1004}
        assert store.count_runs_filtered() == 3
        assert store.count_runs_filtered(trigger_type='cron') == 1
        assert {r['id'] for r in store.list_runs(trigger_type='cron')} == {1001}
        assert {r['id'] for r in store.list_runs(source='manual')} == {1003}
        assert {r['id'] for r in store.list_runs(source='scheduled')} == {1004}

        # 跨租户 retry/cancel 拒绝且原行不变
        assert store.retry(1002) is False
        assert raw_run(1002)['status'] == 'failed'
        assert raw_run(1002)['attempt'] == 1
        assert store.cancel(2001) is False
        assert raw_run(2001)['status'] == 'pending'
        # 本租户 retry/cancel 正常
        assert store.retry(1001) is True
        assert store.get_run(1001)['status'] == 'pending'
        assert store.cancel(1003) is True
        assert store.get_run(1003)['status'] == 'cancelled'

        # 触发器读写隔离
        assert store.trigger_by_id(100)['id'] == 100
        assert store.trigger_by_id(200) is None
        assert set(store.trigger_map([100, 200, 201])) == {100}
        assert [t['id'] for t in store.list_triggers()] == [100]
        assert store.update_trigger(200, {'cron_expr': '0 0 * * *'}) is False
        assert raw_trigger(200)['cron_expr'] == '*/10 * * * *'
        assert store.delete_trigger(200) is False
        assert raw_trigger(200)['id'] == 200
        assert store.last_run_by_trigger(100)['id'] == 1001
        assert store.last_run_by_trigger(200) is None

        # 新建触发器 / run 盖章当前租户
        new_tid = store.create_trigger(1, 'interval', interval_seconds=30,
                                       next_run_at=5000, now=2000)
        assert raw_trigger(new_tid)['tenant_id'] == 1
        assert store.update_trigger(new_tid, {'interval_seconds': 45}) is True
        assert store.delete_trigger(new_tid) is True
        assert ds.query('SELECT id FROM job_triggers WHERE id = ?',
                        [new_tid]) == []
        rid1 = store.create_run('job_a', run_key='manual:t1stamp', now=3000)
        assert raw_run(rid1)['tenant_id'] == 1

        # 概览只含本租户 trigger / run
        ov1 = store.overview_by_job()
        assert 2 not in ov1
        assert ov1[1]['trigger_count'] == 1
        assert ov1[1]['next_run']['id'] == 100
        assert ov1[1]['last_run']['id'] == rid1
        assert ov1[1]['last_run']['tenant_id'] == 1

    # ── 租户 2：对称隔离 ───────────────────────────────────────────────
    with tenant_scope(2):
        assert store.get_run(1002)['id'] == 1002
        assert store.get_run(1001) is None
        assert {r['id'] for r in store.list_runs()} == {
            1002, 2001, 2002, 2003, 2004, 2005}
        assert store.count_runs_filtered() == 6
        assert {r['id'] for r in store.list_runs(trigger_type='cron')} == {1002}
        assert store.list_runs(trigger_type='interval') == []
        assert {r['id'] for r in store.list_runs(source='manual')} == {2001}
        assert {r['id'] for r in store.list_runs(source='scheduled')} == {2002}

        assert store.retry(1001) is False
        assert raw_run(1001)['status'] == 'pending'
        assert store.retry(1002) is True
        assert store.get_run(1002)['status'] == 'pending'

        assert [t['id'] for t in store.list_triggers()] == [200, 201]
        assert set(store.trigger_map([100, 200, 201])) == {200, 201}
        assert store.update_trigger(100, {'cron_expr': '0 0 * * *'}) is False
        assert raw_trigger(100)['cron_expr'] == '*/5 * * * *'
        assert store.delete_trigger(100) is False
        assert raw_trigger(100)['id'] == 100
        assert store.last_run_by_trigger(200)['id'] == 1002
        assert store.last_run_by_trigger(100) is None

        ov2 = store.overview_by_job()
        assert ov2[1]['trigger_count'] == 1
        assert ov2[1]['last_run']['id'] == 2005
        assert ov2[1]['last_run']['tenant_id'] == 2
        assert ov2[2]['trigger_count'] == 1
        assert ov2[2]['last_run']['id'] == 2002
        assert ov2[2]['next_run']['id'] == 201

        t2_tid = store.create_trigger(1, 'once', next_run_at=9000, now=2000)
        assert raw_trigger(t2_tid)['tenant_id'] == 2
        rid2 = store.create_run('job_a', run_key='manual:t2stamp', now=3000)
        assert raw_run(rid2)['tenant_id'] == 2
        # 显式 tenant_id 优先于上下文；回读按 run_key 全局查
        rid3 = store.create_run('job_a', run_key='manual:t3', now=3000,
                                tenant_id=3)
        assert rid3 is not None
        assert raw_run(rid3)['tenant_id'] == 3

    # ── 平台租户 0 / system_scope：跨租户可见且不盖章 ──────────────────
    with tenant_scope(0):
        all_ids = {r['id'] for r in store.list_runs(limit=100)}
        assert {1001, 1002, 1003, 1004, 2001, 2002} <= all_ids
        rid0 = store.create_run('job_a', run_key='manual:plat0', now=3000)
        assert raw_run(rid0)['tenant_id'] == 0
    with system_scope('tenant boundary test'):
        sys_ids = {r['id'] for r in store.list_runs(limit=100)}
        assert {1001, 1002, 1003, 1004, 2001, 2002} <= sys_ids
        assert store.get_run(1002)['id'] == 1002

    # ── 调度器 / worker 平台路径：任意租户上下文下操作全租户 run ───────
    with tenant_scope(1):
        assert store.find_run_by_key('manual:a2', platform=True)['id'] == 2001
        assert store.find_run_by_key('manual:a2') is None

        assert store.claim(2001, 'w1', now=6000) is True
        assert store.start(2001, 'w1', now=6001) is True
        assert store.renew_lease(2001, 'w1', now=6002) is True
        assert store.update_progress(2001, {'pct': 50}, min_interval=0,
                                     now=6003) is True
        assert store.update_result(2001, {'ok': True}) is True
        assert store.finish(2001, 'w1', True, result={'ok': True},
                            now=6004) == 'succeeded'
        assert store.get_run(2001) is None  # 平台路径不回灌租户可见性
        assert raw_run(2001)['status'] == 'succeeded'

        assert store.mark_skipped(2005, note='dry run', now=6000) is True
        assert store.mark_dead(2004, error='bad params', now=6000) is True
        assert raw_run(2004)['status'] == 'dead'
        assert raw_run(2005)['status'] == 'skipped'

        assert store.reclaim_expired(now=6000) == [2003]
        assert raw_run(2003)['status'] == 'retrying'
        assert store.promote_retries(now=6000) == [2003]
        assert raw_run(2003)['status'] == 'pending'

        assert {t['id'] for t in store.due_triggers(now=6000)} == {
            100, 200, 201}
        pending_ids = {r['id'] for r in store.pending_runs(now=6000, limit=50)}
        assert {1001, 1002} <= pending_ids
        assert store.advance_trigger(200, 1000, 7000, now=6000) is True
        assert raw_trigger(200)['next_run_at'] == 7000
        assert store.complete_once_trigger(t2_tid, 9000, now=6000) is True
        assert raw_trigger(t2_tid)['enabled'] == 0
        assert raw_trigger(t2_tid)['next_run_at'] is None

        # 调度器积压监控口径 = 平台全租户
        assert store.count_runs('pending') > store.count_runs_filtered(
            status='pending')


# ---------------------------------------------------------------------------
# B28 SalesContractGuardService
# ---------------------------------------------------------------------------

def test_sales_contract_guard_cross_tenant_isolated(tmp_path):
    from meta.services.sales_contract_guard_service import (
        SalesContractGuardError, SalesContractGuardService)

    ds = _ds(tmp_path, 'sales_contract_guard_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE sales_contracts ('
            'id INTEGER PRIMARY KEY, contract_no TEXT, status TEXT, '
            'customer_account_id TEXT, sales_org_id TEXT, currency_id INTEGER, '
            'effective_from TEXT, effective_to TEXT, payment_term_id INTEGER, '
            'document_type_id INTEGER, previous_contract_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE sales_contract_lines ('
            'id INTEGER PRIMARY KEY, contract_id INTEGER, line_no INTEGER, '
            'line_type_id INTEGER, status TEXT, contract_qty REAL, '
            'min_release_qty REAL, uom_id INTEGER, unit_price REAL, '
            'tax_code_id INTEGER, tax_rate_percent REAL, '
            'line_from TEXT, line_to TEXT, measure TEXT, '
            'contract_amount REAL, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE sales_contract_schedules ('
            'id INTEGER PRIMARY KEY, contract_line_id INTEGER, '
            'planned_qty REAL, ratio_percent REAL, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')

        # 租户 1 合同 1 ↔ 租户 2 合同 2 的续签链互相指向，未隔离会误判成环
        ds.execute(
            "INSERT INTO sales_contracts (id, contract_no, status, "
            "customer_account_id, sales_org_id, currency_id, effective_from, "
            "effective_to, previous_contract_id, tenant_id) "
            "VALUES (1, 'SC-1', 'active', 'C1', 'O1', 1, "
            "'2026-01-01', '2026-12-31', 2, 1)")
        ds.execute(
            "INSERT INTO sales_contracts (id, contract_no, status, "
            "customer_account_id, sales_org_id, currency_id, effective_from, "
            "effective_to, previous_contract_id, tenant_id) "
            "VALUES (2, 'SC-2', 'active', 'C2', 'O2', 2, "
            "'2026-01-01', '2026-12-31', 1, 2)")
        ds.execute(
            "INSERT INTO sales_contract_lines (id, contract_id, line_no, "
            "status, contract_qty, line_from, line_to, measure, tenant_id) "
            "VALUES (10, 1, 10, 'open', 100, '2026-01-01', '2026-12-31', "
            "'quantity', 1)")
        ds.execute(
            "INSERT INTO sales_contract_lines (id, contract_id, line_no, "
            "status, contract_qty, line_from, line_to, measure, tenant_id) "
            "VALUES (20, 2, 10, 'open', 100, '2026-01-01', '2026-12-31', "
            "'quantity', 2)")
        # 租户 1 在租户 2 的合同行上挂诱饵期次；隔离后租户 2 不应计入
        ds.execute(
            "INSERT INTO sales_contract_schedules (id, contract_line_id, "
            "planned_qty, ratio_percent, tenant_id) "
            "VALUES (100, 20, 100, NULL, 1)")

    svc = SalesContractGuardService(ds)

    with tenant_scope(1):
        # 合同 2 对租户 1 不可见 → fail-open，不触发 G-13 跨币种拦截
        assert svc.validate_order_write(
            {'contract_id': 2, 'currency_id': 1}, is_create=True) is None
        # 自身合同 1 正常校验
        with pytest.raises(SalesContractGuardError) as exc:
            svc.validate_order_write(
                {'contract_id': 1, 'currency_id': 2}, is_create=True)
        assert exc.value.rule == 'G-13'
        # 合同 2 不可见 → 续签链回溯到此结束，不成环（未隔离会 C-R9）
        assert svc.validate_contract_write(
            {'id': 1, 'previous_contract_id': 2}) is None

    with tenant_scope(2):
        assert svc.validate_order_write(
            {'contract_id': 2, 'currency_id': 2}, is_create=True) is None
        # 期次合计仅统计租户 2 自身行（50 <= 100）；未隔离会 100+50 超量报 G-10
        assert svc.validate_schedule_write(
            {'contract_line_id': 20, 'planned_qty': 50,
             'period_from': '2026-06-01', 'period_to': '2026-06-30'}) is None


# ---------------------------------------------------------------------------
# B29 TransferOrderGuardService
# ---------------------------------------------------------------------------

def test_transfer_order_guard_cross_tenant_isolated(tmp_path):
    from meta.services.transfer_order_guard_service import (
        TransferOrderError, TransferOrderGuardService)

    ds = _ds(tmp_path, 'transfer_order_guard_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE transfer_orders ('
            'id INTEGER PRIMARY KEY, transfer_order_no TEXT, '
            'document_type_id INTEGER, transfer_date TEXT, status TEXT, '
            'approval_status TEXT, fulfillment_status TEXT, '
            'from_org_id INTEGER, to_org_id INTEGER, legal_entity_id INTEGER, '
            'from_location_id INTEGER, to_location_id INTEGER, '
            'reversal_of_transfer_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE transfer_order_lines ('
            'id INTEGER PRIMARY KEY, transfer_order_id INTEGER, '
            'line_no INTEGER, line_type_id INTEGER, item_id INTEGER, '
            'uom_id INTEGER, qty REAL, qty_shipped REAL, qty_received REAL, '
            'status TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO transfer_orders (id, transfer_order_no, status, "
            "tenant_id) VALUES (1, 'TO-1', 'draft', 1)")
        ds.execute(
            "INSERT INTO transfer_orders (id, transfer_order_no, status, "
            "tenant_id) VALUES (2, 'TO-2', 'draft', 2)")
        ds.execute(
            "INSERT INTO transfer_order_lines (id, transfer_order_id, line_no, "
            "qty, qty_shipped, qty_received, status, tenant_id) "
            "VALUES (10, 1, 10, 10, 5, 0, 'open', 1)")
        ds.execute(
            "INSERT INTO transfer_order_lines (id, transfer_order_id, line_no, "
            "qty, qty_shipped, qty_received, status, tenant_id) "
            "VALUES (20, 2, 10, 10, 5, 0, 'open', 2)")

    svc = TransferOrderGuardService(ds)

    with tenant_scope(1):
        with pytest.raises(TransferOrderError) as exc:
            svc.validate_delete(2)
        assert exc.value.rule == 'TO_NOT_FOUND'
        assert svc.validate_delete(1) is None
        assert svc._lines_with_open_balance(2) == []
        assert [line['id'] for line in svc._lines_with_open_balance(1)] == [10]

    with tenant_scope(2):
        assert svc.validate_delete(2) is None
        assert svc._lines_with_open_balance(1) == []
        assert [line['id'] for line in svc._lines_with_open_balance(2)] == [20]


# ---------------------------------------------------------------------------
# B30 SalesQuotationGuardService
# ---------------------------------------------------------------------------

def test_sales_quotation_guard_cross_tenant_isolated(tmp_path):
    from meta.services.sales_quotation_guard_service import (
        SalesQuotationGuardService)

    ds = _ds(tmp_path, 'sales_quotation_guard_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE sales_quotations ('
            'id INTEGER PRIMARY KEY, quote_no TEXT, status TEXT, '
            'valid_to TEXT, org_id INTEGER, updated_at TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE sales_quotation_lines ('
            'id INTEGER PRIMARY KEY, quote_id INTEGER, line_no INTEGER, '
            'status TEXT, item_id INTEGER, line_type_id INTEGER, '
            'unit_price REAL, price_source TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE sales_quotation_conversions ('
            'id INTEGER PRIMARY KEY, quote_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO sales_quotations (id, quote_no, status, valid_to, "
            "org_id, updated_at, tenant_id) "
            "VALUES (1, 'SQ-1', 'draft', '2030-12-31', 1, "
            "'2026-01-01 00:00:00', 1)")
        ds.execute(
            "INSERT INTO sales_quotations (id, quote_no, status, valid_to, "
            "org_id, updated_at, tenant_id) "
            "VALUES (2, 'SQ-2', 'submitted', '2020-01-01', 2, "
            "'2026-01-01 00:00:00', 2)")
        ds.execute(
            "INSERT INTO sales_quotation_lines (id, quote_id, line_no, status, "
            "tenant_id) VALUES (30, 2, 30, 'open', 2)")
        ds.execute(
            "INSERT INTO sales_quotation_conversions (id, quote_id, tenant_id) "
            "VALUES (1, 2, 2)")

    svc = SalesQuotationGuardService(ds, today='2026-06-01')

    with tenant_scope(1):
        assert svc.expire_stale() == 0
        assert svc.expire_if_stale(2) is False
        assert svc.next_line_no(2) == '10'
        assert svc.has_conversion(2) is False

    with tenant_scope(2):
        assert svc.next_line_no(2) == '40'
        assert svc.has_conversion(2) is True
        assert svc.expire_if_stale(2) is True
        assert svc.load_quote(2)['status'] == 'expired'
        assert svc.load_quote(1) is None
        assert svc.expire_stale() == 0

    # 租户 1 的报价未被跨租户过期任务误改
    assert ds.query(
        'SELECT status FROM sales_quotations WHERE id = ?', [1])[0]['status'] \
        == 'draft'


# ---------------------------------------------------------------------------
# B31 PurchaseOrderGuardService（demand_allocations）
# ---------------------------------------------------------------------------

def test_purchase_order_guard_cross_tenant_isolated(tmp_path):
    from meta.services.purchase_order_guard_service import (
        PurchaseOrderGuardError, PurchaseOrderGuardService)

    ds = _ds(tmp_path, 'purchase_order_guard_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE demand_allocations ('
            'id INTEGER PRIMARY KEY, target_bo TEXT, target_id INTEGER, '
            'target_line_id INTEGER, target_schedule_id INTEGER, status TEXT, '
            'reversed_at TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO demand_allocations (id, target_bo, target_id, "
            "target_line_id, status, tenant_id) "
            "VALUES (1, 'purchase_order', 100, 10, 'active', 1)")
        ds.execute(
            "INSERT INTO demand_allocations (id, target_bo, target_id, "
            "target_line_id, status, tenant_id) "
            "VALUES (2, 'purchase_order', 200, 20, 'active', 2)")
        ds.execute(
            "INSERT INTO demand_allocations (id, target_bo, target_id, "
            "target_line_id, status, tenant_id) "
            "VALUES (3, 'purchase_order', 300, 30, 'reversed', 2)")

    svc = PurchaseOrderGuardService(ds)

    with tenant_scope(1):
        # 租户 2 的已冲销分配不可见 → 删除校验 fail-open
        assert svc.validate_allocation_delete(3) is None
        assert svc.reverse_allocations(line_id=20) == 0

    with tenant_scope(2):
        with pytest.raises(PurchaseOrderGuardError) as exc:
            svc.validate_allocation_delete(3)
        assert exc.value.rule == 'PO_ALLOCATION_DELETE_NOT_ACTIVE'
        assert svc.validate_allocation_delete(2) is None
        assert svc.reverse_allocations(line_id=20) == 1

    rows = {row['id']: row['status'] for row in ds.query(
        'SELECT id, status FROM demand_allocations')}
    # 只在租户 2 内反冲，租户 1 分配原样保留
    assert rows[1] == 'active'
    assert rows[2] == 'reversed'
    assert rows[3] == 'reversed'


# ---------------------------------------------------------------------------
# B32 DemandTraceService
# ---------------------------------------------------------------------------

def test_demand_trace_cross_tenant_isolated(tmp_path):
    from meta.core.inventory_errors import InventoryError
    from meta.services.demand_trace_service import (
        DemandTraceService, INV_TRACE_NOT_FOUND)

    ds = _ds(tmp_path, 'demand_trace_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE demand_trace_links ('
            'id INTEGER PRIMARY KEY, supply_object_type TEXT, '
            'supply_object_id INTEGER, supply_line_id INTEGER, '
            'demand_object_type TEXT, demand_object_id INTEGER, '
            'demand_line_id INTEGER, trace_type TEXT, peg_type TEXT, '
            'allocated_qty REAL, plan_version TEXT, valid_from TEXT, '
            'valid_to TEXT, source_doc_type TEXT, source_doc_id INTEGER, '
            'source_line_id INTEGER, remark TEXT, computed_at TEXT, '
            'created_at TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO demand_trace_links (id, supply_object_type, "
            "supply_object_id, supply_line_id, demand_object_type, "
            "demand_object_id, demand_line_id, trace_type, peg_type, "
            "allocated_qty, tenant_id) VALUES (1, 'shipment', 2, 0, "
            "'sales_order', 2, 0, 'allocation', 'soft', 4, 2)")
        ds.execute(
            "INSERT INTO demand_trace_links (id, supply_object_type, "
            "supply_object_id, supply_line_id, demand_object_type, "
            "demand_object_id, demand_line_id, trace_type, peg_type, "
            "allocated_qty, tenant_id) VALUES (2, 'shipment', 1, 0, "
            "'sales_order', 1, 0, 'allocation', 'soft', 3, 1)")

    svc = DemandTraceService(ds)

    with tenant_scope(1):
        assert svc._table_ready() is True
        assert [r['id'] for r in svc._links_by_supply(('shipment', 1, 0))] == [2]
        assert svc._links_by_supply(('shipment', 2, 0)) == []
        with pytest.raises(InventoryError) as exc:
            svc._load(1)
        assert exc.value.code == INV_TRACE_NOT_FOUND
        with pytest.raises(InventoryError):
            svc.unlink(1)
        created = svc.link_supply_demand({
            'supply_object_type': 'shipment', 'supply_object_id': 1,
            'supply_line_id': 0, 'demand_object_type': 'sales_order',
            'demand_object_id': 9, 'demand_line_id': 0,
            'trace_type': 'allocation', 'allocated_qty': 2})
        assert created['created'] is True
        assert created['link']['tenant_id'] == 1

    with tenant_scope(2):
        assert [r['id'] for r in svc._links_by_supply(('shipment', 2, 0))] == [1]
        assert svc._links_by_supply(('shipment', 1, 0)) == []
        with pytest.raises(InventoryError):
            svc._load(2)
        updated = svc.link_supply_demand({
            'supply_object_type': 'shipment', 'supply_object_id': 2,
            'supply_line_id': 0, 'demand_object_type': 'sales_order',
            'demand_object_id': 2, 'demand_line_id': 0,
            'trace_type': 'allocation', 'allocated_qty': 5})
        assert updated['updated'] is True
        assert updated['link']['id'] == 1
        trace = svc.trace_end_demand({
            'supply_object_type': 'shipment', 'supply_object_id': 2,
            'supply_line_id': 0})
        assert trace['hops'] == 1
        assert trace['demands'][0]['object_id'] == 2
        closed = svc.unlink(1, 'done')
        assert closed['valid_to']

    rows = {row['id']: row for row in ds.query(
        'SELECT id, tenant_id, allocated_qty, valid_to FROM demand_trace_links')}
    assert set(rows) == {1, 2, 3}
    assert rows[3]['tenant_id'] == 1
    assert rows[1]['tenant_id'] == 2
    assert rows[1]['allocated_qty'] == 5
    assert rows[1]['valid_to']
    # 租户 1 自身线索未被跨租户关闭
    assert rows[2]['valid_to'] is None


# ---------------------------------------------------------------------------
# B33 HuProjectionService
# ---------------------------------------------------------------------------

def test_hu_projection_cross_tenant_isolated(tmp_path):
    from meta.services.hu_projection_service import HuProjectionService

    ds = _ds(tmp_path, 'hu_projection_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE handling_units ('
            'id INTEGER PRIMARY KEY, hu_no TEXT, status TEXT, '
            'parent_hu_id INTEGER, root_hu_id INTEGER, location_id INTEGER, '
            'sealed_at TEXT, shipped_at TEXT, voided_at TEXT, '
            'last_event_id INTEGER, org_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE hu_transactions ('
            'id INTEGER PRIMARY KEY, hu_id INTEGER, child_hu_id INTEGER, '
            'txn_type TEXT, to_location_id INTEGER, txn_at TEXT, '
            'remark TEXT, reversal_of_hu_transaction_id INTEGER, '
            'from_hu_id INTEGER, to_hu_id INTEGER, serial_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE handling_unit_items ('
            'id INTEGER PRIMARY KEY, hu_id INTEGER, content_type TEXT, '
            'item_id INTEGER, batch_id INTEGER, serial_id INTEGER, '
            'child_hu_id INTEGER, qty REAL, uom_id INTEGER, '
            'created_at TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE serial_numbers ('
            'id INTEGER PRIMARY KEY, item_id INTEGER, batch_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO handling_units (id, hu_no, status, location_id, "
            "last_event_id, org_id, tenant_id) "
            "VALUES (1, 'HU-1', 'open', 10, 0, 1, 1)")
        ds.execute(
            "INSERT INTO handling_units (id, hu_no, status, location_id, "
            "last_event_id, org_id, tenant_id) "
            "VALUES (2, 'HU-2', 'open', 20, 0, 2, 2)")
        ds.execute(
            "INSERT INTO hu_transactions (id, hu_id, txn_type, txn_at, "
            "tenant_id) VALUES (10, 1, 'create', '2026-01-01 00:00:00', 1)")
        ds.execute(
            "INSERT INTO hu_transactions (id, hu_id, txn_type, txn_at, "
            "tenant_id) VALUES (20, 2, 'create', '2026-01-01 00:00:00', 2)")
        ds.execute(
            "INSERT INTO hu_transactions (id, hu_id, txn_type, txn_at, "
            "to_location_id, tenant_id) VALUES (21, 2, 'seal', "
            "'2026-01-02 00:00:00', 21, 2)")

    svc = HuProjectionService(ds)

    with tenant_scope(1):
        assert [r['id'] for r in svc._load_hus(None, None)] == [1]
        assert svc._load_hus(2, None) == []
        assert [e['id'] for e in svc._load_events(None, None)] == [10]
        assert svc._load_events(2, None) == []
        assert svc.rebuild_hu_projection(hu_id=2, dry_run=True)['checked'] == 0
        # 跨租户 UPDATE 不影响租户 2 容器
        svc._update_hu(2, {'status': 'void'})

    assert ds.query(
        'SELECT status FROM handling_units WHERE id = 2')[0]['status'] == 'open'

    with tenant_scope(2):
        assert [r['id'] for r in svc._load_hus(None, None)] == [2]
        assert [e['id'] for e in svc._load_events(None, None)] == [20, 21]
        result = svc.rebuild_hu_projection(hu_id=2)
        assert result['checked'] == 1
        assert result['updated'] == 1

    rows = {row['id']: row for row in ds.query(
        'SELECT id, status, sealed_at, location_id, last_event_id, '
        'tenant_id FROM handling_units')}
    assert rows[1]['status'] == 'open'
    assert rows[1]['last_event_id'] == 0
    assert rows[2]['status'] == 'sealed'
    assert rows[2]['sealed_at'] == '2026-01-02 00:00:00'
    assert rows[2]['location_id'] == 21
    assert rows[2]['last_event_id'] == 21


# ---------------------------------------------------------------------------
# B34 InventoryIssueService
# ---------------------------------------------------------------------------

def test_inventory_issue_cross_tenant_isolated(tmp_path):
    from meta.services.inventory_issue_service import (
        InventoryIssueError, InventoryIssueService)

    ds = _ds(tmp_path, 'inventory_issue_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE inventory_issue_lines ('
            'id INTEGER PRIMARY KEY, inventory_issue_id INTEGER, '
            'line_no INTEGER, item_id INTEGER, qty REAL, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE demand_allocations ('
            'id INTEGER PRIMARY KEY, target_bo TEXT, target_id INTEGER, '
            'target_line_id INTEGER, qty REAL, status TEXT, '
            'updated_at TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE document_serial_links ('
            'id INTEGER PRIMARY KEY, doc_type TEXT, doc_id INTEGER, '
            'line_id INTEGER, serial_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO inventory_issue_lines (id, inventory_issue_id, "
            "line_no, item_id, qty, tenant_id) "
            "VALUES (10, 1, 10, 100, 5, 1)")
        ds.execute(
            "INSERT INTO inventory_issue_lines (id, inventory_issue_id, "
            "line_no, item_id, qty, tenant_id) "
            "VALUES (20, 2, 10, 100, 5, 2)")
        ds.execute(
            "INSERT INTO demand_allocations (id, target_bo, target_id, "
            "target_line_id, qty, status, tenant_id) "
            "VALUES (1, 'inventory_issue', 1, 10, 5, 'active', 1)")
        ds.execute(
            "INSERT INTO demand_allocations (id, target_bo, target_id, "
            "target_line_id, qty, status, tenant_id) "
            "VALUES (2, 'inventory_issue', 2, 20, 5, 'active', 2)")
        ds.execute(
            "INSERT INTO document_serial_links (id, doc_type, doc_id, "
            "line_id, serial_id, tenant_id) "
            "VALUES (1, 'inventory_issue', 1, 10, 101, 1)")
        ds.execute(
            "INSERT INTO document_serial_links (id, doc_type, doc_id, "
            "line_id, serial_id, tenant_id) "
            "VALUES (2, 'inventory_issue', 2, 10, 102, 2)")

    svc = InventoryIssueService(ds)

    with tenant_scope(1):
        assert [r['id'] for r in svc._get_lines(1)] == [10]
        assert svc._get_lines(2) == []
        # 未过滤时会看到租户 2 在 line 20 上的分配（qty=5）并误报超限
        svc._guard_allocation_cap({'id': 20, 'line_no': 10}, 10.0)
        assert svc._release_allocations(2, '2026-01-01 00:00:00') == 0
        assert [r['id'] for r in svc._line_serial_links(10)] == [1]

    assert ds.query(
        "SELECT target_id FROM demand_allocations WHERE id = 2"
    )[0]['target_id'] == 2

    with tenant_scope(2):
        assert svc._get_lines(1) == []
        assert [r['id'] for r in svc._get_lines(2)] == [20]
        with pytest.raises(InventoryIssueError) as exc:
            svc._guard_allocation_cap({'id': 20, 'line_no': 10}, 10.0)
        assert exc.value.code == 'ISSUE_QTY_EXCEEDS_ALLOCATION'
        assert [r['id'] for r in svc._line_serial_links(10)] == [2]
        assert svc._release_allocations(2, '2026-01-01 00:00:00') == 1

    row = ds.query(
        "SELECT target_id, target_line_id FROM demand_allocations "
        "WHERE id = 2")[0]
    assert row['target_id'] == 0
    assert row['target_line_id'] == 0


# ---------------------------------------------------------------------------
# B35 FulfillmentOrderLineService
# ---------------------------------------------------------------------------

def test_fulfillment_order_line_cross_tenant_isolated(tmp_path):
    from meta.services.fulfillment_order_line_service import (
        FulfillmentOrderLineError, FulfillmentOrderLineService)

    ds = _ds(tmp_path, 'fulfillment_line_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE fulfillment_orders ('
            'id INTEGER PRIMARY KEY, status TEXT, execution_channel TEXT, '
            'fulfillment_type TEXT, source_object_type TEXT, order_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE fulfillment_order_lines ('
            'id INTEGER PRIMARY KEY, fulfillment_order_id INTEGER, '
            'order_line_id INTEGER, fulfillment_line_no TEXT, status TEXT, '
            'qty_requested REAL, split_seq INTEGER, '
            'superseded_by_line_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE document_serial_links ('
            'id INTEGER PRIMARY KEY, doc_type TEXT, doc_id INTEGER, '
            'line_id INTEGER, serial_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO fulfillment_orders (id, status, order_id, tenant_id) "
            "VALUES (1, 'open', 1, 1)")
        ds.execute(
            "INSERT INTO fulfillment_orders (id, status, order_id, tenant_id) "
            "VALUES (2, 'open', 2, 2)")
        ds.execute(
            "INSERT INTO fulfillment_order_lines (id, fulfillment_order_id, "
            "order_line_id, fulfillment_line_no, status, qty_requested, "
            "split_seq, superseded_by_line_id, tenant_id) "
            "VALUES (10, 1, 100, 'FO-1-1', 'pending', 2.0, 1, NULL, 1)")
        ds.execute(
            "INSERT INTO fulfillment_order_lines (id, fulfillment_order_id, "
            "order_line_id, fulfillment_line_no, status, qty_requested, "
            "split_seq, superseded_by_line_id, tenant_id) "
            "VALUES (20, 2, 200, 'FO-1-9', 'pending', 5.0, 3, NULL, 2)")
        ds.execute(
            "INSERT INTO fulfillment_order_lines (id, fulfillment_order_id, "
            "order_line_id, fulfillment_line_no, status, qty_requested, "
            "split_seq, superseded_by_line_id, tenant_id) "
            "VALUES (21, 2, 200, 'FO-1-10', 'pending', 0.0, 3, NULL, 2)")
        ds.execute(
            "INSERT INTO document_serial_links (id, doc_type, doc_id, "
            "line_id, serial_id, tenant_id) "
            "VALUES (1, 'fulfillment_order_line', 2, 21, 301, 2)")

    svc = FulfillmentOrderLineService(ds)

    with tenant_scope(1):
        with pytest.raises(FulfillmentOrderLineError) as exc:
            svc._require_header(2)
        assert exc.value.rule == 'FOL_ORDER_NOT_FOUND'
        assert svc._require_header(1)['id'] == 1
        with pytest.raises(FulfillmentOrderLineError) as exc:
            svc._require_line(20)
        assert exc.value.rule == 'FOL_LINE_NOT_FOUND'
        assert svc._active_requested(200) == 0.0
        assert svc._active_requested(100) == 2.0
        assert svc._next_split_seq(200) == 1
        assert svc._next_split_seq(100) == 2
        assert svc._next_line_seq('FO-1') == 2
        # 租户 2 的序列号预占不可见
        svc._assert_serials_not_preempted([301], 10)
        assert svc._insert('fulfillment_order_lines', {
            'fulfillment_order_id': 1,
            'order_line_id': 100,
            'fulfillment_line_no': 'FO-1-2',
            'status': 'pending',
            'qty_requested': 1.0,
            'split_seq': 1,
        }) > 0

    assert ds.query(
        "SELECT tenant_id FROM fulfillment_order_lines "
        "WHERE fulfillment_line_no = 'FO-1-2'")[0]['tenant_id'] == 1

    with tenant_scope(2):
        with pytest.raises(FulfillmentOrderLineError) as exc:
            svc._require_line(10)
        assert exc.value.rule == 'FOL_LINE_NOT_FOUND'
        assert svc._active_requested(200) == 5.0
        assert svc._next_split_seq(200) == 4
        with pytest.raises(FulfillmentOrderLineError) as exc:
            svc._assert_serials_not_preempted([301], 20)
        assert exc.value.rule == 'FOL_SERIAL_PREEMPTED'


# ---------------------------------------------------------------------------
# B36 RetailTransactionService
# ---------------------------------------------------------------------------

def test_retail_transaction_cross_tenant_isolated(tmp_path, monkeypatch):
    from meta.services.retail_common import RetailError
    from meta.services.retail_transaction_service import RetailTransactionService

    # 精简夹具故意缺 promotion_rules 表，验证兼容模式 fail-open 语义
    monkeypatch.setenv('TENANT_GUARD_STRICT', '0')
    ds = _ds(tmp_path, 'retail_txn_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE store_shifts ('
            'id INTEGER PRIMARY KEY, store_id INTEGER, status TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE items ('
            'id INTEGER PRIMARY KEY, code TEXT, base_uom TEXT, '
            'is_weighted INTEGER, barcode TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO store_shifts (id, store_id, status, tenant_id) "
            "VALUES (1, 1, 'open', 1)")
        ds.execute(
            "INSERT INTO store_shifts (id, store_id, status, tenant_id) "
            "VALUES (2, 2, 'open', 2)")
        ds.execute(
            "INSERT INTO items (id, code, base_uom, is_weighted, barcode, "
            "tenant_id) VALUES (1, 'SKU-A', 'pcs', 0, '111', 1)")
        ds.execute(
            "INSERT INTO items (id, code, base_uom, is_weighted, barcode, "
            "tenant_id) VALUES (2, 'SKU-B', 'pcs', 0, '222', 2)")

    svc = RetailTransactionService(ds)

    with tenant_scope(1):
        assert svc._require_shift(1)['id'] == 1
        with pytest.raises(RetailError) as exc:
            svc._require_shift(2)
        assert exc.value.code == 'RETAIL_TXN_SHIFT_MISMATCH'
        assert svc._require_item(1)['code'] == 'SKU-A'
        with pytest.raises(RetailError) as exc:
            svc._require_item(2)
        assert exc.value.code == 'RETAIL_TXN_ITEM_NOT_FOUND'
        # 精简夹具缺表时仍 fail-open（返回 None）
        assert svc._scoped_optional_rows(
            'SELECT id FROM promotion_rules WHERE id = ?', [1],
            'promotion_rules') is None

    with tenant_scope(2):
        assert svc._require_shift(2)['id'] == 2
        with pytest.raises(RetailError) as exc:
            svc._require_shift(1)
        assert exc.value.code == 'RETAIL_TXN_SHIFT_MISMATCH'
        assert svc._require_item(2)['code'] == 'SKU-B'
        with pytest.raises(RetailError) as exc:
            svc._require_item(1)
        assert exc.value.code == 'RETAIL_TXN_ITEM_NOT_FOUND'


# ---------------------------------------------------------------------------
# B37 TransferShipmentService
# ---------------------------------------------------------------------------

def test_transfer_shipment_cross_tenant_isolated(tmp_path):
    from meta.services.transfer_shipment_service import (
        TransferShipmentError, TransferShipmentService)

    ds = _ds(tmp_path, 'transfer_shipment_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE deliveries ('
            'id INTEGER PRIMARY KEY, delivery_no TEXT, order_id INTEGER, '
            'shipped_at TEXT, planned_date TEXT, carrier_name TEXT, '
            'waybill_no TEXT, status TEXT, remark TEXT, doc_type TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE delivery_lines ('
            'id INTEGER PRIMARY KEY, delivery_id INTEGER, line_no INTEGER, '
            'order_line_id INTEGER, planned_qty REAL, remark TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE transfer_orders ('
            'id INTEGER PRIMARY KEY, transfer_order_no TEXT, '
            'document_type_id INTEGER, status TEXT, from_org_id INTEGER, '
            'to_org_id INTEGER, from_location_id INTEGER, '
            'to_location_id INTEGER, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE transfer_order_lines ('
            'id INTEGER PRIMARY KEY, transfer_order_id INTEGER, '
            'item_id INTEGER, uom_id INTEGER, qty REAL, qty_shipped REAL, '
            'status TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO deliveries (id, delivery_no, order_id, status, "
            "doc_type, tenant_id) VALUES (1, 'TS-001', 1, 'draft', "
            "'internal_transfer', 1)")
        ds.execute(
            "INSERT INTO deliveries (id, delivery_no, order_id, status, "
            "doc_type, tenant_id) VALUES (2, 'TS-002', 2, 'draft', "
            "'internal_transfer', 2)")
        ds.execute(
            "INSERT INTO delivery_lines (id, delivery_id, line_no, "
            "order_line_id, planned_qty, tenant_id) "
            "VALUES (11, 1, 10, 111, 3.0, 1)")
        ds.execute(
            "INSERT INTO delivery_lines (id, delivery_id, line_no, "
            "order_line_id, planned_qty, tenant_id) "
            "VALUES (22, 2, 10, 222, 4.0, 2)")
        ds.execute(
            "INSERT INTO transfer_orders (id, transfer_order_no, status, "
            "tenant_id) VALUES (1, 'TO-001', 'released', 1)")
        ds.execute(
            "INSERT INTO transfer_orders (id, transfer_order_no, status, "
            "tenant_id) VALUES (2, 'TO-002', 'released', 2)")
        ds.execute(
            "INSERT INTO transfer_order_lines (id, transfer_order_id, "
            "item_id, uom_id, qty, qty_shipped, status, tenant_id) "
            "VALUES (111, 1, 100, 1, 3.0, 0.0, 'released', 1)")
        ds.execute(
            "INSERT INTO transfer_order_lines (id, transfer_order_id, "
            "item_id, uom_id, qty, qty_shipped, status, tenant_id) "
            "VALUES (222, 2, 200, 1, 4.0, 0.0, 'released', 2)")

    svc = TransferShipmentService(ds)

    with tenant_scope(1):
        assert svc._load_header(1)['id'] == 1
        assert svc._load_header(2) is None
        with pytest.raises(TransferShipmentError) as exc:
            svc._require_header(2)
        assert exc.value.rule == 'TRS_NOT_FOUND'
        assert [r['id'] for r in svc._load_lines(1)] == [11]
        assert svc._load_lines(2) == []
        assert svc._require_order(1)['id'] == 1
        with pytest.raises(TransferShipmentError) as exc:
            svc._require_order(2)
        assert exc.value.rule == 'TRS_ORDER_NOT_FOUND'
        assert set(svc._load_order_lines(1)) == {111}
        assert svc._load_order_lines(2) == {}

    with tenant_scope(2):
        assert svc._load_header(2)['id'] == 2
        assert svc._load_header(1) is None
        assert [r['id'] for r in svc._load_lines(2)] == [22]
        assert svc._load_lines(1) == []
        assert set(svc._load_order_lines(2)) == {222}
        assert svc._load_order_lines(1) == {}


# ---------------------------------------------------------------------------
# B38 ProjectStructureBaselineService
# ---------------------------------------------------------------------------

def test_project_structure_baseline_cross_tenant_isolated(tmp_path, monkeypatch):
    from meta.services.item_structure_baseline_service import (
        ProjectStructureBaselineError, ProjectStructureBaselineService)

    ds = _ds(tmp_path, 'project_baseline_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE projects ('
            'id INTEGER PRIMARY KEY, design_mode TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE project_structure_baselines ('
            'id INTEGER PRIMARY KEY, project_id INTEGER, item_id INTEGER, '
            'usage TEXT, alternative_no INTEGER, structure_id INTEGER, '
            'baseline_hash TEXT, captured_at TEXT, note TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO projects (id, design_mode, tenant_id) "
            "VALUES (1, 'standard', 1)")
        ds.execute(
            "INSERT INTO projects (id, design_mode, tenant_id) "
            "VALUES (2, 'standard', 2)")
        ds.execute(
            "INSERT INTO project_structure_baselines (id, project_id, item_id, "
            "usage, alternative_no, structure_id, baseline_hash, captured_at, "
            "note, tenant_id) "
            "VALUES (1, 1, 101, 'manufacture', 1, NULL, 'h1', NULL, NULL, 1)")
        ds.execute(
            "INSERT INTO project_structure_baselines (id, project_id, item_id, "
            "usage, alternative_no, structure_id, baseline_hash, captured_at, "
            "note, tenant_id) "
            "VALUES (2, 2, 202, 'manufacture', 1, NULL, 'h2', NULL, NULL, 2)")

    svc = ProjectStructureBaselineService(ds)
    monkeypatch.setattr(svc, 'resolve_structure',
                        lambda *a, **k: {'id': 77, 'lines': []})
    monkeypatch.setattr(svc, 'compute_hash', lambda structure: 'hx')

    with tenant_scope(1):
        svc._assert_project_design_mode(1)
        with pytest.raises(ProjectStructureBaselineError) as exc:
            svc._assert_project_design_mode(2)
        assert exc.value.code == 'BASELINE_PROJECT_NOT_FOUND'
        assert svc._fetch_baseline(1)['id'] == 1
        assert svc._fetch_baseline(2) is None
        with pytest.raises(ProjectStructureBaselineError) as exc:
            svc.refresh(2)
        assert exc.value.code == 'BASELINE_NOT_FOUND'
        created = svc.create_or_update({
            'project_id': 1, 'item_id': 303,
            'usage': 'manufacture', 'alternative_no': 1})
        assert created['item_id'] == 303

    assert ds.query(
        "SELECT tenant_id, baseline_hash FROM project_structure_baselines "
        "WHERE id = 1")[0]['baseline_hash'] == 'h1'
    assert ds.query(
        "SELECT tenant_id FROM project_structure_baselines "
        "WHERE item_id = 303")[0]['tenant_id'] == 1

    with tenant_scope(2):
        assert svc._fetch_baseline(1) is None
        assert svc._fetch_baseline(2)['id'] == 2
        with pytest.raises(ProjectStructureBaselineError) as exc:
            svc._assert_project_design_mode(1)
        assert exc.value.code == 'BASELINE_PROJECT_NOT_FOUND'
        refreshed = svc.refresh(2)
        assert refreshed['baseline_hash'] == 'hx'

    row = ds.query(
        "SELECT baseline_hash, tenant_id FROM project_structure_baselines "
        "WHERE id = 2")[0]
    assert row['baseline_hash'] == 'hx'
    assert row['tenant_id'] == 2
    assert set(
        r['id'] for r in ds.query(
            "SELECT id FROM project_structure_baselines")) == {1, 2, 3}


# ---------------------------------------------------------------------------
# B39 TransportAppointmentService
# ---------------------------------------------------------------------------

def test_transport_appointment_cross_tenant_isolated(tmp_path):
    from meta.services.transport_appointment_service import (
        APPOINTMENT_NOT_FOUND, AppointmentError,
        TransportAppointmentService)

    ds = _ds(tmp_path, 'transport_appointment_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE transport_appointments ('
            'id INTEGER PRIMARY KEY, appointment_no TEXT, doc_ref_type TEXT, '
            'doc_ref_id INTEGER, handover_type TEXT, dock_resource_id INTEGER, '
            'scheduled_start_at TEXT, scheduled_end_at TEXT, status TEXT, '
            'org_id INTEGER, note TEXT, created_by TEXT, created_at TEXT, '
            'updated_at TEXT, checked_in_at TEXT, completed_at TEXT, '
            'cancelled_reason TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO transport_appointments (id, appointment_no, "
            "doc_ref_type, doc_ref_id, handover_type, dock_resource_id, "
            "scheduled_start_at, scheduled_end_at, status, org_id, "
            "created_at, updated_at, tenant_id) VALUES (1, 'AP-1', "
            "'shipment', 1, 'load', 7, '2026-01-01 09:00:00', "
            "'2026-01-01 10:00:00', 'requested', 1, "
            "'2026-01-01 08:00:00', '2026-01-01 08:00:00', 1)")
        ds.execute(
            "INSERT INTO transport_appointments (id, appointment_no, "
            "doc_ref_type, doc_ref_id, handover_type, dock_resource_id, "
            "scheduled_start_at, scheduled_end_at, status, org_id, "
            "created_at, updated_at, tenant_id) VALUES (2, 'AP-2', "
            "'shipment', 2, 'load', 7, '2026-01-01 09:00:00', "
            "'2026-01-01 10:00:00', 'requested', 1, "
            "'2026-01-01 08:00:00', '2026-01-01 08:00:00', 2)")

    svc = TransportAppointmentService(ds)

    with tenant_scope(1):
        assert svc.get(1)['appointment_no'] == 'AP-1'
        with pytest.raises(AppointmentError) as exc:
            svc.get(2)
        assert exc.value.code == APPOINTMENT_NOT_FOUND
        assert svc._conflict_ids(
            dock_resource_id=7,
            start_at='2026-01-01 09:30:00',
            end_at='2026-01-01 10:30:00', dims={}) == [1]
        confirmed = svc.confirm(1)
        assert confirmed['status'] == 'confirmed'

    row2 = ds.query(
        'SELECT status, tenant_id FROM transport_appointments '
        'WHERE id = 2')[0]
    assert row2['status'] == 'requested'
    assert row2['tenant_id'] == 2

    with tenant_scope(2):
        assert svc.get(2)['appointment_no'] == 'AP-2'
        with pytest.raises(AppointmentError) as exc:
            svc.cancel(1, 'cancel')
        assert exc.value.code == APPOINTMENT_NOT_FOUND
        assert svc._conflict_ids(
            dock_resource_id=7,
            start_at='2026-01-01 09:30:00',
            end_at='2026-01-01 10:30:00', dims={}) == [2]
        assert svc.confirm(2)['status'] == 'confirmed'

    assert ds.query(
        'SELECT status FROM transport_appointments WHERE id = 1'
    )[0]['status'] == 'confirmed'


# ---------------------------------------------------------------------------
# B40 trace_link_service
# ---------------------------------------------------------------------------

def test_trace_link_cross_tenant_isolated(tmp_path):
    from meta.services.trace_link_service import link_hu, link_serial

    ds = _ds(tmp_path, 'trace_link_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE document_serial_links ('
            'id INTEGER PRIMARY KEY, doc_type TEXT, doc_id INTEGER, '
            'line_id INTEGER, serial_id INTEGER, direction TEXT, '
            'created_at TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE document_hu_links ('
            'id INTEGER PRIMARY KEY, doc_type TEXT, doc_id INTEGER, '
            'line_id INTEGER, hu_id INTEGER, direction TEXT, '
            'link_type TEXT, tentative INTEGER, qty REAL, org_id INTEGER, '
            'created_at TEXT, updated_at TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')

    with tenant_scope(1):
        assert link_serial(ds, 'issue_order', 1, 10, 501, 'out') is True
        assert link_serial(ds, 'issue_order', 1, 10, 501, 'out') is False
        assert link_hu(
            ds, 'issue_order', 1, 10, 9, 'out',
            link_type='planned', qty=1.0) == 'inserted'

    with tenant_scope(2):
        # 租户 1 已存在同键链接，不得命中其幂等判定
        assert link_serial(ds, 'issue_order', 1, 10, 501, 'out') is True
        # 租户 1 的容器链接为 planned，升级 packed 不得改写对方行
        assert link_hu(
            ds, 'issue_order', 1, 10, 9, 'out',
            link_type='packed', qty=2.0) == 'inserted'

    serials = ds.query(
        'SELECT tenant_id FROM document_serial_links ORDER BY id')
    assert [r['tenant_id'] for r in serials] == [1, 2]
    hus = ds.query(
        'SELECT id, tenant_id, link_type, qty FROM document_hu_links '
        'ORDER BY id')
    assert [(r['tenant_id'], r['link_type'], r['qty']) for r in hus] == [
        (1, 'planned', 1.0), (2, 'packed', 2.0)]

    with tenant_scope(1):
        assert link_serial(ds, 'issue_order', 1, 10, 501, 'out') is False
        assert link_hu(
            ds, 'issue_order', 1, 10, 9, 'out',
            link_type='packed', qty=3.0) == 'promoted'

    hus = ds.query(
        'SELECT tenant_id, link_type, qty FROM document_hu_links '
        'ORDER BY id')
    assert [(r['tenant_id'], r['link_type'], r['qty']) for r in hus] == [
        (1, 'packed', 3.0), (2, 'packed', 2.0)]


# ---------------------------------------------------------------------------
# B41 BatchTraceService
# ---------------------------------------------------------------------------

def test_batch_trace_cross_tenant_isolated(tmp_path):
    from meta.services.batch_trace_service import BatchTraceService

    ds = _ds(tmp_path, 'batch_trace_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE batches ('
            'id INTEGER PRIMARY KEY, batch_no TEXT, item_id INTEGER, '
            'org_id INTEGER, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE serial_numbers ('
            'id INTEGER PRIMARY KEY, serial_no TEXT, item_id INTEGER, '
            'batch_id INTEGER, usage_status TEXT, quality_status TEXT, '
            'current_location_id INTEGER, shipped_at TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE handling_units ('
            'id INTEGER PRIMARY KEY, hu_no TEXT, status TEXT, '
            'location_id INTEGER, parent_hu_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE handling_unit_items ('
            'id INTEGER PRIMARY KEY, hu_id INTEGER, batch_id INTEGER, '
            'serial_id INTEGER, content_type TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE document_serial_links ('
            'id INTEGER PRIMARY KEY, doc_type TEXT, doc_id INTEGER, '
            'line_id INTEGER, direction TEXT, serial_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE document_hu_links ('
            'id INTEGER PRIMARY KEY, doc_type TEXT, doc_id INTEGER, '
            'line_id INTEGER, direction TEXT, hu_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE hu_transactions ('
            'id INTEGER PRIMARY KEY, hu_id INTEGER, txn_type TEXT, '
            'serial_id INTEGER, child_hu_id INTEGER, doc_type TEXT, '
            'doc_id INTEGER, line_id INTEGER, txn_at TEXT, '
            'created_at TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        for tid, bid, sid, hud, doc_id in (
                (1, 1, 10, 100, 5), (2, 2, 20, 200, 6)):
            ds.execute(
                "INSERT INTO batches (id, batch_no, item_id, org_id, "
                "tenant_id) VALUES (?, ?, 900, 1, ?)",
                [bid, 'LOT-%d' % tid, tid])
            ds.execute(
                "INSERT INTO serial_numbers (id, serial_no, item_id, "
                "batch_id, tenant_id) VALUES (?, ?, 900, ?, ?)",
                [sid, 'SN-%d' % sid, bid, tid])
            ds.execute(
                "INSERT INTO handling_units (id, hu_no, status, "
                "location_id, tenant_id) VALUES (?, ?, 'closed', 7, ?)",
                [hud, 'HU-%d' % hud, tid])
            ds.execute(
                "INSERT INTO handling_unit_items (id, hu_id, batch_id, "
                "serial_id, content_type, tenant_id) "
                "VALUES (?, ?, ?, ?, 'material', ?)",
                [tid, hud, bid, sid, tid])
            ds.execute(
                "INSERT INTO document_serial_links (id, doc_type, doc_id, "
                "line_id, serial_id, direction, tenant_id) "
                "VALUES (?, 'shipment', ?, 1, ?, 'out', ?)",
                [tid, doc_id, sid, tid])
            ds.execute(
                "INSERT INTO document_hu_links (id, doc_type, doc_id, "
                "line_id, hu_id, direction, tenant_id) "
                "VALUES (?, 'shipment', ?, 1, ?, 'out', ?)",
                [tid, doc_id, hud, tid])
            ds.execute(
                "INSERT INTO hu_transactions (id, hu_id, txn_type, "
                "serial_id, tenant_id) VALUES (?, ?, 'pack', ?, ?)",
                [tid, hud, sid, tid])

    svc = BatchTraceService(ds)

    with tenant_scope(1):
        r1 = svc.trace_batch(1)
        assert r1['batch']['id'] == 1
        assert [s['id'] for s in r1['serials']] == [10]
        assert [h['id'] for h in r1['hus']] == [100]
        assert [(d['serial_id'], d['hu_id']) for d in r1['documents']] == [
            (10, None), (None, 100)]
        assert [e['id'] for e in r1['events']] == [1]
        assert svc.trace_batch(2) == {
            'batch': None, 'serials': [], 'hus': [], 'documents': [],
            'events': []}

    with tenant_scope(2):
        r2 = svc.trace_batch(2)
        assert r2['batch']['id'] == 2
        assert [s['id'] for s in r2['serials']] == [20]
        assert [h['id'] for h in r2['hus']] == [200]
        assert [(d['serial_id'], d['hu_id']) for d in r2['documents']] == [
            (20, None), (None, 200)]
        assert [e['id'] for e in r2['events']] == [2]
        assert svc.trace_batch(1) == {
            'batch': None, 'serials': [], 'hus': [], 'documents': [],
            'events': []}


# ---------------------------------------------------------------------------
# B42 TransferOrderFromAllocationService
# ---------------------------------------------------------------------------

def test_transfer_order_from_allocation_cross_tenant_isolated(tmp_path):
    from meta.services.transfer_order_from_allocation import (
        ConversionError, TransferOrderFromAllocationService)

    ds = _ds(tmp_path, 'transfer_from_alloc_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE demand_allocations ('
            'id INTEGER PRIMARY KEY, demand_bo TEXT, demand_id INTEGER, '
            'demand_line_id INTEGER, demand_line_no TEXT, qty REAL, '
            'uom_id INTEGER, cost_center_id INTEGER, target_bo TEXT, '
            'target_id INTEGER, target_line_id INTEGER, status TEXT, '
            'updated_at TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE requisition_lines ('
            'id INTEGER PRIMARY KEY, line_no INTEGER, item_id INTEGER, '
            'qty REAL, uom_id INTEGER, need_date TEXT, '
            'cost_center_id INTEGER, status TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE type_definitions ('
            'id INTEGER PRIMARY KEY, scope_bo TEXT, level TEXT, code TEXT, '
            'status TEXT, default_type_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE items ('
            'id INTEGER PRIMARY KEY, item_group_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        for tid, alloc_id, line_id, item_id, group_id, type_id in (
                (1, 1, 10, 101, 7, 5), (2, 2, 20, 202, 8, 6)):
            ds.execute(
                "INSERT INTO demand_allocations (id, demand_bo, demand_id, "
                "demand_line_id, demand_line_no, qty, uom_id, target_bo, "
                "target_id, target_line_id, status, tenant_id) "
                "VALUES (?, 'requisition', ?, ?, ?, 4.0, 1, NULL, NULL, "
                "NULL, 'active', ?)",
                [alloc_id, tid, line_id, 'R-1-%d' % line_id, tid])
            ds.execute(
                "INSERT INTO requisition_lines (id, line_no, item_id, qty, "
                "uom_id, status, tenant_id) "
                "VALUES (?, ?, ?, 4.0, 1, 'open', ?)",
                [line_id, line_id, item_id, tid])
            ds.execute(
                "INSERT INTO type_definitions (id, scope_bo, level, code, "
                "status, default_type_id, tenant_id) "
                "VALUES (?, 'transfer_order', 'header', 'TRF_STD', "
                "'active', ?, ?)",
                [tid, type_id, tid])
            ds.execute(
                "INSERT INTO items (id, item_group_id, tenant_id) "
                "VALUES (?, ?, ?)",
                [item_id, group_id, tid])

    svc = TransferOrderFromAllocationService(ds)

    with tenant_scope(1):
        allocs = svc._load_allocations([1])
        assert [a['id'] for a in allocs] == [1]
        with pytest.raises(ConversionError) as exc:
            svc._load_allocations([2])
        assert exc.value.code == 'ALLOCATION_NOT_FOUND'
        lines = svc._load_demand_lines(allocs)
        assert set(lines) == {10}
        with pytest.raises(ConversionError) as exc:
            svc._load_demand_lines(
                [{'demand_bo': 'requisition', 'demand_line_id': 20}])
        assert exc.value.code == 'DEMAND_LINE_NOT_FOUND'
        assert svc._default_line_type_id(1) == 5
        # CD-2：type_definitions 已租户化，租户 1 不可见租户 2 类型
        with pytest.raises(ConversionError):
            svc._default_line_type_id(2)
        assert svc._default_header_type_id() == 1
        assert svc._item_group_ids([101, 202]) == {'101': 7}
        allocs[0]['convert_qty'] = 4.0
        svc._write_back(allocs, lines, 900, [
            {'item_id': 101, 'uom_id': 1, 'transfer_order_line_id': 501}])

    raw1 = ds.query(
        'SELECT target_bo, target_id, target_line_id, qty, status '
        'FROM demand_allocations WHERE id = 1')[0]
    assert raw1['target_bo'] == 'transfer_order'
    assert raw1['target_id'] == 900
    assert raw1['target_line_id'] == 501
    assert raw1['qty'] == 4.0
    raw2 = ds.query(
        'SELECT target_bo, target_id, target_line_id '
        'FROM demand_allocations WHERE id = 2')[0]
    assert raw2['target_bo'] is None
    assert raw2['target_id'] is None
    assert raw2['target_line_id'] is None

    with tenant_scope(2):
        allocs2 = svc._load_allocations([2])
        assert [a['id'] for a in allocs2] == [2]
        with pytest.raises(ConversionError) as exc:
            svc._load_allocations([1])
        assert exc.value.code == 'ALLOCATION_NOT_FOUND'
        assert set(svc._load_demand_lines(allocs2)) == {20}
        assert svc._default_line_type_id(2) == 6
        assert svc._default_header_type_id() == 2
        assert svc._item_group_ids([101, 202]) == {'202': 8}


# ---------------------------------------------------------------------------
# B43 ReceiptPostingMixin
# ---------------------------------------------------------------------------

def test_receipt_posting_cross_tenant_isolated(tmp_path):
    from meta.services.receipt.posting_mixin import ReceiptPostingMixin

    class _Host(ReceiptPostingMixin):
        def __init__(self, ds):
            self.ds = ds

    ds = _ds(tmp_path, 'receipt_posting_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE receipts ('
            'id INTEGER PRIMARY KEY, source_doc_type TEXT, source_doc_id INTEGER, '
            'status TEXT, reversal_of_receipt_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE receipt_lines ('
            'id INTEGER PRIMARY KEY, receipt_id INTEGER, line_no TEXT, '
            'schedule_id INTEGER, qty_received REAL, qty_rejected REAL, '
            'accepted_amount REAL, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE purchase_order_lines ('
            'id INTEGER PRIMARY KEY, unit_price REAL, '
            'service_value_limit REAL, service_progress_basis TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE purchase_order_schedules ('
            'id INTEGER PRIMARY KEY, line_id INTEGER, schedule_kind TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE delivery_lines ('
            'id INTEGER PRIMARY KEY, delivery_id INTEGER, status TEXT, '
            'arrived_qty REAL, rejected_qty REAL, posted_qty REAL, '
            'accepted_amount REAL, updated_at TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO receipts (id, source_doc_type, source_doc_id, status, "
            "reversal_of_receipt_id, tenant_id) VALUES "
            "(1, 'work_order', 501, 'posted', NULL, 1)")
        ds.execute(
            "INSERT INTO receipts (id, source_doc_type, source_doc_id, status, "
            "reversal_of_receipt_id, tenant_id) VALUES "
            "(2, 'work_order', 501, 'posted', NULL, 2)")
        ds.execute(
            "INSERT INTO receipts (id, source_doc_type, source_doc_id, status, "
            "reversal_of_receipt_id, tenant_id) VALUES "
            "(3, 'work_order', 501, 'posted', 1, 1)")
        ds.execute(
            "INSERT INTO receipt_lines (id, receipt_id, line_no, schedule_id, "
            "qty_received, qty_rejected, tenant_id) VALUES "
            "(1, 1, '1', NULL, 10, 2, 1)")
        ds.execute(
            "INSERT INTO receipt_lines (id, receipt_id, line_no, schedule_id, "
            "qty_received, qty_rejected, tenant_id) VALUES "
            "(2, 2, '1', NULL, 100, 0, 2)")
        ds.execute(
            "INSERT INTO receipt_lines (id, receipt_id, line_no, schedule_id, "
            "qty_received, qty_rejected, tenant_id) VALUES "
            "(3, 3, '1', NULL, 5, 0, 1)")
        ds.execute(
            "INSERT INTO purchase_order_lines (id, unit_price, "
            "service_value_limit, service_progress_basis, tenant_id) VALUES "
            "(1, 5, 100, 'qty', 1)")
        ds.execute(
            "INSERT INTO purchase_order_lines (id, unit_price, "
            "service_value_limit, service_progress_basis, tenant_id) VALUES "
            "(2, 50, 500, 'qty', 2)")
        ds.execute(
            "INSERT INTO delivery_lines (id, delivery_id, status, arrived_qty, "
            "rejected_qty, posted_qty, accepted_amount, updated_at, tenant_id) "
            "VALUES (11, 1, 'draft', 10, 1, 0, 12.5, NULL, 1)")
        ds.execute(
            "INSERT INTO delivery_lines (id, delivery_id, status, arrived_qty, "
            "rejected_qty, posted_qty, accepted_amount, updated_at, tenant_id) "
            "VALUES (12, 1, 'draft', 5, 0, 0, 77.0, NULL, 2)")

    host = _Host(ds)
    ts = '2026-01-01 00:00:00'

    with tenant_scope(1):
        assert host._work_order_completed_qty(501) == 8.0
        assert host._service_value_limit({'id': 1}, None)[:2] == (5.0, 100.0)
        assert host._service_value_limit({'id': 2}, None)[0] is None
        assert host._line_accepted_amount(11) == 12.5
        assert host._line_accepted_amount(12) is None
        host._mark_lines_posted(1, ts)

    raw11 = ds.query(
        'SELECT status, posted_qty FROM delivery_lines WHERE id = 11')[0]
    raw12 = ds.query(
        'SELECT status, posted_qty FROM delivery_lines WHERE id = 12')[0]
    assert raw11['status'] == 'posted'
    assert raw11['posted_qty'] == pytest.approx(9.0)
    assert raw12['status'] == 'draft'
    assert raw12['posted_qty'] == pytest.approx(0.0)

    with tenant_scope(2):
        assert host._work_order_completed_qty(501) == 100.0
        assert host._service_value_limit({'id': 2}, None)[:2] == (50.0, 500.0)
        assert host._service_value_limit({'id': 1}, None)[0] is None
        assert host._line_accepted_amount(12) == 77.0
        assert host._line_accepted_amount(11) is None
        host._mark_lines_posted(1, ts)

    raw12 = ds.query(
        'SELECT status, posted_qty, tenant_id FROM delivery_lines '
        'WHERE id = 12')[0]
    assert raw12['status'] == 'posted'
    assert raw12['posted_qty'] == pytest.approx(5.0)
    assert raw12['tenant_id'] == 2
    raw11 = ds.query(
        'SELECT status, posted_qty FROM delivery_lines WHERE id = 11')[0]
    assert raw11['status'] == 'posted'
    assert raw11['posted_qty'] == pytest.approx(9.0)


# ---------------------------------------------------------------------------
# B44 ReceiptInventoryPostingMixin
# ---------------------------------------------------------------------------

def test_receipt_inventory_posting_cross_tenant_isolated(tmp_path):
    from decimal import Decimal

    from meta.services.receipt.inventory_posting_mixin import (
        ReceiptInventoryPostingMixin)

    class _Host(ReceiptInventoryPostingMixin):
        def __init__(self, ds):
            self.ds = ds

        def _load_schedule(self, schedule_id):
            return {}

    ds = _ds(tmp_path, 'receipt_inventory_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE items ('
            'id INTEGER PRIMARY KEY, item_type TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE demand_allocations ('
            'id INTEGER PRIMARY KEY, target_bo TEXT, target_line_id INTEGER, '
            'status TEXT, project_id INTEGER, project_task_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE purchase_order_schedules ('
            'id INTEGER PRIMARY KEY, promised_qty REAL, received_qty REAL, '
            'completion_source TEXT, completion_prev_status TEXT, '
            'status TEXT, updated_at TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        for row_id, item_type, tid in (
                (1, 'service', 1), (2, 'service', 2), (3, 'product', 1)):
            ds.execute(
                'INSERT INTO items (id, item_type, tenant_id) VALUES (?, ?, ?)',
                [row_id, item_type, tid])
        ds.execute(
            "INSERT INTO demand_allocations (id, target_bo, target_line_id, "
            "status, project_id, project_task_id, tenant_id) VALUES "
            "(1, 'receipt', 10, 'active', 5, 6, 1)")
        ds.execute(
            "INSERT INTO demand_allocations (id, target_bo, target_line_id, "
            "status, project_id, project_task_id, tenant_id) VALUES "
            "(2, 'receipt', 10, 'active', 9, 9, 2)")
        ds.execute(
            "INSERT INTO purchase_order_schedules (id, promised_qty, "
            "received_qty, status, tenant_id) VALUES "
            "(1, 100, 10, 'confirmed', 1)")
        ds.execute(
            "INSERT INTO purchase_order_schedules (id, promised_qty, "
            "received_qty, status, tenant_id) VALUES "
            "(2, 100, 20, 'confirmed', 2)")

    host = _Host(ds)
    ts = '2026-01-01 00:00:00'

    with tenant_scope(1):
        assert host._service_item_ids([1, 2, 3]) == {'1'}
        assert host._line_project_scope(
            {'id': 10, 'project_task_id': 0}) == (5, 6)
        host._apply_schedule_reversal({'id': 1}, Decimal('2'), ts)
        host._apply_schedule_reversal({'id': 2}, Decimal('5'), ts)

    raw1 = ds.query(
        'SELECT received_qty, updated_at FROM purchase_order_schedules '
        'WHERE id = 1')[0]
    raw2 = ds.query(
        'SELECT received_qty FROM purchase_order_schedules WHERE id = 2')[0]
    assert raw1['received_qty'] == pytest.approx(8.0)
    assert raw1['updated_at'] == ts
    assert raw2['received_qty'] == pytest.approx(20.0)

    with tenant_scope(2):
        assert host._service_item_ids([1, 2, 3]) == {'2'}
        assert host._line_project_scope(
            {'id': 10, 'project_task_id': 0}) == (9, 9)
        host._apply_schedule_reversal({'id': 2}, Decimal('5'), ts)
        host._apply_schedule_reversal({'id': 1}, Decimal('1'), ts)

    raw2 = ds.query(
        'SELECT received_qty, tenant_id FROM purchase_order_schedules '
        'WHERE id = 2')[0]
    assert raw2['received_qty'] == pytest.approx(15.0)
    assert raw2['tenant_id'] == 2
    raw1 = ds.query(
        'SELECT received_qty FROM purchase_order_schedules WHERE id = 1')[0]
    assert raw1['received_qty'] == pytest.approx(8.0)


# ---------------------------------------------------------------------------
# B45 InvoiceCreditMixin
# ---------------------------------------------------------------------------

def test_customer_invoice_credit_cross_tenant_isolated(tmp_path):
    from decimal import Decimal

    from meta.services.customer_invoice.credit_mixin import InvoiceCreditMixin

    class _Host(InvoiceCreditMixin):
        def __init__(self, ds):
            self.ds = ds

    ds = _ds(tmp_path, 'invoice_credit_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE customer_invoices ('
            'id INTEGER PRIMARY KEY, status TEXT, invoice_date TEXT, '
            'invoice_no TEXT, posting_date TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE customer_invoice_lines ('
            'id INTEGER PRIMARY KEY, invoice_id INTEGER, qty REAL, '
            'net_amount REAL, order_line_id INTEGER, source_doc_type TEXT, '
            'original_invoice_line_id INTEGER, shipment_line_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE shipment_lines ('
            'id INTEGER PRIMARY KEY, order_line_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        for hid, status, idate, no, tid in (
                (1, 'posted', '2026-01-01', 'INV-1', 1),
                (2, 'posted', '2026-01-02', 'INV-2', 2),
                (3, 'cancelled', '2026-01-03', 'INV-3', 1)):
            ds.execute(
                'INSERT INTO customer_invoices (id, status, invoice_date, '
                'invoice_no, posting_date, tenant_id) VALUES (?, ?, ?, ?, ?, ?)',
                [hid, status, idate, no, idate, tid])
        rows = (
            (1, 1, 4, 40, 100, 'shipment', None, None, 1),
            (2, 2, 9, 90, 100, 'shipment', None, None, 2),
            (3, 3, 3, 30, 100, 'shipment', None, None, 1),
            (4, 1, -1, -10, 100, 'manual', 1, None, 1),
            (5, 2, -2, -20, 100, 'manual', 1, None, 2),
            (6, 1, -2, -20, 100, 'return_shipment', None, None, 1),
            (7, 2, -5, -50, 100, 'return_shipment', None, None, 2),
        )
        for row in rows:
            ds.execute(
                'INSERT INTO customer_invoice_lines (id, invoice_id, qty, '
                'net_amount, order_line_id, source_doc_type, '
                'original_invoice_line_id, shipment_line_id, tenant_id) '
                'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)', list(row))

    host = _Host(ds)

    with tenant_scope(1):
        assert [row['id'] for row in
                host._load_creditable_invoice_lines(100)] == [1]
        assert host._credited_totals_by_line([1]) == {
            '1': {'qty': Decimal('1'), 'net': Decimal('10')}}
        assert host._returned_qty_for_order_line(100) == Decimal('2')
        assert host._invoiced_qty_for_order_line(100) == Decimal('1')

    with tenant_scope(2):
        assert [row['id'] for row in
                host._load_creditable_invoice_lines(100)] == [2]
        totals = host._credited_totals_by_line([1])
        assert totals['1']['qty'] == Decimal('2')
        assert totals['1']['net'] == Decimal('20')
        assert host._returned_qty_for_order_line(100) == Decimal('5')
        assert host._invoiced_qty_for_order_line(100) == Decimal('2')


# ---------------------------------------------------------------------------
# B46 InvoicePersistenceMixin
# ---------------------------------------------------------------------------

def test_customer_invoice_persistence_cross_tenant_isolated(tmp_path,
                                                           monkeypatch):
    from meta.services.customer_invoice.common import CustomerInvoiceError
    from meta.services.customer_invoice.persistence_mixin import (
        InvoicePersistenceMixin)

    class _Host(InvoicePersistenceMixin):
        def __init__(self, ds):
            self.ds = ds

    ds = _ds(tmp_path, 'invoice_persistence_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE customer_invoices ('
            'id INTEGER PRIMARY KEY, invoice_no TEXT, status TEXT, '
            'document_category TEXT, direction INTEGER, updated_at TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE customer_invoice_lines ('
            'id INTEGER PRIMARY KEY, invoice_id INTEGER, line_no INTEGER, '
            'qty REAL, source_doc_type TEXT, created_at TEXT, updated_at TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE customer_invoice_schedules ('
            'id INTEGER PRIMARY KEY, invoice_id INTEGER, schedule_no INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO customer_invoices (id, invoice_no, status, "
            "document_category, direction, tenant_id) VALUES "
            "(1, 'INV-T1', 'draft', 'invoice', 1, 1)")
        ds.execute(
            "INSERT INTO customer_invoices (id, invoice_no, status, "
            "document_category, direction, tenant_id) VALUES "
            "(2, 'INV-T2', 'draft', 'invoice', 1, 2)")

    host = _Host(ds)
    monkeypatch.setattr(host, '_line_source_policy',
                        lambda: {'invoice': ['manual']})

    with tenant_scope(1):
        host._write_status(2, 'posted')
        host._write_status(1, 'posted')
        new_id = host._insert_header({
            'invoice_no': 'INV-T1-NEW', 'status': 'draft',
            'document_category': 'invoice', 'direction': 1})
        sched_id = host._insert_schedule(
            {'invoice_id': 1, 'schedule_no': 1})
        # 跨租户头行不可见 ⇒ 来源策略不触发
        host._assert_line_source_policy(
            2, [{'source_doc_type': 'sales_order'}])
        line_ids = host._insert_lines(
            1, [{'qty': 1, 'source_doc_type': 'manual'}])

    assert ds.query(
        'SELECT status FROM customer_invoices WHERE id = 1')[0][
        'status'] == 'posted'
    assert ds.query(
        'SELECT status FROM customer_invoices WHERE id = 2')[0][
        'status'] == 'draft'
    assert new_id > 0 and sched_id > 0 and len(line_ids) == 1
    assert ds.query(
        'SELECT tenant_id FROM customer_invoices WHERE id = ?',
        [new_id])[0]['tenant_id'] == 1
    assert ds.query(
        'SELECT tenant_id FROM customer_invoice_schedules WHERE id = ?',
        [sched_id])[0]['tenant_id'] == 1
    assert ds.query(
        'SELECT tenant_id FROM customer_invoice_lines WHERE id = ?',
        [line_ids[0]])[0]['tenant_id'] == 1

    with tenant_scope(2):
        with pytest.raises(CustomerInvoiceError) as exc:
            host._assert_line_source_policy(
                2, [{'source_doc_type': 'sales_order'}])
        assert exc.value.rule == 'INVOICE_LINE_SOURCE_POLICY_VIOLATION'
        host._write_status(2, 'submitted')

    assert ds.query(
        'SELECT status FROM customer_invoices WHERE id = 2')[0][
        'status'] == 'submitted'
    assert ds.query(
        'SELECT status FROM customer_invoices WHERE id = 1')[0][
        'status'] == 'posted'


# ---------------------------------------------------------------------------
# B47 document_extraction.metrics
# ---------------------------------------------------------------------------

def test_document_extraction_metrics_cross_tenant_isolated(tmp_path):
    from meta.services.document_extraction import metrics

    ds = _ds(tmp_path, 'extraction_metrics_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE attachment_extractions ('
            'id INTEGER PRIMARY KEY, status TEXT, channel TEXT, '
            'error_code TEXT, duration_ms REAL, draft_target_id INTEGER, '
            'created_at TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE attachment_extraction_fields ('
            'id INTEGER PRIMARY KEY, extraction_id INTEGER, line_no INTEGER, '
            'corrected_at TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO attachment_extractions (id, status, channel, "
            "error_code, duration_ms, draft_target_id, created_at, tenant_id) "
            "VALUES (1, 'succeeded', 'ocr', NULL, 100, 55, "
            "'2026-12-15 10:00:00', 1)")
        ds.execute(
            "INSERT INTO attachment_extractions (id, status, channel, "
            "error_code, duration_ms, draft_target_id, created_at, tenant_id) "
            "VALUES (2, 'failed', 'ocr', 'E_TIMEOUT', 300, NULL, "
            "'2026-12-15 10:05:00', 1)")
        ds.execute(
            "INSERT INTO attachment_extractions (id, status, channel, "
            "error_code, duration_ms, draft_target_id, created_at, tenant_id) "
            "VALUES (3, 'succeeded', 'llm', NULL, 50, 66, "
            "'2026-12-15 11:00:00', 2)")
        ds.execute(
            "INSERT INTO attachment_extractions (id, status, channel, "
            "error_code, duration_ms, draft_target_id, created_at, tenant_id) "
            "VALUES (4, 'failed', 'llm', 'E_PARSE', 900, NULL, "
            "'2026-12-15 11:05:00', 2)")
        ds.execute(
            "INSERT INTO attachment_extraction_fields (id, extraction_id, "
            "line_no, corrected_at, tenant_id) VALUES (1, 1, 0, NULL, 1)")
        ds.execute(
            "INSERT INTO attachment_extraction_fields (id, extraction_id, "
            "line_no, corrected_at, tenant_id) VALUES (2, 3, 0, NULL, 2)")

    with tenant_scope(1):
        result = metrics.summary(ds)
        assert result['total'] == 2
        assert result['succeeded'] == 1
        assert result['failed'] == 1
        assert result['draft_created'] == 1
        assert result['stp']['untouched_drafts'] == 1
        assert [f['error_code'] for f in result['failures']] == ['E_TIMEOUT']
        assert [c['channel'] for c in result['channels']] == ['ocr']

    with tenant_scope(2):
        other = metrics.summary(ds)
        assert other['total'] == 2
        assert other['draft_created'] == 1
        assert other['stp']['untouched_drafts'] == 1
        assert [f['error_code'] for f in other['failures']] == ['E_PARSE']
        assert [c['channel'] for c in other['channels']] == ['llm']


# ---------------------------------------------------------------------------
# B48 ReceiptAllocationMixin
# ---------------------------------------------------------------------------

def test_receipt_allocation_cross_tenant_isolated(tmp_path):
    from decimal import Decimal
    from meta.services.receipt.allocation_mixin import (
        ReceiptAllocationMixin)

    class _Host(ReceiptAllocationMixin):
        def __init__(self, ds):
            self.ds = ds

    ds = _ds(tmp_path, 'receipt_allocation_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE demand_allocations ('
            'id INTEGER PRIMARY KEY, demand_bo TEXT, demand_id INTEGER, '
            'demand_line_id INTEGER, demand_line_no TEXT, '
            'demand_need_date TEXT, project_id INTEGER, '
            'project_task_id INTEGER, target_bo TEXT, target_id INTEGER, '
            'target_line_id INTEGER, target_schedule_id INTEGER, qty REAL, '
            'uom_id INTEGER, allocated_amount REAL, cost_center_id INTEGER, '
            'expense_account_code TEXT, asset_category_code TEXT, '
            'charge_basis TEXT, status TEXT, created_at TEXT, updated_at TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        base = (
            'INSERT INTO demand_allocations (id, demand_bo, demand_id, '
            'demand_line_id, demand_line_no, demand_need_date, target_bo, '
            'target_id, target_line_id, target_schedule_id, qty, uom_id, '
            'allocated_amount, charge_basis, status, created_at, updated_at, '
            'tenant_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 10.0, '
            "'inventory', 'active', '2026-12-15', '2026-12-15', ?)")
        ds.execute(base, [1, 'purchase_order', 10, 100, 'L1',
                          '2026-12-20', 'purchase_order', 10, 100, 77, 10, 1])
        ds.execute(base, [2, 'purchase_order', 20, 200, 'L2',
                          '2026-12-20', 'purchase_order', 20, 200, 77, 20, 2])
        ds.execute(base, [3, 'purchase_order', 10, 100, 'L1',
                          '2026-12-20', 'receipt', 400, 401, 77, 4, 1])
        ds.execute(base, [4, 'purchase_order', 20, 200, 'L2',
                          '2026-12-20', 'receipt', 500, 501, 77, 9, 2])
        ds.execute(base, [5, 'purchase_order', 20, 200, 'L2',
                          '2026-12-20', 'receipt', 500, 901, 77, 7, 2])

    host = _Host(ds)
    with tenant_scope(1):
        assert [row['id'] for row in host._po_allocations(77)] == [1]
        assert host._received_net_by_demand(77) == {100: Decimal('4')}
        source = ds.query(
            'SELECT * FROM demand_allocations WHERE id = 1')[0]
        host._insert_allocation(
            source, 700, {'id': 701}, {'id': 77}, Decimal('3'),
            '2026-12-15 12:00:00')
        # 跨租户红冲源行不可见 ⇒ 不产生反向分配
        host._write_reversal_allocations(
            {'id': 902, 'reversal_of_line_id': 901}, 600, {'id': 77},
            Decimal('0.05'), '2026-12-15 12:00:00')

    inserted = ds.query(
        "SELECT * FROM demand_allocations WHERE target_bo = 'receipt' "
        'AND target_id = 700')
    assert len(inserted) == 1
    assert inserted[0]['tenant_id'] == 1
    assert inserted[0]['target_line_id'] == 701
    assert inserted[0]['target_schedule_id'] == 77
    assert float(inserted[0]['qty']) == 3.0
    assert not ds.query(
        "SELECT * FROM demand_allocations WHERE target_bo = 'receipt' "
        'AND target_id = 600')

    with tenant_scope(2):
        assert [row['id'] for row in host._po_allocations(77)] == [2]
        assert host._received_net_by_demand(77) == {200: Decimal('16.0')}
        host._write_reversal_allocations(
            {'id': 902, 'reversal_of_line_id': 901}, 600, {'id': 77},
            Decimal('0.05'), '2026-12-15 12:00:00')

    reversal = ds.query(
        "SELECT * FROM demand_allocations WHERE target_bo = 'receipt' "
        'AND target_id = 600')
    assert len(reversal) == 1
    assert reversal[0]['tenant_id'] == 2
    assert float(reversal[0]['qty']) == -7.0


# ---------------------------------------------------------------------------
# B49 ReceiptLookupMixin & ReceiptHeaderMetaMixin
# ---------------------------------------------------------------------------

def test_receipt_lookup_and_header_meta_cross_tenant_isolated(tmp_path):
    from meta.services.receipt.common import ReceiptError
    from meta.services.receipt.header_meta_mixin import (
        ReceiptHeaderMetaMixin)
    from meta.services.receipt.lookup_mixin import ReceiptLookupMixin

    class _Host(ReceiptLookupMixin, ReceiptHeaderMetaMixin):
        def __init__(self, ds):
            self.ds = ds

    ds = _ds(tmp_path, 'receipt_lookup_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE purchase_orders ('
            'id INTEGER PRIMARY KEY, order_no TEXT, document_type_id INTEGER, '
            'org_id INTEGER, purchase_org_id INTEGER, '
            'purchase_legal_entity_id INTEGER, supplier_party_id INTEGER, '
            'origin_purchase_order_id INTEGER, origin_delivery_id INTEGER, '
            'return_reason TEXT, project_id INTEGER, '
            'deliver_to_location_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE purchase_order_lines ('
            'id INTEGER PRIMARY KEY, order_id INTEGER, item_id INTEGER, '
            'uom_id INTEGER, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE purchase_order_schedules ('
            'id INTEGER PRIMARY KEY, order_id INTEGER, line_id INTEGER, '
            'schedule_kind TEXT, promised_qty REAL, status TEXT, '
            'completion_source TEXT, completion_prev_status TEXT, '
            'received_qty REAL, rejected_qty REAL, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE receipts ('
            'id INTEGER PRIMARY KEY, receipt_no TEXT, '
            'document_type_id INTEGER, receipt_date TEXT, '
            'actual_arrival_date TEXT, source_doc_type TEXT, '
            'source_doc_id INTEGER, source_doc_no TEXT, '
            'received_from_party_id INTEGER, reason_code TEXT, '
            'supplier_party_id INTEGER, supplier_delivery_no TEXT, '
            'org_id INTEGER, purchase_org_id INTEGER, '
            'inventory_org_id INTEGER, deliver_to_location_id INTEGER, '
            'project_id INTEGER, received_by TEXT, status TEXT, '
            'reversal_of_receipt_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE type_definitions ('
            'id INTEGER PRIMARY KEY, code TEXT, scope_bo TEXT, level TEXT, '
            'document_category TEXT)')
        ds.execute(
            "INSERT INTO type_definitions (id, code, scope_bo, level, "
            "document_category) VALUES (100, 'STANDARD', 'receipt', "
            "'header', 'standard')")
        ds.execute(
            "INSERT INTO purchase_orders (id, order_no, document_type_id, "
            "tenant_id) VALUES (1, 'PO-T1', 100, 1)")
        ds.execute(
            "INSERT INTO purchase_orders (id, order_no, document_type_id, "
            "tenant_id) VALUES (2, 'PO-T2', 100, 2)")
        ds.execute(
            "INSERT INTO purchase_order_lines (id, order_id, item_id, uom_id, "
            "tenant_id) VALUES (11, 1, 5, 1, 1)")
        ds.execute(
            "INSERT INTO purchase_order_lines (id, order_id, item_id, uom_id, "
            "tenant_id) VALUES (12, 2, 6, 1, 2)")
        ds.execute(
            "INSERT INTO purchase_order_schedules (id, order_id, line_id, "
            "schedule_kind, promised_qty, status, received_qty, rejected_qty, "
            "tenant_id) VALUES (21, 1, 11, 'delivery', 10, 'planned', 2, 0, 1)")
        ds.execute(
            "INSERT INTO purchase_order_schedules (id, order_id, line_id, "
            "schedule_kind, promised_qty, status, received_qty, rejected_qty, "
            "tenant_id) VALUES (22, 2, 12, 'delivery', 20, 'planned', 5, 0, 2)")
        ds.execute(
            "INSERT INTO receipts (id, receipt_no, document_type_id, "
            "receipt_date, source_doc_type, source_doc_id, status, tenant_id) "
            "VALUES (31, 'RC-T1', 100, '2026-12-15', 'purchase_order', 1, "
            "'draft', 1)")
        ds.execute(
            "INSERT INTO receipts (id, receipt_no, document_type_id, "
            "receipt_date, source_doc_type, source_doc_id, status, tenant_id) "
            "VALUES (32, 'RC-T2', 100, '2026-12-15', 'purchase_order', 2, "
            "'draft', 2)")

    host = _Host(ds)
    with tenant_scope(1):
        assert host._load_order(1)['order_no'] == 'PO-T1'
        assert host._load_order(2) is None
        assert host._load_order_line(11)['item_id'] == 5
        assert host._load_order_line(12) is None
        schedule = host._load_schedule(21)
        assert schedule['received_qty'] == 2
        assert host._load_schedule(22) is None
        assert host._require_header(31)['receipt_no'] == 'RC-T1'
        with pytest.raises(ReceiptError) as exc:
            host._require_header(32)
        assert exc.value.rule == 'RC_NOT_FOUND'
        assert host._require_document_type(100)['code'] == 'STANDARD'
        assert host._header_type('standard')['id'] == 100

    with tenant_scope(2):
        assert host._load_order(2)['order_no'] == 'PO-T2'
        assert host._load_order(1) is None
        assert host._load_order_line(12)['item_id'] == 6
        assert host._load_order_line(11) is None
        assert host._load_schedule(22)['received_qty'] == 5
        assert host._load_schedule(21) is None
        assert host._require_header(32)['receipt_no'] == 'RC-T2'
        with pytest.raises(ReceiptError) as exc:
            host._require_header(31)
        assert exc.value.rule == 'RC_NOT_FOUND'
        assert host._require_document_type(100)['code'] == 'STANDARD'
        assert host._header_type('standard')['id'] == 100


# ---------------------------------------------------------------------------
# B50 ReceiptLineMixin
# ---------------------------------------------------------------------------

def test_receipt_line_vendor_and_location_cross_tenant_isolated(tmp_path):
    from meta.services.receipt.common import ReceiptError
    from meta.services.receipt.line_mixin import ReceiptLineMixin

    class _Host(ReceiptLineMixin):
        def __init__(self, ds):
            self.ds = ds

    ds = _ds(tmp_path, 'receipt_line_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE party_relations ('
            'id INTEGER PRIMARY KEY, role TEXT, status TEXT, '
            'party1_id INTEGER, party2_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE locations ('
            'id INTEGER PRIMARY KEY, status TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO party_relations (id, role, status, party1_id, "
            "party2_id, tenant_id) VALUES (1, 'vendor', 'active', 88, NULL, 1)")
        ds.execute(
            "INSERT INTO party_relations (id, role, status, party1_id, "
            "party2_id, tenant_id) VALUES (2, 'vendor', 'active', 99, NULL, 2)")
        ds.execute(
            "INSERT INTO locations (id, status, tenant_id) "
            "VALUES (1, 'inactive', 1)")
        ds.execute(
            "INSERT INTO locations (id, status, tenant_id) "
            "VALUES (2, 'active', 2)")
        ds.execute(
            "INSERT INTO locations (id, status, tenant_id) "
            "VALUES (3, 'inactive', 2)")

    host = _Host(ds)
    with tenant_scope(1):
        host._require_vendor({'supplier_party_id': 88})
        with pytest.raises(ReceiptError) as exc:
            host._require_vendor({'supplier_party_id': 99})
        assert exc.value.rule == 'RC_SUPPLIER_RELATION_MISSING'
        with pytest.raises(ReceiptError) as exc:
            host._assert_location_active(1)
        assert exc.value.rule == 'RC_LOCATION_INVALID'
        # 租户 2 的库位在租户 1 下不可见 ⇒ fail-open，不误报
        host._assert_location_active(2)
        host._assert_location_active(3)
        assert host._unordered_enabled(1) is False

    with tenant_scope(2):
        host._require_vendor({'supplier_party_id': 99})
        with pytest.raises(ReceiptError) as exc:
            host._require_vendor({'supplier_party_id': 88})
        assert exc.value.rule == 'RC_SUPPLIER_RELATION_MISSING'
        with pytest.raises(ReceiptError) as exc:
            host._assert_location_active(3)
        assert exc.value.rule == 'RC_LOCATION_INVALID'
        host._assert_location_active(1)
        assert host._unordered_enabled(1) is False


# ---------------------------------------------------------------------------
# B51 ReceiptCreationMixin
# ---------------------------------------------------------------------------

def test_receipt_creation_header_and_line_cross_tenant_stamped(tmp_path):
    from meta.services.receipt.creation_mixin import ReceiptCreationMixin

    class _Host(ReceiptCreationMixin):
        _HEADER_WRITE_MAP = {}

        def __init__(self, ds):
            self.ds = ds

        def _delivery_fields(self, row):
            return 'purchase_delivery', 'inbound', 'arrival'

    ds = _ds(tmp_path, 'receipt_creation_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE deliveries ('
            'id INTEGER PRIMARY KEY, title TEXT, from_party_id INTEGER, '
            'doc_type TEXT, direction TEXT, title_transfer_point TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE delivery_lines ('
            'id INTEGER PRIMARY KEY, delivery_id INTEGER, line_no TEXT, '
            'schedule_id INTEGER, source_line_id INTEGER, order_id INTEGER, '
            'order_line_id INTEGER, item_id INTEGER, project_task_id INTEGER, '
            'uom_id INTEGER, planned_qty REAL, arrived_qty REAL, '
            'rejected_qty REAL, accepted_amount REAL, '
            'rejection_reason_code TEXT, rejection_disposition TEXT, '
            'lot_no TEXT, serial_no TEXT, putaway_location_id INTEGER, '
            'status TEXT, reversal_of_line_id INTEGER, created_at TEXT, '
            'updated_at TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')

    host = _Host(ds)
    with tenant_scope(1):
        header1 = host._insert_header(
            {'title': 'RC-T1', 'supplier_party_id': 3})
        line1 = host._insert_line(
            header1, {'line_no': '1', 'item_id': 2, 'qty_received': 5,
                      'qty_rejected': 1}, '2026-12-15 12:00:00')
    with tenant_scope(2):
        header2 = host._insert_header(
            {'title': 'RC-T2', 'supplier_party_id': 4})
        line2 = host._insert_line(
            header2, {'line_no': '1', 'item_id': 7, 'qty_received': 9,
                      'qty_rejected': 0}, '2026-12-15 12:05:00')

    headers = ds.query('SELECT * FROM deliveries ORDER BY id')
    assert [(h['id'], h['tenant_id'], h['title'], h['from_party_id'])
            for h in headers] == [
        (header1, 1, 'RC-T1', 3), (header2, 2, 'RC-T2', 4)]
    assert headers[0]['doc_type'] == 'purchase_delivery'
    assert headers[0]['direction'] == 'inbound'

    lines = ds.query('SELECT * FROM delivery_lines ORDER BY id')
    assert [(r['id'], r['tenant_id'], r['delivery_id'], r['item_id'],
             float(r['arrived_qty'])) for r in lines] == [
        (line1, 1, header1, 2, 5.0), (line2, 2, header2, 7, 9.0)]
    assert float(lines[0]['rejected_qty']) == 1.0
    assert lines[0]['status'] == 'draft'


# ---------------------------------------------------------------------------
# B52 ReceiptReversePrepareMixin
# ---------------------------------------------------------------------------

def test_receipt_reverse_prepare_cross_tenant_isolated(tmp_path):
    from meta.services.receipt.reverse_prepare_mixin import (
        ReceiptReversePrepareMixin)

    class _Host(ReceiptReversePrepareMixin):
        def __init__(self, ds):
            self.ds = ds

    ds = _ds(tmp_path, 'receipt_reverse_prepare_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE type_definitions ('
            'id INTEGER PRIMARY KEY, document_category TEXT)')
        ds.execute(
            'CREATE TABLE sales_orders ('
            'id INTEGER PRIMARY KEY, order_no TEXT, org_id INTEGER, '
            'ship_to_party_id INTEGER, document_type_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE shipments ('
            'id INTEGER PRIMARY KEY, delivery_no TEXT, order_id INTEGER, '
            'status TEXT, ship_from_location_id INTEGER, '
            'document_type_id INTEGER, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE shipment_lines ('
            'id INTEGER PRIMARY KEY, delivery_id INTEGER, '
            'order_line_id INTEGER, item_id INTEGER, uom_id INTEGER, '
            'qty REAL, lot_no TEXT, serial_no TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE receipts ('
            'id INTEGER PRIMARY KEY, status TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE receipt_lines ('
            'id INTEGER PRIMARY KEY, receipt_id INTEGER, '
            'source_line_id INTEGER, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE inventory_transactions ('
            'id INTEGER PRIMARY KEY, source_line_id INTEGER, '
            'source_event_key TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE deliveries ('
            'id INTEGER PRIMARY KEY, delivery_no TEXT, doc_type TEXT, '
            'direction TEXT, status TEXT, org_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE delivery_lines ('
            'id INTEGER PRIMARY KEY, delivery_id INTEGER, '
            'order_line_id INTEGER, item_id INTEGER, uom_id INTEGER, '
            'arrived_qty REAL, rejected_qty REAL, lot_no TEXT, '
            'serial_no TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')

        ds.execute(
            "INSERT INTO type_definitions (id, document_category) VALUES "
            "(100, 'standard'), (101, 'standard'), (102, 'return'), "
            "(103, 'return')")
        ds.execute(
            "INSERT INTO sales_orders (id, order_no, org_id, "
            "ship_to_party_id, document_type_id, tenant_id) VALUES "
            "(30, 'SO-T1', 1, 5, 102, 1), (40, 'SO-T2', 2, 6, 103, 2)")
        ds.execute(
            "INSERT INTO shipments (id, delivery_no, order_id, status, "
            "ship_from_location_id, document_type_id, tenant_id) VALUES "
            "(1, 'SH-T1', 30, 'draft', 1, 100, 1), "
            "(2, 'SH-T2', 40, 'draft', 1, 101, 2), "
            "(3, 'SH-FB-T1', 30, 'draft', 1, NULL, 1), "
            "(4, 'SH-FB-X', 40, 'draft', 1, NULL, 1)")
        ds.execute(
            "INSERT INTO shipment_lines (id, delivery_id, order_line_id, "
            "item_id, uom_id, qty, tenant_id) VALUES "
            "(11, 1, 30, 5, 1, 10, 1), (12, 2, 40, 6, 1, 20, 2)")
        ds.execute(
            "INSERT INTO receipts (id, status, tenant_id) "
            "VALUES (31, 'posted', 2)")
        ds.execute(
            "INSERT INTO receipt_lines (id, receipt_id, source_line_id, "
            "tenant_id) VALUES (21, 31, 12, 2)")
        ds.execute(
            "INSERT INTO inventory_transactions (id, source_line_id, "
            "source_event_key, tenant_id) VALUES "
            "(1, 11, 'shipment:11:return', 1), "
            "(2, 21, 'receipt:31:post', 2)")
        ds.execute(
            "INSERT INTO deliveries (id, delivery_no, doc_type, direction, "
            "status, org_id, tenant_id) VALUES "
            "(41, 'DL-T1', 'purchase_delivery', 'inbound', 'draft', 1, 1), "
            "(42, 'DL-T2', 'purchase_delivery', 'inbound', 'draft', 2, 2)")
        ds.execute(
            "INSERT INTO delivery_lines (id, delivery_id, order_line_id, "
            "item_id, uom_id, arrived_qty, rejected_qty, tenant_id) VALUES "
            "(51, 41, 30, 5, 1, 4, 0, 1), (52, 42, 40, 6, 1, 7, 0, 2)")

    host = _Host(ds)
    with tenant_scope(1):
        shipment = host._load_reverse_shipment(1)
        assert shipment['delivery_no'] == 'SH-T1'
        assert shipment['document_category'] == 'standard'
        assert host._load_reverse_shipment(2) is None
        assert host._load_reverse_shipment(3)['document_category'] == 'return'
        # 来源订单属租户 2，回退查询被过滤 ⇒ 类别保持为空
        assert host._load_reverse_shipment(4)['document_category'] == ''
        assert host._load_shipment_line(11)['item_id'] == 5
        assert host._load_shipment_line(12) is None
        assert host._load_sales_order(30)['order_no'] == 'SO-T1'
        assert host._load_sales_order(40) is None
        assert host._has_return_in_txn(11) is True
        assert host._has_return_in_txn(12) is False
        assert host._load_delivery(41)['delivery_no'] == 'DL-T1'
        assert host._load_delivery(42) is None
        assert host._load_delivery_line(51)['arrived_qty'] == 4
        assert host._load_delivery_line(52) is None

    with tenant_scope(2):
        assert host._load_reverse_shipment(2)['delivery_no'] == 'SH-T2'
        assert host._load_reverse_shipment(1) is None
        assert host._load_shipment_line(12)['item_id'] == 6
        assert host._load_shipment_line(11) is None
        assert host._load_sales_order(40)['order_no'] == 'SO-T2'
        assert host._load_sales_order(30) is None
        assert host._has_return_in_txn(12) is True
        assert host._has_return_in_txn(11) is False
        assert host._load_delivery(42)['delivery_no'] == 'DL-T2'
        assert host._load_delivery(41) is None
        assert host._load_delivery_line(52)['arrived_qty'] == 7
        assert host._load_delivery_line(51) is None


# ---------------------------------------------------------------------------
# B53 receipt_actions
# ---------------------------------------------------------------------------

def test_receipt_actions_cross_tenant_isolated(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from meta.services import receipt_actions

    ds = _ds(tmp_path, 'receipt_actions_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE purchase_order_schedules ('
            'id INTEGER PRIMARY KEY, order_id INTEGER, schedule_kind TEXT, '
            'promised_qty REAL, received_qty REAL, completion_source TEXT, '
            'status TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE receipt_lines ('
            'id INTEGER PRIMARY KEY, receipt_id INTEGER, schedule_id INTEGER, '
            'qty_received REAL, uom_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO purchase_order_schedules (id, order_id, "
            "schedule_kind, promised_qty, received_qty, completion_source, "
            "status, tenant_id) VALUES "
            "(1, 5, 'delivery', 10, 2, NULL, 'planned', 1), "
            "(2, 5, 'delivery', 15, 0, 'short_close', 'planned', 1), "
            "(3, 5, 'delivery', 20, 0, NULL, 'planned', 2)")
        ds.execute(
            "INSERT INTO receipt_lines (id, receipt_id, schedule_id, "
            "qty_received, uom_id, tenant_id) VALUES "
            "(1, 5, 100, 2, 1, 1), (2, 5, 200, 3, 1, 2), "
            "(3, 5, NULL, 1, 1, 1)")

    service = SimpleNamespace(ds=ds, platform_ds=ds)
    with tenant_scope(1):
        assert receipt_actions._lines_from_schedules(service, 5) == [
            {'schedule_id': 1, 'qty_received': 8.0}]
    with tenant_scope(2):
        assert receipt_actions._lines_from_schedules(service, 5) == [
            {'schedule_id': 3, 'qty_received': 20.0}]

    recorded = []

    def _fake_attach(ds_arg, platform_ds, edge_kind, source_id, target_id,
                     qty, **kwargs):
        recorded.append((edge_kind, source_id, target_id, qty))

    import meta.core.doc_flow_attach as doc_flow_attach
    monkeypatch.setattr(doc_flow_attach, 'attach_edge', _fake_attach)

    with tenant_scope(1):
        receipt_actions._write_schedule_edges(service, 5)
    assert recorded == [('po_schedule_to_receipt_line', 100, 1, 2.0)]

    recorded.clear()
    with tenant_scope(2):
        receipt_actions._write_schedule_edges(service, 5)
    assert recorded == [('po_schedule_to_receipt_line', 200, 2, 3.0)]


# ---------------------------------------------------------------------------
# B54 ReceiptCancelReverseMixin
# ---------------------------------------------------------------------------

def test_receipt_cancel_reverse_cross_tenant_isolated(tmp_path, monkeypatch):
    # PG profile 默认 TENANT_REQUIRE_CONTEXT=1；本用例验证无上下文按默认租户 1 收敛
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    from meta.services.receipt.cancel_reverse_mixin import (
        ReceiptCancelReverseMixin)

    class _Host(ReceiptCancelReverseMixin):
        def __init__(self, ds):
            self.ds = ds

    ds = _ds(tmp_path, 'receipt_cancel_reverse_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE delivery_lines ('
            'id INTEGER PRIMARY KEY, delivery_id INTEGER, status TEXT, '
            'updated_at TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE receipts ('
            'id INTEGER PRIMARY KEY, reversal_of_receipt_id INTEGER, '
            'status TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO delivery_lines (id, delivery_id, status, tenant_id) "
            "VALUES (1, 5, 'posted', 1), (2, 5, 'posted', 2)")
        ds.execute(
            "INSERT INTO receipts (id, reversal_of_receipt_id, status, "
            "tenant_id) VALUES (21, 10, 'draft', 2), "
            "(23, 11, 'cancelled', 1)")

    host = _Host(ds)
    with tenant_scope(1):
        host._mark_original_lines_reversed(5, '2026-12-15 13:00:00')
        assert host._reversal_exists(10) is False
        assert host._reversal_exists(11) is False
    assert host._reversal_exists(10) is False

    rows = ds.query('SELECT id, status FROM delivery_lines ORDER BY id')
    assert rows[0]['status'] == 'reversed'
    assert rows[1]['status'] == 'posted'

    with tenant_scope(2):
        assert host._reversal_exists(10) is True
        assert host._reversal_exists(11) is False


# ---------------------------------------------------------------------------
# B55 RuleHoldService
# ---------------------------------------------------------------------------

def test_rule_hold_service_cross_tenant_isolated(tmp_path):
    from meta.services.rule_hold_service import RuleHoldService

    ds = _ds(tmp_path, 'rule_hold_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE holds ('
            'id INTEGER PRIMARY KEY, object_type TEXT, record_id INTEGER, '
            'rule_key TEXT, code TEXT, reason TEXT, applied_by TEXT, '
            'applied_at TEXT, released_by TEXT, released_at TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO holds (id, object_type, record_id, rule_key, code, "
            "applied_at, tenant_id) VALUES "
            "(1, 'inventory_count', 10, 'tolerance', 'HOLD_TOL', "
            "'2026-12-15 09:00:00', 1), "
            "(2, 'inventory_count', 10, 'tolerance', 'HOLD_TOL', "
            "'2026-12-15 09:05:00', 2), "
            "(3, 'inventory_count', 11, 'tolerance', 'HOLD_TOL', "
            "'2026-12-15 09:10:00', 1)")
        ds.execute(
            "UPDATE holds SET released_at = '2026-12-15 09:30:00' WHERE id = 3")

    with tenant_scope(1):
        svc = RuleHoldService(ds)
        assert svc.is_held('inventory_count', 10) is True
        assert svc.is_held('inventory_count', 11) is False
        assert [h['id'] for h in svc.active_holds('inventory_count', 10)] \
            == [1]
        assert svc.get(1)['id'] == 1
        assert svc.get(2) is None
        assert svc.apply('inventory_count', 10, 'tolerance') is False
        assert svc.apply('inventory_count', 12, 'tolerance') is True
        assert svc.release('inventory_count', 10) == 1

    new_row = ds.query(
        "SELECT * FROM holds WHERE record_id = 12 AND tenant_id = 1")
    assert len(new_row) == 1
    assert new_row[0]['released_at'] is None
    t2 = ds.query('SELECT * FROM holds WHERE id = 2')[0]
    assert t2['released_at'] is None
    t1 = ds.query('SELECT * FROM holds WHERE id = 1')[0]
    assert t1['released_at'] is not None

    with tenant_scope(2):
        svc = RuleHoldService(ds)
        assert svc.is_held('inventory_count', 10) is True
        assert svc.get(2)['id'] == 2
        assert [h['id'] for h in svc.active_holds('inventory_count', 10)] \
            == [2]
        assert svc.apply('inventory_count', 10, 'tolerance') is False
        assert svc.release('inventory_count', 10) == 1

    assert ds.query('SELECT released_at FROM holds WHERE id = 2')[0][
        'released_at'] is not None


# ---------------------------------------------------------------------------
# B56 StockAvailabilityService
# ---------------------------------------------------------------------------

def test_stock_availability_service_cross_tenant_isolated(tmp_path):
    from datetime import datetime
    from meta.services.stock_availability_service import (
        StockAvailabilityService)

    now_text = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    ds = _ds(tmp_path, 'stock_availability_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE inventory_balances ('
            'id INTEGER PRIMARY KEY, org_id INTEGER, location_id INTEGER, '
            'item_id INTEGER, batch_id INTEGER, stock_status TEXT, '
            'qty_on_hand REAL, qty_reserved REAL, '
            'stock_segment_type TEXT, project_id INTEGER, '
            'project_task_id INTEGER, sales_order_line_id INTEGER, '
            'owner_party_id INTEGER, updated_at TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE inventory_reservations ('
            'id INTEGER PRIMARY KEY, org_id INTEGER, item_id INTEGER, '
            'location_id INTEGER, batch_id INTEGER, qty_reserved REAL, '
            'qty_fulfilled REAL, status TEXT, valid_to TEXT, '
            'stock_segment_type TEXT, project_id INTEGER, '
            'project_task_id INTEGER, sales_order_line_id INTEGER, '
            'owner_party_id INTEGER, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE batches ('
            'id INTEGER PRIMARY KEY, batch_no TEXT, item_id INTEGER, '
            'org_id INTEGER, status TEXT, quality_status TEXT, '
            'expiry_date TEXT, grade_code TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO inventory_balances (id, org_id, location_id, "
            "item_id, batch_id, stock_status, qty_on_hand, qty_reserved, "
            "stock_segment_type, project_id, project_task_id, "
            "sales_order_line_id, owner_party_id, updated_at, tenant_id) "
            "VALUES "
            "(1, 1, 1, 2, 1, 'available', 10, 0, 'owned', 0, 0, 0, 0, ?, 1), "
            "(2, 1, 2, 2, 2, 'available', 100, 0, 'owned', 0, 0, 0, 0, ?, 2)",
            [now_text, now_text])
        ds.execute(
            "INSERT INTO inventory_reservations (id, org_id, item_id, "
            "location_id, batch_id, qty_reserved, qty_fulfilled, status, "
            "valid_to, stock_segment_type, project_id, project_task_id, "
            "sales_order_line_id, owner_party_id, tenant_id) VALUES "
            "(1, 1, 2, 1, 1, 3, 0, 'open', NULL, 'owned', 0, 0, 0, 0, 1), "
            "(2, 1, 2, 2, 2, 20, 0, 'open', NULL, 'owned', 0, 0, 0, 0, 2)")
        ds.execute(
            "INSERT INTO batches (id, batch_no, item_id, org_id, status, "
            "quality_status, expiry_date, tenant_id) VALUES "
            "(1, 'B-T1', 2, 1, 'open', 'unrestricted', '2027-01-01', 1), "
            "(2, 'B-T2', 2, 1, 'open', 'unrestricted', '2027-01-01', 2)")

    with tenant_scope(1):
        svc = StockAvailabilityService(ds)
        result = svc.available_qty(
            1, 2, stock_status='available', max_staleness_minutes=60)
        assert result['on_hand'] == 10
        assert result['reserved'] == 3
        assert result['available'] == 7
        assert result['snapshot_stale'] is False
        batches = svc.eligible_batches(1, 2, stock_status='available')
        assert [b['batch_id'] for b in batches] == [1]
        locations = svc.eligible_locations(1, 2, stock_status='available')
        assert [r['location_id'] for r in locations] == [1]

    with tenant_scope(2):
        svc = StockAvailabilityService(ds)
        result = svc.available_qty(
            1, 2, stock_status='available', max_staleness_minutes=60)
        assert result['on_hand'] == 100
        assert result['reserved'] == 20
        assert result['available'] == 80
        assert result['snapshot_stale'] is False
        batches = svc.eligible_batches(1, 2, stock_status='available')
        assert [b['batch_id'] for b in batches] == [2]
        locations = svc.eligible_locations(1, 2, stock_status='available')
        assert [r['location_id'] for r in locations] == [2]

    with ds.transaction():
        ds.execute(
            "UPDATE inventory_balances SET updated_at = '2020-01-01 00:00:00' "
            'WHERE tenant_id = 1')
    with tenant_scope(1):
        stale = StockAvailabilityService(ds).available_qty(
            1, 2, stock_status='available', max_staleness_minutes=1)
        assert stale['snapshot_stale'] is True
        assert stale['available'] == 0
    with tenant_scope(2):
        fresh = StockAvailabilityService(ds).available_qty(
            1, 2, stock_status='available', max_staleness_minutes=60)
        assert fresh['snapshot_stale'] is False
        assert fresh['available'] == 80


# ---------------------------------------------------------------------------
# B57 InventoryCountService
# ---------------------------------------------------------------------------

def test_inventory_count_cross_tenant_isolated(tmp_path):
    from meta.core.inventory_errors import InventoryError
    from meta.services.inventory_count_service import InventoryCountService

    ds = _ds(tmp_path, 'inventory_count_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE inventory_counts (id INTEGER PRIMARY KEY, '
            'count_no TEXT, status TEXT, generated_adjustment_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE inventory_adjustments (id INTEGER PRIMARY KEY, '
            'adjustment_no TEXT, status TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE items (id INTEGER PRIMARY KEY, base_uom INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO inventory_counts (id, count_no, status, "
            "generated_adjustment_id, tenant_id) VALUES "
            "(1, 'CNT-T1', 'posted', 100, 1), "
            "(2, 'CNT-T2', 'posted', 100, 2)")
        ds.execute(
            "INSERT INTO inventory_adjustments (id, adjustment_no, status, "
            "tenant_id) VALUES (100, 'ADJ-T2', 'reversed', 2)")
        ds.execute(
            'INSERT INTO items (id, base_uom, tenant_id) '
            'VALUES (5, 3, 1), (6, 4, 2)')

    with tenant_scope(1):
        svc = InventoryCountService(ds)
        assert svc._load_header(1)['count_no'] == 'CNT-T1'
        with pytest.raises(InventoryError) as exc:
            svc._load_header(2)
        assert exc.value.code == 'INV_COUNT_NOT_FOUND'
        assert svc._item_base_uom(5) == 3
        with pytest.raises(InventoryError) as exc:
            svc._item_base_uom(6)
        assert exc.value.code == 'INV_COUNT_LINE_INVALID'
        # 租户 2 的调整单对租户 1 不可见 → 视为未关联差异调整单
        with pytest.raises(InventoryError) as exc:
            svc.correct(1, '盘点更正原因说明')
        assert exc.value.code == 'INV_COUNT_NO_ADJUSTMENT'

    with tenant_scope(2):
        svc = InventoryCountService(ds)
        assert svc._load_header(2)['count_no'] == 'CNT-T2'
        with pytest.raises(InventoryError) as exc:
            svc._load_header(1)
        assert exc.value.code == 'INV_COUNT_NOT_FOUND'
        assert svc._item_base_uom(6) == 4
        with pytest.raises(InventoryError) as exc:
            svc._item_base_uom(5)
        assert exc.value.code == 'INV_COUNT_LINE_INVALID'
        # 租户 2 可见自身调整单（已 reversed）→ 拒绝重复更正
        with pytest.raises(InventoryError) as exc:
            svc.correct(2, '盘点更正原因说明')
        assert exc.value.code == 'INV_COUNT_ALREADY_CORRECTED'


# ---------------------------------------------------------------------------
# B58 InventoryAdjustmentService
# ---------------------------------------------------------------------------

def test_inventory_adjustment_cross_tenant_isolated(tmp_path):
    from meta.core.inventory_errors import InventoryError
    from meta.services.inventory_adjustment_service import (
        InventoryAdjustmentService)

    ds = _ds(tmp_path, 'inventory_adjustment_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE inventory_adjustments (id INTEGER PRIMARY KEY, '
            'adjustment_no TEXT, status TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE inventory_counts (id INTEGER PRIMARY KEY, '
            'count_no TEXT, status TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE items (id INTEGER PRIMARY KEY, base_uom INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE inventory_transactions (id INTEGER PRIMARY KEY, '
            'source_event_key TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO inventory_adjustments (id, adjustment_no, status, "
            "tenant_id) VALUES (1, 'ADJ-T1', 'posted', 1), "
            "(2, 'ADJ-T2', 'posted', 2)")
        ds.execute(
            "INSERT INTO inventory_transactions (id, source_event_key, "
            "tenant_id) VALUES (1, 'reversal:ADJ-T1', 1), "
            "(2, 'reversal:ADJ-T2', 2)")
        ds.execute(
            'INSERT INTO items (id, base_uom, tenant_id) '
            'VALUES (5, 3, 1), (6, 4, 2)')
        ds.execute(
            "INSERT INTO inventory_counts (id, count_no, status, tenant_id) "
            "VALUES (7, 'CNT-T1', 'posted', 1), "
            "(8, 'CNT-T2', 'posted', 2)")

    with tenant_scope(1):
        svc = InventoryAdjustmentService(ds)
        assert svc._load(1)['adjustment_no'] == 'ADJ-T1'
        with pytest.raises(InventoryError) as exc:
            svc._load(2)
        assert exc.value.code == 'INV_ADJ_NOT_FOUND'
        assert svc._reversal_exists('ADJ-T1') is True
        assert svc._reversal_exists('ADJ-T2') is False
        assert svc._item_base_uom(5) == 3
        with pytest.raises(InventoryError) as exc:
            svc._item_base_uom(6)
        assert exc.value.code == 'INV_ADJ_LINE_INVALID'
        assert svc._original_event_key(
            {'adjustment_no': 'ADJ-X', 'source_count_id': 7}) == 'count:CNT-T1'
        assert svc._original_event_key(
            {'adjustment_no': 'ADJ-X', 'source_count_id': 8}
        ) == 'adjustment:ADJ-X'

    with tenant_scope(2):
        svc = InventoryAdjustmentService(ds)
        assert svc._load(2)['adjustment_no'] == 'ADJ-T2'
        with pytest.raises(InventoryError) as exc:
            svc._load(1)
        assert exc.value.code == 'INV_ADJ_NOT_FOUND'
        assert svc._reversal_exists('ADJ-T2') is True
        assert svc._reversal_exists('ADJ-T1') is False
        assert svc._item_base_uom(6) == 4
        with pytest.raises(InventoryError) as exc:
            svc._item_base_uom(5)
        assert exc.value.code == 'INV_ADJ_LINE_INVALID'
        assert svc._original_event_key(
            {'adjustment_no': 'ADJ-X', 'source_count_id': 8}) == 'count:CNT-T2'
        assert svc._original_event_key(
            {'adjustment_no': 'ADJ-X', 'source_count_id': 7}
        ) == 'adjustment:ADJ-X'


# ---------------------------------------------------------------------------
# B59 LaborService
# ---------------------------------------------------------------------------

def test_labor_service_cross_tenant_isolated(tmp_path):
    from meta.services.labor_service import LaborService

    ds = _ds(tmp_path, 'labor_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE resources (id INTEGER PRIMARY KEY, code TEXT, '
            'name TEXT, is_active INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE project_tasks (id INTEGER PRIMARY KEY, '
            'project_id INTEGER, task_no TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE time_entries (id INTEGER PRIMARY KEY, '
            'origin_key TEXT, work_date TEXT, minutes INTEGER, '
            'resource_id INTEGER, project_task_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'INSERT INTO resources (id, code, name, is_active, tenant_id) '
            "VALUES (1, 'R1', 'Res1', 1, 1), (2, 'R2', 'Res2', 1, 2)")
        ds.execute(
            'INSERT INTO project_tasks (id, project_id, task_no, tenant_id) '
            "VALUES (11, 100, 'T1', 1), (12, 200, 'T2', 2)")
        ds.execute(
            'INSERT INTO time_entries (id, origin_key, work_date, minutes, '
            'resource_id, project_task_id, tenant_id) VALUES '
            "(1, 'erp:wo:1:1', '2026-12-16', 30, 1, 11, 1), "
            "(2, 'erp:wo:2:1', '2026-12-16', 45, 2, 12, 2)")

    res_sql = 'SELECT id, code, name, is_active FROM resources WHERE id = ?'
    task_sql = 'SELECT id, project_id, task_no FROM project_tasks WHERE id = ?'

    with tenant_scope(1):
        svc = LaborService(ds)
        assert svc._load_one(1, res_sql)['code'] == 'R1'
        assert svc._load_one(2, res_sql) is None
        assert svc._load_one(11, task_sql)['task_no'] == 'T1'
        assert svc._load_one(12, task_sql) is None
        assert svc._find_by_origin_key('erp:wo:1:1')['id'] == 1
        assert svc._find_by_origin_key('erp:wo:2:1') is None
        new_id = svc._insert('time_entries', {
            'origin_key': 'erp:wo:9:1', 'work_date': '2026-12-16',
            'minutes': 30, 'resource_id': 1, 'project_task_id': 11})
        assert new_id
        rows = ds.query('SELECT tenant_id FROM time_entries WHERE id = ?',
                        [new_id])
        assert int(rows[0]['tenant_id']) == 1

    with tenant_scope(2):
        svc = LaborService(ds)
        assert svc._load_one(2, res_sql)['code'] == 'R2'
        assert svc._load_one(1, res_sql) is None
        assert svc._load_one(12, task_sql)['task_no'] == 'T2'
        assert svc._load_one(11, task_sql) is None
        assert svc._find_by_origin_key('erp:wo:2:1')['id'] == 2
        assert svc._find_by_origin_key('erp:wo:1:1') is None
        new_id = svc._insert('time_entries', {
            'origin_key': 'erp:wo:9:2', 'work_date': '2026-12-16',
            'minutes': 45, 'resource_id': 2, 'project_task_id': 12})
        assert new_id
        rows = ds.query('SELECT tenant_id FROM time_entries WHERE id = ?',
                        [new_id])
        assert int(rows[0]['tenant_id']) == 2


# ---------------------------------------------------------------------------
# B60 project_task_guard
# ---------------------------------------------------------------------------

def test_project_task_guard_cross_tenant_isolated(tmp_path):
    from meta.services import project_task_guard as guard

    ds = _ds(tmp_path, 'project_task_guard_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE projects (id INTEGER PRIMARY KEY, '
            'design_mode TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE project_tasks (id INTEGER PRIMARY KEY, '
            'project_id INTEGER, task_type TEXT, status TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE work_orders (id INTEGER PRIMARY KEY, '
            'project_task_id INTEGER, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE inventory_transactions (id INTEGER PRIMARY KEY, '
            'project_task_id INTEGER, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE receipt_lines (id INTEGER PRIMARY KEY, '
            'project_task_id INTEGER, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'INSERT INTO projects (id, design_mode, tenant_id) VALUES '
            "(10, 'engineered', 1), (20, 'engineered', 2)")
        ds.execute(
            'INSERT INTO project_tasks (id, project_id, task_type, status, '
            'tenant_id) VALUES '
            "(1, 10, 'activity', 'planned', 1), "
            "(3, 10, 'activity', 'planned', 1), "
            "(2, 20, 'activity', 'planned', 2), "
            "(4, 20, 'activity', 'planned', 2)")
        ds.execute(
            'INSERT INTO work_orders (id, project_task_id, tenant_id) '
            'VALUES (100, 1, 1), (200, 2, 2)')
        ds.execute(
            'INSERT INTO inventory_transactions (id, project_task_id, '
            'tenant_id) VALUES (1, 1, 1), (2, 2, 2)')
        ds.execute(
            'INSERT INTO receipt_lines (id, project_task_id, tenant_id) '
            'VALUES (1, 1, 1), (2, 2, 2)')

    with tenant_scope(1):
        assert guard.load_task(ds, 1)['id'] == 1
        assert guard.load_task(ds, 2) is None
        assert guard.assert_task_scope(ds, 10, 1)['id'] == 1
        with pytest.raises(guard.ProjectTaskGuardError) as exc:
            guard.assert_task_scope(ds, 10, 2)
        assert exc.value.rule == guard.RULE_PROJECT_MISMATCH
        with pytest.raises(guard.ProjectTaskGuardError) as exc:
            guard.assert_engineered_task_required(ds, 10, None)
        assert exc.value.rule == guard.RULE_TASK_REQUIRED
        # 租户 2 的项目对租户 1 不可见 → 不触发任务必填
        guard.assert_engineered_task_required(ds, 20, None)
        assert guard.reference_counts(ds, 1) == {
            '工单': 1, '库存事务': 1, '收货行': 1}
        assert guard.reference_counts(ds, 2) == {
            '工单': 0, '库存事务': 0, '收货行': 0}
        with pytest.raises(guard.ProjectTaskGuardError) as exc:
            guard.assert_task_not_referenced(ds, 1)
        assert exc.value.rule == guard.RULE_TASK_REFERENCED
        guard.assert_task_not_referenced(ds, 2)

    with tenant_scope(2):
        assert guard.load_task(ds, 2)['id'] == 2
        assert guard.load_task(ds, 1) is None
        assert guard.assert_task_scope(ds, 20, 2)['id'] == 2
        with pytest.raises(guard.ProjectTaskGuardError) as exc:
            guard.assert_task_scope(ds, 20, 1)
        assert exc.value.rule == guard.RULE_PROJECT_MISMATCH
        with pytest.raises(guard.ProjectTaskGuardError) as exc:
            guard.assert_engineered_task_required(ds, 20, None)
        assert exc.value.rule == guard.RULE_TASK_REQUIRED
        guard.assert_engineered_task_required(ds, 10, None)
        assert guard.reference_counts(ds, 2) == {
            '工单': 1, '库存事务': 1, '收货行': 1}
        assert guard.reference_counts(ds, 1) == {
            '工单': 0, '库存事务': 0, '收货行': 0}
        with pytest.raises(guard.ProjectTaskGuardError) as exc:
            guard.assert_task_not_referenced(ds, 2)
        assert exc.value.rule == guard.RULE_TASK_REFERENCED
        guard.assert_task_not_referenced(ds, 1)


# ---------------------------------------------------------------------------
# B61 InventoryAgingService
# ---------------------------------------------------------------------------

def test_inventory_aging_cross_tenant_isolated(tmp_path):
    from meta.services.inventory_aging_service import InventoryAgingService

    ds = _ds(tmp_path, 'inventory_aging_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE inventory_balances (id INTEGER PRIMARY KEY, '
            'org_id INTEGER, location_id INTEGER, item_id INTEGER, '
            'batch_id INTEGER, stock_status TEXT, stock_segment_type TEXT, '
            'project_id INTEGER, project_task_id INTEGER, '
            'sales_order_line_id INTEGER, owner_party_id INTEGER, '
            'qty_on_hand REAL, first_received_date TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE inventory_transactions (id INTEGER PRIMARY KEY, '
            'org_id INTEGER, location_id INTEGER, item_id INTEGER, '
            'batch_id INTEGER, stock_status TEXT, stock_segment_type TEXT, '
            'project_id INTEGER, project_task_id INTEGER, '
            'sales_order_line_id INTEGER, owner_party_id INTEGER, '
            'direction TEXT, base_qty REAL, transaction_date TEXT, '
            'reversal_of_transaction_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        key = "1, 0, 1, 0, 'unrestricted', 'owned', 0, 0, 0, 0"
        ds.execute(
            'INSERT INTO inventory_balances (id, org_id, location_id, '
            'item_id, batch_id, stock_status, stock_segment_type, '
            'project_id, project_task_id, sales_order_line_id, '
            'owner_party_id, qty_on_hand, first_received_date, tenant_id) '
            'VALUES (1, %s, 10.0, \'2026-01-01\', 1), '
            '(2, %s, 7.0, \'2026-01-02\', 2)' % (key, key))
        ds.execute(
            'INSERT INTO inventory_transactions (id, org_id, location_id, '
            'item_id, batch_id, stock_status, stock_segment_type, '
            'project_id, project_task_id, sales_order_line_id, '
            'owner_party_id, direction, base_qty, transaction_date, '
            'reversal_of_transaction_id, tenant_id) '
            "VALUES (1, %s, 'in', 10.0, '2026-01-01', NULL, 1), "
            "(2, %s, 'in', 7.0, '2026-01-02', NULL, 2)" % (key, key))

    detail_args = {
        'org_id': 1, 'location_id': 0, 'item_id': 1, 'batch_id': 0,
        'stock_status': 'unrestricted', 'stock_segment_type': 'owned',
        'project_id': 0, 'project_task_id': 0,
        'sales_order_line_id': 0, 'owner_party_id': 0,
        'as_of': '2026-12-16',
    }

    with tenant_scope(1):
        svc = InventoryAgingService(ds)
        rep = svc.report(org_id=1, as_of='2026-12-16')
        assert rep['total_qty'] == 10.0
        assert len(rep['rows']) == 1
        detail = svc.detail(**detail_args)
        assert detail['qty_on_hand'] == 10.0
        assert detail['layers_total'] == 10.0
        assert detail['reconciled'] is True
        assert [layer['layer_qty'] for layer in detail['layers']] == [10.0]

    with tenant_scope(2):
        svc = InventoryAgingService(ds)
        rep = svc.report(org_id=1, as_of='2026-12-16')
        assert rep['total_qty'] == 7.0
        assert len(rep['rows']) == 1
        detail = svc.detail(**detail_args)
        assert detail['qty_on_hand'] == 7.0
        assert detail['layers_total'] == 7.0
        assert detail['reconciled'] is True
        assert [layer['layer_qty'] for layer in detail['layers']] == [7.0]


# ---------------------------------------------------------------------------
# B62 AssetTaskService
# ---------------------------------------------------------------------------

def test_asset_task_service_cross_tenant_isolated(tmp_path):
    from meta.core.inventory_errors import InventoryError
    from meta.services.asset_task_service import AssetTaskService

    ds = _ds(tmp_path, 'asset_task_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE tasks (id INTEGER PRIMARY KEY, status TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE asset_tasks (id INTEGER PRIMARY KEY, '
            'task_id INTEGER, equipment_id INTEGER, asset_action TEXT, '
            'to_location_id INTEGER, to_custodian TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE equipment (id INTEGER PRIMARY KEY, '
            'location_id INTEGER, lifecycle_status TEXT, '
            'retirement_date TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE task_events (id INTEGER PRIMARY KEY, '
            'task_id INTEGER, event_type TEXT, from_status TEXT, '
            'to_status TEXT, actor TEXT, payload TEXT, doc_ref TEXT, '
            'occurred_at TEXT, created_at TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE task_exceptions (id INTEGER PRIMARY KEY, '
            'task_id INTEGER, status TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'INSERT INTO tasks (id, status, tenant_id) VALUES '
            "(1, 'ready', 1), (2, 'ready', 2)")
        ds.execute(
            'INSERT INTO asset_tasks (id, task_id, equipment_id, '
            'asset_action, to_location_id, to_custodian, tenant_id) VALUES '
            "(1, 1, 11, 'move', 5, NULL, 1), "
            "(2, 2, 12, 'move', 6, NULL, 2)")
        ds.execute(
            'INSERT INTO equipment (id, location_id, lifecycle_status, '
            'tenant_id) VALUES (11, 1, \'ACTIVE\', 1), '
            "(12, 2, 'ACTIVE', 2)")
        ds.execute(
            "INSERT INTO task_events (id, task_id, event_type, doc_ref, "
            "tenant_id) VALUES (1, 1, 'asset_confirm', 'tok-1', 1), "
            "(2, 2, 'asset_confirm', 'tok-2', 2)")
        ds.execute(
            'INSERT INTO task_exceptions (id, task_id, status, tenant_id) '
            "VALUES (1, 1, 'open', 1), (2, 2, 'open', 2)")

    with tenant_scope(1):
        svc = AssetTaskService(ds)
        assert svc._load_task(1)['id'] == 1
        with pytest.raises(InventoryError) as exc:
            svc._load_task(2)
        assert exc.value.code == 'TASK_NOT_FOUND'
        assert svc._load_asset(1)['equipment_id'] == 11
        assert svc._load_asset(2) is None
        assert svc._load_equipment(11)['id'] == 11
        assert svc._load_equipment(12) is None
        assert svc._event_posted(1, 'tok-1') is True
        assert svc._event_posted(2, 'tok-2') is False
        assert svc._open_exception_count(1) == 1
        assert svc._open_exception_count(2) == 0
        asset = svc._load_asset(1)
        svc._apply_asset(asset, 'u1')
        svc._write_event(1, 'ready', 'tok-new-1', asset, 'u1')
        rows = ds.query('SELECT location_id FROM equipment WHERE id = 11', [])
        assert int(rows[0]['location_id']) == 5
        rows = ds.query(
            "SELECT tenant_id FROM task_events WHERE doc_ref = 'tok-new-1'", [])
        assert int(rows[0]['tenant_id']) == 1

    with tenant_scope(2):
        svc = AssetTaskService(ds)
        assert svc._load_task(2)['id'] == 2
        with pytest.raises(InventoryError) as exc:
            svc._load_task(1)
        assert exc.value.code == 'TASK_NOT_FOUND'
        assert svc._load_asset(2)['equipment_id'] == 12
        assert svc._load_asset(1) is None
        assert svc._load_equipment(12)['id'] == 12
        assert svc._load_equipment(11) is None
        assert svc._event_posted(2, 'tok-2') is True
        assert svc._event_posted(1, 'tok-1') is False
        assert svc._open_exception_count(2) == 1
        assert svc._open_exception_count(1) == 0
        asset = svc._load_asset(2)
        svc._apply_asset(asset, 'u2')
        svc._write_event(2, 'ready', 'tok-new-2', asset, 'u2')
        rows = ds.query('SELECT location_id FROM equipment WHERE id = 12', [])
        assert int(rows[0]['location_id']) == 6
        rows = ds.query(
            "SELECT tenant_id FROM task_events WHERE doc_ref = 'tok-new-2'", [])
        assert int(rows[0]['tenant_id']) == 2


# ---------------------------------------------------------------------------
# B63 TerritoryGuardService
# ---------------------------------------------------------------------------

def test_territory_guard_cross_tenant_isolated(tmp_path):
    from meta.services.territory_guard_service import (
        TerritoryGuardError, TerritoryGuardService)

    ds = _ds(tmp_path, 'territory_guard_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE territories (id INTEGER PRIMARY KEY, '
            'parent_id INTEGER, level INTEGER, status TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO territories (id, parent_id, level, status, tenant_id) "
            "VALUES (1, NULL, 1, 'active', 1), "
            "(2, 1, 2, 'active', 1), "
            "(3, 2, 3, 'active', 1), "
            "(4, NULL, 1, 'inactive', 1), "
            "(11, NULL, 1, 'active', 2), "
            "(12, 11, 2, 'active', 2), "
            "(13, NULL, 1, 'inactive', 2)")

    with tenant_scope(1):
        svc = TerritoryGuardService(ds)
        # 租户 1 节点 2 → 1 的祖先链深度为 3；租户 2 的节点 12 不可见 → 视为根
        assert svc.validate_territory_write({'parent_id': 2}) == 3
        assert svc.validate_territory_write({'parent_id': 12}) == 2
        assert svc.plan_descendant_levels(1, 2) == [(2, 3), (3, 4)]
        assert svc.plan_descendant_levels(11, 1) == []
        svc.apply_levels([(2, 5)])
        rows = ds.query('SELECT level FROM territories WHERE id = 2', [])
        assert int(rows[0]['level']) == 5
        svc.validate_assignment_write({'territory_id': 1})
        with pytest.raises(TerritoryGuardError) as exc:
            svc.validate_assignment_write({'territory_id': 4})
        assert exc.value.rule == 'territory_inactive'
        # 租户 2 的停用区域对租户 1 不可见 → fail-open
        svc.validate_assignment_write({'territory_id': 13})
        # 尝试改租户 2 的行，守卫应拦截（影响 0 行）
        svc.apply_levels([(12, 9)])
        rows = ds.query('SELECT level FROM territories WHERE id = 12', [])
        assert int(rows[0]['level']) == 2

    with tenant_scope(2):
        svc = TerritoryGuardService(ds)
        assert svc.validate_territory_write({'parent_id': 12}) == 3
        assert svc.validate_territory_write({'parent_id': 2}) == 2
        assert svc.plan_descendant_levels(11, 2) == [(12, 3)]
        assert svc.plan_descendant_levels(1, 1) == []
        svc.apply_levels([(12, 4)])
        rows = ds.query('SELECT level FROM territories WHERE id = 12', [])
        assert int(rows[0]['level']) == 4
        svc.validate_assignment_write({'territory_id': 11})
        with pytest.raises(TerritoryGuardError) as exc:
            svc.validate_assignment_write({'territory_id': 13})
        assert exc.value.rule == 'territory_inactive'
        svc.validate_assignment_write({'territory_id': 4})


# ---------------------------------------------------------------------------
# B64 FulfillmentOrderService
# ---------------------------------------------------------------------------

def test_fulfillment_order_service_cross_tenant_isolated(tmp_path):
    from datetime import datetime
    from meta.services.fulfillment_order_service import (
        FulfillmentOrderError, FulfillmentOrderService)

    prefix = 'FO-%s-' % datetime.now().strftime('%Y%m')
    ds = _ds(tmp_path, 'fulfillment_order_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE sales_orders (id INTEGER PRIMARY KEY, '
            'customer_account_id INTEGER, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE customer_accounts (id INTEGER PRIMARY KEY, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE fulfillment_orders (id INTEGER PRIMARY KEY, '
            'fulfillment_no TEXT, order_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'INSERT INTO sales_orders (id, customer_account_id, tenant_id) '
            'VALUES (1, 100, 1), (2, 200, 2)')
        ds.execute(
            'INSERT INTO customer_accounts (id, tenant_id) '
            'VALUES (100, 1), (200, 2)')
        ds.execute(
            'INSERT INTO fulfillment_orders (id, fulfillment_no, order_id, '
            'tenant_id) VALUES (1, ?, 1, 1), (2, ?, 2, 2)',
            [prefix + '002', prefix + '005'])

    with tenant_scope(1):
        svc = FulfillmentOrderService(ds)
        assert svc._require_order(1)['customer_account_id'] == 100
        with pytest.raises(FulfillmentOrderError) as exc:
            svc._require_order(2)
        assert exc.value.rule == 'FO_ORDER_NOT_FOUND'
        svc._require_customer(100)
        with pytest.raises(FulfillmentOrderError) as exc:
            svc._require_customer(200)
        assert exc.value.rule == 'FO_CUSTOMER_NOT_FOUND'
        assert svc._next_fulfillment_no() == prefix + '003'
        new_id = svc._insert('fulfillment_orders', {
            'fulfillment_no': prefix + '003', 'order_id': 1})
        rows = ds.query(
            'SELECT tenant_id FROM fulfillment_orders WHERE id = ?', [new_id])
        assert int(rows[0]['tenant_id']) == 1

    with tenant_scope(2):
        svc = FulfillmentOrderService(ds)
        assert svc._require_order(2)['customer_account_id'] == 200
        with pytest.raises(FulfillmentOrderError) as exc:
            svc._require_order(1)
        assert exc.value.rule == 'FO_ORDER_NOT_FOUND'
        svc._require_customer(200)
        with pytest.raises(FulfillmentOrderError) as exc:
            svc._require_customer(100)
        assert exc.value.rule == 'FO_CUSTOMER_NOT_FOUND'
        assert svc._next_fulfillment_no() == prefix + '006'
        new_id = svc._insert('fulfillment_orders', {
            'fulfillment_no': prefix + '006', 'order_id': 2})
        rows = ds.query(
            'SELECT tenant_id FROM fulfillment_orders WHERE id = ?', [new_id])
        assert int(rows[0]['tenant_id']) == 2


# ---------------------------------------------------------------------------
# B65 SalesQuotationAmountService
# ---------------------------------------------------------------------------

def test_sales_quotation_amount_cross_tenant_isolated(tmp_path):
    from meta.services.sales_quotation_amount_service import (
        SalesQuotationAmountService)

    ds = _ds(tmp_path, 'sales_quotation_amount_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE sales_quotations (id INTEGER PRIMARY KEY, '
            'document_type_id INTEGER, quote_date TEXT, currency_id INTEGER, '
            'net_amount REAL, tax_amount REAL, gross_amount REAL, '
            'updated_at TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE sales_quotation_lines (id INTEGER PRIMARY KEY, '
            'quote_id INTEGER, net_amount REAL, tax_base_amount REAL, '
            'tax_rate_percent REAL, tax_amount REAL, gross_amount REAL, '
            'discount_amount REAL, updated_at TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO sales_quotations (id, document_type_id, quote_date, "
            "currency_id, tenant_id) VALUES (1, 10, '2026-01-01', 1, 1), "
            "(2, 20, '2026-01-02', 2, 2)")
        ds.execute(
            'INSERT INTO sales_quotation_lines (id, quote_id, tenant_id) '
            'VALUES (11, 1, 1), (12, 2, 2)')

    line_values = {
        'net_amount': 100, 'tax_base_amount': 100, 'tax_rate_percent': 13,
        'tax_amount': 13, 'gross_amount': 113, 'discount_amount': 0,
    }
    order_values = {'net_amount': 100, 'tax_amount': 13, 'gross_amount': 113}

    with tenant_scope(1):
        svc = SalesQuotationAmountService(ds)
        order = svc._load_order(1)
        assert order['id'] == 1 and order['order_date'] == '2026-01-01'
        assert svc._load_order(2) is None
        svc._write_line(11, line_values)
        svc._write_line(12, dict(line_values, net_amount=999))
        row = ds.query(
            'SELECT net_amount FROM sales_quotation_lines WHERE id = 11', [])[0]
        assert float(row['net_amount']) == 100.0
        row = ds.query(
            'SELECT net_amount FROM sales_quotation_lines WHERE id = 12', [])[0]
        assert row['net_amount'] is None
        svc._write_order(1, order_values)
        svc._write_order(2, dict(order_values, net_amount=999))
        row = ds.query(
            'SELECT net_amount FROM sales_quotations WHERE id = 1', [])[0]
        assert float(row['net_amount']) == 100.0
        row = ds.query(
            'SELECT net_amount FROM sales_quotations WHERE id = 2', [])[0]
        assert row['net_amount'] is None

    with tenant_scope(2):
        svc = SalesQuotationAmountService(ds)
        assert svc._load_order(2)['id'] == 2
        assert svc._load_order(1) is None
        svc._write_line(12, dict(line_values, net_amount=200))
        svc._write_order(2, dict(order_values, net_amount=200))
        row = ds.query(
            'SELECT net_amount FROM sales_quotation_lines WHERE id = 12', [])[0]
        assert float(row['net_amount']) == 200.0
        row = ds.query(
            'SELECT net_amount FROM sales_quotations WHERE id = 2', [])[0]
        assert float(row['net_amount']) == 200.0


# ---------------------------------------------------------------------------
# B66 SalesQuotationPricingService
# ---------------------------------------------------------------------------

def test_sales_quotation_pricing_cross_tenant_isolated(tmp_path):
    from meta.services.sales_quotation_pricing_service import (
        SalesQuotationPricingService)

    ds = _ds(tmp_path, 'sales_quotation_pricing_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE configurations (id INTEGER PRIMARY KEY, '
            'model_item_id INTEGER, structure_id INTEGER, revision TEXT, '
            'config_hash TEXT, source_level TEXT, match_policy_used TEXT, '
            'solved_at TEXT, frozen_at TEXT, status TEXT, context_json TEXT, '
            'validation_result_json TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE sales_quotations (id INTEGER PRIMARY KEY, '
            'status TEXT, document_type_id INTEGER, quote_date TEXT, '
            'price_date TEXT, currency_id INTEGER, sales_org_id INTEGER, '
            'customer_account_id INTEGER, price_list_id INTEGER, '
            'pricing_procedure_id INTEGER, exchange_rate REAL, '
            'exchange_rate_type TEXT, exchange_rate_date TEXT, '
            'pricing_status TEXT, updated_at TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE sales_quotation_lines (id INTEGER PRIMARY KEY, '
            'quote_id INTEGER, line_no INTEGER, item_id INTEGER, qty REAL, '
            'unit_price REAL, price_source TEXT, line_type_id INTEGER, '
            'configuration_id INTEGER, discount_percent REAL, status TEXT, '
            'price_snapshot TEXT, config_snapshot TEXT, '
            'config_snapshot_version TEXT, updated_at TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'INSERT INTO configurations (id, model_item_id, structure_id, '
            'revision, status, context_json, tenant_id) VALUES '
            "(1, 11, 21, 'A', 'frozen', '{\"source\": \"bom\"}', 1), "
            "(2, 12, 22, 'B', 'frozen', '{\"source\": \"bom\"}', 2)")
        ds.execute(
            'INSERT INTO sales_quotations (id, status, document_type_id, '
            'quote_date, currency_id, tenant_id) VALUES '
            "(1, 'open', 10, '2026-01-01', 1, 1), "
            "(2, 'open', 20, '2026-01-02', 2, 2)")
        ds.execute(
            'INSERT INTO sales_quotation_lines (id, quote_id, tenant_id) '
            'VALUES (11, 1, 1), (12, 2, 2)')

    with tenant_scope(1):
        svc = SalesQuotationPricingService(ds)
        snapshot = svc._build_config_snapshot(1)
        assert snapshot['configuration_id'] == 1
        assert snapshot['source'] == 'bom'
        assert svc._build_config_snapshot(2) is None
        assert svc._load_order(1)['id'] == 1
        assert svc._load_order(2) is None
        svc._write_line(11, {
            'unit_price': 10, 'price_source': 'manual',
            'config_snapshot': {'k': 1}, 'config_snapshot_version': 'v1'})
        svc._write_line(12, {'unit_price': 999, 'price_source': 'manual'})
        svc._write_order(1, {'pricing_status': 'determined'})
        svc._write_order(2, {'pricing_status': 'manual'})
        row = ds.query(
            'SELECT unit_price, config_snapshot_version '
            'FROM sales_quotation_lines WHERE id = 11', [])[0]
        assert float(row['unit_price']) == 10.0
        assert row['config_snapshot_version'] == 'v1'
        row = ds.query(
            'SELECT unit_price FROM sales_quotation_lines WHERE id = 12', [])[0]
        assert row['unit_price'] is None
        row = ds.query(
            'SELECT pricing_status FROM sales_quotations WHERE id = 1', [])[0]
        assert row['pricing_status'] == 'determined'
        row = ds.query(
            'SELECT pricing_status FROM sales_quotations WHERE id = 2', [])[0]
        assert row['pricing_status'] is None

    with tenant_scope(2):
        svc = SalesQuotationPricingService(ds)
        assert svc._build_config_snapshot(2)['configuration_id'] == 2
        assert svc._build_config_snapshot(1) is None
        assert svc._load_order(2)['id'] == 2
        assert svc._load_order(1) is None
        svc._write_line(12, {'unit_price': 20, 'price_source': 'manual'})
        svc._write_order(2, {'pricing_status': 'manual'})
        row = ds.query(
            'SELECT unit_price FROM sales_quotation_lines WHERE id = 12', [])[0]
        assert float(row['unit_price']) == 20.0
        row = ds.query(
            'SELECT pricing_status FROM sales_quotations WHERE id = 2', [])[0]
        assert row['pricing_status'] == 'manual'


# ---------------------------------------------------------------------------
# B67 LaborCostingService
# ---------------------------------------------------------------------------

def test_labor_costing_cross_tenant_isolated(tmp_path):
    from meta.services.labor_costing_service import LaborCostingService

    ds = _ds(tmp_path, 'labor_costing_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE resources (id INTEGER PRIMARY KEY, '
            'resource_role TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE rate_cards (id INTEGER PRIMARY KEY, status TEXT, '
            'valid_from TEXT, valid_to TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE rate_card_lines (id INTEGER PRIMARY KEY, '
            'rate_card_id INTEGER, rate_unit TEXT, job_role TEXT, '
            'skill_level TEXT, rate_amount REAL, ot_multiplier REAL, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO resources (id, resource_role, tenant_id) VALUES "
            "(1, 'tech', 1), (2, 'tech', 2)")
        ds.execute(
            "INSERT INTO rate_cards (id, status, valid_from, tenant_id) VALUES "
            "(1, 'active', '2026-01-01', 1), (2, 'active', '2026-01-01', 2)")
        ds.execute(
            "INSERT INTO rate_card_lines (id, rate_card_id, rate_unit, "
            "job_role, rate_amount, ot_multiplier, tenant_id) VALUES "
            "(1, 1, 'hour', 'tech', 100, 1.5, 1), "
            "(2, 2, 'hour', 'tech', 200, 1.5, 2)")

    with tenant_scope(1):
        svc = LaborCostingService(ds)
        priced = svc.price(
            {'resource_id': 1, 'minutes': 60, 'work_date': '2026-01-01'})
        assert priced['rate_id'] == 1
        assert priced['cost_amount'] == 100.0
        assert svc.price(
            {'resource_id': 2, 'minutes': 60, 'work_date': '2026-01-01'}) is None
        assert svc.price(
            {'rate_id': 2, 'minutes': 60, 'work_date': '2026-01-01'}) is None

    with tenant_scope(2):
        svc = LaborCostingService(ds)
        priced = svc.price(
            {'resource_id': 2, 'minutes': 60, 'work_date': '2026-01-01'})
        assert priced['rate_id'] == 2
        assert priced['cost_amount'] == 200.0
        assert svc.price(
            {'resource_id': 1, 'minutes': 60, 'work_date': '2026-01-01'}) is None
        assert svc.price(
            {'rate_id': 1, 'minutes': 60, 'work_date': '2026-01-01'}) is None


# ---------------------------------------------------------------------------
# B68 InventoryIssueFromAllocationService
# ---------------------------------------------------------------------------

def test_inventory_issue_from_allocation_cross_tenant_isolated(tmp_path):
    from meta.services.inventory_issue_from_allocation import (
        InventoryIssueFromAllocationService)
    from meta.services.inventory_issue_service import (
        DEFAULT_HEADER_TYPE_CODE, HEADER_SCOPE_BO, InventoryIssueError)

    ds = _ds(tmp_path, 'inventory_issue_from_allocation_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE demand_allocations (id INTEGER PRIMARY KEY, '
            'demand_bo TEXT, demand_line_id INTEGER, demand_id INTEGER, '
            'status TEXT, target_bo TEXT, target_id INTEGER, qty REAL, '
            'charge_basis TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE requisition_lines (id INTEGER PRIMARY KEY, '
            'qty REAL, resolved_source_org_id INTEGER, '
            'requested_source_org_id INTEGER, deliver_to_location_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE type_definitions (id INTEGER PRIMARY KEY, '
            'code TEXT, scope_bo TEXT, level TEXT, status TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO demand_allocations (id, demand_bo, demand_line_id, "
            "demand_id, status, qty, charge_basis, tenant_id) VALUES "
            "(1, 'requisition', 10, 100, 'active', 2, 'inventory', 1), "
            "(2, 'requisition', 20, 200, 'active', 3, 'inventory', 2)")
        ds.execute(
            'INSERT INTO requisition_lines (id, qty, resolved_source_org_id, '
            'tenant_id) VALUES (10, 5, 1, 1), (20, 6, 2, 2)')
        ds.execute(
            'INSERT INTO type_definitions (id, code, scope_bo, level, status, '
            'tenant_id) VALUES (1, ?, ?, ?, ?, 1), (2, ?, ?, ?, ?, 2)',
            [DEFAULT_HEADER_TYPE_CODE, HEADER_SCOPE_BO, 'header', 'active',
             DEFAULT_HEADER_TYPE_CODE, HEADER_SCOPE_BO, 'header', 'active'])

    with tenant_scope(1):
        svc = InventoryIssueFromAllocationService(ds)
        allocations = svc._load_allocations([1])
        assert [row['id'] for row in allocations] == [1]
        with pytest.raises(InventoryIssueError) as exc:
            svc._load_allocations([1, 2])
        assert exc.value.code == 'ISSUE_NOT_FOUND'
        lines = svc._load_requisition_lines(allocations)
        assert set(lines) == {10}
        assert svc._load_requisition_lines([{'demand_line_id': 20}]) == {}
        # CD-2：type_definitions 租户化，按租户解析出库类型
        assert svc._header_type(None)['id'] == 1

    with tenant_scope(2):
        svc = InventoryIssueFromAllocationService(ds)
        allocations = svc._load_allocations([2])
        assert [row['id'] for row in allocations] == [2]
        with pytest.raises(InventoryIssueError) as exc:
            svc._load_allocations([1, 2])
        assert exc.value.code == 'ISSUE_NOT_FOUND'
        lines = svc._load_requisition_lines(allocations)
        assert set(lines) == {20}
        assert svc._load_requisition_lines([{'demand_line_id': 10}]) == {}
        assert svc._header_type(None)['id'] == 2


# ---------------------------------------------------------------------------
# B69 DeliverySlotService
# ---------------------------------------------------------------------------

def test_delivery_slot_cross_tenant_isolated(tmp_path):
    from meta.services.delivery_slot_service import (
        DeliverySlotError, DeliverySlotService)

    ds = _ds(tmp_path, 'delivery_slot_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE delivery_slots (id INTEGER PRIMARY KEY, '
            'capacity INTEGER, reserved_qty INTEGER, cutoff_at TEXT, '
            'updated_at TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'INSERT INTO delivery_slots (id, capacity, reserved_qty, tenant_id) '
            'VALUES (1, 5, 0, 1), (2, 5, 0, 2)')

    at = '2026-01-01 08:00:00'
    with tenant_scope(1):
        svc = DeliverySlotService(ds)
        info = svc.available(1, 2, at)
        assert info['remaining'] == 5
        with pytest.raises(DeliverySlotError) as exc:
            svc.available(2, 1, at)
        assert exc.value.rule == 'DELIVERY_SLOT_NOT_FOUND'
        svc.reserve(1, 2, at)
        with pytest.raises(DeliverySlotError):
            svc.reserve(2, 1, at)
        svc.release(1, 1, at)
        row = ds.query(
            'SELECT reserved_qty FROM delivery_slots WHERE id = 1', [])[0]
        assert int(row['reserved_qty']) == 1
        row = ds.query(
            'SELECT reserved_qty FROM delivery_slots WHERE id = 2', [])[0]
        assert int(row['reserved_qty']) == 0

    with tenant_scope(2):
        svc = DeliverySlotService(ds)
        info = svc.available(2, 1, at)
        assert info['remaining'] == 5
        with pytest.raises(DeliverySlotError) as exc:
            svc.available(1, 1, at)
        assert exc.value.rule == 'DELIVERY_SLOT_NOT_FOUND'
        svc.reserve(2, 1, at)
        with pytest.raises(DeliverySlotError):
            svc.reserve(1, 1, at)
        row = ds.query(
            'SELECT reserved_qty FROM delivery_slots WHERE id = 1', [])[0]
        assert int(row['reserved_qty']) == 1
        row = ds.query(
            'SELECT reserved_qty FROM delivery_slots WHERE id = 2', [])[0]
        assert int(row['reserved_qty']) == 1


# ---------------------------------------------------------------------------
# B70 HuEventService
# ---------------------------------------------------------------------------

def test_hu_event_cross_tenant_isolated(tmp_path):
    from meta.services.hu_event_service import HuEventService

    ds = _ds(tmp_path, 'hu_event_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE hu_transactions (id INTEGER PRIMARY KEY, '
            'hu_id INTEGER, serial_id INTEGER, child_hu_id INTEGER, '
            'txn_type TEXT, from_hu_id INTEGER, to_hu_id INTEGER, '
            'from_location_id INTEGER, to_location_id INTEGER, '
            'doc_type TEXT, doc_id INTEGER, line_id INTEGER, '
            'txn_at TEXT, remark TEXT, created_at TEXT, event_key TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE handling_units (id INTEGER PRIMARY KEY, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')

    with tenant_scope(1):
        svc = HuEventService(ds)
        first = svc.append_event(hu_id=1, txn_type='seal',
                                 doc_type='shipment', doc_id=1)
        assert first['created'] is True
        again = svc.append_event(hu_id=1, txn_type='seal',
                                 doc_type='shipment', doc_id=1)
        assert again['created'] is False
        assert again['txn_id'] == first['txn_id']
        row = ds.query(
            'SELECT tenant_id FROM hu_transactions WHERE id = ?',
            [first['txn_id']])[0]
        assert int(row['tenant_id']) == 1

    with tenant_scope(2):
        svc = HuEventService(ds)
        other = svc.append_event(hu_id=1, txn_type='seal',
                                 doc_type='shipment', doc_id=1)
        assert other['created'] is True
        assert other['txn_id'] != first['txn_id']
        row = ds.query(
            'SELECT tenant_id FROM hu_transactions WHERE id = ?',
            [other['txn_id']])[0]
        assert int(row['tenant_id']) == 2
        total = ds.query(
            'SELECT COUNT(*) AS n FROM hu_transactions WHERE hu_id = 1', [])[0]
        assert int(total['n']) == 2


# ---------------------------------------------------------------------------
# B71 BatchWriteService
# ---------------------------------------------------------------------------

def test_batch_write_cross_tenant_isolated(tmp_path):
    from meta.services.batch_write_service import BatchWriteService

    ds = _ds(tmp_path, 'batch_write_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE batches (id INTEGER PRIMARY KEY, batch_no TEXT, '
            'item_id INTEGER, org_id INTEGER, status TEXT, quality_status TEXT, '
            'source TEXT, qty REAL, qty_uom_id INTEGER, produced_at TEXT, '
            'expiry_date TEXT, parent_batch_id INTEGER, potency_pct REAL, '
            'created_at TEXT, updated_at TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE items (id INTEGER PRIMARY KEY, base_uom INTEGER, '
            'shelf_life_days INTEGER, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO batches (id, batch_no, item_id, org_id, tenant_id) "
            "VALUES (1, 'B1', 1, 1, 1), (2, 'B2', 1, 1, 2)")
        ds.execute(
            'INSERT INTO items (id, base_uom, shelf_life_days, tenant_id) '
            'VALUES (1, 10, 30, 1), (2, 20, 60, 2)')

    with tenant_scope(1):
        svc = BatchWriteService(ds)
        assert svc.find(1, 1, 'B1')['id'] == 1
        assert svc.find(1, 1, 'B2') is None
        assert svc.resolve(1, 1, 'B2') is None
        assert svc.base_uom_id(1) == 10
        assert svc.base_uom_id(2) is None
        assert svc.shelf_life_days(1) == 30
        assert svc.shelf_life_days(2) is None

    with tenant_scope(2):
        svc = BatchWriteService(ds)
        assert svc.find(1, 1, 'B2')['id'] == 2
        assert svc.find(1, 1, 'B1') is None
        assert svc.resolve(1, 1, 'B1') is None
        assert svc.base_uom_id(2) == 20
        assert svc.base_uom_id(1) is None
        assert svc.shelf_life_days(2) == 60
        assert svc.shelf_life_days(1) is None


# ---------------------------------------------------------------------------
# B72 TaskDependencyService
# ---------------------------------------------------------------------------

def test_task_dependency_cross_tenant_isolated(tmp_path):
    from meta.core.inventory_errors import InventoryError
    from meta.services.task_dependency_service import TaskDependencyService

    ds = _ds(tmp_path, 'task_dependency_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE tasks (id INTEGER PRIMARY KEY, deps TEXT, '
            'status TEXT, updated_at TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE task_dependencies (id INTEGER PRIMARY KEY, '
            'predecessor_task_id INTEGER, successor_task_id INTEGER, '
            'dependency_type TEXT, lag_minutes INTEGER, created_at TEXT, '
            'updated_at TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO tasks (id, status, tenant_id) VALUES "
            "(1, 'done', 1), (2, 'open', 1), (3, 'open', 1), "
            "(11, 'done', 2), (12, 'open', 2)")
        ds.execute(
            "INSERT INTO task_dependencies (id, predecessor_task_id, "
            "successor_task_id, dependency_type, tenant_id) VALUES "
            "(1, 1, 2, 'FS', 1), (2, 11, 12, 'FS', 2)")

    with tenant_scope(1):
        svc = TaskDependencyService(ds)
        dedupe = svc.add(1, 2)
        assert dedupe == {'id': 1, 'dependency_type': 'FS', 'created': False}
        with pytest.raises(InventoryError) as exc:
            svc._require_task(11)
        assert exc.value.code == 'TASK_NOT_FOUND'
        with pytest.raises(InventoryError) as exc:
            svc.add(1, 12)
        assert exc.value.code == 'TASK_NOT_FOUND'
        assert svc.materialize_deps(2) == [
            {'task_id': '1', 'when': 'done'}]
        assert svc.can_start(2) is True
        assert svc.can_start(12) is False

    with tenant_scope(2):
        svc = TaskDependencyService(ds)
        dedupe = svc.add(11, 12)
        assert dedupe == {'id': 2, 'dependency_type': 'FS', 'created': False}
        with pytest.raises(InventoryError) as exc:
            svc._require_task(1)
        assert exc.value.code == 'TASK_NOT_FOUND'
        assert svc.materialize_deps(12) == [
            {'task_id': '11', 'when': 'done'}]
        assert svc.can_start(12) is True
        assert svc.can_start(2) is False


# ---------------------------------------------------------------------------
# B73 InternalIsoGuardInterceptor
# ---------------------------------------------------------------------------

def test_internal_iso_guard_interceptor_cross_tenant_isolated(tmp_path):
    from types import SimpleNamespace
    from meta.core.metadata_resolver import MetadataResolver
    from meta.services.internal_iso_guard_interceptor import (
        InternalIsoGuardInterceptor)

    sched_table = MetadataResolver.table_name(
        'purchase_order_schedule', 'purchase_order_schedules')
    po_line_table = MetadataResolver.table_name(
        'purchase_order_line', 'purchase_order_lines')
    so_line_table = MetadataResolver.table_name(
        'sales_order_line', 'sales_order_lines')

    ds = _ds(tmp_path, 'internal_iso_guard_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE %s (id INTEGER PRIMARY KEY, order_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)' % po_line_table)
        ds.execute(
            'CREATE TABLE %s (id INTEGER PRIMARY KEY, line_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)' % sched_table)
        ds.execute(
            'CREATE TABLE %s (id INTEGER PRIMARY KEY, order_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)' % so_line_table)
        ds.execute(
            'INSERT INTO %s (id, order_id, tenant_id) VALUES '
            '(1, 100, 1), (2, 300, 2)' % po_line_table)
        ds.execute(
            'INSERT INTO %s (id, line_id, tenant_id) VALUES '
            '(5, 1, 1), (6, 2, 2)' % sched_table)
        ds.execute(
            'INSERT INTO %s (id, order_id, tenant_id) VALUES '
            '(7, 200, 1), (8, 400, 2)' % so_line_table)

    service = SimpleNamespace(ds=ds)
    expected = InternalIsoGuardInterceptor._expected_pair
    with tenant_scope(1):
        assert expected(service, 'ap', {'order_line_id': 1}) == {
            'purchase_order_id': 100}
        assert expected(service, 'ap', {'schedule_id': 5}) == {
            'purchase_order_id': 100}
        assert expected(service, 'ap', {'order_line_id': 2}) is None
        assert expected(service, 'ap', {'schedule_id': 6}) is None
        assert expected(service, 'ar', {'order_line_id': 7}) == {
            'sales_order_id': 200}
        assert expected(service, 'ar', {'order_line_id': 8}) is None

    with tenant_scope(2):
        assert expected(service, 'ap', {'order_line_id': 2}) == {
            'purchase_order_id': 300}
        assert expected(service, 'ap', {'schedule_id': 6}) == {
            'purchase_order_id': 300}
        assert expected(service, 'ap', {'order_line_id': 1}) is None
        assert expected(service, 'ap', {'schedule_id': 5}) is None
        assert expected(service, 'ar', {'order_line_id': 8}) == {
            'sales_order_id': 400}
        assert expected(service, 'ar', {'order_line_id': 7}) is None


# ---------------------------------------------------------------------------
# B74 TaskGroupService
# ---------------------------------------------------------------------------

def test_task_group_cross_tenant_isolated(tmp_path):
    from meta.services.task_group_service import (
        GROUP_TABLE, TaskGroupError, TaskGroupService)

    ds = _ds(tmp_path, 'task_group_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE %s (id INTEGER PRIMARY KEY, group_no TEXT, '
            'group_type TEXT, status TEXT, org_id INTEGER, work_area_id INTEGER, '
            'executor_type TEXT, executor_assignee TEXT, '
            'executor_candidates TEXT, executor_resource_id INTEGER, '
            'released_at TEXT, closed_at TEXT, created_at TEXT, '
            'updated_at TEXT, updated_by TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)' % GROUP_TABLE)
        ds.execute(
            'CREATE TABLE tasks (id INTEGER PRIMARY KEY, group_id INTEGER, '
            'status TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE work_areas (id INTEGER PRIMARY KEY, '
            'warehouse_id INTEGER, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE locations (id INTEGER PRIMARY KEY, org_id INTEGER, '
            'location_type TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO %s (id, group_no, group_type, status, org_id, "
            "created_at, tenant_id) VALUES "
            "(1, 'G1', 'picking', 'draft', 1, '2026-01-01', 1), "
            "(2, 'G2', 'picking', 'draft', 2, '2026-01-01', 2)" % GROUP_TABLE)
        ds.execute(
            "INSERT INTO tasks (id, group_id, status, tenant_id) VALUES "
            "(101, 1, 'done', 1), (102, 1, 'open', 1), (201, 2, 'done', 2)")
        ds.execute(
            'INSERT INTO work_areas (id, warehouse_id, tenant_id) VALUES '
            '(1, 10, 1), (2, 20, 2)')
        ds.execute(
            "INSERT INTO locations (id, org_id, location_type, tenant_id) "
            "VALUES (10, 1, 'warehouse', 1), (20, 2, 'warehouse', 2)")

    with tenant_scope(1):
        svc = TaskGroupService(ds)
        with pytest.raises(TaskGroupError) as exc:
            svc.release(2)
        assert exc.value.code == 'TASK_GROUP_NOT_FOUND'
        result = svc.release(1, actor='u1')
        assert result['status'] == 'released'
        with pytest.raises(TaskGroupError) as exc:
            svc.assign(1, {'work_area_id': 2})
        assert exc.value.code == 'TASK_GROUP_WORK_AREA_CROSS_ORG'
        progress = svc.progress(1)
        assert progress['task_total'] == 2
        assert progress['task_done'] == 1
        row = ds.query(
            'SELECT status FROM %s WHERE id = 2' % GROUP_TABLE, [])[0]
        assert row['status'] == 'draft'

    with tenant_scope(2):
        svc = TaskGroupService(ds)
        with pytest.raises(TaskGroupError) as exc:
            svc.release(1)
        assert exc.value.code == 'TASK_GROUP_NOT_FOUND'
        result = svc.release(2, actor='u2')
        assert result['status'] == 'released'
        with pytest.raises(TaskGroupError) as exc:
            svc.assign(2, {'work_area_id': 1})
        assert exc.value.code == 'TASK_GROUP_WORK_AREA_CROSS_ORG'
        progress = svc.progress(2)
        assert progress['task_total'] == 1
        assert progress['task_done'] == 1


# ---------------------------------------------------------------------------
# B75 StockingTypePolicy
# ---------------------------------------------------------------------------

def test_stocking_type_policy_cross_tenant_isolated(tmp_path):
    from meta.core.stocking_type_policy import (
        location_stocking_type, policy_allowed, supports_stocking_type)

    ds = _ds(tmp_path, 'stocking_type_policy_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE locations (id INTEGER PRIMARY KEY, '
            'stocking_type TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        # 矩阵表 tenancy=shared（平台共用，无 tenant_id），仅库位主数据按租户隔离
        ds.execute(
            'CREATE TABLE stock_segment_stocking_policies (id INTEGER PRIMARY KEY, '
            'stocking_type TEXT, stock_segment_type TEXT, allowed INTEGER)')
        ds.execute(
            "INSERT INTO locations (id, stocking_type, tenant_id) VALUES "
            "(1, 'standard', 1), (2, 'qc_hold', 2)")
        ds.execute(
            "INSERT INTO stock_segment_stocking_policies "
            "(id, stocking_type, stock_segment_type, allowed) VALUES "
            "(1, 'standard', 'warehouse', 1)")

    with tenant_scope(1):
        assert supports_stocking_type(ds) is True
        assert location_stocking_type(ds, 1) == 'standard'
        assert location_stocking_type(ds, 2) is None
        assert policy_allowed(ds, 'standard', 'warehouse') is True

    with tenant_scope(2):
        assert location_stocking_type(ds, 2) == 'qc_hold'
        assert location_stocking_type(ds, 1) is None
        # 平台共享配置表：两租户看到同一口径（守卫放行）
        assert policy_allowed(ds, 'standard', 'warehouse') is True


# ---------------------------------------------------------------------------
# B76 WorkOrderExecutionService
# ---------------------------------------------------------------------------

def test_work_order_execution_cross_tenant_isolated(tmp_path):
    from meta.services.work_order_execution_service import (
        OPERATION_TABLE, PROJECT_TASK_TABLE, WORK_ORDER_TABLE, BridgeError,
        create_operation_tasks)

    ds = _ds(tmp_path, 'work_order_execution_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE %s (id INTEGER PRIMARY KEY, project_id INTEGER, '
            'source_demand_type TEXT, source_demand_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)' % WORK_ORDER_TABLE)
        ds.execute(
            'CREATE TABLE %s (id INTEGER PRIMARY KEY, project_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)' % PROJECT_TASK_TABLE)
        ds.execute(
            'CREATE TABLE %s (id INTEGER PRIMARY KEY, work_order_id INTEGER, '
            'operation_name TEXT, seq INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)' % OPERATION_TABLE)
        ds.execute(
            "INSERT INTO %s (id, project_id, source_demand_type, "
            "source_demand_id, tenant_id) VALUES "
            "(1, 100, 'project_task', 10, 1), "
            "(2, 200, 'project_task', 20, 2), "
            "(3, 100, 'project_task', 20, 1), "
            "(4, 100, 'project_task', 10, 1)" % WORK_ORDER_TABLE)
        ds.execute(
            'INSERT INTO %s (id, project_id, tenant_id) VALUES '
            '(10, 100, 1), (20, 200, 2)' % PROJECT_TASK_TABLE)
        ds.execute(
            "INSERT INTO %s (id, work_order_id, operation_name, seq, "
            "tenant_id) VALUES (1, 1, 'op1', 1, 1), "
            "(2, 2, 'op2', 1, 2), (4, 4, 'op4', 1, 2)" % OPERATION_TABLE)

    with tenant_scope(1):
        with pytest.raises(BridgeError) as exc:
            create_operation_tasks(ds, 2, created_by='u1')
        assert exc.value.rule == 'WORK_ORDER_NOT_FOUND'
        with pytest.raises(BridgeError) as exc:
            create_operation_tasks(ds, 3, created_by='u1')
        assert exc.value.rule == 'PROJECT_MISMATCH'
        with pytest.raises(BridgeError) as exc:
            create_operation_tasks(ds, 4, created_by='u1')
        assert exc.value.rule == 'OPERATION_NOT_FOUND'

    with tenant_scope(2):
        with pytest.raises(BridgeError) as exc:
            create_operation_tasks(ds, 1, created_by='u2')
        assert exc.value.rule == 'WORK_ORDER_NOT_FOUND'


# ---------------------------------------------------------------------------
# B77 FulfillmentQtyMaterializer
# ---------------------------------------------------------------------------

def test_fulfillment_qty_materializer_cross_tenant_isolated(tmp_path, monkeypatch):
    from meta.core import fulfillment_qty_materializer as fqm
    from meta.tests import test_db_support as _tds

    conn = _tds.new_compat_conn('fqm_tenant.db', tmp_path=tmp_path)
    conn.executescript(
        'CREATE TABLE fulfillment_orders (id INTEGER PRIMARY KEY, '
        'fulfillment_type TEXT, execution_channel TEXT, '
        'tenant_id INTEGER NOT NULL DEFAULT 1);'
        'CREATE TABLE fulfillment_order_lines (id INTEGER PRIMARY KEY, '
        'fulfillment_order_id INTEGER, order_line_id INTEGER, '
        'item_id INTEGER, qty_requested REAL DEFAULT 0, '
        'qty_allocated REAL DEFAULT 0, qty_shipped REAL DEFAULT 0, '
        'qty_fulfilled REAL DEFAULT 0, qty_cancelled REAL DEFAULT 0, '
        'status TEXT, picked_up_at TEXT, '
        'tenant_id INTEGER NOT NULL DEFAULT 1);'
        'CREATE TABLE delivery_lines (id INTEGER PRIMARY KEY, '
        'fulfillment_line_id INTEGER, shipped_qty REAL, arrived_qty REAL, '
        'rejected_qty REAL, status TEXT, '
        'tenant_id INTEGER NOT NULL DEFAULT 1);'
    )
    conn.execute(
        "INSERT INTO fulfillment_orders (id, fulfillment_type, "
        "execution_channel, tenant_id) VALUES "
        "(1, 'delivery', 'ship', 1), (2, 'delivery', 'ship', 2)")
    conn.execute(
        "INSERT INTO fulfillment_order_lines (id, fulfillment_order_id, "
        "order_line_id, qty_shipped, qty_fulfilled, tenant_id) VALUES "
        "(1, 1, 10, 0, 0, 1), (2, 2, 20, 0, 0, 2)")
    conn.execute(
        "INSERT INTO delivery_lines (id, fulfillment_line_id, shipped_qty, "
        "arrived_qty, rejected_qty, status, tenant_id) VALUES "
        "(1, 1, 5, 5, 0, 'shipped', 1), "
        "(2, 1, 100, 100, 0, 'shipped', 2), "
        "(3, 2, 100, 100, 0, 'shipped', 2), "
        "(4, 2, 999, 999, 0, 'shipped', 1)")
    conn.commit()

    with tenant_scope(1):
        fields = {item['field']: item['recomputed']
                  for item in fqm.recompute_line(conn, 1)['fields']}
        assert fields == {'qty_shipped': 5.0, 'qty_fulfilled': 5.0}
        with pytest.raises(fqm.FulfillmentQtyError) as exc:
            fqm.recompute_line(conn, 2)
        assert exc.value.code == fqm.ERR_LINE_MISSING

    with tenant_scope(2):
        fields = {item['field']: item['recomputed']
                  for item in fqm.recompute_line(conn, 2)['fields']}
        assert fields == {'qty_shipped': 100.0, 'qty_fulfilled': 100.0}
        with pytest.raises(fqm.FulfillmentQtyError) as exc:
            fqm.recompute_line(conn, 1)
        assert exc.value.code == fqm.ERR_LINE_MISSING

    # apply 模式回写只命中当前租户的履约行
    monkeypatch.setenv(fqm.ENV_MODE, fqm.MODE_APPLY)
    with tenant_scope(1):
        assert fqm.recompute_line(conn, 1, write=True)['written'] is True
    rows = {row[0]: row[1] for row in conn.execute(
        'SELECT id, qty_shipped FROM fulfillment_order_lines ORDER BY id')}
    assert rows[1] == 5.0
    assert rows[2] == 0.0


# ---------------------------------------------------------------------------
# B78 derived_rollup
# ---------------------------------------------------------------------------

def test_derived_rollup_cross_tenant_isolated(tmp_path):
    from meta.core.derived_rollup import RollupSpec, recompute, recompute_all

    ds = _ds(tmp_path, 'derived_rollup_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE fulfillment_orders (id INTEGER PRIMARY KEY, '
            'status TEXT, fulfillment_derived_at TEXT, updated_at TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE fulfillment_order_lines (id INTEGER PRIMARY KEY, '
            'fulfillment_order_id INTEGER, qty REAL, status TEXT, '
            'fulfillment_derived_at TEXT, updated_at TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO fulfillment_orders (id, status, tenant_id) VALUES "
            "(1, 'open', 1), (2, 'open', 2)")
        ds.execute(
            "INSERT INTO fulfillment_order_lines "
            "(id, fulfillment_order_id, qty, status, tenant_id) VALUES "
            "(11, 1, 2, 'pending', 1), (21, 2, 3, 'pending', 2)")

    def _derive_line(row):
        return 'done' if float(row.get('qty') or 0) >= 2 else 'open'

    def _derive_header(header, lines):
        states = [line['status'] for line in lines]
        done = bool(states) and all(state == 'done' for state in states)
        return {'status': 'closed' if done else 'open'}

    spec = RollupSpec(
        header_table='fulfillment_orders',
        line_table='fulfillment_order_lines',
        parent_field='fulfillment_order_id',
        status_field='status',
        line_status_field='status',
        derived_at_field='fulfillment_derived_at',
        line_derived_at_field='fulfillment_derived_at',
        derive_line=_derive_line,
        derive_header=_derive_header,
    )

    with tenant_scope(1):
        assert recompute(ds, spec, 2) is None
        assert recompute_all(ds, spec)['headers'] == 1
        assert recompute(ds, spec, 1) == {'status': 'closed'}
        line = ds.query(
            'SELECT status FROM fulfillment_order_lines WHERE id = 11')[0]
        assert line['status'] == 'done'

    with tenant_scope(2):
        assert ds.query(
            'SELECT status FROM fulfillment_orders WHERE id = 2')[0]['status'] == 'open'
        assert ds.query(
            'SELECT status FROM fulfillment_order_lines WHERE id = 21')[0]['status'] == 'pending'
        assert recompute(ds, spec, 1) is None
        assert recompute(ds, spec, 2) == {'status': 'closed'}
        line = ds.query(
            'SELECT status FROM fulfillment_order_lines WHERE id = 21')[0]
        assert line['status'] == 'done'


# ---------------------------------------------------------------------------
# B79 status_projection
# ---------------------------------------------------------------------------

def test_status_projection_cross_tenant_isolated(tmp_path):
    from meta.core.status_projection import recompute, register_reducer
    from meta.tests import test_db_support as _tds

    @register_reducer('b79_blocked_reducer')
    def _reduce(statuses):
        return 'blocked' if 'blocked' in statuses else 'clear'

    conn = _tds.new_compat_conn(
        'status_projection_tenant.db', tmp_path=tmp_path)
    conn.executescript(
        'CREATE TABLE work_order_operations (id INTEGER PRIMARY KEY, '
        'status TEXT, updated_at TEXT, tenant_id INTEGER NOT NULL DEFAULT 1);'
        'CREATE TABLE tasks (id INTEGER PRIMARY KEY, status TEXT, '
        'line_refs TEXT, tenant_id INTEGER NOT NULL DEFAULT 1);'
    )
    conn.execute(
        "INSERT INTO work_order_operations (id, status, tenant_id) VALUES "
        "(1, 'seed', 1), (2, 'seed', 2)")
    conn.execute(
        "INSERT INTO tasks (id, status, line_refs, tenant_id) VALUES "
        "(1, 'open', '[1]', 1), (2, 'blocked', '[1]', 2), "
        "(3, 'blocked', '[2]', 2)")

    kwargs = dict(
        parent_table='work_order_operations', parent_id_col='id',
        parent_status_col='status', child_table='tasks',
        child_status_col='status', child_link_col='line_refs',
        link_mode='json', reducer='b79_blocked_reducer',
        updated_at_col='updated_at')

    with tenant_scope(1):
        result = recompute(conn, parent_ids=[1, 2], **kwargs)
        assert result[1] == 'clear'
        # 租户 2 的子任务不参与租户 1 的归约
        assert result[2] == 'clear'
    rows = {row[0]: row[1] for row in conn.execute(
        'SELECT id, status FROM work_order_operations ORDER BY id')}
    assert rows[1] == 'clear'
    # 租户 1 的写回不命中租户 2 的父行
    assert rows[2] == 'seed'

    with tenant_scope(2):
        result = recompute(conn, parent_ids=[1, 2], **kwargs)
        assert result[1] == 'blocked'
        assert result[2] == 'blocked'
    rows = {row[0]: row[1] for row in conn.execute(
        'SELECT id, status FROM work_order_operations ORDER BY id')}
    # 租户 2 的写回不覆盖租户 1 的父行
    assert rows[1] == 'clear'
    assert rows[2] == 'blocked'


# ---------------------------------------------------------------------------
# B80 number_sequence_engine
# ---------------------------------------------------------------------------

def test_number_sequence_engine_cross_tenant_isolated(tmp_path):
    from meta.core.number_sequence_engine import NumberSequenceEngine

    ds = _ds(tmp_path, 'number_sequence_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE _sequences (sequence_name TEXT PRIMARY KEY, '
            'current_value INTEGER NOT NULL DEFAULT 0, '
            'last_reset_at TEXT DEFAULT NULL, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
    engine = NumberSequenceEngine(ds)
    config = {
        'code': 'SO_STD',
        'pattern': 'SO-{DATE:yyyymm}-{SEQ:6}',
        'scope_fields': None,
        'date_field': 'order_date',
        'start_value': 1,
        'on_exhaust': 'error',
    }
    dates = {'order_date': '2026-12-16'}

    with tenant_scope(1):
        assert engine.peek(config, {}, dates) == 'SO-202612-000001'
        assert engine.allocate(config, {}, dates) == 'SO-202612-000001'
        assert engine.peek(config, {}, dates) == 'SO-202612-000002'
        assert engine.allocate(config, {}, dates) == 'SO-202612-000002'

    with tenant_scope(2):
        # 租户 2 独立键前缀 + 独立序列，不受租户 1 推进影响
        assert engine.peek(config, {}, dates) == 'SO-202612-000001'
        assert engine.allocate(config, {}, dates) == 'SO-202612-000001'
        assert engine.peek(config, {}, dates) == 'SO-202612-000002'

    with tenant_scope(1):
        assert engine.allocate(config, {}, dates) == 'SO-202612-000003'

    rows = {
        row['sequence_name']: row['tenant_id']
        for row in ds.query('SELECT sequence_name, tenant_id FROM _sequences')
    }
    assert rows == {
        'SO_STD:default:202612': 1,
        't2:SO_STD:default:202612': 2,
    }


# ---------------------------------------------------------------------------
# B81 fulfillment_source_profile
# ---------------------------------------------------------------------------

def test_fulfillment_source_profile_cross_tenant_isolated(tmp_path):
    from meta.core import fulfillment_source_profile as fsp

    ds = _ds(tmp_path, 'fulfillment_source_profile_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE fulfillment_source_profiles ('
            'id INTEGER PRIMARY KEY, profile_key TEXT, enabled INTEGER, '
            'source_object_type TEXT, source_line_object_type TEXT, '
            'allowed_channels TEXT, default_direction TEXT, '
            'completion_basis TEXT, acceptance_source TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO fulfillment_source_profiles "
            "(id, profile_key, enabled, source_object_type, "
            "source_line_object_type, allowed_channels, default_direction, "
            "completion_basis, acceptance_source, tenant_id) VALUES "
            "(1, 't1_ship', 1, 'sales_order', 'sales_order_line', "
            "'[\"ship\"]', 'outbound', 'fulfilled_qty', 'none', 1), "
            "(2, 't2_ship', 1, 'sales_order', 'sales_order_line', "
            "'[\"ship\"]', 'outbound', 'fulfilled_qty', 'none', 2)")

    with tenant_scope(1):
        rows = fsp.load_profiles(ds)
        assert [row['profile_key'] for row in rows] == ['t1_ship']
        assert fsp.resolve_profile(ds, 'sales_order', 'ship')['profile_key'] == 't1_ship'
        with pytest.raises(fsp.FulfillmentProfileError) as exc:
            fsp.resolve_profile(ds, 'sales_order', 'ship', profile_key='t2_ship')
        assert exc.value.code == fsp.ERR_MISSING

    with tenant_scope(2):
        rows = fsp.load_profiles(ds)
        assert [row['profile_key'] for row in rows] == ['t2_ship']
        assert fsp.resolve_profile(ds, 'sales_order', 'ship')['profile_key'] == 't2_ship'
        with pytest.raises(fsp.FulfillmentProfileError) as exc:
            fsp.resolve_profile(ds, 'sales_order', 'ship', profile_key='t1_ship')
        assert exc.value.code == fsp.ERR_MISSING


# ---------------------------------------------------------------------------
# B82 QualityInspectionService
# ---------------------------------------------------------------------------

def test_quality_inspection_service_cross_tenant_isolated(tmp_path, monkeypatch):
    from meta.core.contracts import quality as quality_contracts
    from meta.services.quality_inspection_service import QualityInspectionService

    ds = _ds(tmp_path, 'quality_inspection_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE control_parameter_defs ('
            'id INTEGER PRIMARY KEY, code TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE control_parameter_values ('
            'id INTEGER PRIMARY KEY, control_parameter_id INTEGER, '
            'value TEXT, status TEXT, org_id INTEGER, '
            'specificity_rank INTEGER DEFAULT 1, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE inspection_plan_lines ('
            'id INTEGER PRIMARY KEY, plan_id INTEGER, line_no INTEGER, '
            'characteristic_id INTEGER, target_value REAL, lower_limit REAL, '
            'upper_limit REAL, uom_id INTEGER, '
            'is_required INTEGER DEFAULT 0, '
            'tenant_id INTEGER NOT NULL DEFAULT 1, '
            'sampling_method TEXT, sample_size INTEGER, '
            'sample_qty_per_unit REAL, sampling_percentage REAL, '
            'sampling_standard_code TEXT, sampling_standard_edition TEXT, '
            'inspection_level TEXT, aql REAL)')
        ds.execute(
            'CREATE TABLE inspection_characteristics ('
            'id INTEGER PRIMARY KEY, code TEXT, name TEXT, data_type TEXT, '
            'severity TEXT, target_value REAL, lower_limit REAL, '
            'upper_limit REAL, uom_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE deliveries ('
            'id INTEGER PRIMARY KEY, org_id INTEGER, supplier_id INTEGER, '
            'supplier_site_id INTEGER, delivery_no TEXT, doc_type TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE delivery_lines ('
            'id INTEGER PRIMARY KEY, delivery_id INTEGER, line_no INTEGER, '
            'item_id INTEGER, lot_no TEXT, serial_no TEXT, uom_id INTEGER, '
            'posted_qty REAL, arrived_qty REAL, planned_qty REAL, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE items (id INTEGER PRIMARY KEY, '
            'inspection_required INTEGER DEFAULT 0, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE batches (id INTEGER PRIMARY KEY, item_id INTEGER, '
            'org_id INTEGER, batch_no TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE serial_numbers (id INTEGER PRIMARY KEY, '
            'item_id INTEGER, serial_no TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO control_parameter_defs VALUES "
            "(1, 'quality.inspection.no_plan_policy', 1), "
            "(2, 'quality.inspection.no_plan_policy', 2)")
        ds.execute(
            "INSERT INTO control_parameter_values VALUES "
            "(1, 1, 'skip', 'active', NULL, 1, 1), "
            "(2, 2, 'warn', 'active', NULL, 1, 2)")
        ds.execute(
            "INSERT INTO inspection_characteristics VALUES "
            "(11, 'C1', '外观', 'boolean', 'major', NULL, NULL, NULL, NULL, 1), "
            "(22, 'C2', '外观', 'boolean', 'major', NULL, NULL, NULL, NULL, 2)")
        ds.execute(
            "INSERT INTO inspection_plan_lines "
            "(id, plan_id, line_no, characteristic_id, target_value, "
            "lower_limit, upper_limit, uom_id, is_required, tenant_id) VALUES "
            "(101, 1, 1, 11, NULL, NULL, NULL, NULL, 1, 1), "
            "(202, 2, 1, 22, NULL, NULL, NULL, NULL, 1, 2)")
        ds.execute(
            "INSERT INTO deliveries VALUES "
            "(1, 10, 5, 6, 'RC-1', 'subcontract_receipt', 1), "
            "(2, 20, 7, 8, 'RC-2', 'subcontract_receipt', 2)")
        ds.execute(
            "INSERT INTO delivery_lines VALUES "
            "(1, 1, 1, 1001, 'LOT-A', NULL, 1, 5, NULL, NULL, 1), "
            "(2, 2, 1, 1002, 'LOT-B', NULL, 1, 7, NULL, NULL, 2)")
        ds.execute(
            "INSERT INTO items VALUES (1001, 1, 1), (1002, 1, 2)")
        ds.execute(
            "INSERT INTO batches VALUES (501, 1001, 10, 'LOT-A', 1), "
            "(502, 1002, 20, 'LOT-B', 2)")

    svc = QualityInspectionService(ds)
    with tenant_scope(1):
        assert svc.no_plan_policy(None) == 'skip'
        assert [r['characteristic_code'] for r in svc._plan_lines(1)] == ['C1']
        assert svc._plan_lines(2) == []
        rows = svc._receipt_rows(1)
        assert len(rows) == 1 and rows[0]['line_id'] == 1
        assert rows[0]['batch_id'] == 501
        assert svc._receipt_rows(2) == []

    with tenant_scope(2):
        assert svc.no_plan_policy(None) == 'warn'
        assert [r['characteristic_code'] for r in svc._plan_lines(2)] == ['C2']
        assert svc._plan_lines(1) == []
        rows = svc._receipt_rows(2)
        assert len(rows) == 1 and rows[0]['line_id'] == 2
        assert rows[0]['batch_id'] == 502
        assert svc._receipt_rows(1) == []

    calls = []

    def fake_apply(conn, inspection_id, code, *, defect_type=None):
        calls.append((inspection_id, code, defect_type))

    monkeypatch.setattr(
        quality_contracts, 'apply_subcontract_quality_decision', fake_apply)
    with tenant_scope(1):
        svc._writeback_subcontract_quality(
            {'source_doc_type': 'receipt', 'source_line_id': 2, 'id': 9},
            'reject', None)
        assert calls == []
        svc._writeback_subcontract_quality(
            {'source_doc_type': 'receipt', 'source_line_id': 1, 'id': 9},
            'reject', 'major')
        assert calls == [(9, 'reject', 'major')]
    calls.clear()
    with tenant_scope(2):
        svc._writeback_subcontract_quality(
            {'source_doc_type': 'receipt', 'source_line_id': 1, 'id': 10},
            'reject', None)
        assert calls == []
        svc._writeback_subcontract_quality(
            {'source_doc_type': 'receipt', 'source_line_id': 2, 'id': 10},
            'reject', None)
        assert calls == [(10, 'reject', None)]


# ---------------------------------------------------------------------------
# B83 pii_backfill_service
# ---------------------------------------------------------------------------

def test_pii_backfill_service_cross_tenant_isolated(tmp_path):
    import sqlite3

    from meta.migrations.v468__pii_backfill_state import migrate as migrate_v468
    from meta.services import pii_backfill_service as svc
    from meta.tests.pg_test_support import is_pg_backend

    path = str(tmp_path / 'pii_backfill_tenant.db')
    if is_pg_backend():
        ds = _ds(tmp_path, 'pii_backfill_tenant.db')
        with ds.transaction():
            ds.execute(
                'CREATE TABLE person_identifications ('
                'id INTEGER PRIMARY KEY AUTOINCREMENT, '
                'tenant_id INTEGER NOT NULL DEFAULT 1, id_type TEXT, '
                'id_number_encrypted TEXT, id_number_hash TEXT, '
                'id_number_last4 TEXT)')
            ds.execute(
                'CREATE TABLE pii_backfill_state ('
                'table_name TEXT PRIMARY KEY, phase TEXT NOT NULL, '
                'scanned_rows INTEGER NOT NULL DEFAULT 0, '
                'encrypted_rows INTEGER NOT NULL DEFAULT 0, '
                'started_at TEXT, finished_at TEXT)')
            ds.execute(
                "INSERT INTO person_identifications "
                "(tenant_id, id_type, id_number_encrypted) VALUES "
                "(1, 'national_id', '110101199001011234'), "
                "(2, 'national_id', '110101199001015678')")

        def ciphertexts():
            return {
                row['tenant_id']: row['id_number_encrypted']
                for row in ds.query(
                    'SELECT tenant_id, id_number_encrypted '
                    'FROM person_identifications')
            }
    else:
        conn = sqlite3.connect(path)
        try:
            conn.execute(
                'CREATE TABLE person_identifications ('
                'id INTEGER PRIMARY KEY AUTOINCREMENT, '
                'tenant_id INTEGER NOT NULL DEFAULT 1, id_type TEXT, '
                'id_number_encrypted TEXT, id_number_hash TEXT, '
                'id_number_last4 TEXT)')
            conn.execute(
                "INSERT INTO person_identifications "
                "(tenant_id, id_type, id_number_encrypted) VALUES "
                "(1, 'national_id', '110101199001011234'), "
                "(2, 'national_id', '110101199001015678')")
            conn.commit()
        finally:
            conn.close()
        assert migrate_v468(path) is True
        ds = _ds(tmp_path, 'pii_backfill_tenant.db')

        def ciphertexts():
            raw = sqlite3.connect(path)
            try:
                return {
                    row[0]: row[1]
                    for row in raw.execute(
                        'SELECT tenant_id, id_number_encrypted '
                        'FROM person_identifications').fetchall()
                }
            finally:
                raw.close()

    target = {
        'table': 'person_identifications',
        'column': 'id_number_encrypted',
        'level': 'L3',
        'hash_column': 'id_number_hash',
        'hash_normalizer': 'national_id',
        'last4_column': 'id_number_last4',
    }

    with tenant_scope(1):
        summary = svc.backfill_table(ds, target)
        assert summary['scanned'] == 1 and summary['encrypted'] == 1
    values = ciphertexts()
    assert values[1].startswith(svc.ENCRYPTED_PREFIX)
    assert values[2] == '110101199001015678'

    with tenant_scope(2):
        summary = svc.backfill_table(ds, target)
        assert summary['scanned'] == 1 and summary['encrypted'] == 1
    values = ciphertexts()
    assert values[1].startswith(svc.ENCRYPTED_PREFIX)
    assert values[2].startswith(svc.ENCRYPTED_PREFIX)

    with tenant_scope(1):
        assert svc.is_backfill_running(ds, 'person_identifications') is False


# ---------------------------------------------------------------------------
# B84 qty_counter
# ---------------------------------------------------------------------------

def test_qty_counter_cross_tenant_isolated(tmp_path):
    import pytest as _pytest

    from meta.core.qty_counter import QtyCounterError, increment

    ds = _ds(tmp_path, 'qty_counter_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE inventory_balances ('
            'id INTEGER PRIMARY KEY, qty REAL, billed_qty REAL, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO inventory_balances VALUES "
            "(1, 10, 0, 1), (2, 10, 0, 2)")

    with tenant_scope(1):
        assert increment(ds, table='inventory_balances', row_id=1,
                         column='billed_qty', delta=2) == 2.0
        with _pytest.raises(QtyCounterError):
            increment(ds, table='inventory_balances', row_id=2,
                      column='billed_qty', delta=1)
        # delta=0 的余额回读同样受租户约束：不可见行返回 0
        assert increment(ds, table='inventory_balances', row_id=1,
                         column='billed_qty', delta=0) == 2.0
        assert increment(ds, table='inventory_balances', row_id=2,
                         column='billed_qty', delta=0) == 0.0

    with tenant_scope(2):
        assert increment(ds, table='inventory_balances', row_id=2,
                         column='billed_qty', delta=3) == 3.0
        with _pytest.raises(QtyCounterError):
            increment(ds, table='inventory_balances', row_id=1,
                      column='billed_qty', delta=1)
        assert increment(ds, table='inventory_balances', row_id=2,
                         column='billed_qty', delta=0) == 3.0

    rows = {
        row['id']: row['billed_qty']
        for row in ds.query('SELECT id, billed_qty FROM inventory_balances')
    }
    assert rows == {1: 2.0, 2: 3.0}


# ---------------------------------------------------------------------------
# B85 ServiceInvoiceService
# ---------------------------------------------------------------------------

def test_service_invoice_service_cross_tenant_isolated(tmp_path):
    from meta.services.service_invoice_service import ServiceInvoiceService

    ds = _ds(tmp_path, 'service_invoice_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE customer_invoices ('
            'id INTEGER PRIMARY KEY, invoice_no TEXT, status TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE customer_invoice_lines ('
            'id INTEGER PRIMARY KEY, invoice_id INTEGER, source_doc_type TEXT, '
            'source_doc_id INTEGER, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE type_definitions ('
            'id INTEGER PRIMARY KEY, scope_bo TEXT, level TEXT, code TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE customer_accounts ('
            'id INTEGER PRIMARY KEY, relation_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO customer_invoices VALUES "
            "(1, 'INV-1', 'posted', 1), (2, 'INV-2', 'posted', 2)")
        ds.execute(
            "INSERT INTO customer_invoice_lines VALUES "
            "(1, 1, 'service_confirmation', 900, 1), "
            "(2, 2, 'service_confirmation', 900, 2)")
        ds.execute(
            "INSERT INTO type_definitions VALUES "
            "(1, 'customer_invoice', 'line', 'INV_SERVICE', 1), "
            "(2, 'customer_invoice', 'line', 'INV_SERVICE', 2)")
        ds.execute(
            "INSERT INTO customer_accounts VALUES (1, 77, 1), (2, 88, 2)")

    svc = ServiceInvoiceService(data_source=ds)
    with tenant_scope(1):
        assert svc._billed_invoice(900)['invoice_no'] == 'INV-1'
        assert svc._billed_invoice(901) is None
        # type_definitions 是共享字典表：不参与租户过滤（守卫为放行）
        assert svc._line_type_id('INV_SERVICE') == 1
        assert svc._party_of_account(1) == 77
        assert svc._party_of_account(2) is None

    with tenant_scope(2):
        assert svc._billed_invoice(900)['invoice_no'] == 'INV-2'
        assert svc._party_of_account(2) == 88
        assert svc._party_of_account(1) is None


# ---------------------------------------------------------------------------
# B86 CustomerConsignmentService
# ---------------------------------------------------------------------------

def test_customer_consignment_service_cross_tenant_isolated(tmp_path):
    from meta.services.customer_consignment_service import (
        CustomerConsignmentService,
    )

    ds = _ds(tmp_path, 'consignment_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE items (id INTEGER PRIMARY KEY, base_uom INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE customer_consignment_sites ('
            'id INTEGER PRIMARY KEY, org_id INTEGER, customer_account_id INTEGER, '
            'location_id INTEGER, is_active INTEGER DEFAULT 1, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute("INSERT INTO items VALUES (1, 10, 1), (2, 20, 2)")
        ds.execute(
            "INSERT INTO customer_consignment_sites VALUES "
            "(1, 10, 100, 900, 1, 1), (2, 20, 200, 901, 1, 2)")

    svc = CustomerConsignmentService(data_source=ds)
    with tenant_scope(1):
        assert svc._item_base_uom([1, 2]) == {1: 10}
    with tenant_scope(2):
        assert svc._item_base_uom([1, 2]) == {2: 20}


# ---------------------------------------------------------------------------
# B87 AssetLifecycleService
# ---------------------------------------------------------------------------

def test_asset_lifecycle_service_cross_tenant_isolated(tmp_path):
    from meta.services.asset_lifecycle_service import AssetLifecycleService

    ds = _ds(tmp_path, 'asset_lifecycle_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE document_serial_links ('
            'id INTEGER PRIMARY KEY, serial_id INTEGER, doc_type TEXT, '
            'line_id INTEGER, doc_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE serial_numbers (id INTEGER PRIMARY KEY, '
            'serial_no TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE work_orders ('
            'id INTEGER PRIMARY KEY, equipment_id INTEGER, status TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE work_order_equipments ('
            'id INTEGER PRIMARY KEY, work_order_id INTEGER, '
            'equipment_id INTEGER, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO serial_numbers VALUES "
            "(1, 'SN-1', 1), (2, 'SN-2', 2)")
        ds.execute(
            "INSERT INTO document_serial_links VALUES "
            "(1, 1, 'receipt', 5, 1, 1), (2, 2, 'receipt', 5, 1, 2)")
        ds.execute(
            "INSERT INTO work_orders VALUES "
            "(1, 100, 'In Progress', 1), (2, 100, 'In Progress', 2)")

    svc = AssetLifecycleService(data_source=ds)
    inactive = frozenset(['completed', 'cancelled'])
    with tenant_scope(1):
        rows = svc._line_serials(5)
        assert [row['serial_id'] for row in rows] == [1]
        assert svc._count_open_work_orders(100, inactive) == 1

    with tenant_scope(2):
        rows = svc._line_serials(5)
        assert [row['serial_id'] for row in rows] == [2]
        assert svc._count_open_work_orders(100, inactive) == 1
        assert svc._count_open_work_orders(200, inactive) == 0


# ---------------------------------------------------------------------------
# B88 InvoiceConsumptionMixin
# ---------------------------------------------------------------------------

def test_invoice_consumption_mixin_cross_tenant_isolated(tmp_path):
    from meta.services.customer_invoice_service import CustomerInvoiceService

    ds = _ds(tmp_path, 'invoice_consumption_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE customer_consignment_consumptions ('
            'id INTEGER PRIMARY KEY, consumption_no TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE customer_consignment_consumption_lines ('
            'id INTEGER PRIMARY KEY, consumption_id INTEGER, line_no INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO customer_consignment_consumptions VALUES "
            "(1, 'CC-1', 1), (2, 'CC-2', 2)")
        ds.execute(
            "INSERT INTO customer_consignment_consumption_lines VALUES "
            "(1, 1, 1, 1), (2, 2, 1, 2)")

    svc = CustomerInvoiceService(data_source=ds)
    with tenant_scope(1):
        assert svc._require_consumption(1)['consumption_no'] == 'CC-1'
        assert [row['id'] for row in svc._load_consumption_lines(1)] == [1]
        assert svc._load_consumption_lines(2) == []

    with tenant_scope(2):
        assert svc._require_consumption(2)['consumption_no'] == 'CC-2'
        assert [row['id'] for row in svc._load_consumption_lines(2)] == [2]
        assert svc._load_consumption_lines(1) == []


# ---------------------------------------------------------------------------
# B89 invoice_pricing_adapter
# ---------------------------------------------------------------------------

def test_invoice_pricing_adapter_cross_tenant_isolated(tmp_path):
    from meta.services.invoice_pricing_adapter import (
        resolve_billing_pricing_mode,
    )

    ds = _ds(tmp_path, 'invoice_pricing_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE control_parameter_defs ('
            'id INTEGER PRIMARY KEY, code TEXT, status TEXT, '
            'default_value TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE control_parameter_values ('
            'id INTEGER PRIMARY KEY, control_parameter_id INTEGER, '
            'org_id INTEGER, document_type_id INTEGER, specificity_rank INTEGER, '
            'value TEXT, status TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO control_parameter_defs VALUES "
            "(1, 'billing_pricing_mode', 'active', 'copy_frozen', 1), "
            "(2, 'billing_pricing_mode', 'active', 'copy_reprice_all', 2)")
        ds.execute(
            "INSERT INTO control_parameter_values VALUES "
            "(1, 1, NULL, NULL, 0, 'copy_scale_update', 'active', 1), "
            "(2, 2, NULL, NULL, 0, 'copy_manual_reprice_rest', 'active', 2)")

    with tenant_scope(1):
        assert resolve_billing_pricing_mode(ds, default='legacy') == \
            'copy_scale_update'
    with tenant_scope(2):
        assert resolve_billing_pricing_mode(ds, default='legacy') == \
            'copy_manual_reprice_rest'


# ---------------------------------------------------------------------------
# B90 ShipmentService
# ---------------------------------------------------------------------------

def test_shipment_numbering_ready_and_document_category_cross_tenant(tmp_path):
    ds = _ds(tmp_path, 'shipment_numbering_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE type_definitions ('
            'id INTEGER PRIMARY KEY, document_category TEXT, scope_bo TEXT, '
            'number_sequence_id INTEGER, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE number_sequences ('
            'id INTEGER PRIMARY KEY, code TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO type_definitions VALUES "
            "(1, 'delivery', 'delivery', 1, 1)")
        ds.execute("INSERT INTO number_sequences VALUES (1, 'DN', 1)")

    svc = ship_mod.ShipmentService(ds, platform_data_source=ds)
    with tenant_scope(1):
        assert svc._numbering_ready() is True
        assert svc._load_document_category(1) == 'delivery'
    # CD-2：type_definitions 已租户化，租户 2 不可见租户 1 的单据类型分类
    with tenant_scope(2):
        assert svc._numbering_ready() is True
        assert svc._load_document_category(1) == ''


# ---------------------------------------------------------------------------
# B91 PartyAddressService
# ---------------------------------------------------------------------------

def test_party_address_cross_tenant_isolated(tmp_path):
    from meta.services.party_address_service import PartyAddressService

    ds = _ds(tmp_path, 'party_address_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE party_addresses ('
            'id INTEGER PRIMARY KEY, party_id INTEGER, address_id INTEGER, '
            'role TEXT, is_default INTEGER, status TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE addresses ('
            'id INTEGER PRIMARY KEY, status TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE customer_accounts ('
            'id INTEGER PRIMARY KEY, relation_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE party_relations ('
            'id INTEGER PRIMARY KEY, party2_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO addresses VALUES "
            "(11, 'active', 1), (22, 'active', 2)")
        ds.execute(
            "INSERT INTO party_addresses VALUES "
            "(1, 100, 11, 'ship_to', 1, 'active', 1), "
            "(2, 100, 22, 'ship_to', 1, 'active', 2)")
        ds.execute(
            'INSERT INTO customer_accounts VALUES (1, 10, 1), (2, 20, 2)')
        ds.execute(
            'INSERT INTO party_relations VALUES (10, 100, 1), (20, 200, 2)')

    svc = PartyAddressService(ds)
    with tenant_scope(1):
        assert svc.default_address_id(100, 'ship_to') == 11
        assert svc.account_party_id(1) == 100
        assert svc.account_party_id(2) is None
    with tenant_scope(2):
        assert svc.default_address_id(100, 'ship_to') == 22
        assert svc.account_party_id(2) == 200
        assert svc.account_party_id(1) is None


# ---------------------------------------------------------------------------
# B92 PurchaseOrderFulfillmentService
# ---------------------------------------------------------------------------

def test_purchase_order_fulfillment_cross_tenant_isolated(tmp_path):
    from meta.services.purchase_order_fulfillment_service import (
        PurchaseOrderFulfillmentService,
    )

    ds = _ds(tmp_path, 'po_fulfillment_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE purchase_orders ('
            'id INTEGER PRIMARY KEY, status TEXT, fulfillment_status TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE purchase_order_lines ('
            'id INTEGER PRIMARY KEY, order_id INTEGER, status TEXT, '
            'fulfillment_status TEXT, qty REAL, line_type_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE type_definitions ('
            'id INTEGER PRIMARY KEY, delivery_relevant INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE purchase_order_schedules ('
            'id INTEGER PRIMARY KEY, line_id INTEGER, status TEXT, '
            'received_qty REAL, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute("INSERT INTO type_definitions VALUES (1, 1, 1)")
        ds.execute(
            "INSERT INTO purchase_orders VALUES "
            "(1, 'open', 'open', 1), (2, 'open', 'open', 2)")
        ds.execute(
            "INSERT INTO purchase_order_lines VALUES "
            "(1, 1, 'open', 'open', 10, 1, 1), "
            "(2, 2, 'open', 'open', 10, 1, 2)")
        ds.execute(
            "INSERT INTO purchase_order_schedules VALUES "
            "(1, 1, 'planned', 0, 1), (2, 2, 'planned', 0, 2)")

    svc = PurchaseOrderFulfillmentService(ds)
    with tenant_scope(1):
        assert svc._load_order(1) is not None
        assert svc._load_order(2) is None
        rows = svc._fetch_line_stats('l.order_id = ?', [1])
        assert [r['id'] for r in rows] == [1]
        assert svc._fetch_line_stats('l.order_id = ?', [2]) == []
    with tenant_scope(2):
        assert svc._load_order(2) is not None
        assert svc._load_order(1) is None
        rows = svc._fetch_line_stats('l.order_id = ?', [2])
        assert [r['id'] for r in rows] == [2]
        assert svc._fetch_line_stats('l.order_id = ?', [1]) == []


# ---------------------------------------------------------------------------
# B93 retail_posting
# ---------------------------------------------------------------------------

def test_retail_posting_issue_lookup_and_store_org_cross_tenant(tmp_path):
    from meta.services import retail_posting

    ds = _ds(tmp_path, 'retail_posting_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE inventory_issues ('
            'id INTEGER PRIMARY KEY, issue_no TEXT, status TEXT, '
            'source_doc_type TEXT, source_doc_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE locations ('
            'id INTEGER PRIMARY KEY, org_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO inventory_issues VALUES "
            "(1, 'ISS-1', 'posted', 'retail_transaction', 500, 1), "
            "(2, 'ISS-2', 'posted', 'retail_transaction', 500, 2)")
        ds.execute('INSERT INTO locations VALUES (10, 1, 1), (20, 2, 2)')

    with tenant_scope(1):
        assert retail_posting.find_issue(ds, 500)['id'] == 1
        assert retail_posting._store_org(ds, 10) == 1
        assert retail_posting._store_org(ds, 20) is None
    with tenant_scope(2):
        assert retail_posting.find_issue(ds, 500)['id'] == 2
        assert retail_posting._store_org(ds, 20) == 2
        assert retail_posting._store_org(ds, 10) is None


# ---------------------------------------------------------------------------
# B94 retail_return_posting
# ---------------------------------------------------------------------------

def test_retail_return_posting_find_doc_and_next_line_no_cross_tenant(tmp_path):
    from meta.services import retail_return_posting as rr

    ds = _ds(tmp_path, 'retail_return_posting_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE deliveries ('
            'id INTEGER PRIMARY KEY, source_doc_type TEXT, '
            'source_doc_id INTEGER, doc_type TEXT, status TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE delivery_lines ('
            'id INTEGER PRIMARY KEY, delivery_id INTEGER, line_no INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO deliveries VALUES "
            "(1, 'retail_return', 700, 'retail_return', 'posted', 1), "
            "(2, 'retail_return', 700, 'retail_return', 'posted', 2)")
        ds.execute(
            'INSERT INTO delivery_lines VALUES '
            '(1, 10, 1, 1), (2, 10, 2, 1), '
            '(3, 10, 1, 2), (4, 10, 2, 2), (5, 10, 5, 2)')

    with tenant_scope(1):
        row = rr._find_doc(ds, rr.RECEIPT_HEADER_TABLE, 700)
        assert row['id'] == 1
        assert rr._next_line_no(
            ds, rr.RECEIPT_LINE_TABLE, 'delivery_id', 10) == 3
    with tenant_scope(2):
        row = rr._find_doc(ds, rr.RECEIPT_HEADER_TABLE, 700)
        assert row['id'] == 2
        assert rr._next_line_no(
            ds, rr.RECEIPT_LINE_TABLE, 'delivery_id', 10) == 6


# ---------------------------------------------------------------------------
# B95 attachment_service
# ---------------------------------------------------------------------------

class _FakeBlobStorage:
    def __init__(self):
        self.deleted = []

    def delete(self, key):
        self.deleted.append(key)


class _FakeStoredBlob:
    def __init__(self, key):
        self.storage_key = key
        self.created = True


def test_attachment_cleanup_blob_cross_tenant_scoped(tmp_path, monkeypatch):
    import meta.services.attachment_service as att

    ds = _ds(tmp_path, 'attachment_cleanup_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE attachments ('
            'id INTEGER PRIMARY KEY, storage_key TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO attachments VALUES (1, 'tenants/2/blob', 2)")
    monkeypatch.setattr(att, '_data_source', ds)

    # 租户 1 视角：该 key 无本租户元数据引用 → 可清理
    storage1 = _FakeBlobStorage()
    with tenant_scope(1):
        att._cleanup_blob(storage1, _FakeStoredBlob('tenants/2/blob'))
    assert storage1.deleted == ['tenants/2/blob']

    # 租户 2 视角：本租户仍引用该 key → 不删除
    storage2 = _FakeBlobStorage()
    with tenant_scope(2):
        att._cleanup_blob(storage2, _FakeStoredBlob('tenants/2/blob'))
    assert storage2.deleted == []


# ---------------------------------------------------------------------------
# B96 requisition_po_conversion
# ---------------------------------------------------------------------------

def test_requisition_po_conversion_reads_cross_tenant(tmp_path):
    from meta.services.requisition_po_conversion import (
        ConversionError,
        RequisitionToPoService,
        _allocation_table,
        _requisition_table,
    )

    ds = _ds(tmp_path, 'requisition_conversion_tenant.db')
    req_table = _requisition_table()
    alloc_table = _allocation_table()
    with ds.transaction():
        ds.execute(
            'CREATE TABLE %s ('
            'id INTEGER PRIMARY KEY, requisition_no TEXT, status TEXT, '
            'requester_org_id INTEGER, deliver_to_org_id INTEGER, '
            'deliver_to_location_id INTEGER, need_date TEXT, '
            'description TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)'
            % req_table)
        ds.execute(
            'CREATE TABLE %s ('
            'id INTEGER PRIMARY KEY, demand_bo TEXT, demand_line_id INTEGER, '
            'qty REAL, status TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)'
            % alloc_table)
        ds.execute(
            "INSERT INTO %s VALUES "
            "(1, 'REQ-1', 'approved', 1, 1, NULL, '2026-12-20', '', 1), "
            "(2, 'REQ-2', 'approved', 2, 2, NULL, '2026-12-20', '', 2)"
            % req_table)
        ds.execute(
            "INSERT INTO %s VALUES "
            "(1, 'requisition', 11, 4, 'active', 1), "
            "(2, 'requisition', 11, 10, 'active', 2)"
            % alloc_table)

    svc = RequisitionToPoService(ds)
    with tenant_scope(1):
        assert svc._load_requisition(1)['id'] == 1
        with pytest.raises(ConversionError):
            svc._load_requisition(2)
        assert svc._remaining_qty(11, 10) == 6.0
    with tenant_scope(2):
        assert svc._load_requisition(2)['id'] == 2
        with pytest.raises(ConversionError):
            svc._load_requisition(1)
        assert svc._remaining_qty(11, 10) == 0.0


# ---------------------------------------------------------------------------
# B97 sales_quotation_conversion_service
# ---------------------------------------------------------------------------

def test_sales_quotation_conversion_cross_tenant_isolated(tmp_path):
    from meta.services.sales_quotation_conversion_service import (
        QuotationConversionError,
        SalesQuotationConversionService,
    )

    ds = _ds(tmp_path, 'quote_conversion_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE sales_quotation_conversions ('
            'id INTEGER PRIMARY KEY, quote_id INTEGER, order_id INTEGER, '
            'price_mode TEXT, converted_at TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE sales_orders ('
            'id INTEGER PRIMARY KEY, order_no TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE sales_order_lines ('
            'id INTEGER PRIMARY KEY, order_id INTEGER, quote_line_id INTEGER, '
            'qty REAL, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO sales_quotation_conversions VALUES "
            "(1, 100, 1, 'copy', '2026-01-01', 1), "
            "(2, 100, 2, 'copy', '2026-01-01', 2), "
            "(3, 200, 20, 'copy', '2026-01-01', 2)")
        ds.execute(
            "INSERT INTO sales_orders VALUES (1, 'SO-1', 1), (2, 'SO-2', 2), "
            "(20, 'SO-20', 2)")
        ds.execute(
            'INSERT INTO sales_order_lines VALUES '
            '(1, 1, 1, 2, 1), (2, 2, 1, 3, 2), (3, 20, 1, 50, 2)')

    svc = SalesQuotationConversionService(ds)
    svc._param = lambda code, default=None, quote=None: (
        True if 'allow_multiple' in code else 100)
    with tenant_scope(1):
        rows = svc._conversions(100)
        assert [r['order_no'] for r in rows] == ['SO-1']
        # 本租户无 quote 200 的转化行 → 不触发超量
        svc._assert_qty_control(
            {'id': 200}, [{'id': 1, 'line_no': 1, 'qty': 10,
                           'convert_qty': 6}])
    with tenant_scope(2):
        rows = svc._conversions(100)
        assert [r['order_no'] for r in rows] == ['SO-2']
        with pytest.raises(QuotationConversionError):
            svc._assert_qty_control(
                {'id': 200}, [{'id': 1, 'line_no': 1, 'qty': 10,
                               'convert_qty': 6}])


# ---------------------------------------------------------------------------
# B98 subcontract_pricing_service
# ---------------------------------------------------------------------------

def test_subcontract_pricing_resolve_cross_tenant_isolated(tmp_path):
    from meta.services.subcontract_pricing_service import (
        RATE_TYPE_PROCESSING,
        SubcontractPricingService,
    )

    ds = _ds(tmp_path, 'subcontract_pricing_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE rate_types ('
            'id INTEGER PRIMARY KEY, code TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE rate_tables ('
            'id INTEGER PRIMARY KEY, status TEXT, type TEXT, party_id INTEGER, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'CREATE TABLE rate_records ('
            'id INTEGER PRIMARY KEY, keys TEXT, rate REAL, value REAL, '
            'currency TEXT, priority INTEGER, valid_from TEXT, '
            'valid_to TEXT, status TEXT, rate_table_id INTEGER, '
            'rate_type_id INTEGER, tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            "INSERT INTO rate_types VALUES "
            "(1, '%s', 1), (2, '%s', 2)" % (RATE_TYPE_PROCESSING,
                                           RATE_TYPE_PROCESSING))
        ds.execute(
            "INSERT INTO rate_tables VALUES "
            "(1, 'approved', 'subcontract', NULL, 1), "
            "(2, 'approved', 'subcontract', NULL, 2)")
        ds.execute(
            "INSERT INTO rate_records VALUES "
            "(1, '{}', 12, NULL, 'CNY', 1, '2026-01-01', '2026-12-31', "
            "'active', 1, 1, 1), "
            "(2, '{}', 99, NULL, 'CNY', 1, '2026-01-01', '2026-12-31', "
            "'active', 2, 2, 2)")

    svc = SubcontractPricingService(ds)
    with tenant_scope(1):
        result = svc.resolve(10, 100, 'good', '2026-06-01')
        assert result['rate_record_id'] == 1
        assert result['unit_price'] == 12.0
    with tenant_scope(2):
        result = svc.resolve(10, 100, 'good', '2026-06-01')
        assert result['rate_record_id'] == 2
        assert result['unit_price'] == 99.0


# ---------------------------------------------------------------------------
# B99 AmountRecalcService
# ---------------------------------------------------------------------------

def test_amount_recalc_service_cross_tenant_isolated(tmp_path):
    from meta.services.amount_recalc_service import AmountRecalcService

    ds = _ds(tmp_path, 'amount_recalc_tenant.db')
    with ds.transaction():
        ds.execute('CREATE TABLE sales_orders (id INTEGER PRIMARY KEY, '
                   'status TEXT, tenant_id INTEGER)')
        ds.execute('CREATE TABLE sales_order_lines (id INTEGER PRIMARY KEY, '
                   'order_id INTEGER, tenant_id INTEGER)')
        ds.execute("INSERT INTO sales_orders (id, status, tenant_id) "
                   "VALUES (1, 'draft', 1)")
        ds.execute("INSERT INTO sales_orders (id, status, tenant_id) "
                   "VALUES (2, 'draft', 2)")
        ds.execute('INSERT INTO sales_order_lines (id, order_id, tenant_id) '
                   'VALUES (11, 1, 1)')
        ds.execute('INSERT INTO sales_order_lines (id, order_id, tenant_id) '
                   'VALUES (22, 2, 2)')

    svc = AmountRecalcService(ds)
    with tenant_scope(1):
        assert svc._load_header('sales_order', 1)['status'] == 'draft'
        assert svc._load_header('sales_order', 2) == {}
        assert svc._line_ids('sales_order', 1) == [11]
        assert svc._line_ids('sales_order', 2) == []
    with tenant_scope(2):
        assert svc._load_header('sales_order', 2)['status'] == 'draft'
        assert svc._load_header('sales_order', 1) == {}
        assert svc._line_ids('sales_order', 2) == [22]
        assert svc._line_ids('sales_order', 1) == []


# ---------------------------------------------------------------------------
# B100 document_extraction.resolvers
# ---------------------------------------------------------------------------

def test_document_extraction_resolvers_cross_tenant_isolated(tmp_path):
    from meta.services.document_extraction.resolvers import (
        resolve_org_by_tax_no,
        resolve_supplier_by_tax_no,
    )

    ds = _ds(tmp_path, 'extraction_resolvers_tenant.db')
    with ds.transaction():
        ds.execute('CREATE TABLE party_tax_registrations (id INTEGER PRIMARY KEY, '
                   'party_id INTEGER, registration_number TEXT, status TEXT, '
                   'tenant_id INTEGER)')
        ds.execute('CREATE TABLE parties (id INTEGER PRIMARY KEY, org_id INTEGER, '
                   'source TEXT, status TEXT, tenant_id INTEGER)')
        ds.execute('CREATE TABLE party_relations (id INTEGER PRIMARY KEY, '
                   'party2_id INTEGER, role TEXT, status TEXT, tenant_id INTEGER)')
        ds.execute('CREATE TABLE vendor_accounts (id INTEGER PRIMARY KEY, '
                   'relation_id INTEGER, tenant_id INTEGER)')
        ds.execute("INSERT INTO party_tax_registrations "
                   "(id, party_id, registration_number, status, tenant_id) "
                   "VALUES (1, 1, 'TAXORG1', 'active', 1)")
        ds.execute("INSERT INTO party_tax_registrations "
                   "(id, party_id, registration_number, status, tenant_id) "
                   "VALUES (2, 2, 'TAXORG1', 'active', 2)")
        ds.execute("INSERT INTO party_tax_registrations "
                   "(id, party_id, registration_number, status, tenant_id) "
                   "VALUES (3, 3, 'TAXSUP1', 'active', 1)")
        ds.execute("INSERT INTO party_tax_registrations "
                   "(id, party_id, registration_number, status, tenant_id) "
                   "VALUES (4, 4, 'TAXSUP1', 'active', 2)")
        ds.execute("INSERT INTO parties (id, org_id, source, status, tenant_id) "
                   "VALUES (1, 101, 'org', 'active', 1)")
        ds.execute("INSERT INTO parties (id, org_id, source, status, tenant_id) "
                   "VALUES (2, 202, 'org', 'active', 2)")
        ds.execute("INSERT INTO parties (id, org_id, source, status, tenant_id) "
                   "VALUES (3, NULL, NULL, 'active', 1)")
        ds.execute("INSERT INTO parties (id, org_id, source, status, tenant_id) "
                   "VALUES (4, NULL, NULL, 'active', 2)")
        ds.execute("INSERT INTO party_relations "
                   "(id, party2_id, role, status, tenant_id) "
                   "VALUES (1, 3, 'vendor', 'active', 1)")
        ds.execute("INSERT INTO party_relations "
                   "(id, party2_id, role, status, tenant_id) "
                   "VALUES (2, 4, 'vendor', 'active', 2)")
        ds.execute('INSERT INTO vendor_accounts (id, relation_id, tenant_id) '
                   'VALUES (1, 1, 1)')
        ds.execute('INSERT INTO vendor_accounts (id, relation_id, tenant_id) '
                   'VALUES (2, 2, 2)')

    with tenant_scope(1):
        org = resolve_org_by_tax_no(ds, 'TAXORG1')
        assert org['status'] == 'unique' and org['org_id'] == 101
        supplier = resolve_supplier_by_tax_no(ds, 'TAXSUP1')
        assert supplier['supplier_party_id'] == 3
        assert supplier['supplier_account_id'] == 1
    with tenant_scope(2):
        org = resolve_org_by_tax_no(ds, 'TAXORG1')
        assert org['status'] == 'unique' and org['org_id'] == 202
        supplier = resolve_supplier_by_tax_no(ds, 'TAXSUP1')
        assert supplier['supplier_party_id'] == 4
        assert supplier['supplier_account_id'] == 2


# ---------------------------------------------------------------------------
# B101 document_extraction.compliance
# ---------------------------------------------------------------------------

def test_document_extraction_compliance_identity_cross_tenant_isolated(tmp_path):
    from meta.services.document_extraction.compliance import find_rows_by_identity

    ds = _ds(tmp_path, 'extraction_compliance_tenant.db')
    with ds.transaction():
        ds.execute('CREATE TABLE attachment_extractions (id INTEGER PRIMARY KEY, '
                   'status TEXT, invoice_identity TEXT, tenant_id INTEGER)')
        ds.execute("INSERT INTO attachment_extractions "
                   "(id, status, invoice_identity, tenant_id) "
                   "VALUES (1, 'pending', 'INV-1', 1)")
        ds.execute("INSERT INTO attachment_extractions "
                   "(id, status, invoice_identity, tenant_id) "
                   "VALUES (2, 'pending', 'INV-1', 2)")

    with tenant_scope(1):
        assert [r['id'] for r in find_rows_by_identity(ds, 'INV-1')] == [1]
    with tenant_scope(2):
        assert [r['id'] for r in find_rows_by_identity(ds, 'INV-1')] == [2]


# ---------------------------------------------------------------------------
# B102 document_extraction.pool
# ---------------------------------------------------------------------------

def test_document_extraction_pool_header_values_cross_tenant_isolated(tmp_path):
    from meta.services.document_extraction.pool import header_values

    ds = _ds(tmp_path, 'extraction_pool_tenant.db')
    with ds.transaction():
        ds.execute('CREATE TABLE attachment_extraction_fields ('
                   'id INTEGER PRIMARY KEY, extraction_id INTEGER, '
                   'field_key TEXT, field_value TEXT, line_no INTEGER, '
                   'tenant_id INTEGER)')
        ds.execute("INSERT INTO attachment_extraction_fields "
                   "(id, extraction_id, field_key, field_value, line_no, tenant_id) "
                   "VALUES (1, 5, 'invoice_no', 'A-1', 0, 1)")
        ds.execute("INSERT INTO attachment_extraction_fields "
                   "(id, extraction_id, field_key, field_value, line_no, tenant_id) "
                   "VALUES (2, 5, 'invoice_no', 'B-2', 0, 2)")

    with tenant_scope(1):
        assert header_values(ds, 5, None) == {'invoice_no': 'A-1'}
    with tenant_scope(2):
        assert header_values(ds, 5, None) == {'invoice_no': 'B-2'}


# ---------------------------------------------------------------------------
# B103 PurchasePricingService
# ---------------------------------------------------------------------------

def test_purchase_pricing_service_cross_tenant_isolated(tmp_path):
    from meta.services.purchase_pricing_service import PurchasePricingService

    ds = _ds(tmp_path, 'purchase_pricing_tenant.db')
    with ds.transaction():
        ds.execute('CREATE TABLE purchase_orders (id INTEGER PRIMARY KEY, '
                   'order_no TEXT, supplier_party_id INTEGER, status TEXT, '
                   'confirmed_date TEXT, order_date TEXT, tenant_id INTEGER)')
        ds.execute('CREATE TABLE purchase_order_lines (id INTEGER PRIMARY KEY, '
                   'order_id INTEGER, item_id INTEGER, qty REAL, '
                   'unit_price REAL, price_source TEXT, status TEXT, '
                   'tenant_id INTEGER)')
        ds.execute("INSERT INTO purchase_orders "
                   "(id, order_no, supplier_party_id, status, confirmed_date, "
                   "order_date, tenant_id) "
                   "VALUES (1, 'PO-1', 10, 'confirmed', '2026-01-01', "
                   "'2026-01-01', 1)")
        ds.execute("INSERT INTO purchase_orders "
                   "(id, order_no, supplier_party_id, status, confirmed_date, "
                   "order_date, tenant_id) "
                   "VALUES (2, 'PO-2', 10, 'confirmed', '2026-02-01', "
                   "'2026-02-01', 2)")
        ds.execute("INSERT INTO purchase_order_lines "
                   "(id, order_id, item_id, qty, unit_price, price_source, "
                   "status, tenant_id) "
                   "VALUES (11, 1, 5, 3.0, 12.5, 'quotation', 'open', 1)")
        ds.execute("INSERT INTO purchase_order_lines "
                   "(id, order_id, item_id, qty, unit_price, price_source, "
                   "status, tenant_id) "
                   "VALUES (22, 2, 5, 7.0, 99.0, 'quotation', 'open', 2)")

    svc = PurchasePricingService(ds)
    with tenant_scope(1):
        trace = {'inputs': {'item_id': 5, 'supplier_party_id': 10}}
        assert svc._cumulative_qty(trace, 1.0) == 4.0
        last = svc._resolve_last_po({'supplier_party_id': 10}, 5, 'CNY', trace)
        assert last is not None and last['order_id'] == 1
        assert float(last['unit_price']) == 12.5
    with tenant_scope(2):
        trace = {'inputs': {'item_id': 5, 'supplier_party_id': 10}}
        assert svc._cumulative_qty(trace, 1.0) == 8.0
        last = svc._resolve_last_po({'supplier_party_id': 10}, 5, 'CNY', trace)
        assert last is not None and last['order_id'] == 2
        assert float(last['unit_price']) == 99.0


# ---------------------------------------------------------------------------
# B104 computation_service._compute_subcontract_progress
# ---------------------------------------------------------------------------

def test_computation_subcontract_progress_cross_tenant_isolated(
        tmp_path, monkeypatch):
    from meta.services.computation_service import computation_service

    monkeypatch.setattr(
        'meta.services.computation_service.get_hook',
        lambda name: (lambda data_source, ids: {}))

    ds = _ds(tmp_path, 'computation_subcontract_tenant.db')
    with ds.transaction():
        ds.execute('CREATE TABLE purchase_order_lines (id INTEGER PRIMARY KEY, '
                   'work_order_operation_id INTEGER, subcontract_scope TEXT, '
                   'status TEXT, qty REAL, tenant_id INTEGER)')
        ds.execute('CREATE TABLE vendor_invoice_lines (id INTEGER PRIMARY KEY, '
                   'order_line_id INTEGER, invoice_id INTEGER, tenant_id INTEGER)')
        ds.execute('CREATE TABLE vendor_invoices (id INTEGER PRIMARY KEY, '
                   'status TEXT, reversal_of_invoice_id INTEGER, tenant_id INTEGER)')
        ds.execute("INSERT INTO purchase_order_lines "
                   "(id, work_order_operation_id, subcontract_scope, status, "
                   "qty, tenant_id) "
                   "VALUES (1, 1, 'operation', 'open', 10.0, 1)")
        ds.execute("INSERT INTO purchase_order_lines "
                   "(id, work_order_operation_id, subcontract_scope, status, "
                   "qty, tenant_id) "
                   "VALUES (2, 2, 'operation', 'open', 20.0, 2)")
        ds.execute('INSERT INTO vendor_invoice_lines '
                   '(id, order_line_id, invoice_id, tenant_id) '
                   'VALUES (1, 1, 1, 1)')
        ds.execute('INSERT INTO vendor_invoice_lines '
                   '(id, order_line_id, invoice_id, tenant_id) '
                   'VALUES (2, 2, 2, 2)')
        ds.execute("INSERT INTO vendor_invoices "
                   "(id, status, reversal_of_invoice_id, tenant_id) "
                   "VALUES (1, 'posted', 0, 1)")
        ds.execute("INSERT INTO vendor_invoices "
                   "(id, status, reversal_of_invoice_id, tenant_id) "
                   "VALUES (2, 'posted', 0, 2)")

    records = [
        {'id': 1, 'status': 'in_progress', 'is_outside_processing': True},
        {'id': 2, 'status': 'in_progress', 'is_outside_processing': True},
    ]
    with tenant_scope(1):
        computation_service._compute_subcontract_progress(
            records, ['subcontract_status'], data_source=ds)
    assert {r['id']: r['subcontract_status'] for r in records} == {
        1: 'settled', 2: 'pending_po'}

    records2 = [
        {'id': 1, 'status': 'in_progress', 'is_outside_processing': True},
        {'id': 2, 'status': 'in_progress', 'is_outside_processing': True},
    ]
    with tenant_scope(2):
        computation_service._compute_subcontract_progress(
            records2, ['subcontract_status'], data_source=ds)
    assert {r['id']: r['subcontract_status'] for r in records2} == {
        1: 'pending_po', 2: 'settled'}


# ---------------------------------------------------------------------------
# B105 CustomerConsignmentService._invoiced
# ---------------------------------------------------------------------------

def test_customer_consignment_invoiced_cross_tenant_isolated(tmp_path):
    from meta.services.customer_consignment_service import (
        CustomerConsignmentService,
    )

    ds = _ds(tmp_path, 'consignment_invoiced_tenant.db')
    with ds.transaction():
        ds.execute('CREATE TABLE doc_flow_edges (id INTEGER PRIMARY KEY, '
                   'source_bo TEXT, source_id TEXT, target_bo TEXT, '
                   'status TEXT, tenant_id INTEGER)')
        ds.execute("INSERT INTO doc_flow_edges "
                   "(id, source_bo, source_id, target_bo, status, tenant_id) "
                   "VALUES (1, 'customer_consignment_consumption_line', '11', "
                   "'customer_invoice_line', 'active', 1)")
        ds.execute("INSERT INTO doc_flow_edges "
                   "(id, source_bo, source_id, target_bo, status, tenant_id) "
                   "VALUES (2, 'customer_consignment_consumption_line', '12', "
                   "'customer_invoice_line', 'active', 2)")

    svc = CustomerConsignmentService(data_source=ds)
    with tenant_scope(1):
        assert svc._invoiced([{'id': 11}]) is True
        assert svc._invoiced([{'id': 12}]) is False
    with tenant_scope(2):
        assert svc._invoiced([{'id': 12}]) is True
        assert svc._invoiced([{'id': 11}]) is False


# ---------------------------------------------------------------------------
# B106 customer_invoice.common.lineage_violations
# ---------------------------------------------------------------------------

def test_invoice_lineage_violations_cross_tenant_isolated(tmp_path):
    from meta.services.customer_invoice.common import lineage_violations
    from meta.services.customer_invoice.constants import (
        DOC_FLOW_RULE_ID,
        LINEAGE_TARGET_BO,
    )

    ds = _ds(tmp_path, 'invoice_lineage_tenant.db')
    with ds.transaction():
        ds.execute('CREATE TABLE customer_invoice_lines (id INTEGER PRIMARY KEY, '
                   'invoice_id INTEGER, line_no INTEGER, '
                   'original_invoice_line_id INTEGER, source_doc_type TEXT, '
                   'source_line_id INTEGER, schedule_id INTEGER, '
                   'shipment_line_id INTEGER, tenant_id INTEGER)')
        ds.execute('CREATE TABLE doc_flow_edges (id INTEGER PRIMARY KEY, '
                   'rule_id TEXT, source_bo TEXT, source_id TEXT, '
                   'target_bo TEXT, target_id TEXT, status TEXT, '
                   'tenant_id INTEGER)')
        ds.execute("INSERT INTO customer_invoice_lines "
                   "(id, invoice_id, line_no, shipment_line_id, tenant_id) "
                   "VALUES (1, 100, 1, 77, 1)")
        ds.execute("INSERT INTO customer_invoice_lines "
                   "(id, invoice_id, line_no, shipment_line_id, tenant_id) "
                   "VALUES (2, 100, 1, 77, 2)")
        ds.execute("INSERT INTO doc_flow_edges "
                   "(id, rule_id, source_bo, source_id, target_bo, target_id, "
                   "status, tenant_id) VALUES (1, ?, 'shipment_line', '77', ?, "
                   "'2', 'active', 2)", (DOC_FLOW_RULE_ID, LINEAGE_TARGET_BO))

    with tenant_scope(1):
        violations = lineage_violations(ds, 100)
        assert [v['line_id'] for v in violations] == [1]
    with tenant_scope(2):
        assert lineage_violations(ds, 100) == []


# ---------------------------------------------------------------------------
# B107 InvoiceConsumptionMixin._consumed_consumption_qty
# ---------------------------------------------------------------------------

def test_invoice_consumed_consumption_qty_cross_tenant_isolated(tmp_path):
    from meta.services.customer_invoice_service import CustomerInvoiceService
    from meta.services.customer_invoice.constants import (
        CONSIGNMENT_DOC_FLOW_RULE_ID,
        LINEAGE_TARGET_BO,
    )

    ds = _ds(tmp_path, 'invoice_consumption_qty_tenant.db')
    with ds.transaction():
        ds.execute('CREATE TABLE doc_flow_edges (id INTEGER PRIMARY KEY, '
                   'rule_id TEXT, source_bo TEXT, source_id TEXT, '
                   'target_bo TEXT, status TEXT, quantity REAL, '
                   'tenant_id INTEGER)')
        ds.execute("INSERT INTO doc_flow_edges "
                   "(id, rule_id, source_bo, source_id, target_bo, status, "
                   "quantity, tenant_id) "
                   "VALUES (1, ?, 'customer_consignment_consumption_line', "
                   "'11', ?, 'active', 4, 1)",
                   (CONSIGNMENT_DOC_FLOW_RULE_ID, LINEAGE_TARGET_BO))
        ds.execute("INSERT INTO doc_flow_edges "
                   "(id, rule_id, source_bo, source_id, target_bo, status, "
                   "quantity, tenant_id) "
                   "VALUES (2, ?, 'customer_consignment_consumption_line', "
                   "'12', ?, 'active', 9, 2)",
                   (CONSIGNMENT_DOC_FLOW_RULE_ID, LINEAGE_TARGET_BO))

    svc = CustomerInvoiceService(data_source=ds)
    with tenant_scope(1):
        assert svc._consumed_consumption_qty(11) == 4.0
        assert svc._consumed_consumption_qty(12) == 0.0
    with tenant_scope(2):
        assert svc._consumed_consumption_qty(12) == 9.0
        assert svc._consumed_consumption_qty(11) == 0.0


# ---------------------------------------------------------------------------
# B108 InvoiceGuardMixin._assert_no_active_allocation
# ---------------------------------------------------------------------------

def test_invoice_active_allocation_guard_cross_tenant_isolated(tmp_path):
    from meta.services.customer_invoice_service import CustomerInvoiceService
    from meta.services.customer_invoice.common import CustomerInvoiceError

    ds = _ds(tmp_path, 'invoice_allocation_guard_tenant.db')
    with ds.transaction():
        ds.execute('CREATE TABLE payment_allocations (id INTEGER PRIMARY KEY, '
                   'invoice_id INTEGER, amount REAL, status TEXT, '
                   'tenant_id INTEGER)')
        ds.execute("INSERT INTO payment_allocations "
                   "(id, invoice_id, amount, status, tenant_id) "
                   "VALUES (1, 100, 50, 'active', 1)")
        ds.execute("INSERT INTO payment_allocations "
                   "(id, invoice_id, amount, status, tenant_id) "
                   "VALUES (2, 200, 70, 'active', 2)")

    svc = CustomerInvoiceService(data_source=ds)
    with tenant_scope(1):
        with pytest.raises(CustomerInvoiceError) as excinfo:
            svc._assert_no_active_allocation(100)
        assert excinfo.value.rule == 'INVOICE_ALLOCATION_EXISTS'
        svc._assert_no_active_allocation(200)
    with tenant_scope(2):
        with pytest.raises(CustomerInvoiceError) as excinfo:
            svc._assert_no_active_allocation(200)
        assert excinfo.value.rule == 'INVOICE_ALLOCATION_EXISTS'
        svc._assert_no_active_allocation(100)


# ---------------------------------------------------------------------------
# B109 InvoiceLifecycleMixin.cancel_schedules_for_invoice
# ---------------------------------------------------------------------------

def test_invoice_cancel_schedules_cross_tenant_isolated(tmp_path):
    from meta.services.customer_invoice_service import CustomerInvoiceService

    ds = _ds(tmp_path, 'invoice_cancel_schedules_tenant.db')
    with ds.transaction():
        ds.execute('CREATE TABLE customer_invoice_schedules ('
                   'id INTEGER PRIMARY KEY, invoice_id INTEGER, status TEXT, '
                   'updated_at TEXT, tenant_id INTEGER)')
        ds.execute("INSERT INTO customer_invoice_schedules "
                   "(id, invoice_id, status, updated_at, tenant_id) "
                   "VALUES (1, 100, 'planned', NULL, 1)")
        ds.execute("INSERT INTO customer_invoice_schedules "
                   "(id, invoice_id, status, updated_at, tenant_id) "
                   "VALUES (2, 200, 'planned', NULL, 2)")

    svc = CustomerInvoiceService(data_source=ds)
    with tenant_scope(1):
        assert svc.cancel_schedules_for_invoice(100)['count'] == 1
        assert ds.query('SELECT status FROM customer_invoice_schedules '
                        'WHERE id = 1')[0]['status'] == 'cancelled'
        assert svc.cancel_schedules_for_invoice(200)['count'] == 0
    with tenant_scope(2):
        assert ds.query('SELECT status FROM customer_invoice_schedules '
                        'WHERE id = 2')[0]['status'] == 'planned'
        assert svc.cancel_schedules_for_invoice(200)['count'] == 1
        assert ds.query('SELECT status FROM customer_invoice_schedules '
                        'WHERE id = 2')[0]['status'] == 'cancelled'


# ---------------------------------------------------------------------------
# B110 InvoiceBillingMixin.recompute_order_billing
# ---------------------------------------------------------------------------

def test_invoice_recompute_order_billing_cross_tenant_isolated(tmp_path):
    from meta.services.customer_invoice_service import CustomerInvoiceService

    ds = _ds(tmp_path, 'invoice_order_billing_tenant.db')
    with ds.transaction():
        ds.execute('CREATE TABLE sales_orders (id INTEGER PRIMARY KEY, '
                   'billing_status TEXT, billing_derived_at TEXT, '
                   'tenant_id INTEGER)')
        ds.execute('CREATE TABLE sales_order_lines (id INTEGER PRIMARY KEY, '
                   'order_id INTEGER, qty REAL, billed_qty REAL, '
                   'billing_relevance TEXT, tenant_id INTEGER)')
        ds.execute('INSERT INTO sales_orders (id, tenant_id) VALUES (1, 1)')
        ds.execute('INSERT INTO sales_orders (id, tenant_id) VALUES (2, 2)')
        ds.execute("INSERT INTO sales_order_lines "
                   "(id, order_id, qty, billed_qty, billing_relevance, tenant_id) "
                   "VALUES (11, 1, 10, 10, 'delivery', 1)")
        ds.execute("INSERT INTO sales_order_lines "
                   "(id, order_id, qty, billed_qty, billing_relevance, tenant_id) "
                   "VALUES (22, 2, 10, 10, 'delivery', 2)")

    svc = CustomerInvoiceService(data_source=ds)
    with tenant_scope(1):
        assert svc.recompute_order_billing(2)['billing_status'] == 'none'
        assert svc.recompute_order_billing(1)['billing_status'] == 'full'
        assert ds.query('SELECT billing_status FROM sales_orders '
                        'WHERE id = 1')[0]['billing_status'] == 'full'
    with tenant_scope(2):
        assert ds.query('SELECT billing_status FROM sales_orders '
                        'WHERE id = 2')[0]['billing_status'] is None
        assert svc.recompute_order_billing(2)['billing_status'] == 'full'
        assert ds.query('SELECT billing_status FROM sales_orders '
                        'WHERE id = 2')[0]['billing_status'] == 'full'


# ---------------------------------------------------------------------------
# B111 ScheduleSourceMixin.list_due_schedules
# ---------------------------------------------------------------------------

def test_invoice_list_due_schedules_cross_tenant_isolated(
        tmp_path, monkeypatch):
    from meta.services.customer_invoice import schedule_mixin
    from meta.services.customer_invoice_service import CustomerInvoiceService
    from meta.services.customer_invoice.constants import SCHEDULE_BILLING_KIND

    ds = _ds(tmp_path, 'invoice_due_schedules_tenant.db')
    with ds.transaction():
        ds.execute('CREATE TABLE sales_orders (id INTEGER PRIMARY KEY, '
                   'order_no TEXT, status TEXT, tenant_id INTEGER)')
        ds.execute('CREATE TABLE sales_order_lines (id INTEGER PRIMARY KEY, '
                   'order_id INTEGER, line_no INTEGER, billing_relevance TEXT, '
                   'net_amount REAL, tenant_id INTEGER)')
        ds.execute('CREATE TABLE sales_order_schedules ('
                   'id INTEGER PRIMARY KEY, schedule_no TEXT, line_id INTEGER, '
                   'order_id INTEGER, schedule_kind TEXT, status TEXT, '
                   'billing_status TEXT, promised_date TEXT, '
                   'promised_qty REAL, billing_percent REAL, '
                   'billing_fixed_amount REAL, billed_amount REAL, '
                   'tenant_id INTEGER)')
        ds.execute('CREATE TABLE sales_order_billing_plans ('
                   'id INTEGER PRIMARY KEY, plan_no TEXT, order_line_id INTEGER, '
                   'due_date TEXT, billing_percent REAL, '
                   'billing_fixed_amount REAL, billed_amount REAL, '
                   'billing_status TEXT, tenant_id INTEGER)')
        for tid, oid, lid, sid, pid in ((1, 1, 11, 1, 1), (2, 2, 22, 2, 2)):
            ds.execute("INSERT INTO sales_orders "
                       "(id, order_no, status, tenant_id) "
                       "VALUES (?, ?, 'confirmed', ?)",
                       (oid, 'SO-%s' % tid, tid))
            ds.execute("INSERT INTO sales_order_lines "
                       "(id, order_id, line_no, billing_relevance, net_amount, "
                       "tenant_id) VALUES (?, ?, 1, 'plan', 1000, ?)",
                       (lid, oid, tid))
            ds.execute("INSERT INTO sales_order_schedules "
                       "(id, schedule_no, line_id, order_id, schedule_kind, "
                       "status, billing_status, promised_date, promised_qty, "
                       "billing_percent, billing_fixed_amount, billed_amount, "
                       "tenant_id) "
                       "VALUES (?, ?, ?, ?, ?, 'planned', 'none', "
                       "'2026-11-15', NULL, 50, NULL, 0, ?)",
                       (sid, 'S-%s' % tid, lid, oid,
                        SCHEDULE_BILLING_KIND, tid))
            ds.execute("INSERT INTO sales_order_billing_plans "
                       "(id, plan_no, order_line_id, due_date, billing_percent, "
                       "billing_fixed_amount, billed_amount, billing_status, "
                       "tenant_id) "
                       "VALUES (?, ?, ?, '2026-11-15', 50, NULL, 0, "
                       "'planned', ?)",
                       (pid, 'P-%s' % tid, lid, tid))

    svc = CustomerInvoiceService(data_source=ds)

    monkeypatch.setattr(schedule_mixin, 'is_enabled', lambda flag: False)
    with tenant_scope(1):
        res = svc.list_due_schedules(as_of='2026-11-20')
        assert [i['schedule_id'] for i in res['items']] == [1]
        assert res['total'] == 1
    with tenant_scope(2):
        res = svc.list_due_schedules(as_of='2026-11-20')
        assert [i['schedule_id'] for i in res['items']] == [2]
        assert res['total'] == 1

    monkeypatch.setattr(schedule_mixin, 'is_enabled', lambda flag: True)
    with tenant_scope(1):
        res = svc.list_due_schedules(as_of='2026-11-20')
        assert [i['schedule_id'] for i in res['items']] == [1]
        assert res['total'] == 1
    with tenant_scope(2):
        res = svc.list_due_schedules(as_of='2026-11-20')
        assert [i['schedule_id'] for i in res['items']] == [2]
        assert res['total'] == 1


# ---------------------------------------------------------------------------
# B112 document_extraction.queue
# ---------------------------------------------------------------------------

def test_extraction_queue_claim_requeue_cross_tenant_isolated(tmp_path):
    from meta.core.tenant_context import system_scope
    from meta.services.document_extraction import constants as C
    from meta.services.document_extraction import queue

    ds = _ds(tmp_path, 'extraction_queue_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE attachment_extractions ('
            'id INTEGER PRIMARY KEY, status TEXT, attempts INTEGER, '
            'started_at TEXT, created_at TEXT, error_code TEXT, '
            'error_msg TEXT, finished_at TEXT, tenant_id INTEGER)')
        ds.execute(
            "INSERT INTO attachment_extractions "
            "(id, status, attempts, started_at, created_at, tenant_id) "
            "VALUES (1, ?, 0, NULL, '2026-12-16 10:00:00', 1)",
            (C.STATUS_QUEUED,))
        ds.execute(
            "INSERT INTO attachment_extractions "
            "(id, status, attempts, started_at, created_at, tenant_id) "
            "VALUES (2, ?, 0, NULL, '2026-12-01 10:00:00', 2)",
            (C.STATUS_QUEUED,))
        ds.execute(
            "INSERT INTO attachment_extractions "
            "(id, status, attempts, started_at, created_at, tenant_id) "
            "VALUES (11, ?, 1, '2000-01-01 00:00:00', "
            "'2026-01-01 00:00:00', 1)", (C.STATUS_RUNNING,))
        ds.execute(
            "INSERT INTO attachment_extractions "
            "(id, status, attempts, started_at, created_at, tenant_id) "
            "VALUES (12, ?, 1, '2000-01-01 00:00:00', "
            "'2026-01-01 00:00:00', 2)", (C.STATUS_RUNNING,))

    assert queue.get(ds, 1, tenant_id=1)['id'] == 1
    assert queue.get(ds, 2, tenant_id=1) is None
    assert queue.get(ds, 2, tenant_id=2)['id'] == 2
    assert queue.get(ds, 1, tenant_id=2) is None
    assert queue.get(ds, 2)['id'] == 2

    with tenant_scope(1):
        claimed = queue.claim_next(ds)
        assert claimed['id'] == 1
        assert queue.claim_next(ds) is None
    with tenant_scope(2):
        claimed = queue.claim_next(ds)
        assert claimed['id'] == 2
        assert queue.claim_next(ds) is None

    with tenant_scope(1):
        assert queue.requeue_stale(ds) == 1
    assert ds.query('SELECT status FROM attachment_extractions '
                    'WHERE id = 11')[0]['status'] == C.STATUS_QUEUED
    assert ds.query('SELECT status FROM attachment_extractions '
                    'WHERE id = 12')[0]['status'] == C.STATUS_RUNNING
    with tenant_scope(2):
        assert queue.requeue_stale(ds) == 1
    assert ds.query('SELECT status FROM attachment_extractions '
                    'WHERE id = 12')[0]['status'] == C.STATUS_QUEUED

    with ds.transaction():
        ds.execute(
            "INSERT INTO attachment_extractions "
            "(id, status, attempts, started_at, created_at, tenant_id) "
            "VALUES (21, ?, 1, '2000-01-01 00:00:00', "
            "'2026-01-01 00:00:00', 1)", (C.STATUS_RUNNING,))
        ds.execute(
            "INSERT INTO attachment_extractions "
            "(id, status, attempts, started_at, created_at, tenant_id) "
            "VALUES (22, ?, 1, '2000-01-01 00:00:00', "
            "'2026-01-01 00:00:00', 2)", (C.STATUS_RUNNING,))
    with system_scope('test-extraction-worker'):
        assert queue.requeue_stale(ds) == 2
    assert ds.query('SELECT status FROM attachment_extractions '
                    'WHERE id = 21')[0]['status'] == C.STATUS_QUEUED
    assert ds.query('SELECT status FROM attachment_extractions '
                    'WHERE id = 22')[0]['status'] == C.STATUS_QUEUED

    with ds.transaction():
        ds.execute('UPDATE attachment_extractions SET status = ? '
                   'WHERE id IN (11, 12, 21, 22)', (C.STATUS_CANCELLED,))
        ds.execute(
            "INSERT INTO attachment_extractions "
            "(id, status, attempts, started_at, created_at, tenant_id) "
            "VALUES (31, ?, 0, NULL, '2026-12-16 12:00:00', 1)",
            (C.STATUS_QUEUED,))
        ds.execute(
            "INSERT INTO attachment_extractions "
            "(id, status, attempts, started_at, created_at, tenant_id) "
            "VALUES (32, ?, 0, NULL, '2026-12-16 11:00:00', 2)",
            (C.STATUS_QUEUED,))
    with system_scope('test-extraction-worker'):
        claimed = queue.claim_next(ds)
        assert claimed['id'] == 32


# ---------------------------------------------------------------------------
# B113 access_audit_query_service.query_audit
# ---------------------------------------------------------------------------

def test_access_audit_query_cross_tenant_isolated(tmp_path):
    from meta.services.access_audit_query_service import query_audit

    ds = _ds(tmp_path, 'access_audit_query_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE access_audit_logs ('
            'id INTEGER PRIMARY KEY, tenant_id INTEGER, user_id INTEGER, '
            'user_name TEXT, action TEXT, object_type TEXT, object_id TEXT, '
            'field_name TEXT, purpose_code TEXT, reason TEXT, result TEXT, '
            'deny_reason TEXT, ip_address TEXT, user_agent TEXT, '
            'trace_id TEXT, request_id TEXT, approval_instance_id INTEGER, '
            'created_at TEXT)')
        ds.execute(
            "INSERT INTO access_audit_logs "
            "(id, tenant_id, user_id, action, object_type, result, created_at) "
            "VALUES (1, 1, 7, 'pii_reveal', 'employee', 'success', "
            "'2026-05-01 10:00:00')")
        ds.execute(
            "INSERT INTO access_audit_logs "
            "(id, tenant_id, user_id, action, object_type, result, created_at) "
            "VALUES (2, 2, 8, 'pii_reveal', 'employee', 'success', "
            "'2026-05-02 10:00:00')")

    with tenant_scope(1):
        res = query_audit(ds, tenant_id=1, from_ts='2026-01-01 00:00:00',
                          to_ts='2026-12-31 23:59:59')
        assert res['total'] == 1
        assert [row['id'] for row in res['items']] == [1]
    with tenant_scope(2):
        res = query_audit(ds, tenant_id=2, from_ts='2026-01-01 00:00:00',
                          to_ts='2026-12-31 23:59:59')
        assert res['total'] == 1
        assert [row['id'] for row in res['items']] == [2]


# ---------------------------------------------------------------------------
# B114 OrgContextResolver
# ---------------------------------------------------------------------------

def test_org_context_resolver_cross_tenant_isolated(tmp_path, monkeypatch):
    from meta.services.org_context_resolver import (
        OrgContextResolver, OrgNotResolved,
    )

    # 精简夹具未建 sales_orders 表，验证兼容模式缺表回退语义
    monkeypatch.setenv('TENANT_GUARD_STRICT', '0')
    ds = _ds(tmp_path, 'org_context_resolver_tenant.db')
    with ds.transaction():
        ds.execute('CREATE TABLE projects (id INTEGER PRIMARY KEY, '
                   'org_id INTEGER, tenant_id INTEGER)')
        ds.execute('CREATE TABLE locations (id INTEGER PRIMARY KEY, '
                   'org_id INTEGER, tenant_id INTEGER)')
        ds.execute('CREATE TABLE sales_order_lines ('
                   'id INTEGER PRIMARY KEY, order_id INTEGER, '
                   'plant_location_id INTEGER, tenant_id INTEGER)')
        ds.execute("INSERT INTO projects (id, org_id, tenant_id) "
                   "VALUES (1, 101, 1), (2, 202, 2)")
        ds.execute("INSERT INTO locations (id, org_id, tenant_id) "
                   "VALUES (11, 301, 1), (22, 402, 2)")
        ds.execute("INSERT INTO sales_order_lines "
                   "(id, order_id, plant_location_id, tenant_id) "
                   "VALUES (100, 500, 11, 1), (200, 500, 22, 2), "
                   "(101, 600, 22, 1)")

    resolver = OrgContextResolver(ds)
    with tenant_scope(1):
        assert resolver.from_project(1) == 101
        with pytest.raises(OrgNotResolved):
            resolver.from_project(2)
        assert resolver.from_sales_order_line(
            {'id': 100, 'plant_location_id': 11}) == (301, 11)
        with pytest.raises(OrgNotResolved):
            resolver.from_sales_order_line(
                {'id': 100, 'plant_location_id': 22})
        assert resolver.from_work_order({'order_line_id': 100}) == 301
        assert resolver.from_work_order({'order_id': 500}) == 301
        # 行属租户 1 但库位属租户 2：库位守卫必须拦住，不得串租户取组织
        with pytest.raises(OrgNotResolved):
            resolver.from_work_order({'order_id': 600})
    with tenant_scope(2):
        assert resolver.from_project(2) == 202
        with pytest.raises(OrgNotResolved):
            resolver.from_project(1)
        assert resolver.from_sales_order_line(
            {'id': 200, 'plant_location_id': 22}) == (402, 22)
        with pytest.raises(OrgNotResolved):
            resolver.from_sales_order_line(
                {'id': 200, 'plant_location_id': 11})
        assert resolver.from_work_order({'order_line_id': 200}) == 402
        with pytest.raises(OrgNotResolved):
            resolver.from_work_order({'order_line_id': 100})
        assert resolver.from_work_order({'order_id': 500}) == 402
        with pytest.raises(OrgNotResolved):
            resolver.from_work_order({'order_id': 600})


# ---------------------------------------------------------------------------
# B115 PermissionAuditService.get_user_permission_summary
# ---------------------------------------------------------------------------

def test_permission_audit_summary_cross_tenant_isolated(tmp_path):
    from meta.services.permission_audit_service import PermissionAuditService

    ds = _ds(tmp_path, 'permission_audit_summary_tenant.db')
    with ds.transaction():
        ds.execute('CREATE TABLE permission_sets (id INTEGER PRIMARY KEY, '
                   'code TEXT, name TEXT, description TEXT, is_system INTEGER)')
        ds.execute('CREATE TABLE user_permission_sets ('
                   'id INTEGER PRIMARY KEY, user_id INTEGER, '
                   'permission_set_id INTEGER, tenant_id INTEGER)')
        ds.execute('CREATE TABLE permissions (id INTEGER PRIMARY KEY, '
                   'code TEXT, name TEXT)')
        ds.execute('CREATE TABLE permission_set_permissions ('
                   'id INTEGER PRIMARY KEY, permission_set_id INTEGER, '
                   'permission_id INTEGER)')
        ds.execute("INSERT INTO permission_sets "
                   "(id, code, name, description, is_system) VALUES "
                   "(1, 'role_t1', 'T1', '', 0), (2, 'role_t2', 'T2', '', 0)")
        ds.execute("INSERT INTO permissions (id, code, name) "
                   "VALUES (1, 'perm_t1', 'P1'), (2, 'perm_t2', 'P2')")
        ds.execute("INSERT INTO permission_set_permissions "
                   "(id, permission_set_id, permission_id) "
                   "VALUES (1, 1, 1), (2, 2, 2)")
        ds.execute("INSERT INTO user_permission_sets "
                   "(id, user_id, permission_set_id, tenant_id) "
                   "VALUES (1, 7, 1, 1), (2, 7, 2, 2)")

    svc = PermissionAuditService(ds)
    with tenant_scope(1):
        summary = svc.get_user_permission_summary(7)
        assert {r['id'] for r in summary['roles']} == {1}
        assert {p['code'] for p in summary['function_permissions']} == {'perm_t1'}
    with tenant_scope(2):
        summary = svc.get_user_permission_summary(7)
        assert {r['id'] for r in summary['roles']} == {2}
        assert {p['code'] for p in summary['function_permissions']} == {'perm_t2'}


# ---------------------------------------------------------------------------
# B116 PermissionService（legacy 组织路径）
# ---------------------------------------------------------------------------

def test_permission_service_org_path_cross_tenant_isolated(tmp_path):
    from meta.services.permission_service import PermissionService

    ds = _ds(tmp_path, 'permission_service_org_tenant.db')
    with ds.transaction():
        ds.execute('CREATE TABLE orgs (id INTEGER PRIMARY KEY, code TEXT, '
                   'name TEXT, parent_id INTEGER, tenant_id INTEGER)')
        ds.execute('CREATE TABLE org_members ('
                   'id INTEGER PRIMARY KEY, org_id INTEGER, user_id INTEGER, '
                   'tenant_id INTEGER)')
        ds.execute('CREATE TABLE org_permission_sets ('
                   'id INTEGER PRIMARY KEY, org_id INTEGER, '
                   'permission_set_id INTEGER, tenant_id INTEGER)')
        ds.execute('CREATE TABLE permission_sets (id INTEGER PRIMARY KEY, '
                   'code TEXT, name TEXT, description TEXT, is_system INTEGER)')
        ds.execute('CREATE TABLE permissions (id INTEGER PRIMARY KEY, '
                   'code TEXT, name TEXT)')
        ds.execute('CREATE TABLE permission_set_permissions ('
                   'id INTEGER PRIMARY KEY, permission_set_id INTEGER, '
                   'permission_id INTEGER)')
        ds.execute("INSERT INTO orgs (id, code, name, parent_id, tenant_id) "
                   "VALUES (10, 'org10', 'O10', NULL, 1), "
                   "(20, 'org20', 'O20', NULL, 2)")
        ds.execute("INSERT INTO org_members (id, org_id, user_id, tenant_id) "
                   "VALUES (1, 10, 7, 1), (2, 20, 7, 2)")
        ds.execute("INSERT INTO permission_sets "
                   "(id, code, name, description, is_system) VALUES "
                   "(1, 'r1', 'R1', '', 0), (2, 'r2', 'R2', '', 0), "
                   "(3, 'r3', 'R3', '', 0), (4, 'r4', 'R4', '', 0)")
        ds.execute("INSERT INTO permissions (id, code, name) VALUES "
                   "(1, 'perm_1', 'P1'), (2, 'perm_2', 'P2'), "
                   "(3, 'perm_3', 'P3'), (4, 'perm_4', 'P4')")
        ds.execute("INSERT INTO permission_set_permissions "
                   "(id, permission_set_id, permission_id) VALUES "
                   "(1, 1, 1), (2, 2, 2), (3, 3, 3), (4, 4, 4)")
        ds.execute("INSERT INTO org_permission_sets "
                   "(id, org_id, permission_set_id, tenant_id) VALUES "
                   "(1, 10, 1, 1), (2, 10, 3, 2), "
                   "(3, 20, 2, 2), (4, 20, 4, 1)")

    svc = PermissionService(ds)
    with tenant_scope(1):
        assert [r['id'] for r in svc.get_user_permission_sets(7)] == [1]
        assert svc.get_user_permissions(7) == ['perm_1']
    with tenant_scope(2):
        assert [r['id'] for r in svc.get_user_permission_sets(7)] == [2]
        assert svc.get_user_permissions(7) == ['perm_2']


# ---------------------------------------------------------------------------
# B117 InventoryAgingService.first_received_date_sql
# ---------------------------------------------------------------------------

def test_inventory_aging_first_received_date_sql_cross_tenant_isolated(tmp_path):
    from meta.services.inventory_aging_service import InventoryAgingService

    ds = _ds(tmp_path, 'inventory_aging_first_received_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE inventory_transactions ('
            'id INTEGER PRIMARY KEY, org_id INTEGER, location_id INTEGER, '
            'item_id INTEGER, batch_id INTEGER, stock_status TEXT, '
            'stock_segment_type TEXT, project_id INTEGER, '
            'project_task_id INTEGER, sales_order_line_id INTEGER, '
            'owner_party_id INTEGER, custodian_party_id INTEGER, '
            'direction TEXT, base_qty REAL, transaction_date TEXT, '
            'reversal_of_transaction_id INTEGER, tenant_id INTEGER)')
        ds.execute(
            "INSERT INTO inventory_transactions "
            "(id, org_id, location_id, item_id, batch_id, stock_status, "
            "stock_segment_type, project_id, project_task_id, "
            "sales_order_line_id, owner_party_id, custodian_party_id, "
            "direction, base_qty, transaction_date, "
            "reversal_of_transaction_id, tenant_id) VALUES "
            "(1, 1, 10, 100, 1, 'available', 'owned', 0, 0, 0, 0, 0, "
            "'in', 10, '2026-01-01', NULL, 1)")
        ds.execute(
            "INSERT INTO inventory_transactions "
            "(id, org_id, location_id, item_id, batch_id, stock_status, "
            "stock_segment_type, project_id, project_task_id, "
            "sales_order_line_id, owner_party_id, custodian_party_id, "
            "direction, base_qty, transaction_date, "
            "reversal_of_transaction_id, tenant_id) VALUES "
            "(2, 1, 10, 100, 1, 'available', 'owned', 0, 0, 0, 0, 0, "
            "'in', 5, '2025-12-01', NULL, 2)")

    with tenant_scope(1):
        sql = InventoryAgingService.first_received_date_sql(data_source=ds)
        assert 'tenant_id = ?' in sql
        rows = ds.query(sql, [1, 1, 1, 1])
        assert rows[0]['first_received_date'] == '2026-01-01'
    with tenant_scope(2):
        sql = InventoryAgingService.first_received_date_sql(data_source=ds)
        rows = ds.query(sql, [1, 2, 1, 2])
        assert rows[0]['first_received_date'] == '2025-12-01'
    # 显式 tenant_id 优先于上下文；不传 data_source 保持全局口径（迁移回填）
    sql_t2 = InventoryAgingService.first_received_date_sql(
        data_source=ds, tenant_id=2)
    assert ds.query(sql_t2, [1, 2, 1, 2])[0]['first_received_date'] == '2025-12-01'
    sql_global = InventoryAgingService.first_received_date_sql()
    assert 'tenant_id' not in sql_global
    assert ds.query(sql_global, [1, 1])[0]['first_received_date'] == '2025-12-01'


# B118 reverse_consumption（来源行已消费量）
def test_reverse_consumption_source_line_cross_tenant_isolated(tmp_path):
    from meta.services.reverse_consumption import consumed_qty_for_source_line

    ds = _ds(tmp_path, 'reverse_consumption_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE deliveries (id INTEGER PRIMARY KEY, status TEXT, '
            'source_doc_type TEXT, tenant_id INTEGER)')
        ds.execute(
            'CREATE TABLE delivery_lines (id INTEGER PRIMARY KEY, '
            'delivery_id INTEGER, source_line_id INTEGER, item_id INTEGER, '
            'arrived_qty REAL, tenant_id INTEGER)')
        ds.execute(
            "INSERT INTO deliveries (id, status, source_doc_type, tenant_id) "
            "VALUES (1, 'posted', 'sales_order', 1), (2, 'posted', 'sales_order', 2)")
        ds.execute(
            "INSERT INTO delivery_lines (id, delivery_id, source_line_id, "
            "item_id, arrived_qty, tenant_id) VALUES "
            "(10, 1, 500, 1, 3, 1), (20, 2, 500, 1, 7, 2), "
            "(30, 1, 500, 1, 9, 2)")
    with tenant_scope(1):
        assert consumed_qty_for_source_line(ds, 500) == 3.0
    with tenant_scope(2):
        assert consumed_qty_for_source_line(ds, 500) == 7.0


# B119 SalespersonService.resolve
def test_salesperson_resolve_cross_tenant_isolated(tmp_path):
    from meta.services.salesperson_service import SalespersonService

    ds = _ds(tmp_path, 'salesperson_resolve_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE salespersons (id INTEGER PRIMARY KEY, status TEXT, '
            'tenant_id INTEGER)')
        ds.execute(
            'CREATE TABLE customer_salesperson_assignments (id INTEGER PRIMARY KEY, '
            'customer_account_id INTEGER, salesperson_id INTEGER, '
            'is_primary INTEGER, status TEXT, sales_org_id INTEGER, '
            'valid_from TEXT, valid_to TEXT, tenant_id INTEGER)')
        ds.execute(
            "INSERT INTO salespersons (id, status, tenant_id) VALUES "
            "(11, 'active', 1), (22, 'active', 2), (33, 'active', 1)")
        ds.execute(
            "INSERT INTO customer_salesperson_assignments (id, "
            "customer_account_id, salesperson_id, is_primary, status, "
            "sales_org_id, valid_from, valid_to, tenant_id) VALUES "
            "(1, 500, 33, 1, 'active', NULL, NULL, NULL, 2), "
            "(2, 500, 11, 1, 'active', NULL, NULL, NULL, 1), "
            "(3, 500, 22, 1, 'active', NULL, NULL, NULL, 2)")
    svc = SalespersonService(ds)
    with tenant_scope(1):
        assert svc.resolve(500, None) == 11
    with tenant_scope(2):
        assert svc.resolve(500, None) == 22


# B120 SalesOrderGuardService._has_invoice_refs
def test_sales_order_guard_invoice_refs_cross_tenant_isolated(tmp_path):
    from meta.services.sales_order_guard_service import SalesOrderGuardService

    ds = _ds(tmp_path, 'sales_order_invoice_refs_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE customer_invoices (id INTEGER PRIMARY KEY, '
            'status TEXT, tenant_id INTEGER)')
        ds.execute(
            'CREATE TABLE customer_invoice_lines (id INTEGER PRIMARY KEY, '
            'invoice_id INTEGER, order_line_id INTEGER, schedule_id INTEGER, '
            'tenant_id INTEGER)')
        ds.execute(
            'CREATE TABLE sales_order_schedules (id INTEGER PRIMARY KEY, '
            'line_id INTEGER, tenant_id INTEGER)')
        ds.execute(
            "INSERT INTO customer_invoices (id, status, tenant_id) VALUES "
            "(1, 'posted', 2), (2, 'posted', 1)")
        ds.execute(
            "INSERT INTO customer_invoice_lines (id, invoice_id, order_line_id, "
            "schedule_id, tenant_id) VALUES "
            "(1, 1, 700, NULL, 2), (2, 1, 700, NULL, 1)")
    guard = object.__new__(SalesOrderGuardService)
    guard.ds = ds
    with tenant_scope(1):
        assert guard._has_invoice_refs(700) is False
    with tenant_scope(2):
        assert guard._has_invoice_refs(700) is True


# B121 SupplierUninvoicedInvoiceGenerator._resolve_supplier_account
def test_supplier_account_resolve_cross_tenant_isolated(tmp_path):
    from meta.services.supplier_uninvoiced_actions import (
        SupplierUninvoicedInvoiceGenerator,
    )

    ds = _ds(tmp_path, 'supplier_account_resolve_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE party_relations (id INTEGER PRIMARY KEY, role TEXT, '
            'party2_id INTEGER, tenant_id INTEGER)')
        ds.execute(
            'CREATE TABLE vendor_accounts (id INTEGER PRIMARY KEY, '
            'relation_id INTEGER, tenant_id INTEGER)')
        ds.execute(
            "INSERT INTO party_relations (id, role, party2_id, tenant_id) VALUES "
            "(1, 'vendor', 900, 1), (2, 'vendor', 900, 2)")
        ds.execute(
            'INSERT INTO vendor_accounts (id, relation_id, tenant_id) VALUES '
            '(10, 1, 1), (20, 2, 2)')
    gen = SupplierUninvoicedInvoiceGenerator(ds)
    line = {'supplier_party_id': 900}
    with tenant_scope(1):
        assert gen._resolve_supplier_account(line) == 10
    with tenant_scope(2):
        assert gen._resolve_supplier_account(line) == 20


# B122 PolicyMixin._service_two_way
def test_vendor_invoice_service_two_way_cross_tenant_isolated(tmp_path):
    from meta.services.vendor_invoice_match.policies import PolicyMixin

    class _Policy(PolicyMixin):
        def __init__(self, ds):
            self.ds = ds

    ds = _ds(tmp_path, 'vendor_invoice_two_way_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE purchase_order_schedules (id INTEGER PRIMARY KEY, '
            'line_id INTEGER, schedule_kind TEXT, tenant_id INTEGER)')
        ds.execute(
            'CREATE TABLE purchase_order_lines (id INTEGER PRIMARY KEY, '
            'service_acceptance_required INTEGER, tenant_id INTEGER)')
        ds.execute(
            "INSERT INTO purchase_order_schedules (id, line_id, schedule_kind, "
            "tenant_id) VALUES (300, 400, 'service', 1), "
            "(600, 800, 'service', 2), (301, 801, 'service', 1)")
        ds.execute(
            'INSERT INTO purchase_order_lines (id, service_acceptance_required, '
            'tenant_id) VALUES (400, 0, 1), (800, 0, 2), (801, 0, 2)')
    policy = _Policy(ds)
    with tenant_scope(1):
        assert policy._service_two_way({'schedule_id': 300}) is True
        assert policy._service_two_way({'schedule_id': 301}) is False
        assert policy._service_two_way({'schedule_id': 600}) is False
    with tenant_scope(2):
        assert policy._service_two_way({'schedule_id': 600}) is True
        assert policy._service_two_way({'schedule_id': 300}) is False


# B123 WaveAllocationService._default_staging_location
def test_wave_allocation_staging_location_cross_tenant_isolated(tmp_path):
    from meta.services.wave_allocation_service import WaveAllocationService

    ds = _ds(tmp_path, 'wave_allocation_staging_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE location_classes (id INTEGER PRIMARY KEY, '
            'is_staging INTEGER, tenant_id INTEGER)')
        ds.execute(
            'CREATE TABLE locations (id INTEGER PRIMARY KEY, org_id INTEGER, '
            'location_class_id INTEGER, status TEXT, tenant_id INTEGER)')
        ds.execute(
            'INSERT INTO location_classes (id, is_staging, tenant_id) VALUES '
            '(10, 1, 1), (20, 1, 2)')
        ds.execute(
            "INSERT INTO locations (id, org_id, location_class_id, status, "
            "tenant_id) VALUES (100, 7, 10, 'active', 1), "
            "(200, 7, 20, 'active', 2), (300, 7, 10, 'active', 2)")
    svc = object.__new__(WaveAllocationService)
    svc.ds = ds
    with tenant_scope(1):
        assert svc._default_staging_location(7) == 100
    with tenant_scope(2):
        assert svc._default_staging_location(7) == 200


# B124 OrgScopeService.expand_subtree
def test_org_scope_expand_subtree_cross_tenant_isolated(tmp_path):
    from meta.services.org_scope_service import OrgScopeService

    ds = _ds(tmp_path, 'org_scope_expand_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE orgs (id INTEGER PRIMARY KEY, parent_id INTEGER, '
            'tenant_id INTEGER)')
        ds.execute(
            'INSERT INTO orgs (id, parent_id, tenant_id) VALUES '
            '(1, NULL, 1), (2, 1, 1), (3, NULL, 2), (4, 3, 2), (5, 1, 2)')
    svc = OrgScopeService(ds)
    with tenant_scope(1):
        assert svc.expand_subtree([1]) == {1, 2}
    with tenant_scope(2):
        result = svc.expand_subtree([3])
        assert result == {3, 4}
        assert 2 not in result


# B125 child_task._find_task
def test_child_task_find_cross_tenant_isolated(tmp_path):
    from meta.core.child_task import _find_task

    ds = _ds(tmp_path, 'child_task_find_tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE tasks (id TEXT PRIMARY KEY, biz_key TEXT, '
            'status TEXT, created_at TEXT, tenant_id INTEGER)')
        ds.execute(
            "INSERT INTO tasks (id, biz_key, status, created_at, tenant_id) "
            "VALUES ('t1', 'K1', 'done', '2026-01-01', 1), "
            "('t2', 'K1', 'done', '2026-01-02', 2)")
    with tenant_scope(1):
        row = _find_task(ds, {'biz_key': 'K1'}, line_key=None,
                         excluded=['cancelled'])
        assert row and row['id'] == 't1'
    with tenant_scope(2):
        row = _find_task(ds, {'biz_key': 'K1'}, line_key=None,
                         excluded=['cancelled'])
        assert row and row['id'] == 't2'


def test_all_case_tables_are_tenant_scoped():
    """防夹具误用平台表：上述用例涉及的表必须登记为租户表。"""
    tables = {
        'number_sequences', 'contract_types', 'sales_orders', 'deliveries',
        fos.ORDERS_TABLE, fos.LINES_TABLE, fos.ITEMS_TABLE,
        woc.TASK_TABLE, woc.OPERATION_TABLE, woc.PERMIT_TABLE,
        woc.COMPONENT_TABLE, woc.RESERVATION_TABLE, sdc.TASK_TABLE,
        'inventory_transactions', 'inventory_balances', 'inventory_counts',
        'inventory_reservations', 'purchase_orders', 'purchase_order_lines',
        'purchase_order_schedules', 'shipment_lines', 'parties',
        'customer_accounts', 'party_relations', 'sales_order_lines',
        'work_orders', 'sla_milestones', 'work_order_permits',
        'sla_coverages', 'sla_coverage_rules',
        'serial_numbers', 'serial_transactions', 'document_serial_links',
        'handling_units', 'handling_unit_items',
        'items', 'sales_order_lines', 'tasks', 'warehouse_tasks',
        'customer_invoices', 'shipments',
        'receipts', 'receipt_lines', 'customer_invoice_lines',
        'customer_invoice_schedules',
        'sales_order_schedules', 'fulfillment_order_lines',
        'item_structures', 'item_structure_lines',
        'transfer_orders', 'transfer_order_lines',
        'approval_policies', 'approval_policy_conditions',
        'approval_policy_steps',
        'task_groups', 'transport_handovers',
        'import_staging_rows',
        'service_events', 'fulfillment_orders',
        'fulfillment_pickups', 'fulfillment_pickup_lines',
        'purchase_contracts', 'purchase_contract_schedules',
        'attachments', 'attachment_links',
        'job_definitions', 'job_triggers', 'task_runs',
        'sales_contracts', 'sales_contract_lines', 'sales_contract_schedules',
        'sales_quotations', 'sales_quotation_lines',
        'sales_quotation_conversions', 'demand_allocations',
        'demand_trace_links', 'hu_transactions', 'inventory_issue_lines',
        'store_shifts', 'delivery_lines', 'projects',
        'project_structure_baselines',
        'transport_appointments', 'document_hu_links', 'batches',
        'requisition_lines',
        'attachment_extractions', 'attachment_extraction_fields',
        'locations', 'holds', 'inventory_adjustments',
        'time_entries', 'resources', 'project_tasks',
        'task_events', 'task_exceptions', 'asset_tasks', 'equipment',
        'territories', 'configurations', 'rate_cards', 'rate_card_lines',
        'delivery_slots', 'task_dependencies',
        'work_areas', 'work_order_operations',
        '_sequences', 'fulfillment_source_profiles',
        'control_parameter_defs', 'control_parameter_values',
        'inspection_plan_lines', 'inspection_characteristics',
        'person_identifications', 'inventory_balances',
        'customer_consignment_sites', 'document_serial_links',
        'customer_consignment_consumptions',
        'customer_consignment_consumption_lines',
        'party_addresses', 'addresses',
        'inventory_issues', 'requisitions',
        'rate_records', 'rate_tables', 'rate_types',
        'party_tax_registrations', 'vendor_accounts',
        'vendor_invoice_lines', 'vendor_invoices',
        'doc_flow_edges', 'payment_allocations',
        'sales_order_billing_plans',
        'access_audit_logs', 'user_permission_sets', 'org_permission_sets',
        'org_members', 'orgs',
        'location_classes', 'salespersons', 'customer_salesperson_assignments',
    }
    for table in sorted(tables):
        assert tenancy.is_tenant_scoped(table), f'{table} 必须是租户表'
