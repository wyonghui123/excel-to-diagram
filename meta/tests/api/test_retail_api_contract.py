# -*- coding: utf-8 -*-
"""零售 POS 契约漂移门禁（R-4 / D-R96）。

唯一真源 = ``meta/api/retail_api.py`` 注册路由；本用例断言
``docs/api/retail-pos-openapi-draft.yaml`` 的 paths × methods 与蓝图完全一致，
禁止文档写未实现路径、也禁止实现端点未登记。
"""

import re
from pathlib import Path

import pytest
from flask import Flask

pytestmark = pytest.mark.unit

from meta.api.retail_api import retail_bp  # noqa: E402
from meta.core import yaml_compat as yaml  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
OPENAPI_PATH = ROOT / 'docs' / 'api' / 'retail-pos-openapi-draft.yaml'
PREFIX = '/api/v1'


def _flask_operations():
    app = Flask(__name__)
    app.register_blueprint(retail_bp)
    operations = set()
    for rule in app.url_map.iter_rules():
        if not rule.rule.startswith(PREFIX + '/retail'):
            continue
        path = rule.rule[len(PREFIX):]
        path = re.sub(r'<(?:int:)?([^>]+)>', r'{\1}', path)
        for method in rule.methods - {'HEAD', 'OPTIONS'}:
            operations.add((method.upper(), path))
    return operations


def test_openapi_paths_match_registered_routes():
    doc = yaml.safe_load(OPENAPI_PATH.read_text(encoding='utf-8')) or {}
    documented = set()
    for path, operations in (doc.get('paths') or {}).items():
        for method in operations:
            verb = str(method).upper()
            if verb in {'GET', 'POST', 'PUT', 'PATCH', 'DELETE'}:
                documented.add((verb, path))
    actual = _flask_operations()
    assert documented == actual, (
        'OpenAPI 与路由不一致：漏登记=%r；多写=%r'
        % (sorted(actual - documented), sorted(documented - actual)))
