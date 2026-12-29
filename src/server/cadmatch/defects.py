"""Group out-of-tolerance spots into defects a person can go and look at."""

from dataclasses import dataclass
from typing import Literal

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

from cadmatch.cad import CadModel
from cadmatch.deviation import OUT_OF_TOLERANCE, SurfaceDeviations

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


def find_defects(surface: SurfaceDeviations, cad: CadModel) -> list[Defect]:
    bad = np.flatnonzero((surface.state == OUT_OF_TOLERANCE) & ~surface.near_edge)
    if len(bad) < MIN_SPOTS:
        return []
    reach = 2.5 * np.sqrt(surface.spot_area_mm2)
    pairs = cKDTree(surface.points[bad]).query_pairs(reach, output_type="ndarray")
    # Extra and missing material that touch are still two different defects.
    same_sign = np.equal(*(surface.deviation_mm[bad[pairs[:, i]]] > 0 for i in (0, 1)))
    pairs = pairs[same_sign]
    graph = coo_matrix((np.ones(len(pairs)), (pairs[:, 0], pairs[:, 1])), shape=(len(bad),) * 2)
    _, label = connected_components(graph, directed=False)

    # Spots closer than their own radius share scan points, so a patch must be
    # wider than one spot before its spots confirm each other.
    enough = max(MIN_SPOTS, 2 * np.pi * surface.spot_radius_mm**2 / surface.spot_area_mm2)
    names = {face: f.name for f in cad.features for face in f.face_ids}
    defects = []
    for value in np.unique(label):
        spots = bad[label == value]
        if len(spots) < enough:
            continue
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
    return sorted(defects, key=lambda d: -abs(d.peak_mm) * d.area_mm2)
