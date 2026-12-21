#!/bin/bash
#===============================================================================
# 定时备份调度脚本 - backup-scheduler.sh
# 用途: 安装/移除/巡检定时备份任务（A9: 安装生效校验 + 状态记录）
# 用法: backup-scheduler.sh {install|remove|status|check|--check} [--env ENV]
#===============================================================================

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="$(dirname "$SCRIPT_DIR")"
PYTHON_BIN="${PYTHON_BIN:-python3}"
BACKUP_OPS="${APP_DIR}/tools/lib/backup_ops.py"
TOPOLOGY_ENV="${BACKUP_ENV:-production}"
CRON_FILE="${BACKUP_CRON_FILE:-/etc/cron.d/excel-to-diagram-backup}"
REQUIRE_ROOT_OWNER=""
ACTION="${1:-install}"
if [[ $# -gt 0 ]]; then
    shift
fi

while [[ $# -gt 0 ]]; do
    case "$1" in
        --env)
            TOPOLOGY_ENV="$2"
            shift 2
            ;;
        --cron-file)
            CRON_FILE="$2"
            shift 2
            ;;
        --require-root-owner)
            REQUIRE_ROOT_OWNER="--require-root-owner"
            shift
            ;;
        *)
            echo "未知参数: $1" >&2
            exit 1
            ;;
    esac
done

# 拓扑环境事实（备份目录/状态目录等）
if command -v "$PYTHON_BIN" >/dev/null 2>&1 && [[ -f "$BACKUP_OPS" ]]; then
    eval "$("$PYTHON_BIN" "$BACKUP_OPS" topology-env --env "$TOPOLOGY_ENV")"
fi
BACKUP_DIR="${TOPOLOGY_BACKUP_ROOT:-/opt/app/backups}"

reload_cron() {
    if [[ "$(id -u)" != "0" ]]; then
        echo "[WARN] 非 root，跳过 cron 重载"
        return 0
    fi
    if command -v systemctl >/dev/null 2>&1; then
        systemctl reload crond 2>/dev/null || systemctl reload cron 2>/dev/null || true
    elif command -v service >/dev/null 2>&1; then
        service cron reload 2>/dev/null || service crond reload 2>/dev/null || true
    fi
}

install_cron_jobs() {
    echo "安装定时备份任务..."

    local tmp_file="${CRON_FILE}.tmp.$$"
    cat > "$tmp_file" << EOF
# Excel to Diagram 定时备份任务 (由 scripts/backup-scheduler.sh 安装，禁止手改)
# 环境事实 (备份目录/异地目录/DB 路径/后端) 由 backup.sh 经拓扑解析。
# 严禁在此内嵌任何明文凭证/DSN; 凭证仅通过环境变量或受保护的 .env 提供。
# 每天凌晨2点执行全量备份
0 2 * * * root cd ${APP_DIR} && if [ -f .env ]; then set -a; . ./.env; set +a; fi; BACKUP_ENV=${TOPOLOGY_ENV} ./scripts/backup.sh --type full --retention 7 >> logs/backup.log 2>&1

# 每小时执行一次数据库备份
0 * * * * root cd ${APP_DIR} && if [ -f .env ]; then set -a; . ./.env; set +a; fi; BACKUP_ENV=${TOPOLOGY_ENV} ./scripts/backup.sh --type db --retention 1 >> logs/backup-hourly.log 2>&1

# 每周日凌晨3点执行完整全量备份 (保留30天)
0 3 * * 0 root cd ${APP_DIR} && if [ -f .env ]; then set -a; . ./.env; set +a; fi; BACKUP_ENV=${TOPOLOGY_ENV} ./scripts/backup.sh --type full --retention 30 >> logs/backup-weekly.log 2>&1

# 每月1日 04:00 执行恢复演练并归档报告到 var/drills/ (A9)
0 4 1 * * root cd ${APP_DIR} && if [ -f .env ]; then set -a; . ./.env; set +a; fi; DEPLOY_ENV=${TOPOLOGY_ENV} ${PYTHON_BIN} scripts/recover_db.py --drill --report var/drills/\$(date +\%Y-\%m-\%d)-restore-drill.json >> logs/restore-drill.log 2>&1

# 每天 03:20 治理审计 append-only 触发器校验 + 链式 WORM 归档 (L23 23.19)
20 3 * * * root cd ${APP_DIR} && if [ -f .env ]; then set -a; . ./.env; set +a; fi; ${PYTHON_BIN} -m meta.tools.governance_audit_worm --ensure-triggers --verify --archive --environment ${TOPOLOGY_ENV} --json >> logs/governance-worm.log 2>&1
EOF
    mv "$tmp_file" "$CRON_FILE"
    chmod 644 "$CRON_FILE"
    if [[ "$(id -u)" == "0" ]]; then
        chown root:root "$CRON_FILE"
    fi
    reload_cron

    echo "定时备份任务已安装到 $CRON_FILE"
    echo ""
    echo "备份计划:"
    echo "  - 每天 02:00 全量备份 (保留7天)"
    echo "  - 每小时 数据库备份 (保留1天)"
    echo "  - 每周日 03:00 完整备份 (保留30天)"
    echo "  - 每月1日 04:00 恢复演练 (报告归档 var/drills/)"
    echo "  - 每天 03:20 治理审计不可变触发器校验 + WORM 归档"

    # [A9] 安装生效校验（权限 0644/root、内容语法、full+db 任务）并记录状态
    if ! "$PYTHON_BIN" "$BACKUP_OPS" scheduler-record --env "$TOPOLOGY_ENV" \
        --cron-file "$CRON_FILE" ${REQUIRE_ROOT_OWNER:+$REQUIRE_ROOT_OWNER}; then
        echo "[FAIL] 定时备份任务安装校验失败" >&2
        exit 1
    fi
    echo "安装校验通过，状态已记录到 backup_scheduler_status.json"
}

