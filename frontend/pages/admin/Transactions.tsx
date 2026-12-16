import React, { useState, useEffect, useMemo, useCallback } from 'react';
import { motion } from 'framer-motion';
import { AdminTransaction, FinanceSummary, Transaction } from '../../types';
import { fantasyApi } from '../../services/fantasyApi';
import StatCard from '../../components/admin/StatCard';
import { DollarSignIcon, TrophyIcon, UsersIcon, WalletIcon } from '../../components/Icons';
import { useAuth } from '../../context/AuthContext';

const pageVariants = {
  initial: { opacity: 0, y: 20 },
  in: { opacity: 1, y: 0 },
  out: { opacity: 0, y: -20 },
};

const statusColors: Record<Transaction['status'], string> = {
  Completed: 'bg-green-500/20 text-green-300',
  Pending: 'bg-yellow-500/20 text-yellow-300',
  'Awaiting approval': 'bg-orange-500/20 text-orange-300',
  Failed: 'bg-red-500/20 text-red-300',
};

const typeColors: Record<Transaction['type'], string> = {
    deposit: 'text-green-400',
    winnings: 'text-green-400',
    withdrawal: 'text-red-400',
    entry_fee: 'text-red-400',
    house_fee: 'text-red-400',
    adjustment: 'text-slate-300',
};

const ksh = (n: number) => `Ksh ${n.toLocaleString()}`;

// Matches the API: a pending withdrawal can be settled by hand once M-Pesa has
// timed out on it or no result has arrived for this long.
const STUCK_AFTER_MS = 30 * 60 * 1000;
const isStuckWithdrawal = (tx: AdminTransaction) =>
    tx.type === 'withdrawal' && tx.status === 'Pending' &&
    ((tx.note ?? '').toLowerCase().includes('timed out') || Date.now() - new Date(tx.date).getTime() > STUCK_AFTER_MS);

