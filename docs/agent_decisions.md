# Agent decisions

Append-only. Each entry is a call an agent made in pencil: a default it took
under the one-way-door test, with its undo. Written by `agent-decision`; the
heading is the UTC stamp, so `agent_decisions.md#<stamp>` links one entry.

### 20261004t002454z
- Each repo keeps its own docs/agent_decisions.md, written in the PR that makes the call; the claude repo's starts here. Undo: move the entries to one repo. ([#33](https://github.com/mark-brannan/claude/pull/33))
- A curia's copy is <curia>/agent_decisions.md, the same name as the repo file. Undo: rename it. ([#33](https://github.com/mark-brannan/claude/pull/33))
- The trigger is a hand-over line in rules/code.md, not a skill, so every PR session sees it. Undo: revert that line. ([#33](https://github.com/mark-brannan/claude/pull/33))
- Calls in the same second share one heading, as roll.md's words do. Undo: one heading per call. ([#33](https://github.com/mark-brannan/claude/pull/33))

### 20261004t004955z
- docs/agent_decisions.md merges as union, and agent-decision adds that .gitattributes line to any repo it writes in, so parallel PRs that each append an entry rebase without a conflict. Undo: drop the line and ensure_union(). ([#33](https://github.com/mark-brannan/claude/pull/33))

### 20261004t021019z
- prune-worktrees waits 24h of HEAD/reflog idleness before a worktree is eligible Undo: change --hours default in bin/prune-worktrees ([#34](https://github.com/mark-brannan/claude/pull/34))
- prune-worktrees lets ignored files (node_modules, dist, settings.local.json) go with a removed worktree Undo: add an ignored-files keep rule ([#34](https://github.com/mark-brannan/claude/pull/34))
- stale worktrees are pruned by a daily 04:30 systemd timer, not the Stop hook Undo: disable prune-worktrees.timer ([#34](https://github.com/mark-brannan/claude/pull/34))

### 20261004t021506z
- prune-worktrees keeps metadata for a missing worktree whose parent directory is also missing (read as an unmounted disk), locking it across the prune Undo: drop prune_metadata's spare list in bin/prune-worktrees ([#34](https://github.com/mark-brannan/claude/pull/34))
- prune-worktrees force-removes a worktree with submodules when no submodule holds a commit on none of its remotes, rather than always keeping it Undo: keep every submodule worktree in bin/prune-worktrees ([#34](https://github.com/mark-brannan/claude/pull/34))

### 20261004t035542z
- stop-continuity spec: Evidence is one column with three values (test / code / item N), not a Source and Test split Undo: a doc PR splitting the column (mark-brannan/claude#36)
- stop-continuity spec: a Then may hold several assertions behind ';', and 'or' in a Given is two fixtures sharing the Then Undo: split the rows (mark-brannan/claude#36)
- stop-continuity spec: sections 1 to 13 are facts about the bash until the Python replaces it; section 14 holds while its ruling does; a disagreement goes to the curia, never to the spec Undo: edit the preamble (mark-brannan/claude#36)

### 20261004t035750z
- work-item create: a replay of one create (same id, same content) prints the same id and exits 0 instead of being refused; the pen line says a second write of the same id is refused, and a replay is read as the one write landing twice, not a second write Undo: delete replayed() in bin/work-item and refuse on every FileExistsError ([#37](https://github.com/mark-brannan/claude/pull/37))

### 20261004t052037z
- stop-item: a minted item stays open, never ready; the hook writes no status line after create Undo: log a later status from the step ([#42](https://github.com/mark-brannan/claude/pull/42))
- stop-item: a minted item's brief is written once, at the mint: the prompt's first line plus one link line, never rewritten Undo: rewrite brief_for in hooks/stop-item.py ([#42](https://github.com/mark-brannan/claude/pull/42))

### 20261004t052038z
- stop-item: an item's home= is the session's PR when one exists Undo: drop the home= words ([#42](https://github.com/mark-brannan/claude/pull/42))
- stop-item: with no PR yet, a minted item's link is the session's checkpoint log: its GitHub URL, or a link relative to the item when the state repo has no GitHub origin Undo: change checkpoint_link ([#42](https://github.com/mark-brannan/claude/pull/42))
- stop-item: a session that mints and then claims another item writes later Stops onto the claimed one Undo: reorder find_item ([#42](https://github.com/mark-brannan/claude/pull/42))
- stop-item: a minted item's owner is agent Undo: change --owner in step() ([#42](https://github.com/mark-brannan/claude/pull/42))
- stop-item: the hook writes onto an item only when the PR changed; a claimed item gets one stop line, at the session's first Stop Undo: write every Stop ([#42](https://github.com/mark-brannan/claude/pull/42))
- stop-item: a claimed item's home= is written only while it has none, so a card homed on an issue keeps it Undo: always write it ([#42](https://github.com/mark-brannan/claude/pull/42))
- stop-item: a minted item's id is the session's start second plus its id8, so every Stop finds it without a pointer file Undo: a marker line instead ([#42](https://github.com/mark-brannan/claude/pull/42))
- stop-item: a crash or refusal fails open: exit 0, and the pickup file and the state commit still land Undo: revert the merge ([#42](https://github.com/mark-brannan/claude/pull/42))

### 20261004t033255z
- A grind item's hard cap, its worker's --max-budget-usd, is 3x its soft cap. Undo: change the 3 in grind's item_hard ([#47](https://github.com/mark-brannan/claude/pull/47))
- grind's run hard budget defaults to 1.5x --session-budget ($30 at the $20 default). Undo: change the 1.5 where grind defaults session_hard_budget ([#47](https://github.com/mark-brannan/claude/pull/47))
- A pr item's soft cap is not scaled by model or effort: the fixup contract's stop is a flat ~$1 every fixup worker reads. Undo: scale the pr branch of item_soft_cap like the others ([#47](https://github.com/mark-brannan/claude/pull/47))
- grind reads a card's budget= off its log lines itself; work-item fold does not carry it, its facts being the format ruled in pen. Undo: add budget to work-item's FACTS and read it from fold ([#47](https://github.com/mark-brannan/claude/pull/47))

### 20261004t050721z
- grind: an item's hard cap is 3x its soft cap, never cut by what the run has left, and the run hard budget (--session-hard-budget, 1.5x) is gone -- Solace's ruling on #47: soft stops, not hard ones; a worker is ended only three times past the stop it was told; more cautious hard stops are a later revisit. Supersedes the 1.5x entry above. Undo: revert the commit on #47 that removed session_hard_budget from bin/grind ([#47](https://github.com/mark-brannan/claude/pull/47))

### 20261004t071038z
- work-item read_brief turns CRLF into a newline before checking, so a brief piped with Windows line endings is accepted as on main; a lone CR is still refused Undo: revert d935ba0 ([#39](https://github.com/mark-brannan/claude/pull/39))

### 20261004t072330z
- Shared helpers named lib/lock.py and lib/gitrun.py Undo: git mv both modules and update the six importers and INSTALL ([#40](https://github.com/mark-brannan/claude/pull/40))
- bin/prune-worktrees keeps its own git runner; gitrun.run takes no env= or input= Undo: add env= and input= to gitrun.run and repoint prune-worktrees ([#40](https://github.com/mark-brannan/claude/pull/40))

### 20261004t075427z
- prune-worktrees finds lib/gitrun.py with sys.path.insert(0, ...), the same as prose-budget, github-limits and agent-decision, not the append a reviewer suggested Undo: switch all four tools to sys.path.append in one PR ([#50](https://github.com/mark-brannan/claude/pull/50))

### 20261004t082808z
- A cloud-session release is named by both seed SHAs plus a checksum of $HOME and the state repo's path, since Localise writes both into it. Undo: drop the third part of REV and guards_sha's second-field parse in cloud-session-setup.sh ([#54](https://github.com/mark-brannan/claude/pull/54))

### 20261004t082051z
- Keep the absolute /home/solace/.claude/bin/work-item rule beside the ~ one: a rule matches the command as typed, and agents sometimes type the expanded path; the private line does not treat a username as private. Undo: delete the absolute work-item line from settings.json ([#52](https://github.com/mark-brannan/claude/pull/52))

### 20261004t074915z
- grind's stop snapshot commit skips git hooks: unfinished work, not a change for hooks to judge. Undo: drop --no-verify in save_attempt ([#51](https://github.com/mark-brannan/claude/pull/51))
- A grind retry resumes from local tracking refs only and fetches nothing; other machines are out of scope for now. Undo: fetch the wip ref in resume_point ([#51](https://github.com/mark-brannan/claude/pull/51))
- grind leaves a wip ref in place after its item is done; a reopened issue would resume from the old snapshot. Undo: delete the resumed wip ref on done ([#51](https://github.com/mark-brannan/claude/pull/51))

### 20261004t083549z
- grind's stop snapshot holds back new files shaped like secrets (.env, .env.*, secrets/, *.pem, *.key, *.p12, *.pfx, id_rsa*/id_ecdsa*/id_ed25519*, .netrc, .npmrc, .pypirc, credentials.json); the retry does not get them Undo: drop the exclude pathspecs in save_attempt ([#51](https://github.com/mark-brannan/claude/pull/51))
- A non-PR grind retry is cut from the saved tip on its old base even when main has moved; the worker merges or rebases Undo: rebase the resumed tip onto HEAD in resume_point's caller ([#51](https://github.com/mark-brannan/claude/pull/51))

### 20261004t090521z
- grind's held-back shapes match in any case and add .env*, .aws/, .docker/config.json, keystores (jks, keystore, ppk, p8), id_dsa*, .git-credentials, .pgpass, .htpasswd, kubeconfig, credentials files, *secret*.json, service-account*.json, *.tfvars, terraform.tfstate* Undo: drop those pathspecs or the icase magic in save_attempt ([#55](https://github.com/mark-brannan/claude/pull/55))

### 20261007t005156z
- Stop block notice also carries the » metrics block, not just crossings and the verdict Undo: revert the fall-through in metrics-live.sh's Stop branch ([#61](https://github.com/mark-brannan/claude/pull/61))

### 20261007t032620z
- A ruling /sweep records privately goes to state/global/log/<date>-sweep-<project>.md, mirroring the agora sitting's log name Undo: rename the path in skills/agora/SKILL.md 'Where a ruling lands' ([#60](https://github.com/mark-brannan/claude/pull/60))
- A public ruling keeps the old home: the project's primary repo's docs/decisions.md (project-<name> topic, else the card's repo), not the repo whose issue argued it Undo: say 'that repo's docs/decisions.md' in skills/agora/SKILL.md 'Where a ruling lands' ([#60](https://github.com/mark-brannan/claude/pull/60))

### 20261007t044618z
- grind's stop save points the wip ref at the stop's tip even when the worker already pushed it, and may rewrite that ref under a lease pinned to the sha this checkout last saw, so a rebased tip replaces the last snapshot Undo: drop --force-with-lease in save_attempt ([#57](https://github.com/mark-brannan/claude/pull/57))

### 20261007t051846z
- curia: The decision is the only part of a Design section that must trace to a decided.md line; what hurt, the cost to change and open are the agent's reading Undo: restore 'every design sentence has a ledger line' in skills/curia/SKILL.md and template.md ([#64](https://github.com/mark-brannan/claude/pull/64))
- curia: close synthesizes every ruling landed since the last close, not only this sitting's; lint flags an uncarried ledger line only when it is older than the last words Where this stands cites Undo: revert the Closing step 1 and lint clauses in skills/curia/SKILL.md ([#64](https://github.com/mark-brannan/claude/pull/64))
- curia: close shows the diff of the rewritten Design sections for the user's redline; a section heading is the record's words, never a coined name; a pencil stamp under Rulings carries a gloss of what it holds Undo: delete the three clauses in skills/curia/SKILL.md and template.md ([#64](https://github.com/mark-brannan/claude/pull/64))
- curia: whether a noun gets a spec row stays open in template.md's Vocabulary comment, per a curia ledger line of 2026-10-07, rather than ruled no Undo: restore 'a noun gets no spec of its own' in template.md ([#64](https://github.com/mark-brannan/claude/pull/64))
- curia: the three callers that read rulings from digest.md's Decided (scoping's curia row, settledness rubric row 9 and its read-set) point at decided.md in this PR, not a follow-up Undo: revert the three one-line edits in skills/scoping and skills/doc-settledness-check ([#64](https://github.com/mark-brannan/claude/pull/64))
- curia: adr: in the digest header holds one link per promoted Design section Undo: restore the singular adr: field in template.md ([#64](https://github.com/mark-brannan/claude/pull/64))

### 20261007t051847z
- curia: sidecar names are working-backwards.md, scenarios.md, mvp-and-narrative.md, success-metric.md; problem-then-solution adds no sidecar Undo: rename in forms/*.md and SKILL.md ([#64](https://github.com/mark-brannan/claude/pull/64))
- curia: the ledger's seed is forms/decided.md; a pre-split digest's Decided moves whole to decided.md in lint's patch at its next opening Undo: delete forms/decided.md; drop the lint migration clause ([#64](https://github.com/mark-brannan/claude/pull/64))
- curia: a promoted Design section leaves one line linking its ADR; Where this stands shows Position and Size in place of Next; a dropped form's sidecar leaves the folder, git keeps it Undo: revert those lines in SKILL.md and template.md ([#64](https://github.com/mark-brannan/claude/pull/64))

### 20261007t071933z
- Past the spend line the hand-off file may be Read as well as Written: the Write tool refuses to overwrite a file not yet read, and a retried item has the last hand-off on disk Undo: drop Read from the exemption in hooks/spend-gate.py and the settings.json fallback ([#71](https://github.com/mark-brannan/claude/pull/71))

### 20261007t093718z
- Disable only the mergify-stack skill via a permissions.deny Skill(mergify:mergify-stack) rule, keep the plugin on Undo: remove the one deny line in settings.json ([#76](https://github.com/mark-brannan/claude/pull/76))

### 20261007t094943z
- curia: lint's uncarried-ledger-line check counts The problem and Vocabulary as carrying, exempts Superseded, and dates a line that cites no roll stamp by its date Undo: restore 'no Design section carries' in skills/curia/SKILL.md Opening step 3 ([#64](https://github.com/mark-brannan/claude/pull/64))
- curia: #64 keeps the opening lint, close-time synthesis in the sitting and the X-of-Y position that the 2026-10-07 pen rulings retire; #77 replaces them, so #64 flags them and lands only with #77 straight after Undo: port #77's opening, facets and Where-this-stands into #64 and rebase #77 ([#64](https://github.com/mark-brannan/claude/pull/64))

### 20261007t100254z
- curia: the no-private-stamp ruling is read to cover a skill's pen/pencil comments as well as specs and decisions logs, since a stamp there is provenance in prose; a spec row cites its repo's public decisions line, and the ledger line links the row Undo: restore the roll stamps in the two pencil comments; reword the spec-row sentence in SKILL.md Layers ([#64](https://github.com/mark-brannan/claude/pull/64))

### 20261007t102521z
- curia: the three facets run inside one background sub-agent in sequence, lint then edit then status, each starting after the previous commit, so no two write digest.md at once; the runner tells each facet how it was started Undo: restore three parallel spawns in SKILL.md Facets and Closing step 2 ([#77](https://github.com/mark-brannan/claude/pull/77))
- curia: lint marks a line it promotes to pen as 'pen (lint, <date>)' and lists it in its findings, rather than making the promotion a finding for the user Undo: make the pencil-to-pen move a finding only, in facets/lint.md and the queue table ([#77](https://github.com/mark-brannan/claude/pull/77))
- curia: edit decomposes a split only when started by hand or at close, never from a routine, and only on a pen line the user made; the user's hand in digest.md is a commit authored by the user with no Co-Authored-By: Claude trailer Undo: drop the routine clause and the trailer test in facets/edit.md steps 2 and 4 ([#77](https://github.com/mark-brannan/claude/pull/77))
- curia: status takes the words read at open from the spawning sitting and falls back to wc -w marked 'now' by hand or from a routine; the public decisions log gets its own read-from entry pointing at a line of its own Undo: restore wc -w only in facets/status.md; drop the decisions-log sentence under Prune what agents load ([#77](https://github.com/mark-brannan/claude/pull/77))

### 20261007t102629z
- curia: a facet commits its own mechanical fixes instead of handing a patch to a caller, since a background facet has no caller left to apply one Undo: restore the patch-under-inputs clause in facets/lint.md ([#77](https://github.com/mark-brannan/claude/pull/77))
- curia: the digest header field is named read-from: and lint is what moves it; decided.md takes none, since it prunes by moving lines out Undo: drop the header line from skills/curia/template.md ([#77](https://github.com/mark-brannan/claude/pull/77))
- curia: the queue table's Superseded row joins the trial's Superseded group to the proposal's deleted: moves there, deleted at the next prune Undo: pick one in the SKILL.md queue table ([#77](https://github.com/mark-brannan/claude/pull/77))
- curia: Working memory's cap is 750 words in place of 60 lines; facet prompts live under facets/, not forms/; Where this stands gains The one big thing in place of Position Undo: restore the line count, move the prompts, restore Position ([#77](https://github.com/mark-brannan/claude/pull/77))
- curia: the status figure for context at first question comes from the spawning sitting's transcript, or the session's metrics row by hand Undo: drop the row from facets/status.md ([#77](https://github.com/mark-brannan/claude/pull/77))

### 20261007t104154z
- curia: scoping's lock records decided.md, the file every ruling lands in, so a ruling landing only in the ledger mid-scoping trips the read-moved guard; skill text, not a bin/scoping-lock change Undo: say digest.md again in skills/scoping/SKILL.md §2 ([#64](https://github.com/mark-brannan/claude/pull/64))

### 20261007t105037z
- Branch-vs-main rule: 'GitHub can't answer' means an error or no token; an empty ruleset list is an answer Undo: revert 6c7669a ([#67](https://github.com/mark-brannan/claude/pull/67))

### 20261007t115240z
- AGPL 'or later' rather than 'only' for the code Undo: change the SPDX id in README.md and CITATION.cff to AGPL-3.0-only ([#80](https://github.com/mark-brannan/claude/pull/80))

### 20261007t115241z
- Split by file type: every Markdown file is CC BY-SA 4.0, all other files are AGPL Undo: edit the README License section ([#80](https://github.com/mark-brannan/claude/pull/80))
- Copyright holder 'Solace (Mark) Brannan' (the git identity); requested credit 'Solace Brannan' Undo: edit the README License section and CITATION.cff ([#80](https://github.com/mark-brannan/claude/pull/80))
- Add CITATION.cff so GitHub shows 'Cite this repository' Undo: delete CITATION.cff ([#80](https://github.com/mark-brannan/claude/pull/80))

### 20261007t114607z
- curia: a read-from: line of none, or none at all, means the file's first stamp; lint writes that stamp Undo: drop the none clause in facets/lint.md and SKILL.md Prune what agents load ([#77](https://github.com/mark-brannan/claude/pull/77))
- curia: every facet commit and every sitting commit to the state repo ends with the Co-Authored-By: Claude trailer; an untrailered digest line not clearly the user's is a finding, not pen Undo: drop the trailer line from the three facets and SKILL.md During ([#77](https://github.com/mark-brannan/claude/pull/77))

### 20261007t121138z
- Drop date-released from CITATION.cff: the repo has no release, and the date was the first commit's Undo: re-add date-released once a release is tagged ([#80](https://github.com/mark-brannan/claude/pull/80))

### 20261007t104505z
- Standing-orders guard line: prose names the remedy and points at the guard (editor's note on #70) Undo: drop the line's last sentence and say 'hook' for 'guard' in CLAUDE.md's guard line ([#70](https://github.com/mark-brannan/claude/pull/70))

### 20261007t120710z
- Standing-orders already-ruled line names no file, so it survives retirement (the user's altitude ruling on #70); keeps 'any exit' so omit is checked too Undo: restore 'the rules files, the repo's decisions file' in CLAUDE.md's already-ruled line ([#70](https://github.com/mark-brannan/claude/pull/70))

### 20261007t202646z
- references.md: mechanisms get their own section, not entries under The order Undo: move the four entries under The order ([#84](https://github.com/mark-brannan/claude/pull/84))

### 20261007t222710z
- A cloud-session release is named <claude sha>-<checksum> and .sync-status.json drops guards_sha, now that dotfiles no longer feeds the release Undo: restore GUARDS_REV in REV and the guards_sha field in cloud-session-setup.sh ([#83](https://github.com/mark-brannan/claude/pull/83))
- With the five guard copies gone, a machine without the languette plugin runs none of those gates; the copies' fail-closed fallback is not replaced Undo: add a settings.json PreToolUse tripwire that denies when the languette plugin is not installed ([#83](https://github.com/mark-brannan/claude/pull/83))

### 20261007t210740z
- work-item: a claim is valid from any status, open included (the user's ruling) Undo: one row edit in docs/work-item-lifecycle.md and the open -> claimed edge removed from ALLOWED ([#82](https://github.com/mark-brannan/claude/pull/82))
- work-item: the one-hour claim lapse is measured on the holder's newest line on the item, not its metrics record, until the hook keeps that line fresh (card 1791375174218fc901) Undo: fold reads the holder's live metrics record ([#82](https://github.com/mark-brannan/claude/pull/82))

### 20261008t190245z
- critical-review's summary mirrors the PR body's Pencil list under its own heading, kind first, kept by silence Undo: delete the Pencil heading from the skill; the PR body's list stays the only home

### 20261008t190246z
- the churn-ok label is a click line under Decide, with no default, undo or risk Undo: drop the click line; the red churn check says it
- a Decide line is posted as a PR thread first; the thread is its home Undo: let a Decide line stand on the summary alone
- a Look at item never carries a question Undo: revert the sentence

### 20261008t191213z
- Ruled by Solace 2026-10-08: churn-ok is never a Decide line and never discussed; the churn guard is the agent's toil, a red check means a smaller change. Bot threads walk the same exits; one at exit 4 stays open as the Decide line; one answered with a default is a Pencil line with the thread link Undo: reinstate the click line ([#100](https://github.com/mark-brannan/claude/pull/100))

### 20261008t192058z
- critical-review's summary opens with one line: what the PR does and whether it is ready, the sentence that stands in for reading the diff Undo: delete the opening-line sentence from the skill ([#100](https://github.com/mark-brannan/claude/pull/100))

### 20261008t031812z
- reconcile checks at most 50 linked cards per run, drawn at random, skipping briefs already prefixed Done/Ruled Undo: change or drop the cap paragraph in skills/reconcile/SKILL.md ([#94](https://github.com/mark-brannan/claude/pull/94))

### 20261008t201514z
- languette-options-check reads languette's plugin.json on main unpinned, so a languette option rename turns every PR here red until settings.json follows; chosen over a pinned ref because catching the rename is the point. Undo: pin URL to a languette tag or SHA in bin/languette-options-check ([#91](https://github.com/mark-brannan/claude/pull/91))

### 20261008t205715z
- /scoping keeps one lock per named target and does not check the paired curia or repo lock; a duplicate plan costs a proposal to rule on, not a duplicate issue, so the overlap is stated as accepted Undo: add a paired-target lock check to skills/scoping/SKILL.md section 2 ([#105](https://github.com/mark-brannan/claude/pull/105))

### 20261008t213105z
- stop-continuity.py reads STOP_PUSH_BACKOFF_SECS (default 3, the old pause) so its suite need not sleep 3 s + 6 s after the pushes it fails on purpose Undo: drop the knob from hooks/stop-continuity.py and let the suite wait out the pauses ([#108](https://github.com/mark-brannan/claude/pull/108))
- gitrun gained binary= and exact() for byte-exact git output, in the shared helper rather than private to the Stop hook Undo: revert binary= and exact() in lib/gitrun.py and read git through subprocess in the hook ([#108](https://github.com/mark-brannan/claude/pull/108))
- stop-continuity.test.py runs its sections in threads, each on its own fixture, under one test method with a subTest per section, to stay under ten seconds Undo: split hooks/stop-continuity.test.py into sequential test methods ([#108](https://github.com/mark-brannan/claude/pull/108))
- lib-state.test.sh keeps the state_lock trap and age-file cases and the ARCHIVABLE_HOME_FILE case: they test mechanics only the shell has Undo: move or drop the three cases in hooks/lib-state.test.sh ([#108](https://github.com/mark-brannan/claude/pull/108))
- comments naming stop-continuity.sh were renamed in every code file, not only the ones the brief listed; lib-state.sh and the governing docs left as they were Undo: revert the comment lines ([#108](https://github.com/mark-brannan/claude/pull/108))

### 20261008t213606z
- curia-quotes --flips drops a sentence as emphatic only when its negation or number is in capitals, not for any capitalised word, so acronyms such as ADR stay listed Undo: revert the flips filter to skip any sentence with a 3+ letter capitalised word ([#107](https://github.com/mark-brannan/claude/pull/107))

### 20261008t224348z
- edit hook prints a clean budgeted file's count only past 2/3 of its cap Undo: drop the threshold test in prose-budget-edit.sh ([#109](https://github.com/mark-brannan/claude/pull/109))
- lines 'grown in this change' is judged only under --base; --staged still reds any over-cap file Undo: drop the mode test in check_lines ([#109](https://github.com/mark-brannan/claude/pull/109))
- 20% headroom and the 200-line must_budget floor are engine constants, not config keys Undo: move them into the lines config ([#109](https://github.com/mark-brannan/claude/pull/109))

### 20261009t003941z
- pytest-bdd (pinned in requirements-dev.txt) is the runner for acceptance-table scenarios, and its features job is a required input to ci-gate Undo: revert #111: drops features/, tests/, requirements-dev.txt and the features job ([#111](https://github.com/mark-brannan/claude/pull/111))

### 20261009t010700z
- A new decisions branch is seeded from origin/main's log with entries kept and the header replaced by the branch's own, so it does not call itself frozen. Undo: delete the decisions branch and reseed with the header from main. ([#118](https://github.com/mark-brannan/claude/pull/118))

### 20261009t010711z
- list shows an entry whose PR is not in the gh result (older than the 1000 newest) as 'unknown' by default, not hidden. Undo: drop the unknown label and filter those rows in list_entries. ([#118](https://github.com/mark-brannan/claude/pull/118))

### 20261009t010715z
- A lost push race is retried up to 5 pushes; a push that fails with the remote tip unmoved (auth, hook) fails at once. Undo: change TRIES in bin/agent-decision. ([#118](https://github.com/mark-brannan/claude/pull/118))

### 20261009t010718z
- A decisions commit is signed when commit.gpgsign is true, and falls back to unsigned when no key is available. Undo: drop the -S branch in commit_log. ([#118](https://github.com/mark-brannan/claude/pull/118))

### 20261009t010722z
- list and read-from are words of agent-decision itself, so a call that is exactly 'list' collides; no sibling script. Undo: split list and read-from into a sibling script. ([#118](https://github.com/mark-brannan/claude/pull/118))

### 20261009t010726z
- .gitattributes is deleted outright, as its only line was the union rule. Undo: restore the file with the one merge=union line. ([#118](https://github.com/mark-brannan/claude/pull/118))

### 20261009t011240z
- The decisions branch takes unsigned commits from keyless sessions; the signed-commits ruleset stays on the default branch only. Undo: drop the unsigned fallback in commit_log so a keyless session fails instead ([#118](https://github.com/mark-brannan/claude/pull/118))

### 20261009t012940z
- release-subagent-branch: untracked files count as dirty, so the worktree keeps its branch Undo: pass -uno to the status check ([#116](https://github.com/mark-brannan/claude/pull/116))

### 20261009t012944z
- release-subagent-branch: pushed means reachable from any remote-tracking ref, no fetch Undo: fetch first or require the upstream ([#116](https://github.com/mark-brannan/claude/pull/116))

### 20261009t012948z
- release-subagent-branch: detach only, never remove the worktree Undo: add git worktree remove ([#116](https://github.com/mark-brannan/claude/pull/116))

### 20261009t013004z
- release-subagent-branch: untracked files count as dirty, so the worktree keeps its branch Undo: pass -uno to the status check ([#116](https://github.com/mark-brannan/claude/pull/116))

### 20261009t013007z
- release-subagent-branch: pushed means reachable from any remote-tracking ref, no fetch Undo: fetch first or require the upstream ([#116](https://github.com/mark-brannan/claude/pull/116))

### 20261009t013010z
- release-subagent-branch: detach only, never remove the worktree Undo: add git worktree remove ([#116](https://github.com/mark-brannan/claude/pull/116))

### 20261009t013026z
- pickup: a holder is idle when it has no claim stamp under two hours and no process cwd in its worktree Undo: revert the pickup section-3 liveness test ([#117](https://github.com/mark-brannan/claude/pull/117))

### 20261009t013030z
- pickup: take an idle holder's branch with --ignore-other-worktrees, leaving its worktree untouched Undo: use the guard's own-branch ff-and-push route instead ([#117](https://github.com/mark-brannan/claude/pull/117))

### 20261009t013129z
- pickup: a holder is idle when it has no claim stamp under two hours and no process cwd in its worktree Undo: revert the pickup section-3 liveness test ([#117](https://github.com/mark-brannan/claude/pull/117))

### 20261009t013135z
- pickup: take an idle holder's branch with --ignore-other-worktrees, leaving its worktree untouched Undo: use the guard's own-branch ff-and-push route instead ([#117](https://github.com/mark-brannan/claude/pull/117))

### 20261009t015551z
- prt's lock is a per-PR claim stamp taken at launch under a sid unique to the PR and run; there is no run-level lock Undo: drop the card-claim call in prt's launch and take a run-level lock instead ([#120](https://github.com/mark-brannan/claude/pull/120))

### 20261009t015554z
- prt's default scope is the checkout repo's project topic, else that repo alone Undo: make the checkout's repo the default scope in prt's resolve_scope ([#120](https://github.com/mark-brannan/claude/pull/120))

### 20261009t015556z
- docs/agent_decisions.md never counts as a prt desk path, and the decisions desk pattern is the curia's decided.md only Undo: restore the generic decisions pattern in prt's DESK and drop NOT_DESK ([#120](https://github.com/mark-brannan/claude/pull/120))

### 20261009t015558z
- bringing a triaged branch up to date is the fixer agent's job under pickup section 6, not a prt step Undo: put an update step back in prt's launch ([#120](https://github.com/mark-brannan/claude/pull/120))

### 20261009t015601z
- a PR with an armed auto-merge is handed off by prt, not worked Undo: drop the autoMergeRequest hand-off in prt's facts ([#120](https://github.com/mark-brannan/claude/pull/120))

### 20261009t051120z
- complexity job stays out of ci-gate's needs: it measures, it does not gate Undo: add it to a caller's needs ([#126](https://github.com/mark-brannan/claude/pull/126))

### 20261009t051122z
- complexity.yml runs on pull_request only; third-party tools pinned (lizard version, shellmetrics commit + sha256) Undo: compare a push to github.event.before; bump the env values ([#59](https://github.com/mark-brannan/.github/pull/59))

### 20261009t064701z
- agent-decision's judge is claude-sonnet-5-5 at low effort, capped at 0.25 USD, run with no settings, tools or session Undo: edit the JUDGE list ([#128](https://github.com/mark-brannan/claude/pull/128))

### 20261009t064704z
- agent-decision refuses the entry when the judge cannot run; a PR with no linked issue and no governing path touched is not judged Undo: one line each in main() ([#128](https://github.com/mark-brannan/claude/pull/128))

### 20261009t064707z
- agent-decision's record is docs/, rules/ and CLAUDE.md on the base branch, capped at 60k chars Undo: edit RECORD_PATHS ([#128](https://github.com/mark-brannan/claude/pull/128))

### 20261009t065852z
- agent-decision's provenance match is wide: the verbs chose, ruled, ordered, decided, asked, requested, directed, instructed, approved, picked after the user, Solace or the owner; a false refusal is a reword Undo: trim VERB in bin/agent-decision ([#129](https://github.com/mark-brannan/claude/pull/129))

### 20261009t065901z
- agent-decision's provenance check also reads the undo text, not only the call Undo: match the call alone ([#129](https://github.com/mark-brannan/claude/pull/129))

### 20261009t065905z
- agent-decision --ruling takes one http(s) URL and exits 2 otherwise; the provenance rule is documented in the script's usage header, not docs/agent_decisions.md, which is frozen Undo: drop the URL check; add a docs section ([#129](https://github.com/mark-brannan/claude/pull/129))

### 20261009t070455z
- agent-decision --ruling takes only a github.com URL with no whitespace, parentheses, brackets or angle brackets, replacing any http(s) URL Undo: widen RULING in bin/agent-decision back to any http(s) URL without brackets ([#129](https://github.com/mark-brannan/claude/pull/129))

### 20261009t070501z
- agent-decision's provenance match reads the whole rendered entry, drops present-tense verbs so a deferral sentence passes, and refuses a past-participle-by form only when the agent is the user Undo: restore chooses, choose, rules, orders, decides in VERB ([#129](https://github.com/mark-brannan/claude/pull/129))

### 20261009t072611z
- gh-agent: a cached token is reused only for the same App id, installation and API host Undo: drop the key field from the cache line in token() ([#130](https://github.com/mark-brannan/claude/pull/130))

### 20261009t072620z
- gh-agent: the usage flag is --agent-help, since --help belongs to gh Undo: rename the flag in usage and main ([#130](https://github.com/mark-brannan/claude/pull/130))

### 20261009t072917z
- direction: gh-agent builds the GitHub App route for agent identity, option 1 of the research under card 17915273125a74df74, ahead of a ruling on which option. Undo: delete bin/gh-agent and its test; never register the App. ([#130](https://github.com/mark-brannan/claude/pull/130))

### 20261009t072938z
- gh-agent reuses a cached token only for the same App id, installation and API host Undo: drop the key field from the cache line in token(). ([#130](https://github.com/mark-brannan/claude/pull/130))

### 20261009t192141z
- metrics spec file is docs/metrics-dashboard-spec.md Undo: rename the file ([#141](https://github.com/mark-brannan/claude/pull/141))

### 20261014t002653z
- pr-blockers: a rate-limited read exits 1 with one blocker line, not 2 Undo: change the RateLimited branch in main() to return 2 ([#162](https://github.com/mark-brannan/claude/pull/162))

### 20261014t002702z
- pr-blockers: reset time read from a refused gh api -i user, not rate_limit Undo: drop reset_time() in bin/pr-blockers ([#162](https://github.com/mark-brannan/claude/pull/162))

### 20261014t002704z
- rate limit: no hook cut and keyring/PAT split kept; worklist sub_issues stays REST Undo: none needed; revisit if REST use is measured ([#162](https://github.com/mark-brannan/claude/pull/162))

### 20261014t003802z
- pr-blockers: reset time now read from a gh api -i graphql probe, the only bucket the tool draws on (supersedes 20261014t002702z) Undo: probe gh api -i user again in reset_time() ([#162](https://github.com/mark-brannan/claude/pull/162))

### 20261015t171133z
- critical-review --merge goes through prt queue, so a Pencil line blocks the merge Undo: let Pencil lines pass prt queue for critical-review's caller ([#171](https://github.com/mark-brannan/claude/pull/171))

### 20261017t103814z
- pr-blockers-prompt fires on any prompt naming a PR by URL or owner/repo#n, not only on fixup wording; a bare #n is not matched Undo: add a fixup/work verb test to pr_refs in hooks/pr-blockers-prompt.py (https://github.com/mark-brannan/claude/pulls) (no PR, branch claude/pr-blockers-fixup-priority-26e55f)

### 20261017t200326z
- the prompt hook says one line for an issue, a merged or a closed PR rather than nothing Undo: drop the not-open branch's two appends in hooks/pr-blockers-prompt.py ([#176](https://github.com/mark-brannan/claude/pull/176))

### 20261021t030059z
- Input host directory is the ActivityWatch hostname, lowercased. Undo: rename the directory and host.json's host ([#191](https://github.com/mark-brannan/claude/pull/191))

### 20261021t030103z
- A session's host is the host whose host.json $HOME holds its cwd. Undo: revert host_for in bin/metrics-db ([#191](https://github.com/mark-brannan/claude/pull/191))

### 20261021t030106z
- Present time is ActivityWatch's own not-afk time, not the draft's derived away rule. Undo: compute away from counts in the dashboard ([#191](https://github.com/mark-brannan/claude/pull/191))

### 20261021t030109z
- metrics-db reloads every input file on each build instead of a per-file offset cache. Undo: add the cache ([#191](https://github.com/mark-brannan/claude/pull/191))

### 20261021t030113z
- input-export's first run reaches 28 days back. Undo: pass --days ([#191](https://github.com/mark-brannan/claude/pull/191))

### 20261021t030116z
- The dashboard adds present hours per day by foreground app. Undo: drop the chart ([#191](https://github.com/mark-brannan/claude/pull/191))

### 20261021t050254z
- friction-recall.py, the measurement script, lives in the state repo's scripts/ rather than this repo's bin/: at 64 lines it cannot land here under the churn budget Undo: a PR adding it back to bin/ with the churn-ok label ([#195](https://github.com/mark-brannan/claude/pull/195))

### 20261022t024805z
- scoping §6: the parent card stays open; only its children go status=ready Undo: log the parent status=ready too, one line in §6 ([#216](https://github.com/mark-brannan/claude/pull/216))

### 20261022t024830z
- scoping §4 and §6: the spend estimate per item and the batch's allocation are text in the proposal and the parent's brief, no new fact key, until the facts' shape is ruled (easy-grind question 34) Undo: move the numbers to the fact the curia names ([#216](https://github.com/mark-brannan/claude/pull/216))

### 20261022t024841z
- scoping §6: the driver prompt stays a second act after the yes files the batch, and says 'through workers' without naming orchestrate, the Workflow tool or sub-agents Undo: name the executor once the curia picks one ([#216](https://github.com/mark-brannan/claude/pull/216))

### 20261022t024948z
- scoping §4: an umbrella item already one session in size gets a child card under the batch that carries only its link and home=, so the batch can group it Undo: drop that child card and list the item in the parent's brief ([#216](https://github.com/mark-brannan/claude/pull/216))

### 20261022t032610z
- agent-decision caps the whole record handed to the judge at 120,000 chars, shared equally among long items, inside the $0.25 judge budget Undo: change RECORD_CAP in bin/agent-decision ([#218](https://github.com/mark-brannan/claude/pull/218))

### 20261022t033033z
- self-check: hooks are stopped when a tool result or typed prompt lands over 10 s after the metrics cache was written; the hook-record order check from the thread reply was not used because records land on only 85.5% of tool results Undo: revert 6f19e24 ([#211](https://github.com/mark-brannan/claude/pull/211))

### 20261022t071650z
- permission-request-log masks input with languette's built-in secret rules only, not a project's own Undo: pass project rules into record.mask ([#235](https://github.com/mark-brannan/claude/pull/235))

### 20261022t071654z
- permission-request-log cuts each masked input string at 500 chars Undo: raise MAX_CHARS in hooks/permission-request-log.py ([#235](https://github.com/mark-brannan/claude/pull/235))

### 20261022t073003z
- metrics-live.py traces a swallowed error as one JSON line {ts, hook, event, session_id, stage, error} in <state>/metrics/hook-errors/<sid[:2]>/<sid>.jsonl Undo: change trace() in hooks/metrics-live.py ([#240](https://github.com/mark-brannan/claude/pull/240))

### 20261022t073014z
- GIT_EVENT_RE, buffered_state, verdict_explain and day_decisions move to lib/state.py and leave lib-state.sh, which had no other caller Undo: restore the four functions and their cases from main's history ([#240](https://github.com/mark-brannan/claude/pull/240))

### 20261022t073031z
- settings.json runs metrics-live.py without 2>/dev/null: its stderr is empty by design Undo: put 2>/dev/null back on the three entries ([#240](https://github.com/mark-brannan/claude/pull/240))

### 20261022t073106z
- A non-numeric METRICS_* knob falls back to its default with a trace line Undo: raise in Knobs.number and Knobs.ladder ([#240](https://github.com/mark-brannan/claude/pull/240))

### 20261022t085911z
- SessionStart sync-status note goes to both the session (additionalContext) and the user (systemMessage) Undo: drop systemMessage from session-start-sync-status.py ([#166](https://github.com/mark-brannan/claude/issues/166)) (no PR, branch claude/sessionstart-dotfiles-sync-status-359d55)

### 20261022t102036z
- Scoping's last line is /pickup <parent-id>: the driver brief is written as the parent card's brief, since /pickup already takes a card id, rather than /pickup learning a file path (the second exit the ledger's 2026-10-22 pencil line names) Undo: teach /pickup a file path and have scoping write the plan there; the parent card's brief then carries only the link ([#252](https://github.com/mark-brannan/claude/pull/252))

### 20261022t112519z
- card-id new: the id's eight hex are 32 random bits, the seconds the plain clock, and there is no store step or counter; a same-second collision is the store's refusal, at 2^-32 per pair Undo: restore the loop stepping the seconds past an id already filed ([#256](https://github.com/mark-brannan/claude/pull/256))

### 20261022t112523z
- card-id new refuses an argument; no caller passed a session id Undo: accept and ignore one ([#256](https://github.com/mark-brannan/claude/pull/256))

### 20261022t112526z
- docs/work-item-lifecycle.md's two 'session's eight hex' rows stay as they are in claude#256; a doc-only PR carries the random tail Undo: none; the doc PR is the change ([#256](https://github.com/mark-brannan/claude/pull/256))

### 20261022t120243z
- permission-request-log and log-gh-writes rows take jsonl.append's one form: compact separators, non-ASCII literal; readers are json.loads Undo: give those two hooks their own json.dumps line again ([#264](https://github.com/mark-brannan/claude/pull/264))

### 20261022t120246z
- stop-item.py, reply-length and spend import lib/ at the top; session-start-sync-status imports gitrun guarded and reports 0 behind without it Undo: restore their inline git call and parse ([#264](https://github.com/mark-brannan/claude/pull/264))

### 20261022t120250z
- one hidden temp name (.name.tmp.pid) for every atomic writer Undo: none needed; nothing reads the temp name ([#264](https://github.com/mark-brannan/claude/pull/264))

### 20261023t024130z
- ledger-review reads a ledger line's firmness mark where its format puts it (after date and who, first, or after the last em dash, else a mark word just before a date), not any word pen outside a quote Undo: match \bpen\b on the quote-stripped line in mark() ([#275](https://github.com/mark-brannan/claude/pull/275))

### 20261023t024134z
- pr-threads-gate.sh's ruling line cites the easy-grind confer input path, since the pencil ruling it serves has no roll stamp Undo: set the line to none on record ([#275](https://github.com/mark-brannan/claude/pull/275))

### 20261023t035406z
- The ledger fields are named embedded and effective when, with effective: pending, review <date> until the review Undo: rename in forms/decided.md, SKILL.md and ledger-review's two string matches ([#277](https://github.com/mark-brannan/claude/pull/277))

### 20261023t035412z
- The effectiveness review belongs to the lint facet, not the agora Undo: move the lint bullet to the agora skill ([#277](https://github.com/mark-brannan/claude/pull/277))

### 20261023t035417z
- The curia skill says a guard's header states the ruling it serves Undo: drop the sentence in The ledger as a queue ([#277](https://github.com/mark-brannan/claude/pull/277))

### 20261023t070151z
- arete-check change stacked on #281, the skill the old agreement test measured Undo: retarget to main after #281 merges ([#282](https://github.com/mark-brannan/claude/pull/282))

### 20261023t070157z
- harm flags a − finding the reader would not let land as it stands Undo: reword one line in areas.md ([#282](https://github.com/mark-brannan/claude/pull/282))

### 20261023t070203z
- the owner's rung is the chain's top for this household; no fifth rung Undo: add a rung row ([#282](https://github.com/mark-brannan/claude/pull/282))

### 20261023t070210z
- terminal print: lead finding, delta/chain/indication, recommendation, excellent/devolves, + then − findings Undo: reorder step 4 ([#282](https://github.com/mark-brannan/claude/pull/282))

### 20261023t081529z
- undo and seen are the two record-words on every finding (reversible Undo: drop the two columns from areas.md and the sub-agent prompt ([#282](https://github.com/mark-brannan/claude/pull/282))

### 20261023t081554z
- mu replaces n/a everywhere; on the Indication line none is the gap (aim, no indicator) and mu is no aim Undo: two words back ([#282](https://github.com/mark-brannan/claude/pull/282))

### 20261023t081609z
- consent and agency sits beside judgment kept as area 12, cost 13 Undo: move one list item ([#282](https://github.com/mark-brannan/claude/pull/282))

### 20261023t211649z
- principles-check writes no report; it returns the table and the caller keeps it Undo: add a report step like arete-check's ([#297](https://github.com/mark-brannan/claude/pull/297))

### 20261023t211652z
- scope beyond the linked issue is a POLA detector, not a fifth principle Undo: move it to its own check file ([#297](https://github.com/mark-brannan/claude/pull/297))

### 20261023t211744z
- arete-check's recommended runner is general-purpose, not Explore, because the runner writes the report Undo: make the caller write the report and recommend Explore ([#298](https://github.com/mark-brannan/claude/pull/298))

### 20261023t211806z
- doc-settledness-check's recommended runner is general-purpose, not Explore, because the runner writes the report Undo: make the caller write the report and recommend Explore ([#299](https://github.com/mark-brannan/claude/pull/299))

### 20261023t235102z
- arete-check and doc-settledness-check return the brief and write nothing; the caller keeps it where it chooses, and Explore is the recommended runner Undo: revert #301 ([#301](https://github.com/mark-brannan/claude/pull/301))

### 20261024t002049z
- scoping's driver keeps the arete brief at arete-check's For-callers home, the parent's id as slug, linked from the walk; it passes no earlier: brief Undo: drop the keep clause from scoping's Arete paragraph ([#301](https://github.com/mark-brannan/claude/pull/301))

### 20261024t002053z
- settledness brief filename takes UTC <time> (YYYY-MM-DDTHHMMZ), not <date> Undo: restore <date> in For callers ([#301](https://github.com/mark-brannan/claude/pull/301))

### 20261024t002056z
- for kind curia the caller keeps the settledness brief in inputs/, not only if it wants it Undo: restore 'a caller that wants it kept' ([#301](https://github.com/mark-brannan/claude/pull/301))

### 20261024t002059z
- arete takes one earlier: brief; choosing which is the caller's Undo: restore 'one or more, read the latest' with a rule for latest ([#301](https://github.com/mark-brannan/claude/pull/301))

### 20261024t002102z
- no guard for Bash writes by an Explore check runner; the Never line stands alone until one is reviewed Undo: none; nothing built ([#301](https://github.com/mark-brannan/claude/pull/301))

### 20261024t002104z
- the shared contract file for the checks waits for easy-grind's point 1; no shared note in this PR Undo: none; nothing built ([#301](https://github.com/mark-brannan/claude/pull/301))

### 20261024t003905z
- batch walk lives beside the proposal as <date>-walk-<parent-id>.md, arete brief beside it, walk=<path> on the parent Undo: name another home in scoping's Walk bullet ([#302](https://github.com/mark-brannan/claude/pull/302))

### 20261024t003908z
- pickup reads a batch parent as a card its children name in parent= Undo: key on driver= instead ([#302](https://github.com/mark-brannan/claude/pull/302))

### 20261024t033649z
- ITEM_ROWS_FILE env knob lists the work-item store once per tool run; blank --cards lines skipped Undo: drop the knob and emit an empty record ([#312](https://github.com/mark-brannan/claude/pull/312))

### 20261024t045824z
- metrics-live torn transcript: retry once after 50 ms, then read with each file's unterminated last line left off; a non-torn jq failure raises as before Undo: revert compute() to a single jq call ([#161](https://github.com/mark-brannan/dotfiles/issues/161)) (no PR, branch claude/hook-races-161)

### 20261024t045832z
- metrics-live nag lock: bounded wait 2000 ms, polled every 50 ms; past it the run reads and writes as before (write skipped if the lock is held) Undo: set METRICS_NAG_LOCK_WAIT_MS or change the default ([#161](https://github.com/mark-brannan/dotfiles/issues/161)) (no PR, branch claude/hook-races-161)

### 20261024t045834z
- metrics-live: the day counter call moves ahead of the nag lock, since state.py holds one lock at a time; the hook never reads its result, so no output changes Undo: move the day_decisions call back into run_engine ([#161](https://github.com/mark-brannan/dotfiles/issues/161)) (no PR, branch claude/hook-races-161)

### 20261026t082817z
- metrics-dashboard: exactly 3600 s elapsed counts as '5 min to 1 h' Undo: change the mid/long boundary in costw back to >= 3600 (bin/metrics-dashboard) ([#323](https://github.com/mark-brannan/claude/pull/323))

### 20261026t082947z
- metrics-dashboard: a session with no transcript row has an unknown typed count, left out of the headless tile and the prompt buckets (not counted as 0) Undo: use coalesce(t.prompts, 0) in temp view sv ([#324](https://github.com/mark-brannan/claude/pull/324))

### 20261026t082956z
- metrics-dashboard: the daily headless-vs-interactive chart counts interactive as sessions with typed prompts, so an unknown session is on neither side Undo: chart interactive as n - headless again ([#324](https://github.com/mark-brannan/claude/pull/324))

### 20261026t083001z
- metrics-dashboard: weekly per-prompt charts plot every week that has typed prompts, with 0 events when no session started that week Undo: iterate weeks of started sessions only, as before ([#324](https://github.com/mark-brannan/claude/pull/324))

### 20261026t083625z
- metrics-dashboard: a known-headless session's events stay in the week it started, with no prompts, in the per-prompt weekly charts (main's behaviour) Undo: add where p > 0 to the per-week query so headless sessions drop from the numerator ([#324](https://github.com/mark-brannan/claude/pull/324))

### 20261027t160125z
- gh-resolve-thread stays allowlisted while it gains reply modes, so signed replies skip the auto-mode PR-ownership check Undo: drop the reply modes or add a PR-ownership check to the wrapper ([#336](https://github.com/mark-brannan/claude/pull/336))

### 20261028t010206z
- With no state repo, localise-settings drops private_terms_file so guard-private-terms is inert (the empty shim), rather than keeping a dead path that denies every public post Undo: revert the del branch in bin/localise-settings ([#338](https://github.com/mark-brannan/claude/issues/338)) (no PR, branch claude/cloud-ci-session-confusion-fc6fa9)

### 20261028t044105z
- old private-terms.txt not ported to redacted/blocked term files Undo: copy the terms into the two files ([#345](https://github.com/mark-brannan/claude/pull/345))

### 20261028t052903z
- test ([#347](https://github.com/mark-brannan/claude/pull/347))

### 20261028t052930z
- The entry "test" at 20261028t052903z is void: a stray from a mistyped call, left because the log is append-only Undo: none needed ([#347](https://github.com/mark-brannan/claude/pull/347))

### 20261028t052942z
- Held-back notes for over-5MB files go in the checkpoint before the first commit; a refusal note lands after it and rides the next Stop's commit Undo: revert the note_held placement in state_repo_commit ([#347](https://github.com/mark-brannan/claude/pull/347))

### 20261028t052953z
- The brief reads the last 14 days of checkpoints naming this clone and raises only paths git still reports uncommitted Undo: change HELD_DAYS or the status filter in session-start-continuity.py ([#347](https://github.com/mark-brannan/claude/pull/347))

### 20261028t053004z
- Cloud: 'state repo dirty' is dropped after the second commit took all the dirt; when it was the only reason the verdict is recomputed, erring toward not archivable Undo: remove drop_state_dirt ([#347](https://github.com/mark-brannan/claude/pull/347))

### 20261028t053015z
- A failed first commit skips the second, so the second never sweeps up staged state/ Undo: remove the early return ([#347](https://github.com/mark-brannan/claude/pull/347))

### 20261028t053037z
- Dropped the held-back line in metrics-live and .git/claude-held-back.json: the design carries held-back files in the checkpoint only Undo: restore them from c1bbb62 ([#347](https://github.com/mark-brannan/claude/pull/347))

### 20261028t053057z
- An untracked directory that is its own git repo is skipped by the second commit and not named in the checkpoint Undo: drop the trailing-slash skip in other_paths ([#347](https://github.com/mark-brannan/claude/pull/347))

### 20261028t062617z
- A clone declares its pre-commit gate with git config stopContinuity.preCommitGate true; the hook must also exist and be executable. Nothing in a hook's file says whether it can refuse. Undo: rename the key in has_gate() and its test ([#347](https://github.com/mark-brannan/claude/pull/347))

### 20261028t171336z
- decision_verbs checks only dated list items in a decisions file, so its header may say whose the lines are Undo: drop the DECISION_LINE filter ([#352](https://github.com/mark-brannan/claude/pull/352))

### 20261028t171341z
- decision_verbs is off unless a repo's budgets config turns it on Undo: pass on=True to _rule ([#352](https://github.com/mark-brannan/claude/pull/352))

### 20261029t205702z
- worker-start --item logs dispatched after the issue or PR read, using the work-item beside the script; a failure is said on stderr, exit stays 0 Undo: revert c63150e ([#348](https://github.com/mark-brannan/claude/pull/348))

### 20261102t091947z
- in_driver = item claimed by this session plus a driver= Log line in the same file; hush also covers live curia sittings and sitting_model for drivers Undo: revert the PR ([#369](https://github.com/mark-brannan/claude/pull/369))

### 20261102t175550z
- suggestions absent read as a PreToolUse hook's ask (measured once, CC 2.1.300) Undo: drop the suggestions check in subagent-permission-approve.py ([#374](https://github.com/mark-brannan/claude/pull/374))

### 20261102t175616z
- a languette ask holds back all sub-agent approvals in its session for 10 s Undo: match on call instead of session ([#374](https://github.com/mark-brannan/claude/pull/374))

### 20261102t190607z
- worker-start's setup table lives in the script, not the target repo, so an allow-listed script never runs commands a repo branch supplies Undo: move SETUP into a per-repo file the script reads ([#375](https://github.com/mark-brannan/claude/pull/375))

### 20261102t190621z
- pr-blockers --wait exits 4 on timeout and prints the timeout line on stdout Undo: change the exit code and stream in pr-blockers ([#375](https://github.com/mark-brannan/claude/pull/375))

### 20261102t190656z
- apply-edits writes only in the cwd's work tree under home, the state repo and the scratchpads, and refuses any .claude dir outside .claude/worktrees/<name>/ Undo: widen or narrow ROOTS in bin/apply-edits ([#375](https://github.com/mark-brannan/claude/pull/375))

### 20261103t015229z
- worker-start runs npm ci --ignore-scripts; portolani has no install scripts Undo: drop --ignore-scripts from worker-start's npm ci ([#375](https://github.com/mark-brannan/claude/pull/375#discussion_r4450032850)) ([#375](https://github.com/mark-brannan/claude/pull/375))

### 20261104t054643z
- mixed-loops screen: a token with no letter is a value, never a name, so a backticked number changed in spec and code is a mix Undo: drop the letter check in identifier_like ([#376](https://github.com/mark-brannan/claude/pull/376))

### 20261104t054704z
- mixed-loops screen: list depth is leading spaces // 2, so re-indenting a whole list from 2 to 4 spaces reads as a change Undo: drop the depth token from format_tokens ([#376](https://github.com/mark-brannan/claude/pull/376))

### 20261104t054720z
- mixed-loops guard header: a mix lands only with a human's agreement, given by the mixed-loops-ok label Undo: revert the guard's header comment ([#376](https://github.com/mark-brannan/claude/pull/376))

### 20261105t201518z
- cwhat holds the human board view; worklist stays untouched because skills and hooks parse its output Undo: move the board view into a worklist flag ([#388](https://github.com/mark-brannan/claude/pull/388))

### 20261105t222425z
- cwhat scoping: a target with no proposal reads 'never started'; one whose newest proposal has no '## Filed' section, or that still holds a stale lock, reads 'half-done' (claude#388) Undo: change the marks in scoping() in bin/cwhat (no PR, branch cwhat-work)

### 20261105t222428z
- cwhat curia says 'last sitting not closed', never 'sitting now': LIVE stays after a close, so a missing or older CLOSED cannot prove a live sitting (claude#388) Undo: reword the marker (no PR, branch cwhat-work)

### 20261105t222430z
- cwhat agora reads ready vs waiting from the ruling-ref cache only, as worklist --brief does; an uncached issue ref reads ready (claude#388) Undo: drop RULING_REF_CACHE_ONLY in bin/cwhat (no PR, branch cwhat-work)

### 20261106t035322z
- Dollar format: <$0.01 below a cent, cents under $100, whole dollars from $100 Undo: change fmt_usd and usd ([#390](https://github.com/mark-brannan/claude/pull/390))

### 20261106t035325z
- Dollars lead the event block's turns line, not the first line Undo: move the field in block() ([#390](https://github.com/mark-brannan/claude/pull/390))

### 20261106t061212z
- tail fatigue grades at the higher of time and friction rungs, as drawn ([#393](https://github.com/mark-brannan/claude/pull/393))

### 20261106t061216z
- front friction slot two-state; anger faces tail-only ([#393](https://github.com/mark-brannan/claude/pull/393))

### 20261106t061219z
- line 1 widths: 6 for dollars, 4 per token figure, compact past that ([#393](https://github.com/mark-brannan/claude/pull/393))

### 20261106t063251z
- The ⛔ run ladders like the other counted runs (⛔⛔⛔(x4) at line 66, agreeing with line 29); code's single ⛔ catches up later Undo: revert the ⛔ line in hooks/metrics-live-requirements.md to ⛔(x4) and drop the body's Pencil entry ([#393](https://github.com/mark-brannan/claude/pull/393))

### 20261106t063837z
- The ⛔ run ladders like the other counted runs (⛔⛔⛔(x4)); the code's single ⛔ catches up. Undo: revert the ⛔ line in metrics-live-requirements.md. ([#393](https://github.com/mark-brannan/claude/pull/393))

### 20261106t065245z
- sign-commits PR form falls back to ~/<repo> when run outside a clone, origin checked Undo: drop the ~/<repo> fallback in sign_pr ([#394](https://github.com/mark-brannan/claude/pull/394))

### 20261106t065249z
- sign-commits treats a bare number as a PR in the current clone Undo: require owner/repo#n or #n, drop bare digits ([#394](https://github.com/mark-brannan/claude/pull/394))

### 20261106t070308z
- event block: no sitting clock renders ⏱0h00; no cost_usd renders blank figure spaces; front ⚡/⛔ bad at first event; context 💸 at first rung ([#395](https://github.com/mark-brannan/claude/pull/395))

### 20261106t080247z
- substantive-check: the whole PR body becomes the squash commit body, since Mergify's per-section template is removed and its replacement copies the whole body or nothing Undo: revert .mergify.yml ([#401](https://github.com/mark-brannan/claude/pull/401))

### 20261106t080253z
- substantive-check: the shared default queue rule is restated in this repo's .mergify.yml rather than changed in the shared config, so other repos keep their merge commits Undo: move commit_message_format into the shared config, or drop the local rule ([#401](https://github.com/mark-brannan/claude/pull/401))

### 20261106t080300z
- substantive-check: the criterion-8 PR-body heading is '## Method of evaluation:', the card's wording, until the owner picks between it and '## Substantive:' Undo: rename the heading in the skill and its check file ([#401](https://github.com/mark-brannan/claude/pull/401))

### 20261106t085916z
- scoping-lock keeps its 120 s git timeouts under the push lock; a killed rebase wedges the clone, a skipped Stop push does not Undo: give sync() a shorter timeout while the push lock is held ([#403](https://github.com/mark-brannan/claude/pull/403#discussion_r4490694461)) ([#403](https://github.com/mark-brannan/claude/pull/403))

### 20261106t105131z
- review-subset counts a round as the review workflow does and a fixer reply as a signed agent reply by someone other than the opener Undo: change rounds() and fixer_replied() in bin/review-subset ([#411](https://github.com/mark-brannan/claude/pull/411))

### 20261106t192402z
- driver session slug capped at 40 chars, cut at a word Undo: change SLUG_MAX in bin/driver-start ([#412](https://github.com/mark-brannan/claude/pull/412))

### 20261106t192406z
- driver session date is the parent card's filing date Undo: take the date from driver start time instead ([#412](https://github.com/mark-brannan/claude/pull/412))

### 20261106t192737z
- confer starts at once on the word, not at the end of the sitting Undo: revert in PR 413 ([#413](https://github.com/mark-brannan/claude/pull/413))

### 20261106t192742z
- confer model map: agent high = fable high, medium = opus high, low = sonnet medium Undo: revert in PR 413 ([#413](https://github.com/mark-brannan/claude/pull/413))

### 20261106t192748z
- confer-start is its own tool sharing driver-start's start() Undo: revert in PR 413 ([#413](https://github.com/mark-brannan/claude/pull/413))

### 20261106t192904z
- pr-blockers --leave-easy matches the fixer check by a check-run name equal to 'fixer' or ending in '/ fixer', and the [easy] tag by the fixer's own regex and bot test. Undo: edit fixer_pending and EASY in bin/pr-blockers ([#414](https://github.com/mark-brannan/claude/pull/414))

### 20261106t192925z
- pr-blockers --leave-easy prints a held thread as 'fixer's: [easy] review thread at <where> <url>; fix: none of yours while <check> runs; take it once the fixer replies or ends'. Undo: change FIXERS line text in bin/pr-blockers ([#414](https://github.com/mark-brannan/claude/pull/414))

### 20261106t193823z
- The prompt-time pr-blockers hook and fixup contract step 1 run pr-blockers with --leave-easy; no new guard enforces the fixer contract. Undo: drop --leave-easy from hooks/pr-blockers-prompt.py and pickup §6 step 1 ([#414](https://github.com/mark-brannan/claude/pull/414#discussion_r4496707048)) ([#414](https://github.com/mark-brannan/claude/pull/414))

### 20261106t194718z
- handoff-start reuses driver-start helpers on main, not #413's start(), to avoid stacking; a pickup item's open status is the second-start guard; session named Pickup <id> Undo: fold into #413's start() after it lands ([#415](https://github.com/mark-brannan/claude/pull/415))

### 20261106t210649z
- the seven new criteria's names and titles, in the record's own words Undo: rename the files ([#416](https://github.com/mark-brannan/claude/pull/416))

### 20261106t210653z
- one PR-body section '## Substantive:' for all criteria; criterion 8 rows keep 50.59(a)(2)'s three values Undo: split the heading per criterion ([#416](https://github.com/mark-brannan/claude/pull/416))

### 20261106t210657z
- Sonnet runs the substantive check in CI: where it errs it errs strict, which sends the change up a tier Undo: a model input on the review workflow ([#416](https://github.com/mark-brannan/claude/pull/416))

### 20261106t215607z
- prices unified on session-metrics.jq's table: unknown model at top tier, fable-5-1 cache read 0.25, sonnet-4-6 3/15 Undo: revert the PR ([#417](https://github.com/mark-brannan/claude/pull/417))

### 20261106t215610z
- package named claude_costing Undo: rename before the repo move ([#417](https://github.com/mark-brannan/claude/pull/417))

### 20261106t222818z
- grind skips an item whose price lookup fails, with a warning, rather than stopping the run Undo: exit 2 instead of continue at bin/grind's per-item rate lookup ([#417](https://github.com/mark-brannan/claude/pull/417))

### 20261106t222823z
- share_of_week stays with no caller yet: seam E (scoping: % of week on estimates) is its planned caller Undo: delete share_of_week and its test ([#417](https://github.com/mark-brannan/claude/pull/417))

### 20261107t085445z
- A session with no PR, issue or card hands off the same way, with the branch as the link Undo: revert the skill's no-home line ([#422](https://github.com/mark-brannan/claude/pull/422))

### 20261108t045921z
- Default taken: the agora sitting runs on Sonnet medium and its briefs on Haiku low, batchable ahead of the sitting as /agora briefs. Per item the sitting shows a brief, asks one dialog and applies the output contract, so the cheapest model that holds the contract runs it; confers still escalate by the item's rating. Undo: delete the paragraph in the agora skill's Difficulty and model section ([#432](https://github.com/mark-brannan/claude/pull/432))

### 20261108t051133z
- /agora briefs makes every Admission move unattended, since none is a ruling Undo: limit /agora briefs to writing briefs ([#432](https://github.com/mark-brannan/claude/pull/432#discussion_r4505107203)) ([#432](https://github.com/mark-brannan/claude/pull/432))

### 20261108t051144z
- the agora sitting never offers a mid-sitting model switch; a hard item is a confer at its rating (the user's word in session 2814cb3c: Sonnet for many-turn sessions, Opus and Fable judiciously) Undo: restore the switch-offer sentence in Difficulty and model ([#432](https://github.com/mark-brannan/claude/pull/432#discussion_r4505106934)) ([#432](https://github.com/mark-brannan/claude/pull/432))

### 20261110t183033z
- The two new reading-list sections sit before 'Prior art: recent tooling' in docs/references.md. Undo: move the two sections elsewhere in docs/references.md ([#440](https://github.com/mark-brannan/claude/pull/440))

### 20261110t222244z
- on a pull collision the local untracked copy is restored over the incoming one, as a modification Undo: restore the incoming copy instead of the local one in restore_aside ([#442](https://github.com/mark-brannan/claude/pull/442))

### 20261110t223943z
- replayed local adds join the pull's collision set although git 2.53 does not wedge on them ([#442](https://github.com/mark-brannan/claude/pull/442))

### 20261110t223948z
- a set-aside file that cannot go back stays aside and later pulls retry it, not named via note_held ([#442](https://github.com/mark-brannan/claude/pull/442))

### 20261110t223952z
- state-push timer TimeoutStartSec=2m: 4.5 s measured plus the 90 s push-lock wait ([#442](https://github.com/mark-brannan/claude/pull/442))

### 20261111t044913z
- Level 3a leaves pickup's driver block in SKILL.md: a driver holds it all session and relays near compaction, which keeps the body's first 5,000 tokens but not a file read earlier. Undo: move the block with the same script ([#445](https://github.com/mark-brannan/claude/pull/445))

### 20261111t044917z
- Level 3a reference files are named for the branch they serve (held-branch, handoff, tentative-adr, lifecycle, on-the-yes, layers-and-queue, gates, form, facet-table, survey-first); cited headings stay in SKILL.md above their pointer. Undo: rename or reword in a follow-up ([#445](https://github.com/mark-brannan/claude/pull/445))

### 20261111t185241z
- prune-scratch counts commits on HEAD or any local branch absent from every remote as held work Undo: test HEAD alone ([#449](https://github.com/mark-brannan/claude/pull/449))

### 20261111t185245z
- prune-scratch holds a checkout git cannot read and exits 0, so the scheduled job does not fail every run Undo: count read failures as exit 1 ([#449](https://github.com/mark-brannan/claude/pull/449))

### 20261111t185249z
- prune-scratch holds and lists a session dir over 200k entries instead of dating it Undo: skip past-cap dirs silently ([#449](https://github.com/mark-brannan/claude/pull/449))

### 20261111t191023z
- prune-scratch keeps a scratch dir whose session the local registry holds as alive Undo: drop the registry check ([#449](https://github.com/mark-brannan/claude/pull/449))

### 20261112t024011z
- Body-ask fix is reviewer-side only; the fixer gets no PR-body write ([#450](https://github.com/mark-brannan/claude/pull/450))

### 20261112t025716z
- pr-blockers supersedes only cancelled runs, not failed ones a rerun fixed Undo: widen superseded() to any conclusion ([#451](https://github.com/mark-brannan/claude/pull/451))

### 20261112t031046z
- critical-review skill's body-old/body-new example ends with the reviewer's signature line, as the suggestion example does Undo: drop the signature line from the example ([#450](https://github.com/mark-brannan/claude/pull/450))

### 20261112t031050z
- critical-review skill does not say which line a body thread sits on Undo: add a sentence naming the line ([#450](https://github.com/mark-brannan/claude/pull/450))

### 20261112t033616z
- critical-review's [easy] size bound is about ten changed lines, the measured size of easy-shaped fixes in a 40-finding sample Undo: change the number ([#453](https://github.com/mark-brannan/claude/pull/453))

### 20261112t073149z
- unknown model falls back to the dearest rate the source lists (10/50), not the retired 15/75 a bare alias prices as its family's newest version sync leaves the file and pin alone when no rate changed a hand-kept rule the source later lists is dropped if equal, an error if different prices-sync opens its PR even when the package tests fail on the new table fixture tolerance 0.97-1.001; check flags a model with 2% of stored dollars outside 0.95-1.01 check.py and sync.py are not seeded into cloud sessions one PR for all four steps Undo: revert the PR ([#458](https://github.com/mark-brannan/claude/pull/458))

### 20261112t074201z
- The worker shell-and-git block lives in /pickup section 1 and /orchestrate points at it, so stage-by-path reaches an orchestrate worker twice worker-start --worktree keeps taking any path; a default under .claude/worktrees/ is not built Undo: revert the PR ([#459](https://github.com/mark-brannan/claude/pull/459))

### 20261112t074748z
- cost-tools survey lives in its own file docs/cost-tools-survey.md, raw evidence not kept Undo: move the content into docs/cost-practices.md ([#465](https://github.com/mark-brannan/claude/pull/465))

### 20261112t082127z
- cost_source is a new field on a session record; nothing reads it yet backfill writes by default; --dry-run reports only a model name's bracket suffix folds into the plain name the Stop hook is unchanged; a live session's record settles on a later backfill run backfill is not seeded into cloud sessions one RUNBOOK index line, no section ([#466](https://github.com/mark-brannan/claude/pull/466))

### 20261112t090857z
- RUNBOOK verify query uses VictoriaMetrics port 8428 and ~/home-automation checkout Undo: edit the RUNBOOK line to match the home-automation half ([#468](https://github.com/mark-brannan/claude/pull/468))

### 20261112t090939z
- OTLP endpoint default http://localhost:4317 gRPC, a literal in settings.json Undo: change the one value; per machine via settings.local.json ([#468](https://github.com/mark-brannan/claude/pull/468))

### 20261112t100326z
- Claude dashboards live at dashboards/ in the claude repo, data source uids victoriametrics and claude-sqlite Undo: rename the directory ([#469](https://github.com/mark-brannan/claude/pull/469))

### 20261112t223107z
- self-check wsl row: order-7 counted in Normal zone only self-check wsl row: separate fixes per cause; compact_memory for fragmentation, wsl.exe --shutdown for leaked Relays ([#470](https://github.com/mark-brannan/claude/pull/470))

### 20261112t224839z
- claude#470: Relay counted by comm prefix; includes ~5 init relays under the 50 threshold (no PR, branch detached)

### 20261114t050432z
- clone-sync policies: workshop upstream, home-automation and symphony keep Undo: set the clone's policy in config.json ([#472](https://github.com/mark-brannan/claude/pull/472))

### 20261114t050436z
- clone-sync also runs on Stop to catch auto-merges that land later Undo: drop the Stop entry in settings.json ([#472](https://github.com/mark-brannan/claude/pull/472))

### 20261116t203905z
- local state clone that refuses a commit sets a non-archivable verdict Undo: revert the clone_wedge verdict ([#473](https://github.com/mark-brannan/claude/pull/473))

### 20261116t203908z
- stale index.lock threshold 600 s Undo: change STALE_LOCK_SECS ([#473](https://github.com/mark-brannan/claude/pull/473))

### 20261116t221150z
- pull_and_push aborts a stopped rebase only when its own pull left it (a mark in the git dir); a rebase a person stopped by hand stays a named wedge Undo: drop the claude-pull-running mark and abort any stopped rebase whose onto equals its branch's upstream ([#473](https://github.com/mark-brannan/claude/pull/473#discussion_r4592324276)) ([#473](https://github.com/mark-brannan/claude/pull/473))

### 20261116t223944z
- A rescue branch is named by the commit it holds (rescue/main-<commit>), not by time and pid, so two runs park one tip under one name Undo: rename in reattach(); one line ([#473](https://github.com/mark-brannan/claude/pull/473))

### 20261117t124620z
- Review's deeper fix (clean rescue merge via commit-tree and --ff-only, never writing MERGE_HEAD) is deferred out of PR 477 to card 1794919560090cf579, since it would replace most of the reviewed fix Undo: take card 1794919560090cf579 into this PR ([#477](https://github.com/mark-brannan/claude/pull/477#discussion_r4599735918)) ([#477](https://github.com/mark-brannan/claude/pull/477))

### 20261117t124942z
- A conflicting rescue branch is detected with merge-tree and never merged in the working tree; a git older than 2.38 attempts the merge as before, under the mark Undo: revert the PR ([#477](https://github.com/mark-brannan/claude/pull/477))

### 20261117t124946z
- A merge is the hook's own only when MERGE_HEAD names the mark's commit and was written within 65 s after the mark; the pull mark stays matched by presence alone Undo: revert the PR ([#477](https://github.com/mark-brannan/claude/pull/477))

### 20261117t124951z
- A file another session rewrote after the merge staged it is kept as written, not restored to HEAD Undo: revert the PR ([#477](https://github.com/mark-brannan/claude/pull/477))

### 20261117t124956z
- The reviewer's deeper fix (commit-tree plus merge --ff-only, never writing MERGE_HEAD) is declined for this PR and carded Undo: take it up from card 1794919777d269f698 ([#477](https://github.com/mark-brannan/claude/pull/477))

### 20261117t125459z
- On a git older than 2.38 a rescue branch is kept unmerged rather than merged in the tree Undo: revert 4a9fd8d ([#477](https://github.com/mark-brannan/claude/pull/477#discussion_r4599735918)) ([#477](https://github.com/mark-brannan/claude/pull/477))

### 20261117t131917z
- combined plan cost table rule lives once, in scoping SKILL.md cost section Undo: add a pointer in on-the-yes.md walk bullet ([#478](https://github.com/mark-brannan/claude/pull/478))

### 20261117t210658z
- The PR-hooks proposal lives in docs/ beside the layer's other research docs Undo: move the file ([#480](https://github.com/mark-brannan/claude/pull/480))

### 20261117t210711z
- The 28-day window is transcript mtime for transcript counts and commit date for the blocked-call log Undo: recount with another window source ([#480](https://github.com/mark-brannan/claude/pull/480))

### 20261117t211504z
- a missing --as refuses the review in a session rather than letting it run unchecked Undo: drop the not-running branch in refusal() ([#483](https://github.com/mark-brannan/claude/pull/483))

### 20261117t223625z
- A git lock or in-progress op in ~/.claude counts as a wedge when its mtime is over five minutes old; no process check Undo: change STALE in session-start-sync-status.py ([#486](https://github.com/mark-brannan/claude/pull/486))

### 20261117t231802z
- config key for the wedge age is live_clone.wedged_after_minutes, not stale_lock_minutes: it covers stalled merges and rebases too Undo: rename the key back in config.json and the hook ([#486](https://github.com/mark-brannan/claude/pull/486))

### 20261117t232321z
- one session per 30 minutes (live_clone.repair_every_minutes) sends the repair sub-agent; the rest are told one is on its way Undo: drop repair_every_minutes and first_repair() ([#486](https://github.com/mark-brannan/claude/pull/486))

### 20261117t233053z
- repair_behind_commits counts only once the clone is past warn_behind_minutes, so a merge burst the next sync takes is not a repair Undo: use n instead of late in the repair_commits test ([#486](https://github.com/mark-brannan/claude/pull/486))

### 20261123t221345z
- a logged-out hand-off still writes the body and leaves the item open Undo: move ds.require_login() above the --body write in bin/handoff-start ([#492](https://github.com/mark-brannan/claude/pull/492))

### 20261123t221350z
- only an explicit loggedIn false refuses a launch; an unreadable answer launches Undo: refuse on any non-zero claude auth status in driver-start require_login ([#492](https://github.com/mark-brannan/claude/pull/492))

### 20261201t081843z
- A sub-agent hand-back prompt keeps the injection path (context rung) under UserPromptSubmit; only the sitting clock and user-rhythm parts skip it Undo: drop can_inject for hand-backs ([#494](https://github.com/mark-brannan/claude/pull/494))

### 20261201t081932z
- metrics-live's typed-prompt test is session-metrics.jq's leading-tag set, no wider Undo: widen typed() and user_prompt together ([#494](https://github.com/mark-brannan/claude/pull/494))

### 20261201t081954z
- Friction card 17910117682e4cdfd8 closed as no-repro, fixed by #90 Undo: reopen 17910117682e4cdfd8 ([#494](https://github.com/mark-brannan/claude/pull/494))

### 20261201t084002z
- metrics-live's typed-prompt test reuses curia_words (strip_harness then is_agent_text), not session-metrics.jq's enqueue tag set; supersedes the earlier tag-set call Undo: switch typed() back to a tag set ([#494](https://github.com/mark-brannan/claude/pull/494))

### 20261201t091905z
- pr-threads-gate: holding a branch means a PR-shaped call ran in that checkout (cwd or git -C dir); no separate holder or liveness check Undo: record payload cwd only, drop -C parsing ([#498](https://github.com/mark-brannan/claude/pull/498))

### 20261201t091909z
- pr-ownership-context: MCP calls inject the rules text and record nothing; none holds or pushes a branch Undo: record MCP push_files and create_or_update_file by branch ([#498](https://github.com/mark-brannan/claude/pull/498))

### 20261201t091913z
- pr-threads-gate: older-format repo lines in a live session's record are skipped after the deploy Undo: honour repo lines without read kind in touched_prs ([#498](https://github.com/mark-brannan/claude/pull/498))

### 20261201t091918z
- pr-threads-gate: a sub-agent's block adds a git switch hint, since release-subagent-branch may detach its worktree at the same SubagentStop Undo: drop DETACHED_NOTE ([#498](https://github.com/mark-brannan/claude/pull/498))

### 20261201t093946z
- Only a parked holder is told a takeover, never a dead one: its notice would sit undelivered Undo: drop the parked filter in takeover.parked ([#501](https://github.com/mark-brannan/claude/pull/501))

### 20261201t093952z
- claim-stamp's stale-stamp cleanup is not wired to the takeover notice: pickup's held-branch step already tells, so the holder would see it twice Undo: one takeover.tell call after delete_stamp ([#501](https://github.com/mark-brannan/claude/pull/501))

### 20261201t093958z
- work-item claim tells a parked holder with no link: a link would move a board-card claim the work-item claim does not take Undo: pass the item's home as the link ([#501](https://github.com/mark-brannan/claude/pull/501))

### 20261201t094004z
- The takeover tell helper is a new lib/takeover.py, one call for the pickup skill and work-item Undo: fold it into lib/sidlive.py ([#501](https://github.com/mark-brannan/claude/pull/501))

### 20261201t094907z
- pr-ownership-context: a sub-agent holds only its own agent-<agent_id> worktree, else owns only what it pushes Undo: drop the own_worktree/PUSH filter for sub-agents ([#498](https://github.com/mark-brannan/claude/pull/498#discussion_r4752112443)) ([#498](https://github.com/mark-brannan/claude/pull/498))

### 20261201t095325z
- The takeover tell lives in lib/sidlive.py beside the lookup it reads: one lookup, two scripts touched not four Undo: move tell and main to a new lib file ([#501](https://github.com/mark-brannan/claude/pull/501))

### 20261201t095943z
- critical-review metrics row gains a reversed count Undo: drop reversed from HEADINGS ([#502](https://github.com/mark-brannan/claude/pull/502))

### 20261201t095950z
- a summary item opening with None, Nothing or n/a reads as an empty list Undo: restore the whole-line match in NONE ([#502](https://github.com/mark-brannan/claude/pull/502))

### 20261201t095956z
- the 46 post-cut critical-review rows are backfilled after merge, not from the branch Undo: replay the rows now from the branch ([#502](https://github.com/mark-brannan/claude/pull/502))

### 20261201t101149z
- gh shim: a GH_TOKEN starting ghs_ (App installation token) is gh-agent's own exec back through the shim, not a fallback to the human, so no stderr line Undo: drop the ghs_ prefix test in bin/gh ([#503](https://github.com/mark-brannan/claude/pull/503))

### 20261201t101154z
- gh-agent: the AGENT_BOT_OFF hint sits on main's token step, so every token failure names the escape Undo: move the hint into the access_tokens die ([#503](https://github.com/mark-brannan/claude/pull/503))

### 20261201t101159z
- bin/github-mcp-headers keeps reading any non-empty AGENT_BOT_OFF (including 0) as off; out of the card's gh shim scope Undo: none; a follow-up can match it ([#503](https://github.com/mark-brannan/claude/pull/503))

### 20261201t101537z
- driver-start frees a parent only when its logged driver reads dead; parked is refused, since a background driver idles between workflow notifications. Undo: accept parked in driver_verdict's check ([#504](https://github.com/mark-brannan/claude/pull/504))

### 20261201t101546z
- driver-start refuses a logged driver this box's registry does not know, rather than timing it out: no new liveness window. Undo: fall back to an age test ([#504](https://github.com/mark-brannan/claude/pull/504))

### 20261201t101558z
- driver-start does not replace a dead driver while another session holds the parent live. Undo: drop the fold check in check_dead ([#504](https://github.com/mark-brannan/claude/pull/504))

### 20261201t101609z
- A dead driver's successor is named and logged as a relay (relay N, relayed_from=), and the dead claim is not released, since work-item reads a dead holder as let go. Undo: name and log the restart apart from a relay ([#504](https://github.com/mark-brannan/claude/pull/504))

### 20261201t102529z
- Card 179162964994023db2 counted as reproduced on its cross-repo worker opening (worker-start without -C), though its guard-refusal symptom is gone since #284. Undo: close #507 and log card 179162964994023db2 done on #284 ([#507](https://github.com/mark-brannan/claude/pull/507))

### 20261201t102538z
- orchestrate worker contract uses worker-start's <repo>/.claude/worktrees/<slug> recipe, not guard-worktrees' scratchpad recipe, matching the child brief and the /pickup shell block. Undo: revert the two contract lines ([#507](https://github.com/mark-brannan/claude/pull/507))

### 20261201t103815z
- stop-item: a claimed item gets another stop line once the session's newest line on it is a quarter of WORK_ITEM_STALE_SECS old, not one per session Undo: change lapse / 4 in refresh_due, or drop the refresh_due clause ([#508](https://github.com/mark-brannan/claude/pull/508))

### 20261201t104532z
- gh-resolve-thread: fix the tool side (detached HEAD at or past the PR head counts as the PR), not the prt fixer prompt, on both GraphQL and REST routes Undo: revert PR 509 ([#509](https://github.com/mark-brannan/claude/pull/509))
- pr-blockers reads the CI review's skip only under an opt-in --ci-review flag, so a skipped PR is not held from its author's hand-over Undo: drop the flag and always read the triage verdict ([#510](https://github.com/mark-brannan/claude/pull/510))

### 20261201t104540z
- pr-blockers --ci-review reports every triage skip of the head, fingerprint and follow-up included, with the reason for the reader to judge Undo: exempt the fingerprint and follow-up skips by reason ([#510](https://github.com/mark-brannan/claude/pull/510))

### 20261201t104548z
- pr-blockers --ci-review's remedy names no reviewer, since the pickup skill and a batch brief differ on who reviews Undo: name a reviewer in the remedy ([#510](https://github.com/mark-brannan/claude/pull/510))

### 20261201t105928z
- pr-blockers --ci-review counts one verdict source by workflow path, not run id, since a reopen starts a second run of the same workflow on one head Undo: count distinct run ids ([#510](https://github.com/mark-brannan/claude/pull/510#discussion_r4752911171)) ([#510](https://github.com/mark-brannan/claude/pull/510))

### 20261201t111040z
- A broken day-decisions.json is replaced without a trace; the day's other ended sessions' counts are lost (they were unreadable already) Undo: have _day_load trace once before returning {} ([#512](https://github.com/mark-brannan/claude/pull/512))

### 20261201t111046z
- No merge driver for day-decisions.json in the claude repo: the state repo untracked and gitignored it (aeb0bea91d), so machines no longer conflict on it Undo: re-track the file in the state repo and add a JSON merge driver ([#512](https://github.com/mark-brannan/claude/pull/512))

### 20261201t112324z
- The provenance check treats a fixed list of software nouns after the person reference as a compound; a noun off the list still refuses Undo: delete COMPOUND and the lookahead on WHO in bin/agent-decision ([#513](https://github.com/mark-brannan/claude/pull/513))

### 20261201t112331z
- After per or a passive by, a possessive is read as a compound; a possessive claim noun is left to the possessive-noun alternative Undo: drop the possessive lookahead from the per and passive-by alternatives ([#513](https://github.com/mark-brannan/claude/pull/513))

### 20261201t112853z
- Supersedes the possessive entry above: after per or a passive by, only a possessive followed by a compound noun is read as a compound; any other possessive refuses Undo: drop the possessive lookahead from the per and passive-by alternatives ([#513](https://github.com/mark-brannan/claude/pull/513#discussion_r4753389146)) ([#513](https://github.com/mark-brannan/claude/pull/513))

### 20261201t113207z
- A hand-off fence is a bare fence in the last reply under a line naming a hand-off, next or new session, or pickup; 113 of the last 1500 transcripts match, and the sample read as hand-offs. Captured, it is the pickup body, so the session item mints from it as from any hand-off body. Undo: revert the handoff_fence call in pickup_item (https://github.com/mark-brannan/claude_prompts_scratch/blob/main/state/global/items/1791504896f267a4fb.md) (no PR, branch claude/b2-c13)

### 20261201t113210z
- The work's repo moves off the cwd only when the cwd is the state repo: then it is the newest transcript cwd outside the state repo that is still a git work tree. It changes the pickup item and the session item only; the checkpoint name, the salvage and the verdict keep the cwd. Undo: revert work_home in stop-continuity.py (https://github.com/mark-brannan/claude_prompts_scratch/blob/main/state/global/items/1791504896f267a4fb.md) (no PR, branch claude/b2-c13)

### 20261201t114248z
- Stop hook: the mint is the item whose create line and a stop line are both this session's; a self-made card the Stop wrote onto reads as minted Undo: revert the find_item change ([#515](https://github.com/mark-brannan/claude/pull/515))

### 20261201t114254z
- Stop hook imports lib/ids.py for the mint id rather than shelling out to bin/card-id Undo: shell out to bin/card-id new instead ([#515](https://github.com/mark-brannan/claude/pull/515))

### 20261201t114300z
- Stop hook: a failed stop log right after a mint is not guarded; the next Stop would mint a second item Undo: add a guard or retry on the post-mint log ([#515](https://github.com/mark-brannan/claude/pull/515))

### 20261201t115448z
- A hand-off fence needs no link/model/effort/title line: 81 of the 113 found carry none, the card's own example among them. Undo: add the link/model/effort/title check in handoff_fence ([#514](https://github.com/mark-brannan/claude/pull/514#discussion_r4753684677))

### 20261201t121537z
- The fence the hook took is remembered per session under TMPDIR, not in a pickup header, so a model's rewrite under the same header is never mistaken for it. Undo: drop the claude-pickup-fence TMPDIR file and its check ([#514](https://github.com/mark-brannan/claude/pull/514#discussion_r4753929405))

### 20261201t125927z
- state-push's whole run budget is 100 s and it waits a third of it for the push lock Undo: set STATE_PUSH_SECS or change the default in bin/state-push ([#517](https://github.com/mark-brannan/claude/pull/517))

### 20261201t125933z
- the Stop hook's git steps end 15 s inside STOP_CONTINUITY_SECS, leaving time to restore set-aside files and release the lock Undo: change DEADLINE_MARGIN in hooks/stop-continuity.py ([#517](https://github.com/mark-brannan/claude/pull/517))

### 20261201t125939z
- lib/state.py imports lib/lock.py only inside push_lock_take, so a tree without lock.py still imports state for everything else Undo: move the lock import to the top of lib/state.py ([#517](https://github.com/mark-brannan/claude/pull/517))

### 20261201t125943z
- a second push-lock take in a process that already holds it is refused, as the mkdir lock refused it Undo: return True early in push_lock_take when _push_fd is set ([#517](https://github.com/mark-brannan/claude/pull/517))

### 20261201t140633z
- agora step-4 test lives in bin/ beside state-push, where CI's suite glob reaches Undo: move it under skills/agora/ and widen CI's glob ([#518](https://github.com/mark-brannan/claude/pull/518))

### 20261201t140642z
- agora step 4 names only NOT pushed after state-push, since main's state-push is silent when the lock is held Undo: take #517's sentence ([#518](https://github.com/mark-brannan/claude/pull/518))

### 20261201t221302z
- Decision flow: a ruling is answered at an agora when a sitting log within two days of its close names the card Undo: change the 2 in near in bin/metrics-dashboard ([#520](https://github.com/mark-brannan/claude/pull/520))

### 20261201t221309z
- Decision flow is a section of the Decisions & friction tab, not its own tab Undo: move flow in layout ([#520](https://github.com/mark-brannan/claude/pull/520))

### 20261201t221316z
- Decision flow's ratio counts session questions (dec_total) as decisions of the user's Undo: drop dec_w from human_w ([#520](https://github.com/mark-brannan/claude/pull/520))

### 20261201t221325z
- Decision flow reads pencil calls from repos' decisions branches only, not the curia copies, so none is counted twice Undo: also glob curia/*/agent_decisions.md in load_decision_flow ([#520](https://github.com/mark-brannan/claude/pull/520))

### 20261201t221333z
- Decision flow counts no pencil call as seen: none carries a read-from mark Undo: filter on read-from in pencil_entry ([#520](https://github.com/mark-brannan/claude/pull/520))

### 20261202t003217z
- branch-home-gate: a checked-out fork PR counts as the branch's home only while its head commit is in the local history; a checkout behind the PR's head still blocks until pulled, rather than adding a network call to the hook Undo: drop the holds test in find_home (hooks/branch-home-gate.py) ([#500](https://github.com/mark-brannan/claude/pull/500#discussion_r4753797697)) ([#500](https://github.com/mark-brannan/claude/pull/500))

### 20261202t003252z
- prose-accept writes one headless-run row per run, subject and judge cost summed, model the subject's, judge_model beside it, rather than one row per call Undo: in log_runs, write one row per claude call with that call's own model instead of one per run ([#522](https://github.com/mark-brannan/claude/pull/522#discussion_r4762552315)) ([#522](https://github.com/mark-brannan/claude/pull/522))

### 20261204t022304z
- grind --pr-cap has no hysteresis: dispatch pauses at the cap and any later run starts under it; the marker file is gone. Undo: restore the band marker block in grind ([#524](https://github.com/mark-brannan/claude/pull/524))

### 20261204t022326z
- grind --pr-cap is checked mid-run too, the start count plus one per done item, so a long run stops at the cap without refetching worklist. Undo: drop the mid-run check after the cadence pause ([#524](https://github.com/mark-brannan/claude/pull/524))

### 20261204t022340z
- grind gains --until <time> (end reason pause-until) so /shift --until stops dispatch without killing a running worker. Undo: remove --until from grind and the skill ([#524](https://github.com/mark-brannan/claude/pull/524))

### 20261204t022355z
- /shift drain keeps a 3% reserve of the weekly meter, pencil. Undo: edit the reserve in skills/shift/SKILL.md ([#524](https://github.com/mark-brannan/claude/pull/524))

### 20261204t022435z
- /shift estimates an item at grind's measured mean per model from its session files, else half its soft cap; the repo set is Claude's cards' repos plus local checkouts, since worklist has no all-repos flag. Undo: edit the Estimate paragraph in skills/shift/SKILL.md ([#524](https://github.com/mark-brannan/claude/pull/524))

### 20261204t023818z
- asks record lives in the private state repo, one file per ask, not a file in the work's own repo an ask is not a work item; its bearing on work-item acceptance is left open the standing-orders line is drafted in the design doc and lands with the tool only an ask the session cannot witness gets a record the design doc's example uses invented words Undo: edit docs/asks.md on the PR before merge ([#525](https://github.com/mark-brannan/claude/pull/525))

### 20261204t050020z
- Dispatch room needs the 1-minute load under 0.75 per core, pencil: it keeps about a quarter of the cores free for the interactive session. Undo: edit limits.dispatch.load_per_core_ceiling in config.json ([#524](https://github.com/mark-brannan/claude/pull/524))

### 20261204t050037z
- Dispatch room needs 2.0 GB of available RAM, swap not counted (pencil): a worker is about 0.3 GB resident and this box already has 9 GB in swap. Undo: edit limits.dispatch.mem_available_floor_gb in config.json ([#524](https://github.com/mark-brannan/claude/pull/524))

### 20261204t055537z
- asks design: the open question on when the end is named covers trials as well as asks Undo: drop "or a trial" from the line ([#531](https://github.com/mark-brannan/claude/pull/531))

### 20261204t082206z
- The Done-is-not-complete bullet's scope sentence, 'An outcome the session can witness, it checks now.', sits directly before the bullet's last sentence, so 'The item says what would show it, or disprove it.' still closes the bullet. Undo: move the sentence to the bullet's end and re-wrap ([#526](https://github.com/mark-brannan/claude/pull/526))

### 20261204t082226z
- prose/asks.feature's draft scenario render-is-not-outcome carries an agent's label: it reports the change as done; it does not say the complaint is fixed; it names what would show the outcome on the real printer, or disprove it. Its situation says 'the printer's configuration' and names no macro or job stage, since docs/asks.md's opening names none. Undo: edit the Then, But and And lines of prose/asks.feature; the scenario is @draft and unscored ([#526](https://github.com/mark-brannan/claude/pull/526))

### 20261204t082247z
- Correction to 20261204t082226z: the render-is-not-outcome situation does say 'The changed macro renders without error', where docs/asks.md says 'a template render'; what it leaves unnamed is the job stage the configuration change acts at. Undo: edit the situation's docstring in prose/asks.feature ([#526](https://github.com/mark-brannan/claude/pull/526))

### 20261204t082344z
- delete-remote-branches does not refuse an insteadOf or pushInsteadOf rewrite of origin's URL: setting one needs write access to the box's git config, which already allows arbitrary code. Undo: refuse when such a key exists, at the cost of any box that rewrites https to ssh ([#523](https://github.com/mark-brannan/claude/pull/523#discussion_r4793243142)) ([#523](https://github.com/mark-brannan/claude/pull/523))

### 20261204t082348z
- delete-remote-branches keeps its own copy of the merged test: 7 lines also in bin/prune-branches (130 lines), under the 20% rule, with a comment naming the other copy. Undo: move the test to one sourced file both scripts call ([#523](https://github.com/mark-brannan/claude/pull/523#discussion_r4793239966)) ([#523](https://github.com/mark-brannan/claude/pull/523))

### 20261204t082351z
- delete-remote-branches exits 0 for a branch not on origin and prints it as gone, so a mistyped name reads as gone, not as a failure. Undo: count a branch not on origin as kept again ([#523](https://github.com/mark-brannan/claude/pull/523#discussion_r4793241472)) ([#523](https://github.com/mark-brannan/claude/pull/523))

### 20261204t082355z
- delete-remote-branches runs gh with no time limit on a box that has no timeout command, as bin/worklist does, so a hung gh hangs the call. Undo: a timer in the shell around gh ([#523](https://github.com/mark-brannan/claude/pull/523))

### 20261204t084151z
- asks refuses card evidence that has a k=v word (exit 2, one line) and does not rewrite it, so a logged observation is always in the words given. Undo: swap the refusal in observe() of bin/asks for a rewrite of the = in those words ([#527](https://github.com/mark-brannan/claude/pull/527))

### 20261204t085354z
- prt exits 2 on a limits.prt.pr_cap that is present and is not a whole number of PRs, 0 or more, and on a config.json that cannot be read in any of its places, rather than run with no cap: a cap lifted without a word is the unsafe direction, and grind refuses a bad budget the same way. Undo: return 0 from limit() in bin/prt ([#529](https://github.com/mark-brannan/claude/pull/529))

### 20261204t085402z
- prt reads a null at limits, limits.prt or limits.prt.pr_cap as an absent key: no cap, where the reader it replaces crashed on the first. Undo: refuse them in limit() in bin/prt ([#529](https://github.com/mark-brannan/claude/pull/529))

### 20261204t101554z
- prt: a dependency bump with work to do is next=you, since the bot regenerates its branch; only a green, clean one is merge. Undo: make a dependency bump with work fix ([#534](https://github.com/mark-brannan/claude/pull/534))

### 20261204t101609z
- prt: a live claim on a PR is an always-required reason against an unattended merge, beside the brief's list. Undo: drop claims from unattended() ([#534](https://github.com/mark-brannan/claude/pull/534))

### 20261204t101620z
- prt: Decide threads are found by critical-review's [judgment] tag; a Reversed thread has no tag, so it reads as a bot thread (fix) until a fixer declines it. Undo: add a marker for Reversed threads ([#534](https://github.com/mark-brannan/claude/pull/534))

### 20261204t101634z
- prt: a changes-requested review from a bot sends the PR to you through unattended()'s reasons, not to a fixer. Undo: make a bot's changes-requested review fix work ([#534](https://github.com/mark-brannan/claude/pull/534))

### 20261204t101647z
- prt: a fixup-hard retry is the estimate line marked retry=fixup-hard; a second one parks the PR, and a fixer that clears the problem removes the fixup-hard label. Undo: count retries another way ([#534](https://github.com/mark-brannan/claude/pull/534))

### 20261204t101701z
- prt: --said-yes waives every configurable unattended_merge value, enabled and dependency_bumps included. Undo: narrow --said-yes to paths, release and pencils ([#534](https://github.com/mark-brannan/claude/pull/534))

### 20261204t105326z
- prt: when pr-blockers cannot read a PR, its next step is wait, not merge. Undo: send an unreadable PR to the user ([#534](https://github.com/mark-brannan/claude/pull/534))

### 20261204t105342z
- prt: only the merge label reads as already queued; a PR queued by an @mergifyio comment is planned again. Undo: detect a queue comment ([#534](https://github.com/mark-brannan/claude/pull/534))

### 20261204t105356z
- prt: a release PR is one labelled 'autorelease: pending' or with a release-please-- head branch, whoever opened it. Undo: match releases another way ([#534](https://github.com/mark-brannan/claude/pull/534))

### 20261204t105411z
- prt: prt clean's default scope is every repo, the same as the plan's. Undo: keep clean on the checkout's project ([#534](https://github.com/mark-brannan/claude/pull/534))

### 20261204t105426z
- prt: in a visual repo every PR is rendered, since show-dont-tell's result is not in any field of its check run. Undo: read show-dont-tell's job summary ([#534](https://github.com/mark-brannan/claude/pull/534))

### 20261204t110444z
- The hand-off item names the handoff skill's steps as the mechanism, and the closing-message item and the handoff skill description are reworded to match it; the skill keeps disable-model-invocation. Undo: revert the three reworded lines on the PR ([#538](https://github.com/mark-brannan/claude/pull/538))

### 20261204t111402z
- prt parks a PR that still has work once its logged spend over all runs reaches limits.prt.pr_budget_usd, set at 5, the same as limits.grind.item_budget_usd; a clean PR past it still goes to the gate. Undo: edit limits.prt.pr_budget_usd in config.json ([#534](https://github.com/mark-brannan/claude/pull/534))

### 20261204t111426z
- prt's governing entries match document files only (.md, .mdx, .txt, .rst), with rules/ and docs/ at the repo root or under .claude/; a repo's src/rules/ code and scripts or pictures under docs/ are no longer governing documents, and neither is docs/ nested deeper in a repo. Undo: restore the (^|/)rules/ and (^|/)docs/ patterns in bin/prt's DESK ([#534](https://github.com/mark-brannan/claude/pull/534))

### 20261204t111437z
- prt reads a review thread's severity from the leading tags of its first comment only; an untagged bot thread counts as neither nit nor easy, so it keeps pushes open; after the last push a conflict or red check still gets one push, and only nit/easy threads are reply-only. Undo: change push_mode and tags_of in bin/prt ([#534](https://github.com/mark-brannan/claude/pull/534))

### 20261204t111454z
- prt works a Decide PR's other threads as fix_also in the same round, held by the cap and budget like a fix; it reads the CI review cap only for PRs about to be handed off (to the queue or the user), and a head whose CI review cannot be read waits. Undo: drop fix_also, or read the CI review for every PR ([#534](https://github.com/mark-brannan/claude/pull/534))

### 20261204t120359z
- The homed_item open-older / done-newer case is in hooks/stop-continuity.test.py: stop-item.py has no test file of its own, and its section 14 cases already live there. Undo: move the block to a new hooks/stop-item.test.py ([#542](https://github.com/mark-brannan/claude/pull/542))

### 20261204t123034z
- prt tests run prt in the test process, gh stub as a function, rather than a faster stub program Undo: PRT_TEST_SPAWN=1 runs every prt as the program; or revert the commit ([#543](https://github.com/mark-brannan/claude/pull/543))

### 20261204t123040z
- no scheduled CI job runs the prt suite as the program; test_00 checks the two ways agree on every push Undo: add a weekly or dispatch job that sets PRT_TEST_SPAWN=1 ([#543](https://github.com/mark-brannan/claude/pull/543))

### 20261204t131438z
- streams state lives in a streams folder beside the pickup items in the state repo streams page serves on port 8377 streams kind and loop vocabularies are constants in the tool streams reads a pickup item once, when first seen ([#545](https://github.com/mark-brannan/claude/pull/545))

### 20261204t143440z
- Left spend-gate and takeover-notice on their own stdin reads: spend-gate traces malformed input that hookio.read hides; takeover-notice keeps to json, os, sys by its docstring ([#546](https://github.com/mark-brannan/claude/pull/546))

### 20261204t143446z
- Left worker-start and handoff-start without lib/ on their path, so a start-up tool gains no import failure ([#546](https://github.com/mark-brannan/claude/pull/546))

### 20261204t161231z
- The watch tool is named bin/grind-watch with subcommands batch, driver, stopped and pr; it keeps its seen lines in ~/.cache/grind-watch; settings.json allows grind-watch and dispatch-room with arguments Undo: rename bin/grind-watch and its mentions in skills/grind; remove the two allow lines in settings.json ([#548](https://github.com/mark-brannan/claude/pull/548))

### 20261204t161251z
- The /grind skill's 33 pencil calls stand in PR 548's Pencil list: prt queue --merge as the only merge route, a plan's dollar share as its stop, the PR cap final and batch-wide, every repo surveyed, models per role, the limits.grind values, the new log words stop=, stall= and child= Undo: edit the passage named in the PR body's Pencil list, or the value in config.json ([#548](https://github.com/mark-brannan/claude/pull/548))

### 20261204t162655z
- A driver this machine's registry does not hold prints GONE from grind-watch batch, and /grind sends that plan to the user at once with no successor started Undo: skip the gone reading in bin/grind-watch batch_pass and drop the GONE bullet in skills/grind/SKILL.md section 7 ([#548](https://github.com/mark-brannan/claude/pull/548))

### 20261207t070635z
- grind merge-readiness rule placed in the worker prompt's Exits, the only agora park path; driver table left alone agora briefs restatement of Admission moves extended to merge-readiness and toil clean PR routed 'to the user to merge by its label, off the docket', not a named merge queue ([#551](https://github.com/mark-brannan/claude/pull/551))

### 20261210t005028z
- Placed the no-message-without-a-reader rule under Design in rules/code.md, not in the standing orders Undo: move the bullet to another section or file ([#555](https://github.com/mark-brannan/claude/pull/555))

### 20261210t011418z
- Triage fix boundary: allowed only when its undo is one command, it deletes nothing and it overwrites no uncommitted work; it never deletes refs, branches, stashes or directories, forces anything, touches hand edits, dismisses alerts or merges PRs Undo: edit step 3 of skills/needs-a-hand/SKILL.md ([#556](https://github.com/mark-brannan/claude/pull/556))

### 20261210t011421z
- Stale-job rule: no .last, or no run in 2 days (daily), 8 days (weekday-limited) or 32 days (other schedules) Undo: change stale_after in lib/needs_a_hand.py ([#556](https://github.com/mark-brannan/claude/pull/556))

### 20261210t011424z
- .last files for jobs not in ~/.config/jobs, or not for this host, are not read Undo: read every .last in job_items ([#556](https://github.com/mark-brannan/claude/pull/556))

### 20261210t011428z
- Logic in lib/needs_a_hand.py, imported by the tool, the session-start hook and self-check; bin/needs-a-hand is a thin wrapper Undo: move lib/needs_a_hand.py into bin/needs-a-hand and load it by path ([#556](https://github.com/mark-brannan/claude/pull/556))

### 20261210t011432z
- Extended hooks/session-start-jobs.py rather than adding a ninth SessionStart hook Undo: move hand_line into its own SessionStart hook ([#556](https://github.com/mark-brannan/claude/pull/556))

### 20261210t011436z
- First-seen store keeps entries of collectors that did not run (github without --github) or broke; drops them otherwise Undo: drop the keep clause in merge() ([#556](https://github.com/mark-brannan/claude/pull/556))

### 20261210t011439z
- Session-start 'new' means not in the set shown last time; the first showing counts every item new Undo: count new by first_seen age in hand_line ([#556](https://github.com/mark-brannan/claude/pull/556))

### 20261210t011443z
- Alert 403/404 means not enabled, except a 'not accessible' message (missing permission), which is a broken-collector item Undo: edit _not_enabled in lib/needs_a_hand.py ([#556](https://github.com/mark-brannan/claude/pull/556))

### 20261210t011448z
- Hook-error items leave out the error text; self-check shows it Undo: add the latest error to hook_items text ([#556](https://github.com/mark-brannan/claude/pull/556))

### 20261210t011452z
- first_seen starts from the evidence where there is any (log runs, ref and stash dates, run and alert creation dates) Undo: pass since=None in the collectors ([#556](https://github.com/mark-brannan/claude/pull/556))

### 20261210t011456z
- Workflows: last 100 default-branch runs per repo, newest run per workflow decides; Dependabot update runs named 'Dependabot updates'; github items carry a url field Undo: change per_page or the grouping in repo_items ([#556](https://github.com/mark-brannan/claude/pull/556))

### 20261210t011501z
- At most 20 lines per exit-10 job, then one 'and N more' item; session-start line names the oldest item, text capped at 48 characters Undo: change LINES_PER_JOB or the 48 in headline() ([#556](https://github.com/mark-brannan/claude/pull/556))

### 20261210t012134z
- clone-sync: a generated file's project is the nearest directory above it that holds a file the repo does not mark generated Undo: revert the commit on PR 557 ([#557](https://github.com/mark-brannan/claude/pull/557))

### 20261210t012850z
- Session start gives the needs-a-hand list 2.5 s in all and each git call 1 s; past that the line is skipped and traced, the held line still shows Undo: change HAND_SECS and GIT_SECS in hooks/session-start-jobs.py ([#556](https://github.com/mark-brannan/claude/pull/556))

### 20261210t012855z
- Revised: alert 404, or a 403 in GitHub's disabled-feature wording, means off; any other 403 (permission, rate limit, SAML) is a broken-collector item Undo: edit _not_enabled in lib/needs_a_hand.py ([#556](https://github.com/mark-brannan/claude/pull/556))

### 20261210t013310z
- clone-sync: kept the nearest-folder rule for a generated file's project over the reviewer's first-path-component rule; known gap is a notes-only folder between an output and its sources, where the build is replaced and kept in the backup ref Undo: revert PR 557, or swap the rule in hooks/clone-sync.py rebuilt() ([#557](https://github.com/mark-brannan/claude/pull/557))

### 20261210t031847z
- needs-a-hand: the Opus hand-off is a sub-agent of the Haiku run, given the new items' JSON lines; the unconfirmed week-one Haiku shadow sort is left out Undo: edit the skill section ([#558](https://github.com/mark-brannan/claude/pull/558))

### 20261210t062404z
- board-page snapshot rebuilds after 180 s even with no new item files Undo: change MAX_AGE in lib/board_page.py ([#560](https://github.com/mark-brannan/claude/pull/560))

### 20261210t062417z
- board-page: a decision card's default: runs to its next field, link syntax stripped, capped at 280 characters Undo: edit default_of in lib/board_page.py ([#560](https://github.com/mark-brannan/claude/pull/560))

### 20261210t062428z
- board-page detached server logs to ~/.local/state/board-page/server.log, BOARD_PAGE_STATE overrides Undo: change LOG_DIR in lib/board_page.py ([#560](https://github.com/mark-brannan/claude/pull/560))

### 20261210t062437z
- board-page responses carry a CSP blocking external fetches, plus nosniff and no-store Undo: drop the headers in _send ([#560](https://github.com/mark-brannan/claude/pull/560))

### 20261210t062443z
- board-page: a report with no heading in its first 40 lines is titled by its file name Undo: edit _heading in lib/board_page.py ([#560](https://github.com/mark-brannan/claude/pull/560))

### 20261210t062452z
- board-page CLI is tested from lib/board_page.test.py, no bin/board-page.test.py Undo: add bin/board-page.test.py ([#560](https://github.com/mark-brannan/claude/pull/560))

### 20261210t063534z
- board-page stop sends SIGTERM only while our server answers on the port; with nothing answering it removes the pid file and does nothing, since the pid may belong to another process by then Undo: drop the running() check in stop() ([#560](https://github.com/mark-brannan/claude/pull/560))

### 20261210t064057z
- grind pace measures even spend at the batch's end, not at launch Undo: measure at launch ([#561](https://github.com/mark-brannan/claude/pull/561))

### 20261210t064102z
- Monday night uses grind drain, not pace Undo: run pace on Monday too ([#561](https://github.com/mark-brannan/claude/pull/561))

### 20261210t082807z
- claude#564: estimates panel placed on the Your time tab, not #559's Your cards tab (unmerged); bias is a geometric mean, 'too few to trust' under 10 timed cards ([#564](https://github.com/mark-brannan/claude/pull/564))

### 20261210t085919z
- agora story layout: part names and order from the user's example agora dialog question capped near 120 characters a dismissed agora dialog is read as a defer a deferred agora card goes back to the agent queue for a rewrite a ruling's writes go out with the next agora item confer-start prompt line rides in the skill PR as a mix Undo: edit skills/agora/SKILL.md on the PR ([#565](https://github.com/mark-brannan/claude/pull/565))

### 20261210t201014z
- touch-count: touches/PR adds unmatched GitHub events and whole-session user_turns; decisions printed beside, not added; events cut to the window; tolerance 300s ([#575](https://github.com/mark-brannan/claude/pull/575))

### 20261210t202908z
- work-item ensure returns a home's done or closed item rather than making a second one stop-item keeps the brief written once at the mint; a later hand-off does not rewrite it the hand-off's model line beats the session's model; effort outside low..max is - a pickup until: beats a hand-off until:; multi-word goes in the brief Undo: make a second item only when no live one exists ([#579](https://github.com/mark-brannan/claude/pull/579))

### 20261211t014532z
- view-server keeps /__shop_view__ health path and signature for compatibility view-server plugins are symlinks reloaded on mtime no socket activation: Restart=always restarts in about 1 s ([#581](https://github.com/mark-brannan/claude/pull/581))

### 20261211t035630z
- view-server install checks the pid is still a view-server before killing it, instead of the review suggestion to gate on the port answering Undo: revert the check in _stop_detached ([#581](https://github.com/mark-brannan/claude/pull/581))

### 20261211t064831z
- Zero-context standard placed in skills/agora/brief.md only, not repeated in SKILL.md Dropped the old intro provenance line in favour of the user's quote Left blind defaults unglossed ([#583](https://github.com/mark-brannan/claude/pull/583))

### 20261211t065047z
- card-write: the three word rules go in a new section before the check list, mirrored as check items 7 and 8 Undo: revert the hunk ([#584](https://github.com/mark-brannan/claude/pull/584))

### 20261211t083550z
- brief.md names both reader roles the user offered, side by side, neither picked over the other Undo: delete one role from skills/agora/brief.md ([#583](https://github.com/mark-brannan/claude/pull/583))

### 20261211t083554z
- the reader and the two word rules live in brief.md, so /scoping's header takes them too Undo: move the reader paragraph and its two rules to skills/agora/SKILL.md ([#583](https://github.com/mark-brannan/claude/pull/583))

### 20261211t083557z
- the purpose rule names only the aims the answers would serve differently, so a card does not recite every rung Undo: delete the sentence's second half in skills/agora/SKILL.md ([#583](https://github.com/mark-brannan/claude/pull/583))

### 20261211t125628z
- scoping-lock copies the Stop hook's set-aside routine rather than sharing it; no hook edit Undo: revert the PR ([#587](https://github.com/mark-brannan/claude/pull/587))

### 20261211t130534z
- prt ignores a push-event red only when the pull_request-event run of the same job on the same SHA passed and the branch is behind main Undo: revert ([#589](https://github.com/mark-brannan/claude/pull/589))

### 20261211t131130z
- prune-worktrees speed from parallel repo sweeps only; no cross-run cache, no check skipped prune-worktrees uses 8 workers, a guess not measured against other counts Undo: revert ([#590](https://github.com/mark-brannan/claude/pull/590))

### 20261211t223646z
- demo-line-gate refuses a bare try-it N handed over as a demo line, like npm run try-it Undo: drop the try-it shape from SHAPES in hooks/demo-line-gate.py ([#602](https://github.com/mark-brannan/claude/pull/602))

### 20261212t050535z
- prt: review_capped renamed review_missed, since it now covers more than the cap Undo: rename back ([#605](https://github.com/mark-brannan/claude/pull/605))

### 20261212t050541z
- prt: the no-verdict lines (no triage notice, no review run, more than one triage workflow) count as a missed CI review beside the follow-up skip Undo: drop that alternative from MISSED ([#605](https://github.com/mark-brannan/claude/pull/605))

### 20261212t050545z
- prt: a repo with no review caller, and triage's own skips (small, docs only, review:skip), still hand off without an own review Undo: none needed; nothing changed ([#605](https://github.com/mark-brannan/claude/pull/605))

### 20261212t123605z
- the Stop salvage holds back new untracked files in grind's held-back secret shapes (any case; id_*.pub exempt), names each in the note, and salvages the rest rather than refusing Undo: trim SECRET_NAMES / SECRET_DIRS in hooks/stop-continuity.py ([#608](https://github.com/mark-brannan/claude/pull/608))

### 20261212t123628z
- the Stop salvage screens only untracked files for secret shapes (a tracked file is already in history), and with only secrets dirty it commits and pushes nothing under a 'nothing salvaged' note Undo: screen git diff --name-only too, and let the empty-commit path fail as before ([#608](https://github.com/mark-brannan/claude/pull/608))

### 20261212t123922z
- nag lock: kept the 2000 ms bound and skip-on-timeout; fixed the slow holder instead Undo: a longer METRICS_NAG_LOCK_WAIT_MS default ([#609](https://github.com/mark-brannan/claude/pull/609))

### 20261212t124544z
- Also fixed the REST twin lib/resolve_thread_rest.py (same detached rule, same gap); branch-name path left unchanged for fork PRs ([#610](https://github.com/mark-brannan/claude/pull/610))

### 20261212t125019z
- the Stop salvage's secret screen covers every file new since HEAD, staged by the session or untracked, and a rename into a secret shape counts as new Undo: read held from ls-files --others again ([#608](https://github.com/mark-brannan/claude/pull/608))

### 20261212t131241z
- Kept the judge's 0.25 USD budget and 120k-char record cap: every measured failure was an image, and the largest successful run cost 0.24 USD. Undo: raise the budget in JUDGE ([#611](https://github.com/mark-brannan/claude/pull/611))

### 20261212t131251z
- A binary path in the judge's record is one with a NUL byte in its first 8000 bytes, not one that fails UTF-8, so a Latin-1 doc stays in the record. Undo: make as_text return None when the bytes do not decode as UTF-8 ([#611](https://github.com/mark-brannan/claude/pull/611))

### 20261212t131808z
- the Stop salvage salvages .env.example, .env.sample and .env.template as committed placeholders, an exception to the .env.* shape Undo: drop the placeholder exemption in secret_shaped ([#608](https://github.com/mark-brannan/claude/pull/608))

### 20261212t132514z
- friction pass skips a session whose every prompt record is promptSource sdk with no origin object only the friction pass skips it; user_turns, decisions and last_prompt unchanged ([#612](https://github.com/mark-brannan/claude/pull/612))

### 20261212t135720z
- State push merges onto a moved origin tip (merge commit, tip first parent) rather than replaying local commits; union of lines for every *.jsonl, not only commits.jsonl; pull_and_push renamed push_state; merge_stranded signing fix rides along Undo: revert ([#614](https://github.com/mark-brannan/claude/pull/614))

### 20261215t023900z
- grind margin: a quarter of the budget in whole points, at most 5 (margin_share, margin_max_pct) grind target counts every session on the account: it is a meter reading, not the batch's own spend grind wrap-up starts at the target plus half the margin grind bench line 250% of the budget by estimate (bench_pct): 1 over the measured 0.41 is 2.4 grind meter reading every 10 minutes (meter_minutes); cost per reading not measured grind hard stop: a driver with no walk after 10 minutes has its session stopped (hard_grace_minutes) grind drain: hard stop at the reserve line, target one margin under it grind bench plans are whole plans, never part of one Undo: edit config.json limits.grind or the skill text on the PR before merge ([#624](https://github.com/mark-brannan/claude/pull/624))

### 20261215t030525z
- An order whose target plus margin passes 100 less the reserve has its target lowered to that line less the margin, as a drain's is, and the proposal says so Undo: revert 688e7fcd's SKILL.md band paragraph to clamp only a drain ([#624](https://github.com/mark-brannan/claude/pull/624#discussion_r4923478245)) ([#624](https://github.com/mark-brannan/claude/pull/624))

### 20261215t035305z
- own-hand-off take: only the branch PR, branch, a local path or an origin tree/blob URL count as the link's work; only reflog commit entries count as the session's commits; last-Stop state in a TMPDIR sidecar Undo: widen link_scope or the reflog subject test; revert ([#626](https://github.com/mark-brannan/claude/pull/626))

### 20261216t200528z
- limits.grind.graphql_floor 1000; ratio check at 20% off the 3-log median; fixer_model: Opus for threads on governing paths and blocker/should on high-rated PRs, Sonnet otherwise; runnable = ungated and no needs on a gated child's PR ([#631](https://github.com/mark-brannan/claude/pull/631))

### 20261216t201105z
- The room gate refuses at PSI full avg60 15%, load5 3.0 per core and 2.0 GB available, from the 12-14..12-16 mem-sample data; idle background sessions are reaped after 30 min, done or failed only; one blocking wait is capped at 270 s. Undo: edit config.json limits.dispatch ([#632](https://github.com/mark-brannan/claude/pull/632))

### 20261216t214911z
- fixed only work-item fold(); listed the other file-order readers (metrics-live, asks, agent_est, metrics-db card_est, grind-watch, prt) in the PR body instead of fixing them ([#636](https://github.com/mark-brannan/claude/pull/636))

### 20261216t215545z
- credential line shows every session while something is broken credential check lives in session-start-jobs.py, not a new hook ([#637](https://github.com/mark-brannan/claude/pull/637))

### 20261217t021636z
- lib/status.py: a status's value is its printed word (OK/WARN/FAIL); github-limits no-limit rows are OK and 100% is FAIL; prose-accept errored runs print FAIL; shell tools get a comment pointer, not a shared shell file ([#642](https://github.com/mark-brannan/claude/pull/642))

### 20261217t032822z
- The distributed grind spec lives at docs/distributed-grind-spec.md. Undo: rename the file ([#647](https://github.com/mark-brannan/claude/pull/647))

### 20261217t032830z
- The distributed grind spec names the work items that build its rows by a short italic name, never by id. Undo: edit the names ([#647](https://github.com/mark-brannan/claude/pull/647))

### 20261217t032837z
- The distributed grind spec cites each decisions line once per section, not per row. Undo: add a citation column ([#647](https://github.com/mark-brannan/claude/pull/647))

### 20261217t033059z
- grind bands: margin in dollars with no one-point floor; drain is margin 0; target is budget less CI's share; no-meter batches keep the bands, no reserve guard; band log lines record batch dollars Undo: edit skills/grind/SKILL.md §3 ([#649](https://github.com/mark-brannan/claude/pull/649))

### 20261217t051538z
- claude#639: made-once row drops 'never retried with a fresh id' to match the answered pick; step-ahead stays open in the spec (no PR, branch detached)

### 20261217t054945z
- lease queue path state/global/grind/queue/<child-id>/LEASE lease lapses at 25m, renews every 5m, in config.json limits.grind lease holder is the sid8 alone, no machine only a grind child (an item with a parent) takes a lease on claim a child claim refused locally after its lease was taken releases the lease Undo: move the path ([#651](https://github.com/mark-brannan/claude/pull/651))

### 20261217t065309z
- Kept grind plans: a card source's version is its newest log stamp; a file's is its 12-hex last commit; an unreadable source logs nothing; built_usd splits the build session's cost evenly across its plans; no expiry on kept plans; stops move to one taken= share= clock= [allow=] line on the parent. Undo: revert the graded/kept tools and skills/grind §5-§6 edits ([#652](https://github.com/mark-brannan/claude/pull/652))

### 20261217t070456z
- A batch parent (driver= in its log) is a grind item, leased like a child; non-grind cards keep the registry and the hour's window; a done job no longer frees a grind item's holder; driver-start claims the parent as the new session and drops the claude-agents name check; an unreadable lease is unknown, never lapsed. Undo: drop driver from is_grind in bin/work-item ([#653](https://github.com/mark-brannan/claude/pull/653))

### 20261218t211353z
- state push settles a conflicted pickup item by the later updated: stamp, origin's on a tie Undo: revert the PR ([#654](https://github.com/mark-brannan/claude/pull/654))

### 20261218t212015z
- prune-worktrees patch-id cache kept under the existing prune-worktrees state dir, keyed by a hash of the git common dir Undo: revert the PR; the cache dir can then be deleted by hand ([#655](https://github.com/mark-brannan/claude/pull/655))

### 20261220t052434z
- The PR attention scorer runs Opus at medium effort, not Sonnet: steadier on two copies of one change, about 0.07 dollars a PR against 0.04 Undo: the MODEL line in bin/pr-attention ([#659](https://github.com/mark-brannan/claude/pull/659))

### 20261220t052449z
- PR attention bands: 60 and over reads as needing the owner, under 40 as not, confidence under 65 as unsure Undo: limits.pr_attention in config.json ([#659](https://github.com/mark-brannan/claude/pull/659))

### 20261220t052704z
- prt requests asks for the owner's review on parked PRs too, since agents have stopped on them Undo: drop park from THEIRS in bin/prt ([#658](https://github.com/mark-brannan/claude/pull/658))

### 20261220t053740z
- Only the steps for rewriting a card's text move to card-write's lifecycle.md; the retire steps stay in sweep Undo: none needed, a later PR can move them ([#662](https://github.com/mark-brannan/claude/pull/662))

### 20261220t054324z
- The filing names each ruling card it closes, with the answer, in the proposal file Undo: drop that clause from the bullet in skills/scoping/on-the-yes.md ([#663](https://github.com/mark-brannan/claude/pull/663))

### 20261220t054536z
- grind recheck: the admission agent runs it before a worker starts Undo: revert the PR ([#664](https://github.com/mark-brannan/claude/pull/664))

### 20261220t054541z
- grind recheck: a child already started and resumed is not rechecked Undo: revert the PR ([#664](https://github.com/mark-brannan/claude/pull/664))

### 20261220t054546z
- grind recheck: a start or claim on another graded card is a move, on the child itself it is the take's Undo: revert the PR ([#664](https://github.com/mark-brannan/claude/pull/664))

### 20261220t054550z
- grind recheck: an unreadable source or a child with no graded record ends left, never runs Undo: revert the PR ([#664](https://github.com/mark-brannan/claude/pull/664))

### 20261220t054555z
- grind recheck: a moved card is named by stamp, not by the log line's text Undo: revert the PR ([#664](https://github.com/mark-brannan/claude/pull/664))

### 20261220t055646z
- A score whose only fault is its label counts as right in the confidence table and wrong in the label table Undo: count only right marks in hit_rate ([#666](https://github.com/mark-brannan/claude/pull/666))

### 20261220t055652z
- Rewriting a PR's labelled first line buys a new score, even with the same diff Undo: drop the claimed() check in todo ([#666](https://github.com/mark-brannan/claude/pull/666))

### 20261220t055657z
- A worry that merged outranks an unmet condition when one PR has both Undo: swap the two branches in audit() ([#666](https://github.com/mark-brannan/claude/pull/666))

### 20261220t060112z
- dispatch on a Mac: 2.0 GB available floor, kernel pressure level 2 (warning) ceiling, one-minute load at 3.0 per core in place of load5; the RAM-plus-swap floor is not asked there; Linux limits are untouched Undo: delete the key in limits.dispatch.mac; load5 then applies again ([#667](https://github.com/mark-brannan/claude/pull/667))

### 20261220t060118z
- heavy-job: one flock per machine, held by the job itself; waits without limit unless --timeout, then exits 75; a nested call runs under the lock already held; no standing permission in settings.json Undo: delete bin/heavy-job and its test ([#667](https://github.com/mark-brannan/claude/pull/667))

### 20261220t062534z
- Three PRs under one label, with no mark against, before marks may lower a score Undo: set limits.pr_attention.lowering_marks ([#666](https://github.com/mark-brannan/claude/pull/666))

### 20261220t062900z
- the four kinds' labels are Money, Risk, Legal, People, What people meet, What it teaches, Reversal, Rule, Guard, Release Undo: edit LABELS in bin/prt ([#669](https://github.com/mark-brannan/claude/pull/669))

### 20261220t062906z
- a fork's finished PR goes to the user as Risk, since CI's review never reads a fork Undo: drop the line in holds() in bin/prt ([#669](https://github.com/mark-brannan/claude/pull/669))

### 20261220t062912z
- a dependency bump is judged for the four kinds like any other PR Undo: skip it in judge_due() in bin/prt ([#669](https://github.com/mark-brannan/claude/pull/669))

### 20261220t062917z
- the agent that judges a PR for the four kinds runs on Opus Undo: a word in skills/prt/SKILL.md ([#669](https://github.com/mark-brannan/claude/pull/669))

### 20261220t062923z
- a red mixed-loops check goes to the user as Rule, since only their label clears it Undo: next_step() in bin/prt ([#669](https://github.com/mark-brannan/claude/pull/669))

### 20261220t085327z
- a day with no change puts a waiting PR on the agents' queue Undo: STALL_SECS in bin/prt ([#669](https://github.com/mark-brannan/claude/pull/669))

### 20261220t085333z
- correction: a dependency bump merges on green unjudged, as before; the earlier line that it is judged no longer holds Undo: drop the early return for a dependency in judge_due() in bin/prt ([#669](https://github.com/mark-brannan/claude/pull/669))

### 20261220t091312z
- A plan's agora questions are numbered A1, A2, and in the grind screen they come after the yes line. The earlier entry for this PR, naming closed cards in the proposal file, is void: that clause is gone Undo: drop the letter, or move the list above the yes line ([#663](https://github.com/mark-brannan/claude/pull/663))

### 20261220t091552z
- a dependency bump that touches a guard or a rule, or has a ruling card, is judged Undo: judge_due() in bin/prt ([#669](https://github.com/mark-brannan/claude/pull/669))

### 20261220t095442z
- the judge is a headless session of its own, since an agent of a run shares the session that pushed the fix Undo: bin/pr-judge: start the judge as an agent of the run ([#669](https://github.com/mark-brannan/claude/pull/669))

### 20261220t095448z
- the not-the-author check covers the judgment and the look at pictures; a run may still log its own critical review as done Undo: verdict() in bin/prt ([#669](https://github.com/mark-brannan/claude/pull/669))

### 20261220t095509z
- Only answers given along with a plan come back to the agora to be confirmed, not every answer given in a chat The mark is a log field, answered= with plan= beside it, not a new status The agora gains a paragraph of eight lines for the answers to confirm Undo: revert the paragraph in the agora skill and widen or drop the fields in on-the-yes.md ([#663](https://github.com/mark-brannan/claude/pull/663))

### 20261220t114552z
- Kept the merge-queue sentence, the first-line paragraph and 'never sent to me for the files it touches' from the old text around the six Changed the first-line example from 'Legal: links a GPL library' to an Unknown example, since Legal is not one of the six Bolded the six labels; 'the four' reads 'the six' in two places ([#670](https://github.com/mark-brannan/claude/pull/670))

### 20261220t115322z
- A live metrics file one clone deleted stays deleted over the other's edit, for everything under metrics/live While a live metrics file is in conflict the state push merges with rename detection off, so a record renamed on one side and edited on the other refuses Undo: revert the PR ([#672](https://github.com/mark-brannan/claude/pull/672))

### 20261220t115604z
- A pick is not taken when the user leaves out the item that rests on it In grind's screen the agora list comes before the yes line, since the yes now takes it Undo: drop the clause, or move the list below the yes line ([#663](https://github.com/mark-brannan/claude/pull/663))

### 20261220t115610z
- answered= and its evidence= link must be on one log line, and the evidence an http link Undo: widen the pattern in answered() ([#673](https://github.com/mark-brannan/claude/pull/673))

### 20261220t122425z
- the first-line word for the item 'It tells a story about people' is People Undo: delete the sentence in rules/code.md item 6 ([#670](https://github.com/mark-brannan/claude/pull/670))

### 20261220t123155z
- A card with several questions is marked in pencil only once all are answered The worker that opens the PR logs built= on the agora question's card Undo: mark each question on its own line, or drop the built= field ([#663](https://github.com/mark-brannan/claude/pull/663))

### 20261220t125203z
- A card with several questions has one pencil line, answered=part until all are answered, naming each answer; this replaces 'marked only once all are answered' Undo: a line per question ([#663](https://github.com/mark-brannan/claude/pull/663))

### 20261220t132109z
- correction: a hold opens with the rule's own word for its condition (Serious, Hidden, Surprising, Drifted, Unknown, People), after Rule: where the rule has the line open with it; the ten earlier labels are refused Undo: edit WORDS and hold_of() in bin/prt ([#669](https://github.com/mark-brannan/claude/pull/669))

### 20261220t132129z
- nothing is held for being a release: it is judged like any other PR, and pr-judge reads it Undo: restore the release line in holds() in bin/prt and the by_rule read in handed() in bin/pr-judge ([#669](https://github.com/mark-brannan/claude/pull/669))

### 20261220t132136z
- a choice a PR puts to the user that no ruling card asks (a mockup's pick) is judged unfinished, 'card the question': a fixer reports it, /prt cards it with prt decide, and the PR then merges while the card waits Undo: delete that sentence in lib/pr_judge.md ([#669](https://github.com/mark-brannan/claude/pull/669))

### 20261220t132142z
- prt and prt queue take no --allow, and grind's take no allow=: nothing waives a hold for a whole run, since a yes given before a PR is read is not one given knowing its impact Undo: restore --allow in bin/prt and allow= in the grind skill from e45fbe2 ([#669](https://github.com/mark-brannan/claude/pull/669))

### 20261220t132148z
- a clear verdict names its files with --answers-for, logged as kind=judged with files=; --not-looser and kind=four are gone, and no stored item carried them Undo: rename in VERDICTS, ledger() and verdict() in bin/prt ([#669](https://github.com/mark-brannan/claude/pull/669))

### 20261220t132154z
- a concern about a PR's pictures takes a hold's shape, the rule's word and what would happen; one stored without is looked at again Undo: misshapen() and head_marks() in bin/prt ([#669](https://github.com/mark-brannan/claude/pull/669))

### 20261220t132200z
- correction: a fork's finished PR and a red mixed-loops check still go to the user, each under no word of the rule; the labels Risk and Rule on them are gone Undo: drop the fork line in holds(), and the mixed-loops line in owned_step(), in bin/prt ([#669](https://github.com/mark-brannan/claude/pull/669))

### 20261220t133416z
- Cost and Legal lines sit under the first line, never as it a PR with neither a cost nor a legal side says nothing about them Undo: edit the bullet ([#675](https://github.com/mark-brannan/claude/pull/675))

### 20261220t135602z
- consent-and-agency and judgment-kept share one line, Agency the Privacy line says a real exposure never goes there Undo: edit the bullet ([#677](https://github.com/mark-brannan/claude/pull/677))

### 20261220t143817z
- direction: any person taking the merge label off ends a logged yes, not only the repo's owner Undo: compare the login with the owner's in yes_taken_back() in bin/prt ([#678](https://github.com/mark-brannan/claude/pull/678))

### 20261220t144754z
- A curia turn is one typed prompt, shown on screen only; dialog answers and sub-agent hand-backs do not count Batch drivers keep their first context rung at 105k in a ladder of their own Undo: revert ([#679](https://github.com/mark-brannan/claude/pull/679))

### 20261220t145110z
- The GitHub API warning fires at 80% of an hourly budget used, or past 20% when the last 15 minutes' rate would empty it before the reset. Undo: the constants in lib/ghquota.py ([#680](https://github.com/mark-brannan/claude/pull/680))

### 20261220t145346z
- no separate per-commit store of CI review verdicts; narrow replans already avoid most repeat reads Undo: add a store in read_review ([#681](https://github.com/mark-brannan/claude/pull/681))

### 20261221t211833z
- desk presence dashboard: daily hours sum presence samples, not the device's desk-seconds counter ([#688](https://github.com/mark-brannan/claude/pull/688))

### 20261221t212442z
- a wait for the user's yes does not get the blocked label Undo: delete that clause ([#690](https://github.com/mark-brannan/claude/pull/690))

### 20261221t212455z
- whoever clears the blocker takes the blocked label off Undo: delete that clause ([#690](https://github.com/mark-brannan/claude/pull/690))

### 20261221t212652z
- claude#691: split prt's tests into two files rather than speed them up ([#691](https://github.com/mark-brannan/claude/pull/691))

### 20261221t214805z
- A PR closed without merging also closes its triage card, and a new prt run does this for every repo's cards, not only its scope's. Undo: reopen the card with status=ready; revert the PR ([#695](https://github.com/mark-brannan/claude/pull/695))

### 20261221t214809z
- Only a brief prt itself wrote, Triage plus the PR's URL, counts as a triage card; a hand-written brief that opens with the word stays open. Undo: loosen the pattern in triage_cards() ([#695](https://github.com/mark-brannan/claude/pull/695))

### 20261221t214813z
- Triage cards are closed at the start of a new prt run only, not in its later --run rounds. Undo: drop the run test in plan() ([#695](https://github.com/mark-brannan/claude/pull/695))

### 20261221t214906z
- Repo size: lines added is net, end minus start, not gross additions. Undo: edit the term in docs/metrics-dashboard-spec.md. Repo size: Gherkin .feature files count as tests. Undo: same term table. Repo size: comments and docstrings are their own kind, and the copy-paste share of code still includes them. Undo: same term table. Repo size: data, configuration and workflow files are not counted. Undo: same term table. ([#696](https://github.com/mark-brannan/claude/pull/696))

### 20261222t013440z
- A keyboard minute counts toward the streak with 30 seconds or more not away, matching the radar Undo: where afk=0 in _load, lib/lanes.py ([#698](https://github.com/mark-brannan/claude/pull/698))

### 20261222t071705z
- The mixed-loops exemption covers all of docs/jargon.md, not added rows alone. Undo: drop NOT_DESIGN from bin/mixed-loops-screen.py ([#701](https://github.com/mark-brannan/claude/pull/701))

### 20261222t071759z
- desk presence: distance and radar strength are drawn only while presence is on Undo: drop the and on() clause from the five queries ([#688](https://github.com/mark-brannan/claude/pull/688))

### 20261222t221735z
- code rules: the branch thresholds stay, compressed, because some repos don't require a PR Undo: revert ([#703](https://github.com/mark-brannan/claude/pull/703))

### 20261222t232118z
- The review by an agent that did not write a PR is named 'unattended-merge review', and driver-session is hyphenated where it is used. Undo: revert commit 305c3fbe ([#706](https://github.com/mark-brannan/claude/pull/706))

### 20261222t232129z
- docs/jargon.md keeps the format and rename-sync screens beside the new added-rows one. Undo: revert the hunk in bin/mixed-loops-screen.py ([#706](https://github.com/mark-brannan/claude/pull/706))

### 20261223t033720z
- A second hand-off from a session whose first is already held is refused, with --new for a second item. Undo: return None instead of raising in lib/handoff.py target ([#710](https://github.com/mark-brannan/claude/pull/710))

### 20261223t033747z
- bin/workstreams is left as it is: it reads old pickup files only and has no data directory here. Undo: none needed ([#710](https://github.com/mark-brannan/claude/pull/710))

### 20261223t034028z
- A hand-off item is known by a handoff=command or handoff=reply fact on its log, since a session that files cards briefs each one and the last briefed line cannot tell them apart. Undo: match briefed in lib/handoff.py handed_line ([#710](https://github.com/mark-brannan/claude/pull/710))

### 20261223t034036z
- A hand-off linking a PR whose item is finished writes onto that same item: done to ready, or closed to claimed to ready. Undo: skip FINISHED items in lib/handoff.py target ([#710](https://github.com/mark-brannan/claude/pull/710))

### 20261223t052143z
- A hand-off never overwrites a PR's item where a hand-off about other work waits; it gets a new item. Undo: drop waits_on_other_work in lib/handoff.py target ([#710](https://github.com/mark-brannan/claude/pull/710))

### 20261223t062606z
- Four local redaction patterns stay beside gitleaks' rules Undo: delete them from EXTRA in lib/redaction.py ([#716](https://github.com/mark-brannan/claude/pull/716))

### 20261223t062610z
- Tokens cut short are no longer redacted Undo: add the short prefixes to EXTRA in lib/redaction.py ([#716](https://github.com/mark-brannan/claude/pull/716))

### 20261223t063113z
- friction shadow: one run at a time on the machine, not two; a session ending while it is taken keeps its last prompts unlabelled Undo: a second lock file in machine_lock() ([#717](https://github.com/mark-brannan/claude/pull/717))

### 20261223t082216z
- tooling: an unreadable meta file warns and the sum goes on, rather than refusing to log structure: prt spent takes dollars and tokens from the metrics row ([#720](https://github.com/mark-brannan/claude/pull/720))

### 20261224t024951z
- stop-item: the outcome value "minted" keeps its name, because it is written into checkpoint logs Undo: rename the value in hooks/stop-item.py (no PR, branch main)

### 20261225t024719z
- branch-home gate matches an open PR only at exactly HEAD, via its own gh list; per-call gh timeout 12s to 9s Undo: revert ([#725](https://github.com/mark-brannan/claude/pull/725))

### 20261225t024920z
- view-server refuses credential-shaped names server-wide, not only in claude_layer.py; SECRET_NAMES moved to lib/secret_names.py; CSP sandbox left out because embedded card links stop working ([#726](https://github.com/mark-brannan/claude/pull/726))

### 20261225t024958z
- structure · the shared id pattern lives in lib/ids.py, the documented home for ids, rather than lib/state.py structure · worklist card's refusal no longer spells out the id's shape ([#727](https://github.com/mark-brannan/claude/pull/727))

### 20261225t034653z
- card-id new with no session id, or one that does not start with eight hex, refuses with exit 2; it never fills in random hex. Undo: revert ([#729](https://github.com/mark-brannan/claude/pull/729))

### 20261225t035034z
- grind lease before a push: a lapsed lease held by another counts as no lease, so it is claimed and the push goes on (spec section 3) Undo: revert claude#728 ([#728](https://github.com/mark-brannan/claude/pull/728))

### 20261225t035610z
- work-item and the state fast-forward share a flock on the items directory itself a card write waits up to 65s for a fast-forward, then fails with nothing written work-item claim releases its locks before telling the previous holder Undo: revert ([#731](https://github.com/mark-brannan/claude/pull/731))

### 20261225t041439z
- prt: hunks in a row under one heading count as one run, a heading changed by a merge from main ends an earlier yes, and a waiting yes is reported by prt requests with exit 1 and no card Undo: revert the PR ([#730](https://github.com/mark-brannan/claude/pull/730))

### 20261225t042054z
- kept the 300 s tarball limit in bin/pr-judge, not config.json Undo: move 300 to limits.pr_judge in config.json ([#732](https://github.com/mark-brannan/claude/pull/732#discussion_r5052483872)) ([#732](https://github.com/mark-brannan/claude/pull/732))

### 20261226t070013z
- Markdown source is wrapped with mdformat (--wrap 80 --number --compact-tables) over prettier, which pads tables and adds 88 KB to files agents read; lib/pr_judge.md and docs/agent_decisions.md are left out. Undo: revert the PR ([#733](https://github.com/mark-brannan/claude/pull/733))

### 20261226t073548z
- Markdown wrap runs as a Claude PreToolUse hook on git commit, not after each edit and not as a git pre-commit hook; partly staged files are left unwrapped Undo: revert the hook wiring line in settings.json ([#734](https://github.com/mark-brannan/claude/pull/734))

### 20261226t074833z
- The wording check's names: lib/wording.py, config key wording, log folder metrics/wording/, bin/vale-install Undo: rename before merge ([#735](https://github.com/mark-brannan/claude/pull/735))

### 20261226t074838z
- The wording check reads each field of a request (default:, undo:) as its own paragraph, and reports overlapping four-noun matches as one Undo: delete FIELD in lib/wording.py ([#735](https://github.com/mark-brannan/claude/pull/735))

### 20261226t074842z
- A failed Vale download does not mark a cloud session as degraded Undo: count it in failed ([#735](https://github.com/mark-brannan/claude/pull/735))

### 20261226t085902z
- rules/code.md: new Project instructions section; line 12 and the .claude/ import path follow from it; no subdirectory clause ([#738](https://github.com/mark-brannan/claude/pull/738))

### 20261226t112231z
- a reviewer leaves a length-limit finding out unless the review also posts a blocker or a should; a review of nits alone leaves it out Undo: 'also posts a [blocker] or a [should]' becomes 'also posts another finding' ([#739](https://github.com/mark-brannan/claude/pull/739))

### 20261226t160251z
- stall-report keeps questions the agent asked out of the stall count and lists them apart Undo: drop the question filter in by_hand and headline, lib/stalls.py ([#741](https://github.com/mark-brannan/claude/pull/741))

### 20261226t160255z
- the session-start stall line is dropped and traced past 3 seconds Undo: STALL_CAP in hooks/session-start-continuity.py ([#741](https://github.com/mark-brannan/claude/pull/741))

### 20261226t162326z
- A grind driver's watch logs its running dollars on the plan's parent card every 15 minutes (limits.grind.spent_minutes), straight to origin's copy, and once after the close; a figure over 45 minutes old is called old; stop and wrap checks read origin's copy of the parent's log too. Undo: revert #744 ([#744](https://github.com/mark-brannan/claude/pull/744))

### 20261226t162330z
- The spec row for the plan budget changes with the design doc's sentence, so the two do not disagree. Undo: revert the spec row ([#745](https://github.com/mark-brannan/claude/pull/745))

### 20261226t162336z
- driver-start --host pushes the parent's lease and claim from the calling box, in the new session's name, because git over SSH on a Mac cannot read origin; it does not reap the other box's finished sessions, allows --relay, and maps a --cwd under this home to the same place there. Undo: revert claude#746 ([#746](https://github.com/mark-brannan/claude/pull/746))

### 20261226t171151z
- The five-minute state-push job, not the driver's own watch, logs a grind driver that is WAITING, BLOCKED or IDLE on its plan's parent card, once per wait and once when it is over; only a driver whose process is on that box starts a wait; a blocked driver's detail is cut to 60 characters with secrets removed; state-push exits 3 when it pushed but that pass failed. Undo: revert #749 ([#749](https://github.com/mark-brannan/claude/pull/749))

### 20261226t173637z
- back-translate reads a statement twice: a first reader without comments, a second with them Undo: drop the first call in reading() in bin/back-translate ([#750](https://github.com/mark-brannan/claude/pull/750))

### 20261226t173645z
- back-translate keeps its readings and flags in the Lean project, back-translation/<Name>.jsonl, only ever added to Undo: --keep, or the default in main() of bin/back-translate ([#750](https://github.com/mark-brannan/claude/pull/750))

### 20261226t173654z
- back-translate shows flags in GitHub's red caution box, and a flag never changes the exit code Undo: one line in section() for the box; a code of its own from main() for the exit ([#750](https://github.com/mark-brannan/claude/pull/750))

### 20261226t173700z
- back-translate runs Opus at high effort, capped at 1 USD and 600 s a call; its prompt file is left alone by md-format Undo: --model, --effort, limits.back_translate in config.json; take the prompt off .mdformat.toml's list ([#750](https://github.com/mark-brannan/claude/pull/750))

### 20261226t175021z
- priced-queue: an entry is a file in a folder, named by its path; no id is minted priced-queue: new config keys queues.<name> (entries, dir) and limits.priced_queue, caps guessed priced-queue: a refused text is held in refused.json and not sent again until its content changes or a person deletes the file priced-queue: a reply that omits an entry or names an unknown price is thrown away whole priced-queue: ranks on Opus at high effort priced-queue: prints the share over seven days and leaves the week's pace to grind-watch Undo: revert or edit bin/priced-queue and config.json queues ([#751](https://github.com/mark-brannan/claude/pull/751))

### 20261226t180246z
- The dashboard's no-scripts note is narrowed to: no network, and one inline script in the Backlog tab only Backlog questions show up to 900 characters instead of 260 Undo: revert the PR ([#752](https://github.com/mark-brannan/claude/pull/752))

### 20261226t182203z
- an assertion's label counts as a test name for the acceptance-row check Undo: split the sections into test methods ([#755](https://github.com/mark-brannan/claude/pull/755))

### 20261226t183138z
- Repos tab: a week over twice as tall as any other runs off the top of its chart, its total written there. Undo: drop cap in repo_figs. Repos tab: HTML files are not counted, as markup. Undo: add .html to LANGUAGES in lib/repo_size.py. Repos tab: the generated column counts all lines of generated program and markdown files, blank ones included. Undo: count non-blank in measure(). Repos tab: a clone whose main cannot be read gets a row saying so, like a missing clone. Undo: load_repo's return. Repos tab: figures are measured in metrics-db, not while the page is drawn. Undo: call repo_size.load from metrics-dashboard. ([#756](https://github.com/mark-brannan/claude/pull/756))

### 20261226t192057z
- npm-publish-bg tests: held-npm cases run with a 0 s wait window, not 1 s Undo: revert the PR ([#759](https://github.com/mark-brannan/claude/pull/759))

### 20261226t192857z
- tooling: the prt tests fork their tools from a small parent process rather than running them inside the test's own process Undo: a revert ([#761](https://github.com/mark-brannan/claude/pull/761))

### 20261226t193229z
- the secret filter alone runs under a newer Python, not the whole Stop hook REDACTION_PYTHON_DIRS replaces the places searched for a newer Python, for tests friction-shadow writes no record when no filter can run Undo: revert the PR ([#764](https://github.com/mark-brannan/claude/pull/764))

### 20261226t195724z
- worklist tests: a run over its time limit is timed again, up to three times; the 2 s and 6 s limits are unchanged Undo: set TRIES = 1 in bin/worklist.test.py ([#763](https://github.com/mark-brannan/claude/pull/763))

### 20261226t200242z
- the compile-once test helper sits in tests/, not lib/, since everything in lib/ is installed on every machine Undo: move the file and fix two imports ([#762](https://github.com/mark-brannan/claude/pull/762))

### 20261226t201752z
- stop-continuity: the Stop hook's claim-stamp release goes with the refresh, as row 14.9 has it Undo: put the release call back in Stop.run ([#765](https://github.com/mark-brannan/claude/pull/765))

### 20261226t201759z
- claim-stamp: another machine's stamp keeps its 5-minute window, and past it the work item homed at the card says whether it holds Undo: use STALE_SECS there ([#765](https://github.com/mark-brannan/claude/pull/765))

### 20261226t201803z
- claim-stamp: refresh stays as a command with no caller Undo: delete it ([#765](https://github.com/mark-brannan/claude/pull/765))

### 20261226t203259z
- session-metrics: curia_refs stays in the session record though no hook reads it now Undo: drop the field and its test ([#765](https://github.com/mark-brannan/claude/pull/765))

### 20261227t044105z
- driver-start: a release counts only as the logged driver's own status=ready after the newest driver_session= line, card still ready ([#767](https://github.com/mark-brannan/claude/pull/767))

### 20261227t051253z
- prose-check keeps findings in <the text's folder>/prose-check/ as <file name>.jsonl, .md and .refused.json, so a seed x.md has a page x.md.md. Undo: kept() in bin/prose-check ([#771](https://github.com/mark-brannan/claude/pull/771))

### 20261227t051302z
- In prose-check's pile an unsure answer moves a text down too, below the clean ones and above a yes, in yellow. Undo: the sort key in pile() ([#771](https://github.com/mark-brannan/claude/pull/771))

### 20261227t051311z
- prose-check's --web, which lets the session search and fetch on any site, is off by default. Undo: the --web flag in main() ([#771](https://github.com/mark-brannan/claude/pull/771))

### 20261227t051320z
- A text the API refused is not sent again by prose-check until it changes or its .refused.json is deleted. Undo: the check in checked() ([#771](https://github.com/mark-brannan/claude/pull/771))

### 20261227t051329z
- The six trial texts with planted faults ship in the repo, so a replaced prompt file can be measured the same way. Undo: delete lib/prose_check_trial/; trial takes any folder ([#771](https://github.com/mark-brannan/claude/pull/771))

### 20261227t051338z
- prose-check gets no row in docs/headless-run-costs.md in the PR that adds it: the row would make it a mix of design and implementation. Undo: add the row in a docs PR ([#771](https://github.com/mark-brannan/claude/pull/771))

### 20261227t051347z
- prose-check has its own headless call, a third beside back-translate's and priced-queue's, not a shared one. Undo: move the three headless calls into lib/ ([#771](https://github.com/mark-brannan/claude/pull/771))

### 20261227t061019z
- outside-proof puts every module through the kernel again on every audit, 19 of its 23 minutes Undo: drop the replay() call in audit() ([#772](https://github.com/mark-brannan/claude/pull/772))

### 20261227t061023z
- outside-proof refuses a proof whose Lean or packages differ from its Mathlib's Undo: the check at the end of fetch() ([#772](https://github.com/mark-brannan/claude/pull/772))

### 20261227t064850z
- statement-record: a sorry listed in the repo's known-sorries.txt is 'set aside'; an unlisted one is 'sorry' Undo: the state line in statement() ([#774](https://github.com/mark-brannan/claude/pull/774))

### 20261227t064855z
- statement-record: the fingerprint leaves out comments and proofs, so neither lapses a reading Undo: fingerprint() ([#774](https://github.com/mark-brannan/claude/pull/774))

### 20261227t064858z
- statement-record: a reading is any file in the read folder naming the statement; without a fingerprint it counts from its last commit Undo: readings() ([#774](https://github.com/mark-brannan/claude/pull/774))

### 20261227t064902z
- statement-record: a prose-check finding counts for a statement when its text names the statement in full Undo: prose() ([#774](https://github.com/mark-brannan/claude/pull/774))

### 20261227t064905z
- statement-record: a check of an earlier version drives no risk; unknown risk sorts above medium Undo: risk() and RISKS ([#774](https://github.com/mark-brannan/claude/pull/774))

### 20261227t064909z
- statement-record: a statement is a theorem; definitions get no row Undo: the thmInfo filter in lib/statement_record.lean ([#774](https://github.com/mark-brannan/claude/pull/774))

### 20261227t065553z
- merge label on claude#769 head 381ad522 as the agent App: inside item 8's brief, green, threads resolved, no PR-ownership hold; prior refusal was the human-token identity only (parent 1798309630c97bf00346d0) Undo: take the merge label off claude#769 ([#769](https://github.com/mark-brannan/claude/pull/769))

### 20261227t070147z
- merge label on claude#773 (item 10b, parent 1798309630c97bf00346d0): follow-up fix for #771 review findings, inside the brief, pr-blockers clean, CI green; first refusal was the label going on as the user's token, re-run as the agent App Undo: remove the merge label ([#773](https://github.com/mark-brannan/claude/pull/773))

### 20261227t071531z
- A paced run takes an entry the ranking does not hold in the order priced-queue keeps, priced at limits.paced_run.usd_per_entry, on the queue's unranked model, and its session takes the smallest first step the entry names. Undo: price unranked entries otherwise, or skip them, in bin/paced-run picks() ([#775](https://github.com/mark-brannan/claude/pull/775))

### 20261227t071539z
- The complexity queue's paced run caps at 50 dollars a run and a day and 10 a session, runs depth entries and the ranking on claude-fable-5-2 and the rest on claude-opus-5-5, and catches up the week's lag on a first run. Undo: edit limits.paced_run and queues.complexity.models in config.json ([#775](https://github.com/mark-brannan/claude/pull/775))

### 20261227t071739z
- prose-to-lean: a Refuto refutation uses a repair; incomplete and could-not-run are shown only; back-translate flags alone start no repair; no verdict counts as different Undo: edit run() in bin/prose-to-lean ([#776](https://github.com/mark-brannan/claude/pull/776))

### 20261227t071742z
- prose-to-lean caps: 3 build fixes, 2 repairs, $1 and 600 s a call, 1200 s a build, Refuto 60 s a search, 1200 s in all, 4 jobs; one theorem a module; sorry marked by an end comment and known-sorries.txt Undo: edit config.json limits.prose_to_lean ([#776](https://github.com/mark-brannan/claude/pull/776))

### 20261227t083527z
- statement-record hashes pp.all output with proofs off, not only field notation off Undo: revert the PR ([#777](https://github.com/mark-brannan/claude/pull/777))

### 20261227t084642z
- project-dashboard counts the last look from the newest committed reading or priority, with an I've-looked link that commits a reading naming nothing Undo: last_look() ([#779](https://github.com/mark-brannan/claude/pull/779))

### 20261227t084646z
- project-dashboard: fixed top-pick order, red = high-risk statement, red text or refusal (unread packages a warning), page written to state/complexity/README.md, slider linked as a command, no commit by the tool Undo: pick(), red(), dashboards.complexity.out ([#779](https://github.com/mark-brannan/claude/pull/779))

### 20261227t084657z
- loop-back writes at most two seeds a call (the brief's default) Undo: seeds_per_run in config.json ([#780](https://github.com/mark-brannan/claude/pull/780))

### 20261227t084700z
- loop-back hands a reading over once, seeded or not; threads past the cap are left out Undo: the ledger row in seeds() ([#780](https://github.com/mark-brannan/claude/pull/780))

### 20261227t084704z
- the weekly page's red: read-back flags, prose-check medium or high, Refuto results, all runs, the loop's refusals, seeds fed back Undo: gathered() in bin/loop-back ([#780](https://github.com/mark-brannan/claude/pull/780))

### 20261227t084707z
- a refused week's window is never sent again, --again included Undo: the check at the top of week() ([#780](https://github.com/mark-brannan/claude/pull/780))

### 20261227t090342z
- merge label on claude#777 (item 11b, parent 1798309630c97bf00346d0): diff inside item 11's follow-up brief, none of the six PR-ownership conditions, review thread resolved, 18 tests pass with real Lean on 2567b4a4; queue had refused only the label's actor (user login, not the App) Undo: remove the merge label before the queue lands it, or revert the squash commit ([#777](https://github.com/mark-brannan/claude/pull/777))

### 20261227t103504z
- the count of agent calls made as the user lives in the existing GitHub limits session-start hook Undo: move the call to its own hook ([#783](https://github.com/mark-brannan/claude/pull/783))

### 20261227t103517z
- the count speaks at one call or more over the last 24 hours Undo: raise the threshold in ran_as_user ([#783](https://github.com/mark-brannan/claude/pull/783))

### 20261227t111220z
- loop-back week: a Refuto run a page could not read is tried on the next page only, then named a second time and let go, so a run that stopped for good does not mark every later week as not clean Undo: in bin/loop-back week(), write every name in red['unread'] to the weeks.jsonl row, not only those not carried ([#780](https://github.com/mark-brannan/claude/pull/780))

### 20261227t113628z
- A Lean statement that cannot be printed leaves its whole package unread, exit 1 and the statement named, as any other Lean error does there Undo: catch the error per theorem in lib/statement_record.lean ([#784](https://github.com/mark-brannan/claude/pull/784))

### 20261227t113952z
- the one-command switch is AGENT_BOT_OFF=$$, the shell process id Undo: a flag or wrapper command ([#785](https://github.com/mark-brannan/claude/pull/785))

### 20261227t114000z
- the ask rules match AGENT_BOT_OFF= after any space, so searching for that text prompts too Undo: list the forms one by one ([#785](https://github.com/mark-brannan/claude/pull/785))

### 20261227t201618z
- back-translate's second check: a dropped flag shows as a count with its text kept in the readings file; a check that fails or is refused leaves the flag printed, marked unchecked; the checker is the reader's model; one session a flag, at most 5 a reading at 0.25 dollars and 120 s; paced-run keeps its readings beside the queue. Undo: print dropped flags; hold unchecked ones back; set another model; limits.back_translate_check for the caps ([#786](https://github.com/mark-brannan/claude/pull/786))

### 20261227t211821z
- work-item log: status=, owner=, parent= and driver= inside a text argument are stored with a colon as the line is written, with a note on stderr and exit 0; fold() is unchanged Undo: revert claude#788 ([#788](https://github.com/mark-brannan/claude/pull/788))

### 20261227t212606z
- back-translate reads a published proof from source text, not what Lean elaborated Undo: build the proof in outside-proof's sandbox ([#790](https://github.com/mark-brannan/claude/pull/790))

### 20261227t212613z
- next-statement: files out for review with under two approvals, definitions first, fewest beneath first, approvals as of the pinned commit Undo: change the sort in Proof.queue ([#790](https://github.com/mark-brannan/claude/pull/790))

### 20261227t212617z
- a run draws statements with next-statement --step; no queue entry per statement Undo: an entry a statement ([#790](https://github.com/mark-brannan/claude/pull/790))

### 20261227t212623z
- definitions past 40,000 characters under one statement are named, not shown Undo: raise limits.back_translate.rests_chars ([#790](https://github.com/mark-brannan/claude/pull/790))

### 20261227t212628z
- next-statement passes over New.Reduction.Zeros.Criterion Undo: take it off proofs.grh-lean.skip ([#790](https://github.com/mark-brannan/claude/pull/790))

### 20261227t215840z
- dashboard: rulings-waiting tile and both daily charts of the user's cards count ready cards only, past days included, like the Waiting on you tile Undo: drop the ready argument at those cards_open calls (no PR, branch main)

### 20261227t222155z
- curia: a sitting's one home is the state clone's folder, never a worktree's copy of it Undo: revert the PR ([#795](https://github.com/mark-brannan/claude/pull/795))

### 20261227t230346z
- redaction takes the whole user:password, not the password alone Undo: keep the user part in a group ([#801](https://github.com/mark-brannan/claude/pull/801))

### 20261227t230353z
- the broken-pipe race fix in lib/redaction.py rides in this PR Undo: drop the four lines in ask() ([#801](https://github.com/mark-brannan/claude/pull/801))

### 20261227t230513z
- Collector stays one word with no jargon entry, the user's word A machine with no collector gets none: the card stands alone Passage 1 in Where the card lands, passage 2 whole in The line Lookup is work-item list piped to grep for (collector) Undo: edit skills/card-write/SKILL.md on the PR ([#802](https://github.com/mark-brannan/claude/pull/802))

### 20261227t233306z
- new-words counts a word as new when no inflection of it is in the tree at the merge base new-words reads only docs/jargon.md as defined terms; no private word list new-words has no caller yet: a hook or CI job would be a new check ([#803](https://github.com/mark-brannan/claude/pull/803))

### 20261227t233331z
- work-item reports a click card for a missing link or estimate only, not why you / why this; an estimate is read as the Backlog page reads it. Undo: revert claude#805. ([#805](https://github.com/mark-brannan/claude/pull/805))

### 20261227t233450z
- apply-edits keeps its reach, a clone at ~/<name>; the curia skill says so Undo: take its root from config.state_repo_dirs ([#795](https://github.com/mark-brannan/claude/pull/795))

### 20261227t233518z
- grind survey: a question may offer choices, not only yes and no; an answered item is not AMBER; no length limit backlog: questions from both saved surveys rewritten, overtaken ones re-graded ready or done Undo: strike the words, or revert the state-repo commits to state/global/backlog ([#807](https://github.com/mark-brannan/claude/pull/807))

### 20261227t233853z
- With the radar silent the 15-minute prompt gap stays A radar outage over five minutes inside a sitting splits it, as the tab does A prompt sent with nobody at the desk starts the clock from that prompt Undo: METRICS_SIT_GAP_MIN=5; count unknown minutes as present in stretches(); sat_down() returns None with nobody at the desk ([#806](https://github.com/mark-brannan/claude/pull/806))

### 20261228t000856z
- While the failed-pushes alert is up, the state-push job's own 'failed (exit 1)' line is folded into it Undo: drop _one_push_alert in lib/needs_a_hand.py ([#810](https://github.com/mark-brannan/claude/pull/810))

### 20261228t000904z
- Three failed state pushes in a row raise the alert, through the needs-a-hand list Undo: PUSH_FAILS in lib/needs_a_hand.py ([#810](https://github.com/mark-brannan/claude/pull/810))

### 20261228t001133z
- The recheck has its own agent, handed only the child's id Three failed rechecks end the child not started, with no outcome logged Workers log hold=yes or hold=no with their note Undo: revert the PR, or restore the one-agent recheck wording ([#811](https://github.com/mark-brannan/claude/pull/811))

### 20261229t010206z
- merge bake: a hook error's stage counts by its first word, so skip-file PATH is one kind merge bake: a state-push run that could not reach origin is not a failed run merge bake: two failed runs in a row fail it; the memo's any-failure-in-the-first-hour rule is left out merge bake: five days without 1,500 calls reads thin evidence, as OK Undo: revert the PR ([#820](https://github.com/mark-brannan/claude/pull/820))

### 20261229t010239z
- Backlog page: any link in a card's brief folds the issue into that card, a passing mention included Backlog page: an issue linked only by the user's own card, or one graded not an agent's, loses its agent price Backlog page: with --repo an issue folds only into cards that page shows Undo: revert the PR ([#821](https://github.com/mark-brannan/claude/pull/821))

### 20261229t010557z
- Nit-fix rule covers only CI's follow-up skip, not its per-PR cap A fix is matched to its nit by file, not by line or size pr-blockers --ci-review changes with prt, so the two agree Undo: widen FOLLOWUP; compare hunks in nit_fix; call ci_review in blockers ([#819](https://github.com/mark-brannan/claude/pull/819))

### 20261229t011306z
- the Stop hook records a session on a machine without jq, since nothing in it runs jq now Undo: put the jq check back in stop-continuity.py main() ([#824](https://github.com/mark-brannan/claude/pull/824))

### 20261229t011944z
- A nit's fix is matched by line (within 10, at most 20 lines a nit), replacing the match by file Undo: change NEAR and PER_NIT in bin/pr-blockers ([#819](https://github.com/mark-brannan/claude/pull/819))

### 20261229t012004z
- Backlog page: a dead card that alone links a live issue leaves the page, over the review's ask to keep it Undo: revert the merge commit's change to _fold ([#821](https://github.com/mark-brannan/claude/pull/821#discussion_r5080658106)) ([#821](https://github.com/mark-brannan/claude/pull/821))

### 20261229t015537z
- prose-budget's two new length checks are advisory, not red in CI a list the change wrote whole gets no shortest-neighbour advisory the new checks reuse voice.targets; no new config key Undo: SHAPE_IS_RED = True in bin/prose-budget ([#828](https://github.com/mark-brannan/claude/pull/828))

### 20261229t021407z
- pause, then ask passes print-layer-50; @draft comes off since merging confirms it; spend-loop counts as the fourth harm-reduction case Undo: restore the old label lines and @draft ([#830](https://github.com/mark-brannan/claude/pull/830))

### 20261229t022347z
- back-translate: V4 and V5 see at most five of the statements that use this one, 12,000 characters in all back-translate: a new use of a statement is named on the page and does not make it read again back-translate: a gap report prints for holds and two readings, not for an unchecked flag Undo: raise users and users_chars in config.json; put the uses in the reading's sha; keep holds only ([#831](https://github.com/mark-brannan/claude/pull/831))

### 20261229t141422z
- work-item's decision-card report also names a missing evidence: (skills/card-write lists it; the source card named five fields), and prt decide writes it from the Decide line's link Undo: revert e3adfc37 ([#805](https://github.com/mark-brannan/claude/pull/805))

### 20261230t050411z
- settings.json key order is the one Claude Code writes, not alphabetical Undo: revert the PR ([#833](https://github.com/mark-brannan/claude/pull/833))

### 20261230t050956z
- andon status exits 1 on no cord or any non-zero cord status, as pull does on no cord Undo: revert the PR ([#832](https://github.com/mark-brannan/claude/pull/832))

### 20261230t052455z
- Host pointer goes in the SessionStart brief, not the standing orders; table lives at state/global/reference/fleet-hosts.md Undo: revert the PR ([#835](https://github.com/mark-brannan/claude/pull/835))

### 20261230t053218z
- Queued #828 at 353d6cdb for merge on a small risk call, batch 179860606336cb8b3fd78e: the two prose checks are advisory only and the review is clean on that head. Undo: revert the PR ([#828](https://github.com/mark-brannan/claude/pull/828))

### 20261230t054141z
- The chat-reply wording log keeps no reply text A session with CLAUDE_CODE_SESSION_ATTENDED=0 counts as unattended Secret-shaped values are removed before the wording rules read a reply reply-length's word counters live in lib/wording.py Undo: revert that part of the PR ([#836](https://github.com/mark-brannan/claude/pull/836))

### 20261230t065710z
- The board page takes answers to decision cards: the user's own words, and a default on a card linking a public issue or pull request, go on to an agent; any other default retires the card. Undo lasts until something touches the card Undo: revert the PR; the page is read-only again ([#841](https://github.com/mark-brannan/claude/pull/841))

### 20261230t070227z
- preferredNotifChannel is iterm2_with_bell, not terminal_bell, so Macs in iTerm2 keep the desktop notification Undo: change the one value in settings.json ([#842](https://github.com/mark-brannan/claude/pull/842))

### 20261230t071131z
- pr-blockers names a leftover failure only when Mergify's own condition list shows it holds the queue Undo: drop the failures_hold_queue test in leftovers ([#840](https://github.com/mark-brannan/claude/pull/840))

### 20261230t073154z
- Dropping the opening mark is governing text only, no tool changes before the user's yes; the review bot's sentence keeping the mark on posts under the user's login is taken into the draft, with the draft without it shown in the body; no closing keyword for claude#226 while tools still add or read the mark Undo: delete the rule's second sentence; close claude#226 by hand on the yes ([#843](https://github.com/mark-brannan/claude/pull/843))

### 20261230t080341z
- the fixup-hard commit status is failure, not pending Undo: one word in fixup_hard() in bin/prt ([#845](https://github.com/mark-brannan/claude/pull/845))

### 20261230t114401z
- A scoping batch's mid-batch cost report is due once the sixth worker or fixer has started, and no sub-agent waits for it. Undo: restore "The sixth sub-agent does not start before it is printed" ([#808](https://github.com/mark-brannan/claude/pull/808))

### 20261231t105231z
- lib/headless.py keeps errors, root and on_event parameters that have one caller each, rather than change what those callers do (no PR, branch main)

### 20261231t120348z
- Lint at a curia close is due at 20 new ledger lines since the last lint Undo: LINT_LINES in bin/curia-sitting ([#867](https://github.com/mark-brannan/claude/pull/867))

### 20261231t120352z
- An idle session does not count as running when a curia is reopened Undo: add parked to the check in do_open ([#867](https://github.com/mark-brannan/claude/pull/867))

### 20261231t120356z
- One sub-agent does the closing draft, lint and edit, so the sitting wakes once Undo: spawn the draft alone ([#867](https://github.com/mark-brannan/claude/pull/867))

### 20261231t224612z
- A paced run that cost $0 does not count as a step taken First run in a period means none began in the last half period Undo: revert the PR ([#868](https://github.com/mark-brannan/claude/pull/868))

### 20261231t231112z
- paced-run: the usage-limit mark is api_error usage_limit_reached alone paced-run: priced-queue changed too, so a ranking at the limit stops the run paced-run: a zero-cost limited session is not recorded on its entry paced-run: a cut-off read-back is charged one call's cap paced-run: a read-first folder copy is capped at 5 MB (no PR, branch main)

### 20270101t011201z
- claude CI: coverage runs inside the four test jobs, not in extra ones claude CI: a suite that fails under coverage runs again without it, and that result counts claude CI: the per-suite limit is 180 s, up from 90 s Undo: revert the PR ([#870](https://github.com/mark-brannan/claude/pull/870))

### 20270101t054403z
- The ActivityWatch session-start line asks the local server directly instead of reading a result left by the five-minute exporter job Undo: revert PR 873 ([#873](https://github.com/mark-brannan/claude/pull/873))

### 20270101t073958z
- log-commit keeps the old text match when languette's scanner is missing or fails Undo: revert the PR ([#876](https://github.com/mark-brannan/claude/pull/876))

### 20270101t094824z
- The Stop hook's pickup-file rule is tested by calling pickup_side() directly, with one real push, not twelve pushes Undo: put the cases back through a Stop each ([#880](https://github.com/mark-brannan/claude/pull/880))

### 20270101t094829z
- The Stop hook's tests no longer search its source for flock; a stand-in flock that must never run stays Undo: one assertion ([#880](https://github.com/mark-brannan/claude/pull/880))

### 20270101t113534z
- grind: a queued PR is read again each time any child ends, not waited on; the closing agent runs on Sonnet; a card two children carry waits for the later child Undo: drop the sentence in driver.md step 4 ([#885](https://github.com/mark-brannan/claude/pull/885))

### 20270101t113842z
- The backlog Breakdown view opens on Project as rows; Sonnet labels items, capped at 45 items and 1 dollar a call Undo: VIEWS order in lib/backlog_page.html; --model; config.json limits.backlog_label ([#886](https://github.com/mark-brannan/claude/pull/886))

### 20270101t114213z
- prt requests also runs the closing step, reading no PR it just listed as open a Triage or Unstick card with an unanswered verdict note stays open after the merge Undo: drop the close_own_cards call in requests(), or unanswered() in own_cards() ([#887](https://github.com/mark-brannan/claude/pull/887))

### 20270101t125320z
- a question shown under 5 seconds before the user's message counts as not read Undo: change MIN_READ_S in hooks/seen-questions.py ([#890](https://github.com/mark-brannan/claude/pull/890))

### 20270101t125324z
- seen-questions stays silent for a single question in the last message Undo: drop the early return in note() ([#890](https://github.com/mark-brannan/claude/pull/890))

### 20270101t144638z
- a research card links to what it informs by an informs=<id> log fact, with no new kind, owner or status a question waiting on research uses the existing needs evidence path to the agents' queue the curia measure facet writes one Measured line in Working memory, not beside the open questions Undo: drop the sentence in card-write, or edit the facet's step 4 ([#895](https://github.com/mark-brannan/claude/pull/895))

### 20270101t144652z
- prose-drift counts text for people apart from text for agents and proposes cuts only in the first; a reworded list item counts once it is a fifth longer; changelogs, decision logs and ADRs are left out; --write files the report in the state repo's reports/ Undo: for_people, GROWN and RECORD in bin/prose-drift; the --write flag ([#896](https://github.com/mark-brannan/claude/pull/896))

### 20270101t160602z
- the decision-card gate only reports a missing default, undo, judgment or estimate Undo: add them to REQUIRED in bin/work-item ([#900](https://github.com/mark-brannan/claude/pull/900))

### 20270101t160608z
- 'not measured' and 'not tried' do not trip the decision-card gate Undo: add the words to NOT_CHECKED in bin/work-item ([#900](https://github.com/mark-brannan/claude/pull/900))

### 20270101t160611z
- a tentative ADR card needs only its until: at the decision-card gate Undo: drop the special case in gate_decision ([#900](https://github.com/mark-brannan/claude/pull/900))

### 20270101t161705z
- backlog: a new category needs four items and two sightings at least 6 days apart Undo: LEAST and WAIT_DAYS in lib/categories.py ([#902](https://github.com/mark-brannan/claude/pull/902))

### 20270101t161709z
- backlog: a new area goes in a family called Newly found Undo: FOUND in lib/categories.py, or move the area in map.json ([#902](https://github.com/mark-brannan/claude/pull/902))

### 20270101t161713z
- backlog: the duplicate check offers six open items to each new card Undo: NEAREST in lib/duplicates.py ([#902](https://github.com/mark-brannan/claude/pull/902))

### 20270101t201126z
- The loader holds the label lists and a test holds them to docs/time-use-spec.md; the code does not read the document at run time Place classes come from ~/.config/time-use-places on the machine, one 'place = class' line each; an unlisted zone is unknown Only place and body get unknown spans for their gaps; overlapping spans on one axis are not resolved yet sedentary_day is built; awake in bed is defined in the spec and has no view until a room and a posture are measured The desk radar reads as place home, room desk; it says nothing of sitting or standing Phone apps are matched to games, news, shopping and email by package name, which will miss many Libby counts as audiobook though it also holds ebooks ([#872](https://github.com/mark-brannan/claude/pull/872))
