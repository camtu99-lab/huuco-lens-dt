"""Danh mục 60 dạng lỗi vẽ công thức cấu tạo và các bộ kiểm tra tương ứng. Không phụ thuộc Streamlit/AI.

Ba nguồn phát hiện (cột "cach" trong CATALOG):
  tu_dong : phát hiện thẳng từ hình vẽ (đồ thị nguyên tử-liên kết), không cần đề    -> kiem_tra_do_thi()
  dap_an  : chỉ nhận ra khi có đáp án/đề để so (hình có thể là chất hợp lệ khác)       -> so_voi_dap_an()
  ai      : AI nhận xét cách trình bày trên ảnh (kém chắc chắn hơn, chỉ cảnh báo)       -> nhan_xet_trinh_bay()
"""
from rdkit import Chem
from rdkit.Chem import rdMolDescriptors

_NHOM = {
    1: "Sai hóa trị của nguyên tử", 2: "Sai số lượng liên kết", 3: "Sai cấu trúc mạch carbon", 4: "Sai nhóm chức",
    5: "Sai liên kết và vị trí nguyên tử", 6: "Sai hóa trị và điện tích", 7: "Sai cấu hình không gian", 8: "Sai quy ước trình bày",
}

# mã: (nhóm, mô tả, cách phát hiện)
CATALOG = {
    1: (1, "Carbon có 5 liên kết", "tu_dong"),
    2: (1, "Oxygen có 3 liên kết đơn nhưng không ghi điện tích", "tu_dong"),
    3: (1, "Nitrogen có 5 liên kết nhưng không ghi điện tích", "tu_dong"),
    4: (1, "Halogen có nhiều liên kết bất thường", "tu_dong"),
    5: (2, "Carbon chỉ có 2 hoặc 3 liên kết, không đủ hóa trị bằng H hoặc nguyên tử khác", "tu_dong"),
    6: (2, "Vẽ liên kết đôi thành liên kết đơn", "dap_an"),
    7: (2, "Vẽ liên kết ba thành liên kết đôi", "dap_an"),
    8: (2, "Vẽ liên kết đôi vượt quá khả năng hóa trị của nguyên tử", "tu_dong"),
    9: (2, "Một nguyên tử carbon có tổng bậc liên kết vượt quá 4", "tu_dong"),
    10: (2, "Hai nguyên tử liên kết với nhau bằng số liên kết không phù hợp hóa trị", "tu_dong"),
    11: (3, "Nối thiếu một nguyên tử carbon", "dap_an"),
    12: (3, "Nối thừa một nguyên tử carbon", "dap_an"),
    13: (3, "Vẽ sai vị trí nhánh carbon", "dap_an"),
    14: (3, "Vẽ nhánh ở carbon không đúng vị trí", "dap_an"),
    15: (3, "Vẽ sai số lượng nhánh", "dap_an"),
    16: (3, "Mạch carbon bị đứt đoạn nhưng vẫn thể hiện như một phân tử hoàn chỉnh", "tu_dong"),
    17: (3, "Vẽ vòng carbon không khép kín", "tu_dong"),
    18: (3, "Vẽ thừa hoặc thiếu cạnh trong vòng", "dap_an"),
    19: (3, "Vẽ sai số nguyên tử carbon trong vòng", "dap_an"),
    20: (3, "Vẽ liên kết giữa các carbon không đúng với cấu trúc cần biểu diễn", "dap_an"),
    21: (4, "Vẽ sai nhóm hydroxyl –OH", "dap_an"),
    22: (4, "Vẽ nhóm aldehyde –CHO thành –COOH", "dap_an"),
    23: (4, "Vẽ nhóm ketone thành aldehyde (hoặc ngược lại)", "dap_an"),
    24: (4, "Vẽ nhóm carboxyl –COOH thiếu nguyên tử O", "dap_an"),
    25: (4, "Vẽ ester –COO– thành ether –O–", "dap_an"),
    26: (4, "Vẽ ether sai vị trí nguyên tử O", "dap_an"),
    27: (4, "Vẽ amine sai số liên kết của N", "tu_dong"),
    28: (4, "Vẽ amide sai thứ tự liên kết C, O, N", "dap_an"),
    29: (4, "Vẽ nhóm nitro –NO₂ sai điện tích hoặc liên kết", "dap_an"),
    30: (4, "Vẽ nhóm halogen sai vị trí liên kết", "dap_an"),
    31: (5, "Vẽ H liên kết với H thay vì nguyên tử phù hợp", "tu_dong"),
    32: (5, "Vẽ O nối trực tiếp với O không phù hợp với chất dự kiến", "tu_dong"),
    33: (5, "Vẽ nguyên tử C nối sai vị trí với O, N, S", "dap_an"),
    34: (5, "Vẽ sai vị trí liên kết đôi trong mạch", "dap_an"),
    35: (5, "Vẽ sai vị trí liên kết ba", "dap_an"),
    36: (5, "Vẽ sai vị trí nhóm thế trên vòng benzene", "dap_an"),
    37: (5, "Vẽ nhầm vị trí ortho, meta, para", "dap_an"),
    38: (5, "Vẽ sai cấu trúc vòng thơm", "dap_an"),
    39: (6, "Thiếu điện tích dương trên nguyên tử mang điện tích dương", "tu_dong"),
    40: (6, "Thiếu điện tích âm trên nguyên tử mang điện tích âm", "tu_dong"),
    41: (6, "Ghi điện tích sai nguyên tử", "tu_dong"),
    42: (6, "Ghi điện tích dương thành âm", "tu_dong"),
    43: (6, "Ghi điện tích âm thành dương", "tu_dong"),
    44: (6, "Tổng điện tích phân tử không phù hợp với chất cần biểu diễn", "tu_dong"),
    45: (6, "Cấu trúc cộng hưởng không tuân thủ bảo toàn điện tích và electron", "tu_dong"),
    46: (7, "Vẽ sai cấu hình R/S", "dap_an"),
    47: (7, "Vẽ sai liên kết nêm đặc và nêm đứt", "dap_an"),
    48: (7, "Vẽ sai đồng phân cis/trans", "dap_an"),
    49: (7, "Vẽ sai đồng phân E/Z", "dap_an"),
    50: (7, "Vẽ sai cấu hình tại carbon bất đối", "dap_an"),
    51: (7, "Vẽ sai hướng nhóm thế trong vòng", "dap_an"),
    52: (7, "Vẽ sai cấu hình lập thể của hợp chất có nhiều trung tâm bất đối", "dap_an"),
    53: (8, "Vẽ nguyên tử carbon ở vị trí không rõ ràng trong công thức khung", "ai"),
    54: (8, "Bỏ ký hiệu nguyên tử dị tố O, N, S", "dap_an"),
    55: (8, "Không thể hiện H cần thiết khi công thức yêu cầu thể hiện đầy đủ", "tu_dong"),
    56: (8, "Đường liên kết không kết thúc đúng vị trí nguyên tử", "ai"),
    57: (8, "Đường liên kết chồng chéo gây hiểu nhầm", "ai"),
    58: (8, "Vẽ liên kết đôi không đúng quy ước hình học", "ai"),
    59: (8, "Đặt ký hiệu nguyên tử sai vị trí", "ai"),
    60: (8, "Hiểu sai các đỉnh và đầu mút của đoạn thẳng trong công thức khung", "ai"),
}
CACH_TEXT = {"tu_dong": "tự phát hiện từ hình vẽ", "dap_an": "so với đáp án của đề", "ai": "AI nhận xét ảnh (tham khảo)"}


