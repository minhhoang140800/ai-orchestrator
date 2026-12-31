# Maestro — workers/debate.py: Lệnh con `debate` (skill /debate): Claude và ChatGPT tranh luận NGANG HÀNG, app chia lượt.
# Vòng 1 làm riêng (không thấy bài nhau, tránh hùa theo) -> vòng 2 phản biện chéo, chốt 3 phương án -> vòng 3 chấm giấu tên.
# Ý tham khảo: karpathy/llm-council (chấm giấu tên); bỏ vai "chủ tọa" vì không để 1 AI ra lệnh. Nghiên cứu: tranh luận tự do
# nhiều vòng dễ hùa theo nhau -> chỉ 1 vòng phản biện.
# Mọi module dùng chung 1 không gian tên (dev: app.py nạp lần lượt; build: ghép thành 1 file),
# nên KHÔNG import chéo giữa các module. Thứ tự nạp: PARTS trong assemble.py.

DEBATE_AIS = {"claude": "Claude", "codex": "ChatGPT"}
DEBATE_FINAL = "## PHƯƠNG ÁN CHỐT"
DEBATE_CRIT = ("NỔI BẬT", "MỚI", "CĂN CỨ", "KHẢ THI")
DEBATE_BRIEF_MAX = 30000
DEBATE_WORDS = 900          # đo trên đề thật: thời gian chủ yếu là lúc VIẾT bài; giới hạn chữ giảm vòng 1 của Claude từ 142 còn 62 giây (cùng mức nghĩ)

DEBATE_BASE = """Bạn là một trong hai thành viên NGANG HÀNG của nhóm (không ai là sếp), cùng giải quyết đề bài dưới đây.
Trả lời bằng ngôn ngữ của đề bài. Chỉ dùng thông tin trong đề bài và hiểu biết của bạn; không đọc file, không chạy lệnh, không bịa số liệu.
Nói rõ đâu là số liệu, đâu là suy đoán. Chỉ xuất nội dung được yêu cầu. Chỉ dùng dấu gạch ngang ngắn (-).

=== ĐỀ BÀI ===
{brief}
=== HẾT ĐỀ BÀI ===

"""
DEBATE_CAP = f"\n\nGIỚI HẠN ĐỘ DÀI: cả bài tối đa {DEBATE_WORDS} từ. Nói thẳng ý, không nhắc lại đề bài; vẫn phải đủ mọi mục và chi tiết cần để làm."
DEBATE_R1 = """VÒNG 1 - LÀM RIÊNG (người kia cũng đang làm, chưa ai thấy bài của ai).
1. HƯỚNG ĐI: tối đa 3 câu, theo bạn nên đi về đâu và vì sao.
2. Các phương án: đúng số lượng đề bài yêu cầu, tối đa 6; đề bài không nói thì 5. Mỗi phương án: tên, mô tả đủ cụ thể để làm được ngay,
   vì sao hiệu quả, dựa trên số liệu nào hay chỉ là suy đoán.
Ít nhất 1/3 số phương án phải đi hướng khác hẳn những gì đề bài đã có. Tránh ý ai cũng nghĩ ra ngay và biến thể nhẹ của cái cũ.""" + DEBATE_CAP
DEBATE_R2 = """VÒNG 2 - PHẢN BIỆN CHÉO.
Bài vòng 1 của bạn:
<<<
{mine}
>>>
Bài vòng 1 của người kia:
<<<
{other}
>>>
Viết đúng 4 mục, giữ nguyên tiêu đề:
## MỔ XẺ
Từng phương án của người kia, 1-2 câu: chỗ nhạt, chỗ sai với số liệu, chỗ khó hiểu, chỗ khó làm. Không khen xã giao.
## TỰ PHẢN BIỆN
Phương án nào của bạn yếu nhất, bỏ hẳn phương án nào.
## ĐIỀU TÔI ĐỔI Ý
Đổi gì sau khi đọc bài kia; không đổi thì nói rõ vì sao. Không đồng ý cho xong.
{final}
Đúng 3 phương án tốt nhất sau tranh luận, đánh số ### 1, ### 2, ### 3, viết lại đầy đủ và mạnh hơn. Được lấy hoặc lai ý của người kia
(ghi "Nguồn: ..." theo tên phương án, không ghi tên AI).""" + DEBATE_CAP
DEBATE_R3 = """VÒNG 3 - CHẤM GIẤU TÊN.
Hai bộ phương án chốt, đã giấu tên tác giả:
<<<BỘ X
{x}
>>>
<<<BỘ Y
{y}
>>>
Gọi các phương án là X1, X2, X3, Y1, Y2, Y3. Chấm mỗi phương án 1-10 theo: NỔI BẬT (gây chú ý, đáng làm), MỚI (khác cái đã có),
CĂN CỨ (khớp số liệu, ràng buộc của đề bài), KHẢ THI (dễ làm). Chấm thẳng tay, dùng cả thang điểm.
Mỗi phương án đúng 1 dòng theo mẫu, dòng dưới là 1 câu lý do:
X1 | <tên> | NỔI BẬT=.. MỚI=.. CĂN CỨ=.. KHẢ THI=..
Cuối cùng 1 dòng: PHẢN ĐỐI MẠNH NHẤT: <mã> - <vì sao>"""


