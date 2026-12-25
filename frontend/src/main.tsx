import { createRoot } from 'react-dom/client';
import { ApplicationShell } from './components/ApplicationShell.tsx';
import './theme/reference.css';
import './theme/app.css';
import './theme/calm.css';

createRoot(document.getElementById('root')!).render(<ApplicationShell />);
