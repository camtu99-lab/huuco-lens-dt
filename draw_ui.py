"""Trang "Vẽ công thức": vẽ/gõ công thức hữu cơ, ghép thành dòng phương trình rồi xuất Word (.docx).

Cách dùng trong app.py:  draw_ui.page()
Trạng thái nằm trong st.session_state với tiền tố dw_.
"""
import os
import random
import re

import streamlit as st
import streamlit.components.v1 as components

import structdraw as sd
from i18n import tx


def _declare():
    d = os.path.join(os.path.dirname(os.path.abspath(__file__)), "draw_component")
    if not os.path.isfile(os.path.join(d, "index.html")):
        return None
    try:
        return components.declare_component("molsnap_draw", path=d)
    except Exception:
        return None


_CMP = _declare()


def _uid():
    return "%06x" % random.randrange(1 << 24)


def _S():
    ss = st.session_state
    ss.setdefault("dw_lines", [{"cap": "", "items": []}])
    ss.setdefault("dw_cur", 0)
    ss.setdefault("dw_seen", None)
    ss.setdefault("dw_edit", None)
    ss.setdefault("dw_load", None)
    ss.setdefault("dw_autoplus", True)
    return ss


def _cur():
    ss = _S()
    ss.dw_cur = min(max(0, ss.dw_cur), len(ss.dw_lines) - 1)
    return ss.dw_lines[ss.dw_cur]


def _add(item):
    """Thêm khối vào cuối dòng đang soạn; chất/chữ đứng sau chất/chữ thì tự chèn dấu + nếu bật."""
    ss, line = _S(), _cur()
    its = line["items"]
    item["id"] = _uid()
    if ss.dw_autoplus and its and its[-1]["k"] in ("mol", "txt") and item["k"] in ("mol", "txt"):
        its.append({"k": "plus", "id": _uid()})
    its.append(item)


def _move(items, i, d):
    j = i + d
    if 0 <= j < len(items):
        items[i], items[j] = items[j], items[i]


def _preview(mol):
    """Xem trước ngay dưới khung vẽ, bằng đúng bộ vẽ kiểu ChemDraw dùng cho hình trong bài."""
    ss = _S()
    if not mol:
        return
    try:
        m, _ = sd.mol_from_block(mol)
        if m is None:
            return
        cfg = {"bond_cm": ss.get("dw_bond", 0.8), "font_pt": ss.get("dw_fpt", 13), "bw": ss.get("dw_bw", True),
               "clean": ss.get("dw_clean", False), "condense": ss.get("dw_cond", 1)}
        im = sd.render_mol(m, cfg)
        st.caption("👁 " + tx("Xem trước (hình sẽ có trong bài)", "Preview (as it will appear in the document)"))
        st.image(sd.png_bytes(im), width=int(min(max(im.width * 0.3, 90), 520)))
    except Exception:
        pass


def _on_capture(res):
    """Nhận hình vừa vẽ từ trình vẽ: thay vào khối đang sửa hoặc thêm khối mới."""
    ss = _S()
    if not res or res.get("id") == ss.dw_seen:
        return
    if res.get("live"):                       # bản nháp khi đang vẽ: chỉ để xem trước
        _preview(res.get("mol"))
        return
    ss.dw_seen = res.get("id")
    mol = res.get("mol") or ""
    m, warn = sd.mol_from_block(mol)
    if m is None:
        st.error(tx("Không đọc được hình vẽ, hãy vẽ lại.", "Could not read the drawing, please draw it again."))
        return
    if warn:
        st.warning(warn)
    if ss.dw_edit:
        for ln in ss.dw_lines:
            for it in ln["items"]:
                if it["id"] == ss.dw_edit:
                    it["mol"] = mol
        ss.dw_edit = None
        ss.dw_load = None
    else:
        _add({"k": "mol", "mol": mol, "label": ""})


