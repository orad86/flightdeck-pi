# 20 · Deployment (Raspberry Pi 5)

How the appliance is provisioned in the field, using the scripts under
`scripts/` and the systemd unit under `deploy/`.

## Prerequisites

- Raspberry Pi 5 running Raspberry Pi OS (Bookworm, 64-bit).
- A u-blox ZED-F9P connected by USB (appears as `/dev/ttyACM0`).
- The Pi's onboard WiFi free to host an access point.

## 1. Install the app

```bash
git clone https://github.com/orad86/flightdeck-pi.git
cd flightdeck-pi
sudo scripts/install.sh        # installs to /opt/flightdeck-pi and sets up the service
```

`install.sh` (run as root, needs internet once for `pip`) will:
- create the **`flightdeck` system user** (no login, no home; groups `dialout`
  for the serial ports and `plugdev`) that the service runs as,
- copy the code to **`/opt/flightdeck-pi`**, owned by root, and create the
  virtualenv there (the clone can be deleted afterwards),
- create the data directory `/var/lib/flightdeck-pi/logs/`, owned by
  `flightdeck`,
- create `/etc/flightdeck-pi/config.yaml` from the shipped example with mode
  `0640 root:flightdeck` (the service reads it but can't change it; an existing
  config is never overwritten),
- render the sandboxed systemd unit and `systemctl enable` it.

**Upgrading an older install** (one that ran as root, or from the checkout itself, such
as `/home/pi/flightdeck-pi`) is handled by the same command. `install.sh` hands every
file in `/var/lib/flightdeck-pi/` to the `flightdeck` user, and copies the old install's
pre-tiled `charts/` and basemap `tiles/` into `/opt/flightdeck-pi`, never overwriting
anything already there. Your `config.yaml` is kept. Then `sudo systemctl restart
flightdeck-pi` so the new version replaces the old process. The old checkout can be
deleted afterwards.

The service **never runs as root** (ADR-0038). systemd makes the whole
filesystem read-only to it except:
- `/var/lib/flightdeck-pi/`: recordings and runtime state (`state.json`,
  `objects.json` for map objects, `overlays/`, flight plans), created on demand,
- `/media/usb`: the external logging drive (see §4),
- `/opt/flightdeck-pi/flightdeck_pi/web/static/charts/`: so the UI can
  delete a pre-tiled chart.

If you move `logging.state_file`, `logging.internal_dir` or
`logging.external_mount` in `config.yaml`, allow the new path with a drop-in:

```bash
sudo systemctl edit flightdeck-pi
# [Service]
# ReadWritePaths=/your/new/path
```

Edit `/etc/flightdeck-pi/config.yaml` to taste, then start the service. By
default the appliance **auto-records on boot** (`logging.autostart`, ADR-0005).

## 2. Bring up the WiFi access point

```bash
sudo scripts/setup-hotspot.sh [SSID] [WIFI_INTERFACE]
# e.g. sudo scripts/setup-hotspot.sh FlightDeck-Pi wlan0
```

Arguments are optional: the SSID defaults to `FlightDeck-Pi` and the interface
to `wlan0`. The WPA2 password (8–63 characters) is **always prompted for**, twice.
It is never a command-line argument, so it stays out of the shell history and
`ps`, and it reaches NetworkManager on stdin. This creates a NetworkManager
AP profile (`gnss-hotspot`) — Bookworm uses NetworkManager by default — with WPA2
security, `ipv4.method shared` so the Pi hands out DHCP leases, and the gateway
address `192.168.4.1`. The profile auto-connects on boot.

## 3. Connect a nav app

From an iPhone/iPad:
1. Join the Pi's WiFi network (the SSID from `config.yaml` / the setup script).
2. Open the web UI at `http://192.168.4.1:8080/` to confirm a fix.
3. In your nav app (iNavX, Aqua Map, SEAiq, iSailor, Navionics…), add a TCP
   NMEA source pointing at **`192.168.4.1` port `10110`**.

## 4. Choosing the logging device

The web UI's recording card selects **internal** (the SD card,
`logging.internal_dir`) or **external** (a USB drive mounted at
`logging.external_mount`). The "external" option appears only when a filesystem
is really mounted there (`os.path.ismount`); an empty mount-point folder doesn't
count. The device selection persists across restarts via `logging.state_file`.

