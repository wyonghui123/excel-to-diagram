from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional, Set, Tuple

from meta.core.models import ValueHelpSource
from meta.core.hierarchy_loader import (
    get_dimension_levels,
    get_parent_info_map,
    get_table_map,
)
from meta.core.value_help_accessor import parse_value_filter_conditions


# [R23 2026-07-24] 详情页字段反推: 一次性返回 path (展示用) 和 ids (回填用)
#   业务背景: 详情页 service_module_id 是唯一可操作字段, domain_id/sub_domain_id 由它反推
#   前端通过 ancestor_ids 拿各层级 dim 的 id 直接写入表单, 无需解析路径字符串
#   返回:
#     - ancestor_path: "产品名 > 版本名 > 领域名 > 子领域名" (str, 顶层维度为空串)
#     - ancestor_ids: {"version": 1, "domain": 703, "sub_domain": 138} (按 dim_name → id)
#                    不含当前节点自身, 仅祖先层级
def _build_ancestors(dimension_id: str, instance_id: int, data_source) -> Tuple[str, Dict[str, int], Dict[str, str]]:
    """[R23] 构建维度实例的祖先路径 + 祖先 ids + 祖先 names

    层级链: product → version → domain → sub_domain → service_module → business_object

    复用 permission_dimension_api._PARENT_INFO_MAP / RESOURCE_TABLE_MAP 逻辑
    最多递归 6 层 (product → business_object)

    返回:
        - ancestor_path: "产品名 > 版本名 > 领域名 > 子领域名" (str, 顶层维度为空串)
        - ancestor_ids: {"version": 1, "domain": 703, "sub_domain": 138} (按 dim_name → id)
                       不含当前节点自身, 仅祖先层级
        - [R24 2026-07-24] ancestor_names: {"domain": "采购管理", "sub_domain": "采购需求", ...}
                       用于详情页前端一次性拿到 display 文本, 避免多次异步 resolve
    """
    # [Rule Convergence M1 2026-11-07] 父级映射改由 hierarchies.yaml 驱动（SSOT）。
    _PARENT_INFO_MAP = get_parent_info_map()
    _RESOURCE_TABLE_MAP = get_table_map()

    if dimension_id == 'product':
        return '', {}, {}

    path_parts: List[str] = []
    ids_map: Dict[str, int] = {}
    names_map: Dict[str, str] = {}
    current_dim = dimension_id
    current_id = instance_id

    # 最多递归 6 层
    for _ in range(6):
        parent_info = _PARENT_INFO_MAP.get(current_dim)
        if not parent_info:
            break

        parent_type, parent_table, parent_fk, parent_display = parent_info
        current_table = _RESOURCE_TABLE_MAP.get(current_dim)
        if not current_table:
            break

        try:
            sql = (
                f"SELECT main.{parent_fk}, parent.{parent_display}, parent.code "
                f"FROM {current_table} main "
                f"LEFT JOIN {parent_table} parent ON main.{parent_fk} = parent.id "
                f"WHERE main.id = ?"
            )
            cursor = data_source.execute(sql, [current_id])
            row = cursor.fetchone()
        except Exception:
            break

        if not row:
            break

        parent_id, parent_name, parent_code = row
        if parent_id is None or parent_name is None:
            break

        path_parts.insert(0, str(parent_name))
        ids_map[parent_type] = int(parent_id)
        # [R24] 同时记录编码, 让前端展示 "编码 - 名称"
        names_map[parent_type] = (
            f"{parent_code} - {parent_name}" if parent_code else str(parent_name)
        )

        current_dim = parent_type
        current_id = parent_id

    return " > ".join(path_parts), ids_map, names_map


