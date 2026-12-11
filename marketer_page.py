import datetime
import difflib
import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

import streamlit as st
from campaign import (run, generate_with_usage, check, BRIEFS, MORE_BRIEFS,
                      ALL_ASSETS, normalize_assets, keys_for)

ASSET_LABELS = {"email": "Email", "linkedin": "LinkedIn post", "website": "Website (landing page)"}

SAMPLES = BRIEFS + MORE_BRIEFS   # the menu of sample briefs

# Where the app saves and reads its files. Defaults to this folder.
DATA = Path(os.environ.get("CAMPAIGN_DATA_DIR", Path(__file__).parent))
APPROVED = DATA / "approved"
DECISIONS = DATA / "decisions.log"
RUNS = DATA / "runs.log"

# The n8n workflow that adds approved drafts to HubSpot. n8n runs on this computer.
# The workflow is published in n8n, so the production address ("webhook") is used.
# To test an unpublished workflow, use ".../webhook-test/campaign-approved" and click
# "Execute workflow" in n8n first.
N8N_WEBHOOK_URL = os.environ.get("N8N_WEBHOOK_URL", "http://localhost:5678/webhook/campaign-approved")
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
# Optional: ONE named remote n8n host (for example your n8n Cloud address), set as a setting, never a typed-in
# address. A remote host also needs https and a shared secret, so only this app can call the webhook.
N8N_ALLOWED_HOSTS = {h.strip().lower() for h in os.environ.get("N8N_ALLOWED_HOSTS", "").split(",") if h.strip()}
N8N_WEBHOOK_SECRET = os.environ.get("N8N_WEBHOOK_SECRET", "")
N8N_SECRET_HEADER = "X-Campaign-Secret"

FIELDS = ["email_subject", "email_body", "linkedin_post",
          "landing_headline", "landing_subheadline", "cta_text"]
STEPS = ["Brief", "Review drafts", "Approved drafts"]


