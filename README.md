# resume-forge

resume-forge builds a resume tailored to one job posting from your own master resume. It
picks the skills, bullets and projects that fit the job best, makes small wording edits, and
writes a .docx and a PDF of at most two pages that applicant tracking systems (ATS) can
read. Every change is checked by code against your master resume, and each run ends with a
report, a side-by-side diff of every bullet, and a set of scores.

## Who it's for

The engine is general: it works with any master resume and any job posting. The default
settings, word lists, aliases and sample files are tuned for cybersecurity roles (SOC, GRC,
security analyst), because that's what I built and tested it for. To use it in another field,
change the aliases, skill categories and word lists in config.yaml.

The full rules are in [`resume_forge_spec.md`](resume_forge_spec.md). Your own settings
(bullet counts, required projects, skill categories, labels) go in `config.yaml`.

## Quick start

On Windows, with Python 3 and Microsoft Word installed. Run these in PowerShell from the
project folder:

```powershell
# 1. Install
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy config.example.yaml config.yaml
copy profile.example.yaml profile.yaml

# 2. Set an API key for each provider you use, then open a new terminal
setx GEMINI_API_KEY "your-key"
setx OPENROUTER_API_KEY "your-key"
setx GROQ_API_KEY "your-key"

# 3. In the new terminal, turn the environment on again and convert your master resume
.venv\Scripts\activate
python -m resume_forge convert --master master_resume.docx

# 4. Tailor it to a job posting saved as a text file
python -m resume_forge tailor --jd job.txt --company "Acme Corp"
```

