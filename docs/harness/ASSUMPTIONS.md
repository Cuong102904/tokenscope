# ASSUMPTIONS

Agents append here when a design choice rests on something they could not verify from the repo or
official docs. One line each: date, assumption, how to check it, what breaks if it is wrong.
The owner reads this list instead of every spec. Prefer the reversible option when unsure.

<!-- Format: - YYYY-MM-DD [task-id] ASSUMPTION: … | CHECK: … | IF WRONG: … -->
- 2026-12-09 [limits-refresh] ASSUMPTION: Claude Code status line JSON exposes no per-model weekly limits | CHECK: status line docs / a real snapshot | IF WRONG: option C could be unrestricted
- 2026-12-09 [limits-refresh] ASSUMPTION: `claude -p /usage` may count against quota | CHECK: Anthropic docs / measure usage before and after | IF WRONG: B could ask more often
- 2026-12-09 [limits-refresh] ASSUMPTION: no public source exists for limits of accounts not signed in | CHECK: read origin/docs/multi-account-design | IF WRONG: option E becomes feasible
- 2026-12-09 [limits-refresh] ASSUMPTION: re-identifying the Claude account every 1 h avoids misattributed readings | CHECK: switch-while-warm test | IF WRONG: readings stored under the old sha8
