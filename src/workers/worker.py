# Maestro — workers/worker.py: Lệnh con `worker` / `wait` (Claude gọi): giao việc, ảnh. Worker nào làm do Claude chọn;
# worker lỗi/hết lượt thì status báo lại, Claude quyết (app không tự chọn/chuyển worker).
# Mọi module dùng chung 1 không gian tên (dev: app.py nạp lần lượt; build: ghép thành 1 file),
# nên KHÔNG import chéo giữa các module. Thứ tự nạp: PARTS trong assemble.py.

# Codex: lệnh ghi của kết nối (Google Drive...) cần người duyệt; worker chạy nền không ai duyệt -> bị chặn.
# Chỉ bật tự duyệt khi task cần sửa file Google (cờ --drive / tin nhắn có link Google).
DRIVE_APPROVE = ["-c", 'apps._default.default_tools_approval_mode="approve"']
GOOGLE_LINK = re.compile(r"https?://(?:docs|drive|sheets)\.google\.com/", re.I)


IMG_EXT = (".png", ".jpg", ".jpeg", ".webp", ".gif")


IMG_MAKE = re.compile(r"vẽ|tạo (?:ảnh|hình|asset|icon|banner|keyframe|storyboard|sprite|logo|thumbnail)|render|imagegen|keyframe|"
                      r"sprite|\.png|\.jpe?g|\.webp|minh ho[ạa]|thumbnail|poster|banner|artwork|background|\bbg\b|logo|asset", re.I)
def with_criteria(text, proj):
    """Gửi kèm tiêu chí nghiệm thu (tasks/criteria.md) cho worker ngay từ đầu để tự kiểm trước khi nộp -> ít bị chấm trượt."""
    f = Path(proj) / "tasks" / "criteria.md"
    if os.environ.get("AIO_WATCH") == "0" or not f.is_file() or "TIÊU CHÍ NGHIỆM THU" in text:
        return text                                # Giám sát tắt: đề bài gọn, không gắn tiêu chí (như v1.7)
    return (text + "\n\n---\nTIÊU CHÍ NGHIỆM THU (giám khảo sẽ chấm đúng theo đây — tự kiểm tra từng mục BẮT BUỘC trước khi nộp,"
            " chỉ sửa trong phạm vi việc của bạn):\n" + f.read_text(encoding="utf-8", errors="replace")[:6000])


RESEARCH_RE = re.compile(r"research|tra cứu|tìm hiểu|nghiên cứu|xác minh|khảo sát", re.I)
ITEM_RE = re.compile(r"^\s*(?:[-*•]|\d{1,2}[.)]|[A-H][.)])\s+\S")
RESEARCH_MAX_Q = 6          # việc tra cứu: quá 6 câu hỏi/mục -> trả lại cho Claude tách (Glance 04/12: 11 mục/việc, 8-10 phút, 4 triệu token)
INPUT_HINT = re.compile(r"đính kèm|người dùng gửi|file đầu vào|thư mục input|ảnh mẫu|ảnh gốc|\binput\b", re.I)


def is_research(text):
    return bool(RESEARCH_RE.search((text or "").strip().split("\n", 1)[0]))


def research_items(text):
    """Số câu hỏi/mục cần trả lời của đề tra cứu (bỏ phần Bối cảnh / Ràng buộc / Xong khi)."""
    n, skip = 0, False
    for ln in (text or "").splitlines()[1:]:
        if re.match(r"^\s*#{1,4}\s", ln):
            skip = bool(re.search(r"bối cảnh|ràng buộc|xong khi|tiêu chí", ln, re.I))
            continue
        if not skip and ITEM_RE.match(ln):
            n += 1
    return n


def too_broad(text):
    """Đề tra cứu quá rộng -> lời nhắn cho Claude (rỗng = được)."""
    if not is_research(text):
        return ""
    n = research_items(text)
    if n <= RESEARCH_MAX_Q:
        return ""
    return (f"Đề tra cứu quá rộng ({n} câu hỏi/mục, tối đa {RESEARCH_MAX_Q}): bỏ câu không cần cho yêu cầu của người dùng, "
            "câu tự trả lời nhanh được thì tự tra (WebSearch); phần còn lại tách mỗi chủ đề 1 việc --bg chạy song song rồi giao lại.")


def with_shared(text, proj):
    """Bối cảnh chung của cả lô (tasks/chung.md do Claude viết): mọi worker cùng đọc -> kết quả đồng nhất."""
    f = Path(proj) / "tasks" / "chung.md"
    if not f.is_file() or "BỐI CẢNH CHUNG CỦA CẢ LÔ" in text:
        return text
    return text + "\n\n---\nBỐI CẢNH CHUNG CỦA CẢ LÔ (mọi việc cùng lượt theo đúng phần này):\n" + f.read_text(encoding="utf-8", errors="replace")[:4000]


def latest_v(p):
    p = Path(p).resolve()
    if (p / "status.json").exists():
        return p
    vs = sorted((y for y in p.glob("v*") if y.is_dir() and y.name[1:].isdigit()), key=lambda y: int(y.name[1:]))
    return vs[-1] if vs else p


