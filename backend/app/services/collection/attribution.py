"""
Order line attribution: which widget session (if any) produced each paid line, what size and
colour was bought, and what the widget had recommended. Pure functions, no I/O: the webhook
and the backfill script fetch sessions, then call build_order_lines.

Contract: docs/plans/2026-12-05_PIPELINE_CONTRACTS.md section 2. Schema: migration 013.

Attribution ladder, most to least exact (attribution_confidence in brackets):
  line_property (1.0)  the line carries _tryon_session_id: the widget added this line
  cart_session  (0.8)  a session in the cart attributes (_tryon_session_ids / _tryon_session_id)
                       touched this product
                (0.7)  a session of the cart's visitor (_tryon_visitor_id) touched this product
                       but is not in this cart's attributes (an earlier cart)
  visitor       (0.4)  the cart came from a widget visitor, but no session touched this product
  none                 no widget involvement found, or the order is not a web order

The TryOn Web Pixel (checkout_links, contract amendment 7) counts like the cart attributes:
its session_ids join the cart sessions and its visitor id the cart visitor, so Buy-it-now and
Shop Pay orders that skip the cart still attribute. Only source_name 'web' orders attribute;
pos / draft / app orders are stored with attribution 'none' (amendment 6).

Same cart (Revan, 2026-12-16): a session named by this order's own cart (a line property or
the cart attributes) links even when its consent is unknown, so a shopper on a store with no
cookie banner who used the size finder and then bought from that cart counts, whichever Add
to cart button they used. The widget writes those ids without consent only into the cart the
shopper is using, nothing on the device. An explicit refusal, a minor's session and a
withdrawn visitor still never link. Cross-visit links (the cart's visitor id, the pixel) still
need consent.

Sizes are stored canonical (canonical_size): trimmed, upper-case, 2XL -> XXL, so a bought "L"
and a recommended "l" compare equal.
"""
from __future__ import annotations

import re
import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Optional

from app.services.collection.hashing import hash_email  # noqa: F401  (re-exported)

# ---------------------------------------------------------------------------- constants

SESSION_PROPS = ("_tryon_session_id", "tryon_session_id")
# Written by the widget next to _tryon_session_id only when the shopper allowed analytics
# (tryon-cart.js). The live la-fam-11 cart writes the session id on every line, consent or
# not, so an unmarked line property is not consent evidence (review 2026-12-08, R4-1).
CONSENT_MARK_PROP = "_tryon_c"
SIZE_PROP = "_tryon_size"
CART_SESSION_ATTR = "_tryon_session_id"
CART_SESSIONS_ATTR = "_tryon_session_ids"
CART_VISITOR_ATTR = "_tryon_visitor_id"
MAX_CART_SESSIONS = 10

CONFIDENCE = {
    "line_property": 1.0,
    "cart_session": 0.8,
    "cart_session_visitor": 0.7,
    "visitor": 0.4,
    "none": None,
}

# A session can only have caused an order it came before (with a little clock skew), and a
# cart or visitor link older than this is too weak to call.
SESSION_WINDOW = timedelta(days=30)
CLOCK_SKEW = timedelta(minutes=10)

RECOMMENDATION_EVENTS = ("size_recommended", "size_finder_estimate_shown")
SCORE_EVENTS = ("size_recommended", "size_finder_estimate_shown", "size_finder_completed")

# Option names, by language. Matched per word, so "Size (EU)" and "Maat / Size" count.
SIZE_OPTION_WORDS = {
    "size", "sizes", "maat", "maten", "taille", "größe", "grösse", "groesse", "grosse",
    "talla", "taglia", "tamanho", "storlek", "størrelse", "størrelse", "koko", "rozmiar",
    "velikost", "beden", "méret", "meret",
}
COLOUR_OPTION_WORDS = {
    "colour", "color", "colours", "colors", "kleur", "kleuren", "couleur", "farbe", "colore",
    "cor", "färg", "farg", "farve", "farge", "väri", "kolor", "renk", "szín",
}

_LETTER = r"(?:[2-6]?x{0,3}[sl]|m|[2-6]xl)"
SIZE_TOKEN_RE = re.compile(
    r"""^(?:
        {L}(?:\s*[/-]\s*{L})?                                    # S, XL, 2XL, S/M, M-L
      | one[\s-]?size | o/?s | os | onesize | tu | uni | unisize
      | einheitsgr(?:ö|oe|o)(?:ß|ss)e | taille\s+unique | talla\s+[uú]nica | taglia\s+unica
      | (?:eu|us|uk|fr|it|de|nl)?\s*\d{{1,3}}(?:[.,]5)?         # 38, 42.5, EU 40
      | w?\d{{2}}\s*[/x]\s*l?\d{{2}}                            # 30/32, W30 x L32
      | w\d{{2}}(?:\s*l\d{{2}})?                                # W30 L32
      | \d{{1,2}}\s*-\s*\d{{1,2}}\s*(?:y|yrs|years|jaar|ans|años|m|mnd)?   # 2-3Y
      | \d{{1,3}}\s*(?:y|yrs|jaar|ans|años|cm)                  # 4Y, 116cm
    )$""".format(L=_LETTER),
    re.I | re.X,
)

