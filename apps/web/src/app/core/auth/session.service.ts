import { HttpContext, HttpErrorResponse } from '@angular/common/http';
import { DestroyRef, Injectable, NgZone, computed, inject, signal } from '@angular/core';
import { Router } from '@angular/router';
import { Observable, catchError, defer, finalize, of, shareReplay, switchMap, throwError } from 'rxjs';

import { ApiService } from '../api/api.service';
import type { Me, Role, Session, WorkspaceSummary } from '../api/models';
import { REBUILD_ON_REPLAY } from './http-context';
import { SessionLock } from './session-lock';

// The stored session: both tokens in one value, so a write can't leave one session's access token
// next to another's refresh token (PPS-270). Before that they were two keys. A tab still running
// that version writes only them, and this version removes them whenever it stores a session, so
// when they are present they are the newer session.
const SESSION_KEY = 'pp.session';
const LEGACY_ACCESS_KEY = 'pp.access_token';
const LEGACY_REFRESH_KEY = 'pp.refresh_token';

interface StoredSession {
  access_token: string | null;
  refresh_token: string | null;
}

/** Renew this long before `exp`, so a request in flight never carries a token about to lapse. */
export const REFRESH_LEAD_MS = 60_000;

/**
 * True only when the server has definitively refused the refresh token. A 429, a 5xx or a
 * network failure says nothing about the session, so it must not cost the person their sign-in.
 */
export function refreshWasRejected(error: unknown): boolean {
  return error instanceof HttpErrorResponse && [400, 401, 403, 422].includes(error.status);
}

function tokenClaims(token: string | null): Record<string, unknown> | null {
  if (!token) return null;
  const payload = token.split('.')[1];
  if (!payload) return null;
  try {
    return JSON.parse(atob(payload.replace(/-/g, '+').replace(/_/g, '/'))) as Record<string, unknown>;
  } catch {
    return null;
  }
}

/** The token's `exp` in epoch milliseconds, or null if it is not a readable JWT. */
export function tokenExpiry(token: string | null): number | null {
  const exp = tokenClaims(token)?.['exp'];
  return typeof exp === 'number' ? exp * 1000 : null;
}

/**
 * The workspace a token was issued for (the access-token hook's `tenant_id` claim), or null.
 * Only used to refuse replaying a request under a different workspace; the server decides tenancy.
 */
export function tokenTenant(token: string | null): string | null {
  const tenant = tokenClaims(token)?.['tenant_id'];
  return typeof tenant === 'string' ? tenant : null;
}

/**
 * Which session a token belongs to: its user (`sub`), workspace (`tenant_id`) and sign-in
 * (`session_id`, kept by Supabase across refreshes), or null if unreadable. A refreshed token of
 * the same session has the same owner; another sign-in on this browser, even by the same person,
 * or a workspace switch, does not (PPS-268, PPS-269).
 */
export function tokenOwner(token: string | null): string | null {
  const claims = tokenClaims(token);
  return claims
    ? JSON.stringify([claims['sub'] ?? null, claims['tenant_id'] ?? null, claims['session_id'] ?? null])
    : null;
}

/**
 * This tab no longer holds the session stored on this browser: another tab signed in as someone
 * else, or opened another workspace (PPS-269). Nothing is sent as that other session from here.
 */
export class SessionSupersededError extends Error {
  constructor() {
    super('another session is stored on this browser');
    this.name = 'SessionSupersededError';
  }
}

/**
 * Holds the current session: the signed-in member, their role, and the active workspace.
 *
 * The active workspace is whatever the token says it is. Switching workspace goes through the
 * server, which re-issues the token — the client never decides its own tenancy.
 */
@Injectable({ providedIn: 'root' })
export class SessionService {
  private readonly api = inject(ApiService);
  private readonly zone = inject(NgZone);
  private readonly router = inject(Router);
  private readonly sessionLock = inject(SessionLock);
  private inFlightRefresh: Observable<Session> | null = null;
  private refreshTimer: ReturnType<typeof setTimeout> | null = null;
  private switching = false;
  private inFlightWorkspace: Observable<Session> | null = null;
  // Who this tab's session is (tokenOwner: person and workspace), set when it signs in, restores
  // or switches. The tokens in storage are shared by every tab and may come to hold another.
  private owner: string | null = null;
  // A sign-out still waiting for the session lock: run at once if the page closes first, or the
  // session would outlive the sign-out (PPS-270).
  private pendingSignOut: (() => void) | null = null;
  // Moves on every sign-out: what was asked before it (a workspace switch) belongs to a session
  // that has ended, whoever signs in next.
  private signOuts = 0;

