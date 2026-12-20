// rich_render.cpp - draws the Rich panel of SERVER16_Menu.asi over FIFA's R3 screen.
//
// Hook (as the F12 overlay's HookThread / HookedPresent, cgfs16_overlay.cpp):
//   Install (its own thread, started by the worker only when menu.txt says STYLE=rich) creates a device + swap
//   chain on a hidden 1x1 window and chains slot 8 (Present) of that probe table with present_chain::ChainSlot.
//   At the first hooked call FIFA's table is compared with the probe's (rich_hook::Decide) and logged; it is
//   never written: if it differs, our hook only runs because the hook in FIFA's slot forwarded the call to us,
//   and chaining that hook would make the two call each other forever. Every call forwards to the probe slot's
//   previous value. A per-thread depth counter keeps nested calls from drawing.
// Frames:
//   - First hooked frame: RmlUi is initialised on FIFA's device (font, context, the in-memory document). Success
//     publishes RichState.renderer_ready; any failure publishes RichState.failed. Never retried this session.
//   - Every frame: RichShouldDraw on a snapshot of RichState taken with TryEnterCriticalSection (the Present
//     thread never waits for CGFS16Call; a busy lock reuses the previous snapshot). False: nothing else happens
//     (no RmlUi Update/Render, no state swap).
//   - Drawing frames: the first one after the panel appears (the host's first RICH|tick, rich_core `shown`)
//     samples two backbuffer texels for the theme, and again once kThemeResampleMs later; the
//     document is updated only when row / key / size / theme changed; Update + Render run inside the plugin's own
//     ID3DDeviceContextState (ui_pipeline_state.h), so FIFA's whole D3D11 state is parked and comes back as it
//     was. Everything runs inside __try/__except with HRESULT checks: an exception, a failed HRESULT, a device
//     change or a runtime without ID3DDeviceContextState marks the renderer failed (logged once) and FIFA's
//     native menu takes over through the bridge (RICH|off / KEY -> OFF).
// Logging: one-time lines only ("[Rich] hook ...", "[Rich] font ...", "[Rich] theme ...", failures).

#include "rich_render.h"

#include <d3d11.h>
#include <dxgi.h>

#include <algorithm>
#include <climits>
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>

#include "../d3d_overlay/present_chain.h"
#include "../d3d_overlay/ui_pipeline_state.h"
#include "rich_font.h"
#include "rich_hook.h"
#include "rich_rml_dx11.h"
#include "rich_theme.h"

