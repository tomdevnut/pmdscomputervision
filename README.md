# cadmatch

Film a part with a phone, compare it with its CAD model, and find out where it is wrong and by how much.

| A weld bead left on the base | A flange bent by 3° |
|---|---|
| ![Bracket with a red patch on the base](docs/images/excess-material.png) | ![Bracket with a colour gradient on both sides of the bend](docs/images/bent-flange.png) |

![The studio: 3D map, verdict and list of measured features](docs/images/studio.jpg)

Blue lacks material, red has too much, grey is as drawn, dark grey was not scanned.

For every part you get:

- a verdict: **within tolerance**, **out of tolerance**, or **cannot tell from this scan**, with the reasons;
- the diameter and position of every hole and boss, and the offset and angle of every plane;
- a 3D map of the deviations, and a report in a single file to print or mail;
- the trend of each dimension over the parts inspected so far, with its capability index (Cpk).

## Try it

You need [uv](https://docs.astral.sh/uv/). Python and everything else are installed by it.

```bash
make studio
```

The browser opens on the studio; the first start takes a few minutes. Pick one of the virtual brackets: each has a known defect to find.

### With a real part

1. Open **Print the scale mat**, print it at 100% and check with a ruler that the line measures 100 mm.
2. Start the studio with `make studio-phone`, then choose **New inspection**, the STEP file of the part, and **Film the part with my phone now**.
3. Scan the QR code with the phone. Put the part on the mat and film two slow turns around it, one from the side and one from above.

Turning a video into 3D needs a Mac with Apple silicon. On any computer you can load a scan made with another app instead (PLY, OBJ, STL, GLB…).

`make neural` adds a photorealistic view of the part, learnt from the same video and lined up with the CAD model. When the report asks to check something by eye, one click shows it. It is never used to measure.

![The same view of the same part, as the photos show it](docs/images/studio-photo.jpg)

### From the command line

```bash
cd src/server
uv run cadmatch inspect part.step scan.ply --tolerance 0.5
uv run cadmatch inspect part.step video.mov --tolerance 0.5
```

The exit code is 0 for pass, 1 for fail, 2 for inconclusive and 3 for errors, so a production line can act on it.

## How far to trust it

A scan can only prove errors larger than its own. The program knows this, and says "cannot tell" instead of guessing.

| Method | Accuracy assumed | Good for |
|---|---|---|
| Photos or video on the mat, guided photos in the app | 0.4 mm | tolerances from about 0.5 mm |
| iPhone LiDAR | 3 mm | gross errors, missing holes |
| Industrial scanner | 0.05 mm | fine tolerances |

These are cautious assumptions, **not a calibration**. Inspect a part whose real size you know, then set the accuracy you measured with `--accuracy`. A scan noisier than its method should be is trusted less. How the numbers are computed, and what has been checked so far, is in [docs/accuracy.md](docs/accuracy.md).

## What is in here

| Folder | Content |
|---|---|
| [src/server/cadmatch](src/server/cadmatch) | The inspection engine, the studio and the command line. Does not need Firebase. |
| [src/server/app](src/server/app) | The worker that runs the engine for the mobile and web apps. |
| [src/firebase](src/firebase) | Cloud Functions and security rules. |
| [src/flutter/cad_match](src/flutter/cad_match) | iPhone app: guided photos and LiDAR scan. |
| [src/flutter/cad_match_webapp](src/flutter/cad_match_webapp) | Web app: CAD models, scans, users. |
| [research](research) | The first experiments (NeRF, COLMAP) and the first pipeline. Kept for reference, not used. |

How the pieces talk to each other, and how to put them online: [docs/deployment.md](docs/deployment.md). The original project report is in [docs/relazione.md](docs/relazione.md) (Italian).

## Working on the code

```bash
make check
```

runs the linters and all the tests that need nothing else installed. `make help` lists the other targets: the Firebase tests need Java 25 and the Firebase CLI, the app tests need Flutter.