def debate_scores(txt):
    """'X1 | tên | NỔI BẬT=8 MỚI=7 CĂN CỨ=6 KHẢ THI=9' -> {"X1": (tên, tổng /40)}."""
    out = {}
    pat = r"\b([XY][123])\b\W*\|\s*(.+?)\s*\|\W*" + r"\D+?".join(c + r"\W*(\d+)" for c in DEBATE_CRIT)
    for m in re.finditer(pat, txt or ""):
        out.setdefault(m[1], (m[2].strip("* "), sum(min(10, int(m[i])) for i in range(3, 7))))
    return out


def debate_call(ai, prompt, box, mode, timeout=900):
    """1 lượt nói của 1 AI, không công cụ -> (chữ, lỗi). Prompt đi qua stdin (dài hơn giới hạn dòng lệnh Windows)."""
    pol = policy_check(ai)
    if pol:
        return "", pol
    exe = find_bin(AIS[ai]["bin"])
    if not exe:
        return "", f"Chưa cài {DEBATE_AIS[ai]}"
    ub = usage_block(ai, fresh=ai == "codex")                   # chỉ dùng trong gói, như lượt thường
    if ub:
        return "", f"{DEBATE_AIS[ai]} gần hết hạn mức, dùng lại lúc " + datetime.datetime.fromtimestamp(ub).strftime("%H:%M %d/%m")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE_CODE_", "CLAUDECODE", "AIO_"))}
    last = box / f"last_{ai}.txt"
    if ai == "claude":
        env["CLAUDE_CODE_EFFORT_LEVEL"] = "medium"       # đo trên đề thật: vòng 1 còn 142 giây thay vì 192, vẫn đủ ý
        cmds = [[exe, "-p", "--tools", "", "--output-format", "text", "--model", m] for m in (CLAUDE_IDS["opus"], "opus")]
    else:
        mods, eff = pick_model("codex", mode, True)             # việc cần nghĩ: model mạnh nhất, không được thì về Sol
        base = [exe, "exec", "--skip-git-repo-check", "--sandbox", "read-only", "-C", str(box), "-o", str(last), "-c", f'model_reasoning_effort="{eff}"']
        cmds = [base + ["-m", m, "-"] for m in mods] + [base + ["-"]]
    err = ""
    for cmd in cmds:
        last.unlink(missing_ok=True)
        rc, so, se, to = run_limited(cmd, box, timeout, env=env, inp=prompt)
        txt = (so if ai == "claude" else last.read_text("utf-8", "replace") if last.is_file() else "").strip()
        if rc == 0 and txt:
            return txt, ""
        raw = (se or "")[-2000:] + "\n" + (so or "")[-2000:]
        pb = policy_hit(ai, raw)
        if pb:
            return "", pb
        if to:
            return "", f"{DEBATE_AIS[ai]} trả lời quá {timeout // 60} phút"
        if is_limit(raw):
            lm = note_limit(ai, raw)
            return "", f"{DEBATE_AIS[ai]} hết hạn mức, dùng lại lúc " + datetime.datetime.fromtimestamp(lm["until"]).strftime("%H:%M")
        err = f"{DEBATE_AIS[ai]} lỗi: " + (raw.strip()[-300:] or "không trả lời")
        if "model" not in raw.lower():
            break
    return "", err


