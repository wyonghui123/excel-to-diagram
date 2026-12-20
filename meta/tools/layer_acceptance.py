# -*- coding: utf-8 -*-
"""分层交付验收命令集 / 检查清单统一入口（spec-layered-config-delivery §7 AI-L2）。

按 L0-L5 输出或执行 layer-aware 验收命令；测试执行统一委托
``python d:\\filework\\test.py --file ...``（禁直接 pytest）。

用法::

    python -m meta.tools.layer_acceptance --list
    python -m meta.tools.layer_acceptance --layer L0
    python -m meta.tools.layer_acceptance --layer L0 --json
    python -m meta.tools.layer_acceptance --layer L0 --run
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from meta.core.layered_delivery_contract import (
    DELIVERY_LAYER_LABELS,
    DELIVERY_LAYERS,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
_LEGACY_TEST_ENTRY = Path('d:/filework/test.py')


def _test_entry() -> Path:
    return _LEGACY_TEST_ENTRY if _LEGACY_TEST_ENTRY.exists() else (
        PROJECT_ROOT / 'scripts' / 'test_entry.py')


def _test_command(files: str) -> Dict[str, Any]:
    entry = _test_entry()
    display_entry = (
        r'd:\filework\test.py' if entry == _LEGACY_TEST_ENTRY
        else 'scripts/test_entry.py')
    return {
        'display': 'python %s --file %s' % (display_entry, files),
        'argv': [sys.executable, str(entry), '--file', files],
    }


def _python_module_command(module: str, *args: str) -> Dict[str, Any]:
    argv = [sys.executable, '-m', module, *args]
    return {'display': ' '.join(['python', '-m', module, *args]), 'argv': argv}


def _npm_command(script: str, *args: str) -> Dict[str, Any]:
    argv = ['npm', 'run', script, *args]
    return {'display': ' '.join(argv), 'argv': argv}


def _profile_entries() -> Dict[str, Dict[str, Any]]:
    return {
        'L0': {
            'name': DELIVERY_LAYER_LABELS['L0'],
            'commands': [
                _test_command(
                    'meta/tests/service/rule/test_rule_model_audit.py,'
                    'meta/tests/service/rule/test_rule_layered_phase0_guards.py'),
                _test_command(
                    'meta/tests/core/test_release_train_contract.py,'
                    'meta/tests/service/package/test_release_flag_runtime.py,'
                    'meta/tests/migrations/test_v631_feature_flag_overrides.py,'
                    'tools/tests/test_package_delivery_ops.py'),
                _python_module_command('meta.tools.schema_lint'),
                _python_module_command(
                    'meta.tools.metadata_gate', '--steps',
                    'sync_schema_sqlite,sync_schema_pg,migration_equivalence'),
                _python_module_command(
                    'meta.tools.rule_model_audit', '--strict'),
                _npm_command('lint'),
            ],
            'checklist': [
                '单测/契约通过（统一入口 test.py --file）',
                'schema lint 与 SQLite/PG snapshot 无漂移',
                'migration roundtrip/equivalence 通过',
                'rule_model_audit --strict：error_count=0、warning_count=0',
                '前端 lint / 相关 vitest 通过（触及前端时）',
                '无越层 import/写表，无第二份 owner 词表/字段清单',
            ],
            'note': 'L0 变更走环境级发布（staging_round/release_gate）。',
        },
        'L1': {
            'name': DELIVERY_LAYER_LABELS['L1'],
            'commands': [
                _test_command(
                    'meta/tests/service/rule/test_rule_m9c0_package_owner.py,'
                    'meta/tests/service/rule/test_rule_m9_bundle_contracts.py,'
                    'meta/tests/service/package/test_extension_package_contract.py,'
                    'meta/tests/service/package/test_upgrade_preview_contract.py,'
                    'meta/tests/service/package/test_rule_package_delivery_service.py,'
                    'meta/tests/service/package/test_extension_package_install_runtime.py,'
                    'meta/tests/api/test_extension_package_install_api.py,'
                    'meta/tests/migrations/test_v630_extension_package_installations.py,'
                    'meta/tests/service/doc_flow/test_doc_conversion_contract.py'),
                _python_module_command(
                    'meta.tools.rule_model_audit', '--checks',
                    'layered_delivery,doc_ssot,metadata_driven', '--strict'),
            ],
            'checklist': [
                '扩展包 manifest 确定性（zip + canonical JSON + MANIFEST.sha256）',
                '依赖/环/版本/命名空间/签名校验与 fail-closed',
                '升级默认保留租户覆盖与新增，不删除；显式 revert/delete 走审批',
                '物理子包显式拆分（配置基线 / code_extension / seed 引用）',
                '租户覆盖不回写扩展包；包/租户隔离（CD-4 运行时已启用）',
            ],
            'note': ('CD-4/CD-5/CD-6 运行时已落（账本/plan/apply/export/UI 最小页签）；'
                     'AI-L6 契约、虚拟分发仿真与 AI-L6r 完整运行时（extension_package_installations '
                     '安装态/升级/回滚/push 白名单/生命周期，v630）已落。'),
        },
        'L2': {
            'name': DELIVERY_LAYER_LABELS['L2'],
            'commands': [
                _test_command(
                    'meta/tests/service/rule/test_rule_m9b_custom_fields.py,'
                    'meta/tests/service/rule/test_rule_m10b0_field_policy_contract.py,'
                    'meta/tests/service/package/test_customizing_package_contract.py,'
                    'meta/tests/service/package/test_rule_package_delivery_service.py,'
                    'meta/tests/api/test_rule_package_delivery_api.py,'
                    'meta/tests/service/attribute/test_attribute_layered_origin.py,'
                    'meta/tests/service/package/test_virtual_extension_distribution.py'),
                _python_module_command(
                    'meta.tools.rule_model_audit', '--checks',
                    'metadata_consistency,doc_ssot,metadata_driven', '--strict'),
            ],
            'checklist': [
                'dry-run/compare 零写入；apply 产出逐 component 结果/错误/审计',
                '默认 create/update + preserve/skip，不自动删除租户新增/覆盖',
                'revert/replace/delete 显式审批并审计',
                '跨租户隔离（tenant_id/scope）；不直接写租户 DB',
                '公式/过滤走统一声明式表达式 owner，不存租户脚本',
            ],
            'note': ('L2 走数据库级 apply，不伪装成环境发布；CD-4 运行时/API/UI 最小页签与 '
                     'CD-6 属性三层 provenance 已落（CD-4u 升级预览 UI、CD-6a/CD-6b 细化见 spec §14）。'),
        },
        'L3': {
            'name': DELIVERY_LAYER_LABELS['L3'],
            'commands': [
                _test_command(
                    'meta/tests/service/rule/test_rule_m10a_extensions.py'),
            ],
            'checklist': [
                '受控扩展 manifest/hook 经注册表加载，禁用即回退',
                '版本兼容矩阵 fail-closed，异常/超时隔离',
                '租户不可上传脚本；不恶意覆盖核心表/私有 API',
                '不冒充扩展包，不随配置包 apply 覆盖',
            ],
            'note': 'L3 代码扩展走版本发布/灰度，不进入配置包。',
        },
        'L4': {
            'name': DELIVERY_LAYER_LABELS['L4'],
            'commands': [
                _test_command(
                    'meta/tests/service/rule/test_master_data_seed_contract.py'),
                _test_command(
                    'meta/tests/service/package/test_master_data_seed_service.py'),
                _test_command(
                    'meta/tests/api/test_master_data_seed_api.py'),
                _test_command(
                    'meta/tests/migrations/test_v629_seed_deployments.py'),
            ],
            'checklist': [
                '种子模板经独立 manifest 引用（seed_code/version/hash/scope），不内嵌配置包',
                '业务键幂等 upsert、行级错误、冲突策略，不覆盖真实主数据',
                '独立账本/审批/审计，不参与配置包事务',
            ],
            'note': ('AI-L4 契约 + AI-L4r 独立 L4 种子运行时（seed_deployments 账本、'
                     'plan/apply/审批/行级错误/API、v629 迁移）已落；首期不做独立 UI。'),
        },
        'L5': {
            'name': DELIVERY_LAYER_LABELS['L5'],
            'commands': [],
            'checklist': [
                '交易/运行数据（含 doc_flow_edges）不进入配置包/扩展包',
                '发布回滚不倒退交易数据，仅走备份/恢复/DR/事务补偿',
            ],
            'note': 'L5 不参与配置交付；备份恢复演练走 backup_ops/recover_db。',
        },
    }


def profiles() -> List[Dict[str, Any]]:
    """返回 L0-L5 验收配置（顺序与 DELIVERY_LAYERS 一致）。"""
    entries = _profile_entries()
    return [
        {
            'layer': layer,
            'name': entries[layer]['name'],
            'commands': [item['display'] for item in entries[layer]['commands']],
            'checklist': list(entries[layer]['checklist']),
            'note': entries[layer]['note'],
        }
        for layer in DELIVERY_LAYERS
    ]


def _print_text(items: Sequence[Dict[str, Any]]) -> None:
    for item in items:
        print('=== %s %s ===' % (item['layer'], item['name']))
        print('note: %s' % item['note'])
        if item['commands']:
            print('commands:')
            for command in item['commands']:
                print('  - %s' % command)
        if item['checklist']:
            print('checklist:')
            for line in item['checklist']:
                print('  [ ] %s' % line)
        print('')


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='分层交付验收命令集入口')
    parser.add_argument('--list', action='store_true', help='列出全部层验收配置')
    parser.add_argument('--layer', choices=list(DELIVERY_LAYERS),
                        help='只输出指定层')
    parser.add_argument('--json', action='store_true', help='JSON 输出')
    parser.add_argument('--run', action='store_true',
                        help='执行指定层命令（需同时提供 --layer）')
    args = parser.parse_args(argv)

    if args.run and not args.layer:
        parser.error('--run 必须同时提供 --layer')
    items = profiles()
    if args.layer:
        items = [item for item in items if item['layer'] == args.layer]
    if args.run:
        entries = _profile_entries()
        commands = [cmd['argv'] for cmd in entries[args.layer]['commands']]
        for cmd in commands:
            print('[RUN] %s' % ' '.join(cmd))
            result = subprocess.run(cmd, cwd=str(PROJECT_ROOT), check=False)
            if result.returncode != 0:
                print('[FAIL] exit=%d' % result.returncode)
                return result.returncode
        if not commands:
            print('[SKIP] %s 暂无自动命令: %s'
                  % (args.layer, items[0]['note']))
        return 0
    if args.json:
        print(json.dumps(items, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        _print_text(items)
    return 0


if __name__ == '__main__':
    sys.exit(main())
