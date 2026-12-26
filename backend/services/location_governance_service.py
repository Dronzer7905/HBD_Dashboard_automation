"""
Shared Location Governance, NA-Shield & Clean URL Slug Service
================================================================
Single authoritative helper module reused across:
  - build_authoritative_location_master.py
  - scrub_na_and_fix_locations.py
  - prepare_local_readiness.py
  - two_way_sync.py & sync_approved_batch.py
  - location_audit_routes.py
"""

import re
import unicodedata
from typing import Any, Dict, Optional, Set, Tuple

PLACEHOLDER_TOKENS = frozenset({
    "",
    "na",
    "n/a",
    "n.a",
    "n.a.",
    "null",
    "none",
    "nan",
    "nat",
    "nil",
    "-",
    "--",
    "---",
    "unknown",
    "not available",
    "not applicable",
    "undefined",
    "[]",
    "{}",
    "city",
    "state",
    "area",
})

PINCODE_PLACEHOLDER_TOKENS = PLACEHOLDER_TOKENS | {"0", "00", "000", "0000", "00000", "000000"}

PINCODE_RE = re.compile(r"\b([1-9][0-9]{5})\b")
RANDOM_HEX_SLUG_RE = re.compile(r"-[0-9a-f]{6}$", re.IGNORECASE)
POST_OFFICE_SUFFIX_RE = re.compile(r"\s+(?:[SBH]\.?O\.?|G\.?P\.?O\.?)$", re.IGNORECASE)

# Canonical 36 Indian States & Union Territories -> CHA public.states alignment
# Covers legacy names, abbreviations, typo variants, and merged UT Dadra & Nagar Haveli + Daman & Diu
CANONICAL_STATE_DATA = [
    ("Andhra Pradesh", "AP", 1, False, ["andhra pradesh", "ap", "andhrapradesh", "seemandhra"]),
    ("Arunachal Pradesh", "AR", 2, False, ["arunachal pradesh", "ar"]),
    ("Assam", "AS", 3, False, ["assam", "as", "asam"]),
    ("Bihar", "BR", 4, False, ["bihar", "br"]),
    ("Chhattisgarh", "CG", 5, False, ["chhattisgarh", "chattisgarh", "cg", "ct"]),
    ("Goa", "GA", 6, False, ["goa", "ga"]),
    ("Gujarat", "GJ", 7, False, ["gujarat", "gujrat", "gj"]),
    ("Haryana", "HR", 8, False, ["haryana", "hr"]),
    ("Himachal Pradesh", "HP", 9, False, ["himachal pradesh", "hp", "himachal"]),
    ("Jammu and Kashmir", "JK", 10, True, ["jammu and kashmir", "jammu & kashmir", "j&k", "jk", "jammu kashmir"]),
    ("Jharkhand", "JH", 11, False, ["jharkhand", "jh", "js"]),
    ("Karnataka", "KA", 12, False, ["karnataka", "ka", "karnatka"]),
    ("Kerala", "KL", 13, False, ["kerala", "kl"]),
    ("Madhya Pradesh", "MP", 14, False, ["madhya pradesh", "mp"]),
    ("Maharashtra", "MH", 15, False, ["maharashtra", "mh", "maharastra"]),
    ("Manipur", "MN", 16, False, ["manipur", "mn"]),
    ("Meghalaya", "ML", 17, False, ["meghalaya", "ml"]),
    ("Mizoram", "MZ", 18, False, ["mizoram", "mz"]),
    ("Nagaland", "NL", 19, False, ["nagaland", "nl"]),
    ("Odisha", "OD", 20, False, ["odisha", "orissa", "od", "or"]),
    ("Punjab", "PB", 21, False, ["punjab", "pb"]),
    ("Rajasthan", "RJ", 22, False, ["rajasthan", "raj", "rj"]),
    ("Sikkim", "SK", 23, False, ["sikkim", "sk"]),
    ("Tamil Nadu", "TN", 24, False, ["tamil nadu", "tamilnadu", "tn"]),
    ("Tripura", "TR", 25, False, ["tripura", "tr"]),
    ("Uttarakhand", "UK", 26, False, ["uttarakhand", "uttaranchal", "uk", "ua"]),
    ("Uttar Pradesh", "UP", 27, False, ["uttar pradesh", "up"]),
    ("West Bengal", "WB", 28, False, ["west bengal", "wb", "westbengal"]),
    ("Andaman and Nicobar Islands", "AN", 29, True, ["andaman and nicobar islands", "andaman & nicobar islands", "andaman & nicobar", "andaman and nicobar", "a&n islands", "an"]),
    ("Chandigarh", "CH", 30, True, ["chandigarh", "ch"]),
    ("Dadra and Nagar Haveli", "DN", 31, True, ["dadra and nagar haveli", "dadra & nagar haveli", "dn", "dnh"]),
    ("Daman and Diu", "DD", 32, True, ["daman and diu", "daman & diu", "dd"]),
    ("Dadra and Nagar Haveli and Daman and Diu", "DD", 31, True, ["the dadra and nagar haveli and daman and diu", "dadra and nagar haveli and daman and diu", "dadra & nagar haveli and daman & diu", "dnhdd"]),
    ("Delhi", "DL", 33, True, ["delhi", "new delhi", "nct of delhi", "delhi ncr", "dl"]),
    ("Lakshadweep", "LD", 34, True, ["lakshadweep", "ld"]),
    ("Puducherry", "PY", 35, True, ["puducherry", "pondicherry", "py", "pondy"]),
    ("Ladakh", "LA", 36, True, ["ladakh", "la", "leh ladakh"]),
    ("Telangana", "TS", 37, False, ["telangana", "ts", "tg"]),
]

