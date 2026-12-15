# -*- coding: utf-8 -*-
"""变式物料化服务

依据: docs/superpowers/specs/2026-10-30-variant-item-materialization-spec.md
  - D2 前置校验：任一不满足抛 MaterializeError(code)，不静默
  - D3 幂等键 (model_item_id, config_hash)：真源为 items.variant_of_item_id /
    variant_config_hash（部分唯一索引兜底），命中即复用
  - D4 编码 {model_code}-{seq:04d}：seq 取不重复变式物料数；超 40 字符不截断，
    抛 ITEM_CODE_TOO_LONG
  - D5 新物料继承 + 强制字段（structure_role='none' 等）；status 依策略：
    manual → draft（须签发），auto → active（§12 决策）
  - D6 单事务：查重 + INSERT items + UPDATE configurations.variant_item_id
  - D7 不复制 BOM、不复制价格

一句话：把「已求解 / 已冻结的配置实例」固化为变式物料，并回写
`configurations.variant_item_id`。manual 产物是 draft，必须走签发；
auto 产物在配置冻结时触发，直接 active。
"""

import logging
from typing import Any, Dict, Optional

from meta.core.tenant_sql_guard import tenant_scoped_query
from meta.services.audit_service import AuditService

logger = logging.getLogger(__name__)

_CONFIG_TABLE = 'configurations'
_VALUE_TABLE = 'configuration_values'
_ITEM_TABLE = 'items'
_ATTR_VALUE_TABLE = 'item_attribute_values'
_ATTR_DEF_TABLE = 'attribute_definitions'

_ITEM_OBJECT = 'item'
_CONFIG_OBJECT = 'configuration'

_CODE_MAX_LENGTH = 40
_NAME_MAX_LENGTH = 60
_SUMMARY_LIMIT = 3

_SOLVED_STATUS = frozenset({'solved', 'frozen'})
_TRADABLE_STATUS = frozenset({'active', 'frozen'})
_MATERIALIZE_POLICIES = frozenset({'manual', 'auto'})


class MaterializeError(Exception):
    """物化被拒绝或失败。`code` 为对外错误码（spec §2 D2 / D4）。"""

    def __init__(self, message: str, code: str, configuration_id: Any = None):
        super().__init__(message)
        self.code = code
        self.configuration_id = configuration_id


