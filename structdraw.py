"""Vẽ công thức hợp chất hữu cơ (vòng benzen, mạch nhánh, phương trình phản ứng...) và xuất ra file Word (.docx).

Quy trình: học sinh vẽ bằng trình vẽ JSME (thư mục draw_component) hoặc gõ công thức/SMILES -> mỗi chất là một khối "mol" (molfile 2D).
Một dòng trong bài gồm nhiều khối nối nhau: chất (hình vẽ), chữ (Br2, H2SO4 đặc...), dấu +, mũi tên có điều kiện.
Mỗi dòng được vẽ thành một ảnh PNG độ phân giải cao (độ dài liên kết và cỡ chữ cố định theo cm nên các chất cùng dòng đều nhau),
rồi chèn vào Word. Chữ ghi chú dùng chỉ số dưới/trên thật của Word.

Quy ước gõ chữ: H2SO4 tự đổi chỉ số dưới; số mũ, điện tích dùng ^ (Fe^3+, t^o); chỉ số dưới tường minh dùng _ (X_n, X_{12}).
"""
import io
import re

from PIL import Image, ImageDraw
from rdkit import Chem, RDLogger
from rdkit.Chem import rdCoordGen, rdDepictor
from rdkit.Chem.Draw import rdMolDraw2D

from formula_input import formula_to_smiles
from rxdraw import _font

RDLogger.DisableLog("rdApp.error")
RDLogger.DisableLog("rdApp.warning")

DPI = 300
CM = DPI / 2.54                       # số điểm ảnh trên 1 cm ở 300 dpi
DEFAULT_CFG = {"bond_cm": 0.8, "font_pt": 13, "bw": True, "clean": False, "condense": 1}
# condense: 0 = vẽ đủ (C(=O)O, N+(=O)O-); 1 = chỉ gộp nhóm nitro thành NO2 (mặc định, như ChemDraw); 2 = gộp cả COOH, CHO, CN, SO3H...

_FONT_FILES = (
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",      # tương đương Arial (kiểu ChemDraw)
    "/usr/share/fonts/liberation/LiberationSans-Regular.ttf",
    "C:/Windows/Fonts/arial.ttf", "/Library/Fonts/Arial.ttf", "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
)

# Chất mẫu để chọn nhanh (tên hiển thị -> SMILES)
TEMPLATES = {
    "Benzen": "c1ccccc1", "Toluen": "Cc1ccccc1", "Phenol": "Oc1ccccc1", "Anilin": "Nc1ccccc1",
    "Stiren": "C=Cc1ccccc1", "Nitrobenzen": "O=[N+]([O-])c1ccccc1", "Brombenzen": "Brc1ccccc1",
    "Axit benzoic": "OC(=O)c1ccccc1", "Benzanđehit": "O=Cc1ccccc1", "o-Bromtoluen": "Cc1ccccc1Br", "p-Bromtoluen": "Cc1ccc(Br)cc1",
    "Naphtalen": "c1ccc2ccccc2c1", "Xiclohexan": "C1CCCCC1", "Etanol": "CCO", "Axit axetic": "CC(=O)O", "Etilen": "C=C",
    "Axetilen": "C#C", "Glucozơ (mạch hở)": "OCC(O)C(O)C(O)C(O)C=O", "Alanin": "CC(N)C(=O)O",
}


def cfg_of(c=None):
    d = dict(DEFAULT_CFG)
    d.update(c or {})
    d["bond_cm"] = min(1.6, max(0.4, float(d["bond_cm"])))
    d["font_pt"] = min(20, max(9, float(d["font_pt"])))
    d["condense"] = int(d.get("condense") or 0)
    return d


def _font_file():
    import os
    return next((f for f in _FONT_FILES if os.path.exists(f)), "")


_ABBR = {}


