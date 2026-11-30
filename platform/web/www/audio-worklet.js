// audio-worklet.js - plays the samples the page posts. A ring buffer absorbs the jitter between the animation-frame
// clock that runs the emulator and the audio clock; the processor reports its fill level so the page can nudge the
// frame rate (an underrun plays silence, an overrun drops the oldest samples).
class NrtAudioProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.ring = new Float32Array(16384);
    this.read = 0;
    this.write = 0;
    this.count = 0;
    this.calls = 0;
    this.port.onmessage = (e) => {
      const s = e.data;
      for (let i = 0; i < s.length; i++) {
        if (this.count === this.ring.length) { this.read = (this.read + 1) % this.ring.length; this.count--; }
        this.ring[this.write] = s[i];
        this.write = (this.write + 1) % this.ring.length;
        this.count++;
      }
    };
  }
  process(inputs, outputs) {
    const out = outputs[0][0];
    for (let i = 0; i < out.length; i++) {
      if (this.count > 0) {
        out[i] = this.ring[this.read];
        this.read = (this.read + 1) % this.ring.length;
        this.count--;
      } else {
        out[i] = 0;
      }
    }
    if ((++this.calls & 15) === 0) this.port.postMessage({ fill: this.count });
    return true;
  }
}
registerProcessor('nrt-audio', NrtAudioProcessor);
