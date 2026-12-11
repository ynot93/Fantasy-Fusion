
import React, { useState, useEffect, useCallback } from 'react';
import { NavLink } from 'react-router-dom';
// FIX: Import `Variants` from `framer-motion` to correctly type animation variants.
import { motion, Variants } from 'framer-motion';
import { fantasyApi } from '../services/fantasyApi';
import { Transaction } from '../types';
import { DollarSignIcon, WalletIcon, HourglassIcon, CheckCircleIcon, PlusIcon } from '../components/Icons';
import Modal from '../components/Modal';
import { useAuth } from '../context/AuthContext';

const pageVariants = {
  initial: { opacity: 0, y: 20 },
  in: { opacity: 1, y: 0 },
  out: { opacity: 0, y: -20 },
};

// FIX: Explicitly type `cardVariants` with `Variants` to resolve type incompatibility.
const cardVariants: Variants = {
  hidden: { opacity: 0, y: 20 },
  visible: (i: number) => ({
    opacity: 1,
    y: 0,
    transition: {
      delay: i * 0.1,
      duration: 0.5,
      ease: 'easeOut',
    },
  }),
};

const TransactionRow: React.FC<{ transaction: Transaction; index: number }> = ({ transaction, index }) => {
  const { date, description, amount, status } = transaction;
  const isCredit = amount > 0;
  const dateObj = new Date(date);
  const formattedDate = dateObj.toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' });

  const statusInfo = {
    Completed: { icon: CheckCircleIcon, color: 'text-green-400' },
    Pending: { icon: HourglassIcon, color: 'text-yellow-400' },
    'Awaiting approval': { icon: HourglassIcon, color: 'text-yellow-400' },
    Failed: { icon: CheckCircleIcon, color: 'text-red-400' }, // using CheckCircle as a placeholder for failed icon
  };
  
  const StatusIcon = statusInfo[status].icon;

  return (
    <motion.tr 
      variants={{ hidden: { opacity: 0 }, visible: { opacity: 1 } }}
      initial="hidden"
      animate="visible"
      transition={{ delay: index * 0.05 }}
      className="border-b border-brand-border last:border-b-0"
    >
      <td className="py-4 pl-4 pr-3 text-sm sm:pl-6">
        <div className="font-medium text-white">{description}</div>
        <div className="text-slate-400">{formattedDate}</div>
      </td>
      <td className={`whitespace-nowrap px-3 py-4 text-sm font-medium ${isCredit ? 'text-green-400' : 'text-red-400'}`}>
        {isCredit ? '+' : '-'} Ksh {Math.abs(amount).toLocaleString()}
      </td>
      <td className="whitespace-nowrap px-3 py-4 text-sm">
        <div className={`inline-flex items-center gap-2 ${statusInfo[status].color}`}>
            <StatusIcon className="w-4 h-4" />
            <span>{status}</span>
        </div>
      </td>
    </motion.tr>
  );
};

