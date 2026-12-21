from dataclasses import asdict, dataclass
from decimal import ROUND_CEILING, Decimal

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKeyConstraint,
    Integer,
    Numeric,
    String,
    Table,
    func,
    select,
)
from sqlalchemy.engine import Connection

from app.db import metadata
from app.language import Basket, Command, Request, mentions_date, parse


@dataclass(frozen=True)
class Product:
    name: str
    area: Decimal
    cents: int
    initial: int


@dataclass(frozen=True)
class Line:
    sku: str
    quantity: int
    requested_m2: Decimal | None

    @property
    def cents(self) -> int:
        return self.quantity * CATALOG[self.sku].cents


CATALOG = {
    "STD": Product("Standard", Decimal("3"), 920, 40),
    "HYD": Product("Hydrofuge grand format", Decimal("3"), 1480, 12),
    "MINI": Product("Hydrofuge compacte", Decimal("1.5"), 890, 20),
}

inventory = Table(
    "sales_inventory",
    metadata,
    Column("scope", String, primary_key=True),
    Column("sku", String, primary_key=True),
    Column("available", Integer, nullable=False),
    CheckConstraint("available >= 0"),
)

drafts = Table(
    "sales_drafts",
    metadata,
    Column("scope", String, primary_key=True),
    Column("sender", String, primary_key=True),
    Column("sku", String),
    Column("amount", Numeric(12, 4)),
    Column("unit", String),
)

