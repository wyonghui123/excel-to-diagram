# -*- coding: utf-8 -*-
"""ReceiptPrepareMixin —— 由 receipt_service.py 拆分；方法体原样搬迁。"""

from typing import (
    Any,
    Dict,
    Optional,
)

from meta.services.receipt.constants import (
    DOC_CATEGORY_RED,
    DOC_CATEGORY_RETURN,
    DOC_CATEGORY_STANDARD,
    REVERSE_MODE_PARAM,
    REVERSE_MODE_RECEIPT,
    REVERSE_MODE_SHIPMENT,
    SOURCE_PURCHASE_ORDER,
    SOURCE_SUPPORTED,
    SOURCE_TRANSFER_ORDER,
    SOURCE_UNORDERED,
    SOURCE_WORK_ORDER,
    STATUS_POSTED,
    UNORDERED_REASONS,
)
from meta.services.receipt.common import (
    ReceiptError,
    _blank,
)

class ReceiptPrepareMixin:
    """ReceiptPrepareMixin。"""

    # ------------------------------------------------------------------ 创建
    def prepare_header(self, header: Dict[str, Any]):
        """创建前归一化抬头：来源 / 日期 / 单据类型 / 默认值 / 取号。

        返回 `(header, order, doc_type)`。R-RC-8：取号在本方法内、
        调用方开事务之前完成。BO crud_create 与 action 建单共用本方法，
        避免「默认值 + 取号」在两侧各写一遍。
        """
        header = dict(header or {})
        source_type = header.get('source_doc_type') or SOURCE_PURCHASE_ORDER
        if source_type == SOURCE_TRANSFER_ORDER:
            return self.prepare_transfer_header(header)
        if source_type == SOURCE_WORK_ORDER:
            return self.prepare_work_order_header(header)
        if source_type == SOURCE_UNORDERED:
            return self.prepare_unordered_header(header)
        # 逆向契约：来源类型只决定装配哪个实例，方向 / 库存类型 / 边规则取自契约
        delivery_doc_type = self._delivery_doc_type(header)
        contract = self._resolve_reverse_contract(source_type, delivery_doc_type)
        if contract:
            if contract.get('line_bo') == 'delivery_line':
                return self.prepare_reverse_delivery_header(header, contract)
            return self.prepare_reverse_header(header, contract)
        # R-RV-15：契约已登记但关闭时禁止落旧路径
        if self._reverse_contract_disabled(source_type, delivery_doc_type):
            raise ReceiptError(
                '该单据类型对应的逆向契约未启用',
                field_name='document_type_id', rule='RV_CONTRACT_DISABLED')
        if source_type not in SOURCE_SUPPORTED:
            raise ReceiptError(
                '来源单据类型 %s 暂不支持收货' % source_type,
                field_name='source_doc_type', rule='RC_SOURCE_UNSUPPORTED')

        receipt_date = header.get('receipt_date')
        if _blank(receipt_date):
            raise ReceiptError('收货日期必填', field_name='receipt_date',
                               rule='RC_DATE_REQUIRED')

        order = self._load_order(header.get('source_doc_id'))
        if order is None:
            raise ReceiptError('来源采购订单不存在', field_name='source_doc_id',
                               rule='RC_ORDER_NOT_FOUND')

        doc_type = self._require_document_type(header.get('document_type_id'))
        if doc_type['document_category'] == DOC_CATEGORY_RED \
                and _blank(header.get('reversal_of_receipt_id')):
            raise ReceiptError('红字收货单必须引用原单',
                               field_name='reversal_of_receipt_id',
                               rule='RC_DOC_TYPE_INVALID')
        # D13：类别一致性在建单阶段即校验（红字单除外）
        self._assert_category_consistency(order, doc_type)

        header = self._apply_header_defaults(header, order)
        receipt_no = header.get('receipt_no') or self.allocate_receipt_no(
            doc_type['id'], receipt_date)
        if _blank(receipt_no):
            raise ReceiptError('单据类型未绑定编号序列，无法生成收货单号',
                               field_name='receipt_no', rule='RC_NUMBER_REQUIRED')
        header['receipt_no'] = receipt_no
        return header, order, doc_type

    # ------------------------------------------------------ 逆向契约（R-RV）
    def _resolve_reverse_contract(self, source_type: Any,
                                  doc_type: Any = None):
        """按来源类型 / 交付 doc_type 取启用的逆向契约。

        旧对象（receipt_line）按 `source_doc_type` 判别；统一交付对象
        （delivery_line）按 `doc_type` 判别（spec-purchase-return §0 契约键）。
        """
        from meta.services.reverse_policy_service import resolve_reverse_contract
        contract = resolve_reverse_contract('receipt_line', source_type)
        if contract is None and not _blank(doc_type):
            contract = resolve_reverse_contract('delivery_line', doc_type)
        return contract

    def _delivery_doc_type(self, header: Dict[str, Any]) -> Optional[str]:
        """由收货单据派生统一交付 doc_type（与入库写入口同一映射）。"""
        if _blank(header.get('document_type_id')):
            return None
        try:
            return self._delivery_fields(header)[0]
        except ReceiptError:
            return None

    def _resolve_delivery_contract(self, header: Dict[str, Any]):
        """统一交付逆向契约：判别键 = 交付 doc_type（不写来源分支）。"""
        return self._resolve_reverse_contract(
            header.get('source_doc_type'), self._delivery_doc_type(header))

    def _reverse_contract_disabled(self, source_type: Any,
                                   doc_type: Any = None) -> bool:
        """契约已登记但 `enabled=false`（R-RV-15：区分未登记与契约关闭）。"""
        from meta.services.reverse_policy_service import resolve_reverse_contract
        contract = resolve_reverse_contract(
            'receipt_line', source_type, enabled_only=False)
        if contract is None and not _blank(doc_type):
            contract = resolve_reverse_contract(
                'delivery_line', doc_type, enabled_only=False)
        return contract is not None

    def _sales_return_receipt_mode(self) -> str:
        """读取逆向开关；未配置 / 参数缺失时回落现状（发运确认即入库）。"""
        try:
            from meta.services.control_parameter_service import (
                ControlParameterResolver)
            value = ControlParameterResolver(self.ds).resolve(
                REVERSE_MODE_PARAM, {})
        except Exception:  # noqa: BLE001 - 参数表缺失时保持现状
            return REVERSE_MODE_SHIPMENT
        value = str(value or '').strip().lower()
        return value or REVERSE_MODE_SHIPMENT

    def prepare_reverse_header(self, header: Dict[str, Any],
                               contract: Dict[str, Any]):
        """逆向来源抬头归一化（本期实例：销售退货收货）。

        返回 `(header, source_doc, doc_type)`。
        """
        header = dict(header or {})
        # R-RV-0：切换前不允许用收货单承接
        if self._sales_return_receipt_mode() != REVERSE_MODE_RECEIPT:
            raise ReceiptError(
                '当前模式不支持销售退货收货（请先将控制参数 %s 切为 %s）'
                % (REVERSE_MODE_PARAM, REVERSE_MODE_RECEIPT),
                field_name='source_doc_type', rule='RV_MODE_DISABLED')

        receipt_date = header.get('receipt_date')
        if _blank(receipt_date):
            raise ReceiptError('收货日期必填', field_name='receipt_date',
                               rule='RC_DATE_REQUIRED')

        doc_type = self._require_document_type(header.get('document_type_id'))
        # R-RV-1：方向由契约声明；本实例要求标准类别（return 类别已被采购退货占用）
        expected_category = ((contract.get('category') or {}).get('expected')
                             or DOC_CATEGORY_STANDARD)
        if doc_type['document_category'] != expected_category:
            raise ReceiptError(
                '来源文档只允许使用 %s 类别收货' % expected_category,
                field_name='document_type_id', rule='RV_CATEGORY_INVALID')

        source_doc_id = header.get('source_doc_id')
        # R-RV-2：来源必须是已过账的退货发运单
        shipment = self._load_reverse_shipment(source_doc_id)
        if shipment is None \
                or shipment.get('document_category') != DOC_CATEGORY_RETURN \
                or str(shipment.get('status')) != STATUS_POSTED:
            raise ReceiptError(
                '退货发运单不存在或尚未发运确认',
                field_name='source_doc_id', rule='RV_SHIPMENT_INVALID')

        order = self._load_sales_order(shipment.get('order_id'))
        if order is None:
            raise ReceiptError('退货发运单关联的销售订单不存在',
                               field_name='source_doc_id',
                               rule='RV_ORDER_NOT_FOUND')

        # R-RV-4：收货客户必须与原销售订单客户一致
        expected_party = order.get('ship_to_party_id')
        if not _blank(header.get('received_from_party_id')) \
                and str(header.get('received_from_party_id')) != str(expected_party):
            raise ReceiptError('收货客户与原销售订单不一致',
                               field_name='received_from_party_id',
                               rule='RV_PARTY_MISMATCH')
        header['received_from_party_id'] = expected_party
        header['supplier_party_id'] = None
        header['source_doc_no'] = shipment.get('delivery_no')
        header['org_id'] = order.get('org_id')
        header['inventory_org_id'] = header.get('inventory_org_id') or order.get('org_id')
        header['purchase_org_id'] = None
        # 本期默认：收货库位 = 发运库位（跨组织退货暂不定义）
        header['deliver_to_location_id'] = (
            header.get('deliver_to_location_id')
            or shipment.get('ship_from_location_id'))

        receipt_no = header.get('receipt_no') or self.allocate_receipt_no(
            doc_type['id'], receipt_date)
        if _blank(receipt_no):
            raise ReceiptError('单据类型未绑定编号序列，无法生成收货单号',
                               field_name='receipt_no', rule='RC_NUMBER_REQUIRED')
        header['receipt_no'] = receipt_no
        return header, shipment, doc_type

    @staticmethod
    def _reason_required(contract: Dict[str, Any],
                         doc_type: Dict[str, Any]) -> bool:
        """按契约 `reason.required_when` 判定是否必填（本期支持 doc_type 判别）。"""
        reason = contract.get('reason') or {}
        condition = str(reason.get('required_when') or '').strip()
        if not condition:
            return False
        if '=' not in condition:
            return True
        key, value = [part.strip() for part in condition.split('=', 1)]
        if key == 'doc_type':
            return value == str(contract.get('doc_type') or '')
        if key == 'document_category':
            return value == str(doc_type.get('document_category') or '')
        return False

    def prepare_reverse_delivery_header(self, header: Dict[str, Any],
                                        contract: Dict[str, Any]):
        """统一交付逆向抬头归一化（本期实例：采购退货出库）。

        R-RV-15：仅当契约启用时装配（禁用时 resolve 返回空，落到旧路径）；
        R-RV-16：交付 doc_type / 方向来自契约与单据类型单一映射；
        R-RV-25：退货原因按 `reason.required_when` 校验。
        返回 `(header, order, doc_type)`。
        """
        header = dict(header or {})
        doc_type = self._require_document_type(header.get('document_type_id'))
        if self._delivery_doc_type(header) != contract.get('doc_type'):
            raise ReceiptError(
                '该单据类型不能装配 %s 契约' % contract.get('id'),
                field_name='document_type_id', rule='RV_CATEGORY_INVALID')

        receipt_date = header.get('receipt_date')
        if _blank(receipt_date):
            raise ReceiptError('收货日期必填', field_name='receipt_date',
                               rule='RC_DATE_REQUIRED')

        reason = contract.get('reason') or {}
        reason_field = reason.get('field') or 'reason_code'
        if self._reason_required(contract, doc_type) \
                and _blank(header.get(reason_field)):
            raise ReceiptError('退货原因为空', field_name=reason_field,
                               rule='RV_REASON_REQUIRED')

        header_field = ((contract.get('reference') or {}).get('header_field')
                        or 'source_doc_id')
        order = self._load_order(header.get(header_field))
        if order is None:
            raise ReceiptError('来源单据不存在', field_name=header_field,
                               rule='RC_ORDER_NOT_FOUND')
        self._assert_category_consistency(order, doc_type)

        header = self._apply_header_defaults(header, order)
        # 对手方由契约声明（采购退货：to=供应商；from=本组织）
        party_field = (contract.get('party') or {}).get('field')
        if party_field:
            header[party_field] = (order.get('supplier_party_id')
                                   or header.get(party_field))
        header['supplier_party_id'] = None
        header['received_from_party_id'] = None

        receipt_no = header.get('receipt_no') or self.allocate_receipt_no(
            doc_type['id'], receipt_date)
        if _blank(receipt_no):
            raise ReceiptError('单据类型未绑定编号序列，无法生成收货单号',
                               field_name='receipt_no', rule='RC_NUMBER_REQUIRED')
        header['receipt_no'] = receipt_no
        return header, order, doc_type

    def prepare_transfer_header(self, header: Dict[str, Any]):
        """调拨单来源抬头归一化（spec §7.2 字段映射）。

        返回 `(header, transfer_order, doc_type)`；来源机构 / 收货库位等只读字段
        由调拨单推导，采购专属字段（`purchase_org_id` / `supplier_party_id`）置空。
        """
        header = dict(header or {})
        receipt_date = header.get('receipt_date')
        if _blank(receipt_date):
            raise ReceiptError('收货日期必填', field_name='receipt_date',
                               rule='RC_DATE_REQUIRED')

        transfer_order = self._load_transfer_order(header.get('source_doc_id'))
        if transfer_order is None:
            raise ReceiptError('来源调拨单不存在', field_name='source_doc_id',
                               rule='RC_TRANSFER_NOT_FOUND')

        doc_type = self._require_document_type(header.get('document_type_id'))
        if doc_type['document_category'] == DOC_CATEGORY_RED \
                and _blank(header.get('reversal_of_receipt_id')):
            raise ReceiptError('红字收货单必须引用原单',
                               field_name='reversal_of_receipt_id',
                               rule='RC_DOC_TYPE_INVALID')

        header['source_doc_type'] = SOURCE_TRANSFER_ORDER
        header['source_doc_id'] = transfer_order['id']
        header['source_doc_no'] = transfer_order.get('transfer_order_no')
        header['org_id'] = transfer_order.get('legal_entity_id')
        header['purchase_org_id'] = None
        header['supplier_party_id'] = None
        header['deliver_to_location_id'] = transfer_order.get('to_location_id')
        # TBD-6：收货库存组织 = 调拨单收货组织（与法人 org_id 正交）
        header['inventory_org_id'] = transfer_order.get('to_org_id')
        self._validate_inventory_org(header)
        # TBD-7：收货库位所属组织（org_id 非空时）须等于收货库存组织
        self._validate_location_org(header)
        receipt_no = header.get('receipt_no') or self.allocate_receipt_no(
            doc_type['id'], receipt_date)
        if _blank(receipt_no):
            raise ReceiptError('单据类型未绑定编号序列，无法生成收货单号',
                               field_name='receipt_no', rule='RC_NUMBER_REQUIRED')
        header['receipt_no'] = receipt_no
        return header, transfer_order, doc_type

    def prepare_work_order_header(self, header: Dict[str, Any]):
        """生产工单来源抬头归一化（P6c D1/D2）。

        工单无库存组织 / 收货库位字段，必须由收货单表头显式提供；
        采购专属字段置空。返回 `(header, work_order, doc_type)`。
        """
        header = dict(header or {})
        receipt_date = header.get('receipt_date')
        if _blank(receipt_date):
            raise ReceiptError('收货日期必填', field_name='receipt_date',
                               rule='RC_DATE_REQUIRED')

        work_order = self._load_work_order(header.get('source_doc_id'))
        if work_order is None:
            raise ReceiptError('来源生产工单不存在', field_name='source_doc_id',
                               rule='RC_WORK_ORDER_INVALID')
        if str(work_order.get('order_type') or '').strip().lower() != 'production':
            raise ReceiptError('来源工单不是生产工单', field_name='source_doc_id',
                               rule='RC_WORK_ORDER_INVALID')
        status = str(work_order.get('status') or '').strip().lower()
        if status not in ('new', 'in progress'):
            raise ReceiptError(
                '工单状态 %s 不允许完工收货' % work_order.get('status'),
                field_name='source_doc_id', rule='RC_WORK_ORDER_INVALID')

        doc_type = self._require_document_type(header.get('document_type_id'))
        if doc_type['document_category'] == DOC_CATEGORY_RED \
                and _blank(header.get('reversal_of_receipt_id')):
            raise ReceiptError('红字收货单必须引用原单',
                               field_name='reversal_of_receipt_id',
                               rule='RC_DOC_TYPE_INVALID')

        header['source_doc_type'] = SOURCE_WORK_ORDER
        header['source_doc_id'] = work_order['id']
        header['source_doc_no'] = work_order.get('work_order_no')
        header['purchase_org_id'] = None
        header['supplier_party_id'] = None
        if _blank(header.get('inventory_org_id')):
            raise ReceiptError('完工收货单必须指定库存组织',
                               field_name='inventory_org_id',
                               rule='RC_WORK_ORDER_ORG_REQUIRED')
        if _blank(header.get('deliver_to_location_id')):
            raise ReceiptError('完工收货单必须指定收货库位',
                               field_name='deliver_to_location_id',
                               rule='RC_WORK_ORDER_LOCATION_REQUIRED')
        self._validate_inventory_org(header)
        self._validate_location_org(header)
        receipt_no = header.get('receipt_no') or self.allocate_receipt_no(
            doc_type['id'], receipt_date)
        if _blank(receipt_no):
            raise ReceiptError('单据类型未绑定编号序列，无法生成收货单号',
                               field_name='receipt_no', rule='RC_NUMBER_REQUIRED')
        header['receipt_no'] = receipt_no
        return header, work_order, doc_type

    def prepare_unordered_header(self, header: Dict[str, Any]):
        """无单收货抬头归一化（对标 Oracle unordered receipt / SAP 501 511）。

        不引用任何上游单据：`source_doc_id` 固定为 0；必须显式提供收货组织、
        收货库位、收货来源方与原因；组织参数 `allow_unordered_receipt` 必须开启。
        返回 `(header, None, doc_type)`。
        """
        header = dict(header or {})
        receipt_date = header.get('receipt_date')
        if _blank(receipt_date):
            raise ReceiptError('收货日期必填', field_name='receipt_date',
                               rule='RC_DATE_REQUIRED')

        doc_type = self._require_document_type(header.get('document_type_id'))
        if doc_type['document_category'] != DOC_CATEGORY_STANDARD:
            raise ReceiptError('无单收货只支持标准单据类型',
                               field_name='document_type_id',
                               rule='RC_DOC_TYPE_INVALID')

        for field_name, label in (
                ('org_id', '收货方法人'),
                ('inventory_org_id', '收货库存组织'),
                ('deliver_to_location_id', '收货库位'),
                ('received_from_party_id', '收货来源方')):
            if _blank(header.get(field_name)):
                raise ReceiptError('无单收货必须指定%s' % label,
                                   field_name=field_name,
                                   rule='RC_UNORDERED_FIELD_REQUIRED')
        reason = str(header.get('reason_code') or '').strip()
        if not reason:
            raise ReceiptError('无单收货必须填写收货原因',
                               field_name='reason_code',
                               rule='RC_UNORDERED_FIELD_REQUIRED')
        if reason not in UNORDERED_REASONS:
            raise ReceiptError('收货原因取值非法', field_name='reason_code',
                               rule='RC_UNORDERED_REASON_INVALID')
        if not self._unordered_enabled(header.get('inventory_org_id')):
            raise ReceiptError('收货库存组织未开启「允许无单收货」参数',
                               field_name='inventory_org_id',
                               rule='RC_UNORDERED_DISABLED')
        self._assert_location_active(header.get('deliver_to_location_id'))

        header['source_doc_type'] = SOURCE_UNORDERED
        header['source_doc_id'] = 0
        header['source_doc_no'] = None
        header['purchase_org_id'] = None
        header['supplier_party_id'] = None
        header['reason_code'] = reason
        self._validate_inventory_org(header)
        self._validate_location_org(header)
        receipt_no = header.get('receipt_no') or self.allocate_receipt_no(
            doc_type['id'], receipt_date)
        if _blank(receipt_no):
            raise ReceiptError('单据类型未绑定编号序列，无法生成收货单号',
                               field_name='receipt_no', rule='RC_NUMBER_REQUIRED')
        header['receipt_no'] = receipt_no
        return header, None, doc_type
