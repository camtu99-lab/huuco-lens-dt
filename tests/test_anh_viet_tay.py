"""Kiểm thử lưu ảnh công thức viết tay. Chạy: python tests/test_anh_viet_tay.py (làm trên bản sao, không đụng dữ liệu thật)."""
import io, os, shutil, sys, tempfile
src = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
tmp = tempfile.mkdtemp(); work = os.path.join(tmp, "p"); shutil.copytree(src, work, ignore=shutil.ignore_patterns("tests", "__pycache__"))
os.chdir(work); sys.path.insert(0, work)
import classroom as cr, history_store as hs
from PIL import Image
import random

ok = []
def check(name, cond):
    ok.append(bool(cond)); print(("PASS " if cond else "FAIL ") + name)

def photo(w=3000, h=2200):
    im = Image.new("RGB", (w, h), "white")
    px = im.load()
    for _ in range(40000):
        px[random.randrange(w), random.randrange(h)] = (random.randrange(256),) * 3   # nhiễu để ảnh nặng
    b = io.BytesIO(); im.save(b, "PNG"); return b.getvalue()

T = cr.make_auth(cr.TEACHER, "*", "")
A = cr.make_auth(cr.STUDENT, "11A2", "An")
B = cr.make_auth(cr.STUDENT, "11A2", "Binh")
big = photo()
check("ảnh gốc nặng hơn mức lưu", len(big) > cr.HW_BYTES)
f1 = cr.add_hw_photo(A, big, "2026-12-19 08:00", "C2H5OH")
lst = cr.list_hw_photos(A)
check("học sinh thấy ảnh vừa lưu", len(lst) == 1 and lst[0]["id"] == f1)
check("ảnh được nén dưới HW_BYTES", lst[0]["size"] <= cr.HW_BYTES)
meta, data = cr.read_hw_photo(A, f1)
im = Image.open(io.BytesIO(data)); check("đọc lại được ảnh JPEG hợp lệ", im.format == "JPEG")
try: cr.read_hw_photo(B, f1); check("học sinh khác không xem được", False)
except cr.Denied: check("học sinh khác không xem được", True)
check("học sinh khác không thấy trong danh sách", cr.list_hw_photos(B) == [])
check("giáo viên xem được ảnh của An", len(cr.list_hw_photos(T, A["key"])) == 1 and cr.read_hw_photo(T, f1)[1] == data)
try: cr.delete_hw_photo(A, f1); check("học sinh không tự xóa", False)
except cr.Denied: check("học sinh không tự xóa", True)
try: cr.add_hw_photo(None, big, "2026-12-19 08:00"); check("khách không lưu được", False)
except cr.Denied: check("khách không lưu được", True)
# giới hạn số ảnh
small = photo(400, 300)
cr.HW_MAX = 3
ids = [cr.add_hw_photo(A, small, f"2026-12-19 09:0{i}") for i in range(5)]
lst = cr.list_hw_photos(A)
check("giữ tối đa HW_MAX ảnh mới nhất", len(lst) == 3 and [m["id"] for m in lst] == ids[::-1][:3])
check("dữ liệu ảnh cũ bị xóa theo", not any(r[0] == f1 for r in hs.tbl_read("filedata", cr.DATA_H, force=True)))
cr.add_hw_photo(B, small, "2026-12-19 10:00")
cr.delete_hw_photo(T, ids[-1])
check("giáo viên xóa được 1 ảnh", len(cr.list_hw_photos(A)) == 2)
cr.delete_history(T, A["key"])
check("xóa học sinh thì xóa cả ảnh", cr.list_hw_photos(T, A["key"]) == [] and len(cr.list_hw_photos(B)) == 1)
print(f"\n{sum(ok)}/{len(ok)} đạt"); sys.exit(0 if all(ok) else 1)
