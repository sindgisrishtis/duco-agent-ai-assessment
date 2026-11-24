"""DuCO-Agent dashboard (Streamlit).

Run:  streamlit run app.py
The UI holds no business logic - it drives duco.service.AnalysisSession, which wraps the agent
(planning, tool selection, validation loops, retries, re-planning, human-review checkpoint).
"""
from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

from duco import service as svc
from duco.cob import COB_METHODS, inr

st.set_page_config(page_title="DuCO-Agent | Dual-coverage cost planner", page_icon="🩺", layout="wide")

CSS = """
<style>
.block-container{padding-top:1.4rem;max-width:1250px}
.duco-hero h1{margin:0;font-size:1.9rem}.duco-hero p{color:#475569;margin:.2rem 0 .8rem}
.steps{display:flex;gap:8px;margin:.2rem 0 1rem;flex-wrap:wrap}
.step{padding:6px 14px;border-radius:999px;background:#f1f5f9;color:#64748b;font-size:.85rem;border:1px solid #e2e8f0}
.step.on{background:#2563eb;color:#fff;border-color:#2563eb}.step.done{background:#dcfce7;color:#166534;border-color:#bbf7d0}
.card{border:1px solid #e2e8f0;border-radius:14px;padding:14px 16px;background:#fff;height:100%}
.card small{color:#64748b}.card h4{margin:.1rem 0 .3rem}.card .amt{font-size:1.4rem;font-weight:700}
.card.pri{border-top:4px solid #2563eb}.card.sec{border-top:4px solid #0d9488}.card.you{border-top:4px solid #f97316}
.chip{display:inline-block;padding:2px 10px;border-radius:999px;font-size:.78rem;font-weight:600}
.chip.warn{background:#fef3c7;color:#92400e}.chip.ok{background:#dcfce7;color:#166534}.chip.bad{background:#fee2e2;color:#991b1b}
.footer{color:#64748b;font-size:.8rem;margin-top:2rem;border-top:1px solid #e2e8f0;padding-top:.6rem}
</style>
"""
STAGES = ["1 Upload", "2 Review", "3 Results"]


# --------------------------------------------------------------------------- helpers
def init_state():
    for k, v in {"sess": None, "files": None, "flat": None, "stage": "upload"}.items():
        st.session_state.setdefault(k, v)


def stepper(stage: str):
    idx = {"upload": 0, "review": 1, "complete": 2}[stage]
    chips = "".join(f'<span class="step {"on" if i == idx else "done" if i < idx else ""}">{n}</span>' for i, n in enumerate(STAGES))
    st.markdown(f'<div class="steps">{chips}</div>', unsafe_allow_html=True)


def disclaimer():
    st.warning(svc.DISCLAIMER, icon="⚠️")


def df(rows):
    return pd.DataFrame(rows)


def reset():
    for k in ("sess", "files", "stage"):
        st.session_state[k] = None if k != "stage" else "upload"


def fault_kwargs(mode: str) -> dict:
    return {"No simulated outage": dict(inject_faults=False, fault_failures=0),
            "One timeout, then recovers (agent retries)": dict(inject_faults=True, fault_failures=1),
            "Persistent outage (agent switches to degraded mode)": dict(inject_faults=True, fault_failures=99)}[mode]


