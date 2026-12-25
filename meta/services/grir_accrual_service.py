# -*- coding: utf-8 -*-
"""GR/IR 期间暂估（M5）——期间快照 + 期末计提 + 次期红冲。

依据: docs/specs/spec-supplier-uninvoiced-ledger-2026-11-29.md §11 / §13.8

口径:
  ① 取数唯一来源 `v_supplier_uninvoiced_line`（`accrual_eligible=1`），
     只冻结快照，不复制余量算术（R-GRIR-01）；
  ② `qty_snapshot / price_snapshot / amount_snapshot` 落库后不再回读视图；
  ③ `valuation_price IS NULL` 的行跳过并计数 `skipped_price_missing`（V-9）；
  ④ 负余量照收（§11.4），金额为负；
  ⑤ 分录不落表（V-8：平台无总账 / 科目表），仅随 post 返回供对接；
  ⑥ 红冲走 ReversalOrchestrator：原批次 → reversed，新建次期负数批次。
"""

import logging
import re
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from meta.core.document_lifecycle import ConfirmationSpec, DocumentLifecycleService
from meta.core.line_reader import load_lines
from meta.core.metadata_resolver import MetadataResolver
from meta.core.period_calendar import bounds_from_period_code
from meta.core.meta_repository import MetaRepository
from meta.core.posting_primitives import PostingContext, build_entries
from meta.core.state_action import apply_state
from meta.core.data_access import scoped_query

logger = logging.getLogger(__name__)

STATUS_DRAFT = 'draft'
STATUS_POSTED = 'posted'
STATUS_REVERSED = 'reversed'

LEDGER_VIEW = 'v_supplier_uninvoiced_line'
RUN_TABLE = MetadataResolver.table_name('grir_accrual_run', 'grir_accrual_runs')
OBJECT_ID = 'grir_accrual_run'
LINE_OBJECT_ID = 'grir_accrual_line'

PERIOD_PATTERN = re.compile(r'^\d{4}-(0[1-9]|1[0-2])$')
DEFAULT_CURRENCY = 'CNY'
AMOUNT_EPS = 1e-6

GRIR_INVALID = 'GRIR_INVALID'
GRIR_RUN_EXISTS = 'GRIR_RUN_EXISTS'
GRIR_NOT_FOUND = 'GRIR_NOT_FOUND'
GRIR_STATE_INVALID = 'GRIR_STATE_INVALID'
GRIR_NO_ELIGIBLE_LINES = 'GRIR_NO_ELIGIBLE_LINES'
GRIR_POSTING_IMBALANCE = 'GRIR_POSTING_IMBALANCE'
GRIR_REVERSAL_PERIOD_EXISTS = 'GRIR_REVERSAL_PERIOD_EXISTS'
GRIR_REVERSE_FAILED = 'GRIR_REVERSE_FAILED'


def _to_int(value: Any) -> int:
    if value in (None, ''):
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _num(value: Any) -> float:
    if value in (None, ''):
        return 0.0
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _period_end(period_code: str) -> str:
    """`YYYY-MM` → 期末日（该月最后一天）。"""
    return bounds_from_period_code('month', period_code)[1].isoformat()


def _next_period_first_day(period_code: str) -> str:
    """`YYYY-MM` → 次期首日（`YYYY-MM-01`）。"""
    end = bounds_from_period_code('month', period_code)[1]
    return (end + timedelta(days=1)).isoformat()


def _normalize_date(value: Any, field_name: str = 'as_of') -> str:
    text = str(value or '').strip()
    if not text:
        return ''
    try:
        return datetime.strptime(text[:10], '%Y-%m-%d').strftime('%Y-%m-%d')
    except ValueError:
        raise GrirAccrualError('日期格式必须为 YYYY-MM-DD',
                               field_name=field_name, rule=GRIR_INVALID)


class GrirAccrualError(ValueError):
    """暂估批次守卫拒绝写入；`field_name` / `rule` 供前端定位。"""

    def __init__(self, message: str, field_name: str = '', rule: str = ''):
        super().__init__(message)
        self.message = message
        self.field_name = field_name
        self.rule = rule


