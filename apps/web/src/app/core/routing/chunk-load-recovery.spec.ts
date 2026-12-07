import { TestBed, fakeAsync, flushMicrotasks, tick } from '@angular/core/testing';
import { Router, provideRouter, withNavigationErrorHandler } from '@angular/router';
import {
  CHUNK_LOAD_PAGE_RELOAD,
  ChunkLoadRecoveryState,
  chunkLoadErrorHandler,
  isChunkLoadError,
} from './chunk-load-recovery';

describe('chunkLoadRecovery', () => {
  let reloadSpy: jasmine.Spy<(url: string) => void>;
  let router: Router;

  beforeEach(() => {
    sessionStorage.clear();
    reloadSpy = jasmine.createSpy('reloadSpy');

    TestBed.configureTestingModule({
      providers: [
        provideRouter(
          [
            {
              path: 'orders/:id',
              loadComponent: () =>
                Promise.reject(
                  new TypeError(
                    'Failed to fetch dynamically imported module: https://x/chunk-AB12.js',
                  ),
                ),
            },
            { path: 'ok', children: [] },
            {
              path: 'other-error',
              loadComponent: () => Promise.reject(new Error('Network disconnected')),
            },
          ],
          withNavigationErrorHandler(chunkLoadErrorHandler),
        ),
        {
          provide: CHUNK_LOAD_PAGE_RELOAD,
          useValue: reloadSpy,
        },
      ],
    });

    router = TestBed.inject(Router);
  });

  afterEach(() => {
    sessionStorage.clear();
  });

  it('recognizes chunk load errors from error message signatures', () => {
    expect(
      isChunkLoadError(
        new TypeError('Failed to fetch dynamically imported module: https://x/chunk-AB12.js'),
      ),
    ).toBeTrue();
    expect(isChunkLoadError(new Error('Importing a module script failed.'))).toBeTrue();
    expect(isChunkLoadError(new Error('error loading dynamically imported module'))).toBeTrue();
    expect(
      isChunkLoadError(
        new Error(
          'Expected a JavaScript module script but the server responded with a MIME type of "text/html"',
        ),
      ),
    ).toBeTrue();
    expect(isChunkLoadError(new Error('ChunkLoadError: Loading chunk 4 failed'))).toBeTrue();
    expect(isChunkLoadError(new Error('Loading chunk 2 failed'))).toBeTrue();
    expect(isChunkLoadError(new Error('Unrelated error'))).toBeFalse();
    expect(isChunkLoadError(null)).toBeFalse();
  });

  it('navigating to /orders/po-1 calls the reload spy once with /orders/po-1', async () => {
    try {
      await router.navigateByUrl('/orders/po-1');
    } catch {
      // navigation rejection is expected
    }
    expect(reloadSpy).toHaveBeenCalledTimes(1);
    expect(reloadSpy).toHaveBeenCalledWith('/orders/po-1');
  });

  it('a non-chunk error does not call the reload spy', async () => {
    try {
      await router.navigateByUrl('/other-error');
    } catch {
      // navigation rejection is expected
    }
    expect(reloadSpy).not.toHaveBeenCalled();
  });

  /** Navigates and lets the rejected chunk import settle. */
  function failNavigation(url = '/orders/po-1'): void {
    router.navigateByUrl(url).catch(() => undefined);
    flushMicrotasks();
  }

  it('retries a repeat failure after a growing delay: a rolling deploy can serve old and new files for minutes (PPS-301)', fakeAsync(() => {
    failNavigation();
    expect(reloadSpy).toHaveBeenCalledTimes(1);

    failNavigation();
    expect(reloadSpy).toHaveBeenCalledTimes(1);
    tick(4_999);
    expect(reloadSpy).toHaveBeenCalledTimes(1);
    tick(1);
    expect(reloadSpy).toHaveBeenCalledTimes(2);
    expect(reloadSpy).toHaveBeenCalledWith('/orders/po-1');

    failNavigation();
    tick(14_999);
    expect(reloadSpy).toHaveBeenCalledTimes(2);
    tick(1);
    expect(reloadSpy).toHaveBeenCalledTimes(3);
  }));

  it('stops after five attempts and reports the failure instead of leaving a blank page', fakeAsync(() => {
    const state = TestBed.inject(ChunkLoadRecoveryState);
    for (const wait of [0, 5_000, 15_000, 30_000, 60_000]) {
      failNavigation();
      tick(wait);
    }
    expect(reloadSpy).toHaveBeenCalledTimes(5);
    expect(state.failedUrl()).toBeNull();

    failNavigation();
    tick(120_000);
    expect(reloadSpy).toHaveBeenCalledTimes(5);
    expect(state.failedUrl()).toBe('/orders/po-1');
  }));

  it('a new navigation cancels a pending retry, so it never pulls the user off a page they moved to (review F1)', fakeAsync(() => {
    failNavigation();
    failNavigation();
    router.navigateByUrl('/ok');
    flushMicrotasks();
    tick(60_000);
    expect(reloadSpy).toHaveBeenCalledTimes(1);
  }));

  it('repeated failures while a retry waits keep one retry and spend one attempt (review F2)', fakeAsync(() => {
    failNavigation();
    failNavigation();
    failNavigation();
    failNavigation();
    tick(5_000);
    expect(reloadSpy).toHaveBeenCalledTimes(2);
    expect(JSON.parse(sessionStorage.getItem('pp.chunk_reload:/orders/po-1') ?? '{}').count).toBe(2);
  }));

  it('a later successful navigation clears the failure (review F4)', fakeAsync(() => {
    const state = TestBed.inject(ChunkLoadRecoveryState);
    state.failedUrl.set('/orders/po-1');
    router.navigateByUrl('/ok');
    flushMicrotasks();
    expect(state.failedUrl()).toBeNull();
  }));

  it('starts over when the last attempt was long ago', fakeAsync(() => {
    sessionStorage.setItem(
      'pp.chunk_reload:/orders/po-1',
      JSON.stringify({ count: 5, first: Date.now() - 10 * 60_000 }),
    );
    failNavigation();
    expect(reloadSpy).toHaveBeenCalledTimes(1);
  }));

  it('does not reload when sessionStorage.getItem throws', async () => {
    spyOn(Storage.prototype, 'getItem').and.throwError('Storage blocked');
    try {
      await router.navigateByUrl('/orders/po-1');
    } catch {
      // navigation rejection is expected
    }
    expect(reloadSpy).not.toHaveBeenCalled();
  });

  it('does not reload when sessionStorage.setItem throws', async () => {
    spyOn(Storage.prototype, 'setItem').and.throwError('QuotaExceededError');
    try {
      await router.navigateByUrl('/orders/po-2');
    } catch {
      // navigation rejection is expected
    }
    expect(reloadSpy).not.toHaveBeenCalled();
  });
});
