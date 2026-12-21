// rich_rml_dx11.h - RmlUi D3D11 render/system interfaces of the Rich panel (copied from the F12 overlay; see
// rich_rml_dx11.cpp). Used only by rich_render.cpp, on FIFA's render thread.

#pragma once

// RmlUi is linked as a static library: this must precede every RmlUi header.
#ifndef RMLUI_STATIC_LIB
#define RMLUI_STATIC_LIB
#endif
#include <RmlUi/Core.h>

#include <d3d11.h>

#include <string>

namespace rich {

// Defined by the host (SERVER16_Menu.cpp): appends one line to SERVER16_Menu.log. One-time messages only.
void Log(const char* fmt, ...);

bool LoadWICTexture(ID3D11Device* dev, const wchar_t* path, ID3D11Texture2D** outTex,
                    ID3D11ShaderResourceView** outSRV, int* outW, int* outH, bool premultiplyAlpha);

// nullptr (and logged) when the shaders or fixed pipeline objects cannot be created on `dev`.
Rml::RenderInterface* CreateRenderInterface(ID3D11Device* dev);
Rml::SystemInterface* CreateSystemInterface();

// Per frame, around Context::Render(), on an interface returned by CreateRenderInterface.
void BeginFrame(Rml::RenderInterface* ri, ID3D11Device* dev, ID3D11DeviceContext* ctx, float vpW, float vpH);
void SetBaseRenderTarget(Rml::RenderInterface* ri, ID3D11RenderTargetView* rtv);  // non-owning until EndFrame
void EndFrame(Rml::RenderInterface* ri);

// Row images (<img src> of the Rich document, relative to FIFA's data\ui): LoadTexture reads
// `data_ui_dir` + src (ends with a backslash) as the app's DDS (rich_dds.h). A missing or bad file is a 1x1
// transparent texture and one log line. ImageTextureCount: row-image handles RmlUi holds now (rich_render releases
// them through Rml::ReleaseTexture when the panel closes or too many are cached).
void SetImageRoot(Rml::RenderInterface* ri, const std::wstring& data_ui_dir);
int ImageTextureCount(Rml::RenderInterface* ri);

}  // namespace rich