st.markdown(
    """
    <style>
    .stApp { background: linear-gradient(135deg, #f1faf7 0%, #fafdfc 50%, #f1f7fc 100%); }
    header[data-testid="stHeader"], header { background: transparent !important; }
    [data-testid="stSidebarHeader"] { height: 0; padding: 0; }
    [data-testid="stSidebarUserContent"] { padding-top: 2rem; }
    /* one big white panel around the whole right side, with a visible end */
    .block-container {
        background: #ffffff; border: 1px solid #e3efeb; border-radius: 26px;
        padding: 2rem 2.5rem 2.5rem; margin: 1rem auto 2rem; max-width: 1280px;
        box-shadow: 0 2px 14px rgba(15, 118, 110, 0.06);
    }
    h1 { font-size: 1.75rem !important; }
    [data-testid="stSidebar"] h2 { font-size: 1.35rem !important; }
    h1, [data-testid="stSidebar"] h2 { margin-top: 0 !important; padding-top: 0 !important; }
    /* cards inside the panel */
    [class*="st-key-card"], [data-testid="stForm"] {
        background: #f9fcfb; border: 1px solid #e1eeea !important;
        border-radius: 20px !important; padding: 1.1rem 1.4rem;
    }
    /* editing boxes for the drafts: white background */
    [class*="st-key-card_drafts"] textarea,
    [class*="st-key-card_drafts"] input,
    [class*="st-key-card_drafts"] [data-baseweb="textarea"],
    [class*="st-key-card_drafts"] [data-baseweb="base-input"],
    [class*="st-key-card_drafts"] [data-baseweb="input"] {
        background-color: #ffffff !important;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

ss = st.session_state
for key, default in [("step", 1), ("view", "wizard"), ("prefill", {}), ("result", None),
                     ("edited", {}), ("message", None), ("approved", None), ("approved_file", ""),
                     ("loaded", False), ("loaded_info", {}), ("gid", 0)]:
    ss.setdefault(key, default)


# ---------- helpers ----------
def now():
    return datetime.datetime.now().isoformat(timespec="seconds")


def reset_wizard():
    ss.step = 1
    ss.result = None
    ss.edited = {}
    ss.approved = None
    ss.loaded = False
    ss.loaded_info = {}
    ss.gid += 1


def failed_list(results):
    return [f"{n} ({d})" if d else n for n, ok, d in results if not ok]


def log_decision(decision, brief, output, reviewer, note, extra=None):
    record = {"time": now(), "decision": decision, "by": reviewer,
              "note": note, "brief": brief, "output": output}
    if extra:
        record.update(extra)
    with open(DECISIONS, "a", encoding="utf-8") as f:
        f.write(json.dumps(record) + "\n")


def read_runs():
    runs = []
    if RUNS.exists():
        for line in RUNS.read_text(encoding="utf-8").splitlines():
            try:
                runs.append(json.loads(line))
            except ValueError:
                continue
    return runs


def checks_banner(results):
    fails = failed_list(results)
    if fails:
        st.error("Checks failed: " + "; ".join(fails))
    else:
        st.success(f"All {len(results)} checks passed")


def checks_detail(results):
    with st.expander(f"See all {len(results)} checks", expanded=bool(failed_list(results))):
        for name, ok, detail in results:
            st.write(("✅ " if ok else "❌ ") + name + (f" ({detail})" if detail else ""))


def webhook_payload(approved):
    """Flat JSON that the n8n workflow expects."""
    fails = [c for c in approved["checks"] if not c["passed"]]
    checks = "All checks passed" if not fails else \
        "Some checks failed, approved by the reviewer: " + "; ".join(c["name"] for c in fails)
    # The n8n note joins every field, so assets that were not chosen are filled with a clear label.
    output = {k: approved["output"].get(k, "(not requested)") for k in FIELDS}
    return {"product": approved["brief"]["product"], **output,
            "assets": approved.get("assets", list(ALL_ASSETS)),
            "checks": checks, "approved_by": approved.get("approved_by") or "not recorded"}


def find_reference(body):
    """Pick an id out of n8n's reply, if there is one."""
    try:
        data = json.loads(body)
    except ValueError:
        return None
    if isinstance(data, list) and data:
        data = data[0]
    if isinstance(data, dict):
        inner = data.get("engagement")
        if isinstance(inner, dict) and inner.get("id"):
            return str(inner["id"])
        for key in ("id", "engagementId", "objectId"):
            if data.get(key):
                return str(data[key])
    return None


def send_to_marketing_tool(approved):
    """POST the approved drafts to n8n. Sends to this computer, or to the one named host in
    N8N_ALLOWED_HOSTS (https and a shared secret required). Nothing else is allowed."""
    parsed = urlparse(N8N_WEBHOOK_URL)
    host = (parsed.hostname or "").lower()
    headers = {"Content-Type": "application/json"}
    if host not in LOCAL_HOSTS:
        if host not in N8N_ALLOWED_HOSTS:
            return False, ("Sending to the marketing tool works only in the local demo, or to the n8n host "
                           "named in this app's settings. Your approved drafts are saved and shown below."), None
        if parsed.scheme != "https":
            return False, "For safety, a remote n8n address must start with https.", None
        if not N8N_WEBHOOK_SECRET:
            return False, "For safety, a remote n8n address needs the shared secret to be set in the app's settings.", None
        headers[N8N_SECRET_HEADER] = N8N_WEBHOOK_SECRET
    body = json.dumps(webhook_payload(approved)).encode("utf-8")
    req = urllib.request.Request(N8N_WEBHOOK_URL, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=45) as resp:
            reply = resp.read().decode("utf-8", "ignore") if hasattr(resp, "read") else ""
            return True, f"n8n replied {resp.status}", find_reference(reply)
    except urllib.error.HTTPError as e:
        try:
            detail = e.read().decode("utf-8")[:200]
        except Exception:
            detail = ""
        return False, (f"n8n returned an error ({e.code}). Is the workflow listening or published, "
                       f"and is its HubSpot step finished? {detail}"), None
    except Exception as e:
        return False, f"Could not reach n8n. Is n8n running? ({e})", None


def friendly(msg, assets=None):
    """Plain-English version of the progress messages from campaign.run()."""
    if msg.startswith("Drafting"):
        names = {"email": "email", "linkedin": "LinkedIn post", "website": "landing page copy"}
        parts = [names[a] for a in normalize_assets(assets)]
        text = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]
        return f"Reading your brief and writing the {text}"
    if msg.startswith("Running automated checks"):
        return "Checking the drafts against the automatic rules"
    if msg.startswith("Retrying"):
        return "A rule was not met, so the AI is rewriting once to fix it"
    return msg


