# Maestro — workers/sheet.py: Lệnh con `sheet`: đọc Google Sheet theo từng tab (chữ + ảnh trong ô), không tải cả file .xlsx.
# File có ảnh nặng hàng chục MB, Google trả chậm (thực tế 26 MB: 28-120 giây). Trang xem trước của Sheets (htmlview) có sẵn danh sách tab
# và link ảnh thu nhỏ được; chữ lấy từ bản CSV của đúng tab (đủ cả dòng ẩn). Chỉ dùng được với sheet mở cho "bất kỳ ai có link".
# Mọi module dùng chung 1 không gian tên (dev: app.py nạp lần lượt; build: ghép thành 1 file),
# nên KHÔNG import chéo giữa các module. Thứ tự nạp: PARTS trong assemble.py.

SHEET_URL = "https://docs.google.com/spreadsheets/d/"
SHEET_PX = 1000                 # cạnh dài tối đa của ảnh tải về: đủ đọc chữ trong ảnh, nhẹ hơn ảnh gốc nhiều lần
SHEET_INLINE = 30000            # chữ in thẳng ra; dài hơn thì đọc tiếp trong file


def sheet_get(url, waits=(3, 4, 6, 10, 15)):
    """Tải 1 địa chỉ. Kết nối tới Google thỉnh thoảng đứng im (đo thực tế: 4/15 lượt), gọi lại thì được ngay: bỏ sớm, thử lại,
    mỗi lần chờ lâu hơn (phòng khi Google chậm thật)."""
    import urllib.error
    import urllib.request
    rq = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    for i, w in enumerate(waits):
        try:
            with urllib.request.urlopen(rq, timeout=w) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if i == len(waits) - 1 or e.code not in (429, 500, 502, 503, 504):
                raise
            time.sleep(1 + i)
        except Exception:
            if i == len(waits) - 1:
                raise


def sheet_tabs(page):
    """Trang htmlview -> [(tên tab, gid)] theo thứ tự trên sheet (không có tab ẩn)."""
    out = []
    for n, g in re.findall(r'items\.push\(\{name: "((?:[^"\\]|\\.)*)".*?gid: "(\d+)"', page, re.S):
        n = re.sub(r"\\x([0-9a-fA-F]{2})|\\u([0-9a-fA-F]{4})", lambda m: chr(int(m[1] or m[2], 16)), n)
        out.append((re.sub(r"\\(.)", r"\1", n), g))
    return out


def sheet_col(i):
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def sheet_cells(page):
    """Trang của 1 tab -> {(dòng, cột): {"img": [link], "link": [link]}}, tính cả ô gộp. Dòng, cột đếm từ 0."""
    from html.parser import HTMLParser
    from urllib.parse import parse_qs, urlparse
    out, busy = {}, set()

    class P(HTMLParser):
        row, col, cell = -1, 0, None

        def handle_starttag(self, tag, attrs):
            a = dict(attrs)
            if tag == "th":
                m = re.fullmatch(r"\d+R(\d+)", a.get("id") or "")
                if m:
                    self.row, self.col = int(m[1]), 0
            elif tag == "td" and self.row >= 0:
                while (self.row, self.col) in busy:
                    self.col += 1
                self.cell = (self.row, self.col)
                h, w = int(a.get("rowspan") or 1), int(a.get("colspan") or 1)
                busy.update((self.row + y, self.col + x) for y in range(h) for x in range(w))
                self.col += w
            elif tag == "img" and self.cell and (a.get("src") or "").startswith("https://"):
                out.setdefault(self.cell, {"img": [], "link": []})["img"].append(a["src"])
            elif tag == "a" and self.cell and a.get("href"):
                u = a["href"]
                if urlparse(u).path == "/url":              # link bọc của Google: lấy địa chỉ thật
                    u = (parse_qs(urlparse(u).query).get("q") or [u])[0]
                out.setdefault(self.cell, {"img": [], "link": []})["link"].append(u)

        def handle_endtag(self, tag):
            if tag == "td":
                self.cell = None

    P().feed(page)
    return out


def sheet_img(url, dst, get=sheet_get):
    """Tải 1 ảnh đã thu nhỏ -> đường dẫn, hoặc None."""
    try:
        b = get(re.sub(r"=[wsh]\d[\w-]*$", "", url) + f"=w{SHEET_PX}-h{SHEET_PX}")
        ext = ".png" if b[:4] == b"\x89PNG" else ".jpg" if b[:2] == b"\xff\xd8" else ".gif" if b[:3] == b"GIF" else ".webp" if b[8:12] == b"WEBP" else ""
        if not ext:
            return None
        f = dst.with_name(dst.name + ext)
        f.write_bytes(b)
        return f
    except Exception as e:
        dlog(f"sheet img: {e}")
        return None


