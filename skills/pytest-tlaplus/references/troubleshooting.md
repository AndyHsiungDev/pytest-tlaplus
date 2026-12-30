# Diagnose before changing the model

Run `pytest-tlaplus doctor` in the test environment. Check plugin autoload, Java on PATH, the JAR path and version, imported module filenames and the chosen profile. Compare with `java -cp "$TLA2TOOLS_JAR" tlc2.TLC -config Order.cfg Order` from a disposable copy of the specs directory. Keep credentials and customer data out of logs.

A standalone counterexample and a `PropertyViolation` in a trace check concern the configured model, not the application. A trace mismatch points to the first incompatible observation. If the rejection has a `Bounds` line, check first whether the trace left the constraint of the model. Check the projection, writer and commit timing before assigning blame. If a step that you expect is missing from the allowed ones, rerun with `--tla-explain` to see what the model infers for the variables that the test does not observe. Timeout, malformed output, missing tools and zero selected tests leave verification unresolved.

If TLC cannot find an imported module, copy the module beside the model. Add-ons such as the TLA+ Community Modules are not part of the JAR.

If trace checks time out although doctor reports `trace ready`, check first whether the reachable state space is finite. Bound the model as described in [model compatibility](model.md) before you raise `timeout`. An error that starts with an observation and a field, such as `Observation 2, field paid`, concerns the snapshot. Correct the value there and leave the model alone, unless the message says that the model has two types. For another tool error, rerun with `--tla-explain` to see the TLC output. It can contain complete model states, so keep it out of shared logs.
