# -*- coding: utf-8 -*-
"""
Schema 生成器 - 从元数据对象生成数据库 Schema

支持：
- 从 MetaObject 生成 CREATE TABLE 语句
- 从 MetaField 生成列定义
- 从 MetaRelation 生成外键约束
- 生成索引创建语句
- Schema 差异比较和增量更新
- 多数据源支持（通过 DataSource 抽象）
"""

import logging
import re

logger = logging.getLogger(__name__)

from typing import Any, List, Dict, Tuple, Optional
from meta.core.models import (
    MetaObject, MetaField, MetaRelation, FieldType, RelationType,
    ObjectType, FieldStorage, ViewConfig, IndexType, IndexSource, MetaIndex,
    registry,
)
from meta.core.datasource import DataSource, DataSourceType, get_data_source
from meta.core.sql_adapters import SQLDataSource
from meta.core.tenancy import (
    DEFAULT_TENANT_ID,
    resolve_object_tenancy as resolve_tenancy,
)
from meta.core.backend_contracts import (
    normalize_backend_name,
    resolve_backend_for_dialect,
    resolve_provider,
)
from meta.core.schema_ddl import (
    CHECK_EXEMPT_COLUMNS,
    DEFAULT_STRING_LENGTH,
    MAX_ENUM_CHECK_VALUES,
    PG_TYPE_MAPPING,
    RUNTIME_MANAGED_TABLES,
    SQLITE_TYPE_MAPPING,
    UID_COLUMN_DEFINITION,
    LegacyGenericDDLProvider,
    SchemaDDLProvider,
    _boolean_check_literal,
    _field_max_length,
    _replace_column_type,
    allowed_check_values,
    enum_check_values,
    is_write_anchor,
    iter_create_table_blocks,
    normalize_sql_type,
    parse_column_definition,
    parse_schema_text,
    resolve_system_fields,
    split_top_level,
    sqlite_type_affinity,
)
from meta.core.schema_ddl import SQLITE_TYPE_MAPPING as TYPE_MAPPING
from meta.core.schema_ddl.sqlite import (
    expected_index_sig,
    rebuild_table_with_checks,
    split_quoted_top_level,
)

# 兼容旧模块名：SchemaGenerator.TYPE_MAPPING / _sqlite_affinity / ...
_sqlite_affinity = sqlite_type_affinity


