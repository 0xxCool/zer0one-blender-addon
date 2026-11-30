"""ZER0ONE Lab — Blender add-on.

Adds a "ZER0ONE Lab" tab to the 3D Viewport sidebar (N panel) with two
actions:

  1. Render this scene
       Packs all external data into the .blend, uploads it and submits a
       cloud render job with the settings shown in the panel (GPU tier,
       budget cap, OptiX denoise, output format).
  2. Open Workstation
       Starts your Cloud Workstation (or opens it if one is already
       running) and opens the dashboard in your browser.

Finished frames are downloaded from the job page on app.zer0onelab.com;
the add-on does not pull them back into Blender.

Setup:
  - Install the .zip via Edit → Preferences → Add-ons → Install from Disk…
  - In the add-on preferences, paste an API key created at
    https://app.zer0onelab.com/en/account (API keys section).

Threading: network calls run in a background thread so Blender stays
responsive. Background threads never touch bpy; all values they need
are captured on the main thread, and results are handed back through a
queue that a bpy.app.timers callback drains on the main thread.
"""

from __future__ import annotations

import json
import os
import queue
import threading
import urllib.error
import urllib.request
import webbrowser

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, PointerProperty, StringProperty
from bpy.types import AddonPreferences, Operator, Panel, PropertyGroup

bl_info = {
    "name": "ZER0ONE Lab — Cloud Render",
    "author": "ZER0ONE",
    "version": (0, 4, 0),
    "blender": (4, 2, 0),
    "location": "View3D > Sidebar > ZER0ONE Lab",
    "description": "Send the current scene to ZER0ONE Lab cloud GPUs for rendering.",
    "warning": "Beta — needs an API key from app.zer0onelab.com",
    "doc_url": "https://github.com/0xxCool/zer0one-blender-addon",
    "tracker_url": "https://github.com/0xxCool/zer0one-blender-addon/issues",
    "category": "Render",
}

# ── Main-thread message pump ──────────────────────────────────────────
#
# Worker threads put (level, text, url_to_open_or_None) tuples here.
# _drain_messages() runs on the main thread via bpy.app.timers and is the
# only place that touches bpy or opens a browser.

_MESSAGES: "queue.Queue[tuple[str, str, str | None]]" = queue.Queue()
_STATE = {"busy": False, "last_level": "", "last_text": ""}


def _post_message(level: str, text: str, url: str | None = None) -> None:
    _MESSAGES.put((level, text, url))


def _redraw_sidebars() -> None:
    wm = bpy.context.window_manager
    if wm is None:
        return
    for window in wm.windows:
        for area in window.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()


def _popup(level: str, text: str) -> None:
    wm = bpy.context.window_manager
    if wm is None or not wm.windows:
        return
    icon = {"ERROR": "ERROR", "WARNING": "ERROR"}.get(level, "INFO")

    def draw(menu, _context):
        menu.layout.label(text=text)

    wm.popup_menu(draw, title="ZER0ONE Lab", icon=icon)


def _drain_messages() -> float | None:
    while True:
        try:
            level, text, url = _MESSAGES.get_nowait()
        except queue.Empty:
            break
        _STATE["last_level"] = level
        _STATE["last_text"] = text
        print(f"[ZER0ONE Lab] {level}: {text}")
        if level == "DONE":
            _STATE["busy"] = False
            continue
        _popup(level, text)
        if url:
            webbrowser.open(url)
    _redraw_sidebars()
    # Keep polling while a worker is running; stop once it reported DONE.
    return 0.25 if _STATE["busy"] else None


def _start_worker(target) -> None:
    _STATE["busy"] = True
    threading.Thread(target=target, daemon=True).start()
    if not bpy.app.timers.is_registered(_drain_messages):
        bpy.app.timers.register(_drain_messages, first_interval=0.25)


# ── HTTP helpers (thread-safe: no bpy access) ─────────────────────────


class ApiError(RuntimeError):
    def __init__(self, status: int, code: str, detail: str):
        super().__init__(f"HTTP {status}: {detail}")
        self.status = status
        self.code = code


