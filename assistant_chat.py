"""Trả lời câu hỏi phổ thông và tư vấn từ kết quả trích xuất CV."""
import json
import os
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal, localcontext
from urllib.error import URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from services import detect_skills, normalize, split_skills

VIETNAM = timezone(timedelta(hours=7), "UTC+7")
WEEKDAYS = ("thứ Hai", "thứ Ba", "thứ Tư", "thứ Năm", "thứ Sáu", "thứ Bảy", "Chủ nhật")
PERSONAL_CV = re.compile(
    r"\b(?:cv|ho so|resume) (?:cua )?(?:toi|minh|em)\b|"
    r"\b(?:cv|ho so|resume) (?:da )?(?:tai len|vua tai|da up|vua up|nay)\b|"
    r"\b(?:cv|ho so|resume) (?:co (?:ky nang|kinh nghiem|du an)|thieu|nen bo sung|phu hop)\b|"
    r"\b(?:phan tich|danh gia|tom tat|nhan xet|doi chieu) (?:cv|resume)\b|"
    r"\b(?:toi|minh|em) (?:co ky nang gi|thieu ky nang gi|phu hop voi nghe nao)\b"
)
CAREER_TOPIC = re.compile(
    r"\b(?:cv|resume|ria sec|riasec|phong van|huong nghiep|ung tuyen|ky nang|frontend|"
    r"backend|thuc tap|phat trien web|phan tich du lieu|power bi|chon nghe|lo trinh)\b"
)


def local_time_reply(question, now=None):
    q = normalize(question)
    explicit_today = bool(re.search(r"\b(?:hom nay|ngay mai|hom qua|bay gio|hien tai|now|today)\b", q))
    asks_time = bool(re.search(r"\b(?:may gio(?: roi)?|gio hien tai|gio bay gio|what time is it|current time)\b", q))
    asks_date = bool(re.search(
        r"\b(?:thu may|ngay may|ngay bao nhieu|ngay gi|thang may|nam bao nhieu|what day is it|what is the date|date today)\b", q
    ))
    simple_date = q.strip(" ?!.") in {"hom nay", "thu may", "ngay may", "ngay bao nhieu"}
    simple_time = q.strip(" ?!.") in {"may gio", "may gio roi", "gio la may gio", "gio hien tai", "bay gio", "what time is it"}
    if not ((asks_time and (explicit_today or simple_time)) or
            (asks_date and (explicit_today or simple_date or "what day is it" in q or "what is the date" in q)) or simple_date):
        return None

    local = (now or datetime.now(VIETNAM)).astimezone(VIETNAM)
    if asks_time and not asks_date:
        return f"Bây giờ là {local:%H:%M} theo giờ Việt Nam (UTC+7)."
    shift, label = (-1, "Hôm qua") if "hom qua" in q else (1, "Ngày mai") if "ngay mai" in q else (0, "Hôm nay")
    day = local + timedelta(days=shift)
    result = f"{label} là {WEEKDAYS[day.weekday()]}, ngày {day:%d/%m/%Y} theo giờ Việt Nam."
    return result + (f" Bây giờ là {local:%H:%M} (UTC+7)." if asks_time else "")


def cv_question(question):
    return bool(PERSONAL_CV.search(normalize(question)))


def career_question(question):
    return bool(CAREER_TOPIC.search(normalize(question)))


