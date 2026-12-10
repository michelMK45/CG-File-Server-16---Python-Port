// WARP regression test for ui_pipeline_state.h (no FIFA, no GPU needed).
// Build + run: test_ui_pipeline_state.cmd (needs the VS 2022 x64 toolchain).
//
// Checks that the overlay's isolated draw pass:
//  - starts from an empty pipeline (nothing of the game's state leaks in),
//  - hands back the game's exact bindings, including the ones the old
//    12-item save/restore never covered (VS constant buffer, scissor rect,
//    geometry shader),
//  - does not keep the overlay's render target alive after the frame,
//  - reuses one state object across frames,
// and that UseNativeDeviceContext keeps reference counts balanced.
#include <windows.h>
#include <d3d11_1.h>
#include <d3dcompiler.h>
#include <cstdio>
#include "ui_pipeline_state.h"

#pragma comment(lib, "d3d11.lib")
#pragma comment(lib, "d3dcompiler.lib")

static int g_failures = 0;
#define CHECK(cond) do { if (!(cond)) { std::printf("FAIL line %d: %s\n", __LINE__, #cond); ++g_failures; } } while (0)

static ULONG RefCount(IUnknown *object) {
    object->AddRef();
    return object->Release();
}

static ID3D11RenderTargetView *MakeRTV(ID3D11Device *dev) {
    D3D11_TEXTURE2D_DESC td = {};
    td.Width = td.Height = 64;
    td.MipLevels = td.ArraySize = 1;
    td.Format = DXGI_FORMAT_R8G8B8A8_UNORM;
    td.SampleDesc.Count = 1;
    td.BindFlags = D3D11_BIND_RENDER_TARGET;
    ID3D11Texture2D *tex = nullptr;
    ID3D11RenderTargetView *rtv = nullptr;
    if (SUCCEEDED(dev->CreateTexture2D(&td, nullptr, &tex))) {
        dev->CreateRenderTargetView(tex, nullptr, &rtv);
        tex->Release();
    }
    return rtv;
}

static ID3D11Buffer *MakeCB(ID3D11Device *dev) {
    D3D11_BUFFER_DESC bd = {};
    bd.ByteWidth = 16;
    bd.BindFlags = D3D11_BIND_CONSTANT_BUFFER;
    ID3D11Buffer *cb = nullptr;
    dev->CreateBuffer(&bd, nullptr, &cb);
    return cb;
}

static ID3D11GeometryShader *MakeGS(ID3D11Device *dev) {
    const char src[] =
        "struct V { float4 p : SV_Position; };\n"
        "[maxvertexcount(1)] void main(point V i[1], inout PointStream<V> o) { o.Append(i[0]); }\n";
    ID3DBlob *code = nullptr, *errors = nullptr;
    ID3D11GeometryShader *gs = nullptr;
    if (SUCCEEDED(D3DCompile(src, sizeof(src) - 1, nullptr, nullptr, nullptr, "main", "gs_5_0", 0, 0, &code, &errors))) {
        dev->CreateGeometryShader(code->GetBufferPointer(), code->GetBufferSize(), nullptr, &gs);
        code->Release();
    }
    if (errors) errors->Release();
    return gs;
}

