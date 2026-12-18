# -*- coding: utf-8 -*-
"""销售发票单据身份元数据测试（S8 Wave D FR-2/FR-3/FR-4）。

覆盖：
  · AC-2.x 角色 / 方向由类型元数据派生，未知类型 fail-closed；
  · AC-3.x 头 / 行方向与符号（direction 驱动，`_is_red` 不再读类别）；
  · AC-4.x 红冲读取 `reversal_type_id`，非正向发票拒绝红冲。

夹具: meta/tests/factories/_customer_invoice_helpers.py（内存库，raw SQL 在工厂内）
"""
from decimal import Decimal

import pytest


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

pytestmark = pytest.mark.unit

from meta.core import reversal_orchestrator, reversal_profiles  # noqa: E402
from meta.core.reversal_orchestrator import ReversalError  # noqa: E402
from meta.services.customer_invoice_service import (  # noqa: E402
    CustomerInvoiceError,
    CustomerInvoiceService,
    _check_line_source_policy,
    _line_source_kind,
)
from meta.services.reversal_primitives import (  # noqa: E402
    DOC_CREATORS,
    get_doc_creator,
    get_primitive,
)
from meta.tests.factories._customer_invoice_helpers import (  # noqa: E402
    CURRENCY_ID,
    CUSTOMER_ID,
    INVOICE_DATE,
    ORDER_LINE_DELIVERY,
    ORG_ID,
    PAYMENT_TERM_ID,
    SHIP_LINE_ID,
    SHIPMENT_ID,
    build_conn,
    get_header,
    get_lines,
    get_schedules,
    make_ds,
    set_type_identity,
    shipment_billed,
    type_id,
    type_identity,
)

BASE_HEADER = {
    'invoice_date': INVOICE_DATE,
    'customer_account_id': CUSTOMER_ID,
    'currency_id': CURRENCY_ID,
    'org_id': ORG_ID,
}


def _service(conn):
    return CustomerInvoiceService(make_ds(conn))


def _posted_invoice(conn):
    service = _service(conn)
    result = service.create_from_shipment(
        dict(BASE_HEADER, shipment_id=SHIPMENT_ID,
             lines=[{'shipment_line_id': SHIP_LINE_ID, 'qty': 40}]))
    service.submit(result['id'])
    service.post(result['id'])
    return service, result


def _expect(error, rule):
    assert isinstance(error.value, CustomerInvoiceError)
    assert error.value.rule == rule
    return error.value


# ---------------------------------------------------------------- AC-2 元数据

def test_prepare_header_derives_identity_from_type():
    conn = build_conn()
    header = _service(conn).prepare_header(dict(
        BASE_HEADER, document_type_id=type_id(conn, 'SINV'),
        document_category='credit_memo', direction=-1))

    # 调用方传入的类别 / 方向不生效（元数据单一事实源）
    assert header['document_category'] == 'invoice'
    assert header['direction'] == 1


def test_credit_document_derives_negative_direction():
    conn = build_conn()
    service, original = _posted_invoice(conn)

    credit = service.create_credit_from_invoice(
        {'source_invoice_id': original['id'], 'reason': '折让'})
    header = get_header(conn, credit['id'])

    assert header['document_category'] == 'credit_memo'
    assert header['direction'] == -1
    line = get_lines(conn, credit['id'])[0]
    assert Decimal(str(line['qty'])) < 0
    assert Decimal(str(line['net_amount'])) < 0
    assert Decimal(str(header['gross_amount'])) == sum(
        Decimal(str(item['gross_amount'])) for item in get_lines(conn,
                                                                 credit['id']))


@pytest.mark.parametrize('fields', [
    {'status': 'inactive'},
    {'document_role': 'unknown_role'},
    {'direction': 0},
    {'document_role': None},
])
def test_unknown_identity_fails_closed(fields):
    conn = build_conn()
    set_type_identity(conn, 'SINV', **fields)

    with pytest.raises(CustomerInvoiceError) as error:
        _service(conn).create_from_shipment(
            dict(BASE_HEADER, shipment_id=SHIPMENT_ID))
    _expect(error, 'INVOICE_TYPE_UNKNOWN')


