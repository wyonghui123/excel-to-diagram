# -*- coding: utf-8 -*-
"""
元数据驱动校验器 - 基于 YAML 元模型的统一字段级校验

所有校验逻辑基于 YAML 元数据声明自动执行，
覆盖 Create/Update 操作的字段级校验：
- required / mandatory / business_key 必填
- unique 单字段唯一性
- pattern 正则校验
- max_length 长度校验
- enum_values 枚举值范围校验
- FK 存在性校验
- business_key 组合唯一性
- indexes 复合唯一索引
- 数值范围 / 小数位（YAML 字段级 `constraints: [{type: numeric_range, ...}]`）
"""

import json
import re
import logging
from decimal import Decimal, InvalidOperation
from typing import List, Dict, Any, Optional, TYPE_CHECKING

from meta.core.message_registry import t
from meta.core.validation_messages import ValidationDetail, ValidationMessageRegistry
from meta.core.identity_contract import field_is_business_key

if TYPE_CHECKING:
    from meta.core.models import MetaObject, MetaField
    from meta.core.datasource import DataSource

logger = logging.getLogger(__name__)


def _is_business_key_field(meta_object, field) -> bool:
    """[W6] 业务键判断：canonical/legacy 身份集合（MetaObject.is_business_key_field），
    非完整 MetaObject 时退回 legacy 字段级标记。"""
    if meta_object is not None and hasattr(meta_object, 'is_business_key_field'):
        return meta_object.is_business_key_field(field)
    return field_is_business_key(field)


