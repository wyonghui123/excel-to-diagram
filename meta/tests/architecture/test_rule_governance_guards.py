# -*- coding: utf-8 -*-
"""[B19 2026-12-16] 规则编目、影响面与变更审计守卫。

覆盖：
  · 规则编目生成物与 YAML + 执行矩阵 + 规则 ID 快照一致（禁止手改）；
  · 影响面报告结构校验（batch/commit/owner/spec_ref/rules/impact）；
  · 规则声明新增/删除/修改（指纹变化）未登记报告 → 守卫失败；登记后通过；
    spec_ref 必须指向存在且包含该批次的 spec 实施记录；
    环境变量 RULE_CHANGE_IMPACT_EXEMPT 显式豁免；
  · 影响面 CLI 纯函数：服务/API/UI/测试/种子/迁移命中与无关文件排除。
"""
from __future__ import annotations

from functools import lru_cache

import pytest

from meta.tools import rule_catalog as catalog
from meta.tools import rule_execution_matrix as rem
from meta.tools import rule_impact

pytestmark = pytest.mark.unit


@lru_cache(maxsize=1)
def _catalog_check():
    return catalog.check_catalog()


def _demo_docs():
    raw = {
        "id": "demo_order",
        "table_name": "demo_orders",
        "rules": [
            {
                "id": "submit_demo_order",
                "type": "state_transition",
                "from": "draft",
                "to": "submitted",
            },
        ],
        "deletion_policy": {"id": "demo_restrict", "mode": "restrict"},
        "numbering": {"id": "demo_no", "pattern": "DO-{seq}"},
    }
    return [("demo_order.yaml", raw)]


def test_catalog_artifact_matches_replay_and_snapshot():
    problems, payload = _catalog_check()
    assert not problems, problems
    assert payload["version"] == 1
    assert payload["generated_by"] == "meta/tools/rule_catalog.py"
    rules = payload["rules"]
    assert rules
    ids = [item["id"] for item in rules]
    assert len(ids) == len(set(ids)) == payload["summary"]["total"]
    sample = rules[0]
    for key in ("id", "object_id", "kind", "schema", "path", "enabled",
                "status", "domain", "layer", "fingerprint", "summary",
                "consumers", "tests", "last_change"):
        assert key in sample, key
    assert sample["layer"] == catalog.LAYER_PLATFORM


def test_current_rule_declarations_are_reported():
    """真实口径：当前声明指纹与编目一致，且没有未登记变更。"""
    docs = rem.load_tracked_schema_docs(catalog.ROOT)
    current = catalog.fingerprints_from_docs(docs)
    problems, payload = _catalog_check()
    assert not problems, problems
    baseline = catalog.catalog_fingerprints(payload)
    assert current == baseline
    assert not catalog.diff_rule_declarations(current, baseline)["changed"]
    assert not catalog.check_change_reports(
        current, baseline, catalog.load_reports(),
        env_exempt="")
    assert not catalog.validate_reports(catalog.load_reports())


def test_fingerprint_changes_when_rule_block_edited():
    docs = _demo_docs()
    before = catalog.fingerprints_from_docs(docs)
    edited = _demo_docs()
    edited[0][1]["rules"][0]["to"] = "cancelled"
    after = catalog.fingerprints_from_docs(edited)
    rid = "demo_order:state_transition:submit_demo_order"
    assert rid in before and rid in after
    assert before[rid] != after[rid]
    # 未改变的规则块指纹稳定
    assert before["demo_order:deletion:demo_restrict"] == \
        after["demo_order:deletion:demo_restrict"]
    assert before["demo_order:numbering:demo_no"] == \
        after["demo_order:numbering:demo_no"]


def test_unreported_rule_change_fails_guard():
    """反向用例：改规则不跑影响面登记 → 守卫失败。"""
    docs = _demo_docs()
    baseline = catalog.fingerprints_from_docs(docs)
    edited = _demo_docs()
    edited[0][1]["rules"][0]["to"] = "cancelled"
    current = catalog.fingerprints_from_docs(edited)
    diff = catalog.diff_rule_declarations(current, baseline)
    assert diff == {
        "added": [],
        "removed": [],
        "changed": ["demo_order:state_transition:submit_demo_order"],
    }
    reports = {"version": 1, "reports": []}
    problems = catalog.check_change_reports(current, baseline, reports)
    assert problems
    assert any("demo_order:state_transition:submit_demo_order" in item
               for item in problems)

    # 登记影响面报告后通过
    reports["reports"].append({
        "batch": "B19",
        "commit": "deadbeef",
        "owner": "platform-metadata",
        "spec_ref": "docs/specs/spec-domain-rule-config-completion-p3-2026-12-16.md#B19",
        "rules": ["demo_order:state_transition:submit_demo_order"],
        "impact": {
            "services": ["meta/services/demo_order_service.py"],
            "tests": ["meta/tests/service/demo/test_demo_order.py"],
            "seeds": ["meta/seeds/demo_seed.py"],
        },
    })
    assert not catalog.check_change_reports(current, baseline, reports)

    # spec_ref 指向不存在的 spec / 未记录该批次 → 守卫失败
    missing_spec = {"version": 1, "reports": [dict(reports["reports"][0], spec_ref="docs/specs/not-exists.md")]}
    assert any("spec 不存在" in p for p in catalog.check_change_reports(current, baseline, missing_spec))
    wrong_batch = {"version": 1, "reports": [dict(reports["reports"][0], batch="B999")]}
    assert any("未包含批次 B999" in p for p in catalog.check_change_reports(current, baseline, wrong_batch))
    no_spec = {"version": 1, "reports": [dict(reports["reports"][0], spec_ref="")]}
    assert any("spec_ref" in p for p in catalog.check_change_reports(current, baseline, no_spec))

    # 环境变量显式豁免
    assert not catalog.check_change_reports(
        current, baseline, {"version": 1, "reports": []},
        env_exempt="B19 synthetic change")


