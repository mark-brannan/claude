"""The one writer of a hand-off, and which work item is a session's own.

A hand-off is an agent-owned work item at `ready` whose brief is what the
next session does first (docs/work-item-lifecycle.md): one sentence, then
`link:`, `model:`, `effort:` and `title:` lines. Three callers write one, all
through write(): bin/handoff-start, `pickup-list handoff` and the Stop hook
(hooks/stop-continuity.py), so no hand-off waits for a Stop to make its item.

Which item it writes (target()), in order:
  1. an item this session holds: the one homed at the PR the hand-off links,
     else the newest claim. Writing it hands it back. (held=False, the Stop
     hook's, skips this and never picks a held item below either.)
  2. the item this session's last hand-off went to, while unfinished.
  3. the item this session's Stop minted (stop-item.py), while unfinished.
  4. the item homed at the PR the hand-off links, unless a hand-off about
     other work waits on it.
  5. a new one.
A human-owned item is never written (its brief is the user's words), nor one
with a `driver=` (its brief is the driver's prompt), nor one another live
session holds: at 2 that is a refusal, since the hand-off has its session.

The log line is `status=ready handoff=<command|reply> [model=] [effort=]
[home=] [until=]`; `reply` is one the Stop hook read out of the last reply.
The `handoff` fact is what says whose hand-off an item carries: `briefed`
cannot, since a session that files cards briefs each one. An item written
over keeps the title in its file; work-item's fold shows the hand-off's.

Reads fold the item files with bin/work-item's own fold; every write runs
bin/work-item. As a command, for pickup-list:

    handoff.py write [--new] [<item id>]   the hand-off on stdin; prints the id
    handoff.py own <sid8>                  the item a session has, or exit 1
"""
import glob
import importlib.util
import os
import re
import subprocess
import sys
import time
from importlib.machinery import SourceFileLoader

sys.dont_write_bytecode = True
import gitrun
import ids
import state

WORK_ITEM = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "bin", "work-item")
_loader = SourceFileLoader("work_item", WORK_ITEM)
WI = importlib.util.module_from_spec(importlib.util.spec_from_loader("work_item", _loader))
_loader.exec_module(WI)
CALL_SECS = WI.STORE_WAIT + 15  # past both waits in a work-item write: an item's lock, 10 s, then the store's
FINISHED = ("done", "closed")
EFFORTS = ("low", "medium", "high", "xhigh", "max")
TITLE_MAX = 72


class Failed(Exception):
    """The hand-off was not written; the message says why."""


def work_item(env, *args, stdin=None):
    """Run one work-item command; its stdout, or Failed with its complaint."""
    try:
        p = subprocess.run([sys.executable, WORK_ITEM, *args], input=stdin, env=env,
                           capture_output=True, text=True, timeout=CALL_SECS)
    except (OSError, subprocess.SubprocessError) as e:
        raise Failed(f"work-item {args[0]}: {e}")
    if p.returncode != 0:
        why = (p.stderr.strip().splitlines() or [f"exit {p.returncode}"])[-1]
        raise Failed(f"work-item {args[0]} refused: {why}")
    return p.stdout


def env_for(session, items):
    return dict(os.environ, CLAUDE_CODE_SESSION_ID=session, WORK_ITEM_DIR=str(items))


def sid8_of(session):
    s = (session or "").replace("-", "")[:8].lower()
    return s if re.fullmatch(r"[0-9a-f]{8}", s) else ""


# ------------------------------------------------------------ the hand-off's text
def first_line(text):
    return next((l.strip() for l in (text or "").splitlines() if l.strip()), "")


def field(text, key):
    """The rest of the hand-off's `<key>:` line, else ''."""
    m = re.search(rf"(?im)^[ \t]*{key}:[ \t]*(.*?)[ \t]*$", text or "")
    return m[1] if m else ""


def fact(text, key):
    """The first word after `<key>:`, lowercased, else '': the `model: sonnet`
    line, else mid-line, as in `Model: opus · Effort: high`. A line that opens
    with the key wins, so prose that mentions one never does."""
    m = re.search(rf"(?im)^[ \t]*{key}:[ \t]*([\w.-]+)", text or "") \
        or re.search(rf"(?i)(?<![\w-]){key}:[ \t]*([\w.-]+)", text or "")
    return m[1].lower() if m else ""


