"""Phát hành bản mới: tăng số bản (+0.1), build, chép file phát hành ra gốc repo.
Dùng:  python src/release.py          (tăng 0.1)
       python src/release.py 8.0      (đặt số bản cụ thể)
       python src/release.py --urgent (bản khẩn: máy đang chạy task cũng cài ngay, task tạm dừng rồi tự chạy tiếp)
Sau đó: git add -A && git commit -m "vX.Y: ..." && git push
"""
import shutil
import subprocess
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent
ROOT = SRC.parent
t = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", str(SRC / "tests")], cwd=str(ROOT))
if t.returncode != 0:
    sys.exit("Test chưa qua -> không phát hành. Xem lỗi phía trên.")
rel_f = SRC / "RELEASE"
cur = rel_f.read_text(encoding="utf-8").strip()
args = [a for a in sys.argv[1:] if not a.startswith("--")]
urgent = "--urgent" in sys.argv
new = args[0] if args else f"{float(cur) + 0.1:.1f}"
rel_f.write_text(new + "\n", encoding="utf-8")
print(f"RELEASE {cur} -> {new}")

r = subprocess.run([sys.executable, str(SRC / "build.py")], cwd=str(SRC))
if r.returncode != 0:
    rel_f.write_text(cur + "\n", encoding="utf-8")
    sys.exit("Build lỗi (đã trả lại số bản cũ). Xem thông báo phía trên.")

dist = SRC / "dist"
for old in ROOT.glob("Maestro_v*.bat"):
    old.unlink()
for name in ("app.py", "latest.json", "Maestro_mac.zip"):        # không lưu thêm Maestro_vX.Y.bat (trùng Maestro_setup_latest.bat, +1 MB/bản)
    shutil.copy2(dist / name, ROOT / name)
if urgent:                                                          # cập nhật khẩn: updater cài ngay cả khi đang có task
    import json
    meta = json.loads((ROOT / "latest.json").read_text(encoding="utf-8"))
    meta["urgent"] = True
    (ROOT / "latest.json").write_text(json.dumps(meta), encoding="utf-8")
    print("Bản khẩn: máy đang chạy task cũng cài ngay")
shutil.copy2(dist / f"Maestro_v{new}.bat", ROOT / "Maestro_setup_latest.bat")   # Maestro_m_setup.bat tải file này từ GitHub
for name, dst in (("m_setup.bat", "Maestro_m_setup.bat"), ("m_uninstall.bat", "Maestro_m_uninstall.bat")):
    (ROOT / dst).write_bytes((SRC / name).read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
(ROOT / "Maestro_Uninstall.bat").unlink(missing_ok=True)              # thay bằng Maestro_m_uninstall.bat
shutil.copy2(dist / f"Maestro_v{new}.bat", dist / "Maestro_setup.bat")
print(f"Đã chép ra gốc repo. File gửi người dùng: src/dist/Maestro_setup.bat (bản v{new})")
