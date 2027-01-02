> **History only.** This file is not kept up to date. Where it differs from [`resume_forge_spec.md`](../resume_forge_spec.md), the spec wins.

# Plan, version 2: everything from the website

Approved on 2026-12-24, with yes to all five decisions. The goal: after one double-click, you never need a folder or the terminal, except to set an API key once.

**Stays true:** 127.0.0.1 only, no login, no second copy of the engine logic, no new AI calls, except one per message in step 6b. Your approved look stays: the proof sheet, graphite and deep teal, Light and Dark. The reference tool is reference only.

**Done and unchanged:** steps 1 to 5 (server, engine split, look, and the wizard from posting to Export).

## 1. Decisions (all approved)

Your additions:
- Restoring a master version saves it as a new latest version and never deletes newer ones, so a restore can be undone.
- Restoring a history backup first makes a fresh backup of the current history.
- The skill matching fix comes with a list of the skills and scores that changed.
- A backup folder inside OneDrive gets a warning, but can still be chosen.

My suggestions, as approved:

1. **Shortcut type.** You named a .vbs or .bat. I suggest a normal Windows shortcut with its own icon instead: it starts Python without a window. A .bat flashes a window, and Microsoft is phasing out .vbs.
2. **Comments in config.yaml.** The current YAML library drops every comment when it saves. I suggest adding one package, `ruamel.yaml`, which keeps them.
3. **Restore.** You asked for backups and versions, but not for restoring. Without it, using a backup means opening a folder. I suggest two additions: "Restore this backup" and "Make this the current version", each with a confirmation.
4. **Skill matching bug.** CySA+ seems to count as proven by Security+, and "authentication logs" by MFA. The Skills page would show those wrong proofs. I suggest fixing it in that step, with tests. Some Job match scores may go down. **Done early, on 2026-12-25** (see step 11).
5. **Wizard options.** `tailor` has options the wizard lacks: summary on or off, skip Improve, a file name tag, a provider for this run only, and ask the AI again. I suggest a closed "Options" section on the Job posting page. It is the only addition to a finished step.

Decided while building:
- **Theme:** System, Light or Dark. It starts as Windows is set, and a choice you make is remembered.
- **Relocate within:** the profile lists the countries you would relocate within. A job elsewhere, or one whose country is unclear, shows Check and never a pass.
- **Deleting a run never deletes a master version.** The dialog says what goes and what stays, with the warning about a recorded status at the top.
- **Options on wide screens** open at full width below both columns.
- **YAML:** `ruamel.yaml` saves the settings files, so comments stay.
- **After the audit on 2026-12-26:** text that looks like a key is refused in every box and file, and hidden in a job posting (the page says so), in provider errors and in logs. A form must name the page it came from (Origin, or Referer when there is no Origin). An unexpected error links to its own log.
- **Private details:** a test scans everything Git would commit for your own data.

## 2. Pages

**Menu:** New application, History, Master, Skills, Score, Settings. Seven or more controls don't fit beside the logo, so the menu gets its own row, with Quit and the theme switch above it. A page joins the menu only once it works.

**Start and Quit**
- The shortcut starts the server hidden and opens the browser. If resume-forge is already running, it only opens the page. If another program uses the port, it picks the next free one.
- With no window, errors need another place: they go to `logs/ui.log`, and a failed start shows a small Windows message.
- A missing or broken `config.yaml` no longer stops the start. The app opens on Settings with the reason and a way to fix it.
- Quit asks first if an application is running or unfinished, lets the current step end so Word closes properly, then says you can close the tab. Closing the tab alone does not stop the server.

**Master**
- Upload a .docx or .pdf. You see what was read, the lint results and what differs from the current version, then save or cancel. If you edited here since the last upload, it says those edits would be replaced.
- List versions, compare any two, and download the current one as .docx (made by the existing builder, with everything in it) or .json.
- Edit contact, summary, education, jobs, bullets, projects, skills, certifications and other sections. Add, remove and reorder with buttons, not only by dragging.
- Fixed sections are stored exactly as typed. Lint reports problems but never rewrites or blocks.
- Every save is a new version. Bullet ids stay the same when you edit or move them, because runs and settings refer to them. If the master changed in another tab, the save is refused and your text is kept.

**Skills (read only)**
- Each skill with its strongest evidence (job, project, lab, cert, coursework or skills line only) and every bullet that proves it. Search, and filters by evidence and category.

