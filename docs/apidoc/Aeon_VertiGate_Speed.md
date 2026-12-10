---
uid: Aeon.VertiGate.Speed
---

The value maps onto the profile velocity of the Dynamixel servo. One count adds 0.38 mm/s.

A write of 0 gives the slowest motion, and not a stop, because the servo receives this value plus a fixed offset of 60. Use [Stop](xref:Aeon.VertiGate.ControlFlags.Stop) to stop a movement.

The value goes back to 255 at every power cycle.