def debate_run(brief, v, mode, call=debate_call, progress=lambda s: None):
    """Chạy 3 vòng -> (kết quả markdown, lỗi). Mỗi vòng 2 AI chạy song song; 1 bên lỗi thì dừng (không giả làm bên kia)."""
    import concurrent.futures
    import random
    import tempfile
    box = Path(tempfile.mkdtemp(prefix="maestro-debate-"))       # thư mục trống: không dính CLAUDE.md, file của task
    base = DEBATE_BASE.format(brief=brief)
    ais = list(DEBATE_AIS)

    def both(n, prompts):
        with concurrent.futures.ThreadPoolExecutor(2) as ex:
            fs = {a: ex.submit(call, a, base + prompts[a], box, mode) for a in ais}
            rs = {a: f.result() for a, f in fs.items()}
        for a, (txt, _) in rs.items():
            (v / f"vong{n}_{a}.md").write_text(txt, encoding="utf-8")
        return {a: r[0] for a, r in rs.items()}, "; ".join(r[1] for r in rs.values() if r[1])

    try:
        progress("vòng 1/3: mỗi bên tự nghĩ riêng")
        r1, err = both(1, {a: DEBATE_R1 for a in ais})
        if err:
            return "", err
        progress("vòng 2/3: phản biện chéo")
        r2, err = both(2, {a: DEBATE_R2.format(mine=r1[a], other=r1[b], final=DEBATE_FINAL) for a, b in (ais, ais[::-1])})
        if err:
            return "", err
        fin = {a: (r2[a].split(DEBATE_FINAL, 1)[1] if DEBATE_FINAL in r2[a] else r2[a]).strip() for a in ais}
        x, y = random.sample(ais, 2)                              # bên nào là X đổi ngẫu nhiên mỗi lần
        progress("vòng 3/3: chấm giấu tên")
        r3, err = both(3, {a: DEBATE_R3.format(x=fin[x], y=fin[y]) for a in ais})
        if err:
            return "", err
    finally:
        shutil.rmtree(box, ignore_errors=True)
    sc = {a: debate_scores(r3[a]) for a in ais}
    rows = []
    for k in ("X1", "X2", "X3", "Y1", "Y2", "Y3"):
        own = x if k[0] == "X" else y
        oth = y if own == x else x
        s_own, s_oth = sc[own].get(k), sc[oth].get(k)
        if s_own and s_oth:
            rows.append((s_own[1] + s_oth[1], s_oth[1], k, s_oth[0], DEBATE_AIS[own], s_own[1]))
    rows.sort(reverse=True)
    tb = ("| Hạng | Mã | Phương án | Bên chốt | Bên kia chấm /40 | Tự chấm /40 | Tổng /80 |\n|---|---|---|---|---|---|---|\n" + "\n".join(
        f"| {i} | {r[2]} | {r[3]} | {r[4]} | {r[1]} | {r[5]} | {r[0]} |" for i, r in enumerate(rows, 1))
          if len(rows) == 6 else "(Không đọc đủ điểm của hai bên: xem phần chấm bên dưới, không tự suy ra thứ hạng.)")
    res = [f"# Kết quả tranh luận\n\n{tb}\n\nĐiểm là ý kiến của AI, mỗi bên có thể nhận ra bài mình; chưa phải kết quả thử thật."]
    for tag, a in (("X", x), ("Y", y)):
        res.append(f"# Bộ {tag} ({DEBATE_AIS[a]} chốt)\n\n{fin[a]}")
    res += [f"# {DEBATE_AIS[a]} chấm\n\n{r3[a]}" for a in ais]
    res += [f"# {DEBATE_AIS[a]} phản biện\n\n{r2[a].split(DEBATE_FINAL, 1)[0].strip()}" for a in ais]
    (v / "tranh_luan_day_du.md").write_text("\n\n---\n\n".join(res + [f"# Vòng 1 - {DEBATE_AIS[a]} làm riêng\n\n{r1[a]}" for a in ais]), encoding="utf-8")
    return "\n\n".join(res), ""


