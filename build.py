#!/usr/bin/env python3
"""A COUNTRY OF OPENSTREETMAP AS SMALL FILES (25 Dec 2026).

The public Overpass servers are full most of the day, so Admin -> Whole countries first looks for a file made ahead. This script makes it:
it reads a country's file of Geofabrik (made to be downloaded whole; the data is OpenStreetMap's, ODbL) and writes, for each of the parts
of src/lib/countryLoad.js, the same elements Overpass would answer with ("out center tags"), and for routes their lines ("out geom").

    python build.py nz new-zealand-latest.osm.pbf out/

It decides nothing about what a thing IS: that stays in one place, countryLoad.js. It only takes out what that file asks for.
"""
import json, os, re, sys, datetime
import osmium

OTHER = ("alt_name", "old_name", "official_name", "short_name", "loc_name")      # the names people say (`alsoOf` in countryLoad.js)
KEEP = ("name", "name:en", *OTHER, "route", "tourism", "natural", "climbing", "sport", "leisure", "amenity", "emergency", "shop", "sac_scale", "ele", "wikimedia_commons", "wikidata",
        "phone", "contact:phone", "opening_hours", "website", "contact:website", "access", "brand", "operator", "information", "defibrillator:location", "description",
        # what a place to sleep has (factsOfTags in src/lib/sleepFacts.js)
        "drinking_water", "toilets", "shower", "showers", "power_supply", "electricity", "fee", "tents", "caravans", "dog", "dogs", "self_contained", "sanitary_dump_station",
        # what a sight is (sightKind in src/lib/countryLoad.js)
        "waterway", "water", "geological", "boundary", "protect_class", "protection_title", "man_made", "height", "garden:type", "attraction", "temperature", "backcountry",
        # what one visits (visitKind in src/lib/countryLoad.js)
        "craft", "highway",
        # an information board (handyKind)
        "board_type")
SPORTS = ("climbing", "bouldering")
HELP_A = {"hospital", "clinic", "police", "fire_station", "ranger_station", "sanitary_dump_station", "toilets", "shower", "drinking_water", "water_point", "charging_station", "fuel"}
HELP_E = {"ambulance_station", "mountain_rescue", "water_rescue", "lifeguard", "lifeguard_base", "lifeboat_station", "ses_station", "phone", "defibrillator"}
EAT = {"restaurant", "pub", "cafe", "food_court"}
ADDR = ("addr:housenumber", "addr:street", "addr:city", "addr:suburb")
EAT_KEEP = (*ADDR, "name", "name:en", "craft", "amenity", "shop", "brand", "cuisine", "opening_hours", "phone", "contact:phone", "website", "contact:website")
LINES_A_FILE = 150
# (31 Dec 2026) every other business with a name (shopKind in countryLoad.js): the shop, the bar, the bank, the cinema, the rental, the office
SHOP_A = {"bar", "nightclub", "biergarten", "ice_cream", "bank", "bureau_de_change", "cinema", "theatre", "casino", "arts_centre", "post_office", "doctors", "dentist", "veterinary", "car_rental", "bicycle_rental",
          "boat_rental", "motorcycle_rental", "car_wash", "vehicle_inspection", "marketplace", "library", "coworking_space", "spa", "events_venue", "driving_school", "studio"}
SHOP_L = {"fitness_centre", "bowling_alley", "escape_game", "amusement_arcade", "water_park", "miniature_golf", "sauna", "dance", "sports_centre", "trampoline_park", "golf_course", "marina", "horse_riding", "ice_rink"}
NO_OFFICE = {"government", "ngo", "association", "political_party", "religion", "educational_institution", "diplomatic", "yes", "no"}
SHOP_KEEP = (*ADDR, "name", "name:en", "shop", "amenity", "leisure", "tourism", "craft", "office", "healthcare", "sport", "opening_hours", "phone", "contact:phone", "website", "contact:website")
NATURE = {"waterfall", "hot_spring", "geyser", "volcano", "arch", "rock", "stone", "gorge", "canyon", "glacier", "sinkhole"}
STARS = re.compile(r"dark[ -]?sky|star ?gaz", re.I)
# (30 Dec 2026) many parks of Europe and Japan are drawn as "protected areas" of another class or none: their own words say what they are
PARK = re.compile(r"national ?park|nationaal park|nasjonalpark|nationalpark|parc nati|parc nacional|parc naturel r|parque na[ct]|parque nacional|parco na[zt]|parco regionale|naturpark|国立公園|国定公園|þjóðgarð", re.I)
PATH_KM = 0.5            # a named path shorter than this is a shortcut in a park


