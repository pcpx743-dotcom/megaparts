"""Seller pictures: the shop logo and photos of the parts a seller lists.

- Sellers upload from their panel (/seller, their own login). Every file is opened with Pillow,
  turned upright, shrunk and saved again as WebP, so what is served is always a clean picture of
  a known size: no camera data (GPS location included), no file that only pretends to be an image.
- Pictures live in the database (media_images), not on the web server's disk, which the demo's
  host wipes on every deploy.
- Buyers get them at /media/... links that carry a version stamp, so browsers keep them for a
  year and a new upload simply has a new link. `?size=thumb` gives the small copy for lists.
"""

from __future__ import annotations

import time
from io import BytesIO
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile
from PIL import Image, ImageOps, UnidentifiedImageError
from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_session
from app.media_links import logo_url, photo_urls
from app.models import MediaImage, Supplier, SupplierOffer
from app.seller_auth import SellerDep

settings = get_settings()
SessionDep = Annotated[Session, Depends(get_session)]

LOGO, OFFER = "LOGO", "OFFER"
MAX_UPLOAD = 12 * 1024 * 1024   # a phone photo fits; anything bigger is refused before decoding
MAX_PHOTOS = 8                  # per part
MIN_SIDE = 120                  # smaller than this is not a useful picture of a part
SIZES = {LOGO: (512, 160), OFFER: (1600, 480)}  # longest side of the full and the small copy
ACCEPTED = {"JPEG", "PNG", "WEBP", "GIF", "BMP", "MPO"}
# A small file that unpacks to a huge picture is refused (about 40 megapixels at most).
Image.MAX_IMAGE_PIXELS = 40_000_000
CACHE = "public, max-age=31536000, immutable"


def _refuse(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


def _stamp() -> int:
    # A new number for each change (milliseconds, folded to fit the column), so a changed
    # picture always gets a new link.
    return int(time.time() * 1000) % 2_000_000_000


# ---------- Turning an upload into a picture ----------


def _encode(image: Image.Image, side: int) -> bytes:
    copy = image.copy()
    copy.thumbnail((side, side), Image.Resampling.LANCZOS)
    out = BytesIO()
    copy.save(out, "WEBP", quality=82, method=4)
    return out.getvalue()


def process(raw: bytes, kind: str) -> tuple[bytes, bytes, int, int]:
    """The full and the small WebP copy, and the full copy's size. Raises a 422 for anything
    that is not a usable picture."""
    try:
        with Image.open(BytesIO(raw)) as source:
            if source.format not in ACCEPTED:
                raise _refuse(422, "image_type", "Send a JPG, PNG or WebP picture")
            source.seek(0)  # the first frame of an animation
            image = ImageOps.exif_transpose(source)
            image.load()
    except HTTPException:
        raise
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError, SyntaxError) as error:
        raise _refuse(422, "image_bad", "This file is not a picture we can read") from error
    if min(image.size) < MIN_SIDE:
        raise _refuse(422, "image_small", f"The picture is too small: at least {MIN_SIDE} px a side")
    # Logos keep a transparent background; photos are flattened onto white.
    has_alpha = image.mode in ("RGBA", "LA", "PA") or (image.mode == "P" and "transparency" in image.info)
    if kind == LOGO and has_alpha:
        image = image.convert("RGBA")
    elif has_alpha:
        flat = Image.new("RGB", image.size, "white")
        flat.paste(image.convert("RGBA"), mask=image.convert("RGBA").getchannel("A"))
        image = flat
    else:
        image = image.convert("RGB")
    full_side, thumb_side = SIZES[kind]
    data = _encode(image, full_side)
    thumb = _encode(image, thumb_side)
    with Image.open(BytesIO(data)) as saved:
        width, height = saved.size
    return data, thumb, width, height


async def _read(file: UploadFile) -> bytes:
    raw = await file.read(MAX_UPLOAD + 1)
    if len(raw) > MAX_UPLOAD:
        raise _refuse(413, "image_large", "The file is larger than 12 MB")
    if not raw:
        raise _refuse(422, "image_bad", "The file is empty")
    return raw


# ---------- Seller panel ----------

seller_router = APIRouter(prefix=f"{settings.api_prefix}/seller-portal", tags=["Seller panel"])


class LogoOut(BaseModel):
    logo_url: str | None = None


class PhotosOut(BaseModel):
    offer_id: int
    photos: list[str]


@seller_router.post("/logo", response_model=LogoOut)
async def upload_logo(supplier: SellerDep, session: SessionDep, file: Annotated[UploadFile, File()]) -> LogoOut:
    data, thumb, width, height = process(await _read(file), LOGO)
    session.execute(delete(MediaImage).where(MediaImage.kind == LOGO, MediaImage.owner_id == supplier.id))
    session.add(MediaImage(kind=LOGO, owner_id=supplier.id, supplier_id=supplier.id, position=0,
                           content_type="image/webp", data=data, thumb=thumb, width=width, height=height))
    supplier.logo_version = _stamp()
    session.commit()
    return LogoOut(logo_url=logo_url(supplier))


