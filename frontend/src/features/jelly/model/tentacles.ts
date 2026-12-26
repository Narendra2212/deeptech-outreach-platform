import * as THREE from 'three';
import { SpringValue } from '../engine/spring';
import type { TentaclePoseId } from '../expressions/states';
import { applySoftVinylShader, type SoftShaderUniforms } from './materials';
import type { JellyThemePalette } from './themes';

export type Vec3Tuple = [number, number, number];

export interface TentacleConfig {
  role: 'armL' | 'armR' | 'frontL' | 'frontR' | 'backL' | 'backC' | 'backR';
  side: -1 | 0 | 1;
  root: Vec3Tuple;
  baseRadius: number;
  tipRadius: number;
  phase: number;
  restP1: Vec3Tuple;
  restP2: Vec3Tuple;
  restP3: Vec3Tuple;
}

/**
 * Dynamic 60 FPS animated tentacle mesh using pre-allocated BufferGeometry
 * so zero GC allocations happen inside the animation loop.
 */
export class DynamicTentacle {
  public readonly rootPos: THREE.Vector3;
  public readonly config: TentacleConfig;
  public readonly rings = 14;
  public readonly radial = 12;
  public readonly geo: THREE.BufferGeometry;
  public readonly mat: THREE.MeshPhysicalMaterial;
  public readonly mesh: THREE.Mesh;

  private readonly p1x: SpringValue;
  private readonly p1y: SpringValue;
  private readonly p1z: SpringValue;
  private readonly p2x: SpringValue;
  private readonly p2y: SpringValue;
  private readonly p2z: SpringValue;
  private readonly p3x: SpringValue;
  private readonly p3y: SpringValue;
  private readonly p3z: SpringValue;

  private readonly _p0 = new THREE.Vector3();
  private readonly _p1 = new THREE.Vector3();
  private readonly _p2 = new THREE.Vector3();
  private readonly _p3 = new THREE.Vector3();
  private readonly _pt = new THREE.Vector3();
  private readonly _tan = new THREE.Vector3();
  private readonly _nrm = new THREE.Vector3();
  private readonly _bin = new THREE.Vector3();
  private readonly _up = new THREE.Vector3(0, 0, 1);

  constructor(
    config: TentacleConfig,
    theme: JellyThemePalette,
    softUniforms: SoftShaderUniforms,
    shadowMapEnabled: boolean,
  ) {
    this.rootPos = new THREE.Vector3(...config.root);
    this.config = config;

    const vertCount = (this.rings + 1) * (this.radial + 1) + 1;
    const positions = new Float32Array(vertCount * 3);
    const colors = new Float32Array(vertCount * 3);
    const indices: number[] = [];

    for (let i = 0; i < this.rings; i++) {
      for (let j = 0; j < this.radial; j++) {
        const a = i * (this.radial + 1) + j;
        const b = (i + 1) * (this.radial + 1) + j;
        const c = (i + 1) * (this.radial + 1) + (j + 1);
        const d = i * (this.radial + 1) + (j + 1);
        indices.push(a, b, d, b, c, d);
      }
    }

    const tipCenterIdx = (this.rings + 1) * (this.radial + 1);
    const lastRingStart = this.rings * (this.radial + 1);
    for (let j = 0; j < this.radial; j++) {
      indices.push(lastRingStart + j, tipCenterIdx, lastRingStart + j + 1);
    }

    this.geo = new THREE.BufferGeometry();
    this.geo.setAttribute('position', new THREE.BufferAttribute(positions, 3));
    this.geo.setAttribute('color', new THREE.BufferAttribute(colors, 3));
    this.geo.setIndex(indices);

    this.mat = new THREE.MeshPhysicalMaterial({
      vertexColors: true,
      roughness: 0.28,
      metalness: 0.02,
      clearcoat: 0.45,
      clearcoatRoughness: 0.22,
      sheen: 0.7,
      sheenColor: new THREE.Color(theme.sheenColor),
    });
    applySoftVinylShader(this.mat, softUniforms, 'jelly-soft-vinyl-tentacle');

    this.mesh = new THREE.Mesh(this.geo, this.mat);
    this.mesh.castShadow = shadowMapEnabled;
    this.mesh.receiveShadow = shadowMapEnabled;

    this.applyTheme(theme);

    this.p1x = new SpringValue(config.restP1[0], 110, 14);
    this.p1y = new SpringValue(config.restP1[1], 110, 14);
    this.p1z = new SpringValue(config.restP1[2], 110, 14);
    this.p2x = new SpringValue(config.restP2[0], 110, 14);
    this.p2y = new SpringValue(config.restP2[1], 110, 14);
    this.p2z = new SpringValue(config.restP2[2], 110, 14);
    this.p3x = new SpringValue(config.restP3[0], 110, 14);
    this.p3y = new SpringValue(config.restP3[1], 110, 14);
    this.p3z = new SpringValue(config.restP3[2], 110, 14);

    this.update(0.016, 0, 1, 1);
  }