  constructor() {
    const onVisibilityChange = (): void => {
      if (document.visibilityState === 'visible') this.refreshOnWake();
    };
    // Fired in this tab when ANOTHER tab writes the tokens: a refresh, a sign-in, a switch, a
    // sign-out.
    const onStorage = (event: StorageEvent): void => {
      if (
        event.key !== null &&
        event.key !== SESSION_KEY &&
        event.key !== LEGACY_ACCESS_KEY &&
        event.key !== LEGACY_REFRESH_KEY
      ) {
        return;
      }
      this.zone.run(() => this.onStoredSessionChanged());
    };
    const onPageHide = (): void => this.pendingSignOut?.();
    this.zone.runOutsideAngular(() => {
      document.addEventListener('visibilitychange', onVisibilityChange);
      window.addEventListener('storage', onStorage);
      window.addEventListener('pagehide', onPageHide);
    });
    inject(DestroyRef).onDestroy(() => {
      document.removeEventListener('visibilitychange', onVisibilityChange);
      window.removeEventListener('storage', onStorage);
      window.removeEventListener('pagehide', onPageHide);
      this.clearRefreshTimer();
    });
  }

  private readonly member = signal<Me | null>(null);
  private readonly interactiveSignIn = signal(false);
  // Why this tab is locked: another session is stored, or it was signed out (here or in another
  // tab). A locked tab sends nobody's token. Only a sign-in or restore in this tab unlocks it.
  private readonly lockReason = signal<'other-session' | 'signed-out-elsewhere' | 'signed-out' | null>(
    null,
  );

  readonly currentMember = this.member.asReadonly();
  readonly isAuthenticated = computed(() => this.member() !== null);
  readonly signedInInteractively = this.interactiveSignIn.asReadonly();
  /** Another tab holds the stored session now, or signed out; this tab sends nothing. */
  readonly superseded = computed(() => this.lockReason() !== null);
  readonly signedOutElsewhere = computed(() => this.lockReason() === 'signed-out-elsewhere');
  readonly signedOut = computed(() => this.lockReason() === 'signed-out');
  readonly role = computed<Role | null>(() => this.member()?.role ?? null);
  readonly tenant = computed(() => this.member()?.tenant ?? null);
  readonly homeCurrency = computed(() => this.tenant()?.currency ?? undefined);
  readonly activeLocale = computed(
    () => this.member()?.preferred_locale ?? this.member()?.tenant.default_locale ?? 'en',
  );

  get accessToken(): string | null {
    return this.readStored()?.access_token ?? null;
  }

  /**
   * Whether the stored token is still this tab's session. False once another tab signed in as
   * someone else or opened another workspace; the tab is then locked (superseded).
   */
  /**
   * The stored access token if this tab may send it (it is this tab's session), else null. Read
   * once, so the token sent is the one that was checked.
   */
  tokenToSend(): string | null {
    const token = this.accessToken;
    if (this.lockReason() !== null) return null;
    if (this.owner === null || tokenOwner(token) === this.owner) return token;
    this.lock('other-session');
    return null;
  }

  /**
   * The workspace the stored session is in, when this tab's person switched to it in another tab:
   * the active workspace is per person, not per tab (PPS-292). Null for any other takeover.
   */
  workspaceSwitchedElsewhere(): string | null {
    const stored = tokenClaims(this.accessToken);
    if (stored === null || this.owner === null) return null;
    const [sub, tenantId] = JSON.parse(this.owner) as [unknown, unknown];
    const storedTenant = stored['tenant_id'];
    return stored['sub'] === sub && typeof storedTenant === 'string' && storedTenant !== tenantId
      ? storedTenant
      : null;
  }

