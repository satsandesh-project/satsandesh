"""Mock of contracts/chat/digest.py: a tiny valid PDF, so a client can try the download."""

from datetime import date

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response

from contracts.chat.digest import PDF_MEDIA_TYPE, WEEK_PATTERN, DigestLanguage
from contracts.chat.mock.admin_org import _require_admin

router = APIRouter(prefix="/admin", tags=["digest"])


def _pdf(text: str) -> bytes:
    """One page, one line of Latin text: enough to open in a viewer."""
    stream = f"BT /F1 24 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        xref,
    )
    return out


@router.get("/digest", responses={200: {"content": {PDF_MEDIA_TYPE: {}}}})
def get_digest(
    week: str | None = Query(default=None, pattern=WEEK_PATTERN),
    language: DigestLanguage = "te",
    _admin: str = Depends(_require_admin),
) -> Response:
    iso = date.today().isocalendar()
    label = week or f"{iso.year}-W{iso.week:02d}"
    name = f"satsandesh-digest-{label}-{language}.pdf"
    return Response(
        content=_pdf(f"Mock digest {label} ({language})"),
        media_type=PDF_MEDIA_TYPE,
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )
