import * as THREE from 'three';
import type { JellyThemePalette, TextureQualityMode } from './themes';

export interface SoftShaderUniforms {
  uCool: { value: THREE.Color };
  uWarm: { value: THREE.Color };
}

export function createSoftShaderUniforms(theme: JellyThemePalette): SoftShaderUniforms {
  return {
    uCool: { value: new THREE.Color(theme.coolRim) },
    uWarm: { value: new THREE.Color(theme.warmRim) },
  };
}

/**
 * Applies the soft vinyl-toy shading pass via onBeforeCompile.
 * Uses smooth view-space normals and dual cool/warm rim lighting.
 */
export function applySoftVinylShader(
  material: THREE.MeshPhysicalMaterial,
  uniforms: SoftShaderUniforms,
  cacheKey: string,
): void {
  material.customProgramCacheKey = () => cacheKey;
  material.onBeforeCompile = (shader) => {
    shader.uniforms.uCool = uniforms.uCool;
    shader.uniforms.uWarm = uniforms.uWarm;
    shader.fragmentShader =
      'uniform vec3 uCool;\nuniform vec3 uWarm;\n' +
      shader.fragmentShader.replace(
        '#include <opaque_fragment>',
        `
        vec3 n = normalize(normal);
        float key = dot(n, normalize(vec3(0.35, 0.65, 0.65))) * 0.5 + 0.5;
        vec3 base = diffuseColor.rgb;
        vec3 c = mix(base * vec3(0.73, 0.69, 0.97), base * 1.03, smoothstep(0.2, 0.9, key));
        float rim = pow(1.0 - abs(dot(n, normalize(vViewPosition))), 1.8);
        float left = smoothstep(-0.7, 0.5, -n.x);
        c = mix(c, uCool, rim * left * 0.75);
        c = mix(c, uWarm, rim * (1.0 - left) * 0.65);
        outgoingLight = c;
        #include <opaque_fragment>`,
      );
  };
}

/**
 * Generates a seamless 360-degree bell texture for the active theme only.
 * LatheGeometry uses phiStart = Math.PI so u=0.5 is front (+Z) and u=0/1 is back (-Z).
 * All radial glows wrap across [-w, 0, +w] so there is zero horizontal UV seam.
 */
export function createBellTexture(
  theme: JellyThemePalette,
  quality: TextureQualityMode = 'hd',
): THREE.CanvasTexture {
  const width = quality === 'compact' ? 512 : 1024;
  const height = quality === 'compact' ? 256 : 512;
  const scale = width / 1024;

  const canvas = document.createElement('canvas');
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext('2d')!;

  const p = theme.stops;
  const grad = ctx.createLinearGradient(0, 0, 0, height);
  const stops: readonly [number, string][] = [
    [0.0, p[0]],
    [0.3, p[1]],
    [0.5, p[2]],
    [0.63, p[3]],
    [0.8, p[4]],
    [1.0, p[3]],
  ];
  for (const [offset, color] of stops) {
    grad.addColorStop(offset, color);
  }
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, width, height);

  const drawWrappedGlow = (
    u: number,
    vFromTop: number,
    radius: number,
    rgb: string,
    alpha: number,
    scaleX = 1,
  ) => {
    const cx = u * width;
    const cy = vFromTop * height;
    const r = radius * scale;

    for (const offsetX of [-width, 0, width]) {
      ctx.save();
      ctx.translate(cx + offsetX, cy);
      ctx.scale(scaleX, 1);
      const rg = ctx.createRadialGradient(0, 0, 0, 0, 0, r);
      rg.addColorStop(0.0, `rgba(${rgb},${alpha})`);
      rg.addColorStop(0.45, `rgba(${rgb},${alpha * 0.65})`);
      rg.addColorStop(1.0, `rgba(${rgb},0)`);
      ctx.fillStyle = rg;
      ctx.fillRect(-r, -r, r * 2, r * 2);
      ctx.restore();
    }
  };

  // Gentle seamless crown highlight on upper-right dome (never clipped at u=0)
  drawWrappedGlow(0.61, 0.21, 165, theme.highlightRgb, 0.42, 1.35);

  // Symmetric rosy airbrushed cheeks aligned around u = 0.5 (+Z front)
  // Angle ~ ±0.64 rad from front center => u = 0.5 ± 0.102
  drawWrappedGlow(0.398, 0.49, 34, theme.blushRgb, 0.85, 1.5);
  drawWrappedGlow(0.602, 0.49, 34, theme.blushRgb, 0.85, 1.5);

  const tex = new THREE.CanvasTexture(canvas);
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.wrapS = THREE.RepeatWrapping;
  tex.anisotropy = quality === 'compact' ? 4 : 8;
  return tex;
}

