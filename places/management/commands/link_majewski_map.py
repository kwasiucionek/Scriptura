"""Odnośniki z miejsc Scriptury do „Mapy Ziemi Świętej” Marcina Majewskiego (za zgodą autora).

python manage.py link_majewski_map             # pobiera dane.json z mapy i zapisuje Place.majewski_id
python manage.py link_majewski_map --dry-run   # tylko pokazuje pary i miejsca bez pary
python manage.py link_majewski_map --file dane.json

Po ponownym import_places linki zostają (import przenosi majewski_id po openbible_id);
po zmianach na mapie wystarczy uruchomić polecenie jeszcze raz.
"""

import json
from pathlib import Path

from django.core.cache import cache
from django.core.management.base import BaseCommand
from django.db import transaction

from places.importers import majewski
from places.models import Place, PlaceLocation
from places.service import MAP_CACHE_KEY


def candidates() -> list[majewski.Candidate]:
    points: dict[int, list[tuple[float, float]]] = {}
    for pid, lat, lon in PlaceLocation.objects.order_by(
        "place_id", "order"
    ).values_list("place_id", "lat", "lon"):
        points.setdefault(pid, []).append((lat, lon))
    out = []
    fold = majewski.fold
    for p in Place.objects.filter(id__in=points).only(
        "id", "slug", "name", "name_pl", "aliases_pl", "verse_count"
    ):
        primary = {fold(n) for n in (p.name, p.name_pl) if n and fold(n)}
        names = primary | {fold(n) for n in p.aliases_pl or [] if n and fold(n)}
        out.append(
            majewski.Candidate(
                pk=p.id,
                slug=p.slug,
                names=names,
                points=points[p.id],
                primary=primary,
                verse_count=p.verse_count,
            )
        )
    return out


class Command(BaseCommand):
    help = "Linki z miejsc do Mapy Ziemi Świętej M. Majewskiego (Place.majewski_id)"

    def add_arguments(self, parser):
        parser.add_argument("--file", help="lokalny dane.json zamiast pobierania")
        parser.add_argument("--url", default=majewski.DATA_URL)
        parser.add_argument("--max-km", type=float, default=majewski.MAX_KM)
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **o):
        if o["file"]:
            data = json.loads(Path(o["file"]).read_text(encoding="utf-8"))
        else:
            data = majewski.fetch(o["url"])
        map_places = majewski.parse(data)
        pairs, missing = majewski.match(map_places, candidates(), max_km=o["max_km"])

        labels = {p.id: p.label for p in Place.objects.filter(id__in=pairs)}
        by_map = {mp.id: mp for mp in map_places}
        for pk, map_id in sorted(pairs.items(), key=lambda kv: kv[1]):
            name = by_map[map_id].name
            label = labels.get(pk, "?")
            flag = "" if majewski.fold(name) == majewski.fold(label) else "  ≠ nazwa"
            self.stdout.write(f"  {map_id:28} -> {label} (#{pk}){flag}")
        for mp in missing:
            self.stdout.write(self.style.WARNING(f"  bez pary: {mp.id} ({mp.name})"))
        linked_map = len(set(pairs.values()))
        summary = (
            f"miejsc na mapie: {len(by_map)} · z parą: {linked_map}"
            f" · Place z linkiem: {len(pairs)} · bez pary: {len(missing)}"
        )
        if o["dry_run"]:
            self.stdout.write(summary + " (dry-run, nic nie zapisano)")
            return
        with transaction.atomic():
            Place.objects.exclude(majewski_id="").exclude(id__in=pairs).update(
                majewski_id=""
            )
            for pk, map_id in pairs.items():
                Place.objects.filter(id=pk).update(majewski_id=map_id)
        cache.delete(MAP_CACHE_KEY)
        self.stdout.write(self.style.SUCCESS(summary))