def cv_reply(question, draft, recommendations, vocabulary):
    q = normalize(question)
    skills = split_skills(draft.get("skills", ""))
    experiences = draft.get("experience", "").strip()
    if not skills and not experiences:
        return ("CV chưa có kỹ năng hoặc kinh nghiệm được nhận diện. "
                "Bạn có thể bổ sung những mục này trong phần Phân tích CV rồi hỏi lại.")

    if re.search(r"\b(?:gpa|diem trung binh|email|so dien thoai|dia chi|ngay sinh)\b", q):
        return "Mình chỉ đọc phần kỹ năng, dự án và kinh nghiệm đã trích xuất từ CV. Bạn có thể xem thông tin này trong tệp CV gốc."
    if re.search(r"\bco\b.*\bkhong\b", q):
        requested = detect_skills(question, [*vocabulary, *skills])
        if requested:
            found = {normalize(skill) for skill in skills}
            return "\n".join(f"{skill} — {'có trong phần kỹ năng' if normalize(skill) in found else 'chưa thấy trong phần kỹ năng đã trích xuất'}."
                             for skill in requested)

    named = [row for row in recommendations if normalize(row["item"].title) in q]
    selected = named[0] if named else (recommendations[0] if recommendations else None)
    if re.search(r"\b(?:thieu|bo sung|hoc them|cai thien|danh gia|nhan xet)\b", q):
        if selected and skills:
            title = selected["item"].title
            missing = ", ".join(selected["missing"])
            if missing:
                return (f"Đối với {title}, CV chưa thể hiện các kỹ năng sau: {missing}. "
                        "Nếu đã có các kỹ năng này, bạn có thể thêm một dự án hoặc kết quả cụ thể để minh chứng.")
            return f"CV đã thể hiện đủ các kỹ năng trong danh mục mẫu của nghề {title}. Hãy bổ sung ví dụ áp dụng vào một dự án cụ thể."
        return "Bạn có thể liệt kê kỹ năng trong CV và gắn mỗi kỹ năng chính với một dự án, công cụ đã dùng hoặc kết quả cụ thể."
    if re.search(r"\b(?:phu hop|ung tuyen|lam nghe nao|vi tri nao|goi y nghe)\b", q):
        matches = named if named else recommendations
        items = [row["item"].title for row in matches if row["matched"]][:3]
        if items:
            return ("Dựa trên các kỹ năng trích xuất từ CV, bạn có thể tìm hiểu: " + ", ".join(items) +
                    ". Hãy đối chiếu tiếp với yêu cầu của từng tin tuyển dụng.")
        return "Mình chưa xác định được nghề có kỹ năng trùng khớp từ CV này. Bạn có thể kiểm tra và bổ sung kỹ năng trong phần Phân tích CV."
    if re.search(r"\b(?:kinh nghiem|du an|thuc tap)\b", q) and not re.search(r"\b(?:tom tat|ky nang)\b", q):
        return ("Kinh nghiệm hoặc dự án được trích xuất từ CV:\n" + experiences) if experiences else (
            "Mình chưa trích xuất được kinh nghiệm hoặc dự án. Bạn có thể bổ sung các mục đó trong phần Phân tích CV.")

    parts = []
    if skills:
        parts.append("Kỹ năng được nhận diện trong CV: " + ", ".join(skills) + ".")
    else:
        parts.append("Mình chưa nhận diện được kỹ năng trong CV.")
    if experiences and not re.search(r"\bky nang\b", q):
        parts.append("Kinh nghiệm hoặc dự án được trích xuất:\n" + experiences)
    return "\n\n".join(parts)


def general_reply(question, runtime_token=None):
    token = os.getenv("AI_GATEWAY_API_KEY")
    if not token and os.getenv("CAREERAI_USE_AI_GATEWAY") == "1":
        token = os.getenv("VERCEL_OIDC_TOKEN") or runtime_token
    if not token:
        return None
    payload = {
        "model": "google/gemini-2.5-flash-lite",
        "messages": [
            {"role": "system", "content": (
                "Bạn là trợ lý CareerAI. Trả lời câu hỏi phổ thông bằng tiếng Việt rõ ràng và ngắn gọn. "
                "Nếu thông tin cần dữ liệu thời gian thực hoặc bạn không chắc chắn, hãy nói rõ. "
                "Bạn không có quyền đọc CV, hồ sơ, tài khoản hoặc cơ sở dữ liệu của CareerAI. "
                "Trả lời bằng văn bản thuần, không dùng định dạng Markdown."
            )},
            {"role": "user", "content": question},
        ],
        "max_tokens": 420,
    }
    request = Request(
        "https://ai-gateway.vercel.sh/v1/chat/completions",
        data=json.dumps(payload).encode(),
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
    )
    try:
        with urlopen(request, timeout=12) as response:
            data = json.load(response)
        message = data["choices"][0]["message"]["content"]
        return (message.strip()[:2500] or None) if isinstance(message, str) else None
    except (URLError, TimeoutError, ValueError, KeyError, IndexError, TypeError):
        return None


