"""The shop's filters (place on the car, seller, in stock) and the part page's extra details."""

from datetime import UTC, datetime

import pytest
from sqlalchemy.orm import Session, sessionmaker
from starlette.testclient import TestClient

from app.database import get_session
from app.main import app
from app.models import (
    Category,
    CategoryAttribute,
    Product,
    ProductAttribute,
    ProductMedia,
    Supplier,
    SupplierOffer,
)
from app.normalization import normalize_text
from tests.test_better_search import make_engine


@pytest.fixture
def client():
    engine = make_engine()
    with Session(engine) as session:
        sellers = [Supplier(name=name, normalized_name=normalize_text(name)) for name in ("KOREA", "BOSKOS")]
        session.add_all(sellers)
        session.add(Category(id="CAT-T", name_uz="Amortizator"))
        session.flush()
        shock = session.get(Product, "SHOCK-N")
        shock.position, shock.category_id, shock.weight_kg = "REAR", "CAT-T", 2.5
        front = Product(
            id="SHOCK-F", name="AMORTIZATOR OLDI", normalized_name="amortizator oldi",
            position="FRONT", search_text="amortizator oldi", audit_status="CONFIRMED",
        )
        session.add(front)
        for number, (product, seller, stock) in enumerate(
            [(shock, 0, 4), (shock, 1, 0), (front, 1, 2)]
        ):
            session.add(SupplierOffer(
                source_offer_id=f"O{number}", supplier=sellers[seller], product=product,
                price=100 + number, stock_qty=stock, updated_at=datetime.now(UTC),
            ))
        session.add(CategoryAttribute(
            category_id="CAT-T", attribute_code="rod_mm", name_uz="Shtok diametri",
            name_ru="Диаметр штока", unit="mm", sort_order=1,
        ))
        session.add_all([
            ProductAttribute(product_id="SHOCK-N", attribute_code="rod_mm", value="20"),
            ProductMedia(id="M1", product_id="SHOCK-N", media_type="IMAGE", url_or_path="https://img.example/b.jpg"),
            ProductMedia(id="M2", product_id="SHOCK-N", media_type="IMAGE", url_or_path="https://img.example/a.jpg", is_primary=True),
            ProductMedia(id="M3", product_id="SHOCK-N", media_type="IMAGE", url_or_path="C:\\photos\\a.jpg"),
            ProductMedia(id="M4", product_id="SHOCK-N", media_type="IMAGE", url_or_path="javascript:alert(1)"),
        ])
        session.commit()
    factory = sessionmaker(bind=engine)

    def override():
        with factory() as session:
            yield session

    app.dependency_overrides[get_session] = override
    yield TestClient(app)
    app.dependency_overrides.clear()


def search(client, **params):
    response = client.get("/api/v1/search", params={"q": "amortizator", **params})
    assert response.status_code == 200, response.text
    return response.json()


def test_filters_narrow_the_cards_and_keep_the_other_choices(client) -> None:
    everything = search(client)
    assert everything["total"] == 3
    assert everything["position_counts"] == {"REAR": 2, "FRONT": 1}
    assert {row["name"]: row["count"] for row in everything["seller_facets"]} == {"KOREA": 1, "BOSKOS": 2}
    assert everything["in_stock_count"] == 2

    rear = search(client, position="REAR")
    assert {item["id"] for item in rear["items"]} == {"SHOCK-N"}
    assert rear["position_counts"] == everything["position_counts"]

    boskos = next(row["id"] for row in everything["seller_facets"] if row["name"] == "BOSKOS")
    assert search(client, seller=boskos)["total"] == 2
    assert [item["id"] for item in search(client, seller=boskos, in_stock=True)["items"]] == ["SHOCK-F"]
    in_stock = search(client, in_stock=True)
    assert in_stock["total"] == 2
    # Every count is what choosing it would show with the other filters on.
    assert in_stock["position_counts"] == {"REAR": 1, "FRONT": 1}
    assert {row["name"]: row["count"] for row in rear["seller_facets"]} == {"KOREA": 1, "BOSKOS": 1}
    assert rear["in_stock_count"] == 1


def test_pages_follow_each_other(client) -> None:
    pages = [search(client, limit=1, offset=offset)["items"][0]["offer_id"] for offset in range(3)]
    assert len(set(pages)) == 3


def test_part_page_has_photos_sizes_and_named_attributes(client) -> None:
    part = client.get("/api/v1/products/SHOCK-N").json()
    assert part["images"] == ["https://img.example/a.jpg", "https://img.example/b.jpg"]
    assert float(part["weight_kg"]) == 2.5
    assert part["attributes"] == [{
        "attribute_code": "rod_mm", "value": "20", "unit": "mm",
        "name_uz": "Shtok diametri", "name_ru": "Диаметр штока",
    }]
    assert search(client, position="REAR")["items"][0]["image"] == "https://img.example/a.jpg"


def test_show_more_is_not_counted_as_a_new_search(client, monkeypatch) -> None:
    from app.main import settings

    monkeypatch.setattr(settings, "pilot_mode", True)
    assert search(client, limit=1).get("search_event_id")
    assert "search_event_id" not in search(client, limit=1, offset=1)
