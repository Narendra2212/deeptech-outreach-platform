/**
 * Data-driven definition of all 18 Jelly expression states.
 * Replaces imperative if/else chains inside the animation loop.
 */

export type JellyExpressionId =
  | 'happy'
  | 'excited'
  | 'winking'
  | 'curious'
  | 'thinking'
  | 'surprised'
  | 'sad'
  | 'crying'
  | 'angry'
  | 'sleeping'
  | 'shy'
  | 'love'
  | 'working'
  | 'bored'
  | 'proud'
  | 'scared'
  | 'confused'
  | 'alert';

export type EyeMode = 'open' | 'chevron' | 'happy' | 'sleep';
export type MouthId = 'smileU' | 'smileD' | 'mouthO' | 'frownN';
export type TentaclePoseId =
  | 'rest'
  | 'excited'
  | 'thinking'
  | 'shy'
  | 'love'
  | 'working'
  | 'sleeping'
  | 'alert';

export type PropId =
  | 'sparkles'
  | 'burstRays'
  | 'singleHeart'
  | 'question'
  | 'doubleQuestion'
  | 'exclamation'
  | 'brokenHeart'
  | 'tears'
  | 'anger'
  | 'zzz'
  | 'hugHeart'
  | 'glasses'
  | 'laptop'
  | 'swirl'
  | 'crown';

export interface ExpressionMetadata {
  id: JellyExpressionId;
  num: number;
  emoji: string;
  label: string;
  hmsCore: boolean;
  hint: string;
}

export interface ExpressionStateSpec {
  leftEye: EyeMode;
  rightEye: EyeMode;
  mouth: MouthId;
  brows?: readonly [number, number];
  lid?: boolean;
  tiltZ?: number;
  tiltX?: number;
  bodyY?: number;
  floatWaveFactor?: number;
  bounceAmp?: number;
  bounceFreq?: number;
  swayAmp?: number;
  swayFreq?: number;
  shiverAmp?: number;
  squashBias?: readonly [number, number];
  squashWaveAmp?: number;
  squashWaveFreq?: number;
  allowBlink?: boolean;
  trackCursor?: boolean;
  gazeOverride?: readonly [number, number];
  tentaclePose?: TentaclePoseId;
  tentacleWaveAmp?: number;
  impulseOnEnter?: { bodyY?: number; squashY?: number; squashX?: number };
  props: readonly PropId[];
}

export const EXPRESSIONS: readonly ExpressionMetadata[] = [
  { id: 'happy',     num: 1,  emoji: '✨', label: 'Happy',     hmsCore: true,  hint: 'Ready & welcoming' },
  { id: 'excited',   num: 2,  emoji: '🎉', label: 'Excited',   hmsCore: true,  hint: 'Great lab results!' },
  { id: 'winking',   num: 3,  emoji: '😉', label: 'Winking',   hmsCore: true,  hint: 'Next OPD patient ready' },
  { id: 'curious',   num: 4,  emoji: '❓', label: 'Curious',   hmsCore: true,  hint: 'Listening for symptoms' },
  { id: 'thinking',  num: 5,  emoji: '🤔', label: 'Thinking',  hmsCore: true,  hint: 'Checking clinical history' },
  { id: 'surprised', num: 6,  emoji: '‼️', label: 'Surprised', hmsCore: false, hint: 'Unexpected vital spike' },
  { id: 'sad',       num: 7,  emoji: '💔', label: 'Sad',       hmsCore: false, hint: 'Apology / sync error' },
  { id: 'crying',    num: 8,  emoji: '😭', label: 'Crying',    hmsCore: false, hint: 'Missing patient record' },
  { id: 'angry',     num: 9,  emoji: '💢', label: 'Angry',     hmsCore: false, hint: 'System conflict blocked' },
  { id: 'sleeping',  num: 10, emoji: '💤', label: 'Sleeping',  hmsCore: true,  hint: 'Standby / idle mode' },
  { id: 'shy',       num: 11, emoji: '🌸', label: 'Shy',       hmsCore: false, hint: 'Thank you, Doctor!' },
  { id: 'love',      num: 12, emoji: '💖', label: 'Love',      hmsCore: true,  hint: 'Patient care follow-up' },
  { id: 'working',   num: 13, emoji: '💻', label: 'Working',   hmsCore: true,  hint: 'Scanning labs & records' },
  { id: 'bored',     num: 14, emoji: '🌀', label: 'Bored',     hmsCore: false, hint: 'Waiting on server queue' },
  { id: 'proud',     num: 15, emoji: '👑', label: 'Proud',     hmsCore: true,  hint: 'Rx verified & finalized' },
  { id: 'scared',    num: 16, emoji: '😨', label: 'Scared',    hmsCore: false, hint: 'Critical warning detected' },
  { id: 'confused',  num: 17, emoji: '❔', label: 'Confused',  hmsCore: false, hint: 'Clarifying dosage' },
  { id: 'alert',     num: 18, emoji: '⚡', label: 'Alert',     hmsCore: true,  hint: 'Drug interaction flagged' },
];

