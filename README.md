# SSTVMax

A modern, cross-platform SSTV (slow-scan television) app for amateur radio.

Status: early development, private. See [docs/PLAN.md](docs/PLAN.md).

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
