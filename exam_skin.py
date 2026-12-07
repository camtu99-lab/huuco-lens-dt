"""Giao diện làm bài kiểm tra kiểu ứng dụng (theo hình mẫu): thanh tiêu đề xanh có "Câu x / N" và thanh tiến độ,
thẻ câu hỏi bo tròn, nút Đúng / Sai dạng viên thuốc, thanh dưới có Quay lại · Nộp bài · Câu tiếp theo.

Chỉ đổi cách hiển thị: khóa ô nhập, chấm điểm và nộp bài vẫn do app.py / classroom.py xử lý như cũ.
Mô-đun này không import streamlit nên kiểm thử được riêng.
"""
import json

CAP_SVG = ('<svg viewBox="0 0 64 48" width="46" height="36" aria-hidden="true"><path d="M32 4 2 18l30 14 30-14z" fill="#fff"/>'
           '<path d="M14 26v10c0 5 8 9 18 9s18-4 18-9V26L32 36z" fill="#fff" opacity=".92"/>'
           '<path d="M58 20v16" stroke="#fff" stroke-width="3" stroke-linecap="round"/><circle cx="58" cy="39" r="3" fill="#fff"/></svg>')
GEAR_SVG = ('<svg viewBox="0 0 24 24" width="34" height="34" aria-hidden="true"><path fill="#fff" d="M19.4 13a7.7 7.7 0 0 0 0-2l2.1-1.6a.5.5 0 0 0 .1-.6l-2-3.5a.5.5 0 0 0-.6-.2l-2.5 1a7.4 7.4 0 0 0-1.7-1l-.4-2.6a.5.5 0 0 0-.5-.4h-4a.5.5 0 0 0-.5.4l-.4 2.6a7.4 7.4 0 0 0-1.7 1l-2.5-1a.5.5 0 0 0-.6.2l-2 3.5a.5.5 0 0 0 .1.6L4.6 11a7.7 7.7 0 0 0 0 2l-2.1 1.6a.5.5 0 0 0-.1.6l2 3.5c.1.2.4.3.6.2l2.5-1c.5.4 1.1.7 1.7 1l.4 2.6c0 .2.3.4.5.4h4c.3 0 .5-.2.5-.4l.4-2.6c.6-.3 1.2-.6 1.7-1l2.5 1c.2.1.5 0 .6-.2l2-3.5a.5.5 0 0 0-.1-.6zM12 15.5A3.5 3.5 0 1 1 12 8.5a3.5 3.5 0 0 1 0 7z"/></svg>')

