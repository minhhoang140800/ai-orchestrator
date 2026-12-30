# Maestro — core/tasks.py: Vòng đời task: tạo, gửi, act (tạm dừng/hủy/gửi thêm), dọn nháp, sub-task.
# Mọi module dùng chung 1 không gian tên (dev: app.py nạp lần lượt; build: ghép thành 1 file),
# nên KHÔNG import chéo giữa các module. Thứ tự nạp: PARTS trong assemble.py.

def finish_clean(t, wi=None):
    """Task xong: lưu lại bảng sub-task + feedback/quyết định vào lịch sử, rồi xóa toàn bộ nháp/hướng dẫn/bản trùng.
    wi = lượt vừa xong: người dùng đã nhắn tiếp (lượt mới bắt đầu) -> không xoá nháp của lượt mới."""
    try:
        subs = subtasks(t)
        works = [m for m in t.get("messages", []) if m["role"] == "work"]
        for s_ in subs:
            for m in reversed(works):
                if s_["ts"] >= m.get("started_ts", 0) - 1:
                    m.setdefault("subs", [])
                    if not any(sub_key(x) == sub_key(s_) for x in m["subs"]):
                        m["subs"].append({**s_, "status": s_["status"] if s_["status"] != "running" else "stopped"})
                    break
        dec = rjson(wdir(t) / "tasks" / "decisions.json", None)
        if isinstance(dec, list):
            t["decisions"] = dec
        cf = wdir(t) / "tasks" / "criteria.md"
        if cf.exists():
            t["recipe"] = {"criteria": cf.read_text("utf-8", "replace")[:8000]}
        t["brain_suggest"] = brain_suggest(t)
        tsave(t)
        w = wdir(t)
        with _tlock:
            if wi is not None and (t.get("status") != "done" or t.get("wi") != wi):
                return                          # lượt mới đã bắt đầu: giữ nguyên nháp
            t["_cleaning"] = True
        tl = w / "timeline.log"                 # nhật ký giờ từng bước: giữ lại trong lịch sử để đo chỗ chậm (Export log)
        if w != tdir(t) and tl.is_file():
            with open(tdir(t) / "timeline.log", "a", encoding="utf-8") as fo:
                fo.write(tl.read_text("utf-8", "replace"))
        if w != tdir(t):
            shutil.rmtree(w, ignore_errors=True)
        else:                        # task cũ: chỉ giữ task.json, file đính kèm, CLAUDE.md
            for x in ("work", "tasks"):
                shutil.rmtree(w / x, ignore_errors=True)
            for x in ("run.log", "question.md"):
                (w / x).unlink(missing_ok=True)
    except Exception as e:
        dlog(f"finish_clean {t.get('id')}: {e}")
    finally:
        t.pop("_cleaning", None)


def resume_at(t):
    """tasks/resume_at.txt do Claude ghi khi muốn chờ (vd worker hết lượt, reset 14:21): dòng 1 = giờ HH:MM, còn lại = việc
    làm tiếp -> (epoch, ghi chú); đọc xong xoá. Giờ đã qua -> chạy ngay; tối đa 24 giờ."""
    f = wdir(t) / "tasks" / "resume_at.txt"
    if not f.is_file():
        return None
    try:
        lines = f.read_text(encoding="utf-8", errors="replace").strip().splitlines()
        f.unlink()
        m = re.search(r"(\d{1,2})[:h](\d{2})", lines[0] if lines else "")
        if not m:
            return None
        now_ = datetime.datetime.now()
        at = now_.replace(hour=int(m.group(1)) % 24, minute=int(m.group(2)), second=0, microsecond=0)
        if at < now_ - datetime.timedelta(hours=1):     # giờ đã qua lâu -> hiểu là ngày mai
            at += datetime.timedelta(days=1)
        return max(time.time(), at.timestamp()), "\n".join(lines[1:]).strip()
    except Exception as e:
        dlog(f"resume_at {t.get('id')}: {e}")
        return None


