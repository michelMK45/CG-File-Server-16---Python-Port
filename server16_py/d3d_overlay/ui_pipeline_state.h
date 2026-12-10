#pragma once
// Isolated D3D11 pipeline state for the overlay's draw pass.
//
// Ported from the FIFA Friends fork of this project (igor1043, Server16 0.2.40,
// commit b6f2b6c "Corrige compatibilidade grafica com o Real Vision legado"),
// adapted to cgfs16_rmlui.cpp.
//
// Why: the overlay used to save/restore 12 individual bindings around its
// draws. That list missed state the RmlUi renderer itself changes (VS constant
// buffer 0, PS constant buffer 1, scissor rects) and never unbound GS/HS/DS
// shaders the game might have left bound at Present time. ReShade 0.16 (the
// one shipped by the Real Vision pack) additionally caches OM state in its
// ID3D11DeviceContext1 wrapper, so replaying bindings through that wrapper
// corrupts its cached depth-view binding.
//
// How: the overlay owns a complete ID3DDeviceContextState. Each frame it swaps
// that state in (the game's whole state is parked in `previous`), draws, clears
// its own bindings and swaps the game's state back. Nothing of the game's state
// is read or replayed binding by binding. If the runtime refuses (no
// ID3D11DeviceContext1/ID3D11Device1), enter() returns false and the caller
// keeps the old save/restore path.
#include <d3d11_1.h>
#include <d3d11_3.h>
#include <wrl/client.h>

namespace cgfs16 {

// ReShade 0.16 wraps the context only up to ID3D11DeviceContext1 and forwards
// newer interface queries to the real runtime, so asking for Context4 yields
// the native context. Newer ReShade (5/6) and plain D3D11 return the same
// object they were asked about, i.e. nothing changes for them.
struct NativeContext {
    Microsoft::WRL::ComPtr<ID3D11DeviceContext4> owner;
    ID3D11DeviceContext *value;
    explicit NativeContext(ID3D11DeviceContext *candidate) : value(candidate) {
        if (candidate && SUCCEEDED(candidate->QueryInterface(__uuidof(ID3D11DeviceContext4),
                                                             reinterpret_cast<void **>(owner.GetAddressOf()))))
            value = owner.Get();
    }
};

// Resolve the context AND the device that owns it together: resources created
// on a wrapper device must never be bound on the native context (or the
// reverse). Both in/out pointers own one reference, as returned by
// IDXGISwapChain::GetDevice / ID3D11Device::GetImmediateContext; on return they
// still own exactly one reference each.
inline void UseNativeDeviceContext(ID3D11Device *&device, ID3D11DeviceContext *&context) {
    if (!context) return;
    NativeContext native(context);
    ID3D11Device *owner = nullptr;
    native.value->GetDevice(&owner);
    if (!owner) return;
    native.value->AddRef();
    context->Release();
    if (device) device->Release();
    context = native.value;
    device = owner;
}

struct UiPipelineState {
    ID3D11Device *device = nullptr;          // owned
    ID3D11DeviceContext1 *context = nullptr; // owned
    ID3DDeviceContextState *ui = nullptr;    // owned, created once per device
    ID3DDeviceContextState *previous = nullptr; // the game's state while active
    unsigned enters = 0, restores = 0, unsupported = 0;
    HRESULT error = S_OK;
    bool active = false;

    void leave() {
        if (!active) return;
        // Drop the UI bindings while the UI state is still the active one, so
        // the parked UI state never keeps the swap-chain RTV alive across a
        // ResizeBuffers (windowed mode).
        context->ClearState();
        context->SwapDeviceContextState(previous, nullptr);
        previous->Release();
        previous = nullptr;
        active = false;
        ++restores;
    }

    void clear() {
        leave();
        if (ui) ui->Release();
        if (context) context->Release();
        if (device) device->Release();
        ui = nullptr;
        context = nullptr;
        device = nullptr;
    }

    bool enter(ID3D11DeviceContext *candidate) {
        if (active || !candidate || candidate->GetType() != D3D11_DEVICE_CONTEXT_IMMEDIATE) return false;
        NativeContext native(candidate);
        candidate = native.value;
        ID3D11Device *owner = nullptr;
        candidate->GetDevice(&owner);
        if (!owner) return false;
        if (owner != device) {
            clear();
            device = owner; // keeps GetDevice's reference
            owner = nullptr;
        }
        if (owner) owner->Release();
        if (!context) {
            error = candidate->QueryInterface(__uuidof(ID3D11DeviceContext1), reinterpret_cast<void **>(&context));
            if (FAILED(error)) { context = nullptr; ++unsupported; return false; }
        }
        if (!ui) {
            ID3D11Device1 *version = nullptr;
            error = device->QueryInterface(__uuidof(ID3D11Device1), reinterpret_cast<void **>(&version));
            if (FAILED(error)) { ++unsupported; return false; }
            D3D_FEATURE_LEVEL feature = device->GetFeatureLevel(), selected{};
            UINT flags = (device->GetCreationFlags() & D3D11_CREATE_DEVICE_SINGLETHREADED)
                             ? D3D11_1_CREATE_DEVICE_CONTEXT_STATE_SINGLETHREADED : 0;
            error = version->CreateDeviceContextState(flags, &feature, 1, D3D11_SDK_VERSION,
                                                      __uuidof(ID3D11Device1), &selected, &ui);
            version->Release();
            if (FAILED(error)) { ui = nullptr; ++unsupported; return false; }
        }
        context->SwapDeviceContextState(ui, &previous);
        if (!previous) { ++unsupported; return false; }
        active = true;
        ++enters;
        return true;
    }
};

} // namespace cgfs16
