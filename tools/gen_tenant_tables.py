# -*- coding: utf-8 -*-
"""从 meta/schemas/*.yaml 生成租户表清单（B2 / WP3 单一真源）。

规则（反向默认）：
- ``tenancy: tenant``   → 租户表
- ``tenancy: exempt``   → 豁免表（沿用旧 tenant_id 语义或按 org 隔离）
- ``tenancy: shared``   → 共享表，**必须**同时写 ``tenancy_reason``
- ``tenancy: platform`` → 平台层表（元数据/权限定义等），**必须**写 ``tenancy_reason``
- 未声明 ``tenancy``    → **默认租户表**（不再默认共享）

产物：meta/core/tenant_tables_generated.py（提交到仓库，导入零解析成本）。

不变量（--check / 生成时均校验）：
- tenant/platform/exempt/shared 互斥；
- 同一 table_name 在多份 schema 中出现时分类必须一致（禁止交叉归类）；
- ``LEGACY_TENANT_TABLES`` 每项必须有 schema 或显式遗留理由
  （``LEGACY_WITHOUT_SCHEMA_REASONS``）。

用法：
    python tools/gen_tenant_tables.py            # 重新生成
    python tools/gen_tenant_tables.py --check     # 只校验，漂移则 exit 1
    python tools/gen_tenant_tables.py --check --tracked-only
        # 只扫描 git 索引内的 schema（pre-commit 用；未跟踪草稿不参与）
"""

from __future__ import annotations

import argparse
import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from meta.core import yaml_compat as yaml  # noqa: E402
SCHEMA_DIR = ROOT / 'meta' / 'schemas'
TARGET = ROOT / 'meta' / 'core' / 'tenant_tables_generated.py'
TENANCY_SOURCE = ROOT / 'meta' / 'core' / 'tenancy.py'

ALLOWED_TENANCY = {'', 'tenant', 'exempt', 'shared', 'platform'}

#: LEGACY_TENANT_TABLES 中暂无 schema 的遗留表：必须显式登记理由（只允许减少）。
LEGACY_WITHOUT_SCHEMA_REASONS = {
    'app_deployments': 'v0 遗留表，无 schema yaml，待补声明（保留 tenant_id 过滤）',
    'approval_policies': 'v0 遗留表，无 schema yaml，待补声明（保留 tenant_id 过滤）',
    'approval_policy_conditions': 'v0 遗留表，无 schema yaml，待补声明（保留 tenant_id 过滤）',
    'approval_policy_steps': 'v0 遗留表，无 schema yaml，待补声明（保留 tenant_id 过滤）',
    'migration_profiles': 'v0 遗留表，无 schema yaml，待补声明（保留 tenant_id 过滤）',
    'org_permission_sets': '运行期关联表（init_auth_tables/ensure 建表），无 schema yaml，保留 tenant_id 过滤',
    'user_permission_sets': '运行期关联表（init_auth_tables/ensure 建表），无 schema yaml，保留 tenant_id 过滤',
    '_sequences': '运行期序列表（NumberSequenceEngine 建表），无 schema yaml，保留 tenant_id 过滤',
    'access_audit_logs': '运行期访问审计表（v464 建表），无 schema yaml，保留 tenant_id 过滤',
    'doc_flow_edges': '运行期单据流边表（ensure 建表），无 schema yaml，保留 tenant_id 过滤',
    'payment_allocations': '运行期预留核销表（服务 fail-open 读取），无 schema yaml，保留 tenant_id 过滤',
}

HEADER = '''# -*- coding: utf-8 -*-
"""租户表清单（自动生成，请勿手改）。

来源：meta/schemas/*.yaml，生成器：tools/gen_tenant_tables.py
规则：未声明 tenancy 的表默认按租户表处理；shared/platform 必须写 tenancy_reason。
分类单一真源：tenancy.py 直接消费本文件的 SCHEMA_* 集合，不再维护手写平台表集合。
"""

'''


def _tracked_schema_paths():
    """返回 git 索引内的 meta/schemas/*.yaml（未跟踪草稿不参与）。"""
    import subprocess

    proc = subprocess.run(
        ['git', '-C', str(ROOT), 'ls-files', '-z', '--', 'meta/schemas/*.yaml'],
        capture_output=True, text=True)
    if proc.returncode != 0:
        raise SystemExit('[gen_tenant_tables] --tracked-only 需要 git 仓库上下文：%s'
                         % ((proc.stderr or '').strip() or 'git ls-files 失败'))
    return [ROOT / name for name in proc.stdout.split('\0') if name]


def _legacy_tenant_tables():
    """AST 读取 tenancy.py 中的 LEGACY_TENANT_TABLES（不触发模块导入）。"""
    tree = ast.parse(TENANCY_SOURCE.read_text(encoding='utf-8'))
    for node in tree.body:
        target = None
        value = None
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            value = node.value
        elif isinstance(node, ast.AnnAssign):
            target = node.target
            value = node.value
        if isinstance(target, ast.Name) and target.id == 'LEGACY_TENANT_TABLES' and value is not None:
            call = value
            if isinstance(call, ast.Call):
                items = call.args[0] if call.args else ast.Set(elts=[])
            else:
                items = call
            result = set()
            for elt in getattr(items, 'elts', []):
                if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                    result.add(elt.value)
            return result
    return set()