def sheet_read(url, out, tabs=(), img=True, get=sheet_get):
    """-> (chữ, lỗi). tabs rỗng: tab trong link (không có thì tab đầu); ["all"]: mọi tab."""
    import concurrent.futures
    import csv
    import io
    m = re.search(r"/spreadsheets/(?:u/\d+/)?d/([\w-]{20,})", url)
    if not m:
        return "", "Link không phải Google Sheet"
    base = SHEET_URL + m[1]
    no = "Không mở được sheet (riêng tư, đã xoá hoặc chặn xem): giao codex kèm --drive đọc, hoặc nhờ người dùng mở quyền xem cho người có link"
    try:
        al = sheet_tabs(get(base + "/htmlview").decode("utf-8", "replace"))
    except Exception as e:
        return "", no if getattr(e, "code", 0) in (401, 403, 404, 410) else f"Không tải được sheet: {type(e).__name__}: {e}"
    if not al:
        return "", no
    g = re.search(r"[?#&]gid=(\d+)", url)
    if [x.lower() for x in tabs] == ["all"]:
        pick = al
    elif tabs:
        low = {n.strip().lower(): (n, i) for n, i in al}
        miss = [x for x in tabs if x.strip().lower() not in low]
        if miss:
            return "", f"Không có tab: {', '.join(miss)}. Các tab: {', '.join(n for n, _ in al)}"
        pick = [low[x.strip().lower()] for x in tabs]
    else:
        pick = [x for x in al if g and x[1] == g[1]] or al[:1]
    out.mkdir(parents=True, exist_ok=True)

    with concurrent.futures.ThreadPoolExecutor(8) as ex:
        jobs = [(n, i, ex.submit(get, f"{base}/export?format=csv&gid={i}"), ex.submit(get, f"{base}/htmlview/sheet?headers=true&gid={i}")) for n, i in pick]
        got = []
        for n, i, c, h in jobs:
            try:
                rows = list(csv.reader(io.StringIO(c.result().decode("utf-8-sig", "replace"), newline="")))
            except Exception as e:
                return "", f"Không đọc được tab {n}: {type(e).__name__}: {e}"
            try:
                cells, note = sheet_cells(h.result().decode("utf-8", "replace")), ""
            except Exception as e:
                cells, note = {}, f"(Không đọc được ảnh và link của tab này: {type(e).__name__})\n"
            pics = {(k, j): ex.submit(sheet_img, u, out / f"{safe_name(n, 30)}_{sheet_col(k[1])}{k[0] + 1}{f'_{j + 1}' if j else ''}", get)
                    for k, v in cells.items() for j, u in enumerate(v["img"])} if img else {}
            got.append((n, rows, cells, pics, note))
        parts = []
        for n, rows, cells, pics, note in got:
            s = [f"===== TAB {n} =====\n{note}".rstrip()]
            for r in range(max([len(rows)] + [k[0] + 1 for k in cells])):
                row, ln = rows[r] if r < len(rows) else [], []
                for c in range(max([len(row)] + [k[1] + 1 for k in cells if k[0] == r])):
                    v = [row[c].strip()] if c < len(row) and row[c].strip() else []
                    x = cells.get((r, c)) or {"img": [], "link": []}
                    v += [f"(link: {u})" for u in x["link"] if u not in "".join(v)]
                    for j in range(len(x["img"])):
                        f = pics[(r, c), j].result() if img else None
                        v.append(f"[ảnh: {f}]" if f else "[ảnh: chưa tải]" if not img else "[ảnh: tải lỗi]")
                    if v:
                        ln.append(f"[{sheet_col(c)}] " + "\n".join(v))
                if ln:
                    s.append(f"--- dòng {r + 1}\n" + "\n".join(ln))
            parts.append("\n".join(s))
    rest = [n for n, i in al if (n, i) not in pick]
    return ("\n\n".join(parts) + (f"\n\nTab khác chưa đọc: {', '.join(rest)}" if rest else "")), ""


def cmd_sheet(argv):
    import argparse
    ap = argparse.ArgumentParser(prog="sheet")
    ap.add_argument("url")
    ap.add_argument("--tab", default="", help='tên tab, cách nhau dấu phẩy; "all" = mọi tab; bỏ trống = tab trong link')
    ap.add_argument("--out", default="work/sheet")
    ap.add_argument("--no-img", action="store_true")
    a = ap.parse_args(argv)
    out = Path(a.out).resolve()
    txt, err = sheet_read(a.url, out, [x for x in a.tab.split(",") if x.strip()], not a.no_img)
    if err:
        print("LỖI: " + err)
        sys.exit(1)
    f = out / "sheet.md"
    f.write_text(txt, encoding="utf-8")
    print(txt[:SHEET_INLINE] + (f"\n…(còn tiếp: {f})" if len(txt) > SHEET_INLINE else f"\n(bản lưu: {f})"))
