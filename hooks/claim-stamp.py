#!/usr/bin/env python3
"""Writes, refreshes and removes the session claim stamp on a branch's card --
the open PR, or the open issue that names the branch. One comment, one
session, visible to every machine.

Why a remote stamp: nothing else says which session holds a branch in a way
a second machine can see. The languette plugin's `guard-worktrees` and
`branch_brief` see local worktrees only, so two sessions on two machines could
both pick up the same branch and neither would know until a push was rejected.
2026-09-22 (dotfiles#287): stamp the card itself, so an accidental parallel
session is visible at open, and anything deciding whether a branch is free
has a remote claim to read rather than a clock to guess from. Supersedes the
local-heartbeat shape proposed in dotfiles#167.

The stamp is a comment, not an edit to the body. A body edit races with
humans and with Mergify's `Depends-On:` header, and clobbering prose to say
"someone is working here" is a bad trade; a comment is addressable by id,
patched in place rather than re-posted, and deleted outright on release.

One comment per session, keyed by session id in the marker. Two sessions on
one card therefore leave two stamps -- which is the truth, and the exact
state this exists to make visible. The second one prints a warning naming
the first.

CONVENIENCE, NOT A GATE: every path but the card claim exits 0. No gh, gh
unauthenticated, no card, a failed API call -- all are silent no-ops. A
session must never be unable to start or end because a claim could not be
written. The gates (branch-home-gate.py here, the languette plugin's
guard-private-terms) fail closed; this one does not, deliberately. A crash
is traced to the state repo's metrics/hook-errors/ (lib/hooktrace.py).

Never runs under CI: the shared PR reviewer runs Claude Code inside GitHub
Actions with these hooks seeded from main, and a bot's checkout holds no
claim on anything.

Usage:
  claim-stamp.py claim   [-C <dir>] <session-id>   warn if held, then stamp
  claim-stamp.py refresh [-C <dir>] <session-id>   bump this session's stamp
  claim-stamp.py release [-C <dir>] [--scan] <session-id>
                                                   delete this session's stamp
  claim-stamp.py read    [-C <dir>] [<url>]        print every stamp on the card,
                                                   the branch's or <url>'s:
      live|stale <sid8> <machine> <age>m <url>, one tab-separated line each;
      `free <url>` when the card has none; `no card`; or
      `unverified: <why>` when the stamps could not be read
  claim-stamp.py session-start                     SessionStart hook; JSON on stdin
  claim-stamp.py card-claim <url> <session-id>     claim a board card by its link;
      refuses, exit 1, while another session's claim on it is live
  claim-stamp.py card-release <url> [<session-id>] drop one session's claim, or all
  claim-stamp.py card-claims [<url>]               every card claim, `read`'s shape

No hook refreshes or releases a stamp: it says when the session claimed the
card, and the work item says whether the session still holds it. `refresh` is
for a caller by hand: free when this session has claimed nothing, else
debounced to once per CLAIM_REFRESH_SECS.

A stamp whose holder has let go is stale -- its session died without
releasing it. A holder on this machine (the stamp's machine is ours, and the
session registry here knows the session) is read by lib/state.py's process
test: dead or parked is stale at once, live or waiting is not, whatever the
stamp's age. A stamp recording another machine is stale once older than
CLAIM_GRACE_SECS (default 300, the grace timer; the lease refusal is the
backstop). Any other stamp -- a session the registry here does not know, such
as a sub-agent -- keeps the old window: stale once older than CLAIM_STALE_SECS
(default 1h), as is every board-card claim. A stamp past its window still
holds while the store has its session as the live holder of the work item
homed at that card (`work-item by-home`). `claim` deletes stale stamps it
finds, which is the only garbage collection there is; nothing else ever
removes a comment a dead session left. Age is taken
from the epoch in the stamp's own marker, never from the comment's
updated_at: the stamp is the truth, the comment metadata is not.

The stamp's marker, the per-session record, the ledger's files and the output
of `read` and `card-claims` are formats: other machines hold old ones, and
bin/prt, bin/work-item, bin/grind-watch and lib/state.py parse them.
"""
import contextlib
import functools
import glob
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from typing import NamedTuple

sys.path[:0] = [os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "lib"),
                os.path.expanduser("~/.claude/lib")]  # lib/libpath.py
import cksum  # noqa: E402
import ghwho  # noqa: E402
import gitrun  # noqa: E402
import hookio  # noqa: E402
import hooktrace  # noqa: E402
import sidlive  # noqa: E402
import state  # noqa: E402
import when  # noqa: E402