def test_missing_type_fails_closed():
    conn = build_conn()

    with pytest.raises(CustomerInvoiceError) as error:
        _service(conn).prepare_header(dict(BASE_HEADER,
                                           document_type_id=9999))
    _expect(error, 'INVOICE_TYPE_UNKNOWN')


# ---------------------------------------------------------------- AC-3 方向

def test_is_red_is_direction_only():
    service = _service(build_conn())

    assert service._is_red({'direction': -1}) is True
    assert service._is_red({'direction': 1}) is False
    # 类别 / 反转指针不再参与判定
    assert service._is_red({'direction': 1,
                            'document_category': 'credit_memo'}) is False
    assert service._is_red({'direction': 1,
                            'reversal_of_invoice_id': 9}) is False


def test_forward_invoice_lines_stay_positive():
    conn = build_conn()
    _, original = _posted_invoice(conn)

    header = get_header(conn, original['id'])
    lines = get_lines(conn, original['id'])
    assert header['direction'] == 1
    assert all(Decimal(str(line['qty'])) > 0 for line in lines)
    assert Decimal(str(header['gross_amount'])) == sum(
        Decimal(str(line['gross_amount'])) for line in lines)


# ---------------------------------------------------------------- AC-4 红冲

def test_reverse_uses_reversal_type_id():
    conn = build_conn()
    service, original = _posted_invoice(conn)

    result = service.reverse(original['id'], '客户退货')
    red = get_header(conn, result['red_invoice_id'])
    srv = type_identity(conn, 'SRV')

    assert result['red_invoice_no'].startswith('SRV-')
    assert red['document_type_id'] == srv['id']
    assert red['document_category'] == srv['document_role'] == 'invoice'
    assert red['direction'] == srv['direction'] == -1
    assert srv['reversal_type_id'] is None
    assert srv['is_default'] == 0
    # 红字单据不生成期次（R-INV-24），行金额全负
    assert get_schedules(conn, red['id']) == []
    assert all(Decimal(str(line['net_amount'])) < 0
               for line in get_lines(conn, red['id']))
    assert red['reversal_of_invoice_id'] == original['id']


def test_reverse_rejects_credit_memo():
    conn = build_conn()
    service, original = _posted_invoice(conn)
    credit = service.create_credit_from_invoice(
        {'source_invoice_id': original['id'], 'reason': '折让'})

    with pytest.raises(CustomerInvoiceError) as error:
        service.reverse(credit['id'], '二次红冲')
    _expect(error, 'INVOICE_REVERSE_ROLE_UNSUPPORTED')


def test_reverse_rejects_debit_memo():
    conn = build_conn()
    service = _service(conn)
    debit = service.create_manual(dict(
        BASE_HEADER, document_type_id=type_id(conn, 'SDN'),
        lines=[{'line_type_id': type_id(conn, 'INV_SERVICE'),
                'description': '补差', 'uom_id': 21, 'tax_code_id': 31,
                'tax_rate_percent': 6, 'billing_basis': 'amount',
                'net_amount': 10}]))

    assert get_header(conn, debit['id'])['document_category'] == 'debit_memo'
    assert get_header(conn, debit['id'])['direction'] == 1

    with pytest.raises(CustomerInvoiceError) as error:
        service.reverse(debit['id'], '借项不可红冲')
    _expect(error, 'INVOICE_REVERSE_ROLE_UNSUPPORTED')


def test_reverse_rejects_red_invoice_again():
    conn = build_conn()
    service, original = _posted_invoice(conn)
    red = service.reverse(original['id'], '客户退货')

    with pytest.raises(CustomerInvoiceError) as error:
        service.reverse(red['red_invoice_id'], '红字再红冲')
    _expect(error, 'INVOICE_REVERSE_ROLE_UNSUPPORTED')


