# -*- coding: utf-8 -*-
"""单据取号唯一入口。

取号必须在开事务前独立完成（NumberSequenceEngine 的硬约束：嵌入调用方
事务会退化为「锁持有到 COMMIT + 回滚把号一并回滚」）。本服务只负责
「解析序列 → 分配」，各调用方自行决定取号失败是静默跳过还是抛域错误。

[Rule Convergence M1 2026-11-07] 对象 → 编号列 / 日期列 / 序列来源不再写死，
统一读取各 BO YAML 的 `numbering` 声明（经 registry 加载；registry 未就绪时
经 ``declaration_loader`` 读取同名 schema 文件，保持同一真源）。
"""

import logging
import os
import re

from meta.core.declaration_loader import load_declaration
from meta.core.tenant_sql_guard import tenant_scoped_query

logger = logging.getLogger(__name__)

#: 回落告警去重：同一 object_type 每进程只告警一次，避免批量建单刷屏
_FALLBACK_WARNED = set()

_SCHEMA_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'schemas')


def _warn_fallback(object_type, reason):
    """未走取号门面时留痕（只告警一次，不静默）。"""
    if object_type in _FALLBACK_WARNED:
        return
    _FALLBACK_WARNED.add(object_type)
    logger.warning('[numbering] %s 未走取号门面（%s），沿用调用方旧格式',
                   object_type, reason)


#: [B11 2026-12-15] 取号单源显式登记：声明了 ``document.number_field`` 但编号
#: 由领域服务/人工/外部来号维护、不接入 ``DocumentNumberService`` 的对象。
#: 值 = 取号口径说明（供门禁与审计追溯）。
CUSTOM_NUMBERING_REGISTRY = {
    'delivery': '交付单号由 shipment_service.allocate_delivery_no 按 shipment 画像序列取号，'
                '未配置序列时回落旧格式 `<ORG>-DN-<yyyyMM>-<seq>`（领域自定义，不回写 delivery 画像）',
    'signature_request': '签署请求号由 signature.service._provider_request_no 生成（签署域自定义格式）',
    'supplier_response': '供应商报价号 = {negotiation_no}-S{supplier_party_id}-R{revision_no}'
                         '（supplier_response_service 自定义拼装，含供应商段保证唯一）',
    'task_group': '作业组号由创建入口人工/外部传入（task_group_service 只读校验）',
    'transport_appointment': '预约号由调用方传入，transport_appointment_service 校验唯一（外部来号）',
}


def _profile_numbering(number_field, business_date_field, numbering):
    """按 document 画像合成取号配置（与 resolve_document_numbering 同口径）。"""
    config = {
        'no_field': number_field,
        'date_field': business_date_field or '',
    }
    numbering = dict(numbering or {})
    if not numbering.get('scope_bo'):
        config['type_table'] = 'type_definitions'
    config.update(numbering)
    return config


def _read_numbering(object_type):
    """读取对象的编号声明；未声明返回 None。

    优先 legacy 顶层 ``numbering``；未声明但存在 ``document.number_field`` 时
    从单据画像合成（B11：顶层 numbering 迁入 document.numbering 后仍可读到）。
    """
    from meta.core.models import registry

    meta_obj = registry.get(object_type)
    if meta_obj is not None:
        config = getattr(meta_obj, 'numbering', None)
        if config:
            return config
        profile = getattr(meta_obj, 'document_profile', None)
        if profile is not None and profile.number_field:
            return _profile_numbering(
                profile.number_field, profile.business_date_field,
                profile.numbering)
        return None

    declaration = load_declaration(object_type) or {}
    config = declaration.get('numbering')
    if config:
        return config
    document = declaration.get('document') or {}
    if document.get('number_field'):
        return _profile_numbering(
            document.get('number_field'), document.get('business_date_field'),
            document.get('numbering'))
    return None