# --------------------------------------------------------------------------- sidebar: configurable mock assumptions
def sidebar():
    with st.sidebar:
        st.markdown("### 🩺 DuCO-Agent")
        st.caption("Dual-coverage coordination-of-benefits planner")
        st.error("Mock policy assumptions - edit them below. Not real insurer data.", icon="🧪")
        base = svc.default_config()
        flat = svc.editable_assumptions(base)
        with st.expander("Policy assumptions (mock, configurable)", expanded=False):
            for k, p in flat.items():
                st.markdown(f"**Plan {k} - {p['insurer']}** (policyholder: {p['policyholder']})")
                p["family_deductible"] = st.number_input("Family deductible (₹)", 0, 2_000_000, int(p["family_deductible"]), 1000, key=f"ded_{k}")
                p["deductible_met"] = st.number_input("Deductible already met (₹)", 0, 2_000_000, int(p["deductible_met"]), 1000, key=f"dedmet_{k}")
                p["insurer_coinsurance"] = st.slider("Insurer pays after deductible (%)", 50, 100, int(round(p["insurer_coinsurance"] * 100)), 5, key=f"coi_{k}") / 100
                p["family_oop_max"] = st.number_input("Out-of-pocket maximum (₹)", 0, 5_000_000, int(p["family_oop_max"]), 5000, key=f"oop_{k}")
                p["oop_met"] = st.number_input("Out-of-pocket already used (₹)", 0, 5_000_000, int(p["oop_met"]), 1000, key=f"oopmet_{k}")
                p["sum_insured"] = st.number_input("Sum insured (₹)", 100_000, 50_000_000, int(p["sum_insured"]), 50_000, key=f"si_{k}")
                p["pt_visit_limit"] = st.number_input("PT visits covered per year", 0, 100, int(p["pt_visit_limit"]), 1, key=f"ptl_{k}")
                p["pt_preauth_after_visits"] = st.number_input("PT visits allowed without authorization", 0, 100, int(p["pt_preauth_after_visits"]), 1, key=f"pta_{k}")
                p["cob_method"] = st.selectbox("When this plan pays SECOND, it...", list(COB_METHODS), COB_METHODS.index(p["cob_method"]), key=f"cob_{k}",
                                               format_func=lambda m: {"traditional": "pays the whole remaining balance", "standard": "pays the lesser of normal benefit and balance",
                                                                      "non_duplication": "pays normal benefit minus primary's payment"}[m])
                st.divider()
        cfg = svc.apply_assumptions(base, flat)
        outage = st.selectbox("Simulate insurer API problems", ["One timeout, then recovers (agent retries)", "No simulated outage",
                                                                "Persistent outage (agent switches to degraded mode)"])
        today = st.text_input("Analysis date (demo)", "2026-11-23", help="Deadlines are computed from this date; the sample documents are dated around it.")
        if st.button("Start over"):
            reset()
            st.rerun()
        st.caption("Changes apply to the next analysis.")
    return cfg, today, fault_kwargs(outage)


# --------------------------------------------------------------------------- stage 1: upload
def page_upload(cfg, today, faults):
    st.subheader("Upload your documents")
    st.caption("Four inputs are needed. No documents handy? Use the built-in sample case of Priya & Aarav Sen.")
    c1, c2 = st.columns(2)
    with c1:
        inv = st.file_uploader("PT invoice (scanned image)", type=["png", "jpg", "jpeg"], key="up_inv")
        est = st.file_uploader("Surgeon estimate (image)", type=["png", "jpg", "jpeg"], key="up_est")
    with c2:
        mri = st.file_uploader("MRI report (PDF)", type=["pdf"], key="up_mri")
        qry = st.file_uploader("Your question (text / voice transcript)", type=["txt"], key="up_qry")
    typed = st.text_area("...or type your question", "", placeholder="Which plan pays first? How much will we pay ourselves? Please prepare pre-auth letters.", key="up_typed")
    ev = svc.eval_summary()
    if ev:
        sm = ev["summary"]
        with st.expander(f"System evaluation: {sm['cases_passed']}/{sm['cases']} test cases passed, {sm['checks_passed']}/{sm['checks_total']} checks"):
            st.caption("Synthetic cases with known answers (extraction, order of benefits, to-the-paisa payments, authorizations, outputs, resilience). "
                       "Run `python -m eval.run_eval` to refresh. These measure internal correctness on mock data - not real-world accuracy.")
            st.dataframe(pd.DataFrame([{"Category": c.title(), "Passed": v["passed"], "Total": v["total"], "Rate": f"{v['rate']}%"} for c, v in sm["by_category"].items()]), hide_index=True)
            st.dataframe(pd.DataFrame(ev["rows"]), hide_index=True)
    ready = bool(inv and est and mri and (qry or typed.strip()))
    b1, b2 = st.columns([1, 1])
    use_sample = b1.button("Use sample case", type="primary")
    go = b2.button("Analyze my documents", disabled=not ready)
    files = None
    if use_sample:
        files = svc.sample_files()      # paths, so the mock-data fallback transcripts travel with them
    elif go and ready:
        files = {"invoice": inv.getvalue(), "estimate": est.getvalue(), "mri": mri.getvalue(),
                 "query": qry.getvalue() if qry else typed.strip().encode("utf-8")}
    if files:
        with st.spinner("The agent is planning, reading the documents and validating them..."):
            sess = svc.AnalysisSession(files, cfg, today=today, **faults)
            sess.start()
        st.session_state["sess"], st.session_state["files"] = sess, files
        st.session_state["stage"] = "review" if sess.stage == "review" else "error"
        st.rerun()