STATE_ALIAS_LOOKUP: Dict[str, Tuple[str, str, int, bool]] = {}
for canon, code, cha_id, is_ut, aliases in CANONICAL_STATE_DATA:
    for a in aliases:
        STATE_ALIAS_LOOKUP[a.lower().strip()] = (canon, code, cha_id, is_ut)

# High-confidence City spelling/renaming standardization map -> (state_name_lower or None, canonical_city)
CANONICAL_CITY_SYNONYMS: Dict[str, str] = {
    "bengaluru": "Bengaluru",
    "bangalore": "Bengaluru",
    "banglore": "Bengaluru",
    "gurugram": "Gurugram",
    "gurgaon": "Gurugram",
    "mumbai": "Mumbai",
    "bombay": "Mumbai",
    "kolkata": "Kolkata",
    "kolkatta": "Kolkata",
    "calcutta": "Kolkata",
    "chennai": "Chennai",
    "madras": "Chennai",
    "pune": "Pune",
    "poona": "Pune",
    "pmc": "Pune",
    "prayagraj": "Prayagraj",
    "allahabad": "Prayagraj",
    "varanasi": "Varanasi",
    "banaras": "Varanasi",
    "vadodara": "Vadodara",
    "baroda": "Vadodara",
    "visakhapatnam": "Visakhapatnam",
    "vishakhapatnam": "Visakhapatnam",
    "vizag": "Visakhapatnam",
    "waltair": "Visakhapatnam",
    "kozhikode": "Kozhikode",
    "calicut": "Kozhikode",
    "thiruvananthapuram": "Thiruvananthapuram",
    "trivandrum": "Thiruvananthapuram",
    "kochi": "Kochi",
    "cochin": "Kochi",
    "kalaburagi": "Kalaburagi",
    "gulbarga": "Kalaburagi",
    "belagavi": "Belagavi",
    "belgaum": "Belagavi",
    "mangaluru": "Mangaluru",
    "mangalore": "Mangaluru",
    "mysuru": "Mysuru",
    "mysore": "Mysuru",
    "hubballi": "Hubballi",
    "hubli": "Hubballi",
    "hubli-dharwad": "Hubballi",
    "shivamogga": "Shivamogga",
    "shimoga": "Shivamogga",
    "ballari": "Ballari",
    "bellary": "Ballari",
    "tumakuru": "Tumakuru",
    "tumkur": "Tumakuru",
    "thanjavur": "Thanjavur",
    "tanjore": "Thanjavur",
    "vijayawada": "Vijayawada",
    "vijaywada": "Vijayawada",
    "bhubaneswar": "Bhubaneswar",
    "bhubaneshwar": "Bhubaneswar",
    "nashik": "Nashik",
    "nasik": "Nashik",
    "chhatrapati sambhajinagar": "Aurangabad",
    "dharashiv": "Osmanabad",
    "ayodhya": "Ayodhya",
    "faizabad": "Ayodhya",
    "narmadapuram": "Narmadapuram",
    "hoshangabad": "Narmadapuram",
    "mirabhyandar": "Mira Bhayandar",
    "bhayandar": "Mira Bhayandar",
    "sas nagar": "Mohali",
    "sahibzada ajit singh nagar": "Mohali",
    "shahjahanpur": "Shahjahanpur",
    "shahjanpur": "Shahjahanpur",
    "firozpur": "Firozpur",
    "ferozepore": "Firozpur",
    "sagar": "Sagar",
    "saugor": "Sagar",
    "dhule": "Dhule",
    "dhulia": "Dhule",
    "bhusawal": "Bhusawal",
    "bhusaval": "Bhusawal",
    "poonamallee": "Poonamallee",
    "poonamalle": "Poonamallee",
    "puducherry": "Puducherry",
    "pondicherry": "Puducherry",
    "greater noida": "Greater Noida",
}

