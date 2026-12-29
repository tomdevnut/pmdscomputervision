# CADmatch for iPhone

Scan a part, choose its CAD model, and get a verdict with a 3D map of the deviations.

- **Guided photos** (iOS 17, iPhone with LiDAR): Apple's Object Capture builds the model on the phone. Precise; takes a few minutes.
- **LiDAR scan**: fuses the depth maps while you walk around the part. Fast; only finds errors larger than about 3 mm.

`ios/Runner/ScanCore.swift` holds the geometry and depends on nothing else, so it is tested on a Mac with simulated depth maps by `src/server/tests/test_ios_capture.py`.

```bash
flutter test
flutter build ios --no-codesign
```
