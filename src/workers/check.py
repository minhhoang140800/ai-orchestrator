# Maestro — workers/check.py: Lệnh con `check` (Claude gọi): kiểm tra file bằng code.
# Mọi module dùng chung 1 không gian tên (dev: app.py nạp lần lượt; build: ghép thành 1 file),
# nên KHÔNG import chéo giữa các module. Thứ tự nạp: PARTS trong assemble.py.

def cmd_check(argv):
    import argparse
    checks = []

    def add(name, ok, detail=""):
        checks.append({"check": name, "pass": bool(ok), "detail": str(detail)})

    ap = argparse.ArgumentParser(prog="check")
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("files"); p.add_argument("--dir", required=True); p.add_argument("--glob", default="*"); p.add_argument("--count", type=int)
    p = sp.add_parser("png"); p.add_argument("--dir", required=True); p.add_argument("--count", type=int); p.add_argument("--alpha", action="store_true"); p.add_argument("--size")
    p = sp.add_parser("page", help="kiểm trang web ở 5 cỡ màn hình: ảnh + chữ tràn/cắt, nút nhỏ, lỗi console")
    p.add_argument("url"); p.add_argument("--out", default=""); p.add_argument("--wait", type=int, default=1500)
    p.add_argument("--steps", default="", help='JSON, vd [{"click":"#btnSet"},{"wait":500}]'); p.add_argument("--only", default="")
    a = ap.parse_args(argv)
    if a.cmd == "page":                   # in kết quả gọn: đủ để biết chỗ lỗi, xem thêm contact.png
        r = check_page(a.url, a.out or f"work/page_{time.strftime('%H%M%S')}", a.wait,
                       json.loads(a.steps) if a.steps else None, [x for x in a.only.split(",") if x] or None)
        brief = {k: r.get(k) for k in ("pass", "error", "contact") if r.get(k) not in (None, "")}
        brief["viewports"] = [{k: v[k] for k in ("name", "size", "overflowX", "clipped", "small", "errors") if v.get(k) or k in ("name", "size")}
                              for v in r.get("viewports", [])]
        print(json.dumps(brief, ensure_ascii=False, indent=1))
        sys.exit(0 if r.get("pass") else 1)
    try:
        if a.cmd == "files":
            fs = sorted(f for f in Path(a.dir).glob(a.glob) if f.is_file())
            add(f"số file {a.glob}", a.count is None or len(fs) == a.count, f"{len(fs)} (cần {a.count})")
            for f in fs:
                add(f"{f.name} không rỗng", f.stat().st_size > 0, f"{f.stat().st_size} bytes")
        elif a.cmd == "png":
            from PIL import Image
            fs = sorted(Path(a.dir).glob("*.png"))
            add("số file PNG", a.count is None or len(fs) == a.count, f"{len(fs)} (cần {a.count})")
            for f in fs:
                try:
                    im = Image.open(f)
                    im.load()
                    add(f"{f.name} PNG hợp lệ", im.format == "PNG", f"{im.size[0]}x{im.size[1]} {im.mode}")
                    if a.size:
                        add(f"{f.name} kích thước", f"{im.size[0]}x{im.size[1]}" == a.size.lower(), f"{im.size[0]}x{im.size[1]}")
                    if a.alpha:
                        if im.mode not in ("RGBA", "LA"):
                            add(f"{f.name} nền trong suốt", False, f"mode {im.mode}, không có alpha")
                        else:
                            lo, hi = im.getchannel("A").getextrema()
                            add(f"{f.name} nền trong suốt", lo == 0 and hi > 0, f"alpha {lo}..{hi}")
                except Exception as e:
                    add(f"{f.name} đọc được", False, e)
    except ImportError as e:
        add("thư viện", False, f"{e} — chạy lại file cài đặt")
    except Exception as e:
        add("lỗi", False, e)
    ok = bool(checks) and all(c["pass"] for c in checks)
    print(json.dumps({"pass": ok, "checks": checks}, ensure_ascii=False, indent=1))
    sys.exit(0 if ok else 1)


