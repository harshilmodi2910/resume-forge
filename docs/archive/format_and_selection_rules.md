> **History only.** This file is not kept up to date. Where it differs from [`resume_forge_spec.md`](../../resume_forge_spec.md), the spec wins.

# Output Format and Content Selection Rules

This file adds to `resume_tailor_prompt.md`. Where the two disagree, this
file wins. It covers two things:

- **Part A**: how the built resume looks (one style per hierarchy level)
- **Part B**: what content goes in (bullet counts, skills, projects)
- **Part C**: how to fit everything into 2 pages without breaking A or B

---

## Part A: Visual format

### A1. The core rule: one style per level

Every piece of text belongs to exactly one level below. All text at the same
level uses the same font, size, weight, italics, alignment, line spacing,
space before and space after. No exceptions, no one-off tweaks.

Build this with **named Word paragraph styles**, one per level (for example
`RF Name`, `RF Contact`, `RF Section Heading`, `RF Entry Title`,
`RF Entry Sub`, `RF Bullet`, `RF Skill Line`). Every paragraph uses one of
these styles and nothing else. Do not set sizes or spacing on individual
paragraphs. This is what keeps same-level text identical.

### A2. Style table (starting values)

All text is Calibri, black (#000000), single line spacing (1.0).

| Level | Used for | Size | Weight / style | Alignment | Space before | Space after |
|---|---|---|---|---|---|---|
| L1 Name | Candidate name (first header line) | 20 pt | Bold | Center | 0 pt | 2 pt |
| L2 Contact | Header lines under the name | 10.5 pt | Regular | Center | 0 pt | 0 pt |
| L3 Section heading | Skills, Professional Experience, Projects, Certifications, Education | 12 pt | Bold | Left | 10 pt | 3 pt |
| L4 Entry title | Job title, degree, project name line | 11 pt | Bold (see A4) | Left, right tab for dates or link | 6 pt | 0 pt |
| L5 Entry subline | Company + location, school + location | 11 pt | Italic company/school, regular location | Left, right tab for location | 0 pt | 2 pt |
| L6 Bullet | Experience and project bullets, certification lines | 11 pt | Regular (bold only per A5) | Left, hanging indent | 0 pt | 2 pt |
| L7 Skill line | One skill category per line | 11 pt | Bold label, regular items | Left | 0 pt | 2 pt |

- The **first entry right after a section heading** uses space before = 0 pt
  so the gap under every heading is identical. Use a separate style
  (`RF Entry Title First`) rather than a manual tweak.
- **Header**: keep the master's header text and line order exactly. Apply L1
  to the name line and L2 to the other header lines. Remove empty lines.
- **Margins**: 0.6 in on all four sides to start.

### A3. Section headings with a line under them

- Keep the heading **text exactly as in the master** (for example
  "Education", "Skills", "Professional Experience"). Do not switch to all
  caps or rename them.
- Under every section heading, draw a **full-width horizontal line** as a
  bottom paragraph border on the heading itself:
  - single line, 0.75 pt, black (#000000)
  - 1 pt gap between the heading text and the line
  - spans the full text width, margin to margin
- Not an image, not a drawn shape, not a row of underscores.
- Every section heading gets the same line. No section without it.

### A4. Entry lines (job, education, project)

**Experience entry (two lines):**
```
Network Analyst                                        Mar 2024 - Dec 2024     <- L4: title bold, dates regular
Example Company Pvt. Ltd.                                   Sample City, ST   <- L5: company italic, location regular
```

**Education entry (two lines):** same pattern. Degree bold on L4 with GPA and
date right-aligned in regular weight. School italic on L5 with location
right-aligned.

**Project entry (one line):**
```
Detection Home Lab | Wazuh, Sysmon, VirtualBox        github.com/user/repo     <- L4
```
- Project name bold.
- ` | tech stack` and any label such as `| Graduate Team Project` in regular
  weight, italic.
- Link right-aligned, regular weight, clickable hyperlink, visible text
  without `https://`.
- If the line is too long for one line, shorten by dropping the tech stack
  first, never the name, label or link.

Right-aligned items always use **one right tab stop at the right margin**.
Never use spaces or multiple tabs to push text right.

### A5. Bullets

- Real Word bullet list, round bullet (•), same list definition for every
  bullet in the resume.
- Indent: bullet at 0.15 in, text at 0.35 in (hanging indent), so wrapped
  lines line up under the first word, not under the bullet.
- Bold inside bullets: at most 2 JD terms per bullet, about half of all
  bullets or fewer, never whole phrases or numbers.
- No italics inside bullets.

### A6. Skills lines

- Format: **Category label:** item, item, item
- Label bold, followed by a colon, items regular.
- No bullets in front of skill lines.

### A7. Things that are never allowed

- Different sizes or spacing for two items at the same level
- Manual blank paragraphs used as spacing (use space before/after instead)
- Any color other than black, for text or for the heading lines
- Underlined text (links are not underlined either; they stay clickable)
- Tables, text boxes, columns, shapes, images, icons

---

## Part B: Content selection

### B1. Experience: fixed bullet counts

The number of bullets per job is fixed and set in `config.yaml`:

```yaml
experience_bullets:
  exp1: 5    # most recent job
  exp2: 4
  exp3: 3
```

- Every job shows **exactly** that many bullets in every tailored resume.
- Experience bullets are **never dropped** to save space.
- The AI may reorder bullets within a job and reword them for the JD.
- If the AI wants to bring in a detail from another bullet of the **same
  job**, it must merge it into an existing bullet so the count stays the
  same. It never adds a bullet and never pulls content from a different job.
- A merged bullet still follows every wording rule (12 to 30 words) and
  every truth rule.

### B2. Skills: select and reorder, keep most

- Keep **every skill category line** that has at least one JD-relevant
  item. A category with no JD-relevant items may be dropped, except
  Security Operations, GRC and Cloud & Identity, which always stay.
- Inside each kept category, order items by relevance to the JD, most
  relevant first.
- Order categories by relevance to the JD, most relevant first.
- Keep **at least 70%** of the master's skill items overall. Drop only
  items that clearly do not matter for this JD.
- Never add a skill that is not in the master.
- Each category stays on as few lines as possible. If a category wraps to a
  third line, drop its least relevant items until it fits in two.

### B3. Projects: exactly 6

Pick 6 projects in this order:

1. **Detection Home Lab** (always included)
2. **Data Privacy Policy & Training Plan** (always included)
3. **Vendor Risk Review (TPRM)** (included unless Part C has to
   remove it)
4. to 6. The **3 highest-ranked remaining projects** for this JD

- Show projects in order of JD relevance, not in the order above, except
  that Detection Home Lab and Data Privacy are never placed last.
- Each project keeps its 2 bullets (1 for projects that only have 1).
- Required project names are read from `config.yaml`:

```yaml
projects:
  total: 6
  required: ["Detection Home Lab", "Data Privacy Policy & Training Plan"]
  preferred: ["Vendor Risk Review (TPRM)"]
```

### B4. Fixed sections

Header, Certifications and Education are copied exactly, as already defined
in `resume_tailor_prompt.md`. Only their styling comes from Part A.

---

## Part C: Fitting into 2 pages

Build the .docx, convert to PDF, count pages. Never guess.

### C1. Order of adjustments

If the resume is over 2 pages, apply these steps in order and re-check after
each one. Stop as soon as it fits.

| Step | Change | Limit |
|---|---|---|
| 1 | Reduce space after bullets and skill lines (L6, L7) | 2 pt down to 0 pt |
| 2 | Reduce space before section headings (L3) | 10 pt down to 6 pt |
| 3 | Reduce space before entry titles (L4) | 6 pt down to 3 pt |
| 4 | Reduce margins (all four sides equally) | 0.6 in down to 0.5 in |
| 5 | Trim least relevant skill items | keep at least 70% overall (B2) |
| 6 | Scale all font sizes down together (see C2) | body no smaller than 10 pt |
| 7 | Drop the summary, if the summary setting is `auto` | |
| 8 | Drop the lowest-ranked optional project (not required, not preferred) | |
| 9 | Drop the TPRM project | |
| 10 | Drop more optional projects, lowest-ranked first | keep at least 4 projects including the 2 required |

Never drop or shorten: experience bullets, required projects, header,
certifications, education.

If it still does not fit after step 10, stop and report it. Do not break
the limits.

### C2. Scaling fonts keeps the hierarchy

When fonts shrink, every level shrinks together in 0.5 pt steps so the
hierarchy stays the same:

| Level | Start | Smallest |
|---|---|---|
| L1 Name | 20 pt | 18 pt |
| L3 Section heading | 12 pt | 11 pt |
| L2 Contact, L4 Entry title, L5 Subline, L6 Bullet, L7 Skill line | 11 pt (contact 10.5) | 10 pt (contact 10) |

- Section headings stay at least 1 pt larger than body text.
- All body-level text (L4 to L7) always shares one size.
- Spacing values at the same level change together, never one paragraph at a
  time.

### C3. Page 2 should not look empty

- If everything fits on fewer than about 1.4 pages, undo the most recent
  fitting steps in reverse order (sizes and spacing back up first) until
  page 2 is at least about half full or the starting values are restored.
- Set "keep with next" on section headings and on L4/L5 entry lines, so a
  heading or job title never sits alone at the bottom of a page.
- Set "keep lines together" on bullets so a bullet is never split across
  pages.

---

## Part D: Checks before saving

- [ ] Every paragraph uses one of the named RF styles, with no direct
      formatting overrides on size or spacing
- [ ] All same-level text has identical font, size, weight and spacing
- [ ] Every section heading has the same full-width black line under it
- [ ] Section heading text matches the master exactly
- [ ] Job 1 has exactly 5 bullets, job 2 exactly 4, job 3 exactly 3
      (or whatever `experience_bullets` says)
- [ ] Exactly 6 projects (or fewer only if Part C removed them, with the
      reason in the report), including both required projects
- [ ] At least 70% of master skill items kept
- [ ] Body text 10 pt or larger, margins 0.5 in or larger
- [ ] PDF is 2 pages or fewer, and page 2 is not nearly empty
- [ ] No blank paragraphs used for spacing
