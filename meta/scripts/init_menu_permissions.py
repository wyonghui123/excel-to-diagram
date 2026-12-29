# -*- coding: utf-8 -*-
"""
菜单权限表初始化脚本

创建 menu_permissions 表并插入系统菜单数据
每个菜单关联对应的业务对象（BO）

[H14.1] 单一事实源约定：
    yaml  meta/schemas/*.yaml  import_export: 段
        是导入导出权限的"业务能力声明" (ImportExportService 能否工作)
    menu menus.bo_bindings[*].include_actions
        是权限矩阵 UI 推导源 (_derive_bo_permission_groups 的 actions_map)
    步骤 6.5 自动从前者派生后者, 消除两层独立维护导致的漂移.
    人工显式声明 (yaml 未配但 menu 声明, 如 user_group 的 assign)
    通过反向 KEEP 保留, 不被本脚本删除.
"""

import sqlite3
import os
import json
import sys
import io
import glob
import hashlib
try:
    # 优先 C 实现（libyaml）：本脚本启动时会全量解析 213 个 schema yaml
    from meta.core import yaml_compat as yaml
except ImportError:  # 作为脚本直接运行（sys.path 无项目根）时回退
    import yaml
# yaml_compat 只导出 safe_load，没有 YAMLError；取不到时退化为 ValueError 兜底
_YAML_ERROR = getattr(yaml, 'YAMLError', ValueError)
if sys.stdout.encoding != 'utf-8':
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')

# [v434 2026-12-03] 菜单分层归位（L0–L5）：顶层仅 GROUPS 声明的分组，其余按 BO 所属层挂载。
#   只做控制台脚本直接执行时也能 import（脚本目录不在项目根时补 sys.path）。
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)
try:
    from meta.core.menu_layering import apply_layering as _apply_menu_layering
except ImportError:  # 打包/精简环境无 meta 包时不影响原有菜单同步
    _apply_menu_layering = None
if sys.stdout.encoding != 'utf-8':
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')


# 步骤 7.5 / 7.6 白名单：由 migration 创建/维护、本脚本未声明的菜单。
# 缺登记时每次 init 都会把它们当 stale 物理删除；而 schema_migrations 里
# 该迁移仍是 SUCCESS ⇒ 记录与副作用漂移（v225 库存库龄菜单就是这样消失的）。
MIGRATION_OWNED_MENUS = (
    'procurement',
    # [v624 2026-12-19] SCM 销售主数据 P1：供应商物料信息（migration 建行，防 7.5/7.6 清理）
    'supplier-item-info-list',
    # [v627 2026-12-20] 资产主数据 P1：设备维保合同 / 设备保修明细 / 资产类别管理（migration 建行）
    'warranty_contract-list',
    'warranty_coverage-list',
    'asset_category-list',
    'goods-receipt-management',
    'transfer-order-management',
    'transfer-shipment-management',
    'engineering-change',
    'inventory-aging-report',
    # [v407 2026-11-29] 供应商待开票台账（custom_page，权限码 supplier_uninvoiced:read）
    'supplier-uninvoiced-ledger',
    # [v413 2026-11-30] GR/IR 期间暂估（object_list，权限码 grir_accrual:read|generate|post|reverse）
    'grir-accrual',
    # [v415 2026-11-30] 设备集成层 P2（object_list）
    'automation-task',
    'device-signal-mapping',
    # [v432 2026-12-02] 返利域 W0（父菜单 + 五个 object_list 入口）
    'rebate',
    'rebate-contracts',
    'rebate-calendars',
    'rebate-accruals',
    'rebate-settlements',
    'rebate-settlement-runs',
    # [v433 2026-12-03] 返利三张报表（report 页型）
    'rebate-volume-report',
    'rebate-accrual-report',
    'rebate-settlement-report',
    # [v434 2026-12-03] 菜单分层归位：非 system_menus 声明的 11 个顶层分组
    'project-task-center',
    'inventory-transfer',
    'production-execution',
    'party-master',
    'material-bom',
    'location-warehouse-unit',
    'finance-resource-master',
    'pricing-center',
    'quality-management',
    # [v632 2026-12-20] 质量检验菜单（migration v632 建行，防 stale 清理）
    'quality-characteristics',
    'quality-inspection-plans',
    'quality-inspections',
    # [v644 2026-12-21] 设备校准主数据菜单（migration v644 建行，防 stale 清理）
    'quality-equipment-calibrations',
    'quality-equipment-calibration-specs',
    # [v648 2026-12-21] AQL 抽样方案主数据菜单（migration v648 建行，防 stale 清理）
    'quality-aql-sampling-plans',
    'org-permission',
    'platform-integration',
    # [v441 2026-12-03] 战略合同域 W0（父菜单 + 五个 object_list 入口）
    'contract-center',
    'strategic-contracts',
    'contract-templates',
    'contract-clauses',
    'contract-revisions',
    'contract-obligations',
    # [v501 2026-12-11] HCM 人事管理 / 考勤与假勤（2 个顶层分组 + 27 个入口）
    #   缺登记时步骤 7.6 会把 auto_generated=0 的行当 stale 物理删除
    'hr-core',
    'time-attendance',
    'hr-self-service',
    # 人事管理
    'hr-position-list',
    'hr-job-family-list',
    'hr-job-grade-list',
    'hr-background-check-list',
    'hr-health-exam-list',
    'hr-journey-task-list',
    'hr-probation-list',
    # 考勤与假勤
    'att-work-time-system-list',
    'att-group-list',
    'att-shift-pattern-list',
    'att-punch-rule-list',
    'att-absence-type-list',
    # [v622 2026-12-19] 请假原因 / 计件规则 / 计件记录（migration 建行，防 7.5/7.6 清理）
    'att-absence-reason-list',
    'att-piece-rate-rule-list',
    'att-piece-rate-record-list',
    # [v623 2026-12-19] P1：假期资格条件 / 时间录入码（migration 建行，防 7.5/7.6 清理）
    'att-absence-eligibility-profile-list',
    'att-time-entry-code-list',
    'att-absence-accrual-rule-list',
    'att-absence-plan-list',
    'att-schedule-list',
    'att-punch-record-list',
    'att-daily-result-list',
    'att-period-summary-list',
    'att-payroll-input-list',
    'att-makeup-request-list',
    'att-exception-appeal-list',
    'att-absence-request-list',
    'att-overtime-request-list',
    'att-absence-ledger-list',
    'att-comp-time-ledger-list',
    'att-overtime-record-list',
    # [v511 2026-12-11] 灰名单 5 个菜单由 v501 建行、v511 修复并上架；
    #   不登记时步骤 7.5 会删掉它们的 menu_permissions，菜单从此对角色不可见。
    'external_worker-list',
    'external_worker_invoice-list',
    'qualification_def-list',
    'qualification_holding-list',
    'person_skill-list',
    # [v546 2026-12-12] 福利工作台 + 参保独立菜单（配置对象 skip_auto_menu，无自动行）
    'benefit-workbench',
    'benefit-enrollment',
)


# [P0-5 2026-11-09] 声明同步逻辑版本：步骤 5/6/6.5 的同步语义一旦变更就 +1，
#   使库中旧哈希必然失配，强制下一次启动执行一次全量同步。
#   v2 (2026-11-16, S4): 集成模块三项菜单的展示字段改由 YAML `ui_view_config.menu` 提供。
_SYNC_DECLARATION_VERSION = 2


def _schemas_dir():
    """meta/schemas 目录（本脚本可脱离应用独立执行，故不依赖 meta 包定位）。"""
    return os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'schemas')


#: YAML `ui_view_config.menu` 键 → system_menus 字段
_YAML_MENU_FIELDS = (
    ('label', 'menu_name'),
    ('route', 'menu_path'),
    ('icon', 'icon'),
    ('color', 'color'),
    ('sort_order', 'sort_order'),
    ('parent', 'parent_menu'),
)


def _apply_yaml_menu_declarations(system_menus):
    """[S4 2026-11-16] 用 YAML 的 `ui_view_config.menu` 覆盖菜单展示字段。

    单一事实：label / route / icon / color / sort_order / parent 只写在 YAML；
    本脚本只保留权限码与页面结构（page_type / bo_bindings / required_permissions）。
    声明缺失即报错 —— 避免"YAML 改了、脚本还留旧值"的双源漂移。
    """
    by_code = {item.get('menu_code'): item for item in system_menus}
    applied = 0
    for yaml_path in sorted(glob.glob(os.path.join(_schemas_dir(), '*.yaml'))):
        try:
            with open(yaml_path, 'rb') as handle:
                raw_bytes = handle.read()
        except OSError as exc:
            print(f"[菜单声明] 跳过 {os.path.basename(yaml_path)}: {exc}")
            continue
        # 先做字节级粗筛：无 ui_view_config 的文件不必解析（213 个 schema 全解析太贵）
        if b'ui_view_config' not in raw_bytes:
            continue
        try:
            raw = yaml.safe_load(raw_bytes) or {}
        except _YAML_ERROR as exc:
            print(f"[菜单声明] 跳过 {os.path.basename(yaml_path)}: {exc}")
            continue
        menu = (raw.get('ui_view_config') or {}).get('menu') or {}
        code = menu.get('code')
        if not code:
            continue
        entry = by_code.get(code)
        if entry is None:
            raise ValueError(
                f"{os.path.basename(yaml_path)} 声明了菜单 {code}，"
                "但本脚本无对应条目（菜单展示不能只存在于 YAML）")
        for yaml_key, menu_key in _YAML_MENU_FIELDS:
            if menu.get(yaml_key) in (None, ''):
                raise ValueError(
                    f"菜单 {code} 缺少 ui_view_config.menu.{yaml_key}")
            entry[menu_key] = menu[yaml_key]
        applied += 1
    if applied:
        print(f"[菜单声明] 已由 YAML 覆盖 {applied} 项菜单展示字段")


