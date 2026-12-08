# Streaming joints, not video: an N-of-1 measurement of phone-to-PC pose latency over five local transports

**Status: DRAFT, not for circulation.** No P1 session has been recorded yet (checked 8 Dec 2026), so every result
in this draft is a `TODO-DATA` placeholder. Nothing here is a finding. The hypotheses, measures and analysis come
from the preregistration ([P1-preregistration.md](P1-preregistration.md)), which was written before any P1 data
was analysed.

Markers used in this draft:
- `TODO-DATA` means a value that comes from a P1 session export through `tools.p1_report`. Fill it in only from
  that tool's output (see "Provenance of numbers").
- `TODO-CITE` means a reference still to be found and checked. None of these are filled in from memory.
- `TODO-OWNER` means a decision the owner has to make before submission.

---

## Abstract

Body-tracking on the edge usually means sending video to a server. Nymbus's dtom page takes a different path. A
phone or tablet runs pose estimation on the device and sends only 33 body landmarks per sample to a PC on the
same premises. We measure what that design costs on five local transports: USB with adb reverse (T1), Wi-Fi LAN
(T3), a mobile hotspot (T4) and a Tailscale overlay (T5). For each one we report end-to-end delay
(capture on the phone to display on the PC page), sample loss and measured data per hour. The study has one participant
and one capture device (N-of-1), and its three hypotheses were preregistered. **Results: TODO-DATA**.
On the T1 vs T3 p95 delay (H1) we found `TODO-DATA`. On T4 vs T3 loss (H2) we found `TODO-DATA`. For the joints
vs 720p video data ratio (H3), we give a modelled estimate rather than a test, because no video was measured:
`TODO-DATA`.

## 1. Introduction

Video is the default input for posture and movement tracking, and it is expensive in three ways. It uses
bandwidth, it identifies the person in it, and it ties the system to a server that can decode and store it. On
current phones, pose estimation is cheap enough to run on the device. The phone can then send skeletal
landmarks alone, and the receiving computer never sees an image.

Nymbus is a self-hosted personal-data system, and dtom is its posture and movement module. In dtom, a phone or
tablet runs MediaPipe Pose Landmarker (lite) in the browser and posts each joint sample to a server on the
owner's PC. The PC page then renders the twin and the derived per-minute records. Before this design is used
beyond one desk, we need to know three things:

1. How much delay does each transport add, and where does it arise (phone to server, or server to page)?
2. How often are samples lost, and does a hotspot lose more than Wi-Fi?
3. How large is the joints-only stream compared with the video it replaces?

This paper answers those three questions for one person, one device and the transports available at home.
We do not claim that the numbers generalise. The aim is a transparent, reproducible measurement procedure,
together with a first data point produced by it.

Contributions:
- A preregistered measurement protocol for joints-only pose streaming over local transports (§2, preregistered
  before data collection).
- An open-source logger and report tool (`tools/p1_latency.py`, `tools/p1_report.py`, AGPL-3.0) that turns
  session exports into the tables and the figure in this paper.
- A first N-of-1 dataset summary over T1, T3, T4 and T5 (`TODO-DATA`).

## 2. Method

### 2.1 Preregistration

The hypotheses, measures, exclusion rule and analysis below are copied from
[P1-preregistration.md](P1-preregistration.md), which was committed before any P1 data was analysed. Anything
not listed there is reported as exploratory.

- **H1** The T1 p95 end-to-end delay is lower than the T3 p95 end-to-end delay.
- **H2** Sample loss on T4 is higher than on T3.
- **H3** Joint data per hour is at most 1/15 of 720p video data per hour (overhead model: about 15–30×).
  Reported as a **modelled estimate**, not a test (see §2.8).

### 2.2 Setup

- **Capture device:** one Android tablet (`TODO-DATA`: model, OS version and browser version), on a stand facing
  the participant.
- **Pose model:** MediaPipe Pose Landmarker lite (float16), running in the tablet's browser. Each sample holds
  33 landmarks, as 3 world and 4 image numbers per landmark.
- **Receiver:** a desktop Linux PC (`lazarus`) running the dtom server (`apps/dtom/server.py`). The PC page shows
  the stream. Software version: `TODO-DATA` (the commit hash of the dtom build that was used).
- **Transports.** The study covers T1, T3, T4 and T5. T2 (USB tether) is not part of this study.

| ID | Transport | Path from tablet to PC | Server's label |
|---|---|---|---|
| T1 | USB, adb reverse | `adb reverse tcp:8765 tcp:8765`, page at `http://localhost:8765/phone` | `usb-adb` (loopback) |
| T3 | Wi-Fi LAN | same Wi-Fi, `https://<PC LAN IP>:8443/phone` | `wifi` (private address) |
| T4 | Mobile hotspot | PC joins the tablet's or a phone's hotspot | `hotspot` (192.168.43.0/24, 172.20.10.0/28, or `NYMBUS_HOTSPOT_NETS`) |
| T5 | Tailscale | tablet reaches the PC by its Tailscale address | `cloud` (100.64.0.0/10) |

