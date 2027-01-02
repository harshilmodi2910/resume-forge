> **History only.** This file is not kept up to date. Where it differs from [`resume_forge_spec.md`](resume_forge_spec.md), the spec wins.

# resume-forge v2: Plan

Built from the current `resume_forge_spec.md` and a reference tool reviewed
for gaps.

This plan adds to the spec. Where they disagree, this plan wins, and the
spec should be updated to match.

---

## 1. Key finding: the reference tool is further along

A reference tool reviewed for gaps already has most of what v2 needs:

| Feature | Reference tool reviewed for gaps | resume-forge today |
|---|---|---|
| Web UI | Yes (Master, Skills, New application, Jobs, History) | No, CLI only |
| History with master snapshot per run | Yes | No |
| Edit master in the app | Yes, plus re-import from .docx | No |
| Skills with evidence (proven by job/project/lab/cert vs skills line only) | Yes | Tools index only |
| Quality score (JD-independent) | Yes, Layer A | No |
| Job match score | Yes, Layer B | Keyword lists only |
| ATS check on the exported file | Yes, Layer C | No |
| Fact checker | Stronger on additions: number words, multipliers, dates, unknown capitalized names, alias lexicon. Checks additions only: no check for lost details or weakened verbs | V3/V4 digits and tool index, plus V5 (lost details) and V6 (verb strength) |
| "No invented outcomes" rule | Yes (outcome_words) | No |
| Line-length rule (1 or 2 lines, no orphan last line) | Yes, with real font metrics | No |
| Verb variety per role | Yes (no repeat inside a role) | Whole resume only |
| Hard requirement flags (clearance, citizenship, years, degree) | Yes | No |
| Reproducible output (temperature 0, seed) | Yes | Yes, temperature 0 with seed 42 |
| Punctuation, verb strength, detail retention, tool pairing checks | No | Yes (V5, V6, V8, V15) |
| Diff of master vs tailored text | Yes, in the Review screen | Yes (`diff.md`) |
| Critic pass | No | Yes |
| Regression tests | Yes, 293 tests on fictional resumes | Yes, 57 tests |

**Decision: Option B.** resume-forge stays the only codebase and keeps the
candidate's own rules, wording and format. The reference tool reviewed for
gaps is a **reference only**: it shows where resume-forge falls short. No code, files, word lists or
wording are copied from it, and nothing from it goes into this repo. Each gap
below is closed with new code written for resume-forge, using resume-forge's
own config and word lists.

---

## 2. Gaps to close (ideas only, written fresh)

These are ideas the reference tool reviewed for gaps showed are missing in resume-forge. Each one
is implemented from scratch in resume-forge, with its own rules and word lists:

1. **Three-layer scoring** (Section 5): Layer A quality (never sees the JD),
   Layer B job match, Layer C file audit.
2. **Stronger fact check**: extend V3 and V4 to catch "two" vs "2",
   "doubled", new dates, and capitalized names that are not in the source,
   and they treat aliases (K8s and Kubernetes) as the same term.
3. **Outcome words rule**: a rewrite may only use a result word (reduced,
   improved, ensuring, enabled, ...) if the master line already had one.
   This blocks invented outcomes.
4. **Line rule**: every bullet renders as 1 or 2 lines, never 3, and the
   last line of a 2-line bullet covers at least 40% of the width. Measured
   with real font metrics. This removes orphan single words.
5. **Verb variety**: no starting verb repeated inside one role; at most 2
   across the resume; flag a role where more than half the bullets open the
   same way.
6. **Hard requirement flags**: clearance, citizenship, work setup, years,
   degree. A failed flag marks the job "Long shot" whatever the score.
7. **Skills evidence model**: each skill is proven (job, project, lab,
   cert, coursework) or "skills line only", with an optional proficiency.
8. **Reproducibility**: temperature 0 and a fixed seed, so the same input
   gives the same output.
9. **JD isolation**: the JD is used in its own AI call to extract
   requirements. The rewrite call gets the extracted requirement list, not
   the raw JD text. This blocks prompt injection from postings at the
   source.

---

## 3. Conflicts to settle

| Topic | Reference tool reviewed for gaps | resume-forge spec | Decision (resume-forge rules win) |
|---|---|---|---|
| Fitting to 2 pages | Fill with content; never change fonts, margins or spacing | Shrink spacing, margins, fonts, then drop content | **Keep the spec's order** (spacing, margins, skills, fonts, then projects), within its limits |
| Bullets per role | min/max ranges, optional 4th bullet to fill space | Exact 5/4/3 | **Exact 5/4/3** (your rule). Ranges stay available in config |
| Temperature | 0 with seed | 0.2 | **0 with seed** (for reproducible runs) |
| Placeholders | Never in output, hints never suggest numbers | Never in output | Same, keep |
| Metric target | 60% of lines with a number for full credit | Not scored | Keep as a **report item only**. It must never push the AI to add numbers |

