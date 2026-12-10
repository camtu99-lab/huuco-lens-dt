"""Đổi công thức hóa học học sinh gõ (C2H5OH, CH3COOH, CH3-CH(OH)-CH3, C6H5NH2...) thành SMILES để máy phân tích.

Thứ tự thử:
1. Công thức cấu tạo thu gọn: ghép các nhóm CH3, CH2, OH, COOH, C2H5, C6H5... theo thứ tự, hỗ trợ nhánh trong ngoặc,
   nối đôi (=), nối ba (≡), nhóm lặp (CH2)n. Mỗi nguyên tử viết sẵn số H nên sai hóa trị là bị bắt ngay.
2. Công thức phân tử quen thuộc (C2H6O, C6H12O6...): tra bảng chất phổ biến; chất có nhiều đồng phân thì báo rõ đã chọn chất nào.
3. Nếu chuỗi vốn là mã SMILES hợp lệ (ví dụ CCO) thì vẫn nhận, để không làm hỏng các nơi khác của app.
"""
import re

from rdkit import Chem, RDLogger

RDLogger.DisableLog("rdApp.error")      # thử nhiều cách đọc, lỗi cú pháp trung gian là bình thường, không in ra

_TRANS = str.maketrans({"₀": "0", "₁": "1", "₂": "2", "₃": "3", "₄": "4", "₅": "5", "₆": "6", "₇": "7", "₈": "8", "₉": "9",
                        "−": "-", "–": "-", "—": "-", "≡": "#", "﹣": "-", "·": "", "•": ""})

# token -> (mảnh SMILES bắt đầu bằng nguyên tử nối với phần trước, đơn trị?)
# "đơn trị" = nhóm chỉ còn một hóa trị tự do (CH3, OH, Cl, COOH...), dùng để phân biệt nhánh (CH3)2 và đoạn lặp (CH2)n.
_U = {
    "CH3": ("[CH3]", True), "H3C": ("[CH3]", True),
    "CH2": ("[CH2]", False), "H2C": ("[CH2]", False),
    "CH": ("[CH]", False), "HC": ("[CH]", False),
    "C": ("[C]", False),
    "OH": ("[OH]", True), "HO": ("[OH]", True),
    "O": ("[O]", False),
    "NH2": ("[NH2]", True), "H2N": ("[NH2]", True),
    "NH": ("[NH]", False), "HN": ("[NH]", False),
    "N": ("[N]", False),
    "SH": ("[SH]", True), "HS": ("[SH]", True), "S": ("[S]", False),
    "F": ("[F]", True), "Cl": ("[Cl]", True), "Br": ("[Br]", True), "I": ("[I]", True),
    "COOH": ("[C](=O)[OH]", True), "HOOC": ("[OH][C](=O)", True),
    "COO": ("[C](=O)[O]", False), "HCOO": ("[CH](=O)[O]", False), "HCOOH": ("[CH](=O)[OH]", False),
    "CHO": ("[CH]=O", True), "OHC": ("O=[CH]", True),
    "CO": ("[C](=O)", False),
    "NO2": ("[N+](=O)[O-]", True), "O2N": ("[O-][N+](=O)", True),
    "CN": ("[C]#N", True),
    "C2H5": ("[CH2]([CH3])", True), "C3H7": ("[CH2]([CH2][CH3])", True),
    "C4H9": ("[CH2]([CH2][CH2][CH3])", True), "C5H11": ("[CH2]([CH2][CH2][CH2][CH3])", True),
    "C2H3": ("[CH](=[CH2])", True),
    "C6H5": ("PHENYL", True),
}
_TOKS = sorted(_U, key=len, reverse=True)
# nhóm thế đơn trị: đứng giữa mạch (CH3CHClCH3, CH3CHOHCH3, CF3COOH) thì là nhánh của nguyên tử trước, không nối tiếp mạch
_SUBST = {"OH", "HO", "NH2", "H2N", "SH", "HS", "F", "Cl", "Br", "I", "NO2", "O2N"}
_SYMS = {"(", ")", "-", "=", "#"}


def _tokenizations(s, limit=40):
    """Các cách tách chuỗi thành token (ưu tiên token dài), sinh lần lượt, tối đa `limit` cách."""
    out = []

    def go(i, acc):
        if len(out) >= limit:
            return
        if i == len(s):
            out.append(list(acc))
            return
        c = s[i]
        if c in _SYMS:
            go(i + 1, acc + [c])
            return
        if c.isdigit():
            j = i
            while j < len(s) and s[j].isdigit():
                j += 1
            go(j, acc + [s[i:j]])
            return
        for t in _TOKS:
            if s.startswith(t, i):
                go(i + len(t), acc + [t])

    go(0, [])
    return out


