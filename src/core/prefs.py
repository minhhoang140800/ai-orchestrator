# Maestro — core/prefs.py: Người dùng chọn model / AI làm việc ngay trong tin nhắn (v15.3) — app tự đọc bằng mã, không cần luật cho AI.
#   "hạ model", "dùng Sonnet", "nâng model GPT", "GPT model cao nhất", "để Claude tự làm", "giao GPT phần UI"...
#   Mặc định chỉ áp dụng cho lượt ngay sau tin nhắn; có "từ giờ / cả task / từ đây về sau" thì giữ cho cả task tới khi đổi lại.
#   "model mặc định" -> bỏ hết lựa chọn. Câu hỏi ("có nên dùng Sonnet không?") hay so sánh không bị bắt.
# Mọi module dùng chung 1 không gian tên (dev: app.py nạp lần lượt; build: ghép thành 1 file),
# nên KHÔNG import chéo giữa các module. Thứ tự nạp: PARTS trong assemble.py.

CLAUDE_LADDER = ["haiku", "sonnet", "opus"]
GPT_WORDS = r"(?:gpt|chatgpt|chat gpt|codex)"
_UP = r"(?:nâng|tăng|lên)"
_DOWN = r"(?:hạ|giảm|xuống)"
PREF_SCOPE_RE = re.compile(r"từ (?:giờ|nay|bây giờ|đây)|về sau|trở đi|cả task|cho (?:cả |toàn bộ )?task|các (?:tin|lượt) sau|"
                           r"luôn từ|mọi (?:tin|lượt)", re.I)
PREF_RESET_RE = re.compile(r"(?:về|quay (?:lại|về)|dùng|trả về) (?:lại )?(?:model |chế độ )?mặc định|bỏ (?:chọn|yêu cầu) (?:model|ai)|"
                           r"reset model|^\s*(?:dùng\s+)?model mặc định", re.I)
PREF_SKIP_RE = re.compile(r"\?\s*$|có nên|nên (?:dùng|chọn)|so sánh|khác (?:gì|nhau)|là gì|tại sao|vì sao|hay hơn|tốt hơn không", re.I)


def _sentences(text):
    return [s.strip() for s in re.split(r"(?<=[.!?\n;])\s*|\s+-\s+", text or "") if s.strip()]


