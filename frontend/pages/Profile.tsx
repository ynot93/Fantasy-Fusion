import React, { useState } from 'react';
import { NavLink } from 'react-router-dom';
import { motion } from 'framer-motion';
import { fantasyApi } from '../services/fantasyApi';
import { errorMessage } from '../services/http';
import { useAuth } from '../context/AuthContext';
import { CheckCircleIcon, AlertTriangleIcon } from '../components/Icons';

const pageVariants = {
  initial: { opacity: 0, y: 20 },
  in: { opacity: 1, y: 0 },
  out: { opacity: 0, y: -20 },
};

// Accepts what people actually type (0712 345 678, +254712345678, 254712345678)
// and returns the 2547XXXXXXXX form the backend stores, or null if it isn't a Kenyan mobile.
export function normalizeKenyanPhone(input: string): string | null {
  const digits = input.replace(/[\s\-()+]/g, '');
  let normalized = digits;
  if (/^0[17]\d{8}$/.test(digits)) normalized = `254${digits.slice(1)}`;
  else if (/^[17]\d{8}$/.test(digits)) normalized = `254${digits}`;
  return /^254[17]\d{8}$/.test(normalized) ? normalized : null;
}

const Status: React.FC<{ ok: boolean; okText: string; pendingText: string }> = ({ ok, okText, pendingText }) => (
  <span className={`inline-flex items-center gap-2 text-sm font-medium ${ok ? 'text-green-400' : 'text-yellow-400'}`}>
    {ok ? <CheckCircleIcon className="w-4 h-4" /> : <AlertTriangleIcon className="w-4 h-4" />}
    {ok ? okText : pendingText}
  </span>
);

const Section: React.FC<{ title: string; children: React.ReactNode }> = ({ title, children }) => (
  <section className="bg-brand-secondary/50 rounded-lg border border-brand-border p-6 space-y-4">
    <h2 className="text-xl font-bold text-white">{title}</h2>
    {children}
  </section>
);

const inputClass = 'block w-full bg-brand-dark border border-brand-border rounded-md shadow-sm py-2 px-3 text-white focus:outline-none focus:ring-brand-primary-accent focus:border-brand-primary-accent';
const buttonClass = 'bg-brand-primary-accent text-white font-bold py-2 px-5 rounded-lg disabled:opacity-60';

