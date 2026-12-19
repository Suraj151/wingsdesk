"""The real "Enable full access?" question of Codex 0.179 in three window sizes, over older text."""
import unittest

from wingsdesk.approvals import requests
from wingsdesk.approvals.codex_live_permissions import _full_warning, full_question, menu_open

REAL_A = """\
    1
    the quick brown fox jumps over the lazy dog and then runs back home to sleep
    2
    the quick brown fox jumps over the lazy dog and then runs back home to sleep
    3
    the quick brown fox jumps over the lazy dog and then runs back home to sleep

      Enable full access?                                                   leep
      When Codex runs with full access, it can edit any file on your
      computer and run commands with network, without your approval.        leep
      Exercise caution when enabling full access. This significantly
      increases the risk of data loss, leaks, or unexpected behavior.       leep

                                                                            leep
    › 1. Yes, continue anyway  Apply full access for this session
      2. Cancel                Go back without enabling full access         leep

      enter select · esc back
  Worked for <1s • 8:21 PM

────────────────────────────────────────────────────────────────────────────────
› Ask Codex to do anything
────────────────────────────────────────────────────────────────────────────────
  GPT-6.3-Astra low · ~/shop"""
REAL_B = """\

  >_ OpenAI Codex (v0.179.0-alpha.5.1)
     ~/shop

⚠ Heads up, you have less than 25% of your weekly limit left. Run /status for a breakdown.

• You ran for i in 1 2 3 4 5 6 7 8 9; do echo the quick brown fox jumps over the lazy dog and then runs back home to
  │ sleep $i; done
  └ the quick brown fox jumps over the lazy dog and then runs back home to sleep 1
    the quick brown fox jumps over the lazy dog and then runs back home to sleep 2
    the quick brown fox jumps over the lazy dog and then runs back home to sleep 3
    the quick brown fox jumps over the lazy dog and then runs back home to sleep 4
    the quick brown fox jumps over the lazy dog and then runs back home to sleep 5
    the quick brown fox jumps over the lazy dog and then runs back home to sleep 6
    the quick brown fox
    the quick brown fox   Enable full access?
    the quick brown fox   When Codex runs with full access, it can edit any file on your
                          computer and run commands with network, without your approval.
  Worked for <1s • 8:21   Exercise caution when enabling full access. This significantly
                          increases the risk of data loss, leaks, or unexpected behavior.


                        › 1. Yes, continue anyway  Apply full access for this session
                          2. Cancel                Go back without enabling full access

                          enter select · esc back










────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
› Ask Codex to do anything
────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
  GPT-6.3-Astra low · ~/shop"""
REAL_C = """\
  left. Run /status for a breakdown.

• You ran for i in 1 2 3 4 5 6 7 8 9; do echo the quick
  │ brown fox jumps over the lazy dog and then runs back
  │ home to sleep $i; done
  └ the quick brown fox jumps over the lazy dog and then
    runs back home to sleep 1
                                                      en
    Enable full access?
    When Codex runs with full access, it can edit     en
    any file on your computer and run commands with
    network, without your approval. Exercise caution  en
    when enabling full access. This significantly
    increases the risk of data loss, leaks, or        en
    unexpected behavior.
                                                      en

  › 1. Yes, continue anyway  Apply full access for    en
                             this session
    2. Cancel                Go back without enabling en
                             full access
                                                      en
    enter select · esc back

  Worked for <1s • 8:21 PM

────────────────────────────────────────────────────────
› Ask Codex to do anything
────────────────────────────────────────────────────────
  GPT-6.3-Astra low · ~/shop"""


class RealQuestion(unittest.TestCase):
    def test_old_text_beside_it_does_not_matter(self):
        for screen in (REAL_A, REAL_B, REAL_C):
            self.assertTrue(_full_warning(screen))
            self.assertTrue(menu_open(screen))
            self.assertEqual(requests.visible_request("codex", screen), requests.QUESTION)

    def test_wide_characters_beside_it(self):
        row = "    the quick brown fox   When"
        self.assertIn(row, REAL_B)
        self.assertTrue(_full_warning(REAL_B.replace(row, "    the quick 日本語 fox  When".replace("fox  ", "fox   "))))

    def test_every_word_counts(self):
        for old, new in (("any file", "some file"), ("this session", "all sessions"), ("your approval", "approval"),
                         ("enter select", "enter accept"), ("Yes, continue", "Yes, always"), ("caution", "care")):
            self.assertIn(old, REAL_B)
            self.assertIsNone(full_question(REAL_B.replace(old, new)), old)

    def test_selected_answer(self):
        other = REAL_A.replace("› 1.", "  1.").replace("  2. Cancel", "› 2. Cancel")
        self.assertEqual(full_question(other), "2")
        self.assertEqual(full_question(REAL_A.replace("› 1.", "  1.")), "")
        self.assertFalse(_full_warning(other))

    def test_an_old_picture_of_it_is_no_question(self):
        self.assertIsNone(full_question(REAL_A + "\n• Working"))
        self.assertIsNone(full_question(REAL_A.split("────")[0] + "\n• Codex answered something"))
        self.assertIsNone(full_question("no question"))


if __name__ == "__main__":
    unittest.main()
