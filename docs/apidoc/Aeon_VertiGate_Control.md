---
uid: Aeon.VertiGate.Control
---

Write one bit to run one command. A write that sets any other bit gives an error reply, and nothing is applied.

[Stop](xref:Aeon.VertiGate.ControlFlags.Stop) and [Calibrate](xref:Aeon.VertiGate.ControlFlags.Calibrate) are commands, not states, so a read never shows them.
