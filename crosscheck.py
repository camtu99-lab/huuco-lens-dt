from rdkit import Chem
from rdkit.Chem.inchi import MolToInchiKey

def same_structure(smi_a: str, smi_b: str) -> bool:
    """Hai SMILES có cùng cấu tạo không (bỏ qua cách viết, thơm/Kekulé, lập thể)."""
    a, b = Chem.MolFromSmiles(smi_a or ""), Chem.MolFromSmiles(smi_b or "")
    if a is None or b is None:
        return False
    return MolToInchiKey(a).split("-")[0] == MolToInchiKey(b).split("-")[0]

NAME_PROMPT = ('Chỉ trả về JSON {"smiles":"SMILES chuẩn của chất tên là: %s"}. '
               'Không giải thích. Nếu không chắc chắn đó là chất nào thì "smiles":"".')

def cross_check(read_smiles: str, name: str, ask_ai):
    """Trả về (khớp?, smiles_theo_tên). Dùng sau analyze_smiles: tên do AI đặt có khớp hình đã đọc không."""
    if not name:
        return True, ""
    try:
        by_name = (ask_ai([NAME_PROMPT % name], temperature=0, lang_note=False).get("smiles") or "").strip()
    except Exception:
        return True, ""          # AI bận: không chặn kết quả
    if not by_name or Chem.MolFromSmiles(by_name) is None:
        return True, ""
    return same_structure(read_smiles, by_name), by_name

if __name__ == "__main__":
    nic = "CN1CCCC1c1cccnc1"
    print(same_structure(nic, "c1cc(cnc1)C1CCCN1C"))            # True: cùng nicotine, viết khác
    print(same_structure(nic, "CN1CCCC1C1=CC2NC2C=C1"))          # False: đồng phân có vòng lạ
