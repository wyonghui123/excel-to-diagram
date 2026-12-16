# -*- coding: utf-8 -*-
"""
统计规则计算服务

支持在列表查询时动态计算统计字段，如关系数量统计。

统一计算逻辑：
1. 优先从 ui_view_config.list.columns[].computation 获取计算配置（UI 驱动）
2. 同时支持从 meta_obj.rules 中的 MetaComputation 规则获取计算配置（元模型驱动）
3. 两种配置源的计算结果合并，UI 配置优先
"""

from typing import Dict, List, Any, Optional
from dataclasses import dataclass
import logging
import re

from meta.core.hook_registry import get_hook
from meta.core.models import registry, MetaComputation, RuleType
from meta.core.rule_provider import get_rule_provider
from meta.core.table_name_validator import validate_table_name
from meta.core.tenant_sql_guard import tenant_condition
# [P2 2026-10-03] 聚合函数表 / 按父分组解析: 唯一定义在 computed_subqueries (SSOT),
# 本服务与 sort/filter 子查询构造共用同一份, 避免两处漂移。
from meta.services.query.computed_subqueries import (
    AGGREGATION_SQL_FUNCS,
    resolve_parent_aggregation,
)

logger = logging.getLogger(__name__)

#: count_children 的 where 字段最终会拼进 SQL，只接受合法标识符（元数据列名）
_SAFE_COLUMN = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')


@dataclass
class ComputationRule:
    type: str
    scope: str
    relation_type: Optional[str] = None


