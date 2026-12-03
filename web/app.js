import * as THREE from 'three';
import { OrbitControls } from '/vendor/OrbitControls.js';

// ---------- State ----------
let currentReport = null;
let selectedFeatureId = null;
let showAllMode = false;
let wireframeMode = false;
let labelsVisible = true;
let pollTimer = null;

// Three.js objects
let scene, camera, renderer, controls;
let modelMesh = null;
let modelBaseColors = null;
let overlayGroup = null;
let bedGroup = null;
let clipPlane = new THREE.Plane(new THREE.Vector3(0, 0, -1), 9999);
let camAnim = null;
let activeLabels = []; // { pos: THREE.Vector3, el: HTMLElement }

// ---------- Binary STL Loader (Exact Z-up, 1:1 face index match) ----------
function parseBinarySTL(buffer) {
  const dv = new DataView(buffer);
  const triCount = dv.getUint32(80, true);
  const positions = new Float32Array(triCount * 9);
  const normals = new Float32Array(triCount * 9);
  const colors = new Float32Array(triCount * 9);

  let offset = 84;
  for (let i = 0; i < triCount; i++) {
    const nx = dv.getFloat32(offset, true);
    const ny = dv.getFloat32(offset + 4, true);
    const nz = dv.getFloat32(offset + 8, true);
    offset += 12;

    for (let v = 0; v < 3; v++) {
      const idx = i * 9 + v * 3;
      positions[idx] = dv.getFloat32(offset, true);
      positions[idx + 1] = dv.getFloat32(offset + 4, true);
      positions[idx + 2] = dv.getFloat32(offset + 8, true);
      offset += 12;

      normals[idx] = nx;
      normals[idx + 1] = ny;
      normals[idx + 2] = nz;

      colors[idx] = 0.64;
      colors[idx + 1] = 0.70;
      colors[idx + 2] = 0.78;
    }
    offset += 2;
  }

  const geom = new THREE.BufferGeometry();
  geom.setAttribute('position', new THREE.BufferAttribute(positions, 3));
  geom.setAttribute('normal', new THREE.BufferAttribute(normals, 3));
  geom.setAttribute('color', new THREE.BufferAttribute(colors, 3));
  geom.computeBoundingBox();
  geom.computeBoundingSphere();
  return geom;
}

// ---------- Three.js Initialization ----------
function initThree() {
  const container = document.getElementById('three-container');
  scene = new THREE.Scene();

  camera = new THREE.PerspectiveCamera(42, container.clientWidth / container.clientHeight, 0.2, 4000);
  camera.up.set(0, 0, 1);
  camera.position.set(220, -40, 140);

  renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
  renderer.setSize(container.clientWidth, container.clientHeight);
  renderer.localClippingEnabled = true;
  container.appendChild(renderer.domElement);

  controls = new OrbitControls(camera, renderer.domElement);
  controls.enableDamping = true;
  controls.dampingFactor = 0.08;
  controls.target.set(135, 135, 25);

  scene.add(new THREE.HemisphereLight(0xe2e8f0, 0x1e293b, 0.9));
  const dir1 = new THREE.DirectionalLight(0xffffff, 1.05);
  dir1.position.set(300, -180, 380);
  scene.add(dir1);

  const dir2 = new THREE.DirectionalLight(0x93c5fd, 0.55);
  dir2.position.set(-200, 260, 180);
  scene.add(dir2);

  bedGroup = new THREE.Group();
  scene.add(bedGroup);
  drawBuildPlate(270, 270);

  overlayGroup = new THREE.Group();
  scene.add(overlayGroup);

  window.addEventListener('resize', () => {
    camera.aspect = container.clientWidth / container.clientHeight;
    camera.updateProjectionMatrix();
    renderer.setSize(container.clientWidth, container.clientHeight);
  });

  const projVec = new THREE.Vector3();
  function animate() {
    requestAnimationFrame(animate);
    if (camAnim) {
      camAnim.t = Math.min(1, camAnim.t + 0.07);
      const ease = 1 - Math.pow(1 - camAnim.t, 3);
      camera.position.lerpVectors(camAnim.fromEye, camAnim.toEye, ease);
      controls.target.lerpVectors(camAnim.fromTarget, camAnim.toTarget, ease);
      if (camAnim.t >= 1) camAnim = null;
    }
    controls.update();
    renderer.render(scene, camera);

    // Sync 3D projected floating labels
    if (activeLabels.length) {
      const w = container.clientWidth;
      const h = container.clientHeight;
      for (const item of activeLabels) {
        if (!labelsVisible) {
          item.el.style.display = 'none';
          continue;
        }
        projVec.copy(item.pos).project(camera);
        if (projVec.z > 1 || projVec.z < -1) {
          item.el.style.display = 'none';
          continue;
        }
        const sx = (projVec.x * 0.5 + 0.5) * w;
        const sy = (-projVec.y * 0.5 + 0.5) * h;
        item.el.style.display = 'block';
        item.el.style.left = `${sx.toFixed(1)}px`;
        item.el.style.top = `${sy.toFixed(1)}px`;
      }
    }
  }
  animate();
}

