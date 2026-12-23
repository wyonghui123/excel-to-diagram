# -*- coding: utf-8 -*-
"""主数据工程门禁兼容层（T-00 后仅做 re-export/参数适配，无业务逻辑）。

共享内核位于 meta.governance（runtime/schema_index/baseline/rules/health）；
新代码（含交易治理工具）禁止 import 本模块，应直接依赖 meta.governance.*。
本文件保留旧函数名以兼容既有 MGI 工具与测试。
"""
from __future__ import annotations

from functools import partial
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

from meta.governance import runtime as _runtime
from meta.governance.baseline import (
    BaselineSpec,
    apply_baseline,
    baseline_growth_issues,
    baseline_meta_issues as _baseline_meta_issues,
    baseline_path as _baseline_path,
    load_baselines as _load_baselines,
    stale_baseline_issues as _stale_baseline_issues,
)

CONTRACT_VERSION = _runtime.CONTRACT_VERSION
SEVERITIES = _runtime.SEVERITIES
REQUIRED_ISSUE_KEYS = _runtime.REQUIRED_ISSUE_KEYS
BASELINE_SEGMENTS = ('gate', 'hardcode', 'lint', 'seed', 'masterdata_target')
MGI_SPEC = 'docs/specs/spec-masterdata-governance-infra-2026-12-21.md'
MASTERDATA_BASELINE_SPEC = BaselineSpec(
    path='meta/config/masterdata_baselines.yaml',
    segments=BASELINE_SEGMENTS,
    owner='masterdata-governance',
    spec_ref=MGI_SPEC,
    require_approval=True,
)

# re-export 共享运行时
default_root = _runtime.default_root
load_yaml_file = _runtime.load_yaml_file
load_yaml_text = _runtime.load_yaml_text
skipped_check = _runtime.skipped_check
not_run_check = _runtime.not_run_check
pass_check = _runtime.pass_check
fail_check = _runtime.fail_check
summarize = _runtime.summarize
build_report = _runtime.build_report
report_exit_code = _runtime.report_exit_code
emit_report = _runtime.emit_report
print_report_lines = _runtime.print_report_lines
run_command = _runtime.run_command
py_argv = _runtime.py_argv
changed_files = _runtime.changed_files
filter_changed = _runtime.filter_changed

# 主数据默认 owner/spec；调用方显式传入时覆盖
make_issue = partial(
    _runtime.make_issue,
    owner='masterdata-governance',
    spec_ref=MGI_SPEC,
)
apply_baseline = apply_baseline


def baseline_path(root: Path) -> Path:
    return _baseline_path(root, MASTERDATA_BASELINE_SPEC)


def load_baselines(root: Path) -> Dict[str, Any]:
    return _load_baselines(root, MASTERDATA_BASELINE_SPEC)


def baseline_meta_issues(
        baselines: Dict[str, Any],
        *,
        today=None,
        include_stale: bool = True,
        require_approval: Optional[bool] = None,
) -> List[Dict[str, Any]]:
    return _baseline_meta_issues(
        baselines, spec=MASTERDATA_BASELINE_SPEC, today=today,
        include_stale=include_stale, require_approval=require_approval)


def stale_baseline_issues(
        entries: Sequence[Dict[str, Any]],
        matched_keys: Iterable[str],
        *,
        segment: str,
        strict: bool = False,
) -> List[Dict[str, Any]]:
    return _stale_baseline_issues(
        entries, matched_keys, spec=MASTERDATA_BASELINE_SPEC,
        segment=segment, strict=strict)


def growth_issues(
        root: Path,
        base_ref: str,
        current: Dict[str, Any],
) -> tuple:
    return baseline_growth_issues(root, MASTERDATA_BASELINE_SPEC, base_ref, current)
