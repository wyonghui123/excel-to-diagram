# -*- coding: utf-8 -*-
"""ReceiptPostingMixin —— 由 receipt_service.py 拆分；方法体原样搬迁。"""

import logging
from typing import (
    Any,
    Dict,
    List,
    Optional,
)

from meta.core.delivery.lifecycle import (
    DeliveryStateError,
    advance_milestone,
    delivery_facts,
    load_type_config,
    table_columns,
)
from meta.core.delivery.posting_policy import receipt_plan
from meta.services.receipt.constants import (
    DOC_CATEGORY_RED,
    DOC_CATEGORY_STANDARD,
    INBOUND_EDGE_RULE,
    INVENTORY_DIRECTION_BY_CONTRACT,
    SOURCE_TRANSFER_ORDER,
    SOURCE_UNORDERED,
    SOURCE_WORK_ORDER,
    STATUS_DRAFT,
    STATUS_POSTED,
    UNORDERED_TXN_TYPE,
)
from meta.core.tenant_sql_guard import tenant_scoped_execute, tenant_scoped_query
from meta.services.receipt.common import (
    ReceiptError,
    _blank,
    _header_table,
    _line_table,
    _now,
    _order_line_table,
    _schedule_table,
    _write_header_table,
    _write_line_table,
)

logger = logging.getLogger('meta.services.receipt_service')

