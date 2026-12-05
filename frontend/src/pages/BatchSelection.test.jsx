// @vitest-environment jsdom
import 'fake-indexeddb/auto';
import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import Today from './Today.jsx';
import LibraryReadNext from './LibraryReadNext.jsx';

vi.mock('../hooks/useServerAvailable.js', () => ({ default: () => true }));

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it.each([
  ['today', 'feed', 'add-to-library'], ['today', 'feed', 'trash'],
  ['library', 'quality', 'triage'], ['library', 'quality', 'collection'],
  ['library', 'search', 'triage'], ['library', 'include-read', 'triage'],
])('%s %s filter bounds the %s write to shown selections', async (surface, filter, action) => {
  const writes = [], unexpected = [];
  const papers = [1, 2, 3].map((id) => ({
    item_id: id, item_key: `P${id}`, title: id === 1 ? 'Alpha' : `Beta ${id}`,
    feed_name: id === 1 ? 'arXiv' : 'PubMed', quality_grade: id === 1 ? 'A' : 'D',
    relevance_score: 4, has_pdf: false, review_ready: true,
  }));
  let members = papers.map(paper => ({ item_id: paper.item_id, item_key: paper.item_key,
    available: true, decision: 'awaiting_review', review_ready: true }));
  const stored = new Map();
  vi.stubGlobal('localStorage', {
    getItem: key => stored.get(key) ?? null,
    setItem: (key, value) => stored.set(key, value),
    removeItem: key => stored.delete(key),
  });
  vi.stubGlobal('fetch', vi.fn(async (path, options = {}) => {
    const url = new URL(path, 'http://localhost');
    let data;
    if (options.method === 'POST') {
      const body = JSON.parse(options.body);
      writes.push({ path: url.pathname, body });
      if (surface === 'today') {
        const outcome = action === 'trash'
          ? { decision: 'user_rejected', user_priority: 'dont_read' }
          : { decision: 'user_approved', zotero_sync_status: 'pending' };
        members = members.map(member => body.item_ids.includes(member.item_id) ? { ...member, ...outcome } : member);
        data = action === 'trash'
          ? { trashed: 1, marked_read: 1, failed: [], failed_count: 0 }
          : { added: 1, pending_sync: 1, failed: [], failed_count: 0 };
      } else data = { added: 1, trashed: 1, job_id: 'J1' };
    } else if (url.pathname === '/api/setup/status') data = { configured: true, zotero: { db_found: true, feed_count: 2 } };
    else if (url.pathname === '/api/daily') data = { papers };
    else if (url.pathname === '/api/daily/members') data = {
      members: url.searchParams.getAll('item_id').map(id => members.find(member => member.item_id === Number(id))),
    };
    else if (url.pathname === '/api/daily/triage-status') data = { running: false };
    else if (url.pathname === '/api/llm/routing-change') data = { notice: null };
    else if (url.pathname === '/api/zotero/collections') data = { items: [{ key: 'C1', name: 'Reading' }] };
    else if (url.pathname === '/api/zotero/tags') data = { items: [] };
    else if (url.pathname === '/api/zotero/status') data = { available: true, stats: {} };
    else if (url.pathname === '/api/pending/count') data = { count: 0 };
    else if (url.pathname === '/api/library/review-fleet/status') data = { status: 'idle' };
    else if (url.pathname === '/api/library/fetch-fulltext/status') data = { running: false };
    else if (url.pathname === '/api/library/reading-queue') data = {
      items: url.searchParams.get('search') || url.searchParams.get('include_read') === 'true'
        ? papers.slice(0, 1) : papers,
      model_ready: true, status: 'ready', total_unread: 3,
    };
    else { unexpected.push(path); return new Response('{}', { status: 500 }); }
    return new Response(JSON.stringify(data));
  }));
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><MemoryRouter>
    {surface === 'today' ? <Today /> : <LibraryReadNext />}
  </MemoryRouter></QueryClientProvider>);
  await screen.findByText('Alpha');

  if (surface === 'today') {
    await waitFor(() => expect(screen.getByRole('checkbox', { name: 'Select all' }).disabled).toBe(false));
    fireEvent.click(screen.getByRole('checkbox', { name: 'Select all' }));
    await screen.findByRole('option', { name: /^Reading/ });
    fireEvent.change(screen.getByTitle('Target Zotero collection'), { target: { value: 'C1' } });
    fireEvent.change(screen.getByLabelText('Feed source'), { target: { value: 'arXiv' } });
    const button = screen.getByRole('button', { name: action === 'trash' ? /^Not interested \(\d+ selected\)$/ : 'Add to library' });
    fireEvent.click(button);
  } else {
    fireEvent.click(screen.getByRole('button', { name: 'Select', exact: true }));
    const rows = screen.getAllByRole('checkbox').filter((c) => c.closest('ol'));
    expect(rows).toHaveLength(3);
    for (const checkbox of rows) {
      fireEvent.click(checkbox);
    }
    if (filter === 'quality') {
      fireEvent.click(screen.getByRole('button', { name: 'Filter' }));
      fireEvent.click(screen.getByRole('button', { name: 'A/B 1' }));
      fireEvent.click(screen.getByRole('button', { name: 'Show 1 paper' }));
    } else if (filter === 'search') {
      const input = screen.getByPlaceholderText(/^Search by meaning/);
      fireEvent.change(input, { target: { value: 'Alpha' } });
      fireEvent.keyUp(input, { key: 'Enter' });
    } else {
      fireEvent.click(screen.getByRole('button', { name: 'Filter' }));
      fireEvent.click(screen.getByRole('checkbox', { name: /^Show read papers/ }));
      fireEvent.click(screen.getByRole('button', { name: 'Show papers' }));
    }
    await waitFor(() => expect(screen.queryByText('Beta 2')).toBeNull());
    if (action === 'collection') {
      fireEvent.change(screen.getByTitle('Target Zotero collection for the selected papers'), { target: { value: 'C1' } });
      fireEvent.click(screen.getByRole('button', { name: 'Add to collection (1)' }));
      const asked = await screen.findByRole('dialog');  // the confirmation sheet comes first: count, backup line
      expect(within(asked).getByRole('heading', { name: 'Add 1 paper to “Reading”?' })).toBeTruthy();
      expect(asked.textContent).toMatch(/Backup first/);
      fireEvent.click(within(asked).getByRole('button', { name: 'Cancel' }));
      await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
      expect(writes).toHaveLength(0);
      fireEvent.click(screen.getByRole('button', { name: 'Add to collection (1)' }));
      fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Add to collection' }));
    } else fireEvent.click(screen.getByRole('button', { name: 'Run triage (1)' }));
  }
  await waitFor(() => expect(writes).toHaveLength(1));
  if (surface === 'today') {
    expect(writes[0].path).toBe(`/api/daily/${action}`);
    expect(writes[0].body.item_ids).toEqual([1]);
    if (action === 'add-to-library') expect(writes[0].body.target_collection_key).toBe('C1');
  } else if (action === 'collection') {
    expect(writes[0].path).toBe('/api/zotero/items/P1/collections');
    expect(writes[0].body.add).toEqual([{ collection_key: 'C1' }]);
  } else expect(writes[0].body.item_keys).toEqual(['P1']);
  await waitFor(() => expect(client.isMutating()).toBe(0));
  expect(unexpected).toEqual([]);
  client.clear();
});
