import os
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest

from app import care, sales
from app.config import DEMO_CLINIC, ROOT
from app.db import database, transaction

url = os.getenv("TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(not url, reason="Set TEST_POSTGRES_URL to a disposable database")


def test_postgres_concurrent_reservations_and_single_prescription():
    engine = database(url)
    scope = uuid4().hex
    senders = ["alice", "bob"]

    def checkout(sender):
        with transaction(engine, scope) as conn:
            return sales.handle(conn, scope, sender, "Je valide le devis 1")["event"]

    def route(_):
        with transaction(engine, scope) as conn:
            pdf = (ROOT / "fixtures/bilan-P01.pdf").read_bytes()
            return care.handle(conn, scope, "33600000001", pdf, DEMO_CLINIC)["event"]

    try:
        with transaction(engine, scope) as conn:
            for sender in senders:
                sales.handle(conn, scope, sender, "10 HYD et 2 STD")
        with ThreadPoolExecutor(max_workers=4) as pool:
            outcomes = list(pool.map(checkout, senders * 2))
            assert outcomes.count("order_confirmed") == 1
            assert outcomes.count("insufficient_stock") == 1
            assert list(pool.map(route, range(4))).count("prescription_sent") == 1
        with transaction(engine, scope) as conn:
            stock = sales.snapshot(conn, scope, senders[0])["stock"]
            assert [product["available"] for product in stock] == [38, 2, 20]
    finally:
        engine.dispose()
