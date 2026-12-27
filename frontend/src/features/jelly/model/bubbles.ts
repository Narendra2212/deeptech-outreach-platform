import * as THREE from 'three';
import type { BubbleRenderMode } from './themes';

interface BubbleSpec {
  r: number;
  pos: [number, number, number];
  speed: number;
  phase: number;
}

export interface JellyBubblesController {
  group: THREE.Group;
  setMode: (mode: BubbleRenderMode) => void;
  setVisible: (visible: boolean) => void;
  update: (time: number, poked: boolean) => void;
  dispose: () => void;
}

function createBubbleMaterial(mode: BubbleRenderMode): THREE.Material {
  if (mode === 'simple') {
    // ~14 MB VRAM saved + eliminates the extra transmission render pass
    return new THREE.MeshPhongMaterial({
      color: 0xd8ecff,
      specular: 0xffffff,
      shininess: 95,
      transparent: true,
      opacity: 0.42,
      depthWrite: false,
    });
  }

  return new THREE.MeshPhysicalMaterial({
    color: 0xc7e2ff,
    roughness: 0.05,
    metalness: 0.05,
    transmission: 0.72,
    transparent: true,
    opacity: 0.78,
    clearcoat: 1.0,
    clearcoatRoughness: 0.05,
    ior: 1.33,
  });
}

export function createBubblesModel(
  parent: THREE.Group,
  initialMode: BubbleRenderMode,
  initialVisible: boolean,
): JellyBubblesController {
  const group = new THREE.Group();
  group.visible = initialVisible;
  parent.add(group);

  let currentMode = initialMode;
  let material = createBubbleMaterial(initialMode);

  const specs: BubbleSpec[] = [
    { r: 0.15, pos: [1.24, 0.56, 0.12], speed: 1.1, phase: 0.0 },
    { r: 0.085, pos: [1.48, 0.22, 0.25], speed: 1.4, phase: 1.2 },
    { r: 0.055, pos: [1.32, -0.45, 0.18], speed: 1.6, phase: 2.4 },
    { r: 0.11, pos: [-1.32, -0.32, 0.15], speed: 1.2, phase: 3.6 },
    { r: 0.075, pos: [-1.14, -0.62, 0.28], speed: 1.5, phase: 4.8 },
  ];

  const geometries: THREE.BufferGeometry[] = [];
  const meshes = specs.map((sp) => {
    const geo = new THREE.SphereGeometry(sp.r, 24, 18);
    geometries.push(geo);
    const mesh = new THREE.Mesh(geo, material);
    mesh.position.set(...sp.pos);
    mesh.userData = {
      base: new THREE.Vector3(...sp.pos),
      speed: sp.speed,
      phase: sp.phase,
    };
    group.add(mesh);
    return mesh;
  });

  return {
    group,
    setMode(mode) {
      if (mode === currentMode) return;
      currentMode = mode;
      const prev = material;
      material = createBubbleMaterial(mode);
      meshes.forEach((m) => {
        m.material = material;
      });
      prev.dispose();
    },
    setVisible(visible) {
      group.visible = visible;
    },
    update(time, poked) {
      if (!group.visible) return;
      for (const b of meshes) {
        const { base, speed, phase } = b.userData as {
          base: THREE.Vector3;
          speed: number;
          phase: number;
        };
        b.position.x = base.x + Math.sin(time * speed + phase) * 0.07;
        b.position.y = base.y + Math.cos(time * speed * 0.9 + phase) * 0.1 + (poked ? 0.14 : 0);
      }
    },
    dispose() {
      geometries.forEach((g) => g.dispose());
      material.dispose();
    },
  };
}
