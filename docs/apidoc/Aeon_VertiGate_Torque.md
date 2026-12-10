---
uid: Aeon.VertiGate.Torque
---

The value is a current limit on the servo, limited to the range 0 to 127. One count is 0.36 kgf·mm. The reply carries the value that the device applied, and not the value that you wrote.

A write to this register switches the motor off and on. The gate thus drops for a moment if it holds a position.

The value goes back to 35 at every power cycle.
