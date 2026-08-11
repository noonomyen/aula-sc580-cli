# AULA SC580 HID Protocol

Unofficial documentation of the HID protocol used by the AULA SC580 mouse, verified
against a real device.

## Device

- Wired USB: VID `088d`, PID `062e`
- 2.4G dongle: VID `089d`, PID `062f`
- HID usage page `0xFF02` (vendor), 32-byte Output report + 32-byte Input report, no report ID.

The dongle exposes 3 hidraw interfaces; only the one whose report descriptor is
`0602ff0900a10119002aff00150026ff00750895208101750895209101c0` speaks this protocol.

## Things to know before using

1. **The mouse must be awake.** The mouse sleeps after `DefSleepTime` (default 6 minutes).
   While it is asleep, every command returns status `2` (error). Wake it by moving it or
   pressing a button.
2. **Linux permissions.** `/dev/hidrawX` needs write access. The udev rule
   `99-aula-sc580.rules` sets `GROUP=input, MODE=0660`; your user must be in the `input`
   group.
3. **Select the right hidraw node** by matching the report descriptor above (VID/PID alone
   is not enough - the dongle has 3 interfaces).
4. **Response timing.** Responses arrive quickly (~20 ms) but are easily missed on a
   non-blocking fd. Retry `read()` with short sleeps (e.g. 10 ms), up to ~500 ms. A stale
   response from a previous exchange may be returned - always verify `response[0] == cmd`.
5. **Do not spam commands back-to-back.** Wait ~50-300 ms between commands (the Windows app
   sleeps 20 ms before reading and 300 ms between retries).
6. **Wireless link re-establishment.** While the dongle re-establishes the link after the
   mouse wakes up, commands may receive no response; retry after ~1.5 s.

## Packet format (write / command)

32 bytes, host -> device:

```
[0]  command id
[1]  0x00
[2]  flags (0x01 is used for both queries and writes; other values untested)
[3]  data length (0x00..0x1b, i.e. up to 27 bytes)
[4..]  payload (length = byte [3])
[31] checksum = (sum of bytes [4..30]) & 0xFF
```

The rest of the payload area must be zeroed. Example - set polling rate to 500 Hz:

```
02 00 01 01 02 00 00 00 00 00 00 00 00 00 00 00
00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 02
```

## Response format (read back)

32 bytes, device -> host:

```
[0]  echo of the command id
[1]  status: 0x00 = success, 0x01/0x03 = retry, 0x02 = error (device busy/asleep)
[2]  0x01
[3]  data length
[4..]  data (length = byte [3])
[31] checksum = (sum of bytes [4..30]) & 0xFF
```

On success (`status == 0`) the payload echoes the sent data for write commands.

## Verified commands

| cmd | direction | payload | description |
|-----|-----------|---------|-------------|
| `0x02` | write | 1 byte | Set polling rate. Codes: `0x08`=125 Hz, `0x04`=250 Hz, `0x02`=500 Hz, `0x01`=1000 Hz (all verified live). `0x10`=2000 Hz and `0x20`=4000 Hz are NOT supported: the device acknowledges them (status 0/3) but the actual polling rate does not change - only the rates in the software's list work. |
| `0x03` | write | 0x1b (27) bytes | Set DPI stages - see below. |
| `0x07` | write | 4 bytes | Set wireless params: `[0]`=sleep time in minutes, `[1]`=wake from movement (0/1, UI checkbox), `[2]`=light-off-when-moving, `[3]`=debounce (ms). Verified live: the device sleeps after the configured idle time and wakes on movement. |
| `0x0f` | write | 1 byte | Reset all settings to factory defaults (payload `0xff`). Verified live: after a modified config was applied, reset restored the factory DPI settings. |
| `0x13` | read | - | Read DPI config. Response data: `[0]` = header `(currentLevel<<4) \| (nStages & 0xf)`, then nStages little-endian dwords = DPI stage indices. |
| `0x30` | read | - | Get device info. Response data: bytes [4..7] = PSD ("M137"), [8..11] = unknown/reserved, [12] = charging status (0 = not charging, 1 = charging, 2 = full), [13] = battery % (clamped to 100), [14] = online flag. |

### SetDPI (cmd `0x03`) payload

```
[0]  0x00
[1]  (currentLevel << 4) | (nStages & 0xf)
[2..]  nStages x 4 bytes: little-endian dword = DPI stage index, then 0x00 padding
```

