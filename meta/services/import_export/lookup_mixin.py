"""导入查找 / 导入写入方法集合（从 import_export_service.py 拆出的纯结构迁移）。

本模块只承载 ImportExportService 中「导入查找 / 导入写入」这一组方法，
方法体、docstring、缩进与注释均为原样搬移，运行时行为与原类内定义一致；
ImportExportService 通过继承获得这些方法。
"""

import logging
from typing import Any, Dict, List, Optional

from meta.core.models import ImportExportConfig, registry
from meta.services.manage_service import CreateRequest, DeleteRequest, UpdateRequest
from meta.services.query_service import QueryCondition, SearchRequest

# logger 名称与原 import_export_service 模块保持一致，保证日志路由不变
logger = logging.getLogger('meta.services.import_export_service')


class ImportLookupMixin:

    def _get_business_key_fields(self, object_type: str) -> List:
        """获取对象的业务键字段列表（支持组合键）

        [FR-011] 委托到 MetaObject.get_business_key_fields()。
        """
        obj = registry.get(object_type)
        if not obj:
            return []
        return obj.get_business_key_fields()

    def _find_existing_record(self, object_type: str, record: Dict[str, Any],
                               version_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
        """根据业务键或conflict_key查找现有记录（支持组合键）

        Args:
            object_type: 对象类型
            record: 记录数据
            version_id: 版本ID，如果指定则只在该版本内查找
        """
        obj = registry.get(object_type)
        conflict_key = ""
        if obj and obj.import_export and obj.import_export.conflict_key:
            conflict_key = obj.import_export.conflict_key

        if conflict_key:
            # [P1-10 2026-11-21] 支持逗号分隔组合键（如 negotiation_id, line_no）。
            conflict_fields = [
                part.strip() for part in str(conflict_key).split(',')
                if part.strip()]
            if len(conflict_fields) > 1:
                existing = self._find_by_conflict_values(
                    object_type, conflict_fields, record, version_id)
                if existing:
                    return existing
                return self._find_by_unique_index(object_type, record, version_id)
            key_value = record.get(conflict_key)
            if key_value is not None:
                return self._find_by_key(object_type, conflict_key, key_value, version_id)
            # [FIX BUG-V053b 2026-07-10] conflict_key 也为空时, 回退用 unique index 查找
            return self._find_by_unique_index(object_type, record, version_id)

        bk_fields = self._get_business_key_fields(object_type)

        if not bk_fields:
            record_id = record.get('id')
            if record_id is not None:
                return self._find_by_id(object_type, record_id)
            return None

        if len(bk_fields) == 1:
            key_value = record.get(bk_fields[0].id)
            # [FIX BUG-V053b 2026-07-10] key 为空时回退用 unique index 查找
            #   场景: relationship.code 是 business_key, 但 Excel 没填 code (由 key_template 自动生成)
            #   重复导入时 record.code='', _find_by_key 返回 None, 走 create 分支
            #   但实际记录已存在 → unique index 冲突
            #   修复: code 为空时改用 (source_bo_id, target_bo_id, relation_type, version_id) 查找
            if key_value is None or (isinstance(key_value, str) and not key_value.strip()):
                existing = self._find_by_unique_index(object_type, record, version_id)
                if existing:
                    return existing
                return None
            # [SYMBOL] 传入 version_id，只在指定版本内查找
            return self._find_by_key(object_type, bk_fields[0].id, key_value, version_id)
        else:
            key_values = []
            for bk_field in bk_fields:
                key_values.append(record.get(bk_field.id))

            if all(v is None or (isinstance(v, str) and not v.strip()) for v in key_values):
                # 组合键也全为空, 同样回退到 unique index
                existing = self._find_by_unique_index(object_type, record, version_id)
                if existing:
                    return existing
                return None

            # [SYMBOL] 传入 version_id，只在指定版本内查找
            return self._find_by_composite_key(object_type, bk_fields, key_values, version_id)

    def _find_by_conflict_values(self, object_type: str, fields: List[str],
                                 record: Dict[str, Any],
                                 version_id: Optional[int] = None):
        """按逗号分隔的组合冲突键查找现有记录（P1-10 导入 upsert）。

        组合键任一为空时返回 None，交由调用方回退到唯一索引查找。
        """
        try:
            obj_meta = registry.get(object_type)
            if not obj_meta:
                return None
            values = []
            for field_id in fields:
                value = record.get(field_id)
                if (value is None or value == '') and field_id == 'version_id':
                    value = version_id
                if value is None or value == '':
                    return None
                values.append(value)
            where = ' AND '.join('{0} = ?'.format(f) for f in fields)
            sql = 'SELECT * FROM {0} WHERE {1} LIMIT 1'.format(
                obj_meta.table_name, where)
            cursor = self.data_source.execute(sql, tuple(values))
            row = cursor.fetchone()
            if not row:
                return None
            columns = [item[0] for item in cursor.description]
            return dict(zip(columns, row))
        except Exception as exc:  # noqa: BLE001 - 查询失败按未命中处理
            logger.warning(f"[Import] _find_by_conflict_values failed: {exc}")
            return None

    def _find_by_unique_index(self, object_type: str, record: Dict[str, Any],
                              version_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
        """[FIX BUG-V053b 2026-07-10] 用 unique index 字段查找已存在记录

        背景: relationship 等对象的 business_key (code) 在重复导入时为空 (由 key_template 自动生成),
              此时用 code 字段查找会失败, 走 create 分支撞上 unique index。
        修复: 用 unique index 字段 (含 version_id) 查找。

        Returns:
            dict 或 None
        """
        try:
            obj_meta = registry.get(object_type)
            if not obj_meta:
                return None
            indexes = getattr(obj_meta, 'indexes', None) or []
            table_name = obj_meta.table_name

            for index in indexes:
                index_type_str = ''
                index_fields = []
                if isinstance(index, dict):
                    index_type_str = index.get('type', '')
                    if not index_type_str and index.get('unique'):
                        index_type_str = 'unique'
                    index_fields = index.get('fields', [])
                else:
                    idx_type = getattr(index, 'index_type', None)
                    index_type_str = getattr(idx_type, 'value', idx_type) or ''
                    index_fields = list(getattr(index, 'fields', []) or [])

                if index_type_str != 'unique':
                    continue
                if not index_fields:
                    continue

                where_clauses = []
                params = []
                all_present = True
                for idx_field in index_fields:
                    value = record.get(idx_field)
                    if value is None or value == '':
                        # version_id 用传入参数
                        if idx_field == 'version_id' and version_id is not None:
                            value = version_id
                        else:
                            all_present = False
                            break
                    where_clauses.append(f"{idx_field} = ?")
                    params.append(value)

                if not all_present:
                    continue

                query = f"SELECT id, code FROM {table_name} WHERE {' AND '.join(where_clauses)} LIMIT 1"
                cursor = self.data_source.execute(query, tuple(params))
                row = cursor.fetchone()
                if row:
                    # 返回完整记录
                    row_id = row[0]
                    full_query = f"SELECT * FROM {table_name} WHERE id = ?"
                    full_cursor = self.data_source.execute(full_query, (row_id,))
                    full_row = full_cursor.fetchone()
                    if full_row:
                        col_names = [d[0] for d in full_cursor.description]
                        return dict(zip(col_names, full_row))
                    return {'id': row_id, 'code': row[1]}
            return None
        except Exception as e:
            logger.warning(f"[Import] _find_by_unique_index failed: {e}")
            return None

    def _force_cascade_delete(self, parent_type: str, parent_id: Any) -> Dict[str, Any]:
        """[FIX 2026-06-24] 强制 cascade 删除 parent 及其所有子级

        用于 import 流程: 当父级因为 RESTRICT 失败时, 自动 cascade 删子级.
        递归: 对每个子级 (composite relation) 先 cascade 删它的子级, 再删它自己.

        Returns:
            dict: {success: bool, deleted: List[Dict], errors: List[str]}
        """
        from meta.core.models import RelationType, registry
        from meta.services.cascade_service import CascadeService

        deleted = []
        errors = []

        # 1. 收集所有子级 (PARENT_CHILD + COMPOSITION)
        # 用 cascade_service._get_child_types 拿 child types, _get_foreign_key 拿 fk
        cascade_service = CascadeService(self.data_source)
        child_types = cascade_service._get_all_child_types(parent_type)

        # 2. 对每个子级, 先递归删它的子级, 再删它
        for child_type in child_types:
            try:
                fk_field = cascade_service._get_foreign_key(parent_type, child_type)
            except Exception:
                fk_field = f"{parent_type}_id"
            child_records = self.data_source.find(
                self._get_table_name_for_object(child_type),
                {fk_field: parent_id}
            )
            for child_rec in child_records:
                # 递归: 先删子级的子级
                sub_cascade = self._force_cascade_delete(child_type, child_rec['id'])
                if not sub_cascade.get('success'):
                    errors.extend(sub_cascade.get('errors', []))
                # 再删子级本身
                try:
                    child_delete_req = DeleteRequest(object_type=child_type, id=child_rec['id'])
                    child_result = self.manage_service.delete(child_delete_req)
                    if child_result and child_result.success:
                        deleted.append({'object_type': child_type, 'id': child_rec['id']})
                    else:
                        msg = getattr(child_result, 'message', 'unknown') if child_result else 'unknown'
                        errors.append(f"{child_type}({child_rec['id']}): {msg}")
                except Exception as e:
                    errors.append(f"{child_type}({child_rec['id']}): {e}")

        # 3. [FIX 2026-06-24] 删 parent 的 annotation (auxiliary, 不在 hierarchies.yaml 的 child_types)
        # annotation 多态关联 (target_type + target_id) 指向 parent
        # 不删会导致 orphan annotation, 后续 export obj_code 为空
        if parent_type in ('domain', 'sub_domain', 'service_module', 'business_object', 'relationship'):
            anno_records = self.data_source.find('annotations', {'target_type': parent_type, 'target_id': parent_id})
            for anno in anno_records:
                try:
                    anno_delete_req = DeleteRequest(object_type='annotation', id=anno['id'])
                    anno_result = self.manage_service.delete(anno_delete_req)
                    if anno_result and anno_result.success:
                        deleted.append({'object_type': 'annotation', 'id': anno['id']})
                    else:
                        msg = getattr(anno_result, 'message', 'unknown') if anno_result else 'unknown'
                        errors.append(f"annotation({anno['id']}): {msg}")
                except Exception as e:
                    errors.append(f"annotation({anno['id']}): {e}")

        return {'success': len(errors) == 0, 'deleted': deleted, 'errors': errors}

    def _get_table_name_for_object(self, object_type: str) -> str:
        """[FIX 2026-06-24] 从 schema 拿 object_type 对应的 DB 表名"""
        from meta.core.models import registry
        obj = registry.get(object_type)
        if obj and hasattr(obj, 'table_name') and obj.table_name:
            return obj.table_name
        # fallback: 加 s
        return object_type + 's'

    def _delete_record(self, object_type: str, record: Dict[str, Any], config: ImportExportConfig,
                       force_cascade: bool = False) -> Any:
        """删除记录

        Args:
            object_type: 对象类型
            record: 记录数据
            config: ImportExportConfig
            force_cascade: [FIX 2026-06-24] import 流程设为 True,
                如果父级有子级 (cascade_service.before_delete 失败),
                自动 cascade 删子级后再删父级.
                单条 delete 默认 False (保持 RESTRICT 行为, 需要用户显式处理子级).

        Returns:
            ActionResult: manage_service.delete 的返回值, 包含 success/error/message
            调用方根据 success 决定 success_count 还是 failed_count
        """
        # 从record中获取version_id
        version_id = record.get('version_id')
        existing = self._find_existing_record(object_type, record, version_id)

        if existing:
            # [FIX v1.2.41 2026-06-21] 返回 manage_service.delete 的 ActionResult,
            # 让调用方能检查 WriteScopeDenied 等失败
            delete_request = DeleteRequest(object_type=object_type, id=existing["id"])
            result = self.manage_service.delete(delete_request)
            # [FIX 2026-06-24] force_cascade: 如果失败原因是 "存在关联的子对象", 自动 cascade 删子级
            if force_cascade and result is not None and not result.success:
                err_msg = getattr(result, 'message', '') or ''
                if '存在关联的子对象' in err_msg or 'CASCADE_RESTRICT' == getattr(result, 'error', ''):
                    logger.info(f"[Import] force_cascade triggered for {object_type}({existing['id']})")
                    cascade_result = self._force_cascade_delete(object_type, existing["id"])
                    if cascade_result.get('success'):
                        # cascade 删完子级, 再次尝试删父级
                        result = self.manage_service.delete(delete_request)
                    else:
                        # cascade 也失败, 返回原始错误
                        return result
            return result
        else:
            bk_fields = self._get_business_key_fields(object_type)
            obj = registry.get(object_type)
            obj_name = obj.name if obj else object_type
            if bk_fields:
                key_desc = ", ".join(["{0}={1}".format(f.id, record.get(f.id)) for f in bk_fields])
            elif record.get('id') is not None:
                key_desc = "id={0}".format(record.get('id'))
            else:
                # [FIX v1.2.18i 2026-06-20] 无业务键对象(如 annotation)删除时提示需要 ID
                key_desc = "无业务键，{0} 删除需要在 Excel 中填写 ID 列".format(obj_name)
            raise ValueError("要删除的记录不存在: {0}".format(key_desc))

    def _update_record(self, object_type: str, record: Dict[str, Any], config: ImportExportConfig):
        """更新记录（仅更新，不存在则报错）

        Returns:
            ActionResult: manage_service.update 的返回值, 包含 success/error/message
            调用方根据 success 决定 success_count 还是 failed_count
        """
        # 从record中获取version_id
        version_id = record.get('version_id')
        existing = self._find_existing_record(object_type, record, version_id)

        if existing:
            # [FIX v1.2.22 2026-06-20] 返回 manage_service.update 的 ActionResult,
            # 让调用方能检查 WriteScopeDenied 等失败 (之前返回 None 被静默忽略)
            return self.manage_service.update(
                UpdateRequest(object_type=object_type, id=existing["id"], data=record)
            )
        else:
            bk_fields = self._get_business_key_fields(object_type)
            if bk_fields:
                key_desc = ", ".join(["{0}={1}".format(f.id, record.get(f.id)) for f in bk_fields])
            else:
                key_desc = "无业务键"
            raise ValueError("要更新的记录不存在: {0}".format(key_desc))

    def _upsert_record(self, object_type: str, record: Dict[str, Any],
                       config: ImportExportConfig) -> dict:
        """Upsert记录：存在则更新，不存在则插入

        Returns:
            dict: {"success": bool, "error": str or None, "operation": "create"|"update"}
        """

        record_version_id = record.get('version_id')
        logger.info(f"[Upsert] object_type={object_type}, record_version_id={record_version_id}")
        logger.info(f"[Upsert] record keys: {list(record.keys())}")

        # [SYMBOL] 关键修复：传入 version_id，只在当前版本查找
        existing = self._find_existing_record(object_type, record, record_version_id)
        logger.info(f"[Upsert] _find_existing_record -> existing={existing.get('id') if existing else None}, "
                    f"existing_version_id={existing.get('version_id') if existing else None}, "
                    f"existing_code={existing.get('code') if existing else None}")

        if existing:
            existing_version_id = existing.get('version_id')
            record_id = existing.get("id")
            logger.info(f"[Upsert] 找到已存在记录: id={record_id}, version_id={existing_version_id}")
            logger.info(f"[Upsert] 将执行更新操作...")

            # [SYMBOL] 关键修复：确保 UPDATE 时 version_id 也被设置
            if record_version_id is not None:
                record['version_id'] = record_version_id
                logger.info(f"[Upsert] 强制设置 record.version_id={record_version_id}")

            # [FIX BUG-V053b 2026-07-10] UPDATE 时强制 business_key 字段保持原值
            # 背景: 重复导入时 record.code 可能为空 (由 key_template 自动生成), 走 update 分支
            #   会触发 "关系编码 是业务关键字，不能为空" 校验失败
            # 修复: 用 existing.code 覆盖 record.code (如果有差异)
            existing_code = existing.get('code')
            record_code = record.get('code')
            if existing_code and (not record_code or not str(record_code).strip()):
                record['code'] = existing_code
                logger.info(f"[Upsert] business_key code 强制使用 DB 原值: 原值={existing_code}, Excel新值='{record_code}'")

            # [FIX v1.2.18 2026-06-20] UPDATE 时强制 parent_key 字段保持原值, 避免 PARENT_FIELD_IMMUTABLE
            # parent_key 字段（如 sub_domain_id）在 hierarchy_validation 中被标记为 immutable
            # 即便用户 Excel 里填了新领域 (PROCUREMENT), DB 原值是其他, 也以 DB 为准
            # [FIX] 不再删除 parent_key + resolve_from_field (会触发 action_executor 重新解析),
            #       而是直接用 existing 原值覆盖 record 中所有 parent_key 字段
            obj_meta = registry.get(object_type)
            if obj_meta:
                for field in obj_meta.fields:
                    is_pk = getattr(field.semantics, 'parent_key', False)
                    if is_pk:
                        # 用 existing 原值覆盖 record 中的 parent_key 值
                        original_value = existing.get(field.id)
                        if original_value is not None and field.id in record:
                            if str(record.get(field.id)) != str(original_value):
                                logger.info(f"[Upsert] parent_key {field.id} 强制使用 DB 原值: 原值={original_value}, Excel新值={record.get(field.id)}")
                            record[field.id] = original_value
            else:
                logger.warning(f"[Upsert] registry.get({object_type}) returned None, cannot normalize parent_key fields")

            result = self.manage_service.update(UpdateRequest(object_type=object_type, id=record_id, data=record))
            logger.info(f"[Upsert] update result: success={result.success}, error={result.error}, message={result.message}, record_keys_after_remove={list(record.keys())}")
            if result.success:
                return {"success": True, "error": None, "operation": "update"}
            else:
                error_msg = f"更新失败: {result.error} - {result.message}"
                logger.warning(f"[Upsert] {error_msg}")
                return {"success": False, "error": error_msg, "operation": "update"}
        else:
            logger.info(f"[Upsert] 未找到已存在记录，将执行插入操作")
            if 'version_id' not in record:
                logger.warning(f"[Upsert] [WARNING] record中没有version_id！")
            else:
                logger.info(f"[Upsert] record.version_id={record_version_id}")

            # [FIX 2026-06-17] 如果 code 为空且对象有 key_template，自动生成 code
            # action_executor._do_create 不走 bo_framework 拦截器链，
            # KeyTemplateInterceptor 不会执行，需要手动生成
            code_value = record.get('code', '')
            if (not code_value or not str(code_value).strip()):
                kt_code = self._auto_generate_code_from_key_template(object_type, record)
                if kt_code:
                    record['code'] = kt_code
                    logger.info(f"[Upsert] Key template auto-generated code: {kt_code}")

            # [V007.20] _upsert_record 内部 create 也传 skip_audit=True
            # (虽然 _upsert_record 是单条, 但 import_cascade 会反复调用, 仍可能撞锁)
            result = self.manage_service.create(CreateRequest(
                object_type=object_type,
                data=record,
                skip_audit=True,
            ))
            if result.success:
                return {"success": True, "error": None, "operation": "create"}
            else:
                error_msg = f"创建失败: {result.error} - {result.message}"
                logger.warning(f"[Upsert] {error_msg}")
                return {"success": False, "error": error_msg, "operation": "create"}

    def _record_exists(self, object_type: str, record: Dict[str, Any],
                       config: ImportExportConfig) -> bool:
        """检查记录是否存在

        [FIX 2026-06-08] 传递 record.get('version_id') 以保证 conflict_strategy='skip'
        不会跨版本误命中（之前漏传会导致同 business_key 的 v1 记录遮挡 v2 新增）。
        """
        return self._find_existing_record(
            object_type, record, record.get('version_id')
        ) is not None

    def _find_by_id(self, object_type: str, record_id: Any) -> Optional[Dict[str, Any]]:
        """根据 id 查找记录（用于无业务键的导入对象，如 annotation）

        [FIX FR-003] 改用 data_source.find_by_id，与 manage_service 保持一致，
        避免手写 SQL 漂移风险。
        """
        try:
            obj = registry.get(object_type)
            if not obj:
                return None
            table_name = obj.table_name or object_type
            return self.data_source.find_by_id(table_name, record_id)
        except Exception:
            return None

    def _find_by_key(self, object_type: str, key_field: str, key_value: Any,
                      version_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
        """根据关键字段查找记录

        Args:
            object_type: 对象类型
            key_field: 关键字段名
            key_value: 关键字段值
            version_id: 版本ID，如果指定则只在该版本内查找
        """
        try:
            conditions = [QueryCondition(field=key_field, operator="eq", value=key_value)]

            if version_id is not None and self._object_has_field(object_type, "version_id"):
                conditions.append(QueryCondition(field="version_id", operator="eq", value=version_id))

            search_request = SearchRequest(
                object_type=object_type,
                conditions=conditions,
                page=1,
                page_size=1,
                # [FIX v1.2.16 2026-06-20] upsert 路径不应受数据权限过滤,
                # 否则非 admin 用户 (或维度 scope 限制) 会找不到已存在记录 → 误走 create → 创建失败
                # [FIX v1.2.19 2026-06-20] 修正注释: 写入的 dim scope 检查由 ActionExecutor
                # _do_update/_do_create 入口的 _check_write_scope() 强制执行 (复用 WriteScopeInterceptor),
                # 不存在越权风险。此处 skip_data_permission=True 只跳过"查找"时的 dim scope。
                skip_data_permission=True,
            )
            result = self.query_service.search(search_request)
            return result.data[0] if result.data else None
        except Exception:
            return None

    def _find_by_composite_key(self, object_type: str, key_fields: List, key_values: List[str],
                                version_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
        """根据组合关键字段查找记录

        Args:
            object_type: 对象类型
            key_fields: 关键字段列表
            key_values: 关键字段值列表
            version_id: 版本ID，如果指定则只在该版本内查找
        """
        try:
            conditions = []
            for field, value in zip(key_fields, key_values):
                if value:
                    conditions.append(QueryCondition(field=field.id, operator="eq", value=value))

            if not conditions:
                return None

            if version_id is not None and self._object_has_field(object_type, "version_id"):
                conditions.append(QueryCondition(field="version_id", operator="eq", value=version_id))

            search_request = SearchRequest(
                object_type=object_type,
                conditions=conditions,
                page=1,
                page_size=1,
            )
            result = self.query_service.search(search_request)
            return result.data[0] if result.data else None
        except Exception:
            return None

    def _read_meta_sheet(self, file_path: str) -> Dict[str, str]:
        """从 Excel 文件的元数据 Sheet 读取上下文信息

        Args:
            file_path: Excel 文件路径

        Returns:
            dict: 包含 product_code, version_code, version_id 等信息的字典
        """
        meta = {}
        try:
            from openpyxl import load_workbook
            wb = load_workbook(file_path, read_only=True)

            # [FIX BUG-V053 2026-07-10] 兼容 2 种 sheet name:
            #   - "说明" (v1.2.x+ export 写出的 sheet, 同时是用户惯用名)
            #   - "元数据" (旧版 import 期待名)
            # 之前只读 "元数据", 因为 export 实际写 "说明", 导致 product_code/version_code 永远 None,
            # 进而 import 时无法从 Excel 推断 version_id → record.version_id=None → 创建失败 "版本 不能为空"
            for sheet_name in ('元数据', '说明'):
                if sheet_name in wb.sheetnames:
                    ws = wb[sheet_name]
                    for row in ws.iter_rows(min_row=1, max_row=20, max_col=2):
                        if row[0].value and row[1].value:
                            key = str(row[0].value).strip()
                            if key in ('产品编码', '产品线编码', '版本编码', '版本ID'):
                                meta[key] = str(row[1].value).strip()
                    break  # 找到第一个就停

            wb.close()
        except Exception as e:
            logger.warning(f"Failed to read meta sheet: {e}")

        return meta

    def _resolve_version_id(self, product_code: str, version_name: str) -> Optional[int]:
        """根据 product_code 和 version_name 解析 version_id

        Args:
            product_code: 产品编码
            version_name: 版本名称（version.code 已删除，name 承载业务编码语义）

        Returns:
            int: version_id，如果未找到返回 None
        """
        if not product_code or not version_name:
            return None

        try:
            from meta.core.tenant_sql_guard import tenant_condition
            p_clause, p_params = tenant_condition(
                'products', self.data_source, column_prefix='p.')
            p_extra = (' AND ' + p_clause) if p_clause else ''
            query = ("""
                SELECT v.id
                FROM versions v
                LEFT JOIN products p ON v.product_id = p.id""" + p_extra + """
                WHERE p.code = ? AND v.name = ?
                LIMIT 1
            """)
            cursor = self.data_source.execute(
                query, list(p_params) + [product_code, version_name])
            row = cursor.fetchone()
            if row:
                return row[0]
        except Exception as e:
            logger.warning(f"Failed to resolve version_id: {e}")

        return None
