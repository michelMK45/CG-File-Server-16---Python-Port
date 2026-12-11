from __future__ import annotations

import json
import unittest
from pathlib import Path

from server16_py.stadium_countries import (
    ALIASES,
    FIFA_FLAGS,
    OTHER_GROUP,
    country_name,
    english_country_name,
    flag_path,
    is_country,
    split_prefix,
)

REPO = Path(__file__).resolve().parents[1]
LOCALES = REPO / "server16_py" / "locales"

# Every prefix seen in the maintainer's FIP StadiumGBD (677 packs, 2026-12-11).
FIP_PREFIXES = (
    "AFG AIA ALB ALG AND ANG ARG ARM ARU ASA ATG AUS AUT AZE BAH BAN BAR BDI BEL BEN BER BFA BHU BIH "
    "BLR BLZ BOL BOT BRA BRN BRU BUL CAM CAN CAY CGO CHA CHI CHN CIV CMR COK COL COM CPV CRC CRO CST "
    "CTA CUB CUW CYP CZE DEN DJI DMA DOM ECU EGY ENG EQG ERI ESA EST ETH FIJ FIN FRA FRO GAB GAM "
    "GENERIC GEO GER GHA GIB GNB GRE GRN GUA GUI GUM GUY HAI HKG HOL HON HUN ICE IDN IRL IRN IRQ ISL "
    "ISR ITA JAM JOR JPN KAZ KEN KGZ KOR KOS KUW LAO LAT LBN LBR LBY LCA LES LIE LTU LUX MAC MAD MAS "
    "MDA MDV MEX MGL MKD MLI MLT MNE MOR MOZ MRI MSR MTN MWI MYA NAM NCA NCL NED NEP NGA NIG NIR NOR "
    "NZL OMA PAK PAN PAR PER PHI PLE PNG POL POR PRK PUR QAT RDC ROU RSA RWA SAM SCO SDN SEN SER SEY "
    "SIN SKN SLE SMR SOL SOM SPA SRI SUR SVK SVN SWE SWI SWZ SYR TAH TAN TCA TGA THA TJK TKM TLS TOG "
    "TPE TTO TUN TUR UAE UGA UKR URU UZB VAN VEN VGB VIE VIN VIR WAL WC26 YEM ZAM ZIM"
).split()


def _catalog(language: str) -> dict[str, str]:
    return json.loads((LOCALES / f"{language}.json").read_text(encoding="utf-8"))


def _tr(language: str):
    catalog = _catalog(language)
    return lambda key: catalog.get(key, key)