HERE = os.path.dirname(os.path.realpath(__file__))
USAGE = "usage: claim-stamp.py claim|refresh|release|read|session-start [-C <dir>] [<session-id>]"

# A stamp's fields, read by gh's own jq, so a reader needs nothing local.
# Everything a caller needs to judge a claim comes out of the marker, so no
# consumer has to parse the human line.
STAMPS_JQ = """
    .[] | select(.body | test("<!-- claim-stamp "))
    | [ (.id|tostring)
      , ((.body | capture("sid=(?<v>[A-Za-z0-9_-]+)").v) // "?")
      , ((.body | capture("epoch=(?<v>[0-9]+)").v) // "0")
      , ((.body | capture("machine=(?<v>[A-Za-z0-9_-]+)").v) // "?")
      , ((.body | capture("[*][*]Claimed:[*][*] `[^`]*` · `(?<v>[^`]*)`").v) // "?")
      ] | @tsv"""

# Bounded, always. A hook that hangs on a network call is worse than one that
# does nothing: SessionStart holds the first prompt and Stop holds the turn.
TIMEOUT = 25


def _int_env(name, default):
    try:
        return int(os.environ.get(name) or default)
    except ValueError:
        return default


STALE_SECS = _int_env("CLAIM_STALE_SECS", 3600)
GRACE_SECS = _int_env("CLAIM_GRACE_SECS", 300)
REFRESH_SECS = _int_env("CLAIM_REFRESH_SECS", 60)  # well inside GRACE_SECS
LABEL = os.environ.get("CLAIM_LABEL") or "claimed"
TMP = os.environ.get("TMPDIR") or "/tmp"


def now():
    return int(time.time())


def age_of(epoch):
    """Seconds since epoch, a string; one that is no number counts as 0."""
    return now() - (int(epoch) if re.fullmatch(r"[0-9]+", epoch) else 0)


def run(*argv, stdin=b""):
    """(ok, what argv printed). Never raises: a missing tool, a timeout or a
    non-zero exit is not ok, and what it printed before failing still counts."""
    try:
        p = subprocess.run(argv, input=stdin, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                           timeout=TIMEOUT)
    except (OSError, subprocess.SubprocessError, ValueError):
        return False, ""
    return p.returncode == 0, p.stdout.decode("utf-8", "surrogateescape").rstrip("\n")


def usable():
    """Whether this process may stamp at all."""
    if os.environ.get("GITHUB_ACTIONS") or os.environ.get("CI"):
        return False
    return os.environ.get("CLAUDE_CLAIM_STAMP") != "off" and shutil.which("gh") is not None


def machine_id():
    """An opaque, stable per-machine token. A GitHub comment on a public repo
    is a publish, and real hostnames stay out of published text -- so the
    stamp carries a hash of the hostname, which distinguishes two machines
    without naming either."""
    return "host-" + hashlib.sha256(socket.gethostname().encode()).hexdigest()[:6]


# ------------------------------------------------------------- one-line files
def ifs_read(text, n):
    """text's first line as n tab-separated fields, and whether it is whole: a
    torn write has no newline. As the shell's `read` splits it, which wrote
    the older files: a run of tabs is one separator and the ends are trimmed."""
    line, newline, _ = text.partition("\n")
    fields = re.split(r"\t+", line.strip("\t"), maxsplit=n - 1)
    return fields + [""] * (n - len(fields)), bool(newline)


def read_file(path):
    try:
        with open(path, encoding="utf-8", errors="surrogateescape", newline="") as fh:
            return fh.read()
    except OSError:
        return ""


def write_file(path, text):
    try:
        with open(path, "w", encoding="utf-8", errors="surrogateescape", newline="") as fh:
            fh.write(text)
        return True
    except OSError:
        return False


def rm(path):
    """True when path is gone."""
    with contextlib.suppress(OSError):
        os.remove(path)
    return not os.path.lexists(path)


# ---------------------------------------------------------- claims and cards
def local_verdict(sid8):
    """sidlive.verdict, or None when the registry cannot be read."""
    try:
        return sidlive.verdict(sid8)
    except Exception:  # noqa: BLE001 -- an odd registry: the holder is unseen
        return None


@functools.cache
def item_holders(ref):
    """The sid8s that hold a work item homed at <owner/repo#n>, live by the
    store's own rule; none when the store cannot be read."""
    rows = run(sys.executable, f"{HERE}/../bin/work-item", "by-home", ref)[1].split("\n")
    return {row.split("\t")[2] for row in rows if row.count("\t") > 1} - {""}