const Transactions: React.FC = () => {
    const { user: admin } = useAuth();
    const [summary, setSummary] = useState<FinanceSummary | null>(null);
    const [transactions, setTransactions] = useState<AdminTransaction[]>([]);
    const [isLoading, setIsLoading] = useState(true);
    const [loadError, setLoadError] = useState(false);
    const [busyId, setBusyId] = useState<string | null>(null);
    const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);

    const [searchTerm, setSearchTerm] = useState('');
    const [statusFilter, setStatusFilter] = useState<Transaction['status'] | 'All'>('All');
    const [typeFilter, setTypeFilter] = useState<Transaction['type'] | 'All'>('All');

    const fetchData = useCallback(async () => {
        try {
            const [summaryData, transactionsData] = await Promise.all([
                fantasyApi.getFinancialSummary(),
                fantasyApi.getAdminTransactions(),
            ]);
            setSummary(summaryData);
            setTransactions(transactionsData);
            setLoadError(false);
        } catch {
            setLoadError(true);
        } finally {
            setIsLoading(false);
        }
    }, []);

    useEffect(() => {
        fetchData();
    }, [fetchData]);

    const filteredTransactions = useMemo(() => {
        const term = searchTerm.toLowerCase();
        return transactions
            .filter(tx => statusFilter === 'All' || tx.status === statusFilter)
            .filter(tx => typeFilter === 'All' || tx.type === typeFilter)
            .filter(tx =>
                tx.user.name.toLowerCase().includes(term) ||
                tx.user.email.toLowerCase().includes(term) ||
                tx.description.toLowerCase().includes(term)
            );
    }, [transactions, searchTerm, statusFilter, typeFilter]);

    const awaitingApproval = useMemo(() => transactions.filter(tx => tx.status === 'Awaiting approval'), [transactions]);
    const isSuperAdmin = admin?.role === 'super_admin';
    const stuck = useMemo(() => (isSuperAdmin ? transactions.filter(isStuckWithdrawal) : []), [transactions, isSuperAdmin]);

    const handleApprove = async (tx: AdminTransaction) => {
        if (!window.confirm(`Send ${ksh(Math.abs(tx.amount))} to ${tx.destination} for ${tx.user.name}? This cannot be undone.`)) return;
        setBusyId(tx.id);
        const result = await fantasyApi.approveWithdrawal(tx.id);
        setBusyId(null);
        setNotice({ ok: result.success, text: result.message });
        fetchData();
    };

    const handleReject = async (tx: AdminTransaction) => {
        const reason = window.prompt(`Why is this withdrawal for ${tx.user.name} being rejected? The funds return to their wallet.`);
        if (reason === null) return;
        if (reason.trim().length < 5) {
            setNotice({ ok: false, text: 'Give a reason of at least 5 characters.' });
            return;
        }
        setBusyId(tx.id);
        const result = await fantasyApi.rejectWithdrawal(tx.id, reason.trim());
        setBusyId(null);
        setNotice({ ok: result.success, text: result.message });
        fetchData();
    };

    const handleSettle = async (tx: AdminTransaction, outcome: 'paid' | 'refunded') => {
        const question = outcome === 'paid'
            ? `You found this ${ksh(Math.abs(tx.amount))} payment to ${tx.destination} on the M-Pesa statement. Enter the M-Pesa receipt number or a note:`
            : `You confirmed on the M-Pesa statement that ${ksh(Math.abs(tx.amount))} was NOT sent to ${tx.destination}. The funds go back to ${tx.user.name}'s wallet; if the money did go out, they are paid twice. Enter a note:`;
        const note = window.prompt(question);
        if (note === null) return;
        if (note.trim().length < 5) {
            setNotice({ ok: false, text: 'Give a note of at least 5 characters.' });
            return;
        }
        setBusyId(tx.id);
        const result = await fantasyApi.settleWithdrawal(tx.id, outcome, note.trim());
        setBusyId(null);
        setNotice({ ok: result.success, text: result.message });
        fetchData();
    };

    if (isLoading) {
        return <div>Loading financial data...</div>;
    }
    if (loadError || !summary) {
        return <div className="text-red-400">Could not load financial data. Check that the API is reachable.</div>;
    }

    const statCards = [
        { title: 'Deposits Received', value: ksh(summary.deposits), icon: DollarSignIcon, color: 'bg-green-500/20 text-green-400' },
        { title: 'Withdrawals Paid', value: ksh(summary.withdrawals), icon: WalletIcon, color: 'bg-red-500/20 text-red-400' },
        { title: 'Platform Fees Collected', value: ksh(summary.houseCut), icon: UsersIcon, color: 'bg-yellow-500/20 text-yellow-400' },
        { title: 'Winnings Paid Out', value: ksh(summary.payouts), icon: TrophyIcon, color: 'bg-brand-secondary-accent/20 text-brand-secondary-accent' },
    ];
    // What came in and hasn't left, versus what the books say is being held.
    const cashHeld = summary.deposits - summary.withdrawals;
    const owed = summary.walletsTotal + summary.potsTotal + summary.houseCut;

    return (
        <motion.div initial="initial" animate="in" exit="out" variants={pageVariants} transition={{ duration: 0.5 }}>
            <h1 className="text-4xl font-bold text-white mb-8">Transactions & Finance</h1>

            <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-6 mb-6">
                {statCards.map((card, index) => (
                    <StatCard key={card.title} index={index} title={card.title} value={card.value} icon={card.icon} color={card.color} />
                ))}
            </div>

            <div className="mb-10 bg-brand-secondary/50 rounded-lg border border-brand-border p-4 text-sm text-slate-300 grid grid-cols-1 md:grid-cols-3 gap-4">
                <div><p className="text-slate-400">Held for users (wallets)</p><p className="text-white font-semibold">{ksh(summary.walletsTotal)}</p></div>
                <div><p className="text-slate-400">Held in league prize pools</p><p className="text-white font-semibold">{ksh(summary.potsTotal)}</p></div>
                <div>
                    <p className="text-slate-400">Deposits less withdrawals vs. total held</p>
                    <p className={`font-semibold ${cashHeld === owed ? 'text-green-400' : 'text-yellow-400'}`}>{ksh(cashHeld)} vs. {ksh(owed)}</p>
                    {cashHeld !== owed && <p className="text-xs text-slate-400">A gap is expected from admin balance adjustments and withdrawals in flight ({summary.pendingWithdrawals} pending); anything else needs investigating.</p>}
                </div>
            </div>

            {notice && (
                <div role="status" className={`mb-6 rounded-lg border p-4 text-sm ${notice.ok ? 'border-green-500/50 bg-green-500/10 text-green-200' : 'border-red-500/50 bg-red-500/10 text-red-200'}`}>
                    {notice.text}
                </div>
            )}

            {awaitingApproval.length > 0 && (
                <section className="mb-10">
                    <h2 className="text-2xl font-bold text-white mb-4">Withdrawals Awaiting Approval ({awaitingApproval.length})</h2>
                    <div className="space-y-3">
                        {awaitingApproval.map(tx => (
                            <div key={tx.id} className="bg-brand-secondary/50 rounded-lg border border-orange-500/40 p-4 flex flex-wrap items-center gap-4 justify-between">
                                <div>
                                    <p className="font-semibold text-white">{tx.user.name} <span className="text-slate-400 font-normal">· {tx.user.email}</span></p>
                                    <p className="text-sm text-slate-300">{ksh(Math.abs(tx.amount))} to {tx.destination ?? 'unknown number'} · requested {new Date(tx.date).toLocaleString()}</p>
                                </div>
                                {tx.user.id === admin?.id ? (
                                    <p className="text-sm text-slate-400">Your own withdrawal — another admin must review it.</p>
                                ) : (
                                    <div className="flex gap-3">
                                        <button onClick={() => handleReject(tx)} disabled={busyId === tx.id} className="bg-brand-secondary border border-brand-border text-white font-semibold py-2 px-4 rounded-lg disabled:opacity-50">Reject</button>
                                        <button onClick={() => handleApprove(tx)} disabled={busyId === tx.id} className="bg-green-600/80 hover:bg-green-700 border border-green-500 text-white font-semibold py-2 px-4 rounded-lg disabled:opacity-50">
                                            {busyId === tx.id ? 'Working…' : 'Approve & send'}
                                        </button>
                                    </div>
                                )}
                            </div>
                        ))}
                    </div>
                </section>
            )}

            {stuck.length > 0 && (
                <section className="mb-10">
                    <h2 className="text-2xl font-bold text-white mb-2">Stuck Withdrawals ({stuck.length})</h2>
                    <p className="text-sm text-slate-400 mb-4">M-Pesa never confirmed these. Look each one up on the M-Pesa statement before settling it.</p>
                    <div className="space-y-3">
                        {stuck.map(tx => (
                            <div key={tx.id} className="bg-brand-secondary/50 rounded-lg border border-red-500/40 p-4 flex flex-wrap items-center gap-4 justify-between">
                                <div>
                                    <p className="font-semibold text-white">{tx.user.name} <span className="text-slate-400 font-normal">· {tx.user.email}</span></p>
                                    <p className="text-sm text-slate-300">{ksh(Math.abs(tx.amount))} to {tx.destination ?? 'unknown number'} · requested {new Date(tx.date).toLocaleString()}</p>
                                    {tx.note && <p className="text-xs text-slate-400">{tx.note}</p>}
                                </div>
                                {tx.user.id === admin?.id ? (
                                    <p className="text-sm text-slate-400">Your own withdrawal — another super admin must settle it.</p>
                                ) : (
                                    <div className="flex gap-3">
                                        <button onClick={() => handleSettle(tx, 'refunded')} disabled={busyId === tx.id} className="bg-brand-secondary border border-brand-border text-white font-semibold py-2 px-4 rounded-lg disabled:opacity-50">Not paid: refund</button>
                                        <button onClick={() => handleSettle(tx, 'paid')} disabled={busyId === tx.id} className="bg-green-600/80 hover:bg-green-700 border border-green-500 text-white font-semibold py-2 px-4 rounded-lg disabled:opacity-50">
                                            {busyId === tx.id ? 'Working…' : 'Paid on M-Pesa'}
                                        </button>
                                    </div>
                                )}
                            </div>
                        ))}
                    </div>
                </section>
            )}

            <h2 className="text-2xl font-bold text-white mb-4">All Transactions</h2>
            <div className="mb-6 flex flex-wrap gap-4 items-center bg-brand-secondary/50 p-4 rounded-lg border border-brand-border">
                <input
                  type="text"
                  aria-label="Search transactions"
                  placeholder="Search user, email or description..."
                  value={searchTerm}
                  onChange={(e) => setSearchTerm(e.target.value)}
                  className="flex-grow bg-brand-dark border border-brand-border rounded-md shadow-sm py-2 px-3 text-white focus:outline-none focus:ring-brand-primary-accent focus:border-brand-primary-accent"
                />
                 <select aria-label="Filter by type" value={typeFilter} onChange={e => setTypeFilter(e.target.value as Transaction['type'] | 'All')} className="bg-brand-dark border border-brand-border rounded-md py-2 px-3 text-white focus:outline-none focus:ring-brand-primary-accent focus:border-brand-primary-accent">
                    <option value="All">All Types</option>
                    <option value="deposit">Deposit</option>
                    <option value="withdrawal">Withdrawal</option>
                    <option value="entry_fee">Entry Fee</option>
                    <option value="winnings">Winnings</option>
                    <option value="adjustment">Adjustment</option>
                </select>
                <select aria-label="Filter by status" value={statusFilter} onChange={e => setStatusFilter(e.target.value as Transaction['status'] | 'All')} className="bg-brand-dark border border-brand-border rounded-md py-2 px-3 text-white focus:outline-none focus:ring-brand-primary-accent focus:border-brand-primary-accent">
                    <option value="All">All Statuses</option>
                    <option value="Completed">Completed</option>
                    <option value="Pending">Pending</option>
                    <option value="Awaiting approval">Awaiting approval</option>
                    <option value="Failed">Failed</option>
                </select>
            </div>

             <div className="overflow-x-auto bg-brand-secondary/50 rounded-lg border border-brand-border">
                <table className="min-w-full divide-y divide-brand-border">
                    <thead className="bg-brand-dark/30">
                        <tr>
                            <th scope="col" className="py-3.5 pl-4 pr-3 text-left text-sm font-semibold text-white sm:pl-6">User</th>
                            <th scope="col" className="px-3 py-3.5 text-left text-sm font-semibold text-white hidden md:table-cell">Details</th>
                            <th scope="col" className="px-3 py-3.5 text-left text-sm font-semibold text-white">Amount</th>
                            <th scope="col" className="px-3 py-3.5 text-left text-sm font-semibold text-white">Status</th>
                        </tr>
                    </thead>
                    <tbody className="divide-y divide-brand-border">
                        {filteredTransactions.length === 0 && (
                            <tr><td colSpan={4} className="py-8 text-center text-sm text-slate-400">No transactions match.</td></tr>
                        )}
                        {filteredTransactions.map(tx => (
                            <tr key={tx.id}>
                                <td className="py-4 pl-4 pr-3 text-sm sm:pl-6">
                                    <div className="flex items-center">
                                        <img className="h-9 w-9 rounded-full" src={tx.user.avatarUrl} alt="" />
                                        <div className="ml-3">
                                            <div className="font-medium text-white">{tx.user.name}</div>
                                            <div className="text-slate-400 text-xs">{new Date(tx.date).toLocaleString()}</div>
                                        </div>
                                    </div>
                                </td>
                                <td className="hidden md:table-cell px-3 py-4 text-sm">
                                    <div className="text-slate-200">{tx.description}{tx.destination ? ` → ${tx.destination}` : ''}</div>
                                    {tx.note && <div className="text-slate-400 text-xs">{tx.note}</div>}
                                </td>
                                <td className={`px-3 py-4 text-sm font-bold ${typeColors[tx.type]}`}>
                                    {ksh(tx.amount)}
                                </td>
                                <td className="px-3 py-4 text-sm">
                                    <span className={`px-2 py-1 rounded-full text-xs font-semibold whitespace-nowrap ${statusColors[tx.status]}`}>{tx.status}</span>
                                </td>
                            </tr>
                        ))}
                    </tbody>
                </table>
            </div>
        </motion.div>
    );
};

export default Transactions;
