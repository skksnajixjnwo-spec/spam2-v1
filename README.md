# THREADS AUTO PRO V1

Bộ khung quản trị Threads đa tài khoản, giao diện tiếng Việt, Flask + PostgreSQL, worker chạy riêng trên Render.

## Có trong bản này
- Đăng nhập Owner/Admin, mật khẩu băm; Owner tạo Admin.
- Dashboard, quản lý hồ sơ tài khoản, từ khóa, kho mẫu bình luận.
- Duyệt thủ công hoặc bật tự động duyệt nội dung trong Cài đặt; tự duyệt chỉ chuyển tác vụ vào hàng đợi, không tự gửi khi chưa có API adapter.
- Cài đặt điều phối: chu kỳ quét 60–3.600 giây, khoảng cách bình luận cấu hình 300–86.400 giây, giới hạn tác vụ mỗi lần quét, số lần thử lỗi kỹ thuật và trần nội bộ tối đa 1.000/ngày (không phải mục tiêu gửi).
- Nhật ký hoạt động và trạng thái.
- Render Blueprint gồm Web + Worker + PostgreSQL.
- CSRF cho các biểu mẫu, biến môi trường cho bí mật.

## Quan trọng về Threads / Meta
Đây là bản nền tảng quản trị và điều phối. Không tuyên bố có thể tìm/bình luận mọi bài viết công khai. Khả năng đọc, tìm kiếm, trả lời và đăng phụ thuộc Threads API, quyền ứng dụng, xét duyệt Meta và endpoint hiện hành.
Bộ đếm quota ngày được chuẩn bị ở tầng dữ liệu; do adapter gửi thật chưa được bật, không có bình luận nào được phát đi trong bản này. Adapter gửi thật chưa được bật trong bản này: worker fail-closed và đánh dấu `needs_api_setup`, không giả lập gửi thành công. Trước khi bật publishing, cần tích hợp và kiểm thử endpoint chính thức phù hợp với quyền đã được Meta cấp.
Không dùng chuyển tài khoản để né giới hạn, rate limit, checkpoint hoặc lệnh tạm dừng của Meta. Lỗi kỹ thuật độc lập có thể được điều phối lại sang tài khoản khác khi tài khoản đó đủ quyền; lỗi giới hạn phải dừng tác vụ liên quan và báo Admin.
AI rewrite là bước đề xuất cho Admin duyệt, không tự động sửa rồi gửi lại nội dung bị từ chối.

## Chạy local
1. Python 3.11+.
2. `python -m venv .venv`
3. Kích hoạt môi trường, chạy `pip install -r requirements.txt`.
4. Sao chép `.env.example` thành `.env`.
5. Tạo Fernet key:
   `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`
6. Đặt `SECRET_KEY`, `OWNER_PASSWORD` (ít nhất 12 ký tự), `APP_ENCRYPTION_KEY`.
7. `python app.py`
8. Mở `http://127.0.0.1:5000`.

## Render
- Push toàn bộ nội dung repo lên GitHub.
- Render → New → Blueprint → chọn repo có `render.yaml`.
- Nhập `OWNER_PASSWORD`, `APP_ENCRYPTION_KEY`, Meta app credentials nếu đã có.
- Web và Worker phải dùng cùng `DATABASE_URL` và `APP_ENCRYPTION_KEY`.
- Kiểm tra `/health`.
- Worker là tiến trình riêng, cần được chạy trên hạ tầng do bạn quản lý. Website hiện tại không tự tạo dịch vụ trả phí.

## Trạng thái triển khai
Bản này là nền tảng MVP có thể chạy giao diện và lưu dữ liệu. Chưa phải hệ thống tự bình luận thực tế cho tới khi hoàn tất OAuth/Meta API adapter, quyền và kiểm thử trên ứng dụng Meta của bạn.