USE_MAX = 12000           # --use: kết quả việc trước gửi kèm tối đa 12.000 ký tự, dài hơn thì ghi rõ đã cắt + đường dẫn bản đầy đủ


def used_results(dirs, limit=1800):
    """--use work/S1 ...: chờ các việc đó xong rồi lấy thẳng kết quả của chúng (worker trao đổi trực tiếp, Claude không phải chép lại)."""
    out, t0 = [], time.time()
    for d in dirs or []:
        v = latest_v(d)
        while time.time() - t0 < limit and (rjson(v / "status.json", {}) or {}).get("status") in (None, "running"):
            time.sleep(3)
            v = latest_v(d)
        r = v / "result.md"
        txt = r.read_text(encoding="utf-8", errors="replace").strip() if r.is_file() else ""
        st = (rjson(v / "status.json", {}) or {}).get("status", "?")
        body = txt[:USE_MAX] + (f"\n…(đã cắt ở {USE_MAX} ký tự; bản đầy đủ: {r} — đọc file này nếu cần phần sau)"
                                if len(txt) > USE_MAX else "")
        out.append(f"### Kết quả việc {Path(d).name} ({st})\n" + (body or "(không có kết quả)"))
    return "\n\n".join(out)


def sibling_notes(proj, me):
    """Ghi chú (NOTES_F) của các việc khác trong cùng task: worker đọc khi cần, không phải hỏi lại qua Claude."""
    out = []
    for st in (Path(proj) / "work").glob("*/v*/status.json"):
        v = st.parent
        if v.resolve() != Path(me).resolve():
            out.append(str(v / NOTES_F))
    return out[-12:]


EXPORT_SKIP_NAMES = {"TASK.md", "worker.log", "status.json", "result.md", "review.json", "prompt.md", "last.txt"}
NOTES_F = ".maestro_notes.md"      # ghi chú trao đổi giữa worker (chỉ file này ở gốc thư mục việc; không xuất ra kết quả)
EXPORT_SKIP_DIRS = {"_backup"}


GROUP_BY_EXT = [("images", (".png", ".jpg", ".jpeg", ".webp", ".gif", ".psd", ".svg")),
                ("sheets", (".xlsx", ".xls", ".csv")), ("slides", (".pptx",)), ("videos", (".mp4", ".mov", ".webm")),
                ("docs", (".md", ".docx", ".pdf", ".txt", ".html"))]


def export_group(out, group="", files=()):
    """Tên nhóm thư mục kết quả: Claude đặt bằng --group (vd icons, screenshots); không có thì đoán theo tên việc.
    Tên việc chỉ là mã ngắn (R1, S2...): bỏ số đi còn 1-2 ký tự vô nghĩa -> đoán theo loại file (images, docs...)."""
    g = (group or "").strip()
    if not g:
        n = out.name.lower()
        g = ("icons" if re.search(r"icon", n) else "screenshots" if re.search(r"(^|[_-])ss\d|screenshot|banner", n)
             else re.sub(r"([_-]?v\d+|[_-]?\d+)+$", "", out.name) or out.name)
        if len(g) < 3:
            exts = [Path(str(f)).suffix.lower() for f in files]
            g = next((name for name, ext in GROUP_BY_EXT if exts and sum(e in ext for e in exts) * 2 >= len(exts)), "ket_qua")
    return safe_name(g, 40)


def _group_n(g, name):
    """Số thứ tự lần xuất của thư mục nhóm: 'ASO' -> 1, 'ASO_3' -> 3, tên khác -> 0."""
    if name.lower() == g.lower():
        return 1
    m = re.fullmatch(re.escape(g) + r"_(\d+)", name, re.I)
    return int(m.group(1)) if m else 0


def work_root(p):
    """Thư mục nháp của lượt (có .turn). Claude hay cd vào thư mục con (scripts/, code/...): lấy cwd làm gốc thì OUTPUT bị
    tính nhầm thành chính thư mục nháp (bị xoá khi task xong -> mất sản phẩm, v15.6). Ưu tiên AIO_WORK app đặt cho lượt."""
    w = os.environ.get("AIO_WORK")
    if w and (Path(w) / ".turn").is_file():
        return Path(w)
    p = Path(p).absolute()                         # không resolve: giữ dạng đường dẫn như app ghi (so khớp, thay chữ)
    for q in (p, *p.parents):
        if (q / ".turn").is_file():
            return q
        if (q / ".work" / ".turn").is_file():
            return q / ".work"
    return p


def out_root(proj):
    """Thư mục kết quả của task: app đặt AIO_OUT cho lượt (đúng cả task tạo từ bản cũ, nơi nháp là thư mục dữ liệu task
    _AI-Orchestrator/tasks/<id> -> cha của nó KHÔNG phải OUTPUT; v15.7). Không có -> cha của thư mục nháp .work."""
    o = os.environ.get("AIO_OUT")
    return Path(o) if o and (proj.name != ".work" or Path(o) == proj.parent) else proj.parent