**If the USB drive fails or is pulled while recording** (ADR-0039), the logger keeps
the lines in memory and retries every second. After 5 s it moves recording to the
internal SD, writes the held lines there under the same file name, and the
Recording card shows an amber "USB failed" notice. Pick the device again to clear
it. A red **NOT RECORDING** alert means no disk is taking writes; lines beyond
`logging.retry_buffer_lines` are counted as lost and shown on the card. The file
being recorded can't be deleted until you press Stop.

The service runs as `flightdeck`, so the drive must be writable by that user.
For a FAT/exFAT stick, mount it with that owner, for example in `/etc/fstab`:

```
/dev/sda1  /media/usb  exfat  defaults,nofail,uid=flightdeck,gid=flightdeck,umask=027  0  0
```

For an ext4 drive, run `sudo chown flightdeck:flightdeck /media/usb` once while
it is mounted. **Start** opens a new session file
(`YYYY-MM-DDTHH-MM-SSZ.nmea`); **Stop** closes it.

## 5. Provisioning the basemap and map charts

The repo ships **no basemap tiles** (the provider's terms don't allow re-sharing
them, ADR-0037). Fetch them once while the Pi has internet, giving a contact
the tile provider can reach you at, and follow their terms:

```sh
export TILE_CONTACT=you@example.org
D=/opt/flightdeck-pi/scripts
sudo -E $D/fetch-tiles.sh -180 -85 180 85 0 2       # world overview
sudo -E $D/fetch-tiles.sh 34.2 29.4 35.9 33.4 3 8   # your area (here: Israel to zoom 8)
#   -> /opt/flightdeck-pi/flightdeck_pi/web/static/tiles/  (gitignored)
```

(Running it in the clone **before** `install.sh` works too: the install copies
the tiles along.)

Without tiles the Map pane still works (route, track, traffic, terrain) over a
blank background.

Georeferenced GeoTIFF charts are **pre-tiled on a workstation** (GDAL ≥ 3.1) and
the tiles copied onto the Pi — no GDAL runs on the device (ADR-0006). See
[`docs/30-map-and-charts.md`](30-map-and-charts.md) for the full workflow. In
short:

```sh
# on a workstation with GDAL:
scripts/build-chart-tiles.sh CHART.tif <id> <minZoom> <maxZoom> "Name"
#   -> flightdeck_pi/web/static/charts/<id>/
```

Copy the `charts/<id>/` directories onto the Pi (e.g. from a USB drive) into
`/opt/flightdeck-pi/flightdeck_pi/web/static/charts/`, then
`sudo chown -R flightdeck:flightdeck` that folder so the UI can delete a chart.
Copying them into the clone **before** `install.sh` is simplest: the install
copies them along and sets the owner.
The app lists whatever is present (`GET /api/charts`); `web/static/charts/` is
gitignored because the tiles are large. Moderate charts can instead be added
from the UI as client-side **overlays** (no tiling needed).

## 6. Enabling ADS-B traffic (RTL-SDR + dump1090)

Optional. Plug an RTL-SDR dongle (RTL2832U + R820T) with a 1090 MHz antenna into
the Pi, then:

```bash
sudo scripts/setup-adsb.sh        # optional numeric gain, e.g. sudo scripts/setup-adsb.sh 49.6
```

This one script:

1. **Blacklists the kernel DVB driver** (`dvb_usb_rtl28xxu`) so dump1090 can open
   the dongle — installs `/etc/modprobe.d/blacklist-rtl-sdr.conf` and unloads the
   module immediately (no reboot needed).
2. **Installs two systemd units.** `dump1090.service` decodes ADS-B and writes
   `aircraft.json` once a second into `/run/dump1090/data` (tmpfs — never touches
   the SD card). `dump1090-json.service` serves that directory on
   **`127.0.0.1:8081`** (localhost only; the datalogger web UI owns 8080).
3. **Enables ADS-B in `config.yaml`** — flips the `adsb:` block to `enabled: true`
   on port 8081 (comment-preserving; a `.bak` is kept) and restarts the
   datalogger if it is running.

