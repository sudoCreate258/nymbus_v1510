# Spike: can OpenCap Monocular run fully offline on lazarus? (4 Dec 2026)

Upstream: github.com/utahmobl/opencap-monocular at 48e9456 (12 Nov 2026), read in a scratch clone outside the repo.
Paper: arXiv 2603.24733. No app changes, no minute changes, no video processed, nothing installed.

## Verdict

**Not as shipped.** There are three blockers:

1. **No usable GPU.** The pipeline is built for CUDA, and lazarus has no NVIDIA card.
   - WHAM's config hardcodes `DEVICE = 'cuda'`.
   - `initialize_wham()` calls `torch.cuda.get_device_name()` unconditionally, so it crashes before it starts.
   - A CPU run is possible only with local patches (listed below), which upstream doesn't support.
2. **No kinetics in the local pipeline.** The standalone path produces joint **angles** only, with no joint moments and no muscle forces.
   - The paper's kinetics (GRF, knee moments) come from a physics simulation plus ML step that isn't in this repo.
   - The API reaches it through `dynamics/opencap-processing-grf`, which is not included and which downloads sessions from OpenCap's servers.
3. **Two cloud calls at run time, unless they are switched off or the network is cut.** See "Cloud calls".

A fully offline **kinematics-only** run on CPU is feasible with patches, a one-time online install, and the owner's own SMPL registration. Runtime is **not measured**; see "Runtime".

## lazarus vs requirements

| | Upstream needs | lazarus |
|---|---|---|
| GPU | NVIDIA, driver ≥ 520, CUDA 11.8–12.x (Docker: nvidia-container-toolkit) | Intel HD 530 + AMD Radeon R7 M465X (GCN 1.0, "Cape Verde"): no CUDA, no ROCm support → **CPU only** |
| CPU | (not specified) | i7-6820HQ, 4 cores / 8 threads, 2016 |
| RAM | (not specified; ViTPose-H ≈ 630 M params, VideoLLaMA3-2B ≈ 3 GB) | 31 GiB: enough |
| Disk | conda env + checkpoints ≈ 10–15 GB (estimate) | 99 GB free: enough |
| OS / Python | Ubuntu 20.04/22.04, Python 3.9, conda | Ubuntu 22.04, Python 3.10, **no conda** |

## Install steps (upstream INSTALL_SLIM.md), network marked

Every install step needs the network. That's acceptable for a one-time install, but the run itself must not.

1. `git clone --recursive` (GitHub: ViTPose submodule, DPVO not needed).
2. `conda create -n opencap-mono-slim python=3.9`. This needs conda/miniforge first, which isn't installed and would be a new install the owner must approve.
3. `pip install torch==2.1.2+cu118 torchvision==0.16.2+cu118` (download.pytorch.org). **For lazarus, use the CPU wheels instead.**
4. `conda install -c opensim-org opensim=4.4=py39np121` (pins numpy 1.21.6).
5. `pip install openmim && mim install mmcv-full==1.7.2`. On CPU there's no prebuilt CUDA match, so mmcv-full compiles from source (slow, and can fail).
6. `pip install -r installation/requirements_slim.txt` (PyPI).
7. `pip install -e WHAM/third-party/ViTPose` and `pip install -e slahmr/`.
8. Model files:
   - **SMPL and SMPLify body models.** `WHAM/fetch_demo_data.sh` prompts for MPI (is.tue.mpg.de) **usernames and passwords**. The owner registers, accepts the licence and runs this himself; I must not handle the credentials.
   - **WHAM checkpoints and SMPL auxiliary data** from Google Drive via `gdown`.
   - **ViTPose-H wholebody checkpoint**, from the ViTPose release.
   - **`yolov8x.pt`**. If it's missing, ultralytics downloads it on first use. Put it in place during install.
9. `make setup-intrinsics`, which syncs phone camera intrinsics from GitHub (opencap-org/opencap-core). For our own camera we would supply our own intrinsics pickle instead.
10. `.env`: `API_TOKEN`, `API_URL` and `MONO_API_KEY` are for the OpenCap API and its worker, and are **not needed** by `run_mono_standalone.py`.

## Cloud calls

Calls that happen **at run time** in `run_mono_standalone.py`:

| Where | What leaves the machine | How to stop it |
|---|---|---|
| `utils/utils_activity_classification.py` (via `optimization.py`) | When `activity` isn't passed, POSTs the **video file path**, fps and frame count to VideoLLaMA3 at a **hardcoded University of Utah IP, `http://155.98.9.60:8400`** (the default when `VIDEOLLAMA_URL` is unset). The file itself isn't sent; that server expects a shared volume. | Always pass `activity="squat"`; this also sets the flat-floor assumption. Or set `VIDEOLLAMA_URL` to localhost. |
| `visualization/automation.py`, using the `opencap-visualizer` package 1.5.0 | Renders `viewer_mono.webm` by loading the **hosted viewer `https://opencap-visualizer.onrender.com/`** in headless Chromium (Playwright), with our `mono.json` loaded into that remote page. | Skip the video step (we keep `mono.json`, `.mot` and `.trc`), or point `dev_server_url` at a locally built viewer. |
| ultralytics (YOLOv8 person detector) | Downloads weights if `yolov8x.pt` is missing. Ultralytics also has usage analytics (`settings sync`), on by default in recent versions. | Pre-place the weights and run `yolo settings sync=False`. |

