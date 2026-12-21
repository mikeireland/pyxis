# Dextra motor board, 21 Dec 2026: hardware to-do

Found while bringing Dextra back up after its wheel driver burned on 8 Dec. Dextra was shut down at the end of the session for battery reasons. Wheel numbers below are as written on the hardware (1–3); the software counts wheels 0–2.

## 1. Goniometer and wheel 1 cables are backwards

The motor cables for the goniometer and wheel 1 are backwards. Fix before testing either motor again.

## 2. Goniometer did not move properly: driver current limit raised (DONE)

The goniometer motor is rated for 1.5 A. Its driver's current limit was raised to **0.9 A**, which is **0.18 V** on the reference (Vref) pin of the driver carrier, and the goniometer now works. Use the same setting on the other deputy if its goniometer stalls.

## 3. Wheel 1 does not turn

Wheel 1's driver, the lowest on the motor board, is the one that burned on 8 Dec, and it does not work. Fault-find the driver and its socket and wiring on the board (and see item 1, the cables).

## 4. Wheel 3 turns at the wrong speed

Wheels 2 and 3 turn, but wheel 3 at the wrong speed. The PC software (`servers/robot_controller/src/robotThread.cpp`, `UpdateBFFVelocityAngle`) and the firmware (`robot/firmware/MotorDriver.h`, 295 nm per microstep for every wheel) treat all three wheels the same, so the likely cause is the microstep setting of that wheel's STSPIN820 driver: its MODE1, MODE2 and MODE3 pins. Compare them with a working wheel's driver using a multimeter. The STSPIN820 reads the mode pins only at power-up or when it leaves standby, so power-cycle the motor rail after changing them.

## 5. Accelerometers not plugged in yet

Until they are, `RC.status` reports `"pitch": null, "roll": null` and the GUI's Robot Control tab shows NULL for everything.

## 6. Motor rail current

The motor rail read about 1.8 A, at rest and while moving. The over-current limit for the deputies (`motor_current_over` in `gui/port_setup.toml`) is now 2500 mA. The warning level (`motor_current_high`) is still 1150 mA, so the aux tab will show HIGH at 1.8 A.
