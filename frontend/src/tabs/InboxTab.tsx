import { useEffect, useRef, useState } from 'react';
import { Play, UploadCloud } from 'lucide-react';
import { api, errorMessage, uploadToInbox } from '../api/client';
import type { AppEvent, InboxJob, JobStage } from '../api/types';
import { useToast } from '../components/Toast';
import { Alert, Badge, Progress, formatBytes, formatDate } from '../components/ui';
import { useEventListener, useEvents } from '../hooks/useEvents';
import { useResource } from '../hooks/useResource';

const EXTENSIONS = ['.iso', '.zso', '.bin', '.cue', '.zip', '.7z'];

const STAGES: Record<JobStage, string> = {
  queued: 'na fila',
  extracting: 'extraindo',
  converting: 'convertendo',
  reading: 'lendo a imagem',
  compressing: 'comprimindo',
  installing: 'instalando',
  done: 'concluído',
  quarantined: 'em quarentena',
  failed: 'falhou (continua na inbox)',
};

interface Upload {
  key: number;
  file: File;
  progress: number;
  state: 'waiting' | 'sending' | 'done' | 'error';
  error?: string;
}

export function describeEvent(event: AppEvent): string {
  if (event.type === 'inbox') {
    return `${event.source_name}: ${STAGES[event.stage]} (${event.progress}%)${event.error ? ` — ${event.error}` : ''}`;
  }
  const detail = event.error ?? ('current_path' in event ? event.current_path : event.path) ?? '';
  const operation = event.type === 'ps2' ? `${event.operation} ` : '';
  return `${operation}${event.stage} ${detail}`.trim();
}

function Job({ job }: { job: InboxJob }) {
  return (
    <li className="space-y-1.5 py-2">
      <div className="flex flex-wrap items-center gap-2">
        <span className="min-w-0 flex-1 truncate text-sm font-medium" title={job.source_name}>{job.source_name}</span>
        <Badge tone={job.status === 'done' ? 'ok' : job.status === 'error' ? 'erro' : 'DVD'}>
          {job.status === 'done' ? 'Concluído' : job.status === 'error' ? 'Erro' : 'Processando'}
        </Badge>
      </div>
      <Progress value={job.progress} label={`Progresso de ${job.source_name}`} />
      <p className="text-xs text-slate-500">{STAGES[job.stage]} · {job.progress}% · {formatDate(job.updated_at)}</p>
      {job.error && <p className="text-xs break-words text-red-300">{job.error}</p>}
      {job.quarantine_file && <p className="text-xs text-amber-300">Movido para inbox/erro/{job.quarantine_file}</p>}
    </li>
  );
}