SKIN_CSS = """<style>
/* ===== Giao diện làm bài kiểu ứng dụng ===== */
[class*="st-key-qskin_"]{background:linear-gradient(180deg,#e4efff 0%,#f3f8ff 40%,#e6f0ff 100%);border-radius:28px;padding:0 0 120px 0;overflow:visible}
[class*="st-key-qskin_"] div[data-testid="stForm"]{border:0;padding:16px 12px 0 12px;background:transparent}
.qs-head{background:linear-gradient(180deg,#0a49ad 0%,#1767dc 100%);border-radius:28px 28px 34px 34px;padding:16px 20px 16px 20px;box-shadow:0 8px 20px rgba(10,73,173,.30);font-family:system-ui,-apple-system,'Segoe UI',Roboto,sans-serif}
.qs-top{display:flex;align-items:center;gap:12px}
.qs-cap{display:flex}.qs-title{flex:1;min-width:0;color:#fff;font-weight:800;font-size:1.6rem;line-height:1.1}
.qs-count{border:2px solid rgba(255,255,255,.4);background:rgba(255,255,255,.10);color:#fff;border-radius:999px;padding:6px 20px;font-weight:700;font-size:1.2rem;white-space:nowrap}
.qs-count b{color:#ffd426;font-weight:800}
.qs-gear{display:none;cursor:pointer;background:none;border:0;padding:0;line-height:0}.qs-gear.on{display:flex}
.qs-prog{height:16px;background:rgba(255,255,255,.88);border-radius:999px;margin-top:14px;overflow:hidden}
.qs-prog i{display:block;height:100%;width:0;background:linear-gradient(90deg,#14b83f,#3fe36e);border-radius:999px;transition:width .35s ease}
/* thẻ câu hỏi */
[class*="st-key-qc_"]{background:#fff;border:1.5px solid #d4e5fb;border-radius:24px;padding:16px 18px 18px 18px;box-shadow:0 3px 12px rgba(25,95,190,.10);scroll-margin-top:13rem}
.qpill{display:inline-block;background:#0f4fc2;color:#fff;font:800 1.15rem system-ui,-apple-system,'Segoe UI',sans-serif;padding:6px 20px;border-radius:999px;margin:0 12px 6px 0;vertical-align:top}
.qtxt{font-family:'Times New Roman',Cambria,Georgia,serif;font-size:1.3rem;line-height:1.45;color:#0c2340}
.qsubbar{background:#dfeafb;border-radius:18px;padding:12px 18px;margin:2px 0 12px 0;font-family:'Times New Roman',Cambria,Georgia,serif;font-size:1.28rem;line-height:1.45;color:#0c2340}
.qsubbar b{font-family:system-ui,sans-serif}
[class*="st-key-qskin_"] div[data-testid="stElementContainer"]:has([role="radiogroup"]),[class*="st-key-qskin_"] div[data-testid="stRadio"],[class*="st-key-qskin_"] div[role="radiogroup"]{width:100%!important}
/* Đúng / Sai và A-D: nút viên thuốc (Streamlit mới: label[data-testid=stRadioOption]; bản cũ: div[role=radiogroup]>label) */
[class*="st-key-qskin_"] div[role="radiogroup"]{display:grid!important;grid-template-columns:1fr 1fr;gap:14px;width:100%}
[class*="st-key-qskin_"] div[role="radiogroup"]:has(>*:nth-child(4)){grid-template-columns:repeat(4,1fr);gap:10px}
[class*="st-key-qskin_qz_"] div[role="radiogroup"],[class*="st-key-qskin_qz_"] div[role="radiogroup"]:has(>*:nth-child(4)){grid-template-columns:1fr!important;gap:10px}
[class*="st-key-qskin_qz_"] label[data-testid="stRadioOption"]>div,[class*="st-key-qskin_qz_"] div[role="radiogroup"]>label[data-baseweb="radio"]{justify-content:flex-start}
[class*="st-key-qskin_qz_"] label[data-testid="stRadioOption"] p{font-size:1.15rem;font-weight:700;text-align:left}
[class*="st-key-qskin_"] div[role="radiogroup"]>div{width:100%;min-width:0;margin:0}
[class*="st-key-qskin_"] div[role="radiogroup"] label{width:100%;box-sizing:border-box}
[class*="st-key-qskin_"] label[data-testid="stRadioOption"],[class*="st-key-qskin_"] div[role="radiogroup"]>label[data-baseweb="radio"]{margin:0!important;min-height:60px;padding:10px 16px!important;border:2px solid #86b8f1;background:#f2f8ff;border-radius:20px;justify-content:center;align-items:center;cursor:pointer;transition:background .15s,border-color .15s;width:auto}
[class*="st-key-qskin_"] label[data-testid="stRadioOption"]>div{display:flex;align-items:center;justify-content:center;gap:12px;width:100%}
[class*="st-key-qskin_"] label[data-testid="stRadioOption"]>div>div:first-child{width:28px;height:28px;min-width:28px;border-radius:50%;border:3px solid #1b63d6;background:#fff;display:flex;align-items:center;justify-content:center;box-sizing:border-box}
[class*="st-key-qskin_"] label[data-testid="stRadioOption"]>div>div:first-child>div{background-color:transparent}
[class*="st-key-qskin_"] label[data-testid="stRadioOption"]:has(input:checked)>div>div:first-child>div{background-color:#1b63d6!important;width:12px;height:12px;border-radius:50%}
[class*="st-key-qskin_"] div[role="radiogroup"]>label[data-baseweb="radio"]>div:first-child{border-color:#1b63d6!important;background:#fff!important}
[class*="st-key-qskin_"] label[data-testid="stRadioOption"] p,[class*="st-key-qskin_"] div[role="radiogroup"]>label[data-baseweb="radio"] p{font-family:system-ui,-apple-system,'Segoe UI',sans-serif;font-weight:800;font-size:1.35rem;color:#0b2a63;margin:0}
[class*="st-key-qskin_"] label[data-testid="stRadioOption"]:has(input:checked),[class*="st-key-qskin_"] div[role="radiogroup"]>label[data-baseweb="radio"]:has(input:checked){background:#d7e8ff;border-color:#1b63d6;box-shadow:inset 0 0 0 2px #1b63d6}
[class*="st-key-qskin_"] div[data-testid="stTextInput"] input,[class*="st-key-qskin_"] div[data-testid="stTextArea"] textarea{border-radius:16px;border:2px solid #86b8f1;background:#f2f8ff;font-size:1.15rem;font-weight:600}
/* đề (khi đề Word được ghép vào phiếu) */
.exam{font-family:'Times New Roman',Cambria,Georgia,serif;background:#fff!important;color:#0c2340!important;border:1.5px solid #d4e5fb!important;border-left:1.5px solid #d4e5fb!important;border-radius:24px;padding:12px 20px!important;margin:2px 0;box-shadow:0 3px 12px rgba(25,95,190,.08)}
.exam,.exam p,.exam div,.exam span,.exam li,.exam td,.exam th,.exam b,.exam strong,.exam em,.exam i,.exam u,.exam sub,.exam sup,.exam h1,.exam h2,.exam h3{color:#0c2340!important;-webkit-text-fill-color:#0c2340!important}
.exam,.exam p,.exam div,.exam td,.exam th{font-size:1.28rem!important;line-height:1.5!important}
.exam td,.exam th{border:1px solid #9db8d8!important}
.exam .qpill,.exam .qpill *{color:#fff!important;-webkit-text-fill-color:#fff!important}
.exam .qpill{font-size:1.1rem!important}
.exam.qsub{background:#dfeafb!important;border-color:#dfeafb!important;border-radius:18px;box-shadow:none}
.exam.qsec{background:transparent!important;border:0!important;box-shadow:none;padding:6px 0!important}
.exam.qsec .sec{color:#0a49ad!important;-webkit-text-fill-color:#0a49ad!important}
.exam img{background:#fff}
/* thanh dưới: Quay lại · Nộp bài · Câu tiếp theo */
#qs-bar{position:fixed;left:var(--qs-l,0px);right:0;bottom:0;z-index:1000;display:flex;justify-content:space-between;align-items:center;gap:8px;padding:12px 14px calc(12px + env(safe-area-inset-bottom,0px)) 14px;background:linear-gradient(180deg,rgba(240,246,255,0),#f0f6ff 38%);pointer-events:none}
#qs-bar button{pointer-events:auto;cursor:pointer;width:min(190px,31vw);height:56px;border-radius:999px;border:2px solid #8fbdf0;background:#fff;color:#0d3a8c;font:800 1.1rem system-ui,-apple-system,'Segoe UI',sans-serif;box-shadow:0 3px 10px rgba(25,95,190,.15);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;padding:0 10px}
#qs-bar button:disabled{opacity:.45;cursor:default}
.qs-submit{position:fixed!important;bottom:calc(12px + env(safe-area-inset-bottom,0px));left:calc(var(--qs-l,0px) + (100vw - var(--qs-l,0px)) / 2);transform:translateX(-50%);z-index:1001;width:min(250px,34vw)}
.qs-submit button{width:100%;height:60px;border-radius:999px!important;border:0!important;background:linear-gradient(180deg,#1b6fe6,#0b4fc4)!important;color:#fff!important;box-shadow:0 6px 16px rgba(11,79,196,.40)!important}
.qs-submit button p{color:#fff!important;font:800 1.3rem system-ui,-apple-system,'Segoe UI',sans-serif!important;display:flex;align-items:center;justify-content:center;gap:10px;margin:0}
.qs-submit button p::before{content:"\\2713";display:inline-grid;place-items:center;width:34px;height:34px;border-radius:50%;background:#fff;color:#0b4fc4;font-size:1.25rem;font-weight:900;flex:none}
@media(max-width:560px){.qs-title{font-size:1.2rem}.qs-count{padding:5px 12px;font-size:1rem}.qs-cap svg{width:36px;height:28px}.qs-gear svg{width:28px;height:28px}
 #qs-bar button{font-size:.82rem;height:50px;padding:0 6px}.qs-submit button p{font-size:1rem!important;gap:6px}.qs-submit button p::before{width:24px;height:24px;font-size:1rem}
 .qpill{font-size:1rem}.qtxt,.exam,.exam p,.exam div{font-size:1.12rem!important}}
</style>"""


