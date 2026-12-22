"""Place names ("City, State, Country") compared loosely, for location pickers.

Used by the Ashby and Greenhouse bots: a suggestion counts only when it is in the profile's
state / country ("Arizona, Atlantida, Honduras" is not "Arizona, United States")."""
import re
from difflib import SequenceMatcher

_US_STATES = {
    "al": "alabama", "ak": "alaska", "az": "arizona", "ar": "arkansas", "ca": "california",
    "co": "colorado", "ct": "connecticut", "de": "delaware", "fl": "florida", "ga": "georgia",
    "hi": "hawaii", "id": "idaho", "il": "illinois", "in": "indiana", "ia": "iowa", "ks": "kansas",
    "ky": "kentucky", "la": "louisiana", "me": "maine", "md": "maryland", "ma": "massachusetts",
    "mi": "michigan", "mn": "minnesota", "ms": "mississippi", "mo": "missouri", "mt": "montana",
    "ne": "nebraska", "nv": "nevada", "nh": "new hampshire", "nj": "new jersey",
    "nm": "new mexico", "ny": "new york", "nc": "north carolina", "nd": "north dakota",
    "oh": "ohio", "ok": "oklahoma", "or": "oregon", "pa": "pennsylvania", "ri": "rhode island",
    "sc": "south carolina", "sd": "south dakota", "tn": "tennessee", "tx": "texas", "ut": "utah",
    "vt": "vermont", "va": "virginia", "wa": "washington", "wv": "west virginia",
    "wi": "wisconsin", "wy": "wyoming", "dc": "district of columbia",
}
_COUNTRY_ALIASES = {
    "us": "united states", "usa": "united states", "u s": "united states", "u s a": "united states",
    "united states of america": "united states", "america": "united states",
    "united state": "united states", "uk": "united kingdom", "great britain": "united kingdom",
}


def _place_part(text):
    """One comma part of a place, compared loosely: no accents / case / dots, "TX" = "texas",
    "USA" = "united states"."""
    import unicodedata
    t = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode().lower()
    t = " ".join(re.split(r"[^a-z0-9]+", t)).strip()
    return _COUNTRY_ALIASES.get(t) or _US_STATES.get(t) or t


def _place_parts(text):
    return [q for q in (_place_part(p) for p in str(text).split(",")) if q]


def _same_part(a, b):
    return a == b or SequenceMatcher(None, a, b).ratio() >= 0.85


def place_score(option, wanted):
    """How well a suggestion ("Rancho Palos Verdes, California, United States") matches the
    wanted place (the profile's "City, State, Country", or "State, Country"). 0 = not this place.
    The first part (city, or the state when no city is given) must match, AND when the profile
    names a state / country the suggestion must be in it: "Arizona, Atlantida, Honduras" is not
    "Arizona, United States". The closest suggestion with no extra parts scores highest."""
    o, w = _place_parts(option), _place_parts(wanted)
    if not o or not w:
        return 0.0
    city = SequenceMatcher(None, o[0], w[0]).ratio()
    if city < 0.85 and not (len(w) == 1 and w[0] in o):
        return 0.0                       # another city ("Palos Hills" for "Rancho Palos Verdes")
    rest_o, rest_w = o[1:], w[1:]
    if not rest_w:
        return city + 0.5 - 0.1 * len(rest_o)
    hits = sum(any(_same_part(x, y) for y in rest_o) for x in rest_w)
    if rest_o and not hits:
        return 0.0                       # same name, other state / country
    w_country = next((x for x in rest_w if x in _COUNTRIES), None)
    o_country = next((y for y in rest_o if y in _COUNTRIES), None)
    if w_country and o_country and w_country != o_country:
        return 0.0                       # another country
    states = set(_US_STATES.values())
    w_state = next((x for x in rest_w if x in states), None)
    o_state = next((y for y in rest_o if y in states), None)
    if w_state and o_state and w_state != o_state:
        return 0.0                       # another US state ("Austin, Minnesota" for Texas)
    extra = sum(not any(_same_part(y, x) for x in rest_w) for y in rest_o)
    return city + hits / len(rest_w) - 0.1 * extra


_COUNTRIES = {"united states", "canada", "mexico", "united kingdom", "honduras", "guatemala",
              "el salvador", "nicaragua", "costa rica", "panama", "colombia", "venezuela",
              "brazil", "argentina", "chile", "peru", "ecuador", "bolivia", "philippines",
              "india", "australia", "new zealand", "ireland", "germany", "france", "spain",
              "italy", "netherlands", "portugal", "poland", "south africa", "nigeria"}


def conflict(option, wanted):
    """True when the option names another country or US state than the wanted place."""
    o, w = _place_parts(option), _place_parts(wanted)
    states = set(_US_STATES.values())
    for group in (_COUNTRIES, states):
        wx = next((x for x in w if x in group), None)
        ox = next((y for y in o if y in group), None)
        if wx and ox and wx != ox:
            return True
    return False


def profile_place(location, profile=None):
    """The profile's place split into its pieces: {city, county, state, country, zip}, from the
    "City, State, Country" line plus the profile's own City / County / State / Country / ZIP
    fields (a field fills what the line does not say)."""
    p = profile or {}
    info = {"city": "", "county": "", "state": "", "country": "", "zip": ""}
    states = set(_US_STATES.values())
    rest = []
    for part in _place_parts(location):
        if part in _COUNTRIES and not info["country"]:
            info["country"] = part
        elif part in states and not info["state"]:
            info["state"] = part
        elif re.fullmatch(r"\d{5}(-\d{4})?", part):
            info["zip"] = part
        elif part.endswith(" county") and not info["county"]:
            info["county"] = part
        else:
            rest.append(part)
    if rest:
        info["city"] = rest[0]
    for key, field in (("city", "city"), ("county", "county"), ("state", "state"),
                       ("country", "country"), ("zip", "zip_code")):
        if not info[key] and str(p.get(field) or "").strip():
            info[key] = _place_part(p[field])
    if info["state"] in states and not info["country"]:
        info["country"] = "united states"
    return info


def region_score(option, info):
    """A suggestion that is not a city but a region the profile lives in ("United States",
    "Arizona, United States", "Maricopa County, Arizona"): every part of it must be the
    profile's county / state / country. 0 = not the profile's region. Always below a city
    match (place_score >= 1), and the finer region scores higher (state over country)."""
    mine = {v for k, v in info.items() if k in ("county", "state", "country") and v}
    mine |= {v[:-7] for v in mine if v.endswith(" county")}       # "maricopa county" = "maricopa"
    parts = _place_parts(option)
    if not parts or not mine:
        return 0.0
    for part in parts:
        if not any(_same_part(part, m) for m in mine):
            return 0.0
    return 0.5 + 0.1 * len(parts) + (0.15 if not _same_part(parts[0], info.get("country", "")) else 0)


def title(part):
    """'united states' -> 'United States' (what to type)."""
    return " ".join(w if w in ("of",) else w.capitalize() for w in part.split())