class ComputationService:
    """统计规则计算服务"""

    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._cache = {}
        return cls._instance

    # [P2 2026-10-03] 引用 computed_subqueries 的权威表 (唯一定义处), 避免双源漂移
    AGGREGATION_TYPES = AGGREGATION_SQL_FUNCS

    def compute_field(self, data_source, object_type: str, record_id: int,
                      field_key: str, computation: Dict[str, Any]) -> Any:
        comp_type = computation.get('type', '')
        scope = computation.get('scope', 'self')

        if comp_type == 'count_relations':
            return self._count_relations(data_source, object_type, record_id, scope)

        if comp_type == 'count_children':
            return self._count_children(data_source, object_type, record_id, computation)

        if comp_type in self.AGGREGATION_TYPES:
            if self._is_parent_grouped(computation):
                return self._aggregate_field_by_parent(
                    data_source, object_type, record_id, computation
                )
            source_field = computation.get('source_field')
            filters = computation.get('filters')
            return self._aggregate_field(
                data_source, object_type, source_field, comp_type, filters
            )

        if comp_type == 'expression':
            return self._evaluate_expression(data_source, object_type, record_id, computation)

        return None

    def compute_batch(self, data_source, object_type: str, records: List[Dict],
                      computed_columns: List[Dict]) -> List[Dict]:
        if not computed_columns or not records:
            return records

        for col in computed_columns:
            computation = col.get('computation', {})
            if not computation:
                continue

            comp_type = computation.get('type', '')
            scope = computation.get('scope', 'self')

            if comp_type == 'count_relations':
                self._batch_count_relations(data_source, object_type, records, col['key'], scope)
            elif comp_type == 'count_children':
                self._batch_count_children(data_source, object_type, records, col['key'], computation)
            elif comp_type in self.AGGREGATION_TYPES:
                if self._is_parent_grouped(computation):
                    self._batch_aggregate_field_by_parent(
                        data_source, object_type, records, col['key'], computation
                    )
                else:
                    self._batch_aggregate_field(data_source, object_type, records, col['key'], computation)
            elif comp_type == 'expression' or computation.get('formula'):
                self._batch_evaluate_formula(data_source, object_type, records, col['key'], computation)

        return records

    def get_computed_columns_from_rules(self, object_type: str) -> List[Dict]:
        """从元模型规则中提取计算列配置

        扫描 meta_obj.rules 中类型为 COMPUTATION 的规则，
        转换为 ui_view_config.list.columns[].computation 兼容格式。

        Returns:
            计算列配置列表，格式: [{'key': field_id, 'computation': {...}}, ...]
        """
        meta_obj = registry.get(object_type)
        if not meta_obj:
            return []

        computed_columns = []
        for rule in get_rule_provider().get_rules(meta_obj):
            if not isinstance(rule, MetaComputation):
                continue

            if not rule.target_field:
                continue

            computation = {
                'type': 'expression',
                'formula': rule.formula,
                'source_fields': rule.source_fields or [],
            }

            if rule.condition:
                computation['condition'] = rule.condition

            computed_columns.append({
                'key': rule.target_field,
                'computation': computation,
                'rule_id': rule.id,
                'rule_name': rule.name,
            })

        return computed_columns

    def merge_computed_columns(self, ui_columns: List[Dict],
                                rule_columns: List[Dict]) -> List[Dict]:
        """合并 UI 配置和规则配置的计算列

        UI 配置优先，规则配置补充。

        Args:
            ui_columns: 从 ui_view_config 获取的计算列
            rule_columns: 从 meta_obj.rules 获取的计算列

        Returns:
            合并后的计算列列表
        """
        ui_keys = {col.get('key') for col in ui_columns}

        merged = list(ui_columns)
        for rule_col in rule_columns:
            if rule_col.get('key') not in ui_keys:
                merged.append(rule_col)

        return merged

    @staticmethod
    def collect_computed_columns(meta_obj) -> list:
        """[FR-005] SSOT: 从 ui_view_config + rules 收集计算列配置

        统一 import_export_service._compute_list_computed_fields_for_export
        和 query_service._compute_list_computed_fields 的重复逻辑。

        Args:
            meta_obj: MetaObject 实例

        Returns:
            合并后的计算列配置列表
        """
        from meta.services.computation_service import computation_service

        ui_computed_columns = []
        if hasattr(meta_obj, 'ui_view_config') and meta_obj.ui_view_config:
            list_config = getattr(meta_obj.ui_view_config, 'list', None)
            if list_config and hasattr(list_config, 'columns'):
                ui_computed_columns = [
                    {'key': col.key, 'computation': getattr(col, 'computation', None)}
                    for col in list_config.columns
                    if getattr(col, 'computed', False) and getattr(col, 'computation', None)
                ]

        rule_computed = computation_service.get_computed_columns_from_rules(meta_obj.id)
        return computation_service.merge_computed_columns(ui_computed_columns, rule_computed)

    @staticmethod
    def _children_where_sql(meta_obj, computation: Dict[str, Any]):
        """把 ``computation.where`` 编译成参数化 SQL 片段 + 参数。

        ``where`` 是子对象字段过滤（如 ``{stage: HIRED}``），字段必须是子对象上
        声明过的列；未声明的键记告警后跳过（不猜列名，避免拼出无效列）。
        返回的片段以 ``' AND '`` 开头，可直接附加在 ``fk = ?`` 之后。
        """
        where = computation.get('where')
        if not isinstance(where, dict) or not where:
            return '', ()

        clauses: List[str] = []
        params: List[Any] = []
        for key, value in where.items():
            field = meta_obj.get_field(str(key))
            column = getattr(field, 'db_column', '') if field else ''
            if not column or not _SAFE_COLUMN.match(column):
                logger.warning(
                    '[computation] count_children.where 字段不可用: %s.%s', 
                    getattr(meta_obj, 'id', '?'), key)
                continue
            if value is None:
                clauses.append(f'{column} IS NULL')
            elif isinstance(value, (list, tuple, set, frozenset)):
                values = list(value)
                if not values:
                    continue
                clauses.append(f"{column} IN ({','.join(['?'] * len(values))})")
                params.extend(values)
            else:
                clauses.append(f'{column} = ?')
                params.append(value)

        if not clauses:
            return '', ()
        return ' AND ' + ' AND '.join(clauses), tuple(params)

    def _count_children(self, data_source, object_type: str, record_id: int,
                        computation: Dict[str, Any]) -> int:
        target_object = computation.get('target_object') or computation.get('child_object', '')
        if not target_object:
            return 0

        meta_obj = registry.get(target_object)
        if not meta_obj:
            return 0

        table_name = meta_obj.table_name
        fk_field = computation.get('foreign_key', '')
        if not fk_field:
            from meta.services.cascade_service import HierarchyConfigLoader
            fk_field = HierarchyConfigLoader.get_foreign_key(target_object)

        if not fk_field:
            return 0

        try:
            where_sql, where_params = self._children_where_sql(meta_obj, computation)
            sql = (f"SELECT COUNT(*) FROM {table_name} WHERE {fk_field} = ?"
                   f"{where_sql}")
            cursor = data_source.execute(sql, (record_id,) + where_params)
            row = cursor.fetchone()
            return row[0] if row else 0
        except Exception:
            return 0

    def _batch_count_children(self, data_source, object_type: str,
                               records: List[Dict], field_key: str,
                               computation: Dict[str, Any]):
        """[R2-2.1 2026-06-11] 批量统计子对象数: 1 个 SQL 替代 N+1.

        原实现对每条记录各跑一次 _count_children (1 SQL/record = N+1).
        新实现用 IN (?, ?, ...) + GROUP BY 一次性统计所有 parent_ids.

        兼容性:
        - 保留 _count_children 单记录方法作为单元测试与 fallback 入口
        - LEFT JOIN 保留 NULL parent (无子对象) 也能在结果集中, count = 0
        - COALESCE 兜底 LEFT JOIN 未匹配的 row
        - IS NOT NULL 过滤避免 NULL fk 被 IN 排除导致漏算
        """
        if not records:
            return

        # 解析 target_object / fk_field (与 _count_children 逻辑一致)
        target_object = computation.get('target_object') or computation.get('child_object', '')
        if not target_object:
            for record in records:
                record[field_key] = 0
            return

        meta_obj = registry.get(target_object)
        if not meta_obj:
            for record in records:
                record[field_key] = 0
            return

        table_name = meta_obj.table_name
        fk_field = computation.get('foreign_key', '')
        if not fk_field:
            from meta.services.cascade_service import HierarchyConfigLoader
            fk_field = HierarchyConfigLoader.get_foreign_key(target_object)
        if not fk_field:
            for record in records:
                record[field_key] = 0
            return

        # 收集所有 parent_ids (去重)
        record_ids = [r.get('id') for r in records if r.get('id') is not None]
        unique_ids = list(set(record_ids))
        if not unique_ids:
            for record in records:
                record[field_key] = 0
            return

        try:
            placeholders = ','.join(['?'] * len(unique_ids))
            where_sql, where_params = self._children_where_sql(meta_obj, computation)
            sql = (
                f"SELECT {fk_field}, COUNT(*) AS cnt "
                f"FROM {table_name} "
                f"WHERE {fk_field} IN ({placeholders}) "
                f"AND {fk_field} IS NOT NULL"
                f"{where_sql} "
                f"GROUP BY {fk_field}"
            )
            cursor = data_source.execute(sql, tuple(unique_ids) + where_params)
            count_map = {row[0]: row[1] for row in cursor.fetchall()}

            for record in records:
                rid = record.get('id')
                record[field_key] = count_map.get(rid, 0) if rid is not None else 0
        except Exception as e:
            # [FIX] fallback 到单记录实现 (N+1 但至少结果正确)
            import logging
            logging.getLogger(__name__).warning(
                '[R2-2.1] batch_count_children failed, falling back to per-record: %s', e
            )
            for record in records:
                record_id = record.get('id')
                if record_id:
                    record[field_key] = self._count_children(
                        data_source, object_type, record_id, computation
                    )
                else:
                    record[field_key] = 0

    def _evaluate_expression(self, data_source, object_type: str, record_id: int,
                              computation: Dict[str, Any]) -> Any:
        formula = computation.get('formula', '')
        if not formula:
            return None

        try:
            from meta.core.rule_executor import ExpressionEvaluator, RuleContext
            context = RuleContext(
                object_type=object_type,
                action='compute',
                data={'id': record_id},
            )
            return ExpressionEvaluator.evaluate(formula, context)
        except Exception:
            return None

    def _batch_evaluate_formula(self, data_source, object_type: str,
                                 records: List[Dict], field_key: str,
                                 computation: Dict[str, Any]):
        """批量计算 formula 表达式"""
        formula = computation.get('formula', '')
        if not formula:
            return
        
        try:
            from meta.core.rule_executor import ExpressionEvaluator, RuleContext
            from meta.core.models import registry
            
            meta_obj = registry.get(object_type)
            if not meta_obj:
                return
            
            for record in records:
                context = RuleContext(meta_obj, record, data_source=data_source)
                value = ExpressionEvaluator.evaluate(formula, context)
                record[field_key] = value
        except Exception as e:
            import logging
            logging.getLogger(__name__).warning(
                "Failed to evaluate formula for %s.%s: %s", object_type, field_key, e
            )

    def _aggregate_field(self, data_source, object_type: str, field_name: str,
                         aggregation_type: str, filters: Dict = None) -> Any:
        if not field_name:
            return None

        from meta import get_meta_object
        meta_obj = get_meta_object(object_type)
        if not meta_obj:
            return None

        table_name = validate_table_name(meta_obj.table_name)
        sql_func = self.AGGREGATION_TYPES.get(aggregation_type)
        if not sql_func:
            return None

        try:
            sql = f"SELECT {sql_func}({field_name}) FROM {table_name}"
            params = []

            if filters:
                where_clauses = []
                for key, value in filters.items():
                    where_clauses.append(f"{key} = ?")
                    params.append(value)
                if where_clauses:
                    sql += " WHERE " + " AND ".join(where_clauses)

            cursor = data_source.execute(sql, tuple(params) if params else ())
            row = cursor.fetchone()
            return row[0] if row and row[0] is not None else None
        except Exception:
            return None

    def _batch_aggregate_field(self, data_source, object_type: str,
                                records: List[Dict], field_key: str, computation: Dict):
        if not records:
            return

        source_field = computation.get('source_field')
        aggregation_type = computation.get('type')
        filters = computation.get('filters')

        result = self._aggregate_field(data_source, object_type, source_field, aggregation_type, filters)

        for record in records:
            record[field_key] = result

    @staticmethod
    def _is_parent_grouped(computation: Dict[str, Any]) -> bool:
        """判断取值聚合是否按父外键分组 (FR-007 汇总补强).

        声明方式与 count_children 对称: 指定 target_object / child_object
        表示"按指向本记录的外键, 聚合子表中的 source_field"。
        未指定则保持原整表/条件聚合语义 (向下兼容)。
        """
        return bool(
            computation.get('target_object') or computation.get('child_object')
        )

    def _resolve_parent_aggregation(self, computation: Dict[str, Any]):
        """解析按父分组取值聚合所需的 (table, fk, source_field, sql_func).

        [P2 2026-10-03] 实现移至 computed_subqueries.resolve_parent_aggregation:
        与 SSOT 的 sort/filter 相关子查询共用同一份解析逻辑 (单一事实源),
        避免"读时计算"与"DB 下推"两套口径对不上。

        Returns:
            (table_name, fk_field, source_field, sql_func) 或 None (配置不完整)
        """
        return resolve_parent_aggregation(computation)

    def _aggregate_field_by_parent(self, data_source, object_type: str, record_id: int,
                                   computation: Dict[str, Any]) -> Any:
        """按父外键分组取值聚合 (单条): 聚合子表 source_field, 条件 fk = record_id.

        与 _count_children 对称, 仅聚合函数由 SUM/AVG/MAX/MIN 决定。
        无匹配子行时返回 None (与 SQL 聚合无行语义一致)。
        """
        resolved = self._resolve_parent_aggregation(computation)
        if not resolved:
            return None
        table_name, fk_field, source_field, sql_func = resolved

        try:
            sql = (
                f"SELECT {sql_func}({source_field}) "
                f"FROM {table_name} WHERE {fk_field} = ?"
            )
            cursor = data_source.execute(sql, (record_id,))
            row = cursor.fetchone()
            return row[0] if row and row[0] is not None else None
        except Exception:
            return None

    def _batch_aggregate_field_by_parent(self, data_source, object_type: str,
                                         records: List[Dict], field_key: str,
                                         computation: Dict[str, Any]):
        """按父外键分组取值聚合 (批量): 1 个 SQL 替代 N+1.

        与 _batch_count_children 对称: WHERE fk IN (...) GROUP BY fk。
        无匹配子行的父记录取值为 None；失败时回退到单条实现。
        """
        if not records:
            return

        resolved = self._resolve_parent_aggregation(computation)
        if not resolved:
            for record in records:
                record[field_key] = None
            return
        table_name, fk_field, source_field, sql_func = resolved

        record_ids = [r.get('id') for r in records if r.get('id') is not None]
        unique_ids = list(set(record_ids))
        if not unique_ids:
            for record in records:
                record[field_key] = None
            return

        try:
            placeholders = ','.join(['?'] * len(unique_ids))
            sql = (
                f"SELECT {fk_field}, {sql_func}({source_field}) AS agg "
                f"FROM {table_name} "
                f"WHERE {fk_field} IN ({placeholders}) "
                f"AND {fk_field} IS NOT NULL "
                f"GROUP BY {fk_field}"
            )
            cursor = data_source.execute(sql, tuple(unique_ids))
            agg_map = {row[0]: row[1] for row in cursor.fetchall()}

            for record in records:
                rid = record.get('id')
                record[field_key] = agg_map.get(rid) if rid is not None else None
        except Exception as e:
            import logging
            logging.getLogger(__name__).warning(
                '[FR-007] batch parent aggregation failed, falling back to per-record: %s', e
            )
            for record in records:
                rid = record.get('id')
                record[field_key] = (
                    self._aggregate_field_by_parent(data_source, object_type, rid, computation)
                    if rid is not None else None
                )

    def _count_relations(self, data_source, object_type: str, record_id: int,
                         scope: str) -> int:
        if object_type == 'business_object' and scope == 'self':
            return self._count_bo_relations(data_source, record_id)
        elif object_type in ('domain', 'sub_domain', 'service_module') and scope == 'descendants':
            return self._count_descendant_relations(data_source, object_type, record_id)
        elif object_type == 'org' and scope == 'self':
            # [FIX 2026-10-03] 单记录路径与 _batch_count_relations 对齐 (第 5 处注册点),
            # 此前只有批量路径认 org, 单记录会落到末尾 return 0
            return self._count_org_members(data_source, record_id)
        return 0

    def _count_org_members(self, data_source, org_id: int) -> int:
        try:
            cursor = data_source.execute(
                "SELECT COUNT(*) FROM org_members WHERE org_id = ?", (org_id,)
            )
            row = cursor.fetchone()
            return row[0] if row else 0
        except Exception:
            return 0

    def _count_bo_relations(self, data_source, bo_id: int) -> int:
        try:
            sql = """
                SELECT COUNT(*) FROM relationships
                WHERE source_bo_id = ? OR target_bo_id = ?
            """
            cursor = data_source.execute(sql, (bo_id, bo_id))
            row = cursor.fetchone()
            return row[0] if row else 0
        except Exception:
            return 0

    def _count_descendant_relations(self, data_source, object_type: str,
                                     record_id: int) -> int:
        try:
            if object_type == 'domain':
                bo_sql = """
                    SELECT bo.id FROM business_objects bo
                    JOIN service_modules sm ON bo.service_module_id = sm.id
                    JOIN sub_domains sd ON sm.sub_domain_id = sd.id
                    WHERE sd.domain_id = ?
                """
            elif object_type == 'sub_domain':
                bo_sql = """
                    SELECT bo.id FROM business_objects bo
                    JOIN service_modules sm ON bo.service_module_id = sm.id
                    WHERE sm.sub_domain_id = ?
                """
            elif object_type == 'service_module':
                bo_sql = """
                    SELECT bo.id FROM business_objects bo
                    WHERE bo.service_module_id = ?
                """
            else:
                return 0

            cursor = data_source.execute(bo_sql, (record_id,))
            bo_ids = [row[0] for row in cursor.fetchall()]

            if not bo_ids:
                return 0

            placeholders = ','.join(['?'] * len(bo_ids))
            rel_sql = f"""
                SELECT COUNT(DISTINCT r.id) FROM relationships r
                WHERE r.source_bo_id IN ({placeholders}) OR r.target_bo_id IN ({placeholders})
            """
            cursor = data_source.execute(rel_sql, tuple(bo_ids + bo_ids))
            row = cursor.fetchone()
            return row[0] if row else 0
        except Exception:
            return 0

    def _batch_count_relations(self, data_source, object_type: str,
                                records: List[Dict], field_key: str, scope: str):
        if object_type == 'business_object' and scope == 'self':
            self._batch_count_bo_relations(data_source, records, field_key)
        elif object_type in ('domain', 'sub_domain', 'service_module') and scope == 'descendants':
            self._batch_count_descendant_relations(data_source, object_type, records, field_key)
        elif object_type == 'org' and scope == 'self':
            # [FIX 2026-10-03] Spec 16 把 user_group 迁为 org 时漏改 dispatch key
            self._batch_count_org_members(data_source, records, field_key)

    def _batch_count_bo_relations(self, data_source, records: List[Dict], field_key: str):
        if not records:
            return

        bo_ids = [r.get('id') for r in records if r.get('id')]
        if not bo_ids:
            return

        try:
            placeholders = ','.join(['?'] * len(bo_ids))
            sql = f"""
                SELECT
                    COALESCE(source_counts.bo_id, target_counts.bo_id) as bo_id,
                    COALESCE(source_counts.cnt, 0) + COALESCE(target_counts.cnt, 0) as total
                FROM (
                    SELECT source_bo_id as bo_id, COUNT(*) as cnt
                    FROM relationships WHERE source_bo_id IN ({placeholders})
                    GROUP BY source_bo_id
                ) source_counts
                FULL OUTER JOIN (
                    SELECT target_bo_id as bo_id, COUNT(*) as cnt
                    FROM relationships WHERE target_bo_id IN ({placeholders})
                    GROUP BY target_bo_id
                ) target_counts
                ON source_counts.bo_id = target_counts.bo_id
            """
            cursor = data_source.execute(sql, tuple(bo_ids + bo_ids))
            count_map = {}
            for row in cursor.fetchall():
                count_map[row[0]] = row[1]

            for record in records:
                record[field_key] = count_map.get(record.get('id'), 0)
        except Exception:
            try:
                sql = """
                    SELECT source_bo_id as bo_id, COUNT(*) as cnt
                    FROM relationships WHERE source_bo_id IN ({})
                    GROUP BY source_bo_id
                """.format(placeholders)
                cursor = data_source.execute(sql, tuple(bo_ids))
                source_map = {row[0]: row[1] for row in cursor.fetchall()}

                sql = """
                    SELECT target_bo_id as bo_id, COUNT(*) as cnt
                    FROM relationships WHERE target_bo_id IN ({})
                    GROUP BY target_bo_id
                """.format(placeholders)
                cursor = data_source.execute(sql, tuple(bo_ids))
                target_map = {row[0]: row[1] for row in cursor.fetchall()}

                all_ids = set(source_map.keys()) | set(target_map.keys())
                count_map = {}
                for bid in all_ids:
                    count_map[bid] = source_map.get(bid, 0) + target_map.get(bid, 0)

                for record in records:
                    record[field_key] = count_map.get(record.get('id'), 0)
            except Exception:
                for record in records:
                    record[field_key] = 0

    def _batch_count_descendant_relations(self, data_source, object_type: str,
                                           records: List[Dict], field_key: str):
        """[R2-2.2 2026-06-11] 批量统计 descendant relations: 1 个 SQL 替代 N+1.

        原实现对每条记录各跑一次 _count_descendant_relations (2 SQL/record = 2N+1).
        新实现用 LEFT JOIN 一次 JOIN 出所有 parent 维度下的 descendant relations 计数.

        三种 object_type 的 JOIN 路径:
        - domain       : bo -> sm -> sub_domains -> (filter: sd.domain_id = ?)
        - sub_domain   : bo -> sm             -> (filter: sm.sub_domain_id = ?)
        - service_module: bo                  -> (filter: bo.service_module_id = ?)

        关系去重:
        - 用 COUNT(DISTINCT r.id) 防止 source/target 同 BO 时被算 2 次
        - LEFT JOIN 确保无 relations 的 parent 也出现在结果中 (count = 0)
        """
        if not records:
            return

        # 收集 parent_ids (去重)
        record_ids = [r.get('id') for r in records if r.get('id') is not None]
        unique_ids = list(set(record_ids))
        if not unique_ids:
            for record in records:
                record[field_key] = 0
            return

        # 根据 object_type 选 parent 维度列
        if object_type == 'domain':
            parent_col = 'sd.domain_id'
        elif object_type == 'sub_domain':
            parent_col = 'sm.sub_domain_id'
        elif object_type == 'service_module':
            parent_col = 'bo.service_module_id'
        else:
            # 未支持类型, fallback 到单记录 (与原版行为一致)
            for record in records:
                record_id = record.get('id')
                if record_id:
                    record[field_key] = self._count_descendant_relations(
                        data_source, object_type, record_id
                    )
                else:
                    record[field_key] = 0
            return

        try:
            placeholders = ','.join(['?'] * len(unique_ids))
            sql = (
                f"SELECT {parent_col}, COUNT(DISTINCT r.id) AS cnt "
                f"FROM business_objects bo "
                f"JOIN service_modules sm ON bo.service_module_id = sm.id "
                f"JOIN sub_domains sd ON sm.sub_domain_id = sd.id "
                f"LEFT JOIN relationships r "
                f"  ON r.source_bo_id = bo.id OR r.target_bo_id = bo.id "
                f"WHERE {parent_col} IN ({placeholders}) "
                f"GROUP BY {parent_col}"
            )
            cursor = data_source.execute(sql, tuple(unique_ids))
            count_map = {row[0]: row[1] for row in cursor.fetchall()}

            for record in records:
                rid = record.get('id')
                record[field_key] = count_map.get(rid, 0) if rid is not None else 0
        except Exception as e:
            # [FIX] fallback 到单记录实现 (N+1 但至少结果正确)
            import logging
            logging.getLogger(__name__).warning(
                '[R2-2.2] batch_count_descendant_relations failed, falling back to per-record: %s', e
            )
            for record in records:
                record_id = record.get('id')
                if record_id:
                    record[field_key] = self._count_descendant_relations(
                        data_source, object_type, record_id
                    )
                else:
                    record[field_key] = 0

    def _batch_count_org_members(self, data_source, records: List[Dict], field_key: str):
        if not records:
            return

        org_ids = [r.get('id') for r in records if r.get('id')]
        if not org_ids:
            return

        try:
            placeholders = ','.join(['?'] * len(org_ids))
            sql = f"""
                SELECT org_id, COUNT(*) as member_count
                FROM org_members
                WHERE org_id IN ({placeholders})
                GROUP BY org_id
            """
            cursor = data_source.execute(sql, tuple(org_ids))
            count_map = {row[0]: row[1] for row in cursor.fetchall()}

            for record in records:
                record[field_key] = count_map.get(record.get('id'), 0)
        except Exception:
            for record in records:
                record[field_key] = 0

    def _compute_subcontract_progress(self, records: List[Dict],
                                      field_ids: List[str],
                                      data_source=None) -> None:
        """委外进度七态（GAP-03 / spec §6.2；虚拟字段，不落列）。

        优先级: closed > settled > received > partially_received >
        material_sent > po_open > pending_po；工序已取消返回 cancelled
        （spec 未列，避免把取消工序误报为待下单）。

        口径: 委外 PO 行按 ``subcontract_scope='operation'`` 归属工序；到货
        与 ``SubcontractService._received_net_qty`` 一致取净收；已结算 =
        存在有效（非 cancelled/reversed、非红冲）发票行经 order_line_id
        回指工序 PO 行。单次 ``IN (...)`` 批量聚合，禁止 N+1。
        """
        if not records:
            return
        if data_source is None:
            data_source = getattr(registry, 'ds', None)
        if data_source is None:
            return
        ids = [item.get('id') for item in records
               if item.get('id') is not None]
        if not ids:
            return

        placeholders = ', '.join(['?'] * len(ids))
        po_qty: Dict[Any, float] = {}
        has_open_po: Dict[Any, bool] = {}
        received: Dict[Any, float] = {}
        settled = set()
        po_clause, po_extra = tenant_condition(
            'purchase_order_lines', data_source)
        vil_clause, vil_extra = tenant_condition(
            'vendor_invoice_lines', data_source, column_prefix='vil.')
        pol_clause, pol_extra = tenant_condition(
            'purchase_order_lines', data_source, column_prefix='pol.')
        vi_clause, vi_extra = tenant_condition(
            'vendor_invoices', data_source, column_prefix='vi.')
        try:
            po_sql = (
                'SELECT work_order_operation_id, '
                'COALESCE(SUM(CASE WHEN status <> ? THEN qty ELSE 0 END), 0), '
                'MAX(CASE WHEN status NOT IN (?, ?) THEN 1 ELSE 0 END) '
                'FROM purchase_order_lines '
                "WHERE subcontract_scope = 'operation' "
                'AND work_order_operation_id IN (%s)' % placeholders)
            po_params = ['cancelled', 'cancelled', 'closed'] + ids
            if po_clause:
                po_sql += ' AND ' + po_clause
                po_params += po_extra
            po_sql += ' GROUP BY work_order_operation_id'
            rows = data_source.execute(po_sql, po_params).fetchall()
            for op_id, qty, open_flag in rows:
                po_qty[op_id] = float(qty or 0)
                has_open_po[op_id] = bool(open_flag)

            # 净收唯一真源在 SubcontractService（§26.3 R4），此处只做批量调用。
            # [PLAT 2026-12-05] L4 实现经 hook 延迟解析，避免 L0→L4 反向依赖。
            received = get_hook('computation.received_net_qty_by_operation')(
                data_source, ids)

            settled_sql = (
                'SELECT DISTINCT pol.work_order_operation_id '
                'FROM vendor_invoice_lines vil '
                'JOIN purchase_order_lines pol ON pol.id = vil.order_line_id '
                'JOIN vendor_invoices vi ON vi.id = vil.invoice_id '
                "WHERE pol.subcontract_scope = 'operation' "
                'AND pol.work_order_operation_id IN (%s) '
                "AND COALESCE(vi.status, '') NOT IN ('cancelled', 'reversed') "
                'AND COALESCE(vi.reversal_of_invoice_id, 0) = 0'
                % placeholders)
            settled_params = list(ids)
            for clause, extra in ((vil_clause, vil_extra),
                                  (pol_clause, pol_extra),
                                  (vi_clause, vi_extra)):
                if clause:
                    settled_sql += ' AND ' + clause
                    settled_params += extra
            rows = data_source.execute(settled_sql, settled_params).fetchall()
            settled = {row[0] for row in rows}
        except Exception:  # noqa: BLE001 - 表/列缺失时不阻断主查询
            return

        for record in records:
            if ('is_outside_processing' in record
                    and not record.get('is_outside_processing')):
                for field_key in field_ids:
                    record[field_key] = None
                continue
            op_id = record.get('id')
            status = str(record.get('status') or '')
            if status == 'cancelled':
                state = 'cancelled'
            elif status == 'completed':
                state = 'closed'
            elif op_id in settled:
                state = 'settled'
            else:
                ordered = po_qty.get(op_id, 0.0)
                arrived = received.get(op_id, 0.0)
                if ordered > 1e-9 and arrived + 1e-9 >= ordered:
                    state = 'received'
                elif arrived > 1e-9:
                    state = 'partially_received'
                elif float(record.get('qty_sent') or 0) > 1e-9:
                    state = 'material_sent'
                elif has_open_po.get(op_id) or ordered > 1e-9:
                    state = 'po_open'
                else:
                    state = 'pending_po'
            for field_key in field_ids:
                record[field_key] = state

    def invalidate_cache(self, object_type: Optional[str] = None):
        if object_type:
            self._cache.pop(object_type, None)
        else:
            self._cache.clear()

    def compute_by_semantics(self, object_type: str, records: List[Dict],
                             data_source=None) -> List[Dict]:
        if not records:
            return records

        meta_obj = registry.get(object_type)
        if not meta_obj:
            return records

        by_computed = {}
        for f in meta_obj.fields:
            semantics = getattr(f, 'semantics', None)
            if not semantics:
                continue
            cb = getattr(semantics, 'computed_by', None)
            if cb:
                by_computed.setdefault(cb, []).append(f.id)

        if not by_computed:
            return records

        for computed_by_val, field_ids in by_computed.items():
            if computed_by_val == 'hierarchy_scope':
                self._compute_hierarchy_scope(records, field_ids, data_source)
            elif computed_by_val == 'doc_flow_consumed':
                self._compute_doc_flow_consumed(
                    records, field_ids, data_source, object_type)
            elif computed_by_val == 'subcontract_progress':
                self._compute_subcontract_progress(
                    records, field_ids, data_source)

        return records

    def _compute_doc_flow_consumed(self, records: List[Dict], field_ids: List[str],
                                   data_source=None,
                                   object_type: str = 'sales_contract_line') -> None:
        """合同行释放量派生列（虚拟字段，spec §3.2 / §6.4）。

        released_qty / remaining_qty      ← v_doc_flow_consumed_qty
        released_amount / remaining_amount ← v_doc_flow_consumed_amount

        单次 ``IN (...)`` 批量聚合，禁止 N+1。「余量」按 measure 口径二选一
        （C-R10 / C-PC-10）：quantity 行只出 remaining_qty，value 行只出 remaining_amount。

        释放池按 BO 选择（唯一事实源 = doc_flow_registry.get_pools，声明优先）：
        销售合同行 → POOL_SALES_CONTRACT，采购合同行 → POOL_PURCHASE_CONTRACT
        （两池互不可见，写错池余量恒满）。未登记对象回落到历史默认池，
        保证零行为变更。
        """
        if not records:
            return
        if data_source is None:
            # 兼容未注入 ds 的调用方（bo_api /query_bo），与 persistence_interceptor 同口径
            data_source = getattr(registry, 'ds', None)
        if data_source is None:
            return
        ids = [str(item.get('id')) for item in records
               if item.get('id') is not None]
        if not ids:
            return

        try:
            from meta.core.doc_flow_schema import POOL_SALES_CONTRACT, pool_for
        except Exception:  # noqa: BLE001 - 池常量缺失时不计算
            return

        pool = pool_for(object_type)
        if pool is None:
            # 未登记（或历史默认）→ 保持原有语义：按销售合同行池计算
            source_bo, pool = 'sales_contract_line', POOL_SALES_CONTRACT
        else:
            source_bo = object_type

        placeholders = ', '.join('?' * len(ids))
        params = [source_bo, pool] + ids
        qty_map: Dict[str, float] = {}
        amount_map: Dict[str, float] = {}
        try:
            rows = data_source.query(
                'SELECT source_id, SUM(consumed_qty) AS consumed '
                'FROM v_doc_flow_consumed_qty '
                'WHERE source_bo = ? AND pool = ? AND source_id IN (%s) '
                'GROUP BY source_id' % placeholders, params)
            qty_map = {str(r.get('source_id')): float(r.get('consumed') or 0)
                       for r in rows}
            rows = data_source.query(
                'SELECT source_id, SUM(consumed_amount) AS consumed '
                'FROM v_doc_flow_consumed_amount '
                'WHERE source_bo = ? AND pool = ? AND source_id IN (%s) '
                'GROUP BY source_id' % placeholders, params)
            amount_map = {str(r.get('source_id')): float(r.get('consumed') or 0)
                          for r in rows}
        except Exception as exc:  # noqa: BLE001 - 视图缺失（旧库）不阻断查询
            logger.warning('[ComputedFields] doc_flow_consumed 聚合失败: %s', exc)
            return

        for item in records:
            key = str(item.get('id'))
            released_qty = qty_map.get(key, 0.0)
            released_amount = amount_map.get(key, 0.0)
            is_value = str(item.get('measure') or '') == 'value'
            for field_id in field_ids:
                if field_id == 'released_qty':
                    item[field_id] = released_qty
                elif field_id == 'remaining_qty':
                    item[field_id] = (None if is_value else
                                      float(item.get('contract_qty') or 0)
                                      - released_qty)
                elif field_id == 'released_amount':
                    item[field_id] = released_amount
                elif field_id == 'remaining_amount':
                    item[field_id] = (float(item.get('contract_amount') or 0)
                                      - released_amount) if is_value else None

    def _compute_hierarchy_scope(self, records: List[Dict], field_ids: List[str],
                                  data_source=None):
        from meta.services.cascade_service import HierarchyConfigLoader
        from meta.services.query.computed_utils import ensure_hierarchy_ids_for_relationships

        if data_source:
            ensure_hierarchy_ids_for_relationships(data_source, records)

        for item in records:
            name, scope_id, _ = HierarchyConfigLoader.compute_scope(item)
            if not name:
                name = '同服务模块'
                scope_id = 'same_module'

            value_map = {
                'category_label': name,
                'category_type': scope_id,
            }
            for field_id in field_ids:
                if item.get(field_id) is None:
                    item[field_id] = value_map.get(field_id)


computation_service = ComputationService()
