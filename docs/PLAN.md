# SSTVMax — Plan

The authoritative plan. `ORIGINAL_SPEC.md` is the first draft; where they differ, this file wins.

## Goal
A modern, simple, cross-platform SSTV app for amateur radio that replaces MMSSTV. Eventually free to download, with donations. Developed privately until a working beta is ready for testers.

## Decisions (2026-12-25)
| Topic | Decision |
|---|---|
| Name | **SSTVMax** (repo folder `sstvmax`) |
| Visibility | **Private** repo until there's a working beta; release publicly later |
| Stack | Python 3.12 + PySide6 (Qt) + NumPy/SciPy + Pillow + sounddevice *(proposed, not objected to)* |
| Test radio | Yaesu FT-710, built-in USB (audio codec + virtual COM ports) |
| Dev machine | Mac. DSP is developed and tested here against WAV files |
| Test machine | Windows "ham laptop": download the installer from GitHub Releases, install, test |
| Builds | GitHub Actions builds a Windows installer on each version tag and attaches it to a Release. Unsigned at first, so SmartScreen shows "Run anyway"; code signing comes before public release |

## Minimum radio support, for any ham
1. **Recognize the radio on USB:** pair its USB audio device with its COM port, make a best guess, then confirm with a test button (RX audio level, TX tone, PTT).
2. **Transmit and receive over the radio's USB audio.**
3. **PTT:** VOX (default, no setup), serial RTS/DTR, or a single CAT TX on/off command.

CAT control of frequency and mode, flrig and rigctld come in a later phase.

## Phase 1 — first round-trip contact
1. Choose an audio device, plus a live waterfall for tuning
2. **RX:** Martin 1 + Scottie 1, VIS auto-detect, slant correction, auto-save PNG history
3. **TX:** Martin 1 + Scottie 1, in-app TX gain slider, PTT (VOX / RTS-DTR / CAT TX)
4. Drag-and-drop image, with auto crop/letterbox to the mode's frame size
5. Text overlay with `{MY_CALL}`, `{DX_CALL}`, `{RST_SENT}`
6. Contact log panel (DX call, RST sent/received, default 595) plus ADIF `.adi` export
7. CI: Windows installer published to GitHub Releases

### Testing approach
- Loopback: our own TX output decodes in our own RX
- Fixed test recordings: real off-air WAVs (from the FT-710) committed as test fixtures
- Cross-check our TX against MMSSTV on the ham laptop

## Phase 2+
- QRZ lookup that fills the `{DX_*}` macros. Needs a **QRZ XML Logbook Data subscription**, which is separate from the free Logbook API key that HAMRS uses for uploads. **Check which one Matt has.**
- QRZ Logbook upload (uses the Logbook API key)
- More modes: Martin 2, Scottie 2, PD120/180/290, Robot 36/72
- Saved overlay templates, drop shadows/outlines, thumbnail gallery, HEIC (`pillow-heif`)
- CAT frequency/mode control, band presets, flrig, rigctld
- OCR callsign pre-fill
- macOS/Linux builds, code signing, donations (GitHub Sponsors / Ko-fi), license choice at public release

## To check before relying on it
- Licenses of QSSTV, slowrx and Robot36, if we borrow any code or algorithms
- That the FT-710 serial port exposes RTS/DTR PTT, and which menu setting enables it
