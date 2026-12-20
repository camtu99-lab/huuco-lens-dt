"""Kiểm thử thiếu hóa trị, tự sửa và kiểm tra tên-số C. Chạy: python tests/test_hoa_tri.py (không cần Streamlit/AI)."""
import ast, os, re, unicodedata
from rdkit import Chem
src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.py"), encoding="utf-8").read()
tree = ast.parse(src)
want_f = {"_graph", "_over", "_under", "graph_errors", "graph_warnings", "fix_graph", "name_carbons", "name_check", "pubchem_iupac"}
want_v = {"ALLOW_RADICAL", "FULL_VAL", "_STEMS", "_NAME_TOK", "_NAME_SKIP", "MAX_VAL", "VN_EL"}
import json
import sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))); import loi_ctct
ns = {"lc": loi_ctct, "json": json, "_PUBCHEM_CACHE": {}, "re": re, "unicodedata": unicodedata, "Chem": Chem}
for n in tree.body:
    if (isinstance(n, ast.FunctionDef) and n.name in want_f) or (isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") in want_v):
        exec(compile(ast.Module([n], []), "app", "exec"), ns)

ok = []
def check(name, cond):
    ok.append(bool(cond)); print(("PASS " if cond else "FAIL ") + name)

def G(atoms, bonds): return {"atoms": atoms, "bonds": bonds}
# hình của bạn: C giữa nối CH2 và hai nhánh etyl
g = G([{"id": 1, "el": "C"}, {"id": 2, "el": "C", "h": 2}, {"id": 3, "el": "C"}, {"id": 4, "el": "C"}, {"id": 5, "el": "C"}, {"id": 6, "el": "C"}],
      [[1, 2, 1], [1, 3, 1], [3, 4, 1], [1, 5, 1], [5, 6, 1]])
m, at, bo = ns["graph_errors"](g)
check("CH2 cuối nét đơn bị báo thiếu hóa trị", len(m) == 1 and at == [2])
fx = ns["fix_graph"](g)
check("tự sửa CH2 thành CH3", [a["h"] for a in fx["atoms"] if a["id"] == 2] == [3] and not ns["graph_errors"](fx)[0])
ns["ALLOW_RADICAL"] = True
check("chế độ gốc tự do không báo lỗi", not ns["graph_errors"](g)[0])
ns["ALLOW_RADICAL"] = False
g2 = G([{"id": 1, "el": "C"}, {"id": 2, "el": "C", "h": 3}], [[1, 2, 1]])
check("CH3 đúng không bị báo", not ns["graph_errors"](g2)[0])
g3 = G([{"id": 1, "el": "C", "h": 2}, {"id": 2, "el": "C", "h": 2}], [[1, 2, 2]])
check("CH2=CH2 đúng không bị báo", not ns["graph_errors"](g3)[0])
g4 = G([{"id": 1, "el": "C"}, {"id": 2, "el": "O", "h": 1}], [[1, 2, 1]])
check("OH đúng không bị báo", not ns["graph_errors"](g4)[0])
g5 = G([{"id": 1, "el": "C", "h": 3}, {"id": 2, "el": "C", "h": 3}], [[1, 2, 2]])
check("vẫn bắt thừa hóa trị", ns["graph_errors"](g5)[0])

nc = ns["name_carbons"]
for name, n in [("2-metylbutil", 5), ("2-methylbutyl", 5), ("2-metylpentan", 6), ("2,2-đimetylpropan", 5), ("3-etylpentan", 7),
                ("2-etylbutil", 6), ("2-metylpentyl", 6), ("gốc 2-etylbutyl", 6), ("etanol", 2), ("xiclohexan", 6)]:
    check(f"số C của '{name}' = {n}", nc(name) == n)
for name in ["axit axetic", "benzen", "2-clo-propan", ""]:
    check(f"tên chưa hiểu '{name}' -> None", nc(name) is None)
ns["pubchem_iupac"] = lambda smi: "2-ethylbutyl"   # không gọi mạng khi kiểm thử
r0 = r = ns["name_check"]({"ten_danh_phap": "2-metylbutil"}, "[CH2]C(CC)CC")
check("tên 2-metylbutil với C6H13 bị bỏ", r["ten_danh_phap"] == "" and r.get("ten_nghi_sai"))
r = ns["name_check"]({"ten_danh_phap": "2-etylbutil"}, "[CH2]C(CC)CC")
check("tên đúng được giữ", r["ten_danh_phap"] == "2-etylbutil")
check("gợi ý tên PubChem được ghi vào lưu ý", r0.get("ten_pubchem") == "2-ethylbutyl")
print(f"{sum(ok)}/{len(ok)}")
