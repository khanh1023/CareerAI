import hmac
import os
import re
import secrets
from datetime import date, timedelta
from functools import wraps
from pathlib import Path
from urllib.parse import urlsplit

import click
from flask import Flask, abort, flash, g, redirect, render_template, request, session, url_for
from sqlalchemy.exc import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash

from assistant_chat import calculate_reply, career_question, cv_question, cv_reply, general_reply, local_time_reply, public_knowledge
from catalog import load_catalog
from models import Application, Career, Content, Job, Saved, User, db
from services import answer, normalize, parse_cv, rank as rank_entries, split_skills

ROOT = Path(__file__).resolve().parent
FIELDS = dict(major="Nhóm ngành", year="Năm học", location="Địa điểm", skills="Kỹ năng",
              projects="Dự án", experience="Kinh nghiệm", goal="Mục tiêu nghề nghiệp")
KINDS = ("Thực tập", "Bán thời gian", "Toàn thời gian")
STATUSES = dict(sent="Đã gửi", review="Đang xem xét", interview="Phỏng vấn", accepted="Được nhận",
                rejected="Chưa phù hợp", withdrawn="Đã rút đơn")
JOB_STATUS = dict(pending="Chờ duyệt", open="Đang tuyển", closed="Đã đóng")
TRANSITIONS = {"sent": ("review", "interview", "accepted", "rejected"),
               "review": ("interview", "accepted", "rejected"), "interview": ("accepted", "rejected")}


