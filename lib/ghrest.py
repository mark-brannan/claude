"""The REST reads a tool falls back to where GitHub refuses GraphQL (a Claude
Code cloud session answers HTTP 403). Imported, never run directly; stdlib
only.

The one home for these helpers: bin/prt and bin/pr-blockers use them. Each
takes `run`, a function from gh's argument list to its stdout, because each
tool already decides for itself what a failed gh call means (prt refuses,
pr-blockers exits 2 or reports a rate limit).
"""
import json

NO_GRAPHQL = "GraphQL is not available"

# What counts as a failed check: a check run's conclusions, and for a commit
# status also the ERROR state. bin/worklist keeps a jq copy of the same list.
FAILED_CONCLUSIONS = ("FAILURE", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED", "STARTUP_FAILURE")
FAILED = FAILED_CONCLUSIONS + ("ERROR",)


def rest(run, path):
    return json.loads(run(["api", path]) or "null")


def rest_pages(run, path, key=None):
    """Every item of a paged REST list (key names the list inside an object)."""
    out, sep = [], "&" if "?" in path else "?"
    for page in range(1, 31):
        got = rest(run, f"{path}{sep}per_page=100&page={page}")
        got = got[key] if key else got
        out += got
        if len(got) < 100:
            break
    return out


def actor(u):
    """A REST user as GraphQL's author object."""
    u = u or {}
    return {"login": u.get("login"), "__typename": u.get("type")}


def rest_rollup(run, repo, sha):
    """statusCheckRollup's state from the commit's check runs and statuses."""
    runs = rest_pages(run, f"repos/{repo}/commits/{sha}/check-runs", "check_runs")
    states = [("PENDING" if r["status"] != "completed" else
               "SUCCESS" if r["conclusion"] in ("success", "neutral", "skipped") else "FAILURE")
              for r in runs]
    combined = rest(run, f"repos/{repo}/commits/{sha}/status")
    if combined.get("statuses"):
        states.append({"success": "SUCCESS", "failure": "FAILURE", "error": "ERROR"}.get(
            combined["state"], "PENDING"))
    for s in ("FAILURE", "ERROR", "PENDING"):
        if s in states:
            return s
    return "SUCCESS" if states else None


def own_patch(run, repo, base, sha):
    """The PR's own patch at that commit, from where it left its base, its
    added and removed lines under the heading git gives each hunk, without its
    line numbers: a base merged in leaves those as they were, unless it changes that heading."""
    files = rest(run, f"repos/{repo}/compare/{base}...{sha}")["files"]
    if len(files) >= 300:  # a list GitHub may have cut short: no other commit's is known to match it
        return sha
    return [(x["filename"], x.get("previous_filename"), x["status"],
             placed_lines(x["patch"]) if x.get("patch") else x["sha"]) for x in files]


def placed_lines(patch):
    """A patch's added and removed lines, each run of them after the heading it
    sits under. Hunks in a row under one heading are one run: a merge can split a hunk or join two."""
    out, under = [], None
    for l in patch.split("\n"):  # splitlines() also breaks on \r, \f and more, which a line may hold
        if l.startswith("@@"):
            heading = "@@" + l.split("@@", 2)[-1]
            if heading != under:
                out.append(heading)
            under = heading
        elif l[:1] in ("+", "-"):
            out.append(l)
    return out
