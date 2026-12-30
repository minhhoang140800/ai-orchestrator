# Maestro — features/skills.py: Skill gọi bằng "/" ở đầu dòng trong ô nhập (menu trong ui.html, bindTpl).
# Tin nhắn giữ nguyên chữ người dùng gõ ("/debate 5 idea..."); app chỉ gửi KÈM hướng dẫn của skill cho AI trong lượt đó,
# nên không làm dài CLAUDE.md và không ảnh hưởng lượt khác. Thêm skill = thêm 1 mục vào SKILLS + thứ tự ở skill_list.
# /btw và /compact do app tự làm (APP_CMDS, act trong core/tasks.py).
# Mọi module dùng chung 1 không gian tên (dev: app.py nạp lần lượt; build: ghép thành 1 file),
# nên KHÔNG import chéo giữa các module. Thứ tự nạp: PARTS trong assemble.py.

SKILLS = [   # (mã, tên hiện, mô tả ngắn, hướng dẫn gửi AI); {app} = lệnh app
    ("debate", "Tranh luận", "Claude và ChatGPT tự nghĩ, phản biện nhau, chấm giấu tên (2-5 phút)",
     """1. Viết đề bài chung vào tasks/D1.md từ yêu cầu + ngữ cảnh task: mục tiêu, số liệu thật (ghi nguồn, cỡ mẫu, hạn chế), thứ đã có / đã thử
   và kết quả, ràng buộc, ý kiến của người dùng, số phương án cần. KHÔNG ghi idea hay hướng bạn thiên về: hai bên phải tự nghĩ, không bị dẫn.
   Hai bên chỉ thấy file này (không thấy cuộc trò chuyện, không mở được file/ảnh): chép đủ số liệu cần thiết, tối đa 30.000 ký tự.
2. Chạy (đặt timeout của lệnh 600000 ms; lệnh hết giờ mà chưa xong thì chờ tiếp: {app} wait work/D1):
   {app} debate --task tasks/D1.md --out work/D1
   App tự chia lượt 3 vòng giữa Claude và ChatGPT. Bạn KHÔNG ra lệnh, không thêm vòng, không sửa điểm.
3. Đối chiếu số liệu mà các phương án dẫn ra với số liệu thật; sai thì ghi rõ.
4. Trả lời: hướng đi rút ra; các phương án đứng đầu, mỗi cái đủ cụ thể để làm; điểm (bên kia chấm / tự chấm); chỗ hai bên còn bất đồng;
   đề xuất nên thử cái nào trước. Nói rõ điểm là ý kiến AI. Kèm đường dẫn bản đầy đủ ("export").
   Lệnh lỗi (hết hạn mức, chưa đăng nhập): báo đúng lỗi, KHÔNG tự đóng vai bên kia."""),
    ("review", "Soát lại", "ChatGPT soi lỗi kết quả gần nhất của dự án, Claude kiểm lại từng ý",
     """Đối tượng: kết quả gần nhất của dự án (câu trả lời + file của lượt làm gần nhất trong task; task mới thì sản phẩm mới nhất của dự án này,
tra registry.json). Người dùng nêu thứ khác thì theo người dùng. Nói rõ ở câu đầu là đang soát cái gì.
1. Giao ChatGPT 1 việc (tasks/P1.md, {app} worker codex --task tasks/P1.md --out work/P1): yêu cầu gốc của người dùng, nội dung cần soi
   (chép nguyên văn hoặc đường dẫn file) và dữ kiện liên quan. Yêu cầu: tìm chỗ sai, thiếu so với yêu cầu, thiếu căn cứ, rủi ro, cách làm tốt hơn;
   mỗi ý kèm bằng chứng; không khen; không sửa file. Không nói trước ý kiến của bạn.
2. Kiểm từng ý với dữ liệu / file thật rồi mới kết luận: đúng / sai / chưa đủ căn cứ.
3. Trả lời: các lỗi đúng (nặng trước) và cách sửa; ý bạn bác bỏ và vì sao. CHƯA sửa gì trừ khi người dùng bảo sửa."""),
    ("summary", "Tóm tắt", "Chốt lại task: đã xong gì, quyết định gì, còn gì phải làm",
     """Tóm tắt cả task (đọc lại phần cần thiết, không đoán): mục tiêu; đã xong (kèm đường dẫn file); quyết định đã chốt; việc còn lại theo thứ tự;
điểm chưa kiểm chứng. Tối đa khoảng 25 dòng. Viết để người chưa xem task này đọc cũng hiểu. Không làm thêm việc mới."""),
]
APP_CMDS = [   # app tự làm, không gửi vào lượt của AI; chỉ nhận ở đầu tin nhắn
    ("btw", "Hỏi nhanh", "Hỏi riêng bên lề, task đang làm vẫn chạy và không bị ảnh hưởng"),
    ("compact", "Nén ngữ cảnh", "Rút gọn trí nhớ của đoạn chat dài để làm nhanh hơn, đỡ hạn mức"),
]
SKILL_IDS = [s[0] for s in SKILLS]
SKILL_RE = re.compile(r"(?m)^[ \t]*/(" + "|".join(SKILL_IDS) + r")(?![\w/\\.-])")
APP_CMD_RE = re.compile(r"\s*/(" + "|".join(s[0] for s in APP_CMDS) + r")(?![\w/\\.-])(.*)", re.S)


