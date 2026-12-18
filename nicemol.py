import io
from PIL import Image
from rdkit import Chem
from rdkit.Chem import rdDepictor
from rdkit.Chem.Draw import rdMolDraw2D

def nice_mol_image(mol, size=(560, 420), dark=False):
    """Vẽ cấu trúc rõ nét: tọa độ CoordGen (vòng đều, không chồng nét), nét dày, nhãn to, vòng thơm chuẩn."""
    m = Chem.Mol(mol)
    Chem.Kekulize(m, clearAromaticFlags=False) if False else None
    rdDepictor.SetPreferCoordGen(True)
    rdDepictor.Compute2DCoords(m)
    rdMolDraw2D.PrepareMolForDrawing(m)
    d = rdMolDraw2D.MolDraw2DCairo(size[0], size[1])
    o = d.drawOptions()
    o.bondLineWidth = 3
    o.minFontSize = 22
    o.padding = 0.12
    o.multipleBondOffset = 0.14
    o.addStereoAnnotation = False
    if dark:
        rdMolDraw2D.SetDarkMode(d)
    else:
        o.setBackgroundColour((1, 1, 1, 1))
    d.DrawMolecule(m)
    d.FinishDrawing()
    return Image.open(io.BytesIO(d.GetDrawingText())).convert("RGB")

if __name__ == "__main__":
    mol = Chem.MolFromSmiles("CN1CCCC1c1cccnc1")
    nice_mol_image(mol).save("/mnt/user-data/outputs/nicotine_structure.png")