COLOUR_WORDS = {
    "black": "black", "zwart": "black", "noir": "black", "schwarz": "black", "negro": "black", "nero": "black",
    "white": "white", "wit": "white", "blanc": "white", "weiß": "white", "weiss": "white", "blanco": "white",
    "bianco": "white", "ivory": "white", "offwhite": "white",
    "grey": "grey", "gray": "grey", "grijs": "grey", "gris": "grey", "grau": "grey", "grigio": "grey",
    "charcoal": "grey", "anthracite": "grey", "antraciet": "grey", "silver": "grey",
    "blue": "blue", "blauw": "blue", "bleu": "blue", "blau": "blue", "azul": "blue", "blu": "blue",
    "navy": "blue", "denim": "blue", "indigo": "blue", "teal": "blue", "turquoise": "blue",
    "red": "red", "rood": "red", "rouge": "red", "rot": "red", "rojo": "red", "rosso": "red",
    "burgundy": "red", "bordeaux": "red", "maroon": "red", "wine": "red",
    "green": "green", "groen": "green", "vert": "green", "grün": "green", "gruen": "green", "verde": "green",
    "olive": "green", "khaki": "green", "mint": "green", "sage": "green",
    "yellow": "yellow", "geel": "yellow", "jaune": "yellow", "gelb": "yellow", "amarillo": "yellow",
    "giallo": "yellow", "mustard": "yellow",
    "pink": "pink", "roze": "pink", "rose": "pink", "rosa": "pink", "fuchsia": "pink",
    "purple": "purple", "paars": "purple", "violet": "purple", "lila": "purple", "morado": "purple",
    "viola": "purple", "lilac": "purple", "lavender": "purple",
    "brown": "brown", "bruin": "brown", "marron": "brown", "braun": "brown", "marrón": "brown",
    "marrone": "brown", "chocolate": "brown", "mocha": "brown",
    "beige": "beige", "ecru": "beige", "cream": "beige", "creme": "beige", "crème": "beige",
    "sand": "beige", "camel": "beige", "taupe": "beige", "stone": "beige", "nude": "beige",
    "orange": "orange", "oranje": "orange", "naranja": "orange", "arancione": "orange",
    "multi": "multi", "multicolour": "multi", "multicolor": "multi", "rainbow": "multi",
}

_UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_WORD_RE = re.compile(r"[^\W\d_]+", re.U)


# ---------------------------------------------------------------------------- small helpers

def is_uuid(value: Any) -> bool:
    if not isinstance(value, str) or not _UUID_RE.match(value.strip()):
        return False
    try:
        uuid.UUID(value.strip())
        return True
    except ValueError:
        return False


_HANDLE_RE = re.compile(r"^[\w\-.]{1,255}$", re.U)


def normalise_handle(value: Any) -> Optional[str]:
    """A product handle as the storefront URL carries it -> the handle Shopify stores:
    percent-decoded, without query or fragment, last path segment, lower-case. None when
    nothing handle-like is left (never an error: a session must not fail over a handle)."""
    if not isinstance(value, str):
        return None
    from urllib.parse import unquote
    s = unquote(value.strip()).split("?", 1)[0].split("#", 1)[0].rstrip("/")
    s = s.rsplit("/", 1)[-1].strip().lower()
    return s if _HANDLE_RE.match(s) else None


def is_numeric_id(value: Any) -> bool:
    s = str(value or "").strip()
    return s.isdigit() and 0 < len(s) <= 20


def parse_ts(value: Any) -> Optional[datetime]:
    """ISO timestamp (Shopify's '+01:00', Supabase's '+00:00' or 'Z') -> aware datetime."""
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not value or not isinstance(value, str):
        return None
    s = value.strip().replace("Z", "+00:00")
    # Python < 3.11 rejects fractional seconds that are not 3 or 6 digits.
    m = re.match(r"^(.*?\.)(\d+)(.*)$", s)
    if m:
        s = m.group(1) + (m.group(2) + "000000")[:6] + m.group(3)
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def canonical_size(value: Any) -> Optional[str]:
    s = re.sub(r"\s+", " ", str(value or "")).strip().upper()
    if not s:
        return None
    s = re.sub(r"^2XL$", "XXL", s)
    s = re.sub(r"^3XL$", "XXXL", s)
    s = re.sub(r"^2XS$", "XXS", s)
    return s[:32]


def is_size_token(value: Any) -> bool:
    s = re.sub(r"\s+", " ", str(value or "")).strip()
    return bool(s) and len(s) <= 24 and bool(SIZE_TOKEN_RE.match(s))


def _words(name: Any) -> set[str]:
    return set(_WORD_RE.findall(str(name or "").lower()))


def is_size_option_name(name: Any) -> bool:
    return bool(_words(name) & SIZE_OPTION_WORDS)


def is_colour_option_name(name: Any) -> bool:
    return bool(_words(name) & COLOUR_OPTION_WORDS)


def colour_family(value: Any) -> Optional[str]:
    """First colour word in a value ("baby blue/purple" -> blue); 'multi' when two families."""
    found: list[str] = []
    for w in _WORD_RE.findall(str(value or "").lower()):
        fam = COLOUR_WORDS.get(w)
        if fam and fam not in found:
            found.append(fam)
    if not found:
        return None
    return found[0] if len(found) == 1 else "multi"


def _props(item: dict) -> list[dict]:
    return [p for p in (item.get("properties") or []) if isinstance(p, dict)]


def _attr(order: dict, name: str) -> Optional[str]:
    for a in order.get("note_attributes") or []:
        if isinstance(a, dict) and a.get("name") == name and a.get("value") not in (None, ""):
            return str(a["value"]).strip()
    return None


def cart_session_ids(order: dict) -> list[str]:
    """Session ids from the cart attributes, newest first, valid UUIDs only, at most 10."""
    out: list[str] = []
    listed = _attr(order, CART_SESSIONS_ATTR) or ""
    ids = [s.strip() for s in listed.split(",") if s.strip()]
    latest = _attr(order, CART_SESSION_ATTR)
    if latest:
        ids.append(latest)  # the contract keeps newest last
    for sid in reversed(ids):
        sid = sid.lower()
        if is_uuid(sid) and sid not in out:
            out.append(sid)
    return out[:MAX_CART_SESSIONS + 1]


