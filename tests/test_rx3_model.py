"""rx3_model / rx3_packs tests on synthetic RX3 files (no game files needed),
plus an optional smoke test over a real install when RX3_TEST_DIR points at a
FIFA data/sceneassets folder."""
from __future__ import annotations

import os
import struct
import zlib
from pathlib import Path

import pytest

from server16_py import rx3_model as rx3  # noqa: E402
from server16_py import rx3_packs as packs  # noqa: E402


def _section(kind: int, payload: bytes) -> tuple[int, bytes]:
    body = struct.pack("<I", 0) + payload           # size placeholder + payload
    body += b"\0" * (-len(body) % 16)
    return kind, struct.pack("<I", len(body)) + body[4:]


def _names(entries: list[tuple[int, str]]) -> tuple[int, bytes]:
    blob = b""
    for kind, name in entries:
        raw = name.encode() + b"\0"
        raw += b"\0" * (-len(raw) % 4)
        blob += struct.pack("<II", kind, len(raw)) + raw
    return _section(rx3.SEC_NAMES, struct.pack("<I", len(entries)) + b"\0" * 8 + blob)


def _build(sections: list[tuple[int, bytes]]) -> bytes:
    header_size = 16 + 16 * len(sections)
    header_size += -header_size % 16
    offset = header_size
    table = b""
    body = b""
    for kind, data in sections:
        table += struct.pack("<IIII", kind, offset, len(data), 0)
        body += data
        offset += len(data)
    head = struct.pack("<4sIII", b"RX3l", 4, header_size + len(body), len(sections)) + table
    head += b"\0" * (header_size - len(head))
    return head + body


def _geometry() -> bytes:
    decl = b"p0:00:00:0001:3f32 t0:0C:00:0001:2f16 t1:10:00:0001:2f16\0"
    verts = b"".join(struct.pack("<3f", *p) + b"\0" * 8 for p in [(0, 0, 0), (100, 0, 0), (0, 0, 100)])
    idx = struct.pack("<3H", 0, 1, 2)
    material = b"diffuseopaque\0ambientTexture\0" + struct.pack("<I", 0) + b"diffuseTexture\0" + struct.pack("<I", 1)
    node = lambda a, b, lo, hi: struct.pack("<4f4fii", *lo, 1, *hi, 1, a, b)
    layer_payload = struct.pack("<iI", -1, 0) + struct.pack("<16f", *[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]) \
        + node(1, -1, (0, 0, 0), (100, 0, 100)) + node(0, 0, (0, 0, 0), (100, 0, 100))
    sections = [
        _section(rx3.SEC_VERTEX_FORMAT, struct.pack("<I", len(decl)) + b"\0" * 8 + decl),
        _names([(rx3.SEC_PRIMITIVE, "tri"), (rx3.SEC_TEXTURE, "lm_1"), (rx3.SEC_TEXTURE, "wall_color")]),
        _section(rx3.SEC_INDEX_BUFFER, struct.pack("<III", 3, 2, 0) + idx),
        _section(rx3.SEC_VERTEX_BUFFER, struct.pack("<III", 3, 20, 1) + verts),
        (rx3.SEC_PRIMITIVE, struct.pack("<IIII", 4, 0, 0, 0)),   # no size field: first u32 IS the type
        _section(rx3.SEC_MATERIAL, struct.pack("<I", 2) + b"\0" * 8 + material),
        _section(rx3.SEC_LAYER_NAME, struct.pack("<I", 1) + b"\0" * 8 + b"MainStadium\0" + struct.pack("<I", 0)),
        (rx3.SEC_LAYER, struct.pack("<I", 0) + struct.pack("<I", 1) + layer_payload),
    ]
    kind, data = sections[-1]
    sections[-1] = (kind, struct.pack("<I", len(data)) + data[4:])
    return _build(sections)