def app_cmd(text):
    """'/btw câu hỏi' -> ("btw", "câu hỏi"); không phải -> ("", "")."""
    m = APP_CMD_RE.match(text or "")
    return (m[1], m[2].strip()) if m else ("", "")


def skills_in(text):
    """Skill người dùng gọi trong tin nhắn (đầu dòng), theo thứ tự, không lặp. Đường dẫn (/data/x) hay giữa câu không tính."""
    return list(dict.fromkeys(SKILL_RE.findall(text or "")))


def skill_md(t, nxt):
    """Hướng dẫn của skill được gọi trong tin nhắn này, nối vào cuối prompt của lượt."""
    text = nxt.get("text") or ""
    if nxt.get("kind") == "start" or not t.get("session_started") and not t.get("handover"):
        text = (t.get("text") or "") + "\n" + text
    ids = skills_in(text)
    if not ids:
        return ""
    app = f'"{py_console()}" "{APP}"'
    return "\n" + "\n".join(f"\n## Skill /{s[0]} (người dùng gọi; phần sau /{s[0]} là yêu cầu cụ thể, để trống thì lấy từ ngữ cảnh task)\n"
                            + s[3].replace("{app}", app) for s in SKILLS if s[0] in ids)


def skill_list():
    """Menu "/". task: chỉ hiện trong task đang mở; solo: chỉ nhận ở đầu tin nhắn."""
    by = {s[0]: s for s in SKILLS + APP_CMDS}
    return [{"id": k, "name": by[k][1], "desc": by[k][2], "task": k in ("btw", "summary", "compact"), "solo": k in ("btw", "compact")}
            for k in ("debate", "btw", "review", "summary", "compact")]


BTW_PROMPT = """Người dùng hỏi nhanh bên lề một task. Task đó do một phiên AI khác đang giữ; câu trả lời của bạn chỉ hiện cho người dùng, không gửi vào task.
Trả lời thẳng, ngắn gọn, đúng ngôn ngữ và cách xưng hô người dùng dùng. Chỉ đọc: không sửa file, không làm tiếp task, không hứa sẽ làm.
Chỉ mở file hoặc tra web khi thông tin dưới đây không đủ. Không chắc thì nói không chắc. Chỉ dùng dấu gạch ngang ngắn (-).
Người dùng muốn giao việc thì nhắc họ gửi lại không kèm /btw.

{ctx}

Trạng thái task: {status}
{now}
=== CÂU HỎI ===
{q}"""


def btw_start(t, q, files=None):
    """/btw: gọi 1 phiên AI riêng, chỉ đọc. KHÔNG đụng trạng thái, phiên, lượt đang chạy; role "btw" nên AI của task không thấy."""
    if not q:
        return {"error": "Viết câu hỏi ngay sau /btw"}
    if any(m.get("role") == "btw" and m.get("status") == "running" for m in t.get("messages") or []):
        return {"error": "Đang trả lời câu hỏi nhanh trước, đợi xong rồi hỏi tiếp"}
    m = t["messages"][tmsg(t, "btw", "", q=q, files=files or [], status="running")]
    threading.Thread(target=btw_run, args=(t, m), daemon=True).start()
    return {"ok": True, "btw": True}


def btw_run(t, m):
    try:
        txt, err = btw_call(t, m)
    except Exception as e:
        txt, err = "", f"{type(e).__name__}: {e}"
    with _tlock:
        m.update(status="failed" if err else "done", text=err or txt)
        if t["id"] in TASKS:                    # task bị xoá trong lúc hỏi: không ghi lại
            tsave(t)