def cart_visitor_id(order: dict) -> Optional[str]:
    v = _attr(order, CART_VISITOR_ATTR)
    if v and re.match(r"^[A-Za-z0-9_-]{8,64}$", v):
        return v
    return None


def line_session_id(item: dict) -> Optional[str]:
    for p in _props(item):
        if p.get("name") in SESSION_PROPS and p.get("value"):
            v = str(p["value"]).strip().lower()
            if is_uuid(v):
                return v
    return None


def line_consent_marked(item: dict) -> bool:
    """The widget wrote this line's session id with analytics consent (CONSENT_MARK_PROP)."""
    return any(p.get("name") == CONSENT_MARK_PROP and str(p.get("value") or "").strip() == "1"
               for p in _props(item))


def link_session_ids(link: Optional[dict]) -> list[str]:
    """checkout_links.session_ids (newest last) -> valid UUIDs, newest first."""
    out: list[str] = []
    for sid in reversed(list((link or {}).get("session_ids") or [])):
        sid = str(sid or "").strip().lower()
        if is_uuid(sid) and sid not in out:
            out.append(sid)
    return out[:MAX_CART_SESSIONS + 1]


def order_session_ids(order: dict, link: Optional[dict] = None) -> list[str]:
    """Every session the order names (lines, then cart, then the pixel), for the fetcher."""
    out: list[str] = []
    for li in order.get("line_items") or []:
        sid = line_session_id(li)
        if sid and sid not in out:
            out.append(sid)
    for sid in cart_session_ids(order) + link_session_ids(link):
        if sid not in out:
            out.append(sid)
    return out


def is_web_order(order: dict) -> bool:
    """Shopify's source_name: 'web' for the online store. Missing counts as web (older
    payloads and test orders omit it); pos, shopify_draft_order and app ids do not."""
    src = str(order.get("source_name") or "web").strip().lower()
    return src == "web"


# ---------------------------------------------------------------------------- size and colour

def extract_size_colour(
    item: dict,
    option_names: Optional[list[str]] = None,
    known_sizes: Optional[Iterable[str]] = None,
) -> tuple[Optional[str], Optional[str]]:
    """(size, colour) of the bought variant.

    Shopify's order payload gives the variant's option values ("M / Black") without their
    names, so names come from the product when we have it (option_names, in option order).
    Without names: a line property named like a size, then a value in the product's known
    sizes, then a value that looks like a size. Colour: the option named like a colour, else
    a remaining value containing a colour word. _tryon_size is the last resort for size.
    """
    title = str(item.get("variant_title") or "").strip()
    values = [v.strip() for v in title.split(" / ")] if title else []
    if title.lower() in ("default title", "default"):
        values = []
    size: Optional[str] = None
    colour: Optional[str] = None
    size_idx: Optional[int] = None

    if option_names and len(option_names) == len(values):
        for i, name in enumerate(option_names):
            if size is None and is_size_option_name(name):
                size, size_idx = values[i], i
            elif colour is None and is_colour_option_name(name):
                colour = values[i]

    if size is None:
        for p in _props(item):
            name = str(p.get("name") or "")
            if not name.startswith("_") and is_size_option_name(name) and p.get("value"):
                size = str(p["value"]).strip()
                if size in values:
                    size_idx = values.index(size)
                break

    if size is None and known_sizes:
        known = {canonical_size(s) for s in known_sizes if s}
        for i, v in enumerate(values):
            if canonical_size(v) in known:
                size, size_idx = v, i
                break

    if size is None:
        for i, v in enumerate(values):
            if is_size_token(v):
                size, size_idx = v, i
                break

    if colour is None and not option_names:
        for i, v in enumerate(values):
            if i != size_idx and colour_family(v):
                colour = v
                break

    if size is None:
        for p in _props(item):
            if p.get("name") == SIZE_PROP and p.get("value"):
                size = str(p["value"]).strip()
                break

    return canonical_size(size), (colour.strip()[:64] if colour else None)


# ---------------------------------------------------------------------------- recommendation

def _score_for(ed: dict, size: Optional[str]) -> Optional[float]:
    if ed.get("score") is not None:
        try:
            return float(ed["score"])
        except (TypeError, ValueError):
            pass
    scores = ed.get("scores")
    if isinstance(scores, dict) and size:
        want = canonical_size(size)
        for k, v in scores.items():
            if canonical_size(k) == want:
                try:
                    return float(v)
                except (TypeError, ValueError):
                    return None
    return None


