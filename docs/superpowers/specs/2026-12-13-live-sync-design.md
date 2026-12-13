# Project Hub: tự đồng bộ, xem toàn màn hình, thư mục trong sidebar

Ngày 13/12/2026. Trạng thái: chờ user duyệt (đã cập nhật theo phương án D). Nhánh làm việc: `viewer`.

## 1. Mục đích

User dùng Project Hub để quay lại đúng session, đúng tài liệu. Hiện phải bấm refresh mỗi khi agent ghi thêm, và khung xem tài liệu chưa đủ chỗ để đọc lâu. Điều user nhấn mạnh nhất: hub không được phải đọc lại toàn bộ log (log đang phình dần, có file 324 MB) và không được nạp toàn bộ dữ liệu một lần, nên cần theo dõi để chỉ cập nhật đúng phiên đổi. User đề xuất SQLite; sau khi đo và hỏi ý kiến Codex và agy (mục 3), chốt phương án D: chưa dùng SQLite, có ngưỡng để chuyển sau. Sáu yêu cầu:

1. Giải thích cơ chế đọc và lưu hiện tại, và trả lời "SQLite có nhanh hơn không".
2. Tự sync với session của các agent, 5 giây một lần, không cần refresh.
3. Khung xem có nút toàn màn hình. Rê chuột lên mép trên thì hiện nút X, nhấn Esc cũng thoát.
4. Rê chuột sang mép trái của khung xem thì hiện danh sách file của project, chia theo session.
5. Sidebar có thư mục (group): kéo project vào, thu gọn được, nhớ trạng thái thu gọn bằng localStorage.
6. Không đọc lại cả log khi nó thêm dòng, không tải toàn bộ dữ liệu một lần (đọc tiếp từ vị trí đã đọc, API chia tóm tắt và chi tiết).

## 2. Mục tiêu, ngoài phạm vi, điều không được xảy ra

**Mục tiêu**

- Dữ liệu mới của agent hiện trên trang trong khoảng 5 đến 7 giây, không cần thao tác.
- Đang đọc thì không bị gián đoạn.
- Log thêm dòng thì chỉ đọc phần mới, không parse lại từ đầu. Log 324 MB đang ghi không còn tốn 1,6 giây mỗi lần đổi.
- Trang tải tóm tắt (khoảng 101 KB cho 296 phiên) thay vì toàn bộ (738 KB), danh sách file và link tải khi mở phiên.

**Ngoài phạm vi (bản này)**

- Hook hoặc notify của agent (lý do ở mục 4).
- SSE, file watcher (FSEvents, `watchdog`).
- Chuyển `data.json` hoặc cache sang SQLite (chỉ khi vượt ngưỡng ở mục 3).
- Liệt kê session của profile agy `acc2`, `acc3` (mục 9).

**Điều không được xảy ra**

- Sync làm đóng khung xem, mất phiên đang mở rộng, nhảy vị trí cuộn hay nhảy dòng dưới con trỏ, hoặc tự thay tài liệu đang đọc.
- Hub làm chậm hay đổi hành vi của agent (vì thế không cài hook).
- Hub ghi vào cấu hình của Claude, Codex hay agy.

## 3. Cơ chế đọc và lưu hiện tại (đã đo 13/12)

| Phần | Cách làm hiện tại | Số đo |
|---|---|---|
| Log Claude | `scan.py` parse JSONL, cache trong `cache.json` theo từng file (mtime, size). File đổi thì parse lại cả file | khoảng 5 ms mỗi MB, file 324 MB mất 1,6 giây |
| Codex | Đọc `~/.codex/state_5.sqlite` | 0,02 giây |
| agy | Đọc `conversation_summaries.db` của cả `antigravity` và `antigravity-cli` | gần 0 |
| Dữ liệu người dùng | `data.json` (12 KB), ghi nguyên tử (file tạm rồi `os.replace`) dưới lock | không đáng kể |
| Trang | Mỗi lần `load()` gọi `/api/data`, server chạy `build_data` | 0,15 giây, 756 KB cho 296 phiên |

**Quyết định về SQLite (13/12): phương án D, chưa dùng SQLite.**

