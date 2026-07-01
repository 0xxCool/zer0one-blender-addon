# ZER0ONE Lab — Blender add-on

Send Blender scenes to **ZER0ONE Lab** Cloud GPUs and open your Cloud
Workstation directly from Blender.

## Install

1. Grab the latest `zer0one_lab_<version>.zip` from the
   [Releases](https://github.com/0xxCool/zer0one-blender-addon/releases) page.
2. In Blender: `Edit → Preferences → Add-ons → Install…` and pick the zip.
3. Enable the add-on. Open its preferences and paste an API key created at
   [app.zer0onelab.com → Account → API-Keys](https://app.zer0onelab.com/de/account).

## Use

Open the sidebar (`N`), switch to the **ZER0ONE Lab** tab. You get three
buttons:

| Action | What it does |
|---|---|
| Render this scene → Cinema Render | Packs external data, uploads the .blend directly to R2, and submits the render job — full end-to-end from Blender (v0.2+) |
| Open Workstation | Spawns or opens your Cloud Workstation (VS Code + Blender preinstalled) in your browser |
| Send to running Workstation | Pushes the current `.blend` into your workstation's `/workspace/` (arrives in 0.2) |

## Build from source

```sh
./scripts/build.sh
# → dist/zer0one_lab_0.1.0.zip
```

Blender 4.2 LTS+ is required.

## License

MIT © ZER0ONE Lab
