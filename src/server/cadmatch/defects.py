"""Group out-of-tolerance spots into defects a person can go and look at."""

from dataclasses import dataclass, replace
from typing import Literal

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

from cadmatch.cad import CadModel
from cadmatch.config import CaptureSource, InspectionConfig
from cadmatch.deviation import OUT_OF_TOLERANCE, PointDeviations, SurfaceDeviations
from cadmatch.features import FeatureResult
from cadmatch.segmentation import IsolatedPart, SupportPlane

# Smaller patches are left out: they are more often scan artefacts than defects.
MIN_SPOTS = 6


@dataclass(frozen=True)
class Defect:
    kind: Literal["excess", "missing"]
    peak_mm: float
    mean_mm: float
    area_mm2: float
    position: tuple[float, float, float]
    where: str
    # The scanner may have invented it: a person has to look before rejecting the part.
    needs_check: bool = False


def smallest_defect_mm2(surface: SurfaceDeviations) -> float:
    """Spots closer than their own radius share scan points, so a patch must be
    wider than one spot before its spots confirm each other."""
    return max(MIN_SPOTS * surface.spot_area_mm2, 2 * np.pi * surface.spot_radius_mm**2)


@dataclass(frozen=True)
class SurfaceDefects:
    defects: list[Defect]
    # Spots that belong to the defects, as indices into SurfaceDeviations.
    spots: np.ndarray
    # Out-of-tolerance spots too few and far between to be called a defect.
    scattered: int


def find_defects(surface: SurfaceDeviations, cad: CadModel) -> SurfaceDefects:
    bad = np.flatnonzero((surface.state == OUT_OF_TOLERANCE) & ~surface.near_edge)
    if len(bad) < MIN_SPOTS:
        return SurfaceDefects([], bad[:0], len(bad))
    reach = 2.5 * np.sqrt(surface.spot_area_mm2)
    pairs = cKDTree(surface.points[bad]).query_pairs(reach, output_type="ndarray")
    # Extra and missing material that touch are still two different defects.
    same_sign = np.equal(*(surface.deviation_mm[bad[pairs[:, i]]] > 0 for i in (0, 1)))
    pairs = pairs[same_sign]
    graph = coo_matrix((np.ones(len(pairs)), (pairs[:, 0], pairs[:, 1])), shape=(len(bad),) * 2)
    _, label = connected_components(graph, directed=False)

    enough = smallest_defect_mm2(surface) / surface.spot_area_mm2
    names = {face: f.name for f in cad.features for face in f.face_ids}
    defects = []
    reported = []
    for value in np.unique(label):
        spots = bad[label == value]
        if len(spots) < enough:
            continue
        reported.append(spots)
        deviation = surface.deviation_mm[spots]
        # The 95th percentile is a peak that one bad spot cannot fake.
        peak = np.percentile(np.abs(deviation), 95) * np.sign(deviation[0])
        centre = surface.points[spots].mean(axis=0)
        middle = spots[np.argmin(np.linalg.norm(surface.points[spots] - centre, axis=1))]
        faces, counts = np.unique(cad.triangle_face[surface.triangle[spots]], return_counts=True)
        x, y, z = (float(v) for v in surface.points[middle])
        defects.append(
            Defect(
                kind="excess" if deviation[0] > 0 else "missing",
                peak_mm=float(peak),
                mean_mm=float(deviation.mean()),
                area_mm2=float(len(spots) * surface.spot_area_mm2),
                position=(x, y, z),
                where=names.get(int(faces[counts.argmax()]), "a curved surface"),
            )
        )
    spots = np.concatenate(reported) if reported else bad[:0]
    defects.sort(key=lambda d: -abs(d.peak_mm) * d.area_mm2)
    return SurfaceDefects(defects, spots, len(bad) - len(spots))


