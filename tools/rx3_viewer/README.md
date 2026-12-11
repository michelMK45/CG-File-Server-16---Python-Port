# RX3 Viewer (standalone prototype)

3D preview of FIFA 16 PC `.rx3` models — stadiums, goalposts and other scene
assets — outside the game. Built as a separate tool first; the plan to move it
into Server 16 is at the end.

Status: used interactively by the maintainer (server packs, goalposts). Since
2026-12-11 it is also built into Server 16 (`server16_py/rx3_*.py`, the "3D"
buttons and `--rx3-viewer`); this folder stays as the standalone prototype.

## Run

```powershell
python tools\rx3_viewer\viewer.py "<FIFA 16 folder>\data\sceneassets\stadium\stadium_261.rx3"
python tools\rx3_viewer\viewer.py          # empty window: press O or drop a .rx3 on it
```

Or drop a `.rx3` onto `RX3 Viewer.bat`. Needs Python 3.9+ with `pygame` and
`Pillow` (both already used by Server 16) and an OpenGL 3.3 driver.

What it opens:

- **Server 16 stadium packs** (`StadiumGBD\<name>\`): the folder, its
  `model.rx3`, or the pack still inside its `.zip` / `.rar`. Textures are
  `texture_day.rx3` / `texture_night.rx3` (the server installs them as
  `stadium_{slot}_1_textures` / `_3_textures`). From an archive only the models
  and textures are extracted (size + CRC checked) into a temp folder that is
  deleted afterwards; RARs use Server 16's `rar_extract` helpers (UnRAR, 7-Zip
  or Windows tar). A pack's own goalpost (`GoalpostGBD\specificgoalpost_*.rx3`,
  textures in `specificnetsupportpost_*_textures.rx3`) is offered too: **G**.
  Like `goalnet.lua`, the net supports take the pack's
  `specificnetsupportpost` textures and the posts the game's
  `goalpost_{type}_textures.rx3`, found in the FIFA install the pack sits in.
- **Game files**: `stadium_261.rx3`, `specificstadium_157_0_46_0.rx3`
  (textures `_1_` / `_3_`), `goalpost_0.rx3`; `specificgoalpost_0_176.rx3`
  falls back to `goalpost_0_textures.rx3`.
- A `_textures.rx3` / `texture_day.rx3` opens its model.

**V** switches day / night textures.

| Input | Action |
|---|---|
| left drag / right or middle drag / wheel | orbit / pan / zoom |
| W A S D Q E (Shift faster) | fly |
| 1 2 3 4 5 | broadcast (inside the bowl) / top / side / end / iso |
| F or R | default view |
| click a layer in the panel | show / hide it (Sky and StadiumWear start hidden) |
| L, `[` `]` | lightmaps on/off, lightmap strength |
| T | wireframe |
| V | next texture variant |
| G | next model of the pack (stadium / its goalpost) |
| B | goalposts: net supports behind the goal / as stored on the goal line |
| O / drop file or folder | open |
| P | screenshot to `tools/rx3_viewer/screenshots/` |
| H / Esc | hide panel / quit |

Off-screen render (no window), used for checks and future thumbnails:

```powershell
python tools\rx3_viewer\viewer.py stadium_261.rx3 --snapshot out.png --size 1280x720 --view broadcast --hud
```

`--mesh N` renders one mesh alone, framed on it (prints its layer, shader and
textures); `--only Layer1,Layer2 --view iso` frames those layers.

Tests: `python -m pytest tools/rx3_viewer -q` (set `RX3_TEST_DIR` to a
`data\sceneassets` folder to also parse a real install).

## What it shows (and what not)

Diffuse texture × lightmap (`ambientTexture`, second UV set), or a simple
directional light where a mesh has no lightmap; every shader but
`*opaque` is alpha-tested (the low alpha of envmetal / metalpainted / concrete
textures marks real holes: railings, catwalks, mesh fences), `glass` is drawn
see-through. Not FIFA's look: no FIFA shaders, shadows, crowd, goal net,
time-of-day lighting, normal/coeff maps. The pitch material only holds
placeholders in the stadium file (FIFA builds the grass elsewhere), so the
pitch is drawn flat green. Stadium exteriors are black because the game never
shows them — hence the default camera sits inside, like the TV camera: above
the touchline (stands always start beyond it, so it never lands inside a
stand, gantry or roof — Bombonera and Sardinero did with a fixed distance),
framed on the meshes with the `pitch` material only (packs add a wider
`pitchnoline` surround to the Pitch layer), aimed at the far side.
Goalposts are skinned meshes stored in bind pose, and the game poses their
bones at run time from the net: in the file the `goalpost_netsupport` poles
stand on the goal line next to the posts. The viewer moves them back along the
depth axis to the back corners of the ground frame (`goalpost_slide`, ~2 m),
which is an approximation of the in-game depth (it depends on the net); **B**
or `--supports-on-line` shows the file as stored.

Scale on the test install's files: 1.5 M triangles / 270 meshes load in
under a second (vertex and index data go to the GPU straight from the file,
DXT textures stay compressed).

## RX3 format notes (FIFA 16 PC, "RX3l" v4)

Worked out from the files themselves, all checked against every stadium and
goalpost of the test install; full detail in `rx3.py`'s docstring.

- Header `RX3l`, version, size, section count; 16-byte section table entries
  (type hash, offset, size, 0). Vanilla files are `chunkzip`-compressed.
- One mesh = vertex format text (`0xC28193F0`, e.g.
  `p0:00:00:0001:3f32 n0:0C:00:0001:3s10n t0:10:00:0001:2f16 t1:14:00:0001:2f16`)
  + vertex buffer (`0x00587AA1`) + index buffer (`0x005878F4`, 16/32-bit) +
  primitive (`0xD48D7880`, always 4 = triangle list), matched by order.
- Vertex types seen: `3f32`, `4f16` (positions), `2f16` (UVs), `3s10n`
  (normal/tangent/binormal: 3 × signed 10-bit, x in the low bits — decodes to
  unit length), `4u8n` (colour, weights), `4u8` (bone indices).
- Materials (`0x075BD958`): shader name (`diffuseopaque`, `diffusealpha`,
  `pitch`, `envmetal`, `diffusewet`, ...) + (binding, texture index) pairs.
  **The index is into the geometry file's own texture-name list**, which is in
  a different order than the `_textures.rx3`: resolve by name.
- Scene layers: `0x0DC3FFD4` gives names (Pitch, MainStadium, Roof, AdBoard,
  Sky, ...); `0x7E2480EC` layer k lists (mesh, material) pairs with bounding
  boxes. Some meshes share a material, so materials < meshes is normal.
- Textures (`0x7A0B60DA`): type, format (0 DXT1, 1 DXT3, 2 DXT5,
  3 ARGB8888, 7 BC5), width, height, faces, mips; then per mip a 16-byte
  header (pitch, lines, size) and the data. Cube maps (type 3) are skipped.
- Skinned meshes (goalposts): `0xDF9AEC1E` per mesh = 16-byte header + n
  4x4 f32 inverse bind matrices (row vectors, translation in row 4: stored
  vertex . M = bone-local); `i0` 4u8 bone indices + `w0` 4u8n weights per
  vertex. goalpost_0: 10 bones, posts on 2/3, net supports on 4/5, ground
  frame on 6/8 (front) and 7/9 (back, x -200).
- Coordinates are used as stored, Y up, centimetres: banner text reads the
  right way round without mirroring (stadium 41's "NUR DER HSV").

## Moving it into Server 16 (plan)

1. `rx3.py` → `server16_py/rx3_model.py`, reusing
   `net_mesh.decompress_chunkzip` instead of its copy; tests → `tests/`.
2. Keep the viewer a **separate process**: an SDL/OpenGL window and Tk in one
   process fight over the message loop, and Tk must stay on its thread. Add a
   `--rx3-viewer <path>` entry to `main.py` so the PyInstaller exe can launch
   itself (`Server16Python.exe --rx3-viewer ...`); pygame is already bundled.
3. "3D preview" buttons where packs are chosen (stadium assignment, goalpost
   / net mesh packs), pointing at the pack's geometry `.rx3`; archived packs
   extract into a `runtime/` temp folder first, cleaned afterwards, as the
   other archive paths do.
4. Optional: thumbnails for the asset grids with `--snapshot` (hidden window,
   off-screen framebuffer), cached under `runtime/`.
5. Button/panel strings through `locales/` (the viewer's own panel can stay
   English like the overlay wizard, or take the strings as arguments).