def _post_json(base_url: str, path: str, api_key: str, payload: dict) -> dict:
    """POST JSON and return the parsed body. Raises ApiError on non-2xx."""
    url = f"{base_url.rstrip('/')}{path}"
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Accept", "application/json")
    req.add_header("Authorization", f"Bearer {api_key}")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        code, detail = "", str(e)
        try:
            body = json.loads(e.read().decode())
            if isinstance(body.get("errors"), list):
                code = ",".join(map(str, body["errors"]))
            else:
                code = str(body.get("error", ""))
            detail = code or detail
        except Exception:  # noqa: BLE001
            pass
        raise ApiError(e.code, code, detail) from e
    except urllib.error.URLError as e:
        raise ApiError(0, "unreachable", f"server unreachable ({e.reason})") from e


def _put_file(url: str, path: str) -> None:
    """Stream a local file to a presigned upload URL (single PUT)."""
    size = os.path.getsize(path)
    with open(path, "rb") as fh:
        req = urllib.request.Request(url, data=fh, method="PUT")
        req.add_header("Content-Type", "application/octet-stream")
        req.add_header("Content-Length", str(size))
        try:
            with urllib.request.urlopen(req, timeout=1800) as resp:
                if resp.status >= 300:
                    raise RuntimeError(f"upload returned HTTP {resp.status}")
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"upload failed: HTTP {e.code}") from e


_FRIENDLY = {
    "unauthorized": "API key not accepted. Check it in the add-on preferences.",
    "scope_render_required": "This API key has no render permission.",
    "scope_workstation_required": "This API key has no workstation permission.",
    "invalid_max_budget": "Budget cap must be between $1 and $10,000.",
    "insufficient_credits": "Not enough credit on your account. Top up on app.zer0onelab.com → Billing.",
    "estimate_exceeds_budget": "The cost estimate is above your budget cap. Raise the cap or reduce frames, resolution or samples.",
    "orchestrator_unreachable": "The render service is temporarily unreachable. Try again shortly.",
    "pro_required_for_multi_gpu": "Rendering on 2 or 4 GPUs needs ZER0ONE Lab Pro.",
    "pro_required_for_eea_only": "\"EEA data centres only\" needs ZER0ONE Lab Pro.",
    "frame_range_too_small_for_parallel_gpus": "The frame range is shorter than the number of GPUs.",
}


def _explain(err: Exception) -> str:
    if isinstance(err, ApiError):
        for code in err.code.split(","):
            if code in _FRIENDLY:
                return _FRIENDLY[code]
    return str(err)


# ── Preferences & scene settings ──────────────────────────────────────


class Zer0OneAddonPreferences(AddonPreferences):  # type: ignore[misc]
    bl_idname = __package__ or __name__

    api_key: StringProperty(  # type: ignore[valid-type]
        name="API Key",
        description="Create one at app.zer0onelab.com → Account → API keys",
        subtype="PASSWORD",
        default="",
    )
    base_url: StringProperty(  # type: ignore[valid-type]
        name="Server",
        description="Only change this for a staging or self-hosted server",
        default="https://app.zer0onelab.com",
    )

    def draw(self, context):  # noqa: D401
        layout = self.layout
        layout.prop(self, "api_key")
        layout.prop(self, "base_url")
        op = layout.operator("wm.url_open", text="Create an API key", icon="URL")
        op.url = f"{self.base_url.rstrip('/')}/en/account"


GPU_ITEMS = [
    ("a4000", "RTX A4000", "Best cost per frame for most scenes"),
    ("4090", "RTX 4090", "Faster, higher price per second"),
    ("a6000", "RTX A6000", "48 GB VRAM for heavy scenes"),
    ("h100", "H100 PCIe", "80 GB VRAM, highest price per second"),
]
OUTPUT_ITEMS = [
    ("png", "PNG", "PNG image sequence"),
    ("exr", "OpenEXR", "OpenEXR image sequence"),
    ("jpg", "JPEG", "JPEG image sequence"),
    ("mp4_h264", "MP4 (H.264)", "PNG frames plus an H.264 video at the scene's frame rate"),
]

PARALLEL_ITEMS = [
    ("1", "1 GPU", "Render on one node"),
    ("2", "2 GPUs (Pro)", "Split the frame range across 2 nodes — ZER0ONE Lab Pro"),
    ("4", "4 GPUs (Pro)", "Split the frame range across 4 nodes — ZER0ONE Lab Pro"),
]


