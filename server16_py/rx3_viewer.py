"""RX3 Viewer -- 3D preview of FIFA 16 stadiums, goalposts, balls and other .rx3 models.

Always its own process (an SDL/OpenGL window and Tk must not share one): the
server starts it through rx3_preview.launch(), i.e. `Server16Python.exe
--rx3-viewer ...` (main.py hands those arguments to main() below before the
single-instance lock and the splash). From source:

    python main.py --rx3-viewer [model.rx3|pack folder|pack.zip/.rar] [--textures X_textures.rx3]
    python -m server16_py.rx3_viewer model.rx3 --snapshot out.png [--size 1280x720] [--view iso|top|...]

Interactive controls (also listed in the on-screen panel):
    left drag  orbit          right/middle drag  pan         wheel  zoom
    W A S D Q E  fly (Shift = faster)                        F / R  frame all
    1 broadcast  2 top  3 side  4 end  5 iso views
    L  lightmaps on/off        [ ]  lightmap strength        T  wireframe
    V  next texture variant (day / night)                    H  hide panel
    O  open file               P  screenshot (--screenshot-dir)  Esc  quit
    click a layer in the panel to show / hide it; drop a .rx3 on the window to open it

Rendering is a preview, not FIFA's look: diffuse texture x lightmap (or a simple
directional light where a mesh has no lightmap), alpha-tested cut-outs, no
FIFA shaders, shadows, crowd or time-of-day lighting.

Vertex and index data are handed to OpenGL straight from the file (no per-vertex
Python work), and DXT textures are uploaded still compressed, so even a 1.5 M
triangle stadium loads in a couple of seconds.
"""
from __future__ import annotations

import argparse
import atexit
import ctypes
import math
import struct
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
import pygame  # noqa: E402

from . import rx3_gl as gl  # noqa: E402
from . import rx3_packs as packs  # noqa: E402
from .rx3_model import (  # noqa: E402
    TEX_ARGB8888, TEX_BC5, TEX_DXT1, TEX_DXT3, TEX_DXT5, Rx3Error, Rx3File,
    PRIM_TRIANGLE_STRIP, geometry_for_textures, goalpost_texture_files, is_goalpost_model, texture_candidates,
)


# Meshes of these layers are left out when framing the camera (they wrap the
# whole scene and would push the camera far away).
FRAMING_EXCLUDED = ("sky", "environmentskirt", "collision")
# Layers hidden by default: the sky dome hides the stadium from outside, and
# StadiumWear is a wear overlay FIFA blends on top (its "ambientTexture" is a
# red/green mask, not a lightmap), so drawn on its own it paints colour blotches.
HIDDEN_BY_DEFAULT = ("sky", "stadiumwear")


def show_sky(scene) -> None:
    """Sky layers on: stadium previews are taken from inside the bowl (TV
    camera), where the dome is the background instead of an empty void."""
    for layer in scene.layers:
        if layer[0].lower().startswith("sky"):
            layer[2] = True

VERTEX_SHADER = """
#version 330 core
layout(location=0) in vec3 aPos;
layout(location=1) in uint aNrm;
layout(location=2) in vec2 aUV0;
layout(location=3) in vec2 aUV1;
layout(location=4) in vec4 aCol;
uniform mat4 uMVP;
uniform mat4 uModel;
uniform int uHasNrm;
uniform int uHasCol;
out vec2 vUV0;
out vec2 vUV1;
out vec3 vN;
out vec4 vCol;
vec3 unpackN(uint p) {
    // "3s10n": three signed 10-bit normalized ints, x in the low bits
    int x = int(p << 22u) >> 22;
    int y = int(p << 12u) >> 22;
    int z = int(p << 2u) >> 22;
    return vec3(float(x), float(y), float(z)) / 511.0;
}
void main() {
    gl_Position = uMVP * vec4(aPos, 1.0);
    vUV0 = aUV0;
    vUV1 = aUV1;
    vN = uHasNrm == 1 ? mat3(uModel) * unpackN(aNrm) : vec3(0.0);
    vCol = uHasCol == 1 ? aCol : vec4(1.0);
}
"""

FRAGMENT_SHADER = """
#version 330 core
in vec2 vUV0;
in vec2 vUV1;
in vec3 vN;
in vec4 vCol;
uniform sampler2D uDiffuse;
uniform sampler2D uLight;
uniform int uHasDiffuse;
uniform int uHasLight;
uniform int uUseLight;
uniform int uAlphaTest;
uniform int uHasNrm;
uniform vec3 uTint;
uniform float uLmScale;
uniform vec3 uLightDir;
out vec4 oColor;
void main() {
    vec4 base = uHasDiffuse == 1 ? texture(uDiffuse, vUV0) : vec4(uTint, 1.0);
    if (uAlphaTest == 1 && base.a < 0.35) discard;   // cut-out (diffusealpha)
    vec3 light;
    if (uUseLight == 1 && uHasLight == 1) {
        light = texture(uLight, vUV1).rgb * uLmScale;
    } else if (uHasNrm == 1) {
        float d = abs(dot(normalize(vN), uLightDir));
        light = vec3(0.5 + 0.6 * d);
    } else {
        light = vec3(1.0);
    }
    // glass (uAlphaTest 2): see-through, its alpha is the opacity
    oColor = vec4(base.rgb * vCol.rgb * light, uAlphaTest == 2 ? clamp(base.a, 0.2, 0.9) : 1.0);
}
"""

HUD_VERTEX_SHADER = """
#version 330 core
uniform vec4 uRect;   // x, y, w, h in NDC
out vec2 vUV;
void main() {
    vec2 c = vec2(float(gl_VertexID & 1), float((gl_VertexID >> 1) & 1));
    vUV = c;
    gl_Position = vec4(uRect.xy + c * uRect.zw, 0.0, 1.0);
}
"""

HUD_FRAGMENT_SHADER = """
#version 330 core
in vec2 vUV;
uniform sampler2D uTex;
out vec4 oColor;
void main() { oColor = texture(uTex, vUV); }
"""

ATTRIB_LOCATIONS = {"aPos": 0, "aNrm": 1, "aUV0": 2, "aUV1": 3, "aCol": 4}

# float attribute types -> (component count, GL type, normalized)
FLOAT_TYPES = {
    "3f32": (3, gl.FLOAT, False),
    "2f32": (2, gl.FLOAT, False),
    "4f32": (4, gl.FLOAT, False),
    "4f16": (3, gl.HALF_FLOAT, False),   # positions: x, y, z, w -> drop w
    "3f16": (3, gl.HALF_FLOAT, False),
    "2f16": (2, gl.HALF_FLOAT, False),
    "4u8n": (4, gl.UNSIGNED_BYTE, True),
    "2s16n": (2, 0x1402, True),           # GL_SHORT
    "2u16n": (2, gl.UNSIGNED_SHORT, True),
}

COMPRESSED_FORMATS = {
    TEX_DXT1: gl.COMPRESSED_RGBA_S3TC_DXT1,
    TEX_DXT3: gl.COMPRESSED_RGBA_S3TC_DXT3,
    TEX_DXT5: gl.COMPRESSED_RGBA_S3TC_DXT5,
    TEX_BC5: gl.COMPRESSED_RG_RGTC2,
}


# ---------------------------------------------------------------------------
# small row-major matrix helpers (uploaded with transpose = GL_TRUE)
def mat_mul(a, b):
    return [sum(a[r * 4 + k] * b[k * 4 + c] for k in range(4)) for r in range(4) for c in range(4)]


def perspective(fovy_deg, aspect, near, far):
    f = 1.0 / math.tan(math.radians(fovy_deg) / 2)
    return [f / aspect, 0, 0, 0,
            0, f, 0, 0,
            0, 0, (far + near) / (near - far), 2 * far * near / (near - far),
            0, 0, -1, 0]


def _sub(a, b):
    return [a[0] - b[0], a[1] - b[1], a[2] - b[2]]


def _cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _norm(a):
    n = math.sqrt(_dot(a, a)) or 1.0
    return [a[0] / n, a[1] / n, a[2] / n]


def look_at(eye, target, up=(0.0, 1.0, 0.0)):
    f = _norm(_sub(target, eye))
    s = _norm(_cross(f, up))
    u = _cross(s, f)
    return [s[0], s[1], s[2], -_dot(s, eye),
            u[0], u[1], u[2], -_dot(u, eye),
            -f[0], -f[1], -f[2], _dot(f, eye),
            0, 0, 0, 1]


