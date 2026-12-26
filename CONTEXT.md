# Trace verification

A Python test observes application behavior. A TLA+ model describes the
histories that are allowed.

## Language

**Model revision**
The exact contents of a model and the local modules it imports. Two revisions
can permit the same observed history.

**Projection**
The ordered model fields chosen to represent application state. Different
model states can have the same projection.

**Trace**
An ordered history of projected observations from one execution, beginning
with its initial state.

**Model value**
A constant of the model that equals only itself. An observation holds its name.

**Bound**
A limit on the states that are explored, such as a constraint in the TLC configuration.
A trace that leaves the bounds is rejected, although the model may allow it.

**Broken model**
A model that can reach a state which breaks an invariant of its own TLC configuration. It
cannot vouch for any trace.

**Action label**
A name recorded with an observation. It limits the step into that observation
to the model actions declared for the name.

**Control**
An execution without an injected fault whose trace matches the model and
satisfies any declared scenario.

**Fault challenge**
An execution that deliberately introduces a particular defect. A successful
challenge shows that the check detects that defect at the expected observation.

**Known violation**
An execution whose trace matches the model while a named rule fails on every
compatible model path.

**Obligation**
A control or fault challenge that a selected scenario requires for one input.

**Evidence**
A verified trace together with its test identity, model revision, projection,
required invariants and classification as a control or fault challenge.
_Avoid_ bare rows as a synonym for evidence.

**Coverage witness**
A matching control that demonstrates a target in every compatible model path.
A target present in only some of those paths remains possible.
