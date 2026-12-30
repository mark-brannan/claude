"""The marks the board page takes on a decision card: the user's answer,
written where an agora sitting writes it (skills/agora/SKILL.md). Imported by
lib/board_page.py, which serves the page; every write goes through
bin/work-item. Stdlib only.

  default  the card's own default, taken as the answer
  words    an answer in the user's words
  confirm  the answer already taken in pencil on the card (`answered=`)
  defer    not now; an agent looks at the question again
  confer   a session of its own, started at once (bin/confer-start)
  undo     take back the mark just made, while nothing has touched the card since

An answer goes word for word into the day's agora log in the state repo. The
card then retires, or goes to the agent's queue where an agent has something
left to do: the user's own words may ask for work, a pencil answer may leave
other questions on the card, and a question argued in a public issue or pull
request also gets a line in that repo's decisions file.
"""
import datetime as dt
import os
import re
import shlex
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

import config
import state
from ids import is_item_id

BIN = Path(__file__).resolve().parent.parent / "bin"
OUTCOMES = ("default", "words", "confirm", "defer", "confer", "undo")
WORDS_MAX = 8000
RETRY_SECS = 300
RECORD = "record it as skills/agora/SKILL.md says under Where a ruling lands, do what it asks, then retire the card"
PUBLIC = re.compile(r"https://github\.com/([\w.-]+/[\w.-]+)/(?:issues|pull|discussions)/\d+")
BRIEF = re.compile(r"agora/briefs/([\w-][\w.-]*\.md)\b")
PENCIL = re.compile(r"^\S+Z [0-9a-f]{8} (answered|built)=(\S+)(.*)$", re.M)


class Refused(ValueError):
    """Nothing was marked, or not all of it; the message says which."""


def one_line(text):
    return " ".join(str(text or "").split())


def pencil(text):
    """The answers a card holds in pencil and what was built on them, oldest
    first; `answered=-` drops those before it."""
    out = []
    for key, value, rest in PENCIL.findall(text):
        if (key, value) == ("answered", "-"):
            out = []
        else:
            out.append({"kind": key, "text": f"{value}{rest}"})
    return out if any(p["kind"] == "answered" for p in out) else []