function drawBuildPlate(bx, by) {
  while (bedGroup.children.length) bedGroup.remove(bedGroup.children[0]);

  const plateGeom = new THREE.PlaneGeometry(bx, by);
  const plateMat = new THREE.MeshBasicMaterial({
    color: 0x0f172a,
    transparent: true,
    opacity: 0.72,
    side: THREE.DoubleSide,
  });
  const plate = new THREE.Mesh(plateGeom, plateMat);
  plate.position.set(bx / 2, by / 2, -0.05);
  bedGroup.add(plate);

  const step = 10;
  const linePts = [];
  for (let x = 0; x <= bx; x += step) linePts.push(x, 0, 0, x, by, 0);
  for (let y = 0; y <= by; y += step) linePts.push(0, y, 0, bx, y, 0);
  const gGeom = new THREE.BufferGeometry();
  gGeom.setAttribute('position', new THREE.Float32BufferAttribute(linePts, 3));
  bedGroup.add(new THREE.LineSegments(gGeom, new THREE.LineBasicMaterial({ color: 0x1e293b, transparent: true, opacity: 0.85 })));

  const borderPts = [0, 0, 0.02, bx, 0, 0.02, bx, by, 0.02, 0, by, 0.02, 0, 0, 0.02];
  const bGeom = new THREE.BufferGeometry();
  bGeom.setAttribute('position', new THREE.Float32BufferAttribute(borderPts, 3));
  bedGroup.add(new THREE.Line(bGeom, new THREE.LineBasicMaterial({ color: 0x3b82f6, opacity: 0.65, transparent: true })));

  bedGroup.add(new THREE.AxesHelper(32));
}

function flyCameraTo(eyeArr, targetArr) {
  camAnim = {
    t: 0,
    fromEye: camera.position.clone(),
    toEye: new THREE.Vector3(eyeArr[0], eyeArr[1], eyeArr[2]),
    fromTarget: controls.target.clone(),
    toTarget: new THREE.Vector3(targetArr[0], targetArr[1], targetArr[2]),
  };
}

function resetCameraToModel() {
  if (!currentReport) return;
  const bmin = currentReport.model.bbox_min;
  const bmax = currentReport.model.bbox_max;
  const cx = (bmin[0] + bmax[0]) / 2;
  const cy = (bmin[1] + bmax[1]) / 2;
  const cz = (bmin[2] + bmax[2]) / 2;
  const diag = Math.hypot(bmax[0] - bmin[0], bmax[1] - bmin[1], bmax[2] - bmin[2]);
  const d = Math.max(diag * 1.45, 55);
  flyCameraTo([cx + d * 0.75, cy - d * 0.85, cz + d * 0.6], [cx, cy, cz]);
}

function setClipZ(zVal) {
  const slider = document.getElementById('clip-slider');
  const max = parseFloat(slider.max);
  if (zVal === null || zVal >= max - 0.1) {
    slider.value = max;
    clipPlane.constant = max + 100.0;
    document.getElementById('clip-val').textContent = '全高';
  } else {
    const clamped = Math.max(0, Math.min(max, zVal));
    slider.value = clamped.toFixed(1);
    clipPlane.constant = clamped;
    document.getElementById('clip-val').textContent = `Z ≤ ${clamped.toFixed(1)}mm`;
  }
}

// ---------- Model & Overlay Rendering ----------
async function loadModelMesh(report) {
  const bed = report.model.bed_transform.bed_size;
  drawBuildPlate(bed[0], bed[1]);

  if (modelMesh) {
    scene.remove(modelMesh);
    modelMesh.geometry.dispose();
    modelMesh.material.dispose();
    modelMesh = null;
  }

  const res = await fetch(report.model.normalized_stl_url);
  if (!res.ok) throw new Error('Failed to load normalized STL');
  const buf = await res.arrayBuffer();
  const geom = parseBinarySTL(buf);
  modelBaseColors = new Float32Array(geom.getAttribute('color').array);

  const mat = new THREE.MeshStandardMaterial({
    vertexColors: true,
    roughness: 0.55,
    metalness: 0.1,
    side: THREE.DoubleSide,
    wireframe: wireframeMode,
    clippingPlanes: [clipPlane],
  });

  modelMesh = new THREE.Mesh(geom, mat);
  scene.add(modelMesh);

  const maxZ = Math.max(report.model.bbox_max[2], 1.0);
  const slider = document.getElementById('clip-slider');
  slider.max = (maxZ + 1.0).toFixed(1);
  setClipZ(null);

  resetCameraToModel();
}

function clearLabels() {
  const layer = document.getElementById('labels-layer');
  layer.innerHTML = '';
  activeLabels = [];
}

