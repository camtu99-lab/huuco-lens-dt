import json
import re
from pathlib import Path
import streamlit as st
from i18n import tx, lang
import streamlit.components.v1 as components
import mammoth
import numpy as np
from pypdf import PdfReader
from rdkit import Chem
from rdkit.Chem import AllChem

_CSS = "<style>body{font:15px sans-serif;margin:0;color:#163240}button,select,input{font:inherit;padding:6px 10px;margin:3px;border:1px solid #9cc;border-radius:6px;background:#fff}button.on{background:#00a7b5;color:#fff}canvas{display:block;width:100%;background:#061f2b;border-radius:10px;touch-action:none}</style>"

_3D = _CSS + """<div id=b></div><label><input type=checkbox id=au checked> Tự xoay</label> <label>Tốc độ <input type=range id=sp min=2 max=30 value=8></label><p id=n></p><canvas id=c></canvas>
<script src="https://cdnjs.cloudflare.com/ajax/libs/three.js/r128/three.min.js"></script>
<script>
const R=new THREE.WebGLRenderer({canvas:c,antialias:true,alpha:true}),S=new THREE.Scene(),C=new THREE.PerspectiveCamera(40,2,.1,100),G=new THREE.Group();
S.add(G,new THREE.AmbientLight(0xffffff,.6));const L=new THREE.DirectionalLight(0xffffff,.7);L.position.set(3,5,6);S.add(L);C.position.z=13;
const V=a=>new THREE.Vector3(...a),M=(col,o=1)=>new THREE.MeshPhongMaterial({color:col,transparent:o<1,opacity:o,depthWrite:o==1});
const add=(g,m,p)=>{const x=new THREE.Mesh(g,m);if(p)x.position.copy(V(p));G.add(x);return x};
const ball=(p,r,col,o)=>add(new THREE.SphereGeometry(r,32,24),M(col,o),p);
const EL={H:[.35,0xeeeeee],O:[.6,0xe8413c],N:[.6,0x3b82f6],C:[.62,0x56657a],F:[.55,0x9bd53a]};
function stick(a,b){const d=V(b).sub(V(a)),x=add(new THREE.CylinderGeometry(.1,.1,d.length(),12),M(0xaabbcc));x.position.copy(V(a).add(V(b)).multiplyScalar(.5));x.quaternion.setFromUnitVectors(V([0,1,0]),d.normalize())}
function bond(at,bs,i,j,k){const a=V(at[i].slice(1)),b=V(at[j].slice(1));if(!(k>1))return stick(a.toArray(),b.toArray());
 const d=b.clone().sub(a).normalize();let u=null;
 for(const [p,q] of bs){for(const [x,y] of [[p,q],[q,p]]){if((x==i&&y!=j)||(x==j&&y!=i)){const v=V(at[y].slice(1)).sub(V(at[x].slice(1)));v.addScaledVector(d,-v.dot(d));if(v.length()>.3){u=v.normalize();break}}}if(u)break}
 if(!u)u=V(Math.abs(d.z)<.9?[0,0,1]:[0,1,0]).cross(d).normalize();
 (k==2?[u.clone().multiplyScalar(.18),u.clone().multiplyScalar(-.18)]:[0,1,2].map(t=>u.clone().applyAxisAngle(d,t*2*Math.PI/3).multiplyScalar(.27))).forEach(o=>stick(a.clone().add(o).toArray(),b.clone().add(o).toArray()))}
function mol(atoms,bonds,hb){atoms.forEach(a=>ball(a.slice(1),...EL[a[0]]));bonds.forEach(([i,j,k])=>bond(atoms,bonds,i,j,k));
 hb.forEach(([i,j])=>{for(let k=1;k<7;k++)ball(V(atoms[i].slice(1)).lerp(V(atoms[j].slice(1)),k/7).toArray(),.09,0xf5b81f)})}
// thùy obitan p: hướng dir tính từ hạt nhân p
function lobe(p,dir,col,len=2.2,w=1){const pts=[];for(let i=0;i<=30;i++){const t=i/30;pts.push(new THREE.Vector2(.95*w*Math.sin(Math.PI*t)*Math.sqrt(t),len*t))}
 add(new THREE.LatheGeometry(pts,32),M(col,.65),p).quaternion.setFromUnitVectors(V([0,1,0]),V(dir))}
const px=x=>{lobe([x,0,0],[1,0,0],0x2196d3);lobe([x,0,0],[-1,0,0],0x5cc8f0);ball([x,0,0],.15,0xffffff)};
const s=x=>{ball([x,0,0],1.3,0xe8466a,.6);ball([x,0,0],.15,0xffffff)};
const py=x=>{lobe([x,0,0],[0,1,0],0xe8466a);lobe([x,0,0],[0,-1,0],0x2196d3);ball([x,0,0],.15,0xffffff)};
const zone=(p,sc,col)=>ball(p,1,col,.55).scale.set(...sc);
// vẽ xen phủ obitan của phân tử bất kỳ; k: 1 = σ, 2 = π, 3 = cả hai
function overlap(o,k){o.at.forEach(a=>ball(a.slice(1),a[0]=='H'?.13:.22,EL[a[0]][1]));o.bonds.forEach(([i,j])=>stick(o.at[i].slice(1),o.at[j].slice(1)));
 const draw=g=>{g.s.forEach(i=>ball(o.at[i].slice(1),g.rs,0xe8466a,.55));g.l.forEach(([i,d,col,len,w])=>lobe(o.at[i].slice(1),d,col,len,w));
 g.z.forEach(([p,u,v,sc,col])=>{const m=ball(p,1,col,.55),U=V(u),W=V(v);m.quaternion.setFromRotationMatrix(new THREE.Matrix4().makeBasis(U,W,U.clone().cross(W)));m.scale.set(...sc)})};
 if(k&1)draw(o.sig);if(k&2)draw(o.pi)}
const DATA={
hb:{
"Nước – nước":["Liên phân tử: H của phân tử này hút cặp electron riêng trên O của phân tử kia.",()=>mol([["O",-2,0,0],["H",-1,0,0],["H",-2.4,.9,0],["O",1.4,0,0],["H",2,.8,.3],["H",2,-.8,-.3]],[[0,1],[0,2],[3,4],[3,5]],[[1,3]])],
"Chuỗi HF":["Các phân tử HF nối nhau thành chuỗi zig-zag.",()=>mol([["F",-3.5,0,0],["H",-2.6,.4,0],["F",-.5,1.2,0],["H",.4,.8,0],["F",2.5,0,0],["H",3.4,.4,0]],[[0,1],[2,3],[4,5]],[[1,2],[3,4]])],
"NH₃ trong nước":["H của nước liên kết với cặp electron riêng trên N.",()=>mol([["O",-2,0,0],["H",-1,0,0],["H",-2.4,-.9,0],["N",1.5,0,0],["H",1.9,.9,0],["H",1.9,-.5,.8],["H",1.9,-.5,-.8]],[[0,1],[0,2],[3,4],[3,5],[3,6]],[[1,3]])],
"Salicylic acid":["Nội phân tử: nhóm OH liên kết với O của nhóm COOH ở vị trí ortho (ẩn H trên vòng).",()=>mol([["C",-3,0,0],["C",-2.3,1.2,0],["C",-.9,1.2,0],["C",-.2,0,0],["C",-.9,-1.2,0],["C",-2.3,-1.2,0],["O",-.2,2.4,0],["H",.8,2.4,0],["C",1.3,0,0],["O",2,1.2,0],["O",2,-1.2,0],["H",3,-1.2,0]],[[0,1],[1,2],[2,3],[3,4],[4,5],[5,0],[2,6],[6,7],[3,8],[8,9],[8,10],[10,11]],[[7,9]])],
"CH₄ (không có)":["C–H gần như không phân cực nên chỉ có tương tác van der Waals.",()=>[-2.2,2.2].forEach(x=>mol([["C",x,0,0],["H",x+.6,.6,.6],["H",x-.6,-.6,.6],["H",x-.6,.6,-.6],["H",x+.6,-.6,-.6]],[[0,1],[0,2],[0,3],[0,4]],[]))]},
ob:{
"s–s (H₂)":["Hai obitan 1s xen phủ trục tạo liên kết σ.",()=>{s(-1.1);s(1.1);zone([0,0,0],[.4,.8,.8],0xf5b81f)}],
"s–p (HF)":["Obitan 1s của H xen phủ trục với một thùy 2p của F (σ).",()=>{px(-1.6);s(1.5);zone([.3,0,0],[.5,.8,.8],0xf5b81f)}],
"p–p trục (F₂)":["Hai obitan 2p xen phủ đầu–đầu dọc trục liên nhân (σ).",()=>{px(-1.8);px(1.8);zone([0,0,0],[.5,.8,.8],0xf5b81f)}],
"p–p bên (π)":["Hai obitan p song song xen phủ ở trên và dưới trục (một liên kết π).",()=>{py(-1.1);py(1.1);zone([0,1.35,0],[1.2,.45,.6],0xa855f7);zone([0,-1.35,0],[1.2,.45,.6],0xa855f7)}]}}[KIND]||{};
Object.assign(EL,{Cl:[.7,0x10b981],S:[.72,0xf5c518],Br:[.8,0x9a3412],X:[.6,0xc084fc]});
const CU=__CU__;if(CU){for(const k in DATA)delete DATA[k];CU.forEach(o=>{const add1=(name,f)=>{let t=name;while(t in DATA)t+=' ·';DATA[t]=[o.note,f,o.at||o.a]};
 if(o.loai=='hb')add1(o.ten,()=>mol(o.a,o.b,o.h));
 else if(o.pi.l.length){add1(o.ten+' – σ',()=>overlap(o,1));add1(o.ten+' – π',()=>overlap(o,2));add1(o.ten+' – σ và π',()=>overlap(o,3))}
 else add1(o.ten+' – σ',()=>overlap(o,1))})}
Object.keys(DATA).forEach((k,i)=>{const x=document.createElement('button');x.textContent=k;x.onclick=()=>{G.clear();G.rotation.set(.35,0,0);C.position.z=Math.max(13,...(DATA[k][2]||[]).map(q=>Math.hypot(q[1],q[2],q[3])*3.2));DATA[k][1]();n.textContent=DATA[k][0]+" Kéo để xoay, cuộn để phóng to.";[...b.children].forEach(e=>e.className=e==x?'on':'')};b.append(x);if(!i)setTimeout(x.onclick)});
if(matchMedia('(prefers-reduced-motion: reduce)').matches)au.checked=false;
let last;c.onpointerdown=e=>{last=e;c.setPointerCapture(e.pointerId)};c.onpointerup=c.onpointercancel=()=>last=null;
c.onpointermove=e=>{if(last){G.rotation.y+=(e.clientX-last.clientX)*.01;G.rotation.x+=(e.clientY-last.clientY)*.01;last=e}};
c.onwheel=e=>{e.preventDefault();C.position.z=Math.min(60,Math.max(6,C.position.z+e.deltaY*.01))};
(function loop(){if(au.checked&&!last)G.rotation.y+=sp.value*.001;const w=c.clientWidth;if(w){R.setSize(w,430,false);C.aspect=w/430;C.updateProjectionMatrix();R.render(S,C)}requestAnimationFrame(loop)})();
</script>"""