**Score**
- Master alone: resume quality for every bullet, without AI.
- Master against a pasted posting: the best job match possible, without tailoring. This uses the same posting-reading AI step as `score --jd` today; its answer is cached, so tailoring that posting later does not ask again.
- A finished .docx and .pdf pair: the file check, which the terminal has too.

**History**
- Retailor: opens the wizard at Skills with the stored posting and the latest master, then shows old and new scores side by side.
- Export: one .zip download with the report, diff, scores, posting, master and files.
- Delete: a dialog lists exactly what goes. It also says what stays: every master version, files in the output folder, and copies in older backups. A run with an application status gets a warning first.
- Status marking with notes is already there.

**Settings**
- Forms for providers and models per role, project rules, skills limits, aliases and word lists, Word time limit, backup folder (step 8), and all of `profile.yaml`. Rarely changed settings are listed as read only.
- Everything is checked with the engine's own rules before saving. The previous file is kept as a dated backup. A running application keeps the settings it started with.
- Keys: only "Set" or "Missing". Test connection reads the provider's model list or key status, so it sends no resume text and uses no tokens. For a provider with a reasoning effort or a token limit it also asks for a one-word answer, because nothing else shows whether they are accepted (2026-12-26). It also says if your chosen model is not on the list.
- If a key is missing, the page shows the exact `setx` step. It also shows the Windows "environment variables" window as another way, because `setx` leaves the key in the terminal's history. A key saved while the site runs is used at once, without a restart (changed on 2026-12-26).
- A value that looks like a key is refused in every field. Changing a provider's address asks first, because your key is sent there.
- "Create desktop shortcut" button.

**Maintenance (a section of Settings)**
- Clear the cache, all or per step, with the count shown first.
- Back up history with the sqlite3 backup API to a dated file. The newest 10 are kept, and only files with this tool's own name pattern are ever removed.
- The page warns if the backup folder is inside OneDrive. A Desktop can be inside it too, and a folder there would copy your resume to the cloud. The warning does not stop you from choosing it.
- View recent logs, read only. They hold your resume text, and the page says so.

## 3. Safety

- Uploads: .docx, .pdf and .txt only, with size limits (5 MB, 10 MB and 300 KB). The content is checked, not only the name, including .docx files that unpack to a huge size.
- Every new form gets the existing checks: this computer only, posts from our own pages only (one that names no page is refused), text escaped, and nothing that looks like a key.
- Files are written to a temporary name and then swapped, so a crash can't leave half a `master.json` or `config.yaml`.
- Git ignores the new backup files and folder before anything writes them.

## 4. Small engine changes

- `convert`: split "read and check" from "save", so the page and the terminal share both. New: turn edited sections back into a checked master.
- `history`: today, saving text that matches an old version creates no new version, so "latest" would point to the wrong one. A save will always become the latest version.
- `cli.load_config`: move the checks into a function that Settings can call too.
- `skillreview`: return every proof for a skill, not only the best one.
- Messages that send you to the terminal or a file will link to the page instead.

## 5. Build order

One commit per step, tests first with the failures shown, pushed after each. Each step ends with something you can use.

6. **Start and Quit (done, `fcf8914`):** shortcut, hidden start, log, Quit, and a first Settings page with key status, setup steps and Test connection.
   Look approved on 2026-12-25, with the History column renamed to Status and the files of an unverified run labeled (unverified).
6b. **Messages (approved 2026-12-25):** cover letters and short messages from a finished run, in four commits, all built. See section 8.
7. **Settings (done):** the config and profile forms, with checks and backups. The backup folder setting comes with the backups in step 8.
8. **Maintenance (done):** backups, Restore, cache and logs. It comes before editing and deleting, so there is a safety net.
9. **Master, part 1 (done):** upload, lint, versions, compare, download. The page and its data are built for editing from the start.
10. **Master, part 2 (done):** editing, with a warning before leaving unsaved changes, notes beside each line, a preview of the unsaved edits, and a summary of the changes with a note on the Save step.
11. **Skills (done):** evidence view. The matching fix that was planned here is already done (2026-12-25, before step 7), so don't repeat it: certifications match only by exact name or alias, a shared vendor name is never proof, short texts need more than half the words, and one broad word counts as weak evidence. Tests: `tests/test_match_proof.py`. The Skills page marks weak evidence the way the Score page does.
12. **History (done):** retailor, export, delete.
13. **Score (done):** the three ways to score.
14. **Wizard options (done)** and the full command check below.
15. **Finish (done):** keyboard, 125% and 150% scaling, motion, README and spec.
16a. **Message content and the Letters tab (done):** the rules in `docs/message_rules.md` for the five short types, and letters or messages without a run, from a past run, the master or an uploaded resume. See section 9.
16b. **Cover letter content (built 2026-12-26).** The rules, the answers and what fails or is only noted are in `docs/cover_letter_rules.md`. The profile's locations also know the areas Northern Virginia and Washington DC metro.

