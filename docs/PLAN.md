# SSTVMax — Plan

The authoritative plan. `ORIGINAL_SPEC.md` is the first draft; where they differ, this file wins.

## Goal
A modern, simple, cross-platform SSTV app for amateur radio that replaces MMSSTV. Free and open source (GPL-3.0). Developed privately until v0.5.0, the first public release.

## Decisions (2026-12-25)
| Topic | Decision |
|---|---|
| Name | **SSTVMax** (repo folder `sstvmax`) |
| Visibility | Private until v0.5.0 (2026-12-29), then public, from a fresh repo with clean history |
| Stack | Python 3.12 + PySide6 (Qt) + NumPy/SciPy + Pillow + sounddevice *(proposed, not objected to)* |
| Test radio | Yaesu FT-710, built-in USB (audio codec + virtual COM ports) |
| Dev machine | Mac. DSP is developed and tested here against WAV files |
| Test machine | Windows "ham laptop": download the installer from GitHub Releases, install, test |
| Builds | GitHub Actions builds a Windows installer on each version tag and attaches it to a Release. Unsigned at first, so SmartScreen shows "Run anyway"; code signing comes before public release |

## Minimum radio support, for any ham
1. **Recognize the radio on USB:** pair its USB audio device with its COM port, make a best guess, then confirm with a test button (RX audio level, TX tone, PTT).
2. **Transmit and receive over the radio's USB audio.**
3. **PTT:** serial **RTS** (default), DTR, a single CAT TX on/off command, or VOX.
   - FT-710 test setup: RTS on the **Standard** COM port, already configured for WSJT-X. VOX is NONE. **Don't require any radio menu changes.**
   - The COM port can't be shared with WSJT-X while both apps are open.

CAT control of frequency and mode, flrig and rigctld come in a later phase.

