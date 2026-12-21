---- MODULE BoundOrder ----
VARIABLES status, paid, shipped
O == INSTANCE Order WITH InitialStatus <- "new"
Init == O!Init
Next == O!Next
PaymentBeforeShipping == O!PaymentBeforeShipping
====
