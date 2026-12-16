# -*- coding: utf-8 -*-
"""规则化配置主数据写路径审计盘点（D5）—— 生成 / 校验

定位：
  盘点生产代码里**绕过 BO API / ActionExecutor 审计链路**直接写 19 张配置表的
  裸 SQL 路径，并要求每条路径都能在 `SANCTIONED_WRITE_PATHS` 中找到登记说明。
  本工具只做静态扫描与登记校验，不改任何写路径、不新增基线豁免。

扫描范围：
  - `meta/api`、`meta/services`、`meta/core`、`meta/tools`、`meta/scripts`、
    `meta/migrations` 下的 `.py`（排除 `meta/tests`、`meta/generated`）。
  - 命中形态：`INSERT INTO <table>`、`UPDATE <table> SET`、`DELETE FROM <table>`
    以及动态表名写（`INSERT INTO {` / `UPDATE {` / `DELETE FROM {`），
    `<table>` 来自 D1 清单 `CONFIG_ASSETS`（`rule_data_config_matrix.CONFIG_ASSETS`）。

出口：
  - `python -m meta.tools.rule_data_config_write_audit --check` exit 0 表示：
    所有裸 SQL 写路径均已登记，且没有未登记的配置表；动态写路径也须登记。
  - 新增裸 SQL 写配置表而未登记 ⇒ 失败并列出 (文件, 表)。

用法：
  python -m meta.tools.rule_data_config_write_audit [--check] [--json]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List

from meta.tools.rule_data_config_matrix import CONFIG_ASSETS

ROOT = Path(__file__).resolve().parents[2]
SCAN_DIRS = (
    "meta/api",
    "meta/services",
    "meta/core",
    "meta/tools",
    "meta/scripts",
    "meta/migrations",
)
EXCLUDED_PARTS = ("tests", "generated", "__pycache__")
#: 扫描器自身（含规则登记表与正则样例，不对应真实写路径）
SELF_PATH = "meta/tools/rule_data_config_write_audit.py"

#: 裸 SQL 写路径登记表：(相对路径, 表名或 '*') -> 说明
#: 每项说明必须写清：为什么允许裸 SQL + 是否具备审计/权限兜底。
SANCTIONED_WRITE_PATHS: List[Dict[str, str]] = [
    {
        "path": "meta/migrations",
        "match": "dir",
        "table": "*",
        "reason": (
            "一次性迁移/升级种子（seed_generator 生成物或模板缺省回填），"
            "非运行期用户配置修改，不产生审计要求（D3 升级不覆盖已锁定）"
        ),
    },
    {
        "path": "meta/scripts",
        "match": "dir",
        "table": "*",
        "reason": (
            "初始化/场景种子脚本（仅模板租户 tenant_id=1 或测试场景数据），"
            "只插缺省、保留客户值（B21/D3），非运行期用户配置修改"
        ),
    },
    {
        "path": "meta/core/pricing_seed.py",
        "match": "file",
        "table": "*",
        "reason": (
            "定价域模板种子（D3 固定 tenant_id=1、只插缺省/保留客户值），"
            "非运行期用户配置修改"
        ),
    },
    {
        "path": "meta/core/bo_completeness.py",
        "match": "file",
        "table": "control_parameter_defs",
        "reason": (
            "平台内置控制参数定义的启动期补全（schema 自带缺省，非客户值），"
            "只维护平台元数据定义"
        ),
    },
    {
        "path": "meta/core/seed_generator.py",
        "match": "file",
        "table": "control_parameter_defs",
        "reason": "生成迁移/种子脚本的代码生成器，本身不写运行库",
    },
    {
        "path": "meta/api/filter_variant_api.py",
        "match": "file",
        "table": "filter_variants",
        "reason": (
            "L3 个人筛选偏好（B21 已落地 user_id 仅本人可写/可删、"
            "is_shared 显式开关），非共享配置主数据，无 active 状态流转"
        ),
    },
    {
        "path": "meta/services/rule_config_publish_service.py",
        "match": "file",
        "table": "*",
        "reason": (
            "控制参数值/行类型分配草稿-发布-回滚服务：写 control_parameter_values / "
            "line_type_assignments 时每次 save/publish/rollback/discard 均通过 "
            "`_audit` 写 audit_logs(object_type=rule_config，含 actor 与前后快照)"
        ),
    },
    {
        "path": "meta/services/supplier_award_service.py",
        "match": "file",
        "table": "rate_tables",
        "reason": (
            "寻源授标/撤销授标的派生价格事实写入（project_price_facts）：生成 "
            "approved 询价价目表，受谈判/授标状态机与 write_business_audit 业务审计"
            "覆盖；reopen_award 级联清理，非手工配置维护路径"
        ),
    },
    {
        "path": "meta/services/supplier_award_service.py",
        "match": "file",
        "table": "rate_records",
        "reason": (
            "寻源授标/撤销授标的派生价格记录写入（project_price_facts），"
            "随 rate_tables 一起由授标业务事务生成/清理"
        ),
    },
    {
        "path": "meta/core/exception_queue.py",
        "match": "file",
        "table": "*dynamic*",
        "reason": (
            "通用异常队列 SQL 适配器，动态表名为调用方传入（如 hu_exceptions），"
            "不直接写 19 张配置表"
        ),
    },
    {
        "path": "meta/services/pricing_service.py",
        "match": "file",
        "table": "*dynamic*",
        "reason": (
            "定价结果回写单据表（动态表名为单据 BO 表，非 19 张配置表）"
        ),
    },
    {
        "path": "meta/services/supplier_award_service.py",
        "match": "file",
        "table": "*dynamic*",
        "reason": (
            "授标/谈判写响应行与谈判单表（动态表名为业务单据表，非 19 张配置表）"
        ),
    },
    {
        "path": "meta/services/vendor_invoice_match/validation.py",
        "match": "file",
        "table": "*dynamic*",
        "reason": "发票校验收尾写发票头表（动态表名为单据表，非 19 张配置表）",
    },
]

_WRITE_LITERAL = re.compile(
    r"\b(INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+[`\"']{0,1}([a-z_][a-z0-9_]*)",
    re.IGNORECASE,
)
_WRITE_DYNAMIC = re.compile(
    r"\b(INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s*[`\"']{0,1}\{",
    re.IGNORECASE,
)


def _asset_tables() -> List[str]:
    return [asset["table"] for asset in CONFIG_ASSETS]


def _iter_files() -> List[Path]:
    files: List[Path] = []
    for rel in SCAN_DIRS:
        base = ROOT / rel
        if not base.exists():
            continue
        for path in base.rglob("*.py"):
            rel = path.relative_to(ROOT).as_posix()
            parts = set(path.relative_to(ROOT).parts)
            if parts & set(EXCLUDED_PARTS) or rel == SELF_PATH:
                continue
            files.append(path)
    return sorted(files)


def _line_number(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def scan() -> List[Dict[str, Any]]:
    """返回所有命中（literal 与 dynamic），含是否已登记。"""
    tables = set(_asset_tables())
    hits: List[Dict[str, Any]] = []
    for path in _iter_files():
        rel = path.relative_to(ROOT).as_posix()
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        literal_tables = []
        for match in _WRITE_LITERAL.finditer(text):
            table = match.group(2).lower()
            if table not in tables:
                continue
            literal_tables.append(table)
            hits.append({
                "path": rel,
                "line": _line_number(text, match.start()),
                "table": table,
                "kind": "literal",
            })
        for match in _WRITE_DYNAMIC.finditer(text):
            # 动态表名写只有当同文件确实触达配置表时才纳入（避免误报无关表）
            if not any(t in text for t in tables):
                continue
            hits.append({
                "path": rel,
                "line": _line_number(text, match.start()),
                "table": "*dynamic*",
                "kind": "dynamic",
            })
    return hits


def _is_sanctioned(hit: Dict[str, Any]) -> bool:
    for entry in SANCTIONED_WRITE_PATHS:
        path = entry["path"]
        if entry.get("match") == "dir":
            if not (hit["path"] == path or hit["path"].startswith(path + "/")):
                continue
        elif hit["path"] != path:
            continue
        table = entry.get("table", "*")
        if table == "*" or table == hit["table"]:
            return True
    return False


def check() -> Dict[str, Any]:
    hits = scan()
    unregistered = [h for h in hits if not _is_sanctioned(h)]
    return {
        "ok": not unregistered,
        "tables": _asset_tables(),
        "hits": hits,
        "unregistered": unregistered,
        "sanctioned_count": len(hits) - len(unregistered),
    }


def main(argv: List[str] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true",
                        help="存在未登记裸 SQL 写路径时 exit 1")
    parser.add_argument("--json", action="store_true",
                        help="输出完整 JSON 盘点结果")
    args = parser.parse_args(argv)
    result = check()
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"配置资产表: {len(result['tables'])}")
        print(f"裸 SQL 写路径命中: {len(result['hits'])}"
              f"（已登记 {result['sanctioned_count']}）")
        for hit in result["unregistered"]:
            print(f"  [UNREGISTERED] {hit['path']}:{hit['line']} "
                  f"{hit['kind']} {hit['table']}")
        print('OK' if result["ok"] else 'FAILED')
    if args.check and not result["ok"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