  applyTheme(theme: JellyThemePalette): void {
    const cRoot = new THREE.Color(theme.stops[4]);
    const cMid = new THREE.Color(theme.stops[2]);
    const cTip = new THREE.Color(theme.stops[5]);
    const colAttr = this.geo.attributes.color as THREE.BufferAttribute;
    const tmp = new THREE.Color();

    for (let i = 0; i <= this.rings; i++) {
      const t = i / this.rings;
      if (t < 0.5) tmp.lerpColors(cRoot, cMid, t * 2);
      else tmp.lerpColors(cMid, cTip, t * 2 - 1);
      for (let j = 0; j <= this.radial; j++) {
        const idx = i * (this.radial + 1) + j;
        colAttr.setXYZ(idx, tmp.r, tmp.g, tmp.b);
      }
    }
    const tipCenterIdx = (this.rings + 1) * (this.radial + 1);
    colAttr.setXYZ(tipCenterIdx, cTip.r, cTip.g, cTip.b);
    colAttr.needsUpdate = true;

    this.mat.sheenColor.set(theme.sheenColor);
  }

  setPoseTarget(p1: Vec3Tuple, p2: Vec3Tuple, p3: Vec3Tuple): void {
    this.p1x.set(p1[0]);
    this.p1y.set(p1[1]);
    this.p1z.set(p1[2]);
    this.p2x.set(p2[0]);
    this.p2y.set(p2[1]);
    this.p2z.set(p2[2]);
    this.p3x.set(p3[0]);
    this.p3y.set(p3[1]);
    this.p3z.set(p3[2]);
  }

  update(dt: number, time: number, floatSpeed: number, waveAmp: number): void {
    const w1 = Math.sin(time * 2.5 * floatSpeed + this.config.phase) * 0.08 * waveAmp;
    const w2 = Math.cos(time * 2.5 * floatSpeed + this.config.phase - 1.1) * 0.12 * waveAmp;
    const w3 = Math.sin(time * 2.5 * floatSpeed + this.config.phase - 2.1) * 0.14 * waveAmp;

    this._p0.copy(this.rootPos);
    this._p1.set(
      this.rootPos.x + this.p1x.step(dt) + w1 * 0.4,
      this.rootPos.y + this.p1y.step(dt),
      this.rootPos.z + this.p1z.step(dt) + w1 * 0.25,
    );
    this._p2.set(
      this.rootPos.x + this.p2x.step(dt) + w2 * 0.85,
      this.rootPos.y + this.p2y.step(dt),
      this.rootPos.z + this.p2z.step(dt) + w2 * 0.55,
    );
    this._p3.set(
      this.rootPos.x + this.p3x.step(dt) + w3,
      this.rootPos.y + this.p3y.step(dt),
      this.rootPos.z + this.p3z.step(dt) + w3 * 0.65,
    );

    const posAttr = this.geo.attributes.position as THREE.BufferAttribute;
    const { baseRadius, tipRadius } = this.config;

    for (let i = 0; i <= this.rings; i++) {
      const t = i / this.rings;
      const omt = 1 - t;
      const b0 = omt * omt * omt;
      const b1 = 3 * omt * omt * t;
      const b2 = 3 * omt * t * t;
      const b3 = t * t * t;

      this._pt.set(
        b0 * this._p0.x + b1 * this._p1.x + b2 * this._p2.x + b3 * this._p3.x,
        b0 * this._p0.y + b1 * this._p1.y + b2 * this._p2.y + b3 * this._p3.y,
        b0 * this._p0.z + b1 * this._p1.z + b2 * this._p2.z + b3 * this._p3.z,
      );

      const d0 = -3 * omt * omt;
      const d1 = 3 * omt * omt - 6 * omt * t;
      const d2 = 6 * omt * t - 3 * t * t;
      const d3 = 3 * t * t;
      this._tan
        .set(
          d0 * this._p0.x + d1 * this._p1.x + d2 * this._p2.x + d3 * this._p3.x,
          d0 * this._p0.y + d1 * this._p1.y + d2 * this._p2.y + d3 * this._p3.y,
          d0 * this._p0.z + d1 * this._p1.z + d2 * this._p2.z + d3 * this._p3.z,
        )
        .normalize();

      this._up.set(Math.abs(this._tan.z) > 0.9 ? 1 : 0, 0, Math.abs(this._tan.z) > 0.9 ? 0 : 1);
      this._nrm.crossVectors(this._tan, this._up).normalize();
      this._bin.crossVectors(this._tan, this._nrm).normalize();

      let r = THREE.MathUtils.lerp(baseRadius, tipRadius, Math.pow(t, 0.7));
      if (t > 0.86) {
        const tipT = (t - 0.86) / 0.14;
        r *= Math.sqrt(Math.max(0.02, 1 - tipT * tipT));
      }

      for (let j = 0; j <= this.radial; j++) {
        const ang = (j / this.radial) * Math.PI * 2;
        const ca = Math.cos(ang);
        const sa = Math.sin(ang);
        const idx = i * (this.radial + 1) + j;
        posAttr.setXYZ(
          idx,
          this._pt.x + (this._nrm.x * ca + this._bin.x * sa) * r,
          this._pt.y + (this._nrm.y * ca + this._bin.y * sa) * r,
          this._pt.z + (this._nrm.z * ca + this._bin.z * sa) * r,
        );
      }
    }

    const tipCenterIdx = (this.rings + 1) * (this.radial + 1);
    posAttr.setXYZ(tipCenterIdx, this._p3.x, this._p3.y, this._p3.z);
    posAttr.needsUpdate = true;
    this.geo.computeVertexNormals();
  }

