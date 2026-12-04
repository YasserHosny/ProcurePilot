import { HttpContext, HttpErrorResponse } from '@angular/common/http';
import { DestroyRef, Injectable, NgZone, computed, inject, signal } from '@angular/core';
import { Router } from '@angular/router';
import { Observable, catchError, defer, finalize, map, of, shareReplay, switchMap, tap, throwError } from 'rxjs';

import { ApiService } from '../api/api.service';
import type { Me, Role, Session, WorkspaceSummary } from '../api/models';
import { REBUILD_ON_REPLAY } from './http-context';

const ACCESS_TOKEN_KEY = 'pp.access_token';
const REFRESH_TOKEN_KEY = 'pp.refresh_token';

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
 * Who a token acts as: its user (`sub`) in its workspace (`tenant_id`), or null if unreadable.
 * A refreshed token for the same person and workspace has the same owner; another sign-in on this
 * browser, or a workspace switch, does not (PPS-268).
 */
export function tokenOwner(token: string | null): string | null {
  const claims = tokenClaims(token);
  return claims ? JSON.stringify([claims['sub'] ?? null, claims['tenant_id'] ?? null]) : null;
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
  private inFlightRefresh: Observable<Session> | null = null;
  private refreshTimer: ReturnType<typeof setTimeout> | null = null;
  private switching = false;
  private inFlightWorkspace: Observable<Session> | null = null;

  constructor() {
    const onVisibilityChange = (): void => {
      if (document.visibilityState === 'visible') this.refreshOnWake();
    };
    this.zone.runOutsideAngular(() =>
      document.addEventListener('visibilitychange', onVisibilityChange),
    );
    inject(DestroyRef).onDestroy(() => {
      document.removeEventListener('visibilitychange', onVisibilityChange);
      this.clearRefreshTimer();
    });
  }

  private readonly member = signal<Me | null>(null);
  private readonly interactiveSignIn = signal(false);

  readonly currentMember = this.member.asReadonly();
  readonly isAuthenticated = computed(() => this.member() !== null);
  readonly signedInInteractively = this.interactiveSignIn.asReadonly();
  readonly role = computed<Role | null>(() => this.member()?.role ?? null);
  readonly tenant = computed(() => this.member()?.tenant ?? null);
  readonly homeCurrency = computed(() => this.tenant()?.currency ?? undefined);
  readonly activeLocale = computed(
    () => this.member()?.preferred_locale ?? this.member()?.tenant.default_locale ?? 'en',
  );

  get accessToken(): string | null {
    return localStorage.getItem(ACCESS_TOKEN_KEY);
  }

  hasRole(...roles: readonly Role[]): boolean {
    const current = this.role();
    return current !== null && roles.includes(current);
  }

  login(email: string, password: string): Observable<Session> {
    return this.api.login(email, password).pipe(tap((s) => this.adopt(s, true)));
  }

  /** Restores the member on app start when a token survived a reload. */
  restore(): Observable<Me> {
    return this.api.me().pipe(
      tap((me) => {
        this.interactiveSignIn.set(false);
        this.member.set(me);
        this.scheduleRefresh();
      }),
    );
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
      return this.api.refreshSession(sentToken).pipe(
        map((session) => ({ session, used: sentToken })),
        catchError((error: unknown) => {
          const latestToken = this.refreshToken;
          // Another tab or workspace operation may have rotated storage while we were out.
          // Retry only once; a rejection of the current token must still end the session.
          if (refreshWasRejected(error) && latestToken && latestToken !== sentToken) {
            return this.api
              .refreshSession(latestToken)
              .pipe(map((session) => ({ session, used: latestToken })));
          }
          return throwError(() => error);
        }),
      );
    }).pipe(
      // Adopted only if storage still holds the session it renewed: another sign-in on this
      // browser, a sign-out, or a newer refresh elsewhere replaced it meanwhile (PPS-268).
      tap(({ session, used }) => {
        if (this.refreshToken === used) this.adopt(session);
      }),
      map(({ session }) => session),
      finalize(() => {
        if (this.inFlightRefresh === request) this.inFlightRefresh = null;
      }),
      shareReplay({ bufferSize: 1, refCount: false }),
    );
    this.inFlightRefresh = request;
    return request;
  }

  get refreshToken(): string | null {
    return localStorage.getItem(REFRESH_TOKEN_KEY);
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
    const request: Observable<Session> = defer(() => {
      if (this.inFlightWorkspace) {
        return this.inFlightWorkspace.pipe(switchMap(() => this.switchWorkspace(tenantId)));
      }
      this.switching = true;
      const ready: Observable<unknown> =
        this.inFlightRefresh ?? (this.accessTokenNeedsRefresh() ? this.refresh() : of(null));
      return ready.pipe(
        switchMap(() => {
          // Another switch may have started while both were awaiting the same refresh.
          if (this.inFlightWorkspace) {
            return this.inFlightWorkspace.pipe(switchMap(() => this.switchWorkspace(tenantId)));
          }
          this.inFlightWorkspace = request;
          return this.api.setActiveWorkspace(tenantId, this.refreshToken ?? '', context);
        }),
        tap((s) => {
          if (this.inFlightWorkspace === request) this.inFlightWorkspace = null;
          this.adopt(s);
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

  logout(): void {
    this.clearRefreshTimer();
    this.inFlightRefresh = null;
    this.interactiveSignIn.set(false);
    this.member.set(null);
    localStorage.removeItem(ACCESS_TOKEN_KEY);
    localStorage.removeItem(REFRESH_TOKEN_KEY);
  }

  adopt(session: Session, interactive = false): void {
    this.interactiveSignIn.set(interactive);
    localStorage.setItem(ACCESS_TOKEN_KEY, session.access_token);
    localStorage.setItem(REFRESH_TOKEN_KEY, session.refresh_token);
    this.member.set(session.user);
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
    if (this.switching || !this.refreshToken) return;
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

  private clearRefreshTimer(): void {
    if (this.refreshTimer !== null) {
      clearTimeout(this.refreshTimer);
      this.refreshTimer = null;
    }
  }
}
