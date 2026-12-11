"""Stadium catalog for the F12 Stadiums list and the Assign Stadium dialog.

One StadiumEntry per stadium name discover_stadium_names() found: its
country group (stadium_countries.split_prefix), the title without the code,
the club it belongs to when that is unambiguous, and the normalized text the
search matches against. Ported from the FIFA Friends fork's stadium_catalog
(club rule and fuzzy matcher kept), on our own country table.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
from typing import Callable, Iterable

from .file_tools import STADIUM_ARCHIVE_SUFFIXES
from .stadium_countries import (
    OTHER_GROUP,
    PREFIX_PATTERN,
    country_name,
    english_country_name,
    flag_path,
    is_country,
    split_prefix,
)

# Fuzzy matching (FIFA Friends' values): a query word of 4+ characters also
# matches a token this similar, so "bonbonera" still finds La Bombonera.
_FUZZY_MIN_WORD = 4
_FUZZY_RATIO = 0.72
# A club-name tail shorter than this must equal the team name exactly.
_CLUB_TAIL_MIN_PARTIAL = 5


def normalize(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text or "")
    plain = "".join(char for char in decomposed if not unicodedata.combining(char)).casefold()
    return " ".join(re.sub(r"[^\w]+", " ", plain).replace("_", " ").split())


@dataclass(frozen=True)
class StadiumEntry:
    name: str        # real folder/archive name: what gets assigned
    group: str       # canonical FIFA code, raw unknown prefix, or OTHER_GROUP
    title: str       # name without the country prefix
    club: str        # "" unless exactly one team owns it
    team_id: str
    searchable: str  # normalized text the search matches


@dataclass(frozen=True)
class CountryChip:
    group: str | None  # None = All
    label: str
    flag: Path | None
    count: int


def _stadium_key(name: str) -> str:
    path = Path(name.strip())
    stem = path.stem if path.suffix.lower() in STADIUM_ARCHIVE_SUFFIXES else name.strip()
    return normalize(stem)


def _club_for(title: str, assigned: list[str], normalized_teams: list[tuple[str, str]]) -> str:
    parts = re.split(r"\s+-\s+", title)
    tail = normalize(parts[-1]) if len(parts) >= 2 else ""
    matches = [team_id for team_id, team in normalized_teams if tail and (
        team == tail or (len(tail) >= _CLUB_TAIL_MIN_PARTIAL and f" {tail} " in f" {team} ")
    )]
    agreed = [team_id for team_id in assigned if team_id in matches]
    candidates = list(dict.fromkeys(agreed or matches or assigned))
    return candidates[0] if len(candidates) == 1 else ""


def build_catalog(
    names: Iterable[str],
    assignments: dict[str, list[str]],
    team_names: dict[str, str],
    translate: Callable[[str], str],
) -> list[StadiumEntry]:
    owners: dict[str, list[str]] = {}
    for team_id, stadiums in (assignments or {}).items():
        if str(team_id) not in team_names:
            continue
        for stadium in stadiums:
            owners.setdefault(_stadium_key(stadium), []).append(str(team_id))
    normalized_teams = [(str(team_id), normalize(team)) for team_id, team in team_names.items()]

    entries: list[StadiumEntry] = []
    for name in names:
        if not name or name == "None":
            continue
        group, title = split_prefix(name)
        prefix = PREFIX_PATTERN.match(name.strip())
        written_code = prefix.group(1) if prefix else ""
        team_id = _club_for(title, list(dict.fromkeys(owners.get(_stadium_key(name), []))), normalized_teams)
        club = team_names.get(team_id, "") if team_id else ""
        searchable = normalize(" ".join((
            title, country_name(group, translate) if group else "", english_country_name(group),
            group, written_code, club,
        )))
        entries.append(StadiumEntry(name, group, title, club, team_id, searchable))

    labels = {group: normalize(country_name(group, translate)) for group in {e.group for e in entries}}
    entries.sort(key=lambda e: (e.group == OTHER_GROUP, labels[e.group], normalize(e.title), e.name))
    return entries


def _word_score(word: str, text: str, tokens: list[str]) -> float:
    if word in text:
        return 1.0
    if len(word) < _FUZZY_MIN_WORD:
        return 0.0
    best = max((SequenceMatcher(None, word, token).ratio() for token in tokens), default=0.0)
    return best if best >= _FUZZY_RATIO else 0.0


def filter_catalog(entries: list[StadiumEntry], query: str = "", group: str | None = None) -> list[StadiumEntry]:
    words = normalize(query).split()
    pool = [entry for entry in entries if group is None or entry.group == group]
    if not words:
        return pool
    scored = []
    for entry in pool:
        tokens = entry.searchable.split()
        scores = [_word_score(word, entry.searchable, tokens) for word in words]
        if all(scores):
            scored.append((sum(scores), entry))
    scored.sort(key=lambda pair: -pair[0])  # stable: ties keep catalog order
    return [entry for _score, entry in scored]


def row_flags(entries: list[StadiumEntry], resources_dir: Path) -> list[str]:
    """Flag file stem (ISO code, e.g. "ar", "gb-eng") per entry, "" when the
    entry has no country or its flag file is missing. One lookup per group."""
    stems: dict[str, str] = {}
    flags = []
    for entry in entries:
        if entry.group not in stems:
            path = flag_path(entry.group, resources_dir)
            stems[entry.group] = path.stem if path else ""
        flags.append(stems[entry.group])
    return flags


def country_chips(entries: list[StadiumEntry], translate: Callable[[str], str], resources_dir: Path) -> list[CountryChip]:
    counts: dict[str, int] = {}
    for entry in entries:
        counts[entry.group] = counts.get(entry.group, 0) + 1
    chips = [CountryChip(None, translate("overlay.stadiums.all"), None, len(entries))]
    # Right after All: Other (no prefix), then prefixes that are no country
    # (GENERIC, WC26, ...), then the countries — all by name.
    groups = sorted(counts, key=lambda g: (g != OTHER_GROUP, is_country(g), normalize(country_name(g, translate))))
    chips.extend(CountryChip(g, country_name(g, translate), flag_path(g, resources_dir), counts[g]) for g in groups)
    return chips


def row_label(entry: StadiumEntry) -> str:
    return f"{entry.title} · {entry.club}" if entry.club else entry.title


def catalog_cache_key(stadium_root: Path, language: str, teams_loaded: bool) -> tuple:
    try:
        mtime = Path(stadium_root).stat().st_mtime_ns
    except OSError:
        mtime = None
    return (mtime, str(stadium_root), language, bool(teams_loaded))


def assignments_from_ini(settings_ini) -> dict[str, list[str]]:
    """[stadium] team id -> assigned stadium names (both value formats)."""
    if settings_ini is None:
        return {}
    from .stadium_runtime import StadiumRuntime

    result: dict[str, list[str]] = {}
    try:
        items = settings_ini.items("stadium")
    except Exception:
        return {}
    for team_id, raw_value in items:
        names = [name for name, _police, _pitch, _net in StadiumRuntime._parse_stadium_entries(raw_value or "")]
        if names:
            result[str(team_id).strip()] = names
    return result