def _ensure_guard_table(cursor):
    """创建声明哈希守卫表（幂等）"""
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS menu_sync_guard (
            guard_key TEXT PRIMARY KEY,
            guard_value TEXT NOT NULL,
            updated_at TEXT
        )
    """)


def _compute_declaration_hash(system_menus, schemas_dir):
    """计算菜单声明的 sha256（步骤 5/6/6.5 的输入指纹）

    覆盖范围：
      - 过滤后的 system_menus（含 DISABLED_PLATFORM_MODULES 的过滤结果）
      - meta/schemas/*.yaml 的原始字节（按文件名排序，避免依赖文件系统顺序）
      - _SYNC_DECLARATION_VERSION（同步逻辑变更时手动递增）

    只读 raw 字节、不做 yaml.safe_load —— 未变化时省掉 213 个文件的解析成本。
    """
    digest = hashlib.sha256()
    digest.update(('v%d' % _SYNC_DECLARATION_VERSION).encode('utf-8'))
    digest.update(json.dumps(system_menus, sort_keys=True, ensure_ascii=False).encode('utf-8'))
    for yaml_path in sorted(glob.glob(os.path.join(schemas_dir, '*.yaml'))):
        digest.update(os.path.basename(yaml_path).encode('utf-8'))
        try:
            with open(yaml_path, 'rb') as f:
                digest.update(f.read())
        except OSError:
            # 读不到的文件用固定标记占位；下次可读时哈希必然变化并触发全量同步
            digest.update(b'<unreadable>')
    return digest.hexdigest()


def init_menu_permissions(db_path):
    """初始化菜单权限表和 menus 导航表数据（元数据驱动）

    [V007.49-A] 增量更新模式（2026-07-12 修复）：
        修复原 "已有数据就跳过" 的问题。原逻辑会导致 BUG-V056 类的"代码已部署
        但 DB 数据未更新"的问题。改为：每次启动都执行 UPSERT 检测新增/变更
        的菜单权限声明、bo_bindings、required_permissions，并展开到角色。
    """
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) FROM menu_permissions")
    perm_count = cursor.fetchone()[0]
    cursor.execute("SELECT COUNT(*) FROM menus")
    menu_count = cursor.fetchone()[0]

    # ========== 步骤1：创建 menu_permissions 表（权限） ==========
    print("\n[步骤1] 创建 menu_permissions 表...")
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS menu_permissions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            menu_code VARCHAR(200) UNIQUE NOT NULL,
            menu_name VARCHAR(200) NOT NULL,
            menu_path VARCHAR(500) NOT NULL,
            required_permissions TEXT,
            required_any_permission INTEGER DEFAULT 0,
            parent_menu VARCHAR(200),
            icon VARCHAR(200),
            sort_order INTEGER DEFAULT 0,
            is_active INTEGER DEFAULT 1,
            data_permission_hint TEXT,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_menu_permission_code ON menu_permissions(menu_code)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_menu_permission_parent ON menu_permissions(parent_menu)")

    # 创建 role_menu_permissions 关联表（many-to-many: role <-> menu_permission）
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS permission_set_menu_permissions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            permission_set_id INTEGER NOT NULL,
            menu_code VARCHAR(200) NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(permission_set_id, menu_code)
        )
    """)
    # [2026-09-15 v089 Spec 19 M4 修复] role_menu_permissions → permission_set_menu_permissions
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_rmp_role ON permission_set_menu_permissions(permission_set_id)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_rmp_menu ON permission_set_menu_permissions(menu_code)")

    # ========== 步骤2：创建 menus 表（导航） ==========
    print("\n[步骤2] 创建 menus 导航表...")
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS menus (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            menu_code VARCHAR(200) UNIQUE NOT NULL,
            menu_name VARCHAR(200) NOT NULL,
            menu_path VARCHAR(500) NOT NULL DEFAULT '',
            page_type VARCHAR(200) DEFAULT 'object_list',
            object_types TEXT DEFAULT '[]',
            primary_object_type VARCHAR(200) DEFAULT '',
            page_config TEXT DEFAULT '{}',
            parent_menu VARCHAR(200) DEFAULT '',
            icon VARCHAR(200) DEFAULT '',
            color VARCHAR(200) DEFAULT '',
            description VARCHAR(500) DEFAULT '',
            sort_order INTEGER DEFAULT 0,
            is_active INTEGER DEFAULT 1,
            show_in_sidebar INTEGER DEFAULT 1,
            auto_generated INTEGER DEFAULT 0
        )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_menus_code ON menus(menu_code)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_menus_parent ON menus(parent_menu)")

    # 兼容旧表：补充 bo_bindings / required_permissions 列
    try:
        cursor.execute("ALTER TABLE menus ADD COLUMN bo_bindings TEXT DEFAULT '[]'")
    except Exception:
        pass
    try:
        cursor.execute("ALTER TABLE menus ADD COLUMN required_permissions TEXT DEFAULT '[]'")
    except Exception:
        pass

    print("  [OK] 两表创建完成")

    # ========== 步骤3：检查现有数据（[V007.49-A] 仅记录，不再跳过） ==========
    print("\n[步骤3] 检查现有数据...")
    cursor.execute("SELECT COUNT(*) FROM menu_permissions")
    perm_count = cursor.fetchone()[0]
    cursor.execute("SELECT COUNT(*) FROM menus")
    menus_count = cursor.fetchone()[0]

    if perm_count > 0:
        print(f"  [INFO] 已有 {perm_count} 条权限数据，将进行增量 UPSERT")

    if menus_count > 0:
        print(f"  [INFO] 已有 {menus_count} 条导航数据，将进行增量 UPSERT")

    # ========== 步骤4：系统菜单定义（元数据驱动） ==========
    print("\n[步骤4] 同步系统菜单数据...")

    system_menus = [
        {
            'menu_code': 'dashboard',
            'menu_name': '仪表盘',
            'menu_path': '/dashboard',
            'icon': 'Home',
            'color': '#3b82f6',
            'sort_order': 0,
            'page_type': 'dashboard',
            'primary_object_type': '',
            'object_types': json.dumps([]),
            'required_permissions': json.dumps([]),
            'data_permission_hint': None
        },
        {
            'menu_code': 'arch-data',
            'menu_name': '架构数据管理',
            'menu_path': '/data',
            'icon': 'FolderOpened',
            'color': '#10b981',
            'sort_order': 20,
            'page_type': 'multi_object_hub',
            'primary_object_type': 'domain',
            'object_types': json.dumps(['domain', 'sub_domain', 'service_module', 'relationship', 'audit_log']),
            'bo_bindings': json.dumps([
                {'bo_id': 'domain', 'role': 'primary', 'include_actions': ['create', 'read', 'update', 'delete', 'list', 'export', 'import']},
                # [H14.1] 同步 yaml import_export: sub_domain / service_module / business_object 支持导入导出
                {'bo_id': 'sub_domain', 'role': 'primary', 'include_actions': ['create', 'read', 'update', 'delete', 'list', 'export', 'import']},
                {'bo_id': 'service_module', 'role': 'primary', 'include_actions': ['create', 'read', 'update', 'delete', 'list', 'export', 'import']},
                {'bo_id': 'business_object', 'role': 'primary', 'include_actions': ['create', 'read', 'update', 'delete', 'list', 'export', 'import']},
                # [FIX BUG-V056 2026-07-12] relationship 补全 create/update/delete
                # 之前只有 read/export/import, 导致: 1) 用户无法在角色详情页勾选关系的编辑/管理权限
                # 2) 关系编辑权限不出现在 JWT permissions 中, 创建/更新关系被拒
                # relationship 不再是纯派生对象, 用户需要手动创建/编辑/删除关系
                {'bo_id': 'relationship', 'role': 'derived', 'include_actions': ['create', 'read', 'update', 'delete', 'list', 'export', 'import']},
                # [NEW] BMRD-2026-06-14 审计日志自动带入
                # domain 详情页"操作日志" tab 需要 read 权限, 紧化 v1 endpoint 后
                # (v1 现在也校验 audit_log:read) 必须显式 grant 才能看到
                # [H14.1] audit_log yaml import_enabled=false, 只保留 export
                {'bo_id': 'audit_log', 'role': 'derived', 'include_actions': ['read', 'export']},
            ]),
            'required_permissions': json.dumps([
                # [FIX 2026-07-10] BUG-V051: 补全所有架构对象的导入导出权限
                # 之前 required_permissions 只配了部分 export/import (e.g. domain:export/import),
                # 漏了 sub_domain:import, service_module:import, business_object:import/export,
                # relationship:import, audit_log:export
                # 导致: 1) 用户勾选这些权限保存没效果 (DB 不存在)  2) 详细权限列表显示不到
                # [FIX-2 2026-07-10] 移除 batch_import (与 import 重复, 委托给统一 export-import 端点)
                'domain:create', 'domain:read', 'domain:update', 'domain:delete', 'domain:export', 'domain:import',
                'sub_domain:create', 'sub_domain:read', 'sub_domain:update', 'sub_domain:delete',
                'sub_domain:export', 'sub_domain:import',
                'service_module:create', 'service_module:read', 'service_module:update', 'service_module:delete',
                'service_module:export', 'service_module:import',
                'business_object:create', 'business_object:read', 'business_object:update', 'business_object:delete',
                'business_object:export', 'business_object:import',
                # [FIX BUG-V056 2026-07-12] 关系对象补全 create/update/delete
                'relationship:create', 'relationship:read', 'relationship:update', 'relationship:delete',
                'relationship:export', 'relationship:import',
                # 🆕 审计日志 (derived) 的最低权限 (操作日志 tab 必需)
                'audit_log:read', 'audit_log:export',
            ]),
            'data_permission_hint': json.dumps({
                'resource_types': ['domain', 'sub_domain', 'relationship', 'audit_log'],
                'message': '建议分配领域/子域/关系/审计日志数据权限 (关系和审计随架构数据自动带入)'
            })
        },
        {
            'menu_code': 'product-management',
            'menu_name': '产品版本管理',
            'menu_path': '/product-management',
            'icon': 'Box',
            'color': '#06b6d4',
            'sort_order': 40,
            'page_type': 'object_list',
            'primary_object_type': 'product',
            'object_types': json.dumps(['product']),
            'bo_bindings': json.dumps([
                # [H14.1] 同步 yaml import_export: product / version 支持导入导出
                {'bo_id': 'product', 'role': 'primary', 'include_actions': ['create', 'read', 'update', 'delete', 'list', 'export', 'import']},
                {'bo_id': 'version', 'role': 'primary', 'include_actions': ['create', 'read', 'update', 'delete', 'list', 'export', 'import']},
            ]),
            'required_permissions': json.dumps([
                # [FIX 2026-07-10] BUG-V051: 补全 product/version 的 import/export/set_current/compare
                'product:create', 'product:read', 'product:update', 'product:delete',
                'product:import', 'product:export',
                'version:create', 'version:read', 'version:update', 'version:delete',
                'version:import', 'version:export',
                'version:set_current', 'version:compare',
            ]),
            'data_permission_hint': json.dumps({
                'resource_types': ['product'],
                'message': '建议分配产品数据权限'
            })
        },
        {
            'menu_code': 'system',
            'menu_name': '系统管理',
            'menu_path': '',
            'icon': 'Setting',
            'color': '#6b7280',
            'sort_order': 50,
            'page_type': 'custom_page',
            'primary_object_type': '',
            'object_types': json.dumps([]),
            'required_permissions': json.dumps([]),
            'data_permission_hint': None
        },
        {
            # [FIX 2026-09-01 v2] 父菜单 user-permission 作为分组容器 (multi_object_hub, page_type='multi_object_hub',
            #   show_in_sidebar=1 但不带 menu_path), 3 个子菜单 (用户/权限集/组织管理) 作为独立 landing 卡片.
            #   leaf_menus 算法:
            #     - 顶层 multi_object_hub 有 children → 被 parent_codes 排除 (不出现在 landing 卡片)
            #     - 但其 children 在第 376-403 行的 child_rows SQL 中按 visible parent_menu 附加到 flat
            #     - children 是 object_list → 进入 leaf_menus 显示为 3 张独立卡片
            #   侧边栏: user-permission 作为父节点, 3 个 child 嵌套渲染 (见 AppRootLayout.vue apiNavigationItems)
            'menu_code': 'user-permission',
            'menu_name': '用户与权限管理',
            'menu_path': '',  # 父容器无 path, 不可点击直达, 仅作分组
            'icon': 'User',
            'color': '#ef4444',
            'sort_order': 50,
            'parent_menu': '',
            'page_type': 'multi_object_hub',
            'primary_object_type': '',
            'object_types': json.dumps([]),
            'bo_bindings': json.dumps([]),
            'required_permissions': json.dumps([]),  # 父容器无权限要求, 由子菜单控制
            'data_permission_hint': None
        },
        {
            # 子菜单: 用户管理 - page_type=object_list, parent_menu=user-permission
            'menu_code': 'user-management',
            'menu_name': '用户',
            'menu_path': '/user-management',
            'icon': 'User',
            'color': '#ef4444',
            'sort_order': 51,
            'parent_menu': 'user-permission',
            'page_type': 'object_list',
            'primary_object_type': 'user',
            # [Plan D 2026-08-29 Spec16] role → permission_set, user_group → org
            'object_types': json.dumps(['user']),
            'bo_bindings': json.dumps([
                # user 支持导入导出
                {'bo_id': 'user', 'role': 'primary', 'include_actions': ['create', 'read', 'update', 'delete', 'list', 'export', 'import']},
            ]),
            'required_permissions': json.dumps([
                'user:create', 'user:read', 'user:update', 'user:delete',
            ]),
            'data_permission_hint': json.dumps({
                'resource_types': ['user'],
                'message': '需要用户管理相关权限'
            })
        },
        {
            # 子菜单: 权限集管理
            'menu_code': 'permission-set-management',
            'menu_name': '权限集',
            'menu_path': '/permission-set-management',
            'icon': 'Key',
            'color': '#f97316',
            'sort_order': 52,
            'parent_menu': 'user-permission',
            'page_type': 'object_list',
            'primary_object_type': 'permission_set',
            'object_types': json.dumps(['permission_set']),
            'bo_bindings': json.dumps([
                # permission_set 支持导入导出
                {'bo_id': 'permission_set', 'role': 'primary', 'include_actions': ['create', 'read', 'update', 'delete', 'list', 'export', 'import']},
            ]),
            'required_permissions': json.dumps([
                'permission_set:create', 'permission_set:read', 'permission_set:update', 'permission_set:delete',
            ]),
            'data_permission_hint': json.dumps({
                'resource_types': ['permission_set'],
                'message': '需要权限集管理相关权限'
            })
        },
        {
            'menu_code': 'business-config',
            'menu_name': '业务配置',
            'menu_path': '/business-config',
            'icon': 'Tools',
            'color': '#8b5cf6',
            'sort_order': 52,
            'parent_menu': 'system',
            'page_type': 'multi_object_hub',
            'primary_object_type': 'enum_type',
            'object_types': json.dumps(['enum_type']),
            'bo_bindings': json.dumps([
                # [H14.1] 同步 yaml import_export: enum_type 仅 export_enabled=true (import_enabled=false)
                {'bo_id': 'enum_type', 'role': 'primary', 'include_actions': ['create', 'read', 'update', 'delete', 'list', 'export']},
            ]),
            'required_permissions': json.dumps([
                'enum_type:create', 'enum_type:read', 'enum_type:update', 'enum_type:delete',
            ]),
            'data_permission_hint': json.dumps({
                'resource_types': ['service_module'],
                'message': '建议分配服务模块数据权限'
            }),
        },
        {
            'menu_code': 'audit-log',
            'menu_name': '日志管理',
            'menu_path': '/system-admin',
            'icon': 'List',
            'color': '#64748b',
            'sort_order': 53,
            'parent_menu': 'system',
            'page_type': 'object_list',
            'primary_object_type': 'audit_log',
            'object_types': json.dumps(['audit_log']),
            'bo_bindings': json.dumps([
                # [H14.1] 同步 yaml import_export: audit_log 仅 export_enabled=true (import_enabled=false)
                {'bo_id': 'audit_log', 'role': 'primary', 'include_actions': ['read', 'export']},
            ]),
            # [FIX 2026-06-14] 菜单 "日志管理" 限定 super-admin only.
            #   any(p in user_perms for p in required) 语义下, 普通权限 (如 audit_log:read) 会让所有业务用户都能看见.
            #   详情 tab 的操作日志 (audit_log:read) 跟菜单的日志管理 (admin only) 是两个独立维度.
            #   '*' 表示 "super-admin" (admin 角色自带, 普通用户没有).
            'required_permissions': json.dumps([
                '*',
            ]),
            'data_permission_hint': json.dumps({
                'resource_types': ['audit_log'],
                'message': '建议分配审计日志查看权限'
            })
        },
        {
            # [规则收敛 v1.6 2026-11-07] 规则中心 —— 全部可配置规则目录 + 试算入口。
            #   page_type=rule_center: 页面结构由 meta/schemas/rule_center_view.yaml 驱动,
            #   dynamicRoutes.js 自动注册 RuleCenterPage, 无需静态路由。
            'menu_code': 'rule-center',
            'menu_name': '规则中心',
            'menu_path': '/system/rule-center',
            'icon': 'SetUp',
            'color': '#0ea5e9',
            'sort_order': 55,
            'parent_menu': 'system',
            'page_type': 'rule_center',
            'primary_object_type': '',
            'object_types': json.dumps([]),
            'bo_bindings': json.dumps([]),
            'required_permissions': json.dumps(['rule_center:read']),
            'data_permission_hint': None
        },
        {
            # [C6 2026-10-14] 平台运维作业 —— 进程内调度器状态 + 手动触发页。
            #   形态照抄 business-config / audit-log 等同父菜单(system)条目:
            #     - page_type=custom_page ⇒ 无自动菜单, 由静态路由
            #       /system/platform-ops-jobs 渲染 PlatformOpsJobs.vue
            #     - 无 BO 绑定, object_types / bo_bindings 均空
            #   required_permissions=["*"] : 平台运维 (调度器状态 / 手动触发) 属管理员
            #   职责, 仅超级权限可见 —— 与 audit-log 同口径, 亦与前端路由
            #   meta.requiresAdmin 一致。**不可为空**: get_visible_menu_tree 的
            #   _prune_empty_groups 把"custom_page + 无 children + 无权限门槛"当空分组
            #   裁掉(见 menu_permission_api.py); 设了权限门槛才会被识别为"真页面叶子"保留。
            #   sort_order=56: 排在系统管理组 audit-log(53) 之后
            #   （与设计文档 spec-task-scheduler.md §13.1 的序号一致）。
            'menu_code': 'platform-ops-jobs',
            'menu_name': '平台运维作业',
            'menu_path': '/system/platform-ops-jobs',
            'icon': 'Monitor',
            'color': '#64748b',
            'sort_order': 56,
            'parent_menu': 'system',
            'page_type': 'custom_page',
            'primary_object_type': '',
            'object_types': json.dumps([]),
            'bo_bindings': json.dumps([]),
            'required_permissions': json.dumps(['*']),
            'data_permission_hint': None
        },
        {
            # [集成模块 M5 2026-11-16] 配置面：连接定义 + 连通性测试。
            #   page_type=custom_page ⇒ 无自动菜单, 由静态路由
            #   /system/integration-connections 渲染 IntegrationConnections.vue。
            #   形态与 platform-ops-jobs 同口径: 无 BO 绑定, 权限门槛 ['*']（集成
            #   连接的 secret_ref / 端点属管理员职责）, 与前端 meta.requiresAdmin 一致。
            #   [S4] label/route/icon/color/sort/parent 不写在此处 —— 唯一真源是
            #   integration_connection.yaml 的 ui_view_config.menu（_apply_yaml_menu_declarations）。
            'menu_code': 'integration-connections',
            'page_type': 'custom_page',
            'primary_object_type': '',
            'object_types': json.dumps([]),
            'bo_bindings': json.dumps([]),
            'required_permissions': json.dumps(['*']),
            'data_permission_hint': None
        },
        {
            # [集成模块 M5 2026-11-16] 运行面：in/out messages 投递事实 + 单条重试。
            #   数据源是 notification_deliveries（既有投递事实表），不新建收件箱。
            #   [S4] 展示字段见 notification_delivery.yaml 的 ui_view_config.menu。
            'menu_code': 'integration-deliveries',
            'page_type': 'custom_page',
            'primary_object_type': '',
            'object_types': json.dumps([]),
            'bo_bindings': json.dumps([]),
            'required_permissions': json.dumps(['*']),
            'data_permission_hint': None
        },
        {
            # [集成模块 M5 2026-11-16] 交付面：导入批次聚合 + 行级错误 + 错误报告下载。
            #   批次身份由 import_staging_rows 反向聚合（无批次表）。
            #   [S4] 展示字段见 import_staging_rows.yaml 的 ui_view_config.menu。
            'menu_code': 'integration-imports',
            'page_type': 'custom_page',
            'primary_object_type': '',
            'object_types': json.dumps([]),
            'bo_bindings': json.dumps([]),
            'required_permissions': json.dumps(['*']),
            'data_permission_hint': None
        },
        {
            # [S8-P0 2026-11-22] 入站暂存：策略 action=hold 暂存的原始报文，
            #   行内动作 = 重放 / 丢弃（仅 holding 可点）。
            #   形态同上：无 BO 绑定，权限门槛 ['*']；展示字段见
            #   collab_inbound_hold.yaml 的 ui_view_config.menu。
            'menu_code': 'integration-collab-holds',
            'page_type': 'custom_page',
            'primary_object_type': '',
            'object_types': json.dumps([]),
            'bo_bindings': json.dumps([]),
            'required_permissions': json.dumps(['*']),
            'data_permission_hint': None
        },
        {
            # [MOMP 通用化 2026-08-30] 组织管理页（org 单类型 MOMP）
            #   - menu_path=/org-management 对应前端路由 name=org-management
            #   - [FIX 2026-09-01 v2] 改为 user-permission 父菜单下的子菜单 (parent_menu='user-permission'),
            #     与 user-management / permission-set-management 并列作为独立 landing 卡片.
            #   - [模型驱动 2026-10-24] page_type 由 object_list 改为 multi_object_hub:
            #     页面形态（左树 + 单 tab）取自 org.yaml 的 ui_view_config.hub，
            #     与 location-list 同型 ⇒ 前端不需要按菜单码硬编码组件。
            #   - [Plan D 2026-08-29 Spec16] user_group → org
            'menu_code': 'org-management',
            'menu_name': '组织管理',
            'menu_path': '/org-management',
            'icon': 'OfficeBuilding',
            'color': '#0ea5e9',
            'sort_order': 53,
            'parent_menu': 'user-permission',
            'page_type': 'multi_object_hub',
            'primary_object_type': 'org',
            'object_types': json.dumps(['org']),
            # [权限码收敛 2026-10-24] 原声明用单段式 org:create/read/update/delete/list/import/export,
            #   其中 delete/list/import/export 在 permissions 表**并不存在**(真实码是双段式
            #   org:org_*)。同 v099–v104 对 location/region/calendar/uom 的处理: 收敛为真实存在的
            #   5 条, 去掉 import/export 的动作绑定 —— 否则角色配置界面出现永远授不了的"假权限"。
            'bo_bindings': json.dumps([
                {'bo_id': 'org', 'role': 'primary', 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'org:create', 'org:read', 'org:update',
                'org:delete', 'org:read',
            ]),
            'data_permission_hint': json.dumps({
                'resource_types': ['org'],
                'message': '建议分配组织数据权限'
            })
        },
        {
            # [MD-MENU 2026-10-11] 往来单位（party）—— 用户拍板开独立菜单
            #   背景: party.yaml 声明 ui_view_config.skip_auto_menu: true, 无自动菜单。
            #         但它是客户/供应商档案的**上游主数据**: customer_account.relation_id
            #         → party_relations.party2_id → parties.id。yaml 里不写菜单 ⇒ 用户在前端
            #         点不到 party, 而客户档案的「关联客户关系」value_help 恰好指向
            #         party_relation, 形成「选不出来的必填外键」。
            #   口径与 customer_account / vendor_account 一致: yaml 的 skip_auto_menu
            #   保持不变 (那是"不要自动生成"的声明, 不等于"不许有菜单"), 菜单在此手工声明。
            #   sort_order=59/60: 排在 customer_account(61) / vendor_account(62) 之前,
            #   符合「先主体后档案」的阅读顺序; 后续 v091 的自动菜单从 63 接续, 不冲突。
            #
            #   [MOMP 升级 2026-10-11] 由 object_list 升级为 multi_object_hub 单页 hub,
            #   形态照物料管理页 (material-management): 左树 = 往来单位组 (party_group),
            #   右表 = 往来单位 / 往来单位组 两个 tab。
            #     动机: party 不直挂 group, 分组关系在关系层 (party_relations.group_id
            #     → party2_id), 查某组伙伴的主路径收敛成"左树选组 → 右表看该组伙伴"
            #     (形态取自 party.yaml 的 ui_view_config.hub，伙伴 tab 用 bridge 声明两段桥接)。
            #     往来单位组 tab 是 party_group 的维护入口; v093 下架了 party_group-list
            #     独立菜单 (同 v092 对 item_group 的处理)。
            #   GenericTabContainer 对该单页 hub 统一渲染 MultiObjectHubPage。
            #
            #   [三 tab 2026-10-17] 收入 party_relation 为第三 tab, 并下架其独立菜单
            #   (party-relation-management, 见下方 deprecated_codes):
            #     动机: 关系是连接两个 party 的边, 不是与 party 并列的主数据实体。
            #     侧边栏仅两级 (AppSideNav 的 nav-children 不递归) + get_visible_menu_tree
            #     的 child_rows 只捞一层 (sid=0 挂 sid=0 不会被捞), 故"挂在 party-management
            #     之下"在导航层无法呈现 ⇒ 落点取本页 tab。
            #     object_types 里登记 party_relation, 使 object_type_route_map['party_relation']
            #     = '/party' (FK 链接 FkLinkField 仍可跳转)。
            #     required_permissions 同步补 party_relation 5 条: 前端路由守卫用 every 判定,
            #     漏声明会连 /party 一起拦下 (同 material-management 的 item_group 口径)。
            'menu_code': 'party-management',
            'menu_name': '业务伙伴',
            'menu_path': '/party',
            'icon': 'User',
            'color': '#0ea5e9',
            'sort_order': 59,
            'parent_menu': 'master-data',
            'page_type': 'multi_object_hub',
            'primary_object_type': 'party',
            'object_types': json.dumps(['party', 'party_group', 'party_relation']),
            'bo_bindings': json.dumps([
                {'bo_id': 'party', 'role': 'primary',
                 'include_actions': ['create', 'update', 'delete']},
                {'bo_id': 'party_group', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
                {'bo_id': 'party_relation', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                # [注意] party 只有 create/update/delete 三个动作 (party.yaml:31 actions),
                #   permissions 表里不存在 party_read / party_list。照 CRUD 惯例补齐
                #   会让菜单因权限码不存在而永不可见, 故只声明实际存在的三个。
                'party:create',
                'party:update',
                'party:delete',
                # 往来单位组 tab 需独立维护入口 (v093 下架 party_group-list 菜单),
                # 权限一并声明 (5 条权限码已存在 permissions 表, 见 party_group.yaml actions)。
                'party_group:create',
                'party_group:read',
                'party_group:update',
                'party_group:delete',
                'party_group:read',
                # 往来单位关系 tab (v 三 tab 2026-10-17 下架 party-relation-management 菜单),
                # 权限随迁至此 (5 条权限码见 party_relation.yaml actions)。
                'party_relation:create',
                'party_relation:read',
                'party_relation:update',
                'party_relation:delete',
                'party_relation:read',
            ]),
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['party', 'party_group', 'party_relation'],
                'message': '建议分配业务伙伴 / 业务伙伴组 / 业务伙伴关系数据权限'
            })
        },
        {
            # [MD-MENU 2026-10-11] 主数据父菜单（分组容器）
            #   背景: 11 个主数据对象的自动菜单 (item-list / uom-list / location-list 等)
            #   此前 parent_menu='' 且 show_in_sidebar=0, 既不在侧边栏、也没挂任何父节点
            #   => get_visible_menu_tree 捞不到, 导航树上完全不可达.
            #   形态照抄 user-permission: page_type=multi_object_hub + menu_path=''
            #     - menu_path='' ⇒ leaf_menus 的 `if not m.get('menu_path'): continue` 跳过,
            #       不进 landing 卡片区 (与 user-permission 一致)
            #     - multi_object_hub ⇒ 有 children 时不被 _prune_empty_groups 裁掉;
            #       同时 dynamicRoutes 会注册 /master-data → GenericTabContainer
            #       (group='master-data'), 按 children 渲染 tab (聚合页, 与用户权限组同构)
            #   required_permissions=[] : 父容器不设权限门槛, 由各子菜单自行控制 (同 user-permission)
            #   [已知局限] (既存缺陷, 非本次引入): get_visible_menu_tree 对 show_in_sidebar=0
            #      的子菜单 (L383-409 child_rows) 不做权限过滤, 只按 parent_menu 挂载.
            #      故主数据子菜单对所有能看见父节点的用户可见; 点击后由前端路由守卫
            #      (requiredPermissions) 与 API 层权限拦截, 不泄露数据.
            'menu_code': 'master-data',
            'menu_name': '主数据',
            'menu_path': '',
            'icon': 'Goods',
            'color': '#0ea5e9',
            'sort_order': 45,
            'parent_menu': '',
            'page_type': 'multi_object_hub',
            'primary_object_type': '',
            'object_types': json.dumps([]),
            'bo_bindings': json.dumps([]),
            'required_permissions': json.dumps([]),
            'data_permission_hint': None
        },
        {
            # [MD-MENU 2026-10-11] 物料管理 —— 左树(物料组) + 右表(物料) 的 MOMP 聚合页
            #   动机: 物料组原先是独立菜单 item-group-list, 用户想按组找物料时只能
            #   点物料组菜单 → 记住组 id → 回物料菜单 → 手工填筛选条件。
            #   物料组是物料的天然分类维度 (items.item_group_id 直 FK), 把「组」从并列
            #   菜单升格为左侧导航树, 查物料的主路径收敛成"左树定位 → 右表看该组物料"。
            #   page_type=multi_object_hub + menu_path='/material-management':
            #     dynamicRoutes 按 multi_object_hub 注册, GenericTabContainer 对带
            #     primary_object_type 的单页 hub 统一渲染 MultiObjectHubPage,
            #     后者读 items.yaml 的 ui_view_config.hub 构建「左树 + tab」
            #     (页面形态不再以 Vue 壳表达)。
            #   object_types=['item_group','item'] : 右表物料 / 物料组 两个 tab,
            #     默认激活物料; 物料组同时作左树 (查物料的主路径 = 左树定位 → 右表看该组物料)。
            #   sort_order=64 : 占用原物料的位置 (item-list 原 so=64), 物料组菜单下架后
            #     该序号空出, 物料组的入口即本页左树。
            'menu_code': 'material-management',
            'menu_name': '物料管理',
            'menu_path': '/material-management',
            'icon': 'Box',
            'color': '#0ea5e9',
            'sort_order': 64,
            'parent_menu': 'master-data',
            'page_type': 'multi_object_hub',
            'primary_object_type': 'item',
            'object_types': json.dumps(['item', 'item_group']),
            'bo_bindings': json.dumps([
                {'bo_id': 'item', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
                {'bo_id': 'item_group', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'item:create',
                'item:read',
                'item:update',
                'item:delete',
                'item:read',
                # 物料组 tab 需要独立维护入口 (v092 下架了 item-group-list 独立菜单),
                # 故权限一并声明; 少这 5 条会导致物料组 tab 被路由守卫拦下。
                'item_group:create',
                'item_group:read',
                'item_group:update',
                'item_group:delete',
                'item_group:read',
            ]),
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['item', 'item_group'],
                'message': '建议分配物料与物料组数据权限'
            })
        },
        {
            # [LOC-MENU 2026-10-23] 位置管理 —— 由自动生成菜单升级为「左树 + 列表」的 MOMP 页
            #   背景: location-list 原先是 menu_auto_generator 自动生成的 object_list 菜单
            #   (auto_generated=1, 无左树), 与组织管理 / 物料管理形态不一致。location 本身
            #   就是统一自引用树 (site → warehouse → zone → bin), 完全具备左树条件。
            #   page_type=multi_object_hub + menu_path 保持 '/location':
            #     - dynamicRoutes 按 multi_object_hub 注册 /location → GenericTabContainer
            #     - GenericTabContainer 对带 primary_object_type 的单页 hub 统一渲染
            #       MultiObjectHubPage, 形态取自 location.yaml 的 ui_view_config.hub
            #       (左树 = 位置树, 右表 = 位置列表)
            #     - 路径不变 ⇒ object_type_route_map['location'] 仍为 '/location',
            #       FK 链接 (FkLinkField) 落点不受影响, 存量书签也不失效
            #   primary_object_type/object_types 仍为 location (单类型页, 同 org-management)。
            #   本页为手工声明 (auto_generated=0): 一旦入库, 生成器的 INSERT OR IGNORE
            #   不会覆盖它; 存量行由迁移 v099 改写 (生成器只插不改, init 的 UPSERT 会改)。
            'menu_code': 'location-list',
            'menu_name': '位置管理',
            'menu_path': '/location',
            'icon': 'Box',
            'color': '#0ea5e9',
            'sort_order': 67,
            'parent_menu': 'master-data',
            'page_type': 'multi_object_hub',
            'primary_object_type': 'location',
            'object_types': json.dumps(['location']),
            'bo_bindings': json.dumps([
                {'bo_id': 'location', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                # 只声明 permissions 表里真实存在的 5 条 (双段式 {bo}:{bo}_{action})。
                # 自动生成的老行里带 location:import / location:export, 但这两个权限码
                # 在 permissions 表并不存在 ⇒ 前端路由守卫 (every 判定) 会因缺失码
                # 把整页拦下。故此处按实际存在的权限码收敛。
                'location:create',
                'location:read',
                'location:update',
                'location:delete',
                'location:read',
            ]),
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['location'],
                'message': '建议分配位置数据权限'
            })
        },
        {
            # [供应商分类与品类 P0 2026-12-05] 采购品类树（独立主数据）。
            #   品类与物料组分离，只通过 item_groups.supplier_category_id 建立映射。
            'menu_code': 'supplier-categories',
            'menu_name': '采购品类',
            'menu_path': '/supplier-categories',
            'icon': 'Grid',
            'color': '#0ea5e9',
            'sort_order': 70,
            'parent_menu': 'master-data',
            'page_type': 'object_list',
            'primary_object_type': 'supplier_category',
            'object_types': json.dumps(['supplier_category']),
            'bo_bindings': json.dumps([
                {'bo_id': 'supplier_category', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list',
                                     'activate', 'deactivate', 'export']},
            ]),
            'required_permissions': json.dumps([
                'supplier_category:create',
                'supplier_category:read',
                'supplier_category:update',
                'supplier_category:delete',
                'supplier_category:activate',
                'supplier_category:deactivate',
            ]),
            'show_in_sidebar': 1,
        },
        {
            # [A15 2026-11-25] 仓储作业 —— 作业层域分组（波次 / 异常）。
            #   顶层分组容器统一 multi_object_hub（同 sales / master-data 口径），
            #   父容器不设权限门槛，子菜单各自声明 required_permissions。
            #   说明: wave / task_exception 本可由 MenuAutoGenerator 生成顶层菜单，
            #   这里手工声明以挂到统一父分组下（auto_generated=0，生成器不覆盖）；
            #   task 看板因 task.yaml skip_generic_api 需独立前端页，暂不在本批声明。
            'menu_code': 'warehouse-execution',
            'menu_name': '仓储作业',
            'menu_path': '',
            'icon': 'Position',
            'color': '#10b981',
            'sort_order': 68,
            'parent_menu': '',
            'page_type': 'multi_object_hub',
            'primary_object_type': '',
            'object_types': json.dumps([]),
            'bo_bindings': json.dumps([]),
            'required_permissions': json.dumps([]),
            'description': '仓储作业域：波次、作业异常处置',
            'show_in_sidebar': 1,
            'data_permission_hint': json.dumps({})
        },
        {
            'menu_code': 'wave-list',
            'menu_name': '波次管理',
            'menu_path': '/wave',
            'icon': 'List',
            'color': '#10b981',
            'sort_order': 1,
            'parent_menu': 'warehouse-execution',
            'page_type': 'object_list',
            'primary_object_type': 'wave',
            'object_types': json.dumps(['wave']),
            'bo_bindings': json.dumps([
                {'bo_id': 'wave', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'wave:create',
                'wave:read',
                'wave:update',
                'wave:delete',
            ]),
            'description': '波次：按批次归集需求行并驱动分配 / 释放',
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['wave'],
                'message': '建议分配波次数据权限'
            })
        },
        {
            # task_exception 权限码取自 task_exception.yaml authorization.permissions
            #   （read/update/resolve），含 delete 会过严导致只读角色看不到菜单。
            'menu_code': 'task_exception-list',
            'menu_name': '作业异常',
            'menu_path': '/task-exception',
            'icon': 'Warning',
            'color': '#f59e0b',
            'sort_order': 2,
            'parent_menu': 'warehouse-execution',
            'page_type': 'object_list',
            'primary_object_type': 'task_exception',
            'object_types': json.dumps(['task_exception']),
            'bo_bindings': json.dumps([
                {'bo_id': 'task_exception', 'role': 'primary',
                 'include_actions': ['read', 'update', 'list']},
            ]),
            'required_permissions': json.dumps([
                'task_exception:read',
                'task_exception:update',
                'task_exception:resolve',
            ]),
            'description': '作业异常：短拣 / 破损 / 错料 / 空位 / 数量不符 / 容器不符处置',
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['task_exception'],
                'message': '建议分派作业异常数据权限'
            })
        },
        {
            # [A15 2026-11-26] 作业任务看板 —— task.yaml skip_generic_api 的独立前端页。
            #   page_type=custom_page（非元模型 object_list）；权限门禁走 task:read，
            #   行级可见性由 /api/v1/task-board 服务端裁决。
            'menu_code': 'task-board',
            'menu_name': '作业任务看板',
            'menu_path': '/task-board',
            'icon': 'List',
            'color': '#10b981',
            'sort_order': 3,
            'parent_menu': 'warehouse-execution',
            'page_type': 'custom_page',
            'primary_object_type': '',
            'object_types': json.dumps([]),
            'bo_bindings': json.dumps([]),
            'required_permissions': json.dumps(['task:read']),
            'description': '作业任务看板：按 task_kind 归集待办并展示物理事实',
            'show_in_sidebar': 1,
            'data_permission_hint': json.dumps({})
        },
        {
            # [ASSET-P0-8a T12 2026-11-23] 设备台账 —— 资产域设备主数据入口。
            #   生命周期按钮（安装/拆卸/投运/资本化/冲销/退役）由
            #   equipment.yaml 的 detail.actions 声明，动作实现走 action_runtime。
            #   required_permissions 只列 permissions 表会真实播种的 CRUD 码：
            #   启动时 init_auth_system → PermissionSyncService.sync_all() 从内存
            #   registry 推导 equipment:{create,read,update,delete}，缺失码会让
            #   前端路由守卫 (every) 把整页拦下。
            'menu_code': 'equipment-list',
            'menu_name': '设备台账',
            'menu_path': '/equipment',
            'icon': 'Box',
            'color': '#0ea5e9',
            'sort_order': 103,
            'parent_menu': 'master-data',
            'page_type': 'object_list',
            'primary_object_type': 'equipment',
            'object_types': json.dumps(['equipment']),
            'bo_bindings': json.dumps([
                {'bo_id': 'equipment', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'equipment:create',
                'equipment:read',
                'equipment:update',
                'equipment:delete',
            ]),
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['equipment'],
                'message': '建议分配设备数据权限'
            })
        },
        {
            # [ADDR-MENU 2026-10-23] 地址管理 —— 由自动生成菜单升级为手工声明
            #   背景: address-list 原先是 menu_auto_generator 自动生成的 object_list 菜单
            #   (auto_generated=1, menu_path='/address')。地址是扁平列表 (结构化字段 +
            #   格式化全文), 无层级树 ⇒ page_type 保持 object_list, 只把手声明接管
            #   (auto_generated=0): 入库后生成器的 INSERT OR IGNORE 不会再覆盖它。
            #   required_permissions 收敛为 permissions 表真实存在的 5 条: 自动生成行里的
            #   address:import / address:export 在 permissions 表并不存在 ⇒ 前端路由守卫
            #   (every 判定) 会因缺失码把整页拦下。存量行由迁移 v101 改写。
            'menu_code': 'address-list',
            'menu_name': '地址管理',
            'menu_path': '/address',
            'icon': 'Box',
            'color': '#14b8a6',
            'sort_order': 68,
            'parent_menu': 'master-data',
            'page_type': 'object_list',
            'primary_object_type': 'address',
            'object_types': json.dumps(['address']),
            'bo_bindings': json.dumps([
                {'bo_id': 'address', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'address:create',
                'address:read',
                'address:update',
                'address:delete',
                'address:read',
            ]),
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['address'],
                'message': '建议分配地址数据权限'
            })
        },
        {
            # [REGION-MENU 2026-10-23] 行政区划管理 —— 同位置管理, 由自动生成的 object_list
            #   菜单升级为「左树 + 列表」MOMP 页。region 是国/省/市/区四级自引用树
            #   (parent_id + level 枚举), 具备左树条件; 原光板列表与组织/物料/位置不一致。
            #   page_type=multi_object_hub, menu_path 保持 '/region' ⇒ FK 落点与书签不变。
            'menu_code': 'region-list',
            'menu_name': '行政区划管理',
            'menu_path': '/region',
            'icon': 'Box',
            'color': '#6366f1',
            'sort_order': 69,
            'parent_menu': 'master-data',
            'page_type': 'multi_object_hub',
            'primary_object_type': 'region',
            'object_types': json.dumps(['region']),
            'bo_bindings': json.dumps([
                {'bo_id': 'region', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                # 同 location-list: 老行里的 region:import / region:export 在 permissions
                # 表并不存在, 路由守卫 every 判定会把整页拦下, 故收敛为真实存在的 5 条。
                'region:create',
                'region:read',
                'region:update',
                'region:delete',
                'region:read',
            ]),
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['region'],
                'message': '建议分配行政区划数据权限'
            })
        },
        {
            # [CAL-MOMP 2026-10-23] 作业日历管理 —— 升级为单页 hub (左树 + 两个 tab)
            #   原形态: 两条平级 object_list 菜单 calendar-list(/calendar) 与
            #   calendar_day-list(/calendar-day)。日历是「基准 → 派生」自引用树
            #   (parent_calendar_id, max_depth=2), 例外日是它的 association 子对象
            #   (calendar_day.yaml parent_object=calendar / hierarchy.parent_field)
            #   ⇒ 子表与父表在侧边栏平级属"放错层", 与 party_relation 收入 party 页
            #   第三 tab 同款处理。
            #   形态照 location-list / region-list: 左树 = 日历树
            #   (基准/派生两级), 右表 = 作业日历 + 日历例外日 两个 tab。
            #   menu_path 保持 /calendar ⇒ object_type_route_map['calendar'] 与存量
            #   书签不变; object_types 登记 calendar_day, 使
            #   route_map['calendar_day'] = '/calendar' (FK 链接仍可跳转)。
            #   GenericTabContainer 对带 primary_object_type 的单页 hub 统一渲染
            #   MultiObjectHubPage, 形态取自 calendar.yaml 的 ui_view_config.hub。
            #   存量 calendar_day-list 行由迁移 v103 删除 (UPSERT 不删行)。
            #   required_permissions 双对象 5+5 条 —— 前端路由守卫 every 判定,
            #   漏声明会连 /calendar 一起拦下 (同 v099/v100/v101/v102 的
            #   import/export 假权限码问题)。
            'menu_code': 'calendar-list',
            'menu_name': '作业日历管理',
            'menu_path': '/calendar',
            'icon': 'Box',
            'color': '',
            'sort_order': 71,
            'parent_menu': 'master-data',
            'page_type': 'multi_object_hub',
            'primary_object_type': 'calendar',
            'object_types': json.dumps(['calendar', 'calendar_day']),
            'bo_bindings': json.dumps([
                {'bo_id': 'calendar', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
                {'bo_id': 'calendar_day', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'calendar:create',
                'calendar:read',
                'calendar:update',
                'calendar:delete',
                'calendar:read',
                # 例外日 tab (v103 下架 calendar_day-list 菜单), 权限随迁至此
                'calendar_day:create',
                'calendar_day:read',
                'calendar_day:update',
                'calendar_day:delete',
                'calendar_day:read',
            ]),
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['calendar', 'calendar_day'],
                'message': '建议分配作业日历 / 日历例外日数据权限'
            })
        },
        {
            # [UOM-MOMP 2026-10-24] 计量单位管理 —— 由自动生成的 object_list 升级为
            #   「左树(计量单位组) + 右表(计量单位/计量单位组)」MOMP 页。
            #   两层模型: uom_group（类层主对象, 含组基本单位）+ uom_conversion（组内换算）
            #             + item_uom_conversion（物料例外, 仍在物料详情子表）。
            #   page_type=multi_object_hub + menu_path 保持 '/uom':
            #     - dynamicRoutes 按 multi_object_hub 注册 /uom → GenericTabContainer
            #     - GenericTabContainer 对带 primary_object_type 的单页 hub 统一渲染
            #       MultiObjectHubPage, 形态取自 uom.yaml 的 ui_view_config.hub
            #     - 路径不变 ⇒ object_type_route_map['uom'] 仍为 '/uom', FK 落点与书签不变
            #   object_types 登记 uom_group ⇒ route_map['uom_group'] = '/uom'（组详情可跳转）。
            #   required_permissions 收敛为 permissions 表真实存在的 5+5 条:
            #     自动生成的老行带 uom:import / uom:export, 但这两个权限码在 permissions
            #     表并不存在 ⇒ 前端路由守卫 (every 判定) 会把整页拦下 (同 v099–v103 问题)。
            #   本页为手工声明 (auto_generated=0): 入库后生成器的 INSERT OR IGNORE
            #   不会覆盖它; 存量行由迁移 v104 改写。
            'menu_code': 'uom-list',
            'menu_name': '计量单位管理',
            'menu_path': '/uom',
            'icon': 'Box',
            'color': '#0ea5e9',
            'sort_order': 66,
            'parent_menu': 'master-data',
            'page_type': 'multi_object_hub',
            'primary_object_type': 'uom',
            'object_types': json.dumps(['uom', 'uom_group']),
            'bo_bindings': json.dumps([
                {'bo_id': 'uom', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
                {'bo_id': 'uom_group', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'uom:create',
                'uom:read',
                'uom:update',
                'uom:delete',
                'uom:read',
                'uom_group:create',
                'uom_group:read',
                'uom_group:update',
                'uom_group:delete',
                'uom_group:read',
            ]),
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['uom', 'uom_group'],
                'message': '建议分配计量单位与计量单位组数据权限'
            })
        },
        {
            # [SRC-MENU 2026-10-24] 供应来源规则 —— 供应计划域头对象的主数据子页
            #   形态: 扁平规则列表 (object_list), 来源行 / 作用域分配是规则详情内的
            #     子表 (sourcing_rule_line / sourcing_rule_assignment 的 ui_view_config
            #     声明 skip_auto_menu: true), 不单独建菜单, 故 object_types 只登记头对象。
            #   落位: parent_menu='master-data', show_in_sidebar=0 —— 与 party / material /
            #     location / address / region / calendar / uom 同款(父 hub 的子页)。
            #   sort_order=72: 主数据组现存最大值 71(calendar-list), 顺延取 72。
            #   required_permissions 用双段式真实权限码 {bo}:{bo}_{action}; 这 10 条
            #     权限由迁移 v107 写入 permissions 表, 漏声明会被前端路由守卫拦下。
            'menu_code': 'sourcing-rule-management',
            'menu_name': '供应来源规则',
            'menu_path': '/sourcing-rules',
            'icon': 'Share',
            'color': '#0ea5e9',
            'sort_order': 72,
            'parent_menu': 'master-data',
            'page_type': 'object_list',
            'primary_object_type': 'sourcing_rule',
            'object_types': json.dumps(['sourcing_rule']),
            'bo_bindings': json.dumps([
                {'bo_id': 'sourcing_rule', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'sourcing_rule:create',
                'sourcing_rule:read',
                'sourcing_rule:update',
                'sourcing_rule:delete',
                'sourcing_rule:read',
            ]),
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['sourcing_rule'],
                'message': '建议分配供应来源规则数据权限'
            })
        },
        {
            # [SRC-MENU 2026-10-24] 供应方式策略 —— 供应计划域的独立基线配置页
            #   形态: 扁平列表 (object_list), 一行 = 物料组(可下探物料) × 组织的供应方式。
            #   落位同上: parent_menu='master-data', show_in_sidebar=0;
            #   sort_order=73 (紧接供应来源规则, 该组 72 已被占用)。
            'menu_code': 'sourcing-mode-policy-management',
            'menu_name': '供应方式策略',
            'menu_path': '/sourcing-mode-policies',
            'icon': 'Share',
            'color': '#0ea5e9',
            'sort_order': 73,
            'parent_menu': 'master-data',
            'page_type': 'object_list',
            'primary_object_type': 'sourcing_mode_policy',
            'object_types': json.dumps(['sourcing_mode_policy']),
            'bo_bindings': json.dumps([
                {'bo_id': 'sourcing_mode_policy', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'sourcing_mode_policy:create',
                'sourcing_mode_policy:read',
                'sourcing_mode_policy:update',
                'sourcing_mode_policy:delete',
                'sourcing_mode_policy:read',
            ]),
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['sourcing_mode_policy'],
                'message': '建议分配供应方式策略数据权限'
            })
        },
        {
            # [TYPE-DEF 2026-10-25] 类型字典 —— 单据类型 / 行类型的统一管理页
            #   原「销售单据类型」「销售行类型」两页已降级为只读视图（兼容面），
            #     菜单由迁移 v110 停用；本页是唯一可写入口。
            #   required_permissions 用单段式 {object}:{action}（PermissionSyncService
            #     按 YAML 动作自动生成的码就是这一形态），与按钮权限码一致。
            'menu_code': 'type-definition-management',
            'menu_name': '类型字典',
            'menu_path': '/type-definitions',
            'icon': 'List',
            'color': '#0ea5e9',
            'sort_order': 74,
            'parent_menu': 'master-data',
            'page_type': 'object_list',
            'primary_object_type': 'type_definition',
            'object_types': json.dumps(['type_definition']),
            'bo_bindings': json.dumps([
                {'bo_id': 'type_definition', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'type_definition:create',
                'type_definition:read',
                'type_definition:update',
                'type_definition:delete',
                'type_definition:list',
            ]),
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['type_definition'],
                'message': '建议分配类型字典数据权限'
            })
        },
        {
            # [SALES-CFG 2026-10-25] 控制参数 —— 行为开关与业务默认值的两表配置页
            #   形态: 扁平列表 (object_list); 维度取值 (control_parameter_value) 是
            #     详情内的子表 (该子对象声明 skip_auto_menu: true), 不单独建菜单。
            #   解释: control_parameter_service 按 org/单据类型/行类型/物料组匹配,
            #     故本页是「行为参数化」的唯一维护入口。sort_order 顺延 76。
            'menu_code': 'control-parameter-management',
            'menu_name': '控制参数',
            'menu_path': '/control-parameters',
            'icon': 'Setting',
            'color': '#0ea5e9',
            'sort_order': 76,
            'parent_menu': 'master-data',
            'page_type': 'object_list',
            'primary_object_type': 'control_parameter_def',
            'object_types': json.dumps(['control_parameter_def']),
            'bo_bindings': json.dumps([
                {'bo_id': 'control_parameter_def', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'control_parameter_def:create',
                'control_parameter_def:read',
                'control_parameter_def:update',
                'control_parameter_def:delete',
                'control_parameter_def:read',
            ]),
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['control_parameter_def'],
                'message': '建议分配控制参数数据权限'
            })
        },
        {
            # [SALES-CFG 2026-10-25] 付款条件 —— 上一批已建对象, 当时漏了菜单入口
            #   形态: 扁平列表 (object_list); 分期/折扣行 (payment_term_line) 是详情
            #     内的子表。被控制参数 default_payment_term 引用, 是销售域主数据。
            #   sort_order 顺延 77。
            'menu_code': 'payment-term-management',
            'menu_name': '付款条件',
            'menu_path': '/payment-terms',
            'icon': 'Timer',
            'color': '#0ea5e9',
            'sort_order': 77,
            'parent_menu': 'master-data',
            'page_type': 'object_list',
            'primary_object_type': 'payment_term',
            'object_types': json.dumps(['payment_term']),
            'bo_bindings': json.dumps([
                {'bo_id': 'payment_term', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'payment_term:create',
                'payment_term:read',
                'payment_term:update',
                'payment_term:delete',
                'payment_term:read',
            ]),
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['payment_term'],
                'message': '建议分配付款条件数据权限'
            })
        },
        {
            # [INCOTERM 2026-10-25] 国际贸易术语 —— Incoterms 2020 字典
            #   形态: 扁平列表 (object_list); 术语是纯字典, 无子表。
            #   对象 self 声明 skip_auto_menu, 菜单仅由本声明 + 迁移 v109 落地。
            #   sort_order 顺延 78。
            'menu_code': 'incoterm-management',
            'menu_name': '国际贸易术语',
            'menu_path': '/incoterms',
            'icon': 'List',
            'color': '#0ea5e9',
            'sort_order': 78,
            'parent_menu': 'master-data',
            'page_type': 'object_list',
            'primary_object_type': 'incoterm',
            'object_types': json.dumps(['incoterm']),
            'bo_bindings': json.dumps([
                {'bo_id': 'incoterm', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'incoterm:create',
                'incoterm:read',
                'incoterm:update',
                'incoterm:delete',
                'incoterm:read',
            ]),
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['incoterm'],
                'message': '建议分配国际贸易术语数据权限'
            })
        },
        {
            # [ATTRIBUTE 2026-10-25] 属性定义 —— 可扩展属性字典（v110 落地）
            #   形态: 扁平列表 (object_list); 属性字典本身无子表。
            #   对象 self 声明 skip_auto_menu, 菜单仅由本声明 + 迁移 v110 落地。
            #   sort_order 顺延 79（该组 78 = incoterm-management）。
            #   注意: 缺本声明时，步骤 7.6 会在启动时把该手工菜单当冗余删除。
            'menu_code': 'attribute-definition-management',
            'menu_name': '属性定义',
            'menu_path': '/attribute-definitions',
            'icon': 'Tags',
            'color': '#0ea5e9',
            'sort_order': 79,
            'parent_menu': 'master-data',
            'page_type': 'object_list',
            'primary_object_type': 'attribute_definition',
            'object_types': json.dumps(['attribute_definition']),
            'bo_bindings': json.dumps([
                {'bo_id': 'attribute_definition', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'attribute_definition:create',
                'attribute_definition:read',
                'attribute_definition:update',
                'attribute_definition:delete',
                'attribute_definition:read',
            ]),
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['attribute_definition'],
                'message': '建议分配属性定义数据权限'
            })
        },
        {
            # [ATTRIBUTE 2026-10-25] 属性适用范围 —— 属性作用于哪些对象/物料分类
            #   sort_order 顺延 80。
            'menu_code': 'attribute-scope-management',
            'menu_name': '属性适用范围',
            'menu_path': '/attribute-scopes',
            'icon': 'Sliders',
            'color': '#0ea5e9',
            'sort_order': 80,
            'parent_menu': 'master-data',
            'page_type': 'object_list',
            'primary_object_type': 'attribute_scope',
            'object_types': json.dumps(['attribute_scope']),
            'bo_bindings': json.dumps([
                {'bo_id': 'attribute_scope', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'attribute_scope:create',
                'attribute_scope:read',
                'attribute_scope:update',
                'attribute_scope:delete',
                'attribute_scope:read',
            ]),
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['attribute_scope'],
                'message': '建议分配属性适用范围数据权限'
            })
        },
        {
            # [TAX 2026-10-25] 税码管理 —— 波次 0 税务主数据
            #   形态: 扁平列表 (object_list); 税率是税码子表, 在详情页内联维护
            #   (tax_code.yaml 的 ui_view_config.child_sections), 不建独立菜单。
            #   对象声明 skip_auto_menu; 菜单仅由本声明 + 迁移 v111 落地。
            #   sort_order 顺延 81 / 82（该组现最大值 80 = v110 属性字典）。
            'menu_code': 'tax-management',
            'menu_name': '税码管理',
            'menu_path': '/tax-codes',
            'icon': 'Tickets',
            'color': '#0ea5e9',
            'sort_order': 81,
            'parent_menu': 'master-data',
            'page_type': 'object_list',
            'primary_object_type': 'tax_code',
            'object_types': json.dumps(['tax_code']),
            'bo_bindings': json.dumps([
                {'bo_id': 'tax_code', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'tax_code:create',
                'tax_code:read',
                'tax_code:update',
                'tax_code:delete',
                'tax_code:read',
            ]),
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['tax_code'],
                'message': '建议分配税码数据权限'
            })
        },
        {
            # [TAX 2026-10-25] 税务分类 —— 按客户/供应商/物料三个用途轴给出的默认税码口径
            'menu_code': 'tax-classification-management',
            'menu_name': '税务分类',
            'menu_path': '/tax-classifications',
            'icon': 'CollectionTag',
            'color': '#0ea5e9',
            'sort_order': 82,
            'parent_menu': 'master-data',
            'page_type': 'object_list',
            'primary_object_type': 'tax_classification',
            'object_types': json.dumps(['tax_classification']),
            'bo_bindings': json.dumps([
                {'bo_id': 'tax_classification', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'tax_classification:create',
                'tax_classification:read',
                'tax_classification:update',
                'tax_classification:delete',
                'tax_classification:read',
            ]),
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['tax_classification'],
                'message': '建议分配税务分类数据权限'
            })
        },
        # === [CAL-MOMP 2026-10-23] calendar_day-list 菜单已下架 ===
        #   例外日收进 calendar-list 第二个 tab (同 party_relation 口径)。
        #   存量行由迁移 v103 删除 (init_menu_permissions 的 UPSERT 不删行)。
        # === [档案下架 2026-10-22] 客户档案 / 供应商档案独立菜单已移除 ===
        #   这两条菜单 2026-10-11 由用户拍板开为独立入口, 现按方案 A 下架, 落点改为
        #   party_relation 详情页的两个关联分区（party_relation.yaml 的 detail.facets
        #   声明 customFetcher = relation_accounts）。
        #   下架理由：档案挂在 party_relation 之上 1:1（relation_id 唯一），是「关系侧
        #   属性」而非与 party 并列的主体实体。party_relation 自己已于 2026-10-17 下架
        #   独立菜单、收进业务伙伴页第三 tab，其理由同款（关系是连接两个 party 的边，
        #   平级入口属放错层）；比关系更下一层的档案平级更说不通。
        #   存量菜单行由迁移 v098 清理（init_menu_permissions 的 UPSERT 不会删行）。
        # === [PRICE-MENU 2026-10-13] 定价域菜单接线 ===
        #   15 个对象分 3 组, 每组一个 multi_object_hub 聚合页 + N 个 object_list 子菜单.
        #   不挂 external_rate_source / pricing_period (M8 未开工, 挂了会误导「能配但配了不生效」).
        #   定价域定位 = 平台内置业务域(非应用包): 留在 meta/schemas/, 不拆 apps/ ——
        #     roadmap G2 (table_prefix) 实测未实现, 拆包会进已敞开的撞表风险区.
        {
            # [PRICE-MENU 2026-10-13] 价目与取价 —— 定价域 价目与取价 组聚合页
            #   背景: 定价域 15 个对象的自动菜单 (rate-table-list / calc-result-list 等)
            #     此前 parent_menu='' 且 show_in_sidebar=0, 既不在侧边栏、也没挂任何父节点
            #     => get_visible_menu_tree 捞不到, 导航树上完全不可达 (同 MD-MENU 2026-10-11 主数据修法).
            #   page_type=multi_object_hub + menu_path 非空 => dynamicRoutes 注册该路径,
            #     GenericTabContainer 把 children 渲染成 tab (聚合页, 与用户权限/主数据组同构).
            #   [结构约束] 子菜单必须是 page_type=object_list —— GenericTabContainer.vue
            #     只在 object_list 时给 tab 赋 objectType, 再用 GenericObjectList 渲染;
            #     子菜单若也是 multi_object_hub 则既无 component 又无 objectType,
            #     tab 标题渲染但内容空白 (GenericTabContainer.vue L94-95 记录的用户实测坑).
            #     故本组为**并列顶层hub**, 下挂 object_list 子菜单, 不再嵌套第三层.
            #   required_permissions: 声明本组 全部对象的权限码 —— 父容器不设门槛时
            #     子菜单可见性由各自守卫负责, 但列出可避免"组可见而组内全空"的误判。
            'menu_code': 'pricing-price',
            'menu_name': '价目与取价',
            'menu_path': '/pricing/price',
            'icon': 'List',
            'color': '#8b5cf6',
            'sort_order': 20,
            'parent_menu': '',
            'page_type': 'multi_object_hub',
            'primary_object_type': 'rate_table',
            'object_types': json.dumps(['rate_table', 'rate_record', 'rate_type', 'key_schema', 'lookup_sequence', 'exclusion_group']),
            'bo_bindings': json.dumps([
                {'bo_id': 'rate_table', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
                {'bo_id': 'rate_record', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
                {'bo_id': 'rate_type', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
                {'bo_id': 'key_schema', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
                {'bo_id': 'lookup_sequence', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
                {'bo_id': 'exclusion_group', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'rate_table:create',
                'rate_table:read',
                'rate_table:update',
                'rate_table:delete',
                'rate_table:read',
                'rate_record:create',
                'rate_record:read',
                'rate_record:update',
                'rate_record:delete',
                'rate_record:read',
                'rate_type:create',
                'rate_type:read',
                'rate_type:update',
                'rate_type:delete',
                'rate_type:read',
                'key_schema:create',
                'key_schema:read',
                'key_schema:update',
                'key_schema:delete',
                'key_schema:read',
                'lookup_sequence:create',
                'lookup_sequence:read',
                'lookup_sequence:update',
                'lookup_sequence:delete',
                'lookup_sequence:read',
                'exclusion_group:create',
                'exclusion_group:read',
                'exclusion_group:update',
                'exclusion_group:delete',
                'exclusion_group:read',
            ]),
            'show_in_sidebar': 1,
            'data_permission_hint': json.dumps({
                'resource_types': ['rate_table', 'rate_record', 'rate_type', 'key_schema', 'lookup_sequence', 'exclusion_group'],
                'message': '建议分配价目与取价相关对象的数据权限'
            })
        },
        {
            # [PRICE-MENU 2026-10-13] 费率表 —— 定价域/价目与取价组
            #   权限码取自 permissions 表实际值 `{bo}:{bo}_{action}` (双段式),
            #     与 menu_auto_generator._derive_permissions_from_bindings 口径一致.
            #   show_in_sidebar=0: 与主数据组 11 条子菜单口径统一 —— 随父 hub 在侧边栏
            #     展开可见, 不进landing 卡片区.
            'menu_code': 'rate_table-list',
            'menu_name': '费率表',
            'menu_path': '/rate-table',
            'icon': 'List',
            'color': '#8b5cf6',
            'sort_order': 90,
            'parent_menu': 'pricing-price',
            'page_type': 'object_list',
            'primary_object_type': 'rate_table',
            'object_types': json.dumps(['rate_table']),
            'bo_bindings': json.dumps([
                {'bo_id': 'rate_table', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'rate_table:create',
                'rate_table:read',
                'rate_table:update',
                'rate_table:delete',
                'rate_table:read',
            ]),
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['rate_table'],
                'message': '建议分配费率表数据权限'
            })
        },
        {
            # [PRICE-MENU 2026-10-13] 费率记录 —— 定价域/价目与取价组
            #   权限码取自 permissions 表实际值 `{bo}:{bo}_{action}` (双段式),
            #     与 menu_auto_generator._derive_permissions_from_bindings 口径一致.
            #   show_in_sidebar=0: 与主数据组 11 条子菜单口径统一 —— 随父 hub 在侧边栏
            #     展开可见, 不进landing 卡片区.
            'menu_code': 'rate_record-list',
            'menu_name': '费率记录',
            'menu_path': '/rate-record',
            'icon': 'List',
            'color': '#8b5cf6',
            'sort_order': 91,
            'parent_menu': 'pricing-price',
            'page_type': 'object_list',
            'primary_object_type': 'rate_record',
            'object_types': json.dumps(['rate_record']),
            'bo_bindings': json.dumps([
                {'bo_id': 'rate_record', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'rate_record:create',
                'rate_record:read',
                'rate_record:update',
                'rate_record:delete',
                'rate_record:read',
            ]),
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['rate_record'],
                'message': '建议分配费率记录数据权限'
            })
        },
        {
            # [PRICE-MENU 2026-10-13] 费率类型 —— 定价域/价目与取价组
            #   权限码取自 permissions 表实际值 `{bo}:{bo}_{action}` (双段式),
            #     与 menu_auto_generator._derive_permissions_from_bindings 口径一致.
            #   show_in_sidebar=0: 与主数据组 11 条子菜单口径统一 —— 随父 hub 在侧边栏
            #     展开可见, 不进landing 卡片区.
            'menu_code': 'rate_type-list',
            'menu_name': '费率类型',
            'menu_path': '/rate-type',
            'icon': 'List',
            'color': '#8b5cf6',
            'sort_order': 92,
            'parent_menu': 'pricing-price',
            'page_type': 'object_list',
            'primary_object_type': 'rate_type',
            'object_types': json.dumps(['rate_type']),
            'bo_bindings': json.dumps([
                {'bo_id': 'rate_type', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'rate_type:create',
                'rate_type:read',
                'rate_type:update',
                'rate_type:delete',
                'rate_type:read',
            ]),
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['rate_type'],
                'message': '建议分配费率类型数据权限'
            })
        },
        {
            # [PRICE-MENU 2026-10-13] 匹配键表 —— 定价域/价目与取价组
            #   权限码取自 permissions 表实际值 `{bo}:{bo}_{action}` (双段式),
            #     与 menu_auto_generator._derive_permissions_from_bindings 口径一致.
            #   show_in_sidebar=0: 与主数据组 11 条子菜单口径统一 —— 随父 hub 在侧边栏
            #     展开可见, 不进landing 卡片区.
            'menu_code': 'key_schema-list',
            'menu_name': '匹配键表',
            'menu_path': '/key-schema',
            'icon': 'List',
            'color': '#8b5cf6',
            'sort_order': 93,
            'parent_menu': 'pricing-price',
            'page_type': 'object_list',
            'primary_object_type': 'key_schema',
            'object_types': json.dumps(['key_schema']),
            'bo_bindings': json.dumps([
                {'bo_id': 'key_schema', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'key_schema:create',
                'key_schema:read',
                'key_schema:update',
                'key_schema:delete',
                'key_schema:read',
            ]),
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['key_schema'],
                'message': '建议分配匹配键表数据权限'
            })
        },
        {
            # [PRICE-MENU 2026-10-13] 查找序列 —— 定价域/价目与取价组
            #   权限码取自 permissions 表实际值 `{bo}:{bo}_{action}` (双段式),
            #     与 menu_auto_generator._derive_permissions_from_bindings 口径一致.
            #   show_in_sidebar=0: 与主数据组 11 条子菜单口径统一 —— 随父 hub 在侧边栏
            #     展开可见, 不进landing 卡片区.
            'menu_code': 'lookup_sequence-list',
            'menu_name': '查找序列',
            'menu_path': '/lookup-sequence',
            'icon': 'List',
            'color': '#8b5cf6',
            'sort_order': 94,
            'parent_menu': 'pricing-price',
            'page_type': 'object_list',
            'primary_object_type': 'lookup_sequence',
            'object_types': json.dumps(['lookup_sequence']),
            'bo_bindings': json.dumps([
                {'bo_id': 'lookup_sequence', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'lookup_sequence:create',
                'lookup_sequence:read',
                'lookup_sequence:update',
                'lookup_sequence:delete',
                'lookup_sequence:read',
            ]),
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['lookup_sequence'],
                'message': '建议分配查找序列数据权限'
            })
        },
        {
            # [PRICE-MENU 2026-10-13] 排斥组 —— 定价域/价目与取价组
            #   权限码取自 permissions 表实际值 `{bo}:{bo}_{action}` (双段式),
            #     与 menu_auto_generator._derive_permissions_from_bindings 口径一致.
            #   show_in_sidebar=0: 与主数据组 11 条子菜单口径统一 —— 随父 hub 在侧边栏
            #     展开可见, 不进landing 卡片区.
            'menu_code': 'exclusion_group-list',
            'menu_name': '排斥组',
            'menu_path': '/exclusion-group',
            'icon': 'List',
            'color': '#8b5cf6',
            'sort_order': 95,
            'parent_menu': 'pricing-price',
            'page_type': 'object_list',
            'primary_object_type': 'exclusion_group',
            'object_types': json.dumps(['exclusion_group']),
            'bo_bindings': json.dumps([
                {'bo_id': 'exclusion_group', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'exclusion_group:create',
                'exclusion_group:read',
                'exclusion_group:update',
                'exclusion_group:delete',
                'exclusion_group:read',
            ]),
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['exclusion_group'],
                'message': '建议分配排斥组数据权限'
            })
        },
        {
            # [SALES-W1] 定价确定规则 —— 定价域/价目与取价组
            #   权限码取自 permissions 表实际值 `{bo}:{bo}_{action}` (双段式),
            #     与 menu_auto_generator._derive_permissions_from_bindings 口径一致.
            #   父节点 pricing-price 是 multi_object_hub, tab 由 children 渲染,
            #     故本菜单只作其子项, 不改父 hub 的 object_types / bo_bindings.
            'menu_code': 'pricing-determination-list',
            'menu_name': '定价确定规则',
            'menu_path': '/pricing-determination',
            'icon': 'List',
            'color': '#8b5cf6',
            'sort_order': 96,
            'parent_menu': 'pricing-price',
            'page_type': 'object_list',
            'primary_object_type': 'pricing_determination',
            'object_types': json.dumps(['pricing_determination']),
            'bo_bindings': json.dumps([
                {'bo_id': 'pricing_determination', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'pricing_determination:create',
                'pricing_determination:read',
                'pricing_determination:update',
                'pricing_determination:delete',
                'pricing_determination:read',
            ]),
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['pricing_determination'],
                'message': '建议分配定价确定规则数据权限'
            })
        },
        {
            # [PRICE-MENU 2026-10-13] 计算过程 —— 定价域 计算过程 组聚合页
            #   背景: 定价域 15 个对象的自动菜单 (rate-table-list / calc-result-list 等)
            #     此前 parent_menu='' 且 show_in_sidebar=0, 既不在侧边栏、也没挂任何父节点
            #     => get_visible_menu_tree 捞不到, 导航树上完全不可达 (同 MD-MENU 2026-10-11 主数据修法).
            #   page_type=multi_object_hub + menu_path 非空 => dynamicRoutes 注册该路径,
            #     GenericTabContainer 把 children 渲染成 tab (聚合页, 与用户权限/主数据组同构).
            #   [结构约束] 子菜单必须是 page_type=object_list —— GenericTabContainer.vue
            #     只在 object_list 时给 tab 赋 objectType, 再用 GenericObjectList 渲染;
            #     子菜单若也是 multi_object_hub 则既无 component 又无 objectType,
            #     tab 标题渲染但内容空白 (GenericTabContainer.vue L94-95 记录的用户实测坑).
            #     故本组为**并列顶层hub**, 下挂 object_list 子菜单, 不再嵌套第三层.
            #   required_permissions: 声明本组 全部对象的权限码 —— 父容器不设门槛时
            #     子菜单可见性由各自守卫负责, 但列出可避免"组可见而组内全空"的误判。
            'menu_code': 'pricing-calc',
            'menu_name': '计算过程',
            'menu_path': '/pricing/calc',
            'icon': 'DataAnalysis',
            'color': '#8b5cf6',
            'sort_order': 21,
            'parent_menu': '',
            'page_type': 'multi_object_hub',
            'primary_object_type': 'calc_procedure',
            'object_types': json.dumps(['calc_procedure', 'factor_catalog']),
            'bo_bindings': json.dumps([
                {'bo_id': 'calc_procedure', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
                {'bo_id': 'factor_catalog', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'calc_procedure:create',
                'calc_procedure:read',
                'calc_procedure:update',
                'calc_procedure:delete',
                'calc_procedure:read',
                'factor_catalog:create',
                'factor_catalog:read',
                'factor_catalog:update',
                'factor_catalog:delete',
                'factor_catalog:read',
            ]),
            'show_in_sidebar': 1,
            'data_permission_hint': json.dumps({
                'resource_types': ['calc_procedure', 'factor_catalog'],
                'message': '建议分配计算过程相关对象的数据权限'
            })
        },
        {
            # [PRICE-MENU 2026-10-13] 定价过程 —— 定价域/计算过程组
            #   权限码取自 permissions 表实际值 `{bo}:{bo}_{action}` (双段式),
            #     与 menu_auto_generator._derive_permissions_from_bindings 口径一致.
            #   show_in_sidebar=0: 与主数据组 11 条子菜单口径统一 —— 随父 hub 在侧边栏
            #     展开可见, 不进landing 卡片区.
            'menu_code': 'calc_procedure-list',
            'menu_name': '定价过程',
            'menu_path': '/calc-procedure',
            'icon': 'DataAnalysis',
            'color': '#8b5cf6',
            'sort_order': 90,
            'parent_menu': 'pricing-calc',
            'page_type': 'object_list',
            'primary_object_type': 'calc_procedure',
            'object_types': json.dumps(['calc_procedure']),
            'bo_bindings': json.dumps([
                {'bo_id': 'calc_procedure', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'calc_procedure:create',
                'calc_procedure:read',
                'calc_procedure:update',
                'calc_procedure:delete',
                'calc_procedure:read',
            ]),
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['calc_procedure'],
                'message': '建议分配定价过程数据权限'
            })
        },
        {
            # [PRICE-MENU 2026-10-13] 因子目录 —— 定价域/计算过程组
            #   权限码取自 permissions 表实际值 `{bo}:{bo}_{action}` (双段式),
            #     与 menu_auto_generator._derive_permissions_from_bindings 口径一致.
            #   show_in_sidebar=0: 与主数据组 11 条子菜单口径统一 —— 随父 hub 在侧边栏
            #     展开可见, 不进landing 卡片区.
            'menu_code': 'factor_catalog-list',
            'menu_name': '因子目录',
            'menu_path': '/factor-catalog',
            'icon': 'DataAnalysis',
            'color': '#8b5cf6',
            'sort_order': 91,
            'parent_menu': 'pricing-calc',
            'page_type': 'object_list',
            'primary_object_type': 'factor_catalog',
            'object_types': json.dumps(['factor_catalog']),
            'bo_bindings': json.dumps([
                {'bo_id': 'factor_catalog', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'factor_catalog:create',
                'factor_catalog:read',
                'factor_catalog:update',
                'factor_catalog:delete',
                'factor_catalog:read',
            ]),
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['factor_catalog'],
                'message': '建议分配因子目录数据权限'
            })
        },
        {
            # [PRICE-MENU 2026-10-13] 结果与追溯 —— 定价域 结果与追溯 组聚合页
            #   背景: 定价域 15 个对象的自动菜单 (rate-table-list / calc-result-list 等)
            #     此前 parent_menu='' 且 show_in_sidebar=0, 既不在侧边栏、也没挂任何父节点
            #     => get_visible_menu_tree 捞不到, 导航树上完全不可达 (同 MD-MENU 2026-10-11 主数据修法).
            #   page_type=multi_object_hub + menu_path 非空 => dynamicRoutes 注册该路径,
            #     GenericTabContainer 把 children 渲染成 tab (聚合页, 与用户权限/主数据组同构).
            #   [结构约束] 子菜单必须是 page_type=object_list —— GenericTabContainer.vue
            #     只在 object_list 时给 tab 赋 objectType, 再用 GenericObjectList 渲染;
            #     子菜单若也是 multi_object_hub 则既无 component 又无 objectType,
            #     tab 标题渲染但内容空白 (GenericTabContainer.vue L94-95 记录的用户实测坑).
            #     故本组为**并列顶层hub**, 下挂 object_list 子菜单, 不再嵌套第三层.
            #   required_permissions: 声明本组 全部对象的权限码 —— 父容器不设门槛时
            #     子菜单可见性由各自守卫负责, 但列出可避免"组可见而组内全空"的误判。
            'menu_code': 'pricing-result',
            'menu_name': '结果与追溯',
            'menu_path': '/pricing/result',
            'icon': 'Grid',
            'color': '#8b5cf6',
            'sort_order': 22,
            'parent_menu': '',
            'page_type': 'multi_object_hub',
            'primary_object_type': 'calc_result',
            'object_types': json.dumps(['calc_result', 'calc_detail', 'adjustment', 'allocation_rule', 'allocation_result', 'cumulative_usage', 'usage_group']),
            'bo_bindings': json.dumps([
                {'bo_id': 'calc_result', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
                {'bo_id': 'calc_detail', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
                {'bo_id': 'adjustment', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
                {'bo_id': 'allocation_rule', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
                {'bo_id': 'allocation_result', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
                {'bo_id': 'cumulative_usage', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
                {'bo_id': 'usage_group', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'calc_result:create',
                'calc_result:read',
                'calc_result:update',
                'calc_result:delete',
                'calc_result:read',
                'calc_detail:create',
                'calc_detail:read',
                'calc_detail:update',
                'calc_detail:delete',
                'calc_detail:read',
                'adjustment:create',
                'adjustment:read',
                'adjustment:update',
                'adjustment:delete',
                'adjustment:read',
                'allocation_rule:create',
                'allocation_rule:read',
                'allocation_rule:update',
                'allocation_rule:delete',
                'allocation_rule:read',
                'allocation_result:create',
                'allocation_result:read',
                'allocation_result:update',
                'allocation_result:delete',
                'allocation_result:read',
                'cumulative_usage:create',
                'cumulative_usage:read',
                'cumulative_usage:update',
                'cumulative_usage:delete',
                'cumulative_usage:read',
                'usage_group:create',
                'usage_group:read',
                'usage_group:update',
                'usage_group:delete',
                'usage_group:read',
            ]),
            'show_in_sidebar': 1,
            'data_permission_hint': json.dumps({
                'resource_types': ['calc_result', 'calc_detail', 'adjustment', 'allocation_rule', 'allocation_result', 'cumulative_usage', 'usage_group'],
                'message': '建议分配结果与追溯相关对象的数据权限'
            })
        },
        {
            # [PRICE-MENU 2026-10-13] 定价结果 —— 定价域/结果与追溯组
            #   权限码取自 permissions 表实际值 `{bo}:{bo}_{action}` (双段式),
            #     与 menu_auto_generator._derive_permissions_from_bindings 口径一致.
            #   show_in_sidebar=0: 与主数据组 11 条子菜单口径统一 —— 随父 hub 在侧边栏
            #     展开可见, 不进landing 卡片区.
            'menu_code': 'calc_result-list',
            'menu_name': '定价结果',
            'menu_path': '/calc-result',
            'icon': 'Grid',
            'color': '#8b5cf6',
            'sort_order': 90,
            'parent_menu': 'pricing-result',
            'page_type': 'object_list',
            'primary_object_type': 'calc_result',
            'object_types': json.dumps(['calc_result']),
            'bo_bindings': json.dumps([
                {'bo_id': 'calc_result', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'calc_result:create',
                'calc_result:read',
                'calc_result:update',
                'calc_result:delete',
                'calc_result:read',
            ]),
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['calc_result'],
                'message': '建议分配定价结果数据权限'
            })
        },
        {
            # [PRICE-MENU 2026-10-13] 定价明细 —— 定价域/结果与追溯组
            #   权限码取自 permissions 表实际值 `{bo}:{bo}_{action}` (双段式),
            #     与 menu_auto_generator._derive_permissions_from_bindings 口径一致.
            #   show_in_sidebar=0: 与主数据组 11 条子菜单口径统一 —— 随父 hub 在侧边栏
            #     展开可见, 不进landing 卡片区.
            'menu_code': 'calc_detail-list',
            'menu_name': '定价明细',
            'menu_path': '/calc-detail',
            'icon': 'Grid',
            'color': '#8b5cf6',
            'sort_order': 91,
            'parent_menu': 'pricing-result',
            'page_type': 'object_list',
            'primary_object_type': 'calc_detail',
            'object_types': json.dumps(['calc_detail']),
            'bo_bindings': json.dumps([
                {'bo_id': 'calc_detail', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'calc_detail:create',
                'calc_detail:read',
                'calc_detail:update',
                'calc_detail:delete',
                'calc_detail:read',
            ]),
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['calc_detail'],
                'message': '建议分配定价明细数据权限'
            })
        },
        {
            # [PRICE-MENU 2026-10-13] 追溯调整 —— 定价域/结果与追溯组
            #   权限码取自 permissions 表实际值 `{bo}:{bo}_{action}` (双段式),
            #     与 menu_auto_generator._derive_permissions_from_bindings 口径一致.
            #   show_in_sidebar=0: 与主数据组 11 条子菜单口径统一 —— 随父 hub 在侧边栏
            #     展开可见, 不进landing 卡片区.
            'menu_code': 'adjustment-list',
            'menu_name': '追溯调整',
            'menu_path': '/adjustment',
            'icon': 'Edit',
            'color': '#8b5cf6',
            'sort_order': 92,
            'parent_menu': 'pricing-result',
            'page_type': 'object_list',
            'primary_object_type': 'adjustment',
            'object_types': json.dumps(['adjustment']),
            'bo_bindings': json.dumps([
                {'bo_id': 'adjustment', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'adjustment:create',
                'adjustment:read',
                'adjustment:update',
                'adjustment:delete',
                'adjustment:read',
            ]),
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['adjustment'],
                'message': '建议分配追溯调整数据权限'
            })
        },
        {
            # [PRICE-MENU 2026-10-13] 分摊规则 —— 定价域/结果与追溯组
            #   权限码取自 permissions 表实际值 `{bo}:{bo}_{action}` (双段式),
            #     与 menu_auto_generator._derive_permissions_from_bindings 口径一致.
            #   show_in_sidebar=0: 与主数据组 11 条子菜单口径统一 —— 随父 hub 在侧边栏
            #     展开可见, 不进landing 卡片区.
            'menu_code': 'allocation_rule-list',
            'menu_name': '分摊规则',
            'menu_path': '/allocation-rule',
            'icon': 'Grid',
            'color': '#8b5cf6',
            'sort_order': 93,
            'parent_menu': 'pricing-result',
            'page_type': 'object_list',
            'primary_object_type': 'allocation_rule',
            'object_types': json.dumps(['allocation_rule']),
            'bo_bindings': json.dumps([
                {'bo_id': 'allocation_rule', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'allocation_rule:create',
                'allocation_rule:read',
                'allocation_rule:update',
                'allocation_rule:delete',
                'allocation_rule:read',
            ]),
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['allocation_rule'],
                'message': '建议分配分摊规则数据权限'
            })
        },
        {
            # [PRICE-MENU 2026-10-13] 分摊结果 —— 定价域/结果与追溯组
            #   权限码取自 permissions 表实际值 `{bo}:{bo}_{action}` (双段式),
            #     与 menu_auto_generator._derive_permissions_from_bindings 口径一致.
            #   show_in_sidebar=0: 与主数据组 11 条子菜单口径统一 —— 随父 hub 在侧边栏
            #     展开可见, 不进landing 卡片区.
            'menu_code': 'allocation_result-list',
            'menu_name': '分摊结果',
            'menu_path': '/allocation-result',
            'icon': 'Grid',
            'color': '#8b5cf6',
            'sort_order': 94,
            'parent_menu': 'pricing-result',
            'page_type': 'object_list',
            'primary_object_type': 'allocation_result',
            'object_types': json.dumps(['allocation_result']),
            'bo_bindings': json.dumps([
                {'bo_id': 'allocation_result', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'allocation_result:create',
                'allocation_result:read',
                'allocation_result:update',
                'allocation_result:delete',
                'allocation_result:read',
            ]),
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['allocation_result'],
                'message': '建议分配分摊结果数据权限'
            })
        },
        {
            # [PRICE-MENU 2026-10-13] 累计用量 —— 定价域/结果与追溯组
            #   权限码取自 permissions 表实际值 `{bo}:{bo}_{action}` (双段式),
            #     与 menu_auto_generator._derive_permissions_from_bindings 口径一致.
            #   show_in_sidebar=0: 与主数据组 11 条子菜单口径统一 —— 随父 hub 在侧边栏
            #     展开可见, 不进landing 卡片区.
            'menu_code': 'cumulative_usage-list',
            'menu_name': '累计用量',
            'menu_path': '/cumulative-usage',
            'icon': 'Grid',
            'color': '#8b5cf6',
            'sort_order': 95,
            'parent_menu': 'pricing-result',
            'page_type': 'object_list',
            'primary_object_type': 'cumulative_usage',
            'object_types': json.dumps(['cumulative_usage']),
            'bo_bindings': json.dumps([
                {'bo_id': 'cumulative_usage', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'cumulative_usage:create',
                'cumulative_usage:read',
                'cumulative_usage:update',
                'cumulative_usage:delete',
                'cumulative_usage:read',
            ]),
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['cumulative_usage'],
                'message': '建议分配累计用量数据权限'
            })
        },
        {
            # [PRICE-MENU 2026-10-13] 条件更新组 —— 定价域/结果与追溯组
            #   权限码取自 permissions 表实际值 `{bo}:{bo}_{action}` (双段式),
            #     与 menu_auto_generator._derive_permissions_from_bindings 口径一致.
            #   show_in_sidebar=0: 与主数据组 11 条子菜单口径统一 —— 随父 hub 在侧边栏
            #     展开可见, 不进landing 卡片区.
            'menu_code': 'usage_group-list',
            'menu_name': '条件更新组',
            'menu_path': '/usage-group',
            'icon': 'Grid',
            'color': '#8b5cf6',
            'sort_order': 96,
            'parent_menu': 'pricing-result',
            'page_type': 'object_list',
            'primary_object_type': 'usage_group',
            'object_types': json.dumps(['usage_group']),
            'bo_bindings': json.dumps([
                {'bo_id': 'usage_group', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'usage_group:create',
                'usage_group:read',
                'usage_group:update',
                'usage_group:delete',
                'usage_group:read',
            ]),
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['usage_group'],
                'message': '建议分配条件更新组数据权限'
            })
        },
        {
            # [SALES-ORDER 2026-10-25] 销售域顶层分组容器 —— 无页面、无路径, 仅承载子菜单
            #   与迁移 v121 的声明保持一致; 缺本声明时步骤 7.6 会在启动时把该手工菜单
            #   当冗余删除 (同 payment_term / incoterm / attribute 的历史踩坑)。
            'menu_code': 'sales',
            'menu_name': '销售',
            'menu_path': '',
            'icon': 'Tickets',
            'color': '#f59e0b',
            'sort_order': 30,
            'parent_menu': '',
            # [v257 CHECK] 顶层分组容器统一用 multi_object_hub（同 user-permission / 库存域），
            #   空串不在 menus.page_type 的枚举 CHECK 内，会在启动同步时触发 IntegrityError。
            'page_type': 'multi_object_hub',
            'primary_object_type': '',
            'object_types': json.dumps([]),
            'bo_bindings': json.dumps([]),
            'required_permissions': json.dumps([]),
            'description': '销售域：销售订单及其后续履约单据',
            'show_in_sidebar': 1,
            'data_permission_hint': json.dumps({})
        },
        {
            # [SALES-ORDER 2026-10-25] 销售订单 —— 抬头 + 可编辑行子表 (波次 0)
            #   权限码取自 permissions 表实际值 `{bo}:{bo}_{action}` (双段式),
            #     与 menu_auto_generator._derive_permissions_from_bindings 口径一致.
            #   show_in_sidebar=0: 随父分组在侧边栏展开可见, 不进 landing 卡片区.
            'menu_code': 'sales-order-management',
            'menu_name': '销售订单',
            'menu_path': '/sales-orders',
            'icon': 'List',
            'color': '#f59e0b',
            'sort_order': 1,
            'parent_menu': 'sales',
            'page_type': 'object_list',
            'primary_object_type': 'sales_order',
            'object_types': json.dumps(['sales_order']),
            'bo_bindings': json.dumps([
                {'bo_id': 'sales_order', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'sales_order:create',
                'sales_order:read',
                'sales_order:update',
                'sales_order:delete',
                'sales_order:read',
            ]),
            'description': '销售订单：抬头 + 可编辑行子表，按销售组织做数据范围',
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['sales_order'],
                'message': '建议分配销售订单数据权限（按销售组织）'
            })
        },
        {
            # [PROJECT-P1 2026-11-01] 项目 —— 商务层归集对象（v172 交付）,
            #   与 v172__project_object_p1 的菜单声明保持一致; 缺本声明时步骤 7.6
            #   会把该手工菜单当冗余删除 (项目入口随之消失)。
            'menu_code': 'project-management',
            'menu_name': '项目',
            'menu_path': '/projects',
            'icon': 'Folder',
            'color': '#8b5cf6',
            'sort_order': 2,
            'parent_menu': 'sales',
            'page_type': 'object_list',
            'primary_object_type': 'project',
            'object_types': json.dumps(['project']),
            'bo_bindings': json.dumps([
                {'bo_id': 'project', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'project:create',
                'project:read',
                'project:update',
                'project:delete',
                'project:read',
            ]),
            'description': '项目：商务层归集对象，挂载销售订单 / 订单行 / 计划行',
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['project'],
                'message': '项目暂不进入权限维度链（D8），沿用业务实体（org）维度'
            })
        },
        {
            # [PROJECT-P15 2026-11-01] 项目活动 —— 计划层 WBS 节点（v179 交付）,
            #   与 v179__project_task_p15 的菜单声明保持一致; 缺本声明时步骤 7.6
            #   会把该手工菜单当冗余删除 (计划层入口随之消失)。
            'menu_code': 'project-task',
            'menu_name': '项目活动',
            'menu_path': '/project-tasks',
            'icon': 'ListChecks',
            'color': '#8b5cf6',
            'sort_order': 3,
            'parent_menu': 'sales',
            'page_type': 'object_list',
            'primary_object_type': 'project_task',
            'object_types': json.dumps(['project_task']),
            'bo_bindings': json.dumps([
                {'bo_id': 'project_task', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'project_task:create',
                'project_task:read',
                'project_task:update',
                'project_task:delete',
            ]),
            'description': '项目活动：计划层 WBS 节点（阶段 / 工作包 / 活动），只产需求不产动作',
            'show_in_sidebar': 1,
            'data_permission_hint': json.dumps({
                'resource_types': ['project'],
                'message': '项目活动沿用项目的业务实体（org）数据权限口径'
            })
        },
        {
            # [PROJECT-G14 2026-11-01] 工时记录 —— 项目侧 G14（v182 交付）,
            #   与 v182__time_entry_labor_view 的菜单声明保持一致; 缺本声明时步骤 7.6
            #   会把该手工菜单当冗余删除 (工时录入入口随之消失)。
            'menu_code': 'time-entry',
            'menu_name': '工时记录',
            'menu_path': '/time-entries',
            'icon': 'Clock',
            'color': '#14b8a6',
            'sort_order': 4,
            'parent_menu': 'sales',
            'page_type': 'object_list',
            'primary_object_type': 'time_entry',
            'object_types': json.dumps(['time_entry']),
            'bo_bindings': json.dumps([
                {'bo_id': 'time_entry', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'project:time_entry_create',
                'project:time_entry_read',
                'project:time_entry_update',
                'project:time_entry_delete',
                'project:time_entry_list',
            ]),
            'description': '工时记录：资源 × 日期 × 分钟，挂项目任务 / 工单工序',
            'show_in_sidebar': 1,
            'data_permission_hint': json.dumps({
                'resource_types': ['project'],
                'message': '工时记录沿用项目的业务实体（org）数据权限口径'
            })
        },
        {
            # [ITEM-STRUCTURE 2026-10-25] 物料结构（BOM / 选配模型）—— v112 交付,
            #   与 v112__item_structure_menu 的声明保持一致; 缺本声明时步骤 7.6 会
            #   把该手工菜单当冗余删除 (BOM 页入口随之消失)。
            'menu_code': 'item-structure-management',
            'menu_name': '物料结构管理',
            'menu_path': '/item-structures',
            'icon': 'Connection',
            'color': '#0ea5e9',
            'sort_order': 83,
            'parent_menu': 'master-data',
            'page_type': 'object_list',
            'primary_object_type': 'item_structure',
            'object_types': json.dumps(['item_structure']),
            'bo_bindings': json.dumps([
                {'bo_id': 'item_structure', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'item_structure:create',
                'item_structure:read',
                'item_structure:update',
                'item_structure:delete',
                'item_structure:read',
            ]),
            'description': '物料结构（BOM / 选配模型）：按物料、用途、替代结构与版本维护组件行',
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['item_structure'],
                'message': '建议分配物料结构数据权限'
            })
        },
        {
            # [SALES-W1] 销售员 —— 主数据组
            #   与 v127__salesperson_and_assignment 的声明保持一致；缺本声明时
            #   步骤 7.6 会把该手工菜单当冗余删除（销售员页入口随之消失）。
            'menu_code': 'salesperson-list',
            'menu_name': '销售员',
            'menu_path': '/salespersons',
            'icon': 'List',
            'color': '#0ea5e9',
            'sort_order': 84,
            'parent_menu': 'master-data',
            'page_type': 'object_list',
            'primary_object_type': 'salesperson',
            'object_types': json.dumps(['salesperson']),
            'bo_bindings': json.dumps([
                {'bo_id': 'salesperson', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'salesperson:create',
                'salesperson:read',
                'salesperson:update',
                'salesperson:delete',
                'salesperson:read',
            ]),
            'description': '销售员字典：编码、姓名及人员 / 账号绑定',
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['salesperson'],
                'message': '建议分配销售员数据权限'
            })
        },
        {
            # [SALES-W2 2026-10-25] 销售区域 —— 主数据组
            #   与 v132__territory 的声明保持一致；缺本声明时步骤 7.6 会把该手工菜单
            #   当冗余删除（销售区域页入口随之消失）。
            #   [TER-M1 2026-10-26] 中文名收口：区域 → 销售区域（对象标识/表名/权限码不变，
            #   见 docs/superpowers/specs/2026-10-26-sales-territory-design.md §3）。
            #   [TER-M4 2026-10-26] page_type 由 object_list 改为 multi_object_hub:
            #   页面形态（左树 + 单 tab）取自 territory.yaml 的 ui_view_config.hub，
            #   与组织管理页同型（设计 §8 / D-TER-7）。
            'menu_code': 'territory-list',
            'menu_name': '销售区域',
            'menu_path': '/territories',
            'icon': 'MapLocation',
            'color': '#0ea5e9',
            'sort_order': 85,
            'parent_menu': 'master-data',
            'page_type': 'multi_object_hub',
            'primary_object_type': 'territory',
            'object_types': json.dumps(['territory']),
            'bo_bindings': json.dumps([
                {'bo_id': 'territory', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'territory:create',
                'territory:read',
                'territory:update',
                'territory:delete',
                'territory:read',
            ]),
            'description': '销售区域树：编码、名称与上级区域',
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['territory'],
                'message': '建议分配区域数据权限'
            })
        },
        {
            # [SALES-B 2026-10-26] 产品组 —— 主数据组
            #   与 v137__division 的声明保持一致；缺本声明时步骤 7.6 会把该手工菜单
            #   当冗余删除（产品组页入口随之消失）。
            'menu_code': 'division-list',
            'menu_name': '产品组',
            'menu_path': '/divisions',
            'icon': 'List',
            'color': '#0ea5e9',
            'sort_order': 86,
            'parent_menu': 'master-data',
            'page_type': 'object_list',
            'primary_object_type': 'division',
            'object_types': json.dumps(['division']),
            'bo_bindings': json.dumps([
                {'bo_id': 'division', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'division:create',
                'division:read',
                'division:update',
                'division:delete',
                'division:read',
            ]),
            'description': '产品组字典：编码、名称与启用状态',
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['division'],
                'message': '建议分配产品组数据权限'
            })
        },
        {
            # [RESOURCE-P2A 2026-11-01] 资源 —— 主数据组（v175 交付）
            #   与 v175__resource_domain_foundation 的菜单声明保持一致；缺本声明时
            #   步骤 7.6 会把该手工菜单当冗余删除（资源页入口随之消失）。
            #   权限码用双段式真实码 {bo}:{bo}_{action}，与 v175 写入的 24 条一致。
            'menu_code': 'resource-list',
            'menu_name': '资源',
            'menu_path': '/resources',
            'icon': 'Boxes',
            'color': '#0ea5e9',
            'sort_order': 87,
            'parent_menu': 'master-data',
            'page_type': 'object_list',
            'primary_object_type': 'resource',
            'object_types': json.dumps(['resource']),
            'bo_bindings': json.dumps([
                {'bo_id': 'resource', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'resource:create',
                'resource:read',
                'resource:update',
                'resource:delete',
            ]),
            'description': '资源主数据：人 / 设备 / 车辆 / 工具 / 场地 / 站点 / 外协',
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['resource'],
                'message': '建议分配资源数据权限'
            })
        },
        {
            # [RESOURCE-P2A 2026-11-01] 资源组 —— 主数据组（v175 交付）
            'menu_code': 'resource-group-list',
            'menu_name': '资源组',
            'menu_path': '/resource-groups',
            'icon': 'Network',
            'color': '#6366f1',
            'sort_order': 88,
            'parent_menu': 'master-data',
            'page_type': 'object_list',
            'primary_object_type': 'resource_group',
            'object_types': json.dumps(['resource_group']),
            'bo_bindings': json.dumps([
                {'bo_id': 'resource_group', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'resource_group:create',
                'resource_group:read',
                'resource_group:update',
                'resource_group:delete',
            ]),
            'description': '资源组：工作中心 / 班组 / 资源池 / 车队 / 场地组（多层级）',
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['resource_group'],
                'message': '建议分配资源组数据权限'
            })
        },
        {
            # [RESOURCE-P2A 2026-11-01] 技能 —— 主数据组（v175 交付）
            'menu_code': 'skill-list',
            'menu_name': '技能',
            'menu_path': '/skills',
            'icon': 'BadgeCheck',
            'color': '#10b981',
            'sort_order': 89,
            'parent_menu': 'master-data',
            'page_type': 'object_list',
            'primary_object_type': 'skill',
            'object_types': json.dumps(['skill']),
            'bo_bindings': json.dumps([
                {'bo_id': 'skill', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'skill:create',
                'skill:read',
                'skill:update',
                'skill:delete',
            ]),
            'description': '技能主数据：工种 / 认证 / 语言 / 通用素质',
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['skill'],
                'message': '建议分配技能数据权限'
            })
        },
        {
            # [RESOURCE-P2A 2026-11-01] 资源组成员 —— 主数据组（v175 交付）
            'menu_code': 'resource-group-member-list',
            'menu_name': '资源组成员',
            'menu_path': '/resource-group-members',
            'icon': 'Users',
            'color': '#f59e0b',
            'sort_order': 90,
            'parent_menu': 'master-data',
            'page_type': 'object_list',
            'primary_object_type': 'resource_group_member',
            'object_types': json.dumps(['resource_group_member']),
            'bo_bindings': json.dumps([
                {'bo_id': 'resource_group_member', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'resource_group_member:create',
                'resource_group_member:read',
                'resource_group_member:update',
                'resource_group_member:delete',
            ]),
            'description': '资源组成员关系（分配比例 / 数量 / 有效期）',
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['resource_group_member'],
                'message': '建议分配资源组成员数据权限'
            })
        },
        {
            # [RESOURCE-P2A 2026-11-01] 资源能力 —— 主数据组（v175 交付）
            'menu_code': 'resource-capability-list',
            'menu_name': '资源能力',
            'menu_path': '/resource-capabilities',
            'icon': 'Award',
            'color': '#8b5cf6',
            'sort_order': 91,
            'parent_menu': 'master-data',
            'page_type': 'object_list',
            'primary_object_type': 'resource_capability',
            'object_types': json.dumps(['resource_capability']),
            'bo_bindings': json.dumps([
                {'bo_id': 'resource_capability', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'resource_capability:create',
                'resource_capability:read',
                'resource_capability:update',
                'resource_capability:delete',
            ]),
            'description': '资源持有技能的能力记录（等级 / 有效期 / 认证）',
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['resource_capability'],
                'message': '建议分配资源能力数据权限'
            })
        },
        {
            # [RESOURCE-P2A 2026-11-01] 资源费率 —— 主数据组（v175 交付）
            'menu_code': 'resource-rate-list',
            'menu_name': '资源费率',
            'menu_path': '/resource-rates',
            'icon': 'CircleDollarSign',
            'color': '#ef4444',
            'sort_order': 92,
            'parent_menu': 'master-data',
            'page_type': 'object_list',
            'primary_object_type': 'resource_rate',
            'object_types': json.dumps(['resource_rate']),
            'bo_bindings': json.dumps([
                {'bo_id': 'resource_rate', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'resource_rate:create',
                'resource_rate:read',
                'resource_rate:update',
                'resource_rate:delete',
            ]),
            'description': '资源 / 资源组费率（用途 / 基准 / 有效期 / 优先级）',
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['resource_rate'],
                'message': '建议分配资源费率数据权限'
            })
        },
        {
            # [RESOURCE-P2B 2026-11-01] 班次 —— 主数据组（v176 交付）
            #   与 v176__resource_domain_p2b 的菜单声明保持一致；缺本声明时
            #   步骤 7.6 会把该手工菜单当冗余删除（班次页入口随之消失）。
            #   权限码用双段式真实码 {bo}:{bo}_{action}，与 v176 写入的 32 条一致。
            'menu_code': 'shift-list',
            'menu_name': '班次',
            'menu_path': '/shifts',
            'icon': 'CalendarClock',
            'color': '#0ea5e9',
            'sort_order': 93,
            'parent_menu': 'master-data',
            'page_type': 'object_list',
            'primary_object_type': 'shift',
            'object_types': json.dumps(['shift']),
            'bo_bindings': json.dumps([
                {'bo_id': 'shift', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'shift:create',
                'shift:read',
                'shift:update',
                'shift:delete',
            ]),
            'description': '班次时段模板（开始/结束/跨天/休息扣减/类型）',
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['shift'],
                'message': '建议分配班次数据权限'
            })
        },
        {
            # [RESOURCE-P2B 2026-11-01] 日历班次 —— 主数据组（v176 交付）
            'menu_code': 'calendar-shift-list',
            'menu_name': '日历班次',
            'menu_path': '/calendar-shifts',
            'icon': 'CalendarRange',
            'color': '#6366f1',
            'sort_order': 94,
            'parent_menu': 'master-data',
            'page_type': 'object_list',
            'primary_object_type': 'calendar_shift',
            'object_types': json.dumps(['calendar_shift']),
            'bo_bindings': json.dumps([
                {'bo_id': 'calendar_shift', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'calendar_shift:create',
                'calendar_shift:read',
                'calendar_shift:update',
                'calendar_shift:delete',
            ]),
            'description': '日历 × 星期掩码 × 班次（产能系数 / 同日多班排序）',
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['calendar_shift'],
                'message': '建议分配日历班次数据权限'
            })
        },
        {
            # [RESOURCE-P2B 2026-11-01] 作业定义 —— 主数据组（v176 交付）
            'menu_code': 'work-definition-list',
            'menu_name': '作业定义',
            'menu_path': '/work-definitions',
            'icon': 'ClipboardList',
            'color': '#10b981',
            'sort_order': 95,
            'parent_menu': 'master-data',
            'page_type': 'object_list',
            'primary_object_type': 'work_definition',
            'object_types': json.dumps(['work_definition']),
            'bo_bindings': json.dumps([
                {'bo_id': 'work_definition', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'work_definition:create',
                'work_definition:read',
                'work_definition:update',
                'work_definition:delete',
            ]),
            'description': '标准作业定义：工艺路线 / 服务模板（编码 + 版本唯一）',
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['work_definition'],
                'message': '建议分配作业定义数据权限'
            })
        },
        {
            # [RESOURCE-P2B 2026-11-01] 作业定义工序 —— 主数据组（v176 交付）
            'menu_code': 'work-definition-operation-list',
            'menu_name': '作业定义工序',
            'menu_path': '/work-definition-operations',
            'icon': 'ListOrdered',
            'color': '#f59e0b',
            'sort_order': 96,
            'parent_menu': 'master-data',
            'page_type': 'object_list',
            'primary_object_type': 'work_definition_operation',
            'object_types': json.dumps(['work_definition_operation']),
            'bo_bindings': json.dumps([
                {'bo_id': 'work_definition_operation', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'work_definition_operation:create',
                'work_definition_operation:read',
                'work_definition_operation:update',
                'work_definition_operation:delete',
            ]),
            'description': '作业定义下的工序（顺序 / 六类工时 / 产量倍数）',
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['work_definition_operation'],
                'message': '建议分配作业定义工序数据权限'
            })
        },
        {
            # [RESOURCE-P2B 2026-11-01] 工序资源要求 —— 主数据组（v176 交付）
            'menu_code': 'operation-resource-requirement-list',
            'menu_name': '工序资源要求',
            'menu_path': '/operation-resource-requirements',
            'icon': 'Users',
            'color': '#8b5cf6',
            'sort_order': 97,
            'parent_menu': 'master-data',
            'page_type': 'object_list',
            'primary_object_type': 'operation_resource_requirement',
            'object_types': json.dumps(['operation_resource_requirement']),
            'bo_bindings': json.dumps([
                {'bo_id': 'operation_resource_requirement', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'operation_resource_requirement:create',
                'operation_resource_requirement:read',
                'operation_resource_requirement:update',
                'operation_resource_requirement:delete',
            ]),
            'description': '工序需要的资源组/资源、角色、数量与技能等级',
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['operation_resource_requirement'],
                'message': '建议分配工序资源要求数据权限'
            })
        },
        {
            # [RESOURCE-P2B 2026-11-01] 资源产能 —— 主数据组（v176 交付）
            'menu_code': 'resource-capacity-list',
            'menu_name': '资源产能',
            'menu_path': '/resource-capacities',
            'icon': 'Gauge',
            'color': '#06b6d4',
            'sort_order': 98,
            'parent_menu': 'master-data',
            'page_type': 'object_list',
            'primary_object_type': 'resource_capacity',
            'object_types': json.dumps(['resource_capacity']),
            'bo_bindings': json.dumps([
                {'bo_id': 'resource_capacity', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'resource_capacity:create',
                'resource_capacity:read',
                'resource_capacity:update',
                'resource_capacity:delete',
            ]),
            'description': '资源 / 资源组的多口径产能（口径 + 单位 + 日产能 + 有效性）',
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['resource_capacity'],
                'message': '建议分配资源产能数据权限'
            })
        },
        {
            # [RESOURCE-P2B 2026-11-01] 资源分配 —— 主数据组（v176 交付）
            'menu_code': 'resource-assignment-list',
            'menu_name': '资源分配',
            'menu_path': '/resource-assignments',
            'icon': 'CalendarCheck',
            'color': '#ef4444',
            'sort_order': 99,
            'parent_menu': 'master-data',
            'page_type': 'object_list',
            'primary_object_type': 'resource_assignment',
            'object_types': json.dumps(['resource_assignment']),
            'bo_bindings': json.dumps([
                {'bo_id': 'resource_assignment', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'resource_assignment:create',
                'resource_assignment:read',
                'resource_assignment:update',
                'resource_assignment:delete',
            ]),
            'description': '工单工序的资源分配（资源 + 计划时间窗 + 计划量 + 状态）',
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['resource_assignment'],
                'message': '建议分配资源分配数据权限'
            })
        },
        {
            # [RESOURCE-P2B 2026-11-01] 资源区域分配 —— 主数据组（v176 交付）
            'menu_code': 'resource-territory-assignment-list',
            'menu_name': '资源区域分配',
            'menu_path': '/resource-territory-assignments',
            'icon': 'MapPin',
            'color': '#22c55e',
            'sort_order': 100,
            'parent_menu': 'master-data',
            'page_type': 'object_list',
            'primary_object_type': 'resource_territory_assignment',
            'object_types': json.dumps(['resource_territory_assignment']),
            'bo_bindings': json.dumps([
                {'bo_id': 'resource_territory_assignment', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'resource_territory_assignment:create',
                'resource_territory_assignment:read',
                'resource_territory_assignment:update',
                'resource_territory_assignment:delete',
            ]),
            'description': '资源/资源组的服务区域覆盖（区域 + 覆盖级别 + 生效区间）',
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['resource_territory_assignment'],
                'message': '建议分配资源区域分配数据权限'
            })
        },
        {
            # [RESOURCE-P2C 2026-11-01] 资源可用性例外 —— 主数据组（v180 交付）
            'menu_code': 'resource-availability-list',
            'menu_name': '资源可用性例外',
            'menu_path': '/master-data/resource-availability',
            'icon': 'Clock',
            'color': '#f97316',
            'sort_order': 101,
            'parent_menu': 'master-data',
            'page_type': 'object_list',
            'primary_object_type': 'resource_availability',
            'object_types': json.dumps(['resource_availability']),
            'bo_bindings': json.dumps([
                {'bo_id': 'resource_availability', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'resource_availability:create',
                'resource_availability:read',
                'resource_availability:update',
                'resource_availability:delete',
            ]),
            'description': '资源可用性例外（加班 / 请假 / 检修的绝对时间窗 + 来源）',
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['resource_availability'],
                'message': '建议分配资源可用性例外数据权限'
            })
        },
        {
            # [RESOURCE-P3 2026-11-01] 员工 —— 主数据组（v185 交付）
            # employee_shift_assignment 是关系对象 ⇒ 不做独立菜单（收进员工详情页分区）
            # [v501 2026-12-11] 分层归位后实际挂 hr-core（人事管理），sort 10 置顶：
            #   员工是主体实体，须先于岗位/职族/职级等主数据出现
            'menu_code': 'employee-list',
            'menu_name': '员工',
            'menu_path': '/master-data/employee',
            'icon': 'User',
            'color': '#0ea5e9',
            'sort_order': 10,
            'parent_menu': 'master-data',
            'page_type': 'object_list',
            'primary_object_type': 'employee',
            'object_types': json.dumps(['employee']),
            'bo_bindings': json.dumps([
                {'bo_id': 'employee', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete', 'list']},
            ]),
            'required_permissions': json.dumps([
                'employee:create',
                'employee:read',
                'employee:update',
                'employee:delete',
            ]),
            'description': '员工薄主数据（雇佣组织 / 地点 / 岗位 / 在职区间）',
            'show_in_sidebar': 0,
            'data_permission_hint': json.dumps({
                'resource_types': ['employee'],
                'message': '建议分配员工数据权限'
            })
        },
        # [v632 2026-12-20] L5 质量检验菜单（quality-characteristics /
        #   quality-inspection-plans / quality-inspections）由 migration v632 建行并登记
        #   在 MIGRATION_OWNED_MENUS 保留名单，不再在本脚本重复定义旧 inspection* 菜单。
        {
            # [SIGNATURE-UI 2026-12-03] 电子签署请求列表 —— signature_request 为
            #   skip_generic_api 对象，通用 object_list 页不可用；本入口指向独立
            #   前端页 /signature-requests（数据走 /api/v1/signature_requests）。
            #   菜单分层（L1 平台集成）会自动把本项挂到 platform-integration 下。
            'menu_code': 'signature-requests',
            'menu_name': '电子签署',
            'menu_path': '/signature-requests',
            'icon': 'DocumentChecked',
            'color': '#0ea5e9',
            'sort_order': 200,
            'parent_menu': 'platform-integration',
            'page_type': 'custom_page',
            'primary_object_type': '',
            'object_types': json.dumps([]),
            'bo_bindings': json.dumps([]),
            'required_permissions': json.dumps(['signature_request:read']),
            'description': '电子签署：签署请求列表与签署件预览',
            'show_in_sidebar': 1,
            'data_permission_hint': json.dumps({})
        },
        # ── [SASS B4 2026-12-29] 评估域 3 条菜单（YAML 声明 → system_menus）──
        {
            'menu_code': 'evaluation-templates',
            'menu_name': '评估模板',
            'menu_path': '/evaluation-templates',
            'icon': 'ClipboardList',
            'color': '#6366f1',
            'sort_order': 80,
            'parent_menu': 'master-data',
            'page_type': 'object_list',
            'primary_object_type': 'evaluation_template',
            'object_types': json.dumps(['evaluation_template']),
            'bo_bindings': json.dumps([
                {'bo_id': 'evaluation_template', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete',
                                     'list', 'publish', 'retire']},
            ]),
            'required_permissions': json.dumps([
                'evaluation_template:read',
                'evaluation_template:create',
                'evaluation_template:update',
                'evaluation_template:delete',
                'evaluation_template:publish',
                'evaluation_template:retire',
            ]),
            'description': '通用绩效评估模板（指标 / 权重 / 分类方案）',
            'show_in_sidebar': 1,
            'data_permission_hint': json.dumps({
                'resource_types': ['evaluation_template'],
                'message': '建议分配评估模板数据权限'
            })
        },
        {
            'menu_code': 'evaluation-plans',
            'menu_name': '评估计划',
            'menu_path': '/evaluation-plans',
            'icon': 'CalendarClock',
            'color': '#0ea5e9',
            'sort_order': 81,
            'parent_menu': 'master-data',
            'page_type': 'object_list',
            'primary_object_type': 'evaluation_plan',
            'object_types': json.dumps(['evaluation_plan']),
            'bo_bindings': json.dumps([
                {'bo_id': 'evaluation_plan', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete',
                                     'list', 'run', 'score', 'submit',
                                     'approve', 'close', 'cancel']},
            ]),
            'required_permissions': json.dumps([
                'evaluation_plan:read',
                'evaluation_plan:create',
                'evaluation_plan:update',
                'evaluation_plan:delete',
                'evaluation_plan:run',
                'evaluation_plan:score',
                'evaluation_plan:submit',
                'evaluation_plan:approve',
                'evaluation_plan:close',
                'evaluation_plan:cancel',
            ]),
            'description': '绩效评估计划（范围 / 周期 / 生命周期）',
            'show_in_sidebar': 1,
            'data_permission_hint': json.dumps({
                'resource_types': ['evaluation_plan'],
                'message': '建议分配评估计划数据权限'
            })
        },
        {
            'menu_code': 'evaluation-results',
            'menu_name': '评估结果',
            'menu_path': '/evaluation-results',
            'icon': 'FileBarChart',
            'color': '#10b981',
            'sort_order': 82,
            'parent_menu': 'master-data',
            'page_type': 'object_list',
            'primary_object_type': 'evaluation_result',
            'object_types': json.dumps(['evaluation_result']),
            'bo_bindings': json.dumps([
                {'bo_id': 'evaluation_result', 'role': 'primary',
                 'include_actions': ['create', 'read', 'update', 'delete',
                                     'list', 'confirm', 'supersede']},
            ]),
            'required_permissions': json.dumps([
                'evaluation_result:read',
                'evaluation_result:create',
                'evaluation_result:update',
                'evaluation_result:delete',
                'evaluation_result:confirm',
                'evaluation_result:supersede',
            ]),
            'description': '绩效评估结果（得分 / 等级 / 确认）',
            'show_in_sidebar': 1,
            'data_permission_hint': json.dumps({
                'resource_types': ['evaluation_result'],
                'message': '建议分配评估结果数据权限'
            })
        },
    ]

    # ========== 菜单展示字段：YAML 单一事实（S4） ==========
    # 集成模块三项菜单的 label/route/icon/color/sort/parent 由 meta/schemas/*.yaml 的
    # ui_view_config.menu 覆盖；本脚本只保留权限码与页面结构声明。
    # 解析放在下方「声明哈希守卫」命中（声明有变化）时才执行：未变化时该解析
    # 实测约 4.4s（78 个文件），而解析结果只用于步骤 5/6 的 UPSERT。

    # ========== 平台模块门控（meta/core/platform_modules.py） ==========
    # party 轴（party / party_group / party_relation 三个 tab 的 /party hub）依赖 org
    # 承载 BU/LE 业务职能（org_functions）——仅业务部署（xAPP）成立。BIP 应用架构管理
    # 部署下 org 是应用架构节点，须设 DISABLED_PLATFORM_MODULES=party：
    # 不种入菜单 ⇒ /party 为菜单驱动路由（dynamicRoutes 的 multi_object_hub），入口随之缺席。
    # 本脚本可脱离应用独立执行，故直接读环境变量，不 import meta 包。
    _disabled_modules = {
        part.strip()
        for part in (os.environ.get('DISABLED_PLATFORM_MODULES') or '').split(',')
        if part.strip()
    }
    _party_enabled = 'party' not in _disabled_modules
    if not _party_enabled:
        system_menus = [m for m in system_menus if m.get('menu_code') != 'party-management']

    # ========== 步骤4.5：清理已废弃菜单 ==========
    # [三 tab 2026-10-17] party-relation-management 下架: 往来单位关系收入
    #   party-management 的第三 tab（形态取自 party.yaml 的 ui_view_config.hub），不再作平级入口。
    #   此处 DELETE 而非置 is_active=0 —— 该菜单是手工声明行 (非自动生成),
    #   且步骤5/6 的 UPSERT 会把声明行强制 is_active=1, 留在库里反而会被重新激活。
    # [CAL-MOMP 2026-10-23] calendar_day-list 下架: 日历例外日收入 calendar-list 的
    #   第二个 tab（形态取自 calendar.yaml 的 ui_view_config.hub），不再作平级入口。
    #   删除理由同上。
    deprecated_codes = ['product-version', 'party-relation-management',
                        'calendar_day-list']
    # 模块关闭时同时回收存量声明行：步骤5/6 的 UPSERT 只写不删，留库会被强制 is_active=1
    # 重新激活（同 party-relation-management 的处理口径）。
    if not _party_enabled:
        deprecated_codes.append('party-management')
    for code in deprecated_codes:
        cursor.execute("DELETE FROM menus WHERE menu_code = ?", [code])
        cursor.execute("DELETE FROM menu_permissions WHERE menu_code = ?", [code])
    conn.commit()

    # ========== 声明哈希守卫（P0-5） ==========
    # 步骤 5/6/6.5 是纯声明收敛（system_menus + meta/schemas/*.yaml → DB）：
    # 输入未变时重复 UPSERT 与解析 213 个 yaml 只会得到相同结果。
    # 声明变更（含 DISABLED_PLATFORM_MODULES 切换）⇒ 哈希失配 ⇒ 回退到原全量同步。
    # 步骤 7.5/7.6/7.7/7.8 不受守卫影响：它们处理 DB 侧状态（stale 清理、角色
    #   权限展开），新增角色或权限定义后必须每次重新展开。
    # 注意：hash 在「yaml 展示字段覆盖之前」计算 —— 命中的输入是代码常量 +
    #   meta/schemas/*.yaml 原始字节，yaml 改动必然体现在字节哈希里。
    schemas_dir = _schemas_dir()
    _ensure_guard_table(cursor)
    declaration_hash = _compute_declaration_hash(system_menus, schemas_dir)
    cursor.execute(
        "SELECT guard_value FROM menu_sync_guard WHERE guard_key = 'menu_declaration'"
    )
    guard_row = cursor.fetchone()
    declaration_unchanged = bool(guard_row and guard_row[0] == declaration_hash)
    if declaration_unchanged:
        print(f"\n[守卫] 菜单声明未变化 (sha256={declaration_hash[:12]}...)，"
              "跳过步骤 5/6/6.5 全量同步")
    else:
        print(f"\n[守卫] 菜单声明有变化或无记录 (sha256={declaration_hash[:12]}...)，执行全量同步")
        # 展示字段只在声明变化时需要：yaml 原始字节已计入 hash，yaml 改动必然
        # 走本分支，未变化时不必再解析 78 个文件。
        _apply_yaml_menu_declarations(system_menus)
    # 声明未变化时三个同步循环遍历空列表（保留原有打印与汇总结构）
    sync_menus = [] if declaration_unchanged else system_menus

    # ========== 步骤5：写入/更新 menu_permissions 表（权限） ==========
    # [V007.49-A] 增量更新：每次启动都会 UPSERT，触发条件由 7.5 检测权限变更日志输出
    print("\n[步骤5] 同步 menu_permissions 表...")
    perm_new = 0
    perm_updated = 0
    for menu in sync_menus:
        cursor.execute(
            "SELECT menu_code, required_permissions FROM menu_permissions WHERE menu_code = ?",
            [menu['menu_code']]
        )
        existing = cursor.fetchone()
        if existing:
            old_perms_str = existing[1]
            old_perms = set(json.loads(old_perms_str) if old_perms_str else [])
            # [FIX 2026-10-11] 声明侧的值是 json.dumps 的字符串, 必须先 loads 再取集合。
            # 原写法 set(menu['required_permissions']) 直接对字符串取集合, 得到的是
            # 字符集合 {' ', '"', ',', ...} 而非权限码, 使 added 恒为噪声、
            # [UPDATE] perm 行打印出 "+17 perms: [' ', '"', ...]" 这类假增量。
            # 此前未暴露是因为所有菜单的声明与库中已有值恰好相同 => added 恒为空集;
            # 新增菜单 (party / party_relation) 一进来就现形。
            new_perms = set(json.loads(menu['required_permissions']))
            added = new_perms - old_perms
            cursor.execute("""
                UPDATE menu_permissions SET
                    menu_name = ?, menu_path = ?,
                    required_permissions = ?, parent_menu = ?,
                    icon = ?, sort_order = ?, is_active = 1,
                    data_permission_hint = ?
                WHERE menu_code = ?
            """, [
                menu['menu_name'],
                menu['menu_path'],
                menu['required_permissions'],
                menu.get('parent_menu'),
                menu.get('icon'),
                menu['sort_order'],
                menu.get('data_permission_hint'),
                menu['menu_code'],
            ])
            if added:
                print(f"  [UPDATE] perm: {menu['menu_name']} (+{len(added)} perms: {sorted(added)})")
                perm_updated += 1
            else:
                print(f"  [SKIP]   perm: {menu['menu_name']} (无变化)")
        else:
            cursor.execute("""
                INSERT INTO menu_permissions
                (menu_code, menu_name, menu_path, required_permissions, required_any_permission,
                 parent_menu, icon, sort_order, is_active, data_permission_hint)
                VALUES (?, ?, ?, ?, 0, ?, ?, ?, 1, ?)
            """, [
                menu['menu_code'],
                menu['menu_name'],
                menu['menu_path'],
                menu['required_permissions'],
                menu.get('parent_menu'),
                menu.get('icon'),
                menu['sort_order'],
                menu.get('data_permission_hint')
            ])
            print(f"  [NEW]    perm: {menu['menu_name']} ({menu['menu_code']})")
            perm_new += 1
    print(f"  [SUMMARY] menu_permissions: +{perm_new} 新增, ~{perm_updated} 更新")

    # ========== 步骤6：同步 menus 导航表（每次启动 UPSERT） ==========
    # [V007.49-A] 增量更新：每次启动都同步 bo_bindings 等关键字段
    print("\n[步骤6] 同步 menus 导航表...")
    nav_new = 0
    nav_updated = 0
    for menu in sync_menus:
        cursor.execute(
            "SELECT menu_code, bo_bindings FROM menus WHERE menu_code = ?",
            [menu['menu_code']]
        )
        existing = cursor.fetchone()
        if existing:
            old_bindings = existing[1]
            new_bindings = json.dumps(menu.get('bo_bindings', '[]'), ensure_ascii=False)
            bindings_changed = old_bindings != new_bindings
            cursor.execute("""
                UPDATE menus SET
                    menu_name = ?, menu_path = ?, page_type = ?,
                    primary_object_type = ?, object_types = ?,
                    bo_bindings = ?, required_permissions = ?,
                    parent_menu = ?, icon = ?, color = ?,
                    description = ?, sort_order = ?, show_in_sidebar = ?
                WHERE menu_code = ?
            """, [
                menu['menu_name'],
                menu['menu_path'],
                menu.get('page_type', 'custom_page'),
                menu.get('primary_object_type', ''),
                menu.get('object_types', '[]'),
                menu.get('bo_bindings', '[]'),
                menu['required_permissions'],
                menu.get('parent_menu', ''),
                menu.get('icon', ''),
                menu.get('color', ''),
                menu.get('description', ''),
                menu['sort_order'],
                # [MD-MENU 2026-10-11] 同 INSERT 分支: 未声明时为 1, 与历史行一致
                menu.get('show_in_sidebar', 1),
                menu['menu_code'],
            ])
            if bindings_changed:
                print(f"  [UPDATE] nav:  {menu['menu_name']} (bo_bindings changed)")
                nav_updated += 1
            else:
                print(f"  [SKIP]   nav:  {menu['menu_name']}")
        else:
            cursor.execute("""
                INSERT INTO menus
                (menu_code, menu_name, menu_path, page_type, object_types,
                 primary_object_type, bo_bindings, required_permissions,
                 parent_menu, icon, color, description,
                 sort_order, is_active, show_in_sidebar, auto_generated)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, 0)
            """, [
                menu['menu_code'],
                menu['menu_name'],
                menu['menu_path'],
                menu.get('page_type', 'custom_page'),
                menu.get('object_types', '[]'),
                menu.get('primary_object_type', ''),
                menu.get('bo_bindings', '[]'),
                menu['required_permissions'],
                menu.get('parent_menu', ''),
                menu.get('icon', ''),
                menu.get('color', ''),
                menu.get('description', ''),
                menu['sort_order'],
                # [MD-MENU 2026-10-11] 子菜单声明 show_in_sidebar: 0 时按 0 落库
                #   (默认 1, 与历史行为一致; 仅 master-data 组的客户/供应商档案显式声明 0)
                menu.get('show_in_sidebar', 1),
            ])
            print(f"  [NEW]    nav:  {menu['menu_name']} ({menu['menu_code']})")
            nav_new += 1
    print(f"  [SUMMARY] menus: +{nav_new} 新增, ~{nav_updated} 更新")

    # ========== 步骤6.5: yaml import_export → menu bo_bindings 自动对齐 ==========
    # [H14.1] 单一事实源同步: 从 meta/schemas/*.yaml 读 import_export.import_enabled /
    # export_enabled, 自动补全到 menus.bo_bindings 对应 BO 的 include_actions.
    # 不删除人工显式声明 (yaml 未配但 menu 声明), 用 [KEEP] 日志标记.
    print("\n[步骤6.5] 对齐 yaml import_export → menu bo_bindings ...")
    yaml_action_map = {}  # bo_id -> {'import': bool, 'export': bool}
    # [守卫] 声明未变化时 yaml 已在上面的哈希阶段以 raw 字节读过，无需再解析
    for yaml_path in ([] if declaration_unchanged else glob.glob(os.path.join(schemas_dir, '*.yaml'))):
        try:
            with open(yaml_path, 'r', encoding='utf-8') as f:
                data = yaml.safe_load(f)
        except Exception as e:
            print(f"  [WARN] 解析失败 {os.path.basename(yaml_path)}: {e}")
            continue
        if not data or 'id' not in data:
            continue
        ie = data.get('import_export')
        if not ie:
            continue
        bo_id = data['id']
        yaml_action_map[bo_id] = {
            'import': bool(ie.get('import_enabled', False)),
            'export': bool(ie.get('export_enabled', False)),
        }

    align_total = 0
    keep_total = 0
    for menu in sync_menus:
        menu_code = menu['menu_code']
        # 从 DB 读最新 bo_bindings (步骤 6 UPSERT 后)
        cursor.execute("SELECT bo_bindings FROM menus WHERE menu_code = ?", [menu_code])
        row = cursor.fetchone()
        if not row or not row[0]:
            continue
        try:
            bindings = json.loads(row[0])
        except Exception:
            continue
        if not bindings:
            continue
        menu_dirty = False
        for b in bindings:
            bo_id = b.get('bo_id')
            if not bo_id:
                continue
            include_actions = b.get('include_actions', [])
            # 1) 从 yaml 派生 import/export
            yaml_acts = yaml_action_map.get(bo_id)
            if yaml_acts:
                for act_key, enabled in yaml_acts.items():
                    if enabled and act_key not in include_actions:
                        include_actions.append(act_key)
                        print(f"  [ALIGN] {menu_code}/{bo_id}: +{act_key}")
                        align_total += 1
                        menu_dirty = True
            # 2) 反向 KEEP: yaml 未配 export/import 但 menu 显式声明, 保留 (人工意图)
            for act_key in ('export', 'import'):
                if act_key in include_actions:
                    if not yaml_acts or not yaml_acts.get(act_key):
                        keep_total += 1
                        # 不打日志避免噪音, 仅在最终统计报告
        if menu_dirty:
            cursor.execute(
                "UPDATE menus SET bo_bindings = ? WHERE menu_code = ?",
                [json.dumps(bindings, ensure_ascii=False), menu_code]
            )
    if align_total == 0 and keep_total == 0:
        print("  [OK] 无需对齐 (yaml ↔ menu 已一致)")
    else:
        print(f"  [OK] 对齐完成: +{align_total} 个独立动作, 保留 {keep_total} 个人工显式声明")

    print("\n[步骤7] 验证初始化结果...")

    cursor.execute("SELECT COUNT(*) FROM menus")
    nav_count = cursor.fetchone()[0]
    print(f"  menus 导航表: {nav_count} 条")

    cursor.execute("SELECT COUNT(*) FROM menu_permissions")
    perm_count = cursor.fetchone()[0]
    print(f"  menu_permissions 权限表: {perm_count} 条")

    cursor.execute("""
        SELECT menu_name, page_type, primary_object_type, parent_menu
        FROM menus ORDER BY sort_order
    """)
    menus = cursor.fetchall()

    print("\n  菜单列表 (page_type):")
    for name, page_type, primary_obj, parent in menus:
        indent = "  " if parent else ""
        print(f"    {indent}- {name} [{page_type}] {primary_obj or ''}")

    conn.commit()

    # ========== 步骤7.5：清理 menu_permissions 表中不属于白名单的条目 ==========
    # [FIX 2026-11-01] 迁移拥有的菜单不在此脚本声明（由 migration 建/维护），
    #   若按本脚本白名单清理，每次 init（含测试 setup）都会把它们当 stale 删掉，
    #   收货单菜单曾因此在跑测试后被清空。下架须走 migration 置 is_active=0（见
    #   .trae/rules/scenarios/5-development/meta-menu-retirement.md），不能靠本步骤物理删除。
    #   白名单已提升为模块级 MIGRATION_OWNED_MENUS（可被测试断言）。

    print("\n[步骤7.5] 清理 menu_permissions 表冗余条目...")
    valid_perm_codes = {m['menu_code'] for m in system_menus}
    valid_perm_codes.add('task-management')
    valid_perm_codes.update(MIGRATION_OWNED_MENUS)

    cursor.execute("SELECT menu_code, menu_name FROM menu_permissions")
    all_perm_entries = cursor.fetchall()
    removed = 0
    for menu_code, menu_name in all_perm_entries:
        if menu_code not in valid_perm_codes:
            cursor.execute("DELETE FROM menu_permissions WHERE menu_code = ?", [menu_code])
            print(f"  [SYMBOL]  stale perm: {menu_name} ({menu_code})")
            removed += 1

    if removed == 0:
        print("  [OK] 无冗余条目")
    else:
        print(f"  [OK] 清理了 {removed} 条冗余菜单权限")

    # 也清理 menus 表中的冗余条目
    print("\n[步骤7.6] 清理 menus 导航表冗余条目...")
    valid_nav_codes = {m['menu_code'] for m in system_menus}
    valid_nav_codes.add('task-management')
    valid_nav_codes.add('task-definitions')
    valid_nav_codes.add('task-queues')
    valid_nav_codes.add('task-executions')
    valid_nav_codes.add('ai-async-tasks')
    valid_nav_codes.update(MIGRATION_OWNED_MENUS)

    cursor.execute("SELECT menu_code, menu_name, auto_generated FROM menus WHERE auto_generated = 0")
    all_manual_menus = cursor.fetchall()
    removed_nav = 0
    for menu_code, menu_name, _ in all_manual_menus:
        if menu_code not in valid_nav_codes:
            cursor.execute("DELETE FROM menus WHERE menu_code = ?", [menu_code])
            print(f"  [SYMBOL]  stale nav: {menu_name} ({menu_code})")
            removed_nav += 1

    if removed_nav == 0:
        print("  [OK] 无冗余条目")
    else:
        print(f"  [OK] 清理了 {removed_nav} 条冗余导航菜单")

    # ========== 步骤7.6.5：按 L0–L5 架构层归位菜单（v434） ==========
    # 顶层只保留 GROUPS 声明的分组；其余菜单 show_in_sidebar=0 并挂到所属层分组。
    # 历史聚合 hub / 示例应用 / 指向不存在 BO 的僵尸菜单置 is_active=0。
    # 必须放在 7.6 之后：分组菜单不在 system_menus，先清理再由本步骤重建。
    print("\n[步骤7.6.5] 按架构层归位菜单...")
    if _apply_menu_layering is None:
        print("  [SKIP] meta.core.menu_layering 不可用")
    else:
        layering = _apply_menu_layering(cursor)
        print("  [OK] 新建分组 %(created_groups)s / 归位 %(reparented)s / "
              "下架 %(deactivated)s" % layering)

    # ========== 步骤7.7：FR-013 轻量版 — 把菜单权限展开到角色 ==========
    # 背景 (BMRD-2026-06-14): 菜单的 required_permissions 只是元数据声明, 运行时权限
    # 检查 (permission_interceptor.py) 走 role_permissions 表, 中间链路断了导致
    # 角色访问菜单后做具体操作仍 403。修复: 把 role_menu_permissions 关联的
    # 菜单的 required_permissions 自动 grant 到 role_permissions。
    # 注: 这是 init-time 展开, 跟 SAP SU24 的"事务码 → 默认授权对象"等价。
    print("\n[步骤7.7] 展开菜单权限到角色 (FR-013 轻量版)...")
    cursor.execute("""
        SELECT rmp.permission_set_id, r.code, mp.required_permissions
        FROM permission_set_menu_permissions rmp
        JOIN permission_sets r ON r.id = rmp.permission_set_id
        JOIN menu_permissions mp ON mp.menu_code = rmp.menu_code
        WHERE r.is_active = 1
    """)
    role_menu_rows = cursor.fetchall()
    total_granted = 0
    roles_touched = 0
    for role_id, role_code, req_perms_str in role_menu_rows:
        if not req_perms_str:
            continue
        try:
            req_perms = json.loads(req_perms_str)
        except Exception:
            continue
        granted_for_role = 0
        for perm_code in req_perms:
            cursor.execute("SELECT id FROM permissions WHERE code = ?", [perm_code])
            perm_row = cursor.fetchone()
            if not perm_row:
                # 权限定义不存在, 跳过 (init_menus 会补)
                continue
            perm_id = perm_row[0]
            cursor.execute("""
                SELECT 1 FROM permission_set_permissions
                WHERE permission_set_id = ? AND permission_id = ?
            """, [role_id, perm_id])
            if cursor.fetchone():
                continue  # 已存在
            cursor.execute("""
                INSERT INTO permission_set_permissions (permission_set_id, permission_id, granted)
                VALUES (?, ?, 1)
            """, [role_id, perm_id])
            granted_for_role += 1
        if granted_for_role > 0:
            roles_touched += 1
            total_granted += granted_for_role
            rel_count = sum(1 for p in req_perms if 'relationship' in p)
            print(f"  [OK] {role_code}: +{granted_for_role} permissions (含 {rel_count} relationship)")

    if total_granted == 0:
        print("  [OK] 无需展开 (所有权限已存在)")
    else:
        print(f"  [OK] 跨 {roles_touched} 个角色共授权 {total_granted} 条 permissions")

    # ========== 步骤7.8：把核心系统菜单默认绑定到 admin 角色 ==========
    # 目的：新初始化环境 admin 开箱即可看到系统管理菜单（如 org-management），
    #   否则这些新菜单因无角色绑定而不出现在侧边栏/accessibleMenus。
    # role_menu_permissions 列: (role_id, menu_code, created_at)，无 granted 列。
    print("\n[步骤7.8] 默认绑定核心系统菜单到 admin 角色...")
    # 幂等: 仅当 admin 角色(role code='admin')存在时绑定, 不覆盖已有其他角色绑定
    admin_role = cursor.execute("SELECT id FROM permission_sets WHERE code = 'admin' AND is_active = 1 LIMIT 1").fetchone()
    if not admin_role:
        print("  [SKIP] 未找到 admin 角色 (code='admin'), 跳过默认绑定")
    else:
        admin_role_id = admin_role[0]
        bound = 0
        # 需默认对 admin 可见的系统菜单编码（新菜单在此登记）
        # [FIX 2026-09-01] 拆 3 个: 用户 / 权限集 / 组织管理
        default_admin_menus = ['user-management', 'permission-set-management', 'org-management']
        for mcode in default_admin_menus:
            # 仅当该菜单已入 menu_permissions 白名单才绑定
            if cursor.execute("SELECT 1 FROM menu_permissions WHERE menu_code = ?", [mcode]).fetchone():
                cursor.execute(
                    "INSERT OR IGNORE INTO permission_set_menu_permissions (permission_set_id, menu_code, created_at) VALUES (?,?,datetime('now'))",
                    [admin_role_id, mcode]
                )
                bound += 1
        if bound:
            print(f"  [OK] admin 角色(#{admin_role_id}) 已绑定 {bound} 个系统菜单: {default_admin_menus}")
        else:
            print("  [OK] 无需绑定")

    print("\n" + "=" * 60)
    print("[OK] 菜单权限表 & 导航表初始化完成！")
    print("=" * 60)

    # [FIX 2026-10-25] 步骤 7.5–7.8 的 DELETE / INSERT 此前从未提交:
    #   sqlite3 默认隔离级别下 DML 会开隐式事务, 而 conn.close() 会回滚未提交事务
    #   —— 导致「清理冗余菜单」「展开权限到角色」「绑定 admin 菜单」每次都只打印
    #   日志、不落库。此处统一提交, 使四步真正生效。
    # [P0-5] 全量同步完成后记录本次声明哈希（未变化时不重写同值记录）
    if not declaration_unchanged:
        cursor.execute(
            "INSERT OR REPLACE INTO menu_sync_guard (guard_key, guard_value, updated_at) "
            "VALUES ('menu_declaration', ?, datetime('now'))",
            [declaration_hash]
        )
    conn.commit()
    conn.close()


def check_menu_permissions(db_path):
    """只读体检（E1 门禁）：不重建菜单，只校验 DB 现状。

    校验项：
      1. menu_permissions 表存在
      2. 菜单 required_permissions 引用的每个码都在 permissions 表（既不 403）
      3. menu_sync_guard 的 menu_declaration 记录存在（声明同步跑过）

    返回：0 = 一致 / 1 = 不一致 / 2 = 无法检查（库或表缺失）。
    """
    if not os.path.exists(db_path):
        print(f'[check] FAIL: DB 不存在: {db_path}')
        return 2

    conn = sqlite3.connect(db_path)
    try:
        cursor = conn.cursor()
        try:
            cursor.execute('SELECT COUNT(*) FROM menu_permissions')
        except sqlite3.Error:
            print('[check] FAIL: menu_permissions 表不存在（菜单尚未初始化）')
            return 2

        stored = {row[0] for row in cursor.execute('SELECT code FROM permissions')}
        missing = []
        for menu_code, raw in cursor.execute(
                'SELECT menu_code, required_permissions FROM menu_permissions'):
            try:
                values = json.loads(raw) if raw else []
            except (TypeError, ValueError):
                values = [part.strip() for part in str(raw).split(',') if part.strip()]
            for code in values or []:
                if code and code != '*' and code not in stored:
                    missing.append(f'{menu_code} -> {code}')

        guard_table = cursor.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='menu_sync_guard'"
        ).fetchone()
        has_guard = bool(guard_table) and bool(cursor.execute(
            "SELECT 1 FROM menu_sync_guard WHERE guard_key = 'menu_declaration'").fetchone())

        print(f"[check] menu_permissions: {cursor.execute('SELECT COUNT(*) FROM menu_permissions').fetchone()[0]} 条"
              f" / permissions: {len(stored)} 条")
        if not has_guard:
            print('[check] WARN: menu_sync_guard 缺 menu_declaration 记录（声明同步未跑过）')
        if missing:
            print(f'[check] FAIL: 菜单引用但未入库 {len(missing)} 条')
            for item in missing[:50]:
                print(f'  - {item}')
            return 1
        print('[check] PASS: 菜单引用码全部已入库')
        return 0
    finally:
        conn.close()


if __name__ == '__main__':
    # [H14.1] 支持通过环境变量指定 db_path (与 server.py:455-456 行为一致)
    # 优先级: CLI 参数 > ARCH_DB_PATH > SQLITE_DB_PATH > meta/architecture.db
    # 附加: `--check` 走只读体检（不重建菜单），用于 E1 门禁/CI
    argv = [arg for arg in sys.argv[1:] if arg != '--check']
    check_only = len(argv) != len(sys.argv[1:])
    db_path = argv[0] if argv else None
    if not db_path:
        db_path = os.environ.get('ARCH_DB_PATH')
    if not db_path:
        db_path = os.environ.get('SQLITE_DB_PATH')
    if not db_path:
        db_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'architecture.db')
    print(f"数据库路径: {db_path}")
    if check_only:
        sys.exit(check_menu_permissions(db_path))
    init_menu_permissions(db_path)
