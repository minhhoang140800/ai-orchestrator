# Maestro — core/scheduler.py: Lịch chạy: sched_tick, start_run, watch (đọc stream + chống treo), file kết quả mới.
# Mọi module dùng chung 1 không gian tên (dev: app.py nạp lần lượt; build: ghép thành 1 file),
# nên KHÔNG import chéo giữa các module. Thứ tự nạp: PARTS trong assemble.py.

def gen_title(t):
    """Đặt tên task ngắn như Claude (model nhỏ, tốn rất ít hạn mức). Lỗi thì giữ tên tạm."""
    exe = find_bin("claude")
    try:
        if exe and claude_usable():          # không có Claude trả phí: giữ tên tạm (không tốn hạn mức ChatGPT)
            p = subprocess.run([exe, "-p", "Đặt tên ngắn 2-4 từ, cùng ngôn ngữ, cho yêu cầu dưới đây. Giữ nguyên tên riêng (tên dự án, "
                                "app, game, sản phẩm) nếu có và đặt nó lên đầu; bỏ từ chung chung như nâng cấp, kiểm tra, hướng, "
                                "yêu cầu, task. Chỉ trả về tên, không dấu ngoặc, không giải thích.\n\n" + t["text"][:2000],
                                "--model", "haiku"], cwd=str(tdir(t)), stdin=subprocess.DEVNULL, capture_output=True,
                               text=True, encoding="utf-8", errors="replace", timeout=40, creationflags=NO_WINDOW)
            title = (p.stdout or "").strip().splitlines()[0].strip(" \"'*#`.") if p.returncode == 0 and p.stdout.strip() else ""
            title = re.sub(r"^(?:tiêu đề|tên|title)\s*:\s*", "", title, flags=re.I).strip(" \"'*#`.")
            if 2 <= len(title) <= 60 and not t.get("renamed"):
                t["title"] = title
    except Exception:
        pass
    with _tlock:
        t["titling"] = False
        tsave(t)


TITLE_MAX = 40


def first_line_title(text):
    """Người dùng tự đặt tên: dòng đầu ngắn (<= 40 ký tự) đứng riêng một dòng (có nội dung bên dưới) -> dùng nguyên làm tên task.
    Bỏ qua dòng giống câu chào / câu dẫn (kết thúc bằng : , ? hoặc chỉ là lời chào)."""
    lines = [x.strip() for x in (text or "").strip().splitlines()]
    if len(lines) < 2 or not lines[0] or not any(lines[1:]):
        return ""
    s = re.sub(r"^[#*\s]+|[*\s]+$", "", lines[0])
    if not (2 <= len(s) <= TITLE_MAX) or s[-1] in ":,?;" or re.match(r"(?i)(chào|hi|hello|xin chào|alo)\b", s):
        return ""
    return s


ASK_END = re.compile(r"\?\s*$")


def asks_user(text):
    """Câu trả lời cuối kết thúc bằng câu hỏi cho người dùng (vd 'Bạn chọn A hay B?') -> task chờ trả lời, không coi là Xong."""
    lines = [re.sub(r"[*_`>#\s]+", " ", x).strip() for x in (text or "").strip().splitlines()]
    lines = [x for x in lines if x]
    return bool(lines) and bool(ASK_END.search(lines[-1])) and len(lines[-1]) <= 400


OPT_LINE = re.compile(r"^\s*(?:[-•*]\s*)?\**[A-F]\**\s*[-–.:)]\s+\S")


ASK_TAIL = re.compile(r"\?.*(?:muốn|chọn|duyệt|làm|không|nào|hay\b)|(?:muốn|chọn|duyệt|làm|không|nào|hay\b).*\?"
                      r"|(?:lựa\s+)?chọn\s*:?\s*$|đề xuất\s+(?:phương án\s+)?[A-F]\b", re.I)


def strip_ask(text):
    """Câu trả lời đi kèm question.md: bỏ khối lựa chọn "A - ..." (cả các dòng con thụt vào bên dưới mỗi lựa chọn và dòng
    tiêu đề "Phương án ...:" ngay trên khối) và đoạn hỏi / mời chọn ở cuối — các thứ đó đã có trong question.md (hiện thành
    nút bấm). Giữ phần kết quả."""
    src, out, i, prev_opt = (text or "").splitlines(), [], 0, False
    ind = lambda x: len(x) - len(x.lstrip())
    while i < len(src):
        x = src[i]
        if OPT_LINE.match(re.sub(r"[`_]", "", x)):
            if not prev_opt:                                   # đầu khối lựa chọn: bỏ dòng tiêu đề ngay trên (kết thúc bằng ":")
                while out and not out[-1].strip():
                    out.pop()
                if out and re.sub(r"[*_`]", "", out[-1]).strip().endswith(":"):
                    out.pop()
            base, i, prev_opt = ind(x), i + 1, True
            while i < len(src) and (not src[i].strip() or ind(src[i]) > base):   # dòng con của lựa chọn
                if not src[i].strip() and (i + 1 >= len(src) or ind(src[i + 1]) <= base):
                    break
                i += 1
            continue
        if x.strip():
            prev_opt = False
        out.append(x)
        i += 1
    while out and (not out[-1].strip() or asks_user(out[-1]) or ASK_TAIL.search(re.sub(r"[*_`>#]+", "", out[-1]))):
        out.pop()
    return "\n".join(out).strip()


FOLDER_NO = re.compile(r"^(\d{1,4}) - ")


def next_folder(parent, title):
    """Thư mục kết quả của đoạn chat: '<số thứ tự> - <tên đoạn chat>' (01, 02, ...), đánh số tiếp theo trong cùng thư mục cha."""
    root = Path(CFG["output"]) / parent
    nums = [int(m.group(1)) for x in (root.iterdir() if root.is_dir() else []) if x.is_dir() for m in [FOLDER_NO.match(x.name)] if m]
    nums += [int(m.group(1)) for x in TASKS.values() if x.get("folder") and Path(x["folder"]).parent == parent
             for m in [FOLDER_NO.match(Path(x["folder"]).name)] if m]
    n = max(nums, default=0) + 1
    while True:
        name = parent / f"{n:02d} - {safe_name(title, 70)}"
        if not (Path(CFG["output"]) / name).exists():
            return str(name)
        n += 1


SESSION_TURNS = 20               # phiên Claude đã qua 20 lượt làm ...
SESSION_IDLE = 24 * 3600         # ... hoặc nghỉ hơn 1 ngày -> tin nhắn mới mở phiên mới kèm tóm tắt (nhanh, sạch hơn)


def session_stale(t):
    works = [m for m in (t.get("messages") or [])[t.get("session_from", 0):] if m.get("role") == "work"]
    last = max((m.get("ended_ts") or m.get("started_ts") or 0 for m in works), default=0)
    return len(works) >= SESSION_TURNS or bool(last and time.time() - last > SESSION_IDLE)