class Claim(NamedTuple):
    """One session's claim, read from a stamp or from a ledger file, whose one
    line is the first five fields."""
    url: str
    sid8: str
    epoch: str
    machine: str
    comment: str  # the stamp's comment id; "" for a claim that has none
    kind: str = "card"  # a stamp's branch field, which is "card" for a board card

    @property
    def minutes(self):
        """Truncated toward zero: an epoch ahead of this clock is a negative age."""
        age = age_of(self.epoch)
        return age // 60 if age >= 0 else -(-age // 60)

    def live(self, ref=""):
        """False when the holder has let go, by the module docstring's rules.
        A card claim never gets the short window: its sid may be one prt made
        up, which holds nothing else. ref is the card whose work item keeps a
        lapsed stamp alive; the ledger passes none, as its readers list the
        item holders beside it."""
        window = STALE_SECS
        if self.machine == machine_id():
            verdict = local_verdict(self.sid8)
            if verdict is not None:
                return verdict not in ("dead", "parked")
        elif self.machine not in ("", "?") and self.kind != "card":
            window = GRACE_SECS
        return age_of(self.epoch) < window or bool(ref) and self.sid8 in item_holders(ref)

    def row(self, ref=""):
        status = "live" if self.live(ref) else "stale"
        return f"{status}\t{self.sid8}\t{self.machine}\t{self.minutes}m\t{self.url}"


class Card(NamedTuple):
    """A GitHub issue or PR. Both take comments and labels at the issues
    endpoint, so nothing below needs to know which it is."""
    repo: str  # owner/name
    number: str
    url: str = ""

    @classmethod
    def at(cls, url):
        """The card at a github.com issue or pull URL, else None."""
        m = re.match(r"https?://[^/]+/([^/]+/[^/]+)/(?:pull|issues)/([0-9]+)([/?].*)?$", url)
        return cls(m[1], m[2], url) if m else None

    @property
    def ref(self):
        return f"{self.repo}#{self.number}"

    def stamps(self):
        """(ok, every stamp on the card). Not ok when the read failed: that must
        never read as "no stamps". The pages read before a failure still count."""
        ok, out = run("gh", "api", f"repos/{self.repo}/issues/{self.number}/comments",
                      "--paginate", "--jq", STAMPS_JQ)
        rows = [ifs_read(line, 5)[0] for line in out.split("\n")]
        return ok, [Claim(self.url, sid8, epoch, machine, comment, kind)
                    for comment, sid8, epoch, machine, kind in rows if comment]

    def api(self, method, path, *args, stdin=b""):
        return run("gh", "api", "-X", method, f"repos/{self.repo}/issues/{path}", *args,
                   stdin=stdin)

    def patch(self, comment, sid, kind):
        """True when the stamp now carries the present time."""
        return self.api("PATCH", f"comments/{comment}", "--input", "-",
                        stdin=stamp_json(sid, kind))[0]

    def stamp(self, sid, kind, stamps, keep_unpatched):
        """Put sid's stamp on the card, patching the one it has among stamps
        rather than posting a second: a session that restarts on the same id
        must not leave a trail of its own claims. The comment's id, or "" when
        the post failed; a failed patch gives "" too, unless keep_unpatched."""
        comment = next((s.comment for s in stamps if s.sid8 == sid[:8]), "")
        if not comment:
            comment = self.api("POST", f"{self.number}/comments", "--input", "-", "--jq", ".id",
                               stdin=stamp_json(sid, kind))[1]
        elif not self.patch(comment, sid, kind) and not keep_unpatched:
            comment = ""
        # The label is the cheap filter -- `pr-label-audit --json` reports it,
        # and a label query costs one search where reading every card's
        # comments costs one call per card. The stamp stays the truth: a label
        # with no stamp under it means a session died between the two writes,
        # not that the branch is held.
        if comment:
            self.api("POST", f"{self.number}/labels", "-f", f"labels[]={LABEL}")
        return comment

    def delete(self, comment):
        self.api("DELETE", f"comments/{comment}")

    def drop_label_if_free(self):
        """The label goes last and only when no stamp is left: a second session
        may still hold this card, and dropping its label would hide a live
        claim from every label-based filter. A failed read is not "none left"."""
        if self.stamps() == (True, []):
            self.api("DELETE", f"{self.number}/labels/{LABEL}")