I'll send screenshots of step 6 (the new menu) and step 10 (the editor) in both themes and wait for your OK, because those change the look most.

## 6. Tests

- **Every command has a page:** a test lists every command and option and names its page. A new one without a page fails.
- **No way back to the terminal:** no page tells you to run a command or edit a file, except setting a key.
- **Same engine:** the recorded runs must stay the same, and page results must match the terminal's.
- **Editing:** opening and saving without changes gives an identical master; fixed sections match what was typed, letter for letter; ids survive edits and moves.
- **Settings:** comments survive, a bad value changes nothing, and a key value never appears in a page, log or backup.
- **Backups:** made while the history is in use, opened again and checked; the 11th removes only the oldest.
- **By eye:** every page on the made-up sample, both themes, narrow and wide, plus a pass with the keyboard only.

## 7. Risks and limits

- Editing is the largest step. PDF uploads read less reliably than .docx, so the page asks you to check them more closely.
- Logs, cache and backups hold resume text on this computer, as they do now. Nothing is encrypted.
- The Jobs page (saved jobs, batch tailoring) from the v2 plan stays out, as do Accept, Edit and Revert in Review.

## 8. Step 6b: Messages (approved on 2026-12-25)

**Goal:** write a cover letter or a short message from a finished run, where every claim traces to a resume bullet or your own notes.

### Where it lives
- The wizard becomes 8 steps: Review, **Messages**, Export. Messages can be skipped.
- The same page opens from any past run at `/runs/N/messages`. The run is already saved before Review, so both use one page and one engine file, `resume_forge/messages.py`.
- Types: cover letter, cold email, LinkedIn connection note, LinkedIn message, referral ask, follow-up.
- Boxes: "Why this company", "Why this role", "Anything else". Messages add recipient name, recipient role and how you know them. All are optional.

### What the AI gets
- The run's final bullets with their ids, the extracted requirements, company, role, your boxes and the limits. Never the raw posting, your contact details or your full master. Nothing is looked up.
- Code first pairs each requirement with the bullets that prove it. Weak evidence and missing skills are left out, so the AI isn't invited to claim them.
- Code adds the greeting, your name and the recipient's name, so neither name is sent to a provider.
- One call per item, through a new `messages` role that uses the tailoring providers, fallbacks and 150-second limit unless you set its own. A fallback provider is still the same item. There is no automatic second try.
- This changes the UI plan's "no new AI calls" rule, for this step only.

### Truth check
- The AI returns sentences, each with the ids of its sources. Code checks every sentence against only the sources it names.
- **Reused:** the checks for numbers, dates, tools, names, outcomes, stronger ownership, placeholders, hidden characters, banned words and dashes. The bullet-only rules (no "I", same first verb) don't fit and are left out.
- **New claim-source check:** the source must exist, the sentence's main words must come from it, and a requirement alone never proves experience.
- Any sentence about the company, beyond its name and the role, must come from your boxes. So must motivation, enthusiasm, familiarity or praise ("excited", "admire", "familiar with").
- The one ask, and any sentence without a source, may not hold a fact.
- A failed check marks the item UNVERIFIED on the page, in History, in the report and in the file name.
- **Limit of this check:** code catches new facts and unsupported words, not every change of meaning. The page shows each sentence beside its source so you can judge.

### Style and limits
- Your rules go into the prompt. Code also checks banned words, dashes, wrap-up lines, pairs of short parallel sentences, sentence-length variety, and one ask per message. The grad student's voice can only be asked for, not tested.
- `config.yaml` gets a `messages:` section: cold email 120 to 180 words, LinkedIn message 80 to 120 words, connection note under 300 characters (299 at most, names included). Cover letters have no maximum.
- An over-long connection note is never cut mid-sentence. It is marked UNVERIFIED and can't be copied until it fits.

