// 3D deviation viewer. Shared by the local studio and the Firebase web app.
// Both heatmaps carry a signed `deviation` (mm) per vertex, so colours, the
// tolerance and the exaggeration can change without going back to the server.

import {
  AmbientLight, BufferAttribute, Color, DirectionalLight, DoubleSide, HemisphereLight, Matrix4, Mesh,
  MeshStandardMaterial, PerspectiveCamera, Points, PointsMaterial, Raycaster, Scene, Sphere,
  SRGBColorSpace, Vector2, Vector3, WebGLRenderer, OrbitControls, PLYLoader,
} from './vendor/three.bundle.js';
import { warpField } from './warp.js';

// Keep in step with cadmatch/palette.py (a test compares them).
export const PALETTE = [
  [-1.0, 22, 62, 148],
  [-0.55, 66, 133, 214],
  [-0.25, 168, 200, 226],
  [0.0, 222, 224, 219],
  [0.25, 240, 196, 160],
  [0.55, 226, 112, 58],
  [1.0, 158, 24, 30],
];
export const NOT_SEEN = [128, 134, 134];

/** Deviation in mm -> [r, g, b] 0..255. The scale ends at twice the tolerance. */
export function deviationColor(deviation, tolerance) {
  if (Number.isNaN(deviation)) return NOT_SEEN;
  const position = Math.max(-1, Math.min(1, deviation / (2 * tolerance)));
  const upper = Math.max(1, PALETTE.findIndex((stop) => position <= stop[0]));
  const [a, b] = [PALETTE[upper - 1], PALETTE[upper]];
  const t = (position - a[0]) / (b[0] - a[0]);
  return [1, 2, 3].map((i) => a[i] + t * (b[i] - a[i]));
}

function load(url) {
  const loader = new PLYLoader();
  loader.setCustomPropertyNameMapping({ deviation: ['deviation'] });
  return loader.loadAsync(url);
}

