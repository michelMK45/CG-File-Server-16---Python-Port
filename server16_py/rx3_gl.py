"""Minimal OpenGL 3.3 core bindings through ctypes (Windows only, no PyOpenGL).

GL 1.1 entry points come straight from opengl32.dll; everything newer is
resolved with wglGetProcAddress, which needs a current context -- call
`load()` after the window (pygame OPENGL display) exists.
"""
from __future__ import annotations

import ctypes
from ctypes import POINTER, c_char, c_char_p, c_float, c_int, c_size_t, c_ssize_t, c_uint, c_void_p

_gl = ctypes.WinDLL("opengl32")
_wglGetProcAddress = _gl.wglGetProcAddress
_wglGetProcAddress.restype = c_void_p
_wglGetProcAddress.argtypes = [c_char_p]

GLenum = c_uint
GLuint = c_uint
GLint = c_int
GLsizei = c_int
GLfloat = c_float
GLboolean = ctypes.c_ubyte
GLbitfield = c_uint

# constants
COLOR_BUFFER_BIT = 0x4000
DEPTH_BUFFER_BIT = 0x0100
DEPTH_TEST = 0x0B71
CULL_FACE = 0x0B44
BLEND = 0x0BE2
LEQUAL = 0x0203
LESS = 0x0201
SRC_ALPHA = 0x0302
ONE_MINUS_SRC_ALPHA = 0x0303
FRONT_AND_BACK = 0x0408
LINE = 0x1B01
FILL = 0x1B02
TRIANGLES = 0x0004
TRIANGLE_STRIP = 0x0005
UNSIGNED_BYTE = 0x1401
UNSIGNED_SHORT = 0x1403
UNSIGNED_INT = 0x1405
FLOAT = 0x1406
HALF_FLOAT = 0x140B
TEXTURE_2D = 0x0DE1
TEXTURE0 = 0x84C0
TEXTURE_MIN_FILTER = 0x2801
TEXTURE_MAG_FILTER = 0x2800
TEXTURE_WRAP_S = 0x2802
TEXTURE_WRAP_T = 0x2803
TEXTURE_MAX_LEVEL = 0x813D
TEXTURE_MAX_ANISOTROPY = 0x84FE
LINEAR = 0x2601
LINEAR_MIPMAP_LINEAR = 0x2703
REPEAT = 0x2901
CLAMP_TO_EDGE = 0x812F
RGBA = 0x1908
RGBA8 = 0x8058
BGRA = 0x80E1
UNPACK_ALIGNMENT = 0x0CF5
PACK_ALIGNMENT = 0x0D05
COMPRESSED_RGBA_S3TC_DXT1 = 0x83F1
COMPRESSED_RGBA_S3TC_DXT3 = 0x83F2
COMPRESSED_RGBA_S3TC_DXT5 = 0x83F3
COMPRESSED_RG_RGTC2 = 0x8DBD
ARRAY_BUFFER = 0x8892
ELEMENT_ARRAY_BUFFER = 0x8893
STATIC_DRAW = 0x88E4
VERTEX_SHADER = 0x8B31
FRAGMENT_SHADER = 0x8B30
COMPILE_STATUS = 0x8B81
LINK_STATUS = 0x8B82
INFO_LOG_LENGTH = 0x8B84
FRAMEBUFFER = 0x8D40
RENDERBUFFER = 0x8D41
COLOR_ATTACHMENT0 = 0x8CE0
DEPTH_ATTACHMENT = 0x8D00
DEPTH_COMPONENT24 = 0x81A6
FRAMEBUFFER_COMPLETE = 0x8CD5
VENDOR = 0x1F00
RENDERER = 0x1F01
VERSION = 0x1F02
MULTISAMPLE = 0x809D


def _core(name, restype, *argtypes):
    fn = getattr(_gl, name)
    fn.restype = restype
    fn.argtypes = list(argtypes)
    return fn


