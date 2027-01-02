"""Cover letters and short messages from a finished run or a Letters entry (docs/ui_plan_v2.md, sections 8 and 9).

For the five short types (docs/message_rules.md) the AI gets one or two matches picked by code, your degrees and
certifications, the company, the role and your own boxes. For a cover letter (docs/cover_letter_rules.md) it gets two or
three matches and the requirements and duties that were read from the posting. It never gets the posting itself, a name of a
person, your contact details, your profile or your employers: code adds the greeting, your name and the sentence on where you can work. An employer is [job 1], [job 2] and so on in everything that
is sent; code puts the real name in after the checks. The AI returns sentences, each with the ids
of its sources.

Every sentence is then checked here, against only the sources it names: no new number, date, tool,
name, result or stronger ownership, and hardly any word its sources do not have. A sentence with
no source, or about the company, may use only plain linking words. A failed check makes the item
UNVERIFIED. The AI is then asked once more, with the failed checks, and never again. Code catches new facts and words, not every change of
meaning, so the report puts each sentence beside its source."""
from __future__ import annotations

import json
import re
import zlib
from dataclasses import asdict, dataclass, field, replace
from datetime import date
from pathlib import Path

from . import agents
from .build import author_from_header
from .jdmatch import JDMatcher
from .matches import HELP_DESK, OPEN_ROLE, find, for_letter, for_subject, job_id, proofs, strongest
from .progress import say
from .rules import DASHES, LETTER_AGAIN, MESSAGE_AGAIN, MESSAGE_SCHEMA, STRONG_OWNERSHIP, banned_in_message, frameworks_in, message_prompt, wording_issues
from .scoring.match import _MONTH_YEAR, _NOW, _SURE, MONTHS, STATES, _degree_level
from .textutil import words_said
from .validators import (OWNERSHIP_WORDS, VERB_SYNONYMS, TruthRules, _has, _result_root, new_fact_problems,
                         hidden_chars, new_outcomes)

KINDS = {"cover_letter": "Cover letter", "cold_email": "Cold email", "connection_note": "LinkedIn connection note",
         "linkedin_message": "LinkedIn message", "referral_ask": "Referral ask", "follow_up": "Follow-up"}
SAME_ASK = "the ask is word for word the one in your previous message to this person"
SAME_THANKS = "the thank-you is word for word the one in your previous message to this person"
LINKEDIN = ("connection_note", "linkedin_message")
MINE = ("cert", "degree")           # kinds of source that belong to no job
NO_WORK = ("note", "sent", "jobs", "posting", "profile", *MINE)      # kinds that tell no work of yours
_LETTER_STEPS = """
- Hand in your first draft early: `submit` runs every check on it, and names the sentences that fail and why. Change those, follow
  what `could_be_better` says, but never by adding a fact, and hand in the whole text again.
"""
BOXES = {"why_company": "Why this company", "why_role": "Why this role", "anything": "Anything else",
         "to_role": "Recipient's title", "how": "How you know them"}
PROFILE = "profile"                 # the source of the one sentence that code writes, and who wrote it
NOW = "job_now"                     # the job you have now, when no match is from it
LONGER = "the letter takes more than one page"
LETTER_BOXES = ("why_company", "why_role", "anything")
CHAT = "AI chat"                    # stands as the provider of what was pasted (external.py)
SENT = "sent"                       # the source for the day an earlier message was sent
MAX_BOX = 2000                      # characters in one box

DEFAULT_LIMITS = {"cover_letter": [275, 375], "cold_email": [90, 140], "linkedin_message": [60, 100], "referral_ask": [80, 130],
                  "follow_up": [40, 70], "connection_note": 300, "max_new_words": 3}

# Plain words that link facts and state none. Anything else must come from a source.
LINKS = set("""
a about above addition additionally after again all alongside also although am an and any apply applied applying application applications are area as
ask asked asking asks at attach attached available back be because been before being below best between both brief
briefly but by call can chance chat closely come connect connected connecting connection consider consideration contact
conversation could current day days describe described describes detail details did directly discuss do does doing done
during each earlier either else every example few find fit follow followed following for forward from gave get give given
glad go goes had happy has have having hear hello help here hi hiring how i if in include included includes into is it
its job just keep kept kind know last later learn let letter like line link list listed longer look looking made make
makes making manager match matches may me mean meant meet mention mentioned message might mind minute minutes moment more
most much my myself name need needed needs new next no not note now of off on once one only open opening or other our out
over part past per person place please point position possible inside outside plus set still currently besides along instead around post posted posting previous previously question questions
read reach reaching reason recent recently refer reference referral related relates relevant reply request require
required requirement requirements requires respond response resume review right role same saw see should send sending sent share
short show shows similar since so some someone something soon speak spend such talk team tell than thank thanks that the
their them then there these they thing things this those through time to today together too took toward under until up us
use used uses using useful want was way we week weeks well went were what when where whether which while who whose why
will with within without word work worked working would write writing written wrote yes yet you your yours
""".split())

# What a sentence may say only if your own box says it.
FEELINGS = """admire admired admiration appreciate appreciated aspire attracted believe captivated care compelled curious
deeply delighted dream drawn eager eagerly enjoy enjoyed enthusiasm enthusiastic excite excited excitement exciting
familiar familiarity fan fascinated fond grateful honored hope hoping impress impressed impressive inspire inspired
inspiring interest interested interesting keen long love loved motivated motivation passion proud reputation respect
respected thrilled mission values culture vision leading leader great amazing excellent outstanding renowned
well-known""".split()
OVERCLAIMS = """advanced certified daily decade decades deep degree expert expertise extensive extensively fluent master
mastered proficient proficiency promoted promotion proven seasoned skilled strong strongly thorough years year""".split()
_COMPANY = re.compile(r"\byour (?:company|organi[sz]ation|firm|business|mission|team|group|department|work|people|"
                      r"clients|customers|products?|services?)\b|\byou(?:'re| are| have| do| offer| build| provide)\b", re.I)
# Statements made only of plain words: "Your team needs help", "I know your company"
_TEAM = r"your (?:company|organi[sz]ation|firm|business|team|group|department|people)"
_DOES = r"(?: \w+ly)? (?:is|are|has|have|needs?|wants?|does|do|makes?|works?|helps?|uses?|goes|keeps?|knows?|gives?|gets?|must)\b"
_KNOWS = re.compile(r"\b(?:know|knew|known) (?:your|of your|about your|you)\b|\bfollow(?:ed|ing)? (?:your|you)\b", re.I)
_ABOUT_ME = re.compile(r"\bI(?:'ve| have| had| bring| worked| did| was| am| hold| know| use| used| can)\b|\bmy (?:experience|background|"
                       r"skills|work)\b", re.I)
_ASKING = re.compile(r"\b(?:could|can|may|might|would) (?:you|we|i)\b|\bI(?:'?m| am) (?:writing|applying|reaching|following)\b", re.I)
_ACTION = re.compile(r"\bI(?:'ve|'d)?(?: (?:have|had|also|then|later|first|now|would|could|can|still|currently|\w+ly))* ([a-z]+)")
_ONE = re.compile(r"\bone\b", re.I)             # "one project", "each one": an article here, not a count
_JOB_WORDS = re.compile(r"\bon the job\b|\b(?:in|at) my (?:\w+ )?(?:job|role|position)\b|\bat work\b|\bprofessional(?:ly)?\b|"
                        r"\bproduction\b|\bemployers?\b|\bcustomers?\b|\bclients?\b", re.I)
_WRAP_UP = re.compile(r"\b(?:in conclusion|in summary|in short|overall|ultimately|all in all|to sum up)\b|\bI(?:'m| am) "
                      r"confident\b|\blook(?:ing)? forward\b|\b(?:would|will) (?:be|make) (?:me )?an? (?:\w+ )?(?:fit|asset|addition)\b", re.I)
_WORDS = re.compile(r"[A-Za-z][A-Za-z']*")
_SPLIT = re.compile(r"(?<=[.!?])\s+")
_MINE = ["I", "I'm", "I've", "I'd", "I'll"]
_JOB = re.compile(r"\[\s*job\s*#?\s*(\d+)\s*\]", re.I)            # an employer, in all that is sent
_BARE_JOB = re.compile(r"\bjob #?\d+\b", re.I)
SAME = "same_employer"              # the source for two or more jobs at one employer
_SAME = re.compile(r"\bsame (?:company|employer|firm|organi[sz]ation|place)\b", re.I)
# Between two job titles: which of them came first?
_BACKWARD = re.compile(r"\b(?:before (?:that|this)|after(?! that| this)|previously|earlier|formerly|started)\b", re.I)
_FORWARD = re.compile(r"\b(?:then|later|next|before|after (?:that|this)|moved|became|to)\b", re.I)
_ENDINGS = r"(?:[\s,]+\(?(?:(?:Pvt|Private|Pte|Pty|Ltd|Limited|Inc|Incorporated|LLC|LLP|PLC|Corp|Corporation|GmbH|pvt|ltd|inc|llc)\b\.?)\)?)*"

# The rules for the five short types (docs/message_rules.md)
PLAIN = set("""experience experiences skill skills background quick call calls free willing comfortable understand easy decline worry
worries pressure busy totally completely fine okay email colleague colleagues direct pointer pass along simply feel submit suggest introduce
introduction advice insight insights convenient offer considering decide passing pointing sharing referring linkedin regarding concerning
opportunity internal appropriate provide appreciate grateful guidance better handle handles patience moment""".split())
_TIME = re.compile(r"\b(?:today|tonight|tomorrow|yesterday|recent|recently|lately|just now|these days|nowadays|earlier this (?:week|month|year)|"
                   r"(?:this|last|next|past|coming) (?:few )?(?:days?|weeks?|months?|years?|mornings?|afternoon|evening|weekend|spring|summer|fall|"
                   r"autumn|winter|monday|tuesday|wednesday|thursday|friday|saturday|sunday)|"
                   r"(?:\w+ )(?:days?|weeks?|months?|years?) ago)\b", re.I)
_PRAISE = re.compile(r"\b(?:detail[- ]oriented|detail[- ]focused|hard[- ]?working|hard worker|(?:fast|quick|eager|lifelong) learner|"
                     r"(?:self|highly)[- ]motivated|self[- ]driven|team player|problem[- ]solver|go[- ]getter|diligent|dependable|adaptable|"
                     r"proactive|ambitious|meticulous|conscientious|resourceful|versatile|enthusiastic|talented|trustworthy|"
                     r"(?:strong|great|good|excellent) communicator)\b", re.I)
_PRAISE_OF_ME = re.compile(r"\b(?:I am|I'm|I have been|as an?|me an?)(?: \w+,?){0,2} (organi[sz]ed|driven|dedicated|reliable|creative|curious|"
                           r"analytical|skilled|careful|thorough|motivated|experienced|committed|innovative|focused|strong)\b", re.I)
_LINK = re.compile(r"https?://|\bwww\.|\b[\w-]+\.(?:com|org|net|io|dev|me|edu|co)\b", re.I)
# A sentence about the company that also says why you write
_SAYS_WHY = re.compile(r"(?=.*\b(?:I|I'm|I'd|I've|my|me)\b)(?=.*\b(?:because|since|why|appl(?:y|ying|ied)|writing|wrote|role|position|opening|reach(?:ing)? out)\b)", re.I | re.S)
_THANKS = re.compile(r"\bthank(?:s|\b)(?! to\b)", re.I)
# Words for a past job that a reader may take for the job you want
_THAT_ROLE = re.compile(r"\b(?<!interested )(?:in|at|during|from|within|on|under|throughout|as part of|since) (?:that|this|the|the same|such an?) "
                        r"(?:same )?(?:role|position|job|post|opening|opportunity|vacancy|capacity)\b(?! (?:of|as)\b)", re.I)
_REQUEST = re.compile(r"\?|\bplease\b|\blet me know\b|\bwonder(?:ed|ing)? (?:if|whether)\b|\bI appreciate any\b|\bI(?:'d| would) (?:\w+ )?(?:appreciate|be (?:\w+ )?(?:grateful|glad|happy)|like to (?:connect|ask|talk|chat))\b", re.I)
_DECLINE = re.compile(r"\b(?:no (?:problem|worries|pressure)|understand|say no|decline|don't feel|do not feel|don't worry)\b", re.I)
_FINISHED = re.compile(r"\b(?:earned|completed|graduated|finished|received)\b|\b(?:hold|have) an? (?:master|bachelor|degree|ms\b|bs\b|be\b)", re.I)
_STUDYING = re.compile(r"\b(?:completing|finishing|pursuing|studying|student|working (?:on|toward|towards))\b", re.I)
_WEB = re.compile(r"(?:https?://)?(?:[\w-]+\.)+[a-z]{2,}(?:/[^\s|]*)?", re.I)