export class DeviationViewer {
  /** `onProbe` gets {deviation, x, y} for the point under the cursor, or null. */
  constructor(container, { onProbe = () => {} } = {}) {
    this.container = container;
    this.onProbe = onProbe;
    this.tolerance = 1;
    this.exaggeration = 0;
    this.layer = 'cad';
    this.pins = [];

    this.scene = new Scene();
    this.scene.add(new HemisphereLight(0xffffff, 0xb9bdb6, 1.7), new AmbientLight(0xffffff, 0.35));
    this.camera = new PerspectiveCamera(32, 1, 0.1, 10000);
    // CAD models are drawn with z pointing up.
    this.camera.up.set(0, 0, 1);
    const lamp = new DirectionalLight(0xffffff, 1.5);
    lamp.position.set(-0.5, 0.8, 1);
    this.camera.add(lamp);
    this.scene.add(this.camera);

    this.renderer = new WebGLRenderer({ antialias: true, alpha: true });
    this.renderer.outputColorSpace = SRGBColorSpace;
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    this.renderer.domElement.setAttribute('role', 'img');
    this.renderer.domElement.setAttribute(
      'aria-label', '3D model coloured by deviation. Drag to rotate, scroll to zoom.');
    container.append(this.renderer.domElement);
    this.overlay = document.createElement('div');
    this.overlay.className = 'viewer-pins';
    container.append(this.overlay);

    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = !matchMedia('(prefers-reduced-motion: reduce)').matches;
    this.controls.addEventListener('change', () => this.#draw());
    this.observer = new ResizeObserver(() => this.#resize());
    this.observer.observe(container);
    this.renderer.domElement.addEventListener('pointermove', (event) => this.#probe(event));
    this.renderer.domElement.addEventListener('pointerleave', () => this.onProbe(null));
    this.raycaster = new Raycaster();
    this.#resize();
    this.#tick();
  }

  /** Load the coloured CAD surface and, when available, the scan points. */
  async load({ cad, scan }) {
    const ticket = (this.ticket = Symbol('load'));
    const [surface, cloud] = await Promise.all([cad && load(cad), scan && load(scan)]);
    // A newer request won while this one was downloading.
    if (ticket !== this.ticket) return;
    this.#clear();
    if (surface) {
      surface.computeVertexNormals();
      this.rest = surface.attributes.position.array.slice();
      this.surface = new Mesh(surface, new MeshStandardMaterial({
        vertexColors: true, roughness: 0.75, metalness: 0, side: DoubleSide,
      }));
      this.scene.add(this.surface);
    }
    if (cloud) {
      this.cloud = new Points(cloud, new PointsMaterial({ vertexColors: true, size: 1 }));
      this.scene.add(this.cloud);
    }
    this.#frame((surface ?? cloud));
    this.#paint();
    this.setExaggeration(this.exaggeration);
    this.setLayer(this.layer);
  }

  /**
   * Load the photorealistic view. `transform` is a row-major 4x4 matrix that takes
   * the splats to CAD coordinates.
   */
  async loadPhoto(url, transform) {
    // Large, and rarely needed: fetched on first use.
    const { SparkRenderer, SplatMesh } = await import('./vendor/spark.bundle.js');
    if (this.stopped || this.photo) return;
    const photo = new SplatMesh({ url });
    this.photo = photo;
    photo.matrixAutoUpdate = false;
    photo.matrix.copy(new Matrix4().set(...transform.flat()));
    photo.matrix.decompose(photo.position, photo.quaternion, photo.scale);
    this.scene.add(new SparkRenderer({ renderer: this.renderer, onDirty: () => this.#draw() }), photo);
    await photo.initialized;
    this.setLayer(this.layer);
  }

  /** What to show: 'cad', 'scan', 'both', or 'photo' after loadPhoto(). */
  setLayer(layer) {
    this.layer = layer;
    if (this.photo) this.photo.visible = layer === 'photo';
    if (this.surface) {
      this.surface.visible = layer === 'cad' || layer === 'both' || (layer === 'scan' && !this.cloud);
      this.surface.material.transparent = layer === 'both';
      this.surface.material.opacity = layer === 'both' ? 0.25 : 1;
      this.surface.material.depthWrite = layer !== 'both';
      this.surface.material.needsUpdate = true;
    }
    if (this.cloud) {
      this.cloud.visible = layer === 'scan' || layer === 'both' || (layer === 'cad' && !this.surface);
    }
    this.#draw();
  }

  setTolerance(millimetres) {
    this.tolerance = millimetres;
    this.#paint();
    this.#draw();
  }

  /** Beyond this the largest errors would bend the part out of recognition. */
  get maxExaggeration() {
    const errors = this.surface?.geometry.attributes.deviation?.array.filter((error) => !Number.isNaN(error));
    if (!errors?.length) return 20;
    const sorted = errors.map(Math.abs).sort();
    const large = sorted[Math.floor(0.999 * (sorted.length - 1))];
    return Math.max(2, Math.min(20, Math.round((0.15 * this.radius) / large)));
  }

  /** Move the surface by `factor` times its measured error, to make a warp visible. */
  setExaggeration(factor) {
    this.exaggeration = factor;
    if (!this.surface) return;
    const { position, normal, deviation } = this.surface.geometry.attributes;
    if (factor && !this.warp && deviation) {
      // Takes a moment on a large model, so only when it is asked for.
      this.warp = warpField({
        position: this.rest, normal: normal.array, deviation: deviation.array,
        index: this.surface.geometry.index.array,
      });
    }
    for (let i = 0; i < this.rest.length; i++) {
      position.array[i] = this.rest[i] + (this.warp ? this.warp[i] * factor : 0);
    }
    position.needsUpdate = true;
    this.#draw();
  }

  /** Numbered labels fixed to points of the model: [{position, label, onClick}]. */
  setPins(pins) {
    this.overlay.replaceChildren();
    this.pins = pins.map(({ position, label, title, onClick }) => {
      const element = document.createElement('button');
      element.type = 'button';
      element.className = 'viewer-pin';
      element.textContent = label;
      element.title = title ?? '';
      element.addEventListener('click', () => onClick?.());
      this.overlay.append(element);
      return { point: new Vector3(...position), element };
    });
    this.#draw();
  }

  /** Turn the camera to a point of the model, from a side where nothing hides it. */
  focus(position) {
    const point = new Vector3(...position);
    const outwards = point.clone().sub(this.centre).setZ(0);
    if (outwards.lengthSq() < 1e-6) outwards.set(1, -1, 0);
    outwards.normalize();
    // From above first: that is how a part on a table is seen.
    const views = [0.7, 0.25, 2.5, -0.7].flatMap((height) =>
      [1, -1].map((side) => outwards.clone().multiplyScalar(side).setZ(height).normalize()));
    const direction = views.find((view) => this.#isVisibleFrom(point, view)) ?? views[0];
    this.controls.target.copy(this.centre).lerp(point, 0.6);
    this.camera.position.copy(this.controls.target).addScaledVector(direction, this.radius * 3.2);
    this.controls.update();
    this.#draw();
  }

  #isVisibleFrom(point, direction) {
    if (!this.surface) return true;
    // Start a little away, or the surface that holds the point would hide it.
    const start = point.clone().addScaledVector(direction, this.radius / 40);
    this.raycaster.set(start, direction);
    return this.raycaster.intersectObject(this.surface, false).length === 0;
  }

  dispose() {
    this.stopped = true;
    this.photo?.dispose();
    this.observer.disconnect();
    this.controls.dispose();
    this.#clear();
    this.renderer.dispose();
    this.container.replaceChildren();
  }

  #clear() {
    for (const object of [this.surface, this.cloud]) {
      if (!object) continue;
      this.scene.remove(object);
      object.geometry.dispose();
      object.material.dispose();
    }
    this.surface = this.cloud = this.warp = undefined;
    this.setPins([]);
  }

  #frame(geometry) {
    geometry.computeBoundingSphere();
    const { center, radius } = geometry.boundingSphere ?? new Sphere(new Vector3(), 1);
    this.centre = center.clone();
    this.radius = radius;
    this.camera.near = radius / 100;
    this.camera.far = radius * 50;
    this.controls.target.copy(center);
    this.camera.position.copy(center)
      .addScaledVector(new Vector3(0.75, -1.15, 0.85).normalize(), this.#fitDistance());
    // Leave room for the controls at the bottom of the view.
    this.controls.target.z -= radius * 0.12;
    if (this.cloud) this.cloud.material.size = radius / 110;
    this.camera.updateProjectionMatrix();
    this.controls.update();
  }

  /** Distance at which the whole part fits, also in a tall and narrow window. */
  #fitDistance() {
    const vertical = (this.camera.fov * Math.PI) / 360;
    const half = Math.min(vertical, Math.atan(Math.tan(vertical) * this.camera.aspect));
    return this.radius / Math.sin(half);
  }

  #paint() {
    const shade = new Color();
    for (const object of [this.surface, this.cloud]) {
      const deviation = object?.geometry.attributes.deviation;
      if (!deviation) continue;
      const colors = new Float32Array(deviation.count * 3);
      for (let i = 0; i < deviation.count; i++) {
        const [r, g, b] = deviationColor(deviation.getX(i), this.tolerance);
        shade.setRGB(r / 255, g / 255, b / 255, SRGBColorSpace).toArray(colors, 3 * i);
      }
      object.geometry.setAttribute('color', new BufferAttribute(colors, 3));
    }
  }

  #probe(event) {
    const target = this.layer === 'cad' ? this.surface ?? this.cloud : this.cloud;
    if (!target?.visible || event.buttons) return this.onProbe(null);
    const box = this.renderer.domElement.getBoundingClientRect();
    const cursor = new Vector2(
      ((event.clientX - box.left) / box.width) * 2 - 1,
      1 - ((event.clientY - box.top) / box.height) * 2,
    );
    this.raycaster.setFromCamera(cursor, this.camera);
    this.raycaster.params.Points.threshold = this.radius / 90;
    const hit = this.raycaster.intersectObject(target, false)[0];
    if (!hit) return this.onProbe(null);
    const vertex = hit.face ? hit.face.a : hit.index;
    this.onProbe({
      deviation: target.geometry.attributes.deviation?.getX(vertex) ?? NaN,
      x: event.clientX - box.left,
      y: event.clientY - box.top,
    });
  }

  #resize() {
    const { clientWidth: width, clientHeight: height } = this.container;
    if (!width || !height) return;
    this.renderer.setSize(width, height);
    this.camera.aspect = width / height;
    this.camera.updateProjectionMatrix();
    this.#draw();
  }

  #tick() {
    if (this.stopped) return;
    requestAnimationFrame(() => this.#tick());
    this.controls.update();
    if (!this.dirty) return;
    this.dirty = false;
    this.renderer.render(this.scene, this.camera);
    this.#placePins();
  }

  #draw() {
    this.dirty = true;
  }

  #placePins() {
    const { clientWidth: width, clientHeight: height } = this.container;
    for (const { point, element } of this.pins) {
      const screen = point.clone().project(this.camera);
      element.style.transform =
        `translate(-50%, -50%) translate(${((screen.x + 1) / 2) * width}px, ${((1 - screen.y) / 2) * height}px)`;
      // A pin on the far side stays visible but steps back.
      const towards = point.clone().sub(this.camera.position);
      this.raycaster.set(this.camera.position, towards.clone().normalize());
      const wall = this.surface && this.raycaster.intersectObject(this.surface, false)[0];
      element.classList.toggle('behind', Boolean(wall) && wall.distance < towards.length() - this.radius / 40);
    }
  }
}