def stamp_json(sid, kind):
    """The stamp, as the JSON body of a comment."""
    sid8, machine = sid[:8], machine_id()
    return json.dumps({"body": f"""<!-- claim-stamp sid={sid8} epoch={now()} machine={machine} -->
**Claimed:** `{sid8}` · `{kind}` · `{machine}` · {when.stamp()}

A session claimed this work at the time above. `/wrapup` and a hand-off delete
this comment. The claim is stale once its session has died or parked. Where that
cannot be seen, it is stale after minutes (another machine) or an hour, unless
the session still holds the work item for this card."""}).encode()


# ------------------------------------------------------------- branch claims
def git_branch(directory):
    """The branch's name, or "" when git cannot say."""
    p = gitrun.run("-C", directory, "rev-parse", "--abbrev-ref", "HEAD", timeout=TIMEOUT)
    return p.stdout.strip() if p.returncode == 0 else ""


def find_card(directory):
    """(url, answer) for the directory's branch: answer is `pr <url>`, `issue
    <url>`, `none`, or `unverified: <why>`, and url is "" but for the first
    two. branch-home-gate.py owns the lookup, so a claim and the Stop gate can
    never disagree about which card a branch belongs to. It is read-only in
    this mode and touches no marker."""
    answer = run("python3", f"{HERE}/branch-home-gate.py", "--card", directory)[1]
    kind, _, url = answer.partition(" ")
    return (url if kind in ("pr", "issue") else ""), answer


def record_path(sid):
    """Per-session record: the card this session claimed, the comment it owns
    and when it last refreshed. Under TMPDIR, never under the state dir --
    stop-continuity.py commits and pushes that, so a per-session file there
    would be repo churn in every session (the convention branch-home-gate.py
    and pr-ownership-context.py already use)."""
    safe = re.sub(rb"[^\w-]", b"_", sid.encode("utf-8", "surrogateescape"))
    return f"{TMP}/claude-claim-stamp.{safe.decode()}"


def claim(directory, sid):
    """Stamp the branch's card. (who else holds it, the card's url); the first
    is "" when nobody does, or when nothing was claimed."""
    branch = git_branch(directory) if usable() else ""
    if branch in ("", "HEAD", "main", "master"):
        return "", ""
    card = Card.at(find_card(directory)[0])
    ok, stamps = card.stamps() if card else (False, [])
    if not ok:
        return "", ""
    held = []
    for other in stamps:
        if other.sid8 == sid[:8]:
            continue
        if other.live(card.ref):
            held.append(f"session `{other.sid8}` on `{other.machine}` claimed `{branch}` "
                        f"{other.minutes} minute(s) ago")
        else:
            # Nothing else ever removes a dead session's stamp. Doing it here
            # rather than on a timer means the collector runs exactly when
            # someone cares: when another session asks if the branch is free.
            card.delete(other.comment)
    comment = card.stamp(sid, branch, stamps, keep_unpatched=True)
    if not comment:
        return "", ""
    write_file(record_path(sid), f"{card.ref}\t{comment}\t{now()}\n")
    return "\n".join(held), card.url


def refresh(directory, sid):
    record = record_path(sid)
    tombstone = f"{record}.released"
    if not os.path.isfile(record):
        # Nothing claimed: free, no network. The one exception is a session
        # released without --scan that then carried on working: the tombstone
        # says so, and the branch is claimed again. A claim that fails leaves
        # the tombstone for the next call.
        if os.path.isfile(tombstone):
            claim(directory, sid)
            if os.path.isfile(record):
                rm(tombstone)
        return
    (ref, comment, last), whole = ifs_read(read_file(record), 3)
    if not usable() or not whole or not comment or age_of(last) < REFRESH_SECS:
        return
    if "#" in ref and Card(*ref.split("#", 1)).patch(comment, sid, git_branch(directory) or "?"):
        write_file(record, f"{ref}\t{comment}\t{now()}\n")


def release(directory, sid, scan):
    """Delete this session's stamp. A release without --scan is provisional: it
    leaves a tombstone, which lets refresh claim again. A --scan release is the
    deliberate one (/wrapup) and leaves nothing."""
    if not usable():
        return
    record = record_path(sid)
    if os.path.isfile(record):
        (ref, comment, _), _ = ifs_read(read_file(record), 3)
        card = Card(*ref.split("#", 1)) if "#" in ref else None
        if card and comment:
            card.delete(comment)
        rm(record)
        if scan:
            rm(f"{record}.released")
        else:
            write_file(f"{record}.released", "")
    elif scan:
        # No record -- a wiped TMPDIR, or a release from a session that did
        # not write the stamp itself. The marker is the only identity that
        # survives the record. Behind --scan because it costs a card lookup.
        card = Card.at(find_card(directory)[0])
        for stamp in card.stamps()[1] if card else []:
            if stamp.sid8 == sid[:8]:
                card.delete(stamp.comment)
    else:
        return
    if card:
        card.drop_label_if_free()


