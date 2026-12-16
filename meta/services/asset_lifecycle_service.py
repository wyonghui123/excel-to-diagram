"""资产设备生命周期服务（P0-8a）。

职责边界（唯一写入方）：
- ``equipment``：建卡（收货 / 领用转资产）、生命周期状态、位置投影、资本化与退役字段。
- ``equipment_installations``：安装使用期、投运结论。
- ``asset_financial_links``：设备 ↔ 外部财务资产映射的有效期。

设计约束（见 docs/specs/plan-asset-management-p0-implementation-2026-11-22.md §13.9）：
1. 单一事实：事实写在安装记录 / 收货 / 库存事务；``equipment`` 上的位置、成本、
   资本化、退役字段均为投影，只由本服务回写，YAML 已声明只读。
2. 元数据驱动：写库走 ``ds.insert / ds.update / ds.find``；状态与来源枚举从 YAML registry
   派生；阈值、时点、拆卡开关全部读 control_parameter，不在代码里写死。
3. 幂等键先于重试：收货卡 ``(source_receipt_line_id, card_seq)``、领用卡
   ``(source_inventory_txn_id, card_seq)`` 由数据库唯一索引兜底。
4. 同事务落库 + outbox 发事件；取号必须在事务外完成。
"""

from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Any, Dict, FrozenSet, Iterable, List, Optional, Tuple

from meta.core.event_names import (
    ASSET_CAPITALIZATION_REVERSED,
    ASSET_CAPITALIZED,
    ASSET_DISMANTLED,
    ASSET_IN_SERVICE,
    ASSET_INSTALLED,
    ASSET_REGISTERED,
    ASSET_RETIRED,
)
from meta.core.event_outbox import PublisherContract, enqueue_event
from meta.core.asset_errors import AssetLifecycleError
from meta.core.number_sequence_engine import NumberSequenceEngine
from meta.services.control_parameter_service import ControlParameterResolver
from meta.core.coercion import now_str
from meta.core.tenant_sql_guard import tenant_condition

logger = logging.getLogger(__name__)

ENTITY = 'equipment'
EQUIPMENT_TABLE = 'equipment'
#: 对象 id（枚举派生用）与物理表名分离，避免用表名查不到元对象
INSTALLATION_OBJECT = 'equipment_installation'
INSTALLATION_TABLE = 'equipment_installations'
FINANCIAL_LINK_TABLE = 'asset_financial_links'

#: 可在其下安装设备的位置类型（仓库/库位不参与安装，I4）
INSTALL_LOCATION_TYPES: Tuple[str, ...] = ('site', 'zone')

#: 设备号序列编码（种子见 equipment.yaml seeds.numbering）
EQUIPMENT_SEQ_CODE = 'EQUIPMENT_NO'

#: 收货单据在 document_serial_links 中的类型标识
RECEIPT_DOC_TYPES: Tuple[str, ...] = ('receipt',)
ISSUE_DOC_TYPES: Tuple[str, ...] = ('inventory_transaction', 'inventory_issue')

#: 参数编码
PARAM_CREATION_TIMING = 'asset.ledger.creation_timing'
PARAM_CAP_THRESHOLD = 'asset.capitalization.threshold'
PARAM_LOW_VALUE_THRESHOLD = 'asset.low_value.threshold'
PARAM_CURRENCY = 'asset.capitalization.currency'
PARAM_DATE_BASIS = 'asset.capitalization.date_basis'
PARAM_TOLERANCE_PCT = 'asset.cost.tolerance_pct'
PARAM_UNIT_CARD = 'asset.nonserial.unit_card'
PARAM_MAX_CARDS = 'asset.nonserial.max_cards'
PARAM_DEFAULT_ASSET_CLASS = 'asset.registration.default_asset_class'


def _to_date_str(value: Any) -> Optional[str]:
    """把日期/时间裁剪为 YYYY-MM-DD；空值返回 None。"""
    if value is None or value == '':
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value)
    return text[:10]


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(value).strip().lower() in ('1', 'true', 'yes', 'y', 'on')


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