# =====================================================================
# 销售发票行来源策略（S8 Wave D FR-8）
#
# 依据: docs/specs/s8-customer-invoice-wave-d/spec.md §8 AC-8.x
# =====================================================================

POLICY = {
    'invoice': ['shipment_line', 'order_line', 'plan',
                'service_confirmation', 'consignment_consumption_line',
                'manual'],
    'credit_memo': ['invoice_line', 'return_line', 'manual'],
    'debit_memo': ['manual', 'order_line_readonly'],
}


def _posted_invoice_id(conn):
    service = _service(conn)
    created = service.create_from_shipment(
        {'shipment_id': SHIPMENT_ID, 'invoice_date': INVOICE_DATE})
    service.submit(created['id'])
    service.post(created['id'])
    return service, created['id']


def _yaml_policy():
    from meta.core.yaml_loader import (
        get_meta_object,
        get_yaml_schema_dir,
        register_from_directory,
    )

    meta = get_meta_object('customer_invoice')
    if meta is None:
        register_from_directory(get_yaml_schema_dir())
        meta = get_meta_object('customer_invoice')
    return dict(meta.line_source_policy)


def test_yaml_declares_line_source_policy():
    """AC-8.1/8.2/8.3：策略由 YAML 单一事实源声明。"""
    assert _yaml_policy() == POLICY


# ---------------------------------------------------------------- 分类

def test_line_source_kind_priority():
    policy_line = {'original_invoice_line_id': 3, 'shipment_line_id': 81}
    return_line = {'source_doc_type': 'return_shipment',
                   'original_invoice_line_id': 5}
    plan_line = {'schedule_id': 7}
    service_line = {'source_doc_type': 'service_confirmation', 'schedule_id': 8}
    order_line = {'order_line_id': ORDER_LINE_DELIVERY}

    assert _line_source_kind(return_line, 'credit_memo') == 'return_line'
    assert _line_source_kind(policy_line, 'credit_memo') == 'invoice_line'
    assert _line_source_kind({'shipment_line_id': 81}, 'invoice') == \
        'shipment_line'
    assert _line_source_kind(service_line, 'invoice') == 'service_confirmation'
    assert _line_source_kind(plan_line, 'invoice') == 'plan'
    assert _line_source_kind(order_line, 'invoice') == 'order_line'
    assert _line_source_kind(order_line, 'debit_memo') == \
        'order_line_readonly'
    assert _line_source_kind({}, 'invoice') == 'manual'


# ---------------------------------------------------------------- 校验

def test_invoice_accepts_all_declared_sources():
    lines = [
        {'shipment_line_id': 81},
        {'order_line_id': ORDER_LINE_DELIVERY},
        {'schedule_id': 7},
        {'source_doc_type': 'service_confirmation', 'schedule_id': 8},
        {'source_doc_type': 'manual'},
    ]

    assert _check_line_source_policy('invoice', 1, lines, POLICY) is None


def test_credit_rejects_shipment_line():
    """AC-8.1：贷项行引用发货行 → INVOICE_LINE_SOURCE_POLICY_VIOLATION。"""
    with pytest.raises(CustomerInvoiceError) as error:
        _check_line_source_policy('credit_memo', -1,
                                  [{'shipment_line_id': 81}], POLICY)
    _expect(error, 'INVOICE_LINE_SOURCE_POLICY_VIOLATION')


def test_debit_accepts_order_line_readonly():
    """AC-8.2：借项行引用订单行（只读）与手工行均合法。"""
    assert _check_line_source_policy(
        'debit_memo', 1,
        [{'order_line_id': ORDER_LINE_DELIVERY}, {'source_doc_type': 'manual'}],
        POLICY) is None


def test_undeclared_role_fails_closed():
    """AC-8.3：策略已声明但缺少该角色 → 默认拒绝。"""
    with pytest.raises(CustomerInvoiceError) as error:
        _check_line_source_policy('cancellation', 1, [], POLICY)
    _expect(error, 'INVOICE_LINE_SOURCE_POLICY_VIOLATION')