export function createIrisTexture(): THREE.CanvasTexture {
  const c = document.createElement('canvas');
  c.width = 256;
  c.height = 256;
  const ctx = c.getContext('2d')!;

  const g = ctx.createLinearGradient(0, 20, 0, 236);
  g.addColorStop(0.0, '#1D0E3D');
  g.addColorStop(0.48, '#291354');
  g.addColorStop(0.8, '#6E3FF5');
  g.addColorStop(1.0, '#9B75FF');
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, 256, 256);

  const cg = ctx.createRadialGradient(128, 192, 10, 128, 186, 86);
  cg.addColorStop(0.0, 'rgba(182, 146, 255, 0.85)');
  cg.addColorStop(0.6, 'rgba(110, 63, 245, 0.35)');
  cg.addColorStop(1.0, 'rgba(110, 63, 245, 0)');
  ctx.fillStyle = cg;
  ctx.beginPath();
  ctx.arc(128, 186, 86, 0, Math.PI * 2);
  ctx.fill();

  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
}

export function createMouthDTexture(): THREE.CanvasTexture {
  const c = document.createElement('canvas');
  c.width = 128;
  c.height = 128;
  const ctx = c.getContext('2d')!;
  ctx.beginPath();
  ctx.moveTo(22, 42);
  ctx.quadraticCurveTo(64, 48, 106, 42);
  ctx.quadraticCurveTo(106, 104, 64, 106);
  ctx.quadraticCurveTo(22, 104, 22, 42);
  const dg = ctx.createLinearGradient(0, 42, 0, 106);
  dg.addColorStop(0, '#2a134e');
  dg.addColorStop(0.65, '#6e2858');
  dg.addColorStop(1, '#f4729b');
  ctx.fillStyle = dg;
  ctx.fill();
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
}

export function createMouthOTexture(): THREE.CanvasTexture {
  const c = document.createElement('canvas');
  c.width = 128;
  c.height = 128;
  const ctx = c.getContext('2d')!;
  const og = ctx.createRadialGradient(64, 78, 8, 64, 64, 38);
  og.addColorStop(0, '#f4729b');
  og.addColorStop(0.6, '#5c1f4a');
  og.addColorStop(1, '#261248');
  ctx.beginPath();
  ctx.ellipse(64, 64, 30, 36, 0, 0, Math.PI * 2);
  ctx.fillStyle = og;
  ctx.fill();
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
}

export function createContactShadowTexture(): THREE.CanvasTexture {
  const shadowCanvas = document.createElement('canvas');
  shadowCanvas.width = 256;
  shadowCanvas.height = 256;
  const sctx = shadowCanvas.getContext('2d')!;
  const sg = sctx.createRadialGradient(128, 128, 12, 128, 128, 118);
  sg.addColorStop(0.0, 'rgba(130, 92, 235, 0.32)');
  sg.addColorStop(0.55, 'rgba(155, 118, 245, 0.14)');
  sg.addColorStop(1.0, 'rgba(155, 118, 245, 0.0)');
  sctx.fillStyle = sg;
  sctx.fillRect(0, 0, 256, 256);
  return new THREE.CanvasTexture(shadowCanvas);
}
