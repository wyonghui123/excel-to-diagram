#!/usr/bin/env bash
# ============================================================
# 运维脚本公共 helper (兼容别名，Phase 5 到期)
# 正式实现位于 scripts/lib/db_ops_common.sh，本文件仅保留旧函数名转发。
#
# 用法:
#   source "${SCRIPT_DIR}/lib/pg_ops_common.sh"
#   resolve_db_backend          # 兼容旧入口
#   is_pg_backend               # 0 = pg, 1 = 其他
#   mask_pg_dsn [dsn]           # 脱敏输出，默认取 provider 默认 DSN
#   pg_ops_cli <subcommand...>  # python -m meta.core.pg_ops ... (兼容旧入口)
#
# 调用方可覆盖:
#   PG_OPS_REPO_ROOT / DB_OPS_REPO_ROOT  仓库根
#   PG_OPS_PYTHON / DB_OPS_PYTHON        python 可执行文件
# ============================================================

_PG_OPS_COMMON_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/lib/db_ops_common.sh
source "${_PG_OPS_COMMON_DIR}/db_ops_common.sh"

pg_ops_repo_root() {
    if [[ -n "${PG_OPS_REPO_ROOT:-}" ]]; then
        echo "$PG_OPS_REPO_ROOT"
    else
        db_ops_repo_root
    fi
}

pg_ops_python() {
    if [[ -n "${PG_OPS_PYTHON:-}" ]]; then
        echo "$PG_OPS_PYTHON"
    else
        db_ops_python
    fi
}

pg_ops_cli() {
    local repo_root py
    repo_root="$(pg_ops_repo_root)"
    py="$(pg_ops_python)"
    (cd "$repo_root" 2>/dev/null && PYTHONPATH="$repo_root" "$py" -m meta.core.pg_ops "$@")
}

resolve_db_backend() {
    local backend=""
    backend="$(db_ops_cli backend 2>/dev/null || true)"
    backend="$(printf '%s' "$backend" | tr -d '[:space:]')"
    if [[ -z "$backend" ]]; then
        backend="${DB_BACKEND:-}"
    fi
    echo "$backend"
}

is_pg_backend() {
    is_backend pg
}

mask_pg_dsn() {
    mask_dsn "$@"
}
