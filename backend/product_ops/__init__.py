"""product_ops — 门户原生「运营产品 AI 审图决策台」。

数据源:
- mwkj listing_product_master(产品主数据,对齐 Listing app)
- mwkj listing_artwork_tasks(作图状态 enrich,只读)
- prompt_gen draw-dev(套图直出) + product_ops AI 状态/版本表

写操作:
- AI 图状态/版本写主库 product_ops_ai_* 表。
- 运营判断通过 listing.services.artwork_dashboard 写现有作图状态。
- 不修改 listing app,不写 listing_product_images。
"""
