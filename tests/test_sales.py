from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import select

from app import language, sales
from app.db import database, transaction


@pytest.fixture
def engine(tmp_path):
    db = database(f"sqlite:///{tmp_path / 'shop.db'}")
    yield db
    db.dispose()


@pytest.fixture
def conn(engine):
    with transaction(engine, "shop") as connection:
        yield connection


def say(conn, message, sender="buyer", **kwargs):
    return sales.handle(conn, "shop", sender, message, **kwargs)


def state(conn, sender="buyer"):
    return sales.snapshot(conn, "shop", sender)


def stock(conn):
    return {p["sku"]: p["available"] for p in state(conn)["stock"]}


def test_piolet_replacement_then_exactly_one_reservation(conn):
    first = say(conn, "Il me faut sept mètres carrés de plaques standard.")
    assert first["event"] == "quote_created"
    assert "9 m²" in first["text"] and "27,60 €" in first["text"]
    assert state(conn)["quote"]["quantity"] == 3

    second = say(conn, "Non, finalement cinq plaques hydrofuges grand format")
    assert "Devis 2 • Remplace le devis 1" in second["text"]
    assert "5 pièces à 14,80 €" in second["text"] and "74,00 €" in second["text"]
    assert say(conn, "Je valide le devis 1")["event"] == "stale_quote"
    assert say(conn, "Annuler le devis 1")["event"] == "stale_quote"
    assert stock(conn) == {"STD": 40, "HYD": 12, "MINI": 20}

    result = say(conn, "Je valide le devis numéro deux.")
    assert result["event"] == "order_confirmed"
    assert "Votre commande est confirmée !" in result["text"]
    assert say(conn, "Je valide le devis 2")["event"] == "already_confirmed"
    assert stock(conn) == {"STD": 40, "HYD": 7, "MINI": 20}
    assert state(conn)["orders"] == 1
    assert conn.scalars(select(sales.quotes.c.status).order_by(sales.quotes.c.version)).all() == [
        "superseded",
        "confirmed",
    ]


def test_retain_amount_and_unit_through_multiple_clarifications(conn):
    assert say(conn, "Il me faut 4,5m²")["event"] == "clarification_needed"
    assert "grand format" in say(conn, "des plaques hydrofuges")["text"]
    assert "compacte" in say(conn, "Compactes")["text"]
    assert state(conn)["quote"] == {
        "version": 1,
        "sku": "MINI",
        "quantity": 3,
        "total_cents": 2670,
        "status": "pending",
    }
    assert say(conn, "plutôt 5")["event"] == "quote_created"
    assert state(conn)["quote"]["quantity"] == 4


def test_pending_quote_expires_on_ambiguous_revision_and_cancellation(conn):
    say(conn, "2 plaques standard")
    assert say(conn, "finalement 4 hydrofuges")["event"] == "clarification_needed"
    assert say(conn, "Je valide le devis 1")["event"] == "stale_quote"
    assert "Remplace le devis 1" in say(conn, "Grand format")["text"]
    assert say(conn, "Annuler")["event"] == "quote_cancelled"
    assert say(conn, "Je valide le devis 2")["event"] == "stale_quote"
    assert say(conn, "5 plaques")["event"] == "clarification_needed"
    assert state(conn)["orders"] == 0


@pytest.mark.parametrize(
    ("message", "quantity"),
    [
        ("trois virgule un mètres carrés de MINI", 3),
        ("1.5m2 hydrofuge compacte", 1),
        ("Zéro virgule cinq mètre carré standard", 1),
        ("1,5001 m² MINI", 2),
        ("sept mètres carrés et demi de MINI", 5),
        ("Une plaque compacte", 1),
        ("Septante-deux mètres carrés STD", 24),
        ("Je veux couvrir un mur de cinq mètres carrés avec des plaques standard", 2),
    ],
)
def test_quantities_round_up_to_whole_boards(conn, message, quantity):
    assert say(conn, message)["event"] == "quote_created"
    assert state(conn)["quote"]["quantity"] == quantity


@pytest.mark.parametrize(
    "message",
    [
        "2,5 plaques STD",
        "3 ou 5 plaques STD",
        "5 mètres compactes",
        "moins trois plaques HYD",
        "-2 plaques MINI",
        "− 2 plaques MINI",
        "4 plaques STD en plus",
        "0 plaque STD",
        "5 plaques standard ou compactes",
        "5 plaques hydrofuges",
        "Je ne veux pas de standard",
    ],
)
def test_invalid_or_ambiguous_requests_do_not_generate_quotes(conn, message):
    assert say(conn, message)["event"] == "clarification_needed"
    assert state(conn)["quote"] is None


def test_greeting_then_product_then_quantity(conn):
    assert say(conn, "Bonjour !")["event"] == "help"
    assert (
        say(conn, "Je veux des plaques standards pour une cloison")["event"]
        == "clarification_needed"
    )
    assert say(conn, "8 m²")["event"] == "quote_created"
    assert state(conn)["quote"]["quantity"] == 3


