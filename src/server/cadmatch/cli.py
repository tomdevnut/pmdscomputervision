"""Command line entry point."""

import argparse
import logging
import sys
import threading
import webbrowser
from pathlib import Path
from typing import NoReturn

from cadmatch import __version__
from cadmatch.config import DEFAULT_SENSOR_ACCURACY_MM, UNIT_TO_MM, InspectionConfig
from cadmatch.errors import InspectionError

# Lets scripts and production lines act on the verdict.
EXIT_CODES = {"pass": 0, "fail": 1, "inconclusive": 2}
EXIT_ERROR = 3


class _Parser(argparse.ArgumentParser):
    """A typing mistake must not look like a verdict: argparse would exit with 2."""

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(EXIT_ERROR, f"Error: {message}\n")


def main(arguments: list[str] | None = None) -> int:
    parser = _Parser(prog="cadmatch", description="Compare a scanned part with its CAD model.")
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)
    _add_studio(commands)
    _add_inspect(commands)
    _add_mat(commands)
    options = parser.parse_args(arguments)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    try:
        return int(options.run(options))
    except InspectionError as error:
        print(f"Error: {error.message}", file=sys.stderr)
        return EXIT_ERROR
    except Exception as error:
        # Python would exit with 1, which means "the part is bad".
        logging.getLogger(__name__).debug("Unexpected error", exc_info=True)
        print(f"Error: {type(error).__name__}: {error}", file=sys.stderr)
        return EXIT_ERROR


def _add_studio(commands: argparse._SubParsersAction) -> None:
    studio = commands.add_parser("studio", help="open the inspection app in the browser")
    studio.add_argument("--port", type=int, default=8321)
    studio.add_argument(
        "--data", type=Path, default=Path.home() / "cadmatch", help="folder for the inspections"
    )
    studio.add_argument(
        "--lan", action="store_true", help="let phones on this Wi-Fi send photos (QR code)"
    )
    studio.add_argument("--no-browser", action="store_true")
    studio.set_defaults(run=_run_studio)


def _run_studio(options: argparse.Namespace) -> int:
    print("Starting the studio. The very first start can take a few minutes.", flush=True)
    from werkzeug.serving import make_server

    from cadmatch.studio.server import create_app

    app = create_app(options.data, options.port, options.lan)
    host = "0.0.0.0" if options.lan else "127.0.0.1"
    try:
        server = make_server(host, options.port, app, threaded=True)
    except SystemExit:
        print(f"Port {options.port} is busy. Choose another one with --port.", file=sys.stderr)
        return EXIT_ERROR
    url = f"http://localhost:{options.port}"
    print(f"cadmatch studio is running at {url}\nInspections are saved in {options.data}")
    if not options.no_browser:
        threading.Timer(0.5, webbrowser.open, [url]).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print()
    return 0


def _add_inspect(commands: argparse._SubParsersAction) -> None:
    command = commands.add_parser(
        "inspect",
        help="inspect one part from the command line",
        description="Exit code: 0 pass, 1 fail, 2 inconclusive, 3 error.",
    )
    command.add_argument("step", type=Path, help="CAD model (.step, .stp)")
    command.add_argument(
        "scan", type=Path, nargs="+", help="one 3D scan, or photos and videos on the mat"
    )
    command.add_argument("--tolerance", type=float, default=1.0, metavar="MM")
    command.add_argument("--units", choices=["auto", *UNIT_TO_MM], default="auto")
    command.add_argument("--source", choices=list(DEFAULT_SENSOR_ACCURACY_MM))
    command.add_argument("--accuracy", type=float, metavar="MM", help="calibrated scanner accuracy")
    command.add_argument("--out", type=Path, help="folder for the report and the heatmaps")
    command.add_argument("--check", action="store_true", help="only validate the inputs")
    command.set_defaults(run=_run_inspect)


def _run_inspect(options: argparse.Namespace) -> int:
    from cadmatch.photos.reconstruct import PHOTO_SUFFIXES, VIDEO_SUFFIXES, reconstruct
    from cadmatch.scan_io import SCAN_SUFFIXES

    suffixes = {path.suffix.lower() for path in options.scan}
    photos = suffixes <= PHOTO_SUFFIXES | VIDEO_SUFFIXES
    problems = [f"{p} does not exist" for p in (options.step, *options.scan) if not p.is_file()]
    if options.step.suffix.lower() not in (".step", ".stp"):
        problems.append(f"{options.step} is not a STEP file")
    if not photos and (len(options.scan) != 1 or not suffixes <= SCAN_SUFFIXES):
        problems.append("give one scan file, or only photos and videos")
    try:
        config = InspectionConfig(
            tolerance_mm=options.tolerance,
            # Reconstructions are already in millimetres, thanks to the mat.
            scan_units="mm" if photos else options.units,
            source=options.source or ("photogrammetry" if photos else "unknown"),
            sensor_accuracy_mm=options.accuracy,
        )
    except ValueError as error:
        problems.append(str(error))
    if problems:
        print("\n".join(f"Error: {problem}" for problem in problems), file=sys.stderr)
        return EXIT_ERROR
    if options.check:
        print("The inputs are valid.")
        return 0

    from cadmatch import artifacts, pipeline

    out = options.out or options.scan[0].with_name(f"{options.scan[0].stem}_inspection")
    scan = reconstruct(options.scan, out, _print_progress).model if photos else options.scan[0]
    result = pipeline.inspect(options.step, scan, config, _print_progress)
    artifacts.write_all(result, out, options.scan[0].stem)
    print(f"\r{' ' * 70}\r{result.verdict.upper()}")
    for line in (*result.reasons, *result.warnings):
        print(f"  {line}")
    print(f"Report: {out / artifacts.REPORT}")
    return EXIT_CODES[result.verdict]


def _print_progress(percent: int, stage: str) -> None:
    if sys.stdout.isatty():
        print(f"\r{percent:3d}% {stage:<60}", end="", flush=True)


def _add_mat(commands: argparse._SubParsersAction) -> None:
    command = commands.add_parser("mat", help="write the printable scale mat for photos")
    command.add_argument("--size", choices=["a4", "a3"], default="a4")
    command.add_argument("--out", type=Path, default=Path("cadmatch-mat.pdf"))
    command.set_defaults(run=_run_mat)


def _run_mat(options: argparse.Namespace) -> int:
    from cadmatch.photos.mat import MATS, mat_pdf

    options.out.write_bytes(mat_pdf(MATS[options.size]))
    print(f"Saved {options.out}. Print it at 100% scale and check the 100 mm line with a ruler.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