def group_dir(proj, g, create=True):
    """Thư mục nhóm của LƯỢT hiện tại (như ChatGPT: mỗi lần xuất 1 thư mục, bản cũ để nguyên): lượt đầu <OUTPUT>/ASO,
    lượt sau (sửa hàng loạt) ASO_2, ASO_3...; các việc trong cùng lượt (kể cả giám khảo tự giao sửa) chung 1 thư mục.
    Có số phiên bản thì Claude đặt luôn trong tên nhóm (NoteTasker-v2.6.8). Lượt = .work/.turn (app ghi mỗi lượt);
    nhóm đã cấp cho lượt nào ghi ở .work/.groups.json (có khoá: nhiều worker chạy song song cùng nhóm không tách 2 thư mục).
    create=False: chỉ tra (None nếu lượt này chưa có)."""
    proj = work_root(proj)
    base = out_root(proj)
    try:
        turn = (proj / ".turn").read_text("utf-8").strip()
    except OSError:
        turn = ""
    reg, lock = proj / ".groups.json", proj / ".groups.lock"
    fd = None
    for _ in range(100):                               # khoá tối đa ~10 giây; khoá bỏ quên (>30 giây) thì gỡ
        try:
            fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            try:
                if time.time() - lock.stat().st_mtime > 30:
                    lock.unlink()
                    continue
            except OSError:
                pass
            time.sleep(0.1)
        except OSError:
            break
    try:
        m = rjson(reg, {}) or {}
        e = m.get(g) or {}
        if e.get("turn") == turn and e.get("dir") and (base / e["dir"]).is_dir():
            return base / e["dir"]
        if not create:
            return None
        ns = [_group_n(g, d.name) for d in base.iterdir() if d.is_dir()] if base.is_dir() else []
        n = max(ns, default=0)
        if not turn and n:                             # chạy ngoài lượt (không có .turn): dùng thư mục mới nhất của nhóm
            name = g if n == 1 else f"{g}_{n}"
        else:
            name = g if n == 0 else f"{g}_{n + 1}"
        (base / name).mkdir(parents=True, exist_ok=True)
        m[g] = {"turn": turn, "dir": name}
        try:
            wjson(reg, m)
        except Exception as ex:
            dlog(f"group_dir {reg}: {ex}")
        return base / name
    finally:
        if fd is not None:
            os.close(fd)
            try:
                lock.unlink()
            except OSError:
                pass


def export_products(st, v, out, proj, group=""):
    """File sản phẩm của việc vừa xong -> chuyển THẲNG ra thư mục kết quả của task, gom theo nhóm và theo lượt:
    <OUTPUT>/<nhóm>, lượt sau <nhóm>_2... (group_dir; mọi việc cùng nhóm trong 1 lượt chung 1 thư mục).
    Lần sửa (vN>1) của cùng việc TRONG CÙNG lượt: bản mới giữ tên file, bản trước chuyển vào <nhóm>/_ban_cu/ (không ghi đè).
    Sổ sách (TASK.md, log, status.json, result.md) ở lại nháp .work, tự dọn khi task xong. Chỉ khi chạy trong task (.work),
    không áp dụng --edit."""
    proj = work_root(proj)
    if (proj.name != ".work" and not os.environ.get("AIO_OUT")) or st.get("status") != "completed" or st.get("edit_dir"):
        return
    files = [f for f in v.rglob("*") if f.is_file() and f.name not in EXPORT_SKIP_NAMES and f != v / NOTES_F and not f.name.startswith("TASK")
             and not (set(f.relative_to(v).parts[:-1]) & EXPORT_SKIP_DIRS)]
    if not files:
        return
    n = int(v.name[1:]) if re.fullmatch(r"v\d+", v.name) else 1
    dst = group_dir(proj, export_group(out, group, files))
    mine = set()                                       # file của chính việc này ở các lần trước (được thay bằng bản sửa)
    for pv in out.glob("v*/status.json"):
        ps = rjson(pv, {}) or {}
        if pv.parent != v and ps.get("export_dir") and Path(ps["export_dir"]) == dst:
            mine |= set(ps.get("files") or [])
    moved = []
    for f in files:
        rel = f.relative_to(v)
        rp = lambda p: str(p.relative_to(dst)).replace("\\", "/")
        t = dst / rel
        if t.exists() and rp(t) not in mine:            # trùng tên với việc khác: thêm tên việc (giữ cả hai)
            t = t.with_name(f"{safe_name(out.name, 40)}_{t.name}")
        if t.exists() and rp(t) in mine:                # bản sửa của chính việc này: bản trước vào _ban_cu, bản mới giữ tên
            k = dst / "_ban_cu" / f"{t.stem}_v{n - 1}{t.suffix}"
            k.parent.mkdir(parents=True, exist_ok=True)
            i = 2
            while k.exists():
                k = k.with_name(f"{t.stem}_v{n - 1}_{i}{t.suffix}")
                i += 1
            try:
                shutil.move(str(t), str(k))
            except Exception as e:
                dlog(f"export_products old {t}: {e}")
        i, base = 2, t
        while t.exists():                               # vẫn trùng: đánh số, không ghi đè
            t = base.with_name(f"{base.stem}_{i}{base.suffix}")
            i += 1
        t.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.move(str(f), str(t))
            moved.append(str(t.relative_to(dst)).replace("\\", "/"))
        except Exception as e:
            dlog(f"export_products {f}: {e}")
    if moved:
        st["export_dir"] = str(dst)
        st["files"] = sorted(moved)


