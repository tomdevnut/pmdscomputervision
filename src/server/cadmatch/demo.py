"""A bracket with known defects, used by the demo, the tests and the benchmark."""

from collections.abc import Callable
from dataclasses import dataclass

import cadquery as cq


@dataclass(frozen=True)
class DemoPart:
    key: str
    title: str
    description: str
    should_pass: bool
    build: Callable[[], cq.Shape]


def bracket(
    *,
    side_hole_diameter: float = 12.0,
    side_hole_shift: float = 0.0,
    left_hole: bool = True,
    flange_tilt_deg: float = 0.0,
    bump_height: float = 0.0,
    pocket_depth: float = 0.0,
) -> cq.Shape:
    """An asymmetric 120 x 70 x 60 mm L bracket. The defaults are the nominal part."""
    base = cq.Workplane("XY").box(120, 70, 8, centered=(True, True, False))
    base = base.edges("|Z").fillet(6)
    if left_hole:
        base = base.cut(cq.Workplane("XY").center(-42, -18).circle(5).extrude(8))
    base = base.cut(cq.Workplane("XY").center(42, -18).circle(5).extrude(8))

    flange = cq.Workplane("XY").box(120, 8, 52, centered=(True, True, False))
    flange = flange.edges("|Y and >Z").fillet(14)
    side_hole = cq.Workplane("XZ").center(20 + side_hole_shift, 30).circle(side_hole_diameter / 2)
    flange = flange.cut(side_hole.extrude(20, both=True))
    if flange_tilt_deg:
        flange = flange.rotate((0, 0, 0), (1, 0, 0), flange_tilt_deg)
    flange = flange.translate((0, 31, 8))

    rib = (cq.Workplane("YZ").polyline([(28, 8), (-10, 8), (28, 44)]).close().extrude(8)).translate(
        (-30, 0, 0)
    )
    boss = cq.Workplane("XY").center(10, -8).circle(11).extrude(20)
    part = base.union(flange).union(rib).union(boss)
    if bump_height:
        bump = cq.Workplane("XY", origin=(-5, -25, 8)).rect(22, 12).extrude(bump_height)
        part = part.union(bump)
    if pocket_depth:
        pocket = cq.Workplane("XY", origin=(48, 8, 8 - pocket_depth)).rect(16, 20).extrude(20)
        part = part.cut(pocket)
    return part.val()


DEMO_PARTS: tuple[DemoPart, ...] = (
    DemoPart("good", "Good part", "Made exactly as drawn.", True, bracket),
    DemoPart(
        "bent", "Bent flange", "The vertical flange leans 3 degrees.", False,
        lambda: bracket(flange_tilt_deg=3.0),
    ),
    DemoPart(
        "small_hole", "Undersized hole", "The Ø12 flange hole was drilled at Ø9.", False,
        lambda: bracket(side_hole_diameter=9.0),
    ),
    DemoPart(
        "shifted_hole", "Misplaced hole", "The flange hole sits 3 mm off.", False,
        lambda: bracket(side_hole_shift=3.0),
    ),
    DemoPart(
        "missing_hole", "Missing hole", "One of the Ø10 mounting holes was never drilled.", False,
        lambda: bracket(left_hole=False),
    ),
    DemoPart(
        "burr", "Excess material", "A 2.5 mm weld bead was left on the base.", False,
        lambda: bracket(bump_height=2.5),
    ),
    DemoPart(
        "gouge", "Gouged surface", "A pocket 2.5 mm deep was milled by mistake.", False,
        lambda: bracket(pocket_depth=2.5),
    ),
)  # fmt: skip


def demo_part(key: str) -> DemoPart:
    for part in DEMO_PARTS:
        if part.key == key:
            return part
    raise KeyError(f"unknown demo part {key!r}; choose from {[p.key for p in DEMO_PARTS]}")
