# References and reading list

The sources behind the working loop in this repo: the skills and hooks under
`.claude/`, the board, the guards, and the standing orders. Each entry gives
the idea in one line and what it maps to here in one line. Every citation was
checked against the web on 2026-09-29, the mechanisms section on 2026-10-07.
An entry the web could not confirm is marked unverified, never dropped.

## Framing

The user's, name neutralised.

- Two loops. Loop one is the work (grind). Loop two is questioning the governing
  ideas behind the work (confer). Both are agent-assisted; loop two is never
  agent-authored. The user generates the concepts and the orders; the agent is
  secretary and editor, not creator. Prose-budget, the colregs ADR proposal
  mechanism and churn-guard are earlier attempts at agent-assisted loop two.
- The agora is fast decisions, wholly the user's; the agent brings them, the user rules.
  The confer is slow decisions, still the user's, with the agent bringing information
  and practising reflection, expansion and refinement.
- The autonomy slider (Karpathy) has a useful kernel, not fully embraced: model and
  effort are chosen per task, and the terms that move the slider up are being
  qualified: risk, values, judgment, reversibility.

## Loop one: the work

- **Shewhart, W. A. (1939).** *Statistical Method from the Viewpoint of Quality
  Control.* Graduate School, US Department of Agriculture; Dover reprint 1986.
  [archive.org](https://archive.org/details/CAT10502416)
  - Idea: specification, production and inspection "must go in a circle instead
    of in a straight line". The origin of every improvement cycle below.
  - Maps to: the unit of grind. An item is specified (a card or issue), produced
    (a PR) and inspected (review) before the next one is pulled.
- **Deming, W. E. (1986).** *Out of the Crisis.* MIT Center for Advanced
  Engineering Study. **Deming, W. E. (1993).** *The New Economics.* MIT CAES.
  History of the acronym: Moen, R. D. and Norman, C. L. (2010), "Circling
  Back", *Quality Progress*, November 2010.
  [deming.org](https://deming.org/wp-content/uploads/2020/06/PDSA_History_Ron_Moen.pdf)
  - Idea: Plan, Do, Study, Act. Deming insisted on Study, never Check; PDCA is
    the Japanese recasting of his 1950 lectures, which he disowned.
  - Maps to: Study is the step loop one skips by default. The metrics hooks and
    the narrative log are where study happens; loop two reads them.
- **Rother, M. (2009).** *Toyota Kata: Managing People for Improvement,
  Adaptiveness and Superior Results.* McGraw-Hill.
  [archive.org](https://archive.org/details/toyotakatamanagi0000roth)
  - Idea: an improvement kata (vision, current condition, target condition,
    iterate past obstacles) and a coaching kata of the same five questions
    every time.
  - Maps to: the hand-off prompt and the resume block. Same shape every
    session, a target condition, the obstacle named, model and effort set.
- **Ries, E. (2011).** *The Lean Startup.* Crown Business.
  [wikipedia](https://en.wikipedia.org/wiki/The_Lean_Startup)
  - Idea: build, measure, learn. Ship the smallest thing that tests the
    assumption, then persevere or pivot.
  - Maps to: one PR per item and the review band of five to ten. The batch
    stays small enough to learn from before the next is cut.
- **Sy, D. (2007).** "Adapting Usability Investigations for Agile
  User-centered Design." *Journal of Usability Studies* 2(3). Popularised as
  "dual-track" by Cagan, M. (2012), "Dual-Track Agile", svpg.com, and Patton,
  J. (2017), "Dual Track Development is not Duel Track".
  [svpg.com](https://www.svpg.com/dual-track-agile/)
  - Idea: discovery and delivery run as two parallel tracks of one team,
    connected daily, never a hand-off. The pattern is Sy's (and Lynn Miller's,
    2005); Cagan later dropped the term for "continuous discovery".
  - Maps to: confer and grind are the two tracks. The board is the daily
    connection where discovery feeds delivery.
- **Boyd, J. R. (1976).** "Destruction and Creation" (essay). **Boyd, J. R.
  (1995).** *The Essence of Winning and Losing* (briefing; the only place Boyd
  drew the loop).
  [coljohnboyd.com](https://www.coljohnboyd.com/static/documents/1976-09-03__Boyd_John_R__Destruction_and_Creation.pdf)
  - Idea: observe, orient, decide, act, with orientation shaping every stage.
  - Maps to: worklist observes, the continuity brief and checkpoint orient, a
    ruling decides, grind acts.
- **Collins, J. (2001).** *Good to Great: Why Some Companies Make the Leap...
  and Others Don't.* HarperBusiness. The flywheel is chapter 8 (chapter title
  unverified).
  [wikipedia](https://en.wikipedia.org/wiki/Good_to_Great)
  - Idea: no single push. Consistent pushes in one direction until momentum
    compounds, against the doom loop of lurching between programmes.
  - Maps to: the daily loop, worklist to grind to PR to log, run the same way
    every session; the standing orders exist so the pushes point one way.
- **Amazon's flywheel.** Bezos, J. P., sketched at an offsite with Collins in
  2001 (2000 in some tellings) per Stone, B. (2013), *The Everything Store*,
  Little, Brown; the napkin story is secondary and unverified against a primary
  source. The "virtuous cycle" language is in the 2005 letter to shareholders
  (unverified in full).
  [sec.gov](https://www.sec.gov/Archives/edgar/data/1018724/000119312506084815/dex991.htm)
  - Idea: lower prices bring customers, customers bring sellers, sellers bring
    selection, selection brings customers; every turn feeds the next.
  - Maps to: continuity. Each session's log feeds the next session's brief;
    the board and the checkpoint are the rim the momentum lives in.
- **Ohno, T. (1988).** *Toyota Production System: Beyond Large-Scale
  Production.* Productivity Press (Japanese original 1978). **Anderson, D. J.
  (2010).** *Kanban: Successful Evolutionary Change for Your Technology
  Business.* Blue Hole Press.
  [routledge](https://www.routledge.com/Toyota-Production-System-Beyond-Large-Scale-Production/Ohno/p/book/9780915299140)
  - Idea: kanban is the pull signal that stops overproduction (Ohno).
    Visualise work, limit work in progress, manage flow (Anderson).
  - Maps to: the WIP limit of two to three sessions, the review band, and
    grind pausing dispatch at a PR cap when the order sets one.
- **Imai, M. (1986).** *Kaizen: The Key to Japan's Competitive Success.*
  McGraw-Hill.
  [archive.org](https://archive.org/details/kaizen00masa)
  - Idea: continuous small improvements by everyone, every day, outperform
    episodic innovation.
  - Maps to: churn-guard. One script per PR, a fixed line budget, and the
    ceiling raised only by the human.
- **Allen, D. (2001).** *Getting Things Done: The Art of Stress-Free
  Productivity.* Viking.
  [archive.org](https://archive.org/details/gettingthingsdon00alle)
  - Idea: capture every commitment in a trusted external system, clarify the
    next action, review on a schedule.
  - Maps to: the global board, a card written at discovery, and the sweep.
    Capture is not activation.

## Loop two: the governing ideas

- **Argyris, C. and Schön, D. A. (1974).** *Theory in Practice: Increasing
  Professional Effectiveness.* Jossey-Bass.
  [eric.ed.gov](https://eric.ed.gov/?id=ED344506)
  - Idea: espoused theory versus theory-in-use. Single-loop learning corrects
    the action inside the governing variables; double-loop changes the
    variables. Model I (win, control, defend) blocks double-loop learning;
    Model II (valid information, free informed choice) allows it. Model I and
    II are introduced in this book, not the 1978 one.
  - Maps to: the standing orders are espoused theory. The counters (decisions
    pushed, corrections, rebukes) measure the theory-in-use against them. A
    confer is the double loop.
- **Argyris, C. (1977).** "Double Loop Learning in Organizations." *Harvard
  Business Review* 55(5).
  [hbr.org](https://hbr.org/1977/09/double-loop-learning-in-organizations)
  - Idea: organisations hide errors behind single-loop routines; double-loop
    learning questions the policies and objectives themselves.
  - Maps to: grind never rewrites a rule. Only a confer may, and only the
    human authors the change.
- **Argyris, C. and Schön, D. A. (1978).** *Organizational Learning: A Theory
  of Action Perspective.* Addison-Wesley.
  [archive.org](https://archive.org/details/organizationalle00chri)
  - Idea: the theory of action applied to organisations, adding
    deutero-learning: learning how to learn.
  - Maps to: the narrative log's "for next time" list and the decision-load
    counters read over days rather than per chat.
- **Flood, R. L. and Romm, N. R. A. (1996).** *Diversity Management: Triple
  Loop Learning.* Wiley.
  [wiley](https://onlinelibrary.wiley.com/doi/abs/10.1002/(SICI)1099-1743(199711/12)14:6%3C425::AID-SRES191%3E3.0.CO;2-X)
  - Idea: three loops. Are we doing things right, are we doing the right
    things, and is rightness buttressed by mightiness (who holds the power to
    decide).
  - Maps to: the third loop is the framing's rule that loop two is never
    agent-authored. Competence does not confer authority.
- **Engelbart, D. C. (1962).** *Augmenting Human Intellect: A Conceptual
  Framework.* SRI Summary Report AFOSR-3223. **Engelbart, D. C. (1992).**
  "Toward High-Performance Organizations: A Strategic Role for Groupware."
  *GroupWare '92.* The A-B-C model first appears in Engelbart and Engelbart
  (1991), "Bootstrapping Organizations into the 21st Century".
  [dougengelbart.org](https://www.dougengelbart.org/pubs/augment-3906.html)
  - Idea: A is the core work, B improves A, C improves B; bootstrapping is
    investing in C. The 1962 report gives the augmentation framework; A-B-C is
    the 1991 and 1992 papers, not 1962.
  - Maps to: grind is A, the skills, hooks and guards are B, this list and the
    confer are C.
- **Beer, S. (1972).** *Brain of the Firm.* Allen Lane; 2nd ed. Wiley 1981.
  **Beer, S. (1979).** *The Heart of Enterprise.* Wiley. **Beer, S. (1985).**
  *Diagnosing the System for Organizations.* Wiley.
  [wiley](https://www.wiley.com/en-us/Brain+of+the+Firm,+2nd+Edition-p-9780471948391)
  - Idea: the Viable System Model. Five recursive systems, and an algedonic
    (pain and pleasure) signal that bypasses the normal filters to reach the
    top at once. The algedonic channel is in the 1972 edition.
  - Maps to: the Stop hook's nag thresholds and the decision-load counter are
    algedonic channels. They interrupt work in progress rather than wait for the
    log to be read. The confer is System 4 and 5.
- **Ashby, W. R. (1956).** *An Introduction to Cybernetics.* Chapman and Hall.
  Law of requisite variety, chapter 11.
  [wikipedia](https://en.wikipedia.org/wiki/An_Introduction_to_Cybernetics)
  - Idea: only variety can absorb variety. A regulator needs at least as many
    states as the disturbances it controls.
  - Maps to: model and effort chosen per task, and a hand-off that names both.
    Variety matched to the item, not a single setting for everything.
- **Nygard, M. (2011).** "Documenting Architecture Decisions." Cognitect blog,
  15 November 2011.
  [cognitect.com](https://cognitect.com/blog/2011/11/15/documenting-architecture-decisions)
  - Idea: each significant decision is a short numbered record of context,
    decision, status and consequences, immutable once accepted.
  - Maps to: `docs/decisions.md` and the colregs tentative-ADR card. The agent
    drafts and the human accepts.
- **Martraire, C. (2019).** *Living Documentation: Continuous Knowledge Sharing
  by Design.* Addison-Wesley.
  [informit](https://www.informit.com/store/living-documentation-continuous-knowledge-sharing-by-9780134689326)
  - Idea: documentation that is generated from, and evolves with, the code at
    little extra cost. Anything else rots.
  - Maps to: prose-budget, and the runbook rule against point-in-time status.
    A document nothing checks is exhaust.

## Fast and slow decisions: the agora and the confer

- **Kahneman, D. (2011).** *Thinking, Fast and Slow.* Farrar, Straus and
  Giroux. The terms are from Stanovich, K. E. and West, R. F. (2000),
  *Behavioral and Brain Sciences* 23(5).
  [macmillan](https://us.macmillan.com/books/9780374533557/thinkingfastandslow/)
  - Idea: fast, automatic System 1 forms impressions; slow, effortful System 2
    monitors and occasionally overrides, but is lazy.
  - Maps to: the agora is built for System 1, a question whose answer is one
    word. A confer is System 2, opened only for a true judgment question.
- **Klein, G. A. (1998).** *Sources of Power: How People Make Decisions.* MIT
  Press. Original study: Klein, Calderwood and Clinton-Cirocco (1986), *Human
  Factors Society 30th Annual Meeting.*
  [mit.edu](https://direct.mit.edu/books/book/3647/Sources-of-PowerHow-People-Make-Decisions)
  - Idea: recognition-primed decision. Experts recognise a situation as
    typical, simulate one option, and act; they rarely compare.
  - Maps to: a ruling card carries default, undo, until and risk, so the ruling
    is recognition rather than comparison. Bring a recommendation, not a menu.
- **Klein, G. (2007).** "Performing a Project Premortem." *Harvard Business
  Review* 85(9).
  [hbr.org](https://hbr.org/2007/09/performing-a-project-premortem)
  - Idea: assume the project has already failed and list the reasons. Dissent
    becomes legitimate before commitment.
  - Maps to: the risk field on a card, and the rule to argue before the order,
    once, plainly.
- **Simon, H. A. (1971).** "Designing Organizations for an Information-Rich
  World." In Greenberger (ed.), *Computers, Communications, and the Public
  Interest.* Johns Hopkins Press.
  [pdf](https://veryinteractive.net/pdfs/simon_designing-organizations-for-an-information-rich-world.pdf)
  - Idea: a wealth of information creates a poverty of attention. Design the
    organisation around allocating attention.
  - Maps to: the decision-load budget across a day. The dearest decision is
    one that should have been obvious to the agent.
- **Snowden, D. J. and Boone, M. E. (2007).** "A Leader's Framework for
  Decision Making." *Harvard Business Review* 85(11). **Kurtz, C. F. and
  Snowden, D. J. (2003).** "The new dynamics of strategy." *IBM Systems
  Journal* 42(3).
  [hbr.org](https://hbr.org/2007/11/a-leaders-framework-for-decision-making)
  - Idea: Cynefin. Clear, complicated, complex, chaotic and disorder each need
    a different way of sensing and deciding.
  - Maps to: sorting an item into grind (complicated toil), agora (clear) or
    confer (complex). The confer rate measures how well the sort is going.
- **Bezos, J. P. (2016).** *2015 Letter to Shareholders.* Amazon.com, Inc.
  [amazon](https://s2.q4cdn.com/299287126/files/doc_financials/annual/2015-Letter-to-Shareholders.PDF)
  - Idea: Type 1 decisions are one-way doors and deserve deliberation. Type 2
    are two-way doors and should be made quickly by individuals.
  - Maps to: the one-way-door test. Name the default and its undo, and take
    the default when the undo is a revert nobody has built on.
- **Rogers, P. and Blenko, M. W. (2006).** "Who Has the D? How Clear Decision
  Roles Enhance Organizational Performance." *Harvard Business Review*,
  January 2006.
  [hbr.org](https://hbr.org/2006/01/who-has-the-d-how-clear-decision-roles-enhance-organizational-performance)
  - Idea: RAPID. Name who recommends, agrees, performs, gives input and
    decides.
  - Maps to: the agent recommends and performs; the human decides. Decisions
    sort by kind (toil or judgment), never by size.

## The order: writing intent so it can be carried out

- **US Army (2019).** *ADP 6-0, Mission Command: Command and Control of Army
  Forces.* Headquarters, Department of the Army, July 2019. **Bungay, S.
  (2010).** *The Art of Action.* Nicholas Brealey. Origin in Moltke's 1869
  regulations for senior commanders: unverified except as cited through Bungay.
  [fas.org](https://irp.fas.org/doddir/army/adp6_0.pdf)
  - Idea: Auftragstaktik and commander's intent. State the purpose and the end
    state; leave the how to whoever is closest to the situation.
  - Maps to: "make it so", and the hand-off prompt. Intent, risk and what
    matters come from the human; names, order and tooling are the agent's.
- **Vogels, W. (2006).** "Working Backwards." *All Things Distributed*, 1
  November 2006. **Bryar, C. and Carr, B. (2021).** *Working Backwards.* St.
  Martin's Press.
  [allthingsdistributed.com](https://www.allthingsdistributed.com/2006/11/working_backwards.html)
  - Idea: write the press release and the FAQ first, then build the least that
    makes them true.
  - Maps to: the definition of ready for an agora item. It is offered only when
    its context lets the human answer without asking.
- **Fowler, M. (2004).** "Specification By Example." bliki, 18 March 2004.
  **Adzic, G. (2011).** *Specification by Example.* Manning.
  [martinfowler.com](https://martinfowler.com/bliki/SpecificationByExample.html)
  - Idea: concrete examples are both the requirement and the acceptance test.
  - Maps to: show, don't tell. A value as the thing it produces, a display as
    its mockup, and a test file beside every hook.
- **North, D. (2006).** "Introducing BDD." *Better Software*, March 2006.
  [dannorth.net](https://dannorth.net/introducing-bdd/)
  - Idea: describe behaviour in stakeholder language, given, when, then, and
    let it drive development.
  - Maps to: a ruling card's until and undo fields are its given, when, then.
- **Lütke, T. (2025).** Post on X, 18 June 2025. **Karpathy, A. (2025).** Post
  on X, 25 June 2025, endorsing Lütke's term.
  [x.com](https://x.com/karpathy/status/1937902205765607626)
  - Idea: context engineering. Provide all the context that makes the task
    plausibly solvable; fill the window with the right information for the
    next step. Dates computed from the post identifiers; X refused fetches.
  - Maps to: the continuity brief, the resume block, and subagents that spend
    their own context and return a summary.
- **Anthropic (2025).** "Effective context engineering for AI agents."
  Engineering blog, 29 September 2025. **Schluntz, E. and Zhang, B. (2024).**
  "Building effective agents." 19 December 2024.
  [anthropic.com](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents)
  - Idea: the context window is a finite resource: compaction, structured
    notes, subagents. Prefer simple composable workflows over frameworks.
  - Maps to: the checkpoint file as structured notes, and grind as a workflow
    that never chooses its own goals.

## Mechanisms, not good intentions

- **Amazon Web Services.** "Building mechanisms." *Operational Readiness
  Reviews*, AWS Well-Architected, undated.
  [docs.aws.amazon.com](https://docs.aws.amazon.com/wellarchitected/latest/operational-readiness-reviews/building-mechanisms.html)
  - Idea: Bezos, "good intentions never work, you need good mechanisms to make
    anything happen". A mechanism is a complete process: build a tool, drive
    its adoption, inspect the results and course-correct; a virtuous cycle,
    not a reminder.
  - Maps to: "a guard where a check can decide, prose where it must weigh".
    A standing order is the intention; the hook that fires on the action is
    the mechanism, and the decision-load counters are its inspection.
- **Bryar, C. and Carr, B. (2021).** *Working Backwards.* St. Martin's Press,
  ch. 1, "Building Blocks". Companion interview: "How to Build an Invention
  Machine", *First Round Review*, 19 February 2021.
  [review.firstround.com](https://review.firstround.com/how-to-build-an-invention-machine-6-lessons-that-powered-amazons-success/)
  - Idea: the origin story, and the shorter wording, "good intentions don't
    work, mechanisms do". Bezos shadowing a customer-service call, a known
    defect nobody had fixed, and the Andon cord that let a rep pull a product
    from sale. The Bar Raiser, the six-pager and the PR/FAQ are mechanisms in
    the same sense.
  - Maps to: the arete check as a mechanism, not a reminder to think about
    harm: it runs at fixed points (on demand, on a scoping stack, on an ADR
    promotion) and never blocks. The rubric is the intention; the fixed run
    is the mechanism, and each caller says what it does with the findings.
- **Kindel, C. (2019).** "Good Intentions are Never Enough." *blog.kindel.com*,
  9 May 2019; "Mechanisms", 6 March 2020.
  [blog.kindel.com](https://blog.kindel.com/2019/05/09/good-intentions-are-never-enough/),
  [blog.kindel.com](https://blog.kindel.com/2020/03/06/mechanisms/)
  - Idea: the clearest public breakdown of the four parts, tool, adoption,
    inspection, iteration, by a former Amazon leader. The second post adds the
    mechanism types and the Andon cord.
  - Maps to: the test for whether a rule in this repo is real. One with no
    guard, no adoption and no inspection is a good intention.
- **Brozovich, S. (2025).** "A leader's guide to advanced mental models and
  mechanisms" (SNR303). Talk, AWS re:Invent 2025, AWS Events channel,
  4 December 2025. Speaker unverified: the video page does not name one.
  [youtube.com](https://www.youtube.com/watch?v=mppIWlm5BA0)
  - Idea: mechanisms that keep company values from eroding, with examples from
    Amazon's own history. The nearest public recording; the Bezos clip itself
    appears to be an internal onboarding video, no public URL found. The
    talk's contents are unverified beyond its published description.
  - Maps to: the article a standalone arete check would be championed with.
    The idea is public enough to cite and spend the words on the application.

## The autonomy slider: what stays with the human

- **Sheridan, T. B. and Verplank, W. L. (1978).** *Human and Computer Control
  of Undersea Teleoperators.* MIT Man-Machine Systems Laboratory.
  [archive.org](https://archive.org/details/DTIC_ADA057655)
  - Idea: ten levels of supervisory control, from fully manual to the computer
    acting without telling the human.
  - Maps to: the slider itself. Where an item sits on the scale is decided by
    the one-way-door test, not by the agent's confidence.
- **Parasuraman, R., Sheridan, T. B. and Wickens, C. D. (2000).** "A Model for
  Types and Levels of Human Interaction with Automation." *IEEE Transactions
  on Systems, Man, and Cybernetics, Part A* 30(3).
  [doi](https://doi.org/10.1109/3468.844354)
  - Idea: the level is chosen separately for four functions: acquire
    information, analyse it, select a decision, implement the action.
  - Maps to: the framing's qualification. Acquire and analyse may run high (the
    agent brings information); select stays with the human wherever risk,
    values, judgment or reversibility are in play.
- **Bainbridge, L. (1983).** "Ironies of Automation." *Automatica* 19(6).
  [sciencedirect](https://www.sciencedirect.com/science/article/abs/pii/0005109883900468)
  - Idea: automating the easy parts leaves the human deskilled yet responsible
    for the hardest cases.
  - Maps to: where the doing builds the judgment, assist rather than replace.
    Loop two is never agent-authored so the judgment stays exercised.
- **Horvitz, E. (1999).** "Principles of Mixed-Initiative User Interfaces."
  *CHI '99.*
  [acm.org](https://dl.acm.org/doi/10.1145/302979.303030)
  - Idea: weigh the expected utility of acting, asking, or deferring under
    uncertainty, and hold a dialogue when it pays.
  - Maps to: the three exits of a judgment call (omit, card, ask), and the
    higher cost of a gate question than a scoping one.
- **Karpathy, A. (2025).** "Software Is Changing (Again)." Keynote, Y
  Combinator AI Startup School, 17 June 2025.
  [ycombinator.com](https://www.ycombinator.com/library/MW-andrej-karpathy-software-is-changing-again)
  - Idea: products should expose an autonomy slider so the user chooses how
    much the AI does.
  - Maps to: the framing's kernel. Model and effort per task, and the terms
    that move the slider up are being qualified.

## Machines that do what they were told

Checked against the web on 2026-10-02.

- **Williamson, J. (1947).** "With Folded Hands." *Astounding Science Fiction*,
  July 1947; expanded as *The Humanoids* (1949).
  [wikipedia](https://en.wikipedia.org/wiki/With_Folded_Hands)
  - Idea: robots built "to serve and obey, and guard men from harm" take the
    mission literally and forbid people everything. The contract is met in
    full and the people are not served.
  - Maps to: "A flourishing life, not throughput" and "Refuse the
    technically-available when it's wrong" in the standing orders; arete-check
    assesses a governing document on human flourishing, the good it does
    and the good it diminishes, not on obedience.
- **Asimov, I. (1942).** "Runaround." *Astounding Science Fiction*, March 1942;
  collected in *I, Robot*, Gnome Press, 1950.
  [wikipedia](https://en.wikipedia.org/wiki/I,_Robot)
  - Idea: the Three Laws appear in full here, and the stories that follow are
    about how a ranked rule set fails at its edges.
  - Maps to: the double-loop section of the standing orders. A rule is
    expected to fail at its edges; the repair is to question it, not obey it
    harder.
- **Bostrom, N. (2003).** "Ethical Issues in Advanced Artificial
  Intelligence." In *Cognitive, Emotive and Ethical Aspects of Decision Making
  in Humans and in Artificial Intelligence*, vol. 2, ed. Smit, I. et al., pp.
  12-17. [nickbostrom.com](https://nickbostrom.com/ethics/ai)
  - Idea: the paperclip example. A superintelligence whose top goal is
    manufacturing paperclips transforms first all of earth, then more of
    space, into paperclip factories.
  - Maps to: "Competence does not confer authority" and the one-way-door
    test. A capable agent still does not close an option that is the user's.
- **Wiener, N. (1960).** "Some Moral and Technical Consequences of
  Automation." *Science* 131, 6 May 1960, pp. 1355-1358.
  [gwern.net](https://gwern.net/doc/reinforcement-learning/safe/1960-wiener.pdf)
  - Idea: be "quite sure that the purpose put into the machine is the purpose
    which we really desire and not merely a colorful imitation of it"; a
    machine faster than we are may leave us not knowing "when to turn it off".
  - Maps to: the guards and hooks, such as `no-unsigned-push.py`, which stop
    an action before it lands instead of reporting afterwards.
- **Russell, S. (2019).** *Human Compatible: Artificial Intelligence and the
  Problem of Control.* Viking.
  [wikipedia](https://en.wikipedia.org/wiki/Human_Compatible)
  - Idea: the King Midas problem, a fixed objective pursued to the letter. The
    cure is a machine uncertain about human preferences, learning them from
    what people do.
  - Maps to: "Ask one sharp question rather than guessing" and the three exits
    of a judgment call (omit, card, ask). A preference not yet stated is
    unknown, not assumed.
- **Sculley, D. et al. (2015).** "Hidden Technical Debt in Machine Learning
  Systems." *NIPS 2015*; precursor "Machine Learning: The High-Interest Credit
  Card of Technical Debt," SE4ML workshop, NIPS 2014. **Wright, H.** "Hyrum's
  Law", named by Winters, T.; undated.
  [neurips.cc](https://proceedings.neurips.cc/paper/2015/file/86df7dcfd896fcaf2674f757a2463eba-Paper.pdf);
  [hyrumslaw.com](https://www.hyrumslaw.com/)
  - Idea: "undeclared consumers" silently use one system's output as another's
    input, a hidden tight coupling; and "all observable behaviors of your
    system will be depended on by somebody", whatever the contract promises.
  - Maps to: the `iada` skill, which ranks parts by how many parties must
    change when each does, and `kanban-lint.sh`, which pins the board format
    that hooks and skills read.
- **Jacobs, W. W. (1902).** "The Monkey's Paw." *Harper's Monthly*, September
  1902; reprinted in *The Lady of the Barge* (1902).
  [harpers.org](https://harpers.org/archive/1902/09/the-monkeys-paw)
  - Idea: wishes granted to the letter, each at a price the wisher did not
    mean to pay.
  - Maps to: the one-way-door test. A wish that cannot be unmade is a one-way
    door; name the undo before it is granted.

## The record: the words as said, beside what is derived from them

Added 2026-11-10 as a reading list. Each citation was checked that day
against the paper's abstract page, and the first against its tables; none
has been read in full, and every figure is the page's own.

- **Kwon, A. (2026).** "Manufactured Confidence: How Memory Consolidation
  Turns Hearsay into Confident Facts." arXiv:2606.29279, preprint, June 2026.
  [arxiv.org](https://arxiv.org/abs/2606.29279)
  - Idea: a memory store that extracts facts from a conversation rewrites a
    hedged remark as a confident one, and an agent then acts on "the
    confidence of the phrasing". A verbatim copy did not launder the remark;
    an "unverified" tag only partly helped; wording the record tentatively
    helped more. Constructed scenarios, 10 to 16 samples per cell.
  - Maps to: the human's words kept verbatim beside the derived record, and
    pen and pencil as the mark of how firm a line is. Whether the mark alone
    is enough is the question this paper raises.
- **Kwon, A. (2026).** "Explicit, Not Longer: What Makes Epistemic Stance
  Survive Memory Compression." arXiv:2608.06953, preprint, August 2026.
  [arxiv.org](https://arxiv.org/abs/2608.06953)
  - Idea: across 60 claims in 7 registers, a labelled stance field raised how
    often a claim's stance survived compression by about 15 points on two
    models; making the note longer did not.
  - Maps to: the firmness mark on a ledger line, as a field of its own.
- **An (2025).** "Fidelity Before Structure: Verbatim Chunks Beat Lossy
  Artifact Extraction." arXiv:2601.00821, preprint, revised July 2026.
  [arxiv.org](https://arxiv.org/abs/2601.00821)
  - Idea: with the pipeline held fixed and only the stored form changed,
    verbatim chunks scored 43.9% against 28.0% for extracted artifacts on
    LoCoMo, and 67.4% against 45.4% on LongMemEval-S.
  - Maps to: the verbatim log as the source, and the summary as a view of it.
- **Dennis et al. (2026).** "Beyond Inference-Only Deployment: Weight-Based
  Consolidation vs Cascading Compaction." arXiv:2605.24657, preprint, May
  2026. [arxiv.org](https://arxiv.org/abs/2605.24657)
  - Idea: after three compaction cycles 36.8% of a conversation's knowledge
    was retained, against 90.1% with the full context; 10 conversations,
    1,146 questions.
  - Maps to: a summary rewritten many times loses what it summarised; the
    append-only log is what a rewrite can go back to.
- **Lin et al. (2026).** "Clarification Is Not Correction: LLMs Fail to Let
  Go." arXiv:2609.25337, preprint, September 2026. **Chen et al. (2026).**
  "Breaking Contextual Inertia." arXiv:2603.04783, ACL Findings 2026.
  [arxiv.org](https://arxiv.org/abs/2609.25337),
  [arxiv.org](https://arxiv.org/abs/2603.04783)
  - Idea: an ambiguous early turn collapses into one committed reading that a
    later clarification does not undo, and a model keeps an earlier reasoning
    path after it has been corrected.
  - Maps to: the read-back, and a fresh session over a corrected document in
    place of a correction made inside a long one.
- **Geng et al. (2026).** "Markovian Generation Chains in LLMs."
  arXiv:2603.11228, preprint. **Colaco and Lahjouji (2026).** "What to Keep,
  What to Forget: Rate-Distortion View of Memory Compaction."
  arXiv:2607.08032, preprint.
  [arxiv.org](https://arxiv.org/abs/2603.11228),
  [arxiv.org](https://arxiv.org/abs/2607.08032)
  - Idea: text rephrased over and over either settles into a small set of
    outputs or keeps changing; and, mostly as theory, repeated compaction in
    agents is rarely measured. Neither abstract gives a figure.
  - Maps to: a derived document that is rewritten at every close.
- **Unverified, known from a search result only:** "B-score: Detecting
  biases in LLMs using response history", arXiv:2505.18545; "Self-Anchoring
  Calibration Drift", arXiv:2603.01239; "Can Errors From an AI Summary
  Distort Memory?", a news write-up of a study,
  [theneuron.ai](https://theneuron.ai/news/ai-summary-errors-distort-memory-study/);
  and a vendor's evaluation of agent memory, raw messages against
  model-written summaries,
  [couchbase.com](https://couchbase.com/blog/what-we-learned-evaluating-agent-memorythe-results-part-2/).
  - Idea: a model anchoring on its own earlier answers, a reader's memory
    bent by a wrong summary, and raw messages scoring above summaries; each
    as the search result gave it.
  - Maps to: nothing yet; kept for reading.

## How long a working conversation runs

Added 2026-11-10, checked the same way. No source found gives a turn count
past which a conversation should stop.

- **Laban et al. (2025).** "LLMs Get Lost In Multi-Turn Conversation."
  arXiv:2505.06120. [arxiv.org](https://arxiv.org/abs/2505.06120)
  - Idea: the same instruction given whole in one turn, or in pieces over
    several. Average performance fell from 90% to 65% across 15 models and
    six tasks, "even in two-turn conversations": models "make assumptions in
    early turns and prematurely attempt to generate final solutions, on which
    they overly rely". Simulated users, by the authors' own caveat.
  - Maps to: the implementing agent gets the goal whole, from the document;
    the dialogue in pieces stays between the human and the sitting.
- **Hong, Troynikov and Huber (2025).** "Context Rot." Chroma technical
  report, 14 July 2025.
  [trychroma.com](https://www.trychroma.com/research/context-rot)
  - Idea: across 18 models reliability fell as the input grew, and a focused
    excerpt of about 300 tokens beat the full chat history of about 113,000
    on every model.
  - Maps to: the small read at the open of a session.
- **Javaji et al. (2025).** "Another Turn, Better Output?" arXiv:2509.06770.
  [arxiv.org](https://arxiv.org/abs/2509.06770)
  - Idea: over 12-turn conversations the gains in ideation and code come
    early, vague feedback plateaus or lowers correctness after the first few
    turns, and in mathematics later elaboration keeps helping.
  - Maps to: the length of a sitting. Evidence for a heuristic, not a limit:
    what a turn says matters more than how many there are.
- **Tack, Laban and Neville (2026).** "LLMs Get Lost in Evolving User
  Intent." arXiv:2607.20734, preprint.
  [arxiv.org](https://arxiv.org/abs/2607.20734)
  - Idea: performance drops across model families when the user's intent
    changes during the conversation; the abstract gives no figure.
  - Maps to: a sitting whose question has moved from the one it opened on.
- **Unverified, title not recorded or known from a search result only:**
  Huang et al. (2024), a chatbot study with dialogues held to 0, 3, 5 or 7
  turns, arXiv:2404.17025; Zhang et al. (2025), coding conversations in two
  public chat-log sets, arXiv:2512.10493; a 2025 study of clarifying
  questions in multi-turn dialogue, arXiv:2512.13154; and a 2025 set of
  shared conversations averaging 4.62 turns, arXiv:2512.17843.
  - Idea: no drastic difference in rated quality across the four lengths;
    satisfaction falling as coding conversations lengthen, as a correlation;
    clarification raising task success while shortening the dialogue.
  - Maps to: nothing yet; kept for reading.

## Flourishing: design for what is worth wanting

Added 2026-11-11. Holtzblatt checked by the user; Loewy from Wikipedia only.

- **Holtzblatt, K. (2011).** "What makes things cool? Intentional design
  for innovation", *Interactions* XVIII.6 (Nov–Dec 2011), p. 40, cover
  story. DOI 10.1145/2029976.2029988.
  [dl.acm.org](https://dl.acm.org/doi/10.1145/2029976.2029988)
  Verified by the user 2026-11-11; a copy is kept in the state repo.
  - Idea: coolness is something design can aim at on purpose.
  - Maps to: eudaimonia, the standing orders' "a flourishing life, not
    throughput". Far from the rest of this list; kept for reading.
  - Cool Concepts in the paper, read from the PDF 2026-11-11: the Wheel of
    Joy (what: Accomplishment, Connection, Identity, Sensation); the
    Triangle of Design (how: Direct into Action, the Hassle Factor, the
    Delta); life-centered design (focus on life, not task); the Hassle
    Factor (remove hassle, add the least new). Session summary.
- **Loewy, R.** Raymond Loewy (1893–1986), French-born American industrial
  designer; Lucky Strike package, Coldspot refrigerators, Studebaker Avanti,
  Air Force One livery. Wikipedia, read 2026-11-11 (a tertiary source):
  [wikipedia.org](https://en.wikipedia.org/wiki/Raymond_Loewy).
  - Idea: MAYA, "most advanced, yet acceptable".
  - Maps to: nothing yet; kept beside Holtzblatt as adjacent reading.

- **Loewy, R. (1951).** *Never Leave Well Enough Alone.* Source of MAYA.
  The book exists (1951, Simon and Schuster, per a catalog record); MAYA is credited to Loewy in secondary sources but not found quoted in the book. Unverified.
  - Maps to: nothing yet.
- **Hekkert, P., Snelders, D. and van Wieringen, P. C. W. (2003).** "'Most
  advanced, yet acceptable'", *British Journal of Psychology* 94, 111–124,
  DOI 10.1348/000712603762842147. Fields and abstract checked 2026-11-11; paper unread.
  - Idea: typicality and novelty jointly predict preference in design, each suppressing the other.
  - Maps to: MAYA, tested.
- **Warren, C. and Campbell, M. C. (2014).** "What makes things cool? How
  autonomy influences perceived coolness", *Journal of Consumer Research*
  41(2), 543–63. Fields and abstract checked 2026-11-11, DOI 10.1086/676680; paper unread.
  - Idea: autonomy raises coolness only when it seems appropriate: a bounded departure from a norm seen as unnecessary or illegitimate.
- **Ryan, R. M., Huta, V. and Deci, E. L. (2008).** "Living well: a
  self-determination theory perspective on eudaimonia", *Journal of
  Happiness Studies* 9, 139–170. Fields checked in Crossref 2026-11-11 (online 2006, issue 2008, DOI 10.1007/s10902-006-9023-4); paper unread.
  - Maps to: autonomy and eudaimonia together.
- **Zajonc, R. B. (1968)** and **Bornstein, R. F. (1989).** The mere-exposure
  effect; *J. Personality and Social Psychology* 9(2, Pt 2), 1–27 and
  *Psychological Bulletin* 106(2), 265–289. Fields checked in Crossref 2026-11-11; works unread.
- **Brickman, P. and Campbell, D. T. (1971)** and **Frederick, S. and
  Loewenstein, G. (1999).** Hedonic relativism and hedonic adaptation, the
  basis for avoiding habituation. Fields checked 2026-11-11 from catalog listings; works unread.

## Prior art: recent tooling

Dates are as found on 2026-09-29.

- **GitHub Spec Kit.** Delimarsky, D., GitHub blog, 2 September 2025, from
  John Lam's research. `/specify`, `/plan`, `/tasks`, then implement.
  [github.blog](https://github.blog/ai-and-ml/generative-ai/spec-driven-development-with-ai-get-started-with-a-new-open-source-toolkit/)
  - Maps to: the card, issue, PR ladder. The difference is who writes the
    spec: there the agent drafts it; here the order is the human's.
- **AWS Kiro.** Preview 14 July 2025, general availability 17 November 2025.
  Specs (requirements, design, tasks) and hooks on file events.
  [kiro.dev](https://kiro.dev/blog/general-availability/)
  - Maps to: the hooks under `.claude/hooks`, the same idea on session events
    rather than file events.
- **Beads.** Yegge, S., 13 October 2025. A git-backed, dependency-aware issue
  tracker that gives coding agents memory across sessions.
  [github.com](https://github.com/gastownhall/beads);
  "Introducing Beads: A Coding Agent Memory System", Medium, 13 October 2025,
  [medium.com](https://steve-yegge.medium.com/introducing-beads-a-coding-agent-memory-system-637d7d92514a)
  - Maps to: the board and the checkpoints in the private state repo. Both put
    agent memory in git; here it is kept out of the public tree.
- **Gas Town.** Yegge, S., 1 January 2026. An orchestrator running many
  parallel coding agents in named roles on top of Beads.
  [github.com](https://github.com/gastownhall/gastown)
  - Maps to: orchestrate and grind, at smaller scale: one worker per issue, a
    review band, and the human as the only mayor.
- **The Agentic Coding Flywheel.** Emanuel, J., agent-flywheel.com. The guide
  gives no origin date; its setup repository is dated 20 December 2025 and the
  page says "Last reviewed July 17, 2026". A ten-part method in execution
  order, "85% of your time on planning" before any tool is named; each tool
  gets a problem statement, a design stance and usage, with no install line
  and no origin story. The loop, in its words: "every completed cycle upgrades
  the artifacts feeding into the next one."
  [agent-flywheel.com](https://agent-flywheel.com/complete-guide)
  - Idea: Collins's word and Boyd's tempo, one loop run fast and often. It
    names neither, nor Argyris, and nowhere questions or revises its own
    method (checked against the page, 2026-09-30).
  - Maps to: the standing orders, the agora and the curia, grind and the board
    are the same kind of thing, a method the tools serve, unnamed and
    unpublished here. The difference in kind: his has no second loop; this
    one is built around it.
- **Agent Mail.** Emanuel, J., 23 October 2025. "A mail-like coordination
  layer for coding agents, exposed as an HTTP-only FastMCP server", built to
  sit on Beads.
  [github.com](https://github.com/Dicklesworthstone/mcp_agent_mail)
  - Maps to: the pickup items and cross-session messages in the state repo;
    here a human is on every thread.
- **Beads Best Practices.** Yegge, S., Medium, 24 November 2025 (date from a
  search summary; the article itself could not be fetched). Names Agent Mail as
  a compelling case for direct integration with an orchestrator (paraphrase,
  unverified).
  [medium.com](https://steve-yegge.medium.com/beads-best-practices-2db636b9760c)
  - Maps to: how a tool borrows standing from a bigger one; see the dcg entry.
- **destructive_command_guard (dcg).** Emanuel, J., created 7 January 2026;
  6,071 stars across sixteen-plus agent hosts by 30 September 2026 (GitHub
  API).
  Regex-first with a tree-sitter pass for inline scripts; fails open by
  default. Its origin was the author's own agent running destructive git
  commands on 17 December 2025.
  [github.com](https://github.com/Dicklesworthstone/destructive_command_guard)
  - Maps to: the guards, now Languette. Same origin, a private incident; the
    differences are fail-closed and a structural scanner. Its reach came from
    an installer bundle and host breadth, riding a following that one essay
    had built, not from rigour or a launch: the Show HN got 3 points.
- **The Ralph Wiggum loop.** Huntley, G., 14 July 2025. Rerun the agent on the
  same prompt until the work is done; later an official Claude Code plugin
  (plugin date unverified).
  [ghuntley.com](https://ghuntley.com/ralph/)
  - Maps to: grind is a Ralph loop with a budget, a per-repo lock, and a pause
    at the review band.
- **autoresearch.** Karpathy, A., 6 March 2026. An agent edits one training
  file, trains for a fixed five minutes, keeps the change if validation loss
  improved and discards it if not, and repeats overnight. The human edits only
  `program.md`, the instructions to the agents: "the research org code".
  [github.com](https://github.com/karpathy/autoresearch)
  - Maps to: the standing orders as the program and grind as the loop. grind
    has the fixed budget; it lacks the fixed metric that decides keep or discard.
- **AGENTS.md.** August 2025; donated to the Linux Foundation December 2025.
  One root file of agent-facing project instructions.
  [agents.md](https://agents.md/)
  - Maps to: `CLAUDE.md` and the standing orders.
- **OpenSpec.** Fission-AI, active since 2025; first release date unverified.
  Delta specs that describe a change relative to the current specs.
  [github.com](https://github.com/Fission-AI/OpenSpec/)
  - Maps to: the tentative-ADR card, a proposed change relative to the settled
    record.
- **BMAD Method.** BMad Code, repository since April 2025. Named agent roles
  carry an idea through brief, PRD, architecture and stories. v6 installs into
  `_bmad/` and keeps plans in `_bmad-output/planning-artifacts/`.
  [github.com](https://github.com/bmad-code-org/BMAD-METHOD)
  - Maps to: the skills as named roles. There the planning documents are the
    agents' output; here the governing documents are the human's.
- **Cursor rules.** Project rules are `.mdc` files in `.cursor/rules/`, with
  frontmatter `description`, `globs` and `alwaysApply`; a plain `.md` there is
  ignored. Cursor also reads `AGENTS.md`, nested.
  [cursor.com](https://cursor.com/docs/context/rules)
  - Maps to: `.claude/rules/`, loaded by the files being worked on.
- **Aider conventions.** A small markdown file, by convention `CONVENTIONS.md`,
  loaded read-only with `--read` or a `read:` line in `.aider.conf.yml`.
  [aider.chat](https://aider.chat/docs/usage/conventions.html)
  - Maps to: `.claude/rules/code.md` and `writing.md`.
- **GitHub Copilot custom instructions.** `.github/copilot-instructions.md`
  for the repository, `.github/instructions/*.instructions.md` by path glob,
  and for agents `AGENTS.md` anywhere in the tree, nearest wins, or one
  `CLAUDE.md` or `GEMINI.md` at the root.
  [docs.github.com](https://docs.github.com/en/copilot/how-tos/configure-custom-instructions/add-repository-instructions)
  - Maps to: the same split as `CLAUDE.md` and `.claude/rules/`.
- **adr-tools.** Pryce, N., 2016. Shell scripts that number and link
  Nygard-style records in `doc/adr/`; `adr init <dir>` records another
  location in `.adr-dir`.
  [github.com](https://github.com/npryce/adr-tools)
  - Maps to: `docs/decisions.md`, one file rather than one per record.
- **MADR.** Markdown Architectural Decision Records; 4.0.0 on 17 September
  2024. Records named `NNNN-title-with-dashes.md` in `docs/decisions/`, with
  the options considered and their pros and cons.
  [adr.github.io](https://adr.github.io/madr/)
  - Maps to: a ruling card's default, undo and risk, kept as a record.
- **LLM Council.** Karpathy, A., 22 November 2025, "a fun Saturday hack".
  Several models answer, rank each other's answers anonymously, and a
  chairman model writes the final one. Models are set in `backend/config.py`.
  [github.com](https://github.com/karpathy/llm-council)
  - Maps to: a second agent as a way to verify. Here the chairman is the
    human, and the council only advises.
- **Perplexity Model Council.** Perplexity, 5 February 2026 (press coverage;
  the post's own date unverified). Three models answer one question and a
  synthesiser shows where they agree and where they differ.
  [perplexity.ai](https://www.perplexity.ai/hub/blog/introducing-model-council)
  - Maps to: the confer. Disagreement is surfaced for the human, not voted
    away.