def _chain(tk, i, nested):
    """Đọc một chuỗi. Trả về (smiles, nhóm cuối đơn trị?, bắt đầu bằng liên kết bội?, vị trí tiếp). None nếu sai cú pháp."""
    s, bond, pend = "", "", []
    mono, starts_bond = False, None
    n = len(tk)
    while i < n:
        t = tk[i]
        if t == "-":
            i += 1
            continue
        if t in ("=", "#"):
            if starts_bond is None:
                starts_bond = True
            bond, i = t, i + 1
            continue
        if t == ")":
            if not nested:
                return None
            return s, mono, bool(starts_bond), i + 1
        if t == "(":
            r = _chain(tk, i + 1, True)
            if r is None:
                return None
            inner, imono, ibond, i = r
            if not inner:
                return None
            k = 1
            if i < n and tk[i].isdigit():
                k, i = int(tk[i]), i + 1
            if starts_bond is None:
                starts_bond = False
            if not s:
                pend += [inner] * k           # (CH3)2CH...: nhánh gắn vào nguyên tử kế tiếp
            elif imono or ibond:
                s += "".join(f"({inner})" for _ in range(k))
            else:
                s += inner * k                # (CH2)n: đoạn lặp nằm trong mạch chính
                mono = imono
            continue
        if t.isdigit():
            return None
        frag, m = _U[t]
        if starts_bond is None:
            starts_bond = False
        if frag == "PHENYL":
            rest = _chain(tk, i + 1, nested)
            if rest is None:
                return None
            rs, rmono, _, j = rest
            body = "c1(" + bond + rs + ")ccccc1" if rs else "c1ccccc1"
            s += body + "".join(f"({p})" for p in pend)
            return s, (rmono if rs else True), bool(starts_bond), j
        i += 1
        k = 1
        if t in _SUBST and i < n and tk[i].isdigit():       # CHCl3, CCl4, CF3...
            k, i = int(tk[i]), i + 1
        more = i < n and tk[i] != ")"
        if t in _SUBST and s and more:
            s += "".join(f"({bond}{frag})" for _ in range(k))      # nhóm thế giữa mạch: toàn bộ là nhánh
        else:
            s += "".join(f"({bond}{frag})" for _ in range(k - 1)) + bond + frag
        s += "".join(f"({p})" for p in pend)
        bond, pend, mono = "", [], m
    if nested or bond:        # thiếu dấu đóng ngoặc hoặc liên kết bội ở cuối chuỗi
        return None
    return s, mono, bool(starts_bond), i


def _valid(smi):
    m = Chem.MolFromSmiles(smi)
    if m is None:
        return None
    if any(a.GetNumRadicalElectrons() for a in m.GetAtoms()) or "." in Chem.MolToSmiles(m):
        return None
    return Chem.MolToSmiles(m)


def condensed_to_smiles(text):
    """Công thức cấu tạo thu gọn -> SMILES chuẩn, hoặc None."""
    s = re.sub(r"\s+", "", (text or "").translate(_TRANS))
    if not s or not re.fullmatch(r"[A-Za-z0-9()=#\-]+", s):
        return None
    for tk in _tokenizations(s):
        r = _chain(tk, 0, False)
        if r is None or not r[0]:
            continue
        smi = _valid(r[0])
        if smi:
            return smi
    return None


