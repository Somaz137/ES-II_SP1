# Slides outline (12 minutes, then a 5 minute live demo)

The structure follows section 10.2 of the course guide. Put little text on each slide. Use one big picture and a few words. Everyone in the group speaks. TODO (group): speaker for each slide.

## Slide 1. Title and hook (about 1 min)

- Name: Room Environment Safety Control. Group, case study number: TODO (group).
- Hook, one sentence: "A nurse looks after many rooms, and a patient in a hot, humid or dusty room cannot always say so."
- Say at once: a teaching prototype, not a medical device.

## Slide 2. Who it helps and the idea (about 2 min, 1 to 2 slides)

- The scenario: a caregiver at a desk, up to 3 rooms, one patient in each.
- The idea in plain words: a value that stays outside a limit for too long raises an alert. An empty room raises none.
- Show the terms once, one sentence each: sustained breach, three families of alert (communication, sensor, limit), occupancy.
- Show the three-room All rooms page (`demo/01_all_rooms.png`).

## Slide 3. How it works (about 4 min, 2 to 3 slides)

- Slide 3a. The architecture figure (`report/figures/architecture.svg`). Walk one reading from the sensor to the dashboard.
- Slide 3b. The key technique, in three lines: a thin board that sends raw values; rules as plain functions that take the time as an argument; a simulated board behind the same interface as the real port.
- Slide 3c. Edge and privacy: all processing on the central computer, the camera frame is never saved (only yes or no), alarms never need the internet, Jetson Orin Nano is the target device.

## Slide 4. Building it (about 3 min, 1 to 2 slides)

- Hardware: ESP32-S3, BME680, Sharp dust sensor, LED and buzzer, webcam. Software: Python, Flask, SQLite, OpenCV (YOLOX), Bosch BSEC2.
- Decision logic: one small table of the three alarm levels and the sustained rule. Show one config snippet (`limit_clear` in `src/config/system.yaml`), not a wall of code.
- How we tested without hardware: fake clock, made-up serial lines, `NNNN` tests passing, the demo with three simulated rooms.
- Results figure (`report/figures/results_stress.svg`): no status gap over 5.5 s in the long runs.

## Slide 5. Honesty (about 1.5 min)

- What was hard and what failed: the gas element of the BME680 is faulty (a stuck value that looked fine); a loose I2C wire looked like a software bug; the camera misses a person under a blanket.
- Limits: only room 1 is real; no Jetson test yet; newest firmware not yet bench-tested.
- Why it is a teaching prototype and not a medical device: no clinical test, no approval, no patient limits supplied.

## Slide 6. Takeaway: "steal this from us" (about 0.5 min)

- Steal this: keep the board thin and put every rule in a plain function that takes the time as an argument. Add a simulated board behind the same interface. Then you test two-minute timeouts in milliseconds, and the demo runs anywhere with no hardware.
- End on this slide. Do not end on "any questions".

## Live demo plan (about 5 min)

1. Say that the demo uses synthetic mode, and why: it is reliable, and it runs the same code.
2. Start `monitor.py --demo` and `dashboard.py --demo` (two terminals, already open). Open the All rooms page.
3. Wait for the temperature alert (about 27 s after start). Narrate: sustained time, red row, local buzzer state. Press "Silence alarm" and show the LED stays on.
4. Interactive moment: ask the class to predict what happens when the value returns to range, then show "Back in range, alert ends in N s".
5. Stop the monitor. After 60 s the red "not watched" cover shows. Say why: a silent monitor must never look like a calm room.
6. Fallback: the 2 to 3 minute screen recording in `demo/` (TODO (group): record it), and the screenshots.
7. Rehearse once on the machine you will present from.

## Peer Q&A

- One question for another group: TODO (group). Idea: "How does your system show that it is itself broken?"
- Expected questions to prepare: why is the air quality index from the dust sensor; why not use the Bosch index; what happens if the USB cable is pulled; how is privacy kept; what changes on the Jetson.

## Files for the final slides

- TODO (group): build the slides and export `presentation/slides.pdf`. Keep the editable source here too.
