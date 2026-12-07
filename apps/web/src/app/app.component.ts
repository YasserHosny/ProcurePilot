import { Component, ChangeDetectionStrategy, inject } from '@angular/core';
import { RouterOutlet } from '@angular/router';
import { TranslatePipe } from '@ngx-translate/core';

import { CHUNK_LOAD_PAGE_RELOAD, ChunkLoadRecoveryState } from './core/routing/chunk-load-recovery';

@Component({
  selector: 'app-root',
  standalone: true,
  imports: [RouterOutlet, TranslatePipe],
  templateUrl: './app.component.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './app.component.scss',
})
export class AppComponent {
  protected readonly chunkLoad = inject(ChunkLoadRecoveryState);
  private readonly reloadPage = inject(CHUNK_LOAD_PAGE_RELOAD);

  /** Reloads the page that could not load, not whatever the address bar shows. */
  protected reload(): void {
    this.reloadPage(this.chunkLoad.failedUrl() ?? location.pathname + location.search);
  }
}