  holdsStoredSession(): boolean {
    // Once locked, stays locked, even if this tab's person is stored again meanwhile.
    if (this.lockReason() !== null) return false;
    if (this.owner === null || tokenOwner(this.accessToken) === this.owner) return true;
    this.lock('other-session');
    return false;
  }

  hasRole(...roles: readonly Role[]): boolean {
    const current = this.role();
    return current !== null && roles.includes(current);
  }

  /**
   * Stores a session the server just issued (sign-up, an accepted invitation) under the session
   * lock, so a sign-out in another tab can't remove it half-way (PPS-270).
   */
  signIn(session: Session): Observable<Session> {
    return this.sessionLock.run(() => {
      this.adopt(session, true);
      return session;
    });
  }

  login(email: string, password: string): Observable<Session> {
    // Stored under the session lock, so a sign-out in another tab can't remove it half-way.
    return this.api.login(email, password).pipe(
      switchMap((s) =>
        this.sessionLock.run(() => {
          this.adopt(s, true);
          return s;
        }),
      ),
    );
  }

  /**
   * Restores the member on app start when a token survived a reload. If another tab stored a
   * different session while /me was out, the answer is someone else's: restore again (PPS-269).
   */
  restore(): Observable<Me> {
    return defer(() => {
      const sent = tokenOwner(this.accessToken);
      return this.api.me().pipe(
        switchMap((me) => {
          if (tokenOwner(this.accessToken) !== sent) return this.restore();
          this.interactiveSignIn.set(false);
          this.member.set(me);
          this.owner = sent;
          this.lockReason.set(null);
          this.scheduleRefresh();
          return of(me);
        }),
      );
    });
  }

  /** True when the stored access token is missing, unreadable, or within the refresh lead. */
  accessTokenNeedsRefresh(now = Date.now()): boolean {
    const exp = tokenExpiry(this.accessToken);
    return exp === null || exp - now <= REFRESH_LEAD_MS;
  }

  /**
   * Exchanges the refresh token for a new session (demo finding 29: the Supabase access token
   * lasts an hour and nothing renewed it, so everyone was signed out hourly).
   *
   * Callers that arrive while a refresh is in flight share it: Supabase rotates the refresh
   * token on use, so parallel refreshes would race each other with a token already spent.
   *
   * The workspace is not sent: the access-token hook re-reads the persisted active workspace,
   * so the renewed token carries the same tenant claim. Tenancy stays the server's decision.
   */
  refresh(workspaceReplay = false): Observable<Session> {
    // A successful switch already renews the session. Only the switch's own 401 recovery
    // may refresh while it is pending, since that rejected PUT has not spent the token.
    if (this.inFlightWorkspace && !workspaceReplay) return this.inFlightWorkspace;
    if (this.inFlightRefresh) return this.inFlightRefresh;
    // Read at subscription time, never retain a token in an unstarted observable.
    const request = defer(() => {
      const sentToken = this.refreshToken;
      if (!sentToken) {
        return throwError(() => new Error('cannot refresh the session without a refresh token'));
      }
      // Never send a refresh token that isn't this tab's session: the server would rotate it and
      // the tab holding it would be left with a spent one.
      if (this.lockReason() !== null || (this.owner !== null && !this.holdsStoredSession())) {
        return throwError(() => new SessionSupersededError());
      }
      // The session this renews: the tab's, or at startup the stored token's (PPS-269).
      const renews = this.owner ?? tokenOwner(this.accessToken);
      let used = sentToken;
      return this.api.refreshSession(sentToken).pipe(
        catchError((error: unknown) => {
          const latestToken = this.refreshToken;
          // Another tab may have rotated storage while we were out. Retry once, and only with
          // the same session's newer token; a rejection of the current token must still end it.
          if (
            refreshWasRejected(error) &&
            latestToken &&
            latestToken !== sentToken &&
            this.lockReason() === null &&
            this.storedSessionIs(renews)
          ) {
            used = latestToken;
            return this.api.refreshSession(latestToken);
          }
          return throwError(() => error);
        }),
        // Decided and stored under the session lock: what another tab stored can't change between
        // the checks below and the write (PPS-270).
        switchMap((session) => this.sessionLock.run(() => {
          // Locked meanwhile (another session, or signed out): a late renewal never unlocks it.
          if (this.lockReason() !== null) throw new SessionSupersededError();
          // A start has no session of its own yet, and its two reads of storage may straddle
          // another tab's sign-in: the refresh token it spent must still be the stored one.
          if (this.owner === null && this.refreshToken !== used) throw new SessionSupersededError();
          // Another session was stored meanwhile (another person or workspace, or a sign-out):
          // this renewal must not overwrite it.
          if (!this.storedSessionIs(renews)) throw this.supersededFrom(renews);
          // The server renewed it into another workspace (a switch that failed half-way): keep the
          // new tokens for the reload, but this tab's page is the old workspace's, so lock it.
          if (this.owner !== null && tokenOwner(session.access_token) !== this.owner) {
            this.writeStored(session);
            this.lock('other-session');
            throw new SessionSupersededError();
          }
          this.adopt(session);
          return session;
        })),
        catchError((error: unknown) => {
          // A rejection ends the session only while the rejected token is still the stored one.
          if (refreshWasRejected(error) && this.refreshToken !== used) {
            return throwError(() =>
              this.storedSessionIs(renews)
                ? new Error('the refresh was outdated by a newer one for the same session')
                : this.supersededFrom(renews),
            );
          }
          return throwError(() => error);
        }),
      );
    }).pipe(
      finalize(() => {
        if (this.inFlightRefresh === request) this.inFlightRefresh = null;
      }),
      shareReplay({ bufferSize: 1, refCount: false }),
    );
    this.inFlightRefresh = request;
    return request;
  }

