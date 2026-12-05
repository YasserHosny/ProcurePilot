import { HttpClient, HttpContext, provideHttpClient, withInterceptors, withXhr } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed, fakeAsync, tick } from '@angular/core/testing';
import { Router } from '@angular/router';
import { firstValueFrom } from 'rxjs';

import { ApiService } from '../api/api.service';
import type { Session } from '../api/models';
import { authInterceptor } from './auth.interceptor';
import { SEND_SESSION_TOKEN } from './http-context';
import { ImmediateSessionLock, SessionLock } from './session-lock';
import { restoreSessionOnStartup } from './session-initializer';
import { REFRESH_LEAD_MS, SessionService, SessionSupersededError } from './session.service';

/** The stored session (PPS-270): one `pp.session` value holding both tokens. */
function storedPair(): { access_token: string | null; refresh_token: string | null } {
  const raw = localStorage.getItem('pp.session');
  return raw ? JSON.parse(raw) : { access_token: null, refresh_token: null };
}
const storedAccess = (): string | null => storedPair().access_token;
const storedRefresh = (): string | null => storedPair().refresh_token;
function storePair(access: string | null, refresh: string | null): void {
  if (access === null && refresh === null) localStorage.removeItem('pp.session');
  else localStorage.setItem('pp.session', JSON.stringify({ access_token: access, refresh_token: refresh }));
}
const setStoredAccess = (access: string | null): void => storePair(access, storedRefresh());
const setStoredRefresh = (refresh: string | null): void => storePair(storedAccess(), refresh);