def show_brief(brief, expanded=False):
    """Show the brief that was given to Claude, so the reviewer can compare it with the drafts."""
    with st.expander("Brief given to Claude", expanded=expanded):
        st.markdown(
            f"**Product:** {brief['product']}  \n"
            f"**Audience:** {brief['audience']}  \n"
            f"**Goal:** {brief['goal']}  \n"
            f"**Key message:** {brief.get('key_message') or '(none given)'}  \n"
            f"**Tone:** {brief['tone']}"
        )


def compose_email(subject, body):
    """The email box shows the subject on the first line, then the body."""
    return f"Subject: {subject}\n\n{body}"


def parse_email(text, fallback_subject):
    """Split the email box back into (subject, body, ok). ok is False if the first line
    does not start with 'Subject:'; the old subject is then kept."""
    lines = text.split("\n")
    m = re.match(r"(?i)^subject:\s*(.*)$", lines[0].strip()) if lines else None
    if not m:
        return fallback_subject, text, False
    return m.group(1).strip(), "\n".join(lines[1:]).lstrip("\n"), True


def step_note(i):
    if i == 1 and ss.result:
        return ss.result["brief"]["product"]
    if i == 2 and ss.step > 2:
        return "Reviewed and approved"
    if i == 3 and ss.approved:
        return "Loaded" if ss.loaded else "Ready to load"
    return ""


# ---------- sidebar ----------
with st.sidebar:
    st.header("Campaign assistant")
    done_count = (ss.step - 1) + (1 if ss.loaded else 0)
    st.progress(done_count / len(STEPS), text=f"Step {ss.step} of {len(STEPS)}")
    for i, name in enumerate(STEPS, 1):
        if i < ss.step or (i == 3 and ss.loaded):
            st.markdown(f":green[✅ {i}. {name}]")
        elif i == ss.step:
            st.markdown(f"**▶ {i}. {name}**")
        else:
            st.markdown(f":gray[🔒 {i}. {name}]")
        note = step_note(i)
        if note:
            st.caption(note)
    st.divider()
    if st.button("Past briefs"):
        ss.view = "past"
        st.rerun()
    if st.button("Start a new brief"):
        reset_wizard()
        ss.view = "wizard"
        st.rerun()

st.title(":material/auto_awesome: Campaign Content Assistant")
st.caption("Brief → Claude drafts in house style → automated checks → human review → load into marketing tool")

if ss.message:
    kind, text = ss.message
    getattr(st, kind)(text)
    ss.message = None


# ---------- past briefs ----------
def page_past():
    st.subheader("Past briefs")
    with st.container(border=True, key="card_past"):
        groups = {}
        for r in read_runs():
            product = r.get("brief", {}).get("product", "(unknown)")
            g = groups.setdefault(product, {"runs": 0, "last": r})
            g["runs"] += 1
            g["last"] = r
        if not groups:
            st.info("No earlier runs found.")
        else:
            head = st.columns([3, 4, 2, 1, 3, 2])
            for col, label in zip(head, ["Product", "Audience", "Tone", "Runs", "Last result", ""]):
                col.markdown(f"**{label}**")
            for i, (product, g) in enumerate(groups.items()):
                r = g["last"]
                b = r.get("brief", {})
                fails = r.get("fails", [])
                result = "All checks passed" if not fails else f"{len(fails)} check(s) failed"
                if r.get("retried"):
                    result += " (after retry)"
                cols = st.columns([3, 4, 2, 1, 3, 2])
                cols[0].write(product)
                cols[1].write(b.get("audience", ""))
                cols[2].write(b.get("tone", ""))
                cols[3].write(g["runs"])
                cols[4].write(result)
                if cols[5].button("Use this brief", key=f"use_{i}"):
                    reset_wizard()
                    ss.prefill = b
                    ss.view = "wizard"
                    ss.message = ("info", f"Brief for {product} loaded. Change anything, then generate.")
                    st.rerun()

    st.subheader("Approved drafts")
    with st.container(border=True, key="card_approved_list"):
        files = sorted(APPROVED.glob("*.json"), reverse=True) if APPROVED.exists() else []
        shown = 0
        for f in files:
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
            except ValueError:
                continue
            if data.get("status") != "approved":
                continue
            shown += 1
            label = (f"{data.get('brief', {}).get('product', f.stem)} · "
                     f"{data.get('approved_at', '')}")
            with st.expander(label):
                st.json(data)
        if not shown:
            st.caption("Nothing approved yet.")

    if st.button("← Back"):
        ss.view = "wizard"
        st.rerun()