class SchemaGenerator:
    """Schema 生成器"""

    TYPE_MAPPING = SQLITE_TYPE_MAPPING
    PG_TYPE_MAPPING = PG_TYPE_MAPPING

    def __init__(self, dialect: str = "sqlite", profile=None, provider=None):
        self.dialect = dialect
        self.profile = profile
        if provider is not None:
            self.provider = provider
        elif profile is not None:
            name = getattr(profile, 'name', profile)
            self.provider = resolve_provider(
                normalize_backend_name(name), 'schema_ddl')
        else:
            backend = resolve_backend_for_dialect(dialect)
            self.provider = (
                resolve_provider(backend, 'schema_ddl')
                if backend else LegacyGenericDDLProvider()
            )

    def _sql_type(self, field: MetaField) -> str:
        """列类型：委托 schema DDL provider（STRING 按声明长度渲染）。"""
        return self.provider.sql_type(field)

    def _sql_check(self, field: MetaField,
                   table_name: Optional[str] = None) -> Optional[str]:
        """列级 CHECK：委托 provider（枚举超限/豁免列由中性 helper 判定）。"""
        return self.provider.sql_check(
            field, table_name, max_values=MAX_ENUM_CHECK_VALUES)
    
    def generate_create_table(self, meta_object: MetaObject) -> str:
        """生成 CREATE TABLE 或 CREATE VIEW 语句"""
        if meta_object.object_type == ObjectType.VIRTUAL:
            return ""

        # 写锚不生成 DDL：物理表结构由被锚定对象自身的 schema 负责。
        if is_write_anchor(meta_object):
            return ""
        if meta_object.table_name in RUNTIME_MANAGED_TABLES:
            return ""

        if not meta_object.table_name:
            return ""
        
        if meta_object.object_type == ObjectType.VIEW:
            return self._generate_create_view(meta_object)
        
        columns = []
        foreign_keys = []
        seen_db_columns = set()
        tenant_scope = resolve_tenancy(meta_object) == "tenant"
        tenant_unique_columns = []

        for field in meta_object.get_persistent_fields():
            if field.db_column in seen_db_columns:
                continue
            seen_db_columns.add(field.db_column)
            col_def = self._generate_column_definition(
                field, meta_object.table_name, tenant_scoped=tenant_scope
            )
            columns.append(col_def)
            # [T7.6] 租户表唯一列改为复合约束（tenant_id + 原列），避免跨租户冲突
            if tenant_scope and field.unique and field.id != "id" and field.db_column != "tenant_id":
                tenant_unique_columns.append(field.db_column)

        # [租户 P1 2026-11-17] tenant 表统一追加行级隔离列（与 v286 ALTER 列序一致）
        if tenant_scope and "tenant_id" not in seen_db_columns:
            columns.append(self.provider.tenant_column_definition())

        # [uid S1 2026-11-21] 系统身份列紧邻 tenant_id 追加；platform/exempt 不生成。
        # 已有同名列（YAML 显式声明）时跳过，避免重复列。
        if tenant_scope:
            for column_def in resolve_system_fields(meta_object):
                column_name = column_def.split()[0]
                if column_name in seen_db_columns:
                    continue
                seen_db_columns.add(column_name)
                if column_def == UID_COLUMN_DEFINITION:
                    column_def = self.provider.uid_column_definition()
                columns.append(column_def)

        # [审计物化列 SSOT] audit_callback 策略表（users/enum_types/enum_values）
        # updated_at 由 audit_materialization 在审计写入后按 audit_logs 的
        # MAX(created_at) WHERE action='UPDATE' 刷新；两方言统一由生成器产出，
        # 不再依赖 legacy v007_51 的 ALTER TABLE。
        if "updated_at" not in seen_db_columns and self._is_audit_callback_table(
            meta_object.table_name
        ):
            seen_db_columns.add("updated_at")
            columns.append(self.provider.audit_updated_at_definition())

        for column in tenant_unique_columns:
            columns.append("UNIQUE (tenant_id, {0})".format(column))
        
        for relation in meta_object.relations:
            # 【2026-10-06】原仅 PARENT_CHILD 生成 FK。但 yaml 中以 `type: reference`
            # 声明的"逻辑引用"（真 FK 语义）此前被静默丢弃 —— 现把 REFERENCE 一并纳入。
            # 为避免误伤：REFERENCE 必须显式声明 source_field（无 source_field 的旧式
            # `target_entity/source_key` 关系不生成 FK）。
            if relation.relation_type in (RelationType.PARENT_CHILD, RelationType.REFERENCE):
                if relation.relation_type == RelationType.REFERENCE and not relation.source_field:
                    continue
                fk_def = self._generate_foreign_key(relation)
                if fk_def:
                    foreign_keys.append(fk_def)
        
        all_columns = columns + foreign_keys
        
        sql = "CREATE TABLE IF NOT EXISTS {0} (\n    {1}\n)".format(
            meta_object.table_name,
            ",\n    ".join(all_columns)
        )
        
        return sql

    @staticmethod
    def _is_audit_callback_table(table_name: str) -> bool:
        """是否注册为 audit_callback 物化策略（物化列 updated_at 由生成器统一产出）。"""
        if not table_name:
            return False
        try:
            from meta.core.materialization_registry import get_registry

            tables = get_registry().get_audit_callback_tables()
            return any(name == table_name for name, _object_type in tables)
        except Exception:  # noqa: BLE001 - 注册表不可用时不阻塞生成
            return False
    
    def _create_view_head(self, table_name: str) -> str:
        """CREATE VIEW 前缀：委托 provider（PG: OR REPLACE + security_invoker）。"""
        return self.provider.view_head(table_name)

    def _generate_create_view(self, meta_object: MetaObject) -> str:
        """生成 CREATE VIEW 语句"""
        if meta_object.view_config and meta_object.view_config.sql_definition:
            sql = "{0} {1}".format(
                self._create_view_head(meta_object.table_name),
                meta_object.view_config.sql_definition
            )
        elif meta_object.view_definition:
            sql = "{0} {1}".format(
                self._create_view_head(meta_object.table_name),
                meta_object.view_definition
            )
        elif meta_object.view_config:
            sql = self._generate_view_from_config(meta_object)
        else:
            return ""
        if sql:
            sql = self.provider.rewrite_view_sql(meta_object, sql)
        return sql
    
    def _generate_view_from_config(self, meta_object: MetaObject) -> str:
        """从 view_config 生成 VIEW SQL"""
        config = meta_object.view_config
        if not config or not config.sources:
            return ""

        # [§23.8 改造 3] computed → LEFT JOIN (SELECT fk, AGG(col) … GROUP BY fk)
        parent_ref = config.sources[0].alias or config.sources[0].object
        computed_selects, computed_joins = self._computed_view_parts(
            meta_object, parent_ref)
        computed_names = {
            str(item.get('field')) for item in (getattr(meta_object, 'computed', None) or ())
            if isinstance(item, dict) and item.get('field')
        }

        parts = []

        select_fields = []
        for field in meta_object.fields:
            if field.db_column in computed_names:
                continue  # 聚合列由 computed 子查询提供，避免重名列
            if field.source:
                select_fields.append("{0} as {1}".format(field.source, field.db_column))
            else:
                select_fields.append(field.db_column)
        select_fields.extend(computed_selects)
        
        parts.append("SELECT {0}".format(", ".join(select_fields)))
        
        from_parts = []
        for src in config.sources:
            if src.alias:
                from_parts.append("{0} as {1}".format(src.object, src.alias))
            else:
                from_parts.append(src.object)
        parts.append("FROM {0}".format(", ".join(from_parts)))
        
        for join in config.joins:
            join_type = join.type.upper()
            parts.append("{0} JOIN {1} ON {2}".format(
                join_type, join.target, join.condition
            ))

        parts.extend(computed_joins)
        
        if config.filters:
            filter_parts = []
            for f in config.filters:
                if f.value is not None:
                    if isinstance(f.value, str):
                        filter_parts.append("{0} {1} '{2}'".format(f.field, f.operator.upper(), f.value))
                    else:
                        filter_parts.append("{0} {1} {2}".format(f.field, f.operator.upper(), f.value))
                else:
                    filter_parts.append("{0} {1}".format(f.field, f.operator.upper()))
            parts.append("WHERE {0}".format(" AND ".join(filter_parts)))
        
        if config.group_by:
            parts.append("GROUP BY {0}".format(", ".join(config.group_by)))
        
        if config.having:
            parts.append("HAVING {0}".format(config.having))
        
        if config.order_by:
            parts.append("ORDER BY {0}".format(", ".join(config.order_by)))
        
        sql = "{0} {1}".format(
            self._create_view_head(meta_object.table_name),
            " ".join(parts)
        )
        
        return sql

    #: computed 聚合 → SQL 函数（与 computed_fields.AGGREGATES 对齐）
    _COMPUTED_SQL_FUNCS = {'sum': 'SUM', 'avg': 'AVG', 'min': 'MIN', 'max': 'MAX'}

    def _computed_view_parts(self, meta_object: MetaObject, parent_ref: str):
        """[§23.8 改造 3] 生成 computed 的聚合子查询 SELECT 项与 LEFT JOIN。

        覆盖「父 + 单明细 + 单列 + 单表 AND 谓词」（§23.10/§23.13）；多跳等
        场景跳过，由视图自身 SQL / 服务层手写，避免静默生成错误聚合。
        """
        if not getattr(meta_object, 'computed', None):
            return [], []
        from meta.core.computed_fields import (
            ComputedSourceUnresolved, filter_sql, is_auto_eligible,
            resolve_computed_sources)
        try:
            items = [item for item in resolve_computed_sources(meta_object)
                     if is_auto_eligible(item)]
        except ComputedSourceUnresolved as exc:
            logger.warning('[SchemaGenerator] %s computed 声明不可解析，跳过: %s',
                           meta_object.id, exc)
            return [], []

        selects: List[str] = []
        joins: List[str] = []
        for index, item in enumerate(items):
            if item.aggregate == 'count':
                expr = 'COUNT(*)'
            else:
                func = self._COMPUTED_SQL_FUNCS.get(item.aggregate)
                if not func or not item.source_field:
                    continue
                expr = '{0}({1})'.format(func, item.source_field)
            fk = item.source.source_field
            alias = 'ca_{0}'.format(index)
            target = item.source.target_field or 'id'
            where, _ = filter_sql(item.filters, literal=True)
            where_sql = ' WHERE {0}'.format(where) if where else ''
            selects.append('{0}.{1} AS {1}'.format(alias, item.field))
            joins.append(
                'LEFT JOIN (SELECT {fk} AS ca_fk, {expr} AS {field} '
                'FROM {table}{where} GROUP BY {fk}) AS {alias} '
                'ON {alias}.ca_fk = {parent}.{target}'.format(
                    fk=fk, expr=expr, field=item.field,
                    table=item.source.table, where=where_sql, alias=alias,
                    parent=parent_ref, target=target))
        return selects, joins

    def _generate_column_definition(self, field: MetaField,
                                    table_name: Optional[str] = None,
                                    tenant_scoped: bool = False) -> str:
        """生成列定义（委托 provider；租户表唯一列走复合约束 T7.6）。"""
        return self.provider.column_definition(
            field, table_name, tenant_scoped=tenant_scoped,
            max_values=MAX_ENUM_CHECK_VALUES)
    
    def _generate_foreign_key(self, relation: MetaRelation) -> Optional[str]:
        """生成外键约束（REL-C-12：只读声明真源，禁止写死语义/回退命名）。"""
        if getattr(relation, "enforcement", "database") != "database":
            return None  # application / virtual 关系不生成 DB FK
        # [ORG-ALIGN-P0-1] 多态判别关系由应用层守卫校验，不生成伪 FK
        if getattr(relation, "discriminator", None):
            return None
        if relation.cardinality not in ["N:1", "1:1"]:
            return None
        # [REL-C 2026-12-23] 禁止静默回退 {target_object}_id：必须显式声明 source_field
        fk_column = getattr(relation, "source_field", "") or ""
        if not fk_column:
            return None
        # code 型关系（target_field != id）不生成 DDL 外键，由运行时守卫校验
        if getattr(relation, "target_field", None) not in (None, "", "id"):
            return None
        target_obj = registry.get(relation.target_object)
        # SQLite 的 FK 父表必须是实表；指向视图会让任何 DML / foreign_key_check
        # 直接抛 "foreign key mismatch"（见 v426）。视图型目标仅保留逻辑关系。
        if target_obj is not None and target_obj.object_type == ObjectType.VIEW:
            return None
        ref_table = target_obj.table_name if target_obj and target_obj.table_name else relation.target_object
        ref_column = "id"
        
        return "FOREIGN KEY ({0}) REFERENCES {1}({2})".format(
            fk_column, ref_table, ref_column
        )
    
    def generate_create_index(self, meta_object: MetaObject) -> List[str]:
        """生成 CREATE INDEX 语句（委托 schema DDL provider）

        索引来源优先级（借鉴 SAP CDS @AbapCatalog.index 体系）：
        1. YAML 显式定义（source=SCHEMA）
        2. 规则引擎从语义标注推导（source=RULE_ENGINE）
        3. 查询分析推荐（source=QUERY_ANALYSIS）
        """
        if meta_object.object_type in [ObjectType.VIEW, ObjectType.VIRTUAL]:
            return []
        if meta_object.table_name in RUNTIME_MANAGED_TABLES:
            return []

        # [I3 2026-12-24] 唯一索引规划与运行期身份同源（alt + canonical 唯一组）。
        # [tenant-bo M5 2026-12-24] 唯一约束落点统一由 UniqueConstraintPlan 决策，
        # 具体索引渲染（含方言差异）委托 schema DDL provider。
        from meta.core.unique_constraint_plan import build_unique_plan

        unique_plan = build_unique_plan(
            meta_object, tenancy=resolve_tenancy(meta_object))
        return self.provider.generate_create_indexes(
            meta_object, unique_plan=unique_plan)

    def _generate_fts_index(self, meta_object: MetaObject,
                            index: MetaIndex) -> List[str]:
        """生成全文索引 SQL（委托 provider：SQLite FTS5 / PG GIN tsvector）。"""
        return self.provider.generate_fts_index(meta_object, index)

    def generate_full_schema(self, meta_objects: List[MetaObject]) -> str:
        """生成完整的 Schema 定义（委托 provider：SQLite 内联 / PG 后置 FK）"""
        persistent_objects = [obj for obj in meta_objects
                              if obj.object_type in [ObjectType.ENTITY, ObjectType.VIEW]]

        sorted_objects = sorted(
            persistent_objects,
            key=lambda x: x.semantics.hierarchy_level
        )
        return self.provider.generate_full_schema(self, sorted_objects)

    def generate_column_dict(self, field: MetaField) -> Dict:
        """将 MetaField 转换为 DataSource 使用的列定义字典"""
        return {
            "type": self._sql_type(field),
            "required": field.required,
            "unique": field.unique,
            "default": field.default,
        }


