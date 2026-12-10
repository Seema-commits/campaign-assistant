"""Admin page content for the campaign assistant: monitoring, quality and token usage.
Shows totals and one row per run, never draft text. Opened at /admin (see admin_view.py)."""
import datetime
import json
import os
from collections import Counter
from pathlib import Path

import streamlit as st

DATA = Path(os.environ.get("CAMPAIGN_DATA_DIR", Path(__file__).parent))
APPROVED = DATA / "approved"
DECISIONS = DATA / "decisions.log"
RUNS = DATA / "runs.log"
SETTINGS = DATA / "admin-settings.json"   # token prices (you fill these in)
FIELDS = ["email_subject", "email_body", "linkedin_post",
          "landing_headline", "landing_subheadline", "cta_text"]


def read_jsonl(path):
    rows = []
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
    return rows


def load_prices():
    try:
        d = json.loads(SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}

    def num(v):
        return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None

    return num(d.get("price_per_million_input_tokens")), num(d.get("price_per_million_output_tokens")), d.get("currency", "USD")


def pct(part, whole):
    return f"{part / whole:.0%}" if whole else "n/a"


def parse_time(s):
    try:
        return datetime.datetime.fromisoformat(str(s))
    except ValueError:
        return None


def in_window(rows, key, cutoff):
    """Keep rows whose time is at or after the cutoff. No cutoff keeps everything."""
    if cutoff is None:
        return rows
    kept = []
    for r in rows:
        t = parse_time(r.get(key))
        if t is not None and t >= cutoff:
            kept.append(r)
    return kept


def first_result(r):
    """'pass', 'fail' or 'unknown' for the first attempt of a run."""
    if "first_fails" in r:
        return "pass" if not r["first_fails"] else "fail"
    if "retried" in r:
        return "fail" if r["retried"] else "pass"
    return "unknown"


def runs_table(runs, limit=200):
    def dash(v, fmt="{:,}"):
        return "–" if v is None else fmt.format(v)

    rows = []
    for r in reversed(runs[-limit:]):
        u = r.get("usage") or {}
        brief = r.get("brief", {})
        seconds = u["latency_ms"] / 1000 if u.get("latency_ms") is not None else None
        rows.append({
            "Time": str(r.get("time", ""))[:16].replace("T", " "),
            "Product": brief.get("product", ""),
            "Tone": brief.get("tone", ""),
            "First try": first_result(r),
            "Final result": "passed" if not r.get("fails") else "failed",
            "Claude calls": dash(u.get("calls")),
            "Input tokens": dash(u.get("input_tokens")),
            "Output tokens": dash(u.get("output_tokens")),
            "Total tokens": dash((u.get("input_tokens", 0) + u.get("output_tokens", 0)) if u else None),
            "Seconds": dash(seconds, "{:.1f}"),
        })
    return rows


