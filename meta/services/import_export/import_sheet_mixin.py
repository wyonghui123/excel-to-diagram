# -*- coding: utf-8 -*-
"""[MODULE] 导入执行链路 Mixin

[DESCRIPTION] P1-③ 第 7 批从 import_export_service.py 抽离，供 ImportExportService 继承。
包含枚举显示值解析、BO 单元格解析/lookup、引用预加载、单 sheet 导入执行等 7 个方法。
"""
import logging
from typing import Any, Dict, List, Optional

from openpyxl import load_workbook

from meta.core.models import registry
from meta.services.manage_service import CreateRequest
from meta.services.query_service import QueryCondition, SearchRequest

logger = logging.getLogger('meta.services.import_export_service')


class ImportSheetMixin:
    """Excel 单 sheet 导入执行链路。"""

    def _parse_enum_display_to_code(self, value) -> str:
        """[NEW 2026-06-16 BMRD] 拆解 "CODE - LABEL" 格式为 CODE

        用户在前端下拉选择的是 "CODE - LABEL" (例如 "REFERENCES - 引用"),
        但数据库 enum_values.code 列只存 CODE (例如 "REFERENCES").
        验证时如果直接传 "REFERENCES - 引用" 会失败.

        Returns: 拆解后的 code, 如果 value 不是 str 或不含 " - " 则原样返回.
        """
        if not value:
            return value
        if not isinstance(value, str):
            value = str(value)
        value = value.strip()
        if not value:
            return value
        if ' - ' in value:
            return value.split(' - ')[0].strip()
        return value

    def _parse_bo_cell_value(self, value: Any) -> List[str]:
        """[NEW v1.2.15 2026-06-19] 拆解 BO 字段的 Excel 单元格值

        Excel 中 BO 字段导出格式多样 (取决于 display_format 配置):
          - "BO_CUSTOMER - 客户"   (display_format: "{code} - {name}")
          - "客户 (16)"            (display_format: "{name} ({id})")
          - "客户"                 (仅 name, 用户手填)
          - "BO_CUSTOMER"          (仅 code, 用户手填)
          - 16                     (int id)

        本方法返回**所有可能的 lookup key** (code/name/原值),
        让 _preload_references 能批量加载, _convert_value 能逐个尝试匹配.

        Returns: list of candidate keys (去除空字符串)
        """
        if value is None:
            return []
        if not isinstance(value, str):
            value = str(value)
        v = value.strip()
        if not v:
            return []

        candidates: List[str] = []

        # 1) "CODE - NAME"  (e.g. "BO_CUSTOMER - 客户")
        if ' - ' in v:
            parts = v.split(' - ', 1)
            code_part = parts[0].strip()
            name_part = parts[1].strip()
            if code_part:
                candidates.append(code_part)
            if name_part:
                candidates.append(name_part)
            # 整串也加入兜底
            candidates.append(v)
            return [c for c in candidates if c]

        # 2) "name (id)"  (e.g. "客户 (16)")
        import re as _re
        m = _re.search(r'^(.+?)\s*\((\d+)\)\s*$', v)
        if m:
            name_part = m.group(1).strip()
            id_part = m.group(2).strip()
            if name_part:
                candidates.append(name_part)
            if id_part:
                candidates.append(id_part)
            return [c for c in candidates if c]

        # 3) 纯字符串: 可能 name 也可能 code
        candidates.append(v)
        return [c for c in candidates if c]

    def _resolve_bo_lookup(self, value: Any, target_bo: str,
                            lookup_index: Dict[tuple, Dict],
                            ds=None) -> Optional[Dict]:
        """[NEW v1.2.15 2026-06-19] 从 lookup_index 多 key 查找 BO 记录

        尝试顺序: id (int) → code (业务编码) → name (中文名)
        返回首个命中的 record (含 id/code/name).

        Args:
            value: 单元格原始值 (可能是 "客户"、"BO_CUSTOMER"、16、"客户 (16)"、"BO_CUSTOMER - 客户")
            target_bo: 目标对象类型 (e.g. "business_object", "service_module")
            lookup_index: _preload_references 返回的索引
            ds: 备用 data_source (lookup 未命中时回退到直接 DB 查询)

        Returns: 命中的 record dict {id, code, name, ...} 或 None
        """
        if value is None:
            return None
        candidates = self._parse_bo_cell_value(value)

        for cand in candidates:
            # 1) 优先查 lookup_index
            rec = lookup_index.get((target_bo, cand))
            if rec:
                return rec

        # 2) 条码解析：导入单元格填条码时与 POS / WMS 共用同一实现（T12）。
        # L0 不直接 import L2 商品服务，经 hook_registry 延迟解析（组合根登记）。
        if target_bo == 'items':
            source = ds if ds is not None else getattr(self, 'data_source', None)
            if source is not None:
                try:
                    from meta.core.hook_registry import get_hook
                    barcode_service = get_hook('item.barcode_service')(source)
                    for cand in candidates:
                        if not isinstance(cand, str) or not cand.strip():
                            continue
                        hit = barcode_service.resolve_by_barcode(cand.strip())
                        if hit:
                            return {'id': hit['item_id'],
                                    'code': hit.get('item_code'),
                                    'name': hit.get('item_name')}
                except Exception as e:  # noqa: BLE001 - 未注册 / 缺表 / 脏码不阻断导入
                    logger.warning(f"[Import] 条码解析失败 (target={target_bo}): {e}")

        # 3) 兜底: 直接查 DB
        if ds is not None:
            try:
                from meta import get_meta_object
            except ImportError:
                try:
                    from meta.core.models import get_meta_object
                except ImportError:
                    get_meta_object = None
            target_meta = get_meta_object(target_bo) if get_meta_object else None
            if target_meta:
                target_fields = getattr(target_meta, 'fields', [])
                code_field = None
                name_field = None
                for tf in target_fields:
                    if getattr(tf.semantics, 'business_key', False) and not code_field:
                        code_field = tf.db_column
                    if tf.id == 'name' and not name_field:
                        name_field = tf.db_column
                for cand in candidates:
                    # 数字 → id
                    if str(cand).isdigit():
                        try:
                            cur = ds.execute(f"SELECT id, code, name FROM {target_meta.table_name} WHERE id = ? LIMIT 1", (int(cand),))
                            row = cur.fetchone()
                            if row:
                                return {'id': row[0], 'code': row[1], 'name': row[2]}
                        except Exception:
                            pass
                    # 业务编码
                    if code_field:
                        try:
                            cur = ds.execute(f"SELECT id, code, name FROM {target_meta.table_name} WHERE {code_field} = ? LIMIT 1", (cand,))
                            row = cur.fetchone()
                            if row:
                                return {'id': row[0], 'code': row[1], 'name': row[2]}
                        except Exception:
                            pass
                    # 名称
                    if name_field and name_field != code_field:
                        try:
                            cur = ds.execute(f"SELECT id, code, name FROM {target_meta.table_name} WHERE {name_field} = ? LIMIT 1", (cand,))
                            row = cur.fetchone()
                            if row:
                                return {'id': row[0], 'code': row[1], 'name': row[2]}
                        except Exception:
                            pass
        return None

    def _get_enum_value_info(self, enum_type_id: str, code: str) -> Optional[Dict[str, Any]]:
        """获取枚举值详细信息（包括名称和维度）
        
        Args:
            enum_type_id: 枚举类型ID
            code: 枚举值编码
            
        Returns:
            Dict: 枚举值信息，包含 name, dimensions 等
        """
        try:
            sql = """
                SELECT code, name, name_en, dimensions 
                FROM enum_values 
                WHERE enum_type_id = ? AND code = ? AND is_active = 1
            """
            cursor = self.data_source.execute(sql, [enum_type_id, code])
            row = cursor.fetchone()
            if row:
                import json
                result = {
                    'code': row[0],
                    'name': row[1],
                    'name_en': row[2] or ''
                }
                if row[3]:
                    try:
                        result['dimensions'] = json.loads(row[3])
                    except:
                        result['dimensions'] = {}
                return result
        except Exception as e:
            logger.warning(f"[Validate] 获取枚举值信息失败: {enum_type_id}.{code} - {e}")
        return None

    def _preload_references(self, rows: List[tuple], headers: List[str],
                           parent_key_headers: Dict, obj, version_id: Optional[int] = None,
                           field_map: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
        """批量预加载外键引用，避免 N+1 查询问题

        优化策略：
        1. 收集所有需要查询的 (object_type, code/name) 组合
        2. 批量查询数据库
        3. 建立内存索引 {(object_type, code): record} 和 {(object_type, name): record}

        Args:
            rows: Excel 数据行
            headers: 列名列表
            parent_key_headers: 父对象键信息
            obj: 元对象
            version_id: 版本ID
            field_map: 表头到字段ID的映射 (header -> field_id)

        Returns:
            Dict: {(object_type, code_or_name): record} 内存索引
            同时支持 code 和 name 反查 (Excel 中可能填中文名而非编码)
        """

        lookup_index: Dict[tuple, Dict] = {}
        if not rows or not headers:
            return lookup_index

        object_codes: Dict[str, set] = {}

        for row in rows:
            for parent_header, parent_info in parent_key_headers.items():
                parent_code_idx = headers.index(parent_header) if parent_header in headers else -1
                if parent_code_idx >= 0 and parent_code_idx < len(row):
                    parent_code = row[parent_code_idx]
                    if parent_code:
                        parent_type = parent_info["parent_type"]
                        if parent_type not in object_codes:
                            object_codes[parent_type] = set()
                        object_codes[parent_type].add(parent_code)

            # [NEW v1.2.15 2026-06-19] 同时收集 name 作为 lookup key
            # Excel 中用户可能填中文名（如 "客户"、"采购管理"）而非业务编码
            # _convert_value 会优先尝试按 id、code 转换；失败时按 name 查 lookup_index
            for field in obj.fields:
                vh = self._get_value_help(field)
                if not vh:
                    continue
                vh_source = getattr(vh, 'source', None)
                if not vh_source or getattr(vh_source, 'type', None) != 'bo':
                    continue
                target_bo = getattr(vh_source, 'target_bo', None)
                if not target_bo:
                    continue
                # 找这个 field 对应的 header
                field_id = field.id
                field_name = field.name
                # 先按 field_id 找 header
                target_header = None
                if field_map:
                    for hdr, fid in field_map.items():
                        if fid == field_id:
                            target_header = hdr
                            break
                if not target_header:
                    for h in headers:
                        if h == field_name:
                            target_header = h
                            break
                if not target_header:
                    continue
                try:
                    idx = headers.index(target_header)
                except ValueError:
                    continue
                if idx >= len(row):
                    continue
                cell = row[idx]
                if cell is None or (isinstance(cell, str) and not cell.strip()):
                    continue
                # 拆解 "CODE - LABEL" 或 "name (id)" 或纯 name / code
                parts = self._parse_bo_cell_value(cell)
                if target_bo not in object_codes:
                    object_codes[target_bo] = set()
                for p in parts:
                    object_codes[target_bo].add(p)

            for field in obj.fields:
                # [FIX v1.2.28 2026-06-20] 跳过 virtual 字段 (storage=virtual 或 semantics.redundancy).
                # 这些字段值由其他字段自动派生 (例如 source_domain_id 从 source_bo_id 派生),
                # 不需要 (也不应该) 在 import 时做 FK 解析.
                # 之前逻辑会尝试解析 source_domain_id = record.get('code') →
                # 在 domain 表查 BO_AP_PAYMENT_BO_SUPPLIER_01 (relationship 自己的 code) → 找不到
                # → 7 条 "未找到外键对象" 警告 → 整个 row 被静默跳过, 无成功/失败明细
                if getattr(field, 'storage', None) == 'virtual':
                    continue
                if getattr(field.semantics, 'redundancy', None):
                    continue

                resolve_from = getattr(field.semantics, 'resolve_from_field', None)
                resolve_to_object = getattr(field.semantics, 'resolve_to_object', None)
                resolve_to_field = getattr(field.semantics, 'resolve_to_field', None)

                if not resolve_from and not resolve_to_object and not resolve_to_field:
                    vh = self._get_value_help(field)
                    if vh:
                        vh_source = getattr(vh, 'source', None)
                        if vh_source and getattr(vh_source, 'type', None) == 'bo':
                            resolve_to_object = getattr(vh_source, 'target_bo', None)
                            code_field = getattr(vh_source, 'code_field', None) or 'code'
                            if code_field and code_field != field.id:
                                resolve_from = code_field

                if resolve_from and (resolve_to_object or resolve_to_field):
                    # [FIX 2026-06-16] resolve_from 是字段ID(如 "domain_code"),
                    # 但 headers 中是字段的显示名(如 "领域编码")。
                    # 需要通过 field_map 找到对应的 header,再取列值。
                    resolve_from_idx = -1
                    if field_map:
                        for hdr, fid in field_map.items():
                            if fid == resolve_from:
                                resolve_from_idx = headers.index(hdr) if hdr in headers else -1
                                break
                    if resolve_from_idx < 0:
                        resolve_from_idx = headers.index(resolve_from) if resolve_from in headers else -1
                    if resolve_from_idx >= 0 and resolve_from_idx < len(row):
                        source_value = row[resolve_from_idx]
                        if source_value:
                            if resolve_to_object:
                                target_type = resolve_to_object
                            elif resolve_to_field:
                                # [FIX 2026-06-16 BMRD] resolve_to_field 也是字段ID
                                # (如 annotation.target_id 的 resolve_to_field='target_type'),
                                # 需要先通过 field_map 找到 header, 再取列值.
                                # 之前直接 headers.index(resolve_to_field) 找不到
                                # (因为 header 是 '关联对象类型' 不是 'target_type').
                                target_type_idx = -1
                                if field_map:
                                    for hdr, fid in field_map.items():
                                        if fid == resolve_to_field:
                                            target_type_idx = headers.index(hdr) if hdr in headers else -1
                                            break
                                if target_type_idx < 0:
                                    target_type_idx = headers.index(resolve_to_field) if resolve_to_field in headers else -1
                                if target_type_idx >= 0 and target_type_idx < len(row):
                                    target_type = row[target_type_idx]
                                    # [FIX 2026-06-16 BMRD] target_type 是从 Excel 取的,
                                    # 可能带 " - 中文" 标签 (例如 "service_module - 服务模块").
                                    # 在做 _preload_references 预加载 key 前先拆解为 code,
                                    # 否则 object_codes 用错 key 查询, 导致 target_id 解析失败.
                                    if target_type and isinstance(target_type, str) and ' - ' in target_type:
                                        target_type = target_type.split(' - ')[0].strip()
                                else:
                                    continue
                            else:
                                continue

                            if target_type:
                                if target_type not in object_codes:
                                    object_codes[target_type] = set()
                                object_codes[target_type].add(source_value)

        logger.info(f"[Preload] 需要预加载的对象类型: {list(object_codes.keys())}")
        logger.info(f"[Preload] 各类型编码数量: {[(k, len(v)) for k, v in object_codes.items()]}")

        for object_type, codes in object_codes.items():
            if not codes:
                continue
            try:
                # [NEW v1.2.15 2026-06-19] 按 code 和 name 分别查, 同时建 name 索引
                # 用户可能填中文名 (如 "客户"、"采购管理") 而非编码, 需要按 name 反查
                # 1) 按 code 查
                code_conditions = [
                    QueryCondition(field="code", operator="in", values=list(codes))
                ]
                if version_id is not None:
                    code_conditions.append(
                        QueryCondition(field="version_id", operator="eq", value=version_id)
                    )

                search_request = SearchRequest(
                    object_type=object_type,
                    conditions=code_conditions,
                    page=1,
                    page_size=len(codes) * 2,
                )
                result = self.query_service.search(search_request)

                for record in result.data:
                    code_value = record.get("code")
                    if code_value:
                        lookup_index[(object_type, code_value)] = record
                    # [NEW v1.2.15 2026-06-19] 同时建 name 索引
                    name_value = record.get("name")
                    if name_value:
                        lookup_index[(object_type, name_value)] = record

                logger.info(f"[Preload] 预加载 {object_type} (by code): 查询到 {len(result.data)} 条记录")

                # 2) 按 name 查 (补充: Excel 中用户可能填了 name 但 code 没匹配)
                #    提取 codes 中的非数字字符串作为 name 查询
                try:
                    from meta import get_meta_object as _get_meta
                except ImportError:
                    try:
                        from meta.core.models import get_meta_object as _get_meta
                    except ImportError:
                        _get_meta = None
                target_meta = _get_meta(object_type) if _get_meta else None
                if target_meta and hasattr(target_meta, 'table_name'):
                    target_fields = getattr(target_meta, 'fields', [])
                    name_db_col = None
                    for tf in target_fields:
                        if tf.id == 'name':
                            name_db_col = tf.db_column
                            break
                    if name_db_col:
                        # 收集 candidates 中非数字、非已按 code 命中的字符串
                        candidate_names = []
                        for c in codes:
                            if isinstance(c, str) and c and not c.isdigit():
                                # 跳过已找到的 (按 code 查的)
                                if (object_type, c) not in lookup_index:
                                    candidate_names.append(c)
                        if candidate_names:
                            try:
                                name_conditions = [
                                    QueryCondition(field=name_db_col, operator="in", values=candidate_names)
                                ]
                                if version_id is not None:
                                    name_conditions.append(
                                        QueryCondition(field="version_id", operator="eq", value=version_id)
                                    )
                                name_request = SearchRequest(
                                    object_type=object_type,
                                    conditions=name_conditions,
                                    page=1,
                                    page_size=len(candidate_names) * 2,
                                )
                                name_result = self.query_service.search(name_request)
                                for record in name_result.data:
                                    code_value = record.get("code")
                                    name_value = record.get("name")
                                    if code_value:
                                        lookup_index[(object_type, code_value)] = record
                                    if name_value:
                                        lookup_index[(object_type, name_value)] = record
                                logger.info(f"[Preload] 预加载 {object_type} (by name): 候选 {len(candidate_names)} 条, 命中 {len(name_result.data)}")
                            except Exception as e2:
                                logger.warning(f"[Preload] 按 name 预加载 {object_type} 失败: {e2}")

            except Exception as e:
                logger.warning(f"[Preload] 预加载 {object_type} 失败: {e}")

        logger.info(f"[Preload] 预加载完成，总索引条目: {len(lookup_index)}")
        return lookup_index

    def _find_from_index(self, lookup_index: Dict[tuple, Dict], 
                         object_type: str, code: str) -> Optional[Dict]:
        """从内存索引中查找记录

        Args:
            lookup_index: 预加载的内存索引
            object_type: 对象类型
            code: 编码值

        Returns:
            Optional[Dict]: 找到的记录，或 None
        """
        return lookup_index.get((object_type, code))

    def _import_sheet(self, file_path: str, sheet_info: Dict[str, Any],
                      conflict_strategy: str, context: Optional[Dict[str, Any]] = None,
                      progress_callback: Optional[callable] = None,
                      type_progress_base: int = 0,
                      type_progress_weight: int = 100,
                      force_override_explicit_mode: bool = False) -> Dict[str, Any]:
        """导入单个Sheet的数据

        Args:
            file_path: Excel文件路径
            sheet_info: Sheet信息
            conflict_strategy: 冲突处理策略
            context: 导入上下文，包含version_id和product_id等
            progress_callback: 进度回调函数
            type_progress_base: 该类型的基础进度（0-100中的起始值）
            type_progress_weight: 该类型的进度权重（占100的比例）
        """

        context = context or {}

        frontend_version_id = context.get('version_id')
        logger.info(f"[Import] 前端传入的版本ID: {frontend_version_id}, context keys: {list(context.keys())}")

        meta = self._read_meta_sheet(file_path)
        excel_product_code = meta.get('产品编码') or meta.get('产品线编码')
        excel_version_code = meta.get('版本编码')
        # [FIX BUG-V053 2026-07-10] 直接读 "版本ID" 字段 (v1.2.x export 写在 row 12)
        excel_version_id = meta.get('版本ID')
        if excel_version_id and str(excel_version_id).strip().isdigit():
            excel_version_id = int(str(excel_version_id).strip())

        logger.info(f"[Import] Excel元数据表信息: product_code={excel_product_code}, version_code={excel_version_code}, version_id={excel_version_id}")

        if frontend_version_id:
            logger.info(f"[Import] 使用前端传入的version_id={frontend_version_id}，忽略Excel元数据表中的版本")
            if excel_product_code or excel_version_code:
                logger.warning(f"[Import] [WARNING] 前端传入的版本ID({frontend_version_id})与Excel元数据表版本({excel_version_code})可能不一致，将使用前端版本")
        elif excel_version_id:
            # [FIX BUG-V053 2026-07-10] 优先用 "版本ID" 直接作为 version_id (最精确)
            context['version_id'] = excel_version_id
            logger.info(f"[Import] 从Excel元数据表《版本ID》直接读取 version_id={excel_version_id}")
        elif excel_product_code and excel_version_code:
            resolved_version_id = self._resolve_version_id(excel_product_code, excel_version_code)
            if resolved_version_id:
                logger.info(f"[Import] 从Excel元数据表解析出version_id={resolved_version_id}")
                context['version_id'] = resolved_version_id
                context['product_code'] = excel_product_code
                context['version_code'] = excel_version_code
            else:
                logger.warning(f"[Import] 无法从Excel元数据表(product={excel_product_code}, version={excel_version_code})解析出version_id")
        else:
            logger.info(f"[Import] 前端未传入version_id，Excel元数据表也无可用版本信息，将不指定版本导入")
        
        object_type = sheet_info["object_type"]
        obj = registry.get(object_type)
        if not obj:
            return {"success": 0, "failed": 0, "errors": [{"message": "Object not found"}]}
        
        wb = None
        try:
            wb = load_workbook(file_path, read_only=True, data_only=True)
            ws = wb[sheet_info["name"]]
            rows = list(ws.iter_rows(values_only=True))
        except Exception as e:
            return {"success": 0, "failed": 0, "errors": [{"message": str(e)}]}
        finally:
            # [FIX V049 2026-07-05] 即使 exceptions 也强制关闭 wb, 避免 FD leak
            #   背景: read_only 模式每个 wb 持有 3-5 个临时文件 FD, except 路径不 close 会泄漏
            #   跟 import_cascade 的修复 (line 5641) 保持一致
            if wb is not None:
                try:
                    wb.close()
                except Exception:
                    pass
            import gc
            gc.collect()
        
        if len(rows) < 2:
            return {"success": 0, "failed": 0, "errors": []}

        headers = [str(h).strip() if h is not None else "" for h in rows[0]]
        field_map = self._auto_map_fields(obj, headers)

        parent_key_headers = self._get_parent_key_headers(obj, headers)

        # [SYMBOL] 调试日志：打印 parent_key_headers
        if parent_key_headers:
            logger.info(f"[Import] parent_key_headers for {object_type}: {parent_key_headers}")

        has_operation_mode = "操作模式" in headers
        operation_mode_idx = headers.index("操作模式") if has_operation_mode else -1
        # [NEW v1.2.16 2026-06-19] 找到 code/name 列下标, 用于成功/跳过明细兜底
        # 即便 record 在 update 时被清理了 (parent_key 移除), 也能从原 Excel 行取到 code/name
        # 不同 sheet 用不同列名: 编码 (默认) / 关系编码 (relationship) / 关联对象编码 (annotation)
        code_col_candidates = ["编码", "关系编码", "关联对象编码", "业务编码"]
        name_col_candidates = ["名称", "关联对象名称", "业务名称", "业务对象名称"]
        code_col_idx = -1
        name_col_idx = -1
        for cn in code_col_candidates:
            if cn in headers:
                code_col_idx = headers.index(cn)
                break
        for nn in name_col_candidates:
            if nn in headers:
                name_col_idx = headers.index(nn)
                break

        # [BUG-V041 2026-07-04] 业务键字段发现: 找 obj 的 business_key 字段
        # 之前只查 record.code, 对没有 code 字段的对象 (例 user 只有 username, business_key=true)
        # 业务编码展示为空, 因为 row[code_col_idx] 找不到, record.get("code") 也是空.
        # 修复: 找 obj 的 business_key 字段 (通常是第一个非 virtual), 优先用 record[bk_field_id]
        _bk_field_ids = []
        for _f in obj.fields:
            try:
                if getattr(_f.semantics, 'business_key', False) and _f.storage.value != 'virtual':
                    _bk_field_ids.append(_f.id)
            except Exception:
                pass

        def _get_row_code(row, record=None):
            """从原 Excel 行取业务编码 (兜底). 优先级:
              1) record.code / record.id_code (向后兼容历史调用)
              2) record[business_key_field] (例 user.username, 修复 BUG-V041)
              3) row[code_col_idx] (Excel 列兜底)
            """
            if record:
                rec_code = record.get("code") or record.get("id_code")
                if rec_code and isinstance(rec_code, str) and rec_code.strip():
                    return rec_code.strip()
                # [BUG-V041 2026-07-04] 业务键字段回退 (无 code 字段的对象: user/role 等)
                for bk_id in _bk_field_ids:
                    bk_val = record.get(bk_id)
                    if bk_val and isinstance(bk_val, str) and bk_val.strip():
                        return bk_val.strip()
                    if bk_val is not None and not isinstance(bk_val, str):
                        return str(bk_val).strip()
            if code_col_idx >= 0 and code_col_idx < len(row):
                v = row[code_col_idx]
                return str(v).strip() if v is not None else ""
            return ""
        def _get_row_name(row, record=None):
            """从原 Excel 行取名称 (兜底). 优先级:
              1) record.name / record.display_name
              2) record[business_key_field] (若无 name 字段, 用 business_key 兜底)
              3) row[name_col_idx]
            """
            if record:
                rec_name = record.get("name") or record.get("display_name")
                if rec_name and isinstance(rec_name, str) and rec_name.strip():
                    return rec_name.strip()
                # [BUG-V041 2026-07-04] business_key 字段回退 (无 name 字段的对象)
                for bk_id in _bk_field_ids:
                    bk_val = record.get(bk_id)
                    if bk_val and isinstance(bk_val, str) and bk_val.strip():
                        return bk_val.strip()
            if name_col_idx >= 0 and name_col_idx < len(row):
                v = row[name_col_idx]
                return str(v).strip() if v is not None else ""
            return ""

        logger.info(f"[Import] {object_type}导入 - headers: {headers[:10]}, has_operation_mode={has_operation_mode}")
        logger.info(f"[Import] {object_type}导入 - field_map: {field_map}")

        # [SYMBOL] 性能优化：批量预加载外键引用
        lookup_version_id = context.get('version_id')
        lookup_index = self._preload_references(rows[1:], headers, parent_key_headers, obj, lookup_version_id, field_map)

        success_count = 0
        failed_count = 0
        skipped_count = 0
        deleted_count = 0
        # [NEW v1.2.3 2026-06-17] 拆分 created / updated 统计，给前端第四步骤用
        created_count = 0
        updated_count = 0
        errors = []
        warnings = []
        # [NEW v1.2.14 2026-06-19] 成功/跳过明细 (前端第 4 步成功/跳过 subtab 用)
        # 限制最多 100 条 (避免响应体过大), 超出部分用 +N 表示
        successes = []
        skipped_items = []
        _MAX_DETAIL = 100

        # [NEW v1.2.14 2026-06-19] Helper: 记录成功项明细
        def _record_success_item(items, row_num, operation, record, max_count, code_override=None, name_override=None):
            if len(items) < max_count:
                # [FIX v1.2.16 2026-06-20] 优先级:
                # 1) code_override 非空 (来自 row) 优先
                # 2) record.code/name (来自 import 解析)
                # 3) 用空字符串兜底
                if code_override:
                    code_val = code_override
                else:
                    code_val = record.get("code") or record.get("id_code") or ""
                if name_override:
                    name_val = name_override
                else:
                    name_val = record.get("name") or record.get("display_name") or ""
                items.append({
                    "row": row_num,
                    "operation": operation,
                    "code": code_val,
                    "name": name_val
                })

        # [NEW v1.2.14 2026-06-19] Helper: 记录跳过项明细
        def _record_skipped_item(items, row_num, operation, record, reason, max_count, code_override=None, name_override=None):
            if len(items) < max_count:
                if code_override:
                    code_val = code_override
                else:
                    code_val = record.get("code") or record.get("id_code") or ""
                if name_override:
                    name_val = name_override
                else:
                    name_val = record.get("name") or record.get("display_name") or ""
                items.append({
                    "row": row_num,
                    "operation": operation,
                    "code": code_val,
                    "name": name_val,
                    "reason": reason
                })

        total_rows = len(rows) - 1
        type_name = obj.name or object_type
        
        progress_stages = [0.2, 0.4, 0.6, 0.8, 1.0]
        progress_stage_index = 0
        
        for idx, row in enumerate(rows[1:]):
            row_num = idx + 2

            # [FIX 2026-06-16 BMRD] 空行过滤: Excel 中常出现整行除"操作模式"列外全空的
            # 残留行 (例如用户复制粘贴模板后未填数据). 之前会触发 create() 失败,
            # 整 sheet 事务回滚, 真正的数据 (R1) 也跟着丢失.
            # 判定标准: 除"操作模式"列外, 其它列值全为 None 或空白字符串.
            if not row or all(
                (cell is None) or (isinstance(cell, str) and not cell.strip())
                for col_idx, cell in enumerate(row)
                if col_idx != operation_mode_idx
            ):
                logger.info(f"[Import] {object_type} row={row_num} 跳过空行 (除操作模式外全空)")
                skipped_count += 1
                continue

            if progress_callback and total_rows > 0:
                current_progress = (idx + 1) / total_rows
                while progress_stage_index < len(progress_stages) and current_progress >= progress_stages[progress_stage_index]:
                    stage_percent = int(type_progress_base + progress_stages[progress_stage_index] * type_progress_weight)
                    progress_callback({
                        'progress': min(99, stage_percent),
                        'current_type': object_type,
                        'current_type_name': type_name,
                        'total_types': 0,
                        'current_index': 0,
                        'message': '正在导入 {0}: {1}/{2} 行 ({3}%)'.format(
                            type_name, idx + 1, total_rows, int(progress_stages[progress_stage_index] * 100))
                    })
                    progress_stage_index += 1

            record = {}

            operation_mode = "create"
            operation_mode_explicit = False
            if has_operation_mode and operation_mode_idx >= 0 and operation_mode_idx < len(row):
                mode_value = row[operation_mode_idx]
                if mode_value and str(mode_value).strip():
                    # [SSOT 2026-06-08] 使用 _parse_operation_mode_from_label 统一解析
                    parsed = self._parse_operation_mode_from_label(mode_value)
                    if parsed is not None:
                        operation_mode = parsed
                        operation_mode_explicit = True
                    # 无法识别时保留默认 "create"，不再用 key_part 兜底
                else:
                    operation_mode = "create"

            # [FIX 2026-06-24] force_override_explicit_mode=True 时, 只对 Excel 操作模式="update"的行做 override
            # 适用场景: 用户希望前端 radio (upsert/update_only/skip) 控制"更新"行为, 但保留 Excel 显式 create/delete 行
            # 原因: update 行歧义最大 (可能希望"不存在则创建"), create/delete 是显式意图, 不应被覆盖
            # [V2.1.8 FIX 2026-06-24] 不要把 op_mode 改成 create/skip!
            #   改成 create 会让权限检查走 create_parent 路径 (检查 sub_domain scope),
            #   对关系类对象的跨域场景会拒掉 (例如 TEST888 scope=domain=703, 但 source BO
            #   的 sub_domain 在 FINANCE 706, create_parent 检查失败).
            #   正确做法: 保持 op_mode="update" 但 operation_mode_explicit=False,
            #   让下面的 update 分支按 conflict_strategy 分流:
            #     - upsert → _upsert_record (有则更新, 无则创建)
            #     - update_only → _update_record (只更新, 无则报错)
            #     - skip → _update_record 抛错被捕获为 skip 语义
            # [V2.1.11 FIX 2026-06-24] 之前 c94c4d8 commit 在解 fk_display_code 列冲突时
            #   误把 V2.1.8 的修改回滚, 导致:
            #     - operation_mode 被改成 'create' / 'update' / 'skip'
            #     - _filter_import_record 看到 is_create=True 把 id 等 system fields 过滤掉
            #     - annotation row=9 (id=108) upsert 时拿不到 id, _find_existing_record 返回 None,
            #       走 create 路径, 报"关联对象ID 不能为空"
            #   修复: 重新恢复 V2.1.8 的"仅清 explicit, 不改 op_mode"语义
            # [MERGE FIX 2026-06-24] merge main 时保留 V2.1.11 详细注释 (c94c4d8 regression 来龙去脉)
            if force_override_explicit_mode and operation_mode_explicit and operation_mode == "update":
                logger.info(f"[Import] force_override_explicit_mode=True 且 Excel 操作模式='update', 按 conflict_strategy='{conflict_strategy}' 处理 (保持 op_mode=update)")
                # [V2.1.8/V2.1.11] 仅清除 explicit 标记, 不改变 op_mode
                operation_mode_explicit = False
            elif force_override_explicit_mode and operation_mode_explicit:
                # create / delete 行: 保留 Excel 显式意图, 不 override
                logger.info(f"[Import] force_override_explicit_mode=True 但 Excel 操作模式='{operation_mode}' 显式, 尊重 Excel 意图")
            
            for col_idx, header in enumerate(headers):
                if header == "操作模式":
                    continue
                if header and header in field_map:
                    field_id = field_map[header]
                    value = row[col_idx] if col_idx < len(row) else None
                    meta_field = obj.get_field(field_id)
                    if meta_field and value is not None:
                        value = self._convert_value(value, meta_field)
                        # [FIX 2026-06-17] 枚举字段: 拆解 "CODE - LABEL" 格式为 CODE
                        # Excel 导出的枚举值格式为 "PULL - 拉"，但数据库只存 CODE "PULL"
                        # _parse_enum_display_to_code 之前只在验证阶段调用，字段赋值时未调用
                        enum_type_ref = getattr(meta_field.semantics, 'enum_type_ref', None) or (
                            hasattr(meta_field, 'ui') and getattr(meta_field.ui, 'enum_type', None)
                        )
                        if not enum_type_ref:
                            enum_type_ref = self._get_enum_type_id_from_value_help(meta_field)
                        if enum_type_ref and isinstance(value, str):
                            value = self._parse_enum_display_to_code(value)
                    record[field_id] = value

            for parent_header, parent_info in parent_key_headers.items():
                parent_code_idx = headers.index(parent_header) if parent_header in headers else -1
                logger.debug(f"[Import] 检查父对象列: header={parent_header}, idx={parent_code_idx}")
                if parent_code_idx >= 0 and parent_code_idx < len(row):
                    parent_code = row[parent_code_idx]
                    logger.debug(f"[Import] 父对象编码: {parent_header}={parent_code}")
                    if parent_code:
                        parent_id_field = parent_info["id_field"]
                        if parent_id_field not in record or record.get(parent_id_field) is None:
                            parent_obj = registry.get(parent_info["parent_type"])
                            if parent_obj:
                                # [SYMBOL] 性能优化：使用预加载的内存索引替代数据库查询
                                parent_record = self._find_from_index(lookup_index, parent_info["parent_type"], parent_code)
                                if parent_record:
                                    record[parent_id_field] = parent_record.get("id")
                                    logger.info(f"[Import] 解析父对象成功: {parent_id_field}={parent_record.get('id')}")
                                else:
                                    logger.warning(f"[Import] 未找到父对象: {parent_info['parent_type']}.code={parent_code}")

            # [P1-10 2026-11-21] 受限导入注入父单据字段（如 negotiation_id）。
            # 父键后写覆盖，避免上传文件篡改父单据；字段不存在则忽略。
            _parent_fields = context.get('parent_fields') or {}
            if _parent_fields:
                _valid_field_ids = {f.id for f in obj.fields}
                record.update({
                    key: value for key, value in _parent_fields.items()
                    if key in _valid_field_ids})

            # [FIX 2026-06-16 BMRD] 先过滤, 再做动态 FK 解析
            # 之前 FK 解析在过滤之前, 导致解析出来的 target_id (import_visible=false) 被过滤掉
            # 导致创建时报 "关联对象ID 不能为空" 错
            record = self._filter_import_record(record, obj, operation_mode)

            # 外键解析：根据 resolve_from_field 和 resolve_to_object/resolve_to_field 自动解析外键ID
            # 借鉴 SAP @ObjectModel.foreignKey.association 注解
            # 支持两种模式：
            #   1. 静态模式: resolve_to_object = "business_object" （硬编码目标对象类型）
            #   2. 动态模式: resolve_to_field = "target_type"  （从同记录另一字段取目标类型，用于多态外键）
            # [FIX 2026-06-16 BMRD] 在 filter 之后做 FK 解析, 这样解析出来的 FK ID 不会被 filter 掉
            # 同时确保 resolve_from 字段 (如 target_code, 是 parent_key + resolve_from_source) 已经被保留
            for field in obj.fields:
                resolve_from = getattr(field.semantics, 'resolve_from_field', None)
                resolve_to_object = getattr(field.semantics, 'resolve_to_object', None)
                resolve_to_field = getattr(field.semantics, 'resolve_to_field', None)

                if not resolve_from and not resolve_to_object and not resolve_to_field:
                    vh = self._get_value_help(field)
                    if vh:
                        vh_source = getattr(vh, 'source', None)
                        if vh_source and getattr(vh_source, 'type', None) == 'bo':
                            resolve_to_object = getattr(vh_source, 'target_bo', None)
                            code_field = getattr(vh_source, 'code_field', None) or 'code'
                            if code_field and code_field != field.id:
                                resolve_from = code_field

                if resolve_from and (resolve_to_object or resolve_to_field):
                    # [FIX 2026-06-16 BMRD] 不仅检查 None, 还检查值是否为有效整数 ID
                    # Excel 中 '源业务对象' 列的值是中文名 (如 '供应商'), 不是 ID
                    # 这种情况下应从 resolve_from_field (如 source_code) 重新解析
                    current_value = record.get(field.id)
                    needs_resolve = current_value is None
                    if current_value is not None and field.field_type.value in ('integer', 'int'):
                        try:
                            int(current_value)
                        except (ValueError, TypeError):
                            needs_resolve = True
                    # [NEW v1.2.15 2026-06-19] 如果 current_value 是字符串 (name 或 "code - name" 残留),
                    # 也需要重查; 因为此时字段 type=integer, 但 record 里塞了 string, validate 会失败
                    if current_value is not None and isinstance(current_value, str) and field.field_type.value in ('integer', 'int'):
                        needs_resolve = True
                    # [FIX v1.2.18g 2026-06-20] 支持多种 resolve_from 候选字段
                    # 旧逻辑只从 resolve_from_field (如 source_code) 取值, 但 record 实际可能
                    # 用 source_bo_code / source_bo_name / source_code 多种命名, 需依次回退
                    if needs_resolve:
                        # 候选 resolve_from 字段 (按常见命名顺序)
                        candidate_resolve_froms = []
                        if resolve_from:
                            candidate_resolve_froms.append(resolve_from)
                        # 从 schema 中找所有同名字段 (source_bo_code / source_code / source_bo_name 等)
                        for f in obj.fields:
                            for prefix in ['source_bo_code', 'source_code', 'source_bo_name',
                                          'target_bo_code', 'target_code', 'target_bo_name']:
                                if f.id == prefix and f.id not in candidate_resolve_froms:
                                    candidate_resolve_froms.append(f.id)
                        # 取第一个非空值
                        source_value = None
                        actual_resolve_from = None
                        for cand in candidate_resolve_froms:
                            v = record.get(cand)
                            if v is not None and str(v).strip():
                                source_value = v
                                actual_resolve_from = cand
                                break
                        # [FIX v1.2.18i 2026-06-20] 兜底: 候选字段都为空时,
                        # 直接用 FK 字段当前值 (如 source_bo_id='TEST885') 去查 code/name。
                        # 场景: Excel 只有 '源业务对象' 列且填的是编码, 没有 source_code/source_bo_code 列。
                        if not source_value and current_value is not None:
                            source_value = current_value
                            actual_resolve_from = field.id
                        if source_value:
                            if resolve_to_field:
                                dynamic_type = record.get(resolve_to_field)
                                # [FIX 2026-06-16 BMRD] dynamic_type (如 target_type) 可能带
                                # " - 中文" 标签 (例如 "service_module - 服务模块"),
                                # _find_from_index 用它作 key 查 lookup_index, 必须先拆解.
                                if dynamic_type and isinstance(dynamic_type, str) and ' - ' in dynamic_type:
                                    dynamic_type = dynamic_type.split(' - ')[0].strip()
                                if dynamic_type:
                                    # [NEW v1.2.15 2026-06-19] 多 key 查找 (id/code/name)
                                    target_record = self._resolve_bo_lookup(source_value, dynamic_type, lookup_index, self.data_source)
                                    if target_record:
                                        record[field.id] = target_record.get('id')
                                        logger.info(f"[Import] 动态外键解析成功: {field.id}={record[field.id]} ({dynamic_type}.code={source_value})")
                                    else:
                                        logger.warning(f"[Import] 未找到动态外键对象: {dynamic_type}.code={source_value}")
                                else:
                                    logger.warning(f"[Import] 动态外键类型字段为空: resolve_to_field={resolve_to_field}")
                            elif resolve_to_object:
                                # [NEW v1.2.15 2026-06-19] 多 key 查找 (id/code/name)
                                target_record = self._resolve_bo_lookup(source_value, resolve_to_object, lookup_index, self.data_source)
                                if target_record:
                                    record[field.id] = target_record.get('id')
                                    logger.info(f"[Import] 外键解析成功: {field.id}={record[field.id]} ({resolve_to_object}.code={source_value})")
                                else:
                                    logger.warning(f"[Import] 未找到外键对象: {resolve_to_object}.code={source_value} | row={row_num} | record keys={list(record.keys())} | source_value type={type(source_value)} | actual_resolve_from={actual_resolve_from}")

            if context:
                valid_fields = set()
                for f in obj.fields:
                    valid_fields.add(f.id)

                logger.info(f"[Import] context before adding to record: version_id={context.get('version_id')}")
                logger.info(f"[Import] valid_fields includes 'version_id': {'version_id' in valid_fields}")

                for ctx_key, ctx_value in context.items():
                    if ctx_key in valid_fields and ctx_key not in record:
                        logger.info(f"[Import] 添加context字段到record: {ctx_key}={ctx_value}")
                        record[ctx_key] = ctx_value

            logger.info(f"[Import] 最终record中的version_id: {record.get('version_id')}")
            logger.info(f"[Import] operation_mode={operation_mode}, conflict_strategy={conflict_strategy}")

            # [SYMBOL] 关键修复：如果record中没有version_id但context中有，强制添加
            if record.get('version_id') is None and context.get('version_id') is not None:
                logger.info(f"[Import] [SYMBOL] 强制添加version_id={context.get('version_id')}到record")
                record['version_id'] = context.get('version_id')

            try:
                if operation_mode == "delete":
                    logger.info(f"[Import] 执行删除操作")
                    try:
                        # [FIX v1.2.41 2026-06-21] 检查 _delete_record 的 ActionResult 返回值
                        # 之前: 忽略返回值, 权限拦截 (ActionResult.fail) 被当作成功
                        # [FIX 2026-06-24] force_cascade=True: 让 import 流程默认 cascade 删子级
                        # 避免 "父级 delete + 子级 update" 混合模式下父级被 RESTRICT 拒绝
                        delete_result = self._delete_record(object_type, record, obj.import_export, force_cascade=True)
                        if delete_result is not None and hasattr(delete_result, 'success') and not delete_result.success:
                            # 权限拦截或其他业务失败 (如 WriteScopeDenied)
                            failed_count += 1
                            err_msg = getattr(delete_result, 'message', None) or getattr(delete_result, 'error', None) or '删除失败'
                            errors.append({"row": row_num, "operation": operation_mode, "field": "编码", "value": record.get("code", ""), "message": str(err_msg)})
                        else:
                            deleted_count += 1
                            success_count += 1
                            _record_success_item(successes, row_num, "delete", record, _MAX_DETAIL, code_override=_get_row_code(row, record), name_override=_get_row_name(row, record))
                    except ValueError as ve:
                        # [FIX v1.2.18 2026-06-20] 删除不存在的记录只推到 warnings (不再推 skipped)
                        # 原因: skipped 会让前端合并入 "成功" tab, 但删除失败不是成功也不是 skip, 是告警
                        logger.warning(f"[Import] 删除记录不存在，作为告警: {ve}")
                        # 不增加 skipped_count (避免前端把告警合并到成功 tab)
                        warnings.append({
                            "row": row_num,
                            "operation": operation_mode,
                            "field": "编码",
                            "value": record.get("code", ""),
                            "message": f"记录不存在: {ve}",
                            "severity": "warning"
                        })
                elif operation_mode == "skip":
                    logger.info(f"[Import] 跳过记录")
                    skipped_count += 1
                    _record_skipped_item(skipped_items, row_num, "skip", record, "操作模式为跳过", _MAX_DETAIL, code_override=_get_row_code(row, record), name_override=_get_row_name(row, record))
                    continue
                elif operation_mode == "create":
                    logger.info(f"[Import] 执行新增操作")
                    if 'version_id' not in record and context.get('version_id'):
                        record['version_id'] = context.get('version_id')
                    logger.info(f"[Import] 新增数据中version_id={record.get('version_id')}")

                    # [FIX 2026-07-10] 关系对象"源+目标+类型+方向"重复检查降级为 warning
                    # 背景: 业务上允许同一对 src+tgt 存在多条不同方向/类型的关系
                    #   例如 (A->B, GENERATES+PUSH) 和 (A->B, REFERENCES+PUSH) 都是合法的
                    #   所以导入时遇到重复组合只告警, 不阻止保存
                    if object_type == "relationship":
                        source_bo_id = record.get('source_bo_id')
                        target_bo_id = record.get('target_bo_id')
                        rel_type = record.get('relation_type')
                        rel_dir = record.get('relation_direction')
                        if source_bo_id and target_bo_id and (rel_type or rel_dir):
                            try:
                                dup_query = f"""SELECT id, code FROM {obj.table_name}
                                    WHERE version_id = ? AND source_bo_id = ?
                                    AND target_bo_id = ?"""
                                dup_params = [record.get('version_id'), source_bo_id, target_bo_id]
                                if rel_type:
                                    dup_query += " AND relation_type = ?"
                                    dup_params.append(rel_type)
                                if rel_dir:
                                    dup_query += " AND relation_direction = ?"
                                    dup_params.append(rel_dir)
                                dup_cursor = self.data_source.execute(dup_query, tuple(dup_params))
                                dup_rows = dup_cursor.fetchall()
                                for dup_row in dup_rows:
                                    warnings.append({
                                        "row": row_num,
                                        "operation": operation_mode,
                                        "field": "关系组合",
                                        "value": f"{record.get('source_code','?')}->{record.get('target_code','?')} ({rel_type or '-'}, {rel_dir or '-'})",
                                        "message": f"【重复关系告警】已存在相同 源+目标+类型+方向 的关系 (code={dup_row[1]}, id={dup_row[0]}), 但仍会创建新记录",
                                        "severity": "warning"
                                    })
                                    break
                            except Exception as e:
                                logger.warning(f"[Import] 关系重复检测异常: {e}")

                    # [FIX BUG-V053b 2026-07-10] upsert 路径不要先生成 code
                    # 原因: 如果先生成 code, _upsert_record 内部 _find_existing_record 会用错
                    #   误的新 code 查找 (找不到), 然后走 create 分支, 撞上 unique index 冲突
                    # 修复: 仅当直接 create 分支才先生成 code; upsert 分支让 _upsert_record 内部处理
                    #   (找到已存在记录则 update, 找不到则 _upsert_record 内部生成新 code)
                    is_upsert_path = (conflict_strategy == "upsert" and not operation_mode_explicit)

                    if not is_upsert_path:
                        # [FIX v1.2.33 2026-06-21] 如果 code 为空且对象有 key_template，自动生成 code
                        # 此逻辑与 _upsert_record (L6114-6122) 一致，但显式 create 路径不经过 _upsert_record
                        code_value = record.get('code', '')
                        if (not code_value or not str(code_value).strip()):
                            kt_code = self._auto_generate_code_from_key_template(object_type, record)
                            if kt_code:
                                record['code'] = kt_code
                                logger.info(f"[Import] Key template auto-generated code: {kt_code}")

                    # [FIX v1.2.18l 2026-06-20] 当 Excel 中显式填写了 create 时，按 create 语义执行（不 upsert）
                    # conflict_strategy=upsert 只在未显式指定操作模式时生效
                    if is_upsert_path:
                        logger.info(f"[Import] conflict_strategy=upsert，使用 upsert 处理可能已存在的记录 (code 保留为空，由 _upsert_record 内部处理)")
                        upsert_result = self._upsert_record(object_type, record, obj.import_export)
                        if upsert_result["success"]:
                            success_count += 1
                            op = upsert_result.get("operation", "create")
                            # [NEW v1.2.3 2026-06-17] 拆分 created / updated 统计
                            if op == "create":
                                created_count += 1
                            else:
                                updated_count += 1
                            _record_success_item(successes, row_num, op, record, _MAX_DETAIL, code_override=_get_row_code(row, record), name_override=_get_row_name(row, record))
                        else:
                            failed_count += 1
                            errors.append({"row": row_num, "operation": operation_mode, "field": "编码", "value": record.get("code", ""), "message": upsert_result.get("error", "Upsert failed")})
                    else:
                        # [V007.20 2026-07-06] 批量导入传 skip_audit=True
                        # 背景: 1w+ annotation import 每条默认带 audit (CREATE), 业务
                        #       INSERT + audit INSERT 都走 WriteQueue 单写线程,
                        #       撞锁 + write_queue 排队爆, 业务卡 40% (HANDOFF_V007_20_BUSY_TIMEOUT.md)
                        # 修法: 批量导入不写细粒度 audit (导入本身就是审计事件),
                        #       在 import_cascade 结束时写 1 条 BATCH_IMPORT summary
                        result = self.manage_service.create(CreateRequest(
                            object_type=object_type,
                            data=record,
                            skip_audit=True,
                        ))
                        if result.success:
                            success_count += 1
                            created_count += 1
                            _record_success_item(successes, row_num, "create", record, _MAX_DETAIL, code_override=_get_row_code(row, record), name_override=_get_row_name(row, record))
                        else:
                            failed_count += 1
                            errors.append({"row": row_num, "operation": operation_mode, "field": "编码", "value": record.get("code", ""), "message": result.message or "创建失败"})
                elif operation_mode == "update":
                    # [SYMBOL] 关键修复：如果 conflict_strategy=upsert，执行 upsert 而不是更新
                    # [FIX v1.2.18l 2026-06-20] Excel 中显式 update 时，按 update 语义执行（不 upsert）
                    if conflict_strategy == "upsert" and not operation_mode_explicit:
                        logger.info(f"[Import] 执行upsert操作 (operation_mode=update 但 conflict_strategy=upsert)")
                        if 'version_id' not in record and context.get('version_id'):
                            record['version_id'] = context.get('version_id')
                        upsert_result = self._upsert_record(object_type, record, obj.import_export)
                        if upsert_result["success"]:
                            success_count += 1
                            op = upsert_result.get("operation", "update")
                            if op == "create":
                                created_count += 1
                            else:
                                updated_count += 1
                            _record_success_item(successes, row_num, op, record, _MAX_DETAIL, code_override=_get_row_code(row, record), name_override=_get_row_name(row, record))
                        else:
                            failed_count += 1
                            errors.append({"row": row_num, "operation": operation_mode, "field": "编码", "value": record.get("code", ""), "message": upsert_result.get("error", "Upsert failed")})
                    else:
                        logger.info(f"[Import] 执行更新操作")
                        # [FIX v1.2.22 2026-06-20] 检查 _update_record 返回值
                        # 之前无条件 +1, 即使 WriteScopeDenied 也会被算作成功
                        try:
                            update_result = self._update_record(object_type, record, obj.import_export)
                        except ValueError as ve:
                            # 业务键找不到等业务错误
                            failed_count += 1
                            errors.append({"row": row_num, "operation": operation_mode, "field": "编码", "value": record.get("code", ""), "message": str(ve)})
                            continue
                        if update_result and update_result.success:
                            success_count += 1
                            updated_count += 1
                            _record_success_item(successes, row_num, "update", record, _MAX_DETAIL, code_override=_get_row_code(row, record), name_override=_get_row_name(row, record))
                        else:
                            # [WriteScope] DENY, FK scope violation, 业务校验失败
                            failed_count += 1
                            msg = update_result.message if update_result else "更新失败"
                            errors.append({"row": row_num, "operation": operation_mode, "field": "编码", "value": record.get("code", ""), "message": msg})
                else:
                    logger.info(f"[Import] 执行upsert操作 (conflict_strategy={conflict_strategy})")
                    # [SYMBOL] 确保version_id存在
                    if 'version_id' not in record and context.get('version_id'):
                        record['version_id'] = context.get('version_id')
                    logger.info(f"[Import] upsert数据中version_id={record.get('version_id')}")
                    if conflict_strategy == "upsert":
                        upsert_result = self._upsert_record(object_type, record, obj.import_export)
                        if upsert_result["success"]:
                            success_count += 1
                            op = upsert_result.get("operation", "upsert")
                            if op == "create":
                                created_count += 1
                            else:
                                updated_count += 1
                            _record_success_item(successes, row_num, op, record, _MAX_DETAIL, code_override=_get_row_code(row, record), name_override=_get_row_name(row, record))
                        else:
                            failed_count += 1
                            errors.append({"row": row_num, "operation": operation_mode, "field": "编码", "value": record.get("code", ""), "message": upsert_result.get("error", "Upsert failed")})
                    elif conflict_strategy == "update_only":
                        # [FIX v1.2.42 2026-06-21] 只更新存在记录，不存在则跳过
                        existing = self._find_existing_record(object_type, record, record.get('version_id'))
                        if existing:
                            update_result = self._update_record(object_type, record, obj.import_export)
                            if update_result is not None and hasattr(update_result, 'success') and not update_result.success:
                                failed_count += 1
                                msg = getattr(update_result, 'message', None) or getattr(update_result, 'error', None) or '更新失败'
                                errors.append({"row": row_num, "operation": "update", "field": "编码", "value": record.get("code", ""), "message": str(msg)})
                            else:
                                success_count += 1
                                updated_count += 1
                                _record_success_item(successes, row_num, "update", record, _MAX_DETAIL, code_override=_get_row_code(row, record), name_override=_get_row_name(row, record))
                        else:
                            logger.info(f"[Import] 记录不存在，跳过 (update_only)")
                            skipped_count += 1
                            _record_skipped_item(skipped_items, row_num, "skip", record, "记录不存在，跳过更新", _MAX_DETAIL, code_override=_get_row_code(row, record), name_override=_get_row_name(row, record))
                    elif conflict_strategy == "skip":
                        if self._record_exists(object_type, record, obj.import_export):
                            logger.info(f"[Import] 记录已存在，跳过")
                            skipped_count += 1
                            _record_skipped_item(skipped_items, row_num, "skip", record, "记录已存在", _MAX_DETAIL, code_override=_get_row_code(row, record), name_override=_get_row_name(row, record))
                            continue
                        # [V007.20] skip 分支 create 也传 skip_audit=True (第 3 处)
                        result = self.manage_service.create(CreateRequest(
                            object_type=object_type,
                            data=record,
                            skip_audit=True,
                        ))
                        if result.success:
                            success_count += 1
                            created_count += 1
                            _record_success_item(successes, row_num, "create", record, _MAX_DETAIL, code_override=_get_row_code(row, record), name_override=_get_row_name(row, record))
                        else:
                            failed_count += 1
                            errors.append({"row": row_num, "operation": operation_mode, "field": "编码", "value": record.get("code", ""), "message": result.message or "创建失败"})
                    else:
                        # [V007.20] else 分支 create 也传 skip_audit=True (第 4 处)
                        result = self.manage_service.create(CreateRequest(
                            object_type=object_type,
                            data=record,
                            skip_audit=True,
                        ))
                        if result.success:
                            success_count += 1
                            created_count += 1
                            _record_success_item(successes, row_num, "create", record, _MAX_DETAIL, code_override=_get_row_code(row, record), name_override=_get_row_name(row, record))
                        else:
                            failed_count += 1
                            errors.append({"row": row_num, "operation": operation_mode, "field": "编码", "value": record.get("code", ""), "message": result.message or "创建失败"})

            except Exception as e:
                logger.error(f"[Import] ERROR: Operation failed - {type(e).__name__}: {str(e)}")
                failed_count += 1
                errors.append({
                    "row": row_num,
                    "operation": operation_mode,
                    "field": "编码",
                    "value": record.get("code", ""),
                    "message": f"{type(e).__name__}: {str(e)}"
                })

        logger.info(f"[Import] 导入完成: success={success_count}, created={created_count}, updated={updated_count}, "
                    f"failed={failed_count}, skipped={skipped_count}, deleted={deleted_count}")
        logger.info(f"[Import] errors: {errors[:5]}")

        return {
            "success": success_count,
            "created": created_count,   # [NEW v1.2.3 2026-06-17] 拆分 created
            "updated": updated_count,   # [NEW v1.2.3 2026-06-17] 拆分 updated
            "failed": failed_count,
            "skipped": skipped_count,
            "deleted": deleted_count,
            "errors": errors[:200],
            "warnings": warnings[:20],  # [NEW v1.2.3 2026-06-17] 告警明细
            # [NEW v1.2.14 2026-06-19] 成功/跳过明细 (前端第 4 步 subtab 用)
            "successes": successes,
            "skipped_items": skipped_items,
        }