class SchemaComparator:
    """Schema 比较器 - 比较元数据定义和实际数据库结构"""
    
    def __init__(self, data_source: DataSource, provider=None):
        self.ds = data_source
        if provider is not None:
            self.provider = provider
        else:
            dialect = getattr(data_source, 'dialect', None) or 'sqlite'
            self.provider = SchemaGenerator(dialect=dialect).provider
    
    def compare(self, meta_object: MetaObject) -> Dict:
        """比较元数据定义和实际数据库结构"""
        report = {
            "object_id": meta_object.id,
            "table_name": meta_object.table_name,
            "exists": False,
            "missing_columns": [],
            "extra_columns": [],
            "type_mismatches": [],
        }
        
        if meta_object.object_type == ObjectType.VIRTUAL:
            return report
        
        if not meta_object.table_name:
            return report
        
        if not self.ds.table_exists(meta_object.table_name):
            report["exists"] = False
            report["missing_columns"] = [f.db_column for f in meta_object.get_persistent_fields()]
            return report
        
        report["exists"] = True
        existing_columns = self.ds.get_table_columns(meta_object.table_name)
        meta_columns = {f.db_column: f for f in meta_object.get_persistent_fields()}
        expected_columns = set(meta_columns)
        # [L18 18.1] 生成器会按租户/uid/审计物化规则追加系统列，比较器必须按同一规则计算期望列，
        # 否则把 tenant_id / uid / updated_at 误报为 extra_columns（存量误报主因）。
        if resolve_tenancy(meta_object) == "tenant":
            if "tenant_id" not in expected_columns:
                expected_columns.add("tenant_id")
            for column_def in resolve_system_fields(meta_object):
                expected_columns.add(column_def.split()[0])
        if ("updated_at" not in expected_columns
                and SchemaGenerator._is_audit_callback_table(meta_object.table_name)):
            expected_columns.add("updated_at")

        for col_name, field in meta_columns.items():
            if col_name not in existing_columns:
                report["missing_columns"].append(col_name)
                continue
            # [P1-3 2026-11-06] 类型漂移：按 provider 类型等价规则比较，避免 VARCHAR/TEXT 误报
            declared = self.provider.comparison_type(field)
            actual = (existing_columns.get(col_name) or {}).get("type") or ""
            if not self.provider.types_equivalent(declared, actual):
                report["type_mismatches"].append({
                    "column": col_name,
                    "declared": declared,
                    "actual": actual,
                })

        for col_name in sorted(expected_columns - set(meta_columns)):
            if col_name not in existing_columns:
                report["missing_columns"].append(col_name)

        for col_name in existing_columns:
            if col_name not in expected_columns:
                report["extra_columns"].append(col_name)
        
        return report