def open_sub_dir(tid, sub):
    """Mở thư mục kết quả của 1 việc đã giao (work/<ID>/vN mới nhất, gồm cả bên làm thay gpt/)."""
    t = TASKS.get(tid)
    if not t or not re.fullmatch(r"[\w.-]{1,60}", sub or ""):
        return {"error": "Không tìm thấy việc"}
    d = wdir(t) / "work" / sub
    vs = sorted((v for v in d.iterdir() if v.is_dir() and re.fullmatch(r"v\d+", v.name)), key=lambda v: int(v.name[1:])) if d.is_dir() else []
    sts = [rjson(v / "status.json", {}) or {} for v in reversed(vs)]
    ex = next((x["export_dir"] for x in sts if x.get("export_dir") and Path(x["export_dir"]).is_dir()), None)
    if not ex:                                   # việc đang chạy / chưa xuất file: mở thư mục nhóm sẽ nhận file (không mở nháp work/)
        args = next((x.get("args") for x in sts if x.get("args")), None) or []
        grp = args[args.index("--group") + 1] if "--group" in args and args.index("--group") + 1 < len(args) else ""
        gd = group_dir(wdir(t), export_group(Path(sub), grp), create=False)   # thư mục nhóm đã cấp cho lượt này
        ex = str(gd) if gd else None
    if not ex and not vs:
        return {"error": "Thư mục việc này đã được dọn (task xong: file nằm trong thư mục kết quả)"}
    open_path(ex or wdir(t).parent)              # chưa có thư mục nhóm: mở thư mục kết quả của task
    return {"ok": True}


def restore_notes(t):
    """Lượt mới sau khi nháp đã dọn: ghi lại tasks/decisions.json + tasks/criteria.md từ lịch sử task."""
    d = wdir(t) / "tasks"
    try:
        if t.get("decisions") and not (d / "decisions.json").exists():
            d.mkdir(parents=True, exist_ok=True)
            wjson(d / "decisions.json", t["decisions"])
        crit = (t.get("recipe") or {}).get("criteria")
        if crit and not (d / "criteria.md").exists():
            d.mkdir(parents=True, exist_ok=True)
            (d / "criteria.md").write_text(crit, encoding="utf-8")
    except Exception as e:
        dlog(f"restore_notes {t.get('id')}: {e}")


def work(t):
    i = t.get("wi")
    if i is not None and i < len(t.get("messages", [])) and t["messages"][i]["role"] == "work":
        return t["messages"][i]
    return None


def tl_mark(t, text):
    """Mốc giờ chỉ ghi vào nhật ký (không hiện ở giao diện): bước vừa có kết quả / hết lượt — để đo thời gian từng phần."""
    try:
        with open(wdir(t) / "timeline.log", "a", encoding="utf-8") as f:
            f.write(f"{now()}\t{text}\n")
    except Exception:
        pass


def step(t, line):
    w = work(t)
    line = line.strip()
    if line:
        try:      # nhật ký có giờ cho từng bước (dùng khi xuất log)
            with open(wdir(t) / "timeline.log", "a", encoding="utf-8") as f:
                f.write(f"{now()}\t{line[:500]}\n")
        except Exception:
            pass
    if w is not None and line:
        w["steps"].append(line[:300])
        w["steps"] = w["steps"][-400:]


def cur_tool(t, tid, text=None):
    """Lệnh/công cụ Claude ĐANG chạy (thẻ "Đang làm" hiện đúng việc này): text = bắt đầu, không có text = đã xong."""
    w = work(t)
    if w is not None and tid:
        w["cur"] = [x for x in w.get("cur") or [] if x[0] != tid] + ([[tid, text[:300]]] if text else [])
        if text:
            w.pop("say", None)


def cur_say(t, text=None):
    """Câu AI vừa báo, còn đúng tới khi có lệnh mới (không có text = xoá)."""
    w = work(t)
    if w is not None:
        w.pop("say", None)
        if text and text.strip():
            w["say"] = text.strip().split("\n")[0][:300]


def end_work(t, status):
    w = work(t)
    if w is not None:
        w.pop("cur", None)
        w.pop("say", None)
    if w is not None and w.get("status") == "running":
        w["status"] = status
        w["ended"] = now()
        w["ended_ts"] = time.time()