def parse_prefs(text):
    """Tin nhắn -> {"claude": "up"|"down"|<model>, "claude_eff": "up"|"down", "gpt": "up"|"down"|"top"|"low",
    "who": "claude"|"gpt", "gpt_part": "<việc>", "scope": "turn"|"task", "reset": True}. Không có yêu cầu -> {}."""
    p = {}
    for s in _sentences(text):
        if PREF_SKIP_RE.search(s):
            continue                                    # đang hỏi / so sánh, không phải lệnh
        low = s.lower()
        if PREF_RESET_RE.search(low):
            p["reset"] = True
        gpt = re.search(GPT_WORDS, low)
        # model GPT: "nâng/hạ model GPT", "GPT model cao (nhất)/thấp (hơn)", "GPT mạnh nhất"
        if gpt:
            if re.search(rf"{_UP}\s+(?:model|mức|bậc)?\s*(?:của\s+)?{GPT_WORDS}|{GPT_WORDS}[^.\n]{{0,25}}?(?:model\s+)?(?:cao|mạnh)\s+(?:hơn|lên)", low):
                p["gpt"] = "up"
            if re.search(rf"{GPT_WORDS}[^.\n]{{0,25}}?(?:model\s+)?(?:cao|mạnh)\s+nhất|model\s+(?:cao|mạnh)\s+nhất\s+(?:của|cho)\s+{GPT_WORDS}", low):
                p["gpt"] = "top"
            if re.search(rf"{_DOWN}\s+(?:model|mức|bậc)?\s*(?:của\s+)?{GPT_WORDS}|{GPT_WORDS}[^.\n]{{0,25}}?(?:model\s+)?(?:thấp|yếu|rẻ|nhẹ)\s+(?:hơn|đi)", low):
                p["gpt"] = "down"
            if re.search(rf"{GPT_WORDS}[^.\n]{{0,25}}?(?:model\s+)?(?:thấp|yếu|rẻ|nhẹ)\s+nhất", low):
                p["gpt"] = "low"
            m = re.search(rf"(?:giao|để|cho|nhờ)\s+{GPT_WORDS}\s+(?:làm\s+|xử lý\s+|viết\s+|code\s+)?(?:phần|việc|mục|đoạn)\s+(.{{3,80}}?)\s*$", s, re.I) \
                or re.search(rf"(?:phần|việc|mục)\s+(.{{3,60}}?)\s+(?:thì\s+)?(?:giao|để|cho)\s+{GPT_WORDS}", s, re.I)
            if m:
                p["who"], p["gpt_part"] = "gpt", m.group(1).strip(" .,:")
            elif re.search(rf"(?:để|cho|giao|dùng|nhờ)\s+{GPT_WORDS}\s+(?:làm|xử lý|code|viết|thực hiện)|{GPT_WORDS}\s+làm\s+(?:đi|nhé|giúp|hết|việc này)", low):
                p["who"] = "gpt"
        # Claude
        m = re.search(r"(?:dùng|chuyển sang|đổi sang|chạy bằng|xài|sang)\s+(?:claude\s+)?(opus|sonnet|haiku)\b", low)
        if m:
            p["claude"] = m.group(1)
        if not gpt and re.search(rf"{_UP}\s+(?:model|đời model)", low):
            p["claude"] = "up"
        if not gpt and re.search(rf"{_DOWN}\s+(?:model|đời model)", low):
            p["claude"] = "down"
        if re.search(r"(?:suy nghĩ|nghĩ)\s+(?:kỹ|sâu|cao)\s*(?:hơn|nhất)?|(?:nâng|tăng)\s+mức suy nghĩ", low) and not gpt:
            p["claude_eff"] = "up"
        if re.search(r"(?:suy nghĩ|nghĩ)\s+(?:nhanh|ít|thấp)\s*(?:hơn|thôi)?|(?:hạ|giảm)\s+mức suy nghĩ", low) and not gpt:
            p["claude_eff"] = "down"
        if re.search(rf"(?:để|cho|dùng)\s+claude\s+(?:tự\s+)?(?:làm|xử lý)|claude\s+tự\s+làm|không\s+(?:giao|dùng|cần)\s+{GPT_WORDS}", low):
            p["who"] = "claude"
            p.pop("gpt_part", None)
    if p and PREF_SCOPE_RE.search(text or ""):
        p["scope"] = "task"
    elif p:
        p["scope"] = "turn"
    return p


def turn_prefs(t, text):
    """Yêu cầu có hiệu lực cho lượt này = lựa chọn giữ cho cả task + yêu cầu trong tin nhắn này (tin nhắn ưu tiên).
    Yêu cầu có "từ giờ/cả task" -> lưu vào task. "model mặc định" -> xoá hết."""
    new = parse_prefs(text)
    keep = dict(t.get("prefs") or {})
    if new.pop("reset", None):
        keep = {}
        t.pop("prefs", None)
    scope = new.pop("scope", "turn")
    if new and scope == "task":
        keep.update(new)
        t["prefs"] = keep
    return {**keep, **new}


def _step(ladder, cur, d):
    i = ladder.index(cur) if cur in ladder else len(ladder) - 1
    return ladder[max(0, min(len(ladder) - 1, i + d))]


def apply_claude_pref(pr, model, eff):
    """Model + mức suy nghĩ Claude theo yêu cầu. Nâng khi đã ở Opus -> tăng mức suy nghĩ; hạ ở Haiku -> giữ."""
    c = pr.get("claude")
    if c in CLAUDE_LADDER:
        model = c
    elif c == "up":
        if model == CLAUDE_LADDER[-1]:
            eff = _step(EFFORTS, eff, 1)
        model = _step(CLAUDE_LADDER, model, 1)
    elif c == "down":
        model = _step(CLAUDE_LADDER, model, -1)
    if pr.get("claude_eff") in ("up", "down"):
        eff = _step(EFFORTS, eff, 1 if pr["claude_eff"] == "up" else -1)
    return model, eff