# ---- check page: kiểm giao diện web ở nhiều cỡ màn hình (v15.4) ----
# Dùng Edge/Chrome có sẵn trên máy (chế độ ngầm, điều khiển qua DevTools), không cần cài thêm. Mỗi cỡ màn hình: chụp ảnh,
# đo chữ tràn ngang, chữ bị cắt, nút/ô bấm quá nhỏ (màn hình cảm ứng), lỗi console/JS. Ghép 1 ảnh tổng (contact.png).
PAGE_VIEWPORTS = [("phone", 390, 844, 3, True), ("phone-small", 360, 640, 2, True), ("tablet", 820, 1180, 2, True),
                  ("desktop", 1280, 800, 1, False), ("desktop-hd", 1920, 1080, 1, False)]
PAGE_TAP_MIN = 32            # nút/ô bấm nhỏ hơn 32 px trên màn hình cảm ứng -> khó bấm
PAGE_CHECK_JS = r"""(() => {
  const W = innerWidth, clipped = [], small = [];
  const name = (e) => (e.tagName.toLowerCase() + (e.id ? "#" + e.id : "") + (typeof e.className === "string" && e.className.trim()
    ? "." + e.className.trim().split(/\s+/).slice(0, 2).join(".") : "")).slice(0, 70);
  const vis = (e) => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== "hidden" && s.display !== "none" && +s.opacity > 0.05; };
  for (const e of document.querySelectorAll("body *")) {
    if (e.children.length || !vis(e)) continue;
    const s = getComputedStyle(e), txt = (e.innerText || "").trim();
    if (txt && (e.scrollWidth > e.clientWidth + 1 || e.scrollHeight > e.clientHeight + 2) && /hidden|clip/.test(s.overflow + s.overflowX + s.overflowY))
      clipped.push(name(e) + ": " + txt.slice(0, 40));
  }
  if (W <= 820) for (const e of document.querySelectorAll("a[href],button,input:not([type=hidden]),select,textarea,[role=button],[onclick]")) {
    if (!vis(e)) continue; const r = e.getBoundingClientRect();
    if (r.width < TAPMIN || r.height < TAPMIN) small.push(name(e) + " " + Math.round(r.width) + "x" + Math.round(r.height));
  }
  return { overflowX: Math.max(0, document.documentElement.scrollWidth - W), clipped: clipped.slice(0, 12), clippedN: clipped.length,
           small: small.slice(0, 12), smallN: small.length, title: document.title };
})()""".replace("TAPMIN", str(PAGE_TAP_MIN))


def find_browser():
    """Edge / Chrome / Chromium có sẵn trên máy (để chụp và kiểm trang web)."""
    for n in ("msedge", "chrome", "google-chrome", "chromium", "chromium-browser"):
        p = shutil.which(n)
        if p:
            return p
    cands = []
    if IS_WIN:
        for base in (os.environ.get("ProgramFiles(x86)", ""), os.environ.get("ProgramFiles", ""), os.environ.get("LOCALAPPDATA", "")):
            cands += [Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe", Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe"]
    elif IS_MAC:
        cands += [Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"), Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge")]
    return next((str(c) for c in cands if c.is_file()), "")