# The rules for the cover letter (docs/cover_letter_rules.md)
LETTER_PLAIN = set("""another priority priorities focus focuses central matter matters duty duties task tasks support supports position great deal kind
practice prepared prepare fits career year years grateful bring brings company employer""".split()) - {"year", "years"}
_THERE = re.compile(r"^there,? I\b", re.I)
# A part of a sentence that starts to talk about you, and one that turns to the posting or the reader
_I_PART = re.compile(r"(?:(?<=[,;:])\s+|\s+)(?=(?:and |but |so |because |since |while )?(?:(?:at|as|in|on|with|during) [^,;]{1,60},? )?(?:I|I'm|I've|I'd|my)\b)")
_THEIR_PART = re.compile(r"(?:(?<=[,;:])\s+|\s+)(?=(?:and |but |so |because |since |while |as )?(?:where|which|whose|your?|(?:the|this|that) (?:role|posting|position|job|team))\b)", re.I)
_OF_ME = re.compile(r"\b(?:I|I'm|I've|I'd|I'll|my|me)\b")
_OF_JOB = re.compile(r"\b(?:role|position|posting|opening|job|team|you|your|company|asks?|calls? for|requires?|needs?|lists?|names?|priorit(?:y|ies)|dut(?:y|ies))\b", re.I)
_TO_ROLE = re.compile(r"\b(?:role|position|job|opening|posting|duty|duties)\b", re.I)
_PROMISE = re.compile(r"\bI(?:'ll| will| would| can| could|'d)\b(?: \w+){0,3}? (?:deliver|reduce|improve|strengthen|protect|secure|bring|add|help|contribute|"
                      r"ensure|increase|save|raise|cut|boost|drive|solve|prevent|make|support|close|build|keep|provide|lead)\b", re.I)
_DOING = re.compile(r"\bI(?:'m| am) (?:(?:currently|now|still|also|often|regularly) )?(?!applying|writing|asking|looking|hoping|reaching|open)(\w+ing)\b", re.I)
_WATCHED = re.compile(r"\bunder (?:[\w-]+ ){0,3}supervision\b", re.I)
_NOT_JUST = re.compile(r"\bnot (?:just|only|merely|simply)\b[^.?!]*\bbut\b", re.I)
_WAY_NEVER = re.compile(r"\bin (?:a|the) way\b[^.?!]*\bnever\b", re.I)
_MORAL = re.compile(r"^(?:that|this|it|which)(?: \w+)? (?:is|was) (?:what|how|why|where)\b|\btaught me\b|\bthe lesson\b|"
                    r"^(?:good|strong|clear|careful|every|real|great|solid)\b[^,;]*\b(?:starts?|begins?|is|are|matters?|comes?|depends?|means?)\b", re.I)
_WELCOME = re.compile(r"\bwelcome (?:a|the) (?:\w+ )?(?:chance|conversation|call|chat|talk)\b", re.I)


def signature_links(master: dict) -> list[str]:
    """LinkedIn and the portfolio from the master's contact lines, never GitHub."""
    texts = [w for line in (master.get("header") or [])[1:] for part in re.split(r"\s+\|\s+|\t|\s", line) if "@" not in part
             for w in _WEB.findall(part)]
    for x in master.get("header_links") or []:
        said, url = str(x.get("text") or ""), str(x.get("url") or "")
        if re.match(r"https?://", url, re.I):
            texts.append(said if _WEB.fullmatch(said) else url)
    texts = list(dict.fromkeys(re.sub(r"^https?://(?:www\.)?|/$", "", t, flags=re.I) for t in texts))
    mine = [t for t in texts if re.search(r"linkedin\.com/|/in/", t, re.I)]
    other = [t for t in texts if t not in mine and not re.match(r"(?:www\.)?github\.com\b", t, re.I)]
    return mine[:1] + other[:1]


# "City, ST" and "City, Region, Country" in a degree or certification line
_SCHOOL = r"(?:University|College|Institute|Tech|School|Academy|Polytechnic|Department|Faculty)"
_TOWN = rf"(?!{_SCHOOL}\b)[A-Z][\w.'\u2019-]*(?: (?!{_SCHOOL}\b)[A-Z][\w.'\u2019-]*){{0,3}}"
_STATE = "|".join(re.escape(x) for x in sorted({*STATES, *STATES.values(), "Washington D.C.", "D.C."}, key=len, reverse=True))
_USA = r"United States|USA|U\.S\.A?\.?"
_CITY = re.compile(rf"(?:, ?| - | \u2013 | \u2014 | ?\()(?:{_TOWN}, ?(?:{_STATE})(?!\w)(?:,? (?:{_USA}))?|{_TOWN}, ?(?:{_TOWN}, ?)?(?:{_SURE}|Jordan|{_USA}))(?!\w)(?: \d{{5}})?\)?")
_NO_CITY = re.compile(rf"\d|\b(?:{_SCHOOL}|laude|honou?rs?|distinction|gpa|minor|major|concentration|dean'?s|list|expected|present|current|in progress|online)\b", re.I)


def without_city(line: str) -> str:
    """A degree or certification line as it is sent: the school and the dates stay, the city goes."""
    out = []
    for n, side in enumerate(line.split("\t")):
        for part in side.split(" | "):
            part = " ".join(part.split())
            said = _CITY.sub("", f", {part}" if out else part).strip(" ,-\u2013\u2014")       # the first part is the school or the degree
            town = n and not _NO_CITY.search(said) and re.fullmatch(rf"{_TOWN}(?:, ?{_TOWN})*", said)       # alone on the right side
            if said and not town:
                out.append(said if said != part.strip(" ,-\u2013\u2014") else part)
    return " | ".join(out)


def degrees(master: dict) -> list[str]:
    """Each degree with the school line under it, in the master's words without the city."""
    out: list[str] = []
    for line in master.get("education") or []:
        said = without_city(line)
        if not said:
            continue
        if out and not _degree_level(line) and " | School: " not in out[-1]:
            out[-1] += f" | School: {said}"
        else:
            out.append(said)
    return out


def _finished(text: str) -> bool | None:
    """Is this degree's last date past? None in that very month, or without a date."""
    dates = _MONTH_YEAR.findall(text)
    if not dates:
        return None
    end, now = (int(dates[-1][1]), MONTHS[dates[-1][0].lower()[:3]]), (date.today().year, date.today().month - 1 + min(MONTHS.values()))
    return None if end == now else end < now


def _recent(text: str) -> bool:
    """Did this degree end in the last twelve months? Its last month itself counts."""
    dates = _MONTH_YEAR.findall(text)
    if not dates:
        return False
    end = int(dates[-1][1]) * 12 + MONTHS[dates[-1][0].lower()[:3]] - min(MONTHS.values())
    return 0 <= date.today().year * 12 + date.today().month - 1 - end < 12


# A job title told as what you are now, before the title and after it
_IS_NOW = re.compile(r"\bI(?:'m| am| (?:(?:currently|now|still|also) )*(?:work|serve))(?: (?:currently|now|still|also|presently|working|serving|employed|as|an?|the|your))* $|"
                     r"\bI(?:'m| am)\b[^.,;]*\bas (?:an?|the|your) $|\b(?:currently|presently|still) (?:(?:working |serving )?as )?(?:an?|the|your) $|"
                     r"\b(?:my|the|a) (?:current|present) $", re.I)
_WRITES_AS = re.compile(r"^(?: (?:at|with|for|in)(?: \w+){1,4})?,? I(?:'m| am| hold| currently| now)\b", re.I)
_NOW_DOING = re.compile(r"\bI (?:(?:currently|now|still|also|regularly|usually) )*([a-z]+)\b|\bI(?:'m| am) (?:(?:currently|now|still|also) )*([a-z]+ing)\b", re.I)
_AT_WORK_NOW = re.compile(r"\bI(?:'m| am)? (?:(?:currently|now|still) )*(?:work|working|employed) (?:at|for|with|in)\b|"
                          r"\bmy (?:current|present) (?:role|job|position|employer|company|team|work)\b", re.I)
_PAST = {"write": "wrote", "build": "built", "lead": "led", "run": "ran", "keep": "kept", "teach": "taught", "make": "made", "give": "gave",
         "take": "took", "find": "found", "send": "sent", "oversee": "oversaw", "draw": "drew", "bring": "brought"}


def _past_of(verb: str) -> set[str]:
    """The past forms of a verb in the present."""
    return {verb + "ed", verb + "d", verb + verb[-1:] + "ed", verb[:-1] + "ied", _PAST.get(verb, "")} - {""}


# Job titles. A title is yours only with a bullet of that job; the target role is only what you apply for.
_TITLE_NOUN = re.compile(r"(?:analyst|engineer|developer|administrator|admin|intern|trainee|apprentice|technician|manager|"
                         r"specialist|consultant|architect|officer|assistant|associate|coordinator|scientist|tester|auditor|"
                         r"programmer|designer|director|supervisor|researcher|investigator|responder|hunter|advisor|operator|"
                         r"professional|expert|practitioner)$", re.I)
_YOU_ARE = re.compile(r"(?:\bas|\bwas|\bam|\bI'm|\bbeen|\bbecame|\bbecome|\bbeing)\s+(?:also\s+)?(?:(?:an?|the|your|both)\s+)?"
                      r"(?:(?:former|recent|previous|current)\s+)?$|\bmy\s+(?:(?:former|recent|previous|current|last|first)\s+)?$", re.I)
_LOWER_RANK = {"junior", "jr", "intern", "trainee", "apprentice", "assistant", "associate", "deputy", "entry", "student"}
_THE_JOB = r"(?:role|position|opening|job|opportunity|vacancy|posting|post)\b"
_APPLYING = r"\b(?:appl(?:y|ying|ied|ication)|consider(?:ed)?|hir(?:e|ing)|refer(?:ral)?|recommend)\b"