If no `dump1090` binary is present the script tries `apt-get install dump1090-fa`
(needs network at provisioning time); install [FlightAware's
dump1090-fa](https://flightaware.com/adsb/piaware/install) first if your image
lacks it. Both units are sandboxed (ADR-0038): the decoder runs as root only
for raw USB access, with the system read-only apart from its `/run` tmpfs, and
the JSON server runs as a throwaway `DynamicUser`. ADS-B is **display-only** (ADR-0007): a dump1090 fault can only blank
the ADS-B box — it can never affect logging or NMEA broadcast.

Verify and watch:

```bash
systemctl status dump1090 dump1090-json
curl -s http://127.0.0.1:8081/data/aircraft.json | head
journalctl -u dump1090 -f
```

The Status tab shows the **ADS-B** box (a live traffic table) and the Map tab
plots TCAS-style traffic once aircraft are received. Indoor reception is sparse —
a roof/window antenna helps a lot.

## SD-card wear

The appliance writes continuously, so the SD card is the part that wears out.
Rough figures for a ZED-F9P at 5 Hz with the default sentence filter (about 10
sentences, about 700 bytes per epoch):

| Writer | Data per day | fsyncs per day |
| --- | --- | --- |
| GNSS log (`.nmea`) | ~300 MB at 5 Hz (~60 MB at 1 Hz) | ~43 000 (`logging.fsync_interval_s: 2`) |
| IMU log (`.pchr`, separate mode) | ~100–300 MB, depending on the UM7 output rate | ~43 000 (same interval) |
| State files (`state.json`, plans, objects) | negligible (written only on operator changes) | — |

Each fsync forces at least one 4 KB page plus filesystem journal writes, so a
shorter `fsync_interval_s` costs card life as well as protecting more data on power
loss. 2 s is a sensible balance. To make a card last:

- Use a **high-endurance** card (rated for dash cams / video surveillance), A2
  class, 32 GB or larger. Larger cards spread wear over more cells.
- Prefer logging to a **USB drive** for long deployments. The SD card then holds
  only the OS and is written rarely.
- Download and delete old recordings regularly; `EVT_DISK_LOW` warns at
  `disk.warn_pct`.

## Updating (offline)

The Pi needs **no internet** to update: the Python dependencies are pinned and
never change between releases, so they are already in the venv — only the source
and bundled assets (charts, tiles) need to be put in place.

Copy the new folder onto the Pi (over the network or a USB drive — exclude
`.venv`, which is host-specific) and run:

```bash
sudo /opt/flightdeck-pi/scripts/update.sh                                 # files already copied in
# or, to copy from a USB drive first, then update:
sudo /opt/flightdeck-pi/scripts/update.sh /media/pi/USB/flightdeck-pi
```

`update.sh` stops the service, (optionally) rsyncs the new release into the
install directory, makes the code root-owned again (the service user owns only
the charts folder), points the venv at the folder with a `.pth` link, and
restarts — **without any build step**. (A normal `pip install` of a source tree
fails offline on Python ≥ 3.12 venvs, which ship no `setuptools`; the `.pth`
link sidesteps the build entirely.) After the first run, the venv serves
straight from the folder, so subsequent updates are just **copy the folder +
`sudo scripts/update.sh`**, and a chart dropped into `web/static/charts/` is
live on the next restart.

## Service management

If a critical thread (GNSS reader, logger or broadcaster) ever dies, the service
shuts down cleanly and exits with code 70, and systemd restarts it within a few
seconds (`EVT_WORKER_DIED` in the journal; ADR-0039).

```bash
sudo systemctl status flightdeck-pi
sudo systemctl restart flightdeck-pi
journalctl -u flightdeck-pi -f      # live logs
```

The service restarts on failure. The logger is the last thread to stop on a
clean shutdown, so in-flight data reaches disk.

## Web access and security

The UI has no login: the hotspot's WPA2 password is the boundary (ADR-0011). On top of that the
app refuses cross-origin writes, foreign WebSocket origins and unknown `Host` headers (ADR-0036),
and sends a strict Content-Security-Policy with every page (ADR-0040). If no valid telemetry
has arrived for 2 s, the instrument panes show a red **NO DATA** flag.
Any IP address works. If you reach the UI by a hostname other than `localhost` or an
`*.local` mDNS name, add it to `web.allowed_hosts` in `config.yaml`.