class SplitPrefixTests(unittest.TestCase):
    def test_fip_has_the_expected_prefix_count(self) -> None:
        self.assertEqual(len(FIP_PREFIXES), 210)

    def test_every_fip_prefix_except_generic_groups_is_a_country(self) -> None:
        missing = [p for p in FIP_PREFIXES
                   if p not in ("GENERIC", "WC26") and not is_country(split_prefix(f"{p} - X")[0])]
        self.assertEqual(missing, [])

    def test_aliases_resolve_to_canonical(self) -> None:
        expected = {
            "SPA": "ESP", "HOL": "NED", "SWI": "SUI", "ICE": "ISL", "SER": "SRB", "MOR": "MAR",
            "ZMB": "ZAM", "RDC": "COD", "CST": "TLS", "JAP": "JPN", "NEW": "NZL", "REP": "IRL",
            "COS": "CRC", "BIE": "BLR", "PTR": "PUR", "QATAR": "QAT", "ROM": "ROU", "LIT": "LTU",
            "SLO": "SVN", "TTO": "TRI",
            # Olympic (IOC) codes some packs use where FIFA's differ.
            "BRN": "BHR", "BAR": "BRB", "ESA": "SLV", "LAT": "LVA", "SAU": "KSA",
        }
        for alias, canonical in expected.items():
            with self.subTest(alias=alias):
                self.assertEqual(split_prefix(f"{alias} - X")[0], canonical)
                self.assertEqual(ALIASES[alias], canonical)

    def test_nig_is_niger_and_nga_is_nigeria(self) -> None:
        self.assertEqual(FIFA_FLAGS["NIG"], "ne")
        self.assertEqual(FIFA_FLAGS["NGA"], "ng")
        self.assertEqual(split_prefix("NIG - Stade Général Seyni Kountché"),
                         ("NIG", "Stade Général Seyni Kountché"))

    def test_fifa_codes_where_iso_differs(self) -> None:
        self.assertEqual(FIFA_FLAGS["ZAM"], "zm")
        self.assertEqual(FIFA_FLAGS["TRI"], "tt")
        self.assertEqual(split_prefix("BRN - Bahrain National Stadium")[0], "BHR")

    def test_home_nations_flags(self) -> None:
        self.assertEqual(FIFA_FLAGS["ENG"], "gb-eng")
        self.assertEqual(FIFA_FLAGS["SCO"], "gb-sct")
        self.assertEqual(FIFA_FLAGS["WAL"], "gb-wls")
        self.assertEqual(FIFA_FLAGS["NIR"], "gb-nir")

    def test_unknown_prefix_keeps_raw_text(self) -> None:
        self.assertEqual(split_prefix("WC26 - Atlanta Stadium"), ("WC26", "Atlanta Stadium"))
        self.assertEqual(split_prefix("GENERIC - Communale"), ("GENERIC", "Communale"))
        self.assertFalse(is_country("WC26"))
        self.assertEqual(country_name("WC26", _tr("en")), "WC26")

    def test_no_prefix_is_other(self) -> None:
        self.assertEqual(split_prefix("Anfield"), (OTHER_GROUP, "Anfield"))
        self.assertEqual(split_prefix("ARG-Bad"), (OTHER_GROUP, "ARG-Bad"))
        self.assertEqual(country_name(OTHER_GROUP, _tr("es")), "Otros")

    def test_lowercase_prefix_is_accepted(self) -> None:
        self.assertEqual(split_prefix("arg - Monumental"), ("ARG", "Monumental"))

    def test_title_keeps_inner_dashes(self) -> None:
        self.assertEqual(split_prefix("ICE - Fram Reykjavik - Iceland - Laugardalsvollur"),
                         ("ISL", "Fram Reykjavik - Iceland - Laugardalsvollur"))


class CountryNameTests(unittest.TestCase):
    def test_every_country_has_name_in_three_languages(self) -> None:
        for language in ("en", "es", "pt"):
            catalog = _catalog(language)
            missing = [code for code in FIFA_FLAGS if not catalog.get(f"country.{code}", "").strip()]
            with self.subTest(language=language):
                self.assertEqual(missing, [])

    def test_spot_names(self) -> None:
        self.assertEqual(country_name("ESP", _tr("en")), "Spain")
        self.assertEqual(country_name("ESP", _tr("es")), "España")
        self.assertEqual(country_name("ESP", _tr("pt")), "Espanha")
        self.assertEqual(country_name("NED", _tr("en")), "Netherlands")
        self.assertEqual(country_name("NIG", _tr("es")), "Níger")
        self.assertEqual(country_name("BRA", _tr("pt")), "Brasil")

    def test_english_name(self) -> None:
        self.assertEqual(english_country_name("BRA"), "Brazil")
        self.assertEqual(english_country_name("WC26"), "")


class FlagTests(unittest.TestCase):
    RESOURCES = REPO / "resources"

    def test_every_flag_code_has_a_png(self) -> None:
        missing = []
        for iso in sorted(set(FIFA_FLAGS.values())):
            path = self.RESOURCES / "rmlui" / "flags" / f"{iso}.png"
            if not path.is_file() or not path.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"):
                missing.append(iso)
        self.assertEqual(missing, [])

    def test_flag_path_for_a_country_and_an_alias(self) -> None:
        self.assertEqual(flag_path("ESP", self.RESOURCES), self.RESOURCES / "rmlui" / "flags" / "es.png")
        self.assertEqual(flag_path(split_prefix("SPA - Camp Nou")[0], self.RESOURCES).name, "es.png")

    def test_flag_path_none_for_unknown_and_other(self) -> None:
        self.assertIsNone(flag_path("WC26", self.RESOURCES))
        self.assertIsNone(flag_path(OTHER_GROUP, self.RESOURCES))

    def test_flag_path_none_when_the_file_is_missing(self) -> None:
        self.assertIsNone(flag_path("ESP", REPO / "does-not-exist"))


if __name__ == "__main__":
    unittest.main()
