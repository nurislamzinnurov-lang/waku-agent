---
name: parallel-work
description: Fan out big jobs to sub-agents. Use when a task splits into independent chunks: analyze many files/folders, review several things at once, big multi-part research, delegate, параллельно, одновременно.
---

## Instructions

1. Split the job into INDEPENDENT self-contained chunks (max 8). Each chunk
   must be understandable WITHOUT conversation context.
2. One shot per chunk: call delegate_parallel ONCE with all tasks - not
   delegate_task in a loop.
3. Each sub-agent gets: exact goal, target paths, what to return (summary
   under 200 words), and role ("explore" for read-only recon, "implement"
   for code changes, "review" for critique).
4. While they run, do useful serial work yourself; merge results at the end.
5. Report per-chunk OK/FAIL lines, then one merged conclusion.

## Edge cases

- Chunk needs earlier chunk's result -> it is NOT parallel; do it yourself
  after the fan-out returns.
- Sub-agent failed -> retry once alone via delegate_task with role=implement;
  if still failing, say which chunk failed and why.