## Status
- **2026-12-25: DSP engine (step 2 RX + step 3 TX audio) built and tested offline.** Martin 1 and Scottie 1 encode, then decode with VIS auto-detect, slant correction (measures sound-card drift to within a few ppm) and mistuning correction (±150 Hz). Tested on synthetic signals: clean, ±800 ppm, 60 Hz mistuning, 8 dB SNR combined, and 0 dB (noisy but correct geometry). No false VIS in noise. VIS is found down to about −6 dB. 20 tests. `sstvmax-cli` encodes and decodes WAV files.
- **2026-12-25: v0.1.0, the first installable app.** PySide6 window with audio in/out and PTT selection, "Find my radio", live RX with progressive display and auto-save (PNG + raw WAV), waterfall, level meter, TX of a dropped/chosen picture (crop or fit), TX level slider, Tune tone, RTS/DTR PTT (port opened only while transmitting, lines held low before open). GitHub Actions builds a per-user Inno Setup installer on `v*` tags and self-tests the frozen exe.
- 2026-12-25: v0.1.1 saved pictures to Pictures\SSTVMax (Change… button). Matt confirmed on Windows: installer OK, Tune keyed the FT-710.
- **2026-12-25: v0.2.0 completes Phase 1 features.** Station (My call/grid), text overlay with CQ/Reply/73 presets plus macros and outlined text, contact panel (DX call, RST, freq/band), Log QSO → ADIF in Documents\SSTVMax. Level meter recalibrated (green −60..−10 dBFS).
- **2026-12-25: v0.3.0.** First-run dialog (call, grid, license class). Station-ID check: warns before sending a picture without My call in its text. US license-class privilege check (Part 97 image segments, whole signal assuming USB, band edges included) warns before Transmit/Tune; out-of-privilege presets are labelled "listen only". "Not US" disables it.
- 2026-12-26: v0.3.1–0.3.4 layout fixes, TX scan line, TX level in dB and live while transmitting. **v0.3.5:** first live listen on 14.230 heard signals but copied nothing, so RX now reports VIS codes of modes it can't decode ("Heard PD120…") and a Save audio button writes the last 2 min of receive audio.
- 2026-12-26: v0.3.6 adds Martin 2 and Scottie 2 (RX and TX). MMSSTV on 14.230 showed mostly Martin 1 and Scottie 2, so the Martin 1 miss still needs a recording to diagnose.
- **2026-12-26: v0.3.7, start without a header.** Off-air recordings showed the headers getting lost in fades (a Scottie 1 came in with its header ~40 dB below the picture). RX now also starts from a train of sync pulses at a mode's line period (contrast test rejects steady tones; pulse frequencies must agree), recovers the top of a late-started picture once its syncs stop (pictures are always 256 lines), finishes when syncs stop for 10 s, and measures tuning from the averaged sync spectrum. VIS now needs leader, start and stop bits each present and every bit decisive (the false "Robot 12" / VIS 127 on steady tones). Save audio keeps 5 min. Known limits: a very weak picture (sync train near the noise) still won't start itself; a picture that fades out for 10 s+ near its end, after a late start, gets placed too low.
- **2026-12-26: first round-trip contact.** Matt (KC1VXV) called CQ on v0.3.7; another station replied in Martin 2, decoded unaided; QSO completed, logged with Log QSO and the ADIF imported into QRZ cleanly. Phase 1's goal is met.
- **2026-12-26: v0.4.0, QRZ.com lookup** (Matt's priority over more modes). QRZ… dialog with Test; password DPAPI-encrypted; DX call looked up 0.7 s after typing (worker thread, session reuse, re-login on expiry, cache); name/QTH/grid shown in the Contact panel, macros {DX_NAME}/{THEIR_NAME}/{DX_QTH}/{DX_GRID}, ADIF NAME/QTH/GRIDSQUARE. Contact panel now two rows (min window width 970).
- **2026-12-26: v0.4.1, inset.** Right-click a received/history picture → Put on my picture: a bordered thumbnail (1/3 width) in a chosen corner; the text line on that edge fits beside it (Matt chose this over overlap). Cleared with the contact. {THEIR_NAME} alias retired. Later: movable text blocks, fonts.
- **2026-12-26: v0.4.2, no more split pictures.** Matt saw one picture saved as two files. Cause (0.3.7): a picture ended when its syncs failed a strict check for 10 s, which weak signals (no sync ever passes) and fades triggered; the sync start then caught the rest. Now: a picture ends at full length, or 30 s after clearly present syncs stop, or at once when a new VIS / out-of-step sync train follows its last syncs. Also: the strict per-bit VIS check rejected a real Robot 36 header with one faded bit; now the bits must be clear overall (geometric-mean power ratio ≥ 3, every bit ≥ 1.2).
- **2026-12-28: v0.4.11, CAT tunes the radio.** Matt's case: left the radio on SSB, PC rebooted, restarted SSTVMax and forgot both the frequency and DATA-U. Now at start (once the radio answers) and when a frequency is picked from the list or typed + Enter, SSTVMax sets the VFO and the data mode if it isn't there already: Yaesu text `FA<9 digits>;` + `MD0;`/`MD0C;` (DATA-U); Kenwood/Elecraft (11-digit FA) frequency only; Icom CI-V 05 (freq), 04/06 (USB), 1A 06 01 01 (data mode, skipped on radios that answer NG); old Yaesu 5-byte frequency only; rigctld `F`, `m`, `M PKTUSB 0`; flrig rig.set_vfo + first available of DATA-U/USB-D/PKTUSB/DIGU... The start frequency is `qso/sstv_freq`: the last one picked/typed, or where a picture was received or sent, never where the VFO wandered with CAT following. One checkbox in the CAT dialog (on by default) turns tuning off. Matt chose no prompts and no pre-TX mode check (too much complexity). Simulated radios in tests; FT-710 test passed (14.290 USB → 21.340 DATA-U at start; picking in the app works).
- **2026-12-29: v0.5.1, LSB below 10 MHz.** Matt noticed SSTV on 160/80/40 m is LSB by convention (3.845, 7.171, 7.173), USB elsewhere; 60 m USB by rule. A sideband mismatch mirrors the audio and nothing decodes, so CAT now tunes DATA-L (Yaesu MD08) / LSB-D (Icom 06 00 + 1A 06 01 01) / PKTLSB (rigctld) / the radio's data-LSB through flrig below 10 MHz. The license check uses the right side of the dial (on LSB the signal is dial-2.3..dial-1.1 kHz), so General on 40 m needs the dial at 7.178 or above (7.175 is now listen only). The band label shows the sideband ("40m LSB"). RX needs nothing: the radio's demodulator un-mirrors it.
- **2026-12-29: v0.5.0, first public release.** Same app as 0.4.13 (tested by Matt on Windows). README front page for new users; repo made public from a fresh copy (the old private one is kept as an archive). Donations deferred until there's demand.
- **2026-12-28: v0.4.12, tune reads first.** Before tuning, SSTVMax reads the frequency (and the mode, as before), so the status says e.g. "Radio tuned to 21.340 MHz, DATA-U (was 14.290 MHz USB)", naming only what changed.
- **2026-12-28: v0.4.13, menu and Settings window.** Menu bar: File (Settings… Ctrl+, / Open pictures folder / Open log folder / Exit Ctrl+Q), Help (How to use SSTVMax → README, About). On a Mac, Settings/Quit/About move to the SSTVMax menu (Qt menu roles). One Settings window (app/settings.py) with tabs Station, Audio & PTT, CAT, QRZ.com, Pictures, saved only on OK; the old CAT and QRZ dialogs became tabs. Matt's rule: controls used while operating stay on the main window. Gone from it: the Radio panel (audio, PTT, Find my radio, Refresh, CAT…, call/grid/license), QRZ…, the pictures folder's Change… and Saved to (Open folder stays, path in its tooltip). The CAT dot opens Settings at the CAT tab; the window title shows the call. New Pictures setting: save the audio of each received picture, OFF by default (it used to always save a WAV; ~3 MB each). Saved devices are looked up when used (saved one if plugged in, else a radio-looking one, else the first), so a radio that's off at start doesn't overwrite the saved choice.
- **2026-12-28: v0.4.10, GPL and layout.** Licensed GPL-3.0-or-later (LICENSE shipped in both installers; About link in the status bar with version, copyright, GPL notice, source link). QRZ… moved to the Contact panel (end of the DX call row). Tests and docs use only unassignable example calls. README: Using SSTVMax section and a macros table.
- **2026-12-27: v0.4.9, Mac build.** `packaging/sstvmax-mac.spec` + `packaging/build-mac.sh` make `SSTVMax.app` (ad-hoc signed, bundle id `org.sstvmax.SSTVMax`, never change it: macOS files the microphone permission and Keychain items under it) and a drag-to-Applications DMG. Info.plist carries NSMicrophoneUsageDescription (without it macOS feeds the app silence). QRZ password and logbook key go in the login Keychain (`keyring`, macOS only); settings hold only `keychain:<name>`, and Remove saved login deletes the items. CI: a `mac-dmg` job on macos-latest (Apple Silicon) builds and self-tests the bundle; a `release` job publishes the Windows installer and the DMG together. Not notarized: first launch needs Privacy & Security → Open Anyway. Intel Macs not built.
- **2026-12-27: v0.4.8, CAT (read frequency).** Freq box follows the VFO about once a second (not while the user is typing in it). Read-only queries only, so other programs' radio setups are untouched. Protocols: text (FA;/ID; for Yaesu new, Kenwood, Elecraft, Flex), Icom CI-V (probes the factory addresses + broadcast at once, ignores USB echo), older Yaesu 5-byte (manual only: they treat any 5 bytes as a command), rigctld and flrig (to share the radio with WSJT-X). Find my radio searches rigctld/flrig then radio-like ports (Silicon Labs CP210x, Enhanced COM, Icom/Kenwood names; generic FTDI/CH340/Prolific only from the CAT dialog's Search), at the usual speeds, 8N2, RTS/DTR low (RTS high also tried only on Yaesu's Enhanced port). CAT releases its port during each transmission (Icom: one port for CAT and PTT). Bluetooth ports skipped. Simulated radios in tests; not yet tried on a real radio.
- **2026-12-27: v0.4.7, Robot 36.** RX and TX. YUV: 88 ms Y and 44 ms chroma per 150 ms line, R-Y on even lines and B-Y on odd (BT.601 studio range, MMSSTV/slowrx coefficients); the separator tone (1500/2300 Hz) decides the pairing by majority, so a sync-started picture a line out still gets the right colours. Robot pixels are short, so chroma is averaged over 5 px and luma over 3 (noisy error 48 -> 32). Matt's two 16:29Z recordings decode from their VIS: 236/240 synced, separators agree with the pairing on 86% of lines. Idle CPU 87 ms/s (84 without). Matt missed a Robot 36 that might have been a QSO reply.
- **2026-12-26: v0.4.6, transmit power in the log.** Power W box in Contact (remembered), logged as ADIF TX_PWR, macro {MY_PWR}. Matt logs power on every QSO (50 W barefoot, ~350 W with the amp at TX level -39 dB).
- **2026-12-26: v0.4.5, delete saved pictures.** Right-click Delete (or the Delete key) in the history column, several at once with Ctrl/Shift-click; the PNG and its WAV go to the Recycle Bin (QFile.moveToTrash). A quality filter that skips saving junk was offered and deferred by Matt.
- **2026-12-26: v0.4.4, middle text line and QRZ logbook upload.** A third (middle) text line per preset, so the call can be at top, middle and bottom for weak copy; a line that would run into the inset fits beside it. QRZ dialog now says plainly where the password goes, has **Remove saved login**, and an optional upload of each logged QSO to the QRZ logbook (Logbook API: POST KEY/ACTION=INSERT/ADIF to logbook.qrz.com/api; key-check Test uses ACTION=STATUS; duplicates reported, not errors). Second round-trip QSO (with Ohio) on v0.4.3.
- **2026-12-26: v0.4.3, sync pulses by matched filter.** Matt's 18:33Z recording: a faded Martin 1 with no usable header was caught 86 s late and SSTVMax stayed on the previous (joined) picture. Cause: sync pulses were judged by frequency readings, which noise pulls toward 1900 Hz (folded sync read 1494 Hz). Now the fraction of power at the sync tone (matched filter) is used for detection, presence, tracking and the look-back (median 0.56 at syncs vs 0.05 noise); the look-back re-fits the line period as it goes and stops where pulses thin below half; tuning from syncs accepted only from a real peak; sync-started pictures are dropped (not saved) unless 40% of their first 20 lines have pulses. Replay: caught at 87 s with start 79 s (was 161/154). Receive view clears to Listening 5 s after a picture is saved. 14.227 added. Idle CPU 76 ms/s on the Mac.
- Next: decode quality on real signals (get the first QSO's PNG/WAV), Robot 36, then Phase 2.
- Not yet built: CAT TX command PTT, QRZ lookup (Phase 2).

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
- Synthetic stress tests: noise, sound-card clock drift (ppm), mistuning
- No real WAV recordings exist yet, so the RX will save raw audio alongside each decoded image, and real test recordings will accumulate from use
- Cross-check our TX against MMSSTV on the ham laptop

## Phase 2+
- QRZ lookup that fills the `{DX_*}` macros. Needs a **QRZ XML Logbook Data subscription**, which is separate from the free Logbook API key that HAMRS uses for uploads. **Check which one Matt has.**
- QRZ Logbook upload (uses the Logbook API key)
- More modes: PD120/180/290, Robot 72 (Martin 2, Scottie 2, Robot 36 done)
- Saved overlay templates, drop shadows/outlines, thumbnail gallery, HEIC (`pillow-heif`)
- CAT frequency/mode control, band presets, flrig, rigctld
- OCR callsign pre-fill
- Linux build, Intel Mac build, code signing and Apple notarization (Developer ID, $99/yr), donations (GitHub Sponsors / Ko-fi), license choice at public release

## To check before relying on it
- Licenses of QSSTV, slowrx and Robot36, if we borrow any code or algorithms
