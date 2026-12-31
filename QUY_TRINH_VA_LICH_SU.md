# Maestro — Quy trình làm việc, vấn đề đã gặp và cách giải quyết

Cập nhật đến bản v17.3 (2026-12-31). Source code ở nhánh `main` — đọc kèm `CLAUDE.md` ở đó (kiến trúc, đường dẫn, lệnh build).
Nguồn: lịch sử commit (v1 → v10.2) và các phiên làm việc với Claude Code. Phần chưa kiểm chứng ghi ở mục 6.

---

## 1. Quy trình phát triển (người dùng ↔ AI lập trình)

1. **Nhận yêu cầu** từ người dùng (không phải dev, tiếng Việt, ảnh chụp màn hình + log). Làm đúng phạm vi; phần chỉ "note" thì ghi lại, chưa sửa.
2. **Đọc log nếu có**: file `Maestro-log-*.zip` (nút Export log) → `summary.md`, `debug.log`, `install.log` (UTF-16 lẫn UTF-8, bỏ byte 0), thư mục từng task.
3. **Sửa code** trong `src/app.py` (backend 1 file) và/hoặc `src/ui.html` (giao diện 1 file).
4. **Kiểm tra**:
   - Cú pháp: `python -c "import ast;ast.parse(open('src/app.py').read())"`, `pyflakes`; JS: tách thẻ `<script>` → `node --check`.
   - Chạy app thật với **AI giả**: script `claude`/`codex`/`agy` giả đặt trước trong PATH, biến `FAKE_STATE`, server giả Gemini API + `/api/oauth/usage` + Google Form; `AIO_HOME`, `AIO_PORT`, `AIO_NO_BROWSER=1`.
   - Giao diện: Playwright (bấm thử, chụp màn hình, xem bằng mắt).
   - Code mode: có thể chạy `claude` thật để đo tốc độ/độ đúng (bộ test ẩn).
5. **Phát hành**: `python src/release.py` (+0.1) → build tự chặn nếu lỗi cú pháp/không khởi động được/thiếu địa chỉ cập nhật → commit `vX.Y: <tóm tắt>` → push nhánh làm việc **và** `main` (app tự cập nhật từ `main`).
6. **Báo người dùng** bằng lời dễ hiểu: đã đổi gì, bấm gì để có (nút **Cập nhật**), phần nào chưa kiểm chứng.

Nguyên tắc: không lưu secret trong repo; không tự cấp quyền rộng cho AI (Gmail/Calendar…); phần giao tiếp chỉ soạn nháp; quyết định thuộc người dùng.

---

## 2. Quy trình chạy task trong app

- **Quản lý (PM)**: Claude Code headless (`claude -p`). Không có Claude trả phí → ChatGPT (Codex) làm PM (`pick_pm`, hướng dẫn ghi vào AGENTS.md). Không có gói trả phí nào → chế độ Free + Gemini API key tuỳ chọn.
- **Worker**: ChatGPT (Codex CLI) và Gemini (Antigravity `agy`). Lệnh con: `worker codex|gemini` (`--edit` sửa file thẳng, `--drive` Google Sheets/Docs/Slides, `--bg` chạy nền, `--write`, `--hard`), `wait`, `check`, `judge`.
- **Chia việc**: Claude giữ việc quan trọng/cần tư duy và viết lách; việc khối lượng giao worker. Worker trả đủ nội dung, Claude không viết lại.
- **Chế độ**: Pro / Balanced / Turbo / Eco / Code. Model theo chế độ (`MODEL_PLAN`, `pick_model`), tự hạ model khi sắp hết hạn mức.
- **Giám sát (giám khảo)**: phiên Claude độc lập chấm theo `tasks/criteria.md`. Pro/Balanced/Code tự bật khi đổi chế độ.
  - Không phải code: model nhỏ (Pro: sonnet), ảnh lớn thu nhỏ trước, tối đa 5 phút.
  - File trượt do worker làm → **app tự giao lại đúng worker đó** kèm lỗi, chấm lại riêng file mới (tối đa 2 vòng, không qua Claude).
  - Code: test tự động đã qua hết → **bỏ qua giám khảo**.
- **Tiêu chí gửi worker ngay từ đầu** (`with_criteria`).
- **Hạn mức**: đo theo từng lượt + tổng task; còn ≤2% thì chặn/chờ; "chỉ dùng trong gói" luôn bật, không tắt được.
- **Kết quả**: `<thư mục kết quả>/<Dự án>/<YYYY-MM-DD>/<HH_MM> <tên task>/`, nháp `.work/` xoá khi task xong.
- **Learning**: task xong → bài học (lọc dữ liệu riêng: `scrub`) → Google Form; tác vụ hẹn giờ Chủ nhật gộp vào `src/learnings.md`.
- **Tự cập nhật**: tải từ GitHub API / raw / jsDelivr song song; bộ khởi động chạy bản mới có health-check, lỗi thì quay về bản cũ. Có task đang chạy → hỏi trước (OK: cập nhật ngay, task tự chạy tiếp; Hủy: tự cập nhật khi các task xong).
- **Cài/gỡ**: `Maestro_m_setup.bat` luôn tải bộ cài mới nhất (`Maestro_setup_latest.bat`) từ GitHub; `Maestro_m_uninstall.bat` [1] gỡ giữ data, [2] gỡ và xoá data (hỏi riêng về file kết quả).

---

## 3. Vấn đề đã gặp và cách giải quyết

### 3.1 Cài đặt (Windows/Mac)
| Vấn đề | Giải quyết |
|---|---|
| Máy không có winget | Bộ cài tự tải trực tiếp (v1) |
| Chữ có dấu trong cửa sổ cài bị lỗi | Thông báo trong bộ cài dùng ASCII không dấu |
| Ổ C còn dưới 2 GB | Chuyển Claude Code/npm/Antigravity/.local\bin sang ổ khác bằng junction, báo rõ lỗi hết dung lượng (v5.9, v6.0) |
| Codex lỗi vì không thấy Node.js | Tìm Node ở mọi nơi hay cài, thêm vào PATH, tự tìm lại và thử lại (v5.7, v7.5) |
| PATH phình to sau nhiều lần tự cập nhật → Codex mất node | Sửa cách ghép PATH (v7.6) |
| Phải chạy file cài 2 lần mới cài được ChatGPT | Tự tìm `npm.cmd` cạnh node, thử cài tối đa 2 lần trong cùng 1 lần chạy, thêm `%APPDATA%\npm` vào PATH (v9.9) |
| Mỗi bản mới phải gửi lại file cài | `Maestro_m_setup.bat` tự tải bộ cài mới nhất từ GitHub (v9.9) |
| Bản Mac | `Maestro_setup.command` đóng zip để giữ quyền chạy (v6.9) |

### 3.2 Đăng nhập AI
| Vấn đề | Giải quyết |
|---|---|
| Không copy được link đăng nhập | Mở trong Windows Terminal (v1.7), sau đó đăng nhập ngay trên trang web, dán mã trên web (v2.0, v3.6) |
| Gemini mở trang mã nhưng không có chỗ nhập | Dán mã xác nhận ngay trên trang web (v2.7, v2.8) |
| Antigravity ẩn lỗi khi đường dẫn có dấu cách | Sửa cách gọi (v2.11), ghi lý do khi lỗi (v2.10) |
| Đăng nhập ChatGPT lỗi do biến BROWSER | Bỏ BROWSER, mở cửa sổ nhỏ (v3.4, v5.6) |
| Người dùng không rành công nghệ | Đăng nhập Claude không cần dán mã (v7.8); tự nhận gói trả phí/miễn phí |
| Claude Pro bị coi là chưa rõ gói / không làm quản lý được (có máy `claude auth status --json` không trả `subscriptionType`) | Dự phòng: `planTier` (vd max_5x), rồi `oauthAccount.organizationType` trong ~/.claude.json (chỉ nhận khi email khớp); không đọc được thì ghi debug.log (v11.4) |
| Gemini không hiện email (gọi `agy status` - lệnh không tồn tại) | Đọc email từ dòng 'authenticated successfully as' trong log Antigravity mới nhất; làm mới trạng thái cả Gemini (v11.4) |

