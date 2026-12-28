# -*- coding: utf-8 -*-
"""G4 工程 BOM 消费方：工程变更单服务（Engineering Change Management, ECM）

依据:
  docs/specs/spec-project-g4-engineering-bom-2026-11-03.md
    §5 对象模型 / §6 核心流程与关键规则 / §9 迁移 / §11 验收
  §13 Q1–Q5 决策（表头不落结构 id、P1 单 target、不接 workflow、审批 + apply 分离）

【本文件守什么】
  EC-1 diff_structures：按 component_item_id + substitute_group_code + operation_seq
        对账工程 BOM 与生产 BOM，实时计算不落表；同键多行 → ambiguous，不自动决定。
  EC-2 create_change：5 条创建校验 + P1「同一变更单 target_structure_id 必须相同」
        + 创建时 revision 快照（供 apply 防并发改版）。
  EC-3 状态机：draft → in_review → approved → applied；rejected / cancelled 终态。
        权限与前置校验在服务层强制，不依赖通用 BO 状态机。
  EC-4 apply：不新建结构版本、不改 item_structures.revision；modify = 关旧 + 从来源
        工程行复制插新；add = 复制插新；remove = 只关旧。整段显式事务，失败回滚。
        applied 重复调用幂等返回。
  EC-5 where_used：只读 where-used 影响预览（受影响父项结构 + 在途工单），不写任何表。
  EC-6 所有动作写 change_events 审计（操作人 / 时间 / 前后状态），fail-open 不阻断业务。

事务边界:
  本服务自行开事务（`with self.ds.transaction()`）；调用方再包一层也无害（嵌套空转）。
"""
import hashlib
import json
import logging
import os
from collections import deque
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Tuple

from meta.core.line_reader import load_lines
from meta.core.transition_service import TransitionConflict, TransitionService
from meta.core.guard_support import is_blank as _blank
from meta.core.coercion import as_float, as_text, now_str
from meta.core.sql_predicates import in_clause
from meta.core.tenant_sql_guard import apply_tenant_scope
from meta.services.item_structure_effectivity_resolver import (
    EffectivityError,
    EffectivityResolver,
    normalize_context,
)

logger = logging.getLogger(__name__)

HEADER_TABLE = 'engineering_changes'
LINE_TABLE = 'engineering_change_lines'

STATUS_DRAFT = 'draft'
STATUS_IN_REVIEW = 'in_review'
STATUS_APPROVED = 'approved'
STATUS_APPLIED = 'applied'
STATUS_REJECTED = 'rejected'
STATUS_CANCELLED = 'cancelled'
STATUSES = (STATUS_DRAFT, STATUS_IN_REVIEW, STATUS_APPROVED, STATUS_APPLIED,
            STATUS_REJECTED, STATUS_CANCELLED)

# §6.5 能力位（v1.7）默认值：权威来源是 engineering_change.yaml 的
# change_type.enum_values[*].capabilities / allowed_line_types；这里的字面量
# 仅在 registry / YAML 不可用时兜底，避免元数据加载失败导致校验被绕过。
DEFAULT_CHANGE_TYPE_META: Dict[str, Dict[str, Any]] = {
    'new': {'allowed_line_types': ('add',),
            'capabilities': {'revision_control': False,
                             'redline_enabled': False,
                             'audit_required': True}},
    'revise': {'allowed_line_types': ('add', 'modify', 'remove'),
               'capabilities': {'revision_control': True,
                                'redline_enabled': True,
                                'audit_required': True}},
    'obsolete': {'allowed_line_types': ('remove',),
                 'capabilities': {'revision_control': False,
                                  'redline_enabled': False,
                                  'audit_required': True}},
}
LINE_TYPES = ('add', 'modify', 'remove')

USAGE_PRODUCTION = 'production'
USAGE_ENGINEERING = 'engineering'

IN_FLIGHT_EXCLUDED_STATUSES = ('Closed', 'Cancelled')

# P2-1 到期自动应用：系统身份与批量上限单点定义（API / CLI 只引用）
SYSTEM_ACTOR = 'system:auto-apply'
DEFAULT_DUE_LIMIT = 200

# 审计 action 单点定义（change_events.payload.action）
EVENT_APPLY = 'apply'
EVENT_AUTO_APPLY_FAILED = 'auto_apply_failed'
EVENT_AUTO_APPLY_TOGGLE = 'auto_apply_toggle'

# P2-2 影响预览分段：key / 标签 / 顺序单点注册表（前端按响应渲染，禁止硬编码段名）
IMPACT_SOURCES = (
    {'key': 'parent_structures', 'label': '父项结构', 'order': 1},
    {'key': 'work_orders', 'label': '在途工单', 'order': 2},
    {'key': 'purchase_order_lines', 'label': '未结采购行', 'order': 3},
    {'key': 'work_definition_requirements', 'label': '备件需求', 'order': 4},
    {'key': 'inventory_balances', 'label': '库存余额', 'order': 5},
)
# 状态过滤值必须存在于目标对象 YAML 枚举（契约测试保证）
IMPACT_OPEN_LINE_STATUS = 'open'
IMPACT_EXCLUDED_ORDER_STATUSES = ('closed', 'cancelled')
IMPACT_ACTIVE_DEFINITION_STATUS = 'active'


def _impact_payload(segments: Dict[str, List[Dict[str, Any]]],
                   truncated: Optional[Dict[str, bool]] = None
                   ) -> Dict[str, Dict[str, Any]]:
    """按注册表组装 impacts 映射；段名 / 顺序 / 中文标签只来自 IMPACT_SOURCES。"""
    truncated = truncated or {}
    return {
        src['key']: {
            'key': src['key'],
            'label': src['label'],
            'order': src['order'],
            'items': segments.get(src['key']) or [],
            'count': len(segments.get(src['key']) or []),
            'truncated': bool(truncated.get(src['key'])),
        }
        for src in IMPACT_SOURCES
    }

# diff 判定「修改」的比较字段
DIFF_COMPARE_FIELDS = ('qty_per', 'fixed_qty', 'valid_to', 'optional_flag')

# 多层对账（mode=multi）扩展比较字段（FR-D2-02 / §9.3.2）
DIFF_MULTI_COMPARE_FIELDS = DIFF_COMPARE_FIELDS + (
    'valid_from', 'uom_code', 'component_revision', 'phantom_flag',
    'operation_seq', 'substitute_group_code',
)
DIFF_MODES = ('single', 'multi')
DIFF_HARD_MAX_DEPTH = 10
DIFF_HARD_MAX_LIMIT = 20000
DIFF_DEFAULT_MAX_DEPTH = 5
DIFF_DEFAULT_LIMIT = 5000

# 职责分离（AC-G4-21）：默认开启；配置 ENFORCE_SOD=0 可放宽。
ENFORCE_SOD = os.environ.get('ENGINEERING_CHANGE_ENFORCE_SOD', '1').strip().lower() \
    not in ('0', 'false', 'off', 'no')

# 明细可增删改的状态（AC-G4-19）
LINE_EDITABLE_STATUSES = (STATUS_DRAFT, STATUS_IN_REVIEW)


class EngineeringChangeError(Exception):
    """工程变更领域错误（API 层按 rule 映射 HTTP 状态码）。"""

    def __init__(self, message: str, rule: str,
                 field_name: Optional[str] = None,
                 details: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.message = message
        self.rule = rule
        self.field_name = field_name
        self.details = details or {}

    def to_dict(self) -> Dict[str, Any]:
        return {'rule': self.rule, 'field_name': self.field_name,
                'message': self.message, 'details': self.details}


def _text(value: Any) -> str:
    return as_text(value, strip=True)


def _date_text(value: Any) -> str:
    """统一成 YYYY-MM-DD；空值返回 ''。"""
    if value is None or value == '':
        return ''
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value).strip()[:10]


def _parse_day(value: Any) -> date:
    text = _date_text(value)
    if not text:
        raise EngineeringChangeError('生效日不能为空', 'EC_EFFECTIVE_DATE_INVALID',
                                     'effective_date')
    try:
        return datetime.strptime(text, '%Y-%m-%d').date()
    except ValueError:
        raise EngineeringChangeError(
            f'生效日格式非法（需 YYYY-MM-DD）: {value}', 'EC_EFFECTIVE_DATE_INVALID',
            'effective_date')


def _match_key(component_item_id: Any, substitute_group_code: Any,
               operation_seq: Any) -> str:
    return '%s|%s|%s' % (_text(component_item_id), _text(substitute_group_code),
                         _text(operation_seq))


def _key_of(line: Dict[str, Any]) -> Tuple[str, str, str]:
    return (_text(line.get('component_item_id')),
            _text(line.get('substitute_group_code')),
            _text(line.get('operation_seq')))


def _normalize(value: Any) -> Any:
    """diff 比较归一：None / '' / 0 的表示差异不产生假阳。"""
    if value is None or value == '':
        return None
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        return float(value)
    return str(value).strip()