def clip(s, n):
    """Cắt ở ranh giới câu/dòng gần nhất trước n ký tự (không cắt giữa chữ như "...C", "...đ")."""
    s = (s or "").strip()
    if len(s) <= n:
        return s
    cut = max(s.rfind(x, 0, n) for x in (". ", ".\n", "\n", "; ", ": "))
    if cut < n * 0.5:
        cut = s.rfind(" ", 0, n)
    return s[:cut if cut > 0 else n].rstrip(" ,;:") + " …"


def chat_dump(t, ms, f=None):
    """Ghi nguyên văn toàn bộ hội thoại cho phiên mới tra cứu (tóm tắt chỉ giữ vài tin gần nhất)."""
    try:
        f = f or wdir(t) / "tasks" / "chat_full.md"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("\n\n".join(f"### {'NGƯỜI DÙNG' if m['role'] == 'user' else 'AI'} {m.get('time', '')}\n{m.get('text') or ''}"
                                 for m in ms), encoding="utf-8")
        return True
    except Exception:
        return False


def handover_text(t, dump=None):
    """Tóm tắt task cho phiên mới (app tự tạo, không tốn lần gọi AI): yêu cầu gốc, quyết định đã chốt, trao đổi gần nhất."""
    ms = [m for m in (t.get("messages") or []) if m.get("role") in ("user", "claude") and m.get("kind") != "error"]
    dec = rjson(wdir(t) / "tasks" / "decisions.json", None) or t.get("decisions") or []
    dl = [f"- [{g.get('group', '')}] {i.get('text', '')}" for g in dec if isinstance(g, dict)
          for i in (g.get("items") or []) if isinstance(i, dict) and i.get("text")][:20]
    lines = ["## Tóm tắt task (app tạo khi mở phiên mới)", "Yêu cầu ban đầu: " + t.get("text", "")[:1200].replace("\n", " ")]
    if dl:
        lines += ["Quyết định / góp ý đã chốt:"] + dl
    lines += [f"Sản phẩm đã làm: trong OUTPUT {out_dir(t)} (và {STORE / 'registry.json'}) — xem file thật khi cần."]
    if chat_dump(t, ms, dump):                  # dump: chỗ ghi riêng (/btw), không đè file phiên chính đang đọc
        lines.append(f"Toàn bộ hội thoại cũ (nguyên văn): {'./' + dump.name if dump else './tasks/chat_full.md'} — tra (Grep) khi cần chi tiết không có ở đây.")
    lines.append("Trao đổi gần nhất (cũ -> mới):")
    last_ai = max((i for i, m in enumerate(ms) if m["role"] != "user"), default=-1)
    for i, m in enumerate(ms[-8:], len(ms) - len(ms[-8:])):
        u = m["role"] == "user"
        lines.append(("NGƯỜI DÙNG: " if u else "AI: ") + clip(m.get("text") or "", 500 if u else 3000 if i == last_ai else 900).replace("\n", " "))
    k = lines.index("Trao đổi gần nhất (cũ -> mới):") + 1   # câu trả lời AI gần nhất giữ dài hơn (thường là kế hoạch đang bàn);
    while len("\n".join(lines)) > 9000 and len(lines) > k + 2:    # quá dài thì bỏ trao đổi cũ nhất, không cắt mất tin mới nhất
        lines.pop(k)
    return "\n".join(lines)[:9000]


GUARD_PY = r'''# Maestro: chặn lệnh xoá / di chuyển file NGOÀI thư mục được phép (hook PreToolUse của Claude Code; app tự tạo mỗi lượt).
import json, os, re, sys, tempfile
ALLOW = __ALLOW__
DEL = re.compile(r"(?<![\w.-])(?:rm|rmdir|del|erase|rd|mv|move|Remove-Item|Move-Item|ri)(?![\w.-])|shutil\.(?:rmtree|move)|os\.(?:remove|unlink|rmdir)|\.unlink\(", re.I)
WIN = os.name == "nt"
try:
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass


def norm(p):
    p = p.strip().strip("\"'")
    if p.startswith("~"):
        p = os.path.expanduser(p)
    m = re.match(r"^/([a-zA-Z])(/|$)(.*)", p) if WIN else None
    if m:
        p = m.group(1) + ":/" + m.group(3)
    if WIN and re.match(r"^/tmp(/|$)", p):
        p = tempfile.gettempdir() + p[4:]
    p = os.path.normpath(p)
    try:
        p = os.path.realpath(p)               # tên rút gọn kiểu MINHHO~1, liên kết -> đường dẫn thật
    except Exception:
        pass
    return os.path.normcase(p)


def allowed(p):
    if re.match(r"^/dev/null$|^nul$", p, re.I):
        return True
    n = norm(p)
    roots = [norm(r) for r in ALLOW + [tempfile.gettempdir()]]
    return any(n == r or n.startswith(r.rstrip("\\/") + os.sep) for r in roots)


try:
    d = json.load(sys.stdin)
    cmd = str((d.get("tool_input") or {}).get("command") or "")
except Exception:
    sys.exit(0)
if not DEL.search(cmd):
    sys.exit(0)
paths = [a or b for a, b in re.findall(r'"([^"]+)"|\'([^\']+)\'', cmd)]
rest = re.sub(r'"[^"]*"|\'[^\']*\'', " ", cmd)
paths = [p for p in paths if re.match(r"^(?:[A-Za-z]:[\\/]|/|~[\\/])", p)]
paths += re.findall(r"(?<![\w:.])(?:[A-Za-z]:[\\/]|~[\\/]|/(?=[A-Za-z]))[^\s|;&<>()]*", rest)
bad = [p for p in paths if not allowed(p)]
if bad:
    sys.stderr.write("Maestro chặn: lệnh có xoá/di chuyển file và có đường dẫn ngoài thư mục được phép (" + ", ".join(bad[:3]) +
                     "). Chỉ xoá/di chuyển trong thư mục task, OUTPUT" + (" hoặc thư mục dự án" if len(ALLOW) > 5 else "") +
                     ". Cần xoá file ở nơi khác thì báo người dùng tự làm. Lệnh chỉ đọc/chép từ nơi khác: tách riêng khỏi lệnh xoá.")
    sys.exit(2)
'''


def guard_settings(t):
    """Giới hạn cứng bằng mã (thay cho câu "Cấm" trong hướng dẫn): hook chặn Claude xoá / di chuyển file ngoài thư mục task,
    OUTPUT, file người dùng gửi (và thư mục dự án của Code mode). Lỗi khi tạo hook -> chạy như cũ (không chặn nhầm)."""
    try:
        allow = [str(wdir(t)), str(out_dir(t)), str(tdir(t))] + ([t["pdir"]] if t.get("pdir") else []) + [
            py_console(), str(APP)]                      # lệnh gọi app (python + app.py) hay đi kèm trong cùng dòng lệnh
        f = wdir(t) / ".guard.py"
        f.write_text(GUARD_PY.replace("__ALLOW__", json.dumps(allow, ensure_ascii=False)), encoding="utf-8")
        cmd = f'"{Path(py_console()).as_posix()}" "{f.as_posix()}"'
        return ["--settings", json.dumps({"hooks": {"PreToolUse": [{"matcher": "Bash|PowerShell", "hooks": [
            {"type": "command", "command": cmd, "timeout": 15}]}]}}, ensure_ascii=False)]
    except Exception as e:
        dlog(f"guard {t.get('id')}: {e}")
        return []


