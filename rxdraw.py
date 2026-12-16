"""Vẽ sơ đồ phản ứng có đánh số vị trí trên vòng benzen (1, 2, 4...) và sửa SMILES cho đúng vị trí o-/m-/p- ghi trong tên chất."""
import io
import re

from PIL import Image, ImageDraw, ImageFont
from rdkit import Chem
from rdkit.Chem.Draw import rdMolDraw2D

_FONTS = {False: ["/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                  "/usr/share/fonts/truetype/freefont/FreeSans.ttf", "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
                  "/usr/share/fonts/dejavu/DejaVuSans.ttf", "DejaVuSans.ttf", "arial.ttf"],
          True: ["/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                 "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf", "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
                 "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf", "DejaVuSans-Bold.ttf", "arialbd.ttf"]}
_SUB = str.maketrans("0123456789", "₀₁₂₃₄₅₆₇₈₉")


def _font(size, bold=False):
    for f in _FONTS[bold]:
        try:
            return ImageFont.truetype(f, size)
        except Exception:
            continue
    return ImageFont.load_default()


def subs(s):
    """Chữ số sau chữ cái hoặc dấu đóng ngoặc thành chỉ số dưới."""
    return re.sub(r"(?<=[A-Za-z\)])(\d+)", lambda m: m.group(1).translate(_SUB), str(s or ""))


# ---------- vị trí trên vòng benzen ----------
def _benzene_ring(m):
    """Vòng benzen duy nhất của phân tử (danh sách nguyên tử theo thứ tự vòng) hoặc None."""
    rings = [list(r) for r in m.GetRingInfo().AtomRings()]
    if len(rings) != 1 or len(rings[0]) != 6:
        return None
    r = rings[0]
    if any(not m.GetAtomWithIdx(i).GetIsAromatic() or m.GetAtomWithIdx(i).GetSymbol() != "C" for i in r):
        return None
    return r


def _subst(m, ring):
    """{nguyên tử vòng: nguyên tử nhóm thế gắn vào} cho các vị trí đã có nhóm thế."""
    out = {}
    for i in ring:
        ex = [n.GetIdx() for n in m.GetAtomWithIdx(i).GetNeighbors() if n.GetIdx() not in ring]
        if len(ex) == 1:
            out[i] = ex[0]
        elif len(ex) > 1:
            return None
    return out


def _marker(text):
    """Đọc vị trí từ tên/công thức: 1 = ortho, 2 = meta, 3 = para; None nếu không có hoặc mơ hồ."""
    t = " " + str(text or "").lower().replace("‐", "-").replace("–", "-") + " "
    found = set()
    if re.search(r"ortho|(?<![a-z0-9])o-|\(o-", t):
        found.add(1)
    if re.search(r"meta|(?<![a-z0-9])m-|\(m-", t):
        found.add(2)
    if re.search(r"para|(?<![a-z0-9])p-|\(p-", t):
        found.add(3)
    if not found:   # 2-bromtoluen, 4-bromtoluen (đánh số so với nhóm chính)
        nums = set(re.findall(r"(?<![0-9,])([234])-(?=[a-zà-ỹ])", t))
        if len(nums) == 1:
            found.add({"2": 1, "3": 2, "4": 3}[nums.pop()])
    return found.pop() if len(found) == 1 else None


def _relation(m):
    r = _benzene_ring(m)
    if r is None:
        return None
    s = _subst(m, r)
    if not s or len(s) != 2:
        return None
    a, b = list(s)
    d = abs(r.index(a) - r.index(b)) % 6
    return min(d, 6 - d)


def _move_to(m, rel):
    """Đưa nhóm thế thứ hai về đúng vị trí tương đối rel (1, 2, 3) so với nhóm thứ nhất."""
    r = _benzene_ring(m)
    s = _subst(m, r)
    a, b = list(s)
    target = r[(r.index(a) + rel) % 6]
    if target == b:
        return m
    if target in s:
        target = r[(r.index(a) - rel) % 6]
    rw = Chem.RWMol(m)
    sub = s[b]
    rw.RemoveBond(b, sub)
    rw.AddBond(target, sub, Chem.BondType.SINGLE)
    for i in (b, target):
        rw.GetAtomWithIdx(i).SetNumExplicitHs(0)
        rw.GetAtomWithIdx(i).SetNoImplicit(False)
    Chem.SanitizeMol(rw)
    return rw.GetMol()


def fix_positions(item):
    """Nếu tên/công thức chất ghi o-, m-, p- (hoặc 2-, 3-, 4-) mà SMILES có vị trí khác thì sửa SMILES cho khớp. Trả về số chất đã sửa."""
    left, right = item.get("chat_tham_gia") or [], item.get("san_pham") or []
    cand = []
    for sp in right + left:
        m = Chem.MolFromSmiles(sp.get("smiles") or "")
        if m is not None and _relation(m) is not None:
            cand.append((sp, m))
    n = 0
    only = len(cand) == 1
    loai = _marker(item.get("san_pham_loai"))
    for sp, m in cand:
        want = _marker(f'{sp.get("ten", "")} {sp.get("cong_thuc", "")}')
        if want is None and only and sp in right:
            want = loai
        if want is None or _relation(m) == want:
            continue
        try:
            sp["smiles"] = Chem.MolToSmiles(_move_to(m, want))
            n += 1
        except Exception:
            pass
    return n