Before step 3, put your own project names and bullet counts in `config.yaml`. The results are
in `output/`. Read the `_diff.md` file before you send the resume. [Setup](#setup) has the
details, and the commands for macOS and Linux.

## Example run

This uses the made-up candidate and posting in `examples/`, and the example settings:

```powershell
python -m resume_forge --config config.example.yaml tailor --master examples/sample_resume.docx --master-json output/sample_master.json --jd examples/sample_jd.txt --skills auto --yes
```

Terminal output, trimmed (`...` marks removed lines):

```text
Header: 3 lines (name, contact, links)
Skills: 5 categories, 31 items
Experience:
  Junior Security Analyst | Northwind Data Systems | Jun 2024 - Present | 5 bullets
  IT Support Specialist | Bluegate Health Services | Aug 2022 - May 2024 | 4 bullets
...
Skills: the suggestions (--skills auto); Skills block: about 6 of 9 lines; 31 of 31 items included.
...
Building and fitting to 2 pages (pages counted and PDF made with Microsoft Word)...
Improvement loop: not run (Layer A 87.9 is at or above the target 85)

Pages: 2 (about 1.43 pages of content)
...
Truth check: passed (14 bullets, 1 AI edits, 0 fallbacks to master text)
Layer A (resume quality): 87.9 / 100, Good (Impact 40.9/45, Clear wording 31/35, Range 16/20)
Layer B (job match): 83 / 100, Strong match (best possible with your master: 83). Matches 4 of 4 required skills (4 proven in bullets), 4 of 4 preferred, 2 requirements to check: 1+ years of experience in a SOC; location (Herndon, VA).
Layer C (file check): pass
```

From the report, also trimmed:

```text
- Truth check: passed (14 bullets, 1 AI edits, 0 fallbacks to master text)

### Layer A: resume quality (never sees the JD): 87.9 / 100, Good
- Impact: 40.9 / 45
- Clear wording: 31 / 35
- Range: 16 / 20
...

### Layer B: job match: 83 / 100, Strong match

Matches 4 of 4 required skills (4 proven in bullets), 4 of 4 preferred, 2 requirements to check: 1+ years of experience in a SOC; location (Herndon, VA).

- Required skills: 76 / 80 (4 of 4 on this resume, 20.0 points each)
- Preferred skills: 7 / 20 (4 of 4 on this resume, 5.0 points each)

Requirements beside the score (they never change it):
- CHECK Years of experience: your jobs add up to 4.42 years (internships count half); the posting asks for 1+ years of experience in a SOC. Code can't tell how many of yours are in that field
- CHECK Location: the job is in Herndon, VA; add your locations to profile.yaml
...

- Splunk (required): 20 of 20, a job: "Monitored Splunk dashboards and triaged 40+ daily alerts for a 600-user environment under the supervision of senior analysts, escalating confirmed incidents through ServiceNow."
- DNS (preferred): 1.5 of 5, the skills line only: "DNS"
  - It is only listed. If you used it, a true bullet that says how earns 80% of the points from a project and 100% from a job.
...

### Layer C: file check: pass
- PASS Files open: both files open
- PASS PDF headings: 7 headings, in order
...
```

The CHECK line about the location is there because the run had no `profile.yaml`. Your results can differ, since AI answers vary
and any `profile.yaml` you have is used. The run also prints warnings about project names that
are only placeholders in the example settings.

Page 1 of the PDF:

<img src="docs/images/sample_resume_page1.png" alt="First page of the made-up sample resume for Jordan Avery" width="600">

The Skills step on the website, with the same candidate and posting (only the first groups are shown; what the AI reads
in a posting can differ from run to run):

![The Skills step of New application: each sample skill with a tick box, what the posting asks for, its evidence, and a lock on required ones](docs/images/skills_step.png)

## How it works

1. **Convert.** Code reads your master resume (.docx or .pdf) into `master.json` and checks
   that nothing was added or lost on the way.
2. **Clean the posting.** Code removes hidden text, emails, phone numbers and links from the
   job description and counts what it removed. If the posting contains your own name,
   contact details or employers, the run stops.
3. **Extract requirements.** One AI call reads the cleaned posting and lists the skills,
   duties, years, degree and other requirements. Code keeps only short terms that really
   appear in the posting and drops anything that reads like an instruction. Code then scans
   the posting for your own skill names and their aliases, so a skill the posting names is
   never missed.
4. **Tailor.** A second AI call gets that filtered list of requirements (never the posting
   itself) plus your bullets and skills. It chooses, orders and lightly edits them.
5. **Check and repair.** Code checks every proposed change (checks V1 to V19). It fixes small
   problems itself, asks the AI again only for bullets that break a truth rule, and uses your
   master text for any bullet that still fails. An optional critic call can flag weak edits and a weak summary,
   and flagged bullets also go back to your master text.
6. **Build and fit.** Code writes the document (one column, Calibri, real Word bullets, no
   tables) and tightens spacing, margins and font sizes step by step until it fits on two
   pages.
7. **Score.** Code runs the truth check and the three scoring layers described below.

### The AI agents

Cover letters and messages are written by an agent (`resume_forge/agents.py`), and other steps can work this way too: the
model gets tools, drafts, checks its own draft with the same code that checks a run, fixes what failed, and only then hands it in.

| Agent | Its tools | By default |
|---|---|---|
| Posting reader (`extraction`) | look up a term in the posting | off: one request |
| Letter writer (`messages`) | none but handing in a draft, which checks all of it | on |
| Resume writer (`tailoring`) | find the bullets that prove a requirement, check reworded bullets, replace bullets in its answer | off: one request |
| Line improver (`improve`) | try new lines on the resume | off: one request |

The critic stays a single request without tools, so that it judges the writer's work from outside.

- **The code checks still decide.** Everything an agent hands in goes through steps 5 to 7 as before.
- **Tools only read.** None can change a file or go online, and what they return is scanned for private details before it is sent.
- **Limits:** at most 8 turns and 3 answers handed in per task; then its best answer is used.
- **It costs more.** Each turn sends the task again, so expect a few times the tokens, and a wait of up to a minute on a free plan with a limit per
  minute. A model that can't use tools, or a round in which every provider fails, gets the task as one request.
- `agents:` under `llm:` in `config.yaml` names the steps that work as agents. `on` means all four and `off` none.
  Without this line, only `messages` does.
  On a free plan with a small request size, the resume writer did worse as an agent. On a real posting, the reader found as many skills
  with Qwen in one request, in a third of the time. `agent_max_turns` sets the turns.

`python scripts/ai_benchmark.py` measures both ways on your own providers, with the made-up sample resume.
`--posting-of-run RUN` compares the posting reader alone on a posting from your History; only the cleaned posting is sent.

## Truth rules

The tool may only select, order and lightly reword what is already in your master resume.

- Nothing is invented: no new numbers (including numbers written as words, such as "two" or
  "doubled"), dates, tools, employers or other names, and no results that your bullet does
  not state.
- Details are not lost: a rewrite keeps the facts, tools and commas of the original.
- Original verbs are kept: a bullet starts with your own verb or an approved verb of the
  same strength ("Analyzed" may become "Investigated", never "Led").
- Bold is used only for skill and tool names from your master skills or the posting's
  required skills, never for ordinary words like "logs" or "alerts".
- Fixed parts are copied exactly: your header, job titles, companies, dates, education and
  certifications.
- When a bullet cannot be edited within these rules, your master text is used.

## Scoring

Scoring is plain code with no AI calls. The results go at the top of the report and into
`<name>_scores.json`.

- **Truth check (pass or fail).** Code checks the final text again, bullet by bullet,
  against your master resume, along with the final document checks and any critic flags.
  If the gate fails, the .docx and .pdf are still written but end in `_UNVERIFIED`, no
  scores are given, and the run exits with code 2.
- **Layer A, resume quality (0 to 100).** This layer never sees the posting. It scores
  Impact (45), Clear wording (35) and Range (20). Strong is 90+, Good 75+, Needs work below.
  Every lost point names the bullet and the reason. A bullet with no number and no result
  costs a small share of 6 points, and the hint never asks you to add one. With fewer than 6
  bullets there is no number. File problems belong to the file check only.
- **Layer B, job match (0 to 100).** Skills only: the required ones count for 80 points and the
  preferred ones for 20, split evenly (if the posting has one group, it counts for 100). A
  skill earns the worth of its best proof: a job bullet 1.0, a project 0.8, a lab or
  certification 0.7, coursework or a project's name alone 0.5, the skills line 0.3. A
  certification the posting names counts 1.0 when you have it. One bullet proves at most 4
  requirements, two names of one skill count once, and repeating a word adds nothing. Only the whole
  name of a skill or another name listed in [docs/matching_names.md](docs/matching_names.md) matches, never one shared word: "50+ endpoints"
  is not "endpoint security", and "Security Operations" is not "operating systems". The proof says when a synonym or the
  name of a field was used ("matched via synonym: incident management = incident response"); these names are for matching only, and the AI never
  gets to write one for the other. Skills that code found in the posting are shown and not scored. With fewer than
  3 skills in the posting there is no number.
  Strong match is 75+, Good match 55+, Stretch 35+, Long shot below. The report lists every skill with
  its points, the exact line that proves it, and what would earn more.
- **Beside the job match:** years, degree, clearance, citizenship, license, work authorization, work
  setup and location are Met, Check or Can't meet, from your role dates and your `profile.yaml`. They
  never change the number. What the posting does not state is a note ("Location not stated"), not a check. Years in one field ("2+ years SOC") and a license are always a Check.
- **Layer C, file check (pass, warn or fail).** Checks on the exported files:
  the files open, file type and size, selectable PDF text, contact details in the body,
  empty Word header and footer, no tables or text boxes or images, standard section
  headings, one date format, and plain bullets. Then two text readers read the finished PDF
  (no OCR), and it is compared with the text it was made from: headings, contact details,
  every word and character, bullet markers, and reading order. A warning names the exact
  text, such as "AI" that reads as "Al". Cover letters get the same check.

These are resume-forge's own rules, not the numbers of an ATS. A real ATS reads your file into
fields, and recruiters search and filter them. Scores saved before these rules are labeled "old
scoring" and can't be compared with new ones.

**Honest improvement loop.** When Layer A is below 85, the bullets that lose points for
wording (banned words, passive voice, first person, a tacked-on clause, length) go back to
the AI with only their lost-point reasons, never the posting. A repeated opener, or a
banned one such as "Utilized", is swapped by code for an approved synonym ("Used"). A new line is kept only if it passes every truth check,
raises Layer A and does not lower Layer B; at most 2 rounds. A result at the end of a line
(", reducing ...") is joined with "and reduced ...", never cut. Weak openers such as
"Supported" are never upgraded, and nothing is added. The report shows each kept change
with "Consider updating your master with this wording", and sorts what it could not fix
into: needs a fact from you, needs a skill you do not have, and not worth fixing.
Layer C fails are only reported. Skip it with `--no-improve`.

## AI providers

Any provider with an OpenAI-compatible API works (Gemini, OpenRouter and Groq are set up in
the example config). Each step has its own ordered list of providers in `config.yaml`:

```yaml
llm:
  roles:
    extraction: [qwen, groq, gemini_backup, gemini, nemotron]
    tailoring: [qwen, groq, gemini, gemini_backup, nemotron]
    critic: [nemotron, groq, gemini]
```

The first provider is used first; the others take over on rate limits, server errors or when it takes too long. One that
fails twice in a row, in any step, is skipped for 10 minutes, unless no other provider is left to ask. One that wants a paid plan (error 402) or does not have
the model (404), or refuses your key, is passed over too, and Settings shows why. After a 402 or a refused key it is not asked again until Test connection
gets an answer from it, or, for a new key, until you start resume-forge again. The second check (`critic`) never uses a model that wrote the draft. A
provider is only marked as not supporting a feature (such as structured output) when it
says so clearly. One that refuses the temperature is asked once more without it, and is not sent one
again; the run's page then says that its wording may vary. Requests run at temperature 0 with a fixed seed, and answers are cached in
`cache/`, so running the same job again with nothing changed makes no AI calls and gives the
same resume. The report names the provider and model behind every call.

## Privacy

- **From your resume, only bullet text and skills are sent**, grouped under opaque ids.
  When the summary is on, the summary and your certification and degree names are sent too.
  Your name, contact details, employers, job titles, dates, links and schools are never sent.
- **Every request is scanned before it leaves.** If it contains an email, phone number, URL,
  street address, your name or an employer's name, the run stops. A name of one word, like "Northwind", is found as you
  wrote it and in ALL CAPITALS, but not in small letters, because it can also be an ordinary word.
- **Messages** send one or two bullets that code picks, the posting's requirement each one meets, your
  degrees (with the school and dates, without the city) and certifications as on your master, the company, the role and what you type
  in the boxes. A cover letter sends two or three matches, some with a second bullet of the same work, and also the
  requirements and duties that were read from the posting. The boxes include the recipient's title and how you know them. The recipient's name,
  your name, your employers, your profile and the posting's text are never sent; an employer is a placeholder like [job 1].
- **Bring your own cover letter** sends nothing from here. The text you copy holds your **employers' real names**, job dates, the whole
  posting and the names you typed. It leaves out your phone, email, address and links. Windows can sync copied text, if you turned that on.
- **Convert to cover letter** sends nothing. The text you paste stays in your History file, and is never used in an AI request.
- **Just want file** sends only the cleaned job posting, to the providers in your settings that read postings, and only if that posting was
  not read before. The resume and the letter you paste stay in your History file and are never sent.
- **Copy for AI chat** puts one text on your clipboard, and nothing is sent from here. It holds all your bullets, your
  approved skills, job titles, degrees (with the school and dates, without the city), certifications, your letter boxes and the posting's
  requirements. It has no contact details, employer names, job dates or posting text, and it goes through the same
  scan. Windows can sync copied text to your Microsoft account, if you turned that on in its clipboard settings.
- **The job posting** goes only to the extraction call, after cleaning. It is a public
  posting, so it is checked only for your own name and contact details.
- **An agent's tools** send back only check results, bullet ids and skill names, and each result goes through the same scan. The posting reader
  learns nothing about your resume.
- **profile.yaml is never sent.** It is read by code only, for the Layer B checks.
- **API keys** are read from environment variables and are never written to config, logs or
  output.
- Every request and response is saved under `logs/` so you can see exactly what was sent.
- Free OpenRouter models (`:free`) may log inputs on the provider's side; the tool warns you
  when you use one.

## Setup

You need Python 3 (tested with 3.14), and Microsoft Word (Windows) or LibreOffice to make
the PDF and count pages.

```bash
python -m venv .venv
.venv\Scripts\activate            # Windows  (macOS/Linux: source .venv/bin/activate)
pip install -r requirements.txt
```

Copy the two example files and fill in your own values. Both copies are git-ignored.

```bash
copy config.example.yaml config.yaml      # macOS/Linux: cp config.example.yaml config.yaml
copy profile.example.yaml profile.yaml    # macOS/Linux: cp profile.example.yaml profile.yaml
```

- `config.yaml`: providers, bullet counts, required and preferred projects, skill
  categories, project labels, and the word lists the truth checks use.
- `word_timeout_seconds` in `config.yaml` (default 120): how long Word may take to start or to make
  one file. After that the run stops with a message, and only the Word process the tool started is
  closed, never your own Word windows.
- `step_timeout_seconds` under `llm:` in `config.yaml`: how long one provider may take in a step
  before the next one is asked (75 seconds for reading the posting, 60 for the second check, 90 for the others).
- `certifications` and `broad_words` under `jd_match:`: more certification aliases, and words too
  broad to mean that a posting names a skill.
- `profile.yaml`: your answers for the hard requirement checks, with the countries you would
  relocate within. Leave an answer blank and it shows as "check" whenever a posting asks for it.
  [`docs/ai_chat_profile_prompt.md`](docs/ai_chat_profile_prompt.md) has a prompt for your AI chat app that collects these answers, and
  facts for your master resume, from what the AI already knows about you.

Each provider needs an API key in an environment variable. The quick start shows `setx` for
Windows. On macOS or Linux, use `export GEMINI_API_KEY="your-key"` in your shell profile. A
provider whose key is not set is skipped. Never put a key in `config.yaml`.

## Commands

Every command starts with `python -m resume_forge`.

| Command | What it does |
|---|---|
| `convert --master FILE` | Reads your master resume into `master.json`, and asks before saving. |
| `convert --dry-run` | Lints the master: lists wording problems without saving. There is no separate `lint` command. |
| `tailor --jd FILE` | Builds a resume for one job posting, with its report, diff and scores. |
| `score --master [--jd FILE]` | Scores your master on Layer A, or with a posting shows the best job match it could reach. |
| `score --docx FILE --pdf FILE` | Checks an exported pair on Layer C and scores the text on Layer A. |
| `cache clear [--step STEP]` | Deletes cached AI answers, after asking. |
| `history list` | Lists past runs with scores, application status and tags, newest first. |
| `history show RUN [--export DIR]` | Shows one stored run, and can write its files to a folder. |
| `history masters` | Lists the saved versions of your master. |
| `history compare A [B]` | Shows what changed between two master versions. |
| `history retailor RUN` | Tailors a past posting again with your current master. |
| `history mark RUN --status STATUS` | Records an application status, with an optional note and date. |
| `history tag RUN TEXT` | Sets your own label for a run ("" removes it). Also on the History page. |
| `history delete RUN` | Deletes a run, after asking. |
| `ui [--port N] [--no-browser]` | Opens the browser UI, on this computer only. |

### Skills review

After the requirements are extracted and before tailoring, `tailor` lists every skill in your
master by category. Each row shows whether the posting requires it, prefers it or doesn't
mention it (with the posting's matching term), its strongest evidence (job, project, lab, cert,
coursework or skills line only), whether it is locked, and a suggested include or exclude.

- Only skills the posting requires are locked, and they can't be left out.
- A tool named in a bullet that will be shown is suggested as include, but you can leave it
  out. It then stays out of Skills even though the bullet still names it.
- Posting requirements you don't have are listed as gaps. They are not on the resume. In the browser you can add one to a
  single resume, or keep it on a list to learn (see "Skills your master does not have").
- Type numbers or ranges (`5`, `3,7-9`) to switch items on or off, `r` to go back to the
  suggestions, `c` to confirm and tailor, or `q` to stop.
- The Skills section shows exactly the items you approved. The AI only orders them, and
  nothing you approved is trimmed to fit the line cap.
- Your choices are saved as `<name>_skills.json` and in the report.
- `--skills auto` skips the review and uses the suggestions. Without a terminal, the run
  stops unless you add `--skills auto`.

Options for `tailor`:

- `--skills review|auto`: review the Skills list first (the default), or use the suggestions.
- `--company`, `--tag`: text for the file names.
- `--summary on|off|auto`: include a summary or not.
- `--jd -`: paste the posting instead of giving a file.
- `--model`, `--provider STEP=NAME[,NAME]`: try another model or provider for one run
  without changing `config.yaml`.
- `--no-cache [STEP ...]`: ask the AI again instead of using cached answers.
- `--no-save-master`: convert the master in memory and never write `master.json`.

Output goes to `output/`: the .docx and .pdf, a `_report.md` (providers used, settings, page
count, requirements, skills and projects chosen, check results, repairs and scores), a
`_diff.md` with every bullet's master and final text side by side, and `_scores.json`. Read
the diff before you send the resume.

## master.json

- It is rebuilt only when your master resume changes. The previous copy is kept as
  `master.backup.json`.
- The conversion summary lists wording problems in your master bullets. Fixing them in the
  master keeps the fallback text clean. `convert --dry-run` shows the list without saving.
- If you edit `master.json` by hand, set `"edited_by_hand": true` and it will not be
  overwritten without asking.
- A .docx master is more reliable than a PDF one.

## History

Every run is saved in `history/history.db`, a local SQLite file that is never committed and
never sent anywhere. It keeps each master version, and for each run: the master version and
job posting it used (raw and cleaned), the extracted requirements, the approved skills, the
final content, all scores, the report, the diff, and a copy of the .docx and .pdf. A past run
reopens exactly as it was, even after your master changes or a later run overwrites its files.

```
python -m resume_forge history list [--company NAME] [--status applied]
python -m resume_forge history show 12 [--export folder]
python -m resume_forge history masters
python -m resume_forge history compare run:12 latest
python -m resume_forge history retailor 12 --skills auto
python -m resume_forge history mark 12 --status interview --note "phone screen" --date 2026-12-20
python -m resume_forge history tag 12 "second try"
python -m resume_forge history delete 12
```

- `compare` takes version numbers, `latest`, or `run:N` (the version run N used), and lists
  bullets added, removed and changed, skill items added and removed, and changed fixed sections.
- `retailor` tailors the stored posting again against your current master, links the new run
  to the old one, and prints both runs' scores side by side.
- `mark` keeps a dated log of application status (applied, interview, rejected, offer,
  withdrawn); `list` shows the latest one.
- `delete` asks first. It also removes the posting if no other run uses it. Master versions are
  always kept.

## Browser UI

The website covers the commands above, on this computer only (127.0.0.1). Its pages load nothing
from the internet, and only the AI steps send text out, to the providers you set.

```bash
python -m resume_forge ui [--port 8000] [--no-browser]
```

**Without a terminal:** open **Settings** once and press **Create desktop shortcut**. From then on,
double-click it to start, and press **Quit** in the page to stop. Closing the tab leaves it running.
If it is already running, the shortcut only opens the page. Messages go to `logs/ui.log`.

| Page | What it is for |
|---|---|
| **New application** | A job posting to a finished resume, in eight steps |
| **Letters** | A cover letter or message for a posting, from a resume you already have |
| **Paste from AI chat** | Check what an AI wrote in a chat, and build the files from it |
| **Convert to cover letter** | Turn a letter in plain text into a one-page .docx and .pdf (a button on Letters and Paste from AI chat) |
| **Just want file** | Turn a resume and a cover letter you wrote in an AI chat into .docx and .pdf files, with their scores (a button on Paste from AI chat) |
| **History** | Every run, with its scores, files, messages and application status |
| **Tracker** | Your applications as a table, also as an Excel file (beside List on History) |
| **Master** | Upload, edit, compare and download your master resume |
| **Skills** | Each skill with the lines of your resume that prove it, and the skills to learn |
| **Answer bank** | The answers you type on every application (Answers in the menu) |
| **Score** | Scores without making a new resume |
| **Settings** | API keys, providers, rules, your profile, backups and logs |

### New application

1. **Job posting:** paste it or pick a .txt file. Company and role are optional. If your master
   resume file changed, you see what was read from it and agree before it is used.
2. **Skills:** skills the posting requires are locked, and skills you do not have are listed in
   a group of their own, and stay off the resume unless you add them (see "Skills your master does not have").
3. **Tailor:** shows each stage as it runs. If one stops, the page says why and lets you try again.
4. **Score:** the truth check, resume quality, job match with the best score your master allows, and
   the file check, with the proof of every point. It lists what needs a fact from you, what needs a skill you do not have, and
   what is not worth fixing.
5. **Improve:** runs only when resume quality is below the target (85). It shows the old and new
   wording of each line it tried. The run is saved to History here, once.
6. **Review:** the pages of the PDF and every change from your master, word by word.
7. **Cover letter:** the AI's letter, or your own from a chat, or skip it. Short messages are below on the same page.
8. **Export:** download the .docx and .pdf, open the report, and mark the job as applied.

**Options** on the first page are for that application only: the summary, a file name tag, skipping
Improve, the AI provider of each step, and which steps ask the AI again instead of using a saved
answer.

One application is worked on at a time. One you leave before Improve is not in History yet, and
unfinished ones are lost when you quit.

### Write in an AI chat

The AI writes the content in a chat of yours, and resume-forge checks it and builds the files. After the
posting is read, it asks no AI at all.

1. On the **Skills** page press **Copy for AI chat** and paste the text into an AI chat. For a cover letter
   alone, use the button on a Letters entry.
2. Paste the whole answer on **Paste from AI chat**. You can do this days later: the copied text and the
   answer are kept in History until you delete them, or the run made from them.
3. Every line shows as passed or failed, with the reason. Change it, or press **Use master text**. Nothing is
   swapped for you. The resume can't be built until every line passes. A letter that still fails can be saved,
   and stays marked UNVERIFIED.
4. **Build the files.** Page fit, scores, Review and Export are the same as always. Improve is skipped, and the
   Score page lists weak lines with a link back.

If your master, your skills or the posting changed since the copy, the page says so and makes a new text.

### Bring your own cover letter

In the **Cover letter** step, on each run's page, and on **Letters** for older runs. No AI is asked from here.

1. **The request.** Fill in why this company (or tick "find one"), why this role and who it goes to, all optional. The
   text below the boxes follows them. It holds the company, role and location, your boxes, the posting as you pasted it, and
   the run's resume as plain text. Press **Copy** and paste it into a chat of yours. The boxes are kept with the run.
2. **The letter.** Paste it. From here it is the same as Convert to cover letter below.

If you wrote the letter already, press **I already have the letter** on the first screen. It saves the boxes and goes straight
to the second. The company and role come from the run. For another company or role, use Convert on Letters.

**Export** then lists the resume and the letter together. If the resume did not pass its checks, both screens warn you, and
nothing is blocked.

### Skills your master does not have

The Skills step shows them in the group "Not in your master", with two choices each:

- **Add to my learning list** keeps it under "Skills to learn" on the Skills page, and changes nothing on the resume.
- **Add to resume** puts it in the skills section of this resume only, in the category it fits best. You are asked once per
  application, because your master does not prove it. It goes on the learning list too.

An added skill is never used anywhere else: not by the AI, not in bullets, bold terms, the summary, cover letters or messages, and not
in the text for the AI chat or in Bring your own cover letter. Your master does not change, and re-tailoring starts without it.

- The run's status then reads "Verified, 1 skill added without proof" in History, on its page, in Review and Export, and in the report.
  "Verified" alone always means that everything came from your master.
- In the job match it counts as the skills line only (0.3). The best possible score still counts only your master, so the score of such
  a resume can be above it. The report says so.
- **Skills to learn** counts how many different postings asked for each skill and marks the ones that are on a resume already.

### Just want file

For a resume, a cover letter or both that you wrote in an AI chat. The files are built from your text as it is, and the
resume is checked against your master and scored like a normal run. **The check and the scores never change your text and never stop
the files.** There is no Improve: fix the text in the chat and make it again. The resume needs this format, with an optional SUMMARY at the top:

```
SKILLS
Category: item, item
EXPERIENCE
Title | Employer | Location | Dates
- bullet
PROJECTS
Name | label or tools | link
- bullet
```

- `**term**` marks bold. Code fences and text outside the sections are ignored, and the page lists what was left out. If a line
  can't be read, nothing is built and the page shows the line, its number and what is wrong.
- Your contact header, certifications and education always come from your master. A project without a link gets the one your
  master has for a project of the same name.
- The sections come in the order of every resume: Summary (if you have one), Education, Certifications, Technical Skills,
  Professional Experience, Projects.
- It has at most two pages, or as many as `max_pages` in `config.yaml` allows. Code tightens it step by step and stops as soon as it fits: the spacing, the side margins (down to
  0.5 inch), the top and bottom margins (down to 0.4 inch), then the text size (down to 10 pt, with the headings). If that is
  not enough, the page says how many lines to cut. Nothing is ever left out by itself.
- The cover letter is made the same way as in Convert to cover letter.
- Notes only, which never block: skills that are not in your master (first), dashes, exclamation marks, banned words, bullets over 30
  words, a verb that starts more than two bullets, and bullet or project counts that differ from your settings.
- **Scores:** paste the job posting too, and you get resume quality, job match and the file check, by the same code as a run. A posting
  that was read before is not read again, so the same posting gives the same job match. Without a posting, or if it can't be read,
  you still get the files, and the page says "Not scored" and why. **Score again** checks and scores without making the files again.
- **The check** puts each bullet beside the closest one in your master and lists new numbers, names and results, lost details and
  stronger verbs. Job titles, employers, dates, project names with their labels, and the summary are checked too. A project may have
  its full name, its short name under *Short names* in Settings (`project_display_names`), or the part before the colon. A label may
  be the master's or the one under *Labels* (`project_labels`).
- **Status:** "Verified" if everything matches, or "Unverified, N lines to check". "N skills added without proof" counts skills that are
  nowhere in your master, bullets included. Each counts like the skills line in the job match (0.3), even if a pasted bullet names it.
  They go on your learning list only if you press the button.
- **Letter check:** word count, 4 or 5 paragraphs, dashes and exclamation marks. Only warnings. The banned phrases are in the [Writing check](#writing-check).
- It is saved in History as "Just want file", with its status and scores. Entries from before the scores stay as they were. Editing the
  text makes a new entry and keeps the old one. If a file of that name is in your output folder already, `_2` is added.

### Convert to cover letter

For a letter you wrote in an AI chat, in plain text. Paste it, check the company and role, and add a recipient's
name if you know it. No AI is asked, nothing is sent, and **the facts are not checked against your master**.

- A greeting, sign-off, date and contact details in the text are taken out, because the letter gets its own. The page
  lists what was removed. The rest stays as you pasted it, and only spaces and line breaks are cleaned up.
- It gets the header of your resume, today's date, "Dear [name]," or "Dear Hiring Manager,", and "Sincerely," with your name.
- If it is longer than a page, code tightens it step by step and stops as soon as it fits: the space between
  paragraphs (10 to 4 pt), line spacing (1.15 to single), margins (1 to 0.6 inch), then the text size (11 to 10.5 pt, with
  the header and sign-off). If that is not enough, the page says about how many words to cut.
- Notes only, which never block: dashes, exclamation marks, a length outside 275 to 375 words, more than one
  page, and an employer name that is not written as on your master.
- It is saved with the run, or as a letter of its own, marked "Cover letter from AI chat, not source-checked". The
  pasted text is kept, so you can edit it and make the files again.

### Writing check

A box on every result page, with a pill in History ("3 writing signs", red with a leftover). It points at signs of AI writing, after
Wikipedia's guide. No AI is used, your text is never changed, and it never changes a score or a status.

- **Leftovers** (red): placeholders like [Company Name], "XX" or example.com links, chatbot lines like "I hope this helps" in pasted text,
  and Markdown in a letter. Before files are made from such a text, you are asked: **Go back and fix** or **Build the files anyway**.
- **AI wording** (amber): the "Avoid" list of `docs/cover_letter_rules.md`, sentences that end in ", highlighting ...", the same list of three
  twice, "not X, but Y", a spaced hyphen as a dash, and "reflects" or "demonstrates" said about the company. A letter you pasted also shows
  the banned words here.
- **Notes** (grey): a letter without a colon, semicolon or parentheses. They don't count in the pill.
- In a resume only words that are not in your master's bullet count, and the names of added skills. **bold** is expected there.
- The AI is asked to avoid these words too, but a letter is never written again because of them.

### Answer bank and application questions

**Answers** in the menu holds what you type on every application: years, start date, notice, relocation, links, and your own extra
items, each with a note and a **Copy** button. Degrees and certifications are read from your master. It is all in `answers.yaml`, which is
git-ignored. Work authorization, sponsorship, clearance, salary and the voluntary questions are **Private**: hidden until you press Show.
No answer of the bank is ever sent to an AI, put in Copy for AI chat, or written to a report or a log.

Every History entry has **Application questions**: the question, its limit, and the answer you sent.

- The counter counts as a browser's box does: every character with spaces, a line break as 1, most emoji as 2. Words are what stands
  between spaces. Amber from 90% of the limit, red over it, with how much to cut.
- **Paste answers from AI chat** reads a numbered list with each answer in its own code block and a count line below it. Only the text in the
  block is the answer. You check what was found before it is saved.
- Warnings only: the writing check, and what differs from your Answer bank (years) or from the master that entry used (dates, GPA,
  certifications, job titles, skills added without proof). They read words, not meaning, so check them yourself.
- A private question says "Check this one yourself". An export has only its question.
- **Copy for AI chat** can add the questions with their limits, never an answer, and never a private question. On the Skills page, type
  them under Application questions; they are saved with the run once it is built.
- The Tracker's **Answers** column has the count, linked to the entry.

### Letters

For when you only need a letter or message. Paste the posting (or pick a .txt file), then choose where
the facts come from:

- **A past run** that passed its checks. It is the default when there is one for this company.
- **Your master:** code picks the strongest matches from all of it.
- **A finished .docx or .pdf:** every line is compared with your master. A bullet counts if it is on the
  master or passes all the bullet checks against its closest one. The rest are listed and never used.
  The file is not kept, only its name and the lines used.

Then the same Letters and messages page opens as for a run. The posting is read as in New application and the
answer is kept, so tailoring it later does not ask again. Letters are in History, and a run and the
letters of the same posting link to each other. Deleting a run keeps them.

### History

Filter by company and status, show runs, letters, Just want file entries or everything, and open a run for its scores, report, changes, posting and files.
There you can record an application status, write a message, **Re-tailor** the same posting with your
current master (the old and new scores are shown side by side), **Export** everything as one .zip, or
**Delete** the run. Delete first lists what goes and what stays. Master versions always stay.

#### Tracker

**Tracker**, beside **List** at the top of History, is a spreadsheet of your applications. Each job gets one row when its files are
made, whichever way you make them, and making them again updates that row. Entries count as the same application when they are from
the same run, or have the same company, role and job link. Without a link on both, they count when only one row fits and the
locations match or one is empty.

- **Job link**, **Source** and **Location** are optional boxes on the forms. Tracking codes, like `utm_source`, are taken out of the link. The source comes from the link's website until you pick
  one. The location is filled in only when the posting names exactly one place. You can change all three on the entry's page.
- **Follow-up date** (7 days after the date at first) and **Notes** are edited in the table and save themselves. The other columns
  come from History. Rows with a follow-up date of today or earlier are highlighted.
- Sort by any column, search, and filter by source, company, follow-up or date.
- The same table is kept in `tracker/applications.xlsx`, which is never committed. Follow-up dates and notes you type in Excel are
  read back before the file is written. If a cell was changed in both places, the newer one is kept and a warning shows both.
  Changes to other columns and rows you add in Excel are not read. A dated copy of the file is kept in `tracker/` instead.
- While the file is open in Excel it can't be written. Nothing is lost: it is written on the next build, or with
  **Rebuild tracker from History**.

### Master and Skills

- **Upload** a .docx or .pdf. You see what was read and what differs before anything is saved.
- **Edit** every part, with notes about the wording beside each line, a preview as Word and PDF, and
  a list of the changes before you save. Names, titles and dates are stored exactly as you type them.
- Every save is a new version. You can compare any two, use an old one again, and download the
  current one.
- **Skills** shows the strongest proof of each skill. It changes nothing in your master. The only thing you can edit there is
  the list of skills to learn.

### Score

Your master alone, your master against a posting (the best job match it can reach), or a finished
.docx and .pdf. Only reading a posting uses the AI.

### Letters and messages

A cover letter, cold email, LinkedIn connection note, LinkedIn message, referral ask or follow-up,
from any run whose resume passed its checks, or from the Letters tab. **Nothing is sent for you.**

- The cover letter follows [docs/cover_letter_rules.md](docs/cover_letter_rules.md): 275 to 375 words from the two or three
  strongest matches, on one page. Code adds the sentence on where you can work, from your profile.
- The short types follow [docs/message_rules.md](docs/message_rules.md). The page shows the one or two
  strongest matches before you write. With none, it says the message may not be worth sending.
- A text that fails its checks is sent back to the AI once, with the failed checks. The second text goes through
  the same checks, and the page shows that this happened and what the first text was.
- Work is told with the job it was done in ("At [job 1], I" or "As a Network Analyst, I"), never "in that role".
  The ask is the last sentence before the thank-you.
- "I am a Network Analyst" passes only if that job's dates end in "Present". Otherwise the message opens with what is
  current, such as a degree you finished in the last twelve months, and past jobs stay in the past tense.
- Exclamation marks, words like "recently", adjectives about you, "Help Desk" as the job you want and the
  banned phrases mark a message UNVERIFIED. The length, a missing thank-you and more or less than one ask, or
  the same ask as in your last message to that person, are style notes.
- Code writes the greeting, your name, the subject and, for emails, your LinkedIn and portfolio links.
  A referral ask to someone you know ends with "Thanks," and your first name.

- Say why this company, why this role, and who it goes to. Every box is optional. With empty boxes
  the text says nothing about the company.
- Each sentence is shown beside the resume line or box it comes from, and code checks it against only
  those. A new number, tool, name, result or company fact, or a job title you did not have in that
  job, marks the message UNVERIFIED. The checks do not catch every change of meaning.
- The text can name your employers, but the AI never sees the names. It gets [job 1], [job 2] and so
  on, and code puts the real names in after the checks. Write an employer's name in a box as it is on
  your resume: a short form or nickname is not recognized. Legal endings such as Ltd. or Inc. are left
  out in letters and messages only.
- You can edit the text. It is checked again without AI, and again with the current rules whenever
  you open it.
- A cover letter also becomes a .docx and .pdf with your resume's header. The rest have a Copy
  button, and the email types can open as a draft in your mail app with no address.

### Settings

- **API keys:** set or missing, never the key itself, and how to set a missing one. A key you save in
  Windows while the site runs is used without a restart. **Test
  connection** reads the provider's list of models. It sends no resume text and uses no tokens,
  except for a provider with a reasoning effort or a token limit: then it asks for a one-word answer to
  see whether they are accepted.
- **Optional, per provider:** seconds to wait, reasoning effort (only the values the provider documents for the
  model) and most tokens in one answer. An empty box shows what is used instead.
- **Forms** for the providers and models of each step (also letters and messages), resume rules, aliases and word lists, and your profile.
  Each save is checked with the rules a run uses, changes only those lines of the file (your comments
  stay), and keeps the previous file beside it. Anything that looks like a key is refused, and a new
  provider address asks first, because your key is sent there.
- **Your profile** answers the hard requirements of a posting. If you would relocate, you can list the
  countries. A job outside them, or in a place whose country is not clear, shows Check.
- **Maintenance:** back up and restore the history (the newest 10 backups are kept), clear saved AI
  answers, and read the recent logs. It warns when the backup folder is inside OneDrive.
- If `config.yaml` is missing or broken, the browser opens here with the reason and can start again
  from the example. Your old file is kept.

### Keyboard, scaling and motion

Every page works with the keyboard alone: Tab shows where you are, the first Tab offers to skip the
menu, and Escape closes a dialog. The pages fit Windows scaling of 125% and 150%, also on a small
laptop screen, and in a window as narrow as a phone. A run
shows page 1 of its real resume with the proven skills underlined, and in a wide window History shows
the one of the run you point at beside the list. Each small block is a skill the posting asks for: filled is proven, pale is only
listed, and an outline is missing. While work runs, a 3D scene acts out the current stage, and
buttons say what they are doing. Nothing moves when Windows is set to show no animations. The theme follows the Windows
setting (System) until you pick Light or Dark, and your choice is remembered.

## Files that are never committed

`.gitignore` excludes `master.json`, `master.backup.json`, `config.yaml`, `profile.yaml`, `answers.yaml`,
`.env`, every .docx and .pdf except `examples/*.docx`, every .xlsx, and the `output/`, `logs/`, `jobs/`,
`cache/`, `history/` and `tracker/` folders.

## Tests

```bash
python -m pytest
```

The tests use fictional data. A few also use your own `master.json`, job postings in
`jobs/` or Microsoft Word, and skip when those are not present.

## License

MIT. See [LICENSE](LICENSE).
