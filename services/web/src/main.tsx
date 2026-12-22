import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { BrowserRouter } from 'react-router-dom';
import './styles/tailwind.css';
import './config/runtimeConfig';
import App from './App.tsx';
import { ActiveCaseProvider } from './lib/activeCase';
import { AuthProvider } from './context/AuthContext';
import { ThemeProvider } from './context/ThemeContext';

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    {/* Navigations must apply immediately, or an expired session skips its logout page. */}
    <BrowserRouter useTransitions={false}>
      <AuthProvider>
        <ThemeProvider>
          <ActiveCaseProvider>
            <App />
          </ActiveCaseProvider>
        </ThemeProvider>
      </AuthProvider>
    </BrowserRouter>
  </StrictMode>,
);