def _rank(m, atom_idx):
    a = m.GetAtomWithIdx(atom_idx)
    s = a.GetSymbol()
    if s == "S":
        return 0
    if s == "C":
        return 0 if any(n.GetSymbol() == "O" and m.GetBondBetweenAtoms(atom_idx, n.GetIdx()).GetBondTypeAsDouble() == 2 for n in a.GetNeighbors()) else 2
    if s == "O":
        return 1
    if s == "N":
        return 3 if a.GetFormalCharge() > 0 else 1
    return 3


def number_ring(m):
    """Gán số vị trí (atomNote) cho các nguyên tử vòng benzen có nhóm thế khi vòng có từ 2 nhóm thế trở lên."""
    r = _benzene_ring(m)
    if r is None:
        return m
    s = _subst(m, r)
    if not s or len(s) < 2:
        return m
    low = min(_rank(m, v) for v in s.values())
    best = None
    for st_ in (a for a, v in s.items() if _rank(m, v) == low):
        for d in (1, -1):
            loc = {a: ((r.index(a) - r.index(st_)) * d) % 6 + 1 for a in s}
            key = sorted(loc.values())
            if best is None or key < best[0]:
                best = (key, loc)
    for a, n in best[1].items():
        m.GetAtomWithIdx(a).SetProp("atomNote", str(n))
    return m


# ---------- vẽ ----------
def mol_image(smiles, size=(230, 170)):
    m = Chem.MolFromSmiles(smiles or "")
    if m is None:
        return None
    m = number_ring(Chem.Mol(m))
    d = rdMolDraw2D.MolDraw2DCairo(size[0] * 2, size[1] * 2)
    o = d.drawOptions()
    o.bondLineWidth = 3
    o.annotationFontScale = 0.7
    o.padding = 0.12
    o.explicitMethyl = True
    rdMolDraw2D.PrepareAndDrawMolecule(d, m)
    d.FinishDrawing()
    img = Image.open(io.BytesIO(d.GetDrawingText())).convert("RGB")
    return img.resize(size, Image.LANCZOS)


def _drawable(smiles):
    m = Chem.MolFromSmiles(smiles or "")
    return m is not None and any(a.GetSymbol() == "C" for a in m.GetAtoms()) and m.GetNumHeavyAtoms() >= 2


def _text_w(draw, t, f):
    b = draw.textbbox((0, 0), t, font=f)
    return b[2] - b[0]


def _cell(sp, disp, W=230, H=200):
    """Một chất: hình (hoặc chữ nếu là chất nhỏ/vô cơ), kèm hệ số, công thức cấu tạo và tên."""
    img = Image.new("RGB", (W, H), "white")
    dr = ImageDraw.Draw(img)
    mi = mol_image(sp.get("smiles"), (W, 150)) if _drawable(sp.get("smiles")) else None
    k = sp.get("he_so") or 1
    try:
        k = int(k)
    except Exception:
        k = 1
    if mi is not None:
        img.paste(mi, (0, 0))
    else:
        f = _font(30, True)
        t = subs(disp)
        dr.text(((W - _text_w(dr, t, f)) // 2, 55), t, fill="#0d2532", font=f)
    if k > 1:
        dr.text((6, 4), str(k), fill="#b42318", font=_font(30, True))
    y = 150
    for t, f, c in ((subs(disp), _font(15, True), "#0d2532"), (str(sp.get("ten") or ""), _font(12), "#46606b")):
        while t and _text_w(dr, t, f) > W - 6 and len(t) > 8:
            t = t[:-2]
        if t:
            dr.text(((W - _text_w(dr, t, f)) // 2, y), t, fill=c, font=f)
        y += 22
    return img


def _row(cells, W):
    plus = _font(34, True)
    gap = 34
    n = len(cells)
    w = sum(c.width for c in cells) + gap * (n - 1)
    h = max(c.height for c in cells)
    row = Image.new("RGB", (w, h), "white")
    dr = ImageDraw.Draw(row)
    x = 0
    for i, c in enumerate(cells):
        row.paste(c, (x, 0))
        x += c.width
        if i < n - 1:
            dr.text((x + gap // 2 - 10, 50), "+", fill="#0f9db3", font=plus)
            x += gap
    return row


def scheme_image(item, disp_fn, per_row=3, W=230):
    """Sơ đồ: chất tham gia, mũi tên kèm điều kiện, sản phẩm; mỗi hình có số vị trí trên vòng benzen. None nếu không vẽ được."""
    left, right = item.get("chat_tham_gia") or [], item.get("san_pham") or []
    if not left or not right:
        return None
    rows = []
    for lst in (left, right):
        cells = [_cell(sp, disp_fn(sp), W) for sp in lst]
        for i in range(0, len(cells), per_row):
            rows.append(_row(cells[i:i + per_row], W))
        if lst is left:
            cond = str(item.get("dieu_kien") or "").split("(")[0].strip()[:60]
            a = Image.new("RGB", (W * per_row, 64), "white")
            dr = ImageDraw.Draw(a)
            cx = a.width // 2
            dr.line([(cx, 4), (cx, 40)], fill="#0f9db3", width=4)
            dr.polygon([(cx - 10, 36), (cx + 10, 36), (cx, 54)], fill="#0f9db3")
            f = _font(15, True)
            if cond:
                dr.text((cx + 18, 20), subs(cond), fill="#163240", font=f)
            rows.append(a)
    Wm = max(r.width for r in rows)
    Hm = sum(r.height for r in rows) + 10 * len(rows)
    out = Image.new("RGB", (Wm, Hm), "white")
    y = 0
    for r in rows:
        out.paste(r, ((Wm - r.width) // 2, y))
        y += r.height + 10
    return out