int main() {
    ID3D11Device *dev = nullptr;
    ID3D11DeviceContext *ctx = nullptr;
    D3D_FEATURE_LEVEL level = D3D_FEATURE_LEVEL_11_0;
    HRESULT hr = D3D11CreateDevice(nullptr, D3D_DRIVER_TYPE_WARP, nullptr, 0, &level, 1,
                                   D3D11_SDK_VERSION, &dev, nullptr, &ctx);
    if (FAILED(hr)) { std::printf("FAIL: WARP device hr=0x%08lX\n", hr); return 2; }

    // UseNativeDeviceContext: without a proxy the pair is unchanged and each
    // pointer still owns exactly one reference.
    {
        ID3D11Device *d = nullptr;
        ID3D11DeviceContext *c = nullptr;
        ctx->GetDevice(&d);
        dev->GetImmediateContext(&c);
        ULONG devRefs = RefCount(d), ctxRefs = RefCount(c);
        ID3D11Device *before = d;
        cgfs16::UseNativeDeviceContext(d, c);
        CHECK(d == before);
        CHECK(RefCount(d) == devRefs);
        CHECK(RefCount(c) == ctxRefs);
        d->Release();
        c->Release();
    }

    // The game's state at Present time.
    ID3D11RenderTargetView *gameRTV = MakeRTV(dev);
    ID3D11Buffer *gameCB = MakeCB(dev);
    ID3D11GeometryShader *gameGS = MakeGS(dev);
    CHECK(gameRTV && gameCB && gameGS);
    D3D11_RASTERIZER_DESC rd = {};
    rd.FillMode = D3D11_FILL_SOLID;
    rd.CullMode = D3D11_CULL_NONE;
    rd.ScissorEnable = TRUE;
    ID3D11RasterizerState *gameRS = nullptr;
    dev->CreateRasterizerState(&rd, &gameRS);
    D3D11_VIEWPORT gameVP = {3.f, 5.f, 40.f, 30.f, 0.f, 1.f};
    D3D11_RECT gameScissor = {1, 2, 33, 44};
    ctx->OMSetRenderTargets(1, &gameRTV, nullptr);
    ctx->VSSetConstantBuffers(0, 1, &gameCB);
    ctx->GSSetShader(gameGS, nullptr, 0);
    ctx->RSSetState(gameRS);
    ctx->RSSetViewports(1, &gameVP);
    ctx->RSSetScissorRects(1, &gameScissor);

    cgfs16::UiPipelineState state;
    ID3D11RenderTargetView *uiRTV = MakeRTV(dev);
    ID3D11Buffer *uiCB = MakeCB(dev);

    for (int frame = 0; frame < 2; ++frame) {
        CHECK(state.enter(ctx));
        CHECK(!state.enter(ctx)); // nested enter is refused

        // Nothing of the game's state is visible to the overlay pass.
        ID3D11RenderTargetView *rtv = nullptr;
        ctx->OMGetRenderTargets(1, &rtv, nullptr);
        CHECK(rtv == nullptr);
        if (rtv) rtv->Release();
        ID3D11Buffer *cb = nullptr;
        ctx->VSGetConstantBuffers(0, 1, &cb);
        CHECK(cb == nullptr);
        if (cb) cb->Release();
        ID3D11GeometryShader *gs = nullptr;
        ctx->GSGetShader(&gs, nullptr, nullptr);
        CHECK(gs == nullptr);
        if (gs) gs->Release();

        // What the overlay's renderer binds during its pass.
        ctx->OMSetRenderTargets(1, &uiRTV, nullptr);
        ctx->VSSetConstantBuffers(0, 1, &uiCB);
        D3D11_VIEWPORT uiVP = {0.f, 0.f, 64.f, 64.f, 0.f, 1.f};
        D3D11_RECT uiScissor = {0, 0, 64, 64};
        ctx->RSSetViewports(1, &uiVP);
        ctx->RSSetScissorRects(1, &uiScissor);
        const float clear[4] = {1.f, 0.f, 0.f, 1.f};
        ctx->ClearRenderTargetView(uiRTV, clear);

        state.leave();

        // The game's exact bindings are back.
        ctx->OMGetRenderTargets(1, &rtv, nullptr);
        CHECK(rtv == gameRTV);
        if (rtv) rtv->Release();
        ctx->VSGetConstantBuffers(0, 1, &cb);
        CHECK(cb == gameCB);
        if (cb) cb->Release();
        ctx->GSGetShader(&gs, nullptr, nullptr);
        CHECK(gs == gameGS);
        if (gs) gs->Release();
        ID3D11RasterizerState *rs = nullptr;
        ctx->RSGetState(&rs);
        CHECK(rs == gameRS);
        if (rs) rs->Release();
        D3D11_VIEWPORT vp = {};
        UINT nVP = 1;
        ctx->RSGetViewports(&nVP, &vp);
        CHECK(nVP == 1 && vp.TopLeftX == gameVP.TopLeftX && vp.Width == gameVP.Width && vp.Height == gameVP.Height);
        D3D11_RECT sc = {};
        UINT nSc = 1;
        ctx->RSGetScissorRects(&nSc, &sc);
        CHECK(nSc == 1 && sc.left == gameScissor.left && sc.top == gameScissor.top &&
              sc.right == gameScissor.right && sc.bottom == gameScissor.bottom);

        // The parked overlay state no longer references the overlay's RTV
        // (in FIFA: the backbuffer RTV, which must not survive a resize).
        CHECK(RefCount(uiRTV) == 1);
    }
    CHECK(state.enters == 2 && state.restores == 2 && state.unsupported == 0);

    state.clear();
    uiRTV->Release();
    uiCB->Release();
    gameRS->Release();
    gameGS->Release();
    gameCB->Release();
    gameRTV->Release();
    ctx->Release();
    dev->Release();

    if (g_failures) { std::printf("%d check(s) failed\n", g_failures); return 1; }
    std::printf("test_ui_pipeline_state: all checks passed\n");
    return 0;
}