def tab_monitoring(runs, decisions, approved):
    generated = len(runs)
    with_stats = [x for x in approved if x.get("edit_stats")]
    without_edit = sum(1 for x in with_stats if x["edit_stats"].get("fields_changed", 0) == 0)
    with_edit = len(with_stats) - without_edit
    unknown_edit = len(approved) - len(with_stats)          # approved before edit tracking existed
    rejected = sum(1 for x in decisions if x.get("decision") == "rejected")
    no_decision = max(generated - len(approved) - rejected, 0)
    with st.container(border=True, key="card_admin_runs"):
        st.markdown("##### Success measures")
        labels = [("Drafts generated", generated), ("Approved without editing", without_edit),
                  ("Approved with editing", with_edit)]
        if unknown_edit:
            labels.append(("Approved, editing not tracked", unknown_edit))
        labels += [("Rejected", rejected), ("No decision yet", no_decision)]
        for col, (label, value) in zip(st.columns(len(labels)), labels):
            col.metric(label, value)
        parts = [f"{without_edit} approved without editing", f"{with_edit} approved with editing"]
        if unknown_edit:
            parts.append(f"{unknown_edit} approved (editing not tracked)")
        parts += [f"{rejected} rejected", f"{no_decision} with no decision yet"]
        st.caption(f"{generated} generated = " + " + ".join(parts) + ". "
                   "'No decision yet' means the draft was not approved or rejected: it is still being reviewed, was replaced by a new "
                   f"generation, or was abandoned. {pct(without_edit, generated)} of generated drafts were approved without any editing.")
    with st.container(border=True, key="card_admin_table"):
        st.markdown("##### Recent runs (newest first)")
        if runs:
            st.dataframe(runs_table(runs), hide_index=True)
            st.caption("One row per generation. A dash means the run was made before token logging was added.")
        else:
            st.info("No runs logged yet.")
    usage_runs = [r["usage"] for r in runs if r.get("usage")]
    usage_all = usage_runs + [x["usage"] for x in decisions if x.get("usage")]
    with st.container(border=True, key="card_admin_total_tokens"):
        if usage_all:
            total = sum(u.get("input_tokens", 0) + u.get("output_tokens", 0) for u in usage_all)
            per_draft = sum(u.get("input_tokens", 0) + u.get("output_tokens", 0) for u in usage_runs) / (len(usage_runs) or 1)
            started = next((str(r.get("time", ""))[:16].replace("T", " ") for r in runs if r.get("usage")), "")
            pin, pout, cur = load_prices()
            tin = sum(u.get("input_tokens", 0) for u in usage_all)
            tout = sum(u.get("output_tokens", 0) for u in usage_all)
            has_cost = pin is not None and pout is not None
            cols = st.columns(3 if has_cost else 2)
            cols[0].metric("Total tokens consumed", f"{total:,}")
            cols[1].metric("Average tokens per draft", f"{per_draft:,.0f}")
            if has_cost:
                cols[2].metric(f"Estimated cost ({cur})", f"{tin / 1e6 * pin + tout / 1e6 * pout:,.4f}")
            st.caption(f"Counted from {started} (when token logging started in this period), across "
                       f"{sum(u.get('calls', 1) for u in usage_all)} Claude calls. Input and output per draft are in the table above.")
            if not has_cost:
                st.caption("To see cost, put the token prices from the official pricing page into admin-settings.json "
                           "(price_per_million_input_tokens and price_per_million_output_tokens).")
        else:
            st.metric("Total tokens consumed", "n/a")
            st.caption("No token data yet. New runs record it automatically.")


def tab_quality(runs, decisions, approved):
    with st.container(border=True, key="card_admin_checks"):
        st.markdown("##### Automatic checks")
        known = [r for r in runs if first_result(r) != "unknown"]
        first_pass = sum(1 for r in known if first_result(r) == "pass")
        final_pass = sum(1 for r in runs if not r.get("fails"))
        q1, q2, q3 = st.columns(3)
        q1.metric("Pass first time", pct(first_pass, len(known)))
        q2.metric("Pass after retry", pct(final_pass, len(runs)))
        q3.metric("Needed a retry", pct(len(known) - first_pass, len(known)))
        st.caption(f"First-time figures use {len(known)} of {len(runs)} runs; older runs without the data are left out. "
                   "'Pass after retry' is the final result a reviewer sees.")
    with st.container(border=True, key="card_admin_quality"):
        st.markdown("##### Checks that fail on the first attempt")
        names = Counter(str(x).split(" (")[0] for r in runs for x in r.get("first_fails", []))
        if names:
            st.table([{"Check": n, "Times": t} for n, t in names.most_common()])
        else:
            st.caption("No first-attempt failures recorded yet.")
    with st.container(border=True, key="card_admin_decisions"):
        st.markdown("##### Review and decisions")
        counts = Counter(x.get("decision") for x in decisions)
        d1, d2, d3, d4 = st.columns(4)
        d1.metric("Approved", counts.get("approved", 0))
        d2.metric("Changes requested", counts.get("changes_requested", 0))
        d3.metric("Rejected", counts.get("rejected", 0))
        d4.metric("Loaded to marketing tool", counts.get("loaded_to_marketing_tool", 0))
        with_stats = [x for x in approved if x.get("edit_stats")]
        if with_stats:
            avg = lambda xs: sum(xs) / len(xs)
            e1, e2, e3, e4 = st.columns(4)
            e1.metric("Draft kept as written", f"{avg([x['edit_stats']['similarity'] for x in with_stats]):.0%}")
            e2.metric("Fields edited (average)", f"{avg([x['edit_stats']['fields_changed'] for x in with_stats]):.1f} of {len(FIELDS)}")
            e3.metric("Time to decision (average)", f"{avg([x.get('seconds_to_decision', 0) for x in with_stats]) / 60:.1f} min")
            e4.metric("Approved despite a failed check",
                      sum(1 for x in approved if any(not c["passed"] for c in x.get("checks", []))))
            edited_counts = Counter(f for x in with_stats for f in x["edit_stats"].get("fields_edited", []))
            if edited_counts:
                st.markdown("**Fields edited most**")
                st.table([{"Field": k, "Drafts where it was edited": v, "Out of": len(with_stats)}
                          for k, v in edited_counts.most_common()])
            st.caption(f"Edit and timing figures use {len(with_stats)} of {len(approved)} approved drafts "
                       "(only drafts approved after this logging was added). 'Draft kept as written' is how similar "
                       "the final text is to Claude's draft.")
        else:
            st.caption("No edit statistics yet. They are recorded when a draft is approved.")


