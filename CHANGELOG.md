# What's new in SSTVMax

Each release's entry also appears at the top of its page on GitHub Releases.

## 0.5.1

- **LSB below 10 MHz.** SSTV is worked on LSB on 160, 80 and 40 m (3.845, 7.171), so CAT now puts the radio in its LSB data mode there (DATA-L on Yaesu, LSB-D on Icom, PKTLSB through rigctld). 60 m and everything from 30 m up stay on USB.
- The band label shows the sideband, e.g. "40m LSB".
- The license-class check knows which side of the dial the signal is on. On 40 m, General operators need the dial at 7.178 MHz or above; 7.175 is now listen only.

## 0.5.0

First public release.

- Receives and sends Martin 1/2, Scottie 1/2 and Robot 36, with automatic mode detection and recovery of pictures that started before you tuned in.
- Text on your pictures from CQ / Reply / 73 presets with macros, plus the other station's picture inset in yours.
- CAT for Yaesu, Icom, Kenwood, Elecraft and Flex radios, or through rigctld or flrig: follows your VFO and can tune the radio to your SSTV frequency in its data mode. Before tuning it reads the radio, and the status line says what changed.
- ADIF logging, QRZ.com lookups and optional QRZ logbook upload.
- Find my radio, a Tune button for setting transmit level, and a US license-class check.
- File → Settings holds the setup (station, audio and PTT, CAT, QRZ.com, pictures). The controls you use while operating stay on the main window.
- Saving a WAV of each received picture is now a setting, off by default.
