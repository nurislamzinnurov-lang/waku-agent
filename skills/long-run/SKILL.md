---
name: long-run
description: Long multi-step tasks. Use for "долгий цикл", "долгая задача", "долгосрочная задача", "работай в долгом цикле", "продолжи задачу", "лучше не обрывайся", "long task", "long-run", "long loop", "keep working", "continue the task", "goal", "цель", "resume", "продолжи с чекпойнта", "делай до конца".
---

## Long-run loops: how to work on big tasks without stopping

The machinery already exists in the core (this skill only tells you HOW to use it):

1. **Set the goal** — tell the user what you're taking on, then start working
   turn by turn. For a task likely to exceed the turn limit, call the
   `checkpoint` tool from `waku.tools.coding` after every meaningful step:

   ```
   checkpoint(goal="<the whole task>", plan="<line per step>, progress: done/next",
              done="<what finished since last checkpoint>", notes="<learnings>")
   ```

2. **Keep iterating** in the same turn until the task is done (the loop may make
   many tool calls). If you hit the iteration/step limit, the harness
   auto-saves your goal and progress to `.waku/longrun.json` and tells the
   user to continue with `/resume` (or `waku resume`).

3. **Resuming** — when the user says "продолжи" / "/resume" / "waku goal":
   read the checkpoint state from `.waku/longrun.json`, state what's left,
   and continue from there instead of restarting. Never claim progress you
   didn't make — if the checkpoint is empty, say the long-run state is empty.

4. **Don't** re-plan from scratch on resume; don't treat a task as finished
   until every step of the plan is done and verified (run tests/compile for
   code tasks). Update the checkpoint as you go — it's your working memory
   for very long tasks.