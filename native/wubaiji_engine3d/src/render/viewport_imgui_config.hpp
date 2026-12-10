#pragma once

struct ImGuiContext;
struct ImPlotContext;
extern thread_local ImGuiContext* e3d_imgui_context;
extern thread_local ImPlotContext* e3d_implot_context;
#define GImGui e3d_imgui_context
#define GImPlot e3d_implot_context
#define IMGUI_USE_WCHAR32
