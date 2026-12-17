"""Kiểm thử vẽ công thức và xuất Word. Chạy: python tests/test_structdraw.py"""
import io, os, sys, zipfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import structdraw as sd

fails = []
def check(name, cond):
    if not cond:
        fails.append(name)
        print("FAIL", name)

# chữ có chỉ số
check("sub tự động", sd.text_runs("H2SO4 đặc") == [("H", "n"), ("2", "sub"), ("SO", "n"), ("4", "sub"), (" đặc", "n")])
check("hệ số đứng đầu không là chỉ số", sd.text_runs("2H2O") == [("2H", "n"), ("2", "sub"), ("O", "n")])
check("ngoặc", sd.text_runs("Ca(OH)2") == [("Ca(OH)", "n"), ("2", "sub")])
check("số mũ điện tích", sd.text_runs("Fe^3+") == [("Fe", "n"), ("3+", "sup")])
check("t^o", sd.text_runs("t^o") == [("t", "n"), ("o", "sup")])
check("sub tường minh", sd.text_runs("X_{12}") == [("X", "n"), ("12", "sub")])

# gõ công thức -> khối molfile
blk, _ = sd.block_from_text("C6H5CH3")
check("toluen đọc được", blk is not None and "V2000" in blk)
check("công thức sai", sd.block_from_text("xyz")[0] is None)
check("SMILES", sd.block_from_text("CCO")[0] is not None)
m, w = sd.mol_from_block(blk)
check("toluen 7 C", m is not None and m.GetNumAtoms() == 7 and not w)
# sai hóa trị vẫn vẽ được và có cảnh báo
bad = sd.mol_from_block("\n  test\n\n  1  0  0  0  0  0  0  0  0  0999 V2000\n    0.0000    0.0000    0.0000 N   0  0  0  0  0  0  0  0  0  0  0  0\nM  END\n")
check("mol rỗng liên kết đọc được", bad[0] is not None)
check("molfile hỏng", sd.mol_from_block("rác")[0] is None)

# mọi chất mẫu vẽ được, vòng benzen hướng lên
for name, smi in sd.TEMPLATES.items():
    b = sd.block_from_smiles(smi)
    im = sd.compose_line([{"k": "mol", "mol": b}])
    check("mẫu " + name, im is not None and im.width > 50)

# độ dài liên kết cố định theo cm: hai chất cùng cỡ vòng thì chiều cao vòng như nhau
a = sd.compose_line([{"k": "mol", "mol": sd.block_from_smiles("c1ccccc1")}])
b = sd.compose_line([{"k": "mol", "mol": sd.block_from_smiles("c1ccccc1")}], {"bond_cm": 1.2})
check("cỡ theo bond_cm", b.height > a.height * 1.3)
check("hình benzen cao ~2 liên kết (0,8 cm)", 1.4 < (a.height / sd.CM) < 2.3)

# dòng phản ứng đủ loại khối
items = [{"k": "mol", "mol": sd.block_from_smiles("Cc1ccccc1")}, {"k": "plus"}, {"k": "txt", "t": "Br2"},
         {"k": "arrow", "kind": "→", "top": "Fe, t^o", "bot": "(1:1)"}, {"k": "mol", "mol": sd.block_from_smiles("Cc1ccc(Br)cc1"), "label": "p-bromtoluen"},
         {"k": "arrow", "kind": "⇌", "top": "", "bot": ""}, {"k": "arrow", "kind": "↔", "top": "a\nb", "bot": "c"}]
im = sd.compose_line(items)
check("dòng phản ứng", im is not None and im.width > im.height)
check("dòng rỗng", sd.compose_line([]) is None and sd.compose_line([{"k": "txt", "t": " "}]) is None)
check("khối mol hỏng bị bỏ qua", sd.compose_line([{"k": "mol", "mol": "rác"}, {"k": "txt", "t": "HBr"}]) is not None)

# Word
data, warns = sd.build_docx("Bài tập", [{"cap": "Câu 1. C6H6 + Br2", "items": items}, {"cap": "", "items": []}, {"cap": "", "items": items[:3], "align": "left"}])
z = zipfile.ZipFile(io.BytesIO(data))
media = [n for n in z.namelist() if n.startswith("word/media/")]
check("docx có 2 ảnh", len(media) == 2)
xml = z.read("word/document.xml").decode("utf-8")
check("chỉ số dưới thật trong Word", 'w:vertAlign w:val="subscript"' in xml)
check("tiêu đề có mặt", "Bài tập" in xml)
big, w2 = sd.build_docx("", [{"cap": "", "items": items * 3}], {"bond_cm": 1.4})
check("ảnh quá rộng được thu nhỏ và cảnh báo", len(w2) == 1)
from docx import Document
d = Document(io.BytesIO(big))
check("ảnh vừa lề trang", d.inline_shapes[0].width.cm <= 17.0)

print("OK" if not fails else f"{len(fails)} lỗi: {fails}")
sys.exit(1 if fails else 0)
