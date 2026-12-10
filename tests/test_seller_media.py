"""Seller pictures (app/media.py): the shop logo and photos of each part."""

from io import BytesIO

from PIL import Image
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import MediaImage, SupplierOffer
from tests import test_fulfillment
from tests.test_fulfillment import seller_login

# The delivery tests' database (three sellers, one product each) and client.
engine = test_fulfillment.engine
client = test_fulfillment.client

PORTAL = "/api/v1/seller-portal"


def picture(size=(900, 600), color="red", mode="RGB", fmt="JPEG", exif_gps=False) -> bytes:
    image = Image.new(mode, size, color)
    out = BytesIO()
    if exif_gps:
        exif = Image.Exif()
        exif[0x8825] = {2: (41.0, 18.0, 0.0)}  # a GPS latitude, as a phone would write it
        image.save(out, fmt, exif=exif)
    else:
        image.save(out, fmt)
    return out.getvalue()


def upload(client, url, data, name="photo.jpg", kind="image/jpeg"):
    return client.post(url, files={"file": (name, data, kind)})


def served(client, url):
    response = client.get(url)
    assert response.status_code == 200, response.text
    return response, Image.open(BytesIO(response.content))


def test_a_seller_adds_a_logo_and_buyers_see_it(client) -> None:
    seller_login(client, "A")
    response = upload(client, f"{PORTAL}/logo", picture(fmt="PNG", mode="RGBA", color=(0, 0, 0, 0)), "logo.png", "image/png")
    assert response.status_code == 200, response.text
    url = response.json()["logo_url"]
    assert url.startswith("/media/logo/")
    # The panel and the shop both carry the link.
    assert client.get(f"{PORTAL}/summary").json()["shop"]["logo_url"] == url
    offer = client.get("/api/v1/products/P-A").json()["offers"][0]
    assert offer["supplier"]["logo_url"] == url
    # Re-encoded as WebP, at most 512 px, transparency kept, cached for a year.
    reply, image = served(client, url)
    assert reply.headers["content-type"] == "image/webp"
    assert "immutable" in reply.headers["cache-control"]
    assert max(image.size) == 512 and image.mode == "RGBA"
    _, small = served(client, f"{url}&size=thumb")
    assert max(small.size) == 160
    # A new logo gets a new link; removing it clears it everywhere.
    again = upload(client, f"{PORTAL}/logo", picture()).json()["logo_url"]
    assert again != url
    assert client.delete(f"{PORTAL}/logo").status_code == 204
    assert client.get(f"{PORTAL}/summary").json()["shop"]["logo_url"] is None
    assert client.get(url).status_code == 404


def test_a_seller_adds_orders_and_removes_part_photos(client, engine) -> None:
    seller_login(client, "A")
    url = f"{PORTAL}/products/1/photos"
    first = upload(client, url, picture(size=(3000, 2000), color="red", exif_gps=True))
    assert first.status_code == 200, first.text
    second = upload(client, url, picture(color="blue")).json()["photos"]
    assert len(second) == 2
    # The photos reach the panel's list and the buyer's part page.
    row = client.get(f"{PORTAL}/products").json()["items"][0]
    assert row["photos"] == second
    assert client.get("/api/v1/products/P-A").json()["offers"][0]["photos"] == second
    # Shrunk to 1600 px with a 480 px thumbnail, and the phone's GPS data is gone.
    _, image = served(client, second[0])
    assert image.size == (1600, 1067) and not image.getexif()
    _, thumb = served(client, f"{second[0]}&size=thumb")
    assert max(thumb.size) == 480
    # The blue photo becomes the main one.
    reordered = client.post(f"{url}/1/main").json()["photos"]
    _, main = served(client, reordered[0])
    assert main.getpixel((10, 10))[2] > 200
    assert reordered[0] != second[0]  # a new stamp, so browsers do not show the old picture
    # Removing the main photo leaves the red one first.
    left = client.delete(f"{url}/0").json()["photos"]
    assert len(left) == 1
    _, red = served(client, left[0])
    assert red.getpixel((10, 10))[0] > 200
    with Session(engine) as session:
        assert session.get(SupplierOffer, 1).photo_count == 1
        assert session.scalar(select(func.count()).select_from(MediaImage)) == 1


def test_a_seller_cannot_touch_another_sellers_photos(client) -> None:
    seller_login(client, "B")
    assert upload(client, f"{PORTAL}/products/2/photos", picture()).status_code == 200
    seller_login(client, "A")
    # Offer 2 is seller B's: not found for seller A.
    assert upload(client, f"{PORTAL}/products/2/photos", picture()).status_code == 404
    assert client.delete(f"{PORTAL}/products/2/photos/0").status_code == 404
    assert client.post(f"{PORTAL}/products/2/photos/0/main").status_code == 404


def test_uploads_must_be_real_pictures_of_a_useful_size(client) -> None:
    url = f"{PORTAL}/products/1/photos"
    assert upload(client, url, picture()).status_code == 401  # not logged in
    seller_login(client, "A")
    fake = upload(client, url, b"<script>alert(1)</script>", "x.jpg")
    assert fake.status_code == 422 and fake.json()["detail"]["code"] == "image_bad"
    tiny = upload(client, url, picture(size=(60, 60)))
    assert tiny.status_code == 422 and tiny.json()["detail"]["code"] == "image_small"
    huge = upload(client, url, b"0" * (12 * 1024 * 1024 + 1))
    assert huge.status_code == 413
    for _ in range(8):
        assert upload(client, url, picture()).status_code == 200
    full = upload(client, url, picture())
    assert full.status_code == 409 and full.json()["detail"]["code"] == "too_many_photos"