def _item_title(it):
    k = it["k"]
    if k == "mol":
        m, _ = sd.mol_from_block(it.get("mol"))
        return "🧪 " + tx("Chất vẽ", "Structure") + (f" ({it['label']})" if it.get("label") else "") + ("" if m is not None else " ⚠️")
    if k == "txt":
        return "🔤 " + tx("Chữ", "Text")
    if k == "plus":
        return "➕ " + tx("Dấu +", "Plus sign")
    return "➡️ " + tx("Mũi tên", "Arrow")


def _items_editor(line):
    items = line["items"]
    if not items:
        st.caption(tx("Dòng này chưa có gì. Hãy vẽ hoặc gõ chất ở trên rồi thêm vào dòng.", "This line is empty. Draw or type a structure above and add it."))
        return
    for i, it in enumerate(list(items)):
        k, key = it["k"], f"dw_{it['id']}"
        c = st.columns([6, 1, 1, 1, 1], vertical_alignment="center") if _has_va() else st.columns([6, 1, 1, 1, 1])
        with c[0]:
            if k == "txt":
                it["t"] = st.text_input(_item_title(it), it.get("t", ""), key=key + "t", help=tx("H2SO4 tự thành chỉ số dưới. Số mũ/điện tích dùng ^ (Fe^3+, t^o).", "H2SO4 gets subscripts automatically. Use ^ for superscripts (Fe^3+, t^o)."))
            elif k == "arrow":
                a1, a2, a3 = st.columns([1.1, 1.4, 1.4])
                it["kind"] = a1.selectbox(_item_title(it), ["→", "⇌", "↔"], index=["→", "⇌", "↔"].index(it.get("kind", "→")), key=key + "k")
                it["top"] = a2.text_input(tx("Điều kiện trên mũi tên", "Above arrow"), it.get("top", ""), key=key + "u", placeholder="Fe, t^o")
                it["bot"] = a3.text_input(tx("Dưới mũi tên", "Below arrow"), it.get("bot", ""), key=key + "d", placeholder="H2SO4 đặc")
            elif k == "mol":
                it["label"] = st.text_input(_item_title(it) + " · " + tx("tên ghi dưới hình (tùy chọn)", "caption under it (optional)"), it.get("label", ""), key=key + "l")
            else:
                st.markdown(f"**{_item_title(it)}**")
        n = 2
        if k == "mol":
            if c[1].button("✏️", key=key + "e", help=tx("Mở lại trong trình vẽ để sửa", "Edit in the drawing tool")):
                st.session_state.dw_edit = it["id"]
                st.session_state.dw_load = {"mol": it["mol"], "nonce": _uid()}
                st.rerun()
        if c[n].button("◀", key=key + "L", help=tx("Dời sang trái", "Move left"), disabled=i == 0):
            _move(items, i, -1)
            st.rerun()
        if c[n + 1].button("▶", key=key + "R", help=tx("Dời sang phải", "Move right"), disabled=i == len(items) - 1):
            _move(items, i, 1)
            st.rerun()
        if c[n + 2].button("✖", key=key + "x", help=tx("Xóa khối này", "Delete this block")):
            items.pop(i)
            st.rerun()


def _has_va():
    try:
        st.columns(1, vertical_alignment="center")
        return True
    except TypeError:
        return False