Paths that need the cloud but that the standalone run doesn't use:
- `mono_api.py`: OpenCap API token and session download.
- `dynamics/opencap-processing-grf/batchDownload.py`: kinetics.
- Slack webhook.
- Uploading results to the cloud, which also deletes the local copies (`DELETE_LOCAL_AFTER_UPLOAD=true`).

**Recommendation:** whatever the patches, run the pipeline inside `docker run --network none` (or `unshare -n`). "Nothing leaves the machine" then holds by construction, not by grep. A missed call fails loudly instead of leaking.

## Patches needed for a CPU run (not made; spike only)

- `WHAM/configs/config.py`: `DEVICE = 'cpu'`.
- `WHAM/demo.py`, `initialize_wham()`: guard the two `torch.cuda.get_device_*` log lines.
- `run_mono_standalone.py`: `use_gpu=False` (`optimization.py` already falls back to CPU when CUDA is absent), `activity="squat"`, and drop or skip `automate_recording`.
- mmcv-full CPU build (source compile) or the `mmcv` lite package if ViTPose's ops allow it. Untested.
- Intrinsics: the default `examples/Intrinsics/iphone12Pro_intrinsics.pickle` **is not in the repo**. We need a pickle for our camera (or an iPhone model listed in the synced intrinsics), plus `calib.txt` and a metadata YAML (height, mass, sex).

## Output files (standalone path)

Written under `results/<case>/<video>/`:
- `ik_results.pkl` and `OpenSim/…/*.mot`: **joint angles** from OpenSim IK on the LaiUhlrich2022 model (hip, knee and ankle angles, pelvis translations).
- `*.trc`: virtual marker trajectories.
- `OpenSim/Model/…/LaiUhlrich2022_scaled_no_patella.osim`: the scaled model (from height and mass).
- `mono.json` for the OpenCap viewer, and `viewer_mono.webm` only if the cloud viewer step runs.

**Not produced:**
- **Joint moments.** `utils/opensim/utils_opensim.py` has `runIDTool` (OpenSim Inverse Dynamics), but **nothing calls it**. ID also needs external loads (GRF), which come from the missing dynamics step.
- **Muscle forces.** `utils_mot.py` can *read* a `muscle_forces` file, but nothing in this repo computes one.
- **GRF / kinetics.** These come from the separate opencap-processing simulations (CasADi tracking simulation plus ML, per the paper), reached only through the cloud session flow. Running those locally would be a second spike: a separate repo with heavy solvers (CasADi/IPOPT) and its own install, and the paper's ML GRF model may not be public.

## Runtime per 30 s clip

**Not measured.** It's blocked on (a) the owner's SMPL registration and (b) a conda install plus the CPU patches above. The upstream README gives no timings.

Squat video at 30–60 fps is 900–1,800 frames. The heaviest stage is YOLOv8x plus ViTPose-H run on every frame. On a 4-core 2016 laptop CPU that stage alone is probably on the order of **tens of minutes per clip**, before WHAM, the 75-iteration pose optimization and OpenSim IK. This is a rough estimate, not a benchmark. On a recent NVIDIA GPU the same clip is reported as minutes.

If a number is wanted without the SMPL files, a **component benchmark** is possible: YOLO plus ViTPose-H only, on a synthetic clip, under `--network none`. Label it a stage benchmark, not a pipeline runtime.

## Licence (matters for Nymbus)

- OpenCap Monocular is **PolyForm Noncommercial 1.0.0**, and the SMPL/SMPL-X body models are **MPI non-commercial research only**.
- Personal research use on lazarus is fine.
- It can't ship in Nymbus or feed a commercial product (the co-op stage) without separate licences from the authors and from MPI.
- It's also incompatible with folding the code into this AGPL repo. Keep it external.

## If we continue

1. Owner: register at smpl.is.tue.mpg.de and smplify.is.tue.mpg.de, and approve a miniforge install (user-local, no system packages).
2. Me, in a scratch dir outside the repo:
   - build a CPU env;
   - apply the patches above;
   - run one 30 s squat clip (synthetic or the owner's own local video) under `--network none`;
   - time each stage and list the output files.
3. Kinetics (moments and muscle forces) would be a separate spike on opencap-processing.
4. Anything that feeds Nymbus would be its **own record type**, not minutes (minute freeze until 10 Dec, and the drive/insoles rule).
