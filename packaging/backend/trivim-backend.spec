# PyInstaller recipe for the local service. Run through scripts/build-installer.ps1.
import ssl
from pathlib import Path

backend = Path(SPECPATH).resolve().parents[1] / "services" / "backend"

datas = [(str(backend / "app" / "database" / "migrations"), "app/database/migrations")]
# Some Python builds keep a list of distrusted certificate authorities beside ssl.py and cannot open a secure
# connection without it. PyInstaller does not know about that file.
datas += [(str(pem), ".") for pem in Path(ssl.__file__).parent.glob("*.pem")]

analysis = Analysis(
    [str(Path(SPECPATH) / "run_backend.py")],
    pathex=[str(backend)],
    datas=datas,
    hiddenimports=["keyring.backends.Windows"],
    hookspath=[str(Path(SPECPATH) / "hooks")],
    excludes=["tkinter", "pytest", "_pytest", "PyInstaller", "setuptools", "pip"],
)
# A console program, because the shell holds its stdin open to say it is alive. The shell starts it without a window.
exe = EXE(
    PYZ(analysis.pure), analysis.scripts, [], exclude_binaries=True, name="trivim-backend", console=True, upx=False,
    icon=str(Path(SPECPATH).resolve().parents[1] / "apps" / "desktop" / "src-tauri" / "icons" / "icon.ico"),
)
COLLECT(exe, analysis.binaries, analysis.datas, upx=False, name="trivim-backend")
