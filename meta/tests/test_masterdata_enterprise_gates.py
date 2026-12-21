# -*- coding: utf-8 -*-
"""[EM-P0-4] 治理门禁：manifest --check、lint_master_data 清理、无硬编码元数据。

依据：docs/specs/spec-masterdata-enterprise-followup-2026-12-18 §3.1 EM-P0-4。
"""
from __future__ import annotations

import io
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from meta.core.masterdata_registry import (
    REGISTRY_MANIFEST_PATH,
    load_scope_config,
)
from meta.core.yaml_loader import load_yaml_directory
from meta.tools import masterdata_registry as registry_tool
from meta.tools.lint_metamodel import lint_master_data

ROOT = Path(__file__).resolve().parents[2]
SCHEMAS_DIR = ROOT / 'meta' / 'schemas'


class MasterDataGateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.objects = load_yaml_directory(str(SCHEMAS_DIR))
        cls.scope = load_scope_config()

    def test_manifest_checked_in_and_matches_schema(self):
        self.assertTrue(REGISTRY_MANIFEST_PATH.is_file())
        problems = registry_tool.check(self.objects)
        self.assertEqual(problems, [])

    def test_registry_cli_check_exit_zero(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = registry_tool.main(['--check'])
        self.assertEqual(code, 0, err.getvalue())
        self.assertIn('ok masterdata_registry --check', out.getvalue())

    def test_lint_master_data_clean(self):
        violations, scanned = lint_master_data()
        self.assertGreater(scanned, 0)
        self.assertEqual(violations, [], '\n'.join(
            '%s [%s]: %s' % item for item in violations[:20]))

    def test_no_hardcoded_object_metadata_in_consumers(self):
        consumers = [
            ROOT / 'meta' / 'core' / 'masterdata_registry.py',
            ROOT / 'meta' / 'tools' / 'masterdata_registry.py',
            ROOT / 'meta' / 'services' / 'master_data_change_service.py',
        ]
        for oid in ('party', 'item', 'location', 'tax_code', 'reason_code'):
            for path in consumers:
                source = path.read_text(encoding='utf-8')
                self.assertNotIn("'{0}': {{".format(oid), source, str(path))
                self.assertNotIn('"{0}": {{'.format(oid), source, str(path))
        # 变更事件映射派生自 schema 而非手写 dict 字面量
        service = (ROOT / 'meta' / 'services' /
                   'master_data_change_service.py').read_text(encoding='utf-8')
        self.assertIn('masterdata_change_fields', service)
        self.assertNotIn('MASTER_DATA_KEY_FIELDS: Dict', service)

    def test_no_new_baseline_files_touched(self):
        # 约束：不修改 layering/tenant_raw_sql 基线（新代码不得新增债务）
        self.assertTrue(load_scope_config()['required_first_batch'])
        import subprocess
        for rel in ('meta/tests/layering_baseline.json',
                    'meta/tests/tenant_raw_sql_baseline.json'):
            path = ROOT / rel
            if not path.is_file():
                continue
            result = subprocess.run(
                ['git', 'status', '--porcelain', '--', rel],
                cwd=str(ROOT), capture_output=True, text=True)
            self.assertEqual(result.stdout.strip(), '',
                             '禁止修改基线文件 %s' % rel)


if __name__ == '__main__':
    unittest.main()