def _abbrevs(level):
    """Bảng nhóm viết gọn (NO2, COOH...) cho rdkit; level 1 chỉ có NO2, level 2 có thêm các nhóm thông dụng."""
    if level not in _ABBR:
        from rdkit.Chem import rdAbbreviations as ab
        nitro = list(ab.ParseAbbreviations("NO2 [N+](=O)[O-]\nNO2 N(=O)=O"))
        if level == 1:
            lst = nitro
        else:
            keep = {"COOH", "CO2H", "CHO", "CN", "SO3H", "NO", "CF3", "CCl3"}
            lst = nitro + [a for a in ab.GetDefaultAbbreviations() if a.label in keep]
        shown = {"NO2": ("NO<sub>2</sub>", "<sub>2</sub>ON"), "COOH": ("COOH", "HOOC"), "CO2H": ("COOH", "HOOC"),
                 "SO3H": ("SO<sub>3</sub>H", "HO<sub>3</sub>S"), "CF3": ("CF<sub>3</sub>", "F<sub>3</sub>C"),
                 "CCl3": ("CCl<sub>3</sub>", "Cl<sub>3</sub>C")}
        for a in lst:
            if a.label in shown:
                a.displayLabel, a.displayLabelW = shown[a.label]
        _ABBR[level] = lst
    return _ABBR[level]


def condense_groups(m, level):
    """Gộp nhóm chức đầu mạch thành nhãn (-NO2, -COOH...) như ChemDraw. Lỗi thì trả lại chất ban đầu."""
    if level <= 0 or m.GetNumAtoms() < 3:
        return m
    try:
        from rdkit.Chem import rdAbbreviations as ab
        return ab.CondenseMolAbbreviations(Chem.Mol(m), _abbrevs(level), maxCoverage=0.8)
    except Exception:
        return m


# ---------------------------------------------------------------- đọc chất
def mol_from_block(block):
    """molfile -> (mol, cảnh báo). Sai hóa trị (vẽ lỡ tay) vẫn vẽ được để học sinh nhìn thấy, kèm cảnh báo."""
    warn = ""
    m = Chem.MolFromMolBlock(block or "", sanitize=True, removeHs=True)
    if m is None:
        m = Chem.MolFromMolBlock(block or "", sanitize=False, removeHs=False)
        if m is None:
            return None, "Không đọc được hình vẽ."
        warn = "Hình vẽ có nguyên tử sai hóa trị hoặc chưa đủ liên kết; hình vẫn được giữ như bạn vẽ."
        try:
            m.UpdatePropertyCache(strict=False)
            Chem.SanitizeMol(m, Chem.SANITIZE_ALL ^ Chem.SANITIZE_PROPERTIES ^ Chem.SANITIZE_KEKULIZE, catchErrors=True)
        except Exception:
            pass
    return m, warn


def orient_up(m):
    """Chất có đúng một vòng 6 cạnh: xoay để nhóm thế đầu tiên hướng thẳng lên trên (vòng có đỉnh hướng lên, như hình trong SGK)."""
    ri = m.GetRingInfo().AtomRings()
    if len(ri) != 1 or len(ri[0]) != 6 or m.GetNumConformers() == 0:
        return m
    ring = list(ri[0])
    conf = m.GetConformer()
    pts = [conf.GetAtomPosition(i) for i in ring]
    cx, cy = sum(p.x for p in pts) / 6, sum(p.y for p in pts) / 6
    sub = next((i for i in ring for n in m.GetAtomWithIdx(i).GetNeighbors() if n.GetIdx() not in ring), None)
    if sub is None:
        sub = ring[0]
    p = conf.GetAtomPosition(sub)
    import math
    n_sub = sum(1 for i in ring for n in m.GetAtomWithIdx(i).GetNeighbors() if n.GetIdx() not in ring)
    target = math.pi / 6 if n_sub == 1 else math.pi / 2          # một nhóm thế: ở đỉnh phải-trên như ChemDraw
    rot = target - math.atan2(p.y - cy, p.x - cx)
    cs, sn = math.cos(rot), math.sin(rot)
    for i in range(m.GetNumAtoms()):
        q = conf.GetAtomPosition(i)
        x, y = q.x - cx, q.y - cy
        conf.SetAtomPosition(i, (x * cs - y * sn, x * sn + y * cs, 0.0))
    return m


def block_from_smiles(smi):
    """SMILES -> molfile có tọa độ 2D (để nạp vào trình vẽ hoặc đưa vào bài)."""
    m = Chem.MolFromSmiles(smi or "")
    if m is None:
        return None
    rdCoordGen.AddCoords(m)
    orient_up(m)
    return Chem.MolToMolBlock(m)


def block_from_text(text):
    """Chuỗi học sinh gõ (C6H5CH3, CH3COOH, CCO...) -> (molfile, ghi chú). molfile None nếu không đọc được."""
    smi, note = formula_to_smiles(text)
    if not smi:
        return None, note
    blk = block_from_smiles(smi)
    return blk, note


