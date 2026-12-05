import { inject } from '@angular/core';
import { Observable, catchError, map, of } from 'rxjs';

import { SessionService, SessionSupersededError, refreshWasRejected, tokenOwner } from './session.service';

/**
 * Restores the session BEFORE the router runs its first navigation.
 *
 * Without this, a person who refreshes on a deep URL is bounced to sign-in even though their
 * token is perfectly valid: `authGuard` reads `isAuthenticated()` synchronously, and the restore
 * that would have made it true is still in flight. Doing it in AppComponent.ngOnInit is too
 * late — the guard has already decided.
 *
 * Found by the implementer reviewing the core code it was told not to modify, and correctly
 * reported rather than worked around in the screens.
 *
 * A stored access token that has expired (the tab sat closed for over an hour) is renewed from
 * the refresh token first, rather than spending a doomed /me call (demo finding 29).
 *
 * A failed restore resolves rather than rejects: an expired or revoked session means "not
 * signed in", which the guard handles, not a broken application.
 */
export function restoreSessionOnStartup(): Observable<null> {
  const session = inject(SessionService);

  if (!session.accessToken && !session.refreshToken) {
    // Starts signed out: a later sign-in in another tab doesn't sign this tab in, and one that
    // lands right now isn't cleared (PPS-269).
    session.leaveSignedOut();
    return of(null);
  }

  // Whose stored session this start renews or restores: another tab may store a different one
  // before the answer comes back (PPS-269).
  const started = tokenOwner(session.accessToken);
  const restoreCurrent = (): Observable<null> => {
    const attempted = tokenOwner(session.accessToken);
    return session.restore().pipe(
      map(() => null),
      catchError(() => {
        // Yet another session was stored while this restore was out: restore that one instead.
        if (tokenOwner(session.accessToken) !== attempted) return restoreCurrent();
        session.leaveSignedOut();
        return of(null);
      }),
    );
  };
  const usedRefresh = !!session.refreshToken && session.accessTokenNeedsRefresh();
  const start: Observable<unknown> = usedRefresh ? session.refresh() : session.restore();

  return start.pipe(
    map(() => null),
    catchError((error: unknown) => {
      // Another tab stored a different session while this one was renewing the old one: nothing
      // is on screen yet, so this tab starts as that session (PPS-269).
      if (error instanceof SessionSupersededError) return restoreCurrent();
      // Refused, but a different session was stored meanwhile: that one is restored, not ended.
      if (refreshWasRejected(error) && tokenOwner(session.accessToken) !== started) {
        return restoreCurrent();
      }
      // A refused token ends the session. A refresh that was merely rate-limited or could not
      // reach the server keeps the tokens for the next load; the guard still sends the person
      // to sign-in for now, since no member was restored, and the tab stays signed out (locked)
      // so another tab's later sign-in isn't used from here (PPS-269).
      if (refreshWasRejected(error)) session.logout();
      else session.leaveSignedOut();
      return of(null);
    }),
  );
}
