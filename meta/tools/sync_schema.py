# -*- coding: utf-8 -*-
"""
Schema 同步工具 - 从元数据驱动数据库 Schema 更新

支持多数据源：
    python -m meta.tools.sync_schema --diff                    # 查看变更
    python -m meta.tools.sync_schema --execute                 # 执行同步（默认SQLite）
    python -m meta.tools.sync_schema --source sqlite --execute # SQLite
    python -m meta.tools.sync_schema --source mysql --execute  # MySQL
    python -m meta.tools.sync_schema --source postgresql       # PostgreSQL
"""

import argparse
import dataclasses
import json
import hashlib
import sqlite3
from typing import List, Dict, Any, Optional, Tuple
from pathlib import Path
from datetime import datetime

from meta import registry, get_meta_object
from meta.core.datasource import DataSource, get_data_source, DataSourceFactory
from meta.core.schema_generator import (
    SchemaGenerator, SchemaMigrator,
    allowed_check_values, normalize_sql_type, parse_schema_text,
    RUNTIME_MANAGED_TABLES,
    rebuild_table_with_checks, resolve_tenancy, sqlite_type_affinity,
)
from meta.core.models import MetaObject, ObjectType
from meta.core.yaml_loader import register_from_directory, get_yaml_schema_dir
from meta.core.backend_contracts import (
    BACKEND_PG,
    BACKEND_SQLITE,
    get_profile,
    list_profiles,
    resolve_backend_for_dialect,
    schema_snapshot_file,
    schema_snapshot_name,
)


def _snapshot_relpath(backend: str) -> str:
    """profile 声明的快照仓库相对路径（meta/schemas/<name>）。"""
    return "meta/schemas/" + schema_snapshot_name(backend)


SCHEMA_VERSION_FILE = "meta/schemas/.schema_version.json"
GENERATED_SCHEMA_PATH = _snapshot_relpath(BACKEND_SQLITE)
GENERATED_PG_SCHEMA_PATH = _snapshot_relpath(BACKEND_PG)
DEFAULT_CHECK_DB = "meta/architecture.db"

#: 既有 Schema 漂移豁免清单（非本次改动引入的存量问题），`_` 开头键忽略。
DRIFT_ALLOWLIST_PATH = "meta/schemas/drift_allowlist.json"


def load_drift_allowlist(path: Optional[str] = None) -> Dict[str, str]:
    """读取豁免清单 `{table.column: 理由}`；文件缺失或损坏返回空字典。"""
    target = Path(path or DRIFT_ALLOWLIST_PATH)
    if not target.exists():
        return {}
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        print("! 豁免清单读取失败: {0}".format(e))
        return {}
    return {k: v for k, v in data.items()
            if not k.startswith("_") and isinstance(v, str)}


def apply_drift_allowlist(report: Dict[str, List[str]],
                          allowlist: Dict[str, str]) -> Tuple[Dict[str, List[str]], List[str]]:
    """把命中豁免清单的条目移出报告，返回 (过滤后报告, 忽略标识列表)。"""
    if not allowlist:
        return report, []
    filtered = {key: [] for key in report}
    ignored = []
    for key, items in report.items():
        for item in items:
            ident = item.split(": ", 1)[0]
            if ident in allowlist:
                ignored.append(ident)
            else:
                filtered[key].append(item)
    return filtered, ignored


def _indexed_schema_files() -> List[Path]:
    """返回 git 索引内的 meta/schemas/*.yaml（未跟踪草稿不参与校验）。

    pre-commit 钩子会在 `git add` 之后运行，因此本次要提交的新 schema
    已在索引中；而其他会话留在工作区的未跟踪草稿不会形成全局阻塞。
    """
    import subprocess

    repo_root = Path(__file__).resolve().parents[2]
    proc = subprocess.run(
        ['git', '-C', str(repo_root), 'ls-files', '-z', '--',
         'meta/schemas/*.yaml'],
        capture_output=True, text=True)
    if proc.returncode != 0:
        print('! --tracked-only 需要 git 仓库上下文（{0}）'.format(
            (proc.stderr or '').strip() or 'git ls-files 失败'))
        return []
    return [repo_root / name for name in proc.stdout.split('\0') if name]


