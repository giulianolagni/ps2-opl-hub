import { useEffect, useState, type FormEvent } from 'react';
import { Save } from 'lucide-react';
import { api, errorMessage } from '../api/client';
import type { EditableSettings, PublicSettings } from '../api/types';
import { useToast } from '../components/Toast';
import { Alert, Badge, Spinner } from '../components/ui';

type Key = keyof EditableSettings;
type Form = Record<Key, string | boolean>;

const FIELDS: { key: Key; label: string; kind?: 'port'; placeholder?: string }[] = [
  { key: 'ps2_ip', label: 'IP do PS2', placeholder: '192.168.0.10' },
  { key: 'ps2_ftp_port', label: 'Porta FTP', kind: 'port' },
  { key: 'smb_share_name', label: 'Nome do share SMB' },
  { key: 'smb_port', label: 'Porta SMB', kind: 'port' },
  { key: 'smb_advertise_host', label: 'IP anunciado (SMB)', placeholder: 'vazio = IP local detectado' },
  { key: 'smb_username', label: 'Usuário SMB' },
  { key: 'mx4sio_mount_dir', label: 'Diretório padrão do MX4SIO', placeholder: 'caminho absoluto' },
];

const SECRETS = [
  { key: 'smb_password_configured', label: 'Senha SMB' },
  { key: 'ps2_ftp_password_configured', label: 'Senha FTP do PS2' },
  { key: 'steamgriddb_configured', label: 'SteamGridDB' },
  { key: 'igdb_configured', label: 'IGDB' },
] as const;

const KEYS: Key[] = [...FIELDS.map((field) => field.key), 'naming_format', 'zso_auto_compress'];

function toForm(settings: PublicSettings): Form {
  return Object.fromEntries(
    KEYS.map((key) => {
      const value = settings[key];
      return [key, typeof value === 'boolean' ? value : String(value ?? '')];
    }),
  ) as Form;
}

export function SettingsTab({ active }: { active: boolean }) {
  const toast = useToast();
  const [settings, setSettings] = useState<PublicSettings | null>(null);
  const [form, setForm] = useState<Form | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const apply = (value: PublicSettings) => {
    setSettings(value);
    setForm(toForm(value));
    setError(null);
  };

  useEffect(() => {
    // Não recarrega ao voltar para a aba: descartaria edições não salvas.
    if (active && !settings) api.settings().then(apply, (failure) => setError(errorMessage(failure)));
  }, [active, settings]);

  if (!settings || !form) return error ? <Alert tone="error">{error}</Alert> : <Spinner label="Carregando…" />;

  // Só o que mudou: tudo o que é enviado passa a valer acima do `.env`.
  const original = toForm(settings);
  const changed = KEYS.filter((key) => form[key] !== original[key]);

  const save = async (event: FormEvent) => {
    event.preventDefault();
    const patch = Object.fromEntries(
      changed.map((key) => {
        const value = form[key];
        if (typeof value === 'boolean') return [key, value];
        return [key, key.endsWith('_port') ? Number(value) : value.trim()];
      }),
    ) as Partial<EditableSettings>;
    setSaving(true);
    try {
      apply(await api.patchSettings(patch));
      toast('Configurações salvas.', 'success');
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
      setSaving(false);
    }
  };

  const set = (key: Key, value: string | boolean) => setForm({ ...form, [key]: value });

  return (
    <div className="space-y-4">
      <form onSubmit={(event) => void save(event)} className="card space-y-4">
        <h2 className="title">Configurações</h2>
        {error && <Alert tone="error">{error}</Alert>}
        <div className="grid gap-3 sm:grid-cols-2">
          {FIELDS.map(({ key, label, kind, placeholder }) => (
            <div key={key}>
              <label className="label" htmlFor={key}>{label}</label>
              <input id={key} className="input" value={String(form[key])} placeholder={placeholder}
                {...(kind === 'port' ? { type: 'number', min: 1, max: 65535, required: true } : {})}
                required={kind === 'port' || key === 'smb_share_name'}
                onChange={(event) => set(key, event.target.value)} />
            </div>
          ))}
          <div>
            <label className="label" htmlFor="naming">Formato de nomes</label>
            <select id="naming" className="input" value={String(form.naming_format)} onChange={(event) => set('naming_format', event.target.value)}>
              <option value="modern">modern</option>
              <option value="legacy">legacy</option>
            </select>
            <p className="mt-1 font-mono text-xs text-slate-500">
              {form.naming_format === 'legacy' ? 'SLUS_203.12.Nome do Jogo.iso' : 'Nome do Jogo.iso'}
            </p>
            <p className="text-xs text-slate-500">Vale para os próximos jogos; os já instalados não são renomeados.</p>
          </div>
        </div>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" className="accent-blue-600" checked={Boolean(form.zso_auto_compress)}
            onChange={(event) => set('zso_auto_compress', event.target.checked)} />
          Comprimir automaticamente novas imagens para ZSO
        </label>
        <div className="flex gap-2">
          <button type="submit" className="btn btn-primary" disabled={saving || changed.length === 0}>
            <Save className="size-4" /> {saving ? 'Salvando…' : 'Salvar'}
          </button>
          <button type="button" className="btn" disabled={saving || changed.length === 0} onClick={() => apply(settings)}>Descartar</button>
        </div>
      </form>

      <div className="card">
        <h2 className="title">Segredos (somente leitura)</h2>
        <p className="mb-3 text-xs text-slate-500">Definidos apenas no arquivo .env do servidor; os valores nunca são exibidos.</p>
        <ul className="grid gap-2 sm:grid-cols-2">
          {SECRETS.map(({ key, label }) => (
            <li key={key} className="flex items-center justify-between rounded-lg bg-slate-950 px-3 py-2 text-sm">
              {label}
              <Badge tone={settings[key] ? 'ok' : 'ISO'}>{settings[key] ? 'Configurado' : 'Não configurado'}</Badge>
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}
