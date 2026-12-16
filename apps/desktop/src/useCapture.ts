import { useCallback, useEffect, useRef, useState } from 'react';
import { invoke } from '@tauri-apps/api/core';
import type { Api, Capture, CaptureEvent, CaptureRequest, CaptureSource, Segment } from './api';

export type LiveState = {
  capture: Capture;
  segments: Segment[];
  partials: Partial<Record<CaptureSource, string>>;
  levels: Partial<Record<CaptureSource, number>>;
  warnings: string[];
  microphoneProblem: string | null;
};

const begin = (capture: Capture): LiveState => ({ capture, segments: [], partials: {}, levels: {}, warnings: [], microphoneProblem: null });

/** What the screen shows after each event from the local service. */
export function applyEvent(state: LiveState, event: CaptureEvent): LiveState {
  switch (event.type) {
    case 'capture.started': {
      const { segments, ...capture } = event;
      return { ...state, capture, segments: segments ?? state.segments };
    }
    case 'audio.level':
      return { ...state, levels: event.levels, microphoneProblem: event.microphone_problem, capture: { ...state.capture, elapsed_ms: event.elapsed_ms } };
    case 'transcript.partial':
      return { ...state, partials: { ...state.partials, [event.source]: event.text } };
    case 'transcript.segment_final': {
      const partials = { ...state.partials, [event.source]: '' };
      const { id, source, speaker, text, start_ms, end_ms } = event;
      if (!id || state.segments.some((segment) => segment.id === id)) return { ...state, partials };
      const segments = [...state.segments, { id, source, text, start_ms, end_ms, speaker }];
      return { ...state, partials, segments: segments.sort((a, b) => (a.start_ms ?? 0) - (b.start_ms ?? 0)) };
    }
    case 'provider.warning':
      return state.warnings.includes(event.message) ? state : { ...state, warnings: [...state.warnings, event.message] };
    case 'capture.paused':
    case 'capture.resumed':
      return { ...state, levels: {}, capture: { ...state.capture, paused: event.type === 'capture.paused', elapsed_ms: event.elapsed_ms } };
    case 'capture.stopped':
      return state;
  }
}

/** Follows the running recording for as long as the app is open, whichever page is showing. */
export function useCapture(api: Api | null, onEnded: (recordingId: string, reason: string | null) => void) {
  const [live, setLive] = useState<LiveState | null>(null);
  const [stopping, setStopping] = useState(false);
  const ended = useRef(onEnded);
  ended.current = onEnded;
  const id = live?.capture.recording_id ?? null;

  const clear = useCallback(() => { setLive(null); setStopping(false); }, []);

  // After the window or the service restarts, pick up a recording that is already running.
  useEffect(() => {
    clear();
    let current = true;
    api?.currentCapture().then((capture) => { if (current && capture) setLive(begin(capture)); }).catch(() => undefined);
    return () => { current = false; };
  }, [api, clear]);

  useEffect(() => { void invoke('set_recording', { active: id !== null }).catch(() => undefined); }, [id]);

  useEffect(() => {
    if (!api || !id) return;
    let finished = false;
    let retry: ReturnType<typeof setTimeout>;
    let socket: WebSocket;
    const finish = (reason: string | null) => { finished = true; clear(); ended.current(id, reason); };
    const listen = () => {
      socket = api.captureEvents(id);
      socket.onmessage = ({ data }) => {
        const event = JSON.parse(data as string) as CaptureEvent;
        if (event.type === 'capture.stopped') finish(event.reason);
        else setLive((state) => state && applyEvent(state, event));
      };
      socket.onclose = () => {
        if (finished) return;
        // Dropped without a farewell: ask the service whether the recording is still running.
        retry = setTimeout(() => {
          api.currentCapture()
            .then((capture) => {
              if (finished) return;
              if (capture?.recording_id === id) listen();
              else finish(null);
            })
            .catch(() => { if (!finished) finish('The local service stopped. The audio recorded so far is recovered when it restarts.'); });
        }, 1000);
      };
    };
    listen();
    return () => { finished = true; clearTimeout(retry); socket.close(); };
  }, [api, id, clear]);

  const start = useCallback(async (options: CaptureRequest) => {
    if (api) setLive(begin(await api.startCapture(options)));
  }, [api]);

  const pause = useCallback(async (paused: boolean) => {
    if (api && id) await api.controlCapture(id, paused ? 'pause' : 'resume');
  }, [api, id]);

  /** Resolves once the recording is saved. */
  const stop = useCallback(async () => {
    if (!api || !id) return;
    setStopping(true);
    try {
      await api.controlCapture(id, 'stop');
    } catch (error) {
      setStopping(false);
      throw error;
    }
  }, [api, id]);

  return { live, stopping, start, pause, stop };
}
