"""L10: nothing personal or secret may be committed.

Lists every file git would commit (tracked, plus untracked files not ignored) and fails
if any is a real resume, master.json, generated output, a log, a saved job posting, the candidate's own
config.yaml, a key file, or a text file that looks like it holds an API key.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path, PurePosixPath

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]

AI_TOOLS = {".claude", "claude.md", "claude.local.md", "agents.md", "gemini.md", ".mcp.json", ".cursor", ".cursorrules", "copilot-instructions.md"}
# (description, test on the repo-relative POSIX path)
FORBIDDEN = [
    ("candidate config (commit config.example.yaml instead)", lambda p: re.fullmatch(r"config(?!\.example\.).*\.yaml", p.name)),
    ("your answers (commit profile.example.yaml instead)", lambda p: re.fullmatch(r"profile(?!\.example\.).*\.yaml", p.name)),
    ("your Answer bank (commit answers.example.yaml instead)", lambda p: re.fullmatch(r"answers(?!\.example\.).*\.yaml", p.name)),
    ("master.json", lambda p: re.fullmatch(r"master(\..+)?\.json", p.name)),
    ("resume .docx outside examples/", lambda p: p.suffix.lower() == ".docx" and p.parts[0] != "examples"),
    ("PDF", lambda p: p.suffix.lower() == ".pdf"),
    ("generated output", lambda p: p.parts[0] == "output"),
    ("history or a backup of it", lambda p: re.search(r"\.db(\.part|-journal|-wal|-shm)?$", p.name)),
    ("exported run", lambda p: p.suffix.lower() == ".zip"),
    ("log", lambda p: p.parts[0] == "logs"),
    ("saved job posting", lambda p: p.parts[0] == "jobs"),
    ("cached AI answer", lambda p: p.parts[0] == "cache"),
    ("environment file", lambda p: p.name == ".env" or (p.name.startswith(".env.") and p.name != ".env.example")),
    ("settings of an AI tool", lambda p: AI_TOOLS & {x.lower() for x in p.parts} or p.name.lower().startswith(".aider")),
    ("key file", lambda p: p.suffix.lower() in (".key", ".pem")),
]
# Shapes of real keys. None of these patterns can match its own source text.
KEY_SHAPES = [
    re.compile(r"AIza[0-9A-Za-z_\-]{35}"),                     # Google / Gemini
    re.compile(r"sk-or-v1-[0-9a-f]{32,}"),                     # OpenRouter
    re.compile(r"(?<![A-Za-z0-9])sk-(?:proj-|ant-)?[A-Za-z0-9_\-]{32,}"),      # OpenAI-style
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"(?:GEMINI|OPENROUTER|OPENAI|ANTHROPIC)_API_KEY\s*[=:]\s*['\"]?[A-Za-z0-9_\-]{16,}"),
]
BINARY = {".docx", ".pdf", ".png", ".jpg", ".jpeg", ".gif", ".ico", ".ttf", ".zip", ".pyc"}


def files_git_would_commit() -> list[PurePosixPath]:
    if shutil.which("git") is None or not (ROOT / ".git").exists():
        pytest.skip("not a git checkout")
    out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
                         cwd=ROOT, capture_output=True, check=True).stdout.decode("utf-8")
    return [PurePosixPath(p) for p in out.split("\0") if p]


def test_no_personal_or_generated_files_would_be_committed():
    bad = [f"{p} ({why})" for p in files_git_would_commit() for why, rule in FORBIDDEN if rule(p)]
    assert not bad, "These would be committed:\n" + "\n".join(bad)


def test_no_api_keys_in_files_that_would_be_committed():
    bad = []
    for p in files_git_would_commit():
        if p.suffix.lower() in BINARY or not (ROOT / p).is_file():
            continue
        text = (ROOT / p).read_text(encoding="utf-8", errors="ignore")
        bad += [f"{p}: looks like a key ({rx.pattern[:20]}...)" for rx in KEY_SHAPES if rx.search(text)]
    assert not bad, "\n".join(bad)


def test_rules_catch_what_they_should():
    """The rules themselves, on made-up paths, so a broken rule cannot pass silently."""
    def blocked(path):
        p = PurePosixPath(path)
        return any(rule(p) for _, rule in FORBIDDEN)
    for path in ("config.yaml", "config.20261224_101500.yaml", "profile.yaml", "profile.20261224_101500.yaml", "history/history.db", "copies/history_backup_20260101_120000.db", "master.json", "master.backup.json", "master.new.json", "run_4_Acme.zip", "history.db", "master_resume.docx", "docs/x.pdf",
                 "output/A_Resume_B.docx", "logs/req.json", "jobs/acme_soc_analyst.txt", "cache/tailoring/ab12.json", ".env", ".env.local", "secrets/my.key"):
        assert blocked(path), path
    for path in ("config.example.yaml", "profile.example.yaml", "examples/sample_resume.docx", "resume_forge/cli.py", ".env.example"):
        assert not blocked(path), path
    fake = "GEMINI_API_KEY=" + "x" * 24
    assert any(rx.search(fake) for rx in KEY_SHAPES)


# ------------------------------------------------------------------ README and its images

IMAGES = ROOT / "docs" / "images"
# A test cannot read the words in a picture. So every image is listed here by hash: look at a new
# or changed image, make sure it shows only the made-up sample, then update its hash.
REVIEWED_IMAGES = {
    "sample_resume_page1.png": "f46b7f651e8b9a8a7aab5ff96671386256cf56f813d2ca8f49e8fa55454b64b5",
    "skills_step.png": "2d9ab022f40b37d27df374b4d01598f0bd245e3336f68f9a133330e5d716987f",
    "audit_cover_letter_and_messages.png": "9cd7b2b9d310d5e47f4e7907f0df06b8bdd4f80c34da83833f92e09af55c77a7",
    "audit_settings_and_delete_run.png": "c825f52d238e264d25935c650a8f2e35664b11f1ae461482ca67bcdae58fcff1",
    "audit_tracker_search_box.png": "e19aaef7ced2b1ead1b4b38727bb002f8bf734d7af585ad0508a06006fd39064",
}


def personal_data_found(text: str, master: dict | None, git_name: str = "", git_email: str = "") -> list[str]:
    """Kinds of real personal data in text. The values come from this computer (master.json and git
    settings), never from this file, and are not printed."""
    from resume_forge.privacy import EMAIL, PHONE_LOOSE, own_data
    own = own_data(master or {})
    names = own["names"] + [git_name] + [w for w in git_name.split() if len(w) >= 4]
    squashed = re.sub(r"\s+", "", text).lower()

    def word(t):
        return t and re.search(rf"(?<!\w){re.escape(t)}(?!\w)", text, re.I)
    found = []
    if any(word(n) or (" " in n and n.replace(" ", "").lower() in squashed) for n in names):
        found.append("your name")
    if any(word(c) for c in own["companies"]):
        found.append("an employer name")
    if any(e and e.lower() in text.lower() for e in own["emails"] + [git_email]):
        found.append("your email")
    if any(u in text.lower() for u in own["links"]):
        found.append("your link")
    digits = [re.sub(r"\D", "", p)[-10:] for p in PHONE_LOOSE.findall(text)]
    if set(digits) & set(own["phones"]):
        found.append("your phone number")
    # these two need no local data, so they also run in a fresh clone
    if any(not e.lower().endswith(("@example.com", "@example.org")) for e in EMAIL.findall(text)):
        found.append("an email that is not at example.com")
    if any(len(d) == 10 and not re.fullmatch(r"(555\d{7}|\d{3}55501\d{2})", d) for d in digits):
        found.append("a phone number that is not a made-up 555 one")
    return found


def test_readme_and_images_hold_no_personal_data():
    def git(key):
        if shutil.which("git") is None:
            return ""
        return subprocess.run(["git", "config", key], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    path = ROOT / "master.json"
    master = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    if master and master["header"][0] == "Jordan Avery":        # the sample itself was converted here
        master = None
    texts = {"README.md": (ROOT / "README.md").read_text(encoding="utf-8")}
    for p in IMAGES.iterdir():
        texts[f"docs/images/{p.name} (file name)"] = p.name
        with Image.open(p) as im:
            texts[f"docs/images/{p.name} (metadata)"] = " ".join(f"{k} {v}" for k, v in im.info.items())
    bad = [f"{where}: {what}" for where, text in texts.items()
           for what in personal_data_found(text, master, git("user.name"), git("user.email"))]
    assert not bad, "\n".join(bad)


def test_every_readme_image_was_looked_at():
    now = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in IMAGES.iterdir()}
    assert now == REVIEWED_IMAGES, "docs/images changed: look at the image, then update REVIEWED_IMAGES"


@pytest.mark.parametrize("text,kind", [
    ("Built by Casey Morgan", "your name"), ("github.com/caseymorgan/x", "your name"),
    ("while at Tallpine Labs", "an employer name"), ("casey@mail.test", "your email"),
    ("call 202.555.0143 now", "your phone number"), ("see casey.dev/me", "your link"),
    ("other@mail.test", "an email that is not at example.com"),
    ("(212) 867-1234", "a phone number that is not a made-up 555 one"),
])
def test_personal_data_check_catches_each_kind(text, kind):
    master = {"header": ["Casey Morgan", "(202) 555-0143 | casey@mail.test | casey.dev/me"],
              "experience": [{"company": "Tallpine Labs, Inc."}]}
    assert kind in personal_data_found(text, master)
    assert personal_data_found("Jordan Avery | (555) 010-0147 | jordan.avery@example.com", master) == []
