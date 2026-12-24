# Maestro — features/remote.py: Dùng trên điện thoại: Cloudflare Quick Tunnel, ntfy, class HR, mã QR.
# Mọi module dùng chung 1 không gian tên (dev: app.py nạp lần lượt; build: ghép thành 1 file),
# nên KHÔNG import chéo giữa các module. Thứ tự nạp: PARTS trong assemble.py.

# Cổng riêng chỉ nghe 127.0.0.1; cloudflared (Cloudflare Quick Tunnel, miễn phí, không cần tài khoản) mở 1 link https
# ra Internet trỏ vào cổng này. Vào được phải có mã bí mật (link/QR lần đầu -> cookie). Điện thoại chỉ cần trình duyệt.
REMOTE_PORT = int(os.environ.get("AIO_REMOTE_PORT") or 8790)
REMOTE = {"state": "off", "url": "", "msg": ""}
_rlock = threading.Lock()
_rsrv = []
CF_BASE = "https://github.com/cloudflare/cloudflared/releases/latest/download/"
# Mã QR cố định: trỏ về trang tĩnh (GitHub Pages, nhánh gh-pages) kèm #t=<kênh>&k=<mã>; app báo link hiện tại của máy
# lên kênh ntfy.sh (miễn phí, không cần tài khoản), trang đọc kênh rồi chuyển sang. Link Cloudflare đổi -> QR vẫn giữ nguyên.
MOBILE_PAGE = os.environ.get("AIO_MOBILE_PAGE") or "https://minhhoang140800.github.io/ai-orchestrator/"
NTFY = os.environ.get("AIO_NTFY") or "https://ntfy.sh/"


def cf_bin():
    return HOME / "bin" / ("cloudflared.exe" if IS_WIN else "cloudflared")


def cf_download():
    import platform
    import tarfile
    import urllib.request
    b = cf_bin()
    if b.exists() and b.stat().st_size > 1_000_000:
        return b
    b.parent.mkdir(parents=True, exist_ok=True)
    arm = platform.machine().lower() in ("arm64", "aarch64")
    name = ("cloudflared-windows-amd64.exe" if IS_WIN else
            f"cloudflared-darwin-{'arm64' if arm else 'amd64'}.tgz" if IS_MAC else
            f"cloudflared-linux-{'arm64' if arm else 'amd64'}")
    tmp = b.with_name(b.name + ".part")
    REMOTE["msg"] = "Đang tải bộ kết nối (khoảng 20-40 MB, chỉ lần đầu)…"
    req = urllib.request.Request(CF_BASE + name, headers={"User-Agent": "maestro"})
    with urllib.request.urlopen(req, timeout=120) as r, open(tmp, "wb") as f:
        shutil.copyfileobj(r, f)
    if name.endswith(".tgz"):
        with tarfile.open(tmp) as t:
            m = next(x for x in t.getmembers() if x.name.endswith("cloudflared"))
            with t.extractfile(m) as src, open(b, "wb") as dst:
                shutil.copyfileobj(src, dst)
        tmp.unlink(missing_ok=True)
    else:
        os.replace(tmp, b)
    if not IS_WIN:
        b.chmod(0o755)
    return b


def remote_key():
    if not CFG.get("remote_key"):
        CFG["remote_key"] = secrets.token_urlsafe(24)
        save_cfg()
    return CFG["remote_key"]


def remote_topic():
    if not CFG.get("remote_topic"):
        CFG["remote_topic"] = "maestro-" + secrets.token_urlsafe(18)
        save_cfg()
    return CFG["remote_topic"]


def remote_link():
    return f"{MOBILE_PAGE}#t={remote_topic()}&k={remote_key()}"