def _tracked_object_ids(paths: List[Path]) -> set:
    """解析索引内 YAML 的顶层 id，作为允许进入校验的对象集合。"""
    # [TEST-EFF 2026-12-11] C 实现 libyaml：逐个解析 git 索引内的 schema 取顶层 id。
    from meta.core import yaml_compat as yaml

    ids = set()
    for path in paths:
        if not path.exists():
            continue
        try:
            data = yaml.safe_load(path.read_bytes()) or {}
        except Exception:
            continue
        if isinstance(data, dict) and data.get('id'):
            ids.add(str(data['id']))
    return ids


def get_all_meta_objects(tracked_only: bool = False) -> List:
    """获取所有元数据对象；tracked_only 时只保留 git 索引内的对象。"""
    # [PoC A fix 2026-09-22] 确保 yaml 已加载到 registry
    if not registry.list_objects():
        register_from_directory(get_yaml_schema_dir())
    allowed = None
    if tracked_only:
        allowed = _tracked_object_ids(_indexed_schema_files())
    objects = []
    for obj_id in registry.list_objects():
        if allowed is not None and obj_id not in allowed:
            continue
        obj = get_meta_object(obj_id)
        if obj:
            objects.append(obj)
    return objects


#: [R6b 2026-11-21] 进入元数据指纹的规则声明字段（不含运行期/时间戳字段）。
RULE_FINGERPRINT_FIELDS = (
    'id', 'type', 'action_ref', 'state_field', 'from_states', 'to_state',
    'condition', 'error_code', 'required_field', 'forbidden_fields',
    'limit', 'limit_parameter', 'pool', 'source_bo', 'key_field',
    'quantity_field', 'disposition', 'severity', 'triggers', 'ui_hints',
    # [R5 2026-11-21] 规则生命周期声明：生效区间、试运行、命中策略
    # （spec §4.5）同样决定判定行为，必须参与指纹。
    'effective_from', 'effective_to', 'dry_run', 'hit_policy',
    # [§5.7-2 2026-11-21] 守卫名单决定迁移前置校验，同属判定行为。
    'guards',
)


def _rule_summary(rule: Any) -> Dict[str, Any]:
    """单条规则的声明摘要：只取 RULE_FINGERPRINT_FIELDS 中存在的字段。

    规则对象是 dataclass 时按 ``dataclasses.asdict`` 读取；普通对象
    （测试替身 / 适配层）走 ``getattr``。字段不存在就跳过，不臆造空值。
    """
    is_dataclass = dataclasses.is_dataclass(rule) and not isinstance(rule, type)
    source = dataclasses.asdict(rule) if is_dataclass else {}
    summary = {}
    for key in RULE_FINGERPRINT_FIELDS:
        attr = 'rule_type' if key == 'type' else key
        if is_dataclass:
            if attr not in source:
                continue
            value = source[attr]
        else:
            if not hasattr(rule, attr):
                continue
            value = getattr(rule, attr)
        if dataclasses.is_dataclass(value) and not isinstance(value, type):
            value = dataclasses.asdict(value)
        summary[key] = value
    return summary


def _rules_fingerprint(meta_object: MetaObject) -> str:
    """[R6b 2026-11-21] 规则声明指纹：按 id 排序后序列化。

    规则不改变 DDL，但决定校验/状态机/数量上限等行为。此前指纹只看列 +
    document / revision_policy，于是「只改了一条规则」会被 detect_changes
    判为「无变化」。这里按 id 排序，保证 YAML 条目重排不产生虚假变更。
    """
    rules = getattr(meta_object, 'rules', None) or []
    if not rules:
        return ""
    summaries = sorted((_rule_summary(rule) for rule in rules),
                       key=lambda item: str(item.get('id', '')))
    return json.dumps(summaries, sort_keys=True, default=str)


def _aux_meta_fingerprint(meta_object: MetaObject) -> str:
    """[P1-4 2026-11-06] 非列级元数据指纹（document / revision_policy / rules）。

    这些声明不改变 DDL，但决定取号、状态机、修订等行为。此前
    compute_meta_hash 只看列，于是「只改了单据六件套 / 修订策略」会被
    detect_changes 判为「无变化」，元数据变更在版本基线里静默丢失。
    [R6b 2026-11-21] 规则声明一并纳入（见 _rules_fingerprint）。
    """
    payload = {}
    profile = getattr(meta_object, 'document_profile', None)
    if profile is not None:
        payload['document'] = (
            dataclasses.asdict(profile) if dataclasses.is_dataclass(profile)
            else str(profile))
    policy = getattr(meta_object, 'revision_policy', None)
    if policy is not None:
        payload['revision_policy'] = (
            dataclasses.asdict(policy) if dataclasses.is_dataclass(policy)
            else str(policy))
    rules = _rules_fingerprint(meta_object)
    if rules:
        payload['rules'] = rules
    if not payload:
        return ""
    return json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)


