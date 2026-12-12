# -*- coding: utf-8 -*-
"""建草稿（M4 T4-2 / T4-3）：V-DE-01..16 预检 + 单事务建 vendor_invoice 草稿。

门禁口径（spec §5.4 / §6）：

- 预检实时计算、不落库；``PrecheckResult.details`` 只含
  ``warnings`` / ``blocking`` / ``confidence_avg``。
- 阻断项一律抛 ``DraftError``；金额 / 日期 / 票号类只产生 warning。
- 供应商、购买方组织、币种必须唯一命中；0 命中或多命中一律阻断（S-08 / S-09）。
- 号码预取在事务外，头 + 行 + 回写 ``draft_target_*`` 同一事务（plan §6.4）。
- 红字发票 P1 不建草稿（V-DE-11），走原蓝票业务流程。

错误码复用 constants.ERROR_CODES；币种 / 票种「无法唯一判定」统一使用
``ambiguous_value``（该码在 plan 冻结清单内）。
"""

import json
import logging
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

from meta.core.meta_repository import MetaRepository
from meta.core.metadata_resolver import MetadataResolver
from meta.core.parameter_reader import read_parameter
from meta.core.rounding import round_amount
from meta.core.tenant_sql_guard import tenant_condition
from meta.services.document_extraction import confidence as confidence_mod
from meta.services.document_extraction import constants as C
from meta.services.document_extraction import identity, queue, resolvers
from meta.services.document_extraction.types import PrecheckResult
from meta.services.vendor_invoice_match_service import (
    MATCH_UNMATCHED,
    VendorInvoiceMatchService,
    normalize_supplier_invoice_no,
)

logger = logging.getLogger(__name__)

TABLE = queue.TABLE
FIELD_TABLE = queue.FIELD_TABLE

DRAFT_TARGET_TYPE = C.DOC_TARGET_VENDOR_INVOICE
DOC_STATUS_DRAFT = 'draft'
TYPE_SCOPE_BO = C.DOC_TARGET_VENDOR_INVOICE
TYPE_CODE_INVOICE = 'VENDOR_INVOICE'
DEFAULT_MATCH_MODE = 'po_based'
DEFAULT_MATCH_PRICING_MODE = 'manual'

#: V-DE-01 / V-DE-02 金额容差（默认值；可由控制参数按租户 / 组织覆盖）
AMOUNT_TOLERANCE = Decimal('0.02')
LINES_TOLERANCE_RATE = Decimal('0.01')
LINES_TOLERANCE_MAX = Decimal('0.5')


def _param_decimal(ds, code: str, default: Decimal) -> Decimal:
    """读取容差类控制参数；缺失 / 非法时回退默认值（与原常量行为一致）。"""
    try:
        return Decimal(str(read_parameter(ds, code, default) or default))
    except (InvalidOperation, ValueError):
        return default

#: V-DE-03 票号长度
INVOICE_NO_MIN_LENGTH = 8
INVOICE_NO_MAX_LENGTH = 20

WARN_LINES_TOTAL = 'lines_total_mismatch'
WARN_INVOICE_NO = 'invoice_no_suspect'
WARN_DATE_FUTURE = 'invoice_date_future'
WARN_BUYER_MISMATCH = 'buyer_mismatch'
WARN_DUPLICATE = 'duplicate_invoice_suspected'
WARN_TYPE_LOW = 'type_low_confidence'
WARN_ALREADY_USED = 'invoice_already_used'

NON_ACTIVE_STATUSES = ('cancelled', 'reversed')

_CREDIT_CODE_CHARS = '0123456789ABCDEFGHJKLMNPQRTUWXY'
_CREDIT_CODE_WEIGHTS = (1, 3, 9, 27, 19, 26, 16, 17, 20, 29, 25, 13, 8, 24, 10, 30, 28)