_DIP = _CSS + """<select id=m><option value=0>Tạm thời → cảm ứng (London)</option><option value=1>Vĩnh cửu → cảm ứng (Debye)</option></select>
Khoảng cách <input id=r type=range min=200 max=400 value=240> Độ phân cực hóa <input id=a type=range min=1 max=3 step=.1 value=2>
<canvas id=c width=800 height=330></canvas><p id=n></p>
<p id=g></p>
<script>const x=c.getContext('2d'),CU=__CU__,NA=CU?CU.a:'Phân tử A',NB=CU?CU.b:'Phân tử B';if(CU){m.value=CU.mode;a.value=CU.al;g.textContent=CU.note}
function atom(X,rad,sh){const g=x.createRadialGradient(X+sh,165,5,X,165,rad);g.addColorStop(0,'#e8466a');g.addColorStop(1,'#2563eb55');x.fillStyle=g;x.beginPath();x.ellipse(X,165,rad+Math.abs(sh)/3,rad,0,0,7);x.fill();
x.fillStyle='#f5b81f';x.beginPath();x.arc(X,165,9,0,7);x.fill();x.fillStyle='#fff';x.font='22px sans-serif';if(Math.abs(sh)>4){x.fillText(sh<0?'δ−':'δ+',X-rad,100);x.fillText(sh<0?'δ+':'δ−',X+rad-20,100)}}
function draw(t){const d=+r.value,al=+a.value,rad=45+al*14,sA=m.value==1?-30:-30*Math.sin(t/700),sB=sA*al*Math.pow(240/d,3)/2;
x.clearRect(0,0,800,330);atom(400-d/2-20,rad,sA);atom(400+d/2+20,rad,sB);x.fillStyle='#fff';x.font='16px sans-serif';x.textAlign='center';x.fillText(NA,380-d/2,300);x.fillText(NB,420+d/2,300);x.textAlign='left';
n.textContent='Lực hút tương đối so với mức ban đầu: '+(Math.pow(al/2,2)*Math.pow(240/d,6)).toFixed(2)+' lần (mô hình định tính, năng lượng tỉ lệ nghịch với r⁶).';requestAnimationFrame(draw)}
requestAnimationFrame(draw);</script>"""