def compute_meta_hash(meta_object: MetaObject) -> str:
    """计算元模型的哈希值（用于变更检测）"""
    content = "{0}|{1}|{2}|{3}".format(
        meta_object.table_name,
        "|".join([
            "{0}:{1}:{2}:{3}".format(
                f.db_column or "", f.field_type.value, f.required, f.unique
            ) for f in sorted(meta_object.fields, key=lambda x: (x.db_column or ""))
        ]),
        meta_object.semantics.hierarchy_level,
        _aux_meta_fingerprint(meta_object),
    )
    return hashlib.md5(content.encode()).hexdigest()


def load_schema_version() -> Dict[str, Any]:
    """加载Schema版本信息"""
    version_file = Path(SCHEMA_VERSION_FILE)
    if version_file.exists():
        with open(version_file, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"objects": {}, "last_sync": None}


def save_schema_version(version_data: Dict[str, Any]):
    """保存Schema版本信息"""
    version_file = Path(SCHEMA_VERSION_FILE)
    version_file.parent.mkdir(parents=True, exist_ok=True)
    version_data["last_sync"] = datetime.now().isoformat()
    with open(version_file, "w", encoding="utf-8") as f:
        json.dump(version_data, f, indent=2, ensure_ascii=False)


def detect_changes(meta_objects: List[MetaObject]) -> Dict[str, Any]:
    """检测元模型变更"""
    version_data = load_schema_version()
    stored_objects = version_data.get("objects", {})
    
    changes = {
        "new_objects": [],
        "deleted_objects": list(stored_objects.keys()),
        "modified_objects": [],
        "new_fields": [],
        "deleted_fields": [],
        "modified_fields": [],
        "no_change": [],
    }
    
    for obj in meta_objects:
        obj_id = obj.id
        current_hash = compute_meta_hash(obj)
        
        if obj_id in stored_objects:
            changes["deleted_objects"].remove(obj_id)
            stored_hash = stored_objects[obj_id].get("hash", "")
            stored_fields = stored_objects[obj_id].get("fields", [])
            
            if current_hash != stored_hash:
                current_fields = {f.db_column: f for f in obj.fields}
                stored_field_set = set(stored_fields)
                current_field_set = set(current_fields.keys())
                
                new_cols = current_field_set - stored_field_set
                deleted_cols = stored_field_set - current_field_set
                
                for col in new_cols:
                    changes["new_fields"].append({
                        "object": obj_id,
                        "field": col,
                        "type": current_fields[col].field_type.value,
                    })
                
                for col in deleted_cols:
                    changes["deleted_fields"].append({
                        "object": obj_id,
                        "field": col,
                    })
                
                changes["modified_objects"].append({
                    "object": obj_id,
                    "name": obj.name,
                    "new_fields": list(new_cols),
                    "deleted_fields": list(deleted_cols),
                })
            else:
                changes["no_change"].append(obj_id)
        else:
            changes["new_objects"].append({
                "object": obj_id,
                "name": obj.name,
                "table": obj.table_name,
            })
    
    return changes


def write_schema_version_baseline(meta_objects: List[MetaObject]) -> int:
    """[R6b 2026-11-21] 重建元数据指纹基线（只写 .schema_version.json，不触碰 DB）。

    与 sync_with_datasource 的版本写入口径一致，供只改声明（规则 / 单据
    六件套 / 修订策略）而无需迁移库结构时刷新基线。
    """
    version_data = {"objects": {}}
    for obj in meta_objects:
        version_data["objects"][obj.id] = {
            "hash": compute_meta_hash(obj),
            "fields": [f.db_column for f in obj.fields],
            "table": obj.table_name,
        }
    save_schema_version(version_data)
    print("Schema 版本基线已写入: {0}（对象 {1} 个）".format(
        SCHEMA_VERSION_FILE, len(version_data["objects"])))
    return 0