User muốn SQLite để theo dõi, lưu trữ và phân trang, nhằm không đọc lại log khi nó phình to. Ban đầu tôi trả lời "không nhanh hơn" dựa trên quy mô hôm nay, chưa tính tăng trưởng. Sau đó hỏi Codex và agy độc lập (mỗi bên đọc cùng bộ số đo và code). Cả hai đều chọn D, và tôi đã kiểm lại các điểm chính trên máy.

| Phương án | Nội dung | Kết quả |
|---|---|---|
| A | SQLite làm chỉ mục chính, đọc tiếp từ vị trí đã đọc | Làm được mục tiêu, nhưng nhiều máy móc hơn (schema, giao dịch, DB lệch với log, đồng bộ với `data.json`) |
| B | SQLite nhưng vẫn parse lại cả file | Không giải quyết điều user lo nhất (log 300 MB) |
| C | Cache JSON và đọc tiếp từ vị trí đã đọc | Gọn, nhưng vẫn nạp toàn bộ khi mở trang |
| **D (chọn)** | C cộng API chia tóm tắt và chi tiết, cache theo phiên trong bộ nhớ, phân trang, bộ lưu trữ nằm sau một giao diện nhỏ | Đạt cả ba mục tiêu của user mà không cần database |

Lý do: đọc tiếp từ vị trí đã đọc chỉ cần một file trạng thái nhỏ cho mỗi log (inode, size, vị trí, số cộng dồn), không cần SQLite. Phân trang và chỉ tải phần đổi làm được bằng API và cache theo phiên. SQLite chỉ thêm tìm kiếm FTS5 trên nội dung và phân trang trên đĩa khi lên hàng nghìn phiên.

**Ngưỡng để chuyển sang SQLite** (đo lại trên dữ liệu gấp 10 lần hiện tại): khởi động nóng trên 1 giây, RAM hub trên 100 MB, tìm kiếm có phân trang p95 trên 200 ms, hoặc cần tìm trong nội dung lượt chat. Ước tính từ tốc độ hiện tại (296 phiên trong khoảng 55 ngày, gần 5 phiên mỗi ngày): chạm quy mô gấp 10 lần sau khoảng 1,5 năm. Vì vậy lớp lưu trữ phải nằm sau một giao diện nhỏ, để thay bằng SQLite sau này chỉ sửa một chỗ.

Số đo hôm nay: dữ liệu giữ trong bộ nhớ khoảng 2 MB, danh sách file (`files`) chiếm 568 KB trên 738 KB (77%), phần tóm tắt cả 296 phiên chỉ khoảng 101 KB.

## 4. Các phương án sync (đã cân nhắc)

| | Cách làm | Được | Mất |
|---|---|---|---|
| A. Agent tự báo (hook, notify) | Hub nhận lệnh gọi từ agent | Tức thì nếu hoạt động | Claude cần sửa `settings.json`. Codex: khóa `notify` chỉ có một và đã bị Computer Use chiếm. agy: `hooks.json` chạy đồng bộ, mặc định timeout 30 giây ngay trên đường chạy của agent, và hub tắt thì làm chậm agent. Cú pháp của Codex chưa kiểm được trên máy này |
| B. File watcher (FSEvents) | Hub nghe thay đổi file | Gần tức thì | Phải cài `watchdog`. Phiên đang chạy ghi liên tục nên vẫn phải gom (debounce) vài giây. SQLite báo qua `-wal`. Khởi động vẫn phải quét đủ một lần |
| C. Thread kiểm tra trong server (chọn) | Thread nền `stat` các nguồn mỗi 2 giây, đổi thì tăng `version`. Trang hỏi `/api/version` mỗi 5 giây | Không thêm thư viện, không đụng cấu hình agent, độ trễ khoảng 7 giây trở xuống | Không tức thì. Sau này có thể thay bộ kích hoạt bằng FSEvents mà không đổi phần còn lại |

**Chọn C.** Cả Codex và agy (đã hỏi hai agent, 13/12) đều khuyên poll file thay vì hook. Hai agent cũng báo hai điều quan trọng cho thiết kế:

- SQLite của Codex và agy đều ở chế độ WAL. Mtime của file `.db` đứng yên hàng phút trong khi `-wal` đã đổi (đã kiểm lại trên máy). Phải `stat` cả `-wal`.
- Bảng tóm tắt của agy có thể trễ so với `transcript.jsonl` trong lúc chạy. Bản đầu chấp nhận độ trễ này.