quotes = Table(
    "sales_quotes",
    metadata,
    Column("scope", String, primary_key=True),
    Column("sender", String, primary_key=True),
    Column("version", Integer, primary_key=True),
    Column("sku", String, nullable=False),
    Column("quantity", Integer, nullable=False),
    Column("requested_m2", Numeric(12, 4)),
    Column("total_cents", Integer, nullable=False),
    Column("status", String, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("confirmed_at", DateTime(timezone=True)),
    CheckConstraint("quantity > 0 AND total_cents > 0"),
    CheckConstraint("status IN ('pending', 'confirmed', 'cancelled', 'superseded', 'unavailable')"),
)

extra_lines = Table(
    "sales_quote_extra_lines",
    metadata,
    Column("scope", String, primary_key=True),
    Column("sender", String, primary_key=True),
    Column("version", Integer, primary_key=True),
    Column("position", Integer, primary_key=True),
    Column("sku", String, nullable=False),
    Column("quantity", Integer, nullable=False),
    Column("requested_m2", Numeric(12, 4)),
    ForeignKeyConstraint(
        ["scope", "sender", "version"],
        ["sales_quotes.scope", "sales_quotes.sender", "sales_quotes.version"],
    ),
    CheckConstraint("quantity > 0"),
)


def _money(cents: int) -> str:
    return f"{cents // 100},{cents % 100:02d} €"


def _area(amount: Decimal) -> str:
    return format(amount.normalize(), "f").replace(".", ",") + " m²"


def _reply(event: str, text: str) -> dict:
    return {"text": text, "event": event}


def _stock(conn: Connection, scope: str, *, initialize: bool = False) -> dict:
    rows = conn.execute(select(inventory.c.sku, inventory.c.available).filter_by(scope=scope))
    available = dict(rows.tuples().all())
    if not available:
        available = {sku: p.initial for sku, p in CATALOG.items()}
        if initialize:
            conn.execute(
                inventory.insert(),
                [{"scope": scope, "sku": sku, "available": qty} for sku, qty in available.items()],
            )
    return available


def _latest(conn: Connection, key: dict) -> dict | None:
    stmt = select(quotes).filter_by(**key).order_by(quotes.c.version.desc()).limit(1)
    row = conn.execute(stmt).mappings().first()
    if row:
        return dict(row)
    return None


def _lines(conn: Connection, key: dict, quote: dict | None) -> list[Line]:
    if not quote:
        return []
    columns = (extra_lines.c.sku, extra_lines.c.quantity, extra_lines.c.requested_m2)
    stmt = select(*columns).filter_by(**key, version=quote["version"])
    extras = conn.execute(stmt.order_by(extra_lines.c.position))
    return [
        Line(quote["sku"], quote["quantity"], quote["requested_m2"]),
        *(Line(*row) for row in extras),
    ]


def snapshot(conn: Connection, scope: str, sender: str) -> dict:
    key = {"scope": scope, "sender": sender}
    stock = _stock(conn, scope)
    orders = select(func.count()).select_from(quotes).filter_by(**key, status="confirmed")
    last = _latest(conn, key)
    surface = last and last["requested_m2"]
    return {
        "requested_m2": float(surface) if surface else None,
        "stock": [
            {
                "sku": sku,
                "name": p.name,
                "price_cents": p.cents,
                "area_m2": float(p.area),
                "available": stock[sku],
            }
            for sku, p in CATALOG.items()
        ],
        "quote": {k: last[k] for k in ("version", "sku", "quantity", "total_cents", "status")}
        if last
        else None,
        "lines": [
            {
                "sku": line.sku,
                "quantity": line.quantity,
                "requested_m2": float(line.requested_m2) if line.requested_m2 else None,
            }
            for line in _lines(conn, key, last)
        ],
        "orders": conn.scalar(orders),
    }


def _instruction(version: int) -> str:
    return (
        f"Pour commander, répondez « Je valide le devis {version} ». "
        "Vous pouvez aussi modifier la demande ou répondre « Annuler »."
    )


def _clarify(request: Request, draft) -> Request:
    sku = request.sku or draft.get("sku")
    amount, unit = request.amount, request.unit
    if request.problem:
        return Request(sku, None, None, request.problem)
    if amount is None:
        amount = draft.get("amount")
        unit = draft.get("unit") or unit
    elif unit is None:
        unit = "pieces" if request.sku else draft.get("unit") or "pieces"

    if unit == "pieces" and amount is not None and amount != int(amount):
        return Request(
            sku, None, None, "Les plaques sont vendues entières. Combien en voulez-vous ?"
        )
    if sku == "hydro":
        question = "Quel format hydrofuge préférez-vous, grand format (3 m²) ou compact (1,5 m²) ?"
    elif sku not in CATALOG:
        question = (
            "Quelle référence souhaitez-vous, standard (STD), "
            "hydrofuge grand format (HYD) ou compacte (MINI) ?"
        )
    elif amount is None:
        question = f"{CATALOG[sku].name} ({sku}). Combien de plaques ou de m² vous faut-il ?"
    else:
        question = None
    return Request(sku, amount, unit, question)


def _line(request: Request) -> Line:
    if request.unit == "m2":
        boards = request.amount / CATALOG[request.sku].area
        return Line(
            request.sku, int(boards.to_integral_value(rounding=ROUND_CEILING)), request.amount
        )
    return Line(request.sku, int(request.amount), None)


def _describe(line: Line) -> str:
    product = CATALOG[line.sku]
    coverage = ""
    if line.requested_m2:
        covered = _area(line.quantity * product.area)
        coverage = f"Pour {_area(line.requested_m2)}, vous couvrirez {covered}.\n"
    pieces = "pièce" if line.quantity == 1 else "pièces"
    return (
        f"Plaque {product.name.lower()} ({line.sku})\n"
        f"{coverage}{line.quantity} {pieces} à {_money(product.cents)}."
    )


class _Conversation:
    def __init__(self, conn: Connection, scope: str, sender: str):
        self.conn = conn
        self.key = {"scope": scope, "sender": sender}
        self.last = _latest(conn, self.key) or {}
        self.pending = self.last.get("status") == "pending"
        self.stock = _stock(conn, scope, initialize=True)

    def _transition(self, status: str):
        stmt = quotes.update().filter_by(**self.key, version=self.last["version"], status="pending")
        fields = {"status": status}
        if status == "confirmed":
            fields["confirmed_at"] = func.now()
        if self.conn.execute(stmt.values(**fields)).rowcount != 1:
            raise RuntimeError("The quote changed during the transaction")

    def _clear(self):
        self.conn.execute(drafts.delete().filter_by(**self.key))

    def _prompt(self) -> str:
        if self.pending:
            return _instruction(self.last["version"])
        return (
            "Précisez la référence et le nombre de plaques ou la surface en m². "
            "Écrivez « Catalogue » pour consulter les produits."
        )

    def _shortage(self, sku: str, requested: int) -> dict:
        return _reply(
            "insufficient_stock",
            f"Stock insuffisant pour {sku}. Vous demandez {requested} plaques, "
            f"il en reste {self.stock[sku]}. Aucune réservation effectuée. "
            "Souhaitez-vous modifier votre demande ?",
        )

    def quote(self, request: Request, *, dated: bool = False) -> dict:
        draft = self.conn.execute(select(drafts).filter_by(**self.key)).mappings().first()
        line = _clarify(request, draft or {})
        self._clear()
        self.conn.execute(
            drafts.insert().values(
                **self.key,
                sku=line.sku,
                amount=line.amount,
                unit=line.unit,
            )
        )
        if self.pending:
            self._transition("superseded")
        if line.problem:
            return _reply("clarification_needed", line.problem)
        return self._create([_line(line)], dated)

    def basket(self, basket: Basket, *, dated: bool = False) -> dict:
        requests = [_clarify(line, {}) for line in basket.lines]
        problem = next((line.problem for line in requests if line.problem), None)
        self._clear()
        if self.pending:
            self._transition("superseded")
        if problem:
            return _reply("clarification_needed", problem)
        return self._create([_line(line) for line in requests], dated)

    def _missing(self, lines: list[Line]) -> Line | None:
        return next((line for line in lines if line.quantity > self.stock[line.sku]), None)

    def _create(self, lines: list[Line], dated: bool) -> dict:
        if missing := self._missing(lines):
            return self._shortage(missing.sku, missing.quantity)

        version = self.last.get("version", 0) + 1
        total = sum(line.cents for line in lines)
        first, *extras = lines
        self.conn.execute(
            quotes.insert().values(
                **self.key,
                version=version,
                sku=first.sku,
                quantity=first.quantity,
                requested_m2=first.requested_m2,
                total_cents=total,
                status="pending",
            )
        )
        for position, line in enumerate(extras, start=2):
            self.conn.execute(
                extra_lines.insert().values(
                    **self.key, version=version, position=position, **asdict(line)
                )
            )
        title = f"Devis {version}"
        if self.pending or self.last.get("status") == "superseded":
            title += f" • Remplace le devis {version - 1}"
        details = "\n".join(_describe(line) for line in lines)
        separator = "\n" if extras else " "
        delivery = "La date de livraison n’est pas incluse dans ce devis.\n" if dated else ""
        return _reply(
            "quote_created",
            f"{title}\n{details}{separator}Total à payer {_money(total)}.\n"
            f"{delivery}{_instruction(version)}",
        )

    def _confirm(self) -> dict:
        lines = _lines(self.conn, self.key, self.last)
        if missing := self._missing(lines):
            self._transition("unavailable")
            return self._shortage(missing.sku, missing.quantity)
        for line in lines:
            reserve = (
                inventory.update()
                .filter_by(scope=self.key["scope"], sku=line.sku)
                .where(inventory.c.available >= line.quantity)
                .values(available=inventory.c.available - line.quantity)
            )
            if self.conn.execute(reserve).rowcount != 1:
                raise RuntimeError("The stock changed during the transaction")
        self._transition("confirmed")
        self._clear()
        return _reply(
            "order_confirmed",
            f"Votre commande est confirmée !\nDevis {self.last['version']} • "
            f"{' + '.join(f'{line.quantity} × {line.sku}' for line in lines)} • "
            f"{_money(self.last['total_cents'])}",
        )

    def command(self, cmd: Command) -> dict:
        if cmd.action == "catalog":
            lines = [
                f"{sku} • {p.name} • {_area(p.area)} • {_money(p.cents)} • {self.stock[sku]} en stock"
                for sku, p in CATALOG.items()
            ]
            return _reply("catalog", "\n".join(["PIOLET", *lines, self._prompt()]))
        if cmd.action in {"help", "unknown"}:
            return _reply("help", "Bienvenue chez PIOLET. " + self._prompt())
        if cmd.version is not None and (
            cmd.version != self.last.get("version") or not self.pending
        ):
            if cmd.version == self.last.get("version") and self.last["status"] == "confirmed":
                return _reply(
                    "already_confirmed",
                    "Ce devis a déjà été confirmé. Aucune modification effectuée.",
                )
            return _reply("stale_quote", "Ce devis n’est plus valide. " + self._prompt())
        if cmd.action == "cancel":
            if self.pending:
                self._transition("cancelled")
            self._clear()
            return _reply(
                "quote_cancelled",
                "Demande en cours annulée. Les commandes déjà confirmées restent inchangées.",
            )
        if cmd.action == "confirm" and cmd.version is not None:
            return self._confirm()
        return _reply("confirmation_required", self._prompt())


def handle(
    conn: Connection,
    scope: str,
    sender: str,
    text: str,
    *,
    suggestion: dict | None = None,
) -> dict:
    intent = parse(text, suggestion)
    conversation = _Conversation(conn, scope, sender)
    if isinstance(intent, Command):
        return conversation.command(intent)
    if isinstance(intent, Basket):
        return conversation.basket(intent, dated=mentions_date(text))
    return conversation.quote(intent, dated=mentions_date(text))
