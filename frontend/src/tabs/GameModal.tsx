import { useEffect, useState, type FormEvent } from 'react';
import { RefreshCw, Save, Trash2, Upload } from 'lucide-react';
import { api, errorMessage } from '../api/client';
import type { ArtSlot, GameDetail, GamePatch } from '../api/types';
import { useToast } from '../components/Toast';
import { Alert, Badge, Modal, Spinner, formatBytes } from '../components/ui';

const SLOTS: { slot: ArtSlot; name: string; size: string; format: string }[] = [
  { slot: 'COV', name: 'Capa', size: '140×200', format: 'JPEG' },
  { slot: 'COV2', name: 'Capa grande', size: '242×344', format: 'JPEG' },
  { slot: 'BG', name: 'Fundo', size: '640×480', format: 'JPEG' },
  { slot: 'ICO', name: 'Ícone', size: '64×64', format: 'PNG' },
  { slot: 'LGO', name: 'Logo', size: '300×125', format: 'PNG' },
  { slot: 'SCR', name: 'Captura de tela', size: '250×188', format: 'JPEG' },
];

/** Rótulos do próprio OPL; o modo N vale o bit `1 << (N - 1)`. */
const MODES = [
  { name: 'Accurate Reads', hint: 'leituras mais fiéis; exigido por imagens ZSO' },
  { name: 'Synchronous Mode', hint: 'leituras síncronas' },
  { name: 'Unhook Syscalls', hint: 'remove os ganchos do OPL nas chamadas de sistema' },
  { name: 'Skip Videos', hint: 'pula os vídeos do jogo' },
  { name: 'Emulate DVD-DL', hint: 'emula DVD de camada dupla' },
  { name: 'Disable IGR', hint: 'desativa o retorno ao menu de dentro do jogo' },
];

const TEXT_FIELDS = [
  { key: 'Genre', label: 'Gênero' },
  { key: 'Developer', label: 'Desenvolvedora' },
  { key: 'Release', label: 'Lançamento' },
  { key: 'Players', label: 'Jogadores' },
  { key: 'Description', label: 'Descrição' },
] as const;

interface FormState {
  title: string;
  compat: number;
  fields: Record<string, string>;
}