def one_shell():
    """Windows có Git Bash: tắt công cụ PowerShell của Claude. Chỉ Bash nằm trong danh sách được phép, nên lần nào Claude chọn PowerShell
    là lệnh bị chặn (không giao được việc cho ChatGPT, không chạy được test). Tắt đi thay vì cấp thêm quyền."""
    return ["--disallowedTools", "PowerShell"] if IS_WIN and find_bin("git") else []


def start_run(t):
    nx = t.get("next") or {}
    if t.get("session_started") and nx.get("kind") == "followup" and session_stale(t):
        t["handover"] = handover_text(t)            # phiên cũ quá dài / nghỉ lâu -> phiên mới + tóm tắt
        t["session_started"] = False
        t["session_from"] = len(t.get("messages") or [])
        t.pop("session", None)
        dlog(f"session refresh {t['id']}")
    if not t.get("session_started"):
        t["pm"] = pick_pm() or "claude"         # chọn khi bắt đầu; phiên đã mở thì giữ AI quản lý cũ để nối tiếp được
    t.setdefault("pm", "claude")                # task của bản cũ: phiên Claude
    pm = t["pm"]
    exe = find_bin(pm)
    nxt = t.pop("next", None) or {"kind": "start"}
    d = tdir(t)
    pol = policy_check(pm)                   # provider policy: AI bị tắt / hãng đã báo khoá -> không gọi
    if not exe or not CFG.get("output") or pol:
        t["status"] = "failed"
        tmsg(t, "claude", pol or (("Chưa cài Claude Code" if pm == "claude" else "Chưa cài ChatGPT (Codex)") if not exe
             else "Chưa chọn thư mục kết quả (Cài đặt → Set up)"), kind="error")
        return tsave(t)
    if not t.get("folder"):                   # [<dự án>/]<số thứ tự> - <tên đoạn chat>; mỗi lần xuất: thư mục con <nhóm>, <nhóm>_2...
        pj = project_of(t)
        t["folder"] = next_folder(Path(safe_name(pj["name"], 60)) if pj else Path(), t["title"])
    out_dir(t).mkdir(parents=True, exist_ok=True)
    if t.get("kind") == "code" and not t.get("pdir"):    # Code mode: tự tạo thư mục dự án mới trong thư mục kết quả
        t["pdir"] = str(out_dir(t) / "code")
        Path(t["pdir"]).mkdir(parents=True, exist_ok=True)
    if title_only(t, nxt):                    # chỉ nhập tên đoạn chat: trả lời ngay, không gọi AI (không tốn hạn mức)
        t["status"], t["finished"] = "done", now()
        tmsg(t, "claude", f"Đã tạo **{t['text'].strip()}**. Gửi yêu cầu để tôi bắt đầu.")
        return tsave(t)
    write_claude_md(t)
    restore_notes(t)
    d = wdir(t)
    q = d / "question.md"
    if q.exists():
        q.unlink()
    try:                                        # mã lượt: worker xuất file lượt này vào <nhóm>, lượt sau <nhóm>_2... (group_dir)
        d.mkdir(parents=True, exist_ok=True)
        (d / ".turn").write_text(str(int(time.time() * 1000)), encoding="utf-8")
    except OSError as e:
        dlog(f"turn {t.get('id')}: {e}")
    ef = (wdir(t) / "tasks" / "effort.txt")
    hard = t.get("mode") == "pro" and ef.exists() and ef.read_text("utf-8", "ignore").strip() == "xhigh"
    code = t.get("kind") == "code"
    cm, ce = pick_model(pm, "code" if code else t.get("mode", "balanced"), hard)   # Pro + bước quá khó: mức cao nhất
    if pm == "claude" and not hard and ask_effort(t, nxt):
        ce = ask_effort(t, nxt)                # câu hỏi nhanh: Opus mức low (nhanh, ngắn, đỡ hạn mức); hỏi "tại sao"... giữ mức chế độ
    # người dùng chọn model / AI trong tin nhắn (app tự đọc, v15.3): mặc định chỉ lượt này, "từ giờ/cả task" thì giữ cho cả task
    utext = nxt.get("text") or (t.get("text", "") if nxt.get("kind") in ("start", None) else "")
    pr = turn_prefs(t, utext if nxt.get("kind") in ("start", "followup", "answer", None) else "")
    if pm == "claude":
        cm, ce = apply_claude_pref(pr, cm, ce)
    elif pr.get("gpt"):
        ce = gpt_pick([], ce, pr["gpt"])[1]
    t["_prefs"] = pr
    if code:
        code_checkpoint(t)                      # điểm khôi phục trước khi sửa code (nút Khôi phục)
    t["_effort"], t["_hard"] = ce, hard
    if pm == "codex":
        # ChatGPT làm quản lý: không sandbox (như Claude: cần gọi worker, ghi OUTPUT, mạng); model mặc định của tài khoản
        # (gói Free/Plus tự đúng), chỉ chỉnh mức suy nghĩ. Câu trả lời cuối ghi ra .pm_last.md.
        last = d / ".pm_last.md"
        last.unlink(missing_ok=True)
        args = [exe, "exec"] + (["resume", t["session"]] if t.get("session_started") else []) + [
            "--json", "--skip-git-repo-check", "--dangerously-bypass-approvals-and-sandbox", "-o", str(last),
            "-c", f'model_reasoning_effort="{ce}"'] + (DRIVE_APPROVE if GOOGLE_LINK.search(t.get("text", "") + nxt.get("text", "")) else []) + (
            [] if t.get("session_started") else ["-C", str(d)]) + [pm_prompt_file(d, build_prompt(t, nxt))]
    else:
        args = [exe, "-p", build_prompt(t, nxt), "--output-format", "stream-json", "--verbose",
                "--permission-mode", "acceptEdits",
                "--allowedTools", "Bash,Read,Write,Edit,MultiEdit,Glob,Grep,LS,WebSearch,WebFetch,Task,Agent,TodoWrite,"
                                  "ToolSearch,mcp__claude_ai_Google_Drive", "--model", CLAUDE_IDS.get(cm, cm)] + one_shell() + guard_settings(t)
        if t.get("session_started"):
            args += ["--resume", t["session"]]
        else:
            t["session"] = str(uuid.uuid4())
            args += ["--session-id", t["session"]]
        for f in dict.fromkeys([str(out_dir(t))] + ([t["pdir"]] if code else []) + drives()):
            args += ["--add-dir", f]
    if nxt.get("kind") != "compact":
        t.pop("md_changed", None)               # đã nhắc trong prompt của lượt này
    t.update(status="running", started=now(), _pause=False, _cancel=False, _quit=False, _redirect=None)
    t["wi"] = tmsg(t, "work", "", status="running", started=now(), started_ts=time.time(), steps=[],
                   prefs=prefs_label(pr, cm, ce, bool(t.get("prefs"))) if pm == "claude" else prefs_label({k: v for k, v in pr.items() if k == "gpt"}, cm, ce, bool(t.get("prefs"))))
    if nxt.get("kind") == "compact":
        step(t, "Nén ngữ cảnh")
        cur_say(t, "Đang nén ngữ cảnh")
    threading.Thread(target=usage_turn, args=(t, work(t), "u0"), daemon=True).start()   # đo mức dùng trước lượt (chạy nền)
    tsave(t)
    try:
        proc = subprocess.Popen(args, cwd=str(d), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                                env=build_env(dict(os.environ, AIO_INPUT=str(tdir(t) / "input"), AIO_WORK=str(d), AIO_OUT=str(out_dir(t)) if CFG.get("output") and t.get("folder") else "", AIO_MODE="code" if code else t.get("mode", "balanced"),
                                         AIO_HARD="1" if t.pop("_hard", False) else "",
                                         AIO_WATCH="1" if judge_on(t) else "0",     # worker biết Giám sát bật/tắt (tắt: không gắn tiêu chí)
                                         AIO_SOLO="1" if (LOW_SPEC or norm_mode(t.get("mode")) == "eco" or free_setup()) else "",   # 1 worker một lúc (ép bằng mã)
                                         AIO_GPT_PICK=str(pr.get("gpt") or ""),            # người dùng nâng/hạ model ChatGPT (worker đọc)
                                         AIO_NO_WORKER="1" if pr.get("who") == "claude" else "",   # "Claude tự làm": chặn giao worker
                                         CLAUDE_CODE_EFFORT_LEVEL=t.pop("_effort", "medium") or "medium")),
                                creationflags=NO_WINDOW | BELOW_NORMAL)
    except Exception as e:
        end_work(t, "failed")
        t["status"] = "failed"
        tmsg(t, "claude", str(e), kind="error")
        return tsave(t)
    PROCS[t["id"]] = proc
    t["pid"] = proc.pid
    tsave(t)
    threading.Thread(target=watch, args=(t, proc, nxt), daemon=True).start()