def btw_call(t, m):
    import tempfile
    pm = t.get("pm") or pick_pm() or "claude"
    who = "Claude" if pm == "claude" else "ChatGPT"
    exe, pol = find_bin(pm), policy_check(pm)
    if pol or not exe:
        return "", pol or f"Chưa cài {who}"
    ub = usage_block(pm)
    if ub:                                      # chỉ dùng trong gói, như lượt thường
        return "", f"{who} gần hết hạn mức, dùng lại lúc " + datetime.datetime.fromtimestamp(ub).strftime("%H:%M %d/%m")
    w = work(t) if t["status"] == "running" else None
    now_ = ("Các bước gần nhất của lượt đang chạy:\n" + "\n".join("- " + s for s in (w.get("steps") or [])[-15:]) + "\n") if w else ""
    q = m["q"] + (f"\n(File kèm theo trong {tdir(t) / 'input'}: {', '.join(m['files'])})" if m.get("files") else "")
    box = Path(tempfile.mkdtemp(prefix="maestro-btw-"))       # thư mục riêng: không dính CLAUDE.md (hướng dẫn làm việc) của task
    prompt = BTW_PROMPT.format(ctx=handover_text(t, box / "chat.md"), status=t["status"], now=now_, q=q)
    last = box / "last.txt"
    ro = "Read,Grep,Glob,WebSearch,WebFetch"
    if pm == "claude":
        cmd = [exe, "-p", "--output-format", "text", "--model", CLAUDE_IDS["opus"], "--tools", ro, "--allowedTools", ro,
               "--strict-mcp-config", "--no-session-persistence"]
        for d in (wdir(t), out_dir(t), tdir(t) / "input"):
            if d.is_dir():
                cmd += ["--add-dir", str(d)]
    else:
        cmd = [exe, "exec", "--skip-git-repo-check", "--ephemeral", "--sandbox", "read-only", "-C", str(box), "-o", str(last),
               "-c", 'model_reasoning_effort="low"', "-"]
    try:
        rc, so, se, to = run_limited(cmd, box, 300, env=dict(os.environ, CLAUDE_CODE_EFFORT_LEVEL="low"), inp=prompt)
        txt = (so if pm == "claude" else last.read_text("utf-8", "replace") if last.is_file() else "").strip()
    finally:
        shutil.rmtree(box, ignore_errors=True)
    if rc == 0 and txt:
        return txt, ""
    raw = (se or "")[-2000:] + "\n" + (so or "")[-2000:]
    pb = policy_hit(pm, raw)
    if pb:
        return "", pb
    if is_limit(raw):
        return "", f"{who} hết hạn mức, dùng lại lúc " + datetime.datetime.fromtimestamp(note_limit(pm, raw)["until"]).strftime("%H:%M")
    return "", f"{who} trả lời quá 5 phút" if to else "Không trả lời được: " + (raw.strip()[-300:] or f"exit {rc}")


def compact_start(t, focus=""):
    """/compact: Claude nén chính phiên của task (lệnh /compact có sẵn của Claude Code). ChatGPT không có lệnh này -> lượt sau mở phiên
    mới kèm tóm tắt do app tạo. Trạng thái task trả về như trước khi nén (back)."""
    if t["status"] not in ("done", "waiting", "failed", "cancelled"):
        return {"error": "Đợi task làm xong rồi mới nén được"}
    if not t.get("session_started"):
        return {"error": "Đoạn chat chưa có gì để nén"}
    if t.get("pm") == "codex":
        t["handover"] = handover_text(t)
        t["session_started"] = False
        t.pop("session", None)
        t["session_from"] = len(t["messages"])
        tmsg(t, "note", "Đã nén ngữ cảnh: tin nhắn tiếp theo mở phiên mới kèm bản tóm tắt đoạn chat.")
        return {"ok": True, "compact": True}
    t["compact_back"] = t["status"]
    t["status"] = "queued"
    t["next"] = {"kind": "compact", "text": focus}
    return {"ok": True, "compact": True}


def compact_end(t, ok, meta, msg):
    """Kết thúc lượt nén: báo 1 dòng, trả task về trạng thái cũ (câu hỏi đang chờ vẫn bấm được)."""
    stop = t.get("_cancel") or t.get("_pause")
    end_work(t, "cancelled" if stop else "done" if ok and meta else "failed")
    t["status"] = t.pop("compact_back", None) or "done"
    if ok and meta:
        t["session_from"] = len(t["messages"])           # đếm lại số lượt của phiên (session_stale)
        k = [round((meta.get(x) or 0) / 1000) for x in ("pre_tokens", "post_tokens")]
        tmsg(t, "note", "Đã nén ngữ cảnh" + (f": {k[0]} nghìn còn {k[1]} nghìn token" if all(k) else "") + ". Bạn làm tiếp bình thường.")
    elif stop:
        tmsg(t, "note", "Đã dừng nén, đoạn chat giữ nguyên.")
    else:
        policy_hit("claude", msg)
        if is_limit(msg):
            note_limit("claude", msg)
        tmsg(t, "note", "Chưa nén được, đoạn chat giữ nguyên. " + msg.strip()[-200:])
