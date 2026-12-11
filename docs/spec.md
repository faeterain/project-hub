# Thiết kế: skill `project-hub`

## Vì sao cần

Mỗi phiên sinh ra nhiều tài liệu và link. Khi hỏi tiếp, danh sách trôi lên trên, phải cuộn tìm và hay sót.
Một project lại trải trên nhiều phiên. Cần một trang web trên máy, mở là thấy hết, chia theo **project**
(ví dụ C-CodeX), không chia theo workspace.

## Gõ `/project-hub` thì làm gì

1. **Xác định project của phiên này.**
   - Phiên đã gán rồi: dùng luôn.
   - Phiên đang làm dở: Claude đọc hội thoại, đoán project, hỏi một câu để bạn xác nhận.
   - Phiên mới tinh: hiện danh sách project, project làm gần nhất ở trên, bạn chọn hoặc gõ tên mới.
2. **Quét log** của mọi phiên Claude Code, Codex và agy, hoặc chỉ trong khoảng thời gian bạn chọn.
3. **Mở web** ở `http://127.0.0.1:<port>`. Đang chạy rồi thì dùng lại.

## Trên web

Bản mẫu bấm được, bố cục đã chốt: `mockup/mockup.html` (dữ liệu thật từ log).

Thứ tự trên màn hình, quan trọng nhất ở trên:

1. **Cột trái:** các project, làm gần nhất ở trên, kèm số phiên.
2. **Một hàng lọc:** thời gian (menu, ô từ ngày đến ngày chỉ hiện khi chọn khoảng ngày), công cụ (menu),
   ô "Hiện sub-agent". Nút "Đưa thay đổi vào cây history" chỉ hiện khi có thay đổi.
3. **Làm tiếp từ đây:** phiên mới nhất của project, câu cuối bạn hỏi, nút chép lệnh mở lại phiên.
   Không liệt kê file ở đây vì cột phải đã có.
4. **Tổng quan:** bảng phiên bên trái. Cột phải là **Đã ghim**, tài liệu mới nhất, lịch hoạt động 12 tuần.
5. **Bấm vào một phiên** thì mở ra ba tầng: câu cuối bạn hỏi, danh sách tài liệu (5 file, còn lại bấm xem thêm),
   hàng nút (chép lệnh mở lại, đổi tên, chuyển nhóm).
6. **Tab Tài liệu:** đã ghim, mới nhất, phần "Cũ" thu gọn. **Tab Link:** mọi link, kèm phiên đã dùng.

**Ghim tài liệu:** mọi tài liệu có nút ghim. Ghim theo từng project, không bị bộ lọc thời gian hay công cụ ẩn đi,
lưu trong `data.json` nên không mất khi tải lại.

Giao diện: nền tối, một màu cho mỗi project, không hiệu ứng trang trí.

## Ba công cụ và sub-agent

| Công cụ | Đọc từ | Gắn badge sub-agent khi | Lệnh mở lại |
|---|---|---|---|
| Claude Code | `~/.claude/projects/` | log nằm trong thư mục `subagents/` | `claude --resume <id>` |
| Codex | `~/.codex/state_5.sqlite` | được phiên khác tạo ra, hoặc chạy bằng `codex exec` | `codex resume <id>` |
| agy | `~/.gemini/antigravity*/conversation_summaries.db` | có phiên cha, hoặc câu đầu là đề bài giao việc | `agy --conversation <id>` |

Dòng sub-agent thu gọn dưới phiên cha, bấm mới mở. Sub-agent không biết phiên cha (log không ghi) thì gom thành
một dòng cho mỗi ngày. Bản mẫu chưa vẽ phần này.

Web lọc được theo công cụ và ẩn hiện sub-agent. Codex và agy ở bản đầu chỉ có danh sách phiên, chưa liệt kê file.

## Đổi tên, gom nhóm, đưa vào cây history

Đổi trên web trước, rồi bấm "Đưa vào cây history".

| Việc | Ghi vào đâu | Điều kiện |
|---|---|---|
| Đổi tên phiên | Thêm một dòng `custom-title` vào log phiên, đúng cách extension đang làm | Ghi được ngay |
| Gom nhóm | Khoá `sessionGroups:<workspace>` trong `state.vscdb` của Antigravity IDE | Phải thoát hẳn IDE, nếu không IDE ghi đè lại. Sao lưu trước khi ghi |

