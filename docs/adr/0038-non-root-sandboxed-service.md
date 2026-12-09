# ADR-0038 · Non-root, sandboxed service installed under /opt

**Status:** Accepted · **Date:** 2026-12-08
**Builds on:** ADR-0011 (single-user trust model), ADR-0036 (same-origin guard).

## Context

The service ran as **root** from the git checkout it was installed from, so any bug in the web
layer (the part reachable from the hotspot) ran with full control of the device, and could
rewrite its own code. Two smaller issues: the hotspot password could be passed as a
command-line argument (shell history, `ps`), and the ADS-B gain was pasted unchecked into a
systemd unit.

The app needs no root privilege: its ports (8080, 10110) are above 1024, the serial devices are
readable by the `dialout` group, and it writes only its data directory, the external USB drive
and (to delete a chart) the charts folder.

## Decision

- **Dedicated user.** `install.sh` creates the `flightdeck` system user (no login, no home;
  groups `dialout` and `plugdev`). The unit runs as `User=flightdeck`.
- **Root-owned code under `/opt/flightdeck-pi`.** `install.sh` copies the checkout there and
  `update.sh` re-applies root ownership after every copy, so the service can't change its own
  code. The service owns only `web/static/charts/`.
- **systemd sandbox.** `ProtectSystem=strict` with `ReadWritePaths` for
  `/var/lib/flightdeck-pi`, `-/media/usb` and the charts folder; `ProtectHome`, `PrivateTmp`,
  `NoNewPrivileges`, `RestrictSUIDSGID`, kernel/cgroup protections, `RestrictNamespaces`. No
  `PrivateDevices` (the serial ports are needed).
- **Config `0640 root:flightdeck`:** readable, not writable, by the service.
- **dump1090:** the JSON server runs with `DynamicUser=yes` and the same sandbox; the decoder
  stays root (raw USB) with a read-only system apart from its `/run` tmpfs.
- **Hotspot password by prompt only**, handed to `nmcli` on stdin.
- **ADS-B gain must be a number.**

No migration code: the only existing install is a bench Pi, which is reinstalled.

## Consequences

- A compromise of the web layer is limited to the data directory, the USB drive and the charts.
- A FAT/exFAT logging drive must be mounted with `uid=flightdeck` (documented in
  `docs/20-deployment.md` §4). Moving data paths in `config.yaml` needs a `ReadWritePaths`
  drop-in.
- Charts and tiles are copied into `/opt/...` (or into the clone before install).
- The NetworkManager steps can't be tested off-device; the Pi bench test covers them.
