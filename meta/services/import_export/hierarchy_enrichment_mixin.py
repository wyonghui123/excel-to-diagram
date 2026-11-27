# -*- coding: utf-8 -*-
"""[MODULE] 层级信息注入 / enrichment 预加载 Mixin

[DESCRIPTION] P1-③ 第 6 批从 import_export_service.py 抽离，供 ImportExportService 继承。
包含导出层级路径注入、enrichment 批量缓存、annotation 目标补全等 6 个方法。
"""
import logging
from typing import Any, Dict, List, Optional

from meta.core.models import MetaObject, QueryOperator, registry
from meta.core.tenant_sql_guard import tenant_condition
from meta.services.query_service import QueryCondition, SearchRequest

logger = logging.getLogger('meta.services.import_export_service')


class HierarchyEnrichmentMixin:
    """导出链路中的层级信息注入与 enrichment 批量预加载。"""

    def _inject_hierarchy_info(self, data: List[Dict[str, Any]], object_type: str,
                               filters: Optional[Dict[str, Any]],
                               options: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:

        meta_obj = registry.get(object_type)

        # [perf-2026-06-30] Batch 预加载: 解决 _enrich_annotation_target /
        #   _enrich_relationship_record / _add_hierarchy_fields 的 N+1 问题.
        #   TTTTT000/V11: ~18887 annotation/relationship, 每条 ~1-2 次 SQL → 37000+ 查询
        #   优化后: 1-7 次批量 IN 查询替代 N 次单条查询.
        enrichment_cache = self._build_enrichment_cache(data, object_type, meta_obj)
        # [perf-2026-06-30] 设置实例变量供 _add_hierarchy_fields / _get_parent_record 使用
        self._current_enrichment_cache = enrichment_cache
        # [diag-2026-07-02] 统计 fallback 查询次数 (缓存未命中走 page_size=1)
        self._parent_fallback_count = 0
        import time as _time
        _t0 = _time.time()
        try:
            for i, record in enumerate(data):
                if i > 0 and i % 500 == 0:
                    logger.info(f"[HierProgress] {object_type} {i}/{len(data)} elapsed={_time.time()-_t0:.1f}s fallback={self._parent_fallback_count}")
                if options and options.get("include_hierarchy_path", True):
                    record["层级路径"] = self._build_hierarchy_path(record, meta_obj)

                self._add_hierarchy_fields(record, meta_obj, options, enrichment_cache)

                # [FIX 2026-06-24] annotation 是多态关联 (target_type/target_id),
                #   _add_hierarchy_fields 走 parent_object 链不适用 (annotation 无 parent_object),
                #   必须在这里特殊处理 target_code / target_name.
                if object_type == 'annotation':
                    self._enrich_annotation_target(record, enrichment_cache)

                if object_type == 'relationship':
                    self._enrich_relationship_record(record, enrichment_cache)
        finally:
            logger.info(f"[HierProgress] {object_type} DONE total={len(data)} elapsed={_time.time()-_t0:.1f}s fallback={self._parent_fallback_count}")
            self._current_enrichment_cache = None

        return data

    def _get_table_columns_set(self, table_name: str) -> set:
        """[perf-2026-07-02] 用 PRAGMA table_info 获取表的实际列名集合.

        versions 表没有 code 列 (业务键是 name), 其他层级表都有.
        用于链式预加载构建动态 SELECT, 避免硬编码 'id, code, name' 导致的
        "no such column: code" 错误.

        结果缓存到 self._table_columns_cache, 整个 export 流程只查一次 PRAGMA.
        """
        if not hasattr(self, '_table_columns_cache'):
            self._table_columns_cache = {}
        if table_name in self._table_columns_cache:
            return self._table_columns_cache[table_name]
        cols = set()
        try:
            rows = self.data_source.execute(
                f"PRAGMA table_info({table_name})"
            ).fetchall()
            for row in rows:
                # row: (cid, name, type, notnull, dflt_value, pk)
                if row and row[1]:
                    cols.add(row[1])
        except Exception as e:
            logger.debug(f"[TableCols] PRAGMA table_info({table_name}) 失败: {e}")
        self._table_columns_cache[table_name] = cols
        return cols

    def _build_enrichment_cache(self, data: List[Dict[str, Any]], object_type: str,
                                 meta_obj) -> Dict[str, Any]:
        """[perf-2026-06-30] 批量预加载 enrichment 所需的目标/层级数据.

        Returns:
            dict 含 4 个子缓存:
              - 'target_by_id': {(target_type, target_id): (code, name)}  (annotation 用)
              - 'bo_with_hierarchy': {bo_id: {id, code, name, sub_domain_name, domain_name}}
                                     (relationship source/target BO 用, 含 JOIN 层级)
              - 'parent_by_type_id': {(object_type, id): {id, code, name, ...}}
                                     (任何含父级字段的对象, _add_hierarchy_fields 用)
        """
        cache = {
            'target_by_id': {},
            'bo_with_hierarchy': {},
            'parent_by_type_id': {},
        }
        if not data:
            return cache

        try:
            from meta.services.permission_dimension_engine import RESOURCE_TABLE_MAP

            # === 1. annotation target 收集 ===
            if object_type == 'annotation':
                target_ids_by_type = {}
                for record in data:
                    ttype = record.get('target_type', '')
                    tid = record.get('target_id')
                    if ttype and tid is not None and RESOURCE_TABLE_MAP.get(ttype):
                        target_ids_by_type.setdefault(ttype, set()).add(tid)
                # 批量查
                for ttype, ids in target_ids_by_type.items():
                    try:
                        if ttype == 'relationship':
                            rows = self.data_source.execute(
                                f"SELECT id, relation_code, relation_desc, source_code, target_code "
                                f"FROM {RESOURCE_TABLE_MAP[ttype]} WHERE id IN ({','.join('?' * len(ids))})",
                                list(ids)
                            ).fetchall()
                            for row in rows:
                                code = row[1] or ''
                                name = row[2] or ' -> '.join(filter(None, [row[3], row[4]]))
                                cache['target_by_id'][(ttype, row[0])] = (code, name)
                        else:
                            rows = self.data_source.execute(
                                f"SELECT id, code, name FROM {RESOURCE_TABLE_MAP[ttype]} "
                                f"WHERE id IN ({','.join('?' * len(ids))})",
                                list(ids)
                            ).fetchall()
                            for row in rows:
                                cache['target_by_id'][(ttype, row[0])] = (row[1] or '', row[2] or '')
                    except Exception as e:
                        logger.debug(f"[EnrichmentCache] target 预加载 {ttype} 失败: {e}")

            # === 2. relationship BO (含层级 JOIN) 收集 ===
            if object_type == 'relationship':
                bo_ids = set()
                for record in data:
                    sid = record.get('source_bo_id')
                    tid = record.get('target_bo_id')
                    if sid:
                        bo_ids.add(sid)
                    if tid:
                        bo_ids.add(tid)
                if bo_ids:
                    # 动态构建 LEFT JOIN 链 (bo → sm → sd → d)
                    built = self._build_hierarchy_join_sql('business_object', list(bo_ids))
                    if built:
                        sql, sql_params = built
                        try:
                            rows = self.data_source.execute(
                                sql, tuple(sql_params)).fetchall()
                            for row in rows:
                                # SELECT 顺序: id, code, name, sm_name, sd_name, d_name
                                cache['bo_with_hierarchy'][row[0]] = {
                                    'id': row[0],
                                    'code': row[1] or '',
                                    'name': row[2] or '',
                                    'sub_domain_name': row[3] or '',
                                    'domain_name': row[4] or '',
                                }
                        except Exception as e:
                            logger.debug(f"[EnrichmentCache] BO 预加载失败: {e}")

            # === 3. _add_hierarchy_fields / _build_hierarchy_path 父级链收集 ===
            # [perf-2026-07-02] 链式批量预加载: 逐层向上收集 id 并批量查询,
            #   之前只在 parent_obj == 'version' 时 break, 且只从 data 收集 id,
            #   导致 BO 记录里只有 service_module_id, 上面的 sub_domain/domain/version/product
            #   全部走 page_size=1 查询 (3230 BO × 5 层 = 16150 次).
            # 现在改成链式: 先批量查 service_module (拿到 sub_domain_id), 再批量查 sub_domain,
            #   逐层向上, 每层 1 次批量 IN 查询, 5 层共 5 次查询.
            from meta.services.config_driven_hierarchy_filter import HierarchyConfigLoader
            levels = HierarchyConfigLoader.get_levels()
            object_to_level = {l.get('object'): l for l in levels if l.get('object')}
            chain = []  # [(parent_object, fk_field), ...]
            current = object_type
            while current:
                lvl = object_to_level.get(current, {})
                parent_obj = lvl.get('parent_object')
                if not parent_obj:
                    break
                fk = lvl.get('foreign_key_field')
                if not fk:
                    break
                chain.append((parent_obj, fk))
                current = parent_obj

            # 链式批量预加载: 逐层向上
            current_records = data
            logger.debug(f"[EnrichmentCache] object_type={object_type}, chain={chain}, data_keys={list(data[0].keys())[:15] if data else []}")
            for parent_obj, fk_field in chain:
                # 从当前层记录收集 parent_obj 的 id
                ids = set()
                for rec in current_records:
                    pid = rec.get(fk_field)
                    if pid:
                        ids.add(pid)
                logger.debug(f"[EnrichmentCache] chain step: parent_obj={parent_obj}, fk_field={fk_field}, ids_count={len(ids)}, current_records={len(current_records)}")
                if not ids:
                    break

                parent_level = object_to_level.get(parent_obj, {})
                parent_table = parent_level.get('table_name')
                # 这一层自身的 parent_fk (用于下一层上溯), 如 service_module 的 sub_domain_id
                parent_fk_field = parent_level.get('foreign_key_field')

                next_records = []
                if not parent_table:
                    # fallback: query_service
                    try:
                        result = self.query_service.search(SearchRequest(
                            object_type=parent_obj,
                            conditions=[QueryCondition(field="id", operator=QueryOperator.IN,
                                                       values=list(ids))],
                            page=1,
                            page_size=len(ids),
                        ))
                        next_records = result.data or []
                        for item in next_records:
                            cache['parent_by_type_id'][(parent_obj, item.get('id'))] = item
                    except Exception as e:
                        logger.debug(f"[EnrichmentCache] parent (fallback) {parent_obj} 预加载失败: {e}")
                        break
                else:
                    # [perf-2026-07-02] 动态构建 select_cols 适配实际表 schema.
                    #   versions 表没有 code 列 (业务键是 name), 硬编码 'id, code, name'
                    #   会触发 "no such column: code", 导致整层 fallback 到 page_size=1
                    #   查询 (3230 BO × 2 层 = 6460+ 次查询).
                    cols = self._get_table_columns_set(parent_table)
                    select_cols = ['id']
                    if 'code' in cols:
                        select_cols.append('code')
                    if 'name' in cols:
                        select_cols.append('name')
                    if parent_fk_field and parent_fk_field in cols and parent_fk_field not in select_cols:
                        select_cols.append(parent_fk_field)
                    col_index = {c: i for i, c in enumerate(select_cols)}

                    try:
                        sql = (
                            f"SELECT {', '.join(select_cols)} FROM {parent_table} "
                            f"WHERE id IN ({','.join('?' * len(ids))})"
                        )
                        rows = self.data_source.execute(sql, list(ids)).fetchall()
                        for row in rows:
                            rec = {'id': row[col_index['id']]}
                            if 'code' in col_index:
                                rec['code'] = row[col_index['code']] or ''
                            if 'name' in col_index:
                                rec['name'] = row[col_index['name']] or ''
                            if parent_fk_field and parent_fk_field in col_index:
                                rec[parent_fk_field] = row[col_index[parent_fk_field]]
                            cache['parent_by_type_id'][(parent_obj, rec['id'])] = rec
                            next_records.append(rec)
                    except Exception as e:
                        logger.warning(f"[EnrichmentCache] parent {parent_obj} 预加载失败: {e}, sql={sql if 'sql' in dir() else 'N/A'}")
                        break

                # 下一层的 current_records 是这一层返回的记录
                current_records = next_records

        except Exception as e:
            logger.warning(f"[EnrichmentCache] 构建缓存失败: {e}")

        logger.info(f"[EnrichmentCache] object_type={object_type}, records={len(data)}, "
                    f"target_cache={len(cache['target_by_id'])}, "
                    f"bo_cache={len(cache['bo_with_hierarchy'])}, "
                    f"parent_cache={len(cache['parent_by_type_id'])}")
        return cache

    def _build_hierarchy_join_sql(self, object_type: str, ids: list):
        """[perf-2026-06-30] 构建 BO + 层级链 LEFT JOIN SQL, 一次查所有 BO 及其层级.

        Returns ``(sql, params)`` 或 None (无法构建时)。LEFT JOIN 父表的
        租户谓词进 ON 子句，主表谓词进 WHERE。

        注意: meta.core.models.registry 可能未在测试/独立调用中加载, 所以
        本方法优先从 hierarchies.yaml 读 table_name, 失败时再 fallback 到 registry.
        """
        try:
            from meta.services.config_driven_hierarchy_filter import HierarchyConfigLoader
            levels = HierarchyConfigLoader.get_levels()
            object_to_level = {l.get('object'): l for l in levels if l.get('object')}
            # [FIX 2026-06-30] 优先用 yaml 的 table_name (registry 可能未加载)
            level = object_to_level.get(object_type, {})
            table_name = level.get('table_name')
            if not table_name:
                meta_obj = registry.get(object_type)
                if meta_obj:
                    table_name = meta_obj.table_name
            if not table_name:
                return None

            join_parts = []
            join_params = []
            select_parts = ["t0.id", "t0.code", "t0.name"]
            table_idx = 0
            current = object_type
            while current:
                level = object_to_level.get(current, {})
                parent_object = level.get('parent_object')
                if not parent_object or parent_object == 'version':
                    break
                parent_level = object_to_level.get(parent_object, {})
                parent_table = parent_level.get('table_name')
                fk_field = level.get('foreign_key_field')
                if not parent_table or not fk_field:
                    break
                table_idx += 1
                parent_alias = "t{0}".format(table_idx)
                child_alias = "t{0}".format(table_idx - 1)
                on_clause = "{0}.{1} = {2}.id".format(
                    child_alias, fk_field, parent_alias)
                scope_sql, scope_params = tenant_condition(
                    parent_table, self.data_source,
                    column_prefix=parent_alias + '.')
                if scope_sql:
                    on_clause += ' AND ' + scope_sql
                    join_params.extend(scope_params)
                join_parts.append(
                    "LEFT JOIN {0} {1} ON {2}".format(
                        parent_table, parent_alias, on_clause
                    )
                )
                name_key = parent_object + '_name'
                select_parts.append("{0}.name as {1}".format(parent_alias, name_key))
                current = parent_object

            where_sql = "t0.id IN ({0})".format(','.join('?' * len(ids)))
            base_sql, base_params = tenant_condition(
                table_name, self.data_source, column_prefix='t0.')
            if base_sql:
                where_sql += ' AND ' + base_sql
            sql = ("SELECT {0} FROM {1} t0 {2} "
                   "WHERE {3}").format(
                ', '.join(select_parts),
                table_name,
                ' '.join(join_parts),
                where_sql,
            )
            return sql, join_params + list(ids) + base_params
        except Exception:
            return None

    def _enrich_annotation_target(self, record: Dict[str, Any],
                                  enrichment_cache: Optional[Dict[str, Any]] = None):
        """[FIX 2026-06-24] 填充 annotation 的 target_code / target_name.

        annotation 是多态关联: target_type + target_id 指向 parent 对象.
        普通 _add_hierarchy_fields 走 meta_obj.parent_object 链, 对 annotation 无效
        (annotation 无 parent_object 字段). 这里直接查 parent 表填 target_code/target_name.

        使用 self.data_source 直接 SQL 查询, 绕过 query_service 的 RBAC 过滤
        (query_service 在 export 上下文可能过滤掉 target 记录, 导致 target_code 全空).

        [perf-2026-06-30] 支持 enrichment_cache 批量预加载, 避免 N+1.
        """
        target_type = record.get('target_type', '')
        target_id = record.get('target_id')
        if not target_type or not target_id:
            return

        # [perf-2026-06-30] 优先从缓存查
        if enrichment_cache is not None:
            cached = enrichment_cache.get('target_by_id', {}).get((target_type, target_id))
            if cached:
                target_code, target_name = cached
                if target_code:
                    record['target_code'] = target_code
                if target_name:
                    record['target_name'] = target_name
                return

        try:
            from meta.services.permission_dimension_engine import RESOURCE_TABLE_MAP
            table_name = RESOURCE_TABLE_MAP.get(target_type)
            if not table_name:
                return

            target_code = ''
            target_name = ''
            if target_type == 'relationship':
                row = self.data_source.execute(
                    f"SELECT relation_code, relation_desc, source_code, target_code FROM {table_name} WHERE id = ?",
                    [target_id]
                ).fetchone()
                if row:
                    target_code = row[0] or ''
                    target_name = row[1] or ' -> '.join(filter(None, [row[2], row[3]]))
            else:
                row = self.data_source.execute(
                    f"SELECT code, name FROM {table_name} WHERE id = ?",
                    [target_id]
                ).fetchone()
                if row:
                    target_code = row[0] or ''
                    target_name = row[1] or ''

            if target_code:
                record['target_code'] = target_code
            if target_name:
                record['target_name'] = target_name
        except Exception as e:
            logger.debug(f'[_enrich_annotation_target] failed for {target_type}({target_id}): {e}')

    def _build_hierarchy_path(self, record: Dict[str, Any], meta_obj: MetaObject) -> str:
        """构建层级路径"""
        parts = []
        current_obj = meta_obj
        current_record = record
        
        while current_obj:
            name = current_record.get("name") or current_record.get(current_obj.id + "_name") or ""
            if name:
                parts.insert(0, name)
            
            if current_obj.parent_object:
                parent_obj = registry.get(current_obj.parent_object)
                parent_id = current_record.get(current_obj.parent_object + "_id")
                if parent_obj and parent_id:
                    parent_record = self._get_parent_record(current_obj.parent_object, parent_id)
                    current_obj = parent_obj
                    current_record = parent_record
                else:
                    break
            else:
                break
        
        return "/".join(parts)