@seller_router.delete("/logo", status_code=204)
def remove_logo(supplier: SellerDep, session: SessionDep) -> None:
    session.execute(delete(MediaImage).where(MediaImage.kind == LOGO, MediaImage.owner_id == supplier.id))
    supplier.logo_version = None
    session.commit()


def _own_offer(session: Session, supplier: Supplier, offer_id: int) -> SupplierOffer:
    offer = session.get(SupplierOffer, offer_id)
    # Another seller's part is not found, not forbidden.
    if offer is None or offer.supplier_id != supplier.id:
        raise HTTPException(status_code=404, detail="Product not found")
    return offer


def _photos(session: Session, offer: SupplierOffer) -> list[MediaImage]:
    return list(session.scalars(select(MediaImage).where(
        MediaImage.kind == OFFER, MediaImage.owner_id == offer.id).order_by(MediaImage.position)))


def _renumber(session: Session, offer: SupplierOffer, photos: list[MediaImage]) -> PhotosOut:
    """Save `photos` in this order as positions 0, 1, 2... (the unique rule on positions holds
    between steps: they go out of the way first)."""
    for index, photo in enumerate(photos):
        photo.position = -1 - index
    session.flush()
    for index, photo in enumerate(photos):
        photo.position = index
    offer.photo_count = len(photos)
    offer.photo_version = _stamp() if photos else None
    session.commit()
    return PhotosOut(offer_id=offer.id, photos=photo_urls(offer))


@seller_router.post("/products/{offer_id}/photos", response_model=PhotosOut)
async def upload_photo(offer_id: int, supplier: SellerDep, session: SessionDep,
                       file: Annotated[UploadFile, File()]) -> PhotosOut:
    offer = _own_offer(session, supplier, offer_id)
    photos = _photos(session, offer)
    if len(photos) >= MAX_PHOTOS:
        raise _refuse(409, "too_many_photos", f"A part can have {MAX_PHOTOS} photos at most")
    data, thumb, width, height = process(await _read(file), OFFER)
    photo = MediaImage(kind=OFFER, owner_id=offer.id, supplier_id=supplier.id, position=len(photos),
                       content_type="image/webp", data=data, thumb=thumb, width=width, height=height)
    session.add(photo)
    return _renumber(session, offer, [*photos, photo])


@seller_router.delete("/products/{offer_id}/photos/{position}", response_model=PhotosOut)
def remove_photo(offer_id: int, position: int, supplier: SellerDep, session: SessionDep) -> PhotosOut:
    offer = _own_offer(session, supplier, offer_id)
    photos = _photos(session, offer)
    if not 0 <= position < len(photos):
        raise HTTPException(status_code=404, detail="Photo not found")
    session.delete(photos.pop(position))
    session.flush()
    return _renumber(session, offer, photos)


@seller_router.post("/products/{offer_id}/photos/{position}/main", response_model=PhotosOut)
def make_main(offer_id: int, position: int, supplier: SellerDep, session: SessionDep) -> PhotosOut:
    """The chosen photo becomes the first one, the one buyers see in lists."""
    offer = _own_offer(session, supplier, offer_id)
    photos = _photos(session, offer)
    if not 0 <= position < len(photos):
        raise HTTPException(status_code=404, detail="Photo not found")
    photos.insert(0, photos.pop(position))
    return _renumber(session, offer, photos)


# ---------- Public links ----------

public_router = APIRouter(prefix="/media", include_in_schema=False)
Size = Annotated[str, Query(pattern="^(full|thumb)$")]


def _send(image: MediaImage | None, size: str) -> Response:
    if image is None:
        raise HTTPException(status_code=404, detail="Not found")
    return Response(image.thumb if size == "thumb" else image.data, media_type=image.content_type,
                    headers={"Cache-Control": CACHE, "X-Content-Type-Options": "nosniff"})


@public_router.get("/logo/{supplier_id}")
def get_logo(supplier_id: int, session: SessionDep, size: Size = "full") -> Response:
    return _send(session.scalar(select(MediaImage).where(
        MediaImage.kind == LOGO, MediaImage.owner_id == supplier_id, MediaImage.position == 0)), size)


@public_router.get("/offer/{offer_id}/{position}")
def get_photo(offer_id: int, position: int, session: SessionDep, size: Size = "full") -> Response:
    return _send(session.scalar(select(MediaImage).where(
        MediaImage.kind == OFFER, MediaImage.owner_id == offer_id, MediaImage.position == position)), size)
