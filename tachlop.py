"""Phễu chiết tương tác: xem rõ các thí nghiệm tách lớp (chạy hoàn toàn trong trình duyệt)."""

HEIGHT = 720

PAGE = r"""<!DOCTYPE html><html lang="vi"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><style>
body{margin:0;font:15px/1.45 Arial,sans-serif;color:#163240;background:#fff}
select,button{font:600 14px Arial,sans-serif;padding:9px 12px;border-radius:9px;border:1px solid #9cc7d6;background:#fff;color:#163240}
select{width:100%}button{cursor:pointer}button:disabled{opacity:.4;cursor:default}
#bar{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0}
canvas{display:block;width:100%;max-width:420px;margin:auto}
#msg{background:#e9f3f9;border-radius:9px;padding:9px 12px;min-height:44px}
table{width:100%;border-collapse:collapse;margin-top:8px;font-size:14px}td,th{border:1px solid #d5e5ec;padding:5px 8px;text-align:left}
i.s{display:inline-block;width:12px;height:12px;border:1px solid #567;margin-right:6px}
</style></head><body>
<select id="ex" aria-label="Chọn thí nghiệm"></select>
<div id="bar"><button id="b1">1. Lắc phễu</button><button id="b2">2. Để yên</button><button id="b3">3. Mở khóa</button><button id="b0">Làm lại</button></div>
<canvas id="cv" width="420" height="430"></canvas>
<div id="msg" role="status"></div><div id="tb"></div>
<script>
// Mỗi lớp: [tên, khối lượng riêng, màu trước khi lắc, màu sau khi lắc]; xếp từ DƯỚI lên TRÊN.
const EX=[
{t:"Chiết brom khỏi nước bằng hexan",l:[["Nước","≈1,00","#d98a2b","#e8f4fb"],["Hexan","0,66","#f4f8fa","#c8581c"]],w:"Brom tan trong hexan nhiều hơn trong nước nên chuyển lên lớp hexan: lớp dưới nhạt màu, lớp trên có màu da cam."},
{t:"Tách etyl axetat bằng dung dịch NaCl bão hòa",l:[["dd NaCl bão hòa","≈1,20","#e3f1fa","#e3f1fa"],["Etyl axetat","0,90","#f3e6a6","#f3e6a6"]],w:"Este ít tan, nhẹ hơn nước nên nổi lên. NaCl bão hòa làm este tan càng ít và lớp dưới nặng hơn, dễ tách."},
{t:"Rửa nitrobenzen bằng nước",l:[["Nitrobenzen","1,20","#e8c93a","#e8c93a"],["Nước rửa","≈1,00","#e3f1fa","#e3f1fa"]],w:"Nitrobenzen không tan và nặng hơn nước nên nằm ở lớp dưới, là lớp chảy ra trước."},
{t:"Anilin và nước",l:[["Anilin","1,02","#b98245","#b98245"],["Nước","1,00","#e3f1fa","#e3f1fa"]],w:"Anilin ít tan, chỉ nặng hơn nước một chút nên lắng chậm và nằm ở dưới."},
{t:"Benzen và nước",l:[["Nước","1,00","#cfe8f7","#cfe8f7"],["Benzen","0,88","#f4f8fa","#f4f8fa"]],w:"Cả hai đều không màu nhưng không tan vào nhau: benzen nhẹ hơn nên ở trên. Để ý mặt phân cách."},
{t:"Ba lớp: CCl4, dung dịch CuSO4, hexan",l:[["CCl4","1,59","#eef3f6","#eef3f6"],["dd CuSO4","≈1,10","#2f8fe0","#2f8fe0"],["Hexan","0,66","#fdf6dc","#fdf6dc"]],w:"Ba chất lỏng không trộn lẫn xếp theo khối lượng riêng: nặng nhất ở dưới, nhẹ nhất ở trên."}];
const $=i=>document.getElementById(i),g=$("cv").getContext("2d");
let e,H,mix=0,mixed=false,shake=0,open=false,out=0,done,T=0,last=0;
const VOL=()=>210/e.l.length;               // chiều cao mỗi lớp (điểm ảnh)
const rgb=h=>[1,3,5].map(i=>parseInt(h.slice(i,i+2),16));
const blend=(a,b,k)=>"rgb("+a.map((v,i)=>Math.round(v+(b[i]-v)*k))+")";
const col=i=>mixed?e.l[i][3]:e.l[i][2];
const say=s=>$("msg").textContent=s;
function reset(){e=EX[+$("ex").value];mix=0;mixed=false;shake=0;open=false;out=0;done=0;
 say("Trong phễu đang có "+e.l.length+" chất lỏng. Bấm “Lắc phễu” để trộn.");table();ui()}
function table(){const a=e.l.map((x,i)=>[x,i]).reverse();
 $("tb").innerHTML="<table><tr><th>Vị trí</th><th>Chất</th><th>D (g/mL)</th></tr>"+a.map(([x,i])=>`<tr><td>${i==0?"Lớp dưới":i==e.l.length-1?"Lớp trên":"Lớp giữa"}</td><td><i class="s" style="background:${col(i)}"></i>${x[0]}</td><td>${x[1]}</td></tr>`).join("")+"</table>"}
function ui(){$("b1").disabled=shake>0||open||out>0||done>0;$("b2").disabled=!(shake>0);$("b3").disabled=shake>0||mix>.02||done>=e.l.length-1;$("b3").textContent=open?"Đóng khóa":"3. Mở khóa"}
$("b1").onclick=()=>{shake=1;mix=1;say("Lắc mạnh: các chất bị chia thành giọt nhỏ, tiếp xúc nhiều nên chất tan dễ chuyển lớp. Nhớ mở khóa xả khí khi làm thật. Bấm “Để yên”.");ui()};
$("b2").onclick=()=>{shake=0;mixed=true;table();say("Để yên: giọt nặng lắng xuống, giọt nhẹ nổi lên…");ui()};
$("b3").onclick=()=>{open=!open;if(!open)say("Đã đóng khóa.");else say("Đang xả lớp dưới ("+e.l[done][0]+") vào cốc.");ui()};
$("b0").onclick=reset;
// thân phễu: nửa bề rộng theo độ cao y
function half(y){if(y<60)return 26;if(y<150)return 26+(y-60)/90*74;if(y<190)return 100;return Math.max(9,100-(y-190)/110*91)}
function body(){g.beginPath();for(let y=40;y<=300;y+=4)g.lineTo(150-half(y),y);for(let y=300;y>=40;y-=4)g.lineTo(150+half(y),y);g.closePath()}
function txt(s,x,y,b){g.font=(b?"bold ":"")+"14px Arial";g.fillStyle="#163240";g.fillText(s,x,y)}
function draw(){g.clearRect(0,0,420,430);const dx=shake?Math.sin(T*22)*7:0;g.save();g.translate(dx,0);
 g.save();body();g.clip();const n=e.l.length,h=VOL();let y=300;const marks=[];
 const avg=[0,1,2].map(k=>e.l.reduce((s,x,i)=>s+rgb(col(i))[k],0)/n);
 for(let i=done;i<n;i++){const hh=h-(i==done?out:0);g.fillStyle=blend(rgb(col(i)),avg,mix);g.fillRect(40,y-hh,220,hh+1);marks.push([y-hh/2,i]);y-=hh;
  if(mix<.3){g.fillStyle="#1a2b6b";g.fillRect(40,y,220,2)}}
 if(mix>.02)for(let k=0;k<90*mix;k++){const i=k%n,sp=20+(k*13)%40,span=300-y-8,p=(T*sp+k*37)%span;
  g.beginPath();g.arc(150+((k*53)%150-75),i<n/2?y+4+p:296-p,2+(k%4),0,7);g.fillStyle=col(i);g.fill();g.strokeStyle="#456";g.lineWidth=.8;g.stroke()}
 g.restore();body();g.strokeStyle="#1a2b6b";g.lineWidth=3;g.stroke();
 g.fillStyle="#9b2d23";g.fillRect(132,24,36,16);                                   // nút
 g.fillStyle="#cfe3f0";g.fillRect(143,300,14,40);g.strokeRect(143,300,14,40);       // cuống
 g.fillStyle="#9b2d23";open?g.fillRect(145,304,10,30):g.fillRect(132,314,36,10);     // khóa
 g.restore();
 if(mix<.3)marks.forEach(([my,i],k)=>{const ly=my;g.strokeStyle="#1a2b6b";g.lineWidth=1.5;g.beginPath();g.moveTo(150+half(my)-6,my);g.lineTo(262,ly);g.stroke();
  txt(e.l[i][0],266,ly,true);txt(i==0?"lớp dưới":i==n-1?"lớp trên":"lớp giữa",266,ly+17)});
 if(open&&out<h){g.fillStyle=col(done);g.fillRect(147,340,6,40)}
 // cốc hứng
 const c=done+(out>0?1:0);if(c){const i=Math.min(done,n-1),a=Math.min(60,out/h*60)||60;g.fillStyle=col(out>0?i:done-1);g.fillRect(112,420-a,76,a)}
 g.strokeStyle="#1a2b6b";g.lineWidth=3;g.beginPath();g.moveTo(108,352);g.lineTo(112,421);g.lineTo(188,421);g.lineTo(192,352);g.stroke();
 if(c)txt("Cốc hứng: "+e.l[out>0?done:done-1][0],202,405)}
function tick(now){const dt=Math.min(.05,(now-last)/1000||0);last=now;T+=dt;
 if(!shake&&mix>0){mix=Math.max(0,mix-dt/4);if(!mix){say("Đã phân lớp rõ. "+e.w+" Bấm “Mở khóa”.");ui()}}
 if(open){out+=dt*35;if(out>=VOL()){const name=e.l[done][0];done++;out=0;open=false;
   if(done>=e.l.length-1){done=e.l.length-1;say("Đóng khóa đúng lúc mặt phân cách chạm khóa. Đã thu "+name+" ở cốc; lớp trên ("+e.l[done][0]+") được rót ra qua miệng phễu để không dính lớp dưới.");}
   else{say("Đã thu "+name+". Đóng khóa, thay cốc mới rồi mở khóa để lấy lớp tiếp theo.")}
   ui()}}
 draw();requestAnimationFrame(tick)}
EX.forEach((x,i)=>$("ex").add(new Option(x.t,i)));
$("ex").onchange=reset;
reset();requestAnimationFrame(tick);
</script></body></html>"""
