import io
import numpy as np
from PIL import Image, ImageOps


def _ink_box(img):
    from scipy import ndimage as ndi
    a = np.asarray(img).astype(np.float32)
    gray = a.mean(axis=2); sat = a.max(axis=2) - a.min(axis=2)
    sat_l = ndi.uniform_filter(sat, 61)          # bìa nhiều màu -> độ bão hòa cục bộ cao
    paper = sat_l < 40
    bg = ndi.uniform_filter(gray, 61)
    ink = (gray < bg - 25) & paper
    ink = ndi.binary_opening(ink, iterations=1)
    lab, n = ndi.label(ndi.binary_dilation(ink, iterations=25))   # nối các nét thành cụm
    if n == 0:
        return None
    sizes = ndi.sum(ink, lab, range(1, n + 1))
    k = int(np.argmax(sizes)) + 1
    ys, xs = np.where((lab == k) & ink)
    if len(xs) < 150:
        return None
    return xs.min(), ys.min(), xs.max(), ys.max()

def prep_drawing(file_bytes: bytes, max_side: int = 1400) -> bytes:
    """Xoay đúng EXIF, cắt quanh nét vẽ (bỏ nền/bìa sặc sỡ), tăng tương phản, trả JPEG."""
    img = ImageOps.exif_transpose(Image.open(io.BytesIO(file_bytes))).convert("RGB")
    box = _ink_box(img)
    if box:
        x0, y0, x1, y1 = box
        pad = int(0.12 * max(x1 - x0, y1 - y0))
        img = img.crop((max(0, x0 - pad), max(0, y0 - pad), min(img.width, x1 + pad), min(img.height, y1 + pad)))
    img = ImageOps.autocontrast(img, cutoff=1)
    img.thumbnail((max_side, max_side))
    buf = io.BytesIO(); img.save(buf, "JPEG", quality=90)
    return buf.getvalue()

if __name__ == "__main__":
    b = prep_drawing(open('/mnt/user-data/uploads/1797605940058_image.png','rb').read())
    open('/home/claude/prep_out.jpg','wb').write(b)
    print(Image.open(io.BytesIO(b)).size)
