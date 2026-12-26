import { useEffect, useRef, useState } from 'react';
import { RefreshCw, Search } from 'lucide-react';
import { api } from '../api/client';
import type { Game } from '../api/types';
import { Alert, Badge, CoverPlaceholder, Spinner, formatBytes } from '../components/ui';
import { useEventListener, useEvents } from '../hooks/useEvents';
import { useResource } from '../hooks/useResource';
import { GameModal } from './GameModal';

const FILTERS = ['Todos', 'DVD', 'CD', 'ZSO', 'Sem capa'] as const;
type Filter = (typeof FILTERS)[number];

function Cover({ game, version }: { game: Game; version: number }) {
  const [failed, setFailed] = useState<string | null>(null);
  const url = game.cover_url && `${game.cover_url}?v=${encodeURIComponent(game.updated_at ?? '')}-${version}`;
  if (!url || failed === url) return <CoverPlaceholder label={game.title} />;
  return <img src={url} alt={`Capa de ${game.title}`} loading="lazy" className="size-full object-cover" onError={() => setFailed(url)} />;
}

export function LibraryTab({ active }: { active: boolean }) {
  const [input, setInput] = useState('');
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState<Filter>('Todos');
  const [selected, setSelected] = useState<number | null>(null);
  /** Muda após envios de arte, para o navegador buscar a capa nova. */
  const [artVersion, setArtVersion] = useState(() => Date.now());
  const { epoch } = useEvents();
  const timers = useRef<number[]>([]);

  useEffect(() => {
    const timer = window.setTimeout(() => setQuery(input.trim()), 250);
    return () => window.clearTimeout(timer);
  }, [input]);

  const games = useResource(
    () => api.games({
      q: query,
      media: filter === 'CD' || filter === 'DVD' ? filter : undefined,
      format: filter === 'ZSO' ? 'zso' : undefined,
    }),
    [query, filter, epoch, active],
  );

  useEventListener((event) => {
    if (event.type !== 'inbox' || event.status !== 'done') return;
    // Capa, CFG e título chegam depois do `done`, durante o enriquecimento.
    timers.current.forEach(window.clearTimeout);
    timers.current = [0, 3000, 10000, 30000].map((delay) =>
      window.setTimeout(() => {
        void games.reload();
        setArtVersion(Date.now());
      }, delay));
  });
  useEffect(() => () => timers.current.forEach(window.clearTimeout), []);

  const list = (games.data ?? []).filter((game) => filter !== 'Sem capa' || !game.has_cover);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <label className="relative min-w-56 flex-1">
          <Search className="absolute top-2.5 left-3 size-4 text-slate-500" aria-hidden />
          <input className="input !pl-9" type="search" maxLength={200} value={input}
            placeholder="Buscar por título ou Game ID" aria-label="Buscar jogos"
            onChange={(event) => setInput(event.target.value)} />
        </label>
        <div className="flex flex-wrap gap-1">
          {FILTERS.map((name) => (
            <button key={name} type="button" aria-pressed={filter === name}
              className={`btn ${filter === name ? 'btn-primary' : ''}`} onClick={() => setFilter(name)}>
              {name}
            </button>
          ))}
        </div>
        <button type="button" className="btn" aria-label="Recarregar biblioteca" onClick={() => void games.reload()}>
          <RefreshCw className={`size-4 ${games.loading ? 'animate-spin' : ''}`} />
        </button>
      </div>

      {games.error && <Alert tone="error">{games.error}</Alert>}
      {!games.data && games.loading && <Spinner label="Carregando biblioteca…" />}
      {games.data && list.length === 0 && (
        <div className="card text-center text-sm text-slate-400">
          {query || filter !== 'Todos'
            ? 'Nenhum jogo corresponde à busca.'
            : <>A biblioteca está vazia. Envie imagens pela aba <a className="text-blue-400 underline" href="#inbox">Inbox & Fila</a>.</>}
        </div>
      )}

      <ul className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5">
        {list.map((game) => (
          <li key={game.id}>
            <button type="button" onClick={() => setSelected(game.id)}
              className="card flex h-full w-full cursor-pointer flex-col overflow-hidden !p-0 text-left transition hover:border-blue-500">
              <div className="aspect-[7/10] w-full overflow-hidden"><Cover game={game} version={artVersion} /></div>
              <div className="flex flex-1 flex-col gap-1.5 p-2">
                <span className="line-clamp-2 text-sm font-medium" title={game.title}>{game.title}</span>
                <span className="font-mono text-xs text-slate-400">{game.game_id}</span>
                <span className="mt-auto flex flex-wrap items-center gap-1">
                  <Badge>{game.media}</Badge>
                  <Badge>{game.format.toUpperCase()}</Badge>
                  {!game.has_cover && <Badge>Sem capa</Badge>}
                  <span className="ml-auto text-xs text-slate-400">{formatBytes(game.file_size_bytes)}</span>
                </span>
              </div>
            </button>
          </li>
        ))}
      </ul>

      {selected !== null && active && (
        <GameModal key={selected} gameId={selected} onClose={() => setSelected(null)}
          onChanged={() => {
            setArtVersion(Date.now());
            void games.reload();
          }} />
      )}
    </div>
  );
}
