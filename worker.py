"""
Threads scheduler/worker.
- Publishes user-authored posts and approved replies through the official Threads API.
- Auto-replies only to incoming replies under the connected user's own Threads posts.
- Never searches or mass-comments arbitrary public posts.
"""
import os, signal, time
from datetime import datetime, timezone, timedelta
import requests
from sqlalchemy import or_
from app import app, db, Settings, Task, ThreadsAccount, EventLog, CommentTemplate, Keyword, decrypt_token, graph_url

def event(name, details="", level="info", account_id=None, task_id=None):
    db.session.add(EventLog(event=name, details=details, level=level, account_id=account_id, task_id=task_id))

def api_get(path, token, params=None):
    p = dict(params or {})
    p["access_token"] = token
    response = requests.get(graph_url(path), params=p, timeout=25)
    response.raise_for_status()
    return response.json()

def api_post(path, token, params):
    p = dict(params)
    p["access_token"] = token
    response = requests.post(graph_url(path), params=p, timeout=30)
    response.raise_for_status()
    return response.json()

def collect_incoming_replies(settings):
    """Create one queued reply per new incoming comment on our own posts."""
    accounts = ThreadsAccount.query.filter_by(status="connected").all()
    templates = CommentTemplate.query.filter_by(enabled=True, approved=True).order_by(CommentTemplate.id.asc()).all()
    if not templates:
        return
    for account in accounts:
        try:
            token = decrypt_token(account.encrypted_token)
            posts_data = api_get(f"{account.threads_user_id}/threads", token,
                                 {"fields":"id,text,permalink,timestamp", "limit":25})
            for post in posts_data.get("data", []):
                post_id = str(post.get("id") or "")
                if not post_id:
                    continue
                replies_data = api_get(f"{post_id}/replies", token,
                                       {"fields":"id,text,username,is_reply_owned_by_me,root_post", "limit":50})
                for incoming in replies_data.get("data", []):
                    reply_id = str(incoming.get("id") or "")
                    if not reply_id or incoming.get("is_reply_owned_by_me"):
                        continue
                    exists = Task.query.filter_by(task_type="reply", target_id=reply_id).first()
                    if exists:
                        continue
                    template = templates[Task.query.filter_by(task_type="reply").count() % len(templates)]
                    task = Task(source="auto_reply", target_id=reply_id,
                                target_url=post.get("permalink") or "",
                                target_text=(incoming.get("username") or "Người dùng") + ": " + (incoming.get("text") or "")[:400],
                                content=template.body, status="needs_approval" if settings.require_approval else "approved",
                                account_id=account.id, task_type="reply")
                    db.session.add(task)
                    event("Phát hiện bình luận mới", f"Đã tạo phản hồi chờ xử lý cho bài {post_id}.",
                          account_id=account.id)
            db.session.commit()
        except Exception as exc:
            db.session.rollback()
            event("Không đọc được bình luận Threads", f"Tài khoản @{account.username}: {type(exc).__name__}",
                  "warning", account.id)
            db.session.commit()

def collect_keyword_posts(settings):
    """Discover public posts only for user-configured keywords; every result stays in manual review."""
    if not getattr(settings, "keyword_source_enabled", False):
        return
    keywords = Keyword.query.filter_by(enabled=True).order_by(Keyword.id.asc()).all()
    templates = CommentTemplate.query.filter_by(enabled=True, approved=True).order_by(CommentTemplate.id.asc()).all()
    if not keywords or not templates:
        return
    max_new = max(1, min(5, int(settings.max_tasks_per_scan or 5)))
    created_count = 0
    accounts = ThreadsAccount.query.filter_by(status="connected").all()
    for account in accounts:
        if created_count >= max_new:
            break
        try:
            token = decrypt_token(account.encrypted_token)
            for keyword in keywords:
                if created_count >= max_new:
                    break
                data = api_get("keyword_search", token, {
                    "q": keyword.phrase,
                    "search_type": "RECENT",
                    "search_mode": "KEYWORD",
                    "limit": 25,
                    "fields": "id,text,permalink,timestamp,username"
                })
                for post in data.get("data", []):
                    if created_count >= max_new:
                        break
                    post_id = str(post.get("id") or "")
                    if not post_id:
                        continue
                    if str(post.get("username") or "").lower() == str(account.username or "").lower():
                        continue
                    exists = Task.query.filter_by(source="keyword_search", target_id=post_id).first()
                    if exists:
                        continue
                    template = templates[created_count % len(templates)]
                    task = Task(
                        source="keyword_search",
                        target_id=post_id,
                        target_url=post.get("permalink") or "",
                        target_text="@" + (post.get("username") or "unknown") + ": " + (post.get("text") or "")[:400],
                        content=template.body,
                        status="needs_approval",
                        account_id=account.id,
                        task_type="reply"
                    )
                    db.session.add(task)
                    event("Tìm thấy bài viết công khai theo từ khóa",
                          f"Từ khóa: {keyword.phrase}; bài viết: {post_id}. Đang chờ Admin duyệt.",
                          account_id=account.id)
                    created_count += 1
            db.session.commit()
        except requests.HTTPError as exc:
            db.session.rollback()
            status_code = exc.response.status_code if exc.response is not None else 0
            event("Không thể tìm bài viết theo từ khóa",
                  f"Meta API HTTP {status_code}; cần quyền threads_keyword_search và App Review nếu Meta yêu cầu.",
                  "warning", account.id)
            db.session.commit()
        except Exception as exc:
            db.session.rollback()
            event("Lỗi tìm bài viết theo từ khóa", type(exc).__name__, "warning", account.id)
            db.session.commit()


