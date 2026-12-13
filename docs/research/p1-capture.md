# P1 capture checklist (T1 USB, T3 Wi-Fi, T4 hotspot, T5 Tailscale)

This is the procedure for the P1 sessions in [p1-preprint.md](p1-preprint.md). The preregistration is in
[P1-preregistration.md](P1-preregistration.md). Record one session per transport, about 10 minutes each, one
export per session. Exports hold the participant's body data. They go in `data/inbox/p1/` and never into git.

## Before the first session (once)

- [ ] Update the dtom checkout that serves the page (`nymbus_v1510/`, the `nymbus-dtom` user service) to a
      `develop` that includes the `net_log.v2` export, **then restart the server**:

          git -C ~/hot/business/nymbus_v1510 pull --ff-only origin develop
          systemctl --user restart nymbus-dtom

      The page reloads itself when it changes, but the server does not. Without the restart, the export is v2
      but every `bytes` value is empty. Older pages export v1, which has no clock offset; v1 sessions are
      flagged `offset unknown` and excluded.
- [ ] dtom runs **on the host**, not in Docker. The transport label comes from the address samples arrive from,
      and inside Docker that address says nothing, so only the selector would be used.
- [ ] `mkdir -p data/inbox/p1`
- [ ] Note the tablet model, Android version and browser version for the preprint (§2.2).
- [ ] Have the tablet charged and on a stand, with the participant in full view at the usual distance.
- [ ] **ROM body model on.** The PC page shows `Scan done` (or `Auto scan · coverage …`) next to the scan button.
      If it shows `Scan: not started`, run **Start body scan** once before the first session. Without a finished
      scan the export's `body_model` is `null`: it has no `range_of_motion_deg`, and the twin's range-of-motion
      trend (`dtom_rom_trend`) stays empty.

## Every session

1. Open the PC page, http://localhost:8765, and **reload it** so that the new session starts empty.
2. Set **phone link** in the PC page to this session's transport **before pairing**.
3. Connect and pair the tablet as described in that transport's section below.
4. Check the phone line in the PC page: it shows `streaming`, a delay and a rate.
5. Stay in view for **10 minutes**. A heartbeat with no person logs no samples.
6. Click **Export session JSON**, then move the file to `data/inbox/p1/`.
7. Check the export (summary only; no raw data is printed):

       python3 -m tools.p1_latency data/inbox/p1/<file>.json

   The row must show the expected link, offset `known` and bytes_src `measured`.
   - If offset is `unknown`, the page is older than v2. Update it and record the session again.
   - If offset is `known` but bytes_src is `estimated`, the server is older than the page. Run
     `systemctl --user restart nymbus-dtom` and record the session again.
   Then check that the export carries the ROM body model (prints the joint count only, no values):

       python3 -c "import json,sys; b=json.load(open(sys.argv[1])).get('body_model') or {}; print(len(b.get('range_of_motion_deg') or {}), 'ROM joints')" data/inbox/p1/<file>.json

   It must print more than `0 ROM joints`. If it prints 0, finish a body scan and record the session again.
8. Write a line in `data/inbox/p1/sessions.md`. That file stays local; do not commit it:
   `T? · file · sha1 (sha1sum <file>) · date and time · notes (anything unusual)`.

## T1 USB (adb reverse), selector "USB, adb reverse (T1)"

- [ ] Plug in the tablet over USB. Running `adb devices` lists it as `device`.
- [ ] `adb reverse tcp:8765 tcp:8765`
- [ ] On the tablet, open http://localhost:8765/phone and enter the code.
- [ ] The export's link is `usb-adb`.

## T3 Wi-Fi, selector "Wi-Fi (T3)"

- [ ] The tablet and lazarus are on the same home Wi-Fi network. On the tablet, mobile data is off and the
      tablet's own hotspot is off.
- [ ] On the tablet, open `https://<lazarus LAN IP>:8443/phone` (the address is shown in the PC page) and accept
      the certificate.
- [ ] The export's link is `wifi`.

## T4 mobile hotspot, selector "mobile hotspot (T4)"

- [ ] Turn on the tablet's (or a phone's) hotspot and connect lazarus to it. Lazarus leaves the home Wi-Fi.
- [ ] On the tablet, open `https://<lazarus IP on the hotspot>:8443/phone` (`hostname -I` on lazarus) and accept
      the certificate warning. The certificate only names the LAN IP.
- [ ] Known hotspot subnets are 192.168.43.0/24 (Android) and 172.20.10.0/28 (iPhone). If the PC page shows the
      link as `wifi` instead of `hotspot`, the subnet isn't recognised. Stop the user service
      (`systemctl --user stop nymbus-dtom`) and run
      `NYMBUS_HOTSPOT_NETS=<subnet> bash apps/dtom/start.sh`, then start this session again from step 1.
      Restart the service afterwards.
- [ ] The export's link is `hotspot`.
- [ ] Reconnect lazarus to the home Wi-Fi afterwards.

## T5 Tailscale, selector "cloud relay (T5)"

- [ ] Tailscale is up on both the tablet and lazarus (`tailscale status` lists the tablet).
- [ ] Decide which path this session tests, and write it down: tablet on mobile data (traffic crosses the
      internet), or on the home Wi-Fi (Tailscale may connect directly on the LAN).
- [ ] Before and after the session, run `tailscale ping <tablet>` and note whether it reports a direct path or
      `via DERP` (relay).
- [ ] On the tablet, open `https://<lazarus Tailscale IP>:8443/phone` (`tailscale ip -4` on lazarus) and accept the
      certificate warning.
- [ ] The export's link is `cloud`. It is labelled from the 100.64.0.0/10 address.

## After all four

    python3 -m tools.p1_report data/inbox/p1/twin-capture-*.json --out data/inbox/p1/p1-report.md

This writes the table (with the bootstrap CIs) and `p1-ecdf.svg`. Fill in the preprint's `TODO-DATA` only from
these files and `sessions.md`. Before any derived numbers are committed, the owner decides what is released.
