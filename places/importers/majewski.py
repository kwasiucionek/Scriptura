"""Odnośniki do „Mapy Ziemi Świętej” Marcina Majewskiego (majewskimarcin.pl, za zgodą autora).

Mapa ma własne adresy miejsc: …/mapa-ziemi-swietej/#m=<id>. Lista miejsc jest w jej
pliku dane.json (klucz „miejsca”: id, n — nazwa, alt — inne nazwy, lat/lon, typ:
m — miejscowość, g — góra, w — woda). Z danych bierzemy tylko id do linku; treści
mapy nie kopiujemy.

Dopasowanie do Place: ta sama nazwa (n lub alt) po złożeniu (bez znaków diakrytycznych,
myślniki jak spacje, bez „góra”) z name_pl, aliases_pl albo nazwą EN, i któryś kandydat
lokalizacji w promieniu MAX_KM. Z kilku miejsc o tej nazwie wygrywa najbliższe; jedno
Place dostaje co najwyżej jeden link. OVERRIDES — ręczne pary, gdy nazwy się różnią.
"""

from __future__ import annotations

import json
import math
import re
import unicodedata
import urllib.request
from collections.abc import Iterable
from dataclasses import dataclass, field

MAP_URL = "https://majewskimarcin.pl/mapa-ziemi-swietej/"
DATA_URL = MAP_URL + "dane.json"
USER_AGENT = "Scriptura/0.1 (https://scriptura.cytr.us)"
MAX_KM = 12.0

# id na mapie Majewskiego -> slug Place (OpenBible), gdy nazwy się nie pokrywają
OVERRIDES: dict[str, str] = {}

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
    names: set[str]  # złożone
    points: list[
        tuple[float, float]
    ]  # (lat, lon) kandydatów lokalizacji, [0] = najlepszy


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

    best: dict[int, tuple[float, str]] = {}  # pk -> (odległość, id mapy)
    missing: list[MapPlace] = []
    for mp in map_places:
        if mp.id in overrides and overrides[mp.id] in by_slug:
            c = by_slug[overrides[mp.id]]
            best[c.pk] = (-1.0, mp.id)  # ręczna para wygrywa
            continue
        found = {c.pk: c for n in mp.names for c in by_name.get(n, [])}
        scored = sorted(
            (d, c.pk) for c in found.values() if (d := _distance(mp, c)) <= max_km
        )
        if not scored:
            missing.append(mp)
            continue
        d, pk = scored[0]
        if pk not in best or d < best[pk][0]:
            best[pk] = (d, mp.id)
    return {pk: map_id for pk, (_, map_id) in best.items()}, missing