def _textures() -> bytes:
    def tex(fmt: int, w: int, h: int) -> tuple[int, bytes]:
        data = b"\x11" * (max(1, w // 4) * max(1, h // 4) * (8 if fmt == 0 else 16))
        payload = struct.pack("<BBBBHHHH", 1, fmt, 1, 0, w, h, 1, 1) + struct.pack("<IIII", 0, 0, len(data), 0) + data
        return _section(rx3.SEC_TEXTURE, payload)
    # stored order differs from the geometry's name order on purpose
    return _build([tex(2, 8, 8), tex(0, 4, 4),
                   _names([(rx3.SEC_TEXTURE, "wall_color"), (rx3.SEC_TEXTURE, "lm_1")])])


def test_geometry_meshes_materials_layers():
    g = rx3.Rx3File(_geometry())
    assert len(g.meshes) == 1
    m = g.meshes[0]
    assert (m.vertex_count, m.stride, m.index_count, m.index_size, m.primitive) == (3, 20, 3, 2, 4)
    assert [a.semantic for a in m.attributes] == ["p0", "t0", "t1"]
    assert m.attribute("t0").offset == 0x0C
    assert struct.unpack_from("<3f", g.data, m.vertex_offset + m.stride) == (100.0, 0.0, 0.0)
    assert struct.unpack_from("<3H", g.data, m.index_offset) == (0, 1, 2)
    # material indices resolve through the GEOMETRY's texture name table
    assert g.materials[0].shader == "diffuseopaque"
    assert g.materials[0].bindings == {"ambientTexture": "lm_1", "diffuseTexture": "wall_color"}
    assert g.layers[0].name == "MainStadium" and g.layers[0].items == [(0, 0)]
    assert g.draw_list() == [("MainStadium", [(0, 0)])]


def _goalpost() -> bytes:
    """Two skinned parts like goalpost_*.rx3: a slide bar on bone 2 at the
    back (x -200) and a net support pole on bone 1, stored on the goal line."""
    decl = b"p0:00:00:0001:3f32 i0:0C:00:0001:4u8 w0:10:00:0001:4u8n\0"
    def vb(points, bone):
        return b"".join(struct.pack("<3f4B4B", *pt, bone, 0, 0, 0, 255, 0, 0, 0) for pt in points)
    idx = struct.pack("<3H", 0, 1, 2)
    ident = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]
    # inverse bind matrices: bone 1 at (0, 0, 372) -> t = (0, 0, -372); bone 2 at (-200, 0, 372)
    mats = [ident + [0, 0, 0, 0], ident + [0, 0, -372, 0], ident + [200, 0, -372, 0]]
    bones = struct.pack("<I", len(mats)) + b"\0" * 8 + b"".join(struct.pack("<16f", *m) for m in mats)
    sections = [_names([(rx3.SEC_PRIMITIVE, "goalpost_slide.FxRenderableSimple"),
                        (rx3.SEC_PRIMITIVE, "goalpost_netsupport.FxRenderableSimple")])]
    for points, bone in (([(-200, 0, 372), (-30, 0, 372), (-200, 4, 372)], 2), ([(5, 0, 372), (12, 0, 372), (5, 304, 372)], 1)):
        sections += [_section(rx3.SEC_VERTEX_FORMAT, struct.pack("<I", len(decl)) + b"\0" * 8 + decl),
                     _section(rx3.SEC_INDEX_BUFFER, struct.pack("<III", 3, 2, 0) + idx),
                     _section(rx3.SEC_VERTEX_BUFFER, struct.pack("<III", 3, 20, 1) + vb(points, bone)),
                     (rx3.SEC_PRIMITIVE, struct.pack("<IIII", 4, 0, 0, 0)),
                     _section(rx3.SEC_BONES, bones)]
    return _build(sections)


def test_goalpost_supports_posed_behind_the_goal():
    g = rx3.Rx3File(_goalpost())
    assert [m.name.split(".")[0] for m in g.meshes] == ["goalpost_slide", "goalpost_netsupport"]
    assert [tuple(round(c) for c in g.bone_position(m)) for m in g.bone_matrices()] == [(0, 0, 0), (0, 0, 372), (-200, 0, 372)]
    posed = g.goalpost_support_pose()
    assert list(posed) == [1]                     # only the support part moves
    support = g.meshes[1]
    xs = [struct.unpack_from("<f", posed[1], v * support.stride)[0] for v in range(3)]
    assert xs == [-195.0, -188.0, -195.0]         # moved 200 back, height/width kept
    assert struct.unpack_from("<f", posed[1], 2 * support.stride + 4)[0] == 304.0
    assert rx3.Rx3File(_geometry()).goalpost_support_pose() == {}


def test_triangle_strip_primitive():
    data = _geometry().replace(struct.pack("<IIII", 4, 0, 0, 0), struct.pack("<IIII", 6, 0, 0, 0), 1)
    m = rx3.Rx3File(data).meshes[0]
    assert m.primitive == rx3.PRIM_TRIANGLE_STRIP and m.triangle_count == 1
    assert rx3.Rx3File(_geometry()).meshes[0].primitive == rx3.PRIM_TRIANGLE_LIST


def test_goalpost_texture_files(tmp_path: Path):
    install = tmp_path / "FIFA 16"
    goalnet = install / "data" / "sceneassets" / "goalnet"
    goalnet.mkdir(parents=True)
    (goalnet / "goalpost_0_textures.rx3").write_bytes(b"x")
    pack = install / "StadiumGBD" / "My pack" / "GoalpostGBD"
    pack.mkdir(parents=True)
    model = pack / "specificgoalpost_0_0.rx3"
    model.write_bytes(b"x")
    (pack / "specificnetsupportpost_0_0_textures.rx3").write_bytes(b"x")
    posts, support = rx3.goalpost_texture_files(model)
    assert posts == goalnet / "goalpost_0_textures.rx3"          # posts: the game's textures
    assert support == pack / "specificnetsupportpost_0_0_textures.rx3"


def test_textures_by_name_and_mips():
    t = rx3.Rx3File(_textures())
    by = t.texture_by_name()
    assert by["wall_color"].format_name == "DXT5" and by["wall_color"].mips[0][:2] == (8, 8)
    assert by["lm_1"].format_name == "DXT1"
    w, h, off, size = by["lm_1"].mips[0]
    assert size == 8 and t.data[off:off + size] == b"\x11" * 8


def test_chunkzip_roundtrip():
    raw = _geometry()
    comp = zlib.compressobj(9, zlib.DEFLATED, -15)
    payload = comp.compress(raw) + comp.flush()
    head = b"chunkzip" + struct.pack(">IIIIII", 2, len(raw), 0x40000, 1, 16, 0)
    # the chunk header is placed so its payload starts on the 16-byte alignment
    offset = 0x20
    offset = -(-(offset + 8) // 16) * 16 - 8
    blob = head + b"\0" * (offset - 0x20) + struct.pack(">II", len(payload), 1) + payload
    assert len(rx3.Rx3File(blob).meshes) == 1


def test_bad_header():
    with pytest.raises(rx3.Rx3Error):
        rx3.Rx3File(b"NOPE" + b"\0" * 32)
    with pytest.raises(rx3.Rx3Error):
        rx3.Rx3File(b"RX3b" + b"\0" * 32)


def test_texture_companions(tmp_path: Path):
    for name in ("stadium_261.rx3", "stadium_261_1_textures.rx3", "stadium_261_3_textures.rx3",
                 "specificstadium_157_0_46_0.rx3", "specificstadium_157_1_46_0_textures.rx3",
                 "goalpost_0.rx3", "goalpost_0_textures.rx3", "specificgoalpost_0_176.rx3"):
        (tmp_path / name).write_bytes(b"")
    names = lambda p: [q.name for _l, q in rx3.texture_candidates(tmp_path / p)]
    assert names("stadium_261.rx3") == ["stadium_261_1_textures.rx3", "stadium_261_3_textures.rx3"]
    assert names("specificstadium_157_0_46_0.rx3") == ["specificstadium_157_1_46_0_textures.rx3"]
    assert names("goalpost_0.rx3") == ["goalpost_0_textures.rx3"]
    assert names("specificgoalpost_0_176.rx3") == ["goalpost_0_textures.rx3"]
    back = lambda p: rx3.geometry_for_textures(tmp_path / p).name
    assert back("stadium_261_3_textures.rx3") == "stadium_261.rx3"
    assert back("specificstadium_157_1_46_0_textures.rx3") == "specificstadium_157_0_46_0.rx3"
    assert back("goalpost_0_textures.rx3") == "goalpost_0.rx3"


def test_server16_pack_names(tmp_path: Path):
    pack = tmp_path / "SPA - Some Stadium"
    gp = pack / "GoalpostGBD"
    gp.mkdir(parents=True)
    for name in ("model.rx3", "texture_day.rx3", "texture_night.rx3", "crowd_day.dat"):
        (pack / name).write_bytes(b"")
    (pack / "1").mkdir()
    (pack / "1" / "glare1_0.rx3").write_bytes(b"")
    for name in ("specificgoalpost_0_0.rx3", "specificgoalnet_0_0.rx3", "specificnetsupportpost_0_0_textures.rx3"):
        (gp / name).write_bytes(b"")
    cands = rx3.texture_candidates(pack / "model.rx3")
    assert [(l, q.name) for l, q in cands] == [("day", "texture_day.rx3"), ("night", "texture_night.rx3")]
    assert rx3.geometry_for_textures(pack / "texture_night.rx3") == pack / "model.rx3"
    assert [q.name for _l, q in rx3.texture_candidates(gp / "specificgoalpost_0_0.rx3")] == ["specificnetsupportpost_0_0_textures.rx3"]
    assert rx3.geometry_for_textures(gp / "specificnetsupportpost_0_0_textures.rx3") == gp / "specificgoalpost_0_0.rx3"

    opened = packs.open_path(pack)
    assert [(l, q.name) for l, q in opened.models] == [("stadium", "model.rx3"), ("GoalpostGBD/specificgoalpost_0_0.rx3", "specificgoalpost_0_0.rx3")]
    assert opened.temp_dir is None

    # the same pack zipped, as StadiumGBD ships most of them: only models and textures come out
    import zipfile
    archive = tmp_path / "pack.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        for f in pack.rglob("*"):
            if f.is_file():
                zf.write(f, f"SPA - Some Stadium/{f.relative_to(pack).as_posix()}")
    opened = packs.open_path(archive, temp_root=tmp_path / "runtime_tmp")
    try:
        assert opened.temp_dir.parent == tmp_path / "runtime_tmp"
        assert opened.temp_dir is not None and opened.models[0][0] == "stadium"
        got = sorted(f.name for f in opened.temp_dir.rglob("*") if f.is_file())
        assert got == ["model.rx3", "specificgoalnet_0_0.rx3", "specificgoalpost_0_0.rx3", "specificnetsupportpost_0_0_textures.rx3",
                       "texture_day.rx3", "texture_night.rx3"]
    finally:
        temp = opened.temp_dir
        opened.cleanup()
    assert not temp.exists()


@pytest.mark.skipif(not os.environ.get("RX3_TEST_DIR"), reason="set RX3_TEST_DIR to a FIFA data/sceneassets folder")
def test_real_install_parses():
    base = Path(os.environ["RX3_TEST_DIR"])
    files = sorted(base.glob("stadium/*.rx3"))[:12] + sorted(base.glob("goalnet/goalpost_*.rx3"))
    assert files
    for path in files:
        if path.stat().st_size > 300_000_000:
            continue
        f = rx3.Rx3File.load(path)
        if path.stem.endswith("_textures"):
            assert f.textures
        else:
            assert f.meshes
            names = {n for m in f.materials for n in m.bindings.values()}
            for _label, tex_path in rx3.texture_candidates(path)[:1]:
                have = set(rx3.Rx3File.load(tex_path).texture_by_name())
                assert names <= have, path.name

