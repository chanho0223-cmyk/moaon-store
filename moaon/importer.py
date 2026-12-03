"""CSV / XLSX 고객 명단 읽기. 헤더 이름이 조금 달라도 받아준다."""
import csv
import io
import re

HEADER_ALIASES = {
    "name": {"이름", "성명", "고객명", "고객이름", "name"},
    "phone": {"전화번호", "휴대전화", "휴대폰", "연락처", "전화", "phone", "hp", "mobile"},
    "memo": {"메모", "비고", "참고", "memo", "note"},
    "tags": {"태그", "분류", "그룹", "tags", "tag"},
    "consent": {"수신동의", "마케팅동의", "광고동의", "동의", "consent", "marketing"},
    "interest": {"관심상품", "관심상품명", "관심", "상품", "interest"},
}

TRUTHY = {"y", "yes", "1", "true", "o", "동의", "예", "유", "수신", "동의함"}


def _norm_header(value) -> str:
    return re.sub(r"\s+", "", str(value or "")).replace("\ufeff", "").lower()


def _map_headers(headers: list) -> dict:
    mapping = {}
    for idx, header in enumerate(headers):
        h = _norm_header(header)
        for field, aliases in HEADER_ALIASES.items():
            if h in {_norm_header(a) for a in aliases} and field not in mapping:
                mapping[field] = idx
    return mapping


def _truthy(value) -> bool:
    return str(value or "").strip().lower() in TRUTHY


def _rows_from_matrix(matrix: list[list]) -> list[dict]:
    if not matrix:
        return []
    headers = matrix[0]
    mapping = _map_headers(headers)
    if "name" not in mapping or "phone" not in mapping:
        raise ValueError("첫 줄에 '이름'과 '전화번호' 열이 있어야 합니다.")
    rows = []
    for raw in matrix[1:]:
        if not raw or all(str(c or "").strip() == "" for c in raw):
            continue
        def cell(field):
            idx = mapping.get(field)
            return raw[idx] if idx is not None and idx < len(raw) else ""
        rows.append({
            "name": str(cell("name") or "").strip(),
            "phone": str(cell("phone") or "").strip(),
            "memo": str(cell("memo") or "").strip(),
            "tags": str(cell("tags") or "").strip(),
            "consent": _truthy(cell("consent")),
            "interest": str(cell("interest") or "").strip(),
        })
    return rows


def parse_upload(filename: str, data: bytes) -> list[dict]:
    name = (filename or "").lower()
    if name.endswith(".xlsx") or name.endswith(".xlsm"):
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        sheet = wb.active
        matrix = [[c for c in row] for row in sheet.iter_rows(values_only=True)]
        wb.close()
        return _rows_from_matrix(matrix)
    # CSV: UTF-8(BOM) 우선, 실패 시 CP949(한국 엑셀 기본)
    text = None
    for encoding in ("utf-8-sig", "cp949", "euc-kr"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise ValueError("파일 인코딩을 읽을 수 없습니다. CSV를 UTF-8로 저장해 주세요.")
    sample = text[:2048]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(text), dialect)
    matrix = list(reader)
    return _rows_from_matrix(matrix)


def contact_rows(contacts: list[dict]) -> list[dict]:
    rows = []
    for c in contacts:
        if not isinstance(c, dict):
            continue
        name = str(c.get("name") or "").strip()
        phone = c.get("phone") or ""
        if isinstance(phone, list):
            phone = phone[0] if phone else ""
        rows.append({"name": name, "phone": str(phone), "memo": "", "tags": "연락처",
                     "consent": False, "interest": ""})
    return rows


def template_csv() -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["이름", "전화번호", "메모", "태그", "수신동의", "관심상품"])
    writer.writerow(["홍길동", "010-1234-5678", "단골 고객", "단골,점심", "Y", "김치찌개"])
    writer.writerow(["김영희", "010-9876-5432", "", "신규", "N", ""])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")
