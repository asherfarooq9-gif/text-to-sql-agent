"""Synthetic commerce dataset for the CLI and offline tests."""

import sqlite3
from contextlib import closing
from pathlib import Path

from .database import Exposure

DEMO_EXPOSURE: Exposure = {
    "customers": frozenset({"customer_id", "display_name", "region"}),
    "orders": frozenset({"order_id", "customer_id", "status", "total_cents", "ordered_on"}),
}


def create_sample_database(path: Path) -> None:
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.executescript(
            """
            CREATE TABLE customers (
                customer_id INTEGER PRIMARY KEY,
                display_name TEXT NOT NULL,
                region TEXT NOT NULL,
                internal_note TEXT NOT NULL
            );
            CREATE TABLE orders (
                order_id INTEGER PRIMARY KEY,
                customer_id INTEGER NOT NULL REFERENCES customers(customer_id),
                status TEXT NOT NULL CHECK (status IN ('paid', 'pending', 'void')),
                total_cents INTEGER NOT NULL CHECK (total_cents >= 0),
                ordered_on TEXT NOT NULL
            );
            CREATE INDEX orders_by_customer ON orders(customer_id);
            """
        )
        connection.executemany(
            "INSERT INTO customers VALUES (?, ?, ?, ?)",
            [
                (1, "Cedar Studio", "north", "demo account note"),
                (2, "Delta Supply", "south", "demo account note"),
                (3, "Elm Works", "north", "demo account note"),
                (4, "Fern Goods", "east", "demo account note"),
            ],
        )
        connection.executemany(
            "INSERT INTO orders VALUES (?, ?, ?, ?, ?)",
            [
                (1, 1, "paid", 4_500, "2025-01-12"),
                (2, 1, "pending", 2_000, "2025-01-21"),
                (3, 2, "paid", 8_200, "2025-02-05"),
                (4, 3, "paid", 5_500, "2025-02-07"),
                (5, 4, "void", 1_200, "2025-02-12"),
                (6, 4, "paid", 3_100, "2025-02-20"),
            ],
        )
