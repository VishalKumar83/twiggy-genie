import { useRef, useState } from 'react';
import { api } from './api.js';
import { record } from './recorder.js';

const Recognition = (window as any).SpeechRecognition ?? (window as any).webkitSpeechRecognition;
// On iPhones and iPads, Safari hears the first command and then nothing, so the app records there and the server
// turns the recording into text. Browsers without speech recognition, such as Firefox, use the same way.
const APPLE_TOUCH = /iPhone|iPad|iPod/.test(navigator.userAgent) || (/Macintosh/.test(navigator.userAgent) && navigator.maxTouchPoints > 1);
const RECORDS = (APPLE_TOUCH || !Recognition) && Boolean(navigator.mediaDevices?.getUserMedia);
const NOTHING_HEARD_MS = 10_000;
const PAUSE_MS = 1_800; // a pause this long means the person has finished
const CLOSING_MS = 1_500;
const OPENING_MS = 2_500; // a microphone that has not opened by now is stuck
const RELEASE_MS = 300; // lets the browser let go of the microphone
const ATTEMPTS = 3;

const PROBLEMS: Record<string, string> = {
  'not-allowed': 'Allow the microphone in your browser to speak your order.',
  'service-not-allowed': 'Speech is turned off here. On an iPhone, turn on Dictation in Settings > General > Keyboard. Or type your order.',
  'audio-capture': 'I could not find a microphone. You can type your order instead.',
  network: 'Speech needs an internet connection. Check it and try again, or type your order.',
};
const NOT_HEARD = "I didn't hear anything. Tap Speak, wait for “Listening…”, then talk.";

interface Handlers {
  onHearing: (soFar: string) => void; // the words so far, while the person is still speaking
  onHeard: (text: string) => void;
  onProblem: (message: string) => void;
}

/** Speech in and out through the browser. Indian English also copes well with Hinglish. */
export function useVoice(handlers: Handlers) {
  const [listening, setListening] = useState(false);
  const [ready, setReady] = useState(false); // the microphone is open, so the person can talk
  const [speaks, setSpeaks] = useState(false);
  const [writing, setWriting] = useState(false); // a recording is being turned into text
  const stopNow = useRef(() => {});
  // Safari often fails to open the microphone for a second recogniser, so one is kept and reused.
  const kept = useRef<{ r: any; running: boolean } | null>(null);
  // Speech ends long after the tap that started it, so always use the handlers of the latest render.
  const latest = useRef(handlers);
  latest.current = handlers;

  const recordCommand = async () => {
    let cancelled = false;
    stopNow.current = () => { cancelled = true; };
    setListening(true);
    try {
      const recording = await record(() => setReady(true));
      stopNow.current = recording.stop;
      if (cancelled) recording.stop();
      const wav = await recording.done;
      setReady(false);
      if (!wav) return latest.current.onProblem(NOT_HEARD);
      setWriting(true);
      const { text } = await api('POST', '/speech', wav);
      if (text) latest.current.onHeard(text);
      else latest.current.onProblem(NOT_HEARD);
    } catch (e) {
      const { name, message } = e as Error;
      latest.current.onProblem({ NotAllowedError: PROBLEMS['not-allowed'], NotFoundError: PROBLEMS['audio-capture'] }[name] ?? message);
    } finally {
      setListening(false);
      setReady(false);
      setWriting(false);
    }
  };

  const toggleMic = () => {
    if (listening) return stopNow.current();
    if (speechSynthesis.speaking) speechSynthesis.cancel();
    if (RECORDS) return void recordCommand();
    let heard = '';
    let problem = '';
    let finished = false;
    let stopping = false;
    let timer = 0;
    const after = (ms: number, then: () => void) => { clearTimeout(timer); timer = window.setTimeout(then, ms); };

    // Runs once, whichever way listening ends. Phones do not always mark a result as final or report
    // the end, so whatever was heard is sent, even if an error came with it.
    const finish = () => {
      if (finished) return;
      finished = true;
      clearTimeout(timer);
      setListening(false);
      setReady(false);
      if (heard) latest.current.onHeard(heard);
      else latest.current.onProblem(problem || NOT_HEARD);
    };
    const close = () => {
      stopping = true;
      kept.current?.r.stop();
      after(CLOSING_MS, () => { kept.current?.r.abort(); finish(); });
    };
    const retry = (attempt: number) => {
      const old = kept.current;
      kept.current = null; // the old one is stuck, so the next attempt gets a new one
      if (old) {
        old.r.onresult = old.r.onerror = old.r.onend = old.r.onstart = old.r.onaudiostart = null;
        old.r.abort();
      }
      after(RELEASE_MS, () => open(attempt + 1));
    };

    const open = (attempt: number) => {
      const mine = (kept.current ??= { r: new Recognition(), running: false });
      const { r } = mine;
      const last = attempt === ATTEMPTS;
      const opened = () => {
        setReady(true);
        after(NOTHING_HEARD_MS, close);
      };
      r.lang = 'en-IN';
      r.interimResults = true;
      r.onstart = r.onaudiostart = () => { if (!finished && !stopping && !heard) opened(); };
      r.onresult = (e: any) => {
        const words = Array.from(e.results, (result: any) => result[0].transcript.trim()).join(' ').trim();
        if (finished || !words || words === heard) return;
        heard = words;
        latest.current.onHearing(heard);
        if (!stopping) after(PAUSE_MS, close); // Safari keeps listening until it is told to stop
      };
      r.onerror = (e: any) => { problem = PROBLEMS[e.error] ?? ''; };
      const begun = Date.now();
      r.onend = () => {
        mine.running = false;
        const failedToOpen = !heard && !problem && !stopping && Date.now() - begun < 1_500;
        if (failedToOpen && !last && !finished) retry(attempt);
        else finish();
      };
      after(OPENING_MS, () => { if (last) opened(); else retry(attempt); });
      try {
        r.start();
        mine.running = true;
      } catch {
        if (last) finish();
        else retry(attempt);
      }
    };

    stopNow.current = close;
    setListening(true);
    if (kept.current?.running) retry(0); // the last command has not let go of the microphone yet
    else open(1);
  };
  const read = (text: string) => {
    speechSynthesis.cancel();
    const u = new SpeechSynthesisUtterance(text.replace(/₹(\d+)/g, '$1 rupees').replace(/[•⚠️×]/gu, ' '));
    u.lang = 'en-IN';
    speechSynthesis.speak(u);
  };
  return {
    canListen: Boolean(Recognition) || RECORDS, listening, ready, writing, toggleMic, speaks,
    speak: (text: string) => { if (speaks) read(text); },
    toggleSpeech: () => {
      if (speaks) speechSynthesis.cancel();
      else read('Voice on'); // iPhones only speak later replies if the first words come from a tap
      setSpeaks(!speaks);
    },
  };
}
