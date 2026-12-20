"""Kiểm thử loi_ctct: các dạng lỗi trong danh mục 60 mục. Chạy: python tests/test_loi_ctct.py"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from rdkit import Chem
import loi_ctct as L

ok = []
def check(name, cond):
    ok.append(bool(cond)); print(("PASS " if cond else "FAIL ") + name)

def G(atoms, bonds): return {"atoms": atoms, "bonds": bonds}
def A(i, el="C", **k): return dict(id=i, el=el, **k)
def codes(g, **kw): return sorted({x["code"] for x in L.kiem_tra_do_thi(g, **kw)})

check("đủ 60 mã trong danh mục", sorted(L.CATALOG) == list(range(1, 61)))
# --- từ hình vẽ
star = G([A(i) for i in range(1, 7)], [[1, i, 1] for i in range(2, 7)])
check("1: C có 5 liên kết đơn", codes(star) == [1])
star2 = G([A(i) for i in range(1, 6)], [[1, 2, 2], [1, 3, 1], [1, 4, 1], [1, 5, 1]])
check("9: C có tổng bậc > 4 do nối đôi", codes(star2) == [9])
check("2: O có 3 liên kết", codes(G([A(1, "O"), A(2), A(3), A(4)], [[1, 2, 1], [1, 3, 1], [1, 4, 1]])) == [2])
check("3: N có 5 liên kết", codes(G([A(1, "N")] + [A(i) for i in range(2, 7)], [[1, i, 1] for i in range(2, 7)])) == [3])
check("39: N có 4 liên kết thiếu điện tích +", codes(G([A(1, "N")] + [A(i) for i in range(2, 6)], [[1, i, 1] for i in range(2, 6)])) == [39])
check("N⁺ 4 liên kết đúng, chỉ cảnh báo tổng điện tích (44)", codes(G([A(1, "N", dien_tich=1)] + [A(i) for i in range(2, 6)], [[1, i, 1] for i in range(2, 6)])) == [44])
check("4: Cl có 2 liên kết", codes(G([A(1, "Cl"), A(2), A(3)], [[1, 2, 1], [1, 3, 1]])) == [4])
check("8: Cl=C", codes(G([A(1, "Cl"), A(2)], [[1, 2, 2]])) == [8])
check("8: C=H (H nét riêng)", 8 in codes(G([A(1), A(2, "H")], [[1, 2, 2]])))
check("10: C≡O ... O hóa trị 2 không tạo liên kết ba", 10 in codes(G([A(1), A(2, "O")], [[1, 2, 3]])))
check("31: H–H", 31 in codes(G([A(1, "H"), A(2, "H")], [[1, 2, 1]])))
check("32: O–O là cảnh báo", [x["level"] for x in L.kiem_tra_do_thi(G([A(1, "O"), A(2, "O")], [[1, 2, 1]])) if x["code"] == 32] == ["canh_bao"])
ch2 = G([A(1), A(2, h=2)], [[1, 2, 1]])
check("5: CH2 cuối nét đơn", codes(ch2) == [5])
L.ALLOW_RADICAL = True; check("gốc tự do được phép thì không báo", codes(ch2) == []); L.ALLOW_RADICAL = False
check("27: NH một nét (thiếu liên kết N)", codes(G([A(1), A(2, "N", h=1)], [[1, 2, 1]])) == [27])
check("CH3, CH2=CH2, OH đúng không báo", codes(G([A(1), A(2, h=3)], [[1, 2, 1]])) == [] and codes(G([A(1, h=2), A(2, h=2)], [[1, 2, 2]])) == []
      and codes(G([A(1), A(2, "O", h=1)], [[1, 2, 1]])) == [])
check("nitro -NO2 không bị báo thừa hóa trị", codes(G([A(1), A(2, "N"), A(3, "O"), A(4, "O")], [[1, 2, 1], [2, 3, 2], [2, 4, 2]])) == [])
check("43: O⁺ chỉ 1 liên kết (cần O⁻)", 43 in codes(G([A(1), A(2, "O", dien_tich=1, h=0)], [[1, 2, 1]])))
check("42: N⁻ có 4 liên kết (cần N⁺)", 42 in codes(G([A(1, "N", dien_tich=-1)] + [A(i) for i in range(2, 6)], [[1, i, 1] for i in range(2, 6)])))
check("40: O 1 liên kết, h=0 (thiếu điện tích âm)", 40 in codes(G([A(1), A(2, "O", h=0)], [[1, 2, 1]])))
check("45: hai nguyên tử kề cùng điện tích", 45 in codes(G([A(1, "N", dien_tich=1), A(2, "N", dien_tich=1)], [[1, 2, 1]])))
check("55: yêu cầu đủ H thì cảnh báo C thiếu H", 55 in codes(G([A(1), A(2)], [[1, 2, 1]]), day_du_h=True) and 55 not in codes(G([A(1), A(2)], [[1, 2, 1]])))
# vòng hở: lục giác thiếu một cạnh
import math
hex_open = G([A(i + 1, x=500 + 100 * math.cos(i * math.pi / 3), y=500 + 100 * math.sin(i * math.pi / 3)) for i in range(6)], [[i, i + 1, 1] for i in range(1, 6)])
check("17: vòng lục giác thiếu cạnh khép", 17 in codes(hex_open))
zig = G([A(i + 1, x=100 * i, y=60 * (i % 2)) for i in range(6)], [[i, i + 1, 1] for i in range(1, 6)])
check("17: mạch zigzag thẳng không bị báo", 17 not in codes(zig))
check("16: mạch rời đứt đoạn", L.canh_bao_dut_doan(3)["code"] == 16 and L.canh_bao_dut_doan(1) is None)
check("thành phần liên thông", [len(c) for c in L.thanh_phan(G([A(1), A(2), A(3)], [[1, 2, 1]]))] == [2, 1])
tb = L.nhan_xet_trinh_bay([{"ma": 57, "mo_ta": "hai nét cắt nhau"}, {"ma": 1}, {"ma": "x"}, {"ma": 55}])
check("nhận xét trình bày chỉ nhận mã 53–60 (trừ 55)", [x["code"] for x in tb] == [57])

# --- so với đáp án
def D(student, target):
    ms, mt = Chem.MolFromSmiles(student), Chem.MolFromSmiles(target)
    return {x["code"] for x in L.so_voi_dap_an(ms, mt)}
cases = [
    (11, "CC", "CCC"), (12, "CCCC", "CCC"), (6, "CC", "C=C"), (7, "C=C", "C#C"), (34, "CC=CC", "C=CCC"), (35, "CC#CC", "C#CCC"),
    (13, "CCC(C)CC", "CC(C)CCC"), (15, "CC(C)CCC", "CCCCCC"), (17, "CCCCCC", "C1CCCCC1"), (19, "C1CCCC1C", "C1CCCCC1"), (18, "C1CC2CCC1C2", "C1CCCCC1"), (14, "CC(C)CCC", "CC(C)(C)CC"),
    (21, "CCC", "CCO"), (22, "CC(=O)O", "CC=O"), (24, "CC=O", "CC(=O)O"), (23, "CCC=O", "CC(C)=O"), (25, "COCC", "COC(C)=O"),
    (26, "CCOCC", "COCCC"), (28, "CC(O)=N", "CC(=O)N"), (30, "CC(Cl)C", "CCCCl"), (37, "Cc1cccc(C)c1", "Cc1ccc(C)cc1"),
    (38, "C1=CCCCC1", "c1ccccc1"), (54, "CCC", "CCO"), (44, "N", "[NH4+]"), (43, "C[O+]", "C[O-]"), (39, "N", "[NH4+]"),
    (46, "C[C@@H](N)C(=O)O", "C[C@H](N)C(=O)O"), (47, "CC(N)C(=O)O", "C[C@H](N)C(=O)O"), (48, "C/C=C\\C", "C/C=C/C"),
    (49, "F/C(Cl)=C\\Br", "F/C(Cl)=C/Br"), (52, "C[C@H](O)[C@H](O)C", "C[C@H](O)[C@@H](O)C"),
]
for code, s, t in cases:
    check(f"đáp án: mã {code} ({s} so với {t})", code in D(s, t))
check("đúng hoàn toàn thì không có lỗi nào", D("CCO", "OCC") == set())
check("khác khác lạ vẫn có ít nhất mã 20 hoặc mã cụ thể", len(D("CCCC", "CC(C)C")) >= 1)
print(f"{sum(ok)}/{len(ok)}")
sys.exit(0 if all(ok) else 1)