def publish_task(task, account):
    token = decrypt_token(account.encrypted_token)
    if task.task_type == "publish":
        created = api_post(f"{account.threads_user_id}/threads", token,
                           {"media_type":"TEXT", "text":task.content})
    elif task.task_type == "reply":
        if not task.target_id or task.target_id == "own_profile":
            raise RuntimeError("Thiếu ID bài viết/bình luận cần phản hồi.")
        created = api_post(f"{account.threads_user_id}/threads", token,
                           {"media_type":"TEXT", "text":task.content, "reply_to_id":task.target_id})
    else:
        raise RuntimeError("Loại tác vụ không được hỗ trợ.")
    creation_id = str(created.get("id") or "")
    if not creation_id:
        raise RuntimeError("Meta không trả về ID container.")
    published = api_post(f"{account.threads_user_id}/threads_publish", token,
                         {"creation_id":creation_id})
    media_id = str(published.get("id") or "")
    if not media_id:
        raise RuntimeError("Meta không trả về ID bài đã đăng.")
    permalink = ""
    try:
        media = api_get(media_id, token, {"fields":"id,permalink"})
        permalink = media.get("permalink") or ""
    except Exception:
        pass
    task.published_media_id = media_id
    task.result_url = permalink
    task.status = "sent"
    task.sent_at = datetime.now(timezone.utc)
    task.last_error = ""
    event("Đã đăng nội dung Threads" if task.task_type == "publish" else "Đã gửi phản hồi Threads",
          f"Task #{task.id} · media {media_id}", account_id=account.id, task_id=task.id)

def process_scan():
    settings = Settings.query.first()
    if not settings or not settings.auto_enabled:
        return
    if not settings.require_approval:
        pending = Task.query.filter_by(status="needs_approval").filter(Task.source != "keyword_search").filter(Task.task_type.in_(["publish","reply"])).limit(100).all()
        for item in pending:
            item.status = "approved"
            event("Tự động duyệt tác vụ", f"Task #{item.id} theo cài đặt Admin", task_id=item.id)
        if pending:
            db.session.commit()
    if getattr(settings, "auto_reply_enabled", False):
        collect_incoming_replies(settings)
    collect_keyword_posts(settings)
    today = datetime.now(timezone.utc).date()
    sent_today = Task.query.filter(Task.status=="sent", Task.sent_at.isnot(None)).all()
    used_today = sum(1 for item in sent_today if item.sent_at.date() == today)
    remaining = max(0, int(settings.max_daily_comments or 1000) - used_today)
    if remaining <= 0:
        event("Đạt giới hạn tác vụ trong ngày", f"Đã dùng {used_today}/{settings.max_daily_comments}; hàng đợi được giữ lại.", "warning")
        db.session.commit()
        return
    last_sent = Task.query.filter_by(status="sent").filter(Task.sent_at.isnot(None)).order_by(Task.sent_at.desc()).first()
    if last_sent and last_sent.sent_at:
        elapsed = (datetime.now(timezone.utc) - last_sent.sent_at.replace(tzinfo=timezone.utc) if last_sent.sent_at.tzinfo is None else datetime.now(timezone.utc) - last_sent.sent_at).total_seconds()
        if elapsed < max(300, int(settings.comment_interval_seconds or 1800)):
            return
    due = datetime.now(timezone.utc)
    candidates = Task.query.filter(Task.status=="approved", Task.task_type.in_(["publish","reply"]),
                                   or_(Task.scheduled_at.is_(None), Task.scheduled_at <= due))
    task = candidates.order_by(Task.created_at.asc()).first()
    if not task:
        return
    account = db.session.get(ThreadsAccount, task.account_id) if task.account_id else None
    if not account or account.status != "connected":
        task.status = "waiting_account"
        task.last_error = "Tài khoản chưa kết nối hoặc không còn hoạt động."
        event("Chờ tài khoản hợp lệ", task.last_error, "warning", task_id=task.id)
        db.session.commit()
        return
    try:
        publish_task(task, account)
        db.session.commit()
    except requests.HTTPError as exc:
        status_code = exc.response.status_code if exc.response is not None else 0
        task.status = "failed"
        task.last_error = f"Meta API từ chối tác vụ (HTTP {status_code}). Kiểm tra quyền, ID đích và giới hạn Meta."
        event("Gửi Threads thất bại", task.last_error, "warning", account.id, task.id)
        db.session.commit()
    except Exception as exc:
        task.status = "failed"
        task.last_error = f"Tác vụ chưa gửi được: {type(exc).__name__}. Kiểm tra cấu hình và quyền API."
        event("Gửi Threads thất bại", task.last_error, "warning", account.id, task.id)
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
    print("THREADS AUTO PRO worker started")
    while not stopping:
        wait_seconds = fallback_interval
        try:
            with app.app_context():
                settings = Settings.query.first()
                if settings:
                    wait_seconds = max(60, min(3600, int(settings.scan_interval_seconds or fallback_interval)))
                    if settings.continuous_enabled:
                        process_scan()
        except Exception as exc:
            print("worker error:", type(exc).__name__)
        deadline = time.monotonic() + wait_seconds
        while not stopping and time.monotonic() < deadline:
            time.sleep(min(5, max(0, deadline - time.monotonic())))
    print("THREADS AUTO PRO worker stopped cleanly")

if __name__ == "__main__":
    main()
