# Maestro — core/policy.py: Provider policy (v15). Một bảng duy nhất ghi AI nào được dùng, qua đường nào, ai tính phí,
# đã đối chiếu điều khoản ngày nào; cộng "cầu dao": hãng báo khoá / vi phạm điều khoản -> ngắt AI đó, không thử lại.
# Mọi module dùng chung 1 không gian tên (dev: app.py nạp lần lượt; build: ghép thành 1 file),
# nên KHÔNG import chéo giữa các module. Thứ tự nạp: PARTS trong assemble.py.
#
# Nguyên tắc: điều khoản do bảng này quyết (bằng mã), không để AI quản lý (PM) tự quyết. Không né phát hiện, không xoay vòng
# tài khoản, không giả người dùng, không tự chuyển sang đường tính phí. Chỉ dùng CLI chính chủ, người dùng tự đăng nhập,
# app không đọc / lưu / gửi token đăng nhập của CLI.

PROVIDERS = {
    "claude": {
        "name": "Claude", "route": "claude_native", "enabled": True,
        "auth": "Claude Code CLI chính chủ, người dùng tự đăng nhập", "billing": "gói Claude của người dùng (Pro/Max)",
        "status": "chờ Anthropic xác nhận bằng văn bản",
        "reviewed": "2026-12-01", "sources": ["https://code.claude.com/docs/en/legal-and-compliance"],
    },
    "codex": {
        "name": "ChatGPT", "route": "codex_native", "enabled": True,
        "auth": "Codex CLI chính chủ, người dùng tự đăng nhập", "billing": "gói ChatGPT của người dùng",
        "status": "đường chính thức (codex exec); đang tìm hiểu Sign in with ChatGPT",
        "reviewed": "2026-12-01", "sources": ["https://developers.openai.com/blog/codex-as-a-platform",
                                              "https://developers.openai.com/siwc/token-sharing-open-source"],
    },
}
POLICY_F = "policy_state.json"     # trong data/: AI nào đang bị ngắt (hãng báo khoá/vi phạm), lúc nào, thông báo gốc
# Chỉ những câu hãng dùng khi khoá / chặn tài khoản (viết chặt để nội dung bài làm có chữ "suspended" không bị bắt nhầm).
BLOCK_RE = re.compile(
    r"(?:your |this )?account (?:has been |is |was |is currently |has been temporarily )?(?:suspended|disabled|deactivated|banned|terminated)"
    r"|(?:violat(?:es|ed|ion of|ing)) (?:our |the |its )?(?:terms|usage polic|acceptable use)"
    r"|unauthorized[_ ]client|access (?:to [\w .-]{1,40} )?(?:has been |was )?(?:revoked|restricted|suspended)"
    r"|organization (?:has been |is )?disabled|permission_error[^\n]{0,80}(?:suspend|disabled|polic)", re.I)


def _pstate():
    return rjson(DATA / POLICY_F, {}) or {}


def policy_blocked(ai):
    """AI đang bị ngắt vì hãng báo khoá/vi phạm -> {'at', 'msg'}; không -> None."""
    v = _pstate().get(ai)
    return v if isinstance(v, dict) and v.get("at") else None


def policy_check(ai):
    """Trước khi gọi 1 AI (PM, worker, giám khảo, đặt tên...): '' = được gọi; còn lại = lý do không gọi (hiện cho người dùng)."""
    p = PROVIDERS.get(ai)
    if not p or not p.get("enabled"):
        return f"{(p or {}).get('name') or ai} không dùng trong Maestro"
    b = policy_blocked(ai)
    if b:
        return (f"{p['name']} đã tạm ngắt vì hãng báo tài khoản bị hạn chế ({b.get('msg', '')[:160]}). Kiểm tra email/trang tài khoản "
                f"của {p['name']}; xử lý xong vào Cài đặt bấm \"Bật lại {p['name']}\". Maestro không tự thử lại.")
    return ""


def policy_hit(ai, text):
    """Thông báo lỗi có dấu hiệu hãng khoá / chặn vì điều khoản -> ngắt AI này (ghi lại, không thử lại), trả lời nhắn người dùng.
    Không phải -> ''. Hết hạn mức (429) KHÔNG thuộc nhóm này (xử lý riêng: chờ giờ reset)."""
    m = BLOCK_RE.search((text or "")[-4000:])
    if not m or ai not in PROVIDERS:
        return ""
    s = (text or "")[max(0, m.start() - 80): m.end() + 120].strip().replace("\n", " ")
    d = _pstate()
    d[ai] = {"at": int(time.time()), "msg": s[:300]}
    try:
        wjson(DATA / POLICY_F, d)
    except Exception as e:
        dlog(f"policy_hit {ai}: {e}")
    dlog(f"policy block {ai}: {s[:300]}")
    return policy_check(ai)


def policy_clear(ai):
    """Người dùng đã kiểm tra tài khoản xong, bấm Bật lại."""
    d = _pstate()
    if d.pop(ai, None) is not None:
        wjson(DATA / POLICY_F, d)
    return {"ok": True}


def policy_state():
    """Cho Cài đặt: mỗi AI dùng đường nào, ai tính phí, tình trạng, có đang bị ngắt không."""
    return {k: {**{kk: v.get(kk) for kk in ("name", "route", "enabled", "auth", "billing", "status", "reviewed", "sources")},
                **({"blocked": policy_blocked(k)} if policy_blocked(k) else {})} for k, v in PROVIDERS.items()}
