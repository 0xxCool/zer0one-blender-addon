"""ZER0ONE Lab — Blender add-on.

Adds a "ZER0ONE Lab" sidebar panel to Blender 4.2 LTS+ with three
actions:

  1. Render this scene → Cinema Render
       Pack all external data into the .blend, upload, submit a
       cloud render job.
  2. Open Workstation
       Spawn or open your live Cloud Workstation (VS Code + Blender
       preinstalled) in the browser.
  3. Send to running Workstation
       Push the current .blend into your workstation's /workspace/
       via a presigned R2 upload.

Setup:
  - Install the .zip via Edit → Preferences → Add-ons → Install…
  - Add-on preferences panel: paste an API key created at
    https://app.zer0onelab.com/de/account (API-Keys section).

The add-on stores the API key in Blender's user preferences (encrypted
by Blender's config store when supported, plain otherwise) — same
security posture as any other Blender add-on with credentials.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import urllib.error
import urllib.request

import bpy
from bpy.props import StringProperty
from bpy.types import AddonPreferences, Operator, Panel

bl_info = {
    "name": "ZER0ONE Lab — Send to Cinema Render",
    "author": "ZER0ONE Lab",
    "version": (0, 2, 0),
    "blender": (4, 2, 0),
    "location": "View3D > Sidebar > ZER0ONE Lab",
    "description": "Send Blender scenes to ZER0ONE Lab Cloud GPUs for rendering.",
    "warning": "Beta — needs an API key from app.zer0onelab.com",
    "doc_url": "https://zer0onelab.com",
    "category": "Render",
}

# ── HTTP helper ───────────────────────────────────────────────────────


def _post_json(base_url: str, path: str, api_key: str, payload: dict) -> dict:
    """POST JSON, return parsed JSON.  Raises on non-2xx with the
    server's error message when available."""
    url = f"{base_url.rstrip('/')}{path}"
    body = json.dumps(payload).encode()
    req = urllib.request.Request(url, data=body, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Accept", "application/json")
    req.add_header("Authorization", f"Bearer {api_key}")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode())
            return data
    except urllib.error.HTTPError as e:
        try:
            err = json.loads(e.read().decode()).get("error", str(e))
        except Exception:
            err = str(e)
        raise RuntimeError(f"HTTP {e.code}: {err}") from e


def _put_file(url: str, path: str) -> None:
    """PUT a local file to a presigned R2 URL (single-shot, ≤ 5 GB).
    Streams from disk so we don't load the whole .blend into RAM.
    Raises RuntimeError on non-2xx."""
    size = os.path.getsize(path)
    # urllib.request.urlopen needs a file-like with `read`, and it will
    # read the full stream.  For a synchronous PUT this is fine.
    with open(path, "rb") as fh:
        req = urllib.request.Request(url, data=fh, method="PUT")
        req.add_header("Content-Type", "application/octet-stream")
        req.add_header("Content-Length", str(size))
        try:
            with urllib.request.urlopen(req, timeout=1800) as resp:
                if resp.status >= 300:
                    raise RuntimeError(f"R2 PUT returned {resp.status}")
        except urllib.error.HTTPError as e:
            raise RuntimeError(
                f"R2 PUT {e.code}: {e.read().decode()[:200]}",
            ) from e


# ── Preferences ───────────────────────────────────────────────────────


class Zer0OneAddonPreferences(AddonPreferences):  # type: ignore[misc]
    bl_idname = __package__ or __name__

    api_key: StringProperty(  # type: ignore[valid-type]
        name="API Key",
        description="Create one at https://app.zer0onelab.com/de/account",
        subtype="PASSWORD",
        default="",
    )
    base_url: StringProperty(  # type: ignore[valid-type]
        name="Server",
        description="Override for staging / self-hosted deployments",
        default="https://app.zer0onelab.com",
    )

    def draw(self, context):  # noqa: D401
        layout = self.layout
        layout.prop(self, "api_key")
        layout.prop(self, "base_url")
        layout.label(text="Need a key? Open your ZER0ONE Lab account →", icon="URL")
        layout.operator("wm.url_open", text="Open account settings").url = (  # type: ignore[attr-defined]
            f"{self.base_url}/de/account"
        )


def _prefs(context) -> Zer0OneAddonPreferences:
    return context.preferences.addons[__package__ or __name__].preferences  # type: ignore[return-value]


# ── Operators ─────────────────────────────────────────────────────────