def remote_publish(msg=None):
    """Báo link hiện tại lên kênh (tin trên ntfy.sh hết hạn sau 12 giờ -> báo lại định kỳ). msg="starting": báo đang tạo link
    mới -> trang chuyển tiếp chờ link mới thay vì đưa máy khác tới link cũ đã chết (Cloudflare lỗi 1033, v16.1)."""
    import urllib.request
    body = msg or REMOTE["url"]
    if not body:
        return
    try:
        urllib.request.urlopen(urllib.request.Request(NTFY + remote_topic(), data=body.encode(),
                                                      headers={"User-Agent": "maestro", "Cache": "yes"}), timeout=20).read()
        REMOTE["pub"] = time.time()
    except Exception as e:
        dlog(f"remote_publish: {e}")


def remote_ok(cookie):
    import hmac
    k = CFG.get("remote_key") or ""
    m = re.search(r"(?:^|;\s*)aio_k=([A-Za-z0-9_\-]+)", cookie or "")
    return bool(k and m and hmac.compare_digest(m.group(1), k))


def remote_alive(url):
    """Link còn sống. Mạng có DNS lọc (vd Cisco Umbrella ở công ty) không tra được *.trycloudflare.com trên chính máy này
    -> không được coi là chết (v15.10: trước đây app tạo link mới liên tục): xét cloudflared còn chạy + đã nối Cloudflare."""
    import socket
    import urllib.error
    import urllib.request
    rd = remote_ready()                       # v16.2: hỏi thẳng cloudflared trên máy, không đi vòng qua mạng (công ty chặn)
    if rd != "gone":
        return rd == "ok"
    try:
        r = urllib.request.urlopen(urllib.request.Request(url + "/remote-ping", headers={"User-Agent": "maestro"}), timeout=8)
        return b"maestro-remote" in r.read(100)
    except urllib.error.URLError as e:
        if isinstance(getattr(e, "reason", None), socket.gaierror):
            return remote_local_ok(url)
        return False
    except Exception:
        return False


def remote_local_ok(url):
    """cloudflared của link này còn chạy và log đã báo nối được Cloudflare (không cần tra DNS trên máy này)."""
    st = rjson(DATA / "remote.json", {}) or {}
    if st.get("url") != url or int(st.get("pid") or 0) not in remote_orphans():
        return False
    logs = sorted(DATA.glob("cloudflared*.log"), key=lambda f: f.stat().st_mtime)
    txt = logs[-1].read_text(encoding="utf-8", errors="replace") if logs else ""
    return url in txt and "Registered tunnel connection" in txt


def remote_kill(pid):
    if not pid:
        return
    try:
        if IS_WIN:
            r = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], stdin=subprocess.DEVNULL, capture_output=True,
                               text=True, creationflags=NO_WINDOW)
            if "cloudflared" in (r.stdout or "").lower():
                subprocess.run(["taskkill", "/F", "/PID", str(pid)], stdin=subprocess.DEVNULL, capture_output=True, creationflags=NO_WINDOW)
        else:
            r = subprocess.run(["ps", "-p", str(pid), "-o", "command="], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10)
            if "cloudflared" in (r.stdout or ""):
                os.kill(pid, 9)
    except Exception:
        pass


def remote_orphans():
    """Mọi cloudflared do Maestro chạy (đúng file bin của app) đang còn sống, kể cả khi mất remote.json (không biết pid).
    v15.8: 1 cloudflared cũ mồ côi giữ khoá cloudflared.log -> bật lại lỗi WinError 32 mỗi phút, link điện thoại/máy khác chết từ 30/11."""
    me = str(cf_bin()).lower()
    out = []
    try:
        if IS_WIN:
            ps = ("Get-CimInstance Win32_Process -Filter \"Name='cloudflared.exe'\" | "
                  "ForEach-Object { \"$($_.ProcessId)|$($_.ExecutablePath)\" }")
            r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                               creationflags=NO_WINDOW, timeout=30)
            for ln in (r.stdout or "").splitlines():
                pid, _, path = ln.strip().partition("|")
                if pid.isdigit() and path.strip().lower() == me:
                    out.append(int(pid))
        else:
            r = subprocess.run(["pgrep", "-f", str(cf_bin())], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10)
            out = [int(x) for x in (r.stdout or "").split() if x.isdigit()]
    except Exception as e:
        dlog(f"remote_orphans: {e}")
    return out


