"""Kiểm thử tùy chọn micro-quiz / dấu vết tự học / khóa xóa lịch sử / mã xác nhận phiên. Chạy: python tests/test_chong_gian.py (làm trên bản sao)."""
import os, shutil, sys, tempfile
src = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
tmp = tempfile.mkdtemp(); work = os.path.join(tmp, "p"); shutil.copytree(src, work, ignore=shutil.ignore_patterns("tests", "__pycache__", "data"))
os.chdir(work); sys.path.insert(0, work)
import classroom as cr, history_store as hs

ok = []
def check(name, cond):
    ok.append(bool(cond)); print(("PASS " if cond else "FAIL ") + name)

T = cr.make_auth(cr.TEACHER, "*", "")
S = lambda n, c="11A1": cr.make_auth(cr.STUDENT, c, n)
aid = cr.create_assignment(T, "11A1", "B", [{"k": "draw", "n": "etanol"}], "2026-12-20", True, "2026-12-10 08:00")

# tùy chọn
check("mặc định tắt hết", not any(cr.get_opts(T, aid)[k] for k in ("micro", "focus", "trace", "lock_clear")))
o = cr.set_opts(T, aid, {"micro": True, "sec": 5, "trace": True, "min_trace": 2, "lock_clear": True})
check("giới hạn số giây tối thiểu 10", o["sec"] == 10 and o["micro"] and o["trace"] and o["min_trace"] == 2)
check("học sinh xem được tùy chọn của lớp mình", cr.get_opts(S("An"), aid)["micro"])
try: cr.set_opts(S("An"), aid, {"micro": False}); bad = False
except cr.Denied: bad = True
check("học sinh không sửa được tùy chọn", bad and cr.get_opts(T, aid)["micro"])
try: cr.get_opts(S("An", "12B"), aid); bad = False
except cr.Denied: bad = True
check("học sinh lớp khác không xem được", bad)

# xáo trộn
a, b = cr.question_order(aid, "An [11A1]", 10), cr.question_order(aid, "Binh [11A1]", 10)
check("xáo trộn là hoán vị đủ câu", sorted(a) == list(range(10)))
check("ổn định khi tải lại", a == cr.question_order(aid, "An [11A1]", 10))
check("mỗi học sinh một thứ tự", a != b)
check("tắt xáo trộn giữ nguyên thứ tự", cr.question_order(aid, "An [11A1]", 5, False) == [0, 1, 2, 3, 4])

# khóa xóa lịch sử
check("còn hạn: khóa", cr.lock_clear_active(S("An"), "2026-12-15"))
check("quá hạn: mở khóa", not cr.lock_clear_active(S("An"), "2026-12-21"))
check("lớp khác không bị khóa", not cr.lock_clear_active(S("An", "12B"), "2026-12-15"))
check("giáo viên không bị khóa", not cr.lock_clear_active(T, "2026-12-15"))

# dấu vết
k = cr.identity("11A1", "An")
t0 = cr.trace(S("An"), aid)
check("tài khoản trống: 0 dấu vết, chưa đạt", t0["total"] == 0 and not t0["ok"] and t0["need"] == 2)
cr.touch_visit(S("An"), k, "2026-12-11 07:00")
cr.touch_visit(S("An"), k, "2026-12-09 07:00")          # trước khi giao bài: không tính
cr.append_history(S("An"), k, {"q": "etanol", "k": "Công thức", "d": "2026-12-11", "t": "07:05"})
t1 = cr.trace(S("An"), aid)
check("đếm đúng lượt đăng nhập và tra cứu sau khi giao", t1["visits"] == 1 and t1["lookups"] == 1 and t1["ok"])
cr.add_submission(S("An"), aid, {"k": "draw", "n": "etanol"}, "ancol", "CCO", "dung", 1, 0, "2026-12-11 07:10:00")
check("tính cả câu làm trên ngân hàng đề", cr.trace(S("An"), aid)["bank"] == 1)
rows = cr.class_traces(T, aid)
check("class_traces chạy được", isinstance(rows, list))
try:
    cr.clear_history(S("An"), k)
    denied = False
except cr.Denied:
    denied = True
check("học sinh KHÔNG được xóa lịch sử tra cứu của mình", denied and cr.trace(S("An"), aid)["lookups"] == 1)
try:
    cr.clear_results(S("An"), k)
    denied = False
except cr.Denied:
    denied = True
check("học sinh KHÔNG được xóa kết quả đã lưu", denied)

# mã xác nhận
c1 = cr.issue_receipt(S("An"), aid, "luyen_tap", "2026-12-11 07:30", "8/10", "bi-mat")
check("mã dạng XXXX-XXXX", len(c1) == 9 and c1[4] == "-")
check("cùng lượt thì cùng mã, không ghi trùng", cr.issue_receipt(S("An"), aid, "luyen_tap", "2026-12-11 07:30", "8/10", "bi-mat") == c1 and len(cr.receipts(S("An"))) == 1)
c2 = cr.issue_receipt(S("Binh"), aid, "luyen_tap", "2026-12-11 07:30", "8/10", "bi-mat")
check("hai học sinh khác mã", c1 != c2)
check("học sinh chỉ thấy mã của mình", [x["code"] for x in cr.receipts(S("Binh"))] == [c2])
v = cr.verify_receipt(T, c1.lower().replace("-", ""))
check("giáo viên tra mã (gõ thường, bỏ gạch) ra đúng tên và lớp", v and v["student"] == k and v["aid"] == aid)
check("mã bịa không có", cr.verify_receipt(T, "AAAA-BBBB") is None)
try: cr.verify_receipt(S("An"), c1); bad = False
except cr.Denied: bad = True
check("học sinh không tra mã người khác", bad)
cr.delete_assignment(T, aid)
check("xóa bài thì xóa tùy chọn", cr._opts_row(aid, True) is None)
print(f"\n{sum(ok)}/{len(ok)} đạt"); sys.exit(0 if all(ok) else 1)
