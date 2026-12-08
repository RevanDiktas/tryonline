"""
Build app/services/intelligence/geo_places.json from GeoNames (https://download.geonames.org/export/dump/,
CC BY 4.0): country name -> ISO code, and (ISO, city name) -> [lat, lon, display name] for every place with
>= 30,000 people (name + ASCII name; Latin-script alternate spellings from 200,000 people), so the dashboard can put each city
where it is instead of guessing.

    curl -O https://download.geonames.org/export/dump/cities1000.zip && unzip cities1000.zip
    curl -O https://download.geonames.org/export/dump/countryInfo.txt
    python scripts/build_geo_places.py <dir with those files> [--extra cities.txt]

--extra: a file of "Country<TAB>City" lines (e.g. the cities a store has seen) to include from
cities1000 even when smaller than 15,000.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services.intelligence.geo import norm  # noqa: E402

MIN_POP = 30000
ALT_POP = 200000   # spellings like 'The Hague', 'Milano' for cities this big
OUT = Path(__file__).resolve().parents[1] / "app/services/intelligence/geo_places.json"


def main(src: str, extra: str | None) -> None:
    countries, capitals = {}, {}
    for line in open(f"{src}/countryInfo.txt", encoding="utf-8"):
        if line.startswith("#"):
            continue
        f = line.rstrip("\n").split("\t")
        countries[norm(f[4])] = f[0]
        if norm(f[4]).startswith("the "):
            countries[norm(f[4])[4:]] = f[0]
        capitals[f[0]] = f[5]
    countries.update({"hong kong sar china": "HK", "macao sar china": "MO", "czechia": "CZ", "czech republic": "CZ",
                      "south korea": "KR", "russia": "RU", "taiwan": "TW", "turkiye": "TR", "turkey": "TR",
                      "vietnam": "VN", "reunion": "RE"})
    wanted = set()
    if extra:
        for line in open(extra, encoding="utf-8"):
            parts = line.rstrip("\n").split("\t")
            if len(parts) == 2 and countries.get(norm(parts[0])):
                wanted.add((countries[norm(parts[0])], norm(parts[1])))
    best: dict[str, tuple] = {}
    for line in open(f"{src}/cities1000.txt", encoding="utf-8"):
        f = line.split("\t")
        iso, pop = f[8], int(f[14] or 0)
        main = {norm(f[1]), norm(f[2])}
        alts = {norm(a) for a in f[3].split(",") if a and len(a) < 30 and a.isascii()}
        big = pop >= MIN_POP or f[1] == capitals.get(iso)
        for n in main | alts:
            if not n:
                continue
            keep = (iso, n) in wanted or (big and n in main) or (pop >= ALT_POP and n in alts)
            if not keep:
                continue
            k = f"{iso}|{n}"
            if k not in best or pop > best[k][0]:
                best[k] = (pop, round(float(f[4]), 3), round(float(f[5]), 3), f[1])
    places = {k: [v[1], v[2], v[3]] for k, v in best.items()}
    caps = {iso: places.get(f"{iso}|{norm(c)}") for iso, c in capitals.items() if places.get(f"{iso}|{norm(c)}")}
    OUT.write_text(json.dumps({"source": "GeoNames cities1000 + countryInfo (CC BY 4.0)", "countries": countries,
                               "capitals": caps, "places": places}, ensure_ascii=False, separators=(",", ":")))
    print(OUT, len(places), "places", OUT.stat().st_size // 1024, "KB")


if __name__ == "__main__":
    args = sys.argv[1:]
    extra = args[args.index("--extra") + 1] if "--extra" in args else None
    main(args[0], extra)