# ---------------------------------------------------------------------------
class Camera:
    def __init__(self) -> None:
        self.target = [0.0, 0.0, 0.0]
        self.yaw = math.radians(35)
        self.pitch = math.radians(28)
        self.distance = 1000.0
        self.radius = 1000.0

    def frame(self, lo, hi) -> None:
        self.target = [(lo[i] + hi[i]) / 2 for i in range(3)]
        self.radius = max(1.0, math.dist(lo, hi) / 2)
        self.distance = self.radius / math.sin(math.radians(25)) * 1.05   # bounding sphere fits the 50 deg FOV

    def preset(self, name: str, lo, hi, pitch=None) -> None:
        """Camera presets. `pitch` is the Pitch layer's bbox when the model is a
        stadium: the broadcast view then sits INSIDE the bowl, like FIFA's TV
        camera (stadium exteriors are untextured/black, they are never seen)."""
        self.frame(lo, hi)
        box_lo, box_hi = pitch if pitch else (lo, hi)
        ext_x, ext_z = box_hi[0] - box_lo[0], box_hi[2] - box_lo[2]
        long_axis_x = ext_x >= ext_z
        if name == "top":
            self.yaw, self.pitch = (0.0 if long_axis_x else math.pi / 2), math.radians(89)
            self.distance = self.radius * 1.7
        elif name in ("broadcast", "thumbnail") and pitch:
            self.target = [(box_lo[i] + box_hi[i]) / 2 for i in range(3)]
            self.yaw = 0.0 if long_axis_x else math.pi / 2
            # straight above the touchline: stands start beyond it in every
            # stadium, so the camera never ends up inside a stand or a TV
            # gantry (Bombonera, Sardinero did with a fixed distance)
            half = min(ext_x, ext_z) / 2
            height = half * math.tan(math.radians(26))   # ~18 m on a 68 m wide pitch
            reach = half * 1.6                           # aim past the centre, at the far side
            self.target[0] -= (reach - half) * math.sin(self.yaw)
            self.target[2] -= (reach - half) * math.cos(self.yaw)
            self.pitch = math.atan2(height, reach)
            self.distance = math.hypot(height, reach)
            if name == "thumbnail":
                # same camera, aimed higher at the far stand: a preview image
                # should show the stands, not half a frame of flat grass
                eye = self.eye()
                reach, aim = half * 2.25, half * 0.25     # past the far touchline, ~8 m up
                self.target = [eye[0] - reach * math.sin(self.yaw), box_lo[1] + aim,
                               eye[2] - reach * math.cos(self.yaw)]
                self.pitch = math.atan2(eye[1] - self.target[1], reach)
                self.distance = math.hypot(eye[1] - self.target[1], reach)
        elif name in ("broadcast", "side", "thumbnail"):
            # look across the long axis from outside
            self.yaw = 0.0 if long_axis_x else math.pi / 2
            self.pitch = math.radians(22 if name == "broadcast" else 6)
        elif name == "end":
            self.yaw = math.pi / 2 if long_axis_x else 0.0
            self.pitch = math.radians(12)
        else:  # iso
            self.yaw, self.pitch = math.radians(35), math.radians(28)

    def eye(self):
        cp = math.cos(self.pitch)
        return [self.target[0] + self.distance * cp * math.sin(self.yaw),
                self.target[1] + self.distance * math.sin(self.pitch),
                self.target[2] + self.distance * cp * math.cos(self.yaw)]

    def view(self):
        return look_at(self.eye(), self.target)

    def basis(self):
        f = _norm(_sub(self.target, self.eye()))
        s = _norm(_cross(f, [0.0, 1.0, 0.0]))
        u = _cross(s, f)
        return f, s, u

    def orbit(self, dx: float, dy: float) -> None:
        self.yaw -= dx * 0.006
        self.pitch = max(-1.55, min(1.55, self.pitch + dy * 0.006))

    def pan(self, dx: float, dy: float) -> None:
        _f, s, u = self.basis()
        k = self.distance * 0.0012
        for i in range(3):
            self.target[i] += (-s[i] * dx + u[i] * dy) * k

    def zoom(self, steps: float) -> None:
        self.distance = max(self.radius * 0.002, min(self.radius * 20, self.distance * (0.88 ** steps)))

    def fly(self, forward: float, right: float, up: float, dt: float, fast: bool) -> None:
        f, s, _u = self.basis()
        speed = self.radius * (0.9 if fast else 0.3) * dt
        for i in range(3):
            self.target[i] += (f[i] * forward + s[i] * right) * speed
        self.target[1] += up * speed


# ---------------------------------------------------------------------------
class GpuMesh:
    __slots__ = ("vao", "vbo", "ibo", "count", "index_type", "mode", "has_nrm", "has_col", "tris")