# CHA city name equivalences where CHA stores the older/historic name
CHA_CITY_LOOKUP_EQUIV: Dict[str, Tuple[str, ...]] = {
    "bengaluru": ("bangalore", "bengaluru"),
    "bangalore": ("bangalore", "bengaluru"),
    "gurugram": ("gurugram", "gurgaon"),
    "gurgaon": ("gurgaon", "gurugram"),
    "prayagraj": ("prayagraj", "allahabad"),
    "kalaburagi": ("kalaburagi", "gulbarga"),
    "belagavi": ("belagavi", "belgaum"),
    "mangaluru": ("mangalore", "mangaluru"),
    "mangalore": ("mangalore", "mangaluru"),
    "mysuru": ("mysore", "mysuru"),
    "thanjavur": ("thanjavur", "tanjore"),
    "kozhikode": ("kozhikode", "calicut"),
    "thiruvananthapuram": ("thiruvananthapuram", "trivandrum"),
    "visakhapatnam": ("visakhapatnam", "vizag", "vishakhapatnam"),
    "puducherry": ("puducherry", "pondicherry"),
    "mira bhayandar": ("mira bhayandar", "mira-bhayandar", "bhayandar"),
    "sagar": ("sagar", "saugor"),
    "firozpur": ("firozpur", "ferozepore"),
    "dhule": ("dhule", "dhulia"),
    "bhusawal": ("bhusawal", "bhusaval"),
}


def is_placeholder(val: Any) -> bool:
    """Return True if value is None or any placeholder sentinel ('NA', 'N/A', 'Unknown', etc.)."""
    if val is None:
        return True
    s = re.sub(r"[\r\n\t]+", " ", str(val)).strip().lower()
    return s in PLACEHOLDER_TOKENS


