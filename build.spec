import sys
from pathlib import Path

root = Path(SPECPATH)
datas = [(str(root / "version.txt"), ".")]

# data_dir = root / "data"
# if data_dir.exists():
#    for f in sorted(data_dir.iterdir()):
#        if f.is_file():
#            datas.append((str(f), "data"))

# Вшиваем иконку, чтобы она была доступна через sys._MEIPASS
icon_ico = root / "icon.ico"
icon_png = root / "icon.png"
exe_icon = None

if icon_ico.exists():
    datas.append((str(icon_ico), "."))
    exe_icon = str(icon_ico)
elif icon_png.exists():
    datas.append((str(icon_png), "."))
    exe_icon = str(icon_png)

a = Analysis(
    ["main.py"],
    pathex=[str(root)],
    datas=datas,
    hiddenimports=[],
    excludes=[],
)
pyz = PYZ(a.pure, a.zipped_data)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="MajesticLogAnalyzer",
    console=False,
    icon=exe_icon,
)
coll = COLLECT(
    exe, a.binaries, a.zipfiles, a.datas,
    name="MajesticLogAnalyzer",
)
