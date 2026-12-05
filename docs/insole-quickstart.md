# Insole quickstart: pin map, flashing, first readings

Breadboard only, no soldering. One ESP32 per foot. Every command block says where it runs:
**lazarus bash** (the Ubuntu PC) or **tablet Termux**. Not for use while driving (wires near the pedals).

## Parts (per foot)
Inland ESP32-WROOM-32D board, 2 round FSRs (heel, ball), 2 × 10 kΩ resistors, half breadboard, Dupont jumpers,
USB cable (data, not charge-only).

## Pin map (phase 1)

| Sensor | ESP32 pin | Wiring |
|---|---|---|
| Heel FSR | **GPIO32** (D32) | 3V3 → FSR → GPIO32 → 10 kΩ → GND |
| Ball FSR | **GPIO33** (D33) | 3V3 → FSR → GPIO33 → 10 kΩ → GND |
| spare | GPIO34, GPIO35 | free (ADC1, input only) |

Use only **GPIO 32–35**. Those pins are on ADC1. ADC2 pins stop reading while Wi-Fi is on.

```
 3V3 ──── FSR leg A          (an FSR has no + or -: either leg)
           FSR leg B ──┬──── GPIO32 (heel)   /  GPIO33 (ball)
                       │
                     10 kΩ
                       │
 GND ──────────────────┘
```

On the breadboard, for each FSR:
1. Put the FSR's two pins in two different rows. If the pins don't fit the breadboard, push female Dupont jumpers onto them instead.
2. Run a jumper from the board's **3V3** pin to the first FSR row.
3. Put the 10 kΩ resistor from the second FSR row to the **GND** rail.
4. Run a jumper from the same second row to **GPIO32** (heel) or **GPIO33** (ball).
5. Connect the board's **GND** pin to the GND rail.

The ESP32 board is wide, so on a half breadboard it may cover one side's holes. Plug jumpers straight onto its header pins if needed.

Readings: 0–4095. More force gives a higher number. **4095 means "saturated"**: the FSR's ~10 N range is exceeded, so it's a flag, not a value.

## 1. One-time setup on lazarus

Runs on: **lazarus bash**
```bash
python3 -m venv ~/.venvs/pio && ~/.venvs/pio/bin/pip install platformio==6.2.0
echo 'export PATH="$HOME/.venvs/pio/bin:$PATH"' >> ~/.bashrc && source ~/.bashrc
ls -l /dev/ttyUSB* /dev/ttyACM* 2>/dev/null   # plug the ESP32 in first; expect /dev/ttyUSB0
groups | grep -qw dialout && echo "serial access OK" || echo "not in dialout: ask before changing groups"
```
- **Not in `dialout`:** the fix is `sudo usermod -aG dialout $USER`, then log out and back in. That's a system change, so it's your call.
- **`/dev/ttyUSB0` appears and then vanishes (CH340 boards on Ubuntu 22.04):** the `brltty` package is grabbing the port. Removing it is your call.

## 2. Settings, then flash (one foot at a time)

Runs on: **lazarus bash**
```bash
cd ~/hot/business/nymbus_v1510/firmware/insole
cp -n include/insole_local.example.h include/insole_local.h   # gitignored: your Wi-Fi stays out of git
nano include/insole_local.h   # tablet hotspot name + password, INSOLE_RELAY_IP = tablet's hotspot address (step 4)
pio run -e left -t upload     # the left insole; for the right one: pio run -e right -t upload
pio device monitor -b 115200  # Ctrl+C to leave
```
At boot the monitor shows `nymbus insole esp32-xxxxxx foot=L fw=0.1.0 mode=udp`. Note the `esp32-xxxxxx` name: it's the device ID used for calibration.

If an upload says "connecting...", hold the board's **BOOT** button until the upload starts.

## 3. Bench test T-INS-1 (serial-print mode, no Wi-Fi needed)

In the monitor from step 2, type `s` and press Enter. Each line is then one sample, 50 a second:
`{"foot":"L","seq":812,"t_ms":16240,"raw":[1834,295],"sat":[0,0],...}`. `raw[0]` is the heel and `raw[1]` is the ball.