def subtasks(t):
    """Sub-task Claude đã giao cho worker: đọc từ work/<ID>/vN/status.json."""
    out = []
    w = wdir(t) / "work"
    if not w.exists():
        return out
    for d in sorted(x for x in w.iterdir() if x.is_dir()):
        vs = sorted((v for v in d.iterdir() if v.is_dir() and re.fullmatch(r"v\d+", v.name)),
                    key=lambda v: int(v.name[1:]))
        if not vs:
            continue
        v = vs[-1]
        st = rjson(v / "status.json") or {}
        title = ""
        tf = v / "TASK.md"
        if tf.exists():
            for line in tf.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.strip():
                    title = line.strip().lstrip("#").strip()[:90]
                    break
        out.append({"id": d.name, "title": title, "attempt": len(vs), "worker": st.get("worker") or "",
                    "model": st.get("model") or "", "status": st.get("status") or "running",
                    "seconds": st.get("seconds"), "error": (st.get("error") or "")[:200],
                    "via": st.get("via") or "", "judged": bool(st.get("judge")),
                    # giờ giao việc (bản cũ chưa ghi -> giờ cập nhật status.json như trước)
                    "ts": st.get("started_ts") or ((v / "status.json").stat().st_mtime if (v / "status.json").exists() else v.stat().st_mtime)})
    return out


def sub_key(s):
    """1 lần giao việc = tên + giờ giao: Claude hay đặt lại tên cũ (R1, S1) cho việc mới ở lượt sau."""
    return (s.get("id"), round(float(s.get("ts") or 0)))


def _alt_save(t, k):
    """Cất phần đoạn chat từ tin k trở đi (kèm các nhánh con nằm trong đó) thành 1 phiên bản của tin k."""
    alts = t.setdefault("alts", {})
    a = alts.setdefault(str(k), {"vers": [None], "cur": 0})
    a["vers"][a["cur"]] = {"msgs": t["messages"][k:], "alts": {x: alts.pop(x) for x in list(alts) if int(x) > k}}
    del t["messages"][k:]
    return a


def _alt_load(t, a, j):
    k = len(t["messages"])
    v = a["vers"][j]
    t["messages"].extend(v["msgs"])
    t.setdefault("alts", {}).update(v["alts"])
    a["vers"][j], a["cur"] = None, j
    return k


def branch_act(t, action, k, text="", files=None):
    """v16.7 (ý từ deepseek chat-demo): sửa tin đã gửi / trả lời lại -> phiên bản mới, giữ bản cũ để chuyển qua lại."""
    msgs = t.get("messages") or []
    if t["status"] in ("running", "queued"):
        return {"error": "Đợi task chạy xong rồi sửa hoặc làm lại"}
    if action == "regen":                        # làm lại câu trả lời: tìm tin người dùng ngay trước nó
        k = next((i for i in range(min(k, len(msgs) - 1), -1, -1) if msgs[i]["role"] == "user"), -1)
    if not (0 <= k < len(msgs)) or msgs[k]["role"] != "user":
        return {"error": "Không tìm thấy tin nhắn"}
    old = msgs[k]
    if action == "branch":
        a = (t.get("alts") or {}).get(str(k))
        try:
            j = int(text)
        except ValueError:
            return {"error": "Phiên bản không hợp lệ"}
        if not a or not (0 <= j < len(a["vers"])) or j == a["cur"]:
            return {"error": "Không có phiên bản này"}
        _alt_save(t, k)
        _alt_load(t, a, j)
        # Claude vẫn nhớ mọi phiên bản: lượt sau báo rõ phiên bản người dùng đang chọn
        rep = next((m["text"] for m in t["messages"][k + 1:] if m["role"] == "claude"), "")
        t["branch_note"] = (f"(Người dùng đã chọn lại phiên bản {j + 1} của tin nhắn: \"{t['messages'][k]['text'][:600]}\""
                            + (f" - kèm câu trả lời: \"{rep[:1200]}\"" if rep else "")
                            + ". Coi đây là hướng hiện tại, bỏ qua các phiên bản khác.)")
        return {"ok": True}
    text = (text if action == "edit" else old.get("text", "")).strip()
    files = (old.get("files") or []) if action == "regen" else files
    if not text and not files:
        return {"error": "Tin nhắn trống"}
    a = _alt_save(t, k)
    a["vers"].append(None)
    a["cur"] = len(a["vers"]) - 1
    tmsg(t, "user", text, files=files)
    note = ("Người dùng sửa lại một tin nhắn đã gửi. Bỏ câu trả lời trước của tin đó (và các lượt sau nó), "
            "làm lại theo nội dung mới; file đã tạo ở lượt cũ có thể dùng lại nếu vẫn đúng.\n\nNội dung mới:\n" + text
            if action == "edit" else
            "Người dùng bấm Làm lại câu trả lời cho tin nhắn dưới đây. Trả lời lại từ đầu theo cách tốt hơn, "
            "không lặp nguyên câu trả lời trước; file đã tạo có thể dùng lại nếu vẫn đúng.\n\nTin nhắn:\n" + text)
    t["status"] = "queued"
    t["next"] = {"kind": "followup", "text": note, "files": files}
    t.pop("branch_note", None)
    return {"ok": True}


