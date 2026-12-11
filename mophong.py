import json
from pathlib import Path
import streamlit as st
import streamlit.components.v1 as components

_CSS = "<style>body{font:15px sans-serif;margin:0;color:#163240}button,select,input{font:inherit;padding:6px 10px;margin:3px;border:1px solid #9cc;border-radius:6px;background:#fff}button.on{background:#00a7b5;color:#fff}canvas{display:block;width:100%;background:#061f2b;border-radius:10px;touch-action:none}</style>"

_3D = _CSS + """<div id=b></div><p id=n></p><canvas id=c></canvas>
<script src="https://cdnjs.cloudflare.com/ajax/libs/three.js/r128/three.min.js"></script>
<script>
const R=new THREE.WebGLRenderer({canvas:c,antialias:true,alpha:true}),S=new THREE.Scene(),C=new THREE.PerspectiveCamera(40,2,.1,100),G=new THREE.Group();
S.add(G,new THREE.AmbientLight(0xffffff,.6));const L=new THREE.DirectionalLight(0xffffff,.7);L.position.set(3,5,6);S.add(L);C.position.z=13;
const V=a=>new THREE.Vector3(...a),M=(col,o=1)=>new THREE.MeshPhongMaterial({color:col,transparent:o<1,opacity:o,depthWrite:o==1});
const add=(g,m,p)=>{const x=new THREE.Mesh(g,m);if(p)x.position.copy(V(p));G.add(x);return x};
const ball=(p,r,col,o)=>add(new THREE.SphereGeometry(r,32,24),M(col,o),p);
const EL={H:[.35,0xeeeeee],O:[.6,0xe8413c],N:[.6,0x3b82f6],C:[.62,0x56657a],F:[.55,0x9bd53a]};
function stick(a,b){const d=V(b).sub(V(a)),x=add(new THREE.CylinderGeometry(.1,.1,d.length(),12),M(0xaabbcc));x.position.copy(V(a).add(V(b)).multiplyScalar(.5));x.quaternion.setFromUnitVectors(V([0,1,0]),d.normalize())}
function mol(atoms,bonds,hb){atoms.forEach(a=>ball(a.slice(1),...EL[a[0]]));bonds.forEach(([i,j])=>stick(atoms[i].slice(1),atoms[j].slice(1)));
 hb.forEach(([i,j])=>{for(let k=1;k<7;k++)ball(V(atoms[i].slice(1)).lerp(V(atoms[j].slice(1)),k/7).toArray(),.09,0xf5b81f)})}
// thùy obitan p: hướng dir tính từ hạt nhân p
function lobe(p,dir,col){const pts=[];for(let i=0;i<=30;i++){const t=i/30;pts.push(new THREE.Vector2(.95*Math.sin(Math.PI*t)*Math.sqrt(t),2.2*t))}
 add(new THREE.LatheGeometry(pts,32),M(col,.65),p).quaternion.setFromUnitVectors(V([0,1,0]),V(dir))}
const px=x=>{lobe([x,0,0],[1,0,0],0x2196d3);lobe([x,0,0],[-1,0,0],0x5cc8f0);ball([x,0,0],.15,0xffffff)};
const s=x=>{ball([x,0,0],1.3,0xe8466a,.6);ball([x,0,0],.15,0xffffff)};
const py=x=>{lobe([x,0,0],[0,1,0],0xe8466a);lobe([x,0,0],[0,-1,0],0x2196d3);ball([x,0,0],.15,0xffffff)};
const zone=(p,sc,col)=>ball(p,1,col,.55).scale.set(...sc);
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
"p–p bên (π)":["Hai obitan p song song xen phủ ở trên và dưới trục (một liên kết π).",()=>{py(-1.1);py(1.1);zone([0,1.35,0],[1.2,.45,.6],0xa855f7);zone([0,-1.35,0],[1.2,.45,.6],0xa855f7)}]}}[KIND];
Object.keys(DATA).forEach((k,i)=>{const x=document.createElement('button');x.textContent=k;x.onclick=()=>{G.clear();G.rotation.set(0,0,0);DATA[k][1]();n.textContent=DATA[k][0]+" Kéo để xoay, cuộn để phóng to.";[...b.children].forEach(e=>e.className=e==x?'on':'')};b.append(x);if(!i)setTimeout(x.onclick)});
let last;c.onpointerdown=e=>{last=e;c.setPointerCapture(e.pointerId)};c.onpointerup=()=>last=null;
c.onpointermove=e=>{if(last){G.rotation.y+=(e.clientX-last.clientX)*.01;G.rotation.x+=(e.clientY-last.clientY)*.01;last=e}};
c.onwheel=e=>{e.preventDefault();C.position.z=Math.min(30,Math.max(6,C.position.z+e.deltaY*.01))};
(function loop(){const w=c.clientWidth;if(w){R.setSize(w,430,false);C.aspect=w/430;C.updateProjectionMatrix();R.render(S,C)}requestAnimationFrame(loop)})();
</script>"""