### Output and History
- Cover letter: .docx and .pdf with the resume's header, built with the existing builder and Word. It can run past one page.
- Messages: a Copy button. The email types also get a subject and "Open in email", which opens a draft in your mail app and never sends.
- A new `messages` table stores type, recipient, date, your boxes, text, sources, checks, provider, files and the earlier message it follows. Your history file is backed up before the table is added. Deleting or exporting a run includes its messages, and the delete preview says so.
- The report lists each sentence, its source text, and any failed check.
- A follow-up can use an earlier message from the same run as context. Its claims must still trace to a bullet or your notes.

### Tests first
- **Input:** the posting, contact details, your name and the recipient's name never appear in the request.
- **Truth:** a new number, tool, date, name, company fact or outcome fails. So do a wrong source id and a claim based only on a requirement.
- **Empty boxes:** company facts, motivation, enthusiasm, familiarity and flattery all fail. The same words pass when your box says them.
- **Limits:** 299 characters pass and 300 fail, names included. Word limits come from config.
- **Style:** one failing and one passing example for each rule.
- **Calls:** exactly one per item, fallback works, and a refresh or double click never asks again.
- **Files:** the header matches the resume's, and a two-page letter works in real Word.
- **History:** an old database upgrades without loss; save, reopen, export and delete work.
- **Pages:** wizard and past run give the same result, special characters survive the email link, nothing is sent, and both themes fit at 390 px.
- **Same engine:** the recorded resume runs stay the same.

### Build order (one commit each)
1. Inputs, AI call, checks and report. 2. History table and backup. 3. Cover letter files. 4. Pages, Copy and email link, with screenshots for your OK.

### Decisions (your answers)

1. Em dashes and banned words mark an item UNVERIFIED, the same as on the resume. Wrap-up lines, parallel pairs, sentence variety, word counts and one ask show as "Style notes".
2. You can edit the text on the page. Code checks it again without AI, and your sentences are marked "added by you".
3. No messages from an unverified resume.
4. An UNVERIFIED message has a "Copy (unverified)" button. Copying is blocked for a connection note that is too long.
5. "Mark as sent" with a date, shown in History. Without a date, a follow-up doesn't mention when.
6. The recipient's role and how you know them may go to the provider. Hint under that box: "Short facts only, like recruiter or met at a job fair."
7. "To" stays empty in your mail app, and no addresses are stored.
8. Website only, no terminal command.
9. The text may name your employers (added after the build). The AI gets [job 1], [job 2] and so on, tied to each job's bullets, and code puts the real names in after the checks. A name in a box is replaced before sending instead of blocking, and the page shows how the box was sent. Legal endings (Ltd., Inc.) are dropped in letters and messages, not on the resume, and two jobs at one employer may be told as such.

With no recipient name, code writes "Dear Hiring Manager," in a cover letter and "Hello," in a message.

## 9. Step 16a: Letters and message rules (approved on 2026-12-26)

- **Letters** is a menu item: posting, then the resume source (a verified run, the master, or an uploaded .docx or .pdf), then the same Messages page as for a run. There is no second copy of the messages logic, and a test checks it.
- **Stored** in a `letters` table. A message belongs to a run or to a Letters entry, never both. Runs and letters of one posting link to each other, and deleting a run keeps its letters. History can show runs, letters or both.
- **The AI gets** one or two matches picked by code, the degrees and certifications, the boxes, the company and the role.
- **Rules and your seven answers** are in `docs/message_rules.md`.
- **Added while building:** an entry can be deleted from its Messages page; a style note for more than three resume facts; a sentence that gives only your title and the role needs no supervision wording; and a degree may not be told against its date. The last three came from the first real messages.
- **After the first real messages (2026-12-26):** a failed text goes back to the AI once, and the writing fixes at the end of `docs/message_rules.md`. The retry works for cover letters too. The other fixes are for the five short types; the cover letter has its own rules (16b).
- **Tests** run in temporary folders, and any try to change the real history, master, config or profile fails them (`tests/real_files.py`).
- **Second round (2026-12-26):** titles of jobs that ended are never told as current, openers lead with what is current, and there are style notes for repetition and a company sentence that stands alone. Message tuning is paused until a better writing model is set for the `messages` role.

## 10. Step 17: Write in an AI chat (approved on 2026-12-26)