JUDGE_REFS = 3          # số ảnh mẫu tối đa đưa giám khảo so sánh


def judge_refs(proj, v, judged):
    """Ảnh mẫu cho giám khảo (tối đa JUDGE_REFS): ảnh người dùng gửi trong task và bản đã chốt mà đề bài/tiêu chí nhắc tên
    (ưu tiên), rồi tới ảnh người dùng gửi sớm nhất. Bỏ ảnh đánh dấu lỗi (*_danhdau) và chính các file đang chấm."""
    def imgs_in(d, skip=()):
        try:
            return sorted((f for f in d.rglob("*") if f.is_file() and f.suffix.lower() in IMG_EXT
                           and not f.stem.endswith("_danhdau") and not set(f.relative_to(d).parts[:-1]) & set(skip)),
                          key=lambda f: f.stat().st_mtime)
        except Exception:
            return []
    judged = {Path(x).resolve() for x in judged}
    inp = Path(os.environ.get("AIO_INPUT") or proj / "input")
    sent = imgs_in(inp) if inp.is_dir() else []
    done = imgs_in(proj.parent, (".work", "_ban_cu", STORE_NAME)) if proj.name == ".work" else []
    text = " ".join(f.read_text(encoding="utf-8", errors="replace") for f in (v / "TASK.md", proj / "tasks" / "criteria.md")
                    if f.is_file()).lower()
    named = [f for f in sent + done if f.name.lower() in text]
    out = []
    for f in named + sent:
        if f.resolve() not in judged and f not in out:
            out.append(f)
    return out[:JUDGE_REFS]


def auto_judge(st, v, out, proj, want_img):
    """Giám sát bật (có tasks/criteria.md) + việc vẽ vừa xong: giám khảo chấm NGAY các file của việc này (kèm ảnh mẫu), trượt thì app tự giao
    lại worker sửa (tối đa 1 vòng; vẫn trượt thì giữ bản tốt hơn) -> các việc khác vẫn chạy song song, không đợi cả lô xong mới chấm rồi làm lại."""
    crit = proj / "tasks" / "criteria.md"
    if (os.environ.get("AIO_NOJUDGE") or not want_img or st.get("status") != "completed" or not st.get("export_dir")
            or not crit.is_file()):
        return
    brief = next((x.strip().lstrip("#").strip() for x in (v / "TASK.md").read_text(encoding="utf-8", errors="replace").splitlines()
                  if x.strip()), "(không)") if (v / "TASK.md").is_file() else "(không)"
    files = [str(Path(st["export_dir"]) / x) for x in st.get("files") or []] or [st["export_dir"]]
    refs = judge_refs(proj, v, files)            # ảnh mẫu (bảng nhân vật, ảnh game, bản đã chốt) để so "giống", "đúng tỉ lệ"
    cmd = [sys.executable, str(APP), "judge", "--files", *files, "--criteria", str(crit), "--brief", brief[:300],
           "--out", str(out.parent / (out.name + "_cham")), "--rounds", "1"] + (["--refs", *map(str, refs)] if refs else [])
    try:
        p = subprocess.run(cmd, cwd=str(proj), env=dict(os.environ, AIO_NOJUDGE="1"), stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1800, creationflags=NO_WINDOW)
        r = json.loads((p.stdout or "").strip().splitlines()[-1])
    except Exception as e:
        dlog(f"auto_judge {v}: {e}")
        return
    rv = r.get("review") or {}
    st["judge"] = {"overall": rv.get("overall") or r.get("status"), "summary": rv.get("summary") or r.get("error", ""),
                   "review": str(Path(r.get("out_dir", "")) / "review.json"),
                   "fixed": [x for fx in rv.get("auto_fix") or [] for vv in fx.get("files", {}).values() for x in vv],
                   "issues": {Path(str(i.get("file", ""))).name: i.get("issues") for i in rv.get("images") or []
                              if i.get("verdict") != "pass"}}