class AssetLifecycleService:
    """设备台账建卡、安装投运、资本化、退役与 RTV 门禁。"""

    def __init__(self, data_source=None):
        self._ds = data_source
        self._params: Optional[ControlParameterResolver] = None
        self._enum_cache: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}

    # ------------------------------------------------------------------ 基础
    @property
    def ds(self):
        if self._ds is None:
            from meta.core.datasource import get_data_source
            from meta.core.db_path import get_meta_db_path
            self._ds = get_data_source('sqlite', database=get_meta_db_path())
        return self._ds

    @property
    def params(self) -> ControlParameterResolver:
        if self._params is None:
            self._params = ControlParameterResolver(self.ds)
        return self._params

    def _param(self, code: str, default: Any = None, *,
               org_id: Optional[Any] = None,
               item_group_id: Optional[Any] = None) -> Any:
        """读控制参数；定义缺失或未取值时回落到默认值。

        维度只放非空值：``ControlParameterResolver`` 的语义是「值行声明了某维度 ⇒
        调用方必须提供该维度」，用 ``None`` 占位会被判为不命中（不是通配），
        因此这里严格区分「维度未提供」与「维度为空」。
        """
        dims: Dict[str, Any] = {}
        if org_id is not None and str(org_id).strip() != '':
            dims['org_id'] = org_id
        if item_group_id is not None and str(item_group_id).strip() != '':
            dims['item_group_id'] = item_group_id
        try:
            value = self.params.resolve(code, dims)
        except Exception:  # noqa: BLE001 - 参数库不可用时不影响主流程
            logger.warning('资产参数解析失败：%s', code, exc_info=True)
            return default
        return default if value is None else value

    def _item_group_id(self, item_id: Any) -> Optional[Any]:
        """设备/物料 → 物料组（equipment 只有 item_id，item_group_id 需反查）。"""
        if item_id is None or str(item_id).strip() == '':
            return None
        rows = self.ds.query('SELECT item_group_id FROM items WHERE id = ?', [item_id])
        return rows[0].get('item_group_id') if rows else None

    # -------------------------------------------------------------- 元数据枚举
    def _enum_values(self, object_id: str, field_id: str) -> List[Dict[str, Any]]:
        """从 YAML registry 读取字段枚举（含 category），缓存到实例。"""
        key = (object_id, field_id)
        if key in self._enum_cache:
            return self._enum_cache[key]
        values: List[Dict[str, Any]] = []
        try:
            from meta import registry, get_meta_object
            from meta.core.yaml_loader import get_yaml_schema_dir, register_from_directory
            if not registry.list_objects():
                register_from_directory(get_yaml_schema_dir())
            obj = get_meta_object(object_id)
            field = obj.get_field(field_id) if obj is not None else None
            if field is not None and field.enum_values:
                values = list(field.enum_values)
        except Exception:  # noqa: BLE001 - registry 未就绪时退化为空集合
            logger.warning('读取枚举失败：%s.%s', object_id, field_id, exc_info=True)
        self._enum_cache[key] = values
        return values

    def _enum_set(self, object_id: str, field_id: str) -> FrozenSet[str]:
        return frozenset(str(v.get('value')) for v in self._enum_values(object_id, field_id))

    def _inactive_values(self, object_id: str, field_id: str) -> FrozenSet[str]:
        """终态派生：枚举 category == 'inactive'（与 work_order.status 同规）。"""
        return frozenset(
            str(v.get('value'))
            for v in self._enum_values(object_id, field_id)
            if v.get('category') == 'inactive'
        )

    def _initial_value(self, object_id: str, field_id: str) -> Optional[str]:
        for value in self._enum_values(object_id, field_id):
            if value.get('is_initial'):
                return str(value.get('value'))
        return None

    def _assert_enum(self, object_id: str, field_id: str, value: Any, what: str) -> str:
        text = str(value or '').strip()
        allowed = self._enum_set(object_id, field_id)
        if allowed and text not in allowed:
            raise AssetLifecycleError(
                'ASSET_STATE_INVALID',
                '{0} 取值 `{1}` 不在 {2}.{3} 声明枚举内'.format(what, text, object_id, field_id),
                {'allowed': sorted(allowed)},
            )
        return text

    def _transition(self, field_id: str, value: str) -> str:
        """状态迁移目标值必须是声明枚举成员（防拼写漂移）。"""
        return self._assert_enum(ENTITY, field_id, value, '设备状态')

    # ------------------------------------------------------------------ 事件
    def _emit(self, event_name: str, equipment_id: Any, payload: Dict[str, Any],
              dedupe_key: Optional[str] = None) -> Optional[str]:
        contract = PublisherContract(
            app_id='platform', name=event_name, entity=ENTITY, trigger='manual')
        body = dict(payload)
        body.setdefault('equipment_id', equipment_id)
        return enqueue_event(self.ds, contract, equipment_id, body, dedupe_key=dedupe_key)

    # ------------------------------------------------------------------ 取号
    def _load_sequence_config(self) -> Dict[str, Any]:
        rows = self.ds.find('number_sequences', {'code': EQUIPMENT_SEQ_CODE})
        if not rows:
            raise AssetLifecycleError(
                'ASSET_SEQUENCE_MISSING',
                '编号序列 {0} 未配置，请先执行资产种子迁移'.format(EQUIPMENT_SEQ_CODE),
            )
        row = rows[0]
        return {
            'code': row.get('code'),
            'name': row.get('name'),
            'pattern': row.get('pattern'),
            'date_field': row.get('date_field'),
            'start_value': row.get('start_value'),
            'on_exhaust': row.get('on_exhaust'),
            'scope_fields': row.get('scope_fields'),
        }

    def _allocate_equipment_nos(self, config: Dict[str, Any], count: int) -> List[str]:
        """事务外取号（引擎自开事务，禁止嵌套）。"""
        engine = NumberSequenceEngine(self.ds)
        date_field = config.get('date_field') or 'created_at'
        numbers: List[str] = []
        for _ in range(max(count, 0)):
            numbers.append(engine.allocate(config, date_values={date_field: datetime.now()}))
        return numbers

    # ------------------------------------------------------------------ 读取
    def _get_equipment(self, equipment_id: Any) -> Dict[str, Any]:
        rows = self.ds.find(EQUIPMENT_TABLE, {'id': equipment_id})
        if not rows:
            raise AssetLifecycleError('ASSET_NOT_FOUND', '设备不存在：{0}'.format(equipment_id))
        return rows[0]

    def _active_installation(self, equipment_id: Any) -> Optional[Dict[str, Any]]:
        rows = self.ds.query(
            'SELECT * FROM {0} WHERE equipment_id = ? AND dismantled_at IS NULL '
            'ORDER BY installed_at DESC, id DESC'.format(INSTALLATION_TABLE),
            [equipment_id],
        )
        return rows[0] if rows else None

    def _installations(self, equipment_id: Any) -> List[Dict[str, Any]]:
        """设备全部使用期（含已拆卸），供生命周期派生使用。"""
        return self.ds.query(
            'SELECT * FROM {0} WHERE equipment_id = ? '
            'ORDER BY installed_at DESC, id DESC'.format(INSTALLATION_TABLE),
            [equipment_id],
        )

    def _commissioned_installation(self, equipment_id: Any) -> Optional[Dict[str, Any]]:
        """最近一次有投运时间的安装记录（资本化前置证据）。"""
        rows = self.ds.query(
            'SELECT * FROM {0} WHERE equipment_id = ? AND commissioned_at IS NOT NULL '
            'ORDER BY commissioned_at DESC, id DESC LIMIT 1'.format(INSTALLATION_TABLE),
            [equipment_id],
        )
        return rows[0] if rows else None

    def _derive_lifecycle(self, equipment: Dict[str, Any], *,
                          scrap_hint: Optional[bool] = None) -> str:
        """按事实派生生命周期状态（唯一推导入口，A3/A4）。

        优先级：SCRAPPED / RETIRED > 在役 > 已安装 > 在库 > 草稿。
        - 退役/报废事实：``retired_at`` 非空；报废无独立列，由退役时锁定
          （``scrap_hint`` 优先，否则沿用已写入的 SCRAPPED 终态，避免降级为 RETIRED）。
        - 在役/已安装只看「当前 active 使用期」：已拆卸设备的投运历史不会把它拉回在用
          （决策 D1：拆卸在用设备 ⇒ IN_STOCK）。
        - 资本化是财务事实，不参与实物状态派生。
        """
        if equipment.get('retired_at'):
            if scrap_hint is True:
                return 'SCRAPPED'
            if scrap_hint is False:
                return 'RETIRED'
            return ('SCRAPPED' if str(equipment.get('lifecycle_status')) == 'SCRAPPED'
                    else 'RETIRED')

        installs = self._installations(equipment.get('id'))
        active = next((i for i in installs if i.get('dismantled_at') is None), None)
        if active and active.get('commissioned_at'):
            return 'IN_SERVICE'
        if active:
            return 'INSTALLED'
        if installs or equipment.get('source_receipt_line_id') \
                or equipment.get('source_inventory_txn_id'):
            return 'IN_STOCK'
        return 'DRAFT'

    def _line_serials(self, line_id: Any) -> List[Dict[str, Any]]:
        placeholders = ', '.join('?' for _ in RECEIPT_DOC_TYPES)
        dsl_clause, dsl_extra = tenant_condition(
            'document_serial_links', self.ds, column_prefix='dsl.')
        sn_clause, sn_extra = tenant_condition(
            'serial_numbers', self.ds, column_prefix='sn.')
        sql = (
            'SELECT dsl.serial_id AS serial_id, sn.serial_no AS serial_no '
            'FROM document_serial_links dsl '
            'LEFT JOIN serial_numbers sn ON sn.id = dsl.serial_id')
        if sn_clause:
            # LEFT JOIN 右表谓词必须落在 ON 上，否则会把未命中行整条过滤掉
            sql += ' AND ' + sn_clause
        sql += ' WHERE dsl.doc_type IN ({0}) AND dsl.line_id = ?'.format(
            placeholders)
        params: List[Any] = list(sn_extra) + list(RECEIPT_DOC_TYPES) + [line_id]
        if dsl_clause:
            sql += ' AND ' + dsl_clause
            params += dsl_extra
        return self.ds.query(sql, params)

    def _txn_serials(self, transaction_id: Any) -> List[Dict[str, Any]]:
        placeholders = ', '.join('?' for _ in ISSUE_DOC_TYPES)
        dsl_clause, dsl_extra = tenant_condition(
            'document_serial_links', self.ds, column_prefix='dsl.')
        sn_clause, sn_extra = tenant_condition(
            'serial_numbers', self.ds, column_prefix='sn.')
        sql = (
            'SELECT dsl.serial_id AS serial_id, sn.serial_no AS serial_no '
            'FROM document_serial_links dsl '
            'LEFT JOIN serial_numbers sn ON sn.id = dsl.serial_id')
        if sn_clause:
            sql += ' AND ' + sn_clause
        sql += ' WHERE dsl.doc_type IN ({0}) AND dsl.doc_id = ?'.format(
            placeholders)
        params: List[Any] = list(sn_extra) + list(ISSUE_DOC_TYPES) + [transaction_id]
        if dsl_clause:
            sql += ' AND ' + dsl_clause
            params += dsl_extra
        return self.ds.query(sql, params)

    def _resolve_cost(self, line: Dict[str, Any]) -> Tuple[float, str]:
        """成本来源（D7 的 P0 简化）：PO 行单价；币种取 PO 头，缺省参数币种。"""
        unit_price = 0.0
        currency = str(self._param(PARAM_CURRENCY, 'CNY') or 'CNY')
        order_line_id = line.get('order_line_id')
        if order_line_id:
            rows = self.ds.find('purchase_order_lines', {'id': order_line_id})
            if rows:
                unit_price = _as_float(rows[0].get('unit_price'))
        order_id = line.get('order_id')
        if order_id:
            pos = self.ds.find('purchase_orders', {'id': order_id})
            if pos:
                currency_id = pos[0].get('currency_id')
                if currency_id:
                    currencies = self.ds.find('currencies', {'id': currency_id})
                    if currencies and currencies[0].get('code'):
                        currency = str(currencies[0].get('code'))
        return unit_price, currency

    def _resolve_asset_class(self, override: Optional[str], *,
                             org_id: Optional[Any] = None,
                             item_group_id: Optional[Any] = None) -> str:
        candidate = override or self._param(
            PARAM_DEFAULT_ASSET_CLASS, None, org_id=org_id,
            item_group_id=item_group_id)
        if not candidate:
            raise AssetLifecycleError(
                'ASSET_STATE_INVALID',
                '资产类别未提供且参数 {0} 未配置'.format(PARAM_DEFAULT_ASSET_CLASS),
            )
        return self._assert_enum(ENTITY, 'asset_class', candidate, '设备类别')

    # ------------------------------------------------------------------ 建卡
    def _split_cards(self, qty: float, serials: List[Dict[str, Any]],
                     unit_card: bool, max_cards: int) -> List[Tuple[Optional[Any], Optional[str], float]]:
        """返回 [(serial_id, serial_no, quantity)]；序列件一序列一卡。"""
        if serials:
            return [(s.get('serial_id'), s.get('serial_no'), 1.0) for s in serials]
        if unit_card and qty == int(qty) and 0 < int(qty) <= max_cards:
            return [(None, None, 1.0) for _ in range(int(qty))]
        return [(None, None, qty)]

    def _judge_capitalization(self, cost: float, currency: str, *,
                              org_id: Optional[Any] = None,
                              item_group_id: Optional[Any] = None) -> Tuple[int, str]:
        """返回 (low_value_flag, capitalization_status)；阈值按 org/物料组维度解析。"""
        dims = {'org_id': org_id, 'item_group_id': item_group_id}
        cap_currency = str(self._param(PARAM_CURRENCY, 'CNY', **dims) or 'CNY')
        if currency and currency != cap_currency:
            # 币种与阈值口径不一致：不猜，挂待复核
            return 0, 'PENDING_REVIEW'
        cap_threshold = _as_float(self._param(PARAM_CAP_THRESHOLD, 5000, **dims), 5000)
        low_threshold = _as_float(self._param(PARAM_LOW_VALUE_THRESHOLD, 20000, **dims), 20000)
        if cost >= cap_threshold and cost < low_threshold:
            return 1, 'NOT_CAPITALIZED'
        return 0, 'NOT_CAPITALIZED'

    def _existing_card_seqs(self, source_column: str, source_id: Any) -> set:
        rows = self.ds.find(EQUIPMENT_TABLE, {source_column: source_id})
        return {int(r.get('card_seq') or 0) for r in rows}

    def _insert_card(self, *, equipment_no: str, org_id: Any, asset_class: str,
                     item: Optional[Dict[str, Any]], serial_id: Optional[Any],
                     serial_no: Optional[str], quantity: float, unit_cost: float,
                     currency: str, source_type: str, card_seq: int,
                     source_receipt_line_id: Optional[Any] = None,
                     source_inventory_txn_id: Optional[Any] = None,
                     supplier_party_id: Optional[Any] = None) -> int:
        cost = round(quantity * unit_cost, 4)
        low_value_flag, cap_status = self._judge_capitalization(
            cost, currency, org_id=org_id,
            item_group_id=self._item_group_id((item or {}).get('id')))
        name = (item or {}).get('name') or '设备-{0}'.format(equipment_no)
        if serial_no:
            name = '{0}（{1}）'.format(name, serial_no)
        now = now_str()
        # 只写 equipment 物理列（无 tenant_id / updated_at，审计由 aspect 虚拟列承载）
        payload: Dict[str, Any] = {
            'equipment_no': equipment_no,
            'name': name,
            'asset_class': asset_class,
            'lifecycle_status': self._initial_value(ENTITY, 'lifecycle_status') or 'DRAFT',
            'org_id': org_id,
            'item_id': (item or {}).get('id'),
            'serial_number_id': serial_id,
            'serial_no_text': serial_no,
            'source_type': source_type,
            'source_receipt_line_id': source_receipt_line_id,
            'source_inventory_txn_id': source_inventory_txn_id,
            'supplier_party_id': supplier_party_id,
            'quantity': quantity,
            'unit_cost': unit_cost,
            'acquisition_cost': cost,
            'currency': currency,
            'low_value_flag': low_value_flag,
            'capitalization_status': cap_status,
            'card_seq': card_seq,
            'created_at': now,
        }
        return int(self.ds.insert(EQUIPMENT_TABLE, payload))

    def _mark_asset_lines(self, asset_lines: Iterable[Dict[str, Any]], status: str) -> None:
        """回写收货行建卡水位（仅观测/重试信号，不是业务真源）。"""
        for line in asset_lines:
            self.ds.update('delivery_lines', line.get('id'),
                           {'asset_card_status': status})

    def create_from_receipt(self, receipt_id: Any, *, asset_class: Optional[str] = None,
                            actor: Optional[str] = None) -> Dict[str, Any]:
        """收货建卡：按 ASSET 行的收货数量/序列拆卡，幂等可重跑。"""
        headers = self.ds.find('deliveries', {'id': receipt_id})
        if not headers:
            raise AssetLifecycleError('ASSET_NOT_FOUND', '收货单不存在：{0}'.format(receipt_id))
        header = headers[0]
        org_id = header.get('inventory_org_id') or header.get('org_id')

        lines = self.ds.find('delivery_lines', {'delivery_id': receipt_id})
        asset_lines = [
            line for line in lines
            if str(line.get('charge_basis') or '').upper() == 'ASSET'
            and not line.get('reversal_of_line_id')
            and _as_float(line.get('posted_qty')) > 0
        ]
        if not asset_lines:
            return {'created': 0, 'existing': 0, 'equipment_ids': [],
                    'skipped': True, 'reason': 'NO_ASSET_LINES'}

        # A5 建卡时点门禁：非「收货建卡」时点则跳过，并回写水位
        timing = str(self._param(PARAM_CREATION_TIMING, 'receipt', org_id=org_id) or 'receipt')
        if timing != 'receipt':
            self._mark_asset_lines(asset_lines, 'SKIPPED')
            return {'created': 0, 'existing': 0, 'equipment_ids': [],
                    'skipped': True, 'reason': 'CREATION_TIMING_MISMATCH',
                    'creation_timing': timing}

        resolved_class = self._resolve_asset_class(asset_class, org_id=org_id)
        unit_card = _as_bool(self._param(PARAM_UNIT_CARD, False))
        max_cards = int(_as_float(self._param(PARAM_MAX_CARDS, 50), 50) or 50)

        plans: List[Dict[str, Any]] = []
        existing_total = 0
        for line in asset_lines:
            qty = _as_float(line.get('posted_qty'))
            serials = self._line_serials(line.get('id')) if line.get('item_id') else []
            cards = self._split_cards(qty, serials, unit_card, max_cards)
            done = self._existing_card_seqs('source_receipt_line_id', line.get('id'))
            existing_total += len(done)
            for offset, (serial_id, serial_no, card_qty) in enumerate(cards, start=1):
                if offset in done:
                    continue
                plans.append({'line': line, 'card_seq': offset, 'serial_id': serial_id,
                              'serial_no': serial_no, 'qty': card_qty})

        if not plans:
            self._mark_asset_lines(asset_lines, 'CREATED')
            return {'created': 0, 'existing': existing_total, 'equipment_ids': [],
                    'skipped': False, 'reason': 'ALREADY_REGISTERED'}

        config = self._load_sequence_config()
        numbers = self._allocate_equipment_nos(config, len(plans))

        created_ids: List[int] = []
        with self.ds.transaction():
            for plan, equipment_no in zip(plans, numbers):
                line = plan['line']
                item_rows = self.ds.find('items', {'id': line.get('item_id')}) if line.get('item_id') else []
                item = item_rows[0] if item_rows else None
                unit_cost, currency = self._resolve_cost(line)
                equipment_id = self._insert_card(
                    equipment_no=equipment_no,
                    org_id=org_id,
                    asset_class=resolved_class,
                    item=item,
                    serial_id=plan['serial_id'],
                    serial_no=plan['serial_no'],
                    quantity=plan['qty'],
                    unit_cost=unit_cost,
                    currency=currency,
                    source_type='RECEIPT',
                    card_seq=plan['card_seq'],
                    source_receipt_line_id=line.get('id'),
                )
                created_ids.append(equipment_id)
                self._emit(
                    ASSET_REGISTERED, equipment_id,
                    {'equipment_no': equipment_no, 'source_type': 'RECEIPT',
                     'source_receipt_line_id': line.get('id'), 'card_seq': plan['card_seq']},
                    dedupe_key='asset.registered:receipt_line:{0}:{1}'.format(
                        line.get('id'), plan['card_seq']),
                )

        self._mark_asset_lines(asset_lines, 'CREATED')
        return {'created': len(created_ids), 'existing': existing_total,
                'equipment_ids': created_ids, 'skipped': False, 'reason': None}

    def create_from_inventory_issue(self, transaction_id: Any, *,
                                    asset_class: Optional[str] = None,
                                    actor: Optional[str] = None) -> Dict[str, Any]:
        """领用转资产建卡（ISSUE_TO_ASSET 出库事务）；必须已扣减库存。"""
        txns = self.ds.find('inventory_transactions', {'id': transaction_id})
        if not txns:
            raise AssetLifecycleError('ASSET_NOT_FOUND', '库存事务不存在：{0}'.format(transaction_id))
        txn = txns[0]
        if str(txn.get('direction') or '').lower() != 'out':
            raise AssetLifecycleError('ASSET_STATE_INVALID', '仅出库事务可转资产')

        # 事务类型表是历史字典表（无 YAML 声明），跨域只读统一走 raw SQL
        type_rows = self.ds.query(
            'SELECT code FROM inventory_transaction_types WHERE id = ?',
            [txn.get('transaction_type_id')])
        type_code = str((type_rows[0] if type_rows else {}).get('code') or '')
        if type_code != 'ISSUE_TO_ASSET':
            raise AssetLifecycleError(
                'ASSET_STATE_INVALID',
                '库存事务类型必须为 ISSUE_TO_ASSET，实际 {0}'.format(type_code or '未知'),
            )

        qty = _as_float(txn.get('qty'))
        if qty <= 0:
            raise AssetLifecycleError('ASSET_STATE_INVALID', '库存事务数量必须大于 0')

        # A5 建卡时点门禁：收货时点下领用路径拒绝（卡已在收货侧建立）
        org_id = txn.get('org_id')
        timing = str(self._param(PARAM_CREATION_TIMING, 'receipt', org_id=org_id) or 'receipt')
        if timing == 'receipt':
            raise AssetLifecycleError(
                'CREATION_TIMING_MISMATCH',
                '建卡时点为 receipt，领用路径不应建卡（设备卡已在收货时点建立）',
                {'creation_timing': timing})
        if timing != 'inventory_issue':
            return {'created': 0, 'existing': 0, 'equipment_ids': [],
                    'skipped': True, 'reason': 'CREATION_TIMING_MISMATCH',
                    'creation_timing': timing}

        resolved_class = self._resolve_asset_class(asset_class, org_id=org_id)
        unit_card = _as_bool(self._param(PARAM_UNIT_CARD, False))
        max_cards = int(_as_float(self._param(PARAM_MAX_CARDS, 50), 50) or 50)
        serials = self._txn_serials(transaction_id)
        cards = self._split_cards(qty, serials, unit_card, max_cards)

        done = self._existing_card_seqs('source_inventory_txn_id', transaction_id)
        pending = [(offset, card) for offset, card in enumerate(cards, start=1) if offset not in done]
        if not pending:
            return {'created': 0, 'existing': len(done), 'equipment_ids': [],
                    'skipped': False, 'reason': 'ALREADY_REGISTERED'}

        item_rows = self.ds.find('items', {'id': txn.get('item_id')}) if txn.get('item_id') else []
        item = item_rows[0] if item_rows else None
        currency = str(self._param(PARAM_CURRENCY, 'CNY') or 'CNY')
        config = self._load_sequence_config()
        numbers = self._allocate_equipment_nos(config, len(pending))

        created_ids: List[int] = []
        with self.ds.transaction():
            for (card_seq, (serial_id, serial_no, card_qty)), equipment_no in zip(pending, numbers):
                equipment_id = self._insert_card(
                    equipment_no=equipment_no,
                    org_id=txn.get('org_id'),
                    asset_class=resolved_class,
                    item=item,
                    serial_id=serial_id,
                    serial_no=serial_no,
                    quantity=card_qty,
                    unit_cost=0.0,
                    currency=currency,
                    source_type='INVENTORY_ISSUE',
                    card_seq=card_seq,
                    source_inventory_txn_id=transaction_id,
                )
                created_ids.append(equipment_id)
                self._emit(
                    ASSET_REGISTERED, equipment_id,
                    {'equipment_no': equipment_no, 'source_type': 'INVENTORY_ISSUE',
                     'source_inventory_txn_id': transaction_id, 'card_seq': card_seq},
                    dedupe_key='asset.registered:issue:{0}:{1}'.format(transaction_id, card_seq),
                )

        return {'created': len(created_ids), 'existing': len(done),
                'equipment_ids': created_ids, 'skipped': False, 'reason': None}

    # --------------------------------------------------------------- 安装拆卸
    def install(self, equipment_id: Any, location_id: Any, *,
                installed_at: Optional[Any] = None, installed_by: Optional[str] = None,
                work_order_id: Optional[Any] = None, source_type: str = 'MANUAL',
                reason_code: Optional[str] = None,
                actor: Optional[str] = None) -> Dict[str, Any]:
        """安装：关闭旧使用期 + 插入新使用期 + 回写位置投影。"""
        equipment = self._get_equipment(equipment_id)
        retired = self._inactive_values(ENTITY, 'lifecycle_status')
        if str(equipment.get('lifecycle_status')) in retired:
            raise AssetLifecycleError(
                'ASSET_STATE_INVALID',
                '设备已退役/报废，不能安装：{0}'.format(equipment.get('equipment_no')),
                {'lifecycle_status': equipment.get('lifecycle_status')},
            )

        locations = self.ds.find('locations', {'id': location_id})
        if not locations:
            raise AssetLifecycleError('ASSET_LOCATION_INVALID', '位置不存在：{0}'.format(location_id))
        location = locations[0]
        if str(location.get('location_type') or '') not in INSTALL_LOCATION_TYPES:
            raise AssetLifecycleError(
                'ASSET_LOCATION_INVALID',
                '位置类型 {0} 不允许安装设备（仅 {1}）'.format(
                    location.get('location_type'), '/'.join(INSTALL_LOCATION_TYPES)),
            )
        if not _as_bool(location.get('serials_allowed')):
            raise AssetLifecycleError(
                'ASSET_LOCATION_INVALID',
                '位置 {0} 未开启设备挂载（serials_allowed=false）'.format(location.get('name')),
            )

        source_type = self._assert_enum(INSTALLATION_OBJECT, 'source_type', source_type, '安装来源')
        equipped_at = installed_at or now_str()
        active = self._active_installation(equipment_id)
        if active and str(active.get('location_id')) == str(location_id):
            return {'idempotent': True, 'installation_id': active.get('id'),
                    'equipment_id': equipment_id, 'location_id': location_id}

        with self.ds.transaction():
            if active:
                self.ds.update(INSTALLATION_TABLE, active.get('id'),
                               {'dismantled_at': equipped_at,
                                'dismantled_by': installed_by,
                                'reason_code': reason_code})
            installation_id = self.ds.insert(INSTALLATION_TABLE, {
                'equipment_id': equipment_id,
                'location_id': location_id,
                'installed_at': equipped_at,
                'installed_by': installed_by,
                'work_order_id': work_order_id,
                'source_type': source_type,
                'reason_code': reason_code,
                'created_at': now_str(),
            })
            derived = self._derive_lifecycle(equipment)
            self.ds.update(EQUIPMENT_TABLE, equipment_id, {
                'location_id': location_id,
                'lifecycle_status': self._transition('lifecycle_status', derived),
            })
            self._emit(
                ASSET_INSTALLED, equipment_id,
                {'equipment_no': equipment.get('equipment_no'), 'location_id': location_id,
                 'installation_id': installation_id, 'installed_at': equipped_at},
                dedupe_key='asset.installed:{0}:{1}:{2}'.format(
                    equipment_id, location_id, equipped_at),
            )
        return {'idempotent': False, 'installation_id': installation_id,
                'equipment_id': equipment_id, 'location_id': location_id}

    def dismantle(self, equipment_id: Any, *, dismantled_at: Optional[Any] = None,
                  dismantled_by: Optional[str] = None, reason_code: Optional[str] = None,
                  actor: Optional[str] = None) -> Dict[str, Any]:
        """拆卸：结束使用期，清空位置投影。无 active 使用期时幂等返回。"""
        equipment = self._get_equipment(equipment_id)
        active = self._active_installation(equipment_id)
        if not active:
            return {'idempotent': True, 'equipment_id': equipment_id}

        finished_at = dismantled_at or now_str()
        with self.ds.transaction():
            self.ds.update(INSTALLATION_TABLE, active.get('id'), {
                'dismantled_at': finished_at,
                'dismantled_by': dismantled_by,
                'reason_code': reason_code,
            })
            derived = self._derive_lifecycle(equipment)
            self.ds.update(EQUIPMENT_TABLE, equipment_id, {
                'location_id': None,
                'lifecycle_status': self._transition('lifecycle_status', derived),
            })
            self._emit(
                ASSET_DISMANTLED, equipment_id,
                {'equipment_no': equipment.get('equipment_no'),
                 'installation_id': active.get('id'), 'dismantled_at': finished_at},
                dedupe_key='asset.dismantled:{0}:{1}'.format(equipment_id, finished_at),
            )
        return {'idempotent': False, 'equipment_id': equipment_id,
                'installation_id': active.get('id')}

    # ------------------------------------------------------------------ 投运
    def commission(self, equipment_id: Any, *, commissioned_at: Optional[Any] = None,
                   commissioned_by: Optional[str] = None, commission_result: str = 'PASS',
                   commission_note: Optional[str] = None,
                   actor: Optional[str] = None) -> Dict[str, Any]:
        """投运：结论落安装记录（事实），并回写设备投运日期投影。"""
        equipment = self._get_equipment(equipment_id)
        active = self._active_installation(equipment_id)
        if not active:
            raise AssetLifecycleError(
                'ASSET_STATE_INVALID', '设备无有效安装记录，不能投运：{0}'.format(equipment_id))

        result = str(commission_result or '').strip().upper()
        allowed = {str(v.get('value')) for v in self._enum_values(INSTALLATION_OBJECT, 'commission_result')}
        if allowed and result not in allowed:
            raise AssetLifecycleError(
                'ASSET_STATE_INVALID', '投运结论 `{0}` 不在声明枚举内'.format(result),
                {'allowed': sorted(allowed)})
        fail_set = frozenset(
            str(v.get('value')) for v in self._enum_values(INSTALLATION_OBJECT, 'commission_result')
            if v.get('category') == 'fail')
        if result in fail_set:
            raise AssetLifecycleError('ASSET_COMMISSION_FAILED', '投运结论为不通过，禁止投运')

        if str(equipment.get('lifecycle_status')) == 'IN_SERVICE':
            return {'idempotent': True, 'equipment_id': equipment_id,
                    'installation_id': active.get('id')}

        happened_at = commissioned_at or now_str()
        with self.ds.transaction():
            self.ds.update(INSTALLATION_TABLE, active.get('id'), {
                'commissioned_at': happened_at,
                'commission_result': result,
                'commission_note': commission_note,
            })
            derived = self._derive_lifecycle(equipment)
            self.ds.update(EQUIPMENT_TABLE, equipment_id, {
                'lifecycle_status': self._transition('lifecycle_status', derived),
                'commission_date': _to_date_str(happened_at),
            })
            self._emit(
                ASSET_IN_SERVICE, equipment_id,
                {'equipment_no': equipment.get('equipment_no'),
                 'installation_id': active.get('id'), 'commissioned_at': happened_at,
                 'commission_result': result},
                dedupe_key='asset.in_service:{0}:{1}'.format(equipment_id, happened_at),
            )
        return {'idempotent': False, 'equipment_id': equipment_id,
                'installation_id': active.get('id'), 'commission_result': result}

    # ---------------------------------------------------------------- 资本化
    def capitalize(self, equipment_id: Any, *, capitalized_cost: Optional[float] = None,
                   capitalization_date: Optional[Any] = None,
                   external_system: Optional[str] = None,
                   external_asset_id: Optional[str] = None,
                   legal_entity_org_id: Optional[Any] = None,
                   link_type: str = 'REFERENCE', approved_by: Optional[str] = None,
                   actor: Optional[str] = None) -> Dict[str, Any]:
        """资本化：只写状态/金额/日期 + 可选财务关联；不做折旧凭证。"""
        equipment = self._get_equipment(equipment_id)
        status = str(equipment.get('capitalization_status') or '')
        if status == 'CAPITALIZED':
            return {'idempotent': True, 'equipment_id': equipment_id,
                    'capitalization_status': status}
        if status == 'REVERSED':
            raise AssetLifecycleError('ASSET_STATE_INVALID', '资本化已冲销，需重新建卡或人工处理')
        if _as_bool(equipment.get('low_value_flag')):
            raise AssetLifecycleError('ASSET_LOW_VALUE', '低值资产不资本化')

        # A6 资本化前置：必须已投运，且投运结论为 pass/conditional
        commission = self._commissioned_installation(equipment_id)
        if not commission:
            raise AssetLifecycleError(
                'ASSET_NOT_COMMISSIONED',
                '设备未投运，不能资本化：{0}'.format(equipment.get('equipment_no')))
        commission_result = str(commission.get('commission_result') or '')
        categories = {str(v.get('value')): v.get('category')
                      for v in self._enum_values(INSTALLATION_OBJECT, 'commission_result')}
        if commission_result not in ('PASS', 'CONDITIONAL') or \
                categories.get(commission_result) not in ('pass', 'conditional'):
            raise AssetLifecycleError(
                'ASSET_COMMISSION_FAILED',
                '投运结论 `{0}` 不满足资本化条件'.format(commission_result or '未验收'),
                {'commission_result': commission_result})

        cap_dims = {'org_id': equipment.get('org_id'),
                    'item_group_id': self._item_group_id(equipment.get('item_id'))}
        cost = _as_float(capitalized_cost if capitalized_cost is not None
                         else equipment.get('acquisition_cost'))
        cap_threshold = _as_float(
            self._param(PARAM_CAP_THRESHOLD, 5000, **cap_dims), 5000)
        if cost < cap_threshold:
            raise AssetLifecycleError(
                'ASSET_BELOW_THRESHOLD',
                '资本化金额 {0} 低于阈值 {1}'.format(cost, cap_threshold))

        date_basis = str(self._param(PARAM_DATE_BASIS, 'commissioning') or 'commissioning')
        resolved_date = _to_date_str(capitalization_date) or self._basis_date(
            equipment, date_basis)
        if not resolved_date:
            raise AssetLifecycleError(
                'ASSET_STATE_INVALID',
                '资本化日期基准 {0} 无可用日期（设备未投运/未安装？）'.format(date_basis))

        acquisition_cost = _as_float(equipment.get('acquisition_cost'))
        tolerance = _as_float(self._param(PARAM_TOLERANCE_PCT, 0, **cap_dims), 0)
        target_status = self._transition('capitalization_status', 'CAPITALIZED')
        if acquisition_cost > 0 and tolerance >= 0:
            variance = abs(cost - acquisition_cost) / acquisition_cost * 100
            if tolerance and variance > tolerance and not approved_by:
                target_status = self._transition('capitalization_status', 'PENDING_REVIEW')

        link_id = None
        with self.ds.transaction():
            self.ds.update(EQUIPMENT_TABLE, equipment_id, {
                'capitalization_status': target_status,
                'capitalized_cost': cost,
                'capitalization_date': resolved_date,
            })
            if external_system and external_asset_id:
                if legal_entity_org_id is None:
                    raise AssetLifecycleError(
                        'ASSET_STATE_INVALID', '建立财务关联必须提供 legal_entity_org_id')
                link_id = self.ds.insert(FINANCIAL_LINK_TABLE, {
                    'org_id': equipment.get('org_id'),
                    'equipment_id': equipment_id,
                    'legal_entity_org_id': legal_entity_org_id,
                    'external_system': external_system,
                    'external_asset_id': external_asset_id,
                    'link_type': link_type,
                    'sync_enabled': 0,
                    'valid_from': resolved_date,
                    'created_at': now_str(),
                    'updated_at': now_str(),
                })
            self._emit(
                ASSET_CAPITALIZED, equipment_id,
                {'equipment_no': equipment.get('equipment_no'),
                 'capitalization_status': target_status, 'capitalized_cost': cost,
                 'capitalization_date': resolved_date, 'financial_link_id': link_id},
                dedupe_key='asset.capitalized:{0}:{1}'.format(equipment_id, resolved_date),
            )
        return {'idempotent': False, 'equipment_id': equipment_id,
                'capitalization_status': target_status, 'capitalized_cost': cost,
                'capitalization_date': resolved_date, 'financial_link_id': link_id}

    def _basis_date(self, equipment: Dict[str, Any], basis: str) -> Optional[str]:
        """日期基准的唯一事实来源：commissioning/acceptance 取安装记录，receipt 取建档日。"""
        if basis in ('commissioning', 'acceptance'):
            active = self._active_installation(equipment.get('id'))
            if active and active.get('commissioned_at'):
                return _to_date_str(active.get('commissioned_at'))
            # 已拆卸设备：取最近一次有投运时间的安装记录
            rows = self.ds.query(
                'SELECT commissioned_at FROM {0} WHERE equipment_id = ? '
                'AND commissioned_at IS NOT NULL ORDER BY commissioned_at DESC LIMIT 1'
                .format(INSTALLATION_TABLE), [equipment.get('id')])
            if rows:
                return _to_date_str(rows[0].get('commissioned_at'))
            return None
        if basis == 'receipt':
            return _to_date_str(equipment.get('created_at'))
        return _to_date_str(equipment.get('created_at'))

    def reverse_capitalization(self, equipment_id: Any, *, reason: Optional[str] = None,
                               actor: Optional[str] = None) -> Dict[str, Any]:
        """资本化冲销：CAPITALIZED → REVERSED，并收口有效财务关联。"""
        equipment = self._get_equipment(equipment_id)
        if str(equipment.get('capitalization_status') or '') != 'CAPITALIZED':
            raise AssetLifecycleError(
                'ASSET_STATE_INVALID',
                '仅已资本化设备可冲销，当前 {0}'.format(equipment.get('capitalization_status')))
        today = date.today().isoformat()
        with self.ds.transaction():
            self.ds.update(EQUIPMENT_TABLE, equipment_id, {
                'capitalization_status': self._transition('capitalization_status', 'REVERSED'),
            })
            open_links = self.ds.query(
                'SELECT id FROM {0} WHERE equipment_id = ? AND valid_to IS NULL'
                .format(FINANCIAL_LINK_TABLE), [equipment_id])
            for link in open_links:
                self.ds.update(FINANCIAL_LINK_TABLE, link.get('id'),
                               {'valid_to': today})
            self._emit(
                ASSET_CAPITALIZATION_REVERSED, equipment_id,
                {'equipment_no': equipment.get('equipment_no'), 'reason': reason,
                 'valid_to': today},
                dedupe_key='asset.capitalization_reversed:{0}:{1}'.format(equipment_id, today),
            )
        return {'equipment_id': equipment_id, 'capitalization_status': 'REVERSED'}

    # ------------------------------------------------------------------ 退役
    def retire(self, equipment_id: Any, *, retired_at: Optional[Any] = None,
               retirement_reason: Optional[str] = None,
               retirement_ref: Optional[str] = None, scrapped: bool = False,
               actor: Optional[str] = None) -> Dict[str, Any]:
        """退役/报废：阻断项先行校验，成功后收口财务关联。"""
        equipment = self._get_equipment(equipment_id)
        retired_values = self._inactive_values(ENTITY, 'lifecycle_status')
        if str(equipment.get('lifecycle_status')) in retired_values:
            return {'idempotent': True, 'equipment_id': equipment_id,
                    'lifecycle_status': equipment.get('lifecycle_status')}

        blockers = self.retire_blockers(equipment_id)
        if blockers:
            raise AssetLifecycleError(
                'ASSET_RETIRE_BLOCKED', '设备存在未清事项，不能退役', {'blockers': blockers})

        happened_at = retired_at or now_str()
        retired_equipment = dict(equipment)
        retired_equipment['retired_at'] = happened_at
        target = self._transition(
            'lifecycle_status',
            self._derive_lifecycle(retired_equipment, scrap_hint=scrapped))
        today = _to_date_str(happened_at) or date.today().isoformat()
        with self.ds.transaction():
            self.ds.update(EQUIPMENT_TABLE, equipment_id, {
                'lifecycle_status': target,
                'retired_at': happened_at,
                'retirement_date': today,
                'retirement_reason': retirement_reason,
                'retirement_ref': retirement_ref,
            })
            open_links = self.ds.query(
                'SELECT id FROM {0} WHERE equipment_id = ? AND valid_to IS NULL'
                .format(FINANCIAL_LINK_TABLE), [equipment_id])
            for link in open_links:
                self.ds.update(FINANCIAL_LINK_TABLE, link.get('id'),
                               {'valid_to': today})
            self._emit(
                ASSET_RETIRED, equipment_id,
                {'equipment_no': equipment.get('equipment_no'),
                 'lifecycle_status': target, 'retired_at': happened_at,
                 'retirement_reason': retirement_reason},
                dedupe_key='asset.retired:{0}'.format(equipment_id),
            )

        # 退役后运行状态收口为 OFFLINE（operational_status 只由状态服务写）
        try:
            from meta.services.equipment_status_service import (
                EquipmentStatusService,
            )
            EquipmentStatusService(self.ds).recompute(equipment_id)
        except Exception:  # noqa: BLE001 - 状态收口失败不阻断退役
            logger.warning('退役后运行状态重算失败：%s', equipment_id,
                           exc_info=True)

        return {'idempotent': False, 'equipment_id': equipment_id,
                'lifecycle_status': target, 'retired_at': happened_at}

    # ------------------------------------------------------------- RTV / 阻断
    def _location_label(self, location_id: Any) -> str:
        """安装位置展示名：``name`` 优先，缺行时回退 id。"""
        if location_id is None or str(location_id).strip() == '':
            return '未知位置'
        rows = self.ds.find('locations', {'id': location_id})
        if rows:
            name = rows[0].get('name') or rows[0].get('code')
            if name:
                return str(name)
        return str(location_id)

    def retire_blockers(self, equipment_id: Any) -> List[str]:
        """退役阻断项：active 安装 / 未关闭工单 / 未关闭案件。"""
        blockers: List[str] = []
        active = self._active_installation(equipment_id)
        if active:
            # G4 验收：阻断提示必须给出安装位置与安装时间
            blockers.append('设备仍处于安装使用期（位置 {0}，安装于 {1}），请先拆卸'.format(
                self._location_label(active.get('location_id')),
                active.get('installed_at') or '未知时间'))

        wo_inactive = self._inactive_values('work_order', 'status')
        open_orders = self._count_open_work_orders(equipment_id, wo_inactive)
        if open_orders:
            blockers.append('存在 {0} 张未关闭工单'.format(open_orders))

        case_inactive = self._inactive_values('case', 'status')
        open_cases = self._count_open_cases(equipment_id, case_inactive)
        if open_cases:
            blockers.append('存在 {0} 个未关闭案件'.format(open_cases))
        return blockers

    def _count_open_work_orders(self, equipment_id: Any, inactive: FrozenSet[str]) -> int:
        sql = ('SELECT COUNT(DISTINCT wo.id) AS cnt FROM work_orders wo '
               'LEFT JOIN work_order_equipments woe ON woe.work_order_id = wo.id')
        wo_clause, wo_extra = tenant_condition(
            'work_orders', self.ds, column_prefix='wo.')
        woe_clause, woe_extra = tenant_condition(
            'work_order_equipments', self.ds, column_prefix='woe.')
        if woe_clause:
            sql += ' AND ' + woe_clause
        sql += ' WHERE (wo.equipment_id = ? OR woe.equipment_id = ?)'
        params: List[Any] = list(woe_extra) + [equipment_id, equipment_id]
        if inactive:
            sql += ' AND wo.status NOT IN ({0})'.format(', '.join('?' for _ in inactive))
            params.extend(sorted(inactive))
        if wo_clause:
            sql += ' AND ' + wo_clause
            params += wo_extra
        rows = self.ds.query(sql, params)
        return int(_as_float(rows[0].get('cnt')) if rows else 0)

    def _count_open_cases(self, equipment_id: Any, inactive: FrozenSet[str]) -> int:
        sql = ('SELECT COUNT(*) AS cnt FROM cases '
               'WHERE source_object_type = ? AND source_object_id = ?')
        params: List[Any] = ['equipment', equipment_id]
        if inactive:
            sql += ' AND status NOT IN ({0})'.format(', '.join('?' for _ in inactive))
            params.extend(sorted(inactive))
        rows = self.ds.query(sql, params)
        return int(_as_float(rows[0].get('cnt')) if rows else 0)

    def rtv_blockers(self, equipment_id: Any) -> List[str]:
        """退货(RTV)拦截项：已资本化 / active 安装 / 未关闭工单 / 未关闭案件。"""
        equipment = self._get_equipment(equipment_id)
        blockers: List[str] = []
        if str(equipment.get('capitalization_status') or '') == 'CAPITALIZED':
            blockers.append('设备已资本化，须先冲销或退役')
        if self._active_installation(equipment_id):
            blockers.append('设备仍处于安装使用期，请先拆卸')

        wo_inactive = self._inactive_values('work_order', 'status')
        open_orders = self._count_open_work_orders(equipment_id, wo_inactive)
        if open_orders:
            blockers.append('存在 {0} 张未关闭工单'.format(open_orders))
        case_inactive = self._inactive_values('case', 'status')
        open_cases = self._count_open_cases(equipment_id, case_inactive)
        if open_cases:
            blockers.append('存在 {0} 个未关闭案件'.format(open_cases))
        return blockers

    def assert_rtv_allowed(self, equipment_id: Any) -> None:
        blockers = self.rtv_blockers(equipment_id)
        if blockers:
            raise AssetLifecycleError(
                'ASSET_RTV_BLOCKED', '设备不满足退货条件', {'blockers': blockers})


__all__ = ['AssetLifecycleError', 'AssetLifecycleService']
