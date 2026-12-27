import csv
import os
from pathlib import Path

from app.db import (
    hash_password,
    init_db,
    rupees_to_paise,
    transaction,
    units_to_milli,
)

DEFAULT_DATA_DIR = "data"


def get_data_dir(data_dir: str | Path | None = None) -> Path:
    raw = data_dir if data_dir is not None else os.getenv("DATA_DIR", DEFAULT_DATA_DIR)
    return Path(raw)


def _read_csv_rows(csv_path: Path, required_columns: set[str]) -> list[dict[str, str]]:
    if not csv_path.exists():
        raise FileNotFoundError(f"Seed file not found: {csv_path}")
    with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError(f"CSV file has no header row: {csv_path}")
        headers = [name.strip() for name in reader.fieldnames if name is not None]
        missing = required_columns - set(headers)
        if missing:
            raise ValueError(f"CSV {csv_path.name} missing columns: {sorted(missing)}")

        rows: list[dict[str, str]] = []
        for raw_row in reader:
            cleaned = {
                k.strip(): (v.strip() if isinstance(v, str) else "")
                for k, v in raw_row.items()
                if k is not None
            }
            if not any(cleaned.values()):
                continue
            rows.append(cleaned)
    return rows


def seed_from_csv(
    db_path: str | Path | None = None,
    data_dir: str | Path | None = None,
) -> bool:
    """Seed stores and products from CSV only when the stores table is empty."""
    init_db(db_path)
    folder = get_data_dir(data_dir)

    with transaction(db_path) as db:
        store_count = db.execute("SELECT COUNT(*) FROM stores").fetchone()[0]
        if store_count > 0:
            return False

        store_rows = _read_csv_rows(
            folder / "stores.csv",
            {"store", "name", "email", "password", "api_key"},
        )
        product_rows = _read_csv_rows(
            folder / "products.csv",
            {"store", "product", "unit", "price", "stock"},
        )

        store_ids_by_slug: dict[str, int] = {}
        for row in store_rows:
            slug = row["store"]
            name = row["name"]
            email = row["email"]
            password = row["password"]
            api_key = row["api_key"]
            if not all((slug, name, email, password, api_key)):
                raise ValueError(f"stores.csv row has blank required field: {row}")
            cur = db.execute(
                """
                INSERT INTO stores (slug, name, email, pw_hash, api_key)
                VALUES (?, ?, ?, ?, ?)
                """,
                (slug, name, email.lower(), hash_password(password), api_key),
            )
            store_ids_by_slug[slug] = int(cur.lastrowid)

        for row in product_rows:
            slug = row["store"]
            if slug not in store_ids_by_slug:
                raise ValueError(f"products.csv references unknown store: {slug!r}")
            product_name = row["product"]
            unit = row["unit"]
            if not product_name or not unit:
                raise ValueError(f"products.csv row has blank product/unit: {row}")
            price_paise = rupees_to_paise(row["price"])
            stock_milli = units_to_milli(row["stock"])
            db.execute(
                """
                INSERT INTO products (store_id, name, unit, price, stock)
                VALUES (?, ?, ?, ?, ?)
                """,
                (store_ids_by_slug[slug], product_name, unit, price_paise, stock_milli),
            )

    return True