def summarize_tool(b):
    name = b.get("name", "")
    inp = b.get("input") or {}
    s = str(inp.get("description") or inp.get("command") or inp.get("file_path") or inp.get("pattern")
            or inp.get("url") or inp.get("query") or inp.get("prompt") or "").replace("\n", " ")
    cmd_ = str(inp.get("command") or "").replace("\n", " ")
    m = re.search(r" worker (codex) .*?--out\s+\"?([^\s\"]+)", cmd_)
    if m:
        sid = re.split(r"[\\/]", m.group(2).rstrip("/\\"))[-1]
        sid = "nhiều việc" if "$" in sid or "%" in sid else sid
        return f"Giao {sid} cho ChatGPT" + (" (sửa file trực tiếp)" if " --edit" in cmd_ else "") + (" (sửa file Google)" if " --drive" in cmd_ else "")
    m = re.search(r" debate .*?--out\s+\"?([^\s\"]+)", cmd_)
    if m:
        return "Tranh luận " + re.split(r"[\\/]", m.group(1).rstrip("/\\"))[-1]
    if " check " in cmd_:
        return "Kiểm tra kết quả"
    label = {"Read": "Đọc", "Write": "Ghi", "Edit": "Sửa", "MultiEdit": "Sửa", "Glob": "Tìm file", "Grep": "Tìm",
             "LS": "Xem thư mục", "WebSearch": "Tìm trên web", "WebFetch": "Đọc web", "Task": "Sub-agent",
             "Agent": "Sub-agent", "TodoWrite": "Cập nhật kế hoạch", "Bash": "Chạy", "PowerShell": "Chạy",
             "ToolSearch": "Nạp công cụ"}.get(name, name)
    if name in ("Read", "Write", "Edit", "MultiEdit") and s:
        s = re.split(r"[\\/]", s)[-1]
    return f"{label}: {s[:110]}" if s and name not in ("TodoWrite", "ToolSearch") else label


SCAN_SKIP = {".git", "node_modules", "__pycache__", ".venv", "venv", ".vs", ".idea"}   # file nội bộ của code, không phải kết quả


def _scan(od, since):
    if not od.is_dir():
        return []
    fs = [f for f in od.rglob("*") if f.is_file() and ".work" not in f.parts and STORE_NAME not in f.parts
          and not (SCAN_SKIP & set(f.relative_to(od).parts[:-1])) and f.stat().st_mtime >= since - 1]
    fs.sort(key=str)
    return [str(f.relative_to(od)).replace("\\", "/") for f in fs]


def too_wide(p):
    """Cả ổ đĩa, thư mục người dùng hoặc cha của nó (quá rộng để quét/cho AI sửa)."""
    home = Path.home().resolve()
    return len(p.parts) <= 1 or p.parent == Path("/Volumes") or p == home or p in home.parents


def path_in_text(text, avoid=None, all_=False):
    """Thư mục người dùng/Claude nêu trong câu trả lời (vd export vào chỗ khác thư mục mặc định, kể cả ổ mạng \\\\server\\share).
    avoid: thư mục kết quả mặc định của task -> ưu tiên đường dẫn NẰM NGOÀI nó (nơi người dùng chỉ định)."""
    root = r"(?:[A-Za-z]:[\\/]|\\\\[^\\/\s`*\"<>|]+[\\/]|/Users/|/Volumes/|/home/|~/)"   # Windows (C:\..., \\server\share), Mac
    cands = re.findall(r"`(" + root + r"[^`\n]+)`", text or "") + re.findall(r"(" + root + r"[^\n`*\"<>|]+)", text or "")
    found = []
    for c in cands:
        c = c.strip()
        for _ in range(200):                 # bớt dần ký tự cuối cho tới khi ra đường dẫn có thật
            if len(c) <= 3:
                break
            p = Path(os.path.expanduser(c.rstrip(" .,;:")))
            if p.exists():
                raw = p                      # all_: giữ nguyên file/thư mục được nêu (chuyển đúng file, không cả thư mục cha)
                p = p if p.is_dir() else p.parent
                try:
                    rp = p.resolve()
                except OSError:
                    break
                if too_wide(rp):
                    break                    # quá rộng (ổ đĩa, thư mục người dùng): quét sẽ rất chậm -> bỏ
                found.append(raw if all_ else p)
                break
            c = c[:-1]
    if all_:
        return found
    if avoid is not None:
        try:
            av = Path(avoid).resolve()
            out = [p for p in found if not (p.resolve() == av or av in p.resolve().parents)]
            if out:
                return out[0]
        except OSError:
            pass
    return found[0] if found else None


