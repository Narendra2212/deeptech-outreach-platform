/**
 * Second-order spring-damper physics value for smooth 60 FPS animation.
 */
export class SpringValue {
  public value: number;
  public target: number;
  public velocity = 0;
  public stiffness: number;
  public damping: number;

  constructor(initial = 0, stiffness = 170, damping = 17) {
    this.value = initial;
    this.target = initial;
    this.stiffness = stiffness;
    this.damping = damping;
  }

  set(target: number): void {
    this.target = target;
  }

  impulse(velocityDelta: number): void {
    this.velocity += velocityDelta;
  }

  step(dt: number): number {
    const d = Math.min(dt, 0.05);
    const force = (this.target - this.value) * this.stiffness;
    const accel = force - this.velocity * this.damping;
    this.velocity += accel * d;
    this.value += this.velocity * d;
    return this.value;
  }
}