class ValueHelpProvider(ABC):
    @abstractmethod
    def search(self, query: str, search_fields: List[str],
               filters: Dict[str, Any], page: int, page_size: int,
               sort: List[Dict[str, str]], user_context: Optional[Dict] = None) -> Dict[str, Any]:
        pass

    @abstractmethod
    def resolve(self, value: Any, user_context: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
        pass


class EnumValueHelpProvider(ValueHelpProvider):
    def __init__(self, source: ValueHelpSource):
        self.enum_type_id = source.enum_type_id
        self.filter_by_dimension = source.filter_by_dimension
        self.value_filter = source.value_filter
        self.depends_on = dict(getattr(source, "depends_on", None) or {})
        self.sort_by = source.sort_by
        self._bo_provider = BoValueHelpProvider(ValueHelpSource(
            type="bo",
            target_bo="enum_value",
            value_field="code",
            display_field="name",
            code_field="code",
            apply_target_permissions=False,
        ))

    def _get_fallback_enum_values(self):
        try:
            from meta.core.yaml_loader import registry as _registry
            all_ids = _registry.list_objects() if hasattr(_registry, 'list_objects') else []
            if not all_ids:
                return None
            for obj_id in all_ids:
                meta_obj = _registry.get(obj_id)
                if not meta_obj or not hasattr(meta_obj, 'fields'):
                    continue
                for f in meta_obj.fields:
                    vh = getattr(f, 'value_help', None)
                    if not vh:
                        continue
                    source_type = getattr(getattr(vh, 'source', None), 'type', None)
                    enum_type_id = getattr(getattr(vh, 'source', None), 'enum_type_id', None)
                    if source_type == 'enum' and enum_type_id == self.enum_type_id:
                        enum_vals = getattr(f, 'enum_values', None)
                        if enum_vals:
                            return enum_vals
        except Exception:
            pass
        return None

    def _convert_fallback(self, fallback):
        return [
            {
                "value": item.get("value"),
                "display": item.get("label", str(item.get("value", ""))),
                "code": str(item.get("value", "")),
                "extra": {
                    "color": item.get("color", ""),
                    "icon": item.get("icon", ""),
                }
            }
            for item in fallback
        ]

    def _resolve_depends_on_codes(self, parent_value: Any):
        """调用 YAML 声明的 resolver('module:func') 求允许的枚举 code 列表（不复制领域值域）。"""
        resolver = str((self.depends_on or {}).get("resolver") or "")
        if ":" not in resolver:
            return []
        module_name, func_name = resolver.split(":", 1)
        try:
            import importlib
            module = importlib.import_module(module_name.strip())
            fn = getattr(module, func_name.strip())
            codes = fn(str(parent_value))
        except Exception:
            return []
        if not codes:
            return []
        return [str(code) for code in codes]

    def search(self, query: str, search_fields: List[str],
               filters: Dict[str, Any], page: int, page_size: int,
               sort: List[Dict[str, str]], user_context: Optional[Dict] = None) -> Dict[str, Any]:
        combined_filters = dict(filters)
        combined_filters["enum_type_id"] = self.enum_type_id
        if self.filter_by_dimension:
            mapping = self.filter_by_dimension.get("mapping", {})
            for dim_field in mapping:
                if dim_field in filters:
                    combined_filters["dimensions__" + dim_field] = filters[dim_field]
        if self.value_filter:
            combined_filters.update(self.value_filter)
        allowed_codes = None
        if self.depends_on:
            parent_field = str(self.depends_on.get("parent_field") or "")
            parent_value = combined_filters.pop(parent_field, None) if parent_field else None
            if parent_value in (None, ""):
                if self.depends_on.get("required", True):
                    return {"data": [], "total": 0, "has_more": False}
            else:
                allowed_codes = self._resolve_depends_on_codes(parent_value)
                if not allowed_codes:
                    return {"data": [], "total": 0, "has_more": False}
                combined_filters["code__in"] = ",".join(allowed_codes)
        effective_sort = sort
        if not effective_sort and self.sort_by:
            effective_sort = [{"field": self.sort_by, "direction": "asc"}]
        result = self._bo_provider.search(query, search_fields, combined_filters, page, page_size, effective_sort, user_context)
        total = result.get("total", 0)
        data = result.get("data", [])
        if total > 0 or data:
            return result
        fallback = self._get_fallback_enum_values()
        if fallback:
            converted = self._convert_fallback(fallback)
            if allowed_codes is not None:
                allowed_set = set(allowed_codes)
                converted = [c for c in converted if str(c.get("value")) in allowed_set]
            if query:
                q = query.lower()
                converted = [c for c in converted if q in c.get("display", "").lower() or q in c.get("code", "").lower()]
            return {"data": converted, "total": len(converted), "has_more": False}
        return result

    def resolve(self, value: Any, user_context: Optional[Dict] = None) -> Optional[Dict[str, Any]]:
        result = self._bo_provider.resolve(value, user_context)
        if result:
            return result
        fallback = self._get_fallback_enum_values()
        if fallback:
            for item in fallback:
                item_val = item.get("value")
                if item_val == value or str(item_val) == str(value):
                    return {
                        "value": value,
                        "display": item.get("label", str(value)),
                        "code": str(value),
                    }
        return None


class BoValueHelpProvider(ValueHelpProvider):
    def __init__(self, source: ValueHelpSource):
        self.target_bo = source.target_bo
        self.value_field = source.value_field
        self.display_field = source.display_field
        self.code_field = source.code_field
        self.hierarchy = source.hierarchy
        self.apply_target_permissions = source.apply_target_permissions
        self.value_filter = source.value_filter
        # [F1 2026-10-20] 展示解析口径（缺省同 target_bo）
        self.display_target_bo = getattr(source, 'display_target_bo', '') or ''

    def _resolve_effective_fields(self, meta_obj):
        effective_display = self.display_field
        effective_code = self.code_field
        if meta_obj and hasattr(meta_obj, 'fields') and meta_obj.fields:
            field_ids = {f.id for f in meta_obj.fields}
            db_columns = {f.db_column for f in meta_obj.fields if hasattr(f, 'db_column') and f.db_column}
            all_names = field_ids | db_columns
            if effective_display not in all_names:
                dnf = getattr(meta_obj, 'display_name_field', None)
                if dnf and dnf in all_names:
                    effective_display = dnf
            if effective_code not in all_names:
                for f in meta_obj.fields:
                    if getattr(f, 'unique', False) and f.id in ('code', 'username', 'key'):
                        effective_code = f.id
                        break
        return effective_display, effective_code

    def _lookup_record(self, bo_id: str, value: Any):
        """按指定 BO 取单行（value_field = value）。

        Returns:
            (record, meta_obj)：命中时 record 非空；未命中时 record 为 None，
            meta_obj 仍可能非空（供调用方判定 BO 本身是否存在）。
        """
        from meta.core.yaml_loader import get_meta_object
        from meta.core.bo_engine import BOEngine

        meta_obj = get_meta_object(bo_id)
        if not meta_obj:
            return None, None

        engine = BOEngine(meta_obj)
        filters = [{"field": self.value_field, "op": "eq", "value": value}]
        record = engine.get_record(value, filters=filters)
        return record, meta_obj

    def search(self, query: str, search_fields: List[str],
               filters: Dict[str, Any], page: int, page_size: int,
               sort: List[Dict[str, str]], user_context: Optional[Dict] = None) -> Dict[str, Any]:
        from meta.core.yaml_loader import get_meta_object
        from meta.core.bo_engine import BOEngine

        meta_obj = get_meta_object(self.target_bo)
        if not meta_obj:
            return {"data": [], "total": 0, "has_more": False}

        # [Spec 24 T6] 组织参照的职能过滤入参（不落到 orgs 表的 SQL）
        filters = dict(filters or {})
        org_function_type = None
        if user_context:
            org_function_type = user_context.get('org_function_type')
        if org_function_type is None:
            org_function_type = filters.pop('org_function_type', None)

        effective_display, effective_code = self._resolve_effective_fields(meta_obj)

        engine = BOEngine(meta_obj)
        query_params = {
            "page": page,
            "page_size": page_size,
        }
        if query:
            query_params["search"] = query
            if search_fields:
                query_params["search_fields"] = ",".join(search_fields)

        # [FIX v1.2.4 2026-06-23] ValueHelp 默认排序改为 id asc
        # 原行为: 不传 sort 时, BO Engine 内部 fallback 到 updated_at desc,
        #         导致老数据 (id 小的系统数据如 采购管理 id=703) 沉底
        #         用户在前 50 条看不到, 但搜索能搜到
        # 新行为: 不传 sort 时, 默认按 id asc, 系统数据 (低 id) 始终在前
        #         字母序 (code asc) 在测试数据多时也会被淹没 (e.g. BDT1_* 超过 100 条)
        #         id asc 更稳定, 不会随测试数据变化
        if not sort:
            sort = [{"field": "id", "direction": "asc"}]
        sort_parts = [f"{s['field']}:{s.get('direction', 'asc')}" for s in sort]
        query_params["sort"] = ",".join(sort_parts)

        # 候选过滤条件：入参 filters 与声明的 value_filter 走**同一个**翻译器
        # （后缀剥离 + 操作符归一只有一处实现，见 value_help_accessor）
        filter_conditions = [
            {"field": f, "op": op, "value": val}
            for f, op, val in parse_value_filter_conditions(filters)
        ]

        # [FIX] 入参 filters 的字段名必须存在于当前元对象。否则会一路下沉到
        # SQL 变成 `no such column: xxx` → 500，并把 SQL 细节泄漏给客户端。
        # 这里提前拦截为 ValueError，由 API 层转 400。
        if filter_conditions:
            known_fields = set()
            for _f in getattr(meta_obj, 'fields', []) or []:
                known_fields.add(getattr(_f, 'id', None))
                known_fields.add(getattr(_f, 'db_column', None))
            known_fields.discard(None)
            unknown = sorted({
                c['field'] for c in filter_conditions
                if c['field'] not in known_fields
            })
            if unknown:
                raise ValueError('未知过滤字段: %s' % ', '.join(unknown))

        filter_conditions.extend(
            {"field": f, "op": op, "value": val}
            for f, op, val in parse_value_filter_conditions(self.value_filter or {})
        )

        if self.apply_target_permissions and user_context and not user_context.get("is_admin", False):
            try:
                from meta.core.interceptors.data_permission_interceptor import DataPermissionInterceptor
                dp_interceptor = DataPermissionInterceptor()
                if hasattr(dp_interceptor, 'build_permission_filters'):
                    perm_filters = dp_interceptor.build_permission_filters(
                        self.target_bo, user_context
                    )
                    filter_conditions.extend(perm_filters)
            except Exception:
                pass

        # [Spec 24 T6 2026-11-06] 组织参照收敛：只返回可见（且职能匹配）组织，
        #   避免"列表看不到、参照能选"的越权路径。
        if self.target_bo == 'org' and user_context and not user_context.get('is_admin', False):
            try:
                from meta.core.hook_registry import get_hook
                OrgScopeService = get_hook('org.scope_service')
                scope_service = OrgScopeService(engine._ds)
                if scope_service.mode() != 'off':
                    visible = scope_service.visible_org_ids_for_function(
                        user_context.get('user_id') or user_context.get('id'),
                        org_function_type,
                    )
                    if visible is not None:
                        filter_conditions.append(
                            {"field": "id", "op": "in", "value": sorted(visible)}
                        )
            except Exception as exc:
                import logging
                logging.getLogger(__name__).debug(
                    'org reference scope filter failed: %s', exc)

        results = engine.list_records(
            filters=filter_conditions,
            page=page,
            page_size=page_size,
            sort=sort,
            search=query,
            search_fields=search_fields,
            # [V1.2.1 2026-06-16] apply_target_permissions=False 时跳过底层 dim scope 过滤
            # 跨域关系创建的级联字段 ValueHelp 需要看到域外选项
            skip_data_permission=not self.apply_target_permissions,
        )

        # [2026-10-21 界面词] 枚举字段 → 界面词映射。value_help 候选行是 BO 原始记录，
        #   presentation.display_columns 里的枚举列（如 party_relation 对手侧的 party_type）
        #   若只给原始码会显示 organization / person，故按元数据 label 注入 display_values。
        enum_label_map = {}
        for field in (getattr(meta_obj, "fields", None) or []):
            if not getattr(field, "enum_values", None):
                continue
            mapping = {}
            for ev in field.enum_values:
                if isinstance(ev, dict):
                    mapping[ev.get("value")] = ev.get("label", str(ev.get("value")))
                else:
                    mapping[ev] = str(ev)
            enum_label_map[field.id] = mapping

        data = []
        for record in results.get("data", []):
            item = dict(record)
            item["value"] = record.get(self.value_field)
            item["display"] = record.get(effective_display, "")
            item["code"] = record.get(effective_code, "")
            item["extra"] = {}
            if enum_label_map:
                display_values = {}
                for field_id, mapping in enum_label_map.items():
                    raw = record.get(field_id)
                    if raw in mapping:
                        display_values[field_id] = mapping[raw]
                if display_values:
                    item["display_values"] = display_values
            if self.hierarchy and self.hierarchy.get("enabled"):
                item["extra"]["parent_id"] = record.get(self.hierarchy.get("parent_field", "parent_id"))
                item["extra"]["path"] = record.get(self.hierarchy.get("path_field", "hierarchy_path"), "")
            data.append(item)

        return {
            "data": data,
            "total": results.get("total", 0),
            "has_more": results.get("has_more", False),
        }

    def resolve(self, value: Any, user_context: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
        record, meta_obj = self._lookup_record(self.target_bo, value)
        if not record and self.display_target_bo and self.display_target_bo != self.target_bo:
            # [F1 2026-10-20] 存量值落在候选集口径（视图）之外时，回身份锚取名，
            #   避免编辑态下拉把技术 id 直接暴露给用户（与 enrichment 显示名同口径）。
            record, meta_obj = self._lookup_record(self.display_target_bo, value)
        if not record or not meta_obj:
            return None

        effective_display, effective_code = self._resolve_effective_fields(meta_obj)

        result = {
            "value": record.get(self.value_field),
            "display": record.get(effective_display, ""),
            "code": record.get(effective_code, ""),
        }

        # [R21 2026-07-24] 层级维度: 返回 ancestor_path / ancestor_ids
        #   业务背景: service_module 等层级字段在详情页只读态显示"编码 - 名称"，
        #   通过 hover tooltip 展示完整祖先路径 (产品 > 版本 > 领域 > 子领域 > 服务模块)
        #   顶层维度 (product) 无祖先, ancestor_path 为空字符串
        #   实现复用 permission_dimension_api._build_ancestor_path, 保持与 /instances 接口一致
        # [R23 2026-07-24] 详情页字段反推: 同时返回 ancestor_ids (按 dim_name → id 映射)
        #   场景: 详情页 service_module_id 变化时, 自动回填 sub_domain_id / domain_id / version_id
        #   前端只需读 ancestor_ids[parent_dim] 即可, 无需自己解析路径字符串
        # [Rule Convergence M3 2026-11-07] 层级维度集合由 hierarchies.yaml 派生（FR-002），
        #   不再维护字面量清单；level 0（product）无祖先，故排除。
        HIERARCHY_DIMS = {
            lv.object for lv in get_dimension_levels()
            if lv.level > 0 and lv.level_type == 'entity'
        }
        if self.target_bo in HIERARCHY_DIMS:
            try:
                from meta.api import permission_dimension_api as mda
                mda._get_engine()  # 确保 _data_source 已初始化
                if mda._data_source is not None:
                    raw_id = record.get(self.value_field)
                    if raw_id is not None:
                        # [R23+R24] 调用扩展接口, 一次性拿 ids + names
                        ancestor_path, ancestor_ids, ancestor_names = _build_ancestors(
                            self.target_bo, int(raw_id), mda._data_source
                        )
                        result["ancestor_path"] = ancestor_path
                        result["ancestor_ids"] = ancestor_ids
                        # [R24] ancestor_names: 详情页前端展示用, 避免多次异步 resolve
                        result["ancestor_names"] = ancestor_names
            except Exception:
                # ancestor_path/ancestor_ids 是增强信息, 失败时不影响主流程
                pass

        return result


class CustomValueHelpProvider(ValueHelpProvider):
    def __init__(self, source: ValueHelpSource):
        self.endpoint = source.endpoint
        self.params = source.params

    def search(self, query: str, search_fields: List[str],
               filters: Dict[str, Any], page: int, page_size: int,
               sort: List[Dict[str, str]], user_context: Optional[Dict] = None) -> Dict[str, Any]:
        import requests
        params = dict(self.params)
        params.update({
            "search": query,
            "page": page,
            "pageSize": page_size,
        })
        if search_fields:
            params["search_fields"] = ",".join(search_fields)
        if sort:
            params["sort"] = ",".join(f"{s['field']}:{s.get('direction', 'asc')}" for s in sort)
        params.update(filters)

        try:
            resp = requests.get(self.endpoint, params=params, timeout=10)
            resp.raise_for_status()
            result = resp.json()
            if isinstance(result, dict) and "data" in result:
                return result
            return {"data": result if isinstance(result, list) else [], "total": len(result) if isinstance(result, list) else 0, "has_more": False}
        except Exception:
            return {"data": [], "total": 0, "has_more": False}

    def resolve(self, value: Any, user_context: Optional[Dict] = None) -> Optional[Dict[str, Any]]:
        import requests
        try:
            resp = requests.get(f"{self.endpoint}/resolve", params={"value": value}, timeout=10)
            resp.raise_for_status()
            return resp.json()
        except Exception:
            return None


def get_provider(source: ValueHelpSource) -> ValueHelpProvider:
    if source.type == "enum":
        return EnumValueHelpProvider(source)
    elif source.type == "bo":
        return BoValueHelpProvider(source)
    elif source.type == "custom":
        return CustomValueHelpProvider(source)
    else:
        raise ValueError(f"Unknown value help source type: {source.type}")
