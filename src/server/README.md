# cadmatch

The inspection engine, with a local web app and a command line. See the [main README](../../README.md).

- `cadmatch/pipeline.py` is the place to start reading: it runs every step in order.
- `cadmatch/simulate.py` is a virtual scanner. Together with `demo.py` it gives the tests defects that are known exactly.
- `app/` is the Firebase worker.
- `tools/viewer-vendor` rebuilds the JavaScript libraries of the 3D viewer.