_DIP = _CSS + """<select id=m><option value=0>Tạm thời → cảm ứng (London)</option><option value=1>Vĩnh cửu → cảm ứng (Debye)</option></select>
Khoảng cách <input id=r type=range min=200 max=400 value=240> Độ phân cực hóa <input id=a type=range min=1 max=3 step=.1 value=2>
<canvas id=c width=800 height=330></canvas><p id=n></p>
<script>const x=c.getContext('2d');
function atom(X,rad,sh){const g=x.createRadialGradient(X+sh,165,5,X,165,rad);g.addColorStop(0,'#e8466a');g.addColorStop(1,'#2563eb55');x.fillStyle=g;x.beginPath();x.ellipse(X,165,rad+Math.abs(sh)/3,rad,0,0,7);x.fill();
x.fillStyle='#f5b81f';x.beginPath();x.arc(X,165,9,0,7);x.fill();x.fillStyle='#fff';x.font='22px sans-serif';if(Math.abs(sh)>4){x.fillText(sh<0?'δ−':'δ+',X-rad,100);x.fillText(sh<0?'δ+':'δ−',X+rad-20,100)}}
function draw(t){const d=+r.value,al=+a.value,rad=45+al*14,sA=m.value==1?-30:-30*Math.sin(t/700),sB=sA*al*Math.pow(240/d,3)/2;
x.clearRect(0,0,800,330);atom(400-d/2-20,rad,sA);atom(400+d/2+20,rad,sB);x.fillStyle='#fff';x.font='16px sans-serif';x.fillText('Phân tử A',350-d/2,300);x.fillText('Phân tử B',390+d/2,300);
n.textContent='Lực hút tương đối so với mức ban đầu: '+(Math.pow(al/2,2)*Math.pow(240/d,6)).toFixed(2)+' lần (mô hình định tính, năng lượng tỉ lệ nghịch với r⁶).';requestAnimationFrame(draw)}
requestAnimationFrame(draw);</script>"""

_EXAM = _CSS + """<h3>Thi thử kiểu V-SAT, môn Hóa học <span id=tm></span></h3><div id=f></div><button id=go class=on>Nộp bài</button><h3 id=kq></h3>
<script>const D=DE,el=(h)=>{const e=document.createElement('div');e.innerHTML=h;return e};
const sel=(id,o)=>`<select id="${id}"><option value="">Chọn</option>${o.map((v,i)=>`<option value=${i}>${v}</option>`).join('')}</select>`;
const T={ds:"Đúng/Sai",tn:"Trắc nghiệm",gd:"Ghép đôi",tl:"Trả lời ngắn"};
D.cau.forEach((q,i)=>{let h=`<p><b>Câu ${i+1} (${T[q.t]}).</b> ${q.q}</p>`;
if(q.t=='ds')h+=q.y.map((y,j)=>`<div>${sel(`c${i}_${j}`,['Sai','Đúng'])} ${y[0]}</div>`).join('');
if(q.t=='tn')h+=q.o.map((o,j)=>`<label><input type=radio name=c${i} value=${j}>${o}</label><br>`).join('');
if(q.t=='gd')h+=q.a.map((v,j)=>`<div>${v}: ${sel(`c${i}_${j}`,q.b)}</div>`).join('');
if(q.t=='tl')h+=`<input id=c${i} inputmode=decimal placeholder="Nhập số">`;f.append(el(h))});
const val=id=>document.getElementById(id).value;
function grade(){clearInterval(iv);go.disabled=true;let sum=0;D.cau.forEach((q,i)=>{let p=0;
if(q.t=='ds'||q.t=='gd'){const k=q.t=='ds'?q.y.map(y=>y[1]):q.d;p=k.filter((v,j)=>val(`c${i}_${j}`)===String(v)).length/k.length}
else if(q.t=='tn'){const c=document.querySelector(`[name=c${i}]:checked`);p=c&&+c.value==q.d?1:0}
else{const v=val('c'+i).trim().replace(',','.');p=v&&Math.abs(v-q.d)<.01?1:0}
sum+=p*6;f.children[i].style.background=p==1?'#dcfce7':p?'#fef9c3':'#fee2e2'});kq.textContent=`Điểm: ${+sum.toFixed(1)} / ${D.cau.length*6}`}
let left=D.phut*60;const iv=setInterval(()=>{left--;tm.textContent=`(còn ${left/60|0}:${String(left%60).padStart(2,'0')})`;if(left<=0)grade()},1000);go.onclick=grade;</script>"""


def sim_ui():
    t1, t2, t3 = st.tabs(["Liên kết hydrogen", "Xen phủ σ và π", "Lưỡng cực cảm ứng"])
    for tab, kind in ((t1, "hb"), (t2, "ob")):
        with tab:
            components.html(_3D.replace("[KIND]", f"['{kind}']"), height=560)
    with t3:
        components.html(_DIP, height=500)


def vsat_ui():
    de = json.loads(Path(__file__).with_name("vsat_de.json").read_text(encoding="utf-8"))
    if st.toggle("Bắt đầu làm bài"):
        components.html(_EXAM.replace("DE,el", json.dumps(de, ensure_ascii=False) + ",el"), height=800, scrolling=True)