function addFloatingLabel(posArr, text, colorHex) {
  const layer = document.getElementById('labels-layer');
  const el = document.createElement('div');
  el.className = 'float-label';
  el.style.borderColor = colorHex;
  el.textContent = text;
  layer.appendChild(el);
  activeLabels.push({ pos: new THREE.Vector3(posArr[0], posArr[1], posArr[2]), el });
}

function shortFeatureTag(feat) {
  const m = feat.metrics || {};
  switch (feat.type) {
    case 'F01_OVERHANG': return `悬垂 ${m.max_overhang_deg ?? ''}°`;
    case 'F02_FLOATING_ISLAND': return `孤岛 Z=${m.lowest_z_mm ?? ''}mm`;
    case 'F03_BRIDGE_SPAN': return `桥接 ${m.max_bridge_span_mm ?? ''}mm`;
    case 'F04_THIN_WALL_LOSS':
      return m.min_thickness_mm !== undefined
        ? `薄壁 ${m.min_thickness_mm}mm${m.sliced_away_clusters ? ' (丢失)' : ''}`
        : `切片丢失微特征 (${m.sliced_away_clusters ?? 1}处)`;
    case 'F05_NARROW_GAP': return `窄缝 ${m.min_gap_mm ?? ''}mm`;
    case 'F06_BED_WARP_RISK': return `翘曲 ${m.aspect_ratio ?? ''}:1 (${m.sharp_corner_count ?? 0}尖角)`;
    case 'F07_TALL_SLENDER': return `瘦高 ${m.slender_ratio ?? ''}:1`;
    case 'F08_SHALLOW_DOME': return `浅斜面 ${m.shallow_area_mm2 ?? ''}mm²`;
    case 'F09_MICRO_RELIEF': return `浅浮雕/文字区`;
    case 'F11_SECTION_JUMP': return `截面突变 Z=${m.primary_z_mm ?? ''}mm`;
    case 'F12_SMALL_LAYER_TIME': return `小层时间 ${m.min_layer_time_s ?? ''}s`;
    case 'F13_STRINGING_TRAVEL': return `跨岛空移 ${m.cross_island_travel_count ?? ''}次`;
    case 'F14_SMOOTH_SEAM_VASE': return m.vase_mode_compatible ? '光滑曲面 / 可花瓶化' : '光滑曲面接缝';
    default: return feat.label;
  }
}

function clearOverlays() {
  while (overlayGroup.children.length) {
    const obj = overlayGroup.children[0];
    overlayGroup.remove(obj);
    if (obj.geometry) obj.geometry.dispose();
    if (obj.material) obj.material.dispose();
  }
  clearLabels();
  if (modelMesh && modelBaseColors) {
    const attr = modelMesh.geometry.getAttribute('color');
    attr.array.set(modelBaseColors);
    attr.needsUpdate = true;
  }
}

function addBBoxOverlay(bbox, colorHex, fillOpacity = 0.08) {
  const bmin = bbox[0], bmax = bbox[1];
  const sx = Math.max(bmax[0] - bmin[0], 0.4);
  const sy = Math.max(bmax[1] - bmin[1], 0.4);
  const sz = Math.max(bmax[2] - bmin[2], 0.4);
  const cx = (bmin[0] + bmax[0]) / 2;
  const cy = (bmin[1] + bmax[1]) / 2;
  const cz = (bmin[2] + bmax[2]) / 2;

  const boxGeom = new THREE.BoxGeometry(sx, sy, sz);
  const line = new THREE.LineSegments(
    new THREE.EdgesGeometry(boxGeom),
    new THREE.LineBasicMaterial({ color: colorHex })
  );
  line.position.set(cx, cy, cz);
  overlayGroup.add(line);

  if (fillOpacity > 0) {
    const fill = new THREE.Mesh(
      boxGeom,
      new THREE.MeshBasicMaterial({
        color: colorHex,
        transparent: true,
        opacity: fillOpacity,
        depthWrite: false,
        side: THREE.DoubleSide,
      })
    );
    fill.position.set(cx, cy, cz);
    overlayGroup.add(fill);
  } else {
    boxGeom.dispose();
  }
}

function addZBandOverlay(zRange, modelBBox, colorHex) {
  const bmin = modelBBox[0], bmax = modelBBox[1];
  const sx = (bmax[0] - bmin[0]) + 10;
  const sy = (bmax[1] - bmin[1]) + 10;
  const sz = Math.max(zRange[1] - zRange[0], 0.5);
  const cx = (bmin[0] + bmax[0]) / 2;
  const cy = (bmin[1] + bmax[1]) / 2;
  const cz = (zRange[0] + zRange[1]) / 2;

  const slabGeom = new THREE.BoxGeometry(sx, sy, sz);
  const slab = new THREE.Mesh(
    slabGeom,
    new THREE.MeshBasicMaterial({ color: colorHex, transparent: true, opacity: 0.28, depthWrite: false })
  );
  slab.position.set(cx, cy, cz);
  overlayGroup.add(slab);

  const ring = new THREE.LineSegments(
    new THREE.EdgesGeometry(slabGeom),
    new THREE.LineBasicMaterial({ color: colorHex })
  );
  ring.position.set(cx, cy, cz);
  overlayGroup.add(ring);
}

