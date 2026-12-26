import os, secrets
from datetime import datetime, timezone
from functools import wraps
from flask import Flask, render_template, request, redirect, url_for, flash, abort, session, session
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, logout_user, login_required, current_user
from flask_wtf.csrf import CSRFProtect
from werkzeug.security import generate_password_hash, check_password_hash
from dotenv import load_dotenv
from cryptography.fernet import Fernet
import requests

load_dotenv()
app = Flask(__name__)
app.config["SECRET_KEY"] = os.getenv("SECRET_KEY", "dev-only-change-me")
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

@app.get("/accounts/<int:account_id>/connect")
@login_required
def connect_threads_account(account_id):
    account = db.get_or_404(ThreadsAccount, account_id)
    app_id = os.getenv("META_APP_ID", "").strip()
    redirect_uri = os.getenv("META_REDIRECT_URI", "https://spam2-v1.onrender.com/auth/meta/callback").strip()
    if not app_id:
        flash("Thiếu META_APP_ID trong Environment của Render.", "error")
        return redirect(url_for("accounts"))
    state = secrets.token_urlsafe(32)
    session["threads_oauth_state"] = state
    session["threads_oauth_account_id"] = account.id
    scopes = os.getenv("META_SCOPES", "threads_basic,threads_read_replies,threads_manage_replies")
    from urllib.parse import urlencode
    params = urlencode({"client_id": app_id, "redirect_uri": redirect_uri,
                        "scope": scopes, "response_type": "code", "state": state})
    return redirect("https://threads.net/oauth/authorize?" + params)


@app.get("/auth/meta/callback")
@login_required
def meta_oauth_callback():
    error = request.args.get("error_description") or request.args.get("error")
    if error:
        flash("Bạn chưa cấp quyền Threads: " + error[:240], "error")
        return redirect(url_for("accounts"))
    code = request.args.get("code", "").strip()
    returned_state = request.args.get("state", "")
    expected_state = session.pop("threads_oauth_state", None)
    account_id = session.pop("threads_oauth_account_id", None)
    if not code or not expected_state or not secrets.compare_digest(returned_state, expected_state):
        flash("OAuth không hợp lệ hoặc đã hết phiên. Vui lòng thử kết nối lại.", "error")
        return redirect(url_for("accounts"))
    account = db.session.get(ThreadsAccount, account_id) if account_id else None
    app_id = os.getenv("META_APP_ID", "").strip()
    app_secret = os.getenv("META_APP_SECRET", "").strip()
    redirect_uri = os.getenv("META_REDIRECT_URI", "https://spam2-v1.onrender.com/auth/meta/callback").strip()
    if not account or not app_id or not app_secret:
        flash("Thiếu tài khoản hoặc cấu hình META_APP_ID/META_APP_SECRET trên Render.", "error")
        return redirect(url_for("accounts"))
    try:
        token_response = requests.post("https://graph.threads.net/oauth/access_token",
            data={"client_id": app_id, "client_secret": app_secret,
                  "grant_type": "authorization_code", "redirect_uri": redirect_uri, "code": code},
            timeout=20)
        token_response.raise_for_status()
        token_data = token_response.json()
        short_token = token_data.get("access_token")
        user_id = str(token_data.get("user_id", ""))
        if not short_token or not user_id:
            raise RuntimeError("Meta không trả về access token hoặc user ID.")
        long_response = requests.get("https://graph.threads.net/access_token",
            params={"grant_type": "th_exchange_token", "client_secret": app_secret,
                    "access_token": short_token}, timeout=20)
        long_response.raise_for_status()
        long_data = long_response.json()
        access_token = long_data.get("access_token") or short_token
        profile_response = requests.get("https://graph.threads.net/v1.0/me",
            params={"fields": "id,username", "access_token": access_token}, timeout=20)
        profile_response.raise_for_status()
        profile = profile_response.json()
        account.encrypted_token = encrypt_token(access_token)
        account.threads_user_id = str(profile.get("id") or user_id)
        account.username = profile.get("username") or account.username
        account.status = "connected"
        account.last_error = ""
        log_event("Kết nối Threads thành công", account.username or account.label, account_id=account.id)
        db.session.commit()
        flash("Đã kết nối Threads thành công và lưu token an toàn.", "success")
    except Exception as exc:
        db.session.rollback()
        account = db.session.get(ThreadsAccount, account_id)
        if account:
            account.status = "connection_error"
            account.last_error = str(exc)[:500]
            db.session.commit()
        app.logger.exception("Threads OAuth callback failed")
        flash("Kết nối Threads chưa thành công. Kiểm tra quyền, Redirect URI và cấu hình Meta trên Render.", "error")
    return redirect(url_for("accounts"))


