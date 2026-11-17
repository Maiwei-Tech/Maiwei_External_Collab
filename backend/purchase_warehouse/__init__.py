"""采购仓库流程模块(收货→质检→组装→入库→出库拣货)。

第 1 期骨架(方案见 docs/operations/purchase-warehouse-flow-scheme.md §8.2):
- 过程数据写主库 PostgreSQL bi_portal(purchase_warehouse_flow_nodes / _sku_shelves)。
- 采购源 caigoudan 只读查 mwkj MySQL(见 source.py)。
"""