def nhom_cua(code):
    return _NHOM[CATALOG[code][0]]


def mo_ta(code):
    return CATALOG[code][1]


# ---------------------------------------------------------------- kiểm tra thẳng trên đồ thị

# (nguyên tố, điện tích) -> các hóa trị hợp lệ. Nguyên tố/điện tích không có trong bảng thì không kiểm.
VAL = {
    ("C", 0): {4}, ("C", 1): {3}, ("C", -1): {3},
    ("N", 0): {3}, ("N", 1): {4}, ("N", -1): {2},
    ("O", 0): {2}, ("O", 1): {3}, ("O", -1): {1},
    ("S", 0): {2, 4, 6}, ("S", 1): {3}, ("S", -1): {1},
    ("P", 0): {3, 5},
    ("F", 0): {1}, ("Cl", 0): {1}, ("Br", 0): {1}, ("I", 0): {1},
    ("F", -1): {0}, ("Cl", -1): {0}, ("Br", -1): {0}, ("I", -1): {0},
    ("H", 0): {1}, ("H", 1): {0},
}
HALOGEN = ("F", "Cl", "Br", "I")
VN_EL = {"H": "hiđro", "C": "cacbon", "O": "oxi", "N": "nitơ", "Cl": "clo", "Br": "brom", "F": "flo", "I": "iot", "S": "lưu huỳnh", "P": "photpho"}
LEVEL = {c: "loi" for c in (1, 2, 3, 4, 5, 8, 9, 10, 27, 31, 39, 41, 42, 43)}
LEVEL.update({c: "canh_bao" for c in (16, 17, 32, 40, 44, 45, 55)})
ALLOW_RADICAL = False   # True: chấp nhận gốc tự do (CH2 đứng cuối nét đơn)