def show_diff(meta_objects: List[MetaObject]):
    """显示变更差异"""
    changes = detect_changes(meta_objects)
    
    print("=== 元模型变更分析 ===")
    print()
    
    if changes["new_objects"]:
        print("【新增对象】")
        for obj in changes["new_objects"]:
            print("  + {0}: {1} (表: {2})".format(obj["object"], obj["name"], obj["table"]))
        print()
    
    if changes["deleted_objects"]:
        print("【删除对象】")
        for obj_id in changes["deleted_objects"]:
            print("  - {0}".format(obj_id))
        print()
    
    if changes["new_fields"]:
        print("【新增字段】")
        for f in changes["new_fields"]:
            print("  + {0}.{1} ({2})".format(f["object"], f["field"], f["type"]))
        print()
    
    if changes["deleted_fields"]:
        print("【删除字段】")
        for f in changes["deleted_fields"]:
            print("  - {0}.{1}".format(f["object"], f["field"]))
        print()
    
    if changes["no_change"]:
        print("【无变更】")
        print("  {0}".format(", ".join(changes["no_change"])))
        print()
    
    total_changes = (
        len(changes["new_objects"]) +
        len(changes["deleted_objects"]) +
        len(changes["new_fields"]) +
        len(changes["deleted_fields"])
    )
    
    print("=== 统计 ===")
    print("  新增对象: {0}".format(len(changes["new_objects"])))
    print("  删除对象: {0}".format(len(changes["deleted_objects"])))
    print("  新增字段: {0}".format(len(changes["new_fields"])))
    print("  删除字段: {0}".format(len(changes["deleted_fields"])))
    print("  无变更:   {0}".format(len(changes["no_change"])))
    print()
    
    if total_changes == 0:
        print("[DECORATIVE] Schema已是最新，无需同步")
    else:
        print("! 检测到 {0} 处变更，需要同步Schema".format(total_changes))
    
    return changes


def create_data_source(source_type: str, **kwargs) -> DataSource:
    """
    创建数据源
    
    Args:
        source_type: 数据源类型 (sqlite, mysql, postgresql)
        **kwargs: 连接参数
        
    Returns:
        数据源实例
    """
    return get_data_source(source_type, **kwargs)


def sync_with_datasource(ds: DataSource, dry_run: bool = False):
    """
    使用指定数据源同步 Schema
    
    Args:
        ds: 数据源实例
        dry_run: 是否只预览
    """
    print("=== Schema 同步 ===")
    print("数据源: {0}".format(ds.source_type.value))
    print()
    
    meta_objects = get_all_meta_objects()
    
    changes = show_diff(meta_objects)
    
    total_changes = (
        len(changes["new_objects"]) +
        len(changes["deleted_objects"]) +
        len(changes["new_fields"]) +
        len(changes["deleted_fields"])
    )
    
    if total_changes == 0:
        ds.disconnect()
        return
    
    migrator = SchemaMigrator(ds)
    sql_list = migrator.migrate(meta_objects, dry_run=dry_run)
    
    print("\n=== 执行的 SQL ===")
    for i, sql in enumerate(sql_list, 1):
        print("\n[{0}]".format(i))
        print(sql)
    
    if not dry_run:
        version_data = {"objects": {}}
        for obj in meta_objects:
            version_data["objects"][obj.id] = {
                "hash": compute_meta_hash(obj),
                "fields": [f.db_column for f in obj.fields],
                "table": obj.table_name,
            }
        save_schema_version(version_data)
        print("\n[DECORATIVE] Schema版本已更新")
    
    ds.disconnect()
    print("\n=== 完成 ===")


def sync_local(db_path: str, dry_run: bool = False):
    """同步本地 SQLite 数据库"""
    ds = create_data_source("sqlite", path=db_path)
    sync_with_datasource(ds, dry_run)


def sync_mysql(host: str, port: int, user: str, password: str, database: str, dry_run: bool = False):
    """同步 MySQL 数据库"""
    ds = create_data_source(
        "mysql",
        host=host,
        port=port,
        user=user,
        password=password,
        database=database,
    )
    sync_with_datasource(ds, dry_run)


def sync_postgresql(host: str, port: int, user: str, password: str, database: str, dry_run: bool = False):
    """同步 PostgreSQL 数据库"""
    ds = create_data_source(
        "postgresql",
        host=host,
        port=port,
        user=user,
        password=password,
        database=database,
    )
    sync_with_datasource(ds, dry_run)


_SNAPSHOT_HEADERS = {
    BACKEND_SQLITE: "-- 自动生成的 Schema\n-- 生成时间: {0}\n\n",
    BACKEND_PG: (
        "-- 自动生成的 PostgreSQL 基线 Schema（禁止手改，由 sync_schema --generate --source postgresql 产出）\n"
        "-- 生成时间: {0}\n\n"
    ),
}
_PRINT_SCHEMA_BACKENDS = frozenset({BACKEND_SQLITE})