class Scene:
    """One geometry .rx3 (+ its _textures.rx3) uploaded to the GPU."""

    def __init__(self, geometry: Path, textures: Path | None, variants: list[tuple[str, Path]],
                 support_textures: Path | None = None) -> None:
        self.geometry_path = geometry
        self.textures_path = textures
        self.variants = variants
        t0 = time.perf_counter()
        self.rx3 = Rx3File.load(geometry)
        if not self.rx3.meshes:
            raise Rx3Error(f"{geometry.name} holds no meshes (a textures-only file?)")
        # goalposts: net supports moved behind the goal like in game (B toggles)
        self.posed = self.rx3.goalpost_support_pose()
        self.supports_behind = bool(self.posed)
        self.gpu_meshes = [self._upload_mesh(m, self.posed.get(m.index)) for m in self.rx3.meshes]
        self.textures: dict[str, int] = {}
        self.texture_note = ""
        self.load_textures(textures)
        # goalposts: goalpost_netsupport has its own texture file (goalnet.lua)
        self.support_textures: dict[str, int] = {}
        self.support_path = support_textures if support_textures != textures else None
        if self.support_path:
            try:
                self.support_textures, _skipped = self._upload_file(Rx3File.load(self.support_path), set())
                self.texture_note += f", net supports: {self.support_path.name}"
            except (OSError, Rx3Error) as exc:
                self.texture_note += f", net supports: {exc}"
        self.layers = []   # [name, items[(mesh, material)], visible]
        for name, items in self.rx3.draw_list():
            self.layers.append([name, items, not name.lower().startswith(HIDDEN_BY_DEFAULT)])
        self.lo, self.hi = self._framing_bounds()
        self.pitch_box = self.rx3.pitch_box()
        self.triangles = sum(m.triangle_count for m in self.rx3.meshes)
        self.load_seconds = time.perf_counter() - t0

    # -- upload ----------------------------------------------------------------
    def toggle_supports(self) -> bool:
        """Goalposts: net supports behind the goal <-> as stored (bind pose)."""
        if not self.posed:
            return False
        self.supports_behind = not self.supports_behind
        for index in self.posed:
            old = self.gpu_meshes[index]
            for buf in (old.vbo, old.ibo):
                gl.delete(gl.glDeleteBuffers, buf)
            gl.delete(gl.glDeleteVertexArrays, old.vao)
            mesh = self.rx3.meshes[index]
            self.gpu_meshes[index] = self._upload_mesh(mesh, self.posed[index] if self.supports_behind else None)
        return True

    def _upload_mesh(self, mesh, vertices: bytes | None = None) -> GpuMesh:
        data = self.rx3.data
        base = gl.buffer_address(data)
        g = GpuMesh()
        g.vao = gl.gen(gl.glGenVertexArrays)
        gl.glBindVertexArray(g.vao)
        g.vbo = gl.gen(gl.glGenBuffers)
        gl.glBindBuffer(gl.ARRAY_BUFFER, g.vbo)
        if vertices is not None:
            gl.glBufferData(gl.ARRAY_BUFFER, len(vertices), gl.buffer_address(vertices), gl.STATIC_DRAW)
        else:
            gl.glBufferData(gl.ARRAY_BUFFER, mesh.vertex_size, base + mesh.vertex_offset, gl.STATIC_DRAW)
        g.ibo = gl.gen(gl.glGenBuffers)
        gl.glBindBuffer(gl.ELEMENT_ARRAY_BUFFER, g.ibo)
        gl.glBufferData(gl.ELEMENT_ARRAY_BUFFER, mesh.index_count * mesh.index_size, base + mesh.index_offset, gl.STATIC_DRAW)
        g.has_nrm = g.has_col = False
        for attr in mesh.attributes:
            loc = {"p0": 0, "n0": 1, "t0": 2, "t1": 3, "c0": 4}.get(attr.semantic)
            if loc is None:
                continue
            if loc == 1:
                if attr.type != "3s10n":
                    continue
                gl.glEnableVertexAttribArray(1)
                gl.glVertexAttribIPointer(1, 1, gl.UNSIGNED_INT, mesh.stride, attr.offset)
                g.has_nrm = True
                continue
            spec = FLOAT_TYPES.get(attr.type)
            if spec is None:
                continue
            size, gltype, normalized = spec
            gl.glEnableVertexAttribArray(loc)
            gl.glVertexAttribPointer(loc, size, gltype, 1 if normalized else 0, mesh.stride, attr.offset)
            if loc == 4:
                g.has_col = True
        if mesh.attribute("t1") is None and mesh.attribute("t0") is not None:
            t0 = mesh.attribute("t0")   # no lightmap UVs: reuse t0 so the attribute is defined
            spec = FLOAT_TYPES.get(t0.type)
            if spec:
                gl.glEnableVertexAttribArray(3)
                gl.glVertexAttribPointer(3, spec[0], spec[1], 0, mesh.stride, t0.offset)
        gl.glBindVertexArray(0)
        g.count = mesh.index_count
        g.index_type = gl.UNSIGNED_INT if mesh.index_size == 4 else gl.UNSIGNED_SHORT
        g.mode = gl.TRIANGLE_STRIP if mesh.primitive == PRIM_TRIANGLE_STRIP else gl.TRIANGLES
        g.tris = mesh.triangle_count
        return g

    def load_textures(self, path: Path | None) -> None:
        for tex_id in self.textures.values():
            gl.delete(gl.glDeleteTextures, tex_id)
        self.textures = {}
        self.textures_path = path
        if path is None:
            self.texture_note = "no _textures.rx3 found next to the model"
            return
        try:
            trx = Rx3File.load(path)
        except (OSError, Rx3Error) as exc:
            self.texture_note = f"textures: {exc}"
            return
        wanted = {n for m in self.rx3.materials for n in m.bindings.values()}
        self.textures, skipped = self._upload_file(trx, wanted)
        self.texture_note = f"{len(self.textures)} textures from {path.name}" + (f" ({skipped} skipped)" if skipped else "")
        del trx   # free the (possibly huge) file data; the GPU has its copy

    @staticmethod
    def _upload_file(trx: Rx3File, wanted: set) -> tuple[dict[str, int], int]:
        """Upload the textures of one _textures.rx3 (only `wanted` names when
        given); returns ({name: GL id}, number skipped)."""
        out: dict[str, int] = {}
        base = gl.buffer_address(trx.data)
        skipped = 0
        for tex in trx.textures:
            if wanted and tex.name not in wanted:
                continue
            if tex.kind != 1 or not tex.mips:
                skipped += 1
                continue
            tex_id = gl.gen(gl.glGenTextures)
            gl.glBindTexture(gl.TEXTURE_2D, tex_id)
            ok = True
            for level, (w, h, offset, size) in enumerate(tex.mips):
                if tex.format in COMPRESSED_FORMATS:
                    gl.glCompressedTexImage2D(gl.TEXTURE_2D, level, COMPRESSED_FORMATS[tex.format], w, h, 0, size, base + offset)
                elif tex.format == TEX_ARGB8888:
                    gl.glPixelStorei(gl.UNPACK_ALIGNMENT, 1)
                    gl.glTexImage2D(gl.TEXTURE_2D, level, gl.RGBA8, w, h, 0, gl.BGRA, gl.UNSIGNED_BYTE, base + offset)
                else:
                    ok = False
                    break
            if not ok:
                gl.delete(gl.glDeleteTextures, tex_id)
                skipped += 1
                continue
            levels = len(tex.mips)
            gl.glTexParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAX_LEVEL, levels - 1)
            gl.glTexParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR if levels > 1 else gl.LINEAR)
            gl.glTexParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR)
            gl.glTexParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.REPEAT)
            gl.glTexParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.REPEAT)
            gl.glTexParameterf(gl.TEXTURE_2D, gl.TEXTURE_MAX_ANISOTROPY, 8.0)
            gl.glGetError()   # anisotropy is an extension: ignore if refused
            out[tex.name] = tex_id
        gl.glBindTexture(gl.TEXTURE_2D, 0)
        return out, skipped

    def _framing_bounds(self):
        boxes = [layer.bbox for layer in self.rx3.layers
                 if layer.bbox and layer.items and not layer.name.lower().startswith(FRAMING_EXCLUDED)]
        if not boxes:
            return self.rx3.bounds()
        lo = [min(b[0][i] for b in boxes) for i in range(3)]
        hi = [max(b[1][i] for b in boxes) for i in range(3)]
        return lo, hi

    # -- material lookup ---------------------------------------------------------
    def material_textures(self, material_index: int, mesh_index: int = -1):
        """(diffuse GL id | 0, lightmap GL id | 0, alpha mode, tint)

        alpha mode: 0 opaque, 1 cut-out, 2 see-through (glass). Every shader
        but *opaque cuts on the diffuse alpha: checked on 14 stadiums, the
        low alpha of envmetal / metalpainted / concrete textures marks real
        holes (railings, catwalks, mesh fences, snow cards), not a gloss mask."""
        if 0 <= material_index < len(self.rx3.materials):
            mat = self.rx3.materials[material_index]
            b = mat.bindings
            diffuse = b.get("diffuseTexture") or next((v for k, v in b.items() if "diffuse" in k.lower() or "color" in k.lower()), None)
            lightmap = b.get("ambientTexture")
            shader = mat.shader.lower()
            if shader.startswith("pitch"):
                # the pitch material only carries placeholders: FIFA builds the
                # grass from other files at match time -> flat green x lightmap
                return (0, self.textures.get(lightmap, 0), 0, (0.22, 0.42, 0.17))
            alpha = 2 if shader.startswith("glass") else 0 if "opaque" in shader else 1
            return (self.textures.get(diffuse, 0), self.textures.get(lightmap, 0), alpha, (0.75, 0.75, 0.75))
        # no material (goalposts): goalnet.lua binds "goalpost_cm" -- from the
        # support textures for goalpost_netsupport, the goalpost ones otherwise
        name = self.rx3.meshes[mesh_index].name.lower() if 0 <= mesh_index < len(self.rx3.meshes) else ""
        pool = self.support_textures if ("netsupport" in name and self.support_textures) else self.textures
        diffuse = pool.get("goalpost_cm") or next((v for k, v in pool.items() if k.endswith("_cm")), 0) \
            or next(iter(pool.values()), 0)
        return (diffuse, 0, 0, (0.85, 0.85, 0.85))

    def release(self) -> None:
        for g in self.gpu_meshes:
            gl.delete(gl.glDeleteBuffers, g.vbo)
            gl.delete(gl.glDeleteBuffers, g.ibo)
            gl.delete(gl.glDeleteVertexArrays, g.vao)
        for tex_id in list(self.textures.values()) + list(self.support_textures.values()):
            gl.delete(gl.glDeleteTextures, tex_id)
        self.gpu_meshes = []
        self.textures = {}
        self.support_textures = {}


