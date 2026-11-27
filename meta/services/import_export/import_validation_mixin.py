# -*- coding: utf-8 -*-
"""[MODULE] 导入校验链路 Mixin

[DESCRIPTION] P1-③ 第 8 批从 import_export_service.py 抽离，供 ImportExportService 继承。
包含 Sheet 名→对象类型映射、导入数据整体校验、枚举值校验等 3 个方法。
"""
import logging
from typing import Any, Dict, List, Optional

from meta.core.models import registry

logger = logging.getLogger('meta.services.import_export_service')


class ImportValidationMixin:
    """Excel 导入数据校验链路。"""

    def _sheet_name_to_object_type(self, sheet_name: str) -> Optional[str]:
        """将Sheet名称转换为对象类型"""
        for obj_id in registry.list_objects():
            obj = registry.get(obj_id)
            if obj and obj.name == sheet_name:
                return obj_id
        return None

    def _validate_sheets(self, sheets: List[Dict[str, Any]], context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """校验导入数据

        校验规则：
        1. business_key 字段必填（新增时）
        2. business_key 值不能重复（在当前版本内）
        3. 父对象 business_key（如 code）必须存在（数据库或当前Excel中）
        """

        context = context or {}
        version_id = context.get('version_id')
        logger.info(f"[Validate] 开始校验，版本ID: {version_id}")

        valid_count = 0
        invalid_count = 0
        errors = []
        warnings = []  # [NEW v1.2.16 2026-06-20] 与 errors 区分

        # [SYMBOL] 第一步：收集所有即将导入的业务键，建立索引
        # 格式: {object_type: {bk_field_id: set of values}}
        importing_bk_values: Dict[str, Dict[str, set]] = {}

        for sheet in sheets:
            obj = registry.get(sheet["object_type"])
            if not obj:
                continue

            # 获取业务键字段
            bk_fields = []
            for f in obj.fields:
                if getattr(f.semantics, 'business_key', False):
                    is_virtual = f.storage.value == 'virtual' or getattr(f.semantics, 'virtual', False)
                    import_visible = getattr(f.semantics, 'import_visible', True)
                    if not is_virtual and import_visible:
                        bk_fields.append(f)

            if not bk_fields:
                continue

            # 收集该对象类型的所有业务键值
            if obj.id not in importing_bk_values:
                importing_bk_values[obj.id] = {}

            for row in sheet.get("preview_rows", []):
                record = dict(zip(sheet["columns"], row))

                if len(bk_fields) == 1:
                    # 单业务键
                    # [SYMBOL] 尝试多种方式获取值：中文列名、英文列名、字段ID
                    bk_value = None
                    bk_field = bk_fields[0]

                    # 首先尝试字段的 name 属性
                    if bk_field.name and bk_field.name in record:
                        bk_value = record[bk_field.name]
                    # 然后尝试字段的 ID
                    elif bk_field.id and bk_field.id in record:
                        bk_value = record[bk_field.id]
                    # 最后遍历 record 的 key 查找中文列名
                    else:
                        for key in record.keys():
                            if key in ['编码', '名称', 'code', bk_field.name, bk_field.id]:
                                bk_value = record[key]
                                break

                    if bk_value and str(bk_value).strip():
                        bk_value_str = str(bk_value).strip()
                        if bk_field.id not in importing_bk_values[obj.id]:
                            importing_bk_values[obj.id][bk_field.id] = set()
                        importing_bk_values[obj.id][bk_field.id].add(bk_value_str)
                        # [SYMBOL] 添加调试日志
                        logger.info(f"[Validate] 索引收集: {obj.id}.{bk_field.id} = {bk_value_str} (key={bk_field.name}/{bk_field.id})")
                else:
                    # 组合业务键
                    bk_values = []
                    all_empty = True
                    for bk_field in bk_fields:
                        bk_value = record.get(bk_field.name) or record.get(bk_field.id)
                        if bk_value and str(bk_value).strip():
                            all_empty = False
                            bk_values.append(str(bk_value).strip())
                        else:
                            bk_values.append("")

                    if not all_empty:
                        composite_key = "||".join(bk_values)
                        if 'composite' not in importing_bk_values[obj.id]:
                            importing_bk_values[obj.id]['composite'] = {}
                        if obj.id not in importing_bk_values[obj.id]['composite']:
                            importing_bk_values[obj.id]['composite'][obj.id] = set()
                        importing_bk_values[obj.id]['composite'][obj.id].add(composite_key)

        logger.info(f"[Validate] 收集到的待导入业务键: {importing_bk_values.keys()}")

        for sheet in sheets:
            obj = registry.get(sheet["object_type"])
            if not obj:
                continue
            
            # 获取可用于导入的业务关键字字段（支持组合键）
            # 条件：business_key=true, NOT virtual, import_visible != false
            bk_fields = []
            for f in obj.fields:
                if getattr(f.semantics, 'business_key', False):
                    is_virtual = f.storage.value == 'virtual' or getattr(f.semantics, 'virtual', False)
                    import_visible = getattr(f.semantics, 'import_visible', True)
                    if not is_virtual and import_visible:
                        bk_fields.append(f)
            
            existing_composite_keys = set()
            
            # 检查是否有操作模式列
            op_mode_idx = None
            columns = sheet.get("columns", [])
            if "操作模式" in columns:
                op_mode_idx = columns.index("操作模式")
            
            for idx, row in enumerate(sheet.get("preview_rows", [])):
                row_num = idx + 2
                record = dict(zip(sheet["columns"], row))
                
                # 确定当前行的操作模式
                # [FIX 2026-06-08] 默认值统一为 "create"，与 _import_sheet (L4350) 对齐。
                # 之前默认 "update" 会导致：用户留空时 _validate_sheets 走 update 路径（跳过 BK 必填检查），
                # 而 _import_sheet 走 create 路径（调用 create() 但 BK 没填）→ 预览通过但执行失败。
                operation_mode = "create"  # 默认是新增模式
                if op_mode_idx is not None and op_mode_idx < len(row):
                    op_value = row[op_mode_idx]
                    if op_value:
                        # [SSOT 2026-06-08] 使用 _parse_operation_mode_from_label 统一解析
                        parsed = self._parse_operation_mode_from_label(op_value)
                        if parsed is not None:
                            operation_mode = parsed
                
                # 只有新增和更新模式才验证必填字段
                should_validate_required = operation_mode in ["create", "update"]
                
                # 构建列名到字段的映射
                column_to_field = {}
                for field in obj.fields:
                    column_to_field[field.name] = field
                    column_to_field[field.id] = field
                
                # 层级字段的列名映射（如"领域编码" -> domain_id 字段）
                parent_object = obj.parent_object
                current_for_hierarchy = obj
                while parent_object:
                    parent_obj = registry.get(parent_object)
                    if parent_obj:
                        parent_key_field_id = "{0}_id".format(parent_object)
                        parent_key_field = current_for_hierarchy.get_field(parent_key_field_id)
                        if parent_key_field:
                            # 层级字段的列名是 "{父对象名称}编码" 和 "{父对象名称}名称"
                            code_header = "{0}编码".format(parent_obj.name)
                            column_to_field[code_header] = parent_key_field
                            name_header = "{0}名称".format(parent_obj.name)
                            column_to_field[name_header] = parent_key_field
                    parent_obj_instance = registry.get(parent_object)
                    if parent_obj_instance:
                        parent_object = parent_obj_instance.parent_object
                        current_for_hierarchy = parent_obj_instance
                    else:
                        break
                
                for field in obj.fields:
                    # 跳过系统字段和上下文字段（这些由系统自动填充）
                    if field.id == 'id' and field.required and getattr(field.semantics, 'meaning', '').find('自增主键') >= 0:
                        continue  # ID 字段是自增主键，导入时自动生成，不验证
                    
                    if getattr(field.semantics, 'readonly_always', False):
                        continue  # readonly_always 字段不验证（从上下文带入）
                    
                    if getattr(field.semantics, 'context_field', False):
                        continue  # 上下文字段不验证（从上下文带入）
                    
                    # 跳过可以通过 resolve_from_field 解析的字段
                    # 借鉴 SAP @ObjectModel.foreignKey.association 注解
                    resolve_from = getattr(field.semantics, 'resolve_from_field', None)
                    resolve_to = getattr(field.semantics, 'resolve_to_object', None)
                    if not resolve_from or not resolve_to:
                        vh = self._get_value_help(field)
                        if vh:
                            vh_source = getattr(vh, 'source', None)
                            if vh_source and getattr(vh_source, 'type', None) == 'bo':
                                resolve_to = getattr(vh_source, 'target_bo', None)
                                code_field = getattr(vh_source, 'code_field', None) or 'code'
                                if code_field and code_field != field.id:
                                    resolve_from = code_field
                    if resolve_from and resolve_to:
                        # 检查源字段是否有值
                        # record 的 key 可能是中文字段名或字段 ID
                        source_field = obj.get_field(resolve_from)
                        source_value = None
                        if source_field:
                            source_value = record.get(source_field.name) or record.get(resolve_from)
                        else:
                            source_value = record.get(resolve_from)
                        if source_value:
                            continue  # 可以通过源字段解析，跳过必填验证
                    
                    # 检查是否必填：mandatory / business_key / parent_key
                    # 注意：更新模式下 parent_key 字段不验证必填（保留原值）
                    is_parent_key_field = getattr(field.semantics, 'parent_key', False)
                    is_business_key_field = getattr(field.semantics, 'business_key', False)
                    is_required = (
                        getattr(field.semantics, 'mandatory', False)
                        or (is_parent_key_field and operation_mode == "create")
                        or (is_business_key_field and operation_mode == "create")
                    )
                    # [FIX 2026-06-17] 如果 business_key 字段为空但对象有 key_template
                    # 且 user_editable 不是 'manual'（即允许自动生成），则不应报必填错误
                    # 例: relationship 的 code 字段，key_template pattern="{source_code}-{target_code}-{SEQ:2}"
                    # 用户留空 code 时，KeyTemplateInterceptor 会自动生成
                    if is_required and is_business_key_field and operation_mode == "create":
                        kt_info = self._get_key_template_info(obj)
                        # [DEBUG] 临时日志
                        if field.id == 'code' and obj.id == 'business_object':
                            with open(r'd:\filework\excel-to-diagram\debug_kt.log', 'a', encoding='utf-8') as _dbg_f:
                                _dbg_f.write(f'[KT] obj={obj.id} field={field.id} is_required={is_required} is_bk={is_business_key_field} op={operation_mode} kt_info={kt_info}\n')
                        if kt_info.get('enabled') and kt_info.get('user_editable') != 'manual':
                            is_required = False
                    # [FIX 2026-06-16 BMRD] 如果 context 中已经传入了 product_id / version_id,
                    # 则产品→版本链路上所有 parent_key / business_key 字段的必填验证都应跳过.
                    # 因为 context 已经确定了顶层范围, 整条链路会从数据库自动填充.
                    if operation_mode == "create" and context:
                        # 顶层 product + version 都已确定: 跳过整条链路
                        if context.get('product_id') and context.get('version_id'):
                            is_required = False
                        # 只有 version_id: 跳过 product 链路上版本及其下游所有字段
                        elif context.get('version_id') and (
                            field.id in ('version_id', 'version_code', 'version_name',
                                         'domain_id', 'domain_code', 'domain_name',
                                         'sub_domain_id', 'sub_domain_code', 'sub_domain_name',
                                         'service_module_id', 'service_module_code', 'service_module_name',
                                         'product_id', 'product_code', 'product_name',
                                         'source_bo_code', 'target_bo_code',
                                         'source_code', 'target_code',
                                         'source_bo_id', 'target_bo_id',
                                         'source_bo_name', 'target_bo_name')
                        ):
                            is_required = False
                    
                    if should_validate_required and is_required:
                        # 尝试多种方式获取值：直接用列名或通过 column_to_field 映射
                        value = None
                        # 先尝试 field.name 和 field.id
                        value = record.get(field.name) or record.get(field.id)
                        # 如果没找到，遍历 record 的 key 看是否映射到当前 field
                        if value is None or value == "":
                            for col_name in record.keys():
                                mapped_field = column_to_field.get(col_name)
                                if mapped_field == field:
                                    value = record[col_name]
                                    break
                        
                        if value is None or value == "":
                            field_label = field.name or field.id
                            meaning = getattr(field.semantics, 'meaning', field_label)
                            errors.append({
                                "sheet": sheet["name"],
                                "row": row_num,
                                "operation": operation_mode,  # [FIX v1.2.18f] 前端 UI 显示需要操作模式
                                "field": field_label,
                                "value": "",
                                "error": f"{meaning} 不能为空"
                            })
                            invalid_count += 1
                    
                    enum_type_ref = getattr(field.semantics, 'enum_type_ref', None) or (
                        hasattr(field, 'ui') and getattr(field.ui, 'enum_type', None)
                    )
                    if not enum_type_ref:
                        enum_type_ref = self._get_enum_type_id_from_value_help(field)
                    if enum_type_ref and should_validate_required:
                        field_value = record.get(field.name) or record.get(field.id)
                        if field_value and str(field_value).strip():
                            field_value_str = str(field_value).strip()
                            # [BUG-V040 2026-07-04] 把当前 field 作为 meta_field 传过去,
                            # 让 _validate_enum_value 走 validate_enum_value_with_field 路径,
                            # 兼容 schema inline enum_values (例 user.status 无 DB seed).
                            if not self._validate_enum_value(enum_type_ref, field_value_str, meta_field=field):
                                field_label = field.name or field.id
                                errors.append({
                                    "sheet": sheet["name"],
                                    "row": row_num,
                                    "operation": operation_mode,  # [FIX v1.2.18f]
                                    "field": field_label,
                                    "value": field_value_str,
                                    "error": f"【枚举值无效】'{field_value_str}' 不是有效的 {field_label}，请检查枚举值配置"
                                })
                                invalid_count += 1
                
                if bk_fields:
                    # 构建组合业务键值
                    bk_values = []
                    all_bk_empty = True
                    for bk_field in bk_fields:
                        bk_value = record.get(bk_field.name) or record.get(bk_field.id)
                        if bk_value is not None and str(bk_value).strip() != "":
                            all_bk_empty = False
                            bk_values.append(str(bk_value).strip())
                        else:
                            bk_values.append("")
                    
                    composite_key = "||".join(bk_values)
                    
                    if all_bk_empty:
                        if operation_mode == "create":
                            # [FIX 2026-06-17] 如果对象有 key_template 且 enabled + auto_suggest，
                            # 则 business_key 为空时不应报必填错误，改为 warning
                            # 例: business_object 的 code 字段，pattern="{service_module_code}{SEQ:2}"
                            kt_info = self._get_key_template_info(obj)
                            if kt_info.get('enabled') and kt_info.get('auto_suggest'):
                                # [FIX v1.2.16 2026-06-20] key_template 可以自动生成, 推到 warnings 数组
                                # 而不是混进 errors (前端只显示 errors, 会让用户以为是错误)
                                bk_field_names = "、".join([f.name for f in bk_fields])
                                warnings.append({
                                    "sheet": sheet["name"],
                                    "row": row_num,
                                    "field": bk_field_names,
                                    "value": "",
                                    "error": f"【业务关键字】{bk_field_names}为空，将由编码模板自动生成",
                                    "severity": "warning"
                                })
                                # warning 不计入 invalid_count，不阻止导入
                            else:
                                bk_field_names = "、".join([f.name for f in bk_fields])
                                errors.append({
                                    "sheet": sheet["name"],
                                    "row": row_num,
                                    "operation": operation_mode,  # [FIX v1.2.18f]
                                    "field": bk_field_names,
                                    "value": "",
                                    "error": "【业务关键字】新增必填"
                                })
                                invalid_count += 1
                    else:
                        if composite_key in existing_composite_keys:
                            bk_field_names = "、".join([f.name for f in bk_fields])
                            composite_value = composite_key.replace("||", " + ")
                            # [NEW v1.2.14 2026-06-19] 单字段时不显示"组合"
                            if len(bk_fields) == 1:
                                bk_value = bk_values[0] if bk_values else ""
                                error_msg = f"【业务关键字】{bk_field_names} 值重复：{bk_value}"
                            else:
                                error_msg = f"【业务关键字】组合值重复：{composite_value}"
                            errors.append({
                                "sheet": sheet["name"],
                                "row": row_num,
                                "operation": operation_mode,  # [FIX v1.2.18f]
                                "field": bk_field_names,
                                "value": composite_value,
                                "error": error_msg
                            })
                            invalid_count += 1
                        else:
                            existing_composite_keys.add(composite_key)
                            # 检查组合键是否已存在于数据库（考虑版本）
                            if len(bk_fields) == 1:
                                existing_record = self._find_by_key(sheet["object_type"], bk_fields[0].id, bk_values[0], version_id)
                            else:
                                existing_record = self._find_by_composite_key(sheet["object_type"], bk_fields, bk_values, version_id)
                            if existing_record:
                                if operation_mode == "create":
                                    bk_field_names = "、".join([f.name for f in bk_fields])
                                    version_hint = f" (版本ID: {version_id})" if version_id else " (所有版本)"
                                    composite_value = composite_key.replace("||", " + ")
                                    # [NEW v1.2.14 2026-06-19] 单字段时不显示"组合"
                                    if len(bk_fields) == 1:
                                        bk_value = bk_values[0] if bk_values else ""
                                        error_msg = f"【业务关键字】{bk_field_names} 值已存在：{bk_value}{version_hint}"
                                    else:
                                        error_msg = f"【业务关键字】组合值已存在：{composite_value}{version_hint}"
                                    errors.append({
                                        "sheet": sheet["name"],
                                        "row": row_num,
                                        "operation": operation_mode,  # [FIX v1.2.18f]
                                        "field": bk_field_names,
                                        "value": composite_value,
                                        "error": error_msg
                                    })
                                    invalid_count += 1
                                    logger.warning(f"[Validate] 业务键冲突: {composite_key} (版本ID: {version_id})")

                # [SYMBOL] 引用完整性检查 - 检查所有外键引用
                # 包括通过 resolve_from_field 引用其他对象的字段
                for field in obj.fields:
                    # 检查是否有 resolve_from_field 和 resolve_to_object 语义
                    resolve_to = getattr(field.semantics, 'resolve_to_object', None)
                    resolve_from = getattr(field.semantics, 'resolve_from_field', None)

                    # 如果字段本身有 resolve_to_object，说明它是通过 ID 引用
                    # 如果字段有 resolve_from_field，说明它是引用源字段（如 source_code 引用 business_object）
                    if resolve_to:
                        # 获取源字段的值
                        source_field = None
                        if resolve_from:
                            # 通过 resolve_from_field 获取源字段
                            source_field = obj.get_field(resolve_from)
                            if not source_field:
                                source_field = obj.get_field_by_name(resolve_from)
                        else:
                            # 直接使用当前字段
                            source_field = field

                        if source_field:
                            # 从 record 中获取值
                            source_value = record.get(source_field.name) or record.get(source_field.id)

                            if source_value and str(source_value).strip():
                                # 检查被引用的对象是否存在
                                source_value_str = str(source_value).strip()

                                # 获取引用对象的业务键字段
                                ref_obj = registry.get(resolve_to)
                                if ref_obj:
                                    # [SYMBOL] 收集用于导入的 business_key 字段（与索引收集的逻辑一致）
                                    ref_bk_fields = []
                                    for rf in ref_obj.fields:
                                        if getattr(rf.semantics, 'business_key', False):
                                            # [SYMBOL] 过滤 virtual 和 import_visible 字段（与索引收集逻辑一致）
                                            is_virtual = getattr(rf, 'storage', None) and rf.storage.value == 'virtual' or getattr(rf.semantics, 'virtual', False)
                                            import_visible = getattr(rf.semantics, 'import_visible', True)
                                            if not is_virtual and import_visible:
                                                ref_bk_fields.append(rf)

                                    if ref_bk_fields:
                                        # [SYMBOL] 在数据库中查找被引用的对象
                                        ref_record = None
                                    if len(ref_bk_fields) == 1:
                                        ref_record = self._find_by_key(resolve_to, ref_bk_fields[0].id, source_value_str, version_id)
                                    else:
                                        ref_record = self._find_by_composite_key(resolve_to, ref_bk_fields, [source_value_str], version_id)

                                    # [SYMBOL] 如果数据库中没有，检查是否在即将导入的数据中
                                    in_importing = False
                                    if not ref_record:
                                        logger.info(f"[Validate] 数据库中未找到 {source_value_str}，检查即将导入的索引...")
                                        logger.info(f"[Validate] importing_bk_values keys: {list(importing_bk_values.keys())}")

                                        if resolve_to in importing_bk_values:
                                            ref_obj_data = importing_bk_values[resolve_to]
                                            logger.info(f"[Validate] 找到引用对象的索引, ref_obj_data keys: {list(ref_obj_data.keys())}")

                                            if len(ref_bk_fields) == 1:
                                                bk_field_id = ref_bk_fields[0].id
                                                logger.info(f"[Validate] 查询字段: {bk_field_id}")

                                                if bk_field_id in ref_obj_data:
                                                    values = ref_obj_data[bk_field_id]
                                                    logger.info(f"[Validate] 索引中的值数量: {len(values)}")
                                                    if source_value_str in values:
                                                        in_importing = True
                                                        logger.info(f"[Validate] [OK] 在即将导入的数据中找到 {source_value_str}")
                                                    else:
                                                        logger.info(f"[Validate] [X] 索引中不包含 {source_value_str}")
                                                        logger.info(f"[Validate] 索引中的部分值: {list(values)[:5]}")
                                                else:
                                                    logger.info(f"[Validate] 引用 {source_value_str} 在即将导入的数据中找到")

                                        if not ref_record and not in_importing:
                                            field_label = source_field.name or source_field.id
                                            version_info = f"(版本ID: {version_id})" if version_id else ""
                                            error_msg = f"【引用完整性】引用的 {ref_obj.name} '{source_value_str}' 不存在 {version_info}"
                                            hint = f"请先导入 {ref_obj.name} 数据，或检查业务键 '{source_value_str}' 是否正确"
                                            errors.append({
                                                "sheet": sheet["name"],
                                                "row": row_num,
                                                "operation": operation_mode,  # [FIX v1.2.18f]
                                                "field": field_label,
                                                "value": source_value_str,
                                                "error": error_msg,
                                                "hint": hint
                                            })
                                            invalid_count += 1
                                            logger.warning(f"[Validate] 引用完整性错误: {obj.name}.{field_label} -> {resolve_to}.{source_value_str} (版本ID: {version_id})")

                # [FIX 2026-07-10] 关系对象"源+目标+类型+方向"重复检查降级为 warning (Preview阶段)
                # 背景: 业务上允许同一对 src+tgt 存在多条不同方向/类型的关系
                #   所以导入时遇到重复组合只告警, 不阻止保存
                # Preview 阶段 record 中 FK 字段尚未解析, 直接从 row 取 code 查重
                if sheet["object_type"] == "relationship":
                    src_code_idx = -1
                    tgt_code_idx = -1
                    type_idx = -1
                    dir_idx = -1
                    for i, h in enumerate(sheet.get("columns", [])):
                        hs = str(h) if h else ""
                        if "源业务对象编码" in hs or hs == "source_code":
                            src_code_idx = i
                        elif "目标业务对象编码" in hs or hs == "target_code":
                            tgt_code_idx = i
                        elif "关系类型" in hs and "方向" not in hs:
                            type_idx = i
                        elif hs == "方向" or hs == "relation_direction":
                            dir_idx = i

                    if src_code_idx >= 0 and tgt_code_idx >= 0 and src_code_idx < len(row) and tgt_code_idx < len(row):
                        src_v = row[src_code_idx]
                        tgt_v = row[tgt_code_idx]
                        if src_v and tgt_v:
                            src_code_val = str(src_v).split(' - ')[0].strip()
                            tgt_code_val = str(tgt_v).split(' - ')[0].strip()
                            type_val = None
                            dir_val = None
                            if type_idx >= 0 and type_idx < len(row) and row[type_idx]:
                                type_val = str(row[type_idx]).split(' - ')[0].strip()
                            if dir_idx >= 0 and dir_idx < len(row) and row[dir_idx]:
                                dir_val = str(row[dir_idx]).split(' - ')[0].strip()

                            try:
                                dup_q = f"""SELECT r.id, r.code FROM {obj.table_name} r
                                    JOIN business_objects src ON r.source_bo_id = src.id
                                    JOIN business_objects tgt ON r.target_bo_id = tgt.id
                                    WHERE r.version_id = ? AND src.code = ? AND tgt.code = ?"""
                                dup_p = [version_id, src_code_val, tgt_code_val]
                                if type_val:
                                    dup_q += " AND r.relation_type = ?"
                                    dup_p.append(type_val)
                                if dir_val:
                                    dup_q += " AND r.relation_direction = ?"
                                    dup_p.append(dir_val)
                                dup_c = self.data_source.execute(dup_q, tuple(dup_p))
                                dup_r = dup_c.fetchone()
                                if dup_r:
                                    warnings.append({
                                        "sheet": sheet["name"],
                                        "row": row_num,
                                        "field": "关系组合",
                                        "value": f"{src_code_val}->{tgt_code_val} ({type_val or '-'}, {dir_val or '-'})",
                                        "message": f"【重复关系告警】已存在相同 源+目标+类型+方向 的关系 (code={dup_r[1]}, id={dup_r[0]}), 但仍会创建新记录",
                                        "severity": "warning"
                                    })
                            except Exception as e:
                                logger.warning(f"[Validate-Preview] 关系重复检测异常: {e}")
                
                # [FIX FR-004] addability 检查：新增模式下验证 addability 条件
                # 避免预览通过但执行时被 manage_service.create() 的 addability 拒绝
                if operation_mode == "create":
                    try:
                        if not self.manage_service.check_can_add(sheet["object_type"], record):
                            obj_name = obj.name or sheet["object_type"]
                            errors.append({
                                "sheet": sheet["name"],
                                "row": row_num,
                                "field": "操作模式",
                                "value": operation_mode,
                                "error": f"【新增限制】{obj_name} 当前不满足新增条件（addability 规则），无法新增"
                            })
                            invalid_count += 1
                            continue  # 跳过后续 valid_count
                    except Exception as e:
                        logger.warning(f"[FR-004] addability 检查异常: {e}")

                valid_count += 1
        
        return {
            "valid_count": valid_count,
            "invalid_count": invalid_count,
            "errors": errors[:200],
            "warnings": warnings[:20]  # [NEW v1.2.16 2026-06-20] 区分 warnings
        }

    def _validate_enum_value(self, enum_type_id: str, code: str, meta_field=None) -> bool:
        """验证枚举值是否有效

        [FR-006] 委托到 enum_resolver.validate_enum_value
        [FIX 2026-06-16 BMRD] 如果 value 是 "CODE - LABEL" 格式 (从下拉框选择的值),
        先拆解成 CODE 再验证, 避免 "REFERENCES - 引用" 整个字符串被传过去.
        [FIX BUG-V040 2026-07-04] 增加 meta_field 参数: 优先查 inline enum_values 兼容
        schema 内联枚举 (例 user.yaml status: [active, inactive, locked] 无 DB seed)
        """
        code = self._parse_enum_display_to_code(code)
        # [BUG-V040 2026-07-04] 如果有 meta_field 上下文, 委托给 inline-aware 验证
        if meta_field is not None:
            from meta.core.enum_resolver import validate_enum_value_with_field
            return validate_enum_value_with_field(meta_field, code, self.data_source)
        # 否则用原 DB-only 验证 (向后兼容测试和现有调用方)
        from meta.core.enum_resolver import validate_enum_value
        return validate_enum_value(enum_type_id, code, self.data_source)