const Profile: React.FC = () => {
  const { user, setUser } = useAuth();
  const [phone, setPhone] = useState(user?.phoneNumber ?? '');
  const [phoneMessage, setPhoneMessage] = useState<{ ok: boolean; text: string } | null>(null);
  const [isSavingPhone, setIsSavingPhone] = useState(false);
  const [emailMessage, setEmailMessage] = useState<{ ok: boolean; text: string } | null>(null);
  const [isSendingEmail, setIsSendingEmail] = useState(false);
  const [resetMessage, setResetMessage] = useState<string | null>(null);

  if (!user) return null;

  const savePhone = async (e: React.FormEvent) => {
    e.preventDefault();
    const normalized = normalizeKenyanPhone(phone);
    if (!normalized) {
      setPhoneMessage({ ok: false, text: 'Enter a Safaricom mobile number, e.g. 0712 345 678.' });
      return;
    }
    setIsSavingPhone(true);
    try {
      const updated = await fantasyApi.updatePhoneNumber(normalized);
      setUser(updated);
      setPhone(updated.phoneNumber ?? '');
      setPhoneMessage({ ok: true, text: 'M-Pesa number saved.' });
    } catch (err) {
      setPhoneMessage({ ok: false, text: errorMessage(err, 'Could not save that number.') });
    } finally {
      setIsSavingPhone(false);
    }
  };

  const resendEmail = async () => {
    setIsSendingEmail(true);
    const result = await fantasyApi.resendVerificationEmail();
    setIsSendingEmail(false);
    setEmailMessage({ ok: result.success, text: result.message });
  };

  const sendPasswordReset = async () => {
    try {
      await fantasyApi.requestPasswordReset(user.email);
      setResetMessage(`We've emailed a password reset link to ${user.email}.`);
    } catch (err) {
      setResetMessage(errorMessage(err, 'Could not send the reset link. Try again later.'));
    }
  };

  return (
    <motion.div initial="initial" animate="in" exit="out" variants={pageVariants} transition={{ duration: 0.5 }} className="max-w-3xl">
      <h1 className="text-4xl font-bold text-white mb-8">Profile & Settings</h1>
      <div className="space-y-6">
        <Section title="Account">
          <dl className="grid grid-cols-1 sm:grid-cols-2 gap-4 text-sm">
            <div>
              <dt className="text-slate-400">Email</dt>
              <dd className="text-white font-medium break-all">{user.email}</dd>
            </div>
            <div>
              <dt className="text-slate-400">Username</dt>
              <dd className="text-white font-medium">{user.username}</dd>
            </div>
          </dl>
          <div className="flex flex-wrap items-center gap-4">
            <Status ok={user.emailVerified} okText="Email confirmed" pendingText="Email not confirmed yet" />
            {!user.emailVerified && (
              <button onClick={resendEmail} disabled={isSendingEmail} className="text-sm font-medium text-brand-primary-accent hover:underline disabled:opacity-60">
                {isSendingEmail ? 'Sending…' : 'Send the confirmation link again'}
              </button>
            )}
          </div>
          {!user.emailVerified && <p className="text-sm text-slate-400">You need a confirmed email address before you can add funds.</p>}
          {emailMessage && <p className={`text-sm ${emailMessage.ok ? 'text-green-400' : 'text-red-400'}`}>{emailMessage.text}</p>}
        </Section>

        <Section title="M-Pesa number">
          <p className="text-sm text-slate-400">Deposits are requested from this number and withdrawals are always sent to it.</p>
          <form onSubmit={savePhone} className="flex flex-col sm:flex-row gap-3">
            <label htmlFor="phone" className="sr-only">M-Pesa phone number</label>
            <input id="phone" type="tel" inputMode="tel" autoComplete="tel" value={phone} onChange={e => setPhone(e.target.value)} placeholder="0712 345 678" className={inputClass} required />
            <button type="submit" disabled={isSavingPhone} className={buttonClass}>{isSavingPhone ? 'Saving…' : 'Save'}</button>
          </form>
          {phoneMessage && <p className={`text-sm ${phoneMessage.ok ? 'text-green-400' : 'text-red-400'}`}>{phoneMessage.text}</p>}
        </Section>

        <Section title="FPL team">
          {user.fplManagerId === null ? (
            <Status ok={false} okText="" pendingText="No FPL team linked" />
          ) : (
            <div className="flex flex-wrap items-center gap-4">
              <span className="text-sm text-slate-300">Manager ID <span className="text-white font-medium">{user.fplManagerId}</span></span>
              <Status ok={user.fplVerified} okText="Ownership verified" pendingText="Ownership not verified yet" />
            </div>
          )}
          {!user.fplVerified && <p className="text-sm text-slate-400">A verified FPL team is required to join leagues with an entry fee.</p>}
          <NavLink to="/link-fpl" className="inline-block text-sm font-medium text-brand-primary-accent hover:underline">
            {user.fplManagerId === null ? 'Link your FPL team' : user.fplVerified ? 'Link a different team' : 'Finish verifying your team'}
          </NavLink>
        </Section>

        <Section title="Password">
          <p className="text-sm text-slate-400">We'll email you a link to choose a new password. Changing it signs you out everywhere.</p>
          <button onClick={sendPasswordReset} className="bg-brand-secondary text-white font-bold py-2 px-5 rounded-lg border border-brand-border">Email me a reset link</button>
          {resetMessage && <p className="text-sm text-slate-300">{resetMessage}</p>}
        </Section>
      </div>
    </motion.div>
  );
};

export default Profile;
