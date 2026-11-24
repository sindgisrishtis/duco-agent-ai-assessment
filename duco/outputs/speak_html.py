"""In-browser read-aloud player (Web Speech API) - works with no server-side TTS engine and sends nothing over the network."""
from __future__ import annotations

import json
import re

from .tts import speakable

_HTML = r"""<!doctype html><html><head><meta charset="utf-8"><style>
body{font-family:Inter,system-ui,sans-serif;margin:0;color:#0f172a}
.bar{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin:4px 0 10px}
button{border:1px solid #cbd5e1;background:#fff;border-radius:8px;padding:7px 14px;font-size:14px;cursor:pointer}
button.p{background:#2563eb;color:#fff;border-color:#2563eb}button:disabled{opacity:.5;cursor:not-allowed}
select,input{font-size:13px}label{font-size:13px;color:#475569}
#t{line-height:1.7;font-size:15px;background:#f8fafc;border:1px solid #e2e8f0;border-radius:10px;padding:12px 14px}
.s{padding:1px 2px;border-radius:4px}.s.on{background:#fde68a}#msg{color:#b45309;font-size:13px;margin:6px 0}
</style></head><body>
<div class="bar"><button class="p" id="play">▶ Listen</button><button id="pause">⏸ Pause</button><button id="stop">⏹ Stop</button>
<label>Voice <select id="voice"></select></label><label>Speed <input id="rate" type="range" min="0.7" max="1.3" step="0.05" value="0.95"></label></div>
<div id="msg"></div><div id="t"></div>
<script>
const S=__SENT__,SP=__SPOKEN__;const t=document.getElementById("t"),msg=document.getElementById("msg"),vs=document.getElementById("voice");
t.innerHTML=S.map((x,i)=>`<span class="s" id="s${i}">${x.replace(/</g,"&lt;")} </span>`).join("");
const ok="speechSynthesis" in window&&"SpeechSynthesisUtterance" in window;
if(!ok){msg.textContent="This browser cannot read text aloud. You can still read the summary below.";document.querySelectorAll("button").forEach(b=>b.disabled=true)}
let voices=[],i=0,playing=false;
function load(){voices=speechSynthesis.getVoices().filter(v=>/^en/i.test(v.lang));voices.sort((a,b)=>(/IN/i.test(b.lang)-/IN/i.test(a.lang))||a.name.localeCompare(b.name));
vs.innerHTML=voices.map((v,k)=>`<option value="${k}">${v.name} (${v.lang})</option>`).join("");if(ok&&!voices.length)msg.textContent="No English voice found on this device - install one in your OS speech settings."}
if(ok){load();speechSynthesis.onvoiceschanged=load}
function mark(k){document.querySelectorAll(".s").forEach(e=>e.classList.remove("on"));const e=document.getElementById("s"+k);if(e)e.classList.add("on")}
function say(){if(!playing||i>=SP.length){playing=false;mark(-1);return}
const u=new SpeechSynthesisUtterance(SP[i]);const v=voices[+vs.value];if(v){u.voice=v;u.lang=v.lang}u.rate=+document.getElementById("rate").value;
u.onstart=()=>mark(i);u.onend=()=>{i++;say()};u.onerror=()=>{playing=false};speechSynthesis.speak(u)}
document.getElementById("play").onclick=()=>{if(speechSynthesis.paused){speechSynthesis.resume();return}speechSynthesis.cancel();i=0;playing=true;say()};
document.getElementById("pause").onclick=()=>{speechSynthesis.paused?speechSynthesis.resume():speechSynthesis.pause()};
document.getElementById("stop").onclick=()=>{playing=false;speechSynthesis.cancel();mark(-1)};
</script></body></html>"""


def sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+|\n+", text)
    return [p.strip() for p in parts if p.strip()]


def render(script: str) -> str:
    shown = sentences(script)
    spoken = [speakable(s) for s in shown]
    return _HTML.replace("__SENT__", json.dumps(shown)).replace("__SPOKEN__", json.dumps(spoken))