The server labels each sample from the address it arrives from (`link_for` in `apps/dtom/server.py`). When the
address says nothing (for example, inside Docker), the page uses the "phone link" selector instead.

### 2.3 Procedure

The procedure is the one in the P1 capture checklist:

The step-by-step checklist for each transport is in [p1-capture.md](p1-capture.md).

1. Start dtom on the PC and open the PC page.
2. Set the phone link to the session's transport **before** pairing.
3. Connect the tablet over that transport and pair it.
4. The participant stays in the camera's view for about 10 minutes, so that joint samples keep flowing.
   A heartbeat with no person in view logs no samples.
5. Export the session as JSON (`twin-capture-YYYY-MM-DD-HH-MM.json`) and reload the page before the next transport,
   so that each export holds exactly one transport.

Exports stay outside the repository (`data/inbox/p1/`), because they hold the participant's own body data.

### 2.4 Measures

For each joint sample, the page records: page receive time, capture-to-page delay (end-to-end, e2e),
capture-to-server delay, sequence number, transport label, the phone-to-PC clock offset (`off_ms`), the best
round trip (`rtt_ms`), and the size of the sample's JSON request body as received by the server (`bytes`,
excluding HTTP and TLS headers). This is the export schema `nymbus.net_log.v2`. Older `net_log.v1` exports have
only the first five fields. The phone's capture time is converted to the PC clock with an offset estimated
from the minimum round trip.
From these logs, `tools/p1_latency.py` computes per transport and camera:

- end-to-end delay p50, p95 and p99 (ms), capture-to-server p50 and server-to-page p50;
- sample rate (Hz), from the receive-time span;
- loss %, as sequence gaps over (gaps + received);
- bytes per sample: the mean measured `bytes` (v2). For v1 exports, the fixed 1600-byte estimate is used and
  the row is labelled `estimated`;
- MB per hour = rate × 3600 × bytes per sample.
- clock offset `known` or `unknown` for each row: `unknown` for every v1 row.

### 2.5 Exclusion rule

A session whose clock offset is unknown is excluded, because its delays are not comparable across devices.

