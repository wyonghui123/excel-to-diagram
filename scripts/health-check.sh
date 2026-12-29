#!/usr/bin/env bash
# ============================================================
# 健康检查脚本
# 自动化检查所有服务、数据库、依赖项的健康状态
# ============================================================

set -euo pipefail

# 配置 (拓扑唯一真源, 禁止再读旧 env toml / 写死端口)
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
HEALTH_ENV="${HEALTH_CHECK_ENV:-production}"
PYTHON_BIN="${PYTHON_BIN:-python3}"
TOPO_FILE="$(mktemp "${TMPDIR:-/tmp}/health-check-topology.XXXXXX.json")"
trap 'rm -f "$TOPO_FILE"' EXIT

# 公共 helper: 后端分派 / db_ops CLI（唯一入口）
source "${SCRIPT_DIR}/lib/db_ops_common.sh"

if ! (cd "$REPO_ROOT" && "$PYTHON_BIN" -m tools.lib.deploy_topology show "$HEALTH_ENV" > "$TOPO_FILE" 2>/dev/null); then
    echo "[FAIL] 无法从 deploy_topology 加载环境: $HEALTH_ENV" >&2
    exit 2
fi

# 从拓扑 JSON 读取点分路径
topo_get() {
    "$PYTHON_BIN" - "$TOPO_FILE" "$1" <<'PY'
import json, sys
with open(sys.argv[1], 'r', encoding='utf-8') as f:
    cur = json.load(f)
for seg in sys.argv[2].split('.'):
    if isinstance(cur, dict) and seg in cur:
        cur = cur[seg]
    elif isinstance(cur, list) and seg.isdigit():
        cur = cur[int(seg)]
    else:
        raise SystemExit(1)
if cur is None:
    raise SystemExit(1)
if isinstance(cur, (dict, list)):
    print(json.dumps(cur, ensure_ascii=False))
else:
    print(cur)
PY
}

DEPLOY_ROOT="$(topo_get deploy_root || true)"
DB_PATH_TOPOLOGY="$(topo_get db_path || true)"
STATE_DIR="${HEALTH_STATE_DIR:-$(topo_get paths.state_root || true)}"
LOG_DIR="${HEALTH_LOG_DIR:-$(topo_get paths.log_root || true)}"
REPORT_FILE="$STATE_DIR/health-report.json"

if [[ -z "$STATE_DIR" || -z "$LOG_DIR" || -z "$DEPLOY_ROOT" ]]; then
    echo "[FAIL] 拓扑缺少 deploy_root / paths.state_root / paths.log_root" >&2
    exit 2
fi

# 颜色
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
CYAN='\033[0;36m'
NC='\033[0m'

# 状态计数
TOTAL_CHECKS=0
PASSED_CHECKS=0
FAILED_CHECKS=0
WARNINGS=0

# 检查结果数组
declare -a CHECK_RESULTS=()

# 日志函数
log_info() { echo -e "${GREEN}[✓]${NC} $1"; }
log_warn() { echo -e "${YELLOW}[!]${NC} $1"; }
log_error() { echo -e "${RED}[✗]${NC} $1"; }
log_step() { echo -e "${BLUE}[→]${NC} $1"; }
log_debug() { echo -e "${CYAN}[ℹ]${NC} $1"; }

# 健康检查项 / 服务 / 控制面 全部从拓扑派生
topology_health_checks_tsv() {
    "$PYTHON_BIN" - "$TOPO_FILE" <<'PY'
import json, sys
with open(sys.argv[1], 'r', encoding='utf-8') as f:
    data = json.load(f)
checks = ((data.get('health_check') or {}).get('checks') or {})
for name, item in checks.items():
    if not isinstance(item, dict):
        continue
    url = item.get('url') or ''
    expected = item.get('expected_status') or item.get('expected') or 200
    if isinstance(expected, list):
        expected = ','.join(str(x) for x in expected)
    timeout = item.get('timeout') or 5
    print('%s\t%s\t%s\t%s' % (name, url, expected, timeout))
PY
}

