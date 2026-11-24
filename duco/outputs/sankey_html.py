"""Interactive cost-flow (Sankey) as a self-contained HTML/SVG/JS snippet - no external libraries or network.

`sankey_data(facts)` turns the optimisation result into a plain dict; `render_html(data)` returns the page that the
Streamlit dashboard embeds (st.components.v1.html) and that can also be saved as cost_flow_interactive.html.
Interaction: hover a ribbon -> tooltip with amount, role and share of the bill; hover/click a node -> highlights all its flows.
"""
from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

from ..cob import inr

COLORS = {"primary": "#2563eb", "secondary": "#0d9488", "you": "#f97316"}
WHO = {"SX": ("Aarav", "ACL surgery"), "PT": ("Priya", "physiotherapy")}


def sankey_data(facts: dict) -> dict:
    best = facts["optimization"]["best"]
    ins = {k: p["policy"]["insurer"] for k, p in facts["plans"].items()}
    results = sorted(best.claims, key=lambda r: 0 if r.claim.id == "SX" else 1)
    left = [{"id": f"bill_{r.claim.id}", "label": f"{WHO[r.claim.id][0]} - {WHO[r.claim.id][1]}",
             "sub": f"billed {inr(r.claim.billed)}", "value": float(r.claim.billed)} for r in results]
    keys = sorted(ins, key=lambda k: -sum(1 for r in results if r.primary.plan == k)) + ["YOU"]
    links = []
    for r in results:
        who, what = WHO[r.claim.id]
        bill = float(r.claim.billed)
        for leg, role in ((r.primary, "primary"), (r.secondary, "secondary")):
            if leg.paid > 0:
                links.append({"src": f"bill_{r.claim.id}", "tgt": leg.plan, "value": float(leg.paid), "role": role,
                              "tip": f"{ins[leg.plan]} pays {inr(leg.paid)} of {who}'s {what} bill as the {role} insurer "
                                     f"({float(leg.paid) / bill:.0%} of the bill)"})
        links.append({"src": f"bill_{r.claim.id}", "tgt": "YOU", "value": float(r.patient_oop), "role": "you",
                      "tip": f"You pay {inr(r.patient_oop)} for {who}'s {what} ({float(r.patient_oop) / bill:.0%} of the bill)"})
    right = []
    for k in keys:
        tot = sum(l["value"] for l in links if l["tgt"] == k)
        right.append({"id": k, "label": "You pay (out-of-pocket)" if k == "YOU" else ins[k],
                      "sub": inr(Decimal(str(round(tot, 2)))), "value": tot, "you": k == "YOU"})
    return {"left": left, "right": right, "links": [l for l in links if l["value"] > 0], "colors": COLORS,
            "headline": {"billed": inr(best.total_billed), "insurers": inr(best.total_billed - best.total_oop), "you": inr(best.total_oop)}}


