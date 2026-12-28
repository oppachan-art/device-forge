# Folding drone-arm hinge: example notes

Evidence labels: **simulated** (this toolchain), **hand-calculated**, **assumed**, **datasheet** (material table). Nothing here is **measured**.

## Brief and assumptions

One folding hinge for a 5 inch quadcopter arm. The arm swings 90 degrees about a vertical pin and locks deployed and folded. The brief gave no drone, motor or material, so these are **assumed**: 0.8 kg aircraft, 12 N peak thrust per motor, a 35 g motor and prop, CNC Al 6061-T6 parts and steel pins.

| Load case | Value | Why |
|---|---|---|
| Flight | 18 N up at the motor + 150 N·mm about the pin | 12 N peak x 1.5 manoeuvre factor; torque/thrust about 0.0125 m |
| Crash | 40 N down at the motor | 0.8 kg landing at 5 g on one arm, screening value |
| Lock | 750 N·mm about the pin | 5 x the prop reaction torque (prop strike, desync) |

## Mechanism

Frame and arm joined by one revolute pair: Gruebler F = 3(2 - 1) - 2(1) = 1. The stop dowel removes the freedom toward unfolding and a spring lock pin through the top lug removes it toward folding, so the deployed arm has F = 0. The arm has a second lock hole 90 degrees round for the folded position. A 3-D boolean sweep of the arm against the clevis and dowel found no overlap from 0 to -95 degrees in 5 degree steps, and a stop contact 0.10 degrees past deployed.

## Results

| Check | Result | Label |
|---|---|---|
| Motor lift at 18 N | 0.80 mm (hand 0.69 mm, the FEM adds the knuckle contact) | simulated |
| Arm, flight / crash p99 stress | 32 / 70 MPa, safety factor 8.5 / 4.0 on 276 MPa | simulated |
| Clevis, crash lug-root probe | 125 MPa, safety factor 2.2 (hand cantilever 116 MPa) | simulated |
| Lock pin at 750 N·mm | 100 N, 20 MPa shear, safety factor 6.1 | hand-calculated |
| Knuckle fatigue, 0 to 53 MPa with Kt 2.5 stacked on | Goodman safety factor 1.78 | hand-calculated (`forge.py fatigue`) |
| Loaded first bending mode | about 117 Hz with a 35 g motor | hand-calculated from FEM stiffness |
| Hover speed | about 14 200 rpm, 237 Hz once per rev | hand-calculated, Ct 0.11 assumed |

Mesh check: at 0.85 x the element size the lift is unchanged and the probes move under 10 percent.

## Vibration

A 2-blade 5 inch prop holding a quarter of 0.8 kg turns at about n = sqrt(T / (Ct ρ D^4)) = 237 rev/s (14 200 rpm) with Ct = 0.11 and T = 1.96 N (assumed). The loaded first mode of about 117 Hz is about 0.49 x once per rev at hover, so the motor passes through it on every spool-up and stays clear of it in steady flight. Use the flight controller's RPM filter and tap-test the frame. An earlier draft of this example assumed 9000 rpm at hover and called the mode a failure; the hover speed was the error.

## Limits

Linear static FEM, no part-to-part contact, no bolt preload, no plastic deformation. The lock spring is assumed and the release force is not measured. Wear of the aluminium lock hole over many folds is not modelled. This is a drone part: it needs qualified review and physical validation before flight.

## Test plan

1. Weigh the parts. Expect 26.9 g and 25.0 g.
2. Clamp the clevis, hang 1.8 kg from the boss, read the lift with a dial gauge. Expect about 0.8 mm.
3. Apply 7.5 N at 100 mm about the pin in both directions. Expect no slip and no marks.
4. Pull the lock pin with a spring scale. Expect 2 to 3 N.
5. Tap-test with 35 g at the motor. Compare the first peak with 117 Hz.

## Source

Zhang, Finger, Behrens, *Introduction to Mechanisms*, Carnegie Mellon University, [chapter 4](https://www.cs.cmu.edu/~rapidproto/mechanisms/chpt4.html): revolute pairs and Gruebler's equation.
