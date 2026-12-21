import { useRef, useState } from 'react';

const Recognition = (window as any).SpeechRecognition ?? (window as any).webkitSpeechRecognition;

/** Speech in and out through the browser. Indian English also copes well with Hinglish. */
export function useVoice(onHeard: (text: string) => void, onProblem: (message: string) => void) {
  const [listening, setListening] = useState(false);
  const [speaks, setSpeaks] = useState(false);
  const active = useRef<any>(null);

  const toggleMic = () => {
    if (listening) return active.current?.stop();
    speechSynthesis.cancel();
    const r = new Recognition();
    active.current = r;
    r.lang = 'en-IN';
    r.onresult = (e: any) => onHeard(e.results[0][0].transcript);
    r.onerror = (e: any) => {
      if (e.error === 'not-allowed') onProblem('Allow the microphone in your browser to speak your order.');
      else if (e.error !== 'aborted') onProblem("I didn't catch that. Try again, or type it.");
    };
    r.onend = () => setListening(false);
    r.start();
    setListening(true);
  };
  const speak = (text: string) => {
    if (!speaks) return;
    speechSynthesis.cancel();
    const u = new SpeechSynthesisUtterance(text.replace(/₹(\d+)/g, '$1 rupees').replace(/[•⚠️×]/gu, ' '));
    u.lang = 'en-IN';
    speechSynthesis.speak(u);
  };
  return {
    canListen: Boolean(Recognition), listening, toggleMic, speak, speaks,
    toggleSpeech: () => { speechSynthesis.cancel(); setSpeaks(!speaks); },
  };
}