def _truthy(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ('1', 'true', 'yes', 'y')
    return bool(value)


def _effectivity_to_change_error(exc: EffectivityError) -> EngineeringChangeError:
    return EngineeringChangeError(
        str(exc), exc.code or 'EFF_CONTEXT_INVALID',
        field_name=exc.field_name or None,
        details=dict(exc.details or {}))


def _parse_diff_int(value: Any, default: int, param: str,
                    hard_limit: int, rule: str) -> int:
    if value is None or value == '':
        return default
    if isinstance(value, bool):
        raise EngineeringChangeError(
            f'{param} 非法: {value!r}', 'EC_DIFF_PARAM_INVALID', param)
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise EngineeringChangeError(
            f'{param} 必须是整数: {value!r}', 'EC_DIFF_PARAM_INVALID', param)
    if number <= 0:
        raise EngineeringChangeError(
            f'{param} 必须大于 0: {number}', 'EC_DIFF_PARAM_INVALID', param)
    if number > hard_limit:
        raise EngineeringChangeError(
            f'{param} 超过硬上限 {hard_limit}: {number}', rule, param,
            details={param: number, 'hard_limit': hard_limit})
    return number


def _prev_day(day: date) -> str:
    return (day - timedelta(days=1)).isoformat()


def _date_or_none(value: Any) -> Optional[date]:
    text = _date_text(value)
    if not text:
        return None
    try:
        return datetime.strptime(text, '%Y-%m-%d').date()
    except ValueError:
        return None


def _intervals_overlap(a_start: Optional[date], a_end: Optional[date],
                       b_start: Optional[date], b_end: Optional[date]) -> bool:
    """区间重叠判定（AC-G4-15 / e4）。

    a 为既有行 `[valid_from, valid_to]`（valid_to 空 = +∞），
    b 为新行 `[effective_date, new_valid_to)`（new_valid_to 空 = +∞）。
    端点相等不算重叠：只要一端的起点 >= 另一端的终点即视为不相交。
    """
    if a_end is not None and b_start is not None and b_start >= a_end:
        return False
    if b_end is not None and a_start is not None and a_start >= b_end:
        return False
    return True


def _sod_enforced() -> bool:
    return ENFORCE_SOD


class EngineeringChangeService:
    """工程变更单服务。所有写方法自行开事务。"""

    def __init__(self, data_source):
        self.ds = data_source
        self._change_type_meta_cache: Optional[Dict[str, Dict[str, Any]]] = None

    # ------------------------------------------------------------------
    # §6.5 能力位（v1.7）：从 YAML 元数据读取，缺省时回落默认值
    # ------------------------------------------------------------------
    def _change_type_meta(self) -> Dict[str, Dict[str, Any]]:
        """读取 change_type 的 ``allowed_line_types / capabilities``。

        权威来源为 ``engineering_change.yaml`` 的 change_type 枚举值；YAML 缺项
        或 registry 不可用时按 ``DEFAULT_CHANGE_TYPE_META`` 兜底。结果按实例缓存。
        """
        if self._change_type_meta_cache is not None:
            return self._change_type_meta_cache
        meta: Dict[str, Dict[str, Any]] = {}
        try:
            from meta import get_meta_object, registry
            from meta.core.yaml_loader import (get_yaml_schema_dir,
                                               register_from_directory)
            if not registry.list_objects():
                register_from_directory(get_yaml_schema_dir())
            obj = get_meta_object('engineering_change')
            field = obj.get_field('change_type') if obj is not None else None
            for item in (field.enum_values or []) if field is not None else []:
                value = _text(item.get('value'))
                if not value:
                    continue
                allowed = item.get('allowed_line_types')
                caps = item.get('capabilities')
                meta[value] = {
                    'allowed_line_types': (
                        tuple(_text(t).lower() for t in allowed)
                        if isinstance(allowed, (list, tuple)) else None),
                    'capabilities': dict(caps) if isinstance(caps, dict) else {},
                }
        except Exception:  # noqa: BLE001 - 元数据未就绪时回落默认值
            logger.warning('读取 change_type 能力位失败，回落默认值', exc_info=True)
            meta = {}

        for value, default in DEFAULT_CHANGE_TYPE_META.items():
            entry = meta.setdefault(value, {'allowed_line_types': None,
                                            'capabilities': {}})
            if entry.get('allowed_line_types') is None:
                entry['allowed_line_types'] = default['allowed_line_types']
            merged = dict(default['capabilities'])
            merged.update(entry.get('capabilities') or {})
            entry['capabilities'] = merged

        self._change_type_meta_cache = meta
        return meta

    def _change_type_entry(self, change_type: Any) -> Dict[str, Any]:
        meta = self._change_type_meta()
        value = _text(change_type)
        if value not in meta:
            raise EngineeringChangeError(
                f'变更类型非法: {change_type}（允许 {"/".join(meta)}）',
                'EC_CHANGE_TYPE_INVALID', 'change_type')
        return meta[value]

    def _change_type_allowed_line_types(self, change_type: Any
                                        ) -> Optional[Tuple[str, ...]]:
        allowed = self._change_type_entry(change_type).get('allowed_line_types')
        return tuple(allowed) if allowed is not None else None

    def change_type_capabilities(self, change_type: Any) -> Dict[str, Any]:
        """返回 change_type 的能力位（§6.5）；未知类型抛 EC_CHANGE_TYPE_INVALID。"""
        return dict(self._change_type_entry(change_type).get('capabilities') or {})

    # ==================================================================
    # 事务 / 基础查询
    # ==================================================================
    @contextmanager
    def _transaction(self):
        tx = getattr(self.ds, 'transaction', None)
        if tx is None:
            yield
            return
        with tx():
            yield

    def _fetch_one(self, sql: str, params: Iterable[Any] = ()) -> Optional[Dict]:
        rows = self.ds.query(sql, list(params))
        return rows[0] if rows else None

    def _fetch_all(self, sql: str, params: Iterable[Any] = ()) -> List[Dict]:
        return self.ds.query(sql, list(params))

    def _insert(self, table: str, row: Dict[str, Any]) -> int:
        from meta.core.tenancy import TENANT_SCOPED_TABLES
        from meta.core.tenant_sql_guard import has_tenant_column

        values = dict(row)
        if (table in TENANT_SCOPED_TABLES and 'tenant_id' not in values
                and has_tenant_column(self.ds, table)):
            from meta.core.tenant_context import current_tenant_id

            values['tenant_id'] = current_tenant_id()
        columns = list(values.keys())
        sql = 'INSERT INTO %s (%s) VALUES (%s)' % (
            table, ', '.join(columns), ', '.join('?' * len(columns)))
        cursor = self.ds.execute(sql, [values[c] for c in columns])
        return int(getattr(cursor, 'lastrowid', 0) or 0)

    def _load_structure(self, structure_id: Any, usage: Optional[str] = None,
                        required: bool = True) -> Optional[Dict]:
        if _blank(structure_id):
            if required:
                raise EngineeringChangeError('结构 id 不能为空',
                                             'EC_STRUCTURE_NOT_FOUND')
            return None
        row = self._fetch_one(*apply_tenant_scope('SELECT id, item_id, usage, alternative_no, revision, status, '
            'valid_from, valid_to, base_qty FROM item_structures WHERE id = ?', [structure_id], 'item_structures', data_source=self.ds))
        if not row:
            if required:
                raise EngineeringChangeError(
                    f'结构不存在: {structure_id}', 'EC_STRUCTURE_NOT_FOUND',
                    details={'structure_id': structure_id})
            return None
        if usage and _text(row.get('usage')) != usage:
            raise EngineeringChangeError(
                f'结构 {structure_id} 用途为 {row.get("usage")}，期望 {usage}',
                'EC_STRUCTURE_USAGE_INVALID',
                details={'structure_id': structure_id,
                         'actual_usage': row.get('usage'),
                         'expected_usage': usage})
        return row

    def _load_structure_line(self, line_id: Any, structure_id: Any,
                             rule: str, required: bool = True) -> Optional[Dict]:
        if _blank(line_id) or _blank(structure_id):
            if required:
                raise EngineeringChangeError(
                    '结构行 id / 所属结构不能为空', rule,
                    details={'structure_line_id': line_id,
                             'structure_id': structure_id})
            return None
        row = self._fetch_one(*apply_tenant_scope('SELECT * FROM item_structure_lines WHERE id = ? AND structure_id = ?', [line_id, structure_id], 'item_structure_lines', data_source=self.ds))
        if not row:
            if required:
                raise EngineeringChangeError(
                    f'结构行 {line_id} 不属于结构 {structure_id}', rule,
                    details={'structure_line_id': line_id,
                             'structure_id': structure_id})
            return None
        return row

    def _load_change(self, change_id: Any) -> Dict:
        row = self._fetch_one(*apply_tenant_scope('SELECT * FROM %s WHERE id = ?' % HEADER_TABLE, [change_id], HEADER_TABLE, data_source=self.ds))
        if not row:
            raise EngineeringChangeError(
                f'工程变更单不存在: {change_id}', 'EC_NOT_FOUND',
                details={'change_id': change_id})
        return row

    def _load_lines(self, change_id: Any) -> List[Dict]:
        return load_lines(self.ds, 'engineering_change', change_id,
                          order_by='line_no')

    # ==================================================================
    # 审计（change_events；fail-open）
    # ==================================================================
    def _audit(self, change_id: Any, action: str, actor: Optional[str],
               old_status: Optional[str], new_status: Optional[str],
               note: Optional[str] = None) -> None:
        try:
            payload = {
                'actor': actor,
                'action': action,
                'note': note,
                'old_status': old_status,
                'new_status': new_status,
            }
            # P1-a 统一发布入口：不直插 change_events
            from meta.services.change_notification_service import (
                ChangeEventRequest, ChangeNotificationService,
            )
            ChangeNotificationService(self.ds).publish_event(ChangeEventRequest(
                object_type='engineering_change',
                object_id=int(change_id),
                event_type='state_changed',
                old_data={'status': old_status},
                new_data={'status': new_status},
                payload=payload,
                changed_fields=['status'],
                force=True,
            ))
        except Exception as e:  # 事件底座不可用时审计不阻断业务
            logger.warning('[engineering_change] 写入 change_event 失败: %s', e)

    # ==================================================================
    # EC-1 diff_structures（只读，不落表）
    # ==================================================================
    def diff_structures(self, source_structure_id: Any,
                        target_structure_id: Any,
                        as_of: Optional[Any] = None,
                        mode: Any = 'single',
                        max_depth: Any = DIFF_DEFAULT_MAX_DEPTH,
                        limit: Any = DIFF_DEFAULT_LIMIT,
                        effectivity_context: Optional[Dict[str, Any]] = None
                        ) -> Dict[str, Any]:
        """对账工程 BOM（source）与生产 BOM（target），返回差异行。

        · 默认 `mode=single`：输出与既有单层 diff 完全一致（FR-D2-01 兼容性）。
        · `mode=multi`：递归 walker 按「组件链 + 同级序号」路径匹配多层结构；
          新增字段仅在 multi 输出（§9.3.2 / IF-002）。
        · 行生效判定统一走 `EffectivityResolver`（日期闸门 + 非日期区间）。
        · 差异实时计算，不写任何表。
        """
        mode_text = _text(mode).lower() or 'single'
        if mode_text not in DIFF_MODES:
            raise EngineeringChangeError(
                f'mode 非法: {mode}（允许 single/multi）',
                'EC_DIFF_MODE_INVALID', 'mode')
        if mode_text == 'multi':
            return self._diff_structures_multi(
                source_structure_id, target_structure_id, as_of=as_of,
                max_depth=max_depth, limit=limit,
                effectivity_context=effectivity_context)
        return self._diff_structures_single(
            source_structure_id, target_structure_id, as_of=as_of,
            effectivity_context=effectivity_context)

    def _effective_structure_lines(self, resolver: EffectivityResolver,
                                   structure_id: Any,
                                   context: Dict[str, Any]) -> List[Dict]:
        raw = resolver.fetch_structure_lines(structure_id)
        try:
            evaluated = resolver.evaluate_lines(
                raw, context, check_ambiguity=False)
        except EffectivityError as exc:
            raise _effectivity_to_change_error(exc)
        included = evaluated.get('evaluated') or {}
        return [row for row in raw
                if (included.get(row.get('id')) or {}).get('included')]

    def _diff_structures_single(self, source_structure_id: Any,
                                target_structure_id: Any,
                                as_of: Optional[Any] = None,
                                effectivity_context: Optional[Dict[str, Any]] = None
                                ) -> Dict[str, Any]:
        as_of_text = _date_text(as_of) or date.today().isoformat()
        try:
            context = normalize_context(effectivity_context, as_of_text)
        except EffectivityError as exc:
            raise _effectivity_to_change_error(exc)
        resolver = EffectivityResolver(self.ds)
        source = self._load_structure(source_structure_id, USAGE_ENGINEERING)
        target = self._load_structure(target_structure_id, USAGE_PRODUCTION)
        for label, struct in (('来源工程结构', source), ('目标生产结构', target)):
            if _text(struct.get('status')) != 'active':
                raise EngineeringChangeError(
                    f'{label} {struct.get("id")} 非 active（当前 {struct.get("status")}）',
                    'EC_STRUCTURE_INACTIVE',
                    details={'structure_id': struct.get('id'),
                             'status': struct.get('status')})

        source_lines = self._effective_structure_lines(
            resolver, source['id'], context)
        target_lines = self._effective_structure_lines(
            resolver, target['id'], context)

        source_by_key: Dict[Tuple[str, str, str], List[Dict]] = {}
        target_by_key: Dict[Tuple[str, str, str], List[Dict]] = {}
        for row in source_lines:
            source_by_key.setdefault(_key_of(row), []).append(row)
        for row in target_lines:
            target_by_key.setdefault(_key_of(row), []).append(row)

        rows: List[Dict[str, Any]] = []
        ambiguous: List[Dict[str, Any]] = []
        for key in sorted(set(source_by_key) | set(target_by_key)):
            src_group = source_by_key.get(key, [])
            tgt_group = target_by_key.get(key, [])
            if len(src_group) > 1 or len(tgt_group) > 1:
                ambiguous.append({
                    'match_key': _match_key(*key),
                    'component_item_id': src_group[0].get('component_item_id')
                    if src_group else tgt_group[0].get('component_item_id'),
                    'source_line_ids': [r.get('id') for r in src_group],
                    'target_line_ids': [r.get('id') for r in tgt_group],
                    'message': '同一匹配键在单侧出现多行，需人工确认',
                })
                continue

            src = src_group[0] if src_group else None
            tgt = tgt_group[0] if tgt_group else None
            if src and not tgt:
                rows.append(self._diff_row('add', key, src, tgt,
                                           source, target))
            elif tgt and not src:
                rows.append(self._diff_row('remove', key, src, tgt,
                                           source, target))
            elif src and tgt and self._has_diff(src, tgt):
                rows.append(self._diff_row('modify', key, src, tgt,
                                           source, target))

        rows.sort(key=lambda r: (r['_sort_line_no'], r['match_key']))
        for row in rows:
            row.pop('_sort_line_no', None)

        summary = {'add': 0, 'modify': 0, 'remove': 0}
        for row in rows:
            summary[row['line_type']] += 1
        return {
            'source_structure_id': source['id'],
            'target_structure_id': target['id'],
            'source_revision': source.get('revision'),
            'target_revision': target.get('revision'),
            'as_of': context['as_of'],
            'rows': rows,
            'ambiguous': ambiguous,
            'summary': summary,
        }

    def _diff_structures_multi(self, source_structure_id: Any,
                               target_structure_id: Any,
                               as_of: Optional[Any] = None,
                               max_depth: Any = DIFF_DEFAULT_MAX_DEPTH,
                               limit: Any = DIFF_DEFAULT_LIMIT,
                               effectivity_context: Optional[Dict[str, Any]] = None
                               ) -> Dict[str, Any]:
        max_depth = _parse_diff_int(
            max_depth, DIFF_DEFAULT_MAX_DEPTH, 'max_depth',
            DIFF_HARD_MAX_DEPTH, 'EC_DIFF_DEPTH_EXCEEDED')
        limit = _parse_diff_int(
            limit, DIFF_DEFAULT_LIMIT, 'limit',
            DIFF_HARD_MAX_LIMIT, 'EC_DIFF_LIMIT_EXCEEDED')
        as_of_text = _date_text(as_of) or date.today().isoformat()
        try:
            context = normalize_context(effectivity_context, as_of_text)
        except EffectivityError as exc:
            raise _effectivity_to_change_error(exc)
        resolver = EffectivityResolver(self.ds)
        source_root = self._load_structure(source_structure_id, USAGE_ENGINEERING)
        target_root = self._load_structure(target_structure_id, USAGE_PRODUCTION)
        for label, struct in (('来源工程结构', source_root),
                              ('目标生产结构', target_root)):
            if _text(struct.get('status')) != 'active':
                raise EngineeringChangeError(
                    f'{label} {struct.get("id")} 非 active（当前 {struct.get("status")}）',
                    'EC_STRUCTURE_INACTIVE',
                    details={'structure_id': struct.get('id'),
                             'status': struct.get('status')})

        effective_cache: Dict[Any, List[Dict]] = {}
        uom_cache: Dict[Any, Optional[str]] = {}
        uom_supported = [True]
        rows: List[Dict[str, Any]] = []
        ambiguous: List[Dict[str, Any]] = []
        warnings: List[Dict[str, Any]] = []
        state = {'visited': 0, 'truncated': False}
        queue: deque = deque()
        queue.append({
            'depth': 1,
            'parent_path': '',
            'source': source_root,
            'target': target_root,
        })

        def effective_lines(structure_id: Any) -> List[Dict]:
            if structure_id is None:
                return []
            if structure_id not in effective_cache:
                effective_cache[structure_id] = self._effective_structure_lines(
                    resolver, structure_id, context)
            return effective_cache[structure_id]

        def prefetch_uoms(component_ids: Iterable[Any]) -> None:
            if not uom_supported[0]:
                return
            wanted: List[Any] = []
            for cid in component_ids:
                if cid is None or _text(cid) == '':
                    continue
                if cid not in uom_cache and cid not in wanted:
                    wanted.append(cid)
            if not wanted:
                return
            try:
                sql = 'SELECT id, base_uom FROM items WHERE ' + in_clause('id', wanted)
                sql, params = apply_tenant_scope(
                    sql, list(wanted), 'items', data_source=self.ds)
                for item in self.ds.query(sql, params) or []:
                    uom_cache[item.get('id')] = _text(item.get('base_uom')) or None
            except Exception as exc:  # noqa: BLE001 - 旧库/桩库无 base_uom → 不可解析
                logger.debug('[engineering_change] 读取物料 base_uom 失败: %s', exc)
                uom_supported[0] = False
            for cid in wanted:
                uom_cache.setdefault(cid, None)

        def child_structure(component_item_id: Any,
                            usage: str) -> Optional[Dict[str, Any]]:
            if component_item_id is None or _text(component_item_id) == '':
                return None
            try:
                return resolver.find_active_structure(
                    component_item_id, usage, 1, context['as_of'])
            except EffectivityError as exc:
                raise _effectivity_to_change_error(exc)

        def build_entries(lines: List[Dict], parent_path: str,
                          depth: int) -> List[Dict[str, Any]]:
            entries: List[Dict[str, Any]] = []
            for index, line in enumerate(lines):
                component = _text(line.get('component_item_id'))
                path = (f'{parent_path}/{component}[{index}]'
                        if parent_path else f'{component}[{index}]')
                entries.append({'path': path, 'depth': depth, 'line': line})
            return entries

        def ensure_unique_paths(entries: List[Dict[str, Any]],
                                side: str) -> None:
            grouped: Dict[str, List[Dict[str, Any]]] = {}
            for entry in entries:
                grouped.setdefault(entry['path'], []).append(entry)
            duplicates = {path: group for path, group in grouped.items()
                          if len(group) > 1}
            if not duplicates:
                return
            candidates: List[Dict[str, Any]] = []
            for path in sorted(duplicates):
                for entry in duplicates[path]:
                    line = entry['line']
                    candidates.append({
                        'side': side,
                        'path': path,
                        'line_id': line.get('id'),
                        'line_no': line.get('line_no'),
                        'component_item_id': line.get('component_item_id'),
                    })
            raise EngineeringChangeError(
                f'同一路径出现多行: {", ".join(sorted(duplicates))}',
                'EC_DIFF_PATH_AMBIGUOUS',
                details={'paths': sorted(duplicates),
                         'candidates': candidates})

        def add_warning(code: str, message: str, **extra: Any) -> Dict[str, Any]:
            item = {'code': code, 'rule': code, 'message': message}
            item.update(extra)
            warnings.append(item)
            return item

        def attach_warning(row: Optional[Dict[str, Any]],
                           warning: Dict[str, Any]) -> None:
            if row is not None:
                row.setdefault('warnings', []).append(warning)

        def compare_pair(src_e: Dict[str, Any], tgt_e: Dict[str, Any]
                         ) -> Tuple[List[str], List[str]]:
            src_line = src_e['line']
            tgt_line = tgt_e['line']
            changed: List[str] = []
            not_applicable: List[str] = []
            for field in DIFF_MULTI_COMPARE_FIELDS:
                if field == 'component_revision':
                    not_applicable.append(field)
                    continue
                if field == 'uom_code':
                    src_uom = uom_cache.get(src_line.get('component_item_id'))
                    tgt_uom = uom_cache.get(tgt_line.get('component_item_id'))
                    if src_uom is None or tgt_uom is None:
                        not_applicable.append(field)
                    elif _normalize(src_uom) != _normalize(tgt_uom):
                        changed.append(field)
                    continue
                if _normalize(src_line.get(field)) != _normalize(tgt_line.get(field)):
                    changed.append(field)
            return changed, not_applicable

        def not_applicable_of(line: Dict[str, Any]) -> List[str]:
            result: List[str] = []
            if uom_cache.get(line.get('component_item_id')) is None:
                result.append('uom_code')
            result.append('component_revision')
            return result

        def make_row(line_type: str, change_kind: str,
                     src_e: Optional[Dict[str, Any]],
                     tgt_e: Optional[Dict[str, Any]],
                     src_struct: Optional[Dict[str, Any]],
                     tgt_struct: Optional[Dict[str, Any]],
                     changed: List[str], not_applicable: List[str],
                     path: Optional[str] = None) -> Dict[str, Any]:
            src_line = src_e['line'] if src_e else None
            tgt_line = tgt_e['line'] if tgt_e else None
            key = _key_of(src_line or tgt_line)
            row = self._diff_row(
                line_type, key, src_line, tgt_line,
                {'id': src_struct.get('id') if src_struct else None},
                {'id': tgt_struct.get('id') if tgt_struct else None})
            entry = src_e or tgt_e
            row['path'] = path or entry['path']
            row['depth'] = entry['depth']
            row['change_kind'] = change_kind
            row['changed_fields'] = list(changed)
            row['not_applicable_fields'] = list(not_applicable)
            row['old_uom_code'] = (
                uom_cache.get(tgt_line.get('component_item_id')) if tgt_line else None)
            row['new_uom_code'] = (
                uom_cache.get(src_line.get('component_item_id')) if src_line else None)
            row['warnings'] = []
            rows.append(row)
            return row

        def schedule_pair_children(src_e: Dict[str, Any], tgt_e: Dict[str, Any],
                                   pair_path: str, depth: int,
                                   src_struct: Dict[str, Any],
                                   tgt_struct: Dict[str, Any],
                                   row: Optional[Dict[str, Any]]) -> None:
            if depth >= max_depth:
                return
            src_line = src_e['line']
            tgt_line = tgt_e['line']
            component = src_line.get('component_item_id')
            src_child = child_structure(component, USAGE_ENGINEERING)
            tgt_child = child_structure(tgt_line.get('component_item_id'),
                                        USAGE_PRODUCTION)
            phantom = _truthy(src_line.get('phantom_flag')) or _truthy(
                tgt_line.get('phantom_flag'))
            if phantom:
                if not src_child or not tgt_child:
                    missing = []
                    if not src_child:
                        missing.append('engineering')
                    if not tgt_child:
                        missing.append('production')
                    warning = add_warning(
                        'item_structure_phantom_without_structure',
                        f'虚拟件 {component} 无生效子结构，作为叶子节点',
                        path=pair_path, depth=depth,
                        component_item_id=component,
                        source_line_id=src_line.get('id'),
                        target_line_id=tgt_line.get('id'),
                        missing_sides=missing)
                    attach_warning(row, warning)
                    return
                queue.append({
                    'depth': depth + 1,
                    'parent_path': pair_path,
                    'source': src_child,
                    'target': tgt_child,
                })
                return
            if src_child and tgt_child:
                queue.append({
                    'depth': depth + 1,
                    'parent_path': pair_path,
                    'source': src_child,
                    'target': tgt_child,
                })
                return
            if src_child or tgt_child:
                missing_side = 'production' if src_child else 'engineering'
                warning = add_warning(
                    'EC_DIFF_CHILD_STRUCTURE_MISSING',
                    f'子装配 {component} 在 {missing_side} 侧无生效子结构，作为叶子节点',
                    path=pair_path, depth=depth,
                    component_item_id=component,
                    source_line_id=src_line.get('id'),
                    target_line_id=tgt_line.get('id'),
                    missing_sides=[missing_side])
                attach_warning(row, warning)

        def schedule_single_side_children(entry: Dict[str, Any], side: str,
                                          row: Optional[Dict[str, Any]]) -> None:
            depth = entry['depth']
            if depth >= max_depth:
                return
            line = entry['line']
            usage = USAGE_ENGINEERING if side == 'source' else USAGE_PRODUCTION
            component = line.get('component_item_id')
            child = child_structure(component, usage)
            if _truthy(line.get('phantom_flag')) and not child:
                warning = add_warning(
                    'item_structure_phantom_without_structure',
                    f'虚拟件 {component} 无生效子结构，作为叶子节点',
                    path=entry['path'], depth=depth,
                    component_item_id=component,
                    source_line_id=line.get('id'),
                    target_line_id=None,
                    missing_sides=['production' if side == 'source' else 'engineering'])
                attach_warning(row, warning)
                return
            if child:
                node = {'depth': depth + 1, 'parent_path': entry['path'],
                        'source': None, 'target': None}
                node[side] = child
                queue.append(node)

        def process_pair(src_e: Dict[str, Any], tgt_e: Dict[str, Any],
                         moved: bool, src_struct: Optional[Dict[str, Any]],
                         tgt_struct: Optional[Dict[str, Any]],
                         depth: int) -> Optional[Dict[str, Any]]:
            changed, not_applicable = compare_pair(src_e, tgt_e)
            row = None
            if moved or changed:
                row = make_row(
                    'modify', 'moved' if moved else 'modified',
                    src_e, tgt_e, src_struct, tgt_struct,
                    changed, not_applicable, path=src_e['path'])
            schedule_pair_children(
                src_e, tgt_e, src_e['path'], depth,
                src_struct or {}, tgt_struct or {}, row)
            return row

        while queue and not state['truncated']:
            node = queue.popleft()
            depth = node['depth']
            src_struct = node.get('source')
            tgt_struct = node.get('target')
            src_lines = effective_lines(
                src_struct.get('id') if src_struct else None)
            tgt_lines = effective_lines(
                tgt_struct.get('id') if tgt_struct else None)
            prefetch_uoms([line.get('component_item_id')
                           for line in src_lines + tgt_lines])
            parent_path = node.get('parent_path') or ''
            src_entries = build_entries(src_lines, parent_path, depth)
            tgt_entries = build_entries(tgt_lines, parent_path, depth)
            ensure_unique_paths(src_entries, 'source')
            ensure_unique_paths(tgt_entries, 'target')

            src_by_path = {entry['path']: entry for entry in src_entries}
            tgt_by_path = {entry['path']: entry for entry in tgt_entries}
            leftover_src: List[Dict[str, Any]] = []
            leftover_tgt: List[Dict[str, Any]] = []

            # 1) 一级匹配：path 完全相同
            for path in sorted(set(src_by_path) | set(tgt_by_path)):
                if state['visited'] >= limit:
                    state['truncated'] = True
                    break
                state['visited'] += 1
                src_e = src_by_path.get(path)
                tgt_e = tgt_by_path.get(path)
                if src_e and tgt_e:
                    process_pair(src_e, tgt_e, False, src_struct, tgt_struct,
                                 depth)
                elif src_e:
                    leftover_src.append(src_e)
                elif tgt_e:
                    leftover_tgt.append(tgt_e)
            if state['truncated']:
                break

            # 2) 二级匹配：同父级未配对行按 key 配对 → moved
            src_by_key: Dict[Tuple[str, str, str], List[Dict[str, Any]]] = {}
            tgt_by_key: Dict[Tuple[str, str, str], List[Dict[str, Any]]] = {}
            for entry in leftover_src:
                src_by_key.setdefault(_key_of(entry['line']), []).append(entry)
            for entry in leftover_tgt:
                tgt_by_key.setdefault(_key_of(entry['line']), []).append(entry)
            for key in sorted(set(src_by_key) | set(tgt_by_key)):
                if state['visited'] >= limit:
                    state['truncated'] = True
                    break
                state['visited'] += 1
                src_group = src_by_key.get(key) or []
                tgt_group = tgt_by_key.get(key) or []
                if len(src_group) > 1 or len(tgt_group) > 1:
                    primary_entry = (src_group or tgt_group)[0]
                    ambiguous.append({
                        'match_key': _match_key(*key),
                        'component_item_id': primary_entry['line'].get('component_item_id'),
                        'source_line_ids': [e['line'].get('id') for e in src_group],
                        'target_line_ids': [e['line'].get('id') for e in tgt_group],
                        'source_paths': [e['path'] for e in src_group],
                        'target_paths': [e['path'] for e in tgt_group],
                        'path': primary_entry['path'],
                        'message': '同一匹配键在单侧出现多行，需人工确认',
                    })
                    continue
                if src_group and tgt_group:
                    process_pair(src_group[0], tgt_group[0], True,
                                 src_struct, tgt_struct, depth)
                elif src_group:
                    entry = src_group[0]
                    row = make_row('add', 'added', entry, None,
                                   src_struct, tgt_struct,
                                   [], not_applicable_of(entry['line']))
                    schedule_single_side_children(entry, 'source', row)
                elif tgt_group:
                    entry = tgt_group[0]
                    row = make_row('remove', 'removed', None, entry,
                                   src_struct, tgt_struct,
                                   [], not_applicable_of(entry['line']))
                    schedule_single_side_children(entry, 'target', row)
            if state['truncated']:
                break

        rows.sort(key=lambda r: (
            r.get('depth') or 0, r.get('path') or '', r.get('match_key') or ''))
        summary = {'add': 0, 'modify': 0, 'remove': 0,
                   'moved': 0, 'ambiguous': len(ambiguous)}
        for row in rows:
            summary[row['line_type']] += 1
            if row.get('change_kind') == 'moved':
                summary['moved'] += 1
        return {
            'source_structure_id': source_root['id'],
            'target_structure_id': target_root['id'],
            'source_revision': source_root.get('revision'),
            'target_revision': target_root.get('revision'),
            'as_of': context['as_of'],
            'mode': 'multi',
            'effectivity_context': context,
            'max_depth': max_depth,
            'limit': limit,
            'truncated': bool(state['truncated']),
            'limit_hit': bool(state['truncated']),
            'rows': rows,
            'ambiguous': ambiguous,
            'warnings': warnings,
            'summary': summary,
        }

    @staticmethod
    def _has_diff(source_line: Dict, target_line: Dict) -> bool:
        for field in DIFF_COMPARE_FIELDS:
            if _normalize(source_line.get(field)) != _normalize(target_line.get(field)):
                return True
        return False

    @staticmethod
    def _diff_row(line_type: str, key: Tuple[str, str, str],
                  source_line: Optional[Dict], target_line: Optional[Dict],
                  source_struct: Dict, target_struct: Dict) -> Dict[str, Any]:
        primary = source_line or target_line or {}
        component = primary.get('component_item_id')
        sort_line_no = (target_line or source_line or {}).get('line_no') or 0
        return {
            'line_type': line_type,
            'match_key': _match_key(*key),
            'component_item_id': component,
            'substitute_group_code': primary.get('substitute_group_code'),
            'operation_seq': primary.get('operation_seq'),
            'target_structure_id': target_struct['id'],
            'source_structure_id': source_struct['id'],
            'source_structure_line_id': source_line.get('id') if source_line else None,
            'structure_line_id': target_line.get('id') if target_line else None,
            'old_qty_per': target_line.get('qty_per') if target_line else None,
            'new_qty_per': source_line.get('qty_per') if source_line else None,
            'old_fixed_qty': target_line.get('fixed_qty') if target_line else None,
            'new_fixed_qty': source_line.get('fixed_qty') if source_line else None,
            'old_optional_flag': (target_line.get('optional_flag')
                                  if target_line else None),
            'new_optional_flag': (source_line.get('optional_flag')
                                  if source_line else None),
            'old_valid_to': target_line.get('valid_to') if target_line else None,
            'new_valid_to': source_line.get('valid_to') if source_line else None,
            'note': '',
            'old': dict(target_line) if target_line else None,
            'new': dict(source_line) if source_line else None,
            '_sort_line_no': sort_line_no,
        }

    # ==================================================================
    # EC-2 create_change
    # ==================================================================
    def create_change(self, *, change_type: Any, title: Any, reason: Any,
                      effective_date: Any, lines: List[Dict[str, Any]],
                      project_id: Any = None,
                      actor: Optional[str] = None,
                      allow_backdated: bool = False) -> Dict[str, Any]:
        allowed_line_types = self._change_type_allowed_line_types(change_type)
        if _blank(title):
            raise EngineeringChangeError('变更标题不能为空', 'EC_TITLE_REQUIRED',
                                         'title')
        if not lines:
            raise EngineeringChangeError('变更单至少需要 1 条明细',
                                         'EC_LINES_REQUIRED', 'lines')

        eff_day = _parse_day(effective_date)
        backdated = eff_day < date.today()
        if backdated and not allow_backdated:
            raise EngineeringChangeError(
                f'生效日 {eff_day.isoformat()} 早于今天（补录需 backdated 权限）',
                'EC_EFFECTIVE_DATE_INVALID', 'effective_date')

        if project_id not in (None, ''):
            if not self._fetch_one(*apply_tenant_scope('SELECT id FROM projects WHERE id = ?', [project_id], 'projects', data_source=self.ds)):
                raise EngineeringChangeError(
                    f'项目不存在: {project_id}', 'EC_PROJECT_NOT_FOUND',
                    'project_id')

        # 结构 / 行缓存，避免重复查询
        get_struct, get_line = self._line_caches()
        prepared = [self._prepare_line(raw, index, get_struct, get_line,
                                       allowed_line_types=allowed_line_types)
                    for index, raw in enumerate(lines, start=1)]
        target_ids = {row['target_structure_id'] for row in prepared}

        if len(target_ids) > 1:
            raise EngineeringChangeError(
                'P1 限制：同一变更单所有明细的 target_structure_id 必须相同',
                'EC_TARGET_STRUCTURE_MISMATCH',
                details={'target_structure_ids': sorted(target_ids)})

        now = now_str()
        actor = _text(actor) or None
        change_no = self._allocate_change_no(now, eff_day.isoformat())
        with self._transaction():
            change_id = self._insert(HEADER_TABLE, {
                'change_no': change_no,
                'title': _text(title),
                'change_type': _text(change_type),
                'project_id': project_id if project_id not in (None, '') else None,
                'reason': reason,
                'effective_date': eff_day.isoformat(),
                'status': STATUS_DRAFT,
                'applied_at': None,
                'applied_by': None,
                'created_at': now,
                'updated_at': now,
                'created_by': actor,
                'updated_by': actor,
            })
            for row in prepared:
                row.update({'change_id': change_id, 'created_at': now,
                            'updated_at': now, 'created_by': actor,
                            'updated_by': actor})
                self._insert(LINE_TABLE, row)
            self._audit(change_id, 'create', actor, None, STATUS_DRAFT,
                        'backdated' if backdated else None)
        return self.get_change(change_id)

    # ------------------------------------------------------------------
    # EC-2 公共：行缓存 / 明细准备 / 明细校验
    # ------------------------------------------------------------------
    def _line_caches(self):
        struct_cache: Dict[Any, Dict] = {}
        line_cache: Dict[Tuple[Any, Any], Dict] = {}

        def get_struct(sid: Any, usage: str) -> Dict:
            key = (sid, usage)
            if key not in struct_cache:
                struct_cache[key] = self._load_structure(sid, usage)
            return struct_cache[key]

        def get_line(lid: Any, sid: Any, rule: str) -> Dict:
            key = (lid, sid)
            if key not in line_cache:
                line_cache[key] = self._load_structure_line(lid, sid, rule)
            return line_cache[key]

        return get_struct, get_line

    def _assert_qty_exclusive(self, line: Dict[str, Any],
                              index: Optional[int] = None) -> None:
        """§6.2 #10 / §6.4 前置 6：add / modify 的 qty_per 与 fixed_qty 恰填一个。"""
        if _text(line.get('line_type')).lower() not in ('add', 'modify'):
            return
        qty = as_float(line.get('new_qty_per'))
        fixed = as_float(line.get('new_fixed_qty'))
        if (qty is None) == (fixed is None):
            prefix = f'明细第 {index} 行' if index else '明细'
            raise EngineeringChangeError(
                f'{prefix} new_qty_per 与 new_fixed_qty 必须恰填一个',
                'EC_QTY_EXCLUSIVE', 'new_qty_per',
                {'new_qty_per': line.get('new_qty_per'),
                 'new_fixed_qty': line.get('new_fixed_qty')})

    def _prepare_line(self, raw: Dict[str, Any], index: int,
                      get_struct, get_line,
                      allowed_line_types: Optional[Tuple[str, ...]] = None
                      ) -> Dict[str, Any]:
        line_type = _text(raw.get('line_type')).lower()
        if line_type not in LINE_TYPES:
            raise EngineeringChangeError(
                f'明细第 {index} 行动作非法: {raw.get("line_type")}',
                'EC_LINE_INVALID', 'line_type')
        if allowed_line_types is not None and line_type not in allowed_line_types:
            raise EngineeringChangeError(
                f'明细第 {index} 行动作 {line_type} 不适用于当前变更类型'
                f'（允许 {"/".join(allowed_line_types)}）',
                'EC_LINE_INVALID', 'line_type',
                {'line_type': raw.get('line_type'),
                 'allowed_line_types': list(allowed_line_types)})
        component_item_id = raw.get('component_item_id')
        if _blank(component_item_id):
            raise EngineeringChangeError(
                f'明细第 {index} 行 component_item_id 必填',
                'EC_LINE_INVALID', 'component_item_id')

        target = get_struct(raw.get('target_structure_id'), USAGE_PRODUCTION)
        source = None
        source_line = None
        target_line = None

        if line_type in ('add', 'modify'):
            source = get_struct(raw.get('source_structure_id'), USAGE_ENGINEERING)
            if _text(source.get('item_id')) != _text(target.get('item_id')):
                raise EngineeringChangeError(
                    f'明细第 {index} 行来源工程结构 {source.get("id")} 与目标'
                    f'生产结构 {target.get("id")} 物料不一致',
                    'EC_STRUCTURE_ITEM_MISMATCH',
                    details={'source_item_id': source.get('item_id'),
                             'target_item_id': target.get('item_id')})
            source_line = get_line(raw.get('source_structure_line_id'),
                                   source['id'], 'EC_SOURCE_LINE_INVALID')
        elif _blank(raw.get('source_structure_id')):
            source = None
        else:
            source = get_struct(raw.get('source_structure_id'), USAGE_ENGINEERING)
            if raw.get('source_structure_line_id') not in (None, ''):
                source_line = get_line(raw.get('source_structure_line_id'),
                                       source['id'], 'EC_SOURCE_LINE_INVALID')

        if line_type == 'add':
            if raw.get('structure_line_id') not in (None, ''):
                raise EngineeringChangeError(
                    f'明细第 {index} 行 add 不得携带 structure_line_id',
                    'EC_LINE_INVALID', 'structure_line_id')
        else:
            target_line = get_line(raw.get('structure_line_id'), target['id'],
                                   'EC_TARGET_LINE_INVALID')

        key_source = source_line or target_line or {}
        match_key = _text(raw.get('match_key')) or _match_key(
            component_item_id, key_source.get('substitute_group_code'),
            key_source.get('operation_seq'))
        # 显式传了任一 new_qty_per / new_fixed_qty 时，另一个不再从来源行补齐，
        # 否则「只填 fixed_qty」会被来源行的 qty_per 污染成两个都填。
        explicit_qty = 'new_qty_per' in raw or 'new_fixed_qty' in raw

        prepared = {
            'line_no': index,
            'line_type': line_type,
            'target_structure_id': target['id'],
            'source_structure_id': source['id'] if source else None,
            'source_structure_line_id': source_line.get('id')
            if source_line else None,
            'structure_line_id': target_line.get('id') if target_line else None,
            'component_item_id': component_item_id,
            'match_key': match_key,
            'operation_seq': raw.get('operation_seq',
                                     key_source.get('operation_seq')),
            'substitute_group_code': raw.get(
                'substitute_group_code', key_source.get('substitute_group_code')),
            'target_revision': _text(target.get('revision')),
            'source_revision': _text(source.get('revision')) if source else None,
            'old_qty_per': raw.get('old_qty_per', target_line.get('qty_per')
                                   if target_line else None),
            'new_qty_per': raw.get('new_qty_per') if explicit_qty else (
                source_line.get('qty_per') if source_line else None),
            'old_fixed_qty': raw.get(
                'old_fixed_qty',
                target_line.get('fixed_qty') if target_line else None),
            'new_fixed_qty': raw.get('new_fixed_qty') if explicit_qty else (
                source_line.get('fixed_qty') if source_line else None),
            'old_optional_flag': raw.get(
                'old_optional_flag',
                target_line.get('optional_flag') if target_line else None),
            'new_optional_flag': raw.get(
                'new_optional_flag',
                source_line.get('optional_flag') if source_line else None),
            'old_valid_to': raw.get('old_valid_to', target_line.get('valid_to')
                                    if target_line else None),
            'new_valid_to': raw.get('new_valid_to', source_line.get('valid_to')
                                    if source_line else None),
            'note': raw.get('note'),
        }
        self._assert_qty_exclusive(prepared, index)
        return prepared

    def _assert_lines_editable(self, change: Dict[str, Any]) -> None:
        current = _text(change.get('status'))
        if current not in LINE_EDITABLE_STATUSES:
            raise EngineeringChangeError(
                f'仅草稿 / 评审中可增删改明细，当前状态 {current}',
                'EC_STATE_INVALID', 'status',
                {'current_status': current,
                 'allowed_from': list(LINE_EDITABLE_STATUSES)})

    def _resolve_line_target(self, lines: List[Dict[str, Any]],
                             raw: Dict[str, Any]) -> Any:
        """P1：明细 target_structure_id 必须与变更单既有明细一致。"""
        existing = _text(lines[0].get('target_structure_id')) if lines else ''
        raw_target = _text(raw.get('target_structure_id'))
        if existing:
            if raw_target and raw_target != existing:
                raise EngineeringChangeError(
                    'P1 限制：明细 target_structure_id 必须与变更单一致',
                    'EC_TARGET_STRUCTURE_MISMATCH', 'target_structure_id',
                    {'expected': existing, 'actual': raw_target})
            return lines[0].get('target_structure_id')
        if not raw_target:
            raise EngineeringChangeError(
                '新增明细必须提供 target_structure_id', 'EC_LINE_INVALID',
                'target_structure_id')
        return raw.get('target_structure_id')

    def _revert_in_review_to_draft(self, change: Dict[str, Any],
                                   actor: Optional[str]) -> Tuple[str, str]:
        """AC-G4-19：in_review 修改明细后自动回到 draft 并清 submitted_at。"""
        current = _text(change.get('status'))
        if current != STATUS_IN_REVIEW:
            return current, current
        sql, params = apply_tenant_scope('UPDATE %s SET status = ?, submitted_at = NULL, updated_at = ?, '
            'updated_by = ? WHERE id = ? AND status = ?' % HEADER_TABLE, [STATUS_DRAFT, now_str(), _text(actor) or None, change['id'],
             STATUS_IN_REVIEW], HEADER_TABLE, data_source=self.ds)
        self.ds.execute(sql, params)
        return current, STATUS_DRAFT

    def _find_line(self, lines: List[Dict[str, Any]], line_id: Any) -> Dict[str, Any]:
        for row in lines:
            if _text(row.get('id')) == _text(line_id):
                return row
        raise EngineeringChangeError(
            f'变更明细不存在: {line_id}', 'EC_LINE_NOT_FOUND', 'line_id',
            {'change_line_id': line_id})

    # ------------------------------------------------------------------
    # EC-2b 明细增删改（仅 draft / in_review；in_review 改后回 draft）
    # ------------------------------------------------------------------
    def add_line(self, change_id: Any, line: Dict[str, Any],
                 actor: Optional[str] = None) -> Dict[str, Any]:
        change = self._load_change(change_id)
        self._assert_lines_editable(change)
        raw = dict(line or {})
        lines = self._load_lines(change_id)
        raw['target_structure_id'] = self._resolve_line_target(lines, raw)
        get_struct, get_line = self._line_caches()
        next_no = max([int(row.get('line_no') or 0) for row in lines] or [0]) + 1
        prepared = self._prepare_line(
            raw, next_no, get_struct, get_line,
            allowed_line_types=self._change_type_allowed_line_types(
                change.get('change_type')))
        prepared['line_no'] = next_no
        now = now_str()
        actor = _text(actor) or None
        with self._transaction():
            prepared.update({'change_id': change_id, 'created_at': now,
                             'updated_at': now, 'created_by': actor,
                             'updated_by': actor})
            self._insert(LINE_TABLE, prepared)
            old_status, new_status = self._revert_in_review_to_draft(change, actor)
            self._audit(change_id, 'add_line', actor, old_status, new_status,
                        'line_no=%s' % next_no)
        return self.get_change(change_id)

    def update_line(self, change_id: Any, line_id: Any, line: Dict[str, Any],
                    actor: Optional[str] = None) -> Dict[str, Any]:
        change = self._load_change(change_id)
        self._assert_lines_editable(change)
        lines = self._load_lines(change_id)
        existing = self._find_line(lines, line_id)
        raw = dict(line or {})
        raw['target_structure_id'] = existing.get('target_structure_id')
        get_struct, get_line = self._line_caches()
        line_no = int(existing.get('line_no') or 0)
        prepared = self._prepare_line(
            raw, line_no, get_struct, get_line,
            allowed_line_types=self._change_type_allowed_line_types(
                change.get('change_type')))
        prepared['line_no'] = existing.get('line_no')
        now = now_str()
        actor = _text(actor) or None
        columns = [c for c in prepared
                   if c not in ('created_at', 'created_by')]
        sql, params = apply_tenant_scope('UPDATE %s SET %s, updated_at = ?, updated_by = ? '
            'WHERE id = ? AND change_id = ?' % (
                LINE_TABLE, ', '.join('%s = ?' % c for c in columns)), [prepared[c] for c in columns] + [now, actor, existing['id'],
                                              change_id], LINE_TABLE, data_source=self.ds)
        with self._transaction():
            self.ds.execute(sql, params)
            old_status, new_status = self._revert_in_review_to_draft(change, actor)
            self._audit(change_id, 'update_line', actor, old_status, new_status,
                        'line_id=%s' % line_id)
        return self.get_change(change_id)

    def delete_line(self, change_id: Any, line_id: Any,
                    actor: Optional[str] = None) -> Dict[str, Any]:
        change = self._load_change(change_id)
        self._assert_lines_editable(change)
        lines = self._load_lines(change_id)
        existing = self._find_line(lines, line_id)
        actor = _text(actor) or None
        sql, params = apply_tenant_scope('DELETE FROM %s WHERE id = ? AND change_id = ?' % LINE_TABLE, [existing['id'], change_id], LINE_TABLE, data_source=self.ds)
        with self._transaction():
            self.ds.execute(sql, params)
            old_status, new_status = self._revert_in_review_to_draft(change, actor)
            self._audit(change_id, 'delete_line', actor, old_status, new_status,
                        'line_id=%s' % line_id)
        return self.get_change(change_id)

    def _allocate_change_no(self, now: str, effective_date: str) -> str:
        """取号（事务外）：声明 numbering 走门面，否则回落旧格式。"""
        from meta.services.document_number_service import DocumentNumberService

        number, _via_facade = DocumentNumberService(self.ds).allocate_or_fallback(
            'engineering_change',
            {'change_no': None, 'created_at': now,
             'effective_date': effective_date},
            self._next_change_no)
        return number

    def _next_change_no(self) -> str:
        prefix = 'EC-%s-' % datetime.now().strftime('%Y%m')
        row = self._fetch_one(*apply_tenant_scope('SELECT change_no FROM %s WHERE change_no LIKE ? '
            'ORDER BY change_no DESC LIMIT 1' % HEADER_TABLE, [prefix + '%'], HEADER_TABLE, data_source=self.ds))
        seq = 1
        if row and row.get('change_no'):
            try:
                seq = int(str(row['change_no']).rsplit('-', 1)[-1]) + 1
            except ValueError:
                seq = 1
        return '%s%04d' % (prefix, seq)

    # ==================================================================
    # 查询
    # ==================================================================
    def get_change(self, change_id: Any) -> Dict[str, Any]:
        head = self._load_change(change_id)
        lines = self._load_lines(change_id)
        target_structure_id = lines[0]['target_structure_id'] if lines else None
        item_id = None
        if target_structure_id:
            struct = self._fetch_one(*apply_tenant_scope('SELECT item_id FROM item_structures WHERE id = ?', [target_structure_id], 'item_structures', data_source=self.ds))
            item_id = struct.get('item_id') if struct else None
        result = dict(head)
        result['target_structure_id'] = target_structure_id
        result['item_id'] = item_id
        result['lines'] = lines
        return result

    def list_changes(self, *, status: Optional[str] = None,
                     item_id: Optional[Any] = None,
                     project_id: Optional[Any] = None,
                     page: int = 1, page_size: int = 20) -> Dict[str, Any]:
        page = max(int(page or 1), 1)
        page_size = min(max(int(page_size or 20), 1), 200)
        where: List[str] = []
        params: List[Any] = []
        if not _blank(status):
            where.append('ec.status = ?')
            params.append(_text(status))
        if not _blank(project_id):
            where.append('ec.project_id = ?')
            params.append(project_id)
        if not _blank(item_id):
            where.append(
                'EXISTS (SELECT 1 FROM %s l JOIN item_structures s '
                'ON s.id = l.target_structure_id WHERE l.change_id = ec.id '
                'AND s.item_id = ?)' % LINE_TABLE)
            params.append(item_id)
        from meta.core.tenant_sql_guard import tenant_condition

        tenant_clause, tenant_params = tenant_condition(
            HEADER_TABLE, self.ds, column_prefix='ec.')
        if tenant_clause:
            where.insert(0, tenant_clause)
            params = tenant_params + params
        where_sql = (' WHERE ' + ' AND '.join(where)) if where else ''

        total_row = self._fetch_one(
            'SELECT COUNT(*) AS total FROM %s ec%s' % (HEADER_TABLE, where_sql),
            params)
        rows = self._fetch_all(
            'SELECT ec.*, '
            '(SELECT l.target_structure_id FROM %s l WHERE l.change_id = ec.id '
            ' ORDER BY l.line_no LIMIT 1) AS target_structure_id, '
            '(SELECT s.item_id FROM item_structures s WHERE s.id = '
            ' (SELECT l.target_structure_id FROM %s l WHERE l.change_id = ec.id '
            '  ORDER BY l.line_no LIMIT 1)) AS item_id, '
            '(SELECT COUNT(*) FROM %s l WHERE l.change_id = ec.id) AS line_count '
            'FROM %s ec%s ORDER BY ec.created_at DESC, ec.id DESC LIMIT ? OFFSET ?'
            % (LINE_TABLE, LINE_TABLE, LINE_TABLE, HEADER_TABLE, where_sql),
            params + [page_size, (page - 1) * page_size])
        self._enrich_list_rows(rows)
        return {'items': rows, 'total': int((total_row or {}).get('total') or 0),
                'page': page, 'page_size': page_size}

    def _enrich_list_rows(self, rows: List[Dict]) -> None:
        """补列表展示所需的物料 / 项目名称（批量查询，避免 N+1）。"""
        item_ids = sorted({row['item_id'] for row in rows
                           if row.get('item_id')})
        project_ids = sorted({row['project_id'] for row in rows
                              if row.get('project_id')})
        items: Dict[Any, Dict] = {}
        projects: Dict[Any, Dict] = {}
        if item_ids:
            mark = ','.join('?' * len(item_ids))
            items = {r['id']: r for r in self._fetch_all(*apply_tenant_scope('SELECT id, code, name FROM items WHERE id IN (%s)' % mark, item_ids, 'items', data_source=self.ds))}
        if project_ids:
            mark = ','.join('?' * len(project_ids))
            projects = {r['id']: r for r in self._fetch_all(*apply_tenant_scope('SELECT id, project_no, name FROM projects WHERE id IN (%s)'
                % mark, project_ids, 'projects', data_source=self.ds))}
        for row in rows:
            item = items.get(row.get('item_id')) or {}
            project = projects.get(row.get('project_id')) or {}
            row['item_no'] = item.get('code')
            row['item_name'] = item.get('name')
            row['project_no'] = project.get('project_no')
            row['project_name'] = project.get('name')

    # ==================================================================
    # EC-3 状态迁移（服务层强制权限/前置校验；权限由 API 层装饰器保证）
    # ==================================================================
    def submit(self, change_id: Any, actor: Optional[str] = None,
               note: Optional[str] = None) -> Dict[str, Any]:
        change = self._load_change(change_id)
        if _text(change.get('status')) != STATUS_DRAFT:
            raise EngineeringChangeError(
                f'仅草稿可提交评审，当前状态 {change.get("status")}',
                'EC_STATE_INVALID', 'status',
                {'current_status': change.get('status'), 'allowed_from': ['draft']})
        lines = self._load_lines(change_id)
        if not lines:
            raise EngineeringChangeError('变更单至少需要 1 条明细',
                                         'EC_LINES_REQUIRED', 'lines')
        baseline = self._baseline_signature(
            line['target_structure_id'] for line in lines)
        now = now_str()
        return self._transition(change, STATUS_IN_REVIEW, 'submit', actor, note,
                                extra_sets={'submitted_at': now,
                                            'baseline_hash': baseline,
                                            'baseline_at': now})

    def approve(self, change_id: Any, actor: Optional[str] = None,
                comment: Optional[str] = None) -> Dict[str, Any]:
        change = self._load_change(change_id)
        if _text(change.get('status')) != STATUS_IN_REVIEW:
            raise EngineeringChangeError(
                f'仅评审中可批准，当前状态 {change.get("status")}',
                'EC_STATE_INVALID', 'status',
                {'current_status': change.get('status'),
                 'allowed_from': ['in_review']})
        lines = self._load_lines(change_id)
        if not lines:
            raise EngineeringChangeError('变更单至少需要 1 条明细',
                                         'EC_LINES_REQUIRED', 'lines')
        self._assert_lines_intact(lines)
        self._assert_baseline_unchanged(change, lines)
        if _sod_enforced():
            creator = _text(change.get('created_by'))
            if creator and creator == _text(actor):
                raise EngineeringChangeError(
                    '职责分离：创建人不得审批自己创建的变更单',
                    'EC_SOD_APPROVER', 'actor',
                    {'created_by': change.get('created_by'), 'actor': actor})
        return self._transition(change, STATUS_APPROVED, 'approve', actor, comment,
                                extra_sets={'approved_at': now_str(),
                                            'approved_by': _text(actor) or None})

    def reject(self, change_id: Any, reason: Any,
               actor: Optional[str] = None) -> Dict[str, Any]:
        change = self._load_change(change_id)
        if _text(change.get('status')) != STATUS_IN_REVIEW:
            raise EngineeringChangeError(
                f'仅评审中可驳回，当前状态 {change.get("status")}',
                'EC_STATE_INVALID', 'status',
                {'current_status': change.get('status'),
                 'allowed_from': ['in_review']})
        if _blank(reason):
            raise EngineeringChangeError('驳回必须填写原因',
                                         'EC_REJECT_REASON_REQUIRED', 'reason')
        return self._transition(change, STATUS_REJECTED, 'reject', actor,
                                _text(reason))

    def cancel(self, change_id: Any, actor: Optional[str] = None,
               reason: Optional[str] = None) -> Dict[str, Any]:
        change = self._load_change(change_id)
        current = _text(change.get('status'))
        if current not in (STATUS_DRAFT, STATUS_IN_REVIEW, STATUS_APPROVED):
            raise EngineeringChangeError(
                f'当前状态 {current} 不可取消', 'EC_STATE_INVALID', 'status',
                {'current_status': current,
                 'allowed_from': [STATUS_DRAFT, STATUS_IN_REVIEW, STATUS_APPROVED]})
        return self._transition(change, STATUS_CANCELLED, 'cancel', actor,
                                _text(reason) or None)

    def _transition(self, change: Dict, to_status: str, action: str,
                    actor: Optional[str], note: Optional[str],
                    extra_sets: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        from_status = _text(change.get('status'))
        sets = {'updated_by': _text(actor) or None}
        sets.update(extra_sets or {})
        with self._transaction():
            # [P3-2b] 状态写入统一走 TransitionService（guard → CAS → 审计）
            try:
                TransitionService(self.ds, 'engineering_change', HEADER_TABLE).apply(
                    action, change['id'], from_state=from_status,
                    to_state=to_status,
                    extra_sets=sets)
            except TransitionConflict as error:
                raise EngineeringChangeError(
                    '状态已被并发修改，请刷新后重试', 'EC_STATE_INVALID', 'status',
                    {'expected_status': from_status}) from error
            self._audit(change['id'], action, actor, from_status, to_status, note)
        return self.get_change(change['id'])

    def _baseline_signature(self, target_structure_ids: Iterable[Any]) -> str:
        """目标结构行签名（§9.1）：submit 固化，approve / apply 重算比对。"""
        ids = sorted({int(x) for x in target_structure_ids
                      if x not in (None, '')})
        if not ids:
            return hashlib.sha256(b'[]').hexdigest()
        mark = ','.join('?' * len(ids))
        rows = self._fetch_all(*apply_tenant_scope('SELECT id, structure_id, line_no, component_item_id, '
            'operation_seq, substitute_group_code, qty_per, fixed_qty, '
            'optional_flag, valid_from, valid_to FROM item_structure_lines '
            'WHERE structure_id IN (%s) '
            'ORDER BY structure_id, line_no, id' % mark, ids, 'item_structure_lines', data_source=self.ds))
        canonical = [[
            row.get('id'), row.get('structure_id'), row.get('line_no'),
            row.get('component_item_id'), _text(row.get('operation_seq')),
            _text(row.get('substitute_group_code')),
            _text(row.get('qty_per')), _text(row.get('fixed_qty')),
            _text(row.get('optional_flag')),
            _text(row.get('valid_from')), _text(row.get('valid_to')),
        ] for row in rows]
        payload = json.dumps(canonical, separators=(',', ':'),
                             ensure_ascii=False)
        return hashlib.sha256(payload.encode('utf-8')).hexdigest()

    def _assert_baseline_unchanged(self, change: Dict,
                                   lines: List[Dict]) -> None:
        expected = _text(change.get('baseline_hash'))
        if not expected:  # 存量单未固基线：跳过（§9.1）
            return
        actual = self._baseline_signature(
            line['target_structure_id'] for line in lines)
        if actual != expected:
            raise EngineeringChangeError(
                '目标生产结构在提交评审后被改动（基线漂移），请核对后重新提交',
                'EC_BASELINE_DRIFT', 'baseline_hash',
                {'expected': expected, 'actual': actual,
                 'baseline_at': change.get('baseline_at')})

    def _assert_lines_intact(self, lines: List[Dict]) -> None:
        """审批 / 应用前置：明细完整 + 结构未被并发改版（spec §6.4-2）。"""
        for line in lines:
            target = self._load_structure(line.get('target_structure_id'),
                                          USAGE_PRODUCTION)
            stored_target_rev = line.get('target_revision')
            if stored_target_rev is not None and \
                    _text(stored_target_rev) != _text(target.get('revision')):
                raise EngineeringChangeError(
                    '目标生产结构在变更单创建后被并发改版',
                    'EC_REVISION_DRIFT', 'target_revision',
                    {'structure_id': target.get('id'),
                     'expected_revision': stored_target_rev,
                     'actual_revision': target.get('revision')})

            if line.get('source_structure_id') not in (None, ''):
                source = self._load_structure(line.get('source_structure_id'),
                                              USAGE_ENGINEERING)
                stored_source_rev = line.get('source_revision')
                if stored_source_rev is not None and \
                        _text(stored_source_rev) != _text(source.get('revision')):
                    raise EngineeringChangeError(
                        '来源工程结构在变更单创建后被并发改版',
                        'EC_REVISION_DRIFT', 'source_revision',
                        {'structure_id': source.get('id'),
                         'expected_revision': stored_source_rev,
                         'actual_revision': source.get('revision')})

            line_type = line.get('line_type')
            if line_type in ('add', 'modify'):
                self._load_structure_line(
                    line.get('source_structure_line_id'),
                    line.get('source_structure_id'), 'EC_SOURCE_LINE_INVALID')
            if line_type in ('modify', 'remove'):
                self._load_structure_line(
                    line.get('structure_line_id'),
                    line.get('target_structure_id'), 'EC_TARGET_LINE_INVALID')

    # ==================================================================
    # P2-1 到期自动应用：opt-in 开关（字段真源为 engineering_change.yaml）
    # ==================================================================
    def set_auto_apply(self, change_id: Any, enabled: Any,
                       actor: Optional[str] = None) -> Dict[str, Any]:
        """设置/取消「到期自动应用」。仅 draft / in_review / approved 可改。"""
        change = self._load_change(change_id)
        current = _text(change.get('status'))
        if current not in (STATUS_DRAFT, STATUS_IN_REVIEW, STATUS_APPROVED):
            raise EngineeringChangeError(
                '当前状态不允许修改到期自动应用',
                'EC_STATE_INVALID', 'is_auto_apply',
                {'status': current})
        if isinstance(enabled, str):
            flag = 1 if enabled.strip().lower() in ('1', 'true', 'yes', 'on') else 0
        else:
            flag = 1 if enabled else 0
        now = now_str()
        actor = _text(actor) or None
        sql, params = apply_tenant_scope('UPDATE %s SET is_auto_apply = ?, updated_at = ?, updated_by = ? '
            'WHERE id = ?' % HEADER_TABLE, [flag, now, actor, change['id']], HEADER_TABLE, data_source=self.ds)
        with self._transaction():
            self.ds.execute(sql, params)
            self._audit(change['id'], EVENT_AUTO_APPLY_TOGGLE, actor,
                        current, current, 'is_auto_apply=%d' % flag)
        return self.get_change(change['id'])

    # ==================================================================
    # EC-4 apply（显式事务；不建版本、不改 revision）
    # ==================================================================
    def apply(self, change_id: Any, actor: Optional[str] = None,
              allow_backdated: bool = False,
              today: Optional[date] = None) -> Dict[str, Any]:
        change = self._load_change(change_id)
        current = _text(change.get('status'))
        today = today or date.today()

        # 幂等：已应用直接返回，不重复写结构行 / 审计
        if current == STATUS_APPLIED:
            return self._apply_result(change, already_applied=True)

        if current != STATUS_APPROVED:
            raise EngineeringChangeError(
                f'仅已批准可应用，当前状态 {current}', 'EC_STATE_INVALID', 'status',
                {'current_status': current, 'allowed_from': [STATUS_APPROVED]})

        if _sod_enforced():
            approver = _text(change.get('approved_by'))
            if approver and approver == _text(actor):
                raise EngineeringChangeError(
                    '职责分离：应用人与审批人不得相同',
                    'EC_SOD_APPLIER', 'actor',
                    {'approved_by': change.get('approved_by'), 'actor': actor})

        eff_day = _parse_day(change.get('effective_date'))
        backdated = eff_day < today
        if backdated and not allow_backdated:
            raise EngineeringChangeError(
                f'生效日 {eff_day.isoformat()} 早于今天（补录需 backdated 权限）',
                'EC_EFFECTIVE_DATE_INVALID', 'effective_date')

        lines = self._load_lines(change_id)
        if not lines:
            raise EngineeringChangeError('变更单至少需要 1 条明细',
                                         'EC_LINES_REQUIRED', 'lines')
        self._assert_lines_intact(lines)
        self._assert_baseline_unchanged(change, lines)
        self._assert_apply_values(lines, eff_day)
        self._assert_no_competing_approved(change, lines)

        now = now_str()
        actor = _text(actor) or None
        applied_lines = 0
        with self._transaction():
            # 先抢占状态（条件更新），防止两个线程同时 apply 同一张单
            # [P3-2b] 统一走 TransitionService（guard → CAS），冲突时按已应用幂等返回
            try:
                TransitionService(self.ds, 'engineering_change', HEADER_TABLE).apply(
                    'apply', change['id'], from_state=STATUS_APPROVED,
                    to_state=STATUS_APPLIED,
                    extra_sets={'applied_at': now, 'applied_by': actor,
                                'updated_by': actor})
            except TransitionConflict as error:
                head = self._load_change(change_id)
                if _text(head.get('status')) == STATUS_APPLIED:
                    return self._apply_result(head, already_applied=True)
                raise EngineeringChangeError(
                    '变更单状态已被并发修改，应用中止', 'EC_STATE_INVALID', 'status',
                    {'current_status': head.get('status')}) from error

            next_line_no = self._max_line_no(lines[0]['target_structure_id'])
            for line in lines:
                line_type = line['line_type']
                if line_type in ('add', 'modify'):
                    self._load_structure_line(
                        line.get('source_structure_line_id'),
                        line.get('source_structure_id'), 'EC_SOURCE_LINE_INVALID')
                if line_type == 'add':
                    next_line_no += 1
                    self._insert_new_line(
                        line, line['target_structure_id'], next_line_no,
                        eff_day, now, actor)
                elif line_type == 'modify':
                    old_line = self._load_structure_line(
                        line.get('structure_line_id'),
                        line.get('target_structure_id'), 'EC_TARGET_LINE_INVALID')
                    self._close_line(old_line['id'], eff_day, now, actor)
                    # (structure_id, line_no) 唯一：新行取新的行号，不复用旧行号
                    next_line_no += 1
                    self._insert_new_line(
                        line, line['target_structure_id'], next_line_no,
                        eff_day, now, actor)
                else:  # remove
                    old_line = self._load_structure_line(
                        line.get('structure_line_id'),
                        line.get('target_structure_id'), 'EC_TARGET_LINE_INVALID')
                    self._close_line(old_line['id'], eff_day, now, actor)
                applied_lines += 1

            self._audit(change['id'], EVENT_APPLY, actor, STATUS_APPROVED,
                        STATUS_APPLIED, 'backdated' if backdated else None)

        result = self._apply_result(change, already_applied=False)
        result['applied_lines'] = applied_lines
        return result

    def apply_due(self, *, as_of: Optional[Any] = None,
                  actor: Optional[str] = SYSTEM_ACTOR,
                  limit: int = DEFAULT_DUE_LIMIT,
                  allow_backdated: bool = False,
                  dry_run: bool = False) -> Dict[str, Any]:
        """P2-1：拾取 approved + is_auto_apply + 生效日已到的单并逐条应用。

        - 幂等：已应用 / 并发被他人应用 → skipped
        - 失败隔离：单条异常记录 failed，继续处理后续候选
        - dry_run：只列将应用的候选，不写状态 / 结构 / 审计
        """
        as_of_day = _parse_day(as_of) if not _blank(as_of) else date.today()
        limit = max(1, int(limit or DEFAULT_DUE_LIMIT))
        sql, params = apply_tenant_scope('SELECT id, change_no, effective_date FROM %s '
            'WHERE status = ? AND is_auto_apply = 1 AND effective_date <= ? '
            'ORDER BY effective_date ASC, id ASC LIMIT ?' % HEADER_TABLE, [STATUS_APPROVED, as_of_day.isoformat()], HEADER_TABLE, data_source=self.ds)
        params.append(limit)
        candidates = self._fetch_all(sql, params)

        result: Dict[str, Any] = {
            'as_of': as_of_day.isoformat(),
            'dry_run': bool(dry_run),
            'scanned': len(candidates),
            'would_apply': [],
            'applied': [],
            'skipped': [],
            'failed': [],
        }
        if dry_run:
            result['would_apply'] = [
                {'id': row['id'], 'change_no': row.get('change_no'),
                 'effective_date': row.get('effective_date')}
                for row in candidates
            ]
            return result

        for row in candidates:
            item = {'id': row['id'], 'change_no': row.get('change_no'),
                    'effective_date': row.get('effective_date')}
            try:
                outcome = self.apply(row['id'], actor=actor,
                                     allow_backdated=allow_backdated,
                                     today=as_of_day)
            except EngineeringChangeError as error:
                failed = dict(item, rule=error.rule, message=error.message)
                result['failed'].append(failed)
                self._audit(row['id'], EVENT_AUTO_APPLY_FAILED, actor,
                            STATUS_APPROVED, STATUS_APPROVED, error.rule)
                continue
            except Exception as error:  # noqa: BLE001 - 批量必须失败隔离
                logger.exception('[engineering_change] 自动应用失败 id=%s', row['id'])
                result['failed'].append(dict(item, rule='EC_AUTO_APPLY_ERROR',
                                             message=str(error)))
                self._audit(row['id'], EVENT_AUTO_APPLY_FAILED, actor,
                            STATUS_APPROVED, STATUS_APPROVED, 'EC_AUTO_APPLY_ERROR')
                continue
            if outcome.get('already_applied'):
                result['skipped'].append(dict(item, reason='already_applied'))
            else:
                result['applied'].append(dict(
                    item, applied_lines=outcome.get('applied_lines')))
        return result

    def _apply_result(self, change: Dict, already_applied: bool) -> Dict[str, Any]:
        head = self._load_change(change['id'])
        return {
            'id': head['id'],
            'change_no': head.get('change_no'),
            'status': head.get('status'),
            'effective_date': head.get('effective_date'),
            'applied_at': head.get('applied_at'),
            'applied_by': head.get('applied_by'),
            'already_applied': already_applied,
            'revision_unchanged': True,
        }

    def _assert_apply_values(self, lines: List[Dict],
                             eff_day: date) -> None:
        """apply 前置（§6.4-6 / AC-G4-15）：new_* 完整 + 同键区间不重叠。"""
        for line in lines:
            if _text(line.get('line_type')).lower() not in ('add', 'modify'):
                continue
            self._assert_qty_exclusive(line, line.get('line_no'))
        self._assert_no_line_overlap(lines, eff_day)

    def _assert_no_line_overlap(self, lines: List[Dict],
                                eff_day: date) -> None:
        for line in lines:
            if _text(line.get('line_type')).lower() not in ('add', 'modify'):
                continue
            new_to = _date_or_none(line.get('new_valid_to'))
            sub = _text(line.get('substitute_group_code'))
            op = _text(line.get('operation_seq'))
            rows = self._fetch_all(*apply_tenant_scope('SELECT id, valid_from, valid_to, substitute_group_code, '
                'operation_seq FROM item_structure_lines '
                'WHERE structure_id = ? AND component_item_id = ?', [line.get('target_structure_id'),
                 line.get('component_item_id')], 'item_structure_lines', data_source=self.ds))
            for row in rows:
                # modify 自己要关闭的旧行不算重叠
                if line.get('structure_line_id') not in (None, '') and \
                        _text(row.get('id')) == _text(line.get('structure_line_id')):
                    continue
                if _text(row.get('substitute_group_code')) != sub or \
                        _text(row.get('operation_seq')) != op:
                    continue
                # e7（v1.7）：同匹配键已排期行起始日唯一，与区间重叠分列错误码
                if _date_or_none(row.get('valid_from')) == eff_day:
                    raise EngineeringChangeError(
                        '同匹配键已有排期行在该生效日生效',
                        'EC_EFFECTIVE_DATE_CONFLICT', 'effective_date',
                        {'structure_id': line.get('target_structure_id'),
                         'component_item_id': line.get('component_item_id'),
                         'existing_line_id': row.get('id'),
                         'existing_valid_from': row.get('valid_from'),
                         'effective_date': eff_day.isoformat()})
                if _intervals_overlap(_date_or_none(row.get('valid_from')),
                                      _date_or_none(row.get('valid_to')),
                                      eff_day, new_to):
                    raise EngineeringChangeError(
                        '生效日区间与同匹配键既有结构行重叠',
                        'EC_LINE_OVERLAP', 'effective_date',
                        {'structure_id': line.get('target_structure_id'),
                         'component_item_id': line.get('component_item_id'),
                         'existing_line_id': row.get('id'),
                         'existing_valid_from': row.get('valid_from'),
                         'existing_valid_to': row.get('valid_to'),
                         'new_valid_from': eff_day.isoformat(),
                         'new_valid_to': line.get('new_valid_to')})

    def _assert_no_competing_approved(self, change: Dict,
                                      lines: List[Dict]) -> None:
        target_ids = {line['target_structure_id'] for line in lines}
        from meta.core.tenant_sql_guard import tenant_condition

        tenant_clause, tenant_params = tenant_condition(
            HEADER_TABLE, self.ds, column_prefix='ec.')
        tenant_sql = (' AND ' + tenant_clause) if tenant_clause else ''
        for target_id in target_ids:
            rows = self._fetch_all(
                'SELECT DISTINCT ec.id, ec.change_no FROM %s ec '
                'JOIN %s l ON l.change_id = ec.id '
                'WHERE ec.status = ? AND ec.id <> ? AND l.target_structure_id = ?'
                '%s' % (HEADER_TABLE, LINE_TABLE, tenant_sql),
                [STATUS_APPROVED, change['id'], target_id] + tenant_params)
            if rows:
                raise EngineeringChangeError(
                    '同一目标结构存在另一张已批准未应用的变更单，禁止重复应用',
                    'EC_CONFLICT_APPROVED', 'target_structure_id',
                    {'target_structure_id': target_id,
                     'conflicting_change_ids': [r['id'] for r in rows]})

    def _max_line_no(self, structure_id: Any) -> int:
        row = self._fetch_one(*apply_tenant_scope('SELECT MAX(line_no) AS max_no FROM item_structure_lines '
            'WHERE structure_id = ?', [structure_id], 'item_structure_lines', data_source=self.ds))
        return int((row or {}).get('max_no') or 0)

    def _close_line(self, line_id: Any, eff_day: date, now: str,
                    actor: Optional[str]) -> None:
        sql, params = apply_tenant_scope('UPDATE item_structure_lines SET valid_to = ?, updated_at = ?, '
            'updated_by = ? WHERE id = ?', [_prev_day(eff_day), now, actor, line_id], 'item_structure_lines', data_source=self.ds)
        self.ds.execute(sql, params)

    def _insert_new_line(self, line: Dict, target_structure_id: Any,
                         line_no: int, eff_day: date, now: str,
                         actor: Optional[str]) -> int:
        """按明细 new_* 固化值插入生产结构行（spec §6.4 白名单，不复制来源行）。"""
        optional_flag = line.get('new_optional_flag')
        row = {
            'structure_id': target_structure_id,
            'line_no': line_no,
            'component_item_id': line.get('component_item_id'),
            'operation_seq': line.get('operation_seq'),
            'substitute_group_code': line.get('substitute_group_code'),
            'qty_per': line.get('new_qty_per'),
            'fixed_qty': line.get('new_fixed_qty'),
            'optional_flag': 0 if optional_flag is None else int(bool(optional_flag)),
            'valid_from': eff_day.isoformat(),
            'valid_to': line.get('new_valid_to'),
            'created_at': now,
            'created_by': actor,
            'updated_at': now,
            'updated_by': actor,
        }
        return self._insert('item_structure_lines', row)

    # ==================================================================
    # EC-5 where_used（只读影响预览）
    # ==================================================================
    def where_used(self, change_id: Any, depth: int = 1,
                   limit: int = 500) -> Dict[str, Any]:
        """只读：多层反查受影响父项结构（BFS）+ 在途工单，不写任何表。"""
        depth = max(1, min(int(depth or 1), 5))
        limit = max(1, int(limit or 500))
        head = self._load_change(change_id)
        lines = self._load_lines(change_id)
        component_ids = sorted({line['component_item_id'] for line in lines
                                if line.get('component_item_id') is not None})
        target_ids = sorted({line['target_structure_id'] for line in lines
                             if line.get('target_structure_id') is not None})
        source_ids = sorted({line['source_structure_id'] for line in lines
                             if line.get('source_structure_id') is not None})
        if not component_ids:
            return {'change_id': head['id'], 'target_structure_ids': [],
                    'affected_component_item_ids': [], 'parent_structures': [],
                    'work_orders': [], 'depth': depth, 'limit': limit,
                    'impacts': _impact_payload({}),
                    'truncated': False, 'read_only': True}

        from meta.core.tenant_sql_guard import tenant_condition

        line_clause, line_params = tenant_condition(
            'item_structure_lines', self.ds, column_prefix='l.')
        struct_clause, struct_params = tenant_condition(
            'item_structures', self.ds, column_prefix='s.')
        tenant_sql = ''
        for clause in (line_clause, struct_clause):
            if clause:
                tenant_sql += ' AND ' + clause
        tenant_params = line_params + struct_params

        # BFS：第 1 层 = 直接父项；此后以上一层父项 item_id 作为新组件继续反查。
        # visited_structures 排除目标/来源结构并防环；visited_items 防组件回环。
        parent_structures: List[Dict[str, Any]] = []
        truncated = False
        visited_items = set(component_ids)
        visited_structures = set(target_ids) | set(source_ids)
        frontier = list(component_ids)
        for level in range(1, depth + 1):
            if not frontier:
                break
            placeholders = ','.join('?' * len(frontier))
            parent_sql = (
                'SELECT s.id AS structure_id, s.item_id, s.usage, s.revision, '
                's.status, s.valid_from, s.valid_to, l.id AS structure_line_id, '
                'l.line_no, l.component_item_id, l.qty_per '
                'FROM item_structure_lines l JOIN item_structures s '
                'ON s.id = l.structure_id WHERE l.component_item_id IN (%s)'
                % placeholders)
            parent_params: List[Any] = list(frontier)
            excluded = sorted(visited_structures)
            if excluded:
                parent_sql += (' AND s.id NOT IN (%s)'
                               % ','.join('?' * len(excluded)))
                parent_params.extend(excluded)
            parent_sql += tenant_sql
            parent_params.extend(tenant_params)
            rows = self._fetch_all(parent_sql, parent_params)
            for row in rows:
                row['depth'] = level
                visited_structures.add(int(row['structure_id']))
            parent_structures.extend(rows)
            if len(parent_structures) > limit:
                parent_structures = parent_structures[:limit]
                truncated = True
                break
            next_frontier = sorted({
                int(row['item_id']) for row in rows
                if row.get('item_id') is not None
                and int(row['item_id']) not in visited_items})
            visited_items.update(next_frontier)
            frontier = next_frontier

        comp_marks = ','.join('?' * len(component_ids))
        work_sql = (
            'SELECT DISTINCT w.id AS work_order_id, w.work_order_no, w.status, '
            'w.created_at FROM work_orders w '
            'JOIN work_order_components c ON c.work_order_id = w.id '
            'WHERE c.component_item_id IN (%s) AND w.status NOT IN (%s)'
            % (comp_marks, ','.join('?' * len(IN_FLIGHT_EXCLUDED_STATUSES))))
        work_clause, work_params = tenant_condition(
            'work_orders', self.ds, column_prefix='w.')
        if work_clause:
            work_sql += ' AND ' + work_clause
        work_orders = self._fetch_all(
            work_sql,
            component_ids + list(IN_FLIGHT_EXCLUDED_STATUSES) + work_params)
        work_order_components = []
        if work_orders:
            wo_ids = [w['work_order_id'] for w in work_orders]
            component_sql = (
                'SELECT work_order_id, id AS component_row_id, structure_line_id, '
                'component_item_id, line_no, qty_per, qty_required '
                'FROM work_order_components WHERE work_order_id IN (%s) '
                'AND component_item_id IN (%s)'
                % (','.join('?' * len(wo_ids)), comp_marks))
            component_clause, component_params = tenant_condition(
                'work_order_components', self.ds)
            if component_clause:
                component_sql += ' AND ' + component_clause
            work_order_components = self._fetch_all(
                component_sql, wo_ids + component_ids + component_params)
        for wo in work_orders:
            wo['components'] = [
                c for c in work_order_components
                if c.get('work_order_id') == wo['work_order_id']
            ]

        # P2-2：未结采购行 / 备件需求 / 库存余额（全部只读；每段独立 limit）
        po_clause, po_params = tenant_condition(
            'purchase_order_lines', self.ds, column_prefix='l.')
        po_head_clause, po_head_params = tenant_condition(
            'purchase_orders', self.ds, column_prefix='h.')
        po_sql = (
            'SELECT h.id AS order_id, h.order_no, l.id AS line_id, '
            'l.line_no, l.item_id, l.qty, l.requested_date, l.status '
            'FROM purchase_order_lines l '
            'JOIN purchase_orders h ON h.id = l.order_id '
            'WHERE l.item_id IN (%s) AND l.status = ? '
            'AND h.status NOT IN (%s)'
            % (comp_marks,
               ','.join('?' * len(IMPACT_EXCLUDED_ORDER_STATUSES))))
        if po_clause:
            po_sql += ' AND ' + po_clause
        if po_head_clause:
            po_sql += ' AND ' + po_head_clause
        po_sql += ' ORDER BY h.id, l.line_no LIMIT ?'
        po_rows = self._fetch_all(
            po_sql,
            list(component_ids) + [IMPACT_OPEN_LINE_STATUS]
            + list(IMPACT_EXCLUDED_ORDER_STATUSES)
            + list(po_params) + list(po_head_params) + [limit + 1])
        po_truncated = len(po_rows) > limit
        purchase_lines = po_rows[:limit]

        req_clause, req_params = tenant_condition(
            'work_definition_item_requirements', self.ds, column_prefix='r.')
        def_clause, def_params = tenant_condition(
            'work_definitions', self.ds, column_prefix='d.')
        req_sql = (
            'SELECT d.id AS definition_id, d.code, r.item_id, '
            'r.operation_seq, r.qty_per '
            'FROM work_definition_item_requirements r '
            'JOIN work_definitions d ON d.id = r.definition_id '
            'WHERE r.item_id IN (%s) AND d.status = ?' % comp_marks)
        if req_clause:
            req_sql += ' AND ' + req_clause
        if def_clause:
            req_sql += ' AND ' + def_clause
        req_sql += ' ORDER BY d.id, r.operation_seq, r.item_id LIMIT ?'
        req_rows = self._fetch_all(
            req_sql,
            list(component_ids) + [IMPACT_ACTIVE_DEFINITION_STATUS]
            + list(req_params) + list(def_params) + [limit + 1])
        req_truncated = len(req_rows) > limit
        requirements = req_rows[:limit]

        inv_clause, inv_params = tenant_condition(
            'inventory_balances', self.ds, column_prefix='b.')
        inv_sql = (
            'SELECT b.item_id, '
            'SUM(COALESCE(b.qty_on_hand, 0)) AS qty_on_hand, '
            'SUM(COALESCE(b.qty_reserved, 0)) AS qty_reserved '
            'FROM inventory_balances b WHERE b.item_id IN (%s)' % comp_marks)
        if inv_clause:
            inv_sql += ' AND ' + inv_clause
        inv_sql += (
            ' GROUP BY b.item_id '
            'HAVING SUM(COALESCE(b.qty_on_hand, 0)) > 0 '
            'OR SUM(COALESCE(b.qty_reserved, 0)) > 0 '
            'ORDER BY b.item_id LIMIT ?')
        inv_rows = self._fetch_all(
            inv_sql, list(component_ids) + list(inv_params) + [limit + 1])
        inv_truncated = len(inv_rows) > limit
        inventory_balances = inv_rows[:limit]

        segments = {
            'parent_structures': parent_structures,
            'work_orders': work_orders,
            'purchase_order_lines': purchase_lines,
            'work_definition_requirements': requirements,
            'inventory_balances': inventory_balances,
        }
        impacts = _impact_payload(segments, {
            'parent_structures': truncated,
            'work_orders': False,
            'purchase_order_lines': po_truncated,
            'work_definition_requirements': req_truncated,
            'inventory_balances': inv_truncated,
        })

        return {
            'change_id': head['id'],
            'target_structure_ids': target_ids,
            'affected_component_item_ids': component_ids,
            'parent_structures': parent_structures,
            'work_orders': work_orders,
            'impacts': impacts,
            'depth': depth,
            'limit': limit,
            'truncated': truncated,
            'read_only': True,
        }


def create_service(data_source: Any = None) -> EngineeringChangeService:
    """API / CLI 共用的服务工厂：库路径与数据源只在这里决定。"""
    if data_source is None:
        from meta.core.datasource import get_data_source
        from meta.core.db_path import get_meta_db_path

        data_source = get_data_source('sqlite', database=get_meta_db_path())
    return EngineeringChangeService(data_source)
