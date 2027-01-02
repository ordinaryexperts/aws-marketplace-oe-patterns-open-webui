"""
Document upload through the Open WebUI API: text extraction with pypdf and embedding with
sentence-transformers / transformers, packages the AMI installs at newer versions than Open
WebUI's own pins.
"""

import uuid

import pytest
import requests

MARKER = "oe-patterns-pdf-check"


def _minimal_pdf(text):
    """A one-page PDF with a line of Helvetica text, with a correct xref table."""
    content = f"BT /F1 24 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for i, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + obj + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    return out


class TestDocuments:

    def test_pdf_upload_is_extracted_and_embedded(self, base_url, api_key):
        if not api_key:
            pytest.skip("set OPENWEBUI_API_KEY")
        headers = {"Authorization": f"Bearer {api_key}"}
        name = f"oe-check-{uuid.uuid4().hex[:8]}.pdf"
        r = requests.post(
            f"{base_url}/api/v1/files/",
            params={"process": "true", "process_in_background": "false"},
            headers=headers,
            files={"file": (name, _minimal_pdf(MARKER), "application/pdf")},
            timeout=300,
        )
        assert r.status_code == 200, f"upload failed: {r.status_code} {r.text[:300]}"
        file_id = r.json()["id"]
        try:
            status = requests.get(f"{base_url}/api/v1/files/{file_id}/process/status",
                                  headers=headers, timeout=30)
            assert status.status_code == 200
            assert status.json().get("status") == "completed", status.text[:300]
            content = requests.get(f"{base_url}/api/v1/files/{file_id}/data/content",
                                   headers=headers, timeout=30)
            assert content.status_code == 200
            assert MARKER in content.json().get("content", ""), content.text[:300]
        finally:
            requests.delete(f"{base_url}/api/v1/files/{file_id}", headers=headers, timeout=30)
