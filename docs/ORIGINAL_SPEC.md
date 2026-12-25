# Original spec (draft, written with Gemini, 2026-12-25)

> Kept for reference exactly as first written. Where it disagrees with
> `PLAN.md`, **PLAN.md wins**.

# Project: Modern Cross-Platform Analog SSTV Transceiver App

## Goal
Build a modern, dead-simple, cross-platform desktop application for amateur radio analog SSTV (Slow-Scan Television) that replaces legacy Windows XP-era tools like MMSSTV. The UX must feel as clean, intuitive, and QSO-focused as WSJT-X is for FT8—eliminating manual file conversions, clunky GDI template editors, and legacy serial port bugs.

## Core UX & Workflow Requirements
1. **Effortless Image Library Management:**
   - Native drag-and-drop and file picker support for modern formats (`.jpg`, `.png`, `.webp`, `.heic`).
   - Built-in non-destructive crop/fit tool that automatically handles aspect ratios (e.g., cropping or letterboxing vertical 3:4 phone photos to 4:3 SSTV frames like 320x256 or 640x496 without distortion).
   - Persistent thumbnail gallery of clean background photos stored in a standard app data directory.

2. **True Layered Text & Macro Overlays:**
   - Decouple background images from text templates completely using a real alpha-channel compositing canvas (anti-aliased TrueType fonts with configurable drop shadows/outlines so text is readable over any photo).
   - Users can mix and match any background photo with any saved text overlay template on the fly.
   - Support dynamic live-preview macros populated from user settings, rig state, and QRZ lookups:
     - Operator: `{MY_CALL}`, `{MY_GRID}`, `{MY_NAME}`, `{MY_QTH}`
     - Contact (from QRZ & QSO panel): `{DX_CALL}`, `{DX_NAME}`, `{DX_QTH}`, `{DX_GRID}`, `{DX_COUNTRY}`, `{RST_SENT}`, `{RST_RCVD}`
     - Operating State: `{UTC}`, `{DATE}`, `{FREQ}`, `{BAND}`, `{MODE}`

3. **Seamless WSJT-X-Style QSO & Logging Workflow:**
   - **Receive & Inspect:** Live RX canvas decodes incoming SSTV images in real time and auto-saves them as timestamped PNGs with metadata (frequency, mode) in a scrollable history drawer, plus a one-click "Clear RX Canvas" button that preserves history.
   - **Callsign Entry & Instant QRZ Lookup:** Because analog SSTV callsigns are read by eye off the received image, provide a prominent `DX Call` input field in the QSO/Log panel. As soon as the operator types the callsign and hits Enter/Tab, automatically query the **QRZ XML Logbook Data API** (using stored user credentials) to fetch the remote operator's Name, QTH, Grid Square, and Country—immediately populating all `{DX_*}` macros on the active TX preview canvas.
   - **One-Click Reply & ADIF Export:** Provide quick-select `RST Sent` / `RST Rcvd` fields (defaulting to `595`), a one-click "Transmit Reply" button, and a "Log QSO" button that writes the contact to a local logbook and exports/appends standard **ADIF (`.adi`)** files.

## Technical Architecture & Hardware Integration
1. **SSTV DSP Engine (TX & RX):**
   - Implement standard analog FM SSTV audio modulation/demodulation (`1200 Hz` sync, `1500 Hz` black, `2300 Hz` white, `1900 Hz` leader + VIS header codes).
   - Support primary HF modes: **Martin 1/2**, **Scottie 1/2**, **PD120/180/290**, and **Robot 36/72**.
   - Include automatic VIS mode detection, slant correction on RX, and an audio waterfall/spectrum tuning indicator.
   - Provide an in-app **TX Audio Output Gain** slider (normalizing PCM amplitude before hitting the OS soundcard) so users can dial in zero-ALC transmit audio without touching the OS Volume Mixer.

2. **Modern Rig Control & Audio Routing:**
   - **Audio:** Selectable USB Audio Codec input/output via PortAudio/sounddevice.
   - **Rig Control & PTT:** Support **flrig XML-RPC** (`localhost:12345`), **Hamlib (`rigctld`)**, and direct modern serial CAT (`38400`+ baud, e.g., Yaesu FT-710 `FA`/`MD`/`TX` commands + RTS/DTR PTT) so frequency, sideband (`DATA-U` / `DATA-L`), and PTT work reliably out of the box.
   - Include one-click band/frequency presets (e.g., `14.230 MHz USB`, `7.175+ MHz`, `3.845 MHz`, `28.680 MHz`).

## Suggested Tech Stack & First Milestone
- **Stack:** Suggest the cleanest architecture (e.g., **Python + PySide6/Qt + NumPy/SciPy + Pillow + sounddevice** for rapid DSP/UI iteration, or **Rust + Tauri + React/Canvas** for a single standalone binary).
- **Phase 1 Deliverable (MVP):**
  1. USB audio device selector + `flrig`/serial PTT integration.
  2. Drag-and-drop image loader with auto-crop/letterbox to `320x256`.
  3. QSO/Log panel with `DX Call` entry -> QRZ XML API lookup -> live alpha-layered text/macro overlay preview (`{MY_CALL}`, `{DX_CALL}`, `{DX_NAME}`, `{DX_QTH}`, `{RST_SENT}`).
  4. Real-time Martin 1 & Scottie 1 TX audio generator with an in-app TX gain slider and ADIF `.adi` log export.

## Nice-to-Have Features (Phase 2)
- **Optional OCR Callsign Pre-Fill:** Run lightweight OCR on the decoded RX image upon completion to suggest/pre-fill detected amateur radio callsign patterns into the `DX Call` box for one-click confirmation.
- **Direct QRZ Logbook Upload:** Push logged QSOs directly to the user's online QRZ Logbook via the QRZ Logbook API (using their QRZ API key) alongside local ADIF export.