def remote_kill_all():
    for pid in remote_orphans():
        remote_kill(pid)


METRICS = f"127.0.0.1:{REMOTE_PORT + 1}"     # cloudflared báo trạng thái ở đây (/ready): không cần ra Internet để kiểm tra


def _cf_detach(cmd):
    """Chạy cloudflared qua tiến trình trung gian: tách khỏi app -> app cập nhật/khởi động lại vẫn giữ link. Trả pid."""
    flags = (0x00000008 | 0x00000200 | 0x08000000) if IS_WIN else 0   # DETACHED | NEW_GROUP | NO_WINDOW
    p = subprocess.run([sys.executable, "-c", "import subprocess,sys,os;print(subprocess.Popen(sys.argv[2:],creationflags=int(sys.argv[1]),"
                        "stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=os.name!='nt').pid)",
                        str(flags), *cmd], stdin=subprocess.DEVNULL, capture_output=True, text=True, creationflags=NO_WINDOW, timeout=30)
    return int((p.stdout or "0").strip() or 0)


def cf_spawn_native(exe, log, wait=45):
    """Cách gốc: cloudflared tự xin link. Trả (url, pid, lý do lỗi)."""
    pid = _cf_detach([str(exe), "tunnel", "--no-autoupdate", "--metrics", METRICS, "--logfile", str(log),
                      "--url", f"http://127.0.0.1:{REMOTE_PORT}"])
    for _ in range(wait):
        time.sleep(1)
        txt = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
        m = re.search(r"https://(?!api\.)[a-z0-9-]+\.trycloudflare\.com", txt)   # bỏ địa chỉ API trong thông báo lỗi
        if m:
            return m.group(0), pid, ""
        if "failed to request quick tunnel" in txt.lower():
            return "", pid, "Cloudflare từ chối/lỗi mạng"
    return "", pid, f"quá {wait} giây"


def cf_spawn_creds(exe, log, wait=30):
    """Cách dự phòng (v16.2): Python xin link (cùng lời gọi cloudflared dùng), cloudflared chỉ chạy kết nối. Mạng công ty
    có thiết bị soi TLS làm lời xin link của cloudflared hay lỗi "tls: server did not echo the legacy session ID", Python thì qua."""
    import urllib.request
    try:
        r = urllib.request.urlopen(urllib.request.Request("https://api.trycloudflare.com/tunnel", data=b"", method="POST",
                                                          headers={"User-Agent": "cloudflared", "Content-Type": "application/json"}),
                                   timeout=30)
        res = (json.loads(r.read()) or {}).get("result") or {}
        host, tid = res["hostname"], res["id"]
        cred = DATA / "quick_tunnel.json"
        wjson(cred, {"AccountTag": res["account_tag"], "TunnelSecret": res["secret"], "TunnelID": tid})
    except Exception as e:
        return "", 0, f"Python xin link lỗi: {str(e)[:120]}"
    pid = _cf_detach([str(exe), "tunnel", "--no-autoupdate", "--metrics", METRICS, "--logfile", str(log), "run",
                      "--credentials-file", str(cred), "--url", f"http://127.0.0.1:{REMOTE_PORT}", tid])
    for _ in range(wait):
        time.sleep(1)
        if remote_ready() == "ok":
            return "https://" + host, pid, ""
    return "", pid, f"chưa nối được Cloudflare sau {wait} giây"


def remote_ready():
    """Trạng thái kết nối của cloudflared trên máy này: "ok" (đã nối Cloudflare), "down" (đang chạy, chưa/mất nối, vd máy vừa
    ngủ dậy - cloudflared tự nối lại), "gone" (không có cloudflared nào báo trạng thái)."""
    import urllib.error
    import urllib.request
    try:
        urllib.request.urlopen("http://" + METRICS + "/ready", timeout=4).read(200)
        return "ok"
    except urllib.error.HTTPError:
        return "down"
    except Exception:
        return "gone"


