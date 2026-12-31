# -*- coding: utf-8 -*-
"""
查询时填充引擎（Enrichment Engine）

核心职责：
1. 从冗余注册表获取虚拟冗余字段定义
2. 根据 join_path 自动生成 JOIN 查询
3. 批量填充记录的虚拟字段
4. 替代 _enrich_record_with_names() 的硬编码实现

设计参考：
- SAP CDS View 的 SELECT 从 CDS 投影
- Salesforce 的 Formula Field 运行时计算
- Palantir Ontology 的 derived property 解析

使用示例：
    from meta.core.enrichment_engine import enrichment_engine
    
    # 填充单条记录
    record = enrichment_engine.enrich_one('relationship', record)
    
    # 批量填充
    records = enrichment_engine.enrich_batch('business_object', records)
"""

from typing import List, Dict, Any, Optional, Set
import logging
import re

from meta.core.redundancy_registry import (
    RedundancyRegistry,
    RedundancyDef,
    RedundancyType,
    JoinStep,
)
from meta.core.cache import LRUTTLCache, is_cache_disabled

logger = logging.getLogger(__name__)

# 显示格式模板的占位符（`{名字}`）
_DISPLAY_FORMAT_TOKEN_RE = re.compile(r'\{(\w+)\}')


def _apply_single_token_display_format(display_value, display_field, fmt):
    """套用「单占位符型」显示格式，否则原样返回 display_value。

    只处理占位符集合 == {display_field} 的模板（如 `"行 {line_no}"`），
    即模板只引用显示字段本身、其余全是字面量。
    `"{code} - {name}"` 这类多字段模板、空模板、占位符缺失/异常一律不套用，
    保证「前缀型」格式之外的显示行为零变化。
    """
    if display_value is None:
        return None
    if not fmt or not isinstance(fmt, str):
        return display_value
    field_name = display_field or 'name'
    tokens = set(_DISPLAY_FORMAT_TOKEN_RE.findall(fmt))
    if tokens != {field_name}:
        return display_value
    try:
        return fmt.format(**{field_name: display_value})
    except (KeyError, ValueError, IndexError, TypeError):
        return display_value