function addPinOverlay(pt, colorHex, radius = 1.1) {
  const sphere = new THREE.Mesh(
    new THREE.SphereGeometry(radius, 14, 14),
    new THREE.MeshBasicMaterial({ color: colorHex })
  );
  sphere.position.set(pt[0], pt[1], pt[2]);
  overlayGroup.add(sphere);
}

function addPolylinesOverlay(polylines, colorHex) {
  const segPts = [];
  for (const poly of polylines) {
    for (let i = 0; i < poly.length - 1; i++) {
      const a = poly[i], b = poly[i + 1];
      segPts.push(a[0], a[1], a[2], b[0], b[1], b[2]);
    }
  }
  if (!segPts.length) return;
  const geom = new THREE.BufferGeometry();
  geom.setAttribute('position', new THREE.Float32BufferAttribute(segPts, 3));
  overlayGroup.add(new THREE.LineSegments(
    geom,
    new THREE.LineBasicMaterial({ color: colorHex, transparent: true, opacity: 0.92 })
  ));
}

function highlightFeatureFaces(features) {
  if (!modelMesh || !modelBaseColors) return;
  const attr = modelMesh.geometry.getAttribute('color');
  const arr = attr.array;
  const triCount = arr.length / 9;

  const anyFaces = features.some(f => f.render.face_indices && f.render.face_indices.length > 0);
  if (anyFaces) {
    for (let i = 0; i < arr.length; i += 3) {
      arr[i] = 0.34;
      arr[i + 1] = 0.39;
      arr[i + 2] = 0.47;
    }
  } else {
    arr.set(modelBaseColors);
  }

  for (const feat of features) {
    const indices = feat.render.face_indices;
    if (!indices || !indices.length) continue;
    const c = new THREE.Color(feat.render.color);
    for (let k = 0; k < indices.length; k++) {
      const fIdx = indices[k];
      if (fIdx < 0 || fIdx >= triCount) continue;
      const base = fIdx * 9;
      arr[base] = c.r; arr[base + 1] = c.g; arr[base + 2] = c.b;
      arr[base + 3] = c.r; arr[base + 4] = c.g; arr[base + 5] = c.b;
      arr[base + 6] = c.r; arr[base + 7] = c.g; arr[base + 8] = c.b;
    }
  }
  attr.needsUpdate = true;
}

function renderFeatureOverlays(featuresToShow) {
  clearOverlays();
  if (!currentReport || !featuresToShow.length) return;

  highlightFeatureFaces(featuresToShow);
  const modelBBox = [currentReport.model.bbox_min, currentReport.model.bbox_max];
  const singleMode = featuresToShow.length === 1;
  let labelBudget = singleMode ? 4 : 5;

  for (const feat of featuresToShow) {
    const r = feat.render;
    const color = r.color || '#ef4444';

    if (r.bboxes && r.bboxes.length) {
      for (const b of r.bboxes) addBBoxOverlay(b, color, 0.08);
    } else if (r.bbox && r.primitive !== 'z_band' && r.primitive !== 'face_highlight') {
      addBBoxOverlay(r.bbox, color, 0.05);
    }

    if (r.z_ranges && r.z_ranges.length) {
      for (const zr of r.z_ranges) addZBandOverlay(zr, modelBBox, color);
    }

    if (r.pin_points && r.pin_points.length) {
      const pinRadius = r.pin_points.length > 40 ? 0.55 : 1.15;
      for (const pt of r.pin_points) addPinOverlay(pt, color, pinRadius);
    }

    if (r.polylines && r.polylines.length) {
      addPolylinesOverlay(r.polylines, color);
    }

    // Add 3D floating label(s)
    if (labelBudget > 0) {
      const anchor = r.pin_points?.[0]
        ? r.pin_points[0]
        : (r.bbox ? [(r.bbox[0][0] + r.bbox[1][0]) / 2, (r.bbox[0][1] + r.bbox[1][1]) / 2, r.bbox[1][2]] : null);
      if (anchor) {
        addFloatingLabel(anchor, shortFeatureTag(feat), color);
        labelBudget--;
      }
      if (singleMode && r.pin_points && r.pin_points.length > 1 && r.pin_points.length <= 6) {
        for (let i = 1; i < Math.min(r.pin_points.length, 4); i++) {
          const pt = r.pin_points[i];
          addFloatingLabel(pt, `#${i + 1} (Z=${pt[2].toFixed(1)}mm)`, color);
        }
      }
    }
  }
}