def test_added_and_removed_rules_require_report():
    docs = _demo_docs()
    baseline = catalog.fingerprints_from_docs(docs)
    shrunk = [("demo_order.yaml", {
        "id": "demo_order",
        "table_name": "demo_orders",
        "rules": [],
        "deletion_policy": {"id": "demo_restrict", "mode": "restrict"},
    })]
    current = catalog.fingerprints_from_docs(shrunk)
    diff = catalog.diff_rule_declarations(current, baseline)
    assert "demo_order:state_transition:submit_demo_order" in diff["removed"]
    assert "demo_order:numbering:demo_no" in diff["removed"]
    problems = catalog.check_change_reports(current, baseline,
                                            {"version": 1, "reports": []})
    assert len([p for p in problems if "removed" in p]) == 2


def test_report_schema_validation():
    assert catalog.validate_reports({"version": 1, "reports": []}) == []
    bad = {"version": 1, "reports": [{
        "batch": "B19",
        "rules": [],
        "impact": {"services": [], "tests": []},
    }]}
    problems = catalog.validate_reports(bad)
    joined = "\n".join(problems)
    assert "commit" in joined and "owner" in joined
    assert "spec_ref" in joined
    assert ".rules" in joined
    assert "impact.seeds" in joined


def test_impact_maps_services_tests_seeds_and_migrations():
    docs = _demo_docs()
    files = {
        "meta/services/demo_order_service.py": "def ship():\n    return 'demo_orders'\n",
        "meta/services/unrelated_service.py": "def noop():\n    return None\n",
        "meta/api/demo_order_api.py": "PATH = '/api/demo_orders'\n",
        "src/pages/demo_order.vue": "<template>{{ 'demo_order' }}</template>\n",
        "src/pages/demo_order.md": "docs only\n",
        "src/pages/unrelated.vue": "<template>none</template>\n",
        "meta/tests/service/demo/test_demo_order.py":
            "RULE = 'demo_order:state_transition:submit_demo_order'\n",
        "meta/seeds/demo_seed.py": "TABLE = 'demo_orders'\n",
        "meta/migrations/v999__demo_order.py": "TARGET = 'demo_orders'\n",
    }
    payload = rule_impact.impact_payload(
        docs, files, rule_id="demo_order:state_transition:submit_demo_order")
    assert payload["counts"]["rules"] == 1
    assert "meta/services/demo_order_service.py" in payload["affected"]["services"]
    assert "meta/services/unrelated_service.py" not in payload["affected"]["services"]
    assert payload["affected"]["api"] == ["meta/api/demo_order_api.py"]
    assert payload["affected"]["ui"] == ["src/pages/demo_order.vue"]
    assert payload["counts"]["api"] == 1 and payload["counts"]["ui"] == 1
    assert "meta/tests/service/demo/test_demo_order.py" in payload["affected"]["tests"]
    assert payload["affected"]["seeds"] == ["meta/seeds/demo_seed.py"]
    assert payload["affected"]["migrations"] == ["meta/migrations/v999__demo_order.py"]
    # kind 统一执行消费点与验收测试必然列出
    for consumer in rem.KIND_CONSUMERS["state_transition"]["consumers"]:
        assert consumer["module"] in payload["affected"]["services"]
    for test_path in rem.KIND_CONSUMERS["state_transition"]["tests"]:
        assert test_path in payload["affected"]["tests"]

    by_object = rule_impact.impact_payload(docs, files, object_id="demo_order")
    assert by_object["counts"]["rules"] == 3

    by_schema = rule_impact.impact_payload(docs, files, schema="demo_order.yaml")
    assert by_schema["counts"]["rules"] == 3

    unknown = rule_impact.impact_payload(docs, files, rule_id="demo_order:deletion:missing")
    assert unknown["counts"]["rules"] == 0
    assert unknown["affected"]["services"] == []
    assert unknown["affected"]["api"] == []
    assert unknown["affected"]["ui"] == []