export function InboxTab({ active }: { active: boolean }) {
  const toast = useToast();
  const { feed, epoch } = useEvents();
  const inbox = useResource(api.inboxJobs, [epoch, active]);
  const [uploads, setUploads] = useState<Upload[]>([]);
  const [dragging, setDragging] = useState(false);
  const [processing, setProcessing] = useState(false);
  const queue = useRef<Promise<void>>(Promise.resolve());
  const counter = useRef(0);
  const reloadTimer = useRef<number | undefined>(undefined);

  useEventListener((event) => {
    if (event.type !== 'inbox') return;
    window.clearTimeout(reloadTimer.current);
    reloadTimer.current = window.setTimeout(() => void inbox.reload(), 300);
  });

  // Soltar um arquivo fora da zona não deve fazer o navegador abri-lo (e sair da página).
  useEffect(() => {
    const block = (event: DragEvent) => event.preventDefault();
    window.addEventListener('dragover', block);
    window.addEventListener('drop', block);
    return () => {
      window.removeEventListener('dragover', block);
      window.removeEventListener('drop', block);
    };
  }, []);

  const uploading = uploads.some((item) => item.state === 'waiting' || item.state === 'sending');
  useEffect(() => {
    if (!uploading) return;
    const warn = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [uploading]);

  const update = (key: number, change: Partial<Upload>) =>
    setUploads((list) => list.map((item) => (item.key === key ? { ...item, ...change } : item)));

  const send = async ({ key, file }: Upload) => {
    update(key, { state: 'sending' });
    try {
      await uploadToInbox(file, (progress) => update(key, { progress }));
      update(key, { state: 'done', progress: 1 });
    } catch (failure) {
      update(key, { state: 'error', error: errorMessage(failure) });
    }
  };

  const addFiles = (files: FileList) => {
    const accepted: Upload[] = [];
    // O `.cue` vai por último, depois dos `.bin` que ele cita.
    const sorted = [...files].sort((a, b) => Number(/\.cue$/i.test(a.name)) - Number(/\.cue$/i.test(b.name)));
    for (const file of sorted) {
      const supported = EXTENSIONS.some((suffix) => file.name.toLowerCase().endsWith(suffix));
      accepted.push({
        key: ++counter.current,
        file,
        progress: 0,
        state: supported ? 'waiting' : 'error',
        error: supported ? undefined : 'extensão não suportada',
      });
    }
    setUploads((list) => [...list, ...accepted]);
    // Um envio por vez, inclusive entre seleções diferentes.
    for (const item of accepted.filter((entry) => entry.state === 'waiting')) {
      queue.current = queue.current.then(() => send(item));
    }
  };

  const process = async () => {
    setProcessing(true);
    try {
      const { processed } = await api.processInbox();
      const failed = processed.filter((result) => result.status === 'error').length;
      toast(
        processed.length
          ? `${processed.length} arquivo(s) processado(s), ${failed} com erro.`
          : 'Nenhum arquivo pronto na inbox.',
        failed ? 'error' : 'success',
      );
    } catch (failure) {
      toast(errorMessage(failure), 'error');
    } finally {
      setProcessing(false);
      void inbox.reload();
    }
  };

  return (
    <div className="space-y-4">
      <label
        onDragOver={(event) => { event.preventDefault(); setDragging(true); }}
        onDragLeave={() => setDragging(false)}
        onDrop={(event) => { event.preventDefault(); setDragging(false); addFiles(event.dataTransfer.files); }}
        className={`card flex cursor-pointer flex-col items-center gap-2 border-2 border-dashed !py-10 text-center focus-within:border-blue-500 ${dragging ? '!border-blue-500 !bg-blue-950/40' : ''}`}>
        <UploadCloud className="size-10 text-blue-500" aria-hidden />
        <span className="font-medium">Arraste imagens aqui ou clique para escolher</span>
        <span className="text-xs text-slate-500">{EXTENSIONS.join(' · ')} — envie o .cue junto com os .bin</span>
        <input type="file" multiple accept={EXTENSIONS.join(',')} className="sr-only"
          onChange={(event) => { if (event.target.files) addFiles(event.target.files); event.target.value = ''; }} />
      </label>

      {uploads.length > 0 && (
        <div className="card space-y-3">
          <div className="flex items-center justify-between">
            <h2 className="title">Envios</h2>
            <button type="button" className="btn" disabled={uploading} onClick={() => setUploads([])}>Limpar</button>
          </div>
          {uploads.map((item) => (
            <div key={item.key} className="space-y-1">
              <div className="flex justify-between gap-2 text-sm">
                <span className="truncate">{item.file.name}</span>
                <span className="shrink-0 text-slate-500">{formatBytes(item.file.size)}</span>
              </div>
              <Progress value={item.progress * 100} label={`Envio de ${item.file.name}`} />
              <p className={`text-xs ${item.state === 'error' ? 'text-red-300' : 'text-slate-500'}`}>
                {item.state === 'waiting' && 'aguardando'}
                {item.state === 'sending' && (item.progress < 1 ? `enviando ${Math.round(item.progress * 100)}%` : 'gravando no servidor…')}
                {item.state === 'done' && 'enviado'}
                {item.state === 'error' && item.error}
              </p>
            </div>
          ))}
        </div>
      )}

      <div className="grid gap-4 lg:grid-cols-2">
        <div className="card">
          <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
            <h2 className="title">Fila de processamento</h2>
            <button type="button" className="btn btn-primary" disabled={processing} onClick={() => void process()}>
              <Play className="size-4" /> {processing ? 'Processando…' : 'Processar Inbox Agora'}
            </button>
          </div>
          {inbox.error && <Alert tone="error">{inbox.error}</Alert>}
          {inbox.data?.jobs.length === 0 && <p className="text-sm text-slate-500">Nenhum job até agora.</p>}
          <ul className="max-h-[32rem] divide-y divide-slate-800 overflow-y-auto">
            {inbox.data?.jobs.map((job) => <Job key={job.id} job={job} />)}
          </ul>
        </div>

        <div className="space-y-4">
          <div className="card">
            <h2 className="title mb-2">Eventos em tempo real</h2>
            {feed.length === 0 && <p className="text-sm text-slate-500">Aguardando eventos…</p>}
            <ul className="max-h-64 space-y-1 overflow-y-auto font-mono text-xs">
              {feed.map(({ key, event }) => (
                <li key={key} className={`break-words ${event.stage === 'error' || (event.type === 'inbox' && event.status === 'error') ? 'text-red-300' : 'text-slate-400'}`}>
                  <span className="text-slate-600">{new Date(event.timestamp).toLocaleTimeString('pt-BR')}</span>{' '}
                  <span className="text-blue-400">[{event.type}]</span> {describeEvent(event)}
                </li>
              ))}
            </ul>
          </div>
          <div className="card">
            <h2 className="title mb-2">Quarentena (inbox/erro/)</h2>
            {!inbox.data?.quarantine.length && <p className="text-sm text-slate-500">Nenhum arquivo em quarentena.</p>}
            <ul className="space-y-1 text-sm">
              {inbox.data?.quarantine.map((file) => (
                <li key={file.name} className="flex justify-between gap-2">
                  <span className="truncate text-amber-200" title={file.name}>{file.name}</span>
                  <span className="shrink-0 text-slate-500">{formatBytes(file.size_bytes)}</span>
                </li>
              ))}
            </ul>
          </div>
        </div>
      </div>
    </div>
  );
}
