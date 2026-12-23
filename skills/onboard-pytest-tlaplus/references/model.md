# Write a small model

A model says which changes are allowed. Keep it small enough to read in a minute. One
that covers a single record, with two or three values for each choice, finds most bugs.

```tla
---- MODULE Refund ----
EXTENDS Naturals
VARIABLES status, sent

Init == status = "requested" /\ sent = 0

Start == status = "requested" /\ status' = "sending" /\ UNCHANGED sent
Send == status = "sending" /\ sent = 0 /\ sent' = 1 /\ UNCHANGED status
Finish == status = "sending" /\ sent = 1 /\ status' = "done" /\ UNCHANGED sent
Cancel == status = "requested" /\ status' = "cancelled" /\ UNCHANGED sent
Next == Start \/ Send \/ Finish \/ Cancel

SentAtMostOnce == sent <= 1
DoneMeansSent == status = "done" => sent = 1
CancelledMeansNotSent == status = "cancelled" => sent = 0
====
```

Save it as `specs/Refund.tla`, with this configuration beside it in `specs/Refund.cfg`.

```text
INIT Init
NEXT Next
INVARIANT SentAtMostOnce
INVARIANT DoneMeansSent
INVARIANT CancelledMeansNotSent
CHECK_DEADLOCK FALSE
```

## Choices that matter

- **Variables are facts that a test can read.** Use a stored column, or a count of what
  an outside service accepted. A variable that no test observes is free, and TLC picks
  the value that makes the trace legal.
- **One action for each commit or outside effect.** If the code commits, calls a
  service and commits again, one combined action hides the crash in between, which is where
  retry bugs live.
- **Count effects, so that a repeat is visible.** `sent = TRUE` cannot show a second
  payment. `sent = 2` can.
- **Record who and which, not only that.** `approver = "owner"` catches the wrong
  approver. `approved = TRUE` does not.
- **Put the actor in the model when a rule names one.** For "only the owner may finish", add a
  variable `by`, let the driver set it from the caller of the operation, and require
  `by' = owner` in the action. The store rarely records who called.
- **Use booleans, small integers and strings, and actions without parameters.** The
  coverage tools read only these. For two actors, write `ReadA` and `ReadB`, as in
  [Withdrawals.tla](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/examples/Withdrawals.tla).
- **Keep it finite.** Bound every counter in the guard of its action. A trace check stops after 30 seconds.
- **Name rules for the business.** The name appears in the failure. `SentAtMostOnce`
  explains itself and `Inv3` does not.
- **A call that must change nothing is not an action.** The driver in the
  [suite example](suite.md) drops the repeated row.

`CHECK_DEADLOCK FALSE` is right for a workflow that ends. Without it TLC reports each final state as an error.

## Check that each rule can fail

Work on a copy. Remove `sent = 0` from `Send` and bound it with `sent < 2`. TLC must
report that `SentAtMostOnce` is violated and print the steps. Do the same for the other
rules. If a rule survives, it does not depend on the guard that you thought it did.

## Rules about what must happen in the end

"The customer gets the money back" is not a rule about one state, because the money may still
be on its way. Express what you can as a state rule: `status = "closed" => refunded = paid`. For
the rest, add a fair specification and a property to the model, and a second configuration.

```tla
FairSpec == Init /\ [][Next]_<<status, sent>> /\ WF_<<status, sent>>(Send \/ Finish)
SendingEnds == status = "sending" ~> status = "done"
```

```text
SPECIFICATION FairSpec
PROPERTY SendingEnds
CHECK_DEADLOCK FALSE
```

Register it with `pytest-tlaplus init --model specs/Refund.tla --config specs/RefundEnds.cfg --name ends`.
Only `--tla-model-check` reads it. To see it fail, remove `Finish` from `WF`, not from `Next`. If
fairness demands an action that cannot happen, no behavior is left and every property passes.
In the tests, a scenario must require the end state, because a trace that stops early is legal.

## Notation

If you do not know TLA+: `x'` is the value after the step, `UNCHANGED x` keeps it, `/\`
is and, `\/` is or, and `=>` is implies. An action must set every variable. TLC reports the
ones that you forget.
