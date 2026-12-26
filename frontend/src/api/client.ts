import type {
  ArtSlot, Game, GameDetail, GamePatch, HealthResponse, InboxJobs, McBackup, McSlot,
  Mx4sioStatus, Mx4sioSyncResult, OplConfig, OplUpdateResult, ProcessResponse, Ps2Status,
  PublicSettings, EditableSettings, UploadResult, VmcBackup,
} from './types';

export class ApiError extends Error {
  readonly status: number;
  readonly body: Record<string, unknown>;

  constructor(status: number, body: Record<string, unknown>) {
    super(describeDetail(body.detail) || `Erro HTTP ${status}`);
    this.name = 'ApiError';
    this.status = status;
    this.body = body;
  }
}

/** `detail` é texto nos erros do projeto e uma lista nos 422 de validação do FastAPI. */
function describeDetail(detail: unknown): string {
  if (typeof detail === 'string') return detail;
  if (!Array.isArray(detail)) return '';
  return detail
    .map((item: { loc?: unknown[]; msg?: string }) =>
      [item.loc?.filter((part) => part !== 'body').join('.'), item.msg].filter(Boolean).join(': '))
    .join('; ');
}

function parseBody(text: string): Record<string, unknown> {
  try {
    const data: unknown = JSON.parse(text);
    return typeof data === 'object' && data !== null ? (data as Record<string, unknown>) : {};
  } catch {
    return {};
  }
}

export function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(url, init);
  } catch {
    throw new ApiError(0, { detail: 'não foi possível falar com o servidor do hub' });
  }
  if (!response.ok) throw new ApiError(response.status, parseBody(await response.text()));
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

const json = (method: string, body: unknown): RequestInit => ({
  method,
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(body),
});

function form(file: File): FormData {
  const data = new FormData();
  data.append('file', file);
  return data;
}

const enc = encodeURIComponent;

export const api = {
  health: () => request<HealthResponse>('/api/health'),

  games: (params: { q?: string; media?: string; format?: string } = {}) => {
    const query = new URLSearchParams(
      Object.entries(params).filter((entry): entry is [string, string] => Boolean(entry[1])),
    ).toString();
    return request<Game[]>(`/api/games${query ? `?${query}` : ''}`);
  },
  game: (id: number) => request<GameDetail>(`/api/games/${id}`),
  patchGame: (id: number, patch: GamePatch) =>
    request<GameDetail>(`/api/games/${id}`, json('PATCH', patch)),
  deleteGame: (id: number, deleteFile: boolean) =>
    request<void>(`/api/games/${id}?delete_file=${deleteFile}`, { method: 'DELETE' }),
  refreshArt: (id: number) => request<Game>(`/api/games/${id}/refresh-art`, { method: 'POST' }),
  uploadArt: (gameId: string, slot: ArtSlot, file: File) =>
    request<{ url: string }>(`/api/art/${enc(gameId)}/${slot}`, { method: 'POST', body: form(file) }),

  inboxJobs: () => request<InboxJobs>('/api/inbox/jobs'),
  processInbox: () => request<ProcessResponse>('/api/inbox/process', { method: 'POST' }),

  settings: () => request<PublicSettings>('/api/settings'),
  patchSettings: (changes: Partial<EditableSettings>) =>
    request<PublicSettings>('/api/settings', json('PATCH', changes)),

  ps2Status: () => request<Ps2Status>('/api/ps2/ftp/status'),
  mcBackups: () => request<McBackup[]>('/api/ps2/ftp/backups'),
  backupMc: (slot: McSlot) =>
    request<McBackup>(`/api/ps2/ftp/backup/${slot}`, { method: 'POST' }),
  restoreMc: (slot: McSlot, backupId: string) =>
    request<McBackup>(`/api/ps2/ftp/restore/${slot}/${enc(backupId)}`, json('POST', { confirm: true })),
  oplConfig: () => request<OplConfig>('/api/ps2/ftp/opl/config'),
  saveOplConfig: (config: OplConfig) =>
    request<OplUpdateResult>('/api/ps2/ftp/opl/config', json('PUT', config)),
  uploadElf: (file: File) =>
    request<OplUpdateResult>('/api/ps2/ftp/opl/elf', { method: 'POST', body: form(file) }),

  mx4sioStatus: (mountPath: string) =>
    request<Mx4sioStatus>(`/api/mx4sio/status${mountPath ? `?mount_path=${enc(mountPath)}` : ''}`),
  mx4sioSync: (gameIds: number[], mountPath: string) =>
    request<Mx4sioSyncResult>(
      '/api/mx4sio/sync',
      json('POST', { game_ids: gameIds, ...(mountPath ? { mount_path: mountPath } : {}) }),
    ),
  vmcBackups: () => request<VmcBackup[]>('/api/mx4sio/vmc-backups'),
};

/** `fetch` não informa o progresso do envio; por isso `XMLHttpRequest`. */
export function uploadToInbox(
  file: File,
  onProgress: (fraction: number) => void,
): Promise<UploadResult> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', '/api/inbox/upload');
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable) onProgress(event.loaded / event.total);
    };
    xhr.onload = () => {
      const body = parseBody(xhr.responseText);
      if (xhr.status >= 200 && xhr.status < 300) resolve(body as unknown as UploadResult);
      else reject(new ApiError(xhr.status, body));
    };
    xhr.onerror = () => reject(new ApiError(0, { detail: 'a conexão caiu durante o envio' }));
    xhr.onabort = () => reject(new ApiError(0, { detail: 'envio cancelado' }));
    xhr.send(form(file));
  });
}
