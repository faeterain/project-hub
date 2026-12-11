# Xem PowerPoint ngay trên web: thiết kế

## Mục đích

Bấm vào file `.pptx` trong project-hub thì xem được ngay, đúng màu, nhẹ, không cần sửa. Hiện giờ file được vẽ bằng Quick Look của macOS, mất độ trong suốt (sai màu nền) và rơi một phần nội dung.

Không làm: sửa file, hiệu ứng và chuyển trang, tìm chữ, cột ảnh thu nhỏ. Word và Excel giữ nguyên Quick Look. Theme markdown và toàn màn hình là đề xuất riêng.

## Phương án đã xét (đo trên 19 file thật, 11/12/2026)

| Phương án | File nặng nhất (45 MB) | Điểm yếu |
|---|---|---|
| **A. `@aiden0z/pptx-renderer` 1.4.0 (Apache-2.0), đã chọn** | mở 1,3 giây, tab 353 MB | thiếu phông Segoe UI thì vỡ dấu tiếng Việt, sửa được bằng CSS |
| B. `pptxviewjs` 1.2.0 (MIT) | mở 1,2 giây, tab đỉnh 418 MB rồi còn 173 MB | lật slide ngay khi mở thì hiện nhầm; không dùng phông nhúng |
| C. LibreOffice chuyển sang PDF | 19 giây, tiến trình 535 MB | chậm, đổi phông |

Chọn A vì dùng được phông nhúng trong file và chỉ là một file JavaScript chạy offline. Tự viết bộ vẽ bị loại vì phải làm lại bố cục, theme, phông, biểu đồ.

## Người dùng thấy gì

```
┌ Họp phụ huynh.pptx                      [Mở bằng app] [Đóng] ┐
│ ┌──────────────────────────────────────────────────────────┐ │
│ │ slide 1                                                  │ │
│ └──────────────────────────────────────────────────────────┘ │
│ ┌──────────────────────────────────────────────────────────┐ │
│ │ slide 2                                    (cuộn xuống)  │ │
└──────────────────────────────────────────────────────────────┘
```

- Các slide xếp dọc, cuộn như xem PDF. Chỉ slide đang ở gần màn hình mới được vẽ (`listOptions.windowed`). Cuộn hết file nặng nhất (42 slide) hai lượt: tab lên đỉnh 500 MB rồi về 414 MB. Xem từng slide một thì tốn hơn (đỉnh 569 MB, không giảm).
- Thư viện không mở được file thì khung tự chuyển sang bản Quick Look và ghi một dòng "Đang xem bản dự phòng".
- Quick Look chỉ mở được 13/19 file thật (11/12). File mà cả hai đều không mở được thì khung báo "Không xem được", vẫn còn nút "Mở bằng app".
- Một slide lỗi riêng lẻ thì thư viện để ô báo lỗi tại chỗ, các slide khác vẫn hiện.
- Bấm "Mở bằng app" thì khung xem tự đóng để trả lại RAM (áp dụng cho mọi loại file). Nếu mở không được thì khung vẫn giữ nguyên.
- Giới hạn 50 MB giữ nguyên.

## Cách làm

- `vendor/`: thêm bản build cho trình duyệt (`aiden0z-pptx-renderer.browser.es.js`) kèm `LICENSE`, `THIRD_PARTY_NOTICES.md` và thư mục `licenses/` (bên trong có `mtx-decompressor`, giấy phép MPL-2.0). Không sửa mã thư viện, không tải gì lúc chạy.
- `preview.py`: `.pptx` đổi sang loại `slides`. Thư mục cache gồm `slides.html`, bản sao file `deck.pptx` và file thư viện.
- Khóa cache thêm loại xem (`đường dẫn|mtime|size|loại`). Nếu không, bản slide và bản Quick Look của cùng một file tranh nhau một thư mục và bản dự phòng luôn lỗi.
- Tham số mở: `zipLimits: RECOMMENDED_ZIP_LIMITS`, `externalMedia: 'block'`, `pdfjs: false`, `lazySlides: true`, `lazyMedia: true`.
- Phông: khai `@font-face` cho `Segoe UI` và `Microsoft YaHei` trỏ về `local('Helvetica Neue')`. Đã thử trong khung sandbox, chữ Việt hiện đúng.
- Dự phòng: `slides.html` báo lỗi cho trang chính bằng `postMessage`; trang chính gọi lại `/api/view` kèm cờ yêu cầu bản Quick Look. Cũng chuyển khi quá 20 giây không có phản hồi. Trang chính chỉ nhận tin từ đúng khung đang mở.

## Nới quyền bảo mật (chỉ cho trang slide)

Đã thử trong khung sandbox: giữ nguyên quyền thì thư viện không đọc được file. Cần đúng ba thay đổi, các loại tài liệu khác không đổi:

1. `connect-src` từ `'none'` thành địa chỉ của đúng file `deck.pptx` trong khung đó.
2. `img-src` và `font-src` thêm `blob:`.
3. Server gửi `Access-Control-Allow-Origin: null` cho file thư viện và `deck.pptx`.

Khung vẫn không gọi được ra internet. Địa chỉ file có mã ngẫu nhiên nên trang khác không đoán được.

## Kiểm tra

- Unit test: `.pptx` ra loại `slides`; dựng bản slide rồi dựng bản Quick Look cho cùng một file, cả hai đều thành công; CSP của trang slide đúng như trên và CSP của các loại khác không đổi; header CORS chỉ có ở hai file đó.
- Kiểm trên trình duyệt: file mẫu hiện đủ slide; file hỏng thì chuyển sang Quick Look; khung không đọc được `parent.TOKEN` và không gọi được ra ngoài.
- Chạy lại cả bộ file thật. Quét xem còn phông nào vừa không nhúng vừa không có trên máy thì thêm vào bảng thay phông.

## Chưa biết

Ở slide 18 của file họp phụ huynh, A vẽ chữ đè lên một biểu tượng. Chưa so được với PowerPoint thật.

## Người code tự quyết

Cách tạo file `.pptx` mẫu cho test, tên hàm, và cách bày dòng "bản dự phòng".