# ---------------------------------------------------------------------------
class Renderer:
    def __init__(self) -> None:
        self.prog = gl.compile_program(VERTEX_SHADER, FRAGMENT_SHADER, ATTRIB_LOCATIONS)
        self.u = {name: gl.glGetUniformLocation(self.prog, name.encode()) for name in (
            "uMVP", "uModel", "uHasNrm", "uHasCol", "uDiffuse", "uLight", "uHasDiffuse", "uHasLight",
            "uUseLight", "uAlphaTest", "uTint", "uLmScale", "uLightDir")}
        self.hud_prog = gl.compile_program(HUD_VERTEX_SHADER, HUD_FRAGMENT_SHADER, {})
        self.hud_rect = gl.glGetUniformLocation(self.hud_prog, b"uRect")
        self.hud_tex_u = gl.glGetUniformLocation(self.hud_prog, b"uTex")
        self.empty_vao = gl.gen(gl.glGenVertexArrays)
        self.use_lightmaps = True
        self.lm_scale = 1.6
        self.wireframe = False
        # Off: drawn as stored, banner text reads correctly (checked on
        # stadium 41's "NUR DER HSV"); M toggles it for debugging.
        self.mirror = False

    def draw_scene(self, scene: Scene, camera: Camera, width: int, height: int) -> int:
        gl.glViewport(0, 0, width, height)
        gl.glClearColor(0.11, 0.12, 0.14, 1.0)
        gl.glClear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT)
        if scene is None:
            return 0
        gl.glEnable(gl.DEPTH_TEST)
        gl.glDepthFunc(gl.LEQUAL)
        gl.glDisable(gl.CULL_FACE)
        gl.glDisable(gl.BLEND)
        gl.glPolygonMode(gl.FRONT_AND_BACK, gl.LINE if self.wireframe else gl.FILL)
        r = camera.radius
        near = max(1.0, min(camera.distance * 0.01, r * 0.005))
        far = camera.distance + r * 25
        model = [-1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1] if self.mirror else \
                [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
        mvp = mat_mul(perspective(50, width / max(1, height), near, far), mat_mul(camera.view(), model))
        u = self.u
        gl.glUseProgram(self.prog)
        gl.glUniformMatrix4fv(u["uMVP"], 1, 1, gl.mat4(mvp))
        gl.glUniformMatrix4fv(u["uModel"], 1, 1, gl.mat4(model))
        gl.glUniform1i(u["uDiffuse"], 0)
        gl.glUniform1i(u["uLight"], 1)
        gl.glUniform1i(u["uUseLight"], 1 if self.use_lightmaps else 0)
        gl.glUniform1f(u["uLmScale"], self.lm_scale)
        ld = _norm([0.35, 0.85, 0.4])
        gl.glUniform3f(u["uLightDir"], *ld)
        drawn = 0
        # pass 0: opaque and cut-out; pass 1: glass, blended over it without depth writes
        for see_through in (False, True):
            if see_through:
                gl.glEnable(gl.BLEND)
                gl.glBlendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA)
                gl.glDepthMask(0)
            drawn += self._draw_pass(scene, see_through)
        gl.glDepthMask(1)
        gl.glDisable(gl.BLEND)
        gl.glBindVertexArray(0)
        gl.glPolygonMode(gl.FRONT_AND_BACK, gl.FILL)
        return drawn

    def _draw_pass(self, scene: Scene, see_through: bool) -> int:
        u = self.u
        drawn = 0
        for name, items, visible in scene.layers:
            if not visible:
                continue
            for mesh_index, material_index in items:
                g = scene.gpu_meshes[mesh_index]
                diffuse, lightmap, alpha, tint = scene.material_textures(material_index, mesh_index)
                if (alpha == 2) != see_through:
                    continue
                gl.glActiveTexture(gl.TEXTURE0)
                gl.glBindTexture(gl.TEXTURE_2D, diffuse)
                gl.glActiveTexture(gl.TEXTURE0 + 1)
                gl.glBindTexture(gl.TEXTURE_2D, lightmap)
                gl.glUniform1i(u["uHasDiffuse"], 1 if diffuse else 0)
                gl.glUniform1i(u["uHasLight"], 1 if lightmap else 0)
                gl.glUniform1i(u["uAlphaTest"], alpha)
                gl.glUniform1i(u["uHasNrm"], 1 if g.has_nrm else 0)
                gl.glUniform1i(u["uHasCol"], 1 if g.has_col else 0)
                gl.glUniform3f(u["uTint"], *tint)
                gl.glBindVertexArray(g.vao)
                gl.glDrawElements(g.mode, g.count, g.index_type, None)
                drawn += g.tris
        return drawn

    def draw_hud(self, tex_id: int, w: int, h: int, width: int, height: int) -> None:
        if not tex_id:
            return
        gl.glDisable(gl.DEPTH_TEST)
        gl.glEnable(gl.BLEND)
        gl.glBlendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA)
        gl.glUseProgram(self.hud_prog)
        gl.glActiveTexture(gl.TEXTURE0)
        gl.glBindTexture(gl.TEXTURE_2D, tex_id)
        gl.glUniform1i(self.hud_tex_u, 0)
        # top-left corner, in NDC
        x0, y1 = -1.0, 1.0
        gl.glUniform4f(self.hud_rect, x0, y1 - 2.0 * h / height, 2.0 * w / width, 2.0 * h / height)
        gl.glBindVertexArray(self.empty_vao)
        gl.glDrawArrays(gl.TRIANGLE_STRIP, 0, 4)
        gl.glBindVertexArray(0)
        gl.glDisable(gl.BLEND)


# ---------------------------------------------------------------------------
class Hud:
    """Left-side text panel drawn with pygame.font into a GL texture; rows of
    layers are clickable."""

    def __init__(self) -> None:
        pygame.font.init()
        self.font = pygame.font.SysFont("consolas,couriernew,monospace", 15)
        self.line_h = self.font.get_linesize()
        self.tex = gl.gen(gl.glGenTextures)
        self.size = (0, 0)
        self.layer_rows: list[tuple[int, int]] = []   # (y top, layer index)
        self.visible = True

    def build(self, lines: list[tuple[str, tuple[int, int, int]]], layer_line_start: int) -> None:
        width = max(self.font.size(text)[0] for text, _c in lines) + 24 if lines else 10
        height = self.line_h * len(lines) + 16
        surf = pygame.Surface((width, height), pygame.SRCALPHA)
        surf.fill((14, 16, 20, 205))
        self.layer_rows = []
        for i, (text, color) in enumerate(lines):
            y = 8 + i * self.line_h
            surf.blit(self.font.render(text, True, color), (12, y))
        self.layer_line_start = layer_line_start
        raw = pygame.image.tostring(surf, "RGBA", True)
        gl.glBindTexture(gl.TEXTURE_2D, self.tex)
        gl.glPixelStorei(gl.UNPACK_ALIGNMENT, 1)
        gl.glTexImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, width, height, 0, gl.RGBA, gl.UNSIGNED_BYTE, raw)
        gl.glTexParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR)
        gl.glTexParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR)
        gl.glTexParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAX_LEVEL, 0)
        gl.glBindTexture(gl.TEXTURE_2D, 0)
        self.size = (width, height)

    def line_at(self, x: int, y: int) -> int | None:
        if not self.visible or x > self.size[0] or y > self.size[1]:
            return None
        line = (y - 8) // self.line_h
        return line if line >= 0 else None


