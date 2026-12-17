#!/usr/bin/env bash
# ============================================================
# 运维脚本公共 helper (P1-3)
# 后端分派 / DSN 脱敏 / pg_ops 调用唯一入口，禁止各脚本内联 python。
#
# 用法:
#   source "${SCRIPT_DIR}/lib/pg_ops_common.sh"
#   resolve_db_backend          # sqlite | pg
#   is_pg_backend               # 0 = pg, 1 = 其他
#   mask_pg_dsn [dsn]           # 脱敏输出，默认取 PG_DSN
#   pg_ops_cli <subcommand...>  # python -m meta.core.pg_ops ...
#
# 调用方可覆盖:
#   PG_OPS_REPO_ROOT  仓库根（含 meta/core/pg_ops.py）
#   PG_OPS_PYTHON     python 可执行文件（默认 PYTHON_BIN 或 python3）
# ============================================================

pg_ops_repo_root() {
    if [[ -n "${PG_OPS_REPO_ROOT:-}" ]]; then
        echo "$PG_OPS_REPO_ROOT"
        return 0
    fi
    local lib_dir candidate
    lib_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
    candidate="$(cd "${lib_dir}/../.." && pwd)"
    if [[ -f "${candidate}/meta/core/pg_ops.py" ]]; then
        echo "$candidate"
    else
        echo "${APP_DIR:-/opt/app/current}"
    fi
}

pg_ops_python() {
    if [[ -n "${PG_OPS_PYTHON:-}" ]]; then
        echo "$PG_OPS_PYTHON"
    else
        echo "${PYTHON_BIN:-python3}"
    fi
}

pg_ops_cli() {
    local repo_root py
    repo_root="$(pg_ops_repo_root)"
    py="$(pg_ops_python)"
    (cd "$repo_root" 2>/dev/null && PYTHONPATH="$repo_root" "$py" -m meta.core.pg_ops "$@")
}

# 解析数据库后端 (唯一入口 meta.core.pg_ops.dispatch_backend)
resolve_db_backend() {
    local backend=""
    backend="$(pg_ops_cli backend 2>/dev/null || true)"
    backend="$(printf '%s' "$backend" | tr -d '[:space:]')"
    if [[ "$backend" != "pg" && "$backend" != "sqlite" ]]; then
        backend="${DB_BACKEND:-sqlite}"
    fi
    echo "$backend"
}

is_pg_backend() {
    [[ "$(resolve_db_backend)" == "pg" ]]
}

# DSN 脱敏（日志/报告禁止出现明文口令）
mask_pg_dsn() {
    local dsn="${1:-${PG_DSN:-}}"
    if [[ -z "$dsn" ]]; then
        echo ""
        return 0
    fi
    local masked=""
    masked="$(pg_ops_cli mask-dsn --dsn "$dsn" 2>/dev/null || true)"
    masked="$(printf '%s' "$masked" | tr -d '\r\n')"
    if [[ -z "$masked" ]]; then
        echo "***"
    else
        echo "$masked"
    fi
}