_EXAM = r"""<style>*{box-sizing:border-box}body{margin:0;font:14px Inter,Arial,sans-serif;background:#eef3f9;color:#1f2d3d}
header,nav{display:flex;gap:8px;align-items:center;background:#0b5394;color:#fff;padding:10px 16px}nav{background:#123a6b;padding:6px 16px 0;flex-wrap:wrap}
button,select,input{font:inherit;padding:7px 11px;border:1px solid #cbd5e1;border-radius:7px;background:#fff;cursor:pointer}nav button{background:none;color:#fff;border:0;border-radius:8px 8px 0 0}nav button.on{background:#eef3f9;color:#0b5394;font-weight:700}
main{display:flex;gap:12px;height:640px;padding:12px}#f{flex:1;overflow:auto}aside{width:250px;overflow:auto;background:#fff;padding:12px;border-radius:10px}
.q{background:#fff;border-radius:12px;padding:16px;margin-bottom:12px}.tag{background:#0b5394;color:#fff;padding:4px 10px;border-radius:6px;font-weight:700}
table{width:100%;border-collapse:collapse}td,th{border:1px solid #e2e8f0;padding:10px}.two{display:grid;grid-template-columns:1fr 1fr;gap:10px}.opt{border:1px solid #e2e8f0;border-radius:8px;padding:12px;display:block}
.n{width:38px;height:38px;margin:3px;padding:0}.n.done{background:#0b5394;color:#fff}.n.flag{background:#fbbf24}#tm{background:#fff;color:#0b5394;padding:6px 14px;border-radius:8px;font:700 20px monospace}
@media(max-width:650px){aside{display:none}.two{grid-template-columns:1fr}}</style>
<header><div style=flex:1><b>KỲ THI THỬ TRÊN MÁY TÍNH (MÔ PHỎNG V-SAT)</b><br>Môn: Hóa học</div><span id=who></span><span id=tm></span><button id=go style=background:#10b981;color:#fff>Nộp bài</button></header>
<nav id=nv></nav><main><div id=f></div><aside><b>Danh sách câu hỏi</b><div id=ls></div><h3 id=kq></h3><small>Nguyên tử khối: H=1; C=12; N=14; O=16; Na=23; Mg=24; Al=27; S=32; Cl=35,5; K=39; Ca=40; Fe=56; Cu=64; Zn=65; Ag=108; Ba=137.</small></aside></main>
<script>const D=__DE__;who.textContent=__WHO__;
const T={ds:"Đúng / Sai",tn:"Trắc nghiệm 4 lựa chọn",gd:"Ghép đôi",tl:"Trả lời ngắn"},K=Object.keys(T);
D.cau.sort((a,b)=>K.indexOf(a.t)-K.indexOf(b.t));
const E=t=>String(t).replace(/&/g,'&amp;').replace(/</g,'&lt;');
const sel=(n,o)=>`<select name=${n}><option value="">-- Chọn --</option>${o.map((v,i)=>`<option value=${i}>${String.fromCharCode(65+i)}</option>`).join('')}</select>`;
const card=D.cau.map((q,i)=>{let h=`<span class=tag>Câu ${i+1}</span> (6 điểm) <button style=float:right data-flag=${i}>⚑ Đánh dấu</button><p>${E(q.q)}</p>`;
if(q.t=='ds')h+=`<table><tr><th>Nội dung mệnh đề<th>Đúng<th>Sai</tr>${q.y.map((y,j)=>`<tr><td>${'abcd'[j]}) ${E(y[0])}<td align=center><input type=radio name=c${i}_${j} value=1><td align=center><input type=radio name=c${i}_${j} value=0></tr>`).join('')}</table>`;
if(q.t=='tn')h+=`<div class=two>${q.o.map((o,j)=>`<label class=opt><input type=radio name=c${i} value=${j}> <b>${'ABCD'[j]}</b> ${E(o)}</label>`).join('')}</div>`;
if(q.t=='gd')h+=`<div class=two><div>${q.a.map((v,j)=>`<p class=opt>${j+1}. ${E(v)} ${sel(`c${i}_${j}`,q.b)}</p>`).join('')}</div><div>${q.b.map((v,j)=>`<p class=opt><b>${'ABCDEFGH'[j]}</b> ${E(v)}</p>`).join('')}</div></div>`;
if(q.t=='tl')h+=`Đáp số của bạn: <input name=c${i} inputmode=decimal placeholder="Nhập kết quả...">`;
const d=document.createElement('div');d.className='q';d.innerHTML=h;f.append(d);const n=document.createElement('button');n.className='n';n.textContent=i+1;n.onclick=()=>{show(q.t);d.scrollIntoView({block:'nearest'})};ls.append(n);return {d,n,q}});
const val=n=>{const e=f.querySelector(`[name=${n}]`);return e.type=='radio'?(f.querySelector(`[name=${n}]:checked`)||{}).value||'':e.value.trim()};
const names=(q,i)=>q.t=='ds'||q.t=='gd'?(q.y||q.a).map((_,j)=>`c${i}_${j}`):['c'+i];
let cur;function show(t){cur=t;card.forEach(c=>c.d.hidden=c.q.t!=t);upd()}
function upd(){card.forEach((c,i)=>c.n.classList.toggle('done',names(c.q,i).every(n=>val(n)!=='')));nv.innerHTML='';K.forEach((k,p)=>{const m=card.filter(c=>c.q.t==k);if(!m.length)return;const b=document.createElement('button');b.textContent=`Phần ${p+1}: ${T[k]} ${m.filter(c=>c.n.classList.contains('done')).length}/${m.length}`;b.className=k==cur?'on':'';b.onclick=()=>show(k);nv.append(b)})}
f.oninput=f.onchange=upd;f.onclick=e=>{const i=e.target.dataset.flag;if(i!=null)card[i].n.classList.toggle('flag')};
function grade(){clearInterval(iv);go.disabled=true;let sum=0;card.forEach(({q,d},i)=>{const key=q.t=='ds'?q.y.map(y=>y[1]):q.t=='gd'?q.d:[q.d];
const p=names(q,i).filter((n,j)=>{const v=val(n).replace(',','.');return v!==''&&Math.abs(v-key[j])<.01}).length/key.length;sum+=p*6;d.style.background=p==1?'#dcfce7':p?'#fef9c3':'#fee2e2'});
f.querySelectorAll('input,select').forEach(e=>e.disabled=true);kq.textContent=`Điểm: ${+sum.toFixed(1)} / ${card.length*6}`}
let left=D.phut*60;function tick(){tm.textContent=`${left/60|0}:${String(left%60).padStart(2,'0')}`;if(left--<=0)grade()}
const iv=setInterval(tick,1000);go.onclick=()=>{if(go.dataset.ok)grade();else{go.dataset.ok=1;go.textContent='Bấm lần nữa để nộp'}};tick();show(card[0].q.t);</script>"""

