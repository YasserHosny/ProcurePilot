import { DOCUMENT } from '@angular/common';
import { Injectable, InjectionToken, inject, signal } from '@angular/core';
import type { NavigationError } from '@angular/router';

const CHUNK_LOAD_ERROR_PATTERNS: readonly string[] = [
  'Failed to fetch dynamically imported module',
  'Importing a module script failed',
  'error loading dynamically imported module',
  'Expected a JavaScript',
  'ChunkLoadError',
  'Loading chunk',
];

export function isChunkLoadError(error: unknown): boolean {
  if (!error) {
    return false;
  }
  if (typeof error === 'object' && error !== null && 'error' in error) {
    const inner = (error as { error: unknown }).error;
    if (inner && isChunkLoadError(inner)) {
      return true;
    }
  }
  const msg =
    error instanceof Error || (typeof error === 'object' && 'message' in error)
      ? String((error as { message: unknown }).message)
      : typeof error === 'string'
        ? error
        : '';

  if (!msg) {
    return false;
  }
  return CHUNK_LOAD_ERROR_PATTERNS.some((pattern) => msg.includes(pattern));
}

export const CHUNK_LOAD_PAGE_RELOAD = new InjectionToken<(url: string) => void>(
  'CHUNK_LOAD_PAGE_RELOAD',
  {
    providedIn: 'root',
    factory: () => {
      const doc = inject(DOCUMENT);
      return (url: string) => doc.location.assign(url);
    },
  },
);

/** Set once reloading has given up, so the app shell can say so instead of staying blank. */
@Injectable({ providedIn: 'root' })
export class ChunkLoadRecoveryState {
  readonly failed = signal(false);
}

/**
 * Wait before each reload of the same URL. During a rolling deploy old and new instances serve side
 * by side for a minute or two, so a reload can miss the same chunk again (PPS-301). Five attempts
 * over about two minutes, then stop: a deploy that is really broken must not reload forever.
 */
export const CHUNK_RELOAD_DELAYS_MS: readonly number[] = [0, 5_000, 15_000, 30_000, 60_000];
/** Attempts older than this no longer count: a later failure is a new deploy. */
const ATTEMPTS_FORGOTTEN_AFTER_MS = 5 * 60_000;

interface ReloadAttempts {
  count: number;
  first: number;
}

function readAttempts(raw: string | null, now: number): ReloadAttempts {
  if (raw) {
    try {
      const parsed = JSON.parse(raw) as Partial<ReloadAttempts>;
      if (
        typeof parsed.count === 'number' &&
        typeof parsed.first === 'number' &&
        now - parsed.first < ATTEMPTS_FORGOTTEN_AFTER_MS
      ) {
        return { count: parsed.count, first: parsed.first };
      }
    } catch {
      // An unreadable record (e.g. the pre-PPS-301 timestamp) starts over.
    }
  }
  return { count: 0, first: now };
}

export function chunkLoadErrorHandler(error: NavigationError): void {
  const cause = error.error ?? error;
  if (!isChunkLoadError(cause)) {
    return;
  }

  const reload = inject(CHUNK_LOAD_PAGE_RELOAD);
  const state = inject(ChunkLoadRecoveryState);
  const url = error.url;
  const storageKey = `pp.chunk_reload:${url}`;
  const now = Date.now();
  let attempts: ReloadAttempts;

  try {
    attempts = readAttempts(sessionStorage.getItem(storageKey), now);
    if (attempts.count >= CHUNK_RELOAD_DELAYS_MS.length) {
      state.failed.set(true);
      return;
    }
    sessionStorage.setItem(
      storageKey,
      JSON.stringify({ count: attempts.count + 1, first: attempts.first }),
    );
  } catch {
    // Without storage a reload could loop forever; say so instead.
    state.failed.set(true);
    return;
  }

  const delay = CHUNK_RELOAD_DELAYS_MS[attempts.count];
  if (delay === 0) {
    reload(url);
  } else {
    setTimeout(() => reload(url), delay);
  }
}
