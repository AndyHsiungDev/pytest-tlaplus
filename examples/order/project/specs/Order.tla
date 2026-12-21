---- MODULE Order ----
EXTENDS OrderStates
CONSTANT InitialStatus
VARIABLES status, paid, shipped

Init == /\ status = InitialStatus
        /\ paid = FALSE
        /\ shipped = FALSE
Pay == /\ ~paid
       /\ status' = Paid
       /\ paid' = TRUE
       /\ UNCHANGED shipped
Ship == /\ paid /\ ~shipped
        /\ status' = Shipped
        /\ shipped' = TRUE
        /\ UNCHANGED paid
Next == Pay \/ Ship
PaymentBeforeShipping == shipped => paid
NeverShip == ~shipped
====
