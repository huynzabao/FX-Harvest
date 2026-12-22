FX Harvest (v1.3.0) — Công cụ Tải Tỷ giá Tự động & Xuất Sổ Ngoại tệ
======================================================================

1. Giới thiệu
   Công cụ hỗ trợ kế toán tự động tải tỷ giá niêm yết từ nhiều ngân hàng thương
   mại Việt Nam và xuất sổ theo dõi ngoại tệ (TK 112) trên Excel, thay thế hoàn
   toàn thao tác tra cứu và nhập tỷ giá thủ công từng ngày.

2. Cài đặt & Mở ứng dụng (1-Click, không cần cài Python)
   Tải bản phát hành mới nhất tại:
   https://github.com/huynzabao/FX-Harvest/releases/latest

   - Windows: Tải `FX-Harvest.exe` và bấm đúp để mở ứng dụng.
   - macOS:   Tải `FX-Harvest-macOS.zip`, giải nén và bấm đúp mở `FX-Harvest.app`.

3. Cách sử dụng nhanh (4 bước)
   - Bước 1: Chọn 1 hoặc nhiều Ngân hàng (Vietcombank, Eximbank, BIDV, ACB,
             VPBank, Techcombank, Sacombank, TPBank) — bật "Chọn nhiều" nếu cần.
   - Bước 2: Chọn Khoảng thời gian (`Từ ngày` -> `Đến ngày` hoặc chọn nhanh
             `Q1`, `Q2`, `Q3`, `Q4`, `Cả năm`) và chọn Ngoại tệ cần theo dõi.
   - Bước 3: Bấm "Tải dữ liệu tỷ giá" để hệ thống tự động lấy dữ liệu tỷ giá
             niêm yết từng ngày, vẽ biểu đồ biến động và lập bảng chi tiết.
   - Bước 4: Bấm "Xuất Excel" để tải file `.xlsx`. Mở sheet `112_{CCY}`, nhập
             Số dư đầu kỳ vào ô `F2` (Ngoại tệ) và `K2` (VND), sau đó dán sổ
             chi tiết phát sinh vào cột `A:G` bằng Paste Values (Ctrl+Shift+V).
             Có thể xem ví dụ và bảng Hướng dẫn Mapping ngay tại sheet `Mẫu`.

4. Báo lỗi & Đóng góp ý kiến ngay trong ứng dụng
   - Bấm nút "Báo lỗi / Góp ý" ở góc dưới bên phải (hoặc nút "Báo lỗi" ngay
     trên thông báo lỗi).
   - Hỗ trợ đính kèm ảnh chụp màn hình tối đa 5 MB (chọn tệp, kéo thả, hoặc
     nhấn Ctrl+V / Cmd+V để dán ảnh vừa chụp).
   - Gửi trực tiếp qua Microsoft Outlook (tự tạo email nháp kèm ảnh) hoặc
     Microsoft Teams (chat trực tiếp hoặc kênh Teams qua Webhook).

5. Cấu hình riêng khi triển khai nội bộ (không đưa lên GitHub)
   - Nếu muốn đổi email nhận báo lỗi sang email công ty hoặc gắn Teams Webhook
     URL nội bộ, sao chép `config.example.json` thành `config.json` và đặt ngay
     cạnh `FX-Harvest.exe` (Windows) hoặc cạnh `FX-Harvest.app` (macOS):
       {
         "support_email": "",
         "teams_webhook_url": "https://..."
       }
   - File `config.json` đã được chặn sẵn trong `.gitignore` nên không bị đẩy
     lên GitHub.

6. Chạy từ mã nguồn (Dành cho bộ phận kỹ thuật)
   - Cài thư viện: `pip install -r requirements.txt`
   - Khởi chạy:    `python3 launcher.py` (hoặc `python3 fx_app/server.py`)
