#!/usr/bin/env bash
# ============================================================
# DB 运维脚本中性公共 helper
# 后端分派 / DSN 脱敏 / db_ops 调用唯一入口，禁止各脚本内联 python。
#
# 用法:
#   source "${SCRIPT_DIR}/lib/db_ops_common.sh"
#   resolve_db_backend          # 当前运行时后端名（由 db_ops 门面解析）
#   is_backend <name>           # 0 = 匹配, 1 = 其他
#   mask_dsn [dsn]              # 脱敏输出，未传时由 provider 取默认 DSN
#   db_ops_cli <subcommand...>  # python -m meta.core.db_ops ...
#
# 调用方可覆盖:
#   DB_OPS_REPO_ROOT  仓库根（含 meta/core/db_ops.py）
#   DB_OPS_PYTHON     python 可执行文件（默认 PYTHON_BIN 或 python3）
# ============================================================

db_ops_repo_root() {
    if [[ -n "${DB_OPS_REPO_ROOT:-}" ]]; then
        echo "$DB_OPS_REPO_ROOT"
        return 0
    fi
    local lib_dir candidate
    lib_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
    candidate="$(cd "${lib_dir}/../.." && pwd)"
    if [[ -f "${candidate}/meta/core/db_ops.py" ]]; then
        echo "$candidate"
    else
        echo "${APP_DIR:-/opt/app/current}"
    fi
}

db_ops_python() {
    if [[ -n "${DB_OPS_PYTHON:-}" ]]; then
        echo "$DB_OPS_PYTHON"
    else
        echo "${PYTHON_BIN:-python3}"
    fi
}

db_ops_cli() {
    local repo_root py
    repo_root="$(db_ops_repo_root)"
    py="$(db_ops_python)"
    (cd "$repo_root" 2>/dev/null && PYTHONPATH="$repo_root" "$py" -m meta.core.db_ops "$@")
}

# 解析数据库后端 (唯一入口 meta.core.db_ops.dispatch_backend)
resolve_db_backend() {
    local backend=""
    backend="$(db_ops_cli backend 2>/dev/null || true)"
    backend="$(printf '%s' "$backend" | tr -d '[:space:]')"
    if [[ -z "$backend" ]]; then
        backend="${DB_BACKEND:-}"
    fi
    echo "$backend"
}

is_backend() {
    local expected="${1:-}"
    [[ -n "$expected" && "$(resolve_db_backend)" == "$expected" ]]
}

# DSN 脱敏（日志/报告禁止出现明文口令）
mask_dsn() {
    local masked=""
    if [[ $# -eq 0 ]]; then
        masked="$(db_ops_cli mask-dsn 2>/dev/null || true)"
        printf '%s' "$masked" | tr -d '\r\n'
        return 0
    fi
    if [[ -z "${1:-}" ]]; then
        echo ""
        return 0
    fi
    masked="$(db_ops_cli mask-dsn --dsn "$1" 2>/dev/null || true)"
    masked="$(printf '%s' "$masked" | tr -d '\r\n')"
    if [[ -z "$masked" ]]; then
        echo "***"
    else
        echo "$masked"
    fi
}