remove_cron_jobs() {
    echo "移除定时备份任务..."
    rm -f "$CRON_FILE"
    "$PYTHON_BIN" "$BACKUP_OPS" scheduler-record --env "$TOPOLOGY_ENV" \
        --cron-file "$CRON_FILE" --removed ${REQUIRE_ROOT_OWNER:+$REQUIRE_ROOT_OWNER} || true
    echo "定时备份任务已移除"
}

check_cron_jobs() {
    "$PYTHON_BIN" "$BACKUP_OPS" scheduler-check --env "$TOPOLOGY_ENV" \
        --cron-file "$CRON_FILE" ${REQUIRE_ROOT_OWNER:+$REQUIRE_ROOT_OWNER}
}

show_status() {
    echo ""
    echo "当前备份计划:"
    echo "============="
    echo "环境: $TOPOLOGY_ENV"
    echo "数据库后端: 由 backup.sh 运行时解析 (拓扑 backend / .env; pg 走 pg_ops pg_dump)"
    if [[ -f "$CRON_FILE" ]]; then
        cat "$CRON_FILE"
    else
        echo "未安装定时备份任务"
    fi
    echo ""
    echo "安装校验:"
    echo "========="
    if command -v "$PYTHON_BIN" >/dev/null 2>&1 && [[ -f "$BACKUP_OPS" ]]; then
        "$PYTHON_BIN" "$BACKUP_OPS" scheduler-check --env "$TOPOLOGY_ENV" \
            --cron-file "$CRON_FILE" --json || true
    else
        echo "  python3 不可用，跳过校验"
    fi
    echo ""
    echo "最近的备份记录:"
    echo "==============="
    if [[ -d "$BACKUP_DIR" ]]; then
        echo "数据库备份:"
        ls -lh "${BACKUP_DIR}/db/" 2>/dev/null | tail -5 || echo "  无"
        echo ""
        echo "应用备份:"
        ls -lh "${BACKUP_DIR}/app/" 2>/dev/null | tail -5 || echo "  无"
    else
        echo "  备份目录不存在: $BACKUP_DIR"
    fi
}

case "$ACTION" in
    install)
        install_cron_jobs
        ;;
    remove)
        remove_cron_jobs
        ;;
    status)
        show_status
        ;;
    check|--check)
        check_cron_jobs
        ;;
    *)
        echo "用法: $0 {install|remove|status|check|--check} [--env ENV] [--cron-file PATH]" >&2
        exit 1
        ;;
esac