_HTML = r"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<style>
:root{--ink:#0f172a;--mute:#64748b;--bg:#ffffff;--card:#f8fafc;--line:#e2e8f0}
*{box-sizing:border-box}body{margin:0;font-family:Inter,system-ui,-apple-system,Segoe UI,Roboto,sans-serif;color:var(--ink);background:var(--bg)}
.head{display:flex;gap:12px;flex-wrap:wrap;padding:6px 4px 10px}
.kpi{flex:1;min-width:150px;background:var(--card);border:1px solid var(--line);border-radius:12px;padding:10px 14px}
.kpi small{display:block;color:var(--mute);font-size:12px}.kpi b{font-size:20px}.kpi.you b{color:#ea580c}
svg{width:100%;height:auto;display:block}
.link{fill-opacity:.45;transition:fill-opacity .15s;cursor:pointer}.link.dim{fill-opacity:.08}.link.hot{fill-opacity:.8}
.node{cursor:pointer}.lbl{font-size:13px;fill:var(--ink)}.sub{font-size:12px;fill:var(--mute)}
.legend{display:flex;gap:18px;flex-wrap:wrap;padding:4px 6px;font-size:13px;color:var(--mute)}
.legend i{display:inline-block;width:12px;height:12px;border-radius:3px;margin-right:6px;vertical-align:-1px}
#tip{position:fixed;pointer-events:none;background:#0f172a;color:#fff;padding:8px 10px;border-radius:8px;font-size:12.5px;max-width:300px;opacity:0;transition:opacity .1s;z-index:9}
.hint{color:var(--mute);font-size:12px;padding:2px 6px}
</style></head><body>
<div class="head" id="head"></div><div id="tip"></div><svg id="svg" viewBox="0 0 980 470" role="img" aria-label="Cost flow diagram"></svg>
<div class="legend"><span><i style="background:#2563eb"></i>Primary insurer pays first</span><span><i style="background:#0d9488"></i>Secondary insurer pays the balance</span><span><i style="background:#f97316"></i>Your out-of-pocket share</span></div>
<div class="hint">Hover a band for details &middot; click a box to follow its money</div>
<script>
const D=__DATA__;const NS="http://www.w3.org/2000/svg";const svg=document.getElementById("svg"),tip=document.getElementById("tip");
document.getElementById("head").innerHTML=`<div class="kpi"><small>Total bills</small><b>${D.headline.billed}</b></div><div class="kpi"><small>Insurers pay</small><b>${D.headline.insurers}</b></div><div class="kpi you"><small>You pay (estimate)</small><b>${D.headline.you}</b></div>`;
const W=980,H=470,mt=20,mb=20,xL=250,xR=690,bw=16,usable=H-mt-mb;
const total=D.left.reduce((s,n)=>s+n.value,0);const gap=26,scale=(usable-gap*(D.left.length-1))/total;
function el(n,a){const e=document.createElementNS(NS,n);for(const k in a)e.setAttribute(k,a[k]);return e}
let y=mt;const L={};D.left.forEach(n=>{const h=Math.max(n.value*scale,6);L[n.id]={...n,y0:y,h,off:y};y+=h+gap});
const rgap=26,rscale=(usable-rgap*(D.right.length-1))/D.right.reduce((s,n)=>s+n.value,0);y=mt;const R={};
D.right.forEach(n=>{const h=Math.max(n.value*rscale,6);R[n.id]={...n,y0:y,h,off:y};y+=h+rgap});
const order=D.right.map(n=>n.id);const links=[...D.links].sort((a,b)=>(D.left.findIndex(n=>n.id==a.src)-D.left.findIndex(n=>n.id==b.src))||(order.indexOf(a.tgt)-order.indexOf(b.tgt)));
const paths=[];
links.forEach(l=>{const s=L[l.src],t=R[l.tgt];const hs=l.value*scale*(s.h/Math.max(s.value*scale,6)),ht=l.value*rscale*(t.h/Math.max(t.value*rscale,6));
const y0=s.off,y1=t.off;s.off+=hs;t.off+=ht;const x0=xL+bw,x1=xR,xm=(x0+x1)/2;
const d=`M${x0},${y0} C${xm},${y0} ${xm},${y1} ${x1},${y1} L${x1},${y1+ht} C${xm},${y1+ht} ${xm},${y0+hs} ${x0},${y0+hs} Z`;
const p=el("path",{d,fill:D.colors[l.role],class:"link"});p.dataset.src=l.src;p.dataset.tgt=l.tgt;
p.addEventListener("mousemove",e=>{tip.textContent=l.tip;tip.style.opacity=1;tip.style.left=Math.min(e.clientX+14,window.innerWidth-310)+"px";tip.style.top=(e.clientY+14)+"px";hot(p)});
p.addEventListener("mouseleave",()=>{tip.style.opacity=0;reset()});svg.appendChild(p);paths.push(p)});
function hot(p){paths.forEach(q=>q.classList.toggle("dim",q!==p));p.classList.add("hot");p.classList.remove("dim")}
function reset(){paths.forEach(q=>q.classList.remove("dim","hot"))}
function follow(id){paths.forEach(q=>{const on=q.dataset.src==id||q.dataset.tgt==id;q.classList.toggle("dim",!on);q.classList.toggle("hot",on)})}
function node(n,x,right){const g=el("g",{class:"node"});g.appendChild(el("rect",{x,y:n.y0,width:bw,height:n.h,rx:3,fill:n.you?"#ea580c":"#0f172a"}));
const tx=right?x+bw+10:x-10,anchor=right?"start":"end",cy=n.y0+n.h/2;
const a=el("text",{x:tx,y:cy-4,class:"lbl","text-anchor":anchor,"font-weight":"600"});a.textContent=n.label;
const b=el("text",{x:tx,y:cy+14,class:"sub","text-anchor":anchor});b.textContent=n.sub;g.appendChild(a);g.appendChild(b);
g.addEventListener("mouseenter",()=>follow(n.id));g.addEventListener("mouseleave",reset);g.addEventListener("click",()=>follow(n.id));svg.appendChild(g)}
Object.values(L).forEach(n=>node(n,xL,false));Object.values(R).forEach(n=>node(n,xR,true));
</script></body></html>"""


def render_html(data: dict) -> str:
    return _HTML.replace("__DATA__", json.dumps(data))


def write_interactive(facts: dict, out_dir: Path) -> Path:
    p = out_dir / "cost_flow_interactive.html"
    p.write_text(render_html(sankey_data(facts)), encoding="utf-8")
    return p