glClearColor = _core("glClearColor", None, GLfloat, GLfloat, GLfloat, GLfloat)
glClear = _core("glClear", None, GLbitfield)
glEnable = _core("glEnable", None, GLenum)
glDisable = _core("glDisable", None, GLenum)
glViewport = _core("glViewport", None, GLint, GLint, GLsizei, GLsizei)
glDepthFunc = _core("glDepthFunc", None, GLenum)
glDepthMask = _core("glDepthMask", None, GLboolean)
glBlendFunc = _core("glBlendFunc", None, GLenum, GLenum)
glPolygonMode = _core("glPolygonMode", None, GLenum, GLenum)
glGetError = _core("glGetError", GLenum)
glGetString = _core("glGetString", c_char_p, GLenum)
glGenTextures = _core("glGenTextures", None, GLsizei, POINTER(GLuint))
glDeleteTextures = _core("glDeleteTextures", None, GLsizei, POINTER(GLuint))
glBindTexture = _core("glBindTexture", None, GLenum, GLuint)
glTexParameteri = _core("glTexParameteri", None, GLenum, GLenum, GLint)
glTexParameterf = _core("glTexParameterf", None, GLenum, GLenum, GLfloat)
glTexImage2D = _core("glTexImage2D", None, GLenum, GLint, GLint, GLsizei, GLsizei, GLint, GLenum, GLenum, c_void_p)
glPixelStorei = _core("glPixelStorei", None, GLenum, GLint)
glReadPixels = _core("glReadPixels", None, GLint, GLint, GLsizei, GLsizei, GLenum, GLenum, c_void_p)
glDrawElements = _core("glDrawElements", None, GLenum, GLsizei, GLenum, c_void_p)
glDrawArrays = _core("glDrawArrays", None, GLenum, GLint, GLsizei)
glFinish = _core("glFinish", None)


_EXT = {
    "glCreateShader": (GLuint, GLenum),
    "glShaderSource": (None, GLuint, GLsizei, POINTER(c_char_p), POINTER(GLint)),
    "glCompileShader": (None, GLuint),
    "glGetShaderiv": (None, GLuint, GLenum, POINTER(GLint)),
    "glGetShaderInfoLog": (None, GLuint, GLsizei, POINTER(GLsizei), POINTER(c_char)),
    "glDeleteShader": (None, GLuint),
    "glCreateProgram": (GLuint,),
    "glAttachShader": (None, GLuint, GLuint),
    "glBindAttribLocation": (None, GLuint, GLuint, c_char_p),
    "glLinkProgram": (None, GLuint),
    "glGetProgramiv": (None, GLuint, GLenum, POINTER(GLint)),
    "glGetProgramInfoLog": (None, GLuint, GLsizei, POINTER(GLsizei), POINTER(c_char)),
    "glUseProgram": (None, GLuint),
    "glDeleteProgram": (None, GLuint),
    "glGetUniformLocation": (GLint, GLuint, c_char_p),
    "glUniformMatrix4fv": (None, GLint, GLsizei, GLboolean, POINTER(GLfloat)),
    "glUniform1i": (None, GLint, GLint),
    "glUniform1f": (None, GLint, GLfloat),
    "glUniform3f": (None, GLint, GLfloat, GLfloat, GLfloat),
    "glUniform4f": (None, GLint, GLfloat, GLfloat, GLfloat, GLfloat),
    "glGenVertexArrays": (None, GLsizei, POINTER(GLuint)),
    "glDeleteVertexArrays": (None, GLsizei, POINTER(GLuint)),
    "glBindVertexArray": (None, GLuint),
    "glGenBuffers": (None, GLsizei, POINTER(GLuint)),
    "glDeleteBuffers": (None, GLsizei, POINTER(GLuint)),
    "glBindBuffer": (None, GLenum, GLuint),
    "glBufferData": (None, GLenum, c_ssize_t, c_void_p, GLenum),
    "glVertexAttribPointer": (None, GLuint, GLint, GLenum, GLboolean, GLsizei, c_void_p),
    "glVertexAttribIPointer": (None, GLuint, GLint, GLenum, GLsizei, c_void_p),
    "glEnableVertexAttribArray": (None, GLuint),
    "glDisableVertexAttribArray": (None, GLuint),
    "glVertexAttrib4f": (None, GLuint, GLfloat, GLfloat, GLfloat, GLfloat),
    "glVertexAttribI4ui": (None, GLuint, GLuint, GLuint, GLuint, GLuint),
    "glActiveTexture": (None, GLenum),
    "glCompressedTexImage2D": (None, GLenum, GLint, GLenum, GLsizei, GLsizei, GLint, GLsizei, c_void_p),
    "glGenerateMipmap": (None, GLenum),
    "glGenFramebuffers": (None, GLsizei, POINTER(GLuint)),
    "glDeleteFramebuffers": (None, GLsizei, POINTER(GLuint)),
    "glBindFramebuffer": (None, GLenum, GLuint),
    "glFramebufferTexture2D": (None, GLenum, GLenum, GLenum, GLuint, GLint),
    "glCheckFramebufferStatus": (GLenum, GLenum),
    "glGenRenderbuffers": (None, GLsizei, POINTER(GLuint)),
    "glDeleteRenderbuffers": (None, GLsizei, POINTER(GLuint)),
    "glBindRenderbuffer": (None, GLenum, GLuint),
    "glRenderbufferStorage": (None, GLenum, GLenum, GLsizei, GLsizei),
    "glFramebufferRenderbuffer": (None, GLenum, GLenum, GLenum, GLuint),
}


