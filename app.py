import base64
import copy
import csv
import hashlib
from formula_input import formula_to_smiles, condensed_to_smiles, smiles_to_condensed
try:
    from formula_input import smiles_to_structural
except ImportError:   # formula_input.py cũ chưa được cập nhật: vẫn chạy, chỉ không đổi sang công thức cấu tạo
    def smiles_to_structural(smi):
        return None
import hmac
import html
import io
import json
import math
import random
import re
import threading
import time
import unicodedata
from datetime import datetime

import streamlit as st
import streamlit.components.v1 as components
from google import genai
from google.genai import errors, types
from PIL import Image
from collections import Counter

from rdkit import Chem, RDLogger
from rdkit.Chem import Descriptors, Draw, rdMolDescriptors
from rdkit.Chem.EnumerateStereoisomers import EnumerateStereoisomers, StereoEnumerationOptions

import classroom as cr
import rxdraw
import history_store as hs
import loi_ctct as lc
import i18n
import tachlop
import mophong
import phieu_bang as pb
from i18n import tx

RDLogger.DisableLog("rdApp.*")

MODEL = st.secrets.get("GEMINI_MODEL", "gemini-2.5-flash")
MAX_PER_SESSION = int(st.secrets.get("MAX_PER_SESSION", 0) or 0)   # 0 = không giới hạn lượt gọi AI mỗi phiên
MAX_PER_DAY = int(st.secrets.get("MAX_PER_DAY", 0) or 0)   # 0 = không giới hạn; tính theo từng học sinh có tên
BENCH_MAX = int(st.secrets.get("BENCH_MAX", 30))

APP_NAME = st.secrets.get("APP_NAME", "ChemOrg")
APP_ICON = st.secrets.get("APP_ICON", "🧪")

st.set_page_config(page_title=APP_NAME, page_icon=APP_ICON, layout="wide", initial_sidebar_state="auto")
_NEED_CR = ["HW_MAX", "activity_submission_files", "submit_activity_file", "submit_quiz", "set_questions", "activity_states", "is_sequential", "grade_activity", "attempts", "reset_attempts",
            "set_activity_files", "refresh_mastery", "parse_ai_activities", "AUTO_QUIZ", "save_review", "reviews", "review_prompt", "make_teacher_token", "verify_teacher_token", "teacher_salt", "parse_teacher_token", "tid_of", "owned_codes"]
_missing = [n for n in _NEED_CR if not hasattr(cr, n)]
if _missing:      # app.py và classroom.py phải cùng một bản: báo rõ thay vì để app sập khó hiểu
    st.error("Hai tệp của app đang lệch phiên bản: **classroom.py** trên máy chủ còn là bản cũ (thiếu: " + ", ".join(_missing[:3]) + "…). "
             "Hãy thay cả ba tệp **app.py**, **classroom.py**, **history_store.py** bằng bản trong file ZIP mới nhất rồi Reboot app.")
    st.stop()

# Kiểm tra đủ file cùng một phiên bản (hay quên chép lại history_store.py / classroom.py / i18n.py khi cập nhật).
_OLD = [n for n, ok in (("classroom.py", all(hasattr(cr, x) for x in ("make_auth", "is_student", "register", "profile", "read_history", "weak_by_student", "split_student"))),
                        ("history_store.py", hasattr(hs, "tbl_read")), ("i18n.py", hasattr(i18n, "install"))) if not ok]
if _OLD:
    st.error("Các file của app chưa cùng phiên bản. File còn là bản cũ: " + ", ".join(_OLD) + ". Hãy chép LẠI TẤT CẢ file trong bản zip mới "
             "(app.py, classroom.py, history_store.py, i18n.py) lên cùng thư mục rồi khởi động lại app.")
    st.stop()

# Ngôn ngữ (vi / bi / en) được nhớ trong địa chỉ trang (?lang=bi) để tải lại vẫn còn.
try:
    _q_lang = st.query_params.get("lang")
except Exception:
    _q_lang = None
if "lang" not in st.session_state:
    st.session_state["lang"] = "vi"
i18n.install()

# Lưu bền bằng Google Sheets nếu secrets có HISTORY_SHEET_ID và [gcp_service_account]; không thì dùng tệp cục bộ.
try:
    _sa = None
    if st.secrets.get("GCP_SERVICE_ACCOUNT_JSON"):      # cách dễ nhất: dán nguyên nội dung file .json vào một chuỗi
        import json as _json
        _sa = _json.loads(st.secrets["GCP_SERVICE_ACCOUNT_JSON"])
    elif "gcp_service_account" in st.secrets:            # hoặc từng trường theo bảng TOML
        _sa = dict(st.secrets["gcp_service_account"])
    if _sa and st.secrets.get("HISTORY_SHEET_ID"):
        if isinstance(_sa.get("private_key"), str):      # phòng khi dấu xuống dòng bị dán thành \\n chữ
            _sa["private_key"] = _sa["private_key"].replace("\\n", "\n")
        hs.configure_sheets(st.secrets["HISTORY_SHEET_ID"], _sa)
except Exception as _e:
    hs.last_error = f"{type(_e).__name__}: {str(_e)[:200]}"

# Danh tính duy nhất của phiên: st.session_state["auth"] = None (khách) hoặc dict từ cr.make_auth (học sinh / giáo viên).
# Học sinh giữ đăng nhập khi tải lại trang bằng mã ký (?tk=...), không chứa PIN; giáo viên luôn nhập lại mã sau khi tải lại trang.
_SECRET = str(st.secrets.get("APP_SECRET", "") or st.secrets.get("TEACHER_CODE", "") or st.secrets.get("GEMINI_API_KEY", ""))
_TEACHER_CODE = str(st.secrets.get("TEACHER_CODE", "") or "")
cr.LEGACY_OPEN = not _TEACHER_CODE      # chưa có mã chung (quản trị): lớp cũ chưa có chủ vẫn hiện cho giáo viên và có thể nhận
st.session_state.setdefault("auth", None)


def _ls_write(tok):
    """Ghi (hoặc xóa nếu tok rỗng) mã ký ghi nhớ đăng nhập vào bộ nhớ trình duyệt của thiết bị này."""
    body = ("L.setItem('molsnap_tk'," + json.dumps(tok) + ")") if tok else "L.removeItem('molsnap_tk')"
    components.html("<script>try{const L=window.parent.localStorage;" + body + "}catch(e){}</script>", height=0)


def _flush_token_push():
    t = st.session_state.pop("_tk_push", None)
    if t is not None:
        _ls_write(t)


if st.session_state["auth"] is None and not st.session_state.get("_tk_tried"):
    st.session_state["_tk_tried"] = True
    _tk, _v, _tv = None, None, False
    try:
        _tk = st.query_params.get("tk")
        _v = cr.verify_token(_SECRET, _tk) if _tk else None
        _tv = cr.parse_teacher_token(_SECRET, _tk, _TEACHER_CODE) if (_tk and not _v) else None
    except Exception:
        pass
    if _v:
        st.session_state["auth"] = cr.make_auth(cr.STUDENT, _v[0], _v[1])
    elif _tv:
        st.session_state["auth"] = cr.make_auth(cr.TEACHER, _tv[1], "" if _tv[0] == "*" else _tv[0])
        try:
            st.query_params.pop("tk", None)           # mã giáo viên không để lại trên địa chỉ trang
        except Exception:
            pass
    elif _tk:
        st.session_state["_tk_push"] = ""             # mã hỏng/hết hạn: xóa khỏi máy
if st.session_state["auth"] is None and not st.session_state.get("_ls_read"):
    st.session_state["_ls_read"] = True
    try:
        _has_tk = bool(st.query_params.get("tk"))
    except Exception:
        _has_tk = True
    if not _has_tk:      # vào trang mới: nếu máy này đã lưu mã ký thì chuyển tới địa chỉ có ?tk=… để đăng nhập tự động
        components.html("<script>try{const t=window.parent.localStorage.getItem('molsnap_tk');const u=new URL(window.parent.location.href);"
                        "if(t&&!u.searchParams.get('tk')){u.searchParams.set('tk',t);window.parent.location.replace(u.toString());}}catch(e){}</script>", height=0)
_flush_token_push()

RULES = """Bạn là giáo viên Hóa hữu cơ Việt Nam kiêm chuyên gia nhận dạng công thức. Quy ước trong SGK Việt Nam: công thức khai triển/thu gọn (CH3-CH2-OH, CH3COOH), công thức khung (mỗi đầu mút/đỉnh là C, H gắn vào C không vẽ), vòng benzen vẽ lục giác với 3 liên kết đôi xen kẽ hoặc có vòng tròn bên trong, C6H5- hoặc Ph là phenyl, nhóm chức như -OH, -CHO, -COOH, -COO-, -CO-, -NH2, -NO2, -C≡N, -X. Đếm cẩn thận số C, vị trí nhánh và nhóm thế trên vòng (o-, m-, p-). Danh pháp dùng cách đọc tiếng Việt theo SGK (metan, etanol, propan-2-ol, axit etanoic, etanal, benzen, phenol, anilin, toluen, etyl axetat...), kèm tên thường gọi nếu có."""

FMT = """Chỉ trả về MỘT đối tượng JSON, không markdown, không lời dẫn, các khóa:
{"smiles":"SMILES chuẩn (không có H tường minh)","do_tin_cay":số 0-1,"ten_danh_phap":"tên thay thế/IUPAC đọc kiểu SGK Việt Nam","ten_thuong_goi":"tên thông thường hoặc rỗng","loai_hop_chat":"ví dụ: ancol no đơn chức","nhom_chuc":["..."],"trang_thai_nhiet_do":"thể ở điều kiện thường, nhận xét nhiệt độ sôi/tan","tinh_tan":"tính tan trong nước và trong dung môi thường gặp (etanol, ete...): nêu rõ tan nhiều, ít tan hay không tan; chỉ ghi độ tan bằng số khi chắc chắn, không chắc thì nói rõ, không bịa số","tinh_chat_vat_ly":["..."],"tinh_chat_hoa_hoc":["phản ứng đặc trưng kèm phương trình ngắn, điều kiện"],"dieu_che_ung_dung":["..."],"dong_phan":"nhận xét ngắn nếu có ý nghĩa","luu_y":["điều chưa chắc chắn trong ảnh, nét vẽ mơ hồ, cảnh báo an toàn"]}
Nếu ảnh không phải công thức hóa học hoặc không đọc được, đặt "smiles":"" và giải thích trong luu_y."""

SUB = str.maketrans("0123456789", "₀₁₂₃₄₅₆₇₈₉")


@st.cache_resource
def get_client():
    return genai.Client(api_key=st.secrets["GEMINI_API_KEY"])


def to_jpeg(file_bytes: bytes, max_side: int = 1400) -> bytes:
    img = Image.open(io.BytesIO(file_bytes))
    try:
        from PIL import ImageOps
        img = ImageOps.exif_transpose(img)
    except Exception:
        pass
    img = img.convert("RGB")
    img.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=85)
    return buf.getvalue()


AI_CACHE_MAX, AI_CACHE_TTL = 400, 24 * 3600


@st.cache_resource
def _ai_cache():
    return {"d": {}, "lock": threading.Lock()}


def _ai_key(contents, temperature):
    h = hashlib.sha256(f"{MODEL}|{temperature}".encode())
    for c in contents:
        if isinstance(c, str):
            h.update(c.encode("utf-8"))
        else:
            data = getattr(getattr(c, "inline_data", None), "data", None)
            h.update(data if data else repr(c).encode("utf-8"))
        h.update(b"\x00")
    return h.hexdigest()


def ask_ai(contents, temperature=None, lang_note=True, cache=True):
    """Gọi Gemini có nhớ kết quả: cùng nội dung + cùng ngôn ngữ trong 24 giờ thì dùng lại, không tốn lượt gọi AI.
    lang_note: thêm chỉ thị song ngữ/tiếng Anh theo ngôn ngữ đang chọn."""
    contents = list(contents) if isinstance(contents, (list, tuple)) else [contents]
    note = i18n.ai_note() if lang_note else ""
    if note:
        contents.append(note)
    key = None
    if cache:
        try:
            key = _ai_key(contents, temperature)
        except Exception:
            key = None
    box = _ai_cache()
    if key:
        with box["lock"]:
            hit = box["d"].get(key)
        if hit and time.time() - hit[0] < AI_CACHE_TTL:
            return copy.deepcopy(hit[1])
    out = _ask_ai_raw(contents, temperature)
    if key:
        with box["lock"]:
            if len(box["d"]) >= AI_CACHE_MAX:
                box["d"].pop(next(iter(box["d"])))
            box["d"][key] = (time.time(), copy.deepcopy(out))
    return out


def _ask_ai_raw(contents, temperature=None):
    """Gọi Gemini, tự thử lại khi máy chủ quá tải (503) hoặc hết lượt tạm thời (429), rồi chuyển sang mô hình dự phòng."""
    models = [MODEL]
    fb = st.secrets.get("GEMINI_FALLBACK_MODEL", "gemini-3.5-flash-lite")
    if fb and fb != MODEL:
        models.append(fb)
    last = None
    for m in models:
        for i in range(3):
            try:
                resp = get_client().models.generate_content(
                    model=m,
                    contents=contents,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        **({} if temperature is None else {"temperature": temperature}),
                    ),
                )
                text = (resp.text or "").replace("```json", "").replace("```", "").strip()
                return json.loads(text[text.index("{"): text.rindex("}") + 1])
            except errors.ServerError as e:
                last = e
                time.sleep(2 * (i + 1))
            except errors.ClientError as e:
                code = getattr(e, "code", None)
                if code == 429:
                    last = e
                    time.sleep(3 * (i + 1))
                elif code == 404:
                    last = e
                    break  # mô hình này không còn dùng được, chuyển sang mô hình tiếp theo
                else:
                    raise
    raise last


VOICE_PROMPT = ("Chép lại đúng lời nói trong đoạn ghi âm bằng tiếng Việt. Người nói là giáo viên hoặc học sinh nói về Hóa học. "
                "Chỉ trả về nội dung đã chép, không giải thích, không thêm gì. Viết công thức hóa học bằng ký hiệu chuẩn với chỉ số là số thường, "
                "ví dụ H2SO4, CuSO4, NaOH, C4H8O2, CH3COOH; nói 'cộng' thì viết +, nói 'tạo thành' hoặc 'ra' trong phương trình thì viết ->. "
                "Nếu không có lời nói hoặc không nghe rõ thì trả về chuỗi rỗng.")


def voice_to_text(audio_bytes, mime="audio/wav"):
    """Chuyển giọng nói thành chữ bằng Gemini (thử lại khi quá tải, chuyển mô hình dự phòng)."""
    models = [MODEL]
    fb = st.secrets.get("GEMINI_FALLBACK_MODEL", "gemini-3.5-flash-lite")
    if fb and fb != MODEL:
        models.append(fb)
    last = None
    for m in models:
        for i in range(2):
            try:
                resp = get_client().models.generate_content(model=m, contents=[types.Part.from_bytes(data=audio_bytes, mime_type=mime), VOICE_PROMPT + i18n.voice_note()],
                                                            config=types.GenerateContentConfig(temperature=0))
                return (resp.text or "").strip().strip('"').strip()
            except errors.ServerError as e:
                last = e; time.sleep(2 * (i + 1))
            except errors.ClientError as e:
                last = e
                if getattr(e, "code", None) == 429:
                    time.sleep(3 * (i + 1))
                else:
                    break
    raise last


def apply_voice(key):
    """Gọi ngay TRƯỚC ô nhập: đưa chữ đã nhận từ giọng nói vào ô (không sửa được ô sau khi nó đã vẽ trong cùng lần chạy)."""
    v = st.session_state.pop("_vp_" + key, None)
    if v:
        st.session_state[key] = v


def _voice_component():
    """Nút ghi âm tự dừng khi người nói im lặng (thư mục voice_component). None nếu thư mục chưa được tải lên."""
    import os
    d = os.path.join(os.path.dirname(os.path.abspath(__file__)), "voice_component")
    if not os.path.isfile(os.path.join(d, "index.html")):
        return None
    try:
        return components.declare_component("molsnap_voice", path=d)
    except Exception:
        return None


_VOICE_CMP = _voice_component()


def voice_input(key, chat=False, compact=False, msg=None):
    """Bấm micro một lần, nói xong tự dừng rồi chuyển thành chữ, điền vào ô nhập có khóa `key` (hoặc gửi vào khung chat).
    Nếu không có thư mục voice_component thì dùng ô ghi âm có sẵn của Streamlit (phải bấm dừng).
    compact: nút thu gọn để đặt cùng hàng với ô gõ; msg: khung (container) hiện thông báo/lỗi, để không bị kẹt trong cột hẹp."""
    import hashlib
    from contextlib import nullcontext
    box = msg if msg is not None else nullcontext()
    ph = st.session_state.get("vh_" + key)
    if _VOICE_CMP is not None:
        res = _VOICE_CMP(key="vc_" + key, default=None, compact=compact)
        if not res or res.get("id") == ph:
            return
        st.session_state["vh_" + key] = res.get("id")
        if res.get("err") or not res.get("wav"):
            with box:
                st.warning("Không mở được micro. Hãy cho phép trình duyệt dùng micro cho trang này.")
            return
        data = base64.b64decode(res["wav"])
    elif hasattr(st, "audio_input"):
        with st.expander("🎤 Nhập bằng giọng nói", expanded=bool(ph)):
            a = st.audio_input("Bấm micro để nói, nói xong bấm dừng", key="vi_" + key)
            if a is None:
                return
            data = a.getvalue(); h = hashlib.md5(data).hexdigest()
            if ph == h:
                return
            st.session_state["vh_" + key] = h
    else:   # bản Streamlit cũ chưa có ô ghi âm
        return
    if len(data) > 3_000_000:
        with box:
            st.warning("Đoạn ghi âm quá dài, hãy nói ngắn hơn (dưới khoảng 1 phút).")
        return
    with box:
        with st.spinner("Đang chuyển giọng nói thành chữ…"):
            try:
                text = voice_to_text(data)
            except Exception:
                text = None
                st.error("Chưa chuyển được giọng nói thành chữ (có thể Gemini đang quá tải hoặc hết hạn mức). Hãy thử lại sau.")
                return
        if not text:
            st.warning("Không nghe rõ, hãy nói lại gần micro hơn.")
            return
    st.session_state["pending_chat" if chat else "_vp_" + key] = text
    st.rerun()


def voice_text_input(key, label, placeholder=""):
    """Ô gõ tay và nút nói cùng một hàng (nút thu gọn). Không có thành phần ghi âm riêng thì nút nói nằm ngay dưới ô gõ."""
    apply_voice(key)
    if _VOICE_CMP is None:
        v = st.text_input(label, key=key, placeholder=placeholder)
        voice_input(key)
        return v
    with st.container(key="vrow_" + key):
        col_txt, col_mic = st.columns([1, 0.001], vertical_alignment="bottom", gap="small")
        with col_txt:
            v = st.text_input(label, key=key, placeholder=placeholder)
    msg = st.container()   # thông báo/lỗi của nút nói hiện đủ rộng ngay dưới hàng này
    with col_mic:
        voice_input(key, compact=True, msg=msg)
    return v


def analyze_image(file_bytes: bytes):
    prompt = (
        RULES
        + "\n\nĐây là ảnh chụp công thức cấu tạo viết tay. Hãy nhận dạng đúng một chất hữu cơ trong ảnh. "
        + "Chép ĐÚNG như hình vẽ, KHÔNG tự sửa lỗi hóa trị và không thêm hoặc bớt nguyên tử. "
        + "Nếu hình vẽ sai (ví dụ nguyên tử C có 5 liên kết) vẫn ghi SMILES đúng theo hình và nêu rõ lỗi trong luu_y.\n"
        + FMT
    )
    return ask_ai([types.Part.from_bytes(data=to_jpeg(file_bytes), mime_type="image/jpeg"), prompt], temperature=0)


def analyze_smiles(smiles: str):
    prompt = (
        RULES
        + f"\n\nChất có SMILES: {smiles}\nGiữ nguyên SMILES này trong khóa \"smiles\", đặt do_tin_cay=1 và cung cấp tên cùng tính chất.\n"
        + FMT
    )
    res = bank_enrich(ask_ai([prompt]), smiles)
    bad = name_check(res, smiles)
    if bad.get("ten_nghi_sai"):   # tên lệch số C: hỏi lại một lần (không dùng bộ nhớ đệm) rồi mới bỏ tên
        retry = bank_enrich(ask_ai([prompt + f"\nLưu ý: tên '{bad['ten_nghi_sai']}' sai số nguyên tử C. Đếm lại C trong SMILES rồi đặt tên lại."], cache=False), smiles)
        bad2 = name_check(retry, smiles)
        return retry if not bad2.get("ten_nghi_sai") else bad
    return bad


def chem_numbers(smiles: str):
    """Tính trực tiếp bằng RDKit, không phụ thuộc AI."""
    mol = Chem.MolFromSmiles(smiles)
    if mol is None:
        return None, None
    formula = rdMolDescriptors.CalcMolFormula(mol)
    pretty = "".join(c.translate(SUB) if c.isdigit() else c for c in formula)
    molh = Chem.AddHs(mol)
    cnt = {}
    for a in molh.GetAtoms():
        cnt[a.GetSymbol()] = cnt.get(a.GetSymbol(), 0) + 1
    dbe = None
    if cnt.get("C"):
        x = sum(cnt.get(k, 0) for k in ("F", "Cl", "Br", "I"))
        dbe = (2 * cnt["C"] + 2 + cnt.get("N", 0) + cnt.get("P", 0) - cnt.get("H", 0) - x) / 2
    return mol, {"formula": pretty, "mass": Descriptors.MolWt(mol), "dbe": dbe}


def bullets(title, items):
    if items:
        st.markdown(f"**{title}**")
        for t in [items] if isinstance(items, str) else items:
            st.markdown(f"- {t}")


def render(r: dict, from_image: bool):
    smiles = (r.get("smiles") or "").strip()
    if not smiles:
        st.warning("Chưa nhận dạng được công thức trong ảnh.")
    mol, num = chem_numbers(smiles) if smiles else (None, None)
    if smiles and mol is None:
        st.error("Mã SMILES không hợp lệ. Hãy nhập lại công thức ở mục Nhập công thức.")
    c1, c2 = st.columns(2)
    with c1:
        if mol is not None:
            st.image(Draw.MolToImage(mol, size=(420, 300)))
    with c2:
        if smiles:
            st.markdown("**SMILES**")
            st.code(smiles, language=None)
        if r.get("ten_danh_phap"):
            st.markdown(f"**Tên (danh pháp):** {r['ten_danh_phap']}")
        if r.get("ten_thuong_goi"):
            st.markdown(f"**Tên thường gọi:** {r['ten_thuong_goi']}")
        if r.get("loai_hop_chat"):
            st.markdown(f"**Loại hợp chất:** {r['loai_hop_chat']}")
        if num:
            st.markdown(f"**Công thức phân tử:** {num['formula']}")
            st.markdown(f"**Khối lượng mol:** {num['mass']:.2f} g/mol")
            if num["dbe"] is not None:
                k = num["dbe"]
                st.markdown(f"**Độ bất bão hòa (k):** {int(k) if k == int(k) else k}")
        if r.get("tinh_tan"):
            _tt = r["tinh_tan"]
            st.markdown("**Tính tan:** " + (" ".join(str(x) for x in _tt) if isinstance(_tt, list) else str(_tt)))
    if from_image and isinstance(r.get("do_tin_cay"), (int, float)):
        p = max(0.0, min(1.0, float(r["do_tin_cay"])))
        st.progress(p, text=f"Độ tin cậy nhận dạng: {round(p * 100)}%")
    if r.get("nhom_chuc"):
        st.markdown("**Nhóm chức:** " + " · ".join(r["nhom_chuc"]))
    bullets("Trạng thái, nhiệt độ", r.get("trang_thai_nhiet_do"))
    bullets("Tính chất vật lí", r.get("tinh_chat_vat_ly"))
    bullets("Tính chất hóa học", r.get("tinh_chat_hoa_hoc"))
    bullets("Điều chế và ứng dụng", r.get("dieu_che_ung_dung"))
    bullets("Đồng phân", r.get("dong_phan"))
    if r.get("luu_y"):
        st.info("Lưu ý: " + " • ".join([r["luu_y"]] if isinstance(r["luu_y"], str) else r["luu_y"]))
    bank_hint_ui(r)


# ---------------- Phản ứng hóa học ----------------
RULES_RX = """Bạn là giáo viên Hóa học Việt Nam. Hãy đọc phương trình phản ứng (viết tay hoặc gõ) và phân loại theo cách của SGK Việt Nam (Hóa 8-12). Các loại thường gặp: phản ứng thế (thế halogen, thế nitro, thế brom vào phenol...), cộng (cộng H2, Br2, HX, H2O), tách (tách H2O, tách HX, tách H2), trùng hợp, trùng ngưng, trime hóa (3 axetilen → benzen), đime hóa, oxi hóa hoàn toàn (đốt cháy), oxi hóa không hoàn toàn, oxi hóa - khử, hóa hợp, phân hủy, trao đổi, trung hòa, este hóa, thủy phân, xà phòng hóa, tráng bạc, lên men, quang hợp, cracking, đề hiđro hóa, hiđro hóa. Một phản ứng có thể thuộc nhiều loại cùng lúc; hãy nêu loại chính trước. Chỉ ghi thêm loại \"oxi hóa - khử\" cho phản ứng mà SGK Việt Nam coi là oxi hóa - khử (đốt cháy, kim loại với axit/muối, KMnO4, K2Cr2O7, tráng bạc, oxi hóa ancol/anđehit, nhiệt phân tạo đơn chất, phản ứng có chất khử/chất oxi hóa mạnh...). KHÔNG ghi \"oxi hóa - khử\" cho phản ứng thế halogen, nitro hóa, este hóa, cộng HX/X2/H2O, tách H2O/HX, thủy phân, trùng hợp dù số oxi hóa của cacbon có thay đổi. Đọc kỹ hệ số và điều kiện (nhiệt độ, xúc tác, áp suất). QUY TẮC TÁCH SẢN PHẨM VÀ TÌNH HUỐNG (rất quan trọng, áp dụng cho MỌI phương trình hữu cơ và vô cơ): 
(1) Nếu một phản ứng cho nhiều sản phẩm đồng phân vị trí thì MỖI sản phẩm là MỘT phần tử riêng của "phan_ung" (cùng chất tham gia và điều kiện), ghi san_pham_loai là "chính" hoặc "phụ" và ty_le nếu SGK có số liệu. Các trường hợp thường gặp: thế vào vòng benzen khi đã có nhóm đẩy electron (-CH3, -C2H5, -OH, -NH2, -OCH3, halogen) cho ortho và para, nhóm hút electron (-NO2, -COOH, -CHO, -SO3H) cho meta; cộng HX/H2O vào anken bất đối xứng theo quy tắc Mac-côp-nhi-côp (chính/phụ); tách HX/H2O theo quy tắc Zai-xép (chính/phụ); thế halogen vào ankan có nhiều vị trí thế. Ví dụ toluen + Br2 có bột Fe: o-bromtoluen (khoảng 41%) và p-bromtoluen (khoảng 59%), mỗi chất một phương trình có HBr; không ghi duy nhất một đồng phân và không ghi công thức mơ hồ như C6H4BrCH3. Chỉ ghi ty_le khi chắc chắn theo SGK hoặc số liệu quen thuộc, không bịa số.
(2) Nếu người dùng GÕ chất tham gia mà KHÔNG ghi điều kiện, và sản phẩm phụ thuộc điều kiện thì trả về TẤT CẢ tình huống thường gặp trong SGK, mỗi tình huống là phần tử riêng có dieu_kien rõ ràng và tinh_huong ngắn (ví dụ "Có bột Fe" hoặc "Chiếu sáng, đun nóng"), tình huống phổ biến nhất đặt trước, và ghi vào luu_y rằng đề chưa nêu điều kiện. Ví dụ: toluen + Br2 gồm (a) bột Fe, t°: thế vào vòng ở vị trí o và p, (b) ánh sáng hoặc đun nóng: thế ở nhóm -CH3 tạo benzyl bromua C6H5CH2Br; toluen + HNO3 đặc (H2SO4 đặc, t°) cho o- và p-nitrotoluen, nitro hóa tiếp cho 2,4,6-trinitrotoluen (TNT); benzen + Cl2 (Fe) cho clobenzen, còn (ánh sáng) cho hexacloxiclohexan; phenol + dung dịch Br2 cho 2,4,6-tribromphenol; etanol + H2SO4 đặc (140°C cho đietyl ete, 170°C cho etilen); ankan + Cl2 (ánh sáng). 
(3) Nếu người dùng ĐÃ ghi điều kiện thì chỉ làm đúng điều kiện đó (vẫn tách đồng phân theo (1)). Nếu đầu vào là ảnh thì chỉ phân tích những phương trình có trong ảnh, không thêm tình huống không có trong ảnh. Nếu phản ứng chỉ có một sản phẩm và một điều kiện thì chỉ một phần tử như bình thường. Với muối/bazơ vô cơ dùng SMILES dạng ion, ví dụ NaOH là [Na+].[OH-], HCl là Cl, H2O là O, O2 là O=O, H2 là [H][H]."""

RFMT = """Chỉ trả về MỘT đối tượng JSON, không markdown, không lời dẫn.
QUAN TRỌNG: hãy đọc và phân tích TẤT CẢ các phương trình phản ứng có trong ảnh (kể cả khi ảnh gồm nhiều câu, nhiều bài tập hoặc một chuỗi phản ứng), theo thứ tự từ trên xuống dưới, từ trái sang phải. Mỗi phương trình là MỘT phần tử riêng trong "phan_ung". Tuyệt đối không bỏ sót, không gộp nhiều phương trình làm một và không chỉ chọn riêng một phương trình. Nếu ảnh chỉ có một phương trình thì "phan_ung" có đúng 1 phần tử.
{"phan_ung":[{"nhan":"nhãn đầy đủ của phương trình trong ảnh; nếu ảnh có nhiều câu thì ghi kèm câu, ví dụ Câu 1 - (1), Câu 2 - (3); ảnh chỉ có một câu thì ghi (1); không có nhãn thì để rỗng",
"phuong_trinh":"phương trình đọc được, viết dạng chữ, dùng -> giữa hai vế",
"chat_tham_gia":[{"he_so":số nguyên,"ten":"tên chất","cong_thuc":"công thức phân tử","smiles":"SMILES"}],
"san_pham":[{"he_so":số nguyên,"ten":"","cong_thuc":"","smiles":""}],
"dieu_kien":"nhiệt độ, xúc tác... hoặc rỗng",
"tinh_huong":"tên ngắn của tình huống/điều kiện khi đề chưa nêu điều kiện hoặc phản ứng có nhiều hướng, ví dụ 'Có bột Fe' hoặc 'Chiếu sáng'; rỗng nếu chỉ có một cách xảy ra",
"san_pham_loai":"chính, phụ, ortho, para, meta... khi phản ứng cho nhiều sản phẩm đồng phân; rỗng nếu chỉ một sản phẩm",
"ty_le":"tỉ lệ phần trăm nếu SGK có số liệu, ví dụ 59%; rỗng nếu không chắc chắn",
"xuc_tac":{"bat_buoc":true nếu theo SGK phản ứng KHÔNG xảy ra (hoặc gần như không xảy ra) khi thiếu xúc tác, ngược lại false,"chat":"xúc tác cần dùng, ví dụ Ni, H2SO4 đặc, Fe, enzim, MnO2, V2O5; rỗng nếu không có xúc tác","vai_tro":"1 câu: xúc tác làm gì và vì sao thiếu nó thì không phản ứng; rỗng nếu không bắt buộc"},
"loai_phan_ung":["loại chính","loại phụ nếu có"],
"giai_thich":"ĐÚNG MỘT câu ngắn (tối đa 30 từ) theo mẫu: Nếu cho A phản ứng với B trong điều kiện C thì thu được D (nêu sản phẩm chính hoặc vị trí thế/cộng nếu có). Ví dụ: Nếu cho toluen phản ứng với brom trong điều kiện có bột sắt thì thu được hỗn hợp sản phẩm thế brom chủ yếu vào vị trí para và ortho. Không giải thích dài, không ghi lại phương trình, không lặp lại loại phản ứng",
"phuong_trinh_can_bang":"phương trình đã cân bằng đúng nếu ảnh chưa cân bằng hoặc sai, ngược lại để rỗng",
"oxi_hoa_khu":{"la_oxi_hoa_khu":true nếu có nguyên tố thay đổi số oxi hóa, ngược lại false,
 "chat_oxi_hoa":["công thức chất oxi hóa (chất nhận electron, chứa nguyên tố bị khử); mảng rỗng nếu không phải phản ứng oxi hóa - khử"],
 "chat_khu":["công thức chất khử (chất nhường electron, chứa nguyên tố bị oxi hóa); mảng rỗng nếu không phải phản ứng oxi hóa - khử"],
 "so_oxi_hoa":[{"cong_thuc":"công thức đúng như trong chat_tham_gia hoặc san_pham, mỗi chất ở cả hai vế một mục","nguyen_to":[{"kh":"ký hiệu nguyên tố","so":số nguyên là số oxi hóa (âm, 0 hoặc dương),"n":số nguyên tử của nguyên tố đó mang số oxi hóa này trong MỘT phân tử hoặc ion}]}]},
"luu_y":["điều chưa chắc chắn khi đọc phương trình này, ví dụ hệ số hoặc chất bị mờ"]}
 ],
"de_bai":[{"nhan":"Câu 1","yeu_cau":"chép lại đầy đủ phần yêu cầu/câu hỏi của câu đó trong ảnh, không chép lại các phương trình"}],
"luu_y_chung":["chỉ ghi lỗi đọc ảnh như chữ mờ, bị cắt; TUYỆT ĐỐI không ghi đáp án, lời giải hay số lượng phương trình; để mảng rỗng nếu không có"]}
"de_bai" là mảng rỗng nếu ảnh chỉ có phương trình mà không có câu hỏi hay yêu cầu nào; nếu ảnh có đề bài thì mỗi câu một phần tử.
Mỗi phần tử của "phan_ung" có đầy đủ các trường như trên và được phân tích độc lập với các phần tử khác.
Về xuc_tac: chỉ tính chất xúc tác thật sự (Ni, Pt, Pd, Fe, AlCl3, H2SO4 đặc làm xúc tác, H+, enzim, MnO2, V2O5, HgSO4...). Ánh sáng, nhiệt độ, áp suất, tia lửa điện và các chất phản ứng (AgNO3/NH3, Br2, KMnO4, NaOH...) KHÔNG phải xúc tác. Chỉ đặt bat_buoc true khi thiếu xúc tác thì phản ứng không xảy ra theo SGK.
Về cong_thuc: viết công thức phân tử gọn, chỉ số là số thường (H2SO4, [Ag(NH3)2]OH, CH2OH(CHOH)4COONH4), ion ghi điện tích sau dấu mũ (Fe^3+, SO4^2-, NH4^+, OH^-, Ag^+); không ghi kèm tên, trạng thái hay chữ giải thích trong cong_thuc.
Về chất hữu cơ: smiles phải đúng đồng phân với tên chất (1,2-đibrompropan là CC(Br)CBr, không phải 1,3). Trường ten chỉ ghi tên chất; điều chưa chắc ghi vào luu_y.
Về chat_oxi_hoa và chat_khu: ghi đúng chuỗi cong_thuc của chất đó như trong chat_tham_gia.
Về tác nhân chỉ ghi trên mũi tên: nếu chất khử hoặc chất oxi hóa chỉ được ghi trên mũi tên (LiAlH4, NaBH4...) và phương trình trong ảnh không tự cân bằng được vì thiếu tác nhân đó, thì giữ tên tác nhân trong dieu_kien và thêm vào chat_tham_gia chất tương đương [H] (cong_thuc "[H]", ten "hiđro mới sinh [H] (từ LiAlH4)", smiles "[H]") với he_so đủ để cân bằng, ví dụ glucose bị khử thành sobitol thì thêm 2 [H]. Tương tự dùng [O] cho chất oxi hóa chỉ ghi trên mũi tên (KMnO4, K2Cr2O7...). Nếu H2, O2 đã ghi rõ trong phương trình thì giữ nguyên.
Về hệ số có chữ n (6nCO2, nC6H12O6): he_so ghi phần số nguyên (6, hoặc 1 nếu chỉ có n); phuong_trinh vẫn chép nguyên văn.
Về oxi_hoa_khu (áp dụng cho từng phương trình): liệt kê MỌI nguyên tố của MỌI chất (kể cả nguyên tố không đổi số oxi hóa) để tổng số nguyên tử và tổng số oxi hóa khớp công thức và điện tích của chất đó. Nếu trong một chất cùng một nguyên tố có nhiều số oxi hóa khác nhau (ví dụ C trong chất hữu cơ) thì ghi mỗi số oxi hóa một mục riêng với n tương ứng. Chất đơn chất có số oxi hóa 0. Ion ghi theo điện tích của ion.
Nếu không có phương trình phản ứng nào hoặc không đọc được, trả về "phan_ung" là mảng rỗng và giải thích trong luu_y_chung."""


def fix_structures(res):
    """Viết lại công thức chất hữu cơ mạch hở theo đúng SMILES (hình vẽ), để công thức, phương trình và hình luôn khớp nhau."""
    for r in reactions_of(res):
        try:
            rxdraw.fix_positions(r)   # SMILES phải đúng vị trí o-/m-/p- ghi trong tên chất
        except Exception:
            pass
        new = {}
        for sp in (r.get("chat_tham_gia") or []) + (r.get("san_pham") or []):
            old, smi = str(sp.get("cong_thuc") or ""), sp.get("smiles") or ""
            cond = smiles_to_condensed(smi)
            got, want = rx_parse_formula(old), _species_atoms_charge(sp)
            if not cond or got is None or want is None or got[0] != want[0]:
                continue   # SMILES khác số nguyên tử thì không dùng để sửa
            typed = condensed_to_smiles(old)
            if typed and typed != Chem.MolToSmiles(Chem.MolFromSmiles(smi), isomericSmiles=False):
                note = f"Đã sửa công thức {old} thành {cond} cho khớp cấu tạo. Hãy đối chiếu với tên chất."
                r["luu_y"] = _as_list(r.get("luu_y")) + [note]
            sp["cong_thuc"] = new[old] = cond
        if not new:
            continue
        pat = re.compile("(?<![A-Za-z=≡()\\[\\]-])(" + "|".join(map(re.escape, sorted(new, key=len, reverse=True))) + ")(?![A-Za-z0-9=≡()\\[\\]]|-(?!>))")
        swap = lambda t: pat.sub(lambda m: new[m.group(1)], str(t or ""))
        # hệ số viết liền trước công thức (2C2H5OH) được tách ra để thay đúng
        for k in ("phuong_trinh", "phuong_trinh_can_bang"):
            if r.get(k):
                r[k] = swap(re.sub(r"(^|\+\s*|->\s*|→\s*)(\d+)(?=[A-Z])", r"\1\2 ", r[k]))
        ox = r.get("oxi_hoa_khu") or {}
        for k in ("chat_oxi_hoa", "chat_khu"):
            if ox.get(k):
                ox[k] = [new.get(f, f) for f in _as_list(ox[k])]
        for it in ox.get("so_oxi_hoa") or []:
            it["cong_thuc"] = new.get(it.get("cong_thuc"), it.get("cong_thuc"))
    return res


def upscale_small(img_bytes, target=1600):
    """Ảnh nhỏ/mờ (chụp màn hình, cắt từ tài liệu) được phóng to và thêm viền trắng để AI đọc đúng chữ, chỉ số và điều kiện trên mũi tên."""
    try:
        img = Image.open(io.BytesIO(img_bytes)).convert("RGB")
        if max(img.size) < target:
            k = min(4.0, target / max(img.size))
            img = img.resize((int(img.width * k), int(img.height * k)), Image.LANCZOS)
        pad = max(24, max(img.size) // 40)
        canvas = Image.new("RGB", (img.width + 2 * pad, img.height + 2 * pad), "white")
        canvas.paste(img, (pad, pad))
        buf = io.BytesIO()
        canvas.save(buf, "PNG")
        return buf.getvalue()
    except Exception:
        return img_bytes


RX_COPY_RULE = ("QUY TẮC ĐỌC ẢNH: chép ĐÚNG phương trình đang có trong ảnh (chất, hệ số, điều kiện ghi trên và dưới mũi tên), tuyệt đối không thay bằng "
                "phản ứng khác mà bạn nghĩ là hợp lý. Điều kiện trên/dưới mũi tên (nhiệt độ, xúc tác như C, Ni, Fe...) đưa vào dieu_kien. "
                "Hình lục giác có vòng tròn hoặc ba liên kết đôi xen kẽ là benzen C6H6 (smiles c1ccccc1). Hệ số viết liền trước công thức (3HC≡CH) là he_so. "
                "Ví dụ: ảnh '3HC≡CH --(600°C, C)--> vòng benzen' thì chat_tham_gia là axetilen he_so 3 (CH≡CH, C2H2), san_pham là benzen he_so 1, "
                "dieu_kien '600°C, xúc tác C'; không được trả về phản ứng cộng H2. Nếu ảnh có HAI chất trở lên nối bằng dấu + mà KHÔNG có mũi tên và sản phẩm (ví dụ 'toluen + Br2') thì hiểu đó là các chất tham gia của một phản ứng: giữ đúng các chất trong ảnh, tự xác định sản phẩm theo SGK và áp dụng quy tắc (2) khi đề không ghi điều kiện (trả về tất cả tình huống thường gặp), ghi vào luu_y rằng ảnh không có mũi tên và sản phẩm do app tự xác định. Nếu ảnh chỉ có MỘT chất (không có dấu + , mũi tên và sản phẩm) thì trả \"phan_ung\" là mảng rỗng và ghi vào luu_y_chung rằng ảnh chưa có phương trình; KHÔNG tự bịa chất tham gia hay sản phẩm (ví dụ không tự thêm H2). Nếu hai dòng trong ảnh là cùng một phản ứng viết theo hai cách "
                "(công thức cấu tạo và công thức phân tử) thì chỉ ghi MỘT phần tử.\n")


RX_PRECHECK = ("Nhìn ảnh và trả về MỘT đối tượng JSON, không lời dẫn: "
               '{"co_mui_ten":true nếu trong ảnh có ít nhất một mũi tên phản ứng (→, ⟶, ⇌, đường kẻ có đầu mũi tên) nối chất tham gia với sản phẩm, ngược lại false,'
               '"co_dau_cong":true nếu có dấu + giữa các chất, ngược lại false,'
               '"cong_thuc_doc_duoc":"chép nguyên văn những gì thấy trong ảnh"}. '
               "Chỉ mô tả đúng cái nhìn thấy, không suy luận, không thêm chất nào.")


def image_has_reaction(img_bytes):
    """Kiểm tra cứng trước khi phân tích: ảnh chỉ có MỘT công thức (ví dụ chỉ HC≡CH) thì không có phương trình, tránh AI tự bịa thêm H2 và sản phẩm."""
    try:
        chk = ask_ai([types.Part.from_bytes(data=to_jpeg(upscale_small(img_bytes), 1600), mime_type="image/jpeg"), RX_PRECHECK],
                     temperature=0, lang_note=False)
        if isinstance(chk, dict) and chk.get("co_mui_ten") is False and chk.get("co_dau_cong") is False:
            return False, str(chk.get("cong_thuc_doc_duoc") or "").strip()
    except Exception:
        pass
    return True, ""


def analyze_reaction(img_bytes, text):
    head = RULES_RX + "\n\n"
    if img_bytes:
        ok, seen = image_has_reaction(img_bytes)
        if not ok:
            return {"phan_ung": [], "de_bai": [], "_v": RX_BUILD,
                    "luu_y_chung": ["Ảnh chỉ có một công thức" + (f" ({seen})" if seen else "") +
                                    ", chưa có mũi tên và sản phẩm nên chưa có phương trình để phân tích. "
                                    "Hãy chụp đủ cả phương trình (chất tham gia → sản phẩm), hoặc gõ phương trình vào ô nhập."]}
        prompt = head + RX_COPY_RULE + "Đây là ảnh có một hoặc nhiều phương trình phản ứng hóa học. Hãy xử lý đầy đủ tất cả.\n" + RFMT
        # ảnh nhiều phương trình có chữ nhỏ hơn nên giữ độ phân giải cao hơn
        res = ask_ai([types.Part.from_bytes(data=to_jpeg(upscale_small(img_bytes), 2400), mime_type="image/jpeg"), prompt], temperature=0)
    else:
        res = ask_ai([head + f"Phương trình người dùng GÕ (áp dụng đầy đủ quy tắc tách sản phẩm và tình huống): {text}\n" + RFMT])
    res["_v"] = RX_BUILD
    fix_structures(res)
    try:   # ảnh có đề bài: giải luôn các câu hỏi dựa trên dữ kiện đã phân tích; lỗi thì vẫn giữ phần phân tích phương trình
        sol = solve_questions(res)
        if sol:
            res["loi_giai"] = sol
    except Exception as e:
        res["loi_giai_loi"] = f"{type(e).__name__}: {e}"[:300]
    return res


RX_BUILD = "2026-12-16 · tách sản phẩm và tình huống v6"   # hiện trên màn hình để biết app đang chạy bản nào


RULES_SOLVE = """Bạn là giáo viên Hóa học Việt Nam. Hãy giải từng câu hỏi dưới đây theo chương trình SGK Việt Nam (Hóa 8-12), chỉ dựa vào các câu hỏi và các phương trình đã được phân tích (số oxi hóa, chất oxi hóa, chất khử đã được máy kiểm chứng). Giải thích và kết luận của từng phản ứng phải khớp với dữ kiện đã phân tích, không được mâu thuẫn với chúng.
Nguyên tắc cần nhớ: glucose thể hiện tính khử khi nhóm -CHO bị oxi hóa (tráng bạc, phản ứng với Cu(OH)2 khi đun nóng, làm mất màu nước brom); glucose bị khử bằng H2/Ni, LiAlH4, NaBH4 là thể hiện tính oxi hóa, không phải tính khử; thủy phân, lên men, quang hợp được phân loại theo tên gọi của phản ứng và không tính là glucose thể hiện tính khử.
Với câu yêu cầu sắp xếp hoặc liệt kê theo thứ tự, "dap_an" là dãy số thứ tự phản ứng viết liền theo đúng thứ tự đề yêu cầu (tăng dần nếu đề nói tăng dần). Với câu chọn các phản ứng thỏa điều kiện, "dap_an" là dãy số thứ tự các phản ứng thỏa, viết liền, tăng dần."""

SOLVE_FMT = """Chỉ trả về MỘT đối tượng JSON, không markdown, không lời dẫn:
{"cau":[{"nhan":"Câu 1","tieu_de":"tiêu đề ngắn của câu, ví dụ: Sắp xếp các phản ứng theo tên gọi",
"nguyen_tac":"1-2 câu nguyên tắc hoặc kiến thức dùng để giải, có thể rỗng",
"cot_ket_luan":"tên cột cuối của bảng, ví dụ: Tên phản ứng hoặc Kết luận",
"phan_tich":[{"phan_ung":"số thứ tự phản ứng trong đề, ví dụ (1)","giai_thich":"1 câu ngắn","ket_luan":"nhãn rất ngắn, tối đa 3 từ: với câu chọn phản ứng thì ghi 'Tính khử' hoặc 'Không' (hoặc nhãn tương ứng với đề); với câu phân loại thì ghi tên phản ứng"}],
"ket_luan_cau":"1 câu kết luận",
"dap_an":"đáp án cuối cùng đúng định dạng đề yêu cầu, ví dụ 1324 hoặc 125"}]}
Mỗi câu hỏi trong đề là một phần tử của "cau", mỗi phản ứng của câu đó là một dòng trong "phan_tich"."""


def rx_facts(items):
    """Tóm tắt từng phương trình (kèm kết quả oxi hóa - khử đã kiểm chứng) để đưa cho bước giải đề."""
    lines = []
    for it in items:
        info = []
        a = redox_analysis(it)
        if a and a.get("ok"):
            if a["redox"]:
                kf, of = list(dict.fromkeys(f for f, *_ in a["khu"])), list(dict.fromkeys(f for f, *_ in a["oxh"]))
                both = [f for f in kf if f in of]
                kf, of = [f for f in kf if f not in both], [f for f in of if f not in both]
                txt = f"oxi hóa - khử (chất khử: {', '.join(kf) or 'không có'}; chất oxi hóa: {', '.join(of) or 'không có'}"
                if both:   # chất vừa nhường vừa nhận e trong cùng phản ứng không khử một chất oxi hóa khác
                    txt += f"; {', '.join(both)} tự oxi hóa - khử nội phân tử, không có chất nào khác nhận electron từ nó nên KHÔNG tính là thể hiện tính khử đối với chất khác"
                info.append(txt + ")")
            else:
                info.append("không phải phản ứng oxi hóa - khử")
        lines.append(f'- [{it.get("nhan") or "?"}] {it.get("phuong_trinh") or ""} | điều kiện: {it.get("dieu_kien") or "không"}'
                     f' | loại: {", ".join(str(x) for x in (it.get("loai_phan_ung") or []))}' + (" | " + "; ".join(info) if info else ""))
    return "\n".join(lines)


def solve_questions(res):
    """Giải các câu hỏi có trong ảnh. Trả về None nếu ảnh không có đề bài."""
    items = reactions_of(res)
    qs = [q for q in ((res or {}).get("de_bai") or []) if isinstance(q, dict) and q.get("yeu_cau")]
    if not items or not qs:
        return None
    prompt = (RULES_SOLVE + "\n\nCÁC CÂU HỎI TRONG ẢNH:\n" + "\n".join(f'- {q.get("nhan") or ""}: {q["yeu_cau"]}' for q in qs)
              + "\n\nCÁC PHƯƠNG TRÌNH ĐÃ PHÂN TÍCH:\n" + rx_facts(items) + "\n\n" + SOLVE_FMT)
    out = ask_ai([prompt], temperature=0.1)
    return out if isinstance(out, dict) and out.get("cau") else None


def reactions_of(res):
    """Danh sách phản ứng trong kết quả AI. Hỗ trợ cả dạng cũ (một phản ứng nằm trực tiếp trong kết quả)."""
    if not isinstance(res, dict):
        return []
    lst = res.get("phan_ung")
    if isinstance(lst, list):
        return [x for x in lst if isinstance(x, dict)]
    return [res] if (res.get("chat_tham_gia") or res.get("san_pham") or res.get("phuong_trinh")) else []


def atom_balance(species):
    """Đếm nguyên tử và điện tích mỗi vế bằng RDKit. Trả về None nếu có SMILES lỗi."""
    tot, charge = {}, 0
    for coef, smi in species:
        mol = Chem.MolFromSmiles(smi or "")
        if mol is None:
            return None
        for a in Chem.AddHs(mol).GetAtoms():
            tot[a.GetSymbol()] = tot.get(a.GetSymbol(), 0) + coef
            charge += coef * a.GetFormalCharge()
    return tot, charge


def to_int(v):
    try:
        return max(1, int(v))
    except Exception:
        return 1


def _norm_formula(f):
    """Đưa công thức về dạng so khớp: bỏ khoảng trắng, mũi tên khí/kết tủa, đổi chỉ số dưới/trên về ký tự thường."""
    return re.sub(r"[\s↑↓]", "", str(f or "")).translate(str.maketrans("₀₁₂₃₄₅₆₇₈₉⁺⁻", "0123456789+-"))


def _species_atoms_charge(sp):
    """Đếm nguyên tử và điện tích của một chất từ SMILES bằng RDKit. None nếu SMILES không đọc được."""
    mol = Chem.MolFromSmiles(sp.get("smiles") or "")
    if mol is None:
        return None
    cnt = {}
    for a in Chem.AddHs(mol).GetAtoms():
        cnt[a.GetSymbol()] = cnt.get(a.GetSymbol(), 0) + 1
    return cnt, sum(a.GetFormalCharge() for a in mol.GetAtoms())


def _fmt_ox(v):
    return f"+{v}" if v > 0 else str(v)


_SUPERS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")


def _rx_part_counts(p):
    """Đếm nguyên tử của một công thức không có điện tích, ví dụ Ca(OH)2, [Ag(NH3)2]OH. None nếu không đọc được."""
    toks = re.findall(r"[A-Z][a-z]?|\d+|[()\[\]]", p)
    if not toks or "".join(toks) != p:
        return None
    ptable = Chem.GetPeriodicTable()
    stack, i = [{}], 0
    while i < len(toks):
        t = toks[i]
        if t in "([":
            stack.append({})
        elif t in ")]":
            if len(stack) < 2:
                return None
            grp, mult = stack.pop(), 1
            if i + 1 < len(toks) and toks[i + 1].isdigit():
                mult = int(toks[i + 1]); i += 1
            for k, v in grp.items():
                stack[-1][k] = stack[-1].get(k, 0) + v * mult
        elif t.isdigit():
            return None
        else:
            try:
                ptable.GetAtomicNumber(t)
            except Exception:
                return None
            n = 1
            if i + 1 < len(toks) and toks[i + 1].isdigit():
                n = int(toks[i + 1]); i += 1
            stack[-1][t] = stack[-1].get(t, 0) + n
        i += 1
    return stack[0] if len(stack) == 1 else None


def rx_parse_formula(f):
    """Công thức dạng chữ (Ca(OH)2, [Ag(NH3)2]OH, CuSO4.5H2O, Fe^3+, NH4+) -> (số nguyên tử từng nguyên tố, điện tích).
    Trả về None nếu không đọc chắc được (ví dụ có chỉ số n)."""
    s = re.sub(r"([⁰¹²³⁴⁵⁶⁷⁸⁹]*)([⁺⁻])", lambda m: "^" + m.group(1).translate(_SUPERS) + m.group(2).translate(str.maketrans("⁺⁻", "+-")), str(f or ""))
    s = _norm_formula(s)
    s = re.sub(r"\((?:s|l|g|aq|r|k|dd)\)$", "", s)
    charge = 0
    m = re.search(r"\^\{?(\d*)([+-])\}?$", s)
    if m:
        charge = int(m.group(1) or 1) * (1 if m.group(2) == "+" else -1)
        s = s[:m.start()]
    else:
        m = re.search(r"(\d*)([+-])$", s)
        if m and m.start() > 0:
            pre, d, sign = s[:m.start()], m.group(1), (1 if m.group(2) == "+" else -1)
            if d and (re.fullmatch(r"[A-Z][a-z]?", pre) or pre[-1] in ")]"):
                charge, s = int(d) * sign, pre          # Fe2+, [Cu(NH3)4]2+
            else:
                charge, s = sign, s[:m.start(2)]        # NH4+, OH-, Cl-
    s = re.sub(r"[-=≡]", "", s)
    if not s:
        return None
    total = {}
    for k, part in enumerate(re.split(r"[.·•]", s)):
        mult = 1
        mm = re.match(r"(\d+)(.*)$", part)
        if mm and k > 0:
            mult, part = int(mm.group(1)), mm.group(2)
        c = _rx_part_counts(part)
        if c is None:
            return None
        for el, n in c.items():
            total[el] = total.get(el, 0) + n * mult
    return total, charge


def _nullspace(A, ncols):
    """Không gian nghiệm của A·x = 0 trên số hữu tỉ."""
    from fractions import Fraction
    M = [[Fraction(x) for x in row] for row in A]
    piv, r = [], 0
    for c in range(ncols):
        p = next((i for i in range(r, len(M)) if M[i][c] != 0), None)
        if p is None:
            continue
        M[r], M[p] = M[p], M[r]
        M[r] = [x / M[r][c] for x in M[r]]
        for i in range(len(M)):
            if i != r and M[i][c] != 0:
                f = M[i][c]
                M[i] = [a - f * b for a, b in zip(M[i], M[r])]
        piv.append(c); r += 1
        if r == len(M):
            break
    out = []
    for fc in (c for c in range(ncols) if c not in piv):
        v = [Fraction(0)] * ncols
        v[fc] = Fraction(1)
        for row, pc in enumerate(piv):
            v[pc] = -M[row][fc]
        out.append(v)
    return out


def rx_balance_formulas(left, right):
    """Kiểm tra cân bằng từ công thức phân tử (không phụ thuộc SMILES). Trả về None nếu có công thức không đọc được,
    ngược lại {"ok": đã cân bằng chưa, "coefs": hệ số nguyên nhỏ nhất (vế trái rồi vế phải) hoặc None nếu không giải được}."""
    from math import gcd
    sp = []
    for sign, lst in ((1, left), (-1, right)):
        for x in lst:
            p = rx_parse_formula(x.get("cong_thuc"))
            if p is None:
                return None
            sp.append((sign, to_int(x.get("he_so")), p))
    if not sp:
        return None
    elems = sorted({e for _, _, (c, _) in sp for e in c})
    net = {e: sum(s * k * c.get(e, 0) for s, k, (c, _) in sp) for e in elems}
    ok = all(v == 0 for v in net.values()) and sum(s * k * ch for s, k, (_, ch) in sp) == 0
    coefs = None
    A = [[s * c.get(e, 0) for s, _, (c, _) in sp] for e in elems] + [[s * ch for s, _, (_, ch) in sp]]
    ns = _nullspace(A, len(sp))
    if len(ns) == 1:
        v = ns[0]
        if all(x > 0 for x in v) or all(x < 0 for x in v):
            den = 1
            for x in v:
                den = den * x.denominator // gcd(den, x.denominator)
            ints = [abs(int(x * den)) for x in v]
            g = 0
            for x in ints:
                g = gcd(g, x)
            coefs = [x // g for x in ints]
    return {"ok": ok, "coefs": coefs}


def rx_display_formula(sp):
    """Công thức hiển thị của một chất trong phương trình cân bằng: chất hữu cơ viết theo công thức cấu tạo thu gọn
    (C6H5-CH3, C6H5-COOK, CH3-CH2-OH...), không gom thành công thức phân tử. Chất vô cơ giữ nguyên (KMnO4, MnO2, KOH, H2O).
    Chỉ dùng cấu tạo khi số nguyên tử khớp công thức phân tử đã đọc; không chắc thì giữ công thức cũ."""
    cf = str(sp.get("cong_thuc") or "?")
    try:
        st_ = smiles_to_structural(sp.get("smiles") or "")
        got, want = rx_parse_formula(cf), _species_atoms_charge(sp)
    except Exception:
        return cf
    if not st_ or got is None or want is None or got[0] != want[0] or got[1] != want[1]:
        return cf
    return st_


def rx_equation(left, right, coefs):
    """Ghép phương trình từ công thức và hệ số (vế trái rồi vế phải). Chất hữu cơ viết theo công thức cấu tạo thu gọn."""
    side = lambda lst, cs: " + ".join((f"{k} " if k > 1 else "") + rx_display_formula(x) for x, k in zip(lst, cs))
    return side(left, coefs[:len(left)]) + " -> " + side(right, coefs[len(left):])


def rx_struct_text(text, left, right):
    """Đổi các công thức phân tử trong một dòng phương trình (AI đề xuất) sang công thức cấu tạo thu gọn của từng chất."""
    new = {}
    for sp in list(left) + list(right):
        old = str(sp.get("cong_thuc") or "")
        d = rx_display_formula(sp)
        if old and d != old:
            new[old] = d
    if not new or not text:
        return text
    pat = re.compile("(?<![A-Za-z=≡()\\[\\]-])(" + "|".join(map(re.escape, sorted(new, key=len, reverse=True))) + ")(?![A-Za-z0-9=≡()\\[\\]]|-(?!>))")
    return pat.sub(lambda m: new[m.group(1)], re.sub(r"(^|\+\s*|->\s*|→\s*)(\d+)(?=[A-Z])", r"\1\2 ", str(text)))


def redox_analysis(r):
    """Phân tích oxi hóa - khử từ số oxi hóa do AI đưa ra. AI chỉ cung cấp số oxi hóa; máy kiểm tra số nguyên tử và điện tích từng chất,
    rồi tự suy ra nguyên tố thay đổi, chất khử, chất oxi hóa và các quá trình oxi hóa, khử. Trả về None nếu thiếu số oxi hóa."""
    ox = r.get("oxi_hoa_khu") or {}
    left, right = r.get("chat_tham_gia") or [], r.get("san_pham") or []
    table = {}
    for item in ox.get("so_oxi_hoa") or []:
        ents = []
        for e in item.get("nguyen_to") or []:
            try:
                ents.append((str(e["kh"]).strip(), int(e["so"]), int(e["n"])))
            except Exception:
                return {"ok": False, "problems": [str(item.get("cong_thuc", "?"))]}
        table[_norm_formula(item.get("cong_thuc"))] = ents
    if not table or not left or not right:
        return None
    sides, bad, verified = [], [], True
    for lst in (left, right):
        side = []
        for sp in lst:
            ents = table.get(_norm_formula(sp.get("cong_thuc")))
            if not ents:
                return None
            chk = rx_parse_formula(sp.get("cong_thuc"))   # ưu tiên công thức; SMILES do AI sinh ra hay sai
            if chk is None:
                chk = _species_atoms_charge(sp)
            if chk is None:
                verified = False
            else:
                cnt, charge = chk
                have = {}
                for el, so, n in ents:
                    have[el] = have.get(el, 0) + n
                if have != cnt or sum(so * n for el, so, n in ents) != charge:
                    bad.append(sp.get("cong_thuc") or "?")
            side.append((to_int(sp.get("he_so")), sp.get("cong_thuc") or "", ents))
        sides.append(side)
    if bad:
        return {"ok": False, "problems": bad}
    fb = rx_balance_formulas(left, right)
    if fb and not fb["ok"] and fb["coefs"]:   # hệ số trong ảnh sai/thiếu thì dùng hệ số máy tự cân bằng
        nl = len(sides[0])
        sides = [[(fb["coefs"][i], f, e) for i, (_, f, e) in enumerate(sides[0])],
                 [(fb["coefs"][nl + i], f, e) for i, (_, f, e) in enumerate(sides[1])]]
    # Đếm số nguyên tử của từng nguyên tố theo từng số oxi hóa (nhân hệ số), rồi triệt tiêu phần giống nhau giữa hai vế;
    # phần còn lại ở vế trái chuyển thành phần còn lại ở vế phải chính là sự thay đổi số oxi hóa thật sự.
    before, after = {}, {}
    for side, dest in ((sides[0], before), (sides[1], after)):
        for k, f, ents in side:
            for el, so, n in ents:
                dest.setdefault(el, Counter())[so] += k * n
    rem_b, rem_a = {}, {}
    for el in set(before) & set(after):
        rem_b[el], rem_a[el] = before[el] - after[el], after[el] - before[el]
    changed = []
    for el in sorted(rem_b):
        if rem_b[el] and rem_a[el]:
            up, down = max(rem_a[el]) > min(rem_b[el]), min(rem_a[el]) < max(rem_b[el])
            changed.append({"el": el, "before": sorted(rem_b[el]), "after": sorted(rem_a[el]),
                            "kind": "tự oxi hóa – khử" if up and down else "tăng (bị oxi hóa)" if up else "giảm (bị khử)" if down else "thay đổi"})
    khu, oxh, half = [], [], []
    for _, f, ents in sides[0]:
        for el, so, n in ents:
            if el not in rem_b or so not in rem_b[el]:
                continue   # số oxi hóa này không đổi qua phản ứng
            hi = [a for a in rem_a[el] if a > so]
            lo = [a for a in rem_a[el] if a < so]
            if hi:
                t = min(hi); khu.append((f, el, so, t)); half.append(("Quá trình oxi hóa", f"{el}({_fmt_ox(so)}) → {el}({_fmt_ox(t)}) + {t - so}e"))
            if lo:
                t = max(lo); oxh.append((f, el, so, t)); half.append(("Quá trình khử", f"{el}({_fmt_ox(so)}) + {so - t}e → {el}({_fmt_ox(t)})"))
    seen = set()
    half = [h for h in half if not (h in seen or seen.add(h))]
    return {"ok": True, "verified": verified, "redox": bool(changed), "changed": changed, "khu": khu, "oxh": oxh, "half": half}


def _redox_box(oxi, red, half=(), note=""):
    """Khung chất oxi hóa / chất khử. oxi, red: danh sách (công thức, chi tiết) đã escape; half: các nửa quá trình."""
    item = lambda f, d: f'<b>{f}</b>' + (f'<span>{d}</span>' if d else "")
    role = lambda cls, ttl, lst: (f'<div class="rxrole {cls}"><small>{ttl}</small>' + ("".join(item(f, d) for f, d in lst) or "<b>—</b>") + "</div>")
    out = ('<div class="rxredox"><div class="rxredhead">⚡ Phản ứng oxi hóa – khử</div><div class="rxroles">'
           + role("ox", "CHẤT OXI HÓA<br>nhận e · bị khử", oxi) + role("rd", "CHẤT KHỬ<br>nhường e · bị oxi hóa", red) + "</div>")
    if half:
        out += '<div class="rxhalf">' + "".join(f'<div><u>{html.escape(t)}</u>: {html.escape(_sub(s))}</div>' for t, s in half) + "</div>"
    if note:
        out += f'<div class="rxhalf" style="opacity:.8"><i>{html.escape(note)}</i></div>'
    st.markdown(out + "</div>", unsafe_allow_html=True)


def render_redox(r):
    a = redox_analysis(r)
    ox = r.get("oxi_hoa_khu") or {}
    ai_ox, ai_red = _as_list(ox.get("chat_oxi_hoa")), _as_list(ox.get("chat_khu"))
    D = {}   # công thức phân tử -> công thức cấu tạo thu gọn (chất hữu cơ)
    for sp in (r.get("chat_tham_gia") or []) + (r.get("san_pham") or []):
        f0 = str(sp.get("cong_thuc") or "")
        if f0:
            D[f0] = rx_display_formula(sp)
    show = lambda f: html.escape(_sub(D[f]) if D.get(f, f) != f else pretty(f))
    if a is None or not a["ok"]:
        if ox.get("la_oxi_hoa_khu") and (ai_ox or ai_red):   # số oxi hóa không kiểm chứng được: dùng kết luận của AI, ghi rõ
            _redox_box([(show(f), "") for f in ai_ox], [(show(f), "") for f in ai_red])
        elif a is not None:
            st.warning("Chưa xác định chắc số oxi hóa của: " + ", ".join(a["problems"]) + ". Hãy tự kiểm tra lại.")
        return
    if not a["redox"]:
        st.info("**Không phải** phản ứng oxi hóa khử.")
        return
    def fmt(lst):   # gom theo (chất, nguyên tố): C: +1, 0 → -1
        grp = {}
        for f, el, so, t in lst:
            g = grp.setdefault((f, el), ([], []))
            if so not in g[0]:
                g[0].append(so)
            if t not in g[1]:
                g[1].append(t)
        j = lambda v: ", ".join(_fmt_ox(x) for x in sorted(v))
        return [(show(f), f"{html.escape(el)}: {j(a)} → {j(b)}") for (f, el), (a, b) in grp.items()]
    both = [f for f in dict.fromkeys(f for f, *_ in a["khu"]) if any(f == g for g, *_ in a["oxh"])]
    note = (", ".join(html.unescape(show(f)) for f in both) + " vừa là chất khử vừa là chất oxi hóa (tự oxi hóa – khử).") if both else ""
    _redox_box(fmt(a["oxh"]), fmt(a["khu"]), a["half"], note)


def _balance_box(ok, eq, title=None):
    ttl = title or ("✓ Phương trình đã cân bằng" if ok else "Phương trình cân bằng đúng")
    st.markdown(f'<div class="rxbal {"ok" if ok else "no"}"><small>{html.escape(ttl)}</small><div class="eq">{_eq_html(eq)}</div></div>',
                unsafe_allow_html=True)


def render_balance(r, left, right):
    """Luôn hiện phương trình đã cân bằng. Kiểm tra bằng công thức phân tử; chỉ dùng SMILES khi công thức không đọc được."""
    fb = rx_balance_formulas(left, right)
    if fb is not None:
        if fb["ok"]:
            _balance_box(True, rx_equation(left, right, [to_int(x.get("he_so")) for x in left + right]))
        elif fb["coefs"]:
            st.warning("Phương trình trong ảnh **chưa cân bằng** (hệ số chưa đúng).")
            _balance_box(False, rx_equation(left, right, fb["coefs"]))
        else:
            st.warning("Phương trình **chưa cân bằng**.")
            if r.get("phuong_trinh_can_bang"):
                _balance_box(False, rx_struct_text(r["phuong_trinh_can_bang"], left, right), "Phương trình cân bằng (AI đề xuất)")
        return
    if re.search(r"[)\]]n\b|\bn[A-Z(]", " ".join(str(x.get("cong_thuc") or "") for x in left + right)):
        return   # có chỉ số n (polime, tinh bột...) nên không kiểm tra cân bằng được
    bl = atom_balance([(to_int(x.get("he_so")), x.get("smiles")) for x in left])
    br = atom_balance([(to_int(x.get("he_so")), x.get("smiles")) for x in right])
    if bl is not None and br is not None:
        if bl == br:
            _balance_box(True, rx_struct_text(r.get("phuong_trinh") or "", left, right))
        else:
            st.warning("Phương trình **chưa cân bằng**.")
            if r.get("phuong_trinh_can_bang"):
                _balance_box(False, rx_struct_text(r["phuong_trinh_can_bang"], left, right), "Phương trình cân bằng (AI đề xuất)")
    elif r.get("phuong_trinh_can_bang"):
        _balance_box(False, rx_struct_text(r["phuong_trinh_can_bang"], left, right), "Phương trình cân bằng (AI đề xuất, chưa kiểm tra)")


# ---------------- Phản ứng BẮT BUỘC có xúc tác mới xảy ra ----------------
_CP = {k: Chem.MolFromSmarts(v) for k, v in {
    "anken": "[CX3]=[CX3]", "ankin": "[CX2]#[CX2]", "arene": "c1ccccc1", "andehit": "[CX3H1](=O)[#6,#1]", "xeton": "[#6][CX3](=O)[#6]",
    "axit": "[CX3](=O)[OX2H1]", "ancol": "[CX4][OX2H]", "este": "[#6][CX3](=O)[OX2][#6]", "ete": "[CX4][OX2][CX4]",
    "phenol": "c[OX2H]", "anilin": "c[NX3H2]", "ankyl_halogenua": "[CX4][Cl,Br,I]"}.items()}


def _nf(sp):
    return re.sub(r"\s+|\((?:l|g|s|aq|k|r)\)", "", str((sp or {}).get("cong_thuc") or ""))


def _nfs(sp):
    """Các cách ghi công thức của một chất để so khớp quy tắc: công thức đã ghi và công thức phân tử tính từ SMILES
    (cong_thuc có thể đã được đổi sang dạng cấu tạo như CH≡CH nên không còn là C2H2)."""
    out = {_nf(sp)}
    try:
        m = Chem.MolFromSmiles((sp or {}).get("smiles") or "")
        if m is not None:
            out.add(rdMolDescriptors.CalcMolFormula(m))
    except Exception:
        pass
    return out


class _RxCtx:
    def __init__(self, r):
        L, R = r.get("chat_tham_gia") or [], r.get("san_pham") or []
        self.Rf, self.Pf = set().union(*(_nfs(x) for x in L)), set().union(*(_nfs(x) for x in R))
        self.Rm = [m for m in (Chem.MolFromSmiles(x.get("smiles") or "") for x in L) if m is not None]
        self.Pm = [m for m in (Chem.MolFromSmiles(x.get("smiles") or "") for x in R) if m is not None]
        self.cond = (str(r.get("dieu_kien") or "") + " " + " ".join(str(t) for t in (r.get("loai_phan_ung") or []))).lower()
    def r(self, *ks):
        return any(m.HasSubstructMatch(_CP[k]) for m in self.Rm for k in ks)
    def p(self, *ks):
        return any(m.HasSubstructMatch(_CP[k]) for m in self.Pm for k in ks)
    def R_(self, *fs):
        return any(f in self.Rf for f in fs)
    def P_(self, *fs):
        return any(f in self.Pf for f in fs)
    def light(self):
        return bool(re.search(r"ánh sáng|\bas\b|askt|\buv\b|tử ngoại", self.cond))


# (tên phản ứng, ví dụ, xúc tác, vai trò, điều kiện nhận ra)
CATALYST_RULES = [
    ("Cộng H2 (hiđro hóa) vào anken, ankin, aren, anđehit, xeton, chất béo không no", "CH2=CH2 + H2 → CH3-CH3", "Ni, t° (hoặc Pt, Pd)",
     "Ni hấp phụ H2 và hợp chất không no trên bề mặt kim loại; không có Ni thì H2 không cộng vào liên kết bội ở nhiệt độ thường.",
     lambda c: c.R_("H2") and c.r("anken", "ankin", "arene", "andehit", "xeton")),
    ("Cộng H2O vào ankin (axetilen → anđehit axetic)", "CH≡CH + H2O → CH3CHO", "HgSO4, H2SO4, 80°C",
     "Muối thủy ngân hoạt hóa liên kết ba để nước cộng vào.", lambda c: c.R_("H2O") and c.r("ankin")),
    ("Cộng H2O vào anken (hiđrat hóa)", "CH2=CH2 + H2O → CH3CH2OH", "H⁺ (H2SO4 loãng hoặc H3PO4), t°",
     "H⁺ cộng vào liên kết đôi tạo cacbocation rồi nước mới cộng vào; thiếu axit thì anken không phản ứng với nước.",
     lambda c: c.R_("H2O") and c.r("anken") and not c.r("ankin") and c.p("ancol")),
    ("Cộng HCl vào axetilen", "CH≡CH + HCl → CH2=CHCl", "HgCl2, 150–200°C", "Xúc tác thủy ngân giúp HCl cộng vào liên kết ba.",
     lambda c: c.R_("HCl") and c.r("ankin")),
    ("Thế Br2, Cl2 vào vòng benzen", "C6H6 + Br2 → C6H5Br + HBr", "Fe (bột), t°",
     "Fe tạo FeBr3 (FeCl3) phân cực Br2 thành tác nhân mạnh; thiếu Fe thì benzen không phản ứng với brom khan.",
     lambda c: c.r("arene") and (c.R_("Br2") or c.R_("Cl2")) and not c.r("phenol", "anilin") and not c.light()),
    ("Nitro hóa benzen, toluen", "C6H6 + HNO3 → C6H5NO2 + H2O", "H2SO4 đặc, t°",
     "H2SO4 đặc tạo ion NO2⁺ và hút nước; thiếu H2SO4 đặc thì HNO3 không nitro hóa được vòng benzen.",
     lambda c: c.r("arene") and c.R_("HNO3") and not c.r("phenol", "anilin")),
    ("Ankyl hóa benzen", "C6H6 + CH2=CH2 → C6H5C2H5", "AlCl3 (hoặc H3PO4), t°",
     "Axit Lewis/axit proton tạo tác nhân cacbocation tấn công vòng benzen.",
     lambda c: c.r("arene") and (c.r("anken") or c.r("ankyl_halogenua")) and not c.r("phenol", "anilin")),
    ("Este hóa (axit cacboxylic + ancol)", "CH3COOH + C2H5OH ⇌ CH3COOC2H5 + H2O", "H2SO4 đặc, t°",
     "H2SO4 đặc xúc tác và hút nước, làm cân bằng chuyển về phía tạo este; thiếu thì phản ứng rất chậm.",
     lambda c: c.r("axit") and c.r("ancol") and c.p("este")),
    ("Thủy phân este trong môi trường axit", "CH3COOC2H5 + H2O ⇌ CH3COOH + C2H5OH", "H2SO4 loãng (H⁺), t°",
     "H⁺ hoạt hóa nhóm C=O; chỉ dùng nước thì rất chậm.",
     lambda c: c.R_("H2O") and c.r("este") and not (c.R_("NaOH") or c.R_("KOH"))),
    ("Thủy phân saccarozơ, tinh bột, xenlulozơ", "C12H22O11 + H2O → C6H12O6 + C6H12O6", "H⁺ (axit loãng), t° hoặc enzim",
     "Axit hoặc enzim cắt liên kết glicozit; nước nguyên chất không thủy phân.",
     lambda c: c.R_("H2O", "nH2O") and any(re.sub(r"[()n]", "", f) in ("C12H22O11", "C6H10O5") for f in c.Rf)),
    ("Lên men glucozơ thành ancol etylic", "C6H12O6 → 2C2H5OH + 2CO2", "Enzim (men rượu), 30–35°C",
     "Enzim của nấm men chuyển hóa glucozơ; không có men thì không xảy ra.", lambda c: c.R_("C6H12O6") and c.P_("CO2") and c.p("ancol")),
    ("Lên men giấm (ancol etylic → axit axetic)", "C2H5OH + O2 → CH3COOH + H2O", "Enzim (men giấm), 25–30°C",
     "Vi khuẩn giấm xúc tác oxi hóa ancol bằng oxi không khí.", lambda c: c.r("ancol") and c.R_("O2") and c.p("axit") and c.P_("H2O") and "men" in c.cond),
    ("Oxi hóa anđehit bằng O2", "2CH3CHO + O2 → 2CH3COOH", "Mn²⁺, t°", "Muối mangan xúc tác oxi hóa nhóm -CHO bằng O2.",
     lambda c: c.r("andehit") and c.R_("O2") and c.p("axit")),
    ("Tách H2O từ ancol tạo anken", "C2H5OH → CH2=CH2 + H2O", "H2SO4 đặc, 170°C", "Axit đặc xúc tác tách nước nội phân tử.",
     lambda c: c.r("ancol") and c.p("anken") and c.P_("H2O") and not c.R_("O2")),
    ("Tách nước giữa hai phân tử ancol tạo ete", "2C2H5OH → C2H5OC2H5 + H2O", "H2SO4 đặc, 140°C", "Axit đặc xúc tác tách nước liên phân tử.",
     lambda c: c.r("ancol") and c.p("ete") and c.P_("H2O")),
    ("Đime hóa axetilen", "2CH≡CH → CH2=CH-C≡CH", "CuCl, NH4Cl, t°", "Phức đồng(I) xúc tác ghép hai phân tử axetilen.",
     lambda c: c.R_("C2H2") and c.P_("C4H4")),
    ("Trime hóa axetilen thành benzen", "3CH≡CH → C6H6", "Than hoạt tính, 600°C", "Bề mặt than hoạt tính xúc tác ghép ba phân tử.",
     lambda c: c.R_("C2H2") and c.P_("C6H6")),
    ("Trùng hợp", "nCH2=CH2 → (-CH2-CH2-)n", "Xúc tác (peoxit, TiCl4/Al(C2H5)3...), t°, p", "Chất khơi mào/xúc tác mở liên kết đôi để các phân tử nối thành mạch.",
     lambda c: "trùng hợp" in c.cond),
    ("Tổng hợp amoniac (Haber)", "N2 + 3H2 ⇌ 2NH3", "Fe, t° ≈ 450°C, p cao", "Liên kết ba N≡N rất bền, thiếu Fe thì không phản ứng đáng kể.",
     lambda c: c.R_("N2") and c.R_("H2") and c.P_("NH3")),
    ("Oxi hóa SO2 thành SO3 (sản xuất H2SO4)", "2SO2 + O2 ⇌ 2SO3", "V2O5, 450°C", "V2O5 giúp O2 oxi hóa SO2; thiếu thì quá chậm.",
     lambda c: c.R_("SO2") and c.R_("O2") and c.P_("SO3")),
    ("Oxi hóa NH3 thành NO (sản xuất HNO3)", "4NH3 + 5O2 → 4NO + 6H2O", "Pt, 850–900°C", "Không có Pt thì NH3 cháy tạo N2 chứ không tạo NO.",
     lambda c: c.R_("NH3") and c.R_("O2") and c.P_("NO")),
    ("Nhiệt phân KClO3 điều chế O2", "2KClO3 → 2KCl + 3O2", "MnO2, t°", "MnO2 hạ nhiệt độ phân hủy; không có MnO2 thì phải đun rất nóng mới phân hủy.",
     lambda c: c.R_("KClO3") and c.P_("O2")),
    ("Phân hủy H2O2", "2H2O2 → 2H2O + O2", "MnO2 (hoặc enzim catalaza)", "H2O2 phân hủy rất chậm nếu không có xúc tác.",
     lambda c: c.R_("H2O2") and c.P_("O2")),
    ("Metan tác dụng với hơi nước", "CH4 + H2O → CO + 3H2", "Ni, t° cao", "Ni hoạt hóa CH4 và H2O để tạo khí tổng hợp.",
     lambda c: c.R_("CH4") and c.R_("H2O") and c.P_("CO", "CO2") and c.P_("H2")),
    ("Điều chế metan từ natri axetat", "CH3COONa + NaOH → CH4 + Na2CO3", "CaO, t° (vôi tôi xút)", "CaO giữ ẩm cho NaOH và làm hỗn hợp không chảy rữa khi nung.",
     lambda c: c.R_("CH3COONa") and c.R_("NaOH") and c.P_("CH4")),
    ("Điều chế metanol từ CO và H2", "CO + 2H2 → CH3OH", "ZnO, Cr2O3 (hoặc Cu), 400°C, p cao", "Chất xúc tác oxit kim loại cần cho phản ứng tổng hợp.",
     lambda c: c.R_("CO") and c.R_("H2") and c.P_("CH3OH")),
    ("Oxi hóa etilen thành anđehit axetic", "2CH2=CH2 + O2 → 2CH3CHO", "PdCl2, CuCl2, t°", "Hệ Pd(II)/Cu(II) oxi hóa etilen (quá trình Wacker).",
     lambda c: c.R_("C2H4") and c.R_("O2") and c.r("andehit")),
]


def catalyst_info(r):
    """Phản ứng này có BẮT BUỘC xúc tác không: ưu tiên bảng quy tắc của app, nếu không khớp thì dùng nhận định của AI. Trả về dict hoặc None."""
    try:
        c = _RxCtx(r)
        for ten, vd, xt, vt, test in CATALYST_RULES:
            try:
                if test(c):
                    return {"chat": xt, "vai_tro": vt, "ten": ten, "nguon": "app"}
            except Exception:
                continue
    except Exception:
        pass
    ai = r.get("xuc_tac") if isinstance(r.get("xuc_tac"), dict) else None
    if ai and ai.get("bat_buoc") is True and str(ai.get("chat") or "").strip():
        return {"chat": str(ai["chat"]).strip(), "vai_tro": str(ai.get("vai_tro") or "").strip(), "ten": "", "nguon": "ai"}
    return None


def _short_sentence(t, limit=230):
    """Giữ câu đầu tiên, gọn: kết quả cũ dài dòng cũng chỉ hiện một câu."""
    t = re.sub(r"\s+", " ", str(t or "")).strip().split(" | ")[0].strip()
    if not t:
        return ""
    if t[-1] not in ".!?…":
        t += "."
    m = re.match(r"(.+?[.!?])(?:\s|$)", t)
    s = m.group(1) if m else t
    return s if len(s) <= limit else s[:limit].rsplit(" ", 1)[0] + "…"


def _catalyst_box(r):
    ci = catalyst_info(r)
    if not ci:
        return
    st.warning(f"⚠️ **Bắt buộc có xúc tác:** {ci['chat']}")


def render_catalyst_reference():
    with st.expander("📚 Những phản ứng bắt buộc có xúc tác mới xảy ra"):
        st.caption("Tổng hợp theo chương trình Hóa 8-12. Ánh sáng, nhiệt độ, áp suất không phải là xúc tác.")
        hl_table([{"Phản ứng": ten, "Ví dụ": vd, "Xúc tác bắt buộc": xt} for ten, vd, xt, _vt, _t in CATALYST_RULES], hide_index=True, width="stretch")


def render_reaction(r: dict, header: bool = True):
    left, right = r.get("chat_tham_gia") or [], r.get("san_pham") or []
    try:
        rxdraw.fix_positions(r)   # kết quả cũ trong lịch sử cũng được sửa vị trí khi hiển thị
    except Exception:
        pass
    if header:   # header=False: phương trình và loại phản ứng đã được vẽ ở thẻ bên ngoài
        if r.get("phuong_trinh"):
            st.markdown("**Phương trình đọc được**")
            st.code(r["phuong_trinh"], language=None)
        types_ = r.get("loai_phan_ung") or []
        if types_:
            st.success("**Loại phản ứng:** " + " · ".join(types_))
    gt = _short_sentence(r.get("giai_thich"))
    if gt:
        st.markdown(gt)
    elif r.get("dieu_kien"):
        st.markdown("**Điều kiện:** " + r["dieu_kien"])
    _catalyst_box(r)

    rows, mols, legends = [], [], []
    for role, lst in (("Tham gia", left), ("Sản phẩm", right)):
        for sp in lst:
            m = Chem.MolFromSmiles(sp.get("smiles") or "")
            mass = f"{Descriptors.MolWt(m):.2f}" if m is not None else "—"
            rows.append({"Vai trò": role, "Hệ số": to_int(sp.get("he_so")), "Tên": sp.get("ten", ""),
                         "Công thức": sp.get("cong_thuc", ""), "M (g/mol)": mass})
            if m is not None and m.GetNumHeavyAtoms() > 1:
                mols.append(m)
                legends.append(sp.get("cong_thuc") or "")
    if mols:
        try:   # sơ đồ phản ứng: chất tham gia -> sản phẩm, vòng benzen có số vị trí (1, 2, 4...) đúng như tên chất
            _sch = rxdraw.scheme_image(r, rx_display_formula)
            if _sch is None:
                raise ValueError("no scheme")
            st.image(_sch)
        except Exception:
            try:
                st.image(Draw.MolsToGridImage(mols, molsPerRow=3, subImgSize=(260, 190), legends=legends))
            except Exception:
                pass

    if left and right:
        render_balance(r, left, right)
        render_redox(r)


def _as_list(v):
    return [v] if isinstance(v, str) and v else [x for x in (v or []) if x]


RX_CSS = """<style>
.rxsum{display:flex;align-items:center;gap:1rem;border-radius:1.4rem;padding:1rem 1.2rem;margin:0.4rem 0 1.1rem;color:#fff;
background:radial-gradient(18rem 9rem at 95% 0%,rgba(25,195,255,.4),rgba(25,195,255,0) 70%),linear-gradient(115deg,#002b43 0%,#014454 48%,#016689 100%);box-shadow:0 0.857rem 2rem rgba(31,126,133,.28)}
.rxsum .big{flex:0 0 3.6rem;height:3.6rem;border-radius:50%;display:grid;place-items:center;font-size:1.9rem;font-weight:800;background:rgba(255,255,255,.18);border:2px solid rgba(255,255,255,.5)}
.rxsum b{display:block;font-size:1.2rem;line-height:1.3}
.rxsum small{opacity:.85;font-size:.9rem}
.rxlist{margin:-0.4rem 0 1.1rem;display:flex;flex-direction:column;gap:.4rem}
.rxlist div{display:flex;gap:.6rem;align-items:center;background:#eff7fa;border:1px solid #d8ebf4;border-radius:.9rem;padding:.45rem .7rem;font-size:.95rem;line-height:1.5;color:#163240;word-break:break-word}
.rxlist div i{flex:0 0 1.7rem;height:1.7rem;border-radius:50%;display:grid;place-items:center;font-style:normal;font-weight:800;font-size:.85rem;color:#fff;background:linear-gradient(135deg,#08aaaa,#0f9db3)}
[class*="st-key-rxcard"]{background:#fff;border:1px solid #d5e9f3;border-left:0.55rem solid #0f9db3;border-radius:1.4rem;padding:1.1rem 1.2rem 0.7rem;margin-bottom:1.3rem;box-shadow:0 1rem 2.2rem rgba(14,161,169,.15)}
.rxhead{display:flex;align-items:center;gap:.7rem;margin-bottom:.7rem}
.rxnum{flex:0 0 2.6rem;height:2.6rem;border-radius:50%;display:grid;place-items:center;font-size:1.25rem;font-weight:800;color:#fff;background:linear-gradient(135deg,#08aaaa,#0ca2bd);box-shadow:0 0.4rem 1rem rgba(14,161,169,.4)}
.rxttl{font-weight:800;font-size:1.05rem;color:#163240}
.rxttl em{font-style:normal;font-weight:700;font-size:.85rem;color:#0a7f90!important;background:#ddedf5;border-radius:2rem;padding:.12rem .6rem;margin-left:.4rem}
.rxeq{font-size:1.3rem;font-weight:700;line-height:1.9;color:#0d2532;background:linear-gradient(135deg,#e9f3f9,#eaf4f9);border:1px solid #d5e9f3;border-radius:1.1rem;padding:.8rem 1rem;overflow-x:auto;margin-bottom:.8rem}
.rxeq .ar{color:#0f9db3;font-weight:900;margin:0 .35rem}
.rxpills{display:flex;flex-wrap:wrap;gap:.45rem;margin-bottom:.8rem}
.rxpills span{border-radius:2rem;padding:.3rem .85rem;font-weight:700;font-size:.92rem}
.rxbal{border-radius:1.1rem;padding:.7rem 1rem;margin:.7rem 0;overflow-x:auto}
.rxbal small{display:block;font-weight:800;font-size:.82rem;margin-bottom:.15rem}
.rxbal .eq{font-size:1.2rem;font-weight:700;line-height:1.9;color:#0d2532}
.rxbal.ok{background:#e8f8ef;border:1px solid #bfe9d0}.rxbal.ok small{color:#047857}
.rxbal.no{background:#fff7e0;border:1px solid #fde2a1}.rxbal.no small{color:#b45309}
.rxbal .ar{color:#047857;font-weight:900;margin:0 .35rem}
.rxredox{border-radius:1.1rem;border:1px solid #fcd9b6;background:linear-gradient(135deg,#fff8ee,#f0f6fb);padding:.8rem 1rem;margin:.7rem 0}
.rxredhead{font-weight:800;color:#b45309;margin-bottom:.6rem}
.rxroles{display:grid;grid-template-columns:1fr;gap:.6rem}
@media(min-width:560px){.rxroles{grid-template-columns:1fr 1fr}}
.rxrole{border-radius:.9rem;padding:.6rem .85rem}
.rxrole small{display:block;font-weight:800;font-size:.76rem;line-height:1.35;margin-bottom:.2rem}
.rxrole b{display:block;font-size:1.15rem;color:#0d2532}
.rxrole span{display:block;font-size:.85rem;color:#57817f;margin-bottom:.25rem}
.block-container [data-testid="stMarkdownContainer"] .rxrole b,.block-container [data-testid="stMarkdownContainer"] .rxbal .eq :is(span:not(.ar),b,sub,sup){color:#0d2532!important;-webkit-text-fill-color:#0d2532}
.block-container [data-testid="stMarkdownContainer"] .rxbal .ar{color:#047857!important}
.rxrole.ox{background:#ffe9e0;border:1px solid #ffc9b3}.rxrole.ox small{color:#b42318}
.rxrole.rd{background:#e1eff6;border:1px solid #b4d8e9}.rxrole.rd small{color:#138f8f}
.rxhalf{margin-top:.6rem;font-size:.95rem;line-height:1.75;color:#0d2532}.rxhalf u{text-decoration:none;font-weight:800;color:#b45309}
.st-key-libpanel :is(p,li,strong,small),[class*="st-key-rxcard"] [data-testid="stMarkdownContainer"] :is(p,li,strong),[class*="st-key-rxcard"] [data-testid="stCaptionContainer"] *,.rxq :is(p,li,h4,strong){color:#163240!important}
[class*="st-key-rxcard"] [data-testid="stMarkdownContainer"] p{font-size:1.02rem;line-height:1.7}
.rxsec{font-weight:800;font-size:1.25rem;color:#163240;margin:1.2rem 0 .7rem;padding-left:.7rem;border-left:.3rem solid #0f9db3}
.rxq{background:#fff;border:1px solid #d5e9f3;border-radius:1.4rem;padding:1.1rem 1.2rem;margin-bottom:1.2rem;box-shadow:0 1rem 2.2rem rgba(14,161,169,.13)}
.rxq h4{margin:0 0 .5rem;font-size:1.15rem;color:#163240;line-height:1.4}
.rxq h4 em{font-style:normal;color:#0f9db3}
.rxq p{margin:.3rem 0 .7rem;color:#364e5a;line-height:1.6}
.rxtbl{width:100%;border-collapse:collapse;margin:.3rem 0 .8rem;font-size:.97rem}
.rxtbl th{text-align:left;color:#749e9f;font-weight:700;padding:.5rem .4rem;border-bottom:2px solid #d8ebf4}
.rxtbl td{padding:.55rem .4rem;border-bottom:1px solid #e7f2f8;vertical-align:top;color:#0d2532;line-height:1.5}
.rxtbl td:first-child{font-weight:800;white-space:nowrap;color:#0ea1a9}
.rxtbl td:last-child{text-align:right;white-space:nowrap}
.rxtag{display:inline-block;border-radius:2rem;padding:.2rem .7rem;font-weight:800;font-size:.88rem}
.rxtag.g{color:#047857;background:#d9f6e6}.rxtag.r{color:#b42318;background:#ffe4e0}.rxtag.b{color:#0fa19f;background:#e1eff6}
.rxans{display:inline-block;margin-top:.3rem;border-radius:2rem;padding:.45rem 1.1rem;font-weight:800;font-size:1.05rem;color:#fff;background:linear-gradient(135deg,#059669,#10b981);box-shadow:0 .4rem 1rem rgba(5,150,105,.3)}
.rxfinal{border-radius:1.4rem;padding:1rem 1.3rem;margin:.2rem 0 1.2rem;color:#fff;background:linear-gradient(115deg,#002b43 0%,#014454 48%,#016689 100%);box-shadow:0 .857rem 2rem rgba(31,126,133,.28)}
.rxfinal b.t{display:block;font-size:1.1rem;margin-bottom:.4rem}
.rxfinal div{font-size:1.15rem;line-height:1.9}.rxfinal div b{font-size:1.3rem;color:#a7f3d0}
.rxpills span.p0{color:#fff;background:linear-gradient(135deg,#059669,#10b981);box-shadow:0 0.3rem .8rem rgba(5,150,105,.3)}
.rxpills span.p1{color:#0fa19f;background:#e1eff6}.rxpills span.p2{color:#d97706;background:#fff1dc}.rxpills span.p3{color:#4fa3db;background:#e0edf6}.rxpills span.p4{color:#0f9db3;background:#ddedf5}
.block-container [data-testid="stMarkdownContainer"] .rxq :is(h4,h4 span,p b,td span:not(.rxtag),th){color:#163240!important;-webkit-text-fill-color:#163240}
.block-container [data-testid="stMarkdownContainer"] .rxq .rxtag{color:#0d2532!important;-webkit-text-fill-color:#0d2532;display:inline-block;white-space:normal;border-radius:.8rem}
.rxtbl td:last-child{white-space:normal;text-align:left}
@media(max-width:640px){.rxtbl,.rxtbl tbody,.rxtbl tr,.rxtbl td{display:block;width:100%}.rxtbl thead{display:none}
.rxtbl tr{border:1px solid #d8ebf4;border-radius:.9rem;padding:.4rem .6rem;margin-bottom:.7rem}.rxtbl td{border:0;padding:.3rem 0}}
/* nền tối của trang: ép màu chữ trong các khung sáng (cân bằng, oxi hóa - khử) để luôn đọc được */
.block-container [data-testid="stMarkdownContainer"] .rxsec{color:#e6f7fb!important;-webkit-text-fill-color:#e6f7fb}
.block-container [data-testid="stMarkdownContainer"] .rxbal.ok small{color:#047857!important;-webkit-text-fill-color:#047857}
.block-container [data-testid="stMarkdownContainer"] .rxbal.no small{color:#92400e!important;-webkit-text-fill-color:#92400e}
.block-container [data-testid="stMarkdownContainer"] .rxbal .eq,.block-container [data-testid="stMarkdownContainer"] .rxbal .eq *{color:#0d2532!important;-webkit-text-fill-color:#0d2532}
.block-container [data-testid="stMarkdownContainer"] .rxbal .eq .ar{color:#047857!important;-webkit-text-fill-color:#047857}
.block-container [data-testid="stMarkdownContainer"] .rxeq .ar,.block-container [data-testid="stMarkdownContainer"] .rxlist .ar{color:#0b6e7f!important;-webkit-text-fill-color:#0b6e7f;opacity:1!important;font-weight:900;font-size:1.15em}
.block-container [data-testid="stMarkdownContainer"] .rxredox{background:#fff;border:1px solid #fde2a1;border-radius:1.1rem;padding:.8rem 1rem;margin:.7rem 0}
.block-container [data-testid="stMarkdownContainer"] .rxredhead{color:#92400e!important;-webkit-text-fill-color:#92400e}
.block-container [data-testid="stMarkdownContainer"] .rxrole.ox small{color:#b42318!important;-webkit-text-fill-color:#b42318}
.block-container [data-testid="stMarkdownContainer"] .rxrole.rd small{color:#0b6e6e!important;-webkit-text-fill-color:#0b6e6e}
.block-container [data-testid="stMarkdownContainer"] .rxrole span{color:#3d5f5e!important;-webkit-text-fill-color:#3d5f5e}
.block-container [data-testid="stMarkdownContainer"] .rxhalf,.block-container [data-testid="stMarkdownContainer"] .rxhalf div{color:#0d2532!important;-webkit-text-fill-color:#0d2532}
.block-container [data-testid="stMarkdownContainer"] .rxhalf u{color:#92400e!important;-webkit-text-fill-color:#92400e}
</style>"""


def _eq_html(s):
    """Phương trình dạng chữ -> HTML: chỉ số dưới, mũi tên đẹp."""
    s = re.sub(r"(?<=[A-Za-z0-9\)])#(?=[A-Za-z\(])", "≡", str(s or ""))   # HC#CH (ký hiệu SMILES) -> HC≡CH
    t = html.escape(_sub(s))
    for a in ("&lt;-&gt;", "&lt;=&gt;"):
        t = t.replace(a, '<span class="ar">⇌</span>')
    for a in ("--&gt;", "-&gt;", "=&gt;"):
        t = t.replace(a, '<span class="ar">→</span>')
    return t


def _rx_card_head(i, n, it):
    parts = ['<div class="rxhead">' + (f'<div class="rxnum">{i}</div>' if n > 1 else "")
             + f'<div class="rxttl">{"Phương trình " + str(i) + "/" + str(n) if n > 1 else "Phương trình đọc được"}'
             + (f'<em>{html.escape(str(it["nhan"]))}</em>' if it.get("nhan") else "") + '</div></div>']
    if it.get("phuong_trinh"):
        parts.append(f'<div class="rxeq">{_eq_html(it["phuong_trinh"])}</div>')
    _loai = str(it.get("san_pham_loai") or "").strip()
    _main = {"chính": ("✔ Sản phẩm chính", "#047857", "#d9f6e6"), "phụ": ("Sản phẩm phụ", "#92400e", "#fef0d5")}
    _sit = [str(it[k]).strip() for k in ("tinh_huong", "san_pham_loai") if str(it.get(k) or "").strip()]
    _hit = next((v for k, v in _main.items() if _loai.lower() in (k, "sản phẩm " + k)), None)
    if _hit:   # nhãn chính/phụ ghi đầy đủ, mỗi loại một màu, đặt trước các nhãn khác
        _sit.remove(_loai)
        text, fg, bg = _hit
        parts.append(f'<div class="rxpills"><span style="color:{fg}!important;-webkit-text-fill-color:{fg};background:{bg};'
                     f'border:1.5px solid {fg};border-radius:2rem;padding:.25rem .8rem;font-weight:800">{text}</span></div>')
    if str(it.get("ty_le") or "").strip():
        _sit.append("≈ " + str(it["ty_le"]).strip().lstrip("≈ ~"))
    if _sit:
        parts.append('<div class="rxpills">' + "".join(f'<span class="p3">{html.escape(x)}</span>' for x in _sit) + "</div>")
    types_ = [str(x) for x in (it.get("loai_phan_ung") or []) if x][:1]   # chỉ hiện loại chính cho gọn
    if types_:
        parts.append('<div class="rxpills">' + "".join(
            f'<span class="p{min(k, 4)}">{"Loại phản ứng: " if k == 0 else ""}{html.escape(x)}</span>' for k, x in enumerate(types_)) + "</div>")
    st.markdown("".join(parts), unsafe_allow_html=True)


def _tag_cls(t):
    s = str(t or "").strip().lower()
    if s.startswith(("không", "sai", "ko")):
        return "r"
    if s.startswith(("tính khử", "có", "đúng", "thỏa", "thoả")):
        return "g"
    return "b"


def render_solution(sol):
    """Lời giải các câu hỏi trong ảnh: bảng từng phản ứng, đáp án từng câu, kết quả cuối cùng."""
    cau = [c for c in ((sol or {}).get("cau") or []) if isinstance(c, dict)]
    if not cau:
        return
    st.markdown('<div class="rxsec">Lời giải</div>', unsafe_allow_html=True)
    finals = []
    for c in cau:
        nhan = html.escape(str(c.get("nhan") or ""))
        parts = [f'<div class="rxq"><h4><em>{nhan}</em>' + (". " + _eq_html(c["tieu_de"]) if c.get("tieu_de") else "") + "</h4>"]
        if c.get("nguyen_tac"):
            parts.append(f'<p><b>Nguyên tắc:</b> {_eq_html(c["nguyen_tac"])}</p>')
        rows = [x for x in (c.get("phan_tich") or []) if isinstance(x, dict)]
        if rows:
            parts.append('<table class="rxtbl"><thead><tr><th>Phản ứng</th><th>Giải thích</th><th>'
                         + html.escape(str(c.get("cot_ket_luan") or "Kết luận")) + "</th></tr></thead><tbody>"
                         + "".join(f'<tr><td>{html.escape(str(x.get("phan_ung") or ""))}</td><td>{_eq_html(x.get("giai_thich"))}</td>'
                                   f'<td><span class="rxtag {_tag_cls(x.get("ket_luan"))}">{html.escape(str(x.get("ket_luan") or ""))}</span></td></tr>'
                                   for x in rows) + "</tbody></table>")
        if c.get("ket_luan_cau"):
            parts.append(f'<p>{_eq_html(c["ket_luan_cau"])}</p>')
        ans = str(c.get("dap_an") or "").strip()
        if ans:
            parts.append(f'<span class="rxans">Đáp án {nhan}: {html.escape(ans)}</span>')
            finals.append((nhan, html.escape(ans)))
        parts.append("</div>")
        st.markdown("".join(parts), unsafe_allow_html=True)
    if finals:
        st.markdown('<div class="rxfinal"><b class="t">Kết quả cuối cùng</b>' + "".join(f"<div>{n}: <b>{a}</b></div>" for n, a in finals) + "</div>",
                    unsafe_allow_html=True)


def one_lang(o, L):
    """Kết quả AI dạng song ngữ 'Việt | English': chỉ giữ phần đúng ngôn ngữ đang chọn."""
    if isinstance(o, dict):
        return {k: one_lang(v, L) for k, v in o.items()}
    if isinstance(o, list):
        return [one_lang(v, L) for v in o]
    if L in ("vi", "en") and isinstance(o, str) and o.count(" | ") == 1:
        return o.split(" | ")[0 if L == "vi" else 1].strip()
    return o


def render_reactions(res):
    """Hiện tất cả phương trình AI đọc được: bảng tổng quan rồi mỗi phương trình một thẻ riêng, hiện sẵn toàn bộ."""
    res = one_lang(res, i18n.lang())
    items = reactions_of(res)
    general = _as_list((res or {}).get("luu_y_chung")) if isinstance(res, dict) else []
    st.markdown(RX_CSS, unsafe_allow_html=True)
    n = len(items)
    sol = (res or {}).get("loi_giai") if isinstance(res, dict) else None
    meta = res if isinstance(res, dict) else {}
    if meta.get("_v") != RX_BUILD:
        st.warning("Kết quả này được tạo bởi bản cũ (không có phần Lời giải). Hãy bấm lại nút **Nhận dạng và phân loại phản ứng**.")
    else:
        if meta.get("loi_giai_loi"):
            st.warning("Không giải được đề bài trong ảnh: " + meta["loi_giai_loi"])
    if sol and items:   # đã có lời giải: hiện lời giải, rồi phương trình đã cân bằng và quá trình electron của từng phản ứng
        render_solution(sol)
        _qtxt = " ".join(str(q.get("yeu_cau") or "") for q in ((res or {}).get("de_bai") or []) if isinstance(q, dict)).lower()
        _bal_q = any(k in _qtxt for k in ("cân bằng", "thăng bằng", "hệ số", "electron", "oxi hóa", "oxi hoá", "chất khử"))
        st.markdown('<div class="rxsec">Phương trình đã cân bằng và quá trình electron</div>', unsafe_allow_html=True)
        for i, it in enumerate(items, 1):
            left, right = it.get("chat_tham_gia") or [], it.get("san_pham") or []
            if not (left and right):
                continue
            ttl = (str(it.get("nhan") or "") + " " if it.get("nhan") else "") + (str(it.get("phuong_trinh") or "") or f"Phản ứng {i}")
            with st.expander(ttl, expanded=_bal_q or n <= 3):
                render_balance(it, left, right)
                render_redox(it)
        return
    if not items:
        st.warning("Không tìm thấy phương trình phản ứng nào trong dữ liệu đầu vào.")
        for g in general:
            st.info(str(g))
    for i, it in enumerate(items, 1):
        with st.container(key=f"rxcard_{i}"):
            _rx_card_head(i, n, it)
            render_reaction(it, header=False)


def add_symbol(key, sym):
    st.session_state[key] = st.session_state.get(key, "") + sym


def symbol_bar(key):
    """Nút chèn ký hiệu khó gõ trên bàn phím vào cuối ô phương trình."""
    symbols = (("≡  Liên kết ba", "≡"), ("=  Liên kết đôi", "="), ("→", " → "), ("⇌", " ⇌ "), ("+", " + "))
    for i, (col, (label, sym)) in enumerate(zip(st.columns([3, 3, 1, 1, 1]), symbols)):
        col.button(label, key=f"{key}_sym{i}", on_click=add_symbol, args=(key, sym), use_container_width=True)
    st.caption(tx("Bấm nút để thêm vào cuối phương trình, hoặc gõ # để được ≡.",
                  "Press a button to add it at the end, or type # to get ≡."))


def reaction_ui():
    top = st.container()  # lỗi và lý do sai hiện ở đầu tab
    PL, PR = tool_panels(("Chọn cách nhập phương trình phản ứng.", "Choose how to enter the reaction equation."))
    with PL:
        src = st.radio("Nguồn phương trình", ["🖼️ Tải ảnh", "📷 Chụp ảnh", "⌨️ Gõ phương trình"], horizontal=True, key="rx_src", label_visibility="collapsed")
        img, txt = None, None
        if src.startswith("🖼️"):
            f = st.file_uploader("Chọn ảnh phương trình", type=["jpg", "jpeg", "png", "webp"], key="rx_up")
            img = f.getvalue() if f else None
        elif src.startswith("📷"):
            f = st.camera_input("Chụp phương trình", key="rx_cam")
            img = f.getvalue() if f else None
        else:
            if "#" in st.session_state.get("rx_txt", ""):     # gõ # cũng thành liên kết ba
                st.session_state["rx_txt"] = st.session_state["rx_txt"].replace("#", "≡")
            txt = voice_text_input("rx_txt", "Phương trình", "Ví dụ: CH≡CH + 2Br2 -> CHBr2-CHBr2").strip()
            symbol_bar("rx_txt")
        if st.button("Nhận dạng và phân loại phản ứng", type="primary", disabled=not (img or txt), key="rx_go"):
            if over_quota():
                show_top_error(top, "Bạn đã dùng hết số lượt của phiên này. Hãy tải lại trang để tiếp tục.")
            else:
                with st.spinner("Đang phân tích…"):
                    try:
                        st.session_state.rx = analyze_reaction(img, txt)
                        _items = reactions_of(st.session_state.rx)
                        _lbl = (_items[0].get('phuong_trinh') if _items else None) or txt or 'Phương trình'
                        if len(_items) > 1:
                            _lbl = f"{_lbl[:45]} (+{len(_items) - 1} phương trình)"
                        if img:
                            _stash_photo(img)
                        log_result(_lbl[:60], 'Phản ứng')
                        st.session_state.n += 1
                    except Exception as e:
                        st.session_state.rx = None
                        show_top_error(top, "Có lỗi khi phân tích, hãy thử lại hoặc chụp rõ hơn.", e)
        render_catalyst_reference()
    with PR:
        if st.session_state.get("rx"):
            render_reactions(st.session_state.rx)
        else:
            empty_state("flask", ("Chưa có dữ liệu để phân tích", "No data to analyse yet"),
                        ("Nhập phương trình ở khung bên trái rồi bấm nhận dạng để xem loại phản ứng và phương trình cân bằng.", "Enter an equation on the left and press recognise to see the reaction type and balanced equation."))


# ---------------- Đồng phân ----------------
RULES_ISO = """Bạn là giáo viên Hóa hữu cơ Việt Nam. Xác định đồng phân theo SGK: đồng phân cấu tạo (mạch cacbon, vị trí nhóm chức hoặc liên kết bội, nhóm chức) và đồng phân lập thể (hình học cis-trans, quang học). Tên gọi dùng danh pháp tiếng Việt theo SGK (butan-1-ol, đimetyl ete, 2-metylpropan-2-ol...)."""

PRETTY = str.maketrans("0123456789", "₀₁₂₃₄₅₆₇₈₉")


def formula_of(m):
    return rdMolDescriptors.CalcMolFormula(m)


def pretty(f):
    return "".join(c.translate(PRETTY) if c.isdigit() else c for c in f)


def noiso(m):
    return Chem.MolToSmiles(m, isomericSmiles=False)


def stereo_count(m):
    try:
        opts = StereoEnumerationOptions(onlyUnassigned=True, unique=True, tryEmbedding=False, maxIsomers=32)
        return max(1, len(list(EnumerateStereoisomers(m, options=opts))))
    except Exception:
        return 1


def mirror(smi):
    return smi.replace("@@", "\x00").replace("@", "@@").replace("\x00", "@")


def relation(m1, m2):
    f1, f2 = formula_of(m1), formula_of(m2)
    if f1 != f2:
        return "khac_cong_thuc"
    if noiso(m1) != noiso(m2):
        return "cau_tao"
    i1, i2 = Chem.MolToSmiles(m1), Chem.MolToSmiles(m2)
    if i1 == i2:
        return "cung_chat"
    mir = Chem.MolFromSmiles(mirror(i1))
    if mir is not None and Chem.MolToSmiles(mir) == i2:
        return "doi_quang"
    if not Chem.FindMolChiralCenters(m1) and not Chem.FindMolChiralCenters(m2):
        return "hinh_hoc"
    return "lap_the"


# ---- Sinh đồng phân cấu tạo bằng thuật toán (không dùng AI) ----
VALENCE = {"C": 4, "N": 3, "O": 2, "S": 2, "F": 1, "Cl": 1, "Br": 1, "I": 1}
_BT = {1: Chem.BondType.SINGLE, 2: Chem.BondType.DOUBLE, 3: Chem.BondType.TRIPLE}
ISO_TIME = float(st.secrets.get("ISO_TIME", 15))


class TooBig(Exception):
    pass


def _canon(atoms, edges, strict=False):
    rw = Chem.RWMol()
    for e in atoms:
        rw.AddAtom(Chem.Atom(e))
    for i, j, o in edges:
        rw.AddBond(i, j, _BT[o])
    m = rw.GetMol()
    Chem.SanitizeMol(m)
    if strict:
        for b in m.GetBonds():
            if b.GetBondType() == Chem.BondType.TRIPLE and b.IsInRing():
                raise ValueError("liên kết ba trong vòng")
    return Chem.MolToSmiles(m, isomericSmiles=False)


def enumerate_isomers(counts, nH, time_limit=15, max_graphs=200000, strict=False):
    """Liệt kê TẤT CẢ đồng phân cấu tạo của công thức (mọi đồ thị liên thông đúng hóa trị, không trùng nhau).
    strict=True: chỉ mạch hở hoặc 1 vòng, không có O–O, không liên kết ba trong vòng."""
    els = sorted(counts)
    N = sum(counts.values())
    sigma = sum(VALENCE[e] * counts[e] for e in els)
    if sigma - nH < 0 or (sigma - nH) % 2:
        return []
    B = (sigma - nH) // 2
    if B < N - 1:
        return []
    t0, memo, total = time.time(), {}, [0]

    def build(sub):
        if sub in memo:
            return memo[sub]
        n = sum(sub)
        res = {}
        if n == 1:
            e = els[[i for i, c in enumerate(sub) if c][0]]
            res[_canon([e], [])] = ([e], [])
            memo[sub] = res
            return res
        upper = B - (N - n)
        for i, c in enumerate(sub):
            if not c:
                continue
            prev = list(sub)
            prev[i] -= 1
            e, vn = els[i], VALENCE[els[i]]
            for atoms, edges in list(build(tuple(prev)).values()):
                T = sum(o for _, _, o in edges)
                if T + 1 > upper:
                    continue
                used = [0] * len(atoms)
                for a, b, o in edges:
                    used[a] += o
                    used[b] += o
                free = [VALENCE[atoms[k]] - used[k] for k in range(len(atoms))]
                k = len(atoms)

                def rec(j, rem_new, added, att):
                    if time.time() - t0 > time_limit:
                        raise TooBig("time")
                    if j == k:
                        if att and T + added <= upper and (n < N or T + added == B):
                            na, ne = atoms + [e], edges + [(a, k, o) for a, o in att]
                            if strict:
                                if len(ne) - len(na) + 1 > 1:
                                    return
                                if e == "O" and any(atoms[a] == "O" for a, _ in att):
                                    return
                            try:
                                key = _canon(na, ne, strict)
                            except Exception:
                                return
                            if key not in res:
                                res[key] = (na, ne)
                                total[0] += 1
                                if total[0] > max_graphs:
                                    raise TooBig("size")
                        return
                    rec(j + 1, rem_new, added, att)
                    for o in (1, 2, 3):
                        if o <= rem_new and o <= free[j] and T + added + o <= upper:
                            rec(j + 1, rem_new - o, added + o, att + [(j, o)])

                rec(0, vn, 0, [])
        memo[sub] = res
        return res

    return sorted(build(tuple(counts[e] for e in els)).keys())


def parse_formula(s):
    s = (s or "").translate(str.maketrans("₀₁₂₃₄₅₆₇₈₉", "0123456789")).replace(" ", "")
    toks = re.findall(r"([A-Z][a-z]?)(\d*)", s)
    if not toks or "".join(a + b for a, b in toks) != s:
        raise ValueError("không phải công thức phân tử")
    c = {}
    for a, b in toks:
        c[a] = c.get(a, 0) + (int(b) if b else 1)
    nH = c.pop("H", 0)
    bad = [e for e in c if e not in VALENCE]
    if bad or not c:
        raise ValueError("nguyên tố chưa hỗ trợ: " + ", ".join(bad or ["?"]))
    return c, nH


def is_simple_formula(s):
    s = (s or "").translate(str.maketrans("₀₁₂₃₄₅₆₇₈₉", "0123456789")).replace(" ", "")
    toks = re.findall(r"([A-Z][a-z]?)(\d*)", s)
    if not toks or "".join(a + b for a, b in toks) != s:
        return False
    syms = [a for a, _ in toks]
    return len(syms) == len(set(syms)) and (any(b for _, b in toks) or "H" in syms)


def hill_key(counts, nH):
    parts = []
    if "C" in counts:
        parts.append(("C", counts["C"]))
    if nH:
        parts.append(("H", nH))
    parts += [(e, counts[e]) for e in sorted(counts) if e != "C"]
    return "".join(f"{e}{n if n > 1 else ''}" for e, n in parts)


def mol_counts(m):
    c = atom_counts(m)
    nH = c.pop("H", 0)
    return c, nH


# Phân loại theo chương trình phổ thông (dùng riêng cho tab đồng phân)
ISO_GROUPS = [
    ("ancol bậc I", "[CX4;H2,H3][OX2H]"), ("ancol bậc II", "[CX4;H1]([#6])([#6])[OX2H]"),
    ("ancol bậc III", "[CX4;H0]([#6])([#6])([#6])[OX2H]"), ("phenol", "c[OX2H]"),
    ("ete", "[#6;!$([#6]=O)][OX2][#6;!$([#6]=O)]"), ("anđehit", "[CX3;H1,H2;!$(C[OX2,NX3])]=O"),
    ("xeton", "[#6][CX3](=O)[#6]"), ("axit cacboxylic", "[CX3](=O)[OX2H1]"), ("este", "[CX3](=O)[OX2][#6]"),
    ("amin bậc I", "[NX3;H2;!$(NC=[O,N,S])][#6]"), ("amin bậc II", "[NX3;H1;!$(NC=[O,N,S])]([#6])[#6]"),
    ("amin bậc III", "[NX3;H0;!$(NC=[O,N,S])]([#6])([#6])[#6]"), ("amit", "[NX3][CX3]=O"),
    ("nitro", "[N+](=O)[O-]"), ("nitrin", "[CX2]#[NX1]"), ("anken (C=C)", "[CX3]=[CX3]"), ("ankin (C≡C)", "[CX2]#[CX2]"),
    ("hợp chất thơm", "a"), ("dẫn xuất halogen", "[#6][F,Cl,Br,I]"),
]
_ISO_GP = [(n, Chem.MolFromSmarts(p)) for n, p in ISO_GROUPS]
UNSTABLE = [
    ("enol (OH trên C=C)", "[OX2H][CX3]=[CX3]"), ("ynol (OH trên C≡C)", "[OX2H][CX2]#[CX2]"),
    ("hai nhóm OH trên cùng một C", "[CX4]([OX2H])[OX2H]"), ("hemiaxetal", "[CX4]([OX2H])[OX2][#6]"),
    ("OH và halogen trên cùng một C", "[CX4]([OX2H])[F,Cl,Br,I]"), ("OH và N trên cùng một C", "[CX4]([OX2H])[NX3]"),
]
_UNST = [(n, Chem.MolFromSmarts(p)) for n, p in UNSTABLE]


_PAIR = Chem.MolFromSmarts("[CX3](=O)[OX2,NX3]")
_NITRO = Chem.MolFromSmarts("[N+](=O)[O-]")


def func_units(m):
    """Số nhóm chức chứa dị tố: axit/este/amit và nitro mỗi nhóm chỉ tính 1 dù có nhiều nguyên tử."""
    n_het = sum(1 for a in m.GetAtoms() if a.GetSymbol() in ("O", "N", "S", "F", "Cl", "Br", "I"))
    return n_het - len(m.GetSubstructMatches(_PAIR)) - 2 * len(m.GetSubstructMatches(_NITRO))


def is_mono_open(m):
    """Đơn chức (tối đa 1 nhóm chức chứa dị tố) và không có vòng no/không thơm (vòng benzen vẫn được giữ)."""
    return func_units(m) <= 1 and not any(a.IsInRing() and not a.GetIsAromatic() for a in m.GetAtoms())


def iso_labels(m):
    lab = [n for n, p in _ISO_GP if m.HasSubstructMatch(p)]
    has_ring = any(not a.GetIsAromatic() and a.IsInRing() for a in m.GetAtoms())
    if not lab:
        if all(a.GetSymbol() == "C" for a in m.GetAtoms()):
            return ["xicloankan"] if has_ring else ["ankan"]
        lab = ["khác"]
    if has_ring:
        lab.append("có vòng không thơm")
    return lab


@st.cache_data(show_spinner=False, max_entries=64)
def iso_enumerate(fkey, strict):
    counts, nH = parse_formula(fkey)
    try:
        return {"ok": True, "smiles": enumerate_isomers(counts, nH, time_limit=ISO_TIME, strict=strict)}
    except TooBig as e:
        return {"ok": False, "why": str(e)}


def stereo_split(m):
    """(tổng, hình học, quang học): số dạng lập thể; hình học = cis/trans bỏ qua quang học; quang học = bỏ qua cis/trans."""
    try:
        opts = StereoEnumerationOptions(onlyUnassigned=True, unique=True, tryEmbedding=False, maxIsomers=64)
        isos = list(EnumerateStereoisomers(m, options=opts))
    except Exception:
        return 1, 1, 1
    geo, opt = set(), set()
    for x in isos:
        a = Chem.Mol(x)  # hình học: giữ cis/trans của nối đôi và cấu hình tương đối trên vòng; bỏ tâm bất đối ngoài vòng và gộp cặp đối quang
        for at in a.GetAtoms():
            if not at.IsInRing():
                at.SetChiralTag(Chem.ChiralType.CHI_UNSPECIFIED)
        s1 = Chem.MolToSmiles(a)
        mir = Chem.MolFromSmiles(mirror(s1))
        geo.add(min(s1, Chem.MolToSmiles(mir)) if mir is not None else s1)
        b = Chem.Mol(x)  # quang học: giữ mọi tâm bất đối, bỏ cis/trans của nối đôi
        for bd in b.GetBonds():
            if bd.GetBondType() == Chem.BondType.DOUBLE:
                bd.SetStereo(Chem.BondStereo.STEREONONE)
                bd.SetBondDir(Chem.BondDir.NONE)
        opt.add(Chem.MolToSmiles(b))
    return max(1, len(isos)), max(1, len(geo)), max(1, len(opt))


# Từ vựng nhóm mà AI được phép dùng; mỗi từ mở rộng thành các nhãn do bộ máy phân loại
GROUP_VOCAB = {
    "ankan": ["ankan"], "xicloankan": ["xicloankan"], "anken": ["anken (C=C)"], "ankin": ["ankin (C≡C)"],
    "thơm": ["hợp chất thơm"], "ancol": ["ancol bậc I", "ancol bậc II", "ancol bậc III"],
    "ancol bậc I": ["ancol bậc I"], "ancol bậc II": ["ancol bậc II"], "ancol bậc III": ["ancol bậc III"],
    "phenol": ["phenol"], "ete": ["ete"], "anđehit": ["anđehit"], "xeton": ["xeton"],
    "axit cacboxylic": ["axit cacboxylic"], "este": ["este"],
    "amin": ["amin bậc I", "amin bậc II", "amin bậc III"], "amin bậc I": ["amin bậc I"],
    "amin bậc II": ["amin bậc II"], "amin bậc III": ["amin bậc III"], "amit": ["amit"], "nitro": ["nitro"],
    "nitrin": ["nitrin"], "dẫn xuất halogen": ["dẫn xuất halogen"],
}
PRESETS = {
    "mono": {"ben": True, "chuc": "don", "mach": "ho_hoac_thom", "nhom": [], "nhom_ten": [], "kieu": "bat_ky", "lap_the": "khong", "defaults": []},
    "pho": {"ben": True, "chuc": "bat_ky", "mach": "bat_ky", "nhom": [], "nhom_ten": [], "kieu": "bat_ky", "lap_the": "khong", "defaults": []},
    "math": {"ben": False, "chuc": "bat_ky", "mach": "bat_ky", "nhom": [], "nhom_ten": [], "kieu": "bat_ky", "lap_the": "khong", "defaults": []},
}


# Điều kiện "tác dụng được với ..." (theo SGK phổ thông). Máy tự kiểm tra từ cấu tạo, AI không quyết định.
REAGENT_SMARTS = {
    "Na": ["[OX2H]"],                                                    # H linh động của nhóm -OH: ancol, phenol, axit cacboxylic
    "NaOH": ["[CX3](=O)[OX2H1]", "c[OX2H]", "[CX3](=O)[OX2][#6]", "[#6][F,Cl,Br,I]"],   # axit, phenol, este (thủy phân), dẫn xuất halogen
    "NaHCO3": ["[CX3](=O)[OX2H1]"],                                      # chỉ axit cacboxylic giải phóng CO2
    "AgNO3/NH3": ["[CX3H1]=O", "[CX2H]#[CX2]"],                          # nhóm -CHO (anđehit, HCOO-) và ankin-1
    "dung dịch brom": ["[CX3]=[CX3]", "[CX2]#[CX2]", "[CX3H1]=O"],       # liên kết bội và nhóm -CHO
}
_RX = {k: [Chem.MolFromSmarts(x) for x in v] for k, v in REAGENT_SMARTS.items()}
RX_ALIAS = {"na": "Na", "kim loại na": "Na", "naoh": "NaOH", "dung dịch naoh": "NaOH", "nahco3": "NaHCO3", "agno3/nh3": "AgNO3/NH3",
            "tráng bạc": "AgNO3/NH3", "tráng gương": "AgNO3/NH3", "dung dịch brom": "dung dịch brom", "nước brom": "dung dịch brom", "br2": "dung dịch brom"}


def reacts(m, key):
    return any(m.HasSubstructMatch(pt) for pt in _RX[key])


def _rx_names(lst):
    out = []
    for g in lst or []:
        k = RX_ALIAS.get(str(g).strip().lower())
        if k and k not in out:
            out.append(k)
    return out


def norm_params(raw):
    """Kiểm tra tham số AI trích ra: chỉ nhận giá trị trong danh mục. Giá trị AI để trống thì dùng mặc định và ghi rõ."""
    raw = raw or {}
    warn, defaults = [], []
    names = []
    for g in raw.get("nhom") or []:
        key = str(g).strip().lower().replace("đ", "đ")
        hit = next((k for k in GROUP_VOCAB if k.lower() == key), None)
        if hit:
            names.append(hit)
        else:
            warn.append(f"Bỏ qua nhóm không có trong danh mục: {g}")
    p = {"ben": True, "nhom_ten": names, "nhom": [GROUP_VOCAB[n] for n in names]}
    kieu = raw.get("kieu_nhom")
    p["kieu"] = kieu if kieu in ("bat_ky", "tat_ca") else "bat_ky"
    for k, ok, dflt in (("chuc", ("don", "da", "bat_ky"), "don"), ("mach", ("ho", "vong", "bat_ky"), "ho_hoac_thom"),
                        ("lap_the", ("khong", "hinh_hoc", "quang_hoc", "tat_ca"), "khong")):
        v = raw.get(k)
        if v in ok:
            p[k] = v
        else:
            p[k] = dflt
            defaults.append(k)
    if "xicloankan" in names and "mach" in defaults:
        p["mach"] = "bat_ky"
    p["phan_ung"] = _rx_names(raw.get("phan_ung"))
    p["khong_phan_ung"] = [k for k in _rx_names(raw.get("khong_phan_ung")) if k not in p["phan_ung"]]
    p["kieu_pu"] = "bat_ky" if raw.get("kieu_phan_ung") == "bat_ky" else "tat_ca"
    if (p["phan_ung"] or p["khong_phan_ung"]) and "chuc" in defaults and "mach" in defaults:
        p["chuc"] = p["mach"] = "bat_ky"   # hỏi theo tính chất hóa học thì xét mọi cấu tạo, không giới hạn đơn chức mạch hở
    p["defaults"] = defaults
    return p, warn


def pass_filters(m, labels, p):
    u = func_units(m)
    if (p["chuc"] == "don" and u > 1) or (p["chuc"] == "da" and u < 2):
        return False
    rings = m.GetRingInfo().NumRings()
    nonarom = any(a.IsInRing() and not a.GetIsAromatic() for a in m.GetAtoms())
    if (p["mach"] == "ho" and rings) or (p["mach"] == "vong" and not rings) or (p["mach"] == "ho_hoac_thom" and nonarom):
        return False
    if p["nhom"]:
        hit = [bool(set(labels) & set(g)) for g in p["nhom"]]
        if not (all(hit) if p["kieu"] == "tat_ca" else any(hit)):
            return False
    if p.get("phan_ung"):
        hit = [reacts(m, k) for k in p["phan_ung"]]
        if not (all(hit) if p.get("kieu_pu") != "bat_ky" else any(hit)):
            return False
    if any(reacts(m, k) for k in p.get("khong_phan_ung") or []):
        return False
    return True


PARSE_PROMPT = """Bạn là bộ PHÂN TÍCH CÂU HỎI Hóa học. Nhiệm vụ DUY NHẤT: trích tham số từ câu hỏi về đồng phân. TUYỆT ĐỐI không đếm, không liệt kê chất, không trả lời câu hỏi.
Từ vựng nhóm (chỉ dùng đúng các chuỗi này): ankan, xicloankan, anken, ankin, thơm, ancol, ancol bậc I, ancol bậc II, ancol bậc III, phenol, ete, anđehit, xeton, axit cacboxylic, este, amin, amin bậc I, amin bậc II, amin bậc III, amit, nitro, nitrin, dẫn xuất halogen.
Chỉ trả về MỘT đối tượng JSON, không markdown:
{"cong_thuc":"công thức phân tử viết liền, ví dụ C4H8O2, hoặc null",
"chat_goc":"tên hoặc SMILES của chất nếu câu hỏi nhắc một chất cụ thể thay vì công thức, hoặc null",
"nhom":["nhóm mà đồng phân cần tìm phải thuộc, lấy từ từ vựng; để [] nếu câu hỏi không nêu nhóm"],
"kieu_nhom":"bat_ky nếu chỉ cần thuộc ít nhất một nhóm, tat_ca nếu phải có đồng thời mọi nhóm, null nếu không nêu",
"phan_ung":["các chất mà đồng phân PHẢI tác dụng được, chỉ dùng: Na, NaOH, NaHCO3, AgNO3/NH3, dung dịch brom; [] nếu không nêu"],
"khong_phan_ung":["các chất mà đồng phân KHÔNG được tác dụng (câu hỏi nói 'không tác dụng với ...'), cùng danh mục trên; [] nếu không nêu"],
"kieu_phan_ung":"tat_ca nếu phải tác dụng đồng thời (và), bat_ky nếu chỉ cần một trong các chất (hoặc), null nếu không nêu",
"chuc":"don nếu câu hỏi nói đơn chức, da nếu nói đa chức hoặc tạp chức, bat_ky nếu nói rõ tính mọi loại, null nếu không nhắc",
"mach":"ho nếu mạch hở, vong nếu mạch vòng, bat_ky nếu nói rõ tính cả hai, null nếu không nhắc",
"lap_the":"khong nếu nói không tính đồng phân lập thể, hinh_hoc nếu tính thêm đồng phân hình học (cis-trans), quang_hoc nếu tính thêm đồng phân quang học, tat_ca nếu tính mọi đồng phân lập thể, null nếu không nhắc",
"can_hoi_lai":"một câu hỏi làm rõ nếu thiếu công thức hoặc chất, hoặc câu hỏi mơ hồ; nếu không thì để rỗng",
"tom_tat":"câu hỏi được hiểu lại ngắn gọn bằng tiếng Việt"}
Tính chất hóa học (tác dụng được với Na, NaOH...) đặt vào phan_ung, TUYỆT ĐỐI không suy ra nhóm chức từ tính chất. Nếu câu hỏi nêu tính chất ngoài danh mục (ví dụ tác dụng với Cu(OH)2, với H2) thì ghi vào can_hoi_lai là chưa hỗ trợ điều kiện đó. Không đoán những gì câu hỏi không nói: để null hoặc []. Ví dụ: 'Có bao nhiêu đồng phân este của C4H8O2?' thì nhom=["este"], cong_thuc="C4H8O2", các mục còn lại null."""


def parse_question(q):
    raw = ask_ai([PARSE_PROMPT + "\n\nCâu hỏi: " + q], temperature=0, lang_note=False)
    p, warn = norm_params(raw)
    return p, warn, raw


def resolve_formula(img, txt):
    """Trả về (counts, nH, SMILES chất gốc hoặc None, lỗi hoặc None)."""
    if img:
        smi, _ = transcribe_student(img)
        m, err = parse_student(smi)
        if m is None:
            return None, None, None, "Hình vẽ sai nên không xác định được công thức: " + (err or "không đọc được hình")
    elif is_simple_formula(txt):
        try:
            c, h = parse_formula(txt)
            return c, h, None, None
        except ValueError as e:
            return None, None, None, f"Công thức không hợp lệ ({e})."
    else:
        m, err = parse_student(txt) if smiles_like(txt) else (None, None)
        if m is None:
            smi = to_smiles(None, txt)  # tên chất hoặc công thức thu gọn: nhờ AI đổi sang SMILES
            m, err = parse_student(smi)
            if m is None:
                return None, None, None, "Không hiểu chất đã nhập. Hãy gõ công thức phân tử (ví dụ C4H10O), SMILES hoặc tên chất."
    c, h = mol_counts(m)
    if any(e not in VALENCE for e in c):
        return None, None, None, "Chất có nguyên tố chưa được hỗ trợ."
    return c, h, Chem.MolToSmiles(m, isomericSmiles=False), None


def ai_names(smiles_list):
    """Nhờ AI đặt tên. Cấu trúc do thuật toán sinh nên chỉ phần tên có thể sai."""
    lines = "\n".join(f"{i + 1}. {s_}" for i, s_ in enumerate(smiles_list))
    r = ask_ai([RULES_ISO + "\n\nĐặt tên theo danh pháp SGK cho từng chất sau (theo đúng thứ tự). "
                'Chỉ trả JSON {"ten":["tên 1","tên 2",...]} có đúng ' + str(len(smiles_list)) + " phần tử.\n" + lines], temperature=0)
    names = r.get("ten") or []
    return {s_: (names[i] if i < len(names) else "") for i, s_ in enumerate(smiles_list)}


_SMI_RE = re.compile(r"[A-Za-z0-9@+\-\[\]()=#$/\\%.:]+")


def smiles_like(t):
    """Chuỗi giống SMILES thật: không có khoảng trắng hoặc chữ có dấu. Tránh câu tiếng Việt như 'Có bao nhiêu...' bị RDKit đọc nhầm."""
    t = (t or "").strip()
    return bool(t) and _SMI_RE.fullmatch(t) is not None and Chem.MolFromSmiles(t) is not None


def to_smiles(img, text):
    if smiles_like(text):
        return text
    prompt = RULES + '\n\nChuyển chất sau thành SMILES chuẩn. Chỉ trả JSON {"smiles":"","ten":""}, để rỗng nếu không đọc được.'
    if img:
        r = ask_ai([types.Part.from_bytes(data=to_jpeg(img), mime_type="image/jpeg"), prompt])
    elif text:
        r = ask_ai([prompt + "\nChất: " + text])
    else:
        return ""
    return (r.get("smiles") or "").strip()


REL = {
    "cung_chat": ("warning", "Hai công thức biểu diễn **cùng một chất**, không phải đồng phân."),
    "khac_cong_thuc": ("error", "**Không phải đồng phân** vì khác công thức phân tử."),
    "cau_tao": ("success", "Hai chất là **đồng phân cấu tạo** của nhau."),
    "hinh_hoc": ("success", "Hai chất là **đồng phân hình học (cis–trans)** của nhau."),
    "doi_quang": ("success", "Hai chất là **đồng phân quang học (đối quang)** của nhau."),
    "lap_the": ("success", "Hai chất là **đồng phân lập thể** (không phải đối quang) của nhau."),
}


def compare_ui_result(s1, s2):
    m1, m2 = Chem.MolFromSmiles(s1), Chem.MolFromSmiles(s2)
    if m1 is None or m2 is None:
        st.error("Không đọc được một trong hai chất. Hãy kiểm tra lại ảnh hoặc nhập SMILES.")
        return
    c1, c2 = st.columns(2)
    for col, m, s_, tag in ((c1, m1, s1, "A"), (c2, m2, s2, "B")):
        with col:
            st.markdown(f"**Chất {tag}**")
            st.image(Draw.MolToImage(m, size=(320, 240)))
            st.markdown(f"{pretty(formula_of(m))} · M = {Descriptors.MolWt(m):.2f} g/mol")
            st.code(s_, language=None)
    rel = relation(m1, m2)
    kind, msg = REL[rel]
    getattr(st, kind)(msg)
    if rel == "khac_cong_thuc":
        st.markdown(f"{pretty(formula_of(m1))} ≠ {pretty(formula_of(m2))}")
        return
    if rel == "cung_chat":
        return
    try:
        r = ask_ai([RULES_ISO + f'\n\nChất A: {s1}\nChất B: {s2}\nRDKit đã xác nhận quan hệ: {msg}\n'
                    'Hãy đặt tên hai chất và giải thích ngắn gọn theo SGK. Chỉ trả JSON '
                    '{"ten_A":"","ten_B":"","loai_dong_phan":"ví dụ: đồng phân nhóm chức","giai_thich":"2-3 câu: điểm khác nhau về cấu tạo hoặc không gian"}'])
        st.markdown(f"**Tên:** A = {r.get('ten_A', '')}; B = {r.get('ten_B', '')}")
        if r.get("loai_dong_phan"):
            st.markdown("**Loại đồng phân:** " + r["loai_dong_phan"])
        if r.get("giai_thich"):
            st.markdown(r["giai_thich"])
    except Exception as e:
        st.caption(f"Không lấy được phần giải thích: {type(e).__name__}")


def build_iso_result(fkey, orig, p):
    """Bộ máy hóa học: sinh toàn bộ đồng phân, kiểm tra và đếm theo tham số p. AI không tham gia."""
    out = iso_enumerate(fkey, p["ben"])
    if not out["ok"]:
        return {"ok": False, "why": out["why"], "fkey": fkey}
    kept, excluded, hidden = [], {}, 0
    for smi in out["smiles"]:
        m = Chem.MolFromSmiles(smi)
        if p["ben"]:
            bad = next((n for n, pt in _UNST if m.HasSubstructMatch(pt)), None)
            if bad:
                excluded[bad] = excluded.get(bad, 0) + 1
                continue
        labels = iso_labels(m)
        if not pass_filters(m, labels, p):
            hidden += 1
            continue
        tot, geo, opt = stereo_split(m)
        kept.append({"smiles": smi, "labels": labels, "stereo": tot, "geo": geo, "opt": opt})
    return {"ok": True, "fkey": fkey, "params": p, "kept": kept, "excluded": excluded, "hidden": hidden,
            "total_math": len(out["smiles"]), "orig": orig}


LB_CHUC = {"don": "đơn chức", "da": "đa chức hoặc tạp chức", "bat_ky": "mọi loại chức"}
LB_MACH = {"ho": "mạch hở", "vong": "mạch vòng", "ho_hoac_thom": "mạch hở hoặc vòng benzen", "bat_ky": "mọi loại mạch"}
LB_LT = {"khong": "không tính đồng phân lập thể", "hinh_hoc": "kể cả đồng phân hình học (cis–trans)",
         "quang_hoc": "kể cả đồng phân quang học", "tat_ca": "kể cả mọi đồng phân lập thể"}


def answer_of(r):
    k, lt = r["kept"], r["params"]["lap_the"]
    return {"hinh_hoc": sum(x["geo"] for x in k), "quang_hoc": sum(x["opt"] for x in k),
            "tat_ca": sum(x["stereo"] for x in k)}.get(lt, len(k))


CHAIN = ["", "met", "et", "prop", "but", "pent", "hex", "hept", "oct", "non", "đec"]
HALO = {"F": "flo", "Cl": "clo", "Br": "brom", "I": "iot"}
MULTI = ["", "", "đi", "tri", "tetra", "penta", "hexa"]
COMMON_NAME = {
    "2-metylpropan-1-ol": "isobutyl ancol", "2-metylpropan-2-ol": "tert-butyl ancol", "metanal": "anđehit fomic",
    "etanal": "anđehit axetic", "propanal": "anđehit propionic", "propanon": "axeton", "axit metanoic": "axit fomic",
    "axit etanoic": "axit axetic", "axit propanoic": "axit propionic", "axit butanoic": "axit butiric",
    "axit 2-metylpropanoic": "axit isobutiric", "2-metylpropan": "isobutan", "2-metylbutan": "isopentan",
    "2,2-đimetylpropan": "neopentan", "eten": "etilen", "propen": "propilen", "etin": "axetilen",
}
AROMATIC = {"Cc1ccccc1": "toluen", "CCc1ccccc1": "etylbenzen", "Cc1ccccc1C": "o-xilen", "Cc1cccc(C)c1": "m-xilen",
            "Cc1ccc(C)cc1": "p-xilen", "OCc1ccccc1": "ancol benzylic", "COc1ccccc1": "metyl phenyl ete",
            "Cc1ccccc1O": "o-crezol", "Cc1cccc(O)c1": "m-crezol", "Cc1ccc(O)cc1": "p-crezol"}
AROMATIC_FORMULA = {"toluen": "C6H5-CH3", "etylbenzen": "C6H5-CH2-CH3", "o-xilen": "o-CH3-C6H4-CH3", "m-xilen": "m-CH3-C6H4-CH3",
                    "p-xilen": "p-CH3-C6H4-CH3", "ancol benzylic": "C6H5-CH2-OH", "metyl phenyl ete": "C6H5-O-CH3",
                    "o-crezol": "o-CH3-C6H4-OH", "m-crezol": "m-CH3-C6H4-OH", "p-crezol": "p-CH3-C6H4-OH"}
TITLE = {"ankan": "ankan", "anken": "anken (có liên kết C=C)", "ankin": "ankin/ankađien", "ancol": "ancol (có nhóm -OH)",
         "ete": "ete (có liên kết C-O-C)", "anđehit": "anđehit (có nhóm -CHO)", "xeton": "xeton (có nhóm >C=O)",
         "axit": "axit cacboxylic (có nhóm -COOH)", "este": "este (có nhóm -COO-)", "amin": "amin",
         "halogen": "dẫn xuất halogen", "thơm": "hợp chất thơm"}


def _carbons(m, start, blocked=()):
    seen, todo = {start}, [start]
    while todo:
        for n in m.GetAtomWithIdx(todo.pop()).GetNeighbors():
            i = n.GetIdx()
            if n.GetSymbol() == "C" and i not in seen and i not in blocked:
                seen.add(i)
                todo.append(i)
    return seen


def _order(m, i, j):
    return int(m.GetBondBetweenAtoms(i, j).GetBondTypeAsDouble())


def _alkyl(m, i, parent):
    """Tên gốc hiđrocacbon gắn vào parent qua nguyên tử i; None nếu gốc quá phức tạp."""
    def nbs(a, p):
        return [n for n in m.GetAtomWithIdx(a).GetNeighbors() if n.GetIdx() != p]
    size, stack, multi, branch = 0, [(i, parent)], [], []
    while stack:
        a, p = stack.pop()
        size += 1
        kids = nbs(a, p)
        if any(k.GetSymbol() != "C" for k in kids):
            return None
        if len(kids) > 1:
            branch.append((a, len(kids)))
        for k in kids:
            if _order(m, a, k.GetIdx()) > 1:
                multi.append((a, _order(m, a, k.GetIdx())))
            stack.append((k.GetIdx(), a))
    if multi:
        if size in (2, 3) and multi == [(i if size == 2 else multi[0][0], 2)] and not branch:
            return "vinyl" if size == 2 else ("anlyl" if multi[0][0] != i else None)
        return None
    if not branch:
        return CHAIN[size] + "yl" if size < len(CHAIN) else None
    first = len(nbs(i, parent))
    if size == 3:
        return "isopropyl"
    if size == 4:
        return "tert-butyl" if first == 3 else "sec-butyl" if first == 2 else "isobutyl"
    return None


def _chain(m, carbons, main=None, fixed=False):
    """Chọn mạch chính và đánh số. main: C mang nhóm chức; fixed: C đó phải là số 1."""
    adj = {i: [n.GetIdx() for n in m.GetAtomWithIdx(i).GetNeighbors() if n.GetIdx() in carbons] for i in carbons}
    best = None

    def walk(path):
        yield path
        for n in adj[path[-1]]:
            if n not in path:
                yield from walk(path + [n])

    for start in ([main] if fixed else carbons):
        for path in walk([start]):
            if main is not None and main not in path:
                continue
            subs, bad = [], False
            for pos, i in enumerate(path, 1):
                for n in m.GetAtomWithIdx(i).GetNeighbors():
                    s_ = n.GetSymbol()
                    if n.GetIdx() in path or (s_ not in HALO and n.GetIdx() not in carbons):
                        continue
                    nm = HALO.get(s_) or _alkyl(m, n.GetIdx(), i)
                    bad = bad or nm is None or _order(m, i, n.GetIdx()) > 1
                    subs.append((pos, nm or ""))
            if bad:
                continue
            db = [p for p in range(1, len(path)) if _order(m, path[p - 1], path[p]) == 2]
            tb = [p for p in range(1, len(path)) if _order(m, path[p - 1], path[p]) == 3]
            key = (-len(db + tb), -len(path), -len(subs), path.index(main) if main is not None else 0,
                   sorted(db + tb), sorted(p for p, _ in subs), [p for p, _ in sorted(subs, key=lambda x: x[1])])
            if best is None or key < best[0]:
                best = (key, path, subs, db, tb)
    if best is None or len(best[1]) >= len(CHAIN):
        return None
    _, path, subs, db, tb = best
    n, group = len(path), {}
    for pos, nm in subs:
        group.setdefault(nm, []).append(pos)
    prefix = "-".join((f"{','.join(map(str, sorted(v)))}-" if n > 1 and not (n == 2 and len(subs) == 1) else "") + MULTI[len(v)] + nm
                      for nm, v in sorted(group.items()))
    stem = CHAIN[n]
    if db or tb:
        if len(db) > 1:
            stem += "a"
        for locs, end in ((db, "en"), (tb, "in")):
            if locs:
                word = MULTI[len(locs)] + end
                stem += f"-{','.join(map(str, locs))}-{word}" if n > 3 else word
    else:
        stem += "an"
    return prefix, stem, (path.index(main) + 1 if main is not None else 0), n


def _join(prefix, stem, suffix, loc, n):
    return prefix + stem + (f"-{loc}-{suffix}" if n > 2 else suffix)


def iso_info(smi):
    """(loại, tên, ghi chú bậc) của một đồng phân; tên None nếu máy chưa đặt tên được."""
    m = Chem.MolFromSmiles(smi)
    can = Chem.MolToSmiles(m, isomericSmiles=False)
    for k, v in AROMATIC.items():
        if Chem.CanonSmiles(k) == can:
            return "thơm", v, ""
    syms = [a.GetSymbol() for a in m.GetAtoms()]
    if m.GetRingInfo().NumRings() or set(syms) - {"C", "O", "N", *HALO}:
        return None, None, ""
    hetero = [a for a in m.GetAtoms() if a.GetSymbol() in "ON"]
    cs = {a.GetIdx() for a in m.GetAtoms() if a.GetSymbol() == "C"}

    def match(p):
        return m.GetSubstructMatches(Chem.MolFromSmarts(p))
    if not hetero:
        r = _chain(m, cs)
        if not r:
            return None, None, ""
        prefix, stem, _, _ = r
        if any(s_ in HALO for s_ in syms):
            return "halogen", prefix + stem, ""
        kind = "ankan" if stem.endswith("an") else "anken" if stem.endswith("en") and "đi" not in stem else "ankin"
        return kind, prefix + stem, ""
    if any(s_ in HALO for s_ in syms):
        return None, None, ""
    for kind, patt, size in (("axit", "[CX3](=O)[OX2H1]", 2), ("este", "[CX3](=O)[OX2][#6]", 2),
                             ("anđehit", "[CX3;H1,H2]=O", 1), ("xeton", "[#6][CX3](=O)[#6]", 1)):
        hit = match(patt)
        if not hit or len(hetero) != size:
            continue
        c = hit[0][1] if kind == "xeton" else hit[0][0]
        if kind == "este":
            o, rc = hit[0][2], hit[0][3]
            alkyl, r = _alkyl(m, rc, o), _chain(m, _carbons(m, c, (rc,)), c, True)
            if not alkyl or not r:
                return "este", None, ""
            acyl = r[0] + r[1] + "oat"
            acyl = {"metanoat": "fomat", "etanoat": "axetat", "propanoat": "propionat"}.get(acyl, acyl)
            return kind, f"{alkyl} {acyl}", ""
        r = _chain(m, cs, c, kind != "xeton")
        if not r:
            return kind, None, ""
        prefix, stem, loc, n = r
        if kind == "axit":
            return kind, "axit " + prefix + stem + "oic", ""
        if kind == "anđehit":
            return kind, prefix + stem + "al", ""
        return kind, prefix + stem + (f"-{loc}-on" if n > 3 else "on"), ""
    if len(hetero) != 1:
        return None, None, ""
    x = hetero[0]
    nbs = [n.GetIdx() for n in x.GetNeighbors()]
    if any(b.GetBondTypeAsDouble() != 1 for b in x.GetBonds()):
        return None, None, ""
    if x.GetSymbol() == "O" and len(nbs) == 2:
        names = [_alkyl(m, i, x.GetIdx()) for i in nbs]
        if not all(names):
            return "ete", None, ""
        a, b = sorted(names)
        return "ete", (f"đi{a} ete" if a == b else f"{a} {b} ete"), ""
    degree = ["", "I", "II", "III"]
    if x.GetSymbol() == "O":
        c = nbs[0]
        r = _chain(m, cs, c)
        deg = max(1, sum(n.GetSymbol() == "C" for n in m.GetAtomWithIdx(c).GetNeighbors()))
        if not r:
            return "ancol", None, ""
        return "ancol", _join(r[0], r[1], "ol", r[2], r[3]), "ancol bậc " + degree[deg]
    parts = sorted((( len(_carbons(m, i)), i) for i in nbs), reverse=True)
    c = parts[0][1]
    r = _chain(m, _carbons(m, c), c)
    others = [_alkyl(m, i, x.GetIdx()) for _, i in parts[1:]]
    if not r or not all(others):
        return "amin", None, ""
    n_part = ""
    if others:
        a = sorted(others)
        n_part = (f"N,N-đi{a[0]}" if len(a) == 2 and a[0] == a[1] else "-".join("N-" + i for i in a))
    name = _join(r[0], r[1], "amin", r[2], r[3])
    return "amin", n_part + name, "amin bậc " + degree[len(nbs)]


def _alcohol_old(smi):
    """(tên, bậc, số nhánh, CTCT thu gọn) của ancol no, đơn chức, mạch hở. None nếu không thuộc loại này."""
    m = Chem.MolFromSmiles(smi)
    if m is None or m.GetRingInfo().NumRings() or any(b.GetBondTypeAsDouble() != 1 for b in m.GetBonds()):
        return None
    oxy = [a for a in m.GetAtoms() if a.GetSymbol() == "O"]
    if len(oxy) != 1 or oxy[0].GetDegree() != 1 or any(a.GetSymbol() not in "CO" for a in m.GetAtoms()):
        return None
    adj = {a.GetIdx(): [n.GetIdx() for n in a.GetNeighbors() if n.GetSymbol() == "C"]
           for a in m.GetAtoms() if a.GetSymbol() == "C"}
    c_oh = oxy[0].GetNeighbors()[0].GetIdx()

    def walk(path):
        yield path
        for n in adj[path[-1]]:
            if n not in path:
                yield from walk(path + [n])

    def branch(i, parent):
        kids = [n for n in adj[i] if n != parent]
        size, linear = 1, len(kids) <= 1
        for n in kids:
            s_, l_ = branch(n, i)
            size, linear = size + s_, linear and l_
        return size, linear

    def sub_name(i, parent):
        size, linear = branch(i, parent)
        if linear:
            return CHAIN[size] + "yl"
        kids = [n for n in adj[i] if n != parent]
        return "isopropyl" if size == 3 and len(kids) == 2 else None

    best = None
    for start in adj:
        for path in walk([start]):
            if c_oh not in path:
                continue
            subs = [(pos, sub_name(n, i)) for pos, i in enumerate(path, 1) for n in adj[i] if n not in path]
            if any(nm is None for _, nm in subs):
                continue
            key = (-len(path), -len(subs), path.index(c_oh) + 1, sorted(p for p, _ in subs),
                   [p for p, nm in sorted(subs, key=lambda x: x[1])])
            if best is None or key < best[0]:
                best = (key, path, subs)
    if best is None or len(best[1]) >= len(CHAIN):
        return None
    _, path, subs = best
    group = {}
    for pos, nm in subs:
        group.setdefault(nm, []).append(pos)
    prefix = "-".join(f"{','.join(map(str, sorted(v)))}-{['', '', 'đi', 'tri', 'tetra', 'penta'][len(v)]}{nm}"
                      for nm, v in sorted(group.items()))
    n = len(path)
    name = prefix + CHAIN[n] + ("anol" if n <= 2 else f"an-{path.index(c_oh) + 1}-ol")

    def cond(i, came):
        h = m.GetAtomWithIdx(i).GetTotalNumHs()
        return "C" + ("" if h == 0 else "H" if h == 1 else f"H{h}")

    def side(i, parent):   # nhóm nhánh viết trong ngoặc
        return cond(i, parent) + "".join(side(x, i) if len(adj[i]) == 2 else f"({side(x, i)})" for x in adj[i] if x != parent)

    parts = []
    for k in range(n - 1, -1, -1):   # viết mạch sao cho -OH nằm về phía bên phải như SGK
        i = path[k]
        txt = cond(i, None)
        if i == c_oh and k != 0:
            txt += "(OH)"
        txt += "".join(f"({side(x, i)})" for x in adj[i] if x not in path)
        if i == c_oh and k == 0:
            txt += "-OH"
        parts.append(txt)
    degree = max(1, len(adj[c_oh]))
    formula = "-".join(parts).translate(str.maketrans("0123456789", "₀₁₂₃₄₅₆₇₈₉"))
    return name, degree, len(subs), formula


def alcohol_formula(smi):
    r = _alcohol_old(smi)
    return r[3] if r else None


def english_name(name):
    """Đổi tên tiếng Việt do máy đặt sang tên tiếng Anh (IUPAC)."""
    special = {"o-xilen": "o-xylene", "m-xilen": "m-xylene", "p-xilen": "p-xylene", "toluen": "toluene", "etylbenzen": "ethylbenzene",
               "ancol benzylic": "benzyl alcohol", "metyl phenyl ete": "methyl phenyl ether",
               "o-crezol": "o-cresol", "m-crezol": "m-cresol", "p-crezol": "p-cresol"}
    if name in special:
        return special[name]
    n = name
    for pat, new in ((r"met(?=yl|an)", "meth"), (r"(?<![axmh])et(?=yl|an|en|in)", "eth"), (r"đ", "d"), (r"anlyl", "allyl"),
                     (r"clo", "chloro"), (r"brom", "bromo"), (r"flo", "fluoro"), (r"iot(?!h)", "iodo"), (r"\bete$", "ether"),
                     (r"fomat$", "formate"), (r"axetat$", "acetate"), (r"propionat$", "propionate"), (r"oat$", "oate"),
                     (r"amin$", "amine"), (r"(?<!am)in$", "yne"), (r"an$", "ane"), (r"en$", "ene"), (r"on$", "one")):
        n = re.sub(pat, new, n)
    return n[5:] + " acid" if n.startswith("axit ") else n


EN_COMMON = {"isobutyl ancol": "isobutyl alcohol", "tert-butyl ancol": "tert-butyl alcohol", "anđehit fomic": "formaldehyde",
             "anđehit axetic": "acetaldehyde", "anđehit propionic": "propionaldehyde", "axeton": "acetone", "axit fomic": "formic acid",
             "axit axetic": "acetic acid", "axit propionic": "propionic acid", "axit butiric": "butyric acid",
             "axit isobutiric": "isobutyric acid", "isobutan": "isobutane", "isopentan": "isopentane", "neopentan": "neopentane",
             "etilen": "ethylene", "propilen": "propylene", "axetilen": "acetylene"}


@st.cache_data(show_spinner=False, max_entries=600)
def tts_mp3(text, lang):
    """Âm thanh giọng Google (base64). Lỗi mạng thì ném lỗi nên không bị nhớ vào bộ đệm."""
    from gtts import gTTS
    buf = io.BytesIO()
    gTTS(text, lang=lang[:2], timeout=6).write_to_fp(buf)
    return base64.b64encode(buf.getvalue()).decode()


VI_SOUND = [(r"anđehit", "an đê hít"), (r"ancol", "an côn"), (r"axit", "a xít"), (r"axetat", "a xê tát"), (r"fomat", "pho mát"),
            (r"propionat", "prô pi ô nát"), (r"oat\b", " ô át"), (r"oic\b", " ô íc"), (r"metyl", " mê tin "), (r"etyl", " ê tin "),
            (r"propyl", " prô pin "), (r"butyl", " bu tin "), (r"met(?=an)", " mê t"), (r"(?<![axm])et(?=an|en|in)", " ê t"),
            (r"prop", " prô p"), (r"but", " bu t"), (r"pent", " pen t"), (r"hex", " héc x"), (r"ete\b", " ê te"),
            (r"amin\b", " a min"), (r"ol\b", " ôn"), (r"al\b", " an")]


def vi_say(name):
    """Phiên âm tên chất để giọng tiếng Việt đọc từng âm cho rõ."""
    t = name
    for pat, new in VI_SOUND:
        t = re.sub(pat, new, t)
    t = re.sub(r"\b([pt]|bu t|prô p|pen t) (?=[aei])", r"\1", t)   # ghép phụ âm với vần: "bu t an" thành "bu tan"
    t = re.sub(r"(mê|ê|bu|prô|pen) t(?=[aei])", r"\1 t", t)
    return " ".join(t.replace("-", " , ").split())


def speak_buttons(rows):
    """Nút đọc tên bằng giọng máy của trình duyệt. rows: [(nhãn nút, chữ đọc, mã giọng)]."""
    btns, online = [], True
    for label, text, lang in rows:
        say = text.replace("-", ", ") if lang.startswith("en") else text   # ngắt nhẹ giữa các phần của tên
        mp3 = ""
        if online:
            try:
                mp3 = tts_mp3(say, lang)
            except Exception:
                online = False   # không gọi được Google: dùng giọng của trình duyệt
        data = html.escape(json.dumps([say, lang, mp3]), quote=True)
        btns.append(f'<button data-s="{data}" onclick="doc(this)">🔊 {html.escape(label)}</button>')
    page = (
        "<style>body{margin:0;font-family:sans-serif}button{margin:0 6px 6px 0;padding:6px 12px;border-radius:8px;cursor:pointer;"
        "border:1px solid #0e7490;background:#ecfeff;color:#083344;font-size:14px;font-weight:600}</style>" + "".join(btns)
        + "<script>let au=null;function doc(b){const d=JSON.parse(b.dataset.s),s=window.speechSynthesis;"
          "try{if(navigator.audioSession)navigator.audioSession.type='playback'}catch(e){}"
          "if(au)au.pause();if(d[2]){au=new Audio('data:audio/mpeg;base64,'+d[2]);au.play().catch(()=>alert('Chưa phát được âm thanh. Hãy bấm lại nút đọc.'));return}"
          "if(!s){alert('Trình duyệt này không hỗ trợ đọc.');return}s.cancel();const u=new SpeechSynthesisUtterance(d[0]);"
          "u.lang=d[1];u.rate=0.95;u.pitch=1.1;const all=s.getVoices().filter(x=>x.lang.replace('_','-')===d[1]);"
          "const v=all.find(x=>/Google|Natural|Aria|Jenny|Zira|Samantha/.test(x.name))||all[0];if(v)u.voice=v;s.speak(u)}</script>")
    height = min(46 * len(rows) + 8, 330)
    if hasattr(st, "iframe"):   # bản Streamlit mới; st.components.v1.html sẽ bị gỡ
        st.iframe(page, height=height)
    else:
        components.html(page, height=height, scrolling=True)


def render_named(kept, ai=None):
    """Liệt kê từng đồng phân: tên, tên thường gọi, bậc, công thức thu gọn; gom theo loại chất."""
    if not kept or len(kept) > 60:
        return
    groups = {}
    for k in kept:
        kind, name, note = iso_info(k["smiles"])
        smi = k["smiles"]
        formula = smiles_to_condensed(smi) or smi
        if kind == "ancol" and name:
            formula = alcohol_formula(smi) or formula
        formula = AROMATIC_FORMULA.get(name, formula)
        if not name and ai and ai.get(smi):
            name = ai[smi] + " (tên do AI, cần đối chiếu)"
        groups.setdefault(kind, []).append((note, name, formula))
    for kind, items in groups.items():
        st.markdown(f"### {len(items)} đồng phân {TITLE.get(kind, 'khác')}")
        sounds = []
        for note, name, formula in sorted(items, key=lambda x: (len(x[0]), x[1] or "~")):
            formula = re.sub(r"(?<=[A-Za-z\)])\d+", lambda d: d.group().translate(str.maketrans("0123456789", "₀₁₂₃₄₅₆₇₈₉")), formula)
            common = COMMON_NAME.get(name)
            title = f"**{name if name[1:2] == '-' and name[0] in 'omp' else name[0].upper() + name[1:]}**" if name else "*Chưa đặt tên được*"
            if name and "(tên do AI" not in name:
                title += f" ({english_name(name)})"
            st.markdown(f"- {title}{' / ' + common if common else ''}{f' ({note})' if note else ''}: {formula}")
            if name and "(tên do AI" not in name:
                sounds.append((f"Đọc kiểu Việt: {name}", vi_say(name), "vi-VN"))
                sounds.append((english_name(name), english_name(name), "en-US"))
                if common:
                    sounds.append((f"Tên thường: {EN_COMMON.get(common, common)}", EN_COMMON.get(common, common), "en-US"))
        if sounds:
            speak_buttons(sounds)


def render_iso(r, names):
    kept, p = r["kept"], r["params"]
    nh = " hoặc ".join(p["nhom_ten"])
    cond = []
    if p.get("phan_ung"):
        cond.append("tác dụng được với " + (" và " if p.get("kieu_pu") != "bat_ky" else " hoặc ").join(p["phan_ung"]))
    if p.get("khong_phan_ung"):
        cond.append("không tác dụng với " + ", ".join(p["khong_phan_ung"]))
    nh = " · ".join(x for x in [nh] + cond if x)
    st.success(f"**{answer_of(r)} đồng phân** của {pretty(r['fkey'])}" + (f" ({nh})" if nh else ""))
    render_named(kept, names)
    if len(kept) <= 60:
        return   # đã liệt kê đủ tên và công thức ở trên, không cần bảng và hình khung
    hid = r["hidden"] + (sum(r["excluded"].values()) if p["ben"] else 0)
    st.caption(f"Cấu tạo {len(kept)} · kể cả hình học {sum(k['geo'] for k in kept)} · quang học {sum(k['opt'] for k in kept)} · "
               f"lập thể {sum(k['stereo'] for k in kept)} · đã ẩn hoặc loại {hid}")
    comp = {}
    for k in kept:
        for lb in k["labels"]:
            d = comp.setdefault(lb, [0, 0])
            d[0] += 1
            d[1] += k["stereo"]
    with st.expander("Thống kê theo nhóm"):
        st.dataframe([{"Nhóm": n, "Cấu tạo": v[0], "Kể cả lập thể": v[1]} for n, v in sorted(comp.items())], hide_index=True, width="stretch")
        if r["params"]["ben"] and r["excluded"]:
            st.caption("Đã loại cấu trúc kém bền: " + ", ".join(f"{n} ({v})" for n, v in r["excluded"].items()))
    pick = st.multiselect("Lọc theo nhóm", sorted(comp), key="iso_filter")
    shown = [k for k in kept if not pick or any(lb in pick for lb in k["labels"])]
    if pick:
        st.caption(f"{len(shown)} đồng phân cấu tạo thuộc nhóm đã chọn.")
    orig = r.get("orig")
    hit = next((i for i, k in enumerate(kept, 1) if k["smiles"] == orig), None) if orig else None
    if hit:
        st.info(f"Chất bạn nhập là đồng phân số {hit}.")
    rows = [{"STT": i, "Nhóm": " + ".join(k["labels"]),
             "Lập thể": "không" if k["stereo"] == 1 else f"{k['stereo']} dạng",
             **({"Tên (AI)": names.get(k["smiles"], "")} if names else {}), "SMILES": k["smiles"]} for i, k in enumerate(shown, 1)]
    st.dataframe(rows[:200], hide_index=True, width="stretch")
    if len(rows) > 200:
        st.caption(f"Hiện 200 dòng đầu trong {len(rows)}. Hãy lọc theo nhóm.")
    if rows:
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
        st.download_button("⬇️ Tải CSV", buf.getvalue().encode("utf-8-sig"), file_name=f"dong_phan_{r['fkey']}.csv", mime="text/csv", key="iso_dl")
    ms = [Chem.MolFromSmiles(k["smiles"]) for k in shown[:48]]
    if ms:
        try:
            st.image(Draw.MolsToGridImage(ms, molsPerRow=4, subImgSize=(230, 180), legends=[str(i) for i in range(1, len(ms) + 1)]))
        except Exception:
            pass


def render_understood(u, r):
    """Một dòng cho biết máy hiểu câu hỏi thế nào (chỉ khi AI đọc câu hỏi)."""
    if not u:
        return
    p = r["params"]
    dflt = set(p.get("defaults", []))
    nhom = (" và " if p["kieu"] == "tat_ca" else " hoặc ").join(p["nhom_ten"]) or "mọi nhóm"
    bits = [f"nhóm: {nhom}", LB_CHUC[p["chuc"]] + ("*" if "chuc" in dflt else ""), LB_MACH[p["mach"]] + ("*" if "mach" in dflt else ""),
            LB_LT[p["lap_the"]] + ("*" if "lap_the" in dflt else "")]
    st.caption("Máy hiểu: " + " · ".join(bits) + ("  (*: mặc định vì câu hỏi không nêu)" if dflt else ""))
    if u.get("chat_goc") and r.get("orig"):
        st.caption(f"Chất được nhắc tới: {u['chat_goc']}")
        try:
            st.image(Draw.MolToImage(Chem.MolFromSmiles(r["orig"]), size=(220, 150)))
        except Exception:
            pass
    for w in u.get("warn") or []:
        st.caption(w)


def isomer_ui():
    top = st.container()  # lỗi và lý do sai hiện ở đầu tab
    PL, PR = tool_panels(("Nhập đề hoặc công thức.", "Enter the question or formula."))
    with PL:
        q = voice_text_input("iso_q", "Câu hỏi hoặc công thức",
                             "Ví dụ: C4H10O có bao nhiêu đồng phân ancol?").strip()
        with st.expander("Tùy chọn"):
            scope = st.radio("Phạm vi khi chỉ nhập công thức", ["Đơn chức, mạch hở (đề SGK)", "Phổ thông (cả đa chức và 1 vòng)",
                                                               "Toán học (mọi cấu trúc)"], key="iso_scope")
            want_names = st.checkbox("Gọi tên bằng AI (có thể sai)", key="iso_names")
            f = st.file_uploader("Hoặc dùng ảnh công thức", type=["jpg", "jpeg", "png", "webp"], key="iso_up")
        img = f.getvalue() if f else None
        if st.button("Đếm đồng phân", type="primary", disabled=not (q or img), key="iso_go"):
            direct = bool(img) or is_simple_formula(q) or smiles_like(q)
            ai_used = bool(img or want_names or not direct)
            if ai_used and over_quota():
                show_top_error(top, "Bạn đã dùng hết số lượt của phiên này. Hãy tải lại trang để tiếp tục.")
            else:
                with st.spinner("Đang tính…"):
                    try:
                        st.session_state.iso = None
                        counts = nH = orig = err = und = None
                        if direct:
                            counts, nH, orig, err = resolve_formula(img, q)
                            p = dict(PRESETS["mono" if scope.startswith("Đơn") else ("pho" if scope.startswith("Phổ") else "math")])
                        else:
                            p, warn, raw = parse_question(q)
                            ftxt, gc = raw.get("cong_thuc"), raw.get("chat_goc")
                            und = {"warn": warn, "chat_goc": gc}
                            if ftxt and is_simple_formula(str(ftxt)):
                                counts, nH = parse_formula(str(ftxt))
                            elif gc:
                                counts, nH, orig, err = resolve_formula(None, str(gc))
                            else:
                                err = raw.get("can_hoi_lai") or "Câu hỏi chưa có công thức hoặc tên chất."
                        if err:
                            show_top_error(top, err)
                        else:
                            n_heavy = sum(counts.values())
                            fkey = hill_key(counts, nH)
                            if n_heavy > 12:
                                show_top_error(top, f"{pretty(fkey)} có {n_heavy} nguyên tử khác H, quá lớn để liệt kê chính xác (tối đa 12).")
                            else:
                                res = build_iso_result(fkey, orig, p)
                                if not res["ok"]:
                                    show_top_error(top, f"{pretty(fkey)} có quá nhiều đồng phân để sinh trong {ISO_TIME:.0f} giây. Hãy nêu rõ nhóm chức.")
                                else:
                                    nm = {}
                                    if want_names and 0 < len(res["kept"]) <= 60:
                                        nm = ai_names([k["smiles"] for k in res["kept"]])
                                    st.session_state.iso, st.session_state.iso_nm, st.session_state.iso_und = res, nm, und
                                    log_result(pretty(res['fkey']), 'Đồng phân')
                                    if ai_used:
                                        st.session_state.n += 1
                    except Exception as e:
                        st.session_state.iso = None
                        show_top_error(top, "Có lỗi, hãy thử lại.", e)
    with PR:
        res = st.session_state.get("iso")
        if res:
            render_understood(st.session_state.get("iso_und"), res)
            if res["kept"]:
                render_iso(res, st.session_state.get("iso_nm") or {})
            else:
                st.warning(f"Không có đồng phân nào của {pretty(res['fkey'])} thỏa điều kiện (đã ẩn {res['hidden']}).")
        if not st.session_state.get("iso"):
            empty_state("isomer", ("Chưa có dữ liệu để phân tích", "No data to analyse yet"),
                        ("Nhập câu hỏi hoặc công thức ở khung bên trái rồi bấm đếm đồng phân.", "Enter a question or formula on the left and press count isomers."))


# ---------------- Dụng cụ thí nghiệm ----------------
RULES_EQ = """Bạn là giáo viên Hóa học Việt Nam hướng dẫn thực hành thí nghiệm ở trường phổ thông. Hãy nhận biết dụng cụ thí nghiệm theo tên gọi trong SGK Việt Nam, ví dụ: ống nghiệm, cốc thủy tinh, bình tam giác, bình cầu (đáy tròn, đáy bằng, có nhánh), phễu lọc, phễu chiết, đèn cồn, kẹp ống nghiệm, giá sắt, kiềng đun, lưới amiăng, ống đong, pipet, buret, bình định mức, cối và chày sứ, chén sứ, đũa thủy tinh, thìa lấy hóa chất, nhiệt kế, ống sinh hàn, bình Kíp, ống dẫn khí, nút cao su, giấy lọc, cân, bình tia, giá để ống nghiệm. Chỉ nêu những gì thấy rõ trong ảnh; nếu không chắc thì giảm độ tin cậy và nói rõ."""

EFMT = """Chỉ trả về MỘT đối tượng JSON, không markdown, không lời dẫn:
{"loai_anh":"dụng cụ riêng lẻ | bộ lắp thí nghiệm | không phải dụng cụ thí nghiệm",
"dung_cu":[{"ten":"tên theo SGK","ten_khac":"tên gọi khác hoặc tên tiếng Anh, có thể rỗng","vi_tri":"vị trí trong ảnh, ví dụ: bên trái, ở giữa","chat_lieu":"thủy tinh | sứ | kim loại | nhựa | cao su | ...","cong_dung":"1-2 câu","cach_dung":["bước hoặc lưu ý sử dụng"],"luu_y_an_toan":["điều cần chú ý để an toàn"],"do_tin_cay":số 0-1}],
"thi_nghiem":null hoặc {"ten":"thí nghiệm có thể đang lắp, ví dụ: điều chế khí oxi từ KMnO4","mo_ta":"1-2 câu","nhan_xet_lap_rap":["điểm đúng hoặc điểm có thể sai/nguy hiểm trong cách lắp, chỉ nêu khi nhìn thấy rõ"]},
"luu_y":["điều chưa chắc chắn, ví dụ ảnh mờ, bị che khuất"]}
Nếu ảnh có nhiều dụng cụ thì liệt kê từng dụng cụ nhận ra được. Chỉ đặt thi_nghiem khi ảnh là một bộ lắp ráp rõ ràng. Nếu không phải dụng cụ thí nghiệm, để dung_cu rỗng và giải thích trong luu_y."""


def analyze_equipment(img, text):
    head = RULES_EQ + "\n\n"
    if img:
        check = ("Đây là ảnh dụng cụ thí nghiệm hóa học. Hãy nhận biết. Trước khi gọi tên, soi kĩ hình dạng miệng, cổ, đáy, nhánh, "
                 "khóa, vạch chia để phân biệt các cặp dễ nhầm (cốc thủy tinh và ống đong; bình tam giác và bình cầu; pipet, buret "
                 "và ống nhỏ giọt; phễu lọc và phễu chiết; kẹp ống nghiệm và kẹp gắp). Không chắc thì do_tin_cay dưới 0.6 và nói rõ, không đoán.\n")
        return ask_ai([types.Part.from_bytes(data=to_jpeg(img, 2400), mime_type="image/jpeg"), head + check + EFMT], temperature=0)
    return ask_ai([head + "Hãy giải thích dụng cụ có tên: " + text + ".\n" + EFMT])


def render_equipment(r):
    kind = r.get("loai_anh")
    tools = r.get("dung_cu") or []
    if kind:
        st.markdown(f"**Loại ảnh:** {kind}")
    if not tools:
        st.warning("Chưa nhận ra dụng cụ thí nghiệm nào trong ảnh.")
    for t in tools:
        with st.container(border=True):
            st.markdown(f"### {t.get('ten', 'Dụng cụ')}")
            if t.get("ten_khac"):
                st.caption(f"Tên khác: {t['ten_khac']}")
            meta = [x for x in (t.get("vi_tri"), t.get("chat_lieu")) if x]
            if meta:
                st.markdown("**Vị trí / chất liệu:** " + " · ".join(meta))
            conf = t.get("do_tin_cay")
            if isinstance(conf, (int, float)):
                p = max(0.0, min(1.0, float(conf)))
                st.progress(p, text=f"Độ tin cậy: {round(p * 100)}%")
                if p < 0.6:
                    st.warning("Độ tin cậy thấp, hãy hỏi giáo viên hoặc chụp lại rõ hơn.")
            if t.get("cong_dung"):
                st.markdown("**Công dụng:** " + t["cong_dung"])
            bullets("Cách dùng", t.get("cach_dung"))
            if t.get("luu_y_an_toan"):
                st.warning("**An toàn:** " + " • ".join([t["luu_y_an_toan"]] if isinstance(t["luu_y_an_toan"], str) else t["luu_y_an_toan"]))
    tn = r.get("thi_nghiem")
    if isinstance(tn, dict) and (tn.get("ten") or tn.get("mo_ta")):
        st.divider()
        st.markdown("### Bộ thí nghiệm trong ảnh")
        if tn.get("ten"):
            st.markdown("**Có thể là:** " + tn["ten"])
        if tn.get("mo_ta"):
            st.markdown(tn["mo_ta"])
        bullets("Nhận xét về cách lắp", tn.get("nhan_xet_lap_rap"))
    if r.get("luu_y"):
        st.info("Lưu ý: " + " • ".join([r["luu_y"]] if isinstance(r["luu_y"], str) else r["luu_y"]))


def equipment_ui():
    top = st.container()  # lỗi và lý do sai hiện ở đầu tab
    _m = st.radio("Chức năng", ["Nhận biết dụng cụ", "Mô phỏng thí nghiệm"], horizontal=True, key="eq_mode")
    if _m.startswith("Mô phỏng"):
        _sim_ui(top)
        return
    PL, PR = tool_panels(("Chọn cách nhập dụng cụ hoặc bộ thí nghiệm.", "Choose how to enter a piece of equipment or a lab set-up."))
    with PL:
        src = st.radio("Nguồn", ["🖼️ Tải ảnh", "📷 Chụp ảnh", "⌨️ Gõ tên dụng cụ"], horizontal=True, key="eq_src", label_visibility="collapsed")
        img, txt = None, None
        if src.startswith("📷"):
            f = st.camera_input("Chụp dụng cụ hoặc bộ thí nghiệm", key="eq_cam")
            img = f.getvalue() if f else None
        elif src.startswith("🖼️"):
            f = st.file_uploader("Ảnh dụng cụ hoặc bộ thí nghiệm", type=["jpg", "jpeg", "png", "webp"], key="eq_up")
            img = f.getvalue() if f else None
        else:
            txt = st.text_input("Tên dụng cụ", placeholder="Ví dụ: ống sinh hàn", key="eq_txt").strip()
        if st.button("Nhận biết dụng cụ", type="primary", disabled=not (img or txt), key="eq_go"):
            if over_quota():
                show_top_error(top, "Bạn đã dùng hết số lượt của phiên này. Hãy tải lại trang để tiếp tục.")
            else:
                with st.spinner("Đang phân tích…"):
                    try:
                        st.session_state.eq = analyze_equipment(img, txt)
                        if img:
                            _stash_photo(img)
                        log_result(txt or ', '.join(str(t.get('ten', '')) for t in ((st.session_state.eq or {}).get('dung_cu') or [])[:2]) or 'Dụng cụ', 'Dụng cụ')
                        st.session_state.n += 1
                    except Exception as e:
                        st.session_state.eq = None
                        show_top_error(top, "Có lỗi khi phân tích, hãy thử lại hoặc chụp rõ hơn.", e)
    with PR:
        if st.session_state.get("eq"):
            render_equipment(st.session_state.eq)
        else:
            empty_state("equipment", ("Chưa có dữ liệu để nhận biết", "Nothing to identify yet"),
                        ("Tải ảnh, chụp ảnh hoặc gõ tên dụng cụ ở khung bên trái rồi bấm nhận biết.", "Upload or take a photo, or type a name on the left, then press identify."))


# ---------------- Chẩn đoán lỗi & chấm bài ----------------
GROUPS = [
    ("ancol", "[CX4][OX2H]"), ("phenol", "c[OX2H]"), ("ete", "[CX4][OX2][CX4]"),
    ("anđehit", "[CX3;H1,H2;!$(C[OX2,NX3])]=O"), ("xeton", "[#6][CX3](=O)[#6]"),
    ("axit cacboxylic", "[CX3](=O)[OX2H1]"), ("este", "[CX3](=O)[OX2][#6]"),
    ("amin", "[NX3;!$(NC=[O,N,S])][#6]"), ("nitro", "[N+](=O)[O-]"),
    ("anken (C=C)", "[CX3]=[CX3]"), ("ankin (C≡C)", "[CX2]#[CX2]"),
    ("vòng benzen", "c1ccccc1"), ("dẫn xuất halogen", "[#6][F,Cl,Br,I]"),
]
_GP = [(n, Chem.MolFromSmarts(p)) for n, p in GROUPS]


def groups_of(m):
    return [n for n, p in _GP if m.HasSubstructMatch(p)]


def atom_counts(m):
    c = {}
    for a in Chem.AddHs(m).GetAtoms():
        c[a.GetSymbol()] = c.get(a.GetSymbol(), 0) + 1
    return c


def diff_text(ms, mt):
    a, b = atom_counts(ms), atom_counts(mt)
    order = ["C", "H"] + sorted(k for k in set(a) | set(b) if k not in ("C", "H"))
    out = []
    for k in order:
        d = a.get(k, 0) - b.get(k, 0)
        if d > 0:
            out.append(f"thừa {d} nguyên tử {k}")
        elif d < 0:
            out.append(f"thiếu {-d} nguyên tử {k}")
    return ", ".join(out)


def parse_student(smi):
    """Trả về (mol, thông báo lỗi bằng tiếng Việt)."""
    smi = (smi or "").strip()
    if not smi:
        return None, "Chưa đọc được công thức em vẽ."
    m = Chem.MolFromSmiles(smi, sanitize=False)
    if m is None:
        return None, "Công thức bị sai cú pháp (thiếu hoặc thừa ngoặc, vòng chưa đóng hoặc ký hiệu lạ)."
    try:
        Chem.SanitizeMol(m)
    except Chem.AtomValenceException as e:
        mm = re.search(r"atom # (\d+) (\w+), (\d+)", str(e))
        if mm:
            return None, f"Nguyên tử {mm.group(2)} thứ {int(mm.group(1)) + 1} có hóa trị {mm.group(3)}, vượt quá hóa trị cho phép."
        return None, "Có nguyên tử vượt quá hóa trị cho phép."
    except Chem.KekulizeException:
        return None, "Vòng thơm vẽ sai: không sắp xếp được các nối đôi xen kẽ trong vòng."
    except Exception:
        return None, "Công thức có lỗi hóa trị."
    return m, None


def draw_student(smi, size=(320, 220)):
    """Vẽ lại đúng hình học sinh đã vẽ, kể cả khi sai hóa trị; khoanh đỏ nguyên tử sai nếu có."""
    m = Chem.MolFromSmiles((smi or "").strip(), sanitize=False)
    if m is None:
        return None
    bad = []
    try:
        Chem.SanitizeMol(m)
    except Chem.AtomValenceException as e:
        mm = re.search(r"atom # (\d+)", str(e))
        if mm:
            bad = [int(mm.group(1))]
    except Exception:
        pass
    try:
        m.UpdatePropertyCache(strict=False)
        Chem.FastFindRings(m)
        return Draw.MolToImage(m, size=size, highlightAtoms=bad, highlightColor=(1.0, 0.55, 0.55))
    except Exception:
        return None


def draw_given(given, size=(320, 220)):
    """Hình bài làm đã nộp. Đọc được SMILES thì vẽ; học sinh gõ công thức thu gọn (CH4, CH3-CH3) thì đổi sang SMILES rồi vẽ;
    vẫn không đọc được thì tạo ô trắng ghi nguyên chữ em đã nộp. Trả về (ảnh, chú thích)."""
    g = (given or "").strip()
    im = draw_student(g, size)
    if im is not None:
        return im, ""
    try:
        sm = formula_to_smiles(g)[0]
    except Exception:
        sm = None
    if sm:
        im = draw_student(sm, size)
        if im is not None:
            return im, tx("Em gõ: ", "Typed: ") + g
    from PIL import ImageDraw
    box = Image.new("RGB", size, "white")
    d = ImageDraw.Draw(box)
    f = _mm_font(26, False)
    try:
        d.multiline_text((size[0] // 2, size[1] // 2), g[:60] or "—", fill=(160, 30, 30), font=f, anchor="mm", align="center")
    except Exception:
        d.text((12, size[1] // 2 - 8), g[:40] or "—", fill=(160, 30, 30), font=f)
    return box, tx("Không vẽ lại được, đây là chữ em nộp", "Could not redraw; this is the text submitted")


def _loi_lines(ms, mt, limit=3):
    """Chẩn đoán dạng lỗi (mã 1-60) khi so hình học sinh với đáp án: (danh sách mã, các dòng nhận xét)."""
    try:
        items = lc.so_voi_dap_an(ms, mt)
    except Exception:
        items = []
    return [x["code"] for x in items], [x["msg"] for x in items[:limit]]


def grade_structure(smi, target_smi):
    mt = Chem.MolFromSmiles(target_smi)
    ms, err = parse_student(smi)
    tips = ["Nhớ hóa trị: C có 4 liên kết, N có 3, O có 2, H và halogen có 1."]
    if ms is None:
        m_el = re.search(r"Nguyên tử (\w+) thứ", err or "")
        el = m_el.group(1) if m_el else ""
        code = {"C": 1, "O": 2, "N": 3, "F": 4, "Cl": 4, "Br": 4, "I": 4}.get(el, 10)
        return {"kq": "loi", "nx": [err], "goi_y": tips, "loi": [code]}
    fs, ft = formula_of(ms), formula_of(mt)
    codes, lines = _loi_lines(ms, mt)
    if noiso(ms) == noiso(mt):
        nx = ["Chính xác. Công thức cấu tạo em vẽ đúng."]
        if lines:   # cùng cấu tạo phẳng nhưng khác điện tích hoặc lập thể
            nx = ["Cấu tạo đúng nhưng còn khác đáp án ở phần điện tích/lập thể:"] + lines
            return {"kq": "dung", "nx": nx, "goi_y": [], "loi": codes}
        return {"kq": "dung", "nx": nx, "goi_y": [], "loi": []}
    gs, gt = set(groups_of(ms)), set(groups_of(mt))
    if fs == ft:
        nx = [f"Công thức phân tử đúng ({pretty(fs)}) nhưng cấu tạo chưa đúng yêu cầu: em đã vẽ một đồng phân khác."]
        if gs != gt:
            nx.append("Nhóm chức khác với chất cần tìm. Hình em vẽ có: " + (", ".join(sorted(gs)) or "không có nhóm chức đặc trưng")
                      + ". Đề cần: " + (", ".join(sorted(gt)) or "không có nhóm chức đặc trưng") + ".")
            nx.append("Loại đồng phân em đã vẽ: đồng phân nhóm chức.")
        else:
            nx.append("Nhóm chức đúng nhưng mạch cacbon hoặc vị trí nhóm thế/liên kết bội chưa đúng.")
        return {"kq": "dong_phan", "nx": nx + lines, "goi_y": ["Đếm lại số cacbon ở mạch chính và vị trí gắn nhóm thế."], "loi": codes}
    nx = [f"Công thức phân tử của hình em vẽ là {pretty(fs)}. So với chất cần tìm, em {diff_text(ms, mt)}."]
    if gs != gt:
        nx.append("Nhóm chức chưa khớp: hình em vẽ có " + (", ".join(sorted(gs)) or "không có nhóm chức đặc trưng")
                  + "; đề cần " + (", ".join(sorted(gt)) or "không có nhóm chức đặc trưng") + ".")
    return {"kq": "sai_cong_thuc", "nx": nx + lines, "goi_y": ["Đếm lại số nguyên tử C và số H gắn vào mỗi C."], "loi": codes}


def norm_name(x):
    x = unicodedata.normalize("NFD", (x or "").lower().replace("đ", "d"))
    x = "".join(c for c in x if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9]", "", x)


BANK = [
    ("metan", "C", []), ("etan", "CC", []), ("propan", "CCC", []), ("butan", "CCCC", ["n-butan"]),
    ("2-metylpropan", "CC(C)C", ["isobutan"]), ("pentan", "CCCCC", ["n-pentan"]),
    ("2-metylbutan", "CCC(C)C", ["isopentan"]), ("2,2-đimetylpropan", "CC(C)(C)C", ["neopentan"]),
    ("eten", "C=C", ["etilen"]), ("propen", "C=CC", ["propilen"]), ("but-1-en", "C=CCC", ["1-buten"]),
    ("but-2-en", "CC=CC", ["2-buten"]), ("etin", "C#C", ["axetilen"]), ("propin", "C#CC", []),
    ("benzen", "c1ccccc1", []), ("toluen", "Cc1ccccc1", ["metylbenzen"]), ("stiren", "C=Cc1ccccc1", ["vinylbenzen"]),
    ("phenol", "Oc1ccccc1", ["hiđroxibenzen"]), ("anilin", "Nc1ccccc1", ["phenylamin"]),
    ("metanol", "CO", ["ancol metylic"]), ("etanol", "CCO", ["ancol etylic"]),
    ("propan-1-ol", "CCCO", ["ancol propylic"]), ("propan-2-ol", "CC(C)O", ["ancol isopropylic"]),
    ("butan-1-ol", "CCCCO", []), ("etylen glicol", "OCCO", ["etan-1,2-điol"]),
    ("glixerol", "OCC(O)CO", ["glixerin", "propan-1,2,3-triol"]),
    ("metanal", "C=O", ["fomanđehit", "anđehit fomic"]), ("etanal", "CC=O", ["anđehit axetic", "axetanđehit"]),
    ("propanon", "CC(C)=O", ["axeton"]), ("axit metanoic", "OC=O", ["axit fomic"]),
    ("axit etanoic", "CC(=O)O", ["axit axetic"]), ("axit propanoic", "CCC(=O)O", ["axit propionic"]),
    ("axit benzoic", "OC(=O)c1ccccc1", []), ("metyl axetat", "COC(C)=O", ["metyl etanoat"]),
    ("etyl axetat", "CCOC(C)=O", ["etyl etanoat"]), ("metylamin", "CN", ["metanamin"]), ("etylamin", "CCN", ["etanamin"]),
    ("glyxin", "NCC(=O)O", ["axit aminoaxetic"]), ("alanin", "CC(N)C(=O)O", ["axit 2-aminopropanoic"]),
    ("đimetyl ete", "COC", []), ("đietyl ete", "CCOCC", []), ("etyl clorua", "CCCl", ["cloetan"]),
    ("clorofom", "ClC(Cl)Cl", ["triclometan"]),
]

GRAPH_PROMPT = RULES + """

Đây là ảnh BÀI LÀM của học sinh và sẽ được chấm điểm. Hãy CHÉP LẠI TRUNG THỰC cấu trúc học sinh đã vẽ dưới dạng ĐỒ THỊ nguyên tử - liên kết. TUYỆT ĐỐI không sửa bài, không đoán học sinh định vẽ chất nào và không tự cân lại hóa trị. Nếu hình vẽ sai (ví dụ nguyên tử C nối với 5 nét) thì vẫn chép đúng 5 nét đó.

Quy tắc:
- Mỗi nguyên tử trong hình là một đối tượng {"id":số thứ tự bắt đầu từ 1,"el":"C" hoặc "H", "O", "N", "Cl"...,"h":số H,"x":0-1000,"y":0-1000}; x, y là vị trí tâm ký hiệu trong ảnh (x theo chiều ngang, y theo chiều dọc, chuẩn hóa 0-1000).
- Công thức khung (đường gấp khúc): mỗi đầu mút và mỗi chỗ gấp khúc là một nguyên tử C với "h":null.
- H được nối bằng NÉT RIÊNG (công thức khai triển): PHẢI tạo một đối tượng "H" riêng và một liên kết với bậc đúng bằng số nét đã vẽ (hai nét song song là bậc 2, kể cả khi nối với H). Không cộng các H này vào "h".
- H viết liền trong công thức thu gọn (CH3, OH): ghi vào "h" (CH3 thì h=3), không tạo đối tượng H. Không làm tròn theo hóa trị. Không ghi H nào thì "h":null.
- Mỗi liên kết giữa hai nguyên tử là [id1,id2,bậc], bậc 1, 2 hoặc 3 tính theo số nét song song.
- Chữ trong hình (CH3, OH, NH2...) có thể bị XOAY hoặc LỘN NGƯỢC do ảnh chụp nghiêng: hãy xoay lại trong đầu rồi đọc. Nhóm viết liền "CH3" bị xoay rất giống "OH3": nguyên tử O không thể mang 3 H, nên đó là C với h=3.
- CHỈ chép những ký tự thực sự nhìn thấy trong nhãn, TUYỆT ĐỐI không tự thêm chữ cái: nhãn chỉ gồm ba ký tự (một chữ cái + H + 3) như "OH3", "CH3" hay "H3C" là MỘT nhóm metyl duy nhất (C, h=3), không phải "OCH3" (metoxi). Chỉ ghi O rồi CH3 khi nhãn có đủ cả chữ O và chữ C.
- Bỏ qua mọi thứ không thuộc công thức: nền họa tiết, chữ trang trí, nét hoặc chữ bị cắt ở mép ảnh (ví dụ một chữ N dở dang ở góc). Chỉ chép nguyên tử thuộc cùng một công thức chính.
- Vòng benzen vẽ có vòng tròn bên trong: ghi 6 nguyên tử C và các liên kết xen kẽ bậc 1 và 2.
- Trước khi trả lời, ĐẾM từng vòng trong hình (đếm đỉnh, kể cả nguyên tử N, O trong vòng) và ghi số nguyên tử của mỗi vòng vào khóa "vong", ví dụ nicotin là [6,5]. Hình không có vòng thì "vong":[]. Đồ thị atoms/bonds phải khớp đúng các số này.
- Nếu hình có từ 2 vòng trở lên, ghi khóa "noi_vong": "don" khi các vòng chỉ NỐI với nhau bằng một nét liên kết riêng (như nicotin: vòng pyridin và vòng pyrrolidin nối bằng một nét), "ghep" khi hai vòng DÙNG CHUNG một cạnh (như naphtalen). Hình chỉ có một vòng thì để "". Đồ thị phải khớp khóa này.
- Nguyên tử mang điện tích: thêm khóa "dien_tich" (số nguyên, ví dụ 1 hoặc -1) CHỈ khi hình thật sự có dấu + hoặc − (kể cả dấu khoanh tròn) ở nguyên tử đó. Không tự thêm hay bớt điện tích để cho đúng hóa trị. Không có dấu thì bỏ khóa này.
- Khóa "trinh_bay": danh sách nhận xét về CÁCH TRÌNH BÀY, chỉ ghi điều nhìn thấy RÕ RÀNG, mỗi phần tử {"ma":số,"mo_ta":"ngắn gọn"}. Mã được dùng: 53 (đỉnh carbon ở vị trí không rõ ràng), 56 (nét liên kết không dừng đúng ở nguyên tử), 57 (các nét chồng chéo gây hiểu nhầm), 58 (nối đôi vẽ sai quy ước hình học, ví dụ hai nét không song song), 59 (ký hiệu nguyên tử đặt sai vị trí), 60 (đầu mút hay chỗ gấp khúc không rõ nên khó biết có nguyên tử C hay không). Hình trình bày bình thường thì "trinh_bay":[]. Không dùng "trinh_bay" để sửa bài.
Chỉ trả về JSON: {"atoms":[...],"bonds":[[1,2,1],...],"vong":[6,5],"noi_vong":"don","ghi_chu":"điều chưa rõ hoặc mơ hồ trong hình, có thể rỗng","trinh_bay":[]}"""


MAX_VAL = {"H": 1, "F": 1, "Cl": 1, "Br": 1, "I": 1, "O": 2, "N": 3, "C": 4, "S": 6, "P": 5}
VN_EL = {"H": "hiđro", "C": "cacbon", "O": "oxi", "N": "nitơ", "Cl": "clo", "Br": "brom", "F": "flo", "I": "iot", "S": "lưu huỳnh", "P": "photpho"}


def _graph(g):
    A = {a["id"]: dict(a, el=str(a.get("el", "C")).strip().capitalize()) for a in g.get("atoms") or []}
    B = [[b[0], b[1], int(b[2])] for b in g.get("bonds") or [] if b[0] != b[1]]
    for i, a in A.items():   # nhãn CH3 viết ngược/xoay dễ bị đọc thành "OH3": O gắn đúng 1 nét đơn mà có 3 H thì thực chất là CH3
        if a["el"] == "O" and a.get("h") == 3 and [o for x, y, o in B if i in (x, y)] == [1]:
            a["el"] = "C"
    return A, B


def _over(A, B, i):
    """(hóa trị đang vẽ, hóa trị tối đa) nếu nguyên tử i vượt hóa trị, ngược lại None."""
    a = A[i]
    h = a.get("h") if isinstance(a.get("h"), (int, float)) else 0
    v = h + sum(o for x, y, o in B if i in (x, y))
    mx = MAX_VAL.get(a["el"])
    if a["el"] == "N" and sum(A[y if x == i else x]["el"] == "O" for x, y, o in B if i in (x, y)) >= 2:
        mx = 5   # nhóm nitro viết -NO2
    return (int(v), mx) if mx and v > mx else None


ALLOW_RADICAL = False   # True: chấp nhận gốc tự do (nhóm CH2 đứng cuối nét đơn) thay vì báo thiếu hóa trị
FULL_VAL = {"C": 4, "N": 3, "O": 2}


def _under(A, B, i):
    """(hóa trị đang vẽ, hóa trị cần có) nếu nguyên tử i có nhãn H tường minh (CH2, NH, OH...) mà còn THIẾU liên kết.
    Chỉ xét khi học sinh đã ghi số H: nét vẽ thường (không ghi H) mặc định tự đủ H nên không bị báo."""
    a = A[i]
    h = a.get("h")
    mx = FULL_VAL.get(a["el"])
    if not mx or ALLOW_RADICAL or a.get("charge") or isinstance(h, bool) or not isinstance(h, (int, float)) or h <= 0:
        return None
    v = int(h) + sum(o for x, y, o in B if i in (x, y))
    return (v, mx) if v < mx else None


_STEMS = r"(?:meth|met|eth|et|prop|but|pent|hex|hept|oct|non|dec)"
_NAME_TOK = re.compile(r"(?P<mul>di|tri|tetra)?(?P<stem>" + _STEMS + r")(?P<end>yl|il|an|en|in|ol|al|on)?")
_NAME_SKIP = ("xiclo", "cyclo", "iso", "neo", "tert", "sec", "n", "a", "an", "en", "in", "yl", "il", "ol", "al", "on",
              "dien", "trien", "diol", "triol")


def name_carbons(name):
    """Số C suy từ tên hiđrocacbon/ancol/gốc đơn giản (vd. 2-metylbutil = 5). None nếu tên có phần chưa hiểu: không đoán."""
    t = unicodedata.normalize("NFD", str(name or "").lower().replace("đ", "d"))
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = re.sub(r"\b(goc|radical|free)\b", " ", t)
    t = re.sub(r"[\d,\-\[\]()\s]+", "", t)
    if not t:
        return None
    n, pos = 0, 0
    while pos < len(t):
        m = _NAME_TOK.match(t, pos)
        if m and m.end() > pos:
            n += {None: 1, "di": 2, "tri": 3, "tetra": 4}[m.group("mul")] * {
                "meth": 1, "met": 1, "eth": 2, "et": 2, "prop": 3, "but": 4, "pent": 5, "hex": 6, "hept": 7, "oct": 8, "non": 9, "dec": 10}[m.group("stem")]
            pos = m.end()
            continue
        for sk in sorted(_NAME_SKIP, key=len, reverse=True):
            if t.startswith(sk, pos):
                pos += len(sk)
                break
        else:
            return None
    return n or None


_PUBCHEM_CACHE = {}


def pubchem_iupac(smiles, timeout=4):
    """Tên IUPAC của cấu trúc theo PubChem (nguồn tham khảo độc lập với AI). Có bộ nhớ đệm; lỗi mạng/không có kết quả thì trả None."""
    if smiles in _PUBCHEM_CACHE:
        return _PUBCHEM_CACHE[smiles]
    out = None
    try:
        import urllib.parse, urllib.request
        req = urllib.request.Request("https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/smiles/property/IUPACName/JSON",
                                     data=urllib.parse.urlencode({"smiles": smiles}).encode(), method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            out = (json.load(r)["PropertyTable"]["Properties"][0].get("IUPACName") or None)
    except Exception:
        out = None
    if len(_PUBCHEM_CACHE) > 2000:
        _PUBCHEM_CACHE.clear()
    _PUBCHEM_CACHE[smiles] = out
    return out


def name_check(res, smiles):
    """Tên do AI sinh có thể sai: so số C của tên với số C của cấu trúc (RDKit). Lệch thì bỏ tên và cảnh báo."""
    try:
        mol = Chem.MolFromSmiles(smiles)
        if mol is None:
            return res
        nc = sum(1 for a in mol.GetAtoms() if a.GetSymbol() == "C")
        res = dict(res or {})
        for f in ("ten_danh_phap",):
            k = name_carbons(res.get(f))
            if k is not None and k != nc:
                old = res.get(f)
                res[f] = ""
                lu = res.get("luu_y") or []
                lu = [lu] if isinstance(lu, str) else list(lu)
                lu.append(f"Tên AI đưa ra ({old}) ứng với {k} nguyên tử C nhưng cấu trúc có {nc} C nên tên bị bỏ vì có thể sai.")
                ref = pubchem_iupac(smiles)
                if ref:
                    lu.append(f"PubChem gọi tên cấu trúc này là: {ref} (tên tham khảo tiếng Anh).")
                    res["ten_pubchem"] = ref
                res["luu_y"] = lu
                res["ten_nghi_sai"] = old
        return res
    except Exception:
        return res


def graph_errors(g):
    """Lỗi chắc chắn (khoanh đỏ): theo danh mục 60 dạng lỗi trong loi_ctct, nhóm kiểm tra thẳng trên hình vẽ."""
    A, B = _graph(g)
    lc.ALLOW_RADICAL = ALLOW_RADICAL
    loi = [x for x in lc.kiem_tra_do_thi({"atoms": list(A.values()), "bonds": B}) if x["level"] == "loi"]
    return [x["msg"] for x in loi], [i for x in loi for i in x["atoms"]], [b for x in loi for b in x["bonds"]]


def graph_warnings(g):
    """Cảnh báo mềm (không khoanh đỏ): vòng chưa khép, O–O, điện tích, nhận xét trình bày của AI, mạch đứt đoạn."""
    A, B = _graph(g)
    lc.ALLOW_RADICAL = ALLOW_RADICAL
    w = [x["msg"] for x in lc.kiem_tra_do_thi({"atoms": list(A.values()), "bonds": B}) if x["level"] == "canh_bao"]
    w += [x["msg"] for x in lc.nhan_xet_trinh_bay(g.get("trinh_bay"))]
    cut = lc.canh_bao_dut_doan(int(g.get("_roi") or 0))
    if cut:
        w.append(cut["msg"])
    return w


def fix_graph(g):
    """Sửa tối thiểu: H về liên kết đơn, hạ bậc liên kết thừa, bớt H thừa. Trả về None nếu không tự sửa được."""
    A, B = _graph(g)
    for b in B:
        if "H" in (A[b[0]]["el"], A[b[1]]["el"]):
            b[2] = 1
    for i in list(A):
        while i in A and _over(A, B, i):
            multi = [b for b in B if i in b[:2] and b[2] > 1]
            leaf = [b for b in B if i in b[:2] and A[b[1] if b[0] == i else b[0]]["el"] == "H"]
            if multi:
                max(multi, key=lambda b: bool(_over(A, B, b[1] if b[0] == i else b[0])))[2] -= 1
            elif (A[i].get("h") or 0) > 0:
                A[i]["h"] -= 1
            elif leaf:
                j = leaf[-1][1] if leaf[-1][0] == i else leaf[-1][0]
                B.remove(leaf[-1])
                del A[j]
            else:
                return None
    for i in list(A):
        un = _under(A, B, i)
        if un:
            A[i]["h"] = int(A[i]["h"]) + un[1] - un[0]
    return {"atoms": list(A.values()), "bonds": B}


def circle_errors(img, g, atoms, bonds):
    """Khoanh đỏ chỗ sai ngay trên ảnh gốc theo tọa độ AI đọc được."""
    from PIL import ImageDraw
    A, _ = _graph(g)
    im = Image.open(io.BytesIO(to_jpeg(img))).convert("RGB")
    W, H = im.size
    d = ImageDraw.Draw(im)
    r, w = max(W, H) * 0.08, max(3, max(W, H) // 150)
    n = 0
    for group in [(i,) for i in atoms] + list(bonds):
        try:
            xs = [float(A[i]["x"]) * W / 1000 for i in group]
            ys = [float(A[i]["y"]) * H / 1000 for i in group]
        except (KeyError, TypeError, ValueError):
            continue
        d.ellipse([min(xs) - r, min(ys) - r, max(xs) + r, max(ys) + r], outline=(230, 20, 20), width=w)
        n += 1
    return im if n else None


def graph_to_smiles(g):
    """Dựng phân tử từ đồ thị AI chép lại, giữ nguyên số H đã vẽ để lỗi hóa trị không bị che mất."""
    atoms, bonds = g.get("atoms") or [], g.get("bonds") or []
    if not atoms:
        return ""
    A, B = _graph(g)
    for b in list(B):
        for h_, x in ((b[0], b[1]), (b[1], b[0])):
            if b in B and h_ in A and x in A and A[h_]["el"] == "H" and A[x]["el"] != "H" and b[2] == 1 \
                    and sum(h_ in c[:2] for c in B) == 1:
                A[x]["h"] = (A[x].get("h") or 0) + 1
                B.remove(b)
                del A[h_]
    atoms, bonds = list(A.values()), B
    rw, idx = Chem.RWMol(), {}
    for a in atoms:
        el = str(a.get("el", "C")).strip()
        at = Chem.Atom(el[:1].upper() + el[1:].lower())
        try:
            at.SetFormalCharge(int(a.get("dien_tich", a.get("charge", 0)) or 0))
        except (TypeError, ValueError):
            pass
        h = a.get("h")
        if isinstance(h, (int, float)) and not isinstance(h, bool):
            at.SetNumExplicitHs(int(h))
            at.SetNoImplicit(True)
        idx[a["id"]] = rw.AddAtom(at)
    kinds = {1: Chem.BondType.SINGLE, 2: Chem.BondType.DOUBLE, 3: Chem.BondType.TRIPLE}
    for b in bonds:
        i, j, o = b[0], b[1], int(b[2])
        if i != j and rw.GetBondBetweenAtoms(idx[i], idx[j]) is None:
            rw.AddBond(idx[i], idx[j], kinds[o])
    m = rw.GetMol()
    m.UpdatePropertyCache(strict=False)
    Chem.FastFindRings(m)
    return Chem.MolToSmiles(m)


def _ring_sizes(g):
    """Kích thước các vòng nhỏ nhất của đồ thị (bỏ H), để đối chiếu với số vòng AI đã đếm."""
    try:
        A, B = _graph(g)
        rw, idx = Chem.RWMol(), {}
        for i, a in A.items():
            if a["el"] != "H":
                idx[i] = rw.AddAtom(Chem.Atom(a["el"]))
        for x, y, o in B:
            if x in idx and y in idx and rw.GetBondBetweenAtoms(idx[x], idx[y]) is None:
                rw.AddBond(idx[x], idx[y], Chem.BondType.SINGLE)
        m = rw.GetMol()
        m.UpdatePropertyCache(strict=False)
        Chem.GetSymmSSSR(m)
        return sorted(len(r) for r in m.GetRingInfo().AtomRings())
    except Exception:
        return None


def _rings_fused(g):
    """True nếu có hai vòng dùng chung nguyên tử (vòng ghép), False nếu các vòng tách rời; None nếu < 2 vòng hoặc lỗi."""
    try:
        A, B = _graph(g)
        rw, idx = Chem.RWMol(), {}
        for i, a in A.items():
            if a["el"] != "H":
                idx[i] = rw.AddAtom(Chem.Atom(a["el"]))
        for x, y, o in B:
            if x in idx and y in idx and rw.GetBondBetweenAtoms(idx[x], idx[y]) is None:
                rw.AddBond(idx[x], idx[y], Chem.BondType.SINGLE)
        m = rw.GetMol()
        m.UpdatePropertyCache(strict=False)
        Chem.GetSymmSSSR(m)
        rings = [set(r) for r in m.GetRingInfo().AtomRings()]
        if len(rings) < 2:
            return None
        return any(a & b for i, a in enumerate(rings) for b in rings[i + 1:])
    except Exception:
        return None


def _graph_suspect(g):
    """True nếu bản đọc ảnh có dấu hiệu AI đọc nhầm: vòng không khớp số AI đã đếm, hoặc có lỗi hóa trị."""
    declared = g.get("vong")
    if isinstance(declared, list) and all(isinstance(v, (int, float)) for v in declared):
        got = _ring_sizes(g)
        if got is not None and got != sorted(int(v) for v in declared):
            return True
    nv = g.get("noi_vong")
    if nv in ("don", "ghep"):
        fused = _rings_fused(g)
        if fused is not None and fused != (nv == "ghep"):
            return True
    try:
        return bool(graph_errors(g)[0])
    except Exception:
        return True


RECHECK_NOTE = ("\n\nLƯU Ý: đếm lại thật kỹ từng đỉnh của mỗi vòng và từng nét nối, không bỏ sót hay thêm nguyên tử. "
                "Vẫn chép đúng như hình, không sửa hóa trị.")


def collapse_spurious_och3(g):
    """Nhãn CH3 viết ngược hay bị đọc thành OCH3: nếu có N–O–CH3 (CH3 là đầu mút) thì bỏ O thừa, nối N–CH3.
    Trả về (đồ thị mới, True nếu đã sửa)."""
    A, B = _graph(g)
    changed = False
    for i in list(A):
        if i not in A or A[i]["el"] != "O" or (A[i].get("h") or 0) != 0:
            continue
        nb = [(x if y == i else y, o) for x, y, o in B if i in (x, y)]
        if len(nb) != 2 or any(o != 1 for _, o in nb):
            continue
        ns = [j for j, _ in nb if A[j]["el"] == "N"]
        cs = [j for j, _ in nb if A[j]["el"] == "C" and sum(1 for x, y, o in B if j in (x, y)) == 1
              and ((A[j].get("h") or 3) == 3)]
        if ns and cs:
            B = [b for b in B if i not in b[:2]] + [[ns[0], cs[0], 1]]
            del A[i]
            A[cs[0]]["h"] = 3
            changed = True
    if not changed:
        return g, False
    return dict(g, atoms=list(A.values()), bonds=B), True


def keep_main_component(g):
    """Chỉ giữ phần phân tử lớn nhất: nguyên tử/mảnh rời do chấm mực, nét thừa hoặc chữ ngoài công thức bị AI chép thêm
    sẽ thành 'phân tử' riêng (vd. C đứng một mình tự có 4 H) làm sai công thức phân tử. Trả về (đồ thị mới, số nguyên tử đã bỏ)."""
    A, B = _graph(g)
    if len(A) < 2:
        return g, 0
    par = {i: i for i in A}
    def f(i):
        while par[i] != i:
            par[i] = par[par[i]]
            i = par[i]
        return i
    for x, y, _ in B:
        if x in A and y in A:
            par[f(x)] = f(y)
    groups = {}
    for i in A:
        groups.setdefault(f(i), []).append(i)
    if len(groups) < 2:
        return g, 0
    main = max(groups.values(), key=len)
    keep = set(main)
    # nhãn viết liền (CH3, OH, NH2...) bị rời vì nét nối chưa chạm chữ: nối vào nguyên tử gần nhất còn hóa trị trống
    for comp in groups.values():
        if comp is main or len(comp) != 1:
            continue
        j = comp[0]
        hj = A[j].get("h")
        if not isinstance(hj, (int, float)) or isinstance(hj, bool) or not 1 <= hj <= 3 or A[j]["el"] in ("H",):
            continue
        try:
            xj, yj = float(A[j]["x"]), float(A[j]["y"])
        except (KeyError, TypeError, ValueError):
            continue
        best = None
        for i in main:
            a = A[i]
            mx = MAX_VAL.get(a["el"])
            if not mx or a["el"] == "H":
                continue
            h = a.get("h") if isinstance(a.get("h"), (int, float)) and not isinstance(a.get("h"), bool) else 0
            used = h + sum(o for x, y, o in B if i in (x, y))
            if used >= mx:
                continue
            try:
                d = (float(a["x"]) - xj) ** 2 + (float(a["y"]) - yj) ** 2
            except (KeyError, TypeError, ValueError):
                continue
            if best is None or d < best[0]:
                best = (d, i)
        if best:
            B.append([best[1], j, 1])
            keep.add(j)
    return dict(g, atoms=[a for i, a in A.items() if i in keep],
                bonds=[b for b in B if b[0] in keep and b[1] in keep]), len(A) - len(keep)


def transcribe_student(img, full=False):
    jpg = types.Part.from_bytes(data=to_jpeg(img), mime_type="image/jpeg")
    reads = []
    r = ask_ai([jpg, GRAPH_PROMPT], temperature=0, lang_note=False)
    try:
        reads.append((graph_to_smiles(r), r))
    except Exception:
        raise ValueError("Không dựng được cấu trúc từ ảnh, hãy chụp rõ hơn.")
    if _graph_suspect(r):
        # AI hay đọc nhầm hình phức tạp: đọc thêm hai lần độc lập rồi lấy kết quả xuất hiện nhiều nhất.
        # Hình thật sự vẽ sai sẽ bị đọc ra sai giống nhau ở cả ba lần nên vẫn được báo lỗi.
        for t in (0.3, 0.6):
            try:
                r2 = ask_ai([jpg, GRAPH_PROMPT + RECHECK_NOTE], temperature=t, lang_note=False, cache=False)
                reads.append((graph_to_smiles(r2), r2))
            except Exception:
                continue
        count = {}
        for smi_, g_ in reads:
            count[smi_] = count.get(smi_, 0) + 1
        ok_first = {smi_: not _graph_suspect(g_) for smi_, g_ in reads}
        best = max(reads, key=lambda t: (count[t[0]], ok_first[t[0]]))
        r = best[1]
    r, _drop = keep_main_component(r)
    r = dict(r, _roi=_drop)
    if _drop:
        r = dict(r, ghi_chu=((r.get("ghi_chu") or "") + f" Đã bỏ {_drop} nguyên tử rời không nối với công thức chính (chấm mực/nét thừa trong ảnh).").strip())
    r, _fixed = collapse_spurious_och3(r)
    if _fixed:
        r = dict(r, ghi_chu=((r.get("ghi_chu") or "") + " Đã bỏ nguyên tử O thừa trước CH3 (nhãn CH3 viết ngược thường bị đọc thành OCH3). Nếu em thật sự vẽ nhóm metoxi thì hãy ghi rõ OCH3.").strip())
    smi = graph_to_smiles(r)
    return (smi, r.get("ghi_chu", ""), r) if full else (smi, r.get("ghi_chu", ""))


def ring_bond_warnings(g):
    """Vòng 6 cạnh đứng riêng (không ghép vòng) chỉ có 2 nối đôi trong vòng: pyridin/benzen vẽ đủ phải có 3, nên có thể AI đọc thiếu một nối đôi."""
    out = []
    try:
        A, B = _graph(g)
        rw, idx = Chem.RWMol(), {}
        for i, a in A.items():
            if a["el"] != "H":
                idx[i] = rw.AddAtom(Chem.Atom(a["el"]))
        kinds = {1: Chem.BondType.SINGLE, 2: Chem.BondType.DOUBLE, 3: Chem.BondType.TRIPLE}
        for x, y, o in B:
            if x in idx and y in idx and rw.GetBondBetweenAtoms(idx[x], idx[y]) is None:
                rw.AddBond(idx[x], idx[y], kinds.get(o, Chem.BondType.SINGLE))
        m = rw.GetMol()
        m.UpdatePropertyCache(strict=False)
        Chem.GetSymmSSSR(m)
        rings = [set(r) for r in m.GetRingInfo().AtomRings()]
        for r in rings:
            if len(r) != 6 or any(r & o for o in rings if o is not r):
                continue
            els = {m.GetAtomWithIdx(i).GetSymbol() for i in r}
            if not els <= {"C", "N"}:
                continue
            dbl = sum(1 for b in m.GetBonds() if b.GetBeginAtomIdx() in r and b.GetEndAtomIdx() in r and b.GetBondType() == Chem.BondType.DOUBLE)
            if dbl == 2:
                out.append("pyridin" if "N" in els else "benzen")
    except Exception:
        return []
    return sorted(set(out))


def analyze_image_strict(img):
    """Đọc ảnh trung thực (đồ thị nguyên tử) rồi mới gọi tên và tính chất nếu công thức hợp lệ."""
    smi, note, g = transcribe_student(img, full=True)
    res = {"smiles": smi}
    if smi and parse_student(smi)[0] is not None:
        res = analyze_smiles(smi)
        res["smiles"] = smi
        res.pop("do_tin_cay", None)
    try:   # N-OCH3 gắn vào N trong vòng rất hiếm: thường là nhãn CH3 viết ngược/xoay bị đọc nhầm thành OCH3
        _m = Chem.MolFromSmiles(smi) if smi else None
        if _m is not None and _m.HasSubstructMatch(Chem.MolFromSmarts("[NX3;R]-[OX2]-[CH3]")):
            note = (note + " " if note else "") + "⚠️ Hình được đọc là N–O–CH3 (N-metoxi). Nếu em chỉ viết CH3 nối vào N thì AI đã đọc nhầm nhãn: hãy viết CH3 xuôi, rõ chữ rồi chụp lại, hoặc nhập SMILES thủ công."
    except Exception:
        pass
    if note:
        old = res.get("luu_y") or []
        res["luu_y"] = ([old] if isinstance(old, str) else list(old)) + [note]
    _rw = ring_bond_warnings(g)
    if _rw:
        res["canh_bao_vong"] = _rw
    try:   # so hình vẽ với ngân hàng chất: giống một chất nhưng cấu trúc đọc ra khác thì gợi ý (không tự sửa)
        _cand = bank_identify(img) if smi else None
        if _cand and _flat_key(_cand[1]) != _flat_key(smi):
            res["goi_y_bank"] = {"name": _cand[0], "smiles": _cand[1], "why": "anh"}
    except Exception:
        pass
    try:
        _cb = graph_warnings(g)
        if _cb:
            res["canh_bao_ctct"] = _cb
    except Exception:
        pass
    msgs, atoms, bonds = graph_errors(g)
    if smi and msgs:
        res["sai"] = {"msgs": msgs, "anh": circle_errors(img, g, atoms, bonds)}
        fixed = fix_graph(g)
        fsmi = graph_to_smiles(fixed) if fixed else ""
        if fsmi and parse_student(fsmi)[0] is not None:
            res["sai"]["fix"] = fsmi
            try:
                res["sai"]["goi_y"] = analyze_smiles(fsmi)
                res["sai"]["goi_y"]["smiles"] = fsmi
            except Exception:
                pass   # AI bận: vẫn hiện hình đã sửa
    return res


RANDOM_Q = "🎲 Ngẫu nhiên"
BANK_BY_NAME = {b[0]: b for b in BANK}
BANK_TABLE, BANK_HEAD = "custom_bank", ["name", "smiles", "aliases", "ts"]


def bank_custom():
    """Chất do giáo viên thêm (lưu ở bảng custom_bank). Dòng SMILES hỏng bị bỏ qua."""
    try:
        rows = hs.tbl_read(BANK_TABLE, BANK_HEAD)
    except OSError:
        return []
    out = []
    for r in rows:
        r = list(r) + [""] * 4
        nm, smi = r[0].strip(), r[1].strip()
        if nm and smi and Chem.MolFromSmiles(smi) is not None:
            out.append((nm, smi, [x.strip() for x in r[2].split(";") if x.strip()]))
    return out


def bank_all():
    """Ngân hàng chất đầy đủ: danh sách có sẵn cộng chất giáo viên thêm."""
    base = {b[0] for b in BANK}
    return list(BANK) + [b for b in bank_custom() if b[0] not in base]


def bank_by_name():
    return {b[0]: b for b in bank_all()}


def _plain(t):
    """Chữ thường, bỏ dấu, để so tên không phân biệt dấu/hoa thường."""
    t = unicodedata.normalize("NFD", str(t or "").replace("đ", "d").replace("Đ", "D"))
    return re.sub(r"\s+", " ", "".join(c for c in t if unicodedata.category(c) != "Mn")).strip().lower()


def _flat_key(smi):
    """Khóa so sánh cấu trúc: bỏ lập thể để chất viết khác kiểu SMILES vẫn khớp."""
    m = Chem.MolFromSmiles(smi) if smi else None
    return Chem.MolToSmiles(m, isomericSmiles=False) if m is not None else None


def _name_like(a, b):
    """Hai tên giống nhau sau khi bỏ dấu/hoa thường; chịu lệch đuôi nhỏ (nicotin ~ nicotine)."""
    if not a or not b:
        return False
    if a == b:
        return True
    return len(a) >= 5 and len(b) >= 5 and abs(len(a) - len(b)) <= 3 and (a.startswith(b) or b.startswith(a))


def bank_identify(img):
    """Cho AI so HÌNH VẼ với danh sách ngân hàng chất (không dựa vào cấu trúc đã đọc). Trả về (tên, smiles) hoặc None."""
    try:
        bank = bank_all()
        if not bank:
            return None
        names = [nm + (" (" + "; ".join(al) + ")" if al else "") for nm, smi, al in bank]
        prompt = ("Ảnh là công thức cấu tạo vẽ tay. Dưới đây là danh sách chất. Nếu hình vẽ GIỐNG MỘT chất trong danh sách "
                  "(cùng bộ khung, cùng số vòng và kích thước vòng, cùng nhóm thế; bỏ qua nét vẽ lệch, ảnh xoay hay chữ viết ngược) "
                  "thì trả đúng tên chất đó như trong danh sách. Nếu không giống chất nào thì để rỗng, không đoán.\n"
                  "Danh sách: " + " | ".join(names) + '\nChỉ trả JSON: {"ten":""}')
        r = ask_ai([types.Part.from_bytes(data=to_jpeg(img), mime_type="image/jpeg"), prompt], temperature=0, lang_note=False)
        want = _plain((r or {}).get("ten"))
        if not want:
            return None
        for nm, smi, al in bank:
            if any(_name_like(want, n_) for n_ in ({_plain(nm)} | {_plain(a) for a in al})):
                return nm, smi
    except Exception:
        return None
    return None


def bank_enrich(res, smiles):
    """Dùng ngân hàng chất (có sẵn + giáo viên thêm) cho phân tích cấu trúc, ảnh hay SMILES.
    - Khớp cấu trúc: dùng đúng tên trong ngân hàng thay vì tên AI đoán.
    - Tên AI đưa ra trùng tên một chất trong ngân hàng nhưng cấu trúc khác: bỏ tên đó, cảnh báo, gợi ý chất ấy.
    - Không khớp tên: gợi ý chất giống nhất nếu độ giống cao. Không tự sửa kết quả (kết quả này còn dùng để chấm bài)."""
    try:
        st.session_state.pop("_bank_err", None)
    except Exception:
        pass
    try:
        res = dict(res or {})
        key = _flat_key(smiles)
        if key is None:
            return res
        bank = bank_all()
        for nm, smi, al in bank:
            if _flat_key(smi) == key:
                res["ten_danh_phap"] = nm
                if al:
                    res["ten_thuong_goi"] = "; ".join(al)
                res.pop("goi_y_bank", None)
                return res
        # chưa khớp cấu trúc nào: kiểm tra tên AI đặt
        said = set()
        for f in ("ten_danh_phap", "ten_thuong_goi"):
            for part in re.split(r"[()\[\];,/]", str(res.get(f) or "")):
                if _plain(part):
                    said.add(_plain(part))
        words = set()
        for t in said:
            words.add(t)
            words.update(t.split())
        for nm, smi, al in bank:
            if any(_name_like(w, n_) for w in words for n_ in ({_plain(nm)} | {_plain(a) for a in al})) and Chem.MolFromSmiles(smi) is not None:
                res["ten_danh_phap"] = ""
                res["ten_thuong_goi"] = ""
                res["goi_y_bank"] = {"name": nm, "smiles": smi, "why": "ten"}
                return res
        # gợi ý theo độ giống (Tanimoto)
        from rdkit import DataStructs
        from rdkit.Chem import AllChem
        mol = Chem.MolFromSmiles(smiles)
        fp = AllChem.GetMorganFingerprintAsBitVect(mol, 2, 2048)
        best, bs = None, 0.0
        for nm, smi, al in bank:
            m2 = Chem.MolFromSmiles(smi)
            if m2 is None:
                continue
            sc = DataStructs.TanimotoSimilarity(fp, AllChem.GetMorganFingerprintAsBitVect(m2, 2, 2048))
            if sc > bs:
                best, bs = (nm, smi), sc
        if best and bs >= 0.45:
            res["goi_y_bank"] = {"name": best[0], "smiles": best[1], "why": "giong", "sim": round(bs, 2)}
    except Exception as e:
        try:
            st.session_state["_bank_err"] = repr(e)[:200]
        except Exception:
            pass
    return res


def _regrade_one(r, bn):
    """Bài vẽ cũ lưu nguyên chữ em gõ (vd. 'CH4') và bị chấm 'có lỗi' vì chưa đổi sang SMILES. Chấm lại: đúng thì đổi kết quả thành 'dung'."""
    if r.get("kind") != "draw" or r.get("result") == "dung":
        return r
    g = (r.get("given") or "").strip()
    nm = str(r.get("q", "")).partition(":")[2]
    if not g or nm not in bn or parse_student(g)[0] is not None:
        return r                                      # đã là SMILES đọc được: kết quả đã lưu là đúng, không chấm lại
    try:
        sm = formula_to_smiles(g)[0]
        if sm and grade_structure(sm, bn[nm][1])["kq"] == "dung":
            return dict(r, result="dung")
    except Exception:
        pass
    return r


if not hasattr(cr, "_orig_submissions"):              # chỉ bọc một lần dù Streamlit chạy lại tệp
    cr._orig_submissions = cr.submissions


def _submissions_regraded(*a, **k):
    out = cr._orig_submissions(*a, **k)
    if not any(r.get("kind") == "draw" and r.get("result") != "dung" for r in out):
        return out
    bn = bank_by_name()
    return [_regrade_one(r, bn) for r in out]


cr.submissions = _submissions_regraded
MAX_TRIES = 3          # số lần nộp tối đa cho một câu, hết lượt thì hiện đáp án
PRACTICE_KINDS = {"draw": "✍️ Vẽ công thức cấu tạo", "name": "🏷️ Gọi tên chất"}


def topic_of(m):
    """Nhóm chất của một phân tử, dùng cho thống kê chỗ hay sai."""
    g = groups_of(m)
    if g:
        return g[0]
    if any(a.GetIsAromatic() for a in m.GetAtoms()):
        return "hiđrocacbon thơm"
    bt = {b.GetBondType() for b in m.GetBonds()}
    return "ankin" if Chem.BondType.TRIPLE in bt else "anken" if Chem.BondType.DOUBLE in bt else "ankan"


def hint_steps(m):
    """Ba gợi ý tăng dần, đều do RDKit tính từ đáp án, không nói thẳng cấu tạo."""
    g = groups_of(m)
    n_c = sum(1 for a in m.GetAtoms() if a.GetSymbol() == "C")
    rings = m.GetRingInfo().NumRings()
    dbl = sum(1 for b in m.GetBonds() if b.GetBondType() == Chem.BondType.DOUBLE and not b.GetIsAromatic())
    trp = sum(1 for b in m.GetBonds() if b.GetBondType() == Chem.BondType.TRIPLE)
    parts = []
    if rings:
        parts.append(f"{rings} vòng")
    if dbl:
        parts.append(f"{dbl} liên kết đôi (không kể vòng benzen)")
    if trp:
        parts.append(f"{trp} liên kết ba")
    branched = any(a.GetSymbol() == "C" and a.GetDegree() >= 3 and not a.IsInRing() for a in m.GetAtoms())
    if not rings:
        parts.append("mạch có nhánh" if branched else "mạch thẳng")
    return [tx("Chất thuộc loại: ", "This compound is a: ") + (", ".join(g) if g else topic_of(m)) + ".",
            tx(f"Công thức phân tử là {pretty(formula_of(m))} (có {n_c} nguyên tử C).", f"The molecular formula is {pretty(formula_of(m))} ({n_c} carbon atoms)."),
            tx("Cấu tạo có: ", "The structure has: ") + ", ".join(parts) + "."]


def new_qstate(spec, aid=None, prior=None):
    p = prior or {}
    return {"spec": spec, "aid": aid, "uid": random.randrange(10 ** 6), "tries": p.get("tries", 0), "hints": p.get("hints", 0),
            "ok": p.get("ok", False), "res": None}


def _bump_hint(q):
    q["hints"] = min(3, q["hints"] + 1)


def _retry(q):
    q["res"] = None


def _go_next_asg(aid, idx, total):
    st.session_state[f"asg_sel_{aid}"] = min(idx + 1, total - 1)


def record_submission(q, ten, given, res, mt):
    """Ghi bài nộp lên bảng chung nếu học sinh đã đăng nhập (khách thì chỉ lưu trong phiên)."""
    if not cr.is_student(cur_auth()):
        return
    try:
        cr.add_submission(cur_auth(), q["aid"], q["spec"], topic_of(mt), given, res["kq"], q["tries"], q["hints"],
                          _now().strftime("%Y-%m-%d %H:%M:%S"))
        st.session_state.pop("_sub_err", None)
        st.session_state.pop("_prof", None)
    except OSError:
        st.session_state["_sub_err"] = hs.last_error


def render_question(q, allow_hints=True, next_cb=None, next_args=()):
    """Một câu hỏi: gợi ý từng bước, nộp bài, chấm bằng RDKit, thử lại, hiện đáp án khi xong."""
    spec = q["spec"]
    ten, smi, alias = bank_by_name()[spec["n"]]
    mt = Chem.MolFromSmiles(smi)
    is_draw = spec["k"] == "draw"
    uid = q["uid"]
    top = st.container()
    finished = q["ok"] or q["tries"] >= MAX_TRIES
    res = q["res"]

    if res:
        head = {"dung": "Đúng rồi!", "dong_phan": "CHƯA ĐÚNG: đã vẽ một đồng phân khác", "sai_cong_thuc": "CHƯA ĐÚNG: sai công thức phân tử",
                "loi": "CHƯA ĐÚNG: công thức có lỗi", "sai": "CHƯA ĐÚNG"}[res["kq"]]
        with top:
            if res["kq"] == "dung":
                st.success("**" + tx(head, "Correct!") + "**")
                for t in res["nx"]:
                    st.markdown("- " + t)
            else:
                st.markdown(errbanner(head, *res["nx"]), unsafe_allow_html=True)
            for t in res["goi_y"]:
                st.markdown("- 💡 " + t)
            if res.get("note"):
                st.caption("Ghi chú khi đọc ảnh: " + res["note"])
            if is_draw and res.get("given"):
                im = draw_student(res["given"])
                if im is not None:
                    st.markdown("**Hình em vẽ (máy đọc lại đúng như hình, giữ nguyên lỗi" + (", nguyên tử sai khoanh đỏ" if res["kq"] == "loi" else "") + "):**")
                    st.image(im)

    with st.container(border=True):
        if is_draw:
            st.markdown(f"#### {tx('Viết công thức cấu tạo của', 'Draw the structural formula of')}: **{ten}**")
        else:
            st.markdown("#### " + tx("Gọi tên chất sau", "Name this compound"))
            st.image(Draw.MolToImage(mt, size=(360, 240)))
        if allow_hints and not finished:
            steps = hint_steps(mt)
            for i, t in enumerate(steps[:q["hints"]], 1):
                st.markdown(f"💡 **{tx('Gợi ý', 'Hint')} {i}:** {t}")
            if q["hints"] < len(steps):
                st.button(tx(f"💡 Gợi ý tiếp ({q['hints']}/{len(steps)})", f"💡 Next hint ({q['hints']}/{len(steps)})"),
                          key=f"pr_hint_{uid}_{q['hints']}", on_click=_bump_hint, args=(q,))
        go, img, ans = False, None, ""
        if not finished and q["res"] is None:
            sfx = f"{uid}_{q['tries']}"
            if is_draw:
                how = st.radio("Nộp bài bằng", ["🖼️ Ảnh bài làm", "📷 Chụp ảnh", "⌨️ Nhập công thức"], horizontal=True, key=f"pr_how_{uid}")
                if how.startswith("🖼️"):
                    f = st.file_uploader("Ảnh bài làm", type=["jpg", "jpeg", "png", "webp"], key=f"pr_up_{sfx}")
                    img = f.getvalue() if f else None
                elif how.startswith("📷"):
                    f = st.camera_input("Chụp bài làm", key=f"pr_cam_{sfx}")
                    img = f.getvalue() if f else None
                else:
                    ans = st.text_input("Công thức bài làm", placeholder="Ví dụ: CH3CH2OH", key=f"pr_smi_{sfx}").strip()
            else:
                ans = st.text_input("Tên chất (theo SGK)", key=f"pr_ans_{sfx}").strip()
            go = st.button("Nộp bài", type="primary", disabled=not (img or ans), key=f"pr_go_{sfx}")
            st.caption(tx(f"Lần nộp thứ {q['tries'] + 1}/{MAX_TRIES}. Hết {MAX_TRIES} lần máy mới hiện đáp án.",
                          f"Attempt {q['tries'] + 1}/{MAX_TRIES}. The answer is shown after {MAX_TRIES} attempts."))

    if go:
        if img and over_quota():
            show_top_error(top, "Bạn đã dùng hết số lượt của phiên này. Hãy tải lại trang để tiếp tục.")
        else:
            graded = False
            try:
                note, given = "", ans
                if is_draw and not img:
                    given = formula_to_smiles(ans)[0] or ans      # học sinh gõ công thức thu gọn; không đọc được thì chấm như cú pháp sai
                if is_draw:
                    if img:
                        with st.spinner("Đang đọc bài làm…"):
                            given, note = transcribe_student(img)
                        st.session_state.n += 1
                    r = grade_structure(given, smi)
                else:
                    ok = norm_name(ans) in {norm_name(x) for x in [ten] + alias}
                    r = {"kq": "dung" if ok else "sai",
                         "nx": ["Chính xác." if ok else "Chưa đúng. Hãy xác định mạch chính, nhóm chức và vị trí nhóm thế rồi gọi tên lại."],
                         "goi_y": []}
                r.update({"given": given, "note": note})
                q["tries"] += 1
                q["res"] = r
                q["ok"] = q["ok"] or r["kq"] == "dung"
                add_history(ten, "Luyện tập")
                record_submission(q, ten, given, r, mt)
                st.session_state.setdefault("ph", []).append({
                    "Thời gian": _now().strftime("%H:%M:%S"), "Học sinh": student_name(), "Dạng bài": "vẽ CTCT" if is_draw else "gọi tên",
                    "Đề": ten, "Bài làm": given, "Kết quả": r["kq"]})
                graded = True
            except Exception as e:
                show_top_error(top, "Có lỗi khi chấm bài, hãy thử lại.", e)
            if graded:
                st.rerun()

    if q["res"] is not None or finished:
        if q["ok"] or q["tries"] >= MAX_TRIES:
            if q["tries"] and not q["ok"]:
                st.warning(tx(f"Đã hết {MAX_TRIES} lần thử, đây là đáp án để em đối chiếu.", f"All {MAX_TRIES} attempts used; here is the answer to compare."))
            with st.expander(tx("Xem đáp án", "Show the answer"), expanded=not q["ok"]):
                st.image(Draw.MolToImage(mt, size=(300, 200)))
                st.markdown(f"**{ten}** · {pretty(formula_of(mt))} · `{smi}`")
                gl = groups_of(mt)
                if gl:
                    st.markdown("Nhóm chức/đặc điểm: " + ", ".join(gl))
            if next_cb:
                st.button(tx("➡️ Câu tiếp theo", "➡️ Next question"), on_click=next_cb, args=next_args, key=f"pr_next_{uid}")
        else:
            st.caption(tx(f"Còn {MAX_TRIES - q['tries']} lần thử. Dùng gợi ý rồi thử lại nhé.", f"{MAX_TRIES - q['tries']} attempts left. Use a hint and try again."))
            st.button(tx("↻ Thử lại", "↻ Try again"), on_click=_retry, args=(q,), key=f"pr_retry_{uid}_{q['tries']}")
    if st.session_state.get("_sub_err"):
        st.caption("⚠️ " + tx("Chưa ghi được bài nộp lên bảng chung: ", "Could not save the submission: ") + st.session_state["_sub_err"])


def _q_label(i, qd, st_):
    mark = "✅" if st_ and st_["ok"] else "❌" if st_ and st_["tries"] >= MAX_TRIES else "▶️" if st_ else "⬜"
    return f'{mark} {i + 1}. {tx("Vẽ", "Draw") if qd["k"] == "draw" else tx("Gọi tên", "Name")}: {qd["n"] if qd["k"] == "draw" else "(hình)"}'


def _fmt_size(n):
    return f"{n / 1000:.0f} KB" if n < 1_000_000 else f"{n / 1_000_000:.1f} MB"


def _docx_text(data):
    """Lấy chữ từ .docx (không cần thư viện ngoài) để xem nhanh yêu cầu."""
    import zipfile
    from io import BytesIO
    try:
        xml = zipfile.ZipFile(BytesIO(data)).read("word/document.xml").decode("utf-8", "ignore")
    except Exception:
        return ""
    xml = re.sub(r"<wp:(posOffset|align|pctPosHOffset|pctPosVOffset|pctWidth|pctHeight)>[^<]*</wp:\1>", "", xml)   # toạ độ hình vẽ, không phải chữ
    xml = re.sub(r"</w:p>", "\n", xml)
    xml = re.sub(r"<w:tab/>", "\t", xml)
    return html.unescape(re.sub(r"<[^>]+>", "", xml)).strip()


_FMT_RULES = """.opts{display:grid;gap:.1em 1.4em;margin:.25em 0 .6em 1.4em}
.opts>div{min-width:0;overflow-wrap:anywhere}.opts.c4{grid-template-columns:repeat(4,1fr)}
.opts.c2{grid-template-columns:repeat(2,1fr)}.opts.c1{grid-template-columns:1fr}
.opts img{max-width:100%;height:auto}
.fig{text-align:center;margin:.6em 0}.fig img{max-width:min(100%,440px);height:auto}
.sec{text-align:center;font-weight:700;margin:1em 0 .5em}
.exam,.exam p,.exam div,.exam td,.exam th{font-family:'Times New Roman',Times,serif!important;font-size:1.05rem!important;line-height:1.55!important}
.exam p{margin:.3em 0!important}
.exam{overflow-wrap:anywhere}
@media(max-width:560px){.opts.c4{grid-template-columns:repeat(2,1fr)}.opts.c2{grid-template-columns:1fr}}"""


_DOC_CSS = """<style>
body{margin:0;background:#fff;color:#111;font-family:'Times New Roman',Times,serif;font-size:16px;line-height:1.55}
.doc{max-width:820px;margin:0 auto;padding:24px 32px}
p{margin:.35em 0}table{border-collapse:collapse;margin:.6em 0;max-width:100%}
td,th{border:1px solid #444;padding:4px 8px;vertical-align:top}img{max-width:100%;height:auto;vertical-align:middle}
sub,sup{line-height:0}h1,h2,h3{margin:.6em 0 .3em}
"""
_DOC_CSS = _DOC_CSS + _FMT_RULES + "</style>"


_EMF_MARK = "emf-placeholder"


def _docx_body(data):
    """Word -> HTML thân bài (giữ đậm/nghiêng, chỉ số trên/dưới, bảng, hình PNG/JPG). Hình EMF/WMF trình duyệt không vẽ được nên thay bằng chú thích."""
    try:
        import mammoth
        from io import BytesIO
        import base64 as _b64
    except ImportError:
        return ""

    def img(image):
        ct = image.content_type or ""
        if ct in ("image/x-emf", "image/x-wmf", "image/emf", "image/wmf"):
            return {"src": _EMF_MARK}
        with image.open() as f:
            return {"src": f"data:{ct};base64," + _b64.b64encode(f.read()).decode("ascii")}

    try:
        body = mammoth.convert_to_html(BytesIO(data), convert_image=mammoth.images.img_element(img)).value
    except Exception:
        return ""
    body = re.sub(r"(?is)<script.*?</script>", "", body)
    body = re.sub(r"(?i)<a\b[^>]*>", "<a>", body)          # bỏ liên kết trong tệp (tránh javascript:)
    body = re.sub(r'(?i)<img[^>]*src="%s"[^>]*>' % _EMF_MARK, "<em>[Hình: tải file Word để xem]</em>", body)
    return body


def _docx_html(data):
    body = _docx_body(data)
    if not body:
        return ""
    blocks = _html_blocks(body)
    if blocks:
        try:
            body = "\n".join(tidy_exam(blocks))
        except Exception:
            pass
    return _DOC_CSS + '<div class="doc">' + body + "</div>"


def _html_blocks(body):
    """Cắt HTML thân bài thành các khối cấp cao nhất (đoạn, bảng, danh sách) để chèn ô trả lời giữa đề."""
    out, depth, start = [], 0, 0
    block = {"p", "table", "ol", "ul", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote"}
    for m in re.finditer(r"<(/?)([a-zA-Z0-9]+)[^>]*?(/?)>", body):
        tag = m.group(2).lower()
        if tag not in block or m.group(3):
            continue
        if not m.group(1):
            if depth == 0:
                start = m.start()
            depth += 1
        else:
            depth -= 1
            if depth == 0:
                out.append(body[start:m.end()])
    return out


def _plain(h):
    return html.unescape(re.sub(r"<[^>]+>", "", h)).strip()


_LEFT = "__LEFTOVER__"


def _split_br(blocks):
    """Đoạn có xuống dòng mềm (<br>) chứa nhiều câu/ý: tách ra để gắn ô trả lời đúng chỗ."""
    out = []
    for b in blocks:
        if b.startswith("<p") and re.search(r"<br\s*/?>", b):
            inner = re.sub(r"^<p[^>]*>|</p>$", "", b)
            segs = [x for x in re.split(r"<br\s*/?>", inner) if _plain(x)]
            if any(re.match(r"(?:Câu\s+\d+|[a-hA-H]\s*[\).]|PHẦN\s+|(?:I{1,3}|IV)\s*\.\s*(?:Câu\s+trắc|Tự\s*luận))", _plain(x), re.I) for x in segs):
                out += [f"<p>{x}</p>" for x in segs]
                continue
        out.append(b)
    return out



_FMT_TAGS = ("strong", "em", "u", "sub", "sup", "b", "i")
_OPT_MARK = re.compile(r"(?:<(?:strong|em|u|b|i)>\s*)*([A-Za-z])\s*[.)]\s*(?:</(?:strong|em|u|b|i)>\s*)*(?=\S)")


def _balance(h):
    """Sau khi cắt đoạn, cân lại các thẻ định dạng (đậm, nghiêng, chỉ số) để HTML không bị lệch."""
    for t in _FMT_TAGS:
        o = len(re.findall(rf"<{t}>", h))
        c = len(re.findall(rf"</{t}>", h))
        if c > o:
            h = f"<{t}>" * (c - o) + h
        elif o > c:
            h += f"</{t}>" * (o - c)
    return h


def _split_marks(inner, letters, need):
    """Cắt đoạn 'A. … B. … C. … D. …' (hoặc a) … b) …) dính một dòng thành từng ý theo đúng thứ tự chữ cái. None nếu không phải."""
    inner = inner.strip()
    found = []
    for m in _OPT_MARK.finditer(inner):
        ch = m.group(1)
        if ch not in letters:
            continue
        if not found:
            if m.start() != 0:
                return None
        else:
            nxt = letters.index(found[-1][0]) + 1
            if nxt >= len(letters) or ch != letters[nxt] or not (inner[m.start() - 1].isspace() or inner[m.start() - 1] in ">.;,)"):
                continue
        found.append((ch, m.start()))
    if len(found) < need:
        return None
    pos = [p for _, p in found] + [len(inner)]
    return [_balance(inner[pos[i]:pos[i + 1]].strip()) for i in range(len(found))], found[0][0]


def _img_size(raw):
    """Kích thước ảnh (rộng, cao); đọc bằng PIL, không có PIL thì tự đọc phần đầu tệp PNG/JPEG/GIF."""
    try:
        from io import BytesIO
        from PIL import Image
        return Image.open(BytesIO(raw)).size
    except Exception:
        pass
    import struct
    try:
        if raw[:8] == b"\x89PNG\r\n\x1a\n":
            return struct.unpack(">II", raw[16:24])
        if raw[:6] in (b"GIF87a", b"GIF89a"):
            return struct.unpack("<HH", raw[6:10])
        if raw[:2] == b"\xff\xd8":
            i = 2
            while i < len(raw) - 9:
                if raw[i] != 0xFF:
                    i += 1
                    continue
                mk = raw[i + 1]
                if 0xC0 <= mk <= 0xCF and mk not in (0xC4, 0xC8, 0xCC):
                    h, w = struct.unpack(">HH", raw[i + 5:i + 9])
                    return w, h
                i += 2 + struct.unpack(">H", raw[i + 2:i + 4])[0]
    except Exception:
        pass
    return None


def _big_img(tag):
    """Hình minh họa (sơ đồ, dụng cụ…) thì tách ra giữa dòng; hình nhỏ (công thức chèn trong câu) thì để nguyên.
    Không đọc được kích thước thì coi là hình minh họa (công thức hiếm khi không đọc được)."""
    m = re.search(r'src="data:[^;]+;base64,([^"]+)"', tag)
    if not m:
        return False
    try:
        import base64 as _b64
        sz = _img_size(_b64.b64decode(m.group(1)))
    except Exception:
        sz = None
    if not sz:
        return True
    w, h = sz
    return (w >= 200 and h >= 80) or (w >= 90 and h >= 90)


def _split_fig(b):
    if not b.startswith("<p") or "<img" not in b:
        return [b]
    inner = re.sub(r"^<p[^>]*>|</p>$", "", b)
    imgs = re.findall(r"<img\b[^>]*>", inner)
    if not imgs or not all(_big_img(i) for i in imgs):
        return [b]
    text = re.sub(r"<img\b[^>]*>", "", inner)
    out = [f"<p>{text}</p>"] if _plain(text) else []
    return out + [f'<p class="fig">{i}</p>' for i in imgs]


def tidy_exam(blocks, student=False):
    """Trình bày đề gọn đẹp: mỗi câu một khối, 'Câu N.' đậm, tiêu đề PHẦN căn giữa, hình đưa xuống giữa dưới đề,
    đáp án A–D dính một dòng hoặc rời từng đoạn được gom thành lưới 4/2/1 cột thẳng hàng, ý a) b) c) d) tách từng dòng."""
    items = []                                         # ("opt", html) | ("b", html)
    for b in _split_br(blocks):
        figs = []
        if b.startswith("<p") and "<img" in b:
            inner0 = re.sub(r"^<p[^>]*>|</p>$", "", b)
            imgs = re.findall(r"<img\b[^>]*>", inner0)
            if imgs and all(_big_img(i) for i in imgs):          # hình minh họa nằm lẫn trong đoạn: tách ra giữa dòng
                figs = [f'<p class="fig">{i}</p>' for i in imgs]
                b = "<p>" + re.sub(r"<img\b[^>]*>", "", inner0) + "</p>"
        if b.startswith("<p"):
            inner = re.sub(r"^<p[^>]*>|</p>$", "", b)
            r = _split_marks(inner, "ABCD", 1)
            if r:
                if figs:                                          # hình thuộc cả câu: đặt trước cụm đáp án
                    j = len(items)
                    while j > 0 and items[j - 1][0] == "opt":
                        j -= 1
                    items[j:j] = [("b", f) for f in figs]
                items += [("opt", x) for x in r[0]]
                continue
            r = _split_marks(inner, "abcdefgh", 2)
            if r:
                items += [("b", f"<p>{x}</p>") for x in r[0]] + [("b", f) for f in figs]
                continue
        if figs:
            items += ([("b", b)] if _plain(b) else []) + [("b", f) for f in figs]
        else:
            items.append(("b", b))
    if student:
        flat = [x if k == "b" else f"<p>{x}</p>" for k, x in items]
        flat = _student_blocks(flat)
        items = [("opt", re.sub(r"^<p[^>]*>|</p>$", "", x)) if x.startswith("<p") and re.match(r"[A-D]\s*[.)]", _plain(x)) else ("b", x) for x in flat]
    out, run = [], []

    def flush():
        nonlocal run
        if not run:
            return
        n = max(len(_plain(x)) for x in run)
        cols = "c1" if n > 46 or len(run) > 4 else "c2" if n > 20 or any("<img" in x for x in run) else "c4"
        if len(run) < 3 and cols == "c4":
            cols = "c2"
        out.append(f'<div class="opts {cols}">' + "".join(f"<div>{x}</div>" for x in run) + "</div>")
        run = []

    for k, x in items:
        if k == "opt":
            if run and re.match(r"A\s*[.)]", _plain(x)):
                flush()
            run.append(x)
            continue
        flush()
        t = _plain(x)
        if x.startswith("<p") and (cr.part_head(t) or re.match(r"^[-–—\s]*HẾT\b", t, re.I)):
            x = re.sub(r"^<p\b[^>]*>", '<p class="sec">', x, 1)
        elif x.startswith("<p>") and re.match(r"Câu\s+\d+\s*[.:]", t):
            x = re.sub(r"^<p>(Câu\s+\d+\s*[.:]?)", r"<p><strong>\1</strong>", x, 1)
        out.append(x)
    flush()
    return out


_Q_START = re.compile(r"^\s*(?:Câu\s*\d+\s*[.:)]?|\d+\s*[.)]\s*(?=\S))", re.I)


class _Plan(list):
    """Danh sách [html, [ô...]] kèm `qs`: chỉ số các khối mở đầu một câu (để gom mỗi câu vào một thẻ)."""
    qs = frozenset()


def _infer_types(bl):
    """Đề không có tiêu đề PHẦN I/II/III: đoán loại từng câu theo nội dung. Câu bắt đầu bằng "Câu N", "1." hoặc mục đánh số của Word (<ol>/<li>).
    Có các ý a) b) c) -> đúng/sai; có đáp án A. B. C. D. -> trắc nghiệm; còn lại -> trả lời ngắn. Trả về {chỉ số khối: loại}."""
    starts = []
    for k, b in enumerate(bl):
        t = _plain(b)
        if not t or cr.part_head(t):
            continue
        if _Q_START.match(t) or (re.match(r"\s*<(?:ol|li)\b", b) and not re.match(r"[a-hA-H]\s*[\).]", t)):
            starts.append(k)
    isst = [bool(re.match(r"[a-d]\s*\)", _plain(b))) for b in bl]
    prev_end = -1
    for j, st_ in enumerate(isst):                          # đoạn ý a) b) c) mà phía trên chưa có câu dẫn đánh số: lấy đoạn chữ gần nhất làm câu dẫn
        if not st_ or (j > 0 and isst[j - 1]):
            continue
        e = j
        while e + 1 < len(isst) and isst[e + 1]:
            e += 1
        if e > j and not any(prev_end < k < j for k in starts):
            for k in range(j - 1, prev_end, -1):
                t_ = _plain(bl[k])
                if t_ and not cr.part_head(t_) and not isst[k]:
                    starts.append(k)
                    break
        prev_end = e
    starts = sorted(set(starts))
    out = {}
    for n, k in enumerate(starts):
        end = starts[n + 1] if n + 1 < len(starts) else len(bl)
        seg = [html.unescape(re.sub(r"<[^>]+>", " ", x)).strip() for x in bl[k:end]]       # thẻ -> khoảng trắng, để ô bảng A. B. C. D. tách nhau
        if sum(1 for x in seg[1:] if re.match(r"[a-d]\s*\)", x)) >= 2:
            out[k] = "tf"
            continue
        letters = set(re.findall(r"(?:^|[\s>|])([A-D])\s*[.)]\s", " ".join(seg) + " "))
        out[k] = "mc" if len(letters) >= 3 else "sa"
    return out


def exam_plan(blocks, sh):
    """Gắn ô trả lời vào đúng chỗ trong đề. Trả về [[html, [ô...]], ...]; câu của phiếu không gắn được xếp ở cuối (html = _LEFT). None nếu không gắn được câu nào."""
    names = cr.PART_NAMES
    plan, section, cur, last, placed_items = _Plan(), None, None, None, set()
    placed = set()
    counter = {"mc": 0, "tf": 0, "sa": 0, "tl": 0}

    def flush():
        nonlocal cur, last, placed_items
        if cur is None or last is None:
            return
        part, i = cur
        if part == "tf":
            for j in range(len(sh["tf"][i])):
                if (i, j) not in placed_items:
                    plan[last][1].append(("tf", i, j))
        else:
            plan[last][1].append((part, i))
        placed.add((part, i))
        cur, last, placed_items = None, None, set()

    bl = _split_br(blocks)
    has_heads = any(cr.part_head(_plain(b)) for b in bl)
    qtypes = _infer_types(bl)
    qs = set()
    for k_, b in enumerate(bl):
        t = _plain(b)
        mp = cr.part_head(t)
        if mp:
            flush()
            section = names.get(mp.upper())
            plan.append([b, []])
            continue
        if re.match(r"^[-–—\s]*HẾT\b", t, re.I):
            flush()
            plan.append([b, []])
            continue
        mq = re.match(r"Câu\s+(\d+)\s*[.:)]?(?=\s|$)", t)
        if k_ in qtypes:
            mq = True
            if not section or not has_heads:           # có tiêu đề PHẦN thì theo tiêu đề; không thì theo nội dung câu
                section = qtypes[k_]
        if mq:
            qs.add(len(plan))
        if mq and section:
            flush()
            i = counter[section]                       # theo thứ tự trong phần (đề có thể đánh số nối tiếp 19, 20, …)
            counter[section] += 1
            if i < len(sh.get(section, [])):
                cur = (section, i)
        plan.append([b, []])
        if cur is not None:
            last = len(plan) - 1
            if cur[0] == "tf":
                mi = re.match(r"([a-hA-H])\s*[\).]", t)
                if mi and (ord(mi.group(1).lower()) - 97) < len(sh["tf"][cur[1]]):
                    j = ord(mi.group(1).lower()) - 97
                    if (cur[1], j) not in placed_items:
                        plan[-1][1].append(("tf", cur[1], j))
                        placed_items.add((cur[1], j))
    flush()
    if not placed:
        return None
    miss = []
    for k in ("mc", "tf", "sa", "tl"):
        for i in range(len(sh.get(k, []))):
            if (k, i) in placed:
                continue
            if k == "tf":
                miss += [("tf", i, j) for j in range(len(sh["tf"][i]))]
            else:
                miss.append((k, i))
    if miss:
        plan.append([_LEFT, miss])
    plan.qs = frozenset(qs)
    return plan


def _html_frame(page, height):
    """Nhúng HTML vào khung: dùng st.iframe (Streamlit mới), lùi về components.html nếu bản cũ."""
    if hasattr(st, "iframe"):
        try:
            st.iframe(page, height=height)
            return
        except Exception:
            pass
    components.html(page, height=height, scrolling=True)


@st.cache_data(show_spinner=False, max_entries=6)
def _pdf_pages_jpeg(data, scale=1.35, max_pages=40):
    """Vẽ từng trang PDF thành ảnh JPEG (thư viện pypdfium2). Trả về [] nếu không vẽ được."""
    try:
        import io
        import pypdfium2 as pdfium
        pdf = pdfium.PdfDocument(data)
        out = []
        for i in range(min(len(pdf), max_pages)):
            img = pdf[i].render(scale=scale).to_pil().convert("RGB")
            buf = io.BytesIO()
            img.save(buf, "JPEG", quality=70, optimize=True)
            out.append(buf.getvalue())
        return out
    except Exception:
        return []


def preview_ui(m, data, flat=False):
    """Xem nội dung tệp ngay trên trang: ảnh, PDF, văn bản, Word. Excel/PowerPoint thì tải về."""
    ext = cr.ext_of(m["name"])
    if ext in ("png", "jpg", "jpeg", "gif"):
        st.image(data, caption=m["name"], use_container_width=True)
    elif ext == "pdf":
        pages = _pdf_pages_jpeg(data)
        if pages:                                           # vẽ từng trang thành ảnh: không bị Chrome chặn khung PDF
            if flat:
                for pg in pages:
                    st.image(pg, use_container_width=True)
            else:
                with st.container(height=720):
                    for pg in pages:
                        st.image(pg, use_container_width=True)
            return
        import base64 as _b64
        b = _b64.b64encode(data).decode("ascii")
        _html_frame(
            f"""<iframe id="f" style="width:100%;height:640px;border:1px solid #ccc;border-radius:8px"></iframe>
<script>
const bin=atob("{b}"),u=new Uint8Array(bin.length);
for(let i=0;i<bin.length;i++)u[i]=bin.charCodeAt(i);
document.getElementById("f").src=URL.createObjectURL(new Blob([u],{{type:"application/pdf"}}));
</script>""", 660)
    elif ext in ("txt", "csv"):
        st.text(data.decode("utf-8", "replace")[:20000])
    elif ext == "docx":
        page = _docx_html(data)
        if page:
            _html_frame(page, 720)
        else:
            t = cr.docx_text(data)
            st.text(t[:20000]) if t else st.info(tx("Không xem trước được, hãy tải về.", "No preview available, please download."))
    else:
        st.info(tx("Loại tệp này không xem trước được trên web, hãy bấm Tải về.", "This file type can't be previewed here, please download it."))


def file_rows_ui(files, prefix, can_delete=False, show_student=False, compact=False):
    """Danh sách tệp: Xem ngay / Tải về (chỉ đọc dữ liệu khi bấm để đỡ chậm) / Xóa nếu được phép."""
    for idx, m in enumerate(files, 1):
        num = f"{idx}. " if compact and len(files) > 1 else ""
        if compact:      # một đề duy nhất: không cần dòng tên tệp, chỉ nút Xem/Ẩn và Lưu về máy
            cv, c2, c3 = st.columns([1.2, 1.7, 1.0], vertical_alignment="center")
        else:
            c1, cv, c2, c3 = st.columns([4.5, 1.2, 1.7, 1.0], vertical_alignment="center")
            who = f" · {html.escape(m['student'].rsplit(' [', 1)[0])}" if show_student and m["student"] else ""
            c1.markdown(f"📎 **{html.escape(m['name'])}** · {_fmt_size(m['size'])}{who} · {m['ts']}", unsafe_allow_html=True)
        ck, pk = f"_dl_{m['id']}", f"_pv_{m['id']}"

        def _load():
            try:
                st.session_state[ck] = cr.read_file(cur_auth(), m["id"])[1]
                return True
            except (OSError, cr.Denied) as e:
                st.error(str(e) if isinstance(e, cr.Denied) else hs.last_error)
                return False

        opened = st.session_state.get(pk, False)
        if cv.button(num + (tx("🙈 Ẩn", "🙈 Hide") if opened else tx("👁️ Xem", "👁️ View")), key=f"{prefix}_pv_{m['id']}"):
            if opened:
                st.session_state[pk] = False
                st.rerun()
            elif ck in st.session_state or _load():
                st.session_state[pk] = True
                st.rerun()
        if ck in st.session_state:
            c2.download_button(num + tx("⬇️ Lưu về máy", "⬇️ Save"), st.session_state[ck], file_name=m["name"], mime=m["mime"], key=f"{prefix}_sv_{m['id']}")
        elif c2.button(num + tx("⬇️ Tải về", "⬇️ Download"), key=f"{prefix}_dl_{m['id']}") and _load():
            st.rerun()
        if can_delete and c3.button(tx("Xóa", "Delete"), key=f"{prefix}_rm_{m['id']}"):
            try:
                cr.delete_file(cur_auth(), m["id"])
                st.session_state.pop(ck, None)
                st.session_state.pop(pk, None)
                st.rerun()
            except (OSError, cr.Denied) as e:
                st.error(str(e) if isinstance(e, cr.Denied) else hs.last_error)
        if opened and ck in st.session_state:
            preview_ui(m, st.session_state[ck])


def ai_review_file(act, name, data, mime=""):
    """Gemini đọc bài làm (Word/PDF/txt/ảnh) và chỉ ra lỗi sai. Chỉ là nhận xét sơ bộ; điểm chính thức do giáo viên chấm."""
    e = cr.ext_of(name)
    prompt = cr.review_prompt(act)
    if e in ("docx", "txt", "pdf"):
        text = cr.docx_text(data) if e == "docx" else cr.pdf_text(data) if e == "pdf" else data.decode("utf-8", "ignore")
        if text and len(text.strip()) > (200 if e == "pdf" else 0):
            contents = [prompt + "\n\nBÀI LÀM:\n" + text[:14000]]
        elif e == "pdf":
            contents = [prompt, types.Part.from_bytes(data=data, mime_type="application/pdf")]      # PDF ảnh quét: để AI đọc trực tiếp
        else:
            raise ValueError("Bài làm không có nội dung chữ để chấm.")
    elif e in cr.IMG_EXT:
        contents = [prompt, types.Part.from_bytes(data=data, mime_type=mime or ("image/png" if e == "png" else "image/jpeg"))]
    else:
        raise ValueError("Định dạng này AI chưa đọc được (dùng Word, PDF, txt, png, jpg).")
    return cr.clean_review(_gemini_json(contents))


def ai_review_after_submit(aid, n, fid, name, data, mime):
    """Chạy ngay sau khi học sinh nộp tệp. Lỗi AI không làm hỏng việc nộp bài."""
    act = next((x for x in cr.activities(cur_auth(), aid) if x["n"] == n), None)
    if not act or st.session_state.get("_ai_reviews", 0) >= 8:
        return
    st.session_state["_ai_reviews"] = st.session_state.get("_ai_reviews", 0) + 1
    with st.spinner(tx("AI đang đọc bài và tìm lỗi sai…")):
        try:
            cr.save_review(cur_auth(), aid, n, fid, ai_review_file(act, name, data, mime), _now().strftime("%Y-%m-%d %H:%M"))
        except (ValueError, OSError, cr.Denied):
            pass


def ai_review_ui(items, teacher=False):
    """Hiển thị lỗi sai AI phát hiện. Học sinh: tham khảo, chưa phải điểm. Giáo viên: kèm điểm đề xuất."""
    sev = {"nhe": "🟡", "vua": "🟠", "nang": "🔴"}
    for r in items[:1]:
        st.markdown("**" + tx("🔍 Nhận xét sơ bộ của AI") + "**" + (f" · {tx('điểm đề xuất')} {r['diem']:.0f}%" if teacher else ""))
        st.caption(tx("Do AI tạo, có thể chưa chính xác. Điểm chính thức do giáo viên chấm."))
        if r.get("tong_quan"):
            st.write(r["tong_quan"])
        if not r["loi_sai"]:
            st.success(tx("AI không phát hiện lỗi sai rõ ràng."))
        for e in r["loi_sai"]:
            st.markdown(f"{sev[e['muc_do']]} **{e['vi_tri'] or tx('Lỗi')}**: {e['loi']}" + (f"  \n<span style='opacity:.8'>↳ {html.escape(e['giai_thich'])}</span>" if e["giai_thich"] else "")
                        + (f"  \n<span style='opacity:.8'>✏️ {html.escape(e['goi_y_sua'])}</span>" if e["goi_y_sua"] else ""), unsafe_allow_html=True)
        for t in r.get("diem_tot", []):
            st.markdown("🟢 " + t)
        if r.get("kiem_tra"):
            st.info(tx("Cần giáo viên kiểm tra: ") + "; ".join(r["kiem_tra"]))


def upload_ui(aid, kind, key, label, multiple, act=None):
    """Chọn tệp và bấm nút để lưu. Trả về số tệp đã lưu (0 nếu chưa có)."""
    exts = sorted(cr.ALLOWED_EXT)
    ups = st.file_uploader(label, type=exts, accept_multiple_files=True, key=f"{key}_{st.session_state.get('_up_n', 0)}",
                           help=tx(f"Tối đa {cr.MAX_FILE // 1000} KB mỗi tệp (ảnh png/jpg tới {cr.MAX_IMG_RAW // 1_000_000} MB sẽ tự nén). Định dạng: " + ", ".join(exts),
                                   f"Up to {cr.MAX_FILE // 1000} KB per file (png/jpg photos up to {cr.MAX_IMG_RAW // 1_000_000} MB are auto-compressed). Formats: " + ", ".join(exts)))
    if not ups:
        if act:
            st.button(tx("📨 Nộp bài (hãy chọn tệp ở trên trước)"), key=f"{key}_go0", disabled=True, width="stretch")
        return 0
    if st.button(tx("📨 Nộp bài", "📤 Upload") if act else tx("📤 Tải lên", "📤 Upload"), key=f"{key}_go", type="primary", width="stretch" if act else "content"):
        n = 0
        for f in ups[:cr.MAX_ATT]:
            try:
                if act:
                    fid_ = cr.submit_activity_file(cur_auth(), aid, act, f.name, f.type, f.getvalue(), _now().strftime("%Y-%m-%d %H:%M"))
                    ai_review_after_submit(aid, act, fid_, f.name, f.getvalue(), f.type)
                else:
                    cr.add_file(cur_auth(), aid, kind, f.name, f.type, f.getvalue(), _now().strftime("%Y-%m-%d %H:%M"))
                n += 1
            except cr.Denied as e:
                st.error(f"{f.name}: {e}")
            except OSError:
                st.error(hs.last_error)
        if n:
            st.session_state["_up_n"] = st.session_state.get("_up_n", 0) + 1
            st.session_state["_toast"] = tx(f"Đã tải lên {n} tệp.", f"Uploaded {n} file(s).")
            st.rerun()
    return 0


@st.cache_data(show_spinner=False, max_entries=20)
def _analyze_docx_v(data, ver):
    return cr.analyze_docx(data)


def _analyze_docx(data):
    return _analyze_docx_v(data, cr.PARSER_VER)


@st.cache_data(show_spinner=False, max_entries=20)
def _analyze_pdf_exam_v(data, ver):
    """PDF đề: có chữ thì tự tìm trang đáp án; PDF ảnh quét thì nhờ AI chỉ ra trang đáp án (chỉ cắt khi AI chỉ ra rõ một trang từ trang 2 trở đi)."""
    try:
        info = cr.analyze_pdf_exam(data)
    except cr.Denied as e:
        return {"error": str(e)}
    if info.get("scanned") and info.get("pages", 0) >= 2:
        prompt = ("File PDF này là một đề thi, có thể kèm phần ĐÁP ÁN / HƯỚNG DẪN CHẤM / LỜI GIẢI ở các trang cuối. "
                  "Cho biết số trang (đếm từ 1) của trang ĐẦU TIÊN mà cả trang chỉ toàn đáp án hoặc lời giải, không còn câu hỏi của đề. "
                  "Nếu không có trang đáp án riêng (kể cả đáp án viết tay ngay trên đề) thì trả về 0. Không đoán. "
                  'Chỉ trả về JSON: {"trang_dap_an": 0}')
        try:
            res = ask_ai([types.Part.from_bytes(data=data, mime_type="application/pdf"), prompt], temperature=0, lang_note=False)
            n = int(res.get("trang_dap_an", 0)) if isinstance(res, dict) else 0
        except Exception:
            n = 0
        if 2 <= n <= info["pages"]:
            out = cr.strip_pdf_from(data, n - 1)
            if out:
                info.update({"has_marker": True, "stripped": out, "kept_pages": n - 1})
    return info


def _analyze_pdf_exam(data):
    return _analyze_pdf_exam_v(data, cr.PARSER_VER)


@st.cache_data(show_spinner=False, max_entries=20)
def _analyze_key_file_v(name, data, ver):
    try:
        return cr.analyze_key_file(name, data)
    except cr.Denied as e:
        return {"error": str(e)}


def _analyze_key_file(name, data):
    return _analyze_key_file_v(name, data, cr.PARSER_VER)


def merge_analyses(infos):
    """Gộp kết quả phân tích nhiều file Word (đề + file đáp án nếu có): số câu từng phần và đáp án đọc được."""
    struct, key = {"mc": 0, "tf": 0, "sa": 0, "tl": 0}, {"mc": {}, "tf": {}, "sa": {}, "tl": {}}
    for it in infos:
        for k in struct:
            struct[k] = max(struct[k], it["struct"].get(k, 0))
            for n, v in it["key"].get(k, {}).items():
                key[k].setdefault(n, v)
    return struct, key


def key_summary(cfg):
    got = {"mc": sum(1 for x in cfg["mc"] if x), "tf": sum(1 for x in cfg["tf"] if x), "sa": sum(1 for x in cfg["sa"] if x)}
    tot = {"mc": len(cfg["mc"]), "tf": len(cfg["tf"]), "sa": len(cfg["sa"])}
    return got, tot


def _key_image_bytes(fid):
    """Nội dung ảnh đáp án mẫu. Ảnh không đổi nên nhớ trong phiên: mỗi lần đọc tệp là 2 lượt gọi Google Sheets, không đọc lại mỗi lần chạy lại trang."""
    ck = f"_keyimg_{fid}"
    if ck not in st.session_state:
        st.session_state[ck] = cr.read_file(cur_auth(), fid)[1]
    return st.session_state[ck]


def _ai_fill_key(name, data, struct, new):
    """Bộ đọc vạn năng: AI đọc TOÀN BỘ file đáp án (Word, PDF chữ, PDF ảnh quét, ảnh chụp, txt) bất kể trình bày thế nào.
    - Câu bộ đọc theo mẫu chưa đọc được: AI điền vào chỗ trống.
    - Câu cả hai cùng đọc nhưng khác nhau: giữ kết quả theo mẫu, ghi vào st.session_state['_key_conflicts'] để giáo viên kiểm tra file gốc.
    AI chỉ được trích đáp án có trong file, không tự giải. Trả về (số câu AI điền, lỗi nếu có)."""
    st.session_state["_key_conflicts"] = []
    ext = cr.ext_of(name)
    # phần nào chưa biết số câu và chưa đọc được câu nào thì cho AI thử với số câu chuẩn 18/4/6
    struct = {**struct, **{k: d_ for k, d_ in (("mc", 18), ("tf", 4), ("sa", 6)) if not struct.get(k, 0) and not any(new[k])}}
    parts = []
    if ext in ("png", "jpg", "jpeg"):
        mime = "image/png" if ext == "png" else "image/jpeg"
        parts = [types.Part.from_bytes(data=data, mime_type=mime)]
    elif ext == "pdf":
        parts = [types.Part.from_bytes(data=data, mime_type="application/pdf")]        # AI đọc trực tiếp, kể cả PDF ảnh quét và chữ viết tay
    else:
        text = cr.key_debug(name, data, limit=400)
        if text.startswith("(Không thấy") or len(text.strip()) < 10:
            try:
                text = cr.docx_text(data) if ext == "docx" else data.decode("utf-8", "ignore")
            except Exception:
                text = ""
        if len(text.strip()) < 10:
            return 0, None
        parts = ["VĂN BẢN CHÉP TỪ FILE (các bảng ghi mỗi hàng một dòng, các ô cách nhau bằng ' | '):\n" + text[:12000]]
    prompt = ("Bạn đọc ĐÁP ÁN của một đề thi THPT (Hóa học, Tin học… theo đề 2025: phần I trắc nghiệm A-D, phần II đúng/sai, phần III trả lời ngắn). "
              "File có thể là bảng đáp án, danh sách, dòng 'Đáp án: B' dưới từng câu, hoặc chính đề thi có dấu khoanh tròn/gạch chân/tô màu/tích viết tay. Trình bày có thể khác nhau; hãy tự hiểu.\n"
              "QUY TẮC: chỉ trích đáp án CÓ TRONG file, TUYỆT ĐỐI không tự giải bài và không đoán; câu nào không thấy đáp án hoặc không chắc thì bỏ trống (không đưa vào JSON). "
              "Nếu có cả bảng đáp án và dấu viết tay mà khác nhau thì lấy bảng đáp án in sẵn.\n"
              "Với đề có đáp án viết tay: phần I là chữ A-D được khoanh tròn (đừng nhầm với gạch chân, tích hay ghi chú bên lề); phần II mỗi ý có chữ S hoặc Đ viết tay ở đầu ý (chữ Đ có thể trông như vòng tròn có gạch ngang), ý bị gạch ngang chữ thường là ý SAI; "
              "phần III đáp án viết tay trong ô tô màu hoặc bên lề ngay trước chữ 'Câu'. Chỗ nào chữ viết khó đọc thì bỏ trống.\n"
              "- Phần I: mỗi câu một chữ A, B, C hoặc D.\n"
              "- Phần II: mỗi câu có ý a, b, c, d; viết chuỗi Đ/S đúng thứ tự a,b,c,d (vd ĐSĐS). Bảng có thể xoay (cột là câu, hàng là ý hoặc ngược lại): đọc đúng ý nào thuộc câu nào.\n"
              "- Phần III: số hoặc chữ ngắn, giữ nguyên như trong file (dùng dấu phẩy thập phân nếu file dùng).\n"
              f"Đề có khoảng {struct.get('mc', 0)} câu phần I, {struct.get('tf', 0)} câu phần II, {struct.get('sa', 0)} câu phần III. Số thứ tự câu tính lại từ 1 trong từng phần.\n"
              'Chỉ trả về JSON: {"mc": {"1": "A"}, "tf": {"1": "ĐSĐS"}, "sa": {"1": "668"}}; phần nào không có thì {}.')
    try:
        res = ask_ai(parts + [prompt], temperature=0, lang_note=False)
    except Exception as e:                                   # không có khóa AI, hết lượt… thì bỏ qua, vẫn dùng kết quả đọc theo mẫu
        return 0, str(type(e).__name__)
    filled, conflicts = 0, []
    names = {"mc": "Phần I", "tf": "Phần II", "sa": "Phần III"}
    norm = lambda v: re.sub(r"[\s]", "", str(v)).replace(",", ".").upper()
    for k, rx in (("mc", r"[A-D]"), ("tf", r"[ĐS]{2,8}"), ("sa", r".{1,40}")):
        got = res.get(k) if isinstance(res, dict) else None
        if not isinstance(got, dict):
            continue
        for qs, v in got.items():
            try:
                q = int(str(qs).strip())
            except ValueError:
                continue
            v = str(v).strip()
            if k == "mc":
                v = v.upper()
            if k == "tf":
                v = re.sub(r"[^ĐS]", "", v.upper().replace("D", "Đ").replace("T", "Đ").replace("F", "S"))
            if not (1 <= q <= max(struct.get(k, 0), len(new[k]))) or not re.fullmatch(rx, v):
                continue
            while len(new[k]) < q:
                new[k].append("")
            if not new[k][q - 1]:
                new[k][q - 1] = v
                filled += 1
            elif norm(new[k][q - 1]) != norm(v):
                conflicts.append(f"{names[k]} câu {q}: bộ đọc theo mẫu = {new[k][q - 1]}, AI = {v}")
    st.session_state["_key_conflicts"] = conflicts
    return filled, None


def _format_chem_keys(keys):
    """Nút 'Định dạng công thức': đổi chữ trong các ô đáp án mẫu sang chỉ số dưới/trên."""
    for k in keys:
        if isinstance(st.session_state.get(k), str):
            st.session_state[k] = cr.format_chem(st.session_state[k])


def _essay_key_images_ui(aid, i, key):
    """Ảnh đáp án mẫu cho câu tự luận thứ i (chỉ giáo viên thấy). Ảnh đã lưu hiện ra kèm nút xóa; ảnh mới chọn được trả về để lưu cùng phiếu."""
    tag = f"tl{i}"
    if aid:
        try:
            saved = [m for m in cr.list_files(cur_auth(), aid, kind=cr.KEYF) if m["student"] == tag]
        except (OSError, cr.Denied):
            saved = []
        for m in saved:
            c1, c2 = st.columns([5, 1], vertical_alignment="center")
            try:
                c1.image(_key_image_bytes(m["id"]), caption=m["name"], width=320)
            except (OSError, cr.Denied):
                c1.caption("📷 " + m["name"])
            if c2.button(tx("Xóa ảnh", "Remove"), key=f"{key}_del_{m['id']}"):
                try:
                    cr.delete_file(cur_auth(), m["id"])
                    st.rerun()
                except OSError:
                    st.error(hs.last_error)
    ups = st.file_uploader(tx(f"📷 Ảnh đáp án mẫu câu {i + 1} (không bắt buộc, học sinh không thấy)", f"📷 Model-answer photo(s) for Q{i + 1} (optional, hidden from students)"),
                           type=sorted(cr.IMG_EXT), accept_multiple_files=True, key=f"{key}_{st.session_state.get('_keyimg_n', 0)}",
                           help=tx(f"Tối đa {cr.KEY_IMG_MAX} ảnh mỗi câu, png/jpg (ảnh lớn tự nén). Ảnh được lưu khi bấm {'Lưu phiếu' if aid else 'Giao bài'}.",
                                   f"Up to {cr.KEY_IMG_MAX} photos per question, png/jpg (large ones are auto-compressed). Saved when you press {'Save sheet' if aid else 'Assign'}."))
    return list(ups or [])


def save_essay_key_images(aid, cfg):
    """Lưu các ảnh đáp án mẫu tự luận trong cấu hình phiếu (cfg['_tl_imgs']). Trả về số ảnh đã lưu."""
    n = 0
    for i, fl in sorted((cfg.get("_tl_imgs") or {}).items()):
        if i >= len(cfg.get("tl", [])):
            continue
        for f in fl[:cr.KEY_IMG_MAX]:
            try:
                cr.add_file(cur_auth(), aid, cr.KEYF, f.name, f.type, f.getvalue(), _now().strftime("%Y-%m-%d %H:%M"), student=f"tl{i}")
                n += 1
            except cr.Denied as e:
                st.error(f"{f.name}: {e}")
    if n:
        st.session_state["_keyimg_n"] = st.session_state.get("_keyimg_n", 0) + 1
    return n


def sheet_editor_ui(prefix, detected=None, existing=None, aid=None, match_items=None, table_need=0):
    """Nhập cấu trúc và đáp án phiếu trả lời: phần I chọn 1 đáp án, phần II đúng/sai, phần III trả lời ngắn. Trả về cấu hình (dict)."""
    ex = existing or {}
    d = detected or {}
    kf = st.file_uploader(tx("📄 Tải file đáp án để điền tự động (Word .docx, PDF hoặc .txt). Có thể là file đề có đáp án hoặc file đáp án riêng.",
                             "📄 Upload an answer-key file to fill this in automatically (.docx, .pdf or .txt)"),
                          type=["docx", "pdf", "txt", "png", "jpg", "jpeg"], key=f"{prefix}_kfile")
    mparsed = _parse_match_key(kf.name, kf.getvalue(), match_items) if kf is not None and match_items else []
    if mparsed:
        st.success(tx(f"✅ Đã đọc đáp án ghép cột từ file: {sum(1 for x in mparsed if x)}/{len(mparsed)} mục. Kiểm tra lại ở phần Ghép cột bên dưới rồi lưu.",
                      f"✅ Matching key read from the file: {sum(1 for x in mparsed if x)}/{len(mparsed)}. Check it below, then save."))
    if kf is not None and not mparsed:
        info = _analyze_key_file(kf.name, kf.getvalue())
        if info.get("error") and cr.ext_of(kf.name) in ("png", "jpg", "jpeg"):          # ảnh chụp đáp án: không có mẫu chữ, để AI đọc
            info = {"struct": {"mc": 0, "tf": 0, "sa": 0, "tl": 0}, "key": {"mc": {}, "tf": {}, "sa": {}, "tl": {}}, "src": []}
        if info.get("error"):
            st.error(info["error"])
        else:
            struct = {k: (len(ex.get(k, [])) or info["struct"].get(k, 0) or (d.get(k, 0) if not ex else 0)) for k in ("mc", "tf", "sa", "tl")}
            new = cr.cfg_from_key(info["key"], struct)
            ai_n, ai_err = _ai_fill_key(kf.name, kf.getvalue(), struct, new)
            for _c in (st.session_state.get("_key_conflicts") or []):
                st.warning(tx("⚠️ Hai cách đọc khác nhau, hãy xem lại file gốc: ", "⚠️ Two readers disagree, check the original: ") + _c)
            if ai_n:
                st.info(tx(f"🤖 Bộ đọc theo mẫu còn thiếu câu nên AI đã đọc bổ sung {ai_n} câu. Hãy kiểm tra kỹ các câu này với file gốc trước khi lưu.",
                           f"🤖 The pattern reader missed some answers, so AI filled {ai_n} more. Please check them against the original file before saving."))
            if any(new["mc"] + new["tf"] + new["sa"] + new["tl"]):
                merged = {k: [(new[k][i] if i < len(new[k]) and new[k][i] else (ex.get(k, [])[i] if i < len(ex.get(k, [])) else ""))
                              for i in range(max(len(new[k]), len(ex.get(k, []))))] for k in ("mc", "tf", "sa")}
                merged["show_key"] = ex.get("show_key", True)
                old_tl = ex.get("tl", [])
                merged["tl"] = [(new["tl"][i] if i < len(new["tl"]) and new["tl"][i] else (old_tl[i] if i < len(old_tl) else ""))
                                for i in range(max(len(new["tl"]), len(old_tl)))]
                ex = merged
                got, tot = key_summary(merged)
                st.success(tx(f"✅ Đã điền đáp án từ file: phần I {got['mc']}/{tot['mc']}, phần II {got['tf']}/{tot['tf']}, phần III {got['sa']}/{tot['sa']} câu. Kiểm tra lại rồi lưu.",
                              f"✅ Key filled from the file: {got['mc']}/{tot['mc']}, {got['tf']}/{tot['tf']}, {got['sa']}/{tot['sa']}. Check, then save."))
            else:
                st.warning(tx("Không tìm thấy đáp án trong file này (PDF ảnh quét không đọc được). Thử file khác hoặc nhập tay bên dưới.", "No answer key found in this file (scanned PDFs can't be read)."))
        if cr.ext_of(kf.name) not in ("png", "jpg", "jpeg"):
            with st.expander(tx("🔎 Xem app đọc phần đáp án của file này thế nào", "🔎 See how the app read this file's key section")):
                st.code(cr.key_debug(kf.name, kf.getvalue()), language=None)
    prefix = f"{prefix}_{abs(hash(json.dumps(ex, sort_keys=True, ensure_ascii=False))) % 10**8}"
    c1, c2, c3, c4 = st.columns(4)
    n_mc = int(c1.number_input(tx("Phần I: số câu (chọn 1 đáp án)", "Part I: questions (single choice)"), 0, 60, len(ex["mc"]) if ex else (d.get("mc") if detected is not None else 18), key=f"{prefix}_nmc"))
    n_tf = int(c2.number_input(tx("Phần II: số câu (đúng/sai)", "Part II: questions (true/false)"), 0, 20, len(ex["tf"]) if ex else (d.get("tf") if detected is not None else 4), key=f"{prefix}_ntf"))
    n_sa = int(c3.number_input(tx("Phần III: số câu (trả lời ngắn)", "Part III: questions (short answer)"), 0, 40, len(ex["sa"]) if ex else (table_need or (d.get("sa") if detected is not None else 6)), key=f"{prefix}_nsa"))
    if table_need and n_sa != table_need:
        st.warning(tx(f"⚠️ Bảng trong đề có {table_need} ô học sinh phải gõ nhưng phiếu đang khai {n_sa} câu Phần III. "
                      f"{'Chỉ ' + str(n_sa) + ' dòng đầu của bảng được chấm; các dòng còn lại không chấm.' if n_sa < table_need else 'Phiếu thừa câu so với bảng, học sinh sẽ không có ô để điền các câu thừa.'} "
                      f"Hãy đặt Phần III = {table_need} để khớp bảng.",
                      f"⚠️ The exam table has {table_need} cells to type but the sheet declares {n_sa} Part III answers. Set Part III = {table_need}."))
    n_tl = int(c4.number_input(tx("Phần IV: số câu tự luận", "Part IV: essay questions"), 0, cr.TL_MAX, len(ex.get("tl", [])) if ex else d.get("tl") or 0, key=f"{prefix}_ntl",
                               help=tx("Đề có tự luận thì học sinh có ô gõ bài làm ngay dưới câu hỏi. Đề không có tự luận thì để 0, không hiện gì. Tự luận do giáo viên chấm, không tự chấm.",
                                       "If the test has essay questions, students get a text box right under each one. Leave 0 if there are none. Essays are graded by the teacher.")))
    if not (n_mc or n_tf or n_sa or n_tl):
        st.info(tx("Phiếu để 0 câu ở mọi phần: đề chỉ có điền khuyết / ghép cột / vẽ nên học sinh chỉ thấy các ô theo đề, không có phần trắc nghiệm hay trả lời ngắn.", "All parts are 0: students only see the boxes that come from the exam file."))
    st.caption(tx("Điền đáp án để hệ thống tự chấm (để trống nếu chưa có thì câu đó không tính điểm). Học sinh không nhìn thấy đáp án.",
                  "Enter the answer key so answers are auto-graded (blank = not graded). Students never see the key."))
    show_key = st.checkbox(tx("Cho học sinh xem đáp án đúng sau khi nộp bài", "Show the correct answers to students after they submit"),
                           value=ex.get("show_key", True), key=f"{prefix}_showkey")
    mc_str = st.text_input(tx(f"Đáp án phần I: {n_mc} chữ A–D viết liền (vd. BACD…)", f"Part I key: {n_mc} letters A–D (e.g. BACD…)"),
                           value="".join(x or "-" for x in ex.get("mc", [])), key=f"{prefix}_mc", max_chars=80)
    mc_clean = re.sub(r"[\s,;]", "", mc_str.upper())
    if mc_clean and len(mc_clean) != n_mc:
        st.warning(tx(f"Đang nhập {len(mc_clean)} chữ nhưng có {n_mc} câu. Dùng dấu - cho câu chưa có đáp án.", f"{len(mc_clean)} letters for {n_mc} questions. Use - for unknown."))
    mc = [(mc_clean[i] if i < len(mc_clean) else "") for i in range(n_mc)]
    tf, sa = [], []
    if n_tf:
        st.markdown("**" + tx("Phần II: nhập Đ/S cho từng ý a, b, c, d (vd. ĐSĐS)", "Part II: T/F per statement (e.g. TFTF)") + "**")
        cols = st.columns(4)
        for i in range(n_tf):
            tf.append(cols[i % 4].text_input(tx(f"Câu {i + 1}", f"Q{i + 1}"), value=ex["tf"][i] if i < len(ex.get("tf", [])) else "",
                                             key=f"{prefix}_tf{i}", max_chars=8, placeholder="ĐSĐS"))
    if n_sa:
        st.markdown("**" + tx("Phần III: đáp án trả lời ngắn (nhiều đáp án chấp nhận cách nhau dấu ;)", "Part III: short answers (separate accepted variants with ;)") + "**")
        cols = st.columns(3)
        for i in range(n_sa):
            sa.append(cols[i % 3].text_input(tx(f"Câu {i + 1}", f"Q{i + 1}"), value=ex["sa"][i] if i < len(ex.get("sa", [])) else "",
                                             key=f"{prefix}_sa{i}", max_chars=60))
    tl, tl_imgs = [], {}
    if n_tl:
        with st.expander(tx(f"Phần IV: đáp án mẫu / gợi ý chấm cho {n_tl} câu tự luận (không bắt buộc, học sinh không thấy trước khi nộp)", f"Part IV: model answer / grading notes for {n_tl} essay question(s) (optional)")):
            for i in range(n_tl):
                tl.append(st.text_area(tx(f"Câu {i + 1}", f"Q{i + 1}"), value=ex["tl"][i] if i < len(ex.get("tl", [])) else "", key=f"{prefix}_tl{i}", max_chars=cr.TL_KEY_CHARS, height=150))
                tl_imgs[i] = _essay_key_images_ui(aid, i, f"{prefix}_tli{i}")
            st.button(tx("✨ Định dạng công thức hóa học (chỉ số dưới/trên)", "✨ Format chemical formulas (sub/superscripts)"), key=f"{prefix}_fmtchem",
                      on_click=_format_chem_keys, args=([f"{prefix}_tl{j}" for j in range(n_tl)],),
                      help=tx("Đổi H2O thành H₂O, Fe3+ thành Fe³⁺, SO42- thành SO₄²⁻… Hệ số đứng trước (2HCl) và đơn vị (cm3) được giữ nguyên. Khi lưu, phiếu cũng tự đổi như vậy.",
                              "Turns H2O into H₂O, Fe3+ into Fe³⁺, SO42- into SO₄²⁻… Leading coefficients and units are kept. The sheet is formatted the same way when saved."))
    match = []
    if match_items:                                # đáp án ghép cột lấy tự động từ file đáp án, không nhập tay
        exm = list(mparsed or ex.get("match", []))
        match = [(exm[i] if i < len(exm) and exm[i] in opts else "") for i, (_a, opts) in enumerate(match_items)]
        if any(match):
            st.caption(tx(f"🔗 Ghép cột: đã có đáp án {sum(1 for x in match if x)}/{len(match)} mục.", f"🔗 Matching key: {sum(1 for x in match if x)}/{len(match)} items."))
        else:
            st.caption(tx("🔗 Đề có phần ghép cột: tải file đáp án ở trên (cùng file đề) để chấm tự động.", "🔗 The exam has a matching part: upload the answer file above to auto-grade it."))
    free = st.checkbox(tx("Bài chỉ có điền khuyết / ghép cột / vẽ (không có câu tự chấm): cho phép lưu phiếu 0 câu", "Fill-in / matching / drawing only: allow a sheet with 0 questions"),
                       value=bool(ex.get("free")) or not (n_mc or n_tf or n_sa or n_tl), key=f"{prefix}_free") if not (n_mc or n_tf or n_sa or n_tl) else False
    return {"mc": [("" if x in ("-", "?", "_") else x) for x in mc], "tf": tf, "sa": sa, "tl": tl, "show_key": show_key, "_tl_imgs": tl_imgs, "free": free, "match": match}


_EXAM_CSS = """<style>
.exam{font-family:'Times New Roman',Times,serif;font-size:1.05rem;line-height:1.55;color:#f4fafd;
  background:rgba(1,10,16,.62);padding:.15rem 1.3rem;margin:0;border-left:3px solid rgba(34,211,238,.55)}
.exam,.exam p,.exam div,.exam span,.exam li,.exam td,.exam th,.exam b,.exam strong,.exam em,.exam i,.exam u,.exam sub,.exam sup,.exam h1,.exam h2,.exam h3{color:#f4fafd!important;-webkit-text-fill-color:#f4fafd}
.exam p{margin:.3em 0}.exam table{border-collapse:collapse;margin:.5em 0;max-width:100%}
.exam td,.exam th{border:1px solid rgba(200,232,244,.6);padding:4px 8px;vertical-align:top}
.exam img{max-width:100%;height:auto;background:#fff;border-radius:6px;padding:3px}
"""
_EXAM_CSS += _FMT_RULES + "</style>"


_EXAM2_CSS = """<style>
/* Giao diện làm bài theo kiểu thi V-SAT trên máy tính: thanh tiêu đề xanh đậm, nền xám xanh nhạt, thẻ câu hỏi phẳng, bảng danh sách câu hỏi, nút Nộp bài xanh lá */
:is(div[data-testid="stForm"]:has(.exam-mark),div[class*="st-key-vsatwrap_"]){background:#eef3f9!important;border:1px solid #c5d3e3!important;border-radius:10px!important;padding:0 1rem 1.1rem!important;overflow:hidden;box-shadow:none}
:is(div[data-testid="stForm"]:has(.exam-mark),div[class*="st-key-vsatwrap_"]) .eh{margin:0 -1rem 1rem;padding:.7rem 1.1rem .6rem;background:#0b5394;border-radius:0;color:#fff;font-family:inherit!important}
.eh .eh-top{display:flex;align-items:center;gap:.8rem;flex-wrap:wrap}
.eh .eh-l{flex:1 1 14rem;min-width:0}
.eh .eh-t{display:block;font-family:inherit!important;font-size:1.05rem;font-weight:700;letter-spacing:0;font-synthesis:none;color:#fff!important;line-height:1.25;text-transform:uppercase}
.eh .eh-sub{display:block;font-family:inherit!important;font-size:.86rem;color:#d6e4f5!important;margin-top:.1rem}
.eh .eh-pill{flex:0 0 auto;border-radius:8px;padding:.3rem .9rem;font-size:.95rem;font-weight:700;color:#0b5394!important;background:#fff;white-space:nowrap}
.eh .eh-pill b{color:#0b5394!important;font-size:1.05rem}
.eh .eh-bar{margin:.55rem 0 0;height:5px;border-radius:3px;background:rgba(255,255,255,.28);overflow:hidden}
.eh .eh-bar i{display:block;height:100%;width:0;border-radius:3px;background:#34d399;transition:width .35s}
.eh .eh-pal{margin:.6rem -1.1rem -.6rem;padding:.5rem 1.1rem .45rem;background:#123a6b}
.eh .eh-pal b{display:block;font-size:.82rem;font-weight:700;color:#d6e4f5!important;margin-bottom:.25rem}
.eh .eh-nav{display:flex;flex-wrap:wrap;gap:4px}
.eh .eh-nav span{display:inline-flex;align-items:center;justify-content:center;min-width:2.1rem;height:2.1rem;padding:0 .3rem;border-radius:6px;border:1px solid #cbd5e1;background:#fff;color:#1f2d3d!important;font-size:.9rem;font-weight:700;cursor:pointer;user-select:none}
.eh .eh-nav span.done{background:#0b5394;border-color:#7fb0e6;color:#fff!important}
.eh .eh-nav span:hover{border-color:#fbbf24;box-shadow:0 0 0 2px rgba(251,191,36,.55)}
:is(div[data-testid="stForm"]:has(.exam-mark),div[class*="st-key-vsatwrap_"]) .exam{background:transparent!important;border:0!important;border-radius:0!important;box-shadow:none!important;
  padding:.15rem .3rem!important;margin:.3rem 0!important;font-size:1.12rem;line-height:1.6;text-align:left}
:is(div[data-testid="stForm"]:has(.exam-mark),div[class*="st-key-vsatwrap_"]) .exam,:is(div[data-testid="stForm"]:has(.exam-mark),div[class*="st-key-vsatwrap_"]) .exam *{color:#1f2d3d!important;-webkit-text-fill-color:#1f2d3d!important}
:is(div[data-testid="stForm"]:has(.exam-mark),div[class*="st-key-vsatwrap_"]) .exam td,:is(div[data-testid="stForm"]:has(.exam-mark),div[class*="st-key-vsatwrap_"]) .exam th{border-color:#cbd5e1!important}
:is(div[data-testid="stForm"]:has(.exam-mark),div[class*="st-key-vsatwrap_"]) .exam.stmt{background:transparent!important;border:0!important;box-shadow:none!important;padding:.1rem .3rem!important;margin:.15rem 0!important}
:is(div[data-testid="stForm"]:has(.exam-mark),div[class*="st-key-vsatwrap_"]) .exam.opts table{border-collapse:separate!important;border-spacing:.5rem 0!important;border:0!important;width:100%}
:is(div[data-testid="stForm"]:has(.exam-mark),div[class*="st-key-vsatwrap_"]) .exam.opts td,:is(div[data-testid="stForm"]:has(.exam-mark),div[class*="st-key-vsatwrap_"]) .exam.opts th{border:0!important;padding:.25rem .5rem!important}
.exam .qb{display:inline-block;background:#0b5394;color:#fff!important;-webkit-text-fill-color:#fff!important;border-radius:6px;padding:.1rem .7rem;margin-right:.5rem;font-weight:700;font-size:1rem;font-family:Inter,Arial,sans-serif}
:is(div[data-testid="stForm"]:has(.exam-mark),div[class*="st-key-vsatwrap_"]) .exam .qb{color:#fff!important;-webkit-text-fill-color:#fff!important}
:is(div[data-testid="stForm"]:has(.exam-mark),div[class*="st-key-vsatwrap_"]) [data-testid="stRadio"] > label,:is(div[data-testid="stForm"]:has(.exam-mark),div[class*="st-key-vsatwrap_"]) [data-testid="stRadio"] > label *,
:is(div[data-testid="stForm"]:has(.exam-mark),div[class*="st-key-vsatwrap_"]) [data-testid="stTextInput"] > label,:is(div[data-testid="stForm"]:has(.exam-mark),div[class*="st-key-vsatwrap_"]) [data-testid="stTextInput"] > label *,
:is(div[data-testid="stForm"]:has(.exam-mark),div[class*="st-key-vsatwrap_"]) [data-testid="stTextArea"] > label *{color:#1f2d3d!important;font-weight:700}
:is(div[data-testid="stForm"]:has(.exam-mark),div[class*="st-key-vsatwrap_"]) [data-testid="stRadio"] [role="radiogroup"]{display:flex!important;flex-direction:row!important;flex-wrap:wrap;gap:.45rem;width:100%;align-items:flex-start!important;align-content:flex-start}
:is(div[data-testid="stForm"]:has(.exam-mark),div[class*="st-key-vsatwrap_"]) [data-testid="stRadio"] :is(label[data-baseweb="radio"],[data-testid="stRadioOption"]){flex:1 1 3.6rem;min-width:0;height:auto!important;min-height:0!important;max-height:4.2rem;align-self:flex-start;display:flex;align-items:center;margin:0!important;padding:.5rem .8rem!important;
  background:#fff!important;border:1px solid #cbd5e1!important;border-radius:8px!important;justify-content:center;cursor:pointer;transition:.12s}
:is(div[data-testid="stForm"]:has(.exam-mark),div[class*="st-key-vsatwrap_"]) [data-testid="stRadio"] :is(label[data-baseweb="radio"],[data-testid="stRadioOption"]):hover{background:#f1f6fd!important;border-color:#0b5394!important}
:is(div[data-testid="stForm"]:has(.exam-mark),div[class*="st-key-vsatwrap_"]) [data-testid="stRadio"] :is(label[data-baseweb="radio"]:has(input:checked),[data-testid="stRadioOption"][data-selected="true"]){background:#dbeafe!important;border-color:#0b5394!important;box-shadow:0 0 0 2px rgba(11,83,148,.25)}
:is(div[data-testid="stForm"]:has(.exam-mark),div[class*="st-key-vsatwrap_"]) [data-testid="stRadio"] :is(label[data-baseweb="radio"],[data-testid="stRadioOption"]) p{font-size:1.15rem!important;font-weight:700!important;color:#0b3a68!important;margin:0!important;line-height:1.2!important}
:is(div[data-testid="stForm"]:has(.exam-mark),div[class*="st-key-vsatwrap_"]) [data-testid="stRadio"] [data-testid="stRadioOption"] > div{height:auto!important;min-height:0!important;margin:0!important;padding:0!important;gap:.5rem}
:is(div[data-testid="stForm"]:has(.exam-mark),div[class*="st-key-vsatwrap_"]) [data-testid="stRadio"] label[data-baseweb="radio"] > div:first-child,:is(div[data-testid="stForm"]:has(.exam-mark),div[class*="st-key-vsatwrap_"]) [data-testid="stRadio"] [data-testid="stRadioOption"] > div > div:first-child{border-color:#94a3b8!important;background-color:#fff!important}
:is(div[data-testid="stForm"]:has(.exam-mark),div[class*="st-key-vsatwrap_"]) [data-testid="stRadio"] label[data-baseweb="radio"]:has(input:checked) > div:first-child,:is(div[data-testid="stForm"]:has(.exam-mark),div[class*="st-key-vsatwrap_"]) [data-testid="stRadio"] [data-testid="stRadioOption"][data-selected="true"] > div > div:first-child{background-color:#0b5394!important;border-color:#0b5394!important}
:is(div[data-testid="stForm"]:has(.exam-mark),div[class*="st-key-vsatwrap_"]) div[class*="st-key-qc_"]{background:#fff;border:1px solid #d5dfeb;border-radius:10px;padding:.9rem 1.05rem 1rem;margin:.7rem 0;box-shadow:none;gap:.5rem;scroll-margin-top:4rem}
:is(div[data-testid="stForm"]:has(.exam-mark),div[class*="st-key-vsatwrap_"]) div[class*="st-key-qc_"] .exam{background:transparent!important;border:0!important;box-shadow:none!important;border-radius:0!important;padding:.1rem 0!important;margin:.15rem 0!important}
:is(div[data-testid="stForm"]:has(.exam-mark),div[class*="st-key-vsatwrap_"]) div[class*="st-key-qc_"] .exam.stmt{background:transparent!important;border-radius:0!important;padding:.1rem 0!important;margin:.15rem 0!important}
:is(div[data-testid="stForm"]:has(.exam-mark),div[class*="st-key-vsatwrap_"]) input[type="text"],:is(div[data-testid="stForm"]:has(.exam-mark),div[class*="st-key-vsatwrap_"]) textarea{background:#fff!important;color:#1f2d3d!important;-webkit-text-fill-color:#1f2d3d!important;
  border:1px solid #cbd5e1!important;border-radius:7px!important;font-size:1.05rem!important;font-weight:600}
:is(div[data-testid="stForm"]:has(.exam-mark),div[class*="st-key-vsatwrap_"]) [data-baseweb="input"],:is(div[data-testid="stForm"]:has(.exam-mark),div[class*="st-key-vsatwrap_"]) [data-baseweb="textarea"]{background:#fff!important;border-radius:7px!important}
:is(div[data-testid="stForm"]:has(.exam-mark),div[class*="st-key-vsatwrap_"]) button[kind="primaryFormSubmit"]{background:#10b981!important;color:#fff!important;border:0!important;border-radius:8px!important;padding:.7rem 2.2rem!important;font-size:1.1rem!important;font-weight:700!important;box-shadow:none}
:is(div[data-testid="stForm"]:has(.exam-mark),div[class*="st-key-vsatwrap_"]) button[kind="primaryFormSubmit"]:hover{background:#059669!important}
:is(div[data-testid="stForm"]:has(.exam-mark),div[class*="st-key-vsatwrap_"]) button[kind="primaryFormSubmit"] p{color:#fff!important;font-size:1.1rem!important;font-weight:700!important}
:is(div[data-testid="stForm"]:has(.exam-mark),div[class*="st-key-vsatwrap_"]) [data-testid="stCaptionContainer"],:is(div[data-testid="stForm"]:has(.exam-mark),div[class*="st-key-vsatwrap_"]) [data-testid="stCaptionContainer"] *{color:#475569!important}
:is(div[data-testid="stForm"]:has(.exam-mark),div[class*="st-key-vsatwrap_"]) [data-testid="stMarkdownContainer"] > p,:is(div[data-testid="stForm"]:has(.exam-mark),div[class*="st-key-vsatwrap_"]) [data-testid="stMarkdownContainer"] strong{color:#1f2d3d!important}
/* nút bấm thường (Câu tiếp / Nộp bài) trong khung từng câu: xanh lá như nút Nộp bài của V-SAT */
:is(div[data-testid="stForm"]:has(.exam-mark),div[class*="st-key-vsatwrap_"]) button[kind="primary"]{background:#10b981!important;color:#fff!important;border:0!important;border-radius:8px!important;padding:.6rem 1.8rem!important;font-weight:700!important;box-shadow:none}
:is(div[data-testid="stForm"]:has(.exam-mark),div[class*="st-key-vsatwrap_"]) button[kind="primary"]:hover{background:#059669!important}
:is(div[data-testid="stForm"]:has(.exam-mark),div[class*="st-key-vsatwrap_"]) button[kind="primary"] p{color:#fff!important;font-size:1.05rem!important;font-weight:700!important}
:is(div[data-testid="stForm"]:has(.exam-mark),div[class*="st-key-vsatwrap_"]) [data-testid="stRadio"] [data-testid="stWidgetLabel"] p{color:#1f2d3d!important;font-weight:700!important;font-size:1.08rem!important}
</style>"""


_UNI_CSS = """<style>
/* Khung làm bài thống nhất: thẻ nền trắng, chữ tối, mọi dạng câu */
div[data-testid="stForm"]:has(.exm-mark):has(.exm-mark){background:#FFFFFF!important;border:1px solid #E2E8F0!important;border-radius:12px!important;padding:18px 20px!important;color:#1E293B!important}
div[data-testid="stForm"]:has(.exm-mark):has(.exm-mark) :is(p,li,label,h1,h2,h3,h4,h5,h6,b,strong,td,th,small,
  [data-testid="stMarkdownContainer"],[data-testid="stWidgetLabel"],[data-testid="stCaptionContainer"],[data-baseweb="radio"] div,.stRadio label span):not(.eh *):not(.exm-head *):not(.exm-step *){color:#1E293B!important;opacity:1!important}
div[data-testid="stForm"]:has(.exm-mark):has(.exm-mark) [data-testid="stCaptionContainer"] *{color:#475569!important}
div[data-testid="stForm"]:has(.exm-mark):has(.exm-mark) .eh .eh-t{color:#fff!important}
div[data-testid="stForm"]:has(.exm-mark):has(.exm-mark) .eh .eh-sub,div[data-testid="stForm"]:has(.exm-mark):has(.exm-mark) .eh .eh-pal b{color:#d6e4f5!important}
div[data-testid="stForm"]:has(.exm-mark):has(.exm-mark) .eh .eh-pill,div[data-testid="stForm"]:has(.exm-mark):has(.exm-mark) .eh .eh-pill b{color:#0b5394!important}
div[data-testid="stForm"]:has(.exm-mark):has(.exm-mark) .eh{color:#fff}
div[data-testid="stForm"]:has(.exm-mark):has(.exm-mark) :is(input,textarea),
div[data-testid="stForm"]:has(.exm-mark):has(.exm-mark) :is([data-baseweb="input"],[data-baseweb="base-input"],[data-baseweb="textarea"],[data-baseweb="select"]>div){background:#FFFFFF!important;color:#1E293B!important;-webkit-text-fill-color:#1E293B!important;border-color:#CBD5E1!important}
div[data-testid="stForm"]:has(.exm-mark):has(.exm-mark) :is(input,textarea)::placeholder{color:#94A3B8!important;-webkit-text-fill-color:#94A3B8!important}
div[data-testid="stForm"]:has(.exm-mark):has(.exm-mark) [data-testid="stFileUploaderDropzone"]{background:#EFF6FF!important;border:2px dashed #3B82F6!important;border-radius:12px!important;color:#1E293B!important}
div[data-testid="stForm"]:has(.exm-mark):has(.exm-mark) [data-testid="stFileUploaderDropzone"] :is(span,small,div,p){color:#334155!important}
div[data-testid="stForm"]:has(.exm-mark):has(.exm-mark) [data-testid="stFileUploaderDropzone"] button{background:#2563EB!important;color:#FFFFFF!important;border:0!important;border-radius:10px!important;box-shadow:none!important}
div[data-testid="stForm"]:has(.exm-mark):has(.exm-mark) [data-testid="stFileUploaderDropzone"] button *{color:#FFFFFF!important}
div[data-testid="stForm"]:has(.exm-mark):has(.exm-mark) [data-testid="stFileUploaderFile"] *{color:#1E293B!important}
div[data-testid="stForm"]:has(.exm-mark):has(.exm-mark) [data-testid="stBaseButton-secondaryFormSubmit"],div[data-testid="stForm"]:has(.exm-mark):has(.exm-mark) [data-testid="stBaseButton-primaryFormSubmit"]{color:#fff!important}
div[data-testid="stForm"]:has(.exm-mark):has(.exm-mark) [data-testid="stBaseButton-primaryFormSubmit"] *{color:#fff!important}
.exm-head{display:flex;align-items:center;gap:14px;background:#E0F2FE;border-radius:10px;padding:10px 18px;margin:0 0 12px;color:#0F172A!important;font-weight:800;font-size:1.25rem;text-transform:uppercase;letter-spacing:.01em}
.exm-head svg{flex:none;width:44px;height:32px}
.exm-head *{color:#0F172A!important}
.exm-step{display:flex;align-items:center;gap:12px;color:#0F172A!important;font-weight:700;font-size:1.1rem;margin:14px 0 8px}
.exm-step span,.exm-step{color:#0F172A!important}
.exm-step b{flex:none;display:inline-flex;align-items:center;justify-content:center;width:1.8em;height:1.8em;border-radius:50%;background:#3B82F6;color:#fff!important;font-size:.95em}
.exm-th{display:grid;gap:12px;background:#E0F2FE;border:1px solid #BAE6FD;border-radius:10px 10px 0 0;padding:8px 12px;font-weight:700;color:#0F172A}
.exm-cell{color:#0F172A!important;font-weight:700;font-size:1.02rem}
[class*="st-key-tgrid"]{border:1px solid #E2E8F0;border-radius:10px;padding:4px 12px 10px;background:#FFFFFF}
[class*="st-key-tgrid"] [data-testid="stHorizontalBlock"]{border-bottom:1px solid #EEF2F7;padding:6px 0;align-items:center}
[class*="st-key-tgrid"] [data-testid="stFileUploaderDropzone"]{padding:6px 10px!important;min-height:0!important;flex-direction:row!important;gap:10px}
[class*="st-key-tgrid"] [data-testid="stFileUploaderDropzoneInstructions"]{display:none!important}
[class*="st-key-tgrid"] [data-testid="stFileUploaderDropzone"]>span,[class*="st-key-tgrid"] [data-testid="stFileUploaderDropzone"] button{min-width:0!important}
[class*="st-key-qc_"] [data-testid="stHorizontalBlock"]{align-items:center}
.ws-head{background:#E0F2FE!important;color:#0F172A!important}
.ws-step b{background:#3B82F6!important}
</style>"""
_UNI_CSS = re.sub(r"\s*\n\s*", "", _UNI_CSS)          # một dòng liền: markdown không phá được dấu * trong CSS
_UP_ICON = ('<svg viewBox="0 0 56 40"><path d="M14 38a13 13 0 0 1-2-26 17 17 0 0 1 32-1 13.500 13.500 0 0 1-1 27z" fill="#3B82F6"/>'
            '<path d="M28 31V17M22 22l6-6 6 6" stroke="#fff" stroke-width="3.500" fill="none" stroke-linecap="round" stroke-linejoin="round"/></svg>')


def _exm_head(title):
    st.markdown(_UNI_CSS, unsafe_allow_html=True)
    st.markdown('<span class="exm-mark"></span>' + f'<div class="exm-head">{_UP_ICON}<span>NỘP {html.escape(str(title or "bài tập").upper())}</span></div>',
                unsafe_allow_html=True)


def _exm_step(k, text):
    st.markdown(f'<div class="exm-step"><b>{k}</b><span>{html.escape(text)}</span></div>', unsafe_allow_html=True)


def _exam_head(is_test, total, title="", who=""):
    """Thanh tiêu đề xanh đậm kiểu thi V-SAT: tên kỳ thi, môn, thí sinh, số ô đã làm, thanh tiến độ và bảng danh sách câu hỏi.
    Số liệu và bảng câu hỏi do script _EXAM_PROGRESS_JS cập nhật theo các ô đã làm."""
    head_t = str(title).strip() if title and str(title).strip() else (tx("BÀI KIỂM TRA", "TEST") if is_test else tx("BÀI LUYỆN TẬP", "PRACTICE"))
    sub = [tx("Môn: Hóa học", "Subject: Chemistry")]
    if who:
        sub.append(tx("Thí sinh: ", "Candidate: ") + html.escape(str(who)))
    return (f'<span class="exam-mark"></span><div class="eh"><div class="eh-top"><div class="eh-l"><b class="eh-t">{html.escape(head_t)}</b>'
            f'<span class="eh-sub">{" · ".join(sub)}</span></div>'
            f'<span class="eh-pill">{html.escape(tx("Đã làm", "Done"))} <b class="eh-done">0</b> / <b class="eh-tot">{int(total)}</b></span></div>'
            f'<div class="eh-bar"><i></i></div>'
            f'<div class="eh-pal"><b>{html.escape(tx("Danh sách câu hỏi", "Question list"))}</b><div class="eh-nav"></div></div></div>')


def _micro_head(is_test, cur, total, title="", who="", done_mode=False):
    """Thanh tiêu đề xanh đậm kiểu V-SAT cho chế độ từng câu (Câu x / n) và bài quiz; không có bảng danh sách vì không quay lại được."""
    head_t = str(title).strip() if title and str(title).strip() else (tx("BÀI KIỂM TRA", "TEST") if is_test else tx("BÀI LUYỆN TẬP", "PRACTICE"))
    sub = [tx("Môn: Hóa học", "Subject: Chemistry")]
    if who:
        sub.append(tx("Thí sinh: ", "Candidate: ") + html.escape(str(who)))
    total = max(int(total), 1)
    pill = (tx("Đã làm", "Done") + f" <b>{int(cur)}</b> / <b>{total}</b>") if done_mode else (tx("Câu", "Question") + f" <b>{int(cur)}</b> / <b>{total}</b>")
    pct = round(100 * (int(cur) if done_mode else max(int(cur) - 1, 0)) / total)
    return (f'<div class="eh"><div class="eh-top"><div class="eh-l"><b class="eh-t">{html.escape(head_t)}</b>'
            f'<span class="eh-sub">{" · ".join(sub)}</span></div><span class="eh-pill">{pill}</span></div>'
            f'<div class="eh-bar"><i style="width:{pct}%"></i></div></div>')


_EXAM_PROGRESS_JS = """<script>
(function(){var P=window.parent.document;
function chk(r){return !!r.querySelector('input:checked,[data-selected="true"]')}
function upd(){var f=[].slice.call(P.querySelectorAll('[data-testid="stForm"]')).filter(function(x){return x.querySelector('.exam-mark')})[0];if(!f)return;
 var tot=0,done=0;
 f.querySelectorAll('[data-testid="stRadio"]').forEach(function(r){tot++;if(chk(r))done++;});
 f.querySelectorAll('[data-testid="stTextInput"] input').forEach(function(i){tot++;if((i.value||'').trim())done++;});
 var a=f.querySelector('.eh-done'),b=f.querySelector('.eh-tot'),bar=f.querySelector('.eh-bar i');
 if(a)a.textContent=done;if(b)b.textContent=tot;if(bar)bar.style.width=(tot?Math.round(100*done/tot):0)+'%';
 // bảng danh sách câu hỏi: mỗi thẻ câu hỏi một ô, xanh đậm khi đã làm đủ, bấm để nhảy tới câu
 var nav=f.querySelector('.eh-nav');if(!nav)return;
 var qs=[].slice.call(f.querySelectorAll('div[class*="st-key-qc_"]'));
 if(!qs.length){qs=[].slice.call(f.querySelectorAll('[data-testid="stRadio"],[data-testid="stTextInput"]'));}
 if(nav.children.length!==qs.length){nav.innerHTML='';qs.forEach(function(q,i){var s=P.createElement('span');s.setAttribute('role','button');
   var m=(q.querySelector('.qb')||{}).textContent||'';m=(m.match(/\\d+/)||[i+1])[0];s.textContent=m;
   s.addEventListener('click',function(e){e.preventDefault();e.stopPropagation();var t=qs[i];if(t&&t.scrollIntoView)t.scrollIntoView({behavior:'smooth',block:'start'});});nav.appendChild(s);});}
 qs.forEach(function(q,i){var s=nav.children[i];if(!s)return;var g=[].slice.call(q.querySelectorAll('[data-testid="stRadio"]')),t=[].slice.call(q.querySelectorAll('[data-testid="stTextInput"] input'));
   var ok=(g.length+t.length)>0&&g.every(chk)&&t.every(function(x){return (x.value||'').trim()});
   if(q.matches&&q.matches('[data-testid="stRadio"]'))ok=chk(q);else if(q.matches&&q.matches('[data-testid="stTextInput"]')){var x=q.querySelector('input');ok=!!(x&&(x.value||'').trim());}
   s.classList.toggle('done',ok);});}
setInterval(upd,500);upd();
try{P.addEventListener('change',upd,true);P.addEventListener('click',function(){setTimeout(upd,120)},true);P.addEventListener('input',upd,true);}catch(e){}
})();
</script>"""


def _decorate_exam(h, num=None):
    """Gắn huy hiệu xanh cho "Câu N." ở đầu khối, và đánh dấu khối ý a) b) c) d) để tô nền xanh nhạt."""
    cls = "exam"
    m = re.search(r"(Câu\s*\d+\s*[.:])", h)
    if m and not _plain(h[:m.start()]).strip():
        h = h[:m.start()] + f'<span class="qb">{(f"Câu {num}." if num else m.group(1))}</span>' + h[m.end():]
    elif re.match(r"\s*(?:<[^>]+>)*\s*[a-d]\)", h):
        cls += " stmt"
    if "<table" in h and len(set(re.findall(r"<t[dh][^>]*>\s*(?:<[^>]+>)*\s*([A-D])\s*[.)]", h))) >= 3:
        cls += " opts"               # bảng đáp án A. B. C. D.: bỏ đường kẻ khung
    return cls, h


def _show_html(h, num=None):
    cls, h = _decorate_exam(h, num)
    if hasattr(st, "html"):
        st.html(f'<div class="{cls}">{h}</div>')
    else:
        st.markdown(f'<div class="{cls}">{h}</div>', unsafe_allow_html=True)


def _student_blocks(blocks):
    """Bản đề cho học sinh: cắt phần đáp án nếu còn sót, bỏ dòng 'Đáp án: …', bỏ dấu in đậm ở đáp án A–D và chữ (Đúng)/(Sai) sau ý."""
    out, seen = [], 0
    for b in blocks:
        t = _plain(b)
        if re.match(r"Câu\s+\d+\s*[.:]", t):
            seen += 1
        if seen >= 1 and cr.KEY_MARK.match(t) and len(t) <= 100 and not re.search(r"[:：]\s*(?:[A-D]\b|[-\d])", t):
            break
        if re.match(r"(?i)\s*(Đáp\s*án|ĐA)\s*[:：]", t):
            continue
        if re.match(r"[A-D]\s*[.)]", t):
            b = re.sub(r"</?(?:strong|em|u)>", "", b)
        if re.match(r"[a-d]\s*[).]", t):
            b = re.sub(r"\s*[(\[→:\-–]\s*(?:Đúng|Sai)\s*[)\]]?\s*\.?(?=\s*</p>)", "", b)
        out.append(b)
    return out


def _exam_blocks(au, atts):
    """Các khối HTML của đề (file .docx đầu tiên giáo viên đính kèm), đọc một lần rồi giữ trong phiên."""
    for m in atts:
        if cr.ext_of(m["name"]) != "docx":
            continue
        ck = f"_exam_blocks2_{m['id']}"
        if ck not in st.session_state:
            try:
                st.session_state[ck] = tidy_exam(_html_blocks(_docx_body(cr.read_file(au, m["id"])[1])), student=True)
            except (OSError, cr.Denied):
                return None
        return st.session_state[ck] or None
    return None


def _review_ui(a, sh, plan, last, key):
    """Xem lại bài đã nộp: đề kèm lựa chọn của học sinh, ✅/❌ từng câu và đáp án đúng (nếu giáo viên cho xem)."""
    ans, det = last["answers"], last["detail"]
    LET = "abcdefgh"

    def slot(w):
        k, i = w[0], w[1]
        if k == "mc":
            g = (ans.get("mc") or [""] * (i + 1))[i] if i < len(ans.get("mc") or []) else ""
            ok = det.get("mc", [])[i] if i < len(det.get("mc", [])) else None
            extra = f" · {tx('đáp án đúng', 'correct')}: **{key['mc'][i]}**" if key and ok is False and i < len(key["mc"]) and key["mc"][i] else ""
            st.markdown(f"{'✅' if ok else '❌' if ok is False else '▫️'} " + tx(f"Câu {i + 1}: bạn chọn **{g or '—'}**", f"Q{i + 1}: you chose **{g or '—'}**") + extra)
        elif k == "tf":
            j = w[2]
            row = ans.get("tf", [])[i] if i < len(ans.get("tf", [])) else []
            g = row[j] if j < len(row) else None
            marks = det.get("tf", [])[i] if i < len(det.get("tf", [])) else None
            ok = marks[j] if marks and j < len(marks) else None
            gs = tx("Đúng", "True") if g else tx("Sai", "False") if g is False else "—"
            extra = ""
            if key and ok is False and i < len(key["tf"]) and j < len(key["tf"][i]):
                extra = f" · {tx('đáp án đúng', 'correct')}: **{tx('Đúng', 'True') if key['tf'][i][j] == 'Đ' else tx('Sai', 'False')}**"
            st.markdown(f"{'✅' if ok else '❌' if ok is False else '▫️'} " + tx(f"Câu {i + 1} ý {LET[j]}): bạn chọn **{gs}**", f"Q{i + 1} {LET[j]}): you chose **{gs}**") + extra)
        elif k == "tl":
            g = (ans.get("tl") or [])[i] if i < len(ans.get("tl") or []) else ""
            st.markdown("✍️ " + tx(f"Câu {i + 1} (tự luận, giáo viên chấm): bài làm của bạn", f"Q{i + 1} (essay, graded by your teacher): your answer"))
            st.text(g or "—")
            if key and i < len(key.get("tl", [])) and key["tl"][i]:
                st.caption(tx("Gợi ý của giáo viên: ", "Teacher's note: ") + key["tl"][i])
        else:
            g = (ans.get("sa") or [])[i] if i < len(ans.get("sa") or []) else ""
            ok = det.get("sa", [])[i] if i < len(det.get("sa", [])) else None
            extra = f" · {tx('đáp án đúng', 'correct')}: **{key['sa'][i]}**" if key and ok is False and i < len(key["sa"]) and key["sa"][i] else ""
            st.markdown(f"{'✅' if ok else '❌' if ok is False else '▫️'} " + tx(f"Câu {i + 1}: bạn trả lời **{g or '—'}**", f"Q{i + 1}: you answered **{g or '—'}**") + extra)

    if plan:
        st.markdown(_EXAM_CSS, unsafe_allow_html=True)
        for h, ws in plan:
            if h != _LEFT:
                _show_html(h)
            for w in ws:
                slot(w)
        return
    cols = st.columns(3)
    for i in range(min(len(sh["mc"]), len(det.get("mc", [])))):          # phần bị ẩn lúc làm bài (phiếu cũ thừa) thì không liệt kê
        with cols[i % 3]:
            slot(("mc", i))
    for i, items in enumerate(sh["tf"][:len(det.get("tf", []))]):
        for j in range(len(items)):
            slot(("tf", i, j))
    for i in range(min(len(sh["sa"]), len(det.get("sa", [])))):
        slot(("sa", i))
    for i in range(len(sh.get("tl", []))):
        slot(("tl", i))
    mk = det.get("match") or []
    if mk:
        try:
            names = [x[0] for x in _match_items(_exam_blocks(cur_auth(), cr.list_files(cur_auth(), a["id"], kind=cr.ATT)) or [])]
        except Exception:
            names = []
        st.markdown("**" + tx("Ghép cột", "Matching") + "**")
        for i, ok in enumerate(mk):
            g = (ans.get("match") or [])[i] if i < len(ans.get("match") or []) else ""
            nm = re.sub(r"^\s*\d+\s*[.)]\s*", "", names[i]) if i < len(names) else f"{i + 1}"
            right = key["match"][i] if key and ok is False and i < len(key.get("match", [])) and key["match"][i] else ""
            st.markdown(f"{'✅' if ok else '❌' if ok is False else '▫️'} {i + 1}. {nm} → **{g or '—'}**" + (f" · {tx('đáp án đúng', 'correct')}: **{right}**" if right else ""))


def _exam_timer(aid, remaining, top="3.2rem"):
    """Đồng hồ đếm ngược dính ở đầu trang; hết giờ tự bấm nút Nộp bài (làm bằng JavaScript trong khung nhúng)."""
    st.markdown(f'<style>.st-key-examtimer_{aid}{{position:sticky;top:{top};z-index:99;background:rgba(255,255,255,.95);padding:4px 0;border-radius:10px}}</style>',
                unsafe_allow_html=True)
    _l1, _l2 = json.dumps(tx("Còn lại", "Time left")), json.dumps(tx("Hết giờ, đang nộp bài…", "Time is up, submitting…"))
    with st.container(key=f"examtimer_{aid}"):
        components.html(f"""<div id="t" style="font:700 18px sans-serif;padding:8px 14px;border-radius:10px;display:inline-block"></div>
<script>
let left={int(max(0, remaining))},fired=false;const el=document.getElementById('t');
function fmt(s){{s=Math.max(0,s);return String(Math.floor(s/60)).padStart(2,'0')+':'+String(s%60).padStart(2,'0')}}
function auto(){{if(fired)return;fired=true;el.textContent='⏱️ '+{_l2};
  try{{const d=window.parent.document;if(d.activeElement)d.activeElement.blur();
  setTimeout(()=>{{const b=[...d.querySelectorAll('button')].find(x=>(x.innerText.toLowerCase().includes('nộp bài')||x.innerText.includes('Submit')));if(b)b.click();}},400);}}catch(e){{}}}}
function tick(){{el.textContent='⏱️ '+{_l1}+' '+fmt(left);el.style.background=left<=60?'#ffd9d9':'#e2f0f7';el.style.color=left<=60?'#a00':'#232e34';
  if(left<=0){{auto();return;}}left--;setTimeout(tick,1000);}}
tick();
</script>""", height=54)


def _exam_guard(aid, use_blur=True, label_text=None):
    """Chống gian lận: học sinh chuyển tab, thu nhỏ trình duyệt hoặc thoát khỏi trang thì tự bấm nút nộp bài (nút phụ ẩn trong phiếu)."""
    label = json.dumps(label_text or tx("Rời khỏi bài thi", "Left the exam"))
    components.html(f"""<script>
(function(){{
 const P=window.parent,D=P.document,LBL={label};let fired=false;
 function btn(){{return [...D.querySelectorAll('button')].find(b=>b.innerText.trim().includes(LBL));}}
 function hide(){{const b=btn();if(b){{const w=b.closest('[data-testid="stFormSubmitButton"]')||b.parentElement;w.style.display='none';}}}}
 hide();setInterval(hide,700);
 P.__examGrace=P.__examGrace||0;
 function grace(ms){{P.__examGrace=Date.now()+ms;}}
 function leave(){{if(fired)return;if(Date.now()<P.__examGrace)return;fired=true;const b=btn();if(!b)return;
   try{{if(D.activeElement)D.activeElement.blur();}}catch(e){{}}
   setTimeout(()=>b.click(),300);}}
 if(P.__examGuard){{D.removeEventListener('visibilitychange',P.__examGuard.v);P.removeEventListener('blur',P.__examGuard.b);D.removeEventListener('click',P.__examGuard.k,true);P.removeEventListener('focus',P.__examGuard.f);}}
 const k=(e)=>{{try{{if(e.target&&e.target.closest&&e.target.closest('[data-testid="stFileUploader"],[data-testid="stFileUploaderDropzone"],[data-testid="stCameraInput"]'))grace(90000);}}catch(_){{}}}};
 const f=()=>{{if(Date.now()<P.__examGrace)grace(4000);}};
 const v=()=>{{if(D.hidden)leave();}};
 const b=()=>{{if({str(bool(use_blur)).lower()})setTimeout(()=>{{if(!D.hasFocus())leave();}},500);}};
 D.addEventListener('visibilitychange',v);P.addEventListener('blur',b);D.addEventListener('click',k,true);P.addEventListener('focus',f);P.__examGuard={{v,b,k,f}};
}})();
</script>""", height=0)


def essay_upload_ui(aid):
    """Học sinh nộp bài tự luận bằng ảnh chụp bài viết tay hoặc file Word/PDF (dùng thay cho ô gõ hoặc kèm theo)."""
    st.markdown("**📎 " + tx("Nộp bài tự luận bằng ảnh / tệp", "Submit the essay part as a photo / file") + "**")
    st.caption(tx("Làm tự luận ra giấy rồi chụp ảnh, hoặc soạn file Word/PDF, rồi tải lên tại đây. Có thể dùng thay cho ô gõ bài hoặc nộp kèm. Chọn tệp rồi bấm Tải lên.",
                  "Write the essay on paper and take a photo, or make a Word/PDF file, then upload it here instead of (or besides) typing. Choose the file, then press Upload."))
    try:
        mine_f = cr.list_files(cur_auth(), aid, kind=cr.SUBF)
    except (OSError, cr.Denied):
        mine_f = []
    if mine_f:
        file_rows_ui(mine_f, f"esf_{aid}", can_delete=True)
    upload_ui(aid, cr.SUBF, f"esu_{aid}", tx("Chọn ảnh hoặc tệp bài tự luận (ảnh, PDF, Word…)", "Choose your essay photo or file (photo, PDF, Word…)"), True)


def _exam_viewer(au, atts):
    """Đề (PDF/ảnh/Word) hiện trong khung bên trái; dữ liệu giữ trong phiên để không đọc lại."""
    for m in atts:
        ck = f"_dl_{m['id']}"
        if ck not in st.session_state:
            try:
                st.session_state[ck] = cr.read_file(au, m["id"])[1]
            except (OSError, cr.Denied) as e:
                st.error(str(e) if isinstance(e, cr.Denied) else hs.last_error)
                continue
        if len(atts) > 1:
            st.caption("📎 " + m["name"])
        preview_ui(m, st.session_state[ck], flat=True)


_TB_UP = re.compile(r"cấu\s*tạo|ctct|cấu\s*trúc|hình|\bvẽ\b|sơ\s*đồ|đồ\s*thị|ảnh|tệp|file|bài\s*làm|lời\s*giải|structur|draw|diagram", re.I)
_TB_SKIP = re.compile(r"^\s*(stt|tt|số\s*tt|no\.?|#|câu|đề|đề\s*bài|bài\s*tập|nội\s*dung|yêu\s*cầu|chất|tên|hợp\s*chất|công\s*thức\s*phân\s*tử|cthh|cho\s*biết|question)\b", re.I)
_DRAW_CUE = re.compile(r"\bvẽ\b|viết\s+(?:các\s+)?(?:công\s*thức\s*cấu\s*tạo|ctct)|công\s*thức\s*cấu\s*tạo\s*(?:của|các|thu\s*gọn)|sơ\s*đồ|dựng\s*hình|phác\s*họa|draw", re.I)


def _blank_table(h):
    """Nhận diện bảng trong đề có cột để học sinh điền (mọi dạng bảng, mọi tiêu đề cột).
    Cột trống nào có tiêu đề kiểu 'công thức cấu tạo / hình / sơ đồ / ảnh / bài làm' -> ô tải ảnh; các cột trống còn lại ('Số đồng phân', 'Đáp án', 'Kết quả', 'Tên gọi', …) -> ô nhập.
    Trả về {"cols": [(chỉ số, tiêu đề, "up"|"typ")], "rows": [(nhãn, mô tả, {chỉ số: trống?})]} hoặc None."""
    if not h.lstrip().startswith("<table"):
        return None
    rows = [re.findall(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", tr, re.S | re.I) for tr in re.findall(r"<tr\b.*?</tr>", h, re.S | re.I)]
    rows = [r for r in rows if r]
    if len(rows) < 2:
        return None
    head = [_plain(c) for c in rows[0]]
    data = [r for r in rows[1:] if any(_plain(c) for c in r)]
    if not data or not any(head):
        return None
    cols = []
    for ci, t in enumerate(head):
        if _TB_SKIP.match(t) and not _TB_UP.search(t):
            continue
        cells = [r[ci] if ci < len(r) else "" for r in data]
        blanks = [not _plain(c) and "<img" not in c for c in cells]
        if blanks and sum(blanks) >= max(1, (len(blanks) + 1) // 2) and t:
            cols.append((ci, t, "up" if _TB_UP.search(t) else "typ"))
    if not cols:
        return None
    ci_set = {c[0] for c in cols}
    out = []
    for r in data:
        txt = [_plain(c) for k, c in enumerate(r) if k not in ci_set and _plain(c)]
        stt = txt[0] if txt and re.fullmatch(r"\d{1,3}[.)]?", txt[0]) else str(len(out) + 1)
        body = next((t for t in txt if not re.fullmatch(r"\d{1,3}[.)]?", t)), "")
        out.append((stt.rstrip(".)"), (body[:70] + "…") if len(body) > 70 else body,
                    {ci: (ci >= len(r) or (not _plain(r[ci]) and "<img" not in r[ci])) for ci, _, _ in cols}))
    return {"cols": cols, "rows": out}


def _table_need(blocks):
    """Số ô học sinh phải GÕ trong các bảng có cột trống của đề (cột tải ảnh không tính): phiếu đáp án nên khai đúng số câu này."""
    n = 0
    for h in blocks or []:
        bi = _blank_table(h)
        if bi:
            n += sum(1 for r in bi["rows"] for ci, _n, k in bi["cols"] if k == "typ" and r[2].get(ci))
    return n


_BLANK_LINE = re.compile(r"^[\s.…_·\-–]{6,}$")
_HEAD_LINE = re.compile(r"(?i)\b(họ\s*(và)?\s*tên|lớp|trường|ngày|điểm|sbd|số\s*báo\s*danh|mã\s*đề|thời\s*gian|giáo\s*viên|nhận\s*xét|chữ\s*ký|học\s*sinh|name|class|date|score)\b")
_BLANK_RUN = re.compile(r"(?:\.{3,}|…+|_{3,}|·{3,})")


def _blank_kind(h, prev=""):
    """Nhận diện dạng chỗ trống trong một khối đề: 'line' (cả dòng chấm ……, học sinh điền bài làm), 'inline' (có chỗ ……  giữa câu),
    'draw' (câu yêu cầu vẽ / viết công thức cấu tạo -> tải ảnh). Trả về (loại, số chỗ trống)."""
    t = _plain(h)
    if not t or h.lstrip().startswith("<table"):
        return None, 0
    if _HEAD_LINE.search(t):                         # dòng đầu đề (họ tên, lớp, điểm…) không phải câu hỏi
        return None, 0
    if _BLANK_LINE.match(t):
        if not (_Q_START.match(prev) or re.search(r"→|->|=|:\s*$|\?\s*$", prev) or _DRAW_CUE.search(prev)):
            return None, 0                           # dòng chấm không đứng sau một câu hỏi: bỏ qua
        return ("draw" if _DRAW_CUE.search(prev) else "line"), 1
    runs = len(_BLANK_RUN.findall(t))
    if runs and (_Q_START.match(t) or _DRAW_CUE.search(t) or re.search(r"(?i)điền|hoàn thành|chỗ trống|viết", t)):
        return ("draw" if _DRAW_CUE.search(t) else "inline"), min(runs, 6)
    return None, 0



_MATCH_A = re.compile(r"^\s*(?:cột\s*)?a\b", re.I)
_MATCH_B = re.compile(r"^\s*(?:cột\s*)?b\b", re.I)


def _match_table(h):
    """Bảng ghép nối 'Cột A | Cột B' (cả hai cột đều có chữ): trả về ([mục cột A], [mục cột B]) hoặc None."""
    if not h.lstrip().startswith("<table"):
        return None
    rows = [re.findall(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", tr, re.S | re.I) for tr in re.findall(r"<tr\b.*?</tr>", h, re.S | re.I)]
    rows = [r for r in rows if r]
    if len(rows) < 3:
        return None
    head = [_plain(c) for c in rows[0]]
    ia = next((i for i, t in enumerate(head) if _MATCH_A.match(t)), None)
    ib = next((i for i, t in enumerate(head) if _MATCH_B.match(t)), None)
    if ia is None or ib is None or ia == ib:
        return None
    A = [_plain(r[ia]) for r in rows[1:] if ia < len(r) and _plain(r[ia])]
    B = [_plain(r[ib]) for r in rows[1:] if ib < len(r) and _plain(r[ib])]
    return (A, B) if len(A) >= 2 and len(B) >= 2 else None



def _match_items(blocks):
    """Các mục ghép cột của đề theo thứ tự: [(mục Cột A, [các mục Cột B])]."""
    out = []
    for h in blocks or []:
        mt = _match_table(h)
        if mt:
            out += [(a_, mt[1]) for a_ in mt[0]]
    return out



def _parse_match_key(name, data, items):
    """Đọc file đáp án ghép cột (bảng 'STT/Dụng cụ | Đáp án' có chữ cái hoặc nội dung mục Cột B; hoặc dòng '1-d', '2. g'). Trả về danh sách đáp án theo thứ tự mục Cột A, [] nếu không đọc được."""
    if not items:
        return []
    ext = cr.ext_of(name)
    try:
        if ext == "docx":
            blocks = _html_blocks(_docx_body(data))
        elif ext == "txt":
            blocks = ["<p>" + html.escape(l) + "</p>" for l in data.decode("utf-8", "replace").splitlines()]
        else:
            return []
    except Exception:
        return []
    nrm = lambda t: re.sub(r"\s+", " ", re.sub(r"^\s*[a-zA-Z]\s*[.)]\s*", "", str(t))).strip().lower()
    pairs = {}                                         # số thứ tự mục A -> chữ/nội dung đáp án
    for h in blocks:
        if h.lstrip().startswith("<table"):
            for tr in re.findall(r"<tr\b.*?</tr>", h, re.S | re.I):
                cells = [_plain(c) for c in re.findall(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", tr, re.S | re.I)]
                m = re.match(r"\s*(\d+)\s*[.)]?", cells[0]) if cells else None
                if m and len(cells) >= 2 and cells[-1]:
                    pairs[int(m.group(1))] = cells[-1]
        else:
            for m in re.finditer(r"(?:^|[\s,;])(\d{1,2})\s*[-–:.)=]\s*([a-zA-Z])\b(?!\w)", _plain(h)):
                pairs.setdefault(int(m.group(1)), m.group(2))
    out = []
    for i, (a_, opts) in enumerate(items):
        got = pairs.get(i + 1)
        pick = ""
        if got:
            g = got.strip()
            pick = next((o for o in opts if nrm(o) == nrm(g) or o.strip().lower() == g.lower()), "")
            if not pick:
                lm = re.match(r"^([a-zA-Z])\s*(?:[.)]|$)", g)
                if lm:
                    pick = next((o for o in opts if re.match(r"^\s*" + lm.group(1) + r"\s*[.)]", o, re.I)), "")
        out.append(pick)
    return out if any(out) else []


def _docx_blocks_for_sheet(data):
    return tidy_exam(_html_blocks(_docx_body(data)), student=True)


def exam_submit_kinds(blocks):
    """Tóm tắt cho giáo viên: đề có bao nhiêu chỗ điền khuyết / câu vẽ / bảng trống để báo cách học sinh nộp."""
    out = {"fill": 0, "draw": 0, "table": 0}
    prev = ""
    for h in blocks or []:
        if _match_table(h):
            out["match"] = out.get("match", 0) + 1
        elif _blank_table(h):
            out["table"] += 1
        k, c = _blank_kind(h, prev)
        if k in ("line", "inline"):
            out["fill"] += c
        elif k == "draw":
            out["draw"] += 1
        if _plain(h) and not _BLANK_LINE.match(_plain(h)):
            prev = _plain(h)
    return out


@st.cache_data(show_spinner=False, max_entries=20)
def _worksheet(data):
    return pb.parse(_html_blocks(_docx_body(data)))


def _worksheet_of(au, atts, sh):
    """Phiếu bảng của bài (nếu đề .docx là phiếu bảng và phiếu đáp án khớp đúng số dòng)."""
    if not sh or sh["mc"] or sh["tf"] or sh.get("tl"):
        return None
    for m in atts:
        if cr.ext_of(m["name"]) == "docx":
            ck = f"_ws_{m['id']}"
            if ck not in st.session_state:
                try:
                    st.session_state[ck] = _worksheet(cr.read_file(au, m["id"])[1])
                except (OSError, cr.Denied):
                    return None
            ws = st.session_state[ck]
            return ws if ws and ws["n"] == len(sh["sa"]) else None
    return None


_WS_KINDS = [("thơm|arom", "hợp chất thơm"), ("alkane|ankan", "ankan"), ("alkene|anken", "anken"), ("alkyne|ankin", "ankin"),
             ("alcohol|ancol", "ancol"), ("aldehyde|anđehit", "anđehit"), ("ketone|xeton", "xeton"), ("ester|este", "este"),
             ("amine|amin\\b", "amin"), ("acid|axit", "axit"), ("ether|\\bete\\b", "ete")]


def _ws_suggest(label):
    """Đáp án gợi ý cho câu đếm đồng phân: bộ máy liệt kê đếm (không dùng AI). Không chắc thì để trống."""
    fkey = pb.formula(label)
    kind = next((k for p, k in _WS_KINDS if re.search(r"\b(?:%s)" % p, _plain(label), re.I)), None)
    if not fkey or not kind:
        return ""
    try:
        res = iso_enumerate(fkey, True)
        if not res["ok"]:
            return ""
        n = 0
        for smi in res["smiles"]:
            m = Chem.MolFromSmiles(smi)
            if m and is_mono_open(m) and any(x.startswith(kind) for x in iso_labels(m)):
                n += 1
        return str(n) if n else ""
    except Exception:
        return ""


def _ws_key_editor(ws, prefix):
    """Giáo viên xem trước phiếu và duyệt đáp án từng dòng."""
    st.success(tx(f"✅ Nhận ra phiếu dạng bảng ({ws['n']} dòng): học sinh sẽ làm trên giao diện như xem trước bên dưới.",
                  f"✅ Table worksheet detected ({ws['n']} rows)."))
    with st.expander(tx("👀 Xem trước phiếu", "👀 Preview")):
        st.markdown(pb.CSS + pb.sheet_html(ws), unsafe_allow_html=True)
    st.markdown("**" + tx("Đáp án từng dòng (gợi ý do máy đếm, thầy cô kiểm tra lại; để trống = không chấm)", "Answer key per row (check the suggestions; blank = not graded)") + "**")
    cols, keys = st.columns(2), []
    for i, lab in enumerate(pb.labels(ws)):
        k = f"{prefix}_{i}_{abs(hash(lab)) % 10**6}"
        if k not in st.session_state:
            st.session_state[k] = _ws_suggest(lab)
        keys.append(cols[i % 2].text_input(f"{i + 1}. {pb.formula(lab) and _plain(lab) or _plain(lab)[:60]}", key=k, max_chars=60))
    show = st.checkbox(tx("Cho học sinh xem đáp án đúng sau khi nộp bài", "Show the key after submission"), value=False, key=f"{prefix}_show")
    return {"mc": [], "tf": [], "sa": keys, "tl": [], "show_key": show}


def _ws_review(au, aid, ws, last):
    det, key = last["detail"].get("sa", []), cr.sheet_review(au, aid)
    given = last["answers"].get("sa", [])
    rows = ""
    for i, lab in enumerate(pb.labels(ws)):
        ok = det[i] if i < len(det) else None
        mark = "" if ok is None else ("✅" if ok else "❌")
        rows += f"<tr><td>{i + 1}</td><td>{lab}</td><td>{html.escape(given[i] if i < len(given) else '')} {mark}</td>"
        rows += f"<td>{html.escape(key['sa'][i])}</td></tr>" if key else "</tr>"
    head = f"<tr><th>STT</th><th>Chất / nội dung</th><th>Em trả lời</th>{'<th>Đáp án</th>' if key else ''}</tr>"
    st.markdown(pb.CSS + f'<div class="ws-wrap"><table class="ws-t">{head}{rows}</table></div>', unsafe_allow_html=True)


def _ws_form(au, aid, n, ws, widget, ctct_files):
    """Phần làm bài theo mẫu: phiếu đề, thẻ nộp bài (1. tải tệp CTCT, 2. nhập số)."""
    st.markdown(_UNI_CSS, unsafe_allow_html=True)
    st.markdown(pb.CSS, unsafe_allow_html=True)
    st.markdown('<span class="exm-mark"></span>' + pb.sheet_html(ws, au.get("name", ""), au.get("cls", "")), unsafe_allow_html=True)
    with st.container(key=f"wscard_{aid}"):
        st.markdown(f'<div class="ws-head">{pb.CLOUD}NỘP {html.escape(ws["title"])}</div>', unsafe_allow_html=True)
        step = 1
        if ws["up"]:
            st.markdown('<div class="ws-step"><b>1</b>Tải file công thức cấu tạo (CTCT)</div>', unsafe_allow_html=True)
            ups = st.file_uploader("Tệp CTCT", label_visibility="collapsed", type=["jpg", "jpeg", "png", "pdf"],
                                   accept_multiple_files=True, key=f"wsf_{aid}_{n}")
            ctct_files += [("", f) for f in ups or []]
            step = 2
        st.markdown(f'<div class="ws-step"><b>{step}</b>Nhập {html.escape(ws["ans_name"].lower())}</div>', unsafe_allow_html=True)
        with st.container(key=f"wsrows_{aid}"):
            st.markdown(f'<div class="ws-th"><div>{"Chất" if all(pb.formula(x) for x in pb.labels(ws)) else "Nội dung"}</div><div>{html.escape(ws["ans_name"])}</div></div>', unsafe_allow_html=True)
            for i, lab in enumerate(pb.labels(ws)):
                c1, c2 = st.columns(2, vertical_alignment="center")
                c1.markdown(f"{i + 1}.&nbsp;&nbsp; {lab}", unsafe_allow_html=True)
                with c2:
                    widget(("sa", i))


def answer_sheet_ui(a, atts=(), side=None):
    """Học sinh làm bài: các ô chọn A–D, Đúng/Sai, nhập đáp án nằm ngay trong đề (nếu ghép được), không thì dùng phiếu rời. Chấm tự động."""
    au = cur_auth()
    try:
        sh = cr.get_sheet(au, a["id"])
        mine = cr.sheet_results(au, a["id"]) if sh else []
    except (OSError, cr.Denied) as e:
        st.error(str(e) if isinstance(e, cr.Denied) else hs.last_error)
        return
    if not sh:
        return
    if mine and not st.session_state.get(f"_redo_{a['id']}"):          # đang làm lại thì không hiện điểm lần trước
        last = mine[-1]
        det = last["detail"]
        wrong = {"mc": [i + 1 for i, v in enumerate(det.get("mc", [])) if v is False],
                 "tf": [i + 1 for i, v in enumerate(det.get("tf", [])) if v and not all(v)],
                 "sa": [i + 1 for i, v in enumerate(det.get("sa", [])) if v is False]}
        st.success((tx(f"Lần nộp gần nhất ({last['ts']}): **{last['score']:g}/{last['max']:g} điểm** · đã nộp {len(mine)} lần.",
                       f"Latest attempt ({last['ts']}): **{last['score']:g}/{last['max']:g}** · {len(mine)} attempt(s).") if last["max"]
                    else tx(f"Lần nộp gần nhất ({last['ts']}): đã nộp, chờ giáo viên chấm · đã nộp {len(mine)} lần.", f"Latest attempt ({last['ts']}): submitted, waiting for your teacher · {len(mine)} attempt(s)."))
                   + (tx(" Phần tự luận do giáo viên chấm riêng.", " Essays are graded separately by your teacher.") if sh.get("tl") and last["max"] else ""))
        names = {"mc": tx("Phần I", "Part I"), "tf": tx("Phần II", "Part II"), "sa": tx("Phần III", "Part III")}
        if not sh["mc"] and not sh["tf"] and not sh.get("tl") and any(cr.ext_of(m["name"]) == "docx" for m in atts) and _worksheet_of(au, atts, sh):
            names["sa"] = tx("Dòng", "Row")
        bad = [f"{names[k]}: " + ", ".join(map(str, v)) for k, v in wrong.items() if v]
        if bad:
            st.caption(tx("Câu cần xem lại — ", "Review these — ") + " · ".join(bad))
    n = len(mine)
    aid = a["id"]
    guard = a.get("cat") == cr.TEST or _opts_of(aid)["focus"]        # bài kiểm tra, hoặc bài luyện tập giáo viên bật "chế độ tập trung"
    mc, tf, sa, tl = {}, {}, {}, {}
    ess_files = []
    ws = _worksheet_of(au, atts, sh)

    def widget(w, bare=False):
        k = w[0]
        if k == "mc":
            mc[w[1]] = st.radio(tx(f"Câu {w[1] + 1}", f"Q{w[1] + 1}") if side is not None else tx(f"✅ Câu {w[1] + 1}: chọn đáp án", f"✅ Q{w[1] + 1}: choose"), list("ABCD"), index=None, horizontal=True, key=f"sm_{aid}_{n}_{w[1]}",
                                label_visibility="collapsed" if plan else "visible")
        elif k == "tf":
            v = st.radio(tx(f"Câu {w[1] + 1} ý {'abcdefgh'[w[2]]})", f"Q{w[1] + 1} {'abcdefgh'[w[2]]})") if side is not None else tx(f"✅ Câu {w[1] + 1} ý {'abcdefgh'[w[2]]})", f"✅ Q{w[1] + 1} {'abcdefgh'[w[2]]})"), [tx("Đúng", "True"), tx("Sai", "False")],
                         index=None, horizontal=True, key=f"st_{aid}_{n}_{w[1]}_{w[2]}", label_visibility="collapsed" if plan else "visible")
            tf[(w[1], w[2])] = None if v is None else v == tx("Đúng", "True")
        elif k == "tl":
            tl[w[1]] = st.text_area(tx(f"✍️ Bài làm câu {w[1] + 1} (tự luận, giáo viên chấm)", f"✍️ Your answer to Q{w[1] + 1} (essay, graded by your teacher)"), key=f"sl_{aid}_{n}_{w[1]}",
                                    height=170, max_chars=cr.TL_CHARS, placeholder=tx("Gõ bài làm vào đây.", "Type your answer here."))
            for _f in st.file_uploader(tx(f"📎 Hoặc tải ảnh chụp bài viết tay, PDF, Word… cho câu {w[1] + 1}", f"📎 Or upload a photo / PDF / Word for Q{w[1] + 1}"),
                                       type=sorted(cr.ALLOWED_EXT), accept_multiple_files=True, key=f"slf_{aid}_{n}_{w[1]}",
                                       help=tx(f"Tối đa {cr.MAX_FILE // 1000} KB mỗi tệp (ảnh png/jpg sẽ tự nén). Tệp được gửi khi em bấm Nộp bài.",
                                               f"Up to {cr.MAX_FILE // 1000} KB per file (png/jpg photos are auto-compressed). Files are sent when you press Submit.")) or []:
                ess_files.append((w[1], _f))
        else:
            sa[w[1]] = st.text_input(tx(f"Câu {w[1] + 1}", f"Q{w[1] + 1}") if side is not None else tx(f"✅ Câu {w[1] + 1}: đáp án", f"✅ Q{w[1] + 1}: answer"), key=f"ss_{aid}_{n}_{w[1]}", max_chars=60,
                                   placeholder=tx("Nhập đáp án của em", "Type your answer") if (plan or bare) else None, label_visibility="collapsed" if (plan or bare) else "visible")

    ctct_files = []

    def table_grid(info, sa_ids):
        """Bảng làm bài: mỗi dòng nằm ngang hàng STT | Tên chất | ô nhập (và ô tải ảnh nếu đề có cột vẽ/CTCT); không có nhãn thừa."""
        fill_state["tg"] = fill_state.get("tg", 0) + 1
        fill_state["step"] = fill_state.get("step", 0) + 1
        _exm_step(fill_state["step"], tx("Làm bài vào bảng: ", "Fill in the table: ") + ", ".join(c[1] for c in info["cols"]))
        spec = [0.6, 3] + [3 if k == "up" else 2 for _, _, k in info["cols"]]
        k_sa = 0
        with st.container(key=f"tgrid_{aid}_{n}_{fill_state['tg']}"):
            hc = st.columns(spec, vertical_alignment="center")
            for c_, t_ in zip(hc, ["STT", tx("Chất / nội dung", "Item")] + [c[1] for c in info["cols"]]):
                c_.markdown(f'<div class="exm-cell" style="background:#E0F2FE;border-radius:6px;padding:4px 8px">{html.escape(t_)}</div>', unsafe_allow_html=True)
            for r, (stt, body, blank) in enumerate(info["rows"]):
                parts = st.columns(spec, vertical_alignment="center")
                parts[0].markdown(f'<div class="exm-cell" style="text-align:center">{html.escape(stt)}</div>', unsafe_allow_html=True)
                parts[1].markdown(f'<div class="exm-cell">{html.escape(body) if body else "&nbsp;"}</div>', unsafe_allow_html=True)
                for q, (ci, name, kind) in enumerate(info["cols"]):
                    if not blank.get(ci):
                        continue
                    with parts[q + 2]:
                        if kind == "up":
                            f_ = st.file_uploader(f"{name} (dòng {stt})", type=["png", "jpg", "jpeg"], key=f"ctf_{aid}_{n}_{r}_{ci}", label_visibility="collapsed")
                            if f_:
                                ctct_files.append((f"Dòng {stt} - {name}", f_))
                        elif k_sa < len(sa_ids):
                            tb_rows[sa_ids[k_sa]] = stt
                            widget(("sa", sa_ids[k_sa]), bare=True)
                            k_sa += 1
                        else:
                            v_ = st.text_input(name, key=f"ctn_{aid}_{n}_{r}_{ci}", max_chars=60, placeholder=name + tx(" (không chấm)", " (not graded)"), label_visibility="collapsed",
                                               help=tx("Phiếu đáp án của bài chưa khai dòng này nên ô này không bắt buộc và không tự chấm; bài vẫn được lưu để giáo viên xem.", "This row isn't in the answer sheet: optional, not auto-graded, but saved for your teacher."))
                            if v_.strip():
                                ctct_texts.append((f"Dòng {stt} - {name}", v_.strip()))

    fill_ans, fill_state, match_ans = [], {"n": 0, "prev": ""}, {}
    tb_rows = {}                                  # số câu Phần III -> số thứ tự dòng trong bảng đề (để báo thiếu đúng dòng)

    def show_blk(h):
        """Hiện một khối của đề; nếu là chỗ trống thì thay bằng ô nộp đúng dạng: dòng chấm -> ô gõ, câu vẽ -> tải ảnh, chỗ …… giữa câu -> ô gõ."""
        kind, cnt = _blank_kind(h, fill_state["prev"])
        mt_ = _match_table(h)
        if mt_:
            _show_html(h)
            fill_state["m"] = fill_state.get("m", 0) + 1
            st.markdown("**" + tx("🔗 Ghép mỗi mục Cột A với một mục Cột B", "🔗 Match each item in column A with one in column B") + "**")
            for ia_, a_ in enumerate(mt_[0]):
                fill_state["mi"] = fill_state.get("mi", -1) + 1
                c1_, c2_ = st.columns([3, 2], vertical_alignment="center")
                c1_.markdown(f"{ia_ + 1}. {html.escape(re.sub(r'^\s*\d+\s*[.)]\s*', '', a_))}")
                v_ = c2_.selectbox(f"{ia_ + 1}. {a_[:40]}", mt_[1], index=None, placeholder=tx("Chọn…", "Pick…"), key=f"mt_{aid}_{n}_{fill_state['m']}_{ia_}", label_visibility="collapsed")
                match_ans[fill_state["mi"]] = v_ or ""
                if v_:
                    fill_ans.append((f"ghép {ia_ + 1}", f"{a_} → {v_}"))
            return
        if kind is None:
            if _plain(h) and not h.lstrip().startswith("<table"):
                fill_state["prev"] = _plain(h)
            _show_html(h)
            return
        prompt = fill_state["prev"]
        if kind != "line" and kind != "draw" or not _BLANK_LINE.match(_plain(h)):
            _show_html(h)
            if kind == "inline":
                fill_state["prev"] = _plain(h)
            prompt = _plain(h)
        for _ in range(cnt):
            fill_state["n"] += 1
            k_ = fill_state["n"]
            lab = (re.match(r"\s*(?:Câu\s*)?(\d+)\s*[.:)]", prompt) or [None, str(k_)])[1]
            if kind == "draw":
                f_ = st.file_uploader(tx(f"📷 Tải ảnh bài vẽ / công thức (câu {lab})", f"📷 Upload your drawing (Q{lab})"), type=["png", "jpg", "jpeg"],
                                      key=f"fbf_{aid}_{n}_{k_}", help=tx("Chụp hoặc scan bài vẽ tay rồi tải lên.", "Photo or scan of your drawing."))
                if f_:
                    st.image(f_, width=200)
                    ctct_files.append((f"Câu {lab}", f_))
            else:
                _bi_ = fill_state.get("i", 0) + 1 if kind == "inline" else 0
                fill_state["i"] = _bi_ if kind == "inline" and _bi_ < cnt else 0
                v_ = st.text_input((f"({_bi_}) " if kind == "inline" else "") + tx(f"✍️ Điền vào chỗ trống (câu {lab})", f"✍️ Fill in the blank (Q{lab})"), key=f"fbt_{aid}_{n}_{k_}", max_chars=200,
                                   label_visibility="collapsed" if kind == "line" else "visible",
                                   placeholder=tx("Gõ phần em điền, ví dụ: C6H5NO2 + H2O", "Type what goes in the blank"))
                if v_.strip():
                    fill_ans.append((lab, v_.strip()))

    ctct_texts = []

    blocks = _exam_blocks(au, atts)
    plan = exam_plan(blocks, sh) if blocks else None
    tb_info = {}
    if plan:                                      # bảng có cột trống: gom các ô nhập của phiếu về đúng ô bảng
        _sa_all = [w[1] for _, ws_ in plan for w in ws_ if w[0] == "sa"]
        for pi_, (h_, _w) in enumerate(plan):
            _bi = _blank_table(h_) if h_ != _LEFT else None
            if _bi:
                _need = sum(1 for _r in _bi["rows"] for ci_, _n, k_ in _bi["cols"] if k_ == "typ" and _r[2].get(ci_))
                _take, _sa_all = _sa_all[:_need], _sa_all[_need:]
                tb_info[pi_] = (_bi, _take)
        _used = {i for _, t_ in tb_info.values() for i in t_}
        if _used:
            for e_ in plan:
                e_[1][:] = [w for w in e_[1] if not (w[0] == "sa" and w[1] in _used)]
    _bt = [_plain(h_) for h_ in (blocks or [])]
    hide_mc = bool(blocks) and not plan and bool(sh["mc"]) and not any(re.match(r"[A-D]\s*[.)]\s*\S", t_) or re.search(r"\bA\s*[.)].+\bB\s*[.)].+\bC\s*[.)]", t_) for t_ in _bt)
    hide_tf = bool(blocks) and not plan and bool(sh["tf"]) and not any(re.match(r"[a-d]\s*\)", t_) for t_ in _bt)
    _kd = exam_submit_kinds(blocks) if blocks and not plan else {}
    hide_sa = bool(sh["sa"]) and any(_kd.get(k) for k in ("fill", "draw", "match"))          # đề chỉ có điền khuyết/vẽ/ghép: phiếu không có phần trả lời ngắn thật
    o_m = _opts_of(aid)
    micro = bool(o_m["micro"]) and bool(plan) and not ws      # micro-quiz cần đề đã ghép được vào phiếu
    if mine and not st.session_state.get(f"_redo_{aid}"):
        if ws:
            _ws_review(au, aid, ws, mine[-1])
        else:
            _review_ui(a, sh, plan, mine[-1], cr.sheet_review(au, aid))
        if st.button(tx("🔁 Làm lại bài", "🔁 Retake"), key=f"redo_{aid}"):
            st.session_state[f"_redo_{aid}"] = True
            st.rerun()
        return
    mins, t0, expired = int(a.get("mins") or 0), None, False
    if not mins:
        st.caption(tx("⏱️ Bài này chưa đặt giờ làm bài (giáo viên đặt trong Quản lý lớp > Giờ làm bài).", "⏱️ No time limit has been set for this one."))
    if mins:
        try:
            t0 = cr.get_start(au, aid)
        except OSError:
            st.error(hs.last_error)
            return
        if t0 is None:
            st.info(tx(f"⏱️ Bài này giới hạn **{mins} phút**. Đồng hồ bắt đầu chạy khi em bấm nút bên dưới; hết giờ bài sẽ tự nộp.",
                       f"⏱️ This one is limited to **{mins} minutes**. The clock starts when you press the button; it submits itself at the end."))
            if guard:
                st.warning(tx("⚠️ Bài này tự nộp ngay khi em chuyển tab, thu nhỏ trình duyệt hoặc thoát khỏi trang. Hãy ở yên trong trang này cho đến khi nộp bài.",
                              "⚠️ The test is submitted automatically as soon as you switch tabs, minimize the browser or leave this page. Stay on this page until you submit."))
            if side is not None:
                with side:
                    st.info(tx("🔒 Đề sẽ hiện ở đây khi em bấm **Bắt đầu làm bài** (khung bên phải).", "🔒 The exam appears here once you press **Start** (right panel)."))
            if st.button(tx("▶️ Bắt đầu làm bài", "▶️ Start"), key=f"begin_{aid}", type="primary"):
                try:
                    cr.begin_attempt(au, aid, time.time())
                    st.rerun()
                except OSError:
                    st.error(hs.last_error)
            return
        left = t0 + mins * 60 - time.time()
        if left < -cr.GRACE:
            st.warning(tx("⏰ Đã hết giờ làm bài lần này.", "⏰ Time is up for this attempt."))
            if st.button(tx("🔁 Làm lại bài", "🔁 Start again"), key=f"restart_{aid}"):
                try:
                    cr.clear_start(au, aid)
                    st.rerun()
                except OSError:
                    st.error(hs.last_error)
            return
        expired = left <= 3
        if not micro:
            _exam_timer(aid, left, top="0" if side is not None else "3.2rem")
    is_test = guard
    if is_test:
        st.caption(tx("⚠️ Chế độ tập trung / kiểm tra: rời khỏi trang này (chuyển tab, thu nhỏ trình duyệt) là bài tự nộp.", "⚠️ Test: leaving this page (switching tabs, minimizing) submits it automatically."))
        if not micro:
            _exam_guard(aid, use_blur=not sh.get("tl") and not ws)
    if side is not None and not ws:                          # đề nằm khung trái, cuộn riêng
        with side:
            if micro:
                st.info(tx("⚡ Micro-quiz: đề chỉ hiện từng câu một ở khung bên phải.", "⚡ Micro-quiz: the exam shows one question at a time on the right."))
            else:
                _exam_viewer(au, atts)
    _total = (0 if hide_mc else len(sh["mc"])) + (0 if hide_tf else sum(len(x) for x in sh["tf"])) + (0 if hide_sa else len(sh["sa"])) + len(sh.get("match", []))
    go = go_left = forced = False
    if o_m["micro"] and not micro:
        st.caption(tx("ℹ️ Micro-quiz cần file đề .docx đính kèm và ghép được ô trả lời vào đề (hiện chưa ghép được), nên bài này hiển thị bình thường.", "ℹ️ Micro-quiz needs the attached .docx exam to be matched with the answer boxes (it is not), so this one is shown normally."))
    if ws:
        with st.form(f"sheet_{aid}_{n}", border=False):
            _ws_form(au, aid, n, ws, widget, ctct_files)
            with st.container(key=f"wsgo_{aid}"):
                go = st.form_submit_button("NỘP BÀI", type="primary")
            go_left = st.form_submit_button(tx("Rời khỏi bài thi", "Left the exam")) if is_test else False
    elif micro:
        r_ = _micro_sheet_ui(sh, plan, widget, mc, tf, sa, tl, o_m, aid, n, is_test, a.get("title", ""))
        if not r_:
            return
        go, go_left, forced = r_ == "done", r_ == "left", True
    else:
        if not blocks and not atts:
            st.warning(tx("⚠️ Bài này chưa có file đề đính kèm nên em chỉ thấy các ô trả lời. Em báo giáo viên tải đề lên lại (Giao bài > Bài đã giao > Tệp đính kèm).",
                          "⚠️ No exam file is attached to this assignment, so you only see the answer boxes. Ask your teacher to upload the exam again."))
        elif not blocks and not any(cr.ext_of(m["name"]) == "docx" for m in atts):
            st.warning(tx("⚠️ Đề của bài này không đọc được trong trang làm bài. Em báo giáo viên.", "⚠️ The exam file cannot be shown here. Tell your teacher."))
        with st.form(f"sheet_{aid}_{n}"):
            st.markdown(_EXAM2_CSS + _exam_head(is_test, _total, a.get("title", ""), au.get("name", "") if isinstance(au, dict) else ""), unsafe_allow_html=True)
            _exm_head(a.get("title", ""))
            if plan:
                st.markdown(_EXAM_CSS, unsafe_allow_html=True)
                groups = []                                    # mỗi "Câu N." cùng đề phụ, hình, đáp án, ý a) b) và ô trả lời nằm chung một thẻ
                qs_ = getattr(plan, "qs", frozenset())
                for pi_, (h, ws) in enumerate(plan):
                    t_ = "" if h == _LEFT else _plain(h)
                    if h != _LEFT and not cr.part_head(t_) and (pi_ in qs_ or _Q_START.match(t_) or re.match(r"\s*<(?:ol|li)\b", h)):
                        groups.append([True, [(h, ws)]])
                    elif h == _LEFT or cr.part_head(t_) or re.match(r"^[-–—\s]*HẾT\b", t_, re.I):
                        groups.append([False, [(h, ws)]])
                    elif groups and groups[-1][0]:
                        groups[-1][1].append((h, ws))
                    else:
                        groups.append([False, [(h, ws)]])
                for gi, (is_q, items_) in enumerate(groups):
                    with (st.container(key=f"qc_{aid}_{n}_{gi}") if is_q else st.container()):
                        for h, ws in items_:
                            if h == _LEFT:
                                st.markdown("**" + tx("Các câu còn lại trong phiếu (chưa gắn được vào đề)", "Other questions on the sheet (not matched to the exam)") + "**")
                            else:
                                show_blk(h)
                            _pi = next((k_ for k_, e_ in enumerate(plan) if e_[0] is h), None)
                            if _pi in tb_info:
                                table_grid(*tb_info[_pi])
                            for w in ws:
                                widget(w)
                        if is_q and any(w[0] == "sa" for _, ws in items_ for w in ws) and _DRAW_CUE.search(" ".join(_plain(h) for h, _ in items_ if h != _LEFT)):
                            _qf = st.file_uploader(tx("📷 Câu này yêu cầu vẽ/viết công thức: em có thể tải ảnh bài vẽ lên (không bắt buộc)", "📷 This question asks you to draw: you can upload a photo (optional)"),
                                                   type=["png", "jpg", "jpeg"], key=f"qf_{aid}_{n}_{gi}")
                            if _qf:
                                st.image(_qf, width=170)
                                ctct_files.append((f"Câu {next((w[1] + 1 for _, ws in items_ for w in ws if w[0] == 'sa'), gi + 1)}", _qf))
                        if is_q and not any(ws for _, ws in items_):
                            st.caption(tx("⚠️ Câu này chưa có ô trả lời vì phiếu đáp án của bài chưa khai câu này. Em báo giáo viên bổ sung (giáo viên: vào Giao bài, mục phiếu đáp án, tăng số câu).",
                                          "⚠️ This question has no answer box because the answer sheet doesn't include it yet. Ask your teacher to add it."))
            else:
                _sa_skip = set()
                if blocks:
                    st.markdown(_EXAM_CSS, unsafe_allow_html=True)
                    _sa_free = list(range(len(sh["sa"])))
                    for h in blocks:
                        show_blk(h)
                        _bi = _blank_table(h)
                        if _bi:
                            _need = sum(1 for _r in _bi["rows"] for ci_, _n, k_ in _bi["cols"] if k_ == "typ" and _r[2].get(ci_))
                            _take = _sa_free[:_need]
                            _sa_free = _sa_free[len(_take):]
                            table_grid(_bi, _take)
                    _sa_skip = set(range(len(sh["sa"]))) - set(_sa_free)
                    if not _sa_skip and not (hide_mc and hide_tf):
                        st.caption(tx("Chọn đáp án ở phiếu dưới đây.", "Answer on the sheet below."))
                if sh["mc"] and not hide_mc:
                    fill_state["step"] = fill_state.get("step", 0) + 1
                    _exm_step(fill_state["step"], tx("Phần I. Chọn 1 đáp án", "Part I. Pick one answer"))
                    cols = st.columns(2 if side is not None else 3)
                    for i in range(len(sh["mc"])):
                        with cols[i % len(cols)]:
                            widget(("mc", i))
                if sh["tf"] and not hide_tf:
                    fill_state["step"] = fill_state.get("step", 0) + 1
                    _exm_step(fill_state["step"], tx("Phần II. Đúng / Sai từng ý", "Part II. True / False per statement"))
                    for i, items in enumerate(sh["tf"]):
                        st.markdown(tx(f"Câu {i + 1}", f"Q{i + 1}"))
                        cols = st.columns(2 if side is not None else len(items))
                        for j in range(len(items)):
                            with cols[j % len(cols)]:
                                widget(("tf", i, j))
                _sa_rest = [] if hide_sa else [i for i in range(len(sh["sa"])) if i not in (_sa_skip if blocks else set())]
                if _sa_rest:
                    fill_state["step"] = fill_state.get("step", 0) + 1
                    _exm_step(fill_state["step"], tx("Phần III. Trả lời ngắn", "Part III. Short answer"))
                    cols = st.columns(2 if side is not None else 3)
                    for k_, i in enumerate(_sa_rest):
                        with cols[k_ % len(cols)]:
                            widget(("sa", i))
                if sh.get("tl"):
                    fill_state["step"] = fill_state.get("step", 0) + 1
                    _exm_step(fill_state["step"], tx("Phần IV. Tự luận", "Part IV. Essay"))
                    for i in range(len(sh["tl"])):
                        widget(("tl", i))
            go = st.form_submit_button(tx("📨 Nộp bài", "📨 Submit"), type="primary")
            go_left = st.form_submit_button(tx("Rời khỏi bài thi", "Left the exam")) if is_test else False      # nút phụ, bị ẩn; chỉ _exam_guard bấm
        components.html(_EXAM_PROGRESS_JS, height=0)
    if go or go_left:
        ans = {"mc": [mc.get(i) or "" for i in range(len(sh["mc"]))],
               "tf": [[tf.get((i, j)) for j in range(len(items))] for i, items in enumerate(sh["tf"])],
               "sa": [sa.get(i, "") for i in range(len(sh["sa"]))],
               "tl": [tl.get(i, "") for i in range(len(sh.get("tl", [])))],
               "match": [match_ans.get(i, "") for i in range(len(sh.get("match", [])))],
               "skip": [k_ for k_, h_ in (("mc", hide_mc), ("tf", hide_tf), ("sa", hide_sa)) if h_]}
        miss = cr.missing_parts(sh, ans)
        if hide_mc:
            miss["mc"] = []
        if hide_tf:
            miss["tf"] = []
        if hide_sa:
            miss["sa"] = []
        if (miss["mc"] or miss["tf"] or miss["sa"]) and not go_left and not forced and not (mins and t0 and time.time() >= t0 + mins * 60 - 3):
            st.error(tx("⚠️ Em chưa làm đủ các ô nên chưa nộp được. Còn thiếu: ", "⚠️ Some answers are still empty, so it can't be submitted yet. Missing: ")
                     + cr.missing_text({**miss, "sa": [q for q in miss["sa"] if (q - 1) not in tb_rows]}, "vi" if i18n.lang() != "en" else "en")
                     + ((" · " if (miss["mc"] or miss["tf"] or [q for q in miss["sa"] if (q - 1) not in tb_rows]) else "")
                        + tx("Bảng: dòng ", "Table: row ") + ", ".join(str(tb_rows[q - 1]) for q in miss["sa"] if (q - 1) in tb_rows)
                        + tx(" (ô nhập chưa điền; các dòng khác của bảng không bắt buộc)", " (empty cells; other rows are optional)") if any((q - 1) in tb_rows for q in miss["sa"]) else ""))
            return
        if ws and ws["up"]:
            late = bool(mins and t0 and time.time() >= t0 + mins * 60 - 3)
            if not ctct_files and not go_left and not late:
                st.error("⚠️ Em chưa tải tệp công thức cấu tạo.")
                return
            big = [f.name for _, f in ctct_files if len(f.getvalue()) > (cr.MAX_FILE if cr.ext_of(f.name) == "pdf" else 10_000_000)]
            if big or len(ctct_files) > cr.MAX_ATT:
                st.error(f"⚠️ Tệp quá lớn (ảnh 10 MB, PDF 3 MB) hoặc quá {cr.MAX_ATT} tệp: " + ", ".join(big))
                return
        try:
            g = cr.submit_sheet(au, aid, ans, _now().strftime("%Y-%m-%d %H:%M"), left=bool(go_left))
            bad_f = []
            for qi_, f_ in (ess_files or [])[:cr.MAX_ATT] if sh.get("tl") else []:
                try:
                    cr.add_file(au, aid, cr.SUBF, f"Câu {qi_ + 1} - {f_.name}", f_.type, f_.getvalue(), _now().strftime("%Y-%m-%d %H:%M"))
                except (cr.Denied, OSError) as e:
                    bad_f.append(f"{f_.name}: {e}")
            if fill_ans:
                try:
                    cr.add_file(au, aid, cr.SUBF, "Bài điền khuyết và ghép nối.txt", "text/plain", "\n".join((f"Câu {l_}: {v_}" if str(l_).isdigit() else f"{l_}: {v_}") for l_, v_ in fill_ans).encode("utf-8"), _now().strftime("%Y-%m-%d %H:%M"))
                except (cr.Denied, OSError) as e:
                    bad_f.append(f"Bài điền khuyết: {e}")
            for lab_, v_ in ctct_texts[:cr.MAX_ATT]:
                try:
                    cr.add_file(au, aid, cr.SUBF, f"{lab_}.txt", "text/plain", v_.encode("utf-8"), _now().strftime("%Y-%m-%d %H:%M"))
                except (cr.Denied, OSError) as e:
                    bad_f.append(f"{lab_}: {e}")
            for stt_, f_ in ctct_files[:cr.MAX_ATT]:
                try:
                    cr.add_file(au, aid, cr.SUBF, (f"{stt_} - " if stt_ else "") + f"{f_.name}", f_.type, f_.getvalue(), _now().strftime("%Y-%m-%d %H:%M"))
                except (cr.Denied, OSError) as e:
                    bad_f.append(f"{f_.name}: {e}")
            st.session_state[f"_redo_{aid}"] = False
            st.session_state["_toast"] = (tx("⚠️ Em đã rời khỏi trang làm bài nên bài được nộp tự động (phần chưa làm tính là chưa trả lời). Giáo viên sẽ thấy ghi chú này. ", "⚠️ You left the test page, so it was submitted automatically (unanswered items count as blank). Your teacher will see this note. ") if go_left else "") + (tx(f"Đã nộp: {g['score']:g}/{g['max']:g} điểm (chưa tính phần tự luận, giáo viên sẽ chấm).", f"Submitted: {g['score']:g}/{g['max']:g} (essay not included, your teacher will grade it).") if g["max"] and sh.get("tl")
                                          else tx(f"Đã nộp: {g['score']:g}/{g['max']:g} điểm.", f"Submitted: {g['score']:g}/{g['max']:g}.") if g["max"]
                                          else tx("Đã nộp bài, giáo viên sẽ chấm.", "Submitted, your teacher will grade it.")) + (tx(" Tệp chưa tải được: ", " Not uploaded: ") + "; ".join(bad_f) if bad_f else "")
            st.rerun()
        except (OSError, cr.Denied) as e:
            st.error(str(e) if isinstance(e, cr.Denied) else hs.last_error)


def sheet_results_ui(a):
    """Giáo viên xem điểm phiếu trả lời của lớp và câu nào hay sai."""
    try:
        sh = cr.get_sheet(cur_auth(), a["id"])
        subs = cr.sheet_results(cur_auth(), a["id"]) if sh else []
    except OSError:
        st.error(hs.last_error)
        return
    if not sh:
        return
    last, count = {}, {}
    for r in subs:
        last[r["student"]] = r
        count[r["student"]] = count.get(r["student"], 0) + 1
    with st.expander(tx(f"📝 Điểm phiếu trả lời ({len(last)} học sinh đã nộp)", f"📝 Answer sheet scores ({len(last)} submitted)"), expanded=bool(last)):
        if not last:
            st.caption(tx("Chưa có học sinh nào nộp phiếu.", "No submissions yet."))
            return
        rows = [{tx("Học sinh", "Student"): k.rsplit(" [", 1)[0], tx("Điểm", "Score"): v["score"], tx("Tối đa", "Max"): v["max"],
                 tx("Phần I đúng", "Part I ok"): v["right"].get("mc", 0), tx("Phần II đúng cả ý", "Part II ok"): v["right"].get("tf", 0),
                 tx("Phần III đúng", "Part III ok"): v["right"].get("sa", 0), tx("Số lần nộp", "Attempts"): count[k], tx("Rời bài thi", "Left exam"): "⚠️" if v.get("left") else "", tx("Lúc nộp", "Time"): v["ts"]}
                for k, v in sorted(last.items())]
        st.dataframe(rows, use_container_width=True, hide_index=True)
        done = {hs.slug(k) for k in last}
        try:
            missing = [n for n in cr.students(cur_auth(), a["code"]) if hs.slug(cr.identity(a["code"], n)) not in done]
        except OSError:
            missing = []
        if missing:
            st.caption(tx("Chưa nộp phiếu: ", "Not submitted: ") + ", ".join(missing))
        qrows = []
        for part, lab in (("mc", "I"), ("tf", "II"), ("sa", "III")):
            for i in range(len(sh[part])):
                ok = []
                for v in last.values():
                    x = (v["detail"].get(part) or [None] * (i + 1))[i] if i < len(v["detail"].get(part) or []) else None
                    if x is None:
                        continue
                    ok.append(all(x) if isinstance(x, list) else bool(x))
                if ok:
                    qrows.append({tx("Phần", "Part"): lab, tx("Câu", "Q"): i + 1, tx("% sai", "% wrong"): round(100 * (1 - sum(ok) / len(ok)))})
        if qrows:
            st.markdown("**" + tx("Câu hay sai (sắp theo tỉ lệ sai)", "Most missed questions") + "**")
            st.dataframe(sorted(qrows, key=lambda r: -list(r.values())[2])[:12], use_container_width=True, hide_index=True)
        if not sh.get("tl"):
            try:
                up_ = cr.list_files(cur_auth(), a["id"], kind=cr.SUBF)
            except (OSError, cr.Denied):
                up_ = []
            if up_:
                st.markdown("**📎 " + tx("Tệp học sinh đã nộp", "Files students uploaded") + "**")
                file_rows_ui(up_, f"wsub_{a['id']}", show_student=True)
        if sh.get("tl"):
            st.markdown("**" + tx("✍️ Bài tự luận của học sinh (lần nộp gần nhất, giáo viên chấm)", "✍️ Students' essay answers (latest attempt, graded by you)") + "**")
            key_imgs = {}
            try:
                for m in cr.list_files(cur_auth(), a["id"], kind=cr.KEYF):
                    key_imgs.setdefault(int(m["student"][2:]), []).append(m)
            except (OSError, cr.Denied, ValueError):
                pass
            for k, v in sorted(last.items()):
                tls = (v.get("answers") or {}).get("tl") or []
                with st.expander(k.rsplit(" [", 1)[0] + (" · " + v["ts"] if v.get("ts") else ""), expanded=False):
                    try:
                        sfiles = cr.list_files(cur_auth(), a["id"], kind=cr.SUBF, student=k)
                    except (OSError, cr.Denied):
                        sfiles = []
                    if sfiles:
                        st.markdown("📎 " + tx("Tệp bài tự luận học sinh đã tải lên", "Files the student uploaded"))
                        file_rows_ui(sfiles, f"tlf_{a['id']}_{hs.slug(k)}")
                    for i in range(len(sh["tl"])):
                        st.markdown(tx(f"**Câu {i + 1}**", f"**Q{i + 1}**"))
                        st.text((tls[i] if i < len(tls) else "") or tx("(để trống)", "(blank)"))
                        if sh["tl"][i]:
                            st.caption(tx("Gợi ý chấm: ", "Grading note: ") + sh["tl"][i])
                        for m in key_imgs.get(i, []):
                            try:
                                st.image(_key_image_bytes(m["id"]), caption=tx("Ảnh đáp án mẫu", "Model-answer photo"), width=320)
                            except (OSError, cr.Denied):
                                pass


_AUTO_LABEL = {cr.AUTO_NONE: "Học sinh tự bấm xong", cr.AUTO_SHEET: "Nộp phiếu trả lời (tự chấm)", cr.AUTO_FILE: "Nộp tệp (giáo viên chấm)", cr.AUTO_QUIZ: "Làm trắc nghiệm trong app (tự chấm)"}
_ACT_TYPES = ["Đọc tài liệu", "Xem video", "Trắc nghiệm", "Tự luận", "Điền khuyết", "Cân bằng phương trình", "Phân tích cấu trúc phân tử", "Nhận diện chất",
              "Bài tập vận dụng", "Báo cáo thí nghiệm", "Sản phẩm học tập", "Kiểm tra cuối bài"]
_ACT_ICON = {"Đọc tài liệu": "📖", "Xem video": "🎬", "Trắc nghiệm": "✅", "Tự luận": "✍️", "Điền khuyết": "🧩", "Cân bằng phương trình": "⚖️", "Phân tích cấu trúc phân tử": "🧬",
             "Nhận diện chất": "🔍", "Bài tập vận dụng": "💡", "Báo cáo thí nghiệm": "🧪", "Sản phẩm học tập": "📦", "Kiểm tra cuối bài": "📋"}
_LV = {"nb": "Nhận biết", "th": "Thông hiểu", "vd": "Vận dụng"}
_ST = {"chua": ("⬜", "Chưa bắt đầu"), "dang": ("🟡", "Đang thực hiện"), "da_nop": ("📤", "Đã nộp bài"), "cho": ("⏳", "Chờ giáo viên đánh giá"), "xong": ("✅", "Đã hoàn thành"), "lai": ("🔁", "Cần thực hiện lại")}


def activities_editor_ui(key, existing=None):
    """Bảng nhập hoạt động: thêm/xóa/sao chép dòng, thứ tự theo vị trí dòng. Trả về danh sách dict cho cr.set_activities."""
    inv = {v: k for k, v in _AUTO_LABEL.items()}
    lv_inv = {v: k for k, v in _LV.items()}
    rows = [{"Hoạt động": x.get("name", ""), "Loại": x.get("type") or _ACT_TYPES[0], "Mục tiêu": x.get("goal", ""), "Hướng dẫn": x.get("desc", ""), "Phút": x.get("mins", 10), "Điểm tối đa": x.get("max", 10),
             "Trọng số": x.get("weight", 1), "Ngưỡng đạt %": x.get("pass_pct", 50), "Số lần (0 = không giới hạn)": x.get("tries", 0), "Chủ đề": x.get("topic", ""),
             "Mức": _LV.get(x.get("level"), _LV["th"]), "Bắt buộc": x.get("req", True), "Hạn (YYYY-MM-DD)": x.get("due", ""),
             "Hoàn thành khi": _AUTO_LABEL.get(x.get("auto"), _AUTO_LABEL[cr.AUTO_NONE])} for x in existing or []]
    blank = {"Hoạt động": "", "Loại": _ACT_TYPES[0], "Mục tiêu": "", "Hướng dẫn": "", "Phút": 10, "Điểm tối đa": 10.0, "Trọng số": 1.0, "Ngưỡng đạt %": 50.0, "Số lần (0 = không giới hạn)": 0,
             "Chủ đề": "", "Mức": _LV["th"], "Bắt buộc": True, "Hạn (YYYY-MM-DD)": "", "Hoàn thành khi": _AUTO_LABEL[cr.AUTO_NONE]}
    ed = st.data_editor(rows or [blank], num_rows="dynamic", hide_index=True, width="stretch", key=key, column_config={
        "Loại": st.column_config.SelectboxColumn(options=_ACT_TYPES, required=True), "Mức": st.column_config.SelectboxColumn(options=list(_LV.values()), required=True),
        "Hoàn thành khi": st.column_config.SelectboxColumn(options=list(_AUTO_LABEL.values()), required=True), "Bắt buộc": st.column_config.CheckboxColumn()})
    return [{"name": r.get("Hoạt động") or "", "type": r.get("Loại"), "goal": r.get("Mục tiêu") or "", "desc": r.get("Hướng dẫn") or "", "mins": r.get("Phút"), "max": r.get("Điểm tối đa"),
             "weight": r.get("Trọng số"), "pass_pct": r.get("Ngưỡng đạt %"), "tries": r.get("Số lần (0 = không giới hạn)"), "topic": r.get("Chủ đề") or "",
             "level": lv_inv.get(r.get("Mức"), "th"), "req": bool(r.get("Bắt buộc", True)), "due": (r.get("Hạn (YYYY-MM-DD)") or "").strip(), "auto": inv.get(r.get("Hoàn thành khi"), cr.AUTO_NONE)} for r in ed]


# ---------------- Tùy chọn chống nhờ AI ngoài: micro-quiz, dấu vết tự học, chế độ tập trung, mã xác nhận ----------------
def _opts_of(aid):
    try:
        return cr.get_opts(cur_auth(), aid)
    except (OSError, cr.Denied):
        return dict(cr.OPT_DEFAULT)


def _clear_locked():
    """True khi không được xóa lịch sử: học sinh đăng nhập luôn bị khóa (chỉ khách mới tự xóa được lịch sử trong phiên)."""
    if student_name():
        return True
    try:
        return cr.lock_clear_active(cur_auth(), _now().strftime("%Y-%m-%d"))
    except OSError:
        return False


def opts_editor_ui(key, ex=None):
    """Giáo viên chọn các tùy chọn của bài giao. Trả về dict (cr.clean_opts sẽ chuẩn hóa khi lưu)."""
    ex = ex or dict(cr.OPT_DEFAULT)
    micro = st.checkbox(tx("⚡ Micro-quiz: làm từng câu một, xáo thứ tự, mỗi câu có đồng hồ đếm ngược, không quay lại (áp dụng cho hoạt động trắc nghiệm trong app)",
                           "⚡ Micro-quiz: one question at a time, shuffled, per-question countdown, no going back (for in-app quiz activities)"), value=ex["micro"], key=f"{key}_micro")
    c1, c2 = st.columns(2)
    sec = c1.number_input(tx("Giây cho mỗi câu", "Seconds per question"), 10, 600, int(ex["sec"]), step=5, key=f"{key}_sec", disabled=not micro,
                          help=tx("VD 10 câu trong 8-10 phút: đặt 50-60 giây. Đủ để nghĩ, không đủ để chụp ảnh, hỏi AI rồi nhập lại.", "Short enough that there is no time to photograph, ask an AI and type back."))
    shuffle = c2.checkbox(tx("Mỗi học sinh một thứ tự câu", "Different order per student"), value=ex["shuffle"], key=f"{key}_shuf", disabled=not micro)
    focus = st.checkbox(tx("🎯 Chế độ tập trung: học sinh chuyển tab / thu nhỏ trình duyệt / thoát trang thì phiếu tự nộp (cho cả bài luyện tập)",
                           "🎯 Focus mode: switching tab / minimizing / leaving the page auto-submits (also for practice)"), value=ex["focus"], key=f"{key}_focus")
    t1, t2 = st.columns([3, 1], vertical_alignment="center")
    trace = t1.checkbox(tx("🔎 Chỉ công nhận hoàn thành khi tài khoản có dấu vết tự học thật (lượt đăng nhập, tra cứu, câu làm trên ngân hàng đề)",
                           "🔎 Only recognise completion if the account shows real study activity"), value=ex["trace"], key=f"{key}_trace")
    mt = t2.number_input(tx("Tối thiểu", "Minimum"), 1, 50, int(ex["min_trace"]), key=f"{key}_mint", disabled=not trace)
    lock = st.checkbox(tx("🔒 Khóa nút Xóa lịch sử của học sinh trong thời gian bài còn hạn (giữ nguyên dấu vết tra cứu)",
                          "🔒 Lock students' Clear history button until the due date"), value=ex["lock_clear"], key=f"{key}_lock")
    feats = ["", "mindmap", "draw"]
    feat = st.selectbox(tx("🧩 Sản phẩm bắt buộc làm bằng tính năng của app", "🧩 Required product made with an app feature"), feats, index=feats.index(ex["feature"]) if ex["feature"] in feats else 0,
                        key=f"{key}_feat", format_func=lambda v: {"": tx("Không yêu cầu", "None"), "mindmap": tx("Sơ đồ tư duy (nộp file PNG/PowerPoint xuất từ app)", "Mind map (hand in a PNG/PowerPoint exported from the app)"),
                                                                "draw": tx("Vẽ công thức cấu tạo ở tab Luyện tập (RDKit chấm)", "Structural formula drawing in Practice (graded by RDKit)")}[v])
    if not (ex["micro"] or micro) and not (focus or trace or lock or feat):
        st.caption(tx("Chưa bật tùy chọn nào: bài giao như cũ.", "No option enabled: the assignment works as before."))
    return {"micro": micro, "sec": sec, "shuffle": shuffle, "focus": focus, "trace": trace, "min_trace": mt, "lock_clear": lock, "feature": feat}


def student_options_ui(a):
    """Nhắc học sinh khi bài đang bật chế độ tập trung."""
    o = _opts_of(a["id"])
    if o["focus"]:
        st.caption(tx("🎯 Chế độ tập trung đang bật: rời khỏi trang làm bài là phiếu tự nộp.", "🎯 Focus mode is on: leaving the page submits the sheet."))


def teacher_options_ui(a):
    """Giáo viên: sửa tùy chọn, xem dấu vết tự học cả lớp và mã xác nhận đã cấp cho bài này."""
    try:
        o = cr.get_opts(cur_auth(), a["id"], force=True)
    except (OSError, cr.Denied):
        o = dict(cr.OPT_DEFAULT)
    new = opts_editor_ui(f"to_{a['id']}", o)
    if st.button(tx("💾 Lưu tùy chọn", "💾 Save options"), key=f"to_save_{a['id']}", type="primary"):
        try:
            cr.set_opts(cur_auth(), a["id"], new)
            st.session_state["_toast"] = tx("Đã lưu tùy chọn.", "Options saved.")
            st.rerun()
        except (OSError, cr.Denied) as e:
            st.error(str(e) if isinstance(e, cr.Denied) else hs.last_error)
    st.markdown("**" + tx("🔎 Dấu vết tự học của lớp (tính từ lúc giao bài)", "🔎 Class study activity (since assigned)") + "**")
    try:
        rows = cr.class_traces(cur_auth(), a["id"])
    except (OSError, cr.Denied) as e:
        st.error(str(e) if isinstance(e, cr.Denied) else hs.last_error)
        return
    if not rows:
        st.caption(tx("Lớp chưa có học sinh.", "No students yet."))
    else:
        st.dataframe([{tx("Học sinh", "Student"): r["name"], tx("Đăng nhập", "Visits"): r["visits"], tx("Tra cứu", "Lookups"): r["lookups"], tx("Câu ngân hàng đề", "Bank questions"): r["bank"],
                       tx("Tổng", "Total"): r["total"], tx("Tự học", "Study trace"): ("✅" if r["ok"] else tx("⚠️ chưa đạt (0 lượt)" if not r["total"] else "⚠️ chưa đủ", "⚠️ not enough")) if r["need"] else "–"}
                      for r in sorted(rows, key=lambda r: (r["total"], r["name"].lower()))], hide_index=True, width="stretch")
        if not o["trace"]:
            st.caption(tx("Chưa bật yêu cầu dấu vết: cột Tự học chỉ để xem. Bật tùy chọn 🔎 ở trên để áp dụng.", "Trace requirement is off; the table is for information."))



def _mq_adv(S, wkey, idx, pos, sec, has_opts):
    v = st.session_state.get(wkey)
    S["ans"][idx] = (v or "")[:1] if has_opts else (v or "").strip()[:60]
    S["pos"] = pos + 1
    S["dl"] = time.time() + sec


def _mq_leave(S, n):
    S["pos"] = n


def _mq_timer(left, lbl):
    """Đồng hồ đếm ngược của một câu; về 0 thì tự bấm nút có chữ lbl."""
    components.html(f"""<div id="t" style="font:600 16px sans-serif;padding:6px 14px;border-radius:8px;background:#fff;border:1px solid #c5d3e3;color:#0b5394;display:inline-block"></div>
<script>(function(){{const el=document.getElementById('t');let left={int(max(0, left))};const LBL={json.dumps(lbl)};let fired=false;
function tick(){{el.textContent='⏱️ '+left+' s';el.style.background=left<=10?'#ffd9d9':'#fff';
 if(left<=0){{if(!fired){{fired=true;try{{const d=window.parent.document;if(d.activeElement)d.activeElement.blur();
  setTimeout(()=>{{const b=[...d.querySelectorAll('button')].find(x=>x.innerText.includes(LBL));if(b)b.click();}},300);}}catch(e){{}}}}return;}}
 left--;setTimeout(tick,1000);}}tick();}})();</script>""", height=46)


def _plan_groups(plan):
    """Gom đề đã ghép thành từng 'Câu N.' (đề phụ, hình, đáp án, ý a) b) và ô trả lời nằm chung một thẻ)."""
    groups = []
    qs_ = getattr(plan, "qs", frozenset())
    for pi_, (h, ws) in enumerate(plan):
        t_ = "" if h == _LEFT else _plain(h)
        if h != _LEFT and not cr.part_head(t_) and (pi_ in qs_ or _Q_START.match(t_) or re.match(r"\s*<(?:ol|li)\b", h)):
            groups.append([True, [(h, ws)]])
        elif h == _LEFT or cr.part_head(t_) or re.match(r"^[-–—\s]*HẾT\b", t_, re.I):
            groups.append([False, [(h, ws)]])
        elif groups and groups[-1][0]:
            groups[-1][1].append((h, ws))
        else:
            groups.append([False, [(h, ws)]])
    return groups


def _ms_key(aid, n, w):
    return f"sm_{aid}_{n}_{w[1]}" if w[0] == "mc" else f"st_{aid}_{n}_{w[1]}_{w[2]}" if w[0] == "tf" else f"sl_{aid}_{n}_{w[1]}" if w[0] == "tl" else f"ss_{aid}_{n}_{w[1]}"


def _ms_adv(S, ws, aid, n, pos, sec):
    for w in ws:
        v = st.session_state.get(_ms_key(aid, n, w))
        S["ans"][w] = (v == tx("Đúng", "True") if v is not None else None) if w[0] == "tf" else (v or "").strip()[:60] if w[0] == "sa" else (v or "")[:cr.TL_CHARS] if w[0] == "tl" else (v or "")
    S["pos"] = pos + 1
    S["dl"] = 0.0                      # đồng hồ câu sau bắt đầu chạy khi câu đó hiện ra


def _ms_leave(S, total):
    S["pos"], S["left"] = total, True


def _micro_sheet_ui(sh, plan, widget, mc, tf, sa, tl, o, aid, n, guard_on, title=""):
    """Micro-quiz cho phiếu trả lời có đề: mỗi lần một câu (đề + ô trả lời), thứ tự riêng từng học sinh, đồng hồ từng câu, không quay lại.
    Trả về None khi đang làm, 'done' khi đã hết câu, 'left' khi rời trang (chế độ tập trung); khi xong thì điền sẵn mc/tf/sa."""
    au, sec = cur_auth(), int(o["sec"])
    units = [items for is_q, items in _plan_groups(plan) if any(ws for _, ws in items)]
    total = len(units)
    if not total:
        return "done"
    order = cr.question_order(f"{aid}.sheet", au["key"], total, o["shuffle"])
    S = st.session_state.setdefault(f"_ms_{aid}_{n}", {"pos": -1, "ans": {}, "dl": 0.0, "left": False})
    if S["pos"] < 0:
        st.info(tx(f"⚡ Micro-quiz: {total} câu, mỗi câu {sec} giây, mỗi lần chỉ hiện một câu. Hết giờ tự sang câu sau và không quay lại được. Câu chưa trả lời tính là sai."
                   + (" Câu tự luận được nhiều thời gian hơn và chỉ nộp bằng cách gõ chữ (không tải ảnh/tệp được ở chế độ này)." if sh.get("tl") else ""),
                   f"⚡ Micro-quiz: {total} questions, {sec} s each, one at a time, no going back. Unanswered counts as wrong."))
        if guard_on:
            st.warning(tx("⚠️ Chế độ tập trung: rời khỏi trang là bài tự nộp.", "⚠️ Focus mode: leaving the page submits the test."))
        if st.button(tx("▶️ Bắt đầu", "▶️ Start"), key=f"_ms_go_{aid}_{n}", type="primary"):
            S["pos"], S["dl"] = 0, time.time() + sec
            st.rerun()
        return None
    if S["pos"] >= total:
        for items in units:
            for _, ws in items:
                for w in ws:
                    v = S["ans"].get(w)
                    if w[0] == "mc":
                        mc[w[1]] = v or ""
                    elif w[0] == "tf":
                        tf[(w[1], w[2])] = v
                    elif w[0] == "sa":
                        sa[w[1]] = v or ""
                    elif w[0] == "tl":
                        tl[w[1]] = v or ""
        st.session_state.pop(f"_ms_{aid}_{n}", None)
        return "left" if S["left"] else "done"
    pos = S["pos"]
    items = units[order[pos]]
    wl = [w for _, ws in items for w in ws]
    usec = max(sec * 5, 300) if any(w[0] == "tl" for w in wl) else sec          # câu tự luận được nhiều thời gian hơn
    if not S["dl"]:
        S["dl"] = time.time() + usec
    left = S["dl"] - time.time()
    if left < -3:                                         # quá giờ mà đồng hồ trình duyệt không chạy: chốt câu này
        _ms_adv(S, wl, aid, n, pos, sec)
        st.rerun()
    last = pos == total - 1
    lbl = tx("📨 Nộp bài", "📨 Submit") if last else tx("➡️ Câu tiếp", "➡️ Next")
    st.markdown(_EXAM2_CSS + _EXAM_CSS, unsafe_allow_html=True)
    with st.container(key=f"vsatwrap_{aid}_{n}"):
        st.markdown(_micro_head(guard_on, pos + 1, total, title, au.get("name", "") if isinstance(au, dict) else ""), unsafe_allow_html=True)
        _mq_timer(left, lbl.split(" ", 1)[1])
        with st.container(key=f"qc_{aid}_{n}_{pos}"):
            for h, ws in items:
                if h != _LEFT:
                    _show_html(h, pos + 1)
                for w in ws:
                    widget(w)
        st.button(lbl, key=f"_ms_nx_{aid}_{n}_{pos}", type="primary", on_click=_ms_adv, args=(S, wl, aid, n, pos, sec))
    if guard_on:
        _exam_guard(f"{aid}_ms", use_blur=True, label_text=tx("Rời khỏi bài thi", "Left the exam"))
        st.button(tx("Rời khỏi bài thi", "Left the exam"), key=f"_ms_lv_{aid}_{n}", on_click=_ms_leave, args=(S, total))
    return None


def _micro_quiz_ui(a, x, qs, o, k):
    """Micro-quiz: mỗi lần một câu, thứ tự riêng của từng học sinh, đồng hồ đếm ngược cho từng câu, hết giờ tự sang câu sau, không quay lại."""
    au, n, sec = cur_auth(), len(qs), int(o["sec"])
    order = cr.question_order(f"{a['id']}.{x['n']}", au["key"], n, o["shuffle"])
    S = st.session_state.setdefault(k + "_mq", {"pos": -1, "ans": {}, "dl": 0.0})
    if S["pos"] < 0:
        st.info(tx(f"⚡ Micro-quiz: {n} câu, mỗi câu {sec} giây, mỗi lần chỉ hiện một câu, hết giờ tự sang câu sau và không quay lại được. Câu chưa trả lời tính là sai.",
                   f"⚡ Micro-quiz: {n} questions, {sec} s each, one at a time, no going back. Unanswered counts as wrong."))
        if st.button(tx("▶️ Bắt đầu", "▶️ Start"), key=k + "_mqs", type="primary"):
            S["pos"], S["dl"] = 0, 0.0
            st.rerun()
        return
    if S["pos"] >= n:
        try:
            ans = [S["ans"].get(i, "") for i in range(n)]
            st.session_state[k + "_res"] = cr.submit_quiz(au, a["id"], x["n"], ans, _now().strftime("%Y-%m-%d %H:%M"), allow_blank=True)
            st.session_state.pop(k + "_mq", None)
            st.rerun()
        except (OSError, cr.Denied) as e:
            st.session_state.pop(k + "_mq", None)
            st.error(str(e) if isinstance(e, cr.Denied) else hs.last_error)
        return
    pos = S["pos"]
    idx = order[pos]
    q = qs[idx]
    wkey = f"{k}_mq_{pos}"
    left = S["dl"] - time.time()
    has_opts = bool(q["options"])
    if left < -3:                                        # đã quá giờ (đồng hồ trình duyệt không chạy): chốt câu này rồi sang câu sau
        _mq_adv(S, wkey, idx, pos, sec, has_opts)
        st.rerun()
    last = pos == n - 1
    lbl = tx("📨 Nộp bài quiz", "📨 Submit quiz") if last else tx("➡️ Câu tiếp", "➡️ Next")
    st.markdown(_EXAM2_CSS + _EXAM_CSS, unsafe_allow_html=True)
    with st.container(key=f"vsatwrap_{k}_mq"):
        st.markdown(_micro_head(a.get("cat") == cr.TEST, pos + 1, n, a.get("title", ""), au.get("name", "") if isinstance(au, dict) else ""), unsafe_allow_html=True)
        components.html(f"""<div id="t" style="font:600 16px sans-serif;padding:6px 14px;border-radius:8px;background:#fff;border:1px solid #c5d3e3;color:#0b5394;display:inline-block"></div>
    <script>(function(){{const el=document.getElementById('t');let left={int(max(0, left))};const LBL={json.dumps(lbl.split(' ', 1)[1])};let fired=false;
    function tick(){{el.textContent='⏱️ '+left+' s';el.style.background=left<=10?'#ffd9d9':'#fff';
     if(left<=0){{if(!fired){{fired=true;try{{const d=window.parent.document;if(d.activeElement)d.activeElement.blur();
      setTimeout(()=>{{const b=[...d.querySelectorAll('button')].find(x=>x.innerText.includes(LBL));if(b)b.click();}},300);}}catch(e){{}}}}return;}}
     left--;setTimeout(tick,1000);}}tick();}})();</script>""", height=46)
        with st.container(key=f"qc_{k}_mq_{pos}"):
            if has_opts:
                st.radio(f"Câu {pos + 1}. {q['q']}", q["options"], index=None, key=wkey)
            else:
                st.text_input(f"Câu {pos + 1}. {q['q']}", key=wkey, max_chars=60)
        st.button(lbl, key=f"{wkey}_nx", type="primary", on_click=_mq_adv, args=(S, wkey, idx, pos, sec, has_opts))
    if o["focus"]:
        _exam_guard(f"{k}_mq", use_blur=True, label_text=tx("Rời khỏi bài quiz", "Left the quiz"))
        st.button(tx("Rời khỏi bài quiz", "Left the quiz"), key=f"{k}_mq_leave", on_click=_mq_leave, args=(S, n))
        st.caption(tx("🎯 Chế độ tập trung: rời khỏi trang là bài tự nộp.", "🎯 Focus mode: leaving the page submits the quiz."))


def student_quiz_ui(a, x):
    """Học sinh làm trắc nghiệm / trả lời ngắn của một hoạt động; chấm ở máy chủ, chỉ hiện đúng/sai từng câu, không lộ đáp án."""
    au, k = cur_auth(), f"qz_{a['id']}_{x['n']}"
    try:
        qs = cr.questions(au, a["id"], x["n"])
    except (OSError, cr.Denied) as e:
        st.error(str(e) if isinstance(e, cr.Denied) else hs.last_error)
        return
    if not qs:
        st.caption(tx("Giáo viên chưa thêm câu hỏi cho hoạt động này."))
        return
    res = st.session_state.get(k + "_res")
    if res:
        st.success(tx(f"✅ Đã nộp bài · điểm {res['pct']}% · " + " ".join(f"câu {i + 1}{'✅' if ok else '❌'}" for i, ok in enumerate(res["right"]))))
    else:
        st.markdown(tx("**Cách làm:** chọn đáp án cho tất cả các câu, rồi bấm nút **📨 Nộp bài** ở cuối phần này."))
    o_ = _opts_of(a["id"])
    if o_["micro"]:
        if res:
            if st.button(tx("🔁 Làm lại", "🔁 Retry"), key=k + "_mqr"):
                st.session_state.pop(k + "_res", None)
                st.rerun()
        else:
            _micro_quiz_ui(a, x, qs, o_, k)
        return
    ans = []
    st.markdown(_EXAM2_CSS + _EXAM_CSS, unsafe_allow_html=True)
    with st.container(key=f"vsatwrap_{k}"):
        _done0 = sum(1 for i in range(len(qs)) if st.session_state.get(f"{k}_{i}"))
        st.markdown(_micro_head(a.get("cat") == cr.TEST, _done0, len(qs), a.get("title", ""), au.get("name", "") if isinstance(au, dict) else "", done_mode=True), unsafe_allow_html=True)
        for i, q in enumerate(qs):
            with st.container(key=f"qc_{k}_{i}"):
                if q["options"]:
                    v = st.radio(f"Câu {i + 1}. {q['q']}", q["options"], index=None, key=f"{k}_{i}")
                    ans.append((v or "")[:1])
                else:
                    ans.append(st.text_input(f"Câu {i + 1}. {q['q']}", key=f"{k}_{i}", max_chars=60))
        got = sum(1 for v in ans if v)
        _go = st.button(tx(f"📨 Nộp bài ({got}/{len(qs)} câu đã trả lời)"), key=f"{k}_go", type="primary")
    if _go:
        try:
            st.session_state[k + "_res"] = cr.submit_quiz(au, a["id"], x["n"], ans, _now().strftime("%Y-%m-%d %H:%M"))
            st.rerun()
        except (OSError, cr.Denied) as e:
            st.error(str(e) if isinstance(e, cr.Denied) else hs.last_error)


def quiz_editor_ui(a, x):
    """Giáo viên soạn câu hỏi cho hoạt động trắc nghiệm: để trống A-D thì là câu trả lời ngắn (đáp án nhiều cách viết cách nhau ;)."""
    strip = lambda o: re.sub(r"^[A-F][\.\):]\s*", "", o)
    ex = cr.questions(cur_auth(), a["id"], x["n"])
    rows = [{"Câu hỏi": q["q"], **{c: strip(q["options"][i]) if i < len(q["options"]) else "" for i, c in enumerate("ABCD")}, "Đáp án": q["answer"], "Mức": _LV[q["level"]]} for q in ex]
    ed = st.data_editor(rows or [{"Câu hỏi": "", "A": "", "B": "", "C": "", "D": "", "Đáp án": "", "Mức": _LV["th"]}], num_rows="dynamic", hide_index=True, width="stretch", key=f"qe_{a['id']}_{x['n']}",
                        column_config={"Mức": st.column_config.SelectboxColumn(options=list(_LV.values()), required=True)})
    inv = {v: k for k, v in _LV.items()}
    qs = [{"q": r.get("Câu hỏi") or "", "options": [f"{c}. {r.get(c)}" for c in "ABCD" if r.get(c)], "answer": r.get("Đáp án") or "", "level": inv.get(r.get("Mức"), "th")} for r in ed]
    if st.button(tx("💾 Lưu câu hỏi"), key=f"qe_save_{a['id']}_{x['n']}", type="primary"):
        try:
            st.session_state["_toast"] = tx(f"Đã lưu {cr.set_questions(cur_auth(), a['id'], x['n'], qs)} câu hỏi.")
            st.rerun()
        except (OSError, cr.Denied) as e:
            st.error(str(e) if isinstance(e, cr.Denied) else hs.last_error)


def activity_files_editor_ui(a, acts):
    """Chọn tài liệu (trong các tệp đã đính kèm của bài) thuộc từng hoạt động."""
    try:
        atts = cr.list_files(cur_auth(), a["id"], kind=cr.ATT)
    except OSError:
        return
    if not atts:
        st.caption(tx("Đính kèm tệp cho bài trước, rồi chọn tệp thuộc từng hoạt động ở đây."))
        return
    names = {m["id"]: m["name"] for m in atts}
    pick = {x["n"]: st.multiselect(tx(f"Tài liệu của hoạt động {x['n']}. {x['name']}"), list(names), default=[i for i in cr.activity_files(a["id"], x["n"]) if i in names], format_func=names.get,
                                    key=f"af_{a['id']}_{x['n']}") for x in acts}
    if st.button(tx("💾 Lưu tài liệu theo hoạt động"), key=f"af_save_{a['id']}"):
        for n, ids in pick.items():
            cr.set_activity_files(cur_auth(), a["id"], n, ids)
        st.session_state["_toast"] = tx("Đã lưu.")
        st.rerun()


def _gemini_json(prompt):
    models = [MODEL] + ([st.secrets.get("GEMINI_FALLBACK_MODEL", "gemini-3.5-flash-lite")] if st.secrets.get("GEMINI_FALLBACK_MODEL", "gemini-3.5-flash-lite") != MODEL else [])
    for m in models:
        for i in range(2):
            try:
                t = get_client().models.generate_content(model=m, contents=prompt, config=types.GenerateContentConfig(response_mime_type="application/json")).text or ""
                return json.loads(t[t.index("{"): t.rindex("}") + 1])
            except ValueError:
                pass
            except (errors.ServerError, errors.ClientError):
                time.sleep(2 * (i + 1))
    raise ValueError("Không gọi được AI lúc này, hãy thử lại sau.")


def student_ai_help(a, acts, cells):
    """AI phân tích lỗi (chỉ dựa trên bài làm thật của em) và tạo bài luyện thêm. Bài luyện thêm do AI tạo, chưa duyệt, KHÔNG tính vào tiến độ hay thành thạo."""
    au, kk = cur_auth(), f"ai_help_{a['id']}"
    ev = []
    for x in acts:
        c = cells.get(x["n"]) or {}
        if c.get("pct") is not None and c["pct"] < x["pass_pct"]:
            line = f"- Hoạt động \"{x['name']}\" (chủ đề {x['topic'] or 'chưa ghi'}, mức {_LV[x['level']]}): điểm {c['pct']:.0f}%, ngưỡng {x['pass_pct']:.0f}%"
            if x["auto"] == cr.AUTO_QUIZ:
                try:
                    qs, last = cr.questions(au, a["id"], x["n"]), [r for r in cr.attempts(au, a["id"]) if True]
                    last = [r for r in last if r["wrong"].get("q") is not None][-1:]
                    for r in last:
                        line += "; câu sai: " + " | ".join(f"{qs[i - 1]['q']} (em chọn: {r['wrong'].get('a', [''] * 99)[i - 1]})" for i in r["wrong"]["q"] if i - 1 < len(qs))
                except (OSError, cr.Denied, IndexError):
                    pass
            ev.append(line)
    if not ev:
        return
    if st.button(tx("🤖 AI phân tích lỗi và gợi ý ôn tập"), key=kk + "_b"):
        if st.session_state.get("_ai_help", 0) >= 3:
            st.error(tx("Đã dùng 3 lần gợi ý AI trong phiên này."))
        else:
            st.session_state["_ai_help"] = st.session_state.get("_ai_help", 0) + 1
            try:
                st.session_state[kk] = _gemini_json("Bạn là gia sư Hóa học phổ thông. Dữ liệu bài làm THẬT của học sinh:\n" + "\n".join(ev) + "\nChỉ dựa vào dữ liệu này, không suy diễn thêm. Trả về DUY NHẤT JSON: "
                    '{"nguyen_nhan": ["nguyên nhân CÓ THỂ, nói rõ dựa trên câu/điểm nào"], "ly_do_de_xuat": "vì sao nên ôn nội dung này trước", "bai_cung_co": [{"q": "câu hỏi", "options": ["A. ..", "B. .."], "answer": "chữ cái", "giai_thich": "giải thích ngắn"}]} '
                    "với 3 câu củng cố dễ hơn một chút, cùng chủ đề.")
            except ValueError as e:
                st.error(str(e))
    d = st.session_state.get(kk)
    if d:
        st.warning(tx("Nội dung do AI tạo, chưa được giáo viên duyệt, chỉ để ôn tập và không tính vào tiến độ hay điểm thành thạo."))
        for t in d.get("nguyen_nhan", [])[:4]:
            st.markdown("- " + tx("Có thể: ") + str(t))
        if d.get("ly_do_de_xuat"):
            st.caption(str(d["ly_do_de_xuat"]))
        for i, q in enumerate(d.get("bai_cung_co", [])[:3]):
            v = st.radio(f"{i + 1}. {q.get('q', '')}", q.get("options", []), index=None, key=f"{kk}_q{i}")
            if v:
                st.markdown(("✅ " if v[:1].upper() == str(q.get("answer", ""))[:1].upper() else "❌ ") + tx("Đáp án AI đề xuất: ") + str(q.get("answer", "")) + " · " + str(q.get("giai_thich", "")))


def _xlsx_report(a, acts, states, rows):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    wb, ws = Workbook(), None
    ws = wb.active
    ws.title = "Ma trận"
    ws.append(["Học sinh"] + [f"HĐ{x['n']} {x['name']}" for x in acts] + ["Tiến độ %", "Thành thạo %"])
    lab = {"xong": ("Hoàn thành", "16A34A"), "dang": ("Đang làm", "EAB308"), "chua": ("Chưa bắt đầu", "9CA3AF"), "qua_han": ("Quá hạn", "DC2626")}
    for r in rows:
        ws.append([r["key"].rsplit(" [", 1)[0]] + [lab[r["cells"][x["n"]]][0] for x in acts] + [r["progress"], "" if r["mastery"] is None else r["mastery"]])
        for j, x in enumerate(acts, 2):
            ws.cell(ws.max_row, j).fill = PatternFill("solid", fgColor=lab[r["cells"][x["n"]]][1])
    for c in ws[1]:
        c.font = Font(bold=True)
    topics = sorted({x["topic"] for x in acts if x["topic"]})
    w2 = wb.create_sheet("Thành thạo theo chủ đề")
    w2.append(["Học sinh"] + topics)
    for r in rows:
        m = cr.mastery(acts, states.get(hs.slug(r["key"]), {}))[0]
        w2.append([r["key"].rsplit(" [", 1)[0]] + [("chưa đủ dữ liệu" if m[t]["pct"] is None else m[t]["pct"]) if t in m else "" for t in topics])
    w3 = wb.create_sheet("Lịch sử làm bài")
    w3.append(["Học sinh", "Nộp lúc", "Thời gian (phút)", "Điểm %", "Câu sai", "Nộp muộn"])
    for r in cr.attempts(cur_auth(), a["id"]):
        w3.append([r["student"].rsplit(" [", 1)[0], r["ts"], round(r["sec"] / 60, 1) if r["sec"] else "", r["pct"], "; ".join(f"{k.upper()}: {', '.join(map(str, v))}" for k, v in r["wrong"].items() if v and k != "a"), "Muộn" if r["late"] else ""])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def student_activities_ui(a):
    """Học sinh: lộ trình hoạt động, tiến độ (hoàn thành) tách riêng với thành thạo (kiến thức), hoạt động kế tiếp, gợi ý có giải thích."""
    au = cur_auth()
    try:
        acts, states = cr.activity_states(au, a["id"])
        if not acts:
            return
        seq = cr.is_sequential(a["id"])
    except (OSError, cr.Denied) as e:
        st.error(str(e) if isinstance(e, cr.Denied) else hs.last_error)
        return
    cells = states.get(hs.slug(au["key"]), {})
    prog, (mast, overall) = cr.progress_pct(acts, cells), cr.mastery(acts, cells)
    n_ok = sum(1 for x in acts if (cells.get(x["n"]) or {}).get("st") == "xong")
    nxt = cr.next_activity(acts, cells)
    st.markdown("#### " + tx("🧭 Lộ trình bài học", "🧭 Learning path"))
    m1, m2, m3 = st.columns(3)
    m1.metric(tx("Tiến độ", "Progress"), f"{prog or 0}%", f"{n_ok}/{len(acts)} " + tx("hoạt động", "activities"), delta_color="off")
    m2.metric(tx("Mức thành thạo", "Mastery"), f"{overall}%" if overall is not None else "–", tx("chưa đủ dữ liệu", "not enough data") if overall is None else None, delta_color="off")
    m3.metric(tx("Hạn nộp", "Due"), a["due"] or "–")
    st.progress((prog or 0) / 100)
    try:
        atts = cr.list_files(au, a["id"], kind=cr.ATT)
    except OSError:
        atts = []
    blocked = False
    for x in acts:
        c = cells.get(x["n"]) or {"st": "chua", "pct": None, "tries": 0}
        ic, lab = _ST[c["st"]]
        extra = (f" · {c['pct']:.0f}%" if c["pct"] is not None else "") + (f" · {c['tries']}/{x['tries']} " + tx("lần", "tries") if x["tries"] and c["tries"] else "")
        c1, c2 = st.columns([6, 2], vertical_alignment="center")
        c1.markdown(f"{ic} {_ACT_ICON.get(x['type'], '📌')} **{x['n']}. {html.escape(x['name'])}** · {lab}{extra}" + ("  ← " + tx("tiếp theo", "next") if nxt and nxt["n"] == x["n"] else "")
                    + f"  \n<span style='opacity:.7'>{html.escape(x['type'])} · {x['mins']} {tx('phút', 'min')} · {tx('đạt từ', 'pass at')} {x['pass_pct']:.0f}%" + (f" · {tx('hạn', 'due')} {x['due']}" if x["due"] else "") + (f" · {html.escape(x['desc'])}" if x["desc"] else "") + "</span>", unsafe_allow_html=True)
        lock = seq and blocked
        linked = cr.activity_files(a["id"], x["n"])
        if linked and not lock:
            file_rows_ui([m for m in atts if m["id"] in linked], f"saf_{a['id']}_{x['n']}", compact=True)
        if x["auto"] == cr.AUTO_FILE and not lock:
            with st.expander(tx("📤 Nộp bài làm cho hoạt động này (chọn tệp rồi bấm Nộp bài)"), expanded=c["st"] in ("chua", "lai")):
                try:
                    mine = cr.activity_submission_files(au, a["id"], x["n"])
                except (OSError, cr.Denied) as e:
                    mine = []
                    st.error(str(e) if isinstance(e, cr.Denied) else hs.last_error)
                if mine:
                    st.caption(tx("Đã nộp (giáo viên sẽ chấm): ") + ", ".join(m["name"] for m in mine))
                    try:
                        ai_review_ui(cr.reviews(au, a["id"], x["n"]))
                    except (OSError, cr.Denied):
                        pass
                upload_ui(a["id"], cr.SUBF, f"suf_{a['id']}_{x['n']}", tx("Chọn tệp bài làm (Word, PDF, ảnh…)"), True, act=x["n"])
        if x["auto"] == cr.AUTO_QUIZ and not lock:
            with st.expander(tx("📝 Làm bài trắc nghiệm và bấm Nộp bài"), expanded=c["st"] in ("chua", "lai")):
                student_quiz_ui(a, x)
        if x["auto"] == cr.AUTO_NONE:
            new = c2.toggle(tx("Đã xong", "Done"), value=c["st"] == "xong", key=f"act_{a['id']}_{x['n']}", disabled=lock)
            if new != (c["st"] == "xong"):
                try:
                    cr.mark_activity(au, a["id"], x["n"], new, _now().strftime("%Y-%m-%d %H:%M"))
                    st.rerun()
                except (OSError, cr.Denied) as e:
                    st.error(str(e) if isinstance(e, cr.Denied) else hs.last_error)
        else:
            msg = "🔒 " + tx("làm sau hoạt động trước", "finish the previous one") if lock else tx({cr.AUTO_QUIZ: "⬇️ Làm và nộp bài ngay bên dưới", cr.AUTO_FILE: "⬇️ Nộp bài ngay bên dưới"}.get(x["auto"], "⬇️ Làm phiếu trả lời ở phần dưới trang"), "Use the section below")
            c2.markdown(f"<span style='color:#7fe3ea;font-size:.9rem;font-weight:600'>{msg}</span>", unsafe_allow_html=True)
        blocked = blocked or (x["req"] and c["st"] != "xong")
    student_ai_help(a, acts, cells)
    recs = cr.recommend(acts, cells, seq)
    if recs:
        with st.expander(tx("💡 Gợi ý học tiếp (và lý do)", "💡 What to do next (and why)"), expanded=True):
            for r in recs:
                st.markdown("- " + r)


def teacher_activity_progress_ui(a, stu):
    """Giáo viên: tổng quan, ma trận học sinh x hoạt động, hoạt động nào chưa làm, chấm bài nộp tệp, chi tiết từng học sinh, xuất Excel (CSV)."""
    try:
        acts, states = cr.activity_states(cur_auth(), a["id"], force=st.button(tx("🔄 Tải lại số liệu hoạt động"), key=f"act_rf_{a['id']}"))
        if not acts:
            return
        seq = cr.is_sequential(a["id"])
    except (OSError, cr.Denied) as e:
        st.error(str(e) if isinstance(e, cr.Denied) else hs.last_error)
        return
    rows = cr.overview(acts, states, stu, a["due"], _now().strftime("%Y-%m-%d"))
    name = lambda k: k.rsplit(" [", 1)[0]
    cnt = {k: sum(1 for r in rows if r["state"] == k) for k in ("xong", "dang", "chua")}
    ms = [r["mastery"] for r in rows if r["mastery"] is not None]
    st.markdown("#### " + tx("📊 Tiến độ và mức thành thạo", "📊 Progress and mastery"))
    c = st.columns(6)
    for col, (lab, v) in zip(c, [("Được giao", len(rows)), ("Hoàn thành", cnt["xong"]), ("Đang làm", cnt["dang"]), ("Chưa bắt đầu", cnt["chua"]),
                                 ("Tiến độ TB", f"{round(sum(r['progress'] for r in rows) / len(rows)) if rows else 0}%"), ("Thành thạo TB", f"{round(sum(ms) / len(ms))}%" if ms else "–")]):
        col.metric(tx(lab), v)
    col_of = {"xong": "#16a34a", "dang": "#eab308", "chua": "#9ca3af", "qua_han": "#dc2626"}
    th = "".join(f"<th title='{html.escape(x['name'])}'>HĐ{x['n']}<br><small>{round(100 * sum(1 for r in rows if r['cells'][x['n']] == 'xong') / len(rows)) if rows else 0}%</small></th>" for x in acts)
    body = "".join(f"<tr><td>{html.escape(name(r['key']))}</td>" + "".join(f"<td style='text-align:center'><span style='color:{col_of[r['cells'][x['n']]]}'>●</span></td>" for x in acts)
                   + f"<td>{r['progress']}%</td><td>{'–' if r['mastery'] is None else str(r['mastery']) + '%'}</td></tr>" for r in sorted(rows, key=lambda r: (r["progress"], name(r["key"]).lower())))
    st.markdown(f"<div style='overflow-x:auto'><table style='width:100%'><tr><th>{tx('Học sinh')}</th>{th}<th>{tx('Tiến độ')}</th><th>{tx('Thành thạo')}</th></tr>{body}</table></div>", unsafe_allow_html=True)
    st.caption(tx("🟢 hoàn thành · 🟡 đang thực hiện · ⚪ chưa bắt đầu · 🔴 quá hạn chưa xong. % dưới HĐ là tỷ lệ học sinh đã hoàn thành hoạt động đó.", "Green done, yellow in progress, grey not started, red overdue."))
    late = [name(r["key"]) for r in rows if r["state"] != "xong" and "qua_han" in r["cells"].values()]
    if late:
        st.warning(tx("Quá hạn chưa hoàn thành: ", "Overdue: ") + ", ".join(sorted(late)))
    fa = [x for x in acts if x["auto"] == cr.AUTO_FILE]
    if fa:
        with st.expander(tx("✍️ Chấm bài nộp tệp", "✍️ Grade file submissions")):
            x = st.selectbox(tx("Hoạt động"), fa, format_func=lambda x: f"{x['n']}. {x['name']}", key=f"gr_a_{a['id']}")
            pend = [r["key"] for r in rows if (states.get(hs.slug(r["key"]), {}).get(x["n"]) or {}).get("st") in ("cho", "xong", "lai")]
            who = st.selectbox(tx("Học sinh đã nộp"), pend, format_func=name, key=f"gr_s_{a['id']}") if pend else None
            if who:
                try:
                    file_rows_ui(cr.activity_submission_files(cur_auth(), a["id"], x["n"], who), f"gf_{a['id']}_{x['n']}_{hs.slug(who)}")
                except (OSError, cr.Denied):
                    pass
                rv = []
                try:
                    rv = cr.reviews(cur_auth(), a["id"], x["n"], who)
                    if rv:
                        ai_review_ui(rv, teacher=True)
                    elif st.button(tx("🤖 AI chấm lỗi sai bài này"), key=f"gr_ai_{a['id']}_{x['n']}_{hs.slug(who)}"):
                        fl = cr.activity_submission_files(cur_auth(), a["id"], x["n"], who)
                        if fl:
                            with st.spinner(tx("AI đang đọc bài…")):
                                m_, d_ = cr.read_file(cur_auth(), fl[-1]["id"])
                                cr.save_review(cur_auth(), a["id"], x["n"], fl[-1]["id"], ai_review_file(x, m_["name"], d_, m_.get("mime", "")), _now().strftime("%Y-%m-%d %H:%M"), student=who)
                            st.rerun()
                except (ValueError, OSError, cr.Denied) as e:
                    st.error(str(e) if not isinstance(e, OSError) else hs.last_error)
                g1, g2 = st.columns(2)
                sc = g1.number_input(tx("Điểm (%)"), 0.0, 100.0, float(round(rv[0]["diem"])) if rv else 70.0, key=f"gr_p_{a['id']}_{hs.slug(who)}_{rv[0]['ts'] if rv else ''}")
                note = g2.text_input(tx("Nhận xét"), key=f"gr_n_{a['id']}", max_chars=200)
                if st.button(tx("💾 Lưu điểm"), key=f"gr_go_{a['id']}", type="primary"):
                    try:
                        cr.grade_activity(cur_auth(), a["id"], x["n"], who, sc, note, _now().strftime("%Y-%m-%d %H:%M"))
                        st.rerun()
                    except (OSError, cr.Denied) as e:
                        st.error(str(e) if isinstance(e, cr.Denied) else hs.last_error)
            else:
                st.caption(tx("Chưa có học sinh nào nộp tệp."))
    if rows:
        who = st.selectbox(tx("Xem chi tiết học sinh"), [r["key"] for r in rows], format_func=name, key=f"ad_{a['id']}")
        cells = states.get(hs.slug(who), {})
        mast, overall = cr.mastery(acts, cells)
        st.dataframe([{tx("Hoạt động"): f"{x['n']}. {x['name']}", tx("Trạng thái"): _ST[(cells.get(x['n']) or {}).get('st', 'chua')][1], tx("Điểm %"): (cells.get(x['n']) or {}).get("pct"),
                       tx("Số lần"): (cells.get(x['n']) or {}).get("tries", 0), tx("Chủ đề"): x["topic"], tx("Mức"): _LV[x["level"]]} for x in acts], hide_index=True, width="stretch")
        att = cr.attempts(cur_auth(), a["id"], who)
        if att:
            st.markdown("**" + tx("Lịch sử làm bài") + "**")
            st.dataframe([{tx("Lần"): i + 1, tx("Nộp lúc"): r["ts"], tx("Thời gian (phút)"): round(r["sec"] / 60, 1) if r["sec"] else "–", tx("Điểm %"): r["pct"],
                           tx("Câu sai"): "; ".join(f"{k.upper()}: {', '.join(map(str, v))}" for k, v in r["wrong"].items() if v and k != "a") or "–", tx("Nộp muộn"): "✔" if r["late"] else ""} for i, r in enumerate(att)],
                         hide_index=True, width="stretch")
            if st.button(tx("🔁 Cho học sinh làm lại phiếu"), key=f"rs_{a['id']}_{hs.slug(who)}"):
                cr.reset_attempts(cur_auth(), a["id"], who)
                st.rerun()
        for t, v in mast.items():
            st.write(f"**{t}**: " + (f"{v['pct']}% ({v['n']} " + tx("hoạt động đã chấm)") if v["pct"] is not None else tx(f"chưa đủ dữ liệu ({v['n']} kết quả)")))
        for r in cr.recommend(acts, cells, seq):
            st.markdown("- " + r)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Học sinh"] + [f"HĐ{x['n']} {x['name']}" for x in acts] + ["Tiến độ %", "Thành thạo %"])
    for r in rows:
        w.writerow([name(r["key"])] + [{"xong": "Hoàn thành", "dang": "Đang làm", "chua": "Chưa bắt đầu", "qua_han": "Quá hạn"}[r["cells"][x["n"]]] for x in acts] + [r["progress"], "" if r["mastery"] is None else r["mastery"]])
    try:
        st.download_button(tx("⬇️ Xuất báo cáo Excel (.xlsx)"), _xlsx_report(a, acts, states, rows), file_name=f"tien_do_{a['id']}.xlsx", mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key=f"act_xl_{a['id']}")
    except ImportError:
        st.caption(tx("Chưa cài openpyxl nên chỉ xuất được CSV."))
    st.download_button(tx("⬇️ Xuất báo cáo (CSV, mở bằng Excel)"), buf.getvalue().encode("utf-8-sig"), file_name=f"tien_do_{a['id']}.csv", mime="text/csv", key=f"act_dl_{a['id']}")


def _assignment_activities(a):
    try:
        return cr.activities(cur_auth(), a["id"])
    except (OSError, cr.Denied):
        return []


def _sheet_split_wanted(au, a, atts):
    """Đề PDF/ảnh + phiếu trả lời, chưa nộp (hoặc đang làm lại): chia đôi màn hình giống Azota."""
    try:
        sh_ = cr.get_sheet(au, a["id"])
        if not sh_ or not any(cr.ext_of(m["name"]) in ("pdf", "png", "jpg", "jpeg") for m in atts) or _exam_blocks(au, atts):
            return False
        done = bool(cr.sheet_results(au, a["id"])) and not st.session_state.get(f"_redo_{a['id']}")
        return not done
    except (OSError, cr.Denied):
        return False


def _default_ui_mode():
    """Thiết bị thật do trình duyệt báo (viewport_component); chưa có thì đoán theo User-Agent."""
    vp = st.session_state.get("_vp")
    if vp in ("phone", "desktop"):
        return vp
    try:
        ua = st.context.headers.get("User-Agent", "") or ""
    except Exception:
        ua = ""
    return "phone" if re.search(r"Mobi|Android|iPhone|iPod", ua) else "desktop"


_PHONE_CSS = """<style>
html{font-size:14.5px !important}
.block-container{padding:2.8rem 0.7rem 3rem 0.7rem !important;max-width:480px !important;margin-left:auto !important;margin-right:auto !important}
[data-testid="stHorizontalBlock"]{flex-wrap:wrap !important}
[data-testid="stHorizontalBlock"]>[data-testid="stColumn"]{min-width:calc(100% - 1rem) !important;flex:1 1 calc(100% - 1rem) !important}
[data-testid="stDataFrame"]{max-width:100%;overflow-x:auto}
.stTabs [data-baseweb="tab-list"]{overflow-x:auto}
div[role="radiogroup"] label{padding:.45rem .9rem !important;font-size:1.08rem !important;}
div[data-testid="stForm"] button[kind="primaryFormSubmit"], div[data-testid="stFormSubmitButton"] button{width:100%;padding:.7rem 1rem;font-size:1.1rem;}
.stTabs [data-baseweb="tab"]{font-size:1.05rem;padding:.7rem 1rem;}
</style>"""


def _unwrap_mobile_media(css):
    """Lấy phần bên trong các khối @media(max-width:560..900px){...} để áp dụng vô điều kiện (chế độ Điện thoại bắt buộc)."""
    out = []
    for m in re.finditer(r"@media\s*\(\s*max-width\s*:\s*(\d+)px\s*\)\s*\{", css):
        if not 560 <= int(m.group(1)) <= 900:
            continue
        i, depth = m.end(), 1
        while i < len(css) and depth:
            depth += {"{": 1, "}": -1}.get(css[i], 0)
            i += 1
        out.append(css[m.end():i - 1])
    return "".join(out)


_st_markdown_orig = st.markdown


def _st_markdown_phone(body, *a, **k):
    """Ở chế độ Điện thoại, mọi <style> có @media(max-width) đều được kèm bản áp dụng luôn, không phụ thuộc độ rộng cửa sổ."""
    try:
        if isinstance(body, str) and "@media" in body and "<style" in body and _ui_mode() == "phone":
            extra = _unwrap_mobile_media(body)
            if extra:
                body = body + "<style>" + extra + "</style>"
    except Exception:
        pass
    return _st_markdown_orig(body, *a, **k)


st.markdown = _st_markdown_phone


def _viewport_component():
    import os
    d = os.path.join(os.path.dirname(os.path.abspath(__file__)), "viewport_component")
    if not os.path.isfile(os.path.join(d, "index.html")):
        return None
    try:
        return components.declare_component("molsnap_viewport", path=d)
    except Exception:
        return None


_VP_CMP = _viewport_component()


def _ui_mode():
    """Giao diện đang dùng: học sinh chọn ở thanh bên (Tự động / Máy tính / Điện thoại); 'Tự động' đoán theo trình duyệt."""
    pref = st.session_state.get("_ui_pref", "auto")
    return pref if pref in ("desktop", "phone") else _default_ui_mode()


def _set_ui_pref(v):
    st.session_state["_ui_pref"] = v


_RATIOS = {"exam": ([3, 2], "Đề rộng hơn", "Exam wider"), "even": ([1, 1], "Cân bằng", "Balanced"), "sheet": ([2, 3], "Phiếu rộng hơn", "Sheet wider")}


def _sheet_with_exam(a, atts, split):
    if not split:
        answer_sheet_ui(a, atts)
        return
    au, aid = cur_auth(), a["id"]
    mode = _ui_mode()
    try:
        started = bool(cr.asg_minutes(aid)) and cr.get_start(au, aid) is not None
    except (OSError, cr.Denied):
        started = False
    with st.expander(tx("⚙️ Điều chỉnh giao diện", "⚙️ Adjust the layout"), expanded=False):
        b1, b2 = st.columns(2)
        b1.button(tx("💻 Giao diện máy tính", "💻 Computer layout"), key=f"ui_d_{aid}", disabled=started or mode == "desktop", use_container_width=True, on_click=_set_ui_pref, args=("desktop",))
        b2.button(tx("📱 Giao diện điện thoại", "📱 Phone layout"), key=f"ui_p_{aid}", disabled=started or mode == "phone", use_container_width=True, on_click=_set_ui_pref, args=("phone",))
        if "_ui_h" not in st.session_state:
            st.session_state["_ui_h"] = 640 if mode == "phone" else 780
        st.slider(tx("Chiều cao khung đề / phiếu (px)", "Panel height (px)"), 480, 1100, step=20, key="_ui_h", disabled=started)
        if mode == "desktop":
            st.radio(tx("Độ rộng hai khung", "Panel widths"), list(_RATIOS), format_func=lambda k: tx(_RATIOS[k][1], _RATIOS[k][2]), horizontal=True, key="_ui_ratio", disabled=started)
        st.caption(tx("Chọn xong trước khi bấm Bắt đầu; đang làm bài thì khóa để không mất đáp án đã chọn. Cũng đổi được ở thanh bên: mục Giao diện.", "Set this before you start; it is locked during the test so no answers are lost. Also available in the sidebar."))
    h = int(st.session_state.get("_ui_h", 780))
    if mode == "phone":
        t_exam, t_sheet = st.tabs([tx("📄 Đề bài", "📄 Exam"), tx("✍️ Phiếu trả lời", "✍️ Answer sheet")])
        with t_exam:
            left = st.container(height=h)
        with t_sheet:
            answer_sheet_ui(a, atts, side=left)
        return
    c_exam, c_sheet = st.columns(_RATIOS.get(st.session_state.get("_ui_ratio", "exam"), _RATIOS["exam"])[0])
    with c_exam:
        st.caption(tx("📄 ĐỀ BÀI (cuộn trong khung)", "📄 EXAM (scroll inside the frame)"))
        left = st.container(height=h)
    with c_sheet:
        st.caption(tx("✍️ PHIẾU TRẢ LỜI", "✍️ ANSWER SHEET"))
        with st.container(height=h):
            answer_sheet_ui(a, atts, side=left)


def _hide_exam_files(au, a, atts):
    """Bài kiểm tra: không cho xem/tải đề trước khi làm bài. Đề chỉ hiện trong phiếu sau khi bấm Bắt đầu;
    nếu đề không ghép được vào phiếu thì chỉ cho xem sau khi đã bắt đầu."""
    if a.get("cat") != cr.TEST:
        return False
    try:
        if _exam_blocks(au, atts):
            return True
        return not (a.get("mins") and cr.get_start(au, a["id"]) is not None)
    except (OSError, cr.Denied):
        return True


def student_files_ui(a):
    """Tệp giáo viên đính kèm, phiếu trả lời và khu nộp tệp. Bài đã chia hoạt động thì các phần này nằm trong thẻ hoạt động, không lặp lại ở dưới."""
    au = cur_auth()
    try:
        atts = cr.list_files(au, a["id"], kind=cr.ATT)
    except OSError:
        st.error(hs.last_error)
        return
    acts = _assignment_activities(a)
    if acts:
        linked = {i for x in acts for i in cr.activity_files(a["id"], x["n"])}
        rest = [m for m in atts if m["id"] not in linked]          # tệp chưa gắn hoạt động nào: thu gọn, không chiếm chỗ
        if rest and not _hide_exam_files(au, a, rest):
            with st.expander(tx("📎 Tài liệu chung của bài", "📎 Shared files"), expanded=False):
                file_rows_ui(rest, f"sa_{a['id']}", compact=True)
        if any(x["auto"] == cr.AUTO_SHEET for x in acts):          # chỉ hiện phiếu khi có hoạt động làm phiếu
            _sheet_with_exam(a, atts, _sheet_split_wanted(au, a, atts))
        return
    try:
        is_ws = bool(_worksheet_of(au, atts, cr.get_sheet(au, a["id"])))
    except (OSError, cr.Denied):
        is_ws = False
    split = bool(atts) and not is_ws and _sheet_split_wanted(au, a, atts)
    if atts and not is_ws:
        st.markdown("#### " + (tx("📝 Làm bài kiểm tra", "📝 Take the test") if a.get("cat") == cr.TEST else tx("📝 Làm bài luyện tập", "📝 Practice task")))
        if not split and not _hide_exam_files(au, a, atts):
            file_rows_ui(atts, f"sa_{a['id']}", compact=True)
    _sheet_with_exam(a, atts, split)
    if a.get("cat") == cr.TEST:          # bài kiểm tra: không có khu nộp tệp, chỉ làm trên phiếu
        return


def _cat_label(c):
    return tx("📝 Kiểm tra", "📝 Test") if c == cr.TEST else tx("📘 Luyện tập", "📘 Practice")


def practice_assign_ui(cat=None):
    cat = cat or cr.PRACTICE
    au = cur_auth()
    if not cr.is_student(au):
        if cr.is_teacher(au):
            st.info(tx("Tài khoản giáo viên không làm bài. Giao bài và xem kết quả ở tab Lịch sử tra cứu.",
                       "Teacher accounts do not take assignments. Assign work and see results in the History tab."))
        else:
            st.info(tx("Cần đăng nhập để làm bài giáo viên giao và lưu kết quả.",
                       "Log in to do assignments and save your results."))
            if st.button(tx("🔐 Đăng nhập / Tham gia lớp", "🔐 Log in / Join a class"), key="pa_login", type="primary"):
                auth_dialog()
        return
    acct = {"cls": au["cls"]}
    me = au["key"]
    try:
        asgs = cr.assignments(au, au["cls"])
    except OSError:
        st.error(tx("Không đọc được bài giao: ", "Cannot read assignments: ") + hs.last_error)
        return
    asgs = [x for x in asgs if x["cat"] == cat]
    if not asgs:
        st.info(tx(f"Lớp {acct['cls']} chưa có bài kiểm tra nào.", f"Class {acct['cls']} has no tests yet.") if cat == cr.TEST
                else tx(f"Lớp {acct['cls']} chưa có bài luyện tập nào.", f"Class {acct['cls']} has no practice sets yet."))
        return
    a = st.selectbox(tx("Chọn bài", "Choose an assignment"), asgs, key=f"asg_pick_{cat}",
                     format_func=lambda x: (f"[{x['kind']}] " if x["kind"] else "") + x["title"] + (f" · ⏱️ {x['mins']} {tx('phút', 'min')}" if x["mins"] else "") + (f" · {tx('hạn', 'due')} {x['due']}" if x["due"] else ""))
    student_options_ui(a)
    student_activities_ui(a)
    student_files_ui(a)
    if not a["questions"]:
        return
    try:
        prog = cr.progress(a, cr.submissions(au, aid=a["id"])).get(me, {})
    except OSError:
        st.error(hs.last_error)
        return
    qs = a["questions"]
    stat = [prog.get(cr.qkey(x)) for x in qs]
    n_done = sum(1 for s_ in stat if s_ and (s_["ok"] or s_["tries"] >= MAX_TRIES))
    n_ok = sum(1 for s_ in stat if s_ and s_["ok"])
    st.progress(n_done / max(1, len(qs)), text=tx(f"Đã xong {n_done}/{len(qs)} câu · đúng {n_ok}", f"Done {n_done}/{len(qs)} · correct {n_ok}"))
    key = f"asg_sel_{a['id']}"
    if key not in st.session_state:
        st.session_state[key] = next((i for i, s_ in enumerate(stat) if not (s_ and (s_["ok"] or s_["tries"] >= MAX_TRIES))), 0)
    idx = st.selectbox(tx("Câu hỏi", "Question"), list(range(len(qs))), key=key, format_func=lambda i: _q_label(i, qs[i], stat[i]))
    spec = qs[idx]
    if spec["n"] not in bank_by_name():
        st.warning(tx("Câu này không còn trong ngân hàng đề.", "This question is no longer in the question bank."))
        return
    cur = st.session_state.get("pq")
    if not cur or cur["aid"] != a["id"] or cr.qkey(cur["spec"]) != cr.qkey(spec):
        st.session_state.pq = new_qstate(spec, a["id"], stat[idx])
    render_question(st.session_state.pq, allow_hints=a["hints"], next_cb=_go_next_asg, next_args=(a["id"], idx, len(qs)))


def practice_ui():
    practice_assign_ui(cr.PRACTICE)


# ---------------- Đánh giá độ chính xác (giáo viên / nhóm nghiên cứu) ----------------
def parse_truth(text):
    rows = {}
    for line in (text or "").splitlines():
        parts = [p.strip() for p in line.replace(";", ",").split(",")]
        if len(parts) >= 2 and parts[0] and parts[1]:
            rows[parts[0]] = (parts[1], parts[2] if len(parts) > 2 else "")
    return rows


def bench_row(pred, truth):
    mp, mt = Chem.MolFromSmiles(pred or ""), Chem.MolFromSmiles(truth)
    if mp is None or mt is None:
        return {"hop_le": False, "khop_cong_thuc": False, "khop_cau_tao": False, "khop_hoan_toan": False}
    return {"hop_le": True, "khop_cong_thuc": formula_of(mp) == formula_of(mt),
            "khop_cau_tao": noiso(mp) == noiso(mt),
            "khop_hoan_toan": Chem.MolToSmiles(mp) == Chem.MolToSmiles(mt)}


def bench_summary(rows):
    n = len(rows)
    pct = lambda k: round(100 * sum(1 for r in rows if r[k]) / n, 1) if n else 0
    return {"n": n, "hop_le": pct("hop_le"), "khop_cong_thuc": pct("khop_cong_thuc"),
            "khop_cau_tao": pct("khop_cau_tao"), "khop_hoan_toan": pct("khop_hoan_toan"),
            "tb_giay": round(sum(r["giay"] for r in rows) / n, 1) if n else 0}


def bench_ui():
    code = st.secrets.get("TEACHER_CODE", "")
    if code and st.text_input("Mã giáo viên", type="password", key="bm_code") != code:
        st.info("Tab này dành cho giáo viên hoặc nhóm nghiên cứu. Nhập mã giáo viên để dùng.")
        return
    st.markdown("Tải lên một bộ ảnh đã biết đáp án để đo **độ chính xác nhận dạng**. Kết quả có thể đưa vào báo cáo đề tài.")
    files = st.file_uploader("Ảnh kiểm thử", type=["jpg", "jpeg", "png", "webp"], accept_multiple_files=True, key="bm_files")
    up = st.file_uploader("File đáp án CSV (tên_file, SMILES, nhóm)", type=["csv", "txt"], key="bm_csv")
    txt = st.text_area("Hoặc dán đáp án, mỗi dòng: tên_file, SMILES, nhóm", height=130, key="bm_truth",
                       placeholder="03_toluen.jpg, Cc1ccccc1, benzen\n06_etyl_axetat.jpg, CCOC(C)=O, công thức khung")
    method = st.radio("Phương pháp đọc ảnh", ["Đồ thị nguyên tử (trung thực với bài vẽ)", "SMILES trực tiếp"], horizontal=True, key="bm_method")
    src = up.getvalue().decode("utf-8-sig", errors="ignore") if up else txt
    truth = parse_truth(src)
    todo = [f for f in (files or []) if f.name in truth][:BENCH_MAX]
    if files and truth:
        st.caption(f"Có {len(todo)}/{len(files)} ảnh khớp tên trong file đáp án (tối đa {BENCH_MAX} ảnh mỗi lần chạy).")
    if st.button("Chạy đánh giá", type="primary", disabled=not todo, key="bm_go"):
        rows, bar = [], st.progress(0.0, text="Đang chạy…")
        for i, f in enumerate(todo):
            t0 = time.time()
            pred, err = "", ""
            try:
                pred = transcribe_student(f.getvalue())[0] if method.startswith("Đồ thị") else to_smiles(f.getvalue(), "")
            except Exception as e:
                err = type(e).__name__
            tr, grp = truth[f.name]
            r = {"tep": f.name, "nhom": grp, "dap_an": tr, "phuong_phap": "do_thi" if method.startswith("Đồ thị") else "smiles", "ket_qua_may": pred, "loi": err, "giay": round(time.time() - t0, 1)}
            r.update(bench_row(pred, tr))
            rows.append(r)
            bar.progress((i + 1) / len(todo), text=f"Đã xử lý {i + 1}/{len(todo)}")
        st.session_state.bm = rows
    rows = st.session_state.get("bm")
    if rows:
        sm = bench_summary(rows)
        a, b, c, d = st.columns(4)
        a.metric("Số ảnh", sm["n"])
        b.metric("Khớp cấu tạo", f"{sm['khop_cau_tao']}%")
        c.metric("Khớp công thức PT", f"{sm['khop_cong_thuc']}%")
        d.metric("SMILES hợp lệ", f"{sm['hop_le']}%")
        st.caption(f"Khớp hoàn toàn (kể cả lập thể): {sm['khop_hoan_toan']}% · thời gian trung bình: {sm['tb_giay']} giây/ảnh")
        grp = sorted({r["nhom"] for r in rows if r["nhom"]})
        if grp:
            st.markdown("**Theo nhóm nét vẽ**")
            st.dataframe([{"Nhóm": g, **{k: v for k, v in bench_summary([r for r in rows if r["nhom"] == g]).items()
                                         if k in ("n", "khop_cau_tao", "khop_cong_thuc", "hop_le")}} for g in grp],
                         hide_index=True, width="stretch")
        hl_table(rows)
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
        st.download_button("⬇️ Tải bảng kết quả (CSV)", buf.getvalue().encode("utf-8-sig"), file_name="ket_qua_danh_gia.csv",
                           mime="text/csv", key="bm_dl")
    st.caption("Khớp cấu tạo: SMILES máy đọc được và đáp án giống nhau về cấu tạo (RDKit chuẩn hóa trước khi so sánh).")


# ---------------- Sơ đồ tư duy ----------------
MM_COLORS = ["#e11d48", "#f59e0b", "#16a34a", "#0ccdb5", "#0baaca", "#58aeee", "#14b8a6", "#f97316"]
MM_FONT = "Arial, Helvetica, sans-serif"

MM_PROMPT = """Bạn là giáo viên Hóa học THPT Việt Nam. Hãy lập SƠ ĐỒ TƯ DUY cho chủ đề được yêu cầu, đúng nội dung SGK Việt Nam.
Chỉ trả về MỘT đối tượng JSON, không markdown:
{"chu_de":"tên chủ đề ngắn gọn","chat_smiles":"SMILES nếu chủ đề là MỘT chất cụ thể (ví dụ etanol), nếu là nhóm chất hoặc khái niệm thì null",
"nhanh":[{"ten":"tên nhánh, tối đa 24 ký tự","y":["ý ngắn, tối đa 80 ký tự"]}]}
Quy tắc:
- Chọn các nhánh phù hợp chủ đề, ví dụ: Khái niệm và cấu tạo, Danh pháp, Tính chất vật lí, Tính chất hóa học, Điều chế, Ứng dụng, Nhận biết, Lưu ý. Với chủ đề phản ứng thì dùng: Định nghĩa, Điều kiện, Ví dụ, Quy tắc, Nhận biết.
- Mỗi ý ngắn gọn, dễ nhớ. Viết công thức bằng chữ thường (CH3-CH2-OH). Phương trình viết dạng: A + B → C (điều kiện).
- KHÔNG nêu số lượng đồng phân hay khối lượng mol (bộ máy tính toán sẽ thêm riêng). Không bịa số liệu."""


def _wrap(text, width):
    lines, cur = [], ""
    for w in str(text).split():
        if len(cur) + len(w) + (1 if cur else 0) <= width:
            cur = (cur + " " + w).strip()
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines or [""]


def _tint(hexc, a=0.12):
    r, g, b = int(hexc[1:3], 16), int(hexc[3:5], 16), int(hexc[5:7], 16)
    return f"rgba({r},{g},{b},{a})"


def mindmap_layout(title, branches):
    """Tính vị trí mọi khung và đường nối (đơn vị px). Dùng chung cho SVG, PowerPoint, draw.io và FreeMind."""
    LEAF_W, LH = 30, 19
    cw_leaf, cw_br, cw_root = 7.9, 9.8, 14.0
    root_lines = _wrap(title, 16)
    rw = max(len(x) for x in root_lines) * cw_root + 56
    rh = len(root_lines) * 28 + 36
    items = []
    for i, b in enumerate(branches):
        blines = _wrap(b["ten"], 18)
        bw = max(len(x) for x in blines) * cw_br + 36
        bh = len(blines) * 22 + 20
        leaves = []
        for t in b.get("y", []):
            ll = _wrap(t, LEAF_W)
            leaves.append((t, ll, max(len(x) for x in ll) * cw_leaf + 24, len(ll) * LH + 14))
        block = sum(l[3] for l in leaves) + 8 * max(0, len(leaves) - 1)
        items.append({"b": b, "blines": blines, "bw": bw, "bh": bh, "leaves": leaves, "block": block,
                      "h": max(block, bh), "color": b.get("color") or MM_COLORS[i % len(MM_COLORS)]})
    half = (len(items) + 1) // 2
    sides = {"R": items[:half], "L": items[half:]}
    GAP, MARG = 28, 50
    tot = {k: sum(x["h"] for x in v) + GAP * max(0, len(v) - 1) for k, v in sides.items()}
    H = max(max(tot.values()), rh) + 2 * MARG
    reach = 0
    for v in sides.values():
        for x in v:
            reach = max(reach, 70 + x["bw"] + 55 + max([l[2] for l in x["leaves"]] or [0]))
    W = 2 * (rw / 2 + reach + MARG)
    cx, cy = W / 2, H / 2
    nodes = [{"id": "n0", "kind": "root", "x": cx - rw / 2, "y": cy - rh / 2, "w": rw, "h": rh, "text": title,
              "lines": root_lines, "color": "#16929f", "side": None, "parent": None}]
    edges, k = [], 1
    for side, v in sides.items():
        sgn = 1 if side == "R" else -1
        y = cy - tot[side] / 2
        for x in v:
            col, yb = x["color"], y + x["h"] / 2
            bx0 = cx + sgn * (rw / 2 + 70)
            bx1 = bx0 + sgn * x["bw"]
            bid = f"n{k}"
            k += 1
            nodes.append({"id": bid, "kind": "branch", "x": min(bx0, bx1), "y": yb - x["bh"] / 2, "w": x["bw"], "h": x["bh"],
                          "text": x["b"]["ten"], "lines": x["blines"], "color": col, "side": side, "parent": "n0"})
            edges.append({"a": "n0", "b": bid, "color": col, "width": 5, "x1": cx + sgn * rw / 2, "y1": cy, "x2": bx0, "y2": yb, "side": side})
            ly = y + (x["h"] - x["block"]) / 2
            lx0 = bx1 + sgn * 55
            for text, ll, lw, lh in x["leaves"]:
                lid = f"n{k}"
                k += 1
                nodes.append({"id": lid, "kind": "leaf", "x": lx0 if side == "R" else lx0 - lw, "y": ly, "w": lw, "h": lh,
                              "text": text, "lines": ll, "color": col, "side": side, "parent": bid})
                edges.append({"a": bid, "b": lid, "color": col, "width": 2.5, "x1": bx1, "y1": yb, "x2": lx0, "y2": ly + lh / 2, "side": side})
                ly += lh + 8
            y += x["h"] + GAP
    return {"W": W, "H": H, "nodes": nodes, "edges": edges}


def svg_from_layout(L):
    esc = html.escape
    W, H = L["W"], L["H"]
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W:.0f}" height="{H:.0f}" viewBox="0 0 {W:.0f} {H:.0f}" '
           f'font-family="{MM_FONT}"><defs><linearGradient id="rg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#16929f"/>'
           f'<stop offset="1" stop-color="#14b8a6"/></linearGradient></defs><rect width="100%" height="100%" fill="#ffffff"/>']
    for e in L["edges"]:
        xm = (e["x1"] + e["x2"]) / 2
        out.append(f'<path d="M{e["x1"]:.1f} {e["y1"]:.1f} C{xm:.1f} {e["y1"]:.1f} {xm:.1f} {e["y2"]:.1f} {e["x2"]:.1f} {e["y2"]:.1f}" '
                   f'fill="none" stroke="{e["color"]}" stroke-width="{e["width"]}" stroke-linecap="round"/>')
    texts = []
    for n in L["nodes"]:
        x, y, w, h, col = n["x"], n["y"], n["w"], n["h"], n["color"]
        cxn, cyn = x + w / 2, y + h / 2
        if n["kind"] == "root":
            out.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="{h / 2:.1f}" fill="url(#rg)"/>')
            ty = cyn - len(n["lines"]) * 28 / 2 + 21
            for j, ln in enumerate(n["lines"]):
                texts.append(f'<text x="{cxn:.1f}" y="{ty + j * 28:.1f}" text-anchor="middle" font-size="24" font-weight="800" fill="#fff">{esc(ln)}</text>')
        elif n["kind"] == "branch":
            out.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="14" fill="{col}"/>')
            ty = cyn - len(n["lines"]) * 22 / 2 + 16
            for j, ln in enumerate(n["lines"]):
                texts.append(f'<text x="{cxn:.1f}" y="{ty + j * 22:.1f}" text-anchor="middle" font-size="17" font-weight="700" fill="#fff">{esc(ln)}</text>')
        else:
            out.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="10" fill="{_tint(col)}" stroke="{col}" stroke-width="1.5"/>')
            for j, ln in enumerate(n["lines"]):
                texts.append(f'<text x="{x + 12:.1f}" y="{y + 7 + 19 * (j + 1) - 5:.1f}" font-size="15" fill="#22343d">{esc(ln)}</text>')
    return "".join(out + texts) + "</svg>"


def mindmap_svg(title, branches):
    L = mindmap_layout(title, branches)
    return svg_from_layout(L), L["W"], L["H"]


def _blend(hexc, a=0.12):
    r, g, b = int(hexc[1:3], 16), int(hexc[3:5], 16), int(hexc[5:7], 16)
    return "{:02x}{:02x}{:02x}".format(*(round(c * a + 255 * (1 - a)) for c in (r, g, b)))


def mm_pptx_bytes(L):
    """PowerPoint: mỗi khung là hình có chữ sửa được, đường nối dính vào khung nên kéo khung thì đường nối đi theo."""
    try:
        from pptx import Presentation
        from pptx.dml.color import RGBColor
        from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
        from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
        from pptx.util import Emu, Pt
    except ImportError:
        return None
    E = 9525
    prs = Presentation()
    prs.slide_width, prs.slide_height = Emu(int(L["W"] * E)), Emu(int(L["H"] * E))
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    rgb = lambda h: RGBColor.from_string(h.lstrip("#").upper())
    shapes = {}
    for n in L["nodes"]:
        shp = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Emu(int(n["x"] * E)), Emu(int(n["y"] * E)), Emu(int(n["w"] * E)), Emu(int(n["h"] * E)))
        shp.adjustments[0] = min(0.5, (n["h"] / 2 if n["kind"] == "root" else (14 if n["kind"] == "branch" else 10)) / min(n["w"], n["h"]))
        shp.shadow.inherit = False
        shp.fill.solid()
        if n["kind"] == "leaf":
            shp.fill.fore_color.rgb = RGBColor.from_string(_blend(n["color"]).upper())
            shp.line.color.rgb = rgb(n["color"])
            shp.line.width = Pt(1.2)
        else:
            shp.fill.fore_color.rgb = rgb(n["color"])
            shp.line.fill.background()
        tf = shp.text_frame
        tf.word_wrap = True
        tf.vertical_anchor = MSO_ANCHOR.MIDDLE
        tf.margin_left = tf.margin_right = Emu(int(10 * E))
        tf.margin_top = tf.margin_bottom = Emu(int(4 * E))
        para = tf.paragraphs[0]
        para.alignment = PP_ALIGN.LEFT if n["kind"] == "leaf" else PP_ALIGN.CENTER
        run = para.add_run()
        run.text = n["text"]
        run.font.name = "Arial"
        run.font.size = Pt({"root": 18, "branch": 13, "leaf": 11}[n["kind"]])
        run.font.bold = n["kind"] != "leaf"
        run.font.color.rgb = RGBColor(0x1F, 0x29, 0x37) if n["kind"] == "leaf" else RGBColor(255, 255, 255)
        shapes[n["id"]] = shp
    tree = slide.shapes._spTree
    for e in L["edges"]:
        c = slide.shapes.add_connector(MSO_CONNECTOR.CURVE, Emu(int(e["x1"] * E)), Emu(int(e["y1"] * E)), Emu(int(e["x2"] * E)), Emu(int(e["y2"] * E)))
        right = e["side"] == "R"
        c.begin_connect(shapes[e["a"]], 3 if right else 1)
        c.end_connect(shapes[e["b"]], 1 if right else 3)
        c.line.color.rgb = rgb(e["color"])
        c.line.width = Pt(e["width"] * 0.75)
        tree.remove(c._element)
        tree.insert(2, c._element)  # đưa đường nối xuống dưới các khung
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


def mm_drawio(L):
    """File .drawio (mở bằng app.diagrams.net hoặc draw.io Desktop)."""
    def attr(t):
        return html.escape(html.escape(str(t), quote=False), quote=True)
    cells = ['<mxCell id="0"/>', '<mxCell id="1" parent="0"/>']
    for n in L["nodes"]:
        if n["kind"] == "root":
            st_ = "rounded=1;arcSize=50;whiteSpace=wrap;html=1;fillColor=#16929f;strokeColor=none;fontColor=#ffffff;fontStyle=1;fontSize=18;"
        elif n["kind"] == "branch":
            st_ = f"rounded=1;arcSize=30;whiteSpace=wrap;html=1;fillColor={n['color']};strokeColor=none;fontColor=#ffffff;fontStyle=1;fontSize=13;"
        else:
            st_ = (f"rounded=1;arcSize=20;whiteSpace=wrap;html=1;fillColor=#{_blend(n['color'])};strokeColor={n['color']};"
                   "fontColor=#22343d;fontSize=11;align=left;spacingLeft=6;")
        cells.append(f'<mxCell id="{n["id"]}" value="{attr(n["text"])}" style="{st_}" vertex="1" parent="1">'
                     f'<mxGeometry x="{n["x"]:.0f}" y="{n["y"]:.0f}" width="{n["w"]:.0f}" height="{n["h"]:.0f}" as="geometry"/></mxCell>')
    for i, e in enumerate(L["edges"]):
        ex, nx = ("1", "0") if e["side"] == "R" else ("0", "1")
        cells.append(f'<mxCell id="e{i}" style="curved=1;endArrow=none;html=1;strokeColor={e["color"]};strokeWidth={e["width"]};'
                     f'exitX={ex};exitY=0.5;entryX={nx};entryY=0.5;" edge="1" parent="1" source="{e["a"]}" target="{e["b"]}">'
                     '<mxGeometry relative="1" as="geometry"/></mxCell>')
    return ('<mxfile host="app.diagrams.net"><diagram name="So do tu duy" id="mm1"><mxGraphModel grid="1" gridSize="10" page="0">'
            "<root>" + "".join(cells) + "</root></mxGraphModel></diagram></mxfile>")


def mm_freemind(L):
    """File .mm (FreeMind) mở được bằng XMind, Freeplane, MindManager, Mindomo."""
    q = lambda t: html.escape(str(t), quote=True)
    root = L["nodes"][0]
    out = [f'<map version="1.0.1"><node TEXT="{q(root["text"])}">']
    for b in [n for n in L["nodes"] if n["kind"] == "branch"]:
        pos = "right" if b["side"] == "R" else "left"
        out.append(f'<node TEXT="{q(b["text"])}" POSITION="{pos}" COLOR="{b["color"]}">')
        out += [f'<node TEXT="{q(l["text"])}"/>' for l in L["nodes"] if l["parent"] == b["id"]]
        out.append("</node>")
    out.append("</node></map>")
    return "".join(out)


def rows_to_branches(rows):
    """Bảng chỉnh sửa (Nhánh, Ý) -> danh sách nhánh. Dòng không ghi nhánh thì thuộc nhánh ngay trên."""
    order, data = [], {}
    for r_ in rows:
        n = str(r_.get("Nhánh") or "").strip()
        y = str(r_.get("Ý") or "").strip()
        if not n and not y:
            continue
        n = n or (order[-1] if order else "Nhánh mới")
        if n not in data:
            data[n] = []
            order.append(n)
        if y:
            data[n].append(y[:100])
    return [{"ten": n[:28], "y": data[n], **({"color": "#57817f"} if n.startswith("Số liệu (máy tính)") else {})} for n in order[:10]]


def mm_outline(title, branches):
    lines = [f"# {title}"]
    for b in branches:
        lines.append(f"\n## {b['ten']}")
        lines += [f"- {t}" for t in b.get("y", [])]
    return "\n".join(lines)


def mm_clean(raw):
    """Giữ sơ đồ gọn: tối đa 8 nhánh, 5 ý mỗi nhánh, cắt câu quá dài."""
    out = []
    wl, yl = (28, 100) if i18n.lang() == "vi" else (48, 180)   # chữ song ngữ dài hơn
    for b in (raw.get("nhanh") or [])[:8]:
        ten = str(b.get("ten", "")).strip()[:wl]
        ys = [str(t).strip()[:yl] for t in (b.get("y") or []) if str(t).strip()][:5]
        if ten and ys:
            out.append({"ten": ten, "y": ys})
    return out


def mm_engine_facts(smiles):
    """Số liệu do RDKit và bộ máy đồng phân tính, không phải AI."""
    m, _ = parse_student(smiles or "")
    if m is None:
        return None
    f = formula_of(m)
    facts = [f"Công thức phân tử: {pretty(f)}", f"Khối lượng mol: {Descriptors.MolWt(m):.2f} g/mol",
             "Nhóm chức / loại: " + ", ".join(iso_labels(m))]
    counts, nH = mol_counts(m)
    if sum(counts.values()) <= 10 and all(e in VALENCE for e in counts):
        try:
            res = build_iso_result(hill_key(counts, nH), None, dict(PRESETS["mono"]))
            if res["ok"] and res["kept"]:
                k = res["kept"]
                facts.append(f"Số đồng phân cấu tạo đơn chức mạch hở của {pretty(f)}: {len(k)} (kể cả lập thể: {sum(x['stereo'] for x in k)})")
        except Exception:
            pass
    return facts


MM_PAGE = """<div style="font-family:Arial,sans-serif"><button id="fs" type="button" style="background:#0b7f91;color:#fff;border:0;border-radius:10px;padding:11px 18px;font-weight:700;font-size:15px;cursor:pointer;margin-right:8px">⛶ Xem toàn màn hình</button><button id="dl" style="background:#1f7a4d;color:#fff;border:0;border-radius:10px;padding:11px 18px;font-weight:700;font-size:15px;cursor:pointer">⬇️ Tải ảnh PNG</button>
<span id="msg" style="margin-left:10px;font-size:13px;color:#555"></span>
<div id="view"><div id="box" style="overflow:auto;border:1px solid #d6ece5;border-radius:12px;margin-top:8px;background:#fff"><div style="width:max-content;max-width:100%">__SVG__</div></div><div id="bar" style="display:none;gap:8px;justify-content:center;flex-wrap:wrap;padding:8px;border-top:1px solid #d6ece5"><button id="zo" type="button" style="font:700 15px Arial;padding:10px 16px;border-radius:9px;border:1px solid #0b7f91;background:#fff;color:#0b5f6d;cursor:pointer">➖ Thu nhỏ</button><button id="zf" type="button" style="font:700 15px Arial;padding:10px 16px;border-radius:9px;border:1px solid #0b7f91;background:#fff;color:#0b5f6d;cursor:pointer">Vừa màn hình</button><button id="zi" type="button" style="font:700 15px Arial;padding:10px 16px;border-radius:9px;border:1px solid #0b7f91;background:#fff;color:#0b5f6d;cursor:pointer">➕ Phóng to</button><button id="fx" type="button" style="font:700 15px Arial;padding:10px 16px;border-radius:9px;border:1px solid #0b7f91;background:#fff;color:#0b5f6d;cursor:pointer">✖ Thoát</button></div></div>
<div id="prev" style="display:none;margin-top:10px;text-align:center"><div style="font-size:13px;color:#555;margin-bottom:6px">Nếu máy không tự tải, nhấn giữ vào ảnh bên dưới rồi chọn "Tải ảnh xuống" hoặc "Lưu ảnh".</div><img id="pimg" style="max-width:100%;border:1px solid #ddd;border-radius:8px"></div></div>
<script>
(function () {
  var W = __W__, H = __H__, msg = document.getElementById("msg");
  function say(t) { msg.textContent = t || ""; }
  document.getElementById("dl").onclick = function () {
    say("Đang tạo ảnh…");
    try {
      var s = document.querySelector("svg"), x = new XMLSerializer().serializeToString(s), i = new Image();
      // điện thoại giới hạn kích thước canvas: cạnh dài tối đa 3000 px và tối đa 8 triệu điểm ảnh
      var k = Math.min(2, 3000 / Math.max(W, H), Math.sqrt(8000000 / (W * H)));
      i.onerror = function () { say("Không tạo được ảnh. Hãy dùng nút SVG bên dưới."); };
      i.onload = function () {
        var c = document.createElement("canvas"); c.width = Math.max(1, Math.round(W * k)); c.height = Math.max(1, Math.round(H * k));
        var g = c.getContext("2d"); g.fillStyle = "#fff"; g.fillRect(0, 0, c.width, c.height); g.drawImage(i, 0, 0, c.width, c.height);
        c.toBlob(function (b) {
          if (!b) { say("Máy không tạo được ảnh PNG (hết bộ nhớ). Hãy dùng nút SVG bên dưới."); return; }
          var url = URL.createObjectURL(b);
          document.getElementById("pimg").src = url; document.getElementById("prev").style.display = "block";
          var file = null; try { file = new File([b], "so_do_tu_duy.png", { type: "image/png" }); } catch (e) { }
          var mobile = /Android|iPhone|iPad|iPod/i.test(navigator.userAgent);
          function plain() {
            var a = document.createElement("a"); a.href = url; a.download = "so_do_tu_duy.png"; a.style.display = "none"; document.body.appendChild(a); a.click();
            setTimeout(function () { document.body.removeChild(a); }, 1000); say("Đã tạo ảnh. Nếu chưa thấy tệp, nhấn giữ vào ảnh bên dưới để lưu.");
          }
          if (mobile && file && navigator.canShare && navigator.canShare({ files: [file] })) {
            navigator.share({ files: [file], title: "Sơ đồ tư duy" }).then(function () { say(""); }).catch(function (e) { if (e && e.name === "AbortError") say(""); else plain(); });
          } else plain();
        }, "image/png");
      };
      i.src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(x);
    } catch (e) { say("Lỗi: " + e); }
  };
})();
</script>
<script>
(function () {
  var $ = function (id) { return document.getElementById(id); };
  var view = $("view"), box = $("box"), svg = box.querySelector("svg"), bar = $("bar"), W = __W__, H = __H__;
  var frame = null; try { frame = window.frameElement; } catch (e) { }
  var on = false, native = false, z = 1, oldFrame = "", oldSvg = svg.getAttribute("style"), oldView = view.getAttribute("style");
  function zoom(v) { z = Math.max(0.2, Math.min(6, v)); svg.style.maxWidth = "none"; svg.style.width = Math.round(W * z) + "px"; }
  function fit() { zoom(Math.min((box.clientWidth - 16) / W, (box.clientHeight - 16) / H)); }
  function open() {
    on = true;
    view.style.cssText = "position:fixed;inset:0;z-index:99;background:#fff;display:flex;flex-direction:column";
    box.style.cssText = "flex:1;overflow:auto;display:flex;background:#fff";
    box.firstElementChild.style.cssText = "margin:auto;width:max-content";
    bar.style.display = "flex";
    function fallback() {   // máy không cho toàn màn hình thật (ví dụ iPhone): phóng khung phủ kín trang
      if (frame) { oldFrame = frame.style.cssText; frame.style.cssText += ";position:fixed!important;top:0;left:0;width:100vw!important;height:100vh!important;height:100dvh!important;z-index:1000000;background:#fff"; }
      setTimeout(fit, 60);
    }
    var el = document.documentElement, req = el.requestFullscreen || el.webkitRequestFullscreen;
    if (!req) return fallback();
    try {
      var p = req.call(el);
      if (p && p.then) p.then(function () { native = true; setTimeout(fit, 120); }, fallback);
      else { native = true; setTimeout(fit, 120); }
    } catch (e) { fallback(); }
  }
  function close() {
    if (!on) return;
    on = false;
    if (native) { native = false; var ex = document.exitFullscreen || document.webkitExitFullscreen; if (document.fullscreenElement || document.webkitFullscreenElement) ex.call(document); }
    else if (frame) frame.style.cssText = oldFrame;
    view.setAttribute("style", oldView); box.setAttribute("style", box.dataset.s);
    box.firstElementChild.setAttribute("style", box.firstElementChild.dataset.s);
    svg.setAttribute("style", oldSvg); bar.style.display = "none";
  }
  box.dataset.s = box.getAttribute("style"); box.firstElementChild.dataset.s = box.firstElementChild.getAttribute("style");
  $("fs").onclick = open; $("fx").onclick = close;
  $("zi").onclick = function () { zoom(z * 1.25); }; $("zo").onclick = function () { zoom(z / 1.25); }; $("zf").onclick = fit;
  document.addEventListener("keydown", function (e) { if (e.key === "Escape") close(); });
  ["fullscreenchange", "webkitfullscreenchange"].forEach(function (n) {
    document.addEventListener(n, function () { if (native && !(document.fullscreenElement || document.webkitFullscreenElement)) close(); });
  });
  window.addEventListener("resize", function () { if (on) fit(); });
})();
</script>"""


_MM_FONT_FILES = {
    False: ["/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
            "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf", "/usr/share/fonts/dejavu/DejaVuSans.ttf", "DejaVuSans.ttf", "arial.ttf"],
    True: ["/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
           "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf", "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf", "DejaVuSans-Bold.ttf", "arialbd.ttf"]}


def _mm_font(size, bold):
    from PIL import ImageFont
    for f in _MM_FONT_FILES[bold]:
        try:
            return ImageFont.truetype(f, int(round(size)))
        except Exception:
            continue
    return None


@st.cache_data(show_spinner=False, max_entries=20)
def mm_png_bytes(_L, key):
    """Vẽ sơ đồ thành ảnh PNG ngay trên máy chủ (Pillow) để dùng nút tải chuẩn của Streamlit, chạy được trên điện thoại.
    Trả về None nếu máy chủ không có phông chữ phù hợp (khi đó dùng nút tạo ảnh bằng trình duyệt)."""
    from PIL import Image, ImageDraw
    L = _L
    if _mm_font(15, False) is None:
        return None
    W, H = L["W"], L["H"]
    k = min(2.0, 3000 / max(W, H))
    S = 2   # vẽ gấp đôi rồi thu nhỏ để nét mượt
    sc = k * S
    img = Image.new("RGB", (max(1, int(W * sc)), max(1, int(H * sc))), "white")
    d = ImageDraw.Draw(img)

    def rgb(h):
        h = h.lstrip("#"); return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))

    def bez(e):
        x1, y1, x2, y2 = e["x1"], e["y1"], e["x2"], e["y2"]; xm = (x1 + x2) / 2
        pts = []
        for i in range(41):
            t = i / 40; u = 1 - t
            pts.append(((u ** 3 * x1 + 3 * u * u * t * xm + 3 * u * t * t * xm + t ** 3 * x2) * sc, (u ** 3 * y1 + 3 * u * u * t * y1 + 3 * u * t * t * y2 + t ** 3 * y2) * sc))
        return pts
    for e in L["edges"]:
        pts, w, c = bez(e), max(1, int(e["width"] * sc)), rgb(e["color"])
        d.line(pts, fill=c, width=w, joint="curve")
        for (px, py) in (pts[0], pts[-1]):
            d.ellipse([px - w / 2, py - w / 2, px + w / 2, py + w / 2], fill=c)

    def fit(text, size, bold, maxw):
        f = _mm_font(size * sc, bold)
        while f is not None and f.getlength(text) > maxw * sc and size > 8:
            size -= 0.5; f = _mm_font(size * sc, bold)
        return f
    for n in L["nodes"]:
        x, y, w, h, col = n["x"] * sc, n["y"] * sc, n["w"] * sc, n["h"] * sc, n["color"]
        if n["kind"] == "root":
            grad = Image.new("RGB", (max(1, int(w)), max(1, int(h))))
            gd = ImageDraw.Draw(grad); a, b = rgb("#16929f"), rgb("#14b8a6")
            for i in range(int(w + h)):
                t = i / max(1, w + h - 1); c = tuple(int(a[j] + (b[j] - a[j]) * t) for j in range(3)); gd.line([(i, 0), (i - h, h)], fill=c, width=2)
            mask = Image.new("L", grad.size, 0); ImageDraw.Draw(mask).rounded_rectangle([0, 0, grad.size[0] - 1, grad.size[1] - 1], radius=h / 2, fill=255)
            img.paste(grad, (int(x), int(y)), mask)
            fs, bold, tc, lh = 24, True, "white", 28
        elif n["kind"] == "branch":
            d.rounded_rectangle([x, y, x + w, y + h], radius=14 * sc, fill=rgb(col)); fs, bold, tc, lh = 17, True, "white", 22
        else:
            d.rounded_rectangle([x, y, x + w, y + h], radius=10 * sc, fill=rgb("#" + _blend(col, .12)), outline=rgb(col), width=max(1, int(1.5 * sc))); fs, bold, tc, lh = 15, False, "#22343d", 19
        cxn, cyn = x + w / 2, y + h / 2
        for j, ln in enumerate(n["lines"]):
            f = fit(ln, fs, bold, n["w"] - (10 if n["kind"] != "leaf" else 18))
            if f is None:
                continue
            if n["kind"] == "root":
                d.text((cxn, cyn - len(n["lines"]) * lh * sc / 2 + (j + .5) * lh * sc), ln, font=f, fill=tc, anchor="mm")
            elif n["kind"] == "branch":
                d.text((cxn, cyn - len(n["lines"]) * lh * sc / 2 + (j + .5) * lh * sc), ln, font=f, fill=tc, anchor="mm")
            else:
                d.text((x + 12 * sc, y + (7 + lh * (j + .5)) * sc), ln, font=f, fill=tc, anchor="lm")
    img = img.resize((max(1, int(W * k)), max(1, int(H * k))), Image.LANCZOS)
    buf = io.BytesIO(); img.save(buf, "PNG", optimize=True)
    return buf.getvalue()


def mm_component(svg, W, H, button=True):
    scale = min(1.0, 1000.0 / W)
    page = MM_PAGE.replace("__SVG__", svg.replace("<svg ", '<svg style="max-width:100%;height:auto;display:block" ', 1)).replace("__W__", str(int(W))).replace("__H__", str(int(H)))
    if not button:   # đã có nút tải chuẩn ở ngoài khung, ẩn nút bằng JavaScript trong khung
        page = page.replace('<button id="dl" style="', '<button id="dl" style="display:none;', 1)
    height = int(H * scale) + 90
    if hasattr(st, "iframe"):  # st.components.v1.html sẽ bị gỡ; nội dung trong page đã được escape, không chứa HTML từ AI
        st.iframe(page, height=height + 40)
    else:
        components.html(page, height=height + 40, scrolling=True)


MM_EXAMPLES = ["Ancol", "Anđehit và xeton", "Axit cacboxylic", "Este và lipit", "Amin và amino axit", "Benzen và đồng đẳng",
               "Phenol", "Etanol", "Phản ứng cộng"]


def _set_topic(t):
    st.session_state["mm_topic"] = t


MM_PHOTO_PROMPT = """Đây là ảnh SƠ ĐỒ TƯ DUY HÓA HỌC được vẽ tay trên giấy. Hãy đọc và số hóa lại ĐÚNG cấu trúc và nội dung đã vẽ.
Chỉ trả về MỘT đối tượng JSON, không markdown:
{"chu_de":"chủ đề ở giữa sơ đồ","nhanh":[{"ten":"tên nhánh chính nối trực tiếp với chủ đề, tối đa 28 ký tự","mau":"mã màu #rrggbb của nhánh nếu trên giấy có tô màu, nếu không thì null","y":["các ý thuộc nhánh này, theo thứ tự đọc"]}],"ghi_chu":"chữ khó đọc hoặc chỗ không chắc chắn, nếu không có thì null"}
Quy tắc:
- Giữ đúng chữ và cách diễn đạt trên giấy. KHÔNG thêm ý mới, KHÔNG sửa nội dung hóa học. Chỉ sửa lỗi chính tả hiển thị rõ ràng.
- Nhánh phụ cấp 2, cấp 3 gộp vào danh sách y của nhánh chính. Dùng dạng "Tên nhánh phụ: nội dung" hoặc "A → B" để giữ quan hệ.
- Viết công thức bằng chữ thường (CH3-CH2-OH). Phương trình viết dạng: A + B → C (điều kiện).
- Chữ không đọc được thì ghi [?] tại chỗ đó và nêu trong ghi_chu.
- Nếu ảnh không phải sơ đồ tư duy: trả {"chu_de":"","nhanh":[],"ghi_chu":"lý do"}."""

_HEX6 = re.compile(r"^#[0-9a-fA-F]{6}$")


def mm_clean_photo(raw):
    """Giữ gần nguyên bản vẽ tay: tối đa 10 nhánh, 8 ý mỗi nhánh, giữ màu nhánh nếu hợp lệ."""
    out = []
    for b in (raw.get("nhanh") or [])[:10]:
        ten = str(b.get("ten", "")).strip()[:28]
        ys = [str(t).strip()[:100] for t in (b.get("y") or []) if str(t).strip()][:8]
        if ten:
            item = {"ten": ten, "y": ys or [""]}
            c = str(b.get("mau") or "").strip()
            if _HEX6.match(c):
                item["color"] = c.lower()
            out.append(item)
    return out


def _mm_photo_inputs(top):
    src = st.radio("Nguồn ảnh", ["🖼️ Tải ảnh lên", "📷 Chụp ảnh"], horizontal=True, key="mm_src")
    if src.startswith("📷"):
        f = st.camera_input("Chụp sơ đồ vẽ tay (đủ sáng, chụp thẳng góc, chữ rõ nét)", key="mm_cam")
    else:
        f = st.file_uploader("Chọn ảnh sơ đồ tư duy vẽ tay (đủ sáng, chụp thẳng góc, chữ rõ nét)", type=["jpg", "jpeg", "png", "webp"], key="mm_up")
    img = f.getvalue() if f else None
    if img:
        st.image(img, caption="Sơ đồ bạn đã vẽ", width=380)
    if st.button("Số hóa sơ đồ này", type="primary", disabled=not img, key="mm_photo_go"):
        if over_quota():
            show_top_error(top, "Bạn đã dùng hết số lượt của phiên này. Hãy tải lại trang để tiếp tục.")
            return
        with st.spinner("Đang đọc sơ đồ vẽ tay…"):
            try:
                raw = ask_ai([types.Part.from_bytes(data=to_jpeg(img), mime_type="image/jpeg"), MM_PHOTO_PROMPT], temperature=0.1, lang_note=False)
                branches = mm_clean_photo(raw)
                if not branches:
                    show_top_error(top, "Chưa đọc được sơ đồ trong ảnh. " + str(raw.get("ghi_chu") or "Hãy chụp rõ hơn, đủ sáng và thẳng góc."))
                else:
                    title = str(raw.get("chu_de") or "Sơ đồ tư duy").strip()[:60] or "Sơ đồ tư duy"
                    note = raw.get("ghi_chu")
                    st.session_state.mm = {"title": title, "branches": branches, "smiles": "", "rev": int(time.time() * 1000),
                                           "note": note if note and str(note).lower() != "null" else "", "photo": img}
                    _stash_photo(img)
                    log_result(title, "Sơ đồ")
                    st.session_state.n += 1
            except Exception as e:
                st.session_state.mm = None
                show_top_error(top, "Có lỗi khi đọc ảnh, hãy thử lại hoặc chụp rõ hơn.", e)


def _mm_topic_inputs(top):
    voice_text_input("mm_topic", "Chủ đề hoặc tên chất", "Ví dụ: Ancol, Etanol, Phản ứng thế, Este và lipit")
    for r0 in range(0, len(MM_EXAMPLES), 2):                 # 2 nút mỗi hàng để tên dài không bị cắt / mất chữ ở khung hẹp
        cols = st.columns(2)
        for c, t in zip(cols, MM_EXAMPLES[r0:r0 + 2]):
            c.button(t, key=f"mm_ex_{t}", on_click=_set_topic, args=(t,), width="stretch")
    level = st.radio("Mức chi tiết", ["Gọn (4 nhánh, mỗi nhánh 2-3 ý)", "Đầy đủ (6 nhánh, mỗi nhánh 3-4 ý)"], horizontal=True, key="mm_level")
    topic = st.session_state.get("mm_topic", "").strip()
    if st.button("Tạo sơ đồ tư duy", type="primary", disabled=not topic, key="mm_go"):
        if over_quota():
            show_top_error(top, "Bạn đã dùng hết số lượt của phiên này. Hãy tải lại trang để tiếp tục.")
        else:
            with st.spinner("Đang vẽ sơ đồ…"):
                try:
                    want = "4 nhánh, mỗi nhánh 2-3 ý" if level.startswith("Gọn") else "6 nhánh, mỗi nhánh 3-4 ý"
                    raw = ask_ai([MM_PROMPT + f"\nSố nhánh và ý: {want}.\n\nChủ đề: {topic}"], temperature=0.2)
                    branches = mm_clean(raw)
                    if not branches:
                        show_top_error(top, "Chưa tạo được sơ đồ cho chủ đề này, hãy thử diễn đạt rõ hơn.")
                    else:
                        smi, facts = (raw.get("chat_smiles") or "").strip(), None
                        if smi and smi.lower() != "null":
                            facts = mm_engine_facts(smi)
                        if facts:
                            branches.append({"ten": "Số liệu (máy tính)", "y": facts, "color": "#57817f"})
                        st.session_state.mm = {"title": str(raw.get("chu_de") or topic)[:60], "branches": branches,
                                               "smiles": smi if facts else "", "rev": int(time.time() * 1000)}
                        log_result(st.session_state.mm['title'], 'Sơ đồ')
                        st.session_state.n += 1
                except Exception as e:
                    st.session_state.mm = None
                    show_top_error(top, "Có lỗi khi tạo sơ đồ, hãy thử lại.", e)


def _mm_result():
    r = st.session_state.get("mm")
    if r:
        st.divider()
        rev = r.setdefault("rev", 0)
        if r.get("note"):
            st.info("Ghi chú khi đọc ảnh: " + str(r["note"]))
        if r.get("photo"):
            with st.expander("Ảnh gốc để đối chiếu"):
                st.image(r["photo"])
        title = st.text_input("Chủ đề ở giữa sơ đồ", value=r["title"], key=f"mm_title_{rev}").strip() or r["title"]
        with st.expander("✏️ Chỉnh sửa nội dung (sửa chữ, thêm hoặc xóa dòng, sơ đồ cập nhật ngay)", expanded=False):
            base = [{"Nhánh": b["ten"], "Ý": t} for b in r["branches"] for t in (b["y"] or [""])]
            edited = st.data_editor(base, num_rows="dynamic", hide_index=True, key=f"mm_edit_{rev}", width="stretch",
                                    column_config={"Nhánh": st.column_config.TextColumn("Nhánh", width="medium"),
                                                   "Ý": st.column_config.TextColumn("Ý", width="large")})
            st.caption("Muốn thêm nhánh mới: thêm dòng mới và gõ tên nhánh mới. Dòng để trống cột Nhánh sẽ thuộc nhánh ngay phía trên.")
        rows = edited.to_dict("records") if hasattr(edited, "to_dict") else list(edited)
        branches = rows_to_branches(rows)
        _cm = {b["ten"]: b.get("color") for b in r["branches"] if b.get("color")}
        for _b in branches:
            if not _b.get("color") and _b["ten"] in _cm:
                _b["color"] = _cm[_b["ten"]]
        if not branches:
            st.warning("Sơ đồ đang trống, hãy nhập ít nhất một nhánh.")
        else:
            L = mindmap_layout(title, branches)
            svg = svg_from_layout(L)
            png = None
            try:
                png = mm_png_bytes(L, svg)
            except Exception:
                png = None
            if png:   # nút tải chuẩn của Streamlit: chạy được cả trên điện thoại
                st.download_button("⬇️ Tải ảnh PNG", png, file_name="so_do_tu_duy.png", mime="image/png", key=f"mm_png_{rev}")
            mm_component(svg, L["W"], L["H"], button=not png)
            st.markdown("**Tải về để chỉnh sửa tiếp trên máy**")
            c1, c2, c3 = st.columns(3)
            pp = mm_pptx_bytes(L)
            if pp:
                c1.download_button("📊 PowerPoint (.pptx)", pp, file_name="so_do_tu_duy.pptx", key="mm_pptx",
                                   mime="application/vnd.openxmlformats-officedocument.presentationml.presentation", width="stretch")
            else:
                c1.caption("Thiếu thư viện python-pptx nên chưa xuất được PowerPoint.")
            c2.download_button("🧩 draw.io (.drawio)", mm_drawio(L).encode("utf-8"), file_name="so_do_tu_duy.drawio", key="mm_dio", width="stretch")
            c3.download_button("🗺️ XMind / FreeMind (.mm)", mm_freemind(L).encode("utf-8"), file_name="so_do_tu_duy.mm", key="mm_fm", width="stretch")
            d1, d2 = st.columns(2)
            d1.download_button("🖼️ SVG (vector, in sắc nét)", svg.encode("utf-8"), file_name="so_do_tu_duy.svg", mime="image/svg+xml", key="mm_svg", width="stretch")
            d2.download_button("📝 Dàn ý (Markdown)", mm_outline(title, branches).encode("utf-8"), file_name="so_do_tu_duy.md", key="mm_md", width="stretch")
            st.caption("PowerPoint: mỗi khung là hình có chữ sửa được và đường nối dính vào khung, kéo khung thì đường nối đi theo. "
                       "draw.io mở bằng app.diagrams.net. File .mm mở bằng XMind, Freeplane, MindManager.")
        if r.get("smiles"):
            with st.expander("Cấu trúc chất (kiểm tra xem đúng chất bạn muốn chưa)"):
                m = Chem.MolFromSmiles(r["smiles"])
                if m is not None:
                    st.image(Draw.MolToImage(m, size=(300, 200)))
                st.code(r["smiles"], language=None)


def mindmap_ui():
    top = st.container()
    st.session_state.setdefault("mm", None)
    PL, PR = tool_panels(("Chọn cách tạo sơ đồ tư duy.", "Choose how to create the mind map."))
    with PL:
        mode = st.radio("Cách tạo sơ đồ", ["Từ chủ đề", "Từ ảnh sơ đồ tôi vẽ tay"], horizontal=True, key="mm_mode", label_visibility="collapsed")
        if mode.startswith("Từ ảnh"):
            _mm_photo_inputs(top)
        else:
            _mm_topic_inputs(top)
    with PR:
        if st.session_state.get("mm"):
            _mm_result()
        else:
            empty_state("mind", ("Chưa có sơ đồ", "No mind map yet"),
                        ("Nhập chủ đề hoặc tải ảnh sơ đồ ở khung bên trái, sơ đồ sẽ hiện ở đây.", "Enter a topic or upload a diagram on the left and the map will appear here."))


# ---------------- Giao diện ----------------
# ====================================================================
#  GIAO DIỆN ChemOrg (thay thế lớp giao diện cũ, giữ nguyên toàn bộ logic phía trên)
# ====================================================================
def _uri(svg):
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode("utf-8")).decode()


# ---------- Bộ biểu tượng nét (24x24) ----------
ICON_PATHS = {
    "sparkle": "<path d='M11 3l1.9 5.6L18.5 10.5l-5.6 1.9L11 18l-1.9-5.6L3.5 10.5l5.6-1.9z'/><path d='M19 15l.8 2.2 2.2.8-2.2.8-.8 2.2-.8-2.2-2.2-.8 2.2-.8z'/>",
    "chev": "<path d='M9 6l6 6-6 6'/>",
    "gear": "<circle cx='12' cy='12' r='3'/><path d='M12 2.5v3M12 18.5v3M2.5 12h3M18.5 12h3M5.3 5.3l2.1 2.1M16.6 16.6l2.1 2.1M5.3 18.7l2.1-2.1M16.6 7.4l2.1-2.1'/>",
    "chevdown": "<path d='M6 9l6 6 6-6'/>",
    "home": "<path d='M3 11l9-8 9 8'/><path d='M5 10v10h5v-6h4v6h5V10'/>",
    "structure": "<circle cx='6' cy='6' r='2'/><circle cx='18' cy='6' r='2'/><circle cx='12' cy='12' r='2'/><circle cx='6' cy='18' r='2'/><circle cx='18' cy='18' r='2'/><path d='M7.5 7.5l3 3M16.5 7.5l-3 3M7.5 16.5l3-3M16.5 16.5l-3-3'/>",
    "atom": "<circle cx='12' cy='12' r='1.6'/><ellipse cx='12' cy='12' rx='10' ry='4'/><ellipse cx='12' cy='12' rx='10' ry='4' transform='rotate(60 12 12)'/><ellipse cx='12' cy='12' rx='10' ry='4' transform='rotate(120 12 12)'/>",
    "flask": "<path d='M9 3h6M10 3v6l-5 9a2 2 0 0 0 2 3h10a2 2 0 0 0 2-3l-5-9V3'/><path d='M7.5 15h9'/>",
    "isomer": "<path d='M16 3h5v5M4 20L21 3M21 16v5h-5M15 15l6 6M4 4l5 5'/>",
    "equipment": "<path d='M7 3h10v3H7zM6 6h12v14a1 1 0 0 1-1 1H7a1 1 0 0 1-1-1z'/><path d='M9 12h6M9 16h6'/>",
    "mind": "<circle cx='18' cy='5' r='3'/><circle cx='6' cy='12' r='3'/><circle cx='18' cy='19' r='3'/><path d='M8.6 13.5l6.8 4M15.4 6.5l-6.8 4'/>",
    "practice": "<rect x='5' y='4' width='14' height='17' rx='2'/><path d='M9 4h6v3H9zM9 14l2 2 4-4'/>",
    "test": "<rect x='5' y='4' width='14' height='17' rx='2'/><path d='M9 4h6v3H9zM9 12h6M9 16h4'/>",
    "stats": "<path d='M5 21V11M12 21V4M19 21v-7'/>",
    "chat": "<path d='M21 12a8 8 0 0 1-11.5 7.2L4 21l1.8-5.3A8 8 0 1 1 21 12z'/>",
    "pen": "<path d='M12 20h9'/><path d='M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z'/>",
    "search": "<circle cx='11' cy='11' r='7'/><path d='M21 21l-4.3-4.3'/>",
    "sun": "<circle cx='12' cy='12' r='4'/><path d='M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4'/>",
    "bell": "<path d='M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9'/><path d='M10.3 21a1.9 1.9 0 0 0 3.4 0'/>",
    "image": "<rect x='3' y='3' width='18' height='18' rx='3'/><circle cx='9' cy='9' r='2'/><path d='M21 15l-5-5L5 21'/>",
    "arrow": "<path d='M5 12h14M13 6l6 6-6 6'/>",
    "camera": "<path d='M4 8h3l2-3h6l2 3h3v11H4z'/><circle cx='12' cy='13' r='3.5'/>",
    "scale": "<path d='M12 3v18M6 21h12M5 7h14'/><path d='M5 7l-3 7a3 3 0 0 0 6 0zM19 7l-3 7a3 3 0 0 0 6 0z'/>",
    "code": "<path d='M8 7l-5 5 5 5M16 7l5 5-5 5M14 4l-4 16'/>",
    "shield": "<path d='M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z'/><path d='M8.5 12l2.5 2.5L16 9.5'/>",
    "layers": "<path d='M12 3l9 5-9 5-9-5z'/><path d='M3 13l9 5 9-5M3 17.5l9 5 9-5'/>",
    "grid": "<rect x='3' y='3' width='7' height='7' rx='1.5'/><rect x='14' y='3' width='7' height='7' rx='1.5'/><rect x='3' y='14' width='7' height='7' rx='1.5'/><rect x='14' y='14' width='7' height='7' rx='1.5'/>",
    "drop": "<path d='M12 3s6 6.5 6 11a6 6 0 0 1-12 0c0-4.5 6-11 6-11z'/>",
    "bulb": "<path d='M9 18h6M10 21h4M12 3a6 6 0 0 0-3.5 10.9c.6.5 1 1.2 1 2.1h5c0-.9.4-1.6 1-2.1A6 6 0 0 0 12 3z'/>",
    "book": "<path d='M3 5.5C5 4 8 4 12 6c4-2 7-2 9-.5V19c-2-1.5-5-1.5-9 .5-4-2-7-2-9-.5z'/><path d='M12 6v13.5'/>",
    "clock": "<circle cx='12' cy='12' r='9'/><path d='M12 7v5l3 2'/>",
}


def icon_svg(name, color="currentColor", size=22, sw=1.8):
    return (f"<svg xmlns='http://www.w3.org/2000/svg' width='{size}' height='{size}' viewBox='0 0 24 24' fill='none' stroke='{color}' "
            f"stroke-width='{sw}' stroke-linecap='round' stroke-linejoin='round'>{ICON_PATHS[name]}</svg>")


def _mask(name):
    return f'url("{_uri(icon_svg(name, "black"))}")'


# ---------- Hình minh họa ----------
LOGO_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><defs>
<linearGradient id="lg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#19e3d0"/><stop offset="1" stop-color="#0a8fb8"/></linearGradient></defs>
<path d="M32 5 L56 19 V45 L32 59 L8 45 V19 Z" fill="url(#lg)" stroke="url(#lg)" stroke-width="6" stroke-linejoin="round"/>
<path d="M20 44 V21 L32 35 L44 21 V44" fill="none" stroke="#fff" stroke-width="6" stroke-linecap="round" stroke-linejoin="round"/></svg>"""

HERO_ART = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 560 290"><defs>
<linearGradient id="liq" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#67e8f9"/><stop offset=".55" stop-color="#08b8b2"/><stop offset="1" stop-color="#16929f"/></linearGradient>
<linearGradient id="glass" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#fff" stop-opacity=".55"/><stop offset="1" stop-color="#bfddec" stop-opacity=".25"/></linearGradient>
<linearGradient id="leaf" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#86efac"/><stop offset="1" stop-color="#16a34a"/></linearGradient>
<style>.f1{animation:f 5s ease-in-out infinite}.f2{animation:f 6.5s ease-in-out 1s infinite}.f3{animation:f 7.5s ease-in-out .4s infinite}
@keyframes f{0%,100%{transform:translateY(0)}50%{transform:translateY(-8px)}}</style></defs>
<path d="M395 250 Q360 190 400 150 Q430 190 395 250Z" fill="url(#leaf)" opacity=".95"/>
<path d="M410 252 Q420 190 470 170 Q470 220 410 252Z" fill="#22c55e" opacity=".9"/>
<path d="M340 214 Q388 192 442 206 L442 266 Q388 252 340 272Z" fill="#dfeef6"/>
<path d="M442 206 Q500 190 552 212 L552 270 Q500 252 442 266Z" fill="#fff"/>
<path d="M442 206 V266" stroke="#aad2e6" stroke-width="2"/>
<g stroke="#a9e5e8" stroke-width="2.5" stroke-linecap="round"><path d="M462 232 H520"/><path d="M462 244 H532"/><path d="M356 232 H420"/><path d="M356 244 H410"/></g>
<text x="466" y="226" font-family="Dancing Script,cursive" font-size="20" fill="#56b7ba" font-style="italic">H₂O</text>
<polygon points="378,226 388,220 398,226 398,238 388,244 378,238" fill="none" stroke="#56b7ba" stroke-width="2"/>
<g class="f1"><path d="M290 34 H322 V98 H290Z" fill="url(#glass)" stroke="#fff" stroke-opacity=".8" stroke-width="2"/>
<ellipse cx="306" cy="32" rx="24" ry="8" fill="none" stroke="#a5f3fc" stroke-width="6"/>
<path d="M290 98 H322 L372 196 Q384 230 352 232 H260 Q228 230 240 196Z" fill="url(#glass)" stroke="#fff" stroke-opacity=".85" stroke-width="2"/>
<path d="M254 170 H358 L372 196 Q384 230 352 232 H260 Q228 230 240 196Z" fill="url(#liq)"/>
<path d="M254 170 Q306 160 358 170" fill="none" stroke="#e5f1f7" stroke-width="3" opacity=".8"/>
<circle cx="276" cy="198" r="7" fill="#e5f1f7" opacity=".75"/><circle cx="312" cy="190" r="5" fill="#e5f1f7" opacity=".75"/><circle cx="332" cy="210" r="6" fill="#e5f1f7" opacity=".75"/><circle cx="300" cy="218" r="4" fill="#e5f1f7" opacity=".7"/>
<path d="M262 120 Q250 170 252 196" fill="none" stroke="#fff" stroke-width="5" stroke-linecap="round" opacity=".55" transform="translate(30 0)"/></g>
<g class="f2"><g stroke="#c0deed" stroke-width="5" stroke-linecap="round"><line x1="70" y1="132" x2="128" y2="88"/><line x1="128" y1="88" x2="190" y2="134"/><line x1="190" y1="134" x2="152" y2="186"/><line x1="128" y1="88" x2="214" y2="66"/><line x1="70" y1="132" x2="98" y2="186"/></g>
<circle cx="70" cy="132" r="15" fill="#0aacb0"/><circle cx="128" cy="88" r="19" fill="#0baaca"/><circle cx="190" cy="134" r="15" fill="#22d3ee"/><circle cx="152" cy="186" r="17" fill="#08b8b2"/><circle cx="214" cy="66" r="11" fill="#f59e0b"/><circle cx="98" cy="186" r="9" fill="#f97316"/>
<g fill="#fff" opacity=".6"><circle cx="65" cy="126" r="5"/><circle cx="122" cy="80" r="6"/><circle cx="185" cy="129" r="5"/><circle cx="146" cy="179" r="5"/><circle cx="211" cy="63" r="3.5"/></g></g>
<g class="f3"><ellipse cx="232" cy="38" rx="30" ry="12" fill="none" stroke="#06f3d7" stroke-width="7" opacity=".85" transform="rotate(-14 232 38)"/>
<ellipse cx="452" cy="96" rx="20" ry="8" fill="none" stroke="#54e3fa" stroke-width="6" opacity=".8" transform="rotate(12 452 96)"/></g>
<g fill="#fff" opacity=".9"><path d="M40 52 l3 9 9 3 -9 3 -3 9 -3-9 -9-3 9-3z"/><path d="M500 40 l2 6 6 2 -6 2 -2 6 -2-6 -6-2 6-2z"/><path d="M360 262 l2 5 5 2 -5 2 -2 5 -2-5 -5-2 5-2z" opacity=".6"/></g></svg>"""

MASCOT_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 300 250"><defs>
<linearGradient id="lf" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#4ade80"/><stop offset="1" stop-color="#15803d"/></linearGradient>
<linearGradient id="rb" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#fff"/><stop offset="1" stop-color="#d3e8f2"/></linearGradient>
<style>.bob{animation:b 4s ease-in-out infinite;transform-origin:150px 200px}@keyframes b{0%,100%{transform:translateY(0)}50%{transform:translateY(-5px)}}</style></defs>
<path d="M8 232 Q-6 180 40 160 Q52 205 8 232Z" fill="url(#lf)" opacity=".9"/><path d="M40 238 Q40 190 84 176 Q90 220 40 238Z" fill="#22c55e" opacity=".85"/>
<path d="M290 236 Q306 196 262 176 Q250 214 290 236Z" fill="url(#lf)" opacity=".9"/>
<rect x="50" y="206" width="200" height="26" rx="6" fill="#1d9a9c"/><rect x="50" y="206" width="200" height="8" rx="4" fill="#05c3c6"/>
<rect x="64" y="182" width="176" height="26" rx="6" fill="#1197b5"/><rect x="64" y="182" width="176" height="8" rx="4" fill="#0ac9ea"/>
<rect x="80" y="160" width="150" height="24" rx="6" fill="#0891b2"/><rect x="80" y="160" width="150" height="7" rx="3.5" fill="#67e8f9"/>
<g class="bob"><line x1="150" y1="30" x2="150" y2="48" stroke="#08e2e9" stroke-width="4"/><circle cx="150" cy="26" r="7" fill="#22d3ee"/>
<rect x="104" y="46" width="92" height="70" rx="30" fill="url(#rb)" stroke="#b6d9ea" stroke-width="3"/>
<rect x="114" y="60" width="72" height="42" rx="20" fill="#123040"/><ellipse cx="136" cy="80" rx="7" ry="9" fill="#38e1ff"/><ellipse cx="166" cy="80" rx="7" ry="9" fill="#38e1ff"/>
<path d="M143 92 Q151 98 159 92" fill="none" stroke="#38e1ff" stroke-width="3" stroke-linecap="round"/>
<rect x="98" y="66" width="10" height="28" rx="5" fill="#05c5ce"/><rect x="192" y="66" width="10" height="28" rx="5" fill="#05c5ce"/>
<rect x="116" y="116" width="68" height="46" rx="20" fill="url(#rb)" stroke="#b6d9ea" stroke-width="3"/>
<circle cx="150" cy="138" r="6" fill="#11a4b7"/>
<path d="M118 126 Q96 140 104 158" fill="none" stroke="#d3e8f2" stroke-width="12" stroke-linecap="round"/>
<path d="M182 126 Q204 132 208 148" fill="none" stroke="#d3e8f2" stroke-width="12" stroke-linecap="round"/>
<g transform="translate(196 134)"><path d="M10 0 h10 v14 l12 22 q4 10 -6 10 h-22 q-10 0 -6 -10 l12 -22z" fill="#dff7ff" stroke="#fff" stroke-width="2"/><path d="M4 30 h32 l4 8 q3 8 -6 8 h-28 q-9 0 -6 -8z" fill="#4ade80"/></g></g></svg>"""

AI_FACE = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect x="8" y="12" width="48" height="40" rx="18" fill="#fff"/><rect x="14" y="20" width="36" height="24" rx="12" fill="#123040"/><ellipse cx="25" cy="32" rx="4" ry="5" fill="#38e1ff"/><ellipse cx="39" cy="32" rx="4" ry="5" fill="#38e1ff"/><circle cx="32" cy="8" r="4" fill="#22d3ee"/><rect x="31" y="9" width="2" height="5" fill="#08e2e9"/></svg>"""

PAPER_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 150 130"><defs><filter id="s" x="-10%" y="-10%" width="130%" height="130%"><feDropShadow dx="0" dy="3" stdDeviation="3" flood-color="#163240" flood-opacity=".25"/></filter></defs>
<g transform="rotate(4 75 65)"><rect x="18" y="14" width="112" height="100" rx="3" fill="#dcd5c8" filter="url(#s)"/></g>
<g transform="rotate(-3 75 65)"><rect x="14" y="10" width="112" height="100" rx="3" fill="#f6f3ec" filter="url(#s)"/>
<g fill="none" stroke="#6c8b8b" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
<polygon points="52,58 64,51 76,58 76,72 64,79 52,72"/><polyline points="55,60 55,70" stroke-width="1.6"/><polyline points="66,77 74,72" stroke-width="1.6" transform="translate(0 0)"/><polyline points="58,54 64,51 70,54" stroke-width="1.6"/>
<line x1="76" y1="58" x2="88" y2="51"/><line x1="88" y1="51" x2="88" y2="38"/><line x1="91" y1="51" x2="91" y2="38"/><line x1="88" y1="51" x2="100" y2="58"/></g>
<text x="86" y="33" font-family="Dancing Script,cursive" font-size="13" fill="#6c8b8b">O</text><text x="100" y="66" font-family="Dancing Script,cursive" font-size="13" fill="#6c8b8b">OH</text></g></svg>"""


# ---------- Tài nguyên giao diện ----------
CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Be+Vietnam+Pro:wght@400;500;600;700;800&family=Dancing+Script:wght@600;700&display=swap');
:root{--pri:#00a7b5;--vio:#05a2bf;--cy:#19c3ff;--ink:#163240;--mut:#749e9f;--line:#d8ebf4;--soft:#eff7fa;--navy:#081b25;
--grad:linear-gradient(135deg,#00a7b5 0%,#10b981 100%)}
html{font-size:__ROOT__!important}
html,body,.stApp,.stMarkdown,p,label,input,textarea,button,li,h1,h2,h3,h4{font-family:'Be Vietnam Pro',system-ui,sans-serif}
.stApp{background:radial-gradient(64.286rem 30rem at 78% -8%,#e2f3f6 0%,rgba(226,243,246,0) 70%),#f5f9fc}
[data-testid="stHeader"]{background:transparent}
[data-testid="stAppDeployButton"]{display:none}
[class*="st-key-vrow_"] [data-testid="stHorizontalBlock"]{flex-wrap:nowrap!important;gap:.5rem!important;align-items:flex-end!important}
[class*="st-key-vrow_"] [data-testid="stColumn"]:first-child{flex:1 1 0!important;min-width:0!important;width:auto!important}
[class*="st-key-vrow_"] [data-testid="stColumn"]:last-child{flex:0 0 3.6rem!important;width:3.6rem!important;min-width:3.6rem!important}
.block-container{max-width:95.714rem;padding:.6rem 1.6rem .8rem}
.block-container [data-testid="stVerticalBlock"]{gap:.7rem}
[data-testid="stSidebarUserContent"] [data-testid="stVerticalBlock"]{gap:.35rem}

/* ---------- Sidebar ---------- */
[data-testid="stSidebar"]{background:linear-gradient(185deg,#032536 0%,#012639 55%,#012e42 100%);border-right:0}
[data-testid="stSidebarContent"]{background:transparent}
[data-testid="stSidebarUserContent"]{padding:0 .9rem .5rem}
[data-testid="stSidebar"] *{color:#deedf5}
[data-testid="stSidebar"] [data-testid="stSidebarCollapseButton"] *{color:#add4e7}
.sb-brand{display:flex;align-items:center;gap:0.857rem;margin:0 0 .6rem}
.sb-brand img{width:3rem;height:3rem;flex:0 0 auto;filter:drop-shadow(0 0.429rem 1rem rgba(5,166,187,.55))}
.sb-brand b{display:block;font-size:1.7rem;font-weight:800;letter-spacing:-.5px;line-height:1.05;color:#fff}
.sb-brand b i{font-style:normal;background:linear-gradient(90deg,#06e0d0,#0ac9ea);-webkit-background-clip:text;background-clip:text;color:transparent}
.sb-brand span{display:block;white-space:nowrap;font-style:italic;font-size:.72rem;color:#7adbde;margin-top:0.214rem}
.st-key-sidenav [role="radiogroup"]{display:flex;flex-direction:column;gap:0.214rem;width:100%}
.st-key-sidenav [role="radiogroup"]>div{width:100%}
.st-key-sidenav [data-testid="stRadioOption"]>div{flex:1;min-width:0}
.st-key-sidenav [data-testid="stRadioOption"] p{white-space:nowrap}
.st-key-sidenav :is(label[data-baseweb="radio"],[data-testid="stRadioOption"]){display:flex;align-items:center;gap:0.857rem;margin:0;width:100%;padding:0.5rem 1rem;border-radius:0.857rem;cursor:pointer;border:1px solid transparent;transition:background .15s,transform .15s}
.st-key-sidenav :is(label[data-baseweb="radio"],[data-testid="stRadioOption"])>div:first-child{display:none}
.st-key-sidenav [data-testid="stRadioOption"]>div{display:flex;align-items:center;gap:0;width:auto;padding:0}
.st-key-sidenav [data-testid="stRadioOption"]>div>div:first-child{display:none}
.st-key-sidenav :is(label[data-baseweb="radio"],[data-testid="stRadioOption"])::before{content:"";flex:0 0 1.571rem;width:1.571rem;height:1.571rem;background-color:#cfe6f1;-webkit-mask:var(--ic) center/contain no-repeat;mask:var(--ic) center/contain no-repeat}
.st-key-sidenav :is(label[data-baseweb="radio"],[data-testid="stRadioOption"]) p{font-size:1rem;font-weight:500;color:#deedf5}
.st-key-sidenav :is(label[data-baseweb="radio"],[data-testid="stRadioOption"]):hover{background:rgba(255,255,255,.08);transform:translateX(2px)}
.st-key-sidenav :is(label[data-baseweb="radio"]:has(input:checked),[data-testid="stRadioOption"][data-selected="true"]){background:linear-gradient(90deg,#00a7b5,#14b8a6);border-color:rgba(255,255,255,.28);box-shadow:0 0.571rem 1.571rem rgba(15,163,166,.45)}
.st-key-sidenav :is(label[data-baseweb="radio"]:has(input:checked),[data-testid="stRadioOption"][data-selected="true"])::before{background-color:#fff}
.st-key-sidenav :is(label[data-baseweb="radio"]:has(input:checked),[data-testid="stRadioOption"][data-selected="true"]) p{color:#fff;font-weight:700}
__NAVICONS__
.aicard{display:flex;align-items:center;gap:0.857rem;padding:0.643rem 0.857rem;border-radius:1.143rem;background:linear-gradient(135deg,rgba(15,163,166,.42),rgba(15,157,179,.32));border:1px solid rgba(5,210,212,.5);box-shadow:0 0.714rem 1.857rem rgba(7,30,42,.45);margin-top:0.429rem}
.aicard img{width:2.714rem;height:2.714rem;flex:0 0 auto}
.aicard b{display:block;color:#fff;font-size:1rem}.aicard span{display:block;font-size:.78rem;color:#b7d9ea;line-height:1.35;margin-top:2px}
.aicard .go{margin-left:auto;flex:0 0 auto;width:2.143rem;height:2.143rem;border-radius:50%;background:rgba(255,255,255,.16);display:grid;place-items:center;color:#fff;font-weight:700}
.mascot{position:relative;margin:0 auto;width:72%}.mascot img{width:100%;display:block}
.mascot .hw{position:absolute;right:0.429rem;top:1rem;font-family:'Dancing Script',cursive;font-size:1.35rem;line-height:1.1;transform:rotate(-8deg);color:#e1eff6;text-align:center}

/* ---------- Ô bấm phủ lên thẻ (thẻ HTML + nút ẩn) ---------- */
div[class*="st-key-qk_"],.st-key-aibtn{position:relative;gap:0}
div[class*="st-key-qk_"] [data-testid="stElementContainer"]:has([data-testid="stButton"]),.st-key-aibtn [data-testid="stElementContainer"]:has([data-testid="stButton"]){position:absolute;inset:0;z-index:3;width:100%!important}
div[class*="st-key-qk_"] [data-testid="stButton"],.st-key-aibtn [data-testid="stButton"],div[class*="st-key-qk_"] [data-testid="stButton"] button,.st-key-aibtn [data-testid="stButton"] button{width:100%;height:100%;min-height:0}
div[class*="st-key-qk_"] button,.st-key-aibtn button{opacity:0;cursor:pointer}
div[class*="st-key-qk_"]:hover .tile{transform:translateY(-3px);box-shadow:0 0.857rem 1.857rem rgba(14,161,169,.2)}
.st-key-aibtn:hover .aicard{border-color:#06e2e4;transform:translateY(-1px)}.aicard{transition:all .15s}

/* ---------- Thanh trên ---------- */
.st-key-gsearch [data-testid="InputInstructions"]{display:none}
.st-key-gsearch div[data-baseweb="input"]{background:#fff;border:1px solid var(--line);border-radius:71.357rem;box-shadow:0 0.429rem 1.429rem rgba(14,161,169,.08);height:2.5rem}
.st-key-gsearch input{padding-left:3rem;background:url("__SEARCHIC__") no-repeat 1.1rem center/1.429rem;color:var(--ink)}
.tb-right{display:flex;justify-content:flex-end;align-items:center;gap:1.143rem;color:#5c9295}
.tb-right .av{width:2.571rem;height:2.571rem;border-radius:50%;background:var(--grad);color:#fff;display:grid;place-items:center;font-weight:700;box-shadow:0 0.286rem 0.857rem rgba(14,161,169,.4)}

/* ---------- Hero ---------- */
.hero3{position:relative;display:flex;justify-content:space-between;align-items:center;gap:0.714rem;color:#fff;border-radius:1.714rem;padding:1.143rem 2rem;margin:0 0 0.714rem;overflow:hidden;
background:radial-gradient(30rem 18.571rem at 88% 18%,rgba(25,195,255,.38),rgba(25,195,255,0) 70%),radial-gradient(27.143rem 18.571rem at 40% 110%,rgba(11,170,202,.5),rgba(11,170,202,0) 70%),linear-gradient(115deg,#002b43 0%,#014454 48%,#016689 100%);
box-shadow:0 1.286rem 3.143rem rgba(31,126,133,.32)}
.hero3 .pill{display:inline-block;font-size:.85rem;background:rgba(255,255,255,.16);border:1px solid rgba(255,255,255,.34);border-radius:71.357rem;padding:0.357rem 1.143rem;font-weight:600;font-size:.95rem;margin-bottom:0.571rem}
.hero3 h1{margin:0;padding:0;font-size:2.05rem;line-height:1.16;font-weight:800;color:#fff;letter-spacing:-.4px}
.hero3 h1 em{font-style:normal;font-size:2.6rem;background:linear-gradient(90deg,#00dff0,#22d3ee);-webkit-background-clip:text;background-clip:text;color:transparent}
.hero3 .sub{margin:0.429rem 0 0.714rem;font-size:1rem;font-weight:600;display:flex;gap:1rem;align-items:center;flex-wrap:wrap}.hero3 .sub i{opacity:.7;font-style:normal}
.hero3 .chips{display:flex;flex-wrap:wrap;gap:0.714rem}
.hero3 .chips span{background:rgba(255,255,255,.14);border:1px solid rgba(255,255,255,.3);border-radius:71.357rem;padding:0.429rem 0.929rem;font-size:.85rem;font-weight:600;backdrop-filter:blur(0.429rem)}
.hero3 .hr{position:relative;flex:0 0 31%}.hero3 .art{width:100%;display:block}
.hero3 .slogan{position:absolute;right:0.714rem;top:0;font-family:'Dancing Script',cursive;font-weight:700;font-size:1.45rem;line-height:1.15;transform:rotate(-7deg);text-align:right;opacity:.96}
.hero3 .slogan u{display:block;height:2px;margin-top:0.429rem;background:linear-gradient(90deg,rgba(255,255,255,0),#fff);border-radius:2px}

/* ---------- Banner trang con ---------- */
.pbanner{display:flex;align-items:center;gap:1rem;color:#fff;border-radius:1.429rem;padding:1rem 1.429rem;margin:0.429rem 0 1.143rem;
background:radial-gradient(21.429rem 11.429rem at 92% 0%,rgba(25,195,255,.35),rgba(25,195,255,0) 70%),linear-gradient(115deg,#002b43 0%,#014454 48%,#016689 100%);box-shadow:0 0.857rem 2.143rem rgba(31,126,133,.25);animation:fu .45s ease}
.pbanner .pb-ic{width:3.857rem;height:3.857rem;border-radius:1.143rem;background:rgba(255,255,255,.16);border:1px solid rgba(255,255,255,.3);display:grid;place-items:center;flex:0 0 auto}
.pbanner b{display:block;font-size:1.35rem;font-weight:800;color:#fff}.pbanner span{display:block;color:#d2e7f2;font-size:.95rem;margin-top:2px}
@keyframes fu{from{opacity:0;transform:translateY(0.571rem)}to{opacity:1;transform:none}}
.st-key-panel{background:#fff;border:1px solid var(--line);border-radius:1.714rem;padding:1.571rem 1.857rem;box-shadow:0 0.714rem 2.143rem rgba(14,161,169,.08)}
.st-key-panel [role="radiogroup"]{gap:0.571rem;flex-wrap:wrap}
.st-key-panel :is(label[data-baseweb="radio"],[data-testid="stRadioOption"]){background:#fff;border:0.107rem solid var(--line);border-radius:1rem;padding:0.571rem 1.143rem;margin:0}
.st-key-panel :is(label[data-baseweb="radio"]:has(input:checked),[data-testid="stRadioOption"][data-selected="true"]){border-color:var(--pri);background:var(--soft)}

/* ---------- Thẻ tải ảnh (trang chủ) ---------- */
.st-key-upcard{background:linear-gradient(135deg,#e7f8f6 0%,#e9f3f9 60%,#e4f1f7 100%);border:1px solid #d5e9f3;border-radius:1.571rem;padding:0.857rem 1.286rem;box-shadow:0 0.857rem 2.286rem rgba(14,161,169,.1)}
.uphead{display:flex;align-items:center;gap:1.143rem;margin-bottom:0.571rem}
.uphead .hex{flex:0 0 3.714rem;height:3.714rem;display:grid;place-items:center;background:linear-gradient(135deg,#22c1a5,#08b8b2);clip-path:polygon(50% 0,93% 25%,93% 75%,50% 100%,7% 75%,7% 25%);filter:drop-shadow(0 0.571rem 1rem rgba(34,193,165,.4))}
.uphead h3{margin:0 0 0.286rem;padding:0;font-size:1.25rem;font-weight:800;color:var(--ink)}
.uphead p{margin:0;color:#5b9193;font-size:.98rem;line-height:1.5}
.uphead .hw{margin-left:auto;font-family:'Dancing Script',cursive;font-size:1.25rem;color:#337d80;transform:rotate(-5deg);text-align:right;line-height:1.1;flex:0 0 auto}
.demo{position:relative;display:flex;align-items:center;gap:0.714rem;justify-content:flex-end}
.demo .paper{width:clamp(5rem,8vw,8.571rem);flex:0 1 auto;min-width:0}
.demo .arrow{color:#0f9db3;flex:0 0 auto}
.demo .res{position:relative;flex:1;min-width:0;background:#fff;border-radius:1rem;padding:0.714rem 1rem;box-shadow:0 0.714rem 1.857rem rgba(14,161,169,.14);border:1px solid #dcedf5;min-width:0}
.demo .res .badge{position:absolute;top:-13px;right:0.714rem;background:#12b886;color:#fff;font-size:.72rem;font-weight:700;border-radius:71.357rem;padding:0.286rem 0.857rem;box-shadow:0 0.429rem 1rem rgba(18,184,134,.35)}
.demo .res h4{margin:0;padding:0;font-size:1.05rem;color:var(--ink)}.demo .res h4 i{float:right;font-style:normal;color:#12b886}
.demo .res b{display:block;color:var(--ink);font-size:.9rem;margin:2px 0 0.571rem}
.demo .res div{font-size:.78rem;color:#4e8486;margin-top:0.286rem;line-height:1.35}
.demo .res small{display:block;margin-top:0.571rem;font-size:.68rem;color:#95c4c5}
[data-testid="stFileUploaderDropzone"]{display:flex;flex-direction:column;align-items:center;justify-content:center;gap:0.571rem;border:2px dashed #06d2db;background:rgba(255,255,255,.72);border-radius:1.286rem;padding:0.714rem 0.714rem;min-height:11rem}
[data-testid="stFileUploaderDropzone"]::before{content:"";order:0;width:3.286rem;height:3.286rem;border-radius:1rem;background:#dfeef6 url("__IMGIC__") center/1.714rem no-repeat}
[data-testid="stFileUploaderDropzone"]>span{order:1}
[data-testid="stFileUploaderDropzone"]>span>button *{font-size:0!important}
[data-testid="stFileUploaderDropzone"]>span>button{font-size:0;background:var(--grad);color:#fff;border:0;border-radius:71.357rem;padding:0.571rem 2.143rem;box-shadow:0 0.714rem 1.571rem rgba(14,161,169,.35)}
[data-testid="stFileUploaderDropzone"]>span>button *{color:#fff}
[data-testid="stFileUploaderDropzone"]>span>button p{display:none}
[data-testid="stFileUploaderDropzone"]>span>button::after{content:"Tải ảnh lên";font-size:1rem;font-weight:700;color:#fff}
[data-testid="stFileUploaderDropzone"]>span>button [data-testid="stIconMaterial"]{display:none}
[data-testid="stFileUploaderDropzoneInstructions"]{order:2;text-align:center}
[data-testid="stFileUploaderDropzoneInstructions"] *{font-size:0}
[data-testid="stFileUploaderDropzoneInstructions"] svg,[data-testid="stFileUploaderDropzoneInstructions"] [data-testid="stIconMaterial"]{display:none}
[data-testid="stFileUploaderDropzoneInstructions"]::before{content:"Kéo thả ảnh hoặc chọn file  |  JPG, PNG, WEBP (tối đa 200MB)";font-size:.78rem;color:#749e9f;line-height:1.4}

/* ---------- Khám phá nhanh ---------- */
.sec-title{display:flex;align-items:center;gap:0.714rem;font-weight:700;font-size:1.02rem;color:var(--ink);margin:0.429rem 0.286rem 0}
.sec-title svg{color:var(--pri)}
.tile{display:flex;align-items:center;justify-content:space-between;gap:0.429rem;border-radius:1.286rem;padding:1rem 0.857rem;height:7.4rem;box-sizing:border-box;border:1px solid rgba(255,255,255,.7);transition:all .18s ease}
.tile .tt{display:flex;flex-direction:column;gap:0.429rem}
.tile .ib{width:2rem;height:2rem;border-radius:50%;background:rgba(255,255,255,.85);display:grid;place-items:center}
.tile b{font-size:.88rem;font-weight:700;line-height:1.25;white-space:pre-line}
.tile .ar{align-self:flex-end;opacity:.85}
.t-pink{background:linear-gradient(135deg,#e0edf6,#cbe2f0);color:#4fa3db}
.t-blue{background:linear-gradient(135deg,#e1eff6,#d0e6f1);color:#0fa19f}
.t-green{background:linear-gradient(135deg,#dcf7ea,#c8f1dd);color:#059669}
.t-orange{background:linear-gradient(135deg,#fff1dc,#ffe4bd);color:#d97706}
.t-violet{background:linear-gradient(135deg,#ddedf5,#c3dfee);color:#0f9db3}

/* ---------- Hành trình + dải tính năng ---------- */
.st-key-journey{background:#fff;border:1px solid var(--line);border-radius:1.286rem;padding:0.571rem 1.286rem;box-shadow:0 0.571rem 1.714rem rgba(14,161,169,.07);margin-top:0}
.jr{display:flex;align-items:center;gap:1.143rem}.jr .tr{font-size:1.9rem;line-height:1}
.jr .tx{flex:1}.jr b{display:block;color:var(--ink);font-size:1.02rem}.jr small{color:var(--mut)}
.jr .bar{flex:1.2;height:0.643rem;border-radius:7.071rem;background:#dfeef6;overflow:hidden;min-width:8.571rem}.jr .bar i{display:block;height:100%;border-radius:7.071rem;background:var(--grad)}
.jr .cnt{font-weight:700;font-size:.88rem;color:var(--ink);white-space:nowrap}
.feat{display:flex;justify-content:space-around;align-items:center;margin:2px 0.286rem 0;color:#4e8486;font-weight:600;font-size:.9rem;flex-wrap:wrap;gap:0.571rem}
.feat span{display:flex;align-items:center;gap:0.571rem}.feat i{width:1px;height:1.286rem;background:#cae3f0;display:inline-block}

/* ---------- Cột phải ---------- */
.st-key-quick{background:linear-gradient(135deg,#08aaaa 0%,#0ca2bd 100%);border-radius:1.429rem;padding:0.857rem 1rem 0.714rem;box-shadow:0 1rem 2.143rem rgba(14,161,169,.35)}
.qhead{display:flex;align-items:center;gap:0.857rem;color:#fff;margin-bottom:0.714rem}
.qhead .qi{width:2.714rem;height:2.714rem;border-radius:1rem;background:rgba(255,255,255,.2);display:grid;place-items:center;flex:0 0 auto}
.qhead b{display:block;font-size:1.1rem;color:#fff}.qhead span{font-size:.8rem;color:#d7eaf3}
.st-key-quick [data-testid="stForm"]{border:0;padding:0;background:transparent}
.st-key-quick [data-testid="InputInstructions"]{display:none}
.st-key-quick div[data-baseweb="input"]{background:#fff;border:0;border-radius:71.357rem;height:2.9rem}
.st-key-quick input{color:var(--ink);padding-left:1.1rem}
.st-key-quick [data-testid="stFormSubmitButton"] button{width:2.7rem;height:2.7rem;min-height:0;padding:0;border-radius:50%;background:var(--grad);border:2px solid #fff;color:#fff;font-size:1.15rem;line-height:1}
.st-key-quick [data-testid="stFormSubmitButton"] button p{color:#fff;font-size:1.2rem}
.rcard{background:#fff;border:1px solid var(--line);border-radius:1.286rem;padding:0.714rem 1rem;box-shadow:0 0.571rem 1.714rem rgba(14,161,169,.07);margin-top:0}
.rcard .rh{display:flex;align-items:center;gap:0.714rem;margin-bottom:0.286rem}.rcard .rh svg{color:var(--pri)}
.rcard .rh b{color:var(--ink);font-size:1rem}.rcard .rs{color:var(--mut);font-size:.78rem;margin:0 0 0.429rem 2.429rem}
.st-key-res{background:#fff;border:1px solid var(--line);border-radius:1.286rem;padding:0.714rem 0.857rem 0.286rem;box-shadow:0 0.571rem 1.714rem rgba(14,161,169,.07);margin-top:0}
.st-key-res{gap:0!important}
.st-key-res [data-testid="stElementContainer"],.st-key-res [data-testid="stButton"]{width:100%}
.st-key-res button>div{width:100%;justify-content:flex-start}
.st-key-res button::after{content:"›";margin-left:auto;font-size:1.2rem;color:#84cacd}
.st-key-res button{width:100%;justify-content:flex-start;gap:0.714rem;background:transparent;border:0;border-top:1px solid #e7f2f8;border-radius:0;padding:.15rem .4rem;min-height:2.1rem;color:var(--ink);box-shadow:none}
.st-key-res button:hover{background:var(--soft);transform:none;box-shadow:none}
.st-key-res button p{font-weight:500;font-size:.9rem;color:var(--ink)}
.st-key-res button [data-testid="stIconMaterial"]{color:var(--pri)}
.hrow{display:flex;align-items:center;gap:0.857rem;padding:0.357rem 2px;border-top:1px solid #e7f2f8}
.hrow:first-of-type{border-top:0}
.hrow .hc{width:2.286rem;height:2.286rem;border-radius:50%;display:grid;place-items:center;flex:0 0 auto}
.hrow b{display:block;color:var(--ink);font-size:.88rem}.hrow small{color:var(--mut);font-size:.72rem}
.hrow .hc.c0{background:#d9f7ee;color:#0f9f78}.hrow .hc.c1{background:#dceaf5;color:#4fa3db}.hrow .hc.c2{background:#ffeccd;color:#c2740a}.hrow .hc.c3{background:#d2e7f2;color:#0f9db3}
.rsh{display:flex;align-items:center;gap:0.857rem;color:var(--pri);padding:2px 0.286rem 0.857rem}
.rsh b{display:block;color:var(--ink);font-size:1rem;line-height:1.3}.rsh span{display:block;color:var(--mut);font-size:.78rem;line-height:1.3;margin-top:2px}
.hempty{color:var(--mut);font-size:.85rem;padding:0.571rem 2px}
.actcard{margin-top:1rem}
.hrow.act .actbody{flex:1 1 auto;min-width:0}
.hrow.act .actname{display:block;color:var(--pri);font-weight:700;font-size:.8rem}
.hrow.act b{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.hrow.act .actwhen{flex:0 0 auto;color:var(--mut);font-size:.75rem;white-space:nowrap}
.st-key-hclear button{border:0;background:transparent;color:var(--pri);font-size:.78rem;padding:0;min-height:0;box-shadow:none}
.quote{display:flex;align-items:center;gap:1rem;border-radius:1.286rem;padding:0.714rem 1rem;margin-top:0;background:linear-gradient(135deg,#e4f1f7,#ecf5f9);border:1px solid #d8eaf4}
.quote .lf{font-size:2.2rem;line-height:1}.quote p{margin:0;font-style:italic;color:#337d80;font-size:.85rem;line-height:1.5}.quote em{display:block;text-align:right;color:var(--pri);font-size:.8rem;font-weight:600;margin-top:0.286rem}

/* ---------- Hộp thoại tài liệu ---------- */
.ptwrap{overflow-x:auto;padding-bottom:0.429rem}
.ptgrid{display:grid;grid-template-columns:repeat(18,minmax(3.857rem,1fr));grid-template-rows:repeat(7,auto) 0.857rem auto auto;gap:0.214rem;min-width:71.429rem}
.ptc{border-radius:0.5rem;padding:0.214rem 0.286rem;text-align:center;line-height:1.15;display:flex;flex-direction:column;align-items:center;min-height:4.429rem;border:1px solid rgba(22,50,64,.08)}
.ptc i{font-style:normal;font-size:.62rem;align-self:flex-start;color:#4e8486}.ptc b{font-size:1.02rem;color:var(--ink)}
.ptc span{font-size:.54rem;color:#3c7376;white-space:nowrap}.ptc em{font-style:normal;font-size:.56rem;color:#4e8486;margin-top:auto}
.ptx{background:#e7f2f8;justify-content:center}.ptx b{font-size:.7rem;color:#749e9f}
.ptleg{display:flex;flex-wrap:wrap;gap:0.429rem 1.143rem;margin:0.714rem 0 0.286rem;font-size:.78rem;color:#4e8486}.ptleg span{display:flex;align-items:center;gap:0.429rem}.ptleg i{width:1rem;height:1rem;border-radius:0.286rem;display:inline-block;border:1px solid rgba(22,50,64,.12)}
.kl-kiem{background:#ffd6d6}.kl-kt{background:#ffe3c2}.chuyen{background:#fff0a8}.sau-chuyen{background:#d8f0c8}.a-kim-loai{background:#c7eee3}.phi-kim{background:#cfe6f1}.halogen{background:#bfddec}.khi-hiem{background:#c5e0ee}.lantan{background:#cae0f0}.actini{background:#bcd7ec}
.reftbl{overflow-x:auto}.reftbl table{width:100%;border-collapse:collapse;font-size:.88rem}
.reftbl th{background:#e9f3f9;color:var(--ink);text-align:left;padding:0.571rem 0.714rem;position:sticky;top:0}
.reftbl td{padding:0.571rem 0.714rem;border-top:1px solid #e7f2f8;color:#254656;vertical-align:top}
.rxr{display:flex;gap:0.857rem;align-items:center;padding:0.643rem 2px;border-top:1px solid #e7f2f8}.rxr:first-child{border-top:0}
.rxt{flex:0 0 10.714rem;background:#e9f3f9;color:#0ea1a9;border-radius:71.357rem;padding:0.214rem 0.714rem;font-size:.74rem;font-weight:700;text-align:center}
.rxe{display:flex;align-items:center;flex-wrap:wrap;gap:0.429rem;color:var(--ink);font-weight:600;font-size:.95rem}
.rxa{display:inline-flex;flex-direction:column;align-items:center;min-width:3.286rem;line-height:1}.rxa small{font-size:.62rem;color:#749e9f;font-weight:500;white-space:nowrap}.rxa i{font-style:normal;font-size:1.2rem;color:#0ea1a9}

/* ---------- Bảng tính tan ---------- */
.soltbl{overflow-x:auto}.soltbl table{border-collapse:separate;border-spacing:2px;font-size:.78rem;width:100%}
.soltbl th{background:#e9f3f9;color:var(--ink);padding:.3rem .4rem;font-weight:700;white-space:nowrap}
.soltbl td{text-align:center;font-weight:700;padding:.32rem .2rem;border-radius:.3rem}
.sol-t{background:#d7f5e5;color:#087a4a}.sol-i{background:#fff0c2;color:#a96800}.sol-k{background:#ffd9d9;color:#c2272d}.sol-b{background:#d7eaf3;color:#159995}.sol-x{background:#e7f0f4;color:#749e9f}.sol-q{background:#f2f7fa;color:#9cc5c5}
.sol-sel{outline:3px solid #0ea1a9;outline-offset:-1px;box-shadow:0 0 0 4px rgba(14,161,169,.25)}
.solres{display:flex;align-items:center;flex-wrap:wrap;gap:.8rem;margin:.4rem 0 .7rem}.solres b{font-size:1.5rem;color:var(--ink)}
.solbadge{padding:.3rem .85rem;border-radius:999px;font-weight:700;font-size:.85rem}
.sollg{display:flex;flex-wrap:wrap;gap:.4rem .9rem;margin-top:.6rem;font-size:.78rem;color:#4e8486;align-items:center}.sollg span{padding:.1rem .5rem;border-radius:.3rem;font-weight:700}

/* ---------- Thành phần chung ---------- */
[data-testid="stWidgetLabel"] p{font-weight:700;color:var(--ink);border-left:0.286rem solid var(--pri);padding-left:0.643rem}
.st-key-gsearch [data-testid="stWidgetLabel"],.st-key-quick [data-testid="stWidgetLabel"]{display:none}
button[kind="primary"],[data-testid="stBaseButton-primary"],[data-testid="stBaseButton-primary"]{background:var(--grad);border:0;color:#fff;border-radius:0.857rem;font-weight:700;padding:.55rem 1.3rem}
[data-testid="stBaseButton-secondary"]{border-radius:0.857rem;border-color:var(--line)}
button{transition:transform .15s ease,box-shadow .15s ease}
button:hover{transform:translateY(-1px);box-shadow:0 0.429rem 1.143rem rgba(14,161,169,.22)}
.st-key-jbtn button{border-radius:71.357rem;background:var(--grad);color:#fff;border:0;padding:.6rem 1.4rem;font-weight:700;white-space:nowrap}
.st-key-jbtn button p{color:#fff}
div[data-baseweb="input"],div[data-baseweb="textarea"]{border-radius:0.857rem}
[data-testid="stImageCaption"],[data-testid="stCaptionContainer"] p{font-size:1rem;font-weight:600;opacity:1}
.errtop{color:#b00000;font-weight:800;font-size:1.15rem;line-height:1.6;background:#fff;border:3px solid #e00000;border-radius:0.857rem;padding:0.857rem 1.143rem;margin:0.429rem 0 0.857rem}
button:disabled,[data-testid="stBaseButton-primary"]:disabled{background:#d2e7f2!important;color:#8bb7b9!important;box-shadow:none!important;transform:none!important}
button:disabled p{color:#8bb7b9!important}
.usage{display:flex;align-items:center;gap:0.714rem;background:#fff;border:1px solid var(--line);border-radius:1rem;padding:0.429rem 1rem;color:var(--mut);margin-top:0.429rem;font-size:.85rem}
.usage b{color:var(--pri)}
.disc{color:var(--mut);font-size:.75rem;margin:0.286rem 0.286rem 0}
@media(max-width:900px){.hero3{padding:1.429rem 1.429rem}.hero3 .hr{display:none}.hero3 h1{font-size:1.8rem}.hero3 h1 em{font-size:2.3rem}.st-key-panel{padding:1rem}.uphead .hw{display:none}.demo{flex-wrap:wrap}}
@media(prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}
@media(max-width:640px){
html{font-size:14.5px!important}
.block-container{padding:2.8rem .7rem 1rem!important}
.hero3{padding:1rem 1.1rem;border-radius:1.2rem}
.hero3 h1{font-size:1.5rem}.hero3 h1 em{font-size:1.9rem}.hero3 .sub{font-size:.9rem}
.hero3 .chips span{font-size:.78rem;padding:.35rem .7rem}
.st-key-topbar [data-testid="stHorizontalBlock"]{flex-direction:row!important;flex-wrap:nowrap!important;gap:.5rem!important}
.st-key-topbar [data-testid="stColumn"]{min-width:0!important;width:auto!important}
.st-key-topbar [data-testid="stColumn"]:first-child{flex:1 1 auto!important}
.st-key-topbar [data-testid="stColumn"]:last-child{flex:0 0 auto!important}
.st-key-topbar [data-testid="stColumn"]:last-child{display:none!important}
.st-key-topbar [data-testid="stColumn"]:first-child{flex:1 1 100%!important;width:100%!important}
.st-key-topbar [data-testid="stHorizontalBlock"]{flex-wrap:wrap!important;row-gap:.9rem!important}
.st-key-topbar .tb-bc{line-height:1.6;padding:.2rem 0}
.st-key-topbar [data-testid="stColumn"]:nth-child(2){flex:1 1 100%!important;min-width:100%!important;width:100%!important}
.hero3 .sub{display:none}
[data-testid="stExpandSidebarButton"]{background:var(--grad)!important;border-radius:999px!important;width:auto!important;height:2.4rem!important;padding:0 .9rem!important;box-shadow:0 6px 16px rgba(14,161,169,.4)!important;display:inline-flex!important;align-items:center;gap:.35rem}
[data-testid="stExpandSidebarButton"] *{color:#fff!important;fill:#fff!important}
[data-testid="stExpandSidebarButton"]::after{content:"Menu";color:#fff;font-weight:700;font-size:.9rem}
.hero3 h1{margin-bottom:.7rem}
.st-key-tilesrow [data-testid="stHorizontalBlock"]{flex-direction:row!important;flex-wrap:wrap!important;gap:.6rem!important}
.st-key-tilesrow [data-testid="stHorizontalBlock"]>[data-testid="stColumn"]{flex:1 1 calc(50% - .6rem)!important;min-width:calc(50% - .6rem)!important}
.uphead .hw{display:none}.uphead{gap:.8rem}.uphead h3{font-size:1.05rem}.uphead p{font-size:.82rem}
.demo{flex-direction:column;align-items:stretch}.demo .paper,.demo .arrow{display:none}
.jr{flex-wrap:wrap}.jr .bar{flex:1 1 100%;order:3}
.feat{display:grid;grid-template-columns:1fr 1fr;gap:.4rem}.feat i{display:none}
.tile{height:5.2rem}
.st-key-panel{padding:.8rem .9rem}
.st-key-quick [data-testid="stHorizontalBlock"]{flex-direction:row!important;flex-wrap:nowrap!important;gap:.5rem!important}
.st-key-quick [data-testid="stColumn"]{min-width:0!important}
.st-key-quick [data-testid="stColumn"]:first-child{flex:1 1 auto!important}
.st-key-quick [data-testid="stColumn"]:last-child{flex:0 0 auto!important;width:auto!important}
.st-key-jbtn button{width:100%}
}
</style>
"""

# Biểu tượng cho từng mục điều hướng (thứ tự = thứ tự trong thanh bên)
NAV_ICON_ORDER = ["home", "structure", "atom", "flask", "isomer", "equipment", "mind", "practice", "test", "clock", "sparkle"]
_nav_css = "".join(
    f'.st-key-sidenav label[data-baseweb="radio"]:nth-of-type({i + 1}){{--ic:{_mask(n)}}}.st-key-sidenav [role="radiogroup"]>div:nth-of-type({i + 1}) [data-testid="stRadioOption"]{{--ic:{_mask(n)}}}' for i, n in enumerate(NAV_ICON_ORDER)
)
_ROOT = "clamp(9px, 1.6vh, 16px)" if st.session_state.get("nav", "Trang chủ") == "Trang chủ" else "14px"
CSS = (CSS.replace("__ROOT__", _ROOT).replace("__NAVICONS__", _nav_css)
          .replace("__SEARCHIC__", _uri(icon_svg("search", "#6fafb2", 20)))
          .replace("__IMGIC__", _uri(icon_svg("image", "#0ea1a9", 30))))
st.markdown(CSS, unsafe_allow_html=True)
_UP_BTN = {"en": "Upload image", "bi": "Tải ảnh lên · Upload image"}
_UP_HINT = {"en": "Drag and drop an image or choose a file  |  JPG, PNG, WEBP (max 200MB)",
            "bi": "Kéo thả ảnh hoặc chọn file · Drag and drop or choose a file  |  JPG, PNG, WEBP (200MB)"}
st.markdown("<style>"
            ".st-key-sbacct{margin:.2rem 0 .9rem}"
            ".acct{background:linear-gradient(135deg,rgba(16,169,181,.28),rgba(11,170,202,.22));border:1px solid rgba(10,201,234,.35);border-radius:16px;padding:.8rem .85rem}"
            ".acct-top{display:flex;align-items:center;gap:.7rem}"
            ".acct .avt{flex:0 0 auto;width:2.9rem;height:2.9rem;border-radius:50%;display:flex;align-items:center;justify-content:center;font-weight:800;font-size:1.05rem;color:#fff;background:linear-gradient(135deg,#16929f,#0baaca);box-shadow:0 .3rem .9rem rgba(5,166,187,.45)}"
            ".acct .avt.guest{background:rgba(255,255,255,.14);box-shadow:none}"
            ".acct .who{min-width:0}.acct .who b{display:block;color:#fff;font-size:1rem;line-height:1.2;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}"
            ".acct .who span{display:block;color:#afd5e8;font-size:.78rem;margin-top:.1rem}"
            ".acct .role{display:inline-block;margin-left:.35rem;padding:0 .4rem;border-radius:99px;background:rgba(255,255,255,.16);font-size:.68rem;color:#fff}"
            ".acct-st{display:flex;align-items:center;gap:.4rem;margin-top:.6rem;font-size:.74rem;color:#c5e0ee}"
            ".acct-st i{width:.55rem;height:.55rem;border-radius:50%;background:#b0bfbf;flex:0 0 auto}.acct-st i.ok{background:#34d399}.acct-st i.warn{background:#fbbf24}.acct-st i.err{background:#f87171}"
            ".acct-kpi{display:grid;grid-template-columns:1fr 1fr;gap:.5rem;margin-top:.65rem}"
            ".acct-kpi div{background:rgba(255,255,255,.09);border-radius:12px;padding:.45rem .3rem;text-align:center}"
            ".acct-kpi b{display:block;color:#fff;font-size:1.25rem;line-height:1.1}.acct-kpi span{display:block;color:#afd5e8;font-size:.68rem;margin-top:.15rem}"
            ".acct-none{margin-top:.6rem;font-size:.76rem;color:#afd5e8;text-align:center}"
            ".st-key-sbacct button{width:100%}"
            ".tb-right .av.guest{background:#d9ebf4;color:#16929f}"
            "@media(max-width:640px){.acct-kpi b{font-size:1.1rem}}"
            "</style>", unsafe_allow_html=True)
st.markdown("<style>@media(max-width:640px){.block-container{padding-left:.7rem!important;padding-right:.7rem!important}"
            "[data-testid='stDataFrame']{max-width:100%;overflow-x:auto}.stTabs [data-baseweb='tab-list']{overflow-x:auto}"
            "[data-testid='stFileUploaderDropzone']{padding:1rem!important}}</style>", unsafe_allow_html=True)
if i18n.lang() != "vi":   # nút/dòng chú thích của khung tải ảnh được viết bằng CSS nên phải đổi ở đây
    st.markdown('<style>[data-testid="stFileUploaderDropzone"]>span>button::after{content:"%s"}'
                '[data-testid="stFileUploaderDropzoneInstructions"]::before{content:"%s"}</style>'
                % (_UP_BTN[i18n.lang()], _UP_HINT[i18n.lang()]), unsafe_allow_html=True)
st.markdown("<style>[data-testid='stSidebar'] [data-testid='stWidgetLabel'] p{color:#d5e9f3!important;font-weight:600}"
            "[data-testid='stSidebar'] [data-baseweb='select'] *{color:#fff!important}</style>", unsafe_allow_html=True)
if i18n.lang() != "vi":   # chữ song ngữ dài hơn: ô công cụ cao tự động, dòng tiếng Anh nhỏ bên dưới
    st.markdown("<style>.tile{height:auto!important;min-height:7.4rem}.tile b small{display:block;font-weight:500;opacity:.8;font-size:.74rem;margin-top:2px}"
                ".pbanner span{font-size:.88rem}</style>", unsafe_allow_html=True)

pw = st.secrets.get("APP_PASSWORD", "")
if pw and st.text_input("Mật khẩu lớp học", type="password") != pw:
    st.stop()

# Khi cập nhật mã, dữ liệu kết quả cũ trong phiên đang mở có thể thiếu trường mới. Xóa các kết quả cũ để tránh lỗi KeyError.
SCHEMA = 5
if st.session_state.get("_schema") != SCHEMA:
    for _k in ("mm", "iso", "iso_nm", "iso_und", "bm", "eq", "rx", "res", "pq"):
        st.session_state.pop(_k, None)
    st.session_state["_schema"] = SCHEMA
st.session_state.setdefault("n", 0)
st.session_state.setdefault("res", None)
st.session_state.setdefault("hist", [])
st.session_state.setdefault("chat", [])


def errbanner(*lines):
    body = "<br>".join(html.escape(tx(str(x), sep="\n")).replace("\n", "<br>") for x in lines if x)
    return f'<div class="errtop">❌ {body}</div>'


def show_top_error(top, msg, exc=None):
    """Hiện lỗi ở ĐẦU tab, chữ đỏ in đậm."""
    with top:
        st.markdown(errbanner(msg), unsafe_allow_html=True)
        if exc is not None:
            st.caption(f"Chi tiết kỹ thuật: {type(exc).__name__}: {str(exc)[:400]}")


# ---------------- Lịch sử tra cứu của học sinh ----------------
# Mỗi lượt: {"q": nội dung, "k": loại, "d": ngày, "t": giờ, "p": dữ liệu để tra lại (tùy chọn)}.
# Học sinh đã đăng nhập thì lượt tra cứu được lưu vào tệp riêng của học sinh đó (history_store.py),
# lần sau nhập lại tên là thấy lại. Không có tên thì chỉ giữ trong phiên đang mở.
HIST_MAX = 300
try:
    from zoneinfo import ZoneInfo
    _TZ = ZoneInfo("Asia/Ho_Chi_Minh")
except Exception:
    _TZ = None


def _now():
    return datetime.now(_TZ) if _TZ else datetime.now()


def cur_auth():
    """Danh tính hiện tại của phiên: None (khách), học sinh hoặc giáo viên."""
    return st.session_state.get("auth")


def student_name():
    """Khóa lưu dữ liệu của học sinh đã đăng nhập ('Tên [LỚP]'); khách và giáo viên thì rỗng (chỉ lưu trong phiên)."""
    a = cur_auth()
    return a["key"] if cr.is_student(a) else ""


def add_history(label, kind="Công thức", payload=None):
    """Ghi một lượt tra cứu (bỏ trùng liên tiếp); học sinh đã đăng nhập thì lưu luôn vào kho dữ liệu."""
    h = st.session_state.hist
    label = (label or "").strip()
    if not label or (h and h[0].get("q") == label and h[0].get("k") == kind):
        return
    now = _now()
    e = {"q": label[:200], "k": kind, "d": now.strftime("%Y-%m-%d"), "t": now.strftime("%H:%M")}
    if payload:
        e["p"] = payload
    h.insert(0, e)
    del h[HIST_MAX:]
    who = student_name()
    if who:
        try:
            cr.append_history(cur_auth(), who, dict(e))
        except OSError:
            pass   # ổ đĩa chỉ đọc: vẫn giữ trong phiên


# ---- Lưu kết quả để mở lại xem (không gọi AI lần nữa) ----
# Mỗi lượt tra cứu có "p": {"rid": mã}. Nội dung kết quả lưu riêng theo mã đó (history_store.res_*),
# khách thì giữ trong phiên.
SNAP_KEYS = {"Phản ứng": ("rx",), "Dụng cụ": ("eq",), "Sơ đồ": ("mm",),
             "Đồng phân": ("iso", "iso_nm", "iso_und"), "Mô phỏng": ("sim",), "Hỏi đáp": ("qa",)}
_SNAP_DROP = {"photo", "am", "am_dur", "am_ket", "am_ket_dur"}   # ảnh gốc và âm thanh AI quá nặng, không lưu


def _snap_clean(o):
    if isinstance(o, dict):
        return {str(k): _snap_clean(v) for k, v in o.items() if k not in _SNAP_DROP and not isinstance(v, (bytes, bytearray))}
    if isinstance(o, (list, tuple, set, frozenset)):
        return [_snap_clean(v) for v in o if not isinstance(v, (bytes, bytearray))]
    if isinstance(o, (str, int, float, bool)) or o is None:
        return o
    return str(o)


def _stash_photo(img):
    """Nhớ bản thu nhỏ của ảnh học sinh vừa tra cứu để lưu kèm lượt tra (giáo viên xem lại được hình)."""
    try:
        im = Image.open(io.BytesIO(img)).convert("RGB")
        im.thumbnail((480, 480))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=60)
        st.session_state["_photo_thumb"] = base64.b64encode(buf.getvalue()).decode()
    except Exception:
        st.session_state.pop("_photo_thumb", None)


def log_result(label, kind, data=None, extra=None):
    """Ghi lượt tra cứu kèm kết quả đã có trong phiên (hoặc `data`), để lần sau mở lại xem ngay."""
    label = (label or "").strip()
    if not label:
        return
    h = st.session_state.hist
    now = _now()
    if h and h[0].get("q") == label[:200] and h[0].get("k") == kind and (h[0].get("p") or {}).get("rid"):
        rid = h[0]["p"]["rid"]   # tra lại đúng nội dung vừa rồi: ghi đè kết quả cũ
    else:
        rid = hashlib.sha1(f"{kind}|{label}|{now.isoformat()}|{random.random()}".encode()).hexdigest()[:14]
    try:
        if data is None:
            data = {k: st.session_state.get(k) for k in SNAP_KEYS.get(kind, ())}
        data = dict(data)
        _thumb = st.session_state.pop("_photo_thumb", None)
        if _thumb:
            data["thumb"] = _thumb
        blob = json.dumps(_snap_clean(data), ensure_ascii=False) if any(v for v in data.values()) else None
    except Exception:
        blob = None
    if blob:
        st.session_state.setdefault("_snaps", {})[rid] = blob
        who = student_name()
        if who:
            try:
                cr.save_result(cur_auth(), who, rid, blob)
            except OSError:
                pass   # Sheets/ổ đĩa tạm lỗi: vẫn xem lại được trong phiên này
    payload = {**({"rid": rid} if blob else {}), **(extra or {})}
    add_history(label, kind, payload or None)


def load_result(h):
    """Kết quả đã lưu của một lượt (dict) hoặc None."""
    rid = (h.get("p") or {}).get("rid")
    if not rid:
        return None
    blob = st.session_state.get("_snaps", {}).get(rid)
    if blob is None and student_name():
        try:
            blob = cr.read_result(cur_auth(), student_name(), rid)
        except OSError:
            blob = None
        if blob:
            st.session_state.setdefault("_snaps", {})[rid] = blob
    try:
        d = json.loads(blob) if blob else None
    except ValueError:
        return None
    return d if isinstance(d, dict) else None


def _hkey(x):
    return (x.get("d"), x.get("t"), x.get("k"), x.get("q"))


def sync_student():
    """Gọi mỗi lần chạy và khi đăng nhập/đăng xuất: nạp lịch sử đã lưu của tài khoản (hoặc gắn các lượt đã tra cứu khi còn là khách)."""
    who = student_name()
    prev = st.session_state.get("_hist_owner")
    if prev == who:
        return
    cur = st.session_state.hist
    try:
        saved = cr.read_history(cur_auth(), who) if who else []
    except OSError:
        saved = []   # Sheets/ổ đĩa tạm lỗi: vẫn dùng app, lượt mới ghi lại khi nối được
    if who and not prev and cur:   # đã tra cứu khi còn là khách: gắn vào tài khoản vừa đăng nhập
        seen = {_hkey(x) for x in saved}
        saved = sorted([x for x in cur if _hkey(x) not in seen] + saved, key=lambda x: (x.get("d", ""), x.get("t", "")), reverse=True)[:HIST_MAX]
        try:
            cr.write_history(cur_auth(), who, saved)
        except OSError:
            pass
    st.session_state.hist = saved
    st.session_state["_hist_owner"] = who
    if who:
        try:
            cr.touch_visit(cur_auth(), who, _now().strftime("%Y-%m-%d %H:%M"))   # ghi nhận lần truy cập để giáo viên xem
        except OSError:
            pass


def _set_token(on, au=None):
    """Nhớ (hoặc quên) đăng nhập: học sinh giữ trong địa chỉ trang để tải lại vẫn còn; cả học sinh và giáo viên được lưu mã ký vào trình duyệt để lần sau vào tự đăng nhập (nếu bật Ghi nhớ)."""
    ss = st.session_state
    try:
        if on and cr.is_student(au):
            tok = cr.make_token(_SECRET, au["cls"], au["name"])
            st.query_params["tk"] = tok
            ss["_tk_push"] = tok if ss.get("remember", True) else ""
        elif on and cr.is_teacher(au):
            who = ss.get("_tch_who")
            ss["_tk_push"] = cr.make_teacher_token(_SECRET, *who) if who and ss.get("remember", True) else ""
        else:
            st.query_params.pop("tk", None)
            ss["_tk_push"] = ""
    except Exception:
        pass


def finish_login(au, msg):
    ss = st.session_state
    ss["auth"] = au
    ss["lg_fail"] = 0
    ss["_toast"] = msg
    ss.pop("_prof", None)
    _set_token(True, au)
    sync_student()


def is_logged_in():
    """Đã đăng nhập (học sinh hoặc giáo viên) mới được dùng các tab ngoài Trang chủ."""
    a = cur_auth()
    return bool(a) and (cr.is_student(a) or cr.is_teacher(a))


def do_logout():
    ss = st.session_state
    ss["auth"] = None
    ss["nav"] = "Trang chủ"
    ss["nav_side"] = "Trang chủ"
    ss.pop("_prof", None)
    ss["_toast"] = tx("Đã đăng xuất.", "Logged out.")
    _set_token(False)
    ss["pq"] = None
    sync_student()


_AUTH_ERR = {
    "bad_code": ("Mã lớp gồm 2-20 ký tự chữ, số, gạch nối.", "The class code is 2-20 letters, digits or dashes."),
    "bad_name": ("Họ tên cần 2-40 ký tự, bắt đầu bằng chữ cái và không có ký tự đặc biệt.", "Your name needs 2-40 characters, starting with a letter, with no special symbols."),
    "bad_pin": ("PIN phải từ 4 đến 12 ký tự.", "The PIN must be 4-12 characters."),
    "mismatch": ("Hai lần nhập PIN chưa giống nhau.", "The two PINs do not match."),
    "no_class": ("Mã lớp không tồn tại. Hãy hỏi giáo viên mã lớp.", "Unknown class code. Ask your teacher for it."),
    "no_account": ("Chưa có tài khoản với tên này trong lớp. Hãy chọn \"Đăng ký lần đầu\".", "No account with this name in the class. Choose \"First time here\"."),
    "exists": ("Tên này đã có tài khoản trong lớp. Hãy chọn \"Đã có tài khoản\" và nhập PIN.", "This name already has an account in the class. Choose \"I have an account\" and enter the PIN."),
    "wrong": ("Sai PIN. Quên PIN thì nhờ giáo viên đặt lại.", "Wrong PIN. If you forgot it, ask your teacher to reset it."),
}


def _auth_error(stt):
    vi, en = _AUTH_ERR.get(stt, (stt, stt))
    return tx(vi, en)


def submit_student_auth(mode, code, name, pin, pin2):
    """Đăng nhập lại hoặc đăng ký lần đầu. Trả về chuỗi lỗi, hoặc '' nếu thành công."""
    ss = st.session_state
    if ss.get("lg_fail", 0) >= 5:
        return tx("Nhập sai quá nhiều lần. Hãy tải lại trang hoặc nhờ giáo viên đặt lại PIN.", "Too many wrong attempts. Reload the page or ask your teacher to reset the PIN.")
    try:
        if mode == "register":
            stt, nm = cr.register(code, name, pin, pin2, _now().strftime("%Y-%m-%d %H:%M"))
            ok = stt == "new"
        else:
            stt, nm = cr.login(code, name, pin)
            ok = stt == "ok"
    except OSError:
        return tx("Không kết nối được nơi lưu dữ liệu: ", "Cannot reach the data store: ") + hs.last_error
    if not ok:
        if stt in ("wrong", "no_account", "exists"):
            ss["lg_fail"] = ss.get("lg_fail", 0) + 1
        return _auth_error(stt)
    finish_login(cr.make_auth(cr.STUDENT, code, nm),
                 tx(f"Chào {nm}! Đã tạo tài khoản, hãy nhớ PIN nhé.", f"Welcome {nm}! Account created, remember your PIN.") if stt == "new"
                 else tx(f"Chào mừng {nm} quay lại!", f"Welcome back, {nm}!"))
    return ""


_TEACHER_INVITE = str(st.secrets.get("TEACHER_INVITE", "") or "")   # tùy chọn: mã mời, có đặt thì mới được tự tạo mã giáo viên

_TCH_ERR = {
    "bad_name": ("Họ tên cần 2-40 ký tự, bắt đầu bằng chữ cái và không có ký tự đặc biệt.", "Your name needs 2-40 characters, starting with a letter, with no special symbols."),
    "bad_tcode": ("Mã giáo viên cần 6-24 ký tự, không có khoảng trắng.", "The teacher code needs 6-24 characters with no spaces."),
    "mismatch": ("Hai lần nhập mã chưa giống nhau.", "The two codes do not match."),
    "taken": ("Mã này đã có người dùng, hãy chọn mã khác.", "This code is already taken, choose another one."),
    "invite": ("Mã mời chưa đúng. Hãy hỏi quản trị viên của trường/nhóm.", "Wrong invitation code. Ask your administrator."),
}


def submit_teacher_auth(name, code):
    """Đăng nhập giáo viên bằng mã chung (TEACHER_CODE trong Secrets) hoặc mã cá nhân đã tự tạo."""
    ss = st.session_state
    if ss.get("lg_fail", 0) >= 5:
        return tx("Nhập sai quá nhiều lần. Hãy tải lại trang.", "Too many wrong attempts. Reload the page.")
    name = cr.clean_name(name)
    if not cr.valid_name(name):
        return tx("Hãy nhập họ và tên giáo viên.", "Enter the teacher's full name.")
    ok = bool(_TEACHER_CODE) and cr.check_teacher_code(code, _TEACHER_CODE)
    ss["_tch_name"] = name
    ss["_tch_who"] = ("*", hashlib.sha256(_TEACHER_CODE.encode()).hexdigest()[:8]) if ok else None
    if not ok:
        try:
            nm_ = cr.login_teacher(code, name)
            ok = nm_ is not None
            if ok:
                ss["_tch_who"] = (nm_, cr.teacher_salt(nm_))
        except OSError:
            return tx("Không kết nối được nơi lưu dữ liệu: ", "Cannot reach the data store: ") + hs.last_error
    if not ok:
        ss["lg_fail"] = ss.get("lg_fail", 0) + 1
        return tx("Tên hoặc mã giáo viên chưa đúng. Chưa có mã? Chọn \"Chưa có mã, tạo mã\".", "Wrong name or teacher code. No code yet? Choose \"No code yet, create one\".")
    _w = ss.get("_tch_who") or ("", "")
    finish_login(cr.make_auth(cr.TEACHER, cr.tid_of(*_w), ss.get("_tch_name") or ("" if _w[0] == "*" else _w[0])), tx("Đã đăng nhập giáo viên.", "Logged in as teacher."))
    return ""


def submit_teacher_register(name, code, code2, invite):
    """Giáo viên chưa có mã tự tạo mã rồi đăng nhập luôn. Trả về chuỗi lỗi, hoặc '' nếu thành công."""
    ss = st.session_state
    if ss.get("lg_fail", 0) >= 5:
        return tx("Thử quá nhiều lần. Hãy tải lại trang.", "Too many attempts. Reload the page.")
    if _TEACHER_INVITE and not hmac.compare_digest(str(invite or "").strip().encode(), _TEACHER_INVITE.encode()):
        ss["lg_fail"] = ss.get("lg_fail", 0) + 1
        return tx(*_TCH_ERR["invite"])
    try:
        stt = cr.register_teacher(name, code, code2, _now().strftime("%Y-%m-%d %H:%M"), _TEACHER_CODE)
    except OSError:
        return tx("Không kết nối được nơi lưu dữ liệu: ", "Cannot reach the data store: ") + hs.last_error
    if stt != "new":
        return tx(*_TCH_ERR[stt])
    try:
        nm_ = cr.login_teacher(code)
        ss["_tch_who"] = (nm_, cr.teacher_salt(nm_)) if nm_ else None
    except OSError:
        ss["_tch_who"] = None
    _w = ss.get("_tch_who") or ("", "")
    finish_login(cr.make_auth(cr.TEACHER, cr.tid_of(*_w), _w[0]), tx(f"Đã tạo mã và đăng nhập giáo viên. Hãy ghi nhớ mã: {code.strip()}", f"Teacher code created and logged in. Remember your code: {code.strip()}"))
    return ""


def on_lang():
    try:
        st.query_params["lang"] = st.session_state.get("lang", "vi")
    except Exception:
        pass


APP_BUILD = "2026-12-29-a"   # đổi mỗi lần cập nhật để biết app đang chạy bản nào (hiện ở cuối thanh bên)

sync_student()


def used_today():
    today = _now().strftime("%Y-%m-%d")
    return sum(1 for h in st.session_state.hist if h.get("d") == today and h.get("k") != "Luyện tập")


def over_quota():
    """Hết lượt gọi AI: quá số lượt của phiên, hoặc (nếu đặt MAX_PER_DAY) quá số lượt trong ngày của học sinh có tên."""
    return (MAX_PER_SESSION > 0 and st.session_state.n >= MAX_PER_SESSION) or (MAX_PER_DAY > 0 and bool(student_name()) and used_today() >= MAX_PER_DAY)


# ---------------- Công thức cấu tạo viết tay ----------------
def _log_result():
    r = st.session_state.res
    smi = ((r[0].get("smiles") if r else "") or "").strip()
    if smi:
        mol, num = chem_numbers(smi)
        # Công thức sai hóa trị (vd. C nối 5 nét) thì RDKit không dựng được phân tử nên không có công thức phân tử.
        # Trước đây trường hợp này không được ghi nên giáo viên không thấy em nào sai; nay ghi bằng chính SMILES em vẽ.
        label = num["formula"] if num else smi
        _fid = st.session_state.get("_hw_fid")
        _p = {"smi": smi, **({"fid": _fid} if _fid else {})}   # fid: ảnh gốc trong kho ảnh viết tay
        if st.session_state.get("_photo_thumb"):
            log_result(label, "Công thức", {}, extra=_p)   # lưu cả ảnh học sinh đưa lên
        else:
            add_history(label, "Công thức", _p)
    st.session_state.pop("_photo_thumb", None)
    st.session_state.pop("_hw_fid", None)


def _save_hw_photo(img):
    """Học sinh đã đăng nhập: lưu ảnh công thức viết tay vào kho riêng (giáo viên xem lại, học sinh xem lại ở mục Ảnh em đã gửi).
    Lỗi lưu (Sheets/ổ đĩa tạm lỗi) không chặn việc phân tích."""
    st.session_state.pop("_hw_fid", None)
    st.session_state.pop("_hw_list", None)   # danh sách ảnh trong mục xem lại đã cũ
    if not student_name():
        return
    try:
        st.session_state["_hw_fid"] = cr.add_hw_photo(cur_auth(), img, _now().strftime("%Y-%m-%d %H:%M"))
    except (OSError, cr.Denied):
        pass


def _hw_gallery_ui():
    """Mục xem lại các ảnh công thức viết tay mình đã gửi (chỉ học sinh đã đăng nhập). Chỉ gọi Google Sheets khi bấm."""
    au = cur_auth()
    with st.expander(tx("🗂️ Ảnh công thức em đã gửi", "🗂️ Formula photos I sent")):
        if st.button(tx("Tải danh sách ảnh", "Load my photos"), key="hw_load"):
            try:
                st.session_state["_hw_list"] = cr.list_hw_photos(au, force=True)
            except (OSError, cr.Denied):
                st.session_state["_hw_list"] = None
                st.warning(tx("Chưa tải được danh sách ảnh, em thử lại sau ít phút nhé.", "Could not load the photo list, please try again in a few minutes."))
        lst = st.session_state.get("_hw_list")
        if lst is None:
            st.caption(tx("Mỗi ảnh công thức em chụp hoặc tải lên để phân tích đều được lưu lại ở đây (tối đa %d ảnh mới nhất)." % getattr(cr, "HW_MAX", 40),
                          "Every formula photo you analyse is saved here (latest %d)." % getattr(cr, "HW_MAX", 40)))
        elif not lst:
            st.caption(tx("Em chưa gửi ảnh nào.", "No photos yet."))
        else:
            fid = st.selectbox(tx("Chọn ảnh", "Pick a photo"), [m["id"] for m in lst], key="hw_sel",
                               format_func=lambda i: next((m["ts"] for m in lst if m["id"] == i), i))
            cache = st.session_state.setdefault("_hw_img", {})
            if fid not in cache:
                try:
                    cache[fid] = cr.read_hw_photo(au, fid)[1]
                except (OSError, cr.Denied):
                    cache[fid] = None
            if cache[fid]:
                st.image(cache[fid], width=360)
            else:
                st.warning(tx("Không mở được ảnh này.", "Could not open this photo."))


def _run_structure(top, img_bytes=None, smi=None):
    if over_quota():
        show_top_error(top, "Bạn đã dùng hết số lượt của phiên này. Hãy tải lại trang để tiếp tục.")
        return
    with st.spinner("Đang phân tích…"):
        try:
            if img_bytes:
                st.session_state.res = (analyze_image_strict(img_bytes), True)
                st.session_state.n += 1
                _stash_photo(img_bytes)
                _save_hw_photo(img_bytes)
            elif parse_student(smi)[0] is None:
                st.session_state.res = ({"smiles": smi}, False)  # SMILES sai: chấm lỗi ngay, không gọi AI
            else:
                st.session_state.res = (analyze_smiles(smi), False)
                st.session_state.n += 1
                st.session_state.pop("_photo_thumb", None)
            _log_result()
        except Exception as e:
            st.session_state.res = None
            show_top_error(top, "Có lỗi khi phân tích, hãy thử lại hoặc chụp rõ hơn.", e)


def structure_ui():
    top = st.container()  # lỗi và lý do sai hiện ở đầu tab
    # Ảnh hoặc SMILES gửi từ trang chủ: phân tích ngay
    pend_img = st.session_state.pop("pending_img", None)
    pend_smi = st.session_state.pop("pending_smi", None)
    if pend_img:
        _run_structure(top, img_bytes=pend_img)
    elif pend_smi:
        _run_structure(top, smi=pend_smi)

    PL, PR = tool_panels(("Chọn phương thức nhập dữ liệu cấu trúc phân tử.", "Choose how to enter the molecular structure."))
    with PL:
        mode = st.radio("Cách nhập", ["🖼️ Tải ảnh lên", "📷 Chụp ảnh", "⌨️ Nhập công thức"], horizontal=True, key="st_mode", label_visibility="collapsed")
        img_bytes, smi_in = None, None
        if mode.startswith("📷"):
            f = st.camera_input("Chụp công thức", key="st_cam")
            img_bytes = f.getvalue() if f else None
        elif mode.startswith("🖼️"):
            f = st.file_uploader("Chọn ảnh công thức", type=["jpg", "jpeg", "png", "webp"], key="st_up")
            img_bytes = f.getvalue() if f else None
        else:
            smi_in = st.text_input("Công thức", placeholder="Ví dụ: C2H5OH, CH3COOH, CH3CH(OH)CH3", key="st_smi").strip()

        if st.button(_one("Phân tích cấu trúc", "Analyse structure"), type="primary", disabled=not (img_bytes or smi_in), key="st_go", icon=":material/hub:"):
            if img_bytes:
                _run_structure(top, img_bytes=img_bytes)
            else:
                _smi, _note = formula_to_smiles(smi_in)
                if _smi is None:
                    show_top_error(top, _note)
                else:
                    if _note:
                        st.session_state["_st_note"] = _note
                    _run_structure(top, smi=_smi)
        if cr.is_student(cur_auth()):
            _hw_gallery_ui()
    with PR:
        if not st.session_state.res:
            empty_state("structure", ("Chưa có dữ liệu để phân tích", "No data to analyse yet"),
                        ("Vui lòng nhập hình ảnh công thức hoặc gõ công thức (ví dụ C2H5OH) và nhấn \"Phân tích cấu trúc\" để xem kết quả.", "Add a formula image or type a formula (e.g. C2H5OH) and press \"Analyse structure\" to see the result."),
                        [("Tên hợp chất", "Compound name"), ("Công thức phân tử", "Molecular formula"), ("Khối lượng mol", "Molar mass"), ("Nhóm chức", "Functional groups")])
        else:
            r, from_img = st.session_state.res
            _nt = st.session_state.pop("_st_note", "")
            if _nt:
                st.info(_nt)
            for _w in r.get("canh_bao_ctct") or []:
                st.warning("⚠️ " + _w)
            smiles_r = (r.get("smiles") or "").strip()
            _, err_r = parse_student(smiles_r) if smiles_r else (None, None)
            sai = r.get("sai") or {}
            if err_r or sai:
                with PL:   # phần báo sai nằm ở chỗ trống dưới nút Phân tích cấu trúc
                    st.markdown(errbanner("CÔNG THỨC VẼ SAI:", *(sai.get("msgs") or [err_r])), unsafe_allow_html=True)
                    if sai.get("anh") is not None:
                        st.image(sai["anh"], caption="Ảnh của em, chỗ sai được khoanh đỏ", width=420)
                    else:
                        im = draw_student(smiles_r)
                        if im is not None:
                            st.image(im, caption="Hình máy đọc lại (nguyên tử sai khoanh đỏ)")
                if sai.get("fix"):
                    st.success("Công thức đã sửa (gợi ý theo đúng hóa trị, em đối chiếu lại với đề bài):")
                    fm = Chem.MolFromSmiles(sai["fix"])
                    if fm.GetNumHeavyAtoms() <= 3:
                        fm = Chem.AddHs(fm)
                        for at in fm.GetAtoms():
                            if at.GetSymbol() == "C":
                                at.SetProp("atomLabel", "C")   # hiện chữ C như SGK
                    st.image(Draw.MolToImage(fm, size=(320, 220)))
                    if sai.get("goi_y"):
                        structure_result(sai["goi_y"], False)
                else:
                    st.info("Máy chưa tự sửa được lỗi này. Hãy sửa hình vẽ rồi tải lại, hoặc dùng mục Nhập công thức.")
            else:
                structure_result(r, from_img)
        loi_catalog_ui()


# ---------------- Trợ lý AI ----------------
ASSIST_RULES = ("Bạn là trợ lý học Hóa học thân thiện cho học sinh Việt Nam (THCS và THPT), bám sát SGK Việt Nam. "
                "Trả lời bằng tiếng Việt, ngắn gọn, rõ ràng; có phương trình, điều kiện, ví dụ khi cần. Dùng danh pháp theo SGK. "
                "Nếu không chắc chắn thì nói rõ và khuyên đối chiếu SGK. Nếu câu hỏi không liên quan đến hóa học, nhẹ nhàng đưa cuộc trò chuyện về hóa học. "
                "Khi học sinh gửi ẢNH BÀI LÀM VIẾT TAY: đọc kỹ từng dòng, nói rõ bước nào đúng, bước nào sai (hệ số, công thức, đơn vị, phép tính), "
                "nếu chữ quá mờ hoặc không đọc được thì nhờ em chụp lại rõ hơn, thẳng góc, đủ sáng.")


SOCRATIC_NOTE = (
    "\n\nCHẾ ĐỘ GỢI Ý TỪNG BƯỚC (ĐANG BẬT, ƯU TIÊN CAO HƠN MỌI QUY TẮC TRẢ LỜI Ở TRÊN). "
    "Mọi yêu cầu LÀM BÀI đều phải được gợi ý chứ không giải hộ, gồm: viết/cân bằng phương trình phản ứng, tính toán (mol, khối lượng, thể tích, hiệu suất, nồng độ), "
    "viết công thức cấu tạo hoặc đồng phân, gọi tên chất, nhận biết/phân biệt, hoàn thành sơ đồ chuyển hóa, trắc nghiệm, bài tập trong đề. "
    "Khi gặp yêu cầu như vậy, TUYỆT ĐỐI KHÔNG viết ra phương trình hoàn chỉnh, công thức, con số hay đáp án cuối cùng. "
    "Hãy trả lời ngắn (tối đa 4 câu): (1) một câu khích lệ; (2) nhắc một kiến thức hoặc bước đầu tiên cần dùng, ví dụ loại phản ứng, chất tham gia, dạng sản phẩm, "
    "nhưng KHÔNG ghi sản phẩm hay hệ số; (3) kết thúc bằng một câu hỏi dẫn dắt để em tự làm bước kế tiếp, rồi chờ em trả lời. "
    "Khi em trả lời: nếu đúng thì khen và gợi ý bước tiếp theo, nếu sai thì chỉ ra chỗ nên xem lại bằng một gợi ý mới, vẫn chưa nói đáp án. "
    "Chỉ đưa lời giải đầy đủ khi em nói rõ muốn xem lời giải/đáp án (hoặc nói đã thử mà không làm được), hoặc em đã làm xong và nhờ kiểm tra bài làm. "
    "Câu hỏi lý thuyết thuần túy (định nghĩa, tính chất, giải thích hiện tượng, danh pháp lý thuyết) thì vẫn trả lời bình thường. "
    "SAU MỖI LẦN GỢI Ý, luôn thêm một dòng cuối mời em làm ra giấy rồi gửi ảnh để nhờ xem, theo mẫu: "
    "'✍️ Em thử viết bài làm ra giấy, rồi chụp hoặc tải ảnh lên ở mục \"📷 Gửi ảnh bài làm\" bên dưới để mình xem giúp nhé.' "
    "Khi em gửi ảnh bài làm: chỉ ra bước đúng, bước sai và gợi ý sửa; nếu bài làm đã đúng hoàn toàn thì khen và xác nhận; chưa viết sẵn đáp án đúng nếu bài còn sai, trừ khi em xin xem lời giải.")


def chat_ai(history):
    _img_idx = [i for i, m in enumerate(history) if m.get("img")][-2:]          # chỉ gửi 2 ảnh gần nhất để đỡ tốn lượt
    contents = [types.Content(role="user" if m["role"] == "user" else "model",
                              parts=([types.Part.from_bytes(data=m["img"], mime_type="image/jpeg")] if i in _img_idx else []) + [types.Part.from_text(text=m["text"])])
                for i, m in enumerate(history)]
    models = [MODEL]
    fb = st.secrets.get("GEMINI_FALLBACK_MODEL", "gemini-3.5-flash-lite")
    if fb and fb != MODEL:
        models.append(fb)
    last = None
    for m in models:
        for i in range(2):
            try:
                resp = get_client().models.generate_content(
                    model=m, contents=contents, config=types.GenerateContentConfig(system_instruction=ASSIST_RULES + i18n.chat_note() + (SOCRATIC_NOTE if st.session_state.get('socratic', True) else '')))
                return (resp.text or "").strip() or "Mình chưa có câu trả lời, bạn hỏi lại giúp mình nhé."
            except errors.ServerError as e:
                last = e
                time.sleep(2 * (i + 1))
            except errors.ClientError as e:
                last = e
                if getattr(e, "code", None) == 429:
                    time.sleep(3 * (i + 1))
                else:
                    break
    raise last


def assistant_ui():
    chat = st.session_state.chat
    st.toggle("Chế độ gợi ý từng bước (không đưa đáp án ngay)", value=True, key="socratic")
    box = st.container()  # tin nhắn nằm trên, ô nhập nằm dưới
    voice_input("chat", chat=True)
    _pn = st.session_state.get("chat_img_n", 0)
    with st.expander("📷 Gửi ảnh bài làm viết tay để nhờ xem", expanded=bool(chat)):
        _how = st.radio("Cách gửi", ["🖼️ Tải ảnh lên", "📷 Chụp ảnh"], horizontal=True, key="chat_img_how", label_visibility="collapsed")
        if _how.startswith("🖼️"):
            _pf = st.file_uploader("Ảnh bài làm", type=["jpg", "jpeg", "png", "webp"], key=f"chat_img_up_{_pn}")
        else:
            _pf = st.camera_input("Chụp bài làm", key=f"chat_img_cam_{_pn}")
        _pnote = st.text_input("Ghi chú cho trợ lý (không bắt buộc)", key=f"chat_img_note_{_pn}", max_chars=300, placeholder="Ví dụ: Em làm đúng chưa ạ?")
        _psend = st.button("Gửi ảnh nhờ xem", key=f"chat_img_go_{_pn}", type="primary", disabled=_pf is None)
    q = st.session_state.pop("pending_chat", None) or st.chat_input("Hỏi bất cứ điều gì về hóa học…", key="chat_in")
    _pimg = None
    if _psend and _pf is not None and not q:
        try:
            _pimg = to_jpeg(_pf.getvalue(), 1600)
            q = _pnote.strip() or "Em gửi ảnh bài làm viết tay, nhờ thầy/cô xem giúp em."
            st.session_state.chat_img_n = _pn + 1
        except Exception:
            st.error("Không đọc được ảnh này, em thử ảnh khác (jpg/png) nhé.")
    if q:
        chat.append({"role": "user", "text": q, **({"img": _pimg} if _pimg else {})})
    with box:
        if not chat:
            st.markdown("Xin chào! Mình là trợ lý hóa học. Bạn cứ hỏi về công thức, phản ứng, danh pháp, đồng phân, cách làm bài tập... nhé.")
        for m in chat:
            with st.chat_message("user" if m["role"] == "user" else "assistant"):
                if m.get("img"):
                    st.image(m["img"], width=280)
                st.markdown(m["text"])
        if q:
            with st.chat_message("assistant"):
                got = False
                if over_quota():
                    ans = "Bạn đã dùng hết số lượt của phiên này. Hãy tải lại trang để tiếp tục."
                    st.markdown(errbanner(ans), unsafe_allow_html=True)
                else:
                    with st.spinner("Đang suy nghĩ…"):
                        try:
                            ans = chat_ai(chat)
                            st.session_state.n += 1
                            got = True
                        except Exception as e:
                            ans = "Có lỗi khi hỏi trợ lý, bạn thử lại sau nhé."
                            st.caption(f"Chi tiết kỹ thuật: {type(e).__name__}: {str(e)[:300]}")
                    st.markdown(ans)
            chat.append({"role": "assistant", "text": ans})
            if got:
                log_result(q, "Hỏi đáp", {"qa": [q, ans]})   # lưu cả câu trả lời để mở lại xem
            else:
                add_history(q, "Hỏi đáp")
        if chat and st.button("Xóa cuộc trò chuyện", key="chat_clear"):
            st.session_state.chat = []
            st.rerun()


# ---------------- Mô phỏng thí nghiệm (phim hoạt hình trong trình duyệt) ----------------
# Kịch bản thí nghiệm có sẵn: chạy ngay, không tốn lượt gọi AI. Mỗi kịch bản có phương trình đã kiểm tra cân bằng.
def _sp(he_so, cong_thuc, smiles):
    return {"he_so": he_so, "cong_thuc": cong_thuc, "smiles": smiles}


SIM_BUILTINS = {
    "zn_hcl": {
        "kw": [["kem", "hcl"], ["zn", "hcl"], ["kem", "axit clohidric"], ["zn", "axit clohidric"], ["kem", "axit"]],
        "ten": "Kẽm tác dụng với dung dịch axit clohiđric",
        "dung_cu": [{"id": "A", "loai": "binh_tam_giac", "nhan": "Bình tam giác"}],
        "thu_khi": {"tu": "A", "khi": "H2", "mau": "#e1ebef"},
        "buoc": [
            {"tieu_de": "Chuẩn bị", "thoi_gian": 6, "mo_ta": "Dùng ống nhỏ giọt cho khoảng 10 mL dung dịch HCl loãng vào bình tam giác. Lắp nút cao su có ống dẫn khí, đầu ống dẫn khí đặt dưới miệng ống thu khí úp ngược trong chậu nước.",
             "hanh_dong": [{"loai": "them_long", "dung_cu": "A", "chat": "dd HCl", "mau": "#ebf4f9", "muc": 0.4}]},
            {"tieu_de": "Cho kẽm vào", "thoi_gian": 7, "mo_ta": "Thả vài viên kẽm vào bình. Trên bề mặt viên kẽm xuất hiện nhiều bọt khí, viên kẽm nhỏ dần.",
             "hanh_dong": [{"loai": "them_ran", "dung_cu": "A", "chat": "Zn", "mau": "#b0bfbe", "kieu": "vien"}, {"loai": "sui_bot", "dung_cu": "A", "cuong_do": 0.75},
                           {"loai": "tan", "dung_cu": "A", "con_lai": 0.35, "thoi_gian": 8, "dong_thoi": True}]},
            {"tieu_de": "Thu khí hiđro", "thoi_gian": 7, "mo_ta": "Khí không màu, không mùi thoát ra theo ống dẫn khí và đẩy nước trong ống thu khí xuống. H2 ít tan trong nước nên thu được bằng cách đẩy nước.",
             "hanh_dong": [{"loai": "thu_khi", "luong": 0.8, "thoi_gian": 6}]},
            {"tieu_de": "Thử khí", "thoi_gian": 5, "mo_ta": "Đưa que đóm đang cháy lại gần miệng ống thu khí: khí cháy với ngọn lửa xanh nhạt và nghe tiếng nổ nhỏ “póp”, chứng tỏ khí là hiđro.",
             "hanh_dong": [{"loai": "que_dom", "ket_qua": "no_nho"}]},
        ],
        "hien_tuong": ["Có bọt khí không màu thoát ra trên bề mặt viên kẽm", "Viên kẽm tan dần", "Dung dịch trong suốt, không màu", "Khí thu được cháy có tiếng nổ nhỏ"],
        "phuong_trinh": "Zn + 2HCl -> ZnCl2 + H2↑",
        "chat_tham_gia": [_sp(1, "Zn", "[Zn]"), _sp(2, "HCl", "Cl")], "san_pham": [_sp(1, "ZnCl2", "Cl[Zn]Cl"), _sp(1, "H2", "[H][H]")],
        "giai_thich": "Kẽm đứng trước hiđro trong dãy hoạt động hóa học nên đẩy được hiđro ra khỏi dung dịch axit loãng.",
        "an_toan": ["Đeo kính bảo hộ và găng tay", "Không để lửa gần bình khi đang sinh nhiều khí H2", "Axit HCl ăn mòn, tránh để dính vào da"],
    },
    "cuso4_naoh": {
        "kw": [["cuso4", "naoh"], ["dong sunfat", "naoh"], ["cuso4", "natri hidroxit"], ["dong ii sunfat", "natri hidroxit"], ["dong (ii) sunfat", "naoh"]],
        "ten": "Dung dịch đồng(II) sunfat tác dụng với dung dịch natri hiđroxit",
        "dung_cu": [{"id": "A", "loai": "ong_nghiem", "nhan": "Ống nghiệm"}],
        "thu_khi": None,
        "buoc": [
            {"tieu_de": "Chuẩn bị", "thoi_gian": 5, "mo_ta": "Cho khoảng 2 mL dung dịch CuSO4 vào ống nghiệm. Dung dịch có màu xanh lam.",
             "hanh_dong": [{"loai": "them_long", "dung_cu": "A", "chat": "dd CuSO4", "mau": "#2f8fe0", "muc": 0.45}]},
            {"tieu_de": "Nhỏ dung dịch NaOH", "thoi_gian": 7, "mo_ta": "Nhỏ từ từ dung dịch NaOH vào ống nghiệm. Xuất hiện kết tủa màu xanh lam lơ lửng rồi lắng xuống đáy ống.",
             "hanh_dong": [{"loai": "them_long", "dung_cu": "A", "chat": "dd NaOH", "mau": "#f1f8fb", "muc": 0.2},
                           {"loai": "ket_tua", "dung_cu": "A", "chat": "Cu(OH)2", "mau": "#3a8de8", "luong": 0.85, "thoi_gian": 4},
                           {"loai": "doi_mau", "dung_cu": "A", "mau": "#cde5f0", "thoi_gian": 4, "dong_thoi": True}]},
            {"tieu_de": "Quan sát", "thoi_gian": 4, "mo_ta": "Kết tủa Cu(OH)2 màu xanh lam không tan, lắng ở đáy ống nghiệm; phần dung dịch phía trên nhạt màu đi.", "hanh_dong": []},
        ],
        "hien_tuong": ["Dung dịch CuSO4 màu xanh lam", "Khi nhỏ NaOH xuất hiện kết tủa màu xanh lam", "Kết tủa lắng xuống đáy ống nghiệm"],
        "phuong_trinh": "CuSO4 + 2NaOH -> Cu(OH)2↓ + Na2SO4",
        "chat_tham_gia": [_sp(1, "CuSO4", "[Cu+2].[O-]S(=O)(=O)[O-]"), _sp(2, "NaOH", "[Na+].[OH-]")],
        "san_pham": [_sp(1, "Cu(OH)2", "[Cu+2].[OH-].[OH-]"), _sp(1, "Na2SO4", "[Na+].[Na+].[O-]S(=O)(=O)[O-]")],
        "giai_thich": "Đây là phản ứng trao đổi: ion Cu2+ kết hợp với ion OH- tạo hiđroxit không tan Cu(OH)2.",
        "an_toan": ["Đeo kính bảo hộ và găng tay", "NaOH có tính ăn mòn, tránh dính vào da và mắt"],
    },
    "agno3_nacl": {
        "kw": [["agno3", "nacl"], ["bac nitrat", "natri clorua"], ["agno3", "muoi an"], ["agno3", "natri clorua"], ["bac nitrat", "nacl"]],
        "ten": "Dung dịch bạc nitrat tác dụng với dung dịch natri clorua",
        "dung_cu": [{"id": "A", "loai": "ong_nghiem", "nhan": "Ống nghiệm"}],
        "thu_khi": None,
        "buoc": [
            {"tieu_de": "Chuẩn bị", "thoi_gian": 5, "mo_ta": "Cho khoảng 2 mL dung dịch AgNO3 vào ống nghiệm. Dung dịch trong suốt, không màu.",
             "hanh_dong": [{"loai": "them_long", "dung_cu": "A", "chat": "dd AgNO3", "mau": "#f0f7fb", "muc": 0.45}]},
            {"tieu_de": "Nhỏ dung dịch NaCl", "thoi_gian": 7, "mo_ta": "Nhỏ dung dịch NaCl vào ống nghiệm. Xuất hiện ngay kết tủa màu trắng dạng sữa, vón cục, làm đục dung dịch.",
             "hanh_dong": [{"loai": "them_long", "dung_cu": "A", "chat": "dd NaCl", "mau": "#f1f8fb", "muc": 0.2},
                           {"loai": "ket_tua", "dung_cu": "A", "chat": "AgCl", "mau": "#fbfbf7", "luong": 0.9, "thoi_gian": 3.5},
                           {"loai": "doi_mau", "dung_cu": "A", "mau": "#e5edf1", "thoi_gian": 3, "dong_thoi": True}]},
            {"tieu_de": "Quan sát", "thoi_gian": 4, "mo_ta": "Kết tủa trắng AgCl không tan trong nước và trong axit, lắng dần xuống đáy ống nghiệm.", "hanh_dong": []},
        ],
        "hien_tuong": ["Xuất hiện kết tủa màu trắng", "Kết tủa vón cục, lắng xuống đáy ống nghiệm"],
        "phuong_trinh": "AgNO3 + NaCl -> AgCl↓ + NaNO3",
        "chat_tham_gia": [_sp(1, "AgNO3", "[Ag+].[O-][N+](=O)[O-]"), _sp(1, "NaCl", "[Na+].[Cl-]")],
        "san_pham": [_sp(1, "AgCl", "[Ag+].[Cl-]"), _sp(1, "NaNO3", "[Na+].[O-][N+](=O)[O-]")],
        "giai_thich": "Ion Ag+ kết hợp với ion Cl- tạo AgCl không tan. Phản ứng này dùng để nhận biết ion clorua.",
        "an_toan": ["Đeo kính bảo hộ và găng tay", "AgNO3 làm đen da khi dính vào, rửa ngay bằng nhiều nước"],
    },
    "kmno4": {
        "kw": [["kmno4", "nhiet"], ["kali pemanganat", "nhiet"], ["kmno4", "oxi"], ["kmno4", "o2"], ["thuoc tim", "nhiet"], ["dieu che oxi"], ["dieu che khi oxi"]],
        "ten": "Nhiệt phân kali pemanganat điều chế khí oxi",
        "dung_cu": [{"id": "A", "loai": "ong_nghiem", "nhan": "Ống nghiệm"}],
        "thu_khi": {"tu": "A", "khi": "O2", "mau": "#daecf4"},
        "buoc": [
            {"tieu_de": "Chuẩn bị", "thoi_gian": 6, "mo_ta": "Cho một ít tinh thể KMnO4 màu tím đen vào ống nghiệm, nhét một nhúm bông ở miệng ống rồi đậy bằng nút cao su có ống dẫn khí. Kẹp ống nghiệm trên giá, đặt ống thu khí đầy nước úp trong chậu nước.",
             "hanh_dong": [{"loai": "them_ran", "dung_cu": "A", "chat": "KMnO4", "mau": "#3b1a4a", "kieu": "bot"}]},
            {"tieu_de": "Đun nóng", "thoi_gian": 8, "mo_ta": "Đốt đèn cồn và đun nóng ống nghiệm. Chất rắn đổi màu, khí oxi thoát ra theo ống dẫn khí.",
             "hanh_dong": [{"loai": "dun_nong", "bat": True, "dung_cu": "A"}, {"loai": "doi_mau_ran", "dung_cu": "A", "mau": "#2b2623", "thoi_gian": 5}]},
            {"tieu_de": "Thu khí oxi", "thoi_gian": 7, "mo_ta": "Khí O2 ít tan trong nước nên thu được bằng cách đẩy nước. Khí đẩy nước trong ống thu khí xuống.",
             "hanh_dong": [{"loai": "thu_khi", "luong": 0.8, "thoi_gian": 6}]},
            {"tieu_de": "Thử khí", "thoi_gian": 5, "mo_ta": "Đưa que đóm còn tàn đỏ vào miệng ống thu khí: tàn đỏ bùng cháy thành ngọn lửa, chứng tỏ khí là oxi.",
             "hanh_dong": [{"loai": "que_dom", "ket_qua": "bung_chay"}]},
            {"tieu_de": "Kết thúc", "thoi_gian": 5, "mo_ta": "Tháo ống dẫn khí ra khỏi chậu nước trước, sau đó mới tắt đèn cồn để nước không bị hút ngược vào ống nghiệm nóng.",
             "hanh_dong": [{"loai": "dun_nong", "bat": False, "dung_cu": "A"}]},
        ],
        "hien_tuong": ["Chất rắn màu tím đen chuyển sang màu sẫm hơn khi đun nóng", "Có khí không màu thoát ra, thu được khí trong ống thu khí", "Que đóm còn tàn đỏ bùng cháy trong khí thu được"],
        "phuong_trinh": "2KMnO4 -> K2MnO4 + MnO2 + O2↑",
        "chat_tham_gia": [_sp(2, "KMnO4", "[K+].[O-][Mn](=O)(=O)=O")], "san_pham": [_sp(1, "K2MnO4", "[K+].[K+].[O-][Mn](=O)(=O)[O-]"), _sp(1, "MnO2", "O=[Mn]=O"), _sp(1, "O2", "O=O")],
        "giai_thich": "KMnO4 bị nhiệt phân, giải phóng khí oxi. Nhúm bông ở miệng ống giữ bụi chất rắn không bị cuốn vào ống dẫn khí.",
        "an_toan": ["Đeo kính bảo hộ", "Tháo ống dẫn khí khỏi chậu nước trước khi tắt đèn cồn", "Ống nghiệm nóng không chạm tay, để nguội rồi mới rửa"],
    },
    "fe_cuso4": {
        "kw": [["fe", "cuso4"], ["sat", "cuso4"], ["dinh sat", "dong sunfat"], ["sat", "dong sunfat"], ["fe", "dong sunfat"], ["sat", "dong ii sunfat"]],
        "ten": "Sắt tác dụng với dung dịch đồng(II) sunfat",
        "dung_cu": [{"id": "A", "loai": "coc", "nhan": "Cốc thủy tinh"}],
        "thu_khi": None,
        "buoc": [
            {"tieu_de": "Chuẩn bị", "thoi_gian": 5, "mo_ta": "Cho khoảng 50 mL dung dịch CuSO4 màu xanh lam vào cốc thủy tinh.",
             "hanh_dong": [{"loai": "them_long", "dung_cu": "A", "chat": "dd CuSO4", "mau": "#2f8fe0", "muc": 0.55}]},
            {"tieu_de": "Nhúng đinh sắt", "thoi_gian": 8, "mo_ta": "Nhúng một chiếc đinh sắt đã làm sạch vào dung dịch. Sau một lúc, đinh sắt được phủ một lớp kim loại màu đỏ (đồng), màu xanh của dung dịch nhạt dần.",
             "hanh_dong": [{"loai": "them_ran", "dung_cu": "A", "chat": "Fe (đinh sắt)", "mau": "#a5b0af", "kieu": "dinh"},
                           {"loai": "doi_mau_ran", "dung_cu": "A", "mau": "#c0642a", "thoi_gian": 6},
                           {"loai": "doi_mau", "dung_cu": "A", "mau": "#bfe6cf", "thoi_gian": 7, "dong_thoi": True}]},
            {"tieu_de": "Quan sát", "thoi_gian": 4, "mo_ta": "Dung dịch chuyển từ xanh lam sang xanh lục nhạt (FeSO4). Trên đinh sắt có lớp đồng màu đỏ bám vào.", "hanh_dong": []},
        ],
        "hien_tuong": ["Có lớp kim loại màu đỏ bám trên đinh sắt", "Dung dịch từ màu xanh lam chuyển sang xanh lục nhạt"],
        "phuong_trinh": "Fe + CuSO4 -> FeSO4 + Cu↓",
        "chat_tham_gia": [_sp(1, "Fe", "[Fe]"), _sp(1, "CuSO4", "[Cu+2].[O-]S(=O)(=O)[O-]")], "san_pham": [_sp(1, "FeSO4", "[Fe+2].[O-]S(=O)(=O)[O-]"), _sp(1, "Cu", "[Cu]")],
        "giai_thich": "Sắt hoạt động hóa học mạnh hơn đồng nên đẩy đồng ra khỏi dung dịch muối của nó.",
        "an_toan": ["Đeo găng tay và kính bảo hộ", "Muối đồng độc, không để dính vào miệng và mắt"],
    },
    "naoh_hcl": {
        "kw": [["naoh", "hcl"], ["phenolphtalein"], ["trung hoa"], ["natri hidroxit", "axit clohidric"]],
        "ten": "Phản ứng trung hòa NaOH bằng HCl với chất chỉ thị phenolphtalein",
        "dung_cu": [{"id": "A", "loai": "coc", "nhan": "Cốc thủy tinh"}],
        "thu_khi": None,
        "buoc": [
            {"tieu_de": "Chuẩn bị", "thoi_gian": 5, "mo_ta": "Cho khoảng 30 mL dung dịch NaOH loãng vào cốc, nhỏ vài giọt phenolphtalein. Dung dịch chuyển sang màu hồng.",
             "hanh_dong": [{"loai": "them_long", "dung_cu": "A", "chat": "dd NaOH", "mau": "#f3f9fc", "muc": 0.45}, {"loai": "doi_mau", "dung_cu": "A", "mau": "#f185c3", "thoi_gian": 2.5}]},
            {"tieu_de": "Nhỏ từ từ dung dịch HCl", "thoi_gian": 8, "mo_ta": "Nhỏ từng giọt dung dịch HCl vào cốc và khuấy đều. Màu hồng nhạt dần rồi mất hẳn khi axit vừa đủ trung hòa hết NaOH.",
             "hanh_dong": [{"loai": "them_long", "dung_cu": "A", "chat": "dd HCl", "mau": "#f3f9fc", "muc": 0.2, "thoi_gian": 4},
                           {"loai": "doi_mau", "dung_cu": "A", "mau": "#f1f8fb", "thoi_gian": 5, "dong_thoi": True}]},
            {"tieu_de": "Quan sát", "thoi_gian": 4, "mo_ta": "Dung dịch trở về không màu: bazơ đã bị trung hòa hết, tạo muối NaCl và nước.", "hanh_dong": []},
        ],
        "hien_tuong": ["Dung dịch NaOH có phenolphtalein màu hồng", "Nhỏ HCl vào, màu hồng nhạt dần rồi mất hẳn"],
        "phuong_trinh": "NaOH + HCl -> NaCl + H2O",
        "chat_tham_gia": [_sp(1, "NaOH", "[Na+].[OH-]"), _sp(1, "HCl", "Cl")], "san_pham": [_sp(1, "NaCl", "[Na+].[Cl-]"), _sp(1, "H2O", "O")],
        "giai_thich": "Phenolphtalein có màu hồng trong môi trường bazơ và không màu trong môi trường axit hoặc trung tính, nên đổi màu báo hiệu điểm trung hòa.",
        "an_toan": ["Đeo kính bảo hộ và găng tay", "NaOH và HCl đều ăn mòn, nhỏ từ từ và tránh bắn"],
    },
    "chiet_brom": {
        "kw": [["hexan", "nuoc brom"], ["benzen", "nuoc brom"], ["hexan", "br2"], ["chiet brom"], ["hexan", "brom"]],
        "ten": "Chiết brom từ nước brom bằng hexan",
        "dung_cu": [{"id": "A", "loai": "ong_nghiem", "nhan": "Ống nghiệm"}],
        "thu_khi": None,
        "buoc": [
            {"tieu_de": "Cho nước brom", "thoi_gian": 5, "mo_ta": "Cho khoảng 2 mL nước brom màu vàng cam vào ống nghiệm.",
             "hanh_dong": [{"loai": "them_long", "dung_cu": "A", "chat": "Nước brom", "mau": "#e89b35", "muc": 0.38}]},
            {"tieu_de": "Thêm hexan", "thoi_gian": 6, "mo_ta": "Rót thêm khoảng 1 mL hexan. Hexan không tan trong nước và nhẹ hơn nước nên tạo thành lớp chất lỏng ở trên.",
             "hanh_dong": [{"loai": "them_long", "dung_cu": "A", "chat": "Hexan", "mau": "#f1f8fb", "muc": 0.25, "lop": "tren"}]},
            {"tieu_de": "Lắc rồi để yên", "thoi_gian": 10, "mo_ta": "Đậy ống nghiệm, lắc kĩ rồi để yên. Brom chuyển sang lớp hexan làm lớp trên có màu cam, lớp nước ở dưới nhạt màu gần hết.",
             "hanh_dong": [{"loai": "tach_lop", "dung_cu": "A", "lac": True, "thoi_gian": 8, "lop": [{"chat": "Hexan + Br2", "mau": "#d9661f", "ti_le": 25}, {"chat": "Nước (nhạt màu)", "mau": "#f7ecc8", "ti_le": 38}]}]},
        ],
        "hien_tuong": ["Hexan tạo lớp riêng nổi trên nước brom", "Sau khi lắc, lớp trên có màu cam", "Lớp nước ở dưới nhạt màu gần hết"],
        "phuong_trinh": "",
        "chat_tham_gia": [], "san_pham": [],
        "giai_thich": "Không có phản ứng hóa học ở điều kiện thường và không chiếu sáng. Brom tan trong hexan tốt hơn trong nước nên được chiết sang lớp hexan.",
        "an_toan": ["Làm trong tủ hút, đeo kính và găng tay", "Brom độc và ăn mòn; hexan dễ cháy, không để gần lửa"],
    },
    "ba_lop": {
        "kw": [["ba lop"], ["3 lop"], ["nhieu lop"]],
        "ten": "Ba lớp chất lỏng không tan vào nhau",
        "dung_cu": [{"id": "A", "loai": "ong_nghiem", "nhan": "Ống nghiệm"}],
        "thu_khi": None,
        "buoc": [
            {"tieu_de": "Lớp dưới cùng", "thoi_gian": 6, "mo_ta": "Cho vào ống nghiệm khoảng 2 mL dung dịch iot trong điclometan. Chất lỏng có màu tím.",
             "hanh_dong": [{"loai": "them_long", "dung_cu": "A", "chat": "I2 trong CH2Cl2", "mau": "#9b4fb0", "muc": 0.24}]},
            {"tieu_de": "Lớp giữa", "thoi_gian": 7, "mo_ta": "Nghiêng ống, rót nhẹ dung dịch CuSO4 theo thành ống. Dung dịch nước nhẹ hơn điclometan nên nằm ở trên, có màu xanh lam.",
             "hanh_dong": [{"loai": "them_long", "dung_cu": "A", "chat": "dd CuSO4", "mau": "#2f8fe0", "muc": 0.24, "lop": "tren"}]},
            {"tieu_de": "Lớp trên cùng", "thoi_gian": 7, "mo_ta": "Rót tiếp hexan thật nhẹ, không lắc. Hexan nhẹ hơn nước nên nổi trên cùng, ống nghiệm có ba lớp rõ rệt.",
             "hanh_dong": [{"loai": "them_long", "dung_cu": "A", "chat": "Hexan", "mau": "#f1f8fb", "muc": 0.24, "lop": "tren"}]},
            {"tieu_de": "Quan sát", "thoi_gian": 5, "mo_ta": "Từ trên xuống: hexan không màu, dung dịch CuSO4 xanh lam, dung dịch iot trong điclometan màu tím.", "hanh_dong": []},
        ],
        "hien_tuong": ["Xuất hiện ba lớp chất lỏng có ranh giới rõ", "Trên cùng: hexan không màu", "Ở giữa: dung dịch CuSO4 xanh lam", "Dưới cùng: iot trong điclometan màu tím"],
        "phuong_trinh": "",
        "chat_tham_gia": [], "san_pham": [],
        "giai_thich": "Các lớp liền kề không tan vào nhau và được xếp theo khối lượng riêng: hexan (khoảng 0,66) < dung dịch nước (trên 1,0) < điclometan (1,33 g/mL).",
        "an_toan": ["Giáo viên biểu diễn trong tủ hút", "Điclometan độc, hexan dễ cháy; không đổ dung môi xuống bồn rửa"],
    },
    "nitro_benzen": {
        "kw": [["nitrobenzen"], ["nitro hoa benzen"], ["benzen", "hno3"]],
        "ten": "Nitro hóa benzen, tách lớp nitrobenzen",
        "dung_cu": [{"id": "A", "loai": "ong_nghiem", "nhan": "Ống nghiệm"}, {"id": "B", "loai": "coc", "nhan": "Cốc nước lạnh"}],
        "thu_khi": None,
        "buoc": [
            {"tieu_de": "Trộn axit", "thoi_gian": 6, "mo_ta": "Cho HNO3 đặc vào ống nghiệm, thêm từ từ H2SO4 đặc và làm lạnh. Hai axit tan vào nhau thành hỗn hợp đồng nhất.",
             "hanh_dong": [{"loai": "them_long", "dung_cu": "A", "chat": "HNO3 đặc + H2SO4 đặc", "mau": "#f1f8fb", "muc": 0.35}]},
            {"tieu_de": "Thêm benzen", "thoi_gian": 6, "mo_ta": "Nhỏ từ từ benzen vào. Benzen không tan trong hỗn hợp axit, nhẹ hơn nên nổi thành lớp trên.",
             "hanh_dong": [{"loai": "them_long", "dung_cu": "A", "chat": "Benzen", "mau": "#f1f8fb", "muc": 0.2, "lop": "tren"}]},
            {"tieu_de": "Lắc, ngâm nước ấm", "thoi_gian": 10, "mo_ta": "Lắc đều và ngâm ống trong nước ấm khoảng 60°C. Để yên, nitrobenzen màu vàng nhạt tạo thành nổi trên lớp axit đặc.",
             "hanh_dong": [{"loai": "tach_lop", "dung_cu": "A", "lac": True, "thoi_gian": 8, "lop": [{"chat": "Nitrobenzen", "mau": "#eed25a", "ti_le": 22}, {"chat": "Hỗn hợp axit", "mau": "#f1f8fb", "ti_le": 33}]}]},
            {"tieu_de": "Rót vào nước lạnh", "thoi_gian": 10, "mo_ta": "Cho nước lạnh vào cốc rồi dùng ống hút lấy lớp nitrobenzen nhỏ vào. Nitrobenzen nặng hơn nước nên chìm xuống đáy thành lớp dầu màu vàng.",
             "hanh_dong": [{"loai": "them_long", "dung_cu": "B", "chat": "Nước + axit", "mau": "#f1f8fb", "muc": 0.55},
                           {"loai": "them_long", "dung_cu": "B", "chat": "Nitrobenzen", "mau": "#eed25a", "muc": 0.16, "lop": "duoi"}]},
        ],
        "hien_tuong": ["Benzen nổi thành lớp trên hỗn hợp axit", "Tạo chất lỏng màu vàng nhạt, mùi hạnh nhân", "Trong nước, nitrobenzen chìm xuống đáy thành lớp dầu màu vàng"],
        "phuong_trinh": "C6H6 + HNO3 -> C6H5NO2 + H2O",
        "chat_tham_gia": [_sp(1, "C6H6", "c1ccccc1"), _sp(1, "HNO3", "O[N+](=O)[O-]")], "san_pham": [_sp(1, "C6H5NO2", "O=[N+]([O-])c1ccccc1"), _sp(1, "H2O", "O")],
        "giai_thich": "H2SO4 đặc làm xúc tác cho phản ứng thế nitro vào vòng benzen. Nitrobenzen (khoảng 1,2 g/mL) nặng hơn nước nhưng nhẹ hơn hỗn hợp axit đặc.",
        "an_toan": ["Chỉ giáo viên biểu diễn trong tủ hút", "Benzen gây ung thư, nitrobenzen độc", "Axit đặc ăn mòn mạnh; không để nhiệt độ vượt 60°C"],
    },
    "anilin": {
        "kw": [["anilin", "hcl", "naoh"], ["anilin", "hcl"], ["anilin", "nuoc"], ["anilin", "axit clohidric"]],
        "ten": "Anilin với nước, axit clohiđric rồi natri hiđroxit",
        "dung_cu": [{"id": "A", "loai": "ong_nghiem", "nhan": "Ống nghiệm"}],
        "thu_khi": None,
        "buoc": [
            {"tieu_de": "Cho nước", "thoi_gian": 5, "mo_ta": "Cho khoảng 2 mL nước cất vào ống nghiệm.",
             "hanh_dong": [{"loai": "them_long", "dung_cu": "A", "chat": "H2O", "mau": "#f1f8fb", "muc": 0.34}]},
            {"tieu_de": "Thêm anilin", "thoi_gian": 10, "mo_ta": "Nhỏ anilin vào rồi lắc. Anilin rất ít tan, tạo nhũ tương đục; để yên thì lắng thành lớp dầu ở đáy.",
             "hanh_dong": [{"loai": "them_long", "dung_cu": "A", "chat": "Anilin", "mau": "#d9b566", "muc": 0.14, "lop": "duoi"},
                           {"loai": "tach_lop", "dung_cu": "A", "lac": True, "thoi_gian": 6, "lop": [{"chat": "Nước", "mau": "#f1f8fb", "ti_le": 34}, {"chat": "Anilin", "mau": "#d9b566", "ti_le": 14}]}]},
            {"tieu_de": "Nhỏ dung dịch HCl", "thoi_gian": 9, "mo_ta": "Nhỏ dung dịch HCl và lắc. Lớp anilin tan dần, thu được dung dịch đồng nhất vì tạo muối phenylamoni clorua tan tốt.",
             "hanh_dong": [{"loai": "them_long", "dung_cu": "A", "chat": "dd HCl", "mau": "#f1f8fb", "muc": 0.12},
                           {"loai": "tron_lop", "dung_cu": "A", "mau": "#f3ead2", "thoi_gian": 4}]},
            {"tieu_de": "Nhỏ dung dịch NaOH", "thoi_gian": 11, "mo_ta": "Nhỏ tiếp dung dịch NaOH đến dư. Anilin được giải phóng, dung dịch vẩn đục rồi tách lớp trở lại khi để yên.",
             "hanh_dong": [{"loai": "them_long", "dung_cu": "A", "chat": "dd NaOH", "mau": "#f1f8fb", "muc": 0.14},
                           {"loai": "tach_lop", "dung_cu": "A", "thoi_gian": 7, "lop": [{"chat": "dd NaCl, NaOH", "mau": "#f1f8fb", "ti_le": 60}, {"chat": "Anilin", "mau": "#d9b566", "ti_le": 14}]}]},
        ],
        "hien_tuong": ["Anilin ít tan, tạo nhũ tương đục rồi lắng xuống đáy", "Thêm HCl: tan thành dung dịch đồng nhất", "Thêm NaOH: anilin tách ra, lại phân lớp"],
        "phuong_trinh": "C6H5NH2 + HCl -> C6H5NH3Cl",
        "chat_tham_gia": [_sp(1, "C6H5NH2", "Nc1ccccc1"), _sp(1, "HCl", "Cl")], "san_pham": [_sp(1, "C6H5NH3Cl", "[NH3+]c1ccccc1.[Cl-]")],
        "giai_thich": "Anilin có tính bazơ yếu nên tan trong axit nhờ tạo muối. Bazơ mạnh đẩy anilin ra khỏi muối: C6H5NH3Cl + NaOH -> C6H5NH2 + NaCl + H2O.",
        "an_toan": ["Anilin độc, thấm qua da: đeo găng tay và kính", "Làm trong tủ hút hoặc nơi thoáng khí"],
    },
    "phenol": {
        "kw": [["phenol", "naoh", "co2"], ["phenolat", "co2"], ["phenol", "naoh"]],
        "ten": "Phenol với dung dịch NaOH rồi sục khí CO2",
        "dung_cu": [{"id": "A", "loai": "ong_nghiem", "nhan": "Ống nghiệm"}],
        "thu_khi": None,
        "buoc": [
            {"tieu_de": "Phenol trong nước", "thoi_gian": 10, "mo_ta": "Cho phenol và nước vào ống nghiệm rồi lắc. Ở nhiệt độ thường phenol ít tan: hỗn hợp đục, để yên thì phần chứa nhiều phenol lắng xuống dưới.",
             "hanh_dong": [{"loai": "them_long", "dung_cu": "A", "chat": "H2O", "mau": "#f1f8fb", "muc": 0.34},
                           {"loai": "them_long", "dung_cu": "A", "chat": "Phenol", "mau": "#efd9d2", "muc": 0.14, "lop": "duoi"},
                           {"loai": "tach_lop", "dung_cu": "A", "lac": True, "thoi_gian": 5, "lop": [{"chat": "Nước", "mau": "#f1f8fb", "ti_le": 34}, {"chat": "Phenol", "mau": "#efd9d2", "ti_le": 14}]}]},
            {"tieu_de": "Thêm dung dịch NaOH", "thoi_gian": 8, "mo_ta": "Nhỏ dung dịch NaOH và lắc. Phenol tan hết vì tạo natri phenolat, dung dịch trở nên trong suốt.",
             "hanh_dong": [{"loai": "them_long", "dung_cu": "A", "chat": "dd NaOH", "mau": "#f1f8fb", "muc": 0.14},
                           {"loai": "tron_lop", "dung_cu": "A", "mau": "#f1f8fb", "thoi_gian": 4}]},
            {"tieu_de": "Sục khí CO2", "thoi_gian": 12, "mo_ta": "Sục khí CO2 vào dung dịch. Phenol được tách ra làm dung dịch vẩn đục, để yên sẽ phân thành hai lớp.",
             "hanh_dong": [{"loai": "sui_bot", "dung_cu": "A", "cuong_do": 0.7},
                           {"loai": "tach_lop", "dung_cu": "A", "thoi_gian": 8, "lop": [{"chat": "dd NaHCO3", "mau": "#f1f8fb", "ti_le": 48}, {"chat": "Phenol", "mau": "#efd9d2", "ti_le": 14}]},
                           {"loai": "sui_bot", "dung_cu": "A", "cuong_do": 0}]},
        ],
        "hien_tuong": ["Phenol ít tan trong nước lạnh, hỗn hợp đục rồi phân lớp", "Thêm NaOH: dung dịch trong suốt", "Sục CO2: vẩn đục, phenol tách ra ở dưới"],
        "phuong_trinh": "C6H5ONa + CO2 + H2O -> C6H5OH + NaHCO3",
        "chat_tham_gia": [_sp(1, "C6H5ONa", "[Na+].[O-]c1ccccc1"), _sp(1, "CO2", "O=C=O"), _sp(1, "H2O", "O")], "san_pham": [_sp(1, "C6H5OH", "Oc1ccccc1"), _sp(1, "NaHCO3", "[Na+].OC([O-])=O")],
        "giai_thich": "Phenol có tính axit yếu nên tan trong NaOH. Axit cacbonic mạnh hơn phenol nên đẩy phenol ra khỏi muối phenolat.",
        "an_toan": ["Phenol gây bỏng da: đeo găng tay và kính", "Không ngửi trực tiếp, làm nơi thoáng khí"],
    },
    "thuy_phan_este": {
        "kw": [["thuy phan", "etyl axetat"], ["thuy phan", "este"], ["thuy phan", "ch3cooc2h5"], ["xa phong hoa", "etyl axetat"]],
        "ten": "Thủy phân etyl axetat trong môi trường axit và kiềm",
        "dung_cu": [{"id": "A", "loai": "ong_nghiem", "nhan": "Ống 1: axit"}, {"id": "B", "loai": "ong_nghiem", "nhan": "Ống 2: kiềm"}],
        "thu_khi": None,
        "buoc": [
            {"tieu_de": "Cho dung dịch vào hai ống", "thoi_gian": 8, "mo_ta": "Ống 1 cho dung dịch H2SO4 loãng, ống 2 cho dung dịch NaOH, thể tích bằng nhau.",
             "hanh_dong": [{"loai": "them_long", "dung_cu": "A", "chat": "dd H2SO4", "mau": "#f1f8fb", "muc": 0.36},
                           {"loai": "them_long", "dung_cu": "B", "chat": "dd NaOH", "mau": "#f1f8fb", "muc": 0.36}]},
            {"tieu_de": "Thêm etyl axetat", "thoi_gian": 8, "mo_ta": "Cho vào mỗi ống lượng etyl axetat như nhau. Cả hai ống đều tách hai lớp, este nhẹ hơn nên ở trên.",
             "hanh_dong": [{"loai": "them_long", "dung_cu": "A", "chat": "Este", "mau": "#f6efc9", "muc": 0.22, "lop": "tren"},
                           {"loai": "them_long", "dung_cu": "B", "chat": "Este", "mau": "#f6efc9", "muc": 0.22, "lop": "tren"}]},
            {"tieu_de": "Lắc, đun cách thủy", "thoi_gian": 14, "mo_ta": "Lắc đều, ngâm cả hai ống trong nước nóng 60–70°C vài phút. Ống 1 vẫn còn lớp este mỏng hơn; ống 2 trở thành dung dịch đồng nhất.",
             "hanh_dong": [{"loai": "tach_lop", "dung_cu": "A", "lac": True, "thoi_gian": 9, "lop": [{"chat": "Este còn dư", "mau": "#f6efc9", "ti_le": 10}, {"chat": "Axit + ancol", "mau": "#f1f8fb", "ti_le": 48}]},
                           {"loai": "tron_lop", "dung_cu": "B", "mau": "#f1f8fb", "thoi_gian": 9, "dong_thoi": True}]},
        ],
        "hien_tuong": ["Ban đầu cả hai ống tách hai lớp, este ở trên", "Ống axit: lớp este mỏng đi nhưng vẫn còn", "Ống kiềm: hết phân lớp, dung dịch đồng nhất"],
        "phuong_trinh": "CH3COOC2H5 + NaOH -> CH3COONa + C2H5OH",
        "chat_tham_gia": [_sp(1, "CH3COOC2H5", "CCOC(C)=O"), _sp(1, "NaOH", "[Na+].[OH-]")], "san_pham": [_sp(1, "CH3COONa", "[Na+].CC([O-])=O"), _sp(1, "C2H5OH", "CCO")],
        "giai_thich": "Trong axit, phản ứng thủy phân thuận nghịch nên este không hết. Trong kiềm, phản ứng xà phòng hóa một chiều, sản phẩm đều tan trong nước.",
        "an_toan": ["Đeo kính bảo hộ và găng tay", "Este dễ cháy: đun cách thủy, không đun trực tiếp trên lửa"],
    },
    "este_hoa": {
        "kw": [["etyl axetat"], ["etyl acetat"], ["este hoa"], ["ch3cooh", "c2h5oh"], ["axit axetic", "ancol etylic"], ["axit axetic", " etanol"], ["axit axetic", "etylic"]],
        "ten": "Điều chế etyl axetat trong phòng thí nghiệm",
        "dung_cu": [{"id": "A", "loai": "binh_cau", "nhan": "Bình cầu"}],
        "thu_khi": None,
        "chung_cat": {"tu": "A", "nhiet": 77, "san_pham": "CH3COOC2H5"},
        "buoc": [
            {"tieu_de": "Cho axit và ancol vào bình", "thoi_gian": 6, "mo_ta": "Cho vào bình cầu khoảng 10 mL axit axetic nguyên chất, rồi thêm khoảng 10 mL ancol etylic. Cả hai đều là chất lỏng không màu.",
             "hanh_dong": [{"loai": "them_long", "dung_cu": "A", "chat": "CH3COOH", "mau": "#f1f8fb", "muc": 0.2},
                           {"loai": "them_long", "dung_cu": "A", "chat": "C2H5OH", "mau": "#f1f8fb", "muc": 0.2}]},
            {"tieu_de": "Thêm axit sunfuric đặc", "thoi_gian": 6, "mo_ta": "Nhỏ từ từ vài giọt axit sunfuric đặc vào hỗn hợp rồi lắc đều. Axit sunfuric đặc làm xúc tác và hút nước, giúp phản ứng tạo este xảy ra thuận lợi hơn.",
             "hanh_dong": [{"loai": "them_long", "dung_cu": "A", "chat": "H2SO4 đặc", "mau": "#f1f8fb", "muc": 0.05, "thoi_gian": 3}]},
            {"tieu_de": "Lắp bộ chưng cất", "thoi_gian": 6, "mo_ta": "Đậy bình bằng nút cao su có cắm nhiệt kế, nối với ống sinh hàn và đặt bình hứng ở đầu ống. Cho nước lạnh chảy vào ống sinh hàn từ dưới lên: nước vào ở phía dưới, nước ra ở phía trên.",
             "hanh_dong": [{"loai": "lap_chung_cat", "dung_cu": "A", "thoi_gian": 3}]},
            {"tieu_de": "Đun nóng hỗn hợp", "thoi_gian": 7, "mo_ta": "Đốt đèn cồn rồi đun nóng bình cầu. Hỗn hợp sôi, hơi bay lên theo ống dẫn vào ống sinh hàn, nhiệt độ trên nhiệt kế tăng dần.",
             "hanh_dong": [{"loai": "dun_nong", "bat": True, "dung_cu": "A"}, {"loai": "sui_bot", "dung_cu": "A", "cuong_do": 0.45, "dong_thoi": True}]},
            {"tieu_de": "Ngưng tụ, thu etyl axetat", "thoi_gian": 9, "mo_ta": "Khi nhiệt kế chỉ khoảng 77°C, đúng nhiệt độ sôi của etyl axetat, hơi sản phẩm ngưng tụ trong ống sinh hàn rồi nhỏ giọt vào bình hứng. Chất lỏng thu được có mùi thơm ngọt đặc trưng.",
             "hanh_dong": [{"loai": "chung_cat", "dung_cu": "A", "luong": 0.8, "thoi_gian": 7, "nhiet": 77}]},
            {"tieu_de": "Kết thúc", "thoi_gian": 5, "mo_ta": "Tắt đèn cồn, để bộ dụng cụ nguội rồi mới tháo ra.",
             "hanh_dong": [{"loai": "dun_nong", "bat": False, "dung_cu": "A"}, {"loai": "sui_bot", "dung_cu": "A", "cuong_do": 0, "dong_thoi": True}]},
            {"tieu_de": "Tách lớp este", "thoi_gian": 9, "mo_ta": "Thêm dung dịch NaCl bão hòa vào bình hứng rồi để yên. Chất lỏng tách thành hai lớp: etyl axetat nhẹ hơn, ít tan nên nổi lên trên.",
             "hanh_dong": [{"loai": "them_long", "dung_cu": "hung", "chat": "dd NaCl bão hòa", "mau": "#f1f8fb", "muc": 0.25, "thoi_gian": 2.5},
                           {"loai": "tach_lop", "dung_cu": "hung", "thoi_gian": 5, "lop": [{"chat": "Este (lớp trên)", "mau": "#f6efc9", "ti_le": 2}, {"chat": "dd NaCl (lớp dưới)", "mau": "#bfe0f5", "ti_le": 3}]}]},
        ],
        "hien_tuong": ["Hỗn hợp sôi, hơi bay lên theo ống dẫn vào ống sinh hàn", "Nhiệt kế chỉ khoảng 77°C", "Chất lỏng ngưng tụ, nhỏ giọt vào bình hứng", "Thêm NaCl bão hòa: tách hai lớp, este không màu mùi thơm ở trên"],
        "phuong_trinh": "CH3COOH + C2H5OH ⇌ CH3COOC2H5 + H2O (H2SO4 đặc, t°)",
        "ct": {"trai": ["CH3-C(=O)-OH", "H-O-C2H5"], "phai": ["CH3-C(=O)-O-C2H5", "H2O"], "mui_ten": "thuan_nghich", "tren": "t°", "duoi": "H2SO4 đặc", "ghi_chu": "Mùi thơm ngọt đặc trưng"},
        "chat_tham_gia": [_sp(1, "CH3COOH", "CC(=O)O"), _sp(1, "C2H5OH", "CCO")], "san_pham": [_sp(1, "CH3COOC2H5", "CCOC(C)=O"), _sp(1, "H2O", "O")],
        "giai_thich": "Đây là phản ứng este hóa giữa axit cacboxylic và ancol, là phản ứng thuận nghịch. Axit sunfuric đặc xúc tác và hút nước, còn việc đun nóng và chưng cất este ra khỏi hỗn hợp làm cân bằng chuyển dịch về phía tạo este.",
        "an_toan": ["Đeo kính bảo hộ và găng tay", "Axit sunfuric đặc ăn mòn mạnh, nhỏ từ từ và tránh dính vào da, mắt", "Ancol etylic và etyl axetat dễ cháy, để xa ngọn lửa khi rót", "Kiểm tra nước đã chảy trong ống sinh hàn trước khi đun"],
    },
}


def _fold_sim(s):
    s = unicodedata.normalize("NFD", (s or "").lower().replace("đ", "d"))
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


_SIM_FILLER = set("dieu che thi nghiem mo phong cho dung dich dd tac voi va phan ung hien tuong xem phim cua nho vao trong thu khi chat muoi axit bazo baz loang dac long ran bang the nao hay hoa tan thuc hien lam".split())


def sim_match_builtin(text):
    """Tìm kịch bản có sẵn khớp với câu người dùng gõ. Khớp khi chứa đủ các từ khóa của một nhóm
    VÀ không còn chất hay từ lạ nào khác (ví dụ "Gly-Ala-Gly + CuSO4 + NaOH" không được lấy kịch bản "CuSO4 + NaOH")."""
    f = _fold_sim(text)
    for key, sc in SIM_BUILTINS.items():
        for grp in sc["kw"]:
            if all(tok in f for tok in grp):
                rest = f
                for g2 in sc["kw"]:
                    for tok in g2:
                        rest = rest.replace(tok, " ")
                words = [w for w in re.split(r"[^a-z0-9]+", rest) if w and w not in _SIM_FILLER and not (len(w) <= 2 and not any(c.isdigit() for c in w))]
                if not words:
                    return key
    return None


SIM_TEMPLATE = r'''<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Mô phỏng thí nghiệm</title>
<style>
*{box-sizing:border-box}body{margin:0;font-family:Arial,"DejaVu Sans",sans-serif;background:#fff;color:#1a2b6b}
#wrap{max-width:960px;margin:0 auto}
#cv{width:100%;height:auto;display:block;border-radius:14px;background:#fff;border:1px solid #d6e0f5;box-shadow:0 8px 26px rgba(26,43,107,.10)}
#bar{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-top:8px}
button,select{font:inherit;border:1px solid #cae3f0;background:#fff;color:#163240;border-radius:10px;padding:7px 12px;cursor:pointer;font-weight:600}
button.pri{background:linear-gradient(135deg,#2a6fe0,#0f9db3);color:#fff;border:0}
button:hover{filter:brightness(.97)}button.off{background:#e7f2f8;color:#8bb7b9}
#sl{flex:1 1 200px;accent-color:#0ea1a9}
#tm{font-size:13px;color:#749e9f;min-width:84px;text-align:right}
#st{font-size:12.5px;color:#749e9f;margin-top:6px;min-height:16px}
</style></head><body><div id="wrap">
<canvas id="cv" width="960" height="688"></canvas>
<div id="bar">
<button id="bR" title="Về đầu">⏮</button><button id="bP" title="Bước trước">⏪</button>
<button id="bPlay" class="pri" style="min-width:92px">▶ Phát</button>
<button id="bN" title="Bước sau">⏩</button>
<input id="sl" type="range" min="0" max="1000" value="0">
<span id="tm">0:00</span>
<span style="display:flex;align-items:center;gap:6px;font-size:13px;color:#749e9f" title="Tốc độ phát tùy ý">⏱ <input id="sp" type="range" min="0.25" max="3" step="0.05" value="1" style="width:110px;accent-color:#0ea1a9"><b id="spl" style="min-width:42px">1,00×</b></span><button id="bVoice" title="Bật hoặc tắt giọng đọc lời dẫn">🗣️ Giọng đọc: Bật</button><button id="bSfx" title="Bật hoặc tắt hiệu ứng âm thanh">🔊 Âm thanh: Bật</button><button id="bTeach" title="Hiện hoặc ẩn cô giáo làm thí nghiệm">👩‍🏫 Cô giáo: Bật</button>
<select id="vsel" style="display:none" title="Chọn giọng đọc của trình duyệt"></select>
<button id="bRec" title="Ghi lại thành video .mp4">🎬 Tải video (.mp4)</button>
<button id="bHtml" title="Lưu bản mô phỏng tự chạy được">💾 Tải .html</button>
</div><div id="st"></div></div>
<script>
const D = __DATA__;
const cv = document.getElementById("cv"), g = cv.getContext("2d"), W = 960, H = 688;
const FONT = 'Arial,"DejaVu Sans",sans-serif';
const clamp = (x, a = 0, b = 1) => Math.max(a, Math.min(b, x));
const lerp = (a, b, t) => a + (b - a) * t;
const hex2 = (h) => { h = String(h || "#ffffff").replace("#", ""); if (h.length === 3) h = h.split("").map(c => c + c).join(""); return [parseInt(h.substr(0, 2), 16) || 0, parseInt(h.substr(2, 2), 16) || 0, parseInt(h.substr(4, 2), 16) || 0]; };
const mixc = (a, b, t) => [lerp(a[0], b[0], t), lerp(a[1], b[1], t), lerp(a[2], b[2], t)];
const rgba = (c, a = 1) => `rgba(${c[0] | 0},${c[1] | 0},${c[2] | 0},${a})`;
const rnd = (i) => { const x = Math.sin(i * 127.1 + 311.7) * 43758.5453; return x - Math.floor(x); };
const SUBD = "₀₁₂₃₄₅₆₇₈₉";
const SUBM = "\uE000", SUBE = "\uE001";   // chỉ số dưới được đánh dấu rồi tự vẽ nhỏ và thấp hơn, không phụ thuộc phông có ký tự ₂ ₃ hay không
const sub = (s) => String(s || "").replace(/(?<=[A-Za-z\)\]])(\d+)/g, SUBM + "$1" + SUBE).replace(/->/g, "→");
(function () {
  const ft = g.fillText.bind(g), mt = g.measureText.bind(g), px = () => +((/([\d.]+)px/.exec(g.font) || [0, 16])[1]);
  const runs = (s) => String(s).split(/(\uE000[^\uE001]*\uE001)/).filter(Boolean).map(p => p[0] === SUBM ? { t: p.slice(1, -1), sub: true } : { t: p, sub: false });
  const withSize = (f, k) => f.replace(/([\d.]+)px/, (m, n) => (+n * k).toFixed(1) + "px");
  const width = (rs, f, sz) => { let w = 0; rs.forEach(r => { g.font = r.sub ? withSize(f, .7) : f; w += mt(r.t).width; }); g.font = f; return w; };
  g.measureText = (s) => { s = String(s); if (s.indexOf(SUBM) < 0) return mt(s); const f = g.font, w = width(runs(s), f); return { width: w }; };
  g.fillText = (s, x, y, mw) => {
    s = String(s); if (s.indexOf(SUBM) < 0) return ft(s, x, y, mw);
    const f = g.font, al = g.textAlign, sz = px(), rs = runs(s), w = width(rs, f);
    let cx = al === "center" ? x - w / 2 : al === "right" ? x - w : x; g.textAlign = "left";
    rs.forEach(r => { g.font = r.sub ? withSize(f, .7) : f; ft(r.t, cx, r.sub ? y + sz * .2 : y); cx += mt(r.t).width; });
    g.font = f; g.textAlign = al;
  };
})();
const ease = (p) => p < .5 ? 2 * p * p : 1 - Math.pow(-2 * p + 2, 2) / 2;

// ---------- dụng cụ ----------
const GEO = { ong_nghiem: { w: 66, h: 230, cap: 190 }, coc: { w: 150, h: 170, cap: 140 }, binh_tam_giac: { w: 170, h: 190, cap: 105 }, binh_cau: { w: 118, h: 192, cap: 100 } };
const VS = (D.dung_cu || []).slice(0, 3);
const GAS = D.thu_khi && D.thu_khi.tu ? D.thu_khi : null;
const GAS_V = GAS ? Math.max(0, VS.findIndex(v => v.id === GAS.tu)) : -1;
const DIST = D.chung_cat && D.chung_cat.tu ? D.chung_cat : null, KIT = GAS || DIST;   // bộ chưng cất: bình cầu - ống sinh hàn - bình hứng
const DIST_V = DIST ? Math.max(0, VS.findIndex(v => v.id === DIST.tu)) : -1;
const CD = (() => { const ax = 385, ay = 168, bx = 660, by = 234; return { ax, ay, bx, by, ang: Math.atan2(by - ay, bx - ax), L: Math.hypot(bx - ax, by - ay) }; })();
const RCV = { x: 700, top: 248, base: 358 };
const lampV = (() => { let k = -1; (D.buoc || []).forEach(s => (s.hanh_dong || []).forEach(a => { if (a.loai === "dun_nong" && k < 0) k = Math.max(0, VS.findIndex(v => v.id === a.dung_cu)); })); return k; })();
VS.forEach((v, i) => {
  const n = VS.length, left = KIT ? 40 : 60, right = KIT ? 560 : 900;
  v.x = left + (right - left) * (i + .5) / n;
  v.base = (i === lampV) ? 336 : 398;
  v.geo = GEO[v.loai] || GEO.ong_nghiem;
});
let SC = 1;
if (!KIT && lampV < 0 && VS.length) { const mt = Math.min(...VS.map(v => v.base - v.geo.h)); SC = Math.max(1, Math.min(VS.length === 1 ? 1.4 : VS.length === 2 ? 1.25 : 1.1, (398 - 66) / (398 - (mt - 72)))); }
function vIndex(id) { const k = VS.findIndex(v => v.id === id); return k >= 0 ? k : 0; }

// ---------- kịch bản thời gian ----------
const narrDur = (txt) => String(txt || "").length / 15 + 1.0;   // ước lượng khi chưa có tệp giọng đọc
const BLOCK = { lap_chung_cat: 2.5, chung_cat: 6, them_long: 2.6, them_ran: 1.8, dun_nong: 2.6, doi_mau: 3, doi_mau_ran: 3, ket_tua: 2.8, tan: 3, thu_khi: 4, que_dom: 3.2, tach_lop: 5, tron_lop: 3 };
const steps = (D.buoc || []).map(s => Object.assign({}, s));
const LEAD = 1.0;   // 1 giây đầu: cô bước vào bàn thí nghiệm
const events = []; let T = LEAD;
steps.forEach((s, si) => {
  s.t0 = T; let tt = .35, lastOff = .35; const evs = [];
  (s.hanh_dong || []).forEach(a => {
    const e = Object.assign({}, a), dur = Math.max(.4, +a.thoi_gian || BLOCK[a.loai] || .5);
    e.off0 = a.dong_thoi ? lastOff : tt; e.dur = dur; lastOff = e.off0;
    if (BLOCK[a.loai] && !a.dong_thoi) tt = e.off0 + dur + .15; else if (!BLOCK[a.loai]) tt = Math.max(tt, e.off0 + .4);
    evs.push(e);
  });
  const speech = s.am_dur ? s.am_dur + .6 : narrDur(s.mo_ta);
  s.auto = !s.thoi_gian_cung;
  const dur = s.thoi_gian_cung ? Math.max(2, +s.thoi_gian_cung) : Math.max(+s.thoi_gian || 4, tt + .9, speech);
  // kéo giãn (hoặc nén) chuyển động để phim chạy liền mạch suốt lời đọc, không đứng hình
  const body = tt - .35, room = dur - .35 - .9, k = body > 0 ? clamp(room / body, .5, 3) : 1;
  evs.forEach(e => { e.t0 = T + .35 + (e.off0 - .35) * k; e.t1 = e.t0 + e.dur * k; e.si = si; events.push(e); });
  s.k = (s.am_dur && s.thoi_gian_cung) ? clamp(s.am_dur / Math.max(1, dur - .8), .7, 1.6) : 1;   // tốc độ đọc để vừa với thời lượng tự đặt
  s.t1 = T + dur; T += dur;
});
const endText = "Kết luận. " + (D.hien_tuong || []).slice(0, 5).join(". ") + ". " + (D.giai_thich || "");
const endDur = D.thoi_gian_ket ? Math.max(3, +D.thoi_gian_ket) : Math.max(8, D.am_ket_dur ? D.am_ket_dur + 1 : narrDur(endText));
const endCard = { tieu_de: "Kết luận", t0: T, t1: T + endDur, end: true, am: D.am_ket, am_dur: D.am_ket_dur, mo_ta: endText, k: (D.am_ket_dur && D.thoi_gian_ket) ? clamp(D.am_ket_dur / Math.max(1, endDur - 1), .7, 1.6) : 1 };
steps.push(endCard); const TOTAL = endCard.t1;

// ---------- trạng thái tại thời điểm t ----------
function stateAt(t) {
  const vs = VS.map(() => ({ vol: 0, col: [235, 240, 255], solid: null, scol: null, ssize: 1, pr: 0, prcol: [255, 255, 255], rate: 0, items: [], prNew: 0, fx: [], layers: null, q: 1, emu: 0, shake: 0, mixc: null }));
  const rcv = { vol: 0, col: [235, 240, 255], layers: null, q: 1, emu: 0, shake: 0, mixc: null };   // bình hứng của bộ chưng cất (dung_cu = "hung")
  let asm = 0, dVol = 0, dOn = false, temp = 28, lamp = false, gasVol = 0, gasCol = hex2(GAS && GAS.mau || "#d3dfe5"), splint = null, gasOn = false, capOn = false, lift = 0;
  for (let ei = 0; ei < events.length; ei++) {
    const e = events[ei]; if (t < e.t0) continue;
    const p = clamp((t - e.t0) / (e.t1 - e.t0)), k = vIndex(e.dung_cu), hung = e.dung_cu === "hung", v = hung ? rcv : (vs[k] || vs[0]); if (!v) continue;
    if (hung && !v.filled) { v.filled = true; v.vol = dVol * .62; v.col = [191, 224, 245]; }
    if (hung && e.loai === "them_long") { const dv = clamp(+e.muc || .2, .03, .5) * p; v.pour = p > 0 && p < 1 ? hex2(e.mau || "#d9ebf4") : null; if (!v.layers) v.vol = clamp(v.vol + dv, 0, .95); else { v.layers[0].vol += Math.min(dv, .95 - v.vol); v.vol = sumVol(v.layers); } continue; }
    switch (e.loai) {
      case "tach_lop": applySplit(v, e, p); break;
      case "tron_lop": if (p > 0) { const c = hex2(e.mau || "#f1f8fb"), u = ease(p); if (v.layers) { v.layers.forEach(l => { l.col = mixc(l.col, c, u); }); v.emu = Math.sin(Math.PI * p) * .8; v.q = 1 - u; v.mixc = c; if (p >= 1) { v.layers = null; v.col = c; v.emu = 0; v.q = 1; v.items = ["Dung dịch đồng nhất"]; } } else v.col = mixc(v.col, c, u); } break;
      case "them_long": {
        const dv = clamp(+e.muc || .3, .03, .85) * (TEACH_ON ? dripP(e, t) : p), v0 = v.vol, c1 = hex2(e.mau || "#d9ebf4");
        if ((e.lop === "tren" || e.lop === "duoi") && (v.layers || v0 > .001)) {   // chất lỏng không tan: tạo lớp riêng
          if (dv > 0) { if (!v.layers) v.layers = [{ vol: v0, col: v.col, chat: v.items[v.items.length - 1] || "" }]; const nl = { vol: Math.min(dv, .95 - v0), col: c1, chat: e.chat }; if (e.lop === "tren") v.layers.push(nl); else v.layers.unshift(nl); v.vol = sumVol(v.layers); }
        } else if (v.layers) { v.layers[0].vol += Math.min(dv, .95 - v0); v.vol = sumVol(v.layers); }
        else { v.col = v0 + dv > 0 ? mixc(v.col, c1, v0 < .001 ? 1 : dv / (v0 + dv)) : c1; v.vol = clamp(v0 + dv, 0, .95); }
        if (p < 1) v.fx.push({ t: "long", c: c1, p, id: ei }); if (p > .5 && !v.items.includes(e.chat)) v.items.push(e.chat); break; }
      case "them_ran": {
        let sp = p; if (TEACH_ON) { const tr = relT(e); if (t - e.t0 < tr) { v.ranPend = true; break; } sp = clamp((t - e.t0 - tr) / 1.2); }   // chỉ rơi khi cô buông tay
        v.solid = e.kieu || "vien"; v.scol = hex2(e.mau || "#999999"); v.ssize = 1; v.sp = sp;
        if (sp < 1) v.fx.push({ t: "ran", c: v.scol, p: sp, kieu: v.solid, id: ei }); if (sp > .5 && !v.items.includes(e.chat)) v.items.push(e.chat); break; }
      case "doi_mau": v.col = mixc(v.col, hex2(e.mau || "#ffffff"), ease(p)); if (v.layers) v.layers.forEach(l => { l.col = mixc(l.col, hex2(e.mau || "#ffffff"), ease(p)); }); break;
      case "doi_mau_ran": if (v.scol) v.scol = mixc(v.scol, hex2(e.mau || "#999999"), ease(p)); break;
      case "ket_tua": v.prcol = hex2(e.mau || "#ffffff"); v.pr = clamp(v.pr + clamp(+e.luong || .5) * p * 1, 0, 1); if (p < 1) { v.prNew = p; v.fx.push({ t: "tua", p, id: ei }); } if (p > .5 && e.chat && !v.items.includes(e.chat)) v.items.push(e.chat); break;
      case "sui_bot": if (TEACH_ON && v.ranPend) break; v.rate = clamp(+e.cuong_do || 0); break;
      case "tan": v.ssize = lerp(1, clamp(e.con_lai === undefined ? .15 : +e.con_lai), p); break;
      case "dun_nong": { temp = lerp(temp, e.bat ? 28 + ((DIST && DIST.nhiet || 77) - 28) * .62 : 45, ease(p)); if (TEACH_ON) { const el = t - e.t0, A = phs(e).A; if (e.bat) { lamp = el >= A + .4; capOn = false; } else { lamp = el < A + .2; capOn = el >= A + .2; } } else { lamp = !!e.bat; capOn = false; } break; }
      case "lap_chung_cat": asm = ease(p); break;
      case "chung_cat": { dOn = p > 0 && p < 1; dVol = clamp(dVol + clamp(+e.luong || .7) * p); v.vol = clamp(v.vol - .14 * p, 0, .95); temp = lerp(temp, +e.nhiet || (DIST && DIST.nhiet) || 77, ease(clamp(p * 1.6))); break; }
      case "thu_khi": gasOn = p < 1; gasVol = clamp(gasVol + clamp(+e.luong || .7) * p); break;
      case "que_dom": { if (TEACH_ON) { const si = splintInfo(e, t); lift = si.lift; splint = si.vis ? { p, kq: e.ket_qua || "bung_chay", id: ei, eh: si.eh } : null; } else splint = { p, kq: e.ket_qua || "bung_chay", id: ei }; break; }
    }
  }
  return { vs, rcv, lamp, gasVol, gasCol, splint, gasOn, capOn, lift, asm, dVol, dOn, temp, water: asm > .99 && lamp };
}

// ---------- tách lớp chất lỏng ----------
const sumVol = (ls) => ls.reduce((a, l) => a + l.vol, 0);
// e.lop: danh sách lớp từ TRÊN xuống DƯỚI; e.lac = true thì lắc tạo nhũ tương trước rồi mới để yên tách lớp
function applySplit(v, e, p) {
  const spec = (e.lop || []).slice().reverse(); if (!spec.length || v.vol < .002 || p <= 0) return;
  const tot = spec.reduce((a, l) => a + (+l.ti_le || 1), 0), old = v.layers ? mixedCol(v.layers) : v.col;
  const sh = e.lac ? .35 : 0, q = ease(clamp((p - sh) / (1 - sh)));
  v.layers = spec.map(l => ({ vol: v.vol * (+l.ti_le || 1) / tot, col: hex2(l.mau || "#f1f8fb"), chat: l.chat || "" }));
  v.mixc = old; v.q = q; v.shake = e.lac && p < sh ? Math.sin(Math.PI * p / sh) : 0;
  v.emu = p >= 1 ? 0 : p < sh ? clamp(p / sh * 1.6) : 1 - q;
}
function mixedCol(ls) { const tot = sumVol(ls) || 1; let c = [0, 0, 0]; ls.forEach(l => { c = [c[0] + l.col[0] * l.vol / tot, c[1] + l.col[1] * l.vol / tot, c[2] + l.col[2] * l.vol / tot]; }); return c; }
// hai lớp không màu cạnh nhau vẫn phải phân biệt được: xen kẽ hai sắc xanh nhạt
const layerCol = (c, i) => (c[0] + c[1] + c[2]) / 3 > 225 ? (i % 2 ? [222, 239, 250] : [160, 208, 238]) : c;
// vẽ các lớp trong khung đã clip: bottom = đáy, hPer = số điểm ảnh ứng với một đơn vị thể tích
function drawLayers(st, x, halfSpan, bottom, hPer, t) {
  const ls = st.layers, q = st.q, mix = st.mixc ? layerCol(st.mixc, 0) : mixedCol(ls); let y = bottom;
  const top = bottom - st.vol * hPer;
  ls.forEach((l, i) => {
    const h = l.vol * hPer, c = mixc(mix, layerCol(l.col, i), q);
    g.fillStyle = rgba(c, .94); g.fillRect(x - halfSpan, y - h, halfSpan * 2, h + (i ? 1 : 6)); y -= h;
  });
  if (st.emu > .02) {   // giọt chất lỏng phân tán: giọt nặng lắng xuống, giọt nhẹ nổi lên
    const hh = Math.max(8, bottom - top - 6), n = Math.round(70 * st.emu);
    for (let i = 0; i < n; i++) { const j = i % ls.length, up = j >= ls.length / 2, sp = 14 + rnd(i + 31) * 30, ph = (t * sp + rnd(i + 7) * hh) % hh, px = x + (rnd(i + 3) - .5) * halfSpan * 1.3 + (st.shake ? Math.sin(t * 19 + i) * 5 : 0);
      g.fillStyle = rgba(layerCol(ls[j].col, j), .95); g.strokeStyle = "rgba(26,43,107,.4)"; g.lineWidth = 1; g.beginPath(); g.arc(px, up ? bottom - 3 - ph : top + 3 + ph, 1.8 + rnd(i + 11) * 3, 0, 7); g.fill(); g.stroke(); }
  }
  // mặt phân cách giữa các lớp và mặt thoáng
  y = bottom;
  ls.forEach((l, i) => { y -= l.vol * hPer; if (i === ls.length - 1) return; g.strokeStyle = `rgba(26,43,107,${.75 * q})`; g.lineWidth = 2; g.beginPath(); for (let k = 0; k <= 24; k++) { const xx = x - halfSpan + halfSpan * 2 * k / 24; g.lineTo(xx, y + Math.sin(t * 3 + k * .9) * (.8 + 3 * (1 - q))); } g.stroke(); });
  g.strokeStyle = "rgba(255,255,255,.95)"; g.lineWidth = 3; g.beginPath(); g.moveTo(x - halfSpan, top + 1.5); g.lineTo(x + halfSpan, top + 1.5); g.stroke();
}
// nhãn riêng cho từng lớp, xếp so le để không đè nhau
function layerLabels(v, st) {
  const G = v.geo; g.font = `bold 14px ${FONT}`; const texts = st.layers.map((l, i) => sub(String(l.chat).slice(0, 30)) + (st.layers.length < 2 ? "" : i === 0 ? " (lớp dưới)" : i === st.layers.length - 1 ? " (lớp trên)" : " (lớp giữa)")), mw = Math.max(...texts.map(s => g.measureText(s).width));
  let dir = 1, tx = v.x + G.w / 2 + 34; if (tx + mw > W - 8) { dir = -1; tx = v.x - G.w / 2 - 34; }
  let y = v.base - 5; const mids = st.layers.map(l => { const h = l.vol * G.cap, m = y - h / 2; y -= h; return m; });
  let prev = 1e9; const ys = mids.map(m => { const ly = Math.min(m, prev - 21); prev = ly; return ly; });
  g.textAlign = dir > 0 ? "left" : "right";
  texts.forEach((s, i) => { if (!s) return; g.fillStyle = NAVY; g.font = `bold 14px ${FONT}`; g.textAlign = dir > 0 ? "left" : "right"; g.fillText(s, tx, ys[i] + 5);
    g.strokeStyle = NAVY; g.lineWidth = 1.6; g.beginPath(); g.moveTo(tx - dir * 6, ys[i]); g.lineTo(v.x + dir * (G.w / 2 + 12), ys[i]); g.stroke(); arrowTo(v.x + dir * (G.w / 2 + 12), ys[i], v.x + dir * Math.max(6, halfW(v, mids[i]) - 12), mids[i]); });
}

// ---------- vẽ (phong cách phẳng: nền trắng, nét xanh navy) ----------
const NAVY = "#1a2b6b", BLUE = "#2f58c8", GLASS = "rgba(222,238,252,.55)", WATER = "#bfe0f5", STOP = "#9b2d23", BLK = "#a8321c";
const tint = (c) => { const l = (c[0] + c[1] + c[2]) / 3; return l > 205 ? mixc(c, [146, 204, 240], clamp((l - 205) / 50) * .85) : c; };   // dung dịch không màu vẽ thành xanh nhạt để thấy được trên nền trắng
function outline(v) {
  const p = new Path2D(), x = v.x, b = v.base, G = v.geo, w = G.w, h = G.h, top = b - h;
  if (v.loai === "coc") { p.moveTo(x - w / 2, top); p.lineTo(x - w / 2 + 4, b - 8); p.quadraticCurveTo(x - w / 2 + 4, b, x - w / 2 + 14, b); p.lineTo(x + w / 2 - 14, b); p.quadraticCurveTo(x + w / 2 - 4, b, x + w / 2 - 4, b - 8); p.lineTo(x + w / 2, top); }
  else if (v.loai === "binh_tam_giac") { const nw = 46; p.moveTo(x - nw / 2, top); p.lineTo(x - nw / 2, top + 66); p.lineTo(x - w / 2 + 8, b - 10); p.quadraticCurveTo(x - w / 2, b, x - w / 2 + 14, b); p.lineTo(x + w / 2 - 14, b); p.quadraticCurveTo(x + w / 2, b, x + w / 2 - 8, b - 10); p.lineTo(x + nw / 2, top + 66); p.lineTo(x + nw / 2, top); }
  else if (v.loai === "binh_cau") { const r = w / 2, cy = b - r, nw = 13, s = Math.sqrt(r * r - nw * nw); p.moveTo(x - nw, top); p.lineTo(x - nw, cy - s); p.arc(x, cy, r, Math.atan2(-s, -nw), Math.atan2(-s, nw), true); p.lineTo(x + nw, top); }
  else { const r = w / 2; p.moveTo(x - r, top); p.lineTo(x - r, b - r); p.arc(x, b - r, r, Math.PI, 0, true); p.lineTo(x + r, top); }
  return p;
}
function surfaceY(v, vol) { const G = v.geo; return v.base - 5 - vol * G.cap; }
function halfW(v, y) { // nửa bề rộng bên trong tại độ cao y
  const G = v.geo, top = v.base - G.h;
  if (v.loai === "binh_tam_giac") { const nb = top + 66; if (y <= nb) return 20; const r = clamp((y - nb) / (v.base - nb)); return lerp(20, G.w / 2 - 8, r); }
  if (v.loai === "binh_cau") { const r = G.w / 2, cy = v.base - r, dy = y - cy; if (y < cy - Math.sqrt(r * r - 169)) return 10; return Math.max(9, Math.sqrt(Math.max(0, r * r - dy * dy)) - 5); }
  return G.w / 2 - 6;
}
function arrowTo(x0, y0, x1, y1) {
  g.strokeStyle = NAVY; g.fillStyle = NAVY; g.lineWidth = 2; g.lineCap = "round"; g.beginPath(); g.moveTo(x0, y0); g.lineTo(x1, y1); g.stroke();
  const a = Math.atan2(y1 - y0, x1 - x0); g.beginPath(); g.moveTo(x1, y1); g.lineTo(x1 - 9 * Math.cos(a - .4), y1 - 9 * Math.sin(a - .4)); g.lineTo(x1 - 9 * Math.cos(a + .4), y1 - 9 * Math.sin(a + .4)); g.closePath(); g.fill();
}
function drawBench() {
  g.fillStyle = "#ffffff"; g.fillRect(0, 0, W, H);
  const gr = g.createLinearGradient(0, BENCH, 0, BENCH + 26); gr.addColorStop(0, "#e9eefa"); gr.addColorStop(1, "#d8e0f3");
  g.fillStyle = gr; g.fillRect(0, BENCH, W, 26); g.fillStyle = "#b7c4e6"; g.fillRect(0, BENCH, W, 2.5);
  g.fillStyle = "#9fb0dc"; g.font = `600 12px ${FONT}`; g.textAlign = "right"; g.fillText("ChemOrg", W - 14, 20);
}
function drawLamp(x, on, t, cap) {
  g.lineJoin = "round"; g.lineCap = "round";
  const body = new Path2D(); body.moveTo(x - 17, 380); body.lineTo(x - 27, 392); body.quadraticCurveTo(x - 29, 398, x - 21, 398); body.lineTo(x + 21, 398); body.quadraticCurveTo(x + 29, 398, x + 27, 392); body.lineTo(x + 17, 380); body.closePath();
  g.fillStyle = "#f3f8fd"; g.fill(body); g.save(); g.clip(body); g.fillStyle = "#f6dca8"; g.fillRect(x - 30, 386, 60, 14); g.restore();
  g.strokeStyle = NAVY; g.lineWidth = 3; g.stroke(body);
  g.fillStyle = "#e3ecf8"; g.fillRect(x - 9, 371, 18, 10); g.lineWidth = 2.6; g.strokeRect(x - 9, 371, 18, 10);
  g.fillStyle = NAVY; g.fillRect(x - 2, 361, 4, 11);
  if (cap) { capShape(x, 357); g.fillStyle = "rgba(205,229,246,.85)"; g.fill(); g.strokeStyle = NAVY; g.lineWidth = 2.6; g.stroke(); g.fillStyle = "#c7dbe8"; g.beginPath(); g.arc(x, 344, 3.4, 0, 7); g.fill(); g.stroke(); }
  if (on) {
    const sw = Math.sin(t * 11) * 2, hh = 36 + Math.sin(t * 17) * 3;
    const fl = (col, s) => { g.fillStyle = col; g.beginPath(); g.moveTo(x, 363); g.bezierCurveTo(x - 13 * s, 352, x - 8 * s, 363 - hh * s * .6, x + sw, 363 - hh * s); g.bezierCurveTo(x + 8 * s, 363 - hh * s * .6, x + 13 * s, 352, x, 363); g.fill(); };
    const gl = g.createRadialGradient(x, 338, 4, x, 338, 70); gl.addColorStop(0, "rgba(255,170,60,.28)"); gl.addColorStop(1, "rgba(255,170,60,0)"); g.fillStyle = gl; g.fillRect(x - 80, 268, 160, 130);
    fl("rgba(247,148,29,.92)", 1); fl("rgba(255,212,70,.95)", .68); fl("rgba(255,247,205,.95)", .32);
  }
}
// giá sắt: phần sau (đế, cột, tay kẹp) vẽ trước dụng cụ; phần trước (vấu kẹp, núm vặn) vẽ đè lên thủy tinh
const STANDS = [];
(function () {
  if (DIST) {
    const v = VS[DIST_V], top = v.base - v.geo.h;
    STANDS.push({ px: v.x - 95, topY: 126, armY: top + 52, tx: v.x, claw: 44 });
    STANDS.push({ px: 520, topY: 112, armY: CD.ay + (520 - CD.ax) * Math.tan(CD.ang), tx: null, claw: 0 });
  } else if (lampV >= 0) {
    const v = VS[lampV], bc = v.loai === "binh_cau"; STANDS.push({ px: v.x - v.geo.w / 2 - 34, topY: 168, armY: v.base - v.geo.h + (bc ? 52 : 40), tx: v.x, claw: bc ? 44 : v.geo.w + 12 });
  }
})();
function drawStandsBack() {
  STANDS.forEach(s => {
    g.fillStyle = NAVY; rrect(s.px - 48, BENCH - 11, 96, 11, 5); g.fill(); g.fillRect(s.px - 5, s.topY, 10, BENCH - 10 - s.topY);
    if (s.tx != null) g.fillRect(Math.min(s.px, s.tx), s.armY - 4, Math.abs(s.tx - s.px), 8);
  });
}
function drawStandsFront() {
  STANDS.forEach(s => {
    if (s.claw) { g.fillStyle = NAVY; rrect(s.tx - s.claw / 2, s.armY - 9, s.claw, 18, 6); g.fill(); g.fillStyle = "rgba(255,255,255,.3)"; g.fillRect(s.tx - s.claw / 2 + 6, s.armY - 6, s.claw - 12, 3); }
    g.fillStyle = "#fff"; g.strokeStyle = NAVY; g.lineWidth = 4; g.beginPath(); g.arc(s.px, s.armY, 12, 0, 7); g.fill(); g.stroke();
    g.lineWidth = 3; g.beginPath(); g.moveTo(s.px - 7, s.armY); g.lineTo(s.px + 7, s.armY); g.moveTo(s.px, s.armY - 7); g.lineTo(s.px, s.armY + 7); g.stroke();
  });
}
function drawGlass(v, st, t) {
  const path = outline(v), G = v.geo, b = v.base, x = v.x;
  g.save(); if (st.shake > .01) g.translate(Math.sin(t * 24) * 7 * st.shake, 0);   // lắc dụng cụ
  g.save(); g.clip(path);
  g.fillStyle = GLASS; g.fillRect(x - G.w, b - G.h - 4, G.w * 2, G.h + 8);
  if (st.layers) drawLayers(st, x, G.w, b - 5, G.cap, t);
  else if (st.vol > 0.002) {
    const sy = surfaceY(v, st.vol), c = tint(st.col);
    g.fillStyle = rgba(c, .94); g.fillRect(x - G.w, sy, G.w * 2, b - sy + 4);
    g.strokeStyle = rgba(mixc(c, [255, 255, 255], .6), 1); g.lineWidth = 3; g.beginPath(); g.moveTo(x - G.w, sy + 1.5); g.lineTo(x + G.w, sy + 1.5); g.stroke();
  }
  // chất rắn
  if (st.solid && st.ssize > .02) {
    const sc = st.scol || [150, 150, 150], s = st.ssize, sp = st.sp === undefined ? 1 : st.sp;
    const fall = sp >= 1 ? 0 : (1 - ease(clamp(sp / .5))) * (TEACH_ON ? G.h * .6 : 120);
    g.fillStyle = rgba(sc, 1); g.strokeStyle = rgba(mixc(sc, [0, 0, 0], .4), 1); g.lineWidth = 1.8;
    if (st.solid === "bot") { g.beginPath(); g.ellipse(x, b - 4 - fall, 28 * s, 15 * s + 2, 0, Math.PI, 0); g.fill(); g.stroke(); }
    else if (st.solid === "dinh") { g.save(); g.translate(x + 2, b - 6 - fall); g.rotate(-.12); g.fillRect(-3, -G.h * .5, 6, G.h * .5 * clamp(s + .15, 0, 1)); g.strokeRect(-3, -G.h * .5, 6, G.h * .5 * clamp(s + .15, 0, 1)); g.restore(); }
    else if (st.solid === "mieng") { const fy = surfaceY(v, st.vol) - 5 + Math.sin(t * 5) * 1.5; g.fillRect(x - 10 * s + Math.sin(t * 3) * 6 * (st.rate), (st.vol > .05 ? fy : b - 10) - fall, 20 * s, 10 * s); }
    else { g.beginPath(); g.ellipse(x - 8, b - 9 - fall, 15 * s + 1, 8 * s + 1, -.2, 0, 7); g.fill(); g.stroke(); }
  }
  // kết tủa
  if (st.pr > .01) {
    const hgt = 6 + st.pr * G.cap * .24; g.fillStyle = rgba(st.prcol, .98); g.strokeStyle = "rgba(26,43,107,.28)"; g.lineWidth = 1.5;
    g.beginPath(); g.moveTo(x - G.w, b + 2); for (let i = 0; i <= 24; i++) { const xx = x - G.w / 2 + 6 + (G.w - 12) * i / 24; g.lineTo(xx, b - hgt * (.8 + .25 * rnd(i + 3))); } g.lineTo(x + G.w, b + 2); g.closePath(); g.fill(); g.stroke();
    if (st.prNew > 0 && st.prNew < 1 && st.vol > .05) { const top = surfaceY(v, st.vol); for (let i = 0; i < 46; i++) { const px = x + (rnd(i) - .5) * halfW(v, b - 20) * 1.7, ph = (t * (22 + rnd(i + 5) * 26) + rnd(i + 9) * 100) % (b - top - hgt); g.fillStyle = rgba(st.prcol, .9); g.beginPath(); g.arc(px, top + ph, 2 + rnd(i + 2) * 2, 0, 7); g.fill(); } }
  }
  // bọt khí
  if (st.rate > .02 && (st.vol > .04 || st.solid)) {
    const sy = st.vol > .04 ? surfaceY(v, st.vol) : b - 30, n = Math.round(8 + st.rate * 34), hh = b - 8 - sy;
    for (let i = 0; i < n; i++) { const sp = 26 + rnd(i + 90) * 46, ph = (t * sp * (.6 + st.rate) + rnd(i) * hh) % hh, hw = Math.max(6, halfW(v, b - ph) - 6), bx = x + (rnd(i + 50) - .5) * hw * 1.5 + Math.sin(t * 4 + i) * 2, r = 1.8 + rnd(i + 70) * 3.2;
      g.strokeStyle = "rgba(255,255,255,.95)"; g.fillStyle = "rgba(255,255,255,.55)"; g.lineWidth = 1.4; g.beginPath(); g.arc(bx, b - 8 - ph, r, 0, 7); g.fill(); g.stroke(); }
  }
  g.restore();
  g.strokeStyle = NAVY; g.lineWidth = 3.2; g.lineJoin = "round"; g.lineCap = "round"; g.stroke(path);
  if (v.loai === "coc" || v.loai === "ong_nghiem") { g.lineWidth = 3.2; g.beginPath(); g.moveTo(x - G.w / 2 - 4, b - G.h); g.lineTo(x + G.w / 2 + 4, b - G.h); g.stroke(); }
  g.strokeStyle = "rgba(255,255,255,.8)"; g.lineWidth = 3; g.beginPath(); g.moveTo(x - G.w / 2 + 11, b - G.h + 26); g.lineTo(x - G.w / 2 + 11, b - 42); g.stroke();
  g.restore();
}
function drawFx(v, st, t) { // dòng chảy, giọt, vật rơi
  const x = v.x, top = v.base - v.geo.h;
  if (TEACH_ON) { const dr = POSE && POSE.drip; if (dr && dr.vi === VS.indexOf(v)) { const sy = surfaceY(v, Math.max(st.vol, .02)); g.fillStyle = rgba(dr.c, .95); g.strokeStyle = "rgba(100,192,189,.6)"; g.lineWidth = 1; for (let k = 0; k < 3; k++) { const ph = (t * 1.6 + k / 3) % 1; g.beginPath(); g.ellipse(dr.x, dr.y + 4 + ph * Math.max(2, sy - dr.y - 4), 2.7, 4.3, 0, 0, 7); g.fill(); g.stroke(); } }
    st.fx.forEach(f => { if (f.t === "ran" && f.kieu === "bot" && f.p < .6) { g.fillStyle = rgba(f.c, .95); for (let i = 0; i < 16; i++) { const pr = clamp(f.p / .6 * 1.5 - i * .045, 0, 1); if (pr <= 0 || pr >= 1) continue; g.beginPath(); g.arc(x + Math.sin(i * 7.3) * 4 * pr, lerp(top - 26, v.base - 14, pr * pr), 1.7, 0, 7); g.fill(); } } });   // bột chảy từ thìa xuống đáy
    return; }
  st.fx.forEach(f => {
    if (f.t === "long") {
      const sy = surfaceY(v, Math.max(st.vol, .02)), tx = x + 40;
      g.fillStyle = "#8b3a3a"; g.beginPath(); g.arc(tx, top - 78, 11, 0, 7); g.fill();
      g.fillStyle = "rgba(230,242,248,.85)"; g.strokeStyle = "rgba(139,205,204,.9)"; g.lineWidth = 2; g.fillRect(tx - 6, top - 70, 12, 50); g.strokeRect(tx - 6, top - 70, 12, 50);
      g.beginPath(); g.moveTo(tx - 6, top - 20); g.lineTo(tx - 2, top - 8); g.lineTo(tx + 2, top - 8); g.lineTo(tx + 6, top - 20); g.closePath(); g.fill(); g.stroke();
      g.fillStyle = rgba(f.c, .95); g.fillRect(tx - 4, top - 62, 8, 38);
      for (let k = 0; k < 4; k++) { const ph = (t * 1.6 + k / 4) % 1, yy = top - 8 + ph * (sy - top + 8); g.beginPath(); g.ellipse(tx + (x - tx) * ph * .98, yy, 3, 5, 0, 0, 7); g.fill(); }
    } else if (f.t === "ran") {
      const y = lerp(top - 60, v.base - 20, ease(clamp(f.p / .5))); if (f.p < .55) { g.fillStyle = rgba(f.c, 1); g.beginPath(); g.ellipse(x - 6, y, 13, 7, -.3, 0, 7); g.fill(); }
      g.fillStyle = "rgba(255,255,255,.6)"; g.fillRect(x - 38, top - 70, 70, 5); g.fillRect(x - 38, top - 70, 5, 14);
    }
  });
}
function drawGasKit(st, t) {
  if (!GAS) return; const v = VS[GAS_V], x = v.x, top = v.base - v.geo.h, tx = 690;
  g.lineJoin = "round"; g.lineCap = "butt";
  // nút cao su + ống dẫn khí
  g.fillStyle = STOP; g.beginPath(); g.moveTo(x - 17, top - 6); g.lineTo(x + 17, top - 6); g.lineTo(x + 13, top + 18); g.lineTo(x - 13, top + 18); g.closePath(); g.fill();
  const tube = () => { g.beginPath(); g.moveTo(x, top + 6); g.lineTo(x, top - 46); g.lineTo(tx - 40, top - 46); g.lineTo(tx - 40, 372); };
  tube(); g.strokeStyle = NAVY; g.lineWidth = 11; g.stroke(); tube(); g.strokeStyle = "#f4f9fe"; g.lineWidth = 5; g.stroke();
  // chậu nước
  const bx = tx - 130, by = 340, bw = 260, bh = 58;
  g.fillStyle = WATER; g.fillRect(bx + 3, by + 14, bw - 6, bh - 17);
  g.strokeStyle = NAVY; g.lineWidth = 4; g.strokeRect(bx, by, bw, bh);
  g.strokeStyle = "rgba(255,255,255,.85)"; g.lineWidth = 2; g.beginPath(); g.moveTo(bx + 4, by + 14); for (let i = 0; i <= 26; i++) g.lineTo(bx + 4 + i * 9.6, by + 14 + Math.sin(t * 3 + i) * 1.3); g.stroke();
  // ống thu khí úp ngược
  const LF = st.lift || 0, jx = tx - 40, jw = 70, jt = 232 - LIFT_PX * LF, jb = 372 - LIFT_PX * LF, inner = jb - jt;
  const waterTop = lerp(jt + st.gasVol * inner * .95, jb + 6, ease(clamp(LF * 2.4)));   // nhấc lên khỏi chậu thì nước chảy hết
  g.save(); g.beginPath(); g.rect(jx - jw / 2 + 2, jt + 2, jw - 4, inner); g.clip();
  g.fillStyle = GLASS; g.fillRect(jx - jw / 2, jt, jw, inner);
  g.fillStyle = WATER; g.fillRect(jx - jw / 2, waterTop, jw, Math.max(0, jb - waterTop));
  if (st.gasVol > .01) { g.fillStyle = rgba(st.gasCol, .4); g.fillRect(jx - jw / 2, jt, jw, waterTop - jt); }
  g.restore();
  g.strokeStyle = NAVY; g.lineWidth = 3.2; g.beginPath(); g.moveTo(jx - jw / 2, jb + 8); g.lineTo(jx - jw / 2, jt + 8); g.quadraticCurveTo(jx - jw / 2, jt, jx - jw / 2 + 8, jt); g.lineTo(jx + jw / 2 - 8, jt); g.quadraticCurveTo(jx + jw / 2, jt, jx + jw / 2, jt + 8); g.lineTo(jx + jw / 2, jb + 8); g.stroke();
  // ống dẫn khí vẽ lại phía trước ống thu khí
  g.beginPath(); g.moveTo(jx, jt - 14); g.lineTo(jx, 372); g.strokeStyle = NAVY; g.lineWidth = 11; g.stroke(); g.strokeStyle = "#f4f9fe"; g.lineWidth = 5; g.stroke();
  g.fillStyle = NAVY; g.textAlign = "left"; g.font = `bold 16px ${FONT}`; g.fillText(sub(GAS.khi || "Khí"), jx + 14, jt - 8);
  if (st.gasOn) for (let i = 0; i < 9; i++) { const ph = (t * 1.3 + i / 9) % 1, by2 = 372 - ph * 90; g.fillStyle = "rgba(255,255,255,.95)"; g.strokeStyle = "rgba(26,43,107,.45)"; g.lineWidth = 1.2; g.beginPath(); g.arc(jx + Math.sin(i * 3 + t * 4) * 6, by2, 2.5 + rnd(i) * 2, 0, 7); g.fill(); g.stroke(); }
}
// ---------- bộ chưng cất: ống sinh hàn, bình hứng, nhiệt kế ----------
function cdPt(s, yy) { const a = CD.ang; return { x: CD.ax + s * Math.cos(a) - yy * Math.sin(a), y: CD.ay + s * Math.sin(a) + yy * Math.cos(a) }; }
function rcvPath() {
  const p = new Path2D(), x = RCV.x, nw = 14, bw = 42, top = RCV.top, base = RCV.base;
  p.moveTo(x - nw, top); p.lineTo(x - nw, top + 28); p.bezierCurveTo(x - nw, top + 40, x - bw, top + 38, x - bw, top + 56); p.lineTo(x - bw, base - 8); p.quadraticCurveTo(x - bw, base, x - bw + 9, base); p.lineTo(x + bw - 9, base);
  p.quadraticCurveTo(x + bw, base, x + bw, base - 8); p.lineTo(x + bw, top + 56); p.bezierCurveTo(x + bw, top + 38, x + nw, top + 40, x + nw, top + 28); p.lineTo(x + nw, top); return p;
}
function tubeStroke(pts) { g.beginPath(); pts.forEach((q, i) => i ? g.lineTo(q.x, q.y) : g.moveTo(q.x, q.y)); g.lineJoin = "round"; g.lineCap = "butt"; g.strokeStyle = NAVY; g.lineWidth = 11; g.stroke(); g.strokeStyle = "#f4f9fe"; g.lineWidth = 5; g.stroke(); }
function drawDistBack(st, t) {
  const L = CD.L, ang = CD.ang;
  // khối đỡ + bình hứng
  g.fillStyle = BLK; rrect(RCV.x - 72, 358, 144, 40, 4); g.fill();
  const rp = rcvPath(); g.save(); g.clip(rp); g.fillStyle = GLASS; g.fillRect(RCV.x - 60, RCV.top - 4, 120, 120);
  if (st.rcv.layers) drawLayers(st.rcv, RCV.x, 60, RCV.base - 4, 80, t);
  else if (st.rcv.filled) { const ly = RCV.base - 4 - st.rcv.vol * 80; g.fillStyle = "#bfe0f5"; g.fillRect(RCV.x - 60, ly, 120, RCV.base - ly + 4); g.fillStyle = "rgba(255,255,255,.7)"; g.fillRect(RCV.x - 60, ly, 120, 3); }
  else if (st.dVol > .01) { const ly = RCV.base - 4 - st.dVol * 50; g.fillStyle = "#bfe0f5"; g.fillRect(RCV.x - 60, ly, 120, RCV.base - ly + 4); g.fillStyle = "rgba(255,255,255,.7)"; g.fillRect(RCV.x - 60, ly, 120, 3); }
  g.restore(); g.strokeStyle = NAVY; g.lineWidth = 3.2; g.lineJoin = "round"; g.stroke(rp);
  if (st.rcv.pour) for (let k = 0; k < 4; k++) { const ph = (t * 1.6 + k / 4) % 1; g.fillStyle = rgba(tint(st.rcv.pour), .95); g.beginPath(); g.ellipse(RCV.x + 9, RCV.top - 34 + ph * 80, 2.8, 4.6, 0, 0, 7); g.fill(); }
  g.strokeStyle = "rgba(255,255,255,.8)"; g.lineWidth = 3; g.beginPath(); g.moveTo(RCV.x - 33, RCV.base - 44); g.lineTo(RCV.x - 33, RCV.base - 14); g.stroke();
  // ống sinh hàn
  g.save(); g.translate(CD.ax, CD.ay); g.rotate(ang); g.lineJoin = "round";
  rrect(22, -16, L - 44, 32, 6); g.fillStyle = "#cfe7f7"; g.fill();
  if (st.water) { g.save(); rrect(22, -16, L - 44, 32, 6); g.clip(); g.strokeStyle = "rgba(255,255,255,.9)"; g.lineWidth = 2.2; g.lineCap = "round";
    for (let k = 0; k < 9; k++) { const s = (L - 40) - ((t * 55 + k * (L - 44) / 9) % (L - 44)) + 22; for (const yy of [-10.5, 10.5]) { g.beginPath(); g.moveTo(s + 5, yy - 3); g.lineTo(s, yy); g.lineTo(s + 5, yy + 3); g.stroke(); } } g.restore(); }
  rrect(22, -16, L - 44, 32, 6); g.strokeStyle = NAVY; g.lineWidth = 3.2; g.stroke();
  g.fillStyle = "#f4f9fe"; g.fillRect(-26, -5.5, L + 54, 11); g.strokeStyle = NAVY; g.lineWidth = 2.6; g.beginPath(); g.moveTo(-26, -5.5); g.lineTo(L + 28, -5.5); g.moveTo(-26, 5.5); g.lineTo(L + 28, 5.5); g.stroke();
  if (st.dOn) { g.fillStyle = "#8fc8ee"; for (let k = 0; k < 7; k++) { const s = 24 + ((t * 85 + k * (L - 40) / 7) % (L - 40)); g.beginPath(); g.arc(s, 0, 2.6, 0, 7); g.fill(); } }
  g.fillStyle = STOP; g.fillRect(14, -19, 12, 38); g.fillRect(L - 26, -19, 12, 38);
  for (const s of [64, L - 64]) { const up = s === 64; g.fillStyle = "#eaf4fc"; g.strokeStyle = NAVY; g.lineWidth = 2.6; if (up) { g.fillRect(s - 4.5, -34, 9, 19); g.strokeRect(s - 4.5, -34, 9, 19); } else { g.fillRect(s - 4.5, 15, 9, 19); g.strokeRect(s - 4.5, 15, 9, 19); } }
  g.restore();
  // ống dẫn xuống bình hứng
  const e0 = cdPt(L + 28, 0); tubeStroke([e0, { x: RCV.x, y: e0.y + 4 }, { x: RCV.x, y: 294 }]);
  if (st.dOn) { const ly = RCV.base - 4 - st.dVol * 50; g.fillStyle = "#8fc8ee"; g.strokeStyle = NAVY; g.lineWidth = 1.2; for (let k = 0; k < 3; k++) { const ph = (t * 1.5 + k / 3) % 1; g.beginPath(); g.ellipse(RCV.x, 298 + ph * Math.max(4, ly - 302), 2.6, 4.2, 0, 0, 7); g.fill(); g.stroke(); } }
  // chú thích nước ra / nước vào
  g.fillStyle = NAVY; g.font = `bold 15px ${FONT}`; g.textAlign = "center";
  const po = cdPt(64, -34), pi = cdPt(L - 64, 34);
  g.fillText("Nước ra", po.x - 4, po.y - 12); arrowTo(po.x + 36, po.y - 4, po.x + 36, po.y - 24);
  g.fillText("Nước vào", pi.x + 6, pi.y + 22); arrowTo(pi.x - 36, pi.y + 22, pi.x - 36, pi.y + 2);
}
function drawDistFront(st, t) {
  const a = ease(st.asm); if (a < .01) return;
  const v = VS[DIST_V], x = v.x, top = v.base - v.geo.h, ty = (temp) => 250 - 1.7 * clamp(temp, 0, 100), off = -(1 - a) * 46;
  g.save(); g.globalAlpha = a; g.translate(0, off); g.lineJoin = "round"; g.lineCap = "round";
  // ống nối sang ống sinh hàn
  const e0 = cdPt(-26, 0); tubeStroke([{ x: x + 12, y: 168 }, { x: e0.x - 12, y: e0.y + 2 }, e0]);
  // nhiệt kế
  g.fillStyle = "#fff"; g.strokeStyle = NAVY; g.lineWidth = 2.8; rrect(x - 5, 68, 10, 188, 5); g.fill(); g.stroke();
  g.fillStyle = "#e23b3b"; g.beginPath(); g.arc(x, 258, 8.5, 0, 7); g.fill(); g.strokeStyle = NAVY; g.stroke();
  g.fillStyle = "#e23b3b"; const my = ty(st.temp); g.fillRect(x - 2.2, my, 4.4, 258 - my);
  g.strokeStyle = NAVY; g.lineWidth = 1.6; for (let k = 0; k <= 5; k++) { const yy = ty(k * 20); g.beginPath(); g.moveTo(x + 5, yy); g.lineTo(x + (k % 2 ? 9 : 12), yy); g.stroke(); }
  // nút cao su
  g.fillStyle = STOP; g.beginPath(); g.moveTo(x - 17, 132); g.lineTo(x + 17, 132); g.lineTo(x + 13, 160); g.lineTo(x - 13, 160); g.closePath(); g.fill();
  g.restore();
  // khung phóng to nhiệt độ
  g.globalAlpha = a; const cx = 396, cy = 62, r = 44, tgx = x, tgy = my + off;
  const ang0 = Math.atan2(tgy - cy, tgx - cx); g.strokeStyle = NAVY; g.lineWidth = 1.6;
  for (const d of [-.5, .5]) { g.beginPath(); g.moveTo(cx + r * Math.cos(ang0 + d), cy + r * Math.sin(ang0 + d)); g.lineTo(tgx - 5, tgy); g.stroke(); }
  g.fillStyle = "#fff"; g.strokeStyle = NAVY; g.lineWidth = 3.5; g.beginPath(); g.arc(cx, cy, r, 0, 7); g.fill(); g.stroke();
  g.fillStyle = NAVY; g.font = `bold 28px ${FONT}`; g.textAlign = "center"; g.fillText(Math.round(st.temp) + "°C", cx, cy + 10); g.globalAlpha = 1;
  // nhãn bình hứng
  if (st.rcv.layers) { let y = RCV.base - 4; let prev = 1e9; st.rcv.layers.forEach(l => { const h = l.vol * 80, mid = y - h / 2, ly = Math.min(mid, prev - 20); y -= h; prev = ly; g.fillStyle = NAVY; g.font = `bold 14px ${FONT}`; g.textAlign = "left"; g.fillText(sub(String(l.chat).slice(0, 26)), RCV.x + 66, ly + 5); arrowTo(RCV.x + 60, ly, RCV.x + 30, mid); }); }
  else if (st.dVol > .06) { const ly = Math.min(RCV.base - 4 - st.dVol * 50 + 10, RCV.base - 16); g.fillStyle = NAVY; g.font = `bold 14px ${FONT}`; g.textAlign = "left"; g.fillText(sub(DIST.san_pham || "Sản phẩm"), RCV.x + 82, ly + 5); arrowTo(RCV.x + 76, ly, RCV.x + 30, ly); }
}
// nhãn có mũi tên chỉ vào chất trong dụng cụ
function labelBlock(lines, v, st) {
  const G = v.geo, sy = surfaceY(v, Math.max(st.vol, .1)), my = clamp((sy + v.base) / 2, v.base - G.h + 30, v.base - 18);
  g.font = `bold 14px ${FONT}`; const mw = Math.max(...lines.map(s => g.measureText(s).width));
  let dir = 1, tx = v.x + G.w / 2 + 40; if (tx + mw > W - 12) { dir = -1; tx = v.x - G.w / 2 - 40; }
  g.fillStyle = NAVY; g.textAlign = dir > 0 ? "left" : "right";
  lines.forEach((s, i) => g.fillText(s, tx, my + 5 - (lines.length - 1) * 9 + i * 18));
  arrowTo(tx - dir * 8, my, v.x + dir * Math.max(10, halfW(v, my) - 12), my);
}
function drawSplint(st, t) { if (TEACH_ON) { if (POSE && POSE.splint) drawSplintFx(POSE.splint, t); return; } drawSplintOld(st, t); }
function drawSplintOld(st, t) {
  if (!st.splint) return; const p = st.splint.p, kq = st.splint.kq, jx = 650, top = 232;
  const mv = ease(clamp(p / .55)), x = lerp(860, jx + 6, mv), y = lerp(120, top - 20, mv);
  g.save(); g.translate(x, y); g.rotate(.55); g.fillStyle = "#c9a36a"; g.fillRect(-4, -110, 8, 110); g.restore();
  const tipx = x + Math.sin(.55) * 0, tipy = y;
  const lit = kq !== "tat" ? 1 : clamp(1 - (p - .6) * 3);
  if (p > .5 && kq === "bung_chay") { const r = 8 + (p - .5) * 60; const gr = g.createRadialGradient(tipx, tipy, 2, tipx, tipy, r); gr.addColorStop(0, "rgba(255,255,200,1)"); gr.addColorStop(.4, "rgba(255,190,60,.9)"); gr.addColorStop(1, "rgba(255,120,0,0)"); g.fillStyle = gr; g.beginPath(); g.arc(tipx, tipy, r, 0, 7); g.fill(); }
  else if (p > .75 && kq === "no_nho") { const r = (p - .75) * 160; g.strokeStyle = `rgba(255,230,120,${1 - (p - .75) * 3})`; g.lineWidth = 4; g.beginPath(); g.arc(tipx, tipy, r, 0, 7); g.stroke(); g.fillStyle = "rgba(255,240,180,.9)"; g.font = `bold 22px ${FONT}`; g.textAlign = "center"; g.fillText("pop!", tipx, tipy - r - 8); }
  else { g.fillStyle = `rgba(255,${90 + lit * 50},30,${.5 + .5 * lit})`; g.beginPath(); g.arc(tipx, tipy, 5, 0, 7); g.fill(); }
}
function wrap(text, maxW, font) { g.font = font; const words = String(text || "").split(/\s+/), lines = []; let cur = ""; words.forEach(w => { const tt = cur ? cur + " " + w : w; if (g.measureText(tt).width > maxW && cur) { lines.push(cur); cur = w; } else cur = tt; }); if (cur) lines.push(cur); return lines; }
function rrect(x, y, w, h, r) { g.beginPath(); g.moveTo(x + r, y); g.arcTo(x + w, y, x + w, y + h, r); g.arcTo(x + w, y + h, x, y + h, r); g.arcTo(x, y + h, x, y, r); g.arcTo(x, y, x + w, y, r); g.closePath(); }
function curStep(t) { for (let i = 0; i < steps.length; i++) if (t < steps[i].t1) return i; return steps.length - 1; }
let LAMP_ON = false;
const mW = (s) => g.measureText(s).width;
function drawMol(s, x, y, fs, draw) {   // công thức cấu tạo: "C(=O)" vẽ O nối đôi ngay dưới C
  g.font = `bold ${fs}px ${FONT}`; const parts = s.split("C(=O)"); let cx = x;
  parts.forEach((p, i) => {
    const txt = sub(p); if (txt) { if (draw) { g.textAlign = "left"; g.fillText(txt, cx, y); } cx += mW(txt); }
    if (i < parts.length - 1) {
      const cw = mW("C");
      if (draw) { g.textAlign = "left"; g.fillText("C", cx, y); const mx = cx + cw / 2; g.strokeStyle = NAVY; g.lineWidth = 2.4; g.lineCap = "butt"; g.beginPath(); g.moveTo(mx - 3, y + 5); g.lineTo(mx - 3, y + fs * .66); g.moveTo(mx + 3, y + 5); g.lineTo(mx + 3, y + fs * .66); g.stroke(); g.textAlign = "center"; g.fillText("O", mx, y + fs * 1.45); g.textAlign = "left"; }
      cx += cw;
    }
  });
  return cx - x;
}
function eqLayout(fs) {
  const ct = D.ct, items = [], side = (arr) => arr.forEach((m, i) => { if (i) items.push({ k: "op" }); items.push({ k: "mol", s: m }); });
  side(ct.trai); items.push({ k: "arrow" }); side(ct.phai);
  const gap = fs * .55; g.font = `bold ${fs}px ${FONT}`;
  items.forEach(it => { it.w = it.k === "mol" ? drawMol(it.s, 0, 0, fs, false) : it.k === "op" ? mW("+") : fs * 3.8; });
  return { items, gap, total: items.reduce((a, it) => a + it.w, 0) + gap * (items.length - 1) };
}
function drawEquation() {
  const ct = D.ct; g.fillStyle = NAVY; g.strokeStyle = NAVY;
  if (ct && ct.trai && ct.phai) {
    let fs = 27, L = eqLayout(fs); if (L.total > W - 50) { fs = Math.floor(fs * (W - 50) / L.total); L = eqLayout(fs); }
    const y = 572, ai = L.items.findIndex(z => z.k === "arrow"); let x = (W - L.total) / 2, noteX = null;
    L.items.forEach((it, i) => {
      if (it.k === "mol") { if (noteX === null && i > ai) noteX = x + it.w / 2; drawMol(it.s, x, y, fs, true); }
      else if (it.k === "op") { g.font = `bold ${fs}px ${FONT}`; g.textAlign = "left"; g.fillText("+", x, y); }
      else {
        const a0 = x + 4, a1 = x + it.w - 4, yc = y - fs * .32, rev = ct.mui_ten !== "thuan";
        const arr = (xa, xb, yy) => { g.beginPath(); g.moveTo(xa, yy); g.lineTo(xb, yy); g.stroke(); const d = xb > xa ? -1 : 1; g.beginPath(); g.moveTo(xb + d * 8, yy - 4.5); g.lineTo(xb, yy); g.lineTo(xb + d * 8, yy + 4.5); g.stroke(); };
        g.lineWidth = 2.4; g.lineCap = "round"; g.lineJoin = "round"; arr(a0, a1, yc - (rev ? 5 : 0)); if (rev) arr(a1, a0, yc + 5);
        g.font = `bold ${Math.max(13, Math.round(fs * .52))}px ${FONT}`; g.textAlign = "center";
        if (ct.tren) g.fillText(sub(ct.tren), x + it.w / 2, yc - 14); if (ct.duoi) g.fillText(sub(ct.duoi), x + it.w / 2, yc + 28);
      }
      x += it.w + L.gap;
    });
    if (ct.ghi_chu && noteX !== null) { g.font = `bold 14px ${FONT}`; g.textAlign = "center"; g.fillText(sub(ct.ghi_chu), noteX, y + fs * 1.45 + 24); }
  } else if (D.phuong_trinh) {
    let fs = 28; const s = sub(D.phuong_trinh); g.font = `bold ${fs}px ${FONT}`; while (fs > 14 && mW(s) > W - 60) { fs--; g.font = `bold ${fs}px ${FONT}`; }
    g.textAlign = "center"; g.fillText(s, W / 2, 602);
  }
}
function drawTitle() {
  let fs = 28; const s = sub(D.ten || "Mô phỏng thí nghiệm"); g.font = `bold ${fs}px ${FONT}`; while (fs > 15 && mW(s) > W - 50) { fs--; g.font = `bold ${fs}px ${FONT}`; }
  g.fillStyle = NAVY; g.textAlign = "center"; g.fillText(s, W / 2, 668);
}
function drawHud(t) {
  const si = curStep(t), s = steps[si], n = steps.length - 1;
  drawEquation(); drawTitle();
  if (s.end) return;
  const x = 20, y = 432, w = W - 40, h = 96;
  g.save(); g.shadowColor = "rgba(26,43,107,.13)"; g.shadowBlur = 14; g.shadowOffsetY = 3; g.fillStyle = "#f3f6fd"; rrect(x, y, w, h, 14); g.fill(); g.restore();
  g.strokeStyle = "#cdd8f2"; g.lineWidth = 1.5; rrect(x, y, w, h, 14); g.stroke();
  g.fillStyle = BLUE; g.textAlign = "left"; g.font = `bold 16px ${FONT}`; g.fillText(`Bước ${si + 1}/${n}  ·  ${s.tieu_de || ""}`, x + 16, y + 26);
  if (LAMP_ON) { g.fillStyle = "#e8780c"; g.textAlign = "right"; g.font = `bold 13px ${FONT}`; g.fillText("🔥 Đang đun nóng", x + w - 16, y + 25); g.textAlign = "left"; }
  const lines = wrap(s.mo_ta, w - 32, `16px ${FONT}`).slice(0, 3); g.fillStyle = NAVY; g.font = `16px ${FONT}`; lines.forEach((l, i) => g.fillText(l, x + 16, y + 50 + i * 21));
  g.fillStyle = "#dbe4f8"; g.fillRect(x, y + h + 4, w, 3); g.fillStyle = BLUE; g.fillRect(x, y + h + 4, w * clamp((t - s.t0) / (s.t1 - s.t0)), 3);
}
function drawEnd(t) {
  const p = clamp((t - endCard.t0) / 1.2); g.globalAlpha = p; g.fillStyle = "#fff"; g.fillRect(0, 0, W, 530);
  const ph = (D.hien_tuong || []).slice(0, 5).map(h => wrap("• " + h, W - 150, `18px ${FONT}`).slice(0, 2));
  const gt = D.giai_thich ? wrap(D.giai_thich, W - 150, `17px ${FONT}`).slice(0, 4) : [];
  const hh = 30 + ph.reduce((a, l) => a + l.length * 27 + 6, 0) + (gt.length ? 44 + gt.length * 25 : 0), H0 = 70 + hh;
  let y = Math.max(60, (530 - H0) / 2) + 20;
  g.textAlign = "center"; g.fillStyle = BLUE; g.font = `bold 24px ${FONT}`; g.fillText("KẾT LUẬN", W / 2, y);
  g.fillStyle = "#cdd8f2"; g.fillRect(W / 2 - 40, y + 12, 80, 3); y += 60;
  g.textAlign = "left"; g.fillStyle = BLUE; g.font = `bold 19px ${FONT}`; g.fillText("Hiện tượng quan sát được:", 70, y); y += 32;
  g.fillStyle = NAVY; g.font = `18px ${FONT}`;
  ph.forEach(ls => { ls.forEach((l, i) => { g.fillText((i ? "   " : "") + l, 70, y); y += 27; }); y += 6; });
  if (gt.length) { g.fillStyle = BLUE; g.font = `bold 19px ${FONT}`; y += 14; g.fillText("Giải thích:", 70, y); y += 30; g.fillStyle = NAVY; g.font = `17px ${FONT}`; gt.forEach(l => { g.fillText(l, 70, y); y += 25; }); }
  g.globalAlpha = 1;
}

// ---------- cô giáo làm thí nghiệm ----------
// Cô đứng sau bàn thí nghiệm, tự đi đến từng dụng cụ, tay làm đúng thao tác, mắt nhìn theo thí nghiệm, miệng cử động theo giọng đọc.
let TEACH_ON = true, POSE = null, mouthOpen = 0;
const C_SK = "#f2c8a2", C_SKD = "#d4a07a", C_HAIR = "#2a1c1e", C_COAT = "#f5f8ff", C_COATD = "#9db0e0", C_GL = "#29e6d4", C_GLD = "#34baad";
const ARM1 = 106, ARM2 = 106, SH_Y = 172, BENCH = 398, SH_W = 50;
const MANUAL = { them_long: 1, them_ran: 1, dun_nong: 1, que_dom: 1, thu_khi: 1 };
const JAR = GAS ? { x: 650, top: 232, bot: 372 } : null;   // ống thu khí (khớp với drawGasKit)
const JAR_ST = 775, LIFT_PX = 118;
const lampX = () => lampV >= 0 ? VS[lampV].x : (VS[0] ? VS[0].x : 480);
const rotOf = (u) => Math.atan2(u.x, -u.y);                 // góc xoay để trục "lên" của dụng cụ trùng hướng u
const along = (p, u, d) => ({ x: p.x + u.x * d, y: p.y + u.y * d });
const tiltFor = (len, tipY) => Math.acos(clamp((tipY - 56) / len, .3, .96));   // nghiêng dụng cụ để tay/bầu cao su không chạm thanh tiêu đề
const unit = (x, y) => { const d = Math.hypot(x, y) || 1; return { x: x / d, y: y / d }; };

// các pha của một thao tác (giây): A = đưa tay tới, R = rút tay về; Le = thời lượng thao tác thực sự
function phs(e) {
  const L = e.t1 - e.t0, Le = e.loai === "dun_nong" ? Math.min(L, 3.4) : e.loai === "them_ran" ? Math.min(L, 4.4) : e.loai === "que_dom" ? Math.min(L, 7) : L;
  return { L: Le, A: Math.min(1.1, Le * .32), R: Math.min(1, Le * .3) };
}
function relT(e) { const q = phs(e); return q.A + Math.min(.55, Math.max(.15, (q.L - q.A - q.R) * .4)); }   // lúc buông chất rắn
function dripP(e, t) { const q = phs(e), s = q.A + .15, f = Math.max(s + .3, q.L - q.R - .1); return clamp((t - e.t0 - s) / (f - s)); }
function splintInfo(e, t) {
  const q = phs(e), el = Math.max(0, t - e.t0), L = q.L, A = q.A, R = q.R, jx = JAR ? JAR.x : 650;
  const hitT = A + .45, endT = L - R;
  const lift = ease(clamp(el / A)) * (1 - ease(clamp((el - endT) / R)));
  const mouthY = (JAR ? JAR.bot : 372) + 8 - LIFT_PX * lift;
  const t0p = { x: JAR_ST - 20, y: 318 }, t1p = { x: jx + 4, y: mouthY + 14 };
  const s1 = ease(clamp((el - .25) / Math.max(.3, hitT - .25))), s2 = ease(clamp((el - endT) / (R * .75))), qq = s1 * (1 - s2);
  const tip = { x: lerp(t0p.x, t1p.x, qq), y: lerp(t0p.y, t1p.y, qq) - Math.sin(Math.PI * qq) * 26 };
  return { tip, lift, eh: el - hitT, hit: el >= hitT, vis: el <= L + .05, qq };
}

// ---------- đường đi của cô ----------
function stationX(e) {
  if (e.loai === "que_dom" || e.loai === "thu_khi") return JAR_ST;
  const vi = e.loai === "dun_nong" && lampV >= 0 ? lampV : vIndex(e.dung_cu), v = VS[vi] || { x: 480 };
  let x = v.x - (e.loai === "dun_nong" ? 108 : 125); if (x < 100) x = v.x + (e.loai === "dun_nong" ? 108 : 125);
  return clamp(x, 100, 860);
}
function targetX(e) { return (e.loai === "que_dom" || e.loai === "thu_khi") ? (JAR ? JAR.x : 650) : e.loai === "dun_nong" ? lampX() : (VS[vIndex(e.dung_cu)] || { x: 480 }).x; }
const TASKS = events.filter(e => MANUAL[e.loai] && e.dung_cu !== "hung").map(e => ({ e, x: stationX(e), t0: e.t0, t1: e.t1 })).sort((a, b) => a.t0 - b.t0);
const HOME = TASKS.length ? Math.max(-70, TASKS[0].x - 330) : clamp((VS[0] ? VS[0].x : 480) - 125, 100, 860);
const WALK = [];
(function () {
  let px = HOME, pend = 0;
  TASKS.forEach(k => {
    const need = clamp(Math.abs(k.x - px) / 280, .5, 2.2), b = k.t0 - .1; let a = Math.max(pend, b - need);
    if (b - a < .3) a = Math.max(0, b - .3);
    WALK.push({ a, b, x0: px, x1: k.x, task: k }); px = k.x; pend = k.t1;
  });
})();
function teacherPos(t) {
  let x = HOME, walking = false, dist = 0, task = null;
  for (let i = 0; i < WALK.length; i++) {
    const w = WALK[i];
    if (t >= w.b) { x = w.x1; continue; }
    if (t > w.a && Math.abs(w.x1 - w.x0) > 2) { const q = ease(clamp((t - w.a) / (w.b - w.a))); x = lerp(w.x0, w.x1, q); walking = q > .001 && q < .999; dist = Math.abs(x - w.x0); task = w.task; }
    else x = w.x0;
    break;
  }
  return { x, walking, dist, task };
}
function activeTask(t) { let best = null; for (const k of TASKS) if (t >= k.t0 - .05 && t <= k.t1 + .1) best = k; return best; }
function lastTask(t) { let best = null; for (const k of TASKS) if (k.t0 - .6 <= t) best = k; return best || TASKS[0] || null; }
function focusPt(t) {
  let e = null; for (const x of events) if (x.t0 <= t + .05 && (!e || x.t0 >= e.t0)) e = x;
  if (!e) e = events[0]; if (!e) return { x: 480, y: 250 };
  if (e.dung_cu === "hung") return { x: RCV.x, y: 310 };
  if (e.loai === "que_dom" || e.loai === "thu_khi") return { x: JAR ? JAR.x : 650, y: 300 };
  if (e.loai === "dun_nong") return { x: lampX(), y: 352 };
  if (e.loai === "chung_cat") return { x: RCV.x - 80, y: 250 };
  if (e.loai === "lap_chung_cat") return { x: lampX(), y: 150 };
  const v = VS[vIndex(e.dung_cu)] || VS[0]; return { x: v.x, y: v.base - v.geo.h * .45 };
}

// ---------- tay: tính khớp khuỷu ----------
function ik(sx, sy, hx, hy, outS, cx) {
  const dx = hx - sx, dy = hy - sy, d = Math.hypot(dx, dy) || 1, dd = Math.min(d, ARM1 + ARM2 - 1.5), ux = dx / d, uy = dy / d;
  const a = (ARM1 * ARM1 - ARM2 * ARM2 + dd * dd) / (2 * dd), h = Math.sqrt(Math.max(0, ARM1 * ARM1 - a * a));
  const bx = sx + ux * a, by = sy + uy * a, c1 = { x: bx - uy * h, y: by + ux * h }, c2 = { x: bx + uy * h, y: by - ux * h };
  const score = c => (c.y - (sy + hy) / 2) + .7 * outS * (c.x - (sx + hx) / 2);   // khuỷu hướng xuống và ra ngoài
  const el = score(c1) >= score(c2) ? c1 : c2;
  return { sx, sy, ex: el.x, ey: el.y, hx: sx + ux * dd, hy: sy + uy * dd };
}

// ---------- tư thế tại thời điểm t ----------
function teacherPose(t, ta) {
  const P = teacherPos(t), k = activeTask(t), lk = k || P.task || lastTask(t);
  const cx0 = P.x, dir = lk ? (targetX(lk.e) >= lk.x ? 1 : -1) : 1;
  const ph = P.dist / 24, sw = P.walking ? Math.sin(ph) : 0, bob = P.walking ? Math.abs(Math.sin(ph)) * 3.2 : 0;
  const cx = cx0 + Math.sin(ta * 1.3) * (P.walking ? 0 : 1.2);
  const rest = { n: { x: cx + dir * 64 + sw * 12 * dir, y: 378 - sw * 8 }, f: { x: cx - dir * 64 - sw * 12 * dir, y: 378 + sw * 8 } };
  const out = { cx, dir, walking: P.walking, tools: [], drip: null, busyV: -1, splint: null, hn: rest.n, hf: rest.f, look: null, bob };
  if (k) {
    const e = k.e, q = phs(e), L = q.L, A = q.A, R = q.R, el = clamp(t - e.t0, 0, L + .3);
    const bl = ease(clamp(el / .45)) * (1 - ease(clamp((el - (L - .45)) / .45)));
    const ap = ease(clamp(el / A)), rt = ease(clamp((el - (L - R)) / R)), qq = ap * (1 - rt);
    const arc = (a, b, h) => ({ x: lerp(a.x, b.x, qq), y: lerp(a.y, b.y, qq) - Math.sin(Math.PI * qq) * h });
    if (e.loai === "them_long") {
      const vi = vIndex(e.dung_cu), v = VS[vi], top = v.base - v.geo.h, bx = cx - dir * 30, by = 270;
      const tip0 = { x: bx, y: by - 40 }, tip1 = { x: v.x, y: top - 18 }, tip = arc(tip0, tip1, 30);
      if (qq > .999) tip.y += Math.sin(el * 2.3) * 1.2;
      const al = Math.max(.3, tiltFor(98, tip1.y)), u = unit(-dir * Math.sin(al), -Math.cos(al)), grip = along(tip, u, 42), dp = dripP(e, t);
      const dripping = qq > .98 && el > A + .15 && el < L - R - .05;
      out.tools.push({ k: "bottle", x: bx, y: by, col: e.mau, label: e.chat || "", a: bl });
      out.tools.push({ k: "dropper", tip, u, fill: .95 - .8 * dp, col: e.mau, sq: dripping ? .5 + .5 * Math.cos(t * 1.6 * 6.2832) : 0, a: bl });
      out.hn = { x: lerp(rest.n.x, grip.x, bl), y: lerp(rest.n.y, grip.y, bl) }; out.hf = { x: lerp(rest.f.x, bx, bl), y: lerp(rest.f.y, by + 15, bl) };
      if (dripping) out.drip = { vi, x: tip.x, y: tip.y, c: hex2(e.mau || "#d9ebf4") };
      out.busyV = vi; out.look = { x: tip.x, y: tip.y + 20 };
    } else if (e.loai === "them_ran") {
      const vi = vIndex(e.dung_cu), v = VS[vi], top = v.base - v.geo.h, kind = e.kieu || "vien", tr = relT(e);
      const tip0 = { x: cx + dir * 44, y: 282 }, tip1 = { x: v.x, y: top - 34 }, tip = arc(tip0, tip1, 28);
      const pour = kind === "bot" ? ease(clamp((el - A) / Math.max(.25, tr - A))) * (1 - rt) : 0, al = Math.max(.4, tiltFor(82, tip1.y));
      const u = unit(-dir * (Math.sin(al) + pour * .75), -Math.cos(al) * (1 - pour * .6)), grip = along(tip, u, 44);
      out.tools.push({ k: kind === "bot" ? "spoon" : "tweezers", tip, u, kind, col: e.mau || "#b0bfbe", carry: el < tr, gap: ease(clamp((el - tr) / .3)), a: bl });
      out.hn = { x: lerp(rest.n.x, grip.x, bl), y: lerp(rest.n.y, grip.y, bl) };
      out.busyV = vi; out.look = { x: tip.x, y: tip.y + 14 };
    } else if (e.loai === "dun_nong") {
      const lx = lampX(), wick = { x: lx - 3, y: 366 };
      if (e.bat) {
        const tip0 = { x: cx + dir * 46, y: 330 }, tip = arc(tip0, wick, 22), u = unit(-dir * .82, .57), grip = along(tip, u, 30);
        out.tools.push({ k: "match", tip, u, lit: el > A * .55 && el < A + .9, a: bl });
        out.hn = { x: lerp(rest.n.x, grip.x, bl), y: lerp(rest.n.y, grip.y, bl) }; out.look = { x: tip.x, y: tip.y - 8 };
      } else {
        const c0 = { x: cx + dir * 46, y: 318 }, c1 = { x: lx, y: 357 }, cp = arc(c0, c1, 24), done = el >= A + .2;
        const capPos = done ? c1 : cp, grip = { x: capPos.x - dir * 21, y: capPos.y - 2 };
        if (!done) out.tools.push({ k: "cap", x: capPos.x, y: capPos.y, a: bl });
        out.hn = { x: lerp(rest.n.x, grip.x, bl), y: lerp(rest.n.y, grip.y, bl) }; out.look = { x: capPos.x, y: capPos.y - 6 };
      }
    } else if (e.loai === "que_dom") {
      const si = splintInfo(e, t), jx = JAR ? JAR.x : 650, jm = ((JAR ? JAR.top : 232) + (JAR ? JAR.bot : 372)) / 2 - LIFT_PX * si.lift;
      const u = unit(-dir * .82, .57), grip = along(si.tip, u, 58), gj = { x: jx + 37, y: jm + 12 };
      out.tools.push({ k: "splint", tip: si.tip, u, a: bl });
      out.hn = { x: lerp(rest.n.x, gj.x, bl), y: lerp(rest.n.y, gj.y, bl) }; out.hf = { x: lerp(rest.f.x, grip.x, bl), y: lerp(rest.f.y, grip.y, bl) };
      out.splint = { tip: si.tip, kq: e.ket_qua || "bung_chay", eh: si.eh, a: bl }; out.look = { x: si.tip.x, y: si.tip.y };
    } else if (e.loai === "thu_khi") {
      const gj = { x: (JAR ? JAR.x : 650) + 37, y: 296 };
      out.hn = { x: lerp(rest.n.x, gj.x, bl), y: lerp(rest.n.y, gj.y, bl) }; out.look = { x: gj.x - 30, y: 270 };
    }
  }
  // ánh nhìn: vào đầu dụng cụ đang cầm; nếu không làm gì thì nhìn vào chỗ đang xảy ra hiện tượng
  if (!out.look) { const tg = P.walking && P.task ? { x: targetX(P.task.e), y: 280 } : focusPt(t); out.look = tg; }
  const hy = Math.max(out.hn.y, out.hf.y), lean = 22 * clamp((hy - 380) / 22, 0, 1);
  out.sy = SH_Y + lean + Math.sin(ta * 1.8) * 1 + bob;
  const aN = ik(cx + dir * SH_W, out.sy, out.hn.x, out.hn.y, dir, cx), aF = ik(cx - dir * SH_W, out.sy, out.hf.x, out.hf.y, -dir, cx);
  out.aN = aN; out.aF = aF;
  return out;
}

// ---------- vẽ cô giáo (phần thân, sau dụng cụ thủy tinh) ----------
function drawSleeve(a) {
  g.lineCap = "round"; g.lineJoin = "round";
  [[C_COATD, 26], [C_COAT, 22]].forEach(([c, w]) => { g.strokeStyle = c; g.lineWidth = w; g.beginPath(); g.moveTo(a.sx, a.sy); g.lineTo(a.ex, a.ey); g.lineTo(a.hx, a.hy); g.stroke(); });
  g.strokeStyle = "#b9c8ec"; g.lineWidth = 3; g.beginPath(); const ux = a.hx - a.ex, uy = a.hy - a.ey, d = Math.hypot(ux, uy) || 1;   // viền tay áo
  g.moveTo(a.hx - ux / d * 9 - uy / d * 10, a.hy - uy / d * 9 + ux / d * 10); g.lineTo(a.hx - ux / d * 9 + uy / d * 10, a.hy - uy / d * 9 - ux / d * 10); g.stroke();
}
function drawTeacherBack(P, ta) {
  const cx = P.cx, sy = P.sy, blink = (ta * 1000) % 3400 < 130;
  g.save(); g.beginPath(); g.rect(0, 0, W, BENCH); g.clip();
  // thân áo blouse
  const gr = g.createLinearGradient(cx - 64, 0, cx + 64, 0); gr.addColorStop(0, "#dde6f8"); gr.addColorStop(.5, "#ffffff"); gr.addColorStop(1, "#d4e0f6");
  g.fillStyle = gr; g.strokeStyle = C_COATD; g.lineWidth = 2.5; g.beginPath();
  g.moveTo(cx - 22, sy - 16); g.bezierCurveTo(cx - 44, sy - 12, cx - 66, sy - 6, cx - 66, sy + 26); g.lineTo(cx - 70, BENCH + 6); g.lineTo(cx + 70, BENCH + 6); g.lineTo(cx + 66, sy + 26);
  g.bezierCurveTo(cx + 66, sy - 6, cx + 44, sy - 12, cx + 22, sy - 16); g.closePath(); g.fill(); g.stroke();
  g.fillStyle = "#27d4cb"; g.beginPath(); g.moveTo(cx - 21, sy - 15); g.lineTo(cx, sy + 44); g.lineTo(cx + 21, sy - 15); g.closePath(); g.fill();      // áo trong
  g.fillStyle = C_SK; g.fillRect(cx - 10, sy - 38, 20, 26); g.fillStyle = "rgba(0,0,0,.10)"; g.fillRect(cx - 10, sy - 18, 20, 5);                    // cổ
  g.fillStyle = C_SK; g.beginPath(); g.moveTo(cx - 12, sy - 14); g.lineTo(cx, sy + 14); g.lineTo(cx + 12, sy - 14); g.closePath(); g.fill();
  g.strokeStyle = C_COATD; g.lineWidth = 2.2; g.beginPath(); g.moveTo(cx - 24, sy - 15); g.lineTo(cx - 4, sy + 52); g.moveTo(cx + 24, sy - 15); g.lineTo(cx + 4, sy + 52); g.moveTo(cx, sy + 52); g.lineTo(cx, BENCH + 6); g.stroke();
  g.fillStyle = "#bee8e8"; for (let i = 0; i < 3; i++) { g.beginPath(); g.arc(cx + 3, sy + 90 + i * 52, 3, 0, 7); g.fill(); }
  g.strokeStyle = C_COATD; g.lineWidth = 2; rrect(cx + 24, sy + 100, 32, 34, 5); g.stroke(); g.fillStyle = "#2a6fe0"; g.fillRect(cx + 33, sy + 94, 3.5, 16); g.fillStyle = "#5ba6e4"; g.fillRect(cx + 40, sy + 96, 3.5, 14);   // túi và bút
  // tay áo
  drawSleeve(P.aF); drawSleeve(P.aN);
  // đầu
  const lk = P.look, hx0 = cx, hy0 = sy - 60 + Math.sin(ta * 7) * mouthOpen * 1.3, ddx = lk.x - hx0, ddy = lk.y - hy0;
  const turn = clamp(ddx / 90, -1, 1), gx = clamp(ddx / 110, -1, 1), gy = clamp(ddy / 130, -1, 1), tilt = clamp(ddx / 700, -.08, .08) - clamp(ddy / 2500, -.03, .03) * 0;
  const hx = hx0 + turn * 3, hy = hy0;
  g.save(); g.translate(hx, hy + 34); g.rotate(tilt); g.translate(-hx, -(hy + 34));
  g.fillStyle = C_HAIR; g.beginPath(); g.ellipse(hx, hy - 4, 37, 39, 0, 0, 7); g.fill();                                                               // tóc sau
  g.beginPath(); g.arc(hx + turn * 2, hy - 42, 15, 0, 7); g.fill(); g.strokeStyle = "#5ba6e4"; g.lineWidth = 3; g.beginPath(); g.arc(hx + turn * 2, hy - 42, 15, 3.5, 5.9); g.stroke();   // búi tóc và dây buộc
  g.fillStyle = C_SK; g.beginPath(); g.arc(hx - 32, hy + 4, 7, 0, 7); g.arc(hx + 32, hy + 4, 7, 0, 7); g.fill();                                         // tai
  g.beginPath(); g.ellipse(hx, hy + 3, 31, 34, 0, 0, 7); g.fill();                                                                                       // mặt
  g.fillStyle = C_HAIR; g.beginPath(); g.moveTo(hx - 33, hy - 2); g.bezierCurveTo(hx - 37, hy - 42, hx + 37, hy - 42, hx + 33, hy - 2);
  g.bezierCurveTo(hx + 24, hy - 24, hx - 4, hy - 27, hx - 33, hy - 2); g.fill();                                                                         // tóc mái
  const ey = hy - 1, fx = turn * 4;
  g.strokeStyle = "#197172"; g.lineWidth = 6; g.lineCap = "butt"; g.beginPath(); g.moveTo(hx - 34, ey); g.lineTo(hx + 34, ey); g.stroke();             // dây kính
  for (const s of [-1, 1]) {                                                                                                                              // mắt
    const ex = hx + s * 14 + fx; g.fillStyle = "#fff"; g.beginPath(); g.ellipse(ex, ey, 7.4, blink ? .9 : 6.4, 0, 0, 7); g.fill();
    if (!blink) { g.fillStyle = "#243137"; g.beginPath(); g.arc(ex + gx * 3.2, ey + gy * 2.4, 3.5, 0, 7); g.fill(); g.fillStyle = "#fff"; g.beginPath(); g.arc(ex + gx * 3.2 + 1.2, ey + gy * 2.4 - 1.2, 1.1, 0, 7); g.fill(); }
    g.strokeStyle = C_HAIR; g.lineWidth = 2.4; g.lineCap = "round"; g.beginPath(); g.moveTo(ex - 7, ey - 15 - mouthOpen * 1.5); g.quadraticCurveTo(ex, ey - 19 - mouthOpen * 1.5, ex + 7, ey - 15.5 - mouthOpen); g.stroke();   // lông mày
  }
  g.fillStyle = "rgba(213,233,243,.28)"; g.strokeStyle = "#1b908f"; g.lineWidth = 3; rrect(hx + fx - 30, ey - 12.5, 29, 25, 9); g.fill(); g.stroke(); rrect(hx + fx + 1, ey - 12.5, 29, 25, 9); g.fill(); g.stroke();   // kính bảo hộ
  g.strokeStyle = "rgba(255,255,255,.8)"; g.lineWidth = 2; g.beginPath(); g.moveTo(hx + fx - 25, ey - 6); g.lineTo(hx + fx - 17, ey - 9); g.moveTo(hx + fx + 6, ey - 6); g.lineTo(hx + fx + 14, ey - 9); g.stroke();
  g.fillStyle = "rgba(240,120,130,.28)"; g.beginPath(); g.ellipse(hx + fx - 21, ey + 17, 6, 3.4, 0, 0, 7); g.ellipse(hx + fx + 21, ey + 17, 6, 3.4, 0, 0, 7); g.fill();   // má
  g.strokeStyle = C_SKD; g.lineWidth = 1.8; g.beginPath(); g.moveTo(hx + fx * .8 - 2, ey + 12); g.quadraticCurveTo(hx + fx * .8 + 2, ey + 17, hx + fx * .8 - 1, ey + 18); g.stroke();   // mũi
  const mx = hx + fx * .9, my = ey + 27, o = mouthOpen;                                                                                                  // miệng
  if (o > .06) { g.fillStyle = "#7d2433"; g.beginPath(); g.ellipse(mx, my + o * 2.5, 6.5 + o * 2.2, 1.6 + o * 7.5, 0, 0, 7); g.fill(); g.strokeStyle = "#c4545e"; g.lineWidth = 1.6; g.stroke(); if (o > .35) { g.fillStyle = "#f6f0f0"; g.fillRect(mx - 4.5, my - o * 2.6 + 1.6, 9, 2.4); } }
  else { g.strokeStyle = "#c4545e"; g.lineWidth = 2.2; g.lineCap = "round"; g.beginPath(); g.moveTo(mx - 7, my - 1); g.quadraticCurveTo(mx, my + 4, mx + 7, my - 1); g.stroke(); }
  g.restore(); g.restore();
}

// ---------- dụng cụ cầm trên tay (vẽ phía trước kính) ----------
function drawBottle(tl) {
  const { x, y } = tl; g.save(); g.globalAlpha = tl.a; const c = mixc(hex2(tl.col || "#d9ebf4"), [110, 140, 200], .22);
  g.fillStyle = "rgba(220,237,245,.6)"; g.strokeStyle = "rgba(86,185,183,.95)"; g.lineWidth = 2; rrect(x - 18, y - 22, 36, 48, 8); g.fill(); g.stroke();
  g.save(); rrect(x - 18, y - 22, 36, 48, 8); g.clip(); g.fillStyle = rgba(c, .92); g.fillRect(x - 20, y - 8, 40, 36); g.restore();
  g.fillStyle = "rgba(220,237,245,.75)"; g.fillRect(x - 8, y - 34, 16, 13); g.strokeRect(x - 8, y - 34, 16, 13);
  g.fillStyle = "#fff"; rrect(x - 15, y - 18, 30, 17, 3); g.fill(); g.fillStyle = "#163240"; g.font = `bold 8px ${FONT}`; g.textAlign = "center"; g.fillText(sub(tl.label).slice(0, 9), x, y - 6);
  g.restore();
}
function drawDropper(tl) {
  g.save(); g.globalAlpha = tl.a; g.translate(tl.tip.x, tl.tip.y); g.rotate(rotOf(tl.u));
  const tube = () => { g.beginPath(); g.moveTo(-1.6, 0); g.lineTo(-4.6, -15); g.lineTo(-4.6, -64); g.lineTo(4.6, -64); g.lineTo(4.6, -15); g.lineTo(1.6, 0); g.closePath(); };
  tube(); g.fillStyle = "rgba(237,246,250,.6)"; g.fill();
  if (tl.fill > .02) { g.save(); tube(); g.clip(); g.fillStyle = rgba(mixc(hex2(tl.col || "#d9ebf4"), [110, 140, 200], .25), .95); g.fillRect(-6, -2 - tl.fill * 60, 12, tl.fill * 60 + 2); g.restore(); }
  tube(); g.strokeStyle = "rgba(81,176,174,.95)"; g.lineWidth = 1.6; g.stroke();
  g.fillStyle = "#1f3b49"; g.fillRect(-6.6, -69, 13.2, 6);
  g.fillStyle = "#c8403a"; g.strokeStyle = "#8f2a27"; g.lineWidth = 1.5; g.beginPath(); g.ellipse(0, -82, 8.4 - tl.sq * 2, 13.5 - tl.sq * 3.6, 0, 0, 7); g.fill(); g.stroke();
  g.fillStyle = "rgba(255,255,255,.38)"; g.beginPath(); g.ellipse(-2.8, -86, 1.8, 5, 0, 0, 7); g.fill();
  g.restore();
}
function drawTweezers(tl) {
  g.save(); g.globalAlpha = tl.a; g.translate(tl.tip.x, tl.tip.y); g.rotate(rotOf(tl.u)); const op = tl.gap * 5;
  g.lineCap = "round"; g.strokeStyle = "#bad0d0"; g.lineWidth = 3.2; g.beginPath(); g.moveTo(-1.5 - op, 0); g.lineTo(-6.5, -74); g.moveTo(1.5 + op, 0); g.lineTo(6.5, -74); g.stroke();
  g.strokeStyle = "#92abab"; g.lineWidth = 1; g.beginPath(); g.moveTo(-1.5 - op, 0); g.lineTo(-6.5, -74); g.moveTo(1.5 + op, 0); g.lineTo(6.5, -74); g.stroke();
  if (tl.carry) { const c = hex2(tl.col); g.fillStyle = rgba(c, 1); g.strokeStyle = rgba(mixc(c, [0, 0, 0], .35), 1); g.lineWidth = 1.3;
    if (tl.kind === "dinh") { rrect(-2.6, 1, 5.2, 46, 2); g.fill(); g.stroke(); g.beginPath(); g.ellipse(0, 1, 5.6, 2.2, 0, 0, 7); g.fill(); g.stroke(); }
    else if (tl.kind === "mieng") { rrect(-10, 1, 20, 5, 1.5); g.fill(); g.stroke(); }
    else { g.beginPath(); g.ellipse(0, 3, 8, 5.2, 0, 0, 7); g.fill(); g.stroke(); } }
  g.restore();
}
function drawSpoon(tl) {
  g.save(); g.globalAlpha = tl.a; g.translate(tl.tip.x, tl.tip.y); g.rotate(rotOf(tl.u));
  g.lineCap = "round"; g.strokeStyle = "#b6cdcc"; g.lineWidth = 3.4; g.beginPath(); g.moveTo(0, -4); g.lineTo(0, -76); g.stroke();
  g.fillStyle = "#cee0df"; g.strokeStyle = "#92abab"; g.lineWidth = 1.2; g.beginPath(); g.ellipse(0, -7, 5.6, 10, 0, 0, 7); g.fill(); g.stroke();
  if (tl.carry) { const c = hex2(tl.col); g.fillStyle = rgba(c, 1); g.beginPath(); g.ellipse(0, -7, 4.4, 8, 0, 0, 7); g.fill(); }
  g.restore();
}
function flameAt(x, y, s, t, blue) {
  const sw = Math.sin(t * 11) * 2 * s, hh = (36 + Math.sin(t * 17) * 3) * s;
  const gl = g.createRadialGradient(x, y - 14 * s, 3, x, y - 14 * s, 46 * s); gl.addColorStop(0, blue ? "rgba(6,216,210,.4)" : "rgba(255,170,60,.38)"); gl.addColorStop(1, "rgba(255,170,60,0)"); g.fillStyle = gl; g.fillRect(x - 50 * s, y - 60 * s, 100 * s, 100 * s);
  const fl = (col, k) => { g.fillStyle = col; g.beginPath(); g.moveTo(x, y); g.bezierCurveTo(x - 13 * k * s, y - 12 * s, x - 8 * k * s, y - hh * k * .6, x + sw, y - hh * k); g.bezierCurveTo(x + 8 * k * s, y - hh * k * .6, x + 13 * k * s, y - 12 * s, x, y); g.fill(); };
  if (blue) { fl("rgba(5,208,204,.7)", 1); fl("rgba(186,218,235,.9)", .6); } else { fl("rgba(255,120,20,.78)", 1); fl("rgba(255,210,70,.92)", .68); fl("rgba(255,250,200,.9)", .32); }
}
function drawMatch(tl, ta) {
  g.save(); g.globalAlpha = tl.a; g.translate(tl.tip.x, tl.tip.y); g.rotate(rotOf(tl.u));
  g.fillStyle = "#d9b27a"; g.fillRect(-1.8, -48, 3.6, 48); g.fillStyle = tl.lit ? "#2f2420" : "#b13a22"; g.beginPath(); g.arc(0, 0, 3.8, 0, 7); g.fill(); g.restore();
  if (tl.lit) { g.save(); g.globalAlpha = tl.a; flameAt(tl.tip.x, tl.tip.y - 2, .5, ta, false); g.restore(); }
}
function capShape(x, y) { g.beginPath(); g.moveTo(x - 12, y + 16); g.lineTo(x - 12, y + 2); g.quadraticCurveTo(x - 12, y - 12, x, y - 12); g.quadraticCurveTo(x + 12, y - 12, x + 12, y + 2); g.lineTo(x + 12, y + 16); g.closePath(); }
function drawCap(tl) {
  g.save(); g.globalAlpha = tl.a; capShape(tl.x, tl.y); g.fillStyle = "rgba(205,229,241,.62)"; g.fill(); g.strokeStyle = "rgba(120,208,204,.98)"; g.lineWidth = 2; g.stroke();
  g.fillStyle = "#c7dbe4"; g.beginPath(); g.arc(tl.x, tl.y - 13, 3.4, 0, 7); g.fill(); g.restore();
}
function drawSplintStick(tl) {
  g.save(); g.globalAlpha = tl.a; g.translate(tl.tip.x, tl.tip.y); g.rotate(rotOf(tl.u));
  g.fillStyle = "#d2a86c"; g.fillRect(-2.6, -98, 5.2, 98); g.fillStyle = "#3a2b20"; g.fillRect(-2.6, -12, 5.2, 12); g.restore();
}
function glove(x, y, dir, grip) {
  g.fillStyle = C_GL; g.strokeStyle = C_GLD; g.lineWidth = 2;
  g.beginPath(); g.ellipse(x, y, 11.5, 10.5, 0, 0, 7); g.fill(); g.stroke();
  g.beginPath(); g.ellipse(x + dir * 9, y - 6, 4.6, 6.2, dir * .5, 0, 7); g.fill(); g.stroke();                       // ngón cái
  if (grip) { g.strokeStyle = "rgba(52,183,172,.7)"; g.lineWidth = 1.5; g.beginPath(); g.moveTo(x - 7, y - 3); g.lineTo(x + 7, y - 3); g.moveTo(x - 7, y + 2); g.lineTo(x + 7, y + 2); g.stroke(); }
}
function drawTeacherFront(P, ta) {
  g.save(); g.beginPath(); g.rect(0, 0, W, BENCH); g.clip();
  P.tools.forEach(tl => { if (tl.a < .02) return; ({ bottle: drawBottle, dropper: drawDropper, tweezers: drawTweezers, spoon: drawSpoon, match: m => drawMatch(m, ta), cap: drawCap, splint: drawSplintStick })[tl.k](tl); });
  const holding = P.tools.some(t => t.a > .3);
  glove(P.aF.hx, P.aF.hy, -P.dir, holding); glove(P.aN.hx, P.aN.hy, P.dir, holding);
  g.restore();
}
// hiệu ứng ở đầu que đóm (tàn đỏ, bùng cháy, nổ nhỏ, tắt)
function drawSplintFx(S, t) {
  const x = S.tip.x, y = S.tip.y, kq = S.kq, eh = S.eh; g.save(); g.globalAlpha = S.a;
  const ember = () => { const r = 9 + Math.sin(t * 9) * 1.2, gr = g.createRadialGradient(x, y, 1, x, y, r); gr.addColorStop(0, "rgba(255,110,40,.95)"); gr.addColorStop(1, "rgba(255,70,20,0)"); g.fillStyle = gr; g.beginPath(); g.arc(x, y, r, 0, 7); g.fill(); g.fillStyle = "#ff7a3a"; g.beginPath(); g.arc(x, y, 2.6, 0, 7); g.fill(); };
  if (kq === "bung_chay") {
    if (eh < .05) ember(); else { const s = .8 + clamp((eh - .05) / .8) * .9, r = 14 + clamp((eh - .05) / .8) * 34, gr = g.createRadialGradient(x, y, 2, x, y, r); gr.addColorStop(0, "rgba(255,255,210,1)"); gr.addColorStop(.4, "rgba(255,190,60,.9)"); gr.addColorStop(1, "rgba(255,120,0,0)"); g.fillStyle = gr; g.beginPath(); g.arc(x, y, r, 0, 7); g.fill(); flameAt(x, y, s, t, false); }
  } else if (kq === "no_nho") {
    if (eh < .12) flameAt(x, y, .7, t, false);
    else { const pp = clamp((eh - .12) / .45);
      if (pp < 1) { g.strokeStyle = `rgba(255,230,120,${1 - pp})`; g.lineWidth = 4; g.beginPath(); g.arc(x, y - 10, pp * 56, 0, 7); g.stroke(); g.fillStyle = `rgba(255,243,190,${1 - pp * .6})`; g.font = `bold 22px ${FONT}`; g.textAlign = "center"; g.fillText("póp!", x, y - 14 - pp * 56); }
      flameAt(x, y, .7, t, true); }
  } else { if (eh < .1) flameAt(x, y, .7, t, false); else { const k2 = clamp((eh - .1) / .5); g.globalAlpha = S.a * (1 - k2); flameAt(x, y, .7 * (1 - k2 * .7), t, false); g.globalAlpha = S.a; if (k2 > .1) { g.fillStyle = "rgba(206,224,224,.5)"; for (let i = 0; i < 4; i++) { g.beginPath(); g.arc(x + Math.sin(t * 3 + i) * 5, y - 12 - ((t * 24 + i * 11) % 36), 2.5 + i * .6, 0, 7); g.fill(); } } ember(); } }
  g.restore();
}
let an = null, anBuf = null;
function updMouth(now) {   // miệng cử động theo biên độ giọng đọc (giọng AI), hoặc nhịp giả khi trình duyệt tự đọc
  if (!playing || !narrOn) { mouthOpen = 0; return; }
  let mt = 0;
  if (narrSrc && an) { an.getByteTimeDomainData(anBuf); let s = 0; for (let i = 0; i < anBuf.length; i++) { const v = (anBuf[i] - 128) / 128; s += v * v; } mt = clamp(Math.sqrt(s / anBuf.length) * 6.5); }
  else if (pending > 0) mt = .25 + .55 * Math.abs(Math.sin(now / 105 + Math.sin(now / 410) * 2));
  mouthOpen += (mt - mouthOpen) * (mt > mouthOpen ? .6 : .35); if (mouthOpen < .03) mouthOpen = 0;
}
let curT = 0;
function render(t, ta) {
  ta = ta === undefined ? t : ta; curT = t; const st = stateAt(t); LAMP_ON = st.lamp; drawBench();
  POSE = TEACH_ON ? teacherPose(t, ta) : null; if (POSE) drawTeacherBack(POSE, ta);
  drawStandsBack();
  if (lampV >= 0) { const v = VS[lampV]; drawLamp(v.x, st.lamp, ta, st.capOn); }
  if (DIST) drawDistBack(st, ta);
  VS.forEach((v, i) => { drawGlass(v, st.vs[i], ta); });
  drawStandsFront(); if (DIST) drawDistFront(st, ta);
  drawGasKit(st, ta); drawSplint(st, ta);
  VS.forEach((v, i) => drawFx(v, st.vs[i], ta));
  VS.forEach((v, i) => {
    g.textAlign = "center"; g.fillStyle = NAVY; g.font = `bold 13px ${FONT}`; g.fillText(v.nhan || v.id, v.x, 417);
    const its = st.vs[i].items.slice(0, 3);
    if (st.vs[i].layers) { if (!(POSE && POSE.busyV === i)) layerLabels(v, st.vs[i]); }
    else if (its.length && !(POSE && POSE.busyV === i)) labelBlock(its.map(s => sub(String(s).slice(0, 24))), v, st.vs[i]);
  });
  if (POSE) drawTeacherFront(POSE, ta);
  drawHud(t); if (steps[curStep(t)].end) drawEnd(t);
}

// ---------- điều khiển, âm thanh, giọng đọc ----------
let playing = false, last = 0, speed = 1, recording = null, AMB = 0;
let AC = null, master = null, sfxBus = null, narBus = null, rdest = null, noiseBuf = null, flame = null, sfxOn = true, narrOn = true;
const bufs = {};
// iPhone/iPad: phải mở khóa âm thanh ngay trong lúc chạm, và không để công tắc im lặng tắt tiếng
const IOS = /iP(hone|ad|od)/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
let silent = null, ttsReady = false;
function unlockIOS() {
  try { if (navigator.audioSession) navigator.audioSession.type = "playback"; } catch (e) { }
  if (!IOS) return;
  if (!silent) {
    const n = 8000, d = new DataView(new ArrayBuffer(44 + n)), w = (o, t) => { for (let i = 0; i < t.length; i++) d.setUint8(o + i, t.charCodeAt(i)); };
    w(0, "RIFF"); d.setUint32(4, 36 + n, true); w(8, "WAVEfmt "); d.setUint32(16, 16, true); d.setUint16(20, 1, true); d.setUint16(22, 1, true); d.setUint32(24, 8000, true); d.setUint32(28, 8000, true); d.setUint16(32, 1, true); d.setUint16(34, 8, true); w(36, "data"); d.setUint32(40, n, true);
    for (let i = 0; i < n; i++) d.setUint8(44 + i, 128);
    silent = new Audio(URL.createObjectURL(new Blob([d.buffer], { type: "audio/wav" }))); silent.loop = true; silent.setAttribute("playsinline", "");
  }
  silent.play().catch(() => { });
  if (!ttsReady && "speechSynthesis" in window) { ttsReady = true; const u = new SpeechSynthesisUtterance(" "); u.volume = 0; speechSynthesis.speak(u); }
}
function initAudio() {
  unlockIOS();
  if (AC) { if (AC.state !== "running") AC.resume(); return; }
  try {
    AC = new (window.AudioContext || window.webkitAudioContext)();
    master = AC.createGain(); master.gain.value = .95; master.connect(AC.destination);
    try { rdest = AC.createMediaStreamDestination(); master.connect(rdest); } catch (e) { rdest = null; }
    sfxBus = AC.createGain(); sfxBus.gain.value = steps.some(s => s.am) ? .45 : 1; sfxBus.connect(master);   // hiệu ứng nhỏ lại khi có giọng đọc
    narBus = AC.createGain(); narBus.gain.value = 1; narBus.connect(master);
    try { an = AC.createAnalyser(); an.fftSize = 512; anBuf = new Uint8Array(an.fftSize); narBus.connect(an); } catch (e) { an = null; }
    if (AC.state !== "running") AC.resume();
    noiseBuf = AC.createBuffer(1, AC.sampleRate * 2, AC.sampleRate); const d = noiseBuf.getChannelData(0); for (let i = 0; i < d.length; i++) d[i] = Math.random() * 2 - 1;
    const src = AC.createBufferSource(); src.buffer = noiseBuf; src.loop = true;
    const lp = AC.createBiquadFilter(); lp.type = "lowpass"; lp.frequency.value = 520; flame = AC.createGain(); flame.gain.value = 0;
    src.connect(lp); lp.connect(flame); flame.connect(sfxBus); src.start();
    steps.forEach((s, i) => { if (s.am) fetch(s.am).then(r => r.arrayBuffer()).then(ab => new Promise((ok, no) => AC.decodeAudioData(ab, ok, no))).then(b => { bufs[i] = b; if (playing && curStep(curT) === i) playNarr(i); }).catch(() => { }); });
  } catch (e) { AC = null; }
}
function blip(f0, f1, dur, vol) {
  if (!AC || !sfxOn) return; const o = AC.createOscillator(), gn = AC.createGain(), t = AC.currentTime;
  o.type = "sine"; o.frequency.setValueAtTime(f0, t); o.frequency.exponentialRampToValueAtTime(Math.max(30, f1), t + dur);
  gn.gain.setValueAtTime(Math.min(1, vol * 4), t); gn.gain.exponentialRampToValueAtTime(.0001, t + dur); o.connect(gn); gn.connect(sfxBus); o.start(t); o.stop(t + dur + .02);
}
function burst(dur, vol, type, freq) {
  if (!AC || !sfxOn) return; const s = AC.createBufferSource(), f = AC.createBiquadFilter(), gn = AC.createGain(), t = AC.currentTime;
  s.buffer = noiseBuf; f.type = type; f.frequency.value = freq; gn.gain.setValueAtTime(Math.min(1, vol * 4), t); gn.gain.exponentialRampToValueAtTime(.0001, t + dur);
  s.connect(f); f.connect(gn); gn.connect(sfxBus); s.start(t, Math.random()); s.stop(t + dur + .02);
}
const fired = new Set(); const acc = { b: 0, d: 0, g: 0 }; let prevStep = -1;
function audioTick(t, st, rdt) {
  if (!AC) return;
  if (flame) flame.gain.setTargetAtTime(sfxOn && st.lamp ? .16 : 0, AC.currentTime, .15);
  if (!sfxOn) return;
  let rate = 0; st.vs.forEach(v => { rate = Math.max(rate, v.rate); });
  acc.b += rdt * rate * 12; while (acc.b >= 1) { acc.b -= 1; const f = 280 + Math.random() * 520; blip(f, f * 1.9, .06 + Math.random() * .04, .035 + Math.random() * .03); }
  if (st.gasOn) { acc.g += rdt * 7; while (acc.g >= 1) { acc.g -= 1; const f = 420 + Math.random() * 360; blip(f, f * 1.7, .05, .03); } }
  let drip = false; st.vs.forEach(v => v.fx.forEach(f => { if (f.t === "long") drip = true; }));
  if (drip) { acc.d += rdt * 4.5; while (acc.d >= 1) { acc.d -= 1; blip(1000 + Math.random() * 500, 520, .08, .05); } }
  st.vs.forEach(v => v.fx.forEach(f => {
    if (f.t === "ran" && f.p > .5 && !fired.has("r" + f.id)) { fired.add("r" + f.id); burst(.14, .16, "lowpass", 260); blip(190, 90, .12, .12); }
    if (f.t === "tua" && f.p > .02 && !fired.has("k" + f.id)) { fired.add("k" + f.id); burst(.7, .035, "bandpass", 2200); }
  }));
  if (st.splint) { const s = st.splint;
    if (s.kq === "bung_chay" && (TEACH_ON ? s.eh > .06 : s.p > .5) && !fired.has("q" + s.id)) { fired.add("q" + s.id); burst(.6, .12, "bandpass", 1400); }
    if (s.kq === "no_nho" && (TEACH_ON ? s.eh > .14 : s.p > .78) && !fired.has("q" + s.id)) { fired.add("q" + s.id); burst(.09, .4, "lowpass", 1800); blip(220, 80, .1, .25); } }
  const si = curStep(t); if (si !== prevStep) { if (prevStep >= 0 && si > prevStep) { blip(660, 990, .22, .05); if (steps[si].end) setTimeout(() => blip(990, 1320, .3, .05), 180); } prevStep = si; }
}
// --- giọng đọc: ưu tiên tệp giọng AI đã thu sẵn; nếu không có thì dùng giọng của trình duyệt ---
let narrSrc = null, spokenStep = -1, pending = 0, holdFor = 0;
function stopNarr() { if (narrSrc) { try { narrSrc.onended = null; narrSrc.stop(); } catch (e) { } narrSrc = null; } stopSpeech(); }
function playNarr(si, offMovie = 0) {
  stopNarr(); if (!narrOn) return; const s = steps[si];
  if (AC && bufs[si]) {
    const src = AC.createBufferSource(); src.buffer = bufs[si]; src.playbackRate.value = clamp(s.k * speed, .5, 3); src.connect(narBus);
    const start = Math.max(0, offMovie - .25) * s.k;
    if (start < bufs[si].duration - .05) { src.start(0, start); narrSrc = src; }
    return;
  }
  if (s.am && !bufs[si]) return;   // đang giải mã, sẽ tự phát khi xong
  speak(s.end ? endText : s.mo_ta);
}
const HAS_TTS = "speechSynthesis" in window; let viVoice = null; const vsel = document.getElementById("vsel");
function pickVoice() {
  if (!HAS_TTS) return; const vi = speechSynthesis.getVoices().filter(v => /^vi([-_]|$)/i.test(v.lang));
  const score = v => (/natural|neural|online/i.test(v.name) ? 3 : 0) + (/google/i.test(v.name) ? 2 : 0) + (v.localService ? 0 : 1);
  vi.sort((a, b) => score(b) - score(a)); viVoice = vi[0] || null;
  if (vsel) { vsel.innerHTML = vi.map((v, i) => `<option value="${i}">${v.name.replace(/Microsoft |Google /, "")}</option>`).join(""); vsel.style.display = vi.length > 1 ? "" : "none"; vsel.onchange = () => { viVoice = vi[+vsel.value]; }; }
}
if (HAS_TTS) { pickVoice(); speechSynthesis.onvoiceschanged = pickVoice; }
const SAY = new Map([["CH3COOC2H5", "ê tin a xê tát"], ["CH3COOH", "a xít a xê tíc"], ["C2H5OH", "ê ta nol"], ["H2SO4", "a xít sun phu ríc"], ["HCl", "a xít clo hi đríc"], ["Cu(OH)2", "đồng hai hi đrô xít"], ["NaOH", "na tri hi đrô xít"], ["CuSO4", "đồng hai sun phát"], ["FeSO4", "sắt hai sun phát"], ["Na2SO4", "na tri sun phát"], ["Na2CO3", "na tri các bô nát"], ["AgNO3", "bạc ni trát"], ["AgCl", "bạc clo rua"], ["NaCl", "na tri clo rua"], ["NaNO3", "na tri ni trát"], ["KMnO4", "ka li pê man ga nát"], ["K2MnO4", "ka li măng ga nát"], ["MnO2", "man gan đi ô xít"], ["ZnCl2", "kẽm clo rua"], ["CO2", "khí các bô níc"], ["H2O", "nước"], ["H2", "khí hi đrô"], ["O2", "khí ô xi"], ["Zn", "kẽm"], ["Fe", "sắt"], ["Cu", "đồng"], ["BaSO4", "ba ri sun phát"], ["BaCl2", "ba ri clo rua"], ["CaCO3", "can xi các bô nát"], ["CaCl2", "can xi clo rua"], ["H2S", "khí hi đrô sun phua rơ"], ["NH3", "a mô ni ác"], ["Cl2", "khí clo"], ["N2", "khí ni tơ"], ["HNO3", "a xít ni tríc"], ["H2CO3", "a xít các bô níc"], ["Fe2O3", "sắt ba ô xít"], ["CuO", "đồng hai ô xít"], ["KOH", "ka li hi đrô xít"], ["Ca(OH)2", "can xi hi đrô xít"], ["Fe(OH)3", "sắt ba hi đrô xít"], ["Fe(OH)2", "sắt hai hi đrô xít"], ["FeCl3", "sắt ba clo rua"], ["FeCl2", "sắt hai clo rua"], ["CuCl2", "đồng hai clo rua"], ["Al2O3", "nhôm ô xít"], ["Ag", "bạc"], ["Mg", "ma giê"], ["Al", "nhôm"], ["Na", "na tri"], ["K", "ka li"], ["ZnSO4", "kẽm sun phát"], ["MgSO4", "ma giê sun phát"], ["Al2(SO4)3", "nhôm sun phát"], ["Fe2(SO4)3", "sắt ba sun phát"], ["K2SO4", "ka li sun phát"], ["CaSO4", "can xi sun phát"], ["Pb(NO3)2", "chì hai ni trát"], ["Zn(NO3)2", "kẽm ni trát"], ["Cu(NO3)2", "đồng hai ni trát"]]);
const SAY_EL = { H: "hát", C: "xê", O: "ô", N: "en", S: "ét", P: "pê", K: "ca", F: "ép", I: "i", B: "bê", Na: "na", Cl: "clo", Br: "brôm", Mg: "ma giê", Ca: "can xi", Ba: "ba ri", Al: "nhôm", Zn: "kẽm", Fe: "sắt", Cu: "đồng", Ag: "bạc", Au: "vàng", Hg: "thủy ngân", Pb: "chì", Sn: "thiếc", Mn: "măng gan", Cr: "crôm", Ni: "ni ken", Co: "cô ban", Si: "si lic", Li: "li ti" };
const SAY_N = ["không", "một", "hai", "ba", "bốn", "năm", "sáu", "bảy", "tám", "chín"];
const SAY_FORM = /(?<![\p{L}\d_])(\d*)([A-Z][a-z]?\d*(?:(?:[A-Z][a-z]?|\([A-Za-z0-9]+\))\d*)*)([+\-]|\d[+\-])?(?![\p{L}\d_])/gu;
function sayNum(n) { n = +n; if (n < 10) return SAY_N[n]; if (n < 100) { const t = Math.floor(n / 10), u = n % 10, head = t === 1 ? "mười" : SAY_N[t] + " mươi"; return !u ? head : head + " " + (u === 5 ? "lăm" : (u === 1 && t > 1) ? "mốt" : SAY_N[u]); } return String(n).split("").map(c => SAY_N[+c]).join(" "); }
function sayFormula(f) {   // công thức chưa có trong bảng: đọc từng nguyên tố như giáo viên đọc trên lớp
  const out = []; let i = 0, nEl = 0;
  while (i < f.length) {
    const c = f[i];
    if (/[A-Z]/.test(c)) { const two = f.slice(i, i + 2);
      if (two.length === 2 && /[a-z]/.test(two[1]) && SAY_EL[two]) { out.push(SAY_EL[two]); i += 2; }
      else if (SAY_EL[c] && !(i + 1 < f.length && /[a-z]/.test(f[i + 1]))) { out.push(SAY_EL[c]); i += 1; }
      else return null; nEl++; }
    else if (/\d/.test(c)) { const m = f.slice(i).match(/^\d+/)[0]; out.push(sayNum(m)); i += m.length; }
    else if (c === "(") { out.push("mở ngoặc"); i++; } else if (c === ")") { out.push("đóng ngoặc"); i++; } else return null;
  }
  return (nEl >= 2 || /[\d(]/.test(f)) ? out.join(" ") : null;
}
function spoken(text) {
  let s = String(text || "").replace(SAY_FORM, (m0, coef, f, ch) => {
    const name = SAY.get(f) || sayFormula(f); if (!name) return m0; ch = ch || "";
    return (coef ? sayNum(coef) + " " : "") + name + (ch ? (ch.length > 1 ? " " + sayNum(ch.slice(0, -1)) : "") + (ch.slice(-1) === "+" ? " cộng" : " trừ") : "");
  });
  s = s.replace(/\bdd\b/g, "dung dịch").replace(/->|→/g, " tạo thành ").replace(/⇌/g, " thuận nghịch ").replace(/[↑↓]/g, "").replace(/°C/g, " độ xê").replace(/%/g, " phần trăm").replace(/\bpH\b/g, "pê hát").replace(/(?<=\d)\s*mL\b/g, " mi li lít").replace(/\s+\+\s+/g, " cộng ").replace(/\s*[;()]\s*/g, ", ");
  return s.replace(/\s+,/g, ",").replace(/\s+/g, " ").replace(/^[ ,]+|[ ,]+$/g, "");
}
function chunks(s) { const parts = s.split(/(?<=[.!?])\s+/), out = []; let cur = ""; parts.forEach(p => { if ((cur + " " + p).length > 230 && cur) { out.push(cur); cur = p; } else cur = cur ? cur + " " + p : p; }); if (cur) out.push(cur); return out; }
function stopSpeech() { if (HAS_TTS) { try { speechSynthesis.cancel(); } catch (e) { } } pending = 0; }
function speak(text) {
  if (!HAS_TTS || !narrOn) return; stopSpeech();
  chunks(spoken(text)).forEach(p => { const u = new SpeechSynthesisUtterance(p); u.lang = "vi-VN"; if (viVoice) u.voice = viVoice; u.rate = clamp(speed * .95, .6, 2); u.pitch = 1;
    pending++; u.onend = u.onerror = () => { pending = Math.max(0, pending - 1); }; try { speechSynthesis.speak(u); } catch (e) { pending = Math.max(0, pending - 1); } });
}
// --- bộ điều khiển phát ---
const sl = document.getElementById("sl"), tm = document.getElementById("tm"), bPlay = document.getElementById("bPlay"), stl = document.getElementById("st"), spR = document.getElementById("sp"), spL = document.getElementById("spl");
const fmt = (s) => Math.floor(s / 60) + ":" + String(Math.floor(s % 60)).padStart(2, "0");
function setT(t) { curT = clamp(t, 0, TOTAL); render(curT, AMB); sl.value = Math.round(curT / TOTAL * 1000); tm.textContent = fmt(curT) + " / " + fmt(TOTAL); }
function seekTo(t) { fired.clear(); stopNarr(); spokenStep = -1; prevStep = -1; holdFor = 0; AMB = clamp(t, 0, TOTAL); setT(t); if (playing) { spokenStep = curStep(curT); playNarr(spokenStep, curT - steps[spokenStep].t0); } }
function tick(now) {
  const rdt = Math.min(.1, (now - last) / 1000); last = now;
  if (playing) {
    AMB += rdt * speed; let t = curT + rdt * speed; const si0 = curStep(curT);
    // chưa có tệp giọng AI mà trình duyệt vẫn đang đọc: giữ phim ở cuối bước tối đa 6 giây để không cắt giữa câu
    if (t >= steps[si0].t1 && !steps[si0].am && narrOn && pending > 0 && holdFor < 6) { t = steps[si0].t1 - .001; holdFor += rdt; }
    if (t >= TOTAL) { t = TOTAL; playing = false; bPlay.textContent = "↻ Xem lại"; if (recording) finishRec(); }
    updMouth(now); setT(t); const si = curStep(t);
    if (si !== spokenStep && playing) { spokenStep = si; holdFor = 0; playNarr(si, 0); }
    audioTick(t, stateAt(t), rdt);
  }
  requestAnimationFrame(tick);
}
function pauseUI() { playing = false; bPlay.textContent = "▶ Phát"; stopNarr(); spokenStep = -1; mouthOpen = 0; setT(curT); }
bPlay.onclick = () => { initAudio(); if (!playing) { if (curT >= TOTAL - .05) seekTo(0); playing = true; spokenStep = -1; last = performance.now(); bPlay.textContent = "⏸ Dừng"; } else pauseUI(); };
document.getElementById("bR").onclick = () => { pauseUI(); seekTo(0); };
document.getElementById("bN").onclick = () => { const i = curStep(curT); seekTo(steps[Math.min(i + 1, steps.length - 1)].t0 + .01); };
document.getElementById("bP").onclick = () => { const i = curStep(curT); seekTo((curT - steps[i].t0 > 1.5 ? steps[i].t0 : steps[Math.max(i - 1, 0)].t0) + .01); };
sl.oninput = () => { seekTo(sl.value / 1000 * TOTAL); };
spR.oninput = () => { speed = +spR.value; spL.textContent = speed.toFixed(2).replace(".", ",") + "×"; if (playing) { const si = curStep(curT); playNarr(si, curT - steps[si].t0); } };
const bVoice = document.getElementById("bVoice"), bSfx = document.getElementById("bSfx");
bVoice.onclick = () => { narrOn = !narrOn; bVoice.textContent = "🗣️ Giọng đọc: " + (narrOn ? "Bật" : "Tắt"); bVoice.classList.toggle("off", !narrOn); if (!narrOn) stopNarr(); else if (playing) { const si = curStep(curT); playNarr(si, curT - steps[si].t0); } };
const bTeach = document.getElementById("bTeach");
bTeach.onclick = () => { TEACH_ON = !TEACH_ON; bTeach.textContent = "👩‍🏫 Cô giáo: " + (TEACH_ON ? "Bật" : "Tắt"); bTeach.classList.toggle("off", !TEACH_ON); setT(curT); };
bSfx.onclick = () => { sfxOn = !sfxOn; bSfx.textContent = "🔊 Âm thanh: " + (sfxOn ? "Bật" : "Tắt"); bSfx.classList.toggle("off", !sfxOn); initAudio(); };
setTimeout(() => { if (!steps.some(s => s.am) && HAS_TTS && !viVoice && !stl.textContent) stl.textContent = "Máy này chưa có giọng đọc tiếng Việt nên chưa nghe được lời đọc (hiệu ứng âm thanh vẫn có). Hãy cài giọng Tiếng Việt trong phần Giọng nói của hệ điều hành."; }, 2500);
document.getElementById("bHtml").onclick = () => { const b = new Blob(["<!DOCTYPE html>" + document.documentElement.outerHTML], { type: "text/html" }); const a = document.createElement("a"); a.href = URL.createObjectURL(b); a.download = "mo_phong_thi_nghiem.html"; a.click(); };
function finishRec() { try { recording.rec.stop(); } catch (e) { } }
document.getElementById("bRec").onclick = () => {
  if (recording) return;
  if (!window.MediaRecorder || !cv.captureStream) { stl.textContent = "Trình duyệt này chưa hỗ trợ ghi video. Hãy dùng Chrome hoặc Edge, hoặc bấm “Tải .html” để lưu bản mô phỏng."; return; }
  try {
    initAudio();
    const vt = cv.captureStream(30).getVideoTracks(), at = (AC && rdest) ? rdest.stream.getAudioTracks() : [];
    const MP4 = ["video/mp4;codecs=avc1.42E01E,mp4a.40.2", "video/mp4;codecs=avc1,mp4a.40.2", "video/mp4;codecs=avc1.42E01E,opus", "video/mp4;codecs=avc1", "video/mp4;codecs=vp9,opus", "video/mp4"];
    const WEBM = at.length ? ["video/webm;codecs=vp9,opus", "video/webm;codecs=vp8,opus", "video/webm"] : ["video/webm;codecs=vp9", "video/webm;codecs=vp8", "video/webm"];
    let mt = MP4.find(m => MediaRecorder.isTypeSupported(m)) || "", warn = "";
    if (!mt) { mt = WEBM.find(m => MediaRecorder.isTypeSupported(m)) || ""; warn = "Trình duyệt này chưa ghi được .mp4 nên sẽ tải ra .webm. Hãy dùng Chrome hoặc Edge bản mới (từ 126) để tải .mp4. "; }
    const rec = new MediaRecorder(new MediaStream(vt.concat(at)), mt ? { mimeType: mt, videoBitsPerSecond: 4000000 } : {}), chunks = [];
    rec.ondataavailable = e => { if (e.data && e.data.size) chunks.push(e.data); };
    rec.onstop = () => { const blob = new Blob(chunks, { type: rec.mimeType || "video/webm" }); const a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = "mo_phong_thi_nghiem." + ((rec.mimeType || "").includes("mp4") ? "mp4" : "webm"); a.click(); recording = null; stl.textContent = steps.some(s => s.am) ? "Đã lưu video (có giọng đọc và hiệu ứng âm thanh)." : "Đã lưu video (có hiệu ứng âm thanh; giọng đọc của trình duyệt không thu được vào video)."; document.getElementById("bRec").textContent = "🎬 Tải video (.mp4)"; };
    recording = { rec }; stl.textContent = warn + "Đang ghi video, vui lòng đợi đến hết phim…"; document.getElementById("bRec").textContent = "⏺ Đang ghi…";
    speed = 1; spR.value = 1; spL.textContent = "1,00×"; seekTo(0); rec.start(); playing = true; spokenStep = -1; last = performance.now(); bPlay.textContent = "⏸ Dừng";
  } catch (e) { stl.textContent = "Không ghi được video: " + e.message; recording = null; }
};
window.__seek = seekTo; window.__total = TOTAL; window.__steps = steps;
setT(0); requestAnimationFrame(tick);
</script></body></html>
'''

SIM_EXAMPLES = ["Điều chế etyl axetat", "Thủy phân etyl axetat", "Chiết brom bằng hexan", "Nitrobenzen", "Anilin + HCl + NaOH", "Phenol + NaOH + CO2", "Ba lớp chất lỏng"]
SIM_PROMPT = """Bạn là giáo viên Hóa học trung học phổ thông ở Việt Nam. Hãy lập KỊCH BẢN MÔ PHỎNG THÍ NGHIỆM cho yêu cầu: "__Q__".
Kịch bản này sẽ được máy dựng thành phim hoạt hình nên phải rõ ràng, cụ thể, đúng hiện tượng thật.
Chỉ trả về MỘT đối tượng JSON, không markdown:
{"ten":"tên thí nghiệm bằng tiếng Việt",
 "dung_cu":[{"id":"A","loai":"ong_nghiem | coc | binh_tam_giac | binh_cau","nhan":"tên dụng cụ ngắn"}],
 "thu_khi":null hoặc {"tu":"id dụng cụ sinh khí","khi":"công thức khí, ví dụ H2","mau":"#rrggbb"},
 "chung_cat":null hoặc {"tu":"id bình cầu","nhiet":nhiệt độ sôi của sản phẩm tính bằng độ C (30-100),"san_pham":"công thức chất thu được, ví dụ CH3COOC2H5"},
 "ct":null hoặc công thức cấu tạo để vẽ phương trình đẹp (chỉ khi là chất hữu cơ): {"trai":["CH3-C(=O)-OH","H-O-C2H5"],"phai":["CH3-C(=O)-O-C2H5","H2O"],"mui_ten":"thuan | thuan_nghich","tren":"t°","duoi":"H2SO4 đặc","ghi_chu":"nhận xét ngắn dưới sản phẩm đầu tiên"},
 "buoc":[{"tieu_de":"ngắn","mo_ta":"2 câu: thao tác cụ thể (lượng hóa chất, cách làm) và hiện tượng quan sát được","thoi_gian":6,
   "hanh_dong":[ ... ]}],
 "hien_tuong":["các hiện tượng quan sát được, mỗi ý một câu ngắn"],
 "phuong_trinh":"phương trình phản ứng, viết chỉ số dạng số thường, ví dụ Zn + 2HCl -> ZnCl2 + H2↑",
 "chat_tham_gia":[{"he_so":1,"cong_thuc":"Zn","smiles":"[Zn]"}],
 "san_pham":[{"he_so":1,"cong_thuc":"ZnCl2","smiles":"Cl[Zn]Cl"}],
 "giai_thich":"1-2 câu giải thích bản chất",
 "an_toan":["lưu ý an toàn cụ thể"]}
Các hành động hợp lệ trong "hanh_dong" (mỗi hành động là một đối tượng có "loai"):
- them_long: {"loai":"them_long","dung_cu":"A","chat":"tên chất","mau":"#rrggbb màu dung dịch thêm vào","muc":0.05-0.8 (lượng tương đối)}
- them_ran: {"loai":"them_ran","dung_cu":"A","chat":"tên chất","mau":"#rrggbb","kieu":"vien | bot | dinh | mieng"}
- doi_mau: dung dịch đổi sang màu mới {"loai":"doi_mau","dung_cu":"A","mau":"#rrggbb","thoi_gian":3}
- doi_mau_ran: chất rắn đổi màu {"loai":"doi_mau_ran","dung_cu":"A","mau":"#rrggbb","thoi_gian":4}
- ket_tua: xuất hiện kết tủa {"loai":"ket_tua","dung_cu":"A","chat":"công thức","mau":"#rrggbb","luong":0.3-1}
- sui_bot: bọt khí trong dung dịch {"loai":"sui_bot","dung_cu":"A","cuong_do":0-1} (0 là dừng)
- tan: chất rắn nhỏ dần {"loai":"tan","dung_cu":"A","con_lai":0-1,"thoi_gian":6}
- dun_nong: bật hoặc tắt đèn cồn {"loai":"dun_nong","bat":true,"dung_cu":"A"}
- thu_khi: thu khí vào ống thu khí úp trong chậu nước (chỉ khi có "thu_khi") {"loai":"thu_khi","luong":0.3-0.9,"thoi_gian":5}
- que_dom: thử khí bằng que đóm {"loai":"que_dom","ket_qua":"bung_chay | no_nho | tat"}
- lap_chung_cat: lắp nút cao su, nhiệt kế, ống sinh hàn và bình hứng (chỉ khi có "chung_cat") {"loai":"lap_chung_cat","dung_cu":"A","thoi_gian":3}
- chung_cat: hơi sản phẩm ngưng tụ trong ống sinh hàn và nhỏ giọt vào bình hứng, nhiệt kế tăng đến nhiet (chỉ khi có "chung_cat") {"loai":"chung_cat","dung_cu":"A","luong":0.4-0.9,"thoi_gian":7}
- Chất lỏng KHÔNG tan vào chất đang có trong dụng cụ: dùng them_long kèm "lop":"tren" (nhẹ hơn, nổi lên) hoặc "lop":"duoi" (nặng hơn, chìm xuống).
- tach_lop: chất lỏng phân thành 2-4 lớp không tan vào nhau {"loai":"tach_lop","dung_cu":"A","lac":true hoặc false (lắc trước rồi để yên),"lop":[{"chat":"tên ngắn của lớp TRÊN CÙNG","mau":"#rrggbb","ti_le":1},{"chat":"lớp DƯỚI","mau":"#rrggbb","ti_le":2}],"thoi_gian":5}. "lop" liệt kê từ trên xuống dưới, "ti_le" là tỉ lệ thể tích.
- tron_lop: các lớp tan hết thành một dung dịch đồng nhất {"loai":"tron_lop","dung_cu":"A","mau":"#rrggbb"}
Có chưng cất và cần tách lớp sản phẩm trong bình hứng thì đặt "dung_cu":"hung".
Có thể thêm "dong_thoi":true để một hành động chạy cùng lúc với hành động trước.
Quy tắc:
- TÁCH LỚP: mọi thí nghiệm có chất lỏng không tan vào nhau (trước, trong hoặc sau phản ứng) BẮT BUỘC thể hiện bằng them_long có "lop", tach_lop hoặc tron_lop, và ghi vào "hien_tuong" lớp nào ở trên, lớp nào ở dưới. Ví dụ: este, benzen, toluen, hexan, dầu ăn (nhẹ hơn nước, ở trên); nitrobenzen, brombenzen, CCl4, CHCl3, anilin (nặng hơn nước, ở dưới); este hóa thêm NaCl bão hòa; chiết brom hoặc iot bằng dung môi; thủy phân este (axit: vẫn còn lớp este mỏng, NaOH đun nóng: đồng nhất); anilin + HCl rồi thêm NaOH; natri phenolat + CO2. Không tạo lớp cho chất tan được vào nhau (ancol etylic, axit axetic, glixerol với nước).
- Thí nghiệm điều chế hoặc tách chất lỏng bằng cách đun sôi rồi ngưng tụ (điều chế este, chưng cất...) thì dùng bộ chưng cất: dung_cu chỉ có MỘT binh_cau, có "chung_cat", không dùng "thu_khi"; thứ tự bước: them_long các chất, lap_chung_cat, dun_nong bật, chung_cat, dun_nong tắt. Các thí nghiệm khác không cần "chung_cat" và "ct" (để null).
- Dùng tối đa 3 dụng cụ, 3-7 bước, mỗi bước 4-8 giây. Mô tả đúng thứ tự thao tác thật trong phòng thí nghiệm.
- Màu sắc theo hiện tượng thật: Cu2+ xanh lam #2f8fe0; Fe2+ xanh lục nhạt #bfe6cf; Fe3+ vàng nâu #c98a2b; dung dịch KMnO4 tím #8e2f9e; I2 nâu #8b4513; Cu(OH)2 xanh lam #3a8de8; Fe(OH)3 nâu đỏ #a0522d; kết tủa trắng (AgCl, BaSO4, CaCO3) #fbfbf7; dung dịch không màu #f1f8fb; phenolphtalein trong bazơ hồng #f185c3; quỳ tím: axit đỏ #e0463a, bazơ xanh #2a6fe0.
- Phương trình phải cân bằng; "smiles" của chất vô cơ ion viết dạng như [Na+].[Cl-], khí như [H][H], O=O. Không chắc thì bỏ trống smiles.
- Chỉ mô phỏng thí nghiệm có trong chương trình hoặc an toàn, quen thuộc. Nếu yêu cầu nguy hiểm (gây nổ, chất độc, ma túy, vũ khí) hoặc không phải thí nghiệm hóa học, trả {"tu_choi":"lý do ngắn bằng tiếng Việt"}.
- Mọi chất người dùng nêu trong yêu cầu đều phải xuất hiện trong kịch bản, mỗi chất bằng một hành động them_long hoặc them_ran đúng thứ tự thao tác thật, không được bỏ chất nào. Nếu chất đó là dung dịch không màu (ví dụ dung dịch peptit, protein) thì thêm bằng them_long với màu #f1f8fb.\n- Phản ứng màu biure (dung dịch peptit từ 3 gốc amino axit trở lên hoặc protein + NaOH + vài giọt CuSO4) cho dung dịch màu tím #3b8ca6.\n- Không bịa hiện tượng. Nếu thí nghiệm cần điều kiện đặc biệt, nêu rõ trong mo_ta."""

SIM_BLOCK = {"lap_chung_cat": 2.5, "chung_cat": 6, "them_long": 2.6, "them_ran": 1.8, "dun_nong": 2.6, "doi_mau": 3, "doi_mau_ran": 3, "ket_tua": 2.8, "tan": 3, "thu_khi": 4, "que_dom": 3.2, "tach_lop": 5, "tron_lop": 3}
SIM_SAY = [("CH3COOC2H5", "ê tin a xê tát"), ("CH3COOH", "a xít a xê tíc"), ("C2H5OH", "ê ta nol"), ("H2SO4", "a xít sun phu ríc"), ("HCl", "a xít clo hi đríc"), ("Cu(OH)2", "đồng hai hi đrô xít"), ("NaOH", "na tri hi đrô xít"), ("CuSO4", "đồng hai sun phát"), ("FeSO4", "sắt hai sun phát"),
           ("Na2SO4", "na tri sun phát"), ("Na2CO3", "na tri các bô nát"), ("AgNO3", "bạc ni trát"), ("AgCl", "bạc clo rua"), ("NaCl", "na tri clo rua"), ("NaNO3", "na tri ni trát"), ("KMnO4", "ka li pê man ga nát"),
           ("K2MnO4", "ka li măng ga nát"), ("MnO2", "man gan đi ô xít"), ("ZnCl2", "kẽm clo rua"), ("CO2", "khí các bô níc"), ("H2O", "nước"), ("H2", "khí hi đrô"), ("O2", "khí ô xi"), ("Zn", "kẽm"), ("Fe", "sắt"), ("Cu", "đồng"), ("BaSO4", "ba ri sun phát"), ("BaCl2", "ba ri clo rua"), ("CaCO3", "can xi các bô nát"), ("CaCl2", "can xi clo rua"), ("H2S", "khí hi đrô sun phua rơ"), ("NH3", "a mô ni ác"), ("Cl2", "khí clo"), ("N2", "khí ni tơ"), ("HNO3", "a xít ni tríc"), ("H2CO3", "a xít các bô níc"), ("Fe2O3", "sắt ba ô xít"), ("CuO", "đồng hai ô xít"), ("KOH", "ka li hi đrô xít"), ("Ca(OH)2", "can xi hi đrô xít"), ("Fe(OH)3", "sắt ba hi đrô xít"), ("Fe(OH)2", "sắt hai hi đrô xít"), ("FeCl3", "sắt ba clo rua"), ("FeCl2", "sắt hai clo rua"), ("CuCl2", "đồng hai clo rua"), ("Al2O3", "nhôm ô xít"), ("Ag", "bạc"), ("Mg", "ma giê"), ("Al", "nhôm"), ("Na", "na tri"), ("K", "ka li"), ("ZnSO4", "kẽm sun phát"), ("MgSO4", "ma giê sun phát"), ("Al2(SO4)3", "nhôm sun phát"), ("Fe2(SO4)3", "sắt ba sun phát"), ("K2SO4", "ka li sun phát"), ("CaSO4", "can xi sun phát"), ("Pb(NO3)2", "chì hai ni trát"), ("Zn(NO3)2", "kẽm ni trát"), ("Cu(NO3)2", "đồng hai ni trát")]


_SAY_EL = {"H": "hát", "C": "xê", "O": "ô", "N": "en", "S": "ét", "P": "pê", "K": "ca", "F": "ép", "I": "i", "B": "bê", "Na": "na", "Cl": "clo", "Br": "brôm", "Mg": "ma giê", "Ca": "can xi", "Ba": "ba ri",
           "Al": "nhôm", "Zn": "kẽm", "Fe": "sắt", "Cu": "đồng", "Ag": "bạc", "Au": "vàng", "Hg": "thủy ngân", "Pb": "chì", "Sn": "thiếc", "Mn": "măng gan", "Cr": "crôm", "Ni": "ni ken", "Co": "cô ban", "Si": "si lic", "Li": "li ti"}
_SAY_D = dict(SIM_SAY)
_SAY_N = ["không", "một", "hai", "ba", "bốn", "năm", "sáu", "bảy", "tám", "chín"]
_SAY_FORM = re.compile(r"(?<![\w])(\d*)([A-Z][a-z]?\d*(?:(?:[A-Z][a-z]?|\([A-Za-z0-9]+\))\d*)*)([+\-]|\d[+\-])?(?![\w])")


def _say_num(n):
    """Đọc số tự nhiên: 2 là hai, 11 là mười một, 15 là mười lăm, 21 là hai mươi mốt."""
    n = int(n)
    if n < 10:
        return _SAY_N[n]
    if n < 100:
        t, u = divmod(n, 10)
        head = "mười" if t == 1 else _SAY_N[t] + " mươi"
        return head if not u else head + " " + ("lăm" if u == 5 else "mốt" if u == 1 and t > 1 else _SAY_N[u])
    return " ".join(_SAY_N[int(c)] for c in str(n))


def _say_formula(f):
    """Công thức hóa học chưa có trong bảng: đọc từng nguyên tố như giáo viên đọc trên lớp (CH3COOC5H11 -> xê hát ba xê ô ô xê năm hát mười một). None nếu không phải công thức."""
    out, i, n_el = [], 0, 0
    while i < len(f):
        c = f[i]
        if c.isupper():
            two = f[i:i + 2]
            if len(two) == 2 and two[1].islower() and two in _SAY_EL:
                out.append(_SAY_EL[two]); i += 2
            elif c in _SAY_EL and not (i + 1 < len(f) and f[i + 1].islower()):
                out.append(_SAY_EL[c]); i += 1
            else:
                return None
            n_el += 1
        elif c.isdigit():
            m = re.match(r"\d+", f[i:]); out.append(_say_num(m.group())); i += len(m.group())
        elif c == "(":
            out.append("mở ngoặc"); i += 1
        elif c == ")":
            out.append("đóng ngoặc"); i += 1
        else:
            return None
    return " ".join(out) if (n_el >= 2 or any(ch.isdigit() or ch == "(" for ch in f)) else None


def _say_sub(m):
    coef, f, ch = m.group(1), m.group(2), m.group(3) or ""
    name = _SAY_D.get(f) or _say_formula(f)
    if not name:
        return m.group(0)
    if ch:
        name += (" " + _say_num(ch[:-1]) if len(ch) > 1 else "") + (" cộng" if ch[-1] == "+" else " trừ")
    return ((_say_num(coef) + " ") if coef else "") + name


def sim_spoken(text):
    """Lời dẫn dạng chữ để máy đọc tiếng Việt cho tự nhiên: công thức đọc như người Việt, đơn vị và ký hiệu đọc thành lời."""
    s = _SAY_FORM.sub(_say_sub, str(text or ""))
    s = re.sub(r"\bdd\b", "dung dịch", s)
    s = s.replace("->", " tạo thành ").replace("→", " tạo thành ").replace("⇌", " thuận nghịch ").replace("↑", "").replace("↓", "").replace("°C", " độ xê").replace("%", " phần trăm")
    s = re.sub(r"\bpH\b", "pê hát", s)
    s = re.sub(r"(?<=\d)\s*mL\b", " mi li lít", s)
    s = re.sub(r"\s+\+\s+", " cộng ", s)
    s = re.sub(r"\s*[;()]\s*", ", ", s)
    return re.sub(r"\s+", " ", re.sub(r"\s+,", ",", s)).strip(" ,")


@st.cache_data(show_spinner=False, max_entries=80)
def _tts_wav(text, model, voice):
    """Thu giọng đọc bằng Gemini TTS: trả về (tệp WAV dạng data URI, thời lượng giây).
    Gọi thẳng Interactions API (REST) vì generateContent báo lỗi 400 "Unknown name speechConfig"; cách này không phụ thuộc phiên bản google-genai.
    Model 3.8 coi toàn bộ chữ gửi vào là lời cần đọc (câu dặn giọng sẽ bị đọc to) nên chỉ gửi lời đọc; model cũ hơn cần câu dặn giọng."""
    import wave, urllib.request, urllib.error
    prompt = text if "3.8" in model else "Hãy đọc to bằng giọng nữ giáo viên Việt Nam, ấm áp, tự nhiên, tốc độ vừa phải, ngắt nghỉ đúng dấu câu: " + text
    req = urllib.request.Request(
        "https://generativelanguage.googleapis.com/v1beta/interactions",
        data=json.dumps({"model": model, "input": prompt, "response_format": {"type": "audio"},
                         "generation_config": {"speech_config": [{"voice": voice}]}, "store": False}).encode("utf-8"),
        headers={"Content-Type": "application/json", "x-goog-api-key": st.secrets["GEMINI_API_KEY"]})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            res = json.load(r)
    except urllib.error.HTTPError as e:   # giữ nguyên mã và nội dung lỗi để phần xử lý hạn mức (429) đọc được
        raise RuntimeError(f"{e.code} {e.read().decode('utf-8', 'replace')}") from None
    chunks = [base64.b64decode(c["data"]) for step in res.get("steps", []) if step.get("type") == "model_output"
              for c in step.get("content", []) if c.get("type") == "audio" and c.get("data")]
    if not chunks:
        raise RuntimeError("Gemini không trả về âm thanh: " + json.dumps(res, ensure_ascii=False)[:200])
    data = chunks[-1] if chunks[-1][:4] == b"RIFF" else b"".join(chunks)
    if data[:4] == b"RIFF":
        try:
            with wave.open(io.BytesIO(data), "rb") as w:
                dur = w.getnframes() / float(w.getframerate())
        except Exception:   # tiêu đề WAV lạ (kích thước ghi 0 hoặc thiếu): tự tính từ byte
            import struct
            ch, sr = struct.unpack_from("<HI", data, 22); bits = struct.unpack_from("<H", data, 34)[0]
            dur = max(0, len(data) - 44) / float(sr * ch * bits / 8)
        return "data:audio/wav;base64," + base64.b64encode(data).decode(), dur
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000); w.writeframes(data)
    return "data:audio/wav;base64," + base64.b64encode(buf.getvalue()).decode(), len(data) / 2 / 24000


def _tts_retry(text, model, voice, t0):
    """Gọi _tts_wav; gặp 429 (quá giới hạn lượt gọi theo phút) thì đợi theo gợi ý của Gemini rồi thử lại một lần.
    Đoạn đã thu thành công được lưu cache nên lần tạo lại sau không tốn thêm lượt."""
    import time, re as _re
    try:
        return _tts_wav(text, model, voice)
    except Exception as e:
        msg = str(e)
        if "429" not in msg and "RESOURCE_EXHAUSTED" not in msg:
            raise
        m = _re.search(r"retry(?: in|Delay\W+)\s*([\d.]+)\s*s", msg, _re.I)
        wait_s = float(m.group(1)) + 1 if m else 0
        if 0 < wait_s <= 35 and time.time() - t0 + wait_s < 170:
            time.sleep(wait_s)
            return _tts_wav(text, model, voice)
        raise


def sim_attach_audio(sc):
    """Thu giọng Gemini cho từng bước và màn kết luận (tuần tự). Trả về (kịch bản, số đoạn thu được).
    Đoạn đã thu được lưu cache nên tạo lại sau chỉ gọi nốt phần thiếu."""
    import time
    cfg, voice = st.secrets.get("GEMINI_TTS_MODEL", ""), st.secrets.get("GEMINI_TTS_VOICE", "Kore")
    models = [cfg] if cfg else ["gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts", "gemini-2.5-flash-preview-tts"]   # mỗi model có hạn mức riêng; dùng model đầu tiên chạy được cho cả phim
    chosen, quota = None, False
    out, ok, t0 = {**sc, "buoc": [dict(s) for s in sc["buoc"]]}, 0, time.time()
    items = [(s, "am", sim_spoken(s["mo_ta"])) for s in out["buoc"] if s.get("mo_ta")]
    for s in out["buoc"]:
        s.pop("am", None); s.pop("am_dur", None)
    out.pop("am_ket", None); out.pop("am_ket_dur", None)
    items.append((out, "am_ket", sim_spoken("Kết luận. " + ". ".join(sc.get("hien_tuong", [])[:5]) + ". " + sc.get("giai_thich", ""))))
    for tgt, key, text in items:
        if quota or time.time() - t0 > 170:
            continue
        got = False
        for m in ([chosen] if chosen else models):
            try:
                tgt[key], tgt[key + "_dur"] = _tts_retry(text, m, voice, t0); ok += 1; chosen = m; got = True
                break
            except Exception as e:
                full = str(e)
                if chosen and ("429" in full or "RESOURCE_EXHAUSTED" in full):
                    quota = True
        if not got and not chosen:
            break   # thử hết các model đều lỗi: dừng, phần còn lại do giọng dự phòng đảm nhận
    return out, ok


def sim_auto_dur(s):
    """Thời lượng tự động của một bước, giống cách bộ dựng tính (hành động, lời đọc)."""
    tt, last = .35, .35
    for a in s.get("hanh_dong", []):
        d = max(.4, float(a.get("thoi_gian") or SIM_BLOCK.get(a["loai"], .5)))
        off = last if a.get("dong_thoi") else tt
        last = off
        if a["loai"] in SIM_BLOCK and not a.get("dong_thoi"):
            tt = off + d + .15
        elif a["loai"] not in SIM_BLOCK:
            tt = max(tt, off + .4)
    speech = s["am_dur"] + .6 if s.get("am_dur") else len(s.get("mo_ta", "")) / 15 + 1
    return round(max(float(s.get("thoi_gian") or 4), tt + .9, speech) * 2) / 2

_HEXC = re.compile(r"^#[0-9a-fA-F]{6}$")
_SIM_TYPES = {"them_long", "them_ran", "doi_mau", "doi_mau_ran", "ket_tua", "sui_bot", "tan", "dun_nong", "thu_khi", "que_dom", "lap_chung_cat", "chung_cat", "tach_lop", "tron_lop"}
_CT_OK = re.compile(r"^[A-Za-z0-9()=\-\s]{1,40}$")


def _sim_ct(ct):
    """Công thức cấu tạo để vẽ phương trình: chỉ nhận chuỗi ký tự an toàn, tối đa 3 chất mỗi vế."""
    if not isinstance(ct, dict):
        return None
    side = lambda k: [str(x).strip() for x in (ct.get(k) or [])[:3] if isinstance(x, str) and _CT_OK.match(x.strip())]
    l, r = side("trai"), side("phai")
    if not l or not r:
        return None
    txt = lambda k, n: str(ct.get(k) or "")[:n]
    return {"trai": l, "phai": r, "mui_ten": "thuan" if ct.get("mui_ten") == "thuan" else "thuan_nghich", "tren": txt("tren", 20), "duoi": txt("duoi", 20), "ghi_chu": txt("ghi_chu", 40)}


def _sim_col(c, default):
    c = str(c or "").strip()
    return c.lower() if _HEXC.match(c) else default


def _sim_num(v, lo, hi, default):
    try:
        return max(lo, min(hi, float(v)))
    except Exception:
        return default


def _sim_species(lst):
    out = []
    for s in (lst or [])[:10]:
        if isinstance(s, dict) and (s.get("cong_thuc") or s.get("smiles")):
            out.append({"he_so": to_int(s.get("he_so")), "cong_thuc": str(s.get("cong_thuc") or "")[:30], "smiles": str(s.get("smiles") or "")[:80]})
    return out


def sim_clean(raw):
    """Chuẩn hóa kịch bản do AI soạn: loại giá trị lạ, giới hạn số lượng, bảo đảm máy dựng được. Trả về (kịch bản, lỗi)."""
    if not isinstance(raw, dict):
        return None, "Chưa lập được kịch bản, hãy mô tả thí nghiệm rõ hơn."
    if raw.get("tu_choi"):
        return None, "Không mô phỏng thí nghiệm này: " + str(raw["tu_choi"])[:200]
    names = {"ong_nghiem": "Ống nghiệm", "coc": "Cốc thủy tinh", "binh_tam_giac": "Bình tam giác", "binh_cau": "Bình cầu"}
    vessels = []
    for v in (raw.get("dung_cu") or [])[:3]:
        if isinstance(v, dict):
            loai = v.get("loai") if v.get("loai") in names else "ong_nghiem"
            vid = re.sub(r"\W", "", str(v.get("id") or chr(65 + len(vessels))))[:3] or chr(65 + len(vessels))
            if vid in [x["id"] for x in vessels]:
                vid = chr(65 + len(vessels))
            vessels.append({"id": vid, "loai": loai, "nhan": str(v.get("nhan") or names[loai])[:24]})
    if not vessels:
        vessels = [{"id": "A", "loai": "ong_nghiem", "nhan": "Ống nghiệm"}]
    dist = raw.get("chung_cat") if isinstance(raw.get("chung_cat"), dict) else None
    if dist:   # bộ chưng cất chỉ có một bình cầu, không đi cùng ống thu khí
        dv = next((v for v in vessels if v["id"] == dist.get("tu")), vessels[0])
        dv["loai"] = "binh_cau"; dv["nhan"] = dv["nhan"] if dv["nhan"] != "Ống nghiệm" else "Bình cầu"; vessels = [dv]
        dist = {"tu": dv["id"], "nhiet": _sim_num(dist.get("nhiet"), 30, 100, 77), "san_pham": str(dist.get("san_pham") or "Sản phẩm")[:24]}
    ids = [v["id"] for v in vessels]
    kit = None if dist else (raw.get("thu_khi") if isinstance(raw.get("thu_khi"), dict) else None)
    if kit and kit.get("tu") not in ids:
        kit = {**kit, "tu": ids[0]}
    steps, nact = [], 0
    for s in (raw.get("buoc") or [])[:8]:
        if not isinstance(s, dict):
            continue
        acts = []
        for a in (s.get("hanh_dong") or [])[:6]:
            if not isinstance(a, dict) or a.get("loai") not in _SIM_TYPES:
                continue
            t = a["loai"]
            e = {"loai": t, "dung_cu": a.get("dung_cu") if a.get("dung_cu") in ids or (dist and a.get("dung_cu") == "hung") else ids[0], "chat": str(a.get("chat") or "")[:30], "dong_thoi": bool(a.get("dong_thoi"))}
            if a.get("thoi_gian") is not None:
                e["thoi_gian"] = _sim_num(a.get("thoi_gian"), .5, 10, 3)
            if t == "them_long":
                e.update(mau=_sim_col(a.get("mau"), "#f1f8fb"), muc=_sim_num(a.get("muc"), .05, .8, .3))
                if a.get("lop") in ("tren", "duoi"):
                    e["lop"] = a["lop"]
            elif t == "tach_lop":
                layers = [{"chat": str(x.get("chat") or "")[:30], "mau": _sim_col(x.get("mau"), "#f1f8fb"), "ti_le": _sim_num(x.get("ti_le"), .1, 10, 1)}
                          for x in (a.get("lop") if isinstance(a.get("lop"), list) else [])[:4] if isinstance(x, dict)]
                if len(layers) < 2:
                    continue
                e.update(lop=layers, lac=bool(a.get("lac")))
            elif t == "tron_lop":
                e["mau"] = _sim_col(a.get("mau"), "#f1f8fb")
            elif t == "them_ran":
                e.update(mau=_sim_col(a.get("mau"), "#b0bfbe"), kieu=a.get("kieu") if a.get("kieu") in ("vien", "bot", "dinh", "mieng") else "vien")
            elif t in ("doi_mau", "doi_mau_ran"):
                e["mau"] = _sim_col(a.get("mau"), "#f1f8fb")
            elif t == "ket_tua":
                e.update(mau=_sim_col(a.get("mau"), "#fbfbf7"), luong=_sim_num(a.get("luong"), .2, 1, .7))
            elif t == "sui_bot":
                e["cuong_do"] = _sim_num(a.get("cuong_do"), 0, 1, .6)
            elif t == "tan":
                e["con_lai"] = _sim_num(a.get("con_lai"), 0, 1, .2)
            elif t == "dun_nong":
                e["bat"] = bool(a.get("bat", True))
            elif t == "thu_khi":
                e["luong"] = _sim_num(a.get("luong"), .2, .95, .7)
                if not kit:
                    kit = {"tu": ids[0], "khi": "Khí", "mau": "#d9e8f0"}
            elif t == "lap_chung_cat":
                if not dist:
                    continue
                e["thoi_gian"] = e.get("thoi_gian", 3)
            elif t == "chung_cat":
                if not dist:
                    continue
                e.update(luong=_sim_num(a.get("luong"), .3, .95, .7), nhiet=dist["nhiet"], thoi_gian=e.get("thoi_gian", 7))
            elif t == "que_dom":
                e["ket_qua"] = a.get("ket_qua") if a.get("ket_qua") in ("bung_chay", "no_nho", "tat") else "bung_chay"
            acts.append(e)
        nact += len(acts)
        steps.append({"tieu_de": str(s.get("tieu_de") or "")[:40], "mo_ta": str(s.get("mo_ta") or "")[:320], "thoi_gian": _sim_num(s.get("thoi_gian"), 3, 10, 5), "hanh_dong": acts})
    if not steps or not nact:
        return None, "Chưa lập được kịch bản có hiện tượng quan sát được, hãy mô tả thí nghiệm cụ thể hơn."
    if dist:   # bảo đảm trình tự: lắp bộ chưng cất trước khi đun, có đèn cồn để đun
        lapped = heated = False
        for s in steps:
            kinds = [a["loai"] for a in s["hanh_dong"]]
            if "lap_chung_cat" in kinds:
                lapped = True
            elif not lapped and ("dun_nong" in kinds or "chung_cat" in kinds):
                s["hanh_dong"].insert(0, {"loai": "lap_chung_cat", "dung_cu": dist["tu"], "chat": "", "dong_thoi": False, "thoi_gian": 3}); lapped = True
            if "dun_nong" in kinds:
                heated = True
            elif not heated and "chung_cat" in kinds:
                pos = next((i + 1 for i, x in enumerate(s["hanh_dong"]) if x["loai"] == "lap_chung_cat"), 0); s["hanh_dong"].insert(pos, {"loai": "dun_nong", "dung_cu": dist["tu"], "chat": "", "dong_thoi": False, "bat": True}); heated = True
    if not kit:  # que đóm chỉ có nghĩa khi có ống thu khí
        for s in steps:
            s["hanh_dong"] = [a for a in s["hanh_dong"] if a["loai"] != "que_dom"]
    else:
        kit = {"tu": kit.get("tu"), "khi": str(kit.get("khi") or "Khí")[:8], "mau": _sim_col(kit.get("mau"), "#d9e8f0")}
    out = {"ten": str(raw.get("ten") or "Thí nghiệm")[:90], "dung_cu": vessels, "thu_khi": kit, "chung_cat": dist, "ct": _sim_ct(raw.get("ct")), "buoc": steps,
           "hien_tuong": [str(x)[:140] for x in (raw.get("hien_tuong") or [])[:6]], "phuong_trinh": str(raw.get("phuong_trinh") or "")[:140],
           "giai_thich": str(raw.get("giai_thich") or "")[:300], "an_toan": [str(x)[:140] for x in (raw.get("an_toan") or [])[:4]],
           "chat_tham_gia": _sim_species(raw.get("chat_tham_gia")), "san_pham": _sim_species(raw.get("san_pham"))}
    return out, None


def _formula_atoms(f):
    """Đếm nguyên tử trong công thức như Cu(OH)2, Al2(SO4)3. Trả về dict hoặc None nếu không đọc được (ion, ngậm nước...)."""
    f = re.sub(r"\((?:aq|s|l|g|k|r|khí|rắn|lỏng)\)", "", f.replace("↑", "").replace("↓", "").strip(), flags=re.I)
    if not f or not re.fullmatch(r"(?:[A-Z][a-z]?|\d+|[()\[\]])+", f):
        return None
    stack, i = [{}], 0
    while i < len(f):
        c = f[i]
        if c in "([":
            stack.append({}); i += 1
        elif c in ")]":
            if len(stack) < 2:
                return None
            grp = stack.pop(); i += 1
            m = re.match(r"\d+", f[i:]); n = int(m.group()) if m else 1
            i += len(m.group()) if m else 0
            for k, v in grp.items():
                stack[-1][k] = stack[-1].get(k, 0) + v * n
        elif c.isupper():
            m = re.match(r"[A-Z][a-z]?", f[i:]); el = m.group(); i += len(el)
            m = re.match(r"\d+", f[i:]); n = int(m.group()) if m else 1
            i += len(m.group()) if m else 0
            stack[-1][el] = stack[-1].get(el, 0) + n
        else:
            return None
    return stack[0] if len(stack) == 1 else None


def _equation_side(side):
    tot = {}
    for term in re.split(r"\s+\+\s+", side.strip()):
        m = re.match(r"^(\d+)?\s*(.+)$", term.strip())
        if not m:
            return None
        n = int(m.group(1) or 1); at = _formula_atoms(m.group(2))
        if at is None:
            return None
        for k, v in at.items():
            tot[k] = tot.get(k, 0) + v * n
    return tot


def sim_balance(sc):
    """True/False nếu đọc được phương trình ở dạng chữ (công thức thường) và đếm nguyên tử hai vế; None nếu không chắc.
    Không dựa vào SMILES do AI viết vì SMILES của chất vô cơ hay sai, gây cảnh báo nhầm."""
    eq = str(sc.get("phuong_trinh") or "")
    parts = re.split(r"\s*(?:->|-->|→|⟶|=>|=)\s*", eq)
    if len(parts) != 2 or "⇌" in eq:
        return None
    l, r = _equation_side(parts[0]), _equation_side(parts[1])
    return None if l is None or r is None else l == r


def sim_html(sc, custom=None):
    if custom and custom.get("on"):
        sc = {**sc, "buoc": [{**s, "thoi_gian_cung": custom["d"][i]} for i, s in enumerate(sc["buoc"]) if i < len(custom["d"])] + sc["buoc"][len(custom["d"]):], "thoi_gian_ket": custom.get("end")}
    data = {k: v for k, v in sc.items() if k in ("ten", "dung_cu", "thu_khi", "chung_cat", "ct", "buoc", "hien_tuong", "phuong_trinh", "giai_thich", "am_ket", "am_ket_dur", "thoi_gian_ket")}
    return SIM_TEMPLATE.replace("__DATA__", json.dumps(data, ensure_ascii=False).replace("</", "<\\/"))


def _sim_set(txt):
    st.session_state.sim_q = txt


def _mp3_seconds(data):
    try:
        from mutagen.mp3 import MP3
        return float(MP3(io.BytesIO(data)).info.length)
    except Exception:
        return len(data) * 8 / 32000.0   # gTTS xuất khoảng 32 kbps


def sim_attach_gtts(sc):
    """Giọng dự phòng ĐỒNG NHẤT: thu toàn bộ lời dẫn bằng một giọng Google tiếng Việt (gTTS) cho mọi bước và màn kết luận.
    Trả về (kịch bản, số đoạn thu được); chỉ có ý nghĩa khi thu đủ mọi đoạn."""
    out, ok = {**sc, "buoc": [dict(x) for x in sc["buoc"]]}, 0
    for x in out["buoc"]:
        x.pop("am", None); x.pop("am_dur", None)
    out.pop("am_ket", None); out.pop("am_ket_dur", None)
    items = [(x, "am", sim_spoken(x["mo_ta"])) for x in out["buoc"] if x.get("mo_ta")]
    items.append((out, "am_ket", sim_spoken("Kết luận. " + ". ".join(sc.get("hien_tuong", [])[:5]) + ". " + sc.get("giai_thich", ""))))
    for tgt, key, text in items:
        try:
            b64 = tts_mp3(text, "vi")
            tgt[key], tgt[key + "_dur"] = "data:audio/mpeg;base64," + b64, _mp3_seconds(base64.b64decode(b64)); ok += 1
        except Exception:
            break
    return out, ok


def _sim_voice(sc):
    """Giọng đọc lời dẫn, luôn đồng nhất cả phim: ưu tiên Gemini (tự nhiên); thiếu đoạn nào thì cả phim dùng giọng Google tiếng Việt;
    cuối cùng mới là giọng của trình duyệt (khi không có tệp giọng nào)."""
    if over_quota():
        return sc
    need = sum(1 for x in sc["buoc"] if x.get("mo_ta")) + 1
    with st.spinner("Đang thu giọng đọc tự nhiên…"):
        sc2, ok = sim_attach_audio(sc)
        if ok >= need:
            st.session_state.n += 1
            return sc2
        sc3, ok3 = sim_attach_gtts(sc)
    return sc3 if ok3 >= need else sc


def _sim_finish(sc):
    """Lưu kịch bản vào phiên và tự thu giọng đọc AI cho lời dẫn."""
    for k in [k for k in st.session_state if str(k).startswith("sim_d_")]:
        del st.session_state[k]
    st.session_state.sim_custom = None
    sc = _sim_voice(sc)
    st.session_state.sim = sc
    log_result(sc["ten"][:60], "Mô phỏng")


def _sim_make(top, q):
    key = sim_match_builtin(q)
    if key:
        _sim_finish({k: v for k, v in SIM_BUILTINS[key].items() if k != "kw"})
        return
    if over_quota():
        show_top_error(top, "Bạn đã dùng hết số lượt của phiên này. Hãy tải lại trang để tiếp tục.")
        return
    with st.spinner("Đang lập kịch bản và dựng phim…"):
        try:
            sc, err = sim_clean(ask_ai([SIM_PROMPT.replace("__Q__", q.replace('"', "'"))], temperature=0.2, lang_note=False))
            st.session_state.n += 1
        except Exception as e:
            show_top_error(top, "Có lỗi khi lập kịch bản, hãy thử lại.", e)
            return
    if err:
        st.session_state.sim = None
        show_top_error(top, err)
    else:
        _sim_finish(sc)


def _sim_ui(top):
    voice_text_input("sim_q", "Thí nghiệm cần mô phỏng", "Ví dụ: thủy phân etyl axetat trong môi trường axit")
    for row in range(0, len(SIM_EXAMPLES), 3):
        for c, e in zip(st.columns(3), SIM_EXAMPLES[row:row + 3]):
            c.button(e, key=f"sim_ex_{row}_{e[:6]}", on_click=_sim_set, args=(e,), width="stretch")
    with st.expander("⚗️ Phễu chiết: xem rõ từng thí nghiệm tách lớp"):
        if hasattr(st, "iframe"):
            st.iframe(tachlop.PAGE, height=tachlop.HEIGHT)
        else:
            components.html(tachlop.PAGE, height=tachlop.HEIGHT, scrolling=True)
    q = (st.session_state.get("sim_q") or "").strip()
    if st.button("Tạo mô phỏng", type="primary", disabled=not q, key="sim_go"):
        _sim_make(top, q)
    sc = st.session_state.get("sim")
    if not sc:
        return
    st.divider()
    custom = st.session_state.get("sim_custom")
    page = sim_html(sc, custom)
    if hasattr(st, "iframe"):
        st.iframe(page, height=800)
    else:
        components.html(page, height=800)
    with st.expander("⏱️ Chỉnh thời gian từng bước tùy ý"):
        with st.form("sim_time"):
            cur = custom or {}
            auto = st.checkbox("Tự động theo lời đọc (khuyên dùng)", value=not cur.get("on"))
            vals = []
            for i, s in enumerate(sc["buoc"]):
                dv = float(cur["d"][i]) if cur.get("on") and i < len(cur.get("d", [])) else sim_auto_dur(s)
                vals.append(st.number_input(f"Bước {i + 1}: {s.get('tieu_de', '')[:34]} (giây)", 2.0, 90.0, value=dv, step=0.5, key=f"sim_d_{i}"))
            endv = st.number_input("Màn kết luận (giây)", 3.0, 90.0, value=float(cur.get("end") or max(8.0, (sc.get("am_ket_dur") or 0) + 1)), step=0.5, key="sim_d_end")
            if st.form_submit_button("Áp dụng thời gian"):
                st.session_state.sim_custom = {"on": not auto, "d": vals, "end": endv}
                st.rerun()
        st.caption("Bỏ chọn “Tự động” rồi nhập số giây cho từng bước. Giọng đọc sẽ tự nhanh hoặc chậm lại cho vừa thời lượng. Muốn nhanh chậm cả phim, kéo thanh tốc độ ⏱ bên dưới phim.")
    bal = sim_balance(sc)
    if sc.get("phuong_trinh"):
        st.markdown("**Phương trình phản ứng:** " + html.escape(_sub(sc["phuong_trinh"].replace("->", "→"))))
        if bal is False:
            st.warning("Phương trình trong kịch bản **chưa cân bằng** theo hệ số đã nêu, hãy kiểm tra lại.")
    if sc.get("hien_tuong"):
        st.markdown("**Hiện tượng quan sát được:**\n" + "\n".join("- " + html.escape(x) for x in sc["hien_tuong"]))
    if sc.get("giai_thich"):
        st.markdown("**Giải thích:** " + html.escape(sc["giai_thich"]))
    if sc.get("an_toan"):
        st.warning("**An toàn khi làm thí nghiệm thật:** " + " • ".join(sc["an_toan"]))



# ---------------- Điều hướng ----------------
HOME = "Trang chủ"
ASSIST = "Trợ lý AI"
PRACTICE_TAB = "Luyện tập"
TEST_TAB = "Kiểm tra"
HISTORY_TAB = "Lịch sử tra cứu"
SECTIONS = [
    ("Công thức cấu tạo", "Công thức cấu tạo viết tay", "Chụp ảnh công thức vẽ tay kiểu SGK hoặc gõ công thức (C2H5OH) → tên gọi, khối lượng mol, tính chất, mô hình 3D.", structure_ui, "structure"),
    ("Phương trình phản ứng", "Phương trình phản ứng", "Đọc phương trình, cho biết loại phản ứng và kiểm tra đã cân bằng chưa.", reaction_ui, "flask"),
    ("Đồng phân", "Đồng phân", "Hỏi bằng tiếng Việt hoặc gõ công thức, máy sinh và đếm đồng phân chính xác.", isomer_ui, "isomer"),
    ("Dụng cụ hóa học", "Dụng cụ hóa học", "Chụp ảnh dụng cụ để biết tên, công dụng, cách dùng, hoặc gõ tên thí nghiệm để xem phim mô phỏng.", equipment_ui, "equipment"),
    ("Sơ đồ tư duy", "Sơ đồ tư duy", "Nhập chủ đề hoặc tên chất, máy vẽ sơ đồ để ôn tập, sửa được và tải về PowerPoint, draw.io.", mindmap_ui, "mind"),
]
LABELS = [x[0] for x in SECTIONS]
NAV_OPTS = [HOME, LABELS[0], "Mô phỏng liên kết"] + LABELS[1:] + [PRACTICE_TAB, TEST_TAB, HISTORY_TAB, ASSIST]
STRUCT, REACT, ISO, EQUIP, MIND = LABELS[0], LABELS[1], LABELS[2], LABELS[3], LABELS[4]

st.session_state.setdefault("nav", HOME)
st.session_state.setdefault("nav_side", HOME)


def _nav_disp(o):
    """Nhãn hiện trên menu thanh bên: dịch theo ngôn ngữ, thêm 🔒 nếu chưa đăng nhập (trừ Trang chủ)."""
    return tx(o, sep="\n") if (o == HOME or is_logged_in()) else "🔒 " + tx(o, sep="\n")


def _nav_key():
    """Khóa của menu thanh bên đổi theo ngôn ngữ và trạng thái đăng nhập, để menu luôn được vẽ mới (không giữ nhãn cũ)."""
    return f"nav_side_{i18n.lang()}_{int(is_logged_in())}"


def go(to):
    st.session_state.nav = to
    st.session_state[_nav_key()] = _nav_disp(to) if to in NAV_OPTS else None


def on_side():
    v = st.session_state.get(_nav_key())
    if v:
        back = {_nav_disp(o): o for o in NAV_OPTS}
        go(back.get(v, v))


def _fold(s):
    s = unicodedata.normalize("NFD", (s or "").lower().replace("đ", "d"))
    return "".join(c for c in s if unicodedata.category(c) != "Mn").strip()


def quick_lookup(text):
    """Đưa chuỗi người dùng nhập tới công cụ phù hợp. Trả về False nếu chuỗi rỗng."""
    t = (text or "").strip()
    if not t:
        return False
    if smiles_like(t):  # giống SMILES: phân tích cấu tạo ngay
        st.session_state.st_mode = "⌨️ Nhập công thức"
        st.session_state.st_smi = t
        st.session_state.pending_smi = t
        go(STRUCT)
        add_history(t, "Công thức", {"smi": t})
    elif is_simple_formula(t) and "C" in t:  # công thức phân tử hữu cơ: đếm đồng phân
        st.session_state.iso_q = t
        go(ISO)
        add_history(t, "Đồng phân")
    else:  # còn lại: hỏi trợ lý AI
        st.session_state.pending_chat = t
        go(ASSIST)
        add_history(t, "Hỏi đáp")
    return True


def on_quick():
    if not is_logged_in():
        st.session_state["_toast"] = tx("🔒 Vui lòng đăng nhập để sử dụng.", "🔒 Please log in to use this.")
        st.session_state.quick_in = ""
        return
    quick_lookup(st.session_state.get("quick_in", ""))
    st.session_state.quick_in = ""


SEARCH_KEYS = {
    STRUCT: "cong thuc cau tao smiles viet tay ctct ten goi khoi luong mol structure structural formula molar mass handwritten",
    REACT: "phuong trinh phan ung can bang loai phan ung reaction equation balance balanced redox",
    ISO: "dong phan dem dong phan cis trans quang hoc isomer isomers count",
    EQUIP: "dung cu hoa hoc thi nghiem ong nghiem binh cau equipment lab experiment simulation",
    MIND: "so do tu duy mindmap on tap mind map review",
    ASSIST: "tro ly ai hoi dap chat assistant ai help question",
    PRACTICE_TAB: "luyen tap bai tap cham diem giao bai practice exercise quiz homework",
    TEST_TAB: "kiem tra bai kiem tra thi test exam quiz",
    HISTORY_TAB: "lich su tra cuu history lookups",
}


def on_search():
    q = (st.session_state.get("gsearch") or "").strip()
    st.session_state.gsearch = ""
    if not q:
        return
    f = _fold(q)
    for lab, keys in SEARCH_KEYS.items():
        if f in _fold(lab) or (len(f) >= 3 and f in keys):
            go(lab)
            return
    quick_lookup(q)


def on_home_upload():
    f = st.session_state.get("home_up")
    if f is not None:
        st.session_state.pending_img = f.getvalue()
        go(STRUCT)


# ---------------- Lịch sử theo từng tab ----------------
KIND_TAB = {"Công thức": STRUCT, "Luyện tập": PRACTICE_TAB, "Phản ứng": REACT, "Đồng phân": ISO,
            "Dụng cụ": EQUIP, "Mô phỏng": EQUIP, "Sơ đồ": MIND, "Hỏi đáp": ASSIST}
HIST_SHOW = 30   # số lượt hiện trong mỗi tab


def rerun_hist(h):
    """Đưa một lượt cũ trở lại ô nhập của tab tương ứng (Công thức và Hỏi đáp tự chạy, Đồng phân chỉ điền sẵn)."""
    k, p = h.get("k"), h.get("p") or {}
    if k == "Công thức" and p.get("smi"):
        st.session_state.st_mode = "⌨️ Nhập công thức"
        st.session_state.st_smi = p["smi"]
        st.session_state.pending_smi = p["smi"]
        go(STRUCT)
    elif k == "Đồng phân":
        st.session_state.iso_q = h.get("q", "")
        go(ISO)
    elif k == "Hỏi đáp":
        st.session_state.pending_chat = h.get("q", "")
        go(ASSIST)


def open_saved(h):
    """Mở lại kết quả đã lưu của một lượt: nạp vào đúng tab, KHÔNG gọi AI."""
    k = h.get("k")
    if k == "Công thức":
        rerun_hist(h)
        return
    d = load_result(h)
    if not d:
        st.session_state["_toast"] = tx("Kết quả của lượt này không còn lưu. Hãy tra lại.", "This result is no longer saved. Please look it up again.")
        rerun_hist(h)
        return
    if k == "Hỏi đáp":
        qa = d.get("qa") or [h.get("q", ""), ""]
        st.session_state.chat = [{"role": "user", "text": qa[0]}, {"role": "assistant", "text": qa[1]}]
    elif k == "Đồng phân":
        for key in ("iso", "iso_nm", "iso_und"):
            st.session_state[key] = d.get(key)
        st.session_state.iso_nm = st.session_state.iso_nm or {}
    elif k == "Mô phỏng":
        st.session_state.eq_mode = "Mô phỏng thí nghiệm"
        for _k in [_k for _k in st.session_state if str(_k).startswith("sim_d_")]:
            del st.session_state[_k]
        st.session_state.sim = d.get("sim")
        st.session_state.sim_custom = None
    elif k == "Dụng cụ":
        st.session_state.eq_mode = "Nhận biết dụng cụ"
        st.session_state.eq = d.get("eq")
    elif k == "Phản ứng":
        st.session_state.rx = d.get("rx")
    elif k == "Sơ đồ":
        st.session_state.mm = d.get("mm")
        if st.session_state.mm:
            st.session_state.mm["rev"] = int(time.time() * 1000)
    go(KIND_TAB.get(k, STRUCT))


def has_saved(h):
    return bool((h.get("p") or {}).get("rid"))


def can_rerun(h):
    k = h.get("k")
    return has_saved(h) or (k == "Công thức" and bool((h.get("p") or {}).get("smi"))) or k in ("Đồng phân", "Hỏi đáp")


def _locked_msg():
    st.session_state["_toast"] = tx("🔒 Giáo viên đang khóa nút xóa lịch sử cho đến hạn nộp bài.", "🔒 Your teacher has locked history clearing until the due date.")


def clear_tab_hist(kinds):
    if student_name():
        return
    if _clear_locked():
        _locked_msg()
        return
    rids = [(h.get("p") or {}).get("rid") for h in st.session_state.hist if h.get("k") in kinds]
    for r in rids:
        st.session_state.get("_snaps", {}).pop(r, None)
    if student_name() and any(rids):
        try:
            cr.clear_results(cur_auth(), student_name(), [r for r in rids if r])
        except OSError:
            pass
    st.session_state.hist[:] = [h for h in st.session_state.hist if h.get("k") not in kinds]
    who = student_name()
    if who:
        try:
            cr.clear_history(cur_auth(), who, kinds)
        except OSError:
            pass


def clear_all_hist():
    if student_name():
        return
    if _clear_locked():
        _locked_msg()
        return
    st.session_state.pop("_snaps", None)
    if student_name():
        try:
            cr.clear_results(cur_auth(), student_name())
        except OSError:
            pass
    st.session_state.hist.clear()
    who = student_name()
    if who:
        try:
            cr.clear_history(cur_auth(), who)
        except OSError:
            pass


def tab_history_ui(tab):
    """Khung gập cuối mỗi tab: các lượt tra cứu của học sinh ở đúng tab này, tra lại, tải CSV, xóa."""
    kinds = [k for k, t in KIND_TAB.items() if t == tab]
    who = student_name()
    items = [h for h in st.session_state.hist if h.get("k") in kinds]
    with st.expander(f'{tx("🕘 Lịch sử tra cứu ở tab này", "🕘 Lookup history in this tab")} · {len(items)}'):
        if who:
            st.caption(tx(f"Đang lưu lịch sử cho: {who}", f"Saving history for: {who}"))
        else:
            st.caption(tx("Bạn đang dùng với tư cách khách: lịch sử chỉ lưu trong phiên này. Đăng nhập để lưu cho lần sau.",
                          "You are a guest: history is kept for this session only. Log in to keep it for next time."))
        if not items:
            st.caption(tx("Chưa có lượt tra cứu nào ở tab này.", "No lookups in this tab yet."))
            return
        for i, h in enumerate(items[:HIST_SHOW]):
            c1, c2 = st.columns([5, 1.6], vertical_alignment="center")
            when = f'{h.get("d", "")} {h.get("t", "")}'.strip()
            c1.markdown(f'**{html.escape(h.get("q", "")[:90])}**<br><small>{html.escape(when)} · {html.escape(tx(h.get("k", "")))}</small>',
                        unsafe_allow_html=True)
            if has_saved(h):
                c2.button(tx("👁️ Xem lại", "👁️ View again"), key=f"th_{tab}_{i}", on_click=open_saved, args=(h,))
            elif can_rerun(h):
                c2.button(tx("↻ Tra lại", "↻ Look up again"), key=f"th_{tab}_{i}", on_click=rerun_hist, args=(h,))
        if len(items) > HIST_SHOW:
            st.caption(tx(f"Hiện {HIST_SHOW} lượt mới nhất trong {len(items)} lượt (tệp CSV có đủ).",
                          f"Showing the latest {HIST_SHOW} of {len(items)} (the CSV has all of them)."))
        a, b = st.columns(2)
        a.download_button(tx("⬇️ Tải lịch sử (CSV)", "⬇️ Download history (CSV)"),
                          hs.to_csv([(who or "khách", h) for h in items], tab_of=lambda k: KIND_TAB.get(k, "")),
                          file_name=f"lich_su_{hs.slug(who) or 'khach'}.csv", mime="text/csv", key=f"thd_{tab}")
        if not who:  # học sinh đăng nhập không được xóa lịch sử
            b.button(tx("🗑️ Xóa lịch sử tab này", "🗑️ Clear this tab's history"), key=f"thc_{tab}", on_click=clear_tab_hist, args=(kinds,), disabled=_clear_locked())




def practice_progress(prof):
    """Tiến độ luyện tập: số câu đã nộp, đúng và sai. Làm đúng hay sai đều tính là đã làm."""
    prof = prof or {}
    done, solved = prof.get("done", 0), prof.get("solved", 0)
    return {"done": done, "right": solved, "wrong": max(0, done - solved)}


_KQ_LABEL = {"dung": ("✅", "Đúng", "Correct"), "dong_phan": ("❌", "Sai: vẽ đồng phân khác", "Wrong: a different isomer"),
             "sai_cong_thuc": ("❌", "Sai công thức phân tử", "Wrong molecular formula"),
             "loi": ("❌", "Công thức có lỗi", "The formula has errors"), "sai": ("❌", "Sai", "Wrong")}


def practice_review_ui():
    """Học sinh xem lại từng bài luyện tập đã làm: bài làm của mình, đúng hay sai ở mỗi lần nộp, và đáp án khi đã hoàn thành."""
    try:
        _bn = bank_by_name()
        subs = [r for r in cr.submissions(cur_auth()) if r["q"].partition(":")[2] in _bn]
    except Exception:
        return
    if not subs:
        return
    by = {}
    for r in sorted(subs, key=lambda r: r["ts"]):
        by.setdefault(r["q"], []).append(r)
    st.markdown("#### " + tx("Xem lại bài đã làm", "Review my exercises"))
    for qk, rows in sorted(by.items(), key=lambda kv: kv[1][-1]["ts"], reverse=True):
        k, _, n = qk.partition(":")
        ten, smi, alias = _bn[n]
        mt = Chem.MolFromSmiles(smi)
        ok = any(r["result"] == "dung" for r in rows)
        finished = ok or len(rows) >= MAX_TRIES
        kind = tx("vẽ công thức", "draw formula") if k == "draw" else tx("gọi tên", "name it")
        head = f"{'✅' if ok else '❌'} {ten} · {kind} · {rows[-1]['ts'][:16]}"
        with st.expander(head):
            for r in rows:
                ic, vi, en = _KQ_LABEL.get(r["result"], ("❌", "Sai", "Wrong"))
                st.markdown(f"{tx('Lần', 'Attempt')} {r['attempt']}: `{r['given'] or '—'}` → {ic} **{tx(vi, en)}**")
            if k == "draw" and rows[-1]["given"]:
                im, cap_ = draw_given(rows[-1]["given"])
                st.caption(tx("Hình em vẽ ở lần nộp cuối:", "Your drawing from the last attempt:") + (f" ({cap_})" if cap_ else ""))
                st.image(im)
            if finished:
                st.markdown("**" + tx("Đáp án", "Answer") + "**")
                st.image(Draw.MolToImage(mt, size=(300, 200)))
                st.markdown(f"**{ten}** · {pretty(formula_of(mt))} · `{smi}`")
            else:
                st.caption(tx(f"Còn {MAX_TRIES - len(rows)} lần thử. Đáp án sẽ hiện khi em làm đúng hoặc dùng hết {MAX_TRIES} lần.",
                              f"{MAX_TRIES - len(rows)} attempts left. The answer shows once you get it right or use all {MAX_TRIES} attempts."))


def my_history_ui():
    """Lịch sử của chính học sinh đang dùng, gom từ mọi tab."""
    who = student_name()
    items = st.session_state.hist
    if who:
        st.caption(tx(f"Lịch sử của: {who}. Mọi lượt tra cứu được lưu theo tài khoản này.",
                      f"History of: {who}. Every lookup is saved to this account."))
    else:
        st.info(tx("Bạn đang dùng với tư cách khách: lịch sử chỉ lưu trong phiên này. Đăng nhập để lưu cho lần sau.",
                   "You are a guest: history is kept for this session only. Log in to keep it for next time."))
        if st.button(tx("🔐 Đăng nhập / Tham gia lớp", "🔐 Log in / Join a class"), key="mh_login", type="primary"):
            auth_dialog()
    pg = practice_progress(my_profile()) if who else None
    if pg:
        with st.container(key="mh_prog"):
            st.markdown(f"**{tx('Tiến độ luyện tập', 'Practice progress')}**")
            seg = lambda n, c, lab: (f'<div title="{html.escape(lab)}: {n}" style="width:{100 * n / pg["done"]:.3f}%;background:{c}"></div>' if n else "")
            if pg["done"]:   # thanh chia tỉ lệ đúng/sai trên số câu đã làm
                st.markdown(
                    '<div style="display:flex;height:18px;border-radius:9px;overflow:hidden;margin:.3rem 0 .9rem">'
                    + seg(pg["right"], "#22c55e", tx("Làm đúng", "Correct")) + seg(pg["wrong"], "#ef4444", tx("Làm sai", "Wrong"))
                    + '</div>', unsafe_allow_html=True)
            cards = [(tx("Đã làm", "Done"), pg["done"], "#38bdf8", tx("đúng + sai", "correct + wrong")),
                     (tx("Làm đúng", "Correct"), pg["right"], "#22c55e", tx("đã giải được", "solved")),
                     (tx("Làm sai", "Wrong"), pg["wrong"], "#ef4444", tx("chưa đúng", "not correct yet"))]
            st.markdown('<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:.7rem;margin-bottom:1.4rem">' + "".join(
                f'<div style="border:2px solid {c};background:{c}33;border-radius:.9rem;padding:.6rem .9rem;border-left-width:8px;color:#fff">'
                f'<div style="font-weight:800;font-size:1.05rem;color:{c};filter:brightness(1.25)">{html.escape(str(lab))}</div>'
                f'<div style="font-size:2.2rem;font-weight:800;line-height:1.2;color:#fff">{html.escape(str(v))}</div>'
                f'<div style="font-size:.9rem;color:#d5e9f3">{html.escape(str(sub))}</div></div>' for lab, v, c, sub in cards) + '</div>',
                unsafe_allow_html=True)
            n_look = sum(1 for h in items if h.get("k") != "Luyện tập")
            n_pr = sum(1 for h in items if h.get("k") == "Luyện tập")
            st.caption(tx(f"ℹ️ Tiến độ chỉ tính bài làm ở tab **Luyện tập** (nộp bài và được chấm). Tra cứu ở các tab khác không tính vào đây. "
                          f"Em đã tra cứu {n_look} lượt và nộp {n_pr} lượt luyện tập.",
                          f"ℹ️ Progress only counts exercises submitted in the **Practice** tab. Lookups in other tabs are not counted. "
                          f"You have {n_look} lookups and {n_pr} practice submissions."))
            if pg["done"] == 0:
                st.info(tx("Em chưa nộp bài luyện tập nào. Vào tab **Luyện tập**, chọn một đề rồi bấm **Nộp bài** để tiến độ bắt đầu tăng.",
                           "You have not submitted any practice yet. Open the **Practice** tab, pick an exercise and press **Submit** to start your progress."))
    if who:
        practice_review_ui()
    if not items:
        st.caption(tx("Chưa có lượt tra cứu nào.", "No lookups yet."))
        return
    tabs_all = [t for t in dict.fromkeys(KIND_TAB.values())]
    counts = {t: sum(1 for h in items if KIND_TAB.get(h.get("k")) == t) for t in tabs_all}
    cols = st.columns(len(tabs_all) + 1)
    cols[0].metric(tx("Tổng", "Total"), len(items))
    for col, t in zip(cols[1:], tabs_all):
        col.metric(tx(t), counts[t])
    f1, f2 = st.columns(2)
    pick = f1.multiselect(tx("Lọc theo tab", "Filter by tab"), tabs_all, format_func=tx, key="mh_tabs")
    day = f2.selectbox(tx("Lọc theo ngày", "Filter by date"), [""] + sorted({h.get("d", "") for h in items}, reverse=True),
                       format_func=lambda d: d or tx("Tất cả", "All"), key="mh_day")
    shown = [h for h in items if (not pick or KIND_TAB.get(h.get("k")) in pick) and (not day or h.get("d") == day)]
    st.dataframe([{tx("Ngày", "Date"): h.get("d", ""), tx("Giờ", "Time"): h.get("t", ""), "Tab": tx(KIND_TAB.get(h.get("k"), "")),
                   tx("Loại", "Type"): tx(h.get("k", "")), tx("Nội dung tra cứu", "Lookup"): h.get("q", "")} for h in shown],
                 hide_index=True, width="stretch")
    saved = [h for h in shown if has_saved(h)]
    if saved:
        s1, s2 = st.columns([4, 1.6], vertical_alignment="bottom")
        idx = s1.selectbox(tx("Mở lại kết quả đã lưu", "Reopen a saved result"), range(len(saved[:HIST_SHOW])),
                           format_func=lambda i: f'{saved[i].get("d", "")} {saved[i].get("t", "")} · {tx(saved[i].get("k", ""))} · {saved[i].get("q", "")[:50]}', key="mh_open")
        s2.button(tx("👁️ Xem lại", "👁️ View again"), key="mh_open_go", on_click=open_saved, args=(saved[idx],))
    a, b = st.columns(2)
    a.download_button(tx("⬇️ Tải lịch sử (CSV)", "⬇️ Download history (CSV)"), hs.to_csv([(who or "khách", h) for h in shown], tab_of=lambda k: KIND_TAB.get(k, "")),
                      file_name=f"lich_su_{hs.slug(who) or 'khach'}.csv", mime="text/csv", key="mh_dl")
    b.button(tx("🗑️ Xóa toàn bộ lịch sử của tôi", "🗑️ Clear all my history"), key="mh_clear", on_click=clear_all_hist, disabled=_clear_locked())


def _t_class_pick(key):
    """Chọn lớp (mã lớp). Trả về mã hoặc None nếu chưa có lớp."""
    try:
        cl = cr.classes(cur_auth())
    except OSError:
        st.error(tx("Không đọc được danh sách lớp: ", "Cannot read the class list: ") + hs.last_error)
        return None
    if not cl:
        st.info(tx("Chưa có lớp nào. Tạo lớp ở mục \"Lớp & tài khoản\".", "No classes yet. Create one under \"Classes\"."))
        return None
    names = dict(cl)
    return st.selectbox(tx("Lớp", "Class"), list(names), format_func=lambda c: f"{c} · {names[c]}", key=key)


def _legacy_classes_ui():
    """Lớp tạo từ bản cũ chưa có giáo viên phụ trách: quản trị giao cho giáo viên; khi chưa có mã chung thì giáo viên tự nhận."""
    au = cur_auth()
    try:
        old = cr.unowned_classes(au, force=True)
        if not old:
            return
        admin = cr.is_admin(au)
        tl = cr.teacher_list(au) if admin else []
    except OSError:
        return
    with st.expander(tx(f"🗂️ Lớp cũ chưa có giáo viên phụ trách ({len(old)})", f"🗂️ Older classes with no teacher yet ({len(old)})")):
        st.caption(tx("Các lớp này tạo trước khi có phân quyền theo giáo viên. " + ("Chọn giáo viên phụ trách cho từng lớp." if admin else "Bấm Nhận lớp nếu lớp là của bạn."),
                      "These classes predate per-teacher ownership. " + ("Choose the teacher in charge." if admin else "Press Claim if the class is yours.")))
        for c, n in old:
            a, b, d = st.columns([3, 3, 1.4], vertical_alignment="center")
            a.markdown(f"**{html.escape(c)}** · {html.escape(n)}")
            if admin:
                opts = [("*", tx("Quản trị (mã chung)", "Admin (shared code)"))] + [(t, nm) for nm, t in tl]
                pick = b.selectbox(tx("Giáo viên", "Teacher"), [o[0] for o in opts], format_func=lambda t, o=dict(opts): o[t], key=f"lg_t_{c}", label_visibility="collapsed")
            else:
                pick = None
            if d.button(tx("Giao lớp" if admin else "Nhận lớp", "Assign" if admin else "Claim"), key=f"lg_b_{c}"):
                try:
                    cr.assign_class_owner(au, c, pick)
                    st.rerun()
                except (OSError, cr.Denied) as e:
                    st.error(str(e))


def teacher_classes_ui():
    _legacy_classes_ui()
    st.markdown("#### " + tx("Tạo lớp", "Create a class"))
    a, b, c = st.columns([2, 3, 1.5], vertical_alignment="bottom")
    code = a.text_input(tx("Mã lớp (VD 10A1)", "Class code (e.g. 10A1)"), key="tc_code", max_chars=20)
    name = b.text_input(tx("Tên lớp", "Class name"), key="tc_name", max_chars=60)
    if c.button(tx("Tạo lớp", "Create"), key="tc_make"):
        try:
            if cr.create_class(cur_auth(), code, name, _now().strftime("%Y-%m-%d %H:%M")):
                st.success(tx(f"Đã tạo lớp {cr.norm_code(code)}. Học sinh đăng nhập bằng mã lớp này.", f"Class {cr.norm_code(code)} created."))
            else:
                st.error(tx("Mã lớp không hợp lệ (2-20 ký tự chữ, số, - hoặc _) hoặc đã tồn tại.", "Invalid or duplicate class code."))
        except OSError:
            st.error(hs.last_error)
    cls = _t_class_pick("tc_pick")
    if not cls:
        return
    try:
        stu = cr.students(cur_auth(), cls)
    except OSError:
        st.error(hs.last_error)
        return
    st.markdown("#### " + tx(f"Học sinh lớp {cls} ({len(stu)})", f"Students of {cls} ({len(stu)})"))
    st.caption(tx("Học sinh tự tạo tài khoản lần đầu đăng nhập (mã lớp + tên + PIN tự đặt). Quên PIN thì đặt lại ở đây.",
                  "Students create their own account at first login (class code + name + PIN). Reset a forgotten PIN here."))
    if stu:
        who = st.selectbox(tx("Học sinh", "Student"), stu, key="tc_stu")
        if st.button(tx("Đặt lại PIN (xóa tài khoản, giữ lịch sử và bài nộp)", "Reset PIN (delete account, keep history and submissions)"), key="tc_reset"):
            try:
                st.success(tx(f"Đã đặt lại {who}. Em đăng nhập lại và đặt PIN mới.", f"{who} reset. They can log in and choose a new PIN.")
                          if cr.reset_pin(cur_auth(), cls, who) else tx("Không tìm thấy.", "Not found."))
            except OSError:
                st.error(hs.last_error)
    with st.expander(tx("Xóa cả lớp", "Delete the whole class")):
        if st.checkbox(tx(f"Tôi chắc chắn muốn xóa lớp {cls} cùng tài khoản, bài giao và bài nộp", f"I am sure I want to delete class {cls} with accounts, assignments and submissions"), key="tc_sure"):
            if st.button(tx("Xóa lớp", "Delete class"), key="tc_del"):
                try:
                    cr.delete_class(cur_auth(), cls)
                    st.session_state["tc_sure"] = False
                    st.rerun()
                except OSError:
                    st.error(hs.last_error)


def ai_draft_activities(files):
    """Gemini đọc tệp Word/PDF đã chọn và đề xuất hoạt động (bản nháp). Giới hạn 5 lần mỗi phiên để giữ hạn mức."""
    parts = []
    for f in files or []:
        e = cr.ext_of(f.name)
        try:
            t = cr.docx_text(f.getvalue()) if e == "docx" else cr.pdf_text(f.getvalue()) if e == "pdf" else f.getvalue().decode("utf-8", "ignore") if e == "txt" else ""
        except Exception:
            t = ""
        if t and t.strip():
            parts.append(f"[{f.name}]\n{t}")
    if not parts:
        raise ValueError("Chưa đọc được văn bản: hãy chọn tệp Word (.docx), PDF có chữ hoặc .txt.")
    if st.session_state.get("_ai_drafts", 0) >= 5:
        raise ValueError("Đã dùng 5 lần gợi ý AI trong phiên này. Hãy chỉnh tay hoặc tải lại trang.")
    st.session_state["_ai_drafts"] = st.session_state.get("_ai_drafts", 0) + 1
    models = [MODEL] + ([st.secrets.get("GEMINI_FALLBACK_MODEL", "gemini-3.5-flash-lite")] if st.secrets.get("GEMINI_FALLBACK_MODEL", "gemini-3.5-flash-lite") != MODEL else [])
    last = None
    for m in models:
        for i in range(2):
            try:
                r = get_client().models.generate_content(model=m, contents=cr.ai_prompt("\n\n".join(parts)), config=types.GenerateContentConfig(response_mime_type="application/json"))
                return cr.parse_ai_activities(r.text)
            except ValueError as e:
                last = e
            except (errors.ServerError, errors.ClientError) as e:
                last = e
                time.sleep(2 * (i + 1))
    raise ValueError("Không gọi được AI lúc này, hãy thử lại sau." if not isinstance(last, ValueError) else str(last))


def ai_activities_block(files):
    """Khối soạn hoạt động khi giao bài: giáo viên chỉnh tay hoặc nhờ AI đề xuất, rồi xác nhận trước khi giao. Trả về danh sách hoạt động."""
    with st.expander(tx("🧩 Chia bài thành các hoạt động (tùy chọn)", "🧩 Split into activities (optional)"), expanded=bool(st.session_state.get("ta_ai_draft"))):
        if st.button(tx("🤖 AI đề xuất hoạt động từ tệp đã chọn"), key="ta_ai_go", disabled=not files):
            with st.spinner(tx("AI đang đọc tài liệu…")):
                try:
                    acts, qs = ai_draft_activities(files)
                    st.session_state["ta_ai_draft"], st.session_state["ta_ai_qs"] = acts, qs
                    st.session_state["_ta_ai_n"] = st.session_state.get("_ta_ai_n", 0) + 1
                    st.session_state["ta_ai_ok"] = False
                except ValueError as e:
                    st.error(str(e))
        if not files:
            st.caption(tx("Chọn tệp Word/PDF ở trên để nhờ AI đề xuất, hoặc nhập tay bên dưới."))
        draft = st.session_state.get("ta_ai_draft")
        if draft:
            st.warning(tx("Đây là BẢN NHÁP do AI đề xuất, chưa giao cho học sinh. Hãy sửa lại bảng bên dưới rồi tick xác nhận."))
        acts = activities_editor_ui(f"ta_acts_{st.session_state.get('_ta_ai_n', 0)}", draft)
        if draft:
            st.checkbox(tx("Tôi đã xem lại và đồng ý với các hoạt động này"), key="ta_ai_ok")
            st.checkbox(tx("Dùng câu hỏi AI làm bài trắc nghiệm trong app cho các hoạt động có câu hỏi (tôi đã kiểm tra đáp án)"), key="ta_ai_useq")
            qs = st.session_state.get("ta_ai_qs", {})
            if any(qs.values()):
                with st.expander(tx("📝 Câu hỏi AI đề xuất (bản nháp, cần kiểm tra đáp án)")):
                    lines = []
                    for n, items in qs.items():
                        lines.append(f"## {n}")
                        for i, q in enumerate(items, 1):
                            lines.append(f"Câu {i} [{_LV[q['level']]}]. {q['q']}" + "".join(f"\n   {o}" for o in q["options"]) + f"\n   Đáp án đề xuất: {q['answer']}")
                    txt = "\n".join(lines)
                    st.text(txt)
                    st.download_button(tx("⬇️ Tải câu hỏi nháp (.txt)"), txt.encode("utf-8"), file_name="cau_hoi_nhap_AI.txt", key="ta_ai_dl")
                    st.caption(tx("Đáp án do AI đề xuất, không dùng làm đáp án chấm điểm khi chưa kiểm tra. Câu có công thức hóa học nên đối chiếu thêm bằng ngân hàng đề/RDKit."))
        else:
            st.caption(tx("Mỗi dòng là một hoạt động. Học sinh làm xong từng hoạt động; giáo viên xem tiến độ cả lớp ở tab Kết quả."))
    return acts


def bank_teacher_ui():
    """Giáo viên thêm/xóa chất trong ngân hàng và chọn chất + dạng bài để giao. Trả về danh sách câu [{"k","n"}]."""
    with st.expander(tx("🧪 Quản lý ngân hàng chất (thêm chất mới)", "🧪 Manage the compound bank (add compounds)")):
        st.caption(tx("Chất thêm ở đây dùng được cho mọi lớp. Công thức viết bằng SMILES, ví dụ etanol là CCO, axit axetic là CC(=O)O.",
                      "Compounds added here are available to every class. Write the formula as SMILES, e.g. ethanol is CCO."))
        n1, n2, n3 = st.columns([2, 2, 2])
        nm = n1.text_input(tx("Tên chất (theo SGK)", "Compound name"), key="bk_name", max_chars=60, placeholder="vd: axit butanoic")
        sm = n2.text_input(tx("SMILES", "SMILES"), key="bk_smi", max_chars=120, placeholder="vd: CCCC(=O)O")
        al = n3.text_input(tx("Tên gọi khác (cách nhau dấu ;)", "Other names (separated by ;)"), key="bk_alias", max_chars=120, placeholder="vd: axit butiric")
        mol_ = Chem.MolFromSmiles(sm.strip()) if sm.strip() else None
        if sm.strip() and mol_ is None:
            st.error(tx("SMILES không hợp lệ, hãy kiểm tra lại.", "Invalid SMILES, please check it."))
        elif mol_ is not None:
            c1, c2 = st.columns([1, 3])
            c1.image(Draw.MolToImage(mol_, size=(220, 150)))
            c2.markdown(f"**{tx('Công thức phân tử', 'Molecular formula')}:** {pretty(formula_of(mol_))}")
        if st.button(tx("➕ Thêm chất", "➕ Add compound"), key="bk_add", disabled=not (nm.strip() and mol_ is not None)):
            nm_ = re.sub(r"\s+", " ", nm.strip())
            if nm_ in bank_by_name():
                st.error(tx("Tên này đã có trong ngân hàng.", "This name is already in the bank."))
            else:
                try:
                    hs.tbl_append(BANK_TABLE, BANK_HEAD, [nm_, sm.strip(), al.strip(), _now().strftime("%Y-%m-%d %H:%M")])
                    st.session_state["_toast"] = tx(f"Đã thêm chất {nm_}.", f"Added {nm_}.")
                    for k_ in ("bk_name", "bk_smi", "bk_alias"):
                        st.session_state.pop(k_, None)
                    st.rerun()
                except OSError:
                    st.error(hs.last_error)
        mine = bank_custom()
        if mine:
            st.markdown("**" + tx(f"Chất giáo viên đã thêm ({len(mine)})", f"Compounds added by teachers ({len(mine)})") + "**")
            for i, (n_, s_, a_) in enumerate(mine):
                r1, r2 = st.columns([5, 1], vertical_alignment="center")
                r1.markdown(f"{n_} · `{s_}`" + (f" · {', '.join(a_)}" if a_ else ""))
                if r2.button("🗑️", key=f"bk_del_{i}", help=tx("Xóa chất này khỏi ngân hàng", "Remove from the bank")):
                    try:
                        keep = [r for r in hs.tbl_read(BANK_TABLE, BANK_HEAD, force=True) if (list(r) + [""])[0].strip() != n_]
                        hs.tbl_write(BANK_TABLE, BANK_HEAD, keep)
                        st.rerun()
                    except OSError:
                        st.error(hs.last_error)
    with st.expander(tx("📚 Chọn câu từ ngân hàng chất (vẽ công thức / gọi tên)", "📚 Pick questions from the compound bank (draw / name)")):
        names = [b[0] for b in bank_all()]
        picked = st.multiselect(tx("Chất", "Compounds"), names, key="bk_pick", placeholder=tx("Chọn một hoặc nhiều chất", "Choose one or more"))
        kinds = st.multiselect(tx("Dạng bài", "Exercise type"), list(PRACTICE_KINDS), default=list(PRACTICE_KINDS), key="bk_kinds",
                               format_func=lambda k: PRACTICE_KINDS[k])
        qs_ = [{"k": k, "n": n} for n in picked for k in kinds]
        st.caption(tx(f"Sẽ giao {len(qs_)} câu ({len(picked)} chất × {len(kinds)} dạng).", f"{len(qs_)} questions will be assigned ({len(picked)} compounds × {len(kinds)} types)."))
    return qs_


def teacher_assign_ui():
    cls = _t_class_pick("ta_cls")
    if not cls:
        return
    st.markdown("#### " + tx("Giao bài mới", "New assignment"))
    title = st.text_input(tx("Tên bài", "Title"), key="ta_title", max_chars=100, placeholder=tx("VD: Kiểm tra 15 phút - Hóa 12", "e.g. 15-minute quiz"))
    kind = st.text_input(tx("Dạng bài", "Type"), key="ta_kind_txt", max_chars=40,
                         placeholder=tx("VD: Trắc nghiệm, Kiểm tra 15 phút, Ôn tập, Bài tập về nhà", "e.g. Multiple choice, 15-minute quiz, Homework"))
    d1, d2 = st.columns(2)
    due_on = d1.checkbox(tx("Đặt hạn nộp", "Set a due date"), key="ta_due_on")
    due = d2.date_input(tx("Hạn nộp", "Due date"), key="ta_due", disabled=not due_on)
    minutes = st.number_input(tx("⏱️ Thời gian làm bài (phút, 0 = không giới hạn)", "⏱️ Time limit (minutes, 0 = none)"), 0, 300, 0, step=5, key="ta_mins",
                              help=tx("Áp dụng cho bài làm trên phiếu trả lời. Đồng hồ chạy khi học sinh bấm Bắt đầu; hết giờ bài tự nộp.",
                                      "Applies to the online answer sheet. The clock starts when the student presses Start; it auto-submits at the end."))
    cat = st.radio(tx("Phân loại", "Category"), [cr.PRACTICE, cr.TEST], horizontal=True, key="ta_cat", format_func=_cat_label)
    if cat == cr.TEST:
        hints = False
        st.caption(tx("Bài kiểm tra: không có gợi ý từng bước.", "Test: no step-by-step hints."))
    else:
        hints = st.checkbox(tx("Cho phép gợi ý từng bước", "Allow step-by-step hints"), value=True, key="ta_hints")
    bank_qs = bank_teacher_ui()
    exts = sorted(cr.ALLOWED_EXT)
    files = st.file_uploader(tx("📎 Đính kèm tệp cho học sinh tải về (đề, phiếu bài tập, tài liệu…)", "📎 Attach files for students to download (worksheet, handout…)"),
                             type=exts, accept_multiple_files=True, key=f"ta_files_{st.session_state.get('_ta_n', 0)}",
                             help=tx(f"Tối đa {cr.MAX_ATT} tệp, mỗi tệp {cr.MAX_FILE // 1000} KB (ảnh png/jpg tự nén). Bài giao gồm tệp đề và/hoặc phiếu trả lời.",
                                     f"Up to {cr.MAX_ATT} files, {cr.MAX_FILE // 1000} KB each (png/jpg auto-compressed). An assignment is the exam file and/or the answer sheet."))
    new_acts = ai_activities_block(files)
    use_sheet = st.checkbox(tx("📝 Cho học sinh làm bài trực tuyến trên đề (trắc nghiệm / đúng-sai / trả lời ngắn tự chấm; tự luận có ô gõ bài làm, giáo viên chấm)", "📝 Let students take the test online (multiple choice / true-false / short answer auto-graded; essays get a text box, graded by you)"), value=True, key="ta_sheet_on")
    sheet_cfg, infos = None, {}
    for f in files or []:
        if cr.ext_of(f.name) == "docx":
            infos[f.name] = _analyze_docx(f.getvalue())
        elif cr.ext_of(f.name) == "pdf":
            _pi = _analyze_pdf_exam(f.getvalue())
            if not _pi.get("error"):
                infos[f.name] = _pi
    for _fn, _it in infos.items():
        if _it.get("stripped"):
            st.success(tx(f"✂️ {_fn}: app nhận diện file có cả đề lẫn đáp án, đã bỏ phần đáp án" + (f" (học sinh chỉ thấy {_it['kept_pages']}/{_it['pages']} trang đầu)" if _it.get("kept_pages") else "") + " khỏi bản gửi học sinh.",
                          f"✂️ {_fn}: exam and key detected in one file; the key section is removed from the student copy."))
        elif _it.get("key_only"):
            st.info(tx(f"📄 {_fn}: chỉ có đáp án, sẽ không gửi cho học sinh khi làm bài trực tuyến.", f"📄 {_fn}: answer key only; not shared with students in online mode."))
        elif _it.get("scanned"):
            st.caption(tx(f"{_fn}: PDF ảnh quét. Nếu có đáp án nằm trên đề hoặc lẫn trong file, em không tự bỏ được hết, hãy dùng đề sạch.", f"{_fn}: scanned PDF; any key inside can't be reliably removed."))
    clean_marks = False
    if any(cr.ext_of(f.name) == "pdf" for f in files or []):
        clean_marks = st.checkbox(tx("🧼 Xóa nét viết tay MÀU (bút đỏ, xanh, lục, tô màu) khỏi bản PDF gửi học sinh", "🧼 Remove COLOURED handwriting (red/blue/green pen, highlights) from the PDF sent to students"),
                                  value=True, key="ta_clean_marks",
                                  help=tx("Đề PDF có dấu khoanh, gạch, tích hoặc đáp án viết tay bằng bút màu sẽ được làm sạch. Nét bút đen/xám không phân biệt được nên vẫn còn; chữ đen của đề được giữ nguyên. File sạch là ảnh xám nên không chọn chữ để sao chép được.",
                                          "Coloured marks are erased; black/grey pen cannot be told from print and stays. The cleaned file is image-only."))
    for _f in [f for f in files or [] if cr.ext_of(f.name) == "docx"][:1]:          # báo cách học sinh sẽ nộp từng dạng câu trong đề
        try:
            _k = exam_submit_kinds(_html_blocks(_docx_body(_f.getvalue())))
        except Exception:
            _k = {}
        _msg = [t for c, t in ((_k.get("fill"), tx(f"{_k.get('fill')} chỗ điền khuyết/dòng chấm → ô gõ", f"{_k.get('fill')} fill-in blank(s) → text box")),
                               (_k.get("draw"), tx(f"{_k.get('draw')} câu vẽ/viết CTCT → ô tải ảnh", f"{_k.get('draw')} drawing question(s) → photo upload")),
                               (_k.get("match"), tx(f"{_k.get('match')} bảng ghép Cột A–B → ô chọn", f"{_k.get('match')} matching table(s) → dropdowns")),
                               (_k.get("table"), tx(f"{_k.get('table')} bảng có ô trống → mỗi ô trống tự thành ô gõ hoặc tải ảnh", f"{_k.get('table')} table(s) with blanks → typed or photo cells"))) if c]
        if _msg:
            st.info(tx("🧩 App nhận diện trong đề: ", "🧩 Detected in the exam: ") + "; ".join(_msg) + tx(". Phần điền khuyết/vẽ được lưu kèm bài nộp để thầy cô xem và chấm.", ". These are saved with the submission for you to grade."))
    ws = next((w for w in (_worksheet(f.getvalue()) for f in files or [] if cr.ext_of(f.name) == "docx") if w), None)
    if use_sheet and ws:
        sheet_cfg = _ws_key_editor(ws, f"ta_ws{st.session_state.get('_ta_n', 0)}")
    elif use_sheet:
        struct, key = merge_analyses(infos.values())
        prefill = cr.cfg_from_key(key, struct) if any(key.values()) or any(struct.values()) else None
        if not (prefill and any(prefill["mc"] + prefill["tf"] + prefill["sa"])):      # PDF ảnh có đáp án viết tay trên đề: nhờ AI đọc trước khi xóa nét
            for f in files or []:
                if cr.ext_of(f.name) == "pdf" and infos.get(f.name, {}).get("scanned"):
                    _nw = {"mc": [], "tf": [], "sa": []}
                    _n_ai, _err = _ai_fill_key(f.name, f.getvalue(), struct, _nw)
                    if _n_ai:
                        prefill = {"mc": _nw["mc"], "tf": _nw["tf"], "sa": _nw["sa"], "tl": []}
                        infos[f.name]["src"] = list(infos[f.name].get("src") or []) + ["AI đọc dấu viết tay trên đề"]
                        st.warning(tx("🤖 AI đã đọc đáp án từ dấu viết tay trên đề. Chữ viết tay dễ nhầm, hãy kiểm tra từng câu ở bảng bên dưới trước khi giao bài.", "🤖 AI read the key from the handwriting on the exam. Handwriting is easy to misread: check each answer below."))
                        break
        if infos:
            if prefill and any(prefill["mc"] + prefill["tf"] + prefill["sa"]):
                got, tot = key_summary(prefill)
                srcs = sorted({x for it in infos.values() for x in it["src"]})
                st.success(tx(f"✅ Đã đọc đáp án từ file ({', '.join(srcs)}): phần I {got['mc']}/{tot['mc']}, phần II {got['tf']}/{tot['tf']}, phần III {got['sa']}/{tot['sa']} câu. Kiểm tra lại bên dưới rồi giao bài.",
                              f"✅ Answer key read from the file: {got['mc']}/{tot['mc']}, {got['tf']}/{tot['tf']}, {got['sa']}/{tot['sa']}. Check it below, then assign."))
                if any(it["key_only"] for it in infos.values()):
                    st.caption(tx("File chỉ có đáp án sẽ không gửi cho học sinh.", "Answer-only files are not shared with students."))
                if any(it["has_marker"] and not it["stripped"] for it in infos.values()):
                    st.warning(tx("Không tự cắt được phần đáp án khỏi file này, học sinh có thể thấy khi xem/tải file. Hãy dùng file đề không có đáp án (đáp án để file riêng).", "Couldn't remove the key section from this file; students could see it. Upload a clean exam file and the key separately."))
                if "đáp án đánh dấu trong đề" in srcs:
                    st.warning(tx("Đáp án đang được đánh dấu (gạch chân/màu) trong đề nên học sinh có thể thấy khi tải file. Khi làm bài trực tuyến, app đã ẩn dấu này.", "The key is marked (underline/colour) inside the exam; students could see it in the downloaded file."))
            else:
                st.info(tx("Chưa tìm thấy đáp án trong file, hãy nhập tay bên dưới (hoặc tải thêm file đáp án .docx).", "No answer key found in the file; enter it below or upload a separate key file (.docx)."))
        _mi = []
        for _f in [f for f in files or [] if cr.ext_of(f.name) == "docx"][:1]:
            try:
                _mi = _match_items(_docx_blocks_for_sheet(_f.getvalue()))
            except Exception:
                _mi = []
        _tn = 0
        for _f in [f for f in files or [] if cr.ext_of(f.name) == "docx"][:1]:
            try:
                _tn = _table_need(_docx_blocks_for_sheet(_f.getvalue()))
            except Exception:
                _tn = 0
        sheet_cfg = sheet_editor_ui(f"ta_sh{st.session_state.get('_ta_n', 0)}", detected=struct, existing=prefill, match_items=_mi, table_need=_tn)
    with st.expander(tx("🛡️ Tùy chọn micro-quiz, chế độ tập trung, dấu vết tự học, khóa xóa lịch sử", "🛡️ Micro-quiz, focus mode, study trace, history lock")):
        new_opts = opts_editor_ui("ta_opt")
    if st.button(tx("Giao bài", "Assign"), type="primary", key="ta_go"):
        qs = list(bank_qs)
        guessed = 0
        if not int(minutes):
            guessed = cr.guess_minutes(title)
            if guessed:
                minutes = guessed
        if not title.strip() or (not files and not use_sheet and not qs):
            st.error(tx("Cần nhập tên bài và chọn câu từ ngân hàng chất, đính kèm tệp đề hoặc tạo phiếu trả lời.", "Enter a title and pick bank questions, attach a file or add an answer sheet."))
        elif st.session_state.get("ta_ai_draft") and not st.session_state.get("ta_ai_ok"):
            st.error(tx("Hoạt động do AI đề xuất cần được duyệt: hãy xem lại bảng hoạt động và tick xác nhận trước khi giao."))
        elif len(files or []) > cr.MAX_ATT:
            st.error(tx(f"Tối đa {cr.MAX_ATT} tệp cho mỗi bài.", f"At most {cr.MAX_ATT} files per assignment."))
        else:
            bad = [f.name for f in files or [] if len(f.getvalue()) > cr.size_limit(f.name)]
            if bad:
                st.error(tx("Tệp quá lớn: ", "File too large: ") + ", ".join(bad))
            else:
                try:
                    aid = cr.create_assignment(cur_auth(), cls, title, qs, due.isoformat() if due_on else "", hints, _now().strftime("%Y-%m-%d %H:%M"), kind, cat, int(minutes))
                    cr.set_opts(cur_auth(), aid, new_opts)
                    if any(x["name"].strip() for x in new_acts):
                        aiq = st.session_state.get("ta_ai_qs", {}) if st.session_state.get("ta_ai_useq") and st.session_state.get("ta_ai_ok") else {}
                        for x in new_acts:
                            if aiq.get(x["name"].strip()) and x["auto"] == cr.AUTO_NONE:
                                x["auto"] = cr.AUTO_QUIZ
                        cr.set_activities(cur_auth(), aid, new_acts)
                        for n_, x in enumerate([x for x in new_acts if x["name"].strip()], 1):
                            if x["auto"] == cr.AUTO_QUIZ and aiq.get(x["name"].strip()):
                                cr.set_questions(cur_auth(), aid, n_, aiq[x["name"].strip()])
                    up = 0
                    _skip_notes = []                              # ghi chú hiện trong thông báo sau khi giao (st.error trước st.rerun sẽ biến mất)
                    for f in files or []:
                        info = infos.get(f.name)
                        data = f.getvalue()
                        if info:
                            if use_sheet and info["key_only"]:
                                _skip_notes.append(f"{f.name}: " + tx("nhận là file chỉ có đáp án nên KHÔNG gửi cho học sinh", "looks like an answer-only file, NOT sent to students"))
                                continue
                            if info["stripped"]:
                                data = info["stripped"]
                        if clean_marks and cr.ext_of(f.name) == "pdf":
                            _cl = cr.clean_pdf_marks(data)
                            if _cl:
                                data = _cl
                            else:
                                st.warning(f"{f.name}: " + tx("không làm sạch được nét viết tay (file quá nặng hoặc không đọc được), đã gửi nguyên bản.", "couldn't clean the handwriting; the original was sent."))
                        try:
                            cr.add_file(cur_auth(), aid, cr.ATT, f.name, f.type, data, _now().strftime("%Y-%m-%d %H:%M"))
                            up += 1
                        except cr.Denied as e:
                            _skip_notes.append(f"{f.name}: {e}")
                    if use_sheet and sheet_cfg:
                        try:
                            cr.set_sheet(cur_auth(), aid, sheet_cfg)
                            save_essay_key_images(aid, sheet_cfg)
                        except cr.Denied as e:
                            st.error(tx("Đã giao bài nhưng chưa lưu được phiếu: ", "Assigned, but the sheet was not saved: ") + str(e))
                    st.session_state["_ta_n"] = st.session_state.get("_ta_n", 0) + 1
                    for k_ in ("ta_ai_draft", "ta_ai_qs", "ta_ai_ok", "ta_ai_useq", "bk_pick"):
                        st.session_state.pop(k_, None)
                    st.session_state["_toast"] = tx(f"Đã giao bài \"{title.strip()}\" ({up} tệp) cho lớp {cls}." + (f" Tự đặt giờ làm bài {guessed} phút theo tên bài." if guessed else ""),
                                                   f"Assigned \"{title.strip()}\" ({up} file(s)) to {cls}." + (f" Time limit set to {guessed} min from the title." if guessed else ""))
                    if _skip_notes or (files and not up):
                        st.session_state["_toast"] += " ⚠️ " + (tx("Đề CHƯA được đính kèm: ", "Exam NOT attached: ") if not up else "") + "; ".join(_skip_notes) + tx(" → mở bài trong mục \"Bài đã giao\" > Tệp đính kèm để tải đề lên lại.", " → open the assignment under Assignments > Attached files to upload it again.")
                    st.rerun()
                except OSError:
                    st.error(hs.last_error)
    st.markdown("#### " + tx("Bài đã giao", "Assignments"))
    try:
        asgs = cr.assignments(cur_auth(), cls)
    except OSError:
        st.error(hs.last_error)
        return
    def _row(a):
        c1, c2 = st.columns([5, 1.5], vertical_alignment="center")
        c1.markdown(f"{_cat_label(a['cat'])} · **{html.escape(a['title'])}**" + (f" · 🏷️ {html.escape(a['kind'])}" if a["kind"] else "") + (f" · ⏱️ {a['mins']} {tx('phút', 'min')}" if a["mins"] else "") + (f" · {len(a['questions'])} {tx('câu', 'questions')}" if a["questions"] else "") + f" · {a['created']}"
                    + (f" · {tx('hạn', 'due')} {a['due']}" if a["due"] else ""), unsafe_allow_html=True)
        if c2.button(tx("Xóa", "Delete"), key=f"ta_del_{a['id']}"):
            try:
                cr.delete_assignment(cur_auth(), a["id"])
                st.rerun()
            except OSError:
                st.error(hs.last_error)
        with st.expander(tx(f"⏱️ Giờ làm bài ({a['mins']} phút)" if a["mins"] else "⏱️ Giờ làm bài (không giới hạn)",
                            f"⏱️ Time limit ({a['mins']} min)" if a["mins"] else "⏱️ Time limit (none)")):
            m1, m2 = st.columns([2, 1], vertical_alignment="bottom")
            nm = m1.number_input(tx("Số phút (0 = không giới hạn)", "Minutes (0 = none)"), 0, 300, int(a["mins"] or cr.guess_minutes(a["title"])), step=5, key=f"tmin_{a['id']}")
            if m2.button(tx("💾 Lưu giờ", "💾 Save time"), key=f"tmin_save_{a['id']}", type="primary"):
                try:
                    cr.set_assignment_minutes(cur_auth(), a["id"], int(nm))
                    st.session_state["_toast"] = tx("Đã lưu thời gian làm bài.", "Time limit saved.")
                    st.rerun()
                except (OSError, cr.Denied) as e:
                    st.error(str(e) if isinstance(e, cr.Denied) else hs.last_error)
            st.caption(tx("Chỉ áp dụng cho bài làm trên phiếu trả lời. Học sinh phải bấm Bắt đầu thì đồng hồ mới chạy.", "Applies to the online answer sheet only. The clock starts when the student presses Start."))
        with st.expander(tx("🛡️ Tùy chọn chống nhờ AI ngoài và dấu vết tự học", "🛡️ Anti-outside-AI options and study trace")):
            teacher_options_ui(a)
        try:
            ex_acts = cr.activities(cur_auth(), a["id"])
        except (OSError, cr.Denied):
            ex_acts = []
        with st.expander(tx(f"🧩 Hoạt động ({len(ex_acts)})", f"🧩 Activities ({len(ex_acts)})")):
            seq_on = st.checkbox(tx("Học tuần tự (làm xong hoạt động trước mới mở hoạt động sau)"), value=cr.is_sequential(a["id"]), key=f"tseq_{a['id']}")
            edited = activities_editor_ui(f"tact_{a['id']}", ex_acts)
            if st.button(tx("💾 Lưu hoạt động", "💾 Save activities"), key=f"tact_save_{a['id']}", type="primary"):
                try:
                    cr.set_activities(cur_auth(), a["id"], edited)
                    cr.set_sequential(cur_auth(), a["id"], seq_on)
                    st.session_state["_toast"] = tx("Đã lưu hoạt động.", "Activities saved.")
                    st.rerun()
                except (OSError, cr.Denied) as e:
                    st.error(str(e) if isinstance(e, cr.Denied) else hs.last_error)
            for x in ex_acts:
                if x["auto"] == cr.AUTO_QUIZ:
                    st.markdown(f"**{tx('Câu hỏi')} · {x['n']}. {html.escape(x['name'])}**")
                    quiz_editor_ui(a, x)
            if ex_acts:
                activity_files_editor_ui(a, ex_acts)
        try:
            atts = cr.list_files(cur_auth(), a["id"], kind=cr.ATT)
        except OSError:
            atts = []
        with st.expander(tx(f"📎 Tệp đính kèm ({len(atts)})", f"📎 Attached files ({len(atts)})")):
            file_rows_ui(atts, f"ta_{a['id']}", can_delete=True, compact=len(atts) == 1)
            if len(atts) < cr.MAX_ATT:
                upload_ui(a["id"], cr.ATT, f"tau_{a['id']}", tx("Thêm tệp đính kèm", "Add attachment"), True)
        try:
            ex_sheet = cr.get_sheet(cur_auth(), a["id"])
        except OSError:
            ex_sheet = None
        with st.expander(tx("📝 Phiếu trả lời" + (" (đã có)" if ex_sheet else " (chưa có)"), "📝 Answer sheet" + (" (set)" if ex_sheet else " (none)"))):
            _mi = _match_items(_exam_blocks(cur_auth(), atts) or [])
            cfg = sheet_editor_ui(f"tsh_{a['id']}", existing=ex_sheet, aid=a["id"], match_items=_mi, table_need=_table_need(_exam_blocks(cur_auth(), atts) or []))
            if st.button(tx("💾 Lưu phiếu", "💾 Save sheet"), key=f"tsh_save_{a['id']}", type="primary"):
                try:
                    cr.set_sheet(cur_auth(), a["id"], cfg)
                    save_essay_key_images(a["id"], cfg)
                    st.session_state["_toast"] = tx("Đã lưu phiếu trả lời.", "Sheet saved.")
                    st.rerun()
                except (OSError, cr.Denied) as e:
                    st.error(str(e) if isinstance(e, cr.Denied) else hs.last_error)

    n_t = sum(1 for x in asgs if x["cat"] == cr.TEST)
    show = st.radio(tx("Hiện", "Show"), ["all", cr.PRACTICE, cr.TEST], horizontal=True, key="ta_show", label_visibility="collapsed",
                    format_func=lambda c: tx(f"Tất cả ({len(asgs)})", f"All ({len(asgs)})") if c == "all"
                    else f"{_cat_label(c)} ({len(asgs) - n_t if c == cr.PRACTICE else n_t})")
    sub = asgs if show == "all" else [x for x in asgs if x["cat"] == show]
    if not sub:
        st.caption(tx("Chưa có bài nào.", "Nothing here yet."))
    for a in sub:                                   # cũ và mới cùng một danh sách, mới nhất trước
        _row(a)
    bank_added_view_ui()


def bank_added_view_ui():
    """Xem toàn bộ chất đã thêm vào ngân hàng (kể cả dòng SMILES lỗi), đặt dưới danh sách Bài đã giao."""
    try:
        raw = hs.tbl_read(BANK_TABLE, BANK_HEAD, force=True)
    except OSError:
        st.error(hs.last_error)
        return
    rows = []
    for r in raw:
        r = list(r) + [""] * 4
        nm, smi, al, ts = r[0].strip(), r[1].strip(), r[2].strip(), r[3].strip()
        if not (nm or smi):
            continue
        mol = Chem.MolFromSmiles(smi) if smi else None
        rows.append((nm, smi, al, ts, mol))
    st.markdown("#### " + tx("Chất đã thêm vào ngân hàng", "Compounds added to the bank"))
    st.caption(tx(f"Lưu ở: {'Google Sheets (giữ lâu dài)' if hs.backend_name() == 'Google Sheets' else 'tệp cục bộ (có thể mất khi app khởi động lại)'}. Chất thêm ở mục \"Quản lý ngân hàng chất\" ở trên sẽ hiện tại đây.",
                  f"Stored in: {'Google Sheets (persistent)' if hs.backend_name() == 'Google Sheets' else 'local file (may be lost on restart)'}. Compounds added in the bank manager above appear here."))
    if not rows:
        st.info(tx("Chưa có chất nào được thêm. Nếu bạn đã thêm mà không thấy, có thể dữ liệu đã mất khi app khởi động lại "
                   "(chưa cấu hình Google Sheets) hoặc chưa bấm nút Thêm chất.",
                   "No compounds added yet. If you added some and they are missing, the data may have been lost on restart "
                   "(Google Sheets not configured) or the Add button was not pressed."))
        return
    bad = [x for x in rows if x[4] is None]
    with st.expander(tx(f"🧪 Chất đã thêm ({len(rows) - len(bad)})", f"🧪 Added compounds ({len(rows) - len(bad)})"), expanded=True):
        for i, (nm, smi, al, ts, mol) in enumerate(rows):
            if mol is None:
                continue
            c1, c2 = st.columns([1, 3], vertical_alignment="center")
            c1.image(Draw.MolToImage(mol, size=(220, 150)))
            c2.markdown(f"**{html.escape(nm)}** · {pretty(formula_of(mol))}\n\n`{smi}`"
                        + (f"\n\n{tx('Tên khác', 'Other names')}: {html.escape(al)}" if al else "")
                        + (f"\n\n🕒 {ts}" if ts else ""))
    if bad:
        st.warning(tx(f"⚠️ {len(bad)} dòng có SMILES không hợp lệ nên không dùng được: ", f"⚠️ {len(bad)} rows have invalid SMILES and are ignored: ")
                   + "; ".join(f"{x[0]} (`{x[1]}`)" for x in bad))


def _tests_overview(cls, tests, cat):
    """Bảng tổng hợp: mỗi học sinh một dòng, mỗi bài một cột (điểm lần nộp gần nhất), cuối bảng có số bài đã nộp."""
    try:
        names = cr.students(cur_auth(), cls)
        data, cols = {}, []
        for i, t in enumerate(tests):
            if not cr.get_sheet(cur_auth(), t["id"]):
                continue
            last = {}
            for r in cr.sheet_results(cur_auth(), t["id"], force=(i == 0)):
                last[hs.slug(r["student"])] = r
            data[t["id"]] = last
            cols.append(t)
    except OSError:
        st.error(hs.last_error)
        return
    if not cols:
        st.caption(tx("Chưa có bài nào làm trên phiếu trả lời nên chưa có bảng điểm tổng hợp.", "No answer-sheet work yet, so no overview table."))
        return
    rows = []
    for n in sorted(names, key=str.lower):
        sl = hs.slug(cr.identity(cls, n))
        row, done = {tx("Học sinh", "Student"): n}, 0
        for t in cols:
            r = data[t["id"]].get(sl)
            label = t["title"]
            while label in row:
                label += " "
            row[label] = f"{r['score']:g}/{r['max']:g}" if r else "–"
            done += 1 if r else 0
        row[tx("Đã nộp", "Submitted")] = f"{done}/{len(cols)}"
        rows.append(row)
    hl_head("📊 " + (tx("Bảng điểm kiểm tra của cả lớp", "Class test scores") if cat == cr.TEST else tx("Bảng điểm luyện tập của cả lớp", "Class practice scores")))
    st.caption(tx("Mỗi dòng là một học sinh, mỗi cột là một bài (điểm lần nộp gần nhất). – là chưa nộp.", "One row per student, one column per assignment (latest attempt). – means not submitted."))
    hl_table(rows)
    if rows:
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
        st.download_button(tx("⬇️ Tải bảng điểm cả lớp (CSV)", "⬇️ Download class scores (CSV)"), buf.getvalue().encode("utf-8-sig"),
                           file_name=f"bang_diem_{cat}_{cls}.csv", mime="text/csv", key=f"tr_{cat}_dlall")


# ---------------- Xuất bài nộp của học sinh: Word gọn đẹp + ZIP đặt tên Tên_Lớp ----------------
def _fname_part(s):
    s = re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", str(s or "")).strip()
    return re.sub(r"\s+", "_", s)[:60] or "hs"


def _sub_label(m):
    """('Lục Minh Hiếu test', 'LOP11A1') từ tệp nộp."""
    n, c = cr.split_student(m["student"])
    return n or "Học sinh", c or m["code"] or ""


def _latest_per_student(files):
    last = {}
    for m in sorted(files, key=lambda x: x["ts"]):
        last[hs.slug(m["student"]) or m["id"]] = m
    return sorted(last.values(), key=lambda m: (_sub_label(m)[1].lower(), _sub_label(m)[0].lower()))


def _sub_text(m, data):
    """Chữ của bài nộp (txt/csv/docx/pdf); ảnh trả về None; loại khác trả về chuỗi báo."""
    e = cr.ext_of(m["name"])
    try:
        if e in ("txt", "csv", "md"):
            return data.decode("utf-8-sig", "replace")
        if e == "docx":
            return cr.docx_text(data)
        if e == "pdf":
            return cr.pdf_text(data)
    except Exception:
        pass
    if e in cr.IMG_EXT:
        return None
    return "(Loại tệp này không đọc được nội dung, xem trong tệp ZIP.)"


def build_submissions_docx(title, cls, items):
    """items: [(meta, bytes)] -> .docx: mỗi học sinh một trang, có tên, lớp, giờ nộp và nội dung bài."""
    from docx import Document
    from docx.shared import Pt, Inches
    doc = Document()
    doc.styles["Normal"].font.name = "Times New Roman"
    doc.styles["Normal"].font.size = Pt(12)
    doc.add_heading(f"Bài nộp: {title}", 0)
    doc.add_paragraph(f"Lớp {cls} · {len(items)} bài nộp")
    for i, (m, data) in enumerate(items):
        n, c = _sub_label(m)
        if i:
            doc.add_page_break()
        doc.add_heading(f"{i + 1}. {n}" + (f" – {c}" if c else ""), 1)
        p = doc.add_paragraph()
        p.add_run(f"Tệp: {m['name']} · nộp lúc {m['ts']}").italic = True
        txt = _sub_text(m, data)
        if txt is None:
            try:
                doc.add_picture(io.BytesIO(data), width=Inches(5.5))
            except Exception:
                doc.add_paragraph("(Không chèn được ảnh, xem trong tệp ZIP.)")
        else:
            for line in (txt.splitlines() or [""]):
                doc.add_paragraph(line)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def build_submissions_zip(entries):
    """entries: [(thư mục hoặc '', meta, bytes)] -> ZIP, tên tệp = Tên_Lớp.đuôi (trùng thì thêm giờ nộp)."""
    import zipfile
    buf, used = io.BytesIO(), set()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for folder, m, data in entries:
            n, c = _sub_label(m)
            ext = cr.ext_of(m["name"])
            base = _fname_part(n) + (f"_{_fname_part(c)}" if c else "")
            path = (f"{_fname_part(folder)}/" if folder else "") + base
            if path.lower() in used:
                path += "_" + re.sub(r"[^0-9]", "", m["ts"])[:12]
            k, cand = 2, path
            while cand.lower() in used:
                cand, k = f"{path}_{k}", k + 1
            used.add(cand.lower())
            z.writestr(cand + (f".{ext}" if ext else ""), data)
    return buf.getvalue()


def submissions_export_ui(a, subf, cls, cat_asgs, key):
    """Nút chuẩn bị rồi tải: Word (dễ đọc), ZIP của bài này, ZIP của mọi bài trong mục."""
    only_last = st.checkbox(tx("Chỉ lấy bài nộp mới nhất của mỗi em", "Latest submission per student only"), value=True, key=f"{key}_last")
    files = _latest_per_student(subf) if only_last else sorted(subf, key=lambda m: (_sub_label(m)[1].lower(), _sub_label(m)[0].lower(), m["ts"]))
    sig = (a["id"], only_last, tuple(m["id"] for m in files))
    ck = f"_exp_{key}"
    c1, c2 = st.columns(2)
    if c1.button(tx("📄 Chuẩn bị Word + ZIP của bài này", "📄 Prepare Word + ZIP for this assignment"), key=f"{key}_prep"):
        try:
            with st.spinner(tx("Đang đọc các tệp…", "Reading files…")):
                data = cr.read_files_bulk(cur_auth(), files)
                items = [(m, data[m["id"]]) for m in files if m["id"] in data]
                st.session_state[ck] = {"sig": sig, "n": len(items),
                                        "docx": build_submissions_docx(a["title"], cls, items),
                                        "zip": build_submissions_zip([("", m, d) for m, d in items])}
        except (OSError, cr.Denied) as e:
            st.error(str(e) if isinstance(e, cr.Denied) else hs.last_error)
        except ImportError:
            st.error(tx("Máy chủ chưa cài python-docx. Thêm dòng python-docx vào requirements.txt rồi khởi động lại app.", "python-docx is not installed (add it to requirements.txt)."))
    ex = st.session_state.get(ck)
    if ex and ex["sig"] == sig:
        stem = f"{_fname_part(cls)}_{_fname_part(a['title'])}"
        d1, d2 = st.columns(2)
        d1.download_button(tx(f"⬇️ Tải Word ({ex['n']} bài)", f"⬇️ Download Word ({ex['n']})"), ex["docx"], file_name=f"{stem}.docx",
                           mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document", key=f"{key}_dw")
        d2.download_button(tx(f"⬇️ Tải ZIP ({ex['n']} tệp, tên Tên_Lớp)", f"⬇️ Download ZIP ({ex['n']} files)"), ex["zip"], file_name=f"{stem}.zip", mime="application/zip", key=f"{key}_dz")
    elif ex:
        st.caption(tx("Danh sách bài nộp đã thay đổi, bấm Chuẩn bị lại.", "Submissions changed, prepare again."))
    if len(cat_asgs) > 1 and c2.button(tx("📦 Chuẩn bị ZIP tất cả bài trong mục này", "📦 Prepare ZIP of every assignment here"), key=f"{key}_prepall"):
        try:
            with st.spinner(tx("Đang gom bài nộp của cả mục…", "Collecting…")):
                per = [(x, cr.list_files(cur_auth(), x["id"], kind=cr.SUBF)) for x in cat_asgs]
                per = [(x, _latest_per_student(f) if only_last else f) for x, f in per if f]
                data = cr.read_files_bulk(cur_auth(), [m for _, f in per for m in f])
                ents = [(f"{x['title']} ({x['created'][:10]})", m, data[m["id"]]) for x, f in per for m in f if m["id"] in data]
                st.session_state[ck + "_all"] = {"n": len(ents), "zip": build_submissions_zip(ents)} if ents else {"n": 0}
        except (OSError, cr.Denied) as e:
            st.error(str(e) if isinstance(e, cr.Denied) else hs.last_error)
    ea = st.session_state.get(ck + "_all")
    if ea is not None and len(cat_asgs) > 1:
        if ea["n"]:
            st.download_button(tx(f"⬇️ Tải ZIP tất cả ({ea['n']} tệp, mỗi bài một thư mục)", f"⬇️ Download all ({ea['n']} files)"), ea["zip"],
                               file_name=f"{_fname_part(cls)}_tat_ca_bai_nop.zip", mime="application/zip", key=f"{key}_dall")
        else:
            st.caption(tx("Chưa có tệp nộp nào trong mục này.", "No submitted files in this section yet."))


def teacher_results_ui(cat=cr.TEST):
    """Kết quả học sinh theo loại bài: cat = kiểm tra hoặc luyện tập."""
    ttl = tx("kiểm tra", "tests") if cat == cr.TEST else tx("luyện tập", "practice")
    cls = _t_class_pick(f"tr_{cat}_cls")
    if not cls:
        return
    try:
        asgs = [x for x in cr.assignments(cur_auth(), cls) if x["cat"] == cat]
        stu = [cr.identity(cls, n) for n in cr.students(cur_auth(), cls)]
    except OSError:
        st.error(hs.last_error)
        return
    if not asgs:
        st.info(tx(f"Lớp này chưa có bài {ttl} nào. Giao bài ở tab \"Giao bài\" và chọn đúng phân loại.", f"This class has no {ttl} yet. Assign one under the \"Assign\" tab and pick the right category."))
        return
    _tests_overview(cls, asgs, cat)
    st.markdown("#### " + tx("Xem chi tiết từng bài", "Details per assignment"))
    a = st.selectbox(tx("Bài", "Assignment"), asgs, format_func=lambda x: f"{x['title']} ({x['created']})", key=f"tr_{cat}_asg")
    if st.button(tx("🔄 Tải lại", "🔄 Refresh"), key=f"tr_{cat}_refresh"):
        cr.submissions(cur_auth(), aid=a["id"], force=True)
    try:
        subf = cr.list_files(cur_auth(), a["id"], kind=cr.SUBF, force=True)
    except OSError:
        subf = []
    with st.expander(tx(f"📥 Tệp học sinh nộp ({len(subf)})", f"📥 Files submitted by students ({len(subf)})"), expanded=bool(subf)):
        if subf:
            submissions_export_ui(a, subf, cls, asgs, f"tx_{cat}_{a['id']}")
            st.divider()
            file_rows_ui(subf, f"tf_{a['id']}", can_delete=True, show_student=True)
        else:
            st.caption(tx("Chưa có học sinh nào nộp tệp.", "No student has submitted a file yet."))
    teacher_activity_progress_ui(a, stu)
    sheet_results_ui(a)
    if not a["questions"]:
        return
    prog = cr.progress(a, cr.submissions(cur_auth(), aid=a["id"]))
    qs = a["questions"]
    rows, total_ok = [], 0
    for sname in sorted(set(stu) | set(prog), key=str.lower):
        row = {tx("Học sinh", "Student"): sname.rsplit(" [", 1)[0]}
        ok = 0
        for i, qd in enumerate(qs):
            d = prog.get(sname, {}).get(cr.qkey(qd))
            row[f'{i + 1}. {qd["n"]} ({"vẽ" if qd["k"] == "draw" else "tên"})'] = ("–" if not d else "✓" if d["first"] else f'✓({d["tries"]})' if d["ok"] else f'✗({d["tries"]})')
            ok += 1 if d and d["ok"] else 0
        row[tx("Điểm", "Score")] = f"{ok}/{len(qs)}"
        total_ok += ok
        rows.append(row)
    st.caption(tx("✓ đúng lần đầu · ✓(n) đúng sau n lần · ✗(n) sai n lần · – chưa làm", "✓ first try · ✓(n) correct after n tries · ✗(n) wrong n times · – not started"))
    hl_table(rows)
    if rows:
        st.metric(tx("Tỉ lệ đúng trung bình", "Average correct"), f"{round(100 * total_ok / (len(rows) * max(1, len(qs))))}%")
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
        st.download_button(tx("⬇️ Tải bảng điểm (CSV)", "⬇️ Download scores (CSV)"), buf.getvalue().encode("utf-8-sig"),
                           file_name=f"diem_{cls}_{a['id']}.csv", mime="text/csv", key=f"tr_{cat}_dl")


def q_label(q):
    """'draw:metan' -> 'Vẽ công thức: metan' để giáo viên đọc được câu hỏi."""
    k, _, n = str(q).partition(":")
    kind = {"draw": tx("Vẽ công thức", "Draw formula"), "name": tx("Gọi tên", "Name it")}.get(k)
    return f"{kind}: {n}" if kind and n else str(q)


def teacher_weak_ui():
    cls = _t_class_pick("tw_cls")
    if not cls:
        return
    try:
        subs = cr.submissions(cur_auth(), code=cls)
        summ = [r for r in cr.history_summary(cur_auth()) if r["name"].endswith(f"[{cls}]")]
        cname = dict(cr.classes(cur_auth())).get(cls, "")
    except OSError:
        st.error(hs.last_error)
        return
    ws = cr.weak_by_student(subs) if subs else []
    # Lượt tra cứu ở tab Công thức cấu tạo mà hình/công thức học sinh đưa vào bị lỗi (vd. vẽ H nối đôi).
    # Không phải bài nộp chấm điểm nhưng vẫn là chỗ học sinh sai, nên tính chung vào bảng "Chỗ hay sai".
    bad_lk = []
    for r in summ:
        try:
            for h in cr.read_history(cur_auth(), r["name"]):
                if h.get("k") != "Công thức":
                    continue
                smi_ = ((h.get("p") or {}).get("smi") or "").strip()
                if not smi_:
                    continue
                _m, err_ = parse_student(smi_)
                if _m is None:
                    bad_lk.append({"name": r["name"], "d": h.get("d", ""), "t": h.get("t", ""), "q": h.get("q", ""), "smi": smi_, "err": err_, "h": h})
        except (OSError, cr.Denied):
            continue
    bad_lk.sort(key=lambda x: (x["d"], x["t"]), reverse=True)
    lk_cnt = {}
    for x in bad_lk:
        lk_cnt[x["name"]] = lk_cnt.get(x["name"], 0) + 1
    wrong_names = {r["name"] for r in ws if r["wrong"]}
    n_wrong_st = len(wrong_names | {cr.split_student(n)[0] for n in lk_cnt})
    hl_banner("⚠️", tx(f"Chỗ cả lớp hay sai · lớp {cls}", f"Where the class struggles · class {cls}"),
              tx(f"{cname}. Cho biết câu nào, chủ đề nào sai nhiều và những em nào đã sai.", f"{cname}. Shows which questions and topics are missed most, and which students missed them."),
              [tx(f"Lớp {cls}", f"Class {cls}"), tx(f"{len(subs)} lượt nộp", f"{len(subs)} submissions"),
               tx(f"{len(bad_lk)} tra cứu lỗi", f"{len(bad_lk)} lookup errors"), tx(f"{n_wrong_st} em có lỗi", f"{n_wrong_st} students with errors")])
    if not subs:
        st.info(tx("Chưa có bài nộp chấm điểm nào của lớp này.", "No graded submissions from this class yet."))

    hl_head(tx("👤 Từng học sinh: ai sai nhiều", "👤 Per student: who misses most"), red=True)
    stu_rows = {}
    for r in ws:
        if r["wrong"] > 0:
            stu_rows[r["name"]] = {tx("Học sinh", "Student"): r["name"], tx("Lớp", "Class"): r["cls"] or cls, tx("Lượt nộp", "Attempts"): r["n"], tx("Lượt sai", "Wrong"): r["wrong"],
                                   tx("Tỉ lệ sai %", "Wrong %"): r["pct"], tx("Chủ đề sai", "Weak topics"): ", ".join(r["topics"]) or "–",
                                   tx("Câu đã sai", "Questions missed"): ", ".join(q_label(x) for x in r["questions"]) or "–"}
    for full, n_ in lk_cnt.items():
        nm_, cl_ = cr.split_student(full)
        row = stu_rows.setdefault(nm_, {tx("Học sinh", "Student"): nm_, tx("Lớp", "Class"): cl_ or cls, tx("Lượt nộp", "Attempts"): 0, tx("Lượt sai", "Wrong"): 0,
                                        tx("Tỉ lệ sai %", "Wrong %"): "–", tx("Chủ đề sai", "Weak topics"): "–", tx("Câu đã sai", "Questions missed"): "–"})
        row[tx("Tra cứu lỗi", "Lookup errors")] = n_
    for row in stu_rows.values():
        row.setdefault(tx("Tra cứu lỗi", "Lookup errors"), 0)
    if not stu_rows:
        st.caption(tx(f"Chưa có em nào sai ({len(subs)} lượt nộp đều đúng, không có tra cứu công thức lỗi).", f"Nobody has missed anything ({len(subs)} submissions all correct, no lookup errors)."))
    else:
        hl_table(sorted(stu_rows.values(), key=lambda r: (-(r[tx("Lượt sai", "Wrong")] + r[tx("Tra cứu lỗi", "Lookup errors")]), str(r[tx("Học sinh", "Student")]).lower())),
                 hide_index=True, width="stretch")

    hl_head(tx("🧾 Chi tiết từng lượt sai", "🧾 Every wrong attempt"))
    bad = sorted((x for x in subs if x["result"] != "dung"), key=lambda x: x["ts"], reverse=True)
    detail = [{tx("Học sinh", "Student"): cr.split_student(x["student"])[0], tx("Lớp", "Class"): cr.split_student(x["student"])[1] or x["code"],
               tx("Thời gian", "Time"): x["ts"], tx("Câu", "Question"): q_label(x["q"]), tx("Chủ đề", "Topic"): x["topic"],
               tx("Dạng", "Type"): {"draw": "Vẽ công thức", "name": "Gọi tên"}.get(x["kind"], x["kind"]),
               tx("Lần thử", "Attempt"): x["attempt"], tx("Lỗi", "Error"): "–"} for x in bad[:300]]
    detail += [{tx("Học sinh", "Student"): cr.split_student(x["name"])[0], tx("Lớp", "Class"): cr.split_student(x["name"])[1] or cls,
                tx("Thời gian", "Time"): f'{x["d"]} {x["t"]}', tx("Câu", "Question"): tx("Tra cứu công thức: ", "Structure lookup: ") + x["q"], tx("Chủ đề", "Topic"): "–",
                tx("Dạng", "Type"): tx("Tra cứu (ảnh/công thức)", "Lookup (photo/formula)"), tx("Lần thử", "Attempt"): "–", tx("Lỗi", "Error"): x["err"]} for x in bad_lk[:100]]
    detail.sort(key=lambda r: str(r[tx("Thời gian", "Time")]), reverse=True)
    if not detail:
        st.caption(tx("Chưa có lượt sai nào.", "No wrong attempts yet."))
    else:
        hl_table(detail, hide_index=True, width="stretch")
    if len(bad) > 300:
        st.caption(tx(f"Hiện 300 lượt sai gần nhất trong {len(bad)} lượt.", f"Showing the latest 300 of {len(bad)} wrong attempts."))
    if bad_lk:
        hl_head(tx("✏️ Ảnh/công thức học sinh đưa vào bị lỗi", "✏️ Photos/formulas with errors"), red=True)
        st.caption(tx("Đây là tra cứu tự do ở tab Công thức cấu tạo (không chấm điểm) nhưng hình em vẽ bị lỗi hóa trị hoặc cú pháp. Bấm từng dòng để xem ảnh em đã chụp.",
                      "Free lookups in the Structure tab (not graded) where the drawing has a valence/syntax error. Open a row to see the photo."))
        for i, x in enumerate(bad_lk[:20]):
            with st.expander(f'{cr.split_student(x["name"])[0]} · {x["d"]} {x["t"]} · {x["smi"]}'):
                st.caption(x["err"])
                _teacher_view_lookup(x["name"], x["h"])
    if subs:
        shots = [x for x in bad if (x.get("given") or "").strip() or x["kind"] == "draw"]
        if shots:
            hl_head(tx(f"🖼️ Bài học sinh làm sai ({len(shots)} lượt)", f"🖼️ Wrong answers ({len(shots)} attempts)"))
            st.caption(tx("Mọi lượt sai của lớp, mới nhất trước. Bài vẽ hiện hình em vẽ cạnh đáp án đúng (nguyên tử sai hóa trị khoanh đỏ); bài gọi tên hiện tên em gõ.",
                          "Every wrong attempt of the class, newest first. Drawings show the student's picture next to the answer; naming shows what was typed."))
            f1, f2 = st.columns(2)
            all_st = sorted({cr.split_student(x["student"])[0] for x in shots}, key=str.lower)
            all_q = sorted({x["q"] for x in shots}, key=lambda q: q_label(q).lower())
            pick_st = f1.multiselect(tx("Lọc theo học sinh", "Filter by student"), all_st, key=f"wg_st_{cls}")
            pick_q = f2.multiselect(tx("Lọc theo câu", "Filter by question"), all_q, key=f"wg_q_{cls}", format_func=q_label)
            shots = [x for x in shots if (not pick_st or cr.split_student(x["student"])[0] in pick_st) and (not pick_q or x["q"] in pick_q)]
            PAGE = 20
            lim_key = f"wg_n_{cls}"
            lim = max(PAGE, int(st.session_state.get(lim_key, PAGE)))
            _bn = bank_by_name()
            for x in shots[:lim]:
                nm_ = x["q"].partition(":")[2]
                c1, c2, c3 = st.columns([2.2, 1.4, 1.4], vertical_alignment="center")
                c1.markdown(f"**{cr.split_student(x['student'])[0]}** · {q_label(x['q'])}  \n"
                            f"{tx('Lần thử', 'Attempt')} {x['attempt']} · {x['ts']}  \n"
                            f"{_KQ_LABEL.get(x['result'], ('❌', 'Sai', 'Wrong'))[0]} {tx(*_KQ_LABEL.get(x['result'], ('', 'Sai', 'Wrong'))[1:])}")
                if x["kind"] == "draw":
                    im, cap_ = draw_given(x["given"])
                    c2.image(im, caption=cap_ or tx("Em vẽ", "Drawn"))
                    if nm_ in _bn:
                        mt_ = Chem.MolFromSmiles(_bn[nm_][1])
                        if mt_ is not None:
                            c3.image(Draw.MolToImage(mt_, size=(320, 220)), caption=tx("Đáp án", "Answer"))
                else:
                    c2.markdown(f"{tx('Em gõ', 'Typed')}: **{html.escape(x['given'] or '—')}**")
                    if nm_ in _bn:
                        c3.markdown(f"{tx('Đáp án', 'Answer')}: **{html.escape(nm_)}**")
            if len(shots) > lim:
                st.caption(tx(f"Đang hiện {lim}/{len(shots)} lượt.", f"Showing {lim} of {len(shots)}."))
                if st.button(tx(f"Xem thêm {min(PAGE, len(shots) - lim)} lượt", "Show more"), key=f"wg_more_{cls}"):
                    st.session_state[lim_key] = lim + PAGE
                    st.rerun()
            elif not shots:
                st.caption(tx("Không có lượt nào khớp bộ lọc.", "No attempts match the filter."))
    hl_head(tx("🔍 Cả lớp tra cứu nhiều ở đâu", "🔍 What the class looks up most"))
    by = {}
    for r in summ:
        for k, v in r["by_kind"].items():
            by[KIND_TAB.get(k, k)] = by.get(KIND_TAB.get(k, k), 0) + v
    if by:
        hl_table([{"Tab": tx(t), tx("Lớp", "Class"): cls, tx("Lượt tra cứu", "Lookups"): v} for t, v in sorted(by.items(), key=lambda x: -x[1])], hide_index=True, width="stretch")
        quiet = [r["name"] for r in summ if r["total"] == 0 or r["last"][:10] < (_now().strftime("%Y-%m-%d"))]
        st.caption(tx(f"{len(summ)} học sinh của lớp đã có lịch sử; {len(quiet)} em chưa hoạt động hôm nay.",
                      f"{len(summ)} students of this class have history; {len(quiet)} were not active today."))
        if quiet:
            with st.expander(tx(f"Các em chưa hoạt động hôm nay ({len(quiet)})", f"Students not active today ({len(quiet)})")):
                st.write(", ".join(cr.split_student(n)[0] for n in sorted(quiet, key=str.lower)))
    else:
        st.info(tx("Chưa có lịch sử tra cứu của học sinh lớp này (học sinh cần đăng nhập lớp).", "No lookup history from this class yet (students must log in to the class)."))


_TCHR_CSS = """<style>
.st-key-tchr [data-testid="stTabs"] [data-baseweb="tab-list"]{gap:.4rem!important;background:#042d3b!important;border:1px solid rgba(5,209,208,.6)!important;border-radius:1rem!important;padding:.4rem!important;overflow-x:auto}
.st-key-tchr [data-testid="stTabs"] button[data-baseweb="tab"]{border-radius:.75rem!important;padding:.7rem 1.2rem!important;height:auto!important;background:transparent}
.st-key-tchr [data-testid="stTabs"] button[data-baseweb="tab"] p{font-size:1.25rem!important;font-weight:800!important;color:#cfeaf4!important;line-height:1.3}
.st-key-tchr [data-testid="stTabs"] button[data-baseweb="tab"]:hover p{color:#fff!important}
.st-key-tchr [data-testid="stTabs"] button[data-baseweb="tab"][aria-selected="true"]{background:linear-gradient(90deg,#05b9bd,#2b9fe0)!important;box-shadow:0 .25rem .8rem rgba(5,160,190,.4)}
.st-key-tchr [data-testid="stTabs"] button[data-baseweb="tab"][aria-selected="true"] p{color:#fff!important}
.st-key-tchr [data-testid="stTabs"] [data-baseweb="tab-highlight"],.st-key-tchr [data-testid="stTabs"] [data-baseweb="tab-border"]{display:none!important}
.hl-banner{display:flex;align-items:center;gap:1rem;margin:.2rem 0 .9rem;padding:1rem 1.3rem;border-radius:1.1rem;color:#fff;
 background:linear-gradient(100deg,#053a4a 0%,#075468 60%,#0a6c82 100%);border:1px solid rgba(5,209,208,.55);border-left:.4rem solid #05d1d0;box-shadow:0 .5rem 1.4rem rgba(3,37,54,.35)}
.hl-banner .hl-ic{flex:0 0 auto;width:3rem;height:3rem;border-radius:.9rem;background:#05c3c6;display:grid;place-items:center;font-size:1.5rem}
.hl-banner .hl-tx{flex:1 1 auto;min-width:0}.hl-banner b{display:block;font-size:1.45rem;font-weight:800;line-height:1.25;color:#fff!important;text-shadow:0 1px 2px rgba(0,0,0,.35)}
.hl-banner span.hl-sub{display:block;font-size:.95rem;font-weight:500;margin-top:.15rem;color:#d9f3f8!important}
.hl-banner .hl-chips{display:flex;flex-wrap:wrap;gap:.45rem;justify-content:flex-end}
.hl-chip{background:#032b38;border:1px solid #05d1d0;border-radius:99px;padding:.25rem .85rem;font-size:.9rem;font-weight:700;color:#fff!important;white-space:nowrap}
.hl-tw{max-height:460px;overflow:auto;border:1px solid rgba(5,209,208,.55);border-radius:.9rem;margin:.2rem 0 .8rem;background:#06222d}
.hl-tw table{width:100%;border-collapse:collapse;font-size:1.05rem}
.hl-tw th{position:sticky;top:0;z-index:1;background:#0a5568;color:#fff;font-weight:800;text-align:left;padding:.6rem .8rem;white-space:normal;vertical-align:bottom;min-width:6.5rem;border-bottom:2px solid #05d1d0}
.hl-tw td{white-space:nowrap;padding:.55rem .8rem;color:#fff;font-weight:600;border-bottom:1px solid rgba(255,255,255,.12)}
.hl-tw tr:nth-child(even) td{background:rgba(255,255,255,.06)}
.hl-tw tr:hover td{background:rgba(5,209,208,.2)}
.hl-tw td:first-child{min-width:17rem;font-size:1.1rem}
.hl-tw td.w{white-space:normal;min-width:24rem}
.hl-tw td.c,.hl-tw th.c{text-align:center}
.hl-tw td.n,.hl-tw th.n{text-align:right;font-variant-numeric:tabular-nums}
.hl-tw td.z{color:#7fa3b3;font-weight:500}
.hl-tw.lt{background:#fff}.hl-tw.lt th{background:#0a7f95}.hl-tw.lt td{color:#0c2a3a;border-bottom-color:#e3eef3}.hl-tw.lt td.z{color:#8aa3b0}
.hl-tw.lt tr:nth-child(even) td{background:#f1f8fb}
.hl-h{display:flex;align-items:center;gap:.6rem;margin:1.1rem 0 .45rem;padding:.45rem .8rem;border-left:.3rem solid #05c3c6;border-radius:.2rem .7rem .7rem .2rem;
 background:rgba(5,195,199,.14);font-weight:800;font-size:1.3rem;line-height:1.3;color:#0c2a3a}
.hl-h.dk{color:#fff}
.hl-h small{font-weight:600;opacity:.8;font-size:.85rem}
.hl-red{border-left-color:#ff6b6b;background:rgba(255,107,107,.14)}
@media(max-width:640px){.hl-banner{flex-wrap:wrap}.hl-banner .hl-chips{justify-content:flex-start}}
</style>"""


def hl_banner(icon, title, sub, chips=()):
    """Thanh tiêu đề nổi bật cho khu vực của giáo viên."""
    ch = "".join(f'<span class="hl-chip">{html.escape(str(c))}</span>' for c in chips)
    st.markdown(f'<div class="hl-banner"><div class="hl-ic">{icon}</div><div class="hl-tx"><b>{html.escape(title)}</b>'
                + (f'<span class="hl-sub">{html.escape(sub)}</span>' if sub else "") + '</div>' + (f'<div class="hl-chips">{ch}</div>' if ch else "") + '</div>',
                unsafe_allow_html=True)


def hl_head(text, sub="", red=False):
    """Tiêu đề mục có vạch màu bên trái cho dễ thấy."""
    st.markdown(f'<div class="hl-h{" hl-red" if red else ""}{" dk" if globals().get("_dark") else ""}">{html.escape(text)}' + (f' <small>{html.escape(sub)}</small>' if sub else "") + '</div>',
                unsafe_allow_html=True)


def hl_table(rows, height=460, **_kw):
    """Bảng HTML chữ to, rõ (thay st.dataframe, vốn vẽ chữ nhỏ và mờ trong giao diện tối)."""
    if not rows:
        return
    cols = list(rows[0].keys())
    isnum = {c: all(isinstance(r.get(c), (int, float)) and not isinstance(r.get(c), bool) for r in rows) for c in cols}
    short = {c: (not isnum[c]) and c != cols[0] and all(len(str(r.get(c, ""))) <= 9 for r in rows) for c in cols}
    head = "".join(f'<th class="{"n" if isnum[c] else "c" if short[c] else ""}">{html.escape(str(c))}</th>' for c in cols)
    body = ""
    for r in rows[:1000]:
        tds = ""
        for c in cols:
            v = r.get(c, "")
            cl = ("n" if isnum[c] else "c" if short[c] else "") + (" z" if (isnum[c] and v == 0) or v == "–" else "") + (" w" if len(str(v)) > 40 else "")
            tds += f'<td class="{cl.strip()}">{html.escape(str(v))}</td>'
        body += f"<tr>{tds}</tr>"
    st.markdown(f'<div class="hl-tw{"" if globals().get("_dark") else " lt"}" style="max-height:{int(height)}px"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>',
                unsafe_allow_html=True)


def teacher_ui():
    """Tab giáo viên: ai đã truy cập, khi nào, tra cứu gì ở tab nào. Dữ liệu đọc từ các tệp đã lưu nên vẫn còn sau khi tắt app."""
    if not cr.is_teacher(cur_auth()):
        return
    st.markdown(_TCHR_CSS, unsafe_allow_html=True)
    with st.container(key="tchr"):
        t1, t2, t3, t4, t6, t5 = st.tabs([tx("🕘 Lịch sử tra cứu", "🕘 Lookup history"), tx("Lớp & tài khoản", "Classes"), tx("Giao bài", "Assign"),
                                          tx("📝 Kết quả kiểm tra", "📝 Test results"), tx("📘 Kết quả luyện tập", "📘 Practice results"),
                                          tx("⚠️ Chỗ hay sai", "⚠️ Weak spots")])
        with t1:
            teacher_students_ui()
        with t2:
            teacher_classes_ui()
        with t3:
            teacher_assign_ui()
        with t4:
            teacher_results_ui(cr.TEST)
        with t6:
            teacher_results_ui(cr.PRACTICE)
        with t5:
            teacher_weak_ui()


def _teacher_view_lookup(name, h):
    """Giáo viên xem lại một lượt tra cứu như học sinh đã thấy: ảnh học sinh đưa lên, hình cấu tạo, kết quả đã lưu."""
    p, k = h.get("p") or {}, h.get("k")
    d = None
    if p.get("rid"):
        try:
            d = json.loads(cr.read_result(cur_auth(), name, p["rid"]) or "null")
        except (OSError, ValueError, cr.Denied):
            d = None
    _shown = False
    if p.get("fid"):   # ảnh gốc (đã nén nhẹ) trong kho ảnh viết tay
        try:
            st.image(cr.read_hw_photo(cur_auth(), p["fid"])[1], caption=tx("Ảnh học sinh chụp hoặc tải lên", "Photo the student took or uploaded"), width=520)
            _shown = True
        except (OSError, cr.Denied):
            pass
    if not _shown and isinstance(d, dict) and d.get("thumb"):
        try:
            st.image(base64.b64decode(d["thumb"]), caption=tx("Ảnh học sinh chụp hoặc tải lên", "Photo the student took or uploaded"), width=360)
        except Exception:
            pass
    if k == "Công thức":
        smi = p.get("smi") or h.get("q", "")
        try:
            mol = Chem.MolFromSmiles(smi)
        except Exception:
            mol = None
        if mol is not None:
            st.image(Draw.MolToImage(mol, size=(360, 260)), caption=f'{h.get("q", "")}  ({smi})')
        else:
            st.caption(smi)
        return
    if not isinstance(d, dict):
        st.info(tx("Lượt này không còn lưu kết quả để xem lại (học sinh đã xóa hoặc đây là lượt cũ).", "No saved result for this lookup (deleted, or an older entry)."))
        return
    try:
        if k == "Hỏi đáp" and d.get("qa"):
            qa = d["qa"]
            st.markdown("**" + tx("Học sinh hỏi", "Student asked") + ":** " + str(qa[0]))
            st.markdown("**" + tx("Trợ lý trả lời", "Assistant replied") + ":**\n\n" + str(qa[1] if len(qa) > 1 else ""))
        elif d.get("mm"):   # sơ đồ tư duy đã lưu: vẽ lại thành hình
            mm = d["mm"]
            L = mindmap_layout(mm["title"], mm["branches"])
            svg = svg_from_layout(L)
            try:
                png = mm_png_bytes(L, svg)
            except Exception:
                png = None
            if png:
                st.download_button("⬇️ Tải ảnh PNG", png, file_name="so_do_tu_duy.png", mime="image/png",
                                   key="his_mm_" + hashlib.sha1(svg.encode("utf-8")).hexdigest()[:10])
            mm_component(svg, L["W"], L["H"], button=not png)
        elif k == "Phản ứng" and d.get("rx"):
            render_reactions(d["rx"])
        elif k == "Dụng cụ" and d.get("eq"):
            render_equipment(d["eq"])
        else:
            with st.expander(tx("Dữ liệu kết quả đã lưu", "Saved result data")):
                st.json({a: b for a, b in d.items() if a != "thumb"})
    except Exception:
        with st.expander(tx("Dữ liệu kết quả đã lưu", "Saved result data")):
            st.json({a: b for a, b in d.items() if a != "thumb"})


def teacher_students_ui():
    if st.button(tx("🔄 Tải lại dữ liệu", "🔄 Refresh data"), key="th_refresh"):
        st.session_state["_th_force"] = True
    try:
        rows = cr.history_summary(cur_auth(), force=st.session_state.pop("_th_force", False))
    except OSError:
        st.error(tx("Không đọc được dữ liệu lịch sử: ", "Cannot read the history data: ") + hs.last_error)
        return
    if not rows:
        st.info(tx("Chưa có học sinh nào được lưu. Học sinh cần đăng nhập để lịch sử được ghi lại.",
                   "No students saved yet. Students must log in for their history to be recorded."))
        return
    today = _now().strftime("%Y-%m-%d")
    n_today = sum(1 for r in rows if r["last"].startswith(today))
    hl_banner("🕘", tx("Lịch sử tra cứu của học sinh", "Students' lookup history"),
              "",
              [tx(f"{len(rows)} học sinh", f"{len(rows)} students"), tx(f"{sum(r['total'] for r in rows)} lượt tra cứu", f"{sum(r['total'] for r in rows)} lookups"),
               tx(f"{n_today} em hôm nay", f"{n_today} today")])
    a, b, c = st.columns(3)
    a.metric(tx("Số học sinh", "Students"), len(rows))
    b.metric(tx("Tổng lượt tra cứu", "Total lookups"), sum(r["total"] for r in rows))
    c.metric(tx("Truy cập hôm nay", "Active today"), n_today)

    kinds = list(KIND_TAB)
    hl_head(tx("👥 Danh sách học sinh", "👥 Student list"))
    table = [{tx("Học sinh", "Student"): cr.split_student(r["name"])[0], tx("Lớp", "Class"): cr.split_student(r["name"])[1],
              tx("Lần đầu", "First seen"): r["first"], tx("Gần nhất", "Last seen"): r["last"],
              tx("Số lần truy cập", "Visits"): r["visits"], tx("Tổng lượt", "Lookups"): r["total"],
              **{tx(k): r["by_kind"].get(k, 0) for k in kinds}} for r in rows]
    hl_table(table, hide_index=True, width="stretch")

    hl_head(tx("🔎 Từng lượt tra cứu của một học sinh", "🔎 One student's lookups"))
    by_slug = {r["slug"]: r for r in rows}
    sel = st.selectbox(tx("Chọn học sinh", "Choose a student"), list(by_slug), format_func=lambda k: f'{by_slug[k]["name"]} ({by_slug[k]["total"]})', key="th_pick")
    r = by_slug[sel]
    items = cr.read_history(cur_auth(), r["name"])
    f1, f2 = st.columns(2)
    _all_tabs = list(dict.fromkeys(KIND_TAB.values())) + sorted({h.get("k", "") for h in items if h.get("k") and h.get("k") not in KIND_TAB} - set(KIND_TAB.values()))
    tabs_pick = f1.multiselect(tx("Lọc theo tab", "Filter by tab"), _all_tabs, format_func=tx, key="th_tabs")
    day_pick = f2.selectbox(tx("Lọc theo ngày", "Filter by date"), [""] + sorted({h.get("d", "") for h in items}, reverse=True),
                            format_func=lambda d: d or tx("Tất cả", "All"), key="th_day")
    shown = [h for h in items if (not tabs_pick or KIND_TAB.get(h.get("k"), h.get("k", "")) in tabs_pick) and (not day_pick or h.get("d") == day_pick)]
    st.caption(tx(f'{r["name"]}: {r["visits"]} lần truy cập, lần gần nhất {r["last"]}. Hiện {len(shown)}/{len(items)} lượt tra cứu.',
                  f'{r["name"]}: {r["visits"]} visits, last seen {r["last"]}. Showing {len(shown)}/{len(items)} lookups.'))
    _nm, _cl = cr.split_student(r["name"])
    hl_table([{tx("Học sinh", "Student"): _nm, tx("Lớp", "Class"): _cl, tx("Ngày", "Date"): h.get("d", ""), tx("Giờ", "Time"): h.get("t", ""),
                   "Tab": tx(KIND_TAB.get(h.get("k"), "")), tx("Loại", "Type"): tx(h.get("k", "")), tx("Nội dung tra cứu", "Lookup"): h.get("q", "")} for h in shown],
                 hide_index=True, width="stretch")
    _viewable = [h for h in shown if (h.get("p") or {}).get("rid") or (h.get("p") or {}).get("smi") or h.get("k") == "Công thức"]
    if _viewable:
        hl_head(tx("🖼️ Xem hình và kết quả của một lượt", "🖼️ View the picture and result of a lookup"))
        _vi = st.selectbox(tx("Chọn lượt tra cứu", "Choose a lookup"), range(len(_viewable)), key="th_view",
                           format_func=lambda i: f'{_viewable[i].get("d", "")} {_viewable[i].get("t", "")} · {tx(_viewable[i].get("k", ""))} · {str(_viewable[i].get("q", ""))[:50]}')
        _teacher_view_lookup(r["name"], _viewable[_vi])
    with st.expander(tx("Các lần truy cập (mỗi lần học sinh đăng nhập)", "Visits (each time the student logged in)")):
        st.write(", ".join(r["visit_log"][:60]) or "-")

    d1, d2 = st.columns(2)
    d1.download_button(tx("⬇️ Tải học sinh này (CSV)", "⬇️ Download this student (CSV)"), hs.to_csv([(r["name"], h) for h in items], tab_of=lambda k: KIND_TAB.get(k, "")),
                       file_name=f'lich_su_{r["slug"]}.csv', mime="text/csv", key="th_dl_one")
    d2.download_button(tx("⬇️ Tải cả lớp (CSV)", "⬇️ Download whole class (CSV)"),
                       hs.to_csv([(x["name"], h) for x in rows for h in cr.read_history(cur_auth(), x["name"])], tab_of=lambda k: KIND_TAB.get(k, "")),
                       file_name="lich_su_ca_lop.csv", mime="text/csv", key="th_dl_all")
    with st.expander(tx("Xóa dữ liệu học sinh này", "Delete this student's data")):
        if st.checkbox(tx(f'Tôi chắc chắn muốn xóa toàn bộ dữ liệu của "{r["name"]}"', f'I am sure I want to delete all data of "{r["name"]}"'), key="th_sure"):
            if st.button(tx("Xóa", "Delete"), key="th_del"):
                cr.delete_history(cur_auth(), r["name"])
                st.session_state["th_sure"] = False
                st.rerun()


# ---------------- Tài liệu học tập (dữ liệu tra cứu có sẵn, không gọi AI) ----------------
_PT_NAMES = ("Hiđro,Heli,Liti,Beri,Bo,Cacbon,Nitơ,Oxi,Flo,Neon,Natri,Magie,Nhôm,Silic,Photpho,Lưu huỳnh,Clo,Agon,Kali,Canxi,"
             "Scandi,Titan,Vanađi,Crom,Mangan,Sắt,Coban,Niken,Đồng,Kẽm,Gali,Gecmani,Asen,Selen,Brom,Kripton,Rubiđi,Stronti,Ytri,Zirconi,"
             "Niobi,Molipđen,Tecneti,Rutheni,Rodi,Palađi,Bạc,Cađimi,Inđi,Thiếc,Antimon,Telu,Iot,Xenon,Xesi,Bari,Lantan,Xeri,"
             "Prazeođim,Neođim,Prometi,Samari,Europi,Gađolini,Tecbi,Đisprozi,Honmi,Eribi,Tuli,Ytecbi,Luteti,Hafni,Tantan,Vonfram,"
             "Reni,Osmi,Iriđi,Platin,Vàng,Thủy ngân,Tali,Chì,Bitmut,Poloni,Atatin,Radon,Franxi,Radi,Actini,Thori,Protactini,Urani,"
             "Neptuni,Plutoni,Amerixi,Curi,Berkeli,Califoni,Ensteni,Fecmi,Menđelevi,Nobeli,Lorenxi,Rutherfordi,Đubni,Seaborgi,Bohri,"
             "Hassi,Meitneri,Đacmstati,Rơnghen,Copernixi,Nihoni,Flerovi,Moscovi,Livermori,Tennessin,Oganesson").split(",")
assert len(_PT_NAMES) == 118

_PT_CATS = {
    "kl-kiem": ("Kim loại kiềm", {3, 11, 19, 37, 55, 87}),
    "kl-kt": ("Kim loại kiềm thổ", {4, 12, 20, 38, 56, 88}),
    "chuyen": ("Kim loại chuyển tiếp", set(range(21, 31)) | set(range(39, 49)) | set(range(72, 81)) | set(range(104, 113))),
    "sau-chuyen": ("Kim loại khác", {13, 31, 49, 50, 81, 82, 83, 84, 113, 114, 115, 116}),
    "a-kim-loai": ("Bán kim loại", {5, 14, 32, 33, 51, 52}),
    "phi-kim": ("Phi kim", {1, 6, 7, 8, 15, 16, 34}),
    "halogen": ("Halogen", {9, 17, 35, 53, 85, 117}),
    "khi-hiem": ("Khí hiếm", {2, 10, 18, 36, 54, 86, 118}),
    "lantan": ("Họ lantan", set(range(57, 72))),
    "actini": ("Họ actini", set(range(89, 104))),
}
assert set().union(*[v[1] for v in _PT_CATS.values()]) == set(range(1, 119))
_NO_STABLE = {43, 61} | set(range(84, 90)) | set(range(93, 119))  # không có đồng vị bền: ghi số khối trong ngoặc vuông


def _pt_cat(z):
    return next(k for k, (_, s) in _PT_CATS.items() if z in s)


def _pt_pos(z):
    """Trả về (hàng, cột) trên lưới bảng tuần hoàn dạng 18 cột."""
    if z == 1: return 1, 1
    if z == 2: return 1, 18
    if 3 <= z <= 4: return 2, z - 2
    if 5 <= z <= 10: return 2, z + 8
    if 11 <= z <= 12: return 3, z - 10
    if 13 <= z <= 18: return 3, z
    if 19 <= z <= 36: return 4, z - 18
    if 37 <= z <= 54: return 5, z - 36
    if z in (55, 56): return 6, z - 54
    if 57 <= z <= 71: return 9, z - 54
    if 72 <= z <= 86: return 6, z - 68
    if z in (87, 88): return 7, z - 86
    if 89 <= z <= 103: return 10, z - 86
    return 7, z - 100


def _pt_mass(z):
    m = Chem.GetPeriodicTable().GetAtomicWeight(z)
    return f"[{round(m)}]" if z in _NO_STABLE else f"{m:.2f}"


@st.dialog("Bảng tuần hoàn các nguyên tố hóa học", width="large")
def periodic_dialog():
    pt = Chem.GetPeriodicTable()
    cells = ['<div class="ptc ptx" style="grid-row:6;grid-column:3"><b>57–71</b></div>',
             '<div class="ptc ptx" style="grid-row:7;grid-column:3"><b>89–103</b></div>']
    for z in range(1, 119):
        r, c = _pt_pos(z)
        sym, nm = pt.GetElementSymbol(z), _PT_NAMES[z - 1]
        cell_nm = i18n.ELEMENTS_EN[z - 1] if i18n.lang() == "en" else nm   # ô nhỏ: chỉ một tên; chú thích (title) hiện cả hai
        cells.append(f'<div class="ptc {_pt_cat(z)}" style="grid-row:{r};grid-column:{c}" title="{z} · {i18n.element_name(z, nm)}">'
                     f'<i>{z}</i><b>{sym}</b><span>{cell_nm}</span><em>{_pt_mass(z)}</em></div>')
    legend = "".join(f'<span><i class="{k}"></i>{v[0]}</span>' for k, v in _PT_CATS.items())
    st.markdown(f'<div class="ptwrap"><div class="ptgrid">{"".join(cells)}</div></div><div class="ptleg">{legend}</div>', unsafe_allow_html=True)
    st.caption("Khối lượng nguyên tử tính theo RDKit (đơn vị amu). Số trong ngoặc vuông [ ] là số khối của đồng vị bền nhất, "
               "dùng cho nguyên tố không có đồng vị bền.")
    opts = [f"{z} · {pt.GetElementSymbol(z)} · {i18n.element_name(z, _PT_NAMES[z - 1])}" for z in range(1, 119)]
    pick = st.selectbox("Tra cứu một nguyên tố", opts, index=5, key="pt_pick")
    z = opts.index(pick) + 1
    r, c = _pt_pos(z)
    a, b, d, e = st.columns(4)
    a.metric("Số hiệu (Z)", z)
    b.metric("Ký hiệu", pt.GetElementSymbol(z))
    d.metric("Khối lượng", _pt_mass(z))
    e.metric("Nhóm", _PT_CATS[_pt_cat(z)][0])
    if r >= 9:
        st.markdown(f"**Chu kì:** {6 if r == 9 else 7} (hàng riêng bên dưới bảng)")
    else:
        st.markdown(f"**Chu kì:** {r} · **Cột:** {c}")


def _sub(s):
    """Chuyển chữ số sau chữ cái hoặc dấu ngoặc đóng thành chỉ số dưới."""
    return re.sub(r"(?<=[A-Za-z\)])(\d+)", lambda m: m.group(1).translate(SUB), s).replace(")n", ")ₙ")


ORG_ROWS = [  # (loại hợp chất, công thức chung, nhóm chức hoặc đặc điểm, ví dụ)
    ("Ankan", "C<sub>n</sub>H<sub>2n+2</sub> (n ≥ 1)", "Chỉ có liên kết đơn", "CH4 (metan), C2H6 (etan)"),
    ("Xicloankan (1 vòng)", "C<sub>n</sub>H<sub>2n</sub> (n ≥ 3)", "Mạch vòng, liên kết đơn", "C3H6 (xiclopropan)"),
    ("Anken", "C<sub>n</sub>H<sub>2n</sub> (n ≥ 2)", "1 liên kết đôi C=C", "C2H4 (eten)"),
    ("Ankađien", "C<sub>n</sub>H<sub>2n–2</sub> (n ≥ 3)", "2 liên kết đôi C=C", "C4H6 (buta-1,3-đien)"),
    ("Ankin", "C<sub>n</sub>H<sub>2n–2</sub> (n ≥ 2)", "1 liên kết ba C≡C", "C2H2 (etin)"),
    ("Aren (đồng đẳng benzen)", "C<sub>n</sub>H<sub>2n–6</sub> (n ≥ 6)", "Có vòng benzen", "C6H6 (benzen), C7H8 (toluen)"),
    ("Dẫn xuất halogen no, đơn chức", "C<sub>n</sub>H<sub>2n+1</sub>X", "–X (F, Cl, Br, I)", "CH3Cl, C2H5Br"),
    ("Ancol no, đơn chức, mạch hở", "C<sub>n</sub>H<sub>2n+1</sub>OH (C<sub>n</sub>H<sub>2n+2</sub>O)", "–OH gắn vào C no", "CH3OH, C2H5OH"),
    ("Phenol", "C<sub>6</sub>H<sub>5</sub>OH", "–OH gắn trực tiếp vào vòng benzen", "C6H5OH"),
    ("Anđehit no, đơn chức, mạch hở", "C<sub>n</sub>H<sub>2n+1</sub>CHO (C<sub>n</sub>H<sub>2n</sub>O)", "–CHO", "HCHO, CH3CHO"),
    ("Xeton no, đơn chức, mạch hở", "C<sub>n</sub>H<sub>2n</sub>O (n ≥ 3)", ">C=O", "CH3COCH3 (propanon)"),
    ("Axit cacboxylic no, đơn chức, mạch hở", "C<sub>n</sub>H<sub>2n+1</sub>COOH (C<sub>n</sub>H<sub>2n</sub>O<sub>2</sub>)", "–COOH", "HCOOH, CH3COOH"),
    ("Este no, đơn chức, mạch hở", "C<sub>n</sub>H<sub>2n</sub>O<sub>2</sub> (n ≥ 2)", "–COO–", "HCOOCH3, CH3COOC2H5"),
    ("Amin no, đơn chức, mạch hở", "C<sub>n</sub>H<sub>2n+3</sub>N (n ≥ 1)", "–NH2 (amin bậc 1)", "CH3NH2, C2H5NH2"),
    ("Amino axit", "H<sub>2</sub>N–R–COOH", "–NH2 và –COOH", "H2NCH2COOH (glyxin)"),
    ("Glucozơ, fructozơ", "C<sub>6</sub>H<sub>12</sub>O<sub>6</sub>", "Monosaccarit", "C6H12O6"),
    ("Saccarozơ, mantozơ", "C<sub>12</sub>H<sub>22</sub>O<sub>11</sub>", "Đisaccarit", "C12H22O11"),
    ("Tinh bột, xenlulozơ", "(C<sub>6</sub>H<sub>10</sub>O<sub>5</sub>)<sub>n</sub>", "Polisaccarit", "(C6H10O5)n"),
    ("Chất béo", "(RCOO)<sub>3</sub>C<sub>3</sub>H<sub>5</sub>", "Trieste của glixerol với axit béo", "(C17H35COO)3C3H5 (tristearin)"),
]


@st.dialog("Công thức hợp chất hữu cơ", width="large")
def organic_dialog():
    rows = "".join(f"<tr><td><b>{a}</b></td><td>{b}</td><td>{_sub(c)}</td><td>{_sub(d)}</td></tr>" for a, b, c, d in ORG_ROWS)
    st.markdown('<div class="reftbl"><table><thead><tr><th>Loại hợp chất</th><th>Công thức chung</th><th>Nhóm chức / đặc điểm</th><th>Ví dụ</th></tr></thead>'
                f'<tbody>{rows}</tbody></table></div>', unsafe_allow_html=True)
    st.markdown("**Độ bất bão hòa:** k = (2C + 2 + N + P − H − X) / 2, trong đó X là tổng số nguyên tử halogen (hợp chất CxHyOz: k = (2x + 2 − y) / 2). "
                "k bằng tổng số vòng và số liên kết π (một liên kết đôi tính 1, một liên kết ba tính 2).")
    st.caption("Các chất đồng đẳng hơn kém nhau một hoặc nhiều nhóm CH2.")
    st.button("Mở công cụ Công thức cấu tạo", key="org_open", on_click=go, args=(STRUCT,))


# Mỗi phương trình: (loại, vế trái, vế phải, điều kiện, mũi tên). Vế là danh sách (hệ số, công thức).
RX_ORG = [
    ("Thế", [(1, "CH4"), (1, "Cl2")], [(1, "CH3Cl"), (1, "HCl")], "ánh sáng", "→"),
    ("Cộng H2", [(1, "CH2=CH2"), (1, "H2")], [(1, "CH3CH3")], "Ni, t°", "→"),
    ("Cộng Br2", [(1, "CH2=CH2"), (1, "Br2")], [(1, "CH2BrCH2Br")], "", "→"),
    ("Cộng HX", [(1, "CH2=CH2"), (1, "HCl")], [(1, "CH3CH2Cl")], "", "→"),
    ("Cộng H2O", [(1, "CH2=CH2"), (1, "H2O")], [(1, "CH3CH2OH")], "H⁺, t°", "→"),
    ("Cộng Br2 (ankin)", [(1, "CH≡CH"), (2, "Br2")], [(1, "CHBr2CHBr2")], "", "→"),
    ("Tách nước", [(1, "CH3CH2OH")], [(1, "CH2=CH2"), (1, "H2O")], "H2SO4 đặc, 170°C", "→"),
    ("Oxi hóa ancol", [(2, "CH3CH2OH"), (1, "O2")], [(2, "CH3CHO"), (2, "H2O")], "Cu, t°", "→"),
    ("Đốt cháy", [(1, "C2H4"), (3, "O2")], [(2, "CO2"), (2, "H2O")], "t°", "→"),
    ("Đốt cháy", [(2, "C2H6"), (7, "O2")], [(4, "CO2"), (6, "H2O")], "t°", "→"),
    ("Thế (benzen)", [(1, "C6H6"), (1, "Br2")], [(1, "C6H5Br"), (1, "HBr")], "Fe, t°", "→"),
    ("Nitro hóa", [(1, "C6H6"), (1, "HNO3")], [(1, "C6H5NO2"), (1, "H2O")], "H2SO4 đặc", "→"),
    ("Thế (phenol)", [(1, "C6H5OH"), (3, "Br2")], [(1, "C6H2Br3OH↓"), (3, "HBr")], "", "→"),
    ("Este hóa", [(1, "CH3COOH"), (1, "C2H5OH")], [(1, "CH3COOC2H5"), (1, "H2O")], "H2SO4 đặc, t°", "⇌"),
    ("Xà phòng hóa", [(1, "CH3COOC2H5"), (1, "NaOH")], [(1, "CH3COONa"), (1, "C2H5OH")], "t°", "→"),
    ("Tráng bạc", [(1, "CH3CHO"), (2, "AgNO3"), (3, "NH3"), (1, "H2O")], [(1, "CH3COONH4"), (2, "Ag↓"), (2, "NH4NO3")], "t°", "→"),
    ("Lên men", [(1, "C6H12O6")], [(2, "C2H5OH"), (2, "CO2↑")], "enzim, 30–35°C", "→"),
    ("Axit – bazơ", [(1, "CH3COOH"), (1, "NaOH")], [(1, "CH3COONa"), (1, "H2O")], "", "→"),
    ("Amin + axit", [(1, "C6H5NH2"), (1, "HCl")], [(1, "C6H5NH3Cl")], "", "→"),
]
RX_INORG = [
    ("Kim loại + axit", [(1, "Zn"), (2, "HCl")], [(1, "ZnCl2"), (1, "H2↑")], "", "→"),
    ("Kim loại + axit", [(2, "Al"), (6, "HCl")], [(2, "AlCl3"), (3, "H2↑")], "", "→"),
    ("Kim loại + muối", [(1, "Fe"), (1, "CuSO4")], [(1, "FeSO4"), (1, "Cu")], "", "→"),
    ("Kim loại + nước", [(2, "Na"), (2, "H2O")], [(2, "NaOH"), (1, "H2↑")], "", "→"),
    ("Trung hòa", [(1, "NaOH"), (1, "HCl")], [(1, "NaCl"), (1, "H2O")], "", "→"),
    ("Trao đổi (kết tủa)", [(1, "AgNO3"), (1, "NaCl")], [(1, "AgCl↓"), (1, "NaNO3")], "", "→"),
    ("Trao đổi (kết tủa)", [(1, "BaCl2"), (1, "H2SO4")], [(1, "BaSO4↓"), (2, "HCl")], "", "→"),
    ("Muối cacbonat + axit", [(1, "CaCO3"), (2, "HCl")], [(1, "CaCl2"), (1, "CO2↑"), (1, "H2O")], "", "→"),
    ("Oxit axit + bazơ", [(1, "Ca(OH)2"), (1, "CO2")], [(1, "CaCO3↓"), (1, "H2O")], "", "→"),
    ("Phân hủy", [(1, "CaCO3")], [(1, "CaO"), (1, "CO2↑")], "t°", "→"),
    ("Phân hủy", [(2, "KClO3")], [(2, "KCl"), (3, "O2↑")], "MnO2, t°", "→"),
    ("Hóa hợp", [(2, "H2"), (1, "O2")], [(2, "H2O")], "t°", "→"),
    ("Hóa hợp", [(2, "Mg"), (1, "O2")], [(2, "MgO")], "t°", "→"),
    ("Oxit kim loại + H2", [(1, "CuO"), (1, "H2")], [(1, "Cu"), (1, "H2O")], "t°", "→"),
    ("Luyện gang", [(1, "Fe2O3"), (3, "CO")], [(2, "Fe"), (3, "CO2")], "t°", "→"),
    ("Axit đặc", [(1, "Cu"), (2, "H2SO4")], [(1, "CuSO4"), (1, "SO2↑"), (2, "H2O")], "H2SO4 đặc, t°", "→"),
]


# Phương trình oxi hóa - khử thường gặp, kèm chất khử, chất oxi hóa (soạn tay, máy kiểm tra cân bằng nguyên tử bên dưới)
RX_REDOX = [
    ("Kim loại + axit", [(1, "Zn"), (2, "HCl")], [(1, "ZnCl2"), (1, "H2↑")], "", "→",
     "Chất khử (bị oxi hóa): Zn · Chất oxi hóa (bị khử): HCl"),
    ("Kim loại + muối", [(1, "Fe"), (1, "CuSO4")], [(1, "FeSO4"), (1, "Cu")], "", "→",
     "Chất khử (bị oxi hóa): Fe · Chất oxi hóa (bị khử): CuSO4"),
    ("Kim loại + nước", [(2, "Na"), (2, "H2O")], [(2, "NaOH"), (1, "H2↑")], "", "→",
     "Chất khử (bị oxi hóa): Na · Chất oxi hóa (bị khử): H2O"),
    ("Oxit kim loại + H2", [(1, "CuO"), (1, "H2")], [(1, "Cu"), (1, "H2O")], "t°", "→",
     "Chất khử (bị oxi hóa): H2 · Chất oxi hóa (bị khử): CuO"),
    ("Luyện gang", [(1, "Fe2O3"), (3, "CO")], [(2, "Fe"), (3, "CO2")], "t°", "→",
     "Chất khử (bị oxi hóa): CO · Chất oxi hóa (bị khử): Fe2O3"),
    ("Axit đặc", [(1, "Cu"), (2, "H2SO4")], [(1, "CuSO4"), (1, "SO2↑"), (2, "H2O")], "H2SO4 đặc, t°", "→",
     "Chất khử (bị oxi hóa): Cu · Chất oxi hóa (bị khử): H2SO4"),
    ("Điều chế Cl2", [(1, "MnO2"), (4, "HCl")], [(1, "MnCl2"), (1, "Cl2↑"), (2, "H2O")], "HCl đặc, t°", "→",
     "Chất khử (bị oxi hóa): HCl · Chất oxi hóa (bị khử): MnO2"),
    ("KMnO4 + HCl đặc", [(2, "KMnO4"), (16, "HCl")], [(2, "KCl"), (2, "MnCl2"), (5, "Cl2↑"), (8, "H2O")], "", "→",
     "Chất khử (bị oxi hóa): HCl · Chất oxi hóa (bị khử): KMnO4"),
    ("Tự oxi hóa – khử", [(1, "Cl2"), (2, "NaOH")], [(1, "NaCl"), (1, "NaClO"), (1, "H2O")], "", "→",
     "Cl2 vừa là chất khử vừa là chất oxi hóa."),
    ("Nội phân tử", [(2, "KClO3")], [(2, "KCl"), (3, "O2↑")], "MnO2, t°", "→",
     "KClO3 vừa là chất khử (bị oxi hóa) vừa là chất oxi hóa (bị khử)."),
]


def _atoms(formula):
    """Đếm nguyên tử của một công thức (hỗ trợ ngoặc), bỏ ký hiệu ↑ ↓ = ≡."""
    f = re.sub(r"[↑↓=≡]", "", formula)
    stack = [{}]
    for tok in re.findall(r"([A-Z][a-z]?)(\d*)|(\()|\)(\d*)", f):
        el, n, op, cn = tok
        if el:
            stack[-1][el] = stack[-1].get(el, 0) + (int(n) if n else 1)
        elif op:
            stack.append({})
        else:
            grp = stack.pop()
            for k, v in grp.items():
                stack[-1][k] = stack[-1].get(k, 0) + v * (int(cn) if cn else 1)
    return stack[0]


def rx_balanced(left, right):
    def tot(side):
        c = Counter()
        for k, f in side:
            for el, v in _atoms(f).items():
                c[el] += k * v
        return c
    return tot(left) == tot(right)


def _rx_html(rows):
    out = []
    for typ, L, R, cond, arrow in rows:
        side = lambda s: " + ".join((f"{k} " if k > 1 else "") + html.escape(_sub(f)) for k, f in s)
        arr = f'<span class="rxa"><small>{html.escape(_sub(cond))}</small><i>{arrow}</i></span>'
        out.append(f'<div class="rxr"><span class="rxt">{html.escape(_sub(typ))}</span><div class="rxe">{side(L)}{arr}{side(R)}</div></div>')
    return "".join(out)


def _rx_redox_html(rows):
    out = []
    for typ, L, R, cond, arrow, note in rows:
        side = lambda s_: " + ".join((f"{k} " if k > 1 else "") + html.escape(_sub(f)) for k, f in s_)
        arr = f'<span class="rxa"><small>{html.escape(_sub(cond))}</small><i>{arrow}</i></span>'
        out.append(f'<div class="rxr"><span class="rxt">{html.escape(_sub(typ))}</span><div class="rxe">{side(L)}{arr}{side(R)}</div></div>'
                   f'<div style="font-size:.86rem;color:#57817f;margin:-4px 0 10px 4px;line-height:1.5">{html.escape(_sub(note))}</div>')
    return "".join(out)


@st.dialog("Phương trình phản ứng thường gặp", width="large")
def reactions_dialog():
    t1, t2, t3 = st.tabs(["Hóa hữu cơ", "Hóa vô cơ", "Oxi hóa – khử"])
    with t1:
        st.markdown(_rx_html(RX_ORG), unsafe_allow_html=True)
        st.caption("Trùng hợp: nCH₂=CH₂ → (–CH₂–CH₂–)ₙ (điều kiện: t°, p, xúc tác).")
    with t2:
        st.markdown(_rx_html(RX_INORG), unsafe_allow_html=True)
    with t3:
        st.caption("Chất khử (tính khử) = chất bị oxi hóa. Chất oxi hóa (tính oxi hóa) = chất bị khử.")
        st.markdown(_rx_redox_html(RX_REDOX), unsafe_allow_html=True)
    st.caption("Các phương trình đã được máy kiểm tra cân bằng nguyên tử. ↑ là chất khí, ↓ là chất kết tủa. Điều kiện ghi trên mũi tên.")
    st.button("Mở công cụ Phương trình phản ứng", key="rx_open", on_click=go, args=(REACT,))


@st.dialog("Mẹo & lưu ý", width="large")
def tips_dialog():
    st.markdown("**Chụp ảnh để máy đọc chính xác**\n"
                "- Viết công thức rõ nét, nền sáng, mỗi ảnh chỉ một chất.\n"
                "- Chụp thẳng góc, đủ sáng, tránh bóng đổ và nếp gấp giấy.\n"
                "- Công thức sai hóa trị sẽ được máy chỉ rõ nguyên tử sai, hãy sửa lại hình vẽ rồi chụp lại.\n"
                "- Nếu nhận dạng sai, nhập lại công thức rồi phân tích lại ngay dưới kết quả.\n\n"
                "**Gọi tên và quy tắc hay dùng (theo SGK)**\n"
                "- Danh pháp thay thế: chọn mạch chính dài nhất có nhóm chức, đánh số từ phía gần nhóm chức, "
                "gọi tên nhánh theo thứ tự chữ cái.\n"
                "- Quy tắc Mác-côp-nhi-côp: khi cộng HX hoặc H₂O vào anken bất đối xứng, H cộng vào C có nhiều H hơn, "
                "X hoặc OH cộng vào C có ít H hơn.\n"
                "- Quy tắc Zai-xép: khi tách HX hoặc H₂O, ưu tiên tách H ở C bên cạnh có bậc cao hơn.\n"
                "- Thế vào vòng benzen: –OH, –NH₂, –CH₃ định hướng vị trí o- và p-; –NO₂, –COOH, –CHO định hướng vị trí m-.\n"
                "- Khi cân bằng, kiểm tra số nguyên tử từng nguyên tố hai vế bằng nhau; C luôn có hóa trị 4.\n\n"
                "")


# ---------------- Bảng tính tan (axit, bazơ, muối) ----------------
# Cation: (nhãn hiển thị, ký hiệu để ghép công thức, điện tích)
SOL_CATIONS = [("H⁺", "H", 1), ("Na⁺", "Na", 1), ("K⁺", "K", 1), ("NH₄⁺", "NH4", 1), ("Ag⁺", "Ag", 1), ("Mg²⁺", "Mg", 2),
               ("Ca²⁺", "Ca", 2), ("Ba²⁺", "Ba", 2), ("Zn²⁺", "Zn", 2), ("Hg²⁺", "Hg", 2), ("Pb²⁺", "Pb", 2), ("Cu²⁺", "Cu", 2),
               ("Fe²⁺", "Fe", 2), ("Fe³⁺", "Fe", 3), ("Al³⁺", "Al", 3)]
# Anion (cột): (nhãn, gốc, điện tích, gốc nhiều nguyên tử cần ngoặc khi có chỉ số)
SOL_ANIONS = [("OH⁻", "OH", 1, True), ("Cl⁻", "Cl", 1, False), ("NO₃⁻", "NO3", 1, True), ("CH₃COO⁻", "CH3COO", 1, True),
              ("S²⁻", "S", 2, False), ("SO₃²⁻", "SO3", 2, True), ("SO₄²⁻", "SO4", 2, True), ("CO₃²⁻", "CO3", 2, True),
              ("SiO₃²⁻", "SiO3", 2, True), ("PO₄³⁻", "PO4", 3, True)]
# Mã: t = tan, i = ít tan, k = không tan (kết tủa), b = tan nhưng bay hơi hoặc dễ phân hủy, x = không tồn tại hoặc bị nước phân hủy, ? = chưa có số liệu chắc chắn
SOL_DATA = {
    #        OH   Cl   NO3  Ac   S    SO3  SO4  CO3  SiO3 PO4
    "H":    "x    b    b    b    b    b    t    b    k    t",
    "Na":   "t    t    t    t    t    t    t    t    t    t",
    "K":    "t    t    t    t    t    t    t    t    t    t",
    "NH4":  "b    t    t    t    t    t    t    t    ?    t",
    "Ag":   "x    k    t    i    k    k    i    k    ?    k",
    "Mg":   "k    t    t    t    x    i    t    k    k    k",
    "Ca":   "i    t    t    t    x    k    i    k    k    k",
    "Ba":   "t    t    t    t    ?    k    k    k    k    k",
    "Zn":   "k    t    t    t    k    k    t    k    k    k",
    "Hg":   "x    t    t    t    k    ?    x    x    ?    k",
    "Pb":   "k    i    t    t    k    k    k    k    k    k",
    "Cu":   "k    t    t    t    k    x    t    x    k    k",
    "Fe2":  "k    t    t    t    k    k    t    k    k    k",
    "Fe3":  "k    t    t    t    x    x    t    x    k    k",
    "Al":   "k    t    t    t    x    x    t    x    k    k",
}
SOL_KEY = {("Fe", 2): "Fe2", ("Fe", 3): "Fe3"}
SOL_TEXT = {"t": ("Tan", "sol-t"), "i": ("Ít tan", "sol-i"), "k": ("Không tan (kết tủa)", "sol-k"),
            "b": ("Tan, bay hơi hoặc dễ phân hủy", "sol-b"), "x": ("Không tồn tại hoặc bị nước phân hủy", "sol-x"),
            "?": ("Chưa có số liệu chắc chắn", "sol-q")}


def _sol_code(ci, ai):
    sym, ch = SOL_CATIONS[ci][1], SOL_CATIONS[ci][2]
    return SOL_DATA[SOL_KEY.get((sym, ch), sym)].split()[ai]


def _sol_formula(ci, ai):
    from math import gcd
    _, csym, cch = SOL_CATIONS[ci]
    _, asym, ach, apoly = SOL_ANIONS[ai]
    g = gcd(cch, ach)
    nc, na = ach // g, cch // g
    if csym == "H" and asym == "CH3COO":
        return "CH₃COOH"
    if csym == "H" and asym == "OH":
        return "H₂O"
    c = csym if nc == 1 else (f"({csym})" if csym == "NH4" else csym) + str(nc)
    a = asym if na == 1 else (f"({asym})" if apoly else asym) + str(na)
    return _sub(c + a)


def _sol_table(sel=None):
    head = "".join(f"<th>{a[0]}</th>" for a in SOL_ANIONS)
    rows = []
    for ci, c in enumerate(SOL_CATIONS):
        cells = []
        for ai in range(len(SOL_ANIONS)):
            code = _sol_code(ci, ai)
            cls = SOL_TEXT[code][1] + (" sol-sel" if sel == (ci, ai) else "")
            cells.append(f'<td class="{cls}" title="{html.escape(_sol_formula(ci, ai))}: {SOL_TEXT[code][0]}">{ "–" if code == "x" else code}</td>')
        rows.append(f"<tr><th>{c[0]}</th>{''.join(cells)}</tr>")
    return f'<div class="soltbl"><table><thead><tr><th></th>{head}</tr></thead><tbody>{"".join(rows)}</tbody></table></div>'


@st.dialog("Bảng tính tan trong nước", width="large")
def solubility_dialog():
    st.markdown("Chọn một cation và một anion để tra tính tan của hợp chất tạo thành. Ô đang chọn được viền sáng trong bảng.")
    c1, c2 = st.columns(2)
    ci = c1.selectbox("Cation (kim loại, H, NH₄)", range(len(SOL_CATIONS)), format_func=lambda i: SOL_CATIONS[i][0], index=1, key="sol_cat")
    ai = c2.selectbox("Anion (gốc axit, OH)", range(len(SOL_ANIONS)), format_func=lambda i: SOL_ANIONS[i][0], index=1, key="sol_an")
    code = _sol_code(ci, ai)
    txt, cls = SOL_TEXT[code]
    st.markdown(f'<div class="solres"><b>{_sol_formula(ci, ai)}</b><span class="solbadge {cls}">{txt}</span></div>', unsafe_allow_html=True)
    st.markdown(_sol_table((ci, ai)), unsafe_allow_html=True)
    st.markdown('<div class="sollg"><span class="sol-t">t</span> tan <span class="sol-i">i</span> ít tan <span class="sol-k">k</span> không tan (kết tủa) '
                '<span class="sol-b">b</span> tan, bay hơi hoặc dễ phân hủy <span class="sol-x">–</span> không tồn tại hoặc bị nước phân hủy '
                '<span class="sol-q">?</span> chưa có số liệu chắc chắn</div>', unsafe_allow_html=True)


# ---------------- Các khối giao diện ----------------
def topbar():
    nav = st.session_state.get("nav", HOME)
    hm = icon_svg("home", "currentColor", 22, 1.8)
    if nav == HOME:
        bc = f'{hm}<i>›</i><span>{html.escape(APP_NAME)}</span><i>/</i><b>{html.escape(tx("Tổng quan", "Overview"))}</b>'
    else:
        grp = tx("Khám phá hóa học", "Explore chemistry") if (nav in LABELS or nav == ASSIST) else tx("Học tập", "Learning")
        bc = f'{hm}<i>›</i><span>{html.escape(grp)}</span><i>›</i><b>{html.escape(tx(nav))}</b>'
    guest = "" if cr.is_student(cur_auth()) or cr.is_teacher(cur_auth()) else " guest"
    with st.container(key="topbar"):
        c1, c2, c3 = st.columns([1.0, 1.15, 0.7], gap="small", vertical_alignment="center")
        c1.markdown(f'<div class="tb-bc">{bc}</div>', unsafe_allow_html=True)
        c2.text_input("Tìm kiếm", key="gsearch", on_change=on_search, label_visibility="collapsed",
                      placeholder=tx("Tìm kiếm kiến thức, công thức, phản ứng...", "Search knowledge, formulas, reactions..."))
        c3.markdown(f'<div class="tb-right">{icon_svg("sun", "#2c4a5a", 22)}<span class="bellw">{icon_svg("bell", "#2c4a5a", 22)}<i class="dot"></i></span>'
                    f'<div class="av{guest}">{html.escape(_initials())}</div>{icon_svg("chevdown", "#2c4a5a", 18, 2)}</div>', unsafe_allow_html=True)


def hero():
    L, app = i18n.lang(), html.escape(APP_NAME)
    h_vi = f'Khám phá thế giới Hóa học<br>cùng <em>{app}</em>'
    h_en = f'Explore the world of Chemistry<br>with <em>{app}</em>'
    h1 = h_vi if L == "vi" else h_en if L == "en" else h_vi + f'<div style="font-size:1.05rem;font-weight:600;opacity:.85;margin-top:.5rem">Explore the world of Chemistry with {app}</div>'
    st.markdown(
        f'<div class="hero3"><div class="hl"><span class="pill">{html.escape(tx("Chào bạn !", "Hello!"))} 👋</span>'
        f'<h1>{h1}</h1>'
        f'<div class="sub"><span>{tx("Nhanh chóng")}</span><i>•</i><span>{tx("Chính xác")}</span><i>•</i><span>{tx("Thông minh")}</span></div>'
        f'<div class="chips"><span>⚡ {tx("Nhanh chóng")}</span><span>🎯 {tx("Chính xác")}</span><span>💡 {tx("Tiện lợi")}</span><span>💜 {tx("Học mọi lúc")}</span></div></div>'
        f'<div class="hr"><img class="art" src="{_uri(HERO_ART)}"><div class="slogan">{tx("Mỗi phản ứng")}<br>{tx("là một khám phá!")}<u></u></div></div></div>',
        unsafe_allow_html=True,
    )


# ================= Giao diện mới: trang tối cho các tab công cụ, trang sáng cho Trang chủ =================
TOOL_ART = """<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 400 170'><defs>
<linearGradient id='lq' x1='0' y1='0' x2='0' y2='1'><stop offset='0' stop-color='#33d6ff'/><stop offset='1' stop-color='#10a2ae'/></linearGradient>
<linearGradient id='gl' x1='0' y1='0' x2='1' y2='1'><stop offset='0' stop-color='#fff' stop-opacity='.55'/><stop offset='1' stop-color='#06e3e5' stop-opacity='.12'/></linearGradient>
<radialGradient id='gw' cx='.5' cy='.5' r='.5'><stop offset='0' stop-color='#05aeb6' stop-opacity='.6'/><stop offset='1' stop-color='#05aeb6' stop-opacity='0'/></radialGradient></defs>
<ellipse cx='200' cy='150' rx='190' ry='18' fill='url(#gw)'/>
<g stroke='#05d5ce' stroke-opacity='.5' fill='none' stroke-width='1.6'><path d='M30 70l16-9 16 9v18l-16 9-16-9z'/><path d='M62 30l12-7 12 7v14l-12 7-12-7z'/><path d='M120 60l14-8 14 8v16l-14 8-14-8z'/></g>
<path d='M178 14h34v36l36 66c6 12-2 24-15 24h-76c-13 0-21-12-15-24l36-66z' fill='url(#gl)' stroke='#bddcec' stroke-width='3'/>
<path d='M158 108h84l17 28c4 8-1 14-10 14h-98c-9 0-14-6-10-14z' fill='url(#lq)'/>
<circle cx='190' cy='122' r='4.5' fill='#fff' fill-opacity='.75'/><circle cx='214' cy='132' r='3' fill='#fff' fill-opacity='.75'/><circle cx='200' cy='96' r='2.6' fill='#7fe3ff'/>
<g fill='none' stroke='#bddcec' stroke-width='3'><rect x='292' y='78' width='17' height='70' rx='8'/><rect x='318' y='78' width='17' height='70' rx='8'/><rect x='344' y='78' width='17' height='70' rx='8'/></g>
<rect x='296' y='108' width='9' height='36' rx='4.5' fill='#33d6ff'/><rect x='322' y='116' width='9' height='28' rx='4.5' fill='#05accc'/><rect x='348' y='98' width='9' height='46' rx='4.5' fill='#33d6ff'/></svg>"""

CLOUD_ICON = """<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 48' fill='none' stroke='#5fe0ff' stroke-width='3' stroke-linecap='round' stroke-linejoin='round'><path d='M18 38a12 12 0 0 1-1-24 16 16 0 0 1 31 4 10 10 0 0 1-2 20'/><path d='M32 44V24M24 31l8-8 8 8'/></svg>"""

DNA_ART = None


def _dna_svg():
    import math
    w, h = 230, 300
    a, b, rungs = [], [], []
    for i in range(0, 61):
        y = 10 + i * 4.7
        x1 = 115 + 62 * math.sin(i / 7.0)
        x2 = 115 - 62 * math.sin(i / 7.0)
        a.append(f"{x1:.1f},{y:.1f}")
        b.append(f"{x2:.1f},{y:.1f}")
        if i % 3 == 0:
            rungs.append(f"<line x1='{x1:.1f}' y1='{y:.1f}' x2='{x2:.1f}' y2='{y:.1f}' stroke='#06dccc' stroke-opacity='.45' stroke-width='2'/>")
    return (f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 {w} {h}'><defs><linearGradient id='dg' x1='0' y1='0' x2='1' y2='1'>"
            "<stop offset='0' stop-color='#37d9ff'/><stop offset='1' stop-color='#05accc'/></linearGradient></defs>"
            + "".join(rungs)
            + f"<polyline points='{' '.join(a)}' fill='none' stroke='url(#dg)' stroke-width='5' stroke-linecap='round' stroke-linejoin='round'/>"
            + f"<polyline points='{' '.join(b)}' fill='none' stroke='url(#dg)' stroke-width='5' stroke-linecap='round' stroke-linejoin='round' opacity='.75'/></svg>")


def _one(vi, en):
    """Nhãn nút/tiêu đề: Việt -> tiếng Việt; Việt – Anh -> "Việt · English"; English -> tiếng Anh."""
    return tx(vi, en)


def _bi_html(vi, en):
    """HTML cho tiêu đề lớn: chọn Việt – Anh thì tiếng Việt ở trên, tiếng Anh chữ nhỏ ngay bên dưới."""
    L = i18n.lang()
    if L == "en":
        return html.escape(en)
    if L == "bi":
        return f'{html.escape(vi)}<small class="en2">{html.escape(en)}</small>'
    return html.escape(vi)


DARK_TABS = None   # điền sau khi biết các hằng số tab


def _tools_meta():
    return {
        STRUCT: ("structure", ("Phân tích cấu trúc phân tử", "Molecular structure analysis"),
                 ("Nhận dạng, phân tích và kiểm chứng cấu trúc hóa học từ hình ảnh hoặc công thức gõ vào.", "Recognise, analyse and verify chemical structures from images or typed formulas."),
                 [("Nhập dữ liệu", "Input"), ("Nhận dạng", "Recognise"), ("Kiểm chứng", "Verify"), ("Kết quả", "Result")], ("res",)),
        REACT: ("flask", ("Nhận dạng phương trình phản ứng", "Reaction equation recognition"),
                ("Đọc phương trình từ ảnh hoặc chữ, phân loại phản ứng và kiểm tra cân bằng.", "Read equations from images or text, classify the reaction and check the balance."),
                [("Nhập phương trình", "Input"), ("Nhận dạng", "Recognise"), ("Phân loại", "Classify"), ("Kết quả", "Result")], ("rx",)),
        ISO: ("isomer", ("Đếm và liệt kê đồng phân", "Count and list isomers"),
              ("Đếm và liệt kê đồng phân cấu tạo.", "Count and list structural isomers."),
              [("Nhập đề", "Input"), ("Phân tích", "Analyse"), ("Liệt kê", "List"), ("Kết quả", "Result")], ("iso", "cmp")),
        EQUIP: ("equipment", ("Dụng cụ thí nghiệm hóa học", "Chemistry lab equipment"),
                ("Nhận biết, gọi tên dụng cụ và xem hướng dẫn sử dụng an toàn.", "Identify and name lab equipment and see safe-use guidance."),
                [("Nhập dụng cụ", "Input"), ("Nhận dạng", "Recognise"), ("Hướng dẫn", "Guide"), ("Kết quả", "Result")], ("eq",)),
        MIND: ("mind", ("Sơ đồ tư duy hóa học", "Chemistry mind maps"),
               ("Tạo sơ đồ tư duy từ chủ đề hoặc từ hình vẽ tay, tải về để chỉnh sửa.", "Build a mind map from a topic or a hand-drawn photo, then download it to edit."),
               [("Chọn chủ đề", "Topic"), ("Phân nhánh", "Branches"), ("Vẽ sơ đồ", "Draw"), ("Kết quả", "Result")], ("mm",)),
        PRACTICE_TAB: ("practice", ("Luyện tập hóa học", "Chemistry practice"),
                       ("Làm bài tập giáo viên giao, nhận gợi ý từng bước.", "Do the exercises your teacher assigns, with step-by-step hints."), None, ()),
        TEST_TAB: ("test", ("Kiểm tra", "Tests"), ("", ""), None, ()),
        HISTORY_TAB: ("search", ("Lịch sử tra cứu", "Lookup history"), ("", ""), None, ()),
    }


def tool_header(nav):
    ic, title, desc, _steps, _keys = _tools_meta()[nav]
    t = tx(*title) if i18n.lang() == "bi" else _one(*title)
    if nav == TEST_TAB:
        d = tx("Xem điểm và bài làm kiểm tra của học sinh.", "See students' test scores and answers.") if cr.is_teacher(cur_auth()) else tx("Làm bài kiểm tra giáo viên giao và xem kết quả.", "Take the tests your teacher assigns and see your results.")
    elif nav == HISTORY_TAB:
        d = tx("Theo dõi học sinh, giao bài và xem kết quả cả lớp.", "Follow students, assign work and see class results.") if cr.is_teacher(cur_auth()) else tx("Xem lại những gì bạn đã tra cứu ở từng tab.", "Review what you looked up in each tab.")
    else:
        d = tx(*desc, sep=" | ")
    words = html.escape(t).rsplit(" ", 1)
    ttl = (words[0] + " <em>" + words[1] + "</em>") if len(words) == 2 else f"<em>{words[0]}</em>"
    els = "".join(f'<div class="el"><sup>{n}</sup>{s}<small>{m}</small></div>' for n, s, m in (("6", "C", "12.01"), ("1", "H", "1.008"), ("8", "O", "16.00")))
    st.markdown(f'<div class="thead"><div class="tic">{icon_svg(ic, "#7fe3ff", 34, 1.7)}</div><div class="ttx"><h1>{ttl}</h1><p>{html.escape(d)}</p></div>'
                f'<div class="tart"><img src="{_uri(TOOL_ART)}"><div class="els">{els}</div></div></div>', unsafe_allow_html=True)


def stepper(nav, done):
    steps = _tools_meta()[nav][3]
    cur = len(steps) if done else 1
    parts = []
    for i, (vi, en) in enumerate(steps, 1):
        cls = "on" if i == cur else ("ok" if i < cur else "")
        parts.append(f'<div class="stp {cls}"><i>{i:02d}</i><span>{_bi_html(vi, en)}</span></div>')
    st.markdown('<div class="stepper">' + "<u>→</u>".join(parts) + "</div>", unsafe_allow_html=True)


def tool_panels(lsub, rtitle=("Kết quả phân tích", "Analysis results"), ltitle=("Nhập dữ liệu", "Input")):
    """Hai khung kính: trái nhập dữ liệu, phải kết quả. lsub = (vi, en). Trả về (khung_trái, khung_phải)."""
    c1, c2 = st.columns([1, 1.16], gap="large")
    with c1:
        pl = st.container(key="pl")
    with c2:
        pr = st.container(key="pr")
    with pl:
        st.markdown(f'<div class="ph"><b>01. {html.escape(_one(*ltitle))}</b><span>{html.escape(tx(*lsub, sep=" | "))}</span></div>', unsafe_allow_html=True)
    with pr:
        st.markdown(f'<div class="ph r">{icon_svg("flask", "#7fe3ff", 28, 1.7)}<b>{html.escape(_one(*rtitle))}</b></div>', unsafe_allow_html=True)
    return pl, pr


def empty_state(ic, title, desc, tiles=()):
    """Khung trống bên phải khi chưa có kết quả. title, desc = (vi, en); tiles = [(vi, en)]."""
    t = "".join(f'<div class="etile"><small>{html.escape(_one(*x))}</small><b>—</b></div>' for x in tiles)
    st.markdown(f'<div class="empty"><div class="eglow">{icon_svg(ic, "#7fe3ff", 56, 1.5)}</div><h4>{html.escape(tx(*title, sep=" | "))}</h4>'
                f'<p>{html.escape(tx(*desc, sep=" | "))}</p>' + (f'<div class="etiles">{t}</div>' if t else "") + "</div>", unsafe_allow_html=True)


def mol_dark_png(mol, size=(440, 320)):
    """Hình cấu tạo nét sáng trên nền trong suốt (hợp nền tối); lỗi thì dùng hình mặc định của RDKit."""
    try:
        from rdkit.Chem.Draw import rdMolDraw2D
        d = rdMolDraw2D.MolDraw2DCairo(size[0], size[1])
        rdMolDraw2D.SetDarkMode(d)
        d.drawOptions().clearBackground = False
        d.DrawMolecule(mol)
        d.FinishDrawing()
        return d.GetDrawingText()
    except Exception:
        return Draw.MolToImage(mol, size=size)


def render_props(r):
    """Phần tính chất chi tiết của một chất (không lặp lại hình và số liệu đã hiện ở thẻ kết quả)."""
    if r.get("tinh_tan"):
        _tt = r["tinh_tan"]
        st.markdown("**Tính tan:** " + (" ".join(str(x) for x in _tt) if isinstance(_tt, list) else str(_tt)))
    bullets("Trạng thái, nhiệt độ", r.get("trang_thai_nhiet_do"))
    bullets("Tính chất vật lí", r.get("tinh_chat_vat_ly"))
    bullets("Tính chất hóa học", r.get("tinh_chat_hoa_hoc"))
    bullets("Điều chế và ứng dụng", r.get("dieu_che_ung_dung"))
    bullets("Đồng phân", r.get("dong_phan"))
    if r.get("luu_y"):
        st.info("Lưu ý: " + " • ".join([r["luu_y"]] if isinstance(r["luu_y"], str) else r["luu_y"]))


@st.cache_data(show_spinner=False, max_entries=64)
def mol_3d_block(smiles):
    """Tọa độ 3D (có H) dạng MolBlock cho SMILES; None nếu quá lớn hoặc không dựng được."""
    from rdkit.Chem import AllChem
    m = Chem.MolFromSmiles(smiles or "")
    if m is None or m.GetNumHeavyAtoms() > 150:
        return None
    mh = Chem.AddHs(m)
    ok = AllChem.EmbedMolecule(mh, randomSeed=42)
    if ok != 0:
        ok = AllChem.EmbedMolecule(mh, randomSeed=42, useRandomCoords=True, maxAttempts=200)
    if ok != 0:
        return None
    try:
        AllChem.MMFFOptimizeMolecule(mh, maxIters=500)
    except Exception:
        try:
            AllChem.UFFOptimizeMolecule(mh, maxIters=500)
        except Exception:
            pass
    return Chem.MolToMolBlock(mh)


_3D_PAGE = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no"><style>
html,body{margin:0;height:100%;background:transparent;font-family:system-ui,sans-serif}
#w{position:relative;width:100%;height:__H__px;border:1.5px solid rgba(5,194,192,.55);border-radius:16px;overflow:hidden;background:#061f2b}
#v{position:absolute;inset:0;touch-action:none;-webkit-user-select:none;user-select:none}#v canvas{touch-action:none}
#v.pg,#v.pg canvas{touch-action:pan-y}
#w:fullscreen{height:100vh!important;border-radius:0;border:0}#w:-webkit-full-screen{height:100vh!important;border-radius:0;border:0}
#lk{display:none}@media(pointer:coarse){#lk{display:inline-block}#bar button{padding:9px 13px;font-size:14px}}
#bar{position:absolute;left:8px;top:8px;z-index:5;display:flex;flex-wrap:wrap;gap:6px}
#bar button{cursor:pointer;border:1px solid rgba(5,209,208,.7);background:rgba(6,40,56,.88);color:#e1eff6;border-radius:10px;padding:6px 11px;font-size:13px;font-weight:600}
#bar button.on{background:linear-gradient(90deg,#05b9bd,#2b9fe0);color:#fff;border-color:#3cd0ff}
#msg{position:absolute;inset:0;display:none;align-items:center;justify-content:center;color:#d5e9f3;text-align:center;padding:20px;font-size:14px}
#hint{position:absolute;right:10px;bottom:8px;color:#8fd2e0;font-size:12px;z-index:5;pointer-events:none}
</style></head><body><div id="w"><div id="v"></div>
<div id="bar"><button data-s="bs" class="on">__BS__</button><button data-s="st">__ST__</button><button data-s="sp">__SP__</button>
<button id="spin">__SPIN__</button><button id="hy" class="on">__HY__</button><button id="lb">__LB__</button><button id="lk">__SCR__</button><button id="fs" data-x="__FSX__">__FS__</button></div>
<div id="hint" data-d="__HINT__" data-t="__HINTT__">__HINT__</div><div id="msg">__ERR__</div></div>
<script src="https://cdnjs.cloudflare.com/ajax/libs/3Dmol/2.4.2/3Dmol-min.js"></script>
<script>
(function(){
  var msg=document.getElementById('msg');
  if(typeof $3Dmol==='undefined'){msg.style.display='flex';return;}
  var v=$3Dmol.createViewer('v',{backgroundColor:'#061f2b'});
  v.addModel(__MB__,'sdf');
  var style='bs',showH=true,labels=false,spin=false;
  function apply(){
    v.removeAllLabels();
    var sel=showH?{}:{not:{elem:'H'}};
    v.setStyle({},{});
    if(style==='bs')v.setStyle(sel,{stick:{radius:.14,colorscheme:'Jmol'},sphere:{scale:.26,colorscheme:'Jmol'}});
    else if(style==='st')v.setStyle(sel,{stick:{radius:.2,colorscheme:'Jmol'}});
    else v.setStyle(sel,{sphere:{scale:.85,colorscheme:'Jmol'}});
    if(labels){v.addPropertyLabels('elem',sel,{fontSize:13,fontColor:'white',backgroundOpacity:.0,showBackground:false,alignment:'center'});}
    v.render();
  }
  document.querySelectorAll('#bar button[data-s]').forEach(function(b){b.onclick=function(){
    style=b.dataset.s;document.querySelectorAll('#bar button[data-s]').forEach(function(x){x.classList.toggle('on',x===b)});apply();};});
  document.getElementById('spin').onclick=function(){spin=!spin;this.classList.toggle('on',spin);v.spin(spin?'y':false,1);};
  document.getElementById('hy').onclick=function(){showH=!showH;this.classList.toggle('on',showH);apply();};
  document.getElementById('lb').onclick=function(){labels=!labels;this.classList.toggle('on',labels);apply();};
  var vv=document.getElementById('v'),lk=document.getElementById('lk');
  lk.onclick=function(){var on=!lk.classList.contains('on');lk.classList.toggle('on',on);vv.classList.toggle('pg',on);};
  var W=document.getElementById('w'),fs=document.getElementById('fs');
  var reqFS=W.requestFullscreen||W.webkitRequestFullscreen,exitFS=document.exitFullscreen||document.webkitExitFullscreen;
  function inFS(){return document.fullscreenElement||document.webkitFullscreenElement;}
  if(!reqFS){fs.style.display='none';}
  fs.onclick=function(){if(inFS()){exitFS.call(document);}else{try{var r=reqFS.call(W);if(r&&r.catch)r.catch(function(){fs.style.display='none';});}catch(e){fs.style.display='none';}}};
  function onFS(){var on=!!inFS();fs.textContent=on?fs.dataset.x:fs.dataset.e;fs.classList.toggle('on',on);setTimeout(function(){v.resize();v.zoomTo();v.zoom(1.25);v.render();},120);}
  document.addEventListener('fullscreenchange',onFS);document.addEventListener('webkitfullscreenchange',onFS);
  fs.dataset.e=fs.textContent;
  var hint=document.getElementById('hint');
  if(window.matchMedia&&matchMedia('(pointer:coarse)').matches){hint.textContent=hint.dataset.t;}
  apply();v.zoomTo();v.zoom(1.25);v.render();
})();
</script></body></html>"""


@st.dialog("🧬 Mô hình 3D", width="large")
def _dlg_3d(smiles):
    render_3d(smiles, height=640, big=False)


def render_3d(smiles, height=430, big=True):
    """Khung xem mô hình 3D: kéo chuột để xoay, cuộn để phóng to/thu nhỏ (3Dmol.js)."""
    mb = mol_3d_block(smiles)
    if not mb:
        st.caption(tx("Chưa dựng được mô hình 3D cho chất này.", "Could not build a 3D model for this compound."))
        return
    page = (_3D_PAGE.replace("__H__", str(height - 6)).replace("__MB__", json.dumps(mb))
            .replace("__BS__", html.escape(tx("Cầu và que", "Ball & stick"))).replace("__ST__", html.escape(tx("Que", "Stick")))
            .replace("__SP__", html.escape(tx("Cầu", "Spacefill"))).replace("__SPIN__", html.escape(tx("Tự xoay", "Auto spin")))
            .replace("__HY__", html.escape(tx("Hiện H", "Show H"))).replace("__LB__", html.escape(tx("Nhãn", "Labels")))
            .replace("__HINTT__", html.escape(tx("Vuốt để xoay · 2 ngón để phóng to", "Swipe to rotate · pinch to zoom")))
            .replace("__SCR__", html.escape(tx("Cuộn trang", "Scroll page")))
            .replace("__FSX__", html.escape(tx("✕ Thoát toàn màn hình", "✕ Exit fullscreen"))).replace("__FS__", html.escape(tx("⛶ Toàn màn hình", "⛶ Fullscreen")))
            .replace("__HINT__", html.escape(tx("Kéo chuột để xoay · cuộn để phóng to", "Drag to rotate · scroll to zoom")))
            .replace("__ERR__", html.escape(tx("Không tải được thư viện 3D (cần kết nối Internet).", "Could not load the 3D library (Internet needed)."))))
    components.html(page, height=height)
    if big and st.button(tx("🔍 Mở cửa sổ lớn để xem", "🔍 Open in a large window"), key="3d_big_" + hashlib.md5(smiles.encode()).hexdigest()[:8]):
        _dlg_3d(smiles)


def _use_bank_structure(smi):
    try:
        st.session_state.res = (analyze_smiles(smi), False)
        st.session_state.pop("_photo_thumb", None)
    except Exception:
        st.session_state["_bank_hint_err"] = True


def loi_catalog_ui():
    """Danh mục 60 dạng lỗi vẽ CTCT và cách app phát hiện từng dạng."""
    with st.expander(tx("📋 Danh mục 60 dạng lỗi vẽ công thức cấu tạo", "📋 The 60 kinds of structure-drawing errors")):
        st.caption(tx("Cột cuối cho biết app phát hiện dạng lỗi đó bằng cách nào. Dạng \"so với đáp án\" chỉ nhận ra được khi làm bài có đề (chế độ luyện tập/lớp học), vì hình vẽ vẫn có thể là một chất hợp lệ khác.",
                      "The last part shows how each error is detected. \"Compared with the answer\" needs an exercise with a target structure."))
        cur = None
        for code, (ng, mo, cach) in lc.CATALOG.items():
            if ng != cur:
                cur = ng
                st.markdown(f"**{ng}. {lc.nhom_cua(code)}**")
            st.markdown(f"- Lỗi {code}: {mo} · _{lc.CACH_TEXT[cach]}_")


def bank_hint_ui(r):
    """Cảnh báo/gợi ý từ ngân hàng chất khi cấu trúc đọc từ hình lệch với chất AI gọi tên hoặc khá giống một chất trong ngân hàng."""
    return   # đã tắt theo yêu cầu: không hiện cảnh báo "giống chất trong ngân hàng nhưng cấu trúc đọc ra khác"
    gy = r.get("goi_y_bank")
    if not gy:
        return
    gm = Chem.MolFromSmiles(gy.get("smiles", ""))
    nm = gy["name"]
    if gy.get("why") == "ten":
        st.warning(tx(f"⚠️ AI nhận ra đây là **{nm}** (chất trong ngân hàng chất) nhưng cấu trúc đọc từ hình KHÁC cấu trúc chuẩn của {nm}. "
                      "Nhiều khả năng hình bị đọc sai (thiếu/thừa nguyên tử, sai vị trí N, thiếu nối đôi). Đối chiếu với cấu trúc chuẩn bên dưới.",
                      f"⚠️ The AI recognised this as **{nm}** (in the substance bank) but the structure read from the image DIFFERS from the standard {nm}. "
                      "The image was probably misread (missing/extra atoms, wrong N position, missing double bond). Compare with the standard structure below."))
    elif gy.get("why") == "anh":
        st.warning(tx(f"⚠️ Hình bạn gửi giống **{nm}** trong ngân hàng chất, nhưng cấu trúc app đọc ra lại KHÁC cấu trúc chuẩn của {nm}. "
                      "Nhiều khả năng hình bị đọc sai. Đối chiếu với cấu trúc chuẩn bên dưới; nếu đúng là chất này, bấm dùng cấu trúc chuẩn.",
                      f"⚠️ Your drawing looks like **{nm}** in the substance bank, but the structure read by the app DIFFERS from the standard {nm}. "
                      "The image was probably misread. Compare with the standard structure below; if it is this substance, use the standard structure."))
    else:
        st.info(tx(f"Cấu trúc khá giống **{nm}** trong ngân hàng chất (độ giống {gy.get('sim', 0):.0%}). Đối chiếu bên dưới nếu bạn định vẽ chất này.",
                   f"This looks similar to **{nm}** in the substance bank ({gy.get('sim', 0):.0%} similar). Compare below if you meant that substance."))
    if gm is not None:
        g1, g2 = st.columns([1, 2])
        with g1:
            st.image(Draw.MolToImage(gm, size=(260, 200)))
        with g2:
            st.code(gy["smiles"], language=None)
            st.button(tx(f"Dùng cấu trúc chuẩn của {nm}", f"Use the standard {nm}"), key="bank_use_" + hashlib.md5(gy["smiles"].encode()).hexdigest()[:8],
                      on_click=_use_bank_structure, args=(gy["smiles"],))
    if st.session_state.pop("_bank_hint_err", False):
        st.error(tx("AI đang bận, hãy thử lại sau.", "The AI is busy, please try again."))


def structure_result(r, from_img):
    """Thẻ kết quả + khung kiểm chứng của tab Công thức cấu tạo (số liệu tính bằng RDKit)."""
    smiles = (r.get("smiles") or "").strip()
    mol, num = chem_numbers(smiles) if smiles else (None, None)
    if mol is None:
        st.warning(tx("Chưa nhận dạng được công thức trong ảnh.", "Could not recognise a formula in the image."))
        return
    name = r.get("ten_danh_phap") or r.get("ten_thuong_goi") or tx("Chưa rõ tên", "Name unknown")
    common = r.get("ten_thuong_goi") if r.get("ten_thuong_goi") and r.get("ten_thuong_goi") != name else ""
    groups = " · ".join(r.get("nhom_chuc") or []) or "—"
    kind = r.get("loai_hop_chat") or ""
    std = iso_info(Chem.MolToSmiles(mol, isomericSmiles=False))[1]   # tên do thuật toán đặt, chắc hơn tên AI
    if std:
        sounds = [(f"Đọc kiểu Việt: {std}", vi_say(std), "vi-VN"), (f"IUPAC: {english_name(std)}", english_name(std), "en-US")]
        cm = EN_COMMON.get(COMMON_NAME.get(std))
        if cm:
            sounds.append((f"Tên thường: {cm}", cm, "en-US"))
    else:
        sounds = [(f"Tên: {name}", name, "vi-VN")]
        if common:
            sounds.append((f"Tên thường: {common}", common, "vi-VN"))
    speak_buttons(sounds)
    for _k in (r.get("canh_bao_vong") or []):
        if _k == "pyridin":
            st.warning(tx("⚠️ Vòng 6 cạnh có N này chỉ có **2 nối đôi** trong vòng. Vòng pyridin vẽ đủ phải có **3 nối đôi**, nên có thể AI đọc thiếu một nối đôi (công thức sẽ dư 2 H). Nếu em đã vẽ đủ 3 nối đôi, hãy chụp lại rõ hơn hoặc nhập SMILES.",
                          "⚠️ This 6-membered ring with N has only **2 double bonds**. A fully drawn pyridine ring has **3**, so the AI may have missed one (the formula will show 2 extra H). If you drew all 3, retake the photo more clearly or enter the SMILES."))
        else:
            st.warning(tx("⚠️ Vòng 6 cạnh này chỉ có **2 nối đôi** trong vòng. Vòng benzen vẽ đủ phải có **3 nối đôi**, nên có thể AI đọc thiếu một nối đôi. Nếu em cố ý vẽ xiclohexađien thì bỏ qua cảnh báo này.",
                          "⚠️ This 6-membered ring has only **2 double bonds**. A fully drawn benzene ring has **3**, so the AI may have missed one. Ignore this if you meant cyclohexadiene."))
    bank_hint_ui(r)
    a, b = st.columns([1, 1.5], gap="medium")
    with a:
        st.markdown('<div class="molbox">', unsafe_allow_html=True)
        st.image(mol_dark_png(mol))
        st.markdown("</div>", unsafe_allow_html=True)
    with b:
        rows = [("structure", tx("Công thức phân tử", "Molecular formula"), num["formula"]),
                ("scale", tx("Khối lượng mol", "Molar mass"), f'{num["mass"]:.2f} g/mol'),
                ("isomer", tx("Nhóm chức", "Functional groups"), html.escape(groups))]
        body = "".join(f'<div class="irow"><span>{icon_svg(ic, "currentColor", 20, 1.7)}</span><em>{html.escape(k)}</em><b>{v}</b></div>' for ic, k, v in rows)
        st.markdown(f'<div class="rescard"><div class="rt"><h3>{html.escape(name)}</h3>' + (f'<span class="kind">{html.escape(kind)}</span>' if kind else "")
                    + "</div>" + (f'<div class="chip">{html.escape(common)}</div>' if common else "") + body + "</div>", unsafe_allow_html=True)
    st.markdown(f'<div class="ph r"><b>🧬 {html.escape(tx("Mô hình 3D: dùng chuột xoay trong không gian", "3D model: rotate it with the mouse"))}</b></div>', unsafe_allow_html=True)
    render_3d(smiles)
    if from_img and isinstance(r.get("do_tin_cay"), (int, float)):
        st.markdown(f'<div class="conf">{html.escape(tx("Độ tin cậy nhận dạng ảnh", "Image recognition confidence"))}: <b>{round(max(0.0, min(1.0, float(r["do_tin_cay"]))) * 100)}%</b></div>', unsafe_allow_html=True)
    with st.expander(tx("Xem đầy đủ tính chất", "Show all properties")):
        render_props(r)
    st.caption("build: bank-v3 · " + ("⚠️ ngân hàng chất lỗi: " + st.session_state["_bank_err"] if st.session_state.get("_bank_err") else "ngân hàng chất OK"))



DARK_CSS = """
.stApp{background:radial-gradient(60rem 28rem at 78% -8%,rgba(4,156,174,.40),transparent 62%),radial-gradient(48rem 26rem at 6% 108%,rgba(5,210,187,.22),transparent 60%),linear-gradient(160deg,#04161e 0%,#07212d 52%,#051b25 100%)}
.block-container [data-testid="stMarkdownContainer"]>:is(p,ul,ol,blockquote){color:#d5e9f3}
.block-container [data-testid="stMarkdownContainer"]>:is(ul,ol) li{color:#d5e9f3}
.block-container [data-testid="stMarkdownContainer"]>:is(h1,h2,h3,h4,h5,h6){color:#fff}
.block-container [data-testid="stMarkdownContainer"]>p strong,.block-container [data-testid="stMarkdownContainer"]>ul strong{color:#fff}
.block-container [data-testid="stWidgetLabel"] *{color:#c0deed}
.block-container [data-testid="stCaptionContainer"] *{color:#47dcde}
.block-container :is([data-testid="stCheckbox"],[data-testid="stToggle"]) label *{color:#d5e9f3}
.block-container [data-testid="stExpander"] details{background:rgba(255,255,255,.04);border:1px solid rgba(5,209,208,.32);border-radius:1rem}
.block-container [data-testid="stExpander"] summary *{color:#e1eff6}
.block-container [data-testid="stExpander"] details>summary,.block-container [data-testid="stExpander"] details[open]>summary,.block-container [data-testid="stExpander"] details>summary:hover,.block-container [data-testid="stExpander"] details>summary:focus{background:rgba(8,44,62,.92)!important;color:#e8f6fb!important}
.block-container [data-testid="stExpander"] details>summary *{color:#e8f6fb!important}
.block-container [data-testid="stTabs"] button p{color:#a1cde4}
.block-container [data-testid="stTabs"] button[aria-selected="true"] p{color:#fff}
.block-container [data-testid="stMetricValue"],.block-container [data-testid="stMetricLabel"] *{color:#fff}
.block-container [data-testid="stMetricDelta"]{background:rgba(255,255,255,.08)!important;color:#b9d3df!important;border-radius:.6rem;padding:.1rem .5rem}
.block-container [data-testid="stMetricDelta"] *{color:#b9d3df!important;fill:#b9d3df!important}
.block-container [data-testid="stProgress"] [role="progressbar"]{background:rgba(255,255,255,.14)!important;border-radius:99px}
.block-container [data-testid="stProgress"] [role="progressbar"]>div{background:linear-gradient(90deg,#05d1d0,#2bb7e8)!important;border-radius:99px}
.block-container [data-testid="stProgress"] p,.block-container [data-testid="stProgress"] span{color:#d5e9f3!important}
.block-container [data-testid="stAlert"]{background:rgba(5,195,199,.14);border:1px solid rgba(5,209,208,.35);border-radius:1rem}
.block-container [data-testid="stAlert"] *{color:#e1eff6}
.block-container [data-testid="stDataFrame"]{filter:invert(.92) hue-rotate(180deg);border-radius:.8rem}
.block-container [data-testid="stVerticalBlockBorderWrapper"]{border-color:rgba(5,209,208,.35)!important}
.block-container :is([data-baseweb="input"],[data-baseweb="textarea"],[data-baseweb="select"]>div){background:rgba(255,255,255,.07)!important;border:1px solid rgba(5,209,208,.42)!important;border-radius:.9rem}
.block-container :is(input,textarea){color:#fff!important;-webkit-text-fill-color:#fff}
.block-container :is([data-baseweb="input"],[data-baseweb="base-input"],[data-baseweb="textarea"],[data-testid="stTextInputRootElement"],[data-testid="stNumberInputContainer"]){background:#0a2c3c!important;background-color:#0a2c3c!important}
.block-container :is([data-baseweb="base-input"],[data-baseweb="textarea"]) :is(input,textarea),.block-container :is(input,textarea):-webkit-autofill{background:transparent!important;color:#fff!important;-webkit-text-fill-color:#fff!important;caret-color:#fff}
.block-container :is(input,textarea):disabled{-webkit-text-fill-color:#9ccfe0!important;opacity:1}
.block-container ::placeholder{color:#66c7ca!important;opacity:1;-webkit-text-fill-color:#66c7ca}
.block-container [data-baseweb="select"] *{color:#fff}
.block-container .tb-bc,.block-container .tb-bc *{color:#a1cde4}
.block-container .tb-bc b{color:#7fe3ff}
.block-container .tb-right svg{stroke:#c0deed}

/* khung hai bên */
.block-container .st-key-panel:not(:has(.st-key-pl)){background:linear-gradient(180deg,rgba(13,48,66,.74),rgba(7,33,45,.78));border:1px solid rgba(5,202,202,.38);box-shadow:0 1.2rem 3rem rgba(0,0,0,.35)}
.block-container .st-key-panel:has(.st-key-pl){background:transparent;border:0;box-shadow:none;padding:0}
.block-container :is(.st-key-pl,.st-key-pr){background:linear-gradient(180deg,rgba(13,49,67,.80),rgba(6,30,42,.84));border:1.5px solid rgba(5,194,192,.55);border-radius:1.5rem;padding:1.3rem 1.5rem 1.5rem;box-shadow:0 0 1.8rem rgba(5,173,176,.24),0 0 0 1px rgba(255,255,255,.04) inset;min-height:32rem}
.block-container :is(.st-key-pl,.st-key-pr) [data-testid="stElementContainer"]{width:100%}

/* tiêu đề trang */
.thead{display:flex;align-items:center;gap:1.1rem;margin:.2rem 0 .9rem;position:relative}
.thead .tic{flex:0 0 auto;width:4.6rem;height:4.6rem;border-radius:1.2rem;display:grid;place-items:center;background:linear-gradient(145deg,rgba(20,155,159,.55),rgba(14,54,74,.8));border:1.5px solid rgba(5,208,204,.65);box-shadow:0 0 1.4rem rgba(5,179,179,.45)}
.thead .ttx{flex:1 1 auto;min-width:0}
.block-container .thead h1{margin:0;padding:0;color:#fff;font-size:2.35rem;font-weight:800;line-height:1.1;letter-spacing:-.01em}
.block-container .thead h1 em{font-style:normal;background:linear-gradient(90deg,#3de0ff,#06bfe0);-webkit-background-clip:text;background-clip:text;color:transparent}
.block-container .thead p{margin:.35rem 0 0;color:#aed4e7;font-size:1rem}
.thead .tart{flex:0 0 auto;position:relative;width:27rem;height:7.2rem}
.thead .tart img{position:absolute;left:0;top:-.4rem;height:8.2rem}
.thead .els{position:absolute;right:0;top:.2rem;display:flex;gap:.7rem}
.thead .el{position:relative;width:3.7rem;height:4.3rem;border-radius:.8rem;border:1.5px solid rgba(5,208,204,.7);background:rgba(10,45,63,.7);box-shadow:0 0 1rem rgba(5,179,179,.35);color:#fff;font-weight:700;font-size:1.7rem;text-align:center;padding-top:.5rem;line-height:1.5rem}
.thead .el sup{position:absolute;left:.35rem;top:.2rem;font-size:.6rem;color:#06e2e5}
.thead .el small{display:block;font-size:.62rem;font-weight:500;color:#06e2e5;margin-top:.3rem}

/* các bước */
.stepper{display:flex;align-items:center;justify-content:space-between;gap:.6rem;background:rgba(10,47,65,.55);border:1.5px solid rgba(5,194,192,.45);border-radius:1.2rem;padding:.7rem 1rem;margin:0 0 1rem;box-shadow:0 0 1.4rem rgba(5,173,176,.18)}
.stepper u{flex:1 1 2rem;text-align:center;text-decoration:none;color:#06e8ca;font-size:1.3rem}
.stp{flex:0 1 auto;display:flex;align-items:center;gap:.7rem;border-radius:99px;padding:.35rem 1.4rem .35rem .4rem;background:rgba(255,255,255,.05);border:1px solid rgba(5,202,202,.4);color:#c0deed;font-weight:600;font-size:1.05rem;white-space:nowrap}
.stp i{font-style:normal;display:grid;place-items:center;width:2.4rem;height:2.4rem;border-radius:50%;background:rgba(25,170,173,.55);color:#fff;font-weight:700;font-size:.95rem}
.stp.on{background:linear-gradient(90deg,rgba(0,190,255,.32),rgba(5,166,187,.28));border-color:#3cd0ff;box-shadow:0 0 1.2rem rgba(6,232,203,.4);color:#fff}
.stp.on i{background:linear-gradient(135deg,#22d3ee,#05c1bd);box-shadow:0 0 .9rem rgba(60,210,255,.7)}
.stp.ok i{background:#16c784}

/* đầu khung */
.ph{display:flex;flex-direction:column;gap:.15rem;margin:0 0 .9rem;padding-left:.9rem;border-left:4px solid #22d3ee;line-height:1.2}
.ph b{color:#fff;font-size:1.55rem;font-weight:800}
.ph span{color:#aed4e7;font-size:.92rem}
.ph.r{flex-direction:row;align-items:center;gap:.8rem;border-left:0;padding-left:0}
.ph.r b{font-size:1.6rem}

/* ô nhập: cách nhập dạng nút phân đoạn */
.block-container .st-key-pl [role="radiogroup"]{gap:0;flex-wrap:nowrap;background:rgba(255,255,255,.05);border:1.5px solid rgba(5,208,204,.5);border-radius:1rem;padding:.2rem;margin-bottom:.4rem}
.block-container .st-key-pl :is(label[data-baseweb="radio"],[data-testid="stRadioOption"]){flex:1 1 0;justify-content:center;background:transparent;border:0;border-radius:.8rem;padding:.5rem .4rem;box-shadow:none}
.block-container .st-key-pl :is(label[data-baseweb="radio"],[data-testid="stRadioOption"]) p{color:#c0deed;font-weight:600;font-size:.92rem}
.block-container .st-key-pl :is(label[data-baseweb="radio"]:has(input:checked),[data-testid="stRadioOption"][data-selected="true"]){background:linear-gradient(135deg,rgba(0,200,255,.28),rgba(5,168,192,.34));box-shadow:0 0 0 1.5px #3cd0ff inset,0 0 1rem rgba(6,232,203,.35)}
.block-container .st-key-pl :is(label[data-baseweb="radio"]:has(input:checked),[data-testid="stRadioOption"][data-selected="true"]) p{color:#fff}
.block-container .st-key-pl [data-testid="stRadio"] label>div:first-child{display:none}
.block-container [data-testid="stFileUploaderDropzone"]{background:rgba(6,36,51,.62);border:2px dashed rgba(6,240,209,.85);border-radius:1.2rem;min-height:13rem}
.block-container [data-testid="stFileUploaderDropzone"]::before{width:5.2rem;height:4rem;border-radius:0;background:url("__CLOUD__") center/contain no-repeat}
.block-container [data-testid="stFileUploaderDropzone"]>span>button{background:rgba(6,232,203,.16);border:1px solid rgba(6,240,209,.7);box-shadow:none}
.block-container [data-testid="stFileUploaderDropzoneInstructions"]::before{color:#35e2e7}
.block-container [data-testid="stFileUploader"] section+div *{color:#c0deed}
.block-container :is(button[kind="primary"],[data-testid="stBaseButton-primary"]){background:linear-gradient(90deg,#06dcc1 0%,#10a2ae 55%,#0ba8d4 100%);border:0;color:#fff;border-radius:.95rem;min-height:3.1rem;font-size:1.05rem;box-shadow:0 0 1.5rem rgba(5,205,191,.45)}
.block-container :is(button[kind="primary"],[data-testid="stBaseButton-primary"]) *{color:#fff}
.block-container :is(button[kind="secondary"],[data-testid="stBaseButton-secondary"],[data-testid="stBaseButton-secondaryFormSubmit"]){background:rgba(255,255,255,.04);border:1.5px solid rgba(5,208,204,.7);color:#e1eff6;border-radius:.95rem;min-height:3rem}
.block-container :is(button[kind="secondary"],[data-testid="stBaseButton-secondary"]) *{color:#e1eff6}
.block-container :is(button[kind="secondary"],[data-testid="stBaseButton-secondary"]):hover{background:rgba(5,208,204,.16);border-color:#3cd0ff}
.block-container :is(button[kind="primary"],[data-testid="stBaseButton-primary"])[disabled]{opacity:.45}
.block-container :is(.st-key-pl,.st-key-pr) [data-testid="stButton"] button,.block-container :is(.st-key-pl,.st-key-pr) [data-testid="stDownloadButton"] button{width:100%}

/* khung trống bên phải */
.empty{text-align:center;padding:.4rem .4rem 0}
.empty .eglow{width:10rem;height:10rem;margin:.6rem auto .2rem;border-radius:50%;display:grid;place-items:center;background:radial-gradient(circle,rgba(5,186,183,.45),rgba(5,186,183,0) 68%)}
.block-container .empty h4{color:#fff;font-size:1.35rem;margin:.2rem 0}
.block-container .empty p{color:#85e6e8;font-size:.95rem;margin:0 auto 1rem;max-width:26rem}
.etiles{display:grid;grid-template-columns:1fr 1fr;gap:.7rem;text-align:left}
.etile{border:1px solid rgba(5,208,204,.4);background:rgba(255,255,255,.04);border-radius:.9rem;padding:.6rem .9rem}
.etile small{display:block;color:#47dcde;font-size:.8rem}.etile b{color:#fff;font-size:1.05rem}
.etile:last-child:nth-child(odd){grid-column:1/-1}

/* thẻ kết quả cấu trúc */
.molbox{background:radial-gradient(circle at 50% 55%,rgba(5,179,177,.28),transparent 70%);border-radius:1.2rem;padding:.4rem}
.rescard{border:1.5px solid rgba(5,194,192,.55);background:rgba(7,38,54,.6);border-radius:1.2rem;padding:1rem 1.2rem;box-shadow:0 0 1.2rem rgba(5,173,176,.22)}
.rescard .rt{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:.4rem .6rem}
.block-container .rescard h3{margin:0;color:#fff;font-size:1.3rem;line-height:1.3;flex:1 1 100%;min-width:0;overflow-wrap:anywhere;word-break:normal}
.kind{font-size:.78rem;color:#c0deed;border:1px solid rgba(5,209,208,.5);border-radius:99px;padding:.15rem .7rem;max-width:100%}
.rescard .chip{display:inline-block;margin:.4rem 0 .5rem;background:rgba(5,195,199,.25);color:#e1eff6;border-radius:.6rem;padding:.1rem .7rem;font-weight:700;font-size:.9rem}
.irow{display:flex;align-items:center;gap:.8rem;padding:.55rem 0;border-top:1px solid rgba(5,209,208,.22)}
.irow span{color:#c0deed;display:grid;place-items:center;flex:0 0 auto}
.irow em{font-style:normal;color:#aed4e7;font-size:.88rem;flex:0 0 7rem;white-space:nowrap}
.irow b{color:#fff;font-size:.95rem;flex:1 1 0;min-width:0;overflow-wrap:anywhere;word-break:normal}
.verify{margin-top:1rem;border:1.5px solid rgba(6,232,203,.6);background:linear-gradient(180deg,rgba(7,51,72,.55),rgba(6,34,48,.6));border-radius:1.2rem;padding:.9rem 1.2rem;box-shadow:0 0 1.5rem rgba(6,225,199,.25)}
.vh{display:flex;align-items:center;gap:.7rem;margin-bottom:.4rem}
.vh b{color:#fff;font-size:1.3rem;font-weight:800}
.vbadge{margin-left:auto;background:rgba(22,199,132,.2);border:1px solid #16c784;color:#7bf0c0;border-radius:99px;padding:.2rem .8rem;font-size:.85rem;font-weight:700}
.chk{display:grid;grid-template-columns:1.6rem 11rem 1fr;gap:.6rem;align-items:center;padding:.4rem 0}
.chk i{font-style:normal;display:grid;place-items:center;width:1.4rem;height:1.4rem;border-radius:50%;background:#16c784;color:#fff;font-size:.8rem;font-weight:800}
.chk.no i{background:#6fa0a2}
.chk b{color:#fff;font-size:.9rem}.chk span{color:#85e6e8;font-size:.82rem}
.conf{margin-top:.4rem;color:#85e6e8;font-size:.85rem}.conf b{color:#7fe3ff}
.en2{display:block;font-size:.58em;font-weight:500;font-style:normal;letter-spacing:0;line-height:1.25;margin-top:.2em;opacity:.88;-webkit-text-fill-color:currentColor}
.hero-t .en2{font-size:.46em;color:#bfeaf3}.hero-s .en2{font-size:.82em;color:#a9d6e4}
.stp{white-space:normal}.stp span{line-height:1.15}.stp .en2{font-size:.72em;opacity:.8}
@media(max-width:900px){.thead .tart{display:none}.thead h1{font-size:1.6rem}.stepper{overflow-x:auto}.chk{grid-template-columns:1.6rem 1fr}.chk span{grid-column:2}}
"""

HOME_CSS = """
.stApp{background:radial-gradient(50rem 24rem at 88% -12%,rgba(0,223,240,.16),transparent 62%),radial-gradient(42rem 24rem at 0% 104%,rgba(16,185,129,.12),transparent 60%),linear-gradient(135deg,#f5f9fc 0%,#eef5fa 50%,#f2f8fb 100%)}
.block-container .st-key-hero{position:relative;overflow:hidden;border-radius:1.7rem;padding:1.5rem 2.2rem;background:linear-gradient(115deg,#002b43 0%,#014454 48%,#016689 100%);box-shadow:0 1.1rem 2.6rem rgba(21,151,159,.30);min-height:13rem}
.hero-t{color:#fff;font-style:italic;font-weight:800;font-size:2.45rem;line-height:1.15;margin:.2rem 0 0}
.hero-t em{font-style:italic;background:linear-gradient(90deg,#00dff0,#22d3ee);-webkit-background-clip:text;background-clip:text;color:transparent}
.hero-s{color:#dcecf5;font-style:italic;font-size:1.08rem;margin:.55rem 0 1rem}
.hero-art img{width:100%;max-height:13rem;object-fit:contain;filter:drop-shadow(0 0 1.2rem rgba(6,235,214,.5))}
.block-container .st-key-hero [data-testid="stButton"] button{border-radius:99px;min-height:2.9rem;font-weight:700;padding:0 1.5rem;width:auto}
.block-container .st-key-hero_go button{background:linear-gradient(135deg,#10b981,#059669);border:0;color:#fff;box-shadow:0 .5rem 1.2rem rgba(16,185,129,.35)}
.block-container .st-key-hero_go button *{color:#fff}
.block-container .st-key-hero_ai button{background:rgba(0,89,144,.55);border:1.5px solid rgba(255,255,255,.75);color:#fff}
.block-container .st-key-hero_ai button *{color:#fff}
.stats{display:grid;grid-template-columns:repeat(3,1fr);gap:1rem;margin:.2rem 0 .3rem}
.stat{display:flex;align-items:center;gap:.9rem;background:rgba(255,255,255,.82);border:1px solid #d8ebf4;border-radius:1.2rem;padding:.9rem 1.1rem;box-shadow:0 .5rem 1.4rem rgba(14,161,169,.08)}
.stat .si{flex:0 0 auto;width:3rem;height:3rem;border-radius:.9rem;background:#d6e9f3;color:#0f9db3;display:grid;place-items:center}
.stat small{display:block;color:#4e8486;font-size:.82rem}.stat b{font-size:1.9rem;color:#163240;line-height:1.1}
.sec-h{display:flex;align-items:center;gap:.6rem;font-weight:800;font-size:1.25rem;color:#163240;margin:.5rem 0 .1rem}
.sec-h svg{color:#0f9db3}
.tcard{display:flex;align-items:center;gap:1rem;min-height:6.6rem;border-radius:1.3rem;padding:.8rem 1.1rem;border:1px solid rgba(255,255,255,.85);box-shadow:0 .6rem 1.5rem rgba(14,161,169,.12);transition:transform .15s,box-shadow .15s}
div[class*="st-key-qk_tc"]:hover .tcard,div[class*="st-key-qk_lib"]:hover .libt{transform:translateY(-3px);box-shadow:0 .9rem 1.9rem rgba(14,161,169,.22)}
.tcard .ti{flex:0 0 auto;width:3.9rem;height:3.9rem;border-radius:1.1rem;background:rgba(255,255,255,.72);display:grid;place-items:center}
.tcard b{display:block;font-size:1.08rem;color:#163240;line-height:1.2}
.tcard span.d{display:block;color:#4e8486;font-size:.82rem;margin-top:.2rem;line-height:1.35}
.tcard .go{margin-left:auto;flex:0 0 auto;width:2.2rem;height:2.2rem;border-radius:50%;background:rgba(255,255,255,.9);display:grid;place-items:center}
.tc1{background:linear-gradient(120deg,#c7e2ef,#c2dfed);color:#0f9db3}.tc2{background:linear-gradient(120deg,#cee5f1,#d0e6f1);color:#0fa19f}
.tc3{background:linear-gradient(120deg,#d4f6e6,#c4f0f3);color:#0f9f78}.tc4{background:linear-gradient(120deg,#d3f3ee,#e0f6ef);color:#0a8f86}
.tc5{background:linear-gradient(120deg,#d4e6f3,#d1e7f2);color:#4fa3db}.tc6{background:linear-gradient(120deg,#daecf4,#d4e8f3);color:#0db9a4}
.libt{display:flex;flex-direction:column;align-items:center;justify-content:center;gap:.4rem;height:6.6rem;border-radius:1rem;border:1px solid #d4e8f2;background:rgba(255,255,255,.85);text-align:center;font-weight:600;font-size:.82rem;color:#163240;transition:transform .15s,box-shadow .15s;padding:.4rem}
.libt svg{color:#0f9db3}
.libpanel{background:rgba(255,255,255,.6);border:1px solid #d8ebf4;border-radius:1.4rem;padding:.8rem 1rem .9rem;box-shadow:0 .5rem 1.4rem rgba(14,161,169,.07)}
.block-container .actcard{margin-top:0}
@media(max-width:900px){.stats{grid-template-columns:1fr 1fr}.hero-t{font-size:1.7rem}.hero-art{display:none}}
"""

BASE_CSS = """
.block-container .st-key-topbar{margin:0}
.tb-row{display:flex;align-items:center;justify-content:space-between;gap:1rem;margin:0 0 .3rem}
.tb-bc{display:flex;align-items:center;gap:.55rem;color:#749e9f;font-size:.95rem}
.tb-bc b{color:#1e8997;font-weight:700}.tb-bc i{font-style:normal;opacity:.55}.tb-bc svg{color:#1e8997}
.tb-row .tb-right{display:flex;align-items:center;gap:1rem}
.sb-brand span{letter-spacing:.02em}
.st-key-sidenav [role="radiogroup"]>*:nth-child(8){margin-top:.9rem;position:relative}
.st-key-sidenav [role="radiogroup"]>*:nth-child(8)::before{content:"";position:absolute;left:.4rem;right:.4rem;top:-.55rem;height:1px;background:rgba(5,202,202,.4)}
.dna{width:62%;margin:.2rem auto 0}.dna img{width:100%;display:block;filter:drop-shadow(0 0 .8rem rgba(5,213,198,.55))}
"""
DNA_ART = _dna_svg()
DARK_CSS = DARK_CSS.replace("__CLOUD__", _uri(CLOUD_ICON))
DARK_CSS += """
/* ===== Chế độ tối: khung sáng phải có chữ đọc được ===== */
.block-container :is([data-testid="stHeading"],[data-testid="stHeading"] *,h1,h2,h3,h4,h5,h6){color:#fff!important}
.block-container [data-testid="stAlert"]{background:rgba(5,195,199,.16)!important;border:1px solid rgba(5,209,208,.4)!important;border-radius:1rem}
.block-container [data-testid="stAlertContainer"]{background:transparent!important}
.block-container [data-testid="stAlert"] :is(p,span,div,li,strong,b,em,code,a,h1,h2,h3,h4,small){color:#e8f6fb!important}
.block-container [data-testid="stAlert"] svg{fill:#e8f6fb}
.block-container [data-baseweb="select"]>div{background:rgba(255,255,255,.08)!important}
.block-container [data-baseweb="select"] :is(div,span,input,p){color:#fff!important;-webkit-text-fill-color:#fff!important;background-color:transparent!important}
.block-container [data-baseweb="select"] svg{fill:#fff!important;color:#fff!important}
.block-container :is(label,[data-testid="stWidgetLabel"]) :is(p,span,div){color:#d5e9f3!important}
.block-container [data-testid="stCaptionContainer"] :is(p,span){color:#a9cfe0!important}
.block-container [data-testid="stExpanderDetails"] :is(p,li,span,strong,small,label){color:#d5e9f3!important}
.block-container [data-testid="stJson"],.block-container [data-testid="stJson"] .react-json-view{background:#0b2231!important;border-radius:.6rem}
.block-container [data-testid="stJson"] .react-json-view,.block-container [data-testid="stJson"] .react-json-view *{color:#eaf6fb!important;opacity:1!important}
.block-container [data-testid="stMarkdownContainer"] :is(p,li,span,strong,small,em,b){color:#d5e9f3}
.block-container [data-testid="stMarkdownContainer"] :is(h1,h2,h3,h4,h5,h6){color:#fff!important}
.block-container [data-testid="stBaseButton-secondary"] *{color:#e8f6fb!important}
.block-container [data-testid="stBaseButton-secondary"]:disabled{background:rgba(255,255,255,.05)!important;border:1.5px dashed rgba(140,190,205,.55)!important;color:#a9c3cf!important;opacity:1!important}
.block-container [data-testid="stBaseButton-secondary"]:disabled *{color:#a9c3cf!important}
.block-container [data-testid="stSelectbox"] :is(div,span,input,p){color:#fff!important;-webkit-text-fill-color:#fff!important;background-color:transparent!important}
.block-container [data-testid="stSelectbox"] [data-baseweb="select"]>div{background-color:rgba(255,255,255,.08)!important;border:1px solid rgba(5,209,208,.42)!important}
.block-container [data-testid="stSelectbox"] svg{fill:#fff!important}
.block-container [data-testid="stRadio"] :is(label[data-baseweb="radio"],[data-testid="stRadioOption"]){background:rgba(255,255,255,.06)!important;border:1px solid rgba(5,209,208,.4)!important}
.block-container [data-testid="stRadio"] :is(label[data-baseweb="radio"]:has(input:checked),[data-testid="stRadioOption"][data-selected="true"]){background:linear-gradient(135deg,rgba(0,200,255,.3),rgba(5,168,192,.36))!important;border-color:#3cd0ff!important}
.block-container [data-testid="stRadio"] :is(p,span,div){color:#eaf7fb!important}
.block-container [data-testid="stCheckbox"] :is(p,span),.block-container [data-testid="stToggle"] :is(p,span){color:#eaf7fb!important}
.block-container [data-testid="stTextInput"] div[data-baseweb="input"],.block-container [data-testid="stTextArea"] div[data-baseweb="textarea"],.block-container [data-testid="stNumberInput"] div[data-baseweb="input"]{background:rgba(255,255,255,.08)!important}
.block-container [data-testid="stTextInput"] input::placeholder,.block-container [data-testid="stTextArea"] textarea::placeholder{color:#8fb6c6!important;-webkit-text-fill-color:#8fb6c6!important}
.block-container .st-key-gsearch div[data-baseweb="input"]{background:rgba(255,255,255,.08)!important;border:1px solid rgba(5,209,208,.4)!important}
.block-container .st-key-gsearch div{background-color:transparent!important}
.block-container .st-key-gsearch [data-baseweb="base-input"],.block-container .st-key-gsearch div[data-baseweb="input"]{background-color:rgba(255,255,255,.08)!important}
.block-container .st-key-gsearch input{color:#fff!important;-webkit-text-fill-color:#fff!important}
.block-container [data-testid="stFileUploaderFile"] *,.block-container [data-testid="stFileUploaderFileName"]{color:#eaf7fb!important}
"""

def _img_uri(name):
    import base64, pathlib
    p = pathlib.Path(__file__).parent / "assets" / name
    return "data:image/png;base64," + base64.b64encode(p.read_bytes()).decode()


MATCH_BASE_CSS = """
/* ===== Sidebar giống mẫu ===== */
[data-testid="stSidebar"]{width:19.5rem!important}
.sb-brand img{filter:drop-shadow(0 .3rem .8rem rgba(25,227,208,.35))}
.sb-brand b i{background:linear-gradient(90deg,#19e3d0,#22d3ee);-webkit-background-clip:text;background-clip:text;color:transparent}
.sb-brand span{color:#cfe6f0;font-size:.72rem}
.st-key-sidenav :is(label[data-baseweb="radio"],[data-testid="stRadioOption"])::before{background-color:#fff}
.st-key-sidenav :is(label[data-baseweb="radio"],[data-testid="stRadioOption"]) p{color:#fff}
.st-key-sidenav :is(label[data-baseweb="radio"],[data-testid="stRadioOption"]){align-items:center;height:auto;min-height:2.6rem}
.st-key-sidenav :is(label[data-baseweb="radio"],[data-testid="stRadioOption"]) :is(p,div[data-testid="stMarkdownContainer"]){white-space:pre!important;overflow:visible!important;text-overflow:clip!important;line-height:1.25;font-size:.9rem;letter-spacing:-.01em}
.st-key-sidenav :is(label[data-baseweb="radio"],[data-testid="stRadioOption"]){padding-left:.55rem!important;padding-right:.3rem!important;gap:.5rem}
.st-key-sidenav :is(label[data-baseweb="radio"]:has(input:checked),[data-testid="stRadioOption"][data-selected="true"]){background:linear-gradient(90deg,#00a7b5,#14b8a6);border-color:rgba(255,255,255,.2);box-shadow:0 .4rem 1.2rem rgba(0,167,181,.35)}
.dna{width:100%;margin:.4rem 0 .2rem}.dna img{width:100%;display:block;filter:none;opacity:.9;-webkit-mask-image:linear-gradient(90deg,transparent,#000 12%,#000 88%,transparent);mask-image:linear-gradient(90deg,transparent,#000 12%,#000 88%,transparent)}
.st-key-sbacct{margin:.3rem 0 .4rem}
.st-key-sbacct .acct{margin-bottom:.7rem}
.acct{position:relative;background:rgba(255,255,255,.04);border:1px solid rgba(150,205,225,.32);border-radius:1rem;padding:.65rem .85rem}
.acct .acct-st,.acct .acct-kpi,.acct .acct-none{display:none}
.acct .acct-top{display:flex;align-items:center;gap:.75rem}
.acct .avt{position:relative;width:2.8rem;height:2.8rem;border-radius:50%;display:grid;place-items:center;font-weight:700;color:#fff;background:linear-gradient(135deg,#19b5d6,#0a8fb8);flex:0 0 auto}
.acct .avt::after{content:"";position:absolute;right:0;bottom:0;width:.7rem;height:.7rem;border-radius:50%;background:#22c55e;border:2px solid #05293a}
.acct .who b{display:block;color:#fff;font-size:1rem}.acct .who span{color:#bcd6e2;font-size:.85rem}
.acct::after{content:"";position:absolute;right:1rem;top:50%;width:1.5rem;height:1.5rem;margin-top:-.75rem;background:#e6f4fa;-webkit-mask:url("__GEARIC__") center/contain no-repeat;mask:url("__GEARIC__") center/contain no-repeat}
.st-key-sbacct button{min-height:2rem;font-size:.8rem}
.st-key-sbacct [data-testid="stVerticalBlock"]{gap:.6rem}
[data-testid="stSidebarHeader"]{height:2rem;min-height:0}
.st-key-sidenav{margin-top:.2rem}

/* ===== Thanh trên giống mẫu ===== */
.block-container .st-key-topbar{margin:0 0 .2rem}
.tb-bc{gap:.65rem;font-size:1rem;color:#2c4a5a}
.tb-bc b{color:#0c2a3a;font-weight:700}.tb-bc svg{color:#0c2a3a}.tb-bc i{opacity:.6}
.st-key-gsearch div[data-baseweb="input"]{background:#fff;border:1px solid #dbe8ef;border-radius:99px;height:2.7rem;box-shadow:0 .3rem 1rem rgba(3,37,54,.06)}
.st-key-gsearch input{font-size:.92rem}
.tb-right{display:flex;justify-content:flex-end;align-items:center;gap:1.3rem}
.tb-right .bellw{position:relative;display:inline-flex}.tb-right .bellw .dot{position:absolute;right:-1px;top:-2px;width:.55rem;height:.55rem;border-radius:50%;background:#22c55e;border:2px solid #f5f9fc}
.tb-right .av{width:2.7rem;height:2.7rem;border-radius:50%;background:linear-gradient(135deg,#2f9bf0,#1b7fd6);color:#fff;display:grid;place-items:center;font-weight:700;box-shadow:none}
"""
MATCH_BASE_CSS = MATCH_BASE_CSS.replace("__GEARIC__", _uri(icon_svg("gear", "black", 24, 1.7)))

MATCH_HOME_CSS = """
/* ===== Hero ===== */
.block-container .st-key-hero{border-radius:1.2rem;padding:1.6rem 2.4rem 1.5rem;min-height:12.8rem;background:linear-gradient(115deg,#002b43 0%,#014454 48%,#016689 100%);box-shadow:0 1rem 2.4rem rgba(1,68,84,.28)}
.block-container .st-key-hero::after{content:"";position:absolute;top:0;right:0;bottom:0;width:48%;background:url("__HEROIMG__") right center/cover no-repeat;-webkit-mask-image:linear-gradient(90deg,transparent 0,#000 28%);mask-image:linear-gradient(90deg,transparent 0,#000 28%);pointer-events:none}
.block-container .st-key-hero>div{position:relative;z-index:1}
.hero-t{font-style:normal;font-size:2.6rem;font-weight:800;letter-spacing:-.5px;margin:.1rem 0 0}
.hero-t em{font-style:normal;background:linear-gradient(90deg,#00dff0,#22d3ee);-webkit-background-clip:text;background-clip:text;color:transparent}
.hero-s{font-style:normal;color:#e6f4fa;font-size:1.15rem;margin:.5rem 0 .3rem}
.hero-bar{width:3.4rem;height:.28rem;border-radius:99px;background:#19d3e8;margin:0 0 1.1rem}
.block-container .st-key-hero [data-testid="stButton"] button{border-radius:.8rem;min-height:3rem;padding:0 1.4rem;font-weight:700;font-size:1.02rem}
.block-container .st-key-hero_go button{background:linear-gradient(135deg,#10b981,#059669);border:1px solid rgba(255,255,255,.3)}
.block-container .st-key-hero_ai button{background:linear-gradient(135deg,#0b4f7e,#005990);border:1.5px solid rgba(255,255,255,.8)}
/* ===== Thẻ thống kê ===== */
.stats{gap:1rem;margin:.9rem 0 .6rem}
div[class*="st-key-qk_tc"]{margin-bottom:.35rem}
.stat{background:#fff;border:1px solid #e3eef3;border-radius:1rem;padding:.95rem 1.1rem;box-shadow:0 .4rem 1.2rem rgba(3,37,54,.06);gap:1rem}
.stat .si{width:3.4rem;height:3.4rem;border-radius:.9rem}
.stat .s1{background:#ccf8fe;color:#0aa5b5}.stat .s2{background:#d9e5fd;color:#4a78e0}.stat .s3{background:#dff6e6;color:#16a05a}.stat .s4{background:#cff8ef;color:#0ea58a}
.stat .sv{flex:1;min-width:0}.stat .sv b{display:block;font-size:2rem;color:#0c2a3a;line-height:1.1}.stat .sv small{display:block;color:#476273;font-size:.88rem;margin-top:.15rem}
.pbar{height:.4rem;border-radius:99px;background:#d5dfe6;margin-top:.45rem;overflow:hidden}.pbar i{display:block;height:100%;background:#00a45d;border-radius:99px}
/* ===== Tiêu đề mục ===== */
.sec-h.bar{margin:.7rem 0 .2rem}
.sec-h.bar::before{content:"";width:.28rem;height:1.5rem;border-radius:99px;background:#00a7b5;display:inline-block}
.sec-h{color:#0c2a3a}.sec-h svg{color:#0c2a3a}
/* ===== Thẻ công cụ ===== */
.tcard,.tcard.tc1,.tcard.tc2,.tcard.tc3,.tcard.tc4,.tcard.tc5,.tcard.tc6{position:relative;overflow:hidden;background:linear-gradient(120deg,#fff 40%,#f3f9fb);color:#0c2a3a;border:1px solid #e3eef3;border-radius:1rem;min-height:6.4rem;padding:.85rem 1.1rem;box-shadow:0 .4rem 1.2rem rgba(3,37,54,.06)}
.tcard .ti{width:3.5rem;height:3.5rem;border-radius:.9rem;color:#fff;box-shadow:0 .3rem .8rem rgba(0,0,0,.12)}
.tcard.tc1 .ti{background:linear-gradient(135deg,#10b981,#059669)}.tcard.tc2 .ti{background:linear-gradient(135deg,#0aa5b5,#0e8c96)}
.tcard.tc3 .ti{background:linear-gradient(135deg,#0b8f90,#0a6f78)}.tcard.tc4 .ti{background:linear-gradient(135deg,#10b981,#0f9f78)}
.tcard.tc5 .ti{background:linear-gradient(135deg,#0ea5a0,#0b8f8a)}.tcard.tc6 .ti{background:linear-gradient(135deg,#2f9bf0,#1b7fd6)}
.tcard .tt{position:relative;z-index:1;max-width:62%}.tcard b{color:#0c2a3a;font-size:1.05rem}.tcard span.d{color:#476273;font-size:.82rem}
.tcard .wm{position:absolute;right:.8rem;top:50%;margin-top:-46px;opacity:.16;pointer-events:none}
.tcard .go{position:absolute;right:.9rem;bottom:.7rem;margin:0;width:2.1rem;height:2.1rem;background:linear-gradient(135deg,#0fb5a0,#0a9aa8);color:#fff;box-shadow:0 .25rem .7rem rgba(10,154,168,.35);z-index:2}
/* ===== Hoạt động gần đây ===== */
.st-key-actpanel{position:relative}
.st-key-actpanel .rcard{background:#fff;border:1px solid #e3eef3;border-radius:1rem;padding:.9rem 1.2rem .6rem;box-shadow:0 .4rem 1.2rem rgba(3,37,54,.06)}
.st-key-actpanel .rcard .rh{margin-bottom:.5rem;padding-bottom:.6rem;border-bottom:1px solid #e3eef3}.st-key-actpanel .rcard .rh svg{color:#0aa5b5;width:1.7rem;height:1.7rem}.st-key-actpanel .rcard .rh b{font-size:1.25rem;color:#0c2a3a}
.hrow.act{padding:.5rem 2px;border-top:1px solid #edf3f6}.hrow .hc{border-radius:.7rem;background:#d2f1f4!important;color:#0aa5b5!important}
.hrow.act b{color:#0c2a3a;font-weight:600}
.donep{flex:0 0 auto;background:#dcf5e4;color:#1d7a3b;border-radius:99px;padding:.15rem .65rem;font-size:.75rem;font-weight:700;white-space:nowrap}
.hrow .chv{flex:0 0 auto;color:#476273;display:inline-flex}
.st-key-act_all,.st-key-lib_all{position:absolute;top:1rem;right:1.2rem;z-index:5;width:auto!important}
.st-key-act_all button,.st-key-lib_all button{border:0;background:transparent;color:#0a8fb8;font-weight:600;font-size:.88rem;padding:0;min-height:0;box-shadow:none;width:auto}
.st-key-act_all button:hover,.st-key-lib_all button:hover{background:transparent;color:#00a7b5}
/* ===== Thư viện kiến thức ===== */
.block-container .st-key-libpanel{position:relative;background:#fff;border:1px solid #e3eef3;border-radius:1rem;padding:.9rem 1.1rem 1rem;box-shadow:0 .4rem 1.2rem rgba(3,37,54,.06)}
.libpanel{background:#fff}
.libt{background:#fff;border:1px solid #e3eef3;border-radius:.9rem;height:7.2rem;color:#0c2a3a;font-weight:600;font-size:.76rem;line-height:1.25;padding:.4rem .3rem;box-shadow:0 .25rem .8rem rgba(3,37,54,.05)}
.libt svg{color:#0a9a8a}.libt:nth-child(n){}
"""
MATCH_HOME_CSS += """
.en2{display:block;font-size:.58em;font-weight:500;font-style:normal;letter-spacing:0;line-height:1.25;margin-top:.2em;opacity:.88;-webkit-text-fill-color:currentColor}
.hero-t .en2{font-size:.46em;color:#bfeaf3}.hero-s .en2{font-size:.82em;color:#a9d6e4}
.stp{white-space:normal}.stp span{line-height:1.15}.stp .en2{font-size:.72em;opacity:.8}
"""
MATCH_HOME_CSS = MATCH_HOME_CSS.replace("__HEROIMG__", _img_uri("hero_art.png"))
BASE_CSS += MATCH_BASE_CSS
HOME_CSS += MATCH_HOME_CSS

# ===== Lớp chỉnh màu cho dễ nhìn (nằm cuối cùng nên thắng các quy tắc cũ) =====
# Mục tiêu: bớt chói/neon, chữ phụ đủ tương phản, hộp thông báo phân biệt màu theo loại.
BASE_CSS += """
:root{--mut:#4d7480}
.tb-bc{color:#4d7480}
"""
DARK_CSS += """
/* nền dịu hơn: bớt xanh neon, giữ tông xanh đen */
.stApp{background:radial-gradient(60rem 28rem at 78% -8%,rgba(40,140,160,.16),transparent 62%),linear-gradient(160deg,#0c1f29 0%,#102a36 55%,#0c222c 100%)!important}
/* chữ: sáng vừa phải, chữ phụ không bị mờ */
.block-container [data-testid="stMarkdownContainer"]>:is(p,ul,ol,blockquote),.block-container [data-testid="stMarkdownContainer"]>:is(ul,ol) li{color:#e3eef4!important}
.block-container [data-testid="stWidgetLabel"] *{color:#d6e7ef!important}
.block-container [data-testid="stCaptionContainer"],.block-container [data-testid="stCaptionContainer"] *{color:#b9d4df!important;opacity:1!important}
.block-container ::placeholder{color:#8db3c1!important;-webkit-text-fill-color:#8db3c1!important;opacity:1}
.ph span,.thead p,.irow em,.kind{color:#b9d4df!important}
/* bỏ ánh sáng neon, thay bằng đổ bóng nhẹ */
.block-container :is(.st-key-pl,.st-key-pr,.st-key-panel,.stepper,.rescard,.verify,.stp.on,.thead .tic,.thead .el){box-shadow:0 .35rem 1.1rem rgba(0,0,0,.28)!important}
.block-container :is(.st-key-pl,.st-key-pr){border-color:rgba(130,195,210,.38)!important;background:linear-gradient(180deg,rgba(18,52,68,.82),rgba(11,36,48,.86))!important}
.block-container :is(.stepper,.rescard,.verify,.etile,.stp){border-color:rgba(130,195,210,.34)!important}
.block-container [data-testid="stFileUploaderDropzone"]{border:2px dashed rgba(140,205,215,.62)!important;background:rgba(10,38,52,.7)!important}
.block-container :is([data-baseweb="input"],[data-baseweb="textarea"],[data-baseweb="select"]>div){border-color:rgba(130,195,210,.42)!important}
.block-container :is(button[kind="secondary"],[data-testid="stBaseButton-secondary"]){border-color:rgba(130,195,210,.55)!important}
/* nút chính: xanh ngọc đậm, chữ trắng đạt tương phản */
.block-container :is(button[kind="primary"],[data-testid="stBaseButton-primary"]){background:linear-gradient(90deg,#0c8f96 0%,#0b7fa0 100%)!important;box-shadow:0 .3rem .9rem rgba(0,0,0,.3)!important}
.block-container :is(button[kind="primary"],[data-testid="stBaseButton-primary"]):hover{background:linear-gradient(90deg,#0fa2a9 0%,#0d90b5 100%)!important}
/* hộp thông báo: mỗi loại một màu, chữ sáng */
.block-container [data-testid="stAlert"]:has([data-testid="stAlertContentSuccess"]){background:rgba(46,160,105,.18)!important;border:1px solid rgba(90,200,150,.55)!important}
.block-container [data-testid="stAlert"]:has([data-testid="stAlertContentWarning"]){background:rgba(225,170,50,.17)!important;border:1px solid rgba(240,195,90,.55)!important}
.block-container [data-testid="stAlert"]:has([data-testid="stAlertContentError"]){background:rgba(225,90,90,.17)!important;border:1px solid rgba(240,130,130,.55)!important}
.block-container [data-testid="stAlert"]:has([data-testid="stAlertContentInfo"]){background:rgba(70,150,200,.17)!important;border:1px solid rgba(120,180,225,.5)!important}
/* ô nhập: Streamlit mới không còn data-baseweb nên tô lại theo data-testid, để ô có khung rõ trên nền tối */
.block-container :is([data-testid="stTextInputRootElement"],[data-testid="stNumberInputContainer"],[data-testid="stDateInputField"],[data-testid="stTextAreaRootElement"],[data-testid="stSelectbox"] [role="group"]){background:#15394a!important;border:1px solid rgba(160,210,225,.55)!important;border-radius:.8rem!important;box-shadow:none!important}
.block-container :is([data-testid="stTextInputRootElement"],[data-testid="stNumberInputContainer"],[data-testid="stTextAreaRootElement"],[data-testid="stSelectbox"] [role="group"]):focus-within,.block-container [data-testid="stDateInputField"]:focus-within{border-color:#5fd0e0!important;box-shadow:0 0 0 2px rgba(95,208,224,.28)!important}
.block-container :is([data-testid="stTextInputField"],[data-testid="stNumberInputField"],[data-testid="stTextArea"] textarea,[data-testid="stSelectbox"] input){background:transparent!important;color:#f2f9fc!important;-webkit-text-fill-color:#f2f9fc!important;font-size:1rem!important}
.block-container :is([data-testid="stTextInputField"],[data-testid="stNumberInputField"],[data-testid="stTextArea"] textarea,[data-testid="stSelectbox"] input)::placeholder{color:#93b9c7!important;-webkit-text-fill-color:#93b9c7!important;opacity:1}
.block-container [data-testid="stDateInputField"] :is(span,input){color:#f2f9fc!important;-webkit-text-fill-color:#f2f9fc!important;font-size:1rem}
.block-container [data-testid="stDateInputField"][data-disabled="true"],.block-container [data-testid="stNumberInputContainer"]:has(input:disabled){opacity:.6}
.block-container :is([data-testid="stNumberInputStepDown"],[data-testid="stNumberInputStepUp"]){background:#235468!important;color:#f2f9fc!important;border:0!important}
.block-container :is([data-testid="stNumberInputStepDown"],[data-testid="stNumberInputStepUp"]) svg,.block-container :is([data-testid="stDateInputField"],[data-testid="stSelectbox"]) svg{fill:#d6eaf2!important;color:#d6eaf2!important}
.block-container [data-testid="stWidgetLabel"] p{font-size:1rem!important}
.block-container .st-key-panel:not(:has(.st-key-pl)){background:linear-gradient(180deg,#14394b,#102f3f)!important;border:1px solid rgba(150,205,220,.38)!important}
.block-container [data-testid="stCheckbox"] label *{font-size:1rem}
.block-container [data-testid="stAlert"] :is(p,span,div,li,strong,b,em,code,a){color:#f0f7fa!important}
"""


def _stat_card(ic, label, value, cls="", extra=""):
    return (f'<div class="stat"><div class="si {cls}">{icon_svg(ic, "currentColor", 28, 1.7)}</div>'
            f'<div class="sv"><b>{value}</b><small>{html.escape(label)}</small>{extra}</div></div>')


HOME_CARDS = [
    (STRUCT, "structure", "tc1", ("Phân tích công thức cấu tạo", "Structure analysis"), ("Nhận dạng, phân tích và kiểm chứng cấu trúc phân tử.", "Recognise, analyse and verify molecular structures.")),
    (REACT, "flask", "tc2", ("Phương trình phản ứng", "Reaction equations"), ("Cân bằng, dự đoán và kiểm tra tính khả thi của phản ứng.", "Balance, predict and check the feasibility of reactions.")),
    (ISO, "isomer", "tc3", ("Khám phá đồng phân", "Explore isomers"), ("Phân tích và liệt kê các đồng phân.", "Analyse and list isomers.")),
    (EQUIP, "equipment", "tc4", ("Nhận diện dụng cụ hóa học", "Lab equipment recognition"), ("Nhận dạng dụng cụ, nêu tên, công dụng và cách sử dụng.", "Identify equipment, its name, purpose and use.")),
    (MIND, "mind", "tc5", ("Sơ đồ tư duy", "Mind map"), ("Tổng hợp, hệ thống hóa kiến thức Hóa học theo chủ đề.", "Summarise and organise chemistry knowledge by topic.")),
    (ASSIST, "chat", "tc6", ("Trợ lý AI Hóa học", "Chemistry AI assistant"), ("Giải đáp, giải thích và hỗ trợ học tập Hóa học THPT.", "Answer, explain and support high-school chemistry study.")),
]


def home_page():
    with st.container(key="hero"):
        st.markdown(f'<div class="hero-t">{_bi_html("Khám phá Hóa học cùng", "Explore Chemistry with")} <em>{html.escape(APP_NAME)}</em></div>'
                    f'<div class="hero-s">{_bi_html("Học tập trực quan – Phân tích thông minh – Kiểm chứng khoa học", "Visual learning – Smart analysis – Scientific verification")}</div>'
                    '<div class="hero-bar"></div>', unsafe_allow_html=True)
        b1, b2, _sp = st.columns([1.25, 1.25, 1.2] if i18n.lang() == "bi" else [1, 1, 2.2], gap="small")
        with b1, st.container(key="hero_go"):
            st.button(_one("Bắt đầu khám phá", "Start exploring"), key="hero_go_b", icon=":material/play_arrow:", on_click=go, args=(STRUCT,))
        with b2, st.container(key="hero_ai"):
            st.button(_one("Hỏi trợ lý AI", "Ask the AI assistant"), key="hero_ai_b", icon=":material/auto_awesome:", on_click=go, args=(ASSIST,))

    prof = my_profile() or {"attempts": 0, "done": 0, "finished": 0, "accuracy": None}
    if True:
        pg = practice_progress(prof)
        st.markdown('<div class="stats">'
                    + _stat_card("flask", tx("Lượt phân tích", "Lookups"), len(st.session_state.hist), "s1")
                    + _stat_card("practice", tx("Bài luyện tập đã hoàn thành", "Exercises finished"), pg["done"], "s2")
                    + _stat_card("stats", tx("Độ chính xác luyện tập", "Practice accuracy"), f'{prof["accuracy"]}%' if prof["attempts"] else "—", "s3")
                    + "</div>", unsafe_allow_html=True)

    st.markdown(f'<div class="sec-h bar">{html.escape(tx("Công cụ hóa học thông minh", "Smart chemistry tools"))}</div>', unsafe_allow_html=True)
    for row in (HOME_CARDS[:3], HOME_CARDS[3:]):
        for col, (target, ic, cls, ttl, desc) in zip(st.columns(3, gap="medium"), row):
            i = [c[0] for c in HOME_CARDS].index(target)
            with col, st.container(key=f"qk_tc{i}"):
                st.markdown(f'<div class="tcard {cls}"><div class="ti">{icon_svg(ic, "currentColor", 30, 1.7)}</div><div class="tt"><b>{html.escape(tx(*ttl))}</b>'
                            f'<span class="d">{html.escape(tx(*desc))}</span></div><span class="wm">{icon_svg(ic, "#0aa5b5", 92, 0.9)}</span>'
                            f'<span class="go">{icon_svg("arrow", "currentColor", 18, 2.4)}</span></div>', unsafe_allow_html=True)
                st.button("Mở", key=f"tcb_{i}", on_click=go, args=(target,))

    left, right = st.columns([1.02, 1], gap="large")
    with left:
        with st.container(key="actpanel"):
            home_activity()
            st.button(tx("Xem tất cả →", "View all →"), key="act_all", on_click=go, args=(HISTORY_TAB,))
    with right:
        with st.container(key="libpanel"):
            st.markdown(f'<div class="sec-h" style="margin-top:0">{icon_svg("layers", "currentColor", 26, 1.7)}{html.escape(tx("Thư viện kiến thức", "Knowledge library"))}</div>', unsafe_allow_html=True)
            lib = [(("Bảng tuần hoàn các nguyên tố", "Periodic table"), "grid", periodic_dialog), (("Bảng tính tan các chất", "Solubility table"), "flask", solubility_dialog)]
            for j, (col, (lab, ic, dlg)) in enumerate(zip(st.columns(2, gap="small"), lib)):
                with col, st.container(key=f"qk_lib{j}"):
                    st.markdown(f'<div class="libt">{icon_svg(ic, "currentColor", 34, 1.5)}<span>{html.escape(tx(*lab))}</span></div>', unsafe_allow_html=True)
                    if st.button("Mở", key=f"libb_{j}"):
                        dlg() if is_logged_in() else auth_dialog()


def page_banner(icon, title, desc):
    st.markdown(f'<div class="pbanner"><div class="pb-ic">{icon_svg(icon, "#fff", 28)}</div><div><b>{html.escape(tx(title))}</b>'
                f'<span>{html.escape(tx(desc, sep=" | "))}</span></div></div>', unsafe_allow_html=True)


TILES = [("Công thức\ncấu tạo", "structure", "t-pink", STRUCT), ("Phương trình\nphản ứng", "flask", "t-blue", REACT),
         ("Đồng phân", "isomer", "t-green", ISO), ("Dụng cụ\nhóa học", "equipment", "t-orange", EQUIP), ("Sơ đồ tư duy", "mind", "t-violet", MIND)]
TILE_EN = {STRUCT: "Structure", REACT: "Reactions", ISO: "Isomers", EQUIP: "Lab equipment", MIND: "Mind map"}


def _tile_text(txt, target):
    L = i18n.lang()
    if L == "en":
        return TILE_EN[target]
    return txt if L == "vi" else f"{txt.replace(chr(10), ' ')}<small>{TILE_EN[target]}</small>"


FEATS = [("⚡", "Nhanh chóng"), ("🎯", "Chính xác"), ("💡", "Tiện lợi"), ("💜", "Học mọi lúc")]
HKIND = {"Công thức": ("structure", "c1"), "Phản ứng": ("flask", "c3"), "Đồng phân": ("isomer", "c0"), "Dụng cụ": ("equipment", "c2"),
         "Sơ đồ": ("mind", "c3"), "Mô phỏng": ("equipment", "c2"), "Luyện tập": ("practice", "c0"), "Hỏi đáp": ("chat", "c1")}


def _when(ts):
    """'2026-11-26 07:34' -> 'Hôm nay · 07:34' / '25/11 · 07:34'."""
    d, _, t = (ts or "").partition(" ")
    if d == _now().strftime("%Y-%m-%d"):
        day = tx("Hôm nay", "Today")
    else:
        p = d.split("-")
        day = f"{p[2]}/{p[1]}" if len(p) == 3 else d
    return f"{day} · {t}" if t else day


def home_activity():
    """Lịch sử tra cứu ở giữa Trang chủ. Giáo viên thấy cả lớp: tên học sinh, lúc nào, tra cứu gì. Học sinh thấy lượt của mình."""
    au = cur_auth()
    teacher = cr.is_teacher(au)
    ev = []
    if teacher:
        try:
            ev = cr.recent_activity(au, 12, force=bool(st.session_state.pop("_act_force", False)))
        except OSError:
            st.error(tx("Không đọc được hoạt động của lớp: ", "Cannot read class activity: ") + hs.last_error)
    else:
        me = au["name"] if cr.is_student(au) else ""
        ev = [{"name": me, "ts": f'{h.get("d", "")} {h.get("t", "")}'.strip(), "k": h.get("k", ""), "q": h["q"]}
              for h in st.session_state.hist[:10]]
    title = tx("Hoạt động của lớp", "Class activity") if teacher else tx("Hoạt động gần đây", "Recent activity")
    sub = tx("Học sinh nào đã vào, lúc nào, tra cứu nội dung gì.", "Who logged in, when, and what they looked up.") if teacher else ""
    rows = ""
    for e in ev:
        who = html.escape(e["name"]) if e["name"] else ""
        if e["k"]:
            ic, cl = HKIND.get(e["k"], HKIND["Công thức"])
            what = html.escape(e["q"][:60] + ("…" if len(e["q"]) > 60 else ""))
            tab = html.escape(tx(KIND_TAB.get(e["k"], e["k"])))
            badge = f'<div class="hc {cl}">{icon_svg(ic, "currentColor", 20, 2)}</div>'
        else:
            what = html.escape(tx("Đã đăng nhập vào ứng dụng", "Logged in to the app"))
            tab = html.escape(tx("Truy cập", "Visit"))
            badge = '<div class="hc c0">🔑</div>'
        name_html = f'<span class="actname">{who}</span>' if who else ""
        rows += (f'<div class="hrow act">{badge}<div class="actbody">{name_html}<b>{what}</b>'
                 f'<small>{tab}</small></div>' + ('<span class="donep">' + html.escape(tx("Đã làm", "Attempted") if e["k"] == "Luyện tập" else tx("Đã tra cứu", "Looked up")) + '</span>' if e["k"] else '')
                 + f'<div class="actwhen">{html.escape(_when(e["ts"]))}</div><span class="chv">{icon_svg("chev", "currentColor", 16, 2)}</span></div>')
    if not rows:
        rows = f'<div class="hempty">{html.escape(tx("Chưa có lượt tra cứu nào. Hãy dùng một công cụ ở menu bên trái.", "No lookups yet. Use one of the tools in the left menu.", sep=" | "))}</div>' \
            if not teacher else f'<div class="hempty">{html.escape(tx("Chưa có học sinh nào truy cập hoặc tra cứu.", "No student activity yet."))}</div>'
    st.markdown(f'<div class="rcard actcard"><div class="rh">{icon_svg("clock", "currentColor", 22)}<b>{title}</b></div>'
                + (f'<div class="rs">{html.escape(sub)}</div>' if sub else "") + rows + '</div>', unsafe_allow_html=True)
    if teacher:
        with st.container(key="hclear"):
            st.button(tx("Tải lại", "Refresh"), key="act_refresh", on_click=lambda: st.session_state.__setitem__("_act_force", True))
    elif st.session_state.hist and not student_name():  # học sinh không được xóa lịch sử
        with st.container(key="hclear"):
            st.button("Xóa lịch sử", key="hist_clear", on_click=clear_all_hist, disabled=_clear_locked())


def home_ui():
    left, right = st.columns([2.15, 1], gap="large")
    with left:
        st.markdown(f'<div class="sec-title">{icon_svg("home", "currentColor", 22)}{tx("Khám phá nhanh")}</div>', unsafe_allow_html=True)
        with st.container(key="tilesrow"):
            for c, (txt, ic, cls, target), i in zip(st.columns(5, gap="small"), TILES, range(5)):
                with c, st.container(key=f"qk_{i}"):
                    st.markdown(f'<div class="tile {cls}"><div class="tt"><div class="ib">{icon_svg(ic, "currentColor", 18, 2)}</div><b>{_tile_text(txt, target)}</b></div>'
                                f'<span class="ar">{icon_svg("arrow", "currentColor", 18, 2.2)}</span></div>', unsafe_allow_html=True)
                    st.button("Mở", key=f"qkb_{i}", on_click=go, args=(target,))

        st.markdown('<div class="feat">' + '<i></i>'.join(f"<span>{e} {tx(t)}</span>" for e, t in FEATS) + '</div>', unsafe_allow_html=True)
        home_activity()

    with right:
        with st.container(key="res"):
            st.markdown(f'<div class="rsh">{icon_svg("equipment", "currentColor", 24)}'
                        f'<div><b>{tx("Tài liệu học tập")}</b><span>{html.escape(tx("Kho tài liệu & công thức quan trọng"))}</span></div></div>', unsafe_allow_html=True)
            if st.button("Bảng tuần hoàn", icon=":material/grid_view:", key="r_pt"):
                periodic_dialog() if is_logged_in() else auth_dialog()
            if st.button("Bảng tính tan", icon=":material/water_drop:", key="r_sol"):
                solubility_dialog() if is_logged_in() else auth_dialog()
            if st.button("Công thức hữu cơ", icon=":material/hub:", key="r_org"):
                organic_dialog() if is_logged_in() else auth_dialog()
            if st.button("Phương trình phản ứng", icon=":material/science:", key="r_rx"):
                reactions_dialog() if is_logged_in() else auth_dialog()
            if st.button("Mẹo & lưu ý", icon=":material/lightbulb:", key="r_tip"):
                tips_dialog() if is_logged_in() else auth_dialog()

        st.markdown(f'<div class="quote"><div class="lf">🌿</div><p>“{html.escape(tx("Hóa học không khó, chỉ cần bạn có công cụ đúng!", sep=" | "))}”<em>— {html.escape(APP_NAME)}</em></p></div>',
                    unsafe_allow_html=True)


def _initials(name=None):
    au = cur_auth()
    if cr.is_teacher(au):
        return "GV"
    if not cr.is_student(au):
        return "👤"
    w = (name or au["name"]).split()
    return (w[0][0] + (w[-1][0] if len(w) > 1 else (w[0][1] if len(w[0]) > 1 else ""))).upper()


def my_profile(force=False):
    """Thống kê thật của học sinh đang đăng nhập (đọc từ bảng bài nộp, nhớ 15 giây). None nếu không đọc được."""
    au = cur_auth()
    if not cr.is_student(au):
        return None
    c = st.session_state.get("_prof")
    if c and not force and c[1] == au["key"] and time.time() - c[0] < 15:
        return c[2]
    try:
        p = cr.profile(cr.submissions(au, force=force), MAX_TRIES)
    except OSError:
        return None
    st.session_state["_prof"] = (time.time(), au["key"], p)
    return p


def conn_state():
    """(màu, chữ) trạng thái nơi lưu dữ liệu."""
    if hs.backend_name() == "Google Sheets":
        return ("err", tx("Mất kết nối Google Sheets", "Google Sheets offline")) if hs.last_error else ("ok", tx("Đã kết nối · Google Sheets", "Connected · Google Sheets"))
    return "warn", tx("Lưu tạm trên máy chủ", "Temporary server storage")


def _auth_form():
    # Nội dung hộp thoại: chọn vai trò, đăng ký lần đầu / đăng nhập lại, hiện-ẩn PIN, kiểm tra dữ liệu.
    st.checkbox(tx("Ghi nhớ đăng nhập trên thiết bị này (không dùng máy chung)", "Remember me on this device (not on shared computers)"), key="remember", value=True)
    role = st.radio(tx("Bạn là", "I am a"), [cr.STUDENT, cr.TEACHER], horizontal=True, key="au_role",
                    format_func=lambda r: tx("🎓 Học sinh", "🎓 Student") if r == cr.STUDENT else tx("👩‍🏫 Giáo viên", "👩‍🏫 Teacher"))
    show = st.checkbox(tx("Hiện PIN / mã", "Show PIN / code"), key="au_show")
    ptype = "default" if show else "password"
    if role == cr.TEACHER:
        tmode = st.radio(tx("Bạn đã có mã giáo viên chưa?", "Do you have a teacher code?"), ["login", "register"], horizontal=True, key="au_tmode",
                         format_func=lambda m: tx("Đã có mã", "I have a code") if m == "login" else tx("Chưa có mã, tạo mã", "No code yet, create one"))
        if tmode == "login":
            tlname = st.text_input(tx("Họ và tên giáo viên", "Teacher's full name"), key="au_tlname", max_chars=40)
            tcode = st.text_input(tx("Mã giáo viên", "Teacher code"), type=ptype, key="au_tcode")
            if st.button(tx("Đăng nhập giáo viên", "Teacher log in"), type="primary", key="au_go_t"):
                err = submit_teacher_auth(tlname, tcode)
                if err:
                    st.error(err)
                else:
                    st.rerun()
            return
        tname = st.text_input(tx("Họ và tên giáo viên", "Teacher's full name"), key="au_tname", max_chars=40)
        if st.button(tx("🎲 Tạo mã ngẫu nhiên", "🎲 Generate a random code"), key="au_gen_t"):
            g = cr.gen_teacher_code()
            st.session_state["au_tnew"] = g
            st.session_state["au_tnew2"] = g
        tnew = st.text_input(tx("Mã giáo viên của bạn (6-24 ký tự)", "Your teacher code (6-24 characters)"), type=ptype, key="au_tnew", max_chars=24)
        tnew2 = st.text_input(tx("Nhập lại mã", "Repeat the code"), type=ptype, key="au_tnew2", max_chars=24)
        if tnew2 and tnew2 != tnew:
            st.caption("⚠️ " + tx(*_TCH_ERR["mismatch"]))
        tinv = ""
        if _TEACHER_INVITE:
            tinv = st.text_input(tx("Mã mời (quản trị viên cung cấp)", "Invitation code (from your administrator)"), type=ptype, key="au_tinv")
        st.caption(tx("Hãy ghi nhớ mã này: lần sau bạn chọn \"Đã có mã\" và nhập đúng mã để vào. Mã được lưu dạng băm, không ai xem lại được; quên mã thì phải tạo mã mới.",
                      "Remember this code: next time choose \"I have a code\" and enter it. It is stored hashed and cannot be viewed again; if you forget it you must create a new one."))
        if st.button(tx("Tạo mã và vào với vai trò giáo viên", "Create code and join as teacher"), type="primary", key="au_go_tr"):
            err = submit_teacher_register(tname, tnew, tnew2, tinv)
            if err:
                st.error(err)
            else:
                st.rerun()
        return
    mode = st.radio(tx("Bạn đã có tài khoản chưa?", "Do you have an account?"), ["login", "register"], horizontal=True, key="au_mode",
                    format_func=lambda m: tx("Đã có tài khoản", "I have an account") if m == "login" else tx("Đăng ký lần đầu", "First time here"))
    code = st.text_input(tx("Mã lớp (giáo viên cung cấp)", "Class code (from your teacher)"), key="au_code", max_chars=20)
    name = st.text_input(tx("Họ và tên", "Full name"), key="au_name", max_chars=40)
    pin = st.text_input(tx("PIN cá nhân (4-12 ký tự)", "Personal PIN (4-12 characters)"), type=ptype, key="au_pin", max_chars=12)
    pin2 = ""
    if mode == "register":
        pin2 = st.text_input(tx("Nhập lại PIN", "Repeat the PIN"), type=ptype, key="au_pin2", max_chars=12)
        if pin2 and pin2 != pin:
            st.caption("⚠️ " + _auth_error("mismatch"))
        st.caption(tx("Lần sau em chỉ cần chọn \"Đã có tài khoản\" và nhập đúng PIN này. Mỗi tên chỉ có một tài khoản trong lớp.",
                      "Next time choose \"I have an account\" and enter this same PIN. Each name has one account per class."))
    if st.button(tx("Tạo tài khoản và vào lớp", "Create account and join") if mode == "register" else tx("Đăng nhập", "Log in"),
                 type="primary", key="au_go_s"):
        err = submit_student_auth(mode, code, name, pin, pin2)
        if err:
            st.error(err)
        else:
            st.rerun()


if hasattr(st, "dialog"):
    def auth_dialog():
        # tiêu đề tạo lúc mở hộp thoại để theo đúng ngôn ngữ đang chọn (Việt / Việt – Anh / English)
        st.dialog("🔐 " + tx("Tài khoản", "Account"))(_auth_form)()
else:   # bản Streamlit cũ chưa có st.dialog: hiện ngay trong thanh bên
    def auth_dialog():
        with st.sidebar.expander("🔐 " + tx("Tài khoản", "Account"), expanded=True):
            _auth_form()


def profile_dialog():
    st.dialog("👤 " + tx("Hồ sơ của tôi", "My profile"), width="large")(_profile_body)()


def _profile_body():
    au = cur_auth()
    if not cr.is_student(au):
        st.info(tx("Cần đăng nhập học sinh.", "Student login required."))
        return
    st.markdown(f'<div class="acct" style="background:#e7f3f8;border-color:#cde5f1"><div class="acct-top"><div class="avt">{html.escape(_initials())}</div>'
                f'<div class="who"><b style="color:#16666a">{html.escape(au["name"])}</b><span style="color:#4e8385">{html.escape(tx("Lớp", "Class"))} {html.escape(au["cls"])}'
                f' · {html.escape(tx("Mã định danh", "ID"))}: {html.escape(au["uid"])}</span></div></div></div>', unsafe_allow_html=True)
    prof = my_profile(force=True)
    c1, c2, c3, c4 = st.columns(4)
    if prof is None:
        st.error(tx("Chưa đọc được dữ liệu học tập: ", "Could not read your learning data: ") + hs.last_error)
    else:
        c1.metric(tx("Câu đã làm", "Questions tried"), prof["done"])
        c2.metric(tx("Câu hoàn thành", "Finished"), prof["finished"])
        c3.metric(tx("Độ chính xác", "Accuracy"), "–" if prof["accuracy"] is None else f'{prof["accuracy"]}%')
        c4.metric(tx("Lượt tra cứu", "Lookups"), len(st.session_state.hist))
        if not prof["attempts"]:
            st.info(tx("Chưa có hoạt động học tập. Làm bài ở tab Luyện tập để thấy thống kê và gợi ý ôn tập tại đây.",
                       "No learning activity yet. Do exercises in the Practice tab to see statistics and review suggestions here."))
            if st.button(tx("📝 Vào Luyện tập", "📝 Go to Practice"), key="pf_prac", type="primary"):
                go(PRACTICE_TAB)
                st.rerun()
        else:
            st.markdown("#### " + tx("Chủ đề hay sai", "Topics you often miss"))
            if not prof["weak"]:
                st.success(tx("Chưa sai chủ đề nào. Tiếp tục luyện thêm để giữ phong độ!", "No missed topics yet. Keep practising!"))
            for w in prof["weak"][:4]:
                st.progress(w["pct"] / 100, text=tx(f'{w["topic"]}: sai {w["wrong"]}/{w["n"]} lượt ({w["pct"]}%)', f'{w["topic"]}: {w["wrong"]}/{w["n"]} wrong ({w["pct"]}%)'))
    with st.expander(tx("🔑 Đổi PIN", "🔑 Change PIN")):
        o = st.text_input(tx("PIN hiện tại", "Current PIN"), type="password", key="pf_old", max_chars=12)
        n1 = st.text_input(tx("PIN mới (4-12 ký tự)", "New PIN (4-12 characters)"), type="password", key="pf_new", max_chars=12)
        n2 = st.text_input(tx("Nhập lại PIN mới", "Repeat the new PIN"), type="password", key="pf_new2", max_chars=12)
        if st.button(tx("Lưu PIN mới", "Save new PIN"), key="pf_pin"):
            try:
                r = cr.change_pin(au, o, n1, n2)
            except OSError:
                r = None
                st.error(tx("Không kết nối được nơi lưu dữ liệu: ", "Cannot reach the data store: ") + hs.last_error)
            if r == "ok":
                _set_token(True, au)
                st.success(tx("Đã đổi PIN.", "PIN changed."))
            elif r:
                st.error(_auth_error(r))
    st.caption(tx("Tên và mã lớp là danh tính của em nên không tự sửa được; cần đổi thì nhờ giáo viên.", "Your name and class code are your identity and cannot be edited here; ask your teacher."))
    if st.button(tx("Đăng xuất", "Log out"), key="pf_out"):
        do_logout()
        st.rerun()


def sidebar_account():
    """Thẻ tài khoản ở thanh bên: khách / học sinh / giáo viên."""
    au = cur_auth()
    if not au:
        st.markdown(f'<div class="acct"><div class="acct-top"><div class="avt guest"><svg xmlns="http://www.w3.org/2000/svg" width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="8" r="4"/><path d="M4 21c0-4 3.6-7 8-7s8 3 8 7"/></svg></div>'
                    f'<div class="who"><b>{html.escape(tx("Khách", "Guest"))}</b><span>{html.escape(tx("Chưa đăng nhập", "Not logged in"))}</span></div></div></div>',
                    unsafe_allow_html=True)
        if st.button(tx("🔐 Đăng nhập / Tham gia lớp", "🔐 Log in / Join a class"), key="sb_login", type="primary"):
            auth_dialog()
        return
    dot, label = conn_state()
    status = f'<div class="acct-st"><i class="{dot}"></i><span>{html.escape(label)}</span></div>'
    if cr.is_teacher(au):
        st.markdown(f'<div class="acct"><div class="acct-top"><div class="avt">GV</div><div class="who"><b>{html.escape(tx("Giáo viên", "Teacher"))}</b>'
                    f'<span>{html.escape(tx("Quản lý lớp học", "Class management"))}</span></div></div>{status}</div>', unsafe_allow_html=True)
        st.button(tx("Quản lý lớp", "Manage classes"), key="sb_manage", on_click=go, args=(HISTORY_TAB,))
        st.button(tx("Đăng xuất", "Log out"), key="sb_out", on_click=do_logout)
        return
    prof = my_profile()
    if prof is None:
        kpi = f'<div class="acct-none">{html.escape(tx("Chưa tải được thống kê", "Statistics unavailable"))}</div>'
    elif not prof["attempts"]:
        kpi = f'<div class="acct-none">{html.escape(tx("Chưa có hoạt động học tập", "No learning activity yet"))}</div>'
    else:
        kpi = (f'<div class="acct-kpi"><div><b>{prof["finished"]}</b><span>{html.escape(tx("Bài hoàn thành", "Finished"))}</span></div>'
               f'<div><b>{prof["accuracy"]}%</b><span>{html.escape(tx("Chính xác", "Accuracy"))}</span></div></div>')
    st.markdown(f'<div class="acct"><div class="acct-top"><div class="avt">{html.escape(_initials())}</div><div class="who"><b>{html.escape(au["name"])}</b>'
                f'<span>{html.escape(tx("Lớp", "Class"))} {html.escape(au["cls"])}<em class="role">{html.escape(tx("Học sinh", "Student"))}</em></span></div></div>'
                f'{status}{kpi}</div>', unsafe_allow_html=True)
    c1, c2 = st.columns(2)
    if c1.button(tx("Hồ sơ", "Profile"), key="sb_prof"):
        profile_dialog()
    c2.button(tx("Đăng xuất", "Log out"), key="sb_out", on_click=do_logout)


_ACCT_SLOT = None
with st.sidebar:
    st.markdown(f'<div class="sb-brand"><img src="{_uri(LOGO_SVG)}"><div><b>{html.escape(APP_NAME[:4])}<i>{html.escape(APP_NAME[4:])}</i></b>'
                f'<span>Premium AI Chemistry Platform</span></div></div>', unsafe_allow_html=True)
    with st.container(key="sidenav"):
        _cur_nav = st.session_state.get("nav", HOME)
        st.session_state[_nav_key()] = _nav_disp(_cur_nav) if _cur_nav in NAV_OPTS else None
        st.radio("Điều hướng", [_nav_disp(o) for o in NAV_OPTS], index=None, key=_nav_key(), on_change=on_side,
                 label_visibility="collapsed", format_func=str)
    st.markdown(f'<div class="dna"><img src="{_img_uri("side_hex.png")}"></div>', unsafe_allow_html=True)
    _ACCT_SLOT = st.container(key="sbacct")   # điền ở cuối trang để số liệu phản ánh cả bài vừa nộp
    st.selectbox("🌐 " + {"vi": "Ngôn ngữ", "en": "Language"}.get(i18n.lang(), "Ngôn ngữ · Language"), i18n.LANGS, format_func=i18n.LANG_NAMES.get, key="lang", on_change=on_lang)
    st.session_state.setdefault("_ui_pref", "auto")
    _ui_opts = ["auto", "desktop", "phone"]
    _ui_wk = "_ui_pref_w_" + i18n.lang()      # khóa theo ngôn ngữ: đổi ngôn ngữ thì ô chọn được dựng lại, không còn giữ chữ cũ
    st.session_state[_ui_wk] = st.session_state["_ui_pref"] if st.session_state["_ui_pref"] in _ui_opts else "auto"
    st.selectbox("🖥️ " + tx("Giao diện", "Layout"), _ui_opts, key=_ui_wk,
                 on_change=lambda k=_ui_wk: st.session_state.__setitem__("_ui_pref", st.session_state[k]),
                 format_func=lambda v: {"auto": tx("Tự động", "Auto"), "desktop": tx("💻 Máy tính", "💻 Computer"), "phone": tx("📱 Điện thoại", "📱 Phone")}[v])
if _VP_CMP is not None:                                     # đo màn hình thật để chế độ "Tự động" đúng
    with st.sidebar:
        _vp_val = _VP_CMP(key="vp_detect", default=None)
    if _vp_val in ("phone", "desktop"):
        st.session_state["_vp"] = _vp_val
if _ui_mode() == "phone":                                   # giao diện điện thoại: chữ/nút to, lề gọn, áp dụng cho cả app
    st.markdown(_PHONE_CSS, unsafe_allow_html=True)
# Chế độ Điện thoại trên màn hình rộng: tự thu thanh bên lại như trên điện thoại (một lần mỗi khi chuyển chế độ); về lại Máy tính thì mở ra
components.html("""<script>(function(){const w=window.parent,d=w.document,ph=%s;
if(ph&&!w.__chemPhone){w.__chemPhone=true;if(w.innerWidth>640){setTimeout(function(){const b=d.querySelector('[data-testid="stSidebarCollapseButton"] button');if(b)b.click();},700);}}
else if(!ph&&w.__chemPhone){w.__chemPhone=false;if(w.innerWidth>640){setTimeout(function(){const b=d.querySelector('[data-testid="stExpandSidebarButton"]');if(b)b.click();},700);}}
})();</script>""" % ("true" if _ui_mode() == "phone" else "false"), height=0)

def pick_lang(code):
    st.session_state["lang"] = code


with st.popover("🌐 " + i18n.LANG_NAMES[i18n.lang()]):
    for _c in i18n.LANGS:
        st.button(i18n.LANG_NAMES[_c], key="toplang_" + _c, on_click=pick_lang, args=(_c,), type="primary" if _c == i18n.lang() else "secondary", width="stretch")

# Trên điện thoại: tự đóng thanh bên sau khi chọn một mục (mã chạy trong trang chính để không bị hủy khi làm mới)
components.html("""<script>
(function(){const w=window.parent,d=w.document;if(w.__molsnapNav)return;w.__molsnapNav=true;
const s=d.createElement('script');
s.textContent="document.addEventListener('click',function(e){if(window.innerWidth>640)return;"
+"var o=e.target.closest('[data-testid=\\"stRadioOption\\"],.st-key-aibtn');"
+"if(o&&o.closest('[data-testid=\\"stSidebar\\"]')){setTimeout(function(){"
+"var b=document.querySelector('[data-testid=\\"stSidebarCollapseButton\\"] button');if(b)b.click();},350);}},true);";
d.head.appendChild(s);})();
</script>""", height=0)

topbar()

def login_gate():
    page_banner("search", "Cần đăng nhập", "Đăng nhập để sử dụng các tab công cụ.")
    with st.container(key="panel"):
        st.warning(tx("🔒 Bạn chưa đăng nhập nên chưa thể dùng tab này. Hãy đăng nhập (hoặc tham gia lớp) để mở khóa toàn bộ các tab.",
                      "🔒 You are not logged in, so this tab is locked. Log in (or join a class) to unlock all tabs."))
        c1, c2, _ = st.columns([1.3, 1, 2])
        if c1.button(tx("🔐 Đăng nhập / Tham gia lớp", "🔐 Log in / Join a class"), key="gate_login", type="primary"):
            auth_dialog()
        c2.button(tx("🏠 Về Trang chủ", "🏠 Back to Home"), key="gate_home", on_click=go, args=(HOME,))


nav = st.session_state.nav
_tab_pages = tuple(LABELS) + (PRACTICE_TAB, TEST_TAB, HISTORY_TAB)
_dark = nav in _tab_pages and is_logged_in()
_is_home = not (nav in _tab_pages or nav in (ASSIST, "Mô phỏng liên kết"))
st.markdown("<style>" + BASE_CSS + (DARK_CSS if _dark else (HOME_CSS if _is_home else "")) + "</style>", unsafe_allow_html=True)
if nav in NAV_OPTS + [ASSIST] and nav != HOME and not is_logged_in():
    login_gate()
elif nav in _tab_pages:
    tool_header(nav)
    _steps_on = bool(_tools_meta()[nav][3])
    stp = st.empty() if _steps_on else None
    with st.container(key="panel"):
        if nav == PRACTICE_TAB:
            practice_ui()
            tab_history_ui(nav)
        elif nav == TEST_TAB:
            if cr.is_teacher(cur_auth()):
                st.markdown("#### " + tx("📝 Kết quả kiểm tra của học sinh", "📝 Students' test results"))
                teacher_results_ui(cr.TEST)
            else:
                practice_assign_ui(cr.TEST)
        elif nav == HISTORY_TAB:
            if cr.is_teacher(cur_auth()):
                teacher_ui()
            else:
                my_history_ui()
        else:
            SECTIONS[LABELS.index(nav)][3]()
            tab_history_ui(nav)
    if stp is not None:
        with stp.container():
            stepper(nav, any(st.session_state.get(k) for k in _tools_meta()[nav][4]))
elif nav == "Mô phỏng liên kết":
    page_banner("search", nav, "Quan sát mô hình tương tác.")
    with st.container(key="panel"):
        mophong.sim_ui(ask_ai, voice_text_input)
elif nav == ASSIST:
    page_banner("chat", "Trợ lý AI", "Hỏi bất cứ điều gì về hóa học, mình luôn ở đây!")
    with st.container(key="panel"):
        assistant_ui()
        tab_history_ui(ASSIST)
else:
    home_page()

# Thanh bên được điền sau cùng để thống kê gồm cả bài vừa nộp ở trang này.
_toast = st.session_state.pop("_toast", None)
if _toast:
    st.toast(_toast)
with _ACCT_SLOT:
    sidebar_account()
_flush_token_push()