def page_admin():
    runs_all = read_jsonl(RUNS)
    decisions_all = read_jsonl(DECISIONS)
    approved_all = []
    if APPROVED.exists():
        for f in APPROVED.glob("*.json"):
            try:
                d = json.loads(f.read_text(encoding="utf-8"))
            except ValueError:
                continue
            if d.get("status") == "approved":
                approved_all.append(d)

    first_usage = next((parse_time(r["time"]) for r in runs_all if r.get("usage")), None)
    choice = st.radio("Show data", ["Since token logging started", "Since a date and time", "All logged data"],
                      horizontal=True)
    cutoff = None
    if choice == "Since token logging started":
        cutoff = first_usage
    elif choice == "Since a date and time":
        c1, c2 = st.columns(2)
        day = c1.date_input("From date", value=datetime.date.today())
        at_time = c2.time_input("From time", value=datetime.time(0, 0))
        cutoff = datetime.datetime.combine(day, at_time)
    runs = in_window(runs_all, "time", cutoff)
    decisions = in_window(decisions_all, "time", cutoff)
    approved = in_window(approved_all, "approved_at", cutoff)
    if cutoff is None and choice == "Since token logging started":
        st.caption("No token data yet, so all logged data is shown.")
    elif cutoff is not None:
        st.caption(f"Showing {len(runs)} of {len(runs_all)} runs since {cutoff:%Y-%m-%d %H:%M}. "
                   "Nothing is deleted; this only changes what is shown.")

    monitoring, quality = st.tabs(["Monitoring", "Quality"])
    with monitoring:
        tab_monitoring(runs, decisions, approved)
    with quality:
        tab_quality(runs, decisions, approved)
    with st.expander("How these figures are calculated"):
        lines = [
            "- **Drafts generated:** one per generation in `runs.log` in the period shown. A retry inside a generation is not a new draft.",
            "- **Approved without editing / with editing:** approved drafts where none, or at least one, of the 6 fields (email subject, email body, "
            "LinkedIn post, headline, subheadline, button text) changed from Claude's draft. Counted only for drafts approved after edit tracking was added.",
            "- **Rejected:** rejected decisions in `decisions.log`. **No decision yet:** generated drafts that were neither approved nor rejected "
            "(still being reviewed, replaced by a new generation, or abandoned). The figures add up: generated = without editing + with editing + rejected + no decision.",
            "- **Total tokens consumed:** input plus output tokens of every Claude call in the period, including Request-changes calls. "
            "Counting starts at the first run with token data. **Average tokens per draft:** the same for generations only, divided by their number. "
            "**Estimated cost** appears when the two prices are filled in in `admin-settings.json`.",
            "- **Pass first time / after retry:** whether the 9 automatic checks passed on the first attempt, and at the end after the one retry.",
            "- **Edits** are compared once, when Approve is clicked, against Claude's original draft. Typing and undoing counts as no edit.",
            "- The full explanation is in `admin-guide.md` in the campaign folder.",
        ]
        st.markdown(chr(10).join(lines))
