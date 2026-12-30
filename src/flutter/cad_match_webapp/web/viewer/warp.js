// How to move the CAD surface so that its measured errors become visible.

const DATA_WEIGHT = 20;
const SWEEPS = 40;

/**
 * Displacement (x, y, z per vertex) that turns the CAD surface into the scanned one.
 *
 * An error is only measured along the normal of its own face. Moving each face by itself
 * tears the model at the edges, where faces with different normals meet. So vertices at
 * the same place move together: along each of their normals by the measured error, and for
 * the rest like their neighbours. Areas that were not scanned (NaN) follow what is around.
 */
export function warpField({ position, normal, index, deviation }) {
  const { corner, count } = weld(position);
  const { start, neighbours } = adjacency(corner, count, index);

  // One 3x3 system per corner: DATA_WEIGHT * sum(n n^T) + (number of neighbours) * I.
  const system = new Float64Array(6 * count);
  const measured = new Float64Array(3 * count);
  for (let v = 0; v < corner.length; v++) {
    const error = deviation[v];
    if (Number.isNaN(error)) continue;
    const c = corner[v];
    const [x, y, z] = normal.subarray(3 * v, 3 * v + 3);
    [x * x, x * y, x * z, y * y, y * z, z * z].forEach((value, i) => { system[6 * c + i] += DATA_WEIGHT * value; });
    [x, y, z].forEach((value, i) => { measured[3 * c + i] += DATA_WEIGHT * value * error; });
  }
  const inverse = new Float64Array(6 * count);
  for (let c = 0; c < count; c++) {
    invertSymmetric(system, inverse, 6 * c, Math.max(1, start[c + 1] - start[c]));
  }

  const moved = new Float64Array(3 * count);
  const relax = (c) => {
    let [x, y, z] = [measured[3 * c], measured[3 * c + 1], measured[3 * c + 2]];
    for (let k = start[c]; k < start[c + 1]; k++) {
      const other = 3 * neighbours[k];
      x += moved[other];
      y += moved[other + 1];
      z += moved[other + 2];
    }
    const m = 6 * c;
    moved[3 * c] = inverse[m] * x + inverse[m + 1] * y + inverse[m + 2] * z;
    moved[3 * c + 1] = inverse[m + 1] * x + inverse[m + 3] * y + inverse[m + 4] * z;
    moved[3 * c + 2] = inverse[m + 2] * x + inverse[m + 4] * y + inverse[m + 5] * z;
  };
  // Alternating the direction carries the values across the part in both ways.
  for (let sweep = 0; sweep < SWEEPS; sweep++) {
    if (sweep % 2) for (let c = count - 1; c >= 0; c--) relax(c);
    else for (let c = 0; c < count; c++) relax(c);
  }

  const field = new Float32Array(position.length);
  for (let v = 0; v < corner.length; v++) {
    for (let i = 0; i < 3; i++) field[3 * v + i] = moved[3 * corner[v] + i];
  }
  return field;
}

/** Number the distinct places: faces that meet have one vertex each at the same place. */
function weld(position) {
  const numbers = new Map();
  const corner = new Uint32Array(position.length / 3);
  for (let v = 0; v < corner.length; v++) {
    const key = `${position[3 * v]},${position[3 * v + 1]},${position[3 * v + 2]}`;
    if (!numbers.has(key)) numbers.set(key, numbers.size);
    corner[v] = numbers.get(key);
  }
  return { corner, count: numbers.size };
}

/** The neighbours of corner c are neighbours[start[c]] ... neighbours[start[c + 1] - 1]. */
function adjacency(corner, count, index) {
  const start = new Uint32Array(count + 1);
  for (const v of index) start[corner[v] + 1] += 2;
  for (let c = 0; c < count; c++) start[c + 1] += start[c];
  const next = start.slice(0, count);
  const neighbours = new Uint32Array(2 * index.length);
  for (let i = 0; i < index.length; i += 3) {
    const triangle = [corner[index[i]], corner[index[i + 1]], corner[index[i + 2]]];
    triangle.forEach((c, k) => {
      neighbours[next[c]++] = triangle[(k + 1) % 3];
      neighbours[next[c]++] = triangle[(k + 2) % 3];
    });
  }
  return { start, neighbours };
}

/** Invert (matrix + diagonal * I) at `at`; both hold xx, xy, xz, yy, yz, zz. */
function invertSymmetric(matrix, result, at, diagonal) {
  const [xx, xy, xz, yy, yz, zz] = matrix.subarray(at, at + 6);
  const [a, d, f] = [xx + diagonal, yy + diagonal, zz + diagonal];
  const [A, B, C] = [d * f - yz * yz, xz * yz - xy * f, xy * yz - xz * d];
  const determinant = a * A + xy * B + xz * C;
  [A, B, C, a * f - xz * xz, xy * xz - a * yz, a * d - xy * xy]
    .forEach((value, i) => { result[at + i] = value / determinant; });
}
