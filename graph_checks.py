from rdkit import Chem

def _mol_from_graph(g):
    atoms = [a for a in (g.get("atoms") or []) if str(a.get("el", "C")).strip().upper() != "H"]
    rw, idx = Chem.RWMol(), {}
    for a in atoms:
        el = str(a.get("el", "C")).strip()
        idx[a["id"]] = rw.AddAtom(Chem.Atom(el[:1].upper() + el[1:].lower()))
    for b in g.get("bonds") or []:
        i, j = b[0], b[1]
        if i in idx and j in idx and i != j and rw.GetBondBetweenAtoms(idx[i], idx[j]) is None:
            rw.AddBond(idx[i], idx[j], Chem.BondType.SINGLE)
    m = rw.GetMol()
    m.UpdatePropertyCache(strict=False)
    Chem.FastFindRings(m)
    return m

def graph_has_spiro(g) -> bool:
    """Hai vòng chỉ chung đúng 1 nguyên tử (spiro). Bài vẽ tay hiếm khi có; thường là AI gộp hai vòng nối bằng một nét ngắn."""
    try:
        m = _mol_from_graph(g)
        Chem.GetSymmSSSR(m)
        rings = [set(r) for r in m.GetRingInfo().AtomRings()]
        return any(len(a & b) == 1 for i, a in enumerate(rings) for b in rings[i + 1:])
    except Exception:
        return False

def count_mismatch(g) -> bool:
    """So số nguyên tử từng nguyên tố trong đồ thị với số AI đếm riêng từ hình (khóa "dem")."""
    dem = g.get("dem")
    if not isinstance(dem, dict) or not dem:
        return False
    got = {}
    for a in g.get("atoms") or []:
        el = str(a.get("el", "C")).strip()
        el = el[:1].upper() + el[1:].lower()
        if el != "H":
            got[el] = got.get(el, 0) + 1
    try:
        want = {k[:1].upper() + k[1:].lower(): int(v) for k, v in dem.items() if int(v) > 0}
    except (TypeError, ValueError):
        return False
    return got != want

if __name__ == "__main__":
    # nicotine đúng: pyridin 1-6 (N=1), pyrrolidin 7-11 (N=7), nối 4-8, CH3 = 12
    ok = {"atoms": [{"id": i, "el": "N" if i in (1, 7) else "C"} for i in range(1, 13)],
          "bonds": [[1,2,2],[2,3,1],[3,4,2],[4,5,1],[5,6,2],[6,1,1],[4,8,1],[7,8,1],[8,9,1],[9,10,1],[10,11,1],[11,7,1],[7,12,1]],
          "dem": {"C": 10, "N": 2}}
    # bản đọc sai: đỉnh 4 và 8 bị gộp làm một -> 11 nguyên tử (spiro)
    bad = {"atoms": [a for a in ok["atoms"] if a["id"] != 8],
           "bonds": [[1,2,2],[2,3,1],[3,4,2],[4,5,1],[5,6,2],[6,1,1],[7,4,1],[4,9,1],[9,10,1],[10,11,1],[11,7,1],[7,12,1]],
           "dem": {"C": 10, "N": 2}}
    print("đúng :", graph_has_spiro(ok), count_mismatch(ok))
    print("sai  :", graph_has_spiro(bad), count_mismatch(bad))
