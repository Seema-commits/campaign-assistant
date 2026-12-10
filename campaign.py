import json, re, datetime, time, anthropic
from dotenv import load_dotenv
load_dotenv()

SYSTEM = """You write B2B marketing copy from a campaign brief.

Rules:
- Use only facts from the brief. Never invent numbers, prices, durations, features or customer names.
- You may describe logical consequences of the key message for this audience, without numbers.
- Express the key message once per asset, in different words each time. Never copy it word for word.
- One CTA per asset, based on the campaign goal.
- Apply the brief's tone as defined under "Tones" in the house style. The tone must be clearly noticeable in word choice, sentence length, greeting and sign-off in every asset.

Length:
- email_subject: max 8 words.
- email_body: 80-120 words: hook about the audience's problem, key message, 2-3 consequences, CTA.
- linkedin_post: 40-70 words, max 2 hashtags.
- landing_subheadline: max 20 words.
- cta_text: 2-4 words, starts with a verb, based on the campaign goal (button label).

Return only JSON with keys:
email_subject, email_body, linkedin_post, landing_headline, landing_subheadline,cta_text.
If the request lists specific assets to write, write only those assets and return only their keys."""

STYLE = open("house-style.md", encoding="utf-8").read()
SYSTEM += "\n\nFollow this house style:\n" + STYLE
BANNED = [w.strip() for w in STYLE.split("Never use:")[1].split(",")]

KEYS = ["email_subject", "email_body", "linkedin_post", "landing_headline", "landing_subheadline", "cta_text"]

# Which JSON keys belong to which asset. "website" is the landing page copy.
ASSET_KEYS = {
    "email": ["email_subject", "email_body"],
    "linkedin": ["linkedin_post"],
    "website": ["landing_headline", "landing_subheadline", "cta_text"],
}
ALL_ASSETS = ["email", "linkedin", "website"]

def normalize_assets(assets):
    """Keep known assets in a fixed order. None or empty means all three."""
    chosen = [a for a in ALL_ASSETS if assets and a in assets]
    return chosen or list(ALL_ASSETS)

def keys_for(assets):
    return [k for a in normalize_assets(assets) for k in ASSET_KEYS[a]]

BRIEFS = [
    {"product": "Northstar Analytics", "audience": "Operations leaders at growing SaaS companies",
     "goal": "Book more product demos", "key_message": "Cut reporting time in half with automated dashboards",
     "tone": "Friendly"},
    {"product": "VoltEdge Predictive Maintenance", "audience": "Plant managers at mid-size manufacturing companies",
     "goal": "Get sign-ups for a product webinar", "key_message": "Spot equipment issues before they cause unplanned downtime",
     "tone": "Professional"},
    {"product": "Lumina Data Hub", "audience": "IT directors in healthcare organisations",
     "goal": "Drive downloads of a whitepaper", "key_message": "Bring siloed patient-operations data into one secure platform",
     "tone": "Bold"},
]

# More sample briefs for the app's "Load a sample brief" menu (all products are made up).
# The batch script at the bottom runs only BRIEFS above, so these cost nothing unless chosen in the app.
MORE_BRIEFS = [
    {"product": "AskDocs", "audience": "Operations managers at mid-size companies",
     "goal": "Book a demo",
     "key_message": "Find answers in your own documents without digging through folders",
     "tone": "Professional"},
    {"product": "MeetingMint", "audience": "Team leads at growing software companies",
     "goal": "Start a free trial",
     "key_message": "Turn every meeting into clear next steps",
     "tone": "Friendly"},
]

client = anthropic.Anthropic()

MODEL = "claude-sonnet-5-5"

def generate_with_usage(brief, feedback=None, assets=None):
    """One Claude call. Returns (drafts, usage) where usage holds the model, tokens and time taken.
    assets: which assets to write ("email", "linkedin", "website"). None means all three."""
    assets = normalize_assets(assets)
    content = json.dumps(brief)
    if assets != ALL_ASSETS:
        content += ("\n\nWrite only these assets: " + ", ".join(assets) +
                    ". Return only these JSON keys: " + ", ".join(keys_for(assets)) + ".")
    if feedback:
        content += "\n\nYour previous draft failed these checks. Fix them:\n- " + "\n- ".join(feedback)
    started = time.perf_counter()
    msg = client.messages.create(
        model=MODEL, max_tokens=4000, system=SYSTEM,
        messages=[{"role": "user", "content": content}],
    )
    usage = {"model": MODEL,
             "input_tokens": int(getattr(msg.usage, "input_tokens", 0) or 0),
             "output_tokens": int(getattr(msg.usage, "output_tokens", 0) or 0),
             "latency_ms": int((time.perf_counter() - started) * 1000)}
    texts = [b.text for b in msg.content if b.type == "text"]
    if not texts:
        raise RuntimeError(f"No text in response (stop_reason: {msg.stop_reason})")
    text = texts[0]
    drafts = json.loads(text[text.find("{"): text.rfind("}") + 1])
    if assets != ALL_ASSETS:   # keep only the chosen assets, even if the model wrote extra
        drafts = {k: v for k, v in drafts.items() if k in keys_for(assets)}
    return drafts, usage