- **What it is:** you copy one text block into an AI chat and paste the answer back. The tool checks it and builds the files. Nothing is sent, and no AI is asked after the posting is read: no retry, no critic, no Improve.
- **Same engine:** `external.py` turns the answer into the shape of an AI answer, which then goes through the usual checks, page fit, scoring, Review and Export. A test sends one answer both ways and compares the failures and the plan.
- **The block** holds the bullet rules, `docs/cover_letter_rules.md`, the answer format, every bullet with its id, project names, approved skills, job titles with "current: yes/no" (no dates or locations), degrees and certifications (with the school and dates, without the city), the letter boxes, and the posting's requirements and duties. Employers are `[job N]`, and jobs at one employer share one. It goes through the same privacy scan as an AI request.
- **Its code** (`made_for`) is made from those facts. If the master, the skills, the posting or the settings changed since, the page says so and offers a new block.
- **Failed lines** stand beside their reason and the master's text. The resume can't be built until every line passes. A letter that fails can be saved, and stays marked UNVERIFIED.
- **The letter** may use any bullet that is on the resume in the same answer, plus the degrees, certifications and boxes. A bullet or project that was left off can't be used. The matches code picked are suggestions.
- **Bold words** are an optional list per bullet, checked as for the AI.
- **Stored** in a `chats` table (History version 5, with a backup before the upgrade), so an answer can be pasted days later. Deleting a run or a letter entry deletes its block.
- **Marked** "Content from AI chat" in History, on the run's page and on the letter.
- **Short messages** are written by the AI only, for now.

## 11. Convert to cover letter (approved on 2026-12-26)

- **What it is:** a letter in plain text goes in, and a one-page .docx and .pdf come out (`pasted_letter.py`). No AI is asked and nothing is checked against the master.
- **Where:** a button on Paste from AI chat, on Letters and on each run's page, also for a run that failed its checks.
- **Removed from the text, and shown:** a greeting, a sign-off with a name, a date and contact lines, only at the top and the end. Other text above a greeting is kept, with a note.
- **One page:** code builds the files with the least tight layout that fits, in this order: paragraph space 10 to 4 pt, line spacing 1.15 to 1, margins 1 to 0.6 inch, text 11 to 10.5 pt. The header and sign-off scale with the text. The page is measured in the real PDF.
- **Notes never block.** Leaving out a legal ending (Ltd., Inc.) in an employer's name is fine, as in every other letter.
- **Stored** without a new History version: with its run, or as a Letters entry of its own with an empty posting. Its status is `converted`, neither verified nor unverified, and opening it checks nothing again. It is never used in an AI request.

## 12. The Cover letter step (approved on 2026-12-26)

- **Step 7 is "Cover letter"** and starts with a choice: the resume-forge letter (as before), Bring your own cover letter, or Skip. The short message types are below. The Messages page of a run or a Letters entry stays as it was.
- **Bring your own** has two screens (`own_letter.py`): the request to copy, then the letter to paste. The paste goes to `/convert`, so building, fitting and notes have one copy.
- **The request** has a fixed layout, tested word for word. The location is the one the posting states, "remote" or "not stated". The resume part has skills, experience, projects, certifications and education. Real employer names stay, and the contact header and links are left out.
- **Copy** saves the boxes first, so a key is refused before anything reaches the clipboard. The boxes are kept per run in a `letter_boxes` table (History version 6, with a backup before the upgrade) and are deleted with the run.
- **"find one"** greys out the Why this company box. What was typed there is kept and comes back when the tick is taken out.
- **Leaving screen 1** with unsaved boxes asks first, as in the master editor.
- **Unverified runs** get a warning on both screens, and nothing is blocked.
- **Export** lists every cover letter of the run beside the resume.

## 13. Motion and the 3D scene (approved on 2026-12-27)

- **Working pages** show two sheets in 3D, the posting and the resume, acting out the stage that runs now: read, match, write, check, build or save (`scene.html`, `LOOKS` in `wizard.py`). The stages are one line that fills in. Only real stages are shown, never a made-up percentage. The log stays below.
- **Buttons that start work** show a turning ring at once and, after a moment, what they are doing (`data-doing`).
- **Small effects:** a glow behind the header, sections that come in one after the other, choices and score cards that lift, bars that grow, scores that count up. The editor, Review and Settings get only these.
- **Later the same day:** the scene on New application is less than half the size it has while work runs, the light theme's cards are lighter (#F8FAF9), and the current stage is named only in the list when there is more than one.
- **Unchanged:** the rest of the palette, the fonts and the page layouts. New application has the scene beside its title.
- **Plainer look (approved on 2026-12-27, replaces the lines above and the menu in section 2 where they differ):**
  - The header is one row on wide screens: the logo, text links with a line under the current one, New application as the one filled button, and a small menu with the theme and Quit. Below 960 px the links get their own row. "Paste from AI chat" is "Paste" in the menu; the page keeps its name.
  - No scene on New application (the working pages keep it), no corner marks around cards and no glow.
  - Inter for titles, dates and run details. Newsreader is for the logo only.
