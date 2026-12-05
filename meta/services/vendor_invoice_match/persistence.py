# -*- coding: utf-8 -*-
"""PersistenceMixin：落库 / 编号 / 审计（自 vendor_invoice_match_service 拆分）。"""
from __future__ import annotations

from meta.services.vendor_invoice_match.helpers import (
    Any,
    Dict,
    List,
    MATCH_MATCHED,
    Optional,
    REVERSIBLE_ROLES,
    SCOPE_BO,
    STATUS_POSTED,
    VendorInvoiceError,
    _RED_LINE_NEGATE_FIELDS,
    _db_value,
    _f,
    _header_table,
    _int,
    _invoice_schedule_table,
    _line_table,
    _s,
    logger,
)


class PersistenceMixin:
    def _assert_reversible(self, header: Dict[str, Any]) -> None:
        meta = self._resolve_document_meta(header.get('document_type_id'))
        # R-VI-52：发票 / 贷项 / 借项均可红冲（红字类型由 reversal_type_id 派生）
        if _s(meta.get('document_role')) not in REVERSIBLE_ROLES:
            raise VendorInvoiceError(
                '只有发票 / 贷项 / 借项可红冲', 'VI_NOT_REVERSIBLE', 'document_type_id')
        if not _int(meta.get('reversal_type_id')):
            raise VendorInvoiceError(
                '采购发票类型未声明红字类型', 'VI_REVERSAL_NOT_DECLARED', 'document_type_id')
        if _s(header.get('status')) != STATUS_POSTED:
            raise VendorInvoiceError(
                '仅已过账采购发票可红冲', 'VI_STATE_INVALID', 'status')
        if self._find_red_document(header.get('id')):
            raise VendorInvoiceError(
                '该采购发票已红冲', 'VI_REVERSAL_EXISTS', 'id')

    def _resolve_document_meta(self, document_type_id: Any) -> Dict[str, Any]:
        rows = self._rows(
            'SELECT id, code, document_role, document_category, direction, '
            'reversal_type_id FROM type_definitions '
            'WHERE id = ? AND scope_bo = ?',
            [_int(document_type_id), SCOPE_BO], 'type_definitions',
        )
        if not rows:
            raise VendorInvoiceError(
                '采购发票单据类型不存在', 'VI_TYPE_UNKNOWN', 'document_type_id')
        return rows[0]

    def _find_red_document(self, invoice_id: Any) -> Optional[Dict[str, Any]]:
        # R-VI-52：红字单方向随原单而变（贷项的红字为 +1 借项），不按 direction 过滤
        return self._one(
            'SELECT id, invoice_no, status FROM {0} '
            'WHERE reversal_of_invoice_id = ? '
            "AND status != 'cancelled'".format(_header_table()),
            [_int(invoice_id)], _header_table(),
        )

    def _allocate_number(self, invoice_date: str, document_type_id: Any) -> str:
        try:
            from meta.services.document_number_service import DocumentNumberService
            return DocumentNumberService(self.ds).allocate_for(
                SCOPE_BO,
                {'invoice_date': _s(invoice_date)[:10],
                 'document_type_id': _int(document_type_id)},
                required=True,
            )
        except Exception as exc:
            raise VendorInvoiceError(
                '采购发票单号分配失败: {0}'.format(exc),
                'VI_NUMBER_UNAVAILABLE', 'invoice_no') from exc

    def _insert_header(self, data: Dict[str, Any]) -> int:
        columns = self._columns(_header_table())
        payload = {key: _db_value(value) for key, value in data.items()
                   if key in columns}
        if not payload:
            return 0
        names = ', '.join(payload)
        marks = ', '.join('?' for _ in payload)
        cursor = self.ds.execute(
            'INSERT INTO {0} ({1}) VALUES ({2})'.format(_header_table(), names, marks),
            list(payload.values()),
        )
        new_id = _int(getattr(cursor, 'lastrowid', 0))
        if not new_id:
            row = self._one(
                'SELECT id FROM {0} WHERE invoice_no = ? ORDER BY id DESC LIMIT 1'
                .format(_header_table()), [payload.get('invoice_no')], _header_table())
            new_id = _int(row.get('id')) if row else 0
        return new_id

    def _insert_lines(self, invoice_id: int, lines: List[Dict[str, Any]],
                      now: str, negate: bool = True,
                      match_status: str = MATCH_MATCHED,
                      link_original: bool = True) -> List[int]:
        """插入发票行。

        `match_status` / `link_original` 供「合同期次生成发票」等
        非匹配场景使用（默认值保持贷项镜像行的既有行为）。
        """
        columns = self._columns(_line_table())
        new_ids: List[int] = []
        for index, line in enumerate(lines, start=1):
            payload = {key: _db_value(value) for key, value in line.items()
                       if key in columns}
            payload.pop('id', None)
            if negate:
                # R-VI-52：镜像取反（发票正行→贷项负行；贷项负行→借项正行）
                for field in _RED_LINE_NEGATE_FIELDS:
                    if field in payload:
                        payload[field] = -_f(payload[field])
            payload.update({
                'invoice_id': int(invoice_id),
                'line_no': index,
                'invoice_line_id': (_int(line.get('original_line_id')
                                        or line.get('id'))
                                    if link_original else None),
                'match_status': match_status,
                'match_exception_reason': None,
                'override_reason': None,
                'overridden_by': None,
                'overridden_at': None,
                'created_at': now,
                'created_by': 'system',
                'updated_at': now,
                'updated_by': 'system',
            })
            payload = {key: value for key, value in payload.items() if key in columns}
            names = ', '.join(payload)
            marks = ', '.join('?' for _ in payload)
            cursor = self.ds.execute(
                'INSERT INTO {0} ({1}) VALUES ({2})'.format(_line_table(), names, marks),
                list(payload.values()),
            )
            new_ids.append(_int(getattr(cursor, 'lastrowid', 0)))
        return new_ids

    def _insert_schedule(self, row: Dict[str, Any]) -> int:
        row = dict(row)
        row.pop('id', None)
        columns = [key for key in row if key in self._columns(_invoice_schedule_table())]
        if not columns:
            return 0
        sql = 'INSERT INTO {0} ({1}) VALUES ({2})'.format(
            _invoice_schedule_table(), ', '.join(columns),
            ', '.join('?' * len(columns)))
        cursor = self.ds.execute(sql, [_db_value(row[c]) for c in columns])
        return _int(getattr(cursor, 'lastrowid', 0))

    # ------------------------------------------------------------------ 审计
    def _audit(self, invoice_id: Any, action: str, *, user_name: str = 'system',
               extra: Optional[Dict[str, Any]] = None, outcome: str = 'success') -> bool:
        try:
            if not self.ds.table_exists('audit_logs'):
                return False
            from meta.services.audit_service import AuditService
            AuditService(self.ds).log(
                'vendor_invoice', _int(invoice_id), action,
                user_name=user_name or 'system',
                outcome=outcome,
                extra_data=extra or {},
            )
            return True
        except Exception as exc:
            logger.warning('[vendor_invoice] audit failed: %s', exc)
            return False
