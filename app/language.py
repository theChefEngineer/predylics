import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from text_to_num import alpha2digit

SKUS = ("STD", "HYD", "MINI")
UNKNOWN = "unknown"
NUMBER = re.compile(r"(?<!\w)-?\d+(?:[.,]\d+)?\b")
_MONTHS = (
    r"(?:janvier|fevrier|mars|avril|mai|juin|juillet|aout|septembre|octobre|novembre|decembre)"
)
_DAYS = r"(?:lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche)"
_DATES = re.compile(
    r"\b(?:(?:pour|avant|des|d'ici) )?(?:(?:le|au|du) )?(?:"
    rf"(?:{_DAYS} )?\d{{1,2}}(?: ?er)? {_MONTHS}(?: \d{{4}})?"
    rf"|(?:apres-)?demain(?: (?:matin|midi|soir|apres-midi))?"
    rf"|{_DAYS}(?: (?:prochain|matin|midi|soir|apres-midi))*"
    r")\b"
    r"|\b(?:le|au|du|pour|avant) \d{1,2}/\d{1,2}(?:/\d{2,4})?\b"
    r"|\b(?:dans|sous|d'ici) \d{1,3} (?:h|heures?|jours?|semaines?|mois)\b"
    r"|\b(?:a|vers|avant|des) \d{1,2} (?:h|heures?)(?: ?\d{2})?\b"
)
_BOARD = r"(?:formats?|modeles?|tailles?|plaques?|panneaux?|hydro\w*|etanches?)"
_LIST_BREAK = re.compile(
    r"\b(?:ou|lieu|pas|sans|sauf|remplac\w*|plutot|finalement|non|mais|par|puis)\b"
)
_PLACE = re.compile(r"\b(?:pour|dans|sur) (?!du\b|de\b|\d)[^\d]*")
_FAMILIAR = re.compile(
    r"plaques?|panneaux?|pieces?|unites?|pcs|metres?|carres?|surface|quantite|total|reference"
    r"|exemplaires?|demie?|les|des|une|mes|nos|vos|aux|moi|toi|lui|elles?|ils|nous|vous|que|qui"
    r"|pour|avec|est|sont|sera|etait|cela|cette|ces|celles?|ceux|tout|tous|toute|meme|final"
    r"|veux|veut|voulez|voul(?:ai[st]|ons)|voudr(?:ai[st]?|ions)|faut|faudra(?:it)?|besoin"
    r"|souhait\w*|aimerais|prefer\w*|pren\w*|command\w*|demand\w*|donn\w*|mett\w*|mets"
    r"|pass(?:e|ez|er)|chang\w*|modifi\w*|corrig\w*|ramen\w*|redui\w*|augment\w*|livr\w*"
    r"|couvr\w*|achet\w*|avoir|aur(?:ai[st]?|ions)|suis|tromp\w*|erreur|desolee?|pardon"
    r"|non|oui|finalement|plutot|seulement|juste|encore|maintenant|alors|donc|bien|largement"
    r"|merci|svp|stp|plait|bonjour|bonsoir|salut|environ|autour|fait|faire|suffi\w*|peu[tx]"
    r"|pouvez"
)


@dataclass(frozen=True)
class Command:
    action: str
    version: int | None = None


@dataclass(frozen=True)
class Request:
    sku: str | None
    amount: Decimal | None
    unit: str | None
    problem: str | None = None


@dataclass(frozen=True)
class Basket:
    lines: tuple[Request, ...]


def _normalize(text: str) -> str:
    words = unicodedata.normalize("NFKD", text.casefold().replace("’", "'"))
    words = "".join(c for c in words if not unicodedata.combining(c))
    words = re.sub(
        r"\bune? (?=(?:(?:grande?|petite?|autre|nouveau|nouvelle) )?"
        r"(?:devis|surface|commande|quantite|offre|prix|mur|cloison|chantier|plafond|projet|salle"
        r"|salon|cuisine|chambre|garage|bureau|maison|appartement)\b)"
        r"|\bune? (?=(?:grande?|petite?) piece\b)",
        "",
        words,
    )
    words = alpha2digit(re.sub(r"\bzero\b", "zéro", words), "fr", threshold=0)
    words = re.sub(r"[−-]\s*(?=\d)", "-", words)
    words = re.sub(r"(?<=\d)(?=[a-z])", " ", words)
    words = re.sub(r"\b(?:metres? carres?|m\s*\^?\s*2)\b", "m2", words)
    words = re.sub(r"\b(?:numero|n[°o]?)\s*(?=\d)|#", " ", words)
    words = re.sub(r",(?=\s)", " ", words)
    return " ".join(words.split()).strip(" .!")


def _command(words: str) -> Command | None:
    match = re.fullmatch(
        r"(?:(?:oui|ok) )?(?:je )?(?:valide|confirme|accepte|valider|confirmer) "
        r"(?:le )?devis (\d{1,8})(?: (?:merci|svp|s'il vous plait))?",
        words,
    )
    if match:
        return Command("confirm", int(match[1]))
    match = re.fullmatch(
        r"(?:j'|je (?:souhaite |veux )?)?(?:annule|annuler|annulation|stop)"
        r"(?: (?:le devis|(?:la|ma) commande))?"
        r"(?: (\d{1,8}))?(?: (?:merci|svp))?",
        words,
    )
    if match:
        return Command("cancel", int(match[1]) if match[1] else None)
    if re.search(r"\b(?:valid\w*|confirm\w*|accept\w*|annul\w*|devis \d+)\b", words) or words in {
        "oui",
        "ok",
        "d'accord",
        "c'est bon",
    }:
        return Command("remind")
    if re.search(r"\b(?:catalogue|stock|tarifs?|prix|references?|disponibilites?)\b", words):
        return Command("catalog")
    if words in {"", "bonjour", "salut", "aide", "menu", "merci", "hello"}:
        return Command("help")
    return None


