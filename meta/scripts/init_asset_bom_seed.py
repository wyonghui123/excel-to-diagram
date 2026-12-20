# -*- coding: utf-8 -*-
"""设备装配 BOM 场景种子（S15，SCN-BOM- 前缀）

用途
----
为设备装配 BOM（as-maintained，`equipment_bom_lines`）准备可重复写入的
演示/回归数据：1 台设备 + 1 条 active production 设计结构（常规/可选默认/
幻影穿透叶子）+ 服务生成的首次基线 + 1 行 MANUAL 偏差 + 1 条换件历史。

不经过 BO 层与守卫拦截：结构与设备行直接 upsert；装配行仍经
`EquipmentBomService.register_baseline / replace_component` 写入（保证满足
基线/偏差/换件口径）。

约定
----
· 业务编码统一 ``SCN-BOM-`` 前缀（设备编号 ``SCN-EQ-KIT-001``），
  ``--cleanup`` 只删该前缀数据，不触碰 S1–S10 BOM 种子与销售/territory 种子。
· 幂等：设备按 equipment_no 查重；基线与换件按服务自身幂等口径命中
  （重复执行不新增行）。

用法
----
    python -m meta.scripts.init_asset_bom_seed            # 写入（幂等）
    python -m meta.scripts.init_asset_bom_seed --verify   # 自检
    python -m meta.scripts.init_asset_bom_seed --cleanup  # 仅清理
    python -m meta.scripts.init_asset_bom_seed --reset    # 清理后重写
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from meta.services.equipment_bom_service import EquipmentBomService

CODE_PREFIX = 'SCN-BOM-'
EQUIPMENT_NO = 'SCN-EQ-KIT-001'
BASE_UOM = 2                # 真实库基础单位（件，与既有 SCN 种子一致）
BASE_EFFECTIVE = '2026-01-01'
REPLACE_EFFECTIVE = '2026-06-01'

ITEM_KIT = 'SCN-BOM-ITEM-KIT'
ITEM_SPINDLE = 'SCN-BOM-ITEM-SPINDLE'
ITEM_BEARING = 'SCN-BOM-ITEM-BEARING'
ITEM_BOLT = 'SCN-BOM-ITEM-BOLT'
ITEM_SEAL = 'SCN-BOM-ITEM-SEAL'
ITEM_PHANTOM = 'SCN-BOM-ITEM-KIT-PHANTOM'
ITEM_SHIM = 'SCN-BOM-ITEM-SHIM'
ITEM_BEARING_ALT = 'SCN-BOM-ITEM-BEARING-ALT'

_ITEMS: List[tuple] = [
    (ITEM_KIT, 'SCN 设备套件（装配父项）', 'goods'),
    (ITEM_SPINDLE, 'SCN 主轴', 'goods'),
    (ITEM_BEARING, 'SCN 轴承', 'goods'),
    (ITEM_BOLT, 'SCN 螺栓', 'goods'),
    (ITEM_SEAL, 'SCN 密封圈', 'goods'),
    (ITEM_PHANTOM, 'SCN 幻影套件', 'goods'),
    (ITEM_SHIM, 'SCN 垫片', 'goods'),
    (ITEM_BEARING_ALT, 'SCN 替代轴承', 'goods'),
]

_STRUCTURES: List[Dict[str, Any]] = [
    {
        'key': 'kit', 'item': ITEM_KIT, 'usage': 'production',
        'alternative_no': 1, 'revision': 'A', 'base_qty': 1,
        'valid_from': BASE_EFFECTIVE, 'valid_to': None,
        'description': 'SCN 设备装配 BOM 演示设计结构',
        'lines': [
            {'line_no': 10, 'component': ITEM_SPINDLE, 'qty_per': 1},
            {'line_no': 20, 'component': ITEM_BEARING, 'qty_per': 2},
            {'line_no': 30, 'component': ITEM_BOLT, 'qty_per': 4},
            {'line_no': 40, 'component': ITEM_SEAL, 'qty_per': 1,
             'optional_flag': 1, 'default_flag': 1},
            {'line_no': 50, 'component': ITEM_PHANTOM, 'qty_per': 1,
             'phantom_flag': 1},
        ],
    },
    {
        'key': 'phantom', 'item': ITEM_PHANTOM, 'usage': 'production',
        'alternative_no': 1, 'revision': 'A', 'base_qty': 1,
        'valid_from': BASE_EFFECTIVE, 'valid_to': None,
        'description': 'SCN 幻影套件子结构（穿透到叶子行）',
        'lines': [
            {'line_no': 1, 'component': ITEM_SHIM, 'qty_per': 1},
        ],
    },
]

# 预期基线当前行位置（含幻影叶子行 1、可选默认 40；可选非默认不存在）
EXPECTED_CURRENT_POSITIONS = ['1', '10', '20', '30', '40']

_CLEANUP_SQL = [
    ('equipment_bom_lines',
     "DELETE FROM equipment_bom_lines WHERE equipment_id IN "
     f"(SELECT id FROM equipment WHERE equipment_no = '{EQUIPMENT_NO}')"),
    ('equipment',
     f"DELETE FROM equipment WHERE equipment_no = '{EQUIPMENT_NO}'"),
    ('item_structure_lines',
     "DELETE FROM item_structure_lines WHERE structure_id IN "
     "(SELECT s.id FROM item_structures s JOIN items i ON i.id = s.item_id "
     f"WHERE i.code LIKE '{CODE_PREFIX}%')"),
    ('item_structures',
     "DELETE FROM item_structures WHERE item_id IN "
     f"(SELECT id FROM items WHERE code LIKE '{CODE_PREFIX}%')"),
    ('items',
     f"DELETE FROM items WHERE code LIKE '{CODE_PREFIX}%'"),
]


# ---------------------------------------------------------------- 基础工具
def ensure_schemas_registered() -> None:
    """写表前登记 YAML schema（table_name 白名单依赖它），并清缓存。"""
    from meta.core import table_name_validator
    from meta.core.yaml_loader import get_yaml_schema_dir, register_from_directory

    register_from_directory(get_yaml_schema_dir())
    table_name_validator.invalidate_cache()


def _one(ds, sql: str, params: Iterable[Any]) -> Optional[Dict[str, Any]]:
    rows = ds.query(sql, list(params))
    return rows[0] if rows else None


def _upsert(ds, table: str, key_sql: str, key_params: Iterable[Any],
            data: Dict[str, Any]) -> Any:
    existing = _one(ds, key_sql, key_params)
    if existing:
        changed = {k: v for k, v in data.items() if existing.get(k) != v}
        if changed:
            ds.update(table, existing['id'], changed)
        return existing['id']
    return ds.insert(table, data)


def _upsert_item(ds, code: str, name: str, item_type: str,
                 item_group_id: Any = 4) -> Any:
    data = {
        'code': code,
        'name': name,
        'item_type': item_type,
        'item_group_id': item_group_id,
        'base_uom': BASE_UOM,
        'structure_role': 'none',
        'config_match_policy': 'no',
        'config_materialize_policy': 'off',
        'status': 'active',
    }
    return _upsert(ds, 'items', 'SELECT id FROM items WHERE code = ?', [code], data)


def _item_id(ds, code: str) -> Any:
    row = _one(ds, 'SELECT id FROM items WHERE code = ?', [code])
    if not row:
        raise LookupError('物料不存在: {0}'.format(code))
    return row['id']


def _upsert_structure(ds, spec: Dict[str, Any]) -> Any:
    item_id = _item_id(ds, spec['item'])
    data = {
        'item_id': item_id,
        'usage': spec['usage'],
        'alternative_no': spec['alternative_no'],
        'revision': spec['revision'],
        'base_qty': spec['base_qty'],
        'base_uom_id': BASE_UOM,
        'status': 'active',
        'valid_from': spec['valid_from'],
        'valid_to': spec.get('valid_to'),
        'description': spec.get('description'),
    }
    sql = ('SELECT id FROM item_structures WHERE item_id = ? AND usage = ? '
           'AND alternative_no = ? AND revision = ?')
    return _upsert(ds, 'item_structures', sql,
                   [item_id, spec['usage'], spec['alternative_no'], spec['revision']],
                   data)


def _upsert_line(ds, structure_id: Any, line: Dict[str, Any]) -> Any:
    data = {
        'structure_id': structure_id,
        'line_no': line['line_no'],
        'component_item_id': _item_id(ds, line['component']),
        'qty_per': line.get('qty_per'),
        'fixed_qty': line.get('fixed_qty'),
        'scrap_rate': line.get('scrap_rate', 0),
        'optional_flag': line.get('optional_flag', 0),
        'default_flag': line.get('default_flag', 0),
        'default_qty': line.get('default_qty'),
        'valid_from': line.get('valid_from'),
        'valid_to': line.get('valid_to'),
        'phantom_flag': line.get('phantom_flag', 0),
        'substitute_group_code': line.get('substitute_group_code'),
        'included_in_base_price': line.get('included_in_base_price', 0),
        'note': line.get('note'),
    }
    sql = 'SELECT id FROM item_structure_lines WHERE structure_id = ? AND line_no = ?'
    return _upsert(ds, 'item_structure_lines', sql,
                   [structure_id, line['line_no']], data)


def _default_org_id(ds) -> Any:
    row = _one(ds, 'SELECT id FROM orgs ORDER BY id LIMIT 1', [])
    return row['id'] if row else 1


def _default_item_group_id(ds) -> Any:
    row = _one(ds, 'SELECT id FROM item_groups ORDER BY id LIMIT 1', [])
    return row['id'] if row else 4


def _upsert_equipment(ds, org_id: Any, item_id: Any) -> Any:
    data = {
        'equipment_no': EQUIPMENT_NO,
        'name': 'SCN 设备装配 BOM 演示设备',
        'asset_class': 'PRODUCTION',
        'item_id': item_id,
        'quantity': 1,
        'lifecycle_status': 'INSTALLED',
        'org_id': org_id,
        'source_type': 'MANUAL',
        'unit_cost': 0,
        'acquisition_cost': 0,
    }
    sql = 'SELECT id FROM equipment WHERE equipment_no = ?'
    return _upsert(ds, 'equipment', sql, [EQUIPMENT_NO], data)


# ---------------------------------------------------------------- 种子 / 清理
def seed_asset_bom_data(ds) -> Dict[str, Any]:
    """写入 S15 场景数据；幂等（重复执行不新增行）。"""
    ensure_schemas_registered()
    items = {}
    item_group_id = _default_item_group_id(ds)
    for code, name, item_type in _ITEMS:
        items[code] = _upsert_item(ds, code, name, item_type, item_group_id)
    structures = {}
    for spec in _STRUCTURES:
        structure_id = _upsert_structure(ds, spec)
        structures[spec['key']] = structure_id
        for line in spec['lines']:
            _upsert_line(ds, structure_id, line)
    org_id = _default_org_id(ds)
    equipment_id = _upsert_equipment(ds, org_id, items[ITEM_KIT])
    service = EquipmentBomService(ds)
    baseline = service.register_baseline(
        equipment_id,
        effective_at=BASE_EFFECTIVE,
        actor='scn-seed',
        deviations=[{
            'position_no': '20',
            'item_id': items[ITEM_BEARING_ALT],
            'deviation_reason': 'SCN-BOM 演示偏差：替代轴承',
        }])
    replacement = service.replace_component(
        equipment_id, '10', items[ITEM_SPINDLE],
        source='MANUAL',
        deviation_reason='SCN-BOM 演示换件：主轴更换',
        effective_at=REPLACE_EFFECTIVE,
        actor='scn-seed')
    ds.commit()
    return {
        'equipment_id': equipment_id,
        'structures': structures,
        'items': items,
        'baseline': baseline,
        'replacement': replacement,
    }


def cleanup_asset_bom_data(ds) -> Dict[str, int]:
    """按反向依赖顺序清理 SCN-BOM- 前缀数据（含设备与装配行）。"""
    ensure_schemas_registered()
    counts: Dict[str, int] = {}
    for table, sql in _CLEANUP_SQL:
        result = ds.execute(sql)
        rowcount = getattr(result, 'rowcount', None)
        counts[table] = -1 if rowcount is None or rowcount < 0 else rowcount
    ds.commit()
    return counts


def reset_asset_bom_data(ds) -> Dict[str, Any]:
    cleanup_asset_bom_data(ds)
    return seed_asset_bom_data(ds)


def verify_asset_bom_data(ds) -> bool:
    """自检 S15 演示数据（设备 / 基线 5 行 / MANUAL 偏差 / 换件历史）。"""
    ensure_schemas_registered()
    equipment = _one(
        ds, 'SELECT * FROM equipment WHERE equipment_no = ?', [EQUIPMENT_NO])
    if not equipment:
        print('[verify] FAIL 设备不存在: {0}'.format(EQUIPMENT_NO))
        return False
    rows = ds.query(
        'SELECT * FROM equipment_bom_lines WHERE equipment_id = ? '
        'ORDER BY position_no, valid_from, id', [equipment['id']]) or []
    current = [row for row in rows if row.get('valid_to') is None]
    positions = sorted(str(row.get('position_no')) for row in current)
    pos10 = [row for row in rows if str(row.get('position_no')) == '10']
    pos20 = [row for row in rows if str(row.get('position_no')) == '20']
    checks = [
        ('设备物料指向 SCN 结构父项',
         str(equipment.get('item_id')) == str(_item_id(ds, ITEM_KIT))),
        ('基线当前行位置 = 1/10/20/30/40',
         positions == EXPECTED_CURRENT_POSITIONS),
        ('换件历史：位置 10 旧行 REPLACED + 新行 ACTIVE',
         len(pos10) == 2
         and any(r.get('status') == 'REPLACED' and r.get('valid_to') == REPLACE_EFFECTIVE
                 for r in pos10)
         and any(r.get('status') == 'ACTIVE' and r.get('valid_to') is None
                 for r in pos10)),
        ('偏差行：位置 20 为 MANUAL + deviation_reason',
         len(pos20) == 1
         and pos20[0].get('source') == 'MANUAL'
         and bool(pos20[0].get('deviation_reason'))),
    ]
    ok = True
    for label, passed in checks:
        print('[verify] {0} {1}'.format('PASS' if passed else 'FAIL', label))
        ok = ok and passed
    print('[verify] equipment_id={0} rows={1} current={2}'.format(
        equipment['id'], len(rows), len(current)))
    return ok


def _main(argv: List[str]) -> int:
    project_root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(project_root))
    # ds.insert 生成 uid 依赖 INSTANCE_CODE（取自项目 .env，与 server 启动一致）
    try:
        from dotenv import load_dotenv
        load_dotenv(project_root / '.env')
    except Exception:  # noqa: BLE001 - 缺 dotenv 时按已注入的环境变量运行
        pass
    from meta.core.datasource import get_data_source  # noqa: E402
    from meta.tests.test_utils import get_meta_db_path  # noqa: E402

    ds = get_data_source('sqlite', database=str(get_meta_db_path()))
    action = argv[1] if len(argv) > 1 else ''
    if action == '--cleanup':
        counts = cleanup_asset_bom_data(ds)
        print('[cleanup]', counts)
        return 0
    if action == '--reset':
        seed = reset_asset_bom_data(ds)
        print('[reset] equipment_id={0} baseline={1} replacement={2}'.format(
            seed['equipment_id'], seed['baseline'].get('created'),
            seed['replacement'].get('new_line_id')))
        return 0
    if action == '--verify':
        return 0 if verify_asset_bom_data(ds) else 1
    seed = seed_asset_bom_data(ds)
    print('[seed] equipment_id={0} baseline_created={1} baseline_idempotent={2} '
          'replacement_new_line={3}'.format(
              seed['equipment_id'], seed['baseline'].get('created'),
              seed['baseline'].get('idempotent'),
              seed['replacement'].get('new_line_id')))
    return 0


if __name__ == '__main__':
    raise SystemExit(_main(sys.argv))