def summarise_recommendation(
    events: Iterable[dict],
    fallback_size: Any = None,
    *,
    before: Optional[datetime] = None,
    shop: Optional[str] = None,
) -> dict[str, Any]:
    """{size, basis, score} from a session's recommendation events.

    Which event counts (review 2026-12-05, #4): the LATEST size_recommended /
    size_finder_estimate_shown created no later than the order, from the order's own shop.
    Latest, because a shopper who changes an answer sees a new size and buys on that one;
    "before the order", because an event posted after the order (a forged /track call with a
    known session id) cannot have influenced it; same shop, because a session id is not a
    secret across stores. size_recommended carries no score, so the score comes from the
    newest eligible event that scored the same size.
    The session's size_recommended column is used only when the session has no
    recommendation events at all (old sessions); /track writes that column too, so it is
    never allowed to override events that were filtered out."""
    shop = (shop or "").strip().lower() or None
    evs = [e for e in events or [] if isinstance(e, dict)]
    any_reco = any(e.get("event_type") in RECOMMENDATION_EVENTS for e in evs)

    def ok(e: dict) -> bool:
        if shop and e.get("shop_domain") and str(e["shop_domain"]).strip().lower() != shop:
            return False
        if before is not None:
            at = parse_ts(e.get("created_at"))
            if at is None or at > before:
                return False
        return True

    evs = [e for e in evs if ok(e)]
    evs.sort(key=lambda e: parse_ts(e.get("created_at")) or datetime.min.replace(tzinfo=timezone.utc))
    last = None
    for e in evs:
        if e.get("event_type") in RECOMMENDATION_EVENTS and (e.get("event_data") or {}).get("size"):
            last = e
    if last is None:
        size = canonical_size(fallback_size) if not any_reco else None
        return {"size": size, "basis": None, "score": None}
    ed = last.get("event_data") or {}
    size = canonical_size(ed.get("size"))
    score = _score_for(ed, size)
    if score is None:
        for e in reversed(evs):
            if e.get("event_type") in SCORE_EVENTS:
                sc = _score_for(e.get("event_data") or {}, size)
                if sc is not None:
                    score = sc
                    break
    basis = ed.get("basis")
    return {"size": size, "basis": str(basis)[:32] if basis else None, "score": score}


# ---------------------------------------------------------------------------- product matching

def _session_keys(s: dict) -> tuple[set[str], set[str], set[str]]:
    ids, handles, titles = set(), set(), set()
    for k in ("shopify_product_id", "product_id"):
        v = str(s.get(k) or "").strip()
        if not v:
            continue
        if is_numeric_id(v):
            ids.add(v)
        else:
            handles.add(v.lower())
    h = str(s.get("product_handle") or "").strip().lower()
    if h:
        handles.add(h)
    t = str(s.get("product_name") or "").strip().lower()
    if t:
        titles.add(t)
    return ids, handles, titles


def session_matches_line(session: dict, product_id: str, handle: Optional[str], title: Optional[str]) -> bool:
    """Numeric id first, then handle; the title is a fallback for sessions written before the
    widget sent the numeric id (their product_id is the URL handle, which an order line lacks
    unless product_attributes has synced the product)."""
    ids, handles, titles = _session_keys(session)
    if product_id and product_id in ids:
        return True
    if handle and handle.lower() in handles:
        return True
    if title and title.strip().lower() in titles:
        return True
    return False


def _in_window(session: dict, ordered_at: datetime) -> bool:
    created = parse_ts(session.get("created_at"))
    if created is None:
        return True  # unknown age: do not discard a session the cart itself names
    return ordered_at - SESSION_WINDOW <= created <= ordered_at + CLOCK_SKEW


def session_eligible(
    session: Optional[dict],
    shop: Optional[str],
    ordered_at: datetime,
    *,
    withdrawn: Optional[set] = None,
    strict_before: bool = False,
    consented_visitors: Optional[set] = None,
    visitor_id: Optional[str] = None,
    via_line_property: bool = False,
) -> bool:
    """May this session be linked to an order of `shop` placed at `ordered_at`?

    Consent is tri-state (review round 3, N1): consent_analytics true = consented, false =
    explicit refusal, null = unknown (the session started before the page told the widget,
    or the store runs an extension that never does, e.g. La Fam's la-fam-11).
      true   eligible
      false  never
      null   eligible when the visitor's latest consent_log row at or before the order says
             analytics=true (`consented_visitors`; the visitor is the session's own or the
             cart's / pixel's, passed as `visitor_id`), or when `via_line_property`: the
             session id came from this order's own cart (a line property or the cart
             attributes; same-cart rule, Revan 2026-12-16).
    Always: same shop (case-insensitive), not a minor's, neither the session's visitor nor
    the passed visitor withdrawn before the order, inside the window."""
    if not isinstance(session, dict):
        return False
    want = (shop or "").strip().lower()
    have = str(session.get("shop_domain") or "").strip().lower()
    if want and have != want:
        return False
    if session.get("is_minor") is True:
        return False
    consent = session.get("consent_analytics")
    if consent is False:
        return False
    if withdrawn and any(v in withdrawn for v in (session.get("visitor_id"), visitor_id) if v):
        return False
    if consent is not True and not via_line_property:
        vid = session.get("visitor_id") or visitor_id
        if not (vid and consented_visitors and vid in consented_visitors):
            return False
    if strict_before:
        created = parse_ts(session.get("created_at"))
        if created is None or created > ordered_at or created < ordered_at - SESSION_WINDOW:
            return False
        return True
    return _in_window(session, ordered_at)


# ---------------------------------------------------------------------------- order lines

def _float(v: Any) -> Optional[float]:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _order_email(order: dict) -> Optional[str]:
    return (
        order.get("email")
        or order.get("contact_email")
        or (order.get("customer") or {}).get("email")
        or None
    )


def _order_place(order: dict) -> tuple[Optional[str], Optional[str]]:
    addr = (
        order.get("shipping_address")
        or order.get("billing_address")
        or (order.get("customer") or {}).get("default_address")
        or {}
    )
    return (addr.get("country") or None, addr.get("city") or None)


