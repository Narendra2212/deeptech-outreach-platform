import * as THREE from 'three';
import type { JellyBellController } from './bell';
import { createIrisTexture, createMouthDTexture, createMouthOTexture } from './materials';
import type { JellyThemePalette } from './themes';

export interface EyeRig {
  anchor: THREE.Group;
  openGroup: THREE.Group;
  catchGroup: THREE.Group;
  lid: THREE.Mesh;
  chevron: THREE.Mesh;
  happyArc: THREE.Mesh;
  sleepArc: THREE.Mesh;
  brow: THREE.Mesh;
}

export interface JellyFaceController {
  group: THREE.Group;
  leftEye: EyeRig;
  rightEye: EyeRig;
  mouths: {
    smileU: THREE.Mesh;
    smileD: THREE.Mesh;
    mouthO: THREE.Mesh;
    frownN: THREE.Mesh;
  };
  setTheme: (theme: JellyThemePalette) => void;
  dispose: () => void;
}

/**
 * Surface-locked eyes (placed at yNorm = 0.29, angle = ±0.39 rad per the upgraded proportions)
 * and clean minimalist mouths.
 */
export function createFaceModel(
  bell: JellyBellController,
  initialTheme: JellyThemePalette,
): JellyFaceController {
  const group = new THREE.Group();
  const geometries: THREE.BufferGeometry[] = [];
  const materials: THREE.Material[] = [];
  const textures: THREE.Texture[] = [];

  const irisTex = createIrisTexture();
  const dTex = createMouthDTexture();
  const oTex = createMouthOTexture();
  textures.push(irisTex, dTex, oTex);

  const eyeMat = new THREE.MeshPhysicalMaterial({
    map: irisTex,
    emissiveMap: irisTex,
    emissive: 0xffffff,
    emissiveIntensity: 0.35,
    roughness: 0.08,
    clearcoat: 1.0,
    clearcoatRoughness: 0.04,
  });
  const whiteMat = new THREE.MeshBasicMaterial({ color: 0xffffff });
  const darkPlumMat = new THREE.MeshStandardMaterial({ color: 0x261248, roughness: 0.38 });
  const lidMat = new THREE.MeshStandardMaterial({
    color: new THREE.Color(initialTheme.stops[2]),
    roughness: 0.35,
  });
  const mouthDMat = new THREE.MeshBasicMaterial({
    map: dTex,
    transparent: true,
    alphaTest: 0.05,
  });
  const mouthOMat = new THREE.MeshBasicMaterial({
    map: oTex,
    transparent: true,
    alphaTest: 0.05,
  });
  materials.push(eyeMat, whiteMat, darkPlumMat, lidMat, mouthDMat, mouthOMat);

  const sphereGeo = new THREE.SphereGeometry(0.145, 28, 22);
  const catchBigGeo = new THREE.SphereGeometry(0.042, 16, 12);
  const catchSmallGeo = new THREE.SphereGeometry(0.018, 12, 10);
  const lidGeo = new THREE.BoxGeometry(0.32, 0.16, 0.12);
  const browGeo = new THREE.CapsuleGeometry(0.022, 0.12, 8, 12);
  const happyCurve = new THREE.CatmullRomCurve3([
    new THREE.Vector3(-0.12, -0.03, 0.03),
    new THREE.Vector3(0, 0.08, 0.045),
    new THREE.Vector3(0.12, -0.03, 0.03),
  ]);
  const happyGeo = new THREE.TubeGeometry(happyCurve, 18, 0.025, 10, false);
  const sleepCurve = new THREE.CatmullRomCurve3([
    new THREE.Vector3(-0.12, 0.03, 0.03),
    new THREE.Vector3(0, -0.06, 0.045),
    new THREE.Vector3(0.12, 0.03, 0.03),
  ]);
  const sleepGeo = new THREE.TubeGeometry(sleepCurve, 18, 0.024, 10, false);
  geometries.push(sphereGeo, catchBigGeo, catchSmallGeo, lidGeo, browGeo, happyGeo, sleepGeo);

  const makeEye = (side: -1 | 1): EyeRig => {
    const anchor = new THREE.Group();
    bell.placeOnBell(anchor, 0.29, side * 0.39, 0.018);
    group.add(anchor);

    const openGroup = new THREE.Group();
    anchor.add(openGroup);

    const sphere = new THREE.Mesh(sphereGeo, eyeMat);
    sphere.scale.set(1.0, 1.08, 0.46);
    openGroup.add(sphere);

    const catchGroup = new THREE.Group();
    catchGroup.position.z = 0.058;
    openGroup.add(catchGroup);

    const catchBig = new THREE.Mesh(catchBigGeo, whiteMat);
    catchBig.scale.set(1, 1, 0.45);
    catchBig.position.set(-0.045, 0.05, 0);
    catchGroup.add(catchBig);

    const catchSmall = new THREE.Mesh(catchSmallGeo, whiteMat);
    catchSmall.scale.set(1, 1, 0.45);
    catchSmall.position.set(0.048, -0.048, 0);
    catchGroup.add(catchSmall);

    const lid = new THREE.Mesh(lidGeo, lidMat);
    lid.position.set(0, 0.13, 0.04);
    lid.scale.setScalar(0.001);
    openGroup.add(lid);

    const chevCurve = new THREE.CatmullRomCurve3([
      new THREE.Vector3(-side * 0.11, 0.09, 0.03),
      new THREE.Vector3(side * 0.08, 0.0, 0.045),
      new THREE.Vector3(-side * 0.11, -0.09, 0.03),
    ]);
    const chevGeo = new THREE.TubeGeometry(chevCurve, 18, 0.025, 10, false);
    geometries.push(chevGeo);
    const chevron = new THREE.Mesh(chevGeo, darkPlumMat);
    chevron.scale.setScalar(0.001);
    anchor.add(chevron);

    const happyArc = new THREE.Mesh(happyGeo, darkPlumMat);
    happyArc.scale.setScalar(0.001);
    anchor.add(happyArc);

    const sleepArc = new THREE.Mesh(sleepGeo, darkPlumMat);
    sleepArc.scale.setScalar(0.001);
    anchor.add(sleepArc);

    const brow = new THREE.Mesh(browGeo, darkPlumMat);
    brow.position.set(0, 0.19, 0.055);
    brow.rotation.z = Math.PI / 2;
    brow.scale.setScalar(0.001);
    anchor.add(brow);

    return { anchor, openGroup, catchGroup, lid, chevron, happyArc, sleepArc, brow };
  };

  const leftEye = makeEye(-1);
  const rightEye = makeEye(1);

  const mouthAnchor = new THREE.Group();
  bell.placeOnBell(mouthAnchor, 0.25, 0, 0.026);
  group.add(mouthAnchor);

  const uCurve = new THREE.CatmullRomCurve3([
    new THREE.Vector3(-0.085, 0.025, 0),
    new THREE.Vector3(0, -0.042, 0.012),
    new THREE.Vector3(0.085, 0.025, 0),
  ]);
  const uGeo = new THREE.TubeGeometry(uCurve, 20, 0.022, 10, false);
  const smileU = new THREE.Mesh(uGeo, darkPlumMat);
  mouthAnchor.add(smileU);

  const dGeo = new THREE.PlaneGeometry(0.22, 0.2);
  const smileD = new THREE.Mesh(dGeo, mouthDMat);
  smileD.position.z = 0.015;
  smileD.scale.setScalar(0.001);
  mouthAnchor.add(smileD);

  const oGeo = new THREE.PlaneGeometry(0.18, 0.18);
  const mouthO = new THREE.Mesh(oGeo, mouthOMat);
  mouthO.position.z = 0.015;
  mouthO.scale.setScalar(0.001);
  mouthAnchor.add(mouthO);

  const nCurve = new THREE.CatmullRomCurve3([
    new THREE.Vector3(-0.065, -0.02, 0),
    new THREE.Vector3(0, 0.025, 0.012),
    new THREE.Vector3(0.065, -0.02, 0),
  ]);
  const nGeo = new THREE.TubeGeometry(nCurve, 18, 0.02, 10, false);
  const frownN = new THREE.Mesh(nGeo, darkPlumMat);
  frownN.scale.setScalar(0.001);
  mouthAnchor.add(frownN);

  geometries.push(uGeo, dGeo, oGeo, nGeo);

  const setTheme = (theme: JellyThemePalette) => {
    lidMat.color.set(theme.stops[2]);
  };

  const dispose = () => {
    geometries.forEach((g) => g.dispose());
    textures.forEach((t) => t.dispose());
    materials.forEach((m) => m.dispose());
  };

  return {
    group,
    leftEye,
    rightEye,
    mouths: { smileU, smileD, mouthO, frownN },
    setTheme,
    dispose,
  };
}