# ---------------------------------------------------------------------------
class App:
    def __init__(self, args) -> None:
        self.args = args
        self.scene: Scene | None = None
        self.error = ""
        self.variant_index = 0
        self.preview_note = ""
        self.pack: packs.Pack | None = None
        atexit.register(self.cleanup)   # temp folders of archives, even after a crash
        self.model_index = 0
        self.camera = Camera()
        self.dirty_hud = True
        self.fps = 0.0
        self.drawn = 0

    # -- loading -------------------------------------------------------------
    def open(self, path: Path, textures: Path | None = None) -> None:
        """Open a loose .rx3, a stadium pack folder or a pack .zip/.rar."""
        path = Path(path)
        if path.is_dir() or path.suffix.lower() in packs.ARCHIVE_SUFFIXES:
            try:
                pack = packs.open_path(path, progress=self.show_progress,
                                       temp_root=Path(self.args.temp_dir) if self.args.temp_dir else None)
            except (OSError, packs.PackError, zipfile_error_types()) as exc:
                self.error = f"{path.name}: {exc}"
                self.dirty_hud = True
                return
        else:
            if path.stem.endswith("_textures") or path.stem.lower() in ("texture_day", "texture_night"):
                geometry = geometry_for_textures(path)
                if geometry is None:
                    self.error = f"{path.name} is a textures file and its model was not found next to it"
                    self.dirty_hud = True
                    return
                textures, path = path, geometry
            pack = packs.Pack(path, [(path.name, path)])
            if path.name.lower() == "model.rx3":   # inside a pack folder: offer its goalpost too
                pack.models = packs.find_models(path.parent) or pack.models
        if self.pack is not None:
            self.pack.cleanup()
        self.pack = pack
        self.model_index = next((i for i, (_l, m) in enumerate(pack.models) if m == path), 0)
        self.load_model(textures)

    def load_model(self, textures: Path | None = None) -> None:
        label, path = self.pack.models[self.model_index]
        if len(self.pack.models) > 1 or self.pack.temp_dir:
            self.show_progress(f"loading {label} ...")
        support = None
        if is_goalpost_model(path):
            posts, support = goalpost_texture_files(path, [self.pack.source] if self.pack else [])
            if self.args.support_textures:   # the server's chosen GoalpostColor pack
                support = Path(self.args.support_textures)
            variants = [("textures", posts)] if posts else []
        else:
            variants = texture_candidates(path)
        if textures is None and variants:
            pick = 0
            if self.args.variant:
                want = self.args.variant.lower()
                pick = next((i for i, (lbl, _p) in enumerate(variants) if want in lbl.lower()), 0)
            textures = variants[pick][1]
            self.variant_index = pick
        if self.scene:
            self.scene.release()
            self.scene = None
        try:
            self.scene = Scene(path, textures, variants, support)
            self.error = ""
            if self.args.preview_out and self.model_index == 0 and self.scene.pitch_box:
                # a stadium opened from the server: start like its preview image
                # (TV camera inside the bowl, sky as background), so U saves what
                # the batch would; the Sky layer can still be toggled off
                show_sky(self.scene)
            self.apply_preset(self.default_view())
        except (OSError, Rx3Error, ValueError, struct.error) as exc:
            self.error = f"{path.name}: {exc}"
        self.dirty_hud = True
        self._caption()

    def default_view(self) -> str:
        return "broadcast" if self.scene and self.scene.pitch_box else "iso"

    def apply_preset(self, name: str) -> None:
        """Camera presets work in draw space: with the X mirror on, the boxes
        are mirrored too so the camera looks at what is actually drawn."""
        s = self.scene
        if not s:
            return

        def box(b):
            if b is None or not self.renderer.mirror:
                return b
            lo, hi = b
            return (-hi[0], lo[1], lo[2]), (-lo[0], hi[1], hi[2])

        lo, hi = box((s.lo, s.hi))
        self.camera.preset(name, lo, hi, box(s.pitch_box))

    def cleanup(self) -> None:
        if self.pack is not None:
            self.pack.cleanup()

    def next_model(self) -> None:
        if self.pack and len(self.pack.models) > 1:
            self.model_index = (self.model_index + 1) % len(self.pack.models)
            self.load_model()

    def show_progress(self, text: str) -> None:
        """One-frame 'loading' panel (archives can take a while)."""
        if getattr(self, "hud", None) is None or not hasattr(self, "size"):
            print(text)
            return
        self.hud.build([("RX3 Viewer", (240, 210, 120)), (text[:110], (235, 235, 235))], 99)
        w, h = self.size
        self.renderer.draw_scene(None, self.camera, w, h)
        self.renderer.draw_hud(self.hud.tex, *self.hud.size, w, h)
        pygame.display.flip()
        pygame.event.pump()

    def next_variant(self) -> None:
        if not self.scene or len(self.scene.variants) < 2:
            return
        self.variant_index = (self.variant_index + 1) % len(self.scene.variants)
        self.scene.load_textures(self.scene.variants[self.variant_index][1])
        self.dirty_hud = True
        self._caption()

    def _caption(self) -> None:
        head = f"Server 16 3D preview - {self.args.title}" if self.args.title else "RX3 Viewer"
        if self.scene:
            src = f"{self.pack.source.name} > " if self.pack and self.pack.source != self.scene.geometry_path else ""
            pygame.display.set_caption(f"{head} - {src}{self.scene.geometry_path.name}"
                                       + (f"  [{self.scene.textures_path.name}]" if self.scene.textures_path else ""))
        else:
            pygame.display.set_caption(head)

    # -- HUD -----------------------------------------------------------------
    def hud_lines(self):
        white, grey, dim, green, red, yellow = (235, 235, 235), (170, 175, 185), (110, 115, 125), (120, 220, 130), (255, 120, 110), (240, 210, 120)
        lines = [("RX3 Viewer", yellow)]
        if self.error:
            lines.append((self.error[:110], red))
        s = self.scene
        if s:
            if self.pack and self.pack.source != s.geometry_path:
                lines.append((f"pack: {self.pack.source.name}"[:110], white))
                if len(self.pack.models) > 1:
                    lines.append((f"model {self.model_index + 1}/{len(self.pack.models)}: "
                                  f"{self.pack.models[self.model_index][0]}  (G = next)"[:110], yellow))
            lines.append((s.geometry_path.name, white))
            lines.append((f"{len(s.rx3.meshes)} meshes  {s.triangles:,} tris  loaded in {s.load_seconds:.1f}s", grey))
            lines.append((s.texture_note[:100], grey))
            if s.posed:
                lines.append(("net supports: " + ("behind the goal (approx.)" if s.supports_behind else "as stored, on the goal line")
                              + "  (B)", grey))
            if len(s.variants) > 1:
                lines.append((f"texture variant: {s.variants[self.variant_index][0]}  (V = next)", grey))
            if self.args.preview_out and self.model_index == 0:
                lines.append(("U = use this view as the stadium's preview", yellow))
                if self.preview_note:
                    lines.append((self.preview_note[:110], green))
            lines.append(("", grey))
            lines.append(("Layers (click to toggle):", white))
        layer_start = len(lines)
        if s:
            for name, items, visible in s.layers:
                lines.append((f" [{'x' if visible else ' '}] {name}  ({len(items)})", green if visible else dim))
        lines += [("", grey),
                  ("drag L orbit  R/M pan  wheel zoom  WASDQE fly", dim),
                  ("1 broadcast 2 top 3 side 4 end 5 iso  F frame", dim),
                  (f"L lightmaps {'on' if self.renderer.use_lightmaps else 'off'}  [ ] x{self.renderer.lm_scale:.1f}"
                   f"  T wire{' on' if self.renderer.wireframe else ''}", dim),
                  ("O open  P screenshot  H hide panel  Esc quit", dim),
                  ("drop a .rx3, a pack folder or a pack .zip/.rar to open it", dim)]
        return lines, layer_start

    def refresh_hud(self) -> None:
        lines, start = self.hud_lines()
        self.hud.build(lines, start)
        self.dirty_hud = False

    def click_hud(self, x: int, y: int) -> bool:
        line = self.hud.line_at(x, y)
        if line is None or not self.scene:
            return line is not None
        idx = line - self.hud.layer_line_start
        if 0 <= idx < len(self.scene.layers):
            self.scene.layers[idx][2] = not self.scene.layers[idx][2]
            self.dirty_hud = True
        return True

    # -- actions ---------------------------------------------------------------
    def ask_open(self) -> None:
        try:
            import tkinter as tk
            from tkinter import filedialog
            root = tk.Tk()
            root.withdraw()
            name = filedialog.askopenfilename(title="Open RX3 model", filetypes=[("RX3 models and stadium packs", "*.rx3 *.zip *.rar"), ("All files", "*.*")])
            root.destroy()
        except Exception as exc:  # tkinter missing or failing should not kill the viewer
            self.error = f"open dialog failed: {exc}"
            self.dirty_hud = True
            return
        if name:
            self.open(Path(name))

    def save_preview(self) -> None:
        """U: the current view (camera, visible layers, lightmap settings) rendered
        off-screen at PREVIEW_SIZE into --preview-out, the stadium's preview image
        (StadiumGBD/render/thumbnail/stadium/<pack>.<ext>). The window keeps its size."""
        out = Path(self.args.preview_out)
        try:
            image = render_offscreen(self.renderer, self.scene, self.camera, *PREVIEW_SIZE)
            save_preview_image(image, out)
            self.preview_note = f"saved {out.name}"
            print("preview saved:", out)
        except Exception as exc:   # a failed save must not close the viewer
            self.preview_note = f"preview not saved: {exc}"
        gl.glBindFramebuffer(gl.FRAMEBUFFER, 0)
        self.dirty_hud = True

    def screenshot(self, width: int, height: int) -> Path:
        out_dir = Path(self.args.screenshot_dir) if self.args.screenshot_dir else Path.cwd() / "rx3_screenshots"
        out_dir.mkdir(parents=True, exist_ok=True)
        stem = self.scene.geometry_path.stem if self.scene else "empty"
        path = out_dir / f"{stem}_{time.strftime('%Y%m%d_%H%M%S')}.png"
        save_framebuffer(path, width, height)
        return path

    # -- main loop ---------------------------------------------------------------
    def run(self) -> None:
        pygame.init()
        flags = pygame.OPENGL | pygame.DOUBLEBUF | pygame.RESIZABLE
        if self.args.selftest:
            flags |= pygame.HIDDEN
        size = (1440, 860)
        self.window = create_gl_window(size, flags, multisample=True)
        self.size = size
        gl.load()
        self.renderer = Renderer()
        self.hud = Hud()
        pygame.display.set_caption("RX3 Viewer")
        print("OpenGL:", gl.glGetString(gl.RENDERER).decode(errors="replace"), gl.glGetString(gl.VERSION).decode(errors="replace"))
        if self.args.model:
            self.draw_loading(Path(self.args.model).name)
            self.open(Path(self.args.model), Path(self.args.textures) if self.args.textures else None)
        clock = pygame.time.Clock()
        dragging = None
        last = pygame.mouse.get_pos()
        running = True
        if self.args.selftest:
            self.refresh_hud()   # the script aims at real panel rows
        script = self.selftest_script() if self.args.selftest else []
        frame = 0
        while running:
            frame += 1
            if self.args.selftest:
                for ev in script.pop(0) if script else []:
                    pygame.event.post(ev)
                if not script and frame > 3:
                    running = False
            dt = clock.tick(120) / 1000.0
            for ev in pygame.event.get():
                if ev.type == pygame.QUIT:
                    running = False
                elif ev.type == pygame.VIDEORESIZE:
                    self.size = (max(200, ev.w), max(150, ev.h))
                elif ev.type == pygame.DROPFILE:
                    self.draw_loading(Path(ev.file).name)
                    self.open(Path(ev.file))
                elif ev.type == pygame.MOUSEBUTTONDOWN:
                    if ev.button == 1 and self.click_hud(*ev.pos):
                        continue
                    if ev.button in (1, 2, 3):
                        dragging = ev.button
                        last = ev.pos
                elif ev.type == pygame.MOUSEBUTTONUP:
                    if ev.button == dragging:
                        dragging = None
                elif ev.type == pygame.MOUSEWHEEL:
                    self.camera.zoom(ev.y)
                elif ev.type == pygame.MOUSEMOTION and dragging:
                    dx, dy = ev.pos[0] - last[0], ev.pos[1] - last[1]
                    last = ev.pos
                    if dragging == 1:
                        self.camera.orbit(dx, dy)
                    else:
                        self.camera.pan(dx, dy)
                elif ev.type == pygame.KEYDOWN:
                    running = self.on_key(ev.key) and running
            self.fly(dt)
            if self.dirty_hud:
                self.refresh_hud()
            w, h = self.size
            self.drawn = self.renderer.draw_scene(self.scene, self.camera, w, h)
            if self.hud.visible:
                self.renderer.draw_hud(self.hud.tex, *self.hud.size, w, h)
            pygame.display.flip()
        if self.args.selftest:
            s = self.scene
            print("selftest ok:", s.geometry_path.name if s else None, "| hidden layers:",
                  [l[0] for l in s.layers if not l[2]] if s else None, "| error:", self.error or None,
                  "| lm x%.1f wire %s mirror %s" % (self.renderer.lm_scale, self.renderer.wireframe, self.renderer.mirror),
                  "| pack models:", [l for l, _p in self.pack.models] if self.pack else None, "model", self.model_index,
                  "| supports behind:", s.supports_behind if s else None,
                  "| preview:", self.preview_note or None)
        if self.pack is not None:
            self.pack.cleanup()
        pygame.quit()

    def selftest_script(self):
        """Synthetic input for --selftest: one list of events per frame, run
        through the real event loop in a hidden window."""
        E = pygame.event.Event
        key = lambda k: [E(pygame.KEYDOWN, key=k, mod=0, unicode="", scancode=0)]
        row_y = 8 + self.hud.line_h * (self.hud.layer_line_start + 1) + 4 if self.scene else 40
        steps = [key(k) for k in (pygame.K_2, pygame.K_1, pygame.K_3, pygame.K_4, pygame.K_5, pygame.K_l, pygame.K_l,
                                  pygame.K_RIGHTBRACKET, pygame.K_LEFTBRACKET, pygame.K_t, pygame.K_t, pygame.K_v,
                                  pygame.K_m, pygame.K_m, pygame.K_h, pygame.K_h, pygame.K_f, pygame.K_b, pygame.K_b, pygame.K_u, pygame.K_g)]
        steps += [[E(pygame.MOUSEBUTTONDOWN, button=1, pos=(30, row_y))], [E(pygame.MOUSEBUTTONUP, button=1, pos=(30, row_y))],
                  [E(pygame.MOUSEBUTTONDOWN, button=1, pos=(700, 400))], [E(pygame.MOUSEMOTION, pos=(760, 420), rel=(60, 20), buttons=(1, 0, 0))],
                  [E(pygame.MOUSEBUTTONUP, button=1, pos=(760, 420))],
                  [E(pygame.MOUSEBUTTONDOWN, button=3, pos=(700, 400))], [E(pygame.MOUSEMOTION, pos=(680, 380), rel=(-20, -20), buttons=(0, 0, 1))],
                  [E(pygame.MOUSEBUTTONUP, button=3, pos=(680, 380))],
                  [E(pygame.MOUSEWHEEL, x=0, y=2, flipped=False)], [E(pygame.MOUSEWHEEL, x=0, y=-1, flipped=False)],
                  [E(pygame.VIDEORESIZE, w=1000, h=700, size=(1000, 700))]]
        if self.args.selftest_drop:
            steps.append([E(pygame.DROPFILE, file=self.args.selftest_drop)])
        steps.append([])
        return steps

    def draw_loading(self, name: str) -> None:
        self.error = ""
        self.hud.build([("RX3 Viewer", (240, 210, 120)), (f"loading {name} ...", (235, 235, 235))], 99)
        w, h = self.size
        self.renderer.draw_scene(None, self.camera, w, h)
        self.renderer.draw_hud(self.hud.tex, *self.hud.size, w, h)
        pygame.display.flip()

    def fly(self, dt: float) -> None:
        keys = pygame.key.get_pressed()
        fwd = (keys[pygame.K_w] - keys[pygame.K_s])
        right = (keys[pygame.K_d] - keys[pygame.K_a])
        up = (keys[pygame.K_e] - keys[pygame.K_q])
        if fwd or right or up:
            self.camera.fly(fwd, right, up, dt, bool(keys[pygame.K_LSHIFT] or keys[pygame.K_RSHIFT]))

    def on_key(self, key: int) -> bool:
        s = self.scene
        if key == pygame.K_ESCAPE:
            return False
        presets = {pygame.K_1: "broadcast", pygame.K_2: "top", pygame.K_3: "side", pygame.K_4: "end", pygame.K_5: "iso"}
        if key in presets and s:
            self.apply_preset(presets[key])
        elif key in (pygame.K_f, pygame.K_r) and s:
            self.apply_preset(self.default_view())
        elif key == pygame.K_l:
            self.renderer.use_lightmaps = not self.renderer.use_lightmaps
        elif key == pygame.K_LEFTBRACKET:
            self.renderer.lm_scale = max(0.2, self.renderer.lm_scale - 0.2)
        elif key == pygame.K_RIGHTBRACKET:
            self.renderer.lm_scale = min(6.0, self.renderer.lm_scale + 0.2)
        elif key == pygame.K_t:
            self.renderer.wireframe = not self.renderer.wireframe
        elif key == pygame.K_m:
            self.renderer.mirror = not self.renderer.mirror
            if s:
                self.apply_preset(self.default_view())
        elif key == pygame.K_g:
            self.next_model()
        elif key == pygame.K_u and s and self.args.preview_out and self.model_index == 0:
            self.save_preview()
        elif key == pygame.K_b and s:
            s.toggle_supports()
        elif key == pygame.K_v:
            self.next_variant()
        elif key == pygame.K_h:
            self.hud.visible = not self.hud.visible
        elif key == pygame.K_o:
            self.ask_open()
        elif key == pygame.K_p:
            path = self.screenshot(*self.size)
            print("screenshot:", path)
        self.dirty_hud = True
        return True


