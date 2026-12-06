from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()


class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(160), unique=True, nullable=False)
    password = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False)
    profile = db.Column(db.JSON, default=dict, nullable=False)
    demo = db.Column(db.Boolean, default=False, nullable=False)
    active = db.Column(db.Boolean, default=True, nullable=False)


class Career(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(160), nullable=False)
    major = db.Column(db.String(100), nullable=False)
    description = db.Column(db.Text, nullable=False)
    skills = db.Column(db.Text, nullable=False)
    code = db.Column(db.String(3), nullable=False)


class Job(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    owner_id = db.Column(db.ForeignKey("user.id"), nullable=False, index=True)
    title = db.Column(db.String(160), nullable=False)
    company = db.Column(db.String(120), nullable=False)
    major = db.Column(db.String(100), nullable=False)
    location = db.Column(db.String(120), nullable=False)
    kind = db.Column(db.String(32), nullable=False)
    description = db.Column(db.Text, nullable=False)
    skills = db.Column(db.Text, nullable=False)
    deadline = db.Column(db.Date, nullable=False)
    status = db.Column(db.String(24), default="pending", nullable=False)
    sample = db.Column(db.Boolean, default=False, nullable=False)


class Application(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    job_id = db.Column(db.ForeignKey("job.id"), nullable=False)
    student_id = db.Column(db.ForeignKey("user.id"), nullable=False, index=True)
    status = db.Column(db.String(32), default="sent", nullable=False)
    snapshot = db.Column(db.JSON, nullable=False)
    created = db.Column(db.Date, nullable=False)
    job = db.relationship(Job)
    __table_args__ = (db.UniqueConstraint("student_id", "job_id"),)


class Saved(db.Model):
    student_id = db.Column(db.ForeignKey("user.id"), primary_key=True)
    job_id = db.Column(db.ForeignKey("job.id"), primary_key=True)


class Content(db.Model):
    key = db.Column(db.String(32), primary_key=True)
    value = db.Column(db.JSON, nullable=False)