  get refreshToken(): string | null {
    return this.readStored()?.refresh_token ?? null;
  }

  /**
   * Switches workspace. The server re-issues the session from the refresh token in the body,
   * which rotates it — so this must never race a refresh for the same token:
   * - a refresh already in flight is awaited, and an expiring access token is renewed first,
   *   so the switch sends the CURRENT refresh token;
   * - the proactive timer stands down while the switch is out (the switch's own adopt re-arms it);
   * - if the PUT still gets a 401 and the interceptor refreshes, the replay re-reads the refresh
   *   token instead of resending the one that refresh just spent.
   */
  switchWorkspace(tenantId: string): Observable<Session> {
    if (!this.refreshToken) {
      return throwError(() => new Error('cannot switch workspace without a refresh token'));
    }
    const context = new HttpContext().set(REBUILD_ON_REPLAY, (req) =>
      req.clone({
        body: { ...(req.body as Record<string, unknown>), refresh_token: this.refreshToken },
      }),
    );
    // The session this switch was asked from: a sign-out and a fresh sign-in meanwhile (even the
    // same person's) is another session, which the switch's answer must not replace.
    const askedBefore = this.signOuts;
    const request: Observable<Session> = defer(() => {
      if (!this.holdsStoredSession()) return throwError(() => new SessionSupersededError());
      if (this.inFlightWorkspace) {
        return this.inFlightWorkspace.pipe(switchMap(() => this.switchWorkspace(tenantId)));
      }
      this.switching = true;
      const ready: Observable<unknown> =
        this.inFlightRefresh ?? (this.accessTokenNeedsRefresh() ? this.refresh() : of(null));
      return ready.pipe(
        switchMap(() => {
          // Someone else's session may have been stored while this one awaited the refresh.
          if (!this.holdsStoredSession()) return throwError(() => new SessionSupersededError());
          // Another switch may have started while both were awaiting the same refresh.
          if (this.inFlightWorkspace) {
            return this.inFlightWorkspace.pipe(switchMap(() => this.switchWorkspace(tenantId)));
          }
          this.inFlightWorkspace = request;
          return this.api.setActiveWorkspace(tenantId, this.refreshToken ?? '', context);
        }),
        switchMap((s) => {
          // Still in flight until stored: a refresh asked meanwhile joins it rather than spending
          // the refresh token the switch has just replaced.
          return this.sessionLock.run(() => {
            if (this.inFlightWorkspace === request) this.inFlightWorkspace = null;
            // Someone else was stored while the switch was out, or this tab signed out and in
            // again: theirs stays.
            if (this.signOuts !== askedBefore || !this.holdsStoredSession()) {
              throw new SessionSupersededError();
            }
            this.adopt(s);
            return s;
          });
        }),
        finalize(() => {
          if (this.inFlightWorkspace === request) this.inFlightWorkspace = null;
          this.switching = false;
        }),
      );
    }).pipe(shareReplay({ bufferSize: 1, refCount: false }));
    return request;
  }

