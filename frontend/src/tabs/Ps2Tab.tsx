import { useState } from 'react';
import { Check, Copy, DownloadCloud, RefreshCw, Save, Upload } from 'lucide-react';
import { ApiError, api, errorMessage } from '../api/client';
import type { McBackup, McSlot, OplConfig, Ps2Event } from '../api/types';
import { useToast } from '../components/Toast';
import { Alert, Badge, Modal, Progress, Spinner, formatBytes, formatDate } from '../components/ui';
import { useEventListener, useEvents } from '../hooks/useEvents';
import { useResource } from '../hooks/useResource';

async function copyText(text: string): Promise<boolean> {
  if (navigator.clipboard) {
    return navigator.clipboard.writeText(text).then(() => true, () => false);
  }
  // Sem HTTPS (acesso pelo IP da rede local) não existe `navigator.clipboard`.
  const area = document.createElement('textarea');
  area.value = text;
  document.body.appendChild(area);
  area.select();
  const copied = document.execCommand('copy');
  area.remove();
  return copied;
}

function CopyRow({ label, value, note }: { label: string; value: string | null; note?: string }) {
  const [copied, setCopied] = useState(false);
  const toast = useToast();
  const copy = async () => {
    if (!value) return;
    if (!(await copyText(value))) return toast('Não foi possível copiar.', 'error');
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1500);
  };
  return (
    <div className="flex items-center gap-2 rounded-lg bg-slate-950 px-3 py-2">
      <div className="min-w-0 flex-1">
        <p className="label !mb-0">{label}</p>
        <p className="font-mono text-sm break-all">{value ?? note ?? '—'}</p>
      </div>
      <button type="button" className="btn" disabled={!value} onClick={() => void copy()} aria-label={`Copiar ${label}`}>
        {copied ? <Check className="size-4 text-emerald-400" /> : <Copy className="size-4" />} Copiar
      </button>
    </div>
  );
}

/** Falhas de atualização do OPL dizem se o PS2 voltou ao estado anterior. */
function OplFailure({ error }: { error: unknown }) {
  const body = error instanceof ApiError ? error.body : {};
  return (
    <Alert tone="error">
      {body.rollback_succeeded === false && <p className="font-bold">ATENÇÃO: o rollback falhou. Não desligue o console antes de conferir o arquivo.</p>}
      <p>{errorMessage(error)}</p>
      {typeof body.backup_id === 'string' && <p className="font-mono text-xs">Backup: {body.backup_id}</p>}
    </Alert>
  );
}