def cmd_debate(argv):
    import argparse
    ap = argparse.ArgumentParser(prog="debate")
    ap.add_argument("--task", required=True, help="đề bài chung cho hai bên, vd tasks/D1.md")
    ap.add_argument("--out", required=True, help="vd work/D1")
    ap.add_argument("--vdir")
    a = ap.parse_args(argv)
    task, out = Path(a.task).resolve(), Path(a.out).resolve()
    if a.vdir:
        v = Path(a.vdir)
    else:
        out.mkdir(parents=True, exist_ok=True)
        n = 1
        while (out / f"v{n}").exists():
            n += 1
        v = out / f"v{n}"
        v.mkdir()
    st = {"worker": "debate", "model": "", "out_dir": str(v), "started_ts": time.time()}
    if a.vdir:
        st["started_ts"] = (rjson(v / "status.json", {}) or {}).get("started_ts") or st["started_ts"]

    def title(s):
        (v / "TASK.md").write_text(f"Tranh luận {s}\n", encoding="utf-8")       # dòng hiện trong thẻ "Đang làm"
    brief = task.read_text("utf-8", "replace").strip() if task.is_file() else ""
    bad = (f"Không thấy đề bài {task}" if not brief else f"Đề bài quá dài ({len(brief)} ký tự, tối đa {DEBATE_BRIEF_MAX}): rút gọn số liệu"
           if len(brief) > DEBATE_BRIEF_MAX else "Người dùng yêu cầu Claude tự làm lượt này (không giao ChatGPT)" if os.environ.get("AIO_NO_WORKER") else "")
    if bad:
        title("")
        st.update(status="failed", error=bad)
        wjson(v / "status.json", st)
        print(json.dumps(st, ensure_ascii=False))
        sys.exit(1)
    if not a.vdir:                       # chạy tách rời như worker: phiên Claude bị ngắt thì tranh luận vẫn chạy tiếp (lệnh wait nối lại)
        title("vòng 1/3")
        wjson(v / "status.json", {**st, "status": "running"})
        spawn_detached([sys.executable, str(APP), "debate", *argv, "--vdir", str(v)], Path.cwd())
        return wait_status(v, 3 * 900 + 120)
    wjson(v / "status.json", {**st, "status": "running", "pid": os.getpid()})
    t0 = time.time()
    try:
        res, err = debate_run(brief, v, os.environ.get("AIO_MODE", "balanced"), progress=title)
        if not err:
            (v / "result.md").write_text(res, encoding="utf-8")
    except Exception as e:
        res, err = "", f"{type(e).__name__}: {e}"
    title("3 vòng" if not err else "bị dừng")
    st["seconds"] = round(time.time() - t0)
    if err:
        st.update(status="failed", error=err)
    else:
        st["status"] = "completed"
        try:                             # bản đầy đủ 3 vòng: để người dùng đọc lại
            d = group_dir(Path.cwd(), "Tranh luận")
            if d:
                full, i = (v / "tranh_luan_day_du.md").read_bytes(), 1
                while True:              # "xb": 2 cuộc tranh luận xong cùng lúc không đè file của nhau
                    f, i = Path(d) / f"Tranh luận đầy đủ{f' {i}' if i > 1 else ''}.md", i + 1
                    try:
                        with open(f, "xb") as h:
                            h.write(full)
                        break
                    except FileExistsError:
                        pass
                st["export"] = str(f)
        except Exception as e:
            dlog(f"debate export: {e}")
    wjson(v / "status.json", st)
