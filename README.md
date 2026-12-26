# THREADS AUTO PRO V1

Bộ khung quản trị Threads đa tài khoản, giao diện tiếng Việt, Flask + PostgreSQL, worker chạy riêng trên Render.

## Có trong bản này
- Đăng nhập Owner/Admin, mật khẩu băm; Owner tạo Admin.
- Dashboard, quản lý hồ sơ tài khoản, từ khóa, kho mẫu bình luận.
- Duyệt thủ công hoặc bật tự động duyệt nội dung trong Cài đặt; tự duyệt chỉ chuyển tác vụ vào hàng đợi, không tự gửi bình luận hàng loạt.
- Cài đặt điều phối: chu kỳ quét 60–3.600 giây, khoảng cách bình luận cấu hình 300–86.400 giây, giới hạn tác vụ mỗi lần quét, số lần thử lỗi kỹ thuật và trần nội bộ tối đa 1.000/ngày (không phải mục tiêu gửi).
- Nhật ký hoạt động và trạng thái.
- Render Blueprint gồm Web + Worker + PostgreSQL.
- OAuth Threads: kết nối tài khoản, xác minh token, lưu token mã hóa, theo dõi hạn token và thao tác làm mới token.\n- CSRF cho các biểu mẫu, cookie phiên bảo mật, biến môi trường cho bí mật, health check kiểm tra cơ sở dữ liệu.

## Quan trọng về Threads / Meta
Đây là bản nền tảng quản trị và điều phối. Không tuyên bố có thể tìm/bình luận mọi bài viết công khai. Khả năng đọc, tìm kiếm, trả lời và đăng phụ thuộc Threads API, quyền ứng dụng, xét duyệt Meta và endpoint hiện hành.
OAuth chỉ hoàn tất kết nối và xác minh hồ sơ. Tính năng phản hồi chỉ được triển khai khi endpoint/quyền Meta phù hợp được xác nhận và thao tác được người quản trị cho phép. Bộ điều phối hàng loạt vẫn fail-closed; không tự động bình luận quảng cáo hoặc bình luận không mong muốn vào bài viết công khai. Adapter gửi thật chưa được bật trong bản này: worker fail-closed và đánh dấu `needs_api_setup`, không giả lập gửi thành công. Meta API có endpoint đọc và quản lý phản hồi trên Threads của chính tài khoản; việc đọc/quản lý phản hồi yêu cầu quyền `threads_read_replies` và `threads_manage_replies`. Chỉ bật thao tác đúng phạm vi quyền đã được Meta cấp và sau khi kiểm thử tài khoản thật.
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
- Nhập `OWNER_PASSWORD`, `APP_ENCRYPTION_KEY`, `META_APP_ID`, `META_APP_SECRET`, `META_REDIRECT_URI` và bảo đảm Redirect URI trong Meta Developer trùng khớp tuyệt đối. `SECRET_KEY` có thể đặt riêng; nếu chưa đặt, ứng dụng dẫn xuất khóa phiên từ `APP_ENCRYPTION_KEY`.
- Web và Worker phải dùng cùng `DATABASE_URL` và `APP_ENCRYPTION_KEY`.
- Kiểm tra `/health`.
- Worker là tiến trình riêng, cần được chạy trên hạ tầng do bạn quản lý. Website hiện tại không tự tạo dịch vụ trả phí.

## Trạng thái triển khai
Bản này là nền tảng MVP có thể chạy giao diện và lưu dữ liệu. Chưa phải hệ thống tự bình luận thực tế cho tới khi hoàn tất OAuth/Meta API adapter, quyền và kiểm thử trên ứng dụng Meta của bạn.