def test_suggestions_cannot_confirm_or_override_quantity_product_or_price(conn):
    hint = {"sku": "MINI", "quantity": 4, "unit": "pieces", "price": 0, "confirm": True}
    assert language.needs_suggestion("Il me faut de quoi isoler ma salle de bain")
    assert not language.needs_suggestion("5 plaques STD")
    assert not language.needs_suggestion("Je valide le devis 1")
    assert not language.needs_suggestion("Je veux 2 plaques hydrofuges")
    say(conn, "Il me faut de quoi isoler ma salle de bain", suggestion=hint)
    assert state(conn)["quote"]["total_cents"] == 3560
    say(conn, "7m² de plaques STD", suggestion=hint)
    assert state(conn)["quote"]["total_cents"] == 2760
    for message in ("Oui", "Je valide", "Je valide le devis 2 ?", "Je ne valide pas le devis 2"):
        assert say(conn, message, suggestion=hint)["event"] == "confirmation_required"
    assert state(conn)["orders"] == 0
    assert say(conn, "Je valide le devis 2", "another")["event"] == "stale_quote"
    assert sales.snapshot(conn, "other", "buyer")["quote"] is None


def test_catalogue_and_shortage(conn):
    assert say(conn, "13 HYD")["event"] == "insufficient_stock"
    assert state(conn)["quote"] is None
    assert say(conn, "12")["event"] == "quote_created"
    assert say(conn, "Je valide le devis 1")["event"] == "order_confirmed"
    assert "14,80 € • 0 en stock" in say(conn, "Catalogue")["text"]
    assert say(conn, "une plaque HYD")["event"] == "insufficient_stock"


@pytest.mark.parametrize(
    "message",
    [
        "Il me faut 12 m² pour couvrir le grand salon",
        "Il me faut 10 plaques pour mon petit chantier",
        "J'ai un petit chantier, il me faut 10 plaques",
        "J'ai un grand mur de 12 m² à couvrir",
        "10 plaques pour une petite pièce",
        "5 plaques hydrofuges pour le grand salon",
    ],
)
def test_room_or_site_size_never_selects_a_product(conn, message):
    assert say(conn, message)["event"] == "clarification_needed"
    assert state(conn)["quote"] is None


@pytest.mark.parametrize(
    ("message", "sku"),
    [
        ("5 plaques grand format", "HYD"),
        ("5 plaques hydrofuges grandes", "HYD"),
        ("5 grandes plaques hydrofuges pour un petit chantier", "HYD"),
        ("5 petites plaques", "MINI"),
        ("5 hydrofuges petit format", "MINI"),
        ("Je veux une grande quantité, 30 plaques standard", "STD"),
        ("30 plaques standard pour le grand salon", "STD"),
    ],
)
def test_size_describes_the_board(conn, message, sku):
    assert say(conn, message)["event"] == "quote_created"
    assert state(conn)["quote"]["sku"] == sku


@pytest.mark.parametrize(
    "message",
    [
        "7 m² de placo phonique",
        "7 mètres carrés de carrelage",
        "3 sacs de ciment",
        "des plaques phoniques",
        "7 m² pour du phonique",
        "7 metre carré de standart",
    ],
)
def test_unknown_product_does_not_inherit_the_previous_reference(conn, message):
    say(conn, "5 plaques hydrofuges grand format")
    reply = say(conn, message)
    assert reply["event"] == "clarification_needed"
    assert "Quelle référence" in reply["text"]
    assert say(conn, "Je valide le devis 1")["event"] == "stale_quote"
    assert say(conn, "12")["event"] == "clarification_needed"
    assert say(conn, "standard")["event"] == "quote_created"
    assert state(conn)["quote"]["sku"] == "STD"


@pytest.mark.parametrize(
    ("message", "quantity"),
    [
        ("Finalement 7 plaques", 7),
        ("Je me suis trompé, il m'en faut 6 s'il vous plaît", 6),
        ("Plutôt 9 m² pour le grand salon", 3),
        ("Mettez-en 4 pour demain", 4),
        ("Je préfère 7", 7),
        ("En 8 exemplaires", 8),
    ],
)
def test_quantity_revision_keeps_the_reference(conn, message, quantity):
    say(conn, "5 plaques hydrofuges grand format")
    assert say(conn, message)["event"] == "quote_created"
    quote = state(conn)["quote"]
    assert (quote["sku"], quote["quantity"]) == ("HYD", quantity)


def test_unknown_product_can_still_use_a_suggestion(conn):
    assert language.needs_suggestion("7 metre carré de standart")
    hint = {"sku": "STD", "quantity": 7, "unit": "m2"}
    say(conn, "5 plaques hydrofuges grand format")
    assert say(conn, "7 metre carré de standart", suggestion=hint)["event"] == "quote_created"
    assert state(conn)["quote"]["sku"] == "STD"


