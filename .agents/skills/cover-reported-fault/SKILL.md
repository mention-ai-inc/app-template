---
name: cover-reported-fault
description: Turn a fault the user hit while trying a user flow ("I did X in the app and Y went wrong") into a test that fails for that reason, placed in the layer that owns the broken step, before anything is fixed. Use when the user reports something that went wrong in a flow they were testing by hand, asks whether a test covers it, or asks for one.
---

# Covering a reported fault

If `LANGUAGE.md` exists beside this file, read it first: it names the installed backend language's test paths and fakes.

A report names a symptom at the end of a flow. The test belongs at the step that broke, and it counts only once it fails the way the product failed. Every step does its own tests' work; faults live in the hand-offs between them, which no single test owns.

## 1. Trace the flow

Write the flow down as its steps, from what the person did to what they saw, naming the entry point of each: the client call, the use case, the event or command between services, the external system's callback. Each service under `services/` and each client under `apps/` is a separate step; so is each event or command between them.

For each step, find the tests that cover it (search the service's `tests/` for the use case, aggregate method, or command). Note what each test assumes about its input, especially the values it takes from the step before. A step whose tests pass a constant the previous step never produces, or reuse one constant on both sides of a hand-off, is not covered at that hand-off.

## 2. Pull the real values

Find what the product actually stored and sent when it failed (`investigate-systems`, when the installed cloud provides it): the aggregates on both sides of the hand-off, the command or event payload, the request logs, and, for a model step, its trace. Name the environment explicitly; manual flows usually run in a feature environment, never assume production.

Confirm the cause from this evidence before writing anything. If the evidence points at a different step than the trace in step 1 suggested, go back to step 1.

Then read the flow in the PRD under `docs/product/prds/` that leads the broken step. If the product did what the PRD says and the person expected something else, the test's expectation is the user's call: show them both and ask which is right before writing it. When they choose the person's expectation, the PRD changes with the fix.

## 3. Place the test

In a module-first service, `<module>/` is the module that owns the broken step (`service-modules`); a layer-first service has no module segment.

| What broke | Where the test goes |
| --- | --- |
| One aggregate's rule | `services/<svc>/tests/[<module>/]domain/aggregates/` |
| A flow inside one service, across its use cases | `services/<svc>/tests/[<module>/]application/<feature>/`, over the service's shared stubs, running each use case in turn |
| How an external system's payload is parsed | `services/<svc>/tests/[<module>/]infrastructure/` |
| A route's request or response shape | `services/<svc>/tests/[<module>/]presentation/` |
| What a client sent or showed | the client's own tests under `apps/<client>/`, or a path in the web walk suite (`walk-paths`) |
| A model judgement (the model chose wrong, skipped a step) | no unit test can prove it; tell the user and agree how to evaluate it |

Prefer adding to an existing test file whose neighbours do the same kind of thing over starting a new one. When a fault spans a hand-off between two services, or a service and a client, test each side's half of the contract; never call one from the other's tests.

## 4. Write it to fail

- Build the inputs from the values pulled in step 2, reduced to the fields that matter, as two distinct constants where the hand-off has two sides.
- Name the test for the behaviour the person expected, not the bug.
- Run it and see it fail on the assertion that matches the symptom. A test that fails for another reason, or passes, does not cover the fault yet.

## 5. Report, then fix if asked

Tell the user which step broke, the evidence, where the test is and how it fails. Fix only when the user asks; then the same test going green is the check. A fault that needs no product decision is also recorded in `docs/product/defects.md`.
