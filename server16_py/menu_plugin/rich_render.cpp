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
//   - First hooked frame: RmlUi is initialised on FIFA's device (font + CJK fallback face, context, the in-memory
//     document; a missing fallback face is only logged). Success publishes RichState.renderer_ready; any failure
//     publishes RichState.failed. Never retried this session.
//   - Every frame: RichShouldDraw on a snapshot of RichState taken with TryEnterCriticalSection (the Present
//     thread never waits for CGFS16Call; a busy lock reuses the previous snapshot). False: nothing else happens
//     (no RmlUi Update/Render, no state swap).
//   - The view: SyncShared copies RichState::view (built on FIFA's Apt thread by rich_core, never here) only
//     while RichShouldDraw holds and only when view_version changed since the last copy.
//   - Drawing frames: until settled, from rich_theme::kSampleDelayMs after the first one, a few backbuffer texels are
//     sampled for the theme (then kept for the FIFA session); the document
//     (rich_rml::BuildDocument: tab strip, rows, image box, description) is rebuilt only when the copied view's
//     version, the theme or the backbuffer size changed; Update + Render run inside the plugin's own
//     ID3DDeviceContextState (ui_pipeline_state.h), so FIFA's whole D3D11 state is parked and comes back as it
//     was. Everything runs inside __try/__except with HRESULT checks: an exception, a failed HRESULT, a device
//     change or a runtime without ID3DDeviceContextState marks the renderer failed (logged once) and the
//     R3 screen shows a notice (RICH|off) or closes (KEY / tick -> OFF).
//   - Row images: the document's <img src> (relative to <game>\data\ui, SetImageRoot) is read by the render
//     interface's LoadTexture during Update/Render (rich_rml_dx11.cpp, rich_dds.h); RmlUi keeps one texture per
//     path, all released at the first non-drawing frame after drawing (the panel closed) and when a rebuild finds
//     more than kMaxCachedImages. A missing or bad file draws nothing and never fails the renderer.
// Logging: one-time lines only ("[Rich] hook ...", "[Rich] font ...", "[Rich] fallback font ...", "[Rich] theme ...",
// "[Rich] document built in ..." for the first rebuild, failures), plus per open "[Rich] slowest rebuild this
// open: ..." (LoadDocument through the Update + Render that follow it, so image reads count) and one line per
// failing image path (capped).

#include "rich_keyblock.h"
#include "rich_mouse.h"
#include "rich_render.h"
#include "rich_typing.h"

#include <d3d11.h>
#include <dxgi.h>

#include <algorithm>
#include <cstdio>
#include <cstring>
#include <string>
#include <utility>
#include <vector>

#include "../d3d_overlay/present_chain.h"
#include "../d3d_overlay/ui_pipeline_state.h"
#include "rich_font.h"
#include "rich_hook.h"
#include "rich_rml.h"
#include "rich_rml_dx11.h"
#include "rich_theme.h"

