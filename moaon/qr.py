"""매장 전용 QR 생성(가입 주소)."""
import io


def make_qr(data: str):
    import segno
    return segno.make(data, error="m")


def qr_svg_data_uri(data: str, scale: int = 8) -> str:
    return make_qr(data).svg_data_uri(scale=scale, border=2, dark="#111827", light="#ffffff")


def qr_png_bytes(data: str, scale: int = 10) -> bytes:
    buf = io.BytesIO()
    make_qr(data).save(buf, kind="png", scale=scale, border=2, dark="#111827", light="#ffffff")
    return buf.getvalue()