def _snapshot_header(profile) -> str:
    """按 profile 生成快照文件头（未知后端使用通用说明）。"""
    template = _SNAPSHOT_HEADERS.get(profile.name)
    if template is None:
        template = (
            "-- 自动生成的 {name} Schema（禁止手改，由 sync_schema --generate 产出）\n"
            "-- 生成时间: {{ts}}\n\n"
        )
        return template.format(name=profile.name, ts=datetime.now())
    return template.format(datetime.now())


def generate_schema(dialect: str = "sqlite"):
    """按 profile 生成 Schema 快照（sqlite → 默认快照；postgresql/pg → PG 快照）。"""
    print("=== 生成 Schema ===")

    backend = resolve_backend_for_dialect(dialect) or BACKEND_SQLITE
    profile = get_profile(backend)
    generator = SchemaGenerator(profile.name)
    meta_objects = get_all_meta_objects()

    schema_sql = generator.generate_full_schema(meta_objects)

    output_path = schema_snapshot_file(profile.name)
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(_snapshot_header(profile))
        f.write(schema_sql)

    print("Schema 已生成: {0}".format(_snapshot_relpath(profile.name)))
    if profile.name in _PRINT_SCHEMA_BACKENDS:
        print("\n=== Schema 内容 ===")
        print(schema_sql)


def build_expected_schema(meta_objects: List[MetaObject]) -> Dict[str, Dict[str, Any]]:
    """YAML 期望 DDL：{表: {columns: {列: {type, check}}}}（忽略视图/虚拟对象）。"""
    generator = SchemaGenerator("sqlite")
    expected = {}
    for obj in meta_objects:
        if obj.object_type in (ObjectType.VIRTUAL, ObjectType.VIEW) or not obj.table_name:
            continue
        if obj.is_view and str(getattr(obj.semantics, "category", "") or "").strip().endswith("_anchor"):
            continue
        # 运行期/迁移拥有 DDL 的表不进 schema 基线（与 SchemaGenerator 同口径）
        if obj.table_name in RUNTIME_MANAGED_TABLES:
            continue
        columns = {}
        for field in obj.get_persistent_fields():
            if field.db_column in columns:
                continue
            columns[field.db_column] = {
                "type": normalize_sql_type(generator._sql_type(field)),
                "check": allowed_check_values(obj.table_name, field) or None,
            }
        # [租户 P1 2026-11-17] 生成器为 tenant 表追加 tenant_id，期望 DDL 需同步
        if resolve_tenancy(obj) == "tenant":
            columns.setdefault("tenant_id", {"type": "INTEGER", "check": None})
        expected[obj.table_name] = {"object": obj.id, "columns": columns}
    return expected


def load_snapshot_schema(path: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
    """读取 profile 声明的 Schema 快照（默认 SQLite 快照）。"""
    file_path = Path(path) if path else schema_snapshot_file(BACKEND_SQLITE)
    if not file_path.exists():
        return {}
    return parse_schema_text(file_path.read_text(encoding="utf-8"))


def load_db_schema(ds: DataSource) -> Dict[str, Dict[str, Any]]:
    """读取真实库结构（SQLite 取 sqlite_master；其他源回退列信息，无 CHECK）。"""
    schema = {}
    for table in ds.list_tables():
        sql_text = ""
        try:
            cursor = ds.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,))
            row = cursor.fetchone()
            sql_text = row[0] if row else ""
        except Exception:
            sql_text = ""
        columns = {}
        if sql_text:
            for name, info in parse_schema_text(sql_text).items():
                if name.lower() == table.lower():
                    columns = info["columns"]
                    break
        if not columns:
            for name, info in ds.get_table_columns(table).items():
                columns[name] = {"type": normalize_sql_type(info.get("type")), "check": None}
        schema[table] = {"columns": columns}
    return schema