/** A JWT-shaped token whose payload carries `exp` (seconds). Signature is irrelevant client-side. */
function jwt(
  expSecondsFromNow: number,
  marker = 'x',
  tenantId?: string,
  sub?: string,
  sessionId?: string,
): string {
  const exp = Math.floor(Date.now() / 1000) + expSecondsFromNow;
  const payload = btoa(JSON.stringify({ exp, marker, tenant_id: tenantId, sub, session_id: sessionId }))
    .replace(/\+/g, '-')
    .replace(/\//g, '_')
    .replace(/=+$/, '');
  return `header.${payload}.sig`;
}

function session(access: string, refresh: string): Session {
  return {
    access_token: access,
    refresh_token: refresh,
    expires_in: 3600,
    user: {
      id: 'member',
      email: 'buyer@example.com',
      role: 'buyer',
      preferred_locale: null,
      mfa_enabled: false,
      tenant: {
        id: 'tenant-a',
        name: 'Pilot',
        slug: 'pilot',
        region: 'EG',
        currency: 'EGP',
        tax_model: 'standard',
        default_locale: 'en',
        created_at: '',
      },
    },
  } as unknown as Session;
}

describe('authInterceptor token refresh (demo finding 29)', () => {
  let http: HttpClient;
  let backend: HttpTestingController;
  let sessionService: SessionService;
  let navigate: jasmine.Spy;

  const expired = jwt(-10, 'old');
  const renewed = jwt(3600, 'new');

  beforeEach(() => {
    localStorage.clear();
    navigate = jasmine.createSpy('navigate').and.resolveTo(true);
    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(withXhr(), withInterceptors([authInterceptor])),
        provideHttpClientTesting(),
        { provide: Router, useValue: { navigate } },
        { provide: SessionLock, useClass: ImmediateSessionLock },
      ],
    });
    http = TestBed.inject(HttpClient);
    backend = TestBed.inject(HttpTestingController);
    sessionService = TestBed.inject(SessionService);
    setStoredAccess(expired);
    setStoredRefresh('refresh-1');
  });

  afterEach(() => {
    sessionService.logout();
    backend.verify();
    localStorage.clear();
  });

  it('on a 401 refreshes once and replays the request with the new token', async () => {
    const result = firstValueFrom(http.get<{ ok: boolean }>('/api/v1/requests'));

    const first = backend.expectOne('/api/v1/requests');
    expect(first.request.headers.get('Authorization')).toBe(`Bearer ${expired}`);
    first.flush({ code: 'auth.unauthenticated' }, { status: 401, statusText: 'Unauthorized' });

    const refresh = backend.expectOne('/api/v1/auth/refresh');
    expect(refresh.request.method).toBe('POST');
    expect(refresh.request.body).toEqual({ refresh_token: 'refresh-1' });
    // The client never names a tenant: the workspace comes back inside the token.
    expect(Object.keys(refresh.request.body as object)).toEqual(['refresh_token']);
    refresh.flush(session(renewed, 'refresh-2'));

    const replay = backend.expectOne('/api/v1/requests');
    expect(replay.request.headers.get('Authorization')).toBe(`Bearer ${renewed}`);
    replay.flush({ ok: true });

    expect(await result).toEqual({ ok: true });
    expect(storedAccess()).toBe(renewed);
    expect(storedRefresh()).toBe('refresh-2');
    expect(sessionService.tenant()?.id).toBe('tenant-a');
    expect(navigate).not.toHaveBeenCalled();
  });

  it('parallel 401s share a single refresh, then all replay', async () => {
    const results = Promise.all([
      firstValueFrom(http.get('/api/v1/a')),
      firstValueFrom(http.get('/api/v1/b')),
      firstValueFrom(http.get('/api/v1/c')),
    ]);

    for (const url of ['/api/v1/a', '/api/v1/b', '/api/v1/c']) {
      backend.expectOne(url).flush(null, { status: 401, statusText: 'Unauthorized' });
    }

    const refreshes = backend.match('/api/v1/auth/refresh');
    expect(refreshes.length).toBe(1);
    refreshes[0].flush(session(renewed, 'refresh-2'));

    for (const url of ['/api/v1/a', '/api/v1/b', '/api/v1/c']) {
      const replay = backend.expectOne(url);
      expect(replay.request.headers.get('Authorization')).toBe(`Bearer ${renewed}`);
      replay.flush(url);
    }
    expect(await results).toEqual(['/api/v1/a', '/api/v1/b', '/api/v1/c']);
  });

  it('a 401 that lands after a refresh already finished replays without refreshing again', async () => {
    const early = firstValueFrom(http.get('/api/v1/early'));
    const late = firstValueFrom(http.get('/api/v1/late'));

    backend.expectOne('/api/v1/early').flush(null, { status: 401, statusText: 'Unauthorized' });
    backend.expectOne('/api/v1/auth/refresh').flush(session(renewed, 'refresh-2'));
    backend.expectOne('/api/v1/early').flush('early');

    // Sent with the old token before the refresh completed; its 401 arrives afterwards.
    backend.expectOne('/api/v1/late').flush(null, { status: 401, statusText: 'Unauthorized' });
    backend.expectNone('/api/v1/auth/refresh');
    const lateReplay = backend.expectOne('/api/v1/late');
    expect(lateReplay.request.headers.get('Authorization')).toBe(`Bearer ${renewed}`);
    lateReplay.flush('late');

    expect(await early).toBe('early');
    expect(await late).toBe('late');
  });

  it('signs out and routes to sign-in when the refresh fails', async () => {
    const result = firstValueFrom(http.get('/api/v1/requests'));

    backend.expectOne('/api/v1/requests').flush(null, { status: 401, statusText: 'Unauthorized' });
    backend
      .expectOne('/api/v1/auth/refresh')
      .flush({ code: 'auth.unauthenticated' }, { status: 401, statusText: 'Unauthorized' });

    await expectAsync(result).toBeRejected();
    expect(storedAccess()).toBeNull();
    expect(storedRefresh()).toBeNull();
    expect(navigate).toHaveBeenCalledWith(['/auth/sign-in']);
    backend.expectNone('/api/v1/requests');
  });

  it('signs out instead of looping when the replayed request is refused again', async () => {
    const result = firstValueFrom(http.get('/api/v1/requests'));

    backend.expectOne('/api/v1/requests').flush(null, { status: 401, statusText: 'Unauthorized' });
    backend.expectOne('/api/v1/auth/refresh').flush(session(renewed, 'refresh-2'));
    // e.g. the membership was removed: a fresh token still cannot reach the workspace.
    backend.expectOne('/api/v1/requests').flush(null, { status: 401, statusText: 'Unauthorized' });

    await expectAsync(result).toBeRejected();
    backend.expectNone('/api/v1/auth/refresh');
    expect(navigate).toHaveBeenCalledWith(['/auth/sign-in']);
    expect(storedAccess()).toBeNull();
  });

  it('does not try to refresh a failed sign-in', async () => {
    const result = firstValueFrom(http.post('/api/v1/auth/login', {}));
    backend.expectOne('/api/v1/auth/login').flush(null, { status: 401, statusText: 'Unauthorized' });

    await expectAsync(result).toBeRejected();
    backend.expectNone('/api/v1/auth/refresh');
  });

  it('an expired password-reset link neither refreshes nor signs the visitor out (PP-28)', async () => {
    const result = firstValueFrom(http.post('/api/v1/auth/password-update', {}));
    backend
      .expectOne('/api/v1/auth/password-update')
      .flush({ code: 'auth.unauthenticated' }, { status: 401, statusText: 'Unauthorized' });

    await expectAsync(result).toBeRejected();
    backend.expectNone('/api/v1/auth/refresh');
    expect(navigate).not.toHaveBeenCalled();
    expect(storedAccess()).toBe(expired);
    expect(storedRefresh()).toBe('refresh-1');
  });

  it('a 401 from outside our API neither refreshes nor signs out', async () => {
    const result = firstValueFrom(http.get('/i18n/en.json'));
    const req = backend.expectOne('/i18n/en.json');
    expect(req.request.headers.has('Authorization')).toBeFalse();
    req.flush(null, { status: 401, statusText: 'Unauthorized' });

    await expectAsync(result).toBeRejected();
    backend.expectNone('/api/v1/auth/refresh');
    expect(navigate).not.toHaveBeenCalled();
    expect(storedAccess()).toBe(expired);
    expect(storedRefresh()).toBe('refresh-1');
  });

  it('never sends the bearer token to a presigned storage URL', async () => {
    const url = 'https://storage.example.test/bucket/quote.pdf?X-Amz-Signature=abc';
    const result = firstValueFrom(http.put(url, new Blob(['x'])));
    const req = backend.expectOne(url);
    expect(req.request.headers.has('Authorization')).toBeFalse();
    req.flush(null, { status: 401, statusText: 'Unauthorized' }); // e.g. the URL expired

    await expectAsync(result).toBeRejected();
    expect(navigate).not.toHaveBeenCalled();
    expect(storedRefresh()).toBe('refresh-1');
  });

  it('sends the token to the Storage upload URL our API issued, without touching the session on 401', async () => {
    // documents/service.py `_signed_upload_url`: a Storage object URL authorised by the JWT.
    setStoredAccess(renewed);
    const api = TestBed.inject(ApiService);
    const url = 'http://127.0.0.1:54321/storage/v1/object/quotation-documents/t/d/quote.pdf';

    const ok = firstValueFrom(api.uploadFileToStorage(url, new File(['x'], 'quote.pdf')));
    const put = backend.expectOne(url);
    expect(put.request.headers.get('Authorization')).toBe(`Bearer ${renewed}`);
    put.flush(null);
    await ok;

    const fields = firstValueFrom(api.uploadFileToStorage(url, new File(['x'], 'q.pdf'), { k: 'v' }));
    const post = backend.expectOne(url);
    expect(post.request.headers.get('Authorization')).toBe(`Bearer ${renewed}`);
    post.flush(null, { status: 401, statusText: 'Unauthorized' });

    await expectAsync(fields).toBeRejected();
    backend.expectNone('/api/v1/auth/refresh');
    expect(navigate).not.toHaveBeenCalled();
    expect(storedRefresh()).toBe('refresh-1');
  });

  it('does not treat a lookalike path as our API', async () => {
    const result = firstValueFrom(http.get('/api/v1-other/thing'));
    const req = backend.expectOne('/api/v1-other/thing');
    expect(req.request.headers.has('Authorization')).toBeFalse();
    req.flush(null);
    await result;
  });

  it('a rate-limited refresh fails the request but keeps the session', async () => {
    const result = firstValueFrom(http.get('/api/v1/requests'));

    backend.expectOne('/api/v1/requests').flush(null, { status: 401, statusText: 'Unauthorized' });
    backend
      .expectOne('/api/v1/auth/refresh')
      .flush({ code: 'rate_limited' }, { status: 429, statusText: 'Too Many Requests' });

    await expectAsync(result).toBeRejected();
    expect(navigate).not.toHaveBeenCalled();
    expect(storedRefresh()).toBe('refresh-1');
  });

  describe('workspace switch', () => {
    const switchUrl = '/api/v1/me/active-workspace';

    it('with an expired access token, refreshes first and sends the rotated refresh token', async () => {
      const switched = firstValueFrom(sessionService.switchWorkspace('tenant-b'));

      // No doomed PUT with the expired token and the about-to-be-spent refresh token.
      backend.expectNone(switchUrl);
      const refresh = backend.expectOne('/api/v1/auth/refresh');
      expect(refresh.request.body).toEqual({ refresh_token: 'refresh-1' });
      refresh.flush(session(renewed, 'refresh-2'));

      const put = backend.expectOne(switchUrl);
      expect(put.request.headers.get('Authorization')).toBe(`Bearer ${renewed}`);
      expect(put.request.body).toEqual({ tenant_id: 'tenant-b', refresh_token: 'refresh-2' });
      put.flush(session(jwt(3600, 'b'), 'refresh-3'));

      await switched;
      expect(storedRefresh()).toBe('refresh-3');
      expect(navigate).not.toHaveBeenCalled();
    });

    it('during an in-flight refresh, waits for it instead of spending the same token', async () => {
      const pending = firstValueFrom(http.get('/api/v1/requests'));
      backend.expectOne('/api/v1/requests').flush(null, { status: 401, statusText: 'Unauthorized' });
      const refresh = backend.expectOne('/api/v1/auth/refresh');

      const switched = firstValueFrom(sessionService.switchWorkspace('tenant-b'));
      backend.expectNone(switchUrl);
      refresh.flush(session(renewed, 'refresh-2'));

      backend.expectOne('/api/v1/requests').flush('ok');
      const put = backend.expectOne(switchUrl);
      expect(put.request.body).toEqual({ tenant_id: 'tenant-b', refresh_token: 'refresh-2' });
      put.flush(session(jwt(3600, 'b'), 'refresh-3'));
      backend.expectNone('/api/v1/auth/refresh');

      expect(await pending).toBe('ok');
      await switched;
      expect(navigate).not.toHaveBeenCalled();
    });

    it('when the PUT itself gets a 401, the replay carries the refresh token the refresh just issued', async () => {
      setStoredAccess(jwt(1800, 'revoked-server-side'));
      const switched = firstValueFrom(sessionService.switchWorkspace('tenant-b'));

      const first = backend.expectOne(switchUrl);
      expect(first.request.body).toEqual({ tenant_id: 'tenant-b', refresh_token: 'refresh-1' });
      first.flush(null, { status: 401, statusText: 'Unauthorized' });

      backend.expectOne('/api/v1/auth/refresh').flush(session(renewed, 'refresh-2'));

      const replay = backend.expectOne(switchUrl);
      expect(replay.request.headers.get('Authorization')).toBe(`Bearer ${renewed}`);
      expect(replay.request.body).toEqual({ tenant_id: 'tenant-b', refresh_token: 'refresh-2' });
      replay.flush(session(jwt(3600, 'b'), 'refresh-3'));

      await switched;
      expect(storedRefresh()).toBe('refresh-3');
      expect(navigate).not.toHaveBeenCalled();
    });

    it('the proactive refresh stands down while a switch is out', fakeAsync(() => {
      sessionService.adopt(session(jwt(300, 'a'), 'refresh-1'));
      tick(1_000);
      sessionService.switchWorkspace('tenant-b').subscribe();
      const put = backend.expectOne(switchUrl);

      tick(300_000); // the timer for the old token fires mid-switch
      backend.expectNone('/api/v1/auth/refresh');

      put.flush(session(jwt(3600, 'b'), 'refresh-2'));
      expect(storedRefresh()).toBe('refresh-2');
      sessionService.logout();
    }));
  });

  it('passes other errors through untouched', async () => {
    const result = firstValueFrom(http.get('/api/v1/requests'));
    backend.expectOne('/api/v1/requests').flush(null, { status: 403, statusText: 'Forbidden' });

    await expectAsync(result).toBeRejected();
    backend.expectNone('/api/v1/auth/refresh');
    expect(navigate).not.toHaveBeenCalled();
  });

  it('on start, renews an expired stored token instead of calling /me with it', async () => {
    const restored = firstValueFrom(TestBed.runInInjectionContext(() => restoreSessionOnStartup()));

    backend.expectNone('/api/v1/me');
    backend.expectOne('/api/v1/auth/refresh').flush(session(renewed, 'refresh-2'));

    expect(await restored).toBeNull();
    expect(sessionService.isAuthenticated()).toBeTrue();
    expect(storedAccess()).toBe(renewed);
  });

  it('on start, a failed renewal leaves the person signed out, not broken', async () => {
    const restored = firstValueFrom(TestBed.runInInjectionContext(() => restoreSessionOnStartup()));

    backend
      .expectOne('/api/v1/auth/refresh')
      .flush(null, { status: 401, statusText: 'Unauthorized' });

    expect(await restored).toBeNull();
    expect(sessionService.isAuthenticated()).toBeFalse();
    expect(storedRefresh()).toBeNull();
  });

  it('on start, a rate-limited renewal keeps the tokens for the next load', async () => {
    const restored = firstValueFrom(TestBed.runInInjectionContext(() => restoreSessionOnStartup()));

    backend
      .expectOne('/api/v1/auth/refresh')
      .flush(null, { status: 429, statusText: 'Too Many Requests' });

    expect(await restored).toBeNull();
    expect(sessionService.isAuthenticated()).toBeFalse();
    expect(storedRefresh()).toBe('refresh-1');
  });

  it('on start, a still-valid token restores through /me without refreshing', async () => {
    setStoredAccess(jwt(1800));
    const restored = firstValueFrom(TestBed.runInInjectionContext(() => restoreSessionOnStartup()));

    backend.expectNone('/api/v1/auth/refresh');
    backend.expectOne('/api/v1/me').flush(session('unused', 'unused').user);

    expect(await restored).toBeNull();
    expect(sessionService.isAuthenticated()).toBeTrue();
  });

  it('refreshes proactively shortly before the access token expires', fakeAsync(() => {
    const lifetimeSeconds = 300;
    sessionService.adopt(session(jwt(lifetimeSeconds), 'refresh-1'));

    tick(lifetimeSeconds * 1000 - REFRESH_LEAD_MS - 1_000);
    backend.expectNone('/api/v1/auth/refresh');

    tick(2_000);
    backend.expectOne('/api/v1/auth/refresh').flush(session(renewed, 'refresh-2'));
    expect(storedAccess()).toBe(renewed);

    sessionService.logout();
  }));

  it('a late timer, visibility wake and interceptor share one refresh after hours idle', fakeAsync(() => {
    sessionService.adopt(session(jwt(300), 'refresh-1'));
    const now = Date.now();
    spyOn(Date, 'now').and.returnValue(now + 8 * 60 * 60 * 1000);
    spyOnProperty(document, 'visibilityState', 'get').and.returnValue('visible');
    document.dispatchEvent(new Event('visibilitychange'));
    const refresh = backend.expectOne('/api/v1/auth/refresh');
    http.get('/api/v1/orders').subscribe();
    backend.expectOne('/api/v1/orders').flush(null, { status: 401, statusText: 'Unauthorized' });
    tick(300_000);
    backend.expectNone('/api/v1/auth/refresh');
    refresh.flush(session(jwt(3600), 'refresh-2'));
    backend.expectOne('/api/v1/orders').flush([]);
    document.dispatchEvent(new Event('visibilitychange'));
    backend.expectNone('/api/v1/auth/refresh');
    expect(sessionService.isAuthenticated()).toBeTrue();
    expect(navigate).not.toHaveBeenCalled();
    sessionService.logout();
  }));

  it('a rejected stale refresh retries once with storage without signing out', fakeAsync(() => {
    http.get('/api/v1/orders').subscribe();
    backend.expectOne('/api/v1/orders').flush(null, { status: 401, statusText: 'Unauthorized' });
    const stale = backend.expectOne('/api/v1/auth/refresh');
    expect(stale.request.body).toEqual({ refresh_token: 'refresh-1' });
    setStoredRefresh('refresh-from-other-tab');
    stale.flush(null, { status: 401, statusText: 'Unauthorized' });
    expect(storedRefresh()).toBe('refresh-from-other-tab');
    const retry = backend.expectOne('/api/v1/auth/refresh');
    expect(retry.request.body).toEqual({ refresh_token: 'refresh-from-other-tab' });
    retry.flush(session(jwt(3600), 'refresh-3'));
    backend.expectOne('/api/v1/orders').flush([]);
    expect(sessionService.isAuthenticated()).toBeTrue();
    expect(navigate).not.toHaveBeenCalled();
    sessionService.logout();
  }));

  it('a genuinely rejected refresh with the same stored token signs out', fakeAsync(() => {
    let failed = false;
    http.get('/api/v1/orders').subscribe({ error: () => (failed = true) });
    backend.expectOne('/api/v1/orders').flush(null, { status: 401, statusText: 'Unauthorized' });
    backend.expectOne('/api/v1/auth/refresh').flush(null, { status: 401, statusText: 'Unauthorized' });
    backend.expectNone('/api/v1/auth/refresh');
    expect(failed).toBeTrue();
    expect(storedAccess()).toBeNull();
    expect(storedRefresh()).toBeNull();
    expect(navigate).toHaveBeenCalledWith(['/auth/sign-in']);
  }));

  it('a 401 during a workspace switch waits for it but is not replayed in the new workspace', fakeAsync(() => {
    sessionService.adopt(session(jwt(1800, 'a', 'tenant-a'), 'refresh-1'));
    sessionService.switchWorkspace('tenant-b').subscribe();
    const put = backend.expectOne('/api/v1/me/active-workspace');
    let failed: unknown = null;
    http.post('/api/v1/orders', {}).subscribe({ error: (e: unknown) => (failed = e) });
    backend.expectOne('/api/v1/orders').flush(null, { status: 401, statusText: 'Unauthorized' });
    backend.expectNone('/api/v1/auth/refresh');
    put.flush(session(jwt(3600, 'b', 'tenant-b'), 'refresh-2'));
    backend.expectNone('/api/v1/orders');
    expect(failed).toBeTruthy();
    expect(storedRefresh()).toBe('refresh-2');
    expect(sessionService.isAuthenticated()).toBeTrue();
    expect(navigate).not.toHaveBeenCalled();
    sessionService.logout();
  }));

  it('a 401 that lands after a switch already finished is not replayed in the new workspace', fakeAsync(() => {
    sessionService.adopt(session(jwt(1800, 'a', 'tenant-a'), 'refresh-1'));
    let failed = false;
    http.post('/api/v1/orders', {}).subscribe({ error: () => (failed = true) });
    const order = backend.expectOne('/api/v1/orders');
    sessionService.switchWorkspace('tenant-b').subscribe();
    backend.expectOne('/api/v1/me/active-workspace').flush(session(jwt(3600, 'b', 'tenant-b'), 'refresh-2'));
    order.flush(null, { status: 401, statusText: 'Unauthorized' });
    backend.expectNone('/api/v1/orders');
    backend.expectNone('/api/v1/auth/refresh');
    expect(failed).toBeTrue();
    expect(sessionService.isAuthenticated()).toBeTrue();
    expect(navigate).not.toHaveBeenCalled();
    sessionService.logout();
  }));

  // PPS-268: another person signing in on this browser (another tab) changes the stored token.
  it('a 401 that lands after someone else signed in is not replayed as them', fakeAsync(() => {
    sessionService.adopt(session(jwt(1800, 'a', 'tenant-a', 'user-1'), 'refresh-1'));
    let failed = false;
    http.post('/api/v1/orders', {}).subscribe({ error: () => (failed = true) });
    const order = backend.expectOne('/api/v1/orders');
    setStoredAccess(jwt(3600, 'b', 'tenant-a', 'user-2'));
    order.flush(null, { status: 401, statusText: 'Unauthorized' });
    backend.expectNone('/api/v1/orders');
    expect(failed).toBeTrue();
    sessionService.logout();
  }));

  it('a late 401 on a replay does not sign out someone who signed in meanwhile', fakeAsync(() => {
    sessionService.adopt(session(jwt(-10, 'old', 'tenant-a', 'user-1'), 'refresh-1'));
    let failed = false;
    http.get('/api/v1/orders').subscribe({ error: () => (failed = true) });
    backend.expectOne('/api/v1/orders').flush(null, { status: 401, statusText: 'Unauthorized' });
    backend
      .expectOne('/api/v1/auth/refresh')
      .flush(session(jwt(3600, 'new', 'tenant-a', 'user-1'), 'refresh-2'));
    const replay = backend.expectOne('/api/v1/orders');
    setStoredAccess(jwt(3600, 'b', 'tenant-a', 'user-2'));
    setStoredRefresh('refresh-other');

    replay.flush(null, { status: 401, statusText: 'Unauthorized' });

    expect(failed).toBeTrue();
    expect(navigate).not.toHaveBeenCalled();
    expect(storedRefresh()).toBe('refresh-other');
    sessionService.logout();
  }));

  it('a refresh in the same workspace still replays the request', fakeAsync(() => {
    setStoredAccess(jwt(-10, 'old', 'tenant-a'));
    http.get('/api/v1/orders').subscribe();
    backend.expectOne('/api/v1/orders').flush(null, { status: 401, statusText: 'Unauthorized' });
    backend.expectOne('/api/v1/auth/refresh').flush(session(jwt(3600, 'new', 'tenant-a'), 'refresh-2'));
    backend.expectOne('/api/v1/orders').flush([]);
    expect(navigate).not.toHaveBeenCalled();
    sessionService.logout();
  }));

  it('a rejected wake refresh signs out and leaves the protected screen', fakeAsync(() => {
    sessionService.adopt(session(jwt(300), 'refresh-1'));
    const now = Date.now();
    spyOn(Date, 'now').and.returnValue(now + 8 * 60 * 60 * 1000);
    spyOnProperty(document, 'visibilityState', 'get').and.returnValue('visible');
    document.dispatchEvent(new Event('visibilitychange'));
    backend.expectOne('/api/v1/auth/refresh').flush(null, { status: 400, statusText: 'Bad Request' });
    expect(storedRefresh()).toBeNull();
    expect(sessionService.isAuthenticated()).toBeFalse();
    expect(navigate).toHaveBeenCalledWith(['/auth/sign-in']);
  }));

  it('a refresh reads storage when subscribed rather than when created', fakeAsync(() => {
    const pending = sessionService.refresh();
    setStoredRefresh('latest-refresh');
    pending.subscribe();
    const refresh = backend.expectOne('/api/v1/auth/refresh');
    expect(refresh.request.body).toEqual({ refresh_token: 'latest-refresh' });
    refresh.flush(session(jwt(3600), 'refresh-3'));
    sessionService.logout();
  }));

  it('a rejected stale refresh retries at most once', fakeAsync(() => {
    http.get('/api/v1/orders').subscribe({ error: () => undefined });
    backend.expectOne('/api/v1/orders').flush(null, { status: 401, statusText: 'Unauthorized' });
    const stale = backend.expectOne('/api/v1/auth/refresh');
    setStoredRefresh('refresh-2');
    stale.flush(null, { status: 400, statusText: 'Bad Request' });
    backend.expectOne('/api/v1/auth/refresh').flush(null, { status: 400, statusText: 'Bad Request' });
    backend.expectNone('/api/v1/auth/refresh');
    expect(storedRefresh()).toBeNull();
    expect(navigate).toHaveBeenCalledWith(['/auth/sign-in']);
  }));

  for (const status of [0, 429, 500, 503]) {
    it(`a wake refresh failure with status ${status} preserves tokens`, fakeAsync(() => {
      sessionService.adopt(session(jwt(300), 'refresh-1'));
      const now = Date.now();
      spyOn(Date, 'now').and.returnValue(now + 8 * 60 * 60 * 1000);
      spyOnProperty(document, 'visibilityState', 'get').and.returnValue('visible');
      document.dispatchEvent(new Event('visibilitychange'));
      const refresh = backend.expectOne('/api/v1/auth/refresh');
      if (status === 0) refresh.error(new ProgressEvent('error'));
      else refresh.flush(null, { status, statusText: 'Transient failure' });
      expect(storedRefresh()).toBe('refresh-1');
      expect(sessionService.isAuthenticated()).toBeTrue();
      expect(navigate).not.toHaveBeenCalled();
      sessionService.logout();
    }));
  }

  it('a transient startup /me error preserves the stored session', fakeAsync(() => {
    setStoredAccess(jwt(1800));
    TestBed.runInInjectionContext(() => restoreSessionOnStartup()).subscribe();
    backend.expectOne('/api/v1/me').flush(null, { status: 503, statusText: 'Unavailable' });
    expect(storedRefresh()).toBe('refresh-1');
    expect(navigate).not.toHaveBeenCalled();
  }));

  it('sign-out cancels the proactive refresh', fakeAsync(() => {
    sessionService.adopt(session(jwt(300), 'refresh-1'));
    sessionService.logout();

    tick(300_000);
    backend.expectNone('/api/v1/auth/refresh');
  }));
});