def act(tid, action, text="", files=None, template="", urgent=False, idx=None):
    t = TASKS.get(tid)
    if not t:
        return {"error": "Không tìm thấy task"}
    s = t["status"]
    files = [f for f in (files or []) if (tdir(t) / "input" / f).exists()]
    text = (text or "").strip()
    with _tlock:
        if action in ("edit", "regen", "branch"):
            try:
                r = branch_act(t, action, int(idx), text, files)
            except (TypeError, ValueError):
                r = {"error": "Không tìm thấy tin nhắn"}
            if r.get("ok"):
                tsave(t)
            return r
        ac, arg = app_cmd(text) if action == "send" else ("", "")
        if ac:                                         # /btw, /compact: app tự làm, không chen vào lượt đang chạy
            r = btw_start(t, arg, files) if ac == "btw" else compact_start(t, arg)
            if r.get("ok"):
                tsave(t)
            return r
        if action == "send" and t.get("branch_note") and (text or files):
            text_for_ai = t.pop("branch_note") + "\n\n"
        else:
            text_for_ai = ""
        if s == "queued" and (t.get("next") or {}).get("kind") == "compact" and (action in ("pause", "cancel") or action == "send" and (text or files)):
            t.pop("next")                              # chưa kịp nén: bỏ lượt nén, về trạng thái cũ; có tin mới thì làm tin đó
            s = t["status"] = t.pop("compact_back", None) or "done"
            if action != "send":
                tsave(t)
                return {"ok": True}
        elif s != "running" and action in ("send", "resume"):
            t.pop("compact_back", None)                # lượt nén trước không khởi động được: không để dấu lại
        if action == "pause" and s == "running":
            t["_pause"] = True
            kill_tree(PROCS.get(tid))
        elif action == "pause" and s == "queued":
            t["status"] = "paused"
        elif action == "cancel" and s in ("running", "queued", "paused", "waiting", "failed"):
            if s == "running":
                t["_cancel"] = True
                kill_tree(PROCS.get(tid))
            else:
                t["status"] = "cancelled"
            threading.Thread(target=kill_workers, args=(t,), daemon=True).start()
        elif action == "resume" and s in ("paused", "failed"):
            t["status"] = "queued"
            t.setdefault("next", {"kind": "resume"})
        elif action == "send" and (text or files or template):
            tp = next((x for x in templates() if x["id"] == template), None)
            if tp:                                     # chọn template trong task cũ: áp quy trình mẫu cho lượt này
                t["template"] = tp
                text = (f"[Dùng template: {tp['name']}]" + ("\n" if text.startswith("/") else " ") + text).strip()   # skill phải đứng đầu dòng
                if wdir(t).exists():
                    write_claude_md(t)
            tmsg(t, "user", text, files=files)
            text = text_for_ai + text                  # đã chọn lại phiên bản cũ: báo Claude hướng đang chọn (không hiện trong chat)
            if s == "running":                         # v14: gửi thêm lúc đang làm (mọi chế độ, cả Code) -> Claude nhận NGAY để làm
                q = t.pop("_queued", None)             # cùng việc đang dở: ngắt lượt Claude, worker vẫn chạy tiếp; Claude nối
                r = t.get("_redirect") or {}           # phiên cũ, xem phần đã làm rồi làm tiếp kèm yêu cầu mới (không làm lại)
                t["_redirect"] = {"kind": "urgent", "text": "\n\n".join(x for x in (r.get("text", ""), (q or {}).get("text", ""), text) if x).strip(),
                                  "files": r.get("files", []) + (q or {}).get("files", []) + files}
                if not r:                              # chưa ngắt (tin thứ 2 tới trước khi lượt mới chạy: chỉ gộp)
                    kill_tree(PROCS.get(tid))
            elif s == "queued" and t.get("next"):      # chưa chạy: gộp vào yêu cầu đang chờ
                n = t["next"]
                n["text"] = (n.get("text", "") + "\n\n" + text).strip()
                n["files"] = (n.get("files") or []) + files
                if n.get("kind") in ("resume", "timer"):
                    n["kind"] = "urgent"
                if t.pop("hold_timer", None):          # đang chờ giờ hẹn của Claude (không phải Claude hết lượt): chạy ngay
                    t.pop("hold_until", None)
            else:
                t["status"] = "queued"
                t["next"] = {"kind": "answer" if s == "waiting" else "followup", "text": text, "files": files}
        elif action == "mode" and (text == "code") != (t.get("kind") == "code"):
            return {"error": "Tạo task mới để chạy Code Mode" if text == "code"
                    else "Task Code chỉ chạy ở chế độ Code"}
        elif action == "judge":
            t["judge"] = text == "on"                  # Giám sát: áp dụng từ lượt chạy kế tiếp
            if wdir(t).exists():
                write_claude_md(t)
        elif action == "mode" and MODE_ALIAS.get(text, text) in MODES:
            t["judge"] = norm_mode(text) in JUDGE_MODES   # đổi chế độ: Pro/Code tự bật Giám sát, chế độ khác tắt
            t["mode"] = norm_mode(text)                           # áp dụng từ lượt chạy kế tiếp
            write_claude_md(t)
        elif action == "install" and s == "waiting" and t.get("install") and not t.get("installing"):
            t["installing"] = True
            threading.Thread(target=run_install, args=(t,), daemon=True).start()
        elif action == "restore" and t.get("kind") == "code" and s not in ("running", "queued"):
            r = code_restore(t)
            tsave(t)
            return r
        elif action == "pin":
            t["pinned"] = not t.get("pinned")
        elif action == "rename" and text:
            t["title"] = text[:80]
            t["renamed"] = True
        elif action == "open" and text and Path(text).is_dir() and any(
                text in (m.get("dir"), m.get("odir")) for m in t.get("messages", [])):
            open_path(Path(text))
            return {"ok": True}
        elif action == "open":                         # lần xuất gần nhất ra nơi người dùng chỉ định (ổ chung...) -> mở nơi đó
            last = next((m.get("odir") or m["dir"] for m in reversed(t.get("messages", []))
                         if (m.get("odir") or m.get("dir")) and Path(m.get("odir") or m["dir"]).is_dir()), None)
            open_path(Path(last) if last else out_dir(t) if CFG.get("output") and out_dir(t).exists() else tdir(t))
            return {"ok": True}
        elif action == "delete" and s not in ("running", "queued"):
            TASKS.pop(tid, None)
            shutil.rmtree(tdir(t), ignore_errors=True)
            return {"ok": True}
        else:
            return {"error": "Không thực hiện được ở trạng thái này"}
        tsave(t)
    return {"ok": True}