def read(directory, url):
    """The lines `read` prints. A lookup that failed must not read as "zero
    stamps": consumers deciding whether a worktree is free map `unverified` to
    unknown, `free` to free. A <url> names the card outright, for a reader with
    no checkout of the branch: prt reads every open PR's stamps this way."""
    if not usable():
        return []
    if not url:
        url, answer = find_card(directory)
        if answer == "none":
            return ["no card"]
        if not url:
            return [answer if answer.startswith("unverified") else "unverified: card lookup failed"]
    card = Card.at(url)
    if not card:
        return [f"unverified: bad card url {url}"]
    ok, stamps = card.stamps()
    if not ok:
        return [f"unverified: could not read the stamps on {url}"]
    return [stamp.row(card.ref) for stamp in stamps] or [f"free\t{url}"]


def session_start():
    event = hookio.read()
    sid, cwd = event.get("session_id"), event.get("cwd")
    if sid in (None, False, ""):
        return
    if not isinstance(sid, str):
        sid = json.dumps(sid)
    held, url = claim(cwd if cwd and isinstance(cwd, str) else os.getcwd(), sid)
    # Silence is the normal outcome. The only thing worth a session's context
    # is the contested case: another session is holding this branch right now.
    if held:
        hookio.emit(hookio.context("SessionStart", f"""## WARNING: this branch is already claimed

{held}

The claim is a stamp on {url}. It is not stale, so assume the
other session is alive: say so to the user in one line, name the session and
the card, and do not push to this branch until you know the other session has
let go.
"""))


# -------------------------------------------------------------- card claims
# A card on the board's `## Claude's` is a unit of work with no branch, so
# the branch lookup above cannot find it: a card is claimed by its link
# (one-entry-point curia, the user, 2026-10-01). The truth is a ledger in the
# state repo, one file per card and session, which the Stop hook pushes like
# every other state file -- so a listing reads it with no network call, and
# a card whose link is not a GitHub issue or PR can still be claimed. Where
# the link is one, the stamp and label go on it too, as for a branch.
#
# Unlike a branch claim this is a deliberate act, not a hook: the ledger is
# written whether or not gh is usable, and it is the one write here that
# fails loudly, because a take that did not land hands the card to two.
#
# A ledger file is <cksum of the url>-<sid8>.tsv holding one line,
# url<TAB>sid8<TAB>epoch<TAB>machine<TAB>comment-id.
def claims_dir():
    return f"{state.state_dir()}/claims"


def claim_key(url):
    return cksum.cksum(url.encode("utf-8", "surrogateescape"))


def ledger_files(name):
    """The ledger's files whose name matches the glob."""
    return sorted(filter(os.path.isfile, glob.glob(f"{glob.escape(claims_dir())}/{name}")))


def ledger(name="*.tsv", url=""):
    """(file, Claim) for each whole claim in the files name matches, on url when given."""
    for path in ledger_files(name):
        fields, whole = ifs_read(read_file(path), 5)
        if whole and url in ("", fields[0]):
            yield path, Claim(*fields)


def stampable(url):
    """The card at url, when it is on GitHub and this process may stamp it."""
    return Card.at(url) if usable() else None


def fail(message):
    print(f"claim-stamp: {message}", file=sys.stderr)
    return 1


