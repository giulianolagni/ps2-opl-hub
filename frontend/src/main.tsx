import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { App } from './App';
import { ToastProvider } from './components/Toast';
import { EventsProvider } from './hooks/useEvents';
import './index.css';

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <EventsProvider>
      <ToastProvider>
        <App />
      </ToastProvider>
    </EventsProvider>
  </StrictMode>,
);
