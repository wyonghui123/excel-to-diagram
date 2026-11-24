"""销售报价单守卫服务（Sales Quotation Guard Service）

依据: docs/specs/spec-sales-quotation-object-model-2026-11-17.md v1.4 §5 / §8

职责:
  1. 抬头 / 行的跨字段、跨表、时序校验（R-SQ-1/3/4/6/7/8/12/13/15/17）。
  2. 默认值补齐：quote_date、valid_to（quote_default_validity_days）、
     line_type_id（items.item_type → SQL_STD/SQL_SVC，兜底头类型 default_type_id）。
  3. 惰性过期：仅 submitted 且 valid_to < today → expired；accepted 永不过期。
  4. 定价汇总：required 行全部定价 → determined/manual，否则 pending。
  5. P2 行为开关：提交 / 接受前最低毛利校验（quote_min_margin_percent，
     成本读 calc_result result_semantic=cost）；接受前客户接受凭证校验
     （quote_accept_requires_proof → customer_acceptance 类别附件）。

边界:
  - 不承载权限（权限由 permission_sets / 菜单控制）。
  - 不做定价计算（sales_quotation_pricing_service）与金额汇总
    （sales_quotation_amount_service）。
  - 错误码统一 SQ_ERR_*，写入 rule 字段，前端按 code 定位。
"""

from datetime import date, datetime, timedelta

from meta.core.line_items import LineItems

QUOTE_OBJECT = 'sales_quotation'
LINE_OBJECT = 'sales_quotation_line'
QUOTE_TABLE = 'sales_quotations'
LINE_TABLE = 'sales_quotation_lines'

STATUS_DRAFT = 'draft'
STATUS_SUBMITTED = 'submitted'
STATUS_ACCEPTED = 'accepted'
STATUS_REJECTED = 'rejected'
STATUS_EXPIRED = 'expired'
STATUS_REVISED = 'revised'
STATUS_CANCELLED = 'cancelled'

#: accepted 起行禁止增删改（R-SQ-12）
LINE_LOCKED_STATUSES = (
    STATUS_ACCEPTED, STATUS_REJECTED, STATUS_EXPIRED,
    STATUS_REVISED, STATUS_CANCELLED,
)

#: 离开 draft 后不可改的抬头字段（R-SQ-3）
IMMUTABLE_AFTER_DRAFT = (
    'customer_account_id',
    'currency_id',
    'exchange_rate',
    'document_type_id',
    'quote_date',
    'valid_from',
)

#: items.item_type → 行类型 code（OQ-5：静态映射，不建确定表）
ITEM_TYPE_LINE_CODES = {
    'goods': 'SQL_STD',
    'service': 'SQL_SVC',
}

APPROVAL_ALLOWED_FOR_ACCEPT = ('not_required', 'approved')
APPROVAL_ALLOWED_FOR_WITHDRAW = ('not_required', 'pending', 'rejected')

DEFAULT_VALIDITY_DAYS = 30

#: 客户接受凭证：报价单附件链接 + 附件分类（OQ-9 / §4.7）
PROOF_TARGET_TYPE = 'sales_quotation'
PROOF_CATEGORY = 'customer_acceptance'


class SalesQuotationGuardError(Exception):
    """报价守卫错误。rule 即 SQ_ERR_* 错误码，前端按它定位字段 / 行。"""

    def __init__(self, message, field_name=None, rule=None, quote_id=None):
        super().__init__(message)
        self.message = message
        self.field_name = field_name
        self.rule = rule or 'SQ_ERR_GUARD'
        self.quote_id = quote_id

    def to_dict(self):
        return {
            'message': self.message,
            'field_name': self.field_name,
            'rule': self.rule,
            'quote_id': self.quote_id,
        }


def _to_date(value):
    """date / datetime / 'YYYY-MM-DD...' → date；空返回 None。"""
    if value is None or value == '':
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if not text:
        return None
    try:
        return datetime.strptime(text[:10], '%Y-%m-%d').date()
    except ValueError:
        return None