def out_file(tid, idx, name):
    """File kết quả gắn với 1 câu trả lời (chỉ trong thư mục của câu trả lời đó) -> ảnh xem trước, mở file, menu chuột phải.
    (Lỡ bị xoá ở v14.0 -> ảnh xem trước vỡ, bấm tên file không mở được; khôi phục ở v14.5.)"""
    t = TASKS.get(tid)
    try:
        m = t["messages"][int(idx)]
    except Exception:
        return None
    if name not in (m.get("files") or []):
        return None
    base = Path(m["dir"]) if m.get("dir") else out_dir(t)
    f = (base / name).resolve()
    try:
        f.relative_to(base.resolve())
    except ValueError:
        return None
    return f if f.is_file() else None


def new_files(t, since, text=""):
    """File mới tạo trong lượt làm; trả (danh sách, thư mục để mở). Câu trả lời nêu thư mục NGOÀI thư mục mặc định (người dùng
    chỉ định, vd ổ chung) và ở đó có file mới -> mở đúng nơi đó, kể cả khi thư mục mặc định cũng có bản sao."""
    od = out_dir(t) if CFG.get("output") and t.get("folder") else None
    d = path_in_text(text, od)
    if d and od is not None:
        try:
            outside = not (d.resolve() == od.resolve() or od.resolve() in d.resolve().parents)
        except OSError:
            outside = False
        if outside:
            fs = _scan(d, since)
            if fs:
                return fs[:30], str(d)
    fs = _scan(od, since) if od is not None else []
    if fs:
        return fs[:30], ""
    if d:
        fs = _scan(d, since)
        if fs:
            return fs[:30], str(d)
        try:                                   # lượt này không tạo file mới nhưng câu trả lời chỉ tới file/thư mục có sẵn
            fs = sorted(f.name for f in d.iterdir() if f.is_file())   # (vd "file ZIP đã có sẵn ở ...") -> vẫn hiện thẻ + nút Mở thư mục
        except OSError:
            fs = []
        if fs:
            return fs[:30], str(d)
    return [], ""


AUTH_RE = re.compile(r"oauth access token has expired|failed to authenticate|authentication_error|"
                     r"invalid authentication credentials|please run /login", re.I)   # Claude CLI: phiên đăng nhập hết hạn / hỏng
SCRATCH_KEEP = {"work", "tasks", "rules", "backup"}     # thư mục nội bộ của .work (worker đã tự xuất sản phẩm), không chuyển


def _free_name(p):
    """Tên chưa có ở đích (đã có file/thư mục cùng tên, vd worker vừa xuất) -> thêm _2, _3: không ghi đè, không lồng thư mục."""
    n = 2
    q = p
    while q.exists():
        q = p.with_name(f"{p.stem}_{n}{p.suffix}")
        n += 1
    return q


EMPTY_RETRY_NOTE = ("(Lượt trước kết thúc mà chưa trả lời yêu cầu này - có thể do thông báo của lệnh nền cũ đã bị dừng; bỏ qua "
                    "thông báo đó. Kiểm tra phần đã làm ở lượt trước (nếu có), chỉ làm tiếp phần còn thiếu - không làm lại phần "
                    "đã xong - rồi trả lời kết quả.)\n\n")


def merge_reply(final, texts):
    """Kết quả CLI chỉ là đoạn chữ CUỐI của lượt. Claude hay trả lời đầy đủ giữa lượt rồi chạy thêm lệnh (ghi chú, sửa file)
    và kết thúc bằng 1 câu ngắn -> người dùng chỉ thấy câu ngắn (v16.4: hỏi "rule bắt file là gì" nhận "đã ghi vào danh sách").
    Câu cuối ngắn mà trước đó có đoạn trả lời dài -> ghép đoạn dài gần nhất + câu cuối."""
    final = (final or "").strip()
    if len(final) >= 300 or final[:1] in ("{", "[") or final.startswith("```"):   # đã đủ / định dạng chặt (JSON, code): giữ nguyên
        return final
    longs = [x.strip() for x in texts if len(x.strip()) >= 200 and x.strip() != final and x.strip() not in final]
    if not longs:
        return final
    body = longs[-1]
    return (body + ("\n\n" + final if final and final not in body else "")).strip()


def is_empty_reply(text):
    """Câu trả lời rỗng / chỉ là câu mặc định khi Claude coi tin vừa nhận không phải yêu cầu."""
    s = (text or "").strip().strip(".").lower()
    return s in ("", "no response requested")


def rescue_scratch(t, *texts):
    """Câu trả lời chỉ tới file/thư mục sản phẩm nằm trong nháp .work (bị xoá khi task xong): chuyển sang OUTPUT/<nhóm> của
    lượt và sửa đường dẫn trong mọi đoạn chữ truyền vào (v15.6: 3 playable mất vì nằm ở .work/Playable-toi-uu).
    Nêu 1 file -> chỉ chuyển file đó; nêu thư mục -> chuyển cả thư mục; nhiều đường dẫn -> xử lý hết. Trả về list đoạn chữ."""
    texts = list(texts)
    if not CFG.get("output") or not t.get("folder") or t.get("legacy"):
        return texts
    try:
        w = wdir(t).resolve()
        if w != (out_dir(t) / ".work").resolve():
            return texts
        hits = [(d, d.resolve()) for d in path_in_text(chr(10).join(texts), all_=True)]
    except OSError:
        return texts
    done, rep = [], []
    for d, rd in sorted(hits, key=lambda x: len(x[1].parts)):      # thư mục cha trước: mục con đã đi cùng thì bỏ qua
        if w not in rd.parents or rd.relative_to(w).parts[0] in SCRATCH_KEEP or any(x == rd or x in rd.parents for x in done):
            continue
        try:
            if rd.is_dir():
                kids = list(rd.iterdir())
                if not kids:
                    continue
                dst = group_dir(wdir(t), safe_name(rd.name, 40))
                for f in kids:
                    shutil.move(str(f), str(_free_name(dst / f.name)))
                rd.rmdir()
            elif rd.is_file():
                dst = _free_name(group_dir(wdir(t), safe_name(rd.stem, 40)) / rd.name)
                shutil.move(str(rd), str(dst))
            else:
                continue
        except OSError as e:
            dlog(f"rescue_scratch {t.get('id')} {rd}: {e}")
            continue
        done.append(rd)
        rep += [(s_, str(dst)) for s_ in {str(d), str(rd), str(d).replace("\\", "/"), str(rd).replace("\\", "/")}]
    rep.sort(key=lambda x: -len(x[0]))
    for k, x in enumerate(texts):
        for a_, b_ in rep:
            x = x.replace(a_, b_)
        texts[k] = x
    return texts


def product_dir(t, fs, fd):
    """Nút Mở thư mục của thẻ kết quả: file mới nằm trong thư mục task mà mọi sản phẩm (bỏ qua code của Code mode: code/...)
    chung 1 thư mục nhóm (vd ASO_2, NoteTasker-v2.6.8) -> mở thẳng thư mục đó. Nhiều nhóm / file ở gốc -> "" (mở thư mục task)."""
    if fd or not fs or not t.get("folder"):
        return ""
    ps = [f for f in fs if f.split("/")[0] != "code"]
    tops = {f.split("/")[0] for f in ps}
    if not ps or len(tops) != 1 or any("/" not in f for f in ps):
        return ""
    p = out_dir(t) / tops.pop()
    return str(p) if p.is_dir() else ""


