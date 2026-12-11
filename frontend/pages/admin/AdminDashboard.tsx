import React, { useState, useEffect } from 'react';
import { motion } from 'framer-motion';
import { fantasyApi } from '../../services/fantasyApi';
import { AdminDashboardStats, AuditLogEntry, SystemHealth } from '../../types';
import StatCard from '../../components/admin/StatCard';
import { UsersIcon, TrophyIcon, DollarSignIcon, CheckCircleIcon, AlertTriangleIcon, ShieldIcon } from '../../components/Icons';

const pageVariants = {
  initial: { opacity: 0, y: 20 },
  in: { opacity: 1, y: 0 },
  out: { opacity: 0, y: -20 },
};

const CHECK_LABELS: Record<string, string> = {
  database: 'Database',
  fpl: 'FPL data feed',
  scheduler: 'League & deposit scheduler',
};

// "user.balance_adjust" -> "User balance adjust"
const describeAction = (action: string) => {
  const text = action.replace(/[._]/g, ' ');
  return text.charAt(0).toUpperCase() + text.slice(1);
};

const AdminDashboard: React.FC = () => {
    const [stats, setStats] = useState<AdminDashboardStats | null>(null);
    const [health, setHealth] = useState<SystemHealth | null>(null);
    const [auditLog, setAuditLog] = useState<AuditLogEntry[]>([]);
    const [error, setError] = useState(false);

    useEffect(() => {
        // Each panel loads on its own so one failing request doesn't blank the page
        fantasyApi.getAdminDashboardStats().then(setStats).catch(() => setError(true));
        fantasyApi.getSystemHealth().then(setHealth).catch(() => setHealth({ status: 'degraded', checks: [] }));
        fantasyApi.getAuditLogs(15).then(setAuditLog).catch(() => setAuditLog([]));
    }, []);

    if (error) {
        return <div className="text-red-400">Could not load the admin dashboard. Check that the API is reachable.</div>;
    }
    if (!stats) {
        return <div>Loading admin dashboard...</div>;
    }

    const statCards = [
        { title: 'Total Users', value: stats.totalUsers, icon: UsersIcon, color: 'bg-brand-primary-accent/20 text-brand-primary-accent' },
        { title: 'Active Leagues', value: stats.activeLeagues, icon: TrophyIcon, color: 'bg-brand-secondary-accent/20 text-brand-secondary-accent' },
        { title: 'Platform Fees Collected', value: `Ksh ${stats.houseCut.toLocaleString()}`, icon: DollarSignIcon, color: 'bg-green-500/20 text-green-400' },
        { title: 'Transactions', value: stats.transactionCount, icon: CheckCircleIcon, color: 'bg-yellow-500/20 text-yellow-400' },
    ];

    return (
        <motion.div initial="initial" animate="in" exit="out" variants={pageVariants} transition={{ duration: 0.5 }}>
            <h1 className="text-4xl font-bold text-white mb-8">Admin Dashboard</h1>

            <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-6">
                {statCards.map((card, index) => (
                    <StatCard key={card.title} index={index} title={card.title} value={card.value} icon={card.icon} color={card.color} />
                ))}
            </div>

            <div className="mt-10 grid grid-cols-1 lg:grid-cols-3 gap-8">
                <section className="lg:col-span-1">
                    <h2 className="text-2xl font-bold text-white mb-4">System Health</h2>
                    {!health ? <p className="text-slate-400">Checking…</p> : (
                        <ul className="space-y-3">
                            {health.checks.length === 0 && <li className="p-4 rounded-lg border border-red-500/50 bg-red-500/10 text-sm text-red-200">Health check unavailable.</li>}
                            {health.checks.map(check => (
                                <li key={check.name} className={`p-4 rounded-lg border flex items-start gap-3 ${check.ok ? 'border-green-500/40 bg-green-500/10' : 'border-red-500/50 bg-red-500/10'}`}>
                                    {check.ok ? <CheckCircleIcon className="w-5 h-5 text-green-400 shrink-0" /> : <AlertTriangleIcon className="w-5 h-5 text-red-400 shrink-0" />}
                                    <div>
                                        <p className="text-sm font-semibold text-white">{CHECK_LABELS[check.name] ?? check.name}</p>
                                        <p className="text-xs text-slate-300">{check.ok ? (check.detail ?? 'Working') : (check.detail ?? 'Not working')}</p>
                                    </div>
                                </li>
                            ))}
                        </ul>
                    )}
                </section>

                <section className="lg:col-span-2">
                    <h2 className="text-2xl font-bold text-white mb-4 flex items-center"><ShieldIcon className="w-6 h-6 mr-3"/>Recent Admin Activity</h2>
                    <div className="overflow-x-auto bg-brand-secondary/50 rounded-lg border border-brand-border">
                        <table className="min-w-full divide-y divide-brand-border">
                            <thead className="bg-brand-dark/30">
                                <tr>
                                    <th scope="col" className="py-3 pl-4 pr-3 text-left text-sm font-semibold text-white">When</th>
                                    <th scope="col" className="px-3 py-3 text-left text-sm font-semibold text-white">Action</th>
                                    <th scope="col" className="px-3 py-3 text-left text-sm font-semibold text-white">On</th>
                                    <th scope="col" className="px-3 py-3 text-left text-sm font-semibold text-white">By admin</th>
                                </tr>
                            </thead>
                            <tbody className="divide-y divide-brand-border">
                                {auditLog.length === 0 && (
                                    <tr><td colSpan={4} className="py-6 text-center text-sm text-slate-400">No admin actions recorded yet.</td></tr>
                                )}
                                {auditLog.map(entry => (
                                    <tr key={entry.id}>
                                        <td className="py-3 pl-4 pr-3 text-sm text-slate-300 whitespace-nowrap">{new Date(entry.date).toLocaleString()}</td>
                                        <td className="px-3 py-3 text-sm text-white">{describeAction(entry.action)}</td>
                                        <td className="px-3 py-3 text-sm text-slate-300">{entry.targetType}{entry.targetId ? ` #${entry.targetId}` : ''}</td>
                                        <td className="px-3 py-3 text-sm text-slate-300">#{entry.actorUserId}</td>
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    </div>
                </section>
            </div>
        </motion.div>
    );
};

export default AdminDashboard;