def head_html(title, total):
    """Thanh tiêu đề: mũ cử nhân, tên bài, 'Câu x / N', bánh răng và thanh tiến độ. JS cập nhật số câu hiện tại và tiến độ."""
    return ('<div class="qs-head"><div class="qs-top">'
            f'<span class="qs-cap">{CAP_SVG}</span><span class="qs-title">{title}</span>'
            f'<span class="qs-count"><span id="qs-w">Câu</span> <b id="qs-cur">1</b> / {int(total)}</span>'
            f'<button type="button" class="qs-gear" id="qs-gear" title="⚙">{GEAR_SVG}</button></div>'
            '<div class="qs-prog"><i id="qs-fill"></i></div></div>')


def sticky_css(aid, top):
    """Cho thanh tiêu đề dính ở đầu trang (hoặc đầu khung cuộn khi chia đôi màn hình)."""
    return (f'<style>.st-key-qskin_{aid}>div:has(.qs-head),.st-key-qskin_{aid}>div>div:has(.qs-head){{position:sticky;top:{top};z-index:100}}</style>')


def pillify(h):
    """Biến '<strong>Câu 3.</strong>' đầu khối đề thành nhãn xanh; trả về (html, lớp CSS thêm cho khối)."""
    import re
    cls = ""
    plain = re.sub(r"<[^>]+>", "", h).strip()
    if re.match(r"^[a-hA-H]\s*[\).]", plain):
        cls = " qsub"
    elif 'class="sec"' in h:
        cls = " qsec"
    h = re.sub(r"<strong>(Câu\s+\d+\s*[.:]?)</strong>", r'<span class="qpill">\1</span>', h, count=1)
    return h, cls