def open_task_file(tid, rel):
    t = TASKS.get(tid)
    if not t or not CFG.get("output"):
        return {"error": "Không tìm thấy"}
    base = out_dir(t).resolve()
    f = (base / rel).resolve()
    if base not in f.parents or not f.exists():
        return {"error": "Không tìm thấy file"}
    open_path(f)
    return {"ok": True}


def new_task(text, mode="balanced", project="", template="", kind="", pdir="", judge=None):
    if not text.strip():
        return {"error": "Chưa nhập yêu cầu"}
    if app_cmd(text)[0]:
        return {"error": f"/{app_cmd(text)[0]} chỉ dùng trong task đang mở"}
    kind = "code" if norm_mode(mode) == "code" or kind == "code" else ""
    if kind == "code" and pdir:                # thư mục dự án có sẵn (tuỳ chọn); không có -> tự tạo mới khi chạy
        p = Path(pdir).expanduser()
        bad = edit_refused(p.resolve()) if p.is_dir() else f"Không thấy thư mục dự án: {pdir}"
        if bad:
            return {"error": bad}
    tid = datetime.datetime.now().strftime("%y%m%d-%H%M%S")
    while tid in TASKS:
        tid += "b"
    t = {"id": tid, "title": re.sub(r"\s+", " ", text.strip())[:50], "text": text.strip(),
         "status": "draft", "created": now(), "created_ts": time.time(), "messages": [],
         "mode": norm_mode(mode), "w2": True}
    if kind == "code":
        t.update(kind="code", pdir=str(Path(pdir).expanduser()) if pdir else "")
    if judge is not None:
        t["judge"] = bool(judge)
    if project and any(p["id"] == project for p in projects()):
        t["project"] = project
    tp = next((x for x in templates() if x["id"] == template), None)
    if tp:
        t["template"] = tp
    (tdir(t) / "input").mkdir(parents=True, exist_ok=True)
    with _tlock:
        TASKS[tid] = t
        tsave(t)
    return {"ok": True, "id": tid}


