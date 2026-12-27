import * as THREE from 'three';
import type { PropId } from './states';
import type { JellyBellController } from '../model/bell';

function createHeartGeo(scale = 1, splitSide: -1 | 0 | 1 = 0): THREE.BufferGeometry {
  const shape = new THREE.Shape();
  if (splitSide === 0) {
    shape.moveTo(0, -0.18 * scale);
    shape.bezierCurveTo(0.24 * scale, 0.02 * scale, 0.24 * scale, 0.24 * scale, 0, 0.12 * scale);
    shape.bezierCurveTo(-0.24 * scale, 0.24 * scale, -0.24 * scale, 0.02 * scale, 0, -0.18 * scale);
  } else if (splitSide > 0) {
    shape.moveTo(0.01 * scale, -0.18 * scale);
    shape.bezierCurveTo(0.24 * scale, 0.02 * scale, 0.24 * scale, 0.24 * scale, 0.01 * scale, 0.12 * scale);
    shape.lineTo(0.04 * scale, 0.02 * scale);
    shape.lineTo(-0.01 * scale, -0.06 * scale);
    shape.lineTo(0.01 * scale, -0.18 * scale);
  } else {
    shape.moveTo(-0.01 * scale, -0.18 * scale);
    shape.lineTo(-0.03 * scale, -0.06 * scale);
    shape.lineTo(0.02 * scale, 0.02 * scale);
    shape.lineTo(-0.01 * scale, 0.12 * scale);
    shape.bezierCurveTo(-0.24 * scale, 0.24 * scale, -0.24 * scale, 0.02 * scale, -0.01 * scale, -0.18 * scale);
  }
  const geo = new THREE.ExtrudeGeometry(shape, {
    depth: 0.06 * scale,
    bevelEnabled: true,
    bevelThickness: 0.035 * scale,
    bevelSize: 0.025 * scale,
    bevelSegments: 5,
  });
  geo.center();
  return geo;
}

function createSparkleGeo(outerR = 0.11, innerR = 0.035): THREE.BufferGeometry {
  const shape = new THREE.Shape();
  const pts = 4;
  for (let i = 0; i < pts * 2; i++) {
    const r = i % 2 === 0 ? outerR : innerR;
    const a = (i * Math.PI) / pts + Math.PI / 2;
    if (i === 0) shape.moveTo(Math.cos(a) * r, Math.sin(a) * r);
    else shape.lineTo(Math.cos(a) * r, Math.sin(a) * r);
  }
  shape.closePath();
  const geo = new THREE.ExtrudeGeometry(shape, {
    depth: 0.02,
    bevelEnabled: true,
    bevelThickness: 0.015,
    bevelSize: 0.01,
    bevelSegments: 3,
  });
  geo.center();
  return geo;
}

function createQuestionMarkGroup(
  mat: THREE.Material,
  geometries: THREE.BufferGeometry[],
): THREE.Group {
  const g = new THREE.Group();
  const curve = new THREE.CatmullRomCurve3([
    new THREE.Vector3(-0.07, 0.1, 0),
    new THREE.Vector3(-0.05, 0.19, 0),
    new THREE.Vector3(0.05, 0.19, 0),
    new THREE.Vector3(0.08, 0.11, 0),
    new THREE.Vector3(0.01, 0.04, 0),
    new THREE.Vector3(0.0, -0.02, 0),
  ]);
  const tubeGeo = new THREE.TubeGeometry(curve, 24, 0.032, 10, false);
  const dotGeo = new THREE.SphereGeometry(0.036, 16, 12);
  geometries.push(tubeGeo, dotGeo);
  g.add(new THREE.Mesh(tubeGeo, mat));
  const dot = new THREE.Mesh(dotGeo, mat);
  dot.position.set(0, -0.1, 0);
  g.add(dot);
  return g;
}

function createZMesh(mat: THREE.Material, geometries: THREE.BufferGeometry[]): THREE.Mesh {
  const curve = new THREE.CatmullRomCurve3([
    new THREE.Vector3(-0.08, 0.09, 0),
    new THREE.Vector3(0.08, 0.09, 0),
    new THREE.Vector3(-0.08, -0.09, 0),
    new THREE.Vector3(0.08, -0.09, 0),
  ]);
  const geo = new THREE.TubeGeometry(curve, 18, 0.026, 10, false);
  geometries.push(geo);
  return new THREE.Mesh(geo, mat);
}

export interface JellyPropsController {
  group: THREE.Group;
  update: (activeProps: ReadonlySet<PropId>, time: number, poked: boolean) => void;
  dispose: () => void;
}