// ---------- Interactive Layer-Time & Extrusion Sparkline ----------
function renderLayerChart(report) {
  const box = document.getElementById('layer-chart-box');
  const svg = document.getElementById('layer-chart-svg');
  const pts = report.layer_profile || [];
  if (pts.length < 3) {
    box.classList.add('hidden');
    return;
  }
  box.classList.remove('hidden');

  const W = 330, H = 68, padX = 6, padY = 6;
  const maxZ = Math.max(pts[pts.length - 1].z, 1);
  const maxT = Math.max(...pts.map(p => p.time_s), 1);
  const maxE = Math.max(...pts.map(p => p.extruded_e), 1);

  const toX = z => padX + (z / maxZ) * (W - padX * 2);
  const toYT = t => H - padY - (t / maxT) * (H - padY * 2);
  const toYE = e => H - padY - (e / maxE) * (H - padY * 2);

  const tPath = pts.map((p, i) => `${i === 0 ? 'M' : 'L'}${toX(p.z).toFixed(1)},${toYT(p.time_s).toFixed(1)}`).join(' ');
  const ePath = pts.map((p, i) => `${i === 0 ? 'M' : 'L'}${toX(p.z).toFixed(1)},${toYE(p.extruded_e).toFixed(1)}`).join(' ');

  // Jump markers from F11
  const f11 = report.features.find(f => f.type === 'F11_SECTION_JUMP');
  const jumpLines = (f11?.metrics?.all_jump_z_mm || [])
    .map(z => `<line x1="${toX(z).toFixed(1)}" y1="2" x2="${toX(z).toFixed(1)}" y2="${H - 2}" stroke="#a855f7" stroke-width="1" stroke-dasharray="2,2" opacity="0.8"/>`)
    .join('');

  svg.innerHTML = `
    ${jumpLines}
    <path d="${ePath}" fill="none" stroke="#c084fc" stroke-width="1.3" opacity="0.75"/>
    <path d="${tPath}" fill="none" stroke="#60a5fa" stroke-width="1.6"/>
    <text x="${padX + 2}" y="13" fill="#94a3b8" font-size="9">Z=0</text>
    <text x="${W - padX - 42}" y="13" fill="#94a3b8" font-size="9">Z=${maxZ.toFixed(0)}mm</text>
  `;

  svg.onclick = (ev) => {
    const rect = svg.getBoundingClientRect();
    const ratio = Math.max(0, Math.min(1, (ev.clientX - rect.left) / rect.width));
    setClipZ(ratio * maxZ);
  };
}

// ---------- UI Rendering ----------
function renderReportUI(report, preserveSelection = false) {
  const listEl = document.getElementById('feature-list');
  const prevScroll = listEl.scrollTop;

  currentReport = report;
  document.getElementById('btn-export').disabled = false;
  document.getElementById('btn-add-missed').disabled = false;

  const d = report.model.dimensions_mm;
  document.getElementById('model-meta-pill').textContent =
    `${report.model.filename} · ${d[0].toFixed(1)}×${d[1].toFixed(1)}×${d[2].toFixed(1)} mm · ${report.model.triangle_count.toLocaleString()} 面`;

  const sc = report.slicer_context;
  const pill = document.getElementById('channel-status-pill');
  pill.classList.remove('hidden', 'running', 'done', 'failed');
  const fastMs = sc.elapsed_ms.fast_mesh ?? '-';
  if (sc.status === 'pending' || sc.status === 'running') {
    pill.classList.add('running');
    pill.textContent = `⚡ Mesh ${fastMs}ms · 切片 (${sc.engine}) 运行中...`;
  } else if (sc.status === 'completed') {
    pill.classList.add('done');
    const deepMs = sc.elapsed_ms.deep_total ?? sc.elapsed_ms.deep_slice ?? 0;
    pill.textContent = `● 双通道完成 · Mesh ${fastMs}ms + ${sc.engine} ${(deepMs / 1000).toFixed(1)}s (${sc.layer_count}层)`;
  } else if (sc.status === 'failed') {
    pill.classList.add('failed');
    pill.textContent = `⚠ 切片失败（已展示 Mesh）: ${(sc.error || '').slice(0, 45)}`;
  } else {
    pill.classList.add('done');
    pill.textContent = `⚡ 仅 Mesh 通道 (${fastMs}ms)`;
  }

  renderLayerChart(report);

  const p0 = report.features.filter(f => f.severity === 'P0').length;
  document.getElementById('feature-stats').textContent =
    `共命中 ${report.features.length} 项特征（P0 高危 ${p0} 项）· 点击单选高亮`;

  if (!report.features.length) {
    listEl.innerHTML = `<div class="empty-state">未命中明显高风险工艺特征（常规安全模型）。</div>`;
    clearOverlays();
    return;
  }

  listEl.innerHTML = '';
  for (const feat of report.features) {
    const card = document.createElement('div');
    card.className = 'feat-card' + (selectedFeatureId === feat.id ? ' active' : '');
    card.dataset.featId = feat.id;
    const srcLabel = feat.source === 'fast_mesh' ? 'Mesh几何' : (feat.source === 'deep_slice' ? '切片路径' : 'Mesh+切片融合');
    const rev = feat.process_review?.status || 'pending';

    card.innerHTML = `
      <div class="feat-head">
        <div class="feat-title">
          <span class="color-dot" style="background:${feat.render.color}"></span>
          <span>${feat.label}</span>
        </div>
        <span class="sev-badge sev-${feat.severity}">${feat.severity}</span>
      </div>
      <div class="feat-tags">
        <span class="src-tag">${srcLabel}</span>
        ${feat.mapped_scoring_items.map(s => `<span class="src-tag">${s}</span>`).join('')}
      </div>
      <div class="feat-summary">${feat.summary}</div>
      <div class="feat-review">
        <button class="rev-btn ${rev === 'confirmed' ? 'ok' : ''}" data-action="confirmed">✅ 框对了</button>
        <button class="rev-btn ${rev === 'false_positive' ? 'bad' : ''}" data-action="false_positive">❌ 误报</button>
      </div>
    `;

    card.addEventListener('click', () => selectSingleFeature(feat.id));
    card.querySelectorAll('.rev-btn').forEach(btn => {
      btn.addEventListener('click', async (ev) => {
        ev.stopPropagation();
        await submitReviewInPlace(feat.id, btn.dataset.action, card);
      });
    });
    listEl.appendChild(card);
  }

  // Restore scroll position so review clicks never jump!
  if (preserveSelection) {
    listEl.scrollTop = prevScroll;
  }

  const missedSec = document.getElementById('missed-section');
  const missedList = document.getElementById('missed-list');
  if (report.missed_notes && report.missed_notes.length) {
    missedSec.classList.remove('hidden');
    missedList.innerHTML = report.missed_notes
      .map(m => `<div class="missed-item"><strong>${m.scoring_item}</strong>：${m.note}</div>`)
      .join('');
  } else {
    missedSec.classList.add('hidden');
  }

  if (showAllMode) {
    renderFeatureOverlays(report.features);
  } else if (preserveSelection && selectedFeatureId) {
    const found = report.features.find(f => f.id === selectedFeatureId);
    if (found) {
      renderFeatureOverlays([found]);
      renderSelectedDetail(found);
    }
  } else if (!preserveSelection && report.features.length) {
    selectSingleFeature(report.features[0].id);
  }
}

