"""WM 主数据静态 lint（MD-28）。

规则（元数据驱动，不维护硬编码表白名单）：
1. location 对象不得声明/生成 work_area_id 反向列；
2. 任何声明 db_column=work_area_id 的 BO，必须在 YAML 中声明：
   - 到 work_area 的 relation（source_field=work_area_id），或
   - deletion_policy.restrict_on 中对 work_areas.work_area_id 的引用声明。
运行：python -m meta.tools.wms_masterdata_lint [--root .]
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import yaml

from meta.core.backend_contracts import (
    BACKEND_SQLITE,
    schema_snapshot_file,
    schema_snapshot_name,
)

ROOT = Path(__file__).resolve().parents[2]
SCHEMAS_DIR = ROOT / 'meta' / 'schemas'
GENERATED_SQL = schema_snapshot_file(BACKEND_SQLITE, root=ROOT)


def _load_schema(path: Path):
    try:
        data = yaml.safe_load(path.read_text(encoding='utf-8'))
    except Exception as exc:  # noqa: BLE001
        return None, '无法解析 %s: %s' % (path.name, exc)
    return data if isinstance(data, dict) else None, None


def _has_work_area_metadata(data: dict) -> bool:
    for rel in data.get('relations') or ():
        if not isinstance(rel, dict):
            continue
        if str(rel.get('source_field') or '') != 'work_area_id':
            continue
        target = str(rel.get('target') or '')
        if target in ('work_area', 'work_areas'):
            return True
    policy = data.get('deletion_policy') or {}
    for item in policy.get('restrict_on') or ():
        if not isinstance(item, dict):
            continue
        if str(item.get('table') or '') == 'work_areas' \
                and str(item.get('foreign_key') or '') == 'work_area_id':
            return True
    return False


def _locations_has_work_area_id(sql_path: Path) -> bool:
    if not sql_path.exists():
        return False
    text = sql_path.read_text(encoding='utf-8')
    match = re.search(
        r'CREATE TABLE(?: IF NOT EXISTS)?\s+"?locations"?\s*\((.*?)\);',
        text, flags=re.S | re.I)
    if not match:
        return False
    return bool(re.search(r'\bwork_area_id\b', match.group(1)))


def run_lint(root: Path | None = None) -> list:
    base = Path(root) if root else ROOT
    schemas_dir = base / 'meta' / 'schemas'
    sql_path = schema_snapshot_file(BACKEND_SQLITE, root=base)
    problems = []
    for path in sorted(schemas_dir.glob('*.yaml')):
        text = path.read_text(encoding='utf-8')
        if 'work_area_id' not in text:
            continue  # 无 work_area_id 的 schema 不可能触发 MD-28 规则
        data, error = _load_schema(path)
        if error:
            problems.append(error)
            continue
        if not data:
            continue
        object_id = str(data.get('id') or '')
        fields = [field for field in (data.get('fields') or ())
                  if isinstance(field, dict)]
        has_work_area_field = any(
            str(field.get('db_column') or field.get('id') or '') == 'work_area_id'
            for field in fields)
        if object_id == 'location' and has_work_area_field:
            problems.append(
                'location.yaml 不得声明 work_area_id（MD-28 反向列禁令）')
        if object_id != 'location' and has_work_area_field \
                and not _has_work_area_metadata(data):
            problems.append(
                '%s 声明了 work_area_id，但缺少 relation(work_area) 或 '
                'deletion_policy.restrict_on 声明' % path.name)
    if _locations_has_work_area_id(sql_path):
        problems.append(
            '%s: locations 表出现 work_area_id'
            % schema_snapshot_name(BACKEND_SQLITE))
    return problems


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    root = ROOT
    if '--root' in args:
        index = args.index('--root')
        if index + 1 < len(args):
            root = Path(args[index + 1])
    problems = run_lint(root)
    if problems:
        print('[wms_masterdata_lint] FAIL (%d):' % len(problems))
        for item in problems:
            print('  - ' + item)
        return 1
    print('[wms_masterdata_lint] OK: MD-28 location 无 work_area_id 反向列，'
          'work_area_id 引用均有元数据声明')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