  workspaces(): Observable<{ items: WorkspaceSummary[] }> {
    return this.api.myWorkspaces();
  }

  /**
   * Ends this tab's session. A locked tab only forgets its own state: the stored tokens belong to
   * another tab's session (or are already gone), and it stays locked until it signs in again.
   */
  logout(): void {
    // Only this tab's own session may be removed from storage: one another tab stored, even one
    // this tab hasn't heard about yet, stays.
    const ownsStorage =
      this.lockReason() === null &&
      (this.owner === null || tokenOwner(this.accessToken) === this.owner);
    const seen = this.storedSnapshot();
    this.forgetSession();
    if (ownsStorage) {
      // Removed under the session lock, after checking again: a session another tab stored while
      // this waited for the lock stays (PPS-270). With no session of its own (a start), every key
      // must be as it was, including the previous version's.
      // Exactly as seen: even the same session renewed by another tab meanwhile (a sign-out
      // after a refused refresh, while that tab's refresh succeeded) stays.
      const removeIfOurs = (): void => {
        if (this.pendingSignOut !== removeIfOurs) return;
        this.pendingSignOut = null;
        if (this.storedSnapshot() === seen) this.removeStored();
      };
      this.pendingSignOut = removeIfOurs;
      this.sessionLock.run(removeIfOurs).subscribe();
    }
    // Signed out: a page kept open (a cancelled leave prompt) must not act as whoever signs in
    // next, so the tab stays locked until it signs in or restores again.
    this.lock(ownsStorage ? 'signed-out' : 'other-session');
  }

  adopt(session: Session, interactive = false): void {
    this.interactiveSignIn.set(interactive);
    this.writeStored(session);
    this.member.set(session.user);
    this.owner = tokenOwner(session.access_token);
    this.lockReason.set(null);
    this.scheduleRefresh();
  }

  updateTenant(tenant: import('../api/models').Tenant): void {
    const current = this.member();
    if (current) this.member.set({ ...current, tenant });
  }

  /**
   * Renews the session shortly before the access token expires. Only a definitive rejection
   * ends the session; transient failures leave it available for the next wake or request.
   *
   * The timer runs outside Angular's zone so an hour-long pending task never holds the app
   * "unstable"; the refresh itself re-enters the zone.
   */
  private scheduleRefresh(): void {
    this.clearRefreshTimer();
    const exp = tokenExpiry(this.accessToken);
    if (exp === null || !this.refreshToken) return;
    const delay = Math.max(0, exp - REFRESH_LEAD_MS - Date.now());
    this.zone.runOutsideAngular(() => {
      this.refreshTimer = setTimeout(() => {
        this.refreshTimer = null;
        this.refreshOnWake();
      }, delay);
    });
  }

  /** Both a thawed timer and visibility wake use the same expiry check and shared request. */
  private refreshOnWake(): void {
    if (this.switching || !this.refreshToken || this.lockReason() !== null) return;
    if (!this.accessTokenNeedsRefresh()) {
      this.scheduleRefresh();
      return;
    }
    this.clearRefreshTimer();
    this.zone.run(() => this.refresh().subscribe({
      error: (error: unknown) => {
        if (!refreshWasRejected(error)) return;
        // Guards only run on navigation, so leave the protected screen now.
        this.logout();
        void this.router.navigate(['/auth/sign-in']);
      },
    }));
  }

  /** Another tab wrote the tokens. */
  // Reads storage as it is now, not the value each event carries: an event queued from before
  // this tab's own sign-in must not lock it. A switch away and back that finished before this tab
  // ran leaves the same sign-in in the same workspace stored, and the tab carries on.
  private onStoredSessionChanged(): void {
    this.retireCopyBehindOldKeys();
    if (this.owner === null) return;
    if (!this.accessToken && !this.refreshToken) {
      // Signed out in another tab: nothing of this session may stay on screen, and nothing is
      // sent from here, even if a guarded page cancels the move or someone signs in again there.
      this.lock('signed-out-elsewhere');
      this.logout();
      void this.router.navigate(['/auth/sign-in']);
      return;
    }
    // Another person or workspace: lock. The same session renewed elsewhere: keep its timer.
    if (this.holdsStoredSession()) this.scheduleRefresh();
  }

