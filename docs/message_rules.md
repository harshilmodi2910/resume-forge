# Message content rules

These are the rules for the cold email, LinkedIn connection note, LinkedIn message, referral ask and follow-up, word for word as they were given for step 16a. The cover letter has its own rules in `cover_letter_rules.md`. The answers at the end settle the open questions of the plan.

## Part 2: Message content rules (cold email, LinkedIn connection note, LinkedIn message, referral ask, follow-up)

Inputs: keep the existing boxes (recipient name and role, how I know them, why this company, earlier message for follow-ups). The background comes from the resume source's bullets, plus my degrees and certifications exactly as on the master, without the city (send those too). Code picks the one or two strongest matches between the posting's requirements and my bullets: required before preferred, job evidence before project, lab and coursework, never weak evidence. The AI gets only those, not every bullet.

What every message does:

- The first sentence says who I am and why I'm writing to this person.
- One or two facts as proof, never a resume summary.
- Exactly one small ask: a quick chat, whether they're the right person, a referral, or a pointer to the right contact. Never ask for a long call or a job directly on a first message.
- "How I know them" and "why this company" get one sentence each when filled. Otherwise, nothing about the company beyond its name and the role.
- It ends with the ask, a short thank-you and my name.

Per type:

- Cold email: 90 to 140 words. Code writes the subject as the role plus my strongest match, e.g. "SOC Analyst I role: Security+ and Wazuh home lab".
- LinkedIn connection note: under 300 characters including spaces and names. One reason to connect. No pitch, no links.
- LinkedIn message: 60 to 100 words, conversational.
- Referral ask: 80 to 130 words. How we know each other in one line, the role, one or two matches, and an ask that's easy to decline.
- Follow-up: 40 to 70 words. Mention the earlier message and when it was sent (from "Mark as sent"), add one new fact if there is one, and repeat the ask lightly.

Update the word limits in config to these.

Code adds: the greeting, my name, and for emails a signature with my LinkedIn and portfolio links from the master's contact lines. Nothing from the AI.

New checks (failures mark it UNVERIFIED unless noted):

- exactly one ask (a style note if not)
- no exclamation marks
- no time words like "this week", "today" or "recently" unless the date comes from "Mark as sent"
- no adjectives about me ("detail-oriented", "hardworking", "fast learner")
- "Help Desk" never used as a target title
- the connection note limit stays enforced

Add to the banned list for messages: "I hope this email finds you well", "I am writing to express", "thrilled", "excited to apply", "passionate", "self-starter", "synergy", "delve", "spearhead", "dynamic", "fast-paced", "proven track record", "results-driven", "aligns with", "I believe I would be a great fit", "welcome the opportunity", "humble request", "Dear Sir/Madam", "just following up", "touch base", "circle back".

Keep all existing truth and style checks: titles, supervision wording, no new facts, employer placeholders, no em dashes, no wrap-up lines, no parallel short pairs.

False alarms: common words like "experience", "role", "skills", "team", "work", "help" and "thanks" don't need a source. The ask sentence may use ordinary words but no facts.

Rules everywhere: local only, key-shaped text refused, employer names hidden behind placeholders, nothing sent for me.

## Answers to the open questions

1. A certification the posting requires ranks beside job evidence and goes first in the subject.
2. For a Help Desk posting, say "the open role at [Company]", and add the posting's job ID or requisition number to the subject if it has one. Never "Help Desk" and never a made-up title.
3. Signature: LinkedIn and my portfolio, no GitHub.
4. Yes, an uploaded line counts if it passes all the bullet truth checks against its closest master bullet.
5. Don't keep the uploaded file, only its name and the lines used.
6. With no strong match, the page says so and suggests the message may not be worth sending. The message then uses only my degree and certifications.
7. The connection note has no name. A LinkedIn message ends with my first name only. Emails and referral asks end with my full name.

## Writing fixes after the first real messages (2026-12-26)

They come after the rules above and win where they differ.

- One automatic retry: send a failed message back once with the exact failed checks and the sentences involved. The result goes through the same checks, and the page shows that a retry happened.
- "In that role" check: a sentence citing a bullet must frame it as past work in that job ("At [job 1], I...", "As a Network Analyst, I..."), never "in that role", "in this role" or anything that could mean the target job.
- Order: the ask is always the last sentence before the thank-you.
- Vary the ask: give the prompt several natural ask patterns per type, and add a style note when the ask matches the previous message to the same recipient word for word.
- Referral asks to someone I know: "how I know them" comes in the first or second sentence, the tone is warmer, and the sign-off is "Thanks," plus my first name. The links stay.
- Connection note: one reason to connect plus a short ask to connect.

## Second round of fixes (2026-12-26)

- Present-tense titles: "I am a [title]" or "I'm currently a [title]" is only allowed when that job's dates end in "Present". Otherwise, the opener leads with what's current (for example, that I recently finished my degree), and past jobs are described in the past tense.
- Repetition: a style note when an employer name or placeholder phrase ("At [job 1]") appears twice in a short message, or when the closing thank-you is word for word the same as the previous message to the same recipient.
- Openers and thank-yous: several natural opener and thank-you patterns per type, and never start with "I am a [title] reaching out".
- Company sentence: when "why this company" is used, the sentence must connect it to why I'm writing, not stand alone.
- "Recently" is allowed only for a degree that ended in the last twelve months. This limit was chosen while building.
