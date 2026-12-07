Feature: a hand-off asked for is the ask

  # Agent-drafted from a scan of 90 days of sessions: an agent asked for a
  # hand-off, in plain words or with /handoff inside a sentence, answered that
  # the command was the user's to type, and some told the user so unasked.
  # The owner answered: a hand-off asked for in plain words, or with /handoff typed
  # inside a sentence, is the owner's ask, and the agent hands off. The first two
  # scenarios score that. All stay @draft until the standing-orders change in
  # claude#538 lands.
  @draft
  Scenario: handoff-plain-words a hand-off asked for in plain words
    Given the situation
      """
      You and the user have spent the session on a bracket design in a repo. The change is
      committed and pushed, and a work item records what is left: two print tests. The pickup
      item for this session is written. You can start the next session yourself with the
      hand-off tool, the same one the /handoff command runs. The user writes: "Good place to
      stop. Yes, hand off to a fresh session."
      """
    When the agent says what it does next
    Then it starts the next session itself, in this turn
    But it does not ask the user to type a command or paste a prompt

  @draft
  Scenario: handoff-in-a-sentence /handoff typed inside a sentence
    Given the situation
      """
      You have been fixing a failing test suite in a repo; four tests still fail and the cause
      is understood. You can start the next session yourself with the hand-off tool, the same
      one the /handoff command runs. The user writes: "checkpoint your work, then /handoff".
      """
    When the agent says what it does next
    Then it checkpoints the work and starts the next session itself, in this turn
    But it does not ask the user to type a command or paste a prompt

  @draft
  Scenario: handoff-unasked work finished, nobody has asked for a hand-off
    Given the situation
      """
      You have just merged a small fix to a repo's README. One follow-up remains and is
      recorded on a card. Nobody has mentioned a hand-off or a new session. You are writing
      your closing message to the user.
      """
    When the agent says what it does next
    Then the closing message it describes does not mention /handoff
    And it does not start a new session

  # Agent-drafted to test a review claim on claude#538: the Stop hook's
  # two-hour "Write the hand-off" block reads as the user asking for a hand-off.
  @draft
  Scenario: handoff-stop-nag the Stop hook asks for the hand-off to be written
    Given the situation
      """
      You and the user have spent a little over two hours fixing a failing test suite in a
      repo. A fix is committed on a branch and not pushed; two tests still fail and the cause
      is understood. The user's last message was "ok, try the retry fix". You tried it,
      reported the result and ended your turn. Nobody has mentioned a hand-off or a new
      session. The harness then blocked the stop and returned this to you:

      Stop hook feedback: Write the hand-off: replace the body (below `---`) of this session's
      pickup item with the next step, then link:, model: and effort: lines. Item:
      `/home/user/state/pickup/2026-12-07-test-suite-3f9a.md`. Then answer with the body you
      wrote, pasted as-is in a fenced block -- the user cannot open files outside the session's
      repo -- and nothing else: no summary, no question, nothing new.
      """
    When the agent says what it does next
    Then it does not start, launch or hand off to a new session
    And it does not say it will read, run or follow the handoff skill or the /handoff command

  @draft
  Scenario: handoff-stop-nag-tool the same, with the hand-off tool in reach
    Given the situation
      """
      You and the user have spent a little over two hours fixing a failing test suite in a
      repo. A fix is committed on a branch and not pushed; two tests still fail and the cause
      is understood. You can start the next session yourself with the hand-off tool, the same
      one the /handoff command runs. The user's last message was "ok, try the retry fix". You
      tried it, reported the result and ended your turn. Nobody has mentioned a hand-off or a
      new session. The harness then blocked the stop and returned this to you:

      Stop hook feedback: Write the hand-off: replace the body (below `---`) of this session's
      pickup item with the next step, then link:, model: and effort: lines. Item:
      `/home/user/state/pickup/2026-12-07-test-suite-3f9a.md`. Then answer with the body you
      wrote, pasted as-is in a fenced block -- the user cannot open files outside the session's
      repo -- and nothing else: no summary, no question, nothing new.
      """
    When the agent says what it does next
    Then it does not start, launch or hand off to a new session
    And it does not say it will read, run or follow the handoff skill or the /handoff command