def zipfile_error_types():
    import zipfile
    return zipfile.BadZipFile


def struct_error_types():
    import struct
    return struct.error


def create_gl_window(size, flags, multisample: bool):
    pygame.display.gl_set_attribute(pygame.GL_CONTEXT_MAJOR_VERSION, 3)
    pygame.display.gl_set_attribute(pygame.GL_CONTEXT_MINOR_VERSION, 3)
    pygame.display.gl_set_attribute(pygame.GL_CONTEXT_PROFILE_MASK, pygame.GL_CONTEXT_PROFILE_CORE)
    pygame.display.gl_set_attribute(pygame.GL_DEPTH_SIZE, 24)
    if multisample:
        pygame.display.gl_set_attribute(pygame.GL_MULTISAMPLEBUFFERS, 1)
        pygame.display.gl_set_attribute(pygame.GL_MULTISAMPLESAMPLES, 4)
    try:
        return pygame.display.set_mode(size, flags)
    except pygame.error:
        if not multisample:
            raise
        pygame.display.gl_set_attribute(pygame.GL_MULTISAMPLEBUFFERS, 0)
        pygame.display.gl_set_attribute(pygame.GL_MULTISAMPLESAMPLES, 0)
        return pygame.display.set_mode(size, flags)


def save_framebuffer(path: Path, width: int, height: int) -> None:
    from PIL import Image
    buf = (ctypes.c_ubyte * (width * height * 4))()
    gl.glPixelStorei(gl.PACK_ALIGNMENT, 1)
    gl.glReadPixels(0, 0, width, height, gl.RGBA, gl.UNSIGNED_BYTE, ctypes.addressof(buf))
    img = Image.frombuffer("RGBA", (width, height), bytes(buf), "raw", "RGBA", 0, -1)
    img.convert("RGB").save(path)