def calculate_reply(question):
    simple = re.fullmatch(
        r"(?:tinh\s+)?(-?\d{1,12}(?:[.,]\d{1,8})?)\s*([+\-−*/×÷x])\s*"
        r"(-?\d{1,12}(?:[.,]\d{1,8})?)(?:\s*(?:=\s*(?:bao nhieu)?|bang bao nhieu))?[?!.]*",
        normalize(question).strip(),
    )
    if not simple:
        return None
    left, sign, right = simple.groups()
    x, y = (Decimal(part.replace(",", ".")) for part in (left, right))
    with localcontext() as context:
        context.prec = 24
        if sign == "+":
            answer = x + y
        elif sign in "-−":
            answer = x - y
        elif sign in "*×x":
            answer = x * y
        elif y:
            answer = x / y
        else:
            return "Phép chia cho 0 không xác định."
    number = format(answer.normalize(), "f").replace(".", ",")
    return f"Kết quả là {number}."


def public_knowledge(question):
    """Tra đoạn giới thiệu có nguồn tham khảo cho câu hỏi phổ thông."""
    if "@" in question or re.search(r"\d(?:[ .-]?\d){8,}", question):
        return None
    topic = re.sub(r"^(?:tại sao|vì sao|ai là|hãy giải thích|cho tôi biết|giải thích)\s+",
                   "", question.strip(), flags=re.IGNORECASE)
    topic = re.sub(r"\s+(?:là gì|nghĩa là gì|như thế nào)[?! .]*$", "", topic, flags=re.IGNORECASE)
    topic = topic.strip(" ?!.,")
    if not topic:
        return None
    if re.search(r"\b(?:nuoc )?bien (?:lai )?(?:co vi )?man\b", normalize(topic)):
        topic = "độ mặn của nước biển"
    parameters = {
        "action": "query", "generator": "search", "gsrsearch": topic, "gsrnamespace": 0, "gsrlimit": 4,
        "prop": "extracts|pageprops", "ppprop": "disambiguation", "exintro": 1,
        "explaintext": 1, "exlimit": 4, "exchars": 600, "format": "json", "formatversion": 2,
    }
    request = Request(
        "https://vi.wikipedia.org/w/api.php?" + urlencode(parameters),
        headers={"User-Agent": "CareerAI/1.0 (https://github.com/khanh1023/CareerAI)"},
    )
    try:
        with urlopen(request, timeout=6) as response:
            pages = json.load(response).get("query", {}).get("pages", [])
    except (URLError, TimeoutError, ValueError):
        return None
    ignored = {"cua", "cac", "moi", "trong", "mot", "nhung", "gi", "co", "bao", "nhieu", "nhu", "the", "nao", "voi"}
    terms = set(re.findall(r"\w+", normalize(topic))) - ignored
    matches = []
    for page in pages:
        extract = (page.get("extract") or "").strip()
        title = page.get("title", "")
        if not extract or not title or "disambiguation" in page.get("pageprops", {}):
            continue
        title_terms = set(re.findall(r"\w+", normalize(title)))
        excerpt_terms = set(re.findall(r"\w+", normalize(extract)))
        if not (terms & title_terms) or len(terms & (title_terms | excerpt_terms)) < min(2, len(terms)):
            continue
        url = "https://vi.wikipedia.org/wiki/" + quote(title.replace(" ", "_"))
        score = (len(terms & title_terms), len(terms & (title_terms | excerpt_terms)), -page.get("index", 99))
        matches.append((score, (title, "", extract, "Nguồn tham khảo: Wikipedia tiếng Việt", url)))
    best = max(matches, key=lambda match: match[0], default=None)
    return best[1] if best else None