From `net_log.v2` onwards, every row carries its offset, so the rule can be checked from the export. Rows from
v1 exports are flagged `offset unknown` and are left out of the preregistered analysis. (The v1 page logged a row
only when an offset was present, but it did not record the value, so an export alone can't show it.)

### 2.6 Analysis

As preregistered: medians per transport with a bootstrap 95% confidence interval (samples resampled within
each transport, fixed seed). H1 compares p95 values and H2 compares loss percentages. No other tests are planned.

`tools/p1_report.py` uses a percentile bootstrap: 10,000 resamples with replacement within each transport, seed
1510 (`BOOT_N` and `BOOT_SEED` in `tools/p1_latency.py`), on offset-known rows only. It reports intervals for
p50 (preregistered) and p95. The p95 interval is an addition and counts as exploratory (§2.8).

### 2.7 Provenance of numbers

Every number in §3 must come from this command, run on the session exports:

    python -m tools.p1_report data/inbox/p1/twin-capture-*.json --out data/inbox/p1/p1-report.md

It writes `p1-report.md` (the table) and `p1-ecdf.svg` (the figure). The raw exports are never committed. For
each session, the table below records the export file name and its SHA-1, so that anyone holding the
exports can confirm the numbers came from them.

| Transport | Export file | SHA-1 | Recorded (date, local time) | Clock offset known? |
|---|---|---|---|---|
| T1 | TODO-DATA | TODO-DATA | TODO-DATA | TODO-DATA |
| T3 | TODO-DATA | TODO-DATA | TODO-DATA | TODO-DATA |
| T4 | TODO-DATA | TODO-DATA | TODO-DATA | TODO-DATA |
| T5 | TODO-DATA | TODO-DATA | TODO-DATA | TODO-DATA |

### 2.8 Deviations from the preregistration

Owner-approved changes, made on 8 Dec 2026 before any P1 session was recorded:

1. **H3 is reported as a modelled estimate, not tested.** The joints side is now measured (mean request body
   bytes per sample, §2.4). The 720p video side is still the 15–30× model; no video stream was recorded or
   measured. A comparison against a modelled reference can't confirm or refute H3, so §3.3 gives the modelled
   range and does not give a verdict.
2. **Payload size is measured** (`bytes` in `net_log.v2`) instead of the fixed 1600-byte estimate that the
   overhead model assumed.
3. **Bootstrap details** were fixed before data collection: percentile method, 10,000 resamples, seed 1510. The
   CI on p95 is an addition and is reported as exploratory.

## 3. Results

**No P1 session has been recorded yet. All values below are placeholders.**

### 3.1 Per-transport summary

Table 1 copies these columns from the `tools.p1_report` rows. Copy the values from the tool's output; do not retype or round them.

| link | camera | offset | samples | minutes | rate_hz | loss_pct | e2e_p50_ms | e2e_p95_ms | e2e_p99_ms | bytes_per_sample | mb_per_hour |
|---|---|---|---|---|---|---|---|---|---|---|---|
| usb-adb (T1) | TODO-DATA | TODO-DATA | TODO-DATA | TODO-DATA | TODO-DATA | TODO-DATA | TODO-DATA | TODO-DATA | TODO-DATA | TODO-DATA | TODO-DATA |
| wifi (T3) | TODO-DATA | TODO-DATA | TODO-DATA | TODO-DATA | TODO-DATA | TODO-DATA | TODO-DATA | TODO-DATA | TODO-DATA | TODO-DATA | TODO-DATA |
| hotspot (T4) | TODO-DATA | TODO-DATA | TODO-DATA | TODO-DATA | TODO-DATA | TODO-DATA | TODO-DATA | TODO-DATA | TODO-DATA | TODO-DATA | TODO-DATA |
| cloud (T5) | TODO-DATA | TODO-DATA | TODO-DATA | TODO-DATA | TODO-DATA | TODO-DATA | TODO-DATA | TODO-DATA | TODO-DATA | TODO-DATA | TODO-DATA |

The full tool output also has `files`, `cap_to_server_p50_ms`, `server_to_page_p50_ms` and `bytes_src`. Those go
in an appendix table.

Median end-to-end delay with bootstrap 95% CI per transport (offset-known rows only): `TODO-DATA`, from the
report's CI table.

### 3.2 Delay distribution

**Figure 1: TODO-DATA.** This will be the empirical CDF of end-to-end delay, one curve per transport:
`p1-ecdf.svg` from the command in §2.7. It is not committed until it is generated from real P1 exports.

### 3.3 Hypotheses

| Hypothesis | Comparison | Result |
|---|---|---|
| H1 | T1 p95 e2e < T3 p95 e2e | TODO-DATA |
| H2 | T4 loss % > T3 loss % | TODO-DATA |
| H3 | joints MB/h ≤ 1/15 of 720p video MB/h | Modelled estimate only (§2.8): joints TODO-DATA MB/h (measured); video TODO-DATA MB/h (modelled, 15–30×) |

### 3.4 Exploratory

None yet. Anything not in §2.6 goes here and is labelled exploratory.

## 4. Related work (stub)

To be written. Areas to cover, with no references filled in yet:

- On-device pose estimation for phones and browsers: MediaPipe / BlazePose (`TODO-CITE`), plus lightweight
  alternatives (`TODO-CITE`).
- Edge vs cloud offloading for vision workloads, and the latency budgets for interactive feedback (`TODO-CITE`).
- Telerehabilitation and remote movement assessment that send skeletons instead of video (`TODO-CITE`).
- Privacy by data minimisation: sending features instead of raw sensor streams (`TODO-CITE`).
- Measuring latency on Wi-Fi, mobile hotspots and overlay networks such as WireGuard/Tailscale (`TODO-CITE`).
- N-of-1 and single-case designs in personal informatics (`TODO-CITE`).

## 5. Limitations

- **N-of-1, single device.** There is one participant, one tablet, one PC and one home network. Results describe
  this setup, not the transports in general. With one session per transport, the confidence intervals reflect
  variation within that session, not between sessions or days.
- **Short sessions.** At about 10 minutes per transport, rare stalls such as Wi-Fi roaming or hotspot power
  saving may not appear at all.
- **Clock offset.** Delays rely on a phone-to-PC clock offset estimated from the minimum round trip. Asymmetric
  paths (common on hotspots and relayed Tailscale paths) bias it. The offset is now recorded (§2.5), but
  recording it doesn't remove the bias.
- **Transport labels.** Labels come from the sender's address, with a manual page selector as fallback. The
  selector defaults to Wi-Fi (T3). Inside Docker the address is uninformative, so a session run there depends on
  the selector being set correctly before pairing.
- **Loss attribution.** Loss is counted per camera over a whole export and assigned to the transport used most
  in that file. That is why each export must hold exactly one transport.
- **H3 is a modelled estimate.** The joints side is measured as JSON body bytes. That excludes HTTP and TLS
  headers, so it understates bytes on the wire. The video side is a modelled 15–30× factor
  (`tools/p1_report.py`); no video was recorded or measured. A measured 720p reference stream would be needed to
  test H3 (§2.8).
- **No accuracy claims.** This paper measures transport only. It makes no claim about pose accuracy, posture
  quality or health.

## 6. Conclusion

`TODO-DATA`. Written once §3 is filled in.

## Data and code availability

The code is in this repository (AGPL-3.0-or-later): `apps/dtom/` (capture and logging), `tools/p1_latency.py` and
`tools/p1_report.py` (analysis), and the tests in `tests/test_p1_latency.py` and `tests/test_p1_report.py`
(synthetic fixtures only). The raw session exports are the participant's personal data and are not published.
`TODO-OWNER`: decide whether the derived per-transport table (§3.1) and the delay arrays behind Figure 1 are
released.
