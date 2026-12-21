FX Harvest (v1.2.0) — Tra cứu Tỷ giá Ngoại tệ & Xuất Sổ Kế toán 112
===================================================================

1. Cài đặt & Sử dụng 1-Click (Không cần cài Python)
   Tải bản phát hành mới nhất tại mục Releases (v1.2.0):
   https://github.com/huynzabao/FX-Harvest/releases/latest

   - Windows: Tải `FX-Harvest.exe` và bấm đúp để mở ứng dụng.
   - macOS:   Tải `FX-Harvest-macOS.zip`, giải nén và bấm đúp `FX-Harvest.app`.

2. Tính năng nổi bật (v1.2.0)
   - Tích hợp tra cứu tỷ giá niêm yết của 9 ngân hàng thương mại Việt Nam
     (Vietcombank, Eximbank, BIDV, ACB, VPBank, Techcombank, Sacombank, TPBank, MB Bank).
   - Giao diện Liquid Glass tối giản, hỗ trợ chọn nhanh 1-click hoặc chọn nhiều
     ngân hàng / ngoại tệ cùng lúc, kèm màn hình chờ khởi động và thời gian dự kiến tải.
   - Xuất sổ ngoại tệ Excel (.xlsx) theo cặp sheet tuần tự `{CCY}_TyGia` & `112_{CCY}`
     (tỷ giá xuất bình quân gia quyền di động `ER`), kèm sheet `Mẫu` tham chiếu động
     và bảng `HƯỚNG DẪN MAPPING` (`O1:Q31`).

3. Chạy từ mã nguồn (Dành cho kỹ thuật)
   - Cài thư viện: `pip install -r requirements.txt`
   - Khởi chạy:    `python3 launcher.py` (hoặc `python3 fx_app/server.py`)