// PPS-269: the tokens live in localStorage, shared by every tab; each tab keeps its own member.
describe('another session on this browser (PPS-269)', () => {
  let http: HttpClient;
  let backend: HttpTestingController;
  let sessionService: SessionService;
  let navigate: jasmine.Spy;

  // Alice's sign-in `sid`: refreshes keep it, a new sign-in (even hers) gets another.
  const alice = (exp = 3600, marker = 'a', sid = 's1') => jwt(exp, marker, 'tenant-a', 'user-1', sid);
  const bob = jwt(3600, 'b', 'tenant-a', 'user-2');

  /** The request goes out, but with nobody's token; its 401 neither refreshes nor signs out. */
  function expectSentWithoutToken(url: string): void {
    let failed = false;
    http.get(url).subscribe({ error: () => (failed = true) });
    const sent = backend.expectOne(url);
    expect(sent.request.headers.has('Authorization')).toBeFalse();
    sent.flush(null, { status: 401, statusText: 'Unauthorized' });
    backend.expectNone('/api/v1/auth/refresh');
    expect(failed).toBeTrue();
    expect(storedAccess()).not.toBeNull();
  }

  /** What another tab's sign-in does here: storage changes, and this tab gets a storage event. */
  function otherTabStores(access: string | null, refresh: string | null): void {
    storePair(access, refresh);
    window.dispatchEvent(new StorageEvent('storage', { key: 'pp.session', newValue: localStorage.getItem('pp.session') }));
  }

  beforeEach(() => {
    localStorage.clear();
    navigate = jasmine.createSpy('navigate').and.resolveTo(true);
    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(withXhr(), withInterceptors([authInterceptor])),
        provideHttpClientTesting(),
        { provide: Router, useValue: { navigate } },
        { provide: SessionLock, useClass: ImmediateSessionLock },
      ],
    });
    http = TestBed.inject(HttpClient);
    backend = TestBed.inject(HttpTestingController);
    sessionService = TestBed.inject(SessionService);
  });

  afterEach(() => {
    sessionService.logout();
    backend.verify();
    localStorage.clear();
  });

  it('locks this tab when another tab signs in as someone else, and sends nothing with their token', () => {
    sessionService.adopt(session(alice(), 'refresh-a'));

    otherTabStores(bob, 'refresh-b');

    expect(sessionService.superseded()).toBeTrue();
    expectSentWithoutToken('/api/v1/orders');
    expect(navigate).not.toHaveBeenCalled();
  });

  it('locks this tab when another tab switches workspace', () => {
    sessionService.adopt(session(alice(), 'refresh-a'));

    otherTabStores(jwt(3600, 'a2', 'tenant-b', 'user-1'), 'refresh-a2');

    expect(sessionService.superseded()).toBeTrue();
  });

  it('carries on when another tab refreshes the same person in the same workspace', () => {
    sessionService.adopt(session(alice(), 'refresh-a'));
    const renewed = alice(3600, 'a2');

    otherTabStores(renewed, 'refresh-a2');

    expect(sessionService.superseded()).toBeFalse();
    http.get('/api/v1/orders').subscribe();
    expect(backend.expectOne('/api/v1/orders').request.headers.get('Authorization')).toBe(
      `Bearer ${renewed}`,
    );
  });

  it('goes to sign-in when another tab signs out', () => {
    sessionService.adopt(session(alice(), 'refresh-a'));

    otherTabStores(null, null);

    expect(sessionService.isAuthenticated()).toBeFalse();
    expect(navigate).toHaveBeenCalledWith(['/auth/sign-in']);
  });

  it('does not adopt a refresh that returns after someone else signed in', fakeAsync(() => {
    sessionService.adopt(session(alice(-10), 'refresh-a'));
    let failed = false;
    http.get('/api/v1/orders').subscribe({ error: () => (failed = true) });
    backend.expectOne('/api/v1/orders').flush(null, { status: 401, statusText: 'Unauthorized' });
    const refresh = backend.expectOne('/api/v1/auth/refresh');
    otherTabStores(bob, 'refresh-b');

    refresh.flush(session(alice(3600, 'a2'), 'refresh-a2'));

    expect(storedAccess()).toBe(bob);
    expect(storedRefresh()).toBe('refresh-b');
    backend.expectNone('/api/v1/orders');
    expect(failed).toBeTrue();
    expect(navigate).not.toHaveBeenCalled();
  }));

  it('a rejected refresh after someone else signed in neither retries with their token nor signs them out', fakeAsync(() => {
    sessionService.adopt(session(alice(-10), 'refresh-a'));
    http.get('/api/v1/orders').subscribe({ error: () => undefined });
    backend.expectOne('/api/v1/orders').flush(null, { status: 401, statusText: 'Unauthorized' });
    const refresh = backend.expectOne('/api/v1/auth/refresh');
    otherTabStores(bob, 'refresh-b');

    refresh.flush(null, { status: 401, statusText: 'Unauthorized' });

    backend.expectNone('/api/v1/auth/refresh');
    expect(storedRefresh()).toBe('refresh-b');
    expect(navigate).not.toHaveBeenCalled();
  }));

  it('a rejected wake refresh after someone else signed in does not sign them out', fakeAsync(() => {
    sessionService.adopt(session(alice(30), 'refresh-a'));
    spyOnProperty(document, 'visibilityState', 'get').and.returnValue('visible');
    document.dispatchEvent(new Event('visibilitychange'));
    const refresh = backend.expectOne('/api/v1/auth/refresh');
    otherTabStores(bob, 'refresh-b');

    refresh.flush(null, { status: 401, statusText: 'Unauthorized' });

    expect(storedRefresh()).toBe('refresh-b');
    expect(navigate).not.toHaveBeenCalled();
  }));

  it('cancels a workspace switch waiting on a refresh when someone else signs in meanwhile', fakeAsync(() => {
    sessionService.adopt(session(alice(30), 'refresh-a'));
    let failed = false;
    sessionService.switchWorkspace('tenant-b').subscribe({ error: () => (failed = true) });
    const refresh = backend.expectOne('/api/v1/auth/refresh');
    otherTabStores(bob, 'refresh-b');

    refresh.flush(session(alice(3600, 'a2'), 'refresh-a2'));

    backend.expectNone('/api/v1/me/active-workspace');
    expect(failed).toBeTrue();
    expect(storedRefresh()).toBe('refresh-b');
  }));

  it('at startup, restarts the restore when someone else signs in while /me is out', async () => {
    setStoredAccess(alice());
    setStoredRefresh('refresh-a');
    const restored = firstValueFrom(TestBed.runInInjectionContext(() => restoreSessionOnStartup()));
    const first = backend.expectOne('/api/v1/me');
    otherTabStores(bob, 'refresh-b');

    first.flush(session(alice(), 'refresh-a').user);
    const second = backend.expectOne('/api/v1/me');
    expect(second.request.headers.get('Authorization')).toBe(`Bearer ${bob}`);
    second.flush(session(bob, 'refresh-b').user);

    expect(await restored).toBeNull();
    http.get('/api/v1/orders').subscribe();
    expect(backend.expectOne('/api/v1/orders').request.headers.get('Authorization')).toBe(`Bearer ${bob}`);
  });

  it('a locked tab sends no upload that carries the session token', () => {
    sessionService.adopt(session(alice(), 'refresh-a'));
    otherTabStores(bob, 'refresh-b');

    let failed: unknown = null;
    http
      .put('https://storage.example.test/object', 'x', {
        context: new HttpContext().set(SEND_SESSION_TOKEN, true),
      })
      .subscribe({ error: (e: unknown) => (failed = e) });

    backend.expectNone('https://storage.example.test/object');
    expect(failed).toEqual(jasmine.any(SessionSupersededError));
  });

  it('after a sign-out in another tab, sends nothing as whoever signs in there next', () => {
    sessionService.adopt(session(alice(), 'refresh-a'));
    otherTabStores(null, null);
    otherTabStores(bob, 'refresh-b');

    expectSentWithoutToken('/api/v1/orders');
  });

  it('a waking tab does not spend the refresh token of a session it has not heard about yet', () => {
    sessionService.adopt(session(alice(30), 'refresh-a'));
    // Stored, but this tab's storage event has not run yet.
    setStoredAccess(jwt(30, 'b', 'tenant-a', 'user-2'));
    setStoredRefresh('refresh-b');
    spyOnProperty(document, 'visibilityState', 'get').and.returnValue('visible');

    document.dispatchEvent(new Event('visibilitychange'));

    backend.expectNone('/api/v1/auth/refresh');
  });

  it('stays locked when the original person is stored again', () => {
    sessionService.adopt(session(alice(), 'refresh-a'));
    otherTabStores(bob, 'refresh-b');
    otherTabStores(alice(3600, 'a3'), 'refresh-a3');

    expectSentWithoutToken('/api/v1/orders');
    expect(sessionService.superseded()).toBeTrue();
  });

  it('signing out of a locked tab leaves the other session stored', () => {
    sessionService.adopt(session(alice(), 'refresh-a'));
    otherTabStores(bob, 'refresh-b');

    sessionService.logout();

    expect(storedAccess()).toBe(bob);
    expect(storedRefresh()).toBe('refresh-b');
    expectSentWithoutToken('/api/v1/orders');
  });

  it('does not adopt a workspace switch that returns after someone else signed in', () => {
    sessionService.adopt(session(alice(), 'refresh-a'));
    let failed = false;
    sessionService.switchWorkspace('tenant-b').subscribe({ error: () => (failed = true) });
    const put = backend.expectOne('/api/v1/me/active-workspace');
    otherTabStores(bob, 'refresh-b');

    put.flush(session(jwt(3600, 'a-b', 'tenant-b', 'user-1'), 'refresh-a-b'));

    expect(storedRefresh()).toBe('refresh-b');
    expect(failed).toBeTrue();
  });

  it('locks instead of moving on when a refresh comes back for another workspace', () => {
    sessionService.adopt(session(alice(30), 'refresh-a'));
    spyOnProperty(document, 'visibilityState', 'get').and.returnValue('visible');
    document.dispatchEvent(new Event('visibilitychange'));
    const otherWorkspace = jwt(3600, 'a-b', 'tenant-b', 'user-1');

    backend.expectOne('/api/v1/auth/refresh').flush(session(otherWorkspace, 'refresh-a2'));

    // Kept for the reload (the server's current session), but this tab sends nothing more.
    expect(storedAccess()).toBe(otherWorkspace);
    expect(sessionService.superseded()).toBeTrue();
    expectSentWithoutToken('/api/v1/orders');
  });

  it('signing out before this tab has heard of a newer sign-in leaves that session stored', () => {
    sessionService.adopt(session(alice(), 'refresh-a'));
    // Stored by another tab; this tab's storage event has not run yet.
    setStoredAccess(bob);
    setStoredRefresh('refresh-b');

    sessionService.logout();

    expect(storedAccess()).toBe(bob);
    expect(storedRefresh()).toBe('refresh-b');
  });

  it('a startup /me refused after someone else signed in does not sign them out', async () => {
    setStoredAccess(alice());
    setStoredRefresh('refresh-a');
    const restored = firstValueFrom(TestBed.runInInjectionContext(() => restoreSessionOnStartup()));
    const first = backend.expectOne('/api/v1/me');
    otherTabStores(bob, 'refresh-b');

    first.flush(null, { status: 401, statusText: 'Unauthorized' });
    const second = backend.expectOne('/api/v1/me');
    expect(second.request.headers.get('Authorization')).toBe(`Bearer ${bob}`);
    second.flush(session(bob, 'refresh-b').user);

    expect(await restored).toBeNull();
    expect(storedRefresh()).toBe('refresh-b');
    expect(sessionService.isAuthenticated()).toBeTrue();
  });

  it('a late refresh does not unlock a locked tab, even when the same person is stored again', fakeAsync(() => {
    sessionService.adopt(session(alice(-10), 'refresh-a'));
    http.get('/api/v1/orders').subscribe({ error: () => undefined });
    backend.expectOne('/api/v1/orders').flush(null, { status: 401, statusText: 'Unauthorized' });
    const refresh = backend.expectOne('/api/v1/auth/refresh');
    otherTabStores(bob, 'refresh-b');
    const aliceAgain = alice(3600, 'a3');
    otherTabStores(aliceAgain, 'refresh-a3');

    refresh.flush(session(alice(3600, 'a2'), 'refresh-a2'));

    expect(storedAccess()).toBe(aliceAgain);
    expect(storedRefresh()).toBe('refresh-a3');
    expect(sessionService.superseded()).toBeTrue();
  }));

  it('a workspace switch that returns after this tab signed out stores nothing', () => {
    sessionService.adopt(session(alice(), 'refresh-a'));
    sessionService.switchWorkspace('tenant-b').subscribe({ error: () => undefined });
    const put = backend.expectOne('/api/v1/me/active-workspace');

    sessionService.logout();
    put.flush(session(jwt(3600, 'a-b', 'tenant-b', 'user-1'), 'refresh-a-b'));

    expect(storedAccess()).toBeNull();
    expect(storedRefresh()).toBeNull();
  });

  it('after signing out here, sends nothing with the token of whoever signs in next', () => {
    sessionService.adopt(session(alice(), 'refresh-a'));
    sessionService.logout();
    otherTabStores(bob, 'refresh-b');

    expectSentWithoutToken('/api/v1/rfqs');
  });

  it('a tab signed out in another tab can still ask for a password reset', () => {
    sessionService.adopt(session(alice(), 'refresh-a'));
    otherTabStores(null, null);

    http.post('/api/v1/auth/password-reset', { email: 'a@example.test' }).subscribe();

    const sent = backend.expectOne('/api/v1/auth/password-reset');
    expect(sent.request.headers.has('Authorization')).toBeFalse();
    sent.flush({});
  });

  it('a late refresh does not overwrite a fresh sign-in by the same person after signing out', fakeAsync(() => {
    sessionService.adopt(session(alice(-10), 'refresh-a'));
    http.get('/api/v1/orders').subscribe({ error: () => undefined });
    backend.expectOne('/api/v1/orders').flush(null, { status: 401, statusText: 'Unauthorized' });
    const refresh = backend.expectOne('/api/v1/auth/refresh');
    sessionService.logout();
    const fresh = alice(3600, 'new', 's2');
    sessionService.adopt(session(fresh, 'refresh-new'));

    refresh.flush(session(alice(3600, 'a2'), 'refresh-a2'));

    expect(storedAccess()).toBe(fresh);
    expect(storedRefresh()).toBe('refresh-new');
    sessionService.logout();
  }));

  it('a locked tab does not retry its refresh with a fresh sign-in\'s token', fakeAsync(() => {
    sessionService.adopt(session(alice(-10), 'refresh-a'));
    http.get('/api/v1/orders').subscribe({ error: () => undefined });
    backend.expectOne('/api/v1/orders').flush(null, { status: 401, statusText: 'Unauthorized' });
    const refresh = backend.expectOne('/api/v1/auth/refresh');
    otherTabStores(bob, 'refresh-b');
    otherTabStores(alice(3600, 'a3', 's3'), 'refresh-a3');

    refresh.flush(null, { status: 401, statusText: 'Unauthorized' });

    backend.expectNone('/api/v1/auth/refresh');
    expect(storedRefresh()).toBe('refresh-a3');
  }));

  it('a workspace switch from before signing out does not land on a fresh sign-in', () => {
    sessionService.adopt(session(alice(), 'refresh-a'));
    sessionService.switchWorkspace('tenant-b').subscribe({ error: () => undefined });
    const put = backend.expectOne('/api/v1/me/active-workspace');
    sessionService.logout();
    const fresh = alice(3600, 'new', 's2');
    sessionService.adopt(session(fresh, 'refresh-new'));

    put.flush(session(jwt(3600, 'a-b', 'tenant-b', 'user-1', 's1'), 'refresh-a-b'));

    expect(storedAccess()).toBe(fresh);
  });

  it('locks even when the takeover is undone before this tab handles the events', () => {
    sessionService.adopt(session(alice(), 'refresh-a'));
    // Both writes happen before this tab's queued events run; each event then reads the final state.
    setStoredAccess(bob);
    const takeover = localStorage.getItem('pp.session');
    setStoredAccess(alice(3600, 'a4', 's4'));
    // The queued event carries the takeover's value, though storage has moved on.
    window.dispatchEvent(new StorageEvent('storage', { key: 'pp.session', newValue: takeover }));

    expect(sessionService.superseded()).toBeTrue();
  });

  it('a tab that started signed out is not signed in by another tab\'s sign-in', fakeAsync(() => {
    TestBed.runInInjectionContext(() => restoreSessionOnStartup()).subscribe();
    otherTabStores(jwt(30, 'b', 'tenant-a', 'user-2', 'sb'), 'refresh-b');
    spyOnProperty(document, 'visibilityState', 'get').and.returnValue('visible');

    document.dispatchEvent(new Event('visibilitychange'));
    http.post('/api/v1/auth/password-reset', { email: 'a@example.test' }).subscribe();

    backend.expectNone('/api/v1/auth/refresh');
    const reset = backend.expectOne('/api/v1/auth/password-reset');
    expect(reset.request.headers.has('Authorization')).toBeFalse();
    reset.flush({});
    expect(sessionService.isAuthenticated()).toBeFalse();
  }));

  it('a startup refresh without a readable access token does not overwrite a newer sign-in', async () => {
    setStoredRefresh('refresh-a');
    const restored = firstValueFrom(TestBed.runInInjectionContext(() => restoreSessionOnStartup()));
    const refresh = backend.expectOne('/api/v1/auth/refresh');
    otherTabStores(bob, 'refresh-b');

    refresh.flush(session(alice(3600, 'a2'), 'refresh-a2'));
    backend.expectOne('/api/v1/me').flush(session(bob, 'refresh-b').user);

    expect(await restored).toBeNull();
    expect(storedRefresh()).toBe('refresh-b');
  });

  it('a tab left at sign-in by a failed start is not signed in by another tab later', async () => {
    setStoredAccess(alice(-10));
    setStoredRefresh('refresh-a');
    const restored = firstValueFrom(TestBed.runInInjectionContext(() => restoreSessionOnStartup()));
    backend.expectOne('/api/v1/auth/refresh').flush(null, { status: 503, statusText: 'Unavailable' });
    expect(await restored).toBeNull();
    // Kept for the next load.
    expect(storedRefresh()).toBe('refresh-a');

    otherTabStores(bob, 'refresh-b');

    expectSentWithoutToken('/api/v1/orders');
  });

  it('a switch still pending at sign-out does not hold up the next sign-in\'s switch', () => {
    sessionService.adopt(session(alice(), 'refresh-a'));
    sessionService.switchWorkspace('tenant-b').subscribe({ error: () => undefined });
    const stale = backend.expectOne('/api/v1/me/active-workspace');
    sessionService.logout();
    sessionService.adopt(session(alice(3600, 'new', 's2'), 'refresh-new'));

    sessionService.switchWorkspace('tenant-c').subscribe({ error: () => undefined });

    const next = backend.match('/api/v1/me/active-workspace');
    expect(next.length).toBe(1);
    expect(next[0].request.body).toEqual({ tenant_id: 'tenant-c', refresh_token: 'refresh-new' });
    stale.flush(session(jwt(3600, 'old-b', 'tenant-b', 'user-1', 's1'), 'refresh-old-b'));
    next[0].flush(session(jwt(3600, 'new-c', 'tenant-c', 'user-1', 's2'), 'refresh-new-c'));
    expect(storedRefresh()).toBe('refresh-new-c');
  });

  it('a start whose fallback restore fails stays signed out', async () => {
    setStoredAccess(alice(-10));
    setStoredRefresh('refresh-a');
    const restored = firstValueFrom(TestBed.runInInjectionContext(() => restoreSessionOnStartup()));
    const refresh = backend.expectOne('/api/v1/auth/refresh');
    otherTabStores(bob, 'refresh-b');
    refresh.flush(session(alice(3600, 'a2'), 'refresh-a2'));

    backend.expectOne('/api/v1/me').flush(null, { status: 503, statusText: 'Unavailable' });

    expect(await restored).toBeNull();
    expectSentWithoutToken('/api/v1/orders');
  });

  it('an event queued from before this tab\'s own fresh sign-in does not lock it', () => {
    sessionService.adopt(session(alice(), 'refresh-a'));
    sessionService.logout();
    const fresh = alice(3600, 'fresh', 's9');
    sessionService.adopt(session(fresh, 'refresh-fresh'));

    // Another tab's write from before, delivered only now; storage holds this tab's fresh session.
    const stale = JSON.stringify({ access_token: bob, refresh_token: 'refresh-b' });
    window.dispatchEvent(new StorageEvent('storage', { key: 'pp.session', newValue: stale }));

    expect(sessionService.superseded()).toBeFalse();
  });

  it('a start that renews one session\'s refresh token while another is stored does not adopt it', async () => {
    // As read by a start that ran while another tab was storing its session.
    setStoredAccess(jwt(-10, 'b-old', 'tenant-a', 'user-2'));
    setStoredRefresh('refresh-a');
    const restored = firstValueFrom(TestBed.runInInjectionContext(() => restoreSessionOnStartup()));
    const refresh = backend.expectOne('/api/v1/auth/refresh');
    expect(refresh.request.body).toEqual({ refresh_token: 'refresh-a' });
    otherTabStores(bob, 'refresh-b');

    refresh.flush(session(alice(3600, 'a2'), 'refresh-a2'));
    backend.expectOne('/api/v1/me').flush(session(bob, 'refresh-b').user);

    expect(await restored).toBeNull();
    expect(storedRefresh()).toBe('refresh-b');
  });

  it('a start with nothing stored never clears storage', async () => {
    const removed = spyOn(localStorage, 'removeItem').and.callThrough();

    await firstValueFrom(TestBed.runInInjectionContext(() => restoreSessionOnStartup()));

    expect(removed).not.toHaveBeenCalled();
  });

  it('reads a session stored under the two old keys without rewriting storage', () => {
    const token = alice();
    localStorage.setItem('pp.access_token', token);
    localStorage.setItem('pp.refresh_token', 'refresh-old');

    expect(sessionService.accessToken).toBe(token);
    expect(sessionService.refreshToken).toBe('refresh-old');

    // A read never writes: another tab may be storing a session at this very moment.
    expect(localStorage.getItem('pp.session')).toBeNull();
  });

  it('a session this tab stores replaces the two old keys', () => {
    localStorage.setItem('pp.access_token', alice(3600, 'old'));
    localStorage.setItem('pp.refresh_token', 'refresh-old');
    const token = alice();

    sessionService.adopt(session(token, 'refresh-a'));

    expect(storedPair()).toEqual({ access_token: token, refresh_token: 'refresh-a' });
    expect(localStorage.getItem('pp.access_token')).toBeNull();
    expect(localStorage.getItem('pp.refresh_token')).toBeNull();
  });

  it('a sign-in by a tab on the previous version retires this version\'s stored copy', () => {
    sessionService.adopt(session(alice(), 'refresh-a'));
    localStorage.setItem('pp.access_token', bob);
    localStorage.setItem('pp.refresh_token', 'refresh-b');
    window.dispatchEvent(new StorageEvent('storage', { key: 'pp.access_token', newValue: bob }));

    // That tab signs out (removing only the old keys): no earlier session comes back.
    localStorage.removeItem('pp.access_token');
    localStorage.removeItem('pp.refresh_token');

    expect(localStorage.getItem('pp.session')).toBeNull();
    expect(sessionService.accessToken).toBeNull();
  });

  it('a sign-in by a tab still running the previous version locks this tab', () => {
    sessionService.adopt(session(alice(), 'refresh-a'));

    // The previous version writes only the two old keys.
    localStorage.setItem('pp.access_token', bob);
    localStorage.setItem('pp.refresh_token', 'refresh-b');
    window.dispatchEvent(new StorageEvent('storage', { key: 'pp.access_token', newValue: bob }));

    expect(sessionService.superseded()).toBeTrue();
    expect(sessionService.accessToken).toBe(bob);
  });

  it('stores a session as one value', () => {
    const token = alice();

    sessionService.adopt(session(token, 'refresh-a'));

    expect(storedPair()).toEqual({ access_token: token, refresh_token: 'refresh-a' });
    expect(localStorage.getItem('pp.access_token')).toBeNull();
  });

  it('a start whose fallback is refused after yet another sign-in restores that one', async () => {
    setStoredAccess(alice(-10));
    setStoredRefresh('refresh-a');
    const restored = firstValueFrom(TestBed.runInInjectionContext(() => restoreSessionOnStartup()));
    const refresh = backend.expectOne('/api/v1/auth/refresh');
    otherTabStores(bob, 'refresh-b');
    refresh.flush(session(alice(3600, 'a2'), 'refresh-a2'));
    const forBob = backend.expectOne('/api/v1/me');
    const carol = jwt(3600, 'c', 'tenant-a', 'user-3');
    otherTabStores(carol, 'refresh-c');

    forBob.flush(null, { status: 401, statusText: 'Unauthorized' });
    const forCarol = backend.expectOne('/api/v1/me');
    expect(forCarol.request.headers.get('Authorization')).toBe(`Bearer ${carol}`);
    forCarol.flush(session(carol, 'refresh-c').user);

    expect(await restored).toBeNull();
    expect(sessionService.isAuthenticated()).toBeTrue();
  });

  it('at startup, restores whoever signed in while this tab was renewing its stored session', async () => {
    setStoredAccess(alice(-10));
    setStoredRefresh('refresh-a');
    const restored = firstValueFrom(TestBed.runInInjectionContext(() => restoreSessionOnStartup()));
    const refresh = backend.expectOne('/api/v1/auth/refresh');
    otherTabStores(bob, 'refresh-b');

    refresh.flush(session(alice(3600, 'a2'), 'refresh-a2'));
    const me = backend.expectOne('/api/v1/me');
    expect(me.request.headers.get('Authorization')).toBe(`Bearer ${bob}`);
    me.flush(session(bob, 'refresh-b').user);

    expect(await restored).toBeNull();
    expect(sessionService.isAuthenticated()).toBeTrue();
    expect(sessionService.superseded()).toBeFalse();
    expect(storedRefresh()).toBe('refresh-b');
  });
});

