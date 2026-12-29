# -*- coding: utf-8 -*-
"""
数据库系统管理 API

提供数据库健康检查、监控指标、维护操作等端点：
- GET  /api/v1/system/database/health          健康检查
- GET  /api/v1/system/database/metrics          监控指标
- GET  /api/v1/system/database/metrics/prometheus  Prometheus 格式
- GET  /api/v1/system/database/slow-queries     慢查询列表
- POST /api/v1/system/database/vacuum           VACUUM 回收空间
- POST /api/v1/system/database/analyze          ANALYZE 更新统计
- POST /api/v1/system/database/integrity-check  完整性检查
- POST /api/v1/system/database/wal-checkpoint   手动 checkpoint
- POST /api/v1/system/database/reindex          重建索引
"""

from flask import Blueprint, request, jsonify
from meta.services.auth_middleware import login_required, is_admin
import logging
from meta.core import db_ops

logger = logging.getLogger(__name__)

database_bp = Blueprint('database', __name__, url_prefix='/api/v1/system/database')

_data_source = None
_monitor = None
_slow_query_logger = None
_prometheus_exporter = None
_checkpoint_manager = None


def init_database_services(data_source=None, monitor=None, slow_query_logger=None,
                           prometheus_exporter=None, checkpoint_manager=None):
    global _data_source, _monitor, _slow_query_logger, _prometheus_exporter, _checkpoint_manager
    _data_source = data_source
    _monitor = monitor
    _slow_query_logger = slow_query_logger
    _prometheus_exporter = prometheus_exporter
    _checkpoint_manager = checkpoint_manager


def _get_data_source():
    global _data_source
    if _data_source is None:
        from meta.core.datasource import get_platform_data_source
        _data_source = get_platform_data_source()
    return _data_source


def _ops_provider(ds):
    """按数据源方言解析运维 provider，维护操作不得按后端名分支。"""
    return db_ops.provider_for_dialect(getattr(ds, 'dialect', None))


@database_bp.route('/health', methods=['GET'])
@login_required
def database_health():
    ds = _get_data_source()
    health = ds.health_check()
    return jsonify({"data": health})


@database_bp.route('/metrics', methods=['GET'])
@login_required
def database_metrics():
    if _monitor:
        metrics = _monitor.collect_metrics()
    else:
        ds = _get_data_source()
        # [FIX BUG-003] 兼容 sqlite ds 没有 get_pool_stats / get_write_queue_stats
        # 用 getattr 提供默认值, 避免 AttributeError → 500
        metrics = {
            "pool": getattr(ds, 'get_pool_stats', lambda: {"active": 0, "idle": 0, "max": 0})(),
            "write_queue": getattr(ds, 'get_write_queue_stats', lambda: {"depth": 0, "pending": 0})(),
            "health": ds.health_check(),
        }
    return jsonify({"data": metrics})


@database_bp.route('/metrics/prometheus', methods=['GET'])
def database_metrics_prometheus():
    if _prometheus_exporter:
        output = _prometheus_exporter.generate_latest()
    else:
        output = "# Prometheus exporter not configured\n"
    return output, 200, {'Content-Type': 'text/plain; version=0.0.4; charset=utf-8'}


@database_bp.route('/slow-queries', methods=['GET'])
@login_required
def database_slow_queries():
    if _slow_query_logger:
        limit = request.args.get('limit', 20, type=int)
        queries = _slow_query_logger.get_recent(limit=limit)
        stats = _slow_query_logger.get_stats()
        return jsonify({"data": {"queries": queries, "stats": stats}})
    return jsonify({"data": {"queries": [], "stats": {"enabled": False}}})


@database_bp.route('/vacuum', methods=['POST'])
@login_required
def database_vacuum():
    if not is_admin():
        return jsonify({"error": "您没有执行此操作的权限，需要管理员权限"}), 403
    ds = _get_data_source()
    provider = _ops_provider(ds)
    mode = request.args.get('mode', 'dry-run')
    if mode == 'dry-run':
        return jsonify({"data": provider.maintenance_vacuum_dry_run(ds)})
    if mode == 'force':
        if not provider.maintenance_capabilities().get('vacuum_force'):
            return jsonify({
                "error": provider.maintenance_unsupported_message('vacuum_force')
            }), 501
        try:
            return jsonify({"data": provider.maintenance_vacuum_force(ds)})
        except Exception as e:
            return jsonify({"error": str(e)}), 500
    return jsonify({"error": "Invalid mode. Use 'dry-run' (default) or 'force'"}), 400


@database_bp.route('/analyze', methods=['POST'])
@login_required
def database_analyze():
    if not is_admin():
        return jsonify({"error": "您没有执行此操作的权限，需要管理员权限"}), 403
    ds = _get_data_source()
    provider = _ops_provider(ds)
    if not provider.maintenance_capabilities().get('analyze'):
        return jsonify({
            "error": provider.maintenance_unsupported_message('analyze')
        }), 501
    try:
        return jsonify({"data": provider.maintenance_analyze(ds)})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@database_bp.route('/integrity-check', methods=['POST'])
@login_required
def database_integrity_check():
    if not is_admin():
        return jsonify({"error": "您没有执行此操作的权限，需要管理员权限"}), 403
    ds = _get_data_source()
    provider = _ops_provider(ds)
    if not provider.maintenance_capabilities().get('integrity_check'):
        return jsonify({
            "error": provider.maintenance_unsupported_message('integrity_check')
        }), 501
    try:
        return jsonify({"data": provider.maintenance_integrity_check(ds)})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@database_bp.route('/wal-checkpoint', methods=['POST'])
@login_required
def database_wal_checkpoint():
    if not is_admin():
        return jsonify({"error": "您没有执行此操作的权限，需要管理员权限"}), 403
    # [V007.39 BUG-FIX] 默认 TRUNCATE → PASSIVE (TRUNCATE 截断 WAL → 读连接失效 → disk I/O error)
    mode = request.args.get('mode', 'PASSIVE')
    if mode not in ('PASSIVE', 'TRUNCATE', 'RESTART', 'FULL'):
        return jsonify({"error": "Invalid checkpoint mode: {0}".format(mode)}), 400
    ds = _get_data_source()
    provider = _ops_provider(ds)
    if not provider.maintenance_capabilities().get('wal_checkpoint'):
        return jsonify({
            "error": provider.maintenance_unsupported_message('wal_checkpoint')
        }), 501
    try:
        result = provider.maintenance_wal_checkpoint(ds, mode, _checkpoint_manager)
        return jsonify({"data": result})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@database_bp.route('/reindex', methods=['POST'])
@login_required
def database_reindex():
    if not is_admin():
        return jsonify({"error": "您没有执行此操作的权限，需要管理员权限"}), 403
    ds = _get_data_source()
    provider = _ops_provider(ds)
    if not provider.maintenance_capabilities().get('reindex'):
        return jsonify({
            "error": provider.maintenance_unsupported_message('reindex')
        }), 501
    try:
        return jsonify({"data": provider.maintenance_reindex(ds)})
    except Exception as e:
        return jsonify({"error": str(e)}), 500