def effort_of(text):
    e = fact(text, "effort")
    e = {"med": "medium"}.get(e, e)
    return e if e in EFFORTS else ""


def short_model(m):
    m = (m or "").lower()
    return next((w for w in ("opus", "sonnet", "haiku", "fable") if w in m), "")


def pr_home(url):
    """https://github.com/o/r/pull/7, or a page or thread under it -> o/r#7; else ''."""
    m = re.fullmatch(r"https://github\.com/([\w.-]+)/([\w.-]+)/pull/(\d+)(?:[/?#].*)?", url or "")
    return f"{m[1]}/{m[2]}#{m[3]}" if m else ""


def link_home(text):
    """The PR the hand-off's `link:` names, as o/r#n, else ''."""
    return pr_home(field(text, "link").strip("<>"))


def git(path, *args):
    p = gitrun.run("-C", path, *args, timeout=10)
    return p.stdout.strip() if p.returncode == 0 else ""


def github_repo(path):
    """owner/repo of the clone at path when its origin is on GitHub, else ''."""
    url = git(path, "remote", "get-url", "origin") if path else ""
    m = re.search(r"github\.com[:/]([\w.-]+)/([\w.-]+?)(\.git)?/?$", url)
    return f"{m[1]}/{m[2]}" if m else ""


def checkpoint_link(ckpt, items):
    """The checkpoint's URL in the state repo on GitHub, else a link relative
    to the item, which the store's link check accepts all the same."""
    top = git(os.path.dirname(ckpt), "rev-parse", "--show-toplevel")
    repo = github_repo(top) if top else ""
    if repo:
        return f"https://github.com/{repo}/blob/HEAD/{os.path.relpath(ckpt, top)}"
    return f"[checkpoint]({os.path.relpath(ckpt, items)})"


def extra_link(text, root, items, sid8):
    """The line that gives a hand-off with no link the store accepts one: its
    branch's page, else its repo's, else this session's checkpoint."""
    repo, ref = github_repo(root), field(text, "link")
    if repo:
        known = re.fullmatch(r"[\w./+@-]+", ref) and any(
            git(root, "rev-parse", "-q", "--verify", f"refs/{kind}/{ref}") for kind in ("remotes/origin", "heads"))
        return f"Branch: https://github.com/{repo}/tree/{ref}" if known else f"Repo: https://github.com/{repo}"
    auto = os.path.join(os.path.dirname(str(items)), "log", "auto", sid8[:2])
    found = sorted(glob.glob(f"{auto}/*{sid8}.md"))
    return f"Checkpoint: {checkpoint_link(found[-1], str(items))}" if found else \
        f"Checkpoints: [log]({os.path.relpath(auto, str(items))}/)"


def brief_lines(text):
    """The text as a brief: a line the store would read as a section or a
    points line gets one leading space."""
    return "\n".join(" " + l if l.startswith(("## ", "points:")) else l
                     for l in text.replace("\r\n", "\n").split("\n")).strip("\n")