def _sized(adjective: str, words: str) -> bool:
    return bool(
        re.search(
            rf"\b{adjective} {_BOARD}\b"
            rf"|(?:^|\b(?:{_BOARD}|la|le|les|en|des|plutot|oui|non|finalement|\d+) )"
            rf"{adjective}(?=$| (?:formats?|modeles?|tailles?|pour|et|avec|svp|merci|s'il)\b)",
            words,
        )
    )


def _product(words: str) -> str | None:
    standard = bool(re.search(r"\b(?:std|standards?|ordinaires?|classiques?)\b", words))
    large = bool(re.search(r"\bhyd\b", words)) or _sized("grande?s?", words)
    small = bool(re.search(r"\b(?:mini|compacte?s?)\b", words)) or _sized("petite?s?", words)
    hydro = bool(re.search(r"\b(?:hydro|hydrofuges?|etanches?)\b", words))
    if (standard and (large or small or hydro)) or (large and small):
        return "mixed"
    if standard:
        return "STD"
    if large:
        return "HYD"
    if small:
        return "MINI"
    return "hydro" if hydro else None


def _unrecognized(words: str) -> str | None:
    terms = re.findall(r"[a-z]{3,}", _PLACE.sub(" ", words))
    return None if all(_FAMILIAR.fullmatch(term) for term in terms) else UNKNOWN


def _basket(words: str) -> Basket | None:
    starts = [match.start() for match in NUMBER.finditer(words)]
    if _product(words[: starts[0]]) or _LIST_BREAK.search(words[starts[0] :]):
        return None
    parts = [words[a:b] for a, b in zip(starts, [*starts[1:], None], strict=True)]
    lines = tuple(_request(part.strip(), {}) for part in parts)
    skus = [line.sku for line in lines if isinstance(line, Request) and not line.problem]
    if len(set(skus)) != len(parts) or not set(skus) <= set(SKUS):
        return None
    return Basket(lines)


def mentions_date(text: str) -> bool:
    return bool(_DATES.search(_normalize(text)))


def parse(text: str, suggestion: dict | None = None) -> Command | Request | Basket:
    words = _normalize(text)
    if command := _command(words):
        return command
    words = " ".join(_DATES.sub(" ", words).split())
    if re.search(r"\bpas d(?:e |u |')", words):
        return Request(None, None, None, "Quelle référence et quelle quantité souhaitez-vous ?")
    if re.search(
        r"\b(?:ajout\w*|retir\w*|(?:de|en) plus|supplementaires?|dizaine|douzaine)\b", words
    ):
        return Request(_product(words), None, None, "Quelle quantité souhaitez-vous au total ?")
    if len(NUMBER.findall(words)) > 1:
        return _basket(words) or Request(
            _product(words),
            None,
            None,
            "Indiquez une quantité et une référence précise par produit, par exemple "
            "« 5 plaques standard et 3 hydrofuges compactes ».",
        )
    return _request(words, suggestion or {})


def _request(words: str, hint: dict) -> Command | Request:
    sku = _product(words)
    if sku is None and hint.get("sku") in SKUS:
        sku = hint["sku"]
    numbers = NUMBER.findall(words)
    if re.search(r"\bm2\b", words):
        unit = "m2"
    elif re.search(r"\b(?:plaques?|panneaux?|pieces?|unites?|pcs?)\b", words):
        unit = "pieces"
    elif hint.get("unit") in ("m2", "pieces"):
        unit = hint["unit"]
    else:
        unit = None

    raw = numbers[0].replace(",", ".") if numbers else hint.get("quantity")
    if raw is None:
        if not (sku or unit):
            return Command("unknown")
        return Request(sku or _unrecognized(words), None, unit)
    try:
        amount = Decimal(str(raw))
        if not amount.is_finite() or not 0 < amount <= 1_000_000 or amount.as_tuple().exponent < -4:
            raise InvalidOperation
    except InvalidOperation:
        return Request(sku, None, None, "Indiquez une quantité positive valide.")
    if re.search(r"\b(?:moins|metres?|cm|mm|kg|m(?!'))\b", words):
        return Request(sku, None, None, "Indiquez une surface en m² ou un nombre de plaques.")
    if re.search(r"\bet demi(?:e)?\b", words):
        amount += Decimal("0.5")
    return Request(sku or _unrecognized(words), amount, unit)


def needs_suggestion(text: str) -> bool:
    intent = parse(text)
    if isinstance(intent, Command):
        return intent.action == "unknown"
    if isinstance(intent, Basket) or intent.problem or intent.sku in ("hydro", "mixed"):
        return False
    return (intent.sku in (None, UNKNOWN) or intent.amount is None) and len(text.split()) >= 3