export const EXPRESSION_STATES: Record<JellyExpressionId, ExpressionStateSpec> = {
  // Note: star/sparkles removed from happy per request for a cleaner default face
  happy: {
    leftEye: 'open',
    rightEye: 'open',
    mouth: 'smileD',
    props: [],
  },
  excited: {
    leftEye: 'chevron',
    rightEye: 'chevron',
    mouth: 'mouthO',
    bodyY: 0.24,
    floatWaveFactor: 0,
    bounceAmp: 0.14,
    bounceFreq: 5.5,
    allowBlink: false,
    tentaclePose: 'excited',
    props: ['burstRays'],
  },
  winking: {
    leftEye: 'open',
    rightEye: 'chevron',
    mouth: 'smileU',
    tiltZ: -0.1,
    props: ['singleHeart'],
  },
  curious: {
    leftEye: 'open',
    rightEye: 'open',
    mouth: 'smileU',
    tiltZ: 0.16,
    props: ['question'],
  },
  thinking: {
    leftEye: 'open',
    rightEye: 'open',
    mouth: 'frownN',
    brows: [0.35, -0.35],
    tiltZ: -0.12,
    tentaclePose: 'thinking',
    props: ['question'],
  },
  surprised: {
    leftEye: 'open',
    rightEye: 'open',
    mouth: 'mouthO',
    bodyY: 0.24,
    tentaclePose: 'alert',
    impulseOnEnter: { bodyY: 2.2 },
    props: ['exclamation'],
  },
  sad: {
    leftEye: 'open',
    rightEye: 'open',
    mouth: 'frownN',
    brows: [0.42, -0.42],
    bodyY: 0.02,
    floatWaveFactor: 0.5,
    tiltX: 0.08,
    props: ['brokenHeart'],
  },
  crying: {
    leftEye: 'chevron',
    rightEye: 'chevron',
    mouth: 'mouthO',
    bodyY: 0.06,
    floatWaveFactor: 0,
    bounceAmp: 0.02,
    bounceFreq: 9,
    allowBlink: false,
    props: ['tears'],
  },
  angry: {
    leftEye: 'open',
    rightEye: 'open',
    mouth: 'frownN',
    brows: [-0.45, 0.45],
    tiltX: 0.06,
    props: ['anger'],
  },
  sleeping: {
    leftEye: 'sleep',
    rightEye: 'sleep',
    mouth: 'smileU',
    bodyY: -0.48,
    floatWaveFactor: 0,
    bounceAmp: 0.025,
    bounceFreq: 1.1,
    tiltZ: -0.12,
    squashBias: [1.07, 0.92],
    squashWaveAmp: 0.03,
    squashWaveFreq: 1.1,
    allowBlink: false,
    trackCursor: false,
    tentaclePose: 'sleeping',
    tentacleWaveAmp: 0.25,
    props: ['zzz'],
  },
  shy: {
    leftEye: 'sleep',
    rightEye: 'sleep',
    mouth: 'frownN',
    tiltZ: 0.08,
    allowBlink: false,
    tentaclePose: 'shy',
    props: ['singleHeart'],
  },
  love: {
    leftEye: 'happy',
    rightEye: 'happy',
    mouth: 'smileU',
    swayAmp: 0.09,
    swayFreq: 2.2,
    allowBlink: false,
    tentaclePose: 'love',
    props: ['hugHeart', 'singleHeart'],
  },
  working: {
    leftEye: 'open',
    rightEye: 'open',
    mouth: 'smileU',
    bodyY: -0.04,
    floatWaveFactor: 0,
    bounceAmp: 0.02,
    bounceFreq: 3.5,
    tiltX: 0.14,
    trackCursor: false,
    gazeOverride: [0, -0.5],
    tentaclePose: 'working',
    props: ['glasses', 'laptop'],
  },
  bored: {
    leftEye: 'open',
    rightEye: 'open',
    mouth: 'frownN',
    bodyY: 0.04,
    floatWaveFactor: 0.4,
    lid: true,
    props: ['swirl'],
  },
  proud: {
    leftEye: 'sleep',
    rightEye: 'sleep',
    mouth: 'smileU',
    bodyY: 0.2,
    tiltX: -0.06,
    allowBlink: false,
    props: ['crown', 'sparkles'],
  },
  scared: {
    leftEye: 'open',
    rightEye: 'open',
    mouth: 'mouthO',
    shiverAmp: 0.04,
    tentaclePose: 'alert',
    impulseOnEnter: { bodyY: 2.2 },
    props: ['question'],
  },
  confused: {
    leftEye: 'open',
    rightEye: 'open',
    mouth: 'frownN',
    brows: [0.4, -0.15],
    tiltZ: 0.15,
    props: ['question', 'doubleQuestion'],
  },
  alert: {
    leftEye: 'open',
    rightEye: 'open',
    mouth: 'smileD',
    bodyY: 0.24,
    floatWaveFactor: 0,
    bounceAmp: 0.1,
    bounceFreq: 6.0,
    tentaclePose: 'alert',
    impulseOnEnter: { bodyY: 2.2 },
    props: ['burstRays'],
  },
};

export function isValidExpression(id: string): id is JellyExpressionId {
  return id in EXPRESSION_STATES;
}
