import { useState, type FormEvent } from 'react';
import { HardDriveDownload, Search } from 'lucide-react';
import { api, errorMessage } from '../api/client';
import type { Mx4sioEvent, Mx4sioStatus, Mx4sioSyncResult } from '../api/types';
import { useToast } from '../components/Toast';
import { Alert, Badge, Progress, Spinner, formatBytes, formatDate } from '../components/ui';
import { useEventListener } from '../hooks/useEvents';
import { useResource } from '../hooks/useResource';

export function Mx4sioTab({ active }: { active: boolean }) {
  const toast = useToast();
  const [path, setPath] = useState('');
  const [status, setStatus] = useState<Mx4sioStatus | null>(null);
  const [checking, setChecking] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState('');
  const [selected, setSelected] = useState<ReadonlySet<number>>(new Set());
  const [result, setResult] = useState<Mx4sioSyncResult | null>(null);
  const [activity, setActivity] = useState<Mx4sioEvent | null>(null);
  const games = useResource(() => api.games(), [active]);
  const vmc = useResource(api.vmcBackups, [active]);

  useEventListener((event) => {
    if (event.type === 'mx4sio') setActivity(event);
  });

  const check = async () => {
    setChecking(true);
    try {
      setStatus(await api.mx4sioStatus(path.trim()));
    } catch (failure) {
      setStatus(null);
      setError(errorMessage(failure));
    } finally {
      setChecking(false);
    }
  };

  const library = games.data ?? [];
  const term = filter.trim().toLowerCase();
  const visible = library.filter((game) => !term || `${game.title} ${game.game_id}`.toLowerCase().includes(term));
  const chosen = library.filter((game) => selected.has(game.id));
  const estimate = chosen.reduce((total, game) => total + game.file_size_bytes, 0);
  const allVisible = visible.length > 0 && visible.every((game) => selected.has(game.id));
  const ready = Boolean(status?.mounted && status.marker_found);

  const toggle = (ids: number[], on: boolean) => {
    const next = new Set(selected);
    ids.forEach((id) => (on ? next.add(id) : next.delete(id)));
    setSelected(next);
  };

  const sync = async () => {
    setSyncing(true);
    setError(null);
    setResult(null);
    setActivity(null);
    try {
      const outcome = await api.mx4sioSync(chosen.map((game) => game.id), path.trim());
      setResult(outcome);
      toast(`Sincronização concluída: ${outcome.copied_files.length} arquivo(s) copiado(s).`, 'success');
    } catch (failure) {
      setError(errorMessage(failure));
      toast(errorMessage(failure), 'error');
    } finally {
      setSyncing(false);
      void vmc.reload();
      void check();
    }
  };

  const submit = (event: FormEvent) => {
    event.preventDefault();
    setResult(null);
    setError(null);
    void check();
  };

  const used = status?.total_bytes != null && status.free_bytes != null ? status.total_bytes - status.free_bytes : null;

  return (
    <div className="space-y-4">
      <form onSubmit={submit} className="card flex flex-wrap items-end gap-3">
        <div className="min-w-64 flex-1">
          <label className="label" htmlFor="mount">Caminho de montagem (opcional)</label>
          <input id="mount" className="input font-mono" value={path} disabled={syncing}
            placeholder="ex.: E:\ ou /media/cartao (vazio = padrão configurado)"
            onChange={(event) => { setPath(event.target.value); setStatus(null); }} />
        </div>
        <button type="submit" className="btn btn-primary" disabled={checking || syncing}>
          <Search className="size-4" /> {checking ? 'Verificando…' : 'Verificar Cartão'}
        </button>
      </form>

      {error && <Alert tone="error">{error}</Alert>}

      {status && (
        <div className="card space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="title">Cartão</h2>
            <Badge tone={status.mounted ? 'ok' : 'erro'}>{status.mounted ? 'Montado' : 'Desmontado'}</Badge>
            <Badge tone={status.marker_found ? 'ok' : 'erro'}>{status.marker_found ? 'Trava OK' : 'Sem trava'}</Badge>
            <span className="font-mono text-xs break-all text-slate-500">{status.mount_path}</span>
          </div>
          {status.error && <Alert tone="warn">{status.error}</Alert>}
          {status.mounted && !status.marker_found && (
            <Alert tone="error">
              <p>Sem o arquivo <code>.mx4sio-sync.json</code> na raiz do cartão, <b>nada é escrito</b>. Crie-o com um objeto JSON, por exemplo:</p>
              <pre className="mt-2 rounded bg-slate-950 p-2 font-mono">{'{}'}</pre>
            </Alert>
          )}
          {used !== null && (
            <div>
              <Progress value={(100 * used) / (status.total_bytes || 1)} label="Uso do cartão" />
              <p className="mt-1 text-xs text-slate-500">{formatBytes(used)} usados de {formatBytes(status.total_bytes)} · {formatBytes(status.free_bytes)} livres</p>
            </div>
          )}
          {status.mounted && (status.marker_found ? (
            <div>
              <p className="label">Jogos no cartão ({status.games.length})</p>
              <ul className="max-h-40 space-y-1 overflow-y-auto text-sm">
                {status.games.map((game) => (
                  <li key={`${game.media}/${game.name}`} className="flex gap-2">
                    <Badge>{game.media}</Badge>
                    <span className="min-w-0 flex-1 truncate">{game.name}</span>
                    <span className="text-slate-500">{formatBytes(game.size_bytes)}</span>
                  </li>
                ))}
              </ul>
            </div>
          ) : <p className="text-sm text-slate-500">O conteúdo do cartão fica oculto até a trava existir.</p>)}
        </div>
      )}

      <div className="card space-y-3">
        <h2 className="title">Jogos da biblioteca</h2>
        <div className="flex flex-wrap items-center gap-3">
          <input className="input min-w-56 flex-1" type="search" placeholder="Filtrar" aria-label="Filtrar jogos"
            value={filter} onChange={(event) => setFilter(event.target.value)} />
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" className="accent-blue-600" checked={allVisible} disabled={!visible.length}
              onChange={() => toggle(visible.map((game) => game.id), !allVisible)} />
            Selecionar todos
          </label>
        </div>
        {games.error && <Alert tone="error">{games.error}</Alert>}
        <ul className="max-h-80 divide-y divide-slate-800 overflow-y-auto">
          {visible.map((game) => (
            <li key={game.id}>
              <label className="flex cursor-pointer items-center gap-2 py-1.5 text-sm">
                <input type="checkbox" className="accent-blue-600" checked={selected.has(game.id)}
                  onChange={(event) => toggle([game.id], event.target.checked)} />
                <span className="min-w-0 flex-1 truncate">{game.title}</span>
                <Badge>{game.media}</Badge>
                <Badge>{game.format.toUpperCase()}</Badge>
                <span className="w-20 text-right text-slate-500">{formatBytes(game.file_size_bytes)}</span>
              </label>
            </li>
          ))}
        </ul>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <p className="text-sm text-slate-400">
            {chosen.length} selecionado(s) · até {formatBytes(estimate)} de imagens (o que já está no cartão é pulado)
          </p>
          <button type="button" className="btn btn-primary" disabled={!ready || !chosen.length || syncing} onClick={() => void sync()}>
            <HardDriveDownload className="size-4" /> Sincronizar Selecionados
          </button>
        </div>
        {!ready && <p className="text-xs text-amber-300">Verifique um cartão montado e com a trava para habilitar a sincronização.</p>}
      </div>

      {(syncing || result) && (
        <div className="card space-y-2" aria-live="polite">
          <h2 className="title">Execução</h2>
          {syncing && (
            <>
              <Spinner label={activity?.stage === 'vmc_backup' ? 'Fazendo backup dos VMC…' : 'Sincronizando… não remova o cartão.'} />
              {activity?.stage === 'copy' && (
                <>
                  <Progress value={(100 * (activity.files_done ?? 0)) / (activity.files_total || 1)} label="Cópia" />
                  <p className="text-xs break-all text-slate-500">{activity.files_done}/{activity.files_total} · {activity.path}</p>
                </>
              )}
            </>
          )}
          {result && (
            <>
              <p className="text-sm">
                {result.copied_files.length} copiado(s) ({formatBytes(result.bytes_copied)}), {result.skipped_files.length} já atualizado(s).
                Backup de VMC: <span className="font-mono">{result.vmc_backup_id ?? 'não havia VMC'}</span>
              </p>
              <pre className="max-h-64 overflow-auto rounded bg-slate-950 p-3 text-xs text-slate-400">
                {[...result.logs, ...result.skipped_files.map((file) => `pulado: ${file}`)].join('\n')}
              </pre>
            </>
          )}
        </div>
      )}

      <div className="card">
        <h2 className="title mb-2">Backups de VMC</h2>
        {vmc.error && <Alert tone="error">{vmc.error}</Alert>}
        {vmc.data?.length === 0 && <p className="text-sm text-slate-500">Nenhum backup ainda.</p>}
        <ul className="divide-y divide-slate-800 text-sm">
          {vmc.data?.map((backup) => (
            <li key={backup.backup_id} className="py-2">
              <p>{formatDate(backup.created_at)} · {backup.total_files} arquivo(s) · {formatBytes(backup.total_bytes)}</p>
              <p className="font-mono text-xs break-all text-slate-500">{backup.backup_id} · {backup.mount_path} · {backup.files.map((file) => file.name).join(', ')}</p>
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}