def gpt_pick(mods, eff, pick):
    """Model + mức suy nghĩ ChatGPT theo yêu cầu (AIO_GPT_PICK): danh sách model xếp mạnh -> nhẹ."""
    mods = list(mods)
    if pick == "top":
        mods = [CODEX_TOP] + [x for x in mods if x != CODEX_TOP] if mods else mods   # [] = ChatGPT làm quản lý: model của tài khoản
        eff = "xhigh"
    elif pick == "up":
        eff = _step(EFFORTS, eff, 1)
    elif pick in ("down", "low"):
        if len(mods) > 1:
            mods = mods[1:] if pick == "down" else mods[-1:]
        eff = _step(EFFORTS, eff, -1) if pick == "down" else "low"
    return mods, eff


PREF_NAMES = {"haiku": "Haiku", "sonnet": "Sonnet", "opus": "Opus"}
EFF_NAMES = {"low": "thấp", "medium": "vừa", "high": "cao", "xhigh": "cao nhất"}
GPT_NAMES = {"up": "cao hơn", "top": "cao nhất", "down": "thấp hơn", "low": "thấp nhất"}


def prefs_label(pr, model, eff, scope_task):
    """Dòng hiện trong thẻ Activity, vd "Theo yêu cầu: Claude Sonnet · suy nghĩ vừa · ChatGPT cao hơn · giao ChatGPT: phần UI"."""
    if not pr:
        return ""
    parts = []
    if pr.get("claude") or pr.get("claude_eff"):
        parts.append(f"Claude {PREF_NAMES.get(model, model)} · suy nghĩ {EFF_NAMES.get(eff, eff)}")
    if pr.get("gpt"):
        parts.append("ChatGPT " + GPT_NAMES[pr["gpt"]])
    if pr.get("who") == "claude":
        parts.append("Claude tự làm, không giao ChatGPT")
    elif pr.get("who") == "gpt":
        parts.append("giao ChatGPT" + (f": {pr['gpt_part']}" if pr.get("gpt_part") else " phần làm chính"))
    return ("Theo yêu cầu" + (" (cả task)" if scope_task else "") + ": " + " · ".join(parts)) if parts else ""


# ---- Cân đối việc giữa Claude và ChatGPT theo hạn mức (app tự tính mỗi lượt) ----
GPT_SPARE = (50, 30)          # ChatGPT còn >= 50% khung 5 giờ và >= 30% khung tuần -> coi là dư, nhắc Claude giao trước
GPT_LOW = 15                  # còn <= 15% (5 giờ hoặc tuần) -> sắp hết, Claude tự làm
OWE_MIN_SECS = 600            # lượt dài hơn 10 phút mà ChatGPT dư nhưng không giao việc nào -> lượt sau bắt buộc giao


def gpt_room():
    """Hạn mức ChatGPT hiện biết: ('spare'|'low'|'', 5 giờ còn %, tuần còn %). Số liệu cũ (> 3 giờ) -> '' (không dựa vào)."""
    u = (rjson(USAGE_F, {}) or {}).get("codex") or {}
    if not u.get("known") or time.time() - float(u.get("at") or 0) > USAGE_STALE:
        return "", None, None
    fh, wk = (u.get("five_hour") or {}).get("left"), (u.get("week") or {}).get("left")
    if fh is None or wk is None:
        return "", fh, wk
    if fh <= GPT_LOW or wk <= GPT_LOW:
        return "low", fh, wk
    return ("spare" if fh >= GPT_SPARE[0] and wk >= GPT_SPARE[1] else ""), fh, wk