# --------------------------------------------------------------------------- stage 2: human-review checkpoint
def page_review(sess: svc.AnalysisSession):
    st.subheader("Check what the agent read")
    st.caption("Human-review checkpoint. Fix anything that looks wrong - the agent will re-plan and recompute every downstream step.")
    pl = sess.review_payload()
    sev = {"error": st.error, "warn": st.warning, "info": st.info}
    if pl["review_items"]:
        with st.container(border=True):
            st.markdown("**Needs your attention**")
            for it in pl["review_items"]:
                sev[it["severity"]](f"**{it['doc'].title()}** - {it['message']}")
    else:
        st.success("Everything was read cleanly and the numbers add up. Please still glance through it.")

    t1, t2, t3, t4 = st.tabs(["🧾 PT invoice", "🏥 Surgeon estimate", "🧲 MRI report", "🔎 How it was read"])
    ui = {}
    with t1:
        i = pl["invoice"]
        a, b, c = st.columns(3)
        patient = a.text_input("Patient", i["patient"], key="inv_pat")
        number = b.text_input("Invoice no.", i["invoice_no"], key="inv_no")
        total = c.number_input("Invoice total (₹)", 0.0, 10_000_000.0, float(i["total"]), 100.0, key="inv_tot")
        lines = st.data_editor(df(i["lines"]), num_rows="dynamic", key="inv_lines", column_config={
            "description": st.column_config.TextColumn("Description"), "qty": st.column_config.NumberColumn("Qty", min_value=0, step=1),
            "rate": st.column_config.NumberColumn("Rate (₹)"), "amount": st.column_config.NumberColumn("Amount (₹)"),
            "cpt_override": st.column_config.SelectboxColumn("Confirm CPT code", options=pl["cpt_choices"], help="Leave blank to let the agent infer it")})
        dates = st.text_area("Dates of service (one per line, YYYY-MM-DD)", "\n".join(i["service_dates"]), key="inv_dates", height=150)
        ui["invoice"] = {"patient": patient, "provider": i["provider"], "invoice_no": number, "total": total, "service_dates": dates.splitlines(),
                         "lines": lines.fillna({"cpt_override": ""}).fillna(0).to_dict("records")}
    with t2:
        e = pl["estimate"]
        a, b, c = st.columns(3)
        pat = a.text_input("Patient", e["patient"], key="est_pat")
        sur = b.text_input("Surgeon", e["surgeon"], key="est_sur")
        lat = c.selectbox("Side", ["right", "left"], ["right", "left"].index(e["laterality"]), key="est_lat")
        dos = st.text_input("Planned date of surgery (YYYY-MM-DD)", e["proposed_dos"], key="est_dos")
        el = st.data_editor(df(e["lines"]), num_rows="dynamic", key="est_lines", column_config={
            "cpt": st.column_config.TextColumn("CPT"), "description": st.column_config.TextColumn("Description"),
            "amount": st.column_config.NumberColumn("Amount (₹)")})
        ui["estimate"] = {"patient": pat, "surgeon": sur, "facility": e["facility"], "laterality": lat, "proposed_dos": dos,
                          "lines": el.fillna("").to_dict("records")}
    with t3:
        m = pl["mri"]
        a, b, c = st.columns(3)
        mp = a.text_input("Patient", m["patient"], key="mri_pat")
        ml = b.selectbox("Knee", ["right", "left"], ["right", "left"].index(m["laterality"]), key="mri_lat")
        sd = c.text_input("Study date", m["study_date"], key="mri_date")
        a, b = st.columns(2)
        acl = a.selectbox("ACL finding", svc.ACL_OPTIONS, svc.ACL_OPTIONS.index(m["acl_status"]), key="mri_acl")
        men = b.selectbox("Meniscus tear", svc.MENISCUS_OPTIONS, svc.MENISCUS_OPTIONS.index(m["meniscus"]), key="mri_men")
        st.text_area("Impression (as read from the report)", "\n".join(m["impression"]), disabled=True, key="mri_imp")
        ui["mri"] = {"patient": mp, "laterality": ml, "study_date": sd, "acl_status": acl, "meniscus": men, "impression": m["impression"]}
    with t4:
        st.markdown("**OCR attempts** (the agent picks a strategy from the image quality and retries with another one if validation fails)")
        rows = [{"Document": d, "Attempt": n, **a} for d, atts in pl["ocr"].items() for n, a in enumerate(atts, 1)]
        st.dataframe(df(rows), hide_index=True)
        v = sess.facts["validation"]
        msgs = [{"Check": k, "Severity": i["severity"], "Message": i["msg"]} for k, lst in v.items() if isinstance(lst, list) for i in lst]
        st.markdown("**Validation results**")
        st.dataframe(df(msgs), hide_index=True)

    c1, c2 = st.columns([1, 1])
    if c1.button("✅ Approve and calculate", type="primary"):
        with st.spinner("Re-planning and calculating..."):
            sess.submit_review(ui)
        st.session_state["stage"] = "complete" if sess.stage == "complete" else "error"
        st.rerun()
    if c2.button("Cancel"):
        reset()
        st.rerun()