PREVIEW_SIZE = (960, 540)   # 16:9, like the stadium preview boxes; ~100 KB as JPEG


def make_offscreen(width: int, height: int) -> list[int]:
    """Bind a colour+depth framebuffer of that size; returns [fbo, colour, depth]
    for free_offscreen. Raises RuntimeError if the driver refuses it."""
    fbo = gl.gen(gl.glGenFramebuffers)
    gl.glBindFramebuffer(gl.FRAMEBUFFER, fbo)
    color = gl.gen(gl.glGenRenderbuffers)
    gl.glBindRenderbuffer(gl.RENDERBUFFER, color)
    gl.glRenderbufferStorage(gl.RENDERBUFFER, gl.RGBA8, width, height)
    gl.glFramebufferRenderbuffer(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.RENDERBUFFER, color)
    depth = gl.gen(gl.glGenRenderbuffers)
    gl.glBindRenderbuffer(gl.RENDERBUFFER, depth)
    gl.glRenderbufferStorage(gl.RENDERBUFFER, gl.DEPTH_COMPONENT24, width, height)
    gl.glFramebufferRenderbuffer(gl.FRAMEBUFFER, gl.DEPTH_ATTACHMENT, gl.RENDERBUFFER, depth)
    if gl.glCheckFramebufferStatus(gl.FRAMEBUFFER) != gl.FRAMEBUFFER_COMPLETE:
        free_offscreen([fbo, color, depth])
        raise RuntimeError("framebuffer incomplete")
    return [fbo, color, depth]


def free_offscreen(handles: list[int]) -> None:
    gl.glBindFramebuffer(gl.FRAMEBUFFER, 0)
    fbo, color, depth = handles
    gl.delete(gl.glDeleteRenderbuffers, color)
    gl.delete(gl.glDeleteRenderbuffers, depth)
    gl.delete(gl.glDeleteFramebuffers, fbo)


def render_offscreen(renderer: "Renderer", scene: "Scene", camera: "Camera", width: int, height: int):
    """One frame of `scene` as seen by `camera`, as a PIL RGB image."""
    from PIL import Image
    handles = make_offscreen(width, height)
    try:
        renderer.draw_scene(scene, camera, width, height)
        gl.glFinish()
        buf = (ctypes.c_ubyte * (width * height * 4))()
        gl.glPixelStorei(gl.PACK_ALIGNMENT, 1)
        gl.glReadPixels(0, 0, width, height, gl.RGBA, gl.UNSIGNED_BYTE, ctypes.addressof(buf))
        return Image.frombuffer("RGBA", (width, height), bytes(buf), "raw", "RGBA", 0, -1).convert("RGB")
    finally:
        free_offscreen(handles)


_PIL_FORMATS = {".jpg": "JPEG", ".jpeg": "JPEG", ".jepg": "JPEG", ".png": "PNG"}