def create_app(settings=None):
    app = Flask(__name__)
    is_vercel = os.getenv("VERCEL") == "1"
    database_url = os.getenv("DATABASE_URL") or os.getenv("POSTGRES_URL")
    secret = os.getenv("CAREERAI_SECRET")
    if is_vercel and (not database_url or database_url.startswith("sqlite") or not secret or len(secret) < 32):
        raise RuntimeError("Cấu hình DATABASE_URL và CAREERAI_SECRET trước khi triển khai.")
    if database_url and database_url.startswith(("postgres://", "postgresql://")):
        database_url = "postgresql+psycopg://" + database_url.split("://", 1)[1]
    app.config.update(
        SECRET_KEY=secret or secrets.token_hex(32),
        SQLALCHEMY_DATABASE_URI=database_url or f"sqlite:///{ROOT / 'careerai.db'}",
        SQLALCHEMY_ENGINE_OPTIONS={"pool_pre_ping": True},
        MAX_CONTENT_LENGTH=4_250_000,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=is_vercel or os.getenv("CAREERAI_HTTPS") == "1",
        DEMO=not is_vercel and os.getenv("CAREERAI_DEMO", "1") == "1",
    )
    app.config.update(settings or {})
    db.init_app(app)
    with app.app_context():
        catalog, needs_seed = load_catalog(is_vercel)
        if needs_seed:
            seed(catalog)

    groups = catalog["GROUPS"]
    locations = catalog["LOCATIONS"]
    riasec = catalog["RIASEC"]
    sources = catalog["SOURCES"]
    vocabulary = sorted({skill for entries in groups.values() for _, _, names in entries
                     for skill in split_skills(names)}, key=str.casefold)

    def rank(profile, entries, careers=False):
        return rank_entries(profile, entries, careers, vocabulary)

    def role(*allowed):
        def decorate(view):
            @wraps(view)
            def check(*args, **kwargs):
                if not g.user:
                    return redirect(url_for("auth"))
                if g.user.role not in allowed:
                    abort(403)
                return view(*args, **kwargs)
            return check
        return decorate

    @app.before_request
    def setup():
        g.user = db.session.get(User, session["uid"]) if "uid" in session else None
        if g.user and not g.user.active:
            g.user = None
            session.clear()
        g.profile = g.user.profile if g.user else {}
        if "csrf" not in session:
            session["csrf"] = secrets.token_urlsafe(24)
        if request.method == "POST" and not hmac.compare_digest(session["csrf"].encode(), request.form.get("csrf", "").encode()):
            abort(400)

    @app.context_processor
    def defaults():
        return dict(groups=groups, locations=locations, kinds=KINDS, statuses=STATUSES, job_status=JOB_STATUS,
                    transitions=TRANSITIONS, fields=FIELDS, csrf=session.get("csrf"), today=date.today(),
                    demo_enabled=app.config["DEMO"], split_skills=split_skills)

    def open_jobs():
        return Job.query.filter(Job.status == "open", Job.deadline >= date.today())

    def saved_ids():
        return {row.job_id for row in Saved.query.filter_by(student_id=g.user.id)} if g.user and g.user.role == "student" else set()

    def update_profile(**values):
        g.user.profile = {**g.profile, **values}
        db.session.commit()

    def content(key, default):
        item = db.session.get(Content, key)
        return item.value if item else default

    def save_content(key, value):
        db.session.merge(Content(key=key, value=value))
        db.session.commit()
        flash("Đã lưu nội dung.", "ok")

    def login(user):
        session.clear()
        session["uid"] = user.id
        return redirect(url_for("home"))

    @app.get("/")
    def home():
        if g.user and g.user.role == "company":
            return redirect(url_for("company"))
        if g.user and g.user.role == "admin":
            return redirect(url_for("admin"))
        jobs = open_jobs().order_by(Job.id).limit(3).all()
        count = Application.query.filter_by(student_id=g.user.id).count() if g.user else 0
        progress = round(100 * sum(bool(g.profile.get(key)) for key in FIELDS) / len(FIELDS))
        suggestions = [row for row in rank(g.profile, Career.query.all(), careers=True)[:3]
                       if row["score"] is not None] if g.user else []
        return render_template("home.html", jobs=jobs, saved=saved_ids(), progress=progress, count=count,
                               career_count=Career.query.count(), job_count=open_jobs().count(), suggestions=suggestions)

    @app.route("/tai-khoan", methods=["GET", "POST"])
    def auth():
        mode = request.args.get("mode", "login")
        if request.method == "POST":
            email = request.form.get("email", "").strip().casefold()
            password = request.form.get("password", "")
            user = User.query.filter_by(email=email).first()
            if mode == "register":
                name = request.form.get("name", "").strip()
                account_role = request.form.get("role")
                if user or not name or len(name) > 120 or len(email) > 160 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email) or not 8 <= len(password) <= 128 or account_role not in ("student", "company"):
                    flash("Kiểm tra thông tin đăng ký. Email phải hợp lệ, chưa được dùng và mật khẩu có 8–128 ký tự.", "error")
                else:
                    user = User(name=name, email=email, password=generate_password_hash(password), role=account_role)
                    try:
                        db.session.add(user)
                        db.session.commit()
                    except IntegrityError:
                        db.session.rollback()
                        flash("Email đã được sử dụng.", "error")
                    else:
                        return login(user)
            elif user and user.active and not user.demo and check_password_hash(user.password, password):
                return login(user)
            else:
                flash("Email hoặc mật khẩu chưa đúng.", "error")
        return render_template("account.html", view="auth", mode=mode)

    @app.post("/demo/<account_role>")
    def demo(account_role):
        if not app.config["DEMO"] or account_role not in ("student", "company", "admin"):
            abort(404)
        return login(User.query.filter_by(role=account_role, demo=True).order_by(User.id).first_or_404())

    @app.post("/dang-xuat")
    def logout():
        session.clear()
        return redirect(url_for("home"))

    @app.route("/ho-so", methods=["GET", "POST"])
    @role("student")
    def profile():
        if request.method == "POST":
            update_profile(**{key: request.form.get(key, "").strip()[:1000] for key in FIELDS})
            flash("Đã lưu hồ sơ.", "ok")
            return redirect(url_for("profile"))
        return render_template("student.html", view="profile")

    @app.route("/trac-nghiem", methods=["GET", "POST"])
    @role("student")
    def assessment():
        questions = content("questions", riasec)
        if request.method == "POST":
            result = {}
            for code in questions:
                answers = [request.form.get(f"{code}{i}", type=int) for i in range(1, 6)]
                if any(value not in range(1, 6) for value in answers):
                    flash("Hãy trả lời đủ 30 câu hỏi.", "error")
                    return render_template("student.html", view="assessment", riasec=questions), 400
                result[code] = sum(answers)
            update_profile(riasec=result)
            return redirect(url_for("careers"))
        return render_template("student.html", view="assessment", riasec=questions)

    @app.get("/nghe-nghiep")
    def careers():
        major = request.args.get("major", "")
        query = Career.query.order_by(Career.id)
        if major in groups:
            query = query.filter_by(major=major)
        rows = rank(g.profile, query.all(), careers=True)
        return render_template("student.html", view="careers", rows=rows[:5] if g.user and g.user.role == "student" else rows[:12],
                               riasec=riasec, major=major)

    @app.route("/phan-tich-cv", methods=["GET", "POST"])
    @role("student")
    def cv():
        if request.method == "POST":
            action = request.form.get("action")
            if action == "upload":
                if request.form.get("consent") != "yes" or "cv_file" not in request.files:
                    flash("Chọn tệp và xác nhận đồng ý xử lý CV.", "error")
                else:
                    try:
                        skills, experience = parse_cv(request.files["cv_file"], [*vocabulary, *content("extra_skills", [])])
                    except ValueError as exc:
                        flash(str(exc), "error")
                    except Exception:
                        flash("Không đọc được tệp này. Vui lòng kiểm tra CV rồi thử lại.", "error")
                    else:
                        update_profile(cv={"skills": ", ".join(skills), "experience": "\n".join(experience)})
                        flash("Đã trích xuất CV. Hãy kiểm tra trước khi cập nhật hồ sơ.", "ok")
            elif action == "confirm" and "cv" in g.profile:
                skills = request.form.get("skills", "").strip()[:1000]
                experience = request.form.get("experience", "").strip()[:1000]
                update_profile(skills=", ".join(split_skills(g.profile.get("skills", "") + "," + skills))[:1000],
                               experience=experience or g.profile.get("experience", ""),
                               cv={"skills": skills, "experience": experience})
                flash("Đã cập nhật hồ sơ bằng kết quả đã xác nhận.", "ok")
            elif action == "delete":
                update_profile(cv=None)
                flash("Đã xóa kết quả trích xuất CV. Có thể sửa các mục đã đưa vào hồ sơ tại trang Hồ sơ cá nhân.", "ok")
            return redirect(url_for("cv"))
        draft = g.profile.get("cv")
        comparison = None
        job_comparison = None
        if draft:
            candidate = {**g.profile, "skills": draft["skills"], "experience": draft["experience"]}
            comparison = rank(candidate, Career.query.all(), careers=True)[0]
            matches = rank(candidate, open_jobs().all())
            job_comparison = matches[0] if matches else None
        return render_template("student.html", view="cv", draft=draft, comparison=comparison, job_comparison=job_comparison)

    @app.get("/viec-lam")
    def jobs():
        term = request.args.get("q", "").strip()[:120]
        major = request.args.get("major", "")
        location = request.args.get("location", "")
        kind = request.args.get("kind", "")
        mode = request.args.get("mode", "")
        query = open_jobs().order_by(Job.id)
        for key, value in (("major", major), ("location", location), ("kind", kind)):
            if value:
                query = query.filter_by(**{key: value})
        saved = saved_ids()
        entries = [item for item in query.all() if not term or normalize(term) in normalize(f"{item.title} {item.company} {item.skills}")]
        if mode == "saved":
            entries = [item for item in entries if item.id in saved]
        if mode == "match":
            rows = rank(g.profile, entries)[:10]
        else:
            rows = [{"item": item, "score": None} for item in entries]
        page = max(1, request.args.get("page", 1, type=int))
        total = len(rows)
        pages = max(1, (total + 11) // 12)
        page = min(page, pages)
        return render_template("jobs.html", rows=rows[(page - 1) * 12:page * 12], saved=saved, term=term,
                               major=major, location=location, kind=kind, mode=mode, page=page, pages=pages, total=total)

    @app.get("/viec-lam/<int:job_id>")
    def job(job_id):
        item = open_jobs().filter_by(id=job_id).first_or_404()
        row = rank(g.profile, [item])[0]
        existing = Application.query.filter_by(job_id=item.id, student_id=g.user.id).first() if g.user else None
        return render_template("jobs.html", detail=item, row=row, existing=existing, saved=saved_ids())

    @app.post("/viec-lam/<int:job_id>/<action>")
    @role("student")
    def job_action(job_id, action):
        item = open_jobs().filter_by(id=job_id).first_or_404()
        if action == "save":
            saved = db.session.get(Saved, (g.user.id, item.id))
            if saved:
                db.session.delete(saved)
                flash("Đã bỏ lưu vị trí.", "ok")
            else:
                db.session.add(Saved(student_id=g.user.id, job_id=item.id))
                flash("Đã lưu vị trí.", "ok")
        elif action == "apply":
            if request.form.get("consent") != "yes":
                flash("Bạn cần đồng ý chia sẻ hồ sơ với doanh nghiệp nhận đơn.", "error")
                return redirect(url_for("job", job_id=item.id))
            if Application.query.filter_by(job_id=item.id, student_id=g.user.id).first():
                flash("Bạn đã ứng tuyển vị trí này.", "error")
                return redirect(url_for("job", job_id=item.id))
            snapshot = {key: g.profile.get(key, "") for key in ("major", "skills", "experience", "projects")}
            snapshot.update(name=g.user.name, email=g.user.email)
            db.session.add(Application(job_id=item.id, student_id=g.user.id, snapshot=snapshot, created=date.today()))
        else:
            abort(404)
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            flash("Thao tác này đã được ghi nhận.", "ok")
        else:
            if action == "apply":
                flash("Đã gửi đơn trên CareerAI.", "ok")
        return redirect(url_for("applications") if action == "apply" else url_for("job", job_id=item.id))

    @app.route("/ung-tuyen", methods=["GET", "POST"])
    @role("student")
    def applications():
        if request.method == "POST":
            app_id = request.form.get("id", type=int)
            updated = Application.query.filter_by(id=app_id, student_id=g.user.id).filter(
                Application.status.in_(("sent", "review", "interview"))
            ).update({"status": "withdrawn", "snapshot": {}})
            db.session.commit()
            flash("Đã rút đơn." if updated else "Đơn không thể rút ở trạng thái hiện tại.", "ok" if updated else "error")
            return redirect(url_for("applications"))
        rows = Application.query.filter_by(student_id=g.user.id).order_by(Application.id.desc()).all()
        return render_template("student.html", view="applications", applications=rows)

    @app.route("/lo-trinh", methods=["GET", "POST"])
    @role("student")
    def roadmap():
        all_careers = Career.query.order_by(Career.major, Career.title).all()
        career_id = request.values.get("career", type=int)
        target = db.session.get(Career, career_id) if career_id else rank(g.profile, all_careers, careers=True)[0]["item"]
        if not target:
            abort(404)
        row = rank(g.profile, [target], careers=True)[0]
        steps = split_skills(target.skills)
        previous = g.profile.get("roadmaps", {})
        completed = previous.get(str(target.id), [])
        if request.method == "POST":
            completed = [skill for skill in request.form.getlist("done") if skill in steps]
            update_profile(roadmaps={**previous, str(target.id): completed})
            flash("Đã lưu tiến độ.", "ok")
            return redirect(url_for("roadmap", career=target.id))
        return render_template("student.html", view="roadmap", target=target, row=row, steps=steps, completed=completed,
                               all_careers=all_careers, sources=content("sources", sources))

    @app.route("/tro-ly", methods=["GET", "POST"])
    def chat():
        question = request.form.get("question", "").strip()[:400]
        mode = request.form.get("mode") or request.args.get("mode") or "auto"
        draft = g.profile.get("cv") if g.user and g.user.role == "student" else None
        reply, source, cv_link = None, None, None
        if question:
            if mode == "cv" or cv_question(question):
                mode = "cv"
                if draft:
                    candidate = {**g.profile, "skills": draft["skills"], "experience": draft["experience"]}
                    reply = cv_reply(question, draft, rank(candidate, Career.query.all(), careers=True), vocabulary)
                elif not g.user or g.user.role == "student":
                    reply = "Hãy đăng nhập bằng tài khoản sinh viên và tải CV lên để mình trả lời về hồ sơ của bạn."
                    cv_link = url_for("cv") if g.user else url_for("auth")
                else:
                    reply = "Tính năng hỏi về CV cá nhân dùng tài khoản sinh viên."
            else:
                reply = local_time_reply(question) or calculate_reply(question)
                if reply is None and career_question(question):
                    source = answer(question, content("sources", sources))
                    if source:
                        reply = source[2]
                if reply is None:
                    reply = general_reply(question, request.headers.get("x-vercel-oidc-token") if is_vercel else None)
                if reply is None:
                    source = public_knowledge(question)
                    if source:
                        reply = source[2]
                if reply is None:
                    reply = "Trợ lý chưa trả lời được câu này. Bạn có thể thử lại hoặc hỏi về ngày giờ, nghề nghiệp hay CV."
        return render_template("student.html", view="chat", question=question, reply=reply, source=source,
                               chat_mode="cv" if mode == "cv" else "auto", has_cv=bool(draft), cv_link=cv_link)

    @app.route("/doanh-nghiep", methods=["GET", "POST"])
    @role("company")
    def company():
        own = Job.query.filter_by(owner_id=g.user.id)
        editing = own.filter_by(id=request.args.get("edit", type=int)).first()
        if request.method == "POST":
            action = request.form.get("action")
            target_id = request.form.get("id", type=int)
            if action == "profile":
                update_profile(company_name=request.form.get("company_name", "").strip()[:120],
                               company_about=request.form.get("company_about", "").strip()[:1000])
                flash("Đã lưu hồ sơ công ty.", "ok")
            elif action == "close":
                target = own.filter_by(id=target_id).first_or_404()
                target.status = "closed"
                db.session.commit()
                flash("Đã đóng tin.", "ok")
            elif action == "status":
                item = Application.query.join(Job).filter(Job.owner_id == g.user.id, Application.id == target_id).first_or_404()
                change = request.form.get("status")
                if change in TRANSITIONS.get(item.status, ()):
                    changed = Application.query.filter_by(id=item.id, status=item.status).update({"status": change})
                    db.session.commit()
                    flash("Đã cập nhật trạng thái đơn." if changed else "Đơn vừa thay đổi. Hãy kiểm tra lại.", "ok" if changed else "error")
            elif action == "job":
                target = own.filter_by(id=target_id).first_or_404() if target_id else Job(owner_id=g.user.id, sample=g.user.demo)
                values = {key: request.form.get(key, "").strip()[:limit] for key, limit in
                          dict(title=160, major=100, location=120, kind=32, description=2400, skills=1000).items()}
                try:
                    deadline = date.fromisoformat(request.form.get("deadline", ""))
                except ValueError:
                    deadline = date.min
                if not all(values.values()) or values["major"] not in groups or values["kind"] not in KINDS or deadline < date.today():
                    flash("Nhập đủ thông tin và chọn hạn ứng tuyển hợp lệ.", "error")
                    return redirect(url_for("company", edit=target_id, _anchor="post"))
                for key, value in values.items():
                    setattr(target, key, value)
                target.company = g.profile.get("company_name") or g.user.name
                target.deadline = deadline
                target.status = "pending"
                db.session.add(target)
                db.session.commit()
                flash("Đã gửi tin để quản trị viên duyệt.", "ok")
            return redirect(url_for("company"))
        all_jobs = own.order_by(Job.id.desc()).all()
        own_apps = Application.query.join(Job).filter(Job.owner_id == g.user.id).order_by(Application.id.desc()).all()
        return render_template("manage.html", view="company", jobs=all_jobs, applications=own_apps, editing=editing)

    @app.route("/quan-tri", methods=["GET", "POST"])
    @role("admin")
    def admin():
        if request.method == "POST":
            action = request.form.get("action")
            if action == "career":
                item = db.get_or_404(Career, request.form.get("id", type=int))
                description = request.form.get("description", "").strip()[:1800]
                skills = request.form.get("skills", "").strip()[:1000]
                if description and split_skills(skills):
                    item.description, item.skills = description, skills
                    db.session.commit()
                    flash("Đã cập nhật danh mục nghề.", "ok")
            elif action in ("approve", "close"):
                item = db.get_or_404(Job, request.form.get("id", type=int))
                if action == "close":
                    item.status = "closed"
                elif item.status == "pending" and item.deadline >= date.today():
                    item.status = "open"
                db.session.commit()
                flash(f"Trạng thái tin: {JOB_STATUS[item.status]}.", "ok")
            elif action == "account":
                target = db.get_or_404(User, request.form.get("id", type=int))
                if target.role != "admin" and not target.demo:
                    target.active = not target.active
                    db.session.commit()
                    flash("Đã cập nhật quyền đăng nhập.", "ok")
            elif action == "skills":
                save_content("extra_skills", split_skills(request.form.get("extra_skills", "")[:2500])[:100])
            elif action == "questions":
                code = request.form.get("code")
                lines = [line.strip() for line in request.form.get("questions", "")[:1500].splitlines() if line.strip()]
                if code in riasec and len(lines) == 5 and max(map(len, lines)) <= 240:
                    questions = content("questions", riasec)
                    save_content("questions", {**questions, code: [riasec[code][0], lines]})
                else:
                    flash("Mỗi nhóm cần đúng 5 câu hỏi, mỗi câu tối đa 240 ký tự.", "error")
            elif action == "source":
                entries = [list(row) for row in content("sources", sources)]
                index = request.form.get("id", type=int)
                row = [request.form.get(key, "").strip()[:limit] for key, limit in
                       dict(topic=80, keywords=360, response=1400, citation=120, link=360).items()]
                try:
                    link = urlsplit(row[-1])
                    valid = link.scheme in ("https", "http") and bool(link.hostname)
                except ValueError:
                    valid = False
                if index is not None and 0 <= index < len(entries) and all(row) and valid:
                    entries[index] = row
                    save_content("sources", entries)
                else:
                    flash("Nhập đủ thông tin, bao gồm liên kết nguồn HTTP hoặc HTTPS.", "error")
            return redirect(url_for("admin"))
        pending = Job.query.filter_by(status="pending").order_by(Job.id.desc()).all()
        item = db.session.get(Career, request.args.get("career", type=int)) if request.args.get("career", type=int) else None
        return render_template("manage.html", view="admin", jobs=pending, users=User.query.order_by(User.id.desc()).limit(40).all(),
                               careers=Career.query.order_by(Career.title).all(), edit_career=item, skills=vocabulary,
                               extra_skills=content("extra_skills", []), riasec=content("questions", riasec),
                               sources=content("sources", sources), counts=(User.query.count(), open_jobs().count(), Application.query.count()))

    @app.errorhandler(400)
    @app.errorhandler(403)
    @app.errorhandler(404)
    @app.errorhandler(413)
    def errors(error):
        labels = {400: "Yêu cầu không hợp lệ. Hãy tải lại trang và thử lại.", 403: "Tài khoản không có quyền mở trang này.",
                  404: "Không tìm thấy nội dung bạn cần.", 413: "Tệp hoặc biểu mẫu vượt quá giới hạn tải lên."}
        return render_template("account.html", view="error", message=labels[error.code]), error.code

    @app.cli.command("create-admin")
    @click.option("--email", prompt=True)
    @click.option("--name", prompt=True)
    @click.password_option()
    def create_admin(email, name, password):
        """Tạo tài khoản quản trị dùng mật khẩu."""
        email, name = email.strip().casefold(), name.strip()
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email) or len(email) > 160 or not 1 <= len(name) <= 120 or not 8 <= len(password) <= 128:
            raise click.ClickException("Kiểm tra email, tên và mật khẩu 8–128 ký tự.")
        if User.query.filter_by(email=email).first():
            raise click.ClickException("Email đã được sử dụng.")
        db.session.add(User(email=email, name=name, password=generate_password_hash(password), role="admin"))
        db.session.commit()
        click.echo("Đã tạo tài khoản quản trị.")

    return app