def edit_refused(p):
    """Thư mục quá rộng/nguy hiểm để cho worker sửa thẳng -> lý do từ chối ('' = được phép)."""
    if not p.is_dir():
        return f"Không thấy thư mục cần sửa: {p}"
    sysd = [Path(os.environ.get(k, "")) for k in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData") if os.environ.get(k)]
    sysd += [Path(x) for x in ("/System", "/Library", "/Applications", "/usr", "/bin", "/etc", "/private")] if not IS_WIN else []
    sysd += [HOME, Path.home() / "AppData", Path.home() / "Library"]
    if too_wide(p):
        return f"Thư mục {p} quá rộng (cả ổ đĩa/thư mục người dùng): chọn đúng thư mục con chứa file cần sửa"
    for d in sysd:
        try:
            d = d.resolve()
        except OSError:
            continue
        if p == d or d in p.parents:
            return f"Không cho sửa thư mục hệ thống/ứng dụng: {p}"
    return ""


SKIP_PARTS = (".work", STORE_NAME, ".git", "node_modules", "__pycache__")


def _files_in(d):
    for f in d.rglob("*"):
        if f.is_file() and not any(x in SKIP_PARTS for x in f.relative_to(d).parts):
            yield f


def backup_dir(src, dst, limit=300 * 2 ** 20):
    """Chép lại thư mục trước khi worker sửa thẳng (để hoàn tác). Quá 300 MB / 3000 file thì bỏ qua."""
    try:
        fs, tot = [], 0
        for f in _files_in(src):
            fs.append(f)
            tot += f.stat().st_size
            if tot > limit or len(fs) > 3000:
                return "bỏ qua (thư mục quá lớn để sao lưu)"
        for f in fs:
            o = dst / f.relative_to(src)
            o.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, o)
        return str(dst)
    except Exception as e:
        return f"lỗi sao lưu: {e}"[:200]


def changed_files(d, backup, since):
    """File worker đã tạo/sửa trong thư mục được sửa (so với bản sao lưu hoặc theo giờ sửa)."""
    out, has_b = [], backup.is_dir()
    try:
        for f in _files_in(d):
            rel = f.relative_to(d)
            b = backup / rel
            if has_b:
                changed = not b.exists() or b.stat().st_size != f.stat().st_size or abs(b.stat().st_mtime - f.stat().st_mtime) > 1
            else:
                changed = f.stat().st_mtime >= since - 1
            if changed:
                out.append(rel.as_posix())
                if len(out) >= 200:
                    break
    except Exception:
        pass
    return sorted(out)