_DIR = Path(__file__).with_name("de_thi")


# Chữ hiện trong khung 3D / lưỡng cực (iframe riêng, st.* không dịch được): thay trước khi nhúng.
_IFRAME_TR = [
    ("Nước – nước", "Water – water"),
    ("Liên phân tử: H của phân tử này hút cặp electron riêng trên O của phân tử kia.", "Intermolecular: an H of one molecule is attracted to a lone pair on the O of the other."),
    ("Chuỗi HF", "HF chain"),
    ("Các phân tử HF nối nhau thành chuỗi zig-zag.", "HF molecules link into a zig-zag chain."),
    ("NH₃ trong nước", "NH₃ in water"),
    ("H của nước liên kết với cặp electron riêng trên N.", "An H of water bonds to the lone pair on N."),
    ("Nội phân tử: nhóm OH liên kết với O của nhóm COOH ở vị trí ortho (ẩn H trên vòng).", "Intramolecular: the OH group bonds to an O of the COOH group at the ortho position (ring H atoms hidden)."),
    ("CH₄ (không có)", "CH₄ (none)"),
    ("C–H gần như không phân cực nên chỉ có tương tác van der Waals.", "C–H is almost nonpolar, so only van der Waals interactions occur."),
    ("Hai obitan 1s xen phủ trục tạo liên kết σ.", "Two 1s orbitals overlap along the axis to form a σ bond."),
    ("Obitan 1s của H xen phủ trục với một thùy 2p của F (σ).", "The 1s orbital of H overlaps head-on with one lobe of a 2p orbital of F (σ)."),
    ("p–p trục (F₂)", "p–p axial (F₂)"),
    ("Hai obitan 2p xen phủ đầu–đầu dọc trục liên nhân (σ).", "Two 2p orbitals overlap head-to-head along the internuclear axis (σ)."),
    ("p–p bên (π)", "p–p sideways (π)"),
    ("Hai obitan p song song xen phủ ở trên và dưới trục (một liên kết π).", "Two parallel p orbitals overlap above and below the axis (one π bond)."),
    ("σ và π", "σ and π"),
    ("Kéo để xoay, cuộn để phóng to", "Drag to rotate, scroll to zoom"),
    ("Tự xoay", "Auto-rotate"),
    ("Tốc độ", "Speed"),
    ("Tạm thời → cảm ứng (London)", "Temporary → induced (London)"),
    ("Vĩnh cửu → cảm ứng (Debye)", "Permanent → induced (Debye)"),
    ("Khoảng cách", "Distance"),
    ("Độ phân cực hóa", "Polarizability"),
    ("Phân tử A", "Molecule A"),
    ("Phân tử B", "Molecule B"),
    ("Lực hút tương đối so với mức ban đầu", "Relative attraction vs. the start"),
    ("lần (mô hình định tính, năng lượng tỉ lệ nghịch với r⁶)", "times (qualitative model; energy is inversely proportional to r⁶)"),
]


