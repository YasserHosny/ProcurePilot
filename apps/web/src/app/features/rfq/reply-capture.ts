import { HttpErrorResponse } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable, catchError, map, of } from 'rxjs';

import { IngestionApiService } from '../ingestion/ingestion-api';

/**
 * Whether supplier replies to an RFQ would be lost: with email ingestion off, the RFQ goes out
 * from `noreply@` with no Reply-To, and a reply matches no workspace (PPS-255). The send
 * confirmation warns; it never blocks. A workspace that has never saved its email settings
 * (404) counts as off. Any other failure counts as on, so a failed check adds no warning.
 */
@Injectable({ providedIn: 'root' })
export class RfqReplyCapture {
  private readonly ingestionApi = inject(IngestionApiService);

  isOff(): Observable<boolean> {
    return this.ingestionApi.getEmailConfig().pipe(
      map((config) => !config.enabled),
      catchError((err: unknown) => of(err instanceof HttpErrorResponse && err.status === 404)),
    );
  }
}

export const REPLY_CAPTURE_OFF_WARNING = 'rfq.send.replyCaptureOffWarning';
