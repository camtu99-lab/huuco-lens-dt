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
    """Một chất: hệ số lớn bên trái, hình (hoặc chữ nếu là chất nhỏ/vô cơ), công thức cấu tạo và tên bên dưới."""
    try:
        k = max(1, int(sp.get("he_so") or 1))
    except Exception:
        k = 1
    kw = 40 if k > 1 else 0
    img = Image.new("RGB", (W + kw, H), "white")
    dr = ImageDraw.Draw(img)
    mi = mol_image(sp.get("smiles"), (W, 150)) if _drawable(sp.get("smiles")) else None
    if mi is not None:
        img.paste(mi, (kw, 0))
    else:
        f = _font(30, True)
        t = subs(disp)
        dr.text((kw + (W - _text_w(dr, t, f)) // 2, 55), t, fill="#0d2532", font=f)
    if k > 1:
        dr.text((4, 52), str(k), fill="#0d2532", font=_font(40, True))
    y = 150
    for t, f, c in ((subs(disp), _font(15, True), "#0d2532"), (str(sp.get("ten") or ""), _font(12), "#46606b")):
        while t and _text_w(dr, t, f) > W - 6 and len(t) > 8:
            t = t[:-2]
        if t:
            dr.text((kw + (W - _text_w(dr, t, f)) // 2, y), t, fill=c, font=f)
        y += 22
    return img


def _plus(h=200):
    p = Image.new("RGB", (34, h), "white")
    ImageDraw.Draw(p).text((6, 50), "+", fill="#0f9db3", font=_font(34, True))
    return p


def _hstack(parts, h=None):
    h = h or max(p.height for p in parts)
    w = sum(p.width for p in parts)
    out = Image.new("RGB", (w, h), "white")
    x = 0
    for p in parts:
        out.paste(p, (x, (h - p.height) // 2 if p.height < h else 0))
        x += p.width
    return out


def _side(cells):
    parts = []
    for i, c in enumerate(cells):
        if i:
            parts.append(_plus(c.height))
        parts.append(c)
    return _hstack(parts)


def _arrow_h(cond, w=170, h=200):
    """Mũi tên nằm ngang, điều kiện: phần đầu ghi trên mũi tên, phần còn lại ghi dưới mũi tên."""
    a = Image.new("RGB", (w, h), "white")
    dr = ImageDraw.Draw(a)
    y = 75
    dr.line([(8, y), (w - 14, y)], fill="#163240", width=3)
    dr.polygon([(w - 4, y), (w - 20, y - 8), (w - 20, y + 8)], fill="#163240")
    parts = [p.strip() for p in re.split(r"[,;]", cond) if p.strip()]
    f = _font(15, True)
    above = parts[0] if parts else ""
    below = ", ".join(parts[1:])
    for t, yy in ((above, y - 26), (below, y + 8)):
        t = subs(t)
        while t and _text_w(dr, t, f) > w - 8 and len(t) > 4:
            t = t[:-2]
        if t:
            dr.text(((w - _text_w(dr, t, f)) // 2, yy), t, fill="#163240", font=f)
    return a


def scheme_image(item, disp_fn, per_row=3, W=230):
    """Sơ đồ như SGK: [hệ số] chất tham gia --(điều kiện)--> sản phẩm, vòng benzen có số vị trí. Ít chất thì nằm trên một hàng ngang,
    nhiều chất thì xuống dòng cho vừa màn hình điện thoại. None nếu không vẽ được."""
    left, right = item.get("chat_tham_gia") or [], item.get("san_pham") or []
    if not left or not right:
        return None
    cond = str(item.get("dieu_kien") or "").split("(")[0].strip()[:70]
    lc = [_cell(sp, disp_fn(sp), W) for sp in left]
    rc = [_cell(sp, disp_fn(sp), W) for sp in right]
    if len(left) + len(right) <= 3:
        return _hstack([_side(lc), _arrow_h(cond), _side(rc)])
    rows = []
    for cells in (lc, rc):
        for i in range(0, len(cells), per_row):
            rows.append(_side(cells[i:i + per_row]))
        if cells is lc:
            rows.append(_hstack([_arrow_h(cond)]).rotate(-90, expand=True).resize((64, 170)) if False else _arrow_v(cond, W * per_row))
    Wm = max(r.width for r in rows)
    out = Image.new("RGB", (Wm, sum(r.height for r in rows) + 10 * len(rows)), "white")
    y = 0
    for r in rows:
        out.paste(r, ((Wm - r.width) // 2, y))
        y += r.height + 10
    return out


def _arrow_v(cond, W):
    a = Image.new("RGB", (W, 64), "white")
    dr = ImageDraw.Draw(a)
    cx = W // 2
    dr.line([(cx, 4), (cx, 40)], fill="#163240", width=3)
    dr.polygon([(cx - 10, 36), (cx + 10, 36), (cx, 54)], fill="#163240")
    if cond:
        dr.text((cx + 18, 20), subs(cond), fill="#163240", font=_font(15, True))
    return a