def compare_schema(expected: Dict[str, Dict[str, Any]],
                   actual: Dict[str, Dict[str, Any]]) -> Dict[str, List[str]]:
    """比对期望与实际：表缺失 / 列缺失 / 类型亲和性不符 / CHECK 缺失或不一致 / 多余列。

    类型按 SQLite 亲和性比较：`VARCHAR(10)` 与 `VARCHAR(200)` 视为同型
    （SQLite 不强制长度，应用层 max_length 才是实际约束），只有亲和性
    变化（如 TEXT→INTEGER）才计入漂移。
    ``extra_columns``：expected 中存在的表里，actual 有而 expected 未声明的列
    （[D7 2026-12-19] DB 有、YAML 无的真源漂移；存量豁免走 drift_allowlist.json）。
    """
    report = {
        "missing_tables": [],
        "missing_columns": [],
        "type_mismatches": [],
        "check_missing": [],
        "extra_columns": [],
    }
    for table in sorted(expected):
        spec = expected[table]
        got = actual.get(table)
        if got is None:
            report["missing_tables"].append(table)
            continue
        got_columns = got["columns"]
        for column in sorted(spec["columns"]):
            want = spec["columns"][column]
            if column not in got_columns:
                report["missing_columns"].append("{0}.{1}".format(table, column))
                continue
            have = got_columns[column]
            if sqlite_type_affinity(have.get("type")) != sqlite_type_affinity(want.get("type")):
                report["type_mismatches"].append(
                    "{0}.{1}: 期望 {2} / 实际 {3}".format(
                        table, column, want.get("type"), have.get("type")))
            want_check = want.get("check")
            if not want_check:
                continue
            have_check = have.get("check")
            if not have_check:
                report["check_missing"].append("{0}.{1}".format(table, column))
            elif set(have_check) != set(want_check):
                report["check_missing"].append(
                    "{0}.{1}: 期望 {2} / 实际 {3}".format(
                        table, column, want_check, have_check))
        for column in sorted(got_columns):
            if column not in spec["columns"]:
                report["extra_columns"].append("{0}.{1}".format(table, column))
    return report


def print_schema_report(report: Dict[str, List[str]], source_label: str) -> int:
    """打印五类差异；返回差异总数。"""
    print("=== Schema 单源比对 ===")
    print("比对目标: {0}".format(source_label))
    print()
    titles = (
        ("missing_tables", "【表缺失】"),
        ("missing_columns", "【列缺失】"),
        ("type_mismatches", "【类型不符】"),
        ("check_missing", "【CHECK 缺失或不一致】"),
        ("extra_columns", "【多余列】"),
    )
    total = 0
    for key, title in titles:
        items = report.get(key, [])
        total += len(items)
        if not items:
            continue
        print(title)
        for item in items:
            print("  - {0}".format(item))
        print()
    print("=== 统计 ===")
    print("  表缺失: {0}".format(len(report["missing_tables"])))
    print("  列缺失: {0}".format(len(report["missing_columns"])))
    print("  类型不符: {0}".format(len(report["type_mismatches"])))
    print("  CHECK:  {0}".format(len(report["check_missing"])))
    print("  多余列: {0}".format(len(report.get("extra_columns", []))))
    print("  合计:   {0}".format(total))
    print()
    return total


def apply_schema_fixes(db_path: str, report: Dict[str, List[str]],
                       expected: Dict[str, Dict[str, Any]]) -> int:
    """按报告补齐：ADD COLUMN / 类型亲和性对齐 / CHECK 重建。

    表缺失一律拒绝（--apply 不建表）；纯 VARCHAR 长度差异不会进入报告，
    因此不会触发重建。
    """
    if report["missing_tables"]:
        print("! 存在表缺失，需人工处理（--apply 不建表）")

    applied = 0
    # 1) ADD COLUMN
    for entry in report["missing_columns"]:
        table, _, column = entry.partition(".")
        col_def = expected.get(table, {}).get("columns", {}).get(column)
        if not col_def:
            continue
        conn = sqlite3.connect(str(Path(db_path)), timeout=30)
        try:
            conn.execute("ALTER TABLE {0} ADD COLUMN {1} {2}".format(
                table, column, col_def["type"]))
            conn.commit()
            applied += 1
            print("  + ADD COLUMN {0}.{1} {2}".format(table, column, col_def["type"]))
        finally:
            conn.close()

    # 2) 类型 + CHECK 按表聚合，一次重建完成
    per_table = {}

    def _plan(table: str) -> Dict[str, Dict[str, str]]:
        return per_table.setdefault(table, {"types": {}, "checks": {}})

    for entry in report["type_mismatches"]:
        key = entry.split(":", 1)[0]
        table, _, column = key.partition(".")
        col_def = expected.get(table, {}).get("columns", {}).get(column)
        if col_def:
            _plan(table)["types"][column] = col_def["type"]
    for entry in report["check_missing"]:
        key = entry.split(":", 1)[0]
        table, _, column = key.partition(".")
        values = expected.get(table, {}).get("columns", {}).get(column, {}).get("check")
        if values:
            _plan(table)["checks"][column] = values

    for table, plan in per_table.items():
        if rebuild_table_with_checks(
                db_path, table, plan["checks"], types=plan["types"]):
            applied += 1
            print("  + REBUILD {0}: 类型 {1} / CHECK {2}".format(
                table, ", ".join(sorted(plan["types"])) or "-",
                ", ".join(sorted(plan["checks"])) or "-"))

    print("  --apply 完成，共 {0} 项".format(applied))
    return applied


