# How the measurements work

## From a scan to numbers

1. **Units.** The STEP reader converts to millimetres. The scan declares its unit in the file, or it is deduced from the size of the part, and then the report says so.
2. **Isolation.** The table is a flat patch longer than the part can be. It is removed together with whatever does not belong to the part.
3. **Alignment.** Hundreds of starting positions (every way the part can rest on a table, its bounding box in 24 orientations, matching local shapes) are ranked and refined against the exact CAD surface. Areas that do not fit lose their weight, so a defect does not pull the alignment.
4. **Deviation.** The CAD surface is covered with 30,000 spots. Each averages the scan points around it and gets its own uncertainty. This follows the idea of M3C2 ([Lague et al., 2013](https://doi.org/10.1016/j.isprsjprs.2013.04.009)).
   Points that no CAD surface accounts for are grouped as well: a boss never made, or a window never cut, leaves a surface where the drawing has none.
5. **Features.** Circles and planes are fitted to the points of each hole, boss and face. Angles between faces do not depend on the alignment.
6. **Decision.** As in ISO 14253-1, a part fails only when the error exceeds the tolerance by more than the uncertainty, and passes only when it stays inside by the same margin. Anything between is "cannot tell". A hole or boss that could not be checked, or a gap in the middle of a face that was otherwise scanned, also prevents a pass.

## What has been checked

All of this is on **simulated** data, where the true defect is known exactly. The part is the 120 × 70 × 60 mm bracket of the demo.

Virtual depth camera with the accuracy of photogrammetry, tolerance 1 mm:

| Defect | True value | Measured |
|---|---|---|
| None | – | passes, RMS 0.04 mm |
| Flange bent | 87.0° | 87.09° |
| Hole too small | Ø 9.0 mm | Ø 9.31 mm |
| Hole misplaced | 3.0 mm | 2.97 mm |
| Weld bead | 2.5 mm | 2.60 mm |
| Pocket | −2.5 mm | −2.48 mm |
| Hole missing | – | named correctly |

The tests also cover a boss never made, a hole that should not exist, a window never cut, a small pit in a coarse scan and a plate cut 4 mm short. None of them passes, and the matching good parts, with blind holes and counterbores, do.

Rendered photos (66 pictures, no depth, size known only from the mat):

| Part | Result |
|---|---|
| Weld bead of 2.5 mm over 2.64 cm² | fails: 2.57 mm over 2.7 cm², and nothing else |
| Good part | "cannot tell": all dimensions right, one hole to check by eye |

Virtual iPhone LiDAR, tolerance 1 to 1.5 mm: no good part was rejected in seven runs with different noise. It finds missing holes and a flange bent by 3°, misses smaller defects, and cannot certify a tolerance of 1 mm.

## What has not been checked

- **Real parts.** Rendered photos have no reflections, motion blur or focus errors. Expect worse on bare, shiny metal; a light coat of matting spray helps.
- **The noise of a real phone.** The simulated values are plausible, not measured.
- **The accuracy table in the README.** Calibrate it on a part of known size before accepting or rejecting real production.

## Known limits

- A turntable or plate barely larger than the part can be taken for a piece of it. The alignment then fails with an error. Use a surface clearly wider than the part.
- Photogrammetry often stretches a film across a through hole. When the wall of the hole measures right, the report asks to check it by eye instead of rejecting the part.
- Scanners round sharp edges. Spots next to one are shown but not judged.
- On a symmetric part the alignment may pick an equivalent orientation, and the report says so.
- The side the part rests on is not seen. Turn the part over and inspect it again to cover it.