# ---------- công thức phân tử quen thuộc ----------
# khóa Hill (C, H rồi theo abc) -> (SMILES, tên, có nhiều đồng phân phổ biến?)
_BANK = {
    "CH4": ("C", "metan", False), "C2H6": ("CC", "etan", False), "C3H8": ("CCC", "propan", False),
    "C4H10": ("CCCC", "butan", True), "C5H12": ("CCCCC", "pentan", True), "C6H14": ("CCCCCC", "hexan", True),
    "C7H16": ("CCCCCCC", "heptan", True), "C8H18": ("CCCCCCCC", "octan", True),
    "C2H4": ("C=C", "eten (etilen)", False), "C3H6": ("C=CC", "propen", True), "C4H8": ("C=CCC", "but-1-en", True),
    "C5H10": ("C=CCCC", "pent-1-en", True),
    "C2H2": ("C#C", "etin (axetilen)", False), "C3H4": ("CC#C", "propin", True), "C4H6": ("C=CC=C", "buta-1,3-đien", True),
    "C5H8": ("C=CC(C)=C", "isopren", True),
    "C6H6": ("c1ccccc1", "benzen", False), "C7H8": ("Cc1ccccc1", "toluen", False), "C8H8": ("C=Cc1ccccc1", "stiren", False),
    "C8H10": ("CCc1ccccc1", "etylbenzen", True), "C10H8": ("c1ccc2ccccc2c1", "naphtalen", False),
    "CH4O": ("CO", "metanol", False), "C2H6O": ("CCO", "etanol", True), "C3H8O": ("CCCO", "propan-1-ol", True),
    "C4H10O": ("CCCCO", "butan-1-ol", True),
    "CH2O": ("C=O", "metanal (fomanđehit)", False), "C2H4O": ("CC=O", "etanal (anđehit axetic)", True),
    "C3H6O": ("CC(C)=O", "propanon (axeton)", True),
    "CH2O2": ("OC=O", "axit fomic", False), "C2H4O2": ("CC(=O)O", "axit axetic", True),
    "C3H6O2": ("CCC(=O)O", "axit propionic", True), "C4H8O2": ("CCCC(=O)O", "axit butanoic", True),
    "C2H6O2": ("OCCO", "etylen glicol", False), "C3H8O3": ("OCC(O)CO", "glixerol", False),
    "C6H12O6": ("OCC(O)C(O)C(O)C(O)C=O", "glucozơ (dạng mạch hở)", True),
    "CH5N": ("CN", "metylamin", False), "C2H7N": ("CCN", "etylamin", True), "C3H9N": ("CCCN", "propylamin", True),
    "C6H7N": ("Nc1ccccc1", "anilin", False), "C6H6O": ("Oc1ccccc1", "phenol", False),
    "CH3Cl": ("CCl", "clorometan", False), "C2H5Cl": ("CCCl", "cloetan", False), "CH2Cl2": ("ClCCl", "điclometan", False),
    "CHCl3": ("ClC(Cl)Cl", "triclometan (cloroform)", False), "CCl4": ("ClC(Cl)(Cl)Cl", "tetraclometan", False),
    "C2H3Cl": ("C=CCl", "vinyl clorua", False), "C2H5Br": ("CCBr", "bromoetan", False),
    "C6H5Cl": ("Clc1ccccc1", "clobenzen", False), "C6H5Br": ("Brc1ccccc1", "brombenzen", False),
    "C2H5NO2": ("NCC(=O)O", "glyxin", True), "C3H7NO2": ("CC(N)C(=O)O", "alanin", True),
    "CH4N2O": ("NC(N)=O", "ure", False), "C2H3N": ("CC#N", "axetonitrin", False),
    "C3H4O2": ("C=CC(=O)O", "axit acrylic", True), "C2H2O4": ("OC(=O)C(O)=O", "axit oxalic", False),
    "CO": ("[C-]#[O+]", "cacbon monoxit", False), "CO2": ("O=C=O", "cacbon đioxit", False),
}


def _hill(counts):
    rest = sorted(k for k in counts if k not in ("C", "H"))
    order = (["C"] + (["H"] if "H" in counts else []) + rest) if "C" in counts else sorted(counts)
    return "".join(k + (str(counts[k]) if counts[k] > 1 else "") for k in order)


def molecular_lookup(text):
    """Công thức phân tử thuần (C2H6O) -> (SMILES, tên, nhiều đồng phân?) hoặc None."""
    s = (text or "").translate(_TRANS).replace(" ", "")
    if not re.fullmatch(r"(?:[A-Z][a-z]?\d*)+", s):
        return None
    els = re.findall(r"[A-Z][a-z]?", s)
    if len(els) != len(set(els)):      # nguyên tố lặp lại (CH3CHOHCH3...) là công thức cấu tạo viết sai, không phải công thức phân tử
        return None
    counts = {}
    for el, n in re.findall(r"([A-Z][a-z]?)(\d*)", s):
        counts[el] = counts.get(el, 0) + int(n or 1)
    return _BANK.get(_hill(counts))


def _fix_case(s):
    """c2h5oh -> C2H5OH (chỉ dùng khi chuỗi gõ toàn chữ thường)."""
    u = s.upper()
    return re.sub(r"CL", "Cl", re.sub(r"BR", "Br", u))


