# ZER0ONE Lab Blender Add-on: render your scene on cloud GPUs from Blender

A sidebar panel for Blender 4.2 and newer that packs the current `.blend`, uploads it and submits a render job to [ZER0ONE Lab](https://zer0onelab.com/), a cloud render service on dedicated GPUs. You pick the GPU, a cost limit and the output format in Blender; you follow the job and download the frames on the job page.

## Install

1. Download `zer0one_lab_<version>.zip` from [Releases](https://github.com/0xxCool/zer0one-blender-addon/releases). Do not unzip it.
2. In Blender: `Edit → Preferences → Add-ons → Install from Disk…` and pick the zip.
3. Enable **ZER0ONE Lab — Cloud Render**.
4. In the add-on preferences, paste an API key. You create keys in your account at [app.zer0onelab.com](https://app.zer0onelab.com/en/account).

## Usage

Open the 3D Viewport sidebar (`N`) and the **ZER0ONE Lab** tab.

| Setting | What it does |
|---|---|
| GPU | RTX A4000, RTX 4090, RTX A6000 or H100 PCIe |
| Budget cap ($) | A job whose estimate is above this is rejected, and a job never costs more than this ($1 to $10,000) |
| Output | PNG (16-bit), JPEG, OpenEXR multilayer with render passes, or MP4 (PNG frames plus an H.264 video at the scene's frame rate) |
| OptiX denoise | Denoises Cycles frames on the render node (Cycles only) |
| GPUs | 1, or 2/4 nodes that split the frame range (ZER0ONE Lab Pro) |
| EEA data centres only | Renders only in data centres in the European Economic Area (ZER0ONE Lab Pro). Without it, EEA data centres are tried first anyway; the job page shows where the job ran |

- **Render this scene** saves the file, packs external data (textures etc.) into it, uploads it and queues the job. The frame range, resolution and samples come from your scene. When the job is queued, the add-on shows the estimated cost and opens the job page in your browser.
- **Open Workstation** starts your Cloud Workstation, a browser-based environment with Blender on a cloud GPU, or opens the dashboard if one is already running.

Jobs need enough credit on your account; you are charged per second of GPU time after the job finishes, and failed jobs are free. Finished frames are downloaded from the job page (or with `zer0one download <jobId>`); the add-on does not load them back into Blender.

Limits: Cycles and Eevee only (no Workbench). The frame range must start at frame 1 or later.

## Cost example

240 frames of a 1080p car turntable in Cycles (OptiX, 128 samples) rendered on an RTX A4000 in 3 min 18 s. Prices per GPU tier are on [zer0onelab.com](https://zer0onelab.com/en#pricing). Benchmark write-up: [The cheapest GPU for Blender renders isn't the fastest](https://zer0one.codes/en/insights/rtx-a4000-cost-optimal-blender-cloud).

## Requirements

- Blender 4.2 or newer (render jobs currently run on Blender 4.2.3)
- A ZER0ONE Lab account and an API key

## Related tooling

- [zer0one-cli](https://github.com/0xxCool/zer0one-cli): the same service from the command line.

## About

Built by [Michael Jajagin](https://www.linkedin.com/in/zer0one) at [ZER0ONE](https://zer0one.codes/), a senior software engineering studio in Odžaci, Serbia. Released under the [MIT License](LICENSE). Bugs and requests: [open an issue](https://github.com/0xxCool/zer0one-blender-addon/issues).

## Changelog

- **0.4.0:** MP4 output, 2/4-GPU split and "EEA data centres only" (both Pro); clear messages for Pro-only options.
- **0.3.1:** Clear messages when credit is missing or the estimate is above the budget cap.
- **0.3.0:** GPU, cost limit, output format and OptiX denoise selectable in the panel. Fixed: status and error messages were lost because they were reported from a background thread; a running workstation was reported as an error; frame ranges starting at 0 failed with an unclear server error. Removed the "Send to running Workstation" placeholder.
- **0.2.0:** Upload from Blender and job submission.
- **0.1.0:** First release.