### 3.3 Tốc độ
Phân tích log cho thấy khoảng 91% thời gian là **chờ worker**, và giám khảo chấm trượt gây làm lại.
| Vấn đề | Giải quyết |
|---|---|
| Hướng dẫn CLAUDE.md của task quá dài (12.5k ký tự) | Chia mô-đun, chỉ nạp phần cần (~5.8k) (v8.2) |
| Claude viết lại kết quả worker | Worker trả đủ nội dung, Claude không viết lại (v7.1) |
| Gemini không ra ảnh → kẹt | Tự chuyển GPT trong cùng lệnh; chuyển 2 chiều, thử 1 lần, nhớ 30 phút (v9.3, v9.4) |
| Gemini CLI (Antigravity) hết lượt vẽ ảnh (HTTP 429 "exhausted your capacity", mở lại sau 3-5h; tách khỏi Gemini web/app) nhưng vẫn báo SUCCESS; có khi tự vẽ bằng code Python/PIL mà không nói | Đọc log CLI: lấy giờ mở lại, nhớ tới giờ đó (thay vì 30 phút), ảnh tạo sau lúc lỗi chuyển vào `_ve_bang_code`; vẽ dở thì GPT vẽ nốt phần thiếu (kèm danh sách ảnh đã có); Cài đặt hiện "Gemini CLI vẽ ảnh: hết lượt, mở lại lúc HH:MM" (v11.5) |
| Claude gần như không bao giờ hỏi lại (luật quá chặt; hỏi ở cuối câu trả lời nên app báo Xong) | Câu trả lời kết thúc bằng câu hỏi -> task "Chờ bạn trả lời" + thông báo; luật mới: hỏi NGAY trước khi làm khi đề bài mơ hồ/thiếu dữ kiện/có nghi vấn dễ làm sai hướng (tối đa 3 câu, kèm phương án mặc định); hỏi giữa chừng khi vướng (v11.5) |
| Câu hỏi tô vàng, phải gõ tay câu trả lời | Câu hỏi viết dạng "A - ...", "B - ..." (có "(đề xuất)"); giao diện hiện nút lựa chọn như ChatGPT + "gõ câu trả lời khác", không tô vàng (v11.6) |
| Task chạy lâu: tìm trong thư mục kết quả không thấy file đã đạt (file nằm trong nháp ẩn `.work/work/<ID>/vN`, chỉ chép sang khi xong) | Nút "Mở thư mục" từng việc trong Activity; luật: việc đạt chép ngay sang thư mục kết quả (v11.6) |
| File worker làm ra nằm trong nháp `.work`, Claude chép ra sau -> mất công, người dùng không xem được giữa chừng | Worker xong việc nào, app chuyển THẲNG file vào `<thư mục task>/<YYYYMMDD>-<tên việc>` (lần sửa `_v2`), sổ sách ở lại nháp và tự dọn; giám khảo vẫn tự giao sửa được (tìm việc qua export_dir) (v11.7) |
| Giám khảo chấm cả lô ở cuối -> file lỗi phải chờ cả lô xong mới sửa | Có criteria.md: app chấm từng việc vẽ ngay khi xong, trượt thì tự giao sửa (tối đa 2 vòng); trạng thái giữ "đang chấm" tới khi xong; cuối lô chỉ chấm nhanh tính đồng bộ (v11.7) |
| Ô Memory bị kéo lên khi cuộn; task gần đây xếp theo ngày tạo | Giữ vị trí cuộn khi bảng Cài đặt vẽ lại; xếp theo tin nhắn mới nhất (v11.7) |
| Cửa sổ console đen thỉnh thoảng hiện rồi tắt | Nguyên nhân: Gemini CLI tự cập nhật nền ~15-40 phút/lần bằng tiến trình `agy --bg-updater` mở console riêng (máy dùng Windows Terminal làm console mặc định nên hiện cửa sổ); khớp giờ 15:43:29, 16:01:15. Sửa: đặt `AGY_CLI_DISABLE_AUTO_UPDATE=true` (giá trị `1` không có tác dụng) cho mọi lệnh agy; Maestro tự chạy `agy update` ngầm 1 lần/ngày khi không có task (v11.8) |
| Chờ từng worker một | Giao cả lô `--bg`, chờ 1 lần bằng `wait` (v9.3) |
| Turbo vẫn tự xem/làm thêm (vd gen keyframe trước storyboard) | Bớt bước tự kiểm ở Turbo; Turbo không gộp ảnh thành lưới |
| Giám khảo chậm | Model nhỏ cho việc không phải code, thu nhỏ ảnh, timeout 5 phút; app tự giao lại file trượt (v9.9) |
| Code mode chậm hơn Claude Code (80s vs 47s) do giám khảo sau khi test đã qua | Test đã qua hết thì bỏ giám khảo → ~50s (v10.1) |
| Đo mức dùng tốn thời gian | Đo chạy nền sau mỗi lượt (v9.6) |
| Đã thử rồi bỏ: cân tải Claude/ChatGPT, tự mở phiên mới cho task dài | Bỏ theo quyết định người dùng (v9.5) |

### 3.4 Ổn định / dữ liệu
| Vấn đề | Giải quyết |
|---|---|
| Cập nhật giữa chừng làm mất worker | Worker chạy tách rời + lệnh `wait` (v6.4) |
| Bản mới lỗi làm hỏng app | Bộ khởi động + thư mục `versions/`, health-check, tự quay về bản cũ (v4.0) |
| Cập nhật dính bộ đệm GitHub | Tải theo commit mới nhất; song song GitHub API / raw / jsDelivr (v2.9, v5.4) |
| Bộ xếp lịch chết/kẹt | Tự chạy lại, ghi log, hiện lý do chờ (v5.8) |
| Hết hạn mức giữa task | Nhận biết + giờ reset, tự chạy tiếp (v6.5); chặn khi còn ≤2% |
| Codex bị chặn ghi file trên Windows | Sửa cờ chạy (v1.8) |
| Worker không sửa được file của người dùng | `--edit` sửa thẳng (v7.7) |
| Giám khảo chấm cả file nội bộ của worker (status.json…) → tưởng là code, không tự sửa | Bỏ qua file sổ sách khi chấm thư mục (v9.9) |
| Cập nhật khi đang có task chạy | Hỏi trước (v9.9) |
| Code mode không khởi động được trên Windows (`bad escape \U`: đường dẫn `C:\Users…` bị hiểu là ký tự đặc biệt) | Chèn đường dẫn bằng hàm thay vì chuỗi; đã rà, không còn chỗ nào cùng kiểu (v10.2) |