@pytest.mark.parametrize(
    "message",
    [
        "5 plaques standard pour le 24 décembre",
        "5 plaques standard pour le premier février 2027",
        "Avant le 24/12, 5 plaques standard",
        "5 plaques standard dans 3 jours",
        "5 plaques standard demain à 8h30",
        "5 plaques standard livrées lundi matin",
    ],
)
def test_delivery_date_is_not_a_quantity_and_is_not_promised(conn, message):
    reply = say(conn, message)
    assert reply["event"] == "quote_created"
    assert state(conn)["quote"]["quantity"] == 5
    assert "date de livraison n’est pas incluse" in reply["text"]
    assert "livraison" not in say(conn, "6 plaques standard")["text"]


def test_one_quote_reserves_several_products_together(conn):
    reply = say(conn, "5 plaques standard et 7 m² d'hydrofuges grand format pour le 24 décembre")
    assert reply["event"] == "quote_created"
    assert "5 pièces à 9,20 €" in reply["text"] and "3 pièces à 14,80 €" in reply["text"]
    assert "Total à payer 90,40 €" in reply["text"]
    assert state(conn)["lines"] == [
        {"sku": "STD", "quantity": 5, "requested_m2": None},
        {"sku": "HYD", "quantity": 3, "requested_m2": 7.0},
    ]
    assert stock(conn) == {"STD": 40, "HYD": 12, "MINI": 20}
    reply = say(conn, "Je valide le devis 1")
    assert reply["event"] == "order_confirmed"
    assert "5 × STD + 3 × HYD • 90,40 €" in reply["text"]
    assert say(conn, "Je valide le devis 1")["event"] == "already_confirmed"
    assert stock(conn) == {"STD": 35, "HYD": 9, "MINI": 20}
    assert state(conn)["orders"] == 1


def test_several_products_are_reserved_all_or_nothing(conn):
    say(conn, "2 plaques standard et 8 hydrofuges grand format et 1 compacte")
    say(conn, "6 HYD", "another")
    assert say(conn, "Je valide le devis 1", "another")["event"] == "order_confirmed"
    assert say(conn, "Je valide le devis 1")["event"] == "insufficient_stock"
    assert stock(conn) == {"STD": 40, "HYD": 6, "MINI": 20}
    assert state(conn)["quote"]["status"] == "unavailable"
    assert say(conn, "2 plaques standard et 7 HYD")["event"] == "insufficient_stock"


def test_correction_replaces_every_product(conn):
    say(conn, "5 plaques standard, 3 compactes")
    assert say(conn, "Finalement 4")["event"] == "clarification_needed"
    assert say(conn, "Je valide le devis 1")["event"] == "stale_quote"
    assert "Remplace le devis 1" in say(conn, "2 plaques standard")["text"]
    assert state(conn)["lines"] == [{"sku": "STD", "quantity": 2, "requested_m2": None}]


@pytest.mark.parametrize(
    "message",
    [
        "5 plaques standard et 3 hydrofuges",
        "3 plaques standard ou 5 compactes",
        "5 standard au lieu de 3 compactes",
        "standard 5, compactes 3",
        "3 standard et 4 standard",
        "5 plaques standard et 3 sacs de ciment",
        "Un mur de 4 m sur 2,5 m en standard",
        "5 plaques standard et 2,5 compactes",
        "Ajoutez 2 standard et 3 compactes",
        "5 plaques standard, non 3 compactes",
    ],
)
def test_uncertain_lists_do_not_generate_quotes(conn, message):
    assert say(conn, message)["event"] == "clarification_needed"
    assert state(conn)["quote"] is None


def test_failed_transaction_restores_stock_and_pending_quote(engine):
    with transaction(engine, "shop") as conn:
        say(conn, "3 plaques MINI")
    with pytest.raises(RuntimeError, match="Outbox"), transaction(engine, "shop") as conn:
        assert say(conn, "Je valide le devis 1")["event"] == "order_confirmed"
        raise RuntimeError("Outbox")
    with transaction(engine, "shop") as conn:
        assert stock(conn)["MINI"] == 20
        assert state(conn)["quote"]["status"] == "pending"


def test_competing_confirmations_do_not_oversell(engine):
    def confirm(sender):
        with transaction(engine, "shop") as conn:
            return say(conn, "Je valide le devis 1", sender)["event"]

    with transaction(engine, "shop") as conn:
        for sender in ("a", "b"):
            assert say(conn, "9 HYD", sender)["event"] == "quote_created"
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(confirm, ["a", "b", "a", "b"]))
    assert sorted(results) == [
        "already_confirmed",
        "insufficient_stock",
        "order_confirmed",
        "stale_quote",
    ]
    with transaction(engine, "shop") as conn:
        assert stock(conn)["HYD"] == 3
        assert state(conn, "a")["orders"] + state(conn, "b")["orders"] == 1