class VariantItemMaterializeService:
    """配置实例 → 变式物料（draft）。注入方式同 ConfigurationMatchService。"""

    def __init__(self, data_source):
        self.ds = data_source

    # ------------------------------------------------------------------
    # 入口
    # ------------------------------------------------------------------
    def materialize(self, configuration_id: Any) -> Dict[str, Any]:
        """把配置实例固化为 draft 物料，返回 {item_id, item_code, created}。"""
        configuration = self._fetch_configuration(configuration_id)
        if not configuration:
            raise MaterializeError(
                f'配置实例不存在: {configuration_id}',
                'CONFIG_NOT_FOUND', configuration_id)

        status = str(configuration.get('status') or '')
        if status not in _SOLVED_STATUS:
            raise MaterializeError(
                f'实例状态 {status} 不允许物化，只有 solved / frozen 可物化',
                'CONFIG_NOT_SOLVED', configuration_id)

        config_hash = str(configuration.get('config_hash') or '').strip()
        if not config_hash:
            raise MaterializeError(
                '配置实例缺少 config_hash，无法物化',
                'CONFIG_HASH_MISSING', configuration_id)

        model = self._fetch_item(configuration.get('model_item_id'))
        if not model:
            raise MaterializeError(
                f'模型物料不存在: {configuration.get("model_item_id")}',
                'MODEL_NOT_FOUND', configuration_id)

        model_status = str(model.get('status') or '')
        if model_status not in _TRADABLE_STATUS:
            raise MaterializeError(
                f'模型物料状态 {model_status} 不可交易，只有 active / frozen 可物化',
                'MODEL_NOT_TRADABLE', configuration_id)

        policy = str(model.get('config_materialize_policy') or 'off')
        if policy not in _MATERIALIZE_POLICIES:
            raise MaterializeError(
                f'模型物料 config_materialize_policy={policy}，不允许物化',
                'MATERIALIZE_DISABLED', configuration_id)

        # [§12 2026-10-31] manual 产物 draft（须签发）；auto 产物直接 active。
        item_status = 'active' if policy == 'auto' else 'draft'

        # [P0 2026-10-31] 查重与写入必须落在同一个 BEGIN IMMEDIATE 事务内。
        # 若在事务外查重，两个并发 solve 都查不到已有物料，各插一行同组合物料。
        with self.ds.transaction():
            existing = self._find_variant_item(
                configuration.get('model_item_id'), config_hash)
            if existing:
                self._link_variant(configuration, existing['id'])
                return {'item_id': existing['id'],
                        'item_code': existing.get('code'),
                        'created': False}

            return self._create_variant(
                configuration, model, config_hash, item_status)

    # ------------------------------------------------------------------
    # 新建
    # ------------------------------------------------------------------
    def _create_variant(self, configuration: Dict[str, Any],
                        model: Dict[str, Any], config_hash: str,
                        item_status: str) -> Dict[str, Any]:
        configuration_id = configuration.get('id')
        model_item_id = configuration.get('model_item_id')
        model_code = str(model.get('code') or '')

        sequence = self._next_sequence(model_item_id)
        self._check_code_length(model_code, sequence, configuration_id)

        row = self._build_item_row(
            configuration, model, config_hash, item_status)

        for attempt in range(2):
            code = self._build_code(model_code, sequence)
            row['code'] = code
            try:
                with self.ds.transaction():
                    item_id = self.ds.insert(_ITEM_TABLE, row)
                    # T13（Q1 缺口）：变式物料的属性值同步落 item_attribute_values
                    self._sync_attribute_values(item_id, configuration_id)
                    self.ds.update(_CONFIG_TABLE, configuration_id,
                                   {'variant_item_id': item_id})
                    self._audit_create_item(item_id, code)
                    self._audit_link(configuration_id, item_id,
                                     configuration.get('variant_item_id'))
                return {'item_id': item_id, 'item_code': code, 'created': True}
            except Exception as exc:
                if not _is_unique_conflict(exc):
                    raise
                if attempt == 1:
                    raise MaterializeError(
                        f'物料编码冲突，重试后仍失败: {code}',
                        'CODE_CONFLICT', configuration_id)
                # 重算序号：并发下 count 可能未变，至少跳过刚冲突的序号
                retry = self._next_sequence(model_item_id)
                sequence = retry if retry != sequence else sequence + 1

        raise MaterializeError(
            f'物料编码冲突，重试后仍失败: {model_code}',
            'CODE_CONFLICT', configuration_id)

    def _build_item_row(self, configuration: Dict[str, Any],
                        model: Dict[str, Any], config_hash: str,
                        item_status: str) -> Dict[str, Any]:
        """D5：继承模型字段 + 强制字段（防递归物化 / 不参与匹配）。

        provenance 两列是 D3 幂等键的物理落点，也是 v167 唯一索引的一半。
        """
        return {
            'code': '',
            'name': self._build_name(configuration, model),
            'structure_role': 'none',
            'item_type': model.get('item_type'),
            'item_group_id': model.get('item_group_id'),
            'base_uom': model.get('base_uom'),
            'sales_uom': model.get('sales_uom'),
            'tax_classification_id': model.get('tax_classification_id'),
            'config_match_policy': 'no',
            'config_materialize_policy': 'off',
            'variant_of_item_id': model.get('id'),
            'variant_config_hash': config_hash,
            'status': item_status,
        }

    def _build_name(self, configuration: Dict[str, Any],
                    model: Dict[str, Any]) -> str:
        model_name = str(model.get('name') or '')
        summary = self._variant_summary(configuration.get('id'))
        name = f'{model_name} / {summary}' if summary else model_name
        return name[:_NAME_MAX_LENGTH]

    def _variant_summary(self, configuration_id: Any) -> str:
        """前 3 条配置值（按字段名排序）的显示值拼接。"""
        rows = tenant_scoped_query(self.ds, 
            f"SELECT attribute_code, value_text, value_number, value_boolean"
            f" FROM {_VALUE_TABLE}"
            " WHERE configuration_id = ?"
            f" ORDER BY attribute_code, seq LIMIT {_SUMMARY_LIMIT}",
            [configuration_id])
        parts = [text for text in (_display_value(row) for row in rows) if text]
        return ', '.join(parts)

    # ------------------------------------------------------------------
    # auto 入口（Phase 2）
    # ------------------------------------------------------------------
    def materialize_on_freeze(self, configuration_id: Any) -> Optional[Dict[str, Any]]:
        """配置冻结后的自动物化入口（§12：auto 只在承诺点触发）。

        仅当实例 `status='frozen'` 且模型 `config_materialize_policy='auto'` 时物化；
        其余情况静默跳过。失败只记 warning，**绝不抛出** —— 物化是主数据副作用，
        不能拖垮冻结。产物为 active（§12），无需再签发。
        """
        try:
            configuration = self._fetch_configuration(configuration_id)
            if not configuration:
                return None
            if str(configuration.get('status') or '') != 'frozen':
                return None
            model = self._fetch_item(configuration.get('model_item_id')) or {}
            policy = str(model.get('config_materialize_policy') or 'off')
            if policy != 'auto':
                return None
            return self.materialize(configuration_id)
        except MaterializeError as exc:
            logger.warning(
                '[variant-materialize-auto] 配置 %s 自动物化被拒: %s (%s)',
                configuration_id, exc, exc.code)
            return None
        except Exception:  # noqa: BLE001 - 主数据副作用失败不阻断冻结
            logger.exception(
                '[variant-materialize-auto] 配置 %s 自动物化异常', configuration_id)
            return None

    # ------------------------------------------------------------------
    # 属性值（T13 / Q1：配置值 → item_attribute_values）
    # ------------------------------------------------------------------
    def _sync_attribute_values(self, item_id: Any,
                               configuration_id: Any) -> None:
        """把配置实例的参数值写入变式物料（L0 行，`org_id` 为空）。

        `(item_id, attr_code)` 命中即更新、否则插入；同一 `attr_code` 多行时取
        首行（按 `seq`）。属性定义缺失 / 缺表一律降级为 `attribute_id=None`，
        不阻断物化 —— 属性值不是物料成立的硬前提。
        """
        rows = tenant_scoped_query(self.ds, 
            f"SELECT attribute_code, value_text, value_number, value_boolean"
            f" FROM {_VALUE_TABLE}"
            " WHERE configuration_id = ?"
            " ORDER BY attribute_code, seq",
            [configuration_id])
        seen = set()
        for row in rows:
            code = str(row.get('attribute_code') or '').strip()
            if not code or code in seen:
                continue
            seen.add(code)
            payload = {
                'item_id': item_id,
                'attribute_id': self._attribute_id(code),
                'attr_code': code,
                'value_text': _scalar_value(row.get('value_text'), str),
                'value_number': _scalar_value(row.get('value_number'), float),
                'value_boolean': _scalar_value(row.get('value_boolean'), int),
            }
            try:
                existing = tenant_scoped_query(self.ds, 
                    f"SELECT id FROM {_ATTR_VALUE_TABLE}"
                    " WHERE item_id = ? AND attr_code = ? AND org_id IS NULL",
                    [item_id, code])
                if existing:
                    self.ds.update(_ATTR_VALUE_TABLE, existing[0]['id'], payload)
                else:
                    self.ds.insert(_ATTR_VALUE_TABLE, payload)
            except Exception as exc:  # noqa: BLE001 - 属性值降级不阻断物化
                logger.warning(
                    '[variant-materialize] 物料 %s 属性 %s 写入失败: %s',
                    item_id, code, exc)

    def _attribute_id(self, code: str) -> Optional[int]:
        """属性字典桥接：`attr_code` → `attribute_definitions.id`（缺失为 None）。"""
        try:
            rows = tenant_scoped_query(self.ds, 
                f"SELECT id FROM {_ATTR_DEF_TABLE} WHERE code = ? LIMIT 1", [code])
        except Exception:  # noqa: BLE001 - 老库缺表降级
            return None
        return rows[0]['id'] if rows else None

    # ------------------------------------------------------------------
    # 复用
    # ------------------------------------------------------------------
    def _link_variant(self, configuration: Dict[str, Any], item_id: Any) -> None:
        configuration_id = configuration.get('id')
        if configuration.get('variant_item_id') == item_id:
            return
        with self.ds.transaction():
            self.ds.update(_CONFIG_TABLE, configuration_id,
                           {'variant_item_id': item_id})
            self._audit_link(configuration_id, item_id,
                             configuration.get('variant_item_id'))

    def _find_variant_item(self, model_item_id: Any,
                           config_hash: str) -> Dict[str, Any]:
        """D3：items 上的 provenance 两列即幂等真源（唯一索引兜底）。"""
        rows = tenant_scoped_query(self.ds, 
            f"SELECT id, code FROM {_ITEM_TABLE}"
            " WHERE variant_of_item_id = ? AND variant_config_hash = ?"
            " ORDER BY id LIMIT 1",
            [model_item_id, config_hash])
        return rows[0] if rows else {}

    # ------------------------------------------------------------------
    # 序号与编码（D4）
    # ------------------------------------------------------------------
    def _next_sequence(self, model_item_id: Any) -> int:
        """序号 = 该模型下**不重复**的变式物料数 + 1。

        多个 configuration 可复用同一物料（D3），若按 configuration 行计数，
        复用会让序号跳号；这里必须 COUNT(DISTINCT variant_item_id)。
        """
        rows = tenant_scoped_query(self.ds, 
            f"SELECT COUNT(DISTINCT variant_item_id) AS n FROM {_CONFIG_TABLE}"
            " WHERE model_item_id = ? AND variant_item_id IS NOT NULL",
            [model_item_id])
        return int(rows[0]['n'] if rows else 0) + 1

    def _build_code(self, model_code: str, sequence: int) -> str:
        return f'{model_code}-{int(sequence):04d}'

    def _check_code_length(self, model_code: str, sequence: int,
                           configuration_id: Any) -> None:
        code = self._build_code(model_code, sequence)
        if len(code) > _CODE_MAX_LENGTH:
            raise MaterializeError(
                f'物料编码 {code} 超过 {_CODE_MAX_LENGTH} 字符，请缩短模型编码',
                'ITEM_CODE_TOO_LONG', configuration_id)

    # ------------------------------------------------------------------
    # 审计（D6：items 新增 1 条 + configuration 更新 1 条）
    # ------------------------------------------------------------------
    def _audit_create_item(self, item_id: Any, item_code: str) -> None:
        AuditService(self.ds).log(
            _ITEM_OBJECT, item_id, 'CREATE',
            field_name='code', new_value=item_code)

    def _audit_link(self, configuration_id: Any, item_id: Any,
                    old_value: Any) -> None:
        AuditService(self.ds).log(
            _CONFIG_OBJECT, configuration_id, 'UPDATE',
            field_name='variant_item_id', old_value=old_value,
            new_value=item_id)

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def _fetch_configuration(self, configuration_id: Any) -> Dict[str, Any]:
        rows = tenant_scoped_query(self.ds, 
            f"SELECT * FROM {_CONFIG_TABLE} WHERE id = ?", [configuration_id])
        return rows[0] if rows else {}

    def _fetch_item(self, item_id: Any) -> Dict[str, Any]:
        rows = tenant_scoped_query(self.ds, 
            f"SELECT * FROM {_ITEM_TABLE} WHERE id = ?", [item_id])
        return rows[0] if rows else {}


def _display_value(row: Dict[str, Any]) -> str:
    """configuration_value 的显示值：text → number → boolean。"""
    for key in ('value_text', 'value_number', 'value_boolean'):
        value = row.get(key)
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    return ''


def _scalar_value(value: Any, cast) -> Any:
    """空串视为缺失（配置值来源可能写 ''），其余按目标列类型转换。"""
    if value is None:
        return None
    if isinstance(value, str) and not value.strip():
        return None
    try:
        return cast(value)
    except (TypeError, ValueError):
        return None


def _is_unique_conflict(exc: Exception) -> bool:
    """唯一约束冲突（SQLite: 'UNIQUE constraint failed: items.code'）。"""
    message = str(exc).lower()
    return 'unique' in message or 'duplicate' in message