# ---------- step 1: brief ----------
def step_brief():
    names = ["Load a sample brief (optional)"] + [b["product"] for b in SAMPLES]
    head, pick_col = st.columns([3, 2])
    head.subheader("1. Brief")
    pick = pick_col.selectbox("Load a sample brief", names, label_visibility="collapsed")
    s = next((b for b in SAMPLES if b["product"] == pick), None) or ss.prefill or {}
    progress_slot = st.container()   # the "AI is writing for you" box appears here, above the form

    with st.form("brief"):
        c1, c2 = st.columns(2)
        product = c1.text_input("Product name *", s.get("product", ""))
        audience = c2.text_input("Target audience *", s.get("audience", ""))
        c3, c4 = st.columns(2)
        goal = c3.text_input("Campaign goal *", s.get("goal", ""))
        tones = ["Professional", "Friendly", "Bold"]
        tone_default = tones.index(s["tone"]) if s.get("tone") in tones else 0
        tone = c4.selectbox("Tone", tones, tone_default)
        key_message = st.text_area("Key message (optional)", s.get("key_message", ""), height=68)
        st.markdown("**What should the AI write?** (pick at least one)")
        ac1, ac2, ac3 = st.columns(3)
        want = {"email": ac1.checkbox(ASSET_LABELS["email"], value=True),
                "linkedin": ac2.checkbox(ASSET_LABELS["linkedin"], value=True),
                "website": ac3.checkbox(ASSET_LABELS["website"], value=True)}
        go = st.form_submit_button("Write with AI", type="primary", icon=":material/auto_awesome:")

    if go:
        if not (product and audience and goal):
            st.error("Product, audience and goal are required.")
            return
        assets = [a for a in ALL_ASSETS if want[a]]
        if not assets:
            st.error("Pick at least one: Email, LinkedIn post or Website.")
            return
        brief = {"product": product, "audience": audience, "goal": goal,
                 "key_message": key_message, "tone": tone}
        started = time.perf_counter()
        with progress_slot, st.status("AI is writing for you...", expanded=True) as status:
            def log(msg):
                st.write(f"{time.perf_counter() - started:5.1f} s   {friendly(msg, assets)}")
            try:
                out, fails, retried = run(brief, log=log, assets=assets)
            except Exception as e:
                status.update(label="Something went wrong", state="error")
                st.error(f"Could not generate drafts: {e}")
                return
            seconds = time.perf_counter() - started
            status.update(label=f"Done in {seconds:.1f} seconds", state="complete", expanded=False)
        ss.result = {"brief": brief, "out": out, "retried": retried, "assets": assets,
                     "started_at": time.time(), "version": 1, "seconds": seconds}
        ss.edited = {}
        ss.prefill = {}
        ss.gid += 1
        ss.step = 2
        st.rerun()


