"""Linki do Mapy Ziemi Świętej M. Majewskiego: parser dane.json, dopasowanie, polecenie, dymki."""

import json

import pytest
from django.core.management import call_command

from places.importers import majewski
from places.models import Place, PlaceLocation
from places.service import places_for_ranges, reset_caches
from places.tests.test_places import GEN

DATA = {
    "miejsca": [
        {"id": "betel", "n": "Betel", "alt": "", "lat": 31.923, "lon": 35.241, "typ": "m"},
        {"id": "akko", "n": "Akko", "alt": "Ptolemaida", "lat": 32.921, "lon": 35.088, "typ": "m"},
        {"id": "gora-tabor", "n": "Tabor", "alt": "", "lat": 32.686, "lon": 35.393, "typ": "g"},
        {"id": "bet-szean", "n": "Bet-Szean", "alt": "Scytopolis", "lat": 32.504, "lon": 35.503, "typ": "m"},
        {"id": "kursi", "n": "Kursi", "alt": "", "lat": 32.826, "lon": 35.650, "typ": "m"},
        {"id": "bez-wspolrzednych", "n": "X"},
    ],
    "karty": [],
}  # fmt: skip


def test_fold_and_parse():
    assert majewski.fold("Góra Błogosławieństw") == "blogoslawienstw"
    assert majewski.fold("Bet-Szean") == "bet szean"
    assert majewski.fold("źródła Charod") == "charod"
    rows = majewski.parse(DATA)
    assert [r.id for r in rows] == ["betel", "akko", "gora-tabor", "bet-szean", "kursi"]
    assert rows[1].names == {"akko", "ptolemaida"}
    assert (
        majewski.link("betel")
        == "https://majewskimarcin.pl/mapa-ziemi-swietej/#m=betel"
    )
    assert majewski.link("") == ""


def test_match_by_name_and_distance_nearest_wins():
    rows = majewski.parse(DATA)
    C = majewski.Candidate
    cands = [
        C(1, "bethel-1", {"bethel", "betel"}, [(31.9228, 35.2414)]),
        C(2, "bethel-2", {"betel"}, [(31.25, 34.79)]),  # inne Betel, daleko na Negebie
        C(3, "ptolemais", {"ptolemais", "ptolemaida"}, [(32.92, 35.07)]),  # przez alt
        C(
            4, "mount-tabor", {"mount tabor", "tabor"}, [(32.687, 35.39)]
        ),  # „góra” zdjęta
        C(
            5, "beth-shan", {"beth shan", "bet szean"}, [(40.0, 40.0), (32.50, 35.50)]
        ),  # drugi kandydat
        C(6, "nowhere", {"kursi"}, []),  # bez współrzędnych
    ]
    pairs, missing = majewski.match(rows, cands, overrides={})
    assert pairs == {1: "betel", 3: "akko", 4: "gora-tabor", 5: "bet-szean"}
    assert [m.id for m in missing] == ["kursi"]
    pairs, _ = majewski.match(rows, cands, overrides={"kursi": "bethel-2"})
    assert pairs[2] == "kursi"


def test_match_prefers_main_name_then_fuzzy_spelling():
    rows = majewski.parse(
        {
            "miejsca": [
                {"id": "jerozolima", "n": "Jerozolima", "lat": 31.777, "lon": 35.234},
                {"id": "szunem", "n": "Szunem", "lat": 32.606, "lon": 35.334},
                {"id": "kursi", "n": "Kursi", "lat": 32.826, "lon": 35.650},
            ]
        }
    )
    C = majewski.Candidate
    cands = [
        # Ariel ma wariant „Jerozolima” i ten sam punkt — wygrywa nazwa główna
        C(1, "ariel", {"ariel", "jerozolima"}, [(31.777, 35.234)], {"ariel"}, 3),
        C(2, "jerusalem", {"jerusalem", "jerozolima"}, [(31.777, 35.234)], {"jerusalem", "jerozolima"}, 800),
        C(3, "shunem", {"shunem", "szemun", "sunem"}, [(32.606, 35.334)], {"shunem", "szemun"}, 9),
        C(4, "dalmanutha", {"dalmanutha"}, [(32.85, 35.62)], {"dalmanutha"}, 1),
    ]  # fmt: skip
    pairs, missing = majewski.match(rows, cands, overrides={})
    assert pairs == {2: "jerozolima", 3: "szunem"}  # Szunem ~ Sunem, punkt ten sam
    assert [m.id for m in missing] == ["kursi"]  # nic podobnego w pobliżu


@pytest.fixture
def betel():
    p = Place.objects.create(
        openbible_id="a64f355", slug="bethel-1", name="Bethel", name_pl="Betel",
        verse_count=69, url="https://www.openbible.info/geo/ancient/a64f355/bethel-1",
    )  # fmt: skip
    PlaceLocation.objects.create(
        place=p, order=0, name="Beitin", lon=35.2414, lat=31.9228
    )
    p.refs.create(ordinal=GEN + 12_008)
    stale = Place.objects.create(
        openbible_id="a9", slug="old", name="Old", majewski_id="stare"
    )
    PlaceLocation.objects.create(place=stale, order=0, name="Old", lon=10.0, lat=10.0)
    reset_caches()
    yield p
    reset_caches()


@pytest.mark.django_db
def test_command_links_places_and_clears_stale(betel, tmp_path, client):
    f = tmp_path / "dane.json"
    f.write_text(json.dumps(DATA), encoding="utf-8")
    call_command("link_majewski_map", file=str(f), dry_run=True)
    assert Place.objects.get(pk=betel.pk).majewski_id == ""
    call_command("link_majewski_map", file=str(f))
    assert Place.objects.get(pk=betel.pk).majewski_id == "betel"
    assert (
        Place.objects.get(slug="old").majewski_id == ""
    )  # nie ma już pary -> link zdjęty

    out = places_for_ranges([(GEN + 12_001, GEN + 12_009)])
    assert out[0].majewski == "https://majewskimarcin.pl/mapa-ziemi-swietej/#m=betel"
    data = client.get("/mapa/dane.json").json()
    row = next(p for p in data["places"] if p["name"] == "Betel")
    assert row["majewski"].endswith("#m=betel")