---

## 4. The new pipeline

Each step is a screen in the UI and a function in code.

### Step 1: Master resume

- Import from .docx (or .pdf), or edit section by section in the app.
- Every save creates a new master version. Old versions stay readable.
- The master lint (spec 3.6) and the Layer A quality score run on every save.

### Step 2: Job description

- Paste a JD or a job link.
- **AI call 1 (extraction)**: pull out role title, required skills,
  preferred skills, years, degree, clearance, citizenship, work setup, and
  key duties. Output is a structured list. The raw JD stops here.
- Show the hard requirement flags right away. If one fails, warn before
  going further.

### Step 3: Skills review (you approve)

The tool lists every skill from your master, grouped by its skills section,
and for each one shows:

| Column | Meaning |
|---|---|
| Skill | Name as in the master |
| Section | Which skills line it belongs to |
| JD | Required, Preferred, or not in JD |
| Evidence | Proven by job / project / lab / cert / coursework, or skills line only |
| Locked | Yes if a bullet that will appear in the resume names it (pairing rule) |
| Include | Checkbox, pre-ticked by the tool's suggestion |

Also shown, separately:

- **JD skills you do not have**: listed as gaps. Never added. Shown in the
  report as "learn or skip".
- **Skills line only** items that the JD requires: flagged, because an
  interviewer may ask about them.

Locked skills cannot be unticked. You confirm, and only then does the tool
continue.

### Step 4: Tailoring

- **AI call 2 (tailoring)**: gets the master content, your approved
  skills, and the extracted requirement list (not the raw JD).
- Returns bullet choices, order, light edits, project ranking, bold terms,
  as in the spec.
- All validators run (spec Section 9 plus the new fact, outcome-word, line
  rule, verb variety). Fail, retry once with the failure list, then fall
  back to master text.

### Step 5: Build and fit

- Build the .docx with named styles, render the PDF, fit to 2 pages with
  content first (Section 3).

### Step 6: Scoring (Section 5)

- Layer A, Layer B, Layer C, plus the Truth gate.

### Step 7: Honest improvement loop (Section 6)

### Step 8: Review and export

- Side-by-side diff (master vs final), all scores, the report, and buttons
  to accept, edit a line by hand, or reject a change.
- Export .docx and .pdf. The run is saved to history.

---

## 5. Scoring

Four checks. They answer different questions and are never added together
into one number.

### 5.1 Truth gate (pass/fail, runs first)

Every validator from the spec plus the new fact and outcome-word checks. If anything
fails after fallback, the resume is not scored or exported until fixed.
Truth is not a score, it is a requirement.

### 5.2 Layer A: Resume quality (0 to 100, never sees the JD)

Ideas from a reference tool reviewed for gaps, entry-level profile:

- **Impact (35)**: action-verb openers, no duty openers, verb repeats,
  tense, thin bullets. Missing numbers are reported but only cost points
  within their cap, and the hint never suggests a number.
- **Brevity and style (25)**: page fill, bullets per role, wrapped lines,
  word count, filler, buzzwords, passive voice, pronouns.
- **Growth and competency (20)**: signs of teamwork, communication,
  analysis, initiative, leadership (weighted for entry level), and scope.
- **ATS hygiene (20)**: contact details, standard headings, one date
  format, plain bullets, plus Layer C findings.

Bands: Exceptional 90+, Strong 85+, Solid 80+, Needs work below 80.

### 5.3 Layer B: Job match (0 to 100)

Ideas from a reference tool reviewed for gaps:

- Required terms 50%, preferred 15%, experience 20%, education 15%. Parts
  the JD does not mention are left out and the rest re-weighted.
- A term shown in the resume earns more when it is proven by a job than by
  a skills line only.
- Hard flag failure sets the verdict to "Long shot".
- Verdicts: Strong match 75+, Good match 60+, Stretch 45+, Long shot below.

### 5.4 Layer C: ATS file audit (pass / warn / fail)

On the exported .docx and .pdf: selectable text, contact in the body,
reading order not scrambled, no tables or text boxes, file opens, file type
and size limits, standard headings, one date format, plain bullets.

### 5.5 What a "high score" means

Show all three side by side:

- Layer A: aim for Strong (85+).
- Layer B: depends on the job. A low match means the job does not fit your
  experience. Rewording cannot honestly fix that, and the tool must say so.
- Layer C: all pass.

These are transparent heuristics, not what any specific ATS vendor uses.
The UI should say that in one line.

---

## 6. Honest improvement loop

The loop may only fix things that wording can honestly fix. It never adds
facts.

### 6.1 What the loop may fix