def test_red_letter_mirror_lines_skip_user_policy():
    """红字镜像行（invoice/-1）由内核生成，不受用户行来源策略约束。"""
    assert _check_line_source_policy(
        'invoice', -1,
        [{'original_invoice_line_id': 5}], POLICY) is None


# ---------------------------------------------------------------- 链路

def test_credit_flow_rejects_shipment_source(monkeypatch):
    """创建链路：贷项行被注入发货行引用时拦截。"""
    conn = build_conn()
    service, source_id = _posted_invoice_id(conn)
    original = service._negate_line

    def inject(line, line_no, **kwargs):
        row = original(line, line_no, **kwargs)
        row['shipment_line_id'] = SHIP_LINE_ID
        row['original_invoice_line_id'] = None
        return row

    monkeypatch.setattr(service, '_negate_line', inject)
    with pytest.raises(CustomerInvoiceError) as error:
        service.create_credit_from_invoice(
            {'source_invoice_id': source_id, 'reason': '折让'})
    _expect(error, 'INVOICE_LINE_SOURCE_POLICY_VIOLATION')


def test_debit_flow_rejects_shipment_source():
    """创建链路：借项头角色为 debit_memo，注入发货行引用时拦截。"""
    conn = build_conn()
    service = _service(conn)
    debit = service.create_debit_memo({
        'invoice_date': INVOICE_DATE,
        'customer_account_id': CUSTOMER_ID,
        'currency_id': CURRENCY_ID,
        'org_id': ORG_ID,
        'payment_term_id': PAYMENT_TERM_ID,
        'lines': [{'description': '补差', 'uom_id': 21, 'tax_code_id': 31,
                   'qty': 1, 'unit_price': 10, 'tax_rate': 0.13}],
    })

    with pytest.raises(CustomerInvoiceError) as error:
        service._insert_lines(debit['id'], [{'shipment_line_id': SHIP_LINE_ID}])
    _expect(error, 'INVOICE_LINE_SOURCE_POLICY_VIOLATION')


# =====================================================================
# 销售发票接入平台统一逆向引擎（doc_effect.reversal）的声明与执行
#
# 覆盖 S8 Wave D T60-T63：
#   · 声明完整性：逆向原语 / 红字创建器 / 冲销档位均已注册；
#   · 执行：红冲副作用由编排器统一驱动（红票 posted、进度回滚、期次取消）；
#   · 幂等：状态已 reversed 时编排器 replay=True，不重复建红票；
#   · 错误映射：引擎错误码 → CustomerInvoiceError（rule 保留业务码）；
#   · 缺声明 fail-closed，且不产生任何红字副作用。
# =====================================================================

FACE_PRIMITIVES = (
    'invoice_billed_release',
    'invoice_schedule_cancel',
    'invoice_doc_flow_red_edge',
    'recompute_customer_billing_status',
)


# ---------------------------------------------------------------- 声明一致性

def test_declaration_registers_primitives_and_creator():
    assert reversal_orchestrator.supports('customer_invoice') is True
    for name in FACE_PRIMITIVES:
        assert get_primitive(name) is not None, name
    assert get_doc_creator('customer_invoice_red_letter') is not None
    assert 'customer_invoice_red_letter' in DOC_CREATORS


def test_declaration_profile_is_red_reverse():
    profile = reversal_profiles.get_profile('customer_invoice')
    assert profile['mode'] == reversal_profiles.MODE_RED_REVERSE
    assert profile['commitment'] == 'release_remaining'
    assert profile['reason_required'] is True


def test_only_forward_invoice_type_declares_reversal_target():
    """AC-10.5：补货 / 贷项 / 红字类型均不得配置 reversal_type_id。"""
    conn = build_conn()
    assert type_identity(conn, 'SINV')['reversal_type_id'] == type_id(conn, 'SRV')
    for code in ('SCR', 'SDN', 'SRV'):
        assert type_identity(conn, code)['reversal_type_id'] is None