def build_order_lines(
    order: dict,
    sessions_by_id: dict[str, dict],
    visitor_sessions: list[dict],
    now: datetime,
    *,
    shop_domain: Optional[str] = None,
    brand_id: Optional[str] = None,
    products_by_id: Optional[dict[str, dict]] = None,
    pepper: Optional[str] = None,
    device_class: Optional[str] = None,
    checkout_link: Optional[dict] = None,
    withdrawn_visitors: Optional[set] = None,
    consented_visitors: Optional[set] = None,
    legacy_line_property: bool = False,
) -> list[dict]:
    """One order_lines row per line of a Shopify order (REST shape, as orders/paid sends it).

    sessions_by_id   tryon_sessions rows for every id the order names (order_session_ids),
                     each optionally with "events": its recommendation events.
    visitor_sessions tryon_sessions rows of the cart's _tryon_visitor_id, same optional events.
    products_by_id   {numeric product id: {"handle", "option_names", "sizes"}} when known.
    device_class     fallback for unattributed lines (the order's own user agent, parsed).
    checkout_link    the checkout_links row for this order (TryOn Web Pixel), if any.
    withdrawn_visitors visitor ids whose latest consent_log row at or before the order says
                     analytics=false: their cart, pixel and session ids are ignored.
    consented_visitors visitor ids whose latest consent_log row at or before the order says
                     analytics=true: their sessions with unknown (null) consent are eligible.
    legacy_line_property kept for callers; since the same-cart rule (2026-12-16) every line
                     property counts, marked or not.
    Every session must pass session_eligible (shop, minor, consent, window): a session id in
    a line property or cart attribute is a claim, not proof (review 2026-12-05, #1).
    Rows carry no outcome columns, so an upsert never resets a return already recorded.
    """
    products_by_id = products_by_id or {}
    sessions = {str(k).lower(): v for k, v in (sessions_by_id or {}).items() if isinstance(v, dict)}
    ordered_at = parse_ts(order.get("created_at")) or parse_ts(order.get("processed_at")) or now
    web = is_web_order(order)
    withdrawn = set(withdrawn_visitors or ())
    consented = set(consented_visitors or ())
    shop = shop_domain

    cart_vid = cart_visitor_id(order)
    link_vid = str((checkout_link or {}).get("visitor_id") or "").strip()
    if not cart_vid and re.match(r"^[A-Za-z0-9_-]{8,64}$", link_vid):
        cart_vid = link_vid

    def ok(sess, strict=False, line_prop=False):
        return session_eligible(sess, shop, ordered_at, withdrawn=withdrawn, strict_before=strict,
                                consented_visitors=consented, visitor_id=cart_vid,
                                via_line_property=line_prop)

    cart_withdrawn = bool(cart_vid and cart_vid in withdrawn)
    if cart_withdrawn:
        # The shopper withdrew analytics consent before buying: nothing their cart, pixel,
        # visitor id or line properties carry may link this order (review #8, R4-2).
        cart_vid, cart_ids, link_ids, visitor_sessions = None, [], [], []
    else:
        cart_ids = cart_session_ids(order)
        link_ids = [sid for sid in link_session_ids(checkout_link) if sid not in cart_ids]
    vsessions = [s for s in (visitor_sessions or []) if isinstance(s, dict) and ok(s)]
    # Newest first; cart sessions keep the cart's own order.
    vsessions.sort(key=lambda s: parse_ts(s.get("created_at")) or ordered_at, reverse=True)
    # Same cart: the order's own cart attributes count without recorded consent (module doc).
    cart_sessions = [sessions[sid] | {"id": sid} for sid in cart_ids if sid in sessions and ok(sessions[sid], line_prop=True)]
    # Pixel session ids came from the browser after checkout: only sessions started before
    # the order count (review #2).
    cart_sessions += [sessions[sid] | {"id": sid} for sid in link_ids if sid in sessions and ok(sessions[sid], strict=True)]
    # "visitor" needs a real widget session of this shopper in this shop, not just an id a
    # page viewer's browser wrote (review #3).
    has_widget_session = bool(cart_sessions or vsessions)

    country, city = _order_place(order)
    email_hash = hash_email(_order_email(order), pepper)
    currency = str(order.get("currency") or "") or None
    customer_id = str((order.get("customer") or {}).get("id") or "").strip() or None
    source_name = str(order.get("source_name") or "").strip()[:64] or None
    checkout_token = str(order.get("checkout_token") or "").strip()[:128] or None

    lines: list[dict] = []
    for li in order.get("line_items") or []:
        if not isinstance(li, dict) or li.get("id") in (None, ""):
            continue
        pid = str(li.get("product_id") or "").strip() or None
        prod = products_by_id.get(pid or "", {}) or {}
        handle = prod.get("handle")
        title = li.get("title") or li.get("name")
        size, colour = extract_size_colour(li, prod.get("option_names"), prod.get("sizes"))

        attribution = "none"
        confidence: Optional[float] = None
        session: Optional[dict] = None
        session_id: Optional[str] = None
        product_matched = False

        sid = line_session_id(li) if web and not cart_withdrawn else None
        prop_session = sessions.get(sid) if sid else None
        # Same cart: the bought line's own session id counts with or without the consent marker.
        line_evidence = True
        if not web:
            pass  # pos / draft / app orders: stored, never attributed
        elif prop_session is not None and ok(prop_session, line_prop=line_evidence) and pid and \
                session_matches_line(prop_session, pid, handle, title):
            attribution, confidence, session_id = "line_property", CONFIDENCE["line_property"], sid
            session = prop_session | {"id": sid}
            product_matched = True
        else:
            for s in cart_sessions:
                if pid and session_matches_line(s, pid, handle, title):
                    attribution, confidence, session = "cart_session", CONFIDENCE["cart_session"], s
                    break
            if session is None:
                for s in vsessions:
                    if pid and session_matches_line(s, pid, handle, title):
                        attribution, confidence, session = "cart_session", CONFIDENCE["cart_session_visitor"], s
                        break
            if session is not None:
                session_id = str(session.get("id") or "").lower() or None
                product_matched = True
            elif has_widget_session:
                # A widget visitor, but no session touched this product: no session_id, and
                # the device comes from the order, not from an unrelated session.
                attribution, confidence = "visitor", CONFIDENCE["visitor"]

        reco = {"size": None, "basis": None, "score": None}
        if session is not None and product_matched:
            reco = summarise_recommendation(session.get("events") or [], session.get("size_recommended"),
                                            before=ordered_at, shop=shop)

        # The cart's visitor is recorded once a real, eligible widget session links this line
        # (or, for "visitor", this shopper); never for a line left at "none".
        visitor_id = None
        if attribution in ("line_property", "cart_session", "visitor"):
            visitor_id = (session or {}).get("visitor_id") or cart_vid
        qty = int(_float(li.get("quantity")) or 1)
        row = {
            "shop_domain": shop_domain,
            "brand_id": brand_id,
            "order_id": str(order.get("id")),
            "line_id": str(li.get("id")),
            "ordered_at": ordered_at.isoformat(),
            "product_id": pid,
            "variant_id": str(li.get("variant_id") or "").strip() or None,
            "sku": (str(li.get("sku")).strip() or None) if li.get("sku") else None,
            "title": (str(title)[:255] if title else None),
            "size_bought": size,
            "colour": colour,
            "quantity": max(qty, 0),
            "unit_price": _float(li.get("price")),
            "currency": currency,
            "attribution": attribution,
            "attribution_confidence": confidence,
            "session_id": session_id,
            "visitor_id": str(visitor_id)[:64] if visitor_id else None,
            "user_id": (str(session["user_id"]) if session and is_uuid(str(session.get("user_id") or "")) else None),
            "size_recommended": reco["size"],
            "recommendation_basis": reco["basis"],
            "recommendation_score": reco["score"],
            "country": country,
            "city": city,
            "device_class": (session or {}).get("device_class") or device_class,
            "customer_email_hash": email_hash,
            "customer_id": customer_id,
            "source_name": source_name,
            "discount_amount": _line_discount(li),
            "unit_price_eur": _unit_price_eur(li, currency),
            "checkout_token": checkout_token,
            "updated_at": now.isoformat(),
        }
        lines.append(row)

    _mark_bracketing(lines)
    return lines


