import { useEffect, useState } from 'react';
import { HardDrive, Inbox, Library, Network, Settings as SettingsIcon, type LucideIcon } from 'lucide-react';
import { api } from './api/client';
import { useToast } from './components/Toast';
import { useEventListener, useEvents } from './hooks/useEvents';
import { useResource } from './hooks/useResource';
import { InboxTab } from './tabs/InboxTab';
import { LibraryTab } from './tabs/LibraryTab';
import { Mx4sioTab } from './tabs/Mx4sioTab';
import { Ps2Tab } from './tabs/Ps2Tab';
import { SettingsTab } from './tabs/SettingsTab';

const TABS = [
  { id: 'library', label: 'Biblioteca', icon: Library, view: LibraryTab },
  { id: 'inbox', label: 'Inbox & Fila', icon: Inbox, view: InboxTab },
  { id: 'ps2', label: 'PS2 Rede', icon: Network, view: Ps2Tab },
  { id: 'mx4sio', label: 'MX4SIO Sync', icon: HardDrive, view: Mx4sioTab },
  { id: 'settings', label: 'Configurações', icon: SettingsIcon, view: SettingsTab },
] satisfies { id: string; label: string; icon: LucideIcon; view: (props: { active: boolean }) => unknown }[];

type TabId = (typeof TABS)[number]['id'];

const fromHash = (): TabId => TABS.find((tab) => `#${tab.id}` === window.location.hash)?.id ?? 'library';

function Dot({ on }: { on: boolean }) {
  return <span className={`inline-block size-2 rounded-full ${on ? 'bg-emerald-400' : 'bg-red-500'}`} aria-hidden />;
}

export function App() {
  const [tab, setTab] = useState<TabId>(fromHash);
  // As abas ficam montadas depois da primeira visita: um envio em curso não se perde.
  // A biblioteca sempre monta: ela precisa ouvir os `done` da inbox desde o início.
  const [visited, setVisited] = useState(() => new Set<TabId>(['library', tab]));
  const { connected, epoch } = useEvents();
  const toast = useToast();
  const health = useResource(api.health, [epoch, tab]);

  useEffect(() => {
    const onHash = () => setTab(fromHash());
    window.addEventListener('hashchange', onHash);
    const timer = window.setInterval(() => void health.reload(), 15000);
    return () => {
      window.removeEventListener('hashchange', onHash);
      window.clearInterval(timer);
    };
  }, [health.reload]);

  useEffect(() => setVisited((current) => new Set(current).add(tab)), [tab]);

  useEventListener((event) => {
    if (event.type !== 'inbox') return;
    if (event.status === 'done') {
      toast(`${event.source_name} entrou na biblioteca.`, 'success');
      void health.reload();
    } else if (event.status === 'error') {
      toast(`${event.source_name}: ${event.error ?? 'falha no processamento'}`, 'error');
    }
  });

  const info = health.error ? null : health.data;

  return (
    <div className="min-h-screen md:flex">
      <aside className="border-b border-slate-800 bg-slate-900 md:sticky md:top-0 md:h-screen md:w-56 md:shrink-0 md:border-r md:border-b-0">
        <div className="px-4 py-4">
          <p className="text-lg font-bold tracking-tight text-white">
            PS2 <span className="text-blue-500">OPL Hub</span>
          </p>
          <p className="text-xs text-slate-500">{info ? `v${info.version}` : 'sem conexão'}</p>
        </div>
        <nav className="flex gap-1 overflow-x-auto px-2 pb-2 md:flex-col">
          {TABS.map(({ id, label, icon: Icon }) => (
            <a key={id} href={`#${id}`} aria-current={tab === id ? 'page' : undefined}
              className={`flex shrink-0 items-center gap-2 rounded-lg px-3 py-2 text-sm font-medium ${tab === id ? 'bg-blue-600 text-white' : 'text-slate-400 hover:bg-slate-800 hover:text-slate-100'}`}>
              <Icon className="size-4" aria-hidden /> {label}
            </a>
          ))}
        </nav>
      </aside>

      <div className="min-w-0 flex-1">
        <header className="flex flex-wrap items-center gap-x-5 gap-y-1 border-b border-slate-800 bg-slate-900/60 px-4 py-2 text-xs text-slate-400">
          <span className="flex items-center gap-1.5"><Dot on={Boolean(info)} /> API {info ? 'online' : 'indisponível'}</span>
          <span>Jogos: <b className="text-slate-100">{info?.games_count ?? '—'}</b></span>
          <span>Capas pendentes: <b className="text-slate-100">{info?.pending_art_count ?? '—'}</b></span>
          <span className="flex items-center gap-1.5"><Dot on={Boolean(info?.watcher_running)} /> Watcher {info?.watcher_running ? 'ativo' : 'parado'}</span>
          <span className="flex items-center gap-1.5"><Dot on={connected} /> Eventos (SSE) {connected ? 'conectados' : 'desconectados'}</span>
        </header>
        <main className="mx-auto max-w-6xl p-4">
          {TABS.filter(({ id }) => visited.has(id) || id === tab).map(({ id, view: View }) => (
            <section key={id} hidden={tab !== id}>
              <View active={tab === id} />
            </section>
          ))}
        </main>
      </div>
    </div>
  );
}