def path_name(t):
    """A path people walk that is no route relation: most tracks between huts are drawn only so. Its name, or ''.
    A street's footway is not one: it must say it is a mountain path. Nothing is guessed: the line is the drawn one."""
    n, h = t.get("name", "").strip(), t.get("highway")
    if len(n) < 3 or t.get("access") in ("private", "no") or t.get("foot") in ("private", "no") or t.get("footway") in ("sidewalk", "crossing"):
        return ""
    wild = "sac_scale" in t or "trail_visibility" in t
    if h == "path" or (h in ("footway", "bridleway", "steps") and wild) or (h == "track" and (wild or t.get("foot") in ("yes", "designated"))):
        return n
    return ""


def km(pts):
    import math
    return sum(math.hypot((b[0] - a[0]) * 111.32 * math.cos(math.radians(a[1])), (b[1] - a[1]) * 110.57) for a, b in zip(pts, pts[1:]))


def join_paths(paths, taken):
    """Pieces of one name that touch are one track. `taken`: names of route relations and the ways in them, already there."""
    by = {}
    for wid, (name, ends, pts, t) in paths.items():
        if (name.lower(), wid) not in taken:
            by.setdefault(name, []).append((wid, ends, pts, t))
    for name, list_ in by.items():
        up = list(range(len(list_)))

        def top(i):
            while up[i] != i:
                up[i] = up[up[i]]
                i = up[i]
            return i
        at = {}
        for i, (_, ends, _, _) in enumerate(list_):
            for e in ends:
                if e in at:
                    up[top(i)] = top(at[e])
                else:
                    at[e] = i
        groups = {}
        for i, x in enumerate(list_):
            groups.setdefault(top(i), []).append(x)
        for g in groups.values():
            if sum(km(x[2]) for x in g) >= PATH_KM:
                yield name, sorted(g, key=lambda x: x[0])


def is_sight(t):
    """A thing one goes to look at, or to bathe in (sightKind in countryLoad.js). Lakes, gardens and reserves only when the world has written about them: every pond has a name."""
    known = "wikidata" in t or "tourism" in t
    n, g = t.get("natural"), t.get("garden:type", "")
    return (t.get("waterway") == "waterfall" or n in NATURE or "geological" in t
            or (n == "water" and t.get("water", "lake") in ("lake", "lagoon") and known)
            or t.get("leisure") in ("swimming_area", "bathing_place")
            or (t.get("leisure") in ("garden", "park") and (known or g) and (g in ("botanical", "arboretum") or t["leisure"] == "garden"))
            or t.get("boundary") == "national_park"
            or (t.get("boundary") == "protected_area" and (t.get("protect_class") == "2" or bool(PARK.search(t.get("name", "") + " " + t.get("protection_title", "")))))
            or (t.get("leisure") == "nature_reserve" and known)
            or t.get("man_made") == "observatory" or t.get("amenity") == "planetarium" or bool(STARS.search(t.get("name", "")) and ("tourism" in t or "boundary" in t or "leisure" in t))
            or (t.get("tourism") == "attraction" and ("attraction" not in t or "wikidata" in t))
            # (30 Dec 2026) Doubtful Sound, Tāne Mahuta, the Church of the Good Shepherd: what the world has written about
            or ("wikidata" in t and (n in ("bay", "strait", "tree") or (t.get("amenity") == "place_of_worship" and "tourism" in t))))


def is_shop(t):
    return (t.get("shop", "no") not in ("no", "vacant") or t.get("amenity") in SHOP_A or t.get("leisure") in SHOP_L or t.get("tourism") == "theme_park"
            or t.get("office", "no") not in NO_OFFICE or t.get("craft", "no") != "no" or t.get("healthcare", "no") != "no")