export function createPropsModel(
  parent: THREE.Group,
  bell: JellyBellController,
): JellyPropsController {
  const group = new THREE.Group();
  parent.add(group);

  const geometries: THREE.BufferGeometry[] = [];
  const materials: THREE.Material[] = [];

  const trackGeo = <T extends THREE.BufferGeometry>(g: T): T => {
    geometries.push(g);
    return g;
  };
  const trackMat = <T extends THREE.Material>(m: T): T => {
    materials.push(m);
    return m;
  };

  const goldMat = trackMat(
    new THREE.MeshStandardMaterial({
      color: 0xffd54f,
      emissive: 0xffa000,
      emissiveIntensity: 0.35,
      roughness: 0.25,
      metalness: 0.35,
    }),
  );
  const pinkMat = trackMat(
    new THREE.MeshPhysicalMaterial({
      color: 0xff6b9d,
      emissive: 0xff3b7f,
      emissiveIntensity: 0.22,
      roughness: 0.22,
      clearcoat: 0.6,
    }),
  );
  const purpleMat = trackMat(
    new THREE.MeshStandardMaterial({
      color: 0x7c5cff,
      emissive: 0x5b3fd6,
      emissiveIntensity: 0.25,
      roughness: 0.3,
    }),
  );
  const redMat = trackMat(
    new THREE.MeshStandardMaterial({
      color: 0xf43f5e,
      emissive: 0xe11d48,
      emissiveIntensity: 0.35,
      roughness: 0.3,
    }),
  );
  const tearMat = trackMat(
    new THREE.MeshPhysicalMaterial({
      color: 0x7dd3fc,
      emissive: 0x38bdf8,
      emissiveIntensity: 0.2,
      roughness: 0.08,
      transparent: true,
      opacity: 0.85,
      clearcoat: 1.0,
    }),
  );

  // 1. Sparkles (used for Proud / Poke)
  const propSparkles = new THREE.Group();
  const sp1 = new THREE.Mesh(trackGeo(createSparkleGeo(0.12, 0.04)), goldMat);
  sp1.position.set(0.76, 0.88, 0.25);
  const sp2 = new THREE.Mesh(trackGeo(createSparkleGeo(0.08, 0.025)), goldMat);
  sp2.position.set(0.98, 0.72, 0.22);
  propSparkles.add(sp1, sp2);
  propSparkles.scale.setScalar(0.001);
  group.add(propSparkles);

  // 2. Excited / Alert burst rays
  const propBurstRays = new THREE.Group();
  propBurstRays.position.set(0.86, 0.86, 0.22);
  const rayGeo = trackGeo(new THREE.CapsuleGeometry(0.036, 0.18, 8, 12));
  [-0.45, 0, 0.45].forEach((rot, i) => {
    const ray = new THREE.Mesh(rayGeo, goldMat);
    ray.rotation.z = rot - 0.35;
    ray.position.set(Math.sin(rot) * 0.16, Math.cos(rot) * 0.08 + (i === 1 ? 0.06 : 0), 0);
    propBurstRays.add(ray);
  });
  propBurstRays.scale.setScalar(0.001);
  group.add(propBurstRays);

  // 3. Single floating pink heart
  const propSingleHeart = new THREE.Mesh(trackGeo(createHeartGeo(0.65)), pinkMat);
  propSingleHeart.position.set(0.88, 0.76, 0.28);
  propSingleHeart.scale.setScalar(0.001);
  group.add(propSingleHeart);

  // 4. Question marks
  const propQ1 = createQuestionMarkGroup(purpleMat, geometries);
  propQ1.position.set(0.82, 0.92, 0.22);
  propQ1.scale.setScalar(0.001);
  group.add(propQ1);

  const propQ2 = createQuestionMarkGroup(purpleMat, geometries);
  propQ2.position.set(1.06, 0.76, 0.18);
  propQ2.rotation.z = -0.25;
  propQ2.scale.setScalar(0.001);
  group.add(propQ2);

  // 5. Surprised !!
  const propExclam = new THREE.Group();
  propExclam.position.set(0.86, 0.88, 0.24);
  const exBarGeo = trackGeo(new THREE.CapsuleGeometry(0.032, 0.16, 8, 12));
  const exDotGeo = trackGeo(new THREE.SphereGeometry(0.036, 12, 10));
  [-0.08, 0.09].forEach((ox, i) => {
    const bar = new THREE.Mesh(exBarGeo, goldMat);
    bar.position.set(ox, 0.06, 0);
    bar.rotation.z = i === 0 ? -0.08 : -0.22;
    const dot = new THREE.Mesh(exDotGeo, goldMat);
    dot.position.set(ox - (i === 0 ? 0.01 : 0.03), -0.1, 0);
    propExclam.add(bar, dot);
  });
  propExclam.scale.setScalar(0.001);
  group.add(propExclam);

  // 6. Sad cracked heart
  const propBrokenHeart = new THREE.Group();
  propBrokenHeart.position.set(0.86, 0.8, 0.25);
  const hL = new THREE.Mesh(trackGeo(createHeartGeo(0.7, -1)), pinkMat);
  hL.position.set(-0.04, 0, 0);
  hL.rotation.z = 0.12;
  const hR = new THREE.Mesh(trackGeo(createHeartGeo(0.7, 1)), pinkMat);
  hR.position.set(0.04, 0, 0);
  hR.rotation.z = -0.12;
  propBrokenHeart.add(hL, hR);
  propBrokenHeart.scale.setScalar(0.001);
  group.add(propBrokenHeart);

  // 7. Crying tear streams
  const propTears = new THREE.Group();
  const tearDropGeo = trackGeo(new THREE.SphereGeometry(0.065, 14, 12));
  [-1, 1].forEach((side) => {
    const c = new THREE.CatmullRomCurve3([
      new THREE.Vector3(side * 0.36, 0.02, 0.88),
      new THREE.Vector3(side * 0.72, -0.06, 0.72),
      new THREE.Vector3(side * 0.96, -0.32, 0.48),
    ]);
    propTears.add(new THREE.Mesh(trackGeo(new THREE.TubeGeometry(c, 20, 0.055, 10, false)), tearMat));
    const drop = new THREE.Mesh(tearDropGeo, tearMat);
    drop.position.set(side * 1.06, -0.45, 0.42);
    propTears.add(drop);
  });
  propTears.scale.setScalar(0.001);
  group.add(propTears);

  // 8. Angry symbol
  const propAnger = new THREE.Group();
  propAnger.position.set(0.84, 0.78, 0.32);
  const angerArcGeo = trackGeo(new THREE.TorusGeometry(0.065, 0.02, 8, 16, Math.PI * 0.85));
  for (let i = 0; i < 4; i++) {
    const a = (i * Math.PI) / 2 + Math.PI / 4;
    const arc = new THREE.Mesh(angerArcGeo, redMat);
    arc.position.set(Math.cos(a) * 0.09, Math.sin(a) * 0.09, 0);
    arc.rotation.z = a + Math.PI * 0.58;
    propAnger.add(arc);
  }
  propAnger.scale.setScalar(0.001);
  group.add(propAnger);

  // 9. Sleeping Zzz
  const propZzz = [0, 1, 2].map(() => {
    const z = createZMesh(purpleMat, geometries);
    z.scale.setScalar(0.001);
    group.add(z);
    return z;
  });

  // 10. Love hugged heart
  const propHugHeart = new THREE.Mesh(trackGeo(createHeartGeo(1.45)), pinkMat);
  propHugHeart.position.set(0, -0.24, 0.88);
  propHugHeart.scale.setScalar(0.001);
  group.add(propHugHeart);

  // 11. Working: Glasses (placed at 0.29, ±0.39, 0.09 with bridge.scale.y = 1.8) + Laptop
  const propGlasses = new THREE.Group();
  const frameMat = trackMat(new THREE.MeshStandardMaterial({ color: 0x2d1854, roughness: 0.3, metalness: 0.25 }));
  const lensMat = trackMat(
    new THREE.MeshPhysicalMaterial({
      color: 0xffffff,
      transparent: true,
      opacity: 0.22,
      roughness: 0.05,
      clearcoat: 1.0,
    }),
  );
  const frameGeo = trackGeo(new THREE.TorusGeometry(0.2, 0.022, 12, 32));
  const lensGeo = trackGeo(new THREE.CircleGeometry(0.19, 24));
  [-1, 1].forEach((side) => {
    const g = new THREE.Group();
    bell.placeOnBell(g, 0.29, side * 0.39, 0.09);
    g.add(new THREE.Mesh(frameGeo, frameMat));
    g.add(new THREE.Mesh(lensGeo, lensMat));
    propGlasses.add(g);
  });
  const bridge = new THREE.Mesh(trackGeo(new THREE.CapsuleGeometry(0.018, 0.14, 6, 10)), frameMat);
  bell.placeOnBell(bridge, 0.31, 0, 0.11);
  bridge.rotation.z = Math.PI / 2;
  bridge.scale.y = 1.8;
  propGlasses.add(bridge);
  propGlasses.scale.setScalar(0.001);
  group.add(propGlasses);

  const propLaptop = new THREE.Group();
  propLaptop.position.set(0, -0.58, 0.84);
  const lapMat = trackMat(new THREE.MeshStandardMaterial({ color: 0x626be0, roughness: 0.32, metalness: 0.18 }));
  const scrMat = trackMat(new THREE.MeshBasicMaterial({ color: 0xa5f3fc }));
  const iconMat = trackMat(new THREE.MeshBasicMaterial({ color: 0xf3e8ff }));
  propLaptop.add(new THREE.Mesh(trackGeo(new THREE.BoxGeometry(0.86, 0.05, 0.54)), lapMat));
  const lidGroup = new THREE.Group();
  lidGroup.position.set(0, 0.025, 0.25);
  lidGroup.rotation.x = 0.24;
  const lid = new THREE.Mesh(trackGeo(new THREE.BoxGeometry(0.86, 0.54, 0.04)), lapMat);
  lid.position.y = 0.27;
  lidGroup.add(lid);
  const scr = new THREE.Mesh(trackGeo(new THREE.PlaneGeometry(0.76, 0.45)), scrMat);
  scr.position.set(0, 0.27, -0.024);
  scr.rotation.y = Math.PI;
  lidGroup.add(scr);
  const iconDome = new THREE.Mesh(
    trackGeo(new THREE.SphereGeometry(0.07, 16, 12, 0, Math.PI * 2, 0, Math.PI * 0.6)),
    iconMat,
  );
  iconDome.position.set(0, 0.28, 0.025);
  lidGroup.add(iconDome);
  propLaptop.add(lidGroup);
  propLaptop.scale.setScalar(0.001);
  group.add(propLaptop);

  // 12. Bored swirl
  const propSwirl = new THREE.Mesh(trackGeo(new THREE.TorusKnotGeometry(0.11, 0.022, 48, 8, 2, 3)), purpleMat);
  propSwirl.position.set(0.84, 0.86, 0.22);
  propSwirl.scale.setScalar(0.001);
  group.add(propSwirl);

  // 13. Proud crown
  const propCrown = new THREE.Group();
  propCrown.position.set(0.42, 0.8, 0.12);
  propCrown.rotation.set(0.08, 0, -0.32);
  propCrown.add(new THREE.Mesh(trackGeo(new THREE.CylinderGeometry(0.22, 0.18, 0.16, 16, 1, false)), goldMat));
  const crownPtGeo = trackGeo(new THREE.ConeGeometry(0.065, 0.14, 10));
  for (let i = 0; i < 5; i++) {
    const a = (i / 5) * Math.PI * 2;
    const pt = new THREE.Mesh(crownPtGeo, goldMat);
    pt.position.set(Math.cos(a) * 0.18, 0.13, Math.sin(a) * 0.18);
    propCrown.add(pt);
  }
  propCrown.scale.setScalar(0.001);
  group.add(propCrown);

  const tmpScale = new THREE.Vector3();
  const lerpScale = (obj: THREE.Object3D, on: boolean, extra = 1) => {
    const target = on ? extra : 0.001;
    tmpScale.set(target, target, target);
    obj.scale.lerp(tmpScale, 0.18);
  };

  return {
    group,
    update(activeProps, t, poked) {
      lerpScale(propSparkles, activeProps.has('sparkles') || poked, 1 + Math.sin(t * 6) * 0.1);
      lerpScale(propBurstRays, activeProps.has('burstRays'), 1 + Math.sin(t * 10) * 0.08);
      lerpScale(propSingleHeart, activeProps.has('singleHeart'), 1 + Math.sin(t * 4) * 0.08);
      lerpScale(propQ1, activeProps.has('question'));
      propQ1.rotation.z = Math.sin(t * 3) * 0.14;
      lerpScale(propQ2, activeProps.has('doubleQuestion'));
      lerpScale(propExclam, activeProps.has('exclamation'), 1 + Math.sin(t * 10) * 0.08);
      lerpScale(propBrokenHeart, activeProps.has('brokenHeart'));
      lerpScale(propTears, activeProps.has('tears'));
      lerpScale(propAnger, activeProps.has('anger'), 1 + Math.sin(t * 12) * 0.1);
      lerpScale(propHugHeart, activeProps.has('hugHeart'), 1 + Math.sin(t * 4) * 0.06);
      lerpScale(propGlasses, activeProps.has('glasses'));
      lerpScale(propLaptop, activeProps.has('laptop'));
      lerpScale(propSwirl, activeProps.has('swirl'));
      propSwirl.rotation.z = t * 2.2;
      lerpScale(propCrown, activeProps.has('crown'));

      const zzzActive = activeProps.has('zzz');
      propZzz.forEach((z, i) => {
        const cyc = (t * 0.42 + i * 0.33) % 1;
        const sc = zzzActive ? Math.max(0.001, Math.sin(cyc * Math.PI) * (0.75 + i * 0.2)) : 0.001;
        z.scale.setScalar(sc);
        z.position.set(0.68 + cyc * 0.42 + i * 0.08, 0.55 + cyc * 0.75, 0.25);
      });
    },
    dispose() {
      geometries.forEach((g) => g.dispose());
      materials.forEach((m) => m.dispose());
    },
  };
}