  dispose(): void {
    this.geo.dispose();
    this.mat.dispose();
  }
}

export interface TentacleRigController {
  tentacles: DynamicTentacle[];
  meshes: THREE.Mesh[];
  applyTheme: (theme: JellyThemePalette) => void;
  setClayMode: (enabled: boolean, clayMaterial: THREE.Material) => void;
  setShadows: (enabled: boolean) => void;
  update: (pose: TentaclePoseId, dt: number, time: number, floatSpeed: number, waveAmp: number) => void;
  computeBoundingSpheres: () => void;
  dispose: () => void;
}

export function createTentaclesRig(
  parent: THREE.Group,
  initialTheme: JellyThemePalette,
  softUniforms: SoftShaderUniforms,
  shadowMapEnabled: boolean,
): TentacleRigController {
  // Upgraded plump curled proportions merged directly from JELLY UPGRADE
  const baseConfigs: Array<{
    role: TentacleConfig['role'];
    side: -1 | 0 | 1;
    root: Vec3Tuple;
    baseRadius: number;
    tipRadius: number;
    phase: number;
    z1: number;
    z2: number;
    z3: number;
  }> = [
    { role: 'armL', side: -1, root: [-0.56, -0.14, 0.22], baseRadius: 0.125, tipRadius: 0.105, phase: 0.0, z1: 0.06, z2: 0.1, z3: 0.04 },
    { role: 'armR', side: 1, root: [0.56, -0.14, 0.22], baseRadius: 0.125, tipRadius: 0.105, phase: 0.9, z1: 0.06, z2: 0.1, z3: 0.04 },
    { role: 'frontL', side: -1, root: [-0.22, -0.15, 0.28], baseRadius: 0.12, tipRadius: 0.1, phase: 1.7, z1: 0.04, z2: 0.08, z3: 0.02 },
    { role: 'frontR', side: 1, root: [0.22, -0.15, 0.28], baseRadius: 0.12, tipRadius: 0.1, phase: 2.5, z1: 0.04, z2: 0.08, z3: 0.02 },
    { role: 'backL', side: -1, root: [-0.44, -0.15, -0.28], baseRadius: 0.12, tipRadius: 0.095, phase: 3.3, z1: -0.06, z2: -0.1, z3: -0.14 },
    { role: 'backC', side: 0, root: [0.0, -0.15, -0.36], baseRadius: 0.12, tipRadius: 0.095, phase: 4.1, z1: -0.08, z2: -0.12, z3: -0.16 },
    { role: 'backR', side: 1, root: [0.44, -0.15, -0.28], baseRadius: 0.12, tipRadius: 0.095, phase: 5.0, z1: -0.06, z2: -0.1, z3: -0.14 },
  ];

  const tentacles = baseConfigs.map((c) => {
    const dir = Math.sign(c.root[0]) || -1;
    const cfg: TentacleConfig = {
      role: c.role,
      side: c.side,
      root: c.root,
      baseRadius: c.baseRadius * 1.12,
      tipRadius: c.tipRadius * 1.18,
      phase: c.phase,
      restP1: [0, -0.34, c.z1],
      restP2: [dir * 0.05, -0.75, c.z2],
      restP3: [dir * 0.28, -0.85, c.z3],
    };
    const tent = new DynamicTentacle(cfg, initialTheme, softUniforms, shadowMapEnabled);
    parent.add(tent.mesh);
    return tent;
  });

  const meshes = tentacles.map((t) => t.mesh);

  const resolvePose = (
    tent: DynamicTentacle,
    pose: TentaclePoseId,
    t: number,
  ): [Vec3Tuple, Vec3Tuple, Vec3Tuple] => {
    const { role, side, restP1, restP2, restP3 } = tent.config;
    let p1: Vec3Tuple = [...restP1];
    let p2: Vec3Tuple = [...restP2];
    let p3: Vec3Tuple = [...restP3];

    const isArm = role === 'armL' || role === 'armR';

    if (pose === 'excited' && isArm) {
      p1 = [side * 0.25, -0.05, 0.14];
      p2 = [side * 0.48, 0.18 + Math.sin(t * 10) * 0.06, 0.2];
      p3 = [side * 0.56, 0.34 + Math.sin(t * 10) * 0.08, 0.16];
    } else if (pose === 'thinking' && role === 'armL') {
      p1 = [-0.08, -0.1, 0.36];
      p2 = [0.14, 0.04, 0.58];
      p3 = [0.28, 0.18, 0.62];
    } else if (pose === 'shy' && isArm) {
      p1 = [side * 0.05, -0.1, 0.36];
      p2 = [-side * 0.1, 0.06, 0.56];
      p3 = [-side * 0.14, 0.16, 0.54];
    } else if (pose === 'love' && isArm) {
      p1 = [side * 0.06, -0.14, 0.36];
      p2 = [-side * 0.1, -0.12, 0.66];
      p3 = [-side * 0.22, -0.06, 0.72];
    } else if (pose === 'working') {
      if (isArm) {
        const tap = Math.abs(Math.sin(t * 16 + (side > 0 ? 1.5 : 0))) * 0.05;
        p1 = [-side * 0.12, -0.22, 0.34];
        p2 = [-side * 0.24, -0.34 + tap, 0.52];
        p3 = [-side * 0.3, -0.4 + tap, 0.64];
      } else {
        p2[1] *= 0.65;
        p3[1] *= 0.55;
      }
    } else if (pose === 'sleeping') {
      p1 = [restP1[0] * 1.15, -0.16, restP1[2] * 1.2];
      p2 = [restP2[0] * 1.45, -0.22, restP2[2] * 1.5 - 0.15];
      p3 = [restP3[0] * 1.65, -0.24, restP3[2] * 1.8 - 0.25];
    } else if (pose === 'alert') {
      p1[0] *= 1.25;
      p2[0] *= 1.4;
      p3[0] *= 1.5;
      p3[1] *= 0.85;
    }

    return [p1, p2, p3];
  };

  return {
    tentacles,
    meshes,
    applyTheme(theme) {
      tentacles.forEach((t) => t.applyTheme(theme));
    },
    setClayMode(enabled, clayMaterial) {
      tentacles.forEach((t) => {
        t.mesh.material = enabled ? clayMaterial : t.mat;
      });
    },
    setShadows(enabled) {
      tentacles.forEach((t) => {
        t.mesh.castShadow = enabled;
        t.mesh.receiveShadow = enabled;
      });
    },
    update(pose, dt, time, floatSpeed, waveAmp) {
      for (const tent of tentacles) {
        const [p1, p2, p3] = resolvePose(tent, pose, time);
        tent.setPoseTarget(p1, p2, p3);
        tent.update(dt, time, floatSpeed, waveAmp);
      }
    },
    computeBoundingSpheres() {
      tentacles.forEach((t) => t.geo.computeBoundingSphere());
    },
    dispose() {
      tentacles.forEach((t) => t.dispose());
    },
  };
}