# --------------------------------------------------------------------------- stage 3: results
def party_card(kind, title, who, amount, sub):
    st.markdown(f'<div class="card {kind}"><small>{title}</small><h4>{who}</h4><div class="amt">{amount}</div><small>{sub}</small></div>', unsafe_allow_html=True)


def page_results(sess: svc.AnalysisSession, cfg, today, faults):
    h = sess.headline()
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Total bills", inr(h["billed"]))
    m2.metric("Insurers pay (estimate)", inr(h["insurers"]))
    m3.metric("You pay (estimate)", inr(h["oop"]))
    m4.metric("Self-check", "All checks passed" if h["audit_ok"] else "Needs review")
    for w in sess.warnings():
        st.warning(w)
    tabs = st.tabs(["📋 Summary", "⚖️ Who pays first", "💰 Cost breakdown", "📨 Authorizations & letters", "🌊 Cost flow", "🧠 Agent trace", "📚 Codes & assumptions"])
    cob = sess.cob_rows()

    with tabs[0]:
        st.markdown("#### In plain words")
        for r in cob:
            st.markdown(f"- **{r['claim']}:** {r['primary']} pays first, then {r['secondary']}. You pay about **{r['you_pay']}**.")
        st.markdown(f"- **Together** your bills are {inr(h['billed'])}; insurers are expected to pay {inr(h['insurers'])}; you pay about **{inr(h['oop'])}**.")
        st.markdown("#### What to do next")
        for a in sess.preauth_rows():
            when = f" (by {a['deadline']})" if a["deadline"] else ""
            st.checkbox(f"Send the {a['requirement'].lower()} letter to {a['insurer']} for {a['for']}{when}", key=f"todo_{a['insurer']}_{a['for']}")
        st.checkbox("Ask each insurer to confirm in writing how it pays when it is the SECOND insurer", key="todo_cob")
        st.checkbox("Ask the surgeon to fill in the highlighted clinical details in the letters and sign them", key="todo_sign")
        st.checkbox("Keep every bill and payment letter - send the first insurer's payment letter to the second insurer", key="todo_keep")
        disclaimer()
        with st.expander("🔊 Audio briefing - listen to this summary", expanded=True):
            au = sess.audio_info()
            if au.get("path"):
                st.audio(au["path"])
                st.caption(f"Recorded offline with '{au['engine']}' (voice: {au.get('voice')}), about {au.get('duration_s')} s. Nothing was sent over the network.")
                st.download_button("⬇ Download audio", Path(au["path"]).read_bytes(), file_name=Path(au["path"]).name,
                                   mime="audio/wav" if au["path"].endswith(".wav") else "audio/mpeg", key="dl_audio")
            else:
                st.info("No offline speech engine was found on this computer, so use the player below (your browser reads the text aloud). "
                        "On a Mac the built-in `say` is used automatically; on Linux install `espeak-ng`.")
            components.html(sess.speak_html(), height=360, scrolling=True)
            with st.expander("Read the script"):
                st.write(au["script"])

    with tabs[1]:
        for r in cob:
            st.markdown(f"##### {r['claim']}")
            a, b, c = st.columns(3)
            with a: party_card("pri", "PAYS FIRST (primary)", r["primary"], r["primary_pays"], "after its deductible and co-insurance")
            with b: party_card("sec", "PAYS SECOND (secondary)", r["secondary"], r["secondary_pays"], "per its coordination-of-benefits clause")
            with c: party_card("you", "YOU PAY", "Out-of-pocket", r["you_pay"], "what is left after both insurers")
            st.info(r["why"])
            with st.expander("Rules checked, in order"):
                st.dataframe(df([{"Rule": t["rule"], "Applies": t["applicable"], "Detail": (", ".join(f"Plan {k}: {v}" for k, v in t["detail"].items()) if isinstance(t["detail"], dict) else t["detail"])} for t in r["trace"]]), hide_index=True)
        st.caption("In India, coordination of benefits is mostly contractual. The order of benefits here follows the NAIC-style rule chain requested in the brief - check each policy's 'other insurance' clause.")

    with tabs[2]:
        disclaimer()
        pick = st.selectbox("Choose a bill", ["SX", "PT"], format_func=lambda c: "Aarav - ACL surgery" if c == "SX" else "Priya - physiotherapy")
        cb = sess.claim_breakdown(pick)
        a, b, c, d = st.columns(4)
        a.metric("Billed", inr(cb["billed"])); b.metric("First insurer pays", inr(cb["primary_paid"]))
        c.metric("Second insurer pays", inr(cb["secondary_paid"])); d.metric("You pay", inr(cb["oop"]))
        st.markdown("**How each number was worked out**")
        st.dataframe(df(cb["rows"]), hide_index=True)
        with st.expander("Bill lines"):
            st.dataframe(df(cb["lines"]), hide_index=True)
        w = sess.what_if_rows()
        st.markdown("#### What if...?")
        c1, c2 = st.columns(2)
        with c1:
            st.markdown("**Order in which the two claims are processed**")
            st.dataframe(df(w["order"]).drop(columns="value"), hide_index=True)
            st.markdown("**If an authorization is missed (worst case)**")
            st.dataframe(df(w["risks"]).drop(columns="value"), hide_index=True)
        with c2:
            st.markdown("**How the second insurer's rule changes your cost**")
            st.dataframe(df(w["cob_clause"]).drop(columns="value"), hide_index=True)
            chart = df(w["cob_clause"]).set_index(df(w["cob_clause"]).columns[0])[["value"]].rename(columns={"value": "Your out-of-pocket (₹)"})
            st.bar_chart(chart)

    with tabs[3]:
        st.markdown("#### Authorization status")
        rows = sess.preauth_rows()
        for a in rows:
            ok = a["lead_time_ok"]
            chip = '<span class="chip ok">on time</span>' if ok else '<span class="chip bad">check timing</span>'
            late = f" - {a['days_left']} days left" if a["days_left"] is not None else ""
            st.markdown(f"**{a['insurer']}** · {a['for']} · {a['requirement']} · <span class='chip warn'>{a['status']}</span> {chip}{late}<br><small>{a['note']}</small>", unsafe_allow_html=True)
            st.write("")
        st.markdown("#### Letters")
        st.caption("Highlighted [fields] are facts the documents do not contain (e.g. surgeon's examination findings). The surgeon must complete and sign before sending.")
        for label, path in sess.letters().items():
            st.download_button(f"⬇ {label}", path.read_bytes(), file_name=path.name, mime="application/pdf", key=f"dl_{path.name}")
        st.download_button("⬇ All letters (zip)", sess.letters_zip(), file_name="duco_letters.zip", mime="application/zip", key="dl_zip")

    with tabs[4]:
        st.caption("Hover a band for details; click a box to follow its money.")
        components.html(sess.sankey_html(), height=700, scrolling=False)
        outs = sess.facts["outputs"]
        c1, c2 = st.columns(2)
        c1.download_button("⬇ Diagram (PNG)", outs["cost_flow_png"].read_bytes(), file_name="cost_flow.png", mime="image/png", key="dl_png")
        c2.download_button("⬇ Interactive diagram (HTML)", outs["cost_flow_interactive"].read_bytes(), file_name="cost_flow_interactive.html", mime="text/html", key="dl_html")

    with tabs[5]:
        pv = sess.plan_view()
        st.markdown(f"#### Plan (version {pv['version']})")
        for hline in pv["history"]:
            st.markdown(f"- {hline}")
        c1, c2 = st.columns(2)
        with c1:
            st.markdown("**Plan steps**")
            st.dataframe(df(pv["steps"]), hide_index=True)
        with c2:
            st.markdown("**State transitions**")
            st.dataframe(df(pv["transitions"]), hide_index=True)
        rows = sess.trace_rows()
        kinds = sorted({r["Kind"] for r in rows})
        pick = st.multiselect("Show event types", kinds, kinds, key="trace_kinds")
        st.markdown(f"**Events** ({len(rows)} total) - plan, tool selection, tool calls, validation, retries, re-planning, shared-state changes, human review")
        st.dataframe(df([r for r in rows if r["Kind"] in pick]), hide_index=True)
        st.download_button("⬇ Trace (JSON)", json.dumps(rows, indent=2, default=str), file_name="agent_trace.json", mime="application/json", key="dl_trace")

    with tabs[6]:
        disclaimer()
        cr = sess.coding_rows()
        st.markdown("#### Medical codes the agent inferred (a certified coder should confirm)")
        st.dataframe(df(cr["cpt"]), hide_index=True)
        st.dataframe(df(cr["icd"]), hide_index=True)
        for f in cr["flags"]:
            st.warning(f)
        st.markdown("#### Policy assumptions used in this analysis (mock)")
        flat = svc.editable_assumptions(sess.cfg)
        st.dataframe(df([{"Plan": k, **v} for k, v in flat.items()]), hide_index=True)
        if st.button("Re-run with the assumptions currently set in the sidebar"):
            with st.spinner("Re-running..."):
                new = svc.AnalysisSession(st.session_state["files"], cfg, today=today, **faults)
                new.start()
            st.session_state["sess"] = new
            st.session_state["stage"] = "review" if new.stage == "review" else "error"
            st.rerun()
        st.markdown("#### Self-audit of the arithmetic")
        st.dataframe(df(sess.audit_rows()), hide_index=True)
        st.markdown("#### Known limits")
        for t in ["Plan parameters are mock values you can change in the sidebar; real policies differ (room-rent limits, network discounts, sub-limits, waiting periods).",
                  "Codes come from a small curated lookup, not a licensed code set.",
                  "Document reading uses local OCR; always compare the 'Check what the agent read' step with your originals.",
                  "The agent is rule-based (no LLM): reproducible and offline, but it only knows the rules coded into it."]:
            st.markdown(f"- {t}")


# --------------------------------------------------------------------------- main
def main():
    init_state()
    st.markdown(CSS, unsafe_allow_html=True)
    cfg, today, faults = sidebar()
    st.markdown('<div class="duco-hero"><h1>🩺 DuCO-Agent</h1><p>Two health plans, one family: who pays first, what you pay, and the letters to avoid a rejection.</p></div>', unsafe_allow_html=True)
    stage = st.session_state["stage"] or "upload"
    stepper("upload" if stage == "error" else stage)
    if stage in ("upload", "error"):
        disclaimer()
        if stage == "error":
            st.error(st.session_state["sess"].error if st.session_state["sess"] else "Something went wrong.")
        page_upload(cfg, today, faults)
    elif stage == "review":
        disclaimer()
        page_review(st.session_state["sess"])
    else:
        page_results(st.session_state["sess"], cfg, today, faults)
    st.markdown('<div class="footer">DuCO-Agent is a planning aid built on configurable mock policy assumptions. It does not provide legal, financial or medical advice and is not a coverage determination.</div>', unsafe_allow_html=True)


main()