function toForm(game: GameDetail): FormState {
  const values = game.cfg?.values ?? {};
  const fields = Object.fromEntries(TEXT_FIELDS.map(({ key }) => [key, values[key] ?? '']));
  fields.Players = fields.Players.replace(/^players\//, '');
  return { title: game.title, compat: Number.parseInt(values.$Compatibility ?? '0', 10) || 0, fields };
}

/** Só o que mudou: o que não for enviado continua como está no `.cfg`. */
function toPatch(initial: FormState, current: FormState): GamePatch {
  const cfg: Record<string, string | number | null> = {};
  for (const { key } of TEXT_FIELDS) {
    if (current.fields[key] === initial.fields[key]) continue;
    const value = current.fields[key].trim();
    // Vazio, e não `null`: uma chave removida voltaria do catálogo na próxima gravação.
    cfg[key] = value !== '' && key === 'Players' ? `players/${value}` : value;
  }
  if (current.compat !== initial.compat) cfg.$Compatibility = current.compat || null;
  return {
    ...(current.title !== initial.title ? { title: current.title } : {}),
    ...(Object.keys(cfg).length ? { cfg } : {}),
  };
}

export function GameModal({ gameId, onClose, onChanged }: {
  gameId: number; onClose: () => void; onChanged: () => void;
}) {
  const toast = useToast();
  const [game, setGame] = useState<GameDetail | null>(null);
  const [initial, setInitial] = useState<FormState | null>(null);
  const [form, setForm] = useState<FormState | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [version, setVersion] = useState(() => Date.now());
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [deleteFile, setDeleteFile] = useState(false);

  const apply = (detail: GameDetail, keepEdits = false) => {
    setGame(detail);
    if (keepEdits) return;
    setInitial(toForm(detail));
    setForm(toForm(detail));
  };

  useEffect(() => {
    api.game(gameId).then((detail) => apply(detail), (failure) => setError(errorMessage(failure)));
  }, [gameId]);

  const run = async (label: string, action: () => Promise<void>) => {
    setBusy(label);
    try {
      await action();
    } catch (failure) {
      toast(errorMessage(failure), 'error');
    } finally {
      setBusy(null);
    }
  };

  const save = (event: FormEvent) => {
    event.preventDefault();
    if (!initial || !form) return;
    void run('Salvando…', async () => {
      apply(await api.patchGame(gameId, toPatch(initial, form)));
      toast('Alterações salvas.', 'success');
      onChanged();
    });
  };

  const upload = (slot: ArtSlot, file: File) =>
    run(`Enviando ${slot}…`, async () => {
      await api.uploadArt(game!.game_id, slot, file);
      apply(await api.game(gameId), true);
      setVersion(Date.now());
      toast(`Arte ${slot} atualizada.`, 'success');
      onChanged();
    });

  const refreshArt = () =>
    run('Buscando artes…', async () => {
      await api.refreshArt(gameId);
      apply(await api.game(gameId), true);
      setVersion(Date.now());
      toast('Busca de artes concluída.', 'success');
      onChanged();
    });

  const remove = () =>
    run('Removendo…', async () => {
      await api.deleteGame(gameId, deleteFile);
      toast('Jogo removido do catálogo.', 'success');
      onChanged();
      onClose();
    });

  if (!game || !form || !initial) {
    return (
      <Modal title="Detalhes do jogo" onClose={onClose} wide>
        {error ? <Alert tone="error">{error}</Alert> : <Spinner label="Carregando…" />}
      </Modal>
    );
  }

  const dirty = Object.keys(toPatch(initial, form)).length > 0;
  const zso = game.format === 'zso';
  const setField = (key: string, value: string) => setForm({ ...form, fields: { ...form.fields, [key]: value } });

  return (
    <Modal title={game.title} onClose={onClose} wide>
      <div className="space-y-6">
        <div className="flex flex-wrap items-center gap-2 text-sm text-slate-400">
          <span className="font-mono text-slate-200">{game.game_id}</span>
          <Badge>{game.media}</Badge>
          <Badge>{game.format.toUpperCase()}</Badge>
          <span>{formatBytes(game.file_size_bytes)}</span>
          <span className="font-mono text-xs break-all">{game.relative_path}</span>
          {busy && <Spinner label={busy} />}
        </div>

        <section className="space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="title">Artes do OPL</h3>
            <button type="button" className="btn" disabled={busy !== null} onClick={() => void refreshArt()}>
              <RefreshCw className="size-4" /> Buscar artes novamente
            </button>
          </div>
          <p className="text-xs text-slate-500">A busca só preenche slots vazios; o envio manual substitui a arte do slot.</p>
          <ul className="grid grid-cols-2 gap-3 sm:grid-cols-3">
            {SLOTS.map(({ slot, name, size, format }) => (
              <li key={slot} className="rounded-lg border border-slate-800 bg-slate-950 p-2">
                <div className="flex h-32 items-center justify-center overflow-hidden rounded bg-slate-900">
                  {game.art_slots.includes(slot)
                    ? <img src={`/api/art/${game.game_id}/${slot}?v=${version}`} alt={`${name} de ${game.title}`} className="max-h-full max-w-full object-contain" />
                    : <span className="text-xs text-slate-600">vazio</span>}
                </div>
                <p className="mt-2 text-sm font-medium">{slot} <span className="text-slate-400">· {name}</span></p>
                <p className="text-xs text-slate-500">{size} · {format}</p>
                <label className={`btn mt-2 w-full ${busy ? 'pointer-events-none opacity-50' : ''}`}>
                  <Upload className="size-4" /> Enviar
                  <input type="file" accept="image/*" className="sr-only" disabled={busy !== null}
                    aria-label={`Enviar arte ${slot}`}
                    onChange={(event) => {
                      const file = event.target.files?.[0];
                      event.target.value = '';
                      if (file) void upload(slot, file);
                    }} />
                </label>
              </li>
            ))}
          </ul>
        </section>

        <form onSubmit={save} className="space-y-3">
          <h3 className="title">Título e configuração (.cfg)</h3>
          <div>
            <label className="label" htmlFor="title">Título</label>
            <input id="title" className="input" required maxLength={255} value={form.title}
              onChange={(event) => setForm({ ...form, title: event.target.value })} />
          </div>
          <fieldset className="rounded-lg border border-slate-800 p-3">
            <legend className="label !mb-0 px-1">Modos de compatibilidade ($Compatibility = {zso ? form.compat | 1 : form.compat})</legend>
            {zso && <p className="mb-2 text-xs text-amber-300">Imagem ZSO: o modo 1 é ligado automaticamente e não pode ser desativado.</p>}
            <div className="grid gap-2 sm:grid-cols-2">
              {MODES.map((mode, index) => {
                const bit = 1 << index;
                const locked = zso && index === 0;
                return (
                  <label key={mode.name} className="flex gap-2 text-sm">
                    <input type="checkbox" className="mt-1 accent-blue-600" disabled={locked}
                      checked={locked || (form.compat & bit) !== 0}
                      onChange={() => setForm({ ...form, compat: form.compat ^ bit })} />
                    <span>Modo {index + 1} · {mode.name}<span className="block text-xs text-slate-500">{mode.hint}</span></span>
                  </label>
                );
              })}
            </div>
          </fieldset>
          <div className="grid gap-3 sm:grid-cols-2">
            {TEXT_FIELDS.map(({ key, label }) => (
              <div key={key} className={key === 'Description' ? 'sm:col-span-2' : ''}>
                <label className="label" htmlFor={key}>{label}</label>
                {key === 'Description'
                  ? <textarea id={key} className="input" rows={3} maxLength={255} value={form.fields[key]} onChange={(event) => setField(key, event.target.value)} />
                  : <input id={key} className="input" maxLength={240} value={form.fields[key]}
                      inputMode={key === 'Players' ? 'numeric' : undefined}
                      onChange={(event) => setField(key, event.target.value)} />}
              </div>
            ))}
          </div>
          <p className="text-xs text-slate-500">Campo apagado fica em branco no .cfg. O OPL corta valores acima de 255 bytes.</p>
          <button type="submit" className="btn btn-primary" disabled={!dirty || busy !== null}>
            <Save className="size-4" /> Salvar alterações
          </button>
          <details className="rounded-lg border border-slate-800 p-3">
            <summary className="cursor-pointer text-sm text-slate-300">Ver .cfg atual</summary>
            <pre className="mt-2 overflow-x-auto text-xs text-slate-400">{game.cfg?.text ?? 'Este jogo ainda não tem um .cfg legível.'}</pre>
          </details>
        </form>

        <section className="space-y-2 rounded-lg border border-red-900 p-3">
          <h3 className="title">Remover jogo</h3>
          <label className="flex gap-2 text-sm">
            <input type="checkbox" className="accent-red-600" checked={deleteFile}
              onChange={(event) => { setDeleteFile(event.target.checked); setConfirmDelete(false); }} />
            Também apagar arquivo da pasta PS2SMB
          </label>
          <p className="text-xs text-slate-500">Artes e .cfg são mantidos, pois outra imagem pode usar o mesmo Game ID.</p>
          {!confirmDelete ? (
            <button type="button" className="btn" disabled={busy !== null} onClick={() => setConfirmDelete(true)}>
              <Trash2 className="size-4" /> Remover…
            </button>
          ) : (
            <Alert tone="error">
              <p className="mb-2">
                {deleteFile ? 'O arquivo da imagem será apagado e não há como desfazer.' : 'O jogo sai do catálogo; o arquivo permanece na pasta PS2SMB.'}
              </p>
              <div className="flex gap-2">
                <button type="button" className="btn btn-danger" disabled={busy !== null} onClick={() => void remove()}>Confirmar remoção</button>
                <button type="button" className="btn" onClick={() => setConfirmDelete(false)}>Cancelar</button>
              </div>
            </Alert>
          )}
        </section>
      </div>
    </Modal>
  );
}
