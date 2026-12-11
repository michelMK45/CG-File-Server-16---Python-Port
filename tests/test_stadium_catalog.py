from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from pathlib import Path

from server16_py.stadium_catalog import (
    CountryChip,
    assignments_from_ini,
    build_catalog,
    catalog_cache_key,
    country_chips,
    filter_catalog,
    normalize,
    row_label,
)
from server16_py.ini_file import SessionIniFile

REPO = Path(__file__).resolve().parents[1]
RESOURCES = REPO / "resources"


def _tr(language: str):
    catalog = json.loads((REPO / "server16_py" / "locales" / f"{language}.json").read_text(encoding="utf-8"))
    return lambda key: catalog.get(key, key)


EN = _tr("en")
ES = _tr("es")


def _by_name(entries):
    return {entry.name: entry for entry in entries}


class EntryTests(unittest.TestCase):
    def test_normalize_drops_accents_case_and_punctuation(self) -> None:
        self.assertEqual(normalize("  Estádio  Olímpico-Nilton!Santos "), "estadio olimpico nilton santos")

    def test_searchable_has_title_both_country_names_code_and_club(self) -> None:
        entries = build_catalog(["ARG - La Bombonera - Boca Juniors"], {}, {"1": "Boca Juniors"}, EN)
        text = entries[0].searchable
        for part in ("la bombonera", "argentina", "arg", "boca juniors"):
            self.assertIn(part, text)
        brazil = build_catalog(["BRA - Maracana"], {}, {}, ES)[0].searchable
        self.assertIn("brasil", brazil)
        self.assertIn("brazil", brazil)

    def test_alias_prefix_is_searchable_by_its_written_code_too(self) -> None:
        entry = build_catalog(["SPA - Camp Nou"], {}, {}, EN)[0]
        self.assertEqual(entry.group, "ESP")
        self.assertIn("spa", entry.searchable.split())
        self.assertIn("esp", entry.searchable.split())

    def test_title_and_row_label(self) -> None:
        entry = build_catalog(["ARG - La Bombonera - Boca Juniors"], {}, {"1": "Boca Juniors"}, EN)[0]
        self.assertEqual(entry.title, "La Bombonera - Boca Juniors")
        self.assertEqual(row_label(entry), "La Bombonera - Boca Juniors · Boca Juniors")
        plain = build_catalog(["ARG - Monumental"], {}, {}, EN)[0]
        self.assertEqual(row_label(plain), "Monumental")


class ClubTests(unittest.TestCase):
    def test_club_from_name_tail_unique_match(self) -> None:
        entry = build_catalog(["ARG - La Bombonera - Boca Juniors"], {}, {"1": "Boca Juniors", "2": "River Plate"}, EN)[0]
        self.assertEqual((entry.club, entry.team_id), ("Boca Juniors", "1"))

    def test_club_from_assignment(self) -> None:
        entry = build_catalog(["ENG - Anfield"], {"7": ["ENG - Anfield"]}, {"7": "Liverpool"}, EN)[0]
        self.assertEqual((entry.club, entry.team_id), ("Liverpool", "7"))

    def test_assignment_matches_archive_names_without_extension(self) -> None:
        entry = build_catalog(["ENG - Anfield"], {"7": ["ENG - Anfield.rar"]}, {"7": "Liverpool"}, EN)[0]
        self.assertEqual(entry.club, "Liverpool")

    def test_assignment_to_a_team_missing_from_the_db_is_ignored(self) -> None:
        entry = build_catalog(["ENG - Anfield"], {"999": ["ENG - Anfield"]}, {"7": "Liverpool"}, EN)[0]
        self.assertEqual(entry.club, "")

    def test_two_assigned_teams_is_ambiguous(self) -> None:
        entry = build_catalog(["ITA - San Siro"], {"1": ["ITA - San Siro"], "2": ["ITA - San Siro"]},
                              {"1": "Milan", "2": "Inter"}, EN)[0]
        self.assertEqual(entry.club, "")

    def test_assignment_and_tail_agree_beats_other_tail_matches(self) -> None:
        entry = build_catalog(["URU - Gran Parque Central - Nacional"], {"5": ["URU - Gran Parque Central - Nacional"]},
                              {"5": "Nacional", "6": "Nacional"}, EN)[0]
        self.assertEqual((entry.club, entry.team_id), ("Nacional", "5"))

    def test_ambiguous_club_is_empty(self) -> None:
        entry = build_catalog(["URU - Gran Parque Central - Nacional"], {}, {"5": "Nacional", "6": "Nacional"}, EN)[0]
        self.assertEqual(entry.club, "")

    def test_short_tail_needs_an_exact_name(self) -> None:
        entry = build_catalog(["ESP - Estadio - Real"], {}, {"1": "Real Madrid"}, EN)[0]
        self.assertEqual(entry.club, "")

    def test_long_tail_matches_inside_a_team_name(self) -> None:
        entry = build_catalog(["ARG - Cancha - River Plate"], {}, {"1": "CA River Plate"}, EN)[0]
        self.assertEqual(entry.club, "CA River Plate")

    def test_no_teams_loaded_gives_no_club(self) -> None:
        entry = build_catalog(["ENG - Anfield"], {"7": ["ENG - Anfield"]}, {}, EN)[0]
        self.assertEqual(entry.club, "")


class SearchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.entries = build_catalog(
            ["ARG - La Bombonera - Boca Juniors", "ARG - Monumental", "BRA - Maracana", "ENG - Anfield", "Wembley"],
            {}, {"1": "Boca Juniors"}, EN,
        )

    def test_fuzzy_search(self) -> None:
        for query in ("bombonera", "BOMBONERA", "bonbonera", "bombonéra"):
            with self.subTest(query=query):
                result = filter_catalog(self.entries, query)
                self.assertTrue(result)
                self.assertEqual(result[0].name, "ARG - La Bombonera - Boca Juniors")
        self.assertEqual(filter_catalog(self.entries, "zzzz"), [])

    def test_search_by_country_and_club(self) -> None:
        self.assertEqual({e.name for e in filter_catalog(self.entries, "argentina")},
                         {"ARG - La Bombonera - Boca Juniors", "ARG - Monumental"})
        self.assertEqual([e.name for e in filter_catalog(self.entries, "boca")], ["ARG - La Bombonera - Boca Juniors"])

    def test_multi_word_query_requires_every_word(self) -> None:
        self.assertEqual(filter_catalog(self.entries, "boca anfield"), [])

    def test_blank_query_keeps_catalog_order(self) -> None:
        self.assertEqual(filter_catalog(self.entries, "   "), self.entries)

    def test_group_filter(self) -> None:
        self.assertEqual({e.group for e in filter_catalog(self.entries, group="ARG")}, {"ARG"})
        self.assertEqual(filter_catalog(self.entries, group=None), self.entries)
        self.assertEqual([e.name for e in filter_catalog(self.entries, group="")], ["Wembley"])

    def test_query_and_group_combine(self) -> None:
        self.assertEqual(filter_catalog(self.entries, "maracana", group="ARG"), [])


class OrderAndChipTests(unittest.TestCase):
    def test_sort_country_then_title(self) -> None:
        names = ["WC26 - Atlanta", "BRA - Maracana", "Anfield", "ARG - Monumental", "ARG - Bombonera"]
        entries = build_catalog(names, {}, {}, EN)
        self.assertEqual([e.name for e in entries],
                         ["ARG - Bombonera", "ARG - Monumental", "BRA - Maracana", "WC26 - Atlanta", "Anfield"])

    def test_sort_follows_the_ui_language(self) -> None:
        # Germany = "Alemania" in Spanish (before Argentina), "Germany" in English (after Brazil).
        names = ["GER - Allianz Arena", "ARG - Monumental", "BRA - Maracana"]
        self.assertEqual([e.group for e in build_catalog(names, {}, {}, ES)], ["GER", "ARG", "BRA"])
        self.assertEqual([e.group for e in build_catalog(names, {}, {}, EN)], ["ARG", "BRA", "GER"])

    def test_chips_all_then_no_country_groups_then_countries(self) -> None:
        names = ["SPA - Camp Nou", "ESP - Bernabeu", "HOL - Kuip", "NED - Arena", "WC26 - Atlanta", "Anfield",
                 "GENERIC - Stadium 1"]
        chips = country_chips(build_catalog(names, {}, {}, EN), EN, RESOURCES)
        self.assertEqual([(c.group, c.label, c.count) for c in chips], [
            (None, "All", 7), ("", "Other", 1), ("GENERIC", "GENERIC", 1), ("WC26", "WC26", 1),
            ("NED", "Netherlands", 2), ("ESP", "Spain", 2),
        ])
        self.assertIsInstance(chips[0], CountryChip)
        self.assertIsNone(chips[0].flag)
        self.assertIsNone(chips[1].flag)
        self.assertIsNone(chips[3].flag)
        self.assertEqual(chips[4].flag, RESOURCES / "rmlui" / "flags" / "nl.png")

    def test_chips_of_an_empty_catalog_is_just_all(self) -> None:
        self.assertEqual([(c.group, c.count) for c in country_chips([], EN, RESOURCES)], [(None, 0)])


class CacheAndIniTests(unittest.TestCase):
    def test_cache_key_changes_with_language(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertNotEqual(catalog_cache_key(root, "en", True), catalog_cache_key(root, "es", True))
            self.assertNotEqual(catalog_cache_key(root, "en", True), catalog_cache_key(root, "en", False))

    def test_cache_key_changes_with_folder_mtime(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            before = catalog_cache_key(root, "en", False)
            stamp = time.time() + 10
            os.utime(root, (stamp, stamp))
            self.assertNotEqual(catalog_cache_key(root, "en", False), before)

    def test_cache_key_of_a_missing_folder(self) -> None:
        self.assertEqual(catalog_cache_key(Path("Z:/no/such/folder"), "en", False)[0], None)

    def test_assignments_from_ini_reads_every_stadium_entry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.ini"
            path.write_text("[stadium]\n7=ENG - Anfield,1,0,0\n8=ITA - San Siro,2,0,0,ITA - Olimpico,3,1,1\n", encoding="utf-8")
            result = assignments_from_ini(SessionIniFile(path))
        self.assertEqual(result["7"], ["ENG - Anfield"])
        self.assertEqual(result["8"], ["ITA - San Siro", "ITA - Olimpico"])

    def test_assignments_from_ini_without_ini(self) -> None:
        self.assertEqual(assignments_from_ini(None), {})


if __name__ == "__main__":
    unittest.main()