class ReceiptPostingMixin:
    """ReceiptPostingMixin。"""

    # ------------------------------------------------------------------ 过账
    def post(self, receipt_id: Any,
             actual_arrival_date: Optional[str] = None) -> Dict[str, Any]:
        """draft → posted：§6 六步（校验 → 分配 → 计划行 → 履约 → 状态 → 审计）。"""
        header = self._require_header(receipt_id)
        facts = delivery_facts(self.ds, receipt_id) or {}
        if header['status'] == STATUS_POSTED or facts.get('posted_at'):
            return {'id': header['id'], 'status': STATUS_POSTED,
                    'idempotent': True, 'order_ids': []}
        if header['status'] != STATUS_DRAFT:
            raise ReceiptError('仅草稿收货单可过账', field_name='status',
                               rule='RC_STATE_INVALID')

        if header.get('source_doc_type') == SOURCE_TRANSFER_ORDER:
            return self._posted(header, self._post_transfer_order(
                header, actual_arrival_date))
        if header.get('source_doc_type') == SOURCE_WORK_ORDER:
            return self._posted(header, self._post_work_order(
                header, actual_arrival_date))
        if header.get('source_doc_type') == SOURCE_UNORDERED:
            return self._posted(header, self._post_unordered(
                header, actual_arrival_date))
        # 逆向契约：过账动作由契约声明（方向 / 库存类型 / 边规则），不写来源分支
        contract = self._resolve_delivery_contract(header)
        if contract:
            if contract.get('line_bo') == 'delivery_line':
                return self._posted(header, self._post_reverse_delivery(
                    header, contract, actual_arrival_date))
            return self._posted(header, self._post_reverse_receipt(
                header, contract, actual_arrival_date))

        doc_type = self._require_document_type(header.get('document_type_id'))
        category = doc_type['document_category']
        if category == DOC_CATEGORY_RED:
            raise ReceiptError(
                '红字收货单不支持独立过账，请走原单红冲',
                field_name='document_type_id', rule='RC_CATEGORY_INVALID')
        # R-RV-15：契约已登记但关闭时，历史草稿也不得落旧路径
        if self._reverse_contract_disabled(
                header.get('source_doc_type'), self._delivery_doc_type(header)):
            raise ReceiptError(
                '该单据类型对应的逆向契约未启用',
                field_name='document_type_id', rule='RV_CONTRACT_DISABLED')
        lines = self._load_lines(receipt_id)
        if not lines:
            raise ReceiptError('收货单没有任何行，禁止过账',
                               field_name='lines', rule='RC_EMPTY')

        now = actual_arrival_date or _now()
        tol = self._tolerance_ratio(header)
        order = self._load_order(header.get('source_doc_id'))
        if order is None:
            raise ReceiptError('来源采购订单不存在', field_name='source_doc_id',
                               rule='RC_ORDER_NOT_FOUND')
        self._assert_category_consistency(order, doc_type)
        self._require_vendor(header)

        # 1. 行校验（R-RC-1 ~ R-RC-4 / R-RC-15 / R-RC-17）
        checked = [self._validate_line(line, order, doc_type, for_post=True)
                   for line in lines]

        # P6a §6.1：序列号录号前置校验（最后一步做写副作用前必须通过）
        self._validate_serial_tracking(header, checked)

        # C14（spec §16.6）：服务采购累计验收金额不得超过订单行额度
        self._assert_service_value_limit(checked)

        order_ids = set()
        for item in checked:
            line = item['line']
            net = item['net']
            schedule = item['schedule']
            order_ids.add(schedule['order_id'])

            # 2. 需求分配（标准单按剩余占比拆）
            if net > 0:
                self._write_allocations(line, header['id'], schedule, net,
                                        tol, now)
            # 3. 计划行条件 UPDATE 原子累加（R-RC-5 唯一判定点）
            self._apply_schedule_receipt(schedule, net, item['rejected'], tol, now)

        # 4. 履约状态派生（唯一写入口）
        from meta.services.purchase_order_fulfillment_service import (
            PurchaseOrderFulfillmentService)
        fulfillment = PurchaseOrderFulfillmentService(self.ds)
        for order_id in sorted(order_ids):
            fulfillment.recompute_order(order_id)

        # 5. 状态置位
        self._mark_lines_posted(header['id'], now)
        self._mark_header_posted(header['id'], actual_arrival_date, now)

        # 5.5 [QUALITY 2026-11-22] 收货建检：同事务、库存分录之前、服务行过滤之后
        #     （§17.13.5-a / T0-25：无库存落点不建单；block 策略抛错即整单回滚）
        self._create_quality_inspections(header, checked)

        # 6. 库存过账（同事务；开关关闭时内部自动跳过）
        #    · standard：入库 RCV_PO，边规则 receipt_line_to_inventory_txn；
        #    · 退货    ：走 `_post_reverse_receipt` / `_post_reverse_delivery`
        #                的逆向契约分支，不会到达此处；
        #    · red     ：不会到达此处（reverse 流程直接置 posted）。
        plan = receipt_plan(is_return=False)
        txns = self._post_receipt_inventory(header, checked, plan.txn_type)
        # DOC_FLOW 阶段 2：收货行 → 入库事务（attach 既有事务）
        self._write_receipt_inbound_edges(
            checked, txns, rule_id=plan.rule_id)

        # P6a §5 register_receipt：建号 / 复用、写 receive 事件与 link、
        # 主档置 in_stores。只处理标准收货；红字 / TO 不走本支路。
        self._register_receipt_serials(header, checked)
        # P6a-2 §11.5：按行 hu_no 建箱 / 装箱（表缺失时自动 no-op）
        self._register_receipt_hus(header)

        logger.info('[receipt] posted id=%s lines=%s',
                    header['id'], len(checked))
        return self._posted(header, {
            'id': header['id'], 'status': STATUS_POSTED,
            'idempotent': False, 'order_ids': sorted(order_ids)})

    def _post_reverse_receipt(self, header: Dict[str, Any],
                              contract: Dict[str, Any],
                              actual_arrival_date: Optional[str] = None,
                              ) -> Dict[str, Any]:
        """逆向契约过账：独立库存事务 + 入库边，不写分配 / 计划行 / 履约（R-RV-11）。"""
        doc_type = self._require_document_type(header.get('document_type_id'))
        expected_category = ((contract.get('category') or {}).get('expected')
                             or DOC_CATEGORY_STANDARD)
        if doc_type['document_category'] != expected_category:
            raise ReceiptError('来源单据类型类别不匹配',
                               field_name='document_type_id',
                               rule='RV_CATEGORY_INVALID')
        lines = self._load_lines(header['id'])
        if not lines:
            raise ReceiptError('收货单没有任何行，禁止过账',
                               field_name='lines', rule='RC_EMPTY')
        checked = [self._validate_reverse_line(line, header, doc_type, contract,
                                               for_post=True)
                   for line in lines]

        now = _now()
        txns = self._post_receipt_inventory(
            header, checked, contract.get('txn_type'), direction='in')
        self._write_receipt_inbound_edges(
            checked, txns, rule_id=(contract.get('edge') or {}).get('rule')
            or INBOUND_EDGE_RULE)
        # [M3 T-18] 退货入库：按来源行锚点登记序列 shipped→returned
        if contract.get('txn_type') == 'RETURN_IN':
            self._register_sales_return_serials(header, checked, txns)

        self._mark_lines_posted(header['id'], now)
        self._mark_header_posted(header['id'], actual_arrival_date, now)
        logger.info('[receipt] reverse posted id=%s contract=%s lines=%s',
                    header['id'], contract.get('id'), len(checked))
        return {'id': header['id'], 'status': STATUS_POSTED,
                'idempotent': False, 'order_ids': []}

    def _post_reverse_delivery(self, header: Dict[str, Any],
                               contract: Dict[str, Any],
                               actual_arrival_date: Optional[str] = None,
                               ) -> Dict[str, Any]:
        """统一交付逆向过账（R-RV-20/22/23）：方向 / 事务 / 边 / 投影取自契约。"""
        doc_type = self._require_document_type(header.get('document_type_id'))
        if self._delivery_doc_type(header) != contract.get('doc_type'):
            raise ReceiptError('来源单据类型类别不匹配',
                               field_name='document_type_id',
                               rule='RV_CATEGORY_INVALID')
        lines = self._load_lines(header['id'])
        if not lines:
            raise ReceiptError('收货单没有任何行，禁止过账',
                               field_name='lines', rule='RC_EMPTY')
        checked = [self._validate_reverse_delivery_line(
            line, header, doc_type, contract)
            for line in lines]
        self._assert_single_source(contract, checked)

        direction = INVENTORY_DIRECTION_BY_CONTRACT.get(
            str(contract.get('direction') or ''), 'in')
        if direction == 'out':
            self._precheck_receipt_return_serials(header)
        txns = self._post_receipt_inventory(
            header, checked, contract.get('txn_type'), direction=direction)
        self._write_receipt_inbound_edges(
            checked, txns,
            rule_id=(contract.get('edge') or {}).get('rule') or INBOUND_EDGE_RULE)
        if direction == 'out':
            self._register_receipt_return_serials(header, txns)
        elif direction == 'in' and contract.get('txn_type') == 'RETURN_IN':
            # [M3 T-18] 销售退货收货：按来源行锚点登记序列 shipped→returned
            self._register_sales_return_serials(header, checked, txns)

        now = _now()
        self._mark_lines_posted(header['id'], now)
        self._mark_header_posted(header['id'], actual_arrival_date, now)
        # R-RV-22：投影按契约声明执行（晚于状态置位，聚合才能看到本单）
        self._run_contract_projections(contract, header, checked)
        logger.info('[receipt] reverse delivery posted id=%s contract=%s lines=%s',
                    header['id'], contract.get('id'), len(checked))
        return {'id': header['id'], 'status': STATUS_POSTED,
                'idempotent': False, 'order_ids': []}

    def _run_contract_projections(self, contract: Dict[str, Any],
                                  header: Dict[str, Any],
                                  checked: List[Dict[str, Any]]) -> None:
        """执行契约 `projections.run`（未识别的投影名忽略，交由统一交付阶段）。"""
        names = (contract.get('projections') or {}).get('run') or []
        if 'recompute_schedule_returned' in names:
            for item in checked:
                schedule_id = (item.get('line') or {}).get('schedule_id')
                if not _blank(schedule_id):
                    self.recompute_schedule_returned(schedule_id)
        if 'recompute_purchase_fulfillment' in names \
                and not _blank(header.get('source_doc_id')):
            from meta.services.purchase_order_fulfillment_service import (
                PurchaseOrderFulfillmentService)
            PurchaseOrderFulfillmentService(self.ds).recompute_order(
                int(header['source_doc_id']))

    def _post_transfer_order(self, header: Dict[str, Any],
                             actual_arrival_date: Optional[str] = None,
                             ) -> Dict[str, Any]:
        """TO 来源过账：净收回写 TO 行（R-TO-9），不写计划行 / 不调 PO 履约。"""
        doc_type = self._require_document_type(header.get('document_type_id'))
        lines = self._load_lines(header['id'])
        if not lines:
            raise ReceiptError('收货单没有任何行，禁止过账',
                               field_name='lines', rule='RC_EMPTY')
        transfer_order = self._load_transfer_order(header.get('source_doc_id'))
        if transfer_order is None:
            raise ReceiptError('来源调拨单不存在', field_name='source_doc_id',
                               rule='RC_TRANSFER_NOT_FOUND')

        checked = [self._validate_transfer_line(line, transfer_order, doc_type,
                                                for_post=True)
                   for line in lines]
        updates = [{'line_id': item['line'].get('source_line_id'),
                    'qty_received': float(item['net']),
                    'qty_rejected': float(item['rejected'])}
                   for item in checked if item['net'] > 0]
        serial_ready = self._serial_ready()
        if serial_ready:
            self._precheck_transfer_receipt_serials(
                transfer_order['id'], header['id'])
        if updates:
            from meta.services.transfer_order_service import (
                TransferOrderError, TransferOrderService)
            try:
                TransferOrderService(self.ds).apply_receipt(
                    transfer_order['id'], updates)
            except TransferOrderError as e:
                raise ReceiptError(e.message, field_name=e.field_name,
                                   rule=e.rule or 'RC_TRANSFER_RECEIVE_FAILED')

        now = actual_arrival_date or _now()
        self._mark_lines_posted(header['id'], now)
        self._mark_header_posted(header['id'], actual_arrival_date, now)

        # 库存入账：[T13b] 在途模式先冲出在途库位，再写 RCV_TO（转入收货库位）
        self._post_transit_arrival(header, checked)
        txns = self._post_receipt_inventory(header, checked, 'RCV_TO')
        self._write_receipt_inbound_edges(checked, txns)
        if serial_ready:
            self._register_transfer_receipt_serials(
                transfer_order['id'], header['id'])
        # P6a-2 §11.5：目标组织侧按行 hu_no 建箱 / 装箱（跨组织=复制结构）
        self._register_receipt_hus(header)

        logger.info('[receipt] posted to id=%s transfer_order=%s lines=%s',
                    header['id'], transfer_order['id'], len(checked))
        return {'id': header['id'], 'status': STATUS_POSTED,
                'idempotent': False, 'order_ids': [],
                'transfer_order_id': transfer_order['id']}

    def _post_work_order(self, header: Dict[str, Any],
                         actual_arrival_date: Optional[str] = None,
                         ) -> Dict[str, Any]:
        """生产工单来源过账：成品入库 + 组件号爆用 + 单父谱系（P6c）。

        不自动关闭工单（D5）；组件只写一条 issue（D4）。
        """
        doc_type = self._require_document_type(header.get('document_type_id'))
        lines = self._load_lines(header['id'])
        if not lines:
            raise ReceiptError('收货单没有任何行，禁止过账',
                               field_name='lines', rule='RC_EMPTY')
        work_order = self._load_work_order(header.get('source_doc_id'))
        if work_order is None:
            raise ReceiptError('来源生产工单不存在', field_name='source_doc_id',
                               rule='RC_WORK_ORDER_INVALID')

        checked = [self._validate_work_order_line(line, work_order, doc_type,
                                                  for_post=True)
                   for line in lines]
        serial_ready = self._serial_ready()
        if serial_ready:
            self._precheck_work_order_serials(work_order['id'], header['id'])

        now = actual_arrival_date or _now()
        self._mark_lines_posted(header['id'], now)
        self._mark_header_posted(header['id'], actual_arrival_date, now)

        txns = self._post_receipt_inventory(header, checked, 'RCV_WO')
        self._write_receipt_inbound_edges(checked, txns)
        if serial_ready:
            self._register_completion_serials(
                work_order['id'], header['id'],
                event_key='receipt:%s:post' % header['id'])
        # P6a-2 §11.5：成品按行 hu_no 装箱（仅成品行，组件在工单侧）
        self._register_receipt_hus(header)
        # INV-2：组件承诺核销统一由 post() 的 receipt.posted 全量派发完成

        logger.info('[receipt] posted work order id=%s work_order=%s lines=%s',
                    header['id'], work_order['id'], len(checked))
        return {'id': header['id'], 'status': STATUS_POSTED,
                'idempotent': False, 'order_ids': [],
                'work_order_id': work_order['id']}

    def _post_unordered(self, header: Dict[str, Any],
                        actual_arrival_date: Optional[str] = None) -> Dict[str, Any]:
        """无单收货过账：只做库存入库，不写计划行 / 需求分配 / 履约派生。

        对标 Oracle unordered receipt 与 SAP 501/511；组织参数 + 物料开关
        在创建与过账两处都校验（防止参数中途被关）。
        """
        doc_type = self._require_document_type(header.get('document_type_id'))
        if doc_type['document_category'] != DOC_CATEGORY_STANDARD:
            raise ReceiptError('无单收货只支持标准单据类型',
                               field_name='document_type_id',
                               rule='RC_DOC_TYPE_INVALID')
        if not self._unordered_enabled(header.get('inventory_org_id')):
            raise ReceiptError('收货库存组织未开启「允许无单收货」参数',
                               field_name='inventory_org_id',
                               rule='RC_UNORDERED_DISABLED')
        lines = self._load_lines(header['id'])
        if not lines:
            raise ReceiptError('收货单没有任何行，禁止过账',
                               field_name='lines', rule='RC_EMPTY')
        checked = [self._validate_unordered_line(line, doc_type, for_post=True)
                   for line in lines]

        now = actual_arrival_date or _now()
        self._mark_lines_posted(header['id'], now)
        self._mark_header_posted(header['id'], actual_arrival_date, now)

        txns = self._post_receipt_inventory(header, checked, UNORDERED_TXN_TYPE)
        self._write_receipt_inbound_edges(checked, txns)
        self._register_receipt_hus(header)

        logger.info('[receipt] posted unordered id=%s lines=%s',
                    header['id'], len(checked))
        return {'id': header['id'], 'status': STATUS_POSTED,
                'idempotent': False, 'order_ids': []}

    def _posted(self, header: Dict[str, Any],
                result: Dict[str, Any]) -> Dict[str, Any]:
        """过账成功后的统一出口：先派发 receipt.posted，再返回结果。"""
        self._dispatch_receipt_posted(header, result)
        return result

    def _dispatch_receipt_posted(self, header: Dict[str, Any],
                                 result: Dict[str, Any]) -> None:
        """广播 receipt.posted（承诺核销 / 资产建卡等订阅方）。

        订阅方异常只降级为告警，不回滚已完成的过账；无 work_order_id 时
        承诺层自行 no-op（payload 不再假设工单来源）。
        """
        payload: Dict[str, Any] = {
            'data_source': self.ds,
            'receipt_id': header.get('id'),
            'source_doc_type': header.get('source_doc_type'),
            'source_doc_id': header.get('source_doc_id'),
            'reversal_of_receipt_id': header.get('reversal_of_receipt_id'),
        }
        work_order_id = result.get('work_order_id')
        if work_order_id:
            payload['work_order_id'] = work_order_id
            payload['completed_qty'] = self._work_order_completed_qty(work_order_id)
        try:
            from meta.services.commitment_handlers import dispatch
            dispatch('receipt.posted', payload)
        except Exception as error:  # noqa: BLE001 - 事件失败不阻断收货过账
            logger.warning('[receipt] receipt.posted 派发失败（跳过）: %s', error)

    def _work_order_completed_qty(self, work_order_id: Any) -> float:
        """累计净完工量：只计已过账且未被红冲的完工收货单。"""
        try:
            rows = tenant_scoped_query(self.ds, 
                'SELECT COALESCE(SUM(COALESCE(l.qty_received, 0) '
                '- COALESCE(l.qty_rejected, 0)), 0) AS qty '
                'FROM %s l JOIN %s r ON r.id = l.receipt_id '
                'WHERE r.source_doc_type = ? AND r.source_doc_id = ? '
                'AND r.status = ? AND r.reversal_of_receipt_id IS NULL'
                % (_line_table(), _header_table()),
                [SOURCE_WORK_ORDER, work_order_id, STATUS_POSTED])
        except Exception as error:  # noqa: BLE001 - 旧库缺列按 0 处理
            logger.warning('[receipt] 汇总工单 %s 完工量失败: %s',
                           work_order_id, error)
            return 0.0
        return float(rows[0].get('qty') or 0) if rows else 0.0

    # ------------------------------------------------ 服务采购额度（C14）
    def _assert_service_value_limit(self, checked: List[Dict[str, Any]]) -> None:
        """服务采购累计验收金额 ≤ 订单行 `service_value_limit`（spec §16.6 / C14）。

        口径：仅有 `schedule_kind='service'` 的验收行参与。
          · 金额口径（G-11）：验收行必须填 accepted_amount，累计已过账验收金额
            + 本单验收金额 ≤ 额度；
          · 数量 / 百分比口径：累计量 = 已过账净收数量（不含本单）+ 本单净收数量，
            金额 = 累计量 × 订单行单价。
        额度列缺失（旧库）/ 未设置额度时 fail-open，不阻断历史数据收货。
        """
        for item in checked:
            schedule = item.get('schedule') or {}
            if str(schedule.get('schedule_kind') or '') != 'service':
                continue
            unit_price, limit, basis = self._service_value_limit(
                item.get('order_line') or {}, schedule)
            line_id = ((item.get('order_line') or {}).get('id')
                       or schedule.get('line_id'))
            if basis == 'amount':
                amount = (item.get('line') or {}).get('accepted_amount')
                if amount is None or _blank(amount):
                    # 行读取列集不含 accepted_amount（receipt_lines 视图列可能未刷新），
                    # 回落到物理行表取金额。
                    amount = self._line_accepted_amount(
                        (item.get('line') or {}).get('id'))
                if amount is None or _blank(amount):
                    raise ReceiptError(
                        '金额口径服务行必须填写验收金额',
                        field_name='accepted_amount',
                        rule='RC_ACCEPTED_AMOUNT_REQUIRED')
                if limit is None:
                    continue
                already = self._posted_service_accepted_amount(line_id)
                total = already + float(amount)
                if total > limit + 1e-4:
                    raise ReceiptError(
                        f'服务验收累计金额 {total:.2f} 超过订单行额度 {limit:.2f}，'
                        '请走采购变更追加额度',
                        field_name='accepted_amount',
                        rule='RC_SERVICE_VALUE_LIMIT')
                continue
            if unit_price is None or limit is None:
                continue
            already = self._posted_service_accepted_qty(line_id)
            total = (already + float(item.get('net') or 0)) * unit_price
            if total > limit + 1e-4:
                raise ReceiptError(
                    f'服务验收累计金额 {total:.2f} 超过订单行额度 {limit:.2f}，'
                    '请走采购变更追加额度',
                    field_name='qty_received', rule='RC_SERVICE_VALUE_LIMIT')

    def _service_value_limit(self, order_line: Dict[str, Any],
                             schedule: Dict[str, Any] = None):
        """取订单行单价 / 额度 / 进度口径；缺列（旧库）时降级。"""
        line_id = (order_line or {}).get('id') or (schedule or {}).get('line_id')
        if _blank(line_id):
            return None, None, 'qty'
        try:
            rows = tenant_scoped_query(self.ds, 
                'SELECT unit_price, service_value_limit, service_progress_basis '
                'FROM %s WHERE id = ?' % _order_line_table(), [line_id])
        except Exception as error:  # noqa: BLE001 - 旧库无 v493 列
            logger.warning('[receipt] 读取服务口径失败（降级）: %s', error)
            return self._service_value_limit_legacy(line_id)
        if not rows:
            return None, None, 'qty'
        row = rows[0] or {}
        basis = str(row.get('service_progress_basis') or 'qty')
        if basis not in ('qty', 'amount', 'percent'):
            basis = 'qty'
        try:
            unit_price = float(row.get('unit_price') or 0)
            limit = float(row.get('service_value_limit'))
        except (TypeError, ValueError):
            return None, None, basis
        return unit_price, limit, basis

    def _service_value_limit_legacy(self, line_id: Any):
        """旧库降级：只有 unit_price / service_value_limit 两列。"""
        try:
            rows = tenant_scoped_query(self.ds, 
                'SELECT unit_price, service_value_limit FROM %s WHERE id = ?'
                % _order_line_table(), [line_id])
        except Exception as error:  # noqa: BLE001 - 旧库无 service_value_limit 列
            logger.warning('[receipt] 读取服务额度失败（跳过 C14）: %s', error)
            return None, None, 'qty'
        if not rows:
            return None, None, 'qty'
        row = rows[0] or {}
        try:
            unit_price = float(row.get('unit_price') or 0)
            limit = float(row.get('service_value_limit'))
        except (TypeError, ValueError):
            return None, None, 'qty'
        return unit_price, limit, 'qty'

    def _line_accepted_amount(self, line_id: Any):
        """收货行验收金额（读物理行表；视图列未刷新时仍可取；缺列返回 None）。"""
        if _blank(line_id):
            return None
        try:
            rows = tenant_scoped_query(self.ds, 
                'SELECT accepted_amount FROM %s WHERE id = ?'
                % _write_line_table(), [line_id])
        except Exception as error:  # noqa: BLE001 - 旧库缺列
            logger.warning('[receipt] 读取验收金额失败: %s', error)
            return None
        return rows[0].get('accepted_amount') if rows else None

    def _posted_service_accepted_amount(self, line_id: Any) -> float:
        """已过账的服务验收金额（不含本单，排除红冲单；缺列按 0）。"""
        if _blank(line_id):
            return 0.0
        try:
            rows = tenant_scoped_query(self.ds, 
                'SELECT COALESCE(SUM(COALESCE(l.accepted_amount, 0)), 0) AS amount '
                'FROM %s l JOIN %s r ON r.id = l.receipt_id '
                'JOIN %s s ON s.id = l.schedule_id '
                "WHERE s.line_id = ? AND s.schedule_kind = 'service' "
                'AND r.status = ? AND r.reversal_of_receipt_id IS NULL'
                % (_line_table(), _header_table(), _schedule_table()),
                [line_id, STATUS_POSTED])
        except Exception as error:  # noqa: BLE001 - 旧库缺列按 0 处理
            logger.warning('[receipt] 汇总服务验收金额失败: %s', error)
            return 0.0
        return float(rows[0].get('amount') or 0) if rows else 0.0

    def _posted_service_accepted_qty(self, line_id: Any) -> float:
        """已过账的服务验收净收数量（不含本单，排除红冲单）。"""
        if _blank(line_id):
            return 0.0
        try:
            rows = tenant_scoped_query(self.ds, 
                'SELECT COALESCE(SUM(COALESCE(l.qty_received, 0) '
                '- COALESCE(l.qty_rejected, 0)), 0) AS qty '
                'FROM %s l JOIN %s r ON r.id = l.receipt_id '
                'JOIN %s s ON s.id = l.schedule_id '
                "WHERE s.line_id = ? AND s.schedule_kind = 'service' "
                'AND r.status = ? AND r.reversal_of_receipt_id IS NULL'
                % (_line_table(), _header_table(), _schedule_table()),
                [line_id, STATUS_POSTED])
        except Exception as error:  # noqa: BLE001 - 旧库缺列 / 缺表按 0 处理
            logger.warning('[receipt] 汇总服务验收量失败: %s', error)
            return 0.0
        return float(rows[0].get('qty') or 0) if rows else 0.0

    def _mark_lines_posted(self, delivery_id: Any, now: str) -> None:
        """行过账：posted_qty = 到货量 - 拒收量（净收）。"""
        tenant_scoped_execute(self.ds, 
            'UPDATE %s SET status = ?, '
            'posted_qty = COALESCE(arrived_qty, 0) - COALESCE(rejected_qty, 0), '
            'updated_at = ? WHERE delivery_id = ? AND status = ?'
            % _write_line_table(),
            [STATUS_POSTED, now, delivery_id, STATUS_DRAFT])

    def _mark_header_posted(self, delivery_id: Any,
                            actual_arrival_date: Optional[str],
                            now: str) -> None:
        """写里程碑时间戳并按 `derive_status` 派生抬头状态（T4 §12.4）。

        `posted` 事实按方向落 `posted_in_at` / `posted_out_at`；
        旧夹具缺 `deliveries` 列时逐列降级。
        """
        facts = delivery_facts(self.ds, delivery_id) or {}
        columns = table_columns(self.ds, _write_header_table())
        direction = str(facts.get('direction') or 'inbound')
        fields = {
            'arrived_at': (actual_arrival_date or facts.get('arrived_at')
                           or facts.get('planned_date') or now),
            'posted_at': facts.get('posted_at') or now,
        }
        if direction in ('inbound', 'internal') and 'posted_in_at' in columns:
            fields['posted_in_at'] = facts.get('posted_in_at') or now
        if direction in ('outbound', 'internal') and 'posted_out_at' in columns:
            fields['posted_out_at'] = facts.get('posted_out_at') or now
        cfg = load_type_config(self.ds, facts.get('document_type_id'),
                               facts.get('doc_type'), direction=direction)
        try:
            advance_milestone(self.ds, delivery_id, fields, cfg=cfg,
                              allowed_from=(STATUS_DRAFT,))
        except DeliveryStateError as error:
            raise ReceiptError('仅草稿收货单可过账', field_name='status',
                               rule='RC_STATE_INVALID') from error