def test_reverse_delegates_to_orchestrator(monkeypatch):
    """AC-10.1：红冲必须经 reversal_orchestrator.execute 执行。"""
    conn = build_conn()
    service, original = _posted_invoice(conn)
    calls = []
    real_execute = reversal_orchestrator.execute

    def _spy(ds, **kwargs):
        calls.append(kwargs)
        return real_execute(ds, **kwargs)

    monkeypatch.setattr(reversal_orchestrator, 'execute', _spy)

    result = service.reverse(original['id'], '客户退货')

    assert len(calls) == 1
    assert calls[0]['schema_id'] == 'customer_invoice'
    assert int(calls[0]['doc_id']) == int(original['id'])
    assert calls[0]['reason'] == '客户退货'
    assert calls[0]['params']['invoice_no'] == result['red_invoice_no']


# ---------------------------------------------------------------- 统一执行

def test_reverse_executes_declared_faces_and_projection():
    conn = build_conn()
    service, original = _posted_invoice(conn)

    result = service.reverse(original['id'], '客户退货')

    red = get_header(conn, result['red_invoice_id'])
    assert red['status'] == 'posted'
    assert red['direction'] == -1
    assert red['document_type_id'] == type_id(conn, 'SRV')
    assert red['reversal_of_invoice_id'] == original['id']
    assert get_header(conn, original['id'])['status'] == 'reversed'
    # 进度回滚（发货行 billed_qty 归零）+ 原期次取消 + 红票无期次
    assert shipment_billed(conn) == 0.0
    assert [row['status'] for row in get_schedules(conn, original['id'])] == [
        'cancelled', 'cancelled']
    assert get_schedules(conn, red['id']) == []


def test_engine_replay_does_not_create_second_red_invoice():
    conn = build_conn()
    ds = make_ds(conn)
    service = CustomerInvoiceService(ds)
    original = service.create_from_shipment(
        dict(BASE_HEADER, shipment_id=SHIPMENT_ID,
             lines=[{'shipment_line_id': SHIP_LINE_ID, 'qty': 40}]))
    service.submit(original['id'])
    service.post(original['id'])
    first = service.reverse(original['id'], '第一次红冲')

    outcome = reversal_orchestrator.execute(
        ds, schema_id='customer_invoice', doc_id=original['id'],
        reason='重复调用')

    assert outcome.replay is True
    assert outcome.to_state == 'reversed'
    assert int(outcome.doc_id) == int(original['id'])
    red = service._find_red_invoice(original['id'])
    assert int(red['id']) == int(first['red_invoice_id'])


# ---------------------------------------------------------------- 错误映射

def test_reverse_maps_engine_rule_to_service_error(monkeypatch):
    conn = build_conn()
    service, original = _posted_invoice(conn)

    def _raise(*args, **kwargs):
        raise ReversalError('REVERSAL_FAILED', '期次取消失败',
                            field_name='status',
                            rule='INVOICE_AMOUNT_MISMATCH')

    monkeypatch.setattr(reversal_orchestrator, 'execute', _raise)

    with pytest.raises(CustomerInvoiceError) as error:
        service.reverse(original['id'], '红冲')
    assert error.value.rule == 'INVOICE_AMOUNT_MISMATCH'
    assert error.value.field_name == 'status'


def test_reverse_fails_closed_without_declaration(monkeypatch):
    conn = build_conn()
    service, original = _posted_invoice(conn)
    monkeypatch.setattr(reversal_orchestrator, 'supports', lambda schema_id: False)

    with pytest.raises(CustomerInvoiceError) as error:
        service.reverse(original['id'], '红冲')

    assert error.value.rule == 'REVERSAL_NOT_DECLARED'
    # 未声明时不得产生任何红字副作用（也未消耗单号）
    assert service._find_red_invoice(original['id']) is None
    assert get_header(conn, original['id'])['status'] == 'posted'