"""Odnośniki do „Mapy Ziemi Świętej” Marcina Majewskiego (majewskimarcin.pl, za zgodą autora).

Mapa ma własne adresy miejsc: …/mapa-ziemi-swietej/#m=<id>. Lista miejsc jest w jej
pliku dane.json (klucz „miejsca”: id, n — nazwa, alt — inne nazwy, lat/lon, typ:
m — miejscowość, g — góra, w — woda). Z danych bierzemy tylko id do linku; treści
mapy nie kopiujemy.

Dopasowanie do Place: ta sama nazwa (n lub alt) po złożeniu (bez znaków diakrytycznych,
myślniki jak spacje, bez „góra”) z name_pl, nazwą EN albo aliases_pl, i któryś kandydat
lokalizacji w promieniu MAX_KM. Z kilku takich miejsc wygrywa: nazwa główna przed
wariantem (Ariel ma wariant „Jerozolima”, ale linkujemy Jerozolimę), potem bliskie
(do NEAR_KM) przed dalszymi, potem częściej wymieniane w Biblii. Bez wspólnej nazwy —
podobna pisownia (Szunem/Sunem, Dotain/Dotan) i punkt do FUZZY_KM. Jedno Place dostaje
co najwyżej jeden link. OVERRIDES — ręczne pary, gdy nazwy się różnią (Magdala/Magadan).
"""

from __future__ import annotations

import json
import math
import re
import unicodedata
import urllib.request
from collections.abc import Iterable
from dataclasses import dataclass, field
from difflib import SequenceMatcher

MAP_URL = "https://majewskimarcin.pl/mapa-ziemi-swietej/"
DATA_URL = MAP_URL + "dane.json"
USER_AGENT = "Scriptura/0.1 (https://scriptura.cytr.us)"
MAX_KM = 12.0
NEAR_KM = 3.0
FUZZY_KM = 2.0
FUZZY_RATIO = 0.8

# id na mapie Majewskiego -> slug Place (OpenBible), gdy nazwy się nie pokrywają
OVERRIDES: dict[str, str] = {
    "magdala": "magadan",  # Mt 15,39 (Majdal)
    "tanak": "taanach",
    "zif": "ziph-1",
    "efraim": "ephraim-2",  # miasto (J 11,54), nie góra Efraima
    "betania-za-jordanem": "bethany-2",  # J 1,28
    "engaddi": "engedi",
}

_PREFIX_RE = re.compile(r"^(gora|gory|jezioro|morze|zrodla|zrodlo)\s+")
_SPLIT_RE = re.compile(r"[,;/]| albo | lub ")


def link(map_id: str) -> str:
    return f"{MAP_URL}#m={map_id}" if map_id else ""


def fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    text = text.replace("ł", "l").replace("-", " ")
    text = re.sub(r"\s+", " ", text).strip()
    return _PREFIX_RE.sub("", text)


def km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(a))


@dataclass
class MapPlace:
    id: str
    name: str
    lat: float
    lon: float
    kind: str = "m"
    names: set[str] = field(default_factory=set)  # złożone warianty nazwy


@dataclass
class Candidate:
    """Place z Scriptury w postaci potrzebnej do dopasowania."""

    pk: int
    slug: str
    names: set[str]  # złożone: name_pl, nazwa EN i warianty
    # (lat, lon) kandydatów lokalizacji, [0] = najlepszy
    points: list[tuple[float, float]]
    primary: set[str] = field(default_factory=set)  # złożone name_pl i nazwa EN
    verse_count: int = 0


def parse(data: dict) -> list[MapPlace]:
    out = []
    for row in data.get("miejsca") or []:
        if not row.get("id") or row.get("lat") is None or row.get("lon") is None:
            continue
        mp = MapPlace(
            id=str(row["id"]),
            name=str(row.get("n") or ""),
            lat=float(row["lat"]),
            lon=float(row["lon"]),
            kind=str(row.get("typ") or "m"),
        )
        variants = [mp.name, *_SPLIT_RE.split(str(row.get("alt") or ""))]
        mp.names = {fold(v) for v in variants if fold(v)}
        out.append(mp)
    return out


def fetch(url: str = DATA_URL, timeout: int = 30) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (stały adres https)
        return json.load(resp)


def _distance(mp: MapPlace, cand: Candidate) -> float:
    return min(km(mp.lat, mp.lon, lat, lon) for lat, lon in cand.points)


def _similarity(a: set[str], b: set[str]) -> float:
    return max((SequenceMatcher(None, x, y).ratio() for x in a for y in b), default=0.0)


def match(
    map_places: Iterable[MapPlace],
    candidates: Iterable[Candidate],
    max_km: float = MAX_KM,
    overrides: dict[str, str] | None = None,
) -> tuple[dict[int, str], list[MapPlace]]:
    """Zwraca ({pk Place: id na mapie}, nieprzypisane miejsca mapy)."""
    overrides = OVERRIDES if overrides is None else overrides
    cands = [c for c in candidates if c.points]
    by_name: dict[str, list[Candidate]] = {}
    for c in cands:
        for n in c.names:
            by_name.setdefault(n, []).append(c)
    by_slug = {c.slug: c for c in cands}

    best: dict[int, tuple[tuple, str]] = {}  # pk -> (klucz rankingu, id mapy)
    missing: list[MapPlace] = []
    for mp in map_places:
        main = fold(mp.name)
        scored: list[tuple[tuple, int]] = []
        if mp.id in overrides and overrides[mp.id] in by_slug:
            scored = [((-1,), by_slug[overrides[mp.id]].pk)]  # ręczna para wygrywa
        else:
            found = {c.pk: c for n in mp.names for c in by_name.get(n, [])}
            for c in found.values():
                d = _distance(mp, c)
                if d > max_km:
                    continue
                rank = 0 if main in c.primary else 1 if mp.names & c.primary else 2
                scored.append(((rank, d > NEAR_KM, -c.verse_count, d), c.pk))
        if not scored:  # podobna pisownia, punkt tuż obok
            for c in cands:
                if (d := _distance(mp, c)) > FUZZY_KM:
                    continue
                if (r := _similarity(mp.names, c.names)) >= FUZZY_RATIO:
                    scored.append(((3, -r, -c.verse_count, d), c.pk))
        if not scored:
            missing.append(mp)
            continue
        key, pk = min(scored)
        if pk not in best or key < best[pk][0]:
            best[pk] = (key, mp.id)
    return {pk: map_id for pk, (_, map_id) in best.items()}, missing