def get_numbering_map():
    """返回 {object_type: numbering}，仅收录声明了编号规则的对象。

    辅助索引，不构成第二真源（§11.1 / §13 T6）：运行时一律以
    ``resolve_document_numbering(object_type)`` 为准；兼容 legacy 顶层
    ``numbering`` 与 ``document.numbering`` 画像（_read_numbering 同口径）。
    禁止新增调用方。
    """
    from meta.core.models import registry

    result = {}
    for object_type in (registry.get_all() or {}):
        config = _read_numbering(object_type)
        if config:
            result[object_type] = config

    if result:
        return result

    # registry 未加载（脚本 / 单测直调）：按同名 schema 文件兜底
    try:
        names = os.listdir(_SCHEMA_DIR)
    except OSError:
        return result
    for name in names:
        if not name.endswith('.yaml'):
            continue
        config = _read_numbering(name[:-5])
        if config:
            result[name[:-5]] = config
    return result


def resolve_document_numbering(object_type):
    """[P1 2026-11-06] 元数据优先的取号绑定解析。

    `document.number_field` 非空即视为该对象参与取号；`type_table` 默认
    `type_definitions`（声明了 `numbering.scope_bo` 的对象走 scope 分支，
    例如调拨发货单），其余键由 `document.numbering` 覆盖。
    未声明 `document:` 的对象回落 `NUMBERING`（存量兼容）。
    """
    try:
        from meta.core.models import registry
        meta_object = registry.get(object_type)
    except Exception:  # noqa: BLE001 - 测试环境 registry 可能未初始化
        meta_object = None

    profile = getattr(meta_object, 'document_profile', None)
    if profile is not None and profile.number_field:
        config = {
            'no_field': profile.number_field,
            'date_field': profile.business_date_field or '',
        }
        numbering = dict(profile.numbering or {})
        if not numbering.get('scope_bo'):
            config['type_table'] = 'type_definitions'
        config.update(numbering)
        return config
    return _read_numbering(object_type)


class DocumentNumberError(ValueError):
    """取号失败（序列未配置 / 分配异常）。"""

    code = 'DOCUMENT_NUMBER_UNAVAILABLE'

    def __init__(self, message, field_name='', rule=''):
        super().__init__(message)
        self.field_name = field_name
        self.rule = rule


def fallback_number(data_source, table: str, prefix: str, *,
                    id_column: str = 'id', date_text: str = None,
                    offset: int = 1, width: int = 5) -> str:
    """统一旧格式兜底编号（`PREFIX-YYYYMM-NNNNN`），供各域声明式回落使用。

    取号/回落均应在事务外调用。序号取当前表 MAX(id)+offset；仅供未绑定编号
    序列的环境兜底，不替代 DocumentNumberService 序列分配。
    """
    from datetime import datetime
    max_id = 0
    try:
        row = data_source.execute(
            'SELECT COALESCE(MAX(%s), 0) FROM %s' % (id_column, table)).fetchone()
        max_id = int(row[0] or 0) if row else 0
    except Exception:  # noqa: BLE001
        max_id = 0
    stamp = (date_text or datetime.now().isoformat())[:7].replace('-', '')
    return '%s-%s-%0*d' % (prefix, stamp, int(width), max_id + int(offset or 0))