def _as_bool(value, default=True):
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ('1', 'true', 'yes', 'y', 'on')


class SalesQuotationGuardService:
    """报价单守卫（可注入内存 DataSource，便于单测）。"""

    def __init__(self, data_source, resolver=None, today=None):
        self.ds = data_source
        self._resolver = resolver
        self._today = today

    # ------------------------------------------------------------------
    # 基础读取
    # ------------------------------------------------------------------
    def _query(self, sql, params=None):
        try:
            return self.ds.query(sql, params or []) or []
        except Exception:
            return []

    def _execute(self, sql, params=None):
        try:
            self.ds.execute(sql, params or [])
            return True
        except Exception:
            return False

    def _one(self, sql, params=None):
        rows = self._query(sql, params)
        return rows[0] if rows else None

    def _today_date(self):
        return _to_date(self._today) or date.today()

    def _now_text(self):
        return datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    def load_quote(self, quote_id):
        if quote_id in (None, ''):
            return None
        return self._one(
            'SELECT * FROM %s WHERE id = ?' % QUOTE_TABLE, [quote_id])

    def load_line(self, line_id):
        if line_id in (None, ''):
            return None
        return self._one(
            'SELECT * FROM %s WHERE id = ?' % LINE_TABLE, [line_id])

    def load_type(self, type_id, level=None):
        if type_id in (None, ''):
            return None
        row = self._one(
            'SELECT * FROM type_definitions WHERE id = ?', [type_id])
        if row is None:
            return None
        if level and row.get('level') != level:
            return None
        return row

    def _type_id_by_code(self, code, level):
        row = self._one(
            'SELECT id FROM type_definitions '
            'WHERE scope_bo = ? AND level = ? AND code = ?',
            [QUOTE_OBJECT, level, code])
        return row.get('id') if row else None

    # ------------------------------------------------------------------
    # 控制参数
    # ------------------------------------------------------------------
    def _resolver_instance(self):
        """控制参数解析器：绑定本守卫的数据源（与业务库同库）。"""
        if self._resolver is not None:
            return self._resolver
        try:
            from meta.services.control_parameter_service import (
                ControlParameterResolver,
            )
            self._resolver = ControlParameterResolver(self.ds)
        except Exception:
            return None
        return self._resolver

    def _control(self, code, dims=None, default=None):
        resolver = self._resolver_instance()
        if resolver is None:
            return default
        try:
            value = resolver.resolve(code, dims or {})
        except Exception:
            return default
        return default if value is None else value

    def validity_days(self, dims=None):
        value = self._control(
            'quote_default_validity_days', dims, DEFAULT_VALIDITY_DAYS)
        try:
            days = int(value)
        except (TypeError, ValueError):
            return DEFAULT_VALIDITY_DAYS
        return days if days > 0 else DEFAULT_VALIDITY_DAYS

    def _dims(self, quote, line_type_id=None):
        if not quote:
            return {'line_type_id': line_type_id} if line_type_id is not None else {}
        dims = {
            'org_id': quote.get('org_id'),
            'document_type_id': quote.get('document_type_id'),
        }
        if line_type_id is not None:
            dims['line_type_id'] = line_type_id
        return dims

    # ------------------------------------------------------------------
    # 默认值
    # ------------------------------------------------------------------
    def header_defaults(self, data):
        """补齐抬头默认值（就地修改并返回 data）。"""
        data = dict(data or {})
        quote_date = _to_date(data.get('quote_date')) or self._today_date()
        data['quote_date'] = quote_date.strftime('%Y-%m-%d')

        valid_to = _to_date(data.get('valid_to'))
        if valid_to is None:
            days = self.validity_days({
                'org_id': data.get('org_id'),
                'document_type_id': data.get('document_type_id'),
            })
            valid_to = quote_date + timedelta(days=days)
            data['valid_to'] = valid_to.strftime('%Y-%m-%d')

        if not data.get('price_date'):
            data['price_date'] = data['quote_date']
        if not data.get('status'):
            data['status'] = STATUS_DRAFT
        if not data.get('approval_status'):
            data['approval_status'] = 'not_required'
        if not data.get('pricing_status'):
            data['pricing_status'] = 'pending'
        if data.get('revision_no') in (None, ''):
            data['revision_no'] = 1
        for field in ('net_amount', 'tax_amount', 'gross_amount'):
            if data.get(field) in (None, ''):
                data[field] = 0
        return data

    def resolve_line_type(self, data):
        """按 items.item_type 推导行类型；无物料回退头类型 default_type_id。"""
        data = dict(data or {})
        if data.get('line_type_id'):
            return data.get('line_type_id')

        quote = self.load_quote(data.get('quote_id'))
        if not quote:
            return None

        item_id = data.get('item_id')
        if item_id not in (None, ''):
            item = self._one(
                'SELECT item_type FROM items WHERE id = ?', [item_id])
            item_type = (item or {}).get('item_type')
            code = ITEM_TYPE_LINE_CODES.get(item_type)
            if code:
                type_id = self._type_id_by_code(code, 'line')
                if type_id:
                    return type_id

        header_type = self.load_type(quote.get('document_type_id'), 'header')
        return (header_type or {}).get('default_type_id')

    def line_defaults(self, data):
        """补齐行默认值（就地修改并返回 data）。"""
        data = dict(data or {})
        if not data.get('line_type_id'):
            data['line_type_id'] = self.resolve_line_type(data)
        if not data.get('status'):
            data['status'] = 'open'
        if not data.get('price_transfer_mode'):
            data['price_transfer_mode'] = 'carry'
        for field in ('net_amount', 'tax_amount', 'gross_amount'):
            if data.get(field) in (None, ''):
                data[field] = 0

        # 文本行不计量：DB qty 为 NOT NULL，缺省补 1（不参与金额）
        line_type = self.load_type(data.get('line_type_id'), 'line')
        is_text = (line_type or {}).get('line_category') == 'text'
        if is_text and data.get('qty') in (None, ''):
            data['qty'] = 1
        return data

    # ------------------------------------------------------------------
    # 抬头校验
    # ------------------------------------------------------------------
    def validate_header_write(self, data, old=None, quote_id=None):
        data = dict(data or {})
        merged = dict(old or {})
        merged.update(data)
        is_create = old is None
        quote_id = quote_id if quote_id is not None else merged.get('id')

        status = merged.get('status') or STATUS_DRAFT
        old_status = (old or {}).get('status')

        # R-SQ-2 quote_no 生成后不可改
        if old is not None and 'quote_no' in data:
            if data.get('quote_no') and data.get('quote_no') != old.get('quote_no'):
                raise SalesQuotationGuardError(
                    '报价单号生成后不可修改', 'quote_no',
                    'SQ_ERR_QUOTE_NO_IMMUTABLE', quote_id)

        # R-SQ-1 头类型必须属于报价 scope + header 层
        if merged.get('document_type_id') not in (None, ''):
            type_row = self.load_type(merged.get('document_type_id'), 'header')
            if type_row is not None and type_row.get('scope_bo') != QUOTE_OBJECT:
                raise SalesQuotationGuardError(
                    '单据类型必须属于销售报价（scope_bo=sales_quotation, level=header）',
                    'document_type_id', 'SQ_ERR_DOCUMENT_TYPE_SCOPE', quote_id)

        # R-SQ-4 valid_to >= COALESCE(valid_from, quote_date)
        # 只在本次写入显式给出有效期字段时校验：已存在的过期草稿（valid_to 已过）
        # 是合法存量状态，不能因为「今天已过期」被判为区间倒置（由 R-SQ-7 负责）。
        quote_date = _to_date(merged.get('quote_date'))
        explicit_from = _to_date(data.get('valid_from'))
        explicit_to = _to_date(data.get('valid_to'))
        valid_to = _to_date(merged.get('valid_to'))
        if valid_to is None:
            raise SalesQuotationGuardError(
                '报价有效期至（valid_to）必填', 'valid_to',
                'SQ_ERR_VALID_TO_REQUIRED', quote_id)
        if is_create:
            baseline = explicit_from or quote_date
            if valid_to and baseline and valid_to < baseline:
                raise SalesQuotationGuardError(
                    '报价有效期至不得早于有效期起 / 报价日期', 'valid_to',
                    'SQ_ERR_VALID_RANGE', quote_id)
        elif explicit_to is not None:
            baseline = explicit_from or _to_date(
                (old or {}).get('valid_from')) or _to_date(
                (old or {}).get('quote_date'))
            if baseline and explicit_to < baseline:
                raise SalesQuotationGuardError(
                    '报价有效期至不得早于有效期起 / 报价日期', 'valid_to',
                    'SQ_ERR_VALID_RANGE', quote_id)
        elif explicit_from is not None and valid_to and valid_to < explicit_from:
            raise SalesQuotationGuardError(
                '报价有效期至不得早于有效期起 / 报价日期', 'valid_to',
                'SQ_ERR_VALID_RANGE', quote_id)

        # P2 AWAHR：赢单概率 0-100
        probability = merged.get('order_probability')
        if probability not in (None, ''):
            try:
                probability_value = int(probability)
            except (TypeError, ValueError):
                raise SalesQuotationGuardError(
                    '赢单概率必须是 0-100 的整数', 'order_probability',
                    'SQ_ERR_ORDER_PROBABILITY_INVALID', quote_id)
            if probability_value < 0 or probability_value > 100:
                raise SalesQuotationGuardError(
                    '赢单概率必须在 0-100 之间', 'order_probability',
                    'SQ_ERR_ORDER_PROBABILITY_INVALID', quote_id)

        # R-SQ-3 离开 draft 后关键字段不可改
        if old is not None and old_status and old_status != STATUS_DRAFT:
            for field in IMMUTABLE_AFTER_DRAFT:
                if field in data and data.get(field) != old.get(field):
                    raise SalesQuotationGuardError(
                        '报价已离开草稿，%s 不可修改' % field, field,
                        'SQ_ERR_FIELD_LOCKED', quote_id)

        today = self._today_date()

        # R-SQ-7 提交 / 接受前有效期校验
        if status == STATUS_SUBMITTED and old_status != STATUS_SUBMITTED:
            if valid_to < today:
                raise SalesQuotationGuardError(
                    '报价已过期，不能提交；请先延期', 'valid_to',
                    'SQ_ERR_QUOTE_EXPIRED', quote_id)
            missing = self.unpriced_lines(quote_id)
            if missing:
                raise SalesQuotationGuardError(
                    '存在未定价行，不能提交：%s' % ', '.join(
                        str(row.get('line_no') or row.get('id')) for row in missing),
                    'unit_price', 'SQ_ERR_PRICE_MISSING', quote_id)
            self.assert_min_margin(quote_id, merged)

        if status == STATUS_ACCEPTED:
            if old_status not in (None, STATUS_SUBMITTED, STATUS_ACCEPTED):
                raise SalesQuotationGuardError(
                    '仅已提交的报价可接受', 'status',
                    'SQ_ERR_STATE_TRANSITION', quote_id)
            # 审批结论以库中原值为准，防止同一次 update 自带 approved 绕过审批
            approval_status = (
                (old or {}).get('approval_status') if old is not None
                else merged.get('approval_status')) or 'not_required'
            if approval_status not in APPROVAL_ALLOWED_FOR_ACCEPT:
                raise SalesQuotationGuardError(
                    '报价审批未通过，不能接受', 'approval_status',
                    'SQ_ERR_APPROVAL_REQUIRED', quote_id)
            if valid_to < today:
                raise SalesQuotationGuardError(
                    '报价已过期，不能接受；请先延期', 'valid_to',
                    'SQ_ERR_QUOTE_EXPIRED', quote_id)
            missing = self.unpriced_lines(quote_id)
            if missing:
                raise SalesQuotationGuardError(
                    '存在未定价行，不能接受：%s' % ', '.join(
                        str(row.get('line_no') or row.get('id')) for row in missing),
                    'unit_price', 'SQ_ERR_PRICE_MISSING', quote_id)
            self.assert_acceptance_proof(quote_id, merged)
            self.assert_min_margin(quote_id, merged)

        # R-SQ-17 撤回仅 submitted 且审批未通过（以库中原值为准）
        if (old_status == STATUS_SUBMITTED and status == STATUS_DRAFT
                and ((old or {}).get('approval_status') or 'not_required')
                not in APPROVAL_ALLOWED_FOR_WITHDRAW):
            raise SalesQuotationGuardError(
                '审批已通过的报价不能撤回', 'approval_status',
                'SQ_ERR_WITHDRAW_APPROVED', quote_id)

        # 过期只能由 submitted 进入
        if status == STATUS_EXPIRED and old_status not in (None, STATUS_SUBMITTED):
            raise SalesQuotationGuardError(
                '仅已提交的报价可标记过期', 'status',
                'SQ_ERR_STATE_TRANSITION', quote_id)

        # R-SQ-14 已转化 / 已修订不可再修订
        if status == STATUS_REVISED and old is not None:
            if self.has_conversion(quote_id):
                raise SalesQuotationGuardError(
                    '报价已转订单，不能修订', 'status',
                    'SQ_ERR_CONVERTED_NO_REVISE', quote_id)
            if old_status == STATUS_REVISED:
                raise SalesQuotationGuardError(
                    '报价已修订，不能重复修订', 'status',
                    'SQ_ERR_ALREADY_REVISED', quote_id)

        # R-SQ-13 非草稿不可删除由 validate_delete 负责；此处只校验状态值
        if is_create and status not in (STATUS_DRAFT,):
            raise SalesQuotationGuardError(
                '新建报价必须为草稿状态', 'status',
                'SQ_ERR_CREATE_STATUS', quote_id)
        return merged

    def validate_delete(self, quote):
        quote = quote if isinstance(quote, dict) else self.load_quote(quote)
        if not quote:
            raise SalesQuotationGuardError(
                '报价单不存在', None, 'SQ_ERR_QUOTE_NOT_FOUND')
        if quote.get('status') != STATUS_DRAFT:
            raise SalesQuotationGuardError(
                '仅草稿报价可删除', 'status', 'SQ_ERR_DELETE_NON_DRAFT',
                quote.get('id'))
        return True

    # ------------------------------------------------------------------
    # 行校验
    # ------------------------------------------------------------------
    def validate_line_write(self, data, old=None, quote=None):
        data = dict(data or {})
        merged = dict(old or {})
        merged.update(data)

        quote = quote or self.load_quote(merged.get('quote_id'))
        if not quote:
            raise SalesQuotationGuardError(
                '报价行必须挂在一张报价单上', 'quote_id',
                'SQ_ERR_QUOTE_REQUIRED')
        quote_status = quote.get('status')
        if quote_status in LINE_LOCKED_STATUSES:
            raise SalesQuotationGuardError(
                '报价当前状态（%s）禁止增删改行' % quote_status, 'quote_id',
                'SQ_ERR_LINE_LOCKED', quote.get('id'))

        line_type_id = merged.get('line_type_id')
        if not line_type_id:
            raise SalesQuotationGuardError(
                '行类型必填', 'line_type_id', 'SQ_ERR_LINE_TYPE_REQUIRED',
                quote.get('id'))
        line_type = self.load_type(line_type_id, 'line')
        if line_type is not None and line_type.get('scope_bo') != QUOTE_OBJECT:
            raise SalesQuotationGuardError(
                '行类型必须属于销售报价（scope_bo=sales_quotation, level=line）',
                'line_type_id', 'SQ_ERR_LINE_TYPE_SCOPE', quote.get('id'))

        category = (line_type or {}).get('line_category') or ''
        is_text = category == 'text'

        dims = self._dims(quote)
        qty_required = _as_bool(
            self._control('qty_required', dict(dims, line_type_id=line_type_id),
                          True))
        if (qty_required and not is_text) or merged.get('qty') not in (None, ''):
            try:
                qty = float(merged.get('qty'))
            except (TypeError, ValueError):
                raise SalesQuotationGuardError(
                    '数量必须是数字', 'qty', 'SQ_ERR_QTY_INVALID', quote.get('id'))
            if not is_text and qty <= 0:
                raise SalesQuotationGuardError(
                    '数量必须大于 0', 'qty', 'SQ_ERR_QTY_LE_ZERO', quote.get('id'))
            if qty < 0:
                raise SalesQuotationGuardError(
                    '数量不能为负', 'qty', 'SQ_ERR_QTY_INVALID', quote.get('id'))

        item_id = merged.get('item_id')
        description = (merged.get('description') or '').strip()
        if item_id in (None, '') and not description:
            raise SalesQuotationGuardError(
                '无物料时行描述必填', 'description',
                'SQ_ERR_DESCRIPTION_REQUIRED', quote.get('id'))
        if is_text and not description:
            raise SalesQuotationGuardError(
                '文本行描述必填', 'description',
                'SQ_ERR_DESCRIPTION_REQUIRED', quote.get('id'))

        unit_price = merged.get('unit_price')
        if unit_price not in (None, ''):
            try:
                if float(unit_price) < 0:
                    raise SalesQuotationGuardError(
                        '单价不能为负', 'unit_price',
                        'SQ_ERR_PRICE_NEGATIVE', quote.get('id'))
            except (TypeError, ValueError):
                raise SalesQuotationGuardError(
                    '单价必须是数字', 'unit_price',
                    'SQ_ERR_PRICE_INVALID', quote.get('id'))

        start = _to_date(merged.get('service_start_date'))
        end = _to_date(merged.get('service_end_date'))
        if start and end and end < start:
            raise SalesQuotationGuardError(
                '服务结束日期不得早于开始日期', 'service_end_date',
                'SQ_ERR_SERVICE_PERIOD', quote.get('id'))
        return merged

    def validate_line_delete(self, line):
        line = line if isinstance(line, dict) else self.load_line(line)
        if not line:
            raise SalesQuotationGuardError(
                '报价行不存在', None, 'SQ_ERR_LINE_NOT_FOUND')
        quote = self.load_quote(line.get('quote_id'))
        if not quote:
            raise SalesQuotationGuardError(
                '报价行所属报价不存在', 'quote_id',
                'SQ_ERR_QUOTE_NOT_FOUND')
        if quote.get('status') in LINE_LOCKED_STATUSES:
            raise SalesQuotationGuardError(
                '报价当前状态（%s）禁止删除行' % quote.get('status'), 'quote_id',
                'SQ_ERR_LINE_LOCKED', quote.get('id'))
        return True

    # ------------------------------------------------------------------
    # 惰性过期 / 汇总
    # ------------------------------------------------------------------
    def expire_if_stale(self, quote_id):
        """submitted 且 valid_to < today → 落 expired；返回是否发生迁移。

        accepted 永不自动过期（R-SQ-7 / §5.2）。
        """
        quote = self.load_quote(quote_id)
        if not quote or quote.get('status') != STATUS_SUBMITTED:
            return False
        valid_to = _to_date(quote.get('valid_to'))
        if not valid_to or valid_to >= self._today_date():
            return False
        self._execute(
            'UPDATE %s SET status = ?, updated_at = ? WHERE id = ?'
            % QUOTE_TABLE,
            [STATUS_EXPIRED, self._now_text(), quote_id])
        return True

    def expire_stale(self, limit=500):
        """批量惰性过期（测试 / 可选定时任务用）。返回迁移条数。"""
        rows = self._query(
            'SELECT id FROM %s WHERE status = ? AND valid_to < ? '
            'ORDER BY id LIMIT ?' % QUOTE_TABLE,
            [STATUS_SUBMITTED, self._today_date().strftime('%Y-%m-%d'),
             int(limit)])
        count = 0
        for row in rows:
            if self.expire_if_stale(row.get('id')):
                count += 1
        return count

    def quote_lines(self, quote_id):
        try:
            return LineItems(self.ds, 'sales_quotation').load(quote_id)
        except Exception:  # 与 _query 相同的 fail-open 口径
            return []

    def next_line_no(self, quote_id, step=10):
        """生成下一个行号（10, 20, 30...），同单唯一索引兜底。"""
        rows = self._query(
            'SELECT line_no FROM %s WHERE quote_id = ?' % LINE_TABLE,
            [quote_id])
        current = 0
        for row in rows:
            try:
                current = max(current, int(str(row.get('line_no') or '0')))
            except (TypeError, ValueError):
                continue
        return str(current + step)

    def unpriced_lines(self, quote_id):
        """返回需要定价但未定价的行。文本行 / 无物料行 / price_required=false 不计入。"""
        quote = self.load_quote(quote_id) or {}
        rows = self._query(
            'SELECT l.id, l.line_no, l.item_id, l.line_type_id, l.unit_price, '
            '       l.price_source, t.line_category '
            'FROM %s l LEFT JOIN type_definitions t ON t.id = l.line_type_id '
            'WHERE l.quote_id = ? AND l.status = ?' % LINE_TABLE,
            [quote_id, 'open'])
        missing = []
        for row in rows:
            if (row.get('line_category') or '') == 'text':
                continue
            if row.get('item_id') in (None, ''):
                continue
            price_required = _as_bool(
                self._control('price_required', self._dims(
                    quote, line_type_id=row.get('line_type_id')), True), True)
            if not price_required:
                continue
            if row.get('unit_price') in (None, '') or not row.get('price_source'):
                missing.append(row)
        return missing

    # ------------------------------------------------------------------
    # P2 行为开关：最低毛利 / 客户接受凭证
    # ------------------------------------------------------------------
    def min_margin_percent(self, quote, line_type_id=None):
        """解析最低毛利（%）；未配置返回 None（= 不校验）。"""
        value = self._control(
            'quote_min_margin_percent',
            {
                'org_id': (quote or {}).get('org_id'),
                'document_type_id': (quote or {}).get('document_type_id'),
                'line_type_id': line_type_id,
            },
            None)
        try:
            return None if value in (None, '') else float(value)
        except (TypeError, ValueError):
            return None

    def line_costs(self, quote_id):
        """报价行成本：calc_result(result_semantic=cost) 按行汇总。

        返回 {document_line_id: cost_amount}；无成本结果返回 {}。
        """
        try:
            rows = self._query(
                'SELECT document_line_id, '
                "SUM(CASE WHEN sign = '-' THEN -amount ELSE amount END) AS cost "
                'FROM calc_results WHERE document_type = ? AND document_id = ? '
                "AND result_semantic = 'cost' AND status = 'active' "
                'AND document_line_id IS NOT NULL '
                'GROUP BY document_line_id',
                [QUOTE_OBJECT, quote_id])
        except Exception:
            return {}
        costs = {}
        for row in rows:
            line_id = row.get('document_line_id')
            if line_id in (None, ''):
                continue
            try:
                costs[line_id] = float(row.get('cost'))
            except (TypeError, ValueError):
                continue
        return costs

    def assert_min_margin(self, quote_id, quote):
        """提交 / 接受前校验行毛利；无成本结果或无配置的行跳过。"""
        if quote_id in (None, ''):
            return True
        costs = self.line_costs(quote_id)
        for line in self.quote_lines(quote_id):
            if str(line.get('status') or 'open') != 'open':
                continue
            if line.get('item_id') in (None, ''):
                continue
            line_type = self.load_type(line.get('line_type_id'), 'line')
            if (line_type or {}).get('line_category') == 'text':
                continue
            minimum = self.min_margin_percent(quote, line.get('line_type_id'))
            if minimum is None:
                continue
            cost = costs.get(line.get('id'))
            if cost is None:
                continue
            try:
                revenue = float(line.get('qty')) * float(line.get('unit_price'))
            except (TypeError, ValueError):
                continue
            if revenue <= 0:
                continue
            margin = (revenue - cost) / revenue * 100
            if margin + 1e-9 < minimum:
                raise SalesQuotationGuardError(
                    '行 %s 毛利率 %.2f%% 低于最低要求 %.2f%%' % (
                        line.get('line_no') or line.get('id'), margin, minimum),
                    'unit_price', 'SQ_ERR_MARGIN_BELOW_MIN', quote_id)
        return True

    def acceptance_proof_required(self, quote):
        return _as_bool(
            self._control('quote_accept_requires_proof', self._dims(quote), False),
            False)

    def has_acceptance_proof(self, quote_id):
        """报价单是否存在 active 的 customer_acceptance 类别附件。"""
        if quote_id in (None, ''):
            return False
        row = self._one(
            'SELECT 1 AS hit FROM attachment_links l '
            'JOIN attachments a ON a.id = l.attachment_id '
            'WHERE l.target_type = ? AND l.target_id = ? '
            "AND l.status = 'active' AND a.status = 'active' "
            'AND a.category = ? LIMIT 1',
            [PROOF_TARGET_TYPE, quote_id, PROOF_CATEGORY])
        return bool(row)

    def assert_acceptance_proof(self, quote_id, quote):
        if not self.acceptance_proof_required(quote):
            return True
        if self.has_acceptance_proof(quote_id):
            return True
        raise SalesQuotationGuardError(
            '接受前必须上传客户接受凭证（customer_acceptance 类别附件）',
            'status', 'SQ_ERR_ACCEPTANCE_PROOF_REQUIRED', quote_id)

    def aggregate_pricing_status(self, quote_id):
        """抬头定价状态汇总。

        规则:
          - 无 required 行（全文本 / 无物料）→ determined
          - 有 required 行未定价 → pending
          - 全部 manual → manual
          - 其余（含确定价）→ determined
        """
        rows = self._query(
            'SELECT l.item_id, l.unit_price, l.price_source, t.line_category '
            'FROM %s l LEFT JOIN type_definitions t ON t.id = l.line_type_id '
            'WHERE l.quote_id = ? AND l.status = ?' % LINE_TABLE,
            [quote_id, 'open'])
        required = [row for row in rows
                    if (row.get('line_category') or '') != 'text'
                    and row.get('item_id') not in (None, '')]
        if not required:
            return 'determined'
        if any(row.get('unit_price') in (None, '') or not row.get('price_source')
               for row in required):
            return 'pending'
        if all(row.get('price_source') == 'manual' for row in required):
            return 'manual'
        return 'determined'

    def has_conversion(self, quote_id):
        try:
            row = self._one(
                'SELECT 1 AS hit FROM sales_quotation_conversions '
                'WHERE quote_id = ? LIMIT 1', [quote_id])
        except Exception:
            row = None
        return bool(row)

    def allowed_transitions(self, status):
        mapping = {
            STATUS_DRAFT: (STATUS_SUBMITTED, STATUS_CANCELLED, STATUS_REVISED),
            STATUS_SUBMITTED: (STATUS_ACCEPTED, STATUS_REJECTED, STATUS_DRAFT,
                               STATUS_EXPIRED, STATUS_CANCELLED, STATUS_REVISED),
            STATUS_ACCEPTED: (STATUS_REVISED,),
            STATUS_EXPIRED: (STATUS_SUBMITTED,),
            STATUS_REJECTED: (),
            STATUS_REVISED: (),
            STATUS_CANCELLED: (),
        }
        return mapping.get(status, ())