topology_app_services_tsv() {
    "$PYTHON_BIN" - "$TOPO_FILE" <<'PY'
import json, sys
with open(sys.argv[1], 'r', encoding='utf-8') as f:
    data = json.load(f)
services = data.get('services') or {}
for name, item in services.items():
    if name == 'control_plane' or not isinstance(item, dict):
        continue
    port = item.get('port')
    unit = item.get('unit') or ''
    if port:
        print('%s\t%s\t%s' % (name, port, unit))
PY
}

topology_control_plane_tsv() {
    "$PYTHON_BIN" - "$TOPO_FILE" <<'PY'
import json, sys
with open(sys.argv[1], 'r', encoding='utf-8') as f:
    data = json.load(f)
cp = (data.get('services') or {}).get('control_plane') or {}
if isinstance(cp, dict):
    items = cp.items()
else:
    items = []
for name, item in items:
    if not isinstance(item, dict):
        continue
    port = item.get('port') or ''
    unit = item.get('unit') or ''
    scheme = item.get('scheme') or 'http'
    status = item.get('status') or ''
    print('%s\t%s\t%s\t%s\t%s' % (name, port, unit, scheme, status))
PY
}

# 添加检查结果
add_check() {
    local name="$1"
    local status="$2"  # PASS, FAIL, WARN
    local message="$3"
    local details="${4:-}"
    
    TOTAL_CHECKS=$((TOTAL_CHECKS + 1))
    
    case "$status" in
        PASS)
            PASSED_CHECKS=$((PASSED_CHECKS + 1))
            log_info "$name: $message"
            ;;
        FAIL)
            FAILED_CHECKS=$((FAILED_CHECKS + 1))
            log_error "$name: $message"
            ;;
        WARN)
            WARNINGS=$((WARNINGS + 1))
            log_warn "$name: $message"
            ;;
    esac
    
    # 添加到结果数组
    CHECK_RESULTS+=("{\"name\":\"$name\",\"status\":\"$status\",\"message\":\"$message\",\"details\":\"$details\"}")
}

# 检查端口占用
check_port() {
    local port=$1
    local service=$2
    
    if netstat -tlnp 2>/dev/null | grep -q ":${port} "; then
        local pid=$(netstat -tlnp 2>/dev/null | grep ":${port} " | head -1 | awk '{print $7}' | cut -d'/' -f1)
        local proc=$(ps -p "$pid" -o comm= 2>/dev/null || echo "unknown")
        add_check "$service 端口" "PASS" "端口 $port 正常 (PID: $pid, $proc)" "pid:$pid,process:$proc"
        return 0
    else
        add_check "$service 端口" "FAIL" "端口 $port 未监听" ""
        return 1
    fi
}

# 检查 HTTP 服务
check_http() {
    local url=$1
    local service=$2
    local expected_code=${3:-200}
    local timeout=${4:-5}
    
    local http_code=$(curl -s -o /dev/null -w "%{http_code}" --max-time "$timeout" "$url" 2>/dev/null || echo "000")
    
    local matched="false"
    local IFS_OLD="$IFS"
    IFS=','
    for code in $expected_code; do
        if [[ "$http_code" == "$code" ]]; then matched="true"; fi
    done
    IFS="$IFS_OLD"
    if [[ "$matched" == "true" || "$http_code" == "200" ]]; then
        add_check "$service HTTP" "PASS" "HTTP $http_code" "url:$url"
        return 0
    elif [[ "$http_code" == "000" ]]; then
        add_check "$service HTTP" "FAIL" "无法连接" "url:$url"
        return 1
    else
        add_check "$service HTTP" "FAIL" "HTTP $http_code (期望 $expected_code)" "url:$url"
        return 1
    fi
}

# 检查文件系统
check_filesystem() {
    local path=$1
    local name=$2
    local min_size=${3:-0}
    
    if [[ ! -e "$path" ]]; then
        add_check "$name" "FAIL" "路径不存在: $path" ""
        return 1
    fi
    
    if [[ -f "$path" ]]; then
        local size=$(stat -c%s "$path" 2>/dev/null || stat -f%z "$path" 2>/dev/null || echo "0")
        if [[ $size -lt $min_size ]]; then
            add_check "$name" "WARN" "文件过小: $size bytes (最小 $min_size)" "path:$path,size:$size"
            return 1
        fi
        add_check "$name" "PASS" "文件正常 ($size bytes)" "path:$path"
    elif [[ -d "$path" ]]; then
        add_check "$name" "PASS" "目录存在" "path:$path"
    fi
    
    return 0
}

