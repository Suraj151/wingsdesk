# From a bug report to a code review

1. Link the repository under **Workspaces**. For this example, name it `shop`.
2. Send `@claude reproduce the incorrect cart total in #shop and add a failing test`.
3. Ask the agent to fix the calculation and run the test again.
4. Reply with `@codex review the changes in #shop and check the empty cart case`.
5. Open the [review](features/reviews.md), inspect the changed lines and check the test results before committing.

[Track the fix as a job](features/jobs.md) · [Share with teammates](features/team-work.md) · [User guide](GUIDE.md)
