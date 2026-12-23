"""rich_texts.h (the Rich menu plugin's texts, generated) is current, and its render vectors are the Python ones."""
import importlib.util
from pathlib import Path

from server16_py import ingame_menu_texts as texts

_GEN = Path(__file__).resolve().parent.parent / "server16_py" / "menu_plugin" / "gen_rich_texts.py"


def _load_generator():
    spec = importlib.util.spec_from_file_location("gen_rich_texts", _GEN)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_rich_texts_header_is_current():
    gen = _load_generator()
    committed = gen.HEADER_PATH.read_bytes().replace(b"\r\n", b"\n")   # git may check out CRLF
    assert committed == gen.generate().encode("utf-8"), "run: python server16_py/menu_plugin/gen_rich_texts.py"


def test_render_vectors_match_python():
    gen = _load_generator()
    vectors = gen.render_vectors()
    assert vectors
    for value, lang, expected in vectors:
        assert expected == texts.render(value, lang)
    values = {(v, lang) for v, lang, _ in vectors}
    langs = {lang for _, lang, _ in vectors}
    assert {"eng", "spa", "chi", "xxx"} <= langs
    assert ("plain text without tokens", "eng") in values
    assert (texts.token("home", team="FC Barcelona"), "spa") in values
    assert (texts.token("derby", home="A", away="B"), "chi") in values
    assert ("{{nokey}}", "eng") in values
    assert any("team:A-B:C" in v for v, _, _ in vectors)   # ~ escaped by _arg, ':' kept in the value
    assert any(lang == "xxx" for _, lang, _ in vectors)
    two_tokens = [v for v, _, _ in vectors if v.count("{{") >= 2]
    assert two_tokens


def test_render_vectors_cover_a_key_missing_in_a_language_when_one_exists():
    gen = _load_generator()
    for lang in texts.LANGUAGES:
        key = gen._missing_key(lang)
        if key:
            assert any(v == texts.token(key) and l == lang for v, l, _ in gen.render_vectors())


def test_icons_header_is_current():
    from server16_py.menu_plugin import gen_rich_icons as icons

    current = icons.HEADER_PATH.read_text(encoding="utf-8").replace("\r\n", "\n") == icons.generate()
    assert current, "run gen_rich_icons.py"   # a plain bool: pytest takes minutes to diff 900 KB of pixels