def parts_of(t, kind):
    """Which of the parts these tags belong to (the same questions as COUNTRY_PARTS)."""
    out = []
    named = "name" in t
    if named and kind == "relation" and t.get("route") in ("hiking", "foot", "walking"):
        out.append("walks")
    if named and kind == "relation" and t.get("route") == "mtb":
        out.append("rides")
    if named and t.get("tourism") in ("alpine_hut", "wilderness_hut", "camp_site", "caravan_site"):
        out.append("camps")
    if named and (t.get("natural") in ("waterfall", "cave_entrance", "beach") or (kind == "node" and t.get("natural") == "peak")
                  or t.get("climbing") == "crag" or any(s in t.get("sport", "") for s in SPORTS) or t.get("tourism") == "viewpoint"):
        out.append("nature")
    if t.get("amenity") in HELP_A or t.get("emergency") in HELP_E or t.get("shop") == "laundry" or (t.get("tourism") == "information" and t.get("information") in ("office", "visitor_centre")):
        out.append("help")
    if named and t.get("tourism") in ("hostel", "hotel", "motel", "guest_house"):
        out.append("sleep")
    if named and is_sight(t):
        out.append("sights")
    # a camp nobody has named: often a plain free place by a river. A single pitch inside a camp is another tag and does not come
    if not named and t.get("tourism") in ("camp_site", "caravan_site") and t.get("access") not in ("private", "no"):
        out.append("plain")
    if named and (t.get("amenity") in EAT or t.get("shop") == "bakery" or t.get("amenity") == "fast_food" or t.get("craft") in ("brewery", "distillery")):
        out.append("eat")
    # (0299) visitKind and handyKind in countryLoad.js: to visit, and handy on the way
    if named and (t.get("tourism") in ("museum", "zoo", "aquarium") or (t.get("tourism") == "gallery" and "wikidata" in t) or t.get("craft") == "winery" or t.get("shop") == "winery"
                  or t.get("leisure") in ("bird_hide", "wildlife_hide") or t.get("highway") == "trailhead"):
        out.append("visit")
    if t.get("amenity") == "pharmacy" or (t.get("tourism") == "picnic_site" and t.get("access") not in ("private", "no")) \
            or (t.get("tourism") == "information" and t.get("information") == "board" and (named or "board_type" in t)):
        out.append("handy")
    if named and not out and is_shop(t):        # what another part has taken is not here again
        out.append("shops")
    return out


def tags_of(o):
    return {x.k: x.v for x in o.tags}


def kept(t):
    return {k: t[k] for k in KEEP if k in t}


class Relations(osmium.SimpleHandler):
    """First walk: the relations that are asked for, and the ways they are made of."""
    def __init__(self):
        super().__init__()
        self.all, self.routes = {}, {}

    def relation(self, r):
        t = tags_of(r)
        ms = [(m.type, m.ref, m.role) for m in r.members]
        if t.get("type") in ("route", "superroute") and t.get("route") in ("hiking", "foot", "walking", "mtb"):
            self.routes[r.id] = ms
        p = parts_of(t, "relation")
        if p:
            self.all[r.id] = (p, kept(t), ms)


class Areas(osmium.SimpleHandler):
    """A park of many pieces is drawn as areas in an area: the ways of those pieces, or the park has no place on the map."""
    def __init__(self, want):
        super().__init__()
        self.want, self.out = want, {}

    def relation(self, r):
        if r.id in self.want:
            self.out[r.id] = [(m.type, m.ref, m.role) for m in r.members]


class Things(osmium.SimpleHandler):
    """Second walk: points, ways with their points, and the ways the relations asked for."""
    def __init__(self, ways):
        super().__init__()
        self.need, self.lines, self.out, self.paths = ways, {}, {}, {}

    def add(self, parts, el, tags=None):
        for p in parts:
            self.out.setdefault(p, []).append({**el, "tags": {k: tags[k] for k in (EAT_KEEP if p == "eat" else SHOP_KEEP) if k in tags}} if p in ("eat", "shops") and tags else el)

    def node(self, n):
        if len(n.tags) == 0:
            return
        t = tags_of(n)
        p = parts_of(t, "node")
        if p and n.location.valid():
            self.add(p, {"type": "node", "id": n.id, "lat": round(n.location.lat, 6), "lon": round(n.location.lon, 6), "tags": kept(t)}, t)

    def way(self, w):
        t = tags_of(w)
        p, way_name = parts_of(t, "way"), path_name(t)
        if not p and not way_name and w.id not in self.need:
            return
        pts = [(round(x.location.lon, 5), round(x.location.lat, 5)) for x in w.nodes if x.location.valid()]
        if not pts:
            return
        if w.id in self.need:
            self.lines[w.id] = pts
        if way_name and len(pts) > 1:
            # every node, not only the ends: a track may meet the next piece in its middle
            self.paths[w.id] = (way_name, [n.ref for n in w.nodes], pts, t)
        if p:
            self.add(p, {"type": "way", "id": w.id, "center": middle(pts), "tags": kept(t)}, t)


def middle(pts):
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return {"lat": round((min(ys) + max(ys)) / 2, 6), "lon": round((min(xs) + max(xs)) / 2, 6)}


