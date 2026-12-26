// Espelho dos modelos de `backend/app/api/` e dos serviços que eles serializam.

export type Media = 'CD' | 'DVD';
export type FileFormat = 'iso' | 'zso';
export type ArtSlot = 'COV' | 'COV2' | 'BG' | 'ICO' | 'LGO' | 'SCR';
export type McSlot = 'mc0' | 'mc1';

export interface HealthResponse {
  status: string;
  version: string;
  watcher_running: boolean;
  games_count: number;
  pending_art_count: number;
}

export interface Game {
  id: number;
  game_id: string;
  title: string;
  relative_path: string;
  media: Media;
  format: FileFormat;
  size_bytes: number;
  file_size_bytes: number;
  vmode: string;
  version: string | null;
  has_cover: boolean;
  art_pending: boolean;
  job_id: number | null;
  created_at: string | null;
  updated_at: string | null;
  art_slots: ArtSlot[];
  cover_url: string | null;
}

export interface GameDetail extends Game {
  cfg: { values: Record<string, string>; text: string } | null;
}

export interface GamePatch {
  title?: string;
  /** `null` remove a chave do `.cfg`. */
  cfg?: Record<string, string | number | null>;
}

export type JobStatus = 'processing' | 'done' | 'error';
export type JobStage =
  | 'queued' | 'extracting' | 'converting' | 'reading' | 'compressing'
  | 'installing' | 'done' | 'quarantined' | 'failed';

export interface InboxJob {
  id: number;
  source_name: string;
  status: JobStatus;
  stage: JobStage;
  progress: number;
  error: string | null;
  quarantine_file: string | null;
  created_at: string;
  updated_at: string;
}

export interface QuarantineFile {
  name: string;
  size_bytes: number;
}

export interface InboxJobs {
  jobs: InboxJob[];
  quarantine: QuarantineFile[];
}

export interface UploadResult {
  name: string;
  size_bytes: number;
}

export interface ProcessResponse {
  processed: {
    job_id: number;
    status: JobStatus;
    error: string | null;
    retained: boolean;
    games: Game[];
  }[];
}

export interface Ps2Status {
  configured: boolean;
  online: boolean;
  ip: string | null;
  port: number;
  latency_ms: number | null;
  banner: string | null;
  error: string | null;
}

export interface McBackup {
  backup_id: string;
  slot: McSlot;
  created_at: string;
  ps2_ip: string;
  total_files: number;
  total_bytes: number;
}

export interface OplConfig {
  content: string;
  encoding: 'utf-8' | 'latin-1';
}

export interface OplUpdateResult {
  remote_path: string;
  size: number;
  sha256: string;
  backup_id: string | null;
}

export interface CardGame {
  name: string;
  media: Media;
  size_bytes: number;
}

export interface Mx4sioStatus {
  mount_path: string | null;
  mounted: boolean;
  marker_found: boolean;
  free_bytes: number | null;
  total_bytes: number | null;
  games: CardGame[];
  error: string | null;
}

export interface Mx4sioSyncResult {
  vmc_backup_id: string | null;
  copied_files: string[];
  skipped_files: string[];
  bytes_copied: number;
  logs: string[];
}

export interface VmcBackup {
  backup_id: string;
  created_at: string;
  mount_path: string;
  total_files: number;
  total_bytes: number;
  files: { name: string; size: number; sha256: string }[];
}

export interface EditableSettings {
  ps2_ip: string | null;
  ps2_ftp_port: number;
  naming_format: 'modern' | 'legacy';
  zso_auto_compress: boolean;
  smb_share_name: string;
  smb_port: number;
  smb_username: string | null;
  smb_advertise_host: string | null;
  mx4sio_mount_dir: string | null;
}

export interface PublicSettings extends EditableSettings {
  smb_password_configured: boolean;
  ps2_ftp_password_configured: boolean;
  steamgriddb_configured: boolean;
  igdb_configured: boolean;
  opl_network_card: {
    server_ip: string;
    smb_port: number;
    share_name: string;
    username: string | null;
    password_configured: boolean;
    ps2_ip: string | null;
    ps2_ftp_port: number;
  };
}

interface EventBase {
  timestamp: string;
}

export interface InboxEvent extends EventBase {
  type: 'inbox';
  job_id: number;
  source_name: string;
  status: JobStatus;
  stage: JobStage;
  progress: number;
  error: string | null;
}

export interface Ps2Event extends EventBase {
  type: 'ps2';
  operation: 'backup' | 'restore' | 'opl_elf' | 'opl_config';
  stage: 'start' | 'progress' | 'done' | 'error';
  slot?: string;
  backup_id?: string;
  path?: string;
  error?: string;
  current_path?: string;
  files_done?: number;
  files_total?: number;
  bytes_done?: number;
  bytes_total?: number;
}

export interface Mx4sioEvent extends EventBase {
  type: 'mx4sio';
  stage: 'vmc_backup' | 'copy' | 'done' | 'error';
  path?: string;
  files_done?: number;
  files_total?: number;
  copied?: number;
  skipped?: number;
  bytes_copied?: number;
  error?: string;
}

export type AppEvent = InboxEvent | Ps2Event | Mx4sioEvent;
