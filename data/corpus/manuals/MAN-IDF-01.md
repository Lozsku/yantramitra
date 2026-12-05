---
id: MAN-IDF-01
title: Centrifugal process fans, Line 2: operation and maintenance manual
type: manual
asset_ids: KL2-IDF-01, RM2-BHF-01, CL2-CF-03
lang: en
date: 2024-04-01
---
Covers the Kiln-2 ID fan (KL2-IDF-01, 2.2 MW), the Raw mill bag house fan (RM2-BHF-01, 1.5 MW) and Cooler fan 3 (CL2-CF-03, 315 kW). Plant-specific limits in this manual override the vendor's general values.

## 5.2 Lubrication schedule

| Machine | Bearing | Bearing type | Grease | Quantity | Interval |
|---|---|---|---|---|---|
| Kiln-2 ID fan | DE | 22220 E on H320 adapter sleeve | LCG-2 lithium complex | 40 g | 500 running hours |
| Kiln-2 ID fan | NDE | 22218 E | LCG-2 lithium complex | 30 g | 500 running hours |
| Raw mill bag house fan | DE and NDE | 22218 E | LCG-2 lithium complex | 30 g | 500 running hours |
| Cooler fan 3 | DE and NDE | 6316 C3 | LCG-2 lithium complex | 20 g | 1,000 running hours |

Grease through the grease nipple with the fan running, and open the drain plug so old grease can purge. If grease does not go in, do not force it: a blocked nipple or a hardened grease path must be cleared first, otherwise the bearing runs dry.

## 6.1 Vibration limits

Overall vibration velocity on fan bearings: normal below 2.8 mm/s, alarm at 4.5 mm/s, trip at 7.1 mm/s (ISO 10816 class III style limits for this plant). If vibration is above alarm, check bearing temperatures and the trend over the last 6 hours before any intervention.

| Condition | Velocity (mm/s RMS) | Action |
|---|---|---|
| Good | below 2.8 | none |
| Acceptable | 2.8 to 4.5 | trend weekly |
| Alarm | 4.5 to 7.1 | diagnose this shift, plan a stop |
| Trip | 7.1 and above | the protection stops the fan; never bypass |

## 6.3 High vibration troubleshooting

High vibration with a steady 1x running speed component usually means rotor imbalance from dust or clinker build-up on the impeller blades. Rising drive-end (DE) bearing temperature together with high vibration points to bearing damage.

1. Check DE and NDE bearing temperatures.
2. If bearing temperature is normal and steady, plan impeller cleaning and re-balancing at the next stop (section 8.1).
3. If DE bearing temperature is above 75 C and rising, plan bearing inspection and replacement (section 7.2); do not run beyond trip limits.

## 6.4 Reading the vibration spectrum

| Pattern | Likely cause |
|---|---|
| 1x running speed dominant, radial | imbalance: build-up or erosion on the impeller |
| 2x running speed with high axial vibration | misalignment of fan and motor |
| Non-synchronous peaks and a raised high-frequency floor (enveloping above 2 gE) | rolling bearing damage |
| Many harmonics of 1x, changes after bolts are tightened | looseness: foundation or bearing housing bolts |

## 6.5 Bearing temperature

Normal DE bearing temperature is 55 to 70 C. Alarm at 80 C, trip at 90 C. A short rise for 1 to 2 hours right after greasing is normal. A rise of more than 10 C in a day while vibration stays normal usually means a lubrication problem: no grease reaching the bearing, or too much grease. Check the grease nipple, the grease path and the drain plug before suspecting the bearing itself.

## 7.2 Bearing replacement

The DE bearing for the Kiln-2 ID fan is a spherical roller bearing 22220 E with adapter sleeve H320. Replacement needs a fan stop, isolation and lockout (LOTO) of the 2.2 MW motor, and a permit to work. Typical job time: 6 to 8 hours with a crew of 3. Re-grease the NDE bearing during the same stop. Check the radial internal clearance after mounting on the sleeve.

## 8.1 Impeller cleaning

Impeller build-up is removed with a water jet or pneumatic scaler during a planned kiln stop. After cleaning, perform a trim balance; target residual vibration below 2.8 mm/s. Job time: 4 hours with a crew of 2. Requires a confined space permit (SOP-CSE-02) and LOTO.

## 9.1 Bolt torque values

| Joint | Bolt | Torque |
|---|---|---|
| Fan pedestal to foundation | M30 | 1,050 Nm |
| Bearing housing cap | M24 | 540 Nm |
| Coupling | M20 | 300 Nm |

Re-torque foundation bolts in a cross pattern, in two passes. Looseness at the foundation shows as many 1x harmonics (section 6.4).