namespace rich {
namespace {

using PresentFn = HRESULT(WINAPI*)(IDXGISwapChain*, UINT, UINT);
constexpr int kPresentSlot = 8;

// Theme texels in FIFA's 1280x720 units: its title bar, left of the title, and a grid over its base panel (which the
// host hides only after `themed`), whose rows may show on it (rich_theme::Common).
constexpr double kHeaderX = 200, kHeaderY = 73;
constexpr int kPanelCols = 16, kPanelRows = 24;
constexpr double kPanelX = 165, kPanelY = 107, kPanelStepX = 62, kPanelStepY = 21;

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
};
Snapshot g_snap;
// RichState::view as last copied by SyncShared (only while drawing, only when view_version changed).
menu_model::View g_view;
int g_view_version = 0;
bool g_have_view = false;

ID3D11Device* g_dev = nullptr;  // FIFA's native device, one reference kept for the session
Rml::RenderInterface* g_ri = nullptr;
Rml::SystemInterface* g_si = nullptr;
Rml::Context* g_ctx = nullptr;
Rml::ElementDocument* g_doc = nullptr;
std::vector<unsigned char> g_font;           // RmlUi keeps pointing into it: never freed
std::vector<unsigned char> g_font_fallback;  // segoeui.ttf when RmlUi rejects the game font; never freed
std::vector<unsigned char> g_font_cjk;       // the CJK fallback face (msyh / simsun) RmlUi took; never freed
cgfs16::UiPipelineState g_ui;

bool g_was_drawing = false;
bool g_theme_sampled = false;                 // settled: not sampled again in this session (rich_theme::Settled)
int g_theme_tries = 0;                        // samples of this open
unsigned long long g_first_draw_ms = 0;
rich_theme::Theme g_theme = rich_theme::Default();
bool g_theme_dirty = false;    // sampled since the document was built
bool g_doc_has_view = false;   // false: the document is init's empty one
int g_doc_version = 0;         // g_view_version the document was built from
bool g_logged_build = false;   // "[Rich] document built in" logged
int g_vp_w = 0, g_vp_h = 0;
Rml::ElementDocument* g_pointer = nullptr;  // the mouse pointer (rich_rml::BuildPointer), above g_doc
bool g_mouse_used = false;                  // since then too, on the panel or not
bridge::MouseInput g_mouse;                 // since the last SyncShared that got the lock
int g_clicks = 0, g_notches = 0;            // this open, for the log
double g_slowest_rebuild_ms = -1.0;  // this open: LoadDocument + the Update/Render after it; < 0: no rebuild yet

// Row images held by RmlUi (one texture per path, kept for the open): released when the panel closes, and all of
// them when a rebuild finds more than this many (the selected row's one is read again at the next Render).
constexpr int kMaxCachedImages = 96;  // a flag is 4 KB, a preview 230 KB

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
    static bridge::Hold held = bridge::Hold::None;  // the pressed direction at the last frame; read before the lock
    const bool down = rich_typing::HoldDown(held);
    if (!TryEnterCriticalSection(g_lock)) return;
    const unsigned long long now = GetTickCount64();
    g_state->last_frame_ms = now;
    if (g_publish_ready) g_state->renderer_ready = true;
    if (g_publish_failed) g_state->failed = true;
    g_publish_ready = g_publish_failed = false;
    g_snap.draw = g_init == Init::Ready && bridge::RichShouldDraw(*g_state, now);
    if (g_state->hold == held) {
        try {
            bridge::RichRepeat(*g_state, down, now);
        } catch (...) {
            g_state->hold = bridge::Hold::None;
        }
    }
    if (g_snap.draw) {
        try {
            bridge::RichMouse(*g_state, g_mouse, now);
            if (g_mouse_used) bridge::RichDevice(*g_state, false);
        } catch (...) {
        }
    }
    g_mouse = bridge::MouseInput();
    g_mouse_used = false;
    if (g_snap.draw && g_was_drawing && g_theme_sampled) g_state->themed = g_state->theme_known = true;
    held = g_state->hold;
    // the view is valid only while drawing; copied when it changed (a copy that cannot allocate keeps the old one)
    if (g_snap.draw && (!g_have_view || g_state->view_version != g_view_version)) {
        try {
            menu_model::View copy = g_state->view;  // a copy that throws leaves g_view whole
            std::swap(g_view, copy);
            g_view_version = g_state->view_version;
            g_have_view = true;
        } catch (...) {
        }
    }
    LeaveCriticalSection(g_lock);
}

