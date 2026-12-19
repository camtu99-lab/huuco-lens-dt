"""Lớp học: tài khoản học sinh (mã lớp + PIN), bài giáo viên giao, bài nộp và thống kê.

Không dùng streamlit để dễ kiểm thử. Dữ liệu nằm trong các bảng chung của history_store
(Google Sheets nếu đã cấu hình, ngược lại tệp JSON trong data/tables/).

Bảng:
  classes      ma_lop, ten_lop, tao_luc
  accounts     ma_lop, hoc_sinh, salt, pin_hash, tao_luc
  assignments  id, ma_lop, tieu_de, tao_luc, han_nop, cau_hoi_json, cho_goi_y
  submissions  id_bai, ma_lop, hoc_sinh, thoi_diem, cau, dang, chu_de, bai_lam, ket_qua, so_lan, goi_y
Mỗi câu hỏi được mô tả bằng {"k": "draw" | "name", "n": tên chất trong ngân hàng đề}, khóa câu là "draw:etanol".
"""
import base64
import hashlib
import hmac
import json
import re
import secrets
import threading
import time

import history_store as hs

CLASSES_H = ["ma_lop", "ten_lop", "tao_luc", "giao_vien"]   # giao_vien: mã định danh giáo viên tạo lớp ("*" = quản trị, rỗng = lớp cũ chưa có chủ)
ACC_H = ["ma_lop", "hoc_sinh", "salt", "pin_hash", "tao_luc"]
ASG_H = ["id", "ma_lop", "tieu_de", "tao_luc", "han_nop", "cau_hoi_json", "cho_goi_y", "dang_bai", "phan_loai", "phut"]
SUB_H = ["id_bai", "ma_lop", "hoc_sinh", "thoi_diem", "cau", "dang", "chu_de", "bai_lam", "ket_qua", "so_lan", "goi_y"]
SHEET_H = ["id_bai", "ma_lop", "cau_hinh_json"]
STARTS_H = ["id_bai", "ma_lop", "hoc_sinh", "bat_dau"]
ACT_H = ["id_bai", "stt", "ten", "mo_ta", "tu_dong", "loai", "muc_tieu", "phut", "diem_max", "trong_so", "nguong", "so_lan", "chu_de", "muc", "bat_buoc", "han"]
ATTEMPT_H = ["id_bai", "stt", "ma_lop", "hoc_sinh", "bat_dau", "nop", "giay", "diem_pct", "cau_sai_json", "muon"]   # mỗi lần nộp phiếu của một hoạt động
GRADE_H = ["id_bai", "stt", "ma_lop", "hoc_sinh", "thoi_diem", "diem_pct", "nhan_xet"]   # giáo viên chấm hoạt động nộp tệp
QUES_H = ["id_bai", "stt", "so_cau", "cau_json"]                 # câu hỏi trắc nghiệm/trả lời ngắn của một hoạt động
MAST_H = ["hoc_sinh", "ma_lop", "id_bai", "chu_de", "pct", "so_kq", "cap_nhat"]   # mức thành thạo đã lưu
ASUB_H = ["id_bai", "stt", "id_tep", "hoc_sinh"]                  # tệp học sinh nộp thuộc hoạt động nào
REVIEW_H = ["id_bai", "stt", "hoc_sinh", "id_tep", "thoi_diem", "diem_de_xuat", "json"]   # nhận xét/chấm lỗi sai sơ bộ của AI cho tệp nộp
ALINK_H = ["id_bai", "stt", "id_tep"]                           # tệp đính kèm thuộc hoạt động nào
CFG_H = ["id_bai", "tuan_tu"]                                                          # 1 = học tuần tự
LEVEL_W = {"nb": 1.0, "th": 1.5, "vd": 2.0}                                            # nhận biết / thông hiểu / vận dụng
ADONE_H = ["id_bai", "ma_lop", "hoc_sinh", "stt", "thoi_diem"]  # học sinh đã bấm xong hoạt động nào
AUTO_NONE, AUTO_SHEET, AUTO_FILE, AUTO_QUIZ = "tay", "phieu", "tep", "quiz"         # tự bấm / xong khi nộp phiếu / xong khi nộp tệp
GRACE = 120                   # giây cho phép nộp muộn sau khi hết giờ (đồng hồ trình duyệt tự nộp có thể trễ)
TCH_H = ["ten", "salt", "ma_hash", "tao_luc"]
SSUB_H = ["id_bai", "ma_lop", "hoc_sinh", "thoi_diem", "tra_loi_json", "diem", "chi_tiet_json"]
TF_POINTS = {0: 0.0, 1: 0.1, 2: 0.25, 3: 0.5, 4: 1.0}   # thang điểm đúng/sai THPT: số ý đúng -> điểm
MC_POINT = SA_POINT = 0.25
PARSER_VER = 8          # tăng khi đổi cách đọc đề/đáp án để app bỏ kết quả đã nhớ (cache) của bản cũ
TL_MAX = 10              # số câu tự luận tối đa trên một phiếu
TL_CHARS = 3000          # số chữ tối đa cho bài làm mỗi câu tự luận (tự luận không tự chấm, giáo viên chấm)
FILE_H = ["id_tep", "id_bai", "ma_lop", "hoc_sinh", "loai", "ten_tep", "mime", "kich_thuoc", "tao_luc"]
DATA_H = ["id_tep", "stt", "du_lieu_base64"]
MAX_FILE = 3_000_000          # byte; tệp nằm trong ô Google Sheets nên giữ nhỏ (đề PDF/Word tối đa 3 MB)
IMG_STORE = 1_000_000         # byte; ảnh png/jpg được nén xuống dưới mức này như trước
CHUNK = 45_000                # ký tự base64 mỗi ô (Sheets cho tối đa 50 000)
MAX_ATT = 5                   # số tệp đính kèm tối đa cho một bài giao
ALLOWED_EXT = {"pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "txt", "csv", "png", "jpg", "jpeg", "gif", "zip"}
IMG_EXT = {"png", "jpg", "jpeg"}
MAX_IMG_RAW = 20_000_000      # ảnh gốc tối đa 20 MB, sẽ được nén xuống dưới MAX_FILE
ATT, SUBF = "att", "sub"      # tệp giáo viên đính kèm / tệp học sinh nộp
HW, HW_AID = "hw", "hw"       # ảnh công thức viết tay học sinh gửi ở tab Công thức (không thuộc bài giao nào)
HW_BYTES = 350_000            # byte; mỗi ảnh viết tay được nén xuống dưới mức này (đủ rõ nét chữ, nhẹ cho Google Sheets)
HW_MAX = 40                   # số ảnh tối đa giữ cho mỗi học sinh; vượt thì xóa ảnh cũ nhất
KEYF = "key"                  # ảnh đáp án mẫu tự luận (giáo viên tải lên, học sinh không thấy); cột học_sinh lưu "tl<số câu>"
KEY_IMG_MAX = 5               # số ảnh đáp án mẫu tối đa cho mỗi câu tự luận
TOKEN_DAYS = 14
PIN_ROUNDS = 120_000
PRACTICE = "practice"        # phân loại bài giao: luyện tập (có gợi ý) / kiểm tra
TEST = "test"
TEACHER = "teacher"
STUDENT = "student"
NAME_RE = re.compile(r"^[^\W\d_](?:[\w .'\-]*[^\W_])?$", re.UNICODE)   # chữ cái (có dấu), số, khoảng trắng, . ' -


_SUBMIT_LOCK = threading.Lock()


class Denied(Exception):
    """Người dùng không có quyền với dữ liệu được yêu cầu."""


def norm_code(code):
    """Mã lớp viết hoa, bỏ khoảng trắng; rỗng nếu không hợp lệ (2-20 ký tự chữ số - _)."""
    c = re.sub(r"\s+", "", str(code or "")).upper()
    return c if re.fullmatch(r"[A-Z0-9_\-]{2,20}", c) else ""


def identity(code, name):
    """Tên dùng làm khóa lịch sử: 'An [10A1]' (hai lớp có thể trùng tên mà không lẫn)."""
    return f"{name.strip()} [{code}]"


def qkey(q):
    return f'{q["k"]}:{q["n"]}'


# ---------------- Danh tính và phân quyền ----------------
def clean_name(name):
    return re.sub(r"\s+", " ", str(name or "")).strip()[:40]


def valid_name(name):
    """Họ tên 2-40 ký tự: chữ cái (có dấu), số, khoảng trắng, dấu chấm, nháy, gạch nối."""
    n = clean_name(name)
    return len(n) >= 2 and bool(NAME_RE.match(n)) and bool(hs.slug(n))


def uid(code, name):
    """Mã định danh duy nhất của học sinh: mã lớp + tên không dấu (VD '10A1:nguyen_van_an')."""
    return f"{norm_code(code)}:{hs.slug(name)}"


def make_auth(role, code="", name=""):
    """Phiên đăng nhập. 'key' là khóa lưu lịch sử/bài nộp (cùng định dạng cũ 'Tên [LỚP]')."""
    if role == TEACHER:
        # code = mã định danh giáo viên (tid): "*" = mã chung/quản trị, "t<muối>" = giáo viên có mã riêng; name = tên giáo viên
        return {"role": TEACHER, "cls": "", "name": name or "", "uid": "teacher", "key": "", "tid": code or ""}
    return {"role": STUDENT, "cls": norm_code(code), "name": name, "uid": uid(code, name), "key": identity(norm_code(code), name)}


def is_teacher(auth):
    return bool(auth) and auth.get("role") == TEACHER


def is_student(auth):
    return bool(auth) and auth.get("role") == STUDENT and bool(auth.get("key"))


def _need_teacher(auth):
    if not is_teacher(auth):
        raise Denied("Chỉ giáo viên được thực hiện thao tác này.")


LEGACY_OPEN = False   # True khi chưa cấu hình mã chung: lớp cũ chưa có chủ ai cũng thấy và có thể nhận (tránh mất lớp)


def tid_of(who, salt):
    """Mã định danh giáo viên: '*' cho mã chung (quản trị), 't'+muối cho mã riêng."""
    return "*" if who == "*" else (f"t{salt}" if salt else "")


def is_admin(auth):
    return is_teacher(auth) and auth.get("tid") == "*"


def _owns(auth, owner):
    if not is_teacher(auth):
        return False
    if auth.get("tid") == "*":
        return True
    if owner:
        return owner == auth.get("tid")
    return LEGACY_OPEN


def _class_rows(force=False):
    out = []
    for r in hs.tbl_read("classes", CLASSES_H, force=force):
        if r and r[0]:
            out.append((r[0], r[1] if len(r) > 1 and r[1] else r[0], r[3] if len(r) > 3 else ""))
    return out


def owned_codes(auth, force=False):
    """Tập mã lớp giáo viên này được quản lý; None = quản trị (thấy tất cả)."""
    if is_admin(auth):
        return None
    return {c for c, _, o in _class_rows(force) if _owns(auth, o)}


def _need_class(auth, code):
    _need_teacher(auth)
    c = norm_code(code)
    if is_admin(auth):
        return c
    oc = owned_codes(auth)
    if c not in oc:
        raise Denied("Lớp này không thuộc tài khoản giáo viên của bạn.")
    return c


def _need_aid(auth, aid):
    """Bài giao phải thuộc lớp của giáo viên này (bài không tồn tại thì để hàm gọi tự báo lỗi)."""
    _need_teacher(auth)
    if is_admin(auth):
        return
    a = _find_asg(aid)
    if a:
        _need_class(auth, a[1])


def _class_of_name(name):
    """'Tên [12A1]' -> '12A1'; không có lớp thì ''."""
    n = (name or "").strip()
    if n.endswith("]") and " [" in n:
        return norm_code(n.rsplit(" [", 1)[1][:-1])
    return ""


def _need_who(auth, who):
    """Giáo viên chỉ đụng tới lịch sử của học sinh thuộc lớp mình."""
    _need_teacher(auth)
    if is_admin(auth):
        return
    if _class_of_name(who) not in owned_codes(auth):
        raise Denied("Học sinh này không thuộc lớp của bạn.")


def _need_own(auth, key):
    """Học sinh chỉ được đụng vào dữ liệu của chính mình; giáo viên không ghi vào hồ sơ học sinh."""
    if not is_student(auth) or hs.slug(key) != hs.slug(auth["key"]) or not key:
        raise Denied("Không có quyền với dữ liệu của học sinh khác.")


def check_teacher_code(entered, expected):
    """So sánh mã giáo viên theo thời gian không đổi; chưa cấu hình mã thì không ai là giáo viên."""
    if not expected or not entered:
        return False
    return hmac.compare_digest(str(entered).encode(), str(expected).encode())


# ---------------- Tài khoản giáo viên tự tạo (bảng teachers: tên, muối, mã băm) ----------------
TCODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"      # bỏ O/0/I/1 cho dễ đọc


def gen_teacher_code():
    """Mã giáo viên ngẫu nhiên, dễ đọc: GV-XXXXXX."""
    return "GV-" + "".join(secrets.choice(TCODE_ALPHABET) for _ in range(6))


def clean_tcode(code):
    return str(code or "").strip()


def valid_tcode(code):
    c = clean_tcode(code)
    return 6 <= len(c) <= 24 and not re.search(r"\s", c)


def _teacher_rows():
    return [r for r in hs.tbl_read("teachers", TCH_H, force=True) if len(r) >= 3 and r[1] and r[2]]


def register_teacher(name, code, code2, now, master=""):
    """Giáo viên chưa có mã tự tạo mã của mình. Trạng thái: new | bad_name | bad_tcode | mismatch | taken.
    Mã được băm (PBKDF2) rồi mới lưu, không lưu mã gốc."""
    n, c = clean_name(name), clean_tcode(code)
    if not valid_name(n):
        return "bad_name"
    if not valid_tcode(c):
        return "bad_tcode"
    if clean_tcode(code2) != c:
        return "mismatch"
    if master and check_teacher_code(c, master):
        return "taken"
    for r in _teacher_rows():
        if hmac.compare_digest(hash_pin(c, r[1]), r[2]):
            return "taken"
    salt = secrets.token_hex(8)
    hs.tbl_append("teachers", TCH_H, [n, salt, hash_pin(c, salt), now])
    return "new"


def login_teacher(code, name=None):
    """Tên giáo viên nếu mã đúng (và tên khớp khi có nhập tên; so không phân biệt hoa thường và dấu), ngược lại None."""
    c = clean_tcode(code)
    if not c:
        return None
    for r in _teacher_rows():
        if hmac.compare_digest(hash_pin(c, r[1]), r[2]):
            if name is not None and hs.slug(clean_name(name)) != hs.slug(r[0]):
                return None
            return r[0]
    return None


# ---------------- Lớp (chỉ giáo viên được tạo/xóa/liệt kê) ----------------
def _classes(force=False):
    return [(r[0], r[1] if len(r) > 1 else r[0]) for r in hs.tbl_read("classes", CLASSES_H, force=force) if r and r[0]]


def classes(auth, force=False):
    """Các lớp giáo viên này quản lý (quản trị thấy tất cả)."""
    _need_teacher(auth)
    return [(c, n) for c, n, o in _class_rows(force) if _owns(auth, o)]


def class_owners(auth, force=False):
    """{mã lớp: tên giáo viên} cho quản trị; lớp cũ chưa có chủ -> ''."""
    if not is_admin(auth):
        raise Denied("Chỉ quản trị được xem.")
    names = {tid_of(r[0], r[1][:8]): r[0] for r in _teacher_rows()}
    return {c: ("Quản trị (mã chung)" if o == "*" else names.get(o, "") if o else "") for c, _, o in _class_rows(force)}


def teacher_list(auth):
    """[(tên, tid)] các giáo viên có mã riêng (để quản trị giao lớp cũ)."""
    if not is_admin(auth):
        raise Denied("Chỉ quản trị được xem.")
    return [(r[0], tid_of(r[0], r[1][:8])) for r in _teacher_rows()]


def unowned_classes(auth, force=False):
    """Lớp cũ chưa có chủ mà người này được nhận: quản trị hoặc (khi chưa có mã chung) mọi giáo viên."""
    _need_teacher(auth)
    if not (is_admin(auth) or LEGACY_OPEN):
        return []
    return [(c, n) for c, n, o in _class_rows(force) if not o]


def assign_class_owner(auth, code, tid=None):
    """Giao lớp cũ (chưa có chủ) cho giáo viên: quản trị giao cho bất kỳ ai; giáo viên thường chỉ nhận cho mình khi chưa có mã chung."""
    _need_teacher(auth)
    c = norm_code(code)
    if is_admin(auth):
        target = tid or "*"
    elif LEGACY_OPEN:
        target = auth.get("tid") or ""
    else:
        raise Denied("Chỉ quản trị được giao lớp.")
    rows = hs.tbl_read("classes", CLASSES_H, force=True)
    hit = False
    for r in rows:
        if r and r[0] == c and (is_admin(auth) or not (r[3] if len(r) > 3 else "")):
            r[:] = (r + [""] * 4)[:3] + [target]
            hit = True
    if hit:
        hs.tbl_write("classes", CLASSES_H, rows)
    return hit


def class_exists(code, force=False):
    """Kiểm tra mã lớp có tồn tại (dùng cho đăng nhập, không lộ danh sách lớp)."""
    c = norm_code(code)
    return bool(c) and any(x[0] == c for x in _classes(force))


def create_class(auth, code, name, now):
    _need_teacher(auth)
    c = norm_code(code)
    if not c or class_exists(c, force=True):
        return False
    hs.tbl_append("classes", CLASSES_H, [c, (name or c).strip(), now, auth.get("tid") or ""])
    return True


def delete_class(auth, code):
    """Xóa lớp cùng tài khoản, bài giao và bài nộp của lớp."""
    c = _need_class(auth, code)
    _purge_files(lambda r: r[2] == c)
    for name, head, col in (("classes", CLASSES_H, 0), ("accounts", ACC_H, 0), ("assignments", ASG_H, 1), ("submissions", SUB_H, 1),
                            ("sheets", SHEET_H, 1), ("sheetsubs", SSUB_H, 1), ("starts", STARTS_H, 1)):
        rows = hs.tbl_read(name, head, force=True)
        keep = [r for r in rows if (r + [""] * 3)[col] != c]
        if len(keep) != len(rows):
            hs.tbl_write(name, head, keep)


# ---------------- Tài khoản học sinh ----------------
def hash_pin(pin, salt):
    return hashlib.pbkdf2_hmac("sha256", str(pin).encode("utf-8"), salt.encode("utf-8"), PIN_ROUNDS).hex()


def _find_account(c, name):
    sl = hs.slug(name)
    for r in hs.tbl_read("accounts", ACC_H, force=True):
        if len(r) >= 4 and r[0] == c and hs.slug(r[1]) == sl:
            return r
    return None


def _check_input(code, name, pin):
    """Kiểm tra dữ liệu nhập. Trả về (trạng thái lỗi hoặc '', mã lớp chuẩn, tên chuẩn, pin)."""
    c, n, p = norm_code(code), clean_name(name), str(pin or "").strip()
    if not c:
        return "bad_code", c, n, p
    if not valid_name(n):
        return "bad_name", c, n, p
    if len(p) < 4 or len(p) > 12:
        return "bad_pin", c, n, p
    return "", c, n, p


def login(code, name, pin):
    """Đăng nhập lại. Trả về (trạng thái, tên chuẩn). Trạng thái: ok | wrong | no_account | no_class | bad_code | bad_name | bad_pin.
    Không bao giờ tạo tài khoản mới."""
    err, c, n, p = _check_input(code, name, pin)
    if err:
        return err, n
    if not class_exists(c, force=True):
        return "no_class", n
    r = _find_account(c, n)
    if not r:
        return "no_account", n
    return ("ok" if hmac.compare_digest(hash_pin(p, r[2]), r[3]) else "wrong"), r[1]


def register(code, name, pin, pin2, now):
    """Đăng ký lần đầu. Trạng thái: new | exists | mismatch | no_class | bad_code | bad_name | bad_pin.
    Một tên (không phân biệt hoa/thường/dấu) chỉ có một tài khoản trong lớp."""
    err, c, n, p = _check_input(code, name, pin)
    if err:
        return err, n
    if str(pin2 or "").strip() != p:
        return "mismatch", n
    if not class_exists(c, force=True):
        return "no_class", n
    old = _find_account(c, n)
    if old:
        return "exists", old[1]
    salt = secrets.token_hex(8)
    hs.tbl_append("accounts", ACC_H, [c, n, salt, hash_pin(p, salt), now])
    # Hai máy đăng ký cùng lúc: chỉ giữ dòng đến trước.
    sl = hs.slug(n)
    same = [r for r in hs.tbl_read("accounts", ACC_H, force=True) if len(r) >= 4 and r[0] == c and hs.slug(r[1]) == sl]
    if len(same) > 1 and same[0][2] != salt:
        rows = hs.tbl_read("accounts", ACC_H, force=True)
        hs.tbl_write("accounts", ACC_H, [r for r in rows if not (len(r) >= 4 and r[0] == c and r[2] == salt)])
        return "exists", same[0][1]
    return "new", n


def change_pin(auth, old_pin, new_pin, new_pin2):
    """Học sinh tự đổi PIN của mình. Trả về ok | wrong | bad_pin | mismatch."""
    if not is_student(auth):
        raise Denied("Cần đăng nhập học sinh.")
    new_pin = str(new_pin or "").strip()
    if len(new_pin) < 4 or len(new_pin) > 12:
        return "bad_pin"
    if str(new_pin2 or "").strip() != new_pin:
        return "mismatch"
    rows = hs.tbl_read("accounts", ACC_H, force=True)
    sl = hs.slug(auth["name"])
    for i, r in enumerate(rows):
        if len(r) >= 4 and r[0] == auth["cls"] and hs.slug(r[1]) == sl:
            if not hmac.compare_digest(hash_pin(str(old_pin or "").strip(), r[2]), r[3]):
                return "wrong"
            salt = secrets.token_hex(8)
            rows[i] = [r[0], r[1], salt, hash_pin(new_pin, salt)] + list(r[4:])
            hs.tbl_write("accounts", ACC_H, rows)
            return "ok"
    return "wrong"


def students(auth, code):
    c = _need_class(auth, code)
    return sorted({r[1] for r in hs.tbl_read("accounts", ACC_H) if len(r) > 1 and r[0] == c}, key=str.lower)


def reset_pin(auth, code, name):
    """Xóa tài khoản để học sinh đăng ký lại với PIN mới (lịch sử và bài nộp vẫn giữ)."""
    c, sl = _need_class(auth, code), hs.slug(name)
    rows = hs.tbl_read("accounts", ACC_H, force=True)
    keep = [r for r in rows if not (len(r) > 1 and r[0] == c and hs.slug(r[1]) == sl)]
    if len(keep) != len(rows):
        hs.tbl_write("accounts", ACC_H, keep)
        return True
    return False


# ---------------- Mã đăng nhập tự động (giữ đăng nhập khi tải lại trang) ----------------
def _salt_of(code, name):
    sl = hs.slug(name)
    for r in hs.tbl_read("accounts", ACC_H):
        if len(r) >= 4 and r[0] == code and hs.slug(r[1]) == sl:
            return r[2][:8]
    return ""


def make_token(key, code, name, ts=None):
    """Mã ký (không chứa PIN) gắn với muối của tài khoản: đổi hoặc đặt lại PIN thì mã cũ hết hiệu lực."""
    payload = f"{code}|{name}|{int(ts or time.time())}|{_salt_of(code, name)}"
    sig = hmac.new(str(key).encode(), payload.encode(), hashlib.sha256).hexdigest()[:24]
    return base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=") + "." + sig


def verify_token(key, token, now=None):
    """Trả về (mã lớp, tên) nếu mã hợp lệ, chưa quá hạn và tài khoản (cùng PIN) còn nguyên; ngược lại None."""
    try:
        b, sig = str(token).split(".", 1)
        payload = base64.urlsafe_b64decode(b + "=" * (-len(b) % 4)).decode()
        good = hmac.new(str(key).encode(), payload.encode(), hashlib.sha256).hexdigest()[:24]
        code, name, ts, salt = payload.split("|")
        if not hmac.compare_digest(sig, good) or (now or time.time()) - int(ts) > TOKEN_DAYS * 86400:
            return None
        if salt and salt == _salt_of(code, name):
            return code, name
    except Exception:
        pass
    return None


# ---------------- Bài giao ----------------
def create_assignment(auth, code, title, questions, due, hints, now, kind="", cat=PRACTICE, minutes=0):
    _need_class(auth, code)
    aid = secrets.token_hex(4)
    hs.tbl_append("assignments", ASG_H, [aid, norm_code(code), title.strip()[:100], now, due or "",
                                         json.dumps(questions, ensure_ascii=False), "1" if hints else "0", clean_name(kind)[:40] if kind else "", TEST if cat == TEST else PRACTICE, str(max(0, min(int(minutes or 0), 300)))])
    return aid


def assignments(auth, code):
    """Bài giao của lớp, mới nhất trước. Giáo viên xem mọi lớp, học sinh chỉ xem lớp của mình."""
    if is_teacher(auth):
        _need_class(auth, code)
    elif not (is_student(auth) and auth["cls"] == norm_code(code)):
        raise Denied("Không có quyền xem bài giao của lớp này.")
    out = []
    for r in hs.tbl_read("assignments", ASG_H):
        if len(r) >= 7 and r[1] == norm_code(code):
            try:
                qs = json.loads(r[5])
            except ValueError:
                qs = []
            out.append({"id": r[0], "code": r[1], "title": r[2], "created": r[3], "due": r[4], "questions": qs, "hints": r[6] == "1", "kind": r[7] if len(r) > 7 else "", "cat": TEST if len(r) > 8 and r[8] == TEST else PRACTICE,
                    "mins": int(r[9]) if len(r) > 9 and str(r[9]).isdigit() else 0})
    return sorted(out, key=lambda a: a["created"], reverse=True)


def guess_minutes(title):
    """Đoán số phút từ tên bài, ví dụ 'kt 15p', 'Kiểm tra 45 phút' -> 15, 45. Không thấy thì 0."""
    m = re.search(r"(?<!\d)(\d{1,3})\s*(?:phút|phut|min|ph|p)(?![A-Za-zÀ-ỹ])", str(title or ""), re.I)
    v = int(m.group(1)) if m else 0
    return v if 1 <= v <= 300 else 0


def set_assignment_minutes(auth, aid, minutes):
    """Giáo viên đặt/sửa thời gian làm bài (phút) của bài đã giao; 0 = không giới hạn."""
    _need_teacher(auth)
    _need_aid(auth, aid)
    m = str(max(0, min(int(minutes or 0), 300)))
    rows = hs.tbl_read("assignments", ASG_H, force=True)
    hit = False
    for r in rows:
        if r and r[0] == aid:
            r += [""] * (len(ASG_H) - len(r))
            r[9] = m
            hit = True
    if not hit:
        raise Denied("Không tìm thấy bài giao.")
    hs.tbl_write("assignments", ASG_H, rows)
    return int(m)


def delete_assignment(auth, aid):
    _need_teacher(auth)
    _need_aid(auth, aid)
    _purge_files(lambda r: r[1] == aid)
    for name, head, col in (("assignments", ASG_H, 0), ("submissions", SUB_H, 0), ("sheets", SHEET_H, 0), ("sheetsubs", SSUB_H, 0), ("starts", STARTS_H, 0), ("activities", ACT_H, 0), ("activity_done", ADONE_H, 0), ("activity_grades", GRADE_H, 0), ("lesson_cfg", CFG_H, 0), ("activity_attempts", ATTEMPT_H, 0), ("activity_subs", ASUB_H, 0), ("activity_reviews", REVIEW_H, 0), ("activity_questions", QUES_H, 0), ("activity_files", ALINK_H, 0), ("knowledge_mastery", MAST_H, 2)):
        rows = hs.tbl_read(name, head, force=True)
        keep = [r for r in rows if (r + [""])[col] != aid]
        if len(keep) != len(rows):
            hs.tbl_write(name, head, keep)
    delete_opts(aid)


# ---------------- Hoạt động trong bài giao, tiến độ và mức độ thành thạo ----------------
def _f(x, d):
    try:
        return float(x)
    except (TypeError, ValueError):
        return d


def set_activities(auth, aid, acts):
    """Giáo viên đặt danh sách hoạt động (thứ tự theo vị trí). Mỗi hoạt động: name, desc, auto, type, goal, mins, max, weight, pass_pct, tries, topic, level, req."""
    _need_teacher(auth)
    _need_aid(auth, aid)
    if not _find_asg(aid):
        raise Denied("Không tìm thấy bài giao.")
    keep = [r for r in hs.tbl_read("activities", ACT_H, force=True) if (r + [""])[0] != aid]
    n = 0
    for a in acts or []:
        name = clean_name(str(a.get("name", "")))[:80]
        if not name:
            continue
        n += 1
        auto = a.get("auto") if a.get("auto") in (AUTO_SHEET, AUTO_FILE, AUTO_QUIZ) else AUTO_NONE
        lv = a.get("level") if a.get("level") in LEVEL_W else "th"
        keep.append([aid, n, name, str(a.get("desc", "")).strip()[:300], auto, str(a.get("type", ""))[:30], str(a.get("goal", ""))[:200],
                     max(0, min(int(_f(a.get("mins"), 0)), 600)), max(0.0, _f(a.get("max"), 10)), max(0.0, _f(a.get("weight"), 1)),
                     max(0.0, min(_f(a.get("pass_pct"), 50), 100)), max(0, int(_f(a.get("tries"), 0))), str(a.get("topic", ""))[:60], lv, "0" if a.get("req") is False else "1", str(a.get("due") or "")[:10]])
    hs.tbl_write("activities", ACT_H, keep)
    return n


def activities(auth, aid, force=False):
    asg = _find_asg(aid)
    if not asg or not (is_teacher(auth) or (is_student(auth) and auth["cls"] == asg[1])):
        raise Denied("Không có quyền xem hoạt động của bài này.")
    out = []
    for r in hs.tbl_read("activities", ACT_H, force=force):
        r = r + [""] * (len(ACT_H) - len(r))
        if r[0] == aid and r[1].isdigit():
            out.append({"n": int(r[1]), "name": r[2], "desc": r[3], "auto": r[4] or AUTO_NONE, "type": r[5], "goal": r[6], "mins": int(_f(r[7], 0)),
                        "max": _f(r[8], 10), "weight": _f(r[9], 1), "pass_pct": _f(r[10], 50), "tries": int(_f(r[11], 0)), "topic": r[12],
                        "level": r[13] if r[13] in LEVEL_W else "th", "req": r[14] != "0", "due": r[15]})
    return sorted(out, key=lambda x: x["n"])


def set_sequential(auth, aid, on):
    _need_teacher(auth)
    _need_aid(auth, aid)
    rows = [r for r in hs.tbl_read("lesson_cfg", CFG_H, force=True) if (r + [""])[0] != aid] + [[aid, "1" if on else "0"]]
    hs.tbl_write("lesson_cfg", CFG_H, rows)


def is_sequential(aid):
    return any((r + [""])[0] == aid and (r + ["", ""])[1] == "1" for r in hs.tbl_read("lesson_cfg", CFG_H))


def mark_activity(auth, aid, n, done=True, now=""):
    """Học sinh bấm xong / bỏ xong hoạt động loại tự bấm của chính mình (chỉ nhận hoạt động có tu_dong = tay)."""
    if not is_student(auth):
        raise Denied("Cần đăng nhập học sinh.")
    asg = _find_asg(aid)
    act = next((x for x in activities(auth, aid) if x["n"] == n), None) if asg else None
    if not act or asg[1] != auth["cls"] or act["auto"] != AUTO_NONE:
        raise Denied("Không thể tự đánh dấu hoạt động này.")
    rows = hs.tbl_read("activity_done", ADONE_H, force=True)
    mine = lambda r: (r + [""] * 5)[0] == aid and hs.slug((r + [""] * 5)[2]) == hs.slug(auth["key"]) and (r + [""] * 5)[3] == str(n)
    has = any(mine(r) for r in rows)
    if done and not has:
        hs.tbl_append("activity_done", ADONE_H, [aid, auth["cls"], auth["key"], str(n), now])
    elif not done and has:
        hs.tbl_write("activity_done", ADONE_H, [r for r in rows if not mine(r)])


def grade_activity(auth, aid, n, student, pct, note, now):
    """Giáo viên chấm (0-100%) bài nộp tệp của một học sinh; chấm lại thì ghi đè."""
    _need_teacher(auth)
    _need_aid(auth, aid)
    asg = _find_asg(aid)
    if not asg:
        raise Denied("Không tìm thấy bài giao.")
    rows = [r for r in hs.tbl_read("activity_grades", GRADE_H, force=True) if not ((r + [""] * 7)[0] == aid and (r + [""] * 7)[1] == str(n) and hs.slug((r + [""] * 7)[3]) == hs.slug(student))]
    rows.append([aid, n, asg[1], student, now, max(0, min(float(pct), 100)), str(note)[:200]])
    hs.tbl_write("activity_grades", GRADE_H, rows)


def activity_states(auth, aid, force=False):
    """(hoạt động, {học sinh(slug): {n: {'st','pct','tries'}}}). st: chua | dang | da_nop | cho | xong | lai.
    Tính từ dữ liệu thật: phiếu trả lời đã chấm, tệp đã nộp, điểm giáo viên chấm, hoặc học sinh tự bấm (loại 'tay').
    Mở tài liệu hay bấm vào hoạt động không làm thành hoàn thành."""
    acts = activities(auth, aid, force=force)
    mine = lambda k: is_teacher(auth) or hs.slug(k) == hs.slug(auth["key"])
    manual, grades, sheet, files = {}, {}, {}, set()
    for r in hs.tbl_read("activity_done", ADONE_H, force=force):
        r = r + [""] * 5
        if r[0] == aid and r[3].isdigit() and mine(r[2]):
            manual.setdefault(hs.slug(r[2]), set()).add(int(r[3]))
    for r in hs.tbl_read("activity_grades", GRADE_H, force=force):
        r = r + [""] * 7
        if r[0] == aid and r[1].isdigit() and mine(r[3]):
            grades[(hs.slug(r[3]), int(r[1]))] = _f(r[5], 0)
    if any(a["auto"] == AUTO_SHEET for a in acts):
        for x in sorted(sheet_results(auth, aid, force=force), key=lambda x: x["ts"]):
            sheet.setdefault(hs.slug(x["student"]), []).append(100 * x["score"] / x["max"] if x["max"] else 0)
    if any(a["auto"] == AUTO_FILE for a in acts):
        subs = {(r + [""] * 4)[2]: int(r[1]) for r in hs.tbl_read("activity_subs", ASUB_H, force=force) if (r + [""] * 4)[0] == aid and r[1].isdigit()}
        first = next(x["n"] for x in acts if x["auto"] == AUTO_FILE)      # tệp nộp từ trước (chưa gắn hoạt động) tính cho hoạt động nộp tệp đầu tiên
        files = {(hs.slug(m["student"]), subs.get(m["id"], first)) for m in list_files(auth, aid, kind=SUBF, force=force)}
    quiz = {}
    if any(a["auto"] == AUTO_QUIZ for a in acts):
        for r in hs.tbl_read("activity_attempts", ATTEMPT_H, force=force):
            r = r + [""] * (10 - len(r))
            if r[0] == aid and r[1].isdigit() and mine(r[3]):
                quiz.setdefault((hs.slug(r[3]), int(r[1])), []).append(_f(r[7], 0))
    who = set(manual) | {k for k, _ in grades} | set(sheet) | {k for k, _ in files} | {k for k, _ in quiz}
    out = {}
    for k in who:
        out[k] = {}
        for a in acts:
            n, cell = a["n"], {"st": "chua", "pct": None, "tries": 0}
            if a["auto"] == AUTO_NONE and n in manual.get(k, set()):
                cell["st"] = "xong"
            elif a["auto"] == AUTO_SHEET and sheet.get(k):
                sc = sheet[k]
                cell.update(pct=max(sc), tries=len(sc), st="xong" if max(sc) >= a["pass_pct"] else "lai")
            elif a["auto"] == AUTO_QUIZ and quiz.get((k, n)):
                sc = quiz[(k, n)]
                cell.update(pct=max(sc), tries=len(sc), st="xong" if max(sc) >= a["pass_pct"] else "lai")
            elif a["auto"] == AUTO_FILE and (k, n) in files:
                g = grades.get((k, n))
                cell.update(pct=g, tries=1, st="cho" if g is None else "xong" if g >= a["pass_pct"] else "lai")
            out[k][n] = cell
    return acts, out


def progress_pct(acts, cells):
    """Tiến độ (%) = tổng trọng số hoạt động bắt buộc đã hoàn thành / tổng trọng số hoạt động bắt buộc x 100. None nếu không có hoạt động bắt buộc."""
    req = [a for a in acts if a["req"]]
    tot = sum(a["weight"] for a in req)
    if not req or tot <= 0:
        return None
    return round(100 * sum(a["weight"] for a in req if (cells.get(a["n"]) or {}).get("st") == "xong") / tot)


def mastery(acts, cells, min_n=2):
    """Mức độ thành thạo theo chủ đề: trung bình có trọng số của % điểm các hoạt động đã chấm.
    Trọng số = độ khó (nhận biết 1, thông hiểu 1.5, vận dụng 2) x 0.7^k (k = số hoạt động mới hơn: lần gần nhất nặng nhất).
    Chủ đề có ít hơn min_n kết quả đã chấm thì chưa kết luận (None). Trả về ({chủ đề: {'pct','n'}}, tổng thể hoặc None)."""
    by = {}
    for a in acts:
        c = cells.get(a["n"]) or {}
        if a["topic"] and c.get("pct") is not None:
            by.setdefault(a["topic"], []).append((a["n"], c["pct"], LEVEL_W[a["level"]]))
    res = {}
    for t, items in by.items():
        items.sort()
        ws = [(w * 0.7 ** (len(items) - 1 - i), p) for i, (_, p, w) in enumerate(items)]
        res[t] = {"pct": round(sum(w * p for w, p in ws) / sum(w for w, _ in ws)) if len(items) >= min_n else None, "n": len(items)}
    ok = [v for v in res.values() if v["pct"] is not None]
    return res, (round(sum(v["pct"] * v["n"] for v in ok) / sum(v["n"] for v in ok)) if ok else None)


def recommend(acts, cells, sequential=False, low=60):
    """Gợi ý có giải thích, dựa trên dữ liệu: ưu tiên làm lại hoạt động cần làm lại / chủ đề yếu, rồi hoạt động bắt buộc kế tiếp."""
    out, m = [], mastery(acts, cells)[0]
    for a in acts:
        if (cells.get(a["n"]) or {}).get("st") == "lai":
            out.append(f"Làm lại \"{a['name']}\": điểm {cells[a['n']]['pct']:.0f}% chưa đạt ngưỡng {a['pass_pct']:.0f}%.")
    for t, v in sorted(m.items(), key=lambda x: (x[1]["pct"] is None, x[1]["pct"] or 0)):
        if v["pct"] is not None and v["pct"] < low:
            out.append(f"Củng cố chủ đề \"{t}\": thành thạo {v['pct']}% (< {low}%) qua {v['n']} hoạt động đã chấm.")
    nxt = next((a for a in acts if a["req"] and (cells.get(a["n"]) or {}).get("st", "chua") in ("chua", "dang")), None)
    if nxt:
        out.append(f"Hoạt động tiếp theo: \"{nxt['name']}\"" + (" (học tuần tự: làm theo thứ tự)." if sequential else "."))
    return out


def next_activity(acts, cells):
    return next((a for a in acts if (cells.get(a["n"]) or {}).get("st", "chua") not in ("xong", "cho", "da_nop")), None)


def overview(acts, states, keys, due="", today=""):
    """Bảng giáo viên: mỗi học sinh một dòng với tiến độ, thành thạo và ô từng hoạt động (xong / dang / chua / qua_han)."""
    rows = []
    for k in keys:
        cells = states.get(hs.slug(k), {})
        cs, started = {}, False
        for a in acts:
            st = (cells.get(a["n"]) or {}).get("st", "chua")
            started = started or st != "chua"
            cs[a["n"]] = "xong" if st == "xong" else "qua_han" if (a.get("due") or due) and today > (a.get("due") or due) else "chua" if st == "chua" else "dang"
        p = progress_pct(acts, cells) or 0
        rows.append({"key": k, "cells": cs, "progress": p, "mastery": mastery(acts, cells)[1], "state": "xong" if p == 100 else "dang" if started else "chua"})
    return rows

# ---------------- Tệp đính kèm & tệp nộp ----------------
def _pad(r, n=9):
    return r + [""] * (n - len(r))


def safe_name(name):
    n = re.sub(r"[\\/:*?\"<>|\x00-\x1f]+", "_", (name or "").strip()).strip(". ")
    return n[-80:] or "tep"


def ext_of(name):
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def size_limit(name):
    """Dung lượng tối đa của tệp được chọn (ảnh được phép lớn hơn vì sẽ tự nén)."""
    return MAX_IMG_RAW if ext_of(name) in IMG_EXT else MAX_FILE


def shrink_image(name, data, target=None):
    """Nén ảnh png/jpg lớn xuống dưới MAX_FILE: xoay đúng chiều, thu nhỏ dần, lưu JPEG. Trả về (tên, dữ liệu, mime)."""
    from io import BytesIO
    from PIL import Image, ImageOps
    try:
        im = ImageOps.exif_transpose(Image.open(BytesIO(data)))
        im.load()
    except Exception:
        raise Denied("Không đọc được ảnh này.")
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        bg = Image.new("RGB", im.size, "white")
        bg.paste(im, mask=im.split()[-1])
        im = bg
    else:
        im = im.convert("RGB")
    target = target or int(IMG_STORE * 0.9)
    side = 2000
    while True:
        w = im.copy()
        w.thumbnail((side, side))
        for q in (85, 75, 65, 55, 45):
            buf = BytesIO()
            w.save(buf, "JPEG", quality=q, optimize=True)
            if buf.tell() <= target:
                return name.rsplit(".", 1)[0] + ".jpg", buf.getvalue(), "image/jpeg"
        side = int(side * 0.75)
        if side < 400:
            raise Denied("Không nén được ảnh xuống đủ nhỏ.")


def _file_meta(r):
    r = _pad(r)
    try:
        size = int(r[7])
    except ValueError:
        size = 0
    return {"id": r[0], "aid": r[1], "code": r[2], "student": r[3], "kind": r[4], "name": r[5], "mime": r[6], "size": size, "ts": r[8]}


def _can_see(auth, m):
    if is_teacher(auth):
        return True
    if not is_student(auth) or m["code"] != auth["cls"] or m["kind"] == KEYF:
        return False
    return m["kind"] == ATT or hs.slug(m["student"]) == hs.slug(auth["key"])


def add_file(auth, aid, kind, name, mime, data, now, student=None):
    """Giáo viên đính kèm đề (kind=att) hoặc học sinh nộp bài làm (kind=sub). Trả về id tệp."""
    if kind == ATT:
        _need_aid(auth, aid)
        asg = next((a for a in _all_asg() if a[0] == aid), None)
        code, who = (asg[1] if asg else ""), ""
        if not asg:
            raise Denied("Không tìm thấy bài giao.")
        if sum(1 for r in hs.tbl_read("files", FILE_H, force=True) if _pad(r)[1] == aid and _pad(r)[4] == ATT) >= MAX_ATT:
            raise Denied(f"Mỗi bài chỉ đính kèm tối đa {MAX_ATT} tệp.")
    elif kind == KEYF:
        _need_aid(auth, aid)
        asg = next((a for a in _all_asg() if a[0] == aid), None)
        if not asg:
            raise Denied("Không tìm thấy bài giao.")
        code, who = asg[1], (student or "")
        if not re.fullmatch(r"tl\d{1,2}", who):
            raise Denied("Thiếu số câu tự luận cho ảnh đáp án.")
        if ext_of(name) not in IMG_EXT:
            raise Denied("Ảnh đáp án chỉ nhận png, jpg, jpeg.")
        if sum(1 for r in hs.tbl_read("files", FILE_H, force=True) if _pad(r)[1] == aid and _pad(r)[4] == KEYF and _pad(r)[3] == who) >= KEY_IMG_MAX:
            raise Denied(f"Mỗi câu chỉ đính kèm tối đa {KEY_IMG_MAX} ảnh đáp án.")
    elif kind == SUBF:
        if not is_student(auth):
            raise Denied("Cần đăng nhập học sinh để nộp tệp.")
        asg = next((a for a in _all_asg() if a[0] == aid and a[1] == auth["cls"]), None)
        if not asg:
            raise Denied("Không tìm thấy bài giao của lớp em.")
        code, who = auth["cls"], auth["key"]
    else:
        raise Denied("Loại tệp không hợp lệ.")
    name = safe_name(name)
    if name.rsplit(".", 1)[-1].lower() not in ALLOWED_EXT or "." not in name:
        raise Denied("Chỉ nhận tệp: " + ", ".join(sorted(ALLOWED_EXT)) + ".")
    if not data:
        raise Denied("Tệp rỗng.")
    if len(data) > size_limit(name):
        raise Denied(f"Tệp quá lớn (tối đa {size_limit(name) // 1_000_000 if ext_of(name) in IMG_EXT else MAX_FILE // 1000} {'MB' if ext_of(name) in IMG_EXT else 'KB'}).")
    if ext_of(name) in IMG_EXT and len(data) > IMG_STORE // 2:
        name, data, mime = shrink_image(name, data)
    fid = secrets.token_hex(5)
    b64 = base64.b64encode(data).decode("ascii")
    chunks = [[fid, i, b64[o:o + CHUNK]] for i, o in enumerate(range(0, len(b64), CHUNK))]
    hs.tbl_append_many("filedata", DATA_H, chunks)
    hs.tbl_append("files", FILE_H, [fid, aid, code, who, kind, name, mime or "application/octet-stream", len(data), now])
    return fid


def _all_asg():
    return [_pad(r, 7) for r in hs.tbl_read("assignments", ASG_H)]


def list_files(auth, aid, kind=None, student=None, force=False):
    """Tệp của một bài giao mà người gọi được phép thấy (học sinh chỉ thấy đề của lớp và tệp nộp của mình)."""
    if not (is_teacher(auth) or is_student(auth)):
        raise Denied("Cần đăng nhập.")
    out = [_file_meta(r) for r in hs.tbl_read("files", FILE_H, force=force) if _pad(r)[1] == aid]
    out = [m for m in out if _can_see(auth, m) and (kind is None or m["kind"] == kind)
           and (student is None or hs.slug(m["student"]) == hs.slug(student))]
    return sorted(out, key=lambda m: m["ts"])


def read_file(auth, fid):
    """(meta, bytes) của tệp nếu được phép, ngược lại Denied/None."""
    meta = next((_file_meta(r) for r in hs.tbl_read("files", FILE_H, force=True) if _pad(r)[0] == fid), None)
    if not meta or not _can_see(auth, meta):
        raise Denied("Không có quyền tải tệp này.")
    parts = sorted(((int(r[1]), r[2]) for r in hs.tbl_read("filedata", DATA_H, force=True) if len(r) >= 3 and r[0] == fid))
    return meta, base64.b64decode("".join(p for _, p in parts))


def read_files_bulk(auth, metas):
    """{id tệp: bytes} cho nhiều tệp, chỉ đọc bảng dữ liệu MỘT lần (nhanh hơn gọi read_file từng tệp). Chỉ giáo viên."""
    _need_teacher(auth)
    want = {m["id"] for m in metas if _can_see(auth, m)}
    parts = {}
    for r in hs.tbl_read("filedata", DATA_H, force=True):
        if len(r) >= 3 and r[0] in want:
            parts.setdefault(r[0], []).append((int(r[1]), r[2]))
    return {fid: base64.b64decode("".join(p for _, p in sorted(v))) for fid, v in parts.items()}


def delete_file(auth, fid):
    meta = next((_file_meta(r) for r in hs.tbl_read("files", FILE_H, force=True) if _pad(r)[0] == fid), None)
    if not meta:
        return
    if not (is_teacher(auth) or (meta["kind"] == SUBF and is_student(auth) and hs.slug(meta["student"]) == hs.slug(auth["key"]) and meta["code"] == auth["cls"])):
        raise Denied("Không có quyền xóa tệp này.")
    _purge_files(lambda r: r[0] == fid)


def _purge_files(pred):
    """Xóa các tệp (và mảnh dữ liệu) có dòng metadata thỏa pred."""
    rows = hs.tbl_read("files", FILE_H, force=True)
    gone = {_pad(r)[0] for r in rows if pred(_pad(r))}
    if not gone:
        return
    hs.tbl_write("files", FILE_H, [r for r in rows if _pad(r)[0] not in gone])
    data = hs.tbl_read("filedata", DATA_H, force=True)
    hs.tbl_write("filedata", DATA_H, [r for r in data if (r + [""])[0] not in gone])


# ---------------- Ảnh công thức viết tay của học sinh ----------------
def add_hw_photo(auth, data, now, label=""):
    """Học sinh lưu ảnh công thức viết tay vừa gửi phân tích. Nén dưới HW_BYTES, giữ tối đa HW_MAX ảnh mới nhất. Trả về id tệp."""
    if not is_student(auth):
        raise Denied("Cần đăng nhập học sinh để lưu ảnh.")
    if not data:
        raise Denied("Ảnh rỗng.")
    if len(data) > MAX_IMG_RAW:
        raise Denied("Ảnh quá lớn.")
    stamp = re.sub(r"\D", "", now)[:12] or "anh"
    name, data, mime = shrink_image(f"ctpt_{stamp}.jpg", data, target=HW_BYTES)
    name = safe_name((name.rsplit(".", 1)[0] + "__" + (label or "")).strip("_")[:60] + ".jpg") if label else name
    who = auth["key"]
    mine = sorted((m for m in (_file_meta(r) for r in hs.tbl_read("files", FILE_H, force=True))
                   if m["kind"] == HW and hs.slug(m["student"]) == hs.slug(who) and m["code"] == auth["cls"]), key=lambda m: m["ts"])
    if len(mine) >= HW_MAX:
        old = {m["id"] for m in mine[:len(mine) - HW_MAX + 1]}
        _purge_files(lambda r: r[0] in old)
    fid = secrets.token_hex(5)
    b64 = base64.b64encode(data).decode("ascii")
    hs.tbl_append_many("filedata", DATA_H, [[fid, i, b64[o:o + CHUNK]] for i, o in enumerate(range(0, len(b64), CHUNK))])
    hs.tbl_append("files", FILE_H, [fid, HW_AID, auth["cls"], who, HW, name, mime, len(data), now])
    return fid


def list_hw_photos(auth, who=None, force=False):
    """Danh sách ảnh viết tay (mới nhất trước). Học sinh chỉ thấy ảnh của mình; giáo viên chỉ định học sinh `who`."""
    if is_teacher(auth):
        _need_who(auth, who)
    elif is_student(auth):
        who = auth["key"]
    else:
        raise Denied("Cần đăng nhập.")
    out = list_files(auth, HW_AID, kind=HW, student=who, force=force)
    return sorted(out, key=lambda m: m["ts"], reverse=True)


def read_hw_photo(auth, fid):
    """(meta, bytes) của một ảnh viết tay nếu được phép xem."""
    meta, data = read_file(auth, fid)
    if meta["kind"] != HW:
        raise Denied("Không phải ảnh công thức viết tay.")
    if is_teacher(auth):
        _need_who(auth, meta["student"])
    return meta, data


def delete_hw_photo(auth, fid):
    """Chỉ giáo viên xóa ảnh (giống lịch sử tra cứu: học sinh không tự xóa)."""
    _need_teacher(auth)
    meta = next((_file_meta(r) for r in hs.tbl_read("files", FILE_H, force=True) if _pad(r)[0] == fid), None)
    if meta and meta["kind"] == HW:
        _need_who(auth, meta["student"])
        _purge_files(lambda r: r[0] == fid)


# ---------------- Phiếu trả lời (trắc nghiệm / đúng-sai / trả lời ngắn) ----------------
def docx_text(data):
    """Lấy chữ từ .docx (không cần thư viện ngoài), mỗi đoạn một dòng."""
    import zipfile
    from io import BytesIO
    try:
        xml = zipfile.ZipFile(BytesIO(data)).read("word/document.xml").decode("utf-8", "ignore")
    except Exception:
        return ""
    xml = re.sub(r"<wp:(posOffset|align|pctPosHOffset|pctPosVOffset|pctWidth|pctHeight)>[^<]*</wp:\1>", "", xml)   # toạ độ hình vẽ, không phải chữ
    xml = re.sub(r"</w:p>", "\n", xml)
    xml = re.sub(r"<w:tab/>", "\t", xml)
    import html as _h
    return _h.unescape(re.sub(r"<[^>]+>", "", xml)).strip()


PART_NAMES = {"I": "mc", "II": "tf", "III": "sa", "IV": "tl", "1": "mc", "2": "tf", "3": "sa", "4": "tl"}
_PART_HEAD = re.compile(r"(?i)^\s*(?:PHẦN\s+(IV|I{1,3}|[1-4])\b|(IV|I{1,3})\s*[.:)]\s*(?=\W*(?:Câu\s+trắc|Trắc\s+nghiệm|Tự\s*luận|Phần\s+tự)))")
_ESSAY_HEAD = re.compile(r"(?i)^\s*(?:PHẦN\s+)?TỰ\s*LUẬN\b")


def part_head(t):
    """Nhận tiêu đề phần của đề: 'PHẦN I', 'I. Câu trắc nghiệm…', 'II. Câu trắc nghiệm đúng - sai', 'IV. Tự luận'… -> 'I'/'II'/'III'/'IV' (hoặc '1'-'4'); không phải tiêu đề -> None."""
    t = t or ""
    m = _PART_HEAD.match(t)
    if m:
        return (m.group(1) or m.group(2)).upper()
    if _ESSAY_HEAD.match(t) and len(t) <= 40:
        return "IV"
    return None


def detect_structure(text):
    """Đoán số câu mỗi phần từ đề: {'mc': n, 'tf': n, 'sa': n, 'tl': n} (0 nếu không thấy). tl = phần tự luận."""
    out = {"mc": 0, "tf": 0, "sa": 0, "tl": 0}
    cur, nums = None, {}
    for ln in text.splitlines():
        p = part_head(ln)
        if p:
            cur = PART_NAMES.get(p)
            continue
        if cur:
            m = re.match(r"\s*Câu\s+(\d+)\s*[.:]", ln)
            if m:
                nums.setdefault(cur, set()).add(int(m.group(1)))
    for k, v in nums.items():
        out[k] = len(v)
    if not any(out.values()):                  # đề đánh số bằng danh sách Word ("1.", "2.") nên không có "Câu N.": đếm theo hình dạng câu
        out.update(_count_by_shape(text))
    return out


def _count_by_shape(text):
    """Đếm câu đúng/sai (một dãy ý a) b) c)...) và câu trắc nghiệm (dãy đáp án A. B. C. D.) khi đề không có chữ "Câu N."."""
    ls = [x.strip() for x in text.splitlines() if x.strip()]
    st = [bool(re.match(r"[a-d]\s*\)", x)) for x in ls]
    tf = mc = 0
    i = 0
    while i < len(ls):
        if st[i] and ls[i][0] == "a" and (i == 0 or not st[i - 1]):
            j = i
            while j + 1 < len(ls) and st[j + 1]:
                j += 1
            tf += 1 if j > i else 0
            i = j + 1
        else:
            i += 1
    i = 0
    while i < len(ls):
        letters = re.findall(r"(?:^|\s)([A-D])\s*[.)]\s", ls[i] + " ")
        if len(set(letters)) >= 3:                                  # cả bốn đáp án trên một dòng
            mc += 1
            i += 1
        elif re.match(r"A\s*[.)]\s", ls[i]):                        # mỗi đáp án một dòng
            j = i
            while j + 1 < len(ls) and re.match(r"[B-D]\s*[.)]\s", ls[j + 1]):
                j += 1
            mc += 1 if j - i >= 2 else 0
            i = j + 1
        else:
            i += 1
    return {"mc": mc, "tf": tf}


def _tf_bools(s):
    """'ĐSĐĐ' / 'DSDD' / 'TFTT' -> [True, False, ...]; ký tự lạ -> None."""
    out = []
    for ch in re.sub(r"[\s,;-]", "", (s or "").upper()):
        out.append(True if ch in "ĐDT1" else False if ch in "SF0" else None)
    return out


def clean_sheet(cfg):
    """Chuẩn hóa cấu hình phiếu từ giáo viên: mc = chuỗi chữ A-D (rỗng nếu chưa có), tf = chuỗi Đ/S, sa = đáp án."""
    mc = [(x or "").strip().upper()[:1] for x in cfg.get("mc", [])]
    mc = [x if x in "ABCD" and x else "" for x in mc]
    tf = ["".join("Đ" if b else "S" for b in _tf_bools(x) if b is not None) for x in cfg.get("tf", [])]
    sa = [(x or "").strip()[:60] for x in cfg.get("sa", [])]
    tl = [format_chem((x or "").strip())[:TL_KEY_CHARS] for x in cfg.get("tl", [])]         # tự luận: giữ đáp án mẫu/gợi ý chấm (không bắt buộc), chỉ giáo viên xem
    if len(mc) > 60 or len(tf) > 20 or len(sa) > 40 or len(tl) > TL_MAX:
        raise Denied("Phiếu có quá nhiều câu.")
    match = [str(x or "").strip()[:200] for x in cfg.get("match", [])]          # đáp án ghép cột: nội dung mục Cột B đúng của từng mục Cột A, theo thứ tự trong đề
    if len(match) > 60:
        raise Denied("Phiếu có quá nhiều mục ghép cột.")
    free = bool(cfg.get("free")) or any(match)                  # đề chỉ có điền khuyết / ghép cột / vẽ: phiếu không có câu chấm tự động, giáo viên chấm các ô đã nộp
    if not (mc or tf or sa or tl or free):
        raise Denied("Phiếu cần có ít nhất một câu (hoặc chọn bài chỉ có điền khuyết / ghép cột / vẽ).")
    if any(len(x) > 8 for x in tf):
        raise Denied("Mỗi câu đúng/sai tối đa 8 ý.")
    return {"mc": mc, "tf": tf, "sa": sa, "tl": tl, "n_tf_items": [len(x) or 4 for x in tf], "show_key": bool(cfg.get("show_key", True)), **({"free": True} if free else {}), **({"match": match} if match else {})}


def _num(x):
    try:
        return float(str(x).strip().replace(",", ".").replace(" ", ""))
    except ValueError:
        return None


def _sa_match(given, key):
    g = (given or "").strip()
    if not g or not key:
        return False
    for alt in key.split(";"):
        alt = alt.strip()
        a, b = _num(g), _num(alt)
        if a is not None and b is not None:
            if abs(a - b) <= 1e-9 + 1e-9 * abs(b):
                return True
        elif g.lower() == alt.lower():
            return True
    return False


def _norm_txt(x):
    return re.sub(r"\s+", " ", str(x or "")).strip().lower()


def grade_sheet(cfg, ans):
    """Chấm phiếu. Câu chưa có đáp án -> None (không tính điểm). Điểm theo thang THPT (0,25/câu TN và TLN; đúng/sai 0,1-0,25-0,5-1)."""
    res = {"mc": [], "tf": [], "sa": []}
    score = mx = 0.0
    right = {"mc": 0, "tf": 0, "sa": 0}
    mca = (ans.get("mc") or []) + [""] * len(cfg["mc"])
    for i, key in enumerate(cfg["mc"]):
        if not key:
            res["mc"].append(None)
            continue
        ok = (mca[i] or "").upper() == key
        res["mc"].append(ok)
        mx += MC_POINT
        if ok:
            score += MC_POINT
            right["mc"] += 1
    tfa = (ans.get("tf") or []) + [[]] * len(cfg["tf"])
    for i, key in enumerate(cfg["tf"]):
        kb = _tf_bools(key)
        if not kb:
            res["tf"].append(None)
            continue
        given = list(tfa[i]) + [None] * len(kb)
        marks = [given[j] is not None and bool(given[j]) == kb[j] for j in range(len(kb))]
        res["tf"].append(marks)
        n_ok = sum(marks)
        mx += 1.0
        score += TF_POINTS[n_ok] if len(kb) == 4 else round(n_ok / len(kb), 2)
        right["tf"] += n_ok == len(kb)
    saa = (ans.get("sa") or []) + [""] * len(cfg["sa"])
    for i, key in enumerate(cfg["sa"]):
        if not key:
            res["sa"].append(None)
            continue
        ok = _sa_match(saa[i], key)
        res["sa"].append(ok)
        mx += SA_POINT
        if ok:
            score += SA_POINT
            right["sa"] += 1
    mkey, mans = cfg.get("match") or [], (ans.get("match") or []) + [""] * len(cfg.get("match") or [])
    if mkey:
        res["match"] = []
        right["match"] = 0
        for i, key in enumerate(mkey):
            if not key:
                res["match"].append(None)
                continue
            ok = _norm_txt(mans[i]) == _norm_txt(key)
            res["match"].append(ok)
            mx += MC_POINT
            if ok:
                score += MC_POINT
                right["match"] += 1
    return {"detail": res, "score": round(score, 2), "max": round(mx, 2), "right": right}


def _find_asg(aid):
    return next((a for a in _all_asg() if a[0] == aid), None)


def set_sheet(auth, aid, cfg):
    _need_teacher(auth)
    _need_aid(auth, aid)
    asg = _find_asg(aid)
    if not asg:
        raise Denied("Không tìm thấy bài giao.")
    cfg = clean_sheet(cfg)
    rows = [r for r in hs.tbl_read("sheets", SHEET_H, force=True) if (r + [""])[0] != aid]
    rows.append([aid, asg[1], json.dumps(cfg, ensure_ascii=False)])
    hs.tbl_write("sheets", SHEET_H, rows)


def _sheet_row(aid, force=False):
    for r in hs.tbl_read("sheets", SHEET_H, force=force):
        if len(r) >= 3 and r[0] == aid:
            try:
                return r[1], json.loads(r[2])
            except ValueError:
                return None
    return None


def get_sheet(auth, aid, force=False):
    """Giáo viên: đủ đáp án. Học sinh: chỉ cấu trúc (số câu, số ý), tuyệt đối không có đáp án. Chưa có phiếu -> None."""
    got = _sheet_row(aid, force)
    if not got:
        return None
    code, cfg = got
    if is_teacher(auth):
        return cfg
    if not is_student(auth) or auth["cls"] != code:
        raise Denied("Không có quyền xem phiếu này.")
    return {"mc": ["?"] * len(cfg["mc"]), "tf": ["?" * n for n in cfg.get("n_tf_items", [4] * len(cfg["tf"]))],
            "sa": ["?"] * len(cfg["sa"]), "tl": ["?"] * len(cfg.get("tl", [])), "match": ["?"] * len(cfg.get("match", []))}


def sheet_review(auth, aid):
    """Đáp án đúng để học sinh xem lại: chỉ khi giáo viên cho phép và học sinh đã nộp ít nhất một lần."""
    got = _sheet_row(aid, True)
    if not got:
        return None
    code, cfg = got
    if is_teacher(auth):
        return cfg
    if not is_student(auth) or auth["cls"] != code or not cfg.get("show_key", True):
        return None
    if not sheet_results(auth, aid, force=True):
        return None
    return {"mc": cfg["mc"], "tf": cfg["tf"], "sa": cfg["sa"], "tl": cfg.get("tl", []), "match": cfg.get("match", [])}


def asg_minutes(aid):
    """Số phút làm bài của một bài giao (0 = không giới hạn)."""
    for r in hs.tbl_read("assignments", ASG_H):
        if r and r[0] == aid:
            return int(r[9]) if len(r) > 9 and str(r[9]).isdigit() else 0
    return 0


def get_start(auth, aid):
    """Thời điểm (giây epoch) học sinh bấm Bắt đầu làm bài này, hoặc None."""
    if not is_student(auth):
        return None
    for r in hs.tbl_read("starts", STARTS_H, force=True):
        if len(r) >= 4 and r[0] == aid and r[2] == auth["key"]:
            try:
                return float(r[3])
            except ValueError:
                return None
    return None


def begin_attempt(auth, aid, ts):
    """Ghi giờ bắt đầu (lưu ở máy chủ nên tải lại trang không làm lại đồng hồ). Đã bắt đầu thì giữ giờ cũ."""
    old = get_start(auth, aid)
    if old is not None:
        return old
    hs.tbl_append("starts", STARTS_H, [aid, auth["cls"], auth["key"], f"{ts:.0f}"])
    return ts


def clear_start(auth, aid):
    rows = hs.tbl_read("starts", STARTS_H, force=True)
    keep = [r for r in rows if not (len(r) >= 3 and r[0] == aid and r[2] == auth["key"])]
    if len(keep) != len(rows):
        hs.tbl_write("starts", STARTS_H, keep)


def missing_parts(cfg, ans):
    """Các ô chưa làm: {'mc': [số câu], 'tf': [(số câu, [ý])], 'sa': [số câu]} (số câu tính từ 1)."""
    mcs, sas = ans.get("mc") or [], ans.get("sa") or []
    mc = [i + 1 for i in range(len(cfg["mc"])) if i >= len(mcs) or not mcs[i]]
    tf = []
    for i, items in enumerate(cfg["tf"]):
        row = (ans.get("tf") or [])[i] if i < len(ans.get("tf") or []) else []
        miss = [j for j in range(len(items)) if j >= len(row) or row[j] is None]
        if miss:
            tf.append((i + 1, miss))
    sa = [i + 1 for i in range(len(cfg["sa"])) if i >= len(sas) or not str(sas[i]).strip()]
    return {"mc": mc, "tf": tf, "sa": sa}


def missing_text(parts, lang="vi"):
    vi = lang == "vi"
    out = []
    if parts["mc"]:
        out.append(("Phần I câu " if vi else "Part I Q") + ", ".join(map(str, parts["mc"])))
    if parts["tf"]:
        out.append(("Phần II " if vi else "Part II ") + "; ".join((f"câu {q} ý " if vi else f"Q{q} ") + ", ".join("abcdefgh"[j] for j in js) for q, js in parts["tf"]))
    if parts["sa"]:
        out.append(("Phần III câu " if vi else "Part III Q") + ", ".join(map(str, parts["sa"])))
    return " · ".join(out)


def submit_sheet(auth, aid, ans, now, left=False):
    """Học sinh nộp phiếu; chấm ở máy chủ rồi lưu. Phải làm đủ mọi ô mới được nộp (trừ khi đã hết giờ);
    bài có giới hạn thời gian phải bấm Bắt đầu trước và nộp trong hạn. Trả về kết quả chấm (không lộ đáp án đúng)."""
    if not is_student(auth):
        raise Denied("Cần đăng nhập học sinh để nộp phiếu.")
    got = _sheet_row(aid, True)
    if not got or got[0] != auth["cls"]:
        raise Denied("Không tìm thấy phiếu trả lời của lớp em.")
    cfg = got[1]
    clean = {"mc": [str(x or "")[:1].upper() for x in (ans.get("mc") or [])][:len(cfg["mc"])],
             "tf": [[(None if b is None else bool(b)) for b in row][:8] for row in (ans.get("tf") or [])][:len(cfg["tf"])],
             "sa": [str(x or "").strip()[:60] for x in (ans.get("sa") or [])][:len(cfg["sa"])]}
    if cfg.get("match"):
        clean["match"] = [str(x or "").strip()[:200] for x in (ans.get("match") or [])][:len(cfg["match"])]
    if cfg.get("tl"):
        clean["tl"] = [str(x or "").strip()[:TL_CHARS] for x in (ans.get("tl") or [])][:len(cfg["tl"])]
    mins, expired = asg_minutes(aid), False
    if mins:
        t0 = get_start(auth, aid)
        if t0 is None:
            raise Denied("Bài có giới hạn thời gian: hãy bấm \"Bắt đầu làm bài\" trước.")
        dl = t0 + mins * 60
        if time.time() > dl + GRACE:
            raise Denied("Đã hết giờ làm bài.")
        expired = time.time() >= dl - 3
    skip = {k for k in (ans.get("skip") or []) if k in ("mc", "tf", "sa")}      # phần phiếu cũ không có trong đề (đề chỉ có ghép cột / điền khuyết…): không bắt làm, không chấm
    cfg = {**cfg, **{k: [] for k in skip}}
    for k in skip:
        clean[k] = []
    miss = missing_parts(cfg, clean)
    if (miss["mc"] or miss["tf"] or miss["sa"]) and not expired and not left:        # rời khỏi bài thi: nộp luôn phần đã làm
        raise Denied("Chưa làm đủ các ô, còn thiếu: " + missing_text(miss))
    g = grade_sheet(cfg, clean)
    act = next((x for x in activities(auth, aid) if x["auto"] == AUTO_SHEET), None)
    with _SUBMIT_LOCK:                                    # kiểm tra số lần và ghi cùng một lúc, nộp đồng thời không lách được
        used = sum(1 for r in hs.tbl_read("sheetsubs", SSUB_H, force=True) if (r + [""] * 3)[0] == aid and hs.slug(r[2]) == hs.slug(auth["key"]))
        if act and act["tries"] and used >= act["tries"]:
            raise Denied(f"Em đã dùng hết {act['tries']} lần làm bài này. Hãy nhờ giáo viên cho làm lại.")
        hs.tbl_append("sheetsubs", SSUB_H, [aid, auth["cls"], auth["key"], now, json.dumps(clean, ensure_ascii=False), g["score"],
                                            json.dumps({"detail": g["detail"], "max": g["max"], "right": g["right"], **({"left": True} if left else {})}, ensure_ascii=False)])
        if act:
            d = g["detail"]
            wrong = {"mc": [i + 1 for i, x in enumerate(d["mc"]) if x is False], "tf": [i + 1 for i, x in enumerate(d["tf"]) if isinstance(x, list) and False in x],
                     "sa": [i + 1 for i, x in enumerate(d["sa"]) if x is False]}
            t0 = get_start(auth, aid) if mins else None
            sec = int(time.time() - t0) if t0 else ""
            hs.tbl_append("activity_attempts", ATTEMPT_H, [aid, act["n"], auth["cls"], auth["key"], t0 or "", now, sec, round(100 * g["score"] / g["max"]) if g["max"] else 0,
                                                            json.dumps(wrong), "1" if act["due"] and now[:10] > act["due"] else "0"])
    if mins:
        clear_start(auth, aid)
    if act:
        refresh_mastery(auth, aid, now)
    return g


def attempts(auth, aid, student=None, force=False):
    """Lịch sử các lần làm phiếu của hoạt động: thời điểm, thời gian, điểm %, câu sai, nộp muộn. Học sinh chỉ xem của mình."""
    if is_student(auth):
        student = auth["key"]
    elif not is_teacher(auth):
        raise Denied("Cần đăng nhập.")
    out = []
    for r in hs.tbl_read("activity_attempts", ATTEMPT_H, force=force):
        r = r + [""] * (10 - len(r))
        if r[0] == aid and (not student or hs.slug(r[3]) == hs.slug(student)):
            try:
                wrong = json.loads(r[8])
            except ValueError:
                wrong = {}
            out.append({"student": r[3], "ts": r[5], "sec": int(_f(r[6], 0)) or None, "pct": _f(r[7], 0), "wrong": wrong, "late": r[9] == "1"})
    return out


def reset_attempts(auth, aid, student):
    """Giáo viên cho một học sinh làm lại: xóa các lần nộp phiếu của em (lịch sử lượt làm vẫn giữ để theo dõi)."""
    _need_teacher(auth)
    _need_aid(auth, aid)
    rows = hs.tbl_read("sheetsubs", SSUB_H, force=True)
    keep = [r for r in rows if not ((r + [""] * 3)[0] == aid and hs.slug(r[2]) == hs.slug(student))]
    if len(keep) != len(rows):
        hs.tbl_write("sheetsubs", SSUB_H, keep)
    qn = {str(x["n"]) for x in activities(auth, aid) if x["auto"] == AUTO_QUIZ}
    if qn:                                               # làm lại hoạt động trắc nghiệm: xóa các lượt của em ở hoạt động quiz
        at = hs.tbl_read("activity_attempts", ATTEMPT_H, force=True)
        left = [r for r in at if not ((r + [""] * 4)[0] == aid and r[1] in qn and hs.slug(r[3]) == hs.slug(student))]
        if len(left) != len(at):
            hs.tbl_write("activity_attempts", ATTEMPT_H, left)
    return len(rows) - len(keep)


def sheet_results(auth, aid, student=None, force=False):
    """Các lần nộp phiếu của một bài. Giáo viên xem tất cả; học sinh chỉ xem của chính mình."""
    if is_student(auth):
        student = auth["key"]
    elif not is_teacher(auth):
        raise Denied("Cần đăng nhập.")
    out = []
    for r in hs.tbl_read("sheetsubs", SSUB_H, force=force):
        r = r + [""] * (7 - len(r))
        if r[0] != aid or (student and hs.slug(r[2]) != hs.slug(student)):
            continue
        try:
            d, a = json.loads(r[6]), json.loads(r[4])
        except ValueError:
            d, a = {}, {}
        try:
            sc = float(r[5])
        except ValueError:
            sc = 0.0
        out.append({"student": r[2], "ts": r[3], "score": sc, "max": d.get("max", 0), "detail": d.get("detail", {}),
                    "right": d.get("right", {}), "answers": a, "left": bool(d.get("left"))})
    return out



# ---------------- Đọc đáp án có sẵn trong file Word ----------------
KEY_MARK = re.compile(r"^\s*(?:BẢNG\s+)?(?:ĐÁP\s*ÁN|HƯỚNG\s*DẪN\s*(?:CHẤM|GIẢI)|LỜI\s*GIẢI)", re.I)
_ALPHA = "A-Za-zÀ-ỹ0-9"


def _unesc(t):
    import html as _h
    return _h.unescape(t)


def _body_spans(xml):
    """Các phần tử cấp cao của thân tài liệu: [(loại, bắt đầu, kết thúc)] với loại p / tbl / sdt."""
    b = xml.find("<w:body")
    if b < 0:
        return []
    b = xml.find(">", b) + 1
    spans, depth, start, insect, sstart = [], 0, 0, False, 0
    for m in re.finditer(r"<(/?)(w:p|w:tbl|w:sdt|w:sectPr)(?=[\s>/])[^>]*?(/?)>", xml[b:]):
        close, tag, selfc = m.group(1), m.group(2), m.group(3)
        a, e = b + m.start(), b + m.end()
        if tag == "w:sectPr":
            if depth == 0:
                if close:
                    insect = False
                    spans.append(("sect", sstart, e))
                elif selfc:
                    spans.append(("sect", a, e))
                else:
                    insect, sstart = True, a
            continue
        if insect:
            continue
        if close:
            depth -= 1
            if depth == 0:
                spans.append((tag[2:], start, e))
        elif selfc:
            if depth == 0:
                spans.append((tag[2:], a, e))
        else:
            if depth == 0:
                start = a
            depth += 1
    return spans


def _runs(pxml):
    """[(chữ, cờ định dạng)] của một đoạn; cờ gồm đậm, gạch chân, màu khác đen, tô sáng."""
    out = []
    for r in re.finditer(r"<w:r(?:\s[^>]*)?>(.*?)</w:r>", pxml, re.S):
        rx = r.group(1)
        t = "".join(re.findall(r"<w:t(?:\s[^>]*)?>([^<]*)</w:t>", rx))
        t = _unesc(t) + ("\t" if "<w:tab/>" in rx else "")
        if not t:
            continue
        rp = re.search(r"<w:rPr>(.*?)</w:rPr>", rx, re.S)
        rp = rp.group(1) if rp else ""
        fl = set()
        if re.search(r'<w:b(?:\s[^>]*)?/>', rp) and not re.search(r'<w:b\s+w:val="(?:0|false)"', rp):
            fl.add("b")
        if re.search(r'<w:u\s+w:val="(?!none)', rp):
            fl.add("u")
        if re.search(r'<w:color\s+w:val="(?!auto|000000|FFFFFF)', rp, re.I):
            fl.add("c")
        if "<w:highlight" in rp or re.search(r'<w:shd\s[^>]*w:fill="(?!auto|FFFFFF)', rp, re.I):
            fl.add("h")
        out.append((t, fl))
    return out


def docx_elements(data):
    """Thân Word thành danh sách: ('p', chữ, runs) hoặc ('t', hàng-ô). Kèm danh sách span để cắt file."""
    import zipfile
    from io import BytesIO
    try:
        xml = zipfile.ZipFile(BytesIO(data)).read("word/document.xml").decode("utf-8", "ignore")
    except Exception:
        return [], [], ""
    spans = _body_spans(xml)
    els = []
    for kind, a, b in spans:
        sx = xml[a:b]
        if kind == "p":
            rs = _runs(sx)
            els.append(("p", "".join(t for t, _ in rs).strip(), rs))
        elif kind == "tbl":
            rows = []
            for tr in re.findall(r"<w:tr(?:\s[^>]*)?>(.*?)</w:tr>", sx, re.S):
                cells = []
                for tc in re.findall(r"<w:tc>(.*?)</w:tc>", tr, re.S):
                    cells.append(" ".join("".join(t for t, _ in _runs(px)).strip() for px in re.findall(r"<w:p[ >].*?</w:p>", tc, re.S)).strip())
                rows.append(cells)
            els.append(("t", rows, []))
        else:
            els.append(("x", "", []))
    return els, spans, xml


def _key_marker(els):
    """Chỉ số phần tử mở đầu phần đáp án (tiêu đề ngắn, không phải dòng 'Đáp án: B' dưới từng câu)."""
    seen_q = 0
    for i, e in enumerate(els):
        if e[0] != "p":
            continue
        t = e[1]
        if re.match(r"Câu\s+\d+\s*[.:]", t):
            seen_q += 1
        if KEY_MARK.match(t) and len(t) <= 100 and not re.search(r"[:：]\s*(?:[A-D]\b|[-\d])", t):
            nxt = [x for x in els[i + 1:i + 4] if x[0] in ("p", "t")]
            if seen_q >= 1 or nxt:
                return i
    return None


_KEY_TITLE_PART = ((re.compile(r"(?i)^\s*(?:Câu\s+)?trắc\s+nghiệm\s+(?:nhiều\s+lựa\s+chọn|khách\s+quan|\d+\s+lựa\s+chọn|chọn)"), "mc"),
                   (re.compile(r"(?i)^\s*(?:Câu\s+)?(?:trắc\s+nghiệm\s+)?đúng\s*[-–/]?\s*sai"), "tf"),
                   (re.compile(r"(?i)^\s*(?:Câu\s+)?(?:trắc\s+nghiệm\s+)?trả\s+lời\s+ngắn"), "sa"))


def _key_title_part(t):
    """Tiêu đề phần không đánh số ('Câu trắc nghiệm trả lời ngắn', 'Đúng - sai'…) -> 'mc'/'tf'/'sa' (None nếu không phải tiêu đề)."""
    t = (t or "").strip()
    if not t or len(t) > 80 or re.match(r"(?i)câu\s+\d", t):
        return None
    for rx, name in _KEY_TITLE_PART:
        if rx.match(t):
            return name
    return None


def _norm_tf_val(v):
    return v.upper() in ("Đ", "ĐÚNG", "T", "D")


_TF_COMPACT = re.compile(r"[ĐS](?:[\s,;\-–]*[ĐS]){1,7}")


def _parse_table_groups(rows):
    """Bảng đáp án dạng cột: tiêu đề có 'Câu', mỗi nhóm cột = số câu + (lệnh hỏi) + đáp án; hỗ trợ ô gộp dọc và nhiều nhóm cạnh nhau."""
    mc, tf, sa, tfd = {}, {}, {}, {}
    hi = next((i for i, r in enumerate(rows) if any(re.fullmatch(r"(?:số\s+)?câu(?:\s+hỏi)?", c.strip(), re.I) for c in r)), None)
    if hi is None:
        return mc, tf, sa
    cols = [j for j, c in enumerate(rows[hi]) if re.fullmatch(r"(?:số\s+)?câu(?:\s+hỏi)?", c.strip(), re.I)]
    last = [None] * len(cols)
    for r in rows[hi + 1:]:
        for gi, c in enumerate(cols):
            end = cols[gi + 1] if gi + 1 < len(cols) else len(r)
            cell = r[c].strip() if c < len(r) else ""
            if re.fullmatch(r"(?:Câu\s*)?\d{1,2}", cell, re.I):
                last[gi] = int(re.sub(r"\D", "", cell))
            elif cell:
                continue
            num = last[gi]
            fields = [r[j].strip() for j in range(c + 1, min(end, len(r))) if r[j].strip()]
            if num is None or not fields:
                continue
            item = None
            multi = next((re.findall(r"([a-d])\s*[).:\-–]?\s*(Đúng|Sai|Đ|S)(?![A-Za-zÀ-ỹ])", f) for f in fields
                          if len(re.findall(r"([a-d])\s*[).:\-–]?\s*(Đúng|Sai|Đ|S)(?![A-Za-zÀ-ỹ])", f)) >= 2), None)
            if multi:                                              # một ô chứa cả bốn ý: "a) Đ b) S c) Đ d) S"
                tf[num] = "".join("Đ" if _norm_tf_val(v) else "S" for _, v in multi)
                continue
            for k, f in enumerate(fields):
                mm = re.fullmatch(r"([a-d])\s*[).:\-–]?\s*(Đúng|Sai|Đ|S)", f, re.I)
                if mm:
                    item = (mm.group(1).lower(), mm.group(2))
                    break
                if re.fullmatch(r"([a-d])\s*[).:]?", f) and k + 1 < len(fields) and re.fullmatch(r"(Đúng|Sai|Đ|S)", fields[k + 1], re.I):
                    item = (f[0], fields[k + 1])
                    break
            if item:
                tfd.setdefault(num, {})[item[0]] = _norm_tf_val(item[1])
            elif any(_TF_COMPACT.fullmatch(f) for f in fields):
                tf[num] = re.sub(r"[^ĐS]", "", next(f for f in fields if _TF_COMPACT.fullmatch(f)))
            elif any(re.fullmatch(r"[A-D]", f) for f in fields):
                mc[num] = next(f for f in fields if re.fullmatch(r"[A-D]", f))
            else:
                ans_c = next((j for j in range(c + 1, min(end, len(rows[hi]))) if re.fullmatch(r"đáp\s*án|kết\s*quả", rows[hi][j].strip(), re.I)), None)
                cell_a = r[ans_c].strip() if ans_c is not None and ans_c < len(r) else ""
                sa[num] = (cell_a or fields[-1])[:40]            # ưu tiên cột "Đáp án", không lấy nhầm cột "Cách giải/Giải thích"
    for n, d in tfd.items():
        if len(d) >= 2:
            tf[n] = "".join("Đ" if d[L] else "S" for L in sorted(d))
    return mc, tf, sa


def _parse_key_region(region, struct_hint=None):
    """Đọc đáp án từ phần đáp án (bảng và dòng chữ)."""
    mc, tf, sa = {}, {}, {}
    tfd_tab = {}
    lines = []
    part = None                                                # phần đang đọc (theo tiêu đề 'Phần III: …' đứng trước bảng)
    for e in region:
        if e[0] == "p" and e[1]:
            ph = part_head(e[1])
            if ph:
                part = PART_NAMES.get(ph.upper())
                if part == "tl":
                    continue
            elif _key_title_part(e[1]):
                part = _key_title_part(e[1])
        if part == "tl":                                       # thang điểm tự luận: không phải đáp án tự chấm
            continue
        if e[0] == "t":
            rows = [[c.strip() for c in r] for r in e[1] if any(c.strip() for c in r)]
            used = False
            # bảng đúng/sai xoay ngang: tiêu đề 'Mã đề | Câu 1 | Câu 2 …', mỗi hàng là một ý a, b, c, d
            qcols = [(j, int(re.sub(r"\D", "", c))) for j, c in enumerate(rows[0]) if j > 0 and re.fullmatch(r"(?:Câu\s*)?\d{1,2}", c.strip(), re.I)] if rows else []
            body = [r for r in rows[1:] if r and re.fullmatch(r"(?:ý\s*)?[a-d]\s*[).:]?", r[0].strip(), re.I)]
            if qcols and len(body) >= 2:
                for r in body:
                    letter = re.search(r"[a-d]", r[0].strip().lower()).group(0)
                    for j, q in qcols:
                        v = r[j].strip().upper() if j < len(r) else ""
                        if v in ("Đ", "ĐÚNG", "D", "T", "TRUE"):
                            tfd_tab.setdefault(q, {})[letter] = True
                            used = True
                        elif v in ("S", "SAI", "F", "FALSE"):
                            tfd_tab.setdefault(q, {})[letter] = False
                            used = True
            for a, b in ([] if used else zip(rows, rows[1:])):    # hàng số câu + hàng đáp án (bảng ngang)
                if len(a) == len(b) and len(a) >= 3 and sum(bool(re.fullmatch(r"\d{1,2}[a-d]", c.strip(), re.I)) for c in a) >= 2:
                    # bảng đúng/sai theo ý ("1a 1b 1c 1d 2a …") có thể nối tiếp các ô trả lời ngắn ("1 2 3 4") ở cùng hàng
                    seen_tf = False
                    for ref, val in zip(a, b):
                        ref, val = ref.strip(), val.strip()
                        m_i = re.fullmatch(r"(\d{1,2})([a-d])", ref, re.I)
                        if m_i:
                            v = val.upper()
                            if v in ("Đ", "ĐÚNG", "D", "T", "TRUE"):
                                tfd_tab.setdefault(int(m_i.group(1)), {})[m_i.group(2).lower()] = True
                                seen_tf = used = True
                            elif v in ("S", "SAI", "F", "FALSE"):
                                tfd_tab.setdefault(int(m_i.group(1)), {})[m_i.group(2).lower()] = False
                                seen_tf = used = True
                        elif seen_tf and re.fullmatch(r"\d{1,2}", ref) and val:
                            sa[int(ref)] = val[:40]
                            used = True
                    continue
                first_is_q = bool(a) and bool(re.fullmatch(r"(?:Câu\s*)?\d{1,2}", a[0].strip(), re.I)) and bool(b) and bool(b[0].strip())
                na = [c for c in (a if first_is_q else a[1:]) if c]
                nb = [c for c in (b if first_is_q else b[1:]) if c]
                if len(na) >= 1 and len(na) == len(nb) and all(re.fullmatch(r"\d{1,2}", re.sub(r"\D", "", c) or "x") and re.search(r"\d", c) for c in na):
                    nums = [int(re.sub(r"\D", "", x)) for x in na]
                    if all(re.fullmatch(r"[A-D]", c.strip().upper()) for c in nb):
                        mc.update({n: y.strip().upper() for n, y in zip(nums, nb)})
                        used = True
                    elif all(_TF_COMPACT.fullmatch(c.strip()) for c in nb):
                        tf.update({n: re.sub(r"[^ĐS]", "", y) for n, y in zip(nums, nb)})
                        used = True
                    elif len(na) >= (2 if part == "sa" else 3) and all(re.fullmatch(r"-?\d[\d.,]*\s*\S{0,6}", c.strip()) for c in nb) and (part == "sa" or (part is None and (mc or tf)) or not all(re.fullmatch(r"\d{1,2}", c) for c in nb)):
                        sa.update({n: y.strip()[:40] for n, y in zip(nums, nb)})
                        used = True
            if not used and rows:                                  # tiêu đề cột là ý: "Câu | a | b | c | d" (hoặc "Ý a", "a)"); mỗi hàng là một câu
                lcols = {j: re.search(r"[a-d]", c.strip().lower()).group(0) for j, c in enumerate(rows[0])
                         if j > 0 and re.fullmatch(r"(?:ý\s*)?[a-d]\s*[).:]?", c.strip(), re.I)}
                if len(lcols) >= 2:
                    for r in rows[1:]:
                        mq = re.fullmatch(r"(?:Câu\s*)?(\d{1,2})\s*[.:]?", r[0].strip(), re.I) if r else None
                        if not mq:
                            continue
                        for j, L in lcols.items():
                            v = r[j].strip().upper().rstrip(".") if j < len(r) else ""
                            if v in ("Đ", "ĐÚNG", "D", "T", "TRUE"):
                                tfd_tab.setdefault(int(mq.group(1)), {})[L] = True
                                used = True
                            elif v in ("S", "SAI", "F", "FALSE"):
                                tfd_tab.setdefault(int(mq.group(1)), {})[L] = False
                                used = True
            if not used:
                g_mc, g_tf, g_sa = _parse_table_groups(rows)
                if g_mc or g_tf or g_sa:
                    mc.update(g_mc)
                    tf.update(g_tf)
                    sa.update(g_sa)
                    used = True
            for r in rows:                                         # (Câu, Đáp án) lặp theo hàng
                for k in range(len(r) - 1):
                    if re.fullmatch(r"(?:Câu\s*)?\d{1,2}", r[k], re.I) and re.fullmatch(r"[A-D]", r[k + 1].upper()):
                        mc[int(re.sub(r"\D", "", r[k]))] = r[k + 1].upper()
                        used = True
            if not used:
                for r in rows:
                    lines.append(" ".join(r))
        elif e[0] == "p" and e[1]:
            lines.append(e[1])
    cur = None
    tfd = {}
    keep, skip = [], False                                     # hai dòng liền nhau: hàng số câu rồi hàng đáp án
    for i, ln in enumerate(lines):
        if skip:
            skip = False
            continue
        a = re.fullmatch(r"(?:Câu\s*)?((?:\d{1,2}\s*){3,})", ln.strip(), re.I)
        b = re.fullmatch(r"(?:Đáp\s*án\s*)?((?:[A-D]\s*){3,})", lines[i + 1].strip(), re.I) if i + 1 < len(lines) else None
        if a and b and len(a.group(1).split()) == len(b.group(1).split()):
            for n, L in zip(a.group(1).split(), b.group(1).split()):
                mc[int(n)] = L.upper()
            skip = True
            continue
        keep.append(ln)
    for ln in keep:
        ln = re.sub(r"\s*\|\s*", " ", ln).strip()
        ln = re.sub(r"(?i)^PHẦN\s+I{1,3}\s*[:.\-–]?\s*", "", ln)
        if not ln:
            continue
        toks = re.findall(r"(?<![%s])([a-d])\s*[).:\-–]?\s*(Đúng|Sai|Đ|S|T|F)(?![%s])" % (_ALPHA, _ALPHA), ln)
        mq = re.match(r"(?:Câu\s*)?(\d{1,2})\b", ln, re.I)
        if toks:
            n = int(mq.group(1)) if mq and not re.match(r"[a-d]\b", ln) else cur
            if n is not None:
                for L, v in toks:
                    tfd.setdefault(n, {})[L] = _norm_tf_val(v)
                cur = n
            continue
        comp = re.match(r"(?:Câu\s*)?(\d{1,2})\s*[:.\-–]?\s*([ĐS](?:[\s,;\-–]*[ĐS]){1,7})\s*$", ln)
        if comp:
            tf[int(comp.group(1))] = re.sub(r"[^ĐS]", "", comp.group(2))
            continue
        pairs = re.findall(r"(?:Câu\s*)?(\d{1,2})\s*[.:\-–)]*\s*([ABCD])(?![%s])" % _ALPHA, ln)
        if pairs:
            for n, L in pairs:
                mc.setdefault(int(n), L)
            continue
        if mq:
            cur = int(mq.group(1))
        m2 = re.match(r"(?:Câu\s*)?(\d{1,2})\s*[:.\-–]?\s*(-?\d[\d.,]*\s*[^\s\d]{0,8})\s*$", ln, re.I)
        if m2:
            sa[int(m2.group(1))] = m2.group(2).strip()
    for n, d in list(tfd.items()) + list(tfd_tab.items()):
        if all(L in d for L in "abcd"[:max(2, len(d))]) and len(d) >= 2:
            tf[n] = "".join("Đ" if d[L] else "S" for L in sorted(d))
    return mc, tf, sa


def _parse_inline(els):
    """Đáp án nằm ngay dưới từng câu: 'Đáp án: B', '(Đúng)' sau ý, ..."""
    mc, tf, sa, part, n = {}, {}, {}, None, None
    tfd = {}
    for e in els:
        if e[0] != "p" or not e[1]:
            continue
        t = e[1]
        mp = part_head(t)
        if mp:
            part = {"I": "mc", "II": "tf", "III": "sa", "IV": "tl"}.get(mp.upper())
            continue
        mq = re.match(r"Câu\s+(\d+)\s*[.:]", t)
        if mq:
            n = int(mq.group(1))
        ma = re.match(r"(?i)\s*(?:Đáp\s*án|ĐA|Chọn(?:\s+đáp\s+án)?)\s*(?:đúng)?\s*[:：.]?\s*(\S.*)$", t)
        if ma and n is not None:
            v = ma.group(1).strip()
            if part in (None, "mc") and re.fullmatch(r"[ABCD]\b.*", v) and len(v) <= 3:
                mc[n] = v[0]
            elif part == "sa":
                sa[n] = v[:40]
            continue
        mi = re.match(r"([a-d])\s*[).]", t)
        if mi and part in (None, "tf") and n is not None:
            mv = re.search(r"[(\[:→\-–]\s*(Đúng|Sai)\s*[)\]]?\s*\.?$", t)
            if mv:
                tfd.setdefault(n, {})[mi.group(1)] = mv.group(1) == "Đúng"
    for k, d in tfd.items():
        if len(d) >= 2:
            tf[k] = "".join("Đ" if d[L] else "S" for L in sorted(d))
    return mc, tf, sa


def _parse_format(els):
    """Đáp án trắc nghiệm được đánh dấu bằng gạch chân / màu / tô sáng ở chữ A–D (đúng một đáp án mỗi câu)."""
    mc, part, n = {}, None, None
    flagged = {}
    for e in els:
        if e[0] != "p" or not e[1]:
            continue
        t = e[1]
        mp = part_head(t)
        if mp:
            part = mp.upper()
            continue
        mq = re.match(r"Câu\s+(\d+)\s*[.:]", t)
        if mq:
            n = int(mq.group(1))
        if part not in (None, "I") or n is None:
            continue
        pos = 0
        for txt, fl in e[2]:
            for m in re.finditer(r"(?<![%s])([A-D])\s*[.)]" % _ALPHA, txt):
                f = bool(fl & {"u", "c", "h"})
                flagged.setdefault(n, {})
                flagged[n][m.group(1)] = flagged[n].get(m.group(1), False) or f
    for k, d in flagged.items():
        hot = [L for L, f in d.items() if f]
        if len(d) >= 3 and len(hot) == 1:
            mc[k] = hot[0]
    return mc


TL_KEY_CHARS = 1500        # độ dài tối đa đáp án mẫu / gợi ý chấm mỗi câu tự luận


def _clean_cell(t):
    return re.sub(r"[\u200b\u200c\u200d\ufeff]", "", t or "").strip()


_SUB = str.maketrans("0123456789+-", "₀₁₂₃₄₅₆₇₈₉₊₋")
_SUP = str.maketrans("0123456789+-", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻")
_METALS = {"Li", "Na", "K", "Mg", "Ca", "Ba", "Al", "Zn", "Fe", "Cu", "Ag", "Cr", "Mn", "Ni", "Pb", "Sn", "Co", "Hg", "Au", "Pt", "Sr", "Be", "Cd"}
_CHARGE = re.compile(r"(?P<head>[A-Z][a-z]?|[)\]])(?P<d>\d*)(?P<s>[+-])(?![A-Za-z0-9(\[])")
_INDEX = re.compile(r"(?P<el>[A-Z][a-z]?|[)\]])(?P<n>\d+)")


def format_chem(text):
    """Đổi công thức hóa học gõ thường sang chỉ số dưới/trên: H2O -> H₂O, (NH4)2CO3 -> (NH₄)₂CO₃, Fe3+ -> Fe³⁺, SO42- -> SO₄²⁻, NH4+ -> NH₄⁺.
    Hệ số đứng trước (2HCl) và đơn vị (cm3) được giữ nguyên."""
    def charge(m):
        head, d, sg = m.group("head"), m.group("d"), m.group("s")
        if not d:
            return head + sg.translate(_SUP)
        if len(d) >= 2:
            return head + d[:-1].translate(_SUB) + (d[-1] + sg).translate(_SUP)
        if head in _METALS or head in ")]":                   # Fe3+, Al3+, [Cu(NH3)4]2+: số là điện tích
            return head + (d + sg).translate(_SUP)
        return head + d.translate(_SUB) + sg.translate(_SUP)  # NH4+, NO3-: số là chỉ số, dấu là điện tích
    t = _CHARGE.sub(charge, text or "")
    return _INDEX.sub(lambda m: m.group("el") + m.group("n").translate(_SUB), t)


def extract_essay_key(region):
    """Đáp án mẫu / hướng dẫn chấm tự luận trong phần đáp án: {số câu: chữ}. Đọc bảng (cột 'Hướng dẫn chấm' hoặc 'Đáp án', gộp các ý 2.1, 2.2…) hoặc các dòng 'Câu N: …' sau tiêu đề Tự luận."""
    out, inside, cur = {}, False, None
    def add(n, txt):
        txt = re.sub(r"\s+", " ", _clean_cell(txt))
        if txt:
            out[n] = (out.get(n, "") + (" " if out.get(n) else "") + txt)
    for e in region:
        if e[0] == "p":
            t = e[1]
            ph = part_head(t) if t else None
            if ph:
                inside = PART_NAMES.get(ph.upper()) == "tl"
                cur = None
                continue
            if not inside or not t:
                continue
            m = re.match(r"(?i)^Câu\s*(\d{1,2})\s*[.:)\-–]?\s*(.*)$", t)
            if m:
                cur = int(m.group(1))
                add(cur, m.group(2))
            elif cur is not None:
                add(cur, t)
        elif e[0] == "t" and inside:
            rows = [[_clean_cell(c) for c in r] for r in e[1] if any(_clean_cell(c) for c in r)]
            col = None
            for r in rows[:2]:
                for j, c in enumerate(r):
                    if re.search(r"(?i)hướng\s*dẫn|đáp\s*án|lời\s*giải", c):
                        col = j
                        break
                if col is not None:
                    break
            for r in rows:
                m = re.match(r"^(?:Câu\s*)?(\d{1,2})(?:\.(\d+))?\s*(?:\(.*)?$", r[0].strip(), re.I) if r else None
                if not m:
                    continue
                j = col if col is not None else (2 if len(r) >= 4 else len(r) - 1)
                if j >= len(r) or j == 0:
                    continue
                txt = r[j]
                if txt:
                    add(int(m.group(1)), (f"[{m.group(1)}.{m.group(2)}] " if m.group(2) else "") + txt)
    return {n: format_chem(v)[:TL_KEY_CHARS] for n, v in out.items()}


def extract_key_els(els):
    """Tìm đáp án trong danh sách phần tử (Word hoặc văn bản từ PDF)."""
    km = _key_marker(els)
    has_q = any(e[0] == "p" and re.match(r"Câu\s+\d+\s*[.:]", e[1]) for e in els)
    res = {"mc": {}, "tf": {}, "sa": {}, "tl": {}, "marker": km, "src": []}
    layers = []
    if km is not None:
        layers.append(("bảng/danh sách đáp án cuối đề", _parse_key_region(els[km + 1:])))
    elif not has_q:                                          # file chỉ có đáp án, không có tiêu đề
        layers.append(("file đáp án", _parse_key_region(els)))
    layers.append(("dòng đáp án dưới từng câu", _parse_inline(els[:km] if km is not None else els)))
    layers.append(("đáp án đánh dấu trong đề", (_parse_format(els[:km] if km is not None else els), {}, {})))
    res["tl"] = extract_essay_key(els[km + 1:] if km is not None else els) if (km is not None or not has_q) else {}
    if res["tl"]:
        res["src"].append("đáp án tự luận")
    for name, (mc, tf, sa) in layers:
        got = False
        for k, d in (("mc", mc), ("tf", tf), ("sa", sa)):
            for n, v in d.items():
                if n not in res[k]:
                    res[k][n] = v
                    got = True
        if got:
            res["src"].append(name)
    return res


def extract_key(data):
    """Tìm đáp án trong file Word. Trả về {'mc':{n:'B'}, 'tf':{n:'ĐSĐS'}, 'sa':{n:'12,5'}, 'marker': chỉ số|None, 'src': [...]}."""
    els, _, _ = docx_elements(data)
    return extract_key_els(els)


def text_elements(text):
    return [("p", ln.strip(), []) for ln in text.splitlines() if ln.strip()]


def pdf_text(data):
    """Chữ trong PDF (PDF có lớp chữ; ảnh quét không đọc được). Cần thư viện pypdf."""
    from io import BytesIO
    try:
        from pypdf import PdfReader
    except ImportError:
        raise Denied("Máy chủ chưa cài pypdf nên chưa đọc được PDF (thêm pypdf vào requirements.txt).")
    try:
        return "\n".join((pg.extract_text() or "") for pg in PdfReader(BytesIO(data)).pages)
    except Exception:
        raise Denied("Không đọc được file PDF này.")


def essay_count(els):
    """Số câu tự luận: các 'Câu N' sau tiêu đề phần IV / Tự luận (đề hoặc bảng thang điểm trong file đáp án)."""
    inside, nums = False, set()
    for e in els:
        cells = [e[1]] if e[0] == "p" else [c for r in e[1] for c in r]
        for c in cells:
            c = (c or "").strip()
            ph = part_head(c) if e[0] == "p" else None
            if ph:
                inside = PART_NAMES.get(ph.upper()) == "tl"
                continue
            if inside:
                m = re.match(r"Câu\s*(\d+)", c, re.I)
                if m:
                    nums.add(int(m.group(1)))
    return len(nums)


def analyze_key_file(name, data):
    """Đọc đáp án từ file .docx / .pdf / .txt: {'struct', 'key', 'src'}."""
    ext = ext_of(name)
    if ext == "docx":
        a = analyze_docx(data)
        return {"struct": a["struct"], "key": a["key"], "src": a["src"]}
    if ext == "pdf":
        text = pdf_text(data)
    elif ext == "txt":
        text = data.decode("utf-8", "ignore")
    else:
        raise Denied("Chỉ đọc file .docx, .pdf hoặc .txt.")
    els = text_elements(text)
    r = extract_key_els(els)
    km = _key_marker(els)
    has_q = any(e[0] == "p" and re.match(r"Câu\s+\d+\s*[.:]", e[1]) for e in els)
    if not r["mc"] and (km is not None or not has_q):         # PDF làm phẳng bảng: mỗi ô một dòng (đề không có phần đáp án thì không đoán, kẻo lấy nhầm "A. 3  B. 6" làm đáp án)
        flat = " ".join(e[1] for e in els) + " "
        if km is not None:
            flat = " ".join(e[1] for e in els[km + 1:]) + " "
        m = re.search(r"Câu\s+((?:\d{1,2}\s+){3,})Đáp\s*án\s+((?:[A-D]\s+){3,})", flat)
        if m:
            ns, ls = m.group(1).split(), m.group(2).split()
            if len(ns) == len(ls):
                r["mc"] = {int(n): L for n, L in zip(ns, ls)}
                r["src"].append("bảng đáp án trong PDF")
        if not r["mc"]:
            pairs = re.findall(r"(?<![%s])(\d{1,2})\s*[.:\-–)]?\s+([ABCD])(?![%s])" % (_ALPHA, _ALPHA), flat)
            if len(pairs) >= 3:
                r["mc"] = {int(n): L for n, L in pairs}
                r["src"].append("danh sách đáp án trong PDF")
    st_ = detect_structure(text)
    st_["tl"] = max(st_["tl"], essay_count(els))
    return {"struct": st_, "key": {k: r[k] for k in ("mc", "tf", "sa", "tl")}, "src": r["src"]}


def key_only(data):
    """File chỉ có đáp án (không có câu hỏi trước phần đáp án)."""
    els, _, _ = docx_elements(data)
    km = _key_marker(els)
    if km is None:
        return False
    before = els[:km]
    texts = [e[1].strip() for e in before if e[0] == "p" and e[1].strip()]
    if any(re.match(r"(?i)\s*(?:Câu|Question)\s*\d+", t) or re.match(r"\s*\d{1,3}\s*[.)]\s*\S", t) for t in texts):
        return False                                   # còn câu hỏi đánh số bằng chữ ("Câu 1.", "Câu 1 (NB):", "Câu1.", "1.")
    if any(re.match(r"\s*[A-D]\s*[.)]\s*\S", t) for t in texts):
        return False                                   # có các dòng đáp án A. B. C. D. -> là đề
    if any(e[0] == "t" for e in before) and len(texts) >= 2:
        return False                                   # có bảng cùng chữ phía trên: là đề (số câu do Word tự đánh nên không có chữ "Câu")
    return len(texts) < 6                              # đề thật (kể cả đánh số tự động của Word) có nhiều đoạn chữ trước phần đáp án


def strip_key_docx(data):
    """Bản dành cho học sinh: cắt từ tiêu đề phần đáp án đến hết tài liệu. None nếu không cắt được."""
    import zipfile
    from io import BytesIO
    els, spans, xml = docx_elements(data)
    km = _key_marker(els)
    if km is None or km >= len(spans) or spans[km][0] != "p":
        return None
    cut = spans[km][1]
    tail = next((a for kind, a, b in spans[km:] if kind == "sect"), None)
    end = tail if tail is not None else xml.find("</w:body>")
    if end < 0:
        return None
    new = xml[:cut] + xml[end:]
    zin = zipfile.ZipFile(BytesIO(data))
    out = BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zo:
        for it in zin.infolist():
            zo.writestr(it, new.encode("utf-8") if it.filename == "word/document.xml" else zin.read(it.filename))
    return out.getvalue()


def pdf_page_texts(data):
    """Chữ của từng trang PDF (PDF ảnh quét cho chuỗi rỗng). Cần pypdf."""
    from io import BytesIO
    try:
        from pypdf import PdfReader
    except ImportError:
        raise Denied("Máy chủ chưa cài pypdf nên chưa đọc được PDF (thêm pypdf vào requirements.txt).")
    try:
        return [(pg.extract_text() or "") for pg in PdfReader(BytesIO(data)).pages]
    except Exception:
        raise Denied("Không đọc được file PDF này.")


def strip_pdf_from(data, first_key_page):
    """Bản PDF dành cho học sinh: giữ các trang trước trang đáp án (first_key_page tính từ 0). None nếu không cắt được."""
    from io import BytesIO
    from pypdf import PdfReader, PdfWriter
    try:
        r = PdfReader(BytesIO(data))
        if not 0 < first_key_page < len(r.pages):
            return None
        w = PdfWriter()
        for i in range(first_key_page):
            w.add_page(r.pages[i])
        out = BytesIO()
        w.write(out)
        return out.getvalue()
    except Exception:
        return None


def clean_pdf_marks(data, limit=2_800_000, skip_top=0.06, skip_title=0.22):
    """Bản PDF cho học sinh: xóa các nét viết tay MÀU (bút đỏ, xanh, lục, tô vàng/lục) ra khỏi PDF đề đã in/quét.
    Chữ đen của đề được giữ; nét viết tay màu đen/xám thì không phân biệt được nên vẫn còn. Trả về PDF mới (mỗi trang là ảnh xám) hoặc None nếu không làm được."""
    from io import BytesIO
    try:
        import pypdfium2 as pdfium
        from PIL import Image, ImageChops, ImageFilter
    except ImportError:
        return None
    try:
        pdf = pdfium.PdfDocument(data)
        n = len(pdf)
        if not n or n > 40:
            return None
        for scale, q in ((1.5, 68), (1.3, 58), (1.1, 50)):
            pages = []
            for i in range(n):
                im = pdf[i].render(scale=scale).to_pil().convert("RGB")
                h_, s_, v_ = im.convert("HSV").split()
                core = ImageChops.multiply(s_.point(lambda x: 255 if x >= 100 else 0), v_.point(lambda x: 255 if x >= 100 else 0))      # nét bút màu
                grow = ImageChops.multiply(core.filter(ImageFilter.MaxFilter(5)), v_.point(lambda x: 255 if x >= 140 else 0))         # viền mờ quanh nét, không đụng chữ đen
                mask = ImageChops.lighter(core, grow)
                top = int(im.height * (skip_title if i == 0 else skip_top))      # trang 1: giữ khối tiêu đề (số đề, tên trường); các trang: giữ dòng đầu trang
                mask.paste(0, (0, 0, im.width, top))
                im.paste((255, 255, 255), mask=mask)
                pages.append(im.convert("L"))
            out = BytesIO()
            pages[0].save(out, "PDF", save_all=True, append_images=pages[1:], resolution=72 * scale, quality=q)
            if out.tell() <= limit:
                return out.getvalue()
        return None
    except Exception:
        return None


def analyze_pdf_exam(data):
    """Phân tích PDF đề (có lớp chữ): số câu, đáp án đọc được, và nếu file gồm cả đề lẫn đáp án thì cắt phần đáp án ra khỏi bản học sinh.
    Trả về cùng dạng với analyze_docx, thêm 'scanned' (PDF ảnh quét, không có chữ), 'pages', 'kept_pages'."""
    texts = pdf_page_texts(data)
    base = analyze_key_file("de.pdf", data)
    info = {**base, "key_only": False, "has_marker": False, "stripped": None,
            "scanned": not "".join(texts).strip(), "pages": len(texts), "kept_pages": 0}
    if info["scanned"]:
        return info
    q_seen = 0
    for i, t in enumerate(texts):
        lines = [x.strip() for x in t.splitlines() if x.strip()]
        for k, ln in enumerate(lines):
            if re.match(r"Câu\s+\d+\s*[.:]", ln):
                q_seen += 1
            if KEY_MARK.match(ln) and len(ln) <= 100 and not re.search(r"[:：]\s*(?:[A-D]\b|[-\d])", ln):
                if q_seen == 0:                                   # chưa có câu hỏi nào trước tiêu đề đáp án: file chỉ có đáp án
                    info["key_only"] = i == 0
                    return info
                info["has_marker"] = True
                if k <= 2 and i > 0:                              # tiêu đề đáp án ở đầu trang: cắt nguyên từ trang này
                    info["stripped"] = strip_pdf_from(data, i)
                    info["kept_pages"] = i if info["stripped"] else 0
                return info                                       # tiêu đề giữa trang: không cắt được nửa trang, báo giáo viên
    return info


def cfg_from_key(key, struct):
    """Ghép đáp án đọc được với số câu của đề thành cấu hình phiếu. Số câu nối tiếp (19-22, 23-28) được dịch về 1…; đáp án vượt số câu của đề bị bỏ."""
    def shift(d):
        if d and 1 not in d:
            off = min(d) - 1
            return {n - off: v for n, v in d.items()}
        return d
    mc, tf, sa = dict(key["mc"]), shift(dict(key["tf"])), shift(dict(key["sa"]))
    out = {}
    for k, d in (("mc", mc), ("tf", tf), ("sa", sa)):
        n = struct.get(k, 0)
        if n:
            d = {i: v for i, v in d.items() if i <= n}
        else:
            n = max(d, default=0)
        out[k] = [d.get(i, "") for i in range(1, n + 1)]
    tlk = key.get("tl", {}) or {}
    ntl = int(struct.get("tl", 0) or 0) or max(tlk, default=0)
    out["tl"] = [tlk.get(i, "") for i in range(1, ntl + 1)]         # tự luận không tự chấm: chỉ là đáp án mẫu/gợi ý chấm để giáo viên xem
    return out


def key_debug(name, data, limit=70):
    """Văn bản cho giáo viên xem app đã nhìn thấy gì trong phần đáp án của file (để đối chiếu khi đọc sai)."""
    ext = ext_of(name)
    if ext == "docx":
        els, _, _ = docx_elements(data)
        km = _key_marker(els)
        has_q = any(e[0] == "p" and re.match(r"Câu\s+\d+\s*[.:]", e[1]) for e in els)
        region = els[km + 1:] if km is not None else (els if not has_q else [])
        lines = []
        for e in region:
            if e[0] == "t":
                lines += [" | ".join(r) for r in e[1] if any(c.strip() for c in r)]
            elif e[1]:
                lines.append(e[1])
    else:
        try:
            text = pdf_text(data) if ext == "pdf" else data.decode("utf-8", "ignore")
        except Denied:
            text = ""
        lines = [x for x in text.splitlines() if x.strip()]
        els = text_elements(text)
        km = _key_marker(els)
        if km is not None:
            lines = [e[1] for e in els[km + 1:]]
    if not lines:
        return "(Không thấy phần đáp án trong file: không có tiêu đề ĐÁP ÁN / HƯỚNG DẪN CHẤM.)"
    return "\n".join(lines[:limit]) + ("\n…" if len(lines) > limit else "")


def analyze_docx(data):
    """Phân tích một file Word đề: số câu từng phần, đáp án có sẵn, file chỉ-đáp-án, bản học sinh đã cắt đáp án."""
    key = extract_key(data)
    st_ = detect_structure(docx_text(data))
    st_["tl"] = max(st_["tl"], essay_count(docx_elements(data)[0]))
    return {"struct": st_, "key": {k: key[k] for k in ("mc", "tf", "sa", "tl")}, "src": key["src"],
            "key_only": key_only(data), "has_marker": key["marker"] is not None,
            "stripped": strip_key_docx(data) if key["marker"] is not None else None}


# ---------------- Bài nộp ----------------
def add_submission(auth, aid, q, topic, given, result, attempt, hints, ts):
    """Chỉ học sinh đã đăng nhập mới ghi được bài nộp, và luôn ghi dưới tên chính mình."""
    if not is_student(auth):
        raise Denied("Cần đăng nhập học sinh để nộp bài.")
    hs.tbl_append("submissions", SUB_H, [aid or "", auth["cls"], auth["key"], ts, qkey(q), q["k"], topic, str(given)[:200],
                                         result, attempt, hints])


def submissions(auth, aid=None, code=None, student=None, force=False):
    """Giáo viên đọc mọi bài nộp; học sinh chỉ đọc bài nộp của chính mình (bị ép lọc theo tên mình)."""
    if is_student(auth):
        if (code and norm_code(code) != auth["cls"]) or (student and hs.slug(student) != hs.slug(auth["key"])):
            raise Denied("Không có quyền xem bài nộp của học sinh khác.")
        code, student = auth["cls"], auth["key"]
    elif not is_teacher(auth):
        raise Denied("Cần đăng nhập.")
    mine = owned_codes(auth) if is_teacher(auth) else None
    out = []
    for r in hs.tbl_read("submissions", SUB_H, force=force):
        r = r + [""] * (11 - len(r))
        if mine is not None and r[1] not in mine:
            continue
        if (aid is None or r[0] == aid) and (code is None or r[1] == norm_code(code)) and (student is None or hs.slug(r[2]) == hs.slug(student)):
            try:
                at, gy = int(r[9] or 1), int(r[10] or 0)
            except ValueError:
                at, gy = 1, 0
            out.append({"aid": r[0], "code": r[1], "student": r[2], "ts": r[3], "q": r[4], "kind": r[5], "topic": r[6],
                        "given": r[7], "result": r[8], "attempt": at, "hints": gy})
    return out


# ---------------- Lịch sử tra cứu (có kiểm tra quyền) ----------------
def read_history(auth, who):
    if is_teacher(auth):
        _need_who(auth, who)
        return hs.load(who)
    _need_own(auth, who)
    return hs.load(who)


def write_history(auth, who, items):
    _need_own(auth, who)
    hs.save(who, items)


def append_history(auth, who, entry):
    _need_own(auth, who)
    hs.append(who, entry)


def clear_history(auth, who, kinds=None):
    """Học sinh KHÔNG được xóa lịch sử tra cứu của chính mình (giáo viên dùng delete_history để xóa dữ liệu cả học sinh)."""
    raise Denied("Học sinh không có quyền xóa lịch sử tra cứu.")


def save_result(auth, who, rid, text):
    _need_own(auth, who)
    return hs.res_put(who, rid, text)


def read_result(auth, who, rid):
    if is_teacher(auth):
        _need_who(auth, who)
        return hs.res_get(who, rid)
    _need_own(auth, who)
    return hs.res_get(who, rid)


def clear_results(auth, who, rids=None):
    """Kết quả đã lưu gắn với lịch sử tra cứu nên học sinh cũng không được xóa."""
    raise Denied("Học sinh không có quyền xóa lịch sử tra cứu.")


def touch_visit(auth, who, ts):
    _need_own(auth, who)
    hs.touch(who, ts)


def history_summary(auth, force=False):
    _need_teacher(auth)
    rows = hs.summary(force=force)
    mine = owned_codes(auth)
    return rows if mine is None else [r for r in rows if _class_of_name(r["name"]) in mine]


def recent_activity(auth, limit=12, force=False):
    """Ai đã truy cập / tra cứu gì gần đây (chỉ giáo viên)."""
    _need_teacher(auth)
    mine = owned_codes(auth)
    if mine is None:
        return hs.recent(limit, force=force)
    return [e for e in hs.recent(max(limit * 20, 200), force=force) if _class_of_name(e["name"]) in mine][:limit]


def delete_history(auth, who):
    _need_who(auth, who)
    hs.delete(who)
    sl = hs.slug(who)
    _purge_files(lambda r: r[4] == HW and hs.slug(r[3]) == sl)   # xóa cả ảnh công thức viết tay của học sinh này


def progress(assignment, subs):
    """{học sinh: {khóa câu: {'ok': bool, 'first': bool, 'tries': n, 'hints': n}}} cho một bài giao."""
    keys = {qkey(q) for q in assignment["questions"]}
    out = {}
    for s in sorted(subs, key=lambda x: (x["ts"], x["attempt"])):
        if s["q"] not in keys:
            continue
        d = out.setdefault(s["student"], {}).setdefault(s["q"], {"ok": False, "first": False, "tries": 0, "hints": 0})
        d["tries"] += 1
        d["hints"] = max(d["hints"], s["hints"])
        if s["result"] == "dung" and not d["ok"]:
            d["ok"] = True
            d["first"] = d["tries"] == 1
    return out


def split_student(full):
    """'Nguyễn An [12A1]' -> ('Nguyễn An', '12A1'). Không có [lớp] thì lớp = ''."""
    full = (full or "").strip()
    if full.endswith("]") and " [" in full:
        n, c = full.rsplit(" [", 1)
        return n.strip(), c[:-1].strip()
    return full, ""


def weak_spots(subs):
    """Thống kê chỗ hay sai: theo chủ đề, dạng bài và câu. Mỗi mục: lượt nộp, lượt sai, số học sinh sai, tỉ lệ sai (%),
    cùng tên và lớp các học sinh đã sai (names, classes)."""
    def agg(keyfn):
        d = {}
        for s in subs:
            k = keyfn(s)
            if not k:
                continue
            x = d.setdefault(k, {"n": 0, "wrong": 0, "wrong_students": set()})
            x["n"] += 1
            if s["result"] != "dung":
                x["wrong"] += 1
                x["wrong_students"].add(s["student"])
        rows = []
        for k, v in d.items():
            who = sorted((split_student(x) for x in v["wrong_students"]), key=lambda t: (t[1].lower(), t[0].lower()))
            rows.append({"key": k, "n": v["n"], "wrong": v["wrong"], "students": len(v["wrong_students"]),
                         "pct": round(100 * v["wrong"] / v["n"]) if v["n"] else 0,
                         "names": [n for n, _ in who], "classes": sorted({c for _, c in who if c}),
                         "who": [f"{n} ({c})" if c else n for n, c in who]})
        return sorted(rows, key=lambda r: (-r["pct"], -r["wrong"]))
    return {"topic": agg(lambda s: s["topic"]), "question": agg(lambda s: s["q"]),
            "kind": agg(lambda s: {"draw": "Vẽ công thức", "name": "Gọi tên"}.get(s["kind"], s["kind"]))}


def weak_by_student(subs):
    """Mỗi học sinh một dòng: tên, lớp, lượt nộp, lượt sai, tỉ lệ sai %, các câu và chủ đề đã sai. Sai nhiều nhất lên đầu."""
    d = {}
    for s in subs:
        x = d.setdefault(s["student"], {"n": 0, "wrong": 0, "qs": [], "topics": {}})
        x["n"] += 1
        if s["result"] != "dung":
            x["wrong"] += 1
            if s["q"] not in x["qs"]:
                x["qs"].append(s["q"])
            if s["topic"]:
                x["topics"][s["topic"]] = x["topics"].get(s["topic"], 0) + 1
    out = []
    for full, v in d.items():
        n, c = split_student(full)
        top = sorted(v["topics"].items(), key=lambda t: (-t[1], t[0]))
        out.append({"name": n, "cls": c or "", "n": v["n"], "wrong": v["wrong"],
                    "pct": round(100 * v["wrong"] / v["n"]) if v["n"] else 0,
                    "questions": v["qs"], "topics": [t for t, _ in top]})
    return sorted(out, key=lambda r: (-r["pct"], -r["wrong"], r["name"].lower()))


def profile(subs, max_tries=3):
    """Thống kê thật từ bài nộp của một học sinh; chưa có bài nộp thì attempts = 0 và accuracy = None.
    done: số câu khác nhau đã làm · finished: số câu đã xong (đúng hoặc hết lượt thử) · solved: số câu đã đúng
    accuracy: % lượt nộp đúng · weak: chủ đề sai nhiều nhất · solved_keys: các câu đã đúng."""
    if not subs:
        return {"attempts": 0, "done": 0, "finished": 0, "solved": 0, "accuracy": None, "weak": [], "solved_keys": []}
    solved = {s["q"] for s in subs if s["result"] == "dung"}
    tries = {}
    for s in subs:
        tries[s["q"]] = max(tries.get(s["q"], 0), s["attempt"])
    finished = solved | {q for q, n in tries.items() if n >= max_tries}
    right = sum(1 for s in subs if s["result"] == "dung")
    by = {}
    for s in subs:
        if not s["topic"]:
            continue
        d = by.setdefault(s["topic"], {"n": 0, "wrong": 0})
        d["n"] += 1
        d["wrong"] += 0 if s["result"] == "dung" else 1
    weak = sorted(({"topic": t, "n": v["n"], "wrong": v["wrong"], "pct": round(100 * v["wrong"] / v["n"])} for t, v in by.items() if v["wrong"]),
                  key=lambda r: (-r["pct"], -r["wrong"], r["topic"]))
    return {"attempts": len(subs), "done": len(tries), "finished": len(finished), "solved": len(solved),
            "accuracy": round(100 * right / len(subs)), "weak": weak, "solved_keys": sorted(solved)}


# ---------------- AI đề xuất hoạt động từ tài liệu (chỉ là bản nháp, giáo viên duyệt) ----------------
ACT_TYPES = ["Đọc tài liệu", "Xem video", "Trắc nghiệm", "Tự luận", "Điền khuyết", "Cân bằng phương trình", "Phân tích cấu trúc phân tử", "Nhận diện chất",
             "Bài tập vận dụng", "Báo cáo thí nghiệm", "Sản phẩm học tập", "Kiểm tra cuối bài"]
_AUTO_BY_TYPE = {"Tự luận": AUTO_FILE, "Báo cáo thí nghiệm": AUTO_FILE, "Sản phẩm học tập": AUTO_FILE, "Bài tập vận dụng": AUTO_FILE}


def ai_prompt(text, max_chars=14000):
    return ("Bạn là giáo viên Hóa học phổ thông giàu kinh nghiệm. Dưới đây là tài liệu học tập giáo viên tải lên. Hãy đề xuất chia thành 3-7 hoạt động học tập độc lập, "
            "theo thứ tự hợp lý. Chỉ dựa vào nội dung tài liệu, không bịa kiến thức ngoài tài liệu. Trả về DUY NHẤT một JSON dạng:\n"
            '{"hoat_dong": [{"name": "tên ngắn", "type": "một trong: ' + "; ".join(ACT_TYPES) + '", "goal": "mục tiêu học tập", "desc": "hướng dẫn thực hiện (dưới 250 ký tự)", '
            '"mins": số phút, "max": điểm tối đa, "weight": trọng số (số dương), "pass_pct": ngưỡng đạt 0-100, "topic": "chủ đề Hóa học", '
            '"level": "nb | th | vd (nhận biết, thông hiểu, vận dụng)", "questions": [{"q": "câu hỏi", "options": ["A. ...", "B. ..."] hoặc [], "answer": "đáp án", "level": "nb | th | vd"}]}]}\n'
            "Hoạt động Đọc tài liệu và Xem video không cần câu hỏi trừ khi cần kiểm tra hiểu nội dung. Mỗi hoạt động có câu hỏi: 2-5 câu.\n\nTÀI LIỆU:\n" + str(text)[:max_chars])


def parse_ai_activities(raw):
    """Đọc JSON AI trả về, làm sạch và giới hạn giá trị. Trả về (danh sách hoạt động cho bảng soạn, {tên: [câu hỏi nháp]}). Lỗi định dạng -> ValueError."""
    t = re.sub(r"^```(?:json)?|```$", "", str(raw or "").strip(), flags=re.M).strip()
    try:
        data = json.loads(t[t.index("{"): t.rindex("}") + 1])
        items = data["hoat_dong"]
    except (ValueError, KeyError, TypeError):
        raise ValueError("AI trả về nội dung không đúng định dạng.")
    acts, qs = [], {}
    for it in items[:10]:
        if not isinstance(it, dict) or not clean_name(str(it.get("name", ""))):
            continue
        typ = it.get("type") if it.get("type") in ACT_TYPES else "Bài tập vận dụng"
        name = clean_name(str(it["name"]))[:80]
        acts.append({"name": name, "type": typ, "goal": str(it.get("goal", ""))[:200], "desc": str(it.get("desc", ""))[:300], "mins": max(0, min(int(_f(it.get("mins"), 10)), 120)),
                     "max": max(0, min(_f(it.get("max"), 10), 100)), "weight": max(0.1, min(_f(it.get("weight"), 1), 10)), "pass_pct": max(0, min(_f(it.get("pass_pct"), 50), 100)),
                     "topic": str(it.get("topic", ""))[:60], "level": it.get("level") if it.get("level") in LEVEL_W else "th", "req": True, "tries": 0, "auto": _AUTO_BY_TYPE.get(typ, AUTO_NONE), "due": ""})
        qs[name] = [{"q": str(q.get("q", ""))[:400], "options": [str(o)[:200] for o in (q.get("options") or [])][:6], "answer": str(q.get("answer", ""))[:200],
                     "level": q.get("level") if q.get("level") in LEVEL_W else "th"} for q in (it.get("questions") or [])[:8] if isinstance(q, dict) and q.get("q")]
    if not acts:
        raise ValueError("AI không đề xuất được hoạt động nào từ tài liệu này.")
    return acts, qs


# ---------------- Trắc nghiệm trong từng hoạt động, tài liệu riêng, lưu mức thành thạo ----------------
def set_questions(auth, aid, n, qs):
    """Giáo viên đặt câu hỏi cho hoạt động loại quiz. Mỗi câu: q, options (rỗng = trả lời ngắn), answer ('B' hoặc đáp án; ngắn thì nhiều cách viết cách nhau ;), level."""
    _need_teacher(auth)
    _need_aid(auth, aid)
    if not _find_asg(aid):
        raise Denied("Không tìm thấy bài giao.")
    keep = [r for r in hs.tbl_read("activity_questions", QUES_H, force=True) if not ((r + [""])[0] == aid and (r + ["", ""])[1] == str(n))]
    i = 0
    for q in qs or []:
        if not str(q.get("q", "")).strip() or not str(q.get("answer", "")).strip():
            continue
        i += 1
        opts = [str(o).strip()[:200] for o in (q.get("options") or []) if str(o).strip()][:6]
        opts = [o if re.match(r"^[A-F][\.\):]", o) else f"{chr(65 + j)}. {o}" for j, o in enumerate(opts)]
        keep.append([aid, n, i, json.dumps({"q": str(q["q"]).strip()[:400], "options": opts, "answer": str(q["answer"]).strip()[:200],
                                            "level": q.get("level") if q.get("level") in LEVEL_W else "th"}, ensure_ascii=False)])
    hs.tbl_write("activity_questions", QUES_H, keep)
    return i


def questions(auth, aid, n, force=False):
    """Câu hỏi của hoạt động. Học sinh không nhận được đáp án."""
    asg = _find_asg(aid)
    if not asg or not (is_teacher(auth) or (is_student(auth) and auth["cls"] == asg[1])):
        raise Denied("Không có quyền xem câu hỏi.")
    out = []
    for r in hs.tbl_read("activity_questions", QUES_H, force=force):
        r = r + [""] * (4 - len(r))
        if r[0] == aid and r[1] == str(n):
            try:
                q = json.loads(r[3])
            except ValueError:
                continue
            out.append(q if is_teacher(auth) else {k: v for k, v in q.items() if k != "answer"})
    return out


def _right(q, given):
    given = str(given or "").strip()
    if q["options"]:
        return bool(given) and given[:1].upper() == q["answer"].strip()[:1].upper()
    return _sa_match(given, q["answer"])


def submit_quiz(auth, aid, n, answers, now, allow_blank=False):
    """Học sinh nộp bài trắc nghiệm của hoạt động. Chấm ở máy chủ, chặn quá số lần, không lộ đáp án. Trả về {'pct','right':[bool]}."""
    if not is_student(auth):
        raise Denied("Cần đăng nhập học sinh.")
    act = next((x for x in activities(auth, aid) if x["n"] == n and x["auto"] == AUTO_QUIZ), None)
    qs = [q for q in questions(teacher_view(), aid, n)] if act else []
    if not act or not qs:
        raise Denied("Hoạt động này chưa có câu hỏi.")
    ans = [str((answers or [])[i] if i < len(answers or []) else "").strip()[:60] for i in range(len(qs))]
    if any(not x for x in ans) and not allow_blank:      # micro-quiz: câu hết giờ chưa trả lời tính là sai
        raise Denied("Chưa trả lời hết các câu: câu " + ", ".join(str(i + 1) for i, x in enumerate(ans) if not x) + ".")
    right = [_right(q, g) for q, g in zip(qs, ans)]
    pct = round(100 * sum(right) / len(qs))
    with _SUBMIT_LOCK:
        used = sum(1 for r in hs.tbl_read("activity_attempts", ATTEMPT_H, force=True) if (r + [""] * 4)[0] == aid and r[1] == str(n) and hs.slug(r[3]) == hs.slug(auth["key"]))
        if act["tries"] and used >= act["tries"]:
            raise Denied(f"Em đã dùng hết {act['tries']} lần làm hoạt động này. Hãy nhờ giáo viên cho làm lại.")
        hs.tbl_append("activity_attempts", ATTEMPT_H, [aid, n, auth["cls"], auth["key"], "", now, "", pct, json.dumps({"q": [i + 1 for i, ok in enumerate(right) if not ok], "a": ans}),
                                                        "1" if act["due"] and now[:10] > act["due"] else "0"])
    refresh_mastery(auth, aid, now)
    return {"pct": pct, "right": right}


def teacher_view():
    return {"role": TEACHER}


def refresh_mastery(auth, aid, now=""):
    """Tính lại và lưu mức thành thạo theo chủ đề của học sinh cho bài này (bảng KnowledgeMastery). Lỗi lưu không làm hỏng việc nộp bài."""
    try:
        acts, st = activity_states(auth, aid)
        m, _ = mastery(acts, st.get(hs.slug(auth["key"]), {}))
        keep = [r for r in hs.tbl_read("knowledge_mastery", MAST_H) if not ((r + [""] * 3)[2] == aid and hs.slug(r[0]) == hs.slug(auth["key"]))]
        keep += [[auth["key"], auth["cls"], aid, t, "" if v["pct"] is None else v["pct"], v["n"], now] for t, v in m.items()]
        hs.tbl_write("knowledge_mastery", MAST_H, keep)
    except (OSError, Denied):
        pass


def set_activity_files(auth, aid, n, ids):
    _need_teacher(auth)
    _need_aid(auth, aid)
    keep = [r for r in hs.tbl_read("activity_files", ALINK_H, force=True) if not ((r + [""])[0] == aid and (r + ["", ""])[1] == str(n))]
    hs.tbl_write("activity_files", ALINK_H, keep + [[aid, n, i] for i in ids])


def activity_files(aid, n):
    return {(r + ["", "", ""])[2] for r in hs.tbl_read("activity_files", ALINK_H) if (r + [""])[0] == aid and (r + ["", ""])[1] == str(n)}


def submit_activity_file(auth, aid, n, name, mime, data, now):
    """Học sinh nộp tệp cho đúng một hoạt động (loại nộp tệp). Trả về id tệp."""
    act = next((x for x in activities(auth, aid) if x["n"] == n and x["auto"] == AUTO_FILE), None)
    if not is_student(auth) or not act:
        raise Denied("Hoạt động này không nhận tệp nộp.")
    fid = add_file(auth, aid, SUBF, name, mime, data, now)
    hs.tbl_append("activity_subs", ASUB_H, [aid, n, fid, auth["key"]])
    return fid


def activity_submission_files(auth, aid, n, student=None):
    """Các tệp đã nộp cho hoạt động n. Học sinh chỉ thấy của mình; giáo viên lọc theo học sinh (hoặc tất cả)."""
    acts = activities(auth, aid)
    subs = {(r + [""] * 4)[2]: int(r[1]) for r in hs.tbl_read("activity_subs", ASUB_H) if (r + [""] * 4)[0] == aid and r[1].isdigit()}
    first = next((x["n"] for x in acts if x["auto"] == AUTO_FILE), None)
    if is_student(auth):
        student = auth["key"]
    return [m for m in list_files(auth, aid, kind=SUBF) if subs.get(m["id"], first) == n and (not student or hs.slug(m["student"]) == hs.slug(student))]


# ---------------- AI chấm lỗi sai cho bài nộp tệp (bản nháp, giáo viên quyết định điểm) ----------------
def review_prompt(act):
    return ("Bạn là giáo viên Hóa học phổ thông, chấm bài làm của học sinh và chỉ ra LỖI SAI. Hoạt động: \"%s\" (loại: %s; chủ đề: %s; mức: %s). Mục tiêu: %s. Yêu cầu của hoạt động: %s. "
            "Ngưỡng đạt: %d%%. Hãy đọc bài làm đính kèm và trả về DUY NHẤT một JSON: "
            '{"diem_de_xuat": số 0-100, "tong_quan": "nhận xét 1-3 câu", "loi_sai": [{"vi_tri": "vị trí/câu/đoạn bị sai", "loi": "lỗi gì", "giai_thich": "vì sao sai, đáp án đúng nên là gì", '
            '"goi_y_sua": "cách sửa", "muc_do": "nhe | vua | nang"}], "diem_tot": ["ý làm tốt"], "can_giao_vien_kiem_tra": ["nội dung AI không chắc chắn"]}. '
            "Chỉ nhận xét dựa trên nội dung bài; không bịa. Nếu không chắc về kiến thức Hóa học (công thức, phương trình, điều kiện phản ứng) thì ghi vào can_giao_vien_kiem_tra thay vì kết luận sai. "
            "Nếu bài trống/không đọc được thì loi_sai rỗng và nói rõ trong tong_quan." % (act["name"], act["type"] or "khác", act["topic"] or "chưa ghi", {"nb": "nhận biết", "th": "thông hiểu", "vd": "vận dụng"}[act["level"]],
                                                                                        act["goal"] or "chưa ghi", act["desc"] or "chưa ghi", int(act["pass_pct"])))


def clean_review(raw):
    """Làm sạch JSON của AI: giới hạn số lượng, độ dài và giá trị."""
    if not isinstance(raw, dict):
        raise ValueError("AI trả về không đúng định dạng.")
    s = lambda x, n: str(x or "").strip()[:n]
    errs = [{"vi_tri": s(e.get("vi_tri"), 120), "loi": s(e.get("loi"), 240), "giai_thich": s(e.get("giai_thich"), 400), "goi_y_sua": s(e.get("goi_y_sua"), 300),
             "muc_do": e.get("muc_do") if e.get("muc_do") in ("nhe", "vua", "nang") else "vua"} for e in (raw.get("loi_sai") or [])[:15] if isinstance(e, dict) and (e.get("loi") or e.get("giai_thich"))]
    return {"diem": max(0.0, min(_f(raw.get("diem_de_xuat"), 0), 100)), "tong_quan": s(raw.get("tong_quan"), 500), "loi_sai": errs,
            "diem_tot": [s(x, 200) for x in (raw.get("diem_tot") or [])[:6]], "kiem_tra": [s(x, 200) for x in (raw.get("can_giao_vien_kiem_tra") or [])[:6]]}


def save_review(auth, aid, n, fid, review, now, student=None):
    """Lưu kết quả AI cho một tệp nộp. Học sinh chỉ lưu cho tệp của mình; giáo viên lưu cho học sinh bất kỳ. Ghi đè nếu tệp đã có nhận xét."""
    if is_student(auth):
        student = auth["key"]
    elif not is_teacher(auth) or not student:
        raise Denied("Cần đăng nhập.")
    r = clean_review(review)
    keep = [x for x in hs.tbl_read("activity_reviews", REVIEW_H, force=True) if not ((x + [""] * 4)[0] == aid and x[3] == fid)]
    hs.tbl_write("activity_reviews", REVIEW_H, keep + [[aid, n, student, fid, now, r["diem"], json.dumps(r, ensure_ascii=False)]])
    return r


def reviews(auth, aid, n, student=None):
    """Nhận xét AI của hoạt động n (mới nhất trước). Học sinh chỉ thấy của mình và KHÔNG nhận điểm đề xuất."""
    out = []
    for x in hs.tbl_read("activity_reviews", REVIEW_H):
        x = x + [""] * (7 - len(x))
        if x[0] != aid or x[1] != str(n):
            continue
        if is_student(auth):
            if hs.slug(x[2]) != hs.slug(auth["key"]):
                continue
        elif not is_teacher(auth) or (student and hs.slug(x[2]) != hs.slug(student)):
            continue
        try:
            d = json.loads(x[6])
        except ValueError:
            continue
        out.append({"student": x[2], "fid": x[3], "ts": x[4], **({} if is_student(auth) else {"diem": _f(x[5], 0)}), **{k: v for k, v in d.items() if k != "diem"}})
    return sorted(out, key=lambda r: r["ts"], reverse=True)


# ---------------- Ghi nhớ đăng nhập giáo viên trên thiết bị (mã ký, không chứa mã giáo viên) ----------------
TEACHER_TOKEN_DAYS = 30


def teacher_salt(name):
    for r in _teacher_rows():
        if r[0] == name:
            return r[1][:8]
    return ""


def make_teacher_token(key, who, salt, ts=None):
    """who = '*' (mã chung trong Secrets) hoặc tên giáo viên có mã riêng; salt gắn với mã hiện tại nên đổi mã thì mã ký cũ hết hiệu lực."""
    payload = f"TCH|{who}|{int(ts or time.time())}|{salt}|v1"
    sig = hmac.new(str(key).encode(), payload.encode(), hashlib.sha256).hexdigest()[:24]
    return base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=") + "." + sig


def verify_teacher_token(key, token, shared_code="", now=None):
    """True nếu mã ký hợp lệ, chưa quá hạn và mã giáo viên tương ứng còn nguyên."""
    return parse_teacher_token(key, token, shared_code, now) is not None


def parse_teacher_token(key, token, shared_code="", now=None):
    """(tên hoặc '*', tid) nếu mã ký hợp lệ; ngược lại None."""
    try:
        b, sig = str(token).split(".", 1)
        payload = base64.urlsafe_b64decode(b + "=" * (-len(b) % 4)).decode()
        if not hmac.compare_digest(sig, hmac.new(str(key).encode(), payload.encode(), hashlib.sha256).hexdigest()[:24]):
            return None
        tag, who, ts, salt, ver = payload.split("|")
        if tag != "TCH" or ver != "v1" or (now or time.time()) - int(ts) > TEACHER_TOKEN_DAYS * 86400:
            return None
        if who == "*":
            ok = bool(shared_code) and salt == hashlib.sha256(str(shared_code).encode()).hexdigest()[:8]
        else:
            ok = bool(salt) and salt == teacher_salt(who)
        return (who, tid_of(who, salt)) if ok else None
    except Exception:
        return None


# ---------------- Tùy chọn chống chép bài / chống nhờ AI ngoài (micro-quiz, dấu vết tự học, chế độ tập trung, mã xác nhận phiên) ----------------
OPTS_H = ["id_bai", "json"]
RCPT_H = ["ma", "id_bai", "ma_lop", "hoc_sinh", "thoi_diem", "loai", "tom_tat"]
OPT_DEFAULT = {"micro": False,        # làm từng câu một, xáo trộn, mỗi câu có đồng hồ đếm ngược, không quay lại câu trước
               "sec": 60,             # giây cho mỗi câu khi bật micro-quiz
               "shuffle": True,       # xáo thứ tự câu khác nhau cho từng học sinh
               "focus": False,        # chế độ tập trung: rời trang / chuyển tab thì tự nộp (như bài kiểm tra)
               "trace": False,        # chỉ công nhận hoàn thành khi tài khoản có dấu vết tự học thật
               "min_trace": 1,        # số dấu vết tối thiểu (lượt đăng nhập + tra cứu + câu làm trên ngân hàng đề)
               "lock_clear": False,   # khóa nút Xóa lịch sử của học sinh trong thời gian bài còn hạn
               "feature": ""}         # sản phẩm bắt buộc xuất từ app: "" | "mindmap" | "draw"
SEC_RANGE = (10, 600)


def clean_opts(o):
    o = dict(o or {})
    out = dict(OPT_DEFAULT)
    for k in ("micro", "shuffle", "focus", "trace", "lock_clear"):
        if k in o:
            out[k] = bool(o[k])
    if o.get("feature") in ("mindmap", "draw"):
        out["feature"] = o["feature"]
    for k, (lo, hi) in (("sec", SEC_RANGE), ("min_trace", (1, 50))):
        try:
            out[k] = max(lo, min(int(o.get(k, OPT_DEFAULT[k])), hi))
        except (TypeError, ValueError):
            pass
    return out


def _opts_row(aid, force=False):
    for r in hs.tbl_read("asg_opts", OPTS_H, force=force):
        if r and r[0] == aid:
            try:
                return json.loads((r + [""])[1] or "{}")
            except ValueError:
                return {}
    return None


def get_opts(auth, aid, force=False):
    """Tùy chọn của bài giao. Giáo viên xem bài của mình, học sinh xem bài của lớp mình."""
    asg = _find_asg(aid)
    if not asg:
        return dict(OPT_DEFAULT)
    if is_teacher(auth):
        _need_aid(auth, aid)
    elif not (is_student(auth) and auth["cls"] == asg[1]):
        raise Denied("Không có quyền xem bài giao này.")
    return clean_opts(_opts_row(aid, force))


def set_opts(auth, aid, opts):
    _need_teacher(auth)
    _need_aid(auth, aid)
    if not _find_asg(aid):
        raise Denied("Không tìm thấy bài giao.")
    o = clean_opts(opts)
    rows = [r for r in hs.tbl_read("asg_opts", OPTS_H, force=True) if r and r[0] != aid]
    rows.append([aid, json.dumps(o, ensure_ascii=False)])
    hs.tbl_write("asg_opts", OPTS_H, rows)
    return o


def question_order(aid, key, n, shuffle=True):
    """Thứ tự câu hỏi cho một học sinh: cố định với mỗi (bài, học sinh) nên tải lại trang không đổi, nhưng mỗi em một thứ tự khác."""
    idx = list(range(n))
    if shuffle and n > 1:
        seed = hashlib.sha256(f"{aid}|{hs.slug(key)}".encode()).digest()
        idx.sort(key=lambda i: hashlib.sha256(seed + str(i).encode()).digest())
    return idx


def lock_clear_active(auth, today):
    """True nếu lớp của học sinh đang có bài bật 'khóa xóa lịch sử' mà chưa quá hạn (today dạng YYYY-MM-DD)."""
    if not is_student(auth):
        return False
    for r in hs.tbl_read("asg_opts", OPTS_H):
        if not r or not (r + [""])[1]:
            continue
        asg = _find_asg(r[0])
        if not asg or asg[1] != auth["cls"]:
            continue
        try:
            o = clean_opts(json.loads(r[1]))
        except ValueError:
            continue
        if o["lock_clear"] and (not asg[4] or today <= asg[4]):
            return True
    return False


def delete_opts(aid):
    rows = hs.tbl_read("asg_opts", OPTS_H, force=True)
    keep = [r for r in rows if r and r[0] != aid]
    if len(keep) != len(rows):
        hs.tbl_write("asg_opts", OPTS_H, keep)


# ---- dấu vết tự học ----
def _trace_one(created, key, visit_log, items, subs):
    """Đếm dấu vết thật của một học sinh kể từ lúc bài được giao (created dạng 'YYYY-MM-DD HH:MM')."""
    c = created or ""
    visits = sum(1 for v in visit_log if str(v) >= c)
    lookups = sum(1 for h in items if f'{h.get("d", "")} {h.get("t", "")}'.strip() >= c)
    bank = sum(1 for s in subs if s["ts"] >= c)
    return {"visits": visits, "lookups": lookups, "bank": bank, "total": visits + lookups + bank}


def trace(auth, aid, student=None):
    """Dấu vết tự học của học sinh trong bài giao: lượt đăng nhập, lượt tra cứu, câu làm trên ngân hàng đề (tính từ lúc giao bài)."""
    asg = _find_asg(aid)
    if not asg:
        raise Denied("Không tìm thấy bài giao.")
    if is_student(auth):
        student = auth["key"]
        if auth["cls"] != asg[1]:
            raise Denied("Không có quyền xem.")
    else:
        _need_aid(auth, aid)
        if not student:
            raise Denied("Thiếu tên học sinh.")
    vis = next((x["visit_log"] for x in hs.summary() if x["slug"] == hs.slug(student)), [])
    subs = submissions(auth, student=student) if is_student(auth) else submissions(auth, code=asg[1], student=student)
    t = _trace_one(asg[3], student, vis, hs.load(student), subs)
    o = clean_opts(_opts_row(aid))
    t["need"] = o["min_trace"] if o["trace"] else 0
    t["ok"] = t["total"] >= t["need"]
    return t


def class_traces(auth, aid):
    """Giáo viên: dấu vết tự học của từng học sinh trong lớp của bài giao, kèm trạng thái 'đạt yêu cầu tự học'."""
    asg = _find_asg(aid)
    if not asg:
        raise Denied("Không tìm thấy bài giao.")
    _need_aid(auth, aid)
    o = clean_opts(_opts_row(aid))
    vis = {x["slug"]: x["visit_log"] for x in hs.summary()}
    subs_by = {}
    for s in submissions(auth, code=asg[1]):
        subs_by.setdefault(hs.slug(s["student"]), []).append(s)
    out = []
    for n in students(auth, asg[1]):
        key = identity(asg[1], n)
        sl = hs.slug(key)
        t = _trace_one(asg[3], key, vis.get(sl, []), hs.load(key), subs_by.get(sl, []))
        t.update(name=n, key=key, need=o["min_trace"] if o["trace"] else 0)
        t["ok"] = t["total"] >= t["need"]
        out.append(t)
    return out


# ---- mã xác nhận phiên (Session Receipt) ----
_RC_ALPHA = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def _rc_code(secret, aid, key, kind, now):
    d = hmac.new(str(secret).encode(), f"RCPT|{aid}|{hs.slug(key)}|{kind}|{now}".encode(), hashlib.sha256).digest()
    s = "".join(_RC_ALPHA[b % 32] for b in d[:8])
    return f"{s[:4]}-{s[4:]}"


def issue_receipt(auth, aid, kind, now, summary, secret):
    """Học sinh nhận một mã ngắn gắn với tên, lớp, bài và thời gian làm bài để ghi vào vở / dán vào file nộp. Gọi lại cùng lúc thì trả cùng mã."""
    if not is_student(auth):
        raise Denied("Cần đăng nhập học sinh.")
    asg = _find_asg(aid) if aid else None
    if aid and (not asg or asg[1] != auth["cls"]):
        raise Denied("Không có quyền với bài này.")
    code = _rc_code(secret, aid or "-", auth["key"], kind, now)
    with _SUBMIT_LOCK:
        if not any(r and r[0] == code for r in hs.tbl_read("receipts", RCPT_H, force=True)):
            hs.tbl_append("receipts", RCPT_H, [code, aid or "", auth["cls"], auth["key"], now, kind, str(summary)[:200]])
    return code


def receipts(auth, aid=None, student=None):
    """Mã đã cấp. Học sinh chỉ thấy của mình; giáo viên thấy của lớp mình."""
    mine = owned_codes(auth) if is_teacher(auth) else None
    if not (is_teacher(auth) or is_student(auth)):
        raise Denied("Cần đăng nhập.")
    out = []
    for r in hs.tbl_read("receipts", RCPT_H):
        r = r + [""] * (7 - len(r))
        if not r[0]:
            continue
        if is_student(auth) and hs.slug(r[3]) != hs.slug(auth["key"]):
            continue
        if mine is not None and r[2] not in mine:
            continue
        if (aid is None or r[1] == aid) and (student is None or hs.slug(r[3]) == hs.slug(student)):
            out.append({"code": r[0], "aid": r[1], "cls": r[2], "student": r[3], "ts": r[4], "kind": r[5], "summary": r[6]})
    return sorted(out, key=lambda x: x["ts"], reverse=True)


def verify_receipt(auth, code):
    """Giáo viên nhập mã học sinh ghi: trả về bản ghi (tên, lớp, bài, thời gian) hoặc None nếu mã không có."""
    _need_teacher(auth)
    c = re.sub(r"[^A-Z0-9]", "", str(code).upper())
    c = c[:4] + "-" + c[4:8]
    return next((x for x in receipts(auth) if x["code"] == c), None)