- **How:** CSS and `ui.js` only, no library. All motion is in one `prefers-reduced-motion` block, so nothing moves when Windows is set to show fewer animations. The scene is hidden from screen readers, and the words beside it say the same.

## 13. Just want file (approved on 2026-12-27)

- **What it is:** a resume and a cover letter written in an AI chat go in, and the files come out (`pasted_resume.py`). No AI is asked, and nothing is checked against the master unless the button is pressed.
- **Where:** `/paste/files`, a button on Paste from AI chat. The result page has the PDFs beside the notes, one PDF at a time.
- **The reader never guesses.** A line it can't read stops the build and is shown with its number, section and reason. All of them are shown at once.
- **From the master, always:** the contact header, certifications and education. Pasted ones are ignored, and listed.
- **Two pages:** the least tight look that fits, in this order: spacing, side margins to 0.5 inch, top and bottom margins to 0.4 inch, text to 10 pt in 0.5 pt steps. Line spacing is single already. Nothing is dropped; the page says how many lines to cut. The usual fitter is not used, because it drops skills and projects.
- **Skills not in the master** have a box of their own above the notes.
- **Check against master** runs the bullet checks about truth (V3 to V7, V12, V18, V19). The rules for how the AI may edit (length, punctuation, wording) are left out, since the notes cover what matters of them.
- **Stored** in the tables `made` and `made_files` (History version 7, with a backup before the upgrade). Editing makes a new entry.

## 14. Skills the master does not have (approved on 2026-12-27)

- **This replaces "never added".** The Skills step has a group "Not in your master", nothing in it is on the resume at first, and each skill can go on the learning list or on this resume (`added_skills.py`).
- **The category** is picked by code from what each category holds, and is shown before the skill is added. The question comes once per application, as a dialog.
- **Kept apart:** an added skill joins the plan after the AI has answered and is named in `plan["added_skills"]`. A test compares the AI requests with and without one: they are identical. `without()` takes them out for Bring your own cover letter, the report's requirement groups and the ceiling.
- **Fitting** never drops one, and it counts toward the line limit.
- **Status:** `added_skills.status()` is the one place that words it, for every page, the report and the command line.
- **Learning list** in the tables `learning` and `learning_postings` (History version 8, with a backup before the upgrade). It keeps only a fingerprint of the posting. A posting counts once, however often it is tailored for.

## 15. The "Clear Desk" theme (approved on 2026-12-27)

- **This replaces the graphite and teal palette** and the corner sizes named earlier. Neutral grounds, one near-black (dark theme: near-white) filled button, one blue for links, marks and progress. Corners are 14 px for cards and 9 px for controls. The page is up to 1040 px wide.
- **Real paper:** `static/paper.js` draws bending sheets with light and soft shadows in WebGL 2, without a library. It acts out the kind of work on the working pages, and rests beside the title of History when there is room.
- **It stays light:** it draws only in view and in a visible tab, a resting picture stops once it has settled, and reduced motion gets one still picture.
- **Without a graphics card** the browser refuses it, and the CSS scene of section 13 stays. The browser of the tests is such a case, so the paper itself is checked by eye.

## 16. Scores for Just want file (approved on 2026-12-27)

- **This replaces** "no AI is asked" and "nothing is checked unless the button is pressed" of section 13. An AI reads the posting and nothing else.
- **One scoring function** for a run and a pasted resume: `scoring.alone.score_built`. There is no Improve here.
- **Nothing stops the files.** They are made first. If the check, the reading or the scoring fails, the entry says "Not scored" and why.
- **The check** also covers job titles, employers, dates, project lines and the summary. Approved project names come from one list, `project_display_names` in Settings, read by `selection.approved_names()`; labels come from `project_labels`.
- **Status:** `added_skills.status()` words it, with "N lines to check" for a pasted resume. Scores are shown below an Unverified status.
- **Skills without proof** count 0.3 at most, and go on the learning list only by the button.
- **Score again** checks, reads and scores without making files. If the reading fails, the earlier scores stay.
- **Stored** in the `form` and `data` of `made`, so History stays at version 8. Entries from before keep their old label.
- **Letters** are 275 to 375 words everywhere. With one strong match the tool aims for 275 to 300. The paragraph count is only in the letter check here.