def formula_to_smiles(text):
    """Trả về (smiles, ghi_chú) nếu đọc được; (None, thông báo lỗi) nếu không."""
    raw = (text or "").strip()
    if not raw:
        return None, "Hãy nhập công thức, ví dụ C2H5OH hoặc CH3COOH."
    cands = [raw] + ([_fix_case(raw)] if raw == raw.lower() and re.search(r"[a-z]", raw) else [])
    for t in cands:
        smi = condensed_to_smiles(t)
        if smi:
            return smi, ""
    for t in cands:
        hit = molecular_lookup(t)
        if hit:
            smi, name, amb = hit
            note = (f"Công thức phân tử {t.strip()} có nhiều đồng phân; đã chọn {name}. Muốn chất khác, hãy viết công thức cấu tạo thu gọn "
                    f"(ví dụ CH3OCH3).") if amb else ""
            return Chem.MolToSmiles(Chem.MolFromSmiles(smi)) if Chem.MolFromSmiles(smi) else smi, note
    if re.fullmatch(r"[A-Za-z0-9@+\-\[\]()=#$/\\%.:]+", raw):
        m = Chem.MolFromSmiles(raw)
        if m is not None:
            return Chem.MolToSmiles(m), ""
    return None, ("Chưa đọc được công thức này. Hãy viết công thức cấu tạo thu gọn như CH3CH2OH, C2H5OH, CH3COOH, "
                  "CH2=CH2, CH3CH(OH)CH3, C6H5OH (kiểm tra số H của từng nhóm).")


# ---------- SMILES -> công thức cấu tạo thu gọn (mạch hở) ----------
def smiles_to_condensed(smi):
    """CC(Br)CBr -> CH3-CHBr-CH2Br. Trả về None nếu là mạch vòng, ion, ít hơn 2 C hoặc không đọc ngược lại đúng được."""
    m = Chem.MolFromSmiles(smi or "")
    if (m is None or m.GetRingInfo().NumRings() or "." in smi
            or any(a.GetFormalCharge() or a.GetSymbol() not in ("C", "H", "O", "N", "S", "F", "Cl", "Br", "I") for a in m.GetAtoms())
            or sum(a.GetSymbol() == "C" for a in m.GetAtoms()) < 2):
        return None
    chain = {a.GetIdx() for a in m.GetAtoms() if a.GetSymbol() == "C" or a.GetDegree() > 1}
    nbrs = lambda i: [x.GetIdx() for x in m.GetAtomWithIdx(i).GetNeighbors()]
    order = lambda i, j: m.GetBondBetweenAtoms(i, j).GetBondTypeAsDouble()
    hyd = lambda n: "" if not n else "H" if n == 1 else f"H{n}"

    def atom(i):
        a = m.GetAtomWithIdx(i)
        return a.GetSymbol() + hyd(a.GetTotalNumHs())

    def paths(i, prev):
        nxt = [j for j in nbrs(i) if j != prev and j in chain]
        return [[i]] if not nxt else [[i] + p for j in nxt for p in paths(j, i)]

    def write(path, parent=None):
        out = ""
        for k, i in enumerate(path):
            if k:
                out += {2.0: "=", 3.0: "≡"}.get(order(path[k - 1], i), "-")
            used = {parent if k == 0 else path[k - 1], path[k + 1] if k + 1 < len(path) else None}
            side = [j for j in nbrs(i) if j not in used]
            dbl = [j for j in side if m.GetAtomWithIdx(j).GetSymbol() == "O" and order(i, j) == 2]
            text = atom(i) + "O" * len(dbl)
            groups = []
            for j in side:
                if j in dbl:
                    continue
                if j in chain:
                    sub = max(paths(j, i), key=len)
                    groups.append(write(sub, i))
                else:
                    groups.append(atom(j) if atom(j) != "OH" else "OH")
            for g in dict.fromkeys(groups):
                c = groups.count(g)
                plain = g in ("F", "Cl", "Br", "I")
                text += (g + (str(c) if c > 1 else "")) if plain else f"({g})" + (str(c) if c > 1 else "")
            out += text
        return out

    ends = [i for i in chain if sum(j in chain for j in nbrs(i)) <= 1]
    cands = [p for e in ends for p in paths(e, None)]
    if not cands:
        return None
    longest = max(len(p) for p in cands)
    target = Chem.MolToSmiles(m, isomericSmiles=False)
    good = []
    for p in (p for p in cands if len(p) == longest):
        s = write(p)
        # cách viết SGK: -COOH, -CH2OH, -COO-
        short = re.sub(r"CH2\((OH|NH2)\)", r"CH2\1", s.replace("CO(OH)", "COOH")).replace("-CO-O-", "-COO-")
        s = short if condensed_to_smiles(short) == target else s
        if condensed_to_smiles(s) == target:
            first = m.GetAtomWithIdx(p[0])
            bond_at = next((k for k in range(len(p) - 1) if order(p[k], p[k + 1]) > 1), 99)
            good.append(((bond_at, not (first.GetSymbol() == "C" and first.GetTotalNumHs() == 3), "-O-CO-" in s, s.count("("), s), s))
    return min(good)[1] if good else None
