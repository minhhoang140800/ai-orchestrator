# Maestro — features/system.py: Tự mở khi bật máy, thoát app.
# Mọi module dùng chung 1 không gian tên (dev: app.py nạp lần lượt; build: ghép thành 1 file),
# nên KHÔNG import chéo giữa các module. Thứ tự nạp: PARTS trong assemble.py.

MAC_AGENT = Path.home() / "Library" / "LaunchAgents" / "com.maestro.app.plist"


def autostart_on():
    if IS_MAC:
        return MAC_AGENT.exists()
    if IS_WIN:
        return bool(_win_run_get()) or _win_lnk().exists()
    return False


WIN_RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"   # chạy sớm khi đăng nhập (trước thư mục Startup vài phút trên máy chậm)


def _win_lnk():
    return Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs/Startup/Maestro.lnk"


def _win_run_get():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, WIN_RUN) as k:
            return winreg.QueryValueEx(k, "Maestro")[0]
    except OSError:
        return ""


def _win_run_set(cmd):
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, WIN_RUN) as k:
        if cmd:
            winreg.SetValueEx(k, "Maestro", 0, winreg.REG_SZ, cmd)
        else:
            try:
                winreg.DeleteValue(k, "Maestro")
            except OSError:
                pass


def autostart_migrate():
    """Bản cũ tự mở bằng lối tắt trong thư mục Startup: Windows chỉ chạy thư mục này SAU mọi mục Run (máy chậm: 2-3 phút sau khi
    đăng nhập) nên người dùng tưởng không tự mở. Chuyển sang mục Run (chạy sớm hơn), bỏ lối tắt cũ."""
    try:
        if IS_WIN and _win_lnk().exists() and not _win_run_get():
            set_autostart(True)
    except Exception as e:
        dlog(f"autostart_migrate: {e}")


def set_autostart(on):
    """Bật/tắt: tự chạy nền khi đăng nhập máy (task dở tự chạy tiếp)."""
    boot_py = HOME / "app.py"
    if IS_MAC:
        if on:
            MAC_AGENT.parent.mkdir(parents=True, exist_ok=True)
            MAC_AGENT.write_text(f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>Label</key><string>com.maestro.app</string>
<key>ProgramArguments</key><array><string>{sys.executable}</string><string>{boot_py}</string><string>--background</string></array>
<key>RunAtLoad</key><true/>
<key>EnvironmentVariables</key><dict><key>PATH</key><string>{os.environ.get("PATH", "")}</string></dict>
<key>StandardOutPath</key><string>{DATA / "launchd.log"}</string><key>StandardErrorPath</key><string>{DATA / "launchd.log"}</string>
</dict></plist>
""", encoding="utf-8")
        else:
            subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}/com.maestro.app"], stdin=subprocess.DEVNULL, capture_output=True)
            MAC_AGENT.unlink(missing_ok=True)
        return {"ok": True}
    if IS_WIN:
        if on:
            pyw = Path(sys.executable).with_name("pythonw.exe")
            _win_run_set(f'"{pyw if pyw.exists() else sys.executable}" "{boot_py}" --background')
        else:
            _win_run_set("")
        _win_lnk().unlink(missing_ok=True)       # lối tắt Startup của bản cũ (chạy muộn) -> bỏ
        return {"ok": True}
    return {"error": "Chưa hỗ trợ trên hệ điều hành này"}


def quit_app():
    """Thoát Maestro: task đang chạy giữ trạng thái để lần mở sau tự chạy tiếp."""
    if CFG.get("remote_on"):                  # thoát hẳn: tắt link điện thoại (mở lại app sẽ tự tạo link mới)
        remote_stop()
    for t in [t for t in TASKS.values() if t["status"] == "running"]:
        t["_quit"] = True
        kill_tree(PROCS.get(t["id"]))
    time.sleep(1.5)
    os._exit(0)
