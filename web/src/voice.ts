import { useRef, useState } from 'react';

const Recognition = (window as any).SpeechRecognition ?? (window as any).webkitSpeechRecognition;
const NOTHING_HEARD_MS = 10_000;
const PAUSE_MS = 1_800; // a pause this long means the person has finished
const CLOSING_MS = 1_500;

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
  const [speaks, setSpeaks] = useState(false);
  const active = useRef<any>(null);
  // Speech ends long after the tap that started it, so always use the handlers of the latest render.
  const latest = useRef(handlers);
  latest.current = handlers;

  const toggleMic = () => {
    if (listening) return active.current?.stop();
    speechSynthesis.cancel();
    const r = new Recognition();
    r.lang = 'en-IN';
    r.interimResults = true;
    let heard = '';
    let problem = '';
    let finished = false;
    let timer = 0;
    const after = (ms: number, then: () => void) => { clearTimeout(timer); timer = window.setTimeout(then, ms); };

    // Runs once, whichever way listening ends. Phones do not always mark a result as final or report
    // the end, so whatever was heard is sent, even if an error came with it.
    const finish = () => {
      if (finished) return;
      finished = true;
      clearTimeout(timer);
      setListening(false);
      if (heard) latest.current.onHeard(heard);
      else latest.current.onProblem(problem || NOT_HEARD);
    };
    const close = () => { r.stop(); after(CLOSING_MS, () => { r.abort(); finish(); }); };

    r.onresult = (e: any) => {
      const words = Array.from(e.results, (result: any) => result[0].transcript.trim()).join(' ').trim();
      if (finished || !words || words === heard) return;
      heard = words;
      latest.current.onHearing(heard);
      after(PAUSE_MS, close); // Safari keeps listening until it is told to stop
    };
    r.onerror = (e: any) => { problem = PROBLEMS[e.error] ?? NOT_HEARD; };
    r.onend = finish;
    active.current = { stop: close };
    after(NOTHING_HEARD_MS, close);
    try {
      r.start();
      setListening(true);
    } catch {
      finish();
    }
  };
  const read = (text: string) => {
    speechSynthesis.cancel();
    const u = new SpeechSynthesisUtterance(text.replace(/₹(\d+)/g, '$1 rupees').replace(/[•⚠️×]/gu, ' '));
    u.lang = 'en-IN';
    speechSynthesis.speak(u);
  };
  return {
    canListen: Boolean(Recognition), listening, toggleMic, speaks,
    speak: (text: string) => { if (speaks) read(text); },
    toggleSpeech: () => {
      if (speaks) speechSynthesis.cancel();
      else read('Voice on'); // iPhones only speak later replies if the first words come from a tap
      setSpeaks(!speaks);
    },
  };
}