class Zer0OneSceneSettings(PropertyGroup):  # type: ignore[misc]
    gpu_tier: EnumProperty(name="GPU", items=GPU_ITEMS, default="a4000")  # type: ignore[valid-type]
    max_budget: FloatProperty(  # type: ignore[valid-type]
        name="Budget cap ($)",
        description="A job whose estimate is above this is rejected; a job never costs more than this",
        default=5.0,
        min=1.0,
        max=10000.0,
        precision=2,
    )
    optix_denoise: BoolProperty(  # type: ignore[valid-type]
        name="OptiX denoise",
        description="Denoise Cycles frames with OptiX on the render node",
        default=False,
    )
    output_format: EnumProperty(name="Output", items=OUTPUT_ITEMS, default="png")  # type: ignore[valid-type]
    parallel_gpus: EnumProperty(name="GPUs", items=PARALLEL_ITEMS, default="1")  # type: ignore[valid-type]
    eea_only: BoolProperty(  # type: ignore[valid-type]
        name="EEA data centres only",
        description="Render only in data centres in the European Economic Area (ZER0ONE Lab Pro). "
        "Without it, EEA data centres are tried first anyway",
        default=False,
    )


def _prefs(context) -> Zer0OneAddonPreferences:
    return context.preferences.addons[__package__ or __name__].preferences  # type: ignore[return-value]


def _engine_of(scene) -> str | None:
    engine = scene.render.engine
    if engine == "CYCLES":
        return "cycles"
    if engine.startswith("BLENDER_EEVEE"):
        return "eevee"
    return None


# ── Operators ─────────────────────────────────────────────────────────


class Zer0OneOpsSubmitRender(Operator):  # type: ignore[misc]
    """Pack the current .blend and submit it as a ZER0ONE Lab render job"""

    bl_idname = "zer0one.submit_render"
    bl_label = "Render this scene"
    bl_options = {"REGISTER"}

    @classmethod
    def poll(cls, context):
        return not _STATE["busy"]

    def execute(self, context):
        prefs = _prefs(context)
        if not prefs.api_key:
            self.report({"ERROR"}, "Set an API key in the add-on preferences first.")
            return {"CANCELLED"}
        if not bpy.data.filepath:
            self.report({"ERROR"}, "Save the .blend once so it can be packed and uploaded.")
            return {"CANCELLED"}

        scene = context.scene
        settings = scene.zer0one_lab
        engine = _engine_of(scene)
        if engine is None:
            self.report({"ERROR"}, "Only Cycles and Eevee are supported. Switch the render engine.")
            return {"CANCELLED"}
        if scene.frame_start < 1:
            self.report({"ERROR"}, "The frame range must start at 1 or later. Change Frame Start.")
            return {"CANCELLED"}

        try:
            bpy.ops.file.pack_all()  # type: ignore[attr-defined]
        except RuntimeError:
            self.report({"WARNING"}, "Could not pack all external files; some textures may be missing.")
        bpy.ops.wm.save_mainfile()  # type: ignore[attr-defined]

        # Everything the worker needs is captured here, on the main thread.
        base_url = prefs.base_url.rstrip("/")
        api_key = prefs.api_key
        blend_path = bpy.data.filepath
        payload = {
            "gpuTier": settings.gpu_tier,
            "frameStart": scene.frame_start,
            "frameEnd": scene.frame_end,
            "resolution": f"{scene.render.resolution_x}x{scene.render.resolution_y}",
            "engine": engine,
            "samples": scene.cycles.samples if engine == "cycles" else scene.eevee.taa_render_samples,
            "outputFormat": settings.output_format,
            "maxBudgetCents": int(round(settings.max_budget * 100)),
            "useOptixDenoise": bool(settings.optix_denoise and engine == "cycles"),
            "parallelGpus": int(settings.parallel_gpus),
            "eeaOnly": bool(settings.eea_only),
        }

        def worker() -> None:
            try:
                res = _post_json(base_url, "/api/render/jobs", api_key, payload)
                job_id = res.get("job", {}).get("id")
                if not job_id:
                    raise RuntimeError("server did not return a job id")
                cents = res.get("estimate", {}).get("estimatedCents", 0)
                pres = _post_json(
                    base_url,
                    f"/api/render/jobs/{job_id}/presign-upload",
                    api_key,
                    {"filename": os.path.basename(blend_path)},
                )
                upload_url = pres.get("uploadUrl")
                if not upload_url:
                    raise RuntimeError("server did not return an upload URL")
                _post_message("INFO", "Uploading .blend …")
                _put_file(upload_url, blend_path)
                _post_json(base_url, f"/api/render/jobs/{job_id}/submit", api_key, {})
                _post_message(
                    "INFO",
                    f"Job queued, estimate ${cents / 100:.2f}. Opening the job page.",
                    f"{base_url}/en/renders/{job_id}",
                )
            except Exception as e:  # noqa: BLE001
                _post_message("ERROR", f"Render submit failed: {_explain(e)}")
            finally:
                _post_message("DONE", "")

        _start_worker(worker)
        self.report({"INFO"}, "Submitting render job …")
        return {"FINISHED"}