def load() -> None:
    """Resolve the post-1.1 entry points into this module's globals."""
    g = globals()
    for name, (restype, *argtypes) in _EXT.items():
        addr = _wglGetProcAddress(name.encode())
        if not addr or addr in (1, 2, 3, 0xFFFFFFFF, -1):
            raise RuntimeError(f"OpenGL function {name} unavailable (needs an OpenGL 3.3 driver)")
        g[name] = ctypes.WINFUNCTYPE(restype, *argtypes)(addr)


def gen(fn, n: int = 1) -> int:
    ids = (GLuint * n)()
    fn(n, ids)
    return ids[0]


def delete(fn, ident: int) -> None:
    ids = (GLuint * 1)(ident)
    fn(1, ids)


def mat4(values) -> ctypes.Array:
    return (GLfloat * 16)(*values)


def compile_program(vertex_src: str, fragment_src: str, attribs: dict[str, int]) -> int:
    def shader(kind, src):
        sid = glCreateShader(kind)
        buf = c_char_p(src.encode())
        glShaderSource(sid, 1, ctypes.byref(buf), None)
        glCompileShader(sid)
        ok = GLint()
        glGetShaderiv(sid, COMPILE_STATUS, ctypes.byref(ok))
        if not ok.value:
            log = ctypes.create_string_buffer(4096)
            glGetShaderInfoLog(sid, 4096, None, log)
            raise RuntimeError("shader compile failed:\n" + log.value.decode(errors="replace"))
        return sid

    vs = shader(VERTEX_SHADER, vertex_src)
    fs = shader(FRAGMENT_SHADER, fragment_src)
    prog = glCreateProgram()
    glAttachShader(prog, vs)
    glAttachShader(prog, fs)
    for name, loc in attribs.items():
        glBindAttribLocation(prog, loc, name.encode())
    glLinkProgram(prog)
    ok = GLint()
    glGetProgramiv(prog, LINK_STATUS, ctypes.byref(ok))
    if not ok.value:
        log = ctypes.create_string_buffer(4096)
        glGetProgramInfoLog(prog, 4096, None, log)
        raise RuntimeError("program link failed:\n" + log.value.decode(errors="replace"))
    glDeleteShader(vs)
    glDeleteShader(fs)
    return prog


def buffer_address(data: bytes) -> int:
    """Address of a bytes object's payload, so GL can read slices of a large
    file without Python copying them. The caller keeps `data` alive."""
    return ctypes.cast(c_char_p(data), c_void_p).value