export function Ps2Tab({ active }: { active: boolean }) {
  const toast = useToast();
  const { epoch } = useEvents();
  const settings = useResource(api.settings, [active]);
  // Outro endereço nas Configurações: o status anterior não vale mais.
  const status = useResource(api.ps2Status, [settings.data?.ps2_ip, settings.data?.ps2_ftp_port]);
  const backups = useResource(api.mcBackups, [epoch]);
  const [busy, setBusy] = useState<string | null>(null);
  const [activity, setActivity] = useState<Ps2Event | null>(null);
  const [restoring, setRestoring] = useState<McBackup | null>(null);
  const [elf, setElf] = useState<File | null>(null);
  const [config, setConfig] = useState<(OplConfig & { crlf: boolean }) | null>(null);
  const [oplError, setOplError] = useState<unknown>(null);

  useEventListener((event) => {
    if (event.type !== 'ps2') return;
    setActivity(event);
    if (event.stage === 'done' && event.operation === 'backup') void backups.reload();
  });

  const run = async (label: string, action: () => Promise<string>, onError?: (error: unknown) => void) => {
    setBusy(label);
    setActivity(null);
    setOplError(null);
    try {
      toast(await action(), 'success');
    } catch (failure) {
      if (onError) onError(failure);
      else toast(errorMessage(failure), 'error');
    } finally {
      setBusy(null);
    }
  };

  const backup = (slot: McSlot) =>
    run(`Backup de ${slot}:/`, async () => {
      const result = await api.backupMc(slot);
      await backups.reload();
      return `Backup de ${slot} concluído: ${result.total_files} arquivo(s).`;
    });

  const restore = (target: McBackup) => {
    setRestoring(null);
    void run(`Restaurando ${target.slot}:/`, async () => {
      await api.restoreMc(target.slot, target.backup_id);
      return `Memory Card ${target.slot} restaurado.`;
    });
  };

  const sendElf = (file: File) => {
    setElf(null);
    void run('Atualizando o OPL', async () => {
      const result = await api.uploadElf(file);
      return `OPL atualizado em ${result.remote_path}.`;
    }, setOplError);
  };

  const loadConfig = () =>
    run('Lendo conf_opl.cfg', async () => {
      const result = await api.oplConfig();
      setConfig({ ...result, crlf: result.content.includes('\r\n') });
      return 'Configuração lida do PS2.';
    }, setOplError);

  const saveConfig = () =>
    run('Gravando conf_opl.cfg', async () => {
      const { content, encoding, crlf } = config!;
      // A caixa de texto usa só LF: devolve as quebras originais.
      const normalized = content.replace(/\r\n/g, '\n');
      const result = await api.saveOplConfig({ encoding, content: crlf ? normalized.replace(/\n/g, '\r\n') : normalized });
      return `Configuração gravada em ${result.remote_path}.`;
    }, setOplError);

  const card = settings.data?.opl_network_card;
  const ps2 = status.data;
  const percent = activity?.bytes_total
    ? (100 * (activity.bytes_done ?? 0)) / activity.bytes_total
    : activity?.stage === 'done' ? 100 : 0;

  return (
    <div className="space-y-4">
      <div className="card !border-blue-700">
        <h2 className="title mb-3">Dados para digitar no OPL</h2>
        {settings.error && <Alert tone="error">{settings.error}</Alert>}
        {card && (
          <>
            <div className="grid gap-2 sm:grid-cols-2">
              <CopyRow label="IP do Servidor" value={card.server_ip} />
              <CopyRow label="Porta SMB" value={String(card.smb_port)} />
              <CopyRow label="Share" value={card.share_name} />
              <CopyRow label="Usuário" value={card.username} note="(sem usuário configurado)" />
              <CopyRow label="Senha" value={null} note={card.password_configured ? 'configurada no .env (não é exibida)' : 'não configurada'} />
              <CopyRow label="IP do PS2" value={card.ps2_ip} note="não configurado" />
            </div>
            {card.server_ip.startsWith('127.') && (
              <div className="mt-3"><Alert tone="warn">O PS2 não alcança o endereço {card.server_ip}. Defina o IP anunciado em <a className="underline" href="#settings">Configurações</a>.</Alert></div>
            )}
            <ol className="mt-3 list-decimal space-y-1 pl-5 text-sm text-slate-400">
              <li>No OPL, abra <b>Network Settings</b> e configure o IP do PS2 (estático ou DHCP).</li>
              <li>Em SMB Server, use o tipo <b>IP</b> e preencha endereço, porta, share, usuário e senha acima.</li>
              <li>Salve as alterações e inicie o modo <b>ETH</b> para listar os jogos.</li>
            </ol>
            <p className="mt-2 text-xs text-slate-500">
              Com o Docker Compose, o servidor SMBv1 isolado sobe junto, no serviço <b>ps2-smb</b>, e compartilha somente a pasta PS2SMB.
              Sem Docker, compartilhe essa pasta por um servidor SMBv1 isolado. O SMBv1 é inseguro: use apenas na rede local e nunca o exponha à internet.
              No Docker, defina <code>PS2HUB_SMB_ADVERTISE_HOST</code> no <code>.env</code> com o IP do computador e altere share, porta e usuário lá, não em Configurações.
            </p>
          </>
        )}
      </div>

      <Alert tone="info">
        O acesso ao <b>MX4SIO via FTP é bloqueado</b> por segurança, pois pode travar o IOP no wLaunchELF. Use a aba
        {' '}<a className="underline" href="#mx4sio">MX4SIO Sync</a> com o cartão montado no computador.
      </Alert>

      <div className="card">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="title">Console (wLaunchELF / FTP)</h2>
          <button type="button" className="btn" disabled={status.loading} onClick={() => void status.reload()}>
            <RefreshCw className={`size-4 ${status.loading ? 'animate-spin' : ''}`} /> Atualizar
          </button>
        </div>
        {status.error && <Alert tone="error">{status.error}</Alert>}
        {ps2 && (
          <div className="mt-2 space-y-1 text-sm text-slate-400">
            <p className="flex flex-wrap items-center gap-2">
              <Badge tone={!ps2.configured ? 'ISO' : ps2.online ? 'ok' : 'erro'}>
                {!ps2.configured ? 'Não configurado' : ps2.online ? 'Online' : 'Offline'}
              </Badge>
              {ps2.ip && <span className="font-mono">{ps2.ip}:{ps2.port}</span>}
              {ps2.latency_ms !== null && <span>{Math.round(ps2.latency_ms)} ms</span>}
            </p>
            {ps2.banner && <p className="font-mono text-xs break-all">{ps2.banner}</p>}
            {ps2.error && <p className="text-xs text-amber-300">{ps2.error}</p>}
          </div>
        )}
      </div>

      {busy && (
        <div className="card space-y-2" aria-live="polite">
          <Spinner label={`${busy}… não desligue o console.`} />
          {activity?.stage === 'progress' && (
            <>
              <Progress value={percent} label={busy} />
              <p className="text-xs break-all text-slate-500">
                {activity.files_done}/{activity.files_total} · {formatBytes(activity.bytes_done)} de {formatBytes(activity.bytes_total)} · {activity.current_path}
              </p>
            </>
          )}
        </div>
      )}

      <div className="card space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="title">Memory Cards</h2>
          <div className="flex gap-2">
            {(['mc0', 'mc1'] as const).map((slot) => (
              <button key={slot} type="button" className="btn btn-primary" disabled={busy !== null} onClick={() => void backup(slot)}>
                <DownloadCloud className="size-4" /> Backup {slot}:/
              </button>
            ))}
          </div>
        </div>
        {backups.error && <Alert tone="error">{backups.error}</Alert>}
        {backups.data?.length === 0 && <p className="text-sm text-slate-500">Nenhum backup ainda.</p>}
        {Boolean(backups.data?.length) && (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="text-xs text-slate-500 uppercase">
                <tr><th className="py-1">Data</th><th>Slot</th><th>PS2</th><th>Arquivos</th><th>Tamanho</th><th><span className="sr-only">Ações</span></th></tr>
              </thead>
              <tbody className="divide-y divide-slate-800">
                {backups.data!.map((item) => (
                  <tr key={`${item.slot}/${item.backup_id}`}>
                    <td className="py-2 pr-3" title={item.backup_id}>{formatDate(item.created_at)}</td>
                    <td className="pr-3 font-mono">{item.slot}</td>
                    <td className="pr-3 font-mono">{item.ps2_ip}</td>
                    <td>{item.total_files}</td>
                    <td className="pr-3">{formatBytes(item.total_bytes)}</td>
                    <td className="text-right"><button type="button" className="btn" disabled={busy !== null} onClick={() => setRestoring(item)}>Restaurar</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div className="card space-y-3">
        <h2 className="title">Atualização do OPL</h2>
        <Alert tone="info">O envio do ELF e a gravação da configuração fazem <b>backup prévio</b> do arquivo existente e <b>rollback automático</b> se a verificação falhar.</Alert>
        {oplError !== null && <OplFailure error={oplError} />}
        <div className="flex flex-wrap gap-2">
          <label className={`btn ${busy ? 'pointer-events-none opacity-50' : ''}`}>
            <Upload className="size-4" /> Enviar OPNPS2LD.ELF
            <input type="file" accept=".elf,.ELF" className="sr-only" disabled={busy !== null}
              onChange={(event) => { setElf(event.target.files?.[0] ?? null); event.target.value = ''; }} />
          </label>
          <button type="button" className="btn" disabled={busy !== null} onClick={() => void loadConfig()}>
            <RefreshCw className="size-4" /> {config ? 'Reler' : 'Carregar'} conf_opl.cfg
          </button>
        </div>
        {config && (
          <>
            <label className="label" htmlFor="opl-config">conf_opl.cfg ({config.encoding})</label>
            <textarea id="opl-config" className="input font-mono" rows={14} spellCheck={false} value={config.content}
              onChange={(event) => setConfig({ ...config, content: event.target.value })} />
            <button type="button" className="btn btn-primary" disabled={busy !== null || !config.content} onClick={() => void saveConfig()}>
              <Save className="size-4" /> Gravar no PS2
            </button>
          </>
        )}
      </div>

      {restoring && (
        <Modal title="Restaurar Memory Card" onClose={() => setRestoring(null)}>
          <Alert tone="warn">
            O backup de {formatDate(restoring.created_at)} vai <b>sobrescrever os saves</b> em {restoring.slot}:/.
            Arquivos do cartão que não estão no backup não são apagados.
          </Alert>
          <div className="mt-4 flex justify-end gap-2">
            <button type="button" className="btn" onClick={() => setRestoring(null)}>Cancelar</button>
            <button type="button" className="btn btn-danger" disabled={busy !== null} onClick={() => restore(restoring)}>Sim, restaurar</button>
          </div>
        </Modal>
      )}
      {elf && (
        <Modal title="Atualizar o OPL" onClose={() => setElf(null)}>
          <p className="text-sm">Enviar <b className="break-all">{elf.name}</b> ({formatBytes(elf.size)}) para substituir o OPL do console?</p>
          <div className="mt-4 flex justify-end gap-2">
            <button type="button" className="btn" onClick={() => setElf(null)}>Cancelar</button>
            <button type="button" className="btn btn-primary" disabled={busy !== null} onClick={() => sendElf(elf)}>Enviar</button>
          </div>
        </Modal>
      )}
    </div>
  );
}