def main(code, src, dst):
    code = code.lower()
    rel = Relations()
    rel.apply_file(src)
    need, below = set(), {}
    for rid, (_, _, ms) in rel.all.items():
        for ty, ref, _ in ms:
            if ty == "w":
                need.add(ref)
            elif ty == "r" and ref in rel.routes:       # a route made of routes: one step down, as the app reads it
                below[ref] = rel.routes[ref]
    inner = {ref for (p, _, ms) in rel.all.values() if "sights" in p for ty, ref, _ in ms if ty == "r" and ref not in rel.routes}
    if inner:
        areas = Areas(inner)
        areas.apply_file(src)
        below.update(areas.out)
    for ms in below.values():
        need.update(ref for ty, ref, _ in ms if ty == "w")
    th = Things(need)
    th.apply_file(src, locations=True)

    def geom(rid, ms):
        return {"type": "relation", "id": rid, "members": [
            {"type": "way", "ref": ref, "role": role, "geometry": [{"lat": y, "lon": x} for x, y in th.lines[ref]]} if ty == "w" else {"type": "relation", "ref": ref, "role": role}
            for ty, ref, role in ms if (ty == "w" and ref in th.lines) or (ty == "r" and ref in below)]}

    for rid, (p, t, ms) in rel.all.items():
        pts = [q for ty, ref, _ in ms if ty == "w" for q in th.lines.get(ref, [])]
        pts += [q for ty, r2, _ in ms if ty == "r" and r2 in below for t2, ref, _ in below[r2] if t2 == "w" for q in th.lines.get(ref, [])]
        if pts:
            th.add(p, {"type": "relation", "id": rid, "center": middle(pts), "tags": t})

    # the named paths that are in no route of that name, as elements of "walks": the first piece's number, all the pieces as its line
    taken = {(t.get("name", "").lower(), ref) for (p, t, ms) in rel.all.values() if "walks" in p or "rides" in p for ty, ref, _ in ms if ty == "w"}
    tracks = {}
    for name, g in join_paths(th.paths, taken):
        first, hard = g[0][0], next((x[3]["sac_scale"] for x in g if "sac_scale" in x[3]), "")
        tracks[first] = [x[0] for x in g]
        th.lines.update({x[0]: x[2] for x in g})
        th.add(["walks"], {"type": "way", "id": first, "center": middle([q for x in g for q in x[2]]),
                           "tags": {"name": name, "route": "hiking", **({"sac_scale": hard} if hard else {}), **({"name:en": g[0][3]["name:en"]} if "name:en" in g[0][3] else {})}})

    home = os.path.join(dst, code)
    os.makedirs(home, exist_ok=True)
    for f in os.listdir(home):
        os.remove(os.path.join(home, f))

    def write(name, elements):
        with open(os.path.join(home, name), "w", encoding="utf-8") as f:
            json.dump({"elements": elements}, f, ensure_ascii=False, separators=(",", ":"))

    index = {"country": code.upper(), "at": datetime.date.today().isoformat(), "source": "OpenStreetMap contributors, ODbL 1.0, through Geofabrik", "parts": {}}
    for part in ("walks", "rides", "camps", "nature", "help", "sleep", "sights", "plain", "eat", "visit", "handy", "shops"):
        els = sorted(th.out.get(part, []), key=lambda e: (e["type"], e["id"]))
        write(f"{part}.json", els)
        index["parts"][part] = {"n": len(els)}
        if part in ("walks", "rides"):
            ids = [(e["type"], e["id"]) for e in els]
            n = 0
            for i in range(0, len(ids), LINES_A_FILE):
                some, extra = ids[i:i + LINES_A_FILE], set()
                rels = [r for ty, r in some if ty == "relation"]
                for rid in rels:
                    extra.update(ref for ty, ref, _ in rel.all[rid][2] if ty == "r" and ref in below)
                pieces = [{**geom(w, [("w", x, "") for x in tracks[w]]), "type": "way"} for ty, w in some if ty == "way"]
                write(f"{part}-lines-{n}.json", [geom(r, rel.all[r][2]) for r in rels] + [geom(r, below[r]) for r in sorted(extra - set(rels))] + pieces)
                n += 1
            index["parts"][part]["lines"] = n
    with open(os.path.join(home, "index.json"), "w", encoding="utf-8") as f:
        json.dump(index, f, ensure_ascii=False, indent=1)
    print(code, {k: v["n"] for k, v in index["parts"].items()})


if __name__ == "__main__":
    main(*sys.argv[1:4])
