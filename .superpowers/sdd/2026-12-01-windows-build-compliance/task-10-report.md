# Task 10 report

Files: README.md, README.fr.md ("Automatic mode" / "Mode automatique", now five bullets: when, what it does, never, what it logs for skipped versions, failures), CLAUDE.md (layout rows for the Windows build modules and tests, windowsbuild.json + MARKER sentence, item 9 of "What only a real tenant can settle").
Checked in code: 24 h gate and permission gate (dailycheck), manual mode reads nothing (WindowsBuildCheck.run), history line `automatic` + `by` = session.login, SKIPPED texts, _writable (unmarked: WARNING, missing: INFO, nothing written), failure log via reason() (HTTP status + code).
Unverified claim: "switching to automatic applies nothing at once" rests on windowsbuildweb having no apply call on settings save (grep only, no test run).
Checks: test_locales 4 passed, ruff clean.