@app.get("/accounts/<int:account_id>/connect")
@login_required
def connect_meta(account_id):
    account = db.get_or_404(ThreadsAccount, account_id)
    app_id = os.getenv("META_APP_ID", "").strip()
    redirect_uri = os.getenv("META_REDIRECT_URI", "").strip()
    if not app_id or not redirect_uri:
        flash("Thiếu META_APP_ID hoặc META_REDIRECT_URI trong Render Environment.", "error")
        return redirect(url_for("accounts"))
    state = secrets.token_urlsafe(32)
    session["meta_oauth_state"] = state
    session["meta_oauth_account_id"] = account.id
    from urllib.parse import urlencode
    params = {
        "client_id": app_id,
        "redirect_uri": redirect_uri,
        "scope": "threads_basic,threads_content_publish,threads_read_replies,threads_manage_replies",
        "response_type": "code",
        "state": state,
    }
    return redirect("https://threads.net/oauth/authorize?" + urlencode(params))


@app.get("/auth/meta/callback")
def meta_callback():
    expected_state = session.pop("meta_oauth_state", None)
    account_id = session.pop("meta_oauth_account_id", None)
    returned_state = request.args.get("state", "")
    if not expected_state or not returned_state or not secrets.compare_digest(expected_state, returned_state):
        flash("Phiên kết nối Meta không hợp lệ hoặc đã hết hạn. Hãy thử kết nối lại.", "error")
        return redirect(url_for("accounts") if current_user.is_authenticated else url_for("login"))
    if request.args.get("error"):
        flash("Bạn đã từ chối hoặc Meta không cấp quyền kết nối.", "error")
        return redirect(url_for("accounts") if current_user.is_authenticated else url_for("login"))
    code = request.args.get("code", "")
    if not code or not account_id:
        flash("Meta không trả về mã xác thực hoặc hồ sơ tài khoản.", "error")
        return redirect(url_for("accounts") if current_user.is_authenticated else url_for("login"))

    app_id = os.getenv("META_APP_ID", "").strip()
    app_secret = os.getenv("META_APP_SECRET", "").strip()
    redirect_uri = os.getenv("META_REDIRECT_URI", "").strip()
    if not all((app_id, app_secret, redirect_uri)):
        flash("Thiếu cấu hình OAuth Meta trên máy chủ.", "error")
        return redirect(url_for("accounts") if current_user.is_authenticated else url_for("login"))

    try:
        import requests
        token_response = requests.post(
            "https://graph.threads.net/oauth/access_token",
            data={
                "client_id": app_id,
                "client_secret": app_secret,
                "grant_type": "authorization_code",
                "redirect_uri": redirect_uri,
                "code": code,
            },
            timeout=20,
        )
        token_response.raise_for_status()
        short_token_data = token_response.json()
        short_token = short_token_data.get("access_token")
        if not short_token:
            raise RuntimeError("Meta không trả về access token.")

        long_response = requests.get(
            "https://graph.threads.net/access_token",
            params={
                "grant_type": "th_exchange_token",
                "client_secret": app_secret,
                "access_token": short_token,
            },
            timeout=20,
        )
        long_response.raise_for_status()
        long_token_data = long_response.json()
        access_token = long_token_data.get("access_token")
        if not access_token:
            raise RuntimeError("Không đổi được token dài hạn từ Meta.")

        profile_response = requests.get(
            "https://graph.threads.net/v1.0/me",
            params={"fields": "id,username", "access_token": access_token},
            timeout=20,
        )
        profile_response.raise_for_status()
        profile = profile_response.json()
        threads_user_id = str(profile.get("id") or short_token_data.get("user_id") or "")
        if not threads_user_id:
            raise RuntimeError("Không lấy được Threads user ID.")
        account = db.get_or_404(ThreadsAccount, int(account_id))
        account.encrypted_token = encrypt_token(access_token)
        account.threads_user_id = threads_user_id
        account.username = profile.get("username") or account.username
        account.status = "connected"
        account.last_error = ""
        expires_in = int(long_token_data.get("expires_in") or 0)
        account.token_expires_at = datetime.fromtimestamp(
            now().timestamp() + expires_in, tz=timezone.utc
        ) if expires_in > 0 else None
        log_event("Đã kết nối Threads OAuth", account.username or account.label, account_id=account.id)
        db.session.commit()
        flash("Đã kết nối Threads thành công. Hãy kiểm tra quyền được cấp trước khi bật tác vụ.", "success")
    except Exception as exc:
        db.session.rollback()
        app.logger.exception("Threads OAuth callback failed")
        flash("Kết nối Threads thất bại. Kiểm tra cấu hình Meta, Redirect URI và quyền ứng dụng rồi thử lại.", "error")
    return redirect(url_for("accounts") if current_user.is_authenticated else url_for("login"))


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
                           templates=CommentTemplate.query.order_by(CommentTemplate.id.desc()).all())

