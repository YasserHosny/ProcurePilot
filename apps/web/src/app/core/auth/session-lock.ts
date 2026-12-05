import { Injectable } from '@angular/core';
import { Observable, defer, from, of } from 'rxjs';

/** The Web Lock every tab of this browser takes to write or remove the stored session (PPS-270). */
export const SESSION_LOCK_NAME = 'pp.session';

/**
 * Runs a step that reads and then writes the stored session while holding a browser-wide lock,
 * so no other tab writes or removes it in between (PPS-270). The step itself is synchronous; the
 * wait for the lock is not.
 */
@Injectable({ providedIn: 'root' })
export class SessionLock {
  run<T>(step: () => T): Observable<T> {
    const locks = typeof navigator === 'undefined' ? undefined : navigator.locks;
    // Browsers without Web Locks (before Safari 15.4) run the step at once, as before PPS-270.
    if (!locks) return defer(() => of(step()));
    return defer(() => from(locks.request(SESSION_LOCK_NAME, () => step())));
  }
}

/** Runs each step at once, in the caller's turn. For specs that don't exercise the lock itself. */
@Injectable()
export class ImmediateSessionLock extends SessionLock {
  override run<T>(step: () => T): Observable<T> {
    return defer(() => of(step()));
  }
}