function renderSelectedDetail(feat) {
  const el = document.getElementById('selected-detail');
  if (!feat) {
    el.classList.add('hidden');
    return;
  }
  el.classList.remove('hidden');
  const chips = Object.entries(feat.metrics || {})
    .slice(0, 6)
    .map(([k, v]) => `<span class="metric-chip">${k}: ${Array.isArray(v) ? v.slice(0, 3).join(',') : v}</span>`)
    .join('');

  el.innerHTML = `
    <div style="font-weight:700;color:#fff">${feat.label} (${feat.type})</div>
    <div class="detail-advice">💡 ${feat.advice || ''}</div>
    <div class="detail-metrics">${chips}</div>
  `;
}

function selectSingleFeature(featureId) {
  if (!currentReport) return;
  showAllMode = false;
  document.getElementById('btn-show-all').classList.remove('active');
  selectedFeatureId = featureId;

  const feat = currentReport.features.find(f => f.id === featureId);
  if (!feat) return;

  document.querySelectorAll('.feat-card').forEach((card) => {
    card.classList.toggle('active', card.dataset.featId === featureId);
  });

  renderFeatureOverlays([feat]);
  renderSelectedDetail(feat);

  if (feat.render.camera_hint) {
    flyCameraTo(feat.render.camera_hint.eye, feat.render.camera_hint.target);
  }
}

// ---------- API Calls ----------
async function openJob(jobId, reloadMesh = true) {
  stopPolling();
  const res = await fetch(`/api/jobs/${jobId}`);
  if (!res.ok) return;
  const report = await res.json();
  selectedFeatureId = null;
  showAllMode = false;

  if (reloadMesh) {
    await loadModelMesh(report);
  }
  renderReportUI(report, false);
  refreshJobsList();

  if (report.slicer_context.status === 'pending' || report.slicer_context.status === 'running') {
    startPolling(jobId);
  }
}

function startPolling(jobId) {
  stopPolling();
  pollTimer = setInterval(async () => {
    const res = await fetch(`/api/jobs/${jobId}`);
    if (!res.ok) return;
    const updated = await res.json();
    if (!currentReport || currentReport.job_id !== jobId) {
      stopPolling();
      return;
    }
    renderReportUI(updated, true);
    if (updated.slicer_context.status !== 'pending' && updated.slicer_context.status !== 'running') {
      stopPolling();
      refreshJobsList();
    }
  }, 1500);
}

function stopPolling() {
  if (pollTimer) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
}

