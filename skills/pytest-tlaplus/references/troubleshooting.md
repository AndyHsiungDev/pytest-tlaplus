# Diagnose before changing the model

Run `pytest-tlaplus doctor` in the test environment. Check plugin autoload, Java on PATH, the JAR path and version, imported module filenames and the chosen profile. Compare with `java -cp "$TLA2TOOLS_JAR" tlc2.TLC -config Order.cfg Order` from a disposable copy of the specs directory. Keep credentials and customer data out of logs.

A standalone counterexample concerns the configured model. A trace mismatch points to the first incompatible observation. Check the projection, writer and commit timing before assigning blame. Timeout, malformed output, missing tools and zero selected tests leave verification unresolved.

If trace checks time out although doctor reports `trace ready`, check first whether the reachable state space is finite. Use a bounded wrapper as described in [model compatibility](model.md) before you raise `timeout`. For another tool error, rerun with `--tla-explain` to see the TLC output. It can contain complete model states, so keep it out of shared logs.