def js(aid, counts, labels, submit_words=("Nộp bài", "Submit")):
    """Thanh dưới + cập nhật 'Câu x / N', tiến độ theo ô đã chọn, nút Quay lại / Câu tiếp theo cuộn tới câu kề bên.
    counts = [số câu phần I, II, III, IV]; labels = (Quay lại, Câu tiếp theo, Câu)."""
    return f"""<script>
(function(){{
 const P=window.parent,D=P.document,AID={json.dumps(str(aid))},C={json.dumps(list(counts))},LB={json.dumps(list(labels))},SW={json.dumps(list(submit_words))};
 const OFF={{mc:0,tf:C[0],sa:C[0]+C[1],tl:C[0]+C[1]+C[2]}};
 if(P.__qs){{clearInterval(P.__qs.iv);P.__qs.off&&P.__qs.off();}}
 const old=D.getElementById('qs-bar');if(old)old.remove();
 const bar=D.createElement('div');bar.id='qs-bar';
 bar.innerHTML='<button type="button" id="qs-prev">\\u2190 '+LB[0]+'</button><button type="button" id="qs-next">'+LB[1]+' \\u2192</button>';
 D.body.appendChild(bar);
 const root=()=>D.querySelector('.st-key-qskin_'+AID);
 function cards(){{const r=root();if(!r)return[];const out=[];
  r.querySelectorAll('[class*="st-key-qc_"]').forEach(el=>{{const k=[...el.classList].find(c=>c.indexOf('st-key-qc_')===0)||'';
   const m=k.match(/_(mc|tf|sa|tl)_(\\d+)_(\\d+)$/);if(m)out.push({{el,q:OFF[m[1]]+parseInt(m[2])+1}});}});return out;}}
 function done(el){{const rd=el.querySelectorAll('input[type=radio]');if(rd.length)return[...rd].some(x=>x.checked);
  const t=el.querySelector('input[type=text],textarea');return !!(t&&t.value&&t.value.trim());}}
 function headBottom(){{const h=D.querySelector('.st-key-qskin_'+AID+' .qs-head');return h?h.getBoundingClientRect().bottom:120;}}
 function curQ(cs){{const hb=headBottom()+40;for(const c of cs){{if(c.el.getBoundingClientRect().bottom>hb)return c.q;}}return cs.length?cs[cs.length-1].q:1;}}
 function layout(){{const sb=D.querySelector('section[data-testid="stSidebar"]');let w=0;
  if(sb){{const r=sb.getBoundingClientRect();w=r.width>0&&r.left<=0?r.right:0;}}
  D.documentElement.style.setProperty('--qs-l',Math.max(0,w)+'px');
  const sbtn=[...(root()||D).querySelectorAll('button')].find(b=>SW.some(s=>b.innerText.includes(s)));
  if(sbtn){{const wr=sbtn.closest('[data-testid="stFormSubmitButton"]')||sbtn.parentElement;if(wr&&!wr.classList.contains('qs-submit'))wr.classList.add('qs-submit');}}}}
 function go(dir){{const cs=cards();if(!cs.length)return;const cur=curQ(cs);const qs=[...new Set(cs.map(c=>c.q))].sort((a,b)=>a-b);
  const i=qs.indexOf(cur);const t=qs[Math.min(qs.length-1,Math.max(0,i+dir))];const c=cs.find(x=>x.q===t);
  if(c)c.el.scrollIntoView({{behavior:'smooth',block:'start'}});}}
 bar.querySelector('#qs-prev').onclick=()=>go(-1);bar.querySelector('#qs-next').onclick=()=>go(1);
 function tick(){{const r=root();
  if(!r){{bar.remove();document.getElementById&&0;clearInterval(P.__qs.iv);D.documentElement.style.removeProperty('--qs-l');return;}}
  layout();const cs=cards();const fill=D.getElementById('qs-fill'),cur=D.getElementById('qs-cur'),g=D.getElementById('qs-gear');
  if(cs.length){{const n=cs.filter(c=>done(c.el)).length;if(fill)fill.style.width=Math.round(100*n/cs.length)+'%';
   const q=curQ(cs);if(cur)cur.textContent=q;const qs=[...new Set(cs.map(c=>c.q))].sort((a,b)=>a-b);
   bar.querySelector('#qs-prev').disabled=q<=qs[0];bar.querySelector('#qs-next').disabled=q>=qs[qs.length-1];}}
  if(g&&!g.__b){{const ex=[...D.querySelectorAll('[data-testid="stExpander"] summary')].find(s=>/Điều chỉnh giao diện|Adjust the layout/.test(s.innerText));
   if(ex){{g.classList.add('on');g.__b=1;g.onclick=()=>{{ex.click();ex.scrollIntoView({{behavior:'smooth',block:'center'}});}};}}}}}}
 P.__qs={{iv:setInterval(tick,350)}};tick();
}})();
</script>"""
