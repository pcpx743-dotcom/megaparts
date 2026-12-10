"""Links to seller pictures (served by app/media.py). Kept apart so search and the shop can build
them without importing the image code. Each link carries the picture's version stamp."""


def logo_url(supplier) -> str | None:
    return f"/media/logo/{supplier.id}?v={supplier.logo_version}" if supplier.logo_version else None


def photo_urls(offer) -> list[str]:
    count = offer.photo_count or 0
    return [f"/media/offer/{offer.id}/{index}?v={offer.photo_version}" for index in range(count)]
