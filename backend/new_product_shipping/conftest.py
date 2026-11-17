"""Keep the existing isolated shipping fixtures' puhuo warehouse ID at 2."""
import pytest


@pytest.fixture(autouse=True)
def isolated_customs_name_source(monkeypatch):
    
    
    from new_product_shipping import customs_names
    monkeypatch.setattr(customs_names, "get_db_engine", lambda: None)
    monkeypatch.setattr(customs_names.online_settings, "load", lambda _, **kwargs: {"data": {"departments": {}}})


@pytest.fixture(autouse=True)
def fixture_puhuo_warehouse(monkeypatch, request):
    
    
    if request.module.__name__.endswith("test_puhuo_warehouse"):
        return
    from new_product_shipping import service
    monkeypatch.setattr(service, "PUHUO_WAREHOUSE_ID", "2")


@pytest.fixture
def unrestricted_warehouse_sources(monkeypatch):
    
    
    from new_product_shipping import service
    monkeypatch.setattr(service, "destination_warehouse", lambda destination: None)