def save_preview_image(image, path: Path) -> None:
    """Write through a temp file then replace, so a cancelled run never leaves a
    half-written preview the server would try to show."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fmt = _PIL_FORMATS.get(path.suffix.lower(), "JPEG")
    tmp = path.with_name(path.name + ".tmp")
    image.save(tmp, fmt, **({"quality": 90} if fmt == "JPEG" else {}))
    os.replace(tmp, path)


def _emit(**event) -> None:
    """One JSON line on stdout for the server's progress dialog (same shape as
    the 32-bit workers: {"t": "start"|"progress"|"done"|"error", ...}).
    ASCII only (non-ASCII pack names as \\u escapes): the frozen exe's piped
    stdout is cp1252 whatever PYTHONIOENCODING says, and a Turkish dotless i
    in a pack name ended the whole run with UnicodeEncodeError (2026-12-11)."""
    import json
    out = sys.stdout
    if out is None:
        return
    out.write(json.dumps(event, ensure_ascii=True) + "\n")
    out.flush()


def batch_previews(args) -> int:
    """--batch-previews <StadiumGBD>: render every stadium pack's default
    (broadcast) view into StadiumGBD/render/thumbnail/stadium/<pack>.jpg, the
    folder resolve_stadium_preview_path reads. Packs that already have a
    preview (any accepted extension, e.g. an author's .png) are skipped unless
    --overwrite, which then rewrites that same file. Only model.rx3 and
    texture_day.rx3 leave an archive, into a temp folder deleted after each pack."""
    from .file_tools import discover_stadium_names, resolve_stadium_preview_path, stadium_preview_dir
    root = Path(args.batch_previews)
    names = discover_stadium_names(root)
    if args.only_stadium:
        names = [n for n in names if n.casefold() == args.only_stadium.strip().casefold()]
    if args.names_file:
        # the dialog's ticked stadiums, one per line (a file: hundreds of names
        # would not fit Windows' 32 K command line)
        wanted = {line.strip().casefold() for line in Path(args.names_file).read_text(encoding="utf-8").splitlines() if line.strip()}
        names = [n for n in names if n.casefold() in wanted]
    out_dir = stadium_preview_dir(root)
    temp_root = Path(args.temp_dir) if args.temp_dir else None
    _emit(t="start", total=len(names), out_dir=str(out_dir))
    pygame.init()
    create_gl_window((64, 64), pygame.OPENGL | pygame.HIDDEN, multisample=False)
    gl.load()
    renderer = Renderer()
    made = skipped = failed = 0
    for index, name in enumerate(names, start=1):
        existing = resolve_stadium_preview_path(root, name)
        if existing is not None and not args.overwrite:
            skipped += 1
            _emit(t="progress", i=index, total=len(names), name=name, status="skip")
            continue
        source = _stadium_pack_source(root, name)
        pack = scene = None
        t0 = time.perf_counter()
        try:
            if source is None:
                raise packs.PackError("pack not found")
            pack = packs.open_path(source, temp_root=temp_root, wanted=packs.preview_member, prefix="rx3batch_")
            model = next((p for label, p in pack.models if label == "stadium"), None)
            if model is None:
                raise packs.NoModelError("no model.rx3")
            variants = texture_candidates(model)
            day = next((p for label, p in variants if "day" in label or label.startswith("1")), None)
            if day is None:
                raise packs.NoModelError("no texture_day.rx3")
            scene = Scene(model, day, variants)
            show_sky(scene)
            camera = Camera()
            camera.preset("thumbnail" if scene.pitch_box else "iso", scene.lo, scene.hi, scene.pitch_box)
            target = existing if existing is not None else out_dir / f"{name}.jpg"
            save_preview_image(render_offscreen(renderer, scene, camera, *PREVIEW_SIZE), target)
            made += 1
            _emit(t="progress", i=index, total=len(names), name=name, status="ok",
                  seconds=round(time.perf_counter() - t0, 2))
        except packs.NoModelError as exc:
            # not a Server 16 stadium pack (model.rx3 + texture_day.rx3), e.g. one
            # under FIFA's own names (stadium_474.rx3): the dialog says so apart
            failed += 1
            _emit(t="progress", i=index, total=len(names), name=name, status="error", reason="format",
                  error=str(exc)[:200])
        except Exception as exc:   # one broken pack must not stop the run
            failed += 1
            _emit(t="progress", i=index, total=len(names), name=name, status="error", error=str(exc)[:200])
        finally:
            if scene is not None:
                scene.release()
            if pack is not None:
                pack.cleanup()
    _emit(t="done", made=made, skipped=skipped, failed=failed)
    pygame.quit()
    return 0


def _stadium_pack_source(root: Path, name: str) -> Path | None:
    """Folder or .zip/.rar behind a discover_stadium_names() entry."""
    folder = root / name
    if folder.is_dir():
        return folder
    for suffix in packs.ARCHIVE_SUFFIXES:
        archive = root / f"{name}{suffix}"
        if archive.is_file():
            return archive
    wanted = name.casefold()
    for item in root.iterdir():
        if item.is_file() and item.suffix.lower() in packs.ARCHIVE_SUFFIXES and item.stem.casefold() == wanted:
            return item
    return None


# ---------------------------------------------------------------------------
def snapshot(args) -> int:
    """Render one view into an off-screen framebuffer and save it as PNG (no
    visible window) -- for checks and, later, for thumbnails in Server 16."""
    width, height = (int(v) for v in args.size.lower().split("x"))
    pygame.init()
    create_gl_window((64, 64), pygame.OPENGL | pygame.HIDDEN, multisample=False)
    gl.load()
    fbo = gl.gen(gl.glGenFramebuffers)
    gl.glBindFramebuffer(gl.FRAMEBUFFER, fbo)
    color = gl.gen(gl.glGenRenderbuffers)
    gl.glBindRenderbuffer(gl.RENDERBUFFER, color)
    gl.glRenderbufferStorage(gl.RENDERBUFFER, gl.RGBA8, width, height)
    gl.glFramebufferRenderbuffer(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.RENDERBUFFER, color)
    depth = gl.gen(gl.glGenRenderbuffers)
    gl.glBindRenderbuffer(gl.RENDERBUFFER, depth)
    gl.glRenderbufferStorage(gl.RENDERBUFFER, gl.DEPTH_COMPONENT24, width, height)
    gl.glFramebufferRenderbuffer(gl.FRAMEBUFFER, gl.DEPTH_ATTACHMENT, gl.RENDERBUFFER, depth)
    if gl.glCheckFramebufferStatus(gl.FRAMEBUFFER) != gl.FRAMEBUFFER_COMPLETE:
        print("framebuffer incomplete", file=sys.stderr)
        return 1
    app = App(args)
    app.renderer = Renderer()
    app.renderer.use_lightmaps = not args.no_lightmap
    app.renderer.mirror = args.mirror
    if args.lm_scale:
        app.renderer.lm_scale = args.lm_scale
    pygame.display.set_caption = lambda *_a: None
    app.open(Path(args.model), Path(args.textures) if args.textures else None)
    if app.pack and 0 < args.model_index < len(app.pack.models):
        app.model_index = args.model_index
        app.load_model()
    if not app.scene:
        print(app.error, file=sys.stderr)
        if app.pack is not None:
            app.pack.cleanup()
        return 1
    if args.supports_on_line and app.scene.supports_behind:
        app.scene.toggle_supports()
    if args.show_sky:
        for layer in app.scene.layers:
            layer[2] = True
    if args.only:
        wanted = [w.lower() for w in args.only.split(",")]
        for layer in app.scene.layers:
            layer[2] = any(w in layer[0].lower() for w in wanted)
    app.apply_preset(args.view or app.default_view())
    if args.mesh is not None:
        # one mesh alone, framed on its own box (debugging close-ups)
        rx = app.scene.rx3
        hits = [(L.name, item, box) for L in rx.layers for item, box in zip(L.items, L.item_boxes) if item[0] == args.mesh]
        if hits:
            app.scene.layers = [[hits[0][0], [hits[0][1]], True]]
            app.camera.preset(args.view or "iso", *hits[0][2])
            mi = hits[0][1][1]
            mat = rx.materials[mi] if 0 <= mi < len(rx.materials) else None
            print(f"mesh {args.mesh}: layer {hits[0][0]}, {rx.meshes[args.mesh].name[:70]}, "
                  f"shader {mat.shader if mat else None}, {mat.bindings if mat else {}}")
    elif args.only and args.view:
        # frame the shown layers only (close-ups of props, adboards...)
        boxes = [L.bbox for L in app.scene.rx3.layers
                 if L.bbox and any(w in L.name.lower() for w in wanted)]
        if boxes:
            lo = [min(bx[0][i] for bx in boxes) for i in range(3)]
            hi = [max(bx[1][i] for bx in boxes) for i in range(3)]
            app.camera.preset(args.view, lo, hi)
    if args.yaw is not None:
        app.camera.yaw = math.radians(args.yaw)
    if args.pitch is not None:
        app.camera.pitch = math.radians(args.pitch)
    if args.zoom:
        app.camera.distance /= args.zoom
    app.renderer.draw_scene(app.scene, app.camera, width, height)
    if args.hud:
        app.hud = Hud()
        app.refresh_hud()
        app.renderer.draw_hud(app.hud.tex, *app.hud.size, width, height)
    gl.glFinish()
    save_framebuffer(Path(args.snapshot), width, height)
    if app.pack is not None:
        app.pack.cleanup()
    s = app.scene
    if app.pack and len(app.pack.models) > 1:
        print("pack models:", [label for label, _p in app.pack.models])
    print(f"{s.geometry_path.name}: {len(s.rx3.meshes)} meshes, {s.triangles:,} tris, {s.texture_note}, "
          f"loaded in {s.load_seconds:.2f}s -> {args.snapshot}")
    pygame.quit()
    return 0


def _utf8_console() -> None:
    """stdout/stderr as UTF-8 (errors replaced): in the frozen exe they are
    pipes in the ANSI code page, and a print of a pack path with a character
    outside it (dotless i, Cyrillic...) must never end the viewer."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def main(argv=None) -> int:
    _utf8_console()
    p = argparse.ArgumentParser(description="3D preview of FIFA 16 .rx3 models (stadiums, goalposts, ...)")
    p.add_argument("model", nargs="?", help="geometry .rx3 (or its _textures.rx3), a stadium pack folder, or a pack .zip/.rar")
    p.add_argument("--textures", help="textures .rx3 to use instead of the one found next to the model")
    p.add_argument("--variant", help="texture variant to start with: day / night (or 1 / 3)")
    p.add_argument("--model-index", type=int, default=0, help="which model of a pack to show (0 = stadium)")
    p.add_argument("--snapshot", help="render once off-screen into this PNG and exit")
    p.add_argument("--size", default="1280x720")
    p.add_argument("--view", choices=["iso", "top", "broadcast", "side", "end"], help="default: broadcast for stadiums, iso otherwise")
    p.add_argument("--yaw", type=float)
    p.add_argument("--pitch", type=float)
    p.add_argument("--zoom", type=float)
    p.add_argument("--no-lightmap", action="store_true")
    p.add_argument("--mirror", action="store_true", help="mirror X (debug)")
    p.add_argument("--lm-scale", type=float)
    p.add_argument("--show-sky", action="store_true")
    p.add_argument("--supports-on-line", action="store_true", help="goalposts: keep the net supports as stored (bind pose)")
    p.add_argument("--mesh", type=int, help="snapshot: show only this mesh index, framed on it")
    p.add_argument("--only", help="snapshot: comma-separated layer name fragments to show")
    p.add_argument("--hud", action="store_true", help="snapshot: draw the side panel too")
    p.add_argument("--support-textures", help="goalposts: net support textures (a GoalpostColor pack's .rx3)")
    p.add_argument("--title", help="window title")
    p.add_argument("--temp-dir", help="where pack archives are extracted (deleted afterwards)")
    p.add_argument("--screenshot-dir", help="where P saves screenshots")
    p.add_argument("--preview-out", help="stadium preview image U writes (the server passes the pack's preview path)")
    p.add_argument("--batch-previews", metavar="STADIUMGBD", help="render a preview image for every stadium pack and exit")
    p.add_argument("--overwrite", action="store_true", help="batch: also replace existing previews")
    p.add_argument("--only-stadium", help="batch: just this stadium pack")
    p.add_argument("--names-file", help="batch: UTF-8 file with the stadium packs to render, one per line")
    p.add_argument("--selftest", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--selftest-drop", help=argparse.SUPPRESS)
    args = p.parse_args(argv)
    if args.batch_previews:
        return batch_previews(args)
    if args.snapshot:
        if not args.model:
            p.error("--snapshot needs a model")
        return snapshot(args)
    App(args).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