# 检查 Python 环境
check_python() {
    local py_path="$PYTHON_BIN"
    if [[ "$py_path" != /* ]]; then
        py_path="$(command -v "$py_path" 2>/dev/null || true)"
    fi
    if [[ -z "$py_path" || ! -x "$py_path" ]]; then
        add_check "Python 环境" "FAIL" "Python 不存在或不可执行: $py_path" ""
        return 1
    fi
    
    local version=$($py_path --version 2>&1 | cut -d' ' -f2)
    add_check "Python 版本" "PASS" "$version" "path:$py_path"
    
    # 检查关键包
    local packages=("flask" "requests" "sqlite3")
    for pkg in "${packages[@]}"; do
        if $py_path -c "import $pkg" 2>/dev/null; then
            add_check "Python 包: $pkg" "PASS" "已安装" ""
        else
            add_check "Python 包: $pkg" "WARN" "未安装" ""
        fi
    done

    # 后端专有 Python 驱动检查（PG: psycopg2）
    if is_backend pg; then
        if $py_path -c "import psycopg2" 2>/dev/null; then
            add_check "Python 包: psycopg2" "PASS" "已安装" ""
        else
            add_check "Python 包: psycopg2" "FAIL" "未安装 (DB_BACKEND=pg 必需)" ""
        fi
    fi
    
    return 0
}

# 解析仓库根目录 (健康检查需要 meta 包)
resolve_repo_root() {
    if [[ -f "${SCRIPT_DIR}/../meta/core/db_ops.py" ]]; then
        (cd "${SCRIPT_DIR}/.." && pwd)
    else
        echo "$DEPLOY_ROOT"
    fi
}

# 初始化公共 helper 的 python / repo_root 覆盖项
db_ops_env_init() {
    local py_path="$PYTHON_BIN"
    DB_OPS_PYTHON="$py_path"
    DB_OPS_REPO_ROOT="$(resolve_repo_root)"
    PG_OPS_PYTHON="$py_path"
    PG_OPS_REPO_ROOT="$DB_OPS_REPO_ROOT"
    export DB_OPS_PYTHON DB_OPS_REPO_ROOT PG_OPS_PYTHON PG_OPS_REPO_ROOT
}

# 兼容别名（Phase 5 到期）
pg_ops_env_init() { db_ops_env_init; }

# 检查服务端数据库 (§3.13 #7: 委托 meta.core.db_ops health)
check_database_pg() {
    local py_path repo_root
    py_path="$(db_ops_python)"
    repo_root="$(db_ops_repo_root)"
    local output="" rc=0
    output=$(db_ops_cli health --json 2>&1) || rc=$?
    if [[ -z "$output" || "${output:0:1}" != "{" ]]; then
        add_check "PostgreSQL 健康检查" "FAIL" "pg_ops health 执行失败(rc=$rc): ${output:-无输出}" "repo:$repo_root"
        return 1
    fi
    local report_file="$STATE_DIR/pg-health.json"
    printf '%s' "$output" > "$report_file"
    local lines
    lines=$("$py_path" - "$report_file" <<'PY'
import json, sys
try:
    data = json.load(open(sys.argv[1], encoding='utf-8'))
except Exception as exc:
    print('overall\tFAIL\tJSON 解析失败: %s' % exc)
    raise SystemExit(0)
overall = data.get('overall')
st = 'PASS' if overall == 'healthy' else ('WARN' if overall == 'degraded' else 'FAIL')
print('overall\t%s\toverall=%s dsn=%s' % (st, overall, data.get('dsn')))
for name, item in (data.get('checks') or {}).items():
    st = {'pass': 'PASS', 'warn': 'WARN', 'fail': 'FAIL'}.get(item.get('status'), 'WARN')
    print('%s\t%s\t%s' % (name, st, item.get('detail', '')))
PY
)
    local failed=0
    while IFS=$'\t' read -r name st detail; do
        if [[ -z "$name" ]]; then continue; fi
        if [[ "$name" == "overall" ]]; then
            add_check "PostgreSQL 整体" "$st" "$detail" ""
        else
            add_check "PG:$name" "$st" "$detail" ""
        fi
        if [[ "$st" == "FAIL" ]]; then failed=1; fi
    done <<< "$lines"
    return $failed
}

# 检查数据库
check_database() {
    local backend
    backend=$(resolve_db_backend)
    if [[ "$backend" == "pg" ]]; then
        check_database_pg
        return $?
    fi

    local db_path="${DB_PATH_TOPOLOGY:-$(topo_get db_path || true)}"
    local py_path="$PYTHON_BIN"
    
    if [[ ! -f "$db_path" ]]; then
        add_check "数据库文件" "FAIL" "不存在: $db_path" ""
        return 1
    fi
    
    local size=$(stat -c%s "$db_path" 2>/dev/null || stat -f%z "$db_path" 2>/dev/null || echo "0")
    if [[ $size -eq 0 ]]; then
        add_check "数据库文件" "FAIL" "文件为空" "path:$db_path"
        return 1
    fi
    
    add_check "数据库文件" "PASS" "存在 ($size bytes)" "path:$db_path"
    
    # 检查数据库可访问性
    local tables=$($py_path -c "
import sqlite3
try:
    conn = sqlite3.connect('$db_path')
    cursor = conn.cursor()
    cursor.execute(\"SELECT name FROM sqlite_master WHERE type='table'\")
    tables = [t[0] for t in cursor.fetchall()]
    conn.close()
    print(len(tables))
except Exception as e:
    print('ERROR:' + str(e))
" 2>/dev/null)
    
    if [[ "$tables" == ERROR:* ]]; then
        add_check "数据库访问" "FAIL" "${tables#ERROR:}" ""
        return 1
    elif [[ "$tables" -eq 0 ]]; then
        add_check "数据库表" "WARN" "数据库为空，没有表" ""
    else
        add_check "数据库表" "PASS" "$tables 个表" ""
    fi
    
    return 0
}

# 检查磁盘空间
check_disk_space() {
    local threshold=90
    
    local usage=$(df / 2>/dev/null | awk 'NR==2 {gsub(/%/,""); print $5}')
    
    if [[ -z "$usage" ]]; then
        add_check "磁盘空间" "WARN" "无法获取磁盘使用率" ""
        return 1
    fi
    
    if [[ $usage -ge $threshold ]]; then
        add_check "磁盘空间" "FAIL" "使用率 ${usage}% (阈值 ${threshold}%)" "usage:$usage%"
        return 1
    elif [[ $usage -ge 80 ]]; then
        add_check "磁盘空间" "WARN" "使用率 ${usage}%" "usage:$usage%"
    else
        add_check "磁盘空间" "PASS" "使用率 ${usage}%" "usage:$usage%"
    fi
    
    return 0
}

# 检查内存
check_memory() {
    local mem_info=$(free -m 2>/dev/null | awk 'NR==2{printf "%.1f", $3*100/$2}')
    
    if [[ -z "$mem_info" ]]; then
        add_check "内存使用" "WARN" "无法获取内存信息" ""
        return 1
    fi
    
    if (( $(echo "$mem_info > 90" | bc -l) )); then
        add_check "内存使用" "WARN" "使用率 ${mem_info}%" "usage:${mem_info}%"
    else
        add_check "内存使用" "PASS" "使用率 ${mem_info}%" "usage:${mem_info}%"
    fi
    
    return 0
}

# 检查当前版本 / 部署目录 (拓扑 deploy_root)
check_current_version() {
    if [[ -e "$DEPLOY_ROOT" ]]; then
        add_check "部署目录" "PASS" "$DEPLOY_ROOT" "path:$DEPLOY_ROOT"
        if [[ -L "${DEPLOY_ROOT}/../current" ]]; then
            local version=$(readlink "${DEPLOY_ROOT}/../current" | xargs basename)
            add_check "当前版本" "PASS" "$version" "path:${DEPLOY_ROOT}/../current"
        fi
    else
        add_check "部署目录" "FAIL" "不存在: $DEPLOY_ROOT" ""
        return 1
    fi
    
    return 0
}

# 检查 systemd unit 是否 active
check_systemd_unit() {
    local unit="$1"
    local label="$2"
    if [[ -z "$unit" ]]; then
        return 0
    fi
    if systemctl is-active --quiet "$unit" 2>/dev/null; then
        add_check "${label} systemd" "PASS" "${unit} active" "unit:${unit}"
        return 0
    fi
    add_check "${label} systemd" "FAIL" "${unit} 未 active" "unit:${unit}"
    return 1
}

# 控制面检查 (core_service / log_service / monitoring stack; 未部署项按拓扑 status 标 WARN)
check_control_plane() {
    local lines
    lines="$(topology_control_plane_tsv)"
    if [[ -z "$lines" ]]; then
        add_check "控制面" "WARN" "拓扑未声明 services.control_plane" ""
        return 0
    fi
    while IFS=$'\t' read -r name port unit scheme status; do
        [[ -z "$name" ]] && continue
        if [[ -n "$status" && "$status" != "active" && "$status" != "running" ]]; then
            add_check "控制面:${name}" "WARN" "未部署/未监听 (status=$status)" "status:$status"
            continue
        fi
        [[ -n "$port" ]] && check_port "$port" "控制面:${name}"
        check_systemd_unit "$unit" "控制面:${name}" || true
        if [[ -n "$port" ]]; then
            local code
            if [[ "$scheme" == "https" ]]; then
                code=$(curl -sk -o /dev/null -w "%{http_code}" --max-time 5 "https://localhost:${port}/" 2>/dev/null || echo "000")
            else
                code=$(curl -s -o /dev/null -w "%{http_code}" --max-time 5 "http://localhost:${port}/" 2>/dev/null || echo "000")
            fi
            if [[ "$code" != "000" && "$code" -lt 500 ]]; then
                add_check "控制面:${name} HTTP" "PASS" "HTTP $code" "port:$port"
            else
                add_check "控制面:${name} HTTP" "FAIL" "HTTP $code" "port:$port"
            fi
        fi
    done <<< "$lines"
    return 0
}

# 生成 JSON 报告
generate_report() {
    mkdir -p "$STATE_DIR"
    
    local timestamp=$(date -u +"%Y-%m-%dT%H:%M:%SZ")
    local overall_status="HEALTHY"
    
    if [[ $FAILED_CHECKS -gt 0 ]]; then
        overall_status="UNHEALTHY"
    elif [[ $WARNINGS -gt 0 ]]; then
        overall_status="DEGRADED"
    fi
    
    # 构建 JSON
    local checks_json="["
    local first=true
    for result in "${CHECK_RESULTS[@]}"; do
        if [[ "$first" == "true" ]]; then
            first=false
        else
            checks_json="$checks_json,"
        fi
        checks_json="$checks_json$result"
    done
    checks_json="$checks_json]"
    
    cat > "$REPORT_FILE" << EOF
{
    "timestamp": "$timestamp",
    "overall_status": "$overall_status",
    "summary": {
        "total": $TOTAL_CHECKS,
        "passed": $PASSED_CHECKS,
        "failed": $FAILED_CHECKS,
        "warnings": $WARNINGS
    },
    "checks": $checks_json
}
EOF
    
    log_debug "报告已保存: $REPORT_FILE"
}

# 显示摘要
show_summary() {
    echo ""
    echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
    echo "  健康检查摘要"
    echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
    echo ""
    echo "  总检查数: $TOTAL_CHECKS"
    echo -e "  通过: ${GREEN}$PASSED_CHECKS${NC}"
    echo -e "  失败: ${RED}$FAILED_CHECKS${NC}"
    echo -e "  警告: ${YELLOW}$WARNINGS${NC}"
    echo ""
    
    if [[ $FAILED_CHECKS -gt 0 ]]; then
        echo -e "  整体状态: ${RED}❌ 不健康${NC}"
        echo ""
        return 1
    elif [[ $WARNINGS -gt 0 ]]; then
        echo -e "  整体状态: ${YELLOW}⚠️ 降级${NC}"
        echo ""
        return 0
    else
        echo -e "  整体状态: ${GREEN}✅ 健康${NC}"
        echo ""
        return 0
    fi
}

# 显示帮助
show_help() {
    cat << EOF
用法: $(basename "$0") [选项]

健康检查脚本 - 自动化检查所有服务、数据库、依赖项的健康状态

选项:
    -h, --help          显示帮助信息
    -q, --quiet         静默模式，只输出结果
    -j, --json          只输出 JSON 报告
    -f, --fail-fast     遇到第一个失败时退出
    -c, --check <type>  只检查指定类型 (services|database|filesystem|all)

示例:
    $(basename "$0")                    # 执行完整健康检查
    $(basename "$0") -q                 # 静默模式
    $(basename "$0") -j                 # 输出 JSON 报告
    $(basename "$0") -c services        # 只检查服务

EOF
}

# 主函数
main() {
    local quiet="false"
    local json_only="false"
    local fail_fast="false"
    local check_type="all"
    
    # 解析参数
    while [[ $# -gt 0 ]]; do
        case $1 in
            -h|--help)
                show_help
                exit 0
                ;;
            -q|--quiet)
                quiet="true"
                shift
                ;;
            -j|--json)
                json_only="true"
                shift
                ;;
            -f|--fail-fast)
                fail_fast="true"
                shift
                ;;
            -c|--check)
                check_type="$2"
                shift 2
                ;;
            -*)
                log_error "未知选项: $1"
                show_help
                exit 1
                ;;
            *)
                shift
                ;;
        esac
    done
    
    # 确保日志目录存在
    mkdir -p "$LOG_DIR"
    mkdir -p "$STATE_DIR"

    db_ops_env_init
    
    if [[ "$json_only" != "true" ]]; then
        echo ""
        echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
        echo "  系统健康检查"
        echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
        echo ""
    fi
    
    # 执行检查
    if [[ "$check_type" == "all" || "$check_type" == "filesystem" ]]; then
        [[ "$quiet" != "true" ]] && log_step "检查文件系统..."
        check_filesystem "$DEPLOY_ROOT" "部署目录"
        local data_dir
        data_dir="$(dirname "${DB_PATH_TOPOLOGY:-$DEPLOY_ROOT}")"
        check_filesystem "$data_dir" "数据目录"
        check_filesystem "$LOG_DIR" "日志目录"
    fi
    
    if [[ "$check_type" == "all" || "$check_type" == "services" ]]; then
        [[ "$quiet" != "true" ]] && log_step "检查服务状态..."
        
        # 应用服务端口 + systemd unit (拓扑 services.*, 排除 control_plane)
        local svc_lines
        svc_lines="$(topology_app_services_tsv)"
        while IFS=$'\t' read -r sname port unit; do
            [[ -z "$sname" ]] && continue
            check_port "$port" "${sname}"
            check_systemd_unit "$unit" "${sname}" || true
        done <<< "$svc_lines"
        
        # HTTP 检查 (拓扑 health_check.checks 唯一真源)
        local hc_lines
        hc_lines="$(topology_health_checks_tsv)"
        while IFS=$'\t' read -r cname url expected timeout; do
            [[ -z "$cname" || -z "$url" ]] && continue
            check_http "$url" "${cname}" "${expected:-200}" "${timeout:-5}"
        done <<< "$hc_lines"
        
        # 控制面 (core_service / log_service / monitoring stack)
        check_control_plane
    fi
    
    if [[ "$check_type" == "all" || "$check_type" == "database" ]]; then
        [[ "$quiet" != "true" ]] && log_step "检查数据库..."
        check_database
    fi
    
    if [[ "$check_type" == "all" ]]; then
        [[ "$quiet" != "true" ]] && log_step "检查环境..."
        check_python
        check_current_version
        check_disk_space
        check_memory
    fi
    
    # 生成报告
    generate_report
    
    # 输出结果
    if [[ "$json_only" == "true" ]]; then
        cat "$REPORT_FILE"
    else
        show_summary
    fi
    
    # 返回状态码
    if [[ $FAILED_CHECKS -gt 0 ]]; then
        exit 1
    else
        exit 0
    fi
}

# 运行主函数
main "$@"
