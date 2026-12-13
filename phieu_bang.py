"""Phiếu bài tập dạng bảng (đề Word có cột để trống): nhận diện và dựng giao diện theo mẫu 'Bài tập đếm đồng phân'."""
import html
import re
import unicodedata

_STRUCT = re.compile(r"cấu\s*tạo|ctct|cấu\s*trúc|hình\s*vẽ|\bvẽ\b|structur", re.I)
_ANS = re.compile(r"\bsố\b|đáp\s*án|kết\s*quả|trả\s*lời|answer", re.I)


def _plain(h):
    return html.unescape(re.sub(r"<[^>]+>", "", h)).strip()


def _inline(h):
    """Giữ chỉ số trên/dưới, đậm, nghiêng; bỏ các thẻ khác."""
    h = re.sub(r"</p>\s*<p[^>]*>", "<br>", h)
    return re.sub(r"<(?!/?(?:sub|sup|strong|em|br)\b)[^>]*>", "", h).strip()


def parse(blocks):
    """blocks = các khối HTML của đề. Trả về dict mô tả phiếu, hoặc None nếu không phải phiếu bảng."""
    tables = [i for i, b in enumerate(blocks) if b.startswith("<table")]
    if len(tables) != 1 or any(re.match(r"(?:Câu\s+\d+|PHẦN\s+)", _plain(b), re.I) for b in blocks):
        return None
    rows = [re.findall(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", tr, re.S) for tr in re.findall(r"<tr\b.*?</tr>", blocks[tables[0]], re.S)]
    if len(rows) < 2 or len({len(r) for r in rows}) != 1:
        return None
    head = [_plain(c) for c in rows[0]]
    blank = [k for k in range(len(head)) if all(not _plain(r[k]) and "<img" not in r[k] for r in rows[1:])]
    ci = next((k for k in blank if _STRUCT.search(head[k])), None)
    ai = next((k for k in blank if k != ci and _ANS.search(head[k])), None)
    given = [k for k in range(len(head)) if k not in blank]
    if ai is None or not given or len(rows) > 41:
        return None
    body = next((k for k in given if not re.fullmatch(r"(?i)stt|tt|câu", head[k])), given[-1])
    before = [b for b in blocks[:tables[0]] if _plain(b) and not re.match(r"(?i)\s*(họ\s*(và)?\s*tên|lớp)\b", _plain(b))]
    return {"title": _plain(before[0]) if before else "PHIẾU BÀI TẬP",
            "intro": [_inline(b) for b in before[1:]],
            "after": [b for b in blocks[tables[0] + 1:] if _plain(b)],
            "head": [_inline(c) for c in rows[0]],
            "rows": [[_inline(c) for c in r] for r in rows[1:]],
            "body": body, "ans": ai, "ans_name": head[ai], "up": ci is not None,
            "n": len(rows) - 1}


def labels(info):
    return [r[info["body"]] for r in info["rows"]]


def formula(label):
    m = re.search(r"\bC\d*H\d+(?:[ON]\d*|Cl\d*|Br\d*)*", unicodedata.normalize("NFKC", _plain(label)))
    return m.group(0) if m else ""


CSS = """<style>
.ws-ban{background:#dcecfc;border:2px solid #b9d7f5;border-radius:16px;padding:14px;text-align:center;
 color:#0d2a57;font-weight:800;font-size:1.5rem;margin-bottom:12px}
.ws-who{display:flex;gap:18px;flex-wrap:wrap;color:#0d2a57;font-weight:700;margin-bottom:8px}
.ws-who span{display:inline-block;border:1px solid #b9c6d8;border-radius:10px;background:#fff;padding:4px 14px;font-weight:400;min-width:90px}
.ws-wrap{overflow-x:auto;margin-bottom:6px}
.ws-t{width:100%;border-collapse:collapse;background:#fff;color:#111}
.ws-t th,.ws-t td{border:1.5px solid #1d4f91!important;padding:6px 12px;vertical-align:middle}
.ws-t th{background:#dcecfc;color:#0d2a57;text-align:center}
.ws-t td:first-child{text-align:center}
[class*="st-key-wscard"]{border:2px solid #4a98e0;border-radius:16px;background:#fff;padding:0 16px 18px;overflow:hidden}
.ws-head{background:#dcecfc;margin:0 -16px 6px;padding:12px 18px;color:#0d2a57;font-weight:800;font-size:1.25rem}
.ws-step{color:#0d2a57;font-weight:700;font-size:1.1rem;margin:6px 0}
.ws-step b{display:inline-block;width:1.7em;height:1.7em;line-height:1.7em;border-radius:50%;background:#1a73d1;color:#fff;text-align:center;margin-right:10px}
[class*="st-key-wscard"] [data-testid="stFileUploaderDropzone"]{border:2px dashed #4a98e0;border-radius:14px;background:#f7fbff;
 flex-direction:column;justify-content:center;text-align:center;padding:22px}
[class*="st-key-wscard"] [data-testid="stFileUploaderDropzone"] button{background:#1a73d1;color:#fff;border:0;font-weight:700}
[class*="st-key-wsrows"]{border:1.5px solid #1d4f91;border-radius:10px;overflow:hidden;gap:0}
[class*="st-key-wsrows"] [data-testid="stHorizontalBlock"]{flex-wrap:nowrap;gap:0;border-top:1px solid #1d4f91;align-items:center}
[class*="st-key-wsrows"] [data-testid="stColumn"]{min-width:0;padding:3px 10px}
[class*="st-key-wsrows"] input{text-align:center}
.ws-th{display:flex;background:#cfe4fb;color:#0d2a57;font-weight:700;text-align:center}.ws-th div{flex:1;padding:6px}
[class*="st-key-wsgo"] button{display:block;margin:6px auto;width:min(100%,400px);background:#1c9447;border:0;color:#fff;border-radius:14px;padding:12px}
[class*="st-key-wsgo"] button p{font-size:1.3rem;font-weight:800}
[class*="st-key-wsgo"],[class*="st-key-wsgo"] .stElementContainer{width:100%!important}
[class*="st-key-wsgo"] [data-testid="stFormSubmitButton"]{display:flex;justify-content:center;width:100%}
/* ghi đè chữ chung của khung tải ảnh trong app (WEBP, 200MB) cho đúng phiếu này */
[class*="st-key-wscard"] [data-testid="stFileUploaderDropzone"]>span>button::after{content:"Chọn file tải lên"!important}
[class*="st-key-wscard"] [data-testid="stFileUploaderDropzoneInstructions"]::before{content:"Tải ảnh hoặc file CTCT  |  JPG, PNG (tối đa 10MB), PDF (tối đa 3MB)"!important}
</style>"""


def sheet_html(info, name="", cls=""):
    t = '<div class="ws-ban">🧪 ' + html.escape(info["title"]) + "</div>"
    t += f'<div class="ws-who">Họ và tên: <span>{html.escape(name) or "&nbsp;"}</span> Lớp: <span>{html.escape(cls) or "&nbsp;"}</span></div>'
    t += "".join(f"<p>{x}</p>" for x in info["intro"])
    t += '<div class="ws-wrap"><table class="ws-t"><tr>' + "".join(f"<th>{c}</th>" for c in info["head"]) + "</tr>"
    t += "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in info["rows"]) + "</table></div>"
    return t + "".join(info["after"])