def _line_discount(li: dict) -> Optional[float]:
    """Discount on the whole line: Shopify's per-line allocations, else total_discount."""
    allocs = li.get("discount_allocations")
    if isinstance(allocs, list) and allocs:
        total = 0.0
        for a in allocs:
            v = _float((a or {}).get("amount"))
            if v is not None:
                total += v
        return round(total, 2)
    v = _float(li.get("total_discount"))
    return round(v, 2) if v is not None else None


def _unit_price_eur(li: dict, currency: Optional[str]) -> Optional[float]:
    """Unit price in EUR when Shopify gives it in EUR (shop or presentment money). No FX
    conversion here: a guessed rate would put a wrong number into impact_eur."""
    if (currency or "").upper() == "EUR":
        return _float(li.get("price"))
    ps = li.get("price_set") or {}
    for k in ("shop_money", "presentment_money"):
        m = ps.get(k) or {}
        if str(m.get("currency_code") or "").upper() == "EUR":
            return _float(m.get("amount"))
    return None


ATTRIBUTION_RANK = {"none": 0, "inferred": 1, "visitor": 2, "cart_session": 3, "line_property": 4}
ATTRIBUTION_COLUMNS = (
    "attribution", "attribution_confidence", "session_id", "visitor_id", "user_id",
    "size_recommended", "recommendation_basis", "recommendation_score", "device_class",
)


def reattribute_lines(
    rows: list[dict],
    checkout_link: dict,
    sessions_by_id: dict[str, dict],
    visitor_sessions: list[dict],
    now: datetime,
    *,
    products_by_id: Optional[dict[str, dict]] = None,
    withdrawn_visitors: Optional[set] = None,
    consented_visitors: Optional[set] = None,
) -> dict[str, dict]:
    """The pixel arrived after orders/paid: rerun the ladder over the stored lines with the
    link, and return {line_id: changed attribution columns} only where it is strictly better
    (a cart-attribute or line-property label is never downgraded)."""
    if not rows:
        return {}
    first = rows[0]
    pseudo = {
        "id": first.get("order_id"),
        "created_at": first.get("ordered_at"),
        "source_name": first.get("source_name") or "web",
        "line_items": [
            {"id": r.get("line_id"), "product_id": r.get("product_id"), "variant_id": r.get("variant_id"),
             "title": r.get("title"), "quantity": r.get("quantity"), "variant_title": r.get("size_bought")}
            for r in rows
        ],
    }
    fresh = build_order_lines(
        pseudo, sessions_by_id, visitor_sessions, now,
        shop_domain=first.get("shop_domain"), products_by_id=products_by_id, checkout_link=checkout_link,
        withdrawn_visitors=withdrawn_visitors, consented_visitors=consented_visitors,
    )
    old = {str(r.get("line_id")): r for r in rows}
    out: dict[str, dict] = {}
    for f in fresh:
        o = old.get(f["line_id"]) or {}
        if ATTRIBUTION_RANK.get(f["attribution"], 0) > ATTRIBUTION_RANK.get(o.get("attribution") or "none", 0):
            upd = {k: f.get(k) for k in ATTRIBUTION_COLUMNS}
            if not upd.get("device_class"):
                upd.pop("device_class")
            out[f["line_id"]] = upd
    return out


def _mark_bracketing(lines: list[dict]) -> None:
    """A line is bracketed when the same product was bought in two or more sizes in this
    order (two colours in one size is not bracketing). Lines without a known size count by
    variant, so a bracket is not missed when the size could not be read."""
    by_product: dict[str, list[dict]] = defaultdict(list)
    for row in lines:
        if row.get("product_id"):
            by_product[row["product_id"]].append(row)
    for row in lines:
        row["is_bracketed"] = False
        row["bracket_sizes"] = None
    for rows in by_product.values():
        if len(rows) < 2:
            continue
        keys = {r.get("size_bought") or f"variant:{r.get('variant_id')}" for r in rows}
        sizes = sorted({r["size_bought"] for r in rows if r.get("size_bought")})
        if len(keys) >= 2:
            for r in rows:
                r["is_bracketed"] = True
                r["bracket_sizes"] = sizes or None


# ---------------------------------------------------------------------------- refunds

def refund_from_payload(refund: dict) -> dict:
    """refunds/create payload -> the shape apply_refunds reads."""
    items = []
    for rli in refund.get("refund_line_items") or []:
        if not isinstance(rli, dict):
            continue
        li = rli.get("line_item") or {}
        items.append({
            "line_item_id": str(rli.get("line_item_id") or li.get("id") or "") or None,
            "variant_id": str(li.get("variant_id") or "") or None,
            "quantity": int(_float(rli.get("quantity")) or 0),
            "subtotal": _float(rli.get("subtotal")) or 0.0,
            "restock_type": rli.get("restock_type"),
        })
    return {
        "refund_id": str(refund.get("id") or ""),
        "created_at": refund.get("created_at") or refund.get("processed_at"),
        "note": (refund.get("note") or "").strip() or None,
        "items": items,
    }


def refund_from_event(event: dict) -> dict:
    """A stored `return` analytics event -> the same shape. Events written before
    2026-12-05 lack line_item_id and created_at; variant and the event time stand in."""
    ed = event.get("event_data") or {}
    items = []
    for it in ed.get("items") or []:
        if not isinstance(it, dict):
            continue
        items.append({
            "line_item_id": str(it.get("line_item_id") or "") or None,
            "variant_id": str(it.get("variant_id") or "") or None,
            "quantity": int(_float(it.get("quantity")) or 0),
            "subtotal": _float(it.get("subtotal")) or 0.0,
            "restock_type": it.get("restock_type"),
        })
    return {
        "refund_id": str(ed.get("refund_id") or ""),
        "created_at": ed.get("refund_created_at") or event.get("created_at"),
        "note": (str(ed.get("reason") or "").strip() or None),
        "items": items,
    }


def apply_refunds(lines: list[dict], refunds: list[dict]) -> dict[str, dict]:
    """Outcome columns per line_id, recomputed from every refund of the order, so a retried
    or out-of-order webhook gives the same answer. A refund with restock_type "cancel" (the
    line was cancelled before it shipped) moves money but is not a return."""
    by_line = {str(r["line_id"]): r for r in lines if r.get("line_id")}
    by_variant: dict[str, list[str]] = defaultdict(list)
    for r in lines:
        if r.get("variant_id"):
            by_variant[str(r["variant_id"])].append(str(r["line_id"]))

    acc: dict[str, dict] = {}
    seen: set[str] = set()
    for rf in sorted(refunds or [], key=lambda r: parse_ts(r.get("created_at")) or datetime.max.replace(tzinfo=timezone.utc)):
        rid = rf.get("refund_id") or ""
        if rid and rid in seen:
            continue
        if rid:
            seen.add(rid)
        at = parse_ts(rf.get("created_at"))
        for it in rf.get("items") or []:
            lid = it.get("line_item_id")
            if not lid or lid not in by_line:
                cands = by_variant.get(str(it.get("variant_id") or ""), [])
                lid = cands[0] if len(cands) == 1 else None
            if not lid:
                continue
            a = acc.setdefault(lid, {"returned_qty": 0, "refunded_amount": 0.0, "returned_at": None, "note": None})
            a["refunded_amount"] += float(it.get("subtotal") or 0.0)
            if (it.get("restock_type") or "") != "cancel" and int(it.get("quantity") or 0) > 0:
                a["returned_qty"] += int(it["quantity"])
                if at and (a["returned_at"] is None or at < a["returned_at"]):
                    a["returned_at"] = at
            if rf.get("note"):
                a["note"] = rf["note"]

    out: dict[str, dict] = {}
    for lid, a in acc.items():
        line = by_line[lid]
        qty = int(line.get("quantity") or 0)
        returned_qty = min(a["returned_qty"], qty) if qty else a["returned_qty"]
        ordered = parse_ts(line.get("ordered_at"))
        days = None
        if a["returned_at"] and ordered:
            days = max((a["returned_at"] - ordered).days, 0)
        upd = {
            "returned_qty": returned_qty,
            "refunded_amount": round(a["refunded_amount"], 2),
            "returned_at": a["returned_at"].isoformat() if a["returned_at"] else None,
            "days_to_return": days,
        }
        if a["note"]:
            upd["return_reason_note"] = a["note"][:500]
        out[lid] = upd
    return out


# ---------------------------------------------------------------------------- returns

RETURN_TOPIC_STATUS = {
    "returns/request": "requested",
    "returns/approve": "open",
    "returns/close": "closed",
    "returns/decline": "declined",
}
RETURN_REASONS = {
    "SIZE_TOO_SMALL", "SIZE_TOO_LARGE", "UNWANTED", "NOT_AS_DESCRIBED", "WRONG_ITEM",
    "DEFECTIVE", "STYLE", "COLOR", "OTHER", "UNKNOWN",
}


def gid_tail(value: Any) -> Optional[str]:
    """'gid://shopify/LineItem/123' or 123 -> '123'."""
    s = str(value or "").strip()
    if not s:
        return None
    tail = s.rsplit("/", 1)[-1]
    return tail if tail.isdigit() else None