![Kiến trúc sync](diagrams/hub-sync.png)

[Bản tương tác (HTML)](diagrams/hub-sync.html)

## 5. Thiết kế sync

**Server**

- Thread nền chạy mỗi 2 giây. Tính chữ ký gồm `(mtime_ns, size)` của:
  - mọi `~/.claude/projects/*/*.jsonl`, và thư mục con mới
  - `state_5.sqlite`, `state_5.sqlite-wal`, `thread_history_1.sqlite-wal` của Codex
  - `conversation_summaries.db` và `-wal` của `~/.gemini/antigravity` và `~/.gemini/antigravity-cli`
  - `data.json`, `path_map.json`, `open_with.json`
- Chữ ký đổi thì gọi lại `build_data` một lần trong thread (tận dụng cache theo file đã có), lưu kết quả và tăng `version`. Không viết lại bộ quét, không thêm incremental.
- **Dựng theo từng phiên (loại trừ):** thread giữ bảng chữ ký theo từng file, so với lần trước để biết file nào đổi, tức phiên nào đổi. Chỉ những phiên đó được parse lại và dựng lại (gán project, che khóa bí mật, đổi đường dẫn theo `path_map`). Kết quả của các phiên còn lại giữ nguyên từ lần trước, ghép lại thành bản dữ liệu mới. Danh sách tài liệu không cần tính riêng vì nó suy ra từ file của các phiên, và trang vẫn tự tính lại từ dữ liệu.
  - `data.json`, `path_map.json` hoặc `open_with.json` đổi thì dựng lại tất cả, vì chúng ảnh hưởng mọi phiên.
  - Phiên mới xuất hiện hoặc bị xóa được xử lý như phiên đổi.
  - Đo: trong 0,15 giây dựng, phần gán project cho từng file (`rules.folder_project`, gọi 2.806 lần) chiếm phần lớn, còn quét log chỉ khoảng 0,07 giây. Nên bỏ qua các phiên không đổi tiết kiệm được phần lớn.
  - Không đổi API: `/api/data` vẫn trả đủ. Trên localhost 736 KB gần như không tốn, nên không làm bản chỉ gửi phần thay đổi (delta) trong bản này.
- **Giới hạn tải:** hai lần dựng cách nhau ít nhất `max(5 giây, 3 × thời gian dựng lần trước)`. Phiên đang ghi liên tục làm chữ ký đổi ở mọi vòng, nên không có giới hạn này thì hub sẽ dựng lại không ngừng (đo: một lần dựng khoảng 0,15 giây, nhưng một log 324 MB mất 1,6 giây). Với giới hạn, hub dùng tối đa khoảng 25% một nhân CPU trong lúc agent đang ghi, và gần 0 khi rảnh.
- `GET /api/version` trả `{"version": N}` (cần token như các API khác). `GET /api/data` trả bản đã dựng, kèm `version`. Các POST (ghim, đổi tên, thư mục) tăng `version` ngay.
- Thread dùng `try/except` quanh mỗi vòng, lỗi thì ghi cảnh báo và tiếp tục. Thread dừng khi server dừng.

**Đọc log tăng dần (không đọc lại cả file)**

