import { useEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { cn } from "@/lib/utils";

const vertexShaderGLSL = `
attribute vec2 position;
varying vec2 vUv;
void main() {
  vUv = position * 0.5 + 0.5;
  gl_Position = vec4(position, 0.0, 1.0);
}
`;

const fragmentShaderGLSL = `
precision highp float;
varying vec2 vUv;

uniform vec2  u_resolution;
uniform float u_time;
uniform float u_grain;
uniform vec3  u_colors[4];
uniform vec3  u_bg;

vec3 permute(vec3 x) { return mod(((x*34.0)+1.0)*x, 289.0); }

float snoise(vec2 v){
  const vec4 C = vec4(0.211324865405187, 0.366025403784439,
           -0.577350269189626, 0.024390243902439);
  vec2 i  = floor(v + dot(v, C.yy) );
  vec2 x0 = v -   i + dot(i, C.xx);
  vec2 i1 = (x0.x > x0.y) ? vec2(1.0, 0.0) : vec2(0.0, 1.0);
  vec4 x12 = x0.xyxy + C.xxzz;
  x12.xy -= i1;
  i = mod(i, 289.0);
  vec3 p = permute( permute( i.y + vec3(0.0, i1.y, 1.0 ))
  + i.x + vec3(0.0, i1.x, 1.0 ));
  vec3 m = max(0.5 - vec3(dot(x0,x0), dot(x12.xy,x12.xy),
    dot(x12.zw,x12.zw)), 0.0);
  m = m*m ;
  m = m*m ;
  vec3 x = 2.0 * fract(p * C.www) - 1.0;
  vec3 h = abs(x) - 0.5;
  vec3 ox = floor(x + 0.5);
  vec3 a0 = x - ox;
  m *= 1.79284291400159 - 0.85373472095314 * ( a0*a0 + h*h );
  vec3 g;
  g.x  = a0.x  * x0.x  + h.x  * x0.y;
  g.yz = a0.yz * x12.xz + h.yz * x12.yw;
  return 130.0 * dot(m, g);
}

void main() {
  vec2 uv = vUv;
  float ratio = clamp(u_resolution.x / u_resolution.y, 0.45, 2.4);
  float stretch = sqrt(ratio);
  vec2 p = (uv - 0.5) * vec2(stretch, 1.0 / stretch);
  float t = u_time * 0.12;

  float n1 = snoise(p * 2.2 + vec2(t * 0.23, -t * 0.16));
  float n2 = snoise(p * 3.1 + vec2(-t * 0.18, t * 0.26) + n1 * 0.2);
  float n3 = snoise(p * 4.4 + vec2(t * 0.12, t * 0.17) + n2 * 0.15);

  // Stretch softly warped bands from one edge of the viewport to the other.
  float phase = (uv.x * 0.65 + uv.y) * 9.0 + n1 * 1.6 + t * 0.45;
  float bands = 0.5 + 0.5 * sin(phase);
  float ribbons = smoothstep(0.56, 1.0, bands);

  vec3 col = mix(u_bg, u_colors[0], 0.34 + 0.32 * smoothstep(-0.6, 0.6, n1));
  col = mix(col, u_colors[1], 0.4 * ribbons);
  col = mix(col, u_colors[2], 0.21 * smoothstep(-0.25, 0.55, n2));
  col = mix(col, u_colors[3], 0.24 * smoothstep(-0.4, 0.6, n3));

  float grain = fract(sin(dot(uv, vec2(12.9898, 78.233))) * 43758.5453 + u_time);
  col += (grain - 0.5) * u_grain * 0.1;

  gl_FragColor = vec4(col, 1.0);
}
`;

export interface VelarisProps {
  bg?: string;
  colors?: string[];
  speed?: number;
  grain?: number;
  height?: string;
  className?: string;
  children?: ReactNode;
  motionControl?: HTMLElement | null;
}

const DEFAULT_COLORS = ["#86efac", "#4ade80", "#059669", "#000000"];

function rgb(hex: string): [number, number, number] {
  const digits = hex.replace(/^#/, "");
  const full = digits.length === 3 ? [...digits].map((digit) => digit.repeat(2)).join("") : digits;
  const value = /^[\da-f]{6}$/i.test(full) ? Number.parseInt(full, 16) : 0;
  return [((value >> 16) & 255) / 255, ((value >> 8) & 255) / 255, (value & 255) / 255];
}

function makeProgram(gl: WebGLRenderingContext) {
  const program = gl.createProgram();
  if (!program) return null;

  for (const [type, source] of [
    [gl.VERTEX_SHADER, vertexShaderGLSL],
    [gl.FRAGMENT_SHADER, fragmentShaderGLSL],
  ] as const) {
    const shader = gl.createShader(type);
    if (!shader) {
      gl.deleteProgram(program);
      return null;
    }
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
      gl.deleteShader(shader);
      gl.deleteProgram(program);
      return null;
    }
    gl.attachShader(program, shader);
    gl.deleteShader(shader);
  }

  gl.linkProgram(program);
  if (gl.getProgramParameter(program, gl.LINK_STATUS)) return program;
  gl.deleteProgram(program);
  return null;
}

export default function Velaris({
  bg = "#000000",
  colors = DEFAULT_COLORS,
  speed = 2,
  grain = 0.3,
  height = "100vh",
  className,
  children,
  motionControl,
}: VelarisProps) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const containerRef = useRef<HTMLDivElement>(null);
  const paused = useRef(false);
  const schedule = useRef<() => void>(() => {});
  const [ready, setReady] = useState(false);
  const [reduced, setReduced] = useState(false);
  const [pausedByUser, setPausedByUser] = useState(false);

  useEffect(() => {
    const canvas = canvasRef.current;
    const container = containerRef.current;
    if (!canvas || !container) return;

    const gl = canvas.getContext("webgl", { antialias: false, depth: false, powerPreference: "low-power" });
    if (!gl) return;

    const program = makeProgram(gl);
    if (!program) return;
    const buffer = gl.createBuffer();
    if (!buffer) {
      gl.deleteProgram(program);
      return;
    }

    gl.useProgram(program);
    gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
    const pos = gl.getAttribLocation(program, "position");
    gl.enableVertexAttribArray(pos);
    gl.vertexAttribPointer(pos, 2, gl.FLOAT, false, 0, 0);

    const uniform = (name: string) => gl.getUniformLocation(program, name);
    const resolution = uniform("u_resolution");
    const time = uniform("u_time");
    const palette = DEFAULT_COLORS.map((color, index) => colors[index] ?? color);
    gl.uniform3fv(uniform("u_colors[0]"), new Float32Array(palette.flatMap(rgb)));
    gl.uniform3f(uniform("u_bg"), ...rgb(bg));
    gl.uniform1f(uniform("u_grain"), grain);

    const motion = window.matchMedia("(prefers-reduced-motion: reduce)");
    let frame = 0;
    let previous = 0;
    let elapsed = 0;
    let inView = true;
    let lost = false;

    function draw() {
      if (lost) return;
      gl!.uniform1f(time, elapsed * speed * 0.001);
      gl!.drawArrays(gl!.TRIANGLE_STRIP, 0, 4);
    }

    function sync() {
      if (frame) cancelAnimationFrame(frame);
      frame = 0;
      previous = 0;
      if (!lost && inView && !document.hidden && !motion.matches && !paused.current) {
        frame = requestAnimationFrame(animate);
      }
    }

    function animate(now: number) {
      if (previous) elapsed += Math.min(now - previous, 100);
      previous = now;
      draw();
      frame = requestAnimationFrame(animate);
    }

    function resize() {
      if (lost) return;
      const dpr = Math.min(window.devicePixelRatio || 1, 1.5);
      canvas!.width = Math.max(1, Math.round(container!.clientWidth * dpr));
      canvas!.height = Math.max(1, Math.round(container!.clientHeight * dpr));
      gl!.viewport(0, 0, canvas!.width, canvas!.height);
      gl!.uniform2f(resolution, canvas!.width, canvas!.height);
      draw();
    }

    function motionChanged() {
      setReduced(motion.matches);
      sync();
    }

    function contextLost() {
      lost = true;
      sync();
      setReady(false);
    }

    const size = new ResizeObserver(resize);
    size.observe(container);
    const visibility = new IntersectionObserver(([entry]) => {
      inView = entry.isIntersecting;
      sync();
    });
    visibility.observe(container);
    motion.addEventListener("change", motionChanged);
    document.addEventListener("visibilitychange", sync);
    canvas.addEventListener("webglcontextlost", contextLost);
    schedule.current = sync;
    resize();
    motionChanged();
    setReady(true);

    return () => {
      size.disconnect();
      visibility.disconnect();
      motion.removeEventListener("change", motionChanged);
      document.removeEventListener("visibilitychange", sync);
      canvas.removeEventListener("webglcontextlost", contextLost);
      cancelAnimationFrame(frame);
      gl.deleteBuffer(buffer);
      gl.deleteProgram(program);
      schedule.current = () => {};
    };
  }, [bg, colors, speed, grain]);

  function toggle() {
    paused.current = !paused.current;
    setPausedByUser(paused.current);
    schedule.current();
  }

  return (
    <div ref={containerRef} style={{ height }} className={cn("relative w-full overflow-hidden", className)}>
      <canvas
        ref={canvasRef}
        hidden={!ready}
        aria-hidden="true"
        className="pointer-events-none absolute inset-0 h-full w-full"
      />
      <div className="relative z-10 h-full w-full">{children}</div>
      {motionControl && ready && !reduced && createPortal(
        <button type="button" className="button velaris-toggle" onClick={toggle}>
          {pausedByUser ? "Play background" : "Pause background"}
        </button>,
        motionControl,
      )}
    </div>
  );
}
