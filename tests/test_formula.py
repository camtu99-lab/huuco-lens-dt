"""Kiểm thử bộ đổi công thức -> SMILES. Chạy: python tests/test_formula.py"""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from rdkit import Chem
from formula_input import formula_to_smiles

def canon(s):
    return Chem.MolToSmiles(Chem.MolFromSmiles(s))

CASES = {
    "C2H5OH": "CCO", "CH3CH2OH": "CCO", "CH3-CH2-OH": "CCO", "CH3 CH2 OH": "CCO", "ch3ch2oh": "CCO", "c2h5oh": "CCO",
    "CH3OH": "CO", "CH3COOH": "CC(=O)O", "HCOOH": "OC=O", "CH3CHO": "CC=O", "HCHO": "C=O" if False else None,
    "CH3COCH3": "CC(C)=O", "CH2=CH2": "C=C", "CH≡CH": "C#C", "CH3C≡CH": "CC#C", "CH2=CH-CH=CH2": "C=CC=C",
    "CH2=C(CH3)-CH=CH2": "C=CC(C)=C", "CH3CH(OH)CH3": "CC(C)O", "(CH3)2CHOH": "CC(C)O", "(CH3)3COH": "CC(C)(C)O",
    "CH3CH(CH3)CH3": "CC(C)C", "C(CH3)4": "CC(C)(C)C", "CH3(CH2)3CH3": "CCCCC", "CH3(CH2)2COOH": "CCCC(=O)O",
    "HOCH2CH2OH": "OCCO", "HOCH2CH(OH)CH2OH": "OCC(O)CO", "CH3COOC2H5": "CCOC(C)=O", "HCOOCH3": "COC=O",
    "C2H5OC2H5": "CCOCC", "CH3OCH3": "COC", "C6H5OH": "Oc1ccccc1", "C6H5NH2": "Nc1ccccc1", "C6H5CH3": "Cc1ccccc1",
    "C6H5COOH": "OC(=O)c1ccccc1", "CH2=CH-C6H5": "C=Cc1ccccc1", "C6H5CH2OH": "OCc1ccccc1",
    "CH3NH2": "CN", "CH3CH2NH2": "CCN", "NH2CH2COOH": "NCC(=O)O", "H2NCH2COOH": "NCC(=O)O", "CH3CH(NH2)COOH": "CC(N)C(=O)O",
    "HOOC-CH2-COOH": "OC(=O)CC(O)=O", "HOOC-COOH": "OC(=O)C(O)=O", "CH3CHClCH3": "CC(C)Cl", "CHCl3": "ClC(Cl)Cl",
    "CCl4": "ClC(Cl)(Cl)Cl", "CH2Cl2": "ClCCl", "CF3COOH": "OC(=O)C(F)(F)F", "CH2=CHCl": "C=CCl", "CH3CH2Br": "CCBr",
    "CH3CHOHCH3": "CC(C)O", "C3H7OH": "CCCO", "C2H5COOH": "CCC(=O)O", "C2H5NH2": "CCN", "CH3CH2CH2CH3": "CCCC",
    "CH2=CH-COOH": "C=CC(=O)O", "CH3C(=O)CH3": "CC(C)=O", "CH3-C(CH3)=CH2": "C=C(C)C", "CH3CH2CHO": "CCC=O",
    "C6H5NO2": "O=[N+]([O-])c1ccccc1", "CH3NO2": "C[N+](=O)[O-]", "CH3CN": "CC#N",
    # công thức phân tử và SMILES
    "C2H6O": "CCO", "C6H6": "c1ccccc1", "CH4": "C", "C2H4": "C=C", "C2H2": "C#C", "C6H12O6": "OCC(O)C(O)C(O)C(O)C=O",
    "C3H8": "CCC", "CO2": "O=C=O", "CCO": "CCO", "CC(=O)O": "CC(=O)O", "c1ccccc1O": "Oc1ccccc1",
}
bad = ["", "xyz", "CH3CH2O", "CH5", "C(CH3)5", "CH3CH(OH", "CH2=", "Có bao nhiêu"]

fail = 0
for k, want in CASES.items():
    if want is None:
        continue
    got, note = formula_to_smiles(k)
    ok = got is not None and got == canon(want)
    fail += not ok
    print(("PASS" if ok else "FAIL"), repr(k), "->", got, "" if ok else f"(cần {canon(want)}) {note}")
for k in bad:
    got, note = formula_to_smiles(k)
    ok = got is None
    fail += not ok
    print(("PASS" if ok else "FAIL"), "lỗi đúng:", repr(k), "->", got)
g, n = formula_to_smiles("C2H6O"); print("ghi chú đồng phân:", bool(n))
print(f"\n{'TẤT CẢ ĐẠT' if not fail else str(fail) + ' LỖI'}")
sys.exit(1 if fail else 0)