- Mỗi log Claude có một bản ghi trạng thái trong `~/.claude/project-hub/offsets.json` (hoặc mỗi phiên một file nhỏ, người làm chọn): `inode`, `size`, vị trí byte đã đọc, và các số cộng dồn cần để đọc tiếp. Lần sau chỉ đọc từ vị trí đó.
- **Chỉ tiến vị trí đến cuối dòng đầy đủ** (kết thúc bằng xuống dòng). Dòng cuối ghi dở thì bỏ lại, đọc ở lần sau (giống `scan.py` đang làm).
- **Đọc lại từ đầu** khi: `inode` đổi, `size` nhỏ hơn vị trí đã đọc, hoặc `CACHE_VERSION` đổi. Trường hợp cắt rồi ghi lại cùng inode và dài hơn: lưu thêm băm của vài KB đầu để phát hiện.
- **Số cộng dồn phải lưu đủ để tiếp tục**: các id đã tính token (chống cộng trùng), mốc thời gian (có thể đến lệch thứ tự, nên không chỉ giữ mốc cuối), số câu hỏi và vài câu đầu cuối, tiêu đề và model và cwd, thứ tự các URL, thời gian mới nhất của mỗi file. Bản kết quả hiện tại không đủ để tiếp tục, phải mở rộng.
- **Bỏ qua dòng không cần trước khi `json.loads`**: dòng bắt đầu bằng `{"type":"api-request` (gồm `api-request-blob`) là 188 MB trong log 324 MB và không dùng cho dữ liệu nào của hub. Đo: giải mã JSON của file đó giảm từ 1,23 xuống 0,33 giây. Có thể làm riêng, ngay cả khi chưa làm đọc tăng dần.
- **Tài liệu tìm được trong lệnh Bash** (`found.py`) phụ thuộc trạng thái hệ thống file lúc tính (file có tồn tại không, mtime so với thời gian phiên). Phải lưu các đường dẫn ứng viên chưa được nhận và kiểm lại khi phiên đổi hoặc theo chu kỳ, không cần đọc lại log.
- **Quy tắc và dữ liệu người dùng đổi** (`data.json`, `path_map.json`, `open_with.json`, nhóm của IDE) thì dựng lại project và trạng thái "cũ" của mọi phiên từ kết quả đã lưu, không đọc lại log. `mark_old` so sánh giữa các phiên, nên không dựng được riêng từng phiên.
- **Ghi nguyên tử**: trạng thái và kết quả của một file được ghi cùng nhau (tệp tạm rồi `os.replace`). Không bao giờ tiến vị trí riêng. Crash giữa chừng thì đọc lại từ lần chốt trước. Log luôn là nguồn đúng: trạng thái lệch thì bỏ và dựng lại.
- **Lỗi đã có cần sửa trước**: `scan.py` và `build.py` mở SQLite của Codex, agy và IDE bằng `immutable=1`, nên bỏ qua file `-wal` và dữ liệu cũ đến khi SQLite checkpoint (đo: lệch khoảng 86 phút trên DB của Codex). Đã sửa ngày 13/12 bằng `scan.open_ro` (mở `mode=ro`, có test).

**API tóm tắt và chi tiết**

- `GET /api/sessions?project=&limit=&cursor=`: tóm tắt nhẹ (id, tool, title, project, start, end, tokens, turns, last, số file, số link), phân trang bằng con trỏ.
- `GET /api/session/<id>`: danh sách file và link của một phiên, phân trang. Tải khi bạn mở phiên hoặc xem tab Tài liệu và Link.
- `GET /api/version`: số version. Dữ liệu từng phiên có version riêng, để trang biết phiên nào đổi.
- `/api/data` cũ giữ nguyên trong lúc chuyển, bỏ sau khi trang dùng API mới.
- Bản dữ liệu cuối (`last_data`) phải bị vô hiệu khi `POST` đổi `data.json`, không để trang đọc bản cũ.
- Bộ lưu trữ (offset, kết quả theo phiên) nằm sau một giao diện nhỏ (đọc, ghi, danh sách theo project, danh sách thay đổi từ version N), để thay bằng SQLite khi vượt ngưỡng ở mục 3.

**Trang (phương án A, kèm toast khi đang đọc)**

- Mỗi 5 giây gọi `/api/version`. Tạm dừng khi tab ẩn (`document.hidden`), gọi ngay khi tab hiện lại.
- Version đổi thì tải `/api/data`. Cách áp dụng tùy bạn đang làm gì:
  - **Đang rảnh** (không mở khung xem, không có phiên nào đang mở rộng, con trỏ không ở trên danh sách): cập nhật im lặng, số liệu và thứ tự đổi tại chỗ.
  - **Đang đọc** (khung xem đang mở, hoặc có phiên đang mở rộng, hoặc con trỏ ở trên danh sách): không vẽ lại gì. Hiện một toast ở góc dưới: "Có cập nhật mới" kèm nút "Cập nhật". Bấm nút thì áp dụng ngay. Rời trạng thái đang đọc mà chưa bấm thì tự áp dụng.
