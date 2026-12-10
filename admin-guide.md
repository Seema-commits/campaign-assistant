# Admin page guide: what each figure means and how it is calculated

Where: http://localhost:8501/admin (same app as the marketer's page, not linked from it).
The page only reads files on this computer and shows totals and one row per run. It never shows draft text and never calls Claude.

## 1. Where the data comes from
| File or folder | Written when | Holds |
|---|---|---|
| `runs.log` | Every time drafts are generated (step 1) | One line per generation: time, brief, the drafts, which checks failed on the first attempt (`first_fails`), which failed after the retry (`fails`), whether a retry was needed, and token use (`usage`: calls, input tokens, output tokens, time) |
| `decisions.log` | Every decision in step 2 and step 3 | Approved, changes requested (with that call's token use), rejected, reopened for edits, loaded to the marketing tool |
| `approved/*.json` | When a reviewer clicks Approve | The approved drafts, the checks, version number, seconds to decision, and edit statistics |
| `admin-settings.json` | You edit it | The two token prices, so cost can be shown |

All files only ever grow. Restarting the app does not reset them. Nothing is deleted by the Admin page.

## 2. What was recorded since when
- Runs and decisions: from the first day of the build.
- **Token use, first-attempt failures and edit statistics: only since logging was added (08-12-2026, first run with token data at 18:07).** Older runs show a dash.
- The "Show data" selector at the top of the page chooses which period the figures cover. The default is "Since token logging started". "All logged data" includes everything.

## 3. Monitoring tab
**Success measures**
- **Drafts generated** = number of generations (rows in `runs.log`) in the chosen period. A retry inside one generation does not count as another draft. A revision made with "Request changes" is not counted here either (its tokens are counted in the total).
- **Approved without editing** = approved drafts where none of the 6 fields was changed. The 6 fields are: email subject, email body, LinkedIn post, landing headline, landing subheadline, button text.
- **Approved with editing** = approved drafts where at least 1 of the 6 fields was changed.
- **Rejected** = number of "rejected" decisions in the period.
- **No decision yet** = generated drafts that were neither approved nor rejected: still being reviewed, replaced by a new generation (for example when a marketer generated again), or abandoned. It is calculated as generated minus approved minus rejected, and never shows below 0.
- **Approved, editing not tracked** appears only if some drafts were approved before edit tracking existed. They are approved, but it is not known whether they were edited.
- **The figures add up:** generated = approved without editing + approved with editing + (approved, editing not tracked) + rejected + no decision yet. The caption under the figures writes the sum out in words.
- The two approval figures use only drafts approved after edit tracking was added. The caption shows how many approved drafts that covers.

**Recent runs table** (newest first, up to 200)
- *First try*: pass if no check failed on the first attempt. For runs from before the logging, it falls back to the old "retried" flag. "unknown" if neither exists.
- *Final result*: passed if no check failed after the (single) retry. This is what the reviewer saw.
- *Claude calls*: 1, or 2 if a retry was needed.
- *Input tokens, Output tokens, Total tokens*: from the response that Claude's service returned. A dash means no data.
- *Seconds*: time spent waiting for Claude, added up over the run's calls. It does not include the checks or drawing the page.

**Tokens and cost (bottom of the Monitoring tab)**
- **Total tokens consumed** = input tokens + output tokens of every Claude call in the period: generations plus "Request changes" calls. It starts counting at the first run with token data, and the page prints that start time and the number of Claude calls. The input and output split per draft is in the table above it.
- **Average tokens per draft** = total tokens of the generations only, divided by the number of generations with token data.
- **Estimated cost** appears only when the two prices in `admin-settings.json` are filled in: input tokens x input price + output tokens x output price. Take the prices from Anthropic's official pricing page, for the model named in `campaign.py`.

## 4. Quality tab
- **Pass first time** = runs whose first attempt passed all 9 checks, out of the runs where this is known.
- **Pass after retry** = runs with no failed check at the end, out of all runs.
- **Needed a retry** = runs whose first attempt failed, out of the runs where this is known.
- **Checks that fail on the first attempt**: how often each check failed on the first try.
- **Approved, changes requested, rejected, loaded**: counts from `decisions.log`.
- **Draft kept as written**: average similarity between Claude's draft and the approved text (100% = no change).
- **Fields edited (average)**: how many of the 6 fields were changed, averaged.
- **Time to decision**: from the first generation to the Approve click, including any "Request changes" rounds.
- **Approved despite a failed check**: approvals where the reviewer ticked "approve anyway".
- **Fields edited most**: how often each of the 6 fields was changed.

## 5. How edits are recorded
There is no log of individual edits. At the moment a reviewer clicks Approve, the app compares the text in the boxes with Claude's original draft that it kept in memory, and saves:
- how many fields differ (out of 6) and which ones,
- how similar the whole text is (a percentage),
- the version number (1 = first generation, 2 = after one "Request changes", and so on).
Typing and then undoing an edit counts as no edit. Edits on drafts that are never approved are not recorded. "Back to brief" discards edits.

## 6. Tokens and cost
There is no separate tab any more. Total tokens, average tokens per draft and (if prices are set) estimated cost are at the bottom of the Monitoring tab, see section 3.

## 7. What the page does not do
- It does not judge whether a draft is good, only whether the 9 automatic checks passed and how much people changed it.
- It does not know what happened to an email after it reached the marketing tool (opens, clicks).
- Figures from before the logging was added are incomplete by design.

## 8. Keeping the history
To start fresh without losing history, copy `runs.log`, `decisions.log` and the `approved` folder to a dated folder first. The "Show data" selector is usually enough, and deletes nothing.