class EnrichmentEngine:
    """查询时填充引擎
    
    根据元模型的 redundancy 声明，自动填充虚拟冗余字段。
    支持单层和多层 JOIN 路径。
    """
    
    def __init__(self, data_source, registry: RedundancyRegistry):
        self.ds = data_source
        self.registry = registry

        # [FR-002] 有界缓存：默认 LRU + TTL，可用 META_ENRICHMENT_CACHE_DISABLED=1 关闭
        if is_cache_disabled():
            self._name_cache: Any = {}
            self._record_cache: Any = {}
        else:
            self._name_cache = LRUTTLCache(max_size=10000, ttl_seconds=300)
            self._record_cache = LRUTTLCache(max_size=10000, ttl_seconds=300)

    @staticmethod
    def _cache_get(cache, key: str, default=None):
        """读取缓存桶，兼容 Dict 与 LRUTTLCache"""
        value = cache.get(key)
        return default if value is None else value

    @staticmethod
    def _cache_set(cache, key: str, value) -> None:
        """写入缓存桶，兼容 Dict 与 LRUTTLCache"""
        if isinstance(cache, LRUTTLCache):
            cache.set(key, value)
        else:
            cache[key] = value

    @staticmethod
    def _tenant_cache_prefix() -> str:
        """缓存按租户隔离：桶键带租户前缀，禁止跨租户复用显示名/引用记录。"""
        from meta.core.tenant_context import current_tenant_id
        return 't%d:' % int(current_tenant_id())

    def _bucket_key(self, bucket_key: str) -> str:
        return self._tenant_cache_prefix() + str(bucket_key)

    def _cache_bucket(self, cache, bucket_key: str) -> Dict[Any, Any]:
        """获取（不存在则创建）缓存桶（桶键按租户隔离）"""
        scoped_key = self._bucket_key(bucket_key)
        bucket = self._cache_get(cache, scoped_key)
        if bucket is None:
            bucket = {}
            self._cache_set(cache, scoped_key, bucket)
        return bucket

    def _tenant_scope_parts(self, table_name: str):
        """租户表追加 ``tenant_id = ?``；平台/豁免/共享表返回空（不误加谓词）。"""
        from meta.core.tenancy import is_tenant_scoped
        if not table_name or not is_tenant_scoped(table_name):
            return '', []
        from meta.core.tenant_sql_guard import has_tenant_column, tenant_condition
        if not has_tenant_column(self.ds, str(table_name)):
            return '', []
        return tenant_condition(str(table_name), self.ds)
    
    def enrich_one(self, object_type: str, record: Dict[str, Any]) -> Dict[str, Any]:
        """填充单条记录的虚拟冗余字段
        
        Args:
            object_type: 对象类型
            record: 原始记录
            
        Returns:
            填充后的记录
        """
        if not record:
            return record
        
        obj_reds = self.registry.get_object_redundancies(object_type)
        if not obj_reds:
            return record
        
        virtual_reds = {
            fid: red for fid, red in obj_reds.items()
            if red.redundancy_type in (RedundancyType.VIRTUAL, RedundancyType.RESOLUTION)
        }
        
        if not virtual_reds:
            return record
        
        enriched = dict(record)

        # [FR-003] 单条记录也走 batch 路径，避免 N+1 与两套解析逻辑
        self.enrich_batch(object_type, [enriched])

        return enriched
    
    def enrich_batch(self, object_type: str, records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """批量填充记录的虚拟冗余字段

        使用批量查询优化性能，避免 N+1 问题。

        Args:
            object_type: 对象类型
            records: 原始记录列表

        Returns:
            填充后的记录列表
        """
        if not records:
            return records

        obj_reds = self.registry.get_object_redundancies(object_type)
        if not obj_reds:
            return records

        virtual_reds = {
            fid: red for fid, red in obj_reds.items()
            if red.redundancy_type in (RedundancyType.VIRTUAL, RedundancyType.RESOLUTION)
        }

        if not virtual_reds:
            return records

        for field_id, red_def in virtual_reds.items():
            self._enrich_field_batch(records, field_id, red_def)

        return records

    def _enrich_field(self, record: Dict[str, Any], field_id: str, red_def: RedundancyDef):
        """填充单个字段"""
        source_id = record.get(red_def.source_field)
        if source_id is None:
            return

        if red_def.join_path:
            value = self._resolve_join_path(red_def.join_path, source_id)
        else:
            value = self._resolve_simple(red_def, source_id)

        if value is not None:
            record[field_id] = value

    def _enrich_field_batch(self, records: List[Dict[str, Any]], field_id: str, red_def: RedundancyDef):
        """批量填充单个字段"""
        source_ids = list(set(
            r.get(red_def.source_field) for r in records
            if r.get(red_def.source_field) is not None
        ))

        if not source_ids:
            return

        if red_def.join_path:
            lookup = self._resolve_join_path_batch(red_def.join_path, source_ids)
        else:
            lookup = self._resolve_simple_batch(red_def, source_ids)

        if not lookup:
            return

        for record in records:
            source_id = record.get(red_def.source_field)
            if source_id is not None and source_id in lookup:
                record[field_id] = lookup[source_id]
    
    def _resolve_simple(self, red_def: RedundancyDef, source_id: Any) -> Optional[Any]:
        """解析简单引用（单层）"""
        derived_table = red_def.derived_table
        derived_field = red_def.derived_field
        
        if not derived_table or not derived_field:
            return None
        
        table_name = self._get_table_name(derived_table)
        cache_key = f"{table_name}.{derived_field}"
        cache = self._cache_bucket(self._name_cache, cache_key)

        if source_id in cache:
            return cache[source_id]

        try:
            sql = f"SELECT {derived_field} FROM {table_name} WHERE id = ?"
            params = [source_id]
            clause, tenant_params = self._tenant_scope_parts(table_name)
            if clause:
                sql += f" AND {clause}"
                params.extend(tenant_params)
            cursor = self.ds.execute(sql, tuple(params))
            row = cursor.fetchone()
            
            if row:
                value = row[0]
                cache[source_id] = value
                return value
                
        except Exception as e:
            logger.warning(
                "[EnrichmentEngine] 查询失败: %s.%s WHERE id=%s: %s",
                table_name, derived_field, source_id, str(e)
            )
        
        return None
    
    def _resolve_simple_batch(self, red_def: RedundancyDef, source_ids: List[Any]) -> Dict[Any, Any]:
        """批量解析简单引用"""
        derived_table = red_def.derived_table
        derived_field = red_def.derived_field
        
        if not derived_table or not derived_field:
            return {}
        
        table_name = self._get_table_name(derived_table)
        cache_key = f"{table_name}.{derived_field}"
        cache = self._cache_bucket(self._name_cache, cache_key)

        result = {}
        uncached_ids = []
        
        for sid in source_ids:
            if sid in cache:
                result[sid] = cache[sid]
            else:
                uncached_ids.append(sid)
        
        if uncached_ids:
            placeholders = ','.join('?' * len(uncached_ids))
            sql = f"SELECT id, {derived_field} FROM {table_name} WHERE id IN ({placeholders})"
            params = list(uncached_ids)
            clause, tenant_params = self._tenant_scope_parts(table_name)
            if clause:
                sql += f" AND {clause}"
                params.extend(tenant_params)
            try:
                cursor = self.ds.execute(sql, tuple(params))
                for row in cursor.fetchall():
                    sid, value = row[0], row[1]
                    result[sid] = value
                    cache[sid] = value
                    
            except Exception as e:
                logger.warning(
                    "[EnrichmentEngine] 批量查询失败: %s.%s: %s",
                    table_name, derived_field, str(e)
                )
        
        return result
    
    def _resolve_join_path(self, join_path: List[JoinStep], source_id: Any) -> Optional[Any]:
        """解析多层 JOIN 路径

        支持 fixed_conditions 用于 enum 关联等特殊 JOIN
        """
        if not join_path:
            return None

        first_step = join_path[0]
        last_step = join_path[-1]

        current_id = source_id
        current_record = None

        for i, step in enumerate(join_path):
            table_name = step.table

            cache_key = f"{table_name}_full"
            cache = self._cache_bucket(self._record_cache, cache_key)

            if current_id in cache:
                current_record = cache[current_id]
            else:
                where_conditions = []
                params = []

                where_conditions.append(f"{step.to_field} = ?")
                params.append(current_id)

                if step.fixed_conditions:
                    for fc_field, fc_op, fc_value in step.fixed_conditions:
                        where_conditions.append(f"{fc_field} {fc_op} ?")
                        params.append(fc_value)

                clause, tenant_params = self._tenant_scope_parts(table_name)
                if clause:
                    where_conditions.append(clause)
                    params.extend(tenant_params)
                where_clause = " AND ".join(where_conditions)

                try:
                    sql = f"SELECT * FROM {table_name} WHERE {where_clause}"
                    cursor = self.ds.execute(sql, tuple(params))
                    row = cursor.fetchone()

                    if row:
                        columns = [desc[0] for desc in cursor.description]
                        current_record = dict(zip(columns, row))
                        cache_id = current_id
                        cache[cache_id] = current_record
                    else:
                        return None

                except Exception as e:
                    logger.warning(
                        "[EnrichmentEngine] JOIN 查询失败: %s WHERE %s=%s: %s",
                        table_name, step.to_field, current_id, str(e)
                    )
                    return None

            if i < len(join_path) - 1:
                next_step = join_path[i + 1]
                current_id = current_record.get(step.select) if current_record else None

                if current_id is None:
                    return None

        if current_record:
            return current_record.get(last_step.select)

        return None
    
    def _resolve_join_path_batch(self, join_path: List[JoinStep], source_ids: List[Any]) -> Dict[Any, Any]:
        """批量解析多层 JOIN 路径

        支持 fixed_conditions 用于 enum 关联等特殊 JOIN
        """
        if not join_path:
            return {}
        
        first_step = join_path[0]

        result = {}

        first_step = join_path[0]
        last_step = join_path[-1]

        current_ids = list(source_ids)
        current_id_map: Dict[Any, Any] = {sid: sid for sid in source_ids}

        for i, step in enumerate(join_path):
            if not current_ids:
                break

            table_name = step.table

            cache_key = f"{table_name}_full"
            cache = self._cache_bucket(self._record_cache, cache_key)

            uncached_ids = [
                cid for cid in current_ids
                if cid not in cache
            ]

            if uncached_ids:
                where_conditions = []
                params = []

                placeholders = ','.join('?' * len(uncached_ids))
                where_conditions.append(f"{step.to_field} IN ({placeholders})")
                params.extend(uncached_ids)

                if step.fixed_conditions:
                    for fc_field, fc_op, fc_value in step.fixed_conditions:
                        where_conditions.append(f"{fc_field} {fc_op} ?")
                        params.append(fc_value)

                clause, tenant_params = self._tenant_scope_parts(table_name)
                if clause:
                    where_conditions.append(clause)
                    params.extend(tenant_params)
                where_clause = " AND ".join(where_conditions)
                sql = f"SELECT * FROM {table_name} WHERE {where_clause}"

                max_retries = 3
                for retry in range(max_retries):
                    try:
                        cursor = self.ds.execute(sql, tuple(params))
                        columns = [desc[0] for desc in cursor.description]

                        for row in cursor.fetchall():
                            record = dict(zip(columns, row))
                            cache_id = record.get(step.to_field)
                            if cache_id is not None:
                                cache[cache_id] = record
                        break
                    except Exception as e:
                        if retry < max_retries - 1 and ("closed database" in str(e) or "operational" in str(e).lower()):
                            logger.debug("[EnrichmentEngine] 重试批量 JOIN 查询: %s (尝试 %d/%d)", table_name, retry + 2, max_retries)
                            continue
                        logger.warning(
                            "[EnrichmentEngine] 批量 JOIN 查询失败: %s: %s",
                            table_name, str(e)
                        )

            if i < len(join_path) - 1:
                next_ids = []
                next_id_map: Dict[Any, Any] = {}

                for original_sid in source_ids:
                    cid = current_id_map.get(original_sid)
                    if cid is None:
                        continue

                    record = cache.get(cid)
                    if record:
                        next_id = record.get(step.select)
                        if next_id is not None:
                            next_ids.append(next_id)
                            next_id_map[original_sid] = next_id

                current_ids = list(set(next_ids))
                current_id_map = next_id_map

        for original_sid in source_ids:
            cid = current_id_map.get(original_sid)
            if cid is None:
                continue

            record = self._cache_get(
                self._record_cache, self._bucket_key(f"{last_step.table}_full"), {}
            ).get(cid)
            if record:
                value = record.get(last_step.select)
                if value is not None:
                    result[original_sid] = value
        
        return result
    
    def _get_table_name(self, object_type: str) -> str:
        """获取对象对应的表名（元模型优先；缺失回退并告警）"""
        from meta.core.metadata_resolver import MetadataResolver
        name = MetadataResolver.get_table_name(object_type)
        if name:
            return name
        logger.warning("[Enrichment] 元模型未声明 %s，回退 %ss", object_type, object_type)
        return f"{object_type}s"
    
    def clear_cache(self):
        """清空缓存"""
        self._name_cache.clear()
        self._record_cache.clear()

    # [SPR-01 S-01] 便捷构造：优先返回全局 engine（保留缓存），未初始化时临时构造。
    @classmethod
    def for_data_source(cls, data_source) -> "EnrichmentEngine":
        """[SPR-01] 便捷构造：使用全局 redundancy_registry；优先复用全局 engine 以保留缓存。

        适用场景：未调用 `init_enrichment_engine(ds)` 初始化的早期调用方
        （如 query_service / manage_api 的 hot path）。
        """
        engine = get_enrichment_engine()
        if engine is not None:
            return engine
        from meta.core.redundancy_registry import redundancy_registry
        return cls(data_source, redundancy_registry)

    # ============================================================
    # v1 兼容：FK display + association count（从 enrich_utils 迁移）
    # 2026-06-05 M2 收敛：与 enrich_utils.enrich_fk_display_names /
    # enrich_association_counts 行为一致
    # ============================================================
    def enrich_fk_display_names(self, meta_object, records_or_record) -> Any:
        """为 FK 字段批量注入 {field}_display 字段（v1 兼容路径）。

        遍历 meta_object 的 fields，找到 value_help.source.type='bo' 的 FK 字段，
        批量查询目标表的 display_field，注入 {field}_display 到每条记录。

        支持单条记录（dict）或列表（list），原地修改。
        """
        is_single = False
        if isinstance(records_or_record, dict):
            records = [records_or_record]
            is_single = True
        else:
            records = records_or_record

        if not records:
            return records_or_record

        fields = getattr(meta_object, 'fields', [])
        if not fields:
            return records_or_record

        from meta.core.models import registry as _registry
        meta_registry = _registry

        enriched_count = 0
        for field in fields:
            # [FR-007] 使用 value_help_accessor 统一获取 value_help
            from meta.core.value_help_accessor import get_value_help as _get_vh
            value_help = _get_vh(field)
            if not value_help:
                continue
            source = getattr(value_help, 'source', None)
            if not source or getattr(source, 'type', '') != 'bo':
                continue

            target_bo = getattr(source, 'target_bo', '')
            display_field = getattr(source, 'display_field', 'name') or 'name'
            fk_field_id = getattr(field, 'id', '')
            if not target_bo or not fk_field_id:
                continue

            # [F1 显示名解析口径 2026-10-20] 解析目标 = display_target_bo（缺省同 target_bo）。
            #   target_bo 是**候选集口径**（下拉可见范围），若历史行指向候选集之外
            #   （如 party_internal 只含 source='org'，而 FK 存的是 parties.id），
            #   按候选集查表 ⇒ 显示名 null ⇒ 前端回退显示技术 id。
            #   声明 display_target_bo（身份锚）后，显示名一律向身份锚取。
            resolve_bo = getattr(source, 'display_target_bo', '') or target_bo

            fk_values = {
                record[fk_field_id]
                for record in records
                if record.get(fk_field_id) is not None
            }
            if not fk_values:
                continue

            target_table = None
            if meta_registry:
                try:
                    target_meta = meta_registry.get(resolve_bo)
                    if target_meta:
                        target_table = getattr(target_meta, 'table_name', None)
                except Exception:
                    pass
            if not target_table:
                # [2026-10-22] 原兜底为 f'{resolve_bo}s'（party → partys），复数拼接不可靠。
                #   取不到表名说明元数据未装配，静默拼表名只会换来一次 SQL 失败；
                #   改为显式告警并跳过该字段（显示名与落点都不注入）。
                logger.warning(
                    f'[EnrichmentEngine.enrich_fk_display_names] {fk_field_id}->{resolve_bo}: '
                    f'元数据未注册，跳过显示名与落点注入'
                )
                continue

            display_map = None
            try:
                placeholders = ','.join(['?'] * len(fk_values))
                sql = f'SELECT id, {display_field} FROM {target_table} WHERE id IN ({placeholders})'
                params_fk = list(fk_values)
                clause, tenant_params = self._tenant_scope_parts(target_table)
                if clause:
                    sql += f' AND {clause}'
                    params_fk.extend(tenant_params)
                cursor = self.ds.execute(sql, params_fk)
                display_map = {row[0]: row[1] for row in cursor.fetchall()}
                display_key = f'{fk_field_id}_display'
                # [B9 行号友好显示] 前缀型 display_format 套用（如 "行 {line_no}"）。
                #   仅当模板占位符集合 == {display_field} 时套用；多字段模板
                #   （"{code} - {name}"）保持现状，把回归面压到「单字段前缀」。
                display_format = ''
                presentation = getattr(value_help, 'presentation', None)
                if presentation is not None:
                    display_format = getattr(presentation, 'display_format', '') or ''
                for record in records:
                    fk_val = record.get(fk_field_id)
                    if fk_val is None:
                        record[display_key] = None
                        continue
                    record[display_key] = _apply_single_token_display_format(
                        display_map.get(fk_val), display_field, display_format
                    )
                enriched_count += 1
                logger.info(
                    f'[EnrichmentEngine.enrich_fk_display_names] {fk_field_id}->{resolve_bo}: '
                    f'enriched {len(display_map)} values'
                )
            except Exception as e:
                logger.warning(
                    f'[EnrichmentEngine.enrich_fk_display_names] {fk_field_id}->{target_bo} failed: {e}'
                )

            # [FK 跳转落点 2026-10-22] 注入 {field}_link_object_type + {field}_link_id。
            #   前端 FkLinkField 用这两个值拼 /detail/{type}/{id}，不再拿 target_bo
            #   与 FK 原值硬拼（那会把链接落到只读视图上，且跨 id 空间时打不开）。
            #   未声明 detail_target_bo 的字段不注入 ⇒ 前端保持原有行为。
            detail_target_bo = getattr(source, 'detail_target_bo', '') or ''
            if not detail_target_bo:
                continue
            link_type_key = f'{fk_field_id}_link_object_type'
            link_id_key = f'{fk_field_id}_link_id'
            detail_target_id_field = getattr(source, 'detail_target_id_field', '') or ''
            if not detail_target_id_field:
                # id 空间同源：FK 原值即落点 id。
                # [2026-10-22 存在性校验] 前端只有拿到真实存在的落点才渲染链接；否则纯文本，
                #   避免「名称能显示、点进去空白」（如 party2_id 指向 party_archive 之外的行）。
                #   落点表 == 展示解析表时直接复用 display_map（零额外查询）；
                #   不同表时（party2_id: 解析取 party、落点取 party_archive）补一次 id 存在性查询。
                existing_ids = None
                if detail_target_bo == resolve_bo:
                    existing_ids = display_map
                else:
                    detail_table = None
                    if meta_registry:
                        try:
                            detail_meta = meta_registry.get(detail_target_bo)
                            if detail_meta:
                                detail_table = getattr(detail_meta, 'table_name', None)
                        except Exception:
                            pass
                    if detail_table:
                        try:
                            placeholders = ','.join(['?'] * len(fk_values))
                            detail_sql = f'SELECT id FROM {detail_table} WHERE id IN ({placeholders})'
                            detail_params = list(fk_values)
                            clause, tenant_params = self._tenant_scope_parts(detail_table)
                            if clause:
                                detail_sql += f' AND {clause}'
                                detail_params.extend(tenant_params)
                            cursor = self.ds.execute(detail_sql, detail_params)
                            existing_ids = {row[0] for row in cursor.fetchall()}
                        except Exception as e:
                            logger.warning(
                                f'[EnrichmentEngine.enrich_fk_display_names] {fk_field_id} '
                                f'落点存在性校验失败 {detail_table}: {e}'
                            )
                for record in records:
                    fk_val = record.get(fk_field_id)
                    record[link_type_key] = detail_target_bo
                    if existing_ids is None:
                        # 取不到落点表（元数据缺失）⇒ 维持原值，不制造假阴性
                        record[link_id_key] = fk_val
                    else:
                        record[link_id_key] = fk_val if fk_val in existing_ids else None
                continue
            # id 空间不同源：先从解析口径表取中间列当落点 id（如 parties.org_id → orgs.id）
            try:
                placeholders = ','.join(['?'] * len(fk_values))
                sql = (f'SELECT id, {detail_target_id_field} FROM {target_table} '
                       f'WHERE id IN ({placeholders})')
                params_fk = list(fk_values)
                clause, tenant_params = self._tenant_scope_parts(target_table)
                if clause:
                    sql += f' AND {clause}'
                    params_fk.extend(tenant_params)
                cursor = self.ds.execute(sql, params_fk)
                id_map = {row[0]: row[1] for row in cursor.fetchall()}
                for record in records:
                    fk_val = record.get(fk_field_id)
                    record[link_type_key] = detail_target_bo
                    # 查不到中间列（历史脏数据）⇒ link_id = None ⇒ 前端渲染纯文本不可点
                    record[link_id_key] = id_map.get(fk_val) if fk_val is not None else None
            except Exception as e:
                logger.warning(
                    f'[EnrichmentEngine.enrich_fk_display_names] {fk_field_id} link id '
                    f'via {detail_target_id_field} failed: {e}'
                )
                # [2026-10-22] 换算失败时不能只记日志：link 字段整体缺失会让前端回退到
                #   target_bo + 原始 FK 值（错跳只读视图）。显式置 null ⇒ 纯文本。
                for record in records:
                    record[link_type_key] = detail_target_bo
                    record[link_id_key] = None

        if enriched_count > 0:
            logger.info(
                f'[EnrichmentEngine.enrich_fk_display_names] enriched {enriched_count} FK fields '
                f'for {getattr(meta_object, "id", "?")}'
            )

        return records_or_record if is_single else records

    def enrich_association_counts(self, meta_object, records) -> Any:
        """为记录批量注入 association count 字段（v1 兼容路径）。

        适用于 many_to_many 关联。通过 COUNT(*) 子查询计算每条记录的关联数量，
        注入 {assoc_name}_count 字段。

        原地修改 records 列表。
        """
        if not records:
            return records

        associations = getattr(meta_object, 'associations', None)
        if not associations:
            return records

        record_ids = [r.get('id') for r in records if r.get('id') is not None]
        if not record_ids:
            return records

        if isinstance(associations, dict):
            assoc_items = list(associations.values())
        else:
            assoc_items = list(associations)

        placeholders = ','.join(['?'] * len(record_ids))

        for assoc in assoc_items:
            assoc_type = getattr(assoc, 'type', None)
            if assoc_type != 'many_to_many':
                continue
            through = getattr(assoc, 'through', None)
            source_key = getattr(assoc, 'source_key', None)
            target_key = getattr(assoc, 'target_key', None)
            assoc_name = getattr(assoc, 'name', None)
            if not through or not source_key or not target_key or not assoc_name:
                continue

            count_field = f'{assoc_name}_count'
            if assoc_name == 'members':
                count_field = 'member_count'
            try:
                clause, tenant_params = self._tenant_scope_parts(through)
                tenant_sql = f' AND {clause}' if clause else ''
                sql = (
                    f'SELECT {source_key}, COUNT(*) FROM {through} '
                    f'WHERE {source_key} IN ({placeholders}){tenant_sql} GROUP BY {source_key}'
                )
                cursor = self.ds.execute(sql, list(record_ids) + list(tenant_params))
                count_map = {row[0]: row[1] for row in cursor.fetchall()}
                for record in records:
                    record[count_field] = count_map.get(record.get('id'), 0)
                logger.info(
                    f'[EnrichmentEngine.enrich_association_counts] {assoc_name}: '
                    f'enriched {len(count_map)} counts'
                )
            except Exception as e:
                logger.debug(
                    f'[EnrichmentEngine.enrich_association_counts] {assoc_name} failed: {e}'
                )
                for record in records:
                    record[count_field] = 0

        return records

    @staticmethod
    def _cache_stats(cache) -> Dict[str, Any]:
        """单个缓存的统计信息（LRU 与普通 Dict 统一结构）"""
        if isinstance(cache, LRUTTLCache):
            return cache.stats()
        return {
            "size": len(cache),
            "max_size": 0,
            "hits": 0,
            "misses": 0,
            "evictions": 0,
            "expirations": 0,
            "hit_rate": 0,
            "inner_entries": sum(len(v) for v in cache.values()),
        }

    def get_cache_stats(self) -> Dict[str, Any]:
        """获取缓存统计信息

        [IF-002] 暴露 name / record 两组明细给 /diagnostics；
        同时保留旧的扁平键，兼容既有调用方。
        """
        name_stats = self._cache_stats(self._name_cache)
        record_stats = self._cache_stats(self._record_cache)
        return {
            "name": name_stats,
            "record": record_stats,
            "name_cache_tables": name_stats["size"],
            "name_cache_entries": name_stats["inner_entries"],
            "record_cache_tables": record_stats["size"],
            "record_cache_entries": record_stats["inner_entries"],
        }


_engine_instance: Optional[EnrichmentEngine] = None


def get_enrichment_engine() -> Optional[EnrichmentEngine]:
    """获取全局 EnrichmentEngine 实例"""
    return _engine_instance


def init_enrichment_engine(data_source) -> EnrichmentEngine:
    """初始化全局 EnrichmentEngine 实例"""
    global _engine_instance
    
    from meta.core.redundancy_registry import redundancy_registry
    
    _engine_instance = EnrichmentEngine(data_source, redundancy_registry)
    return _engine_instance


def enrich_record(object_type: str, record: Dict[str, Any]) -> Dict[str, Any]:
    """便捷函数：填充单条记录"""
    if _engine_instance is None:
        return record
    return _engine_instance.enrich_one(object_type, record)


def enrich_records(object_type: str, records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """便捷函数：批量填充记录"""
    if _engine_instance is None:
        return records
    return _engine_instance.enrich_batch(object_type, records)





def get_effective_owner_for_items(object_type: str, items: list) -> list:
    """
    [NEW v1.1 / FR-006] 为 items 注入 effective_owner_id

    - product:  effective_owner_id = product.owner_id
    - child:    effective_owner_id = product.owner_id (通过 parent 链追溯)

    追溯策略 (性能优先):
    - 1 跳 (version): SELECT owner_id FROM products WHERE id IN (SELECT product_id FROM items)
    - 2 跳 (domain/relationship): 递归
    - 等等

    Args:
        object_type: 'product' | 'version' | 'domain' | ...
        items: 记录列表

    Returns:
        注入 effective_owner_id 后的 items

    [V1.1.6 2026-06-11] 改为 no-op, 不再派生 effective_owner_id
    - V1.1.4 删 yaml 字段定义 + list columns
    - V1.1.5 删 owner_id DB 列 (除 product)
    - 顶层 owner 现在只在 product 上, 子对象不再有 owner 概念
    - UI/Excel 都不再需要 effective_owner_id
    """
    # [V1.1.6] 直接返回 items, 不派生任何字段
    return items
