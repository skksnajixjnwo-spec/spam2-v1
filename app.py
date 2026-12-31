import os, secrets, hmac, hashlib
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from functools import wraps
from flask import Flask, render_template, request, redirect, url_for, flash, abort, session, jsonify
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, logout_user, login_required, current_user
from flask_wtf.csrf import CSRFProtect
from werkzeug.security import generate_password_hash, check_password_hash
from dotenv import load_dotenv
from cryptography.fernet import Fernet
import requests

load_dotenv()
app = Flask(__name__)
app.config.update(
    SECRET_KEY=os.getenv("SECRET_KEY") or hmac.new(os.getenv("APP_ENCRYPTION_KEY", "").encode(), b"threads-auto-pro-session", hashlib.sha256).hexdigest(),
    SESSION_COOKIE_SECURE=os.getenv("COOKIE_SECURE", "true").lower() == "true",
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
)
db_url = os.getenv("DATABASE_URL", "sqlite:///threads_auto_pro_dev.db")
if db_url.startswith("postgres://"):
    db_url = db_url.replace("postgres://", "postgresql+psycopg://", 1)
elif db_url.startswith("postgresql://") and "+psycopg" not in db_url:
    db_url = db_url.replace("postgresql://", "postgresql+psycopg://", 1)
app.config.update(SQLALCHEMY_DATABASE_URI=db_url, SQLALCHEMY_TRACK_MODIFICATIONS=False)
db = SQLAlchemy(app)
login_manager = LoginManager(app)
login_manager.login_view = "login"
csrf = CSRFProtect(app)

def now():
    return datetime.now(timezone.utc)

def encrypt_token(token):
    key = os.getenv("APP_ENCRYPTION_KEY", "")
    if not key:
        raise RuntimeError("APP_ENCRYPTION_KEY chưa được cấu hình.")
    return Fernet(key.encode()).encrypt(token.encode()).decode()

def decrypt_token(token):
    key = os.getenv("APP_ENCRYPTION_KEY", "")
    if not key or not token:
        raise RuntimeError("Không có khóa mã hóa hoặc token để giải mã.")
    return Fernet(key.encode()).decrypt(token.encode()).decode()

def graph_url(path):
    base = os.getenv("META_GRAPH_BASE", "https://graph.threads.net").rstrip("/")
    version = os.getenv("META_GRAPH_VERSION", "v1.0").strip("/")
    return f"{base}/{version}/{path.lstrip('/')}"

def owner_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not current_user.is_authenticated or current_user.role != "owner":
            abort(403)
        return fn(*args, **kwargs)
    return wrapper

class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), default="admin", nullable=False)
    active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime(timezone=True), default=now)
    def set_password(self, p): self.password_hash = generate_password_hash(p)
    def check_password(self, p): return check_password_hash(self.password_hash, p)

