"""Bộ test tự động của Maestro (chỉ Python standard library, không gọi AI thật, không tốn hạn mức).

    python -m unittest discover -s src/tests -v

Kiểm tra: ghép module đúng thứ tự (= 1 file như bản build), lễ tân, ghi JSON song song, hướng dẫn cho AI theo
mọi chế độ (kể cả đường dẫn Windows có dấu \\), bộ nhớ người dùng, giám khảo, và app khởi động trả API.
"""
import ast
import builtins
import io
import json
import shutil
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

SRC = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SRC))
import assemble  # noqa: E402

_TMP = tempfile.mkdtemp(prefix="maestro-test-")
os.environ["AIO_HOME"] = _TMP
os.environ["AIO_NO_BROWSER"] = "1"
for _k in ("AIO_WORK", "AIO_OUT", "AIO_INPUT", "AIO_MODE", "AIO_HARD", "AIO_WATCH", "AIO_SOLO"):   # chạy test trong 1 lượt Maestro:
    os.environ.pop(_k, None)                                                                     # không lẫn biến của lượt đó


def load():
    """Nạp toàn bộ module vào 1 không gian tên (như app.py khi chạy), không chạy điểm vào."""
    ns = {"__name__": "maestro_test", "__file__": str(SRC / "app.py")}
    for p in assemble.PARTS:
        exec(compile((SRC / p).read_text(encoding="utf-8"), str(SRC / p), "exec"), ns)
    ns["CFG"] = ns["load_cfg"]()
    out = Path(_TMP) / "out"
    out.mkdir(exist_ok=True)
    ns["CFG"]["output"] = str(out)
    ns["set_store"]()
    return ns


NS = load()
NS["codex_usage_live"] = lambda *a, **k: None      # test không gọi Codex thật


def module_level_loads(tree):
    """(dòng, tên) được dùng NGAY lúc nạp nhưng chưa định nghĩa ở phía trên -> ghép sai thứ tự."""
    defined, bad = set(dir(builtins)) | {"__file__", "__name__"}, []

    class V(ast.NodeVisitor):
        def __init__(s):
            s.loads = []

        def visit_Name(s, n):
            if isinstance(n.ctx, ast.Load):
                s.loads.append(n.id)

        def visit_FunctionDef(s, n):
            for d in n.decorator_list + n.args.defaults + [x for x in n.args.kw_defaults if x]:
                s.visit(d)

        visit_AsyncFunctionDef = visit_FunctionDef

        def visit_Lambda(s, n):
            for d in n.args.defaults:
                s.visit(d)

        def _comp(s, n):
            v = V()
            for c in ast.iter_child_nodes(n):
                v.visit(c)
            tg = {x.id for g in n.generators for x in ast.walk(g.target) if isinstance(x, ast.Name)}
            s.loads += [x for x in v.loads if x not in tg]

        visit_ListComp = visit_SetComp = visit_GeneratorExp = visit_DictComp = _comp

    for n in tree.body:
        v = V()
        if isinstance(n, ast.ClassDef):
            for b in n.bases + n.decorator_list + n.body:
                v.visit(b)
        elif not isinstance(n, ast.If):
            v.visit(n)
        new = {n.name} if isinstance(n, (ast.FunctionDef, ast.ClassDef)) else {
            x.id for x in ast.walk(n) if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Store)} | {
            (a.asname or a.name).split(".")[0] for x in ast.walk(n) if isinstance(x, (ast.Import, ast.ImportFrom)) for a in x.names}
        bad += [(n.lineno, x) for x in v.loads if x not in defined and x not in new]
        defined |= new
    return bad


class Assembly(unittest.TestCase):
    def test_compiles_and_order(self):
        code = assemble.assemble()
        tree = ast.parse(code)
        self.assertEqual(module_level_loads(tree), [])

    def test_each_name_defined_once(self):
        seen = {}
        for p in assemble.PARTS:
            for n in ast.parse((SRC / p).read_text(encoding="utf-8")).body:
                if isinstance(n, (ast.FunctionDef, ast.ClassDef)):
                    self.assertNotIn(n.name, seen, f"{n.name} có ở cả {seen.get(n.name)} và {p}")
                    seen[n.name] = p

    def test_no_cross_imports(self):
        mods = {Path(p).stem for p in assemble.PARTS} | {"core", "providers", "workers", "features", "web"}
        for p in assemble.PARTS:
            for n in ast.walk(ast.parse((SRC / p).read_text(encoding="utf-8"))):
                if isinstance(n, (ast.Import, ast.ImportFrom)):
                    names = [n.module or ""] if isinstance(n, ast.ImportFrom) else [a.name for a in n.names]
                    self.assertFalse(any(x.split(".")[0] in mods for x in names), f"{p} import module nội bộ")

    def test_build_placeholders_once(self):
        code = assemble.assemble()
        for k in ('UI_B64 = ""', 'LEARN_MD = ""', 'LEARN_FORM = ""', 'FONTS_B64 = ""', 'ICO_B64 = ""',
                  'RELEASE = "dev"', 'VERSION = "dev"', 'UPDATE_BASE = ""'):
            self.assertEqual(code.count(k), 1, k)
        self.assertTrue(code.rstrip().endswith('serve(background="--background" in sys.argv)'))


class Router(unittest.TestCase):
    @staticmethod
    def r(q):
        return NS["route"]({"session_started": True}, {"kind": "followup", "text": q})

    def test_questions(self):
        for q in ("có thể làm cách 2 được không", "làm thế nào để dùng trên điện thoại", "tại sao task chậm?"):
            self.assertEqual(self.r(q), "ask", q)

    def test_requests(self):
        for q in ("làm đi", "sửa lỗi đăng nhập và phát hành bản mới", "tạo 5 ảnh banner 1080x1080"):
            self.assertNotEqual(self.r(q), "ask", q)

    def test_big_question_full(self):
        self.assertEqual(self.r("research và so sánh 3 công cụ nén ảnh?"), "full")


