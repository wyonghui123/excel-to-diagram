# -*- coding: utf-8 -*-
"""从 meta/schemas/*.yaml 生成租户表清单（B2）。

规则（反向默认）：
- ``tenancy: tenant``   → 租户表
- ``tenancy: exempt``   → 豁免表（沿用旧 tenant_id 语义或按 org 隔离）
- ``tenancy: shared``   → 共享表，**必须**同时写 ``tenancy_reason``
- 未声明 ``tenancy``    → **默认租户表**（不再默认共享）

产物：meta/core/tenant_tables_generated.py（提交到仓库，导入零解析成本）。

用法：
    python tools/gen_tenant_tables.py            # 重新生成
    python tools/gen_tenant_tables.py --check     # 只校验，漂移则 exit 1
    python tools/gen_tenant_tables.py --check --tracked-only
        # 只扫描 git 索引内的 schema（pre-commit 用；未跟踪草稿不参与）
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from meta.core import yaml_compat as yaml  # noqa: E402
SCHEMA_DIR = ROOT / 'meta' / 'schemas'
TARGET = ROOT / 'meta' / 'core' / 'tenant_tables_generated.py'

HEADER = '''# -*- coding: utf-8 -*-
"""租户表清单（自动生成，请勿手改）。

来源：meta/schemas/*.yaml，生成器：tools/gen_tenant_tables.py
规则：未声明 tenancy 的表默认按租户表处理；shared 必须写 tenancy_reason。
平台表在 tenancy.py 加载时被剔除（PLATFORM_TABLES 优先），本文件只记录 schema 声明结果。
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


def collect(tracked_only: bool = False):
    tenant, exempt, shared, skipped, violations, gaps = (
        set(), set(), set(), [], [], []
    )
    paths = _tracked_schema_paths() if tracked_only else sorted(SCHEMA_DIR.glob('*.yaml'))
    for path in paths:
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
        tenancy = str(doc.get('tenancy') or '').strip().lower()
        # 视图必须能按 tenant_id 过滤，否则反向默认会因「缺列」静默跳过。
        # 平台级聚合视图用 tenancy: shared + tenancy_reason 显式豁免。
        if str(doc.get('object_type') or '').strip().lower() == 'view' and tenancy != 'shared':
            if 'tenant_id' not in str(doc.get('view_definition') or ''):
                gap = doc.get('tenancy_gap_reason')
                if gap:
                    gaps.append('%s: %s' % (table, gap))
                else:
                    violations.append('%s(%s)' % (path.name, table))
        if tenancy == 'exempt':
            exempt.add(table)
        elif tenancy == 'shared':
            if not doc.get('tenancy_reason'):
                raise SystemExit('shared table without tenancy_reason: %s' % path.name)
            shared.add(table)
        else:
            tenant.add(table)
    if violations:
        raise SystemExit(
            'view without tenant_id (use tenancy: shared + tenancy_reason to opt out): '
            + ', '.join(violations)
        )
    return tenant, exempt, shared, skipped, gaps


def render(tenant, exempt, shared):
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
        + '\n'
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--tracked-only', action='store_true',
                        help='只扫描 git 索引内的 schema（未跟踪草稿不参与）')
    args = parser.parse_args()

    tenant, exempt, shared, skipped, gaps = collect(tracked_only=args.tracked_only)
    content = render(tenant, exempt, shared)
    for gap in gaps:
        print('[gen_tenant_tables] GAP(known debt): %s' % gap)

    if args.check:
        current = TARGET.read_text(encoding='utf-8') if TARGET.exists() else ''
        if current != content:
            print('[gen_tenant_tables] DRIFT: %s 需要重新生成' % TARGET.name)
            return 1
        print('[gen_tenant_tables] OK tenant=%d exempt=%d shared=%d'
              % (len(tenant), len(exempt), len(shared)))
        return 0

    TARGET.write_text(content, encoding='utf-8')
    print('[gen_tenant_tables] wrote %s tenant=%d exempt=%d shared=%d skipped=%d'
          % (TARGET.name, len(tenant), len(exempt), len(shared), len(skipped)))
    for item in skipped[:10]:
        print('  skipped: %s' % item)
    return 0


if __name__ == '__main__':
    sys.exit(main())
