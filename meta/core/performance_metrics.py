# -*- coding: utf-8 -*-
"""性能指标与计时中性工具。

供运行时性能套件（meta.core.permission_benchmark_suite）与性能测试
（meta.tests.performance.performance_base 兼容导出）共用，避免运行时
反向 import 测试包。
"""
import time
import statistics
from typing import List, Dict, Any, Optional
from dataclasses import dataclass, field
from contextlib import contextmanager


@dataclass
class PerformanceMetric:
    """性能指标"""
    name: str
    value: float
    unit: str
    iterations: int = 1
    min_value: float = 0.0
    max_value: float = 0.0
    std_dev: float = 0.0
    percentile_95: float = 0.0
    percentile_99: float = 0.0
    metadata: Dict[str, Any] = field(default_factory=dict)


class PerformanceTimer:
    """高精度性能计时器

    支持多次迭代、统计分析、百分位数计算。

    使用示例：
    ```python
    timer = PerformanceTimer("query_test")

    for _ in range(100):
        timer.start()
        # 执行被测代码
        timer.stop()

    metric = timer.get_metric()
    print(f"平均耗时: {metric.value:.2f}ms")
    print(f"P95: {metric.percentile_95:.2f}ms")
    ```
    """

    def __init__(self, name: str, unit: str = "ms"):
        self.name = name
        self.unit = unit
        self._start_time: Optional[float] = None
        self._measurements: List[float] = []
        self._metadata: Dict[str, Any] = {}

    def start(self):
        """开始计时"""
        self._start_time = time.perf_counter()

    def stop(self) -> float:
        """停止计时并记录测量值"""
        if self._start_time is None:
            raise RuntimeError("Timer not started")

        elapsed = time.perf_counter() - self._start_time
        self._measurements.append(elapsed)
        self._start_time = None
        return elapsed

    def reset(self):
        """重置计时器"""
        self._start_time = None
        self._measurements.clear()
        self._metadata.clear()

    def set_metadata(self, key: str, value: Any):
        """设置元数据"""
        self._metadata[key] = value

    def get_measurements(self) -> List[float]:
        """获取所有测量值（秒）"""
        return self._measurements.copy()

    def get_measurements_ms(self) -> List[float]:
        """获取所有测量值（毫秒）"""
        return [m * 1000 for m in self._measurements]

    def get_metric(self) -> PerformanceMetric:
        """生成性能指标"""
        if not self._measurements:
            return PerformanceMetric(
                name=self.name,
                value=0,
                unit=self.unit,
            )

        measurements_ms = self.get_measurements_ms()

        return PerformanceMetric(
            name=self.name,
            value=statistics.mean(measurements_ms),
            unit=self.unit,
            iterations=len(measurements_ms),
            min_value=min(measurements_ms),
            max_value=max(measurements_ms),
            std_dev=statistics.stdev(measurements_ms) if len(measurements_ms) > 1 else 0,
            percentile_95=self._percentile(measurements_ms, 95),
            percentile_99=self._percentile(measurements_ms, 99),
            metadata=self._metadata.copy(),
        )

    @staticmethod
    def _percentile(data: List[float], percentile: int) -> float:
        """计算百分位数"""
        if not data:
            return 0
        sorted_data = sorted(data)
        index = (len(sorted_data) - 1) * percentile / 100
        lower = int(index)
        upper = lower + 1
        if upper >= len(sorted_data):
            return sorted_data[-1]
        weight = index - lower
        return sorted_data[lower] * (1 - weight) + sorted_data[upper] * weight


@contextmanager
def performance_context(name: str, metadata: Dict[str, Any] = None):
    """性能测量上下文管理器

    使用示例：
    ```python
    with performance_context("database_query") as timer:
        # 执行被测代码
        execute_query()

    metric = timer.get_metric()
    ```
    """
    timer = PerformanceTimer(name)
    if metadata:
        for k, v in metadata.items():
            timer.set_metadata(k, v)

    timer.start()
    try:
        yield timer
    finally:
        timer.stop()