# ---------- step 2: review drafts and decide ----------
def step_review():
    res = ss.result
    brief, out, gid = res["brief"], res["out"], ss.gid
    assets = normalize_assets(res.get("assets"))
    keys = keys_for(assets)
    st.subheader("2. Review drafts")
    if res.get("seconds") is not None:
        st.caption(f"AI wrote these drafts in {res['seconds']:.1f} seconds.")
    if res.get("retried"):
        st.info("The AI needed one rewrite to meet the checks.")
    st.caption("Edit anything below. The checks update from your edits. Nothing is sent anywhere.")
    show_brief(brief, expanded=True)
    warn_slot = st.container()
    banner = st.container()

    def val(k):
        return ss.edited.get(k, str(out.get(k, "")))

    edited = {}
    with st.container(border=True, key="card_drafts"):
        cols = st.columns(len(assets))
        for col, asset in zip(cols, assets):
            with col:
                if asset == "email":
                    st.markdown("##### Email")
                    email_text = st.text_area("Subject and body", compose_email(val("email_subject"), val("email_body")),
                                              height=520 if len(assets) > 1 else 360, key=f"email_{gid}",
                                              help="First line: Subject: ... then a blank line, then the email body.")
                    subject, body, email_ok = parse_email(email_text, val("email_subject"))
                    if not email_ok:
                        with warn_slot:
                            st.warning("The first line of the email box must start with 'Subject:'. "
                                       "The previous subject was kept, and the whole box is treated as the body.")
                    edited.update({"email_subject": subject, "email_body": body})
                elif asset == "linkedin":
                    st.markdown("##### LinkedIn post")
                    post = st.text_area("Post", val("linkedin_post"),
                                        height=520 if len(assets) > 1 else 360, key=f"post_{gid}")
                    edited["linkedin_post"] = post
                else:
                    st.markdown("##### Website (landing page)")
                    headline = st.text_input("Headline", val("landing_headline"), key=f"headline_{gid}")
                    sub = st.text_area("Subheadline", val("landing_subheadline"), height=200, key=f"sub_{gid}")
                    cta = st.text_input("Button text", val("cta_text"), key=f"cta_{gid}")
                    edited.update({"landing_headline": headline, "landing_subheadline": sub, "cta_text": cta})

    ss.edited = edited
    results = check(brief, edited, assets)
    fails = failed_list(results)
    with banner:
        checks_banner(results)
    with st.container(border=True, key="card_checks"):
        checks_detail(results)

    with st.container(border=True, key="card_decision"):
        st.markdown("##### Your decision")
        reviewer = st.text_input("Your name (optional, saved with the approval)", key="reviewer")
        note = st.text_area("Notes, or what should change (needed for Request changes)",
                            height=80, key=f"note_{gid}")
        override = True
        if fails:
            override = st.checkbox("I have read the failed checks and approve anyway", key=f"ov_{gid}")
        a, b, c = st.columns(3)
        approve = a.button("Approve", type="primary", disabled=not override)
        changes = b.button("Request changes", disabled=not note.strip())
        reject = c.button("Reject")

    back_cols = st.columns([2, 8])
    edit_bottom = back_cols[0].button("Back to brief", key="edit_bottom")
    back_cols[1].caption("Going back to the brief discards these drafts.")

    if edit_bottom:
        generated = {k: str(out.get(k, "")) for k in keys}
        changed = any(edited[k] != generated[k] for k in keys)
        if changed and not ss.get(f"confirm_back_{gid}"):
            ss[f"confirm_back_{gid}"] = True
            with warn_slot:
                st.warning("You have edited the drafts. Going back will discard them. "
                           "Click Back to brief again to confirm.")
        else:
            reset_wizard()
            ss.prefill = dict(brief)
            ss.message = ("info", "Brief loaded. Change anything, then generate. The earlier drafts were discarded.")
            st.rerun()

    if approve:
        APPROVED.mkdir(parents=True, exist_ok=True)
        slug = re.sub(r"[^a-z0-9]+", "-", brief["product"].lower()).strip("-") or "brief"
        path = APPROVED / f"{slug}-{datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f')}.json"
        generated = {k: str(out.get(k, "")) for k in keys}
        similarity = difflib.SequenceMatcher(
            None, " ".join(generated[k] for k in keys), " ".join(edited[k] for k in keys)).ratio()
        payload = {"status": "approved", "approved_by": reviewer.strip(), "approved_at": now(),
                   "assets": assets, "brief": brief, "output": edited,
                   "checks": [{"name": n, "passed": ok, "detail": d} for n, ok, d in results],
                   "version": res.get("version", 1),
                   "seconds_to_decision": int(time.time() - res.get("started_at", time.time())),
                   "edit_stats": {"fields_changed": sum(1 for k in keys if edited[k] != generated[k]),
                                  "fields_edited": [k for k in keys if edited[k] != generated[k]],
                                  "similarity": round(similarity, 3)}}
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        log_decision("approved", brief, edited, reviewer.strip(), note)
        ss.approved = payload
        ss.approved_file = path.name
        ss.step = 3
        st.rerun()

    if changes:
        with st.spinner("AI is revising for you..."):
            try:
                new, new_usage = generate_with_usage(brief, feedback=[f"Reviewer's request: {note.strip()}"],
                                                     assets=assets)
            except Exception as e:
                st.error(f"Could not revise: {e}")
                return
        log_decision("changes_requested", brief, edited, reviewer.strip(), note,
                     extra={"usage": {"calls": 1, **new_usage}})
        ss.result = {"brief": brief, "out": new, "retried": False, "assets": assets,
                     "started_at": res.get("started_at", time.time()),
                     "version": res.get("version", 1) + 1,
                     "seconds": new_usage.get("latency_ms", 0) / 1000}
        ss.edited = {}
        ss.gid += 1
        ss.message = ("info", "The AI revised the drafts using your note. Review them again.")
        st.rerun()

    if reject:
        log_decision("rejected", brief, edited, reviewer.strip(), note)
        reset_wizard()
        ss.message = ("warning", "Rejected. Nothing was saved or sent.")
        st.rerun()


