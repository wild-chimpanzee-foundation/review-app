import argparse
from pathlib import Path

project_root = Path.cwd()
parser = argparse.ArgumentParser()
parser.add_argument("--browser", action="store_true", help="Build the browser desktop preview")
options = parser.parse_args()

name = "VideoAnnotationBrowser" if options.browser else "VideoAnnotation"
entry_point = "review_app/lan/desktop.py" if options.browser else "review_app/app/entry_point.py"
if options.browser:
    frontend = project_root / "build" / "browser-frontend"
    if not all((frontend / page).is_file() for page in ("index.html", "recovery.html")):
        raise SystemExit("Build the TypeScript frontend before packaging the browser desktop preview")
    datas = [
        (str(project_root / "review_app" / "data"), "review_app/data"),
        (str(frontend), "frontend/dist"),
    ]
else:
    datas = [(str(project_root / "review_app"), "review_app")]

a = Analysis(
    [str(project_root / entry_point)],
    pathex=[str(project_root)],
    binaries=[],
    datas=datas,
    hiddenimports=[
        "pygments.lexers",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["nicegui"] if options.browser else [],
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data)

exe = EXE(
    pyz,
    a.scripts,
    exclude_binaries=True,
    name=name,
    debug=True,
    strip=False,
    upx=False,
    console=True,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name=name,
)
