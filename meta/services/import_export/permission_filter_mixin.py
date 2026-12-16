# -*- coding: utf-8 -*-
"""[MODULE] 导出数据权限过滤 Mixin

[DESCRIPTION] P1-③ 第 11 批从 import_export_service.py 抽离，供 ImportExportService 继承。
包含导出查询的数据权限 SQL 片段构建（dim scope 优先 + data_permissions 兜底 + owner 豁免）
与维度范围条件转 SQL 2 个方法。
"""
import logging
from typing import Dict, List

logger = logging.getLogger('meta.services.import_export_service')


class PermissionFilterMixin:
    """导出数据权限过滤。"""

    def _build_permission_filter(self, object_type: str, table_alias: str = '') -> tuple:
        """[FIX v1.2.50 2026-06-22] 构建数据权限过滤 SQL 片段

        复用 query_service._apply_data_permission 的逻辑 (dim scope 优先 + data_permissions fallback)。
        历史 v1.2.49 之前只走 data_permissions 表, 漏掉 dim scope (e.g. relationship
        跨域 source/target 端权限), 导致 export relationship 时 30 条 vs 列表 9 条
        (TEST333 清理了 auto_generated data_permissions 后, dim scope 仍是主要权限来源)。

        [FIX BUG-V014 2026-06-26] 加 owner exception
          - 旧: dim scope 限定 product_id=475, 永远不覆盖 owner
          - 新: OR 上 owner_id = user_id 条件
          - 案例: TEST333 导出 17 个 product 私有 owner=自己, 旧只导出 1 个 public

        优先级 (与 query_service._apply_data_permission 一致):
          1. is_admin → 直接放行
          2. thread-local user (async export) > g.current_user (sync export)
          3. DimensionScopeEngine 派生 dim scope (优先, 与列表接口行为一致)
          4. data_permissions 表 allowed_ids (fallback)
          5. [BUG-V014] owner exception: user 是 owner 时也允许 (无论 dim scope)
        """
        prefix = f"{table_alias}." if table_alias else ""

        try:
            from meta.services.auth_middleware import get_current_user, is_admin
            from meta.services.data_permission_service import DataPermissionService

            # [FIX v1.2.50 2026-06-22] 优先级: thread-local user (async) > g.current_user (sync)
            #   async 导出时 flask.g 不可用, 必须从 thread-local 拿
            user = None
            try:
                from meta.services.query_service import _get_thread_user, _get_thread_user_id
                user = _get_thread_user()
                thread_uid = _get_thread_user_id()
            except Exception:
                thread_uid = None
            if not user:
                user = get_current_user()
                if user:
                    thread_uid = user.get('user_id')

            if not user or is_admin(user):
                return "", []

            user_id = user.get('user_id') or thread_uid
            if not user_id:
                return "", []

            # [FIX v1.2.50 2026-06-22] Step 1: 尝试 dim scope (复用 query_service._try_apply_dimension_scope 逻辑)
            #   关键: relationship 的 dim scope 表达式形如
            #   "source_bo_id IN (SELECT ...) OR target_bo_id IN (SELECT ...)"
            #   必须把 dim scope 条件拼到 SQL 中, 而不是只查 data_permissions 表
            dim_scope_applied = False  # [FIX BUG-V020 2026-06-27] 是否走了 dim scope 主路径
            try:
                from meta.services.dimension_scope_engine import DimensionScopeEngine
                from meta.core.interceptors.data_permission_interceptor import DataPermissionInterceptor
                from meta.services.query_service import _thread_local

                effective_user_id = getattr(_thread_local, 'user_id', None) or user_id
                from meta.core.tenant_sql_guard import tenant_condition
                gr_clause, gr_params = tenant_condition(
                    'org_permission_sets', self.data_source, column_prefix='gr.')
                ugm_clause, ugm_params = tenant_condition(
                    'org_members', self.data_source, column_prefix='ugm.')
                extra = ''
                if gr_clause:
                    extra += ' AND ' + gr_clause
                if ugm_clause:
                    extra += ' AND ' + ugm_clause
                cursor = self.data_source.execute(
                    """SELECT DISTINCT gr.permission_set_id
                       FROM org_permission_sets gr
                       JOIN org_members ugm ON gr.org_id = ugm.org_id
                       WHERE ugm.user_id = ?""" + extra,
                    [effective_user_id] + gr_params + ugm_params
                )
                role_ids = [row[0] for row in cursor.fetchall()]

                if role_ids:
                    engine = DimensionScopeEngine(self.data_source)
                    per_role_conds = []
                    # [V2.2 2026-07-22] Spec 08: 新结构 + wildcard 处理
                    #   任一 role 的 object_type wildcard-only → 全可见 → 不应用 dim scope 过滤
                    from meta.services.dimension_scope_engine import (
                        _dim_has_any_values as _has_any,
                        _dim_is_wildcard as _is_wc,
                        _dim_exclude_values as _exclude_of,
                    )
                    for permission_set_id in role_ids:
                        try:
                            expanded = engine.expand_dimension_values(permission_set_id)
                            dim_data = expanded.get(object_type)
                            # wildcard-only (无 exclude) → 全可见 → 跳过 dim scope 过滤
                            if _has_any(dim_data) and _is_wc(dim_data) and not _exclude_of(dim_data):
                                logger.info(
                                    f"[_build_permission_filter] user={effective_user_id} role={permission_set_id} "
                                    f"object_type={object_type} wildcard-only → 全可见, 跳过 dim scope"
                                )
                                return "", []  # 不应用 dim scope 过滤
                            data_conditions = engine.derive_data_conditions(permission_set_id)
                            cond_expr = data_conditions.get(object_type)
                            if not cond_expr:
                                continue
                            conds = DataPermissionInterceptor._parse_compound_expr(cond_expr)
                            if conds:
                                per_role_conds.append(conds)
                                logger.info(
                                    f"[_build_permission_filter] user={effective_user_id} role={permission_set_id} "
                                    f"object_type={object_type} -> {len(conds)} conds"
                                )
                        except Exception as e:
                            logger.warning(f"[_build_permission_filter] role {permission_set_id} derive failed: {e}")
                            continue

                    if per_role_conds:
                        sql_fragment = self._dim_scope_conds_to_sql(per_role_conds, prefix)
                        if sql_fragment:
                            # [FIX BUG-V020 2026-06-27] dim scope 主路径也必须叠加 owner exception
                            # 之前 dim scope 路径直接 return, owner exception (BUG-V014) 只在
                            # fallback (data_permissions) 路径生效,导致 user 自己 owner 的
                            # 私有产品被 dim scope 严格过滤掉,导出只返回少数几个产品
                            # 案例: TEST333 通过 group 加入 role 5433,dim_scope=[475],
                            #       但 owner_id=3385 的 TESTVVVX/TESTVVVVV 都不在 dim_scope,
                            #       导出只返回 1 条 (供应链) 而非 3 条
                            base_sql = f" AND ({sql_fragment})"
                            base_params = []
                            dim_scope_applied = True
            except Exception as e:
                logger.warning(f"[_build_permission_filter] dim scope path failed: {e}, falling back to data_permissions")

            if not dim_scope_applied:
                # [FIX v1.2.50 2026-06-22] Step 2: Fallback to data_permissions table
                perm_service = DataPermissionService(self.data_source)
                allowed_ids = perm_service.get_allowed_resource_ids(user_id, object_type)

                if allowed_ids is None:
                    # None 表示无权限配置，允许全部 (与 query_service._apply_data_permission 一致)
                    return "", []

                if not allowed_ids:
                    # 空列表表示无任何权限，返回不可能匹配的条件
                    return f" AND {prefix}id = -1", []

                placeholders = ','.join(['?'] * len(allowed_ids))
                base_sql = f" AND {prefix}id IN ({placeholders})"
                base_params = list(allowed_ids)

        except Exception as e:
            logger.warning(f"[_build_permission_filter] failed: {e}")
            return "", []

        # [FIX BUG-V014 2026-06-26] owner exception
        # 与 data_permission_interceptor._add_owner_exception 一致
        # product 走 direct owner_id; 子对象走 chain_owner_resolver
        # 注: 这条 SQL 只在 export 路径直接调用时生效 (旧 fallback),
        #     cascade export 走 query_service.search 路径, owner exception 需在 search 内处理
        try:
            from meta.core.models import registry
            from meta.services.chain_owner_resolver import build_owner_exception_subquery
            meta = registry.get(object_type)
            if meta and user_id:
                if object_type == 'product':
                    # product 直接用 owner_id
                    owner_sql = f" OR {prefix}owner_id = ?"
                    owner_params = [user_id]
                else:
                    # [FIX BUG-V050] 使用 build_owner_exception_subquery 代替硬编码 product_id
                    # 支持 version/domain/sub_domain + service_module/business_object
                    owner_subquery = build_owner_exception_subquery(None, object_type, user_id)
                    if owner_subquery:
                        owner_sql = f" OR {prefix}id IN ({owner_subquery})"
                        owner_params = []
                    else:
                        owner_sql = ""
                        owner_params = []
                if owner_sql:
                    logger.info(
                        f'[_build_permission_filter BUG-V014] adding owner exception for {object_type}: '
                        f'{owner_sql.strip()}'
                    )
                    # 替换 leading " AND " 为 " OR " (因为 SQL 是 AND-prefixed)
                    if base_sql.startswith(" AND "):
                        combined_sql = f" AND ({base_sql[5:]} {owner_sql})"
                    else:
                        combined_sql = f"{base_sql} {owner_sql}"
                    return combined_sql, base_params + owner_params
        except Exception as e:
            logger.warning(f"[_build_permission_filter BUG-V014] owner exception failed: {e}")

        return base_sql, base_params

    def _dim_scope_conds_to_sql(self, per_role_conds: List[List[Dict]], prefix: str = '') -> str:
        """[FIX v1.2.50 2026-06-22] 将 dim scope conds (来自 DimensionScopeEngine) 转为 SQL 片段

        Args:
            per_role_conds: list of [cond, cond, ...] 每个 role 一组 conds
            prefix: 表别名前缀 (e.g. "r." 表示用 r.source_bo_id 而非 source_bo_id)

        Returns:
            SQL 字符串 (e.g. "r.source_bo_id IN (SELECT ...) OR r.target_bo_id IN (SELECT ...)")
            或空字符串
        """
        if not per_role_conds:
            return ""

        def _cond_to_sql(c: Dict) -> str:
            op = c.get('operator', 'eq')
            field = c.get('field')
            if not field:
                return '1=1'
            fq_field = f"{prefix}{field}" if prefix else field
            if op == 'in':
                values = c.get('values') or c.get('value') or []
                if isinstance(values, list):
                    vals = ', '.join(str(v) for v in values)
                else:
                    vals = str(values)
                return f"{fq_field} IN ({vals})"
            elif op == 'eq':
                return f"{fq_field} = {c.get('value')}"
            elif op == 'in_subquery':
                # [FIX v1.2.50] subquery 内可能也引用其它表, 不强加 prefix
                #   当前 dim scope 生成的 subquery 不会引用主表别名 (r.), 保持原样
                return f"{fq_field} IN ({c.get('value')})"
            return '1=1'

        def _flatten(conds: List[Dict], leaf_op: str = 'OR') -> str:
            """将一组 conds 转为 SQL 字符串 (顶层 OR 拼接, 嵌套 group 按 type)

            [V007.46 BUG-FIX] leaf_op 参数控制裸 leaf 条件(无 type 标记)的拼接方式:
              - 多角色路径: leaf_op='OR' (顶层 OR-of-AND)
              - 单角色路径: leaf_op='AND' (同一 role 内多个 leaf 是 AND 关系)
            背景: 与 BUG-V027-pt2 (query_service._try_apply_dimension_scope) 完全同源,
                  但 export 路径未被覆盖. V007.44 dev-agent 改了 deploy_bundle 但工作树
                  未改, 部署时回滚. 之前对所有 leaf 用 OR 拼接, 单角色时错.
            """
            parts = []
            for c in conds:
                t = c.get('type')
                if t == 'or':
                    inner = c.get('conditions', [])
                    inner_sqls = [_cond_to_sql(cc) for cc in inner if cc.get('operator')]
                    if inner_sqls:
                        parts.append('(' + ' OR '.join(inner_sqls) + ')')
                elif t == 'and':
                    inner = c.get('conditions', [])
                    inner_sqls = [_cond_to_sql(cc) for cc in inner if cc.get('operator')]
                    if inner_sqls:
                        parts.append('(' + ' AND '.join(inner_sqls) + ')')
                elif c.get('operator'):
                    parts.append(_cond_to_sql(c))
            if not parts:
                return ''
            # [V007.46 BUG-FIX] 顶层拼接按 leaf_op (OR/AND)
            return f' {leaf_op} '.join(parts)

        if len(per_role_conds) == 1:
            # [V007.46 BUG-FIX] 单角色: 裸 leaf 条件之间是 AND 关系
            return _flatten(per_role_conds[0], leaf_op='AND')

        # 多 role → OR-of-AND across roles
        all_segments = []
        for conds in per_role_conds:
            sql = _flatten(conds)
            if sql:
                all_segments.append(sql)
        if not all_segments:
            return ''
        return ' OR '.join(all_segments)
