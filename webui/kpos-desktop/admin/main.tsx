import { createRoot } from 'react-dom/client';
import '../shared/styles.css';
import './responsive.css';
import { AdminApp } from './App';
import { LiveAdminApp } from './LiveApp';

createRoot(document.getElementById('root')!).render(__MOCK__ ? <AdminApp /> : <LiveAdminApp />);
