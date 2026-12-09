## Fix the mechanism; never build beside it without saying so

When the thing a task relies on turns out not to do what the task needs (a shared helper, a kernel function, a pipeline step, an assumption in the request), that discovery is the real finding. The fix belongs in the mechanism, where every caller gets it. Building a second path beside it leaves the gap in place for everyone else and adds one more thing to maintain.

```
# wrong: the shared log context turned out not to reach the log backend, so one use case emits its own record
add_log_context(duration_seconds=seconds)
emit_log_record("note summarized", duration_seconds=seconds)

# right: the shared log context is fixed to reach the backend, so every field of every service is queryable
add_log_context(duration_seconds=seconds)
```

### What to do when a premise is false

1. **Stop building.** Do not finish the task on top of the workaround first.
2. **Find out why** the mechanism falls short and what fixing it there would take.
3. **Fix it there** when the fix is within the same kind of change (same repo, no deploy or data risk beyond the task's own). A wider diff in the right place beats a small one in the wrong place.
4. **Otherwise ask.** If the proper fix is risky, large, or someone else's to decide, put the choice to the user before writing the workaround: what is broken, the proper fix and its cost, the workaround and what it leaves broken.

A workaround is acceptable only when the user has chosen it. It is never the default because the task was described as small.

### Signs you are working around something

- A second way to do what an existing helper already claims to do (a direct SDK call beside the wrapper, a new record beside the log context, a copy of a query beside the repository).
- A special case in one caller for a gap every caller has.
- A brief or ticket assumption you found to be wrong, and a design that quietly routes around it.
- The sentence "X does not do Y, so I also …".

### Reporting

Any report, to the user or from a subagent, opens with what did not go as the request assumed: false premises, deviations from the brief, and anything built as a workaround, each named as such with what it leaves unfixed. These come before the summary of what was done, not inside it as a design detail.

### Delegating

- A brief to a subagent states the outcome wanted, not the mechanism to use, and says: if something this brief assumes is false, stop and report it before building.
- Whoever receives a subagent's report owns its choices. A report that says the brief's assumption was wrong, or that something was added "also" or "instead", is a decision to make before the work is accepted: fix the mechanism, or take the choice to the user. Relaying it as a finding is not making that decision.

### Review checklist

- Does the change add a parallel path to something a shared helper is meant to do?
- Did the work discover that a helper, rule, or assumption was wrong, and is that fixed at its source or raised with the user?
- Does the report name every deviation and workaround before anything else?