def codex_event(t, ev, cx):
    """1 dòng sự kiện JSON của `codex exec --json` (ChatGPT làm quản lý) -> bước hiển thị; trả kết quả khi lượt xong."""
    typ, it = ev.get("type"), ev.get("item") or {}
    if typ == "thread.started" and ev.get("thread_id") and not t.get("session_started"):
        t["session_started"], t["session"] = True, ev["thread_id"]
        t.pop("handover", None)
        tsave(t)
    elif typ == "item.started" and it.get("type") == "command_execution":
        s = summarize_tool({"name": "Bash", "input": {"command": str(it.get("command") or "")}})
        step(t, s)
        cur_tool(t, it.get("id"), s)
    elif typ == "item.completed" and it.get("type") == "command_execution":
        tl_mark(t, "(Claude suy nghĩ)")
        cur_tool(t, it.get("id"))
    elif typ == "item.completed" and it.get("type") == "agent_message" and str(it.get("text") or "").strip():
        cx["last"] = str(it["text"]).strip()
        step(t, cx["last"].split("\n")[0])
        cur_say(t, cx["last"])
    elif typ == "item.completed" and it.get("type") == "file_change":
        names = [re.split(r"[\\/]", str(c.get("path", "")))[-1] for c in it.get("changes") or [] if isinstance(c, dict)]
        step(t, "Sửa: " + ", ".join(names[:5]) if names else "Sửa file")
        cur_say(t)
    elif typ == "turn.completed":
        return {"result": cx["last"]}
    elif typ == "turn.failed":
        return {"is_error": True, "result": str((ev.get("error") or {}).get("message") or cx["err"] or "ChatGPT dừng giữa chừng")}
    elif typ == "error" and ev.get("message"):
        cx["err"] = str(ev["message"])
    return None


PM_IDLE_MAX = int(os.environ.get("AIO_PM_IDLE") or 3600)        # không có hoạt động quá 60 phút -> coi là treo
PM_TOTAL_MAX = int(os.environ.get("AIO_PM_TOTAL") or 4 * 3600)  # 1 lượt tối đa 4 giờ


