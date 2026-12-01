# Maestro — providers/codex.py: ChatGPT/Codex: gói, mức dùng.
# Mọi module dùng chung 1 không gian tên (dev: app.py nạp lần lượt; build: ghép thành 1 file),
# nên KHÔNG import chéo giữa các module. Thứ tự nạp: PARTS trong assemble.py.

def codex_plan():
    """Gói ChatGPT (free, plus, pro, team...) do Codex tự ghi trong file phiên trên máy (rate_limits.plan_type). '' = không rõ.
    v15: không đọc file đăng nhập/token của Codex (auth.json) nữa."""
    try:
        return str(codex_usage().get("plan") or "").lower()
    except Exception:
        return ""


def codex_usable():
    c = CFG["ais"].get("codex", {})
    return bool(find_bin("codex")) and bool(c.get("ok"))


def codex_usage():
    """Mức dùng ChatGPT/Codex: Codex tự lưu trong file phiên trên máy (sự kiện có 'rate_limits', như lệnh /status) — không tốn lượt."""
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "sessions"
    if not home.is_dir():
        return {"known": False, "note": "Chưa có dữ liệu (chưa chạy ChatGPT lần nào)"}
    files = sorted(home.rglob("*.jsonl"), key=lambda f: f.stat().st_mtime, reverse=True)[:8]
    for f in files:
        try:
            with open(f, "rb") as fh:
                fh.seek(max(0, f.stat().st_size - 400_000))
                tail = fh.read().decode("utf-8", "replace").splitlines()
        except Exception:
            continue
        for line in reversed(tail):
            if "rate_limits" not in line:
                continue
            try:
                rl = _find_key(json.loads(line), "rate_limits")
            except Exception:
                continue
            if not isinstance(rl, dict):
                continue
            at = f.stat().st_mtime
            out = {"known": True, "at": int(at), "plan": str(rl.get("plan_type") or "")}
            for k, name in (("primary", "five_hour"), ("secondary", "week")):
                w = rl.get(k) or {}
                if isinstance(w, dict) and w.get("used_percent") is not None:
                    rs = _ts(w.get("resets_at")) or (int(at + float(w["resets_in_seconds"])) if w.get("resets_in_seconds") is not None else None)
                    out[name] = {"left": _pct_left(w.get("used_percent")), "resets_at": rs, "minutes": w.get("window_minutes")}
            cr = rl.get("credits") or {}
            if isinstance(cr, dict):
                out["credits"] = {"has": bool(cr.get("has_credits")), "unlimited": bool(cr.get("unlimited")), "balance": cr.get("balance")}
            for name in ("five_hour", "week"):      # số đã cũ mà qua giờ reset -> coi như đầy lại
                w = out.get(name)
                if w and w.get("resets_at") and w["resets_at"] < time.time():
                    w.update(left=100.0, stale=True)
            return out
    return {"known": False, "note": "Chưa có dữ liệu mức dùng (chạy ChatGPT 1 lần để có)"}


CODEX_LIVE_EVERY = 4 * 3600      # tự hỏi lại hạn mức mỗi 4 giờ (hoặc khi người dùng bấm làm mới)


def codex_usage_live(timeout=25):
    """Hạn mức ChatGPT/Codex mới nhất, hỏi qua Codex app-server chính chủ (account/rateLimits/read) — không tốn lượt,
    không đọc token (CLI tự xác thực). Lỗi / CLI cũ không hỗ trợ -> None (giữ số đọc từ file phiên)."""
    exe = find_bin("codex")
    if not exe:
        return None
    try:
        p = subprocess.Popen([exe, "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
    except Exception as e:
        dlog(f"codex_usage_live: {e}")
        return None
    got, ready = {}, threading.Event()
    inited = threading.Event()

    def reader():
        for line in p.stdout:
            try:
                j = json.loads(line)
            except Exception:
                continue
            if j.get("id") == 1:
                inited.set()
            elif j.get("id") == 2:
                got["r"] = j
                ready.set()
                return

    threading.Thread(target=reader, daemon=True).start()
    try:
        send = lambda o: (p.stdin.write(json.dumps(o) + "\n"), p.stdin.flush())
        send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"clientInfo": {"name": "maestro", "version": str(RELEASE)}}})
        if inited.wait(timeout):
            send({"jsonrpc": "2.0", "method": "initialized"})
            send({"jsonrpc": "2.0", "id": 2, "method": "account/rateLimits/read"})
            ready.wait(timeout)
    except Exception as e:
        dlog(f"codex_usage_live: {e}")
    finally:
        try:
            kill_tree(p)
        except Exception:
            p.kill()
    rl = ((got.get("r") or {}).get("result") or {}).get("rateLimits") or {}
    if not rl:
        return None
    out = {"known": True, "at": int(time.time()), "live": True, "plan": str(rl.get("planType") or "")}
    for k, name in (("primary", "five_hour"), ("secondary", "week")):
        w = rl.get(k) or {}
        if w.get("usedPercent") is not None:
            out[name] = {"left": _pct_left(w["usedPercent"]), "resets_at": _ts(w.get("resetsAt")), "minutes": w.get("windowDurationMins")}
    cr = rl.get("credits") or {}
    out["credits"] = {"has": bool(cr.get("hasCredits")), "unlimited": bool(cr.get("unlimited")), "balance": cr.get("balance")}
    if rl.get("rateLimitReachedType"):
        out["reached"] = rl["rateLimitReachedType"]
    return out
