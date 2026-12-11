"""Country groups for stadium pack names ("ARG - La Bombonera").

Community stadium packs start their folder/archive name with a country code
and " - ". Most use FIFA's trigramme, some an older or Olympic spelling
(SPA, HOL, SWI, BRN, ...). split_prefix() maps a name to its group: the
canonical FIFA code for a known country (aliases merged), the raw prefix for
anything else (e.g. WC26, GENERIC: shown as text, no flag), or OTHER_GROUP
when the name has no prefix at all. Country names live in the locale files
as "country.<CODE>"; flags in resources/rmlui/flags/<iso>.png.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Callable

from .locales_data import LOCALE_CATALOGS

OTHER_GROUP = ""

# FIFA trigramme -> ISO 3166 code of its flag file (flagcdn naming: the home
# nations are gb-eng/gb-sct/gb-wls/gb-nir, Kosovo xk). FIFA's 211 members.
FIFA_FLAGS: dict[str, str] = {
    "AFG": "af", "AIA": "ai", "ALB": "al", "ALG": "dz", "AND": "ad", "ANG": "ao",

    "ARG": "ar", "ARM": "am", "ARU": "aw", "ASA": "as", "ATG": "ag", "AUS": "au",

    "AUT": "at", "AZE": "az", "BAH": "bs", "BAN": "bd", "BDI": "bi", "BEL": "be",

    "BEN": "bj", "BER": "bm", "BFA": "bf", "BHR": "bh", "BHU": "bt", "BIH": "ba",

    "BLR": "by", "BLZ": "bz", "BOL": "bo", "BOT": "bw", "BRA": "br", "BRB": "bb",

    "BRU": "bn", "BUL": "bg", "CAM": "kh", "CAN": "ca", "CAY": "ky", "CGO": "cg",

    "CHA": "td", "CHI": "cl", "CHN": "cn", "CIV": "ci", "CMR": "cm", "COD": "cd",

    "COK": "ck", "COL": "co", "COM": "km", "CPV": "cv", "CRC": "cr", "CRO": "hr",

    "CTA": "cf", "CUB": "cu", "CUW": "cw", "CYP": "cy", "CZE": "cz", "DEN": "dk",

    "DJI": "dj", "DMA": "dm", "DOM": "do", "ECU": "ec", "EGY": "eg", "ENG": "gb-eng",

    "EQG": "gq", "ERI": "er", "ESP": "es", "EST": "ee", "ETH": "et", "FIJ": "fj",

    "FIN": "fi", "FRA": "fr", "FRO": "fo", "GAB": "ga", "GAM": "gm", "GEO": "ge",

    "GER": "de", "GHA": "gh", "GIB": "gi", "GNB": "gw", "GRE": "gr", "GRN": "gd",

    "GUA": "gt", "GUI": "gn", "GUM": "gu", "GUY": "gy", "HAI": "ht", "HKG": "hk",

    "HON": "hn", "HUN": "hu", "IDN": "id", "IND": "in", "IRL": "ie", "IRN": "ir",

    "IRQ": "iq", "ISL": "is", "ISR": "il", "ITA": "it", "JAM": "jm", "JOR": "jo",

    "JPN": "jp", "KAZ": "kz", "KEN": "ke", "KGZ": "kg", "KOR": "kr", "KOS": "xk",

    "KSA": "sa", "KUW": "kw", "LAO": "la", "LBN": "lb", "LBR": "lr", "LBY": "ly",

    "LCA": "lc", "LES": "ls", "LIE": "li", "LTU": "lt", "LUX": "lu", "LVA": "lv",

    "MAC": "mo", "MAD": "mg", "MAR": "ma", "MAS": "my", "MDA": "md", "MDV": "mv",

    "MEX": "mx", "MGL": "mn", "MKD": "mk", "MLI": "ml", "MLT": "mt", "MNE": "me",

    "MOZ": "mz", "MRI": "mu", "MSR": "ms", "MTN": "mr", "MWI": "mw", "MYA": "mm",

    "NAM": "na", "NCA": "ni", "NCL": "nc", "NED": "nl", "NEP": "np", "NGA": "ng",

    "NIG": "ne", "NIR": "gb-nir", "NOR": "no", "NZL": "nz", "OMA": "om", "PAK": "pk",

    "PAN": "pa", "PAR": "py", "PER": "pe", "PHI": "ph", "PLE": "ps", "PNG": "pg",

    "POL": "pl", "POR": "pt", "PRK": "kp", "PUR": "pr", "QAT": "qa", "ROU": "ro",

    "RSA": "za", "RUS": "ru", "RWA": "rw", "SAM": "ws", "SCO": "gb-sct", "SDN": "sd",

    "SEN": "sn", "SEY": "sc", "SIN": "sg", "SKN": "kn", "SLE": "sl", "SLV": "sv",

    "SMR": "sm", "SOL": "sb", "SOM": "so", "SRB": "rs", "SRI": "lk", "SSD": "ss",

    "STP": "st", "SUI": "ch", "SUR": "sr", "SVK": "sk", "SVN": "si", "SWE": "se",

    "SWZ": "sz", "SYR": "sy", "TAH": "pf", "TAN": "tz", "TCA": "tc", "TGA": "to",

    "THA": "th", "TJK": "tj", "TKM": "tm", "TLS": "tl", "TOG": "tg", "TPE": "tw",

    "TRI": "tt", "TUN": "tn", "TUR": "tr", "UAE": "ae", "UGA": "ug", "UKR": "ua",

    "URU": "uy", "USA": "us", "UZB": "uz", "VAN": "vu", "VEN": "ve", "VGB": "vg",

    "VIE": "vn", "VIN": "vc", "VIR": "vi", "WAL": "gb-wls", "YEM": "ye", "ZAM": "zm",

    "ZIM": "zw",
}

# Spellings found in packs -> canonical FIFA code. Each one was checked
# against the stadium actually shipped under it (NIG is Niger, not Nigeria:
# "NIG - Stade General Seyni Kountche" is in Niamey).
ALIASES: dict[str, str] = {
    "SPA": "ESP", "HOL": "NED", "SWI": "SUI", "ICE": "ISL", "SER": "SRB", "MOR": "MAR",
    "ZMB": "ZAM", "RDC": "COD", "CST": "TLS", "JAP": "JPN", "NEW": "NZL", "REP": "IRL",
    "COS": "CRC", "BIE": "BLR", "PTR": "PUR", "QATAR": "QAT", "ROM": "ROU", "LIT": "LTU",
    "SLO": "SVN", "TTO": "TRI", "GND": "GRN",
    # Olympic (IOC) codes where FIFA's differ.
    "BRN": "BHR", "BAR": "BRB", "ESA": "SLV", "LAT": "LVA", "SAU": "KSA",
}

PREFIX_PATTERN = re.compile(r"^([A-Za-z0-9]{2,7}) ?- (.+)$")


def split_prefix(name: str) -> tuple[str, str]:
    """(group, title) for a stadium folder/archive name."""
    name = (name or "").strip()
    match = PREFIX_PATTERN.match(name)
    if not match:
        return OTHER_GROUP, name
    prefix = match.group(1).upper()
    return ALIASES.get(prefix, prefix), match.group(2).strip()


def is_country(group: str) -> bool:
    return group in FIFA_FLAGS


def country_name(group: str, translate: Callable[[str], str]) -> str:
    if group == OTHER_GROUP:
        return translate("overlay.stadiums.other")
    if is_country(group):
        return translate(f"country.{group}")
    return group


def flag_path(group: str, resources_dir: Path) -> Path | None:
    """resources/rmlui/flags/<iso>.png for a country group, None otherwise."""
    iso = FIFA_FLAGS.get(group)
    if not iso:
        return None
    path = Path(resources_dir) / "rmlui" / "flags" / f"{iso}.png"
    return path if path.is_file() else None


def english_country_name(group: str) -> str:
    if not is_country(group):
        return ""
    return LOCALE_CATALOGS.get("en", {}).get(f"country.{group}", "")
