// Real sheets of paper on a desk, drawn with WebGL: they bend, take the light and cast soft shadows. Only a picture.
// .scene acts out the work (its class says which). Without a graphics card for it, the simpler scene in style.css stays.
"use strict";
(() => {
const still = matchMedia("(prefers-reduced-motion: reduce)");
const W = 768, H = 994, TALL = H / W;

// ------------------------------------------------------------------ what is printed: ink, and a mask (red: marked words, green: ticks, blue: the seal)
const sheet = (kind) => {
  const make = () => Object.assign(document.createElement("canvas"), {width: W, height: H}).getContext("2d");
  const ink = make(), mask = make();
  let seed = kind === "ad" ? 7 : 3;
  const some = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  ink.fillStyle = "white"; ink.fillRect(0, 0, W, H);
  mask.fillStyle = "black"; mask.fillRect(0, 0, W, H);
  const words = (x, y, end, size, shade, marks = []) => {
    ink.fillStyle = `rgba(0, 0, 0, ${shade})`;
    for (let n = 0; x < end - 14; n++) {
      const w = Math.min(size * (1.6 + some() * 5), end - x);
      ink.beginPath(); ink.roundRect(x, y, w, size * .62, size * .2); ink.fill();
      if (marks.includes(n)) { mask.fillStyle = "rgb(255, 0, 0)"; mask.beginPath(); mask.roundRect(x - 6, y - 7, w + 12, size * .62 + 14, 4); mask.fill(); }
      x += w + size * .6;
    }
  };
  const title = (text, x, y, size, weight = 650, align = "left") => {
    ink.fillStyle = "rgba(0, 0, 0, .88)"; ink.textAlign = align; ink.font = `${weight} ${size}px Inter, "Segoe UI", sans-serif`; ink.fillText(text, x, y);
  };
  const tick = (x, y) => {
    mask.strokeStyle = "rgb(0, 255, 0)"; mask.lineWidth = 9; mask.lineCap = mask.lineJoin = "round";
    mask.beginPath(); mask.moveTo(x, y); mask.lineTo(x + 11, y + 12); mask.lineTo(x + 32, y - 14); mask.stroke();
  };
  if (kind === "ad") {
    ink.fillStyle = "rgba(0, 0, 0, .85)"; ink.beginPath(); ink.roundRect(70, 70, 74, 74, 18); ink.fill();
    title("Job posting", 168, 104, 38); words(168, 124, 470, 17, .4);
    let y = 212;
    for (const [head, rows] of [["About the role", 5], ["What you will do", 7], ["What we ask for", 7]]) {
      title(head, 70, y, 25); y += 26;
      for (let r = 0; r < rows; r++, y += 31) words(70, y, r === rows - 1 ? 380 : 640 + some() * 58, 17, .42, r % 3 === 1 ? [1, 4] : []);
      y += 42;
    }
  } else if (kind === "cv") {
    title("Your Name", W / 2, 112, 52, 700, "center"); words(200, 134, 570, 15, .4);
    let y = 204;
    for (const [head, jobs] of [["SKILLS", 0], ["EXPERIENCE", 2], ["PROJECTS", 1], ["EDUCATION", 0]]) {
      title(head, 70, y, 21, 700);
      ink.fillStyle = "rgba(0, 0, 0, .55)"; ink.fillRect(70, y + 9, W - 140, 2); y += 28;
      if (!jobs) { for (let r = 0; r < (head === "SKILLS" ? 3 : 2); r++, y += 27) words(70, y, 560 + some() * 130, 15, .5, head === "SKILLS" ? [2, 5] : []); if (head === "SKILLS") tick(30, y - 45); }
      for (let j = 0; j < jobs; j++) {
        words(70, y, 330, 17, .8); words(590, y, 698, 14, .45); y += 30;
        for (let r = 0; r < 4; r++, y += 26) {
          ink.fillStyle = "rgba(0, 0, 0, .6)"; ink.beginPath(); ink.arc(82, y + 5, 3.4, 0, 7); ink.fill();
          words(98, y, 560 + some() * 138, 15, .42, r === 1 ? [2] : []);
        }
        tick(30, y - 62); y += 14;
      }
      y += 26;
    }
    mask.save(); mask.translate(620, 880); mask.rotate(-.2); mask.strokeStyle = mask.fillStyle = "rgb(0, 0, 255)";
    mask.lineWidth = 7; mask.beginPath(); mask.arc(0, 0, 62, 0, 7); mask.stroke(); mask.lineWidth = 2.5; mask.beginPath(); mask.arc(0, 0, 51, 0, 7); mask.stroke();
    mask.lineWidth = 11; mask.lineCap = mask.lineJoin = "round"; mask.beginPath(); mask.moveTo(-23, 2); mask.lineTo(-6, 20); mask.lineTo(26, -18); mask.stroke(); mask.restore();
  } else {
    let y = 90;
    for (let r = 0; r < 26; r++, y += 31) if (r % 7 !== 6) words(70, y, 560 + some() * 138, 15, .38);
  }
  return [ink.canvas, mask.canvas];
};

// ------------------------------------------------------------------ the shaders
const BEND = `
uniform mat4 place; uniform float curl, wave;
vec3 bend(vec2 p) {                               // a corner that lifts, and the slow swell of a sheet that does not lie flat
  float d = max(0., dot(p - vec2(.02, -.1), normalize(vec2(1., -.9))));
  float e = max(0., dot(p - vec2(.1, .22), normalize(vec2(-1., 1.1))));
  return vec3(p - normalize(vec2(1., -.9)) * d * d * curl * .35, curl * d * d * .95 + curl * e * e * .3 + .012 * sin(p.y * 4.2 + wave) + .008 * sin(p.x * 5. - wave * .7));
}`;
const SHEET_V = `#version 300 es
precision highp float; in vec2 at; uniform mat4 eye, sun; out vec2 uv; out vec3 world, up; out vec4 lit;${BEND}
void main() {
  vec3 p = bend(at), a = bend(at + vec2(.01, 0.)) - p, b = bend(at + vec2(0., .01)) - p;
  up = mat3(place) * normalize(cross(a, b)); vec4 w = place * vec4(p, 1.); world = w.xyz; lit = sun * w; uv = vec2(at.x + .5, .5 - at.y / ${TALL.toFixed(5)}); gl_Position = eye * w;
}`;
const SHADE = `
uniform highp sampler2DShadow dark; uniform float grain;
float hash(vec2 p) { return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453); }
float light(vec4 l, float slack, float wide) {    // 1 in the light, 0 in the shadow, with a soft edge
  vec3 q = l.xyz / l.w * .5 + .5; float sum = 0., turn = hash(gl_FragCoord.xy) * 6.283;
  if (any(greaterThan(abs(q - .5), vec3(.5)))) return 1.;
  for (int i = 0; i < 28; i++) { float r = sqrt((float(i) + .5) / 28.) * wide, t = float(i) * 2.39996 + turn; sum += texture(dark, vec3(q.xy + vec2(cos(t), sin(t)) * r, q.z - slack)); }
  return sum / 28.;
}`;
const SHEET_F = `#version 300 es
precision highp float; in vec2 uv; in vec3 world, up; in vec4 lit; out vec4 color;
uniform sampler2D ink, mask; uniform vec3 paper, accent, good, from, lamp; uniform float show, scan, written, marks, ticks, seal, key;${SHADE}
void main() {
  vec3 n = normalize(up), v = normalize(from - world); bool back = dot(n, v) < 0.; if (back) n = -n;
  float fibre = hash(floor(uv * 520.)) * .5 + hash(floor(uv * 190.)) * .5; n = normalize(n + (vec3(hash(floor(uv * 300.)), hash(floor(uv * 300. + 9.)), .5) - .5) * .018);
  vec3 c = paper * (.99 + fibre * .014);
  vec3 m = texture(mask, uv).rgb; float print = texture(ink, uv).r;
  if (!back) {
    float here = smoothstep(written + .004, written - .012, uv.y);
    c = mix(c, c * mix(vec3(1.), accent, .34), m.r * marks * here);
    c *= mix(1., print, here * .93);
    c = mix(c, good, m.g * ticks * smoothstep(scan + .01, scan - .02, uv.y));
    c = mix(c, accent, m.b * seal * .86);
  } else c *= mix(1., print, .05);
  float face = max(dot(n, lamp), 0.), s = light(lit, .009, .0055);
  vec3 h = normalize(lamp + v); float shine = pow(max(dot(n, h), 0.), 26.) * .07;
  float fill = .53 + .1 * n.y + .04 * n.x;
  c *= fill * vec3(.97, .985, 1.03) + face * s * key * vec3(1.025, 1., .965); c += shine * s;
  if (!back) { float band = uv.y - scan; c += accent * (exp(-band * band * 9000.) * .8 + (band < 0. ? exp(band * 14.) * .2 : 0.)) * step(-.05, scan) * step(scan, 1.05); }
  color = vec4(pow(clamp(c, 0., 1.), vec3(.97)), 1.) * show;
}`;
const DESK_V = `#version 300 es
precision highp float; in vec2 at; uniform mat4 eye, sun; out vec4 lit; out vec2 p;
void main() { p = at * 9.; vec4 w = vec4(p, 0., 1.); lit = sun * w; gl_Position = eye * w; }`;
const DESK_F = `#version 300 es
precision highp float; in vec4 lit; in vec2 p; out vec4 color; uniform float depth, pool; uniform vec2 size;${SHADE}
void main() {
  float near = 1. - light(lit, .001, .007), far = 1. - light(lit, .001, .03), fade = smoothstep(3.1, 1.2, length(p * vec2(.8, 1.15)));
  vec2 side = min(gl_FragCoord.xy, size - gl_FragCoord.xy) / size; fade *= smoothstep(0., .13, side.x) * smoothstep(0., .13, side.y);     // no edge of the picture shows
  float a = (near * .45 + far * .55) * depth * fade, glow = pool * exp(-dot(p, p) * .42) * (1. - a) * smoothstep(0., .4, side.x) * smoothstep(0., .4, side.y) + (hash(gl_FragCoord.xy) - .5) * .004 * step(.001, pool) * fade;
  color = vec4(vec3(max(glow, 0.)), clamp(a + glow, 0., 1.));
}`;
const DARK_V = `#version 300 es
precision highp float; in vec2 at; uniform mat4 sun;${BEND}
void main() { gl_Position = sun * place * vec4(bend(at), 1.); }`;
const DARK_F = `#version 300 es
precision lowp float; void main() {}`;

// ------------------------------------------------------------------ matrices, column by column
const times = (a, b) => { const o = new Float32Array(16); for (let c = 0; c < 4; c++) for (let r = 0; r < 4; r++) for (let k = 0; k < 4; k++) o[c * 4 + r] += a[k * 4 + r] * b[c * 4 + k]; return o; };
const unit = v => { const l = Math.hypot(...v); return v.map(x => x / l); };
const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const look = (e, t) => {
  const z = unit(e.map((x, i) => x - t[i])), x = unit(cross([0, 1, 0], z)), y = cross(z, x), d = a => -(a[0] * e[0] + a[1] * e[1] + a[2] * e[2]);
  return [x[0], y[0], z[0], 0, x[1], y[1], z[1], 0, x[2], y[2], z[2], 0, d(x), d(y), d(z), 1];
};
const lens = (fov, wide, n, f) => { const s = 1 / Math.tan(fov / 2); return [s / wide, 0, 0, 0, 0, s, 0, 0, 0, 0, (f + n) / (n - f), -1, 0, 0, 2 * f * n / (n - f), 0]; };
const box = (s, n, f) => [1 / s, 0, 0, 0, 0, 1 / s, 0, 0, 0, 0, -2 / (f - n), 0, 0, 0, -(f + n) / (f - n), 1];
const put = ({x, y, z, spin, tip, lean, size}) => {
  const [a, b, c] = [spin, tip, lean].map(Math.cos), [d, e, f] = [spin, tip, lean].map(Math.sin);
  return new Float32Array([(a * c - d * e * f) * size, (d * c + a * e * f) * size, -b * f * size, 0, -d * b * size, a * b * size, e * size, 0, a * f + d * e * c, d * f - a * e * c, b * c, 0, x, y, z, 1]);
};

// ------------------------------------------------------------------ where the sheets are in each kind of work: the posting, the resume, two more pages
const at = (x, y, z, spin, curl, show = 1, tip = 0, lean = 0) => ({x, y, z, spin, curl, show, tip, lean, size: 1.18});
const away = [at(-.1, .02, .03, .12, .1, 0), at(.1, 0, .015, -.1, .1, 0)];
const POSES = {
  read: [at(-.5, 0, .34, .06, .3, 1, .1), at(.85, .06, .03, -.12, .3), ...away],
  match: [at(-.76, 0, .1, .07, .34), at(.76, 0, .1, -.07, .4), ...away],
  write: [at(-.74, .08, .03, .13, .3), at(.46, 0, .3, -.05, .42, 1, .1), ...away],
  check: [at(-.72, .1, .02, .16, .3), at(.44, 0, .4, -.02, .26, 1, .14), ...away],
  build: [at(-1.7, .1, .02, .4, .3, 0), at(0, 0, .3, -.03, .4), at(-.1, .04, .1, .05, .2), at(.12, .02, .02, -.09, .16)],
  save: [at(-1.7, .1, .02, .4, .3, 0), at(0, 0, .12, -.03, .5), at(-.02, .01, .06, .02, .2), at(.03, .01, .02, -.04, .16)]};
const ease = t => t < 0 ? 0 : t > 1 ? 1 : t * t * (3 - 2 * t);

function start(canvas, looks) {
  const gl = canvas.getContext("webgl2", {alpha: true, antialias: true, premultipliedAlpha: true, powerPreference: "low-power", failIfMajorPerformanceCaveat: true});
  if (!gl) return false;
  const program = (v, f) => {
    const p = gl.createProgram();
    for (const [kind, code] of [[gl.VERTEX_SHADER, v], [gl.FRAGMENT_SHADER, f]]) { const s = gl.createShader(kind); gl.shaderSource(s, code); gl.compileShader(s); gl.attachShader(p, s); }
    gl.bindAttribLocation(p, 0, "at"); gl.linkProgram(p);
    if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error([gl.getProgramInfoLog(p), ...gl.getAttachedShaders(p).map(s => gl.getShaderInfoLog(s))].join(" "));
    const u = {}; for (let i = gl.getProgramParameter(p, gl.ACTIVE_UNIFORMS); i--;) { const {name} = gl.getActiveUniform(p, i); u[name] = gl.getUniformLocation(p, name); }
    return {p, u};
  };
  const paper = program(SHEET_V, SHEET_F), desk = program(DESK_V, DESK_F), dark = program(DARK_V, DARK_F);
  const mesh = (nx, ny, wide, tall) => {
    const points = [], order = [];
    for (let j = 0; j <= ny; j++) for (let i = 0; i <= nx; i++) points.push((i / nx - .5) * wide, (j / ny - .5) * tall);
    for (let j = 0; j < ny; j++) for (let i = 0; i < nx; i++) { const a = j * (nx + 1) + i, b = a + nx + 1; order.push(a, a + 1, b, b, a + 1, b + 1); }
    const vao = gl.createVertexArray(); gl.bindVertexArray(vao);
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer()); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(points), gl.STATIC_DRAW);
    gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
    gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, gl.createBuffer()); gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, new Uint16Array(order), gl.STATIC_DRAW);
    return {vao, count: order.length};
  };
  const leaf = mesh(28, 36, 1, TALL), floor = mesh(1, 1, 1, 1);
  const fine = gl.getExtension("EXT_texture_filter_anisotropic");
  const texture = picture => {
    const t = gl.createTexture(); gl.bindTexture(gl.TEXTURE_2D, t); gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, picture); gl.generateMipmap(gl.TEXTURE_2D);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    if (fine) gl.texParameterf(gl.TEXTURE_2D, fine.TEXTURE_MAX_ANISOTROPY_EXT, 8);
    return t;
  };
  const prints = ["ad", "cv", "more", "more"].map((k, i, all) => all.indexOf(k) === i ? sheet(k).map(texture) : null); prints[3] = prints[2];
  const SIZE = 1024, map = gl.createTexture(), frame = gl.createFramebuffer();
  gl.bindTexture(gl.TEXTURE_2D, map); gl.texStorage2D(gl.TEXTURE_2D, 1, gl.DEPTH_COMPONENT24, SIZE, SIZE);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_COMPARE_MODE, gl.COMPARE_REF_TO_TEXTURE); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
  gl.bindFramebuffer(gl.FRAMEBUFFER, frame); gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.DEPTH_ATTACHMENT, gl.TEXTURE_2D, map, 0); gl.drawBuffers([gl.NONE]);

  const lamp = unit([-.62, .72, 1.25]), sun = times(box(2.5, 1, 9), look(lamp.map(x => x * 5), [0, 0, 0]));
  const tone = () => {                              // the page's own colors, also while a theme change fades them
    const s = getComputedStyle(root), of = n => (s.getPropertyValue(n).match(/[\d.]+/g) || [0, 0, 0]).slice(0, 3).map(x => x / 255), bg = of("--bg");
    return {paper: of("--paper"), accent: of("--mark"), good: of("--tick"), night: bg[0] + bg[1] + bg[2] < 1};
  };
  let colors = tone(), now = looks(), since = 0, last = 0, asked = 0, seen = true, mouse = [0, 0], eyeAt = [0, 0];
  const here = POSES[now].map((p, i) => still.matches ? {...p} : {...p, x: p.x * 1.5, y: p.y - .5, z: p.z + 1.1 + i * .25, spin: p.spin * 2.4, curl: p.curl + .5, show: 0}), speed = here.map(() => ({}));
  const draw = time => {
    const t = time / 1000, dt = Math.min(.034, last ? t - last : .016), calm = still.matches, wanted = looks(); last = t;
    if (!since) since = t;
    if (wanted !== now) { now = wanted; since = t; }
    const age = t - since, goal = POSES[now].map(p => ({...p})), beat = age % 3.2 / 3.2;
    let scan = -1, written = 2, marks = .55, ticks = 0, seal = 0;
    if (calm) { ticks = now === "check" ? 1 : 0; seal = now === "save" ? 1 : 0; scan = now === "check" ? 1.2 : -1; }
    else {
      if (now === "read" || now === "check") scan = -.12 + ease(beat * 1.12) * 1.26;
      if (now === "read") marks = 0;
      if (now === "check") { ticks = 1; marks = .3; }
      if (now === "match") marks = .5 + .5 * Math.sin(age * 2.4);
      if (now === "write") { const w = age % 6.5 / 6.5; written = w > .93 ? 1.1 : w * 1.16; marks = .7; }
      if (now === "build") { const lift = Math.sin(age * 2.1) * .5 + .5; goal[1].z += lift * .28; goal[2].x -= lift * .42; goal[2].z += lift * .1; goal[3].x += lift * .46; }
      if (now === "save") { seal = ease((age - .5) * 3.4); goal[1].z -= age > .45 && age < .7 ? .1 : 0; }
      goal.forEach((p, i) => { p.z += i < 2 ? .02 + .022 * Math.sin(t * 1.1 + i * 1.7) : 0; p.curl += .05 * Math.sin(t * .8 + i * 2.1); });
    }
    here.forEach((p, i) => { for (const k in goal[i]) {   // a spring for every number: it starts softly, passes its place a little and settles
      if (calm) { p[k] = goal[i][k]; continue; }
      const stiff = k === "show" ? 60 : 34 - i * 5, v = speed[i][k] = (speed[i][k] || 0) + ((goal[i][k] - p[k]) * stiff - (speed[i][k] || 0) * 2 * Math.sqrt(stiff) * .82) * dt; p[k] += v * dt; } });
    here.forEach(p => { p.z = Math.max(p.z, .012); p.show = Math.min(1, Math.max(0, p.show)); });
    eyeAt = eyeAt.map((x, i) => x + (mouse[i] - x) * Math.min(1, dt * 4));

    const ratio = Math.min(devicePixelRatio, 2), w = Math.round(canvas.clientWidth * ratio), h = Math.round(canvas.clientHeight * ratio);
    if (!w || !h) return;
    if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
    const wide = w / h, close = .84, from = [eyeAt[0] * .75, -2.7 - eyeAt[1] * .4, 4.5].map(x => x * close * Math.max(.92, 1.72 / wide)), eye = times(lens(.42, wide, .5, 30), look(from, [0, -.04, .05])), seenNow = here.map((p, i) => i).filter(i => here[i].show > .01).sort((a, b) => here[a].z - here[b].z);
    const places = here.map(put);
    const leafIn = (u, i) => { gl.uniformMatrix4fv(u.place, false, places[i]); gl.uniform1f(u.curl, here[i].curl); gl.uniform1f(u.wave, calm ? i : t * .9 + i * 2); gl.drawElements(gl.TRIANGLES, leaf.count, gl.UNSIGNED_SHORT, 0); };
    gl.enable(gl.DEPTH_TEST); gl.depthMask(true); gl.disable(gl.BLEND);
    gl.bindFramebuffer(gl.FRAMEBUFFER, frame); gl.viewport(0, 0, SIZE, SIZE); gl.clear(gl.DEPTH_BUFFER_BIT);
    gl.useProgram(dark.p); gl.uniformMatrix4fv(dark.u.sun, false, sun); gl.bindVertexArray(leaf.vao);
    for (const i of seenNow) if (here[i].show > .5) leafIn(dark.u, i);
    gl.bindFramebuffer(gl.FRAMEBUFFER, null); gl.viewport(0, 0, w, h); gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
    gl.activeTexture(gl.TEXTURE2); gl.bindTexture(gl.TEXTURE_2D, map);
    gl.useProgram(desk.p); gl.uniformMatrix4fv(desk.u.eye, false, eye); gl.uniformMatrix4fv(desk.u.sun, false, sun); gl.uniform1i(desk.u.dark, 2);
    gl.uniform1f(desk.u.depth, colors.night ? .72 : .34); gl.uniform1f(desk.u.pool, colors.night ? .11 : 0); gl.uniform2f(desk.u.size, w, h);
    gl.depthMask(false); gl.bindVertexArray(floor.vao); gl.drawElements(gl.TRIANGLES, floor.count, gl.UNSIGNED_SHORT, 0); gl.depthMask(true);
    const u = paper.u; gl.useProgram(paper.p); gl.bindVertexArray(leaf.vao);
    gl.uniformMatrix4fv(u.eye, false, eye); gl.uniformMatrix4fv(u.sun, false, sun); gl.uniform1i(u.ink, 0); gl.uniform1i(u.mask, 1); gl.uniform1i(u.dark, 2);
    gl.uniform3fv(u.paper, colors.paper); gl.uniform3fv(u.accent, colors.accent); gl.uniform3fv(u.good, colors.good); gl.uniform3fv(u.from, from); gl.uniform3fv(u.lamp, lamp); gl.uniform1f(u.key, colors.night ? .44 : .6);
    for (const i of seenNow) {
      const mine = now === "read" ? i === 0 : i === 1;      // the sheet that is worked on
      gl.uniform1f(u.show, here[i].show); gl.uniform1f(u.scan, mine ? scan : -1); gl.uniform1f(u.written, mine ? written : 2); gl.uniform1f(u.marks, i < 2 ? marks : 0);
      gl.uniform1f(u.ticks, mine ? ticks : 0); gl.uniform1f(u.seal, i === 1 ? seal : 0);
      prints[i].forEach((p, k) => { gl.activeTexture(gl.TEXTURE0 + k); gl.bindTexture(gl.TEXTURE_2D, p); });
      leafIn(u, i);
    }
  };
  // It goes on while it is in view.
  const next = time => { asked = 0; draw(time); if (seen && !document.hidden && !still.matches ) ask(); else last = 0; };
  const ask = () => { asked ||= requestAnimationFrame(next); };
  const wake = () => ask();
  new IntersectionObserver(([e]) => { seen = e.isIntersecting; if (seen) wake(); }).observe(canvas);
  new ResizeObserver(() => wake()).observe(canvas);
  new MutationObserver(() => { wake(); }).observe(canvas.closest(".scene") || canvas, {attributes: true, attributeFilter: ["class"]});
  const recolor = () => { for (const ms of [0, 60, 120, 180, 260, 360]) setTimeout(() => { colors = tone(); wake(); }, ms); };
  new MutationObserver(recolor).observe(root, {attributes: true, attributeFilter: ["data-theme"]});
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", recolor);
  document.addEventListener("visibilitychange", () => wake());
  still.addEventListener("change", () => wake());
  addEventListener("pointermove", e => { if (e.pointerType === "mouse" && !still.matches) { mouse = [e.clientX / innerWidth * 2 - 1, e.clientY / innerHeight * 2 - 1]; if (seen) wake(); } }, {passive: true});
  canvas.addEventListener("webglcontextlost", () => canvas.closest(".scene")?.classList.remove("real") ?? canvas.remove());
  wake();
  return true;
}

// The first frame waits for the page and its font, never the other way round.
addEventListener("load", () => document.fonts.ready.then(() => {
  for (const place of document.querySelectorAll(".scene")) {
    const canvas = document.createElement("canvas");
    canvas.className = "real-paper"; place.append(canvas); place.classList.add("real");
    try {
      if (!start(canvas, () => Object.keys(POSES).find(k => place.classList.contains(k)) || "match")) throw new Error("no graphics card for WebGL 2");
      canvas.classList.add("ready");
    } catch (e) { console.info("The simpler picture is shown:", e.message); canvas.remove(); place.classList.remove("real"); }
  }
}));
})();
