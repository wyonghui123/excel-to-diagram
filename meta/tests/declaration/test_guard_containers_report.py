# -*- coding: utf-8 -*-
"""[DTBO §13.20.3 / M-B 2026-12-27] 守卫两容器并存报告（WARN，不阻断）。"""
from __future__ import annotations

from meta.tools.lint_metamodel import lint_guard_containers


def test_reports_bo_with_both_guard_containers():
    docs = [(
        "demo.yaml",
        {
            "id": "demo",
            "guards": [{"name": "state_field_immutability", "actions": ["crud_update"]}],
            "validation_guards": [{"type": "guard_rule", "fields": ["a"]}],
        },
    )]
    warnings, scanned = lint_guard_containers(docs)
    assert scanned == 1
    assert len(warnings) == 1
    assert warnings[0][0] == "demo.yaml"
    assert warnings[0][1] == "guards+validation_guards"


def test_no_warning_when_only_one_container():
    docs = [
        ("a.yaml", {"id": "a", "guards": [{"name": "g"}]}),
        ("b.yaml", {"id": "b", "validation_guards": [{"type": "guard_rule"}]}),
    ]
    warnings, scanned = lint_guard_containers(docs)
    assert scanned == 2
    assert warnings == []