- **Tài liệu đang xem đổi trên đĩa** (agent ghi lại file bạn đang đọc): toast riêng "Tài liệu đã đổi" kèm nút "Tải lại". Bấm thì vẽ lại bản xem, giữ vị trí cuộn nếu được. Không tự tải lại.
  - Server có thêm `GET /api/file-stamp?path=...` trả `mtime_ns` và `size` của một file, dùng đúng quy tắc cho phép của `/api/view` (chỉ file mà hub đang liệt kê). Trang gọi nó mỗi 5 giây, chỉ khi khung xem đang mở, cùng lúc với `/api/version`.
- Toast: một cái duy nhất tại một thời điểm (thay thế khi có cái mới), `role="status"` để đọc được bằng trình đọc màn hình, không tự biến mất khi còn thay đổi chưa áp dụng, có nút đóng.
- Giữ nguyên qua mỗi lần vẽ lại: project đang chọn, tab, phiên đang mở rộng, vị trí cuộn, khung xem đang mở, nội dung ô tìm kiếm.
- Lỗi mạng khi hỏi version: im lặng, thử lại lần sau, không hiện hộp thoại.

## 6. Khung xem toàn màn hình

- Nút toàn màn hình trên thanh đầu khung xem, dùng Fullscreen API trên phần tử khung xem.
- Khi toàn màn hình: thanh đầu ẩn. Rê chuột vào dải 48 px trên cùng thì hiện thanh có nút X. Nhấn Esc thoát toàn màn hình (hành vi gốc của trình duyệt), lần Esc tiếp theo mới đóng khung xem.
- Slide PowerPoint và PDF co theo kích thước mới, không tải lại tài liệu.

## 7. Panel file bên trái khung xem

- Rê chuột vào dải 16 px sát mép trái của khung xem thì panel trượt ra (rộng khoảng 320 px, đè lên tài liệu). Rời panel thì thu lại sau khoảng 300 ms.
- Nội dung: file của project hiện tại, chia theo session (tiêu đề session, giờ, số file), mỗi session thu gọn được. Session có tài liệu đang xem được mở sẵn và tô đậm file đó.
- Bấm một file thì đổi tài liệu trong khung xem, không đóng khung.
- Dữ liệu lấy từ danh sách session mà trang đã có (`DATA[].files`), không cần API mới.
- Hoạt động cả khi khung xem chưa toàn màn hình. Trên màn nhỏ (dưới 760 px) panel mở bằng nút, không dùng rê chuột.

## 8. Thư mục trong sidebar

- Dữ liệu: `data.json` thêm khóa `folders`: danh sách `{id, name, projects: [tên project]}`. Project không thuộc thư mục nào nằm ở cấp trên cùng như hiện nay.
- Thao tác:
  - Tạo, đổi tên, xóa thư mục. Xóa thư mục chỉ gỡ nhóm, không xóa project.
  - Kéo project (HTML5 drag and drop) vào thư mục hoặc kéo ra ngoài. Có thêm lựa chọn "Chuyển vào thư mục" trong menu của project để dùng được bằng bàn phím và trên màn cảm ứng.
  - Bấm tiêu đề để thu gọn hoặc mở. Thu gọn lưu trong `localStorage` khóa `hub.folders.collapsed` (danh sách id), nên mở lại trang vẫn thu gọn như cũ.
- API mới: `POST /api/folder` (tạo, đổi tên, xóa) và mở rộng `POST /api/move` hoặc thêm `POST /api/folder-assign` để gán project. Chi tiết do người làm quyết. Mọi thay đổi tăng `version`.
- Tên: gọi là "Thư mục", vì nút "+ Nhóm mới" hiện đang tạo project. Giữ nút đó, thêm nút "+ Thư mục".
- Trên màn nhỏ (sidebar nằm ngang): thư mục hiện như một chip bấm để mở danh sách, không cần kéo thả.
- Số trên tiêu đề thư mục là tổng số phiên của các project bên trong. Thư mục chứa project đang chọn thì tự mở, dù đang thu gọn (không ghi đè trạng thái đã lưu).

## 9. Điều cần biết và để sau

