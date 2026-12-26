import { createContext, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import type { AppEvent } from '../api/types';

const FEED_SIZE = 100;
const TYPES = ['inbox', 'ps2', 'mx4sio'] as const;

export interface FeedEntry {
  key: number;
  event: AppEvent;
}

type Listener = (event: AppEvent) => void;

interface EventsValue {
  connected: boolean;
  /** Cresce a cada (re)conexão: eventos podem ter sido perdidos, então recarregue. */
  epoch: number;
  feed: FeedEntry[];
  subscribe: (listener: Listener) => () => void;
}

const EventsContext = createContext<EventsValue | null>(null);

export function EventsProvider({ children }: { children: ReactNode }) {
  const [connected, setConnected] = useState(false);
  const [epoch, setEpoch] = useState(0);
  const [feed, setFeed] = useState<FeedEntry[]>([]);
  const listeners = useRef(new Set<Listener>());
  const counter = useRef(0);

  useEffect(() => {
    let source: EventSource;
    let retry: number | undefined;

    const onMessage = (message: MessageEvent<string>) => {
      let event: AppEvent;
      try {
        event = JSON.parse(message.data) as AppEvent;
      } catch {
        return;
      }
      const key = ++counter.current;
      setFeed((current) => [{ key, event }, ...current].slice(0, FEED_SIZE));
      listeners.current.forEach((listener) => listener(event));
    };

    const connect = () => {
      source = new EventSource('/api/events');
      source.onopen = () => {
        setConnected(true);
        setEpoch((value) => value + 1);
      };
      source.onerror = () => {
        setConnected(false);
        // Depois de uma resposta de erro (p.ex. proxy sem backend) o navegador desiste.
        if (source.readyState === EventSource.CLOSED) {
          window.clearTimeout(retry);
          retry = window.setTimeout(connect, 3000);
        }
      };
      // Os eventos têm nome: `onmessage` nunca seria chamado.
      TYPES.forEach((type) => source.addEventListener(type, onMessage));
    };

    connect();
    return () => {
      window.clearTimeout(retry);
      source.close();
    };
  }, []);

  const value = useMemo<EventsValue>(
    () => ({
      connected,
      epoch,
      feed,
      subscribe: (listener) => {
        listeners.current.add(listener);
        return () => void listeners.current.delete(listener);
      },
    }),
    [connected, epoch, feed],
  );

  return <EventsContext.Provider value={value}>{children}</EventsContext.Provider>;
}

export function useEvents(): EventsValue {
  const value = useContext(EventsContext);
  if (!value) throw new Error('useEvents precisa do EventsProvider');
  return value;
}

/** Chama `listener` para cada evento recebido enquanto o componente existir. */
export function useEventListener(listener: Listener): void {
  const { subscribe } = useEvents();
  const latest = useRef(listener);
  useEffect(() => {
    latest.current = listener;
  });
  // `subscribe` muda a cada evento, mas o conjunto de ouvintes é o mesmo.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => subscribe((event) => latest.current(event)), []);
}
