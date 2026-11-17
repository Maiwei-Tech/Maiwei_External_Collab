"""库存异常镜像的两张固定来源；消费者不需导入同步或 HTTP 模块。"""
from dataclasses import dataclass


@dataclass(frozen=True)
class ExceptionSource:
    source_id: int
    source_token: str
    sheet_id: str
    source_name: str
    header_row: int
    headers: tuple[tuple[int, str], ...]
    handling_date_column: int
    handling_result_column: int

    @property
    def source_url(self):
        return f"https://example.invalid/demo-document"



NEW_PRODUCT_SOURCE = ExceptionSource(
    source_id=1, source_token="demoexternalidentifier0002", sheet_id="0losYN",
    source_name="2026新品异常", header_row=2,
    headers=((4, "组合sku"), (5, "单SKU"), (6, "详情"), (7, "不良数"),
             (8, "采购单号"), (15, "处理日期"), (18, "处理结果"), (20, "是否补货")),
    handling_date_column=15, handling_result_column=18,
)
AMAZON_SOURCE = ExceptionSource(
    source_id=2, source_token="demoexternalidentifier0001", sheet_id="0waXYC",
    source_name="亚马逊异常", header_row=3,
    headers=((4, "组合SKU"), (5, "单SKU"), (6, "描述"), (7, "不良数"),
             (8, "采购单号"), (14, "处理日期"), (17, "处理结果"), (20, "是否补货")),
    handling_date_column=14, handling_result_column=17,
)
EXCEPTION_SOURCES = (NEW_PRODUCT_SOURCE, AMAZON_SOURCE)
SOURCE_BY_ID = {source.source_id: source for source in EXCEPTION_SOURCES}