For each sensor, rest each object flat on it and note a steady `raw` value:

| Object | Load (nominal) | Calibration point |
|---|---|---|
| nothing | 0 N | `none:0:<raw>` |
| phone | ~2 N | `phone:2.0:<raw>` |
| 500 ml bottle | ~4.9 N | `bottle_500ml:4.9:<raw>` |
| 1 L bottle | ~9.8 N | `bottle_1l:9.8:<raw>` |

- For a better number, weigh each object on a kitchen scale: newtons = grams × 0.0098.
- The 8 lb dumbbell only confirms saturation: you should see `4095` and `sat` = 1.

Check the points first. The dry run writes nothing:

Runs on: **lazarus bash**
```bash
cd ~/hot/business/nymbus_v1510
docker compose exec -T web python manage.py add_insole_calibration --device esp32-xxxxxx --foot L --sensor heel \
  --fw 0.1.0 --point none:0:300 --point phone:2.0:1800 --point bottle_500ml:4.9:2600 --point bottle_1l:9.8:3400 --dry-run
```
Run the same command **without `--dry-run`** to store it. That writes one `insole_calibration` record into `twin`.

Repeat for `--sensor ball` and for the right foot. To recalibrate, add a new record; the newest one is used.

## 4. Tablet relay (Termux)

Lazarus side, once: send the relay, dtom's certificate and the ingest token to the tablet over Taildrop. The token never appears on screen.

Runs on: **lazarus bash**
```bash
cd ~/hot/business/nymbus_v1510
tailscale file cp tools/insole_relay.py apps/dtom/certs/phone.crt revvl-tab-5g:
umask 077 && grep '^DTOM_INGEST_TOKEN=' .env | cut -d= -f2- > /tmp/token && tailscale file cp /tmp/token revvl-tab-5g: && rm /tmp/token
```
On the tablet, accept the three files in the Tailscale app. They land in **Downloads**.

Runs on: **tablet Termux**
```bash
pkg install -y python && termux-setup-storage          # allow storage once
mkdir -p ~/.nymbus && chmod 700 ~/.nymbus
mv ~/storage/downloads/insole_relay.py ~/ && mv ~/storage/downloads/phone.crt ~/.nymbus/
mv ~/storage/downloads/token ~/.nymbus/token && chmod 600 ~/.nymbus/token
ip -4 addr | grep inet       # with the hotspot on: the hotspot's address (not 127.0.0.1) goes in INSOLE_RELAY_IP
```

Start the relay:

Runs on: **tablet Termux**
```bash
termux-wake-lock    # keep running with the screen off
python ~/insole_relay.py --lazarus https://100.110.12.91:8443 --cafile ~/.nymbus/phone.crt
```
- Every 10 s it prints: `received … sent … buffered …`.
- If lazarus is off or unreachable, batches wait in `~/.nymbus/insole-spool` and go out later, oldest first.
- `401` means the token was refused. Batches are kept; send the new token (step 4) and restart the relay.
- Stop it with Ctrl+C.

## 5. Check on lazarus

Runs on: **lazarus bash**
```bash
cd ~/hot/business/nymbus_v1510
systemctl --user status nymbus-dtom --no-pager | head -3    # the dtom server forwards :8443/api/insole to the app
docker compose exec -T web python manage.py shell -c "from core.models import InsoleBatch as B; print(B.objects.count(), B.objects.first())"
```
- **Count stays at 0 while the relay shows `unreachable`:** check that lazarus's firewall lets the tablet's Tailscale traffic reach port 8443. Look with `sudo ufw status`; changing the firewall is your call.
- **Revoking the token:** change `DTOM_INGEST_TOKEN` in `.env` and run `bash scripts/up.sh`. Then send the new token to the tablet (step 4) and paste it into the dtom page.

Next steps (not covered here): T-INS-2, a gym scale with an equal-height block under each foot in turn (target L/R share within 5%); T-INS-3, sit/stand with dtom.
