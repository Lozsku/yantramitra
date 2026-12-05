---
id: MAN-CF-03
title: Clinker cooler fans: operating notes
type: manual
asset_ids: CL2-CF-03
lang: en
date: 2024-01-10
---
Cooler fan 3 (CL2-CF-03) supplies air to the second grate compartment. 315 kW LV motor, inlet damper with an electric actuator.

## 3.2 Motor overload trips

Rated motor current is 530 A. The overload relay trips at about 560 A. Overload trips almost always come from too much airflow: the inlet damper open beyond 85 percent while the grate bed is thin. Check:

1. Damper position on the DCS against the actual position at the actuator.
2. The damper linkage for stiffness or a stuck pin.
3. Grate speed and bed thickness with the kiln operator.

Limit the damper to 80 percent until the actuator is checked.

## 3.3 Damper actuator calibration

Stroke the actuator from 0 to 100 percent in local mode and compare the position feedback with the actual blade position. If the error is more than 5 percent, recalibrate the feedback. Needs a local isolation of the actuator only; the fan can keep running with the damper fixed.