class Zer0OneOpsSubmitRender(Operator):  # type: ignore[misc]
    """Pack the current .blend and submit it as a Cinema Render job."""

    bl_idname = "zer0one.submit_render"
    bl_label = "Render this scene → Cinema Render"
    bl_options = {"REGISTER"}

    def execute(self, context):
        prefs = _prefs(context)
        if not prefs.api_key:
            self.report({"ERROR"}, "Set an API key in the add-on preferences first.")
            return {"CANCELLED"}

        # Save the file if it hasn't been saved yet — pack_all needs a
        # target path to write.
        if not bpy.data.filepath:
            self.report({"ERROR"}, "Save the .blend at least once so ZER0ONE Lab can pack it.")
            return {"CANCELLED"}

        # Pack all external data into the .blend so nothing goes missing
        # on the render pod.
        try:
            bpy.ops.file.pack_all()  # type: ignore[attr-defined]
        except Exception:
            self.report({"WARNING"}, "pack_all failed — textures may be missing on the pod.")
        bpy.ops.wm.save_mainfile()  # type: ignore[attr-defined]

        scene = context.scene
        payload = {
            "gpuTier": "a4000",  # Beta MVP — server picks best-fit later
            "frameStart": scene.frame_start,
            "frameEnd": scene.frame_end,
            "resolution": f"{scene.render.resolution_x}x{scene.render.resolution_y}",
            "engine": "cycles" if scene.render.engine == "CYCLES" else "eevee",
            "samples": (
                scene.cycles.samples if scene.render.engine == "CYCLES" else scene.eevee.taa_render_samples
            ),
            "outputFormat": "png",
            "maxBudgetCents": 500,
        }

        blend_path = bpy.data.filepath  # captured on main thread for worker
        filename = os.path.basename(blend_path)

        def worker() -> None:
            try:
                # 1. Draft job
                res = _post_json(prefs.base_url, "/api/render/jobs", prefs.api_key, payload)
                job_id = res.get("job", {}).get("id", "?")
                est = res.get("estimate", {})
                cents = est.get("estimatedCents", 0)

                # 2. Presigned R2 PUT URL
                pres = _post_json(
                    prefs.base_url,
                    f"/api/render/jobs/{job_id}/presign-upload",
                    prefs.api_key,
                    {"filename": filename},
                )
                upload_url = pres.get("uploadUrl")
                if not upload_url:
                    raise RuntimeError("no uploadUrl in presign response")

                # 3. Stream the packed .blend directly to R2
                _put_file(upload_url, blend_path)

                # 4. Flip to queued — the picker takes it from here
                _post_json(
                    prefs.base_url,
                    f"/api/render/jobs/{job_id}/submit",
                    prefs.api_key,
                    {},
                )

                self.report(  # type: ignore[misc]
                    {"INFO"},
                    f"✓ job {job_id} queued — ~${cents / 100:.2f}. Watch at {prefs.base_url}/de/renders/{job_id}",
                )
            except Exception as e:  # noqa: BLE001
                self.report({"ERROR"}, f"submit failed: {e}")  # type: ignore[misc]

        threading.Thread(target=worker, daemon=True).start()
        self.report({"INFO"}, "uploading + submitting render job…")
        return {"FINISHED"}


class Zer0OneOpsOpenWorkstation(Operator):  # type: ignore[misc]
    """Spawn (or open) the caller's Cloud Workstation."""

    bl_idname = "zer0one.open_workstation"
    bl_label = "Open Workstation"

    def execute(self, context):
        prefs = _prefs(context)
        if not prefs.api_key:
            self.report({"ERROR"}, "Set an API key in the add-on preferences first.")
            return {"CANCELLED"}

        def worker() -> None:
            try:
                res = _post_json(
                    prefs.base_url,
                    "/api/workstation/spawn",
                    prefs.api_key,
                    {"gpuTier": "a4000"},
                )
                if res.get("error") == "workstation_already_active":
                    self.report({"INFO"}, "Workstation already active — opening dashboard.")  # type: ignore[misc]
                else:
                    self.report({"INFO"}, "✓ workstation spawning — opening dashboard.")  # type: ignore[misc]
                bpy.ops.wm.url_open(url=f"{prefs.base_url}/de/workstation")  # type: ignore[attr-defined]
            except Exception as e:  # noqa: BLE001
                self.report({"ERROR"}, f"spawn failed: {e}")  # type: ignore[misc]

        threading.Thread(target=worker, daemon=True).start()
        return {"FINISHED"}


class Zer0OneOpsSendToWorkstation(Operator):  # type: ignore[misc]
    """Placeholder — presigned R2 upload lands in 0.2."""

    bl_idname = "zer0one.send_to_workstation"
    bl_label = "Send to running Workstation"

    def execute(self, context):  # noqa: D401
        prefs = _prefs(context)
        self.report(  # type: ignore[misc]
            {"INFO"},
            "Sync from Blender into /workspace/ arrives in add-on 0.2.  For now, "
            f"open your workstation at {prefs.base_url}/de/workstation and use its Files panel.",
        )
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
            layout.label(text="Set API key in add-on preferences", icon="ERROR")
            layout.operator("wm.url_open", text="Get a key").url = f"{prefs.base_url}/de/account"  # type: ignore[attr-defined]
            return
        col = layout.column(align=True)
        col.scale_y = 1.35
        col.operator(Zer0OneOpsSubmitRender.bl_idname, icon="RENDER_STILL")
        col.operator(Zer0OneOpsOpenWorkstation.bl_idname, icon="WORLD")
        col.operator(Zer0OneOpsSendToWorkstation.bl_idname, icon="EXPORT")

        layout.separator()
        layout.label(text=f"Server: {prefs.base_url.replace('https://', '')}")


# ── Registration ──────────────────────────────────────────────────────


CLASSES = (
    Zer0OneAddonPreferences,
    Zer0OneOpsSubmitRender,
    Zer0OneOpsOpenWorkstation,
    Zer0OneOpsSendToWorkstation,
    Zer0OneLabPanel,
)


def register() -> None:
    for c in CLASSES:
        bpy.utils.register_class(c)


def unregister() -> None:
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)


# tempfile still unused; keep import for future features.
_ = tempfile


if __name__ == "__main__":
    register()