def _strip_generated_header(text: str) -> str:
    """去掉生成物头部的时间戳/说明行，仅比较 DDL 主体。"""
    kept = [
        line for line in text.splitlines()
        if not line.startswith('-- 生成时间:')
        and not line.startswith('-- 自动生成的')
    ]
    return '\n'.join(kept).strip()


def _snapshot_backends() -> Tuple[str, ...]:
    """所有声明了 schema 快照的 profile（active/retired 均遍历）。"""
    return tuple(
        profile.name for profile in list_profiles()
        if profile.schema_snapshot_name
    )


def _check_snapshot_for_backend(backend: str, tracked_only: bool = False) -> int:
    """单个 profile 快照漂移检查：重生成 DDL 并与提交快照文本比对。"""
    profile = get_profile(backend)
    rel = _snapshot_relpath(profile.name)
    path = schema_snapshot_file(profile.name)
    if not path.exists():
        print("! 缺少 {0} Schema 快照: {1}".format(profile.name.upper(), rel))
        return 2
    generator = SchemaGenerator(profile.name)
    expected_sql = generator.generate_full_schema(
        get_all_meta_objects(tracked_only=tracked_only))
    committed = path.read_text(encoding="utf-8")
    if _strip_generated_header(expected_sql) == _strip_generated_header(committed):
        print("OK: YAML 期望 DDL 与 {0} 一致".format(rel))
        return 0
    print("FAIL: 检测到 {0} Schema 漂移（{1}）".format(profile.name.upper(), rel))
    print("  修复: python -m meta.tools.sync_schema --generate --source {0}".format(profile.name))
    return 1


def check_pg_snapshot(tracked_only: bool = False) -> int:
    """PG 快照漂移检查（兼容入口）。"""
    return _check_snapshot_for_backend(BACKEND_PG, tracked_only=tracked_only)