@app.post("/content/template")
@login_required
def add_template():
    title=request.form.get("title","").strip(); body=request.form.get("body","").strip()
    if title and body:
        db.session.add(CommentTemplate(title=title, body=body, topic=request.form.get("topic",""),
                                       created_by=current_user.id, approved=not get_settings().require_approval))
        db.session.commit(); flash("Đã lưu mẫu ở trạng thái chờ duyệt.", "success")
    return redirect(url_for("content"))

@app.route("/review")
@login_required
def review():
    return render_template("review.html", tasks=Task.query.filter_by(status="needs_approval").order_by(Task.created_at.desc()).all(),
                           templates=CommentTemplate.query.filter_by(approved=False).all())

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
    return {"status":"ok","service":"threads-auto-pro-v1"}

def bootstrap():
    db.create_all()
    # Lightweight forward-compatible migration for databases created by earlier MVP ZIPs.
    from sqlalchemy import inspect, text
    inspector = inspect(db.engine)
    settings_cols = {c["name"] for c in inspector.get_columns("settings")}
    if "max_daily_comments" not in settings_cols:
        with db.engine.begin() as conn:
            conn.execute(text("ALTER TABLE settings ADD COLUMN max_daily_comments INTEGER NOT NULL DEFAULT 1000"))
    if "comment_interval_seconds" not in settings_cols:
        with db.engine.begin() as conn:
            conn.execute(text("ALTER TABLE settings ADD COLUMN comment_interval_seconds INTEGER NOT NULL DEFAULT 1800"))
    account_cols = {c["name"] for c in inspector.get_columns("threads_account")}\n    if "token_expires_at" not in account_cols:\n        with db.engine.begin() as conn:\n            conn.execute(text("ALTER TABLE threads_account ADD COLUMN token_expires_at TIMESTAMP NULL"))\n    task_cols = {c["name"] for c in inspector.get_columns("task")}
    with db.engine.begin() as conn:
        if "task_type" not in task_cols:
            conn.execute(text("ALTER TABLE task ADD COLUMN task_type VARCHAR(20) NOT NULL DEFAULT 'comment'"))
        if "sent_at" not in task_cols:
            conn.execute(text("ALTER TABLE task ADD COLUMN sent_at TIMESTAMP NULL"))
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

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT",5000)), debug=False)
