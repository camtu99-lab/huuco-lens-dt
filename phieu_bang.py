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
.ws-ban{background:#daecfa;border:2px solid #b4d4eb;border-radius:16px;padding:16px;display:flex;gap:18px;justify-content:center;align-items:center;
 color:#0b2a5b;font-weight:800;font-size:1.6rem;margin-bottom:14px}
.ws-ban svg,.ws-head svg{flex:none}
.ws-who{display:flex;gap:14px;align-items:center;color:#0b1f44;font-weight:700;margin-bottom:8px}
.ws-who span{border:1px solid #c3ccda;border-radius:10px;background:#fff;padding:5px 14px;font-weight:400;min-width:110px}
.ws-who span.ws-name{flex:1}
.ws-wrap{overflow-x:auto;margin-bottom:6px}
.ws-t{width:100%;border-collapse:collapse;background:#fff;color:#0b1f44}
.ws-t th,.ws-t td{border:1.5px solid #1f4677!important;padding:6px 14px;vertical-align:middle}
.ws-t th{background:#d8eafe;color:#0b1f44;text-align:center}
.ws-t td:first-child{text-align:center}
[class*="st-key-wscard"]{border:2px solid #4a98e0;border-radius:16px;background:#fff;padding:0 18px 18px;overflow:hidden}
.ws-head{background:#dcedfc;margin:0 -18px 6px;padding:12px 20px;display:flex;gap:14px;align-items:center;color:#0b2a5b;font-weight:800;font-size:1.35rem}
.ws-step{color:#0b2a5b;font-weight:700;font-size:1.15rem;margin:6px 0}
.ws-step b{display:inline-block;width:1.7em;height:1.7em;line-height:1.7em;border-radius:50%;background:#1a78d2;color:#fff;text-align:center;margin-right:12px}
[class*="st-key-wscard"] [data-testid="stFileUploaderDropzone"]{border:2px dashed #8cb3dc!important;border-radius:14px;background:#fcfcfd!important;
 display:flex;flex-direction:column!important;align-items:center;justify-content:center;text-align:center;padding:14px;gap:4px}
[class*="st-key-wscard"] [data-testid="stFileUploaderDropzone"]::before{content:"";order:0;width:66px;height:54px;background:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%231a78d2' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M7 18H6a4 4 0 0 1-.6-7.96A6 6 0 0 1 17 8.5 4.8 4.8 0 0 1 18 18h-1'/%3E%3Cpath d='M12 21v-9M8.5 15L12 11.5 15.5 15'/%3E%3C/svg%3E") center/contain no-repeat}
[class*="st-key-wscard"] [data-testid="stFileUploaderDropzoneInstructions"]{order:1;display:block!important;margin:0!important}
[class*="st-key-wscard"] [data-testid="stFileUploaderDropzoneInstructions"]>*{display:none!important}
[class*="st-key-wscard"] [data-testid="stFileUploaderDropzoneInstructions"]::before{content:"Tải ảnh hoặc file CTCT"!important;display:block;color:#0b1f44!important;font-size:1.15rem!important;font-weight:700}
[class*="st-key-wscard"] [data-testid="stFileUploaderDropzoneInstructions"]::after{content:"JPG, PNG, PDF (ảnh tối đa 10MB, PDF tối đa 3MB)";display:block;color:#6b7280;font-size:.95rem}
[class*="st-key-wscard"] [data-testid="stFileUploaderDropzone"]>span{order:2}
[class*="st-key-wscard"] [data-testid="stFileUploaderDropzone"]>span>button{background:#1672d0!important;border:0!important;border-radius:10px!important;box-shadow:none!important;min-width:250px}
[class*="st-key-wscard"] [data-testid="stFileUploaderDropzone"]>span>button::after{content:"⬆  Chọn file tải lên"!important}
[class*="st-key-wsrows"]{border:1.5px solid #1f4677;border-radius:10px;overflow:hidden;gap:0!important;background:#fff}
[class*="st-key-wsrows"] [data-testid="stHorizontalBlock"]{flex-wrap:nowrap;gap:0;border-top:1px solid #1f4677;align-items:stretch}
[class*="st-key-wsrows"] [data-testid="stColumn"]{min-width:0;padding:4px 16px;display:flex;flex-direction:column;justify-content:center;color:#0b1f44}
[class*="st-key-wsrows"] [data-testid="stColumn"]+[data-testid="stColumn"]{border-left:1px solid #1f4677}
[class*="st-key-wsrows"] [data-testid="stColumn"] p{margin:0}
[class*="st-key-wsrows"] [data-baseweb="input"],[class*="st-key-wsrows"] [data-baseweb="base-input"],[class*="st-key-wsrows"] input{background:#fff!important;text-align:center}
[class*="st-key-wsrows"] [data-baseweb="input"]{border:1px solid #c3ccda!important;border-radius:10px}
[class*="st-key-wsrows"] [data-testid="InputInstructions"]{display:none}
.ws-th{display:flex;background:#cce5fb;color:#0b1f44;font-weight:700;text-align:center}.ws-th div{flex:1;padding:7px}
.ws-th div+div{border-left:1px solid #1f4677}
[class*="st-key-wsgo"],[class*="st-key-wsgo"] .stElementContainer{width:100%!important}
[class*="st-key-wsgo"] [data-testid="stFormSubmitButton"]{display:flex;justify-content:center;width:100%}
[class*="st-key-wsgo"] button{width:min(100%,400px)!important;margin:6px auto;background:#21a14c!important;border:0!important;color:#fff!important;border-radius:14px;padding:13px;box-shadow:none!important}
[class*="st-key-wsgo"] button p{font-size:1.35rem;font-weight:800}
[class*="st-key-wsgo"] button p::before{content:"";display:inline-block;width:1.3em;height:1.3em;margin-right:12px;vertical-align:-.25em;background:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='white'%3E%3Cpath d='M22 2L2 10.5l6.5 2.5L18 6l-7.5 8.5V21l3.5-4.5 4.5 2z'/%3E%3C/svg%3E") center/contain no-repeat}
[data-testid="stForm"]:has([class*="st-key-wscard"]){background:#fefefe!important;padding:14px!important;border-radius:16px}
[class*="st-key-wsrows"] [data-testid="stMarkdownContainer"]{margin-bottom:0!important}
[class*="st-key-wsrows"] .stElementContainer{margin:0!important}
[class*="st-key-wsrows"] [data-testid="stVerticalBlock"]{gap:0!important;justify-content:center}
/* Khóa màu theo hình mẫu, kể cả khi app đang ở nền tối */
html body .block-container [data-testid="stForm"]:has([class*="st-key-wscard"]){background:#fefefe!important;color-scheme:light}
html body .block-container [data-testid="stForm"]:has([class*="st-key-wscard"]) *, html body .block-container .ws-wrap, html body .block-container .ws-wrap *{color:#0b1f44!important;-webkit-text-fill-color:#0b1f44!important}
html body .block-container [data-testid="stForm"]:has([class*="st-key-wscard"]) .ws-ban, html body .block-container [data-testid="stForm"]:has([class*="st-key-wscard"]) .ws-head, html body .block-container [data-testid="stForm"]:has([class*="st-key-wscard"]) .ws-step{color:#0b2a5b!important;-webkit-text-fill-color:#0b2a5b!important}
html body .block-container [data-testid="stForm"]:has([class*="st-key-wscard"]) .ws-step b, html body .block-container [data-testid="stForm"]:has([class*="st-key-wscard"]) [data-testid="stFileUploaderDropzone"] button, html body .block-container [data-testid="stForm"]:has([class*="st-key-wscard"]) [data-testid="stFileUploaderDropzone"] button *, html body .block-container [data-testid="stForm"]:has([class*="st-key-wscard"]) [data-testid="stFileUploaderDropzone"] button::after,
html body .block-container [data-testid="stForm"]:has([class*="st-key-wscard"]) [class*="st-key-wsgo"] button, html body .block-container [data-testid="stForm"]:has([class*="st-key-wscard"]) [class*="st-key-wsgo"] button *{color:#fff!important;-webkit-text-fill-color:#fff!important}
html body .block-container [data-testid="stForm"]:has([class*="st-key-wscard"]) [data-testid="stFileUploaderDropzoneInstructions"]::after{color:#6b7280!important;-webkit-text-fill-color:#6b7280!important}
html body .block-container [data-testid="stForm"]:has([class*="st-key-wscard"]) [data-testid="stFileUploaderDropzoneInstructions"]::before{-webkit-text-fill-color:#0b1f44!important}
html body .block-container [data-testid="stForm"]:has([class*="st-key-wscard"]) [class*="st-key-wsrows"] :is([data-baseweb="input"],[data-baseweb="base-input"],[data-testid="stTextInputRootElement"],input){background:#fff!important;background-color:#fff!important;box-shadow:none!important}
html body .block-container [data-testid="stForm"]:has([class*="st-key-wscard"]) [class*="st-key-wsrows"] :is([data-testid="stTextInputRootElement"],[data-baseweb="input"]){border:1px solid #c3ccda!important;border-radius:10px!important}
html body .block-container [data-testid="stForm"]:has([class*="st-key-wscard"]) [class*="st-key-wsrows"] input{caret-color:#0b1f44!important}
html body .block-container [data-testid="stForm"]:has([class*="st-key-wscard"]) [class*="st-key-wsrows"] input::placeholder{color:#6b7280!important;-webkit-text-fill-color:#6b7280!important}
</style>"""

FLASK = ('<svg width="48" height="52" viewBox="0 0 48 52"><path d="M17 4h14M20 4v15L6 43q-3 6 4 6h28q7 0 4-6L28 19V4" fill="#fff" stroke="#1f5fa8" stroke-width="3" stroke-linejoin="round" stroke-linecap="round"/>'
         '<path d="M13 33h22l7 12q1 3-3 3H9q-4 0-3-3z" fill="#2b8fe0"/></svg>')
CLOUD = ('<svg width="56" height="40" viewBox="0 0 56 40"><path d="M14 38a13 13 0 0 1-2-26 17 17 0 0 1 32-1 13.500 13.500 0 0 1-1 27z" fill="#1a78d2"/>'
         '<path d="M28 31V16M21 22l7-7 7 7" stroke="#fff" stroke-width="4.5" fill="none"/></svg>')


def sheet_html(info, name="", cls=""):
    t = '<div class="ws-ban">' + FLASK + html.escape(info["title"]) + "</div>"
    t += f'<div class="ws-who">Họ và tên: <span class="ws-name">{html.escape(name) or "&nbsp;"}</span> Lớp: <span>{html.escape(cls) or "&nbsp;"}</span></div>'
    t += "".join(f"<p>{x}</p>" for x in info["intro"])
    t += '<div class="ws-wrap"><table class="ws-t"><tr>' + "".join(f"<th>{c}</th>" for c in info["head"]) + "</tr>"
    t += "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in info["rows"]) + "</table></div>"
    return t + "".join(info["after"])
