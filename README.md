# CareerAI

Mã nguồn Flask của website hướng nghiệp CareerAI. Gói này chứa mã ứng dụng và cấu hình Vercel. Dữ liệu danh mục, CV, SQLite và thông tin đăng nhập nằm ngoài kho Git.

## Chạy trên Windows

1. Lấy `data.py` từ gói CareerAI gốc, đặt cạnh `app.py`. Tệp này được Git bỏ qua.
2. Tại thư mục dự án, chạy bằng CMD:

```cmd
py -3 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe app.py
```

Mở http://127.0.0.1:5000. Khi chạy cục bộ, ứng dụng tự tạo SQLite và nạp danh mục lần đầu. Giới hạn CV là 4 MB.

## Triển khai từ GitHub lên Vercel

1. Tạo một cơ sở dữ liệu PostgreSQL hoặc MySQL riêng dùng cho ứng dụng. Chỉ dùng danh mục mô phỏng để khởi tạo bản bảo vệ đồ án.
2. Từ bản chạy cục bộ có `data.py`, đặt `DATABASE_URL` trỏ tới cơ sở dữ liệu mới. Chạy lệnh dưới đây để tạo bảng, nạp danh mục và tạo tài khoản quản trị bằng mật khẩu riêng:

```cmd
.venv\Scripts\python.exe -m flask --app app:create_app create-admin
```

3. Trên Vercel, import repository ở [New Project](https://vercel.com/new), chọn **Flask** và để thư mục gốc của repository.
4. Trong **Environment Variables**, đặt `DATABASE_URL` và `CAREERAI_SECRET`. Tạo giá trị bí mật bằng lệnh:

```cmd
.venv\Scripts\python.exe -c "import secrets; print(secrets.token_hex(32))"
```

5. Deploy và mở URL Vercel. Kiểm tra trang chủ, đăng ký sinh viên, phân tích CV và trang quản trị. Tài khoản demo một chạm chỉ được bật khi chạy cục bộ.

Dùng URL kết nối TLS do nhà cung cấp cơ sở dữ liệu cấp. Ứng dụng hỗ trợ `postgresql://` và `postgresql+psycopg://` cho PostgreSQL, hoặc `mysql+pymysql://` cho MySQL. Giữ giá trị thực trong biến môi trường của máy và Vercel.