  /** The stored token belongs to `owner` (null: nothing to compare, as before PPS-269). */
  private storedSessionIs(owner: string | null): boolean {
    return owner === null || tokenOwner(this.accessToken) === owner;
  }

  private supersededFrom(renews: string | null): SessionSupersededError {
    if (this.owner !== null && this.owner === renews) this.lock('other-session');
    return new SessionSupersededError();
  }

  /**
   * Leaves this tab signed out but keeps the stored tokens: a start that couldn't reach the
   * server keeps them for the next load. Locked like any signed-out tab, so another tab's later
   * sign-in isn't used from here.
   */
  leaveSignedOut(): void {
    this.forgetSession();
    this.lock('signed-out');
  }

  private forgetSession(): void {
    this.clearRefreshTimer();
    this.inFlightRefresh = null;
    // A switch still out belongs to the session that ends here; the next one doesn't wait on it.
    this.inFlightWorkspace = null;
    this.switching = false;
    this.interactiveSignIn.set(false);
    this.member.set(null);
    this.owner = null;
    this.signOuts += 1;
  }

  private lock(reason: 'other-session' | 'signed-out-elsewhere' | 'signed-out'): void {
    if (this.lockReason() === null) this.lockReason.set(reason);
    this.clearRefreshTimer();
  }

  /**
   * The stored pair. A pair under the two old keys wins: only a tab still running the previous
   * version writes them, after this version last stored. Reading never writes, since another tab
   * may be storing a session at this moment; the next session stored here replaces them.
   */
  private readStored(): StoredSession | null {
    const access = localStorage.getItem(LEGACY_ACCESS_KEY);
    const refresh = localStorage.getItem(LEGACY_REFRESH_KEY);
    if (access !== null || refresh !== null) return { access_token: access, refresh_token: refresh };
    const raw = localStorage.getItem(SESSION_KEY);
    if (raw === null) return null;
    try {
      return JSON.parse(raw) as StoredSession;
    } catch {
      return null;
    }
  }

  /**
   * A tab still running the previous version stored a session under the two old keys: the copy
   * in pp.session is older, and would come back when that tab signs out (removing only its keys).
   */
  private retireCopyBehindOldKeys(): void {
    const oldKeysInUse = (): boolean =>
      localStorage.getItem(LEGACY_ACCESS_KEY) !== null ||
      localStorage.getItem(LEGACY_REFRESH_KEY) !== null;
    if (!oldKeysInUse() || localStorage.getItem(SESSION_KEY) === null) return;
    this.sessionLock
      .run(() => {
        if (oldKeysInUse()) localStorage.removeItem(SESSION_KEY);
      })
      .subscribe();
  }

  /** Every key the stored session can live under, as one comparable value. */
  private storedSnapshot(): string {
    return JSON.stringify([
      localStorage.getItem(SESSION_KEY),
      localStorage.getItem(LEGACY_ACCESS_KEY),
      localStorage.getItem(LEGACY_REFRESH_KEY),
    ]);
  }

  private writeStored(session: Session): void {
    const stored: StoredSession = {
      access_token: session.access_token,
      refresh_token: session.refresh_token,
    };
    localStorage.setItem(SESSION_KEY, JSON.stringify(stored));
    localStorage.removeItem(LEGACY_ACCESS_KEY);
    localStorage.removeItem(LEGACY_REFRESH_KEY);
  }

  private removeStored(): void {
    localStorage.removeItem(SESSION_KEY);
    localStorage.removeItem(LEGACY_ACCESS_KEY);
    localStorage.removeItem(LEGACY_REFRESH_KEY);
  }

  private clearRefreshTimer(): void {
    if (this.refreshTimer !== null) {
      clearTimeout(this.refreshTimer);
      this.refreshTimer = null;
    }
  }
}
