import '@fontsource-variable/bricolage-grotesque';
import '@fontsource/dm-mono/400.css';
import '@fontsource/dm-mono/500.css';
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { App } from './App.js';
import { GroupPage } from './Group.js';
import './styles.css';

const group = /^\/g\/([\w-]+)$/.exec(location.pathname)?.[1];
createRoot(document.getElementById('root')!).render(<StrictMode>{group ? <GroupPage code={group} /> : <App />}</StrictMode>);
