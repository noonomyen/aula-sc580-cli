# AULA SC580 CLI

A Linux command-line tool for configuring the AULA SC580 gaming mouse
(2.4G dongle `089d:062f` / USB wired `088d:062e`), based on an independently
documented HID protocol (see [PROTOCOL.md](PROTOCOL.md)).

## Features

- List connected SC580 devices (auto-selects if only one, otherwise asks)
- Read device info / battery level
- Read and set DPI stages and the active level
- Set polling rate (125 / 250 / 500 / 1000 Hz)
- Set wireless sleep time (3-10 min)
- Real-time polling rate monitor

## Requirements

- Linux with hidraw and evdev
- Your user must be in the `input` group (or use the provided udev rule)

## Install

```sh
sudo make install        # installs sc580 CLI + udev rule
```

Or run directly without installing:

```sh
python3 sc580-cli.py --help
```

## Usage

```sh
sc580 --list                                  # show connected devices
sc580 get info                                # PSD, battery, status
sc580 get dpi                                 # DPI stages + active level
sc580 set polling-rate 1000                   # 125/250/500/1000 Hz
sc580 set dpi 800 1600 2400 3200 6400 12000 --current 1
sc580 set sleep 3                             # sleep after 3 min
sc580 monitor rate --window 3                 # live polling rate (Ctrl+C to stop)
```

When several SC580 connections are present (e.g. dongle + USB), the CLI probes the
dongle: if it is asleep (which happens while the mouse is on USB), the USB
interface is used automatically; otherwise you are asked which device to use.
You can always force a device with `--dev /dev/hidrawX`.

Notes:

- The mouse must be awake (it sleeps after the configured time). If commands
  fail with "no response", move the mouse and retry.
- After a write, settings are applied to the device immediately.

## Uninstall

```sh
sudo make uninstall
```

## AI note

This project was written with AI - it may contain bugs or errors.
Use at your own risk.
