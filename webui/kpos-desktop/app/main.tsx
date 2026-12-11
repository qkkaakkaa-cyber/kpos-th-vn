import { createRoot } from 'react-dom/client';
import '../shared/styles.css';
import './responsive.css';
import { App } from './App';

createRoot(document.getElementById('root')!).render(<App />);