void Fail(const char* where, DWORD code, HRESULT hr) {
    if (code)
        Log("[Rich] renderer failed (%s): exception 0x%08lX; the menu shows a notice from now on", where, code);
    else
        Log("[Rich] renderer failed (%s): hr=0x%08lX; the menu shows a notice from now on", where, static_cast<unsigned long>(hr));
    g_init = Init::Failed;
    g_publish_ready = false;
    g_publish_failed = true;
    g_snap.draw = false;
    rich_keyblock::BlockMouse(false, false);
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

// The context follows the backbuffer; the panel rect is logged (the document itself is built for w x h).
void ApplySize(int w, int h) {
    g_ctx->SetDimensions(Rml::Vector2i(w, h));
    g_vp_w = w;
    g_vp_h = h;
    const rich_rml::Rect r = rich_rml::PanelRect(w, h);
    Log("[Rich] panel rect %d,%d-%d,%d on backbuffer %dx%d", r.left, r.top, r.right, r.bottom, w, h);
}

// Replaces the document with rich_rml::BuildDocument of `view` (the old one is closed: RmlUi removes it at the next
// Update). False: RmlUi returned no document (the caller fails the renderer).
bool LoadDocument(const menu_model::View& view, int w, int h) {
    const std::string text = rich_rml::BuildDocument(view, g_theme, w, h);
    Rml::ElementDocument* doc = g_ctx->LoadDocumentFromMemory(text, "[rich panel]");
    if (!doc) return false;
    if (g_doc) g_doc->Close();
    g_doc = doc;
    g_doc->Show(Rml::ModalFlag::None, Rml::FocusFlag::None);
    if (g_pointer) g_pointer->PullToFront();
    return true;
}

// ---- mouse --------------------------------------------------------------------------------------------------

// What the document shows at x, y: the element's class, and its place among those of the same class.
void HitTest(int x, int y, bridge::MouseInput* in) {
    using In = bridge::MouseInput;
    In::Target target = In::None;
    for (Rml::Element* e = g_ctx->GetElementAtPoint(Rml::Vector2f(static_cast<float>(x), static_cast<float>(y))); e;
         e = e->GetParentNode()) {
        const char* cls = nullptr;
        if (e->IsClassSet("prev")) target = In::Prev;
        else if (e->IsClassSet("next")) target = In::Next;
        else if (e->GetId() == "hintl") target = In::TabPrev;
        else if (e->GetId() == "hintr") target = In::TabNext;
        else if (e->IsClassSet("tab")) cls = "tab";
        else if (e->IsClassSet("key")) cls = "key";
        else if (e->IsClassSet("cell")) cls = "cell";
        else if (e->IsClassSet("row") && !e->IsClassSet("head")) cls = "row";
        if (cls) {
            if (cls[0] == 't') target = In::Tab;
            else if (cls[0] == 'k') target = In::Key;
            else if (target == In::None) target = In::Row;
            in->index = 0;
            for (Rml::Element* p = e->GetPreviousSibling(); p; p = p->GetPreviousSibling()) {
                if (p->IsClassSet(cls) && !p->IsClassSet("head")) ++in->index;
            }
        }
        if (cls || target == In::TabPrev || target == In::TabNext) break;
    }
    in->target = target;
}

// Once per frame, after the document's layout. What it finds waits in g_mouse for the next SyncShared.
void ReadMouse(int w, int h) {
    const rich_mouse::Look look = rich_mouse::Read(w, h);
    if (look.moved || look.click || look.wheel) g_mouse_used = true;
    const rich_rml::Rect panel = rich_rml::PanelRect(w, h);
    const bool over = look.valid && look.x >= panel.left && look.x < panel.right &&
                      look.y >= panel.top - rich_rml::TitleHeight(w, h) && look.y < panel.bottom;
    if (look.valid) rich_keyblock::BlockMouse(true, over);
    const bool pointer = over && look.draw_pointer;
    if (pointer && !g_pointer) {
        g_pointer = g_ctx->LoadDocumentFromMemory(rich_rml::BuildPointer(h), "[pointer]");
    }
    if (g_pointer) {
        if (pointer) {
            g_pointer->SetProperty(Rml::PropertyId::Left, Rml::Property(static_cast<float>(look.x), Rml::Unit::PX));
            g_pointer->SetProperty(Rml::PropertyId::Top, Rml::Property(static_cast<float>(look.y), Rml::Unit::PX));
            if (!g_pointer->IsVisible()) g_pointer->Show(Rml::ModalFlag::None, Rml::FocusFlag::None);
        } else if (g_pointer->IsVisible()) {
            g_pointer->Hide();
        }
    }
    if (!over || !(look.moved || look.click || look.wheel)) return;
    g_mouse.wheel += look.wheel;
    if (look.click) ++g_clicks;
    g_notches += look.wheel < 0 ? -look.wheel : look.wheel;
    if ((look.moved || look.click) && !g_mouse.click) {  // a click that waits keeps its place
        g_mouse.moved = true;
        g_mouse.click = look.click;
        g_mouse.view_version = g_doc_version;
        HitTest(look.x, look.y, &g_mouse);
    }
}

// Every row image RmlUi holds goes back to the render interface (RmlUi keeps the sources and reads a file again
// when a document shows it). Failed paths hold a transparent texture (rich_rml_dx11.cpp), so they are retried too.
void ReleaseImages() {
    if (ImageTextureCount(g_ri) == 0) return;
    for (const Rml::String& source : Rml::GetTextureSourceList()) Rml::ReleaseTexture(source, g_ri);
}

// The panel stopped drawing (RICH|close, a timeout, the host's page change): this open's images go, and its
// slowest rebuild is logged.
void CloseOpen() {
    rich_keyblock::BlockMouse(false, false);
    ReleaseImages();
    if (g_slowest_rebuild_ms >= 0.0) Log("[Rich] slowest rebuild this open: %.1f ms", g_slowest_rebuild_ms);
    g_slowest_rebuild_ms = -1.0;
    if (g_clicks || g_notches) Log("[Rich] mouse: %d clicks, %d notches", g_clicks, g_notches);
    g_clicks = g_notches = 0;
    if (g_pointer) g_pointer->Hide();
}

double MsSince(const LARGE_INTEGER& t0) {
    LARGE_INTEGER t1{}, freq{};
    QueryPerformanceCounter(&t1);
    QueryPerformanceFrequency(&freq);
    return freq.QuadPart ? (t1.QuadPart - t0.QuadPart) * 1000.0 / static_cast<double>(freq.QuadPart) : 0.0;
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
    // row images: the menu's paths are relative to data\ui (IMGPRE), under the same game folder as the menu data
    SetImageRoot(g_ri, g_game_dir + L"\\data\\ui\\");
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
    // CJK fallback face (spec 6.5): RmlUi draws glyphs the main face lacks (zh texts) from it. Read once here; one
    // shared buffer, re-read per candidate (a rejected buffer is not referenced by RmlUi). Never fails the renderer.
    {
        const wchar_t* cjk[rich_font::kFallbackCount] = {L"C:\\Windows\\Fonts\\msyh.ttc", L"C:\\Windows\\Fonts\\msyh.ttf",
                                                         L"C:\\Windows\\Fonts\\simsun.ttc"};
        const rich_font::Fallback fb = rich_font::ChooseFallback(
            [&](int i) { return ReadFile(cjk[i], &g_font_cjk); },
            [&](int i) {
                (void)i;
                return Rml::LoadFontFace(Rml::Span<const Rml::byte>(g_font_cjk.data(), g_font_cjk.size()), "rich-cjk",
                                         Rml::Style::FontStyle::Normal, Rml::Style::FontWeight::Normal, true);
            });
        switch (fb.result) {
        case rich_font::FallbackResult::Loaded:
            Log("[Rich] fallback font %ls", cjk[fb.index]);
            break;
        case rich_font::FallbackResult::NotFound:
            g_font_cjk.clear();
            g_font_cjk.shrink_to_fit();
            Log("[Rich] fallback font not found (%ls, %ls, %ls)", cjk[0], cjk[1], cjk[2]);
            break;
        case rich_font::FallbackResult::Rejected:
            g_font_cjk.clear();
            g_font_cjk.shrink_to_fit();
            Log("[Rich] fallback font rejected by RmlUi (%ls, %ls, %ls)", cjk[0], cjk[1], cjk[2]);
            break;
        }
    }
    g_ctx = Rml::CreateContext("rich", Rml::Vector2i(w, h));
    if (!g_ctx) {
        *hr = E_FAIL;
        return "Rml::CreateContext";
    }
    // an empty view (tab strip only): proves RmlUi takes our documents before anything is drawn; the first drawn
    // frame replaces it with the copied view's
    ApplySize(w, h);
    if (!LoadDocument(menu_model::View(), w, h)) {
        *hr = E_FAIL;
        return "LoadDocumentFromMemory";
    }
    g_doc_has_view = false;
    Log("[Rich] renderer ready: RmlUi on FIFA's device %p, backbuffer %dx%d fmt=%d", static_cast<void*>(dev), w, h,
        static_cast<int>(scd.BufferDesc.Format));
    return nullptr;
}

// ---- drawing ------------------------------------------------------------------------------------------------

// The texels (header, panel grid) copied through a one-line staging texture; formats FromPixels cannot read, and
// multisampled backbuffers, keep Default().
HRESULT SampleTheme(ID3D11Device* dev, ID3D11DeviceContext* ctx, ID3D11Texture2D* bb, const D3D11_TEXTURE2D_DESC& d) {
    constexpr int kTexels = 1 + kPanelCols * kPanelRows;
    unsigned char px[kTexels * 4] = {};
    const DXGI_FORMAT fmt = d.Format;
    const bool readable = d.SampleDesc.Count == 1 && rich_theme::FromPixels(fmt, px, px + 4).sampled;
    if (readable) {
        D3D11_TEXTURE2D_DESC sd = {};
        sd.Width = kTexels;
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
        const int w = static_cast<int>(d.Width), h = static_cast<int>(d.Height);
        auto box = [&](double x, double y) {
            D3D11_BOX b = {};
            b.left = (std::min)(static_cast<UINT>((std::max)(rich_rml::UiX(w, h, x), 0.0)), d.Width - 1);
            b.top = (std::min)(static_cast<UINT>((std::max)(rich_rml::UiY(w, h, y), 0.0)), d.Height - 1);
            b.right = b.left + 1;
            b.bottom = b.top + 1;
            b.front = 0;
            b.back = 1;
            return b;
        };
        const D3D11_BOX header = box(kHeaderX, kHeaderY);
        ctx->CopySubresourceRegion(staging.p, 0, 0, 0, 0, bb, 0, &header);
        for (int i = 0; i < kPanelCols * kPanelRows; ++i) {
            const D3D11_BOX panel = box(kPanelX + i % kPanelCols * kPanelStepX, kPanelY + i / kPanelCols * kPanelStepY);
            ctx->CopySubresourceRegion(staging.p, 0, 1 + i, 0, 0, bb, 0, &panel);
        }
        D3D11_MAPPED_SUBRESOURCE m = {};
        hr = ctx->Map(staging.p, 0, D3D11_MAP_READ, 0, &m);
        if (FAILED(hr)) return hr;
        std::memcpy(px, m.pData, sizeof(px));
        ctx->Unmap(staging.p, 0);
    }
    g_theme = rich_theme::FromPixels(fmt, px, rich_theme::Common(px + 4, kTexels - 1));
    Log("[Rich] theme fmt=%d header=%s panel=%s sampled=%d", static_cast<int>(fmt),
        rich_rml::Hex(g_theme.header).c_str(), rich_rml::Hex(g_theme.panel).c_str(), g_theme.sampled ? 1 : 0);
    g_theme_dirty = true;  // the document's colours follow the theme
    return S_OK;
}

struct FrameGuard {  // runs on return and on SEH unwinding (/EHa)
    bool began = false;
    ~FrameGuard() {
        if (g_ui.active) g_ui.leave();
        if (began) EndFrame(g_ri);
    }
};

const char* DrawFrame(IDXGISwapChain* sc, HRESULT* hr) {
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

    if (!g_was_drawing) {
        g_was_drawing = true;
        g_theme_tries = 0;
        g_first_draw_ms = GetTickCount64();
        rich_mouse::Reset();
    } else if (rich_theme::SampleNow(g_theme_sampled, g_first_draw_ms, GetTickCount64())) {
        const rich_theme::Theme before = g_theme;  // FIFA's own colours, before we draw
        *hr = SampleTheme(dev.p, ctx.p, bb.p, bbd);
        if (FAILED(*hr)) return "theme sample";
        g_theme_sampled = rich_theme::Settled(before, g_theme, ++g_theme_tries);
        g_first_draw_ms += rich_theme::kSampleAgainMs;
    }

    FrameGuard guard;
    BeginFrame(g_ri, dev.p, ctx.p, static_cast<float>(w), static_cast<float>(h));
    guard.began = true;
    const bool resized = w != g_vp_w || h != g_vp_h;
    if (resized) ApplySize(w, h);
    bool rebuilt = false;
    LARGE_INTEGER rebuild_t0{};
    if (g_have_view && (resized || g_theme_dirty || !g_doc_has_view || g_doc_version != g_view_version)) {
        QueryPerformanceCounter(&rebuild_t0);
        if (ImageTextureCount(g_ri) > kMaxCachedImages) ReleaseImages();
        if (!LoadDocument(g_view, w, h)) {
            *hr = E_FAIL;
            return "LoadDocumentFromMemory (view)";
        }
        rebuilt = true;
        g_doc_has_view = true;
        g_doc_version = g_view_version;
        g_theme_dirty = false;
        if (!g_logged_build) {
            g_logged_build = true;
            Log("[Rich] document built in %.1f ms (%d rows, version %d)", MsSince(rebuild_t0),
                static_cast<int>(g_view.rows.size()), g_view_version);
        }
    }
    g_ctx->Update();  // the new document's layout: its row image is read here (LoadTexture)
    ReadMouse(w, h);
    if (g_pointer && g_pointer->IsVisible()) g_ctx->Update();  // its new place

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
    if (rebuilt) g_slowest_rebuild_ms = (std::max)(g_slowest_rebuild_ms, MsSince(rebuild_t0));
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

DWORD SehClose() {
    __try {
        CloseOpen();
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return GetExceptionCode();
    }
    return 0;
}

DWORD SehDraw(IDXGISwapChain* sc, const char** where, HRESULT* hr) {
    __try {
        *where = DrawFrame(sc, hr);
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
            if (g_was_drawing) {  // the panel just closed
                g_was_drawing = false;
                if (const DWORD code = SehClose()) {
                    Fail("close", code, S_OK);
                    SyncShared();
                }
            }
        } else {
            const char* where = nullptr;
            HRESULT hr = S_OK;
            const DWORD code = SehDraw(sc, &where, &hr);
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
        Log("[Rich] hook not installed; the menu cannot be drawn");
        return false;
    }
    Log("[Rich] hook probe=%p next=%p installed (FIFA's table checked at its first Present)", static_cast<void*>(vtbl),
        reinterpret_cast<void*>(next));
    return true;
}

}  // namespace rich