def _plain(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def _same_title(said: str, title: str) -> bool:
    """Is this the job's title, or a shorter form that claims no more? "analyst" for "Junior Security Analyst"
    is; "Security Analyst" is not, because it drops "Junior"."""
    a, b = _plain(said), _plain(title)
    if "".join(a) == "".join(b):
        return True
    left = iter(b)
    if not a or not all(w in left for w in a):              # the same words, in order
        return False
    lower = _LOWER_RANK & set(b)
    return lower <= set(a) or len(a) == 1 and lower <= {"junior", "jr"}


def _root(word: str) -> str:
    return _result_root(word)


_LINK_ROOTS = LINKS | {_root(w) for w in LINKS}
_PLAIN_ROOTS = {_root(w) for w in PLAIN}


def _flat(text: str) -> str:
    """One line, with plain quotes, so a sentence compares the same however it was typed."""
    return " ".join(text.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"').split())


def letter_name(company: str) -> str:
    """An employer's name in a letter: without Ltd., Inc. and the like. "Tiffany & Co." stays whole."""
    from .privacy import company_core
    full = _flat(company or "")
    core = company_core(full)
    return full if core == full.strip(" ,.") or core.lower() in ("", "private") else core


def _a(title: str) -> str:
    return f"{'an' if title[:1].lower() in 'aeiou' else 'a'} {title}"


class Employers:
    """Your employers as [job 1], [job 2]: numbered as on the resume, then any others in the master. Jobs at one employer
    share its number (job_of, and numbers for each job in order); place_of tells the jobs apart.
    Their names have no legal ending here (Ltd., Inc.); only the resume shows it."""

    def __init__(self, plan: dict, master: dict):
        shown = plan.get("experience") or []
        self.names: dict[int, str] = {}
        self.numbers: list[int] = []
        aliases: dict[str, int] = {}
        for j in shown:
            name = letter_name(j.get("company"))
            n = next((n for n, x in self.names.items() if name and x == name), len(self.names) + 1)
            self.names[n] = name
            self.numbers.append(n)
            aliases.setdefault(_flat(j.get("company") or ""), n)
        self.job_of = {b["id"]: n for n, j in zip(self.numbers, shown) for b in j["bullets"]}
        self.place_of = {b["id"]: place for place, j in enumerate(shown) for b in j["bullets"]}
        for j in master.get("experience") or []:
            name = letter_name(j.get("company"))
            if name and name not in self.names.values():
                self.names[len(self.names) + 1] = name
            if name:
                aliases.setdefault(_flat(j["company"]), next(n for n, x in self.names.items() if x == name))
        for n, name in self.names.items():
            aliases.setdefault(name, n)
        aliases = {a: n for a, n in aliases.items() if len(a) > 1}
        self._loose, self._exact = [], []
        for a, n in sorted(aliases.items(), key=lambda x: -len(x[0])):
            parts = re.findall(r"\w+", a)
            if parts:                               # any case, spacing and punctuation
                self._loose.append((re.compile(r"(?<!\w)" + r"[\W_]{0,3}".join(map(re.escape, parts))
                                               + (r"(?:\W*\)|\.)?" if a[-1] in ").," else "") + r"(?!\w)" + f"(?-i:{_ENDINGS})",
                                               re.I if len(a) > 2 else 0), n))
            self._exact.append((re.compile(rf"(?<!\w){re.escape(a)}(?!\w)"), n))

    @staticmethod
    def _swap(patterns, text: str) -> str:
        for pattern, n in patterns:
            text = pattern.sub(f"[job {n}]", text)
        return text

    def hide(self, text: str) -> str:
        """For what you typed: every employer name becomes its placeholder, in any case or spacing."""
        return self._swap(self._loose, text)

    def back(self, text: str) -> str:
        """The names exactly as written become placeholders: for your bullets, where "target" may be only
        a word, and for the checks of a finished text."""
        out = self._swap(self._exact, text)
        return out + "." if text.endswith(".") and not out.endswith(".") else out      # "at Tiffany & Co."

    def show(self, text: str) -> str:
        """The real names, without a legal ending. A name that ends with a period does not get a second one."""
        def name(m):
            real = self.names.get(int(m.group(1)))
            if not real:
                return m.group(0)
            return real[:-1] if real.endswith(".") and text[m.end():m.end() + 1] == "." else real
        return _JOB.sub(name, text)

    def shared(self, plan: dict) -> list[tuple[int, list[str], bool]]:
        """Jobs at one employer: (its number, their titles from the earliest on, is the order known?)."""
        from .scoring.match import _span
        groups: dict[str, list] = {}
        for n, j in zip(self.numbers, plan.get("experience") or []):
            name = letter_name(j.get("company"))
            if name and j.get("title"):
                groups.setdefault(name, []).append((n, _flat(j["title"]), _span(j.get("dates") or "", date.today())))
        out = []
        for jobs in groups.values():
            starts = [x[2][0] for x in jobs if x[2]]
            known = len(starts) == len(jobs) == len(set(starts))
            titles = list(dict.fromkeys(t for _, t, _ in (sorted(jobs, key=lambda x: x[2][0]) if known else jobs)))
            if len(titles) > 1:
                out.append((jobs[0][0], titles, known and len(titles) == len(jobs)))
        return out

    def named(self, text: str) -> set[str]:
        """The employers whose placeholder is in this text."""
        return {self.names[int(n)] for n in _JOB.findall(text) if self.names.get(int(n))}

    def split(self, text: str) -> list[str]:
        """Sentences, not cut at the periods inside an employer's name."""
        held: list[str] = []

        def hold(m):
            held.append(m.group(0))
            return f"\ue000{len(held) - 1}\ue001"
        for pattern, _ in self._exact:
            text = pattern.sub(hold, text)
        return [re.sub("\ue000(\\d+)\ue001", lambda m: held[int(m.group(1))], t) for t in _SPLIT.split(text) if t]


def _named(words: list[str], text: str, sources: str) -> list[str]:
    """The listed words in the text whose family is not in the sources."""
    have = {_root(w) for w in _WORDS.findall(sources)}
    return [w for w in words if _has(w, text, case=False) and _root(w) not in have]


def limits(cfg: dict) -> dict:
    """The messages: block of config.yaml, checked. {kind: {"words": [low, high]} or {"under": n}}."""
    from .llm import LLMError
    raw = {**DEFAULT_LIMITS, **(cfg.get("messages") or {})}
    whole = lambda n: isinstance(n, int) and not isinstance(n, bool) and n > 0       # noqa: E731
    out = {}
    for key, value in raw.items():
        if key not in DEFAULT_LIMITS:
            raise LLMError(f"messages.{key} in config.yaml is not a setting. Settings: {', '.join(DEFAULT_LIMITS)}.")
        if isinstance(DEFAULT_LIMITS[key], list):
            if not (isinstance(value, list) and len(value) == 2 and all(map(whole, value)) and value[0] <= value[1]):
                raise LLMError(f"messages.{key} in config.yaml must be two word counts, such as [80, 120].")
            out[key] = {"words": value}
        elif not whole(value):
            raise LLMError(f"messages.{key} in config.yaml must be a whole number above 0.")
        else:
            out[key] = {"under": value} if key == "connection_note" else value
    return out


@dataclass
class Inputs:
    """What you fill in. Every box but the type may be empty."""
    kind: str
    why_company: str = ""
    why_role: str = ""
    anything: str = ""
    to_name: str = ""               # stays on this computer: code writes the greeting
    to_role: str = ""
    how: str = ""

    def __post_init__(self):
        if self.kind not in KINDS:
            raise ValueError(f"The type must be one of: {', '.join(KINDS.values())}.")
        for name in ("why_company", "why_role", "anything", "to_name", "to_role", "how"):
            text = " ".join(str(getattr(self, name) or "").split())
            if len(text) > MAX_BOX:
                raise ValueError(f"{BOXES.get(name, 'Recipient')} is too long (at most {MAX_BOX} characters).")
            setattr(self, name, text)


@dataclass
class Source:
    label: str
    text: str
    kind: str                       # job, project, lab, coursework, note or sent


@dataclass
class Sentence:
    text: str
    sources: list[str] = field(default_factory=list)
    paragraph: int = 1
    by: str = "ai"                  # ai, or you
    problems: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@dataclass
class Draft:
    kind: str
    greeting: str
    closing: str
    subject: str
    sentences: list[Sentence]
    sources: dict[str, Source]
    problems: list[str] = field(default_factory=list)          # about the whole item
    style_notes: list[str] = field(default_factory=list)
    provider: dict = field(default_factory=dict)
    too_long: bool = False
    employers: dict[str, str] = field(default_factory=dict)    # {"[job 1]": the name that stayed here}
    replaced: list[dict] = field(default_factory=list)         # {"box", "sent"}: boxes sent with a placeholder
    # The first text, if it failed and the AI was asked once more: {"text", "problems", "provider", "model", "note"}.
    # note says why there is no second answer; it is "" when this text is the second one.
    retry: dict = field(default_factory=dict)
    # A letter you pasted (pasted_letter.py): your text, its company and role, what was removed and how it was fitted.
    pasted: dict = field(default_factory=dict)
    pdf_check: list[dict] = field(default_factory=list)        # what a program reads in the PDF (pdftext.letter_rows). Never sent to the AI

    @property
    def label(self) -> str:
        return KINDS[self.kind]

    @property
    def linkedin(self) -> bool:
        """Written for LinkedIn: no subject and no signature. A follow-up is when the message before it was."""
        return self.kind in LINKEDIN or self.kind == "follow_up" and not self.subject

    @property
    def paragraphs(self) -> list[str]:
        out: dict[int, list[str]] = {}
        for s in self.sentences:
            out.setdefault(s.paragraph, []).append(s.text)
        return [" ".join(out[n]) for n in sorted(out)]

    @property
    def body(self) -> str:
        return "\n\n".join(self.paragraphs)

    @property
    def text(self) -> str:
        """Everything to copy: the greeting, the body and your name."""
        if self.kind == "connection_note":
            return f"{self.greeting} {' '.join(self.paragraphs)}".strip()
        return "\n\n".join(x for x in (self.greeting, self.body, self.closing) if x)

    def origin(self, s: Sentence) -> str:
        """What stands beside a sentence that passed."""
        kinds = {self.sources[i].kind for i in s.sources if i in self.sources}
        return ("Added by you" if s.by == "you" else "From your profile" if s.by == PROFILE else "From the posting" if kinds == {"posting"}
                else "Proven" if s.sources else "States no fact")

    @property
    def all_problems(self) -> list[str]:
        return self.problems + [p for s in self.sentences for p in s.problems]

    @property
    def verified(self) -> bool:
        return not self.all_problems

    @property
    def retry_said(self) -> str:
        n = len(self.retry["problems"])
        said = f"The first text failed {n} check{'' if n == 1 else 's'}, "
        return said + (self.retry["note"] or "so it was sent back to the AI once with those checks. This text comes from the second answer, "
                       "which went through the same checks.")

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Draft":
        return cls(**{**d, "sentences": [Sentence(**s) for s in d["sentences"]],
                      "sources": {k: Source(**s) for k, s in d["sources"].items()}})

    def report(self) -> str:
        """Which sentence came from which source, in Markdown."""
        if self.pasted:
            from .pasted_letter import report
            return report(self)
        L = [f"# {self.label}: {'verified' if self.verified else 'UNVERIFIED'}", ""]
        p = self.provider
        if p.get("provider"):
            L.append(f"Written by {p['provider']} ({p['model']})" + (", answered from cache" if p.get("cached") else "") + ".")
            L += [f"- Tried first: {x}" for x in p.get("failed") or []]
            L.append("")
        if self.retry:
            L += ["## Written again once", "", self.retry_said, "", *(f"- The first text failed: {x}" for x in self.retry["problems"]), ""]
        for title, items in (("Failed checks", self.problems), ("Style notes", self.style_notes)):
            if items:
                L += [f"## {title}", "", *(f"- {x}" for x in items), ""]
        if self.employers:
            L += ["## Employer names", "", "The AI saw only the placeholders. Code put the names in.", "",
                  *(f"- {k} = {v}" for k, v in self.employers.items()),
                  *(f"- {x['box']} was sent as: {x['sent']}" for x in self.replaced), ""]
        L += ["## Sentences and their sources", ""]
        for n, s in enumerate(self.sentences, 1):
            L.append(f"{n}. {s.text}" + (" (added by you)" if s.by == "you" else " (added by code, from your profile)" if s.by == PROFILE else ""))
            for sid in s.sources:
                src = self.sources.get(sid)
                L.append(f"   - Source {sid}" + (f", {src.label}: {src.text}" if src else ": not found"))
            if not s.sources:
                L.append("   - " + ("Your own words" if s.by == "you" else "No source needed: it states no fact"
                                    if not s.problems else "No source given"))
            L += [f"   - FAILED: {x}" for x in s.problems] + [f"   - Note: {x}" for x in s.notes]
        L += ["", "The checks catch new facts and words, not every change of meaning. Read each sentence beside its source."]
        return "\n".join(L) + "\n"


def earlier_of(m: dict | None) -> dict | None:
    """What a follow-up needs of the message it follows, as History returns that one."""
    return m and {"text": m["draft"].body, "sent_on": m["sent_on"], "linkedin": m["draft"].linkedin,
                  "used": {i for s in m["draft"].sentences for i in s.sources}}


def changes(old: Draft, new: Draft) -> list[dict]:
    """What a recheck of the same text found: {"what": the sentence, or "" for the whole item, "now", "gone"}."""
    def both(what, a, b):
        now = [f"{k}: {x}" for k in a for x in b[k] if x not in a[k]]
        gone = [f"{k}: {x}" for k in a for x in a[k] if x not in b[k]]
        return [{"what": what, "now": now, "gone": gone}] if now or gone else []
    out = both("", {"Failed": old.problems, "Style note": old.style_notes}, {"Failed": new.problems, "Style note": new.style_notes})
    for a, b in zip(old.sentences, new.sentences):
        out += both(b.text, {"Failed": a.problems, "Note": a.notes}, {"Failed": b.problems, "Note": b.notes})
    return out


class Maker:
    """Writes and checks one item for one finished run (as History returns it).

    earlier: earlier_of() the message a follow-up follows; sent_on is "" if not known.
    before: the text of your previous message to the same person, if there is one.
    wide: a cover letter from a chat. Every line of the resume is a source, and the picked matches are only suggestions."""

    def __init__(self, run: dict, master: dict, inputs: Inputs, cfg: dict, earlier: dict | None = None, before: str = "", wide: bool = False):
        if run.get("status") != "verified":
            raise ValueError("This resume did not pass its checks, so no messages are written from it.")
        self.run, self.master, self.inputs, self.cfg, self.wide = run, master, inputs, cfg, wide
        self.earlier = earlier if inputs.kind == "follow_up" else None
        self.before = before or (self.earlier or {}).get("text") or ""
        self.limits = limits(cfg)
        self.truth = TruthRules.from_cfg(cfg)
        self.tools = list(master.get("tools") or [])
        self.company = "" if (run.get("company") or "") == "Company" else run.get("company") or ""
        self.role = run.get("role") or ""
        self.short, self.help_desk = inputs.kind != "cover_letter", False
        self.plain = _PLAIN_ROOTS if self.short else _PLAIN_ROOTS | {_root(w) for w in LETTER_PLAIN}
        self._last: Sentence | None = None          # the sentence before the one that is checked, for "There, I also"
        if self.short and HELP_DESK.search(self.role):
            self.role, self.help_desk = OPEN_ROLE, True
        self.linkedin = inputs.kind in LINKEDIN or bool((self.earlier or {}).get("linkedin"))
        self.matches = []
        if self.short:                              # a follow-up gets one that the earlier message did not use
            follows = inputs.kind == "follow_up"
            self.matches = strongest(run, master, cfg, set((self.earlier or {}).get("used") or ()), 1 if follows else 2)
        else:
            self.matches = for_letter(run, master, cfg)
        self.jobs = Employers(run.get("plan") or {}, master)
        self.held = [*((run.get("plan") or {}).get("experience") or []), *(master.get("experience") or [])]
        self.sources = self._sources()
        self.proves = self._proves()

    # ------------------------------------------------------------ what it may use
    def _sources(self) -> dict[str, Source]:
        plan, out = self.run.get("plan") or {}, {}
        self.shared = {}
        for m in self.matches:
            if m.kind != "cert":
                out[m.id] = Source(m.label, m.text, m.kind)
                if m.more:
                    out[m.more[0]] = Source(m.label, m.more[1], m.kind)
        for i, kind, label, text in proofs({**plan, "certifications": []}) if self.wide else ():
            out.setdefault(i, Source(label, text, kind))
        for n, line in enumerate(self.master.get("certifications") or [], 1):
            out[f"cert_{n}"] = Source("Certification", without_city(line), "cert")
        for n, line in enumerate(degrees(self.master), 1):
            out[f"degree_{n}"] = Source("Degree", line, "degree")
        if not self.short:
            self._letter_sources(plan, out)
        return self._add_notes(out)

    def _letter_sources(self, plan: dict, out: dict[str, Source]) -> None:
        """The job you have now, two jobs at one employer, and what was read from the posting."""
        if self.wide or not any(s.kind == "job" and self._goes_on(i) for i, s in out.items()):
            for place, j in enumerate(plan.get("experience") or []):
                if j.get("title") and self._is_current(j):
                    out[NOW] = Source(j["title"], f"I work as {_a(_flat(j['title']))}.", "job")
                    self.jobs.job_of[NOW], self.jobs.place_of[NOW] = self.jobs.numbers[place], place
                    break
        told = {self.jobs.names.get(self.jobs.job_of.get(i)): {x.label for k, x in out.items() if self.jobs.job_of.get(k) == self.jobs.job_of.get(i)}
                for i in out if i in self.jobs.job_of}
        for i in out:
            if i in self.jobs.job_of:
                told[self.jobs.names.get(self.jobs.job_of[i])] |= {_flat(out[i].label)}
        k = 0
        for n, titles, known in self.jobs.shared(plan):
            if len(told.get(self.jobs.names[n], set()) & set(titles)) < 2:      # only jobs the letter tells about
                continue
            k += 1
            sid = SAME if k == 1 else f"{SAME}_{k}"
            said = " and then as ".join(titles) if known else " and as ".join(titles)
            out[sid] = Source("Your jobs at one employer",
                              f"I worked at {self.jobs.names[n]} {'first ' if known else ''}as {said}.", "jobs")
            self.jobs.job_of[sid], self.shared[sid] = n, (titles, known)
        req = self.run.get("requirements") or {}
        needs = [(g, _flat(str(x))) for g in ("required", "preferred") for x in req.get(f"{g}_skills") or []]
        for n, (group, text) in enumerate(needs, 1):
            out[f"need_{n}"] = Source(f"The posting, {group}", text, "posting")
        for n, text in enumerate(req.get("duties") or [], 1):
            out[f"duty_{n}"] = Source("The posting, duty", _flat(str(text)), "posting")

    def _add_notes(self, out: dict[str, Source]) -> dict[str, Source]:
        for name, label in BOXES.items():
            if getattr(self.inputs, name) and (self.short or name in LETTER_BOXES):
                out[name] = Source(label, _flat(getattr(self.inputs, name)), "note")
        if self.earlier and self.earlier.get("sent_on"):
            d = date.fromisoformat(self.earlier["sent_on"])
            out[SENT] = Source("Marked as sent", f"I sent my earlier message on {d:%B} {d.day}, {d.year}.", "sent")
        return out

    def _replaced(self) -> list[dict]:
        """The boxes, and the earlier message, that are sent with a placeholder for an employer."""
        texts = [(s.label, s.text) for s in self.sources.values() if s.kind == "note"]
        if self.earlier:
            texts.append(("Earlier message", self.earlier["text"]))
        return [{"box": box, "sent": self.jobs.hide(text)} for box, text in texts if self.jobs.hide(text) != text]

    def _proves(self) -> list[dict]:
        """The requirements the matches prove."""
        return [{"requirement": m.named, "group": m.group, "sources": [m.id, *([m.more[0]] if m.more else [])]} for m in self.matches]

    @property
    def system(self) -> str:
        """The fixed instructions. The example asks start at another one for each company, role and reader."""
        turn = zlib.crc32(f"{self.company}|{self.role}|{self.inputs.to_role}".encode())
        return message_prompt(self.inputs.kind, turn, bool(self.inputs.how), *self.opener(), source=self._who()[1])

    def opener(self) -> tuple[str, str]:
        """(who you are, what you write about), for the example openers. Employers are placeholders."""
        about = f"the {self.role} role" if self.role and self.role != OPEN_ROLE else OPEN_ROLE
        return self.jobs.back(self._who()[0]), about + (f" at {self.company}" if self.company else "")

    def opener_with_source(self) -> tuple[str, str]:
        return self.jobs.back(self._who()[0]), self._who()[1]

    def _who(self) -> tuple[str, str]:
        """(who you are, the source that says so): what is current comes first, a job that ended comes last."""
        an = _a
        name = lambda x: re.sub(r"\s*\([^)]*\)", "", x.split(" | ")[0]).strip(" ,.")         # noqa: E731
        jobs = sorted(((i, s) for i, s in self.sources.items() if s.kind == "job"), key=lambda x: x[0] != NOW)
        schooling = [(i, s) for i, s in self.sources.items() if s.kind == "degree"]
        for i, s in jobs:
            if self._goes_on(i):
                return f"I'm currently {an(s.label)}", i
        for i, s in schooling:
            if _recent(s.text):
                return f"I recently finished my {name(s.text)}", i
        for i, s in schooling:
            if _finished(s.text) is False:
                return f"I'm finishing my {name(s.text)}", i
        certs = [i for i, s in self.sources.items() if s.kind == "cert"]
        for i in [m.id for m in self.matches if m.id in certs] + certs:
            return f"I hold the {name(self.sources[i].text)} certification", i
        for i, s in schooling:
            return f"I hold {an(name(s.text))}", i
        for i, s in jobs:
            return f"I worked as {an(s.label)}", i
        return "", ""

    def _goes_on(self, bullet: str) -> bool:
        """Do the dates of this bullet's job end in "Present"?"""
        return bullet == NOW or any(self._is_current(j) for j in self.held if any(b["id"] == bullet for b in j.get("bullets") or []))

    @staticmethod
    def _is_current(job: dict) -> bool:
        end = re.split(r"\s*(?:-|\u2013|\u2014|\bto\b)\s*", str(job.get("dates") or "").strip())
        return len(end) > 1 and _NOW.search(end[-1]) is not None

    def payload(self) -> dict:
        """All that is sent, besides the fixed instructions. Employers are placeholders in all of it."""
        hide, back, job_of, names = self.jobs.hide, self.jobs.back, self.jobs.job_of, self.jobs.names
        out = {"type": KINDS[self.inputs.kind], "company": self.company, "role": self.role}
        out["matches"] = [{"id": m.id, **({} if self.short and HELP_DESK.search(m.requirement) else {"requirement": m.named}),
                           "group": m.group, "from": back(f"{m.kind}: {m.label}"),
                           **({"current": self._goes_on(m.id)} if m.kind == "job" else {}),
                           **({"employer": f"[job {job_of[m.id]}]"} if names.get(job_of.get(m.id)) else {}),
                           "text": back(self.sources[m.id].text),
                           **({"also": {"id": m.more[0], "text": back(self.sources[m.more[0]].text)}} if m.more else {})} for m in self.matches]
        out["background"] = [{"id": i, "kind": s.label.lower() if i != NOW else "current job", "text": back(s.text),
                              **({} if s.kind != "degree" or _finished(s.text) is None else {"finished": _finished(s.text)})}
                             for i, s in self.sources.items() if s.kind in MINE or i == NOW]
        if not self.short:
            out["posting"] = [{"id": i, "kind": s.label.split(", ")[1], "text": hide(s.text)} for i, s in self.sources.items() if s.kind == "posting"]
        # The AI gets the older name of that box: its rules use it, and answers that are saved stay usable.
        out["notes"] = [{"id": i, "box": "Recipient's role" if i == "to_role" else s.label, "text": hide(s.text),
                         **({"use": "only to choose the ask; do not write it"} if self.short and i == "to_role" else {})}
                        for i, s in self.sources.items() if s.kind in ("note", "sent")]
        if self.shared:
            out["same_employer"] = [{"id": i, "text": back(self.sources[i].text)} for i in self.shared]
        if self.earlier:
            out["earlier_message"] = hide(self.earlier["text"])
        lim = self.limits.get(self.inputs.kind) or {}
        if not self.short and len(self.matches) < 2:
            out["length"] = f"{lim['words'][0]} to {min(lim['words'][0] + 25, lim['words'][1])} words, in 3 or 4 short paragraphs"
        elif not self.short:                        # the sentence code adds counts too
            out["length"] = f"{lim['words'][0] + 15} to {max(lim['words'][0] + 15, lim['words'][1] - 25)} words, in 4 or 5 short paragraphs"
        elif "words" in lim:
            out["length"] = f"{lim['words'][0]} to {lim['words'][1]} words"
        elif "under" in lim:
            longer = max([len(n) - len("[job 1]") for n in names.values()] + [0])       # the name it stands for
            out["length"] = f"under {max(80, lim['under'] - len(self._greeting()) - 10 - longer)} characters in all"
        return out

    def guard(self) -> None:
        """Stop before anything is sent if a person's name or an address is in it. Employers are already
        placeholders here; one that is still found (the job is at your own employer) stops it too."""
        from .privacy import KEY_TYPED, PrivacyError, has_key, own_data_found, scan_text, sensitive_terms
        if has_key(vars(self.inputs)):
            raise PrivacyError(KEY_TYPED)
        system, payload = self.system, self.payload()
        terms, found = sensitive_terms(self.master), []
        theirs = [w for w in re.split(r"[\s.]+", self.inputs.to_name) if len(w) > 2]
        for name, label in BOXES.items():
            found += scan_text(self.jobs.hide(_flat(getattr(self.inputs, name))), terms + theirs, label)
        found += scan_text(system, terms, "instructions")
        found += scan_text(json.dumps([payload.get(k) for k in ("matches", "background")], ensure_ascii=False), terms, "resume lines")
        found += scan_text(payload.get("earlier_message", ""), terms + theirs, "earlier message")
        found += own_data_found(json.dumps([self.company, self.role, self.proves, payload.get("posting")], ensure_ascii=False), self.master, "posting")
        if found:
            raise PrivacyError("Nothing was sent. Names of people, your employers and contact details stay on this "
                               "computer, but these were found: " + "; ".join(dict.fromkeys(found))
                               + ". Write it another way, such as \"they\" or \"we\".")

    # ------------------------------------------------------------ writing
    def write(self, client=None, stamp: str = "") -> Draft:
        """One AI call, then the checks. A text that fails goes back once, with its failed checks."""
        from datetime import datetime

        from .llm import Chat, check_keys
        payload = self.payload()
        self.guard()
        if client is None:
            for note in check_keys(self.cfg, ["messages"]):
                say(f"Note: {note}")
        chat = Chat(client, self.cfg, self.cfg["logs_dir"], stamp or datetime.now().strftime("%Y%m%d_%H%M%S"), role="messages")
        say(f"Writing the {KINDS[self.inputs.kind]} from {len(payload['matches'])} matches and {len(payload['notes'])} notes")
        sent = [{"role": "system", "content": self.system},
                {"role": "user", "content": json.dumps(payload, ensure_ascii=False, indent=1)}]
        draft, answer = self._answer(chat, sent)
        if not draft.verified:
            say(f"{len(draft.all_problems)} failed check(s); asking once more with them")
            draft = self._again(chat, sent, answer, draft)
        say("Verified" if draft.verified else f"UNVERIFIED: {len(draft.all_problems)} failed check(s)")
        return draft

    def _answer(self, chat, sent: list[dict]) -> tuple[Draft, str]:
        """(the checked text, the answer as it came)."""
        from .llm import LLMError, parse_json
        content = chat.send(sent, schema=MESSAGE_SCHEMA, name="message", box=self._tools() if agents.on(self.cfg, "messages") else None)
        try:
            rows = parse_json(content).get("sentences") or []
        except (ValueError, TypeError, AttributeError):
            raise LLMError("The AI's answer could not be read. Try again.") from None
        sentences = [s for s in map(self._sentence, rows) if s]
        if not sentences:
            raise LLMError("The AI returned no text. Try again.")
        if not self.short:
            self._add_logistics(sentences)
        return self.draft(sentences, chat.log[-1]), content

    def _tools(self) -> agents.Toolbox:
        """The letter writer: the checks of this text, with employers as placeholders. Your profile is not in them."""
        from .privacy import scan_text, sensitive_terms
        terms = sensitive_terms(self.master) + [w for w in re.split(r"[\s.]+", self.inputs.to_name) if len(w) > 2]

        def look(answer) -> dict:
            sentences = [s for s in map(self._sentence, answer["sentences"]) if s]
            return self.failed_checks(self.draft(sentences)) if sentences else {"failed_as_a_whole": ["there is no text"]}

        def problems(answer):
            found = look(answer)
            return [f"sentence {x['number']} ({x['text']}): {'; '.join(x['failed'])}"
                    + (f"; maybe missing in sources: {', '.join(x['maybe_missing_in_sources'])}" if x.get("maybe_missing_in_sources") else "")
                    for x in found.get("failed_sentences", [])] + found["failed_as_a_whole"]
        # No tool to check a draft: it would send the whole text twice
        return agents.Toolbox([], MESSAGE_SCHEMA, problems, lambda text: bool(scan_text(text, terms, "agent")), _LETTER_STEPS,
                              agents.max_turns(self.cfg), advice=lambda answer: look(answer).get("style_notes") or [])

    def pasted(self, rows: list[dict]) -> tuple[Draft, list[Sentence | None]]:
        """A letter written in a chat, with the checks of every letter: (the item, the sentence of each row; None if it is not used)."""
        made = [self._sentence(r) for r in rows]
        sentences = [s for s in made if s]
        self._add_logistics(sentences)
        return self.draft(sentences, {"provider": CHAT, "model": "pasted"}), made

    def _add_logistics(self, sentences: list[Sentence]) -> None:
        """The sentence on where you can work, from your profile: at the end of the paragraph before the ask.
        It is added after the AI has answered and is never sent."""
        from .logistics import for_letter as where
        found = where(self.run, self.cfg, self.inputs.anything)
        if not found:
            return
        self.sources = {**self.sources, PROFILE: Source("Your profile", found[1], "profile")}
        ask = next((n for n, s in enumerate(sentences) if self._is_ask(s.text)), len(sentences))
        close = sentences[ask].paragraph if ask < len(sentences) else None
        at = next((n for n in range(ask) if sentences[n].paragraph == close and not any(s.sources for s in sentences[n:ask])), ask)
        sentences.insert(at, Sentence(found[0], [PROFILE], sentences[at - 1].paragraph if at else 1, PROFILE))

    def failed_checks(self, d: Draft) -> dict:
        """The failed checks and their sentences, as they are sent back: employers are placeholders."""
        back = self.jobs.back
        return {"failed_sentences": [{"number": n, "text": back(s.text), "sources": s.sources, "failed": [back(p) for p in s.problems],
                                      **({"maybe_missing_in_sources": left} if (left := self._left_out(s)) else {})}
                                     for n, s in enumerate((s for s in d.sentences if s.by != PROFILE), 1) if s.problems],
                "failed_as_a_whole": [back(p) for p in d.problems],
                **({} if self.short else {"style_notes": [back(x) for x in d.style_notes
                                                          if not any(s.text in x for s in d.sentences if s.by == PROFILE)]})}

    def _left_out(self, s: Sentence) -> list[str]:
        """Boxes and the sent date that have at least two words of this sentence which its own sources lack."""
        roots = lambda text: {_root(w.lower()) for w in re.findall(r"[A-Za-z0-9]{2,}", text)} - _LINK_ROOTS - _PLAIN_ROOTS     # noqa: E731
        have = roots(" ".join([self.company, self.role, *(self._seen(self.sources[i]).text for i in s.sources if i in self.sources)]))
        lacks = roots(self._neutral(self.jobs.back(s.text))) - have
        return [i for i, x in self.sources.items() if x.kind in ("note", "sent") and i not in s.sources and i != "to_role"
                and len(lacks & roots(self._seen(x).text)) > 1]

    def _again(self, chat, sent: list[dict], answer: str, first: Draft) -> Draft:
        """The second and last answer, or the first text when there is none."""
        from .llm import LLMError
        from .privacy import scan_text, sensitive_terms
        why = json.dumps(self.failed_checks(first), ensure_ascii=False, indent=1)
        kept = {"text": first.body, "problems": first.all_problems, "provider": first.provider.get("provider") or "",
                "model": first.provider.get("model") or "", "note": ""}
        theirs = [w for w in re.split(r"[\s.]+", self.inputs.to_name) if len(w) > 2]
        if scan_text(answer + why, sensitive_terms(self.master) + theirs, "first text"):
            first.retry = {**kept, "note": "but it holds a name or an address, so it was not sent back to the AI."}
            return first
        try:
            second, _ = self._answer(chat, [*sent, {"role": "assistant", "content": answer}, {"role": "user", "content": MESSAGE_AGAIN + ("" if self.short else LETTER_AGAIN) + why}])
        except LLMError:
            first.retry = {**kept, "note": "and the AI gave no usable second answer. This is still the first text."}
            return first
        second.retry = kept
        return second

    @staticmethod
    def _sentence(row) -> Sentence | None:
        if not isinstance(row, dict):
            return None
        text = _flat(str(row.get("text") or "").replace("\u2011", "-"))        # a hyphen that never breaks a line
        if not text or re.fullmatch(r"(?:dear|hi|hello)\b[^.?!]{0,60}", text, re.I):       # the greeting is added here
            return None
        ids = row.get("sources")
        n = row.get("paragraph")
        return Sentence(text, [str(i) for i in ids] if isinstance(ids, list) else [], n if isinstance(n, int) else 1)

    def _greeting(self) -> str:
        name = self.inputs.to_name
        if self.inputs.kind == "cover_letter":
            return f"Dear {name}," if name else "Dear Hiring Manager,"
        if not name:
            return "Hello,"
        titled = re.match(r"(?:dr|mr|mrs|ms|mx|prof|professor)\b\.?\s", name, re.I)
        return f"Hi {name if titled else name.split()[0]},"

    def _closing(self) -> str:
        name = author_from_header(self.master["header"])
        if self.inputs.kind == "connection_note":
            return ""                               # LinkedIn shows your name
        if self.linkedin:
            return name.split()[0] if name else ""
        if self.inputs.kind == "cover_letter":
            return f"Sincerely,\n{name}"
        if self.inputs.kind == "referral_ask" and self.inputs.how and name:         # someone you know
            return "\n".join([f"Thanks,\n{name.split()[0]}", *signature_links(self.master)])
        return "\n".join([f"Best regards,\n{name}", *signature_links(self.master)])

    def _subject(self) -> str:
        if self.linkedin or self.inputs.kind == "cover_letter":
            return ""
        about = " at ".join(x for x in (self.role or OPEN_ROLE, self.company) if x)
        number = job_id(self.run.get("jd_raw") or "") if self.help_desk else ""
        about += f" ({number})" if number else ""
        why = for_subject(self.matches)
        cold = about[0].upper() + about[1:] if self.help_desk or not self.role else f"{self.role} role" if why else about
        return {"cold_email": f"{cold}: {why}" if why else cold, "referral_ask": f"Referral for {about}",
                "follow_up": f"Following up: {about}"}.get(self.inputs.kind, "")

    def draft(self, sentences: list[Sentence], provider: dict | None = None) -> Draft:
        """Put the item together, check all of it, and then put in the real employer names. An item that
        fails gets them too, so you can read and fix it; it is still UNVERIFIED."""
        d = Draft(self.inputs.kind, self._greeting(), self._closing(), self._subject(), sentences, self.sources,
                  provider=dict(provider or {}))
        self._last = None
        for s in sentences:
            self.check_sentence(s)
            self._last = s
        self._last = None
        self._check_order(sentences)
        d.style_notes = self._style(d)
        for s in sentences:
            s.text = self.jobs.show(s.text)
        d.employers = {f"[job {n}]": name for n, name in self.jobs.names.items() if name}
        d.replaced = self._replaced()
        under = (self.limits.get(d.kind) or {}).get("under")
        if under and len(d.text) >= under:
            d.too_long = True
            d.problems.append(f"{len(d.text)} characters with the greeting; it must be under {under}")
        return d

    def edited(self, old: Draft, body: str) -> Draft:
        """Your version of the text, checked again without the AI. Sentences that are still there keep
        their sources; the rest are yours."""
        from .privacy import KEY_TYPED, has_key
        if has_key(body):
            raise ValueError(KEY_TYPED)
        self.sources = {**self.sources, **old.sources}      # as it was written, if other lines are the strongest now
        rest = list(old.sentences)
        out: list[Sentence] = []
        paragraphs = [_flat(p) for p in re.split(r"\n\s*\n", body.replace("\r\n", "\n")) if p.strip()]
        for n, para in enumerate(paragraphs, 1):
            pieces: list = [para]
            for s in sorted(rest, key=lambda s: -len(s.text)):
                for i, piece in enumerate(pieces):
                    m = re.search(rf"(?<!\S){re.escape(s.text)}(?!\S)", piece) if isinstance(piece, str) else None
                    if m:
                        pieces[i:i + 1] = [piece[:m.start()], replace(s, paragraph=n), piece[m.end():]]
                        rest.remove(s)
                        break
            for piece in pieces:
                if isinstance(piece, Sentence):
                    out.append(piece)
                else:
                    out += [Sentence(t, [], n, "you") for t in self.jobs.split(piece.strip())]
        if not out:
            raise ValueError("The text is empty. Write something, or leave this page to keep the old text.")
        new = self.draft(out, old.provider)
        new.employers, new.replaced, new.retry = old.employers, old.replaced, old.retry     # what was sent does not change
        return new

    def recheck(self, old: Draft) -> Draft:
        """A saved item with the current rules, without the AI. Only the result can change: the text and the
        sources stay as they were saved."""
        now, self.sources = self.sources, {**self.sources, **old.sources}
        try:
            new = self.draft([replace(s) for s in old.sentences], old.provider)
        finally:
            self.sources = now
        new.style_notes += [x for x in (SAME_ASK, SAME_THANKS, LONGER) if x in old.style_notes and x not in new.style_notes]
        # that other message may be deleted since
        return replace(new, greeting=old.greeting, closing=old.closing, subject=old.subject, sources=old.sources,
                       employers=old.employers, replaced=old.replaced, retry=old.retry, pdf_check=old.pdf_check)

    # ------------------------------------------------------------ checks
    def check_sentence(self, s: Sentence) -> None:
        s.problems, s.notes = [], []
        if s.by == PROFILE:                         # code wrote it from your profile
            return
        marked = self.jobs.back(_flat(s.text))      # employers as placeholders, also in a finished text
        text = self._neutral(marked)
        text = self._applied_for(text)              # the target role, where it is the role you apply for
        hidden = hidden_chars(s.text)
        if hidden:
            s.problems.append("hidden characters: " + ", ".join(hidden))
        s.problems += [i for i in wording_issues(text) if i.startswith("contains a placeholder")]
        s.problems += self._message_rules(text, s)
        if DASHES.search(text):
            s.problems.append("contains an em or en dash")
        unknown = [m.group(0) for m in _JOB.finditer(marked) if not self.jobs.names.get(int(m.group(1)))]
        if unknown or s.by == "ai" and _BARE_JOB.search(text):
            s.problems.append("no such employer: " + ", ".join(unknown or [_BARE_JOB.search(text).group(0)]))
        if s.by == "you":                           # your own words are a source, but say what the resume lacks
            everything = [self.role, self.company, *(self._seen(x).text for x in self.sources.values())]
            new = [x for _, items in self._new_facts(text, everything) for x in items]
            if new:
                s.notes.append("not on this resume: " + ", ".join(new))
            s.notes += [x for x in self._wrong_title(text, list(self.sources)) if x.startswith("gives you")] + self._over(text, [])
            return
        missing = [i for i in s.sources if i not in self.sources]
        off = [i for i in missing if self.wide and any(b["id"] == i for p in ("experience", "projects") for e in self.master.get(p) or [] for b in e["bullets"])]
        if off:
            s.problems.append("uses a line that is not on this resume: " + ", ".join(off))
        if missing := [i for i in missing if i not in off]:
            s.problems.append("no such source: " + ", ".join(missing))
        s.problems += self._wrong_employer(marked, s.sources) + self._wrong_order(text, s.sources)
        cited = {i: self._seen(self.sources[i]) for i in s.sources if i in self.sources}
        asks = [x.text for x in cited.values() if x.kind == "posting"]
        cited = {i: x for i, x in cited.items() if x.kind != "posting"}
        whole, (text, theirs) = text, self._parts(text) if asks else (text, "")     # only what is said of the posting may come from it
        said = " . ".join(x.text if x.kind == "note" else f"{x.text} . {x.label} . {x.kind}" for x in cited.values())
        said += "".join({"cert": " . certified certifications hold holding passed", "degree": " . student graduate degree studying study "
                         "university college school finishing hold holds earned completed"}.get(k, "") for k in {x.kind for x in cited.values()})
        if any(x.kind == "jobs" for x in cited.values()):
            said += " . became"

        s.problems += self._wrong_title(text, s.sources) + self._over(text, s.sources)
        s.problems += self._which_job(marked, whole, s.sources)
        if not self.short:
            s.problems += self._letter_rules(whole, cited)
        for what, items in self._new_facts(text, [self.company, *(x.text for x in cited.values()),
                                                  *(x.label for x in cited.values() if x.kind != "note")]):
            s.problems.append(f"{what} not in its sources: " + ", ".join(items))
        for what, items in self._new_facts(theirs, [self.company, *asks, *(x.text for x in cited.values()), *(x.label for x in cited.values() if x.kind != "note")]) if theirs else []:
            s.problems.append(f"{what} that neither the posting nor its sources have: " + ", ".join(items))
        results = new_outcomes(text, said, self.truth)
        if results:
            s.problems.append("results not in its sources: " + ", ".join(results))
        s.problems += self._ownership(text, cited, said) if text else []
        notes = " . ".join(x.text for x in cited.values() if x.kind == "note")
        feelings = _named(FEELINGS, self._without(whole), notes)
        if not cited and _REQUEST.search(text) and not self._about_company(text):    # "I would appreciate a pointer"
            feelings = [w for w in feelings if w not in ("appreciate", "grateful")]
        if feelings:
            s.problems.append("interest, praise or familiarity that your boxes do not say: " + ", ".join(feelings))
        claims = _named(OVERCLAIMS, self._without(text), said) + _named(OVERCLAIMS, self._without(theirs), " . ".join([said, *asks]))
        if claims:
            s.problems.append("a stronger claim than its sources: " + ", ".join(claims))

        if not notes and (self._states_company(text) or _KNOWS.search(text)):
            s.problems.append("says something about the company or its people that your boxes do not say")

        extra = self._unsupported(text, cited, said) + self._unsupported(theirs, cited, " . ".join([said, *asks]))
        told = _ASKING.sub("", text)
        if not self.short and self._is_ask(whole):  # "talk about how my experience fits the role" states nothing
            told = re.sub(r"\bmy (?:experience|background|skills|work)\b", "", told, flags=re.I)
        text = whole
        if not cited:
            if _ABOUT_ME.search(told):
                s.problems.append("says something about you, with no source")
            if extra:
                s.problems.append("has no source for: " + ", ".join(extra))
        elif extra and self._about_company(text):
            s.problems.append("says more about the company than your boxes: " + ", ".join(extra))
        elif len(extra) > self.limits["max_new_words"] or 3 * len(extra) > self._weight(text):
            s.problems.append("too many words that are not in its sources: " + ", ".join(extra))
        elif set(extra) & set(_ACTION.findall(text)):
            s.problems.append("an action its sources do not name: " + ", ".join(w for w in _ACTION.findall(text) if w in extra))
        elif extra:
            s.notes.append("words not in its sources: " + ", ".join(extra))
        worked = [x for x in cited.values() if x.kind not in MINE]
        if worked and all(x.kind in ("project", "lab", "coursework") for x in worked):
            job = _JOB_WORDS.search(text)
            if job and not _has(job.group(0), said, case=False):
                s.problems.append(f"presents a project as a job: {job.group(0)}")

    def _message_rules(self, text: str, s: Sentence) -> list[str]:
        """The new checks of docs/message_rules.md. A word passes where a source of the sentence has it."""
        ids = list(self.sources) if s.by == "you" else s.sources
        cited = [self._seen(self.sources[i]) for i in ids if i in self.sources and self.sources[i].kind != "posting"]
        own = " . ".join(f"{x.text} . {x.label}" for x in cited)
        out = []
        banned = banned_in_message(text, f"{own} . {self.role} . {self.company}", not self.short)
        if banned:
            out.append("banned words: " + ", ".join(banned))
        if "!" in text:
            out.append("has an exclamation mark")
        times = [m.group(0) for m in _TIME.finditer(text) if not _has(m.group(0), own, case=False)]
        if any(x.kind == "degree" and _recent(x.text) for x in cited):
            times = [t for t in times if t.lower() not in ("recent", "recently")]
        if times and not (s.by == "ai" and SENT in s.sources) and (self.short or not self._is_ask(text)):
            out.append("a word for time that no source gives: " + ", ".join(times))
        praise = [m.group(0) for m in _PRAISE.finditer(text)] + [m.group(1) for m in _PRAISE_OF_ME.finditer(text)]
        praise = [w for w in dict.fromkeys(praise) if not _has(w, own, case=False)]
        if praise:
            out.append("describes you with an adjective: " + ", ".join(praise))
        for m in HELP_DESK.finditer(text) if self.short else ():
            near = re.match(rf"(?:\s+[\w-]+){{0,2}}?\s+{_THE_JOB}", text[m.end():], re.I) and not re.search(r"\bmy\b[^.]*$", text[:m.start()], re.I)
            if near or not HELP_DESK.search(own) or re.search(_APPLYING + r"[^.,;]*$", text[:m.start()], re.I):
                out.append("names Help Desk as the role you want; write \"the open role\"")
                break
        if s.by == "ai" and "?" in text and any(x.kind not in ("note", "sent") for x in cited):
            out.append("the ask holds a fact about you; it belongs in a sentence of its own")
        studied = [x for x in cited if x.kind == "degree"] if s.by == "ai" else []
        if studied and all(_finished(x.text) is False for x in studied) and _FINISHED.search(text):
            out.append("says a degree is finished, but its date is still to come")
        if studied and all(_finished(x.text) for x in studied) and _STUDYING.search(text) and not _STUDYING.search(own):
            out.append("says you are still studying, but the degree's date has passed")
        if s.by == "ai" and _KNOWS.search(text) and any(x.kind == "note" for x in cited) and not {"how", "anything", "why_company"} & set(s.sources):
            out.append("says you know the reader; the recipient's title does not say that")
        return out

    @staticmethod
    def _parts(text: str) -> tuple[str, str]:
        """(what the sentence says of you, what it says of the posting or the reader): "Your posting asks for Nessus, and I ..."."""
        mine, theirs = [], []
        for part in (p for whole in _I_PART.split(text) for p in _THEIR_PART.split(whole)):
            (theirs if _OF_JOB.search(part) and not _OF_ME.search(part) else mine).append(part)
        return " ".join(mine), " ".join(theirs)

    def _letter_rules(self, text: str, cited: dict[str, Source]) -> list[str]:
        """The truth checks that only a cover letter has (docs/cover_letter_rules.md)."""
        out, own = [], " . ".join(x.text for x in cited.values())
        named = [x for x in frameworks_in(self._without(text)) if x not in frameworks_in(own)]
        if named:
            out.append("names a framework that is not in your own sources: " + ", ".join(named))
        for x in cited.values():
            kept = _WATCHED.search(x.text) if x.kind != "note" else None
            if kept and not _has(kept.group(0), text, case=False) and _has("supervision", text, case=False):
                out.append(f"changes \"{kept.group(0)}\"; keep it word for word")
        jobs = [j for j in self.held if any(self._seen(Source("", b["text"], "job")).text in {x.text for x in cited.values()} for b in j.get("bullets") or [])]
        doing = _DOING.search(text)
        if doing and jobs and not any(map(self._is_current, jobs)):
            out.append(f"tells a past job in the present tense: {doing.group(0)}; {self._ended(jobs[0])}")
        promise = _PROMISE.search(text)
        if promise and not text.endswith("?") and not self._is_ask(text) and not _has(promise.group(0).split()[-1], own, case=False):
            out.append(f"makes a promise: {promise.group(0)}")
        return out

    @staticmethod
    def _neutral(text: str) -> str:
        """A placeholder is no number, name or new word: the other checks read "there" in its place."""
        return _JOB.sub("there", text)

    def _seen(self, x: Source) -> Source:
        """A source as the AI saw it, for the checks."""
        swap = self.jobs.hide if x.kind in ("note", "posting") else self.jobs.back
        return replace(x, text=self._neutral(swap(x.text)), label=self._neutral(self.jobs.back(x.label)))

    def _wrong_employer(self, marked: str, ids: list[str]) -> list[str]:
        """A sentence that names an employer may only tell what was done there."""
        named, out = self.jobs.named(marked), []
        if _SAME.search(marked):
            one = [self.jobs.names[self.jobs.job_of[i]] for i in ids if i in self.shared]
            if not one:
                return ["says \"the same company\" without the source that says so"]
            named = named | set(one)
        if not named:
            return out
        at = {i: self.jobs.names.get(self.jobs.job_of.get(i)) for i in ids
              if i in self.sources and self.sources[i].kind not in ("note", "sent", "posting", "profile", *MINE)}
        backed = set(at.values()).union(*(self.jobs.named(self.jobs.hide(self.sources[i].text)) for i in ids
                                          if i in self.sources and i not in at))
        if named - backed:
            out.append("names an employer that its sources do not belong to: " + ", ".join(sorted(named - backed)))
        other = [i for i, name in at.items() if name not in named]
        if other and not named - backed:
            out.append(f"names {', '.join(sorted(named))} beside work that was not done there: "
                       + ", ".join(dict.fromkeys(self.sources[i].label for i in other)))
        return out

    def _wrong_order(self, text: str, ids: list[str]) -> list[str]:
        """Two jobs at one employer, told in the wrong order."""
        for titles, known in (self.shared[i] for i in ids if i in self.shared):
            at = {t: m.span() for t in titles if (m := re.search(rf"(?<!\w){re.escape(t)}(?!\w)", text, re.I))}
            told = sorted(at, key=lambda t: at[t][0])
            for a, b in zip(told, told[1:]):
                between = text[at[a][1]:at[b][0]]
                back = _BACKWARD.search(between)
                if not back and not _FORWARD.search(between):
                    continue
                if not known:
                    return ["gives an order for two jobs whose dates are not known"]
                if (titles.index(a) < titles.index(b)) == bool(back):
                    return [f"wrong order: {titles[0]} came before {titles[-1]}" if len(titles) == 2
                            else "wrong order: the jobs were " + ", then ".join(titles)]
        return []

    def _without(self, text: str) -> str:
        """The text without the company, whose own words are not claims."""
        return re.sub(rf"(?<!\w){re.escape(self.company)}(?!\w)", " ", text, flags=re.I) if self.company else text

    def _role_names(self) -> list[str]:
        """The target role as it may be written: also without "(Remote)" or a level at the end."""
        bare = re.sub(r"\s*\(.*?\)", "", self.role).split(",")[0].strip()
        names = {self.role, bare, re.sub(r"\s+(?:I{1,3}|IV|V|\d)$", "", bare)} - {""}
        return sorted(names, key=len, reverse=True)

    def _applied_for(self, text: str) -> str:
        """The text with "the role" for the target role's title, but only where it is the role you apply for.
        Anywhere else its words need a source like all others."""
        if not self.role:
            return text
        if self.role == OPEN_ROLE:
            return re.sub(rf"\b{OPEN_ROLE}\b", "the role", text, flags=re.I)
        out, last = [], 0
        for m in re.finditer(rf"(?<!\w)(?:{'|'.join(map(re.escape, self._role_names()))})(?!\w)", text, re.I):
            before, after = text[:m.start()], text[m.end():]
            told = re.search(r"\b(?:in|during|at|from|since) (?:the|this|that|an?) $", before, re.I) and re.match(
                rf"\s+{_THE_JOB},? I(?:'ve)?\b(?! (?:can|could|would|will|may|might|am|hope|want))", after, re.I)
            if _YOU_ARE.search(before):
                fits = re.search(_APPLYING + r"[^.,;]*\bas (?:an? |the |your )?$", before, re.I)
            else:
                fits = not told and (re.match(rf"\s+{_THE_JOB}", after, re.I) or re.search(
                    _APPLYING + rf"|\b(?:writing|interested|{_THE_JOB})", before, re.I))
            if fits:
                out += [text[last:m.start()], "the role"]
                last = m.end()
        return "".join(out) + text[last:]

    def _titles(self, text: str) -> list[tuple[str, bool]]:
        """The job titles in a sentence: (the words, does it say that you were one?)."""
        return [(text[a:b], _YOU_ARE.search(text[:a]) is not None) for a, b in self._title_spans(text)]

    def _over(self, text: str, ids: list[str]) -> list[str]:
        """A job is told as current only when its dates end in "Present"."""
        for a, b in self._title_spans(text):
            now = _IS_NOW.search(text[:a]) or re.search(r"\bas (?:an?|the|your) $", text[:a], re.I) and _WRITES_AS.search(text[b:])
            same = [j for j in self.held if _same_title(text[a:b], self._neutral(self.jobs.back(_flat(j.get("title") or ""))))]
            if now and same and not any(map(self._is_current, same)):
                return [f"says you are {'an' if text[a].lower() in 'aeiou' else 'a'} {text[a:b]} now, but {self._ended(same[0])}; say it in the past tense"]
        jobs = [j for j in self.held if any(x["id"] in ids for x in j.get("bullets") or [])]
        if not jobs or any(map(self._is_current, jobs)):
            return []
        did = {w.lower() for j in jobs for x in j["bullets"] if x["id"] in ids for w in _WORDS.findall(x["text"])}
        for m in _NOW_DOING.finditer(text):
            verb, doing = (m.group(1) or "").lower(), (m.group(2) or "").lower()
            if verb and _past_of(verb) & did or doing and {_root(doing)} & {_root(w) for w in did if w.endswith("ed") or w in _PAST.values()}:
                return [f"tells past work in the present tense: {m.group(0)}; {self._ended(jobs[0])}"]
        now = _AT_WORK_NOW.search(text)
        return [f"tells a past job in the present tense: {now.group(0)}; {self._ended(jobs[0])}"] if now else []

    @staticmethod
    def _ended(job: dict) -> str:
        found = _MONTH_YEAR.findall(job.get("dates") or "")
        return f"that job ended in {found[-1][0].title()} {found[-1][1]}" if len(found) > 1 else "that job's dates do not end in \"Present\""

    def _title_spans(self, text: str) -> list[list[int]]:
        known = [*(_flat(e.get("title") or "") for e in (self.run.get("plan") or {}).get("experience") or []), *self._role_names()]
        spans = [m.span() for t in known if t for m in re.finditer(rf"(?<!\w){re.escape(t)}(?!\w)", text, re.I)]
        words = list(re.finditer(r"[A-Za-z][\w'+#-]*", text))
        for i, w in enumerate(words):
            if not _TITLE_NOUN.search(w.group(0)):
                continue
            k = i
            while k and i - k < 5 and text[words[k - 1].end():words[k].start()].strip(" /&") == "" \
                    and words[k - 1].group(0).lower() not in LINKS | {"former", "i'm"}:
                k -= 1
            spans.append((words[k].start(), w.end()))
        joined: list[list[int]] = []
        for a, b in sorted(spans):
            if joined and a < joined[-1][1]:
                joined[-1][1] = max(b, joined[-1][1])
            else:
                joined.append([a, b])
        return joined

    def _wrong_title(self, text: str, ids: list[str]) -> list[str]:
        """A sentence may give you only the title of the job whose bullets it cites."""
        cited = [(i, self.sources[i]) for i in ids if i in self.sources]
        jobs = list(dict.fromkeys(x.label for _, x in cited if x.kind == "job"))
        held = [*jobs, *(t for i, _ in cited if i in self.shared for t in self.shared[i][0])]
        notes = " " + " ".join(w for _, x in cited if x.kind == "note" for w in _plain(x.text)) + " "
        in_sources = {w for _, x in cited for w in _plain(f"{x.text} {x.label}")}
        out, yours = [], []
        for title, you in self._titles(text):
            if not you:                             # someone else's title: from the source, or plain "manager"
                if len(_plain(title)) > 1 and title.lower() != "hiring manager" and not set(_plain(title)) <= in_sources:
                    out.append(f"names a job title that its sources do not have: {title}")
            elif f" {' '.join(_plain(title))} " in notes:
                continue
            elif any(_same_title(title, t) for t in held):
                yours.append(title)
            else:
                out.append(f"gives you the job title {title}, but the work it cites was done as {', '.join(jobs)}" if jobs
                           else f"gives you the job title {title}, with no bullet from such a job")
        if yours and not out:
            other = [x.label for i, x in cited if x.kind not in NO_WORK
                     and not (x.kind == "job" and any(_same_title(t, x.label) for t in yours))]
            if other:
                out.append(f"the job title {', '.join(yours)} is beside work that was not done in that job: "
                           + ", ".join(dict.fromkeys(other)))
        return out

    def _which_job(self, marked: str, text: str, ids: list[str]) -> list[str]:
        """Work you did is told as work in that past job, never so that it could be the job you want."""
        cited = [self._seen(self.sources[i]) for i in ids if i in self.sources and self.sources[i].kind not in NO_WORK]
        jobs = [x for x in cited if x.kind == "job"]
        if not self.short and jobs and _THERE.match(marked):
            return [] if self._named_before(ids) else ["\"There\" needs the job named in the sentence right before it"]
        said = _THAT_ROLE.search(text) if cited else None
        if said:
            return [f"\"{said.group(0)}\" could mean the job you want; " + (self._name_it(jobs) if jobs else "name the project instead")]
        if all(self._tells_no_work(text, x) for x in cited):
            return []
        if self.company:                            # your own employer is a placeholder here, so it never matches
            for m in re.finditer(rf"\b(?:at|with|for|within|in|by) {re.escape(self.company)}(?!\w)", text, re.I):
                if not re.search(rf"(?:\b{_THE_JOB}|\b(?:team|you|contact|applying|writing))$", text[:m.start()].rstrip(), re.I):
                    return [f"reads as if you did this work at {self.company}"]
        if not jobs or self.jobs.named(marked):
            return []
        for title, you in self._titles(text):
            if any(_same_title(title, x.label) for x in jobs) and (you or re.search(rf"\b(?:in|during|from) an? {re.escape(title)}", text, re.I)):
                return []
        return ["does not say in which job you did this; " + self._name_it(jobs)]

    def _named_before(self, ids: list[str]) -> bool:
        """Does the sentence before this one name the job, and cite it?"""
        s, of = self._last, self.jobs.place_of
        job = {of[i] for i in ids if i in of}
        if not s or len(job) != 1 or not job & {of[i] for i in s.sources if i in of}:
            return False
        marked = self.jobs.back(_flat(s.text))
        titles = {self._seen(self.sources[i]).label for i in ids if i in self.sources and i in of}
        return self.jobs.names.get(self.jobs.numbers[min(job)]) in self.jobs.named(marked) or any(
            you and any(_same_title(t, x) for x in titles) for t, you in self._titles(self._neutral(marked)))

    @staticmethod
    def _name_it(jobs: list[Source]) -> str:
        title = jobs[0].label
        return f"start with \"At\" and the employer, or with \"As a{'n' if title[:1].lower() in 'aeiou' else ''} {title}, I\""

    def _is_ask(self, text: str) -> bool:
        return bool((_REQUEST.search(text) or not self.short and _WELCOME.search(text)) and ("?" in text or not _DECLINE.search(text)))

    def _check_order(self, sentences: list[Sentence]) -> None:
        """The ask is the last sentence before the thank-you: after it comes nothing else."""
        asked = thanked = False
        for s in sentences:
            fact = any(i in self.sources and self.sources[i].kind not in ("note", "sent") for i in s.sources) or s.by == PROFILE
            for t in _SPLIT.split(self.jobs.back(s.text)):
                ask, thanks = self._is_ask(t), bool(_THANKS.search(t)) and not fact
                if asked and (ask and thanked or not ask and not thanks):
                    s.problems.append("comes after the ask; the ask must be the last sentence before the thank-you")
                    break
                asked, thanked = asked or ask, thanked or asked and thanks

    def _new_facts(self, text: str, sources: list[str]) -> list[tuple[str, list[str]]]:
        """The bullet checks for numbers, dates, tools and names. The first word has its capital from its place, so it
        is no name for that alone. It is one if it is a tool on the master or a term of the posting."""
        first = re.match(r"[A-Z][a-z']+(?![A-Za-z])", text)
        if first and (first.group(0).lower() in LINKS or first.group(0) not in self._terms()):
            text = first.group(0).lower() + text[first.end():]
        text = _ONE.sub("a", text)
        return new_fact_problems("so " + text, sources, self.tools, self.truth, known=[*_MINE, "LinkedIn"])

    def _terms(self) -> set[str]:
        """The names among the master's tools and the posting's requirements, word by word."""
        req = self.run.get("requirements") or {}
        out: set[str] = set()
        for term in [*self.tools, *(str(x) for g in ("required", "preferred") for x in req.get(f"{g}_skills") or [])]:
            words = _WORDS.findall(term)
            out |= {w for n, w in enumerate(words) if w[:1].isupper() and (n or len(words) == 1 or term in self.tools)}
        return out

    def _ownership(self, text: str, cited: dict[str, Source], said: str) -> list[str]:
        out = []
        for x in cited.values():
            scope = [w for w in OWNERSHIP_WORDS if x.kind != "note" and _has(w, x.text, case=False)]
            if scope and not any(_has(w, text, case=False) for w in scope) and not self._tells_no_work(text, x):
                out.append(f"stronger ownership: the source says {scope[0]!r}")
        have = {w.lower() for w in _WORDS.findall(said)}
        allowed = have | {y for v, same in VERB_SYNONYMS.items() if v in have for y in same}
        new = [w for w in STRONG_OWNERSHIP if _has(w, text, case=False) and w not in allowed]
        return out + ([f"stronger ownership than its sources: {', '.join(new)}"] if new else [])

    def _tells_no_work(self, text: str, x: Source) -> bool:
        """Only the job title, the role and plain words: "I am a Junior Security Analyst writing about the role"."""
        text = re.sub(rf"(?<!\w){re.escape(x.label)}(?!\w)", " ", self._without(text), flags=re.I)
        told = {_root(w.lower()) for w in _WORDS.findall(text)} - _LINK_ROOTS - _PLAIN_ROOTS
        return not told & {_root(w.lower()) for w in _WORDS.findall(x.text)}

    def _about_company(self, text: str) -> bool:
        return bool(_COMPANY.search(text) or self.company and re.search(rf"(?<!\w){re.escape(self.company)}(?!\w)", text, re.I))

    def _states_company(self, text: str) -> bool:
        names = _TEAM + r"|(?<!if )(?<!when )(?<!whether )you" + (f"|{re.escape(self.company)}" if self.company else "")
        return not text.endswith("?") and re.search(rf"\b(?:{names}){_DOES}", text, re.I) is not None

    @staticmethod
    def _weight(text: str) -> int:
        """How many words of the sentence carry meaning."""
        return len({_root(w.lower()) for w in _WORDS.findall(text) if len(w) > 2} - _LINK_ROOTS)

    def _unsupported(self, text: str, cited: dict[str, Source], said: str) -> list[str]:
        """Words that carry meaning and are neither linking words nor in the sources, the job's name, or a
        requirement one of these sources proves."""
        asked = " ".join(r["requirement"] for r in self.proves if set(r["sources"]) & set(cited))
        words = [w.lower() for w in _WORDS.findall(f"{said} {asked} {self.company}")]
        have = {_root(w) for w in words} | {_root(y) for w in words for y in VERB_SYNONYMS.get(w, [])}
        out = []
        for w in _WORDS.findall(text):
            low = re.sub(r"'(?:s|m|ve|d|ll|re)$", "", w.lower())
            low = low[:-3] if low.endswith("n't") else low
            if len(low) < 3 or low in LINKS or _root(low) in self.plain or _root(low) in _LINK_ROOTS or _root(low) in have or low in out:
                continue
            out.append(low)
        return out

    def _style(self, d: Draft) -> list[str]:
        """What code can see of your style rules. These never make an item UNVERIFIED."""
        out = []
        texts = [t for s in d.sentences for t in _SPLIT.split(self.jobs.back(s.text)) if t]
        sizes = [len(t.split()) for t in texts]
        words = (self.limits.get(d.kind) or {}).get("words")
        thin = not self.short and len(self.matches) < 2         # a shorter letter is right then
        if words and not (0 if thin else words[0]) <= sum(sizes) <= words[1]:
            out.append(f"{words_said(sum(sizes))}; the aim is {words[0]} to {words[1]}")
        wrap = [t for t in texts if _WRAP_UP.search(t)]
        if wrap:
            out.append(f"wrap-up line: {wrap[0]}")
        for (a, b), (x, y) in zip(zip(texts, texts[1:]), zip(sizes, sizes[1:])):
            if max(x, y) <= 8 and abs(x - y) <= 2 and a.split()[0].lower() == b.split()[0].lower():
                out.append(f"two short parallel sentences: {a} {b}")
        if len(sizes) >= 4 and max(sizes) - min(sizes) < 5:
            out.append("the sentences are all about the same length")
        said = [t for t in texts if self._is_ask(t)]
        if len(said) != 1:
            out.append(f"{len(said)} asks; one is enough" if said else "no clear ask")
        if not self.short:
            out += self._letter_style(d, texts, thin)
        else:
            if d.kind != "connection_note" and not (texts and _THANKS.search(texts[-1])):
                out.append("no thank-you at the end")
            same = {" ".join(_plain(t)) for t in said} & {" ".join(_plain(t)) for t in self.jobs.split(self.before) if self._is_ask(t)}
            if same:
                out.append(SAME_ASK)
            thanks = {" ".join(_plain(t)) for t in texts[-1:] if _THANKS.search(t)}
            if thanks & {" ".join(_plain(t)) for t in self.jobs.split(self.before)}:
                out.append(SAME_THANKS)
            named = [self.jobs.names[int(n)] for t in texts for n in _JOB.findall(t) if self.jobs.names.get(int(n))]
            out += [f"{x} is named {named.count(x)} times; once is enough" for x in dict.fromkeys(named) if named.count(x) > 1]
            if any("why_company" in s.sources and not _SAYS_WHY.search(self.jobs.back(s.text)) for s in d.sentences):
                out.append("the sentence about the company stands alone; say in it why you write")
            if d.kind == "connection_note" and len(texts) > 2:
                out.append(f"{len(texts)} sentences; the aim is one reason to connect and a short ask")
            told = next((n for n, s in enumerate(d.sentences, 1) if "how" in s.sources), 0)
            if d.kind == "referral_ask" and self.inputs.how and told > 2:
                out.append(f"how you know them comes in sentence {told}; the aim is the first or second")
            facts = {i for s in d.sentences for i in s.sources if i in self.sources and self.sources[i].kind not in ("note", "sent")}
            if len(facts) > 3:
                out.append(f"{len(facts)} facts from your resume; the aim is one or two beside who you are")
            for name in ("how", "why_company"):
                uses = sum(1 for s in d.sentences if name in s.sources)
                if getattr(self.inputs, name) and uses != 1:
                    out.append(f"\"{BOXES[name]}\" is used in {uses} sentences; the aim is one")
            if any(_LINK.search(t) for t in texts):
                out.append("has a link in the text")
        return out

    def _letter_style(self, d: Draft, texts: list[str], thin: bool) -> list[str]:
        """The style of docs/cover_letter_rules.md that code can see."""
        out, kinds = [], lambda s: {self.sources[i].kind for i in s.sources if i in self.sources}      # noqa: E731
        many = len({s.paragraph for s in d.sentences})
        if not (3 if thin else 4) <= many <= 5:
            out.append(f"{_count(many, 'paragraph')}; the aim is 4 or 5")
        if not (texts and _THANKS.search(texts[-1])):
            out.append("no thank-you at the end")
        for name in LETTER_BOXES:
            uses = sum(1 for s in d.sentences if name in s.sources)
            if getattr(self.inputs, name) and not uses:
                out.append(f"\"{BOXES[name]}\" is not used")
            elif uses > 1 and name != "why_company":
                out.append(f"\"{BOXES[name]}\" is used in {uses} sentences; the aim is one")
        opening = [s for s in d.sentences if s.paragraph == d.sentences[0].paragraph] if d.sentences else []
        if not any("why_company" in s.sources if self.inputs.why_company else "posting" in kinds(s) for s in opening):
            out.append("the opening has no hook: " + ("the detail from \"Why this company\"" if self.inputs.why_company else "one item the posting asks for"))
        first = " ".join(s.text for s in opening)
        lacks = [x for x, there in (("the role", not self.role or any(_has(r, first, case=False) for r in self._role_names())
                                     or self.role == OPEN_ROLE and _has(OPEN_ROLE, first, case=False)),
                                    ("the company", not self.company or _has(self.company, first, case=False))) if not there]
        if lacks:
            out.append("the opening does not name " + " or ".join(lacks))
        out += self._told_twice(d)
        told = {i for s in d.sentences for i in s.sources}
        shown = self._proven_by(told) if self.wide else sum(1 for m in self.matches if m.id in told or m.more and m.more[0] in told)
        if thin:
            out.append(("only one strong match" if self.matches else "no strong match") + " with this posting, so this letter may not be worth sending")
        elif shown < 2:
            out.append(f"{_count(shown, 'matched requirement')}; the aim is at least 2")
        role = [n for n in self._role_names() if n]
        for n, s in enumerate(d.sentences):
            if "why_company" not in s.sources or n + 1 < len(d.sentences) and "why_company" in d.sentences[n + 1].sources:
                continue
            near = d.sentences[n:n + 2]
            if not any(_TO_ROLE.search(x.text) or "posting" in kinds(x) or any(_has(r, x.text, case=False) for r in role) for x in near):
                out.append("the detail about the company is not tied to the role in the same or the next sentence")
        for a, b in zip(texts, texts[1:]):
            out += [f"{x} is named in two sentences in a row" for x in self._names_in(a) if x in self._names_in(b)]
        for t in texts:
            if _NOT_JUST.search(t):
                out.append(f"a \"not just X, but Y\" sentence: {t}")
            if _WAY_NEVER.search(t):
                out.append(f"an \"in a way X never did\" sentence: {t}")
            if _MORAL.search(t) and len(t.split()) <= 12 and not self._is_ask(t):
                out.append(f"reads like a moral: {t}")
        return list(dict.fromkeys(out))

    def _proven_by(self, told: set[str]) -> int:
        """How many requirements the lines that were used prove."""
        plan = self.run.get("plan") or {}
        only = {k: [{**e, "bullets": [b for b in e["bullets"] if b["id"] in told]} for e in plan.get(k) or []] for k in ("experience", "projects")}
        only["certifications"] = [c for n, c in enumerate(self.master.get("certifications") or [], 1) if f"cert_{n}" in told]
        return len(find(only, self.run.get("requirements"), JDMatcher.from_cfg(self.cfg)))

    def _told_twice(self, d: Draft) -> list[str]:
        """Two sentences that tell the same part of one bullet: at least three words of it, and most of what the shorter one takes."""
        out = []
        for i, x in self.sources.items():
            if x.kind in NO_WORK or i == NOW:
                continue
            title = {_root(w) for w in _plain(x.label)} if x.kind == "job" else set()
            own = {_root(w) for w in _plain(self._seen(x).text)} - _LINK_ROOTS - title
            taken = [own & {_root(w) for w in _plain(self._neutral(self.jobs.back(s.text)))} for s in d.sentences if i in s.sources]
            if any(len(a & b) >= 3 and 5 * len(a & b) >= 3 * min(len(a), len(b)) for n, a in enumerate(taken) for b in taken[n + 1:]):
                out.append(f"tells the same bullet twice: {x.text}")
        return out

    def _names_in(self, text: str) -> list[str]:
        """The job titles and companies this sentence names, with the real names of your employers."""
        out = [self.jobs.names[int(n)] for n in _JOB.findall(text) if self.jobs.names.get(int(n))]
        if self.company and re.search(rf"(?<!\w){re.escape(self.company)}(?!\w)", text, re.I):
            out.append(self.company)
        role, titles = next((r for r in self._role_names() if _has(r, text, case=False)), ""), [_flat(j.get("title") or "") for j in self.held]
        mine = [t for t in dict.fromkeys(titles) if t and _has(t, text, case=False)]
        return list(dict.fromkeys(out + ([self.role] if role else []) + [t for t in mine if t != role]))


def _count(n: int, what: str) -> str:
    return f"{n} {what}{'' if n == 1 else 's'}"


def _pages(pdf: Path) -> int:
    from pypdf.errors import PyPdfError

    from .fit import pdf_pages
    try:
        return pdf_pages(pdf)
    except PyPdfError:                              # it is only for a style note
        return 1


def make_letter(maker: Maker, draft: Draft) -> dict[str, Path]:
    """The cover letter's .docx and .pdf in the output folder, as {"docx": path, "pdf": path}."""
    from . import fit
    from .build import build_letter
    from .pipeline import safe_name
    from .scoring.pdftext import letter_rows
    from .scoring.scorecard import unverified_paths
    cfg, name = maker.cfg, author_from_header(maker.master["header"])
    base = Path(cfg["output_dir"]) / f"{safe_name(name)}_Cover_Letter_{safe_name(maker.company or 'Company')}"
    docx, pdf = base.with_name(base.name + ".docx"), base.with_name(base.name + ".pdf")
    if not draft.verified:
        docx, pdf = unverified_paths(docx, pdf)
    resume = next((f["data"] for f in maker.run.get("files") or [] if f["kind"] == "docx"), None)
    build_letter(maker.run["plan"], draft, docx, name, resume)
    say(f"Making the PDF of {docx.name}")
    converter = fit.make_converter(cfg.get("pdf_engine", "word"), cfg.get("word_timeout_seconds", 120))
    try:
        converter.convert(docx, pdf)
    finally:
        converter.close()
    draft.style_notes = [x for x in draft.style_notes if x != LONGER] + ([LONGER] if _pages(pdf) > 1 else [])
    draft.pdf_check = letter_rows(docx, pdf)
    return {"docx": docx, "pdf": pdf}
