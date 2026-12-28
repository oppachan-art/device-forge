"use strict";
/* Offline WebGL 2 viewer for the interactive site: STL and primitive parts, revolute and prismatic joints
   (nested), orbit camera, part highlight, see-through mode and traced paths. No external libraries.
   Reads DATA (the site config with meshes) and poseAt / updateUI from the page script. */
(function () {
  const canvas = document.getElementById("gl"), view = document.getElementById("view");
  const gl = canvas.getContext("webgl2", { antialias: true, alpha: true, premultipliedAlpha: false });
  if (!gl) { document.getElementById("nogl").style.display = "flex"; document.getElementById("ready").textContent = "No 3D"; return; }

  /* ---------- 4x4 column-major matrices ---------- */
  const I4 = () => [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1];
  function mul(a, b) { const o = new Array(16); for (let c = 0; c < 4; c++) for (let r = 0; r < 4; r++) { let s = 0; for (let k = 0; k < 4; k++) s += a[k * 4 + r] * b[c * 4 + k]; o[c * 4 + r] = s; } return o; }
  const T = (x, y, z) => [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, x, y, z, 1];
  const S = (x, y, z) => [x, 0, 0, 0, 0, y, 0, 0, 0, 0, z, 0, 0, 0, 0, 1];
  function R(ax, deg) {
    const n = Math.hypot(...ax) || 1, x = ax[0] / n, y = ax[1] / n, z = ax[2] / n, a = deg * Math.PI / 180, c = Math.cos(a), s = Math.sin(a), t = 1 - c;
    return [t * x * x + c, t * x * y + s * z, t * x * z - s * y, 0, t * x * y - s * z, t * y * y + c, t * y * z + s * x, 0, t * x * z + s * y, t * y * z - s * x, t * z * z + c, 0, 0, 0, 0, 1];
  }
  const apply = (m, p) => [0, 1, 2].map(r => m[r] * p[0] + m[4 + r] * p[1] + m[8 + r] * p[2] + m[12 + r]);
  function normalMat(m) {   // inverse-transpose of the upper 3x3
    const a = m[0], b = m[1], c = m[2], d = m[4], e = m[5], f = m[6], g = m[8], h = m[9], i = m[10];
    const A = e * i - f * h, B = -(d * i - f * g), C = d * h - e * g, det = a * A + b * B + c * C || 1;
    return [A / det, B / det, C / det, -(b * i - c * h) / det, (a * i - c * g) / det, -(a * h - b * g) / det, (b * f - c * e) / det, -(a * f - c * d) / det, (a * e - b * d) / det];
  }
  function persp(fov, asp, n, f) { const t = 1 / Math.tan(fov / 2); return [t / asp, 0, 0, 0, 0, t, 0, 0, 0, 0, (f + n) / (n - f), -1, 0, 0, 2 * f * n / (n - f), 0]; }
  function lookAt(e, c, u) {
    const sub = (p, q) => [p[0] - q[0], p[1] - q[1], p[2] - q[2]], cross = (p, q) => [p[1] * q[2] - p[2] * q[1], p[2] * q[0] - p[0] * q[2], p[0] * q[1] - p[1] * q[0]];
    const nrm = p => { const l = Math.hypot(...p) || 1; return p.map(v => v / l); }, dot = (p, q) => p[0] * q[0] + p[1] * q[1] + p[2] * q[2];
    const z = nrm(sub(e, c)), x = nrm(cross(u, z)), y = cross(z, x);
    return [x[0], y[0], z[0], 0, x[1], y[1], z[1], 0, x[2], y[2], z[2], 0, -dot(x, e), -dot(y, e), -dot(z, e), 1];
  }

  /* ---------- shaders ---------- */
  function prog(vs, fs) {
    const p = gl.createProgram();
    for (const [t, src] of [[gl.VERTEX_SHADER, vs], [gl.FRAGMENT_SHADER, fs]]) { const s = gl.createShader(t); gl.shaderSource(s, src); gl.compileShader(s); if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw Error(gl.getShaderInfoLog(s)); gl.attachShader(p, s); }
    gl.linkProgram(p); return p;
  }
  const P = prog(`#version 300 es
    in vec3 p; in vec3 n; uniform mat4 uM, uVP; uniform mat3 uN; out vec3 vN; out vec3 vW;
    void main(){ vec4 w = uM * vec4(p,1.0); vW = w.xyz; vN = normalize(uN * n); gl_Position = uVP * w; }`,
  `#version 300 es
    precision highp float; in vec3 vN; in vec3 vW; uniform vec3 uC, uE, uEye; uniform float uA, uMetal; out vec4 o;
    void main(){ vec3 n = normalize(vN); vec3 v = normalize(uEye - vW); if (dot(n, v) < 0.0) n = -n;
      vec3 l1 = normalize(vec3(0.45,-0.6,0.9)), l2 = normalize(vec3(-0.7,0.5,0.3));
      float d = max(dot(n,l1),0.0)*0.75 + max(dot(n,l2),0.0)*0.25;
      float hemi = 0.5 + 0.5*n.z; vec3 amb = mix(vec3(0.10,0.13,0.20), vec3(0.42,0.50,0.62), hemi);
      float spec = pow(max(dot(reflect(-l1,n), v),0.0), 28.0) * (0.15 + 0.5*uMetal);
      vec3 c = uC*(amb*0.55 + d*0.95) + spec + uE; o = vec4(c, uA); }`);
  const PL = prog(`#version 300 es
    in vec3 p; uniform mat4 uVP; void main(){ gl_Position = uVP * vec4(p,1.0); }`,
  `#version 300 es
    precision highp float; uniform vec4 uC; out vec4 o; void main(){ o = uC; }`);
  const loc = (pr, n) => gl.getUniformLocation(pr, n);
  const U = { M: loc(P, "uM"), VP: loc(P, "uVP"), N: loc(P, "uN"), C: loc(P, "uC"), E: loc(P, "uE"), A: loc(P, "uA"), Eye: loc(P, "uEye"), Metal: loc(P, "uMetal") };
  const UL = { VP: loc(PL, "uVP"), C: loc(PL, "uC") };

  /* ---------- geometry ---------- */
  function unpackF32(b64) { const raw = atob(b64), u = new Uint8Array(raw.length); for (let i = 0; i < raw.length; i++) u[i] = raw.charCodeAt(i); return new Float32Array(u.buffer); }
  function withNormals(pos) {           // flat normals per triangle
    const nor = new Float32Array(pos.length);
    for (let i = 0; i < pos.length; i += 9) {
      const ax = pos[i + 3] - pos[i], ay = pos[i + 4] - pos[i + 1], az = pos[i + 5] - pos[i + 2], bx = pos[i + 6] - pos[i], by = pos[i + 7] - pos[i + 1], bz = pos[i + 8] - pos[i + 2];
      let nx = ay * bz - az * by, ny = az * bx - ax * bz, nz = ax * by - ay * bx; const l = Math.hypot(nx, ny, nz) || 1; nx /= l; ny /= l; nz /= l;
      for (let k = 0; k < 3; k++) { nor[i + 3 * k] = nx; nor[i + 3 * k + 1] = ny; nor[i + 3 * k + 2] = nz; }
    }
    return nor;
  }
  function boxTris(sx, sy, sz) {
    const x = sx / 2, y = sy / 2, z = sz / 2, v = [];
    const q = (a, b, c, d) => v.push(...a, ...b, ...c, ...a, ...c, ...d);
    const P8 = [[-x, -y, -z], [x, -y, -z], [x, y, -z], [-x, y, -z], [-x, -y, z], [x, -y, z], [x, y, z], [-x, y, z]];
    q(P8[0], P8[3], P8[2], P8[1]); q(P8[4], P8[5], P8[6], P8[7]); q(P8[0], P8[1], P8[5], P8[4]); q(P8[2], P8[3], P8[7], P8[6]); q(P8[1], P8[2], P8[6], P8[5]); q(P8[3], P8[0], P8[4], P8[7]);
    return new Float32Array(v);
  }
  function cylTris(c) {                 // along z, base at -h/2 (or 0 with from_base), then turned to its axis
    const n = 40, r1 = c.r, r2 = c.r2 ?? c.r, h = c.h, z0 = c.from_base ? 0 : -h / 2, z1 = z0 + h, v = [];
    for (let i = 0; i < n; i++) {
      const a = 2 * Math.PI * i / n, b = 2 * Math.PI * (i + 1) / n, ca = Math.cos(a), sa = Math.sin(a), cb = Math.cos(b), sb = Math.sin(b);
      v.push(r1 * ca, r1 * sa, z0, r1 * cb, r1 * sb, z0, r2 * cb, r2 * sb, z1, r1 * ca, r1 * sa, z0, r2 * cb, r2 * sb, z1, r2 * ca, r2 * sa, z1);
      v.push(0, 0, z0, r1 * cb, r1 * sb, z0, r1 * ca, r1 * sa, z0, 0, 0, z1, r2 * ca, r2 * sa, z1, r2 * cb, r2 * sb, z1);
    }
    const out = new Float32Array(v), ax = c.axis || "z";
    if (ax !== "z") for (let i = 0; i < out.length; i += 3) { const x = out[i], y = out[i + 1], z = out[i + 2]; if (ax === "x") { out[i] = z; out[i + 1] = y; out[i + 2] = -x; } else { out[i] = x; out[i + 1] = z; out[i + 2] = -y; } }
    return out;
  }
  function upload(pos) {
    const vao = gl.createVertexArray(); gl.bindVertexArray(vao);
    for (const [arr, name] of [[pos, "p"], [withNormals(pos), "n"]]) { const b = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, b); gl.bufferData(gl.ARRAY_BUFFER, arr, gl.STATIC_DRAW); const l = gl.getAttribLocation(P, name); gl.enableVertexAttribArray(l); gl.vertexAttribPointer(l, 3, gl.FLOAT, false, 0, 0); }
    gl.bindVertexArray(null); return { vao, count: pos.length / 3 };
  }
  const PAL = { metal: "#a7b3c4", dark: "#55657e", steel: "#e1e6ee", accent: "#6ff0e0", black: "#2a3446", carbon: "#262c36", board: "#1f6b4a", battery: "#3a4a6a", warn: "#ffb454", plastic: "#7d8aa0" };
  const rgb = c => { const h = (PAL[c] || c || PAL.metal).replace("#", ""); return [0, 2, 4].map(i => parseInt(h.slice(i, i + 2), 16) / 255); };

  /* ---------- joints (world coordinates of the start pose) ---------- */
  const J = {}; (DATA.joints || []).forEach(j => J[j.id] = j);
  function jointMats(pose) {
    const M = {};
    const get = id => {
      if (M[id]) return M[id];
      const j = J[id], o = j.origin || [0, 0, 0], v = pose[id] ?? 0, parent = j.parent ? get(j.parent) : I4();
      const local = (j.type || "revolute") === "revolute" ? mul(T(...o), mul(R(j.axis || [0, 0, 1], v), T(-o[0], -o[1], -o[2])))
        : (() => { const a = j.axis || [0, 0, 1], n = Math.hypot(...a) || 1; return T(a[0] / n * v, a[1] / n * v, a[2] / n * v); })();
      return (M[id] = mul(parent, local));
    };
    Object.keys(J).forEach(get); return M;
  }
  const parts = (DATA.parts || []).map(p => {
    const pos = p.mesh ? unpackF32(p.mesh) : p.box ? boxTris(...p.box) : cylTris(p.cyl);
    const tr = p.transform || {}, at = p.at || [0, 0, 0], tt = tr.translate || [0, 0, 0], rd = tr.rotate_deg || [0, 0, 0], sc = tr.scale || [1, 1, 1];
    const local = mul(T(at[0] + tt[0], at[1] + tt[1], at[2] + tt[2]), mul(R([1, 0, 0], rd[0]), mul(R([0, 1, 0], rd[1]), mul(R([0, 0, 1], rd[2]), S(...(Array.isArray(sc) ? sc : [sc, sc, sc]))))));
    let lo = [Infinity, Infinity, Infinity], hi = [-Infinity, -Infinity, -Infinity];
    for (let i = 0; i < pos.length; i += 3) { const w = apply(local, [pos[i], pos[i + 1], pos[i + 2]]); for (let k = 0; k < 3; k++) { lo[k] = Math.min(lo[k], w[k]); hi[k] = Math.max(hi[k], w[k]); } }
    return { p, g: upload(pos), local, lo, hi, color: rgb(p.color), alpha: p.opacity ?? 1, metal: p.metal ?? .55, glow: 0 };
  });
  const byName = Object.fromEntries(parts.map(q => [q.p.name, q]));
  const lo = [0, 1, 2].map(k => Math.min(...parts.map(q => q.lo[k]))), hi = [0, 1, 2].map(k => Math.max(...parts.map(q => q.hi[k])));
  const ctr = lo.map((v, k) => (v + hi[k]) / 2), Rad = Math.max(...hi.map((v, k) => v - lo[k])) || 100;

  /* ---------- lines: ground grid and traced paths ---------- */
  function lineBuf(pts) { const vao = gl.createVertexArray(); gl.bindVertexArray(vao); const b = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, b); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(pts), gl.STATIC_DRAW); const l = gl.getAttribLocation(PL, "p"); gl.enableVertexAttribArray(l); gl.vertexAttribPointer(l, 3, gl.FLOAT, false, 0, 0); gl.bindVertexArray(null); return { vao, count: pts.length / 3 }; }
  const gz = lo[2] - Rad * .08, step = Math.pow(10, Math.floor(Math.log10(Rad / 4))), half = Math.ceil(Rad * 1.6 / step) * step, grid = [];
  for (let s = -half; s <= half + 1e-9; s += step) grid.push(ctr[0] + s, ctr[1] - half, gz, ctr[0] + s, ctr[1] + half, gz, ctr[0] - half, ctr[1] + s, gz, ctr[0] + half, ctr[1] + s, gz);
  const gridBuf = lineBuf(grid);
  const traces = (DATA.traces || []).map(t => {
    const pts = []; let prev = null;
    for (let i = 0; i <= 240; i++) { const M = jointMats(poseAt(i / 240).j), w = t.joint ? apply(M[t.joint], t.point) : t.point; if (prev) pts.push(...prev, ...w); prev = w; }
    return { buf: lineBuf(pts), c: rgb(t.color || "accent") };
  });

  /* ---------- camera ---------- */
  const VIEWS = { orbit: [-55, 28], top: [-90, 89.5], side: [-90, 4], front: [0, 4] };
  let yaw = VIEWS[DATA.view || "orbit"][0], pitch = VIEWS[DATA.view || "orbit"][1], dist = Rad * 2.3, target = ctr.slice();
  let goal = null;
  const eye = () => { const a = yaw * Math.PI / 180, b = pitch * Math.PI / 180; return [target[0] + dist * Math.cos(b) * Math.cos(a), target[1] + dist * Math.cos(b) * Math.sin(a), target[2] + dist * Math.sin(b)]; };
  let drag = null;
  canvas.addEventListener("pointerdown", e => { drag = { x: e.clientX, y: e.clientY, pan: e.button === 2 || e.shiftKey }; canvas.setPointerCapture(e.pointerId); goal = null; });
  canvas.addEventListener("pointermove", e => {
    if (!drag) return; const dx = e.clientX - drag.x, dy = e.clientY - drag.y; drag.x = e.clientX; drag.y = e.clientY;
    if (drag.pan) { const a = yaw * Math.PI / 180, k = dist / 600; target[0] += (Math.sin(a) * dx) * k; target[1] += (-Math.cos(a) * dx) * k; target[2] += dy * k; }
    else { yaw -= dx * .4; pitch = Math.max(-89.5, Math.min(89.5, pitch + dy * .4)); }
    draw();
  });
  canvas.addEventListener("pointerup", () => drag = null);
  canvas.addEventListener("contextmenu", e => e.preventDefault());
  canvas.addEventListener("wheel", e => { e.preventDefault(); dist = Math.max(Rad * .15, Math.min(Rad * 12, dist * Math.exp(e.deltaY * .0012))); draw(); }, { passive: false });
  document.querySelectorAll("#views button").forEach(b => { b.classList.toggle("on", b.dataset.v === (DATA.view || "orbit")); b.onclick = () => { document.querySelectorAll("#views button").forEach(x => x.classList.toggle("on", x === b)); const v = VIEWS[b.dataset.v]; goal = { yaw: v[0], pitch: v[1], dist: Rad * 2.3, target: ctr.slice() }; tick(); }; });
  let xray = false;
  document.getElementById("xray").onclick = () => { xray = !xray; draw(); };
  document.getElementById("fsbtn").onclick = () => { document.fullscreenElement ? document.exitFullscreen() : view.requestFullscreen(); };
  window.__focus = it => {
    parts.forEach(q => q.glow = 0);
    if (!it) { goal = { yaw, pitch, dist: Rad * 2.3, target: ctr.slice() }; tick(); return; }
    const sel = (it.parts || []).map(n => byName[n]).filter(Boolean); sel.forEach(q => q.glow = 1);
    const M = jointMats(pose);
    const pts = sel.map(q => { const c = q.lo.map((v, k) => (v + q.hi[k]) / 2); return q.p.joint ? apply(M[q.p.joint], c) : c; });
    const t = it.focus || (pts.length ? [0, 1, 2].map(k => pts.reduce((s, p) => s + p[k], 0) / pts.length) : ctr);
    const ext = sel.length ? Math.max(...sel.map(q => Math.max(...q.hi.map((v, k) => v - q.lo[k])))) : Rad;
    goal = { yaw, pitch, dist: it.distance || Math.max(Rad * .3, ext * 2.6), target: t.slice() }; tick();
  };
  let pose = {};
  window.__pose = j => { pose = j; draw(); };

  /* ---------- draw ---------- */
  let queued = false;
  function draw() { if (!queued) { queued = true; requestAnimationFrame(render); } }
  function tick() { draw(); }
  function render() {
    queued = false;
    if (goal) {
      const k = .16; yaw += (goal.yaw - yaw) * k; pitch += (goal.pitch - pitch) * k; dist += (goal.dist - dist) * k; for (let i = 0; i < 3; i++) target[i] += (goal.target[i] - target[i]) * k;
      if (Math.abs(goal.yaw - yaw) + Math.abs(goal.pitch - pitch) + Math.abs(goal.dist - dist) / Rad < .02) goal = null; else draw();
    }
    const w = view.clientWidth, h = view.clientHeight, dpr = Math.min(2, devicePixelRatio || 1);
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) { canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr); }
    gl.viewport(0, 0, canvas.width, canvas.height); gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    const E = eye(), up = Math.abs(pitch) > 89 ? [Math.cos(yaw * Math.PI / 180) * -1, -Math.sin(yaw * Math.PI / 180), 0] : [0, 0, 1];
    const VP = mul(persp(35 * Math.PI / 180, w / Math.max(1, h), dist / 200, dist * 20), lookAt(E, target, up));
    gl.enable(gl.DEPTH_TEST); gl.disable(gl.CULL_FACE);
    gl.useProgram(PL); gl.uniformMatrix4fv(UL.VP, false, VP);
    gl.enable(gl.BLEND); gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
    gl.uniform4f(UL.C, .18, .25, .38, .7); gl.bindVertexArray(gridBuf.vao); gl.drawArrays(gl.LINES, 0, gridBuf.count);
    traces.forEach(t => { gl.uniform4f(UL.C, ...t.c, .8); gl.bindVertexArray(t.buf.vao); gl.drawArrays(gl.LINES, 0, t.buf.count); });
    gl.useProgram(P); gl.uniformMatrix4fv(U.VP, false, VP); gl.uniform3f(U.Eye, ...E);
    const M = jointMats(pose);
    const pass = (transparent) => parts.forEach(q => {
      const a = xray ? Math.min(q.alpha, .3) : q.alpha; if ((a < 1) !== transparent) return;
      const m = q.p.joint ? mul(M[q.p.joint], q.local) : q.local;
      gl.uniformMatrix4fv(U.M, false, m); gl.uniformMatrix3fv(U.N, false, normalMat(m));
      gl.uniform3f(U.C, ...q.color); gl.uniform3f(U.E, q.glow * .05, q.glow * .30, q.glow * .27); gl.uniform1f(U.A, a); gl.uniform1f(U.Metal, q.metal);
      gl.bindVertexArray(q.g.vao); gl.drawArrays(gl.TRIANGLES, 0, q.g.count);
    });
    gl.depthMask(true); pass(false); gl.depthMask(false); pass(true); gl.depthMask(true);
  }
  new ResizeObserver(draw).observe(view);
  window.__viewer = { jointMats, apply, parts: byName };
  document.getElementById("ready").textContent = "Ready";
  updateUI(); draw();
})();
