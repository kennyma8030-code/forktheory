// The snow itself, drawn on the graphics card. Where a flake is follows from
// its own four random numbers and the time alone, so the card works out every
// one of them and a frame costs the page a few calls, however many fall.
import { LEVELS, flakesFor, frameWatch } from "../../lib/snow";

// What makes it read as snow and not as dots: most flakes are far off, small
// and slow, and the few near ones are large, fast and out of focus; all are
// carried by one wind that rises and drops, and by eddies that take hold of
// neighbours together; and each flutters and tumbles at a pace of its own.
const VERTEX = `
attribute vec4 r;
uniform vec2 size;
uniform float t, sharp;
varying vec4 look;   // softness, strength, cosine and sine of its turn
varying vec4 shape;  // its own two numbers, how edge-on it is, how round
varying float wide;  // half its sprite, in halves of the flake
void main() {
  float z = pow(r.x, 2.1);
  float near = mix(.14, 1., z);
  float own = fract(r.x * 91.7 + r.w * 13.1);
  float ph = 6.2832 * own;
  float d = mix(2., 8., z) * mix(.8, 1.25, r.y) + 15. * smoothstep(.84, 1., z);

  vec2 room = size + 80.;
  float fall = mix(17., 98., z) * mix(.82, 1.2, r.y);
  float y = fract(r.z + fall * t / room.y) * room.y;
  float wind = 11. * t + 96. * sin(.11 * t) + 44. * sin(.27 * t + 1.3) + 17. * sin(.63 * t + .4);
  float x = r.w * room.x + near * wind;
  x += near * (24. * sin(y * .0062 + x * .0021 + .43 * t) + 11. * sin(y * .015 - x * .004 + .9 * t));
  float pace = mix(.7, 1.7, own), sway = mix(1.5, 10., z);
  x += sway * (sin(pace * t + ph) + .38 * sin(2.3 * pace * t + 3. * ph));
  y += sway * .34 * cos(2. * pace * t + ph);
  x = mod(x, room.x);

  gl_Position = vec4((x - 40.) / size.x * 2. - 1., 1. - (y - 40.) / size.y * 2., 0., 1.);
  // A far one is less than a few pixels: drawn on enough of them to be round.
  gl_PointSize = max(d * sharp * 1.5, 5.);
  wide = gl_PointSize / (d * sharp);

  float turn = ph + t * mix(-.9, .9, r.y);
  float blur = smoothstep(.66, 1., z);
  float soft = max(mix(.4, .95, blur), 2. / (d * sharp));
  float strength = mix(.42, .95, smoothstep(0., .35, z)) * mix(1., .3, blur);
  look = vec4(soft, strength, cos(turn), sin(turn));
  shape = vec4(own, r.y, mix(.74, 1., abs(cos(pace * 1.3 * t + ph))), max(smoothstep(6., 3.5, d), blur));
}`;

// A flake up close is a clump of crystals: three rounds melted together, soft
// at the edge and lit from above. Far off, or out of focus, it is only round.
// By day some catch the light, which shows over water and parks, and the rest
// are seen by the grey of their shaded side, which shows on paler ground.
const FRAGMENT = `
precision mediump float;
uniform float day, gain;
varying vec4 look;
varying vec4 shape;
varying float wide;
float melt(float a, float b) {
  float h = max(.34 - abs(a - b), 0.) / .34;
  return min(a, b) - h * h * .085;
}
void main() {
  vec2 q = (gl_PointCoord * 2. - 1.) * wide;
  vec2 p = mat2(look.z, -look.w, look.w, look.z) * q;
  p.y /= shape.z;
  float a = shape.x * 6.2832, b = a + 2. + shape.y * 1.6;
  float round1 = length(p) - .62;
  float clump = melt(melt(length(p) - .5, length(p - .5 * vec2(cos(a), sin(a))) - .34), length(p - .46 * vec2(cos(b), sin(b))) - .3);
  float edge = mix(clump, round1, shape.w);
  float body = smoothstep(look.x * .6, -look.x * .6, edge);
  body *= smoothstep(wide, wide * .86, length(q));
  float light = clamp(.72 - q.y * .32, 0., 1.);
  vec3 night = mix(vec3(.76, .81, .90), vec3(1., .996, .988), light);
  vec3 noon = mix(mix(vec3(.55, .62, .73), vec3(.70, .76, .84), light), vec3(1.), step(.5, fract(shape.x * 7.3)));
  float seen = body * look.y * gain;
  gl_FragColor = vec4(mix(night, noon, day) * seen, seen);
}`;