class MetadataDrivenValidator:
    def __init__(self, data_source: 'DataSource'):
        self.ds = data_source

    def validate_create(self, meta_object: 'MetaObject', data: Dict[str, Any]) -> List[ValidationDetail]:
        errors: List[ValidationDetail] = []
        for field in meta_object.fields:
            if self._skip_field(field, "create", meta_object):
                continue
            field_value = data.get(field.id) or data.get(field.db_column)
            field_name = self._get_field_name(meta_object, field)

            errors.extend(self._check_required(field, field_value, field_name, meta_object))
            if field_value is None or field_value == '':
                continue
            errors.extend(self._check_unique(field, field_value, field_name, meta_object))
            errors.extend(self._check_pattern(field, field_value, field_name))
            errors.extend(self._check_max_length(field, field_value, field_name))
            errors.extend(self._check_numeric_range(field, field_value, field_name))
            errors.extend(self._check_enum_values(field, field_value, field_name))
            errors.extend(self._check_fk_existence(field, field_value, field_name, data))
            errors.extend(self._check_value_set(field, field_value, field_name))

        errors.extend(self._check_business_key_composite(meta_object, data))
        errors.extend(self._check_unique_indexes(meta_object, data))
        return errors

    def validate_update(self, meta_object: 'MetaObject', data: Dict[str, Any],
                        original_data: Optional[Dict[str, Any]] = None,
                        exclude_id: Any = None) -> List[ValidationDetail]:
        errors: List[ValidationDetail] = []
        for field in meta_object.fields:
            if self._skip_field(field, "update", meta_object):
                continue

            field_id = field.id
            field_db = field.db_column
            is_in_data = field_id in data or field_db in data
            field_value = data.get(field_id) or data.get(field_db)

            if is_in_data:
                errors.extend(self._check_required(field, field_value, self._get_field_name(meta_object, field)))
                if field_value is not None and field_value != '':
                    errors.extend(self._check_unique(field, field_value,
                                                      self._get_field_name(meta_object, field),
                                                      meta_object, exclude_id=exclude_id))
                    errors.extend(self._check_pattern(field, field_value, self._get_field_name(meta_object, field)))
                    errors.extend(self._check_max_length(field, field_value, self._get_field_name(meta_object, field)))
                    errors.extend(self._check_numeric_range(field, field_value, self._get_field_name(meta_object, field)))
                    errors.extend(self._check_enum_values(field, field_value, self._get_field_name(meta_object, field)))
                    errors.extend(self._check_fk_existence(field, field_value,
                                                            self._get_field_name(meta_object, field), data))
                    errors.extend(self._check_value_set(field, field_value,
                                                        self._get_field_name(meta_object, field)))

        errors.extend(self._check_business_key_composite(meta_object, data, exclude_id=exclude_id))
        errors.extend(self._check_unique_indexes(meta_object, data, exclude_id=exclude_id))
        return errors

    def _skip_field(self, field: 'MetaField', action: str, meta_object=None) -> bool:
        # [规则模型 P3 2026-10-03] 作为业务键（business_key）的 id 字段（如 enum_type.id）
        # 仍需走字段属性校验（required/pattern/unique），不能无条件跳过。
        if field.id == 'id' and not _is_business_key_field(meta_object, field):
            return True
        is_virtual = (hasattr(field, 'storage') and field.storage.value == 'virtual') or \
                     getattr(field.semantics, 'virtual', False)
        if is_virtual:
            return True
        return False

    def _get_field_name(self, meta_object: 'MetaObject', field: 'MetaField') -> str:
        if field.name:
            return field.name
        # 尝试从 semantics.meaning 获取友好名
        if hasattr(field, 'semantics') and field.semantics and getattr(field.semantics, 'meaning', None):
            return field.semantics.meaning
        return field.id

    def _is_empty(self, value: Any) -> bool:
        return value is None or value == ''

    def _check_required(self, field: 'MetaField', value: Any, field_name: str,
                        meta_object: 'MetaObject' = None) -> List[ValidationDetail]:
        errors = []
        if field.required and self._is_empty(value):
            errors.append(ValidationDetail(
                field_id=field.id, field_name=field_name, rule="required",
                message=ValidationMessageRegistry.get("validation.field.required", field_name=field_name),
                i18n_key="validation.field.required",
                params={"field_name": field_name}
            ))
            return errors

        if hasattr(field.semantics, 'mandatory') and field.semantics.mandatory and self._is_empty(value):
            errors.append(ValidationDetail(
                field_id=field.id, field_name=field_name, rule="mandatory",
                message=ValidationMessageRegistry.get("validation.field.mandatory", field_name=field_name),
                i18n_key="validation.field.mandatory",
                params={"field_name": field_name}
            ))
            return errors

        if _is_business_key_field(meta_object, field) and self._is_empty(value):
            # [FIX 2026-06-17] 如果对象有 key_template 且 enabled + auto_suggest，
            # 则 business_key 为空时不应报必填错误，因为 KeyTemplateInterceptor 会自动生成
            # 例: relationship 的 code 字段，pattern="{source_code}-{target_code}-{SEQ:2}"
            if meta_object:
                kt = getattr(meta_object, 'key_template', None) or {}
                if isinstance(kt, dict) and kt.get('enabled') and kt.get('auto_suggest'):
                    return errors  # key_template 会自动生成，跳过必填验证
            errors.append(ValidationDetail(
                field_id=field.id, field_name=field_name, rule="business_key_required",
                message=ValidationMessageRegistry.get("validation.field.business_key_required", field_name=field_name),
                i18n_key="validation.field.business_key_required",
                params={"field_name": field_name}
            ))
        return errors

    def _check_unique(self, field: 'MetaField', value: Any, field_name: str,
                      meta_object: 'MetaObject', exclude_id: Any = None) -> List[ValidationDetail]:
        if not (hasattr(field, 'unique') and field.unique):
            return []
        try:
            query = f"SELECT COUNT(*) as cnt FROM {meta_object.table_name} WHERE {field.db_column} = ?"
            params = [value]
            if exclude_id:
                query += " AND id != ?"
                params.append(exclude_id)
            cursor = self.ds.execute(query, tuple(params))
            row = cursor.fetchone()
            if row and row[0] > 0:
                return [ValidationDetail(
                    field_id=field.id, field_name=field_name, rule="unique",
                    message=ValidationMessageRegistry.get("validation.field.unique", field_name=field_name),
                    i18n_key="validation.field.unique",
                    params={"field_name": field_name}
                )]
        except Exception:
            pass
        return []

    def _check_pattern(self, field: 'MetaField', value: Any, field_name: str) -> List[ValidationDetail]:
        # [TBD-12 2026-10-06] 双读: semantics.pattern 优先, 顶层 pattern 兜底。
        # 背景: 此前只读 semantics.pattern, 而 MetaField 无顶层 pattern 属性
        #   ⇒ YAML 顶层写的 pattern(party.yaml:64 / region.yaml:93 / org.yaml:99 等 9 处)
        #   被静默丢弃, 业务键格式校验形同虚设。
        # 模式: S1-a 直连(PM 2026-10-06 拍板) —— 不加影子开关, 接线即严格生效。
        pattern = getattr(field.semantics, 'pattern', None) or getattr(field, 'pattern', None)
        if not pattern:
            return []
        try:
            if not re.match(pattern, str(value)):
                return [ValidationDetail(
                    field_id=field.id, field_name=field_name, rule="pattern",
                    message=ValidationMessageRegistry.get("validation.field.pattern_mismatch",
                                                           field_name=field_name, pattern=pattern),
                    i18n_key="validation.field.pattern_mismatch",
                    params={"field_name": field_name, "pattern": pattern}
                )]
        except re.error:
            logger.warning(f"Invalid regex pattern for field {field.id}: {pattern}")
        return []

    def _check_max_length(self, field: 'MetaField', value: Any, field_name: str) -> List[ValidationDetail]:
        max_length = getattr(field, 'max_length', None)
        if not max_length:
            return []
        if field.field_type.value not in ('string', 'text'):
            return []
        if len(str(value)) > max_length:
            return [ValidationDetail(
                field_id=field.id, field_name=field_name, rule="max_length",
                message=ValidationMessageRegistry.get("validation.field.max_length_exceeded",
                                                       field_name=field_name, max_length=max_length),
                i18n_key="validation.field.max_length_exceeded",
                params={"field_name": field_name, "max_length": max_length}
            )]
        return []

    def _check_numeric_range(self, field: 'MetaField', value: Any,
                             field_name: str) -> List[ValidationDetail]:
        """数值范围 / 小数位校验（只对 YAML 显式声明的 `numeric_range` 生效）。

        [UOM 2026-10-24] 首个消费方：`item_uom_conversion.factor`
        （必须 > 0，且最多 10 位小数）。此前 `MetaField.constraints` 已被
        `parse_field` 收集、但全链路无消费者 —— 声明了也不生效。

        支持的键（每个 constraint 可各自组合）：
          `gt` / `gte` / `lt` / `lte` —— 边界（数值）
          `decimal_places`          —— 允许的最大小数位
        """
        constraints = getattr(field, 'constraints', None) or []
        rules = [c for c in constraints
                 if isinstance(c, dict) and c.get('type') == 'numeric_range']
        if not rules:
            return []

        try:
            num = Decimal(str(value))
        except (InvalidOperation, ValueError, TypeError):
            return [self._numeric_detail(field, field_name, 'not_a_number',
                                         t('validation.numeric.not_a_number',
                                           field_name=field_name))]
        if not num.is_finite():
            return [self._numeric_detail(field, field_name, 'not_finite',
                                         t('validation.numeric.not_finite',
                                           field_name=field_name))]

        errors: List[ValidationDetail] = []
        for rule in rules:
            gt, gte = rule.get('gt'), rule.get('gte')
            lt, lte = rule.get('lt'), rule.get('lte')
            if gt is not None and num <= Decimal(str(gt)):
                errors.append(self._numeric_detail(
                    field, field_name, 'gt',
                    t('validation.numeric.gt',
                      field_name=field_name, limit=gt),
                    limit=gt))
            if gte is not None and num < Decimal(str(gte)):
                errors.append(self._numeric_detail(
                    field, field_name, 'gte',
                    t('validation.numeric.gte',
                      field_name=field_name, limit=gte),
                    limit=gte))
            if lt is not None and num >= Decimal(str(lt)):
                errors.append(self._numeric_detail(
                    field, field_name, 'lt',
                    t('validation.numeric.lt',
                      field_name=field_name, limit=lt),
                    limit=lt))
            if lte is not None and num > Decimal(str(lte)):
                errors.append(self._numeric_detail(
                    field, field_name, 'lte',
                    t('validation.numeric.lte',
                      field_name=field_name, limit=lte),
                    limit=lte))

            max_dp = rule.get('decimal_places')
            if max_dp is not None:
                # `1E+2` 的 exponent 为正 ⇒ 小数位按 0 计（不是 -2）
                dp = max(0, -num.as_tuple().exponent)
                if dp > int(max_dp):
                    errors.append(self._numeric_detail(
                        field, field_name, 'decimal_places',
                        t('validation.numeric.decimal_places',
                          field_name=field_name, max_places=max_dp,
                          places=dp),
                        max_places=max_dp, places=dp))
        return errors

    def _numeric_detail(self, field: 'MetaField', field_name: str,
                        rule: str, message: str, **extra) -> ValidationDetail:
        return ValidationDetail(
            field_id=field.id, field_name=field_name, rule=f"numeric_range.{rule}",
            message=message, i18n_key=f"validation.numeric.{rule}",
            params={"field_name": field_name, **extra},
        )

    def _check_enum_values(self, field: 'MetaField', value: Any, field_name: str) -> List[ValidationDetail]:
        enum_values = getattr(field, 'enum_values', None)
        if not enum_values:
            return []

        # 收集 valid_values：同时保留字符串 + 数字形式（兼容 boolean 字段）
        # Fix 2026-06-05: boolean 字段同时入 0/1 字符串形式，避免 str(1)="1" 不在 ["True","False"] 中的 false-negative
        valid_values = []
        for ev in enum_values:
            if isinstance(ev, dict):
                v = ev.get('value', '')
            elif hasattr(ev, 'value'):
                v = ev.value
            else:
                v = ev
            valid_values.append(str(v))
            # boolean 字段：额外入 0/1 形式
            if isinstance(v, bool):
                valid_values.append('1' if v else '0')

        check_value = value
        if field.field_type.value == 'boolean':
            if isinstance(value, bool):
                check_value = 1 if value else 0
            elif isinstance(value, int):
                check_value = 1 if value else 0

        if str(check_value) not in valid_values:
            return [ValidationDetail(
                field_id=field.id, field_name=field_name, rule="enum_values",
                message=ValidationMessageRegistry.get("validation.field.enum_value_invalid",
                                                       field_name=field_name, value=value,
                                                       valid_values=", ".join(sorted(set(valid_values)))),
                i18n_key="validation.field.enum_value_invalid",
                params={"field_name": field_name, "value": value, "valid_values": sorted(set(valid_values))}
            )]
        return []

    def _check_fk_existence(self, field: 'MetaField', value: Any, field_name: str,
                            data: Dict[str, Any]) -> List[ValidationDetail]:
        resolve_to = getattr(field.semantics, 'resolve_to_object', None)
        parent_key = getattr(field.semantics, 'parent_key', False)
        context_field = getattr(field.semantics, 'context_field', False)
        if not resolve_to and not parent_key:
            return []
        if context_field:
            return []
        target_object = resolve_to or self._infer_parent_object(field)
        if not target_object:
            return []
        from meta import get_meta_object
        target_meta = get_meta_object(target_object)
        if not target_meta:
            return []
        try:
            # [NEW v1.2.15 2026-06-19] 多策略查找: 同时尝试 id 和 code, 任一命中即可
            # 用户填的是业务编码 (TEST885), 但 record 里 service_module_id 已经是 int (148)
            # 老逻辑只能查 id=148; 如果该 id 在 version 内不存在 (版本隔离), 就报错
            # 新逻辑: 同时尝试 id 和 code, 任一命中即可
            target_fields = getattr(target_meta, 'fields', [])
            code_db_col = None
            for tf in target_fields:
                if _is_business_key_field(target_meta, tf):
                    code_db_col = tf.db_column
                    break

            row = None
            matched_value = value

            # [TBD-13 2026-10-06] 存在性检查只需 id: 此前 SELECT id, code, name 硬编码列清单,
            #   目标表若无 code/name 列则抛 OperationalError 被下方 except 吞掉 → fail-open
            #   (静默放行不存在的引用, test_fk_not_found_create 因此长期假绿)。
            # 1) 如果 value 是数字, 优先按 id 查 (快路径)
            if value is not None and str(value).isdigit():
                try:
                    int_val = int(str(value))
                    query = f"SELECT id FROM {target_meta.table_name} WHERE id = ? LIMIT 1"
                    cursor = self.ds.execute(query, (int_val,))
                    row = cursor.fetchone()
                except (ValueError, TypeError):
                    row = None

            # 2) 如果 1) 没找到, 按 code 查
            if not row and code_db_col and value is not None:
                query = f"SELECT id FROM {target_meta.table_name} WHERE {code_db_col} = ? LIMIT 1"
                cursor = self.ds.execute(query, (value,))
                row = cursor.fetchone()

            # 3) 如果还是没找到, 看看 value 是否是 "name (id)" / "code - name" 格式, 拆 code 部分再查
            if not row and value is not None and isinstance(value, str):
                candidates = self._parse_bo_cell_value(value)
                for cand in candidates:
                    if cand and not str(cand).isdigit():
                        query = f"SELECT id FROM {target_meta.table_name} WHERE {code_db_col} = ? LIMIT 1"
                        cursor = self.ds.execute(query, (cand,))
                        row = cursor.fetchone()
                        if row:
                            matched_value = cand
                            break

            if not row:
                target_name = target_meta.name or target_object
                # [NEW v1.2.15 2026-06-19] 错误信息优先显示 code (而非 id 或 name)
                # 用户在 Excel 里填的是业务编码 (如 TEST880) 或中文名 (如 "客户"),
                # 不应该看到 "引用的服务模块 '148' 不存在" 这种 ID 噪音
                display_value = self._pick_prefer_code_for_error(value, data, field, target_meta)
                return [ValidationDetail(
                    field_id=field.id, field_name=field_name, rule="fk_existence",
                    message=ValidationMessageRegistry.get("validation.field.fk_not_found",
                                                           target_name=target_name,
                                                           field_name=field_name,
                                                           value=display_value),
                    i18n_key="validation.field.fk_not_found",
                    params={"target_name": target_name, "field_name": field_name, "value": display_value}
                )]
        except Exception as e:
            # [TBD-13 2026-10-06] 保留 fail-open(不改行为), 但留痕: 查询失败不得静默
            logger.debug("[fk_existence] %s.%s 存在性检查查询失败, 本次跳过: %s",
                         target_object, field.id, e)
        return []

    def _check_value_set(self, field: 'MetaField', value: Any,
                         field_name: str) -> List[ValidationDetail]:
        """[C-T0-12 · 2026-10-07] 声明式"取值集"校验。

        声明位置: `field.semantics.custom['value_set_from']`, 形如
            {object: factor_catalog, field: field_id}
        语义: 本字段的取值(数组则逐元素)**必须**出现在目标对象该字段的既有取值中。

        [为什么要它] `key_schema.key_fields` 是 json 字符串数组(元素取自
        `factor_catalog.field_id`), C-T0-12 要求"只能从既有因子中选、不得增删 PK",
        但此前该约束**零执行手段**——`key_fields` 运行时代码零引用, 实测取证见
        Spec TBD-14。此前唯一的效果是: 填错的因子名会被 `rate_record.keys{}`
        静默匹配不上, 表现为"价目表配了却永不命中"。

        [为什么做成通用属性] 本方法**不认识任何具体对象**——只认这条声明,
        故别的对象(如"某字段须取自 uom.code")可复用同一属性, 不必在通用校验器里
        加 `if object_id == 'key_schema'` 之类的特例分支。

        [fail-open 口径] 与 TBD-13 的 `_check_fk_existence` 一致: 目标对象/字段
        解析不到、或查询抛错时**放行并留痕**, 不把存量脏数据变成阻断。
        """
        custom = getattr(field.semantics, 'custom', None) or {}
        spec = custom.get('value_set_from') if isinstance(custom, dict) else None
        if not spec or not isinstance(spec, dict):
            return []

        target_object = spec.get('object')
        target_field = spec.get('field')
        if not target_object or not target_field:
            return []

        elements = self._as_value_list(value)
        if elements is None:
            return [ValidationDetail(
                field_id=field.id, field_name=field_name, rule="value_set_from",
                message=ValidationMessageRegistry.get(
                    "validation.field.value_set_shape", field_name=field_name),
                i18n_key="validation.field.value_set_shape",
                params={"field_name": field_name, "value": value}
            )]

        from meta import get_meta_object
        target_meta = get_meta_object(target_object)
        if not target_meta:
            logger.debug("[value_set_from] 目标对象 %s 不存在, %s.%s 本次跳过",
                         target_object, field.id, spec)
            return []
        target_meta_field = next(
            (f for f in getattr(target_meta, 'fields', []) if f.id == target_field),
            None)
        if target_meta_field is None:
            logger.debug("[value_set_from] 目标字段 %s.%s 不存在, 本次跳过",
                         target_object, target_field)
            return []

        invalid = []
        try:
            for el in elements:
                cursor = self.ds.execute(
                    "SELECT 1 FROM {0} WHERE {1} = ? LIMIT 1".format(
                        target_meta.table_name, target_meta_field.db_column),
                    (el,))
                if not cursor.fetchone():
                    invalid.append(el)
        except Exception as e:
            logger.debug("[value_set_from] %s.%s 取值集查询失败, 本次跳过: %s",
                         target_object, field.id, e)
            return []

        if not invalid:
            return []
        return [ValidationDetail(
            field_id=field.id, field_name=field_name, rule="value_set_from",
            message=ValidationMessageRegistry.get(
                "validation.field.value_set_invalid",
                field_name=field_name,
                invalid="、".join(str(x) for x in invalid),
                target_name=target_meta.name or target_object),
            i18n_key="validation.field.value_set_invalid",
            params={"field_name": field_name, "invalid": invalid,
                    "target_name": target_meta.name or target_object}
        )]

    @staticmethod
    def _as_value_list(value: Any) -> Optional[List[Any]]:
        """把字段值归一成"待校验的取值列表"; 形状不是数组/数组文本时返回 None。

        json 列从 API 进来是 list, 从库/导入进来可能是 `'["customer"]'` 文本。
        """
        if isinstance(value, (list, tuple)):
            return list(value)
        if isinstance(value, str):
            try:
                parsed = json.loads(value)
            except (TypeError, ValueError):
                return None
            if isinstance(parsed, list):
                return parsed
        return None

    def _pick_prefer_code_for_error(self, value: Any, data: Dict[str, Any],
                                      field: 'MetaField', target_meta) -> str:
        """[NEW v1.2.15 2026-06-19] 为 FK 错误信息选择最有意义的显示值

        优先级:
          1) record 中与该 field 配对的 *_code / *_id_code 字段值 (e.g. source_code)
          2) value 本身 (去除 ' - name' 格式尾缀, 取 code 部分)
          3) 原 value

        Args:
            value: 当前 FK 字段的 value
            data: 当前记录 dict
            field: 触发错误的 FK 字段 (e.g. source_bo_id)
            target_meta: 目标对象的 MetaObject

        Returns: 用户可读的业务编码字符串
        """
        if value is None:
            return ''

        # 1) 找配对的 code 字段 (resolve_from_field)
        resolve_from = getattr(field.semantics, 'resolve_from_field', None)
        if resolve_from:
            # 先按 field id 找
            code_val = data.get(resolve_from)
            if code_val is None:
                # 再按 name 找 (code 字段可能有 name='源业务对象编码')
                code_field = target_meta  # placeholder
                from meta import get_meta_object
                # 试在 record 所有 key 里匹配
                for k, v in data.items():
                    if isinstance(k, str) and ('code' in k.lower() or k == resolve_from):
                        if isinstance(v, str) and v.strip():
                            code_val = v
                            break
            if code_val and isinstance(code_val, str) and code_val.strip():
                return code_val.strip()

        # 2) 处理 "CODE - NAME" / "name (id)" 格式
        v = str(value).strip()
        if not v:
            return ''
        import re as _re
        # "CODE - NAME"
        if ' - ' in v:
            code_part = v.split(' - ', 1)[0].strip()
            if code_part:
                return code_part
        # "name (id)"
        m = _re.search(r'^(.+?)\s*\(\d+\)\s*$', v)
        if m:
            return m.group(1).strip()
        return v

    def _infer_parent_object(self, field: 'MetaField') -> Optional[str]:
        field_id = field.id
        if field_id.endswith('_id'):
            candidate = field_id[:-3]
            from meta import get_meta_object
            if get_meta_object(candidate):
                return candidate
        return None

    def _check_business_key_composite(self, meta_object: 'MetaObject', data: Dict[str, Any],
                                       exclude_id: Any = None) -> List[ValidationDetail]:
        """按身份解析器的唯一键组逐组校验（唯一运行期裁决点）。

        键组来源见 meta/core/business_key_resolver.py（单一事实，policy 驱动）：
        alternative_keys + canonical semantics.business_key（字段级 legacy 仅无 canonical
        时兜底；import_export.conflict_key 退出身份组，仅作导入策略），
        并做支配消解（更宽的组生效，被包含的窄组不单独裁决）。
        """
        from meta.core.business_key_resolver import resolve_unique_keys

        errors: List[ValidationDetail] = []
        for group in resolve_unique_keys(meta_object):
            detail = self._check_key_group(meta_object, data, group, exclude_id)
            if detail is not None:
                errors.append(detail)
        return errors

    def _check_key_group(self, meta_object: 'MetaObject', data: Dict[str, Any],
                         group, exclude_id: Any = None) -> Optional[ValidationDetail]:
        """单组唯一性校验：组内字段必须齐全，否则跳过。"""
        from meta.core.business_key_resolver import (
            SOURCE_ALTERNATIVE,
            group_predicate_matches,
            group_predicate_sql,
        )

        if not group_predicate_matches(group, data):
            return None
        field_map = {f.id: f for f in meta_object.fields}
        bk_values = []
        for field_id in group.field_ids:
            bk_field = field_map.get(field_id)
            if bk_field is None:
                return None
            value = data.get(field_id)
            if value is None or str(value).strip() == "":
                # 组合键缺分量无法裁决，跳过本组（不拼部分 WHERE）
                return None
            bk_values.append((bk_field, str(value).strip()))

        where_clauses = []
        params = []
        for bk_field, bk_value in bk_values:
            where_clauses.append(f"{bk_field.db_column} = ?")
            params.append(bk_value)

        has_version_id = any(f.id == 'version_id' for f in meta_object.fields)
        version_id_value = data.get('version_id')
        if has_version_id and version_id_value is not None:
            where_clauses.append("version_id = ?")
            params.append(version_id_value)

        predicate_sql, predicate_params = group_predicate_sql(meta_object, group)
        if predicate_sql:
            where_clauses.append(predicate_sql)
            params.extend(predicate_params)

        # [BMRD 2026-06-14 FIX] 语义作用域兜底：无替代键/冲突键声明的对象仍按
        # semantics.meaning 关键词补 FK 作用域（如「产品内唯一」→ product_id）。
        # 已声明组合键的对象，组内 FK 条件已存在，此处自动跳过。
        for bk_field, _ in bk_values:
            meaning = (getattr(bk_field.semantics, 'meaning', '') or '').lower()
            scope_fk_map = {
                '产品内唯一': ['product_id', 'parent_id'],
                'product内唯一': ['product_id', 'parent_id'],
                'product 内唯一': ['product_id', 'parent_id'],
                '父对象内唯一': ['parent_id'],
                '客户内唯一': ['customer_id', 'client_id'],
                '租户内唯一': ['tenant_id'],
            }
            for keyword, fk_candidates in scope_fk_map.items():
                if keyword in meaning or keyword.lower() in meaning:
                    for fk_id in fk_candidates:
                        fk_field = next((x for x in meta_object.fields if x.id == fk_id), None)
                        if fk_field:
                            fk_value = data.get(fk_field.id)
                            if fk_value is not None and f"{fk_field.db_column} = ?" not in where_clauses:
                                where_clauses.append(f"{fk_field.db_column} = ?")
                                params.append(fk_value)
                    break

        query = f"SELECT id FROM {meta_object.table_name} WHERE {' AND '.join(where_clauses)}"
        if exclude_id:
            query += " AND id != ?"
            params.append(exclude_id)

        try:
            cursor = self.ds.execute(query, tuple(params))
            row = cursor.fetchone()
            if row:
                field_names = "、".join([f.name for f, v in bk_values])
                value_str = " + ".join([v for f, v in bk_values])
                if group.source == SOURCE_ALTERNATIVE:
                    i18n_key = "validation.object.alternative_key_duplicate"
                    msg_params = {"key_name": group.key_id, "values": value_str}
                elif len(bk_values) == 1:
                    i18n_key = "validation.object.business_key_single"
                    msg_params = {
                        "field_name": bk_values[0][0].name,
                        "value": bk_values[0][1],
                    }
                else:
                    i18n_key = "validation.object.business_key_composite"
                    msg_params = {"field_names": field_names, "values": value_str}
                return ValidationDetail(
                    rule=("alternative_key_duplicate"
                          if group.source == SOURCE_ALTERNATIVE
                          else "business_key_composite"),
                    message=ValidationMessageRegistry.get(i18n_key, **msg_params),
                    i18n_key=i18n_key,
                    params=msg_params,
                )
        except Exception:
            pass
        return None

    def _check_unique_indexes(self, meta_object: 'MetaObject', data: Dict[str, Any],
                               exclude_id: Any = None) -> List[ValidationDetail]:
        indexes = getattr(meta_object, 'indexes', None)
        if not indexes:
            return []
        errors = []
        for index in indexes:
            # 兼容两种形式: dict (原始 yaml) / MetaIndex 对象 (parse_index 解析后)
            if isinstance(index, dict):
                index_type_str = index.get('type', '')
                index_fields = index.get('fields', [])
                index_name = index.get('name', 'unknown')
                # 兼容 partial(unique=true) 的 YAML 写法
                is_unique = index_type_str == 'unique' or bool(index.get('unique'))
                index_condition = (index.get('condition') or '').strip()
            else:
                # MetaIndex 对象: index_type 可能是 enum 或 str
                idx_type = getattr(index, 'index_type', None)
                idx_type_value = getattr(idx_type, 'value', idx_type)
                index_fields = list(getattr(index, 'fields', []) or [])
                index_name = getattr(index, 'name', '') or 'unknown'
                is_unique = (
                    idx_type_value == 'unique'
                    or getattr(index, 'unique', False)
                )
                index_condition = (getattr(index, 'condition', '') or '').strip()

            if not is_unique:
                continue
            if not index_fields:
                continue

            # [FIX BUG-V053 2026-07-10 dev agent] 区分"单字段 bk index"vs"复合 bk+scope index"
            # 原因: 之前 is_bk_index 跳过逻辑把所有"含 bk 字段"的 unique index 都跳过了
            #       包括复合 (version_id, code) 这种业务上需要校验的 index
            # 修复: 仅当 index 的所有字段都是 bk (即"单字段 bk")时才跳过
            #       复合 bk+scope (如 (version_id, code)) 应参与校验
            bk_fields_in_index = sum(
                1 for idx_f in index_fields
                if any(
                    _is_business_key_field(meta_object, f) and f.id == idx_f
                    for f in meta_object.fields
                )
            )
            is_pure_bk_index = bk_fields_in_index == len(index_fields)
            if is_pure_bk_index:
                # 单字段 bk 跳过 (如 user.username) - 历史脏数据保护
                continue

            where_clauses = []
            params = []
            all_present = True
            for idx_field in index_fields:
                value = data.get(idx_field)
                # [FIX BUG-V053 2026-07-10] 空字符串视为"未设置" (跟 None 同等)
                # 原因: yaml field.default='' 让 import 时 record['relation_code']='' (空)
                # 但实际语义是"历史字段, 由 relation_type 替代", 应让"空"表示"不参与唯一性"
                if value is None or (isinstance(value, str) and value == ''):
                    all_present = False
                    break
                where_clauses.append(f"{idx_field} = ?")
                params.append(value)

            if not all_present:
                continue

            # [FIX] partial 唯一索引必须带上声明式 WHERE 条件，
            # 否则「target_schedule_id IS NULL / IS NOT NULL」两条索引互相误判冲突。
            if index_condition:
                where_clauses.insert(0, f"({index_condition})")

            query = f"SELECT id FROM {meta_object.table_name} WHERE {' AND '.join(where_clauses)}"
            if exclude_id:
                query += " AND id != ?"
                params.append(exclude_id)

            try:
                cursor = self.ds.execute(query, tuple(params))
                row = cursor.fetchone()
                if row:
                    # 将技术 field ID 解析为用户友好的字段名
                    resolved_names = []
                    for idx_field in index_fields:
                        f = next((x for x in meta_object.fields if x.id == idx_field), None)
                        resolved_names.append(f.name if f and f.name else idx_field)
                    field_names = "、".join(resolved_names)
                    # index_name 改用 description 友好描述，避免暴露技术索引名
                    index_display = ""
                    if isinstance(index, dict):
                        index_display = index.get('description', '') or index_name
                    else:
                        index_display = getattr(index, 'description', '') or index_name
                    errors.append(ValidationDetail(
                        rule="index_unique",
                        message=ValidationMessageRegistry.get("validation.object.index_unique",
                                                               index_name=index_display, field_names=field_names),
                        i18n_key="validation.object.index_unique",
                        params={"index_name": index_display, "field_names": field_names}
                    ))
            except Exception:
                pass
        return errors
