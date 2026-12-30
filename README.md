# SSTVMax

A modern SSTV (slow-scan television) app for amateur radio, for Windows and Mac. Free and open
source (GPL-3.0).

**[Download the latest release](https://github.com/matthewdlaudato/sstvmax/releases/latest)**:
`SSTVMax-Setup-<version>.exe` for Windows, `SSTVMax-<version>-mac-arm64.dmg` for Apple Silicon
Macs.

What it does:

- **Receives and sends** Martin 1/2, Scottie 1/2 and Robot 36, picking the mode by itself from the
  VIS header, and catching pictures that started before you tuned in from their sync pulses.
- **Text on your pictures** from CQ / Reply / 73 presets, with macros for your call, theirs, the
  report, your power and more, plus their picture inset in a corner of yours.
- **CAT** for current Yaesu, Icom, Kenwood, Elecraft and Flex radios, or through rigctld or flrig:
  the frequency follows your VFO, and SSTVMax can put the radio on your SSTV frequency in its data
  mode. It never changes a menu setting, so WSJT-X and fldigi keep working as before.
- **Logging** to an ADIF file, **QRZ.com lookups** of the other station, and optional upload to
  your QRZ logbook.
- **Find my radio** picks your radio's sound card, PTT port and CAT for you, and **Tune** helps set
  the transmit level. A US license-class check warns before you transmit outside your privileges.

SSTVMax is young (0.x), written by KC1VXV and tested on a Yaesu FT-710. Reports from other radios
are welcome: please open an [issue](https://github.com/matthewdlaudato/sstvmax/issues).

## Installing on Windows

1. Open the repo's **Releases** page on GitHub and download `SSTVMax-Setup-<version>.exe`.
2. Run it. It isn't code-signed yet, so SmartScreen will warn: click **More info → Run anyway**.
   No admin rights are needed. Installing a newer version upgrades the old one in place.
3. Leave SSTVMax's own entry in the Windows volume mixer at 100 and set the transmit level in the
   app instead; very low mixer settings make the audio coarse.

## Installing on a Mac

Apple Silicon Macs (M1 and later), macOS 12 or newer.

1. From the **Releases** page download `SSTVMax-<version>-mac-arm64.dmg`, open it and drag
   **SSTVMax** onto **Applications**.
2. Open it from Applications. It isn't notarized by Apple yet, so macOS blocks the first launch
   ("can't be opened" / "can't check it for malicious software"). Open **System Settings →
   Privacy & Security**, scroll to the message about SSTVMax and click **Open Anyway**.
3. macOS asks once for the microphone: click **Allow**. That is how SSTVMax hears the radio.
   If you clicked Don't Allow, turn SSTVMax on in **System Settings → Privacy & Security →
   Microphone**. Each new version may ask again.
4. Serial ports appear as `/dev/cu.…` names (for example `/dev/cu.usbserial-…` or
   `/dev/cu.SLAB_USBtoUART`) instead of COM numbers. On older macOS versions a Silicon Labs
   CP210x radio may need the driver from Silicon Labs.

## Using SSTVMax

### First start and radio setup

Everything you set up once is in **Settings** (the File menu; on a Mac, the SSTVMax menu, or
⌘,), in tabs: **Station** (call, grid, license class), **Audio & PTT**, **CAT**, **QRZ.com** and
**Pictures**. The main window keeps only what you use while operating. Nothing in Settings is
saved until you press OK.

On first start SSTVMax asks for your call, grid and US license class. Before transmitting it
warns if your call isn't on the picture, or if the Freq box is outside your privileges
(it checks the whole signal on the band's usual sideband; choose license “Not US” to turn this
off).
Frequencies you can't transmit on are labelled *listen only*.

In Settings, Audio & PTT, press **Find my radio**, check the audio devices and PTT port it
picked (it looks for CAT too), press OK, then press **Tune**.
The radio should key and step through the tones a picture uses. Level works while
transmitting: with the radio's meter on **Po**, raise it until power stops rising and ALC
just starts to move, then back off a little.

### Text on your pictures

Fill in **My call** and **My grid** once (Settings, Station). Text is drawn on the picture you send from the
**Text** preset (CQ / Reply / 73). Each preset has a top, middle and bottom line (the middle one
starts empty), all editable, with placeholders like `{DX_CALL}`, `{MY_CALL}` and `{RST_SENT}`.
Putting `{MY_CALL}` in more than one line means a picture that fades partway still shows it. Typing a **DX call** switches CQ to Reply.

### Macros

Type these in any text line, braces included, and SSTVMax fills them in when the picture is
made. A macro with nothing to fill in (no DX call yet, say) simply disappears, and the spacing
around it is tidied up. Names must be in capitals.

| Macro | What it becomes | Example | Comes from |
|---|---|---|---|
| `{MY_CALL}` | Your call sign | `KC1VXV` | **My call** (Settings, Station) |
| `{MY_GRID}` | Your grid square | `FN42` | **My grid** (Settings, Station) |
| `{MY_PWR}` | Your transmit power, in watts (the number only; type the W yourself) | `50` | **Power W** (Contact) |
| `{DX_CALL}` | The other station's call sign | `G0CALL` | **DX call** (Contact) |
| `{DX_NAME}` | Their first name | `Liz` | QRZ.com lookup |
| `{DX_QTH}` | Their location | `Leeds, England` | QRZ.com lookup |
| `{DX_GRID}` | Their grid square | `IO93fs` | QRZ.com lookup |
| `{RST_SENT}` | The report you're giving them | `595` | **RST sent** (Contact) |
| `{RST_RCVD}` | The report they gave you | `575` | **rcvd** next to RST sent (Contact) |
| `{FREQ}` | Frequency in MHz | `14.230` | **Freq MHz** (Contact), or the radio with CAT |
| `{BAND}` | Band | `20m` | Worked out from the frequency |
| `{MODE}` | The SSTV mode you're sending | `Martin 1` | **Mode** (Transmit) |
| `{UTC}` | Time now, UTC | `19:42Z` | Computer clock |
| `{DATE}` | Date now, UTC | `2026-12-27` | Computer clock |

The QRZ.com macros need your QRZ.com login (below); without it they stay empty.
For example, `{DX_CALL} DE {MY_CALL} UR {RST_SENT} {MY_PWR} W` becomes
`G0CALL DE KC1VXV UR 595 50 W`.

### CAT: following and tuning the radio

**CAT** (Settings, CAT tab) lets the Freq box follow your radio's VFO, so the band, the privilege
check and the log always match the radio. **Find my radio** looks for it too. It speaks the text
protocol of current Yaesu (FT-710, FT-991, FTDX10/101), Kenwood, Elecraft and Flex radios, and
Icom CI-V (finding the address itself); older Yaesu (FT-817/857/897) can be chosen by hand. Only
one program can use a radio's port at a time, so close WSJT-X first, or share the radio through
rigctld (Hamlib) or flrig, which SSTVMax can also connect to. A dot next to the band shows whether
the radio is answering; click it to open the CAT settings.

SSTVMax also tunes the radio, so it's ready for SSTV even if you left it on another band or in
SSB:

- **When SSTVMax starts**, it puts the radio on the frequency you last used for SSTV (the one you
  last picked, or last received or sent a picture on, not wherever the VFO wandered later).
- **When you pick a frequency** from the list (or type one and press Enter), the radio goes there.
- Both also switch the radio to its data mode for SSTV if it isn't there already, on the sideband
  SSTV uses on that band: **LSB below 10 MHz** (160, 80 and 40 m: 3.845, 7.171…) and **USB
  above** (and on 60 m), like voice. That's **DATA-L / DATA-U** on Yaesu, **LSB-D / USB-D** on
  Icom, **PKTLSB / PKTUSB** through rigctld, and the radio's own data modes through flrig. The
  band label next to Freq shows the sideband (for example "40m LSB"). The sideband matters:
  a picture sent on one and received on the other won't decode.
  Kenwood, Elecraft and older Yaesu radios get the frequency only for now.

Tuning only sets the frequency and mode, like turning the dial or pressing a mode button. No menu
setting is ever changed, so WSJT-X and fldigi keep working as before. To turn tuning off, untick
**Tune the radio…** in Settings, CAT; the Freq box then just follows the radio.

### Logging

**Power W** (next to Freq) is your transmit power in watts; it stays until you change it, goes in
the log as TX_PWR, and can go on pictures with `{MY_PWR}`.
**Log QSO** appends the contact to `SSTVMax/sstvmax_log.adi` in your Documents folder (ADIF, for
QRZ/HAMRS).

### QRZ.com lookup and logbook

**Settings, QRZ.com** takes your QRZ.com login. Then typing a DX call looks it up and shows
their name, location and grid; use them on pictures with `{DX_NAME}`,
`{DX_QTH}` and `{DX_GRID}`, and Log QSO saves them in the ADIF. Full details need a QRZ XML
subscription.

The same tab can also send each logged QSO to your QRZ.com logbook: tick the box and paste
the logbook's API key (QRZ.com → Logbook → Settings; needs a QRZ subscription). A duplicate is
reported as already there; a failure is shown, and the contact stays in the ADIF file either way.

The password and API key are stored encrypted for your Windows account (DPAPI), or in your
login Keychain on a Mac, and sent only to QRZ.com over HTTPS. **Remove saved login** (then OK) deletes them
from the computer.

### Received pictures

To put the other station's picture in yours, right-click their picture (or one in the history)
and choose **Put on my picture**. It goes in the corner chosen under Reset (bottom left to
start), and the text line on that edge fits beside it. Clear or Log QSO removes it.

To delete received pictures, right-click one in the history column and choose **Delete**
(Ctrl-click, ⌘-click on a Mac, or Shift-click to pick several first, or press the Delete key).
The picture (and its audio, if saved) go to the Recycle Bin (the Trash on a Mac), so a mistake can be undone
there.

Received pictures are saved in `SSTVMax` in your Pictures folder by default, wherever the app is
installed. **Open folder** (Receive) opens it, and its tooltip shows where it is; Settings,
Pictures picks another folder. The same tab can also save the audio of each received picture
(off by default; about 3 MB per two-minute picture), which is only needed for troubleshooting.

### Modes and missed pictures

Receive (and Transmit) handle Martin 1/2, Scottie 1/2 and Robot 36. A picture starts when its VIS header is heard,
or, if the header was lost (a fade, or tuning in partway), from its sync pulses after about
8 seconds; the status line then says "started from sync". A header for a mode SSTVMax
can't decode yet is reported ("Heard PD120…"). **Save audio** writes the last 5 minutes of
receive audio to the pictures folder: send that along when a picture didn't decode.

## Development

```sh
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
pytest                      # round-trip tests with noise, clock drift, mistuning
```

Try the engine on WAV files:

```sh
sstvmax-cli encode photo.jpg out.wav --mode martin1 --fit letterbox
sstvmax-cli decode out.wav
```

Run the app from source: `sstvmax` (or `python -m sstvmax.app`).

Build the Mac app yourself with `packaging/build-mac.sh` (venv active). It writes
`dist/SSTVMax.app` and `dist/SSTVMax-<version>-mac-<arch>.dmg`.

## Releasing

Bump `__version__` in `src/sstvmax/__init__.py` and `version` in `pyproject.toml`, add a
`## <version>` entry to `CHANGELOG.md` saying what changed in plain words, commit,
then `git tag v<version> && git push --tags`. GitHub Actions tests, builds the Windows
installer and the Mac disk image, self-tests both packaged apps, and publishes one Release with both.
The release page starts with that version's CHANGELOG entry; a tag without one fails before
the builds start.

## License

Copyright © 2026 Matt Laudato (KC1VXV).

SSTVMax is free software: you can redistribute it and/or modify it under the terms of the
[GNU General Public License](LICENSE) as published by the Free Software Foundation, either
version 3 of the License, or (at your option) any later version. It is distributed in the hope
that it will be useful, but WITHOUT ANY WARRANTY; without even the implied warranty of
MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.

The installers also contain Qt for Python (LGPL-3.0), NumPy, SciPy, Pillow, PortAudio,
python-sounddevice, pyserial and keyring, each under its own license.