KEEP_AWAKE = {"on": False, "proc": None}


def keep_awake(on):
    """Đang bật dùng trên máy khác/điện thoại: giữ máy không ngủ (màn hình vẫn tắt/screen saver bình thường) - máy ngủ thì
    kết nối mất, máy khác không vào được. Tắt -> trả lại chế độ ngủ như cũ. Windows: gọi từ luồng sống lâu (remote_watch)."""
    if on == KEEP_AWAKE["on"]:
        return
    KEEP_AWAKE["on"] = on
    try:
        if IS_WIN:
            import ctypes
            ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
            ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if on else 0))
        elif IS_MAC:
            if on and not KEEP_AWAKE["proc"]:
                KEEP_AWAKE["proc"] = subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])
            elif not on and KEEP_AWAKE["proc"]:
                KEEP_AWAKE["proc"].terminate()
                KEEP_AWAKE["proc"] = None
    except Exception as e:
        dlog(f"keep_awake: {e}")


def remote_server():
    """Cổng cho điện thoại (127.0.0.1:REMOTE_PORT, chỉ cloudflared trên máy này nối vào)."""
    if _rsrv:
        return True
    for _ in range(20):                      # vừa tự cập nhật: chờ bản cũ nhả cổng
        try:
            s = ThreadingHTTPServer(("127.0.0.1", REMOTE_PORT), HR)
            break
        except OSError:
            time.sleep(0.5)
    else:
        return False
    _rsrv.append(s)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return True


def remote_start():
    with _rlock:
        try:
            REMOTE.update(state="starting", msg="Đang bật…")
            if not remote_server():
                raise RuntimeError(f"Cổng {REMOTE_PORT} đang bị chương trình khác dùng")
            remote_key()
            st = rjson(DATA / "remote.json", {}) or {}
            if st.get("url") and remote_alive(st["url"]):        # kết nối cũ còn chạy (vd app vừa cập nhật) -> giữ link
                REMOTE.update(state="on", url=st["url"], msg="")
                remote_publish()
                return
            remote_kill(st.get("pid"))
            remote_kill_all()                                   # cloudflared mồ côi (mất pid) vẫn giữ file log
            remote_publish("starting")                          # link cũ (nếu có) đã chết: trang chuyển tiếp chờ link mới
            exe = cf_download()
            REMOTE["msg"] = "Đang tạo link…"
            log = DATA / "cloudflared.log"
            try:
                log.unlink(missing_ok=True)
            except OSError:                                     # vẫn bị khoá: ghi log mới, không kẹt bật lại mãi
                log = DATA / f"cloudflared-{int(time.time())}.log"
            url, pid = "", 0
            for att in range(4):              # Cloudflare/mạng chập chờn: thử lại ngay, xen kẽ 2 cách xin link
                if att:
                    REMOTE["msg"] = f"Đang tạo link… (thử lại {att + 1}/4)"
                    time.sleep(3)
                    try:
                        log.unlink(missing_ok=True)
                    except OSError:
                        log = DATA / f"cloudflared-{int(time.time())}.log"
                url, pid, why = (cf_spawn_native if att % 2 == 0 else cf_spawn_creds)(exe, log)
                if url:
                    dlog(f"remote_start: có link (lần {att + 1}, {'cloudflared' if att % 2 == 0 else 'Python xin link'})")
                    break
                dlog(f"remote_start: lần {att + 1} chưa có link ({why})")
                remote_kill(pid)
            if not url:
                raise RuntimeError("Không tạo được link (kiểm tra mạng Internet rồi bật lại)")
            wjson(DATA / "remote.json", {"pid": pid, "url": url})
            REMOTE.update(state="on", url=url, msg="")
            remote_publish()
        except Exception as e:
            dlog(f"remote_start: {e}")
            REMOTE.update(state="error", url="", msg=str(e)[:200])