// PPS-270: the stored session is written and removed only under a Web Lock every tab takes.
describe('the session lock across tabs (PPS-270)', () => {
  let backend: HttpTestingController;
  let sessionService: SessionService;

  const alice = jwt(3600, 'a', 'tenant-a', 'user-1', 's1');
  const bob = jwt(3600, 'b', 'tenant-a', 'user-2', 's2');

  /** Another tab holding the session lock until `release` is called. */
  async function anotherTabHoldsTheLock(): Promise<{ release: () => void; done: Promise<unknown> }> {
    let release = (): void => undefined;
    let granted = (): void => undefined;
    const isGranted = new Promise<void>((resolve) => (granted = resolve));
    const done = navigator.locks.request('pp.session', () => {
      granted();
      return new Promise<void>((resolve) => (release = resolve));
    });
    await isGranted;
    return { release: () => release(), done };
  }

  /** A few turns of the event loop, for steps that don't need the lock to run. */
  const settleWhileHeld = (): Promise<void> => new Promise((resolve) => setTimeout(resolve, 30));

  /** Waits until no tab holds or waits for the session lock, so every queued step has run. */
  async function settle(): Promise<void> {
    for (let i = 0; i < 100; i++) {
      await new Promise((resolve) => setTimeout(resolve, 5));
      const { held = [], pending = [] } = await navigator.locks.query();
      if (held.length === 0 && pending.length === 0) return;
    }
  }

  beforeEach(() => {
    localStorage.clear();
    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(withXhr(), withInterceptors([authInterceptor])),
        provideHttpClientTesting(),
        { provide: Router, useValue: { navigate: jasmine.createSpy('navigate').and.resolveTo(true) } },
      ],
    });
    backend = TestBed.inject(HttpTestingController);
    sessionService = TestBed.inject(SessionService);
  });

  afterEach(async () => {
    sessionService.logout();
    await settle();
    backend.verify();
    localStorage.clear();
  });

  it('a sign-out leaves a session another tab stored while it waited for the lock', async () => {
    sessionService.adopt(session(alice, 'refresh-a'));
    const otherTab = await anotherTabHoldsTheLock();

    sessionService.logout();
    await settleWhileHeld();
    // Nothing is removed while another tab holds the lock.
    expect(storedPair()).toEqual({ access_token: alice, refresh_token: 'refresh-a' });
    // That tab signs in meanwhile; this tab's removal, still waiting, must then leave it.
    storePair(bob, 'refresh-b');
    otherTab.release();
    await otherTab.done;
    await settle();

    expect(storedPair()).toEqual({ access_token: bob, refresh_token: 'refresh-b' });
  });

  it('a sign-out still waiting for the lock removes its own session if the page closes', async () => {
    sessionService.adopt(session(alice, 'refresh-a'));
    const otherTab = await anotherTabHoldsTheLock();

    sessionService.logout();
    window.dispatchEvent(new Event('pagehide'));

    expect(localStorage.getItem('pp.session')).toBeNull();
    otherTab.release();
    await otherTab.done;
  });

  it('a start that signs out leaves a session the previous version stored meanwhile', async () => {
    // No session of this tab's own: a start whose refresh was refused.
    storePair(jwt(-10, 'a', 'tenant-a', 'user-1', 's1'), 'refresh-a');
    const otherTab = await anotherTabHoldsTheLock();

    sessionService.logout();
    localStorage.setItem('pp.access_token', bob);
    localStorage.setItem('pp.refresh_token', 'refresh-b');
    otherTab.release();
    await otherTab.done;
    await settle();

    expect(localStorage.getItem('pp.access_token')).toBe(bob);
    expect(localStorage.getItem('pp.refresh_token')).toBe('refresh-b');
  });

  it('a sign-out leaves a newer pair of the same session stored while it waited', async () => {
    // E.g. the automatic sign-out after a refused refresh, while another tab renewed the session.
    sessionService.adopt(session(alice, 'refresh-a'));
    const otherTab = await anotherTabHoldsTheLock();

    sessionService.logout();
    const renewed = jwt(3600, 'a2', 'tenant-a', 'user-1', 's1');
    storePair(renewed, 'refresh-a2');
    otherTab.release();
    await otherTab.done;
    await settle();

    expect(storedPair()).toEqual({ access_token: renewed, refresh_token: 'refresh-a2' });
  });

  it('a refresh asked while a switch waits to store its session joins the switch', async () => {
    sessionService.adopt(session(alice, 'refresh-a'));
    let switched = false;
    sessionService.switchWorkspace('tenant-b').subscribe(() => (switched = true));
    const put = backend.expectOne('/api/v1/me/active-workspace');
    const otherTab = await anotherTabHoldsTheLock();
    const inB = jwt(3600, 'a-b', 'tenant-b', 'user-1', 's1');
    put.flush(session(inB, 'refresh-a-b'));
    await settleWhileHeld();

    sessionService.refresh().subscribe();

    backend.expectNone('/api/v1/auth/refresh');
    otherTab.release();
    await otherTab.done;
    await settle();
    expect(switched).toBeTrue();
    expect(storedPair()).toEqual({ access_token: inB, refresh_token: 'refresh-a-b' });
  });

  it('a sign-out removes its own session once it holds the lock', async () => {
    sessionService.adopt(session(alice, 'refresh-a'));

    sessionService.logout();
    await settle();

    expect(localStorage.getItem('pp.session')).toBeNull();
  });

  it('a session from sign-up or an accepted invitation is stored only once it holds the lock', async () => {
    const otherTab = await anotherTabHoldsTheLock();
    let stored = false;
    sessionService.signIn(session(alice, 'refresh-a')).subscribe(() => (stored = true));
    await settleWhileHeld();

    expect(stored).toBeFalse();
    expect(localStorage.getItem('pp.session')).toBeNull();

    otherTab.release();
    await otherTab.done;
    await settle();

    expect(stored).toBeTrue();
    expect(storedPair()).toEqual({ access_token: alice, refresh_token: 'refresh-a' });
  });

  it('a sign-in is stored, and reported, only once it holds the lock', async () => {
    const otherTab = await anotherTabHoldsTheLock();
    let signedIn = false;
    sessionService.login('a@example.test', 'pw').subscribe(() => (signedIn = true));
    backend.expectOne('/api/v1/auth/login').flush(session(alice, 'refresh-a'));
    await settle();

    expect(signedIn).toBeFalse();
    expect(localStorage.getItem('pp.session')).toBeNull();

    otherTab.release();
    await otherTab.done;
    await settle();

    expect(signedIn).toBeTrue();
    expect(storedPair()).toEqual({ access_token: alice, refresh_token: 'refresh-a' });
  });
});