def submit_task(tid, files):
    t = TASKS.get(tid)
    if not t or t["status"] != "draft":
        return {"error": "Task không hợp lệ"}
    with _tlock:
        files = [f for f in files if (tdir(t) / "input" / f).exists()]
        tmsg(t, "user", t["text"], files=files)
        t["status"] = "queued"
        t["next"] = {"kind": "start", "files": files}
        t["created_ts"] = time.time()
        own = first_line_title(t["text"])
        if own:                                  # người dùng tự đặt tên ở dòng đầu: dùng nguyên, không nhờ model đặt
            t["title"] = own
        else:
            t["titling"] = True
        tsave(t)
    if not own:
        threading.Thread(target=gen_title, args=(t,), daemon=True).start()
    return {"ok": True}


# v16.7 (ý từ deepseek chat-demo): xuất / nhập lịch sử chat thành file ZIP (chat.json + chat.md đọc được + file đính kèm)
CHAT_KEYS = ("title", "text", "created", "finished", "mode", "kind", "messages", "alts", "decisions")


def export_chat(tid):
    import io
    import zipfile
    t = TASKS.get(tid)
    if not t:
        return None, ""
    d = {"maestro_chat": 1, "app": RELEASE, **{k: t[k] for k in CHAT_KEYS if k in t}}
    md = [f"# {t.get('title', '')}", f"Tạo: {t.get('created', '')} · Xuất từ Maestro {RELEASE} lúc {now()}", ""]
    for m in t.get("messages", []):
        if m.get("role") in ("user", "claude"):
            md += [f"## {'Bạn' if m['role'] == 'user' else 'AI'} · {m.get('time', '')}", "", m.get("text", ""), ""]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("chat.json", json.dumps(d, ensure_ascii=False, indent=1))
        z.writestr("chat.md", "\n".join(md))
        inp = tdir(t) / "input"
        if inp.is_dir():
            for f in inp.iterdir():
                if f.is_file() and f.stat().st_size < 50 << 20:
                    z.write(f, "input/" + f.name)
    name = re.sub(r'[\/:*?"<>|\s]+', "_", t.get("title", "chat")).strip("_.")[:50] or "chat"
    return buf.getvalue(), f"Maestro-{name}-{datetime.datetime.now():%Y%m%d}.zip"


def import_chat(data):
    import io
    import zipfile
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        d = json.loads(z.read("chat.json").decode("utf-8"))
    except Exception:
        return {"error": "File không phải bản xuất chat của Maestro (.zip có chat.json)"}
    if not isinstance(d, dict) or not d.get("maestro_chat") or not isinstance(d.get("messages"), list):
        return {"error": "File không phải bản xuất chat của Maestro"}
    tid = datetime.datetime.now().strftime("%y%m%d-%H%M%S")
    while tid in TASKS:
        tid += "b"
    t = {k: d[k] for k in CHAT_KEYS if k in d}
    t["messages"] = [m for m in t["messages"] if isinstance(m, dict) and m.get("role") in ("user", "claude", "work")]
    for m in t["messages"]:                    # lượt làm việc cũ: chỉ còn là lịch sử
        if m.get("role") == "work" and m.get("status") == "running":
            m["status"] = "interrupted"
        m.pop("dir", None), m.pop("odir", None)
    if not isinstance(t.get("alts"), dict):
        t.pop("alts", None)
    t.update(id=tid, title=(str(t.get("title") or "Chat nhập") + " (nhập)")[:80], text=str(t.get("text") or ""),
             status="done", created=t.get("created") or now(), created_ts=time.time(), mode=norm_mode(t.get("mode")),
             w2=True, imported=True, session_started=False)
    if t.get("kind") == "code":
        t["pdir"] = ""
    inp = tdir(t) / "input"
    inp.mkdir(parents=True, exist_ok=True)
    for n in z.namelist():
        if n.startswith("input/") and not n.endswith("/"):
            name = Path(n).name
            if name and name not in (".", ".."):
                (inp / name).write_bytes(z.read(n))
    with _tlock:
        TASKS[tid] = t
        try:                                   # AI chưa từng thấy đoạn chat này: lượt sau mở phiên mới kèm tóm tắt
            t["handover"] = handover_text(t)
        except Exception as e:
            dlog(f"import handover: {e}")
        tsave(t)
    return {"ok": True, "id": tid}
