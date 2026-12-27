# PyInstaller recipe for the macOS app bundle (SSTVMax.app).
# Built by CI, or locally with:  packaging/build-mac.sh
# The Windows build uses plain pyinstaller arguments; the Mac one needs a spec
# for the Info.plist entries below (above all the microphone permission:
# without it macOS gives the app silence instead of the radio's audio).
from PyInstaller.utils.hooks import collect_data_files

from sstvmax import __version__

# Never change this: macOS files the microphone permission and the Keychain
# items under it, so a new id would look like a different app.
BUNDLE_ID = "org.sstvmax.SSTVMax"

a = Analysis(
    ["launch.py"],
    datas=collect_data_files("sounddevice")      # the bundled PortAudio library
          + [("../LICENSE", ".")],
    hiddenimports=["keyring.backends.macOS"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="SSTVMax",
    console=False,
    argv_emulation=False,
    target_arch=None,             # the architecture of the Python doing the build
    codesign_identity=None,       # ad-hoc signature
)
coll = COLLECT(exe, a.binaries, a.datas, name="SSTVMax")
app = BUNDLE(
    coll,
    name="SSTVMax.app",
    icon=None,
    bundle_identifier=BUNDLE_ID,
    version=__version__,
    info_plist={
        "CFBundleDisplayName": "SSTVMax",
        "CFBundleShortVersionString": __version__,
        "CFBundleVersion": __version__,
        "NSMicrophoneUsageDescription":
            "SSTVMax listens to your radio's audio to receive SSTV pictures.",
        "NSHighResolutionCapable": True,
        "LSApplicationCategoryType": "public.app-category.utilities",
        "LSMinimumSystemVersion": "12.0",
    },
)