class Zer0OneOpsOpenWorkstation(Operator):  # type: ignore[misc]
    """Start your Cloud Workstation, or open it if one is already running"""

    bl_idname = "zer0one.open_workstation"
    bl_label = "Open Workstation"

    @classmethod
    def poll(cls, context):
        return not _STATE["busy"]

    def execute(self, context):
        prefs = _prefs(context)
        if not prefs.api_key:
            self.report({"ERROR"}, "Set an API key in the add-on preferences first.")
            return {"CANCELLED"}
        base_url = prefs.base_url.rstrip("/")
        api_key = prefs.api_key
        gpu_tier = context.scene.zer0one_lab.gpu_tier
        eea_only = bool(context.scene.zer0one_lab.eea_only)
        dashboard = f"{base_url}/en/workstation"

        def worker() -> None:
            try:
                _post_json(base_url, "/api/workstation/spawn", api_key, {"gpuTier": gpu_tier, "eeaOnly": eea_only})
                _post_message("INFO", "Workstation is starting. Opening the dashboard.", dashboard)
            except ApiError as e:
                if e.status == 409 and "workstation_already_active" in e.code:
                    _post_message("INFO", "Workstation already running. Opening the dashboard.", dashboard)
                else:
                    _post_message("ERROR", f"Workstation start failed: {_explain(e)}")
            except Exception as e:  # noqa: BLE001
                _post_message("ERROR", f"Workstation start failed: {e}")
            finally:
                _post_message("DONE", "")

        _start_worker(worker)
        self.report({"INFO"}, "Starting workstation …")
        return {"FINISHED"}


# ── Sidebar panel ─────────────────────────────────────────────────────


class Zer0OneLabPanel(Panel):  # type: ignore[misc]
    bl_label = "ZER0ONE Lab"
    bl_idname = "VIEW3D_PT_zer0one_lab"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "ZER0ONE Lab"

    def draw(self, context):
        layout = self.layout
        prefs = _prefs(context)
        if not prefs.api_key:
            layout.label(text="Set an API key in the add-on preferences", icon="ERROR")
            op = layout.operator("wm.url_open", text="Create an API key", icon="URL")
            op.url = f"{prefs.base_url.rstrip('/')}/en/account"
            return

        settings = context.scene.zer0one_lab
        col = layout.column()
        col.prop(settings, "gpu_tier")
        col.prop(settings, "max_budget")
        col.prop(settings, "output_format")
        row = col.row()
        row.enabled = context.scene.render.engine == "CYCLES"
        row.prop(settings, "optix_denoise")
        col.prop(settings, "parallel_gpus")
        col.prop(settings, "eea_only")

        col = layout.column(align=True)
        col.scale_y = 1.35
        col.operator(Zer0OneOpsSubmitRender.bl_idname, icon="RENDER_STILL")
        col.operator(Zer0OneOpsOpenWorkstation.bl_idname, icon="WORLD")

        if _STATE["busy"]:
            layout.label(text="Working …", icon="SORTTIME")
        elif _STATE["last_text"]:
            icon = "ERROR" if _STATE["last_level"] == "ERROR" else "INFO"
            layout.label(text=_STATE["last_text"], icon=icon)
        layout.label(text=f"Server: {prefs.base_url.replace('https://', '')}")


# ── Registration ──────────────────────────────────────────────────────


CLASSES = (
    Zer0OneAddonPreferences,
    Zer0OneSceneSettings,
    Zer0OneOpsSubmitRender,
    Zer0OneOpsOpenWorkstation,
    Zer0OneLabPanel,
)


def register() -> None:
    for c in CLASSES:
        bpy.utils.register_class(c)
    bpy.types.Scene.zer0one_lab = PointerProperty(type=Zer0OneSceneSettings)


def unregister() -> None:
    if bpy.app.timers.is_registered(_drain_messages):
        bpy.app.timers.unregister(_drain_messages)
    del bpy.types.Scene.zer0one_lab
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)


if __name__ == "__main__":
    register()