def clean_location_token(val: Any, max_len: int = 255) -> Optional[str]:
    """Strip control whitespace & reject placeholders; never emit 'NA'/'None'/newline corruption."""
    if val is None:
        return None
    s = unicodedata.normalize("NFKC", str(val))
    s = re.sub(r"[\r\n\t]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    if s.lower() in PLACEHOLDER_TOKENS:
        return None
    return s[:max_len] or None


def clean_pincode(val: Any) -> Optional[str]:
    """Return valid 6-digit Indian postal PIN starting with 1-9, handling float strings like '313001.0'."""
    if val is None:
        return None
    s = str(val).strip()
    if s.endswith(".0") and s[:-2].isdigit():
        s = s[:-2]
    if s.lower() in PINCODE_PLACEHOLDER_TOKENS:
        return None
    m = PINCODE_RE.search(s) if len(s) <= 20 else None
    if m and re.fullmatch(r"[1-9][0-9]{5}", s):
        return s
    return None


def extract_pincode_from_address(address: Any) -> Optional[str]:
    """Extract the last valid 6-digit Indian postal PIN from an address string."""
    cleaned = clean_location_token(address, max_len=500)
    if not cleaned:
        return None
    matches = PINCODE_RE.findall(cleaned)
    return matches[-1] if matches else None


def clean_post_office_area(office_name: Any) -> Optional[str]:
    """Strip India Post office suffixes (S.O, B.O, H.O, G.P.O) for clean locality comparison."""
    tok = clean_location_token(office_name)
    if not tok:
        return None
    stripped = POST_OFFICE_SUFFIX_RE.sub("", tok).strip(" ,.-")
    return stripped or tok


def normalize_state(val: Any) -> Optional[Tuple[str, str, int, bool]]:
    """Map raw state/code/variant -> (canonical_state, state_code, cha_state_id, is_ut)."""
    tok = clean_location_token(val, max_len=120)
    if not tok:
        return None
    key = tok.lower().replace("&", " and ")
    key_collapsed = re.sub(r"\s+", " ", key)
    if tok.lower() in STATE_ALIAS_LOOKUP:
        return STATE_ALIAS_LOOKUP[tok.lower()]
    if key_collapsed in STATE_ALIAS_LOOKUP:
        return STATE_ALIAS_LOOKUP[key_collapsed]
    return None


def strip_state_suffix(city_name: str, state_name: Optional[str] = None) -> str:
    """Clean CHA city names polluted with trailing state name (e.g. 'Kota Rajasthan' -> 'Kota')."""
    s = clean_location_token(city_name, max_len=200) or ""
    if not s:
        return ""
    # Strip known state names appended with space or hyphen
    candidates = []
    if state_name:
        candidates.append(state_name)
    for canon, _, _, _, aliases in CANONICAL_STATE_DATA:
        candidates.append(canon)
        for a in aliases:
            if len(a) >= 4:
                candidates.append(a)
    s_lower = s.lower()
    for st in sorted(set(candidates), key=len, reverse=True):
        st_l = st.lower().strip()
        if len(s_lower) > len(st_l) + 2 and (s_lower.endswith(" " + st_l) or s_lower.endswith("-" + st_l)):
            trimmed = s[: len(s) - len(st_l) - 1].strip(" -,\t\r\n")
            if len(trimmed) >= 3:
                return trimmed
    return s


def slugify_segment(text: Any, max_len: int = 120) -> str:
    """Convert any text to a clean lowercase hyphenated URL slug segment, rejecting placeholders."""
    tok = clean_location_token(text, max_len=max_len * 2)
    if not tok:
        return ""
    val = tok.replace("&", " and ")
    val = re.sub(r"[^a-zA-Z0-9\s-]", "", val).strip().lower()
    slug = re.sub(r"[-\s]+", "-", val).strip("-")[:max_len]
    if slug in {"na", "nan", "null", "none", "undefined", "unknown", "nil", "n-a"}:
        return ""
    return slug


def build_clean_listing_slug(
    title: str,
    area: Optional[str],
    city: Optional[str],
    state: Optional[str],
    used_slugs: Set[str],
) -> str:
    """
    Build a deterministic, clean human-readable CHA `item_slug` matching organic CHA slugs:
      1. `{title}` if globally unique
      2. `{title}-{area}` (unless area is already inside title)
      3. `{title}-{city}` or `{title}-{area}-{city}` (without duplicate city/state words!)
      4. Numeric suffix `-2`, `-3`, ... ONLY on exact collision — NEVER random hex suffixes.
    """
    base = slugify_segment(title, max_len=140) or "store"
    area_s = slugify_segment(area, max_len=60)
    clean_city = strip_state_suffix(city or "", state)
    city_s = slugify_segment(clean_city, max_len=60)

    def _dedup_append(prefix: str, part: str) -> Optional[str]:
        if not part:
            return None
        # Avoid repeating the same city/area token already at the end or inside prefix
        p_tokens = set(prefix.split("-"))
        part_tokens = set(part.split("-"))
        if part == prefix or part in prefix.split("-")[-len(part.split("-")):] or part_tokens <= p_tokens:
            return None
        return f"{prefix}-{part}"[:220]

    candidates = [base]
    c_area = _dedup_append(base, area_s)
    if c_area:
        candidates.append(c_area)
    c_city = _dedup_append(base, city_s)
    if c_city and c_city not in candidates:
        candidates.append(c_city)
    if c_area:
        c_area_city = _dedup_append(c_area, city_s)
        if c_area_city and c_area_city not in candidates:
            candidates.append(c_area_city)

    for cand in candidates:
        if cand not in used_slugs:
            used_slugs.add(cand)
            return cand

    anchor = c_area or c_city or base
    idx = 2
    while True:
        cand = f"{anchor[:210]}-{idx}"
        if cand not in used_slugs:
            used_slugs.add(cand)
            return cand
        idx += 1