def _q(a):
    v = a.get("dien_tich", a.get("charge", 0))
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return 0


def _hnum(a):
    h = a.get("h")
    return int(h) if isinstance(h, (int, float)) and not isinstance(h, bool) else None


def _item(code, msg, atoms=(), bonds=()):
    return {"code": code, "level": LEVEL.get(code, "loi"), "msg": f"[Lỗi {code}] {msg}", "atoms": list(atoms), "bonds": [tuple(b) for b in bonds]}


def _bfs_hops(adj, s, t):
    seen, q = {s: 0}, [s]
    for u in q:
        if u == t:
            return seen[u]
        for w in adj.get(u, ()):
            if w not in seen:
                seen[w] = seen[u] + 1
                q.append(w)
    return None


def kiem_tra_do_thi(g, day_du_h=False):
    """g = {"atoms":[{id, el, h, dien_tich, x, y}], "bonds":[[id1, id2, bậc]]} (đã chuẩn hóa nguyên tố).
    Trả về danh sách {code, level('loi'|'canh_bao'), msg, atoms, bonds}. Không đoán chất mà học sinh định vẽ."""
    A = {a["id"]: dict(a, el=str(a.get("el", "C")).strip().capitalize()) for a in g.get("atoms") or []}
    B = [[b[0], b[1], int(b[2])] for b in g.get("bonds") or [] if b[0] != b[1] and b[0] in A and b[1] in A]
    out, bond_atoms = [], set()
    inc = {i: [] for i in A}
    for x, y, o in B:
        inc[x].append((y, o))
        inc[y].append((x, o))

    def maxv(el, q=0):
        s = VAL.get((el, q))
        return max(s) if s else None

    # --- cấp liên kết
    for x, y, o in B:
        ex, ey = A[x]["el"], A[y]["el"]
        if ex == "H" and ey == "H":
            out.append(_item(31, "H nối trực tiếp với H. H chỉ có hóa trị I và phải nối với nguyên tử khác của chất.", [x, y], [(x, y)]))
            bond_atoms |= {x, y}
            continue
        lim = [m for m in (maxv(ex, _q(A[x])), maxv(ey, _q(A[y]))) if m is not None]
        if lim and o > min(lim):
            who = ex if maxv(ex, _q(A[x])) == min(lim) else ey
            code = 8 if o == 2 else 10
            kind = {2: "đôi", 3: "ba"}.get(o, str(o))
            out.append(_item(code, f"Liên kết {kind} giữa {ex} và {ey} sai: {who} (hóa trị {min(lim)}) không tạo được liên kết {kind}.", [], [(x, y)]))
            bond_atoms |= {x, y}
        if ex == "O" and ey == "O" and o == 1:
            out.append(_item(32, "Hai nguyên tử O nối trực tiếp với nhau (–O–O–). Chỉ đúng với peoxit; nếu không phải thì hãy kiểm tra lại.", [], [(x, y)]))

    # --- cấp nguyên tử
    for i, a in A.items():
        el, q, h = a["el"], _q(a), _hnum(a)
        if (el, q) not in VAL and not any(k[0] == el for k in VAL):
            continue
        v = (h or 0) + sum(o for _, o in inc[i])
        allowed = VAL.get((el, q))
        multi = any(o > 1 for _, o in inc[i])
        n_o = sum(A[j]["el"] == "O" for j, _ in inc[i])
        nitro = el == "N" and q == 0 and n_o >= 2          # nhóm –NO2 viết theo SGK
        if allowed is None:                                   # điện tích lạ cho nguyên tố này
            out.append(_item(41, f"Điện tích {'+' if q > 0 else '−'} ghi trên {el} không hợp lý, hãy kiểm tra lại nguyên tử mang điện tích.", [i]))
            continue
        mx = max(allowed)
        if nitro:
            mx = 5
        sym = f"{el} ({VN_EL.get(el, el)})"
        if v > mx and i not in bond_atoms:
            if q == 0:
                if el == "C":
                    code = 9 if multi else 1
                    out.append(_item(code, f"Nguyên tử {sym} đang có {v} liên kết, tối đa chỉ 4.", [i]))
                elif el == "O":
                    out.append(_item(2, f"Nguyên tử {sym} có {v} liên kết, tối đa 2. O có 3 liên kết phải ghi điện tích dương (O⁺).", [i]))
                elif el == "N":
                    code = 39 if v == 4 else 3
                    tip = "N có 4 liên kết phải ghi điện tích dương (N⁺)." if v == 4 else "N có 5 liên kết không tồn tại ở dạng này; kiểm tra hóa trị và điện tích hình thức."
                    out.append(_item(code, f"Nguyên tử {sym} có {v} liên kết, tối đa 3. {tip}", [i]))
                elif el in HALOGEN:
                    out.append(_item(4, f"Nguyên tử {sym} có {v} liên kết, halogen trong hợp chất hữu cơ chỉ có 1 liên kết đơn.", [i]))
                else:
                    out.append(_item(10, f"Nguyên tử {sym} đang có {v} liên kết, tối đa chỉ {mx}.", [i]))
            else:
                _sai_dien_tich(out, i, a, el, q, v, sym)
            continue
        if q != 0 and v not in allowed and (h is not None or v > mx):
            _sai_dien_tich(out, i, a, el, q, v, sym)
            continue
        # H viết tường minh nhưng còn thiếu liên kết (CH2 ở cuối mạch, NH một nét...)
        if q == 0 and h is not None and h > 0 and not ALLOW_RADICAL and v < min(allowed) and not nitro:
            code = 27 if el == "N" else 5
            if el in ("C", "N", "O"):
                out.append(_item(code, f"Nguyên tử {sym} viết {el}H{h if h > 1 else ''} nhưng mới có {v} liên kết, cần đủ {min(allowed)} "
                                       f"(thiếu {min(allowed) - v}): thêm H hoặc nối thêm liên kết, vd. CH2 ở cuối mạch phải là CH3.", [i]))
        # O chỉ 1 liên kết, ghi rõ không có H: thiếu H hoặc thiếu điện tích âm
        if q == 0 and el == "O" and h == 0 and v == 1:
            out.append(_item(40, "O chỉ có 1 liên kết và không có H: nếu là ion thì phải ghi điện tích âm (O⁻), nếu không thì thiếu H (–OH).", [i]))
        if day_du_h and q == 0 and h is None and el == "C" and v < 4:
            out.append(_item(55, f"Công thức yêu cầu thể hiện đầy đủ nhưng C này mới có {v} liên kết, chưa vẽ/ghi {4 - v} H.", [i]))

    # --- điện tích toàn phân tử
    tot = sum(_q(a) for a in A.values())
    if tot != 0:
        out.append(_item(44, f"Tổng điện tích của hình vẽ là {tot:+d}, khác 0. Nếu đây là ion thì phải có ion trái dấu đi kèm hoặc ghi rõ là ion.", [i for i, a in A.items() if _q(a)]))
    for x, y, o in B:
        if _q(A[x]) and _q(A[x]) == _q(A[y]):
            out.append(_item(45, "Hai nguyên tử kề nhau cùng mang điện tích cùng dấu: kiểm tra lại cấu trúc cộng hưởng (bảo toàn điện tích và electron).", [x, y], [(x, y)]))

    # --- vòng không khép kín (dựa vào tọa độ x, y): hai đầu mút của một mạch dài nằm sát nhau mà không nối
    try:
        pts = {i: (float(a["x"]), float(a["y"])) for i, a in A.items() if "x" in a and "y" in a}
        lens = sorted(((pts[x][0] - pts[y][0]) ** 2 + (pts[x][1] - pts[y][1]) ** 2) ** 0.5 for x, y, _ in B if x in pts and y in pts)
        if lens:
            L = lens[len(lens) // 2]
            adj = {i: [j for j, _ in inc[i]] for i in A}
            ends = [i for i in A if A[i]["el"] != "H" and len([j for j in adj[i] if A[j]["el"] != "H"]) == 1 and i in pts]
            for ai in range(len(ends)):
                for bi in range(ai + 1, len(ends)):
                    u, w = ends[ai], ends[bi]
                    d = ((pts[u][0] - pts[w][0]) ** 2 + (pts[u][1] - pts[w][1]) ** 2) ** 0.5
                    hops = _bfs_hops(adj, u, w)
                    if d < 1.15 * L and hops is not None and hops >= 4 and w not in adj[u]:
                        out.append(_item(17, "Hai đầu mút của mạch nằm sát nhau nhưng chưa nối: nếu định vẽ vòng thì vòng chưa khép kín.", [u, w]))
    except (KeyError, TypeError, ValueError):
        pass
    return out


def _sai_dien_tich(out, i, a, el, q, v, sym):
    fits = [qq for (e, qq), vals in VAL.items() if e == el and v in vals and qq != q]
    if q < 0 and 1 in fits:
        out.append(_item(42, f"{sym} ghi điện tích âm nhưng với {v} liên kết phải mang điện tích dương (+).", [i]))
    elif q > 0 and -1 in fits:
        out.append(_item(43, f"{sym} ghi điện tích dương nhưng với {v} liên kết phải mang điện tích âm (−).", [i]))
    else:
        out.append(_item(41, f"Điện tích ghi trên {sym} không khớp với {v} liên kết của nó: điện tích có thể phải ghi ở nguyên tử khác.", [i]))


def thanh_phan(g):
    """Các thành phần liên thông (danh sách tập id, lớn trước). Mạch bị đứt đoạn (lỗi 16) khi có hơn 1 thành phần chứa nguyên tử nặng."""
    A = {a["id"]: str(a.get("el", "C")).capitalize() for a in g.get("atoms") or []}
    adj = {i: set() for i in A}
    for b in g.get("bonds") or []:
        if b[0] in adj and b[1] in adj and b[0] != b[1]:
            adj[b[0]].add(b[1]); adj[b[1]].add(b[0])
    seen, comps = set(), []
    for s in A:
        if s in seen:
            continue
        comp, q = {s}, [s]
        for u in q:
            for w in adj[u]:
                if w not in comp:
                    comp.add(w); q.append(w)
        seen |= comp
        comps.append(comp)
    return sorted(comps, key=len, reverse=True)


def canh_bao_dut_doan(so_nguyen_tu_roi):
    if so_nguyen_tu_roi >= 2:
        return _item(16, f"Có {so_nguyen_tu_roi} nguyên tử rời, không nối vào mạch chính: mạch carbon bị đứt đoạn nhưng vẫn vẽ như một phân tử hoàn chỉnh. "
                         "Nếu đó chỉ là vết mực thì bỏ qua.")
    return None


def nhan_xet_trinh_bay(trinh_bay):
    """Chuyển danh sách AI nhận xét trình bày [{ma, mo_ta}] (mã 53-60) thành cảnh báo. Chỉ nhận mã hợp lệ thuộc nhóm trình bày."""
    out = []
    for t in trinh_bay or []:
        try:
            code = int(t.get("ma"))
        except (AttributeError, TypeError, ValueError):
            continue
        if code in CATALOG and CATALOG[code][0] == 8 and code != 55:
            d = str(t.get("mo_ta") or "").strip()
            out.append({"code": code, "level": "canh_bao", "atoms": [], "bonds": [],
                        "msg": f"[Lỗi {code}] AI nhận xét: {mo_ta(code)}" + (f" ({d})" if d else "") + ". Cần đối chiếu lại với ảnh."})
    return out


# ---------------------------------------------------------------- so với đáp án

_GROUPS = {
    "ancol": "[CX4][OX2H]", "phenol": "c[OX2H]", "andehit": "[CX3;H1,H2](=O)", "xeton": "[#6][CX3](=O)[#6]",
    "axit": "[CX3](=O)[OX2H1]", "este": "[#6][CX3](=O)[OX2][#6]", "ete": "[OD2;!$(O-C=O)]([CX4,c])[CX4,c]",
    "amit": "[NX3][CX3]=O", "nitro": "[$([N+](=O)[O-]),$(N(=O)=O)]", "halogen": "[F,Cl,Br,I]",
    "C=C": "C=C", "C#C": "C#C", "C=O": "[#6]=O",
}
_PAT = {k: Chem.MolFromSmarts(v) for k, v in _GROUPS.items()}


def _gc(m):
    return {k: len(m.GetSubstructMatches(p)) for k, p in _PAT.items()}


def _count(m, sym):
    return sum(1 for a in m.GetAtoms() if a.GetSymbol() == sym)


def _noiso(m):
    mm = Chem.Mol(m)
    Chem.RemoveStereochemistry(mm)
    return Chem.MolToSmiles(mm)


def _ring_sizes(m):
    return sorted(len(r) for r in m.GetRingInfo().AtomRings())


def _n_subst_ring(m):
    """Số nhóm thế gắn trên vòng benzen (nếu đúng 1 vòng thơm 6 cạnh), None nếu không áp dụng."""
    rings = [set(r) for r in m.GetRingInfo().AtomRings() if len(r) == 6 and all(m.GetAtomWithIdx(i).GetIsAromatic() for i in r)]
    if len(rings) != 1:
        return None
    r = rings[0]
    return sum(1 for i in r for n in m.GetAtomWithIdx(i).GetNeighbors() if n.GetIdx() not in r)


def _branching(m):
    """(số C phân nhánh bậc >=3 trong khung C, độ dài mạch C dài nhất) cho hợp chất không vòng."""
    cs = [a.GetIdx() for a in m.GetAtoms() if a.GetSymbol() == "C"]
    adj = {i: [n.GetIdx() for n in m.GetAtomWithIdx(i).GetNeighbors() if n.GetSymbol() == "C"] for i in cs}
    br = sum(1 for i in cs if len(adj[i]) >= 3)
    best = 0
    for s in cs:
        seen, q = {s: 1}, [s]
        for u in q:
            for w in adj[u]:
                if w not in seen:
                    seen[w] = seen[u] + 1
                    q.append(w)
        best = max(best, max(seen.values()))
    return br, best


def _stereo(m):
    cc = dict(Chem.FindMolChiralCenters(m, includeUnassigned=False))
    ez = {}
    for b in m.GetBonds():
        if b.GetStereo() != Chem.BondStereo.STEREONONE:
            ez[(b.GetBeginAtomIdx(), b.GetEndAtomIdx())] = str(b.GetStereo())
    return cc, ez, m


def so_voi_dap_an(ms, mt):
    """So hình học sinh (ms) với đáp án (mt), cả hai là mol RDKit. Trả về danh sách {code, level:'loi', msg} theo mức khả dĩ nhất.
    Đây là chẩn đoán gợi ý: một hình sai thường rơi vào nhiều dạng cùng lúc, nên có thể trả về vài mã."""
    out, seen = [], set()

    def add(code, msg):
        if code not in seen:
            seen.add(code)
            out.append({"code": code, "level": "loi", "msg": f"[Lỗi {code}] {msg}"})

    if ms is None or mt is None:
        return out
    same_flat = _noiso(ms) == _noiso(mt)
    gs, gt = _gc(ms), _gc(mt)
    cs_, ct_ = _count(ms, "C"), _count(mt, "C")
    same_formula = rdMolDescriptors.CalcMolFormula(ms) == rdMolDescriptors.CalcMolFormula(mt)

    # điện tích
    qs = sum(a.GetFormalCharge() for a in ms.GetAtoms()); qt = sum(a.GetFormalCharge() for a in mt.GetAtoms())
    if qs != qt:
        add(44, f"Tổng điện tích hình vẽ là {qs:+d}, đáp án là {qt:+d}.")
    ps, ns = sum(a.GetFormalCharge() > 0 for a in ms.GetAtoms()), sum(a.GetFormalCharge() < 0 for a in ms.GetAtoms())
    pt, nt = sum(a.GetFormalCharge() > 0 for a in mt.GetAtoms()), sum(a.GetFormalCharge() < 0 for a in mt.GetAtoms())
    if (ps, ns) != (pt, nt):
        if ps == nt and ns == pt and ps != ns:
            add(42 if ns > 0 else 43, "Dấu điện tích bị đảo so với đáp án.")
        elif ps < pt:
            add(39, "Thiếu điện tích dương so với đáp án.")
        elif ns < nt:
            add(40, "Thiếu điện tích âm so với đáp án.")
        else:
            add(41, "Có điện tích ghi sai nguyên tử so với đáp án.")

    # mạch carbon / vòng
    if cs_ < ct_:
        add(11, f"Thiếu {ct_ - cs_} nguyên tử C so với đáp án.")
    elif cs_ > ct_:
        add(12, f"Thừa {cs_ - ct_} nguyên tử C so với đáp án.")
    rs, rt = _ring_sizes(ms), _ring_sizes(mt)
    if rt and not rs and cs_ == ct_:
        add(17, "Đáp án có vòng nhưng hình em vẽ là mạch hở: vòng chưa khép kín.")
    elif rs != rt and (rs or rt):
        cin = lambda m: len({i for r in m.GetRingInfo().AtomRings() for i in r if m.GetAtomWithIdx(i).GetSymbol() == "C"})
        if len(rs) == len(rt) and cin(ms) != cin(mt):
            add(19, f"Số nguyên tử C trong vòng khác đáp án (em vẽ {cin(ms)}, đề cần {cin(mt)}).")
        else:
            add(18, f"Vòng khác đáp án (em vẽ vòng {rs or 'không có'}, đề cần vòng {rt or 'không có'}): thừa hoặc thiếu cạnh.")

    # dị tố
    for el in ("O", "N", "S", "F", "Cl", "Br", "I"):
        a, b = _count(ms, el), _count(mt, el)
        if a < b:
            add(54, f"Thiếu {b - a} nguyên tử {el} so với đáp án (kiểm tra có bỏ sót ký hiệu {el} không).")

    # nhóm chức
    if gt["axit"] > gs["axit"]:
        add(24, "Đáp án có nhóm –COOH nhưng hình em vẽ thiếu nguyên tử O của nhóm carboxyl.")
    if gs["axit"] > gt["axit"] and gt["andehit"] > gs["andehit"]:
        add(22, "Đáp án là nhóm –CHO nhưng em vẽ thành –COOH.")
    if (gt["xeton"] > gs["xeton"] and gs["andehit"] > gt["andehit"]) or (gt["andehit"] > gs["andehit"] and gs["xeton"] > gt["xeton"]):
        add(23, "Nhầm giữa nhóm xeton (C=O giữa mạch) và anđehit (–CHO ở đầu mạch).")
    if gt["este"] > gs["este"] and gs["ete"] > gt["ete"]:
        add(25, "Đáp án là este –COO– nhưng em vẽ thành ete –O–.")
    if gt["amit"] > gs["amit"] and _count(ms, "N") == _count(mt, "N") and _count(ms, "O") == _count(mt, "O"):
        add(28, "Nhóm amit sai thứ tự nối C, O, N.")
    if gt["nitro"] != gs["nitro"] and _count(ms, "N") and _count(mt, "N"):
        add(29, "Nhóm nitro –NO₂ vẽ sai liên kết hoặc điện tích.")
    if (gt["ancol"] + gt["phenol"]) != (gs["ancol"] + gs["phenol"]) and _count(mt, "O"):
        add(21, "Nhóm hiđroxyl –OH khác đáp án (thiếu, thừa hoặc nối sai).")
    nsub = lambda m: sorted(len(a.GetNeighbors()) for a in m.GetAtoms() if a.GetSymbol() == "N")
    if _count(ms, "N") == _count(mt, "N") and _count(mt, "N") and nsub(ms) != nsub(mt):
        add(27, "Số liên kết của nguyên tử N (bậc amin) khác đáp án.")
    halo = lambda m: sorted((a.GetSymbol(), tuple(sorted(n.GetSymbol() + str(n.GetDegree()) for n in a.GetNeighbors()))) for a in m.GetAtoms() if a.GetSymbol() in HALOGEN)
    if same_formula and gt["halogen"] and halo(ms) != halo(mt):
        add(30, "Nguyên tử halogen gắn vào vị trí khác đáp án.")
    if same_formula and gt["ete"] and gt["ete"] == gs["ete"] and not same_flat:
        add(26, "Nguyên tử O của ete đặt sai vị trí trong mạch.")

    # liên kết bội
    if gs["C#C"] < gt["C#C"] and gs["C=C"] > gt["C=C"]:
        add(7, "Đáp án có liên kết ba nhưng em vẽ thành liên kết đôi.")
    elif (gs["C=C"] + gs["C=O"]) < (gt["C=C"] + gt["C=O"]):
        add(6, "Thiếu liên kết đôi: em vẽ liên kết đôi của đáp án thành liên kết đơn.")
    elif same_formula and not same_flat:
        if gt["C#C"] and gs["C#C"] == gt["C#C"]:
            add(35, "Liên kết ba đặt sai vị trí trong mạch.")
        elif gt["C=C"] and gs["C=C"] == gt["C=C"] and not rs:
            add(34, "Liên kết đôi đặt sai vị trí trong mạch.")

    # vòng thơm
    ar = lambda m: sum(a.GetIsAromatic() for a in m.GetAtoms())
    if ar(mt) and not ar(ms):
        add(38, "Đáp án có vòng thơm nhưng hình em vẽ không phải vòng thơm.")
    elif same_formula and not same_flat and _n_subst_ring(ms) is not None and _n_subst_ring(ms) == _n_subst_ring(mt):
        add(37 if _n_subst_ring(mt) == 2 else 36, "Vị trí các nhóm thế trên vòng benzen khác đáp án" + (" (nhầm ortho/meta/para)." if _n_subst_ring(mt) == 2 else "."))

    # nhánh (chỉ khi cùng công thức phân tử, không vòng)
    if same_formula and not same_flat and not rs and not rt and cs_ >= 4:
        bs, ls = _branching(ms); bt, lt = _branching(mt)
        if bs != bt:
            add(15, f"Số nhánh khác đáp án (em vẽ {bs} chỗ phân nhánh, đề cần {bt}).")
        else:
            if ls == lt:
                add(13, "Nhánh carbon gắn sai vị trí trên mạch chính so với đáp án.")
            else:
                add(14, "Nhánh gắn ở carbon không đúng vị trí nên mạch chính dài khác đáp án (em vẽ mạch chính " f"{ls} C, đề cần {lt} C).")

    # lập thể: cùng cấu tạo phẳng nhưng khác lập thể
    if same_flat:
        cc_s, ez_s, _ = _stereo(ms); cc_t, ez_t, _ = _stereo(mt)
        if cc_t and cc_s != cc_t:
            in_ring = any(mt.GetRingInfo().NumAtomRings(i) for i in cc_t)
            if not cc_s:
                add(47, "Đáp án có tâm bất đối nhưng hình em vẽ chưa thể hiện liên kết nêm/đứt.")
            elif len(cc_t) >= 2:
                add(52, "Cấu hình lập thể của hợp chất nhiều tâm bất đối khác đáp án.")
            elif in_ring:
                add(51, "Hướng nhóm thế trong vòng khác đáp án.")
            else:
                add(46 if set(cc_s.values()) != set(cc_t.values()) else 50, "Cấu hình R/S tại carbon bất đối khác đáp án.")
        if ez_t and ez_s != ez_t:
            b0 = next(iter(ez_t))
            a1, a2 = mt.GetAtomWithIdx(b0[0]), mt.GetAtomWithIdx(b0[1])
            hs = a1.GetTotalNumHs() > 0 and a2.GetTotalNumHs() > 0
            add(48 if hs else 49, "Đồng phân " + ("cis/trans" if hs else "E/Z") + " khác đáp án.")
    if not out and not same_flat:
        add(20, "Liên kết giữa các nguyên tử C không đúng với cấu trúc cần biểu diễn.")
    return out
