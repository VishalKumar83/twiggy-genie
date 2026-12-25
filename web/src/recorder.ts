/** Records one spoken command and stops by itself when the person has finished. */

const RATE = 16_000; // enough for speech, and small to send
const PAUSE_MS = 1_500;
const NOTHING_HEARD_MS = 8_000;
const LONGEST_MS = 15_000;
const QUIET = 0.012; // loudness below this is never speech

export interface Recording {
  stop: () => void;
  /** The recording as a WAV file, or null if there was only silence. */
  done: Promise<Blob | null>;
}

/** Call this from a tap: iPhones only open the microphone then. */
export async function record(onReady: () => void): Promise<Recording> {
  const audio = new AudioContext();
  const resumed = audio.resume();
  let stream: MediaStream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
    await Promise.race([resumed, new Promise((r) => setTimeout(r, 1_000))]); // never hang here
  } catch (e) {
    void audio.close();
    throw e;
  }
  const source = audio.createMediaStreamSource(stream);
  const tap = audio.createScriptProcessor(4096, 1, 1); // old, but it works in every browser without extra files
  const chunks: Float32Array[] = [];
  const started = Date.now();
  let floor = 1;
  let loudest = 0;
  let spokeAt = 0;
  let stop = () => {};

  const done = new Promise<Blob | null>((resolve) => {
    let over = false;
    stop = () => {
      if (over) return;
      over = true;
      clearInterval(clock);
      tap.onaudioprocess = null;
      source.disconnect();
      tap.disconnect();
      stream.getTracks().forEach((t) => t.stop()); // lets go of the microphone, ready for the next command
      void audio.close();
      resolve(loudest > QUIET / 3 ? toWav(chunks, audio.sampleRate) : null);
    };
    tap.onaudioprocess = (e) => {
      const samples = e.inputBuffer.getChannelData(0).slice();
      chunks.push(samples);
      const loudness = Math.sqrt(samples.reduce((sum, v) => sum + v * v, 0) / samples.length);
      if (loudness > 0) floor = Math.min(floor, loudness); // the room's own noise
      loudest = Math.max(loudest, loudness);
      if (loudness > Math.max(QUIET, Math.min(floor * 3, 0.05))) spokeAt = Date.now();
    };
    // A timer, not the audio, decides when to stop, so a microphone that sends nothing cannot hang.
    const clock = setInterval(() => {
      const now = Date.now();
      const finished = spokeAt ? now - spokeAt > PAUSE_MS : now - started > NOTHING_HEARD_MS;
      if (finished || now - started > LONGEST_MS) stop();
    }, 100);
  });
  source.connect(tap);
  tap.connect(audio.destination); // some browsers only process audio that goes somewhere; nothing is played
  onReady();
  return { stop: () => stop(), done };
}

function toWav(chunks: Float32Array[], from: number): Blob {
  const all = new Float32Array(chunks.reduce((n, c) => n + c.length, 0));
  let at = 0;
  for (const c of chunks) { all.set(c, at); at += c.length; }

  const step = from / RATE;
  const length = Math.floor(all.length / step);
  const wav = new DataView(new ArrayBuffer(44 + length * 2));
  const text = (offset: number, s: string) => [...s].forEach((c, i) => wav.setUint8(offset + i, c.charCodeAt(0)));
  text(0, 'RIFF'); wav.setUint32(4, 36 + length * 2, true); text(8, 'WAVEfmt ');
  wav.setUint32(16, 16, true); wav.setUint16(20, 1, true); wav.setUint16(22, 1, true);
  wav.setUint32(24, RATE, true); wav.setUint32(28, RATE * 2, true); wav.setUint16(32, 2, true); wav.setUint16(34, 16, true);
  text(36, 'data'); wav.setUint32(40, length * 2, true);
  for (let i = 0; i < length; i++) {
    const begin = Math.floor(i * step);
    const end = Math.max(begin + 1, Math.floor((i + 1) * step));
    let sum = 0;
    for (let j = begin; j < end; j++) sum += all[j]!;
    wav.setInt16(44 + i * 2, Math.max(-1, Math.min(1, sum / (end - begin))) * 0x7fff, true);
  }
  return new Blob([wav.buffer], { type: 'audio/wav' });
}