def _requested_source(raw: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
    """解析 --source 原始值与 profile 名；未指定返回 (None, None)。"""
    if raw is None or not str(raw).strip():
        return None, None
    text = str(raw).strip().lower()
    return text, resolve_backend_for_dialect(text)


def _run_schema_lint(tracked_only: bool) -> int:
    from meta.tools.schema_lint import print_violations, run_all
    lint_paths = _indexed_schema_files() if tracked_only else None
    return print_violations(run_all(paths=lint_paths))


def check_schema(args) -> int:
    """--check：比对期望 DDL 与真实库/快照；有差异 exit 1。"""
    tracked_only = bool(getattr(args, 'tracked_only', False))
    source_text, backend = _requested_source(getattr(args, 'source', None))

    if args.against == "snapshot":
        if args.diff:
            show_diff(get_all_meta_objects(tracked_only=tracked_only))
        if source_text is None:
            backends = _snapshot_backends()
        elif backend is None:
            print("! 未注册的 Schema 快照数据源: {0}".format(source_text))
            return 2
        elif not get_profile(backend).schema_snapshot_name:
            print("! 后端 {0} 未声明 Schema 快照".format(backend))
            return 2
        else:
            backends = (backend,)

        rc = 0
        for name in backends:
            rc = max(rc, _check_snapshot_for_backend(name, tracked_only=tracked_only))
        if rc:
            return rc
        lint_total = 0
        if not getattr(args, "no_lint", False):
            lint_total = _run_schema_lint(tracked_only)
        if lint_total:
            print("FAIL: Schema Lint 违规 {0} 处".format(lint_total))
            return 1
        return 0

    meta_objects = get_all_meta_objects(tracked_only=tracked_only)
    expected = build_expected_schema(meta_objects)

    if args.diff:
        show_diff(meta_objects)

    if source_text is not None and backend not in frozenset({BACKEND_SQLITE}):
        print("! --check --against db 本轮只支持 SQLite（--source sqlite）")
        return 2
    db_path = args.local or DEFAULT_CHECK_DB
    if not Path(db_path).exists():
        print("! 数据库不存在: {0}".format(db_path))
        return 2
    ds = create_data_source(BACKEND_SQLITE, path=db_path)
    try:
        actual = load_db_schema(ds)
    finally:
        ds.disconnect()
    source_label = db_path

    report = compare_schema(expected, actual)
    ignored: List[str] = []
    if not args.strict:
        report, ignored = apply_drift_allowlist(report, load_drift_allowlist())
    total = print_schema_report(report, source_label)
    if ignored:
        print("  已豁免: {0} 处（{1}）".format(len(ignored), DRIFT_ALLOWLIST_PATH))
        print()

    if total and args.apply and args.against == "db":
        apply_schema_fixes(args.local or DEFAULT_CHECK_DB, report, expected)

    lint_total = 0
    if not getattr(args, "no_lint", False):
        lint_total = _run_schema_lint(tracked_only)

    if total:
        print("FAIL: 检测到 {0} 处 Schema 漂移".format(total))
        return 1
    if lint_total:
        print("FAIL: Schema Lint 违规 {0} 处".format(lint_total))
        return 1
    print("OK: YAML 期望 DDL 与 {0} 一致".format(source_label))
    return 0


def list_supported_sources():
    """列出支持的数据源"""
    print("=== 支持的数据源 ===")
    for src_type in DataSourceFactory.list_supported():
        print("  - {0}".format(src_type.value))


def main() -> int:
    parser = argparse.ArgumentParser(description="Schema 同步工具")
    parser.add_argument("--dry-run", action="store_true", help="只生成 SQL 不执行")
    parser.add_argument("--execute", action="store_true", help="执行 Schema 变更")
    parser.add_argument("--diff", action="store_true", help="显示变更差异")
    parser.add_argument("--generate", action="store_true", help="生成 Schema 文件")
    parser.add_argument("--list-sources", action="store_true", help="列出支持的数据源")
    parser.add_argument("--check", action="store_true",
                        help="比对 YAML 期望 DDL 与真实库/快照，有漂移则 exit 1")
    parser.add_argument("--against", choices=("db", "snapshot"), default="db",
                        help="--check 的比对目标：db=真实库 / snapshot=profile 声明的 Schema 快照")
    parser.add_argument("--apply", action="store_true",
                        help="仅补齐 ADD COLUMN 与 CHECK（不处理 DROP / 类型变更）")
    parser.add_argument("--strict", action="store_true",
                        help="忽略 drift_allowlist.json，报告全部漂移")
    parser.add_argument("--no-lint", action="store_true",
                        help="跳过 Schema Lint（LINT-1–7，仅调试用）")
    parser.add_argument("--write-version", action="store_true",
                        help="重建元数据指纹基线（只写 .schema_version.json，不改库）")
    parser.add_argument("--tracked-only", action="store_true",
                        help="只校验 git 索引内的 schema 文件（未跟踪草稿不参与）")

    parser.add_argument("--source", type=str, default=None,
                        help="数据源类型（兼容 sqlite/mysql/postgresql；内部映射 profile）")
    parser.add_argument("--local", type=str, default=None,
                        help="SQLite 数据库路径（默认 data/app.db；--check 默认 meta/architecture.db）")
    
    parser.add_argument("--host", type=str, default="localhost", help="数据库主机")
    parser.add_argument("--port", type=int, default=3306, help="数据库端口")
    parser.add_argument("--user", type=str, default="root", help="数据库用户")
    parser.add_argument("--password", type=str, default="", help="数据库密码")
    parser.add_argument("--database", type=str, default="", help="数据库名称")
    
    args = parser.parse_args()
    
    source_text, backend = _requested_source(args.source)

    if args.list_sources:
        list_supported_sources()
    elif args.generate:
        generate_schema(source_text or BACKEND_SQLITE)
    elif args.write_version:
        return write_schema_version_baseline(get_all_meta_objects())
    elif args.check:
        return check_schema(args)
    elif args.diff:
        meta_objects = get_all_meta_objects()
        show_diff(meta_objects)
    elif backend in frozenset({BACKEND_SQLITE}) or (source_text is None):
        sync_local(args.local or "data/app.db", dry_run=args.dry_run)
    elif backend in frozenset({BACKEND_PG}):
        sync_postgresql(args.host, args.port, args.user, args.password, args.database, dry_run=args.dry_run)
    elif source_text in frozenset({"mysql"}):
        sync_mysql(args.host, args.port, args.user, args.password, args.database, dry_run=args.dry_run)
    else:
        print("不支持的数据源类型: {0}".format(args.source))
        list_supported_sources()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