class DraftError(Exception):
    """建草稿阻断（api_service 转统一错误体）。"""

    def __init__(self, code: str, message: str, status: int = 400,
                 details: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.details = details or {}


# ------------------------------------------------------------------ 基础工具

def _rows(ds, sql: str, params: Tuple[Any, ...] = ()) -> List[Dict[str, Any]]:
    cursor = ds.execute(sql, params)
    try:
        rows = cursor.fetchall()
        columns = [item[0] for item in (cursor.description or [])]
    finally:
        close = getattr(cursor, 'close', None)
        if callable(close):
            close()
    return [dict(zip(columns, row)) for row in rows]


def _num(value: Any) -> Optional[Decimal]:
    if value is None:
        return None
    if isinstance(value, (int, float, Decimal)):
        return Decimal(str(value))
    text = str(value).strip().replace(',', '').replace(' ', '')
    text = text.replace('¥', '').replace('￥', '').replace('%', '')
    if not text:
        return None
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def _float(value: Optional[Decimal]) -> Optional[float]:
    return None if value is None else float(value)


def _q(value: Decimal) -> Decimal:
    return round_amount(value, 2)


def _parse_date(value: Any) -> Optional[date]:
    text = str(value or '').strip()[:10]
    for fmt in ('%Y-%m-%d', '%Y/%m/%d', '%Y.%m.%d', '%Y%m%d'):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _normalize_date(value: Any) -> Optional[str]:
    parsed = _parse_date(value)
    return parsed.isoformat() if parsed else None


def _json(value: Any) -> Dict[str, Any]:
    if isinstance(value, dict):
        return value
    if not value:
        return {}
    try:
        data = json.loads(value)
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _tax_no_valid(value: Any) -> bool:
    """18 位统一社会信用代码（GB32100 校验位）或 15 位老税号。"""
    code = str(value or '').strip().upper().replace(' ', '').replace('-', '')
    if len(code) == 15 and code.isdigit():
        return True
    if len(code) != 18 or any(ch not in _CREDIT_CODE_CHARS for ch in code):
        return False
    total = sum(_CREDIT_CODE_CHARS.index(ch) * weight
                for ch, weight in zip(code[:17], _CREDIT_CODE_WEIGHTS))
    check = 31 - total % 31
    if check == 31:
        check = 0
    return _CREDIT_CODE_CHARS[check] == code[17]


# ------------------------------------------------------------------ 字段装载

def _field_rows(ds, extraction_id: int, tenant_id: int) -> List[Dict[str, Any]]:
    sql = ('SELECT field_key, line_no, field_value, confidence, is_ambiguous, '
           'corrected_at FROM %s WHERE extraction_id = ? AND tenant_id = ?'
           % FIELD_TABLE)
    params: List[Any] = [extraction_id, tenant_id]
    sql += ' ORDER BY line_no, id'
    return _rows(ds, sql, tuple(params))


def _split_fields(field_rows: List[Dict[str, Any]]):
    header: Dict[str, Any] = {}
    lines: Dict[int, Dict[str, Any]] = {}
    for row in field_rows:
        line_no = int(row.get('line_no') or 0)
        key = row.get('field_key')
        if not key:
            continue
        if line_no == 0:
            header.setdefault(key, row.get('field_value'))
        else:
            lines.setdefault(line_no, {})[key] = row.get('field_value')
    return header, [lines[no] for no in sorted(lines)]


def _map_lines(ds, raw_lines: List[Dict[str, Any]],
               tenant_id: int) -> List[Dict[str, Any]]:
    mapped: List[Dict[str, Any]] = []
    for raw in raw_lines:
        qty = _num(raw.get('qty'))
        price = _num(raw.get('unit_price'))
        rate = _num(raw.get('tax_rate'))
        net = _num(raw.get('line_net_amount'))
        tax = _num(raw.get('line_tax_amount'))
        gross = _num(raw.get('line_gross_amount'))
        if net is None and qty is not None and price is not None:
            net = _q(qty * price)
        if gross is None and net is not None:
            if tax is None and rate is not None:
                tax = _q(net * rate / Decimal('100'))
            gross = _q(net + (tax or Decimal('0')))
        mapped.append({
            'item_id': resolvers.resolve_item(
                ds, name=raw.get('item_name'), tenant_id=tenant_id),
            'description': raw.get('item_name'),
            'qty': _float(qty),
            'uom_id': resolvers.resolve_uom(
                ds, raw.get('uom'), tenant_id=tenant_id),
            'unit_price': _float(price),
            'tax_rate_percent': _float(rate),
            'net_amount': _float(net),
            'tax_amount': _float(tax),
            'gross_amount': _float(gross),
            'price_source': 'manual',
            'price_includes_tax': 0,
            'currency_id': None,
            'source_anchor_type': None,
            'source_anchor_id': None,
            'source_anchor_item': None,
        })
    return mapped


# ------------------------------------------------------------------ 重复 / 占用

def _duplicate_invoices(ds, supplier_account_id: Any, invoice_no: str,
                        tenant_id: int) -> List[Dict[str, Any]]:
    if not supplier_account_id or not invoice_no:
        return []
    table = MetadataResolver.table_name('vendor_invoice', 'vendor_invoices')
    scope, params = tenant_condition(table, ds, tenant_id)
    sql = ('SELECT id, invoice_no, supplier_invoice_no, status '
           'FROM %s WHERE supplier_account_id = ? '
           "AND status NOT IN ('cancelled','reversed')" % table)
    if scope:
        sql += ' AND ' + scope
    matches = []
    for row in _rows(ds, sql, tuple([supplier_account_id] + list(params))):
        if normalize_supplier_invoice_no(row.get('supplier_invoice_no')) == invoice_no:
            matches.append(row)
    return matches


def _used_elsewhere(ds, invoice_identity: Optional[str], extraction_id: int,
                    tenant_id: int) -> bool:
    if not invoice_identity:
        return False
    sql = ('SELECT draft_target_id, used_by_id FROM %s '
           'WHERE invoice_identity = ? AND id <> ? AND tenant_id = ?'
           % MetadataResolver.table_name(
               'attachment_extraction', queue.TABLE))
    params: List[Any] = [invoice_identity, extraction_id, tenant_id]
    return any(row.get('draft_target_id') or row.get('used_by_id')
               for row in _rows(ds, sql, tuple(params)))


# ------------------------------------------------------------------ 预检

def _evaluate(ds, extraction_id: int, tenant_id: int):
    row = queue.get(ds, extraction_id, tenant_id)
    if row is None:
        raise DraftError('extraction_not_found', '抽取记录不存在', 404)
    if row.get('status') != C.STATUS_SUCCEEDED:
        raise DraftError(C.ERROR_NOT_READY, '抽取尚未完成，不能建草稿', 409)

    field_rows = _field_rows(ds, extraction_id, tenant_id)
    header, raw_lines = _split_fields(field_rows)
    mapped_lines = _map_lines(ds, raw_lines, tenant_id)

    warnings: List[str] = []
    blocking: List[Dict[str, str]] = []

    def warn(code: str) -> None:
        if code not in warnings:
            warnings.append(code)

    def block(code: str, message: str) -> None:
        if not any(item['code'] == code for item in blocking):
            blocking.append({'code': code, 'message': message})

    invoice_no = normalize_supplier_invoice_no(header.get('supplier_invoice_no'))
    supplier_tax_no = header.get('supplier_tax_no')
    buyer_tax_no = header.get('buyer_tax_no')
    net = _num(header.get('net_amount'))
    tax = _num(header.get('tax_amount'))
    gross = _num(header.get('gross_amount'))
    invoice_date = _normalize_date(header.get('invoice_date'))
    subtype = row.get('doc_subtype') or header.get('invoice_subtype')

    line_gross = [Decimal(str(line['gross_amount'])) for line in mapped_lines
                  if line.get('gross_amount') is not None]

    # V-DE-01 价税合计 = 金额 + 税额
    if net is not None and tax is not None and gross is not None:
        amount_tolerance = _param_decimal(
            ds, 'document_extraction_amount_tolerance', AMOUNT_TOLERANCE)
        if abs(gross - (net + tax)) > amount_tolerance:
            warn(C.ERROR_AMOUNT_MISMATCH)
    # V-DE-02 Σ 行价税合计 ≈ 头价税合计
    if line_gross and gross is not None:
        total = sum(line_gross, Decimal('0'))
        lines_rate = _param_decimal(
            ds, 'document_extraction_lines_tolerance_rate', LINES_TOLERANCE_RATE)
        lines_max = _param_decimal(
            ds, 'document_extraction_lines_tolerance_max', LINES_TOLERANCE_MAX)
        tolerance = min(lines_max, _q(abs(gross) * lines_rate))
        if abs(total - gross) > tolerance:
            warn(WARN_LINES_TOTAL)
    if gross is None and line_gross:
        gross = sum(line_gross, Decimal('0'))
    if net is None:
        line_net = [Decimal(str(line['net_amount'])) for line in mapped_lines
                    if line.get('net_amount') is not None]
        net = sum(line_net, Decimal('0')) if line_net else None
    if tax is None and gross is not None and net is not None:
        tax = _q(gross - net)

    # V-DE-03 票号格式 / V-DE-04 开票日期
    if not invoice_no or not (INVOICE_NO_MIN_LENGTH <= len(invoice_no)
                              <= INVOICE_NO_MAX_LENGTH):
        warn(WARN_INVOICE_NO)
    parsed_date = _parse_date(invoice_date)
    if parsed_date and parsed_date > date.today() + timedelta(days=1):
        warn(WARN_DATE_FUTURE)

    # V-DE-05 购买方税号 ∈ 本组织
    buyer = resolvers.resolve_org_by_tax_no(
        ds, buyer_tax_no, tenant_id=tenant_id)
    if buyer_tax_no and buyer['status'] != resolvers.STATUS_UNIQUE:
        warn(WARN_BUYER_MISMATCH)

    # V-DE-06 供应商唯一（含税号合规告警）
    supplier = resolvers.resolve_supplier_by_tax_no(
        ds, supplier_tax_no, tenant_id=tenant_id)
    if supplier_tax_no and not _tax_no_valid(supplier_tax_no):
        warn(C.ERROR_TAX_NO_INVALID)
    if supplier['status'] != resolvers.STATUS_UNIQUE:
        block(C.ERROR_SUPPLIER_UNRESOLVED,
              '供应商未唯一匹配，请手工选择供应商账户')

    # V-DE-07 重复发票
    if supplier['status'] == resolvers.STATUS_UNIQUE and invoice_no:
        duplicates = _duplicate_invoices(
            ds, supplier['supplier_account_id'], invoice_no, tenant_id)
        if any(item.get('status') == DOC_STATUS_DRAFT for item in duplicates):
            block(C.ERROR_DUPLICATE_INVOICE, '同供应商同票号草稿已存在')
        elif duplicates:
            warn(WARN_DUPLICATE)

    # V-DE-08 币种唯一
    currency_id = resolvers.resolve_currency(
        ds, header.get('currency'), tenant_id=tenant_id)
    if currency_id is None:
        block(C.ERROR_AMBIGUOUS_VALUE,
              '币种未唯一匹配（%s），请手工选择' % (header.get('currency') or '空'))

    # V-DE-09 票种推断
    if not subtype:
        warn(WARN_TYPE_LOW)

    # V-DE-11 红字发票
    inference = _json(row.get('raw_json')).get('inference') or {}
    if (inference.get('category') == C.DOCUMENT_CATEGORY_CREDIT_MEMO
            or inference.get('is_red')
            or (gross is not None and gross < 0)
            or 'red' in str(subtype or '').lower()):
        block(C.ERROR_RED_INVOICE_MANUAL_FLOW,
              '红字发票请在原蓝票业务流程中处理，不自动建草稿')

    # V-DE-12 票种白名单 / 处置结论 / 购买方组织
    if subtype and subtype not in C.SUPPORTED_DOC_SUBTYPES:
        block(C.ERROR_AMBIGUOUS_VALUE, '票种不在 P1 支持范围（%s）' % subtype)
    disposition = row.get('disposition')
    if disposition == C.DISPOSITION_EXCLUDED:
        block(C.ERROR_BUYER_UNRESOLVED, '购买方不是本组织，不能建采购发票草稿')
    elif disposition == C.DISPOSITION_UNSUPPORTED:
        reason = row.get('disposition_reason')
        if reason == C.DISPOSITION_REASON_OVERSEAS:
            block(C.ERROR_JURISDICTION_UNSUPPORTED, '非中国辖区发票 P1 不支持')
        elif reason == C.DISPOSITION_REASON_NOT_OUR_ORG:
            block(C.ERROR_BUYER_UNRESOLVED, '购买方不是本组织')
        else:
            block(C.ERROR_AMBIGUOUS_VALUE, '票种不在 P1 支持范围')
    buyer_org_id = row.get('buyer_org_id') or buyer.get('org_id')
    if not buyer_org_id:
        block(C.ERROR_BUYER_UNRESOLVED, '购买方组织未唯一匹配')

    # V-DE-13 全平台一票一用
    invoice_identity = identity.build_invoice_identity(
        header.get('invoice_code'), header.get('supplier_invoice_no'))
    if _used_elsewhere(ds, invoice_identity, extraction_id, tenant_id):
        warn(WARN_ALREADY_USED)

    # V-DE-14 查验状态
    verify_status = row.get('verify_status')
    if verify_status == C.VERIFY_UNVERIFIED:
        block(C.ERROR_VERIFICATION_REQUIRED, '未完成发票查验')
    elif verify_status in (C.VERIFY_MISMATCH, C.VERIFY_VOIDED,
                            C.VERIFY_ERROR):
        block(C.ERROR_VERIFICATION_FAILED, '查验未通过')
    elif verify_status == C.VERIFY_VERIFIED:
        required = ['supplier_invoice_no', 'invoice_date', 'gross_amount',
                    'buyer_tax_no']
        if subtype in (C.DOC_SUBTYPE_DIGITAL_SPECIAL,
                       C.DOC_SUBTYPE_PAPER_SPECIAL):
            required.append('check_code')
        missing = [key for key in required
                   if not str(header.get(key) or '').strip()]
        if missing:
            block(C.ERROR_VERIFICATION_FIELDS_MISSING,
                  '查验通过但缺少必要字段：%s' % '、'.join(missing))

    # V-DE-15 辖区 / 标准
    jurisdiction = row.get('jurisdiction') or C.JURISDICTION_CN
    if jurisdiction not in C.SUPPORTED_JURISDICTIONS:
        block(C.ERROR_JURISDICTION_UNSUPPORTED, '非中国辖区发票 P1 不支持')
    standard = row.get('document_standard')
    if standard and standard not in C.SUPPORTED_DOCUMENT_STANDARDS:
        block(C.ERROR_JURISDICTION_UNSUPPORTED, '发票标准 P1 不支持（%s）' % standard)

    # V-DE-16 歧义字段必须人工确认
    ambiguous = [item for item in field_rows
                 if int(item.get('is_ambiguous') or 0)
                 and not item.get('corrected_at')]
    if ambiguous:
        block(C.ERROR_AMBIGUOUS_VALUE, '存在未确认的歧义字段，请先修正')

    confidence_avg = confidence_mod.compute_confidence(field_rows)
    warnings = confidence_mod.merge_warnings(warnings, _json(row.get('warnings_json')))

    details = {
        'warnings': warnings,
        'blocking': blocking,
        'confidence_avg': confidence_avg,
    }
    result = PrecheckResult(
        ok=not blocking,
        code=blocking[0]['code'] if blocking else '',
        message=blocking[0]['message'] if blocking else '',
        details=details,
    )
    context = {
        'row': row,
        'header': header,
        'lines': mapped_lines,
        'invoice_no': invoice_no,
        'invoice_date': invoice_date,
        'invoice_identity': invoice_identity,
        'supplier': supplier,
        'supplier_tax_no': supplier_tax_no,
        'buyer_org_id': buyer_org_id,
        'currency_id': currency_id,
        'net': net,
        'tax': tax,
        'gross': gross,
        'confidence_avg': confidence_avg,
        'warnings': warnings,
    }
    return context, result


def precheck(ds, extraction_id: int, *, tenant_id: int) -> PrecheckResult:
    """实时预检（不落库）：返回是否可建草稿、阻断项与告警。"""
    return _evaluate(ds, extraction_id, tenant_id)[1]


# ------------------------------------------------------------------ 建草稿

def _document_type_id(ds) -> int:
    rows = _rows(
        ds,
        "SELECT id FROM type_definitions "
        "WHERE scope_bo = ? AND level = 'header' AND code = ? "
        "AND COALESCE(status, 'active') = 'active' ORDER BY id LIMIT 1",
        (TYPE_SCOPE_BO, TYPE_CODE_INVOICE),
    )
    return int(rows[0]['id']) if rows else 0


def _header_payload(context: Dict[str, Any], type_id: int, invoice_no: str,
                    now: str) -> Dict[str, Any]:
    row = context['row']
    return {
        'document_type_id': type_id,
        'document_category': C.DOCUMENT_CATEGORY_INVOICE,
        'direction': 1,
        'status': DOC_STATUS_DRAFT,
        'invoice_no': invoice_no,
        'supplier_invoice_no': context['invoice_no'],
        'supplier_tax_no': context['supplier_tax_no'],
        'invoice_date': context['invoice_date'] or now[:10],
        'supplier_party_id': context['supplier']['supplier_party_id'],
        'supplier_account_id': context['supplier']['supplier_account_id'],
        'org_id': context['buyer_org_id'],
        'currency_id': context['currency_id'],
        'exchange_rate': 1,
        'match_mode': DEFAULT_MATCH_MODE,
        'match_status': MATCH_UNMATCHED,
        'match_pricing_mode': DEFAULT_MATCH_PRICING_MODE,
        'net_amount': _float(context['net']),
        'tax_amount': _float(context['tax']),
        'gross_amount': _float(context['gross']),
        'rounding_diff': 0,
        'created_at': now,
        'updated_at': now,
    }


def create_draft(ds, extraction_id: int, *, tenant_id: int,
                 user_name: Optional[str] = None) -> Dict[str, Any]:
    """建 vendor_invoice 草稿；幂等：已有 draft_target_id 直接返回。"""
    row = queue.get(ds, extraction_id, tenant_id)
    if row is None:
        raise DraftError('extraction_not_found', '抽取记录不存在', 404)
    if row.get('draft_target_id') and row.get('draft_target_type') == DRAFT_TARGET_TYPE:
        table = MetadataResolver.table_name(
            'vendor_invoice', 'vendor_invoices')
        scope, scope_params = tenant_condition(table, ds, tenant_id)
        sql = 'SELECT invoice_no FROM %s WHERE id = ?' % table
        if scope:
            sql += ' AND ' + scope
        existing = _rows(
            ds, sql, tuple([row['draft_target_id']] + list(scope_params)))
        return {
            'created': False,
            'draft_target_type': DRAFT_TARGET_TYPE,
            'draft_target_id': int(row['draft_target_id']),
            'invoice_no': existing[0]['invoice_no'] if existing else None,
        }

    context, result = _evaluate(ds, extraction_id, tenant_id)
    if not result.ok:
        raise DraftError(result.code, result.message, 409, result.details)

    type_id = _document_type_id(ds)
    if not type_id:
        raise DraftError(C.ERROR_NOT_READY, '采购发票单据类型未配置', 409)

    now = MetaRepository.now()
    service = VendorInvoiceMatchService(ds)
    # 号码预取必须在事务外（plan §6.4）
    try:
        invoice_no = service._allocate_number(
            context['invoice_date'] or now[:10], type_id)
    except DraftError:
        raise
    except Exception as exc:  # noqa: BLE001 - 统一转草稿错误
        raise DraftError(C.ERROR_NOT_READY,
                         '采购发票单号分配失败: %s' % exc, 409) from exc
    if not invoice_no:
        raise DraftError(C.ERROR_NOT_READY, '采购发票单号分配失败', 409)

    header = _header_payload(context, type_id, invoice_no, now)
    with ds.transaction():
        invoice_id = service._insert_header(header)
        if not invoice_id:
            raise DraftError('data_invalid', '采购发票草稿写入失败', 500)
        if context['lines']:
            service._insert_lines(invoice_id, context['lines'], now,
                                  negate=False, match_status=MATCH_UNMATCHED,
                                  link_original=False)
        ds.update(TABLE, extraction_id, {
            'draft_target_type': DRAFT_TARGET_TYPE,
            'draft_target_id': invoice_id,
            'draft_created_at': now,
            'confidence_avg': context['confidence_avg'],
        })

    logger.info('[extraction_draft] created: extraction=%s invoice=%s user=%s',
                extraction_id, invoice_id, user_name)
    return {
        'created': True,
        'draft_target_type': DRAFT_TARGET_TYPE,
        'draft_target_id': invoice_id,
        'invoice_no': invoice_no,
        'warnings': context['warnings'],
        'confidence_avg': context['confidence_avg'],
    }