class CdpWS:
    """WebSocket tối giản (chỉ thư viện chuẩn) để nói chuyện với DevTools của trình duyệt trên máy."""
    def __init__(self, url, timeout=30):
        import socket
        u = urlparse(url)
        self.s = socket.create_connection((u.hostname, u.port), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        self.s.sendall((f"GET {u.path} HTTP/1.1\r\nHost: {u.hostname}:{u.port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                        f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            c = self.s.recv(4096)
            if not c:
                raise ConnectionError("DevTools đóng kết nối")
            buf += c
        if b" 101 " not in buf.split(b"\r\n", 1)[0]:
            raise ConnectionError("DevTools không nhận WebSocket")
        self.buf, self.n, self.events = buf.split(b"\r\n\r\n", 1)[1], 0, []

    def _read(self, n):
        while len(self.buf) < n:
            c = self.s.recv(1 << 20)
            if not c:
                raise ConnectionError("DevTools đóng kết nối")
            self.buf += c
        d, self.buf = self.buf[:n], self.buf[n:]
        return d

    def _send(self, obj):
        data = json.dumps(obj).encode()
        n, mask = len(data), os.urandom(4)
        ln = bytes([0x80 | n]) if n < 126 else (bytes([0x80 | 126]) + n.to_bytes(2, "big") if n < 65536
                                                 else bytes([0x80 | 127]) + n.to_bytes(8, "big"))
        self.s.sendall(bytes([0x81]) + ln + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def _recv(self):
        msg = b""
        while True:
            b1, b2 = self._read(2)
            n = b2 & 0x7F
            if n == 126:
                n = int.from_bytes(self._read(2), "big")
            elif n == 127:
                n = int.from_bytes(self._read(8), "big")
            if b2 & 0x80:
                self._read(4)
            data, op = self._read(n), b1 & 0x0F
            if op == 8:
                raise ConnectionError("DevTools đóng kết nối")
            if op in (9, 10):
                continue
            msg += data
            if b1 & 0x80:
                return json.loads(msg.decode("utf-8", "replace"))

    def call(self, method, params=None, timeout=30):
        self.n += 1
        mid = self.n
        self._send({"id": mid, "method": method, "params": params or {}})
        t0 = time.time()
        while time.time() - t0 < timeout:
            m = self._recv()
            if m.get("id") == mid:
                if m.get("error"):
                    raise RuntimeError(f"{method}: {m['error'].get('message')}")
                return m.get("result") or {}
            if m.get("method"):
                self.events.append(m)
        raise TimeoutError(method)

    def wait_event(self, name, timeout):
        t0 = time.time()
        try:
            while time.time() - t0 < timeout:
                if any(e.get("method") == name for e in self.events):
                    return True
                self.s.settimeout(max(0.5, timeout - (time.time() - t0)))
                m = self._recv()
                if m.get("method"):
                    self.events.append(m)
        except Exception:
            return any(e.get("method") == name for e in self.events)
        finally:
            self.s.settimeout(30)
        return False


def page_errors(events):
    """Lỗi console / lỗi JS từ sự kiện DevTools."""
    out = []
    for e in events:
        p, m = e.get("params") or {}, e.get("method")
        if m == "Runtime.exceptionThrown":
            d = p.get("exceptionDetails") or {}
            out.append(((d.get("exception") or {}).get("description") or d.get("text") or "Lỗi JS").split("\n")[0][:200])
        elif m == "Runtime.consoleAPICalled" and p.get("type") == "error":
            out.append(" ".join(str(a.get("value") or a.get("description") or "") for a in p.get("args") or [])[:200])
        elif m == "Log.entryAdded" and (p.get("entry") or {}).get("level") == "error":
            out.append(((p.get("entry") or {}).get("text") or "")[:200])
    return [x for x in dict.fromkeys(out) if x]


def check_page(url, out, wait_ms=1500, steps=None, only=None):
    """Mở trang ở từng cỡ màn hình -> ảnh + số liệu lỗi; trả dict kết quả (pass = không có lỗi nào)."""
    import socket
    import tempfile
    import urllib.request
    exe = find_browser()
    if not exe:
        return {"pass": False, "error": "Không thấy Edge/Chrome trên máy", "viewports": []}
    if not re.match(r"^[a-z][a-z0-9+.-]*:", url, re.I) or re.match(r"^[a-z]:[\\/]", url, re.I):
        url = Path(url).resolve().as_uri()
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    with socket.socket() as so:
        so.bind(("127.0.0.1", 0))
        port = so.getsockname()[1]
    prof = tempfile.mkdtemp(prefix="maestro-page-")
    proc = subprocess.Popen([exe, "--headless=new", "--disable-gpu", "--mute-audio", "--no-first-run", "--no-default-browser-check",
                             f"--remote-debugging-port={port}", f"--user-data-dir={prof}", "about:blank"],
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
    res = {"url": url, "viewports": []}
    try:
        ws_url = ""
        for _ in range(80):
            try:
                pages = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/json", timeout=2).read())
                ws_url = next((p["webSocketDebuggerUrl"] for p in pages if p.get("type") == "page"), "")
                if ws_url:
                    break
            except Exception:
                pass
            time.sleep(0.25)
        if not ws_url:
            raise RuntimeError("Trình duyệt không mở được DevTools")
        ws = CdpWS(ws_url)
        for m in ("Page.enable", "Runtime.enable", "Log.enable"):
            ws.call(m)
        for name, w, h, dpr, touch in PAGE_VIEWPORTS:
            if only and name not in only:
                continue
            ws.call("Emulation.setDeviceMetricsOverride", {"width": w, "height": h, "deviceScaleFactor": dpr, "mobile": touch})
            ws.call("Emulation.setTouchEmulationEnabled", {"enabled": touch})
            ws.events.clear()
            ws.call("Page.navigate", {"url": url})
            loaded = ws.wait_event("Page.loadEventFired", 20)
            time.sleep(wait_ms / 1000)
            for st in steps or []:
                if st.get("click"):
                    ws.call("Runtime.evaluate", {"expression": "(document.querySelector(%s) || {click() {}}).click()" % json.dumps(st["click"])})
                if st.get("eval"):
                    ws.call("Runtime.evaluate", {"expression": st["eval"]})
                time.sleep((st.get("wait") or 400) / 1000)
            js = PAGE_CHECK_JS.replace("const W = innerWidth", f"const W = {w}")   # bề rộng thật của màn hình (trang tràn thì innerWidth nở theo)
            r = (ws.call("Runtime.evaluate", {"expression": js, "returnByValue": True}).get("result") or {}).get("value") or {}
            shot = out / f"{name}_{w}x{h}.png"
            shot.write_bytes(base64.b64decode(ws.call("Page.captureScreenshot", {"format": "png"}, timeout=60)["data"]))
            res["viewports"].append({"name": name, "size": f"{w}x{h}", "loaded": loaded, "overflowX": r.get("overflowX", 0),
                                     "clipped": r.get("clipped", []), "clippedN": r.get("clippedN", 0), "small": r.get("small", []),
                                     "smallN": r.get("smallN", 0), "errors": page_errors(ws.events), "shot": str(shot)})
        try:
            ws.call("Browser.close", timeout=5)
        except Exception:
            pass
    except Exception as e:
        res["error"] = f"{type(e).__name__}: {e}"[:300]
    finally:
        try:
            kill_tree(proc)
        except Exception:
            proc.kill()
        shutil.rmtree(prof, ignore_errors=True)
    res["contact"] = page_contact(res["viewports"], out / "contact.png")
    res["pass"] = not res.get("error") and bool(res["viewports"]) and not any(
        v["overflowX"] or v["clippedN"] or v["smallN"] or v["errors"] or not v["loaded"] for v in res["viewports"])
    (out / "report.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    return res


def page_contact(vps, dst):
    """Ghép ảnh các cỡ màn hình thành 1 ảnh tổng (cần Pillow; không có thì bỏ qua)."""
    try:
        from PIL import Image, ImageDraw
        ims = [(v["name"], Image.open(v["shot"]).convert("RGB")) for v in vps if Path(v["shot"]).is_file()]
        if not ims:
            return ""
        H = 560
        ths = [(n, im.resize((max(1, int(im.width * H / im.height)), H))) for n, im in ims]
        sheet = Image.new("RGB", (sum(t.width for _, t in ths) + 16 * (len(ths) + 1), H + 44), "white")
        x, d = 16, ImageDraw.Draw(sheet)
        for n, t in ths:
            sheet.paste(t, (x, 32))
            d.text((x, 10), n, fill=(60, 60, 60))
            x += t.width + 16
        sheet.save(dst)
        return str(dst)
    except Exception:
        return ""
