"""Product-image tests never connect to the shared business database."""
import pytest


@pytest.fixture(autouse=True)
def isolated_product_photos(monkeypatch):
    from procurement_clearance import images
    monkeypatch.setattr(images, 'product_images', lambda skus: {})