def watch(t, p, nxt):
    raw = open(wdir(t) / "run.log", "a", encoding="utf-8")
    raw.write(f"\n===== {now()} {nxt.get('kind')} =====\n")
    result = None
    w = work(t)
    since = (w or {}).get("started_ts", time.time())
    pm = t.get("pm") or "claude"
    cmeta = None                               # /compact: số token trước / sau khi nén
    cx = {"last": "", "err": ""}               # ChatGPT làm quản lý: câu trả lời/lỗi gần nhất
    errbuf = []
    th_err = threading.Thread(target=lambda: errbuf.extend(p.stderr), daemon=True)   # đọc song song: stderr đầy không làm treo
    th_err.start()
    act = {"at": time.time(), "t0": time.time(), "done": False}

    def watchdog():                            # không có hoạt động 60 phút / chạy quá 4 giờ -> dừng, báo lỗi rõ
        while not act["done"]:
            time.sleep(min(30, PM_IDLE_MAX / 2))
            now_ = time.time()
            if p.poll() is None and (now_ - act["at"] > PM_IDLE_MAX or now_ - act["t0"] > PM_TOTAL_MAX):
                t["_timeout"] = True
                kill_tree(p)
                return
    threading.Thread(target=watchdog, daemon=True).start()
    texts = []                                 # mọi đoạn chữ Claude viết trong lượt (ghép câu trả lời, xem merge_reply)
    for line in p.stdout:
        act["at"] = time.time()
        raw.write(line)
        raw.flush()
        try:
            ev = json.loads(line)
        except Exception:
            continue
        typ = ev.get("type")
        if pm == "codex":
            result = codex_event(t, ev, cx) or result
            continue
        if ev.get("session_id") and not t.get("session_started"):
            t["session_started"] = True
            t["session"] = ev["session_id"]
            t.pop("handover", None)
            tsave(t)
        if typ == "assistant":
            for b in (ev.get("message") or {}).get("content") or []:
                if b.get("type") == "text" and b.get("text", "").strip():
                    texts.append(b["text"])
                    step(t, b["text"].strip().split("\n")[0])
                    cur_say(t, b["text"])
                    lo_ = b["text"].lower()
                    if "limit" in lo_ and any(k in lo_ for k in ("approaching", "% of your", "remaining")):
                        note_warn("claude", b["text"])
                elif b.get("type") == "tool_use":
                    step(t, summarize_tool(b))
                    cur_tool(t, b.get("id"), summarize_tool(b))
                    note_edit(t, b)                       # file code Claude sửa -> ChatGPT soát sau lượt (Code mode)
        elif typ == "user":                 # kết quả công cụ đã về -> từ đây là Claude suy nghĩ/viết
            tl_mark(t, "(Claude suy nghĩ)")
            c_ = (ev.get("message") or {}).get("content")
            for b in c_ if isinstance(c_, list) else []:
                if isinstance(b, dict) and b.get("type") == "tool_result":
                    cur_tool(t, b.get("tool_use_id"))
        elif typ == "system" and ev.get("subtype") == "compact_boundary":
            cmeta = ev.get("compact_metadata") or {"pre_tokens": 0}
        elif typ == "result":
            result = ev
            if pm != "codex":                 # đã có câu trả lời nhưng lệnh chạy ngầm (vd vòng chờ) giữ tiến trình sống -> task
                def _reap(p=p):              # trông như treo: chờ 20 giây rồi dừng hẳn để kết thúc lượt
                    time.sleep(20)
                    if p.poll() is None:
                        dlog(f"pm linger after result: kill {p.pid}")
                        t["_reaped"] = True
                        kill_tree(p)
                threading.Thread(target=_reap, daemon=True).start()
    act["done"] = True
    th_err.join(timeout=10)
    err = "".join(errbuf)
    if t.pop("_timeout", None):
        err += ("\nQuá thời gian: AI không phản hồi " + str(PM_IDLE_MAX // 60) + " phút (hoặc chạy quá "
                + str(PM_TOTAL_MAX // 3600) + " giờ). Bấm Tiếp tục để chạy lại.")
    tl_mark(t, "(xong lượt)")
    if err.strip():
        raw.write("--- stderr ---\n" + err)
    raw.close()
    p.wait()
    rc0 = 0 if t.pop("_reaped", False) else p.returncode    # dừng vì lệnh ngầm còn chạy sau khi đã trả lời: vẫn là lượt thành công
    if pm == "codex" and result and not result.get("is_error"):
        f = wdir(t) / ".pm_last.md"
        result["result"] = (f.read_text("utf-8", "replace").strip() if f.is_file() else "") or cx["last"] or "Xong."
    elif pm == "codex" and not result and cx["err"]:
        result = {"is_error": True, "result": cx["err"]}
    PROCS.pop(t["id"], None)
    with _tlock:
        q = wdir(t) / "question.md"
        t.pop("pid", None)
        if t.get("_quit"):
            t["status"] = "running"        # app đóng: giữ running để lần mở sau tự chạy tiếp
        elif t.get("_redirect") and not (rc0 == 0 and result and not result.get("is_error")):   # đã trả lời xong thì giữ câu trả lời
            end_work(t, "interrupted")
            t["status"] = "queued"
            t["next"] = t["_redirect"]
            t.pop("compact_back", None)
        elif nxt.get("kind") == "compact":
            compact_end(t, rc0 == 0 and result and not result.get("is_error"), cmeta, str((result or {}).get("result") or "") + "\n" + err[-1500:])
        elif t.get("_cancel"):
            end_work(t, "cancelled")
            t["status"] = "cancelled"
        elif t.get("_pause"):
            end_work(t, "paused")
            t["status"] = "paused"
        elif t.get("kind") == "code" and read_install(t):
            end_work(t, "done")
            t["status"] = "waiting"
            t["install"] = read_install(t)
            (wdir(t) / "install_request.json").unlink(missing_ok=True)
            tmsg(t, "claude", t["install"]["why"] or "Cần cài thêm phần mềm để làm tiếp.", kind="install",
                 items=[i["name"] for i in t["install"]["items"]])
        elif q.exists() and q.read_text(encoding="utf-8").strip():
            end_work(t, "done")
            t["status"] = "waiting"
            qt = q.read_text(encoding="utf-8").strip()
            rt = ((result or {}).get("result") or "").strip() if rc0 == 0 and not (result or {}).get("is_error") else ""
            q_only = qt
            if rt and qt not in rt:              # có câu trả lời + câu hỏi: hiện CẢ HAI, bỏ phần lựa chọn / câu hỏi cuối trùng
                rt = strip_ask(rt)               # với question.md (trước đây bị lặp 2 lần và mất nút bấm)
                qt = (rt + "\n\n" + qt) if rt else qt
            qt, q_only = rescue_scratch(t, qt, q_only)   # sản phẩm lỡ nằm trong nháp .work -> chuyển sang OUTPUT trước khi quét
            fs, fd = new_files(t, since, qt)
            turn_check(t, work(t))
            tmsg(t, "claude", qt, kind="question", q=q_only, files=fs, dir=fd, odir=product_dir(t, fs, fd))
        elif (rc0 == 0 and result and not result.get("is_error") and pm == "claude" and is_empty_reply(result.get("result"))
              and not (wdir(t) / "tasks" / "resume_at.txt").is_file()):      # Claude đã hẹn giờ làm tiếp: giữ giờ hẹn
            if nxt.get("empty_retry"):                     # đã chạy lại 1 lần vẫn rỗng: báo rõ, người dùng bấm Tiếp tục/gửi lại
                end_work(t, "failed")
                t["status"] = "failed"
                tmsg(t, "claude", "Claude kết thúc lượt mà không trả lời (đã tự chạy lại 1 lần). Bấm **Tiếp tục** hoặc gửi lại yêu cầu.",
                     kind="error")
            else:
                # Claude kết thúc lượt mà không trả lời (vd mở đầu lượt là thông báo lệnh nền cũ bị dừng -> "No response requested.")
                # -> chạy lại 1 lần, dặn kiểm phần đã làm (không làm lại 2 lần); không hiện "Xong." rỗng (v16.3: Parcel 3 lần)
                end_work(t, "interrupted")
                t["status"] = "queued"
                text = nxt.get("text") or (t.get("text", "") if nxt.get("kind") in ("start", None) else "")
                rd = t.get("_redirect")                    # tin gửi thêm đúng lúc này: gộp vào lượt chạy lại, không mất
                files = list(nxt.get("files") or [])
                if rd:
                    text = (text + "\n\n" + rd["text"]).strip()
                    files += rd.get("files") or []
                    t["_redirect"] = None
                t["next"] = {"kind": "followup" if t.get("session_started") else (nxt.get("kind") or "start"),
                             "text": EMPTY_RETRY_NOTE + text, "files": files, "empty_retry": 1}
                dlog(f"empty reply {t['id']}: chạy lại yêu cầu")
        elif rc0 == 0 and result and not result.get("is_error"):
            end_work(t, "done")
            t["status"] = "done"
            t["finished"] = now()
            rt = (merge_reply(result.get("result"), texts) if pm == "claude" else result.get("result") or "").strip() or "Xong."
            rt, = rescue_scratch(t, rt)
            fs, fd = new_files(t, since, rt)
            # câu hỏi cuối câu trả lời (không qua question.md): chỉ là chữ - KHÔNG chuyển "Chờ bạn trả lời", không thông báo,
            # không nút bấm. Nút A/B chỉ dành cho câu hỏi ngắt giữa chừng (question.md).
            turn_check(t, work(t))
            if review_due(t, work(t)):              # Code mode: ChatGPT soát phần code vừa sửa (chạy nền, không chặn lượt sau)
                threading.Thread(target=run_review, args=(t, work(t)), daemon=True).start()
            tmsg(t, "claude", rt, files=fs, dir=fd, odir=product_dir(t, fs, fd))
            if asks_user(rt):                  # hỏi cuối câu: giữ nháp (người dùng có thể bảo làm tiếp); bộ nhớ: theo lượt
                threading.Thread(target=mem_maybe, args=(t,), daemon=True).start()
            else:
                threading.Thread(target=after_turn, args=(t, t.get("wi")), daemon=True).start()   # dọn nháp + cập nhật bộ nhớ (nền)
        else:
            msg = (result or {}).get("result") or err.strip()[-400:] or f"exit {rc0}"
            pb = policy_hit(pm, msg[-1500:] + chr(10) + err[-2500:])
            if pb:                                      # hãng báo khoá / vi phạm: ngắt AI này, không thử lại, không tự chuyển AI khác
                end_work(t, "failed")
                t["status"] = "failed"
                tmsg(t, "claude", pb, kind="error")
            elif is_limit(msg[-1500:]) or is_limit(err):          # AI quản lý hết hạn mức: chờ tới giờ reset rồi tự chạy tiếp
                lm = note_limit(pm, msg + "\n" + err[-2000:])
                end_work(t, "limit")
                t["status"] = "queued"
                t["hold_until"] = lm["until"]
                t["next"] = {"kind": "resume"}
                hh = datetime.datetime.fromtimestamp(lm["until"]).strftime("%H:%M")
                tmsg(t, "claude", f"{'Claude' if pm == 'claude' else 'ChatGPT'} hết hạn mức. Tự chạy tiếp lúc **{hh}**{'' if lm['known'] else ' (ước tính, thử lại mỗi 30 phút)'}.", kind="error")
            elif pm == "claude" and AUTH_RE.search(msg[-1500:] + chr(10) + err[-1500:]) and not nxt.get("auth_retry"):
                # phiên đăng nhập hết hạn: thường do nhiều phiên Claude cùng làm mới token một lúc, CLI tự nạp lại sau vài giây
                # -> chạy lại đúng lượt này 1 lần sau 20 giây, không làm phiền người dùng
                end_work(t, "interrupted")
                t["status"] = "queued"
                t["hold_until"] = time.time() + 20
                t["next"] = {**nxt, "auth_retry": 1}      # đánh dấu theo lượt: lượt sau (yêu cầu mới) lại được thử 1 lần
            elif pm == "claude" and AUTH_RE.search(msg[-1500:] + chr(10) + err[-1500:]):
                end_work(t, "failed")
                t["status"] = "failed"
                tmsg(t, "claude", "Phiên đăng nhập Claude đã hết hạn. Vào **Cài đặt**, ở dòng Claude bấm **Đăng nhập** (hoặc **Đổi tài khoản**) "
                     "rồi đăng nhập lại, xong gửi lại tin nhắn.\n\nLỗi gốc: " + msg.strip()[-200:], kind="error")
            else:
                end_work(t, "failed")
                t["status"] = "failed"
                tmsg(t, "claude", msg, kind="error")
        rz = resume_at(t)                         # Claude hẹn giờ làm tiếp (vd chờ worker reset hạn mức) -> app giữ hẹn, không treo
        if rz and t["status"] == "done":
            t["status"] = "queued"
            t["hold_until"], t["hold_timer"] = rz[0], True
            t["next"] = {"kind": "timer", "text": rz[1]}
        rd = t.get("_redirect")                   # tin gửi thêm tới đúng lúc lượt vừa trả lời xong: chạy ngay sau, không mất câu trả lời
        if rd and t["status"] in ("done", "waiting", "failed"):
            t["next"] = {"kind": "answer" if t["status"] == "waiting" else "followup", "text": rd["text"], "files": rd["files"]}
            t["status"] = "queued"
        qd = t.get("_queued")                     # tin nhắn gửi trong lúc lượt này chạy (đã xếp hàng): chạy ngay sau
        if qd and t["status"] in ("done", "waiting", "failed"):
            t.pop("_queued", None)
            t["next"] = {"kind": "answer" if t["status"] == "waiting" else "followup", "text": qd["text"], "files": qd["files"]}
            t["status"] = "queued"
        elif qd and t["status"] == "queued" and t.get("next"):   # bị dừng chờ hạn mức / ngắt: gộp vào lượt đang chờ
            t.pop("_queued", None)
            n = t["next"]
            n["text"] = (n.get("text", "") + "\n\n" + qd["text"]).strip()
            n["files"] = (n.get("files") or []) + qd["files"]
            if n.get("kind") in ("resume", "timer"):
                n["kind"] = "urgent"
            if t.pop("hold_timer", None):        # đang chờ giờ hẹn của Claude: tin người dùng chạy ngay
                t.pop("hold_until", None)
        t["_redirect"] = None
        tsave(t)
    try:
        registry(force=True)
    except Exception:
        pass
    try:
        usage_turn(t, w, "u1")              # đo sau lượt (chạy sau khi đã trả kết quả) -> lượt này tốn bao nhiêu, cộng vào cả task
        tsave(t)
    except Exception as e:
        dlog(f"usage_turn: {e}")


_ready = {"t": 0.0}


def pm_ready(t):
    """Có AI làm quản lý chưa. Chưa: tự mở đăng nhập Claude 1 lần cho task này, task chờ rồi tự chạy."""
    if time.time() - _ready["t"] > 60 or (t.get("need_login") and time.time() - _ready["t"] > 10):
        _ready["t"] = time.time()          # kiểm tra đăng nhập ở nền (lệnh chạy vài giây, không giữ khóa task)

        def chk():
            with _status_lock:
                for ai in ("claude", "codex"):
                    if not CFG["ais"].get(ai, {}).get("pending"):
                        ai_status(ai)
                save_cfg()
        threading.Thread(target=chk, daemon=True).start()
    pm = (t.get("pm") or "claude") if t.get("session_started") else pick_pm()
    if pm and (pm != "codex" or codex_usable()) and (pm != "claude" or claude_usable()):
        if t.pop("need_login", None):
            tsave(t)
        return True
    if not t.get("need_login"):
        t["need_login"] = True
        tsave(t)
        if not CFG["ais"].get("claude", {}).get("ok") and not CFG["ais"].get("codex", {}).get("ok"):
            ai_login("claude")
    return False


SCHED = {"beat": 0.0}


def scheduler():
    while True:
        SCHED["beat"] = time.time()
        try:
            sched_tick()
        except Exception:
            import traceback
            dlog("scheduler error:\n" + traceback.format_exc())
        time.sleep(1)


def sched_tick():
    if not _tlock.acquire(timeout=60):           # bị kẹt khóa: ghi lại các luồng để tìm lỗi
        import traceback
        dlog("scheduler: _tlock busy >60s\n" + "\n".join(
            "".join(traceback.format_stack(f)) for f in sys._current_frames().values())[-6000:])
        return
    try:
        if CLI_UPDATING.is_set():                # đang cập nhật Claude CLI (vài chục giây): task mới chờ xong rồi chạy
            return
        running = sum(1 for t in TASKS.values() if t["status"] == "running")
        queued = sorted((t for t in TASKS.values() if t["status"] == "queued"), key=lambda x: x["created"])
        if not running and not queued and time.time() - float(CFG.get("cli_upd_at") or 0) > 86400:
            CFG["cli_upd_at"] = int(time.time())
            save_cfg()
            CLI_UPDATING.set()
            threading.Thread(target=claude_cli_update, daemon=True).start()
            return
        lm = limits()
        for t in queued:
            if running >= MAX_RUNNING:
                break
            pm_ = t.get("pm") or pick_pm() or "claude"
            if t.get("hold_until", 0) > time.time() or lm.get(pm_):
                continue          # AI quản lý hết hạn mức: chờ tới giờ reset (mọi task cùng quản lý cùng chờ)
            ub = usage_block(pm_)
            if ub:                # gói đã dùng gần hết + "chỉ dùng trong gói": không chạy để không tràn sang credit
                note_limit(pm_, f"in-plan limit, resets at |{ub}")
                continue
            if t.pop("hold_until", None):
                tsave(t)
            if not pm_ready(t):
                continue          # chờ đăng nhập (đã tự mở trang đăng nhập Claude)
            if t.get("titling") and not t.get("folder") and time.time() - t.get("created_ts", 0) < 10:
                continue          # lượt đầu: chờ đặt tên tối đa 10 giây để thư mục kết quả mang đúng tên đoạn chat
            if t.get("_cleaning"):
                continue          # đang dọn nháp lượt trước (vài giây) -> chạy ngay sau đó
            try:
                start_run(t)
            except Exception as e:
                import traceback
                dlog(f"start_run {t['id']}:\n" + traceback.format_exc())
                t["status"] = "failed"
                tmsg(t, "claude", f"Không khởi động được task: {e}", kind="error")
                tsave(t)
                continue
            running += 1
    finally:
        _tlock.release()
