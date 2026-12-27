# SSTVMax

A modern, cross-platform SSTV (slow-scan television) app for amateur radio.

Status: early development, private. See [docs/PLAN.md](docs/PLAN.md).

## Installing on Windows (testers)

1. Open the repo's **Releases** page on GitHub and download `SSTVMax-Setup-<version>.exe`.
2. Run it. It isn't code-signed yet, so SmartScreen will warn: click **More info → Run anyway**.
   No admin rights are needed. Installing a newer version upgrades the old one in place.
3. In the app, press **Find my radio**, check the devices it picked, then press **Tune**.
   The radio should key and step through the tones a picture uses. Level works while
   transmitting: with the radio's meter on **Po**, raise it until power stops rising and ALC
   just starts to move, then back off a little. Leave SSTVMax's own entry in the Windows volume mixer at 100 and use
   Level instead; very low mixer settings make the audio coarse.

## Installing on a Mac (testers)

Apple Silicon Macs (M1 and later), macOS 12 or newer.

1. From the **Releases** page download `SSTVMax-<version>-mac-arm64.dmg`, open it and drag
   **SSTVMax** onto **Applications**.
2. Open it from Applications. It isn't notarized by Apple yet, so macOS blocks the first launch
   ("can't be opened" / "can't check it for malicious software"). Open **System Settings →
   Privacy & Security**, scroll to the message about SSTVMax and click **Open Anyway**.
3. macOS asks once for the microphone: click **Allow**. That is how SSTVMax hears the radio.
   If you clicked Don't Allow, turn SSTVMax on in **System Settings → Privacy & Security →
   Microphone**. Each new version may ask again.
4. Radio audio: pick the radio's USB audio codec for input and output. Serial ports appear as
   `/dev/cu.…` (for example `/dev/cu.usbserial-…` or `/dev/cu.SLAB_USBtoUART`).
   On older macOS versions a Silicon Labs CP210x radio may need the driver from Silicon Labs.

To build the Mac app yourself: `packaging/build-mac.sh` (venv active). It writes
`dist/SSTVMax.app` and `dist/SSTVMax-<version>-mac-<arch>.dmg`.

On first start SSTVMax asks for your call, grid and US license class. Before transmitting it
warns if your call isn't on the picture, or if the Freq box is outside your privileges
(it assumes USB and checks the whole signal; choose license “Not US” to turn this off).
Frequencies you can't transmit on are labelled *listen only*.

Fill in **My call** and **My grid** once. Text is drawn on the picture you send from the
**Text** preset (CQ / Reply / 73). Each preset has a top, middle and bottom line (the middle one
starts empty), all editable, with placeholders like `{DX_CALL}`, `{MY_CALL}` and `{RST_SENT}`.
Putting `{MY_CALL}` in more than one line means a picture that fades partway still shows it. Typing a **DX call** switches CQ to Reply.
**CAT…** (Radio section) lets the Freq box follow your radio's VFO, so the band, the privilege
check and the log always match the radio. **Find my radio** looks for it too. SSTVMax only reads the
frequency and never changes a radio setting. It speaks the text protocol of current Yaesu (FT-710,
FT-991, FTDX10/101), Kenwood, Elecraft and Flex radios, and Icom CI-V (finding the address itself);
older Yaesu (FT-817/857/897) can be chosen by hand. Only one program can use a radio's port at a
time, so close WSJT-X first, or share the radio through rigctld (Hamlib) or flrig, which SSTVMax
can also connect to. A dot next to the band shows whether the radio is answering.

**Power W** (next to Freq) is your transmit power in watts; it stays until you change it, goes in
the log as TX_PWR, and can go on pictures with `{MY_PWR}`.
**Log QSO** appends the contact to `Documents\SSTVMax\sstvmax_log.adi` (ADIF, for QRZ/HAMRS).

**QRZ…** (Radio section) takes your QRZ.com login. Then typing a DX call looks it up and shows
their name, location and grid; use them on pictures with `{DX_NAME}`,
`{DX_QTH}` and `{DX_GRID}`, and Log QSO saves them in the ADIF. Full details need a QRZ XML
subscription.

The same dialog can also send each logged QSO to your QRZ.com logbook: tick the box and paste
the logbook's API key (QRZ.com → Logbook → Settings; needs a QRZ subscription). A duplicate is
reported as already there; a failure is shown, and the contact stays in the ADIF file either way.

The password and API key are stored encrypted for your Windows account (DPAPI), or in your
login Keychain on a Mac, and sent only to QRZ.com over HTTPS. **Remove saved login** deletes them
from the computer.

To put the other station's picture in yours, right-click their picture (or one in the history)
and choose **Put on my picture**. It goes in the corner chosen under Reset (bottom left to
start), and the text line on that edge fits beside it. Clear or Log QSO removes it.

To delete received pictures, right-click one in the history column and choose **Delete**
(Ctrl- or Shift-click to pick several first, or press the Delete key). The picture and its audio
go to the Recycle Bin, so a mistake can be undone there.

Received pictures (and the raw audio of each, for testing) are saved in
`Pictures\SSTVMax` by default, wherever the app is installed. The Receive panel shows the
folder; **Change…** picks another one.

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

## Releasing

Bump `__version__` in `src/sstvmax/__init__.py` and `version` in `pyproject.toml`, commit,
then `git tag v<version> && git push --tags`. GitHub Actions tests, builds the Windows
installer and the Mac disk image, self-tests both packaged apps, and publishes one Release with both.