### 3.5 Giao diện
| Vấn đề | Giải quyết |
|---|---|
| Bôi đen chữ trong chat bị mất do vẽ lại | Hoãn vẽ lại khi đang chọn chữ (v1.12) |
| Nút "Task mới" luôn tối như đang chọn | Chỉ tô khi ở trang Task mới (v8.3) |
| Bấm Code mode bị nhận nhầm là nút đính kèm | Sửa bắt sự kiện; Code là 1 chế độ trong menu (v8.1) |
| Menu chế độ bị đầu trang che | Kiểm tra vị trí + z-index |
| Thu thanh bên làm vỡ lưới | `grid-template-columns:minmax(0,1fr)` |
| Mốc "x phút trước" đứng yên | Tự cập nhật mỗi 50 giây (v9.7, v9.8) |
| Mở task lần đầu, nút Giám sát/Project hiện theo trang chủ | Truyền đúng task khi vẽ đầu trang (v9.9) |
| Kết quả 2 lần vẫn chưa đúng | Gợi ý bật Giám sát, nút ngay cuối đoạn chat (v9.9) |
| Phong cách | Porcelain 2.0: font Geist, icon Lucide, chat 820px (v8.6) |
| Thư mục kết quả khó tìm (<dự án>/<ngày>/<giờ tên task>, trùng tên thì "(2)") | `<số thứ tự> - <tên đoạn chat>` (có dự án thì nằm trong thư mục dự án); mỗi lần xuất vào thư mục con `YYYYMMDD-<tên>`, sửa lại thì tạo thư mục mới. Lượt đầu chờ đặt tên tối đa 10 giây để thư mục đúng tên đoạn chat (v11.1) |
| Kết quả kém dần, chậm (so với ply36 Tug of War 23/11: GPT vẽ trực tiếp, hướng dẫn ngắn, phiên mới): Gemini trước cho ảnh, hướng dẫn 21,9k ký tự, nhiều bước (tiêu chí, chấm, A/B), phiên nối tiếp từ 23/11 | v11.9: bỏ luật Gemini trước, app tự học chọn worker theo kết quả + thời gian (worker_stats.json; Gemini vẽ kém -> giao thẳng GPT, 24h cho thử lại); theo dõi worker đang chạy, dừng sớm khi hết lượt / GPT im lặng quá 5-8 phút / chạy quá 4 lần thường thấy; worker ảnh không tự kiểm tra kỹ; nhãn bên đang làm thật; Giám sát tắt = chỉ giao việc (không tiêu chí/giám khảo/tự xem lại); câu hỏi A/B là tuỳ chọn; đề bài tự học (mẫu đề bài làm tốt); bộ nhớ gọn (chung <=700 + lịch sử theo dự án), bộ nhớ dự án dài chỉ nhúng 1.000 ký tự đầu; phiên Claude >=20 lượt hoặc nghỉ >1 ngày -> tin nhắn mới mở phiên mới kèm tóm tắt. Hướng dẫn Mini Soccer: 21,9k -> ~12-13k |
| Tin nhắn gửi lúc task chạy ngắt lượt đang làm (12/105 lượt bị ngắt); có question.md thì mất câu trả lời (16:59 26/11: chỉ hiện A/B); hướng dẫn đổi mỗi lượt (số liệu worker, bộ nhớ, hạn mức, ngày) -> Claude bị bắt đọc lại ~12k ký tự mỗi lượt; giám khảo chấm thêm cả lô ở cuối; bộ nhớ cập nhật mỗi lượt | v12.3: K1 tin nhắn lúc đang chạy -> xếp hàng, chạy ngay sau lượt (nút ⚡ Gửi gấp mới ngắt); K2 hiện cả câu trả lời + câu hỏi; K3 phần hay đổi (bộ nhớ, số liệu chọn worker, mẫu đề bài, hạn mức) gửi kèm tin nhắn khi đổi, CLAUDE.md ổn định; K5 file app đã chấm không chấm lại cả lô; K6 bộ nhớ cập nhật ở lượt đầu + sau mỗi 5 lượt |
| Giám khảo chấm trượt ~85% vì lỗi thẩm mỹ, mỗi ảnh vẽ 3 lần + chấm 3 lần (~1 phút/lần), bản sửa có khi kém hơn; mục "Còn tồn tại" xuất hiện mọi lúc (bộ nhớ ghi khuôn báo cáo của task phát triển); Balanced bật Giám sát mặc định; đề bài/ model vẽ ảnh khác v1.7 | v12.4: A chỉ nêu tồn tại khi có vấn đề thật; B bộ nhớ không ghi/lọc khuôn báo cáo; G1 giám khảo chỉ đánh trượt lỗi BẮT BUỘC (thẩm mỹ -> pass + notes); G2 tối đa 1 vòng vẽ lại, vẫn trượt và không ít lỗi hơn -> giữ bản trước (bản sửa vào _ban_cu/..._ban_sua_truot); G3 ảnh chấm 768px, chỉ công cụ Read, giới hạn số bước, chỉ mở ảnh mẫu khi tiêu chí cần so mẫu; H1 Giám sát mặc định chỉ Pro/Code; H2 Giám sát tắt: đề bài vẽ ảnh ngắn như v1.7, không gắn tiêu chí; H3 ChatGPT vẽ ảnh dùng model + mức suy nghĩ mặc định tài khoản |
| Task lỗi liên tục nhưng giám khảo chấm đạt 100% (27/11 10:46: 9/9 ảnh đạt dù tiêu chí BẮT BUỘC "giống nhân vật, ~6.5 đầu"; người dùng báo SS4 sai tỉ lệ): giám khảo tự chấm không có ảnh mẫu, dùng haiku + ảnh 768px, luật G1 dễ cho đạt; hướng dẫn cho Claude quá nhiều luật | v12.5: giám khảo Opus 5.5 mức low (mọi chế độ); J1 đưa tối đa 3 ảnh mẫu (ảnh người dùng gửi + bản đã chốt mà đề bài/tiêu chí nhắc tên, bỏ ảnh *_danhdau); hướng dẫn cho Claude chỉ giữ Vai trò, Thư mục, Giao việc, Số worker, Nghiệm thu, Luật theo chế độ, Khi cần hỏi, Cấm (~5,4–6,3 nghìn ký tự); bỏ tự chọn/theo dõi/tự chuyển worker và lưu lý do lỗi; đề bài gửi worker 1 mẫu chung |
| Worker hết lượt bị treo do Claude tự viết lệnh chờ ngầm; gõ chữ trễ khi mở Activity với đoạn chat dài | v12.6 (Maestro tự phát hành): Claude tự quyết chuyển bên hay chờ; chờ thì ghi tasks/resume_at.txt, app hẹn giờ chạy tiếp, người dùng vẫn nhắn được; trả lời xong 20 giây mà tiến trình còn sống thì app dừng hẳn; cô lập vùng chat (~85 ms -> ~10 ms/phím) |
| Task hỏi liên tục ở cuối câu, đưa phương án bắt chọn thay vì tự chọn tối ưu; lựa chọn A/B dạng chữ, bị lặp 2 lần; câu hỏi cuối câu cũng báo "Cần bạn". Nguyên nhân: luật cũ (tới 12.4 "cuối câu hỏi có làm không", tới 12.6 mời trình bày A/B), app coi mọi câu kết thúc bằng "?" là chờ trả lời, tin nhắn dạng câu hỏi bị phân loại HỎI ĐÁP (không được làm), phiên dài bắt chước các lượt hỏi trước, Claude ghi lựa chọn cả trong câu trả lời lẫn question.md | v12.7 (Maestro): nút A/B chỉ cho câu hỏi giữa chừng (question.md), hỏi cuối câu chỉ là chữ, không "Cần bạn"/thông báo; luật MẶC ĐỊNH TỰ QUYẾT. v12.8 (Maestro): báo kết quả ngắn, bỏ mục Đã kiểm tra/Còn tồn tại. v12.9: bỏ trọn khối lựa chọn lặp (cả dòng con, tiêu đề, câu mời chọn không có "?" cuối dòng); mô tả lựa chọn hiện trong nút; bỏ luật ngược còn sót (Turbo "ghi phần chưa kiểm tra", "không đảm bảo chất lượng thì hỏi"); bộ nhớ không học thói quen đưa phương án để chọn |
| Claude trả lời dài, nhiều thuật ngữ (người dùng phần nhiều không làm code); bộ luật 77-110 dòng, 4 lớp cùng quy định cách làm việc (luật app, Cài đặt, ghi nhớ, ghi chú mỗi lượt HỎI ĐÁP/VIỆC NHỎ) nên mâu thuẫn; danh sách số hiện 1,1,1; tên task dài dù người dùng đã đặt tên ở dòng đầu; việc R1 xuất vào thư mục R; popup không đóng khi chạm ra ngoài trên iPhone, ảnh không có nút đóng, mở ảnh tự bật đánh dấu nên không chụm phóng to được; Mở thư mục ra thư mục mặc định dù đã xuất ra ổ chung | v14.0: mã chung chỉ dạy cách dùng Maestro, sở thích riêng nằm ở Cài đặt + ghi nhớ, 1 dòng thứ tự ưu tiên (tin nhắn > Cài đặt > ghi nhớ > luật app); CLAUDE.md ~59 dòng, phần ảnh/Drive/sửa file ở ./rules/*.md; Cài đặt > Kiểu trả lời (Ngắn gọn mặc định) + khối Xem chi tiết; bỏ ghi chú phân loại; giới hạn cứng bằng mã (hook chặn xoá ngoài thư mục, Eco/Free 1 worker); danh sách lồng nhau đúng số; tên = dòng đầu ngắn; nhóm theo loại file; đóng popup bằng pointerdown, nút X, mở ảnh ở chế độ xem + chụm 2 ngón; ưu tiên thư mục người dùng chỉ định (cả \server\share). Đo thử thật 4 câu hỏi: câu trả lời ngắn hơn 35-45%, nhanh hơn |
| Không có nút Mở thư mục khi lượt chỉ báo lại file đã làm từ trước; thẻ kết quả liệt kê cả file .git/objects; bật máy xong vẫn phải chạy file bat vì Maestro trong thư mục Startup mở gần như sau cùng | v14.1: câu trả lời chỉ tới thư mục có sẵn vẫn hiện thẻ + nút Mở thư mục; bỏ qua .git, node_modules... khi quét kết quả; Mở Maestro khi đăng nhập dùng nhóm tự mở sớm (cùng lượt Edge/Chrome), máy cũ tự chuyển khi cập nhật |
| Tin nhắn đầu chỉ là tên để đặt tiêu đề (vd "Cozy Drink Match") nhưng Claude coi là việc: dò thư mục, tìm khắp dữ liệu rồi hỏi A/B/C/D (~36 giây, tốn hạn mức) | v14.2: tin đầu 1 dòng, <= 5 từ, không động từ/câu hỏi/file/đường dẫn -> app đặt tên + trả lời ngay, không gọi AI; tin sau vẫn kèm tên đó ("Task mới: <tên> + Bổ sung") |
| Báo cáo xong việc lớn dài 23-30 dòng: mục đã kiểm/chưa kiểm, rủi ro đều nằm ở phần hiện ra (luật "việc phải làm và lỗi luôn ở trên" + ghi nhớ "nêu rủi ro"); bộ nhớ bị model nhỏ viết lại, rơi 8/10 dòng | v14.3: phần trên 3-10 dòng cả khi việc lớn, chỉ kết quả/file/việc phải làm/lỗi chặn; còn lại xuống Chi tiết (thử thật 2 task: phần trên ~1.650 -> ~900 ký tự); bộ nhớ mỗi lần cập nhật bỏ tối đa 2 dòng cũ (`mem_keep`) |
| v14.3 ép 3-10 dòng là sửa luật chung theo ý 1 người; người dùng muốn trả lời tự nhiên kiểu ChatGPT; nút Mở thư mục bấm 1 lần là bị khoá (khung chat chỉ vẽ lại tin đổi nên nút không mở khoá) | v14.4 (theo handoff Hoàng duyệt): 1 kiểu Tiêu chuẩn cho mọi người dùng, bỏ lựa chọn Ngắn gọn/Chi tiết và giới hạn dòng, kèm 1 ví dụ xong việc + 1 ví dụ hỏi đáp ngắn (không ví dụ thì câu hỏi đơn giản ra tiêu đề + bảng); reply_style cũ trong config bị bỏ; nút tự mở khoá sau khi lệnh chạy xong |
| Ảnh xem trước vỡ, bấm tên file/menu chuột phải không chạy (v14.0 lỡ xoá `out_file`); mỗi nhóm chỉ 1 thư mục `YYYYMMDD-<nhóm>`, sửa lại thì bản cũ bị dồn vào `_ban_cu` nên khó biết lần nào đổi gì; Mở thư mục mở thư mục task thay vì thư mục chứa sản phẩm; Đang làm chỉ hiện "Giao S1 cho ChatGPT" | v14.5 (Hoàng duyệt): khôi phục `out_file` + test quét lời gọi hàm không tồn tại; xuất file như ChatGPT: mỗi lượt 1 thư mục nhóm (`ASO`, lượt sau `ASO_2`, `_3`; bản cũ để nguyên; `group_dir` + `.work/.turn`, khoá khi nhiều worker song song), bỏ tiền tố ngày, có số phiên bản thì nhóm `<Tên>-v<bản>`, lệnh `outdir <nhóm>` cho file Claude tự làm; `_ban_cu` chỉ còn trong 1 lượt; thẻ kết quả mở thẳng thư mục nhóm khi mọi sản phẩm (bỏ qua `code/`) chung 1 nhóm (`odir`); Đang làm hiện "ChatGPT: <việc>" từ dòng đầu đề bài; bỏ dòng tốn % phiên |
| Rủi ro khoá tài khoản khi phối hợp nhiều AI (3 file handoff 30/11-01/12): Google ghi rõ cấm app bên thứ ba gọi Antigravity CLI bằng gói cá nhân (FAQ + Terms mục 6, đã đọc lại 01/12); Maestro đọc token Claude để đo hạn mức, đọc auth.json của Codex, tự chuyển sang Gemini API key khi CLI lỗi (có thể phát sinh phí) | v15.0 (Hoàng duyệt): bỏ hẳn Gemini (worker, đăng nhập, bộ cài, API key, xoá key đã lưu); bỏ đọc token Claude/Codex (hạn mức Claude chỉ biết khi CLI báo hết lượt); provider policy `core/policy.py` + cầu dao: hãng báo khoá/vi phạm -> ngắt AI đó, không thử lại, nút Bật lại. Soạn thư xin Anthropic xác nhận (Hoàng tự gửi) và kế hoạch Sign in with ChatGPT (chưa làm: SIWC preview không hỗ trợ tạo ảnh, chỉ Plus/Pro; repo chưa có LICENSE) |
| Muốn ép mọi máy lên bản mới ngay (bản sửa điều khoản); Cài đặt còn nhiều chữ giải thích thừa | v15.1 (Hoàng duyệt): `release.py --urgent` ghi `"urgent": true` vào latest.json -> máy đang chạy task cũng cài ngay (task tạm dừng, tự chạy tiếp), chỉ có hiệu lực với máy đã lên 15.1; gỡ khung "Cách Maestro dùng AI", dòng Chế độ Free ở trang chủ, các ghi chú/gợi ý dài |
| Lệnh / prompt cần copy nằm trong khối code không có nút Copy, phải bôi đen (khối còn bị gạch chân từng dòng) | v15.2: khối ``` trong câu trả lời có nút Copy; ```text hoặc không ngôn ngữ = khối văn bản chữ thường tự xuống dòng (kiểu ChatGPT), có ngôn ngữ = code mono + nhãn; REPLY_STYLE dặn Claude đặt đoạn cần dán nơi khác vào khối này |
| Task Code gần như chỉ Claude làm (139 lượt, 8 việc giao ChatGPT); người dùng muốn nâng/hạ model, chọn AI ngay trong tin nhắn; app hiện ChatGPT còn 56% tuần trong khi thật 37% (Codex không chạy trên máy từ 27/11, app đọc file phiên cũ); task mới nhớ chế độ cũ | v15.3 (Hoàng duyệt, không thêm nút, không đổi AI quản lý): `core/prefs.py` đọc yêu cầu model/AI trong tin nhắn bằng mã (mặc định 1 lượt, "từ giờ/cả task" giữ cả task), chặn worker khi "Claude tự làm", bắt buộc + cảnh báo khi "giao GPT phần X"; dòng cân đối hạn mức mỗi lượt + bắt buộc giao khi lượt dài không giao; luật Code mode liệt kê việc giao codex; hạn mức ChatGPT hỏi Codex app-server `account/rateLimits/read` (không tốn lượt) khi bấm làm mới hoặc 4 giờ/lần, hiện tuổi số liệu; task mới luôn Balanced |
| Học từ skill 100x (DeadInternetStudios, MIT): luôn có model khác review, kiểm giao diện nhiều cỡ màn hình; chữ đếm "1/2 việc xong" bị hiểu là đầu việc của người dùng | v15.4 (Hoàng duyệt mục 1, 2): ChatGPT tự soát code sau lượt Code có sửa file code (`run_review`, codex read-only, đề bài ghi ra file vì codex.cmd hỏng khi tham số có ký tự đặc biệt), lượt sau Claude nhận lỗi; `check page <url>` (Edge/Chrome qua DevTools) 5 cỡ màn hình + chữ tràn/cắt, nút nhỏ, lỗi console, contact.png; chữ đếm "ChatGPT: x/y việc xong". Không làm: ước tính thời gian (Hoàng bỏ), cài nguyên bộ 100x (tốn lượt) |
| Task Auto Creative Uploader: Claude gộp research 5 network × 7 câu vào 1 việc `--hard`, giao xong gọi `wait` ngay, ngồi chờ không làm gì (ChatGPT mới dùng 17% hạn mức 5 giờ); luật cũ "việc nhẹ thì gộp, không chia vụn" không nói khi nào nên chia | v15.5 (Hoàng duyệt 4 mục): luật chia việc lớn nhiều phần độc lập thành nhiều việc `--bg` cùng lúc (research 5 network = 5 việc), việc nhẹ/cần thống nhất vẫn gộp; giao xong tự làm phần không cần kết quả worker rồi mới chờ; `wait --any` trả về khi có thêm 1 việc xong (mã lỗi chỉ xét việc đã xong); `--hard` không dùng cho research/viết nội dung. Lõi CLAUDE.md giữ ≤52 dòng. Chưa đo thời gian tiết kiệm thật |
| Task playable: Windows báo không tìm thấy thư mục kết quả, 3 file mất hẳn - Claude gọi `outdir` khi đang đứng ở .work/scripts, `group_dir` lấy cwd làm gốc nên trả về .work/<nhóm>, nháp bị xoá khi task xong; lượt sau báo "401 OAuth access token has expired" (2 phiên Claude chạy cùng lúc, nhận định chưa kiểm chứng) | v15.6 (Hoàng duyệt): `work_root` (AIO_WORK app đặt cho lượt, dò .turn) cho `group_dir`; `rescue_scratch` chuyển file/thư mục câu trả lời nêu trong .work sang OUTPUT/<nhóm> (chỉ đúng file nêu, nhiều đường dẫn, `_free_name` không ghi đè/lồng, sửa cả trường q), bỏ qua task legacy; `AUTH_RE`: lỗi đăng nhập tự chạy lại đúng lượt 1 lần sau 20 giây (đánh dấu trong next.auth_retry), vẫn lỗi thì hướng dẫn Cài đặt > Đăng nhập. 3 file đã mất không khôi phục được |
| Task Mini Soccer: "gpt viết brief" mất 10 phút (AI chat ~30 giây) - Claude tự nâng thành Word nhúng storyboard + bảng 35 asset đo thật; ChatGPT 5 phút 50 giây, trong đó ~1 phút 15 giây cố mở Word bằng điều khiển máy tính; task bản cũ (legacy, nháp = _AI-Orchestrator/tasks/<id>) không tự xuất file, `outdir` trả _AI-Orchestrator/tasks/<nhóm> -> Claude chép tay ~2 phút, để lại thư mục lạc | v15.7 (Hoàng duyệt): `AIO_OUT` + `out_root` cho `group_dir`/`export_products` (task bản cũ xuất đúng OUTPUT); `fix_stray_groups` khi khởi động chuyển thư mục lạc (theo .groups.json) về OUTPUT, file trùng hệt thì bỏ bản lạc; luật Vai trò: viết nội dung trả bằng chữ (.md/.txt), Word/Excel/PDF chỉ khi được yêu cầu; worker: không mở ứng dụng giao diện để kiểm tra. Test xoá biến AIO_* khi chạy trong lượt Maestro |
| Nhập link/mã trên máy khác: "Chưa kết nối được máy tính" - debug.log có 3.178 lần `remote_start: WinError 32 ... cloudflared.log` từ 30/11 16:12; kênh ntfy trống. `remote_watch` xoá remote.json trước khi gọi `remote_start` -> mất pid, cloudflared cũ mồ côi không bị dừng, giữ khoá log -> bật lại thất bại mãi | v15.8: giữ remote.json; `remote_orphans` dò mọi cloudflared chạy từ bin của Maestro (Get-CimInstance / pgrep) và dừng trước khi bật lại, cả khi tắt; log còn bị khoá thì ghi cloudflared-<giờ>.log |
| Sau 15.8 vẫn "Chưa kết nối được máy tính": cloudflared xin link lúc được lúc không (`tls: server did not echo the legacy session ID`, 3/5 lần chạy tay được) mà app chờ 90 giây + 60 giây mỗi lần, regex còn nhận nhầm https://api.trycloudflare.com trong thông báo lỗi; mạng công ty dùng DNS lọc Cisco (dns.sse.cisco.com) không trả địa chỉ *.trycloudflare.com (DNS công cộng có) -> app tưởng link chết, tạo lại mỗi 1-2 phút | v15.9: thử lại ngay tối đa 4 lần khi cloudflared báo lỗi xin link, regex bỏ api.; gh-pages tự hỏi lại link mỗi 10 giây trong 3 phút. v16.0: lỗi DNS thì `remote_local_ok` (cloudflared còn chạy + log đã Registered tunnel connection) thay vì coi là chết. Không vượt DNS lọc của công ty: máy nằm sau bộ lọc đó vẫn không mở được link trycloudflare |
| Máy mới báo Cloudflare Error 1033 lúc 21:25:30: kênh ntfy còn link 21:21 mà bản 15.8 đã dừng (tạo lại do DNS), link mới 21:25:49 | v16.1: `remote_start` báo "starting" lên kênh trước khi tạo link mới; trang chuyển tiếp thấy không phải link thì chờ, hỏi lại mỗi 10 giây |
| Kết nối máy khác rất thiếu ổn định, nhất là khi máy chính vào screen saver: app tự kiểm tra link qua mạng công ty (bị chặn TLS/DNS) nên tạo lại link liên tục (21:34, 21:43, 21:48...), mỗi lần tạo lại cloudflared hay lỗi TLS và Cloudflare trả 429 vì xin quá nhiều; máy ngủ thì kết nối mất | v16.2: cloudflared chạy với `--metrics 127.0.0.1:<cổng+1>`, `remote_ready` hỏi /ready (ok/down/gone) thay cho gọi link công khai; `remote_watch` chỉ tạo lại khi cloudflared mất hẳn hoặc mất nối quá 5 phút; `keep_awake` (SetThreadExecutionState / caffeinate) giữ máy không ngủ khi bật; `cf_spawn_creds` xin link bằng Python rồi `cloudflared tunnel run --credentials-file` (xen kẽ với cách gốc). Chưa xác nhận từ máy ngoài: máy dev nằm sau mạng công ty |
| Giao việc mà chỉ nhận "Xong." (Parcel 02/12 20:58, 21:17, 03/12 09:14): Claude chạy lệnh nền (run_in_background, chờ GitHub Actions) rồi kết thúc lượt -> lệnh nền bị dừng; lượt sau mở đầu bằng thông báo lệnh nền bị dừng, Claude trả "No response requested." -> kết quả rỗng, app hiện "Xong." | v16.3 (Hoàng duyệt): kết quả rỗng/"No response requested." -> chạy lại yêu cầu 1 lần (`EMPTY_RETRY_NOTE`: kiểm phần đã làm, không làm lại; gộp `_redirect`; không đụng khi đã có resume_at.txt), vẫn rỗng -> báo lỗi; luật Worker: không chạy lệnh nền rồi kết thúc lượt, chờ CI thì hẹn giờ |
| "Quá máy móc": hỏi Parcel "rule bắt file là gì" nhận "Tôi đã ghi việc này vào danh sách bản sau" - Claude đã trả lời đầy đủ giữa lượt (Profile 1 chạy extension cũ), rồi Edit file danh sách và kết thúc bằng câu ngắn; kết quả CLI chỉ là đoạn chữ cuối | v16.4 (Hoàng duyệt): `merge_reply` khi hiện câu trả lời: câu cuối < 300 ký tự mà trước đó có đoạn >= 200 ký tự -> ghép đoạn dài gần nhất + câu cuối; giữ nguyên JSON/code; kiểm tra trả lời rỗng vẫn dùng kết quả gốc; luật: câu trả lời đầy đủ ở tin cuối, sau lệnh cuối |
| Chậm, tốn token, máy đơ (Glance 04/12: handoff + research 19 phút; mỗi việc research GPT ~50 lượt gọi, 3,7-4,2 triệu token vì Claude gộp 11 câu hỏi/việc, bắt ghi nguồn từng ý + file báo cáo 16 KB; Claude quét cả ổ tìm BatteryHub, viết thêm báo cáo 17 KB mất 4 phút; RAM 90% do 11 cc1plus build C++ 12 luồng ở ưu tiên thường) | v16.5 (Hoàng duyệt): AI + lệnh con luôn BELOW_NORMAL; `build_env` giới hạn CARGO_BUILD_JOBS/CMAKE_BUILD_PARALLEL_LEVEL/MAKEFLAGS = CPU/3; `ram_gate` chờ RAM trống >= 2 GB sau khi giữ chỗ, giãn 8 giây; 16 GB: 3 task x 2 worker; luật: đọc ổ chỉ khi cần, thông tin bên ngoài tra web, tra ít câu tự làm, không viết file báo cáo; `too_broad` trả lại đề tra cứu > 6 câu; worker research trả lời ngắn, chỉ gửi input khi đề dùng tới; `with_result` in kết quả trong lệnh wait; `--use` (worker nhận thẳng kết quả việc trước), `.maestro_notes.md`, `tasks/chung.md`; link bấm được + `/api/open-path` (chặn UNC/ổ mạng, không chạy file); số (1) trên tab theo `markSeen`; `clip` + `chat_full.md` khi đổi phiên; `mem_clean` bỏ dòng cụt (nguyên nhân: cắt cứng 1.000 ký tự). Chưa đo thời gian/token trong task thật |
| Hỏi chưa đúng lúc, sửa lỗi kiểu đoán (Hoàng hỏi 07/12 áp dụng gì từ obra/superpowers mà không ảnh hưởng task/user khác; brainstorming hỏi kỹ ngược v12.7) | v16.6 (Hoàng duyệt): mục Hỏi người dùng giữa chừng: chỉ hỏi khi thiếu dữ kiện bắt buộc / 2 hướng khác hẳn nhau / việc không hoàn tác; việc lớn gom 1 câu kèm cách hiểu yêu cầu; giữa chừng chỉ ở điểm rẽ mới, làm xong phần không phụ thuộc trước; luôn có "(đề xuất)", ghi "Đã chọn: ..." cho điều tự quyết. Task Code (`MD_CODE_ONLY`, task khác không ghi/không liệt kê): `rules/debug.md` tìm nguyên nhân trước khi sửa, 3 lần chưa qua thì dừng báo; `rules/review.md` kiểm từng góp ý soát code với code thật; worker báo sửa xong phải xem file đổi + chạy lại test. Không cài nguyên bộ superpowers (tự bật mọi phiên, chọi quy trình Maestro). Chưa đo trong task thật |
| Điện thoại không xem được Activity, gõ bị nháy chữ, vuốt lên xuống bị trôi sang 2 bên; muốn áp dụng ý hay từ deepseek-ai/chat-demo (Hoàng 18/12, bỏ giao diện tối và nhập giọng nói) | v16.7 (Hoàng duyệt): Activity là thẻ aside nên bị luật ẩn thanh bên ẩn theo, cột 320px ép đoạn chat còn ~70px -> Activity phủ kín màn hình; khoá chiều ngang + ô nhập 16px (iPhone không tự phóng to); ô nhập chỉ đo lại khi xoá bớt (thu về auto mỗi phím làm khung chat co giãn). Sửa tin ngay trong bong bóng / Làm lại -> phiên bản mới, giữ bản cũ, ‹ 1/2 › chuyển qua lại; công thức KaTeX + sơ đồ Mermaid (tải khi cần); xuất / nhập đoạn chat .zip |
| Sáng 24/12 mọi task báo "Không khởi động được task: [WinError 6] The handle is invalid", nhắn lại vẫn lỗi | Không phải do lệnh của Claude đổi: Claude bị đăng xuất, app đăng nhập lại lúc 08:55 bằng terminal ẩn (pywinpty); terminal đóng thì handle stdin/stdout của app chết, `subprocess` có chuyển hướng mà không ghi rõ stdin sẽ lỗi (đầu tiên là `attrib` trong `write_claude_md`). Tái hiện được trên Windows thật. v16.8: 18 lệnh con ghi rõ `stdin=subprocess.DEVNULL`; test `V168` bắt buộc chuyển hướng 1 luồng thì ghi rõ cả 3 |
| Hoàng 28/12: đã chuyển sang RustyFiles (đặt làm trình mở thư mục mặc định) mà Maestro vẫn mở bằng Windows Explorer | `open_path` chạy PowerShell gọi thẳng `explorer.exe`, bỏ qua trình mặc định. v16.9 (Hoàng duyệt): `folder_handler` đọc `HKCU\Software\Classes\Folder|Directory\shell\<verb>\command`, khác Explorer thì `folder_cmd` thay `%1/%V/%L` bằng thư mục và mở bằng đúng trình đó (chọn sẵn file -> mở thư mục chứa file); không đặt thì giữ Explorer như cũ. Test `V169`. Chưa bấm thử nút trong app |
| Hoàng 29-30/12: model mới (Opus 5.6, GPT-6.3 Astra) Maestro chưa dùng; Activity và màn hình chính sai trạng thái, danh sách việc con | Việc con gắn vào lượt theo giờ cập nhật status.json (thường là giờ xong) -> việc giao ở lượt bị ngắt hiện ở lượt sau; việc mới đặt lại tên cũ (R1, S1) bị ẩn khi đang chạy vì chỉ so tên; việc xong không có giám khảo vẫn hiện "Đạt"; CLI chạy -p không tự cập nhật nên bí danh `opus` vẫn là 5.5. v17.0 (Hoàng duyệt): worker ghi `started_ts`, gắn lượt theo giờ giao, so tên + giờ giao (`sub_key`); worker của lượt bị ngắt vẫn "Đang làm" khi task còn chạy; "Xong" khi không có giám khảo; Claude `claude-opus-5-6`/`claude-sonnet-5-6`, giám khảo Opus 5.6; ChatGPT: GPT-6.3 Astra cho việc khó/Pro/"GPT cao nhất" (mức high), dự phòng GPT-6.1 Sol; `claude update` 1 lần/ngày lúc rảnh. Test `V170`. Chưa thấy trên task thật |
| Hoàng 30/12: thẻ "Đang làm" không phải việc đang làm; idea creative của Claude nhạt, muốn Claude và GPT tự tranh luận; gõ `/` hiện list skill; menu mẫu cũ đè lên chữ đang nhập, gõ dấu cách vẫn hiện | Thẻ cũ lọc bỏ bước chạy lệnh nên giữ câu nói cũ. v17.1 (Hoàng duyệt): lưu lệnh đang chạy (`cur`) và câu vừa báo (`say`). Menu `/` ở đầu dòng, luôn mở phía trên ô nhập; Hoàng chốt 5 mục: debate, btw, review, summary, compact (bỏ hook, brief, data, research). `/debate`: `workers/debate.py`, 3 vòng, không AI nào ra lệnh. `/btw`: phiên riêng chỉ đọc, tin role `btw` nên AI của task không thấy. `/compact`: `claude -p "/compact"` trên chính phiên; ChatGPT quản lý thì mở phiên mới kèm tóm tắt. Test `V171`, `Skills`; đã chạy thật debate, btw, compact với Claude |
| Chạy thật `/review` (30/12): Claude báo không gọi được ChatGPT vì lệnh chưa được cấp quyền | `--allowedTools` chỉ có Bash, Claude Code trên Windows có thêm công cụ PowerShell: lần nào Claude chọn PowerShell là bị chặn (đã thử so sánh). v17.2 (Hoàng duyệt): `one_shell` tắt PowerShell khi máy có Git, không cấp thêm quyền. `debate_dead`: tranh luận chết đột ngột báo lỗi ngay. Skill `/debate` cho app Claude: thư mục `~/.claude` được bảo vệ nên đưa bộ cài cho Hoàng tự bấm, không nằm trong repo |
| Hoàng 30/12: task debate Singer lâu (10 phút); đọc sheet trực tiếp kèm ảnh thay vì tải về; giảm thời gian chờ | Tải cả file .xlsx 26 MB mất 2 phút; bài tranh luận dài không giới hạn. Đo được kết nối tới Google thỉnh thoảng đứng im (4/15 lượt). v17.3 (Hoàng duyệt): lệnh `sheet` đọc theo tab, chữ từ CSV, ảnh trong ô thu nhỏ, tự gọi lại (4-16 giây); debate tối đa 900 từ, Claude nghĩ mức vừa (385 -> 152 giây trên cùng đề); quy tắc gọi lệnh cùng lúc. Sheet riêng tư, ảnh nổi ngoài ô: chưa đọc được bằng lệnh này. |
| Muốn dùng Maestro trên điện thoại, mọi mạng, không cài app | Cloudflare Quick Tunnel (cloudflared tự tải, chạy tách khỏi app) + mã bí mật (cookie). QR cố định: trang GitHub Pages (nhánh `gh-pages`) đọc link hiện tại từ kênh ntfy.sh rồi chuyển sang; mã nằm sau `#` (v10.4) |
| Giao diện điện thoại tràn ngang, composer lơ lửng | Thanh bên thành ngăn kéo, composer sát đáy trang chủ (v10.4) |
| Dòng toạ độ đánh dấu hiện trong bong bóng chat; ảnh nằm trong bong bóng | Ẩn dòng toạ độ khi hiển thị (vẫn gửi cho AI); ảnh/file đưa ra ngoài bong bóng (v10.4) |
| Bấm thông báo không mở đúng task | Thông báo gắn id task, bấm là mở đoạn chat đó (v10.4) |
| Gemini API key kiểu mới (auth key, có `.` và `-`, dài hơn) bị báo "không giống API key" | Nhận 20-300 ký tự chữ/số/`-_.`; key đúng hay sai do bước thử gọi Google quyết định (v10.5) |
| Đọc ảnh đính kèm chậm | App tạo sẵn bản thu nhỏ (cạnh dài ≤1568px) cho ảnh lớn, dặn Claude đọc tất cả ảnh song song trong 1 lần (v10.5) |
| Code mode dùng Opus cả cho câu hỏi đơn giản | Tin nhắn là câu hỏi/tra cứu (không bảo làm, không kèm file) -> Sonnet; câu hỏi cần nhiều nguồn web -> giao Gemini research (v10.5) |
| Audit v10.5 (2 bản + Gemini phản biện): mọi việc đều đi qua quản lý; chờ đặt tên tới 30s; giao diện 30s/lần; % tiến độ đoán | v10.6: lễ tân phân loại bằng quy tắc (hỏi đáp / việc nhỏ / đầy đủ, không chắc -> đầy đủ); câu hỏi dùng Opus low; bỏ chờ đặt tên; giao diện 2,5 giây/lần; hiện "x/y việc xong" |
| Dọn nháp chạy nền xoá nhầm nháp lượt mới; tiêu chí/quyết định mất giữa các lượt | Kiểm tra lượt trước khi xoá; lượt mới ghi lại decisions.json + criteria.md từ lịch sử (v10.6) |
| Hủy task không dừng worker; task treo mãi; đọc stderr sau stdout có thể treo | Worker ghi pid, Hủy dừng cả cây tiến trình; giới hạn 60 phút không hoạt động / 4 giờ mỗi lượt; đọc stderr song song (v10.6) |
| Số worker song song chỉ nằm trong hướng dẫn | App giữ chỗ bằng file khoá data/slots (giới hạn cứng theo cấu hình máy) (v10.6) |
| Gemini tạo file không giới hạn quyền | Thêm --sandbox (v10.6) |
| Lệnh worker --bg lỗi in tiếng Việt (cp1252); đề bài ChatGPT-quản lý qua cmd.exe bị cắt | Lệnh con in UTF-8; đề bài ChatGPT ghi ra file .pm_prompt.md (v10.6) |
| Gỡ cài có thể xoá cả Desktop/Documents; gỡ cả Claude/Codex/Gemini người dùng cài sẵn | Không xoá thư mục chung của Windows; bộ cài ghi installed_by_maestro.txt, gỡ cài chỉ gỡ những gì Maestro cài (v10.6) |
| Learning tự động tốn 90s Haiku/task, có thể lọt dữ liệu riêng | Tắt (v10.6) |
| Save Template hiện ở mọi task | Chỉ gợi ý khi đã có từ 2 task cùng loại (so khớp từ khoá tên/yêu cầu), không với Code mode / task dùng template (v10.6) |
| Hướng dẫn cho Claude 8,2-9,1k ký tự | Rút gọn còn 6,7-8k; lệnh app chỉ ghi 1 lần (APP); luật số worker/thời gian/quyền do app ép (v10.6) |
| app.py 1 file 4.800 dòng khó đọc, khó cùng phát triển | v11.0: chia module core/providers/workers/features/web (theo tài liệu kiến trúc mới, bước 0–5); mã nguyên văn, chạy chung 1 không gian tên; build ghép lại 1 file. Đã chứng minh bản tách khớp 100% v10.6 (329/329 câu lệnh). Bộ test tự động src/tests, release.py chặn nếu test lỗi. Chưa làm bước 6 (gộp CSS) |
| Không biết vì sao Gemini không ra ảnh / GPT lỗi (nhật ký bị xoá cùng nháp) | v11.0: worker lưu lý do (lỗi gốc, "báo xong nhưng không tạo ra file ảnh", 12 dòng cuối nhật ký) vào lịch sử; xem ở Activity (Lý do) và Export log |
| Concept board: Claude vẽ từng phương án (12 ảnh) rồi ghép, 25 phút; research xem ảnh đối thủ tải ảnh gốc lần lượt (~6 phút) | v11.2: concept board/moodboard mặc định vẽ cả board trong 1 ảnh; research tối đa ~2 phút, xem ảnh: tải bản thu nhỏ (=w320) song song, tối đa 8 app x 5 ảnh, ghép 1 ảnh tổng hợp |

---

## Chờ duyệt — đã note (27/11): v12.3 làm K1 K2 K3 K5 K6; v12.4 làm A B G1 G2 G3 H1 H2 H3; v12.5 làm J1 (không làm J2, J3); bỏ H2 H3; CÒN CHỜ: K4
- A. Luật cuối lượt: chỉ nêu phần còn tồn tại khi có vấn đề thật ảnh hưởng kết quả / việc người dùng phải làm tiếp; không có thì bỏ hẳn mục đó, không viết "không có", không liệt kê việc chưa kiểm tra nhỏ nhặt.
- B. Bộ nhớ tự ghi: không ghi khuôn mẫu báo cáo ("Đã sửa", "Còn tồn tại", "đã thử/chưa thử"); lọc bỏ dòng đó nếu đang có.
- G1. Chỉ tự vẽ lại khi ảnh trượt tiêu chí BẮT BUỘC (sai nhân vật, sai nội dung, sai kích thước, có chữ khi yêu cầu không chữ...); lỗi thẩm mỹ -> đạt kèm ghi chú.
- G2. Tối đa 1 vòng tự vẽ lại (thay vì 2); bản vẽ lại vẫn trượt -> giữ bản tốt hơn, không vẽ tiếp.
- G3. Giám khảo nhanh hơn, mục tiêu 10-20 giây/lần: chấm bằng ảnh thu nhỏ, giới hạn số bước phiên chấm, chỉ đưa ảnh mẫu khi tiêu chí cần so mẫu.
- H1. Giám sát mặc định TẮT cho Balanced; chỉ bật cho Pro/Code hoặc khi người dùng bấm (tắt = Claude chỉ giao việc + xem 1 lần, như v1.7).
- H2. (bỏ ở v12.5) Đề bài gửi ChatGPT vẽ ảnh kiểu ngắn khi Giám sát tắt -> nay mọi việc dùng 1 mẫu đề bài chung, ngắn; không gắn tiêu chí khi Giám sát tắt vẫn giữ.
- H3. (bỏ ở v12.5) ChatGPT vẽ ảnh dùng model mặc định -> nay theo model của chế độ như mọi việc.
- J1 (v12.5). Giám khảo nhận ảnh mẫu. J2 (Sonnet + 1024px) không làm: người dùng chọn Opus 5.5 low. J3 ("không kiểm được" khi thiếu mẫu) không làm.
- K4 (chưa làm): gom phát hành 1-2 lần/ngày; phát triển Maestro trên bản thử riêng; chỉ lên bản mới khi không task nào chạy.
Bằng chứng (log 27/11): lượt 09:28 thêm 2 screenshot mất 10m27s — mỗi ảnh 3 lần vẽ (~2 phút) + 3 lần chấm (~1 phút), đều trượt vì lý do thẩm mỹ, cuối cùng dùng lại bản 1/bản 2. Lượt 17:15 ngày 26/11: 6/8 việc chấm trượt, chạy tới lần 3, ChatGPT +39% phiên.

## 4. Quyết định đã chốt (giữ nguyên trừ khi người dùng đổi)

- Claude làm việc quan trọng/cần tư duy và viết lách; việc khối lượng giao worker.
- Không cân tải. Phiên Claude: đã qua 20 lượt hoặc nghỉ hơn 1 ngày thì tin nhắn mới mở phiên mới kèm tóm tắt (v11.9, thay quyết định cũ "không tự mở phiên mới").
- Gemini ở Balanced chạy medium, lên high khi task khó hoặc làm lại.
- Giám khảo: Opus 5.5 mức low cho mọi chế độ, có ảnh mẫu (v12.5). Giám sát: Pro/Code tự bật (Balanced tắt mặc định từ v12.4); Code bỏ giám khảo khi test đã qua hết. Giám sát tắt = Claude chỉ giao việc (không tiêu chí, không giám khảo, không tự xem lại). Hỏi giữa chừng: question.md -> nút A/B; hỏi cuối câu chỉ là chữ, không báo "Cần bạn". Kiểu trả lời: 1 kiểu Tiêu chuẩn cho mọi người dùng (v14.4). Khi nào hỏi, cách báo cáo, khi nào commit/push: KHÔNG ghi trong mã chung (v14.0), theo Cài đặt/ghi nhớ của từng người và tin nhắn.
- "Chỉ dùng trong gói": cố định trong code (v12.5), không phải tuỳ chọn hay luật cho AI — app xoá biến môi trường API key (`PLAN_ONLY_ENV`) và dừng AI sắp hết gói (`usage_block`); không tự mua thêm credit. Ngoại lệ duy nhất: Gemini API key người dùng tự thêm.
- Chọn worker: Claude tự chọn (v12.5 bỏ app tự học chọn worker, bỏ dừng sớm khi kẹt/chậm, bỏ tự chuyển bên kia khi lỗi, bỏ lưu lý do lỗi); worker lỗi/hết lượt thì status báo lại, Claude quyết. App vẫn lo: model theo chế độ, số worker chạy cùng lúc, thời gian chờ, giờ mở lại vẽ ảnh của Gemini. Số ảnh (1 ảnh hay nhiều ảnh, có gộp lưới hay không) do yêu cầu của người dùng quyết định; bỏ luật "Turbo không gộp ảnh thành lưới" (v11.3).
- Bảng Mức dùng: "% đã dùng" kiểu Claude, không đếm số lượt.
- Đo mức dùng mỗi lượt (chạy nền) + tổng task.
- Learning: không có công tắc, tự gửi bài học, không gửi dữ liệu riêng; quy tắc chung chỉ áp dụng khi hợp >90% loại task.
- Code mode: Opus; tự tạo thư mục dự án (không chọn thư mục); thiếu phần mềm → nút cài, bấm là tự chạy.
- Mức ưu tiên tiến trình: Bình thường, trừ máy ≤8 GB RAM.
- Không phát hành/push lên `main` khi Hoàng chưa duyệt.
- Bỏ chữ ký số cho bản cập nhật; giữ link điện thoại như hiện tại (không thắt chặt).
- Câu hỏi ngắn/đơn giản: Opus low (hỏi tại sao/nguyên nhân/so sánh: giữ mức của chế độ, v14.0). Luật mới cho Claude phải qua `src/eval_rules.py` (static + live) trước khi phát hành (v14.0). Tin gửi thêm lúc đang chạy: Claude nhận ngay, làm cùng (bỏ nút Gửi gấp, v14.0). Learning tự động: tắt. Không giới hạn file tải lên, Export log không lọc.
- Kiến trúc mới (tách module, SQLite...) làm riêng SAU khi v10.6 ổn định.
- Benchmark: `src/bench.py` (logs: đo từ lịch sử, không tốn hạn mức; run: bộ việc mẫu, tốn hạn mức) chỉ chạy trên máy phát triển.
- Dùng trên điện thoại: icon điện thoại ở đầu Cài đặt, 1 dòng hướng dẫn; QR không đổi cho tới khi bấm Đổi mã; icon thông báo cũng ở đầu Cài đặt.
- Bộ nhớ người dùng (v11.0): Maestro tự ghi cách làm việc + lịch sử sau MỖI lượt xong (nền, haiku, không làm chậm task), dùng cho mọi task sau; lưu `_AI-Orchestrator/memory_auto.md` trên máy; xem/sửa/xoá trong Cài đặt > Memory. Chỉ chạy khi có Claude trả phí.
- Research mặc định tối đa ~2 phút (trừ khi yêu cầu nghiên cứu sâu); xem ảnh bằng bản thu nhỏ, không tải ảnh gốc (v11.2).

---

## 5. Đo thử Code Mode (2026-11-26)

Bài: sửa 3 lỗi giỏ hàng + mã FREESHIP + xuất CSV + tự viết test; chấm bằng 8 test ẩn. Máy thử chỉ có Claude (không có ChatGPT/Gemini).

| Lần chạy | Thời gian | Test ẩn |
|---|---|---|
| Claude Code chạy thẳng | 47s | 8/8 |
| Code Mode bản cũ (giám khảo sau khi test qua) | 80s | 8/8 |
| Code Mode v10.1, bật Giám sát | 51s | 8/8 |
| Code Mode v10.1, tắt Giám sát | 50s | 8/8 |

Mới chạy 1 lần, 1 bài nhỏ — chưa đủ để kết luận chung.

---

## 6. Chưa kiểm chứng / còn treo

**Đã kiểm chứng trên máy thật (Windows, 2026-11-26)**
- Code mode chạy được với đường dẫn có dấu tiếng Việt và dấu `\` (v10.2; v10.1 lỗi `bad escape \U`).
- Cài/cập nhật nhận đủ Node, Claude, ChatGPT, Gemini ngay lần chạy đầu.
- Đo mức dùng Claude và ChatGPT (Codex) hoạt động (số 5 giờ của Codex đôi khi bị đánh dấu cũ — `stale`).

**Chưa kiểm chứng trên máy thật**
- `Maestro_m_setup.bat`, `Maestro_m_uninstall.bat`: chưa chạy trên Windows thật.
- Hỏi trước khi cập nhật: mới kiểm tra qua code, chưa thử với bản cập nhật thật.
- Địa chỉ đo hạn mức Claude là địa chỉ nội bộ, có thể đổi.
- Font Geist hiển thị trên Windows; hành vi đăng nhập Claude trên Windows.
- Code mode khi có worker ChatGPT/Gemini thật.

**Chờ người dùng quyết**
- Link Google Form/Sheet cho Learning (`src/learn_form.json` đang trống).
- Thu thêm dữ liệu người dùng và nút 👍/👎.
- Model cho Turbo (Gemini Flash / Sonnet).
- Giới hạn thời gian nghiên cứu.
- Đóng gói 1 file .exe: cần chứng chỉ ký số để Windows không cảnh báo (chưa quyết).