# ---------------------------------------------------------------- chữ có chỉ số
def text_runs(s):
    """'H2SO4 đặc', 'Fe^3+', 'X_n' -> [(chữ, 'n'|'sub'|'sup')]."""
    s = str(s or "")
    out = []

    def add(t, mode):
        if not t:
            return
        if out and out[-1][1] == mode:
            out[-1] = (out[-1][0] + t, mode)
        else:
            out.append((t, mode))

    i, prev = 0, ""
    while i < len(s):
        c = s[i]
        if c in "^_":
            m = re.match(r"\{([^}]*)\}|([0-9]*[+\-−]|[0-9]+|[A-Za-z°]?)", s[i + 1:])
            tok = (m.group(1) if m.group(1) is not None else m.group(2)) if m else ""
            if tok:
                add(tok.replace("-", "−"), "sup" if c == "^" else "sub")
                i += 1 + (m.end() if m.group(1) is None else m.end())
                prev = tok[-1]
                continue
        if c.isdigit() and prev and ((prev.isalpha() and prev.isascii()) or prev in ")]"):
            j = i
            while j < len(s) and s[j].isdigit():
                j += 1
            add(s[i:j], "sub")
            prev = "0"
            i = j
            continue
        add(c, "n")
        prev = c
        i += 1
    return out


def _tw(font, t):
    return font.getlength(t)


def measure_text(s, px):
    """Chiều rộng (điểm ảnh) của một dòng chữ có chỉ số ở cỡ px."""
    f, fs = _font(int(px)), _font(max(6, int(px * 0.68)))
    return sum(_tw(f if mode == "n" else fs, t) for t, mode in text_runs(s))


def draw_text(dr, x, base_y, s, px, fill="black"):
    """Vẽ một dòng chữ có chỉ số, (x, base_y) là mép trái và đường cơ sở. Trả về chiều rộng."""
    f, fs = _font(int(px)), _font(max(6, int(px * 0.68)))
    x0 = x
    for t, mode in text_runs(s):
        if mode == "n":
            dr.text((x, base_y), t, font=f, fill=fill, anchor="ls")
            x += _tw(f, t)
        else:
            dy = px * 0.22 if mode == "sub" else -px * 0.40
            dr.text((x, base_y + dy), t, font=fs, fill=fill, anchor="ls")
            x += _tw(fs, t)
    return x - x0


# ---------------------------------------------------------------- vẽ từng thành phần
def _crop(img, pad=2):
    bb = img.getchannel("A").getbbox()
    if not bb:
        return img
    l, t, r, b = bb
    return img.crop((max(0, l - pad), max(0, t - pad), min(img.width, r + pad), min(img.height, b + pad)))


def render_mol(mol, cfg=None):
    """Hình một chất, nền trong suốt, cắt sát; độ dài liên kết cố định theo cfg nên mọi chất cùng cỡ."""
    c = cfg_of(cfg)
    bond = c["bond_cm"] * CM
    fpx = c["font_pt"] / 72 * DPI * 0.9
    m = Chem.Mol(mol)
    if c["clean"] or m.GetNumConformers() == 0:
        m.RemoveAllConformers()
        rdCoordGen.AddCoords(m)
    m = condense_groups(m, c["condense"])
    conf = m.GetConformer()
    xs = [conf.GetAtomPosition(i).x for i in range(m.GetNumAtoms())]
    ys = [conf.GetAtomPosition(i).y for i in range(m.GetNumAtoms())]
    bl = [conf.GetAtomPosition(b.GetBeginAtomIdx()).Distance(conf.GetAtomPosition(b.GetEndAtomIdx())) for b in m.GetBonds()]
    avg = (sum(bl) / len(bl)) if bl else 1.0
    w = int(((max(xs) - min(xs)) / avg + 5) * bond) + 40
    h = int(((max(ys) - min(ys)) / avg + 5) * bond) + 40
    w, h = min(w, 6000), min(h, 6000)
    d = rdMolDraw2D.MolDraw2DCairo(w, h)
    o = d.drawOptions()
    o.clearBackground = False
    o.fixedBondLength = bond
    o.fixedFontSize = int(fpx)
    o.bondLineWidth = max(2, round(bond * 0.034))
    o.explicitMethyl = False                       # khung xương: đầu mạch CH3 chỉ là nét gạch
    ff = _font_file()
    if ff:
        o.fontFile = ff
    o.addStereoAnnotation = False
    o.padding = 0.05
    o.multipleBondOffset = 0.16
    if c["bw"]:
        o.useBWAtomPalette()
    d.DrawMolecule(m)
    d.FinishDrawing()
    img = Image.open(io.BytesIO(d.GetDrawingText())).convert("RGBA")
    return _crop(img)