async function uploadFile(file) {
  const fd = new FormData();
  fd.append('file', file);
  fd.append('material', document.getElementById('material-select').value);
  fd.append('run_deep', document.getElementById('deep-toggle').checked ? 'true' : 'false');

  document.getElementById('model-meta-pill').textContent = `正在分析 ${file.name}（通道 A）...`;
  const res = await fetch('/api/inspect', { method: 'POST', body: fd });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: '上传分析失败' }));
    alert(err.detail || '上传分析失败');
    return;
  }
  const report = await res.json();
  await openJob(report.job_id, true);
}

async function inspectSample(name) {
  const mat = document.getElementById('material-select').value;
  const deep = document.getElementById('deep-toggle').checked;
  document.getElementById('model-meta-pill').textContent = `正在加载样板 ${name}...`;
  const res = await fetch(`/api/samples/${encodeURIComponent(name)}/inspect?material=${mat}&run_deep=${deep}`, {
    method: 'POST',
  });
  if (!res.ok) {
    alert('样板加载失败');
    return;
  }
  const report = await res.json();
  await openJob(report.job_id, true);
}

async function submitReviewInPlace(featureId, status, cardEl) {
  if (!currentReport) return;
  const res = await fetch(`/api/jobs/${currentReport.job_id}/features/${featureId}/review`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ status, comment: '' }),
  });
  if (res.ok) {
    currentReport = await res.json();
    // Update clicked card button classes in place with zero scroll jump!
    cardEl.querySelectorAll('.rev-btn').forEach(b => {
      b.classList.remove('ok', 'bad');
      if (b.dataset.action === status) {
        b.classList.add(status === 'confirmed' ? 'ok' : 'bad');
      }
    });
  }
}

async function openStatsModal() {
  const res = await fetch('/api/reviews/summary');
  if (!res.ok) return;
  const s = await res.json();

  document.getElementById('stats-kpi-grid').innerHTML = `
    <div class="stats-kpi"><div class="stats-kpi-val">${s.job_count}</div><div class="stats-kpi-lbl">已检模型数</div></div>
    <div class="stats-kpi"><div class="stats-kpi-val" style="color:#6ee7b7">${s.precision_pct !== null ? s.precision_pct + '%' : '-'}</div><div class="stats-kpi-lbl">标定精确率</div></div>
    <div class="stats-kpi"><div class="stats-kpi-val">${s.confirmed} / ${s.false_positive}</div><div class="stats-kpi-lbl">框对 / 误报</div></div>
    <div class="stats-kpi"><div class="stats-kpi-val" style="color:#fcd34d">${s.missed_total}</div><div class="stats-kpi-lbl">登记漏框</div></div>
  `;

  const rows = Object.entries(s.by_type || {})
    .sort((a, b) => b[1].total - a[1].total)
    .map(([ft, d]) => {
      const rev = d.confirmed + d.false_positive;
      const prec = rev > 0 ? `${Math.round((d.confirmed / rev) * 100)}%` : '-';
      return `<tr><td><strong>${d.label}</strong></td><td>${d.total}</td><td style="color:#6ee7b7">${d.confirmed}</td><td style="color:#fca5a5">${d.false_positive}</td><td>${prec}</td></tr>`;
    }).join('');

  document.getElementById('stats-table-wrap').innerHTML = rows
    ? `<table class="stats-table"><thead><tr><th>特征类别</th><th>检出</th><th>框对</th><th>误报</th><th>精确率</th></tr></thead><tbody>${rows}</tbody></table>`
    : `<div class="muted-hint" style="padding:16px;text-align:center;">暂无已标定数据</div>`;

  document.getElementById('stats-modal').classList.remove('hidden');
}

async function refreshHealth() {
  const res = await fetch('/api/health');
  if (!res.ok) return;
  const h = await res.json();
  const badge = document.getElementById('slicer-badge');
  if (h.slicer.available) {
    badge.classList.add('ok');
    badge.textContent = `切片就绪: ${h.slicer.name}`;
  } else {
    badge.textContent = '仅 Mesh 模式（未检测到本地切片器）';
  }
}

async function refreshSamples() {
  const res = await fetch('/api/samples');
  if (!res.ok) return;
  const items = await res.json();
  const el = document.getElementById('samples-list');
  if (!items.length) {
    el.innerHTML = '<div class="muted-hint">无内置样板</div>';
    return;
  }
  el.innerHTML = '';
  for (const s of items) {
    const div = document.createElement('div');
    div.className = 'rail-item';
    div.innerHTML = `
      <div class="rail-item-name">📦 ${s.name}</div>
      <div class="rail-item-meta"><span>${s.size_kb} KB</span><span style="color:#60a5fa">点击体检</span></div>
    `;
    div.addEventListener('click', () => inspectSample(s.name));
    el.appendChild(div);
  }
}