class SchemaMigrator:
    """Schema 迁移器 - 执行 Schema 变更"""
    
    def __init__(self, data_source: DataSource):
        self.ds = data_source
        dialect = getattr(data_source, 'dialect', None) or 'sqlite'
        self.generator = SchemaGenerator(dialect=dialect)
        self.provider = self.generator.provider
        self.comparator = SchemaComparator(data_source, provider=self.provider)
    
    def migrate(self, meta_objects: List[MetaObject], dry_run: bool = False,
                include_views: bool = True) -> List[str]:
        """执行 Schema 迁移

        Args:
            include_views: False 时只建表/补列/补 FK/建索引，跳过 VIEW。
                视图的基表可能由迁移脚本补建（如 v405 建 v_supplier_uninvoiced_line），
                冷构建若先建视图会因 "no such table" 被静默跳过，后续依赖该视图的
                迁移即失败。故冷构建应「建表 → 迁移 → 再建视图」两阶段。
        """
        executed_sql = []
        
        persistent_objects = [obj for obj in meta_objects 
                            if obj.object_type in [ObjectType.ENTITY, ObjectType.VIEW]]
        if not include_views:
            persistent_objects = [obj for obj in persistent_objects
                                  if obj.object_type != ObjectType.VIEW]
        
        sorted_objects = sorted(
            persistent_objects,
            key=lambda x: x.semantics.hierarchy_level
        )
        table_map = {o.id: o.table_name for o in sorted_objects if o.table_name}
        raw_conn = getattr(self.ds, '_connection', None)
        saved_triggers = []
        if not dry_run and raw_conn is not None:
            saved_triggers = self.provider.snapshot_triggers(
                self.ds, raw_conn=raw_conn)
        
        for obj in sorted_objects:
            report = self.comparator.compare(obj)
            
            if not report["exists"]:
                sql = self.generator.generate_create_table(obj)
                if sql:
                    executed_sql.append(sql)
                    if not dry_run:
                        try:
                            self.ds.execute(sql)
                            self.ds.commit()
                        except Exception as e:
                            # [2026-11-05] 视图基表可能尚未建（如 doc_flow 未启用）；
                            # 单个 VIEW 失败不应中断整轮 schema sync（与索引同款降级）。
                            if obj.object_type == ObjectType.VIEW:
                                logger.warning(
                                    "[SchemaMigrator] CREATE VIEW skipped: %s | SQL: %s",
                                    e, sql)
                                continue
                            raise
                    print("[CREATE] {0}: {1}".format(obj.table_name, obj.name))
            else:
                if report["missing_columns"]:
                    for col_name in report["missing_columns"]:
                        field = next((f for f in obj.get_persistent_fields() if f.db_column == col_name), None)
                        if field:
                            col_def = self.generator._generate_column_definition(field, obj.table_name)
                            sql = "ALTER TABLE {0} ADD COLUMN {1}".format(obj.table_name, col_def)
                            executed_sql.append(sql)
                            if not dry_run:
                                try:
                                    self.ds.execute(sql)
                                    self.ds.commit()
                                except Exception as e:
                                    logger.warning("[SchemaMigrator] ALTER TABLE ADD COLUMN failed: %s | SQL: %s", e, sql)
                            print("[ALTER] {0}: ADD COLUMN {1}".format(obj.table_name, col_name))

                # [2026-11-08] 补落新增 FK：SQLite 无 ADD CONSTRAINT，只能重建表。
                # 此前表已存在时只走 ADD COLUMN 分支，新增的 relations 永远不会落成真 FK。
                executed_sql.extend(self._sync_missing_fks(obj, table_map, dry_run))
        
        self._strip_redundant_inline_uniques(sorted_objects, dry_run)

        for obj in sorted_objects:
            indexes = self.generator.generate_create_index(obj)
            for sql in indexes:
                executed_sql.append(sql)
                if not dry_run:
                    try:
                        self.ds.execute(sql)
                        self.ds.commit()
                    except Exception as e:
                        pass
        
        # 清理不再需要的过时索引（基于当前 YAML 定义，删除多余的 UNIQUE 索引）
        self._cleanup_stale_indexes(sorted_objects, dry_run)

        # FK 重建会临时删除依赖视图，视图重建后需补回丢失的触发器。
        if saved_triggers and raw_conn is not None and not dry_run:
            restored = self.provider.restore_triggers(
                self.ds, raw_conn, saved_triggers)
            if restored:
                print('[TRIGGER] 恢复 %d 个触发器' % restored)
        
        return executed_sql

    def _sync_missing_fks(self, obj, table_map, dry_run=False):
        """表已存在时补落新增 FK（委托 provider；SQLite 经重建表落地）。"""
        return self.provider.sync_missing_fks(
            self, obj, table_map, dry_run=dry_run)

    def _dependent_views(self, table):
        """返回 SQL 中引用了该表的视图 [(name, sql)]（委托 provider）。"""
        fn = getattr(self.provider, 'dependent_views', None)
        if fn is None:
            return []
        return fn(self.ds, table)

    def _rebuild_table_with_fks(self, table, fk_clauses):
        """把缺失的 FOREIGN KEY 子句补进现有 DDL 并重建表（委托 provider）。"""
        fn = getattr(self.provider, 'rebuild_table_with_fks', None)
        if fn is None:
            return []
        return fn(self.ds, table, fk_clauses)

    @staticmethod
    def _split_top_level(text):
        return split_quoted_top_level(text)

    def _strip_redundant_inline_uniques(self, sorted_objects, dry_run=False):
        """移除与显式唯一索引列等价的表级 UNIQUE 约束（委托 provider）。"""
        self.provider.strip_redundant_inline_uniques(
            self, sorted_objects, dry_run=dry_run)

    @staticmethod
    def _expected_index_sig(sql):
        return expected_index_sig(sql)

    def _reconcile_expected_indexes(self, obj, expected_map, dry_run=False):
        fn = getattr(self.provider, 'reconcile_expected_indexes', None)
        if fn is None:
            return
        fn(self, obj, expected_map, dry_run=dry_run)

    def _cleanup_stale_indexes(self, sorted_objects, dry_run=False):
        """删除基于过时 metadata 创建的 UNIQUE 索引（委托 provider）。"""
        self.provider.cleanup_stale_indexes(
            self, sorted_objects, dry_run=dry_run)


def sync_schema_from_meta(data_source: DataSource, meta_objects: List[MetaObject],
                          dry_run: bool = False, include_views: bool = True):
    """从元数据同步数据库 Schema（include_views=False 时只建表，见 `SchemaMigrator.migrate`）"""
    migrator = SchemaMigrator(data_source)
    return migrator.migrate(meta_objects, dry_run, include_views)
