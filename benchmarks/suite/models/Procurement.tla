---- MODULE Procurement ----
\* Purchase order lifecycle with multi-approver sign-off, partial receipts and
\* invoice matching. The constants scale the reachable state space.
EXTENDS Naturals
CONSTANTS MaxLines, Quantity, Required
VARIABLES status, lines, approvals, received, billed

vars == <<status, lines, approvals, received, billed>>
Ordered == lines * Quantity

Init == /\ status = "draft"
        /\ lines = 0
        /\ approvals = 0
        /\ received = 0
        /\ billed = 0

AddLine == /\ status = "draft"
           /\ lines < MaxLines
           /\ lines' = lines + 1
           /\ UNCHANGED <<status, approvals, received, billed>>

RemoveLine == /\ status = "draft"
              /\ lines > 0
              /\ lines' = lines - 1
              /\ UNCHANGED <<status, approvals, received, billed>>

Submit == /\ status = "draft"
          /\ lines > 0
          /\ status' = "submitted"
          /\ UNCHANGED <<lines, approvals, received, billed>>

Approve == /\ status = "submitted"
           /\ approvals < Required
           /\ approvals' = approvals + 1
           /\ status' = IF approvals + 1 = Required THEN "approved" ELSE "submitted"
           /\ UNCHANGED <<lines, received, billed>>

Reject == /\ status = "submitted"
          /\ status' = "rejected"
          /\ UNCHANGED <<lines, approvals, received, billed>>

Revise == /\ status = "rejected"
          /\ status' = "draft"
          /\ approvals' = 0
          /\ UNCHANGED <<lines, received, billed>>

Place == /\ status = "approved"
         /\ status' = "ordered"
         /\ UNCHANGED <<lines, approvals, received, billed>>

Receive == /\ status = "ordered"
           /\ received < Ordered
           /\ received' = received + 1
           /\ UNCHANGED <<status, lines, approvals, billed>>

Bill == /\ status = "ordered"
        /\ billed < received
        /\ billed' = billed + 1
        /\ UNCHANGED <<status, lines, approvals, received>>

Close == /\ status = "ordered"
         /\ billed = Ordered
         /\ status' = "closed"
         /\ UNCHANGED <<lines, approvals, received, billed>>

Cancel == /\ status \in {"draft", "submitted", "rejected"}
          /\ status' = "cancelled"
          /\ UNCHANGED <<lines, approvals, received, billed>>

Next == AddLine \/ RemoveLine \/ Submit \/ Approve \/ Reject \/ Revise
        \/ Place \/ Receive \/ Bill \/ Close \/ Cancel

ThreeWayMatch == billed <= received /\ received <= Ordered
ApprovedBeforeOrder == status \in {"ordered", "closed"} => approvals = Required
====