def _loc(html):
    """Dịch chữ trong khung nhúng theo ngôn ngữ đang chọn (vi: giữ nguyên; bi: 'Việt / English'; en: English)."""
    if lang() == "vi":
        return html
    for vi, en in sorted(_IFRAME_TR, key=lambda t: -len(t[0])):
        html = html.replace(vi, tx(vi, en, sep=" | " if len(vi) > 30 else " / "))
    return html


def _js(x):
    return json.dumps(x, ensure_ascii=False).replace("<", "\\u003c")


def _view(kind, custom=None):
    components.html(_loc(_3D).replace("[KIND]", f"['{kind}']").replace("__CU__", _js(custom)), height=660)


def _dip(custom=None):
    components.html(_loc(_DIP).replace("__CU__", _js(custom)), height=580 if custom else 500)


_DONOR = ("O", "N", "F")


def _mol3d(smi, intra=False):
    """Tọa độ 3D của một phân tử; intra=True thì chọn dạng có liên kết hydrogen nội phân tử."""
    m = Chem.MolFromSmiles(smi)
    if m is None:
        raise ValueError(smi)
    m = Chem.AddHs(m)
    ids = list(AllChem.EmbedMultipleConfs(m, numConfs=30 if intra else 1, randomSeed=7))
    if not ids:
        raise ValueError(smi)
    best, pair = ids[0], None
    if intra:
        if AllChem.MMFFHasAllMoleculeParams(m):
            AllChem.MMFFOptimizeMoleculeConfs(m)
        top, short = Chem.GetDistanceMatrix(m), 2.6
        donors = [a.GetIdx() for a in m.GetAtoms()
                  if a.GetSymbol() == "H" and a.GetNeighbors()[0].GetSymbol() in _DONOR]
        accept = [a.GetIdx() for a in m.GetAtoms() if a.GetSymbol() in _DONOR]
        for c in ids:
            pos = m.GetConformer(c).GetPositions()
            for h in donors:
                for o in accept:
                    d = np.linalg.norm(pos[h] - pos[o])
                    if top[h][o] >= 4 and d < short:
                        best, short, pair = c, d, (h, o)
    xyz = m.GetConformer(best).GetPositions()
    return m, xyz - xyz.mean(0), pair


def _sym(m):
    return [a.GetSymbol() if a.GetSymbol() in ("H", "C", "N", "O", "F", "S", "Cl", "Br") else "X" for a in m.GetAtoms()]