class DocumentNumberService:
    def __init__(self, data_source):
        self._ds = data_source

    def allocate_for(self, object_type, payload, *, required=False):
        """返回分配到的编号；已带号时返回 None。

        未声明取号规则的对象一律抛 DocumentNumberError（``required`` 不生效）；
        ``required`` 只控制「已声明但缺日期 / 未绑定序列 / 序列不存在 /
        分配失败」是否抛错（False 时返回 None）。
        """
        config = resolve_document_numbering(object_type)
        if config is None:
            raise DocumentNumberError('未声明取号规则的单据类型: %s' % object_type)
        no_field = config['no_field']
        if payload.get(no_field):
            return None

        date_value = payload.get(config['date_field'])
        if date_value in (None, ''):
            return self._fail(config, required, '缺少取号日期')

        sequence_id = self._resolve_sequence_id(object_type, config, payload)
        if sequence_id in (None, ''):
            return self._fail(config, required, '单据类型未绑定编号序列')

        sequence = self._sequence_row(sequence_id)
        if not sequence:
            return self._fail(config, required, '编号序列 %s 不存在' % sequence_id)

        from meta.core.number_sequence_engine import (
            NumberSequenceEngine, NumberSequenceError)
        try:
            return NumberSequenceEngine(self._ds).allocate(
                dict(sequence), {},
                {config['date_field']: date_value})
        except NumberSequenceError as error:
            # 序列存在但分配失败（耗尽 / 模式非法）属异常，不受 required 影响
            raise DocumentNumberError(
                str(error), field_name=no_field,
                rule='NUMBER_SEQUENCE_UNAVAILABLE') from error

    def allocate_or_fallback(self, object_type, payload, fallback):
        """[CAP-08] 有取号声明走门面，未声明 / 取号失败回落调用方旧格式。

        取号与回落都必须在事务外执行（NumberSequenceEngine 硬约束）。
        `fallback` 为无参可调用对象；返回 `(number, via_facade)`。
        未声明 numbering 的对象保留旧格式并写一条 WARNING（不静默、不造序列）。
        """
        if resolve_document_numbering(object_type) is None:
            _warn_fallback(object_type, '未声明 numbering')
            return fallback(), False
        try:
            number = self.allocate_for(object_type, payload)
        except DocumentNumberError as error:
            _warn_fallback(object_type, str(error))
            return fallback(), False
        except Exception as error:  # 序列表缺失等环境不完整场景：回落旧格式
            _warn_fallback(object_type, str(error))
            return fallback(), False
        if not number:
            return fallback(), False
        return number, True

    def _resolve_sequence_by_code(self, code):
        """按 code 取序列：优先本租户，缺失回落租户 1 的模板行。"""
        from meta.core.tenant_context import current_tenant_id
        from meta.core.tenant_sql_guard import has_tenant_column

        if not has_tenant_column(self._ds, 'number_sequences'):
            rows = self._ds.query(
                'SELECT id FROM number_sequences WHERE code = ?', [code])
            return rows[0].get('id') if rows else None

        tid = current_tenant_id()
        rows = self._ds.query(
            'SELECT id FROM number_sequences WHERE code = ? AND tenant_id = ? '
            'ORDER BY id LIMIT 1', [code, tid])
        if not rows and tid != 1:
            rows = self._ds.query(
                'SELECT id FROM number_sequences WHERE code = ? AND tenant_id = 1 '
                'ORDER BY id LIMIT 1', [code])
        return rows[0].get('id') if rows else None

    def load_sequence_config(self, code):
        """按 code 读取完整序列配置行（含租户回落），供领域服务取号复用。

        领域层不得直连 `number_sequences`（CAP-05 / test_numbering_boundary），
        统一从这里拿配置再交给 `NumberSequenceEngine.allocate`。
        """
        from meta.core.tenant_context import current_tenant_id
        from meta.core.tenant_sql_guard import has_tenant_column

        if not has_tenant_column(self._ds, 'number_sequences'):
            rows = self._ds.query(
                'SELECT * FROM number_sequences WHERE code = ?', [code])
            return rows[0] if rows else None

        tid = current_tenant_id()
        rows = self._ds.query(
            'SELECT * FROM number_sequences WHERE code = ? AND tenant_id = ? '
            'ORDER BY id LIMIT 1', [code, tid])
        if not rows and tid != 1:
            rows = self._ds.query(
                'SELECT * FROM number_sequences WHERE code = ? AND tenant_id = 1 '
                'ORDER BY id LIMIT 1', [code])
        return rows[0] if rows else None

    def _resolve_sequence_id(self, object_type, config, payload):
        type_table = config.get('type_table')
        # [返利域 RB-04] 类型字段可由 numbering.type_field 覆盖（默认 document_type_id），
        # 支持自定义类型表（如 rebate_contract_type）。
        type_field = config.get('type_field') or 'document_type_id'
        type_id = payload.get(type_field)
        if type_table and type_id not in (None, ''):
            rows = tenant_scoped_query(
                self._ds,
                'SELECT number_sequence_id FROM %s WHERE id = ?' % type_table,
                [type_id])
            return rows[0].get('number_sequence_id') if rows else None

        scope_bo = config.get('scope_bo')
        if scope_bo:
            rows = self._ds.query(
                'SELECT number_sequence_id FROM type_definitions '
                "WHERE scope_bo = ? AND level = 'header' ORDER BY id LIMIT 1",
                [scope_bo])
            sequence_id = rows[0].get('number_sequence_id') if rows else None
            if sequence_id in (None, ''):
                code = config.get('fallback_sequence_code')
                if code:
                    sequence_id = self._resolve_sequence_by_code(code)
            return sequence_id

        # 无类型表 / 无类型值时按序列 code 解析（结算单等独立编号对象）。
        code = config.get('fallback_sequence_code')
        if code:
            return self._resolve_sequence_by_code(code)
        return None

    # ── 外部编号校验（T6.1） ────────────────────────────────────

    def validate_external_number(self, object_type, number, payload=None, *,
                                 table_name=None, exclude_id=None):
        """校验调用方自带单号是否符合序列格式、区间且未重复，返回原值。

        取号与校验是两条路径：已带号时 `allocate_for` 直接返回 None，
        等于绕过全部约束。本方法补上「格式 / 起始值 / 位数上限 / 唯一性」
        四道检查，失败抛 DocumentNumberError（由 API 层转 400）。

        on_exhaust 语义：
          - error  ：流水位数必须恰好等于 {SEQ:n} 的 n，超出容量即拒绝；
          - extend ：允许超过 n 位，只要求不少于 n 位。
        """
        if not isinstance(number, str) or not number.strip():
            raise DocumentNumberError('编号不能为空', rule='NUMBER_FORMAT_INVALID')
        number = number.strip()

        config = resolve_document_numbering(object_type)
        if config is None:
            raise DocumentNumberError(
                '未声明取号规则的单据类型: %s' % object_type,
                rule='NUMBER_SEQUENCE_UNSUPPORTED')
        no_field = config['no_field']
        payload = dict(payload or {})

        sequence_id = self._resolve_sequence_id(object_type, config, payload)
        if sequence_id in (None, ''):
            raise DocumentNumberError(
                '单据类型未绑定编号序列，无法校验外部编号',
                field_name=no_field, rule='NUMBER_SEQUENCE_UNAVAILABLE')
        sequence = self._sequence_row(sequence_id)
        if sequence is None:
            raise DocumentNumberError(
                '编号序列 %s 不存在' % sequence_id,
                field_name=no_field, rule='NUMBER_SEQUENCE_UNAVAILABLE')

        seq_value = self._match_sequence_value(config, sequence, payload, number)
        if seq_value < int(sequence.get('start_value') or 1):
            raise DocumentNumberError(
                '编号流水 %d 小于序列起始值 %s' % (seq_value, sequence.get('start_value')),
                field_name=no_field, rule='NUMBER_OUT_OF_RANGE')

        table = table_name or self._table_for(object_type)
        if not table:
            raise DocumentNumberError(
                '无法解析 %s 的表名，无法校验编号唯一性' % object_type,
                field_name=no_field, rule='NUMBER_TABLE_UNRESOLVED')
        self._assert_unique(table, no_field, number, exclude_id, config)
        return number

    def _sequence_row(self, sequence_id):
        rows = tenant_scoped_query(
            self._ds,
            'SELECT code, pattern, scope_fields, date_field, start_value, on_exhaust '
            'FROM number_sequences WHERE id = ?', [sequence_id])
        return dict(rows[0]) if rows else None

    def _match_sequence_value(self, config, sequence, payload, number):
        """按序列模式把外部编号还原为流水数字；不匹配抛 FORMAT_INVALID。"""
        pattern = sequence.get('pattern') or ''
        padding = self._seq_padding(pattern)
        if padding <= 0:
            raise DocumentNumberError(
                '编号序列缺少 {SEQ:n} 流水段',
                field_name=config['no_field'], rule='NUMBER_SEQUENCE_UNAVAILABLE')

        rendered = self._render_date_tokens(config, sequence, payload, pattern)
        regex, seq_index = self._pattern_regex(
            rendered, payload, padding, sequence.get('on_exhaust') or 'error')
        match = regex.match(number)
        if not match:
            raise DocumentNumberError(
                '编号 %s 不符合序列模式 %s' % (number, pattern),
                field_name=config['no_field'], rule='NUMBER_FORMAT_INVALID')
        return int(match.group(seq_index))

    @staticmethod
    def _seq_padding(pattern):
        found = re.search(r'\{SEQ:(\d+)\}', pattern or '')
        return int(found.group(1)) if found else 0

    @staticmethod
    def _render_date_tokens(config, sequence, payload, pattern):
        """把 {DATE:fmt} 换成 payload 业务日期的实际值；缺日期则拒绝校验。"""
        if not re.search(r'\{DATE:', pattern):
            return pattern
        date_field = sequence.get('date_field') or config['date_field']
        raw = payload.get(date_field)
        if raw in (None, ''):
            raise DocumentNumberError(
                '缺少编号日期字段 `%s`，无法校验外部编号' % date_field,
                field_name=config['no_field'], rule='NUMBER_FORMAT_INVALID')

        from meta.core.number_sequence_engine import (
            _DATE_FORMATS, _DATE_TOKEN_RE, NumberSequenceEngine)

        def _repl(m):
            fmt = m.group(1)
            return NumberSequenceEngine._coerce_date(raw, date_field).strftime(
                _DATE_FORMATS[fmt])

        return _DATE_TOKEN_RE.sub(_repl, pattern)

    @staticmethod
    def _pattern_regex(pattern, payload, padding, on_exhaust):
        """把渲染后的模式转成正则；返回 (regex, 流水分组序号)。"""
        from meta.core.key_template_engine import KeyTemplateParser

        parts = []
        group_index = 0
        seq_index = 0
        for token in KeyTemplateParser().parse(pattern):
            kind = token['type']
            if kind == 'field':
                value = payload.get(token['name'])
                if value in (None, ''):
                    raise DocumentNumberError(
                        '编号模式引用的字段 `%s` 缺少取值' % token['name'],
                        rule='NUMBER_FORMAT_INVALID')
                parts.append(re.escape(str(value).upper()))
            elif kind == 'sequence':
                group_index += 1
                seq_index = group_index
                quantifier = '%d,' % padding if on_exhaust == 'extend' else str(padding)
                parts.append('(\\d{%s})' % quantifier)
            else:
                parts.append(re.escape(token['value']))
        return re.compile('^' + ''.join(parts) + '$'), seq_index

    def _assert_unique(self, table, no_field, number, exclude_id, config):
        from meta.core.tenant_sql_guard import tenant_condition

        sql = 'SELECT id FROM %s WHERE %s = ?' % (table, no_field)
        params = [number]
        tenant_sql, tenant_params = tenant_condition(table, self._ds)
        if tenant_sql:
            sql += ' AND ' + tenant_sql
            params.extend(tenant_params)
        if exclude_id not in (None, ''):
            sql += ' AND id <> ?'
            params.append(exclude_id)
        sql += ' LIMIT 1'
        if self._ds.query(sql, params):
            raise DocumentNumberError(
                '编号 %s 已被使用' % number,
                field_name=config['no_field'], rule='NUMBER_DUPLICATE')

    @staticmethod
    def _table_for(object_type):
        from meta.core.models import registry

        meta_obj = registry.get(object_type)
        return getattr(meta_obj, 'table_name', '') if meta_obj else ''

    @staticmethod
    def _fail(config, required, message):
        if not required:
            return None
        raise DocumentNumberError(
            message, field_name=config['no_field'],
            rule='NUMBER_SEQUENCE_UNAVAILABLE')