DPI stage values are encoded as indices (same encoding the device reports back via cmd
`0x13`): index <= 200 -> dpi = index * 50 (range 50..10000); index > 200 ->
dpi = 10100 + (index - 201) * 100 (range 10100..12000). Examples: 800 -> 0x10,
1600 -> 0x20, 2400 -> 0x30, 3200 -> 0x40, 6400 -> 0x80, 12000 -> 0xdc.

Example - factory config with 6 stages (800/1600/2400/3200/6400/12000), current level 1:

```
03 00 01 1b 00 16 10 00 00 00 20 00 00 00 30 00 00 00 40 00 00 00 80 00 00 00 dc 00 00 00 00 [chk]
```

### Real device traces

GetDeviceInfo while awake (dongle, not charging):

```
sent: 30 00 01 00 00 00 00 00 00 00 00 00 00 00 00 00 ...
resp: 30 00 01 0b 4d 31 33 37 01 16 11 aa 00 48 01 00 00 ...
      ^cmd ^ok ^fl ^len=11    ^"M137"    ^^reserved ^chg ^batt=72% ^onl
      [0]  [1] [2] [3]      [4..7]     [8..11]  [12] [13]      [14]
checksum byte [31] = 0x03 = (0x4d+0x31+0x33+0x37+0x01+0x16+0x11+0xaa+0x00+0x48+0x01) & 0xFF
```

With USB charging connected: `[12]`=0x01 (charging) or 0x02 (full), `[13]`=0x64 (100%).

Read DPI config (cmd `0x13`) with factory settings:

```
resp: 13 00 01 19 16 10 00 00 00 20 00 00 00 30 00 00 00 40 00 00 00 80 00 00 00 dc 00 00 00 00 00 12
      ^cmd ^ok   ^len=25 ^header=0x16 (level 1, 6 stages)
                        ^--- 6 x LE dword stage indices: 0x10 0x20 0x30 0x40 0x80 0xdc ---^ ^chk
```

Note: after a SetDPI write, the read-back drops the packet's leading 0x00, so the header
sits at data[0] and the entries at data[1..].

## Feature list (what the SC580 actually supports)

Based on the official software's UI flags and the device manual. The official software is
a shared platform used for several AULA models, so it contains code for features this
mouse does not have (e.g. RGB lighting).

| feature | cmd | supported? | notes |
|---------|-----|-----------|-------|
| Polling rate (125/250/500/1000 Hz) | `0x02` | YES | default 500 Hz; all four rates verified live; 2000/4000 Hz acknowledged but not actually applied |
| DPI stages (6, up to 12000) | `0x03` | YES | default 800/1600/2400/3200/6400/12000, current 1600; verified live |
| Sleep time | `0x07` | YES | verified live: sleeps after the configured idle time, wakes on movement |
| Key remap / programmable buttons | `0x01`/`0x09` | YES (hardware) | **not implemented** - command layout known but untested |
| Macros | `0x08` | YES (hardware) | **not implemented** - command layout known but untested |
| Reset to factory | `0x0f` | YES | verified live - resets all settings to factory defaults |
| Battery / status readout | `0x30` | YES (read-only) | shown in the official software as a segmented battery icon (not a percentage) |
| DPI color indicator | `0x04` | likely NO | UI hidden (`ShowDpiColor=0`), no indicator documented in manual |
| RGB lighting | `0x05` | NO | no RGB hardware; UI hidden (`ShowLED=0`) |
| Debounce adjustment | `0x06` | probably NO | UI hidden; config value exists but feature not exposed |

## Unverified commands

Found in the official software but not yet tested against a device:

| cmd | payload | likely purpose |
|-----|---------|----------------|
| `0x01` | 4 bytes (3 used) | SetKey: matrix index + 24-bit function ID - **not implemented** |
| `0x04` | 0x18 | SetDPIColor: 8 colors x RGB |
| `0x05` | 3..0x17 | SetLED: mode, brightness/speed, colors per mode |
| `0x06` | 5 | SetSensorParam (debounce) |
| `0x08` | <=0x1b | AccessData: chunked write for macros - **not implemented** |
| `0x09` | <=0x1b | SetMatrix: key remap, length must be a multiple of 3 - **not implemented** |

## Known limitations

- The first byte of the `0x13` response is the DPI header, not battery (battery is only in
  the `0x30` response).
- **Status 0 does not guarantee the setting was applied.** The device acknowledged
  2000 Hz (status 0) but the measured polling rate did not change - only rates that are
  in the software's list (125-1000 Hz) actually work. Verify user-visible effects.
- USB wired mode (`088d:062e`) was verified for queries and polling rate; other commands
  behave identically to the dongle interface.
- 2.4G pairing/binding and firmware update are not documented here.