# --------------------------------------------------------- which item is whose
def _sections(text):
    """(brief, log lines split into words, by time) of an item file's text."""
    brief = re.search(r"^## Brief[ \t]*\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    log = re.split(r"^## Log[ \t]*$", text, maxsplit=1, flags=re.M)
    rows = [l.split() for l in log[1].splitlines()] if len(log) == 2 else []
    return (brief[1].strip("\n") if brief else ""), sorted((r for r in rows if len(r) > 2), key=lambda r: r[0])


def load(path):
    """An item folded, with its brief as written and its log lines; None when unreadable."""
    try:
        with open(path, encoding="utf-8", errors="surrogateescape") as fh:
            text = fh.read()
        f = dict(WI.fold(WI.Path(path), WI.iso(time.time() - WI.stale_secs())))
    except OSError:
        return None
    f["brief"], f["log"] = _sections(text)
    return f


def touched(items, sid8):
    """Every item with a log line from this session, oldest id first."""
    out, needle = [], f" {sid8} "
    with WI.listing():
        for path in sorted(glob.glob(os.path.join(glob.escape(str(items)), "*.md"))):
            try:
                with open(path, encoding="utf-8", errors="surrogateescape") as fh:
                    if needle not in fh.read():
                        continue
            except OSError:
                continue
            f = load(path)
            if f and WI.is_item_id(f["id"]):
                out.append(f)
    return out


def holder(f):
    """The live holder's short id, else ''."""
    return f["holder"] if f["holder_stale"] == "no" else ""


def writable(f):
    """Whether a hand-off may replace this item's brief, whoever holds it."""
    return f["owner"] in ("", "agent") and f["driver"] in ("", "-")


def is_handoff(text):
    """Whether an item file's text has a hand-off line, anyone's."""
    return bool(re.search(r"(?m)^\S+ [0-9a-f]{8} status=ready handoff=", text))


def handed_line(f, sid8):
    """The item's newest hand-off line when it is this session's, else None."""
    rows = [r for r in f["log"] if any(w.startswith("handoff=") for w in r[2:])]
    return rows[-1] if rows and rows[-1][1] == sid8 else None


def held_of(mine, sid8):
    """The items the session holds, oldest claim first."""
    return sorted((f for f in mine if holder(f) == sid8), key=lambda f: (f["held_since"], f["id"]))


def handed_of(mine, sid8):
    """The item the session's newest hand-off went to, any status; `at` and
    `by` are that line's time and writer. None when it wrote none."""
    rows = [(line[0], f["id"], f, line) for f in mine if (line := handed_line(f, sid8))]
    if not rows:
        return None
    at, _, f, line = max(rows, key=lambda r: r[:2])
    return dict(f, at=at, by="reply" if "handoff=reply" in line else "command")


def created_by_stop(mine, sid8):
    """The items the session's own Stop made, by its `stop made=stop` line: a
    card the session filed itself gets plain `stop` lines once claimed."""
    return [f for f in mine if any(r[1] == sid8 and r[2] == "stop" and "made=stop" in r for r in f["log"])]


def waits_on_other_work(f, home, root):
    """Whether an unfinished item carries a hand-off that does not name the PR
    <home>, nor the branch checked out at root, where that PR's next hand-off
    is written from. One that names neither counts: a second item loses nothing."""
    if f["status"] in FINISHED or not any(w.startswith("handoff=") for r in f["log"] for w in r[2:]):
        return False
    link, branch = field(f["brief"], "link").strip("<>"), git(root, "branch", "--show-current")
    names = {home} | ({branch, f"https://github.com/{home.split('#')[0]}/tree/{branch}"} if branch else set())
    return link not in names and pr_home(link) != home


def handed(items, sid8):
    return handed_of(touched(items, sid8), sid8)


def own(items, sid8):
    """The item a session has: one it holds, else its hand-off, else its Stop's; None."""
    mine = [f for f in touched(items, sid8) if writable(f)]
    return next(iter(held_of(mine, sid8)[::-1] or [f for f in [handed_of(mine, sid8)] if f]
                     or created_by_stop(mine, sid8)[::-1]), None)


def homed(items, home):
    """The one item homed at <home>: the newest still live, else the newest
    finished, so a later done item never hides one that is still open. None."""
    if not home:
        return None
    rows = []
    with WI.listing():
        for path in glob.glob(os.path.join(glob.escape(str(items)), "*.md")):
            try:
                with open(path, encoding="utf-8", errors="surrogateescape") as fh:
                    if f"home={home}" not in fh.read():
                        continue
            except OSError:
                continue
            f = load(path)
            if f and f["home"] == home:
                rows.append(f)
    live = [f for f in rows if f["status"] not in FINISHED]
    return max(live or rows, key=lambda f: f["id"]) if rows else None


def target(items, sid8, home, held=True, root=""):
    """The item a hand-off goes to, or None for a new one (the order above)."""
    mine = [f for f in touched(items, sid8) if writable(f)]
    if held and (mine_held := held_of(mine, sid8)):
        return next((f for f in mine_held if home and f["home"] == home), mine_held[-1])
    free = ("", sid8) if held else ("",)
    last = handed_of(mine, sid8)
    if last and last["status"] not in FINISHED and (held or holder(last) != sid8):
        if holder(last) not in free:
            raise Failed(f"{last['id']} is held by session {holder(last)}: it already has its session; "
                         "--new writes a second item")
        return last
    created = [f for f in created_by_stop(mine, sid8) if f["status"] not in FINISHED and holder(f) in free]
    if created:
        return created[-1]
    f = homed(items, home)
    return f if f and writable(f) and holder(f) in free and not waits_on_other_work(f, home, root) else None


def write(session, items, text, item="", new=False, held=True, by="command", root="", repo="", model=""):
    """Write the hand-off <text> of <session> onto its item and set it ready;
    the item's id. root is the checkout the work is in; repo names it where a
    title needs one; model stands in when the text names none."""
    sid8 = sid8_of(session)
    if not sid8:
        raise Failed("no session id (run inside a session)")
    text = brief_lines(text)
    if not text.strip():
        raise Failed("an empty hand-off: nothing written")
    env, home, root = env_for(session, items), link_home(text), root or os.getcwd()
    if item:
        f = load(os.path.join(str(items), f"{item}.md")) if WI.is_item_id(item) else None
        if not f:
            raise Failed(f"no item {item}")
        if not writable(f):
            raise Failed(f"{item} is {'a batch parent' if f['owner'] in ('', 'agent') else f['owner']}: "
                         "its brief is not a hand-off's to replace")
        if holder(f) not in ("", sid8):
            raise Failed(f"{item} is held by session {holder(f)}: it already has its session")
    else:
        f = None if new else target(items, sid8, home, held, root)
    brief = text if WI.LINK.search(text) else f"{text}\n{extra_link(text, root, items, sid8)}"

    if f:
        item = f["id"]
        work_item(env, "brief", item, "-", stdin=brief)
        if f["status"] == "closed":  # closed goes back only through a claim
            work_item(env, "claim", item)
    else:
        item = ids.new_item_id(time.time(), sid8)
        name = field(text, "title") or first_line(text)
        if not field(text, "title") and repo:
            name = f"{repo}: {name}"
        if len(name) > TITLE_MAX:
            name = name[:TITLE_MAX - 1].rstrip() + "…"
        m = re.match(r"https://github\.com/([\w.-]+/[\w.-]+)", field(text, "link"))
        work_item(env, "create", "--id", item, "--owner", "agent",
                  "--repo", (m[1] if m else github_repo(root)) or "-",
                  "--model", short_model(fact(text, "model")) or short_model(model) or "-",
                  "--effort", effort_of(text) or "-", "--brief", "-", "--", name, stdin=brief)
    words = ["status=ready", f"handoff={by}"]
    words += [f"{k}={v}" for k, v in (("model", short_model(fact(text, "model"))), ("effort", effort_of(text))) if v]
    # One item per PR: a second hand-off beside a held one names the PR in its brief only.
    if home and not (f and f["home"] not in ("", "-")):
        other = homed(items, home)
        if not other or other["id"] == item or other["status"] in FINISHED:
            words.append(f"home={home}")
    until = field(text, "until")
    if len(until.split()) == 1:
        words.append(f"until={until}")
    elif f and f["until"] not in ("", "-"):
        words.append("until=-")
    work_item(env, "log", item, *words)
    return item


def main(argv):
    try:
        if argv[:1] == ["own"] and len(argv) == 2:
            f = own(state.items_dir(), sid8_of(argv[1]) or "-")
            if not f:
                raise Failed(f"no item for session {argv[1]}")
            print(f["id"])
        elif argv[:1] == ["write"]:
            rest = [a for a in argv[1:] if a != "--new"]
            if len(rest) > 1 or (rest and "--new" in argv):
                raise Failed("takes one item id, or --new for a second item")
            print(write(os.environ.get("CLAUDE_CODE_SESSION_ID", ""), state.items_dir(), sys.stdin.read(),
                        item="".join(rest), new="--new" in argv))
        else:
            raise Failed("usage: handoff.py write [--new] [<item id>] | own <sid8>")
    except (Failed, WI.Exit) as e:
        sys.stderr.write(f"{e}\n")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