class ThreadsAccount(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    label = db.Column(db.String(120), nullable=False)
    username = db.Column(db.String(120), default="")
    encrypted_token = db.Column(db.Text, default="")
    threads_user_id = db.Column(db.String(100), default="")
    status = db.Column(db.String(30), default="needs_connection")
    token_expires_at = db.Column(db.DateTime(timezone=True), nullable=True)
    priority = db.Column(db.Integer, default=100)
    last_error = db.Column(db.Text, default="")
    created_at = db.Column(db.DateTime(timezone=True), default=now)

class Settings(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    auto_enabled = db.Column(db.Boolean, default=False)
    auto_reply_enabled = db.Column(db.Boolean, default=False)
    keyword_source_enabled = db.Column(db.Boolean, default=True)
    connected_source_enabled = db.Column(db.Boolean, default=True)
    continuous_enabled = db.Column(db.Boolean, default=True)
    scan_interval_seconds = db.Column(db.Integer, default=600)
    comment_interval_seconds = db.Column(db.Integer, default=1800)
    max_tasks_per_scan = db.Column(db.Integer, default=5)
    max_retries = db.Column(db.Integer, default=3)
    max_daily_comments = db.Column(db.Integer, default=1000)
    quiet_hours_enabled = db.Column(db.Boolean, default=False)
    quiet_start = db.Column(db.String(5), default="23:00")
    quiet_end = db.Column(db.String(5), default="07:00")
    require_approval = db.Column(db.Boolean, default=True)
    updated_at = db.Column(db.DateTime(timezone=True), default=now, onupdate=now)

class Keyword(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    phrase = db.Column(db.String(200), nullable=False)
    enabled = db.Column(db.Boolean, default=True)

class CommentTemplate(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(120), nullable=False)
    body = db.Column(db.Text, nullable=False)
    topic = db.Column(db.String(120), default="")
    enabled = db.Column(db.Boolean, default=True)
    approved = db.Column(db.Boolean, default=False)
    created_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    created_at = db.Column(db.DateTime(timezone=True), default=now)

class Task(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    source = db.Column(db.String(30), default="keyword")
    target_id = db.Column(db.String(160), nullable=False)
    target_url = db.Column(db.String(500), default="")
    target_text = db.Column(db.Text, default="")
    content = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(30), default="needs_approval")
    account_id = db.Column(db.Integer, db.ForeignKey("threads_account.id"))
    attempts = db.Column(db.Integer, default=0)
    task_type = db.Column(db.String(20), default="comment", nullable=False)
    sent_at = db.Column(db.DateTime(timezone=True), nullable=True)
    scheduled_at = db.Column(db.DateTime(timezone=True), nullable=True)
    published_media_id = db.Column(db.String(160), default="")
    result_url = db.Column(db.String(500), default="")
    last_error = db.Column(db.Text, default="")
    created_at = db.Column(db.DateTime(timezone=True), default=now)
    updated_at = db.Column(db.DateTime(timezone=True), default=now, onupdate=now)

class EventLog(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    level = db.Column(db.String(20), default="info")
    event = db.Column(db.String(160), nullable=False)
    details = db.Column(db.Text, default="")
    account_id = db.Column(db.Integer, db.ForeignKey("threads_account.id"))
    task_id = db.Column(db.Integer, db.ForeignKey("task.id"))
    created_at = db.Column(db.DateTime(timezone=True), default=now)

@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))

def log_event(event, details="", level="info", account_id=None, task_id=None):
    db.session.add(EventLog(event=event, details=details, level=level, account_id=account_id, task_id=task_id))

def get_settings():
    s = Settings.query.first()
    if not s:
        s = Settings()
        db.session.add(s); db.session.commit()
    return s

@app.context_processor
def inject_counts():
    return {"pending_count": Task.query.filter_by(status="needs_approval").count() if db.engine else 0}

@app.route("/")
@login_required
def dashboard():
    return render_template("dashboard.html",
        accounts=ThreadsAccount.query.order_by(ThreadsAccount.priority).all(),
        tasks=Task.query.order_by(Task.created_at.desc()).limit(12).all(),
        logs=EventLog.query.order_by(EventLog.created_at.desc()).limit(12).all(),
        settings=get_settings())

@app.route("/login", methods=["GET","POST"])
def login():
    if request.method == "POST":
        user = User.query.filter_by(username=request.form.get("username","").strip()).first()
        if user and user.active and user.check_password(request.form.get("password","")):
            login_user(user); return redirect(url_for("dashboard"))
        flash("Tên đăng nhập hoặc mật khẩu không đúng.", "error")
    return render_template("login.html")

@app.post("/logout")
@login_required
def logout():
    logout_user(); return redirect(url_for("login"))

@app.route("/accounts", methods=["GET","POST"])
@login_required
def accounts():
    if request.method == "POST":
        label = request.form.get("label","").strip()
        if label:
            a = ThreadsAccount(label=label, username=request.form.get("username","").strip(),
                               status="needs_connection", priority=int(request.form.get("priority") or 100))
            db.session.add(a); log_event("Đã thêm tài khoản", label); db.session.commit()
            flash("Đã thêm hồ sơ tài khoản. Hãy kết nối OAuth chính thức trước khi sử dụng.", "success")
        return redirect(url_for("accounts"))
    return render_template("accounts.html", accounts=ThreadsAccount.query.order_by(ThreadsAccount.priority).all())

def threads_oauth_config():
    # Keep this exact URI identical in the authorization request, token exchange,
    # Render environment, and Meta's Redirect Callback URLs allowlist.
    app_id = os.getenv("THREADS_APP_ID") or os.getenv("META_APP_ID", "")
    app_secret = os.getenv("THREADS_APP_SECRET") or os.getenv("META_APP_SECRET", "")
    redirect_uri = (os.getenv("THREADS_REDIRECT_URI") or os.getenv("META_REDIRECT_URI")
                    or "https://spam2-v1.onrender.com/auth/meta/callback")
    return app_id.strip(), app_secret.strip(), redirect_uri.strip()


@app.get("/oauth/config")
@login_required
def threads_oauth_config_status():
    app_id, app_secret, redirect_uri = threads_oauth_config()
    scopes = os.getenv("META_SCOPES", "threads_basic,threads_content_publish,threads_read_replies,threads_manage_replies")
    return jsonify({
        "threads_app_id_suffix": app_id[-4:] if app_id else None,
        "app_id_configured": bool(app_id),
        "app_secret_configured": bool(app_secret),
        "redirect_uri": redirect_uri,
        "required_meta_redirect_callback_url": "https://spam2-v1.onrender.com/auth/meta/callback",
        "redirect_uri_matches_expected": redirect_uri == "https://spam2-v1.onrender.com/auth/meta/callback",
        "scopes": scopes,
    })


@app.get("/accounts/<int:account_id>/connect")
@login_required
def connect_threads_account(account_id):
    account = db.get_or_404(ThreadsAccount, account_id)
    app_id, app_secret, redirect_uri = threads_oauth_config()
    if not app_id or not app_secret:
        flash("Thiếu Threads App ID hoặc Threads App Secret trong Environment của Render.", "error")
        return redirect(url_for("accounts"))
    if redirect_uri != "https://spam2-v1.onrender.com/auth/meta/callback":
        flash("META_REDIRECT_URI trên Render chưa khớp callback chuẩn. Mở /oauth/config để kiểm tra.", "error")
        return redirect(url_for("accounts"))
    state = secrets.token_urlsafe(32)
    session["threads_oauth_state"] = state
    session["threads_oauth_account_id"] = account.id
    scopes = os.getenv("META_SCOPES", "threads_basic,threads_content_publish,threads_read_replies,threads_manage_replies")
    from urllib.parse import urlencode
    params = urlencode({"client_id": app_id, "redirect_uri": redirect_uri,
                        "scope": scopes, "response_type": "code", "state": state})
    return redirect("https://threads.com/oauth/authorize?" + params)


@app.get("/auth/meta/callback")
def meta_oauth_callback():
    error = request.args.get("error_description") or request.args.get("error")
    if error:
        flash("Bạn chưa cấp quyền Threads: " + error[:240], "error")
        return redirect(url_for("accounts"))
    code = request.args.get("code", "").strip().removesuffix("#_")
    returned_state = request.args.get("state", "")
    expected_state = session.pop("threads_oauth_state", None)
    account_id = session.pop("threads_oauth_account_id", None)
    if not code or not expected_state or not secrets.compare_digest(returned_state, expected_state):
        flash("OAuth không hợp lệ hoặc đã hết phiên. Vui lòng thử kết nối lại.", "error")
        return redirect(url_for("accounts"))
    account = db.session.get(ThreadsAccount, account_id) if account_id else None
    app_id, app_secret, redirect_uri = threads_oauth_config()
    if not account or not app_id or not app_secret:
        flash("Thiếu tài khoản hoặc cấu hình META_APP_ID/META_APP_SECRET trên Render.", "error")
        return redirect(url_for("accounts"))
    try:
        token_response = requests.post("https://graph.threads.net/oauth/access_token",
            params={"client_id": app_id, "client_secret": app_secret,
                   "grant_type": "authorization_code", "redirect_uri": redirect_uri, "code": code},
            timeout=20)
        token_response.raise_for_status()
        token_data = token_response.json()
        short_token = token_data.get("access_token")
        user_id = str(token_data.get("user_id") or "")
        if not short_token:
            raise RuntimeError("Meta không trả về access token.")
        long_response = requests.get("https://graph.threads.net/access_token",
            params={"grant_type": "th_exchange_token", "client_secret": app_secret,
                    "access_token": short_token}, timeout=20)
        long_response.raise_for_status()
        long_data = long_response.json()
        access_token = long_data.get("access_token")
        if not access_token:
            raise RuntimeError("Meta không trả về long-lived access token.")
        profile_response = requests.get(graph_url("me"),
            params={"fields": "id,username", "access_token": access_token}, timeout=20)
        profile_response.raise_for_status()
        profile = profile_response.json()
        resolved_user_id = str(profile.get("id") or user_id)
        if not resolved_user_id:
            raise RuntimeError("Meta không trả về Threads user ID trong hồ sơ.")
        account.encrypted_token = encrypt_token(access_token)
        account.threads_user_id = resolved_user_id
        account.username = profile.get("username") or account.username
        account.status = "connected"
        account.last_error = ""
        expires_in = int(long_data.get("expires_in") or 0)
        account.token_expires_at = datetime.fromtimestamp(now().timestamp() + expires_in, tz=timezone.utc) if expires_in > 0 else None
        log_event("Kết nối Threads thành công", account.username or account.label, account_id=account.id)
        db.session.commit()
        flash("Đã kết nối Threads thành công và lưu token an toàn.", "success")
    except Exception as exc:
        db.session.rollback()
        account = db.session.get(ThreadsAccount, account_id)
        if account:
            account.status = "connection_error"
            account.last_error = "Meta từ chối kết nối hoặc cấu hình OAuth chưa đúng. Hãy kiểm tra quyền ứng dụng và Redirect URI."
            db.session.commit()
        app.logger.error("Threads OAuth callback failed (%s)", type(exc).__name__)
        flash("Kết nối Threads chưa thành công. Kiểm tra quyền, Redirect URI và cấu hình Meta trên Render.", "error")
    return redirect(url_for("accounts") if current_user.is_authenticated else url_for("login"))

@app.post("/accounts/<int:account_id>/check")
@login_required
def check_threads_account(account_id):
    account = db.get_or_404(ThreadsAccount, account_id)
    if not account.encrypted_token:
        flash("Tài khoản chưa có token OAuth.", "error")
        return redirect(url_for("accounts"))
    try:
        token = decrypt_token(account.encrypted_token)
        response = requests.get(graph_url("me"), params={
            "fields": "id,username", "access_token": token
        }, timeout=20)
        response.raise_for_status()
        profile = response.json()
        account.threads_user_id = str(profile.get("id") or account.threads_user_id)
        account.username = profile.get("username") or account.username
        account.status = "connected"
        account.last_error = ""
        log_event("Kiểm tra Threads thành công", account.username or account.label, account_id=account.id)
        db.session.commit()
        flash("Kết nối Threads vẫn hoạt động.", "success")
    except Exception:
        db.session.rollback()
        account = db.session.get(ThreadsAccount, account_id)
        account.last_error = "Không xác minh được token với Meta. Có thể token hết hạn hoặc quyền đã bị thu hồi."
        log_event("Kiểm tra Threads thất bại", account.last_error, "warning", account_id=account.id)
        db.session.commit()
        flash(account.last_error, "error")
    return redirect(url_for("accounts"))


@app.post("/accounts/<int:account_id>/refresh")
@login_required
def refresh_threads_account(account_id):
    account = db.get_or_404(ThreadsAccount, account_id)
    if not account.encrypted_token:
        flash("Tài khoản chưa có token OAuth.", "error")
        return redirect(url_for("accounts"))
    try:
        token = decrypt_token(account.encrypted_token)
        response = requests.get(
            os.getenv("META_GRAPH_BASE", "https://graph.threads.net").rstrip("/") + "/refresh_access_token",
            params={"grant_type": "th_refresh_token", "access_token": token},
            timeout=20,
        )
        response.raise_for_status()
        refreshed = response.json()
        new_token = refreshed.get("access_token")
        if not new_token:
            raise RuntimeError("Meta không trả về token mới.")
        account.encrypted_token = encrypt_token(new_token)
        expires_in = int(refreshed.get("expires_in") or 0)
        account.token_expires_at = datetime.fromtimestamp(now().timestamp() + expires_in, tz=timezone.utc) if expires_in > 0 else None
        account.status = "connected"
        account.last_error = ""
        log_event("Làm mới Threads token thành công", account.username or account.label, account_id=account.id)
        db.session.commit()
        flash("Đã làm mới token Threads.", "success")
    except Exception:
        db.session.rollback()
        account = db.session.get(ThreadsAccount, account_id)
        account.last_error = "Không làm mới được token. Hãy kết nối OAuth lại nếu token đã hết hạn hoặc quyền bị thu hồi."
        db.session.commit()
        flash(account.last_error, "error")
    return redirect(url_for("accounts"))


@app.post("/accounts/<int:account_id>/pause")
@login_required
def pause_account(account_id):
    a = db.get_or_404(ThreadsAccount, account_id)
    a.status = "paused"; log_event("Tạm dừng tài khoản", a.label, "warning", a.id); db.session.commit()
    flash("Đã tạm dừng tài khoản.", "success"); return redirect(url_for("accounts"))

@app.route("/settings", methods=["GET","POST"])
@login_required
def settings():
    s = get_settings()
    if request.method == "POST":
        s.auto_enabled = bool(request.form.get("auto_enabled"))
        s.auto_reply_enabled = bool(request.form.get("auto_reply_enabled"))
        s.keyword_source_enabled = bool(request.form.get("keyword_source_enabled"))
        s.connected_source_enabled = bool(request.form.get("connected_source_enabled"))
        s.continuous_enabled = bool(request.form.get("continuous_enabled"))
        s.scan_interval_seconds = max(60, min(3600, int(request.form.get("scan_interval_seconds") or 600)))
        s.comment_interval_seconds = max(300, min(86400, int(request.form.get("comment_interval_seconds") or 1800)))
        s.max_tasks_per_scan = max(1, min(50, int(request.form.get("max_tasks_per_scan") or 5)))
        s.max_retries = max(1, min(5, int(request.form.get("max_retries") or 3)))
        # 1,000 is a configurable hard ceiling, not a target or a promise of delivery.
        s.max_daily_comments = max(1, min(1000, int(request.form.get("max_daily_comments") or 1000)))
        s.require_approval = not bool(request.form.get("auto_approve"))
        db.session.commit()
        log_event("Cập nhật cài đặt tự động", "Đã lưu cấu hình Admin"); db.session.commit()
        flash("Đã lưu cài đặt. " + ("Nội dung mới sẽ tự duyệt theo cấu hình." if not s.require_approval else "Nội dung cần Admin duyệt trước khi vào hàng đợi."), "success")
        return redirect(url_for("settings"))
    return render_template("settings.html", s=s)

@app.route("/content", methods=["GET","POST"])
@login_required
def content():
    if request.method == "POST":
        phrase = request.form.get("phrase","").strip()
        if phrase:
            db.session.add(Keyword(phrase=phrase)); db.session.commit()
            flash("Đã thêm từ khóa.", "success")
        return redirect(url_for("content"))
    return render_template("content.html", keywords=Keyword.query.order_by(Keyword.id.desc()).all(),
                           templates=CommentTemplate.query.order_by(CommentTemplate.id.desc()).all(),
                           accounts=ThreadsAccount.query.order_by(ThreadsAccount.priority).all())

@app.post("/content/task")
@login_required
def create_content_task():
    task_type = request.form.get("task_type", "publish").strip()
    if task_type not in ("publish", "reply"):
        abort(400)
    content_text = request.form.get("content", "").strip()
    account_id = request.form.get("account_id", type=int)
    target_id = request.form.get("target_id", "").strip()
    target_url = request.form.get("target_url", "").strip()[:500]
    if target_url and not target_url.startswith(("https://www.threads.net/", "https://threads.net/", "https://www.threads.com/", "https://threads.com/")):
        flash("Link đích phải là URL HTTPS chính thức của Threads.", "error")
        return redirect(url_for("content"))
    if not content_text or len(content_text) > 500:
        flash("Nội dung phải có từ 1 đến 500 ký tự.", "error")
        return redirect(url_for("content"))
    account = db.session.get(ThreadsAccount, account_id) if account_id else None
    if not account or account.status != "connected":
        flash("Hãy chọn tài khoản Threads đã kết nối.", "error")
        return redirect(url_for("content"))
    if task_type == "reply" and not target_id:
        flash("Cần nhập ID bài viết/bình luận Threads muốn phản hồi.", "error")
        return redirect(url_for("content"))
    scheduled_at = None
    schedule_value = request.form.get("scheduled_at", "").strip()
    if schedule_value:
        try:
            local_dt = datetime.fromisoformat(schedule_value).replace(tzinfo=ZoneInfo("Asia/Ho_Chi_Minh"))
            scheduled_at = local_dt.astimezone(timezone.utc)
            if scheduled_at <= now():
                raise ValueError("Lịch phải ở thời điểm tương lai.")
        except Exception:
            flash("Thời gian lên lịch không hợp lệ hoặc đã qua.", "error")
            return redirect(url_for("content"))
    settings_obj = get_settings()
    task = Task(source="manual", target_id=target_id or "own_profile", target_url=target_url,
                target_text="Bài đăng mới trên tài khoản" if task_type == "publish" else "Phản hồi ID: " + target_id,
                content=content_text, status="needs_approval" if settings_obj.require_approval else "approved",
                account_id=account.id, task_type=task_type, scheduled_at=scheduled_at)
    db.session.add(task)
    log_event("Tạo lịch nội dung" if scheduled_at else "Tạo nội dung",
              f"{task_type} · tài khoản @{account.username or account.label}" +
              (f" · chạy lúc {scheduled_at.isoformat()}" if scheduled_at else ""),
              account_id=account.id)
    db.session.commit()
    flash("Đã lưu tác vụ. " + ("Đang chờ Admin duyệt." if settings_obj.require_approval else "Đã vào hàng đợi; worker cần hoạt động để thực thi."), "success")
    return redirect(url_for("history"))

@app.get("/history")
@login_required
def history():
    query = Task.query.order_by(Task.created_at.desc())
    status_filter = request.args.get("status", "").strip()
    type_filter = request.args.get("type", "").strip()
    if status_filter:
        query = query.filter_by(status=status_filter)
    if type_filter in ("publish", "reply", "comment"):
        query = query.filter_by(task_type=type_filter)
    return render_template("history.html", tasks=query.limit(300).all(),
                           status_filter=status_filter, type_filter=type_filter)

@app.post("/history/task/<int:task_id>/cancel")
@login_required
def cancel_task(task_id):
    task = db.get_or_404(Task, task_id)
    if task.status not in ("needs_approval", "approved", "waiting_account", "failed"):
        flash("Tác vụ này không còn ở trạng thái có thể hủy.", "error")
        return redirect(url_for("history"))
    task.status = "canceled"
    task.last_error = ""
    log_event("Đã hủy tác vụ", f"Task #{task.id}", "warning", task.account_id, task.id)
    db.session.commit()
    flash("Đã hủy tác vụ; worker sẽ bỏ qua tác vụ này.", "success")
    return redirect(url_for("history"))


@app.post("/history/task/<int:task_id>/retry")
@login_required
def retry_task(task_id):
    task = db.get_or_404(Task, task_id)
    if task.status not in ("failed", "waiting_account"):
        flash("Chỉ có thể đưa tác vụ lỗi hoặc đang chờ tài khoản trở lại hàng đợi.", "error")
        return redirect(url_for("history"))
    task.status = "needs_approval"
    task.last_error = ""
    task.scheduled_at = None
    log_event("Đưa tác vụ lỗi về chờ duyệt", f"Task #{task.id}", "warning", task.account_id, task.id)
    db.session.commit()
    flash("Đã đưa tác vụ về danh sách chờ duyệt để kiểm tra trước khi gửi lại.", "success")
    return redirect(url_for("history"))


@app.post("/content/template")
@login_required
def add_template():
    title=request.form.get("title","").strip(); body=request.form.get("body","").strip()
    if title and body:
        db.session.add(CommentTemplate(title=title, body=body, topic=request.form.get("topic",""),
                                       created_by=current_user.id, approved=not get_settings().require_approval))
        db.session.commit(); flash("Đã lưu mẫu. " + ("Mẫu đang chờ Admin duyệt." if get_settings().require_approval else "Mẫu đã được tự duyệt theo cài đặt."), "success")
    return redirect(url_for("content"))

@app.route("/review")
@login_required
def review():
    return render_template("review.html", tasks=Task.query.filter_by(status="needs_approval").order_by(Task.created_at.desc()).all(),
                           templates=CommentTemplate.query.filter_by(approved=False).all())

@app.post("/review/task/<int:task_id>/edit")
@login_required
def edit_review_task(task_id):
    task = db.get_or_404(Task, task_id)
    if task.status != "needs_approval":
        flash("Chỉ có thể sửa nội dung khi tác vụ đang chờ duyệt.", "error")
        return redirect(url_for("review"))
    content_text = request.form.get("content", "").strip()
    if not content_text or len(content_text) > 500:
        flash("Nội dung bình luận phải có từ 1 đến 500 ký tự.", "error")
        return redirect(url_for("review"))
    task.content = content_text
    log_event("Sửa nội dung chờ duyệt", f"Task #{task.id}", account_id=task.account_id, task_id=task.id)
    db.session.commit()
    flash("Đã lưu nội dung chỉnh sửa.", "success")
    return redirect(url_for("review"))


@app.post("/review/task/<int:task_id>/<action>")
@login_required
def review_task(task_id, action):
    t=db.get_or_404(Task,task_id)
    if action == "approve":
        t.status="approved"; log_event("Duyệt tác vụ", f"Task #{t.id}", task_id=t.id)
    elif action == "reject":
        t.status="rejected"; log_event("Từ chối tác vụ", f"Task #{t.id}", "warning", task_id=t.id)
    db.session.commit(); return redirect(url_for("review"))

@app.post("/review/template/<int:template_id>/<action>")
@login_required
def review_template(template_id, action):
    t=db.get_or_404(CommentTemplate,template_id)
    t.approved = action == "approve"
    db.session.commit(); return redirect(url_for("review"))

@app.route("/admins", methods=["GET","POST"])
@login_required
@owner_required
def admins():
    if request.method == "POST":
        username=request.form.get("username","").strip()
        password=request.form.get("password","")
        if username and len(password) >= 12 and not User.query.filter_by(username=username).first():
            u=User(username=username, role="admin"); u.set_password(password); db.session.add(u); db.session.commit()
            flash("Đã tạo Admin.", "success")
        else:
            flash("Tên đăng nhập phải mới và mật khẩu tối thiểu 12 ký tự.", "error")
        return redirect(url_for("admins"))
    return render_template("admins.html", users=User.query.order_by(User.id).all())

@app.route("/logs")
@login_required
def logs():
    return render_template("logs.html", logs=EventLog.query.order_by(EventLog.created_at.desc()).limit(200).all())

@app.get("/health")
def health():
    try:
        from sqlalchemy import text
        db.session.execute(text("SELECT 1"))
        return {"status": "ok", "database": "ok", "service": "threads-auto-pro-v1"}, 200
    except Exception:
        db.session.rollback()
        return {"status": "degraded", "database": "unavailable", "service": "threads-auto-pro-v1"}, 503

def bootstrap():
    db.create_all()
    # Lightweight forward-compatible migration for databases created by earlier MVP ZIPs.
    from sqlalchemy import inspect, text
    inspector = inspect(db.engine)
    settings_cols = {c["name"] for c in inspector.get_columns("settings")}
    if "auto_reply_enabled" not in settings_cols:
        with db.engine.begin() as conn:
            conn.execute(text("ALTER TABLE settings ADD COLUMN auto_reply_enabled BOOLEAN NOT NULL DEFAULT FALSE"))
    if "max_daily_comments" not in settings_cols:
        with db.engine.begin() as conn:
            conn.execute(text("ALTER TABLE settings ADD COLUMN max_daily_comments INTEGER NOT NULL DEFAULT 1000"))
    if "comment_interval_seconds" not in settings_cols:
        with db.engine.begin() as conn:
            conn.execute(text("ALTER TABLE settings ADD COLUMN comment_interval_seconds INTEGER NOT NULL DEFAULT 1800"))
    account_cols = {c["name"] for c in inspector.get_columns("threads_account")}
    if "token_expires_at" not in account_cols:
        with db.engine.begin() as conn:
            conn.execute(text("ALTER TABLE threads_account ADD COLUMN token_expires_at TIMESTAMP WITH TIME ZONE NULL"))
    task_cols = {c["name"] for c in inspector.get_columns("task")}
    with db.engine.begin() as conn:
        if "task_type" not in task_cols:
            conn.execute(text("ALTER TABLE task ADD COLUMN task_type VARCHAR(20) NOT NULL DEFAULT 'comment'"))
        if "sent_at" not in task_cols:
            conn.execute(text("ALTER TABLE task ADD COLUMN sent_at TIMESTAMP NULL"))
        if "scheduled_at" not in task_cols:
            conn.execute(text("ALTER TABLE task ADD COLUMN scheduled_at TIMESTAMP WITH TIME ZONE NULL"))
        if "published_media_id" not in task_cols:
            conn.execute(text("ALTER TABLE task ADD COLUMN published_media_id VARCHAR(160) NOT NULL DEFAULT ''"))
        if "result_url" not in task_cols:
            conn.execute(text("ALTER TABLE task ADD COLUMN result_url VARCHAR(500) NOT NULL DEFAULT ''"))
    if not User.query.filter_by(role="owner").first():
        username=os.getenv("OWNER_USERNAME","owner")
        password=os.getenv("OWNER_PASSWORD","")
        if len(password) >= 12:
            u=User(username=username, role="owner"); u.set_password(password); db.session.add(u)
        else:
            print("WARNING: Set OWNER_PASSWORD to at least 12 characters before first production boot.")
    get_settings()
    db.session.commit()

with app.app_context():
    bootstrap()

def start_embedded_scheduler():
    """Run the queue inside the existing single-instance web service; no paid worker required."""
    if os.getenv("ENABLE_EMBEDDED_SCHEDULER", "true").lower() != "true":
        return
    if app.extensions.get("threads_scheduler"):
        return
    try:
        from apscheduler.schedulers.background import BackgroundScheduler
        import time
        def scan_when_due():
            with app.app_context():
                settings_obj = Settings.query.first()
                if not settings_obj or not settings_obj.continuous_enabled:
                    return
                interval = max(60, min(3600, int(settings_obj.scan_interval_seconds or 600)))
                now_mono = time.monotonic()
                last = app.extensions.get("threads_last_scan_monotonic", 0)
                if now_mono - last < interval:
                    return
                app.extensions["threads_last_scan_monotonic"] = now_mono
                from worker import process_scan
                process_scan()
        scheduler = BackgroundScheduler(timezone="UTC", daemon=True)
        scheduler.add_job(scan_when_due, "interval", seconds=60, id="threads-queue-scan",
                          max_instances=1, coalesce=True, misfire_grace_time=60)
        scheduler.start()
        app.extensions["threads_scheduler"] = scheduler
        app.logger.info("Embedded Threads scheduler started (single web instance).")
    except Exception as exc:
        app.logger.error("Embedded Threads scheduler could not start (%s)", type(exc).__name__)

start_embedded_scheduler()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT",5000)), debug=False)
