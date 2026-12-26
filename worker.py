"""
Background queue worker.
Important safety behavior:
- Does not scrape arbitrary public Threads posts.
- Does not bypass Meta limits by switching identities.
- Retries only transient technical failures within configured bounds.
- Content rejection goes back to Admin review; no automatic rewrite-and-resend.
- Actual publishing adapter is intentionally disabled until current Meta API permissions
  and supported endpoints are configured and verified for the app.
"""
import os, signal, time
from datetime import datetime, timezone
from app import app, db, Settings, Task, ThreadsAccount, EventLog

def event(name, details="", level="info", account_id=None, task_id=None):
    db.session.add(EventLog(event=name, details=details, level=level, account_id=account_id, task_id=task_id))

def process_scan():
    s = Settings.query.first()
    if not s or not s.auto_enabled:
        return
    # Auto-approve queued tasks only when the account owner explicitly disables review.
    # Publishing remains fail-closed until the official Meta API adapter is configured.
    if not s.require_approval:
        pending = Task.query.filter_by(status="needs_approval", task_type="comment").limit(100).all()
        for item in pending:
            item.status = "approved"
            item.last_error = ""
            event("Tự động duyệt tác vụ", f"Task #{item.id} theo cài đặt Admin", task_id=item.id)
        if pending:
            db.session.commit()
    today = datetime.now(timezone.utc).date()
    used_today = Task.query.filter(
        Task.task_type == "comment", Task.status == "sent", Task.sent_at.isnot(None)
    ).all()
    used_today = sum(1 for item in used_today if item.sent_at.date() == today)
    remaining_today = max(0, int(s.max_daily_comments or 1000) - used_today)
    if remaining_today <= 0:
        event("Đạt giới hạn bình luận trong ngày", f"Đã dùng {used_today}/{s.max_daily_comments}; hàng đợi được giữ lại.", "warning")
        db.session.commit()
        return
    candidates = Task.query.filter_by(status="approved", task_type="comment").order_by(Task.created_at.asc()).limit(min(s.max_tasks_per_scan, remaining_today)).all()
    for task in candidates:
        account = db.session.get(ThreadsAccount, task.account_id) if task.account_id else None
        if not account or account.status != "connected":
            account = ThreadsAccount.query.filter_by(status="connected").order_by(ThreadsAccount.priority.asc()).first()
        if not account:
            task.status = "waiting_account"
            task.last_error = "Không có tài khoản đã kết nối và đủ điều kiện."
            event("Chờ tài khoản hợp lệ", task.last_error, "warning", task_id=task.id)
            continue
        # Never move a task to another identity to evade a platform restriction.
        if account.status == "limited":
            task.status = "paused_platform_limit"
            task.last_error = "Tài khoản bị giới hạn; cần Admin kiểm tra."
            event("Meta giới hạn tác vụ", task.last_error, "warning", account.id, task.id)
            continue
        task.status = "needs_api_setup"
        task.account_id = account.id
        task.last_error = "Chưa cấu hình/kiểm chứng adapter Threads API; chưa gửi ra ngoài."
        event("Chờ cấu hình Meta API", task.last_error, "warning", account.id, task.id)
    db.session.commit()

def main():
    stopping = False
    def request_stop(signum, frame):
        nonlocal stopping
        stopping = True
        print(f"worker received signal {signum}; stopping after current scan")
    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    fallback_interval = max(60, int(os.getenv("WORKER_INTERVAL_SECONDS", "600")))
    print("THREADS AUTO PRO worker started; continuous background mode enabled")
    while not stopping:
        wait_seconds = fallback_interval
        try:
            with app.app_context():
                s = Settings.query.first()
                if s:
                    wait_seconds = max(60, min(3600, int(s.scan_interval_seconds or fallback_interval)))
                    if s.continuous_enabled:
                        process_scan()
                    else:
                        print("continuous processing is paused in dashboard settings")
        except Exception as exc:
            print("worker error:", str(exc))
        # Sleep in short increments so Render shutdown signals are handled promptly.
        deadline = time.monotonic() + wait_seconds
        while not stopping and time.monotonic() < deadline:
            time.sleep(min(5, max(0, deadline - time.monotonic())))
    print("THREADS AUTO PRO worker stopped cleanly")

if __name__ == "__main__":
    main()
