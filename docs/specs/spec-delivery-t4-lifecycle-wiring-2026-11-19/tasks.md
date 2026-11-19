# T4 tasks

| # | 任务 | 文件 | 验收 |
|---|---|---|---|
| 1 | 追加 `delivery_facts` / `load_type_config` / `advance_milestone` | `meta/core/delivery/lifecycle.py` | T3 单测仍绿；helper 三档由服务测试覆盖 |
| 2 | shipment 六个动作改时间戳 + 派生 + 视图回查 | `meta/services/shipment_service.py` | `test_shipment_*` 全绿 |
| 3 | receipt 过账/取消/红冲改时间戳 + 派生 | `meta/services/receipt_service.py` | `test_receipt_*` / `test_transfer_order_receipt_bridge` 全绿 |
| 4 | transfer_shipment 过账/取消改时间戳 + 派生 | `meta/services/transfer_shipment_service.py` | `test_transfer_order_tbd` / `test_inventory_transfer_bridge` 全绿 |
| 5 | 兼容视图 v305（追加列 + 内部单据 posted 映射 + 触发器重建） | `meta/migrations/v305__delivery_compat_view_lifecycle.py` | `--verify` PASS；`sync_schema --check` 无漂移 |
| 6 | 回归 + 提交 | — | `python d:\filework\test.py --single ...` 全绿；commit `[pm-authorized] feat(delivery): T4 三服务接入生命周期派生` |