def parse_return_payload(payload: dict, topic: str) -> dict:
    """returns/* webhook -> {return_id, order_id, status, lines: [{line_id, reason, note, qty}]}.
    request/approve list return line items; close/decline may only name the return."""
    order = payload.get("order") if isinstance(payload.get("order"), dict) else {}
    order_id = gid_tail(order.get("id")) or gid_tail(order.get("admin_graphql_api_id")) or gid_tail(payload.get("order_id"))
    lines = []
    rlis = payload.get("return_line_items")
    if isinstance(rlis, dict):  # GraphQL-ish {"edges"/"nodes"}
        rlis = rlis.get("nodes") or [e.get("node") for e in rlis.get("edges") or [] if isinstance(e, dict)]
    for rli in rlis or []:
        if not isinstance(rli, dict):
            continue
        fli = rli.get("fulfillment_line_item") or {}
        li = fli.get("line_item") or rli.get("line_item") or {}
        line_id = (
            gid_tail(li.get("id")) or gid_tail(li.get("admin_graphql_api_id"))
            or gid_tail(rli.get("line_item_id"))
        )
        reason = str(rli.get("return_reason") or "").strip().upper().replace(" ", "_") or None
        if reason and reason not in RETURN_REASONS:
            reason = "OTHER"
        note = str(rli.get("return_reason_note") or rli.get("customer_note") or "").strip() or None
        lines.append({"line_id": line_id, "reason": reason, "note": note[:500] if note else None,
                      "qty": int(_float(rli.get("quantity")) or 0)})
    status = RETURN_TOPIC_STATUS.get(topic)
    if status is None:
        raw = str(payload.get("status") or "").strip().lower()
        status = raw or None
    return {
        "return_id": gid_tail(payload.get("id")) or gid_tail(payload.get("admin_graphql_api_id")),
        "order_id": order_id,
        "status": status,
        "lines": lines,
    }


# ---------------------------------------------------------------------------- backfill inference

INFER_WINDOW = timedelta(days=7)


def infer_attribution(
    line: dict,
    candidates: list[dict],
    products_by_id: Optional[dict[str, dict]] = None,
    claimed: Optional[set] = None,
    *,
    consented_visitors: Optional[set] = None,
    withdrawn_visitors: Optional[set] = None,
    allow_unknown_consent: bool = False,
) -> Optional[dict]:
    """Backfill only (contract section 2): a historical line without any exact link, matched
    to a widget session by product + size + time. Never mixed with exact labels: the result
    is always attribution 'inferred', with a confidence that says how much to trust it.

    Evidence required: the session is on this product (numeric id, handle or title), the
    widget added this line's size to the cart in that session, and the session is at most
    7 days before the order. A product-only match is NOT evidence: on a popular product
    hundreds of other shoppers' sessions fall in any 7-day window (La Fam dry run,
    2026-12-05: product-only matching labelled 1,064 lines against a measured upper bound
    of ~92). Each session can explain one line only (`claimed`, updated in place).

    candidates: tryon_sessions rows with "sizes" (sizes added to cart / selected) and
    "added_to_cart" (bool), optionally "events".
    Confidence 0.6 within 72 h of the order, 0.3 up to 7 days; minus 0.1 per other session
    with equally good evidence (ambiguity), floor 0.1.
    Consent (R4-3): refused or minor never; withdrawn visitor never; unknown (null) only with
    a consent_log yes for the session's visitor, or `allow_unknown_consent` (history before
    the consent-aware extension, Revan 2026-12-08).
    """
    yes = set(consented_visitors or ())
    no = set(withdrawn_visitors or ())
    ordered_at = parse_ts(line.get("ordered_at"))
    pid = str(line.get("product_id") or "")
    size = canonical_size(line.get("size_bought"))
    if not ordered_at or not pid or not size:
        return None
    claimed = claimed if claimed is not None else set()
    handle = ((products_by_id or {}).get(pid) or {}).get("handle")
    scored: list[tuple[float, datetime, dict]] = []
    for s in candidates or []:
        sid = str(s.get("id") or "").lower()
        if not sid or sid in claimed or not s.get("added_to_cart"):
            continue
        if s.get("is_minor") is True or s.get("consent_analytics") is False:
            continue
        if s.get("visitor_id") and s["visitor_id"] in no:
            continue
        if s.get("consent_analytics") is not True and not allow_unknown_consent and \
                not (s.get("visitor_id") and s["visitor_id"] in yes):
            continue
        created = parse_ts(s.get("created_at"))
        if not created or not (ordered_at - INFER_WINDOW <= created <= ordered_at + CLOCK_SKEW):
            continue
        if size not in {canonical_size(x) for x in (s.get("sizes") or []) if x}:
            continue
        if not session_matches_line(s, pid, handle, line.get("title")):
            continue
        score = 0.6 if ordered_at - created <= timedelta(hours=72) else 0.3
        scored.append((score, created, s))
    if not scored:
        return None
    scored.sort(key=lambda t: (t[0], t[1]), reverse=True)
    best_score, _, best = scored[0]
    ties = sum(1 for sc, _, _ in scored[1:] if sc >= best_score)
    confidence = round(max(best_score - 0.1 * ties, 0.1), 2)
    best_id = str(best.get("id")).lower()
    claimed.add(best_id)
    reco = summarise_recommendation(best.get("events") or [], best.get("size_recommended"), before=ordered_at)
    return {
        "attribution": "inferred",
        "attribution_confidence": confidence,
        "session_id": best_id,
        "visitor_id": best.get("visitor_id"),
        "user_id": str(best["user_id"]) if is_uuid(str(best.get("user_id") or "")) else None,
        "size_recommended": reco["size"],
        "recommendation_basis": reco["basis"],
        "recommendation_score": reco["score"],
    }