def _add_panel():
    ss = _S()
    t1, t2, t3 = st.tabs(["✏️ " + tx("Vẽ bằng trình vẽ", "Draw"), "⌨️ " + tx("Gõ công thức / chọn mẫu", "Type / templates"), "🔤 " + tx("Chữ, dấu +, mũi tên", "Text, +, arrow")])
    with t1:
        if _CMP is None:
            st.error(tx("Thiếu thư mục draw_component nên chưa dùng được trình vẽ. Hãy tải thư mục này lên cùng app.", "The draw_component folder is missing."))
        else:
            if ss.dw_edit:
                st.info(tx("Đang sửa một chất đã vẽ. Sửa xong bấm “Lấy hình vừa vẽ” để cập nhật vào dòng.", "Editing a structure. Press “Take drawing” when done."))
            res = _CMP(key="dw_cmp", default=None, load=ss.dw_load)
            _on_capture(res)
            if ss.dw_edit and st.button(tx("Hủy sửa", "Cancel editing"), key="dw_canceledit"):
                ss.dw_edit = None
                st.rerun()
    with t2:
        c1, c2 = st.columns([1.3, 1])
        txt = c1.text_input(tx("Gõ công thức hoặc SMILES", "Type a formula or SMILES"), key="dw_type", placeholder="C6H5CH3, CH3COOH, CH3-CH(OH)-CH3, Cc1ccccc1")
        tpl = c2.selectbox(tx("Hoặc chọn chất mẫu", "Or pick a template"), ["—"] + list(sd.TEMPLATES), key="dw_tpl")
        b1, b2, _ = st.columns([1, 1.4, 1.6])
        blk, note = None, ""
        if b1.button("➕ " + tx("Thêm vào dòng", "Add to line"), key="dw_addtype", type="primary"):
            if txt.strip():
                blk, note = sd.block_from_text(txt)
            elif tpl != "—":
                blk, note = sd.block_from_smiles(sd.TEMPLATES[tpl]), ""
            else:
                note = tx("Hãy gõ công thức hoặc chọn chất mẫu.", "Type a formula or choose a template.")
            if blk:
                _add({"k": "mol", "mol": blk, "label": ""})
                if note:
                    st.session_state["dw_note"] = note
                st.rerun()
            else:
                st.warning(note)
        if b2.button("✏️ " + tx("Mở trong trình vẽ để chỉnh", "Open in the drawing tool"), key="dw_opentype"):
            blk = sd.block_from_text(txt)[0] if txt.strip() else (sd.block_from_smiles(sd.TEMPLATES[tpl]) if tpl != "—" else None)
            if blk:
                ss.dw_load = {"mol": blk, "nonce": _uid()}
                st.info(tx("Đã nạp vào trình vẽ ở thẻ “Vẽ bằng trình vẽ”. Chỉnh xong bấm “Lấy hình vừa vẽ”.", "Loaded into the drawing tab; edit, then press “Take drawing”."))
            else:
                st.warning(tx("Chưa đọc được công thức.", "Could not read that formula."))
        # Xem nhanh + tải PNG ngay, không cần thêm vào dòng
        q_blk, q_note = None, ""
        if txt.strip():
            q_blk, q_note = sd.block_from_text(txt)
        elif tpl != "—":
            q_blk = sd.block_from_smiles(sd.TEMPLATES[tpl])
        if q_blk:
            try:
                q_cfg = {"bond_cm": ss.get("dw_bond", 0.8), "font_pt": ss.get("dw_fpt", 13), "bw": ss.get("dw_bw", True),
                         "clean": ss.get("dw_clean", False), "condense": ss.get("dw_cond", 1)}
                q_img = sd.compose_line([{"k": "mol", "mol": q_blk}], q_cfg)
                if q_img is not None:
                    st.image(q_img, width=int(min(max(q_img.width * 0.3, 90), 520)))
                    st.download_button("⬇️ " + tx("Tải ngay hình này (PNG)", "Download this image (PNG)"), sd.png_bytes(q_img),
                                       file_name="cong_thuc.png", mime="image/png", key="dw_quickpng")
            except Exception:
                pass
        elif txt.strip() and q_note:
            st.warning(q_note)
        st.caption(tx("Gõ công thức thu gọn (CH3COOH, C6H5OH) hoặc SMILES. Hình sẽ được máy tự vẽ; muốn bố trí khác, mở trong trình vẽ để kéo, sửa.",
                      "Type a condensed formula or SMILES; it is drawn automatically. Open it in the drawing tool to change the layout."))
    with t3:
        c1, c2 = st.columns([2, 1])
        t = c1.text_input(tx("Chữ (công thức vô cơ, chất không cần vẽ cấu tạo)", "Text (inorganic formula, reagent)"), key="dw_txt", placeholder="Br2, H2SO4 đặc, HBr, Fe^3+")
        c2.write("")
        if c2.button("➕ " + tx("Thêm chữ", "Add text"), key="dw_addtxt") and t.strip():
            _add({"k": "txt", "t": t.strip()})
            st.rerun()
        d1, d2, d3, d4 = st.columns([1, 1.2, 1.2, 1])
        kind = d1.selectbox(tx("Kiểu mũi tên", "Arrow"), ["→", "⇌", "↔"], key="dw_ak")
        top = d2.text_input(tx("Trên mũi tên", "Above"), key="dw_at", placeholder="Fe, t^o")
        bot = d3.text_input(tx("Dưới mũi tên", "Below"), key="dw_ab", placeholder="(1:1)")
        d4.write("")
        if d4.button("➡️ " + tx("Thêm mũi tên", "Add arrow"), key="dw_addarr"):
            _add({"k": "arrow", "kind": kind, "top": top.strip(), "bot": bot.strip()})
            st.rerun()
        if st.button("➕ " + tx("Thêm dấu +", "Add + sign"), key="dw_addplus"):
            _add({"k": "plus"})
            st.rerun()
        st.caption(tx("Mẹo: H2SO4 tự thành H₂SO₄. Số mũ, điện tích: Fe^3+, t^o. Điều kiện dài thì ngăn bằng dấu phẩy.",
                      "Tip: H2SO4 becomes H₂SO₄. Superscripts: Fe^3+, t^o."))


