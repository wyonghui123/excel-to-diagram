# -*- coding: utf-8 -*-
"""共享治理内核（中性命名，主数据/交易等领域共用）。

T-00 抽取目标：
  - runtime：JSON/issue/check/report/退出码/strict-skipped 契约、命令与变更工具
  - schema_index：meta/schemas/*.yaml 单一索引
  - baseline：领域基线加载/校验/命中/stale/--base 只减不增
  - rules：通用规则注册表
  - health：只读数据源与 collector 注册辅助

约束：本包保持领域中立，不包含特定领域的常量、配置路径或判定规则；领域差异通过参数/领域包注入。
"""
from __future__ import annotations

from meta.governance.runtime import (  # noqa: F401
    CONTRACT_VERSION,
    SEVERITIES,
    REQUIRED_ISSUE_KEYS,
    default_root,
    load_yaml_file,
    load_yaml_text,
    make_issue,
    skipped_check,
    not_run_check,
    pass_check,
    fail_check,
    summarize,
    build_report,
    report_exit_code,
    emit_report,
    print_report_lines,
    run_command,
    py_argv,
    changed_files,
    filter_changed,
)