def seed(catalog):
    db.session.add(Content(key="catalog", value=catalog))
    if Career.query.first():
        db.session.commit()
        return
    unavailable_password = generate_password_hash(secrets.token_hex(24))
    demo_users = [
        User(name="Minh Anh", email="student@careerai.example", role="student", demo=True, password=unavailable_password,
             profile={"major": "Công nghệ thông tin", "year": "Năm 3", "skills": "HTML, CSS, JavaScript", "location": "Hà Nội"}),
        User(name="Quản trị CareerAI", email="admin@careerai.example", role="admin", demo=True, password=unavailable_password),
    ]
    company_users = [User(name=f"{name} Demo", email=f"company{i}@careerai.example", role="company", demo=True,
                          password=unavailable_password, profile={"company_name": f"{name} Demo"}) for i, name in enumerate(catalog["COMPANIES"])]
    db.session.add_all(demo_users + company_users)
    db.session.flush()
    variants = [(0, "Thực tập", "Hà Nội"), (1, "Thực tập", "Đà Nẵng"), (0, "Bán thời gian", "TP. Hồ Chí Minh"),
                (2, "Toàn thời gian", "Thái Nguyên")]
    careers, jobs = [], []
    for group, entries in catalog["GROUPS"].items():
        for title, code, skills in entries:
            summary = f"Vị trí {title.lower()} thuộc nhóm {group.lower()}, vận dụng {', '.join(split_skills(skills))} vào công việc."
            careers.append(Career(title=title, code=code.replace(" ", ""), major=group, skills=skills, description=summary))
            for index, (owner, kind, location) in enumerate(variants):
                scope = ["Thực hành trên dự án mẫu dưới sự hướng dẫn của nhóm.",
                         "Hỗ trợ nhóm triển khai và tổng hợp kết quả hằng tuần.",
                         "Thực hiện các đầu việc theo lịch linh hoạt và bàn giao kết quả.",
                         "Phối hợp với các nhóm để thực hiện, kiểm tra và bàn giao công việc."][index]
                jobs.append(Job(owner_id=company_users[owner].id, title=title, company=company_users[owner].name,
                                major=group, location=location, kind=kind, skills=skills, description=f"{summary} {scope}",
                                deadline=date.today() + timedelta(days=60 + index * 15), status="open", sample=True))
    db.session.add_all(careers)
    db.session.add_all(jobs[::4] + [job for index, job in enumerate(jobs) if index % 4])
    db.session.commit()


if __name__ == "__main__":
    create_app().run(host="127.0.0.1", port=int(os.getenv("PORT", "5000")))
