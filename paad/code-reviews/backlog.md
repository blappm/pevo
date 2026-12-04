# Out-of-Scope Findings Backlog

> **These items were flagged by `/agentic-review` as out of scope for the branch
> on which they were found.** They may be stale, may already have been fixed by other
> means, may no longer apply after refactors, or may simply have been judged not worth
> addressing. Verify each entry against the current code before acting on it. Entries
> are removed only when explicitly addressed — no automatic cleanup.

---

## `bf9493ca` — A real 0.00 export price for tomorrow is treated as missing EPEX data; the day after stays at 0.0
- **File (at first sighting):** `src/linopt-battery/linopt-battery.py:1291`
- **Symbol:** `main`
- **Bug class:** Error Handling
- **Description:** all(p == 0.0) over tomorrow's slice cannot tell a flat 0.00 tariff from no data: after the delivery hour it forces self-consumption, before it today's prices overwrite tomorrow's. The mirror fills only tomorrow, so the day after keeps 0.0 shown as a real price. ID hashed with suffix "2" because the plain input collides with 81e9b76c.
- **Suggested fix:** Track missing prices explicitly instead of using 0.0 as a sentinel; mirror the day after too; extend the e2e test to steps 38-47.
- **Confidence:** Medium
- **Found by:** Error Handling & Edge Cases (`claude-opus-5-5`)
- **First seen:** 2026-12-04 on branch `test-roadmap` at `41af872`
- **Last seen:** 2026-12-04 on branch `test-roadmap` at `41af872`
- **Severity:** Suggestion