# ---------- step 3: approved drafts ----------
def step_approved():
    approved = ss.approved
    brief, out = approved["brief"], approved["output"]
    loaded = ss.loaded
    st.subheader("3. Approved drafts")

    assets = normalize_assets(approved.get("assets"))
    c1, c2, c3, c4 = st.columns([3, 3, 3, 2])
    has_email = "email" in assets   # the marketing tool takes email drafts
    load = c1.button("Load into marketing tool", type="primary", disabled=loaded or not has_email,
                     help=None if has_email else "The marketing tool takes email drafts. No email was written.")
    c2.button("Post to LinkedIn", disabled=True, help="Not connected yet. Nothing is posted.")
    c3.button("Send to website / Jira", disabled=True, help="Not connected yet. No ticket is created.")
    back = c4.button("Back to review", disabled=loaded)
    st.caption("Only “Load into marketing tool” is connected, and it needs an email draft. "
               "LinkedIn and website / Jira are not connected yet.")

    if back:
        path = APPROVED / ss.approved_file
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            data["status"] = "reopened_for_edits"
            path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        log_decision("reopened_for_edits", brief, out, approved.get("approved_by", ""), "")
        ss.approved = None
        ss.step = 2
        st.rerun()

    if load:
        with st.spinner("Sending to HubSpot through n8n..."):
            ok, msg, ref = send_to_marketing_tool(approved)
        if ok:
            ss.loaded = True
            ss.loaded_info = {"time": now(), "ref": ref, "msg": msg}
            log_decision("loaded_to_marketing_tool", brief, out, approved.get("approved_by", ""), msg)
            st.rerun()
        else:
            st.error(msg)

    if not loaded:
        st.caption(f"Approved and locked. Saved as approved/{ss.approved_file}. Nothing has been sent yet.")
    else:
        info = ss.loaded_info
        with st.container(border=True, key="card_result"):
            if info.get("ref"):
                st.success("Loaded into HubSpot through n8n ✓")
                st.write(f"Loaded at {info['time']}. HubSpot reference: {info['ref']}.")
            else:
                st.warning("n8n finished, but HubSpot returned no reference number. "
                           "Please check the task in HubSpot before relying on this.")
                st.write(f"Sent at {info['time']}.")
            st.caption("Next: a marketer opens HubSpot, reviews the task and sends from there. "
                       "Nothing was sent to customers.")
            passed = sum(1 for c in approved["checks"] if c["passed"])
            by = f" by {approved['approved_by']}" if approved.get("approved_by") else ""
            st.markdown(f"**Trail:** Brief → Checks passed ({passed}/{len(approved['checks'])}) → "
                        f"Approved{by} at {approved['approved_at']} → Loaded at {info['time']}")
            if st.button("Start a new brief", type="primary", key="new_after_load"):
                reset_wizard()
                st.rerun()

    show_brief(brief)

    with st.container(border=True, key="card_final"):
        st.markdown("##### Approved drafts (locked)")
        if "email" in assets:
            st.markdown(f"**Email subject:** {out['email_subject']}")
            st.write(out["email_body"])
        if "linkedin" in assets:
            st.markdown("**LinkedIn post**")
            st.write(out["linkedin_post"])
        if "website" in assets:
            st.markdown(f"**Website (landing page):** {out['landing_headline']} — "
                        f"{out['landing_subheadline']} [{out['cta_text']}]")

    with st.expander("Structured output (JSON, for developers)"):
        st.json({"output": out})   # only the drafts that were chosen, as sent to the marketing tool


# ---------- dispatch ----------
if ss.view == "past":
    page_past()
else:
    if ss.step >= 2 and ss.result is None and ss.approved is None:
        ss.step = 1
    if ss.step == 3 and ss.approved is None:
        ss.step = 2 if ss.result else 1
    if ss.step > 3:
        ss.step = 3
    {1: step_brief, 2: step_review, 3: step_approved}[ss.step]()
