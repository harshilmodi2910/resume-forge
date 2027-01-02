"""Build the ATS-safe .docx (resume_forge_spec.md Sections 10 and 11).

Every paragraph uses one named RF style, one per hierarchy level. Sizes and
spacing live only in those styles, never on single paragraphs. Runs set only
the font name, colour and bold/italic weight. The only paragraph-level setting
is "keep with next" on bullets, which keeps each entry on one page (10.5).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timezone
from io import BytesIO
from pathlib import Path

from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING, WD_TAB_ALIGNMENT
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Inches, Pt, RGBColor

from .measure import project_line_layout
from .textutil import SEP, clean_chars

FONT = "Calibri"
BLACK = RGBColor(0, 0, 0)
LINK_COLOR = "1F4E79"          # dark blue: hyperlink text only (spec 10.1, 10.6)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_WEB = re.compile(r"(?:https?://)?(?:www\.)?[\w-]+(?:\.[\w-]+)*\.[a-z]{2,}(?:/\S*)?", re.I)


def _link_key(text: str) -> str:
    return re.sub(r"^(?:https?://)?(?:www\.)?", "", text.strip().lower()).rstrip("/")


def link_target(text: str, master_links: list[dict]) -> str | None:
    """Where a piece of visible header text links to. The master's own target, exactly as
    written, wins; otherwise a link is built from the text (https:// in front, mailto: for an
    email); None if the text is not a link (a place, a phone number)."""
    key = _link_key(text)
    for lk in master_links or []:
        if lk.get("url") and (_link_key(lk.get("text", "")) == key or _link_key(lk["url"]) == key):
            return lk["url"]
    t = text.strip()
    if _EMAIL.fullmatch(t):
        return f"mailto:{t}"
    if _WEB.fullmatch(t):
        return t if re.match(r"https?://", t, re.I) else f"https://{t}"
    return None
# The order of the sections of every resume (spec 10.2), and the only place that sets it. A section the spec does not name goes last.
SECTION_ORDER = ("summary", "education", "certifications", "skills", "experience", "projects")
DEFAULT_HEADINGS = {"summary": "Summary", "skills": "Technical Skills", "experience": "Professional Experience",
                    "projects": "Projects", "certifications": "Certifications", "education": "Education"}


def heading_of(key: str, headings: dict | None) -> str:
    """What a resume calls a section: the master's own heading, except that skills are always "Technical Skills" (in capitals when
    the master writes its headings that way)."""
    own = (headings or {}).get(key) or ""
    if key == "skills":
        return DEFAULT_HEADINGS[key].upper() if own.isupper() else DEFAULT_HEADINGS[key]
    return own or DEFAULT_HEADINGS[key]


# Style names (spec 10.1). RF Body holds summary lines and sections the spec does not name.
S_NAME, S_CONTACT, S_HEADING = "RF Name", "RF Contact", "RF Section"
S_TITLE, S_TITLE_FIRST, S_SUB = "RF Entry", "RF Entry First", "RF Sub"
S_BULLET, S_SKILL, S_BODY = "RF Bullet", "RF Skill", "RF Body"
RF_STYLES = (S_NAME, S_CONTACT, S_HEADING, S_TITLE, S_TITLE_FIRST, S_SUB, S_BULLET, S_SKILL, S_BODY)

BULLET_TEXT_IN = 0.35     # text starts here (10.4)
BULLET_AT_IN = 0.15       # bullet sits here


@dataclass
class Settings:
    """Starting values (spec 10.1) and the fitting knobs (12.1, 12.2)."""
    bullet_after: float = 2.0      # L6 bullets and L7 skill lines, pt
    heading_before: float = 10.0   # L3, pt
    entry_before: float = 6.0      # L4 (not the first entry under a heading), pt
    margin: float = 0.6            # in, left and right (and top and bottom until margin_tb is set)
    margin_tb: float | None = None # in, top and bottom only (12.1 step 5); None follows margin
    font_step: int = 0             # 12.2: every level shrinks 0.5 pt per step

    # fixed values
    heading_after: float = 3.0
    name_after: float = 2.0
    sub_after: float = 2.0

    @property
    def name(self) -> float:
        return max(18.0, 20.0 - 0.5 * self.font_step)

    @property
    def heading(self) -> float:
        return max(11.0, 12.0 - 0.5 * self.font_step)

    @property
    def body(self) -> float:
        return max(10.0, 11.0 - 0.5 * self.font_step)

    @property
    def contact(self) -> float:
        return max(10.0, 10.5 - 0.5 * self.font_step)

    @property
    def top_bottom(self) -> float:
        return self.margin if self.margin_tb is None else self.margin_tb

    @property
    def text_width_in(self) -> float:
        return 8.5 - 2 * self.margin


@dataclass(frozen=True)
class Look:
    """How a letter is laid out, where it differs from a letter by the AI."""
    after: float        # space after a paragraph, pt
    line: float         # line spacing, 1 is single
    margin: float       # in, all four
    body: float         # text size, pt; the header is scaled with it


MAX_FONT_STEP = 2   # body 11 -> 10 pt


# ---------------------------------------------------------------- helpers

def _set_fonts(el):
    rpr = el.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = parse_xml(f"<w:rFonts {nsdecls('w')}/>")
        rpr.insert(0, rfonts)
    for attr in list(rfonts.attrib):
        del rfonts.attrib[attr]
    for attr in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
        rfonts.set(qn(attr), FONT)


_PBDR_SUCCESSORS = ("w:shd", "w:tabs", "w:suppressAutoHyphens", "w:kinsoku", "w:wordWrap",
                    "w:overflowPunct", "w:topLinePunct", "w:autoSpaceDE", "w:autoSpaceDN", "w:bidi",
                    "w:adjustRightInd", "w:snapToGrid", "w:spacing", "w:ind", "w:contextualSpacing",
                    "w:mirrorIndents", "w:suppressOverlap", "w:jc", "w:textDirection", "w:textAlignment",
                    "w:textboxTightWrap", "w:outlineLvl", "w:divId", "w:cnfStyle", "w:rPr", "w:sectPr",
                    "w:pPrChange")


def author_from_header(header: list[str]) -> str:
    """The document author is the first line of the resume header (the candidate's name)."""
    name = clean_chars(header[0]).strip() if header else ""
    if not name:
        raise ValueError("The resume header is empty, so there is no name for the document author.")
    return name


def shown_projects(plan: dict) -> list[dict]:
    """The projects that are on the page."""
    return [pr for pr in plan.get("projects") or [] if pr.get("selected", True) and pr["bullets"]]


class Builder:
    def __init__(self, plan: dict, settings: Settings, author: str):
        self.plan = plan
        self.s = settings
        self.author = author
        self.doc = Document()
        self._prepare()

    # ---------------------------------------------------------- document
    def _prepare(self):
        doc, s = self.doc, self.s
        pkg = doc.part.package
        for rid, rel in list(pkg.rels.items()):
            if rel.reltype.endswith("/thumbnail"):
                del pkg.rels[rid]
        for rid, rel in list(doc.part.rels.items()):
            if rel.reltype.endswith("/customXml"):
                del doc.part.rels[rid]
        body = doc.element.body
        for p in list(body.iterchildren(qn("w:p"))):
            body.remove(p)            # the template's empty paragraph

        rpr_default = doc.styles.element.find(qn("w:docDefaults") + "/" + qn("w:rPrDefault") + "/" + qn("w:rPr"))
        if rpr_default is not None:
            rfonts = rpr_default.find(qn("w:rFonts"))
            if rfonts is None:
                rfonts = parse_xml(f"<w:rFonts {nsdecls('w')}/>")
                rpr_default.insert(0, rfonts)
            for attr in list(rfonts.attrib):
                del rfonts.attrib[attr]
            for attr in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
                rfonts.set(qn(attr), FONT)

        normal = doc.styles["Normal"]
        normal.font.name = FONT
        normal.font.size = Pt(s.body)
        normal.font.color.rgb = BLACK
        _set_fonts(normal.element)
        normal.paragraph_format.space_before = Pt(0)
        normal.paragraph_format.space_after = Pt(0)
        normal.paragraph_format.line_spacing_rule = WD_LINE_SPACING.SINGLE

        for section in doc.sections:
            section.page_width, section.page_height = Inches(8.5), Inches(11)
            section.left_margin = section.right_margin = Inches(s.margin)
            section.top_margin = section.bottom_margin = Inches(s.top_bottom)
            # Always 0.3 in, and no header or footer part is ever written, so the empty header
            # and footer can never push body text down, even with 0.4 in top and bottom margins.
            section.header_distance = Inches(0.3)
            section.footer_distance = Inches(0.3)
            section.header.is_linked_to_previous = True
            section.footer.is_linked_to_previous = True

        self.text_width = Inches(s.text_width_in)
        self.bullet_num = self._bullet_numbering()
        self._styles()

        cp = doc.core_properties
        now = datetime.now(timezone.utc).replace(microsecond=0, tzinfo=None)
        cp.author = self.author
        cp.last_modified_by = self.author
        for f in ("title", "subject", "keywords", "comments", "category", "content_status",
                  "identifier", "language", "version"):
            setattr(cp, f, "")
        cp.revision = 1
        cp.created = now
        cp.modified = now
        cp.last_printed = now

    def _bullet_numbering(self) -> int:
        numbering = self.doc.part.numbering_part.element
        ids = [int(a.get(qn("w:abstractNumId"))) for a in numbering.findall(qn("w:abstractNum"))]
        aid = max(ids, default=0) + 1
        left = int(BULLET_TEXT_IN * 1440)
        hanging = int((BULLET_TEXT_IN - BULLET_AT_IN) * 1440)
        el = parse_xml(
            f'<w:abstractNum {nsdecls("w")} w:abstractNumId="{aid}">'
            '<w:multiLevelType w:val="singleLevel"/>'
            '<w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="bullet"/>'
            '<w:lvlText w:val="\u2022"/><w:lvlJc w:val="left"/>'
            f'<w:pPr><w:ind w:left="{left}" w:hanging="{hanging}"/></w:pPr>'
            f'<w:rPr><w:rFonts w:ascii="{FONT}" w:hAnsi="{FONT}" w:eastAsia="{FONT}" w:cs="{FONT}"/>'
            '<w:color w:val="000000"/></w:rPr></w:lvl></w:abstractNum>')
        first_num = numbering.find(qn("w:num"))
        if first_num is not None:
            first_num.addprevious(el)
        else:
            numbering.append(el)
        return numbering.add_num(aid).numId

    def _style(self, name, size, *, bold=False, italic=False, align=WD_ALIGN_PARAGRAPH.LEFT,
               before=0.0, after=0.0, keep_next=False, keep_lines=False, right_tab=False):
        st = self.doc.styles.add_style(name, WD_STYLE_TYPE.PARAGRAPH)
        st.base_style = self.doc.styles["Normal"]
        st.quick_style = True
        f = st.font
        f.name = FONT
        f.size = Pt(size)
        f.bold = bold
        f.italic = italic
        f.underline = False
        f.color.rgb = BLACK
        _set_fonts(st.element)
        pf = st.paragraph_format
        pf.alignment = align
        pf.space_before = Pt(before)
        pf.space_after = Pt(after)
        pf.line_spacing_rule = WD_LINE_SPACING.SINGLE
        pf.keep_with_next = keep_next
        pf.keep_together = keep_lines
        pf.widow_control = True
        if right_tab:
            pf.tab_stops.add_tab_stop(self.text_width, WD_TAB_ALIGNMENT.RIGHT)
        return st

    def _styles(self):
        s = self.s
        self._style(S_NAME, s.name, bold=True, align=WD_ALIGN_PARAGRAPH.CENTER, after=s.name_after)
        self._style(S_CONTACT, s.contact, align=WD_ALIGN_PARAGRAPH.CENTER)
        heading = self._style(S_HEADING, s.heading, bold=True, before=s.heading_before,
                              after=s.heading_after, keep_next=True)
        ppr = heading.element.get_or_add_pPr()
        border = parse_xml(f'<w:pBdr {nsdecls("w")}><w:bottom w:val="single" w:sz="6" '
                           'w:space="1" w:color="000000"/></w:pBdr>')   # 0.75 pt, 1 pt gap
        ppr.insert_element_before(border, *_PBDR_SUCCESSORS)
        self._style(S_TITLE, s.body, before=s.entry_before, keep_next=True, right_tab=True)
        self._style(S_TITLE_FIRST, s.body, before=0, keep_next=True, right_tab=True)
        self._style(S_SUB, s.body, after=s.sub_after, keep_next=True, right_tab=True)
        bullet = self._style(S_BULLET, s.body, after=s.bullet_after, keep_lines=True)
        bullet.paragraph_format.left_indent = Inches(BULLET_TEXT_IN)
        bullet.paragraph_format.first_line_indent = -Inches(BULLET_TEXT_IN - BULLET_AT_IN)
        numpr = bullet.element.get_or_add_pPr().get_or_add_numPr()
        numpr.get_or_add_ilvl().val = 0
        numpr.get_or_add_numId().val = self.bullet_num
        self._style(S_SKILL, s.body, after=s.bullet_after)
        self._style(S_BODY, s.body, after=s.bullet_after, right_tab=True)

    # ------------------------------------------------------------ pieces
    def para(self, style):
        return self.doc.add_paragraph(style=style)

    def run(self, p, text, bold=False, italic=False):
        r = p.add_run(clean_chars(text))
        r.bold = bool(bold)
        r.italic = bool(italic)
        r.font.name = FONT
        r.font.color.rgb = BLACK
        _set_fonts(r._r)
        return r

    def with_bold(self, p, text, terms=(), spans=()):
        """Write text with the first occurrence of each bold term in bold (spec 11). spans: bold parts that are known already."""
        from .validators import find_whole
        spans = [tuple(x) for x in spans or ()]
        for t in terms or []:
            i = find_whole(t, text)
            if i >= 0 and not any(a < i + len(t) and i < b for a, b in spans):
                spans.append((i, i + len(t)))
        pos = 0
        for a, b in sorted(spans):
            if a > pos:
                self.run(p, text[pos:a])
            self.run(p, text[a:b], bold=True)
            pos = b
        if pos < len(text):
            self.run(p, text[pos:])

    def hyperlink(self, p, text, url):
        rid = p.part.relate_to(url, RT.HYPERLINK, is_external=True)
        link = parse_xml(
            f'<w:hyperlink {nsdecls("w", "r")} r:id="{rid}" w:history="1"><w:r><w:rPr>'
            f'<w:rFonts w:ascii="{FONT}" w:hAnsi="{FONT}" w:eastAsia="{FONT}" w:cs="{FONT}"/>'
            f'<w:b w:val="0"/><w:i w:val="0"/><w:color w:val="{LINK_COLOR}"/><w:u w:val="none"/>'
            '</w:rPr><w:t xml:space="preserve"></w:t></w:r></w:hyperlink>')
        link.find(".//" + qn("w:t")).text = clean_chars(text)
        p._p.append(link)

    def target(self, part: str) -> str | None:
        return link_target(part, self.plan.get("header_links") or [])

    def contact_line(self, line):
        """A header line with each link part clickable; the text stays exactly as in the master."""
        p = self.para(S_CONTACT)
        parts = line.split(" | ")
        for i, part in enumerate(parts):
            if i:
                self.run(p, " | ")
            lead = part[:len(part) - len(part.lstrip())]
            tail = part[len(part.rstrip()):]
            url = self.target(part)
            if url and part.strip():
                if lead:
                    self.run(p, lead)
                self.hyperlink(p, part.strip(), url)
                if tail:
                    self.run(p, tail)
            elif part:
                self.run(p, part)

    def heading_text(self, key: str) -> str:
        return heading_of(key, self.plan.get("headings"))

    def heading(self, key, text=None):
        p = self.para(S_HEADING)
        self.run(p, text or self.heading_text(key), bold=True)
        self.first_entry = True

    def entry_title(self):
        style = S_TITLE_FIRST if self.first_entry else S_TITLE
        self.first_entry = False
        return self.para(style)

    def bullets(self, items):
        """Bullets of one entry. All but the last keep with the next paragraph, so a job or
        project never splits across pages (10.5)."""
        for i, b in enumerate(items):
            p = self.para(S_BULLET)
            if i < len(items) - 1:
                p.paragraph_format.keep_with_next = True
            self.with_bold(p, b["text"], b.get("bold"), b.get("spans"))

    # ------------------------------------------------------------ sections
    def header(self) -> None:
        header = [h for h in self.plan["header"] if h.strip()]
        self.run(self.para(S_NAME), header[0], bold=True)
        for line in header[1:]:
            self.contact_line(line)

    def save(self, path: str | Path) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.doc.save(str(path))
        return path

    def build(self, path: str | Path) -> Path:
        self.header()
        for key in SECTION_ORDER:
            getattr(self, f"{key}_section")()
        for other in self.plan.get("other_sections", []):
            self.heading("other", other["heading"])
            for line in other["lines"]:
                self.run(self.para(S_BODY), line)
        return self.save(path)

    def summary_section(self) -> None:
        if self.plan["summary"]:
            self.heading("summary")
            bold = self.plan.get("summary_spans") or [()] * len(self.plan["summary"])
            for line, spans in zip(self.plan["summary"], bold):
                self.with_bold(self.para(S_BODY), line, spans=spans)

    def education_section(self) -> None:
        if not self.plan["education"]:
            return
        self.heading("education")
        flags = self.plan.get("education_bold") or []
        for i, line in enumerate(self.plan["education"]):
            is_title = flags[i] if i < len(flags) else (i % 2 == 0)
            segs = line.split(SEP)
            p = self.entry_title() if is_title else self.para(S_SUB)
            self.run(p, segs[0], bold=is_title, italic=not is_title)
            for seg in segs[1:]:
                self.run(p, "\t" + seg)

    def certifications_section(self) -> None:
        if self.plan["certifications"]:
            self.heading("certifications")
            for line in self.plan["certifications"]:
                self.run(self.para(S_BULLET), line)

    def skills_section(self) -> None:
        if not self.plan["skills"]:
            return
        self.heading("skills")
        for sk in self.plan["skills"]:
            p = self.para(S_SKILL)
            if sk["label"]:
                self.run(p, sk["label"] + ":", bold=True)
                self.run(p, " " + ", ".join(sk["items"]))
            else:
                self.run(p, ", ".join(sk["items"]))

    def experience_section(self) -> None:
        if not self.plan["experience"]:
            return
        self.heading("experience")
        for job in self.plan["experience"]:
            p = self.entry_title()
            self.run(p, job["title"], bold=True)
            self.run(p, "\t" + job["dates"])
            p = self.para(S_SUB)
            self.run(p, job["company"], italic=True)
            if job.get("location"):
                self.run(p, "\t" + job["location"])
            self.bullets(job["bullets"])

    def projects_section(self) -> None:
        projects = self.shown_projects()
        if projects:
            self.heading("projects")
            for pr in projects:
                self.project_line(pr)
                self.bullets(pr["bullets"])

    def shown_projects(self) -> list[dict]:
        return shown_projects(self.plan)

    def project_line(self, pr):
        """**name** | *tech stack* | *label*, link right-aligned on the same line (10.3)."""
        lay = project_line_layout(pr, self.s, self.plan.get("project_display_names"),
                                  self.plan.get("project_labels"), whole=bool(self.plan.get("whole_project_lines")))
        p = self.entry_title()
        self.run(p, lay.name, bold=True)
        for seg in lay.tech + lay.labels:
            self.run(p, " | ")
            self.run(p, seg, italic=True)
        if lay.link:
            self.run(p, "\t")
            if lay.url:
                self.hyperlink(p, lay.link, lay.url)
            else:
                self.run(p, lay.link)
        pr["_layout"] = {"name": lay.name, "tech": lay.tech, "labels": lay.labels, "link": lay.link,
                         "fits": lay.fits, "steps": lay.steps}


def build_docx(plan: dict, settings: Settings, path: str | Path, author: str) -> Path:
    return Builder(plan, settings, author).build(path)


def build_letter(plan: dict, draft, path: str | Path, author: str, resume: bytes | None = None, look: Look | None = None) -> Path:
    """A cover letter (messages.Draft) under the resume's header, on as many pages as it needs.
    resume: the resume's .docx, whose header sizes are used when page fitting made them smaller.
    look: for a pasted letter, which is fitted to one page."""
    b = Builder(plan, Settings(margin=look.margin if look else 1.0, bullet_after=look.after if look else 9.0), author)
    if resume:
        styles = Document(BytesIO(resume)).styles
        for name in (S_NAME, S_CONTACT):
            if name in styles and styles[name].font.size:
                b.doc.styles[name].font.size = styles[name].font.size
    if look:
        scale = look.body / b.s.body
        b.doc.styles[S_BODY].font.size = Pt(look.body)
        b.doc.styles[S_BODY].paragraph_format.line_spacing = look.line
        for name in (S_NAME, S_CONTACT) if scale != 1 else ():          # Word knows half points only
            b.doc.styles[name].font.size = Pt(round(b.doc.styles[name].font.size.pt * scale * 2) / 2)
    b.header()
    today = date.today()
    first = b.para(S_BODY)
    first.paragraph_format.space_before = Pt(16 if look is None else 6 + look.after)
    b.run(first, f"{today:%B} {today.day}, {today.year}")
    for text in (draft.greeting, *draft.paragraphs):
        b.run(b.para(S_BODY), text)
    word, _, name = draft.closing.partition("\n")
    end = b.para(S_BODY)
    end.paragraph_format.keep_with_next = True
    b.run(end, word)
    b.run(b.para(S_BODY), name)
    return b.save(path)