export interface Fall {
  /** Whether the page is in its day palette. */
  day: (on: boolean) => void;
  stop: () => void;
}

/** Starts snow on `canvas`, or gives null where the browser cannot draw it. */
export function startFall(canvas: HTMLCanvasElement, day: boolean): Fall | null {
  const gl = canvas.getContext("webgl", { alpha: true, antialias: false, depth: false, stencil: false, powerPreference: "low-power", failIfMajorPerformanceCaveat: true });
  if (!gl) return null;
  const program = gl.createProgram();
  for (const [kind, source] of [[gl.VERTEX_SHADER, VERTEX], [gl.FRAGMENT_SHADER, FRAGMENT]] as const) {
    const shader = gl.createShader(kind);
    if (!program || !shader) return null;
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    gl.attachShader(program, shader);
  }
  if (!program) return null;
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) return null;
  gl.useProgram(program);
  const at = (name: string) => gl.getUniformLocation(program, name);
  const uniform = { size: at("size"), t: at("t"), sharp: at("sharp"), day: at("day"), gain: at("gain") };
  gl.enable(gl.BLEND);
  gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
  gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
  const r = gl.getAttribLocation(program, "r");
  gl.enableVertexAttribArray(r);
  gl.vertexAttribPointer(r, 4, gl.FLOAT, false, 0, 0);
  // As many as any window gets, once: a thinner fall draws fewer of them.
  const every = flakesFor(1e4, 1e4);
  gl.bufferData(gl.ARRAY_BUFFER, Float32Array.from({ length: every * 4 }, () => Math.random()), gl.STATIC_DRAW);

  const paint = (on: boolean) => {
    gl.uniform1f(uniform.day, on ? 1 : 0);
    gl.uniform1f(uniform.gain, on ? 0.75 : 0.85);
  };
  paint(day);

  let level = 0;
  let flakes = 0;
  const fit = () => {
    if (level >= LEVELS.length) return;
    const { innerWidth: w, innerHeight: h } = window;
    const sharp = Math.min(window.devicePixelRatio || 1, LEVELS[level].sharp);
    canvas.width = Math.round(w * sharp);
    canvas.height = Math.round(h * sharp);
    gl.viewport(0, 0, canvas.width, canvas.height);
    gl.uniform2f(uniform.size, w, h);
    gl.uniform1f(uniform.sharp, sharp);
    flakes = Math.round(flakesFor(w, h) * LEVELS[level].share);
  };
  fit();

  const heavy = frameWatch();
  let raf = 0;
  let last = 0;
  let ended = false;
  // Into the fall already: at nought every wind is at its start.
  let t = 40 + Math.random() * 400;
  const frame = (now: number) => {
    raf = requestAnimationFrame(frame);
    const gap = now - last;
    // A fast screen is not drawn to faster than sixty times a second.
    if (gap < 15) return;
    if (last && heavy(gap)) {
      // Too much for this machine even at its thinnest: it stops snowing.
      if (++level === LEVELS.length) return end();
      fit();
    }
    last = now;
    t += Math.min(gap, 50) / 1000;
    gl.uniform1f(uniform.t, t);
    gl.clear(gl.COLOR_BUFFER_BIT);
    gl.drawArrays(gl.POINTS, 0, flakes);
  };
  const end = () => {
    cancelAnimationFrame(raf);
    ended = true;
    canvas.style.display = "none";
  };
  const run = () => {
    cancelAnimationFrame(raf);
    if (ended) return;
    last = 0;
    if (!document.hidden) raf = requestAnimationFrame(frame);
  };
  // The card can be taken away (a driver starting again): the snow just ends.
  window.addEventListener("resize", fit);
  document.addEventListener("visibilitychange", run);
  canvas.addEventListener("webglcontextlost", end);
  run();
  return {
    day: paint,
    stop: () => {
      cancelAnimationFrame(raf);
      window.removeEventListener("resize", fit);
      document.removeEventListener("visibilitychange", run);
      canvas.removeEventListener("webglcontextlost", end);
      gl.getExtension("WEBGL_lose_context")?.loseContext();
    },
  };
}