def balance_md(t):
    """1-2 dòng cân đối: ChatGPT dư -> giao trước việc khối lượng; sắp hết -> tự làm; kèm số phút Claude đã chạy (app tự đếm)."""
    if (t.get("pm") or "claude") != "claude" or (t.get("_prefs") or {}).get("who"):
        return ""
    room, fh, wk = gpt_room()
    try:
        c = usage_counts()
        mins = f"Claude đã chạy {c['today']['claude']['mins']} phút hôm nay, {c['week']['claude']['mins']} phút 7 ngày (app tự đếm)."
    except Exception:
        mins = ""
    out = ""
    if t.pop("_owe_gpt", None) and room != "low":
        out += "- BẮT BUỘC lượt này giao ít nhất 1 việc khối lượng cho codex nếu có (lượt trước tự làm hết dù ChatGPT còn dư).\n"
    if room == "spare":
        out += (f"- ChatGPT đang dư (5 giờ còn {round(fh)}%, tuần còn {round(wk)}%): giao codex trước việc khối lượng (test, build/đọc log, "
                "sửa lặp nhiều file, soát diff, ảnh, research web nhiều chủ đề); việc nhỏ, tra cứu ít câu hỏi tự làm (nhanh hơn, đỡ hạn mức); "
                "bạn giữ thiết kế, quyết định, lỗi khó. " + mins + "\n")
    elif room == "low":
        out += f"- ChatGPT sắp hết (5 giờ còn {round(fh)}%, tuần còn {round(wk)}%): chỉ giao việc thật cần, còn lại tự làm. {mins}\n"
    elif mins:
        out += "- " + mins + "\n"
    return out


def prefs_md(t, on):
    """Yêu cầu của người dùng về AI làm việc trong lượt này (app đọc từ tin nhắn) -> mục bắt buộc gửi kèm cho Claude."""
    pr = t.get("_prefs") or {}
    if (t.get("pm") or "claude") != "claude" or not pr.get("who"):
        return ""
    if pr["who"] == "claude":
        return "## Yêu cầu của người dùng (app ghi nhận)\n- Lượt này bạn tự làm, không giao worker (app đã chặn lệnh worker).\n"
    if "codex" not in on:
        return ("## Yêu cầu của người dùng (app ghi nhận)\n- Người dùng muốn giao ChatGPT nhưng ChatGPT đang không dùng được "
                "(chưa đăng nhập / hết lượt / bị ngắt): báo rõ cho người dùng rồi tự làm.\n")
    part = pr.get("gpt_part")
    return ("## Yêu cầu của người dùng (app ghi nhận)\n- BẮT BUỘC giao codex " + (f"phần: {part}." if part else
            "phần làm chính (viết code / file / ảnh).") + " Bạn chia việc, viết đề bài, kiểm tra kết quả; app sẽ kiểm tra có giao hay không.\n")


def turn_check(t, w):
    """Hết lượt: đếm việc đã giao ChatGPT; người dùng yêu cầu giao mà không giao -> báo trong thẻ Activity + lượt sau bắt buộc;
    lượt dài, ChatGPT dư mà không giao việc nào -> lượt sau bắt buộc giao ít nhất 1 việc."""
    if w is None or (t.get("pm") or "claude") != "claude":
        return
    pr = t.get("_prefs") or {}
    try:
        n = sum(1 for s in subtasks(t) if s.get("worker") == "codex" and s.get("ts", 0) >= (w.get("started_ts") or 0) - 1)
    except Exception:
        n = 0
    w["gpt_n"] = n
    if pr.get("who") == "gpt" and not n:
        w["warn"] = "Chưa giao ChatGPT như yêu cầu" + (f" ({pr['gpt_part']})" if pr.get("gpt_part") else "") + " — nhắn \"giao GPT làm\" để làm lại"
    elif not pr.get("who") and not n and (w.get("ended_ts") or time.time()) - (w.get("started_ts") or 0) > OWE_MIN_SECS \
            and gpt_room()[0] == "spare" and "codex" in workers_on(t):
        t["_owe_gpt"] = True