| Deduction | Allowed fix |
|---|---|
| Buzzword, filler, passive voice, pronoun | Reword that line |
| Weak or duty opener | Replace with an equal-strength action verb that fits the work |
| Repeated opener | Swap to an equal-strength synonym |
| Bullet wraps to 3 lines, or orphan last line | Tighten wording, keeping every number, tool and detail |
| JD term the candidate has but under a different name | Use the JD's name, if the lexicon says they are the same thing |
| Proven skill missing from Skills | Restore it |
| Layer C file finding | Fix in the builder, not with wording |

### 6.2 What the loop may never do

- Add a number, tool, skill, outcome, date or certification
- Add a skill the master does not have to raise the match score
- Weaken or strengthen ownership
- Remove a detail to save space
- Change fixed sections

### 6.3 How it runs

1. Score. Collect deductions that are in the allowed list.
2. If Layer A is below 85 or Layer C has a fail, send only the affected
   lines and their deductions to the AI for a targeted fix.
3. Run the Truth gate on the result. Any failure keeps the previous version
   of that line.
4. Re-score. Keep a change only if the score went up and Truth still
   passes.
5. Stop after **2 rounds**, or when a round gains less than 1 point.

### 6.4 The honest report

At the end, the report lists:

- Every score before and after, and which changes moved them
- What the tool could not fix and why, in three groups:
  - **Needs a fact from you**: for example "No number shows scale on
    Network Analyst bullet 3. If you know one, add it to your master."
  - **Needs a skill you do not have**: JD requirements with no evidence.
    "Learn it or skip this job."
  - **Not worth fixing**: small deductions under their cap.
- The **score ceiling**: the best Layer B score possible with your current
  master, so you can see whether a job is worth applying to.

---

## 7. History and master editing

- SQLite database (as in a reference tool reviewed for gaps) with tables for master versions,
  skills, jobs, runs and scores.
- Each run stores: master version id, JD, extracted requirements, approved
  skills, final content, all scores, report, diff and exported files.
- Reopening a run shows it exactly as it was, even after the master changes.
- Runs can be re-tailored against the latest master with one click.
- Master editing: inline per section, add/remove/reorder bullets and
  projects, edit skills lines, re-import from .docx. Every save is a new
  version, with a "compare versions" view.

---

## 8. UI

### 8.1 Stack

For resume-forge:

- Backend: FastAPI (Python, same language as the rest)
- Frontend: server-rendered pages with HTMX for partial updates and Alpine.js
  for small interactions
- Styling: plain CSS with variables, or Tailwind
- Transitions: the browser View Transitions API plus short CSS transitions

This keeps everything in Python and avoids a separate React build, which is
easier to maintain alone.

### 8.2 Pages

| Page | Content |
|---|---|
| Dashboard / History | Runs table: company, role, date, Layer A, Layer B, Layer C, files, actions |
| Master resume | Sections as collapsible cards, inline edit, versions, re-import |
| Skills | All skills by section, evidence badges, proficiency, where it is proven |
| New application | Wizard: JD, Skills review, Tailor, Scores, Improve, Review, Export |
| Jobs | Saved jobs with match, hard flags, status, batch tailor and download |

### 8.3 Wizard

A stepper across the top: **JD, Skills, Tailor, Score, Improve, Review,
Export.** Each step fades and slides in (about 200 ms). Back and next keep
your choices. Long AI calls show a progress line with what is happening
("Extracting requirements", "Checking facts"), not a spinner alone.

### 8.4 Design rules

- Minimal and professional: dark and light themes, one accent color, one
  serif for page titles and one sans-serif for everything else, generous
  spacing, no gradients or decorative icons.
- Transitions: 150 to 250 ms, ease-out, on page changes, card expand,
  step changes and score bars filling. Respect "reduce motion" settings.
- Scores show as a number, a short bar and a band label, with the
  deductions one click away, each linking to the line it is about.
- Every AI change in Review has Accept, Edit and Revert buttons.
- Keyboard friendly, visible focus states, readable contrast.

---

## 9. Build order

Each milestone ends with tests passing and something you can use.

1. **Gap report**: compare resume-forge with a reference tool reviewed for gaps (no code
   changes) and agree which gaps to close.
2. **Truth layer**: write new checks for outcome words, number words,
   new dates and names, aliases, weak openers, per-role verb variety and the
   line rule, next to V1 to V18. Add regression tests for each.
3. **JD isolation**: split extraction and tailoring into two AI calls.
4. **Skills review step** (CLI first): list, suggestions, lock rule,
   approve.
5. **Scoring**: Layer A, B, C wired to a run, shown in the report.
6. **Improvement loop**: allowed fixes only, 2 rounds, honest report with
   score ceiling.
7. **History and master versions** in SQLite.
8. **UI**: pages in the order Dashboard, New application wizard, Review,
   Master, Skills, Jobs.
9. **Polish**: transitions, themes, keyboard, empty states.

Steps 2 to 6 matter most for resume quality. The UI comes after the engine
is trustworthy.