def cmd_worker(argv):
    import argparse
    ap = argparse.ArgumentParser(prog="worker")
    ap.add_argument("worker", choices=["codex"])      # v15: chỉ còn ChatGPT (bỏ hẳn Gemini)
    ap.add_argument("--task", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--model")
    ap.add_argument("--timeout", type=int, default=900)
    ap.add_argument("--vdir")
    ap.add_argument("--hard", action="store_true")
    ap.add_argument("--group", default="", help="nhóm thư mục kết quả (vd icons, screenshots): mọi việc cùng nhóm chung 1 thư mục")
    ap.add_argument("--bg", action="store_true", help="giao xong trả về ngay (worker chạy nền); chờ cả lô bằng lệnh wait")
    ap.add_argument("--drive", action="store_true", help="ChatGPT được tự duyệt lệnh ghi của kết nối Google Drive (sửa thẳng Sheets/Docs/Slides)")
    ap.add_argument("--edit", help="thư mục worker được SỬA TRỰC TIẾP (file của người dùng, thư mục OUTPUT, file Drive đã tải về)")
    ap.add_argument("--use", nargs="+", default=[], help="việc trước (vd work/S1): chờ xong rồi gửi thẳng kết quả của nó cho việc này")
    a = ap.parse_args(argv)
    proj = Path.cwd()
    edit = Path(a.edit).expanduser().resolve() if a.edit else None
    task = Path(a.task).resolve()
    out = Path(a.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    if a.vdir:
        v = Path(a.vdir)
    else:
        n = 1
        while (out / f"v{n}").exists():
            n += 1
        v = out / f"v{n}"
        v.mkdir()
    keep, skip = [], False                          # lệnh giao việc gốc (để giám khảo/app giao lại đúng như cũ khi cần sửa)
    for x in argv:
        if skip:
            skip = False
        elif x == "--vdir":
            skip = True
        elif x != "--bg":
            keep.append(x)
    st = {"worker": a.worker, "model": a.model, "out_dir": str(v), "args": keep,
          "started_ts": time.time()}                # giờ giao việc: app gắn việc vào đúng lượt đã giao (không theo giờ xong)
    broad = "" if os.environ.get("AIO_WCHILD") or not task.exists() else too_broad(task.read_text(encoding="utf-8", errors="replace"))
    if broad:                                       # trả lại ngay (vài giây) thay vì để worker tra 8-10 phút
        st.update(status="failed", error=broad)
        wjson(v / "status.json", st)
        print(json.dumps(st, ensure_ascii=False))
        sys.exit(1)
    wjson(v / "status.json", {**st, "status": "running"})
    if not os.environ.get("AIO_WCHILD"):
        spawn_detached([sys.executable, str(APP), "worker", *argv, "--vdir", str(v)], proj)
        if a.bg:                            # giao nhanh cả lô, chờ 1 lần: wait work/S1 work/S2 ...
            print(json.dumps({**st, "status": "running", "wait": str(out)}, ensure_ascii=False))
            sys.exit(0)
        return wait_status(v, a.timeout + 180 + (1800 if (proj / "tasks" / "criteria.md").is_file() else 0)   # + thời gian tự chấm/sửa
                           + (1800 if a.use else 0) + RAM_WAIT + LAUNCH_GAP)                                  # + chờ việc trước, chờ RAM
    wjson(v / "status.json", {**st, "status": "running", "pid": os.getpid()})   # Hủy task -> dừng được worker này
    use_txt = used_results(a.use) if a.use else ""     # chờ việc trước xong TRƯỚC khi giữ chỗ (máy 1 chỗ không bị kẹt)
    st["_slot"] = str(worker_slot() or "")      # đủ số worker đang chạy trên máy -> chờ tới lượt
    exe = find_bin("codex")
    task_txt = task.read_text(encoding="utf-8") if task.exists() else ""
    want_img = bool(IMG_MAKE.search(task_txt))
    bad_edit = edit_refused(edit) if edit else ""
    if edit and not bad_edit:
        st["edit_dir"] = str(edit)
        st["backup"] = backup_dir(edit, v / "_backup")
    pol = policy_check(a.worker) or ("Người dùng yêu cầu Claude tự làm lượt này (không giao ChatGPT)"
                                      if os.environ.get("AIO_NO_WORKER") else "")   # provider policy / yêu cầu người dùng -> không gọi
    ub = 0 if pol else usage_block(a.worker, fresh=True)
    if bad_edit:
        st.update(status="failed", error=bad_edit)
    elif pol:
        st.update(status="blocked", error=pol)
    elif ub:
        st.update(status="limit", reset=ub, error=("Gói đã dùng gần hết — Maestro tạm dừng AI này để không dùng credit; "
                                                   "dùng lại lúc " + datetime.datetime.fromtimestamp(ub).strftime("%H:%M %d/%m")))
    elif not task.exists():
        st.update(status="failed", error=f"Không thấy {task}")
    elif not exe:
        st.update(status="failed", error="Worker chưa cài")
    else:
        raw_task = task.read_text(encoding="utf-8")
        text = with_shared(with_criteria(raw_task, proj), proj)
        if use_txt:
            text += "\n\n---\nKẾT QUẢ CÁC VIỆC TRƯỚC (dùng thẳng, không tra/làm lại phần đã có):\n" + use_txt
        (v / "TASK.md").write_text(text, encoding="utf-8")
        inp_ = os.environ.get("AIO_INPUT") or str(proj / "input")
        try:
            inp_names = [f.name for f in Path(inp_).iterdir() if f.is_file()]
        except OSError:
            inp_names = []
        use_inp = inp_ in raw_task or bool(INPUT_HINT.search(raw_task)) or any(n_ in raw_task for n_ in inp_names)
        research = is_research(raw_task)
        notes = [] if edit else sibling_notes(proj, v)
        edit_note = (f"Được SỬA TRỰC TIẾP file trong thư mục {edit} (giữ nguyên định dạng, công thức, bố cục; chỉ sửa đúng phần "
                     "yêu cầu; file mới cũng lưu trong thư mục này). KHÔNG sửa/xóa file ở nơi khác. "
                     "Excel/Word/PowerPoint: dùng Python (openpyxl, python-docx, python-pptx); không chuyển đổi định dạng file. "
                     "Câu trả lời cuối: liệt kê từng file đã sửa và đã sửa gì. ") if edit else ""
        end_note = ("Không mở ứng dụng có giao diện (Word, Excel, trình duyệt, điều khiển máy tính) để xem/kiểm tra: kiểm bằng script hoặc "
                    "đọc file (v15.7: mở Word tốn hơn 1 phút mà không kiểm được). Việc viết nội dung: chỉ tạo Word/Excel/PDF khi đề bài yêu cầu "
                    "định dạng đó. Không tạo file báo cáo/tổng kết nếu đề bài không yêu cầu file. Câu trả lời cuối: nếu sản phẩm là văn bản "
                    "thì ghi ĐẦY ĐỦ nội dung sản phẩm (không chỉ tóm tắt); nếu tạo file thì liệt kê file đã tạo.")
        if research:     # tra cứu: trả lời đúng câu hỏi, tra vừa đủ (v16.5: mỗi việc ~50 lượt gọi model vì tra lan sang ý khác)
            end_note += (" Việc tra cứu: chỉ trả lời đúng các câu hỏi trong đề, mỗi ý 1-3 dòng, ghi URL nguồn cho ý quan trọng; tra vừa đủ "
                         "để trả lời (không mở rộng sang câu hỏi khác, không xác minh lặp lại ý đã có nguồn rõ); câu trả lời cuối chính là "
                         "kết quả, không viết file báo cáo trừ khi đề bài yêu cầu file.")
        if notes:
            end_note += (" Dữ kiện mà việc khác cùng lượt có thể cần (tên, phiên bản, đường dẫn, kết luận chính): ghi 1-5 dòng vào file "
                         f"{NOTES_F} trong thư mục hiện tại. Ghi chú của các việc khác (có thể chưa có; chỉ đọc khi cần): " + "; ".join(notes) + ".")
        drive_note = ("Được sửa TRỰC TIẾP file Google (Sheets/Docs/Slides) bằng kết nối Google Drive của bạn: chỉ sửa đúng file/link "
                      "trong yêu cầu, không xoá/di chuyển/chia sẻ file, không dùng kết nối khác (Gmail, Calendar...). Đọc lại sau khi sửa "
                      "để kiểm tra. Không có kết nối Google Drive thì nói rõ, không làm cách khác. ") if a.drive else ""
        prompt = (drive_note + f"Thực hiện đúng yêu cầu trong {v / 'TASK.md'}. " + (f"File đầu vào (chỉ đọc): {inp_}. " if use_inp else "")
                  + (edit_note or "Ghi mọi file kết quả vào thư mục hiện tại. ") + end_note)
        cmd = [exe, "exec", "--skip-git-repo-check", *CODEX_SANDBOX, "-C", str(edit or v),
               "--output-last-message", str(v / "result.md")]
        mods, eff = pick_model("codex", os.environ.get("AIO_MODE", "balanced"), os.environ.get("AIO_HARD") == "1")
        mods, eff = gpt_pick(mods, eff, os.environ.get("AIO_GPT_PICK", ""))   # người dùng nâng/hạ model ChatGPT
        mods = [a.model] if a.model else list(mods)
        base_cmd = cmd + ["-c", f'model_reasoning_effort="{eff}"'] + (DRIVE_APPROVE if a.drive else [])
        cands = [base_cmd + ["-m", m_, prompt] for m_ in mods] + [base_cmd + [prompt]]   # model không dùng được -> thử model kế, cuối cùng mặc định
        cmd = cands[0]
        cwd = edit or v                 # Codex chỉ được ghi trong thư mục làm việc của nó (sandbox)
        t0 = time.time()
        st["t0"] = t0
        for i_, cmd in enumerate(cands):
            code, so, se, to = run_limited(cmd, cwd, a.timeout)
            if to:
                break
            low_ = (so + se).lower()
            if code != 0 and BLOCK_RE.search((se + so)[-4000:]):
                break                           # hãng báo khoá/vi phạm: không thử model khác
            bad_flag = code != 0 and ("flag provided but not defined" in low_ or "unknown flag" in low_ or "unknown option" in low_)
            bad_model = code != 0 and not bad_flag and "model" in low_ and any(k in low_ for k in (
                "not found", "not supported", "does not exist", "invalid", "unknown", "not available", "no access"))
            if bad_flag and i_ < len(cands) - 1:
                continue
            if bad_model:                       # nhớ model không dùng được để lần sau không thử lại (đỡ chậm)
                um = next((cmd[j + 1] for j in range(len(cmd) - 1) if cmd[j] in ("-m", "--model")), None)
                if um:
                    mark_bad_model(a.worker, um)
            if not bad_model or i_ == len(cands) - 1:
                break
        st["model"] = next((cmd[j + 1] for j in range(len(cmd) - 1) if cmd[j] in ("-m", "--model")), "mặc định")
        if any(k in (so + se).lower() for k in ("approaching", "less than half", "remaining", "% of your")) and "limit" in (so + se).lower():
            note_warn(a.worker, se + so)
        st.update(seconds=round(time.time() - t0), exit_code=code)
        (v / "worker.log").write_text(f"--- stdout ---\n{so}\n--- stderr ---\n{se}\n", encoding="utf-8")
        res = v / "result.md"
        pb = policy_hit(a.worker, se[-3000:] + "\n" + so[-3000:]) if code != 0 else ""
        if pb:                                 # hãng báo khoá/vi phạm: ngắt AI này, không thử lại
            st.update(status="blocked", error=pb)
        elif to:
            st.update(status="timeout", error=f"Quá {a.timeout}s")
        elif code != 0 and is_limit(se[-1500:] + "\n" + so[-1500:]):
            lm = note_limit(a.worker, se + "\n" + so)
            st.update(status="limit", reset=lm["until"], error="Worker hết hạn mức, dùng lại lúc " +
                      datetime.datetime.fromtimestamp(lm["until"]).strftime("%H:%M") + ("" if lm["known"] else " (ước tính)")
                      + ": " + (se or so).strip()[-300:])
        elif code != 0:
            st.update(status="failed", error=(se or so).strip()[-500:])
        elif not res.exists() or not res.read_text(encoding="utf-8").strip():
            st.update(status="failed", error="Worker không trả kết quả")
        else:
            st["status"] = "completed"
    st["files"] = sorted(str(f.relative_to(v)).replace("\\", "/") for f in v.rglob("*")
                         if f.is_file() and f.name not in ("TASK.md", "worker.log", "status.json", "result.md")
                         and f != v / NOTES_F
                         and "_backup" not in f.relative_to(v).parts)
    if edit and st.get("edit_dir"):
        st["edited"] = changed_files(edit, v / "_backup", st.get("t0", 0))
    st.pop("t0", None)
    slot = st.pop("_slot", "")
    export_products(st, v, out, proj, a.group)          # chuyển file sản phẩm ra thư mục kết quả
    judging = not os.environ.get("AIO_NOJUDGE") and want_img and st.get("status") == "completed" \
        and bool(st.get("export_dir")) and (proj / "tasks" / "criteria.md").is_file()
    wjson(v / "status.json", {**st, "status": "running", "phase": "đang chấm"} if judging else st)   # người chờ (wait) đợi chấm xong
    if slot:                                   # nhả chỗ trước khi chấm: việc sửa do giám khảo giao cần chỗ chạy (máy 1 chỗ)
        Path(slot).unlink(missing_ok=True)
    auto_judge(st, v, out, proj, want_img)     # chấm ngay việc này (không đợi cả lô), trượt thì app tự giao sửa
    wjson(v / "status.json", st)
    print(json.dumps(st, ensure_ascii=False))
    sys.exit(0 if st["status"] == "completed" else 1)


DEAD_CHECK = 10            # giây giữa 2 lần xem tiến trình tranh luận còn sống không
_miss = {}


def debate_dead(v, st):
    """Tranh luận ghi "running" nhưng tiến trình đã chết (tắt đột ngột, không khởi động được) -> báo lỗi ngay, không chờ tới hết giờ.
    Phải mất 3 lần liền mới tính là chết (máy bận: tasklist có thể trả lời chậm)."""
    if st.get("worker") != "debate" or st.get("status") != "running":
        return st
    at, n = _miss.get(str(v), (time.time(), 0))
    if time.time() - at >= DEAD_CHECK:
        gone = not pid_alive(st["pid"]) if st.get("pid") else time.time() - (st.get("started_ts") or 0) > 60
        at, n = time.time(), n + 1 if gone else 0
    _miss[str(v)] = (at, n)
    if n < 3:
        return st
    st = rjson(Path(v) / "status.json", {}) or st            # vừa xong đúng lúc kiểm: giữ kết quả thật
    if st.get("status") == "running":
        st.update(status="failed", error="Tranh luận bị dừng đột ngột, chạy lại lệnh debate")
        wjson(Path(v) / "status.json", st)
    return st


def wait_status(v, limit=1200):
    """Chờ worker (đang chạy tách rời) xong, in status và trả mã thoát như khi chạy trực tiếp."""
    v = Path(v)
    t0 = time.time()
    st = {}
    while time.time() - t0 < limit:
        st = debate_dead(v, rjson(v / "status.json", {}) or {})
        if st.get("status") not in (None, "running"):
            break
        time.sleep(2)
    else:
        st = {**st, "status": "timeout", "error": "Chờ worker quá lâu"}
    print(json.dumps(with_result(v, st), ensure_ascii=False))
    sys.exit(0 if st.get("status") == "completed" else 1)


RESULT_INLINE = 4000       # câu trả lời của worker in thẳng trong kết quả lệnh -> Claude khỏi mở thêm file (đỡ token, đỡ thời gian)


def with_result(v, st):
    r = Path(v) / "result.md"
    if st.get("status") in (None, "running") or not r.is_file():
        return st
    txt = r.read_text(encoding="utf-8", errors="replace").strip()
    n = 20000 if st.get("worker") == "debate" else RESULT_INLINE      # tranh luận: Claude cần đọc đủ 6 phương án + điểm
    return {**st, "result": txt[:n] + (f"\n…(còn tiếp: {r})" if len(txt) > n else "")}


def cmd_wait(argv):
    """wait [--any] <thư mục> [thư mục ...] [giây]: chờ (cả lô) worker đang chạy xong rồi in kết quả từng cái.
    --any: trả về ngay khi có thêm ít nhất 1 việc (đang chạy lúc gọi) xong — Claude xử lý việc đó trong lúc các việc khác chạy tiếp."""
    limit = next((int(x) for x in argv if x.isdigit()), 3000 if Path("tasks/criteria.md").is_file() else 1500)   # có tự chấm/sửa: chờ lâu hơn
    any_ = "--any" in argv
    dirs = []
    for x in argv:
        if x.isdigit() or x == "--any":
            continue
        p = Path(x).resolve()
        if not (p / "status.json").exists():
            vs = sorted((y for y in p.glob("v*") if y.is_dir() and y.name[1:].isdigit()), key=lambda y: int(y.name[1:]))
            p = vs[-1] if vs else p
        dirs.append(p)
    if len(dirs) == 1:
        wait_status(dirs[0], limit)
    run_ = lambda x: x.get("status") in (None, "running")
    t0, out, first = time.time(), {}, None
    while time.time() - t0 < limit:
        out = {str(p): debate_dead(p, rjson(p / "status.json", {}) or {}) for p in dirs}
        if first is None:
            first = {k for k, x in out.items() if run_(x)}     # việc đang chạy lúc gọi (--any chờ 1 trong số này xong)
        if not any(run_(x) for x in out.values()) or (any_ and any(not run_(out[k]) for k in first)):
            break
        time.sleep(3)
    res = [{"dir": k, **{kk: vv for kk, vv in with_result(k, x).items() if kk in ("status", "worker", "model", "error", "files", "edited", "via",
                                                                                   "seconds", "result")}}
           for k, x in out.items()]
    print(json.dumps(res, ensure_ascii=False))
    ok = [x for x in res if not run_(x)] if any_ else res          # --any: chỉ xét việc đã xong (việc còn chạy không tính lỗi)
    sys.exit(0 if ok and all(x.get("status") == "completed" for x in ok) else 1)