const Wallet: React.FC = () => {
  const { user } = useAuth();
  const [balance, setBalance] = useState(0);
  const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);
  const [transactions, setTransactions] = useState<Transaction[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [isDepositOpen, setIsDepositOpen] = useState(false);
  const [isWithdrawOpen, setIsWithdrawOpen] = useState(false);
  const [depositAmount, setDepositAmount] = useState(100);
  const [withdrawAmount, setWithdrawAmount] = useState(100);
  const [isSubmitting, setIsSubmitting] = useState(false);

  const fetchData = useCallback(async () => {
    setIsLoading(true);
    const [walletDetails, transactionHistory] = await Promise.all([
      fantasyApi.getWalletDetails(),
      fantasyApi.getTransactions(),
    ]);
    setBalance(walletDetails.currentBalance);
    setTransactions(transactionHistory);
    setIsLoading(false);
  }, []);

  useEffect(() => {
    fetchData();
  }, [fetchData]);

  const handleDeposit = async (e: React.FormEvent) => {
    e.preventDefault();
    setIsSubmitting(true);
    const result = await fantasyApi.deposit(depositAmount);
    setIsSubmitting(false);
    setNotice({ ok: result.success, text: result.message });
    setIsDepositOpen(false);
    if (result.success) fetchData();
  };

  const handleWithdraw = async (e: React.FormEvent) => {
    e.preventDefault();
    setIsSubmitting(true);
    const result = await fantasyApi.withdraw(withdrawAmount);
    setIsSubmitting(false);
    setNotice({ ok: result.success, text: result.message });
    setIsWithdrawOpen(false);
    if (result.success) fetchData();
  };

  // A deposit is only credited once M-Pesa confirms it, which happens after the
  // user enters their PIN. While any transaction is pending, keep the page current.
  const hasPending = transactions.some(tx => tx.status === 'Pending');
  useEffect(() => {
    if (!hasPending) return;
    const timer = setInterval(fetchData, 10000);
    return () => clearInterval(timer);
  }, [hasPending, fetchData]);

  const pendingTotal = transactions
    .filter(tx => tx.type === 'withdrawal' && (tx.status === 'Pending' || tx.status === 'Awaiting approval'))
    .reduce((sum, tx) => sum + Math.abs(tx.amount), 0);
  const needsPhone = !user?.phoneNumber;
  const needsEmail = !user?.emailVerified;

  if (isLoading) {
    return <div className="text-center p-10">Loading wallet details...</div>;
  }

  return (
    <motion.div initial="initial" animate="in" exit="out" variants={pageVariants} transition={{ duration: 0.5 }}>
      <h1 className="text-4xl font-bold text-white mb-8">My Wallet</h1>
      
      {/* Overview Cards */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-6 mb-8">
        <motion.div custom={0} variants={cardVariants} initial="hidden" animate="visible" className="bg-brand-secondary/50 rounded-xl p-6 border border-brand-border">
          <div className="flex items-center gap-4 mb-4">
            <WalletIcon className="w-6 h-6 text-brand-primary-accent" />
            <h2 className="text-lg font-semibold text-slate-300">Current Balance</h2>
          </div>
          <p className="text-4xl font-bold text-white">Ksh {balance.toLocaleString()}</p>
          <p className="text-sm text-slate-400 mt-1">Available for joining leagues and withdrawals.</p>
        </motion.div>
        <motion.div custom={1} variants={cardVariants} initial="hidden" animate="visible" className="bg-brand-secondary/50 rounded-xl p-6 border border-brand-border">
          <div className="flex items-center gap-4 mb-4">
            <HourglassIcon className="w-6 h-6 text-brand-secondary-accent" />
            <h2 className="text-lg font-semibold text-slate-300">Withdrawals in Progress</h2>
          </div>
          <p className="text-4xl font-bold text-white">Ksh {pendingTotal.toLocaleString()}</p>
          <p className="text-sm text-slate-400 mt-1">Already taken from your balance and on its way to M-Pesa.</p>
        </motion.div>
      </div>

      {(needsPhone || needsEmail) && (
        <div className="mb-6 rounded-lg border border-yellow-500/50 bg-yellow-500/10 p-4 text-sm text-yellow-200 space-y-1">
          {needsEmail && <p>Confirm your email address before adding funds — check your inbox for the link we sent.</p>}
          {needsPhone && <p>Add your M-Pesa number before adding or withdrawing funds.</p>}
          <NavLink to="/profile" className="inline-block font-semibold text-brand-primary-accent hover:underline">Go to my profile</NavLink>
        </div>
      )}
      {notice && (
        <div role="status" className={`mb-6 rounded-lg border p-4 text-sm ${notice.ok ? 'border-green-500/50 bg-green-500/10 text-green-200' : 'border-red-500/50 bg-red-500/10 text-red-200'}`}>
          {notice.text}
        </div>
      )}

      {/* Actions */}
      <div className="flex flex-wrap gap-4 mb-8">
        <motion.button onClick={() => setIsDepositOpen(true)} disabled={needsPhone || needsEmail} whileHover={{ scale: 1.05 }} whileTap={{ scale: 0.95 }} className="flex items-center gap-2 bg-gradient-to-r from-green-500 to-emerald-600 text-white font-bold py-3 px-6 rounded-lg shadow-lg disabled:opacity-50 disabled:cursor-not-allowed">
            <PlusIcon className="w-5 h-5"/> Add Funds
        </motion.button>
        <motion.button onClick={() => setIsWithdrawOpen(true)} disabled={needsPhone} whileHover={{ scale: 1.05 }} whileTap={{ scale: 0.95 }} className="flex items-center gap-2 bg-brand-secondary text-white font-bold py-3 px-6 rounded-lg border border-brand-border disabled:opacity-50 disabled:cursor-not-allowed">
            <DollarSignIcon className="w-5 h-5"/> Withdraw
        </motion.button>
      </div>

      {/* Transaction History */}
      <div>
        <h2 className="text-2xl font-bold text-white mb-4">Transaction History</h2>
        <div className="bg-brand-secondary/50 rounded-lg border border-brand-border overflow-hidden">
            <div className="overflow-x-auto">
                <table className="min-w-full">
                    <thead className="bg-brand-dark/30">
                        <tr>
                            <th scope="col" className="py-3.5 pl-4 pr-3 text-left text-sm font-semibold text-white sm:pl-6">Details</th>
                            <th scope="col" className="px-3 py-3.5 text-left text-sm font-semibold text-white">Amount</th>
                            <th scope="col" className="px-3 py-3.5 text-left text-sm font-semibold text-white">Status</th>
                        </tr>
                    </thead>
                    <tbody className="bg-brand-secondary/50">
                        {transactions.map((tx, index) => (
                           <TransactionRow key={tx.id} transaction={tx} index={index} />
                        ))}
                    </tbody>
                </table>
            </div>
        </div>
      </div>

      <Modal title="Add Funds via M-Pesa" isOpen={isDepositOpen} onClose={() => setIsDepositOpen(false)}>
        <form onSubmit={handleDeposit} className="space-y-4">
          <div>
            <label htmlFor="depositAmount" className="block text-sm font-medium text-slate-300">Amount (Ksh)</label>
            <input
              type="number"
              id="depositAmount"
              value={depositAmount}
              min={10}
              step={1}
              onChange={(e) => setDepositAmount(Number(e.target.value))}
              className="mt-1 block w-full bg-brand-dark border border-brand-border rounded-md shadow-sm py-2 px-3 text-white focus:outline-none focus:ring-brand-primary-accent focus:border-brand-primary-accent"
              required
            />
          </div>
          <p className="text-sm text-slate-400">We'll send an M-Pesa prompt to <span className="text-white font-medium">{user?.phoneNumber}</span>. Enter your PIN there to complete the deposit.</p>
          <motion.button
            type="submit"
            disabled={isSubmitting}
            whileHover={{ scale: isSubmitting ? 1 : 1.02 }}
            whileTap={{ scale: isSubmitting ? 1 : 0.98 }}
            className="w-full flex justify-center items-center bg-gradient-to-r from-green-500 to-emerald-600 text-white font-bold py-3 px-6 rounded-lg shadow-lg disabled:opacity-60"
          >
            {isSubmitting ? 'Processing…' : 'Deposit with M-Pesa'}
          </motion.button>
        </form>
      </Modal>

      <Modal title="Withdraw to M-Pesa" isOpen={isWithdrawOpen} onClose={() => setIsWithdrawOpen(false)}>
        <form onSubmit={handleWithdraw} className="space-y-4">
          <div>
            <label htmlFor="withdrawAmount" className="block text-sm font-medium text-slate-300">Amount (Ksh)</label>
            <input
              type="number"
              id="withdrawAmount"
              value={withdrawAmount}
              min={10}
              max={balance}
              step={1}
              onChange={(e) => setWithdrawAmount(Number(e.target.value))}
              className="mt-1 block w-full bg-brand-dark border border-brand-border rounded-md shadow-sm py-2 px-3 text-white focus:outline-none focus:ring-brand-primary-accent focus:border-brand-primary-accent"
              required
            />
          </div>
          <p className="text-sm text-slate-400">Sent to your M-Pesa number <span className="text-white font-medium">{user?.phoneNumber}</span>. You can change it on your profile.</p>
          <motion.button
            type="submit"
            disabled={isSubmitting}
            whileHover={{ scale: isSubmitting ? 1 : 1.02 }}
            whileTap={{ scale: isSubmitting ? 1 : 0.98 }}
            className="w-full flex justify-center items-center bg-brand-secondary text-white font-bold py-3 px-6 rounded-lg border border-brand-border disabled:opacity-60"
          >
            {isSubmitting ? 'Processing…' : 'Request Withdrawal'}
          </motion.button>
        </form>
      </Modal>
    </motion.div>
  );
};

export default Wallet;