async function refreshJobsList() {
  const res = await fetch('/api/jobs');
  if (!res.ok) return;
  const jobs = await res.json();
  const el = document.getElementById('jobs-list');
  if (!jobs.length) {
    el.innerHTML = '<div class="muted-hint">暂无历史记录</div>';
    return;
  }
  el.innerHTML = '';
  for (const j of jobs) {
    const div = document.createElement('div');
    div.className = 'rail-item' + (currentReport?.job_id === j.job_id ? ' active' : '');
    div.innerHTML = `
      <div class="rail-item-name">${j.filename}</div>
      <div class="rail-item-meta">
        <span>${j.feature_count} 特征 (P0:${j.p0_count})</span>
        <span>${j.slicer_status}</span>
      </div>
    `;
    div.addEventListener('click', () => openJob(j.job_id, true));
    el.appendChild(div);
  }
}

// ---------- Wire Events ----------
function bindEvents() {
  document.getElementById('file-input').addEventListener('change', (e) => {
    const f = e.target.files?.[0];
    if (f) uploadFile(f);
    e.target.value = '';
  });

  const vp = document.querySelector('.viewport-pane');
  const overlay = document.getElementById('drop-overlay');
  vp.addEventListener('dragover', (e) => {
    e.preventDefault();
    overlay.classList.remove('hidden');
  });
  vp.addEventListener('dragleave', (e) => {
    if (e.target === overlay) overlay.classList.add('hidden');
  });
  vp.addEventListener('drop', (e) => {
    e.preventDefault();
    overlay.classList.add('hidden');
    const f = e.dataTransfer?.files?.[0];
    if (f) uploadFile(f);
  });

  document.getElementById('btn-reset-cam').addEventListener('click', resetCameraToModel);

  document.getElementById('btn-show-all').addEventListener('click', (e) => {
    if (!currentReport) return;
    showAllMode = !showAllMode;
    e.target.classList.toggle('active', showAllMode);
    if (showAllMode) {
      selectedFeatureId = null;
      document.querySelectorAll('.feat-card').forEach(c => c.classList.remove('active'));
      renderSelectedDetail(null);
      renderFeatureOverlays(currentReport.features);
    } else {
      clearOverlays();
    }
  });

  document.getElementById('btn-clear-hl').addEventListener('click', () => {
    showAllMode = false;
    selectedFeatureId = null;
    document.getElementById('btn-show-all').classList.remove('active');
    document.querySelectorAll('.feat-card').forEach(c => c.classList.remove('active'));
    renderSelectedDetail(null);
    clearOverlays();
  });

  document.getElementById('btn-wireframe').addEventListener('click', (e) => {
    wireframeMode = !wireframeMode;
    e.target.classList.toggle('active', wireframeMode);
    if (modelMesh) modelMesh.material.wireframe = wireframeMode;
  });

  document.getElementById('btn-toggle-labels').addEventListener('click', (e) => {
    labelsVisible = !labelsVisible;
    e.target.classList.toggle('active', labelsVisible);
  });

  document.getElementById('clip-slider').addEventListener('input', (e) => {
    setClipZ(parseFloat(e.target.value));
  });

  document.getElementById('btn-export').addEventListener('click', async () => {
    if (!currentReport) return;
    const res = await fetch(`/api/jobs/${currentReport.job_id}/export`);
    if (!res.ok) return;
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${currentReport.model.filename}_features.json`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  });

  document.getElementById('btn-open-browser')?.addEventListener('click', async () => {
    await fetch('/api/open-browser', { method: 'POST' });
  });

  document.getElementById('btn-refresh-jobs').addEventListener('click', refreshJobsList);

  // Review stats modal
  const statsModal = document.getElementById('stats-modal');
  document.getElementById('btn-review-stats').addEventListener('click', openStatsModal);
  document.getElementById('btn-close-stats').addEventListener('click', () => statsModal.classList.add('hidden'));
  document.getElementById('btn-export-csv').addEventListener('click', async () => {
    const res = await fetch('/api/reviews/export.csv');
    if (!res.ok) return;
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'mfi_process_reviews.csv';
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  });

  // Missed feature modal
  const modal = document.getElementById('missed-modal');
  document.getElementById('btn-add-missed').addEventListener('click', () => modal.classList.remove('hidden'));
  document.getElementById('btn-cancel-missed').addEventListener('click', () => modal.classList.add('hidden'));
  document.getElementById('btn-submit-missed').addEventListener('click', async () => {
    if (!currentReport) return;
    const item = document.getElementById('missed-scoring-select').value;
    const note = document.getElementById('missed-note-input').value.trim();
    if (!note) return;
    const res = await fetch(`/api/jobs/${currentReport.job_id}/missed`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ scoring_item: item, note }),
    });
    if (res.ok) {
      document.getElementById('missed-note-input').value = '';
      modal.classList.add('hidden');
      renderReportUI(await res.json(), true);
    }
  });
}

// ---------- Boot ----------
initThree();
bindEvents();
refreshHealth();
refreshSamples();
refreshJobsList();