def remote_stop():
    with _rlock:
        st = rjson(DATA / "remote.json", {}) or {}
        remote_kill(st.get("pid"))
        remote_kill_all()
        (DATA / "remote.json").unlink(missing_ok=True)
        REMOTE.update(state="off", url="", msg="")


def remote_watch():
    """Bật sẵn khi mở app; kết nối rớt hẳn -> tự tạo lại. Mất nối tạm (máy ngủ dậy, mạng chập) thì cloudflared tự nối lại
    cùng link: chờ tới 5 phút mới tạo link mới (v16.2: trước đây 2 lần kiểm tra lỗi là tạo lại, link đổi liên tục)."""
    bad = 0.0
    while True:
        keep_awake(bool(CFG.get("remote_on")))
        if CFG.get("remote_on"):
            if REMOTE["state"] in ("off", "error"):
                bad = 0.0
                remote_start()
            elif REMOTE["state"] == "on":
                if any(remote_alive(REMOTE["url"]) for _ in range(2)):
                    bad = 0.0
                    if time.time() - REMOTE.get("pub", 0) > 3 * 3600:
                        remote_publish()
                else:
                    bad = bad or time.time()
                    if remote_ready() == "gone" or time.time() - bad > 300:
                        bad = 0.0
                        remote_start()       # remote.json giữ lại: remote_start cần pid cũ để dừng đúng tiến trình
        time.sleep(60)


class HR(H):
    """Cổng điện thoại: thay kiểm tra Host/máy-này bằng mã bí mật (cookie)."""
    def ok_host(self):
        return remote_ok(self.headers.get("Cookie", ""))

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/remote-ping":
            return self.send(200, b"maestro-remote", "text/plain")
        k = parse_qs(u.query).get("k", [""])[0]
        if k and remote_ok("aio_k=" + k):    # mở link/QR lần đầu -> nhớ mã 1 năm, bỏ mã khỏi thanh địa chỉ
            return self.send(302, b"", "text/plain", {"Location": "/", "Set-Cookie":
                             f"aio_k={k}; Path=/; Max-Age=31536000; HttpOnly; Secure; SameSite=Lax"})
        if not self.ok_host():
            return self.send(401, LOCKED_HTML, "text/html") if u.path == "/" else self.send(403, {"error": "forbidden"})
        return super().do_GET()


def remote_state():
    return {"on": bool(CFG.get("remote_on")), "state": REMOTE["state"], "msg": REMOTE["msg"], "link": remote_link()}


def set_remote(d):
    if d.get("rotate"):                       # đổi mã: mọi điện thoại đã vào phải quét lại mã mới
        CFG["remote_key"] = secrets.token_urlsafe(24)
        CFG["remote_topic"] = "maestro-" + secrets.token_urlsafe(18)
        save_cfg()
        remote_publish()
        return {"ok": True, "msg": "Đã đổi mã. Điện thoại cần quét lại mã QR mới."}
    on = bool(d.get("on"))
    CFG["remote_on"] = on
    save_cfg()
    if on:
        REMOTE.update(state="starting", msg="Đang bật…")
        threading.Thread(target=remote_start, daemon=True).start()
    else:
        remote_stop()
    return {"ok": True}


LOCKED_HTML = """<!DOCTYPE html><html lang="vi"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Maestro</title></head><body style="font:16px system-ui,sans-serif;display:grid;place-items:center;min-height:90vh;margin:0;color:#333;text-align:center;padding:24px">
<div><b style="font-size:20px">Maestro</b><p>Chưa vào được. Trên máy tính, mở Maestro → <b>Cài đặt</b> → biểu tượng điện thoại,<br>rồi quét mã QR bằng camera điện thoại.</p></div></body></html>""".encode()