def build(smiles):
    """Dựng tọa độ bằng RDKit, đặt các phân tử theo liên kết hydrogen D–H···A."""
    atoms, bonds, hb, donors = [], [], [], []
    for smi in smiles[:4]:
        m, xyz, pair = _mol3d(smi, intra=len(smiles) == 1)
        sym = [a.GetSymbol() for a in m.GetAtoms()]
        acc = [i for i, e in enumerate(sym) if e in _DONOR]
        base = len(atoms)
        if atoms:
            old = np.array([a[1:] for a in atoms])
            xyz = xyz + [old[:, 0].max() - xyz[:, 0].min() + 2, 0, 0]
            if donors and acc:
                h, d = max(donors, key=lambda t: atoms[t[0]][1])
                u = np.array(atoms[h][1:]) - np.array(atoms[d][1:])
                u /= np.linalg.norm(u)
                o = acc[0]
                rel = xyz - xyz[o]
                v = rel.mean(0)
                v /= np.linalg.norm(v) or 1
                k, c = np.cross(v, u), float(v @ u)
                K = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
                R = np.eye(3) + K + K @ K / (1 + c) if c > -0.99 else -np.eye(3)
                xyz = rel @ R.T + atoms[h][1:] + u * 1.9
                hb.append([h, base + o])
        if pair:
            hb.append([base + pair[0], base + pair[1]])
        atoms += [[e, *map(float, p)] for e, p in zip(_sym(m), xyz)]
        kek = Chem.Mol(m)
        Chem.Kekulize(kek, clearAromaticFlags=True)   # vòng thơm vẽ đơn, đôi xen kẽ
        bonds += [[base + b.GetBeginAtomIdx(), base + b.GetEndAtomIdx(), int(b.GetBondTypeAsDouble())] for b in kek.GetBonds()]
        donors = [(base + a.GetIdx(), base + a.GetNeighbors()[0].GetIdx()) for a in m.GetAtoms()
                  if a.GetSymbol() == "H" and a.GetNeighbors()[0].GetSymbol() in _DONOR]
    mid = np.array([a[1:] for a in atoms]).mean(0)
    atoms = [[a[0], *(np.array(a[1:]) - mid).round(2).tolist()] for a in atoms]
    return {"a": atoms, "b": bonds, "h": hb}


def _unit(v):
    return v / np.linalg.norm(v)


def _perp(u):
    return _unit(np.cross(u, [0, 0, 1] if abs(u[2]) < 0.9 else [1, 0, 0]))


def orbital(smi):
    """Dữ liệu vẽ xen phủ σ, π của một phân tử cộng hóa trị (mô hình định tính)."""
    m, xyz, _ = _mol3d(smi)
    n = m.GetNumAtoms()
    if not 2 <= n <= 30 or len(Chem.GetMolFrags(m)) > 1 or any(a.GetFormalCharge() for a in m.GetAtoms()) and n == 2:
        raise ValueError(smi)
    Chem.Kekulize(m, clearAromaticFlags=True)
    sym = _sym(m)
    sig = {"s": [], "l": [], "z": [], "rs": 0.9}
    pi = {"s": [], "l": [], "z": [], "rs": 0.9}
    RED, BLUE, SKY, GOLD, PURPLE = 0xE8466A, 0x2196D3, 0x5CC8F0, 0xF5B81F, 0xA855F7
    vec = lambda v: np.round(v, 3).tolist()
    diatomic = n == 2
    if diatomic:
        order = m.GetBonds()[0].GetBondTypeAsDouble()
        hs = sym.count("H")
        d = 2.4 if order > 1 else {2: 2.2, 1: 3.1, 0: 3.6}[hs]
        xyz = np.array([[-d / 2, 0, 0], [d / 2, 0, 0]])
        sig["rs"] = 1.3
    else:
        # xoay mặt phẳng phân tử nằm ngang, nghiêng nhẹ để thấy rõ thùy π
        axes = np.linalg.svd(xyz)[2][[0, 2, 1]].T
        if np.linalg.det(axes) < 0:
            axes[:, 2] *= -1
        co, si = np.cos(0.5), np.sin(0.5)
        xyz = xyz @ axes @ np.array([[1, 0, 0], [0, co, si], [0, -si, co]]) * 2.4
    if diatomic:
        for i in range(2):
            if sym[i] == "H":
                sig["s"].append(i)
            else:
                sig["l"] += [[i, [1, 0, 0], BLUE, 2.2, 1], [i, [-1, 0, 0], SKY, 2.2, 1]]
    used = {}
    for b in m.GetBonds():
        i, j = b.GetBeginAtomIdx(), b.GetEndAtomIdx()
        u, L = _unit(xyz[j] - xyz[i]), float(np.linalg.norm(xyz[j] - xyz[i]))
        mid = (xyz[i] + xyz[j]) / 2
        if not diatomic:
            for a, way in ((i, u), (j, -u)):
                if sym[a] == "H":
                    sig["s"].append(a)
                else:
                    sig["l"].append([a, vec(way), BLUE, round(0.64 * L, 2), 0.65])
        v = _perp(u)
        sig["z"].append([vec(mid), vec(u), vec(v), [0.45, 0.55, 0.55] if not diatomic else [0.5, 0.8, 0.8], GOLD])
        count = int(round(b.GetBondTypeAsDouble())) - 1
        if count < 1:
            continue
        for a, other in ((i, j), (j, i)):
            for k in m.GetAtomWithIdx(a).GetNeighbors():
                c = np.cross(u, xyz[k.GetIdx()] - xyz[a])
                if k.GetIdx() != other and np.linalg.norm(c) > 0.3:
                    v = _unit(c)
                    break
            else:
                continue
            break
        if diatomic:
            v = np.array([0.0, 1.0, 0.0])
        for w in used.get(i, []) + used.get(j, []):
            if abs(v @ w) > 0.7:
                v = _unit(np.cross(u, w))
        normals = [v, _unit(np.cross(u, v))][:count]
        for v in normals:
            used.setdefault(i, []).append(v)
            used.setdefault(j, []).append(v)
            size, wide = (2.2, 1) if diatomic else (1.7, 0.65)
            for a in (i, j):
                pi["l"] += [[a, vec(v), RED, size, wide], [a, vec(-v), BLUE, size, wide]]
            for sign in (1, -1):
                pi["z"].append([vec(mid + sign * v * (1.35 if diatomic else 1.05)), vec(u), vec(v),
                                [round(L * 0.5, 2), 0.35, 0.5], PURPLE])
    sig["s"] = sorted(set(sig["s"]))
    return {"at": [[e, *vec(p)] for e, p in zip(sym, xyz)],
            "bonds": [[b.GetBeginAtomIdx(), b.GetEndAtomIdx()] for b in m.GetBonds()],
            "sig": sig, "pi": pi}