def collect(tracked_only: bool = False):
    tenant, exempt, shared, platform, skipped, violations, gaps = (
        set(), set(), set(), set(), [], [], []
    )
    table_kind = {}
    all_schema_tables = set()
    paths = _tracked_schema_paths() if tracked_only else sorted(SCHEMA_DIR.glob('*.yaml'))
    for path in paths:
        if path.name.startswith('_'):
            skipped.append('%s(_template)' % path.name)
            continue
        try:
            doc = yaml.safe_load(path.read_text(encoding='utf-8'))
        except Exception as e:  # noqa: BLE001 - 单个文件损坏不应中断生成
            skipped.append('%s(%s)' % (path.name, e))
            continue
        if not isinstance(doc, dict):
            skipped.append('%s(non-dict)' % path.name)
            continue
        table = doc.get('table_name')
        if not table:
            skipped.append('%s(no table_name)' % path.name)
            continue
        all_schema_tables.add(table)
        tenancy = str(doc.get('tenancy') or '').strip().lower()
        if tenancy not in ALLOWED_TENANCY:
            violations.append('%s(%s: invalid tenancy %r)' % (path.name, table, tenancy))
            continue
        # 视图必须能按 tenant_id 过滤，否则反向默认会因「缺列」静默跳过。
        # 平台级聚合视图用 tenancy: shared + tenancy_reason 显式豁免。
        if str(doc.get('object_type') or '').strip().lower() == 'view' and tenancy != 'shared':
            if 'tenant_id' not in str(doc.get('view_definition') or ''):
                gap = doc.get('tenancy_gap_reason')
                if gap:
                    gaps.append('%s: %s' % (table, gap))
                else:
                    violations.append('%s(%s)' % (path.name, table))
        kind = tenancy or 'tenant'
        previous = table_kind.get(table)
        if previous is not None and previous != kind:
            violations.append(
                '%s(%s: conflicting tenancy %s vs %s)' % (path.name, table, previous, kind)
            )
            continue
        table_kind[table] = kind
        if tenancy == 'exempt':
            exempt.add(table)
        elif tenancy == 'shared':
            if not doc.get('tenancy_reason'):
                raise SystemExit('shared table without tenancy_reason: %s' % path.name)
            shared.add(table)
        elif tenancy == 'platform':
            if not doc.get('tenancy_reason'):
                raise SystemExit('platform table without tenancy_reason: %s' % path.name)
            platform.add(table)
        else:
            tenant.add(table)

    # 不变量：四类互斥
    for a, b, na, nb in (
        (tenant, exempt, 'tenant', 'exempt'),
        (tenant, shared, 'tenant', 'shared'),
        (tenant, platform, 'tenant', 'platform'),
        (exempt, shared, 'exempt', 'shared'),
        (exempt, platform, 'exempt', 'platform'),
        (shared, platform, 'shared', 'platform'),
    ):
        overlap = a & b
        if overlap:
            violations.append('overlap %s/%s: %s' % (na, nb, sorted(overlap)))
    # 不变量：Every schema table 归类唯一（table_kind 保证同一表只进一个集合）
    classified = tenant | exempt | shared | platform
    unclassified = all_schema_tables - classified
    if unclassified:
        violations.append('unclassified schema tables: %s' % sorted(unclassified))
    # 不变量：legacy 表必须有 schema 或显式遗留理由
    if not tracked_only:
        legacy = _legacy_tenant_tables()
        missing = legacy - all_schema_tables
        unforeseen = missing - set(LEGACY_WITHOUT_SCHEMA_REASONS)
        if unforeseen:
            violations.append(
                'LEGACY_TENANT_TABLES without schema or explicit reason: %s' % sorted(unforeseen))
        stale = set(LEGACY_WITHOUT_SCHEMA_REASONS) - legacy
        if stale:
            violations.append(
                'stale LEGACY_WITHOUT_SCHEMA_REASONS (no longer in LEGACY_TENANT_TABLES): %s'
                % sorted(stale))
    if violations:
        raise SystemExit(
            'gen_tenant_tables invariant violation: ' + '; '.join(violations)
        )
    return tenant, exempt, shared, platform, skipped, gaps


def render(tenant, exempt, shared, platform):
    def block(name, values, comment):
        lines = ['%s = frozenset({  # %s' % (name, comment)]
        lines.extend('    %r,' % v for v in sorted(values))
        lines.append('})')
        return '\n'.join(lines)

    return (
        HEADER
        + block('SCHEMA_TENANT_TABLES', tenant, '显式 tenant + 未声明（默认租户）')
        + '\n\n'
        + block('SCHEMA_EXEMPT_TABLES', exempt, 'tenancy: exempt')
        + '\n\n'
        + block('SCHEMA_SHARED_TABLES', shared, 'tenancy: shared（需 tenancy_reason）')
        + '\n\n'
        + block('SCHEMA_PLATFORM_TABLES', platform, 'tenancy: platform（需 tenancy_reason）')
        + '\n'
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--tracked-only', action='store_true',
                        help='只扫描 git 索引内的 schema（未跟踪草稿不参与）')
    args = parser.parse_args()

    tenant, exempt, shared, platform, skipped, gaps = collect(tracked_only=args.tracked_only)
    content = render(tenant, exempt, shared, platform)
    for gap in gaps:
        print('[gen_tenant_tables] GAP(known debt): %s' % gap)

    if args.check:
        current = TARGET.read_text(encoding='utf-8') if TARGET.exists() else ''
        if current != content:
            print('[gen_tenant_tables] DRIFT: %s 需要重新生成' % TARGET.name)
            return 1
        print('[gen_tenant_tables] OK tenant=%d exempt=%d shared=%d platform=%d'
              % (len(tenant), len(exempt), len(shared), len(platform)))
        return 0

    TARGET.write_text(content, encoding='utf-8')
    print('[gen_tenant_tables] wrote %s tenant=%d exempt=%d shared=%d platform=%d skipped=%d'
          % (TARGET.name, len(tenant), len(exempt), len(shared), len(platform), len(skipped)))
    for item in skipped[:10]:
        print('  skipped: %s' % item)
    return 0


if __name__ == '__main__':
    sys.exit(main())
