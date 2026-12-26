import { createContext, useCallback, useContext, useRef, useState, type ReactNode } from 'react';
import { X } from 'lucide-react';

type Tone = 'success' | 'error' | 'info';
interface Toast { id: number; tone: Tone; text: string }

const ToastContext = createContext<(text: string, tone?: Tone) => void>(() => {});
export const useToast = () => useContext(ToastContext);

const TONES: Record<Tone, string> = {
  success: 'border-emerald-700 bg-emerald-950',
  error: 'border-red-700 bg-red-950',
  info: 'border-blue-700 bg-blue-950',
};

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([]);
  const counter = useRef(0);
  const dismiss = (id: number) => setToasts((list) => list.filter((toast) => toast.id !== id));

  const push = useCallback((text: string, tone: Tone = 'info') => {
    const id = ++counter.current;
    setToasts((list) => [...list, { id, tone, text }].slice(-5));
    // Erros ficam até serem fechados.
    if (tone !== 'error') window.setTimeout(() => dismiss(id), 5000);
  }, []);

  return (
    <ToastContext.Provider value={push}>
      {children}
      <div aria-live="polite" className="fixed right-4 bottom-4 z-[60] flex w-80 max-w-[90vw] flex-col gap-2">
        {toasts.map((toast) => (
          <div key={toast.id} className={`flex items-start gap-2 rounded-lg border p-3 text-sm shadow-xl ${TONES[toast.tone]}`}>
            <span className="min-w-0 flex-1 break-words">{toast.text}</span>
            <button type="button" aria-label="Fechar aviso" onClick={() => dismiss(toast.id)}>
              <X className="size-4" />
            </button>
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  );
}
