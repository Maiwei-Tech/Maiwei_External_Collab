"""任务资料准备：来源按门户配置选择，生成内核仍不访问网络。"""
from dataclasses import asdict, replace

from fba_inbound.plan_parser import parse_fba_plan
from . import params, online_settings
from .destination import warehouse_row as amazon_warehouse_row
from .online_source import AthenaReader, OnlineSource, OnlineSourceError, SheetBinding
from .vendors import get_vendor


def generate_invoice(request, *, require_online=False, **kwargs):
    from .engine import generate_invoice as generate
    if not online_settings.enabled():
        if require_online:
            raise OnlineSourceError("在线资料服务暂未开启，补资料任务保持原来源，请联系管理员")
        return generate(request, **kwargs)
    from listing.db import get_db_engine
    configuration = online_settings.load(get_db_engine())
    data = configuration["data"]
    entry = data["departments"].get(request.department) or {"source": "nas"}
    if entry["source"] != "feishu":
        if require_online:
            raise OnlineSourceError("本部门已停止在线资料来源，补资料任务不能自动改用 NAS")
        return generate(request, **kwargs)
    binding = entry["countries"].get(request.country)
    if not binding:
        raise OnlineSourceError(f"{request.department}尚未绑定{request.country}的在线海关资料")
    plan = parse_fba_plan(request.plan_bytes, request.plan_filename, minimum_ship_date=request.today,
                          fallback_transport=request.transport_kind, fallback_ship_date=request.fallback_ship_date)
    reader = AthenaReader()
    try:
        source = OnlineSource(reader, kwargs["image_cache"] / "online", on_progress=kwargs.get("on_progress"))
        materials = source.customs(SheetBinding(**binding), [item.sku for item in plan.items],
                                   include_images=get_vendor(request.vendor_key).has_images)
        evidence = {**materials.evidence, "settings_version": configuration["version"],
                    "values": {sku: asdict(row) for sku, row in materials.customs.items()}}
        if data.get("vat"):
            vat, evidence["vat"] = source.auxiliary(SheetBinding(**data["vat"]), plan.shop_name, width=4)
        else:
            vat = params.load_vat_row(kwargs["source_root"], plan.shop_name)
        warehouse = None
        if not amazon_warehouse_row(request.destination_address, request.warehouse_code):
            if data.get("warehouse"):
                warehouse, evidence["warehouse"] = source.auxiliary(
                    SheetBinding(**data["warehouse"]), request.warehouse_code or "", width=9,
                )
            else:
                warehouse = params.load_warehouse_row(kwargs["source_root"], request.warehouse_code)
        materials = replace(materials, vat_row=vat, warehouse_row=warehouse, evidence=evidence)
        return generate(request, **kwargs, materials=materials)
    finally:
        reader.close()