class Store(unittest.TestCase):
    def test_wjson_parallel(self):
        f = Path(_TMP) / "par.json"
        errs = []

        def w(i):
            try:
                for k in range(30):
                    NS["wjson"](f, {"i": i, "k": k})
            except Exception as e:
                errs.append(e)
        ts = [threading.Thread(target=w, args=(i,)) for i in range(6)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(errs, [])
        self.assertIn("i", json.loads(f.read_text(encoding="utf-8")))


class Prompts(unittest.TestCase):
    def _md(self, mode, text="Viết 3 tiêu đề quảng cáo", **kw):
        r = NS["new_task"](text, mode=mode, **kw)
        t = NS["TASKS"][r["id"]]
        t.update(kw.get("extra", {}))
        NS["write_claude_md"](t)
        return t, (NS["wdir"](t) / NS["md_name"](t)).read_text(encoding="utf-8")

    def test_all_modes(self):
        for m in ("pro", "balanced", "turbo", "eco", "code"):
            t, md = self._md(m)
            self.assertIn("## Hướng dẫn của người dùng", md, m)
            for gone in ("## Hỏi / nghiên cứu", "## Tốc độ", "## Chia việc", "## Kết thúc mỗi lượt", "## Ghi lại", "## Ảnh & storyboard",
                         "## Hướng dẫn thêm"):
                self.assertNotIn(gone, md, m)          # v12.5: chỉ giữ các luật người dùng chọn
            self.assertLess(len(md), 14000, m)

    def test_kept_sections_only(self):
        _, md = self._md("balanced", text="Cho tôi idea, mỗi loại vào 1 Concept Board")
        for keep in ("## Hướng dẫn của người dùng", "## Vai trò", "## Thư mục", "## Worker", "## Nghiệm thu", "## Chế độ:",
                     "## Hỏi người dùng giữa chừng", "## Đọc thêm khi cần"):
            self.assertIn(keep, md)
        for gone in ("## Khi cần người dùng quyết định", "## Cấm", "## Đường dẫn"):    # v14: không còn luật cách làm việc trong mã chung
            self.assertNotIn(gone, md)

    def test_windows_paths_in_code_mode(self):          # lỗi cũ: bad escape \\U khi đường dẫn Windows lọt vào re.sub
        r = NS["new_task"]("sửa code", mode="code")
        t = NS["TASKS"][r["id"]]
        t["pdir"] = r"C:\Users\Minh Hoang\Documents\proj"
        txt = NS["code_md"]("## Vai trò\nx\n## Chế độ: Balanced\ny\n## Khác\nz\n", t,
                            r"C:\Users\Minh Hoang\AppData\Local\Programs\Python\python.exe", r"C:\Users\Minh Hoang\app.py")
        self.assertIn(r"C:\Users\Minh Hoang\Documents\proj", txt)

    def test_memory_sent_in_prompt_not_in_md(self):
        """K3: bộ nhớ đi kèm tin nhắn (lần đầu + khi đổi), KHÔNG nằm trong CLAUDE.md -> hướng dẫn không đổi mỗi lượt."""
        NS["mem_save"]("## Cách làm việc\n- Xưng hô tôi – bạn", None, "## Lịch sử\n- Dự án Alien")
        try:
            t, md = self._md("balanced")
            self.assertNotIn("Maestro tự ghi nhớ", md)
            p = NS["build_prompt"](t, {"kind": "start"})
            self.assertIn("Maestro tự ghi nhớ", p)
            self.assertIn("Xưng hô tôi – bạn", p)
            self.assertIn("Dự án Alien", p)              # lịch sử: chỉ của đúng dự án của task (task không dự án -> "_chung")
            t["session_started"] = True
            p2 = NS["build_prompt"](t, {"kind": "followup", "text": "tiếp"})
            self.assertNotIn("Maestro tự ghi nhớ", p2)  # không đổi -> không gửi lại
            NS["mem_save"]("## Cách làm việc\n- Trả lời rất ngắn", None, None)
            p3 = NS["build_prompt"](t, {"kind": "followup", "text": "tiếp"})
            self.assertIn("Trả lời rất ngắn", p3)       # đổi -> gửi bản mới
            h = t.get("md_hash")
            t.pop("md_changed", None)
            NS["write_claude_md"](t)
            self.assertEqual(t.get("md_hash"), h)        # bộ nhớ đổi nhưng CLAUDE.md giữ nguyên -> không bắt đọc lại
            self.assertFalse(t.get("md_changed"))
        finally:
            NS["mem_save"]("", None, "")


class Memory(unittest.TestCase):
    def test_turn_excerpt(self):
        t = {"messages": [{"role": "user", "text": "câu 1"}, {"role": "claude", "text": "trả lời 1"},
                          {"role": "user", "text": "ngắn hơn"}, {"role": "work"}, {"role": "claude", "text": "trả lời 2"}]}
        x = NS["mem_turn"](t)
        self.assertIn("ngắn hơn", x)
        self.assertIn("trả lời 2", x)
        self.assertNotIn("câu 1", x)

    def test_no_claude_no_call(self):
        old = NS["find_bin"]
        NS["find_bin"] = lambda *a, **k: None
        try:
            NS["mem_update"]({"messages": [{"role": "user", "text": "a"}, {"role": "claude", "text": "b"}]})
        finally:
            NS["find_bin"] = old


class V119(unittest.TestCase):
    def test_session_refresh(self):
        old = time.time() - 2 * 86400
        t = {"id": "SR1", "text": "làm asset ply36", "mode": "balanced", "session_started": True, "session": "abc",
             "messages": [{"role": "user", "text": "làm asset ply36"}, {"role": "work", "started_ts": old, "ended_ts": old},
                          {"role": "claude", "text": "Đã xong 23 asset"}],
             "decisions": [{"group": "ply36", "items": [{"type": "decision", "text": "chỉ 1 folder", "status": "done"}]}]}
        self.assertTrue(NS["session_stale"](t))                       # nghỉ hơn 1 ngày
        h = NS["handover_text"](t)
        self.assertIn("làm asset ply36", h)
        self.assertIn("chỉ 1 folder", h)
        self.assertIn("Đã xong 23 asset", h)
        t.update(handover=h, session_started=False)
        p = NS["build_prompt"](t, {"kind": "followup", "text": "làm tiếp ply37"})
        self.assertIn("Phiên mới cho task đang làm dở", p)
        self.assertIn("làm tiếp ply37", p)
        fresh = {"messages": [{"role": "work", "started_ts": time.time(), "ended_ts": time.time()}]}
        self.assertFalse(NS["session_stale"](fresh))
        self.assertTrue(NS["session_stale"]({"messages": [{"role": "work", "ended_ts": time.time()}] * 20}))

    def test_watch_off_only_delegates(self):
        t = {"id": "WO1", "text": "vẽ 3 ảnh banner", "mode": "balanced", "judge": False, "folder": "01 - x"}
        NS["write_claude_md"](t)
        md = (NS["wdir"](t) / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertIn("Giám sát TẮT — chỉ giao việc", md)
        self.assertNotIn("viết tasks/criteria.md", md)
        self.assertNotIn("stages/", md)
        t2 = {"id": "WO2", "text": "vẽ 3 ảnh banner", "mode": "balanced", "judge": True, "folder": "01 - y"}
        NS["write_claude_md"](t2)
        self.assertIn("viết tasks/criteria.md", (NS["wdir"](t2) / "CLAUDE.md").read_text(encoding="utf-8"))

    def test_memory_keeps_user_ab_rule(self):                     # v14: sở thích riêng của người dùng nằm ở ghi nhớ, app không lọc bỏ
        NS["mem_save"]("## Cách làm việc\n- Xưng hô tôi – bạn\n- Hỏi lựa chọn: tối đa 3 câu, trình bày A/B/C.")
        try:
            m = NS["mem_text"]()
            self.assertIn("Xưng hô", m)
            self.assertIn("A/B/C", m)
        finally:
            NS["mem_save"]("")


class V123(unittest.TestCase):
    def _t(self, tid):
        t = {"id": tid, "text": "vẽ 3 icon", "mode": "balanced", "status": "running", "messages": [], "folder": "01 - " + tid}
        NS["TASKS"][tid] = t
        return t

    def test_message_while_running_is_queued(self):
        """v14: bỏ nút Gửi gấp. Tin nhắn lúc đang chạy (mọi chế độ, cả Code) -> Claude nhận ngay để làm cùng: ngắt lượt Claude 1 lần
        (worker vẫn chạy), tin tới tiếp trước khi lượt mới chạy thì gộp, không ngắt lại."""
        t = self._t("K1a")
        killed = []
        old = NS["kill_tree"]
        NS["kill_tree"] = lambda p: killed.append(p)
        try:
            NS["act"]("K1a", "send", "thêm 1 icon nữa")
            self.assertEqual(len(killed), 1)
            self.assertEqual(t["_redirect"]["kind"], "urgent")
            NS["act"]("K1a", "send", "nền xanh")
            self.assertEqual(len(killed), 1)                           # đã ngắt rồi: chỉ gộp
            self.assertEqual(t["_redirect"]["text"], "thêm 1 icon nữa\n\nnền xanh")
            self.assertNotIn("_queued", t)
            p = NS["_build_prompt"]({**t, "session_started": True}, t["_redirect"])
            self.assertIn("làm cùng với việc đang dở", p)
            self.assertIn("worker đã giao vẫn chạy tiếp", p)
            ui = (SRC / "web" / "ui.html").read_text(encoding="utf-8")
            self.assertNotIn("bUrgent", ui)                            # không còn nút Gửi gấp
        finally:
            NS["kill_tree"] = old
            NS["TASKS"].pop("K1a", None)

    def test_memory_every_5_turns(self):
        """K6: bộ nhớ cập nhật ở lượt đầu, rồi sau mỗi 5 lượt."""
        calls = []
        old = NS["mem_update"]
        NS["mem_update"] = lambda t: calls.append(1)
        try:
            t = {"id": "K6", "messages": [{"role": "user", "text": "a"}, {"role": "work"}, {"role": "claude", "text": "b"}]}
            NS["mem_maybe"](t)
            self.assertEqual(len(calls), 1)
            for _ in range(4):
                t["messages"] += [{"role": "user", "text": "c"}, {"role": "work"}, {"role": "claude", "text": "d"}]
                NS["mem_maybe"](t)
            self.assertEqual(len(calls), 1)                            # mới 4 lượt
            t["messages"] += [{"role": "user", "text": "e"}, {"role": "work"}, {"role": "claude", "text": "f"}]
            NS["mem_maybe"](t)
            self.assertEqual(len(calls), 2)                            # đủ 5 lượt
        finally:
            NS["mem_update"] = old
        x = NS["mem_turn"]({"messages": [{"role": "user", "text": "u1"}, {"role": "claude", "text": "a1"},
                                         {"role": "user", "text": "u2"}, {"role": "claude", "text": "a2"}]}, 0)
        self.assertIn("u1", x)
        self.assertIn("a2", x)

    def test_judge_no_final_batch(self):
        """K5: file app đã chấm thì Claude không chấm lại cả lô ở cuối."""
        t = {"id": "K5", "text": "vẽ 3 icon", "mode": "balanced", "judge": True, "folder": "01 - K5"}
        NS["write_claude_md"](t)
        md = (NS["wdir"](t) / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertIn("KHÔNG chấm cả lô ở cuối", md)
        self.assertNotIn("cuối lô chỉ chấm nhanh", md)


class V124(unittest.TestCase):
    def test_watch_default_off_for_balanced(self):                 # H1
        self.assertFalse(NS["judge_on"]({"mode": "balanced"}))
        self.assertTrue(NS["judge_on"]({"mode": "pro"}))
        self.assertTrue(NS["judge_on"]({"mode": "code"}))
        self.assertTrue(NS["judge_on"]({"mode": "balanced", "judge": True}))   # người dùng bấm bật

    def test_no_criteria_when_watch_off(self):                     # H2
        d = Path(tempfile.mkdtemp())
        (d / "tasks").mkdir()
        (d / "tasks" / "criteria.md").write_text("- BẮT BUỘC: 1080x1080", encoding="utf-8")
        old = os.environ.get("AIO_WATCH")
        try:
            os.environ["AIO_WATCH"] = "0"
            self.assertNotIn("TIÊU CHÍ NGHIỆM THU", NS["with_criteria"]("vẽ banner", d))
            os.environ["AIO_WATCH"] = "1"
            self.assertIn("TIÊU CHÍ NGHIỆM THU", NS["with_criteria"]("vẽ banner", d))
        finally:
            os.environ.pop("AIO_WATCH", None) if old is None else os.environ.__setitem__("AIO_WATCH", old)

    def test_judge_prompt_lenient_and_fast(self):                  # G1, G3
        jp = NS["JUDGE_PROMPT"]
        self.assertIn('"fail" CHỈ KHI vi phạm tiêu chí BẮT BUỘC', jp)
        self.assertIn("vẫn \"pass\", ghi vào notes", jp)
        self.assertNotIn("phân vân", jp)
        self.assertEqual(NS["JUDGE_PX"], 768)
        self.assertFalse(NS["REF_NEED_RE"].search("- BẮT BUỘC: 1080x1920, không chữ"))
        self.assertTrue(NS["REF_NEED_RE"].search("- nhân vật giống mẫu đã duyệt"))

    def test_keep_previous_when_fix_not_better(self):              # G2
        d = Path(tempfile.mkdtemp())
        (d / "_ban_cu").mkdir()
        (d / "_ban_cu" / "shot_07_v1.png").write_bytes(b"BAN_TRUOC")
        (d / "shot_07.png").write_bytes(b"BAN_SUA")
        self.assertTrue(NS["keep_previous"](d / "shot_07.png", d / "shot_07.png"))
        self.assertEqual((d / "shot_07.png").read_bytes(), b"BAN_TRUOC")
        self.assertEqual((d / "_ban_cu" / "shot_07_ban_sua_truot.png").read_bytes(), b"BAN_SUA")
        self.assertFalse(NS["keep_previous"](d / "x.png", d / "y.png"))

    def test_end_of_turn_and_memory_rules(self):                   # A, B
        t = {"id": "AB1", "text": "x", "mode": "balanced", "folder": "01 - AB"}
        NS["write_claude_md"](t)
        md = (NS["wdir"](t) / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertNotIn("## Kết thúc mỗi lượt", md)
        NS["mem_save"]("## Cách làm việc\n- Gọi Hoàng\n- Trước khi báo xong: tách \"Đã sửa\" và \"Còn tồn tại\", ghi rõ đã thử và chưa thử.")
        try:
            m = NS["mem_text"]()
            self.assertIn("Gọi Hoàng", m)
            self.assertIn("Còn tồn tại", m)                          # v14: khuôn báo cáo người dùng muốn -> giữ (ghi nhớ của từng người)
        finally:
            NS["mem_save"]("")


class Folders(unittest.TestCase):
    """Thư mục kết quả: '<số thứ tự> - <tên đoạn chat>'; mỗi lượt xuất: thư mục con <nhóm>, lượt sau <nhóm>_2..."""
    def test_numbering(self):
        out = Path(NS["CFG"]["output"]) / "fold-test"
        out.mkdir(exist_ok=True)
        NS["CFG"]["output"] = str(out)
        try:
            nf = NS["next_folder"]
            self.assertEqual(nf(Path(), "Gợi ý cải tiến game"), "01 - Gợi ý cải tiến game")
            (out / "01 - Gợi ý cải tiến game").mkdir()
            (out / "07 - Việc cũ").mkdir()
            (out / "_AI-Orchestrator").mkdir()
            self.assertEqual(nf(Path(), "Banner Tết"), "08 - Banner Tết")
            self.assertEqual(nf(Path("Idle Clicker"), "Icon"), str(Path("Idle Clicker") / "01 - Icon"))
            self.assertEqual(nf(Path(), 'Tên: có / ký tự "lạ"'), "08 - " + NS["safe_name"]('Tên: có / ký tự "lạ"', 70))
        finally:
            NS["CFG"]["output"] = str(out.parent)

    def test_export_subfolder_rule(self):
        t = {"id": "F1", "text": "x", "mode": "balanced", "folder": "01 - Thử", "watch": False}
        NS["write_claude_md"](t)
        md = (NS["wdir"](t) / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertIn("OUTPUT/<nhóm>", md)
        self.assertIn("<nhóm>_2", md)                              # lượt sau: app tự đánh số
        self.assertIn("NoteTasker-v2.6.8", md)                     # có số phiên bản: đặt theo phiên bản
        self.assertIn("outdir <nhóm>", md)                         # file Claude tự làm: cùng thư mục lượt này
        self.assertNotIn("YYYYMMDD", md)                           # bỏ tiền tố ngày


class Accounts(unittest.TestCase):
    """Gói Claude khi CLI không báo subscriptionType."""
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="home-"))
        self.old = {k: os.environ.get(k) for k in ("USERPROFILE", "HOME")}
        os.environ["USERPROFILE"] = os.environ["HOME"] = str(self.home)

    def tearDown(self):
        for k, v in self.old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_claude_plan(self):
        cp = NS["claude_plan"]
        base = {"loggedIn": True, "authMethod": "claude.ai", "storedClaudeAiLogin": True, "email": "a@b.com"}
        self.assertEqual(cp({**base, "subscriptionType": "max"}), ("max", True))
        self.assertEqual(cp({**base, "planTier": "max_5x"}), ("max", True))           # thiếu subscriptionType -> planTier
        (self.home / ".claude.json").write_text(json.dumps({"oauthAccount": {"emailAddress": "A@b.com",
                                                                             "organizationType": "claude_pro"}}), encoding="utf-8")
        self.assertEqual(cp(base), ("pro", True))                                        # -> ~/.claude.json
        self.assertEqual(NS["claude_cfg_plan"]("khac@x.com"), "")                        # email không khớp: không nhận
        (self.home / ".claude.json").write_text(json.dumps({"oauthAccount": {"organizationType": "claude_free"}}), encoding="utf-8")
        self.assertEqual(cp(base), ("free", False))
        self.assertEqual(cp({"loggedIn": False}), ("", None))

class Export(unittest.TestCase):
    """File worker làm ra chuyển thẳng vào <OUTPUT>/<nhóm> (lượt sau <nhóm>_2); sổ sách ở lại nháp .work."""
    def test_move_products(self):
        out_root = Path(tempfile.mkdtemp()) / "01 - Thử"
        proj = out_root / ".work"
        v = proj / "work" / "icon_final" / "v1"
        v.mkdir(parents=True)
        for n in ("TASK.md", "worker.log", "result.md", "status.json"):
            (v / n).write_text("x", encoding="utf-8")
        (v / "icon_1.png").write_bytes(b"x")
        (v / "icon_2.png").write_bytes(b"x")
        st = {"status": "completed"}
        (proj / ".turn").write_text("T1", encoding="utf-8")
        NS["export_products"](st, v, v.parent, proj)
        dst = out_root / "icons"                                             # gom theo nhóm (đoán từ tên việc), không tiền tố ngày
        self.assertEqual(st["export_dir"], str(dst))
        self.assertEqual(st["files"], ["icon_1.png", "icon_2.png"])
        self.assertTrue((dst / "icon_2.png").exists() and not (v / "icon_1.png").exists())
        self.assertTrue((v / "result.md").exists() and not (dst / "result.md").exists())   # sổ sách ở lại nháp
        NS["wjson"](v / "status.json", st)
        v2 = v.parent / "v2"
        v2.mkdir()
        (v2 / "icon_1.png").write_bytes(b"y")
        st2 = {"status": "completed"}
        NS["export_products"](st2, v2, v.parent, proj)
        self.assertEqual(st2["export_dir"], str(dst))                        # lần sửa: cùng thư mục nhóm, giữ tên file
        self.assertEqual(st2["files"], ["icon_1.png"])
        self.assertEqual((dst / "icon_1.png").read_bytes(), b"y")
        self.assertEqual((dst / "_ban_cu" / "icon_1_v1.png").read_bytes(), b"x")   # bản trước không mất
        o = proj / "work" / "icon_menu" / "v1"                               # việc khác cùng nhóm, trùng tên file
        o.mkdir(parents=True)
        (o / "icon_1.png").write_bytes(b"z")
        st4 = {"status": "completed"}
        NS["export_products"](st4, o, o.parent, proj)
        self.assertEqual(st4["files"], ["icon_menu_icon_1.png"])             # giữ cả hai, không ghi đè
        self.assertEqual((dst / "icon_1.png").read_bytes(), b"y")
        g = proj / "work" / "S7" / "v1"                                      # Claude đặt nhóm bằng --group
        g.mkdir(parents=True)
        (g / "a.png").write_bytes(b"x")
        st5 = {"status": "completed"}
        NS["export_products"](st5, g, g.parent, proj, "screenshots")
        self.assertEqual(st5["export_dir"], str(out_root / "screenshots"))
        self.assertEqual(NS["export_group"](Path("SS1_blur_v3")), "screenshots")
        self.assertEqual(NS["export_group"](Path("concept_boards_v2")), "concept_boards")
        self.assertEqual(len([d for d in out_root.iterdir() if d.name != ".work"]), 2)   # chỉ 2 thư mục: icons + screenshots
        st3 = {"status": "failed"}
        v3 = v.parent / "v3"
        v3.mkdir()
        (v3 / "x.png").write_bytes(b"z")
        NS["export_products"](st3, v3, v.parent, proj)
        self.assertNotIn("export_dir", st3)                                  # lỗi: không chuyển

    def test_new_turn_new_folder(self):
        """Lượt 1 -> ASO; lượt sau sửa hàng loạt -> ASO_2 (ASO để nguyên); cùng lượt: các việc chung 1 thư mục; phiên bản: theo tên."""
        out_root = Path(tempfile.mkdtemp()) / "03 - Idle Clicker"
        proj = out_root / ".work"
        proj.mkdir(parents=True)

        def run(job, name, data, group="ASO"):
            v = proj / "work" / job / f"v{len(list((proj / 'work' / job).glob('v*'))) + 1 if (proj / 'work' / job).is_dir() else 1}"
            v.mkdir(parents=True)
            (v / name).write_bytes(data)
            st = {"status": "completed"}
            NS["export_products"](st, v, v.parent, proj, group)
            NS["wjson"](v / "status.json", st)
            return st

        (proj / ".turn").write_text("T1", encoding="utf-8")
        self.assertEqual(run("S1", "ss1.png", b"a")["export_dir"], str(out_root / "ASO"))
        self.assertEqual(run("S2", "ss2.png", b"b")["export_dir"], str(out_root / "ASO"))     # cùng lượt: chung thư mục
        (proj / ".turn").write_text("T2", encoding="utf-8")                                  # lượt mới
        st = run("S1", "ss1.png", b"c")
        self.assertEqual(st["export_dir"], str(out_root / "ASO_2"))
        self.assertEqual(st["files"], ["ss1.png"])
        self.assertEqual((out_root / "ASO" / "ss1.png").read_bytes(), b"a")                  # bản cũ để nguyên
        self.assertFalse((out_root / "ASO" / "_ban_cu").exists())
        self.assertEqual(run("S3", "ss3.png", b"d")["export_dir"], str(out_root / "ASO_2"))
        self.assertEqual(NS["group_dir"](proj, "ASO", create=False), out_root / "ASO_2")
        (proj / ".turn").write_text("T3", encoding="utf-8")
        self.assertIsNone(NS["group_dir"](proj, "ASO", create=False))                       # lượt mới chưa xuất gì
        self.assertEqual(run("S1", "ss1.png", b"e")["export_dir"], str(out_root / "ASO_3"))
        self.assertEqual(run("B1", "app.apk", b"x", "NoteTasker-v2.6.8")["export_dir"], str(out_root / "NoteTasker-v2.6.8"))
        self.assertFalse((proj / ".groups.lock").exists())                                  # khoá đã gỡ

    def test_parallel_same_group(self):
        """Nhiều worker cùng nhóm xong cùng lúc trong 1 lượt: chung 1 thư mục, không tách ASO/ASO_2."""
        import threading
        out_root = Path(tempfile.mkdtemp()) / "04 - Song song"
        proj = out_root / ".work"
        proj.mkdir(parents=True)
        (out_root / "ASO").mkdir()                                           # lượt trước đã có ASO
        (proj / ".turn").write_text("T9", encoding="utf-8")
        res = []
        ths = [threading.Thread(target=lambda: res.append(NS["group_dir"](proj, "ASO"))) for _ in range(8)]
        [x.start() for x in ths]
        [x.join() for x in ths]
        self.assertEqual(set(res), {out_root / "ASO_2"})

    def test_product_dir(self):
        """Thẻ kết quả: sản phẩm chung 1 thư mục nhóm (bỏ qua code/ của Code mode) -> nút Mở thư mục mở thẳng thư mục đó."""
        t = {"id": "PD1", "folder": "05 - LoS"}
        od = NS["out_dir"](t)
        (od / "LoS-v1.4.2").mkdir(parents=True, exist_ok=True)
        pd = NS["product_dir"]
        self.assertEqual(pd(t, ["LoS-v1.4.2/a.apk", "code/agent/x.py"], ""), str(od / "LoS-v1.4.2"))
        self.assertEqual(pd(t, ["LoS-v1.4.2/a.apk", "docs/b.md"], ""), "")         # nhiều nhóm: mở thư mục task
        self.assertEqual(pd(t, ["a.apk"], ""), "")                                  # file ở gốc
        self.assertEqual(pd(t, ["LoS-v1.4.2/a.apk"], "D:/khac"), "")                # nơi người dùng chỉ định: giữ nguyên

    def test_not_in_task_dir(self):
        v = Path(tempfile.mkdtemp()) / "work" / "S1" / "v1"
        v.mkdir(parents=True)
        (v / "a.png").write_bytes(b"x")
        st = {"status": "completed"}
        NS["export_products"](st, v, v.parent, v.parent.parent.parent)   # không phải thư mục .work của task
        self.assertNotIn("export_dir", st)


class AutoJudge(unittest.TestCase):
    """Giám sát bật (có criteria.md): việc vẽ xong là app chấm ngay việc đó (không đợi cả lô), không lặp vô hạn."""
    def _setup(self):
        proj = Path(tempfile.mkdtemp()) / "01 - Thử" / ".work"
        v = proj / "work" / "icon" / "v1"
        v.mkdir(parents=True)
        (v / "TASK.md").write_text("Vẽ 4 icon\n\nchi tiết", encoding="utf-8")
        exp = proj.parent / "20261126-icon"
        exp.mkdir()
        return proj, v, exp

    def test_judge_right_after_worker(self):
        proj, v, exp = self._setup()
        (proj / "tasks").mkdir()
        (proj / "tasks" / "criteria.md").write_text("- BẮT BUỘC: 4 icon", encoding="utf-8")
        seen = {}

        class P:
            stdout = json.dumps({"status": "rejected", "out_dir": str(proj / "work" / "icon_cham" / "v1"), "review": {
                "overall": "fail", "summary": "3/4 file đạt (app đã tự giao sửa 1 vòng)",
                "images": [{"file": str(exp / "icon_2.png"), "verdict": "fail", "issues": ["mờ"]}],
                "auto_fix": [{"round": 1, "files": {"a": [str(exp) + "_v2/icon_2.png"]}}]}})

        def fake_run(cmd, **kw):
            seen["cmd"], seen["env"] = cmd, kw.get("env") or {}
            return P()
        old = NS["subprocess"].run
        NS["subprocess"].run = fake_run
        try:
            st = {"status": "completed", "export_dir": str(exp)}
            NS["auto_judge"](st, v, v.parent, proj, True)
        finally:
            NS["subprocess"].run = old
        self.assertIn("judge", seen["cmd"])
        self.assertEqual(seen["cmd"][seen["cmd"].index("--files") + 1], str(exp))   # chấm đúng file của việc này
        self.assertEqual(seen["env"].get("AIO_NOJUDGE"), "1")                    # việc sửa do giám khảo giao không tự chấm lặp
        self.assertEqual(st["judge"]["overall"], "fail")
        self.assertEqual(st["judge"]["issues"], {"icon_2.png": ["mờ"]})
        self.assertTrue(st["judge"]["fixed"][0].endswith("_v2/icon_2.png"))

    def test_skip_without_criteria_or_not_image(self):
        proj, v, exp = self._setup()
        called = []
        old = NS["subprocess"].run
        NS["subprocess"].run = lambda *a, **k: called.append(1)
        try:
            st = {"status": "completed", "export_dir": str(exp)}
            NS["auto_judge"](st, v, v.parent, proj, True)              # chưa có criteria.md (Giám sát tắt)
            (proj / "tasks").mkdir()
            (proj / "tasks" / "criteria.md").write_text("x", encoding="utf-8")
            NS["auto_judge"](st, v, v.parent, proj, False)             # không phải việc vẽ
        finally:
            NS["subprocess"].run = old
        self.assertEqual(called, [])
        self.assertNotIn("judge", st)


class V125(unittest.TestCase):
    """12.5: giám khảo Opus 5.5 low + ảnh mẫu; app không tự chọn/theo dõi/chuyển worker; đề bài worker 1 mẫu chung;
    chỉ dùng trong gói cố định trong code."""
    def test_removed_features(self):
        for n in ("worker_fallback", "fail_reason", "run_watched", "WATCH_IDLE", "IMG_QUICK", "stat_poor", "record_stat",
                  "best_worker", "note_brief", "briefs_md", "task_kind", "img_failed_recent", "in_plan_only"):
            self.assertNotIn(n, NS, n)

    def test_plan_only_hardcoded(self):
        self.assertIn("ANTHROPIC_API_KEY", NS["PLAN_ONLY_ENV"])
        self.assertIn("OPENAI_API_KEY", NS["PLAN_ONLY_ENV"])
        for k in NS["PLAN_ONLY_ENV"]:
            self.assertNotIn(k, os.environ)                 # claude/codex/agy luôn dùng tài khoản gói, không tính phí API
        f = Path(NS["DATA"]) / "usage.json"
        old = f.read_text(encoding="utf-8") if f.exists() else None
        try:
            f.write_text(json.dumps({"codex": {"known": True, "five_hour": {"left": 1, "resets_at": int(time.time() + 600)}}}),
                         encoding="utf-8")
            self.assertGreater(NS["usage_block"]("codex"), time.time())   # gần hết gói -> luôn chặn, không có công tắc
        finally:
            f.unlink() if old is None else f.write_text(old, encoding="utf-8")

    def test_judge_opus_low_with_refs(self):
        d = Path(tempfile.mkdtemp())
        img, ref = d / "out" / "ss4.png", d / "input" / "ss4.png"       # mẫu trùng tên file đang chấm
        img.parent.mkdir()
        ref.parent.mkdir()
        img.write_bytes(b"x")
        ref.write_bytes(b"y")
        crit = d / "criteria.md"
        crit.write_text("- BẮT BUỘC: Rabbit Run giống nhân vật trong game, tỉ lệ ~6.5 đầu", encoding="utf-8")
        v = d / "J" / "v1"
        v.mkdir(parents=True)
        seen = {}

        def fake_run(cmd, cwd, timeout, env=None):
            seen["cmd"], seen["env"] = cmd, env or {}
            return 0, json.dumps({"result": json.dumps({"overall": "pass", "images": [{"file": "ss4.png", "verdict": "pass"}]})}), "", False
        old = (NS["run_limited"], NS["find_bin"])
        NS["run_limited"], NS["find_bin"] = fake_run, (lambda *a: "claude")
        try:
            st, verdict = NS["judge_once"]([img], [ref], crit, "vẽ lại ss4", NS["JUDGE_MODEL"], 60, v)
        finally:
            NS["run_limited"], NS["find_bin"] = old
        self.assertEqual(NS["JUDGE_MODEL"], "claude-opus-5-6")
        self.assertEqual(seen["cmd"][seen["cmd"].index("--model") + 1], "claude-opus-5-6")
        self.assertEqual(seen["env"].get("CLAUDE_CODE_EFFORT_LEVEL"), "low")
        prompt = seen["cmd"][seen["cmd"].index("-p") + 1]
        self.assertIn("MẪU ĐÃ DUYỆT", prompt)
        self.assertIn(str(ref), prompt)
        self.assertEqual(st["status"], "completed")

    def test_judge_refs_pick(self):
        root = Path(tempfile.mkdtemp()) / "01 - Rabbit"
        proj = root / ".work"
        v = proj / "work" / "ss4" / "v1"
        v.mkdir(parents=True)
        inp = root / "input"
        inp.mkdir()
        for i, n in enumerate(("old1.png", "old2.png", "sheet.png", "ss4_danhdau.png", "old3.png")):
            (inp / n).write_bytes(b"x")
            os.utime(inp / n, (time.time() - 100 + i, time.time() - 100 + i))
        exp = root / "20261127-screenshots"
        exp.mkdir()
        (exp / "ss1.png").write_bytes(b"x")                  # bản đã chốt, đề bài có nhắc tên
        (exp / "ss4.png").write_bytes(b"x")                  # file đang chấm
        (v / "TASK.md").write_text("SS4\nNhân vật như input/sheet.png, giữ phong cách ss1.png", encoding="utf-8")
        old = os.environ.get("AIO_INPUT")
        os.environ["AIO_INPUT"] = str(inp)
        try:
            refs = NS["judge_refs"](proj, v, [str(exp / "ss4.png")])
        finally:
            os.environ.pop("AIO_INPUT") if old is None else os.environ.__setitem__("AIO_INPUT", old)
        self.assertEqual([f.name for f in refs], ["sheet.png", "ss1.png", "old1.png"])

    def test_worker_single_brief_no_fallback(self):
        proj = Path(tempfile.mkdtemp()) / "01 - W" / ".work"
        (proj / "tasks").mkdir(parents=True)
        (proj / "tasks" / "S1.md").write_text("Banner\nVẽ 1 ảnh banner 1080x1080", encoding="utf-8")
        seen = []

        def fake_run(cmd, cwd, timeout, env=None):
            seen.append(cmd)
            return 1, "", "ERROR: something broke", False
        keys = ("run_limited", "find_bin", "usage_block", "worker_slot")
        old = {k: NS[k] for k in keys}
        NS.update(run_limited=fake_run, find_bin=lambda *a: "codex", usage_block=lambda *a, **k: 0, worker_slot=lambda: None)
        env_old = {k: os.environ.get(k) for k in ("AIO_WCHILD", "AIO_WATCH")}
        os.environ.update(AIO_WCHILD="1", AIO_WATCH="0")
        cwd = os.getcwd()
        os.chdir(proj)
        try:
            with self.assertRaises(SystemExit):
                NS["cmd_worker"](["codex", "--task", "tasks/S1.md", "--out", "work/S1"])
        finally:
            os.chdir(cwd)
            NS.update(old)
            for k, x in env_old.items():
                os.environ.pop(k, None) if x is None else os.environ.__setitem__(k, x)
        prompt = seen[0][-1]
        self.assertIn("-m", seen[0])                         # model theo chế độ, kể cả việc vẽ ảnh
        self.assertNotIn("KHÔNG tự đo", prompt)
        self.assertNotIn("cách đã kiểm tra", prompt)
        self.assertTrue(all(c[0] == "codex" for c in seen))  # lỗi -> không tự giao Gemini
        st = json.loads((proj / "work" / "S1" / "v1" / "status.json").read_text(encoding="utf-8"))
        self.assertEqual(st["status"], "failed")
        self.assertNotIn("reason", st)
        self.assertNotIn("via", st)


class V129(unittest.TestCase):
    """12.9: không còn luật ngược "mặc định tự quyết" / "báo kết quả ngắn"; bộ nhớ không học thói quen đưa phương án để chọn."""
    def test_no_conflicting_rules(self):
        for mode in ("turbo", "balanced", "pro"):
            t = {"id": "C9" + mode, "text": "x", "mode": mode, "folder": "09 - " + mode}
            NS["write_claude_md"](t)
            md = (NS["wdir"](t) / "CLAUDE.md").read_text(encoding="utf-8")
            self.assertNotIn("chưa kiểm tra kỹ", md)
            self.assertNotIn("không đảm bảo chất lượng thì hỏi", md)
            self.assertIn("app không tự chuyển worker", md)
            self.assertEqual("xhigh vào tasks/effort.txt" in md, mode == "pro")

    def test_memory_prompt_user_only(self):                       # v14: bộ nhớ đọc Cài đặt (không chép trùng), chỉ học điều người dùng nói
        p = NS["MEM_PROMPT"]
        self.assertIn("{inst}", p)
        self.assertIn("KHÔNG ghi thói quen của AI", p)
        self.assertNotIn("mặc định AI tự", p)
        self.assertNotIn("ASK_FMT_RE", NS)


class ResumeTimer(unittest.TestCase):
    """Worker hết lượt: Claude tự quyết chuyển hay chờ; chờ thì hẹn giờ qua tasks/resume_at.txt (app giữ hẹn, không treo)."""
    def test_resume_at_file(self):
        t = {"id": "RT1", "text": "x", "status": "done", "folder": "03 - Hẹn", "messages": []}
        d = NS["wdir"](t) / "tasks"
        d.mkdir(parents=True, exist_ok=True)
        self.assertIsNone(NS["resume_at"](t))                                  # không hẹn
        at = NS["datetime"].datetime.now() + NS["datetime"].timedelta(minutes=20)
        (d / "resume_at.txt").write_text(at.strftime("%H:%M") + chr(10) + "Vẽ lại icon 3, icon 5, logo C bằng ChatGPT", encoding="utf-8")
        r = NS["resume_at"](t)
        self.assertTrue(abs(r[0] - at.replace(second=0, microsecond=0).timestamp()) < 2)
        self.assertEqual(r[1], "Vẽ lại icon 3, icon 5, logo C bằng ChatGPT")
        self.assertFalse((d / "resume_at.txt").exists())                       # đọc xong xoá (không hẹn lặp)
        past = NS["datetime"].datetime.now() - NS["datetime"].timedelta(minutes=5)
        (d / "resume_at.txt").write_text(past.strftime("%H:%M"), encoding="utf-8")
        self.assertLessEqual(NS["resume_at"](t)[0], NS["time"].time() + 1)    # giờ vừa qua: chạy ngay
        (d / "resume_at.txt").write_text("khi nào rảnh", encoding="utf-8")
        self.assertIsNone(NS["resume_at"](t))                                  # sai định dạng: bỏ qua

    def test_user_message_cancels_timer_hold(self):
        t = {"id": "RT2", "text": "x", "status": "queued", "folder": "03 - Hẹn", "messages": [], "created": "x",
             "hold_until": NS["time"].time() + 900, "hold_timer": True, "next": {"kind": "timer", "text": "vẽ lại 3 ảnh"}}
        NS["TASKS"]["RT2"] = t
        try:
            NS["act"]("RT2", "send", "làm bằng Gemini luôn")
            self.assertNotIn("hold_until", t)                                  # tin người dùng chạy ngay, không chờ giờ hẹn
            self.assertEqual(t["next"]["kind"], "urgent")
            self.assertIn("vẽ lại 3 ảnh", t["next"]["text"])
            self.assertIn("làm bằng Gemini luôn", t["next"]["text"])
            t2 = {**t, "id": "RT3", "hold_until": NS["time"].time() + 900, "next": {"kind": "resume"}}
            t2.pop("hold_timer", None)
            NS["TASKS"]["RT3"] = t2
            NS["act"]("RT3", "send", "tiếp đi")
            self.assertIn("hold_until", t2)                                    # Claude hết lượt: vẫn phải chờ reset
        finally:
            NS["TASKS"].pop("RT2", None)
            NS["TASKS"].pop("RT3", None)

    def test_prompt_rules(self):
        t = {"id": "RT4", "text": "x", "mode": "balanced", "folder": "03 - Hẹn", "watch": False}
        NS["write_claude_md"](t)
        md = (NS["wdir"](t) / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertIn("Hết lượt: chuyển bên kia, hoặc ghi", md)
        self.assertIn("Không viết vòng lặp sleep", md)
        self.assertIn("tasks/resume_at.txt", md)
        t.update(session_started=True)
        p = NS["_build_prompt"](t, {"kind": "timer", "text": "vẽ lại 3 ảnh"})
        self.assertIn("Tới giờ hẹn", p)
        self.assertIn("vẽ lại 3 ảnh", p)
        self.assertIn("quota", p)


class AskOnlyMidway(unittest.TestCase):
    """Nút A/B chỉ cho câu hỏi ngắt giữa chừng (question.md); câu trả lời không lặp lại lựa chọn; mặc định Claude tự quyết."""
    def test_strip_duplicate_options(self):
        rt = ("Bản 1.0.13 đã build và test xong.\n\nFile: D:\\x\\a.zip\n\nBạn chọn:\n\n- A - Phát hành ngay (đề xuất)\n"
              "- B - Chưa phát hành, tôi tự cài thử\n\nPhát hành lên kênh cập nhật không?")
        out = NS["strip_ask"](rt)
        self.assertIn("Bản 1.0.13 đã build và test xong.", out)
        self.assertIn("a.zip", out)
        self.assertNotIn("Phát hành ngay", out)                     # lựa chọn đã có trong question.md: không lặp
        self.assertNotIn("Bạn chọn", out)
        self.assertNotIn("không?", out)
        self.assertEqual(NS["strip_ask"]("Đã sửa xong 3 lỗi."), "Đã sửa xong 3 lỗi.")

    def test_strip_options_with_sub_bullets(self):                 # 12.8: lựa chọn có dòng con + câu mời chọn không kết thúc bằng "?"
        rt = ("**Đã kiểm tra:**\n- Plugin đang bật: GitHub, Notion.\n\n**Phương án đưa PWA lên mạng:**\n"
              "- A - **GitHub Pages** (đề xuất):\n  - Không cần cài thêm gì.\n  - Codex tự đẩy lên nhánh `gh-pages`.\n"
              "- B - **Cài plugin Vercel:**\n  - Bạn cần đăng nhập 1 lần.\n\n"
              "Bạn muốn làm phương án nào? Tôi đề xuất A cho việc PWA. Nếu cần thêm công cụ thì làm B.")
        out = NS["strip_ask"](rt)
        self.assertIn("Plugin đang bật: GitHub, Notion.", out)
        for x in ("GitHub Pages", "Không cần cài thêm gì", "đăng nhập 1 lần", "Phương án đưa PWA", "phương án nào"):
            self.assertNotIn(x, out, x)                                # không để dòng con / tiêu đề / câu mời chọn mồ côi
        self.assertEqual(NS["strip_ask"]("Kết quả:\n- Vì sao lỗi: do hết lượt.\n- File: a.png"),
                         "Kết quả:\n- Vì sao lỗi: do hết lượt.\n- File: a.png")

    def test_prompt_only_mechanism(self):
        """v14: mã chung chỉ dạy cách dùng Maestro (nút hỏi giữa chừng); khi nào hỏi, cách báo cáo, git: theo người dùng."""
        t = {"id": "AQ1", "text": "x", "mode": "balanced", "folder": "04 - Hỏi", "watch": False}
        NS["write_claude_md"](t)
        md = (NS["wdir"](t) / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertIn("app hiện thành nút bấm", md)
        self.assertIn("không chép lại câu hỏi", md)
        for gone in ("MẶC ĐỊNH TỰ QUYẾT", "KHÔNG kết thúc câu trả lời bằng câu hỏi", "Còn tồn tại", "Đã kiểm tra", "commit", "push",
                     "Không dùng API key"):
            self.assertNotIn(gone, md, gone)
        self.assertLess(md.index("Thứ tự ưu tiên"), md.index("## Vai trò"))        # 1 dòng thứ tự ưu tiên ở đầu file


class AskUser(unittest.TestCase):
    """Câu trả lời kết thúc bằng câu hỏi -> task 'Chờ bạn trả lời'; luật hỏi trước khi bắt tay khi đề bài mơ hồ."""
    def test_trailing_question(self):
        au = NS["asks_user"]
        self.assertTrue(au("Đã xong phần 1.\n\nBạn chọn **A hay B**?"))
        self.assertTrue(au("Có 2 hướng:\n- A\n- B\n\nBạn muốn tôi làm B không?  "))
        self.assertFalse(au("Đã phát hành v11.5. Bạn bấm Cập nhật để dùng."))
        self.assertFalse(au("Câu hỏi của bạn: vì sao? Trả lời: do hết lượt.\n\nĐã sửa xong."))

    def test_open_sub_dir(self):
        t = {"id": "SD1", "text": "x", "status": "running", "folder": "02 - Thử", "messages": []}
        NS["TASKS"]["SD1"] = t
        opened = []
        old = NS["open_path"]
        NS["open_path"] = lambda p, *a: opened.append(Path(p))
        try:
            w = NS["wdir"](t)
            for v in ("v1", "v2"):
                (w / "work" / "SS8" / v).mkdir(parents=True, exist_ok=True)
            NS["wjson"](w / "work" / "SS8" / "v2" / "status.json", {"status": "running", "args": ["--group", "screenshots"]})
            self.assertEqual(NS["open_sub_dir"]("SD1", "SS8"), {"ok": True})
            self.assertEqual(opened[-1], w.parent)                            # đang chạy, chưa có nhóm: thư mục kết quả, không mở work/
            (w / ".turn").write_text("T1", encoding="utf-8")
            grp = NS["group_dir"](w, "screenshots")                          # lượt này đã cấp thư mục nhóm
            NS["open_sub_dir"]("SD1", "SS8")
            self.assertEqual(opened[-1], grp)                                 # đang chạy: mở thư mục nhóm sẽ nhận file
            exp = w.parent / "20261127-khac"
            exp.mkdir()
            NS["wjson"](w / "work" / "SS8" / "v1" / "status.json", {"status": "completed", "export_dir": str(exp)})
            NS["wjson"](w / "work" / "SS8" / "v2" / "status.json", {"status": "running"})
            NS["open_sub_dir"]("SD1", "SS8")
            self.assertEqual(opened[-1], exp)                                 # lần trước đã xuất: mở đúng nơi đó
            self.assertIn("error", NS["open_sub_dir"]("SD1", "../../x"))     # chặn đường dẫn lạ
            self.assertIn("error", NS["open_sub_dir"]("SD1", "S9"))
        finally:
            NS["open_path"] = old
            NS["TASKS"].pop("SD1", None)

    def test_prompt_rule(self):
        t = {"id": "Q1", "text": "x", "mode": "balanced", "folder": "01 - Hỏi", "watch": False}
        old_on, old_low, old_free = NS["workers_on"], NS["LOW_SPEC"], NS["free_setup"]
        NS["workers_on"] = lambda t: ["codex"]          # như máy có đủ GPT + Gemini, cấu hình không thấp, có gói trả phí
        NS["LOW_SPEC"] = False
        NS["free_setup"] = lambda: False
        try:
            NS["write_claude_md"](t)
        finally:
            NS["workers_on"] = old_on
            NS["free_setup"] = old_free
        md = (NS["wdir"](t) / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertIn('"A - <ngắn gọn>"', md)                     # câu hỏi dạng lựa chọn (nút bấm)
        self.assertIn("app chuyển THẲNG file", md)
        self.assertIn("--group <nhóm>", md)
        self.assertIn("Số worker song song: bạn tự quyết", md)    # Claude tự chọn số worker theo hạn mức/giờ reset
        self.assertIn("app gửi kèm tin nhắn mỗi lượt", md)
        old = NS["workers_on"]
        NS["workers_on"] = lambda t: ["codex"]
        try:
            p = NS["build_prompt"](t, {"kind": "start"})
            self.assertIn("## Hạn mức lúc bắt đầu lượt", p)       # hạn mức đi kèm tin nhắn mỗi lượt
            self.assertIn("ChatGPT", p)
            self.assertNotIn("## Chia việc", p)
        finally:
            NS["workers_on"] = old
            NS["LOW_SPEC"] = old_low
        self.assertNotIn("Song song tối đa 3 worker", md)
        t2 = {"id": "Q2", "text": "x", "mode": "eco", "folder": "01 - Hỏi", "watch": False}
        NS["write_claude_md"](t2)
        self.assertIn("1 worker một lúc", (NS["wdir"](t2) / "CLAUDE.md").read_text(encoding="utf-8"))
        self.assertGreaterEqual(NS["MAX_PER_TASK"], NS["MAX_WORKERS"])
        self.assertNotIn("rồi chép bản đạt sang OUTPUT", md)


class V140(unittest.TestCase):
    """14.0: luật lõi ngắn + file chuyên biệt; kiểu trả lời; bỏ ghi chú phân loại; suy nghĩ ít cho câu hỏi nhanh; đặt tên task;
    nhóm thư mục; giới hạn cứng bằng mã (1 worker, chặn xoá ngoài thư mục); tóm tắt phiên mới; đánh số trong khung chat."""
    def _md(self, tid, text="vẽ 3 icon", mode="balanced", **kw):
        t = {"id": tid, "text": text, "mode": mode, "folder": "14 - " + tid, **kw}
        NS["write_claude_md"](t)
        return t, (NS["wdir"](t) / "CLAUDE.md").read_text(encoding="utf-8")

    def test_core_short_rules_split(self):
        old_on, old_free = NS["workers_on"], NS["free_setup"]
        NS["workers_on"], NS["free_setup"] = (lambda t: ["codex"]), (lambda: False)
        try:
            for mode in ("pro", "balanced", "turbo", "eco"):
                t, md = self._md("CS" + mode, text="Viết 3 tiêu đề", mode=mode)
                core = md.split("## Vai trò", 1)[1]                    # phần của app (không tính hướng dẫn người dùng)
                self.assertLessEqual(len(core.splitlines()), 55, mode)        # v16.6: +3 dòng khi nào hỏi (Hoàng duyệt)
                self.assertEqual(len([x for x in md.splitlines() if x.startswith("## Chế độ")]), 1)
                self.assertLessEqual(len(md.split("## Chế độ", 1)[1].split("\n## ", 1)[0].strip().splitlines()), 3, mode)   # chế độ: 1 dòng
        finally:
            NS["workers_on"], NS["free_setup"] = old_on, old_free
        t, md = self._md("CS1", text="vẽ 3 icon")
        rules = NS["wdir"](t) / "rules"
        for k in ("image", "markup", "drive", "edit"):
            self.assertTrue((rules / f"{k}.md").is_file(), k)
            self.assertIn(f"rules/{k}.md", md)
        self.assertNotIn("Storyboard: mặc định", md)                   # nội dung chuyên biệt không nằm trong file lõi
        self.assertIn("rules/image.md — tạo ảnh, storyboard  <- task này có vẻ cần", md)
        self.assertNotIn("rules/drive.md — Google Drive/Sheets/Docs/Slides (đọc, sửa trực tiếp)  <-", md)
        self.assertNotIn("lỗi thì app tự giao bên kia", (rules / "image.md").read_text(encoding="utf-8"))   # luật cũ sai (app không tự chuyển)
        p = NS["_build_prompt"](t, {"kind": "start"})
        self.assertIn("./rules/image.md", p)                           # nhắc đọc đúng file 1 lần
        t["session_started"] = True
        self.assertNotIn("./rules/image.md", NS["_build_prompt"](t, {"kind": "followup", "text": "tiếp"}))

    def test_v166_ask_debug_review(self):
        """v16.6: khi nào hỏi (mọi task); sửa lỗi tìm nguyên nhân trước + nhận góp ý soát code + kiểm worker (chỉ task Code)."""
        t, md = self._md("AS1", text="Viết 3 tiêu đề")
        sec = md.split("## Hỏi người dùng giữa chừng", 1)[1].split("\n## ", 1)[0]
        for s in ("Chỉ hỏi khi", "không hoàn tác", "Trước khi làm", "điểm rẽ", "(đề xuất)", "Đã chọn:"):
            self.assertIn(s, sec, s)
        rules = NS["wdir"](t) / "rules"
        for k in ("debug", "review"):                                  # task thường: không ghi, không liệt kê
            self.assertNotIn(f"rules/{k}.md", md)
            self.assertFalse((rules / f"{k}.md").exists(), k)
        t = {"id": "AS2", "text": "sửa lỗi", "mode": "code", "kind": "code", "folder": "14 - AS2", "pdir": tempfile.mkdtemp()}
        NS["write_claude_md"](t)
        md = (NS["wdir"](t) / NS["md_name"](t)).read_text(encoding="utf-8")
        rules = NS["wdir"](t) / "rules"
        for k in ("debug", "review"):
            self.assertIn(f"rules/{k}.md", md)
            self.assertTrue((rules / f"{k}.md").is_file(), k)
        self.assertIn("./rules/debug.md, tìm nguyên nhân trước khi sửa", md)
        self.assertIn("Worker báo sửa xong chưa phải là xong", md)
        dbg = (rules / "debug.md").read_text(encoding="utf-8")
        self.assertIn("Chưa rõ nguyên nhân thì chưa sửa", dbg)
        self.assertIn("3 lần sửa chưa qua: DỪNG", dbg)
        self.assertIn("Kiểm từng mục với code thật", (rules / "review.md").read_text(encoding="utf-8"))

    def test_worker_brief_four_parts(self):
        _, md = self._md("WB1")
        self.assertIn("Mục tiêu / Bối cảnh", md)
        self.assertIn("Ràng buộc", md)
        self.assertIn("Xong khi", md)

    def test_reply_style(self):
        for rs in ("short", "detail", None):          # cấu hình cũ (Ngắn gọn / Chi tiết / chưa chọn): đều 1 kiểu Tiêu chuẩn
            NS["CFG"]["reply_style"] = rs
            _, md = self._md("RS" + str(rs))
            self.assertIn("Kiểu trả lời: TIÊU CHUẨN", md)
            self.assertIn('"## Chi tiết"', md)
            self.assertNotIn("NGẮN GỌN", md)
            self.assertNotIn("3-10 dòng", md)
            self.assertNotIn("phút nữa xong", md)                       # không mẫu đoán giờ xong
            self.assertLess(md.index("TIÊU CHUẨN"), md.index("## Vai trò"))
        NS["CFG"].pop("reply_style", None)
        self.assertNotIn("reply_style", NS["load_cfg"]())
        self.assertNotIn("REPLY_STYLES", NS)
        ui = (SRC / "web" / "ui.html").read_text(encoding="utf-8")
        self.assertNotIn("rStyle", ui)
        self.assertIn("if (el.isConnected) el.disabled = false;", ui)    # nút Mở thư mục không bị khoá sau khi bấm

    def test_no_route_note(self):
        t = {"id": "RN1", "text": "tại sao task chậm?", "mode": "balanced", "folder": "14 - RN1", "session_started": True}
        for nxt in ({"kind": "followup", "text": "tại sao task chậm?"}, {"kind": "followup", "text": "đổi màu nút"}):
            self.assertNotIn("Đường xử lý", NS["_build_prompt"](t, nxt))
        self.assertNotIn("ROUTE_NOTE", NS)

    def test_ask_effort(self):
        t = {"session_started": True}
        ae = lambda q: NS["ask_effort"](t, {"kind": "followup", "text": q})
        self.assertEqual(ae("file kết quả ở đâu?"), "low")
        self.assertIsNone(ae("tại sao task chậm?"))                    # cần lập luận: giữ mức của chế độ
        self.assertIsNone(ae("nên dùng PNG hay JPG cho banner?"))
        self.assertIsNone(ae("sửa lỗi đăng nhập"))                     # không phải câu hỏi

    def test_mem_keep(self):
        k = NS["mem_keep"]
        old = "## Cách làm việc\n- A một\n- B hai\n- C ba\n- D bốn\n- E năm"
        self.assertEqual(k(old, "## Cách làm việc\n- A một\n- B hai\n- C ba\n- F sáu"), "## Cách làm việc\n- A một\n- B hai\n- C ba\n- F sáu")
        r = k(old, "## Cách làm việc\n- F sáu")                       # rơi 5 dòng cũ -> giữ lại hết, thêm dòng mới
        for x in ("- A một", "- B hai", "- C ba", "- D bốn", "- E năm", "- F sáu"):
            self.assertIn(x, r)
        self.assertEqual(k("", "## Cách làm việc\n- F sáu"), "## Cách làm việc\n- F sáu")

    def test_out_file(self):
        """Ảnh xem trước / mở file kết quả (out_file bị xoá nhầm ở v14.0 -> ảnh vỡ)."""
        d = Path(_TMP) / "of_test"
        (d / "sub").mkdir(parents=True, exist_ok=True)
        (d / "sub" / "a.mat.png").write_bytes(b"x")
        (Path(_TMP) / "secret.png").write_bytes(b"x")
        NS["TASKS"]["OF1"] = {"id": "OF1", "messages": [{"role": "claude", "dir": str(d), "files": ["sub/a.mat.png", "../secret.png"]}]}
        try:
            f = NS["out_file"]("OF1", "0", "sub/a.mat.png")
            self.assertTrue(f and f.name == "a.mat.png")
            self.assertIsNone(NS["out_file"]("OF1", "0", "../secret.png"))    # không ra ngoài thư mục câu trả lời
            self.assertIsNone(NS["out_file"]("OF1", "0", "khac.png"))         # file không thuộc câu trả lời
            self.assertIsNone(NS["out_file"]("OF1", "9", "sub/a.mat.png"))
        finally:
            NS["TASKS"].pop("OF1", None)

    def test_no_undefined_calls(self):
        """Mọi hàm được gọi theo tên phải có định nghĩa (chung 1 không gian tên) -> bắt lỗi kiểu out_file bị xoá mà vẫn còn chỗ gọi."""
        tree = ast.parse(assemble.assemble())
        known = set(dir(builtins)) | set(NS)
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                known.add(node.name)
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                known |= {(a.asname or a.name).split(".")[0] for a in node.names}
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                a = node.args
                known |= {x.arg for x in a.args + a.kwonlyargs + a.posonlyargs} | {x.arg for x in (a.vararg, a.kwarg) if x}
                known.add(node.name)
            elif isinstance(node, ast.Lambda):
                known |= {x.arg for x in node.args.args}
            elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
                known.add(node.id)
            elif isinstance(node, ast.arg):
                known.add(node.arg)
            elif isinstance(node, ast.ExceptHandler) and node.name:
                known.add(node.name)
        missing = sorted({n.func.id for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                          and n.func.id not in known})
        self.assertEqual(missing, [], f"gọi hàm không có định nghĩa: {missing}")

    def test_activity_agent_prefix(self):
        ui = (SRC / "web" / "ui.html").read_text(encoding="utf-8")
        self.assertIn('const subLine = ', ui)                              # "ChatGPT: Đang tạo ảnh x.png"
        self.assertIn('pmName(t) + ": " + x', ui)                          # bước trong Activity có tên AI
        self.assertNotIn("costTxt", ui)                                     # bỏ dòng "tốn ≈ %"
        self.assertIn("Dòng đầu = việc cần làm", NS["CODE_MD"] if "Dòng đầu = việc cần làm" in NS.get("CODE_MD", "") else
                      (SRC / "core" / "prompts.py").read_text(encoding="utf-8"))

    def test_title_only(self):
        st = {"kind": "start"}
        to = lambda s, **k: NS["title_only"](dict({"text": s}, **k), st)
        for s in ("Cozy Drink Match", "NoteTasker", "MusicPlus 1.0.13", "Mini Soccer UA"):
            self.assertTrue(to(s), s)
        for s in ("Gợi ý cải tiến game Idle Clicker", "vẽ banner Noel", "sửa lỗi đăng nhập", "file ở đâu?", "chào bạn",
                  "logo quán cà phê màu xanh nhạt đẹp", "NoteTasker\nthêm đồng bộ", "https://x.com/a", "làm landing page"):
            self.assertFalse(to(s), s)
        self.assertFalse(to("Cozy Drink Match", session_started=True))
        self.assertFalse(NS["title_only"]({"text": "Cozy Drink Match"}, {"kind": "start", "files": ["a.png"]}))
        self.assertFalse(NS["title_only"]({"text": "Cozy Drink Match"}, {"kind": "followup", "text": "x"}))
        # tin tiếp theo vẫn kèm tên (phiên chưa mở)
        p = NS["_build_prompt"]({"id": "TO1", "text": "Cozy Drink Match", "mode": "balanced", "folder": "15 - TO1"},
                                {"kind": "followup", "text": "làm game match-3"})
        self.assertIn("Cozy Drink Match", p)
        self.assertIn("làm game match-3", p)
        # start_run: trả lời ngay, không mở tiến trình AI
        old_fb, old_po = NS["find_bin"], NS["subprocess"].Popen
        NS["find_bin"] = lambda n: "claude.exe"
        NS["subprocess"].Popen = lambda *a, **k: (_ for _ in ()).throw(AssertionError("không được gọi AI"))
        try:
            t = {"id": "TO2", "text": "Cozy Drink Match", "title": "Cozy Drink Match", "mode": "balanced", "status": "queued",
                 "messages": [], "next": {"kind": "start"}}
            NS["TASKS"]["TO2"] = t
            NS["start_run"](t)
        finally:
            NS["find_bin"], NS["subprocess"].Popen = old_fb, old_po
            NS["TASKS"].pop("TO2", None)
        self.assertEqual(t["status"], "done")
        self.assertIn("Cozy Drink Match", t["messages"][-1]["text"])
        self.assertFalse(t.get("session_started"))

    def test_first_line_title(self):
        f = NS["first_line_title"]
        self.assertEqual(f("NoteTasker\nnâng cấp hướng bản mới, thêm đồng bộ 2 máy"), "NoteTasker")
        self.assertEqual(f("**MusicPlus 1.0.13**\nđóng gói bản nhanh"), "MusicPlus 1.0.13")
        self.assertEqual(f("Gợi ý cải tiến game Idle Clicker"), "")          # 1 dòng: để model đặt tên
        self.assertEqual(f("Chào bạn\ngiúp tôi làm banner"), "")
        self.assertEqual(f("Yêu cầu:\nvẽ banner"), "")
        self.assertEqual(f("Đây là một dòng đầu rất dài vượt quá bốn mươi ký tự cho phép\nx"), "")
        r = NS["new_task"]("NoteTasker\nnâng cấp hướng bản mới")
        old = NS["threading"].Thread
        started = []
        NS["threading"].Thread = lambda *a, **k: type("T", (), {"start": lambda s: started.append(1)})()
        try:
            NS["submit_task"](r["id"], [])
        finally:
            NS["threading"].Thread = old
        t = NS["TASKS"][r["id"]]
        self.assertEqual(t["title"], "NoteTasker")
        self.assertFalse(t.get("titling"))
        self.assertEqual(started, [])                                  # không gọi model đặt tên
        NS["TASKS"].pop(r["id"], None)

    def test_group_for_short_job_names(self):
        eg = NS["export_group"]
        self.assertEqual(eg(Path("R1"), "", ["research.md"]), "docs")     # lỗi cũ: việc R1 -> thư mục "R"
        self.assertEqual(eg(Path("S2"), "", ["a.png", "b.png"]), "images")
        self.assertEqual(eg(Path("X1"), "", []), "ket_qua")
        self.assertEqual(eg(Path("research_v2"), "", ["a.md"]), "research")
        self.assertEqual(eg(Path("R1"), "research", ["a.md"]), "research")

    def test_solo_worker_lock(self):
        d = Path(tempfile.mkdtemp())
        f = NS["_take_lock"](d, 1)
        self.assertTrue(f and f.exists())
        f.write_text("99999999")                                        # khoá của tiến trình đã chết -> thu hồi được
        f2 = NS["_take_lock"](d, 1)
        self.assertEqual(f2.read_text(), str(os.getpid()))

    def test_guard_blocks_delete_outside(self):
        root = Path(tempfile.mkdtemp()) / "01 - G"
        t = {"id": "GD1", "text": "x", "mode": "balanced", "folder": "14 - GD1"}
        NS["wdir"](t).mkdir(parents=True, exist_ok=True)
        args = NS["guard_settings"](t)
        self.assertEqual(args[0], "--settings")
        hook = json.loads(args[1])["hooks"]["PreToolUse"][0]
        self.assertIn("Bash", hook["matcher"])
        g = NS["wdir"](t) / ".guard.py"
        od = NS["out_dir"](t)

        def run(cmd):
            p = subprocess.run([sys.executable, str(g)], input=json.dumps({"tool_input": {"command": cmd}}), capture_output=True,
                               text=True, encoding="utf-8")
            return p.returncode
        self.assertEqual(run("ls -la"), 0)
        self.assertEqual(run(f'rm -rf "{od / "tmp"}"'), 0)                 # trong OUTPUT: cho phép
        self.assertEqual(run("rm -f work/S1/v1/x.png && echo ok 2>/dev/null"), 0)   # đường dẫn tương đối (thư mục task)
        self.assertEqual(run(f'cp "{root}" x && rm -rf "C:/Users/Someone/Documents/important"'), 2)
        self.assertEqual(run('Remove-Item -Recurse "D:\\Projects\\game"'), 2)
        self.assertEqual(run("rm -rf ~/Documents"), 2)
        self.assertEqual(run(f'"{sys.executable}" -c "print(1)" && rm -f a.txt'), 0)  # python của app không bị coi là đường dẫn lạ
        self.assertEqual(run("cat /c/Windows/win.ini"), 0)               # chỉ đọc: không chặn

    def test_open_user_export_folder(self):
        """Task xuất ra ổ chung (nơi người dùng chỉ định) mà thư mục mặc định cũng có bản sao -> nút Mở thư mục mở ổ chung."""
        t = {"id": "EX1", "text": "x", "status": "done", "folder": "14 - EX1", "messages": []}
        od = NS["out_dir"](t)
        (od / "20261127-images").mkdir(parents=True, exist_ok=True)
        share = Path(tempfile.mkdtemp()) / "O chung" / "Idle Clicker"
        share.mkdir(parents=True)
        since = time.time() - 5
        (od / "20261127-images" / "a.png").write_bytes(b"x")        # bản sao trong thư mục mặc định
        (share / "a.png").write_bytes(b"x")
        txt = f"Đã xuất 1 ảnh vào `{share}` (bản nháp ở `{od}`)."
        fs, d = NS["new_files"](t, since, txt)
        self.assertEqual(Path(d), share)
        self.assertEqual(fs, ["a.png"])
        fs2, d2 = NS["new_files"](t, since, "Xong, file ở thư mục kết quả.")
        self.assertEqual(d2, "")                                        # không nêu nơi khác: thư mục mặc định như cũ
        rel = od / "20261127-ban-phat-hanh"                              # file làm ở lượt trước, lượt này chỉ nhắc lại đường dẫn
        rel.mkdir()
        (rel / "App-1.0.13.zip").write_bytes(b"z")
        os.utime(rel / "App-1.0.13.zip", (since - 3600, since - 3600))
        fs3, d3 = NS["new_files"](t, time.time() + 5, f"File ZIP đã có sẵn:\n`{rel / 'App-1.0.13.zip'}`")
        self.assertEqual((fs3, Path(d3)), (["App-1.0.13.zip"], rel))   # vẫn có thẻ + nút Mở thư mục
        g = od / "code" / ".git" / "objects"
        g.mkdir(parents=True)
        (g / "x").write_bytes(b"x")
        self.assertNotIn("code/.git/objects/x", NS["_scan"](od, since))   # file nội bộ git không tính là kết quả
        t["messages"] = [{"role": "claude", "text": txt, "files": fs, "dir": str(share)}]
        NS["TASKS"]["EX1"] = t
        opened = []
        old = NS["open_path"]
        NS["open_path"] = lambda p, *a: opened.append(Path(p))
        try:
            NS["act"]("EX1", "open")
        finally:
            NS["open_path"] = old
            NS["TASKS"].pop("EX1", None)
        self.assertEqual(opened, [share])

    @unittest.skipUnless(os.name == "nt", "chỉ Windows")
    def test_autostart_run_key(self):
        """Tự mở khi đăng nhập: dùng mục Run (chạy sớm), không dùng lối tắt thư mục Startup (chạy sau cùng, 2-3 phút trên máy chậm)."""
        calls = []
        old = (NS["_win_run_set"], NS["_win_run_get"])
        lnk_dir = Path(tempfile.mkdtemp())
        old_app = os.environ.get("APPDATA")
        os.environ["APPDATA"] = str(lnk_dir)
        lnk = NS["_win_lnk"]()
        lnk.parent.mkdir(parents=True)
        lnk.write_bytes(b"x")
        NS["_win_run_set"], NS["_win_run_get"] = (lambda c: calls.append(c)), (lambda: "")
        try:
            NS["autostart_migrate"]()
            self.assertEqual(len(calls), 1)
            self.assertIn("--background", calls[0])
            self.assertFalse(lnk.exists())                              # lối tắt cũ bị bỏ
            NS["set_autostart"](False)
            self.assertEqual(calls[-1], "")
        finally:
            NS["_win_run_set"], NS["_win_run_get"] = old
            os.environ["APPDATA"] = old_app or ""

    def test_popups_close_and_viewer(self):
        ui = (SRC / "web" / "ui.html").read_text(encoding="utf-8")
        self.assertIn('document.addEventListener("pointerdown"', ui)     # chạm ra ngoài đóng popup (iPhone không có click)
        self.assertIn('tg === $("ov")) closeSettings()', ui)
        self.assertIn('id="edClose"', ui)                               # nút X luôn hiện trên trình xem ảnh
        self.assertIn('edTool("hand")', ui)                             # mở ảnh: chế độ xem, không tự bật đánh dấu
        self.assertIn("edPinchStart", ui)                               # chụm 2 ngón phóng to

    def test_handover_keeps_last_answer(self):
        long_plan = "Kế hoạch v12.9: " + "mục rất dài " * 300
        t = {"id": "HO1", "text": "x", "folder": "14 - HO1",
             "messages": [{"role": "user", "text": "u" * 400}, {"role": "claude", "text": "a" * 900}] * 6
             + [{"role": "user", "text": "kết hợp các đề xuất"}, {"role": "claude", "text": long_plan}]}
        h = NS["handover_text"](t)
        self.assertIn(long_plan[:2500].replace("\n", " "), h)            # câu trả lời gần nhất không bị cắt ở 700 ký tự
        self.assertLessEqual(len(h), 9000)

    def test_chat_numbering_and_details(self):
        ui = (SRC / "web" / "ui.html").read_text(encoding="utf-8")
        start = ui.index("function mdInline(")
        end = ui.index("function dur(")
        js = ("const esc=(s)=>String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');\n" + ui[start:end] +
              "\nconst r=md(process.argv[2]); console.log(JSON.stringify(r));")
        f = Path(tempfile.mkdtemp()) / "md.js"
        f.write_text(js, encoding="utf-8")
        src = ("**Kế hoạch**\n\n1. Sửa lỗi đánh số\n   - Nguyên nhân: x\n   - Cách sửa: y\n\n2. Phân lớp\n- con trực tiếp\n"
               "3. Kiểu trả lời\n   Dòng giải thích thụt vào\n\nKết luận.\n\n## Chi tiết\n- file a.py\n- lệnh b")
        try:
            out = json.loads(subprocess.run(["node", str(f), src], capture_output=True, text=True, encoding="utf-8", timeout=30).stdout)
        except FileNotFoundError:
            self.skipTest("không có node")
        self.assertEqual(out.count("<ol"), 1, out)                      # 1 danh sách số duy nhất: 1, 2, 3 (không 1, 1, 1)
        self.assertEqual(out.count("<ul>"), 3, out)                     # dòng con nằm TRONG mục số
        self.assertLess(out.index("<ol"), out.index("<ul>"))
        self.assertIn("<br>Dòng giải thích thụt vào", out)
        self.assertIn('<details class="mdd"><summary>Xem chi tiết</summary>', out)
        self.assertTrue(out.endswith("</details>"))
        self.assertIn("file a.py", out.split("<details")[1])
        out2 = json.loads(subprocess.run(["node", str(f), "Phần 1:\n\n1. a\n\nGiải thích\n\n2. b"], capture_output=True, text=True,
                                         encoding="utf-8", timeout=30).stdout)
        self.assertIn('<ol start="2">', out2)                           # danh sách bị ngắt bởi đoạn văn: đếm tiếp đúng số đang viết


class App(unittest.TestCase):
    def test_starts_and_serves(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        home = tempfile.mkdtemp()
        p = subprocess.Popen([sys.executable, str(SRC / "app.py")], env=dict(os.environ, AIO_HOME=home, AIO_PORT=str(port),
                             AIO_NO_BROWSER="1"), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        try:
            ok = None
            for _ in range(60):
                time.sleep(0.25)
                try:
                    rq = urllib.request.Request(f"http://127.0.0.1:{port}/api/state", headers={"X-AIO": "1", "Host": f"127.0.0.1:{port}"})
                    ok = json.loads(urllib.request.urlopen(rq, timeout=3).read())
                    break
                except Exception:
                    pass
            self.assertIsNotNone(ok, (p.stderr.read1() if p.poll() is not None else b"").decode(errors="replace"))
            self.assertIn("tasks", ok)
            self.assertIn("mem_auto", ok)
            ui = urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=3).read()
            self.assertIn(b"<html", ui[:500].lower())
        finally:
            p.kill()
            p.wait()
            p.stderr.close()


class V150(unittest.TestCase):
    """15.0: bỏ hẳn Gemini; không đọc token đăng nhập Claude/Codex; provider policy + cầu dao khi hãng báo khoá."""
    SRC_DIR = Path(__file__).resolve().parent.parent

    def _src(self):
        return {p: p.read_text(encoding="utf-8", errors="replace") for p in self.SRC_DIR.rglob("*")
                if p.suffix in (".py", ".html", ".ps1", ".sh") and "tests" not in p.parts and "dist" not in p.parts
                and "__pycache__" not in p.parts}

    def test_no_gemini(self):
        for k in ("agy_update_loop", "api_worker", "gemini_forget", "set_gemini_key", "gemini_ping", "agy_log_email", "agy_img_error"):
            self.assertNotIn(k, NS)
        self.assertNotIn("gemini", NS["AIS"])
        self.assertNotIn("gemini", NS["PROVIDERS"])
        for p, txt in self._src().items():
            self.assertNotIn("antigravity.google/cli", txt, p)          # bộ cài không cài Antigravity nữa
            self.assertNotIn('find_bin("agy")', txt, p)
        t = {"id": "G15", "text": "x", "mode": "balanced", "folder": "15 - G", "watch": True}
        NS["write_claude_md"](t)
        md = (NS["wdir"](t) / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertNotIn("gemini", md.lower())
        self.assertNotIn("worker gemini", md)
        with self.assertRaises(SystemExit):                              # lệnh worker gemini bị từ chối
            NS["cmd_worker"](["gemini", "--task", "x.md", "--out", "work/x"])

    def test_old_gemini_config_removed(self):
        old = NS["CFG_FILE"]
        f = Path(tempfile.mkdtemp()) / "config.json"
        f.write_text(json.dumps({"gemini_key": "AIzaFAKE", "gemini_api_models": ["a"], "gemini_list": ["b"],
                                 "ais": {"gemini": {"ok": True}, "codex": {"ok": True}}}), encoding="utf-8")
        NS["CFG_FILE"] = f
        try:
            c = NS["load_cfg"]()
        finally:
            NS["CFG_FILE"] = old
        self.assertFalse({"gemini_key", "gemini_api_models", "gemini_list"} & set(c))
        self.assertNotIn("gemini", c["ais"])
        self.assertIn("codex", c["ais"])

    def test_no_token_reading(self):
        for k in ("claude_token", "claude_usage", "_jwt", "_jwt_email"):
            self.assertNotIn(k, NS)
        for p, txt in self._src().items():
            for bad in ("api/oauth/usage", ".credentials.json", "find-generic-password", "accessToken", "id_token"):
                self.assertNotIn(bad, txt, f"{p}: {bad}")
            self.assertNotRegex(txt, r"(?:rjson|read_text|open)\([^)]*auth\.json", p)     # chỉ được xem file có tồn tại
        u = NS["usage_state"]()
        self.assertFalse(u["claude"]["known"])                           # hạn mức Claude: không đọc, chỉ biết khi CLI báo hết lượt

    def test_policy_block_and_clear(self):
        f = Path(NS["DATA"]) / NS["POLICY_F"]
        f.unlink(missing_ok=True)
        try:
            self.assertEqual(NS["policy_check"]("codex"), "")
            self.assertIn("không dùng", NS["policy_check"]("gemini"))
            self.assertEqual(NS["policy_hit"]("codex", "Error: usage limit reached, try again in 2h"), "")   # hết lượt != bị khoá
            self.assertEqual(NS["policy_hit"]("codex", "Bài viết: rủi ro bị suspended khi dùng nhiều tài khoản"), "")
            msg = NS["policy_hit"]("codex", "ERROR: Your account has been suspended for violating our usage policies.")
            self.assertIn("ChatGPT", msg)
            self.assertTrue(NS["policy_blocked"]("codex"))
            self.assertTrue(NS["policy_check"]("codex"))
            self.assertEqual(NS["workers_on"]({"pm": "claude"}), [])     # bị ngắt -> không giao ChatGPT
            NS["policy_clear"]("codex")
            self.assertEqual(NS["policy_check"]("codex"), "")
        finally:
            f.unlink(missing_ok=True)

    def test_worker_blocked_no_retry(self):
        """Hãng báo khoá giữa chừng: ngắt ChatGPT, không thử model khác; lần giao sau không gọi CLI nữa."""
        f = Path(NS["DATA"]) / NS["POLICY_F"]
        f.unlink(missing_ok=True)
        proj = Path(tempfile.mkdtemp()) / "01 - P" / ".work"
        (proj / "tasks").mkdir(parents=True)
        (proj / "tasks" / "S1.md").write_text("Viết\nViết 1 đoạn", encoding="utf-8")
        seen = []

        def fake_run(cmd, cwd, timeout, env=None):
            seen.append(cmd)
            return 1, "", "ERROR: unexpected status 403 Forbidden: Your account has been deactivated.", False
        keys = ("run_limited", "find_bin", "usage_block", "worker_slot")
        old = {k: NS[k] for k in keys}
        NS.update(run_limited=fake_run, find_bin=lambda *a: "codex", usage_block=lambda *a, **k: 0, worker_slot=lambda: None)
        env_old = {k: os.environ.get(k) for k in ("AIO_WCHILD", "AIO_WATCH")}
        os.environ.update(AIO_WCHILD="1", AIO_WATCH="0")
        cwd = os.getcwd()
        os.chdir(proj)
        try:
            import contextlib
            for out in ("work/S1", "work/S2"):
                with self.assertRaises(SystemExit), contextlib.redirect_stdout(io.StringIO()):
                    NS["cmd_worker"](["codex", "--task", "tasks/S1.md", "--out", out])
        finally:
            os.chdir(cwd)
            NS.update(old)
            for k, x in env_old.items():
                os.environ.pop(k, None) if x is None else os.environ.__setitem__(k, x)
            blocked = NS["policy_blocked"]("codex")
            f.unlink(missing_ok=True)
        self.assertEqual(len(seen), 1)                                   # không thử model khác, lần sau không gọi
        st1 = json.loads((proj / "work" / "S1" / "v1" / "status.json").read_text(encoding="utf-8"))
        st2 = json.loads((proj / "work" / "S2" / "v1" / "status.json").read_text(encoding="utf-8"))
        self.assertEqual((st1["status"], st2["status"]), ("blocked", "blocked"))
        self.assertTrue(blocked)

    def test_pm_skips_blocked(self):
        f = Path(NS["DATA"]) / NS["POLICY_F"]
        old = {k: NS[k] for k in ("claude_usable", "codex_usable")}
        NS.update(claude_usable=lambda: True, codex_usable=lambda: True)
        try:
            self.assertEqual(NS["pick_pm"](), "claude")
            NS["policy_hit"]("claude", "API Error: 403 permission_error: This organization has been disabled.")
            self.assertEqual(NS["pick_pm"](), "codex")                   # Claude bị ngắt -> ChatGPT làm quản lý (cùng người dùng, tài khoản khác hãng)
        finally:
            NS.update(old)
            f.unlink(missing_ok=True)


class V151(unittest.TestCase):
    """15.1: cập nhật khẩn (latest.json "urgent": true -> cài ngay cả khi đang có task); bỏ chữ thừa trong Cài đặt."""
    def test_urgent_update(self):
        import hashlib
        body = b'RELEASE = "99.0"\nprint(1)\n'
        meta = {"version": "29990101.0000-abc123", "sha256": hashlib.sha256(body).hexdigest(), "urgent": True}
        keys = ("UPDATE_BASE", "VERSION", "_http", "_fetch_any", "busy_tasks")
        old = {k: NS[k] for k in keys}
        oldu = dict(NS["UPDATED"])
        NS.update(UPDATE_BASE="https://raw.githubusercontent.com/x/y/main/", VERSION="20260101.0000-000000",
                  _http=lambda *a, **k: b"0" * 40,
                  _fetch_any=lambda urls, t: json.dumps(meta).encode() if "latest.json" in urls[0][0] else body,
                  busy_tasks=lambda: True)
        try:
            NS["UPDATED"].clear(); NS["UPDATED"]["pending"] = None
            self.assertEqual(NS["fetch_update"](), "99.0")
            self.assertTrue(NS["UPDATED"]["urgent"])
            self.assertTrue(NS["update_due"]())                   # đang có task vẫn cài ngay
            NS["UPDATED"]["urgent"] = False
            self.assertFalse(NS["update_due"]())                  # bản thường: chờ task xong
            NS["busy_tasks"] = lambda: False
            self.assertTrue(NS["update_due"]())
        finally:
            shutil.rmtree(Path(NS["VERS"]) / meta["version"], ignore_errors=True)
            NS.update(old)
            NS["UPDATED"].clear(); NS["UPDATED"].update(oldu)

    def test_release_urgent_flag(self):
        src = (Path(__file__).resolve().parent.parent / "release.py").read_text(encoding="utf-8")
        self.assertIn('"--urgent" in sys.argv', src)
        self.assertIn('meta["urgent"] = True', src)

    def test_no_wordy_settings(self):
        ui = (Path(__file__).resolve().parent.parent / "web" / "ui.html").read_text(encoding="utf-8")
        for s in ("Cách Maestro dùng AI", "Maestro không đọc token", "Maestro tự chạy mọi thứ", "chạy tiết kiệm lượt dùng",
                  "Claude nhận ngay và làm cùng việc đang dở (worker vẫn chạy)", "Kết quả đã 2 lần chưa đúng ý"):
            self.assertNotIn(s, ui)


class V152(unittest.TestCase):
    """15.2: khối code / khối văn bản (```text) trong câu trả lời có nút Copy; Claude được dặn đặt đoạn cần copy vào khối đó."""
    def test_copy_blocks(self):
        ui = (Path(__file__).resolve().parent.parent / "web" / "ui.html").read_text(encoding="utf-8")
        self.assertIn('data-cpy="1"', ui)
        self.assertIn('closest("[data-cpy]")', ui)
        self.assertIn(".cblk.plain pre{white-space:pre-wrap", ui)
        t = {"id": "CP1", "text": "x", "mode": "balanced", "folder": "01 - Copy"}
        NS["write_claude_md"](t)
        self.assertIn("để có nút Copy", (NS["wdir"](t) / "CLAUDE.md").read_text(encoding="utf-8"))


class V153(unittest.TestCase):
    """15.3: chọn model / AI trong tin nhắn (app đọc bằng mã); cân đối việc theo hạn mức ChatGPT; hạn mức ChatGPT hỏi trực tiếp Codex."""
    def test_parse_prefs(self):
        pp = NS["parse_prefs"]
        cases = [
            ("hạ model", {"claude": "down", "scope": "turn"}),
            ("dùng Sonnet cho việc này", {"claude": "sonnet", "scope": "turn"}),
            ("từ giờ dùng opus", {"claude": "opus", "scope": "task"}),
            ("nâng model GPT lên", {"gpt": "up", "scope": "turn"}),
            ("GPT model cao nhất nhé", {"gpt": "top", "scope": "turn"}),
            ("hạ model chatgpt cho cả task", {"gpt": "down", "scope": "task"}),
            ("để GPT làm đi", {"who": "gpt", "scope": "turn"}),
            ("giao GPT phần giao diện cài đặt", {"who": "gpt", "gpt_part": "giao diện cài đặt", "scope": "turn"}),
            ("để Claude tự làm, không giao GPT", {"who": "claude", "scope": "turn"}),
            ("suy nghĩ kỹ hơn", {"claude_eff": "up", "scope": "turn"}),
            ("quay về mặc định", {"reset": True, "scope": "turn"}),
        ]
        for text, want in cases:
            self.assertEqual(pp(text), want, text)
        for text in ("so sánh Sonnet và Opus", "có nên dùng Sonnet không?", "GPT với Claude khác gì nhau",
                     "sửa lỗi nút copy trong app", "viết prompt cho ChatGPT", "model GPT đang dùng là gì?"):
            self.assertEqual(pp(text), {}, text)

    def test_scope_turn_and_task(self):
        t = {"id": "PR1"}
        self.assertEqual(NS["turn_prefs"](t, "hạ model")["claude"], "down")
        self.assertNotIn("prefs", t)                                          # chỉ lượt này
        self.assertEqual(NS["turn_prefs"](t, "sửa tiếp"), {})                   # lượt sau: về mặc định
        NS["turn_prefs"](t, "từ giờ dùng sonnet")
        self.assertEqual(NS["turn_prefs"](t, "sửa tiếp")["claude"], "sonnet")  # giữ cho cả task
        self.assertEqual(NS["turn_prefs"](t, "dùng opus")["claude"], "opus")   # tin nhắn này ưu tiên, chỉ lượt này
        self.assertEqual(NS["turn_prefs"](t, "sửa tiếp")["claude"], "sonnet")
        self.assertEqual(NS["turn_prefs"](t, "model mặc định"), {})
        self.assertNotIn("prefs", t)

    def test_apply_models(self):
        ac = NS["apply_claude_pref"]
        self.assertEqual(ac({"claude": "down"}, "opus", "medium"), ("sonnet", "medium"))
        self.assertEqual(ac({"claude": "up"}, "opus", "medium"), ("opus", "high"))      # đã ở Opus: tăng mức suy nghĩ
        self.assertEqual(ac({"claude": "haiku"}, "opus", "medium"), ("haiku", "medium"))
        self.assertEqual(ac({"claude_eff": "down"}, "opus", "medium"), ("opus", "low"))
        gp = NS["gpt_pick"]
        mods = ["gpt-6.2-sol", "gpt-6.1-sol", "gpt-6-luna"]
        self.assertEqual(gp(mods, "medium", "up"), (mods, "high"))
        self.assertEqual(gp(mods, "medium", "top"), (["gpt-6.3-astra"] + mods, "xhigh"))
        self.assertEqual(gp([], "medium", "top"), ([], "xhigh"))        # ChatGPT làm quản lý: giữ model tài khoản
        self.assertEqual(gp(mods, "medium", "down"), (mods[1:], "low"))
        self.assertEqual(gp(mods, "medium", "low"), (mods[-1:], "low"))
        self.assertEqual(gp(mods, "medium", ""), (mods, "medium"))

    def _worker(self, env):
        proj = Path(tempfile.mkdtemp()) / "01 - P" / ".work"
        (proj / "tasks").mkdir(parents=True)
        (proj / "tasks" / "S1.md").write_text("Viết\nViết 1 đoạn", encoding="utf-8")
        seen = []

        def fake_run(cmd, cwd, timeout, env=None):
            seen.append(cmd)
            return 0, "", "", False
        keys = ("run_limited", "find_bin", "usage_block", "worker_slot")
        old = {k: NS[k] for k in keys}
        NS.update(run_limited=fake_run, find_bin=lambda *a: "codex", usage_block=lambda *a, **k: 0, worker_slot=lambda: None)
        env_old = {k: os.environ.get(k) for k in ("AIO_WCHILD", "AIO_WATCH", "AIO_GPT_PICK", "AIO_NO_WORKER")}
        os.environ.update(AIO_WCHILD="1", AIO_WATCH="0", **env)
        cwd = os.getcwd()
        os.chdir(proj)
        try:
            import contextlib
            with self.assertRaises(SystemExit), contextlib.redirect_stdout(io.StringIO()):
                NS["cmd_worker"](["codex", "--task", "tasks/S1.md", "--out", "work/S1"])
        finally:
            os.chdir(cwd)
            NS.update(old)
            for k, x in env_old.items():
                os.environ.pop(k, None) if x is None else os.environ.__setitem__(k, x)
        return seen, json.loads((proj / "work" / "S1" / "v1" / "status.json").read_text(encoding="utf-8"))

    def test_worker_follows_prefs(self):
        seen, _ = self._worker({"AIO_GPT_PICK": "top"})
        self.assertIn('model_reasoning_effort="xhigh"', " ".join(seen[0]))   # ChatGPT model cao nhất -> worker nhận
        seen, st = self._worker({"AIO_NO_WORKER": "1"})
        self.assertEqual(seen, [])                                           # "Claude tự làm": không gọi ChatGPT
        self.assertIn("Claude tự làm", st["error"])

    def test_balance_and_turn_check(self):
        f = Path(NS["USAGE_F"])
        bak = f.read_bytes() if f.exists() else None
        old = {k: NS[k] for k in ("workers_on", "subtasks")}
        try:
            now_ = int(time.time())
            NS["wjson"](f, {"codex": {"known": True, "at": now_, "five_hour": {"left": 90}, "week": {"left": 70}},
                            "codex_live": {"known": True, "at": now_}})
            t = {"id": "BL1", "pm": "claude", "_prefs": {}}
            self.assertIn("ChatGPT đang dư", NS["balance_md"](t))
            NS["wjson"](f, {"codex": {"known": True, "at": now_ - 5 * 3600, "five_hour": {"left": 90}, "week": {"left": 70}},
                            "codex_live": {"known": True, "at": now_}})
            self.assertNotIn("ChatGPT đang dư", NS["balance_md"](t))           # số liệu cũ: không dựa vào
            NS["wjson"](f, {"codex": {"known": True, "at": now_, "five_hour": {"left": 10}, "week": {"left": 70}},
                            "codex_live": {"known": True, "at": now_}})
            self.assertIn("ChatGPT sắp hết", NS["balance_md"](t))
            # người dùng yêu cầu giao GPT mà Claude không giao -> cảnh báo trong thẻ
            NS.update(workers_on=lambda t: ["codex"], subtasks=lambda t: [])
            w = {"started_ts": time.time() - 60, "ended_ts": time.time()}
            t2 = {"id": "BL2", "pm": "claude", "_prefs": {"who": "gpt", "gpt_part": "UI"}}
            NS["turn_check"](t2, w)
            self.assertIn("Chưa giao ChatGPT", w["warn"])
            self.assertIn("BẮT BUỘC giao codex phần: UI", NS["prefs_md"](t2, ["codex"]))
            # lượt dài, ChatGPT dư, không giao -> lượt sau bắt buộc giao
            NS["wjson"](f, {"codex": {"known": True, "at": now_, "five_hour": {"left": 90}, "week": {"left": 70}},
                            "codex_live": {"known": True, "at": now_}})
            t3 = {"id": "BL3", "pm": "claude", "_prefs": {}}
            NS["turn_check"](t3, {"started_ts": time.time() - 1200, "ended_ts": time.time()})
            self.assertTrue(t3.get("_owe_gpt"))
            self.assertIn("BẮT BUỘC lượt này giao", NS["balance_md"](t3))
        finally:
            NS.update(old)
            if bak is None:
                f.unlink(missing_ok=True)
            else:
                f.write_bytes(bak)

    def test_live_usage_every_4h(self):
        f = Path(NS["USAGE_F"])
        bak = f.read_bytes() if f.exists() else None
        calls = []
        old = {k: NS[k] for k in ("codex_usage_live", "codex_usage")}
        NS["codex_usage"] = lambda: {"known": True, "at": 100, "week": {"left": 56}}
        NS["codex_usage_live"] = lambda *a, **k: calls.append(1) or {"known": True, "at": int(time.time()), "live": True, "week": {"left": 37}}
        try:
            f.unlink(missing_ok=True)
            self.assertEqual(NS["usage_refresh"](force=True)["codex"]["week"]["left"], 37)   # chưa có số trực tiếp: hỏi luôn
            NS["usage_refresh"](force=True)
            self.assertEqual(len(calls), 1)                                   # chưa quá 4 giờ: không hỏi lại
            NS["usage_state"](force=True)
            self.assertEqual(len(calls), 2)                                   # bấm làm mới: hỏi lại
        finally:
            NS.update(old)
            if bak is None:
                f.unlink(missing_ok=True)
            else:
                f.write_bytes(bak)

    def test_code_rule_delegates(self):
        t = {"id": "CR1", "text": "x", "mode": "code", "kind": "code", "folder": "01 - C", "pdir": tempfile.mkdtemp()}
        NS["write_claude_md"](t)
        md = (NS["wdir"](t) / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertNotIn("chỉ khi có lợi rõ", md)
        self.assertIn("soát diff", md)


class V154(unittest.TestCase):
    """15.4: ChatGPT tự soát code sau lượt Code; lệnh check page (5 cỡ màn hình); chữ đếm "ChatGPT: x/y việc xong"."""
    def test_phase_label(self):
        src = (Path(__file__).resolve().parent.parent / "web" / "server.py").read_text(encoding="utf-8")
        self.assertIn('f"ChatGPT: {len(ws) - n_run}/{len(ws)} việc xong"', src)

    def test_note_edit_and_due(self):
        t = {"id": "RV1", "kind": "code", "pm": "claude", "wi": 0, "messages": [{"role": "work", "started_ts": time.time()}]}
        NS["note_edit"](t, {"name": "Edit", "input": {"file_path": "C:/p/app.py"}})
        NS["note_edit"](t, {"name": "Write", "input": {"file_path": "C:/p/notes.md"}})      # không phải code: không soát
        NS["note_edit"](t, {"name": "Read", "input": {"file_path": "C:/p/x.py"}})
        w = t["messages"][0]
        self.assertEqual(w["edited"], ["C:/p/app.py"])
        old = {k: NS[k] for k in ("workers_on", "gpt_room", "usage_block", "policy_check")}
        NS.update(workers_on=lambda t: ["codex"], gpt_room=lambda: ("spare", 90, 90), usage_block=lambda *a, **k: 0, policy_check=lambda ai: "")
        try:
            self.assertTrue(NS["review_due"](t, w))
            self.assertFalse(NS["review_due"]({**t, "_prefs": {"who": "claude"}}, w))     # "Claude tự làm": không soát
            self.assertFalse(NS["review_due"]({**t, "kind": None}, w))                     # chỉ Code mode
            NS["gpt_room"] = lambda: ("low", 10, 50)
            self.assertFalse(NS["review_due"](t, w))                                       # ChatGPT sắp hết: không soát
        finally:
            NS.update(old)

    def test_run_review(self):
        d = Path(tempfile.mkdtemp())
        (d / "app.py").write_text("x = 1\n", encoding="utf-8")
        t = {"id": "RV2", "kind": "code", "pm": "claude", "pdir": str(d), "messages": []}
        w = {"edited": [str(d / "app.py")]}
        seen = []

        def fake_run(cmd, cwd, timeout, env=None):
            seen.append(cmd)
            Path(cmd[cmd.index("--output-last-message") + 1]).write_text(
                'Kết quả:\n{"issues": [{"file": "app.py", "line": 1, "severity": "cao", "problem": "chia cho 0", "fix": "kiểm tra 0"}]}',
                encoding="utf-8")
            return 0, "", "", False
        old = {k: NS[k] for k in ("run_limited", "find_bin", "tsave")}
        NS.update(run_limited=fake_run, find_bin=lambda *a: "codex", tsave=lambda t: None)
        try:
            NS["run_review"](t, w)
        finally:
            NS.update(old)
        self.assertIn("read-only", seen[0])                                  # ChatGPT chỉ đọc, không sửa file
        self.assertEqual((w["review"]["status"], w["review"]["n"]), ("done", 1))
        md = NS["review_md"](t)
        self.assertIn("chia cho 0", md)
        self.assertEqual(NS["review_md"](t), "")                               # chỉ gửi 1 lần

    def test_check_page(self):
        if not NS["find_browser"]():
            self.skipTest("máy không có Edge/Chrome")
        d = Path(tempfile.mkdtemp())
        (d / "t.html").write_text('<!doctype html><meta name=viewport content="width=device-width"><div style="width:700px">x</div>'
                                  '<div style="width:60px;overflow:hidden;white-space:nowrap">chữ rất dài bị cắt</div>'
                                  '<button style="width:18px;height:18px">x</button><script>console.error("e1")</script>', encoding="utf-8")
        r = NS["check_page"](str(d / "t.html"), d / "out", 300, only=["phone"])
        v = r["viewports"][0]
        self.assertFalse(r["pass"])
        self.assertGreater(v["overflowX"], 0)
        self.assertTrue(v["clipped"] and v["small"] and v["errors"])
        self.assertTrue(Path(v["shot"]).is_file())
        (d / "ok.html").write_text('<!doctype html><meta name=viewport content="width=device-width"><p>Xin chào</p>', encoding="utf-8")
        self.assertTrue(NS["check_page"](str(d / "ok.html"), d / "out2", 300, only=["phone", "desktop"])["pass"])

    def test_code_rule_check_page(self):
        t = {"id": "CP4", "text": "x", "mode": "code", "kind": "code", "folder": "01 - C", "pdir": tempfile.mkdtemp()}
        NS["write_claude_md"](t)
        md = (NS["wdir"](t) / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertIn("check page <url>", md)
        self.assertNotIn("--screenshot=<file.png>", md)


class Parallel(unittest.TestCase):
    """v15.5: chia việc độc lập chạy song song, giao xong làm tiếp rồi mới chờ, wait --any xử lý từng việc xong sớm."""

    def _dirs(self, *sts):
        d = Path(tempfile.mkdtemp())
        out = []
        for i, s in enumerate(sts):
            v = d / f"S{i + 1}" / "v1"
            v.mkdir(parents=True)
            NS["wjson"](v / "status.json", {"status": s, "worker": "codex"})
            out.append(v)
        return out

    def _wait(self, *argv):
        import contextlib
        buf = io.StringIO()
        t0 = time.time()
        with contextlib.redirect_stdout(buf), self.assertRaises(SystemExit) as cm:
            NS["cmd_wait"]([str(x) for x in argv])
        return cm.exception.code, json.loads(buf.getvalue().strip().splitlines()[-1]), time.time() - t0

    def test_wait_any_returns_on_first_done(self):
        a, b = self._dirs("running", "running")
        threading.Timer(1, lambda: NS["wjson"](b / "status.json", {"status": "completed", "worker": "codex"})).start()
        code, res, dt = self._wait("--any", a.parent, b.parent, 20)
        self.assertEqual(code, 0)
        self.assertLess(dt, 10)                                                 # không đợi S1 (vẫn chạy)
        st = {Path(x["dir"]).parent.name: x["status"] for x in res}
        self.assertEqual(st, {"S1": "running", "S2": "completed"})

    def test_wait_any_failed_and_all(self):
        a, b = self._dirs("running", "running")
        threading.Timer(1, lambda: NS["wjson"](b / "status.json", {"status": "failed", "error": "x"})).start()
        self.assertEqual(self._wait("--any", a, b, 20)[0], 1)                   # việc xong bị lỗi -> mã lỗi
        a, b = self._dirs("completed", "running")
        code, res, dt = self._wait(a, b, 4)                                     # không --any: chờ hết, hết giờ -> mã lỗi
        self.assertEqual(code, 1)
        self.assertGreaterEqual(dt, 3.5)
        a, b = self._dirs("completed", "completed")
        self.assertEqual(self._wait("--any", a, b, 20)[0], 0)                   # đã xong hết: trả về ngay

    def test_prompt_parallel_rules(self):
        old_on, old_free = NS["workers_on"], NS["free_setup"]
        NS["workers_on"], NS["free_setup"] = (lambda t: ["codex"]), (lambda: False)
        try:
            t = {"id": "PL1", "text": "x", "mode": "balanced", "folder": "04 - Song song"}
            NS["write_claude_md"](t)
            md = (NS["wdir"](t) / "CLAUDE.md").read_text(encoding="utf-8")
        finally:
            NS["workers_on"], NS["free_setup"] = old_on, old_free
        self.assertIn("research 5 network = 5 việc", md)
        self.assertNotIn("việc nhẹ thì gộp, không chia vụn", md)
        self.assertIn("giao xong KHÔNG chờ ngay", md)
        self.assertIn("wait --any", md)
        self.assertIn("research, viết nội dung: KHÔNG dùng", md)


class V156(unittest.TestCase):
    """15.6: outdir đúng dù Claude cd vào thư mục con; sản phẩm lỡ nằm trong nháp .work được chuyển sang OUTPUT;
    phiên đăng nhập Claude hết hạn: tự chạy lại 1 lần, vẫn lỗi thì báo cách đăng nhập lại."""

    def _task(self, tid):
        t = {"id": tid, "text": "x", "mode": "balanced", "folder": "15 - " + tid, "pm": "claude", "messages": [],
             "session_started": True, "status": "running"}
        NS["TASKS"][tid] = t
        w = NS["wdir"](t)
        w.mkdir(parents=True, exist_ok=True)
        (w / ".turn").write_text("T1", encoding="utf-8")
        return t, w

    def test_outdir_from_subdir(self):
        t, w = self._task("OD1")
        (w / "scripts").mkdir(exist_ok=True)
        code = NS["out_dir"](t) / "code"
        code.mkdir(exist_ok=True)
        for cwd in (w, w / "scripts", code):
            g = NS["group_dir"](cwd, "Playable-toi-uu")
            self.assertEqual(g, NS["out_dir"](t) / "Playable-toi-uu", cwd)           # không nằm trong .work
        r = subprocess.run([sys.executable, str(SRC / "app.py"), "outdir", "Playable-toi-uu"], cwd=str(w / "scripts"),
                           capture_output=True, text=True, encoding="utf-8", env=dict(os.environ, AIO_WORK=""))
        self.assertEqual(Path(r.stdout.strip()), NS["out_dir"](t) / "Playable-toi-uu")

    def test_rescue_scratch(self):
        t, w = self._task("RS1")
        (w / "Playable-toi-uu").mkdir()
        (w / "Playable-toi-uu" / "Unity_Ply30.html").write_text("x", encoding="utf-8")
        (w / "work" / "S1").mkdir(parents=True)
        (w / "work" / "S1" / "r.md").write_text("x", encoding="utf-8")
        txt = f"File nằm ở: `{w / 'Playable-toi-uu'}\\` . Nháp worker: `{w / 'work' / 'S1'}`"
        out, = NS["rescue_scratch"](t, txt)
        dst = NS["out_dir"](t) / "Playable-toi-uu"
        self.assertTrue((dst / "Unity_Ply30.html").is_file())
        self.assertFalse((w / "Playable-toi-uu").exists())
        self.assertIn(str(dst), out)
        self.assertNotIn(str(w / "Playable-toi-uu"), out)
        self.assertTrue((w / "work" / "S1" / "r.md").is_file())                     # nháp nội bộ không chuyển
        fs, fd = NS["new_files"](t, time.time() - 60, out)
        self.assertIn("Playable-toi-uu/Unity_Ply30.html", fs)
        self.assertEqual(NS["product_dir"](t, fs, fd), str(dst))
        self.assertEqual(NS["rescue_scratch"](t, "không có đường dẫn"), ["không có đường dẫn"])

    def test_rescue_file_collision_many(self):
        t, w = self._task("RS2")
        (w / "scripts").mkdir()
        (w / "scripts" / "build.py").write_text("s", encoding="utf-8")
        (w / "scripts" / "report.html").write_text("r", encoding="utf-8")
        for n in ("A", "B"):
            (w / n).mkdir()
            (w / n / "x.html").write_text(n, encoding="utf-8")
        exist = NS["group_dir"](w, "A")                                             # worker đã xuất A/x.html lượt này
        (exist / "x.html").write_text("worker", encoding="utf-8")
        txt = f"Báo cáo: `{w / 'scripts' / 'report.html'}`. A: `{w / 'A'}` và B: `{w / 'B'}`"
        q = f"Dùng bản ở `{w / 'B'}`?\nA - Có\nB - Không"
        out, q2 = NS["rescue_scratch"](t, txt + "\n\n" + q, q)
        od = NS["out_dir"](t)
        self.assertTrue((w / "scripts" / "build.py").is_file())                     # nêu 1 file: chỉ chuyển file đó
        self.assertTrue((od / "report" / "report.html").is_file())
        self.assertEqual((od / "A" / "x.html").read_text(encoding="utf-8"), "worker")   # không ghi đè bản worker
        self.assertEqual((od / "A" / "x_2.html").read_text(encoding="utf-8"), "A")
        self.assertTrue((od / "B" / "x.html").is_file())                            # thư mục thứ 2 cũng được chuyển
        self.assertNotIn(str(w), out)
        self.assertIn(str(od / "B"), q2)                                            # câu hỏi A/B (trường q) cũng sửa đường dẫn
        self.assertNotIn(str(w), q2)

    def _turn(self, t, result, nxt=None):
        NS["tmsg"](t, "work", "", status="running", started_ts=time.time(), steps=[])
        t["status"] = "running"
        ev = json.dumps({"type": "result", "is_error": True, "result": result})
        p = subprocess.Popen([sys.executable, "-c", f"print({ev!r})"], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             text=True, encoding="utf-8")
        NS["watch"](t, p, nxt or {"kind": "followup", "text": "export lại file đi"})

    def test_auth_expired_retry_then_tell(self):
        t, w = self._task("AU1")
        e401 = "Failed to authenticate. API Error: 401 OAuth access token has expired. Re-authenticate to continue."
        self._turn(t, e401)
        self.assertEqual(t["status"], "queued")                                    # tự chạy lại đúng lượt đó
        self.assertEqual(t["next"], {"kind": "followup", "text": "export lại file đi", "auth_retry": 1})
        self.assertGreater(t["hold_until"], time.time())
        self.assertFalse(any(m.get("kind") == "error" for m in t["messages"]))
        nx = t.pop("next")
        t.pop("hold_until")
        self._turn(t, e401, nx)                                                     # lần 2 vẫn lỗi -> báo cách đăng nhập lại
        self.assertEqual(t["status"], "failed")
        self.assertIn("Đăng nhập", t["messages"][-1]["text"])
        self._turn(t, e401)                                                         # yêu cầu mới: lại được thử 1 lần
        self.assertEqual(t["status"], "queued")
        t2, _ = self._task("AU2")
        self._turn(t2, "Lỗi khác: exit 1")                                          # lỗi thường: như cũ
        self.assertEqual(t2["status"], "failed")
        self.assertEqual(t2["messages"][-1]["text"], "Lỗi khác: exit 1")


class V157(unittest.TestCase):
    """15.7: task tạo từ bản cũ xuất đúng OUTPUT (không ra _AI-Orchestrator/tasks/<nhóm>), dọn thư mục lạc của bản cũ;
    viết nội dung trả bằng chữ; worker không mở ứng dụng giao diện để kiểm tra."""

    def test_legacy_worker_exports_to_output(self):
        root = Path(tempfile.mkdtemp())
        proj = root / "_AI-Orchestrator" / "tasks" / "261123-1"                  # nháp task bản cũ = thư mục dữ liệu task
        (proj / "tasks").mkdir(parents=True)
        (proj / ".turn").write_text("T1", encoding="utf-8")
        (proj / "tasks" / "B1.md").write_text("Viết brief\nViết brief GOAT Kitchen", encoding="utf-8")
        out = root / "Minh Hoàng - UA" / "261123-1 Mini Soccer"
        out.mkdir(parents=True)
        seen = []

        def fake_run(cmd, cwd, timeout, env=None):
            seen.append(cmd)
            (Path(cwd) / "brief.txt").write_text("brief", encoding="utf-8")
            (Path(cwd) / "result.md").write_text("xong", encoding="utf-8")
            return 0, "", "", False
        keys = ("run_limited", "find_bin", "usage_block", "worker_slot")
        old = {k: NS[k] for k in keys}
        NS.update(run_limited=fake_run, find_bin=lambda *a: "codex", usage_block=lambda *a, **k: 0, worker_slot=lambda: None)
        env_old = {k: os.environ.get(k) for k in ("AIO_WCHILD", "AIO_WATCH", "AIO_WORK", "AIO_OUT")}
        os.environ.update(AIO_WCHILD="1", AIO_WATCH="0", AIO_WORK=str(proj), AIO_OUT=str(out))
        cwd = os.getcwd()
        os.chdir(proj)
        try:
            with self.assertRaises(SystemExit):
                NS["cmd_worker"](["codex", "--task", "tasks/B1.md", "--out", "work/B1", "--group", "brief_goat_kitchen"])
            self.assertEqual(NS["group_dir"](proj, "brief_goat_kitchen"), out / "brief_goat_kitchen")   # lệnh outdir
        finally:
            os.chdir(cwd)
            NS.update(old)
            for k, x in env_old.items():
                os.environ.pop(k, None) if x is None else os.environ.__setitem__(k, x)
        st = json.loads((proj / "work" / "B1" / "v1" / "status.json").read_text(encoding="utf-8"))
        self.assertEqual(st["export_dir"], str(out / "brief_goat_kitchen"))
        self.assertTrue((out / "brief_goat_kitchen" / "brief.txt").is_file())
        self.assertFalse((proj.parent / "brief_goat_kitchen").exists())          # không còn thư mục lạc ở tasks/
        self.assertIn("Không mở ứng dụng có giao diện", seen[0][-1])

    def test_fix_stray_groups(self):
        t = {"id": "LG1", "text": "x", "mode": "balanced", "folder": "15 - LG1", "legacy": True, "messages": []}
        td = NS["tdir"](t)
        td.mkdir(parents=True, exist_ok=True)
        NS["wjson"](td / ".groups.json", {"brief": {"turn": "1", "dir": "brief"}, "x": {"turn": "1", "dir": "../evil"}})
        stray = td.parent / "brief"
        stray.mkdir(exist_ok=True)
        (stray / "a.docx").write_text("same", encoding="utf-8")
        (stray / "b.txt").write_text("lạc", encoding="utf-8")
        dst = NS["out_dir"](t) / "brief"
        dst.mkdir(parents=True, exist_ok=True)
        (dst / "a.docx").write_text("same", encoding="utf-8")                   # Claude đã chép tay bản giống hệt
        (dst / "b.txt").write_text("khác hẳn", encoding="utf-8")
        NS["fix_stray_groups"](t)
        self.assertFalse(stray.exists())
        self.assertEqual(sorted(f.name for f in dst.iterdir()), ["a.docx", "b.txt", "b_2.txt"])
        self.assertEqual((dst / "b_2.txt").read_text(encoding="utf-8"), "lạc")
        self.assertTrue(td.is_dir())                                               # thư mục task không bị đụng

    def test_prompt_write_as_text(self):
        t = {"id": "WT1", "text": "gpt viết brief", "mode": "balanced", "folder": "15 - WT1"}
        NS["write_claude_md"](t)
        md = (NS["wdir"](t) / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertIn("Viết nội dung (brief, kịch bản", md)
        self.assertIn("chỉ làm Word/Excel/PDF khi người dùng yêu cầu", md)


class V158(unittest.TestCase):
    """15.8: cloudflared mồ côi giữ khoá cloudflared.log -> bật lại kết nối máy khác/điện thoại lỗi WinError 32 mãi."""

    def test_restart_with_orphan_and_locked_log(self):
        data = NS["DATA"]
        log = data / "cloudflared.log"
        if log.is_file():
            log.unlink()
        log.mkdir(parents=True, exist_ok=True)                                     # giả lập file log bị khoá (unlink lỗi)
        NS["wjson"](data / "remote.json", {"pid": 111, "url": "https://old-dead.trycloudflare.com"})
        killed, real_run, pubs = [], NS["subprocess"].run, []

        spawns = []

        def fake_run(cmd, **kw):
            if "--logfile" in cmd:                                                  # khởi động cloudflared (qua tiến trình trung gian)
                spawns.append(1)                                                    # lần 1: Cloudflare lỗi (có địa chỉ API), lần 2: được link
                Path(cmd[cmd.index("--logfile") + 1]).write_text(
                    'ERR failed to request quick Tunnel: Post "https://api.trycloudflare.com/tunnel": tls: server did not echo\n'
                    if len(spawns) == 1 else "INF https://new-link-abc.trycloudflare.com\n", encoding="utf-8")
                return subprocess.CompletedProcess(cmd, 0, f"{221 + len(spawns)}\n", "")
            return real_run(cmd, **kw)
        keys = ("remote_server", "remote_alive", "remote_kill", "remote_orphans", "cf_download", "remote_publish", "cf_spawn_creds")
        old = {k: NS[k] for k in keys}
        creds = []
        NS.update(remote_server=lambda: True, remote_alive=lambda u: False, remote_kill=lambda p: killed.append(p),
                  remote_orphans=lambda: [333], cf_download=lambda: Path("cloudflared.exe"),
                  cf_spawn_creds=lambda exe, log: (creds.append(1), ("https://new-link-abc.trycloudflare.com", 223, ""))[1],
                  remote_publish=lambda msg=None: pubs.append(msg or NS["REMOTE"]["url"]))
        NS["subprocess"].run = fake_run
        try:
            NS["remote_start"]()
        finally:
            NS.update(old)
            NS["subprocess"].run = real_run
            shutil.rmtree(log, ignore_errors=True)
        self.assertEqual(NS["REMOTE"]["state"], "on", NS["REMOTE"])
        self.assertEqual(NS["REMOTE"]["url"], "https://new-link-abc.trycloudflare.com")
        self.assertIn(111, killed)                                                 # tiến trình ghi trong remote.json
        self.assertIn(333, killed)                                                 # tiến trình mồ côi
        self.assertEqual(pubs, ["starting", "https://new-link-abc.trycloudflare.com"])   # báo đang tạo trước, link mới sau
        self.assertEqual((len(spawns), len(creds)), (1, 1))                        # cloudflared lỗi xin link -> thử ngay cách Python xin link
        self.assertIn(222, killed)                                                 # không nhận nhầm địa chỉ API làm link
        self.assertEqual(NS["rjson"](data / "remote.json")["pid"], 223)
        self.assertEqual(NS["rjson"](data / "remote.json")["url"], "https://new-link-abc.trycloudflare.com")

    def test_alive_when_dns_filtered(self):
        import socket
        import urllib.error
        data, url = NS["DATA"], "https://yield-abc.trycloudflare.com"
        NS["wjson"](data / "remote.json", {"pid": 24200, "url": url})
        (data / "cloudflared.log").write_text(f'{{"message":"Visit it at {url}"}}\n{{"message":"Registered tunnel connection"}}\n',
                                              encoding="utf-8")
        import urllib.request as ur
        old_open, old_orph = ur.urlopen, NS["remote_orphans"]

        def dns_fail(*a, **k):
            raise urllib.error.URLError(socket.gaierror(11001, "getaddrinfo failed"))
        ur.urlopen = dns_fail
        old_ready = NS["remote_ready"]
        NS["remote_ready"] = lambda: "gone"                                        # cloudflared bản cũ (không có /ready)
        try:
            NS["remote_orphans"] = lambda: [24200]
            self.assertTrue(NS["remote_alive"](url))                               # DNS công ty chặn: cloudflared vẫn chạy -> còn sống
            NS["remote_orphans"] = lambda: []
            self.assertFalse(NS["remote_alive"](url))                              # cloudflared đã chết -> chết thật
            ur.urlopen = lambda *a, **k: (_ for _ in ()).throw(urllib.error.URLError(ConnectionRefusedError()))
            NS["remote_orphans"] = lambda: [24200]
            self.assertFalse(NS["remote_alive"](url))                              # lỗi khác DNS: như cũ
        finally:
            ur.urlopen, NS["remote_orphans"], NS["remote_ready"] = old_open, old_orph, old_ready
            (data / "cloudflared.log").unlink(missing_ok=True)

    def test_alive_uses_local_ready(self):
        import urllib.request as ur
        old_open, old_ready = ur.urlopen, NS["remote_ready"]
        ur.urlopen = lambda *a, **k: (_ for _ in ()).throw(AssertionError("không được đi vòng qua Internet"))
        try:
            NS["remote_ready"] = lambda: "ok"
            self.assertTrue(NS["remote_alive"]("https://x.trycloudflare.com"))
            NS["remote_ready"] = lambda: "down"                                    # mất nối tạm (máy vừa ngủ dậy)
            self.assertFalse(NS["remote_alive"]("https://x.trycloudflare.com"))
        finally:
            ur.urlopen, NS["remote_ready"] = old_open, old_ready
        src = (SRC / "features" / "remote.py").read_text(encoding="utf-8")
        body = src.split("def remote_watch", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("> 300", body)                                               # chờ 5 phút trước khi tạo link mới
        self.assertIn("keep_awake(", body)

    def test_keep_awake_toggle(self):
        calls = []
        if NS["IS_WIN"]:
            import ctypes
            real = ctypes.windll.kernel32.SetThreadExecutionState
            ctypes.windll.kernel32.SetThreadExecutionState = lambda f: calls.append(f) or 1
        try:
            NS["KEEP_AWAKE"]["on"] = False
            NS["keep_awake"](True)
            NS["keep_awake"](True)                                                 # gọi lặp: không gọi lại hệ điều hành
            NS["keep_awake"](False)
        finally:
            if NS["IS_WIN"]:
                ctypes.windll.kernel32.SetThreadExecutionState = real
        if NS["IS_WIN"]:
            self.assertEqual(calls, [0x80000001, 0x80000000])

    def test_watch_keeps_pid_file(self):
        src = (SRC / "features" / "remote.py").read_text(encoding="utf-8")
        body = src.split("def remote_watch", 1)[1].split("\ndef ", 1)[0]
        self.assertNotIn("unlink", body)                                           # không xoá remote.json trước khi dừng tiến trình cũ


class V163(unittest.TestCase):
    """16.3: Claude kết thúc lượt mà không làm/không trả lời (sau thông báo lệnh nền cũ: "No response requested.")
    -> app chạy lại đúng yêu cầu 1 lần thay vì hiện "Xong." rỗng."""

    def _turn(self, t, result, nxt):
        NS["tmsg"](t, "work", "", status="running", started_ts=time.time(), steps=[])
        t["status"] = "running"
        ev = json.dumps({"type": "result", "is_error": False, "result": result})
        p = subprocess.Popen([sys.executable, "-c", f"print({ev!r})"], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             text=True, encoding="utf-8")
        NS["watch"](t, p, nxt)

    def test_empty_reply_reruns_once(self):
        t = {"id": "ER1", "text": "x", "mode": "code", "kind": "code", "folder": "16 - ER1", "pm": "claude", "messages": [],
             "session_started": True}
        NS["TASKS"]["ER1"] = t
        NS["wdir"](t).mkdir(parents=True, exist_ok=True)
        old_after = NS["after_turn"]
        NS["after_turn"] = lambda *a, **k: None      # luồng dọn nháp chạy nền xoá .work giữa 2 lượt test (race, không liên quan)
        self.addCleanup(NS.__setitem__, "after_turn", old_after)
        try:
            ask = {"kind": "followup", "text": "bản 1.5 bỏ add in parcel"}
            self._turn(t, "No response requested.", ask)
            self.assertEqual(t["status"], "queued")
            self.assertEqual(t["next"]["empty_retry"], 1)
            self.assertTrue(t["next"]["text"].endswith("bản 1.5 bỏ add in parcel"))
            self.assertFalse(any(m.get("role") == "claude" for m in t["messages"]))       # không hiện "Xong." rỗng
            self.assertIn("không làm lại phần đã xong", t["next"]["text"])
            nx = t.pop("next")
            self.assertIn("bản 1.5 bỏ add in parcel", NS["_build_prompt"](t, nx))          # lời nhắc thật có cả yêu cầu + lời dặn
            self._turn(t, "", nx)                                                          # lần 2 vẫn rỗng: báo lỗi, không lặp
            self.assertEqual(t["status"], "failed")
            self.assertIn("Tiếp tục", t["messages"][-1]["text"])
            self._turn(t, "Xong.", {"kind": "followup", "text": "đổi màu nút"})            # "Xong." thật sau khi làm: giữ như cũ
            self.assertEqual((t["status"], t["messages"][-1]["text"]), ("done", "Xong."))
            self._turn(t, "Đã build bản 1.5.", {"kind": "followup", "text": "build"})       # trả lời thật: như cũ
            self.assertEqual(t["messages"][-1]["text"], "Đã build bản 1.5.")
        finally:
            NS["TASKS"].pop("ER1", None)

    def test_empty_reply_keeps_redirect_and_timer(self):
        t = {"id": "ER3", "text": "x", "mode": "code", "kind": "code", "folder": "16 - ER3", "pm": "claude", "messages": [],
             "session_started": True}
        NS["TASKS"]["ER3"] = t
        w = NS["wdir"](t)
        (w / "tasks").mkdir(parents=True, exist_ok=True)
        try:
            t["_redirect"] = {"text": "thêm nút xanh", "files": ["a.png"]}                 # tin gửi thêm đúng lúc trả lời rỗng
            self._turn(t, "No response requested.", {"kind": "followup", "text": "bản 1.5"})
            self.assertEqual(t["status"], "queued")
            self.assertTrue(t["next"]["text"].endswith("bản 1.5\n\nthêm nút xanh"))
            self.assertEqual(t["next"]["files"], ["a.png"])
            t.pop("next")
            hh = time.strftime("%H:%M", time.localtime(time.time() + 3600))
            (w / "tasks" / "resume_at.txt").write_text(hh + "\nchờ Actions build", encoding="utf-8")
            self._turn(t, "", {"kind": "followup", "text": "build"})                       # đã hẹn giờ: giữ giờ hẹn, không chạy lại
            self.assertEqual(t["next"]["kind"], "timer")
            self.assertTrue(t.get("hold_timer"))
        finally:
            NS["TASKS"].pop("ER3", None)

    def test_rule_no_background_then_end(self):
        t = {"id": "ER2", "text": "x", "mode": "code", "kind": "code", "folder": "16 - ER2", "pdir": tempfile.mkdtemp()}
        NS["write_claude_md"](t)
        md = (NS["wdir"](t) / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertIn("không chạy lệnh nền (run_in_background) rồi kết thúc lượt", md)


class V164(unittest.TestCase):
    """16.4: Claude trả lời đầy đủ giữa lượt, chạy thêm lệnh rồi kết thúc bằng 1 câu ngắn -> app ghép lại, không mất câu trả lời."""

    def _run(self, t, events):
        time.sleep(0.3)                                                                 # lượt trước xong: app dọn nháp ở nền
        NS["wdir"](t).mkdir(parents=True, exist_ok=True)
        NS["tmsg"](t, "work", "", status="running", started_ts=time.time(), steps=[])
        t["status"] = "running"
        src = "\n".join(json.dumps(e, ensure_ascii=False) for e in events)
        p = subprocess.Popen([sys.executable, "-c", "import sys;sys.stdout.reconfigure(encoding='utf-8');print(sys.argv[1])", src],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
        NS["watch"](t, p, {"kind": "followup", "text": "rule bắt file của app là gì"})

    def test_answer_mid_turn_is_kept(self):
        t = {"id": "MR1", "text": "x", "mode": "code", "kind": "code", "folder": "16 - MR1", "pm": "claude", "messages": [],
             "session_started": True}
        NS["TASKS"]["MR1"] = t
        NS["wdir"](t).mkdir(parents=True, exist_ok=True)
        ans = ("Lý do bạn thử mấy file đều không được: Chrome profile bạn đang dùng (Profile 1) vẫn chạy extension cũ, chưa nạp "
               "lại sau khi Parcel lên 1.6.5. Ở bản cũ, chức năng tự nhận file mặc định tắt, nên Chrome tự tải cả 3 file Drive. "
               "Cách khắc phục: khởi động lại Chrome.")
        short = "Tôi đã ghi việc này vào danh sách bản sau (mục 10)."
        ev = [{"type": "assistant", "message": {"content": [{"type": "text", "text": "Tôi xem log của Parcel."}]}},
              {"type": "assistant", "message": {"content": [{"type": "text", "text": ans}]}},
              {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Edit", "input": {"file_path": "docs/a.md"}}]}},
              {"type": "user", "message": {"content": [{"type": "tool_result", "content": "ok"}]}},
              {"type": "assistant", "message": {"content": [{"type": "text", "text": short}]}},
              {"type": "result", "is_error": False, "result": short}]
        try:
            self._run(t, ev)
            out = t["messages"][-1]["text"]
            self.assertTrue(out.startswith(ans), out)
            self.assertTrue(out.endswith(short))
            self.assertNotIn("Tôi xem log", out)                                        # câu dẫn ngắn không bị ghép
            long_final = ans + " Thêm: bật lại extension trong chrome://extensions."
            self._run(t, ev[:-1] + [{"type": "result", "is_error": False, "result": long_final}])
            self.assertEqual(t["messages"][-1]["text"], long_final)                     # câu cuối đã đầy đủ: giữ nguyên
            n = len(t["messages"])
            self._run(t, ev[:2] + [{"type": "result", "is_error": False, "result": "No response requested."}])
            self.assertEqual(t["status"], "queued")                                    # đoạn dài giữa lượt không che lỗi trả lời rỗng
            self.assertFalse(any(m.get("role") == "claude" for m in t["messages"][n:]))
            t.pop("next")
            self._run(t, ev[:2] + [{"type": "result", "is_error": False, "result": '{"issues": []}'}])
            self.assertEqual(t["messages"][-1]["text"], '{"issues": []}')               # JSON: giữ nguyên định dạng
        finally:
            NS["TASKS"].pop("MR1", None)

    def test_rule_final_message(self):
        t = {"id": "MR2", "text": "x", "mode": "balanced", "folder": "16 - MR2"}
        NS["write_claude_md"](t)
        self.assertIn("Người dùng chỉ thấy tin CUỐI của lượt", (NS["wdir"](t) / "CLAUDE.md").read_text(encoding="utf-8"))


class V165(unittest.TestCase):
    """16.5: nhanh hơn, ít token hơn, máy không đơ; link bấm được; số (1) trên tab hết khi đã xem; bộ nhớ không còn dòng cụt."""
    GLANCE_S2 = ("Research web: trùng tên \"Glance\" và cách đọc nhiệt độ CPU/GPU trên Windows từ Rust\n\n## Mục tiêu\nXác minh 2 rủi ro.\n\n"
                 "## Cần trả lời\nA. Trùng tên \"Glance\":\n- Các app nổi tiếng tên Glance.\n- Nhãn hiệu.\n- Gợi ý 5 tên thay thế.\n"
                 "B. Nhiệt độ:\n- CPU: WMI.\n- GPU: NVML.\nC. Crate Rust: tray-icon.\nD. Phím Print Screen.\n\n## Ràng buộc\n- Không bịa.\n"
                 "- Tiếng Việt.\n\n## Xong khi\nCó file report.md.")

    def _run_worker(self, task_txt, args=(), files=(), result="Kết quả: OK"):
        proj = Path(tempfile.mkdtemp()) / "01 - P" / ".work"
        (proj / "tasks").mkdir(parents=True)
        (proj / "tasks" / "S1.md").write_text(task_txt, encoding="utf-8")
        inp = proj.parent / "input"
        inp.mkdir()
        for n in files:
            (inp / n).write_text("x", encoding="utf-8")
        seen = []

        def fake_run(cmd, cwd, timeout, env=None):
            seen.append(cmd)
            (Path(cwd) / "result.md").write_text(result, encoding="utf-8")
            return 0, "", "", False
        keys = ("run_limited", "find_bin", "usage_block", "worker_slot")
        old = {k: NS[k] for k in keys}
        NS.update(run_limited=fake_run, find_bin=lambda *a: "codex", usage_block=lambda *a, **k: 0, worker_slot=lambda: None)
        env_old = {k: os.environ.get(k) for k in ("AIO_WCHILD", "AIO_WATCH", "AIO_INPUT")}
        os.environ.update(AIO_WCHILD="1", AIO_WATCH="0", AIO_INPUT=str(inp))
        cwd = os.getcwd()
        os.chdir(proj)
        out = io.StringIO()
        try:
            import contextlib
            with self.assertRaises(SystemExit), contextlib.redirect_stdout(out):
                NS["cmd_worker"](["codex", "--task", "tasks/S1.md", "--out", "work/S1", *args])
        finally:
            os.chdir(cwd)
            NS.update(old)
            for k, x in env_old.items():
                os.environ.pop(k, None) if x is None else os.environ.__setitem__(k, x)
        st = json.loads((proj / "work" / "S1" / "v1" / "status.json").read_text(encoding="utf-8"))
        return proj, seen, st

    def test_research_too_broad_rejected_fast(self):
        self.assertTrue(NS["is_research"](self.GLANCE_S2))
        self.assertGreater(NS["research_items"](self.GLANCE_S2), NS["RESEARCH_MAX_Q"])
        self.assertIn("quá rộng", NS["too_broad"](self.GLANCE_S2))
        ok = "Research web: BatteryHub có CLI không\n\n## Cần trả lời\n1. Repo nào.\n2. Có --json không.\n\n## Ràng buộc\n- a\n- b\n- c\n- d\n- e"
        self.assertEqual(NS["too_broad"](ok), "")                   # Ràng buộc không tính là câu hỏi
        self.assertEqual(NS["too_broad"]("Viết 10 caption\n- a\n- b\n- c\n- d\n- e\n- f\n- g\n- h"), "")   # không phải tra cứu
        env_old = os.environ.pop("AIO_WCHILD", None)
        proj = Path(tempfile.mkdtemp()) / "01 - P" / ".work"
        (proj / "tasks").mkdir(parents=True)
        (proj / "tasks" / "S2.md").write_text(self.GLANCE_S2, encoding="utf-8")
        cwd = os.getcwd()
        os.chdir(proj)
        spawned = []
        old_run = NS["subprocess"].run
        NS["subprocess"].run = lambda *a, **k: spawned.append(a)
        try:
            import contextlib
            with self.assertRaises(SystemExit) as cm, contextlib.redirect_stdout(io.StringIO()):
                NS["cmd_worker"](["codex", "--task", "tasks/S2.md", "--out", "work/S2", "--bg"])
            self.assertEqual(cm.exception.code, 1)
        finally:
            NS["subprocess"].run = old_run
            os.chdir(cwd)
            if env_old is not None:
                os.environ["AIO_WCHILD"] = env_old
        self.assertEqual(spawned, [])                                 # không mở worker
        st = json.loads((proj / "work" / "S2" / "v1" / "status.json").read_text(encoding="utf-8"))
        self.assertEqual(st["status"], "failed")
        self.assertIn("tách mỗi chủ đề", st["error"])

    def test_worker_prompt_input_only_when_needed_and_short_research(self):
        _, seen, st = self._run_worker("Research web: BatteryHub có CLI không\n\n## Cần trả lời\n1. Repo nào.", files=["anh.png"])
        p = seen[0][-1]
        self.assertNotIn("File đầu vào", p)                           # research không cần ảnh đính kèm -> không gửi thư mục input
        self.assertIn("không viết file báo cáo", p)
        self.assertEqual(st["status"], "completed")
        _, seen, _ = self._run_worker("Tạo ảnh banner\n\nDùng ảnh mẫu anh.png trong thư mục người dùng gửi.", files=["anh.png"])
        self.assertIn("File đầu vào", seen[0][-1])

    def test_result_inline_and_use_previous(self):
        proj, _, st = self._run_worker("Viết 1 đoạn\nx", result="Đoạn văn mẫu ABC")
        r = NS["with_result"](proj / "work" / "S1" / "v1", st)
        self.assertEqual(r["result"], "Đoạn văn mẫu ABC")             # kết quả in thẳng cho Claude, khỏi mở file
        (proj / "tasks" / "S2.md").write_text("Viết tiếp\nDựa trên S1", encoding="utf-8")
        (proj / "tasks" / "chung.md").write_text("Giọng văn: thân thiện", encoding="utf-8")
        seen = []

        def fake_run(cmd, cwd, timeout, env=None):
            seen.append((cmd, (Path(cwd) / "TASK.md").read_text(encoding="utf-8")))
            (Path(cwd) / "result.md").write_text("ok", encoding="utf-8")
            return 0, "", "", False
        keys = ("run_limited", "find_bin", "usage_block", "worker_slot")
        old = {k: NS[k] for k in keys}
        NS.update(run_limited=fake_run, find_bin=lambda *a: "codex", usage_block=lambda *a, **k: 0, worker_slot=lambda: None)
        os.environ.update(AIO_WCHILD="1", AIO_WATCH="0")
        cwd = os.getcwd()
        os.chdir(proj)
        try:
            import contextlib
            with self.assertRaises(SystemExit), contextlib.redirect_stdout(io.StringIO()):
                NS["cmd_worker"](["codex", "--task", "tasks/S2.md", "--out", "work/S2", "--use", "work/S1"])
        finally:
            os.chdir(cwd)
            NS.update(old)
            os.environ.pop("AIO_WCHILD", None)
            os.environ.pop("AIO_WATCH", None)
        task_md = seen[0][1]
        self.assertIn("Đoạn văn mẫu ABC", task_md)                     # worker S2 nhận thẳng kết quả S1
        self.assertIn("Giọng văn: thân thiện", task_md)                 # bối cảnh chung của cả lô
        self.assertIn("notes.md", seen[0][0][-1])                       # worker cùng lượt đọc ghi chú của nhau

    def test_rules_lean_and_targeted(self):
        t = {"id": "R165", "text": "x", "mode": "balanced", "folder": "16 - R165"}
        NS["write_claude_md"](t)
        md = (NS["wdir"](t) / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertIn("KHÔNG quét ổ đĩa", md)
        self.assertIn("Tra cứu ít câu hỏi: tự tra", md)
        self.assertIn("chỉ tạo file báo cáo khi người dùng yêu cầu file", md)
        self.assertIn("--use work/S1", md)
        self.assertIn("tasks/chung.md", md)

    def test_machine_not_freezing(self):
        self.assertTrue(NS["machine_tier"](12, 15.8)[2])               # 16 GB cũng chạy ưu tiên thấp
        self.assertEqual(NS["machine_tier"](12, 15.8)[:2], (3, 2))     # 16 GB: bớt task/worker chạy cùng lúc
        e = NS["build_env"]({})
        self.assertEqual(e["CARGO_BUILD_JOBS"], str(NS["BUILD_JOBS"]))
        self.assertEqual(NS["build_env"]({"MAKEFLAGS": "-j1"})["MAKEFLAGS"], "-j1")   # người dùng tự đặt: giữ
        self.assertLessEqual(NS["BUILD_JOBS"], max(2, (os.cpu_count() or 2) // 3))
        tot, free = NS["mem_status"]()
        self.assertTrue(tot is None or tot > 0)
        sched = (SRC / "core" / "scheduler.py").read_text(encoding="utf-8")
        self.assertIn("env=build_env(dict(os.environ", sched)

    def test_memory_drops_fragments(self):
        junk = ("## Cách làm việc\n- Rủi ro đáng chú ý: nêu ngay dưới phần liên quan.\n- Gọi Hoàng\n- Việc rất nhỏ: làm nhanh.\n"
                "- Chỉ báo \"đã sửa\" khi đã đối chiếu.\n- Chỉ báo \"đã sửa\" khi đã đối chiếu.\n- Hoàng báo lỗi theo gạ\n- Rủi\n- Việc rất\n"
                "- Hoàng phản biện: k\n-")
        c = NS["mem_clean"](junk)
        for bad in ("- Rủi\n", "- Việc rất\n", "theo gạ", "phản biện: k"):
            self.assertNotIn(bad, c + "\n")
        self.assertIn("- Gọi Hoàng", c)                                  # dòng ngắn hợp lệ của người dùng: giữ
        self.assertEqual(c.count("đã đối chiếu"), 1)
        self.assertFalse(c.rstrip().endswith("-"))
        lim = NS["mem_clean"](junk, 80)
        self.assertLessEqual(len(lim), 80)
        self.assertTrue(all(x.startswith(("##", "- ")) for x in lim.splitlines()))   # bỏ nguyên dòng, không cắt giữa dòng

    def test_handover_no_mid_word_cut_and_full_chat(self):
        ans = "Câu một rất dài. " * 80
        t = {"id": "HO165", "text": "x", "folder": "16 - HO165",
             "messages": [{"role": "user", "text": "hỏi"}, {"role": "claude", "text": ans}, {"role": "user", "text": "tiếp"},
                          {"role": "claude", "text": "Cuối."}]}
        h = NS["handover_text"](t)
        line = next(x for x in h.splitlines() if x.startswith("AI: Câu một"))
        self.assertTrue(line.endswith("dài. …") or line.endswith("dài …") or line.endswith("dài."), line[-20:])
        self.assertIn("chat_full.md", h)
        full = (NS["wdir"](t) / "tasks" / "chat_full.md").read_text(encoding="utf-8")
        self.assertIn(ans.strip(), full)                                 # nguyên văn để phiên mới tra cứu
        self.assertEqual(NS["clip"]("abc def ghi", 6), "abc …")

    def test_ui_links_title_and_open_path(self):
        ui = (SRC / "web" / "ui.html").read_text(encoding="utf-8")
        start, end = ui.index("function mdInline("), ui.index("function dur(")
        js = ("const esc=(s)=>String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/\"/g,'&quot;');\n" + ui[start:end] +
              "\nconsole.log(JSON.stringify([md(process.argv[2]), linkify(esc(process.argv[3]))]));")
        f = Path(tempfile.mkdtemp()) / "md.js"
        f.write_text(js, encoding="utf-8")
        src = "Xem https://github.com/stablyai/orca. Và [Orca](https://orca.dev/docs) · file `D:\\AI Maestro\\a.md` · `npm i`"
        r = subprocess.run(["node", str(f), src, "link https://x.dev/a?b=1&c=2 nhé"], capture_output=True, text=True, encoding="utf-8", timeout=30)
        html, user = json.loads(r.stdout)
        self.assertIn('<a class="lnk" href="https://github.com/stablyai/orca" target="_blank" rel="noopener">', html)   # dấu chấm cuối câu không dính vào link
        self.assertIn('href="https://orca.dev/docs" target="_blank" rel="noopener">Orca</a>', html)
        self.assertIn('data-path="D:\\AI Maestro\\a.md"', html)        # đường dẫn máy: bấm mở thư mục
        self.assertIn("<code>npm i</code>", html)
        self.assertNotIn('data-path="npm', html)
        self.assertIn('href="https://x.dev/a?b=1&amp;c=2"', user)       # tin người dùng gửi cũng có link
        self.assertIn('id="tbk"', ui)                                    # ô nhập: link xanh gạch chân
        self.assertIn("Ctrl + bấm vào link để mở", ui)
        self.assertIn('(SEEN[t.id] || "") < (t.last || "")', ui)         # số trên tab chỉ đếm task Cần bạn chưa xem
        srv = (SRC / "web" / "server.py").read_text(encoding="utf-8")
        blk = srv[srv.index('"/api/open-path"'):srv.index('"/api/task/new"')]
        self.assertIn("open_path(p.parent, str(p))", blk)                # file: mở thư mục + chọn sẵn, không chạy file
        self.assertNotIn("startfile", blk)

    def test_review_fixes(self):
        # UNC / ổ mạng bị chặn trước khi chạm hệ thống tệp
        H = NS["H"]
        h = H.__new__(H)
        opened = []
        old = NS["open_path"]
        NS["open_path"] = lambda *a: opened.append(a)
        try:
            post = h.route
            if post:
                for bad in ("\\\\evil\\share\\a.txt", "//evil/share", "\\\\?\\C:\\x"):
                    self.assertIn("error", post("/api/open-path", {"path": bad}))
        finally:
            NS["open_path"] = old
        self.assertEqual(opened, [])
        srv = (SRC / "web" / "server.py").read_text(encoding="utf-8")
        blk = srv[srv.index('"/api/open-path"'):srv.index('"/api/task/new"')]
        self.assertLess(blk.index("[\\\\/]{2}"), blk.index("p.exists()"))
        # quy tắc hợp lệ có chung phần đầu: giữ cả hai
        c = NS["mem_clean"]("## Cách làm việc\n- Không gửi email\n- Không gửi email hàng loạt\n- Việc rất\n- Việc rất nhỏ: làm nhanh.")
        self.assertIn("- Không gửi email\n", c + "\n")
        self.assertIn("hàng loạt", c)
        self.assertNotIn("- Việc rất\n", c + "\n")
        # --use: kết quả dài ghi rõ đã cắt + đường dẫn bản đầy đủ
        d = Path(tempfile.mkdtemp()) / "S1" / "v1"
        d.mkdir(parents=True)
        NS["wjson"](d / "status.json", {"status": "completed"})
        (d / "result.md").write_text("x" * (NS["USE_MAX"] + 50), encoding="utf-8")
        r = NS["used_results"]([str(d.parent)])
        self.assertIn("đã cắt", r)
        self.assertIn("result.md — đọc file này", r)
        self.assertEqual(NS["NOTES_F"], ".maestro_notes.md")              # file người dùng tên notes.md vẫn được xuất
        # link có ngoặc trong URL
        ui = (SRC / "web" / "ui.html").read_text(encoding="utf-8")
        start, end = ui.index("function mdInline("), ui.index("function dur(")
        js = ("const esc=(s)=>String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/\"/g,'&quot;');\n" + ui[start:end] +
              "\nconsole.log(JSON.stringify(md(process.argv[2])));")
        f = Path(tempfile.mkdtemp()) / "md.js"
        f.write_text(js, encoding="utf-8")
        src = "[API](https://example.org/Function_(API)) và https://en.wikipedia.org/wiki/Rust_(language). Hết"
        html = json.loads(subprocess.run(["node", str(f), src], capture_output=True, text=True, encoding="utf-8", timeout=30).stdout)
        self.assertIn('href="https://example.org/Function_(API)"', html)
        self.assertIn('href="https://en.wikipedia.org/wiki/Rust_(language)"', html)
        self.assertIn("</a>. Hết", html)
        self.assertIn("markSeen(tSeen)", ui)                                # chỉ đánh dấu đã xem sau khi vẽ đoạn chat


class Skills(unittest.TestCase):
    """17.1: gõ / ở đầu dòng để chọn skill; /debate chạy 3 vòng giữa Claude và ChatGPT."""

    def test_find_skills(self):
        f = NS["skills_in"]
        self.assertEqual(f("/debate 5 idea"), ["debate"])
        self.assertEqual(f("Xem file này\n  /review bản này\n/summary\n/review"), ["review", "summary"])
        for s in ("/debate/raw/x.csv", "/debates", "/btw hỏi", "/compact", "dùng /debate nhé", "/review.md", "/lạ", "", None):
            self.assertEqual(f(s), [], s)

    def test_prompt_gets_guide_only_when_called(self):
        t = {"id": "x", "text": "/debate chọn hướng creative", "mode": "balanced"}
        g = NS["skill_md"]
        self.assertIn("Skill /debate", g(t, {"kind": "start"}))
        self.assertIn(" debate --task tasks/D1.md", g(t, {"kind": "start"}))
        t["session_started"] = True
        self.assertEqual(g(t, {"kind": "followup", "text": "tiếp đi"}), "")          # lượt sau không gọi lại
        self.assertIn("Skill /summary", g(t, {"kind": "urgent", "text": "/summary"}))
        for s in NS["SKILLS"]:
            self.assertNotIn("{app}", g(t, {"kind": "followup", "text": "/" + s[0]}))
            self.assertNotIn("\u2014", "".join(s))
        self.assertFalse(NS["is_ask"](t, {"kind": "followup", "text": "/review tại sao CPI tăng?"}))
        self.assertTrue(NS["is_ask"](t, {"kind": "followup", "text": "tại sao CPI tăng?"}))

    def test_slash_only_at_line_start(self):
        ui = (SRC / "web" / "ui.html").read_text(encoding="utf-8")
        js = ui[ui.index("function slashAt("):ui.index("const noMark")] + """
const c=[["/",1],["/de",3],["abc\\n/re",7],["abc /re",7],["/debate x",9],["/a/b",4],["/debate",3],["  /h",4],["x\\n",2]];
console.log(JSON.stringify(c.map(([v,p])=>{const r=slashAt(v,p);return r&&[r.from,r.q]})));"""
        try:
            r = subprocess.run(["node", "-e", js], stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", timeout=30)
        except FileNotFoundError:
            self.skipTest("không có node")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), [[0, ""], [0, "de"], [4, "re"], None, None, None, [0, "de"], [2, "h"], None])

    def _task(self, **k):
        t = NS["TASKS"][NS["new_task"]("Thử lệnh app " + str(time.time()))["id"]]
        NS["wdir"](t).mkdir(parents=True, exist_ok=True)
        t.update(status="done", pm="claude", session_started=True, session="s1", **k)
        return t

    def test_app_commands(self):
        f = NS["app_cmd"]
        self.assertEqual(f(" /btw còn bao lâu?\nnhỉ"), ("btw", "còn bao lâu?\nnhỉ"))
        self.assertEqual(f("/compact"), ("compact", ""))
        for s in ("/btwx", "/compact/a", "xem /btw", "a\n/btw b", ""):
            self.assertEqual(f(s), ("", ""), s)
        self.assertIn("error", NS["new_task"]("/btw gì đó"))
        self.assertEqual([x["id"] for x in NS["skill_list"]()], ["debate", "btw", "review", "summary", "compact"])

    def test_btw_does_not_touch_running_task(self):
        t = self._task()
        t["status"] = "running"
        t["wi"] = NS["tmsg"](t, "work", "", status="running", started_ts=time.time(), steps=["Đọc: a.py"])
        killed, got = [], []
        gate = threading.Event()

        def call(t_, m):
            got.append(m["q"])
            gate.wait(5)
            return "Còn 2 việc.", ""
        with mock.patch.dict(NS, {"btw_call": call, "kill_tree": lambda p: killed.append(p)}):
            self.assertTrue(NS["act"](t["id"], "send", "/btw còn mấy việc?")["btw"])
            self.assertIn("error", NS["act"](t["id"], "send", "/btw câu nữa"))         # câu trước chưa xong
            gate.set()
            for _ in range(50):
                if t["messages"][-1]["status"] != "running":
                    break
                time.sleep(.05)
        m = t["messages"][-1]
        self.assertEqual((got, m["role"], m["text"], m["status"]), (["còn mấy việc?"], "btw", "Còn 2 việc.", "done"))
        self.assertEqual((killed, t["status"], t.get("_redirect"), t.get("next")), ([], "running", None, None))
        self.assertEqual(NS["work"](t)["steps"], ["Đọc: a.py"])
        self.assertNotIn("Còn 2 việc", NS["handover_text"](t))                          # AI của task không thấy câu hỏi bên lề
        self.assertIn("error", NS["act"](t["id"], "send", "/btw"))

    def _compact(self, t, events, rc=0):
        nxt = t.pop("next")
        t["status"] = "running"
        t["wi"] = NS["tmsg"](t, "work", "", status="running", started_ts=time.time(), steps=[])

        class P:
            stdout, stderr, returncode, pid = iter([json.dumps(e) + "\n" for e in events]), [], rc, 0
            poll = staticmethod(lambda: rc)
            wait = staticmethod(lambda *a, **k: rc)
        NS["watch"](t, P, nxt)

    def test_compact(self):
        t = self._task()
        t["status"] = "waiting"
        self.assertTrue(NS["act"](t["id"], "send", "/compact giữ số liệu")["compact"])
        self.assertEqual((t["status"], NS["build_prompt"](t, t["next"])), ("queued", "/compact giữ số liệu"))
        self._compact(t, [{"type": "system", "subtype": "compact_boundary", "compact_metadata": {"pre_tokens": 42543, "post_tokens": 7812}},
                          {"type": "result", "subtype": "success", "is_error": False, "result": ""}])
        self.assertEqual(t["status"], "waiting")                                        # câu hỏi đang chờ vẫn còn
        self.assertEqual((t["messages"][-1]["role"], t["session"]), ("note", "s1"))
        self.assertIn("43 nghìn còn 8 nghìn", t["messages"][-1]["text"])
        self.assertNotIn("next", t)                                                      # kết quả rỗng: không chạy lại lượt
        t["status"] = "done"
        NS["act"](t["id"], "send", "/compact")
        self._compact(t, [{"type": "result", "subtype": "success", "is_error": True, "result": "Not enough messages"}])
        self.assertEqual(t["status"], "done")
        self.assertIn("Chưa nén được", t["messages"][-1]["text"])
        t["status"] = "running"
        self.assertIn("error", NS["act"](t["id"], "send", "/compact"))

    def test_message_while_compact_waits(self):
        t = self._task()
        t["status"] = "waiting"
        NS["act"](t["id"], "send", "/compact")
        NS["act"](t["id"], "send", "Chọn phương án B")                                   # chưa kịp nén: làm tin mới, không thành chỉ dẫn nén
        self.assertEqual((t["status"], t["next"]["kind"], t["next"]["text"]), ("queued", "answer", "Chọn phương án B"))
        self.assertNotIn("compact_back", t)
        t["status"] = "done"
        t.pop("next")
        NS["act"](t["id"], "send", "/compact")
        NS["act"](t["id"], "cancel")
        self.assertEqual((t["status"], t.get("next"), t.get("compact_back")), ("done", None, None))
        t.update(status="failed", compact_back="waiting")                                # lượt nén không khởi động được
        NS["act"](t["id"], "send", "Làm tiếp")
        self.assertNotIn("compact_back", t)

    def test_btw_keeps_main_chat_file_and_plan_limit(self):
        t = self._task()
        main = NS["wdir"](t) / "tasks" / "chat_full.md"
        main.parent.mkdir(parents=True, exist_ok=True)
        main.write_text("của phiên chính", encoding="utf-8")
        seen = []

        def run(cmd, cwd, timeout, env=None, inp=None):
            seen.append((cmd, inp, (Path(cwd) / "chat.md").is_file()))
            return 0, "ok", "", False
        base = {"find_bin": lambda n: "claude", "policy_check": lambda a: "", "run_limited": run}
        with mock.patch.dict(NS, {**base, "usage_block": lambda a, fresh=False: 0}):
            self.assertEqual(NS["btw_call"](t, {"q": "hỏi gì", "files": []}), ("ok", ""))
        self.assertTrue(seen[0][2])
        self.assertNotIn("--resume", seen[0][0])
        self.assertNotIn("Bash", " ".join(seen[0][0]))                                   # chỉ đọc
        self.assertEqual(main.read_text(encoding="utf-8"), "của phiên chính")
        with mock.patch.dict(NS, {**base, "usage_block": lambda a, fresh=False: time.time() + 600}):
            self.assertIn("gần hết hạn mức", NS["btw_call"](t, {"q": "x"})[1])
            self.assertIn("gần hết hạn mức", NS["debate_call"]("claude", "x", Path("."), "balanced")[1])
        self.assertEqual(len(seen), 1)

    def test_compact_chatgpt_manager(self):
        t = self._task()
        t["pm"] = "codex"
        self.assertTrue(NS["act"](t["id"], "send", "/compact")["compact"])
        self.assertEqual((t["status"], t["session_started"]), ("done", False))
        self.assertIn("Tóm tắt task", t["handover"])

    def _debate(self, call):
        v = Path(tempfile.mkdtemp())
        return v, NS["debate_run"]("Đề bài ABC", v, "balanced", call=call)

    def test_debate_three_rounds(self):
        seen = []

        def call(ai, prompt, box, mode):
            seen.append((ai, prompt))
            if "VÒNG 1" in prompt:
                return f"bài riêng của {ai}", ""
            if "VÒNG 2" in prompt:
                return f"## MỔ XẺ\nchê\n## PHƯƠNG ÁN CHỐT\n### 1 {ai}-a\n### 2 {ai}-b\n### 3 {ai}-c", ""
            x_mine = prompt.index(ai + "-a") < prompt.index("<<<BỘ Y")          # mỗi bên chấm bài mình 10, bài kia 5
            return "\n".join(f"**{k}** | ý {k} | NỔI BẬT={n} MỚI={n} CĂN CỨ={n} KHẢ THI={n}\nlý do" for k in ("X1", "X2", "X3", "Y1", "Y2", "Y3")
                             for n in [10 if (k[0] == "X") == x_mine else 5]), ""
        v, (res, err) = self._debate(call)
        self.assertEqual(err, "")
        self.assertEqual(len(seen), 6)
        for ai, p in seen:
            self.assertIn("Đề bài ABC", p)
            other = "codex" if ai == "claude" else "claude"
            if "VÒNG 1" in p:
                self.assertNotIn("bài riêng", p)                                 # vòng 1 không thấy bài nhau
            if "VÒNG 2" in p:
                self.assertLess(p.index("bài riêng của " + ai), p.index("bài riêng của " + other))
            if "VÒNG 3" in p:
                self.assertNotIn("ChatGPT", p)                                   # giấu tên
        self.assertEqual(res.count("| 20 | 40 | 60 |"), 6)                       # bên kia chấm 20, tự chấm 40
        self.assertIn("claude-a", res)
        self.assertIn("bài riêng của codex", (v / "tranh_luan_day_du.md").read_text(encoding="utf-8"))

    def test_debate_stops_when_one_side_fails(self):
        n = []

        def call(ai, prompt, box, mode):
            n.append(ai)
            return ("", "ChatGPT hết hạn mức") if ai == "codex" else ("ok", "")
        _, (res, err) = self._debate(call)
        self.assertEqual((res, err, len(n)), ("", "ChatGPT hết hạn mức", 2))

    def test_claude_uses_only_allowed_shell(self):
        f = NS["one_shell"]
        with mock.patch.dict(NS, {"IS_WIN": True, "find_bin": lambda n: "git.exe"}):
            self.assertEqual(f(), ["--disallowedTools", "PowerShell"])
        with mock.patch.dict(NS, {"IS_WIN": True, "find_bin": lambda n: ""}):              # không có Git Bash: PowerShell là công cụ duy nhất
            self.assertEqual(f(), [])
        self.assertIn("+ one_shell() +", (SRC / "core" / "scheduler.py").read_text(encoding="utf-8"))

    def test_dead_debate_reported(self):
        f = NS["debate_dead"]
        base = {"worker": "debate", "status": "running", "pid": 1, "started_ts": time.time()}

        def run(st, alive):
            v = Path(tempfile.mkdtemp())
            NS["wjson"](v / "status.json", st)
            with mock.patch.dict(NS, {"DEAD_CHECK": 0, "pid_alive": lambda p: alive.pop(0)}):
                for _ in range(3):
                    r = f(v, NS["rjson"](v / "status.json"))
            return r["status"], NS["rjson"](v / "status.json")["status"]
        self.assertEqual(run(base, [False] * 3), ("failed", "failed"))
        self.assertEqual(run(base, [False, True, False]), ("running", "running"))          # chậm 1 lần: chưa tính là chết
        self.assertEqual(run({**base, "worker": "codex"}, []), ("running", "running"))       # worker thường: như cũ
        self.assertEqual(run({**base, "pid": None}, []), ("running", "running"))             # vừa giao, chưa kịp ghi pid
        self.assertEqual(run({**base, "pid": None, "started_ts": 1}, []), ("failed", "failed"))

    def test_debate_length_capped(self):
        for k in ("DEBATE_R1", "DEBATE_R2"):
            self.assertIn("tối đa 900 từ", NS[k])
        self.assertIn("tối đa 900 từ", NS["DEBATE_R2"].format(mine="a", other="b", final="c"))
        self.assertNotIn("900 từ", NS["DEBATE_R3"])

    SHEET_ID = "1kYJU52CWffFZAzFAdUU-LOvSO9nxvGWf"

    def _sheet(self, url="", tabs=(), img=True, pages=None):
        png, seen = b"\x89PNG....", []
        idx = 'items.push({name: "Tab \\x26 A", pageUrl: "x", gid: "7"});items.push({name: "video", pageUrl: "y", gid: "0"});'
        grid = ('<tr><th id="0R0"><div>1</div></th><td rowspan="2">gộp</td><td colspan="2"><a href="https://www.google.com/url?q=https://a.vn/x&amp;sa=D">xem</a></td><td>cuối</td></tr>'
                '<tr><th id="0R1"><div>2</div></th><td>b</td><td><img src="https://docs.google.com/sheets-images-rt/AbC=w46-h20"></td></tr>')
        pages = pages or {"/htmlview": idx.encode(), "csv&gid=0": 'gộp,xem,,cuối\n,"b\nhai dòng",,\n'.encode(), "headers=true&gid=0": grid.encode(),
                          "csv&gid=7": b"bay", "headers=true&gid=7": b"", "AbC=w1000-h1000": png}

        def get(u):
            seen.append(u)
            return next(v for k, v in pages.items() if u.endswith(k))
        out = Path(tempfile.mkdtemp()) / "s"
        return (*NS["sheet_read"](url or f"https://docs.google.com/spreadsheets/d/{self.SHEET_ID}/edit?gid=0#gid=0", out, tabs, img, get), out, seen)

    def test_sheet_reads_text_images_links(self):
        txt, err, out, seen = self._sheet()
        self.assertEqual(err, "")
        self.assertIn("===== TAB video =====\n--- dòng 1\n[A] gộp\n[B] xem\n(link: https://a.vn/x)\n[D] cuối", txt)
        self.assertIn(f"--- dòng 2\n[B] b\nhai dòng\n[C] [ảnh: {out / 'video_C2.png'}]", txt)       # A2 bị ô gộp chiếm: ảnh đúng cột C
        self.assertTrue((out / "video_C2.png").is_file())
        self.assertIn("Tab khác chưa đọc: Tab & A", txt)
        self.assertFalse([u for u in seen if "xlsx" in u or "gid=7" in u])                     # chỉ tải tab cần đọc

    def test_sheet_pick_tab_and_errors(self):
        self.assertIn("[A] bay", self._sheet(tabs=["tab & a"])[0])
        self.assertIn("TAB video", self._sheet(tabs=["all"])[0])
        self.assertIn("Không có tab: abc", self._sheet(tabs=["abc"])[1])
        self.assertIn("ảnh: chưa tải", self._sheet(img=False)[0])
        self.assertIn("Không phải Google Sheet".lower(), self._sheet("https://x.vn/a")[1].lower())
        self.assertIn("riêng tư", self._sheet(pages={"/htmlview": b"<html>dang nhap</html>"})[1])
        self.assertEqual([NS["sheet_col"](i) for i in (0, 25, 26, 701, 702)], ["A", "Z", "AA", "ZZ", "AAA"])

    def test_sheet_retries_stalled_connection(self):
        import urllib.error
        import urllib.request
        ok = mock.MagicMock()
        ok.__enter__.return_value.read.return_value = b"ok"
        with mock.patch.object(urllib.request, "urlopen", side_effect=[TimeoutError(), TimeoutError(), ok]) as m:
            self.assertEqual(NS["sheet_get"]("https://x"), b"ok")
            self.assertEqual(m.call_count, 3)
        with mock.patch.object(urllib.request, "urlopen", side_effect=urllib.error.HTTPError("u", 404, "", {}, None)) as m:
            self.assertRaises(urllib.error.HTTPError, NS["sheet_get"], "https://x")
            self.assertEqual(m.call_count, 1)                  # không có quyền / không tồn tại: không gọi lại

    def test_drive_rule_reads_sheet_without_download(self):
        for pm in ("claude", "codex"):
            self.assertIn('sheet "<link>"', NS["md_drive"](pm))
            self.assertIn(str(NS["APP"]), NS["md_drive"](pm))

    def test_debate_missing_scores_not_ranked(self):
        _, (res, err) = self._debate(lambda ai, p, box, mode: ("X1 | a | NỔI BẬT=9 MỚI=9 CĂN CỨ=9 KHẢ THI=9", ""))
        self.assertEqual(err, "")
        self.assertIn("Không đọc đủ điểm", res)

    def test_run_limited_sends_long_prompt(self):
        s = "đ" * 60000
        rc, so, _, _ = NS["run_limited"]([sys.executable, "-X", "utf8", "-c", "import sys;print(len(sys.stdin.read()))"], Path.cwd(), 30, inp=s)
        self.assertEqual((rc, so.strip()), (0, "60000"))


if __name__ == "__main__":
    unittest.main()


class TestBranchAndChatZip(unittest.TestCase):
    """v16.7: sửa tin đã gửi / làm lại câu trả lời giữ các phiên bản; xuất - nhập đoạn chat .zip."""

    def mk(self):
        r = NS["new_task"]("Viết slogan cho game")
        t = NS["TASKS"][r["id"]]
        tm = NS["tmsg"]
        tm(t, "user", "Viết slogan cho game")
        tm(t, "work", "", status="done")
        tm(t, "claude", "Slogan A")
        tm(t, "user", "Ngắn hơn")
        tm(t, "claude", "A ngắn")
        t["status"] = "done"
        t["session_started"] = True
        return t

    def test_edit_regen_branch(self):
        t, act = self.mk(), NS["act"]
        self.assertEqual(act(t["id"], "edit", "Ngắn hơn nữa", idx=3), {"ok": True})
        self.assertEqual([m["text"] for m in t["messages"]][3:], ["Ngắn hơn nữa"])
        self.assertEqual(t["status"], "queued")
        self.assertIn("sửa lại", t["next"]["text"])
        self.assertIn("Ngắn hơn nữa", t["next"]["text"])
        self.assertEqual(act(t["id"], "edit", "x", idx=1)["error"], "Đợi task chạy xong rồi sửa hoặc làm lại")
        NS["tmsg"](t, "claude", "A rất ngắn")
        t["status"] = "done"
        self.assertEqual(act(t["id"], "regen", idx=4), {"ok": True})       # làm lại câu trả lời -> phiên bản thứ 3 của tin 3
        self.assertEqual(t["alts"]["3"]["cur"], 2)
        self.assertEqual(len(t["alts"]["3"]["vers"]), 3)
        self.assertEqual(t["messages"][3]["text"], "Ngắn hơn nữa")
        t["status"] = "done"
        self.assertEqual(act(t["id"], "branch", "0", idx=3), {"ok": True})  # về bản gốc: đủ tin nhắn cũ
        self.assertEqual([m["text"] for m in t["messages"]][3:], ["Ngắn hơn", "A ngắn"])
        self.assertIn("phiên bản 1", t["branch_note"])
        self.assertEqual(act(t["id"], "branch", "1", idx=3), {"ok": True})
        self.assertEqual([m["text"] for m in t["messages"]][3:], ["Ngắn hơn nữa", "A rất ngắn"])
        self.assertIn("error", act(t["id"], "branch", "9", idx=3))
        self.assertIn("error", act(t["id"], "edit", "y", idx=2))           # tin của AI: không sửa
        # nhánh lồng nhau: sửa tin 0 cất cả nhánh của tin 3; quay lại thì nhánh đó còn nguyên
        self.assertEqual(act(t["id"], "edit", "Viết tagline", idx=0), {"ok": True})
        self.assertEqual(list(t["alts"]), ["0"])
        t["status"] = "done"
        act(t["id"], "branch", "0", idx=0)
        self.assertEqual(sorted(t["alts"]), ["0", "3"])
        self.assertEqual(t["messages"][3]["text"], "Ngắn hơn nữa")
        t.pop("next", None)
        act(t["id"], "send", "Tiếp")                                          # tin kế tiếp báo AI phiên bản đang chọn
        self.assertIn("đã chọn lại phiên bản", t["next"]["text"])
        self.assertEqual(t["messages"][-1]["text"], "Tiếp")
        d = NS["task_detail"](t)
        self.assertEqual(d["alts"]["0"], {"n": 2, "cur": 0})

    def test_chat_zip_roundtrip(self):
        t = self.mk()
        (NS["tdir"](t) / "input" / "a.png").write_bytes(b"png")
        b, name = NS["export_chat"](t["id"])
        self.assertTrue(name.endswith(".zip"))
        r = NS["import_chat"](b)
        self.assertTrue(r.get("ok"), r)
        n = NS["TASKS"][r["id"]]
        self.assertEqual([m["text"] for m in n["messages"]], [m["text"] for m in t["messages"]])
        self.assertEqual(n["status"], "done")
        self.assertFalse(n["session_started"])
        self.assertIn("Slogan A", n.get("handover", ""))
        self.assertEqual((NS["tdir"](n) / "input" / "a.png").read_bytes(), b"png")
        self.assertIn("error", NS["import_chat"](b"not a zip"))
        import zipfile
        bad = io.BytesIO()
        with zipfile.ZipFile(bad, "w") as z:
            z.writestr("chat.json", json.dumps({"maestro_chat": 1, "messages": []}))
            z.writestr("input/../../evil.txt", "x")
        r2 = NS["import_chat"](bad.getvalue())
        self.assertTrue(r2.get("ok"))
        self.assertTrue((NS["tdir"](NS["TASKS"][r2["id"]]) / "input" / "evil.txt").exists())
        self.assertFalse((NS["tdir"](NS["TASKS"][r2["id"]]).parent / "evil.txt").exists())


class V169(unittest.TestCase):
    """v16.9: mở thư mục bằng trình mặc định người dùng đặt (RustyFiles...), không ép Explorer."""

    def test_folder_cmd(self):
        fc = NS["folder_cmd"]
        exe = r'"C:\Users\A\AppData\Local\rustyfiles\current\rustyfiles.exe"'
        self.assertEqual(fc(exe + ' "%1"', r"D:\AI Maestro\out"), exe + r' "D:\AI Maestro\out"')
        self.assertEqual(fc(exe, r"D:\x y"), exe + r' "D:\x y"')
        self.assertEqual(fc(exe + ' "%V" %*', r"D:\a"), exe + r' "D:\a"')

    def test_open_path_uses_custom_handler(self):
        from unittest import mock
        d = tempfile.mkdtemp()
        calls = []
        old = NS["folder_handler"], NS["IS_WIN"]
        NS["IS_WIN"] = True
        try:
            with mock.patch("subprocess.Popen", side_effect=lambda *a, **k: calls.append((a, k))):
                NS["folder_handler"] = lambda: '"C:\\rf\\rustyfiles.exe" "%1"'
                NS["open_path"](d, select=str(Path(d) / "a.txt"))
                self.assertEqual(calls[0][0][0], f'"C:\\rf\\rustyfiles.exe" "{d}"')
                self.assertEqual(calls[0][1]["stdin"], subprocess.DEVNULL)
                calls.clear()
                NS["folder_handler"] = lambda: ""                      # không đổi trình mặc định -> Explorer như cũ
                NS["open_path"](d)
                self.assertEqual(calls[0][0][0][0], "powershell.exe")
        finally:
            NS["folder_handler"], NS["IS_WIN"] = old

    @unittest.skipUnless(os.name == "nt", "chỉ Windows")
    def test_folder_handler_reads_registry(self):
        h = NS["folder_handler"]()
        self.assertIsInstance(h, str)
        self.assertNotIn("explorer.exe", h.lower())


class V168(unittest.TestCase):
    """v16.8: sau khi terminal ẩn (đăng nhập Claude) đóng, stdin của app là handle chết -> lệnh con không ghi rõ stdin báo WinError 6."""

    def test_child_streams_all_explicit(self):
        bad = []
        for p in assemble.PARTS:
            for n in ast.walk(ast.parse((SRC / p).read_text(encoding="utf-8"))):
                if not (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                        and getattr(n.func.value, "id", "") == "subprocess"
                        and n.func.attr in ("run", "Popen", "call", "check_call", "check_output")):
                    continue
                k = {x.arg for x in n.keywords}
                got = (bool(k & {"stdin", "input"}), bool(k & {"stdout", "capture_output"}) or n.func.attr == "check_output",
                       bool(k & {"stderr", "capture_output"}))
                if any(got) and not all(got):      # chuyển hướng 1 luồng thì phải ghi rõ cả 3
                    bad.append(f"{p}:{n.lineno}")
        self.assertEqual(bad, [])

    @unittest.skipUnless(os.name == "nt", "chỉ Windows")
    def test_dead_stdin_handle(self):
        import ctypes
        k = ctypes.windll.kernel32
        k.GetStdHandle.restype = ctypes.c_void_p
        k.SetStdHandle.argtypes = [ctypes.c_ulong, ctypes.c_void_p]
        STDIN = 0xFFFFFFF6
        old = k.GetStdHandle(STDIN)
        k.SetStdHandle(STDIN, 0x7FFFFFF0)          # handle không tồn tại, như sau khi terminal ẩn đóng
        try:
            with self.assertRaises(OSError):
                subprocess.run(["attrib"], capture_output=True)
            self.assertTrue(NS["pid_alive"](os.getpid()))
            r = NS["new_task"]("Viết 1 slogan", mode="balanced")
            t = NS["TASKS"][r["id"]]
            t["folder"] = "handle test"
            self.assertEqual(NS["wdir"](t).name, ".work")
            NS["write_claude_md"](t)
        finally:
            k.SetStdHandle(STDIN, old)


class V170(unittest.TestCase):
    """17.0: việc con gắn đúng lượt đã giao (theo giờ giao, không theo giờ xong); việc mới trùng tên việc cũ (R1) vẫn hiện
    khi đang chạy; "Xong" khi không có giám khảo chấm; model mới (Opus 5.6, GPT-6.3 Astra); tự cập nhật Claude CLI."""

    def _sub(self, t, sid, started, status="completed", judge=None):
        v = NS["wdir"](t) / "work" / sid / "v1"
        v.mkdir(parents=True, exist_ok=True)
        (v / "TASK.md").write_text(f"Việc {sid}\n", encoding="utf-8")
        st = {"worker": "codex", "model": "gpt-6.2-sol", "status": status, "started_ts": started}
        if judge:
            st["judge"] = judge
        NS["wjson"](v / "status.json", st)

    def _task(self):
        r = NS["new_task"]("Kiểm tra trạng thái việc con " + str(time.time()))
        return NS["TASKS"][r["id"]]

    def test_sub_attached_to_turn_that_gave_it(self):
        t, now = self._task(), time.time()
        tm = NS["tmsg"]
        tm(t, "work", "", status="interrupted", started_ts=now - 600)      # lượt bị ngắt lúc worker đang chạy
        tm(t, "user", "tin mới")
        tm(t, "work", "", status="running", started_ts=now - 60)
        t["status"] = "running"
        self._sub(t, "P1", now - 500)            # giao ở lượt 1, xong (status.json cập nhật) ở lượt 2
        ws = [m for m in NS["task_detail"](t)["messages"] if m["role"] == "work"]
        self.assertEqual([s["id"] for s in ws[0]["subtasks"]], ["P1"])
        self.assertEqual(ws[1]["subtasks"], [])

    def test_reused_id_shows_while_running(self):
        t, now = self._task(), time.time()
        tm = NS["tmsg"]
        tm(t, "work", "", status="done", started_ts=now - 7200,
           subs=[{"id": "R1", "title": "Việc cũ", "status": "completed", "worker": "codex", "ts": now - 7000}])
        tm(t, "work", "", status="running", started_ts=now - 60)
        t["status"] = "running"
        self._sub(t, "R1", now - 30, status="running")
        ws = [m for m in NS["task_detail"](t)["messages"] if m["role"] == "work"]
        self.assertEqual([s["title"] for s in ws[0]["subtasks"]], ["Việc cũ"])
        self.assertEqual([(s["id"], s["status"]) for s in ws[1]["subtasks"]], [("R1", "running")])
        self.assertEqual(ws[1]["phase"], "ChatGPT: 0/1 việc xong · 1 đang chạy")

    def test_running_sub_of_interrupted_turn_not_marked_stopped(self):
        t, now = self._task(), time.time()
        NS["tmsg"](t, "work", "", status="interrupted", started_ts=now - 600)
        NS["tmsg"](t, "work", "", status="running", started_ts=now - 60)
        t["status"] = "running"
        self._sub(t, "S1", now - 500, status="running")
        ws = [m for m in NS["task_detail"](t)["messages"] if m["role"] == "work"]
        self.assertEqual(ws[0]["subtasks"][0]["status"], "running")      # worker vẫn làm tiếp sau khi lượt bị ngắt
        t["status"] = "done"
        ws = [m for m in NS["task_detail"](t)["messages"] if m["role"] == "work"]
        self.assertEqual(ws[0]["subtasks"][0]["status"], "stopped")

    def test_finish_clean_keeps_reused_ids_per_turn(self):
        t, now = self._task(), time.time()
        NS["tmsg"](t, "work", "", status="done", started_ts=now - 7200,
                   subs=[{"id": "R1", "status": "completed", "ts": now - 7000}])
        NS["tmsg"](t, "work", "", status="done", started_ts=now - 60)
        self._sub(t, "R1", now - 30)
        t["status"] = "done"
        NS["finish_clean"](t)
        ws = [m for m in t["messages"] if m["role"] == "work"]
        self.assertEqual(len(ws[0]["subs"]), 1)
        self.assertEqual([s["id"] for s in ws[1]["subs"]], ["R1"])

    def test_judged_flag_and_label(self):
        t, now = self._task(), time.time()
        NS["tmsg"](t, "work", "", status="running", started_ts=now - 60)
        self._sub(t, "A1", now - 50)
        self._sub(t, "A2", now - 40, judge={"overall": "pass"})
        subs = {s["id"]: s for s in NS["subtasks"](t)}
        self.assertFalse(subs["A1"]["judged"])
        self.assertTrue(subs["A2"]["judged"])
        ui = (SRC / "web" / "ui.html").read_text(encoding="utf-8")
        self.assertIn('x.status === "completed" && !x.judged && x.worker !== "judge" ? "Xong"', ui)

    def test_worker_records_start_time(self):
        src = (SRC / "workers" / "worker.py").read_text(encoding="utf-8")
        self.assertIn('"started_ts": time.time()', src)

    def test_new_models(self):
        self.assertEqual(NS["CLAUDE_IDS"]["opus"], "claude-opus-5-6")
        self.assertEqual(NS["CLAUDE_IDS"].get("haiku", "haiku"), "haiku")
        self.assertNotIn("gpt-6-sol", NS["CODEX_MODELS"])
        pm = NS["pick_model"]
        self.assertEqual(pm("codex", "balanced")[0][0], "gpt-6.2-sol")
        self.assertEqual(pm("codex", "pro")[0][0], "gpt-6.3-astra")
        m, eff = pm("codex", "balanced", hard=True)
        self.assertEqual((m[0], eff), ("gpt-6.3-astra", "high"))
        self.assertIn("gpt-6.2-sol", m)                                     # Astra không dùng được -> về Sol
        self.assertEqual(pm("claude", "code", hard=True), ("opus", "xhigh"))
        src = (SRC / "core" / "scheduler.py").read_text(encoding="utf-8")
        self.assertIn('"--model", CLAUDE_IDS.get(cm, cm)', src)

    def test_claude_cli_update(self):
        calls = []
        old = (NS["find_bin"], NS["_run_hidden"])
        NS["find_bin"] = lambda n: "claude.exe"
        NS["_run_hidden"] = lambda args, timeout, cwd=None: calls.append(args) or subprocess.CompletedProcess(args, 0, "ok", "")
        try:
            NS["CLI_UPDATING"].set()
            NS["claude_cli_update"]()
        finally:
            NS["find_bin"], NS["_run_hidden"] = old
        self.assertEqual(calls, [["claude.exe", "update"]])
        self.assertFalse(NS["CLI_UPDATING"].is_set())

    def test_sched_tick_updates_cli_when_idle(self):
        started = []
        old_t, old_upd = NS["threading"].Thread, NS["CFG"].get("cli_upd_at")
        saved = dict(NS["TASKS"])

        class FakeThread:
            def __init__(s, target=None, **k):
                s.target = target

            def start(s):
                started.append(s.target)
        try:
            NS["TASKS"].clear()
            NS["CFG"]["cli_upd_at"] = 0
            NS["threading"].Thread = FakeThread
            NS["sched_tick"]()
            self.assertEqual([f.__name__ for f in started], ["claude_cli_update"])
            self.assertTrue(NS["CLI_UPDATING"].is_set())
            NS["sched_tick"]()                                              # đang cập nhật: không làm gì thêm
            self.assertEqual(len(started), 1)
            NS["CLI_UPDATING"].clear()
            NS["sched_tick"]()                                              # trong 24 giờ: không cập nhật lại
            self.assertEqual(len(started), 1)
        finally:
            NS["threading"].Thread = old_t
            NS["CLI_UPDATING"].clear()
            NS["TASKS"].update(saved)
            NS["CFG"]["cli_upd_at"] = old_upd or 0


class V171(unittest.TestCase):
    """17.1: thẻ "Đang làm" hiện đúng lệnh ĐANG chạy, không giữ câu Claude nói từ mấy bước trước (Hoàng 30/12)."""

    def _js(self, m, subs=()):
        ui = (SRC / "web" / "ui.html").read_text(encoding="utf-8")

        def pick(a, b):
            return ui[ui.index(a):ui.index(b, ui.index(a))]
        js = (pick("const lowFirst", "\n") + "\n" + pick("const TOOL_STEP", "\n") + "\n" + pick("function liveRows(", "function workBlock(") +
              "\nconst [m,s]=JSON.parse(process.argv[2]); console.log(JSON.stringify(liveRows(m,s)));")
        f = Path(tempfile.mkdtemp()) / "live.js"
        f.write_text(js, encoding="utf-8")
        try:
            r = subprocess.run(["node", str(f), json.dumps([m, list(subs)])], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                               encoding="utf-8", timeout=30)
        except FileNotFoundError:
            self.skipTest("không có node")
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_card_shows_running_command(self):
        steps = ["Đúng phiên d799de90. Đọc nội dung trao đổi.", "Chạy: Xuất nội dung", "Ghi: council.py", "Chạy: Chờ tranh luận xong"]
        self.assertEqual(self._js({"steps": steps, "cur": [["a", steps[-1]]]}), ["Đang chạy: Chờ tranh luận xong"])     # ca trong ảnh Hoàng gửi
        self.assertEqual(self._js({"steps": steps, "cur": []}), ["Đang suy nghĩ bước tiếp theo"])       # lệnh xong: không giữ câu cũ
        self.assertEqual(self._js({"steps": steps + ["Đọc xong rồi, giờ sửa."], "cur": [], "say": "Đọc xong rồi, giờ sửa."}),
                         ["Đọc xong rồi, giờ sửa."])                                                     # câu nói mở đầu giống tên lệnh
        self.assertEqual(self._js({"steps": ["x"], "cur": [["a", "Skill: pdf"]]}), ["Đang dùng Skill: pdf"])   # công cụ lạ
        self.assertEqual(self._js({"steps": []}), [])                                                    # -> "Đang khởi động…"
        many = self._js({"steps": steps, "cur": [[str(i), f"Đọc: f{i}"] for i in range(5)]})
        self.assertEqual(many, ["Đang đọc: f0", "Đang đọc: f1", "Đang đọc: f2", "và 2 việc khác cùng lúc"])

    def test_card_with_chatgpt_running(self):
        run, g = [{"id": "S1", "status": "running"}], "Giao S1 cho ChatGPT"
        self.assertEqual(self._js({"steps": [g], "cur": [["a", g]]}, run), [])                    # đã có dòng "ChatGPT: Đang ..."
        self.assertEqual(self._js({"steps": [g], "cur": []}, run), [])
        self.assertEqual(self._js({"steps": [g], "cur": [["a", g], ["b", "Đọc: x.py"]]}, run), ["Đang đọc: x.py"])
        self.assertEqual(self._js({"steps": [g], "cur": [["a", "Giao S2 cho ChatGPT"]]}, run), ["Đang giao S2 cho ChatGPT"])   # việc khác: vẫn hiện
        self.assertEqual(self._js({"steps": [g], "cur": [["a", "Giao nhiều việc cho ChatGPT"]]}, run), [])
        self.assertEqual(self._js({"steps": [g], "cur": [], "say": "Trong lúc chờ, tôi soát test."}, run), ["Trong lúc chờ, tôi soát test."])
        d = [{"id": "D1", "status": "running"}]
        self.assertEqual(self._js({"steps": ["x"], "cur": [["a", "Tranh luận D1"]]}, d), [])

    def test_codex_manager_tracks_commands(self):
        r = NS["new_task"]("Theo dõi lệnh codex " + str(time.time()))
        t = NS["TASKS"][r["id"]]
        NS["wdir"](t).mkdir(parents=True, exist_ok=True)
        t["wi"] = NS["tmsg"](t, "work", "", status="running", started_ts=time.time(), steps=[])
        w, cx = NS["work"](t), {"last": "", "err": ""}

        def ev(typ, **it):
            NS["codex_event"](t, {"type": typ, "item": it}, cx)
        ev("item.completed", id="0", type="agent_message", text="Tôi xem code trước.\nchi tiết")
        self.assertEqual(w["say"], "Tôi xem code trước.")
        ev("item.started", id="1", type="command_execution", command="git status")
        self.assertEqual(w["cur"], [["1", "Chạy: git status"]])
        self.assertNotIn("say", w)
        ev("item.completed", id="1", type="command_execution", command="git status")
        self.assertEqual(w["cur"], [])

    def test_watch_tracks_open_tools(self):
        r = NS["new_task"]("Theo dõi lệnh đang chạy " + str(time.time()))
        t = NS["TASKS"][r["id"]]
        NS["wdir"](t).mkdir(parents=True, exist_ok=True)
        t.update(status="running", pm="claude", session_started=True)
        t["wi"] = NS["tmsg"](t, "work", "", status="running", started_ts=time.time(), steps=[])
        seen = []

        def use(i, d):
            return {"type": "tool_use", "id": i, "name": "Bash", "input": {"description": d, "command": "x"}}

        def done(i):
            return {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": i, "content": "ok"}]}}

        def out():
            for ev in ({"type": "assistant", "message": {"content": [{"type": "text", "text": "Đọc nội dung."}, use("1", "Một")]}},
                       {"type": "assistant", "message": {"content": [use("2", "Hai")]}}, done("1"), done("2"),
                       {"type": "user", "message": {"content": "chữ thường"}},
                       {"type": "assistant", "message": {"content": [use("3", "Ba")]}},
                       {"type": "result", "subtype": "success", "result": "Xong."}):
                yield json.dumps(ev) + "\n"
                seen.append([x[1] for x in NS["work"](t).get("cur") or []])

        class P:
            stdout, stderr, returncode, pid = out(), [], 0, 0
            poll = staticmethod(lambda: 0)
            wait = staticmethod(lambda *a, **k: 0)
        NS["watch"](t, P, {"kind": "followup", "text": ""})
        self.assertEqual(seen, [["Chạy: Một"], ["Chạy: Một", "Chạy: Hai"], ["Chạy: Hai"], [], [], ["Chạy: Ba"], ["Chạy: Ba"]])
        w = [m for m in t["messages"] if m["role"] == "work"][-1]
        self.assertNotIn("say", w)
        self.assertNotIn("cur", w)                       # lượt xong: không còn lệnh "đang chạy"
        self.assertEqual(w["status"], "done")
