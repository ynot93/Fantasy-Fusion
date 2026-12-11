import React, { useEffect, useRef, useState } from 'react';
import { NavLink, useSearchParams } from 'react-router-dom';
import { motion } from 'framer-motion';
import { fantasyApi } from '../services/fantasyApi';
import { errorMessage } from '../services/http';
import { useAuth } from '../context/AuthContext';

type State = { kind: 'working' } | { kind: 'done' } | { kind: 'error'; message: string };

// Landing page for the confirmation link emailed at signup: /verify-email?token=...
const VerifyEmail: React.FC = () => {
  const [searchParams] = useSearchParams();
  const token = searchParams.get('token');
  const { isAuthenticated, refreshUser } = useAuth();
  const [state, setState] = useState<State>(
    token ? { kind: 'working' } : { kind: 'error', message: 'This confirmation link is missing its token.' },
  );
  // React StrictMode runs effects twice in development; confirm only once
  const started = useRef(false);

  useEffect(() => {
    if (!token || started.current) return;
    started.current = true;
    fantasyApi.verifyEmail(token)
      .then(async () => {
        // If this browser is logged in, pick up the now-verified user
        await refreshUser().catch(() => null);
        setState({ kind: 'done' });
      })
      .catch(err => setState({ kind: 'error', message: errorMessage(err, 'This confirmation link is invalid or has expired.') }));
  }, [token, refreshUser]);

  return (
    <motion.div initial={{ opacity: 0, y: 20 }} animate={{ opacity: 1, y: 0 }} className="max-w-md mx-auto mt-16">
      <div className="bg-brand-secondary/50 rounded-lg border border-brand-border shadow-xl p-8 text-center space-y-4">
        <h1 className="text-2xl font-bold text-white">Email confirmation</h1>
        {state.kind === 'working' && <p className="text-slate-300">Confirming your email address…</p>}
        {state.kind === 'done' && (
          <>
            <p className="text-green-400">Your email address is confirmed. You can now add funds to your wallet.</p>
            <NavLink to={isAuthenticated ? '/wallet' : '/login'} className="inline-block bg-brand-primary-accent text-white font-bold py-2 px-6 rounded-lg">
              {isAuthenticated ? 'Go to my wallet' : 'Log in'}
            </NavLink>
          </>
        )}
        {state.kind === 'error' && (
          <>
            <p className="text-red-400">{state.message}</p>
            <p className="text-slate-400 text-sm">You can request a new link from your profile page.</p>
            <NavLink to={isAuthenticated ? '/profile' : '/login'} className="inline-block bg-brand-secondary text-white font-bold py-2 px-6 rounded-lg border border-brand-border">
              {isAuthenticated ? 'Go to my profile' : 'Log in'}
            </NavLink>
          </>
        )}
      </div>
    </motion.div>
  );
};

export default VerifyEmail;