- **Profile agy `acc2`, `acc3`** có thư mục riêng `~/.agy-profiles/<tên>/home/.gemini/...`. Hub chỉ đọc `~/.gemini`, nên session chạy qua hai profile này không hiện. Chưa xử lý, nên hỏi user có muốn thêm không.
- **`thread_history_1.sqlite` của Codex** (172 MB) chứa lượt và nội dung chi tiết. Bản này chỉ `stat` `-wal` của nó để phát hiện thay đổi, chưa đọc.
- **Tìm kiếm trong nội dung lượt chat**: hub không lưu nội dung câu hỏi (chỉ vài câu đầu và cuối), nên tìm kiếm nội dung cần SQLite FTS5 và phải quyết định lưu gì. Đây là một trong các lý do chuyển sang SQLite (mục 3).
- **Bản đầu chưa đọc `Read`**: `scan.py` chỉ lấy file từ lệnh Write và Edit, chưa lấy file chỉ được đọc. Không đổi trong bản này.
- **Độ trễ agy**: bảng tóm tắt có thể trễ so với `transcript.jsonl`. Cách bù là `stat` thêm các `transcript.jsonl` đang hoạt động.
- Tối ưu sau: SSE thay polling, FSEvents thay `stat`, hook cho Claude Code nếu cần tức thì.

## 10. Kiểm tra khi làm xong

- Đo tải thật: CPU và RAM của hub khi rảnh, và khi một agent đang ghi liên tục. Mốc đã đo trước khi làm: một lượt `stat` toàn bộ khoảng 0,4 ms, dữ liệu giữ trong bộ nhớ khoảng 2 MB, đỉnh khi dựng khoảng 10 MB.

- Test Python: thread phát hiện file đổi và tăng `version`, chữ ký gồm cả `-wal`, `/api/version` cần token, API thư mục.
- Test đọc tăng dần: kết quả đọc tăng dần giống hệt đọc lại cả file (so sánh trên log thật và log giả), dòng cuối ghi dở, file bị cắt hoặc thay, mốc thời gian đến lệch thứ tự, đổi `CACHE_VERSION`, crash giữa lúc ghi. Test dựng từng phần giống hệt dựng toàn bộ.
- Đo: thời gian khi log 324 MB thêm một dòng (mục tiêu dưới 50 ms), kích thước phản hồi `/api/sessions`, và RAM của hub.
- Test giao diện (`tests/ui_check.py` mở rộng): sync không đóng khung xem, toast hiện khi đang đọc và nút bấm áp dụng được, toast "Tài liệu đã đổi" khi ghi lại file đang xem, giữ phiên mở rộng, không đổi thứ tự khi con trỏ ở trên danh sách, toàn màn hình thoát bằng Esc và nút X, panel trái, kéo thả vào thư mục, thu gọn còn nguyên sau khi tải lại.
- Rà UI/UX trước khi báo xong (khung xem toàn màn hình, panel trái, sidebar thư mục): tương phản, mục tiêu bấm đủ lớn, dùng được bằng bàn phím, màn nhỏ.
- Đo lại: `/api/data` nóng, độ trễ từ lúc agent ghi đến lúc trang đổi.

## 11. Các lựa chọn do người soạn tự quyết (user có thể sửa)

- Thread server 2 giây, trang hỏi 5 giây.
- Khi đang đọc thì hiện toast thay vì cập nhật im lặng (theo yêu cầu 13/12). Hiểu "phiên bản mới" là cả dữ liệu mới của hub lẫn tài liệu đang xem bị ghi lại.
- Dùng Fullscreen API, dải rê 48 px trên và 16 px bên trái.
- Dùng tên "Thư mục", lưu `folders` trong `data.json`, thu gọn trong localStorage.
- Bản đầu không xử lý profile `acc2`, `acc3` và không đọc `thread_history_1.sqlite`.
- Chọn D thay vì SQLite theo bằng chứng đo và ý kiến độc lập của Codex và agy (mục 3). User đã chọn D ngày 13/12. Ngưỡng chuyển SQLite và việc đặt bộ lưu trữ sau một giao diện nhỏ là lựa chọn của người soạn.
- Tên file trạng thái đọc tăng dần (`offsets.json` hay mỗi phiên một file) để người làm chọn. Codex và agy đều khuyên tránh ghi lại một cache nguyên khối ngày càng lớn.
