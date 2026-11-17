"""See the collaboration README for environment and data scope."""
import os


def sp_storage_v2_enabled() -> bool:
    return os.environ.get("SP_REPORT_STORAGE_V2", "1") == "1"


def sp_config_table() -> str:
    return "sp_report_current" if sp_storage_v2_enabled() else "sp_report"


def sp_mapping_table() -> str:
    return "sp_ad_product_map" if sp_storage_v2_enabled() else "sp_report"