def card_claim(url, sid):
    if not url or not sid:
        return fail("card-claim needs <url> <session-id>")
    directory, key = claims_dir(), claim_key(url)
    # The check and the write under one lock, or two sessions on this machine
    # both read the card free and both take it. A take on another machine
    # reaches this ledger only with its Stop push; that race stays open.
    if not state.state_lock(f"{TMP}/claim-stamp-card-{key}.lock.d"):
        return fail(f"{url} is being claimed right now; try again")
    try:
        held = [c for _, c in ledger(url=url) if c.sid8 != sid[:8] and c.live()]
        for other in held:
            print(f"taken: session `{other.sid8}` on `{other.machine}` claimed {url} "
                  f"{other.minutes}m ago", file=sys.stderr)
        if held:
            return 1
        try:
            os.makedirs(directory, exist_ok=True)
        except OSError:
            return fail(f"cannot write {directory}")
        card = stampable(url)
        mine = f"{directory}/{key}-{sid[:8]}.tsv"
        # A stale claim on this card is a session that died holding it; its
        # stamp goes with it, or the issue collects one per dead session. So
        # does a torn claim, which no reader counts.
        for path in ledger_files(f"{key}-*.tsv"):
            if path != mine:
                stale = Claim(*ifs_read(read_file(path), 5)[0])
                if card and stale.comment:
                    card.delete(stale.comment)
                rm(path)
        comment = ""
        if card:
            comment = card.stamp(sid, "card", card.stamps()[1], keep_unpatched=False)
        if not write_file(mine, f"{url}\t{sid[:8]}\t{now()}\t{machine_id()}\t{comment}\n"):
            return fail(f"cannot write the claim on {url}")
        return 0
    finally:
        state.state_unlock()


def card_release(url, sid=""):
    """Drop sid's claim on url, or every session's."""
    if not url:
        return fail("card-release needs <url>")
    for path, held in ledger(f"{claim_key(url)}-*.tsv", url):
        if sid[:8] not in ("", held.sid8):
            continue
        if not rm(path):
            return 1
        card = stampable(url)
        if card and held.comment:
            card.delete(held.comment)
            card.drop_label_if_free()
    return 0


def release_cards(sid):
    """/wrapup's deliberate release (--scan) drops this session's card claims
    too: one left to go stale keeps its stamp and label on the issue."""
    for _, mine in list(ledger(f"*-{glob.escape(sid[:8])}.tsv")):
        if mine.url:
            card_release(mine.url, sid)


def refresh_cards(sid):
    """Every card claim this session holds is refreshed with its branch claim,
    so a card worked longer than the stale window is not handed to a second
    session. Local unless a stamp needs patching; free when there are none."""
    for path, mine in ledger(f"*-{glob.escape(sid[:8])}.tsv"):
        if age_of(mine.epoch) < REFRESH_SECS:
            continue
        card = stampable(mine.url)
        if card and mine.comment:
            card.patch(mine.comment, sid, "card")
        write_file(path, "\t".join(mine._replace(epoch=str(now()))[:5]) + "\n")


# ------------------------------------------------------------------ dispatch
def parse(args):
    """(directory, scan, the other arguments). Options come first; anything
    unknown is an argument, never an error."""
    directory, scan = os.getcwd(), False
    while args:
        if args[0] == "-C" and len(args) > 1:
            directory, args = args[1], args[2:]
        elif args[0].startswith("-C") and args[0] != "-C":
            directory, args = args[0][2:], args[1:]
        elif args[0] == "--scan":
            scan, args = True, args[1:]
        else:
            return directory, scan, args[1:] if args[0] == "--" else args
    return directory, scan, args


def dispatch(command, args):
    """The exit status."""
    directory, scan, args = parse(args)
    first, second = (args + ["", ""])[:2]
    if command in ("claim", "refresh", "release") and not args:
        return 0  # no session id, so no session's claim to touch
    if command == "claim":
        held, _ = claim(directory, first)
        if held:
            print(held)
    elif command == "refresh":
        refresh_cards(first)
        refresh(directory, first)
    elif command == "release":
        if scan:
            release_cards(first)
        release(directory, first, scan)
    elif command == "read":
        for line in read(directory, first):
            print(line)
    elif command == "session-start":
        session_start()
    elif command == "card-claim":
        return card_claim(first, second)
    elif command == "card-release":
        return card_release(first, second)
    elif command == "card-claims":
        for _, found in ledger(url=first):
            print(found.row())
    else:
        print(USAGE, file=sys.stderr)
        return 2
    return 0


def main(argv):
    command = argv[0] if argv else ""
    try:
        status = dispatch(command, argv[1:])
        sys.stdout.flush()
        return status
    except Exception as e:  # noqa: BLE001 -- a convenience never breaks a session
        hooktrace.trace("claim-stamp", command or "dispatch", e,
                        event="SessionStart" if command == "session-start" else "")
        # The card claim is the one deliberate act that fails loudly.
        return 1 if command in ("card-claim", "card-release") else 0


if __name__ == "__main__":
    ghwho.route()  # gh acts as the agent App, not the user
    sys.exit(main(sys.argv[1:]))