def _text_piece(s, px):
    """Chữ (có thể nhiều dòng) thành ảnh trong suốt; trả về (ảnh, y giữa theo trục chữ x)."""
    lines = str(s or "").split("\n")
    lh = int(px * 1.3)
    w = int(max(measure_text(l, px) for l in lines)) + 6
    h = lh * len(lines) + int(px * 0.5)
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    dr = ImageDraw.Draw(im)
    for k, l in enumerate(lines):
        base = int(px * 0.3) + int(px * 0.9) + k * lh
        draw_text(dr, 3 + (w - 6 - measure_text(l, px)) / 2, base, l, px)
    top = int(px * 0.3)
    mid = top + (len(lines) * lh) / 2 - px * 0.15 if len(lines) > 1 else top + int(px * 0.9) - px * 0.3
    return im, mid


def _plus_piece(bond):
    s = int(bond * 0.42)
    im = Image.new("RGBA", (s + 4, s + 4), (0, 0, 0, 0))
    dr = ImageDraw.Draw(im)
    lw = max(2, round(bond * 0.034))
    dr.line([(2, 2 + s // 2), (2 + s, 2 + s // 2)], fill="black", width=lw)
    dr.line([(2 + s // 2, 2), (2 + s // 2, 2 + s)], fill="black", width=lw)
    return im, 2 + s // 2


def _arrow_piece(it, bond, px):
    kind = it.get("kind") or "→"
    top, bot = str(it.get("top") or "").strip(), str(it.get("bot") or "").strip()
    tl, bl_ = (top.split("\n") if top else []), (bot.split("\n") if bot else [])
    tw = max([measure_text(l, px * 0.85) for l in tl + bl_] or [0])
    L = int(max(bond * 2.0, tw + bond * 0.5))
    lw = max(2, round(bond * 0.034))
    head, half = bond * 0.2, bond * 0.085
    lh = int(px * 0.85 * 1.25)
    up, dn = lh * len(tl), lh * len(bl_)
    pad = int(px * 0.3)
    H = up + dn + int(bond * 0.5) + pad * 2
    ymid = pad + up + int(bond * 0.25)
    im = Image.new("RGBA", (L + 8, H), (0, 0, 0, 0))
    dr = ImageDraw.Draw(im)
    x0, x1 = 4, 4 + L
    if kind == "⇌":
        gap = bond * 0.11
        ya, yb = ymid - gap, ymid + gap
        dr.line([(x0, ya), (x1, ya)], fill="black", width=lw)
        dr.polygon([(x1, ya), (x1 - head, ya - half * 1.7), (x1 - head * 0.6, ya)], fill="black")
        dr.line([(x0, yb), (x1, yb)], fill="black", width=lw)
        dr.polygon([(x0, yb), (x0 + head, yb + half * 1.7), (x0 + head * 0.6, yb)], fill="black")
    elif kind == "↔":
        dr.line([(x0 + head * 0.5, ymid), (x1 - head * 0.5, ymid)], fill="black", width=lw)
        dr.polygon([(x1, ymid), (x1 - head, ymid - half), (x1 - head, ymid + half)], fill="black")
        dr.polygon([(x0, ymid), (x0 + head, ymid - half), (x0 + head, ymid + half)], fill="black")
    else:
        dr.line([(x0, ymid), (x1 - head * 0.5, ymid)], fill="black", width=lw)
        dr.polygon([(x1, ymid), (x1 - head, ymid - half), (x1 - head, ymid + half)], fill="black")
    f = px * 0.85
    for k, l in enumerate(tl):                      # điều kiện ghi trên mũi tên, dòng cuối sát mũi tên
        base = ymid - bond * 0.12 - (len(tl) - 1 - k) * lh - (lh * 0.18 if kind == "⇌" else 0) - 3
        draw_text(dr, 4 + (L - measure_text(l, f)) / 2, base, l, f)
    for k, l in enumerate(bl_):
        base = ymid + bond * 0.12 + (lh * 0.95) + k * lh + (lh * 0.12 if kind == "⇌" else 0)
        draw_text(dr, 4 + (L - measure_text(l, f)) / 2, base, l, f)
    return im, ymid


def _mol_piece(it, cfg):
    m, _ = mol_from_block(it.get("mol"))
    if m is None:
        return None
    im = render_mol(m, cfg)
    lab = str(it.get("label") or "").strip()
    if not lab:
        return im, im.height / 2
    px = cfg_of(cfg)["font_pt"] / 72 * DPI * 0.85
    lp, _ = _text_piece(lab, px)
    w = max(im.width, lp.width)
    out = Image.new("RGBA", (w, im.height + lp.height), (0, 0, 0, 0))
    out.alpha_composite(im, ((w - im.width) // 2, 0))
    out.alpha_composite(lp, ((w - lp.width) // 2, im.height))
    return out, im.height / 2


# ---------------------------------------------------------------- một dòng
def compose_line(items, cfg=None):
    """Các khối của một dòng -> ảnh PNG (RGB, nền trắng, 300 dpi). None nếu dòng trống."""
    c = cfg_of(cfg)
    bond = c["bond_cm"] * CM
    px = c["font_pt"] / 72 * DPI
    parts = []
    for it in items or []:
        k = it.get("k")
        if k == "mol":
            p = _mol_piece(it, c)
        elif k == "txt":
            p = _text_piece(it.get("t", ""), px) if str(it.get("t", "")).strip() else None
        elif k == "plus":
            p = _plus_piece(bond)
        elif k == "arrow":
            p = _arrow_piece(it, bond, px)
        else:
            p = None
        if p is not None:
            parts.append((k, p[0], p[1]))
    if not parts:
        return None
    gap = int(bond * 0.45)
    above = max(m for _, _, m in parts)
    below = max(im.height - m for _, im, m in parts)
    W = sum(im.width for _, im, _ in parts) + gap * (len(parts) - 1)
    pad = int(bond * 0.2)
    canvas = Image.new("RGBA", (int(W + 2 * pad), int(above + below + 2 * pad)), (255, 255, 255, 255))
    x = pad
    for _, im, m in parts:
        canvas.alpha_composite(im, (int(x), int(pad + above - m)))
        x += im.width + gap
    return canvas.convert("RGB")


def png_bytes(img):
    b = io.BytesIO()
    img.save(b, "PNG", dpi=(DPI, DPI), optimize=True)
    return b.getvalue()


# ---------------------------------------------------------------- Word
def _add_runs(par, s, size_pt=None, bold=None):
    for t, mode in text_runs(s):
        r = par.add_run(t)
        if mode == "sub":
            r.font.subscript = True
        elif mode == "sup":
            r.font.superscript = True
        if size_pt:
            r.font.size = size_pt
        if bold is not None:
            r.bold = bold


def build_docx(title, blocks, cfg=None):
    """blocks = [{"cap": "Câu 1. ...", "items": [...]}]. Trả về (bytes .docx, danh sách cảnh báo)."""
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn
    from docx.shared import Cm, Inches, Pt

    c = cfg_of(cfg)
    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(21), Cm(29.7)
    sec.left_margin = sec.right_margin = sec.top_margin = sec.bottom_margin = Cm(2)
    st = doc.styles["Normal"]
    st.font.name = "Times New Roman"
    st.font.size = Pt(c["font_pt"])
    st.element.rPr.rFonts.set(qn("w:eastAsia"), "Times New Roman")
    usable = 17.0 - 0.2
    warns = []
    if str(title or "").strip():
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        _add_runs(p, title.strip(), Pt(c["font_pt"] + 3), True)
    for n, b in enumerate(blocks or [], 1):
        cap = str(b.get("cap") or "").strip()
        if cap:
            p = doc.add_paragraph()
            p.paragraph_format.space_after = Pt(2)
            p.paragraph_format.keep_with_next = True
            _add_runs(p, cap)
        img = compose_line(b.get("items"), c)
        if img is None:
            continue
        w_cm = img.width / CM
        if w_cm > usable:
            warns.append(f"Dòng {n} rộng {w_cm:.1f} cm, đã thu nhỏ cho vừa trang (rộng {usable:.1f} cm). Có thể giảm cỡ liên kết hoặc tách thành 2 dòng.")
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.LEFT if b.get("align") == "left" else WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.space_after = Pt(8)
        p.add_run().add_picture(io.BytesIO(png_bytes(img)), width=Inches(min(w_cm, usable) / 2.54))
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue(), warns
