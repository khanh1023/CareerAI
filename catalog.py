"""Nạp danh mục từ cơ sở dữ liệu hoặc từ tệp dữ liệu cục bộ ngoài Git."""
from importlib import import_module

from models import Content, db

CATALOG_FIELDS = ("GROUPS", "COMPANIES", "LOCATIONS", "RIASEC", "SOURCES")


def load_catalog(is_vercel):
    if not is_vercel:
        try:
            local = import_module("data")
        except ModuleNotFoundError as exc:
            if exc.name != "data":
                raise
        else:
            values = {name: getattr(local, name) for name in CATALOG_FIELDS}
            db.create_all()
            return values, db.session.get(Content, "catalog") is None

    item = db.session.get(Content, "catalog")
    if item is None:
        raise RuntimeError("Cơ sở dữ liệu chưa có danh mục CareerAI. Hãy khởi tạo dữ liệu qua bản chạy cục bộ.")
    return item.value, False