Chỉ phiên Claude mới có trong cây này. Phiên Codex và agy chỉ đổi trên web.

Chưa thử ghi thật vào hai chỗ trên. Bước đầu khi viết skill là thử trên một bản sao.

## Gom nhóm lại bằng agent

Tuỳ chọn, chỉ chạy khi bạn bấm. Chọn khoảng thời gian (để trống là tất cả), rồi chọn cách đọc:

| Cách đọc | Token cho toàn bộ phiên cũ (ước tính) | Khi nào dùng |
|---|---|---|
| Tóm tắt từng phiên (mặc định): tên, vài câu bạn hỏi, file đã sửa. Phiên chưa rõ mới đọc kỹ | khoảng 18 nghìn | Hầu hết mọi lúc |
| Toàn bộ nội dung chat | khoảng 9 triệu | Khi bản tóm tắt chia sai nhiều |

- Chạy từ lệnh `/project-hub gom` trong Claude Code.
- Agent đề xuất project cho từng phiên, bạn xem rồi đồng ý mới ghi.
- Phiên bạn đã tự chọn project thì agent không đổi.

## Quy tắc

**Phiên thuộc project nào**, theo thứ tự:

1. Bạn đã chọn trên web.
2. Nhóm bạn đã tạo sẵn trong cây history của Claude Code.
3. Đoán theo thư mục của file đã sửa. Ban đầu có sẵn: C-CodeX (`ccodex/`, `~/Work/CCodex`), ZP TH EDI (`zp/`),
   Presale (`my-presale/`), Web (`web/`), Personal (`personal/`).
4. Không đoán được: vào "Chưa phân loại", bạn chuyển bằng tay trên web.

Một phiên có thể đụng nhiều project: file nằm trong thư mục của project nào thì thuộc project đó,
file nằm ngoài thì theo project của phiên.

**File cũ:**

- Cùng thư mục, cùng tên, khác đuôi phiên bản (`_v2`, `_v3`) hoặc đuôi ngày: bản thấp hơn xếp vào "Cũ".
  File không có đuôi tính là v1. Nếu bản số thấp lại được sửa sau bản số cao thì giữ cả hai, không tự đoán.
- File đã bị xoá: xếp vào "Cũ", ghi "đã xoá".
- Bạn bấm nút thì lựa chọn của bạn thắng quy tắc.

**Ẩn mặc định:** file nháp, file ghi nhớ, `.agents/`, thư mục tạm. Có ô "Hiện cả file nháp".

## An toàn

- Web chỉ nghe trên `127.0.0.1`, không gửi gì ra ngoài.
- Chỉ mở được file có trong danh sách.
- Link có token hoặc chữ ký trong địa chỉ thì che phần đó.

## Không làm ở bản đầu

- Không xem lại toàn văn hội thoại, không tính chi phí ra tiền.
- Không tự chạy khi mở phiên, chỉ chạy khi bạn gọi.
- Không tự gọi model. Việc agent đọc lại phiên chỉ chạy khi bạn yêu cầu.

## Cách đã cân nhắc

| Cách | Được | Mất | Chọn |
|---|---|---|---|
| Script đọc log lúc gọi, web local | Có luôn dữ liệu cũ, không tốn token | Không cập nhật tức thì, phải tải lại | ✅ |
| Hook ghi lại ngay khi Claude sửa file | Tức thì | Mất dữ liệu cũ, phải sửa cấu hình | |
| Dùng repo có sẵn (omnilogue, codex-history-viewer) | Đỡ viết | Không có danh sách tài liệu, không đánh dấu cũ | |

## Phần kỹ thuật

- Nằm ở `~/.claude/skills/project-hub/`: `SKILL.md`, `hub.py` (chỉ dùng thư viện chuẩn Python), `page.html`, test.
- Chỉ lưu lựa chọn của bạn vào `~/.claude/project-hub/data.json`. Còn lại tính lại từ log mỗi lần.
- Phiên hiện tại lấy từ biến `CLAUDE_CODE_SESSION_ID`, tên phiên lấy từ log.
- Quy trình làm: agy viết bản đầu kèm test, Codex review, Claude kiểm cuối.
