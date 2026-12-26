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

On first start SSTVMax asks for your call, grid and US license class. Before transmitting it
warns if your call isn't on the picture, or if the Freq box is outside your privileges
(it assumes USB and checks the whole signal; choose license “Not US” to turn this off).
Frequencies you can't transmit on are labelled *listen only*.

Fill in **My call** and **My grid** once. Text is drawn on the picture you send from the
**Text** preset (CQ / Reply / 73), and each preset's two lines can be edited, with placeholders
like `{DX_CALL}`, `{MY_CALL}` and `{RST_SENT}`. Typing a **DX call** switches CQ to Reply.
**Log QSO** appends the contact to `Documents\SSTVMax\sstvmax_log.adi` (ADIF, for QRZ/HAMRS).

**QRZ…** (Radio section) takes your QRZ.com login. Then typing a DX call looks it up and shows
their name, location and grid; use them on pictures with `{DX_NAME}`,
`{DX_QTH}` and `{DX_GRID}`, and Log QSO saves them in the ADIF. Full details need a QRZ XML
subscription. The password is stored encrypted for your Windows account (DPAPI).

To put the other station's picture in yours, right-click their picture (or one in the history)
and choose **Put on my picture**. It goes in the corner chosen under Reset (bottom left to
start), and the text line on that edge fits beside it. Clear or Log QSO removes it.

Received pictures (and the raw audio of each, for testing) are saved in
`Pictures\SSTVMax` by default, wherever the app is installed. The Receive panel shows the
folder; **Change…** picks another one.

Receive decodes Martin 1/2 and Scottie 1/2. A picture starts when its VIS header is heard,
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
installer, self-tests the packaged app, and publishes a Release.