class Marks:
    """The writer behind the page: one per server, one mark at a time."""

    def __init__(self, default_of, group):
        self.sid = str(uuid.uuid4())  # work-item signs each line with a session; the page is its own
        self.default_of, self.group = default_of, group
        self.lock, self.saving = threading.Lock(), threading.Lock()
        self.paths, self.unsaved, self.pushed_at = set(), "", 0.0
        self.starting = set()  # cards whose confer session is on its way up

    # -------------------------------------------------------------- reading
    def run(self, tool, *args, timeout=150):
        env = dict(os.environ, CLAUDE_CODE_SESSION_ID=self.sid)
        try:
            return subprocess.run([sys.executable, str(BIN / tool), *args], capture_output=True, text=True,
                                  timeout=timeout, env=env, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise Refused(f"{tool} did not finish: {e}") from e

    def item(self, *args):
        r = self.run("work-item", *args)
        if r.returncode:
            raise Refused(one_line(r.stderr) or f"work-item {args[0]} failed")
        return r.stdout

    def card(self, item_id):
        """One decision card in full. `seen` names the version shown: a mark
        carries it back, so an answer never lands on a card that has moved."""
        if not is_item_id(item_id):
            raise Refused("not a card")
        fact = dict(ln.split("=", 1) for ln in self.item("fold", item_id).splitlines() if "=" in ln)
        text = self.item("show", item_id)
        head, _, log = text.partition("\n## Log")
        brief = head.partition("\n## Brief")[2].strip()
        held = fact["holder"] if fact["holder_stale"] == "no" else ""
        status = "ready" if fact["status"] == "claimed" and not held else fact["status"]
        briefs = [f"{item_id}.md", *BRIEF.findall(text)]
        root = state.state_dir()
        return {"id": item_id, "title": fact["title"], "brief": brief, "default": one_line(self.default_of(brief, 10 ** 6)),
                "pencil": pencil(log), "seen": f"{fact['updated']} {len(log.splitlines())}",
                "story": next((f"agora/briefs/{b}" for b in briefs if Path(root, "agora/briefs", b).is_file()), ""),
                "open": fact["owner"] == "human-ruling" and status in ("open", "ready") and item_id not in self.starting,
                "why_not": "its confer session is starting" if item_id in self.starting else
                f"held by session {held}" if held else f"{status}, owner {fact['owner']}",
                "repo": "" if fact["repo"] == "-" else fact["repo"], "last": (log.strip().splitlines() or [""])[-1]}

    # -------------------------------------------------------------- marking
    def mark(self, item_id, outcome, words, seen):
        """Apply one mark: {"said", "link", "undo", "at"}: undo is the version
        to send back with an undo, "" where there is none; at, when the card was
        last written. Raises Refused."""
        if outcome not in OUTCOMES:
            raise Refused(f"{outcome} is not one of {', '.join(OUTCOMES)}")
        if not state.state_repo():
            raise Refused("there is no state repo on this machine to save it in")
        words = one_line(words)
        if len(words) > WORDS_MAX:
            raise Refused(f"that is {len(words)} characters, over {WORDS_MAX}; nothing was cut or saved")
        with self.lock:
            card = self.card(item_id)
            if seen != card["seen"]:
                raise Refused("the card changed since you opened it; close it and open it again")
            if outcome != "undo" and not card["open"]:
                raise Refused(f"this card is not waiting on you: {card['why_not']}")
            try:
                done = getattr(self, outcome)(card, words)
            finally:  # a refused mark may have written part of itself; the push carries it
                self.save(f"state/global/items/{item_id}.md")
        if outcome == "confer":  # off the lock: a session can take minutes to start
            try:
                done = self.start(card)
            finally:
                with self.lock:
                    self.starting.discard(item_id)
                    self.save(f"state/global/items/{item_id}.md")
        now = self.card(item_id)["seen"]
        return {"link": "", **done, "undo": "" if outcome in ("undo", "confer") else now, "at": now.split()[0]}

    def default(self, card, words):
        if not card["default"]:
            raise Refused("this card has no default to take")
        if card["pencil"]:
            raise Refused("this card has an answer in pencil: confirm it, or say what changes")
        link = PUBLIC.search(card["brief"])
        public = link and link[1].lower() != config.state_repo_github().lower()
        return self.answer(card, "took the default", card["default"],
                           "the question was public; " + RECORD if public else "")

    def words(self, card, words):
        if not words:
            raise Refused("write your answer first")
        return self.answer(card, "answered in their own words", words, RECORD)

    def confirm(self, card, words):
        if not card["pencil"]:
            raise Refused("this card has no answer in pencil")
        said = "; ".join(p["text"] for p in card["pencil"] if p["kind"] == "answered")
        return self.answer(card, "confirmed the answer taken in pencil", said + (f" -- {words}" if words else ""),
                           "settle any question left on the card; " + RECORD)

    def answer(self, card, how, text, todo):
        """Record an answer, then retire the card or, with todo, hand it on."""
        self.item("claim", card["id"])
        noted = False
        try:
            link = self.note(card, f'the user {how} on the board page: "{text}"')
            noted = True
            if todo:
                self.item("log", card["id"], f"evidence={link}", f'the user {how} on the board page: "{text}"')
                self.item("log", card["id"], "status=ready", "owner=agent", f"answered: {todo}")
            else:
                self.item("log", card["id"], "status=done", f"evidence={link}", f"the user {how} on the board page")
        except (Refused, OSError) as e:
            if noted:
                try:
                    self.note(card, "not recorded on the card; the answer above does not stand")
                except (Refused, OSError):
                    pass  # do not mask the original error
            try:
                self.run("work-item", "release", card["id"])
            except Refused:
                pass  # do not mask the original error
            raise Refused(f"the card is still open: {e}") from e
        return {"said": "Recorded. An agent acts on it next." if todo else "Recorded. The card is done.", "link": link}

    def defer(self, card, words):
        self.item("log", card["id"], f"deferred={dt.date.today()}")
        if words:
            self.item("log", card["id"], f"deferred, the user's why: {words}")
        self.item("log", card["id"], "owner=agent", "review the question: deferred at the agora")
        return {"said": "Deferred. An agent looks at the question before it comes back."}

    def confer(self, card, words):
        self.item("log", card["id"], f"confer={dt.date.today()}")
        if words:
            self.item("log", card["id"], f"confer opening: {words}")
        self.starting.add(card["id"])

    def start(self, card):
        r = self.run("confer-start", "--cwd", state.state_repo() or str(Path.home()), "--wait", "20",
                     "--title", card["title"][:60], card["id"])
        if "confer started:" not in r.stdout:
            raise Refused(f"no session started, and the card stays with you: {one_line(r.stderr)[-300:]}")
        link = re.search(r"https://claude\.ai/code/\S+", r.stdout)
        said = "A confer session has started." + ("" if link else " Find it in Claude Desktop's session list.")
        return {"said": said + (f" {one_line(r.stderr)}" if r.returncode else ""),
                "link": link[0] if link else ""}

    def undo(self, card, words):
        """`seen` already proved nothing was logged since; the last line must be this server's own."""
        if card["last"].split()[1:2] != [self.sid[:8]] or card["open"]:
            raise Refused("there is no mark of this page's to take back")
        self.item("log", card["id"], "status=ready", "owner=human-ruling", "taken back by the user on the board page")
        if "deferred at the agora" not in card["last"]:
            self.note(card, "taken back by the user on the board page; the answer above does not stand")
        return {"said": "Taken back. The card is open again."}

    def note(self, card, text):
        """One line in the day's agora log for the card's project; its link."""
        project = re.sub(r"[^\w.-]", "-", self.group(card["repo"]))
        rel = f"state/global/log/{dt.date.today()}-agora-{project}.md"
        path = Path(state.state_repo()) / rel  # mark() has refused where there is none
        path.parent.mkdir(parents=True, exist_ok=True)
        head = "" if path.exists() else f"# Agora, {project}, {dt.date.today()}\n\n"
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(f"{head}- {one_line(card['title'])} ([card](../items/{card['id']}.md)): {text}\n")
        self.save(rel)
        return f"https://github.com/{config.state_repo_github()}/blob/main/{rel}"

    # -------------------------------------------------------------- saving
    def save(self, rel):
        self.paths.add(rel)

    def push(self):
        """Commit and push what the marks touched, by path, as a sitting does.
        Run off the request: a push can take a minute. What fails stays in
        `unsaved`, which the page shows, and is tried again by retry()."""
        repo = state.state_repo()
        with self.saving:
            with self.lock:
                paths, self.paths = sorted(self.paths), set()
            if not repo or not (paths or self.unsaved):
                return
            files = shlex.join(paths)
            step = (f"cd {shlex.quote(repo)} && git add -- {files} && {{ git diff --cached --quiet -- {files} || "
                    f"git commit -q -m {shlex.quote(f'State: board page answers {self.sid[:8]}')} -- {files}; }}")
            self.pushed_at = time.monotonic()
            try:
                r = self.run("../lib/state.py", "push_locked", step) if paths else None
                if r and r.returncode:
                    with self.lock:
                        self.paths.update(paths)
                else:
                    r = self.run("state-push")
                # state-push: 3 is a pushed state with an unrelated check failing
                self.unsaved = "" if r.returncode in (0, 3) else one_line(r.stderr or r.stdout)[-300:] or "git failed"
            except Refused as e:
                with self.lock:
                    self.paths.update(paths)
                self.unsaved = str(e)

    def retry(self):
        """Push again after a failure, at most once in RETRY_SECS."""
        if self.unsaved and not self.saving.locked() and time.monotonic() - self.pushed_at > RETRY_SECS:
            threading.Thread(target=self.push, daemon=True).start()
