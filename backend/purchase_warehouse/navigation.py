"""运营仓库确认的通知深链；仓库现场作业与退货执行入口独立保留。"""


def product_confirmation_url(base_url: str, unit_id: int) -> str:
    return f"{base_url.rstrip('/')}/#/warehouse-confirmation/index?tab=product&unit={unit_id}"


def exception_confirmation_url(base_url: str, exception_id: int) -> str:
    return f"{base_url.rstrip('/')}/#/warehouse-confirmation/index?tab=exception&id={exception_id}"