def find_unexplained(
    scan: PointDeviations,
    part: IsolatedPart,
    support: SupportPlane | None,
    surface: SurfaceDeviations,
    known: SurfaceDefects,
    cad: CadModel,
    config: InspectionConfig,
) -> list[Defect]:
    """Patches of the scan that no CAD surface accounts for.

    A boss that was never made leaves a flat area where the CAD is solid; a window
    that was never cut leaves one where the CAD is empty. Neither resembles any CAD
    surface nearby, so comparing surfaces alone would miss both.
    """
    strange = ~scan.matched & (np.abs(scan.signed_mm) > config.tolerance_mm + config.accuracy_mm)
    if support is not None:
        # The table around the part and at the bottom of its holes is not the part.
        by_the_table = support.height(scan.points) < max(3.0, 0.02 * cad.diagonal_mm)
        strange &= ~(by_the_table & (scan.signed_mm > 0))
    index = np.flatnonzero(strange)
    if len(index) < MIN_SPOTS:
        return []
    # Cells instead of points: their number gives the area at any scan density.
    cell = max(2.5 * part.spacing_mm, 0.3 * surface.spot_radius_mm)
    keys = np.floor(scan.points[index] / cell).astype(np.int64)
    _, first, member = np.unique(keys, axis=0, return_index=True, return_inverse=True)
    member = member.reshape(-1)
    centres = scan.points[index[first]]
    pairs = cKDTree(centres).query_pairs(2.5 * cell, output_type="ndarray")
    count = len(centres)
    graph = coo_matrix((np.ones(len(pairs)), (pairs[:, 0], pairs[:, 1])), shape=(count, count))
    _, label = connected_components(graph, directed=False)

    # Scan points per mm² where the scan and the CAD model agree.
    density = scan.matched.sum() / max(float(surface.seen.mean()) * cad.area_mm2, 1e-9)
    names = {face: f.name for f in cad.features for face in f.face_ids}
    defects = []
    for value in np.unique(label):
        area = float((label == value).sum() * cell**2)
        if area < smallest_defect_mm2(surface):
            continue
        points = index[label[member] == value]
        # The tail of the noise fills space thinly; a real surface is about as dense
        # as the rest of the scan.
        if len(points) / density < max(smallest_defect_mm2(surface), 0.4 * area):
            continue
        deviation = scan.signed_mm[points]
        outside = float(np.median(deviation)) > 0
        if _belongs_to(scan.points[points], outside, surface, known):
            continue
        centre = scan.points[points].mean(axis=0)
        x, y, z = (
            float(v)
            for v in scan.points[
                points[np.argmin(np.linalg.norm(scan.points[points] - centre, axis=1))]
            ]
        )
        faces, votes = np.unique(cad.triangle_face[scan.triangle[points]], return_counts=True)
        defects.append(
            Defect(
                kind="excess" if outside else "missing",
                peak_mm=float(np.percentile(np.abs(deviation), 95) * (1 if outside else -1)),
                mean_mm=float(deviation.mean()),
                area_mm2=area,
                position=(x, y, z),
                where=names.get(int(faces[votes.argmax()]), "a curved surface"),
            )
        )
    return sorted(defects, key=lambda d: -d.area_mm2)


def _belongs_to(
    points: np.ndarray, outside: bool, surface: SurfaceDeviations, known: SurfaceDefects
) -> bool:
    """The sides of a bump or a pocket already reported are not a second defect."""
    spots = known.spots[(surface.deviation_mm[known.spots] > 0) == outside]
    if len(spots) == 0:
        return False
    top = surface.points[spots] + surface.normals[spots] * surface.deviation_mm[spots, None]
    distance, _ = cKDTree(np.vstack([surface.points[spots], top])).query(points)
    return float(np.median(distance)) < 3 * surface.spot_radius_mm


def find_gaps(surface: SurfaceDeviations, cad: CadModel, config: InspectionConfig) -> list[str]:
    """Flat CAD faces that were scanned well except for a wide patch in the middle.

    Usually something hid it, but a hole that should not exist looks the same.
    """
    face = cad.triangle_face[surface.triangle]
    names = {f.face_ids[0]: f.name for f in cad.features if f.kind == "plane"}
    reach = max(3.0, 2 * config.tolerance_mm, 2 * surface.spot_radius_mm)
    found = []
    for face_id in np.unique(face):
        spots = np.flatnonzero(face == face_id)
        seen = surface.seen[spots]
        if face_id not in names or len(spots) < 50 or seen.mean() < 0.7 or seen.all():
            continue
        inner = spots[~surface.seen[spots] & ~surface.near_edge[spots]]
        if len(inner) == 0:
            continue
        distance, _ = cKDTree(surface.points[spots[seen]]).query(surface.points[inner])
        if distance.max() > reach:
            found.append(names[int(face_id)])
    return found


def flag_scanner_artefacts(
    defects: list[Defect], features: list[FeatureResult], source: CaptureSource
) -> list[Defect]:
    """Photogrammetry often stretches a film across through holes that are really open.

    If the wall of the hole measures right, extra material inside it proves nothing.
    """
    if source != "photogrammetry":
        return defects
    sound_holes = {f.name for f in features if f.kind == "hole" and f.status in ("ok", "uncertain")}
    return [
        replace(d, needs_check=True) if d.kind == "excess" and d.where in sound_holes else d
        for d in defects
    ]
