import React, { useState, useEffect, useCallback } from 'react';
import { motion } from 'framer-motion';
import { ContentPage } from '../../types';
import { fantasyApi } from '../../services/fantasyApi';
import { PlusIcon, EditIcon, TrashIcon } from '../../components/Icons';
import Modal from '../../components/Modal';

const pageVariants = {
  initial: { opacity: 0, y: 20 },
  in: { opacity: 1, y: 0 },
  out: { opacity: 0, y: -20 },
};

type Draft = { id?: string; title: string; slug: string; body: string };
const EMPTY: Draft = { title: '', slug: '', body: '' };

// "How do I withdraw?" -> "how-do-i-withdraw"
const slugify = (text: string) => text.toLowerCase().trim().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '');

const inputClass = 'mt-1 block w-full bg-brand-dark border border-brand-border rounded-md shadow-sm py-2 px-3 text-white focus:outline-none focus:ring-brand-primary-accent focus:border-brand-primary-accent';

// Pages of text (announcements, help articles, notices) stored by slug. The app
// reads a published page from GET /content/{slug}.
const ContentManagement: React.FC = () => {
  const [pages, setPages] = useState<ContentPage[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [loadError, setLoadError] = useState(false);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [isSaving, setIsSaving] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  const fetchPages = useCallback(async () => {
    try {
      setPages(await fantasyApi.getContentPages());
      setLoadError(false);
    } catch {
      setLoadError(true);
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchPages();
  }, [fetchPages]);

  const openEditor = (page?: ContentPage) => {
    setFormError(null);
    setDraft(page ? { id: page.id, title: page.title, slug: page.slug, body: page.body } : { ...EMPTY });
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!draft) return;
    const slug = draft.id ? draft.slug : slugify(draft.slug || draft.title);
    if (!slug) {
      setFormError('Give the page a title.');
      return;
    }
    setIsSaving(true);
    const result = await fantasyApi.saveContentPage({ ...draft, slug });
    setIsSaving(false);
    if (!result.success) {
      setFormError(result.message);
      return;
    }
    setDraft(null);
    fetchPages();
  };

  const handleDelete = async (page: ContentPage) => {
    if (!window.confirm(`Delete "${page.title}"? This cannot be undone.`)) return;
    const result = await fantasyApi.deleteContentPage(page.id);
    if (!result.success) alert(result.message);
    fetchPages();
  };

  if (isLoading) return <div>Loading content...</div>;
  if (loadError) return <div className="text-red-400">Could not load content. Check that the API is reachable.</div>;

  return (
    <motion.div initial="initial" animate="in" exit="out" variants={pageVariants} transition={{ duration: 0.5 }}>
      <div className="flex flex-wrap items-center justify-between gap-4 mb-8">
        <h1 className="text-4xl font-bold text-white">Content Management</h1>
        <button onClick={() => openEditor()} className="flex items-center gap-2 bg-brand-primary-accent text-white font-bold py-2 px-5 rounded-lg">
          <PlusIcon className="w-5 h-5" /> New page
        </button>
      </div>

      <div className="overflow-x-auto bg-brand-secondary/50 rounded-lg border border-brand-border">
        <table className="min-w-full divide-y divide-brand-border">
          <thead className="bg-brand-dark/30">
            <tr>
              <th scope="col" className="py-3.5 pl-4 pr-3 text-left text-sm font-semibold text-white sm:pl-6">Title</th>
              <th scope="col" className="px-3 py-3.5 text-left text-sm font-semibold text-white">Slug</th>
              <th scope="col" className="px-3 py-3.5 text-left text-sm font-semibold text-white hidden md:table-cell">Last updated</th>
              <th scope="col" className="relative py-3.5 pl-3 pr-4 sm:pr-6"><span className="sr-only">Actions</span></th>
            </tr>
          </thead>
          <tbody className="divide-y divide-brand-border">
            {pages.length === 0 && (
              <tr><td colSpan={4} className="py-8 text-center text-sm text-slate-400">No content yet. Create the first page.</td></tr>
            )}
            {pages.map(page => (
              <tr key={page.id}>
                <td className="py-4 pl-4 pr-3 text-sm font-medium text-white sm:pl-6">{page.title}</td>
                <td className="px-3 py-4 text-sm text-slate-300 font-mono">{page.slug}</td>
                <td className="hidden md:table-cell px-3 py-4 text-sm text-slate-400">{new Date(page.updatedAt).toLocaleString()}</td>
                <td className="py-4 pl-3 pr-4 text-right text-sm sm:pr-6 whitespace-nowrap">
                  <button onClick={() => openEditor(page)} aria-label={`Edit ${page.title}`} className="p-2 text-slate-300 hover:text-white"><EditIcon className="w-5 h-5" /></button>
                  <button onClick={() => handleDelete(page)} aria-label={`Delete ${page.title}`} className="p-2 text-red-400 hover:text-red-300"><TrashIcon className="w-5 h-5" /></button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <Modal title={draft?.id ? 'Edit page' : 'New page'} isOpen={draft !== null} onClose={() => setDraft(null)}>
        {draft && (
          <form onSubmit={handleSave} className="space-y-4">
            <div>
              <label htmlFor="contentTitle" className="block text-sm font-medium text-slate-300">Title</label>
              <input id="contentTitle" value={draft.title} onChange={e => setDraft({ ...draft, title: e.target.value })} maxLength={200} className={inputClass} required />
            </div>
            <div>
              <label htmlFor="contentSlug" className="block text-sm font-medium text-slate-300">Slug</label>
              {draft.id ? (
                <p id="contentSlug" className="mt-1 text-sm text-slate-400 font-mono">{draft.slug} <span className="font-sans">(fixed once created)</span></p>
              ) : (
                <input id="contentSlug" value={draft.slug} onChange={e => setDraft({ ...draft, slug: e.target.value })} placeholder={slugify(draft.title) || 'made-from-the-title'} maxLength={200} className={inputClass} />
              )}
            </div>
            <div>
              <label htmlFor="contentBody" className="block text-sm font-medium text-slate-300">Body</label>
              <textarea id="contentBody" value={draft.body} onChange={e => setDraft({ ...draft, body: e.target.value })} rows={8} className={inputClass} required />
            </div>
            {formError && <p className="text-sm text-red-400">{formError}</p>}
            <button type="submit" disabled={isSaving} className="w-full bg-brand-primary-accent text-white font-bold py-3 px-6 rounded-lg disabled:opacity-60">
              {isSaving ? 'Saving…' : 'Save'}
            </button>
          </form>
        )}
      </Modal>
    </motion.div>
  );
};

export default ContentManagement;