_SIM_PROMPT = """Người dùng yêu cầu mô phỏng liên kết hóa học: "__Q__".
Chỉ trả JSON: {"muc":[...],"ghi_chu":""}. Mỗi phần tử của "muc" thuộc đúng một trong 3 loại:
1) Liên kết hydrogen: {"loai":"hb","ten":"tên ngắn","smiles":[SMILES từng phân tử, 1 đến 4],"note":"giải thích"}
 - Liên phân tử: liệt kê đủ số phân tử (một chất thì lặp lại ít nhất 2 lần), phân tử cho H đứng trước.
 - Nội phân tử: chỉ ghi đúng 1 SMILES.
 - Chất không tạo liên kết hydrogen vẫn trả mục này và nói rõ trong note.
2) Xen phủ obitan σ, π: {"loai":"ob","ten":"công thức","smiles":"SMILES của đúng 1 phân tử cộng hóa trị","note":"số liên kết σ, π và kiểu xen phủ"}
3) Tương tác lưỡng cực cảm ứng (van der Waals): {"loai":"dip","ten":"tên ngắn","a":"tên chất A","b":"tên chất B","kieu":"london" hoặc "debye","phan_cuc":số từ 1 đến 3 (độ phân cực hóa tương đối),"note":"giải thích"}
 - Với debye, A là phân tử có cực.
Mặc định tạo đủ cả 3 loại, mỗi loại ít nhất 1 mục (ví dụ "ethanol trong nước": hb ethanol–nước, ob ethanol, ob nước, dip giữa hai phân tử ethanol).
Chỉ trả một loại khi người dùng nói rõ chỉ muốn loại đó (ví dụ "xen phủ", "liên kết hydrogen", "London"). Tối đa 6 mục.
Note viết tiếng Việt, 2-3 câu. Liên kết ion, kim loại hoặc nội dung ngoài 3 loại trên: để "muc" rỗng và giải thích trong "ghi_chu"."""


def make_sims(r):
    """Chuyển JSON của AI thành dữ liệu vẽ; mục nào lỗi thì bỏ qua và báo tên."""
    out, bad = {"hb": [], "ob": [], "dip": [], "ghi_chu": str(r.get("ghi_chu") or "")}, []
    for it in (r.get("muc") or [])[:6]:
        try:
            kind, ten, note = it["loai"], str(it["ten"]), str(it.get("note", ""))
            if kind == "hb":
                data = build(it["smiles"])
                if not data["h"]:
                    note += " " + tx("(Mô hình không có liên kết hydrogen.)")
                out["hb"].append(dict(data, loai="hb", ten=ten, note=note))
            elif kind == "ob":
                out["ob"].append(dict(orbital(it["smiles"]), loai="ob", ten=ten, note=note))
            else:
                assert kind == "dip"
                al = min(3.0, max(1.0, float(it.get("phan_cuc", 2))))
                out["dip"].append({"ten": ten, "a": str(it["a"]), "b": str(it["b"]), "al": al,
                                   "mode": 1 if it.get("kieu") == "debye" else 0, "note": note})
        except Exception:
            bad.append(str(it.get("ten", "?")) if isinstance(it, dict) else "?")
    return out, bad


_BOND_PRESETS = (
    ("C₂H₆ (đơn)", "C₂H₆ (single)", "CC", "Liên kết đơn C–C: 1 liên kết σ.", "C–C single bond: 1 σ bond."),
    ("C₂H₄ (đôi)", "C₂H₄ (double)", "C=C", "Liên kết đôi C=C: 1 σ và 1 π.", "C=C double bond: 1 σ and 1 π."),
    ("C₂H₂ (ba)", "C₂H₂ (triple)", "C#C", "Liên kết ba C≡C: 1 σ và 2 π.", "C≡C triple bond: 1 σ and 2 π."),
    ("N₂ (ba)", "N₂ (triple)", "N#N", "Liên kết ba N≡N: 1 σ và 2 π.", "N≡N triple bond: 1 σ and 2 π."),
)


@st.cache_data(show_spinner=False)
def _preset_data(smi):
    d = build([smi])
    xyz = np.array([a[1:] for a in d["a"]])
    xyz = xyz @ np.linalg.svd(xyz)[2].T * 2     # trục dài nằm ngang; giãn gấp đôi để thấy rõ các gạch
    d["a"] = [[a[0], *p.round(2).tolist()] for a, p in zip(d["a"], xyz)]
    return d


def bond_demo():
    """Mô hình liên kết đơn, đôi, ba có sẵn, không cần gọi AI."""
    st.markdown("##### " + tx("Liên kết đơn, đôi, ba", "Single, double and triple bonds"))
    items = [dict(_preset_data(smi), loai="hb", ten=tx(vi, en), note=tx(nvi, nen)) for vi, en, smi, nvi, nen in _BOND_PRESETS]
    items.append(dict(orbital("C#C"), loai="ob", ten="C₂H₂",
                      note=tx("Xen phủ obitan trong liên kết ba.", "Orbital overlap in a triple bond.")))
    _view("ob", items)


