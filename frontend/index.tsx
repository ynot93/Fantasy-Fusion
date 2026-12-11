
import React from 'react';
import ReactDOM from 'react-dom/client';
import { HashRouter } from 'react-router-dom';
import App from './App';
import './index.css';
import { AuthProvider } from './context/AuthContext';

// Emailed links look like /l/<route>#token=… so that the mobile apps can claim
// them (app links match on path, not on the hash). In a browser, turn one into
// the hash route the router understands: /#/<route>?token=…
const emailedLink = window.location.pathname.match(/^\/l\/([a-z-]+)\/?$/);
if (emailedLink) {
  const token = new URLSearchParams(window.location.hash.slice(1)).get('token');
  const query = token ? `?token=${encodeURIComponent(token)}` : '';
  window.location.replace(`/#/${emailedLink[1]}${query}`);
}

const rootElement = document.getElementById('root');
if (!rootElement) {
  throw new Error("Could not find root element to mount to");
}

const root = ReactDOM.createRoot(rootElement);
root.render(
  <React.StrictMode>
    <HashRouter>
      <AuthProvider>
        <App />
      </AuthProvider>
    </HashRouter>
  </React.StrictMode>
);