def _page_full():
    """Bản đầy đủ cũ (trình vẽ JSME, dòng phản ứng, xuất Word). Hiện không dùng."""
    ss = _S()
    st.markdown("##### " + tx("Bước 1. Soạn dòng công thức / phương trình", "Step 1. Build a formula / reaction line"))
    # chọn dòng đang soạn (nút bấm, không dùng ô chọn để trạng thái luôn khớp)
    n = len(ss.dw_lines)
    ss.dw_cur = min(max(0, ss.dw_cur), n - 1)
    for r in range(0, n, 6):
        cs = st.columns(6)
        for j, i in enumerate(range(r, min(n, r + 6))):
            lab = tx(f"Dòng {i + 1}", f"Line {i + 1}") + (" ✓" if ss.dw_lines[i]["items"] else "")
            if cs[j].button(lab, key=f"dw_pick{i}", type="primary" if i == ss.dw_cur else "secondary", use_container_width=True):
                ss.dw_cur = i
                st.rerun()
    top = st.columns([1.2, 1.2, 2])
    if top[0].button("➕ " + tx("Dòng mới", "New line"), key="dw_newline"):
        ss.dw_lines.append({"cap": "", "items": []})
        ss.dw_cur = len(ss.dw_lines) - 1
        st.rerun()
    if top[1].button("🗑 " + tx("Xóa dòng này", "Delete this line"), key="dw_delline"):
        ss.dw_lines.pop(ss.dw_cur)
        if not ss.dw_lines:
            ss.dw_lines = [{"cap": "", "items": []}]
        ss.dw_cur = 0
        st.rerun()
    ss.dw_autoplus = top[2].checkbox(tx("Tự chèn dấu + giữa các chất", "Auto-insert “+” between substances"), value=ss.dw_autoplus, key="dw_ap")
    line = _cur()
    line["cap"] = st.text_input(tx("Chữ viết phía trên hình (tùy chọn), ví dụ: Câu 1. Viết phương trình phản ứng của toluen với Br2", "Text above the drawing (optional)"), line.get("cap", ""), key=f"dw_cap{ss.dw_cur}")
    if ss.dw_edit:
        st.info("✏️ " + tx("Chất bạn vừa chọn sửa đã được nạp vào thẻ “Vẽ bằng trình vẽ” ngay bên dưới. Mở thẻ đó, chỉnh xong bấm “Lấy hình vừa vẽ”.",
                          "The structure was loaded into the “Draw” tab below. Open it, edit, then press “Take drawing”."))
    _add_panel()
    note = ss.pop("dw_note", None)
    if note:
        st.info(note)
    st.markdown("**" + tx("Các khối trong dòng", "Blocks in this line") + "**")
    _items_editor(line)

    st.markdown("---")
    st.markdown("##### " + tx("Bước 2. Xem trước và chỉnh cỡ", "Step 2. Preview and size"))
    s1, s2, s3 = st.columns(3)
    bond = s1.slider(tx("Độ dài liên kết (cm)", "Bond length (cm)"), 0.4, 1.4, float(st.session_state.get("dw_bond", 0.8)), 0.05, key="dw_bond")
    fpt = s2.slider(tx("Cỡ chữ (pt)", "Font size (pt)"), 9, 18, int(st.session_state.get("dw_fpt", 13)), 1, key="dw_fpt")
    bw = s3.checkbox(tx("Đen trắng (khi in)", "Black & white (print)"), value=True, key="dw_bw")
    clean = s3.checkbox(tx("Tự căn chỉnh lại hình vẽ", "Auto-tidy drawings"), value=False, key="dw_clean", help=tx("Máy tự sắp lại vị trí nguyên tử cho đều. Tắt để giữ đúng như bạn vẽ.", "Re-lays out atoms; off keeps your drawing as is."))
    opts = [tx("Vẽ đủ (C(=O)O…)", "Full atoms"), tx("Gộp nhóm NO2 (kiểu ChemDraw)", "Condense NO2 (ChemDraw style)"), tx("Gộp NO2, COOH, CHO, SO3H…", "Condense NO2, COOH, CHO, SO3H…")]
    cond = s2.selectbox(tx("Nhóm chức", "Functional groups"), range(3), index=1, format_func=lambda i: opts[i], key="dw_cond")
    cfg = {"bond_cm": bond, "font_pt": fpt, "bw": bw, "clean": clean, "condense": cond}
    shown = 0
    for i, ln in enumerate(ss.dw_lines):
        img = sd.compose_line(ln["items"], cfg)
        if img is None:
            continue
        shown += 1
        if ln.get("cap"):
            st.caption(f"{i + 1}. {ln['cap']}")
        st.image(img, width=min(img.width // 2, 1000))
        st.download_button("⬇️ " + tx(f"Tải ảnh dòng {i + 1} (PNG)", f"Download line {i + 1} (PNG)"), sd.png_bytes(img), file_name=f"cong_thuc_{i + 1}.png", mime="image/png", key=f"dw_png{i}")
    if not shown:
        st.info(tx("Chưa có hình nào để xem. Hãy thêm chất ở Bước 1.", "Nothing to preview yet. Add a structure in step 1."))

    st.markdown("---")
    st.markdown("##### " + tx("Bước 3. Xuất ra Word", "Step 3. Export to Word"))
    e1, e2 = st.columns([2, 1])
    title = e1.text_input(tx("Tiêu đề tài liệu (tùy chọn)", "Document title (optional)"), key="dw_title")
    align = e2.radio(tx("Căn hình", "Alignment"), ["center", "left"], format_func=lambda v: tx("Giữa", "Centre") if v == "center" else tx("Trái", "Left"), horizontal=True, key="dw_align")
    if shown:
        blocks = [{"cap": ln.get("cap", ""), "items": ln["items"], "align": align} for ln in ss.dw_lines]
        try:
            data, warns = sd.build_docx(title, blocks, cfg)
            for w in warns:
                st.warning(w)
            st.download_button("📄 " + tx("Tải file Word (.docx)", "Download Word file (.docx)"), data, file_name="cong_thuc_hoa_huu_co.docx",
                               mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document", key="dw_docx", type="primary")
            st.caption(tx("Hình được chèn độ phân giải 300 dpi, đúng cỡ đã chọn, nằm trong file Word; chữ ghi chú dùng chỉ số dưới/trên thật của Word. Trong Word có thể kéo góc hình để đổi cỡ.",
                          "Images are 300 dpi at the chosen size; captions use real Word sub/superscripts. You can resize the pictures in Word."))
        except Exception as e:
            st.error(tx(f"Chưa tạo được file Word: {type(e).__name__}: {e}", f"Could not build the Word file: {type(e).__name__}: {e}"))
    else:
        st.button("📄 " + tx("Tải file Word (.docx)", "Download Word file (.docx)"), disabled=True, key="dw_docx_off")


def page():
    """Vẽ công thức: gõ công thức hoặc chọn chất mẫu -> hiện hình kiểu ChemDraw -> tải PNG."""
    st.caption(tx("Gõ công thức thu gọn (CH3COOH, C6H5NO2, CH3-NH-C2H5) hoặc SMILES, hoặc chọn chất mẫu. Hình hiện ngay bên dưới để tải về.",
                  "Type a condensed formula or SMILES, or pick a template. The image appears below, ready to download."))
    c1, c2 = st.columns([1.3, 1])
    txt = c1.text_input(tx("Gõ công thức hoặc SMILES", "Type a formula or SMILES"), key="dw_type", placeholder="C6H5CH3, CH3COOH, CH3-C#CH, CH2=CH2")
    tpl = c2.selectbox(tx("Hoặc chọn chất mẫu", "Or pick a template"), ["—"] + list(sd.TEMPLATES), key="dw_tpl")

    def _ins(ch):
        st.session_state["dw_type"] = (st.session_state.get("dw_type") or "") + ch

    bc = st.columns([1, 1, 1, 1, 4])
    for col, ch, name in ((bc[0], "-", "nối đơn"), (bc[1], "=", "nối đôi"), (bc[2], "≡", "nối ba"), (bc[3], "()", "ngoặc")):
        col.button(ch, key=f"dw_ins{ch}", on_click=_ins, args=(ch,), help=tx("Chèn " + name, "Insert"), use_container_width=True)
    bc[4].caption(tx("Không có phím ≡ trên bàn phím: bấm nút ≡ ở bên, hoặc gõ phím # (ví dụ CH#CH, CH3-C#CH). Nối đôi gõ dấu =.",
                     "No ≡ key? Press the ≡ button or type # (e.g. CH#CH). Type = for a double bond."))
    s1, s2, s3 = st.columns(3)
    bond = s1.slider(tx("Độ dài liên kết (cm)", "Bond length (cm)"), 0.4, 1.4, 0.8, 0.05, key="dw_bond")
    fpt = s2.slider(tx("Cỡ chữ (pt)", "Font size (pt)"), 9, 18, 13, 1, key="dw_fpt")
    opts = [tx("Vẽ đủ (C(=O)O…)", "Full atoms"), tx("Gộp nhóm NO2 (kiểu ChemDraw)", "Condense NO2 (ChemDraw style)"), tx("Gộp NO2, COOH, CHO, SO3H…", "Condense NO2, COOH, CHO, SO3H…")]
    cond = s3.selectbox(tx("Nhóm chức", "Functional groups"), range(3), index=1, format_func=lambda i: opts[i], key="dw_cond")
    cfg = {"bond_cm": bond, "font_pt": fpt, "bw": True, "clean": False, "condense": cond}
    blk, note = None, ""
    if txt.strip():
        blk, note = sd.block_from_text(txt)
    elif tpl != "—":
        blk = sd.block_from_smiles(sd.TEMPLATES[tpl])
    else:
        st.info(tx("Hãy gõ công thức hoặc chọn chất mẫu.", "Type a formula or choose a template."))
        return
    if not blk:
        st.warning(note or tx("Chưa đọc được công thức này.", "Could not read that formula."))
        return
    img = sd.compose_line([{"k": "mol", "mol": blk}], cfg)
    if img is None:
        st.warning(tx("Chưa vẽ được hình này.", "Could not draw this."))
        return
    if note:
        st.info(note)
    st.image(img, width=int(min(max(img.width * 0.3, 90), 700)))
    st.download_button("⬇️ " + tx("Tải hình (PNG)", "Download image (PNG)"), sd.png_bytes(img), file_name="cong_thuc.png", mime="image/png", key="dw_quickpng", type="primary")