def sim_ui(ask_ai, voice_text_input):
    bond_demo()
    q = voice_text_input("sim_q", "Gõ hoặc nói chất, loại liên kết cần mô phỏng",
                         "Ví dụ: đầy đủ cho ethanol; xen phủ N2 và C2H4; London giữa Cl2")
    if st.button("Tạo mô phỏng", type="primary") and q.strip():
        try:
            with st.spinner("Đang dựng mô phỏng..."):
                r = ask_ai(_SIM_PROMPT.replace("__Q__", q.replace('"', "'")), temperature=0)
                st.session_state["sim_kq"] = make_sims(r)
        except Exception as e:
            st.session_state.pop("sim_kq", None)
            st.error(tx("Chưa dựng được mô phỏng, hãy ghi rõ tên chất hơn.") + f" ({type(e).__name__})")
    if st.session_state.get("sim_kq"):
        res, bad = st.session_state["sim_kq"]
        if bad:
            st.warning(tx("Chưa dựng được") + ": " + ", ".join(bad))
        if res["ghi_chu"]:
            st.info(res["ghi_chu"])
        names = [(k, t) for k, t in (("hb", "Liên kết hydrogen"), ("ob", "Xen phủ σ và π"), ("dip", "Lưỡng cực cảm ứng")) if res[k]]
        if names:
            st.markdown("##### " + tx("Mô phỏng của bạn"))
            for tab, (k, _) in zip(st.tabs([t for _, t in names]), names):
                with tab:
                    if k != "dip":
                        _view(k, res[k])
                    else:
                        items = res[k]
                        i = 0
                        if len(items) > 1:
                            i = st.radio("Cặp chất", range(len(items)), format_func=lambda n: items[n]["ten"], horizontal=True)
                        _dip(items[i])


def _valid(de):
    for c in de["cau"]:
        c["q"]
        if c["t"] == "ds":
            assert all(y[1] in (0, 1) for y in c["y"])
        elif c["t"] == "tn":
            assert 0 <= c["d"] < len(c["o"])
        elif c["t"] == "gd":
            assert len(c["a"]) == len(c["d"]) and all(0 <= i < len(c["b"]) for i in c["d"])
        else:
            assert c["t"] == "tl"
            float(c["d"])
    assert de["cau"]
    return de


def _add_exam(ask_ai):
    name = st.text_input("Tên đề")
    up = st.file_uploader("File đề có đáp án (Word, PDF)", type=["docx", "pdf"])
    txt = st.text_area("Hoặc dán nội dung đề kèm đáp án")
    if st.button("Đọc đề") and (up or txt):
        try:
            if up and up.name.lower().endswith("docx"):
                txt = mammoth.extract_raw_text(up).value
            elif up:
                txt = "\n".join(p.extract_text() or "" for p in PdfReader(up).pages)
            r = ask_ai('Chuyển đề sau thành JSON {"phut":50,"cau":[...]}. Mỗi câu một trong: {"t":"ds","q":"","y":[["mệnh đề",1 hoặc 0]]}, {"t":"tn","q":"","o":[4 phương án],"d":chỉ số từ 0}, {"t":"gd","q":"","a":[],"b":[],"d":[chỉ số trong b ứng với từng a]}, {"t":"tl","q":"","d":số}. Giữ nguyên nội dung, dùng đáp án ghi trong đề.\n\n' + txt, temperature=0, lang_note=False)
            st.session_state["de_nhap"] = json.dumps(_valid(r), ensure_ascii=False, indent=1)
        except Exception as e:
            st.error(f"Chưa đọc được đề ({type(e).__name__}). Kiểm tra file có chữ và có đáp án.")
    if "de_nhap" in st.session_state:
        st.warning("Hãy soát lại câu hỏi và đáp án trước khi lưu.")
        body = st.text_area("Nội dung đề", key="de_nhap", height=300)
        if st.button("Lưu đề", type="primary"):
            safe = re.sub(r"[^\w -]", "", name).strip()
            try:
                de = _valid(json.loads(body))
                assert safe
                _DIR.mkdir(exist_ok=True)
                (_DIR / f"{safe}.json").write_text(json.dumps(de, ensure_ascii=False), encoding="utf-8")
                st.success("Đã lưu đề.")
            except Exception:
                st.error("Cần đặt tên đề và giữ đúng định dạng.")
        st.download_button("Tải đề về máy", body, "de_thi.json")


def vsat_ui(ask_ai, teacher, who):
    if teacher:
        with st.expander("➕ Thêm đề"):
            _add_exam(ask_ai)
    files = {p.stem: p for p in sorted(_DIR.glob("*.json"))}
    if not files:
        st.info("Chưa có đề nào." + (" Hãy thêm đề ở phần phía trên." if teacher else " Hãy nhờ giáo viên thêm đề."))
        return
    pick = st.selectbox("Chọn đề", list(files))
    if st.toggle("Bắt đầu làm bài"):
        de = json.loads(files[pick].read_text(encoding="utf-8"))
        components.html(_EXAM.replace("__DE__", _js(de)).replace("__WHO__", _js(who)), height=800)