namespace rich {
namespace {

using PresentFn = HRESULT(WINAPI*)(IDXGISwapChain*, UINT, UINT);
constexpr int kPresentSlot = 8;

// Panel rect as fractions of the backbuffer: a first guess, to be adjusted from a live screenshot.
constexpr float kPanelLeft = 0.06f, kPanelTop = 0.17f, kPanelRight = 0.94f, kPanelBottom = 0.86f;
// Theme texels as fractions of the backbuffer: FIFA's header strip and the middle of its panel.
constexpr float kHeaderX = 0.50f, kHeaderY = 0.06f, kPanelX = 0.50f, kPanelY = 0.50f;
constexpr float kFontPxPerHeight = 0.030f;  // body font size = backbuffer height x this
// FIFA may still be fading the R3 screen in at the first drawn frame: the theme is sampled once more after this.
constexpr unsigned long long kThemeResampleMs = 500;

constexpr const char kDocument[] = R"(<rml>
<head>
<style>
body { display: block; position: absolute; font-family: rich; font-weight: normal; }
div { display: block; }
#header { padding: 0.5em 1em; font-size: 1.35em; }
#rows { padding: 0.8em 1em; }
.row { padding: 0.4em 0.8em; margin-bottom: 0.25em; }
#footer { position: absolute; left: 0; right: 0; bottom: 0; padding: 0.5em 1em; font-size: 0.8em; }
</style>
</head>
<body id="panel">
<div id="header">CG Server 16</div>
<div id="rows"><div class="row" id="row0">Marcador</div><div class="row" id="row1">Logo TV</div><div class="row" id="row2">Estadio</div></div>
<div id="footer">key 0</div>
</body>
</rml>)";

// ---- shared with the host ---------------------------------------------------------------------------------

CRITICAL_SECTION* g_lock = nullptr;
bridge::RichState* g_state = nullptr;
std::wstring g_game_dir;

// ---- hook (written by Install before the hook can run, then by the first hooked call only) ------------------

void** g_probe_vtbl = nullptr;
PresentFn g_next_probe = nullptr;
volatile LONG g_switched = 0;
thread_local int t_depth = 0;

// ---- render thread only (g_frame_lock: one drawing thread at a time) ----------------------------------------

CRITICAL_SECTION g_frame_lock;
enum class Init { NotYet, Ready, Failed };
Init g_init = Init::NotYet;
bool g_publish_ready = false, g_publish_failed = false;  // waiting for the menu lock

struct Snapshot {
    bool draw = false;
    int row = 0;
    int last_key = 0;
};
Snapshot g_snap;

ID3D11Device* g_dev = nullptr;  // FIFA's native device, one reference kept for the session
Rml::RenderInterface* g_ri = nullptr;
Rml::SystemInterface* g_si = nullptr;
Rml::Context* g_ctx = nullptr;
Rml::ElementDocument* g_doc = nullptr;
Rml::Element* g_header = nullptr;
Rml::Element* g_rows[bridge::kRichRows] = {};
Rml::Element* g_footer = nullptr;
std::vector<unsigned char> g_font;           // RmlUi keeps pointing into it: never freed
std::vector<unsigned char> g_font_fallback;  // segoeui.ttf when RmlUi rejects the game font; never freed
cgfs16::UiPipelineState g_ui;

bool g_was_drawing = false;
bool g_theme_resampled = false;               // second sample, kThemeResampleMs after the first drawn frame
unsigned long long g_first_draw_ms = 0;
rich_theme::Theme g_theme = rich_theme::Default();
int g_shown_row = -1;
int g_shown_key = INT_MIN;
int g_vp_w = 0, g_vp_h = 0;

// ---- helpers ------------------------------------------------------------------------------------------------

template <typename T>
struct ComRef {
    T* p = nullptr;
    ComRef() = default;
    ComRef(const ComRef&) = delete;
    ComRef& operator=(const ComRef&) = delete;
    ~ComRef() {
        if (p) p->Release();
    }
};

std::string Hex(rich_theme::Rgb c) {
    char buf[8];
    std::snprintf(buf, sizeof(buf), "#%02X%02X%02X", c.r, c.g, c.b);
    return buf;
}

rich_theme::Rgb TextOn(rich_theme::Rgb background) {
    return rich_theme::detail::Luminance(background) > 0.6 ? rich_theme::Rgb{0, 0, 0} : rich_theme::Rgb{255, 255, 255};
}

bool ReadFile(const std::wstring& path, std::vector<unsigned char>* out) {
    HANDLE h = CreateFileW(path.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr, OPEN_EXISTING,
                           FILE_ATTRIBUTE_NORMAL, nullptr);
    if (h == INVALID_HANDLE_VALUE) return false;
    LARGE_INTEGER size{};
    bool ok = GetFileSizeEx(h, &size) && size.QuadPart > 0 && size.QuadPart <= (64ll << 20);
    if (ok) {
        out->assign(static_cast<size_t>(size.QuadPart), 0);
        DWORD got = 0;
        ok = ::ReadFile(h, out->data(), static_cast<DWORD>(out->size()), &got, nullptr) && got == out->size();
    }
    CloseHandle(h);
    if (!ok) out->clear();
    return ok;
}

// TryEnter only: CGFS16Call may hold the lock while it reads menu files. Runs every hooked frame, so it also
// publishes last_frame_ms (RICH|open / tick answer off when the hook stops being reached).
void SyncShared() {
    if (!TryEnterCriticalSection(g_lock)) return;
    const unsigned long long now = GetTickCount64();
    g_state->last_frame_ms = now;
    if (g_publish_ready) g_state->renderer_ready = true;
    if (g_publish_failed) g_state->failed = true;
    g_publish_ready = g_publish_failed = false;
    g_snap.draw = g_init == Init::Ready && bridge::RichShouldDraw(*g_state, now);
    g_snap.row = g_state->row;
    g_snap.last_key = g_state->last_key;
    LeaveCriticalSection(g_lock);
}

void Fail(const char* where, DWORD code, HRESULT hr) {
    if (code)
        Log("[Rich] renderer failed (%s): exception 0x%08lX; native menu from now on", where, code);
    else
        Log("[Rich] renderer failed (%s): hr=0x%08lX; native menu from now on", where, static_cast<unsigned long>(hr));
    g_init = Init::Failed;
    g_publish_ready = false;
    g_publish_failed = true;
    g_snap.draw = false;
}

// Device + context of the swap chain, resolved to the native pair as the overlay does (ReShade 0.16 wraps the
// context). Both refs owned by the caller.
HRESULT NativeDeviceContext(IDXGISwapChain* sc, ID3D11Device** dev, ID3D11DeviceContext** ctx) {
    *dev = nullptr;
    *ctx = nullptr;
    const HRESULT hr = sc->GetDevice(__uuidof(ID3D11Device), reinterpret_cast<void**>(dev));
    if (FAILED(hr) || !*dev) return FAILED(hr) ? hr : E_POINTER;
    (*dev)->GetImmediateContext(ctx);
    if (!*ctx) return E_POINTER;
    cgfs16::UseNativeDeviceContext(*dev, *ctx);
    return S_OK;
}

// ---- document -----------------------------------------------------------------------------------------------

void ApplyTheme() {
    g_doc->SetProperty("background-color", Hex(g_theme.panel));
    g_doc->SetProperty("color", Hex(g_theme.text));
    g_header->SetProperty("background-color", Hex(g_theme.header));
    g_header->SetProperty("color", Hex(TextOn(g_theme.header)));
    g_footer->SetProperty("color", Hex(g_theme.text));
    g_shown_row = -1;  // row colours follow the theme
}

void ApplyRow(int row) {
    for (int i = 0; i < bridge::kRichRows; ++i) {
        const bool on = i == row;
        g_rows[i]->SetProperty("background-color", on ? Hex(g_theme.highlight) : std::string("transparent"));
        g_rows[i]->SetProperty("color", Hex(on ? TextOn(g_theme.highlight) : g_theme.text));
    }
    g_shown_row = row;
}

void ApplyLayout(int w, int h) {
    const int left = static_cast<int>(w * kPanelLeft), top = static_cast<int>(h * kPanelTop);
    const int right = static_cast<int>(w * kPanelRight), bottom = static_cast<int>(h * kPanelBottom);
    char buf[32];
    std::snprintf(buf, sizeof(buf), "%dpx", left);
    g_doc->SetProperty("left", buf);
    std::snprintf(buf, sizeof(buf), "%dpx", top);
    g_doc->SetProperty("top", buf);
    std::snprintf(buf, sizeof(buf), "%dpx", right - left);
    g_doc->SetProperty("width", buf);
    std::snprintf(buf, sizeof(buf), "%dpx", bottom - top);
    g_doc->SetProperty("height", buf);
    std::snprintf(buf, sizeof(buf), "%.1fpx", h * kFontPxPerHeight);
    g_doc->SetProperty("font-size", buf);
    g_vp_w = w;
    g_vp_h = h;
    Log("[Rich] panel rect %d,%d-%d,%d on backbuffer %dx%d", left, top, right, bottom, w, h);
}

// ---- init (first hooked frame) ------------------------------------------------------------------------------

const char* InitRml(IDXGISwapChain* sc, HRESULT* hr) {
    ID3D11Device* dev = nullptr;
    ID3D11DeviceContext* ctx = nullptr;
    *hr = NativeDeviceContext(sc, &dev, &ctx);
    if (ctx) ctx->Release();
    if (FAILED(*hr)) {
        if (dev) dev->Release();
        return "GetDevice";
    }
    g_dev = dev;  // kept

    DXGI_SWAP_CHAIN_DESC scd = {};
    *hr = sc->GetDesc(&scd);
    if (FAILED(*hr)) return "GetDesc";
    const int w = static_cast<int>(scd.BufferDesc.Width), h = static_cast<int>(scd.BufferDesc.Height);
    if (w <= 0 || h <= 0) {
        *hr = E_INVALIDARG;
        return "backbuffer size";
    }

    const std::wstring game_font = g_game_dir + L"\\data\\ui\\fonts\\eahelveticaneuemed-mod.ttf";
    const std::wstring system_font = L"C:\\Windows\\Fonts\\segoeui.ttf";

    g_ri = CreateRenderInterface(dev);
    if (!g_ri) {
        *hr = E_FAIL;
        return "RmlUi render interface (shaders / pipeline objects)";
    }
    g_si = CreateSystemInterface();
    Rml::SetSystemInterface(g_si);
    Rml::SetRenderInterface(g_ri);
    if (!Rml::Initialise()) {
        *hr = E_FAIL;
        return "Rml::Initialise";
    }
    // Game font first; one RmlUi rejects (modded in FIP) falls back to segoeui.ttf (rich_font.h). Each file has
    // its own buffer: RmlUi keeps pointing into the one it accepted.
    const std::wstring* paths[2] = {&game_font, &system_font};
    std::vector<unsigned char>* buffers[2] = {&g_font, &g_font_fallback};
    const rich_font::Result font = rich_font::Choose(
        [&](int i) { return ReadFile(*paths[i], buffers[i]); },
        [&](int i) {
            return Rml::LoadFontFace(Rml::Span<const Rml::byte>(buffers[i]->data(), buffers[i]->size()), "rich",
                                     Rml::Style::FontStyle::Normal, Rml::Style::FontWeight::Normal);
        });
    switch (font) {
    case rich_font::Result::Game:
        Log("[Rich] font %ls (game)", game_font.c_str());
        break;
    case rich_font::Result::SystemGameUnreadable:
        Log("[Rich] font %ls (fallback: %ls not readable)", system_font.c_str(), game_font.c_str());
        break;
    case rich_font::Result::SystemAfterGameRejected:
        Log("[Rich] font %ls (fallback: RmlUi rejected %ls)", system_font.c_str(), game_font.c_str());
        break;
    case rich_font::Result::GameRejectedSystemUnreadable:
        Log("[Rich] font: RmlUi rejected %ls and %ls is not readable", game_font.c_str(), system_font.c_str());
        break;
    case rich_font::Result::NoneReadable:
        Log("[Rich] font: neither %ls nor %ls is readable", game_font.c_str(), system_font.c_str());
        break;
    case rich_font::Result::Failed:
        Log("[Rich] font: RmlUi rejected every readable font (%ls, %ls)", game_font.c_str(), system_font.c_str());
        break;
    }
    if (!rich_font::Ok(font)) {
        *hr = E_FAIL;
        return "Rml::LoadFontFace";
    }
    g_ctx = Rml::CreateContext("rich", Rml::Vector2i(w, h));
    if (!g_ctx) {
        *hr = E_FAIL;
        return "Rml::CreateContext";
    }
    g_doc = g_ctx->LoadDocumentFromMemory(kDocument, "[rich panel]");
    if (!g_doc) {
        *hr = E_FAIL;
        return "LoadDocumentFromMemory";
    }
    g_header = g_doc->GetElementById("header");
    g_footer = g_doc->GetElementById("footer");
    for (int i = 0; i < bridge::kRichRows; ++i) {
        char id[8];
        std::snprintf(id, sizeof(id), "row%d", i);
        g_rows[i] = g_doc->GetElementById(id);
        if (!g_rows[i]) g_header = nullptr;
    }
    if (!g_header || !g_footer) {
        *hr = E_FAIL;
        return "document elements";
    }
    ApplyTheme();
    ApplyLayout(w, h);
    g_doc->Show(Rml::ModalFlag::None, Rml::FocusFlag::None);
    Log("[Rich] renderer ready: RmlUi on FIFA's device %p, backbuffer %dx%d fmt=%d", static_cast<void*>(dev), w, h,
        static_cast<int>(scd.BufferDesc.Format));
    return nullptr;
}

// ---- drawing ------------------------------------------------------------------------------------------------

// Two texels (header, panel) copied through a 2x1 staging texture; formats FromPixels cannot read, and
// multisampled backbuffers, keep Default().
HRESULT SampleTheme(ID3D11Device* dev, ID3D11DeviceContext* ctx, ID3D11Texture2D* bb, const D3D11_TEXTURE2D_DESC& d) {
    unsigned char px[8] = {};
    const DXGI_FORMAT fmt = d.Format;
    const bool readable = d.SampleDesc.Count == 1 && rich_theme::FromPixels(fmt, px, px + 4).sampled;
    if (readable) {
        D3D11_TEXTURE2D_DESC sd = {};
        sd.Width = 2;
        sd.Height = 1;
        sd.MipLevels = 1;
        sd.ArraySize = 1;
        sd.Format = fmt;
        sd.SampleDesc.Count = 1;
        sd.Usage = D3D11_USAGE_STAGING;
        sd.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
        ComRef<ID3D11Texture2D> staging;
        HRESULT hr = dev->CreateTexture2D(&sd, nullptr, &staging.p);
        if (FAILED(hr)) return hr;
        auto box = [&](float fx, float fy) {
            D3D11_BOX b = {};
            b.left = (std::min)(static_cast<UINT>(d.Width * fx), d.Width - 1);
            b.top = (std::min)(static_cast<UINT>(d.Height * fy), d.Height - 1);
            b.right = b.left + 1;
            b.bottom = b.top + 1;
            b.front = 0;
            b.back = 1;
            return b;
        };
        const D3D11_BOX header = box(kHeaderX, kHeaderY), panel = box(kPanelX, kPanelY);
        ctx->CopySubresourceRegion(staging.p, 0, 0, 0, 0, bb, 0, &header);
        ctx->CopySubresourceRegion(staging.p, 0, 1, 0, 0, bb, 0, &panel);
        D3D11_MAPPED_SUBRESOURCE m = {};
        hr = ctx->Map(staging.p, 0, D3D11_MAP_READ, 0, &m);
        if (FAILED(hr)) return hr;
        std::memcpy(px, m.pData, sizeof(px));
        ctx->Unmap(staging.p, 0);
    }
    g_theme = rich_theme::FromPixels(fmt, px, px + 4);
    Log("[Rich] theme fmt=%d header=%s panel=%s sampled=%d", static_cast<int>(fmt), Hex(g_theme.header).c_str(),
        Hex(g_theme.panel).c_str(), g_theme.sampled ? 1 : 0);
    ApplyTheme();
    return S_OK;
}

struct FrameGuard {  // runs on return and on SEH unwinding (/EHa)
    bool began = false;
    ~FrameGuard() {
        if (g_ui.active) g_ui.leave();
        if (began) EndFrame(g_ri);
    }
};

const char* DrawFrame(IDXGISwapChain* sc, const Snapshot& snap, HRESULT* hr) {
    ComRef<ID3D11Device> dev;
    ComRef<ID3D11DeviceContext> ctx;
    *hr = NativeDeviceContext(sc, &dev.p, &ctx.p);
    if (FAILED(*hr)) return "GetDevice";
    if (dev.p != g_dev) {
        *hr = E_FAIL;
        return "FIFA's device changed";
    }
    ComRef<ID3D11Texture2D> bb;
    *hr = sc->GetBuffer(0, __uuidof(ID3D11Texture2D), reinterpret_cast<void**>(&bb.p));
    if (FAILED(*hr)) return "GetBuffer";
    D3D11_TEXTURE2D_DESC bbd = {};
    bb.p->GetDesc(&bbd);
    const int w = static_cast<int>(bbd.Width), h = static_cast<int>(bbd.Height);

    if (!g_was_drawing) {  // first drawn frame after the panel appeared: FIFA's own colours, before we draw
        *hr = SampleTheme(dev.p, ctx.p, bb.p, bbd);
        if (FAILED(*hr)) return "theme sample";
        g_was_drawing = true;
        g_theme_resampled = false;
        g_first_draw_ms = GetTickCount64();
    } else if (!g_theme_resampled && GetTickCount64() - g_first_draw_ms >= kThemeResampleMs) {
        g_theme_resampled = true;  // once more, after FIFA's fade-in (both lines logged)
        *hr = SampleTheme(dev.p, ctx.p, bb.p, bbd);
        if (FAILED(*hr)) return "theme resample";
    }

    FrameGuard guard;
    BeginFrame(g_ri, dev.p, ctx.p, static_cast<float>(w), static_cast<float>(h));
    guard.began = true;
    if (w != g_vp_w || h != g_vp_h) {
        g_ctx->SetDimensions(Rml::Vector2i(w, h));
        ApplyLayout(w, h);
    }
    if (snap.row != g_shown_row) ApplyRow(snap.row);
    if (snap.last_key != g_shown_key) {
        char text[32];
        std::snprintf(text, sizeof(text), "key %d", snap.last_key);
        g_footer->SetInnerRML(text);
        g_shown_key = snap.last_key;
    }
    g_ctx->Update();

    ComRef<ID3D11RenderTargetView> rtv;
    *hr = dev.p->CreateRenderTargetView(bb.p, nullptr, &rtv.p);
    if (FAILED(*hr)) return "CreateRenderTargetView";
    if (!g_ui.enter(ctx.p)) {
        *hr = FAILED(g_ui.error) ? g_ui.error : E_NOINTERFACE;
        return "ID3DDeviceContextState (draw-state isolation) unavailable";
    }
    SetBaseRenderTarget(g_ri, rtv.p);
    const D3D11_VIEWPORT vp = {0.f, 0.f, static_cast<float>(w), static_cast<float>(h), 0.f, 1.f};
    ctx.p->RSSetViewports(1, &vp);
    const D3D11_RECT full = {0, 0, static_cast<LONG>(w), static_cast<LONG>(h)};
    ctx.p->RSSetScissorRects(1, &full);
    g_ctx->Render();
    *hr = S_OK;
    return nullptr;  // FrameGuard: EndFrame, then FIFA's state back
}

// No C++ objects with destructors in the two SEH wrappers.
DWORD SehInit(IDXGISwapChain* sc, const char** where, HRESULT* hr) {
    __try {
        *where = InitRml(sc, hr);
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        *where = "init";
        return GetExceptionCode();
    }
    return 0;
}

DWORD SehDraw(IDXGISwapChain* sc, const Snapshot* snap, const char** where, HRESULT* hr) {
    __try {
        *where = DrawFrame(sc, *snap, hr);
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        *where = "draw";
        return GetExceptionCode();
    }
    return 0;
}

void Frame(IDXGISwapChain* sc) {
    if (!TryEnterCriticalSection(&g_frame_lock)) return;  // another thread is presenting: skip, never wait
    if (g_init == Init::Failed) {  // only here while `failed` still waits for the menu lock
        SyncShared();
        LeaveCriticalSection(&g_frame_lock);
        return;
    }
    if (g_init == Init::NotYet) {
        const char* where = nullptr;
        HRESULT hr = S_OK;
        const DWORD code = SehInit(sc, &where, &hr);
        if (code || where) {
            Fail(where ? where : "init", code, hr);
        } else {
            g_init = Init::Ready;
            g_publish_ready = true;
        }
    }
    SyncShared();
    if (g_init == Init::Ready) {
        if (!g_snap.draw) {
            g_was_drawing = false;
        } else {
            const char* where = nullptr;
            HRESULT hr = S_OK;
            const DWORD code = SehDraw(sc, &g_snap, &where, &hr);
            if (code || where) {
                Fail(where ? where : "draw", code, hr);
                SyncShared();  // publish failed now if the lock is free
            }
        }
    }
    LeaveCriticalSection(&g_frame_lock);
}

// ---- Present hook -------------------------------------------------------------------------------------------

// Once, at the first hooked call. FIFA's table is never written (rich_hook.h says why).
void SwitchToFifaTable(IDXGISwapChain* sc, void** vtbl) {
    const rich_hook::FifaTable d = rich_hook::Decide(g_probe_vtbl, vtbl, t_depth);
    if (d == rich_hook::FifaTable::NotChained)
        Log("[Rich] FIFA table differs from probe: not chained (reached by forwarding) probe=%p fifa=%p slot=%p "
            "next=%p sc=%p", static_cast<void*>(g_probe_vtbl), static_cast<void*>(vtbl), vtbl[kPresentSlot],
            reinterpret_cast<void*>(g_next_probe), static_cast<void*>(sc));
    else
        Log("[Rich] hook probe=%p fifa=%p next=%p sc=%p (%s)", static_cast<void*>(g_probe_vtbl),
            static_cast<void*>(vtbl), reinterpret_cast<void*>(g_next_probe), static_cast<void*>(sc),
            rich_hook::Name(d));
}

HRESULT WINAPI HookedPresent(IDXGISwapChain* sc, UINT sync_interval, UINT flags) {
    void** vtbl = *reinterpret_cast<void***>(sc);
    ++t_depth;
    if (InterlockedCompareExchange(&g_switched, 1, 0) == 0) SwitchToFifaTable(sc, vtbl);
    const PresentFn next = g_next_probe;  // the only table we ever chain
    if (t_depth == 1 && (g_init != Init::Failed || g_publish_failed)) Frame(sc);
    const HRESULT hr = next ? next(sc, sync_interval, flags) : S_OK;
    --t_depth;
    return hr;
}

// ---- probe (worker thread) ----------------------------------------------------------------------------------

constexpr const wchar_t kProbeClass[] = L"_SERVER16_RichDXGI";

// No C++ objects (__try). Sets g_probe_vtbl / g_next_probe and fills *vtbl_out / *next_out, or logs why not.
void Probe(void*** vtbl_out, PresentFn* next_out) {
    WNDCLASSEXW wc = {};
    wc.cbSize = sizeof(wc);
    wc.lpfnWndProc = DefWindowProcW;
    wc.hInstance = GetModuleHandleW(nullptr);
    wc.lpszClassName = kProbeClass;
    RegisterClassExW(&wc);
    HWND hw = CreateWindowExW(0, kProbeClass, L"", WS_POPUP, 0, 0, 1, 1, nullptr, nullptr, wc.hInstance, nullptr);
    if (!hw) {
        Log("[Rich] hook: probe window failed err=%lu", GetLastError());
        UnregisterClassW(kProbeClass, wc.hInstance);
        return;
    }
    DXGI_SWAP_CHAIN_DESC scd = {};
    scd.BufferCount = 1;
    scd.BufferDesc.Format = DXGI_FORMAT_R8G8B8A8_UNORM;
    scd.BufferUsage = DXGI_USAGE_RENDER_TARGET_OUTPUT;
    scd.OutputWindow = hw;
    scd.SampleDesc.Count = 1;
    scd.Windowed = TRUE;
    ID3D11Device* dev = nullptr;
    IDXGISwapChain* sc = nullptr;
    D3D_FEATURE_LEVEL fl = D3D_FEATURE_LEVEL_11_0;
    HRESULT hr = D3D11CreateDeviceAndSwapChain(nullptr, D3D_DRIVER_TYPE_HARDWARE, nullptr, 0, nullptr, 0,
                                               D3D11_SDK_VERSION, &scd, &sc, &dev, &fl, nullptr);
    if (FAILED(hr) || !sc) {
        hr = D3D11CreateDeviceAndSwapChain(nullptr, D3D_DRIVER_TYPE_WARP, nullptr, 0, nullptr, 0, D3D11_SDK_VERSION,
                                           &scd, &sc, &dev, &fl, nullptr);
    }
    if (FAILED(hr) || !sc) {
        Log("[Rich] hook: probe swap chain failed hr=0x%08lX", static_cast<unsigned long>(hr));
    } else {
        // FIFA may present through this very table as soon as ChainSlot has written it: the hook's globals are
        // set first (from the slot as it is now), then corrected from what ChainSlot actually replaced.
        void** vt = *reinterpret_cast<void***>(sc);
        g_next_probe = reinterpret_cast<PresentFn>(vt[kPresentSlot]);
        g_probe_vtbl = vt;
        void* prev = present_chain::ChainSlot(vt, kPresentSlot, reinterpret_cast<void*>(&HookedPresent));
        if (prev) {
            g_next_probe = reinterpret_cast<PresentFn>(prev);
            *next_out = g_next_probe;
            *vtbl_out = vt;
        } else {
            g_probe_vtbl = nullptr;
            g_next_probe = nullptr;
            Log("[Rich] hook: ChainSlot on the probe table failed err=%lu", GetLastError());
        }
        sc->Release();
    }
    if (dev) dev->Release();
    DestroyWindow(hw);
    UnregisterClassW(kProbeClass, wc.hInstance);
}

DWORD SehProbe(void*** vtbl_out, PresentFn* next_out) {
    __try {
        Probe(vtbl_out, next_out);
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return GetExceptionCode();
    }
    return 0;
}

}  // namespace

void Bind(CRITICAL_SECTION* lock, bridge::RichState* state) {
    g_lock = lock;
    g_state = state;
}

bool Install(const std::wstring& game_dir) {
    if (!g_lock || !g_state) {
        Log("[Rich] hook not installed: Bind was not called");
        return false;
    }
    g_game_dir = game_dir;
    InitializeCriticalSection(&g_frame_lock);
    void** vtbl = nullptr;
    PresentFn next = nullptr;
    const DWORD code = SehProbe(&vtbl, &next);
    if (code) {
        Log("[Rich] hook not installed: exception 0x%08lX while probing (d3d11 / dxgi unavailable?)", code);
        return false;
    }
    if (!vtbl || !next) {
        Log("[Rich] hook not installed; the native menu stays");
        return false;
    }
    Log("[Rich] hook probe=%p next=%p installed (FIFA's table checked at its first Present)", static_cast<void*>(vtbl),
        reinterpret_cast<void*>(next));
    return true;
}

}  // namespace rich
