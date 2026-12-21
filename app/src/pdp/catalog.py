"""Seed catalogue for the PDP.

The fixture intentionally includes:
  * 11 SKUs across two option dimensions (12 theoretical combinations);
  * one impossible combination (Sage / L has no SKU at all);
  * one out-of-stock SKU (Graphite / L, quantity 0);
  * one SKU with a single remaining unit (Sand / M) for the stock-race test.

Images are local SVG files served by the frontend. No external asset or real
customer data is involved.
"""

from __future__ import annotations

from .models import OptionDimension, OptionValue, Product, Sku


def build_seed_product() -> Product:
    colours = (
        OptionValue("graphite", "Graphite"),
        OptionValue("sand", "Sand"),
        OptionValue("sage", "Sage"),
    )
    sizes = (
        OptionValue("xs", "XS"),
        OptionValue("s", "S"),
        OptionValue("m", "M"),
        OptionValue("l", "L"),
    )

    definitions: tuple[tuple[str, str, str, str, str, int, int], ...] = (
        # id, sku, colour, size, display name, price cents, quantity
        ("graphite-xs", "AES-TE-GR-XS", "graphite", "xs", "Graphite / XS", 3900, 4),
        ("graphite-s", "AES-TE-GR-S", "graphite", "s", "Graphite / S", 3900, 7),
        ("graphite-m", "AES-TE-GR-M", "graphite", "m", "Graphite / M", 3900, 3),
        ("graphite-l", "AES-TE-GR-L", "graphite", "l", "Graphite / L", 3900, 0),
        ("sand-xs", "AES-TE-SA-XS", "sand", "xs", "Sand / XS", 4100, 2),
        ("sand-s", "AES-TE-SA-S", "sand", "s", "Sand / S", 4100, 5),
        ("sand-m", "AES-TE-SA-M", "sand", "m", "Sand / M", 4100, 1),
        ("sand-l", "AES-TE-SA-L", "sand", "l", "Sand / L", 4100, 6),
        ("sage-xs", "AES-TE-SG-XS", "sage", "xs", "Sage / XS", 4300, 3),
        ("sage-s", "AES-TE-SG-S", "sage", "s", "Sage / S", 4300, 8),
        ("sage-m", "AES-TE-SG-M", "sage", "m", "Sage / M", 4300, 2),
        # Sage / L is deliberately absent: an impossible combination.
    )

    skus = tuple(
        Sku(
            id=sku_id,
            sku=code,
            name=name,
            option_values={"colour": colour, "size": size},
            price_minor=price,
            available_quantity=quantity,
            image=f"/images/tee-{colour}.svg",
        )
        for sku_id, code, colour, size, name, price, quantity in definitions
    )

    return Product(
        id="aeris-tee-001",
        name="Aeris Everyday Tee",
        description=(
            "A mid-weight everyday tee in three washed colours. "
            "Choose a colour and size to see its price and availability."
        ),
        currency="USD",
        options=(
            OptionDimension("colour", "Colour", colours),
            OptionDimension("size", "Size", sizes),
        ),
        skus=skus,
    )