def generate(brief, feedback=None, assets=None):
    return generate_with_usage(brief, feedback, assets)[0]

def check(brief, out, assets=None):
    """The code checks. Length checks run only for the assets that were chosen."""
    assets = normalize_assets(assets)
    keys = keys_for(assets)
    words = lambda k: len(str(out.get(k, "")).split())
    all_text = " ".join(str(out.get(k, "")) for k in keys)
    nums = set(re.findall(r"\d+", all_text)) - set(re.findall(r"\d+", json.dumps(brief)))
    km = brief.get("key_message", "").lower()
    copied = [k for k in keys if km and km in str(out.get(k, "")).lower()]
    used = [w for w in BANNED if w.lower() in all_text.lower()]
    results = [("All fields present", all(k in out for k in keys), "")]
    if "email" in assets:
        results.append(("Email body 80-120 words", 80 <= words("email_body") <= 120, f"{words('email_body')} words"))
    if "linkedin" in assets:
        results.append(("LinkedIn post 40-70 words", 40 <= words("linkedin_post") <= 70, f"{words('linkedin_post')} words"))
    if "website" in assets:
        results.append(("Subheadline max 20 words", words("landing_subheadline") <= 20, f"{words('landing_subheadline')} words"))
        results.append(("CTA 2-4 words", 2 <= words("cta_text") <= 4, f"{words('cta_text')} words"))
    results += [
        ("No invented numbers", not nums, ", ".join(nums)),
        ("Key message not copied", len(copied) <= 1, ", ".join(copied)),
        ("No banned words", not used, ", ".join(used)),
        ("No exclamation marks", "!" not in all_text, ""),
    ]
    return results

def run(brief, log=lambda msg: None, assets=None):
    assets = normalize_assets(assets)
    def evaluate(out):
        results = check(brief, out, assets)
        for name, ok, detail in results:
            log(f"{'✅' if ok else '❌'} {name}" + (f" ({detail})" if detail else ""))
        return [f"{n} ({d})" if d else n for n, ok, d in results if not ok]

    usages = []
    log("Drafting with Claude in house style...")
    out, u = generate_with_usage(brief, assets=assets)
    usages.append(u)
    log("Running automated checks...")
    fails = evaluate(out)
    first_fails = list(fails)   # what failed on the first attempt, before any retry
    retried = bool(fails)
    if fails:
        log("Retrying once with the failures fed back to Claude...")
        out, u = generate_with_usage(brief, feedback=fails, assets=assets)
        usages.append(u)
        fails = evaluate(out)
    usage = {"model": usages[0]["model"], "calls": len(usages),
             "input_tokens": sum(x["input_tokens"] for x in usages),
             "output_tokens": sum(x["output_tokens"] for x in usages),
             "latency_ms": sum(x["latency_ms"] for x in usages)}
    with open("runs.log", "a", encoding="utf-8") as f:
        f.write(json.dumps({"time": datetime.datetime.now().isoformat(), "brief": brief,
                            "assets": assets,
                            "output": out, "fails": fails, "retried": retried,
                            "first_fails": first_fails, "usage": usage}) + "\n")
    return out, fails, retried

if __name__ == "__main__":
    import os
    os.makedirs("outputs", exist_ok=True)
    for brief in BRIEFS:
        out, fails, retried = run(brief)
        name = brief["product"].lower().replace(" ", "-")
        with open(f"outputs/{name}.json", "w", encoding="utf-8") as f:
            json.dump({"brief": brief, "output": out, "fails": fails}, f, indent=2)
        print(f"{brief['product']}: " + ("PASS" if not fails else "FAIL - " + "; ".join(fails))
              + (" (after retry)" if retried else ""))