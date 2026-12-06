import re
import unicodedata
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from docx import Document
from pypdf import PdfReader
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

RIASEC_CODES = "RIASEC"
ALIASES = {"JavaScript": ["JS", "Java Script"], "React": ["ReactJS", "React.js"], "REST API": ["RESTful API"], "Power BI": ["PowerBI"], "scikit-learn": ["sklearn"], "Tiếng Anh": ["English", "IELTS", "TOEIC"], "Premiere Pro": ["Premiere"], "Photoshop": ["Adobe Photoshop"]}


def normalize(value):
    value = unicodedata.normalize("NFD", value.casefold().replace("đ", "d"))
    return "".join(ch for ch in value if unicodedata.category(ch) != "Mn")


def detect_skills(text, vocabulary=()):
    text = normalize(text)
    return [skill for skill in dict.fromkeys(vocabulary) if any(
        re.search(r"(?<!\w)" + re.escape(normalize(name)) + r"(?!\w)", text)
        for name in [skill, *ALIASES.get(skill, [])]
    )]


def parse_cv(upload, vocabulary=()):
    ext = Path(upload.filename or "").suffix.lower()
    raw = upload.read(4_000_001)
    if len(raw) > 4_000_000:
        raise ValueError("CV vượt giới hạn 4 MB.")
    if ext == ".pdf" and raw.startswith(b"%PDF-"):
        reader = PdfReader(BytesIO(raw))
        if reader.is_encrypted or len(reader.pages) > 20:
            raise ValueError("CV PDF phải mở được và có tối đa 20 trang.")
        text = "\n".join(page.extract_text() or "" for page in reader.pages)
    elif ext == ".docx" and raw.startswith(b"PK"):
        with ZipFile(BytesIO(raw)) as archive:
            if sum(item.file_size for item in archive.infolist()) > 20_000_000 or "word/document.xml" not in archive.namelist():
                raise ValueError("Tệp DOCX không hợp lệ hoặc vượt giới hạn giải nén.")
        document = Document(BytesIO(raw))
        lines = [p.text for p in document.paragraphs]
        lines.extend(cell.text for table in document.tables for row in table.rows for cell in row.cells)
        text = "\n".join(lines)
    else:
        raise ValueError("Vui lòng chọn tệp PDF hoặc DOCX hợp lệ.")
    if not text.strip():
        raise ValueError("Tệp chưa có văn bản đọc được. Hãy tải CV dạng văn bản.")
    text = text[:60_000]
    experience = [line.strip()[:240] for line in text.splitlines() if re.search(
        r"kinh nghiem|thuc tap|du an|experience|intern|project", normalize(line))][:6]
    return detect_skills(text, vocabulary), experience


def similarity(query, documents):
    if not documents or not re.search(r"\w\w", normalize(query)):
        return [None] * len(documents)
    vectors = TfidfVectorizer(ngram_range=(1, 2)).fit_transform([normalize(query), *map(normalize, documents)])
    return cosine_similarity(vectors[:1], vectors[1:])[0]


def split_skills(text):
    return list(dict.fromkeys(part.strip() for part in re.split(r"[,|;\n]", text) if part.strip()))


def rank(profile, entries, careers=False, vocabulary=()):
    query = " ".join(profile.get(key, "") for key in ("major", "skills", "projects", "experience", "goal"))
    skill_names = {normalize(skill) for skill in split_skills(profile.get("skills", ""))} | set(map(normalize, detect_skills(query, vocabulary)))
    results = []
    for item, semantic in zip(entries, similarity(query, [f"{x.title} {x.major} {x.description} {x.skills}" for x in entries])):
        required = split_skills(item.skills)
        matched = [skill for skill in required if normalize(skill) in skill_names]
        missing = [skill for skill in required if skill not in matched]
        components = [("Văn bản", semantic, .40 if careers else .60),
                      ("Kỹ năng", len(matched) / len(required) if skill_names and required else None, .35 if careers else .40)]
        if careers:
            interests = profile.get("riasec")
            target = {letter: (3 - item.code.index(letter)) if letter in item.code else 0 for letter in RIASEC_CODES}
            r = None
            if interests and any(interests.values()):
                norm = (sum(value ** 2 for value in interests.values()) * sum(value ** 2 for value in target.values())) ** .5
                r = sum(interests.get(letter, 0) * value for letter, value in target.items()) / norm
            components.append(("RIASEC", r, .25))
        used = [(label, score, weight) for label, score, weight in components if score is not None]
        score = round(100 * sum(value * weight for _, value, weight in used) / sum(weight for _, _, weight in used)) if used else None
        results.append(dict(item=item, score=score, matched=matched, missing=missing,
                            parts=[(label, round(100 * value) if value is not None else None) for label, value, _ in components]))
    return sorted(results, key=lambda row: -(row["score"] if row["score"] is not None else -1))


def answer(question, sources):
    if not sources:
        return None
    rows = similarity(question, [entry[1] for entry in sources])
    index = max(range(len(rows)), key=lambda i: rows[i] or 0)
    return sources[index] if rows[index] is not None and rows[index] >= .09 else None
