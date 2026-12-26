import * as THREE from 'three';
import { applySoftVinylShader, createBellTexture, type SoftShaderUniforms } from './materials';
import type { JellyThemePalette, TextureQualityMode } from './themes';

export interface BellSurfaceSample {
  position: THREE.Vector3;
  normal: THREE.Vector3;
}

export interface JellyBellController {
  mesh: THREE.Mesh<THREE.BufferGeometry, THREE.Material>;
  material: THREE.MeshPhysicalMaterial;
  clayMaterial: THREE.MeshStandardMaterial;
  getBellSurface: (yNorm: number, angleRad: number, offset?: number) => BellSurfaceSample;
  placeOnBell: (obj: THREE.Object3D, yNorm: number, angleRad: number, offset?: number) => void;
  setTheme: (theme: JellyThemePalette, textureQuality: TextureQualityMode) => void;
  setClayMode: (enabled: boolean) => void;
  setShadows: (enabled: boolean) => void;
  dispose: () => void;
}

export function createBellModel(
  initialTheme: JellyThemePalette,
  softUniforms: SoftShaderUniforms,
  textureQuality: TextureQualityMode,
  shadowMapEnabled: boolean,
): JellyBellController {
  const ctrlPts = [
    new THREE.Vector2(0.001, -0.04), // Inner glowing ceiling center
    new THREE.Vector2(0.54, -0.06),
    new THREE.Vector2(0.82, -0.26),  // Underside curve
    new THREE.Vector2(1.02, -0.16),  // Thick rounded flared rim
    new THREE.Vector2(0.98, 0.08),   // Full soft cheeks
    new THREE.Vector2(0.87, 0.38),
    new THREE.Vector2(0.62, 0.64),
    new THREE.Vector2(0.28, 0.76),
    new THREE.Vector2(0.001, 0.78),  // Gently rounded top apex
  ];
  const spline = new THREE.SplineCurve(ctrlPts);
  const bellProfilePts = spline.getPoints(48);

  const outerCurve = new THREE.SplineCurve([
    new THREE.Vector2(1.02, -0.16),
    new THREE.Vector2(0.98, 0.08),
    new THREE.Vector2(0.87, 0.38),
    new THREE.Vector2(0.62, 0.64),
    new THREE.Vector2(0.28, 0.76),
    new THREE.Vector2(0.001, 0.78),
  ]);

  // phiStart = Math.PI places the UV seam at the back (-Z) and front (+Z) cleanly at u = 0.5
  const bellGeo = new THREE.LatheGeometry(bellProfilePts, 48, Math.PI, Math.PI * 2);

  let currentMap = createBellTexture(initialTheme, textureQuality);

  const material = new THREE.MeshPhysicalMaterial({
    map: currentMap,
    roughness: 0.3,
    metalness: 0.02,
    clearcoat: 0.48,
    clearcoatRoughness: 0.22,
    sheen: 0.85,
    sheenColor: new THREE.Color(initialTheme.sheenColor),
    emissive: new THREE.Color(0x52369c),
    emissiveIntensity: 0.08,
  });
  applySoftVinylShader(material, softUniforms, 'jelly-soft-vinyl-bell');

  const clayMaterial = new THREE.MeshStandardMaterial({
    color: 0xcbd5e1,
    roughness: 0.72,
    metalness: 0.02,
  });

  const mesh: THREE.Mesh<THREE.BufferGeometry, THREE.Material> = new THREE.Mesh<
    THREE.BufferGeometry,
    THREE.Material
  >(bellGeo, material);
  mesh.name = 'JellyBell';
  mesh.castShadow = shadowMapEnabled;
  mesh.receiveShadow = shadowMapEnabled;

  const getBellSurface = (yNorm: number, angleRad: number, offset = 0.012): BellSurfaceSample => {
    const t = THREE.MathUtils.clamp(yNorm, 0.02, 0.98);
    const pt = outerCurve.getPoint(t);
    const tan2D = outerCurve.getTangent(t);
    const nr = tan2D.y;
    const ny = -tan2D.x;
    const len = Math.hypot(nr, ny) || 1;
    const nR = nr / len;
    const nY = ny / len;

    const sinA = Math.sin(angleRad);
    const cosA = Math.cos(angleRad);
    const normal = new THREE.Vector3(nR * sinA, nY, nR * cosA).normalize();
    const position = new THREE.Vector3(pt.x * sinA, pt.y, pt.x * cosA).addScaledVector(normal, offset);
    return { position, normal };
  };

  const placeOnBell = (obj: THREE.Object3D, yNorm: number, angleRad: number, offset = 0.015) => {
    const { position, normal } = getBellSurface(yNorm, angleRad, offset);
    obj.position.copy(position);
    obj.up.set(0, 1, 0);
    obj.lookAt(position.clone().add(normal));
  };

  const setTheme = (theme: JellyThemePalette, quality: TextureQualityMode) => {
    const nextMap = createBellTexture(theme, quality);
    const prevMap = currentMap;
    currentMap = nextMap;
    material.map = nextMap;
    material.sheenColor.set(theme.sheenColor);
    material.needsUpdate = true;
    prevMap.dispose();
  };

  const setClayMode = (enabled: boolean) => {
    mesh.material = enabled ? clayMaterial : material;
  };

  const setShadows = (enabled: boolean) => {
    mesh.castShadow = enabled;
    mesh.receiveShadow = enabled;
  };

  const dispose = () => {
    bellGeo.dispose();
    currentMap.dispose();
    material.dispose();
    clayMaterial.dispose();
  };

  return {
    mesh,
    material,
    clayMaterial,
    getBellSurface,
    placeOnBell,
    setTheme,
    setClayMode,
    setShadows,
    dispose,
  };
}