## 17. Section order, PDF text check and new scoring (approved on 2026-12-27)

- **One order for every resume:** Summary (if any), Education, Certifications, Technical Skills, Professional Experience, Projects, then any other section. `build.SECTION_ORDER` sets it, and the final check compares the finished file with it.
- **When a resume is too long:** spacing, then skill items and categories, then optional projects (at least 5 stay, required ones always), then smaller text (never below 10 pt), and the summary last. Education, certifications and job bullets are never cut.
- **The header** is the master's own, on resumes and cover letters alike: words and pipes, no pictures (`tests/test_header.py`). It is in no AI request, and neither is the profile.
- **PDF text check** (`scoring/pdftext.py`), five more items of the file check: headings, contact details, characters, bullets and reading order. pdfplumber and pdfium read the PDF, and the text of the .docx is what it must say. Each item is a pass or a warning. It replaces the old "Reading order" check. Cover letters get three of the items, in `Draft.pdf_check`, which is never sent to an AI.
- **Job match is skills only** (`scoring/match.py`): required 80, preferred 20, each skill worth its best proof. One text proves at most 4 requirements. Two names of one skill count once. A certification the posting names is worth 1.0, and 0.7 as proof of a skill. Fewer than 3 skills in the posting: no number.
- **Matching is all or nothing** (`jdmatch.py`): the whole name of a skill or a listed name for it, never one shared word. The list is `match_names.py` and [matching_names.md](matching_names.md), kept equal by a test. `JDMatcher.how` says which name was used, and it is shown with the proof. These names are for matching only: the truth checks don't know them, a letter gets the name in your own line (`Match.named`), and the writer's tool leaves them out (`own_words`). In a bullet the words stand close together, and the activity may be in another form ("Analyzed ... logs" is log analysis). There is no "Weak" evidence any more.
- **Knockouts stand beside the number** and never change it: Met, Check, Can't meet. What the posting does not state is in `not_stated`, a note such as "Location not stated".
- **Skills that code adds to a posting's list** are marked `also_named` in the requirements. They guide which skills are kept, and are shown but not scored.
- **Resume quality** (`scoring/quality.py`): Impact 45, Clear wording 35, Range 20, and no number below 6 bullets. File problems are only in the file check.
- **Levels** come from the made-up cases in `tests/test_honest_scoring.py`. A strong match gets 93, one proven only by projects 65, half listed and half proven 50, keyword stuffing 30, a weak one 10. So Strong is 75, Good 55, Stretch 35.
- **Old scores** have no `version` in their data and are labeled "old scoring". Settings use new names (`points`, `proof`, `levels`), so an older config.yaml does no harm. "Score again" on an old Just want file entry keeps the old score below the new one, as `old_score`.
- **Words:** "File check", never an ATS score.

## 18. One design on every page (2026-12-28)

- **Colors** are still written once, in `:root` of `style.css`, as light-dark(light, dark). Page, card, raised area, border and text have the values the user chose. `--field` (#64748B, #6E7681) is for the edges of boxes only: on dark cards it is 3.8 to 1, too dim for words, so small text uses `--muted`.
- **Links:** `a.name` is what a row is about (bold, no line until hover) and `a.file-link` is a .docx or .pdf link. Other links in running text keep the blue and the line.
- **Pills:** `pill()` and `standing()` in `icons.html`. Red for "Unverified, N lines to check", amber for "N skills added without proof", which opens the list. They stand on the card color, so their contrast is the same everywhere.
- **Tables:** `.table`, with `.runs` for History and `.versus` for Before and after. On a wide window every History row has one height until a pill is opened.
- **Previews:** `.pdf` is the desk. The pages are pictures of the built PDF from pypdfium2, white in both themes. The editor or the changes are on the left, and above the pages on a narrow window. There is no live text preview.
- `tests/test_one_design.py` and `tests/test_web_layout.py` keep all this true.