class GrirAccrualService:
    """GR/IR 期间暂估 generate / post / reverse / 读取。"""

    def __init__(self, data_source=None):
        self._ds = data_source

    @property
    def ds(self):
        if self._ds is None:
            from meta.core.datasource import get_data_source
            from meta.core.db_path import get_meta_db_path
            self._ds = get_data_source('sqlite', database=get_meta_db_path())
        return self._ds

    # ------------------------------------------------------------------
    # 内部工具
    # ------------------------------------------------------------------
    def _scoped_query(self, table: str, sql: str,
                      params: Optional[list] = None):
        return scoped_query(self.ds, table, sql, params)

    def _load_header(self, run_id: Any) -> Optional[Dict[str, Any]]:
        run_id = _to_int(run_id)
        if not run_id:
            return None
        rows = self._scoped_query(
            RUN_TABLE, 'SELECT * FROM {0} WHERE id = ?'.format(RUN_TABLE),
            [run_id])
        return rows[0] if rows else None

    def _load_lines(self, run_id: int) -> List[Dict[str, Any]]:
        return load_lines(self.ds, OBJECT_ID, run_id, order_by='line_no')

    @staticmethod
    def _posting_declaration() -> Dict[str, Any]:
        """取 `grir_accrual_run.yaml` 的正向过账声明（元模型未加载时回退）。"""
        try:
            from meta.core.yaml_loader import get_meta_object
            obj = get_meta_object(OBJECT_ID)
            posting = (getattr(obj, 'doc_effect', None) or {}).get('posting') or {}
            if posting.get('primitives'):
                return dict(posting)
        except Exception as exc:  # noqa: BLE001 - 声明不可用不阻断过账
            logger.warning('[grir] 读取正向过账声明失败，使用默认声明: %s', exc)
        return {'primitives': [{'name': 'ap_accrual'},
                               {'name': 'ap_accrual_debit'}]}

    def _eligible_rows(self, org_id: int, as_of: str,
                       currency_code: str) -> List[Dict[str, Any]]:
        """视图取数：可计提 + 有会计时点 + 截止日之前 + 组织/币种匹配。"""
        return self._scoped_query(
            LEDGER_VIEW,
            'SELECT * FROM {0} '
            'WHERE accrual_eligible = 1 '
            '  AND posting_date IS NOT NULL '
            '  AND posting_date <= ? '
            '  AND tenant_id = ? '
            "  AND COALESCE(currency_code, 'CNY') = ? "
            'ORDER BY source_object, source_line_id'.format(LEDGER_VIEW),
            [as_of, org_id, currency_code])

    def _entries(self, header: Dict[str, Any],
                 lines: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """按声明原语生成借贷分录（纯内存，不落表）。"""
        posting_lines = [{
            'amount': _num(line.get('amount_snapshot')),
            'supplier_id': line.get('supplier_account_id'),
            'qty': _num(line.get('qty_snapshot')),
            'item_id': line.get('item_id'),
            'uom_id': line.get('uom_id'),
            'source_line_id': line.get('id'),
            'accrual_date': line.get('posting_date'),
            'currency': header.get('currency_code') or DEFAULT_CURRENCY,
        } for line in lines]
        return build_entries(
            self._posting_declaration(),
            PostingContext(
                bo=OBJECT_ID, header=header, lines=posting_lines,
                params={
                    'transaction_type': 'AP_ACCRUAL',
                    'transaction_date': header.get('as_of'),
                    'currency': header.get('currency_code') or DEFAULT_CURRENCY,
                    'remark': 'GR/IR 期间暂估 %s' % header.get('run_no'),
                },
            ),
        )

    @staticmethod
    def _assert_balanced(entries: List[Dict[str, Any]],
                         lines: List[Dict[str, Any]]) -> None:
        """复式校验：贷方覆盖正额、借方覆盖正额镜像 + 负额绝对值。

        `ap_accrual` 跳过非正金额（正额 credit），`ap_accrual_debit` 取绝对值
        （正额 debit 镜像、负额 debit 冲减），故两条原语的合计必须与快照一致。
        """
        positive = sum(_num(line.get('amount_snapshot'))
                       for line in lines
                       if _num(line.get('amount_snapshot')) > 0)
        negative_abs = sum(-_num(line.get('amount_snapshot'))
                           for line in lines
                           if _num(line.get('amount_snapshot')) < 0)
        credit = sum(_num(entry.get('amount')) for entry in entries
                     if entry.get('direction') == 'credit')
        debit = sum(_num(entry.get('amount')) for entry in entries
                    if entry.get('direction') == 'debit')
        if (abs(credit - positive) > AMOUNT_EPS
                or abs(debit - (positive + negative_abs)) > AMOUNT_EPS):
            raise GrirAccrualError(
                '过账分录与快照合计不一致（贷方 %.4f / 借方 %.4f，'
                '快照正额 %.4f / 负额 %.4f）' % (
                    credit, debit, positive, negative_abs),
                field_name='amount_snapshot', rule=GRIR_POSTING_IMBALANCE)

    @staticmethod
    def _run_summary(header: Dict[str, Any], lines: List[Dict[str, Any]], *,
                     skipped_price_missing: int = 0) -> Dict[str, Any]:
        return {
            'id': header.get('id'),
            'run_no': header.get('run_no'),
            'period_code': header.get('period_code'),
            'org_id': _to_int(header.get('org_id')),
            'currency_code': header.get('currency_code'),
            'status': header.get('status'),
            'as_of': header.get('as_of'),
            'line_count': len(lines),
            'total_amount': round(sum(_num(line.get('amount_snapshot'))
                                      for line in lines), 4),
            'skipped_price_missing': skipped_price_missing,
        }

    # ------------------------------------------------------------------
    # generate
    # ------------------------------------------------------------------
    def generate(self, payload: Optional[Dict[str, Any]] = None, *,
                 org_id: Any = None, period_code: Any = None,
                 currency_code: Any = None, as_of: Any = None) -> Dict[str, Any]:
        """按期间 + 组织 + 币种冻结快照，生成 draft 批次（同期间唯一）。"""
        data = dict(payload or {})
        if org_id is not None:
            data['org_id'] = org_id
        if period_code is not None:
            data['period_code'] = period_code
        if currency_code is not None:
            data['currency_code'] = currency_code
        if as_of is not None:
            data['as_of'] = as_of

        org = _to_int(data.get('org_id'))
        period = str(data.get('period_code') or '').strip()
        currency = str(data.get('currency_code') or '').strip().upper() \
            or DEFAULT_CURRENCY
        if not org:
            raise GrirAccrualError('必须指定库存组织 org_id',
                                   field_name='org_id', rule=GRIR_INVALID)
        if not PERIOD_PATTERN.match(period):
            raise GrirAccrualError('期间格式必须为 YYYY-MM',
                                   field_name='period_code', rule=GRIR_INVALID)
        as_of_date = _normalize_date(data.get('as_of')) or _period_end(period)

        existing = self._scoped_query(
            RUN_TABLE,
            'SELECT * FROM {0} WHERE period_code = ? AND org_id = ? '
            'AND currency_code = ?'.format(RUN_TABLE),
            [period, org, currency])
        if existing:
            raise GrirAccrualError(
                '期间 %s / 组织 %s / 币种 %s 已存在暂估批次（状态 %s）' % (
                    period, org, currency, existing[0].get('status')),
                field_name='period_code', rule=GRIR_RUN_EXISTS)

        rows = self._eligible_rows(org, as_of_date, currency)
        selected: List[Dict[str, Any]] = []
        skipped_price_missing = 0
        for row in rows:
            if row.get('valuation_price') in (None, ''):
                skipped_price_missing += 1
                continue
            selected.append(row)
        if not selected:
            raise GrirAccrualError(
                '截止 %s 没有可计提的已收货未开票行' % as_of_date,
                field_name='period_code', rule=GRIR_NO_ELIGIBLE_LINES)

        run_no = 'GRIR-{0}-{1}-{2}'.format(period, org, currency)
        now = MetaRepository.now()
        with self.ds.transaction():
            run_id = MetaRepository(self.ds, OBJECT_ID).insert({
                'run_no': run_no,
                'period_code': period,
                'org_id': org,
                'currency_code': currency,
                'as_of': as_of_date,
                'status': STATUS_DRAFT,
                'created_at': now,
                'updated_at': now,
            })
            line_repo = MetaRepository(self.ds, LINE_OBJECT_ID)
            for index, row in enumerate(selected, start=1):
                line_repo.insert({
                    'run_id': run_id,
                    'line_no': index,
                    'source_object': row.get('source_object'),
                    'source_line_id': _to_int(row.get('source_line_id')),
                    'supplier_account_id': _to_int(row.get('supplier_account_id'))
                    or None,
                    'item_id': _to_int(row.get('item_id')) or None,
                    'uom_id': _to_int(row.get('uom_id')) or None,
                    'qty_snapshot': _num(row.get('open_qty')),
                    'price_snapshot': _num(row.get('valuation_price')),
                    'amount_snapshot': _num(row.get('open_amount')),
                    'posting_date': row.get('posting_date'),
                    'accrual_account_id': None,
                    'created_at': now,
                    'updated_at': now,
                })

        header = self._load_header(run_id)
        lines = self._load_lines(run_id)
        return self._run_summary(header, lines,
                                 skipped_price_missing=skipped_price_missing)

    # ------------------------------------------------------------------
    # post
    # ------------------------------------------------------------------
    def post(self, run_id: Any) -> Dict[str, Any]:
        """draft → posted；分录随动作返回（不落表），写 `posted_at`。"""
        state: Dict[str, Any] = {}

        def load() -> Dict[str, Any]:
            header = self._load_header(run_id)
            if not header:
                raise GrirAccrualError('暂估批次不存在',
                                       field_name='id', rule=GRIR_NOT_FOUND)
            return header

        def replay(row: Dict[str, Any]) -> Dict[str, Any]:
            lines = self._load_lines(_to_int(row.get('id')))
            entries = self._entries(row, lines)
            return self._posted_result(row, entries, replay=True)

        def precheck(row: Dict[str, Any]) -> Dict[str, Any]:
            lines = self._load_lines(_to_int(row.get('id')))
            entries = self._entries(row, lines)
            self._assert_balanced(entries, lines)
            state['entries'] = entries
            state['posted_at'] = MetaRepository.now()
            return {'entries': entries, 'lines': lines}

        def apply_status(row: Dict[str, Any], context: Dict[str, Any]) -> None:
            apply_state(
                self.ds, OBJECT_ID, RUN_TABLE, 'post', row.get('id'),
                extra_fields={'posted_at': state['posted_at']},
                error_factory=lambda error: GrirAccrualError(
                    '状态已被并发修改，请刷新后重试', field_name='status',
                    rule=GRIR_STATE_INVALID))

        def state_error(_message: str, current: str) -> GrirAccrualError:
            if current == STATUS_REVERSED:
                return GrirAccrualError('已红冲批次不可过账',
                                        field_name='status',
                                        rule=GRIR_STATE_INVALID)
            return GrirAccrualError(
                '状态 %s 不可过账（仅 draft）' % current,
                field_name='status', rule=GRIR_STATE_INVALID)

        outcome = DocumentLifecycleService(self.ds).run_confirmation(
            ConfirmationSpec(
                record_id=run_id,
                to_status=STATUS_POSTED,
                load=load,
                from_status=(STATUS_DRAFT,),
                replay=replay,
                precheck=precheck,
                apply_status=apply_status,
                action='post',
                error=state_error))
        if outcome.replayed:
            return outcome.payload
        header = self._load_header(run_id) or dict(outcome.row)
        header['posted_at'] = state['posted_at']
        return self._posted_result(header, state['entries'], replay=False)

    @staticmethod
    def _posted_result(header: Dict[str, Any],
                       entries: List[Dict[str, Any]], *,
                       replay: bool) -> Dict[str, Any]:
        return {
            'id': header.get('id'),
            'run_no': header.get('run_no'),
            'period_code': header.get('period_code'),
            'org_id': _to_int(header.get('org_id')),
            'currency_code': header.get('currency_code'),
            'status': header.get('status'),
            'as_of': header.get('as_of'),
            'posted_at': header.get('posted_at'),
            'entry_count': len(entries),
            'entries': entries,
            'replay': replay,
        }

    # ------------------------------------------------------------------
    # reverse
    # ------------------------------------------------------------------
    def reverse(self, run_id: Any, reason: str = '') -> Dict[str, Any]:
        """posted → reversed；由创建器生成次期负数批次。"""
        header = self._load_header(run_id)
        if not header:
            raise GrirAccrualError('暂估批次不存在',
                                   field_name='id', rule=GRIR_NOT_FOUND)
        status = str(header.get('status') or '')
        if status not in (STATUS_POSTED, STATUS_REVERSED):
            raise GrirAccrualError(
                '状态 %s 不可红冲（仅 posted）' % status,
                field_name='status', rule=GRIR_STATE_INVALID)

        from meta.core.reversal_orchestrator import ReversalError, execute
        try:
            outcome = execute(
                self.ds, schema_id=OBJECT_ID, doc_id=header.get('id'),
                reason=reason or '', params={'reason': reason or ''})
        except ReversalError as error:
            raise self._map_reversal_error(error) from error
        result = self._run_summary(
            self._load_header(header.get('id')) or header,
            self._load_lines(_to_int(header.get('id'))))
        result['status'] = outcome.to_state
        result['replay'] = bool(outcome.replay)
        result['reversal_run'] = dict(outcome.document or {})
        return result

    @staticmethod
    def _map_reversal_error(error) -> 'GrirAccrualError':
        """编排器错误 → 暂估域错误（保留创建器的业务规则码）。"""
        from meta.core.reversal_orchestrator import to_domain_error
        return to_domain_error(
            error, GrirAccrualError,
            state_message='仅已过账批次可红冲',
            state_rule=GRIR_STATE_INVALID,
            failed_rule=GRIR_REVERSE_FAILED,
            field_name_default='status',
            raw_message=False)

    def create_reversal_run(self, original_id: Any,
                            reason: str = '') -> Dict[str, Any]:
        """红字创建器：建次期批次（行额取负、指向原行），状态直接 posted。"""
        original = self._load_header(original_id)
        if not original:
            raise GrirAccrualError('原暂估批次不存在',
                                   field_name='id', rule=GRIR_NOT_FOUND)
        origin_lines = self._load_lines(_to_int(original.get('id')))
        period = str(original.get('period_code') or '')
        if not PERIOD_PATTERN.match(period):
            raise GrirAccrualError('原批次期间非法',
                                   field_name='period_code',
                                   rule=GRIR_INVALID)
        next_period = _next_period_first_day(period)[:7]
        as_of_date = _next_period_first_day(period)
        org = _to_int(original.get('org_id'))
        currency = str(original.get('currency_code') or DEFAULT_CURRENCY)

        existing = self._scoped_query(
            RUN_TABLE,
            'SELECT * FROM {0} WHERE period_code = ? AND org_id = ? '
            'AND currency_code = ?'.format(RUN_TABLE),
            [next_period, org, currency])
        if existing:
            raise GrirAccrualError(
                '次期 %s 已存在暂估批次，无法生成红冲批次' % next_period,
                field_name='period_code', rule=GRIR_REVERSAL_PERIOD_EXISTS)

        run_no = 'GRIR-{0}-{1}-{2}'.format(next_period, org, currency)
        now = MetaRepository.now()
        run_id = MetaRepository(self.ds, OBJECT_ID).insert({
            'run_no': run_no,
            'period_code': next_period,
            'org_id': org,
            'currency_code': currency,
            'as_of': as_of_date,
            'status': STATUS_POSTED,
            'posted_at': now,
            'created_at': now,
            'updated_at': now,
        })
        line_repo = MetaRepository(self.ds, LINE_OBJECT_ID)
        for line in origin_lines:
            line_repo.insert({
                'run_id': run_id,
                'line_no': _to_int(line.get('line_no')),
                'source_object': line.get('source_object'),
                'source_line_id': _to_int(line.get('source_line_id')),
                'supplier_account_id': line.get('supplier_account_id'),
                'item_id': line.get('item_id'),
                'uom_id': line.get('uom_id'),
                'qty_snapshot': _num(line.get('qty_snapshot')),
                'price_snapshot': line.get('price_snapshot'),
                'amount_snapshot': -_num(line.get('amount_snapshot')),
                'posting_date': as_of_date,
                'accrual_account_id': None,
                'reversed_by_line_id': _to_int(line.get('id')),
                'created_at': now,
                'updated_at': now,
            })

        header = self._load_header(run_id) or {}
        result = self._run_summary(header, self._load_lines(run_id))
        result['reversal_of'] = _to_int(original.get('id'))
        result['reason'] = reason or ''
        return result

    # ------------------------------------------------------------------
    # 读取
    # ------------------------------------------------------------------
    def get_run(self, run_id: Any) -> Dict[str, Any]:
        header = self._load_header(run_id)
        if not header:
            raise GrirAccrualError('暂估批次不存在',
                                   field_name='id', rule=GRIR_NOT_FOUND)
        return {'header': header,
                'lines': self._load_lines(_to_int(header.get('id')))}

    def list_runs(self, period_code: Any = None, status: Any = None,
                  org_id: Any = None, currency_code: Any = None,
                  page: int = 1, page_size: int = 50) -> Dict[str, Any]:
        where: List[str] = []
        params: List[Any] = []
        if str(period_code or '').strip():
            where.append('period_code = ?')
            params.append(str(period_code).strip())
        if str(status or '').strip():
            where.append('status = ?')
            params.append(str(status).strip())
        if _to_int(org_id):
            where.append('org_id = ?')
            params.append(_to_int(org_id))
        if str(currency_code or '').strip():
            where.append('currency_code = ?')
            params.append(str(currency_code).strip().upper())
        clause = (' WHERE ' + ' AND '.join(where)) if where else ''
        total_row = self._scoped_query(
            RUN_TABLE,
            'SELECT COUNT(1) AS total FROM {0}{1}'.format(RUN_TABLE, clause),
            params)
        page = max(_to_int(page) or 1, 1)
        page_size = min(max(_to_int(page_size) or 50, 1), 500)
        # LIMIT/OFFSET 用整形字面量：`apply_tenant_scope` 会把 tenant_id 参数追加到
        # params 末尾，若分页仍用占位符会导致参数与占位符错位（租户值被当成 LIMIT）。
        rows = self._scoped_query(
            RUN_TABLE,
            'SELECT * FROM {0}{1} ORDER BY period_code DESC, id DESC '
            'LIMIT {2} OFFSET {3}'.format(
                RUN_TABLE, clause, page_size, (page - 1) * page_size),
            params)
        return {'rows': rows,
                'total': _to_int((total_row[0] if total_row else {}).get('total')),
                'page': page, 'page_size': page_size}

    def reconciliation(self, params: Optional[Dict[str, Any]] = None, *,
                       org_id: Any = None, currency_code: Any = None,
                       as_of: Any = None) -> Dict[str, Any]:
        """勾稽（§11.6）：只聚合视图 `SUM(open_amount)`，不自行复算。"""
        data = dict(params or {})
        if org_id is not None:
            data['org_id'] = org_id
        if currency_code is not None:
            data['currency_code'] = currency_code
        if as_of is not None:
            data['as_of'] = as_of

        where = ['accrual_eligible = 1']
        args: List[Any] = []
        if _to_int(data.get('org_id')):
            where.append('tenant_id = ?')
            args.append(_to_int(data.get('org_id')))
        if str(data.get('currency_code') or '').strip():
            where.append("COALESCE(currency_code, 'CNY') = ?")
            args.append(str(data.get('currency_code')).strip().upper())
        cutoff = _normalize_date(data.get('as_of'))
        if cutoff:
            where.append('posting_date IS NOT NULL AND posting_date <= ?')
            args.append(cutoff)
        rows = self._scoped_query(
            LEDGER_VIEW,
            'SELECT supplier_account_id, COALESCE(currency_code, '
            "'CNY') AS currency_code, "
            '       SUM(open_amount) AS open_amount, '
            '       COUNT(1) AS line_count '
            'FROM {0} WHERE {1} '
            'GROUP BY supplier_account_id, COALESCE(currency_code, '
            "'CNY') "
            'ORDER BY supplier_account_id, currency_code'.format(
                LEDGER_VIEW, ' AND '.join(where)),
            args)
        return {
            'items': rows,
            'totals': {
                'open_amount': round(sum(_num(row.get('open_amount'))
                                         for row in rows), 4),
                'line_count': sum(_to_int(row.get('line_count')) for row in rows),
            },
            'as_of': cutoff or None,
            'generated_at': MetaRepository.now(),